"""Evaluate the paired stagnation experiment using exact arithmetic."""

from collections import Counter
from fractions import Fraction
import json
from statistics import median


ARMS = ("c", "shadow", "mut", "x")
DEADLINES = (2000, 10000)
LAYOUTS = ("C", "U")
SIZES = (100, 199)
MAX_HWM_KIB = 131072


def _summarize(values):
    count = len(values)
    return {
        "mean_pct": sum(values) / count,
        "median_pct": median(values),
        "drop_best_mean_pct": (sum(values) - max(values)) / (count - 1),
        "worst_pct": min(values),
        "wins": sum(value > 0 for value in values),
        "ties": sum(value == 0 for value in values),
        "losses": sum(value < 0 for value in values),
    }


def _json_summary(summary):
    return {
        key: float(value) if isinstance(value, Fraction) else value
        for key, value in summary.items()
    }


def decide(rows):
    """Return the screen verdict, validation failures, and paired gain statistics."""
    failures = []
    if not isinstance(rows, list):
        return {"passed": False, "failures": ["rows must be a list"]}
    paired = {}
    case_groups = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            failures.append(f"row {index}: expected a dictionary")
            continue
        case = row.get("case")
        layout = row.get("layout")
        size = row.get("n")
        arm = row.get("arm")
        deadline = row.get("ms")
        if (type(case) not in (str, int) or case == "" or layout not in LAYOUTS
                or type(size) is not int or size not in SIZES
                or arm not in ARMS or type(deadline) is not int
                or deadline not in DEADLINES):
            failures.append(f"row {index}: invalid case, layout, size, arm, or deadline")
            continue
        key = (case, arm, deadline)
        if key in paired:
            failures.append(f"row {index}: duplicate case, arm, and deadline {key!r}")
        paired[key] = row
        group = (layout, size)
        if case_groups.setdefault(case, group) != group:
            failures.append(f"row {index}: inconsistent layout or size for case {case!r}")
        for flag in ("valid", "reaped"):
            if row.get(flag) is not True:
                failures.append(f"row {index}: {flag} must be true")
        limits = {"cost": (1, None), "us": (1, deadline * 1000),
                  "hwm_kib": (1, MAX_HWM_KIB)}
        for field, (lower, upper) in limits.items():
            value = row.get(field)
            if type(value) is not int or value < lower or (upper is not None and value > upper):
                failures.append(f"row {index}: invalid {field}")
        stats = row.get("stats")
        adoptions = stats.get("adoptions") if isinstance(stats, dict) else None
        if type(adoptions) is not int or adoptions < 0:
            failures.append(f"row {index}: invalid adoption count")

    if len(rows) != 32 * len(ARMS) * len(DEADLINES):
        failures.append("expected 256 rows")
    if len(case_groups) != 32:
        failures.append("expected 32 distinct cases")
    counts = Counter(case_groups.values())
    if any(counts[layout, size] != 8 for layout in LAYOUTS for size in SIZES):
        failures.append("expected eight distinct cases in each layout and size group")
    if any((case, arm, deadline) not in paired for case in case_groups
           for arm in ARMS for deadline in DEADLINES):
        failures.append("missing paired observations")
    if failures:
        return {"passed": False, "failures": failures}

    def gain(case, arm, deadline):
        baseline = paired[case, "c", deadline]["cost"]
        comparison = paired[case, arm, deadline]["cost"]
        candidate = paired[case, "x", deadline]["cost"]
        return Fraction(100 * (comparison - candidate), baseline)

    def require(condition, message):
        if not condition:
            failures.append(message)

    aggregates = {}
    for deadline in DEADLINES:
        gains = {case: gain(case, "c", deadline) for case in case_groups}
        baseline_summary = _summarize(list(gains.values()))
        adoption_count = sum(paired[case, "x", deadline]["stats"]["adoptions"] > 0
                             for case in case_groups)
        winning_layouts = sorted({case_groups[case][0] for case, value in gains.items()
                                  if value > 0})
        deadline_stats = {
            "x_vs_c": _json_summary(baseline_summary),
            "x_adopting_cases": adoption_count,
            "winning_layouts": winning_layouts,
        }
        aggregates[str(deadline)] = deadline_stats
        require(adoption_count >= 16, f"{deadline} ms: fewer than 16 adopting x cases")
        threshold = Fraction(-1, 20) if deadline == 2000 else Fraction(1, 10)
        require(baseline_summary["mean_pct"] >= threshold,
                f"{deadline} ms: x vs c mean gain below {float(threshold):.2f}%")
        if deadline == 2000:
            continue

        require(baseline_summary["median_pct"] >= 0, "10000 ms: x vs c median is negative")
        require(baseline_summary["drop_best_mean_pct"] > 0,
                "10000 ms: x vs c mean after dropping best is nonpositive")
        require(baseline_summary["wins"] >= 6, "10000 ms: x vs c has fewer than six wins")
        require(len(winning_layouts) == len(LAYOUTS),
                "10000 ms: x vs c wins do not cover both layouts")
        require(baseline_summary["worst_pct"] >= -1, "10000 ms: x vs c worst gain below -1%")

        subgroup = _summarize([value for case, value in gains.items()
                               if case_groups[case][1] == 199])
        deadline_stats["x_vs_c_n199"] = _json_summary(subgroup)
        comparisons = [("x vs c at n=199", subgroup)]
        for arm in ("mut", "shadow"):
            summary = _summarize([gain(case, arm, deadline) for case in case_groups])
            deadline_stats[f"x_vs_{arm}"] = _json_summary(summary)
            comparisons.append((f"x vs {arm}", summary))
        for name, summary in comparisons:
            require(summary["mean_pct"] > 0, f"10000 ms: {name} mean is nonpositive")
            require(summary["drop_best_mean_pct"] > 0,
                    f"10000 ms: {name} mean after dropping best is nonpositive")
    return {"passed": not failures, "failures": failures, "aggregates": aggregates}


def decide_text(text):
    """Apply ``decide`` to JSON text. Malformed JSON is a rejection with a message."""
    try:
        rows = json.loads(text)
    except ValueError as error:
        return {"passed": False, "failures": [f"invalid JSON: {error}"]}
    return decide(rows)


if __name__ == "__main__":
    import sys

    result = decide_text(sys.stdin.read())
    print(json.dumps(result, indent=2, allow_nan=False))
    sys.exit(0 if result["passed"] else 1)
