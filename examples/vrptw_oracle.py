"""Optional small-case cross-check for the generated VRPTW campaign.

Enumerate all feasible route subsets, retain the cheapest ordering for each visited
subset, then solve the exact set-partitioning model. Never use a partial pool
as a lower bound. A state or solver limit means no certificate.
"""
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix


def solve(data, *, max_prefixes=2_000_000, seconds=20, cutoff=None):
    """Return a witness after complete enumeration and a closed MIP gap.

    A known objective may tighten the column cutoff. Require a recovered
    schedule at or below it even if the caller gave an invalid estimate.
    The caller independently checks the returned schedule.
    """
    if cutoff is not None and (type(cutoff) is not int or cutoff < 0):
        raise ValueError("Use a nonnegative integer cutoff")
    n = data["num_customers"]
    if not 1 <= n <= 25:
        raise ValueError("Enumeration supports only the small validation band")
    depot, matrix = data["depot"], data["distance_matrix"]
    visits = [depot] + sorted(data["customers"], key=lambda v: v["id"])
    best = {}
    labels = {}
    count = 0

    def extend(mask, route, last, clock, load, cost):
        nonlocal count
        count += 1
        if count > max_prefixes:
            return False
        for i in range(1, n + 1):
            bit = 1 << (i - 1)
            if mask & bit:
                continue
            v = visits[i]
            new_load = load + v["demand"]
            if new_load > data["vehicle_capacity"]:
                continue
            arrival = max(clock + matrix[last][i], v["window_open"])
            depart = arrival + v["service_time"]
            # In a metric, returning via additional visits cannot be quicker.
            if arrival > v["due_time"] or depart + matrix[i][0] > depot["due_time"]:
                continue
            new_mask = mask | bit
            length = cost + matrix[last][i]
            # A no-later, no-costlier prefix at the same endpoint with the
            # same visited subset can reproduce every feasible continuation.
            frontier = labels.setdefault((new_mask, i), [])
            if any(t <= depart and c <= length for t, c in frontier):
                continue
            frontier[:] = [(t, c) for t, c in frontier if t < depart or c < length]
            frontier.append((depart, length))
            path = route + (i,)
            value = length + matrix[i][0]
            if new_mask not in best or value < best[new_mask][0]:
                best[new_mask] = value, path
            if not extend(new_mask, path, i, depart, new_load, length):
                return False
        return True

    if not extend(0, (), 0, depot["window_open"], 0, 0):
        return dict(status="prefix_limit", prefixes=count)
    labels.clear()
    rows, cols, costs, routes = [], [], [], []
    for j, (value, route) in enumerate(best.values()):
        rows.extend(i-1 for i in route)
        rows.append(n)
        cols.extend([j] * (len(route)+1))
        costs.append(value)
        routes.append(route)
    coverage = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n+1, len(routes))).tocsc()
    # Generate a small restricted master with artificial singletons. Its
    # solution is just a source of dual estimates and a feasible upper bound.
    # Price all columns to validate the dual and fix columns by reduced cost.
    k = data["num_vehicles"]
    costs = np.asarray(costs)
    active = np.zeros(len(routes), dtype=bool)
    penalty = n * max(costs) + 1
    for _ in range(60):
        a = coverage[:n, active].toarray()
        obj = np.r_[costs[active], np.full(n, penalty)]
        relax = linprog(obj, A_eq=np.c_[a, np.eye(n)], b_eq=np.ones(n),
                        A_ub=[np.r_[np.ones(a.shape[1]), np.zeros(n)]], b_ub=[k],
                        bounds=(0, None), method="highs")
        if not relax.success:
            break
        prices = np.r_[relax.eqlin.marginals, min(0., relax.ineqlin.marginals[0])]
        reduced = costs - coverage.T @ prices
        improving = np.flatnonzero((reduced < -1e-7) & ~active)
        if not improving.size:
            break
        active[improving[np.argsort(reduced[improving])[:128]]] = True

    def partition(use, allowance):
        return milp(costs[use], integrality=1, bounds=Bounds(0, 1),
                    constraints=LinearConstraint(coverage[:, use], [1]*n + [0], [1]*n + [k]),
                    options=dict(time_limit=allowance, mip_rel_gap=0.0))

    meta = dict(prefixes=count, subsets=len(routes))
    keep = np.ones(len(routes), dtype=bool)
    if active.any():
        ub = cutoff
        if ub is None:
            pilot = partition(active, min(2, seconds))
            if pilot.x is not None:
                ix = np.flatnonzero(active)[pilot.x > 0.5]
                activity = np.asarray(coverage[:, ix].sum(axis=1)).ravel()
                if np.all(activity[:n] == 1) and activity[n] <= k:
                    ub = int(costs[ix].sum())
        if ub is not None:
            # Integer dual prices in millionths. The vehicle price is
            # nonpositive and is decreased until every column is covered.
            scale = 1_000_000
            dual = np.rint(prices * scale).astype(np.int64)
            integer_matrix = coverage.astype(np.int64)
            rc = scale * costs - integer_matrix.T @ dual
            correction = min(0, int(rc.min()))
            rc -= correction
            bound = int(dual[:n].sum()) + k * (int(dual[n]) + correction)
            keep = rc <= scale * ub - bound
            meta.update(cutoff=ub, lower=(bound + scale - 1)//scale, retained=int(keep.sum()))
    if not keep.any():
        return dict(status="cutoff_unresolved", **meta)
    result = partition(keep, seconds)
    if result.status != 0 or result.mip_gap > 1e-9:
        return dict(status="mip_unresolved", **meta)
    if cutoff is not None and round(result.fun) > cutoff:
        return dict(status="cutoff_unresolved", **meta)
    selected = [list(routes[i]) for i in np.flatnonzero(keep)[result.x > 0.5]]
    return dict(status="closed", objective=round(result.fun), routes=selected, **meta)
