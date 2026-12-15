"""Create original synthetic inputs for the offline automation example."""

import argparse
import json
from pathlib import Path


CHECKER_HEADER = """import argparse
import json
from pathlib import Path


def indices(answer, field, limit):
    values = answer.get(field)
    if not isinstance(values, list):
        return None
    if any(type(i) is not int or not 0 <= i < limit for i in values):
        return None
    return values


"""

CHECKER_CLI = """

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
    computed = objective(instance, answer) if isinstance(answer, dict) else None
    feasible = (computed is not None and type(answer.get("objective_value")) is int
                and answer["objective_value"] == computed)
    args.result_path.write_text(json.dumps({
        "feasible": feasible, "computed_objective_value": computed,
    }), encoding="utf-8")


if __name__ == "__main__":
    main()
"""

TASKS = {
    "bag": {
        "auto_contract": "knapsack-v1",
        "objective": "maximize",
        "statement": "Select a subset of items whose total weight fits the knapsack capacity. "
                     "Maximize the sum of their values. Each item may be selected at most once.",
        "input_schema": "weights and values are equal-length integer arrays. Each weight is positive, "
                        "each value is nonnegative, and capacity is a nonnegative integer.",
        "output_schema": "selected is an array of distinct zero-based item indices. objective_value "
                         "is the integer sum of their values.",
        "cases": {
            "field-kit.json": ({"weights": [7, 11, 13, 4, 8], "values": [16, 24, 27, 1, 4],
                                "capacity": 24}, 51),
            "supply-bin.json": ({"weights": [5, 6, 7, 9, 13, 4], "values": [12, 14, 15, 18, 24, 3],
                                  "capacity": 16}, 33),
            "zero-capacity.json": ({"weights": [1, 2], "values": [4, 0], "capacity": 0}, 0),
        },
        "checker": """def objective(instance, answer):
    weights = instance["weights"]
    selected = indices(answer, "selected", len(weights))
    if selected is None or len(set(selected)) != len(selected):
        return None
    if sum(weights[i] for i in selected) > instance["capacity"]:
        return None
    return sum(instance["values"][i] for i in selected)
""",
    },
    "matching": {
        "auto_contract": "assignment-v1",
        "objective": "minimize",
        "statement": "Assign every worker to one distinct job and fill every job. "
                     "Minimize total assignment cost in the bipartite matching.",
        "input_schema": "costs is a nonempty square matrix of nonnegative integers. "
                        "Rows index workers and columns index jobs.",
        "output_schema": "assignment contains one zero-based job column per worker row, with each "
                         "column used exactly once. objective_value is the integer total cost.",
        "cases": {
            "repair-crew.json": ({"costs": [[2, 5, 9], [3, 30, 15], [8, 7, 1]]}, 9),
            "service-desk.json": ({"costs": [[0, 1, 4, 8], [0, 8, 7, 9],
                                            [4, 9, 0, 8], [9, 6, 0, 2]]}, 3),
            "single-job.json": ({"costs": [[0]]}, 0),
        },
        "checker": """def objective(instance, answer):
    costs = instance["costs"]
    columns = indices(answer, "assignment", len(costs))
    if columns is None or len(columns) != len(costs) or len(set(columns)) != len(costs):
        return None
    return sum(row[column] for row, column in zip(costs, columns, strict=True))
""",
    },
    "shifts": {
        "auto_contract": "parallel-machines-v1",
        "objective": "minimize",
        "statement": "Schedule each indivisible job on one of the identical parallel machines. "
                     "Jobs on a machine run sequentially from time zero. Minimize the makespan.",
        "input_schema": "durations is an array of positive integer processing times. "
                        "machines is a positive integer machine count.",
        "output_schema": "machine_of lists a zero-based machine index for each job in input order. "
                         "objective_value is the largest sum of durations assigned to one machine.",
        "cases": {
            "evening-run.json": ({"durations": [17, 14, 12, 9, 9, 3], "machines": 2}, 32),
            "morning-run.json": ({"durations": [17, 17, 14, 14, 13, 11, 5], "machines": 3}, 31),
            "spare-machines.json": ({"durations": [5, 4], "machines": 4}, 5),
        },
        "checker": """def objective(instance, answer):
    durations = instance["durations"]
    machines = instance["machines"]
    placement = indices(answer, "machine_of", machines)
    if placement is None or len(placement) != len(durations):
        return None
    loads = [0] * machines
    for machine, duration in zip(placement, durations, strict=True):
        loads[machine] += duration
    return max(loads)
""",
    },
}


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def create(root: Path) -> None:
    for slug, specification in TASKS.items():
        target = root / "inputs" / slug
        target.mkdir(parents=True, exist_ok=True)
        cases = specification["cases"]
        task = {key: specification[key] for key in
                ("auto_contract", "objective", "statement", "input_schema", "output_schema")}
        task.update(slug=slug, checker="checker.py", seconds=10, instances=sorted(cases),
                    references={name: case[1] for name, case in cases.items()})
        save(target / "task.json", task)
        (target / task["checker"]).write_text(
            CHECKER_HEADER + specification["checker"] + CHECKER_CLI, encoding="utf-8")
        for name, (instance, _) in cases.items():
            save(target / name, instance)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    create(parser.parse_args().destination)


if __name__ == "__main__":
    main()
