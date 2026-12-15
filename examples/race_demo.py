"""Create a standalone offline race for scheduling widget orders on one machine."""

import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


SOLVER_CLI = """

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", choices=["widget"], required=True)
    parser.add_argument("--instance", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--time-limit", type=float, required=True)
    args = parser.parse_args()
    orders = json.loads(args.instance.read_text(encoding="utf-8"))["orders"]
    accepted = select_orders(orders)
    answer = {"accepted": accepted, "objective_value": sum(orders[i][2] for i in accepted)}
    args.output.write_text(json.dumps(answer), encoding="utf-8")


if __name__ == "__main__":
    main()
"""

BASELINE = '''def select_orders(orders):
    """Accept orders in chronological start order whenever the machine is free."""
    accepted = []
    available = 0
    for index in sorted(range(len(orders)), key=lambda i: orders[i][0]):
        start, end, _ = orders[index]
        if start >= available:
            accepted.append(index)
            available = end
    return accepted
'''

WEAK = '''def select_orders(orders):
    """Try the highest-paying orders first and skip any that conflict."""
    accepted = []
    for index in sorted(range(len(orders)), key=lambda i: -orders[i][2]):
        start, end, _ = orders[index]
        if all(end <= orders[i][0] or orders[i][1] <= start for i in accepted):
            accepted.append(index)
    return accepted
'''

STRONG = '''def select_orders(orders):
    """Find an optimal schedule by dynamic programming in finish-time order."""
    sequence = sorted(range(len(orders)), key=lambda i: orders[i][1])
    finishes = [orders[i][1] for i in sequence]
    best = [0]
    previous = []
    for offset, index in enumerate(sequence):
        start, _, revenue = orders[index]
        compatible = bisect_right(finishes, start, hi=offset)
        previous.append(compatible)
        best.append(max(best[-1], best[compatible] + revenue))

    accepted = []
    offset = len(sequence)
    while offset:
        if best[offset] == best[offset - 1]:
            offset -= 1
        else:
            accepted.append(sequence[offset - 1])
            offset = previous[offset - 1]
    return accepted[::-1]
'''

CHECKER = '''import argparse
import json
from pathlib import Path


def objective(instance, answer):
    if not isinstance(answer, dict) or not isinstance(answer.get("accepted"), list):
        return None
    orders = instance["orders"]
    accepted = answer["accepted"]
    if any(type(i) is not int or not 0 <= i < len(orders) for i in accepted):
        return None
    if len(accepted) != len(set(accepted)):
        return None
    schedule = sorted(orders[i] for i in accepted)
    if any(first[1] > second[0] for first, second in zip(schedule, schedule[1:])):
        return None
    return sum(order[2] for order in schedule)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance_path", type=Path, required=True)
    parser.add_argument("--solution_path", type=Path, required=True)
    parser.add_argument("--result_path", type=Path, required=True)
    args = parser.parse_args()
    instance = json.loads(args.instance_path.read_text(encoding="utf-8"))
    try:
        answer = json.loads(args.solution_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        answer = None
    value = objective(instance, answer)
    feasible = value is not None and type(answer.get("objective_value")) is int
    feasible = feasible and answer["objective_value"] == value
    result = {"feasible": feasible, "computed_objective_value": value}
    args.result_path.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
'''

GENERATOR = '''import random


def generate(stage, index, seed):
    """Generate a campaign case from its stage, zero-based index and integer seed."""
    rng = random.Random(seed)
    blocks = {"screen": 2, "select": 4, "blind": 6}[stage] + index % 3
    orders = []
    start = rng.randint(0, 5)
    for _ in range(blocks):
        # In each block, the two adjacent orders beat either overlapping order.
        left_start = start + rng.randint(1, 4)
        middle_start = left_start + rng.randint(1, 4)
        split = middle_start + rng.randint(1, 4)
        first_end = split + rng.randint(1, 4)
        middle_end = first_end + rng.randint(1, 4)
        end = middle_end + rng.randint(1, 4)
        left = rng.randint(10, 30)
        right = rng.randint(10, 30)
        orders.extend([
            [start, first_end, rng.randint(1, min(left, right) - 1)],
            [left_start, split, left],
            [middle_start, middle_end, rng.randint(max(left, right) + 1, left + right - 1)],
            [split, end, right],
        ])
        start = end + rng.randint(0, 5)
    rng.shuffle(orders)
    return {"orders": orders}
'''

PUBLIC = {
    "one-window.json": ([[4, 7, 9], [0, 5, 4], [2, 6, 14], [1, 4, 10]], 19),
    "two-windows.json": ([[14, 17, 11], [10, 15, 3], [2, 6, 15], [0, 5, 5],
                          [11, 14, 9], [1, 4, 8], [12, 16, 14], [4, 7, 12]], 40),
}

CONFIG = {
    "baseline": "base.zip",
    "inputs": "inputs",
    "slug": "widget",
    "candidates": {"strong": "strong.py", "weak": "weak.py"},
    "generator": "generate.py",
    "seed": 715,
    "threads": 8,
    "job_mib": 128,
    "screen": 2,
    "select": 2,
    "blind": 4,
    "repeat": 2,
}


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def solver_source(algorithm, extra_imports=""):
    return f"import argparse\n{extra_imports}import json\nfrom pathlib import Path\n\n\n" + algorithm + SOLVER_CLI


def create(root: Path) -> None:
    root.mkdir(parents=True)
    task = root / "inputs" / "widget"
    task.mkdir(parents=True)
    save(task / "task.json", {
        "slug": "widget",
        "objective": "maximize",
        "seconds": 10,
        "instances": sorted(PUBLIC),
        "references": {name: optimum for name, (_, optimum) in PUBLIC.items()},
        "checker": "checker.py",
        "statement": "Accept widget orders to maximize revenue on one machine. Each accepted order "
                     "occupies its entire specified interval, and accepted orders cannot overlap.",
        "input_schema": "orders lists [start, end, revenue] triples of integers with 0 <= start < end "
                        "and positive revenue. An order may start at another order's end time.",
        "output_schema": "accepted lists distinct zero-based indices into orders. objective_value "
                         "is the integer sum of the accepted orders' revenues.",
    })
    for name, (orders, _) in PUBLIC.items():
        save(task / name, {"orders": orders})
    (task / "checker.py").write_text(CHECKER, encoding="utf-8")
    (root / "strong.py").write_text(solver_source(STRONG, "from bisect import bisect_right\n"), encoding="utf-8")
    (root / "weak.py").write_text(solver_source(WEAK), encoding="utf-8")
    (root / "generate.py").write_text(GENERATOR, encoding="utf-8")
    with ZipFile(root / "base.zip", "x") as archive:
        entry = ZipInfo("widget/solve.py")
        entry.create_system = 3
        entry.external_attr = 0o100644 << 16
        archive.writestr(entry, solver_source(BASELINE), compress_type=ZIP_DEFLATED)
    save(root / "config.json", CONFIG)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="new directory for the demo files")
    args = parser.parse_args()
    try:
        create(args.directory)
    except FileExistsError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
