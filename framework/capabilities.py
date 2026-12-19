"""Runtime feature checks for generated solvers. Keep installed pins in the manifest."""
import ast


def missing_native_mip(lp, *, evaluate=False):
    """Self-contained so a standalone solver can carry this function verbatim."""
    if "native" not in (getattr(lp, "BACKENDS", ()) or ()):
        return "native backend"
    required = ("Model", "Options", "NativeOptions", "solve")
    if evaluate:
        required += ("evaluate",)
    for name in required:
        if not callable(getattr(lp, name, None)):
            return name
    return None


POLICY = (
    " Treat package pins as installation metadata. Never select or disable a solver by "
    "package version. Guard optional imports, check the required backend and callable APIs, "
    "then make a time-bounded call. Report failures on stderr, keep a feasible fallback "
    "and independently validate every returned candidate and claimed bound."
)


def check_solver(tree):
    """Check package version gates and incompatible solver imports without executing source.

    This is a source lint, not a sandbox. Version logging is fine, and so is a test whether
    version metadata exists (`is None`). Recognize direct comparisons, membership, prefix tests,
    match statements and simple aliases, including metadata.version. Rebinding a name in a
    scope, loop, comprehension or unpacking clears it.
    """
    _VersionGates().visit(tree)
    _SolverImports().visit(tree)


class _SolverImports(ast.NodeVisitor):
    """Conservatively check explicit imports anywhere in a single solver module."""

    packages = {"ortools", "highspy"}
    # PyJobShop imports OR-Tools CP-SAT when the package itself is imported.
    providers = {"ortools": "ortools", "pyjobshop": "ortools", "highspy": "highspy"}
    importers = {"builtins.__import__", "importlib.import_module"}

    def __init__(self):
        self.lines = {}
        self.names = {"__import__": frozenset({"builtins.__import__"})}
        self.functions = []

    def record(self, name, line):
        package = name.partition(".")[0]
        if package in self.providers:
            self.lines.setdefault(self.providers[package], (package, line))
            if self.packages <= self.lines.keys():
                (ortools, ortools_line), (_, highs_line) = self.lines["ortools"], self.lines["highspy"]
                raise ValueError(
                    f"OR-Tools ({ortools}, line {ortools_line}) and HiGHS "
                    f"(highspy, line {highs_line}) must run in separate "
                    "Python processes. Put one backend's imports in a separate child script."
                )

    def visit_Import(self, node):
        for item in node.names:
            self.record(item.name, node.lineno)
            root = item.name.partition(".")[0]
            self.names[item.asname or root] = frozenset({item.name if item.asname else root})

    def visit_ImportFrom(self, node):
        module = node.module or ""
        if not node.level:
            self.record(module, node.lineno)
        for item in node.names:
            self.names[item.asname or item.name] = (
                frozenset({f"{module}.{item.name}"}) if not node.level else frozenset()
            )

    def resolve(self, node):
        if isinstance(node, ast.Name):
            return self.names.get(node.id, frozenset())
        if isinstance(node, ast.Attribute):
            return frozenset(f"{name}.{node.attr}" for name in self.resolve(node.value))
        if isinstance(node, ast.IfExp):
            return self.resolve(node.body) | self.resolve(node.orelse)
        return frozenset()

    def literal_string(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self.literal_string(node.left)
            right = self.literal_string(node.right)
            if left is not None and right is not None:
                return left + right
        return None

    def visit_Call(self, node):
        for importer in self.resolve(node.func) & self.importers:
            keywords = {argument.arg: argument.value for argument in node.keywords}
            module = self.literal_string(node.args[0] if node.args else keywords.get("name"))
            if module is not None:
                if importer == "importlib.import_module" and module.startswith("."):
                    package = node.args[1] if len(node.args) > 1 else keywords.get("package")
                    module = self.literal_string(package) or module
                if importer == "builtins.__import__":
                    level = node.args[4] if len(node.args) > 4 else keywords.get("level")
                    if isinstance(level, ast.Constant) and isinstance(level.value, int) and level.value > 0:
                        module = ""
                self.record(module, node.lineno)
        self.generic_visit(node)

    def visit_Assign(self, node):
        self.generic_visit(node)
        if node.value is None:
            return
        value = self.resolve(node.value)
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                self.names[target.id] = value

    visit_AnnAssign = visit_Assign

    def branch(self, statements, initial):
        self.names = initial.copy()
        for statement in statements:
            self.visit(statement)
        return self.names

    @staticmethod
    def merge(*branches):
        merged = {}
        for names in branches:
            for name, values in names.items():
                merged[name] = merged.get(name, frozenset()) | values
        return merged

    def visit_If(self, node):
        self.visit(node.test)
        initial = self.names
        self.names = self.merge(self.branch(node.body, initial), self.branch(node.orelse, initial))

    def visit_Try(self, node):
        initial = self.names
        body = self.branch(node.body, initial)
        failure = self.merge(initial, body)
        success = self.branch(node.orelse, body)
        handled = [self.branch([handler], failure) for handler in node.handlers]
        self.names = self.branch(node.finalbody, self.merge(success, *handled))

    visit_TryStar = visit_Try

    def visit_Module(self, node):
        self.generic_visit(node)
        self.visit_function_bodies()

    def visit_ClassDef(self, node):
        outer = self.names
        self.names = outer.copy()
        try:
            self.generic_visit(node)
        finally:
            self.names = outer
        self.names.pop(node.name, None)

    def visit_FunctionDef(self, node):
        self.names.pop(node.name, None)
        for expression in (*node.decorator_list, node.args):
            self.visit(expression)
        if node.returns is not None:
            self.visit(node.returns)
        self.functions.append((node, self.names.copy()))

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_function_bodies(self):
        # Account for calls during initialization and after imports bind late globals.
        for node, definition_names in self.functions:
            self.visit_function_body(node, definition_names)

    def visit_function_body(self, node, definition_names):
        outer = self.names
        functions = self.functions
        self.functions = []
        self.names = self.merge(definition_names, outer)
        args = node.args
        for parameter in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
            if parameter is not None:
                self.names.pop(parameter.arg, None)
        try:
            for statement in node.body:
                self.visit(statement)
            self.visit_function_bodies()
        finally:
            self.names = outer
            self.functions = functions


class _VersionGates(ast.NodeVisitor):
    def __init__(self):
        self.values = set()
        self.metadata = {"importlib.metadata"}
        self.getters = set()

    def nested(self, node, bound=()):
        # A telemetry variable in one worker must not taint another worker or leak out of a scope.
        scope = _VersionGates()
        scope.values.update(self.values)
        scope.metadata.update(self.metadata)
        scope.getters.update(self.getters)
        scope.values.difference_update(bound)
        scope.generic_visit(node)

    def visit_FunctionDef(self, node):
        a = node.args
        params = [x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x]
        self.nested(node, params)

    visit_AsyncFunctionDef = visit_Lambda = visit_FunctionDef

    def visit_ClassDef(self, node):
        self.nested(node)

    def visit_ListComp(self, node):
        targets = [n.id for g in node.generators for n in ast.walk(g.target) if isinstance(n, ast.Name)]
        self.nested(node, targets)

    visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_ListComp

    def bind(self, target, value=None):
        """Track a version read through a rebinding. Unknown values clear the name."""
        if isinstance(target, ast.Name):
            if value is not None and self.version_read(value):
                self.values.add(target.id)
            else:
                self.values.discard(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            pairs = isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) \
                and not any(isinstance(e, ast.Starred) for e in (*target.elts, *value.elts))
            for i, item in enumerate(target.elts):
                self.bind(item, value.elts[i] if pairs else None)
        elif isinstance(target, ast.Starred):
            self.bind(target.value)

    def visit_For(self, node):
        self.bind(node.target)
        self.generic_visit(node)

    visit_AsyncFor = visit_For

    def visit_withitem(self, node):
        self.generic_visit(node)
        if node.optional_vars is not None:
            self.bind(node.optional_vars)

    def visit_ExceptHandler(self, node):
        if node.name:
            self.values.discard(node.name)
        self.generic_visit(node)

    def visit_NamedExpr(self, node):
        self.generic_visit(node)
        self.bind(node.target, node.value)

    def visit_Import(self, node):
        for item in node.names:
            alias = item.asname or item.name.split(".")[0]
            self.values.discard(alias)
            if item.name == "importlib.metadata" and item.asname:
                self.metadata.add(item.asname)

    def visit_ImportFrom(self, node):
        for item in node.names:
            alias = item.asname or item.name
            self.values.discard(alias)
            if item.name == "__version__":
                self.values.add(alias)
            elif node.module == "importlib" and item.name == "metadata":
                self.metadata.add(alias)
            elif node.module == "importlib.metadata" and item.name == "version":
                self.getters.add(alias)

    def version_read(self, expr):
        if isinstance(expr, ast.Name):
            return expr.id in self.values
        if isinstance(expr, ast.Attribute):
            return expr.attr == "__version__"
        if isinstance(expr, ast.Call):
            fn = expr.func
            if isinstance(fn, ast.Name):
                return fn.id in self.getters or (
                    fn.id == "getattr" and len(expr.args) >= 2
                    and isinstance(expr.args[1], ast.Constant) and expr.args[1].value == "__version__"
                )
            if isinstance(fn, ast.Attribute) and fn.attr == "version":
                return ast.unparse(fn.value) in self.metadata
        return False

    def visit_Assign(self, node):
        self.generic_visit(node)
        if node.value is None:
            return
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
            self.bind(target, node.value)

    visit_AnnAssign = visit_Assign

    def presence_test(self, node):
        # `v is None` only asks whether version metadata exists, for example before logging it.
        operands = [node.left, *node.comparators]
        none = [x for x in operands if isinstance(x, ast.Constant) and x.value is None]
        return (all(isinstance(op, (ast.Is, ast.IsNot)) for op in node.ops) and none
                and all(x in none or self.version_read(x) for x in operands))

    def visit_Compare(self, node):
        if not (isinstance(node, ast.Compare) and self.presence_test(node)) and any(
                self.version_read(child) for child in ast.walk(node)):
            raise ValueError(f"Package version gate at line {node.lineno}. Probe backend and API capabilities instead.")
        self.generic_visit(node)

    def visit_Match(self, node):
        if any(self.version_read(child) for child in ast.walk(node.subject)):
            raise ValueError(f"Package version gate at line {node.lineno}. Probe backend and API capabilities instead.")
        self.generic_visit(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("startswith", "endswith"):
            self.visit_Compare(node)
        else:
            self.generic_visit(node)
