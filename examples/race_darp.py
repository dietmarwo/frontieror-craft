"""Compare checked DARP and OR-Tools calls with fresh generated dial-a-ride cases.

Run in an isolated environment with vrp-craft and OR-Tools at the exact pins.
Point --vrp-source to a vrp-craft source tree containing benchmarks/darp.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import pairwise, product
from json import dumps
from math import ceil, dist, floor, fsum
from pathlib import Path
from random import Random
import sys
from time import monotonic

from routing_dimensions import decode, model, search


FAMILIES = ("overlap", "tight", "clustered")
SIZES = (3, 16, 45, 90)
SCALE = 10_000
SEED = 1_293_578_124


def ortools_plan(data, warm, deadline):
    """Conservative integer-time surrogate with original-unit validation outside."""
    n, vehicles = data["num_users"], data["num_vehicles"]
    nodes = data["nodes"]
    coords = [(r["x"], r["y"]) for r in nodes]
    distances = [[dist(a, b) for b in coords] for a in coords]
    cost = [[round(SCALE * d) for d in row] for row in distances]
    services = [r["service_duration"] for r in nodes]
    transit = [[ceil(SCALE * (services[i] + d)) for d in row]
               for i, row in enumerate(distances)]
    windows = [(ceil(SCALE * r["earliest_time"]), floor(SCALE * r["latest_time"]))
               for r in nodes]
    pairs = [(p, p + n, None, floor(SCALE * (services[p] + data["maximum_ride_time"])))
             for p in range(1, n + 1)]
    manager, routing, clock = model(
        cost, transit, windows, [r["load"] for r in nodes], [data["vehicle_capacity"]] * vehicles,
        [0] * vehicles, [2 * n + 1] * vehicles,
        duration=floor(SCALE * data["maximum_route_duration"]), pairs=pairs,
    )
    initial = [warm["routes"][str(v)][1:-1] for v in range(vehicles)]
    answer = search(routing, deadline, warm_routes=initial)
    if answer is None:
        return None
    routes, times = {}, {}
    for v, (route, clocks) in enumerate(decode(manager, routing, clock, answer, vehicles)):
        routes[str(v)] = route
        times[f"depot_start_{v}"] = clocks[0] / SCALE
        times[f"depot_end_{v}"] = clocks[-1] / SCALE
        times.update((str(i), t / SCALE) for i, t in zip(route[1:-1], clocks[1:-1], strict=True))
    travel = fsum(distances[i][j] for route in routes.values() for i, j in pairwise(route))
    rides = {str(p): times[str(p + n)] - times[str(p)] - services[p] for p in range(1, n + 1)}
    return dict(routes=routes, service_times=times, objective_value=travel, ride_times=rides)


def lower_bound(data):
    """Bound distance by an MST and by half the incident degree requirements."""
    # The depots share a location. Keep a second copy in the degree bound
    # because both legs of a singleton route can use the same physical link.
    coords = [(r["x"], r["y"]) for r in data["nodes"]]
    distances = [[dist(a, b) for b in coords] for a in coords]
    degree = fsum(sum(sorted(d for j, d in enumerate(row) if i != j)[:2])
                  for i, row in enumerate(distances[1:-1], 1)) / 2
    unused = dict(enumerate(distances[0][1:-1], 1))
    mst = 0
    while unused:
        next_node = min(unused, key=unused.get)
        mst += unused.pop(next_node)
        for i, best in unused.items():
            unused[i] = min(best, distances[next_node][i])
    return max(mst, degree)


def trial(case):
    from benchmarks.darp.generator import generate
    from benchmarks.darp.oracle import solve_exact
    from benchmarks.darp.validator import validate
    from vrp_craft import darp

    family, n, seed, seconds = case
    data, warm = generate(n, seed, family)
    reserve = max(0.3, 0.05 * seconds)
    floor_cost = validate(data, warm)
    bound = validate(data, solve_exact(data)) if n <= 3 else lower_bound(data)
    backend_order = ["ortools", "darp"]
    Random(seed).shuffle(backend_order)
    row = dict(family=family, requests=n, seed=seed, seconds=seconds,
               floor=floor_cost, bound=bound, bound_kind="exact" if n <= 3 else "mst-degree")
    for method in backend_order:
        started = monotonic()
        deadline = started + seconds - reserve
        answer = (ortools_plan(data, warm, deadline) if method == "ortools"
                  else darp.solve(data, time_limit=max(0.0, deadline - monotonic()),
                                  seed=seed, workers=1, warm_start=warm))
        cost, failure = None, None
        try:
            if answer is not None:
                cost = validate(data, answer)
        except ValueError as error:
            failure = str(error)
        elapsed = monotonic() - started
        if elapsed >= seconds:
            failure = "validation completed after deadline"
        row[method] = dict(cost=min(floor_cost, cost) if cost is not None and failure is None else floor_cost,
                           solver_cost=cost, missing=answer is None, failure=failure, elapsed=elapsed)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vrp-source", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--seconds", type=float, nargs="+", default=[10, 60])
    parser.add_argument("--sizes", type=int, nargs="+", default=SIZES)
    args = parser.parse_args()
    sys.path.insert(0, str(args.vrp_source.resolve()))
    random = Random(SEED)
    cases = [(family, n, random.randrange(1 << 31))
             for n, family in product(SIZES, FAMILIES)]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for result in pool.map(trial, [(*case, seconds) for seconds in args.seconds
                                       for case in cases if case[1] in args.sizes]):
            print(dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
