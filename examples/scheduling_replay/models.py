"""Extract standalone solver models from the scheduling-craft campaign controls."""

import ast
import inspect
from pathlib import Path
import symtable
import sys

from benchmarks.s3_controls.campaign import CONTROLS


def _global_references(table):
    names = {symbol.get_name() for symbol in table.get_symbols()
             if symbol.is_global() and symbol.is_referenced()}
    for child in table.get_children():
        names.update(_global_references(child))
    return names


def _import_bindings(node):
    return {alias.asname or alias.name.split(".")[0] for alias in node.names}


def _import_root(node):
    if isinstance(node, ast.ImportFrom):
        if node.level:
            raise ValueError("Relative imports cannot appear in standalone sources")
        return node.module.split(".")[0]
    return node.names[0].name.split(".")[0]


def _extract(module, roots):
    original = inspect.getsource(module)
    syntax = ast.parse(original)
    symbols = symtable.symtable(original, module.__name__, "exec")
    functions = {node.name: node for node in syntax.body if isinstance(node, ast.FunctionDef)}
    pending = list(roots)
    selected = set()
    dependencies = {}
    while pending:
        name = pending.pop()
        if name in selected:
            continue
        selected.add(name)
        table = next(child for child in symbols.get_children() if child.get_name() == name)
        references = _global_references(table)
        dependencies[name] = references
        pending.extend(references & functions.keys())

    stdlib_imports = []
    local_imports = {}
    for node in syntax.body:
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for alias in node.names:
            statement = type(node)(**{**vars(node), "names": [alias]})
            bindings = _import_bindings(statement)
            users = [name for name, references in dependencies.items() if references & bindings]
            if not users:
                continue
            imported = ast.unparse(statement)
            if _import_root(statement) in sys.stdlib_module_names and not bindings & {"floor", "improve", "publish", "prove"}:
                stdlib_imports.append(imported)
            else:
                for name in users:
                    local_imports.setdefault(name, []).append(imported)
    definitions = []
    lines = original.splitlines()
    for name, node in functions.items():
        if name not in selected:
            continue
        body = lines[node.lineno - 1:node.end_lineno]
        if name in local_imports:
            first = node.body[0]
            line = first.lineno
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                line = first.end_lineno + 1
            body[line - node.lineno:line - node.lineno] = [
                " " * first.col_offset + imported for imported in local_imports[name]
            ]
        definitions.append("\n".join(body))
    return "\n".join(stdlib_imports), "\n\n\n".join(definitions)


def source(slug):
    """Return the standalone solver model for a hyphenated or underscored control."""
    control = CONTROLS[slug.replace("-", "_")]
    if control.backend not in {"cp_sat", "highs"}:
        raise ValueError(f"Unsupported standalone backend {control.backend!r}")
    problem_type = type(control.generate(0))
    formulater = control.formulate
    inspector = control.inspect
    module = inspect.getmodule(formulater)
    if inspect.getmodule(inspector) is not module:
        raise ValueError("Formulation and inspection must come from the same source module")
    imports, definitions = _extract(module, [formulater.__name__, inspector.__name__])
    parameters = "p, cp_model" if control.backend == "cp_sat" else "p, start, seconds"
    return f"""# Formulation and independent inspection adapted from scheduling-craft
# benchmarks/s3_controls/{Path(module.__file__).name}
{imports}

BACKEND = {control.backend!r}


def problem(data):
    from {problem_type.__module__} import {problem_type.__name__}
    return {problem_type.__name__}(**data)


{definitions}


def inspect_cost(p, solution):
    return float({inspector.__name__}(p, solution))


def formulate({parameters}):
    return {formulater.__name__}({parameters})
"""
