"""Independent feasibility and objective recomputation for the synthetic suite."""

import argparse
import json
from pathlib import Path


def check(instance, solution):
    entries = instance["items"]
    chosen = solution["chosen"]
    if (not isinstance(chosen, list) or
            any(type(i) is not int or not 0 <= i < len(entries) for i in chosen) or
            len(set(chosen)) != len(chosen)):
        return {"feasible": False}
    if instance["family"] == "assignment":
        valid = len(chosen) == len(entries)
        value = sum(entries[i][j] for i, j in enumerate(chosen))
    else:
        picked = [entries[i] for i in chosen]
        if instance["family"] == "knapsack":
            valid = sum(x[0] for x in picked) <= instance["capacity"]
        else:
            picked.sort()
            valid = all(a[1] <= b[0] for a, b in zip(picked, picked[1:]))
        value = sum(x[-1] for x in picked)
    return {"feasible": valid, "computed_objective_value": value}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for field in ("instance_path", "solution_path", "result_path"):
        parser.add_argument(f"--{field}", type=Path, required=True)
    args = parser.parse_args()
    result = check(json.loads(args.instance_path.read_bytes()),
                   json.loads(args.solution_path.read_bytes()))
    args.result_path.write_text(json.dumps(result))
