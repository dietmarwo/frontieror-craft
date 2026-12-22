"""Test a generated module with the real trials, without recording it or using an attempt.

A private runner can hide a mistake, for example by passing an answer where the wrapper passes a time.
This command runs the floor trial and the full trials of one instance in a temporary copy: same wrapper,
same limits, same checks. INSTANCE can be a public case or your own generated input.
"""

import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile

import flow
from round import assemble_task, case, require, task_paths

ERRORS = (ValueError, OSError, KeyError, TypeError, SyntaxError, OverflowError)


def run(root, slug, module, instance, limit=None):
    """Return one row per trial. A row with an error fails the module, as in a round."""
    require(slug.isidentifier() and (root / "inputs" / slug / "task.json").is_file(), f"No task {slug} in this workspace")
    base = root / "inputs" / slug
    task = flow.read(base / "task.json")
    _, checker = task_paths(task)
    require(checker, "This task has no published checker")
    if limit is None:
        limit = task.get("limits", {}).get(instance.name, task["seconds"])
    require(limit > 0, "Use a positive limit")
    size = instance.stat().st_size
    trials = [("floor", flow.floor_trial_seconds(limit, size))]
    if not flow.stage1_floor_only(task):
        trials += [("candidate", seconds) for seconds in flow.trial_limits(limit, size)]
    rows = []
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        copy = work / "inputs" / slug
        copy.mkdir(parents=True)
        for name in ("task.json", checker, *task.get("checker_assets", [])):
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(base / name, copy / name)
        shutil.copyfile(instance, copy / "tried-instance.json")
        source = work / "module.py"
        source.write_bytes(flow.unfence(module.read_bytes().decode("utf8")).encode())
        target = work / "algorithms" / slug / "solve.py"
        target.parent.mkdir(parents=True)
        assemble_task(source, task, copy, target)
        for cause, seconds in trials:
            row = {"trial": "floor" if cause == "floor" else "full", "limit_s": seconds}
            try:
                done = case(work, slug, "tried-instance.json", seconds, checker, cause,
                            deployed=(root / "automation/deployment.json").is_file())
                row.update({key: done[key] for key in ("elapsed_s", "objective", "error") if key in done})
                row["log"] = done["log"]
            except ERRORS as error:
                row["error"], _, row["log"] = str(error).partition("\n")
            rows.append(row)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, required=True, help="workspace with inputs/SLUG")
    parser.add_argument("--limit", type=float, help="official limit in seconds (default: that of the task)")
    parser.add_argument("slug")
    parser.add_argument("module", type=Path)
    parser.add_argument("instance", type=Path)
    args = parser.parse_args(argv)
    try:
        rows = run(args.root.resolve(), args.slug, args.module.resolve(strict=True),
                   args.instance.resolve(strict=True), args.limit)
    except ERRORS as error:
        parser.exit(2, f"{type(error).__name__}: {error}\n")
    for row in rows:
        # Publications can number thousands. The runtime event carries their count and times.
        lines = [line[:500] for line in row.pop("log").splitlines() if '"event": "published"' not in line]
        print(f"--- {row['trial']} {row['limit_s']:g} s\n" + "\n".join(lines)[-4000:], file=sys.stderr)
    ok = all("error" not in row for row in rows)
    print(json.dumps({"ok": ok, "trials": rows}, indent=2))
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
