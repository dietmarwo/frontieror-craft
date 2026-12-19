"""Solve a fixed VRPDDP route pool as a binary set partition.

The selected columns partition the service IDs, including separate delivery
and pickup IDs at the same site, with at most one route per customer. A bound
or proof applies to this pool only.
Use a separate process for each engine when solver wheels bundle incompatible
versions of the same native library.
"""

from math import isfinite
from operator import index
from time import monotonic


def _checked_cost(columns, rows, selected):
    """Independently check an exact cover and sum the original integer costs."""
    seen = bytearray(rows)
    cost = 0
    if len(selected) > rows // 2:
        raise ValueError("incumbent exceeds the route count limit")
    if len(selected) != len(set(selected)):
        raise ValueError("duplicate column in incumbent")
    for col in selected:
        if not 0 <= col < len(columns):
            raise ValueError("column index outside route pool")
        coefficient, nodes = columns[col]
        cost += index(coefficient)
        if not nodes:
            raise ValueError("empty route in incumbent")
        for node in nodes:
            row = index(node) - 1
            if not 0 <= row < rows or seen[row]:
                raise ValueError("invalid or repeated service ID in incumbent")
            seen[row] = 1
    if not all(seen):
        raise ValueError("incumbent leaves service IDs uncovered")
    return cost


def _remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _model_data(columns, rows, deadline):
    costs = []
    members = [[] for _ in range(rows)]
    for col, (cost, nodes) in enumerate(columns):
        if col % 256 == 0:
            _remaining(deadline)
        costs.append(index(cost))
        unique = {index(node) for node in nodes}
        if not unique or len(unique) != len(nodes) or min(unique) < 1 or max(unique) > rows:
            raise ValueError(f"invalid service IDs in pool column {col}")
        for node in unique:
            members[node - 1].append(col)
    # Keep feasible objectives exactly representable in floating point.
    if max(map(abs, costs), default=0) * min(rows // 2, len(costs)) >= 2**53:
        raise ValueError("pool costs exceed the exact floating-point objective range")
    return costs, members


def _csr(members, size):
    pointers, indices = [0], []
    for cols in members:
        indices.extend(cols)
        pointers.append(len(indices))
    indices.extend(range(size))
    pointers.append(len(indices))
    return pointers, indices, [1.] * len(indices)


def _highs(costs, members, start, deadline):
    import highspy as hs
    import numpy as np

    _remaining(deadline)
    solver = hs.Highs()
    n = len(costs)

    def check(code):
        if code != hs.HighsStatus.kOk:
            raise RuntimeError(str(code))

    for key, value in [("output_flag", False), ("threads", 1), ("mip_rel_gap", 0.), ("mip_abs_gap", 0.)]:
        check(solver.setOptionValue(key, value))
    check(solver.addCols(n, costs, np.zeros(n), np.ones(n), 0, [0], [], []))
    check(solver.changeColsIntegrality(n, np.arange(n, dtype=np.int32), np.ones(n, dtype=np.uint8)))
    pointers, indices, values = _csr(members, n)
    lower, upper = [1] * len(members) + [0], [1] * len(members) + [len(members) // 2]
    check(solver.addRows(len(lower), lower, upper, len(indices), pointers, indices, values))
    initial = hs.HighsSolution()
    initial.col_value = start
    check(solver.setSolution(initial))
    check(solver.setOptionValue("time_limit", _remaining(deadline)))
    if solver.run() == hs.HighsStatus.kError:
        raise RuntimeError("HiGHS solve failed")
    status = solver.getModelStatus()
    solution = solver.getSolution()
    info = solver.getInfo()
    return (solver.modelStatusToString(status), status == hs.HighsModelStatus.kOptimal,
            solution.col_value if solution.value_valid else None,
            info.mip_dual_bound if info.valid else None)


def _cp(costs, members, start, deadline):
    from ortools.sat.python import cp_model

    _remaining(deadline)
    model = cp_model.CpModel()
    variables = [model.new_bool_var(f"route_{i}") for i in range(len(costs))]
    for cols in members:
        model.add_exactly_one(variables[col] for col in cols)
    model.add(cp_model.LinearExpr.sum(variables) <= len(members) // 2)
    model.minimize(cp_model.LinearExpr.weighted_sum(variables, costs))
    for var, value in zip(variables, start, strict=True):
        model.add_hint(var, value)

    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.absolute_gap_limit = 0.
    solver.parameters.relative_gap_limit = 0.
    solver.parameters.max_time_in_seconds = _remaining(deadline)
    status = solver.solve(model)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return (solver.status_name(status), status == cp_model.OPTIMAL,
                [solver.boolean_value(var) for var in variables], solver.best_objective_bound)
    return solver.status_name(status), False, None, None


def _craft(costs, members, start, deadline):
    import lp_ip_craft as lp

    _remaining(deadline)
    n = len(costs)
    pointers, indices, values = _csr(members, n)
    lower, upper = [1] * len(members) + [0], [1] * len(members) + [len(members) // 2]
    model = lp.Model(objective=costs, lower=[0] * n, upper=[1] * n,
                     row_lower=lower, row_upper=upper, indptr=pointers, indices=indices,
                     values=values, kinds=["binary"] * n)
    options = lp.Options(threads=1)
    native = lp.NativeOptions(time_limit_seconds=_remaining(deadline), component_threads=1,
                              tree_threads=1, mip_relative_gap=0., mip_absolute_gap=0.,
                              node_limit=None, iteration_limit=None)
    result = lp.solve(model, backend="native", start=start, options=options, backend_options=native)
    return result.status, result.status == "optimal", result.candidate, result.best_bound


_ENGINES = {"highs": _highs, "cp": _cp, "craft": _craft}


def _binary_selection(values, size):
    if len(values) != size:
        raise ValueError("incorrect binary vector length")
    result = []
    for col, value in enumerate(values):
        if abs(value) <= 1e-6:
            continue
        if abs(value - 1) <= 1e-6:
            result.append(col)
        else:
            raise ValueError("nonbinary column value")
    return result


def solve(columns, rows, warm, engine, seconds):
    """Minimize cost over the supplied columns, preserving a checked incumbent.

    Each column is ``(integer_cost, ordered_service_ids)`` with IDs in
    ``1..rows``. ``warm`` contains zero-based column indices and must cover
    every service ID exactly once using at most ``rows // 2`` routes. Elapsed
    time includes setup and validation.
    Native limits cover search, with setup charged against the same budget.
    ``seconds`` must be finite and positive; otherwise the warm cover is
    returned with status ``budget_exhausted``. An unknown engine raises
    ``KeyError``.
    """
    began = monotonic()
    backend = _ENGINES[engine]
    rows = index(rows)
    if rows < 0 or rows % 2:
        raise ValueError("row count must be even and nonnegative")
    selected = [index(col) for col in warm]
    cost = _checked_cost(columns, rows, selected)

    def answer(status, proved=False, bound=None):
        return dict(selected=selected, cost=cost, proved=proved, elapsed=monotonic() - began,
                    status=status, bound=bound)

    if rows == 0 and not columns:
        return answer("empty_pool", True, 0.)
    if not isfinite(seconds) or seconds <= 0:
        return answer("budget_exhausted")
    deadline = began + seconds
    try:
        costs, members = _model_data(columns, rows, deadline)
        chosen = set(selected)
        start = [int(col in chosen) for col in range(len(columns))]
        _remaining(deadline)
        status, optimal, values, bound = backend(costs, members, start, deadline)
    except TimeoutError:
        return answer("budget_exhausted")
    except ImportError as exc:
        return answer(f"unavailable: {exc}")
    except Exception as exc:
        return answer(f"backend_error: {type(exc).__name__}: {exc}")

    candidate_cost = None
    if values is not None:
        try:
            candidate = _binary_selection(values, len(columns))
            candidate_cost = _checked_cost(columns, rows, candidate)
        except (TypeError, ValueError) as exc:
            return answer(f"invalid_candidate: {exc}")
        if candidate_cost < cost:
            selected, cost = candidate, candidate_cost

    if bound is None or not isfinite(bound) or bound > cost + 1e-6:
        bound = None
    else:
        bound = min(float(bound), float(cost))
    # Require a checked solver incumbent and a matching lower bound at an
    # optimal termination. This also rejects inconsistencies with the start.
    proved = optimal and candidate_cost == cost and bound is not None and abs(bound - cost) <= 1e-6
    return answer(status, proved, bound)
