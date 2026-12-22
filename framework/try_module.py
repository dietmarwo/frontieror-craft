"""Run a generated module exactly as production does, without recording it or using an attempt.

A private runner can hide a mistake, for example by passing an answer where the wrapper passes a time.
This command assembles the module with the task's wrapper and checker, runs it in a fresh process and lets
the published checker judge the answer. INSTANCE can be a public case or your own generated input.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import flow
from round import assemble_task, require, task_paths

ERRORS = (ValueError, OSError, KeyError, TypeError, SyntaxError)


def run(root, slug, module, instance, limit):
    base = root / "inputs" / slug
    task = flow.read(base / "task.json")
    _, checker = task_paths(task)
    require(checker, "This task has no published checker")
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        solver, answer, report = tmp / "solve.py", tmp / "answer.json", tmp / "report.json"
        assemble_task(module, task, base, solver)
        started = time.monotonic()
        # The wrapper stops itself. The margin only ends a wrapper that hangs.
        done = subprocess.run([sys.executable, "-B", solver, "--problem", slug, "--instance", instance,
                               "--output", answer, "--time-limit", str(limit)],
                              cwd=tmp, capture_output=True, text=True, timeout=limit + 30)
        result = {"exit": done.returncode, "wall_s": round(time.monotonic() - started, 2), "limit_s": limit,
                  "late": time.monotonic() - started >= limit, "feasible": None, "objective": None}
        if answer.is_file():
            subprocess.run([sys.executable, "-B", base / checker, "--instance_path", instance,
                            "--solution_path", answer, "--result_path", report],
                           cwd=tmp, capture_output=True, timeout=600)
            verdict = flow.read(report) if report.is_file() else {}
            result.update(feasible=verdict.get("feasible"), objective=verdict.get("computed_objective_value"),
                          violations=str(verdict.get("violations") or "")[:500])
        result["ok"] = done.returncode == 0 and not result["late"] and result["feasible"] is True
        return result, done.stderr


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, required=True, help="workspace with inputs/SLUG")
    parser.add_argument("--limit", type=float, default=60, help="official limit in seconds (default 60)")
    parser.add_argument("slug")
    parser.add_argument("module", type=Path)
    parser.add_argument("instance", type=Path)
    args = parser.parse_args(argv)
    try:
        require(args.limit > 0, "Use a positive limit")
        result, log = run(args.root.resolve(), args.slug, args.module.resolve(strict=True),
                          args.instance.resolve(strict=True), args.limit)
    except (*ERRORS, subprocess.TimeoutExpired) as error:
        parser.exit(2, f"{type(error).__name__}: {error}\n")
    # Publications can number thousands. The runtime event carries their count and times.
    print("\n".join(line[:500] for line in log.splitlines() if '"event": "published"' not in line)[-6000:],
          file=sys.stderr)
    print(json.dumps(result, indent=2))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
