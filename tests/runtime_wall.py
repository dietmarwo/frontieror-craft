"""Opt-in cold wall-clock audit. Run from any directory with Python 3.10+."""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "framework"))

from assemble import assemble
from round import case, flow

LIMITS = (10, 60, 300)
SLUG = "runtime-audit"
NAME = "fixture.json"

ALGORITHM = """import json
import math
import random
import sys
import time


def cost(distance, route):
    return sum(distance[a][b] for a, b in zip(route, route[1:] + route[:1]))


def floor(instance):
    points = instance["points"]
    route = list(range(len(points)))
    value = sum(math.isqrt((points[a][0] - points[b][0]) ** 2
                           + (points[a][1] - points[b][1]) ** 2)
                for a, b in zip(route, route[1:] + route[:1]))
    return {"route": route, "objective_value": value}


def improve(instance, start, deadline, publish):
    points = instance["points"]
    distance = [[math.isqrt((x - u) ** 2 + (y - v) ** 2)
                 for u, v in points] for x, y in points]
    rng = random.Random(159476)
    size = len(points)
    route = list(range(size))
    initial = value = best = cost(distance, route)
    best_route = route[:]
    scans = exchanges = restarts = 0
    began = time.monotonic()
    half = began + instance["limit"] / 2
    half_logged = False

    def progress(stage):
        print(json.dumps({"wall_audit": stage, "search_elapsed_s": time.monotonic() - began,
                          "objective": best, "floor_objective": initial, "scans": scans, "exchanges": exchanges,
                          "restarts": restarts, "remaining_s": remaining_time()}), file=sys.stderr, flush=True)

    while remaining_time() > 0:
        if not half_logged and time.monotonic() >= half:
            progress("half")
            half_logged = True
        scans += 1
        changed = False
        offset = rng.randrange(size)
        for step in range(size):
            if remaining_time() <= 0:
                break
            i = (offset + step) % size
            a, b = route[i - 1], route[i]
            for j in range(i + 1, size - (i == 0)):
                c, d = route[j], route[(j + 1) % size]
                delta = distance[a][c] + distance[b][d] - distance[a][b] - distance[c][d]
                if delta < 0:
                    route[i:j + 1] = reversed(route[i:j + 1])
                    value += delta
                    exchanges += 1
                    changed = True
                    break
        if value < best and remaining_time() > 0 and publish({"route": route, "objective_value": value}):
            best, best_route = value, route[:]
        if not changed and remaining_time() > 0:
            a, b, c, d = sorted(rng.sample(range(1, size), 4))
            route = best_route[:a] + best_route[c:d] + best_route[b:c] + best_route[a:b] + best_route[d:]
            value = cost(distance, route)
            restarts += 1
    progress("stop")
"""

CHECKER = """import argparse
import json
from math import isqrt
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    for key in ("instance_path", "solution_path", "result_path"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    points = json.loads(args.instance_path.read_text())["points"]
    solution = json.loads(args.solution_path.read_text())
    route = solution["route"]
    valid = all(type(city) is int for city in route) and sorted(route) == list(range(len(points)))
    total = None
    if valid:
        total = 0
        for index, city in enumerate(route):
            first = points[route[index - 1]]
            second = points[city]
            total += isqrt(sum((a - b) ** 2 for a, b in zip(first, second)))
    args.result_path.write_text(json.dumps({"feasible": valid and total == solution["objective_value"],
                                            "computed_objective_value": total}))


if __name__ == "__main__":
    main()
"""


def file_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def run(limit, output, cpus):
    os.sched_setaffinity(0, cpus)
    flow.DIAGNOSTIC_CHARS = 32_000
    rng = random.Random(510396)
    points = [(rng.randrange(100_000), rng.randrange(100_000)) for _ in range(500)]
    report = {"limit": limit, "cpu_affinity": sorted(os.sched_getaffinity(0)), "seed": 510396}
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        inputs = work / "inputs" / SLUG
        target = work / "algorithms" / SLUG / "solve.py"
        inputs.mkdir(parents=True)
        target.parent.mkdir(parents=True)
        source = work / "source.py"
        checker = inputs / "check.py"
        source.write_text(ALGORITHM, encoding="utf-8")
        checker.write_text(CHECKER, encoding="utf-8")
        file_json(inputs / NAME, {"points": points, "limit": limit})
        assemble(source, checker, target)
        report.update(source_sha256=flow.sha(source), assembled_sha256=flow.sha(target),
                      checker_sha256=flow.sha(checker), fixture_sha256=flow.sha(inputs / NAME),
                      started_unix_s=time.time())
        try:
            result = case(work, SLUG, NAME, limit, checker.name)
            report["exit_status"] = 0
            report["result"] = result
            events = []
            for line in result["log"].splitlines():
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            published = [event for event in events if event.get("event") == "published"]
            progress = {event["wall_audit"]: event for event in events if "wall_audit" in event}
            report["progress"] = progress
            report["publications"] = published
            runtime = result["runtime"]
            report["checks"] = {
                "independently_feasible": result["independent_checker"],
                "objective_improved": result["objective"] < progress["stop"]["floor_objective"],
                "halfway_to_stop_work": progress["stop"]["scans"] > progress["half"]["scans"],
                "search_near_cutoff": abs(runtime["search_stop_s"] - runtime["search_s"]) <= 0.25,
                "safe_exit_with_margin": (runtime["safe"] and runtime["exit_s"] < runtime["hard_s"]
                                          and limit - result["elapsed_s"] >= 0.03),
            }
        except Exception as error:
            message = str(error)
            exit_code = re.search(r"exit code (-?\d+)", message.split("\n", 1)[0])
            report.setdefault("exit_status", int(exit_code[1]) if exit_code else None)
            report["error"] = message
        report["finished_unix_s"] = time.time()
    report["passed"] = "error" not in report and all(report["checks"].values())
    file_json(output / f"{limit}s.json", report)
    print(f"{limit}s {'PASS' if report['passed'] else 'FAIL'}", flush=True)
    return 0 if report["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("limit", choices=("all", *map(str, LIMITS)))
    parser.add_argument("--output", type=Path, default=ROOT.parent / "runs" / "wall")
    parser.add_argument("--cpus", type=int, nargs="+", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    cpus = sorted(os.sched_getaffinity(0))
    if args.limit != "all":
        return run(int(args.limit), args.output, args.cpus or cpus[:2])
    cases = zip(LIMITS, (cpus[i:i + 2] for i in range(0, 6, 2)))
    if len(cpus) < len(LIMITS):
        parser.error("Use a single limit when fewer than three CPUs are available")
    if len(cpus) < 6:
        cases = zip(LIMITS, ([cpu] for cpu in cpus))
    children = [subprocess.Popen([sys.executable, __file__, str(limit), "--output", str(args.output),
                                  "--cpus", *map(str, cores)]) for limit, cores in cases]
    return int(any([child.wait() != 0 for child in children]))


if __name__ == "__main__":
    sys.exit(main())
