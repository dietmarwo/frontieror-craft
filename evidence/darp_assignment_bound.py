"""Supplemental lower bound from an assignment of admissible DARP legs."""

import argparse
from json import dumps, loads
from math import dist, inf
from pathlib import Path
import sys

from scipy.optimize import linear_sum_assignment


def assignment_bound(data):
    """Every feasible plan pairs the tails and heads of its route legs."""
    n = data["num_users"]
    end = 2 * n + 1
    nodes = data["nodes"]
    coords = [(row["x"], row["y"]) for row in nodes]
    tails = [*range(1, end), *([0] * data["num_vehicles"])]
    heads = [*range(1, end), *([end] * data["num_vehicles"])]

    def leg(i, j):
        if i == j or n < i < end and j == i - n:
            return inf
        travel = dist(coords[i], coords[j])
        earliest_arrival = nodes[i]["earliest_time"] + nodes[i]["service_duration"] + travel
        return travel if earliest_arrival <= nodes[j]["latest_time"] + 3e-7 else inf

    costs = [[leg(i, j) for j in heads] for i in tails]
    rows, cols = linear_sum_assignment(costs)
    return sum(costs[i][j] for i, j in zip(rows, cols, strict=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vrp-source", type=Path, required=True)
    parser.add_argument("trials", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.vrp_source.resolve()))
    from benchmarks.darp.generator import generate

    checked = set()
    for line in args.trials.read_text().splitlines():
        row = loads(line)
        if row["seed"] in checked:
            continue
        checked.add(row["seed"])
        data, _ = generate(row["requests"], row["seed"], row["family"])
        value = assignment_bound(data)
        print(dumps(dict(seed=row["seed"], assignment_lower_bound=value), sort_keys=True))


if __name__ == "__main__":
    main()
