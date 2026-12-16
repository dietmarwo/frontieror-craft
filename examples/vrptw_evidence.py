"""Summarize the two verified, budget-matched runs of the VRPTW example.

Run candidates.py audit on each directory first. This command consumes only
the resulting records. It never changes a candidate or regenerates a case.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from statistics import mean
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "framework")]
from race_stats import summarize
from race_vrptw_families import ORDER, checked_objective, floor_routes
from vrptw_bounds import lower_bounds


def read(path):
    return json.loads(path.read_bytes())


def trial(run, stage, i, name):
    row = read(run / "trials" / f"{stage}-{i}-{name}.json")
    record = row["result"]
    if not (record["ok"] and record["independent_checker"]
            and record["elapsed_s"] < row["identity"]["limit"]):
        raise ValueError(f"Unchecked trial in {run}, {stage}, {i}, {name}")
    messages = re.findall(r"^VRPTW (.*)$", record["log"], re.MULTILINE)
    status = messages[0] if len(messages) == 1 else "unconfirmed"
    return dict(objective=record["objective"], diagnostic=status, seconds=record["elapsed_s"],
                margin=row["identity"]["limit"] - record["elapsed_s"],
                peak_kib=record["peak_process_kib"], sha256=row["identity"]["instance_sha"])


def design(a, b):
    configs = [read(r / "frozen/config.json") for r in (a, b)]
    for key in ("seed", "blind", "select", "screen", "repeat"):
        if configs[0][key] != configs[1][key]:
            raise ValueError(f"Unmatched design on {key}")
    for path in ("generate.py", "solvers/baseline.py", "solvers/pyvrp.py",
                 "inputs/windows/checker.py"):
        if (a / "frozen" / path).read_bytes() != (b / "frozen" / path).read_bytes():
            raise ValueError(f"Unmatched source {path}")
    if configs[0]["blind"] != len(ORDER):
        raise ValueError("Expected one complete crossed design")
    for run, limit in [(a, 10), (b, 60)]:
        if read(run / "frozen/inputs/windows/task.json")["seconds"] != limit:
            raise ValueError(f"Wrong nominal budget in {run}")
    if read(a / "repeat.json")["blind_indices"] != read(b / "repeat.json")["blind_indices"]:
        raise ValueError("Repeated layouts differ")
    return configs[0]


def evidence(runs):
    config = design(*runs.values())
    rows = []
    for budget, run in runs.items():
        for stage in ("public", "screen", "select", "blind", "repeat"):
            order = (read(run / "repeat.json")["blind_indices"] if stage == "repeat"
                     else range(config.get(stage, 1)))
            for i, case in enumerate(order):
                path = (Path("frozen/inputs/windows/pilot.json") if stage == "public" else
                        Path("cases") / ("blind" if stage == "repeat" else stage) / f"{case}.json")
                if (runs[10] / path).read_bytes() != (runs[60] / path).read_bytes():
                    raise ValueError(f"Unmatched case {path}")
                data = read(run / path)
                floor = checked_objective(data, floor_routes(data))
                if floor is None:
                    raise ValueError(f"Bad sweep start {path}")
                arms = {label: trial(run, stage, i, name)
                        for label, name in (("rich", "baseline"), ("pyvrp", "pyvrp"))}
                n, layout, width = ORDER[case]
                if n != data["num_customers"]:
                    raise ValueError("Wrong customer count")
                bounds = lower_bounds(data)
                for arm in arms.values():
                    if not bounds["lower"] <= arm["objective"] <= floor:
                        raise ValueError(f"Objective outside bounds {path}")
                    match = re.fullmatch(r"valid (\d+)", arm["diagnostic"])
                    if match and min(int(match[1]), floor) != arm["objective"]:
                        raise ValueError(f"Checked native result differs from retained plan {path}")
                rich, pyvrp = arms["rich"]["objective"], arms["pyvrp"]["objective"]
                rows.append(dict(budget=budget, stage=stage, trial=i, case=case, n=n, layout=layout,
                                 windows=width, floor=floor, bounds=bounds, **arms,
                                 gain_pct=100 * (rich - pyvrp) / rich))
    return rows


def stats(rows):
    result = summarize([(r["rich"]["objective"], r["pyvrp"]["objective"]) for r in rows], "minimize")
    del result["gains_pct"]
    for name in ("rich", "pyvrp"):
        result[name + "_gap_pct"] = mean(100*(r[name]["objective"]/r["bounds"]["lower"]-1) for r in rows)
    return dict(count=len(rows), **result)


def aggregate(rows):
    blind = [r for r in rows if r["stage"] == "blind"]
    by_case = {}
    for row in blind:
        by_case.setdefault(row["case"], []).append(row)
    if len(by_case) != 24 or any(len(v) != 2 for v in by_case.values()):
        raise ValueError("Missing matched case")
    # Encode each case's average of the two percentage gains as one paired
    # observation. Use exact integer cross-products to retain exact ties.
    pairs = []
    for a, b in by_case.values():
        x, y = a["rich"]["objective"], b["rich"]["objective"]
        pairs.append((2*x*y, y*a["pyvrp"]["objective"] + x*b["pyvrp"]["objective"]))
    pooled = summarize(pairs, "minimize")
    health = {arm: dict(Counter(r[arm]["diagnostic"].split()[0] for r in rows))
              for arm in ("rich", "pyvrp")}
    missing = [dict(budget=r["budget"], stage=r["stage"], trial=r["trial"], arm=a,
                    diagnostic=r[a]["diagnostic"]) for r in rows for a in health
               if not re.fullmatch(r"valid \d+", r[a]["diagnostic"])]
    no_rich = any(r["rich"]["diagnostic"] == "missing" for r in blind)
    prefer = pooled["mean_pct"] > 0 or no_rich
    result = dict(pooled=pooled, diagnostics=health, exceptions=missing,
                  guide_rule="pyvrp-routing" if prefer else "rich-routing")
    for limit in (10, 60):
        selected = [r for r in rows if r["budget"] == limit]
        group = [r for r in selected if r["stage"] == "blind"]
        outcome = {s: stats([r for r in selected if r["stage"] == s])
                   for s in ("screen", "select", "blind", "repeat")}
        for key in ("n", "layout", "windows"):
            outcome[key] = {str(k): stats([r for r in group if r[key] == k])
                            for k in sorted({r[key] for r in group})}
        result[str(limit)] = outcome
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run10", type=Path)
    parser.add_argument("run60", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    rows = evidence({10: args.run10, 60: args.run60})
    summary = aggregate(rows)
    args.out.mkdir(exist_ok=True)
    (args.out / "vrptw-trials.jsonl").write_text("".join(json.dumps(r, sort_keys=True)+"\n" for r in rows))
    (args.out / "vrptw-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n")
