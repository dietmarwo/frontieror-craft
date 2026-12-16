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
    """Catch common package version gates in submitted algorithms, without executing them.

    This is a source lint, not a sandbox. Version logging is fine. Recognize direct
    comparisons, membership, prefix tests and simple aliases, including metadata.version.
    """
    _VersionGates().visit(tree)


class _VersionGates(ast.NodeVisitor):
    def __init__(self):
        self.values = set()
        self.metadata = {"importlib.metadata"}
        self.getters = set()

    def visit_FunctionDef(self, node):
        # A telemetry variable in one worker must not taint another worker.
        nested = _VersionGates()
        nested.values.update(self.values)
        nested.metadata.update(self.metadata)
        nested.getters.update(self.getters)
        for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
            nested.values.discard(arg.arg)
        nested.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Import(self, node):
        for item in node.names:
            if item.name == "importlib.metadata" and item.asname:
                self.metadata.add(item.asname)

    def visit_ImportFrom(self, node):
        for item in node.names:
            alias = item.asname or item.name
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
            if isinstance(target, ast.Name):
                if self.version_read(node.value):
                    self.values.add(target.id)
                else:
                    self.values.discard(target.id)

    visit_AnnAssign = visit_Assign

    def visit_Compare(self, node):
        if any(self.version_read(child) for child in ast.walk(node)):
            raise ValueError(f"Package version gate at line {node.lineno}. Probe backend and API capabilities instead.")
        self.generic_visit(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("startswith", "endswith"):
            self.visit_Compare(node)
        else:
            self.generic_visit(node)
