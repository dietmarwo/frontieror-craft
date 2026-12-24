"""Summarize checked solver starts for independent discovery studies."""

from fractions import Fraction
from math import comb
from statistics import mean, median

from discovery_gate import _finite_number, _safety_issues


_PREFIXES = (1, 2, 4, 8)
_FIELDS = {"case", "method", "seed", "limit", "budget", "cpus", "valid", "clean", "wall", "cost"}
_ISSUES = ("invalid", "unclean", "late", "missing wall", "missing cost")
_OUTCOMES = ("win", "tie", "loss", "rescue", "feasibility_loss", "both_unsafe", "missing_base")


def _exact(value):
    return Fraction(str(value))


def _numeric(value):
    if value is None:
        return None
    if value.denominator == 1:
        return value.numerator
    try:
        return float(value)
    except OverflowError as error:
        raise ValueError("portfolio statistic cannot be represented as a finite number") from error


def _resources(row):
    return row["limit"], row["budget"], row["cpus"]


def _group(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty list of portfolio rows")
    cases = {}
    for index, row in enumerate(rows, 1):
        prefix = f"portfolio row {index}"
        if not isinstance(row, dict) or set(row) != _FIELDS:
            raise ValueError(f"{prefix}: invalid fields")
        for field in ("case", "method"):
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError(f"{prefix}: invalid {field}")
        for field in ("limit", "budget"):
            if not _finite_number(row[field]) or row[field] <= 0:
                raise ValueError(f"{prefix}: {field} must be finite and positive")
        if type(row["cpus"]) is not int or row["cpus"] < 1:
            raise ValueError(f"{prefix}: cpus must be a positive integer")
        if type(row["seed"]) is not int:
            raise ValueError(f"{prefix}: seed must be an integer")
        for field in ("valid", "clean"):
            if type(row[field]) is not bool:
                raise ValueError(f"{prefix}: {field} must be boolean")
        if row["wall"] is not None and (not _finite_number(row["wall"]) or row["wall"] < 0):
            raise ValueError(f"{prefix}: wall must be finite and nonnegative or null")
        if row["cost"] is not None and not _finite_number(row["cost"]):
            raise ValueError(f"{prefix}: cost must be finite or null")

        group = cases.setdefault(row["case"], {}).setdefault(row["method"], {})
        if row["seed"] in group:
            raise ValueError(f"{prefix}: duplicate seed within a case and method")
        if group and row["method"] == "base":
            raise ValueError(f"{prefix}: expected one incumbent start per case")
        if group and _resources(row) != _resources(next(iter(group.values()))):
            raise ValueError(f"{prefix}: changed resources within a case and method")
        group[row["seed"]] = row
    return cases


def _start(row):
    start = {key: value for key, value in row.items() if key not in ("case", "method")}
    # Missing wall measurements can never count as timely.
    safety_row = start if start["wall"] is not None else dict(start, wall=0)
    issues = _safety_issues(safety_row, start["limit"])
    if start["wall"] is None:
        issues.append("missing wall")
    return dict(start, accepted=not issues, issues=issues)


def _accepted_cost(start):
    return start["cost"] if start and start["accepted"] else None


def _gain(cost, base, direction):
    if cost is None or base is None:
        return None
    return direction * (_exact(cost) - _exact(base)) / max(1, abs(_exact(base)))


def _best(costs, direction):
    return max(costs, key=lambda cost: direction * _exact(cost), default=None)


def _outcome(best, base, gain):
    if base is None:
        return "missing_base"
    if not base["accepted"]:
        return "both_unsafe" if best is None else "rescue"
    if best is None:
        return "feasibility_loss"
    if gain:
        return "win" if gain > 0 else "loss"
    return "tie"


def _material(outcome, gain, threshold):
    """Whether a result matters. A tie and a difference below the threshold are both flat."""
    if outcome in ("missing_base", "both_unsafe"):
        return None
    if outcome == "rescue" or (gain is not None and gain >= threshold):
        return "win"
    return "loss" if outcome == "feasibility_loss" or gain <= -threshold else "flat"


def _nominal_effort(start, count):
    return _exact(start["budget"]) * start["cpus"] * count


def _budget_relation(effort, base):
    if base is None:
        return "missing_base"
    baseline = _nominal_effort(base, 1)
    if effort == baseline:
        return "equal"
    return "additional" if effort > baseline else "lower"


def _sample_rate(size, hits, count):
    draws = comb(size, count)
    return _numeric(Fraction(draws - comb(size - hits, count), draws))


def _window(starts, count, base, direction, threshold):
    prefix = starts[:count]
    costs = [s["cost"] for s in prefix if s["accepted"]]
    best = _best(costs, direction)
    median_cost = median([_exact(cost) for cost in costs]) if costs else None
    base_cost = _accepted_cost(base)
    best_gain = _gain(best, base_cost, direction)
    median_gain = None if median_cost is None else _gain(median_cost, base_cost, direction)
    effort = _nominal_effort(prefix[0], count)
    walls = [_exact(s["wall"]) for s in prefix if s["wall"] is not None]
    budget = _budget_relation(effort, base)
    outcome = _outcome(best, base, best_gain)
    observed_hit = hit_rate = best_of_k_hit_rate = rescue_rate = None
    if base_cost is not None:
        hits = [s["accepted"] and _gain(s["cost"], base_cost, direction) >= threshold for s in starts]
        observed_hit = any(hits[:count])
        hit_rate = sum(hits[:count]) / count
        best_of_k_hit_rate = _sample_rate(len(starts), sum(hits), count)
    elif base is not None:
        rescue_rate = len(costs) / count
    return dict(
        count=count, seeds=[s["seed"] for s in prefix], accepted=len(costs), unsafe=count - len(costs),
        safety_counts={issue: sum(issue in s["issues"] for s in prefix) for issue in _ISSUES},
        best_cost=best, median_cost=_numeric(median_cost), best_gain=_numeric(best_gain),
        median_gain=_numeric(median_gain), outcome=outcome, material=_material(outcome, best_gain, threshold),
        observed_material_hit=observed_hit, start_hit_rate=hit_rate, best_of_k_hit_rate=best_of_k_hit_rate,
        start_rescue_rate=rescue_rate, nominal_cpu_seconds=_numeric(effort), budget_relation=budget,
        same_cpus=None if base is None else prefix[0]["cpus"] == base["cpus"],
        same_process_limit=None if base is None else prefix[0]["limit"] == base["limit"],
        measured_wall_s=dict(count=len(walls), sum=_numeric(sum(walls)) if walls else None,
                             median=_numeric(median(walls)) if walls else None,
                             maximum=_numeric(max(walls)) if walls else None),
    )


def _spread(costs, scale):
    values = [_exact(cost) for cost in costs]
    return (max(values) - min(values)) / scale if len(values) > 1 else Fraction(0)


def _case(groups, direction, threshold):
    base = _start(next(iter(groups["base"].values()))) if "base" in groups else None
    base_cost = _accepted_cost(base)
    methods = {}
    costs = {"base": base_cost} if base_cost is not None else {}
    for method, group in sorted(groups.items()):
        if method == "base":
            continue
        starts = [_start(row) for row in group.values()]
        full = _window(starts, len(starts), base, direction, threshold)
        if full["best_cost"] is not None:
            costs[method] = full["best_cost"]
        prefixes = {str(k): full if k == len(starts) else _window(starts, k, base, direction, threshold)
                    for k in _PREFIXES if k <= len(starts)}
        methods[method] = dict(starts=starts, prefixes=prefixes, full=full)

    best = _best(costs.values(), direction)
    gain = _gain(best, base_cost, direction)
    rescue = base is not None and base_cost is None and best is not None
    scale_cost = base_cost if base_cost is not None else best
    scale = max(1, abs(_exact(scale_cost))) if scale_cost is not None else 1
    sensitivities = []
    contributions = {}
    for method, entry in methods.items():
        accepted = [s["cost"] for s in entry["starts"] if s["accepted"]]
        spread = _spread(accepted, scale)
        entry.update(seed_spread=_numeric(spread), repeats_with_answers=len(accepted),
                     feasibility_varies=0 < len(accepted) < len(entry["starts"]))
        sensitivities.append(spread)
        without = _best((cost for name, cost in costs.items() if name != method), direction)
        marginal = None if without is None else direction * (_exact(best) - _exact(without)) / scale
        contributions[method] = dict(best_cost_without_method=without, marginal_gain=_numeric(marginal),
                                     unique_rescue=rescue and without is None)

    return dict(base=base, methods=methods, headroom=_numeric(max(Fraction(0), gain or 0)),
                disagreement=_numeric(_spread(costs.values(), scale)),
                sensitivity=_numeric(max(sensitivities, default=Fraction(0))), rescue=rescue,
                methods_with_answers=len(costs),
                oracle=dict(best_cost=best, gain_over_base=_numeric(gain), rescue=rescue,
                            winning_methods=sorted(method for method, cost in costs.items()
                                                   if _exact(cost) == _exact(best)),
                            marginal_contributions=contributions))


def _summarize(windows):
    by_budget = {}
    for case, window in windows.items():
        by_budget.setdefault(window["budget_relation"], {})[case] = window
    summary = {}
    for relation, group in sorted(by_budget.items()):
        outcomes = {status: [case for case, window in group.items() if window["outcome"] == status]
                    for status in _OUTCOMES}
        gains = [_exact(w["best_gain"]) for w in group.values() if w["best_gain"] is not None]
        probabilities = [w["best_of_k_hit_rate"] for w in group.values() if w["best_of_k_hit_rate"] is not None]
        hit_cases = [case for case, window in group.items() if window["observed_material_hit"]]
        summary[relation] = dict(
            cases=list(group), outcomes=outcomes, comparable_cases=len(gains),
            median_best_gain=_numeric(median(gains)) if gains else None,
            material_hit_cases=hit_cases, material_hit_rate=len(hit_cases) / len(probabilities) if probabilities else None,
            mean_empirical_best_of_k_hit_rate=mean(probabilities) if probabilities else None,
            unsafe_cases=[case for case, window in group.items() if window["unsafe"]],
            late_cases=[case for case, window in group.items() if window["safety_counts"]["late"]],
            missing_measurement_cases=[case for case, window in group.items()
                                       if window["safety_counts"]["missing wall"] or window["safety_counts"]["missing cost"]],
        )
    return summary


def analyze(rows, *, sense="minimize", min_gain=0.03):
    """Compare safe starts in frozen row order, within each case and method.

    A material hit gains at least min_gain relative to max(1, abs(base)).
    The start hit rate includes failed starts in its denominator. The expected
    best-of-k hit rate is the fraction of equally likely size-k subsets of the
    observed seed bank containing a hit. It describes these seeds only. The
    frozen prefix and full schedule are reported independently of this rate.
    Cost statistics use only accepted starts. Missing methods and incumbents
    describe the supplied rows, with no inference about the intended schedule.

    Nominal CPU-seconds are allocated budget times CPUs times starts. Measured
    walls describe individual runs and their sum. Equal nominal effort can have
    different process limits and CPU allocations. Oracle and spread statistics
    use all eligible observed costs, including outcomes at unequal budgets.
    Method disagreement uses each method's best cost and counts the incumbent.
    Seed sensitivity is the greatest within-method cost range. Both use the
    incumbent's scale when available and the overall best cost's scale otherwise.
    A deployment claim requires an executed schedule with a real shared budget.
    """
    if sense not in ("minimize", "maximize"):
        raise ValueError("sense must be minimize or maximize")
    if not _finite_number(min_gain) or min_gain <= 0:
        raise ValueError("min_gain must be finite and positive")
    direction = 1 if sense == "maximize" else -1
    cases = {case: _case(groups, direction, _exact(min_gain)) for case, groups in sorted(_group(rows).items())}
    summary = {}
    for method in sorted({name for entry in cases.values() for name in entry["methods"]}):
        available = {case: entry["methods"][method] for case, entry in cases.items() if method in entry["methods"]}
        summary[method] = dict(
            missing_cases=sorted(cases.keys() - available.keys()),
            full=_summarize({case: entry["full"] for case, entry in available.items()}),
            prefixes={str(k): _summarize({case: entry["prefixes"][str(k)] for case, entry in available.items()
                                         if str(k) in entry["prefixes"]}) for k in _PREFIXES
                      if any(str(k) in entry["prefixes"] for entry in available.values())},
            uniquely_rescued_cases=[case for case in available
                                    if cases[case]["oracle"]["marginal_contributions"][method]["unique_rescue"]],
            positive_marginal_cases=[case for case in available
                                     if (cases[case]["oracle"]["marginal_contributions"][method]["marginal_gain"] or 0) > 0],
        )
    return dict(sense=sense, min_gain=min_gain, diagnostic_only=True, cases=cases,
                summary=dict(case_count=len(cases), methods=summary,
                             missing_base_cases=[case for case, entry in cases.items() if entry["base"] is None],
                             unsafe_base_cases=[case for case, entry in cases.items()
                                                if entry["base"] is not None and not entry["base"]["accepted"]],
                             rescued_cases=[case for case, entry in cases.items() if entry["rescue"]]))
