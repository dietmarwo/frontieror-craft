"""Create an original exact-cover task for the open-ended chat workflow."""
from argparse import ArgumentParser
import json
from pathlib import Path

from crew_compare import instance, oracle

CHECKER = '''import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for key in ("instance_path", "solution_path", "result_path"):
    parser.add_argument("--" + key, type=Path)
args = parser.parse_args()
data = json.loads(args.instance_path.read_bytes())
answer = json.loads(args.solution_path.read_bytes())
chosen = answer.get("rotations")
valid = isinstance(chosen, list) and all(type(i) is int and 0 <= i < len(data["costs"]) for i in chosen)
if valid:
    covered = sorted(leg for i in chosen for leg in data["tours"][i])
    valid = covered == list(range(data["legs"]))
cost = sum(data["costs"][i] for i in chosen) if valid else None
args.result_path.write_text(json.dumps({
    "feasible": valid and answer.get("objective_value") == cost,
    "computed_objective_value": cost,
}))
'''


def create(root):
    base = root / "inputs" / "roster"
    base.mkdir(parents=True)
    refs = {}
    for legs, seed in [(12, 808), (18, 809), (24, 810)]:
        name = f"week-{legs}.json"
        tours, costs = instance(legs, seed)
        refs[name] = oracle(legs, tours, costs)
        (base / name).write_text(json.dumps(dict(legs=legs, tours=tours, costs=costs)))
    (base / "checker.py").write_text(CHECKER)
    (base / "task.json").write_text(json.dumps({
        "slug": "roster", "seconds": 10, "objective": "minimize",
        "checker": "checker.py", "instances": list(refs), "references": refs,
        "statement": "Choose a minimum-cost subset of crew rotations covering every flight leg "
                     "exactly once. An exact cover exists. There are 9 to 24 legs.",
        "input_schema": "legs is the number of legs indexed from zero. tours is a list of triples "
                        "of distinct leg IDs. costs gives a positive integer per tour.",
        "output_schema": "rotations is a list of selected zero-based tour indices. "
                         "objective_value is their total cost.",
    }, indent=2))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    create(parser.parse_args().destination)
