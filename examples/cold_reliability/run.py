"""Run the frozen 300-case mixed wrapper campaign and alternating controls."""

import argparse
import ctypes
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import random
import signal
import subprocess
import sys
import tempfile
import time

from checker import check

HERE = Path(__file__).resolve().parent
LIMITS = (10, 60, 300)
MASTER_SEED = 695140731
FAMILIES = ("assignment", "knapsack", "intervals", "assignment", "knapsack",
            "intervals", "assignment", "knapsack", "intervals", "assignment")


def design():
    rng = random.Random(MASTER_SEED)
    for index in range(100):
        for limit in LIMITS:
            yield dict(id=f"{limit}-{index:03}", limit=limit, index=index,
                       seed=rng.getrandbits(64), family=FAMILIES[index % len(FAMILIES)])


def generate(row):
    rng = random.Random(row["seed"])
    family = row["family"]
    if family == "assignment":
        n = rng.randint(55, 195)
        items = [[rng.randrange(1, 10001) for _ in range(n)] for _ in range(n)]
        return dict(family=family, items=items)
    if family == "knapsack":
        n = rng.randint(250, 700)
        items = [(rng.randint(1, 1000), rng.randint(1, 5000)) for _ in range(n)]
        return dict(family=family, items=items, capacity=rng.randint(8000, 65000))
    n = rng.randint(12000, 30000)
    starts = [rng.randrange(12 * n) for _ in range(n)]
    return dict(family=family, items=[(s, s + rng.randint(1, 200), rng.randint(1, 5000))
                                      for s in starts])


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, separators=(",", ":")) + "\n")


def adopt_orphans():
    """Adopt descendants that outlive the supervisor, so each run can be checked independently."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # Linux PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "Cannot adopt orphaned solver processes")


def kill_strays():
    """Kill and reap every remaining child of this harness. Return how many there were."""
    strays = set()
    while True:
        children = [int(pid) for pid in
                    Path(f"/proc/self/task/{os.getpid()}/children").read_text().split()]
        if not children:
            return len(strays)
        for pid in children:
            strays.add(pid)
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for pid in children:
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass


def measured(solver, fixture, instance, output, limit):
    command = [sys.executable, "-B", str(solver), "--problem", "cold-reliability",
               "--instance", str(fixture), "--output", str(output), "--time-limit", str(limit)]
    started = time.monotonic()
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
        try:
            _, stderr = proc.communicate(timeout=limit + 1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            strays = kill_strays()
            _, stderr = proc.communicate(timeout=2)
            return {"pass": False, "timeout": True, "exit": proc.returncode, "strays": strays,
                    "stderr": stderr}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"pass": False, "error": repr(error), "strays": kill_strays()}
    elapsed = time.monotonic() - started
    strays = kill_strays()
    events = []
    for line in stderr.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    publications = [e for e in events if e.get("event") == "published"]
    exits = [e for e in events if e.get("event") == "child_exit"]
    hard = next((e["hard"] for e in events if e.get("event") == "budget"), 0)
    chosen = list(range(len(instance["items"]))) if instance["family"] == "assignment" else []
    floor_witness = {"chosen": chosen}
    floor_witness["objective_value"] = check(instance, floor_witness)["computed_objective_value"]
    final_witness = None
    score = None
    try:
        final_witness = json.loads(output.read_bytes())
        report = check(instance, final_witness)
        if report["feasible"] and report["computed_objective_value"] == final_witness["objective_value"]:
            score = report["computed_objective_value"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    cleanup = not strays and not list(output.parent.glob(".solve-*")) and all(
        not e.get("remaining_pids") for e in events)
    passed = (proc.returncode == 0 and len(exits) == 1 and exits[0]["code"] == 0
              and not any(e["event"] in ("deadline", "orphan", "memory", "retry_floor",
                                        "rejected", "supervisor_error") for e in events)
              and any(e["event"] == "proof" for e in events)
              and bool(publications) and publications[0]["objective"] == floor_witness["objective_value"]
              and score is not None and score == publications[-1]["objective"]
              and elapsed < hard and cleanup)
    return dict(exit=proc.returncode, elapsed=elapsed, margin_s=limit-elapsed,
                hard_margin_s=hard-elapsed, cleanup=cleanup, strays=strays,
                **{"pass": passed}, score=score, expected_floor_witness=floor_witness,
                final_witness=final_witness, events=events,
                peak_child_group_rss=max((e.get("rss_peak_bytes", 0) for e in events), default=0),
                stderr=stderr if not passed else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("candidate", "control", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--cpu", type=int, default=7, help="the one logical CPU reserved for the campaign")
    args = parser.parse_args()
    if os.sched_getaffinity(0) != {args.cpu}:
        parser.error(f"Campaign requires exclusive scheduling affinity on CPU {args.cpu} (taskset -c {args.cpu})")
    adopt_orphans()
    args.output.mkdir(parents=True)
    rows = list(design())
    arms = {"candidate": args.candidate.resolve(), "control": args.control.resolve()}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        source = work / "readonly"
        source.mkdir()
        solvers = {}
        manifest = dict(python=sys.version, platform=platform.platform(), affinity=[args.cpu],
                        packages=dict(sorted((d.metadata["Name"], d.version)
                                             for d in importlib.metadata.distributions())),
                        master_seed=MASTER_SEED, design=rows, hashes={},
                        source_hashes={p.name: sha(p) for p in HERE.glob("*.py")})
        for arm, framework in arms.items():
            solver = source / f"{arm}.py"
            subprocess.run([sys.executable, "-B", str(framework / "assemble.py"),
                            str(HERE / "solver.py"), str(HERE / "checker.py"),
                            str(solver), "--sense", "maximize"], check=True)
            manifest["hashes"][arm] = dict(
                framework={p.name: sha(p) for p in sorted(framework.glob("*.py"))},
                solver=sha(solver))
            solver.chmod(0o444)
            solvers[arm] = solver
        source.chmod(0o555)
        dump(args.output / "manifest.json", manifest)
        try:
            with (args.output / "runs.jsonl").open("x", buffering=1) as ledger:
                for number, row in enumerate(rows):
                    instance = generate(row)
                    fixture = work / "instance.json"
                    dump(fixture, instance)
                    fixture_sha256 = sha(fixture)
                    order = tuple(solvers)
                    if number % 2:
                        order = order[::-1]
                    for position, arm in enumerate(order):
                        output = work / "solution.json"
                        output.unlink(missing_ok=True)
                        measurement = measured(solvers[arm], fixture, instance, output, row["limit"])
                        evidence = dict(row, arm=arm, pair_position=position,
                                        fixture_sha256=fixture_sha256, size=len(instance["items"]),
                                        capacity=instance.get("capacity"), **measurement)
                        print(json.dumps(evidence, separators=(",", ":")), file=ledger)
        finally:
            source.chmod(0o755)


if __name__ == "__main__":
    main()
