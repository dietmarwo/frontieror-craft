"""Advisory source inspection of a published checker's JSON report."""
import ast
from pathlib import Path
import sys

from stage1 import _ALTERNATE


FIELD = "computed_objective_value"
_DYNAMIC_MODULES = {"importlib", "runpy", "subprocess"}
_DYNAMIC_CALLS = {"__import__", "eval", "exec", "globals", "locals", "run_path", "run_module"}
_SCOPE = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_MAX_SOURCE_BYTES = 1024 * 1024
_MAX_WORK = 2_000_000


class _WorkLimit(Exception):
    pass


def _scope_nodes(scope):
    pending = list(scope.body)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _SCOPE):
            pending.extend(ast.iter_child_nodes(node))


def _text(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _mapping_keys(node):
    if isinstance(node, ast.Dict):
        keys = {_text(key) for key in node.keys}
        return keys - {None}, None in keys
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict":
        keys = {keyword.arg for keyword in node.keywords}
        return keys - {None}, bool(node.args) or None in keys
    return set(), True


class _Inspection:
    def __init__(self, tree):
        self.scopes = {tree: list(_scope_nodes(tree))}
        self.functions = {}
        self.json_modules = set()
        self.serializers = set()
        self.dynamic = False
        self._resolving = set()
        self._resolved = {}
        self.work = 0
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.scopes[node] = list(_scope_nodes(node))
                self.functions.setdefault(node.name, []).append(node)
            elif isinstance(node, ast.Import):
                for name in node.names:
                    if name.name == "json":
                        self.json_modules.add(name.asname or name.name)
                    self._import(name.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module == "json" and node.level == 0:
                    self.serializers.update(name.asname or name.name for name in node.names
                                            if name.name in {"dump", "dumps"})
                self._import(node.module or "", node.level)
                self.dynamic |= any(name.name == "*" for name in node.names)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.dynamic |= node.func.id in _DYNAMIC_CALLS

    def _import(self, name, level=0):
        package = name.partition(".")[0]
        self.dynamic |= bool(level) or package in _DYNAMIC_MODULES or package not in sys.stdlib_module_names

    def _is_serializer(self, func):
        if isinstance(func, ast.Name):
            return func.id in self.serializers
        return (isinstance(func, ast.Attribute) and func.attr in {"dump", "dumps"}
                and isinstance(func.value, ast.Name) and func.value.id in self.json_modules)

    def _assigned_fields(self, reference, scope):
        name = reference.id
        self.work += len(self.scopes[scope])
        if self.work > _MAX_WORK:
            raise _WorkLimit
        position = (reference.lineno, reference.col_offset)
        values = []
        keys = set()
        dynamic = False
        for node in self.scopes[scope]:
            if (getattr(node, "lineno", reference.lineno), getattr(node, "col_offset", 0)) > position:
                continue
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and target.id == name:
                        values.append(node.value)
                    elif (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                          and target.value.id == name):
                        key = _text(target.slice)
                        if key is None:
                            dynamic = True
                        else:
                            keys.add(key)
                if isinstance(node.value, ast.Name) and node.value.id == name:
                    dynamic = True
            if not isinstance(node, ast.Call) or self._is_serializer(node.func):
                continue
            if isinstance(node.func, ast.Attribute):
                method = node.func
                if (isinstance(method.value, ast.Name) and method.value.id == name
                        and method.attr in {"update", "setdefault", "__setitem__"}):
                    if method.attr == "update":
                        values.extend(node.args)
                        keys.update(keyword.arg for keyword in node.keywords if keyword.arg is not None)
                        dynamic |= any(keyword.arg is None for keyword in node.keywords)
                    elif node.args and _text(node.args[0]) is not None:
                        keys.add(_text(node.args[0]))
                    else:
                        dynamic = True
            arguments = node.args + [keyword.value for keyword in node.keywords]
            dynamic |= any(isinstance(arg, ast.Name) and arg.id == name for arg in arguments)
        assigned, unresolved = self._merge(values, scope)
        return keys | assigned, dynamic or unresolved

    def _merge(self, values, scope):
        keys = set()
        unresolved = not values
        for value in values:
            found, dynamic = self._fields(value, scope)
            keys.update(found)
            unresolved |= dynamic
        return keys, unresolved

    def _fields(self, value, scope):
        key = (value, scope)
        if key in self._resolved:
            return self._resolved[key]
        if key in self._resolving or len(self._resolving) >= 24:
            return set(), True
        self._resolving.add(key)
        result = self._resolve(value, scope)
        self._resolving.remove(key)
        self._resolved[key] = result
        return result

    def _resolve(self, value, scope):
        if isinstance(value, ast.Name):
            return self._assigned_fields(value, scope)
        if isinstance(value, ast.IfExp):
            return self._merge([value.body, value.orelse], scope)
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            functions = self.functions.get(value.func.id, [])
            if len(functions) == 1:
                function, = functions
                returns = [node.value for node in self.scopes[function] if isinstance(node, ast.Return)]
                return self._merge(returns, function)
        return _mapping_keys(value)

    def reports(self):
        for scope, nodes in self.scopes.items():
            for node in nodes:
                if isinstance(node, ast.Call) and self._is_serializer(node.func):
                    report = node.args[0] if node.args else next(
                        (keyword.value for keyword in node.keywords if keyword.arg == "obj"), None)
                    yield self._fields(report, scope)


def inspect_source(path: Path) -> dict:
    """Report explicit source evidence without importing or executing the checker."""
    verification = " Verify the published checker's JSON report on a known-feasible answer."

    def advisory(status, detail, alternatives=()):
        return {"status": status, "detail": detail + verification,
                "possible_alternate_objective_keys": sorted(alternatives)}

    try:
        if path.is_symlink() or not path.is_file():
            return advisory("inconclusive", "The checker source is unavailable as a regular file.")
        with path.open("rb") as stream:
            data = stream.read(_MAX_SOURCE_BYTES + 1)
        if len(data) > _MAX_SOURCE_BYTES:
            return advisory("inconclusive", "The checker exceeds the source inspection size limit.")
        tree = ast.parse(data, filename=path.name)
        inspection = _Inspection(tree)
        reports = list(inspection.reports())
    except (OSError, SyntaxError, UnicodeError, ValueError, RecursionError):
        return advisory("inconclusive", "The checker source could not be read or parsed.")
    except _WorkLimit:
        return advisory("inconclusive", "The checker exceeds the source inspection work limit.")

    keys = set().union(*(fields for fields, _ in reports if "feasible" in fields))
    alternatives = {key for key in keys if key != FIELD and _ALTERNATE.fullmatch(key.lower())}
    if FIELD in keys:
        return advisory("field-referenced", f"A serialized mapping explicitly references {FIELD}.", alternatives)
    if inspection.dynamic or not keys or any(dynamic for _, dynamic in reports):
        return advisory("inconclusive", f"Source inspection could not resolve report construction for {FIELD}.",
                        alternatives)
    return advisory("field-not-found", f"No explicit {FIELD} key was found in the inspected report mappings.",
                    alternatives)


def assessment(rows, stage, *, floor_only=False):
    """Summarize independent reports, never messages from solver stderr."""
    observed = [row["checker_status"] for row in rows if "checker_status" in row]
    if not observed:
        return {"status": "unverified"}
    codes = set(observed)
    result = {"status": observed[0] if len(codes) == 1 else "mixed",
              "counts": {code: observed.count(code) for code in sorted(codes)}}
    warnings = [row["checker_warning"] for row in rows if row.get("checker_warning")]
    if stage == "qualification" and not floor_only and codes == {"missing-objective"} and not warnings:
        result["recommendation"] = "stage1_floor_only"
        result["action"] = (
            "The published checker confirmed feasibility without computed_objective_value. "
            "Review the checker and the floor's objective. In fresh inputs set "
            '"stage1_floor_only": true for this task only, then prepare and retest. '
            "The existing deployment has not changed.")
    elif codes - {"computed", "feasibility-only"}:
        result["action"] = "Review the checker reports and claims before rebuilding."
    if warnings:
        result["warnings"] = {code: warnings.count(code) for code in sorted(set(warnings))}
        result["action"] = (result.get("action", "") + " A feasible checker report also lists violations. Read the"
                            " checker and the report, and decide before the upload whether the evaluator will"
                            " accept such an answer.").strip()
    return result
