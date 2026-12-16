"""Three lower bounds for the integer metric model in race_vrptw_families.

The assignment model permits disconnected cycles. None of the bounds uses a
solver's incumbent or the constructive sweep. All distances must be metric.
"""
from math import ceil

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.sparse.csgraph import minimum_spanning_tree


def lower_bounds(data):
    """Bound total travel for one depot and at most K identical vehicles."""
    n = data["num_customers"]
    k, capacity = data["num_vehicles"], data["vehicle_capacity"]
    matrix = np.asarray(data["distance_matrix"], dtype=np.int64)
    if (matrix.shape != (n + 1, n + 1) or not np.array_equal(matrix, matrix.T)
            or np.any(matrix < 0) or np.any(np.diag(matrix)) or np.count_nonzero(matrix) != n * (n + 1)):
        raise ValueError("Expected distinct stops and a symmetric metric")
    visits = sorted(data["customers"], key=lambda row: row["id"])
    if [row["id"] for row in visits] != list(range(1, n + 1)) or data["depot"]["id"] != 0:
        raise ValueError("Expected customer IDs 1..n and depot 0")
    # All routes together connect every vertex to the depot.
    tree = int(minimum_spanning_tree(matrix).sum())
    # On each route the round trip to any visited point is no longer than
    # the route. The demand fractions on that route sum to at most one.
    load = sum(v["demand"] for v in visits)
    numerator = sum(2 * v["demand"] * int(matrix[0, v["id"]]) for v in visits)
    radial = (numerator + capacity - 1) // capacity
    # One row for each outgoing leg, one column for each incoming leg.
    # Start/finish copies are interchangeable. Unused vehicles match at
    # zero cost, with at least ceil(load / capacity) departures required.
    nodes = visits + [data["depot"]] * k
    indices = [v["id"] for v in nodes]
    travel = matrix[np.ix_(indices, indices)].astype(float)
    earliest = np.asarray([v["window_open"] + v.get("service_time", 0) for v in nodes])
    latest = np.asarray([v["due_time"] for v in nodes])
    demand = np.asarray([v.get("demand", 0) for v in nodes])
    travel[earliest[:, None] + travel > latest[None, :]] = np.inf
    travel[demand[:, None] + demand[None, :] > capacity] = np.inf
    np.fill_diagonal(travel[:n, :n], np.inf)
    travel[n:n + ceil(load / capacity), n:] = np.inf
    row, col = linear_sum_assignment(travel)
    assignment = int(travel[row, col].sum())
    return dict(tree=tree, radial=radial, assignment=assignment,
                lower=max(tree, radial, assignment))
