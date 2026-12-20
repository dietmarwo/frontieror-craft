"""Assemble a generated solver and published checker in a standalone solve.py."""
import argparse
import ast
from pathlib import Path

from capabilities import check_solver
from timing import CONSERVATIVE_10S, render_supervisor


def assemble(source, checker, target, sense="minimize", memory_bytes=None, *,
             timing_profile=None, stage1_floor_only=False):
    algorithm = source.read_text(encoding="utf-8")
    checker_code = checker.read_text(encoding="utf-8") if checker else ""
    tree = ast.parse(algorithm, filename=str(source))
    check_solver(tree)
    functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    function_api = "floor" in functions and "improve" in functions
    if stage1_floor_only and not function_api:
        raise ValueError("Stage 1 floor-only requires the function API")
    if not checker and "validate" not in functions:
        raise ValueError("A published checker or generated validate(instance, answer) is required")
    contents = Path(__file__).with_name("supervisor.py").read_text(encoding="utf-8")
    contents = render_supervisor(contents, timing_profile)
    contents += f"\n_SOLVER_SOURCE = {algorithm!r}\n_CHECKER_SOURCE = {checker_code!r}\n"
    contents += f"_FUNCTION_API = {function_api!r}\n_SENSE = {sense!r}\n"
    contents += "\n" + Path(__file__).with_name("stage1.py").read_text(encoding="utf-8")
    if stage1_floor_only:
        contents += "\n" + Path(__file__).with_name("stage1_runtime.py").read_text(encoding="utf-8")
        contents += "\n_parent = _stage1_parent\n_child = _stage1_child\n"
    if memory_bytes is not None:
        contents += f"_MEMORY_BYTES = {memory_bytes!r}\n"
    contents += '\nif __name__ == "__main__":\n    sys.exit(_main())\n'
    compile(contents, str(target), "exec")
    target.write_text(contents, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("checker", help="Published checker path, or - for a generated validator")
    parser.add_argument("target", type=Path)
    parser.add_argument("--sense", choices=("minimize", "maximize"), default="minimize")
    parser.add_argument("--timing-profile", choices=(CONSERVATIVE_10S,))
    args = parser.parse_args()
    checker = None if args.checker == "-" else Path(args.checker)
    assemble(args.source, checker, args.target, args.sense, timing_profile=args.timing_profile)


if __name__ == "__main__":
    main()
