"""Measure cold starts on the published tight DARP generator.

Requires vrp-craft 0.6.0, SciPy, and the matching vrp-craft source tree.
Run on a single pinned CPU and retain JSON records to reproduce the summary.
"""
import argparse
from importlib.metadata import version
from json import dumps, loads
from math import sqrt
from pathlib import Path
from random import Random
from statistics import median
import sys
from time import monotonic

SEED = 4_170_669
SIZES = (45, 90, 120)
METHODS = ("insertion", "fragments")


def trials(args):
    sys.path.insert(0, str(args.vrp_source.resolve()))
    from benchmarks.darp.generator import generate
    from benchmarks.darp.validator import validate
    from vrp_craft import darp

    # Use the same admissible-leg relaxation as the existing race analysis.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evidence"))
    from darp_assignment_bound import assignment_bound

    if version("vrp-craft") != "0.6.0":
        raise ValueError("this stress test requires vrp-craft 0.6.0")

    rng = Random(SEED)
    for size in SIZES:
        for replicate in range(8):
            seed = rng.randrange(1 << 31)
            if size not in args.sizes or replicate >= args.replicates:
                continue
            instance, witness = generate(size, seed, "tight")
            witness_cost = validate(instance, witness)
            bound = assignment_bound(instance)
            if bound > witness_cost + 1e-7:
                raise ValueError("assignment lower bound exceeds the checked witness cost")
            methods = list(args.methods)
            Random(seed).shuffle(methods)
            for method in methods:
                counters = {}
                started = monotonic()
                answer = darp.solve(
                    instance, time_limit=args.seconds - 0.25, seed=seed,
                    workers=1, construction=method, stats=counters,
                )
                solve_elapsed = monotonic() - started
                cost, error = None, None
                status = "missing"
                if answer is not None:
                    try:
                        cost = validate(instance, answer)
                        status = "valid"
                    except ValueError as exc:
                        status, error = "invalid", str(exc)
                elapsed = monotonic() - started
                if cost is not None and bound > cost + 1e-7:
                    raise ValueError("assignment lower bound exceeds a checked solver cost")
                if elapsed > args.seconds:
                    status = "late"
                print(dumps(dict(
                    family="tight", requests=size, replicate=replicate, seed=seed,
                    construction=method, seconds=args.seconds, workers=1,
                    status=status, cost=cost, error=error, seconds_elapsed=elapsed,
                    solve_elapsed=solve_elapsed, bound=bound, witness_cost=witness_cost,
                    stats=counters,
                ), sort_keys=True), flush=True)


def wilson(failures, count):
    z = 1.959963984540054
    rate = failures / count
    scale = 1 + z * z / count
    center = (rate + z * z / (2 * count)) / scale
    margin = z * sqrt(rate * (1 - rate) / count + z * z / (4 * count**2)) / scale
    lower = 0.0 if failures == 0 else center - margin
    upper = 1.0 if failures == count else center + margin
    return [lower, upper]


def summarize(paths):
    groups = {}
    for path in paths:
        for line in path.read_text().splitlines():
            row = loads(line)
            key = (row["seconds"], row["requests"], row["construction"])
            samples = groups.setdefault(key, {})
            if row["seed"] in samples:
                raise ValueError(f"duplicate trial for group {key} and seed {row['seed']}")
            samples[row["seed"]] = row
    for (seconds, size, method), samples in sorted(groups.items()):
        rows = list(samples.values())
        valid = [row for row in rows if row["status"] == "valid"]
        failures = len(rows) - len(valid)
        gaps = [100 * (row["cost"] / row["bound"] - 1) for row in valid]
        print(dumps(dict(
            seconds=seconds, requests=size, construction=method, trials=len(rows),
            failures=failures, wilson_95=wilson(failures, len(rows)),
            failure_types={status: sum(row["status"] == status for row in rows)
                           for status in ("missing", "invalid", "late")},
            median_gap_to_bound_pct=median(gaps) if gaps else None,
            max_seconds_elapsed=max(row["seconds_elapsed"] for row in rows),
        ), sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vrp-source", type=Path)
    parser.add_argument("--sizes", nargs="+", choices=SIZES, type=int, default=SIZES)
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=METHODS)
    parser.add_argument("--replicates", type=int, choices=range(1, 9), default=8)
    parser.add_argument("--seconds", type=float, default=10)
    parser.add_argument("--summarize", nargs="+", type=Path)
    args = parser.parse_args()
    if args.summarize:
        summarize(args.summarize)
    elif args.vrp_source and args.seconds > 0.25:
        trials(args)
    else:
        parser.error("trials require --vrp-source and --seconds greater than 0.25")


if __name__ == "__main__":
    main()
