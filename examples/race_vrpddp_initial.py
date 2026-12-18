"""Schedule, independent route checks and paired decision for a timed initial-state race."""

from fractions import Fraction
from itertools import combinations
from statistics import mean, median

ARMS = ("c", "v", "r", "t", "e", "g", "m")
DEADLINES = (2000, 10000)
CASE_COUNT = 32


def order(i: int, ms: int) -> list[str]:
    """Rotate six units, preserving an adjacent C0/M pair in both time cells."""
    if i < 0 or ms not in DEADLINES:
        raise ValueError("expected a nonnegative case index and a registered deadline")
    block, offset = divmod(i, 6)
    pair = ("c", "m")
    if (block + offset + DEADLINES.index(ms)) % 2:
        pair = pair[::-1]
    units = [pair, ("v",), ("r",), ("t",), ("e",), ("g",)]
    return [arm for unit in units[offset:] + units[:offset] for arm in unit]


def verify(d: dict, routes: list[list[int]], cost: int) -> bool:
    """Walk the physical integer matrix using expanded service IDs without depots."""
    try:
        n = d["num_customers"]
        capacity = d["vehicle_capacity"]
        matrix = d["distance_matrix"]
        customers = {row["id"]: row for row in d["customers"]}
        if type(cost) is not int or cost < 0 or not isinstance(routes, list):
            return False
        if len(routes) > n or set(customers) != set(range(1, n + 1)):
            return False
        seen = set()
        total = 0
        for route in routes:
            if not isinstance(route, list) or not route:
                return False
            for service in route:
                if type(service) is not int or not 1 <= service <= 2 * n or service in seen:
                    return False
                seen.add(service)
            load = sum(customers[s]["delivery_demand"] for s in route if s <= n)
            if not 0 <= load <= capacity:
                return False
            previous = previous_site = 0
            for service in route:
                if service <= n and previous == n + service:
                    return False
                site = (service - 1) % n + 1
                if service <= n:
                    load -= customers[site]["delivery_demand"]
                else:
                    load += customers[site]["pickup_demand"]
                if not 0 <= load <= capacity:
                    return False
                arc = matrix[previous_site][site]
                if type(arc) is not int or arc < 0:
                    return False
                total += arc
                previous, previous_site = service, site
            arc = matrix[previous_site][0]
            if type(arc) is not int or arc < 0:
                return False
            total += arc
        return len(seen) == 2 * n and total == cost
    except (IndexError, KeyError, TypeError, ZeroDivisionError):
        return False


def _partition(routes):
    sets = [set(route) for route in routes]
    cover = set().union(*sets)
    if sum(map(len, routes)) != len(cover) or any(not route for route in sets):
        raise ValueError("expected nonempty disjoint routes")
    return sets, cover


def persistence(start, control, final) -> dict:
    """Measure assignment movement after optimal one-to-one route alignment."""
    from scipy.optimize import linear_sum_assignment

    start_sets, cover = _partition(start)
    control_sets, control_cover = _partition(control)
    final_sets, final_cover = _partition(final)
    if cover != control_cover or cover != final_cover:
        raise ValueError("persistence requires identical service covers")

    def distance(left, right):
        if not cover:
            return dict(moved=0, share=None)
        overlap = [[len(a & b) for b in right] for a in left]
        rows, cols = linear_sum_assignment(overlap, maximize=True)
        moved = len(cover) - sum(overlap[i][j] for i, j in zip(rows, cols))
        return dict(moved=moved, share=moved / len(cover))

    return {
        **distance(start_sets, final_sets),
        "vs_control": distance(control_sets, final_sets),
        "start_vs_control": distance(control_sets, start_sets),
        "routes": len(final_sets),
        "services": len(cover),
    }


def pair_persistence(start, other_start, final, *, n):
    """Track trial-only initial route pairs whose two services have distinct physical sites."""
    def pairs(routes):
        return {
            (a, b) for route in routes for a, b in combinations(sorted(route), 2)
            if (a - 1) % n != (b - 1) % n
        }

    unique = pairs(start) - pairs(other_start)
    retained = len(unique & pairs(final))
    return dict(retained=retained, initial=len(unique),
                share=retained / len(unique) if unique else None)


def split_partners(routes, *, n):
    owner = {s: i for i, route in enumerate(routes) for s in route}
    return sum(owner[s] != owner[n + s] for s in range(1, n + 1))


def _stats(gains):
    values = list(gains)
    return dict(
        count=len(values),
        mean=float(mean(values)) if values else None,
        median=float(median(values)) if values else None,
        wins=sum(g > 0 for g in values),
        ties=sum(g == 0 for g in values),
        losses=sum(g < 0 for g in values),
        worst=float(min(values)) if values else None,
        drop_best=float(mean(sorted(values)[:-1])) if len(values) > 1 else None,
    )


def _arm(value):
    if not isinstance(value, str):
        return None
    value = value.lower()
    return "c" if value == "c0" else value


def decide(rows: list[dict], *, independent_checks: dict) -> dict:
    """Apply the preregistered gate to exactly one complete timed panel."""
    failures = []
    cells = {}
    layouts = {}
    if not isinstance(independent_checks, dict):
        independent_checks = {}
        failures.append("independent:not_an_object")
    for check in ("mismatch_free", "memory_cap"):
        if independent_checks.get(check) is not True:
            failures.append(f"independent:{check}")
    failures.extend(f"independent:{check}" for check, passed in independent_checks.items()
                    if passed is not True and check not in ("mismatch_free", "memory_cap"))

    for row in rows:
        if not isinstance(row, dict):
            failures.append("invalid_row_key")
            continue
        case, ms, arm = row.get("case"), row.get("ms"), _arm(row.get("arm"))
        layout = row.get("layout")
        if (not isinstance(case, str) or not case or type(ms) is not int
                or ms not in DEADLINES or arm not in ARMS or layout not in ("C", "U")):
            failures.append("invalid_row_key")
            continue
        key = case, ms, arm
        if key in cells:
            failures.append(f"duplicate:{case}:{ms}:{arm}")
            continue
        cells[key] = row
        if layouts.setdefault(case, layout) != layout:
            failures.append(f"layout_mismatch:{case}")
        if row.get("valid") is not True:
            failures.append(f"invalid:{case}:{ms}:{arm}")
        if row.get("late") is not False:
            failures.append(f"late:{case}:{ms}:{arm}")
        if type(row.get("cost")) is not int or row["cost"] < 0:
            failures.append(f"cost:{case}:{ms}:{arm}")
        if type(row.get("imported")) is not bool:
            failures.append(f"import_status:{case}:{ms}:{arm}")

    missing = [(case, ms, arm) for case in sorted(layouts) for ms in DEADLINES
               for arm in ARMS if (case, ms, arm) not in cells]
    if len(rows) != CASE_COUNT * len(DEADLINES) * len(ARMS) or len(layouts) != CASE_COUNT:
        failures.append("panel_size")
    if missing:
        failures.append("missing_cells")

    report = dict(passed=False, failures=failures, missing=missing, deadlines={})
    for ms in DEADLINES:
        cases = {}
        gains = {arm: {} for arm in ARMS}
        contrasts = {arm: {} for arm in ARMS if arm != "m"}
        imports = {arm: 0 for arm in ARMS}
        for case in sorted(layouts):
            arm_rows = {arm: cells.get((case, ms, arm), {}) for arm in ARMS}
            costs = {arm: row.get("cost") for arm, row in arm_rows.items()}
            for arm, row in arm_rows.items():
                imports[arm] += row.get("imported") is True
            baseline = costs["c"]
            cases[case] = dict(layout=layouts[case], costs=costs, gains={}, contrasts={})
            if type(baseline) is not int or baseline < 0:
                continue
            for arm, cost in costs.items():
                if type(cost) is not int or cost < 0:
                    continue
                if baseline == 0 and cost != 0:
                    failures.append(f"zero_control_loss:{case}:{ms}:{arm}")
                    continue
                gains[arm][case] = Fraction(100 * (baseline - cost), baseline) if baseline else Fraction(0)
                cases[case]["gains"][arm] = float(gains[arm][case])
            for arm in contrasts:
                if case in gains["m"] and case in gains[arm]:
                    contrasts[arm][case] = gains["m"][case] - gains[arm][case]
                    cases[case]["contrasts"][arm] = float(contrasts[arm][case])

        report["deadlines"][ms] = dict(
            cases=cases, imports=imports,
            arms={arm: _stats(values.values()) for arm, values in gains.items()},
            contrasts={arm: _stats(values.values()) for arm, values in contrasts.items()},
            layouts={layout: {
                arm: _stats(gain for case, gain in values.items() if layouts[case] == layout)
                for arm, values in contrasts.items()
            } for layout in ("C", "U")},
        )
        if imports["m"] < 30:
            failures.append(f"m_imports:{ms}")
        primary = list(gains["m"].values())
        if len(primary) != CASE_COUNT:
            failures.append(f"unscored_primary:{ms}")
            continue
        if ms == 2000:
            if mean(primary) < Fraction(-5, 100):
                failures.append("primary_mean:2000")
            continue
        if mean(primary) < Fraction(1, 10):
            failures.append("primary_mean:10000")
        if sum(primary) - max(primary) <= 0:
            failures.append("primary_drop_best:10000")
        if median(primary) < 0:
            failures.append("primary_median:10000")
        wins = [case for case, gain in gains["m"].items() if gain > 0]
        if len(wins) < 6:
            failures.append("primary_wins:10000")
        if {layouts[case] for case in wins} != {"C", "U"}:
            failures.append("primary_win_layouts:10000")
        if min(primary) < -1:
            failures.append("primary_worst:10000")
        for arm in ("v", "r", "t", "e", "g"):
            values = list(contrasts[arm].values())
            if len(values) != CASE_COUNT or sum(values) <= 0:
                failures.append(f"contrast_mean:{arm}:10000")
            if arm in ("v", "r", "e") and (len(values) != CASE_COUNT or sum(values) - max(values) <= 0):
                failures.append(f"contrast_drop_best:{arm}:10000")
    report["passed"] = not failures
    return report
