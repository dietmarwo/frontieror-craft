"""Measure the effects of proposed edits with an exact subset experiment."""

from decimal import Decimal
from fractions import Fraction
from itertools import combinations
import math
from operator import gt, lt


def _checked_cost(cost, subset):
    if cost is None or isinstance(cost, Fraction) or type(cost) is int:
        return cost
    if isinstance(cost, Decimal) and cost.is_finite():
        return cost
    if type(cost) is float and math.isfinite(cost):
        return cost
    raise ValueError(f"expected a finite real cost or None for edits {subset!r}")


def _gain(baseline, cost, direction):
    if baseline is None or cost is None:
        return None
    left, right = (baseline, cost) if direction == "min" else (cost, baseline)
    if type(left) is type(right) is int:
        return left - right
    if type(left) is type(right) is float:
        difference = left - right
        if math.isfinite(difference):
            return difference
    difference = Fraction(left) - Fraction(right)
    return difference.numerator if difference.denominator == 1 else difference


def diagnose_edits(changes, evaluate, *, direction="min", max_evaluations):
    """Evaluate all subsets once within the required evaluation budget.

    The evaluator takes a tuple of edit names in input order. It independently
    checks the selected edits and returns a finite int, float, Fraction or
    Decimal objective, or None when the subset is infeasible.

    The baseline is the empty subset. Gains are positive for improvements
    and unavailable when the baseline or the subset is infeasible. Integer
    gains stay exact. Mixed or overflowing arithmetic uses exact fractions.

    Subsets are ordered by cardinality and then input order. Tied objectives
    favor the first subset in that order. The smallest improving subset
    selects the best objective among all improvements of minimum size.
    """
    if direction not in ("min", "max"):
        raise ValueError("direction must be 'min' or 'max'")
    if type(max_evaluations) is not int or max_evaluations < 1:
        raise ValueError("max_evaluations must be a positive integer")
    if isinstance(changes, (str, bytes)):
        raise ValueError("changes must be a collection of edit names")
    names = tuple(changes)
    if any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("edit names must be nonempty strings")
    if len(set(names)) != len(names):
        raise ValueError("edit names must be unique")
    if len(names) >= max_evaluations.bit_length():
        raise ValueError("all subsets would exceed max_evaluations")

    better = lt if direction == "min" else gt
    baseline_cost = best = smallest_improving = None
    feasible = 0
    singleton_gains = {}
    rows = []

    for size in range(len(names) + 1):
        for subset in combinations(names, size):
            cost = _checked_cost(evaluate(subset), subset)
            if not subset:
                baseline_cost = cost
            gain = _gain(baseline_cost, cost, direction)
            row = dict(changes=subset, cost=cost, gain=gain)
            rows.append(row)
            if size == 1:
                singleton_gains[subset[0]] = gain
            if cost is None:
                continue
            feasible += 1
            if best is None or better(cost, best["cost"]):
                best = row
            if baseline_cost is not None and better(cost, baseline_cost):
                if smallest_improving is None or (
                    size == len(smallest_improving["changes"])
                    and better(cost, smallest_improving["cost"])
                ):
                    smallest_improving = row

    return dict(
        direction=direction, evaluations=len(rows), feasible=feasible, infeasible=len(rows) - feasible,
        baseline=rows[0], full=rows[-1], best=best, smallest_improving=smallest_improving,
        singleton_gains=singleton_gains, subsets=rows,
    )
