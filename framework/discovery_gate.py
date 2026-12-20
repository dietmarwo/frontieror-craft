"""Assess paired discovery evidence before replacing an incumbent."""

from fractions import Fraction
import math
from statistics import mean


def _finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _group_rows(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty list of paired rows")
    groups = {}
    cases = {}
    seen = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"Row {index}: expected a paired dictionary")
        case, family, seed, limit = (row.get(key) for key in ("case", "family", "seed", "limit"))
        for key, label in (("case", case), ("family", family)):
            if type(label) is not str or not label.strip():
                raise ValueError(f"Row {index}: invalid {key}")
        if type(seed) is not int:
            raise ValueError(f"Row {index}: invalid seed")
        if not _finite_number(limit) or limit <= 0:
            raise ValueError(f"Row {index}: limit must be finite and positive")
        if (case, seed) in seen:
            raise ValueError(f"Row {index}: duplicate case {case!r} and seed {seed}")
        seen.add((case, seed))
        if cases.setdefault(case, family) != family:
            raise ValueError(f"Row {index}: inconsistent family for case {case!r}")
        for arm in ("base", "trial"):
            run = row.get(arm)
            if not isinstance(run, dict):
                raise ValueError(f"Row {index}: missing or invalid {arm} run")
            for flag in ("valid", "clean"):
                if type(run.get(flag)) is not bool:
                    raise ValueError(f"Row {index}: {arm}.{flag} must be boolean")
            wall = run.get("wall")
            if not _finite_number(wall) or wall < 0:
                raise ValueError(f"Row {index}: {arm}.wall must be finite and nonnegative")
            if "cost" not in run or (run["cost"] is not None and not _finite_number(run["cost"])):
                raise ValueError(f"Row {index}: {arm}.cost must be finite or null")
        groups.setdefault(family, []).append(row)
    return groups


def _safety_issues(run, limit):
    issues = []
    if not run["valid"]:
        issues.append("invalid")
    if not run["clean"]:
        issues.append("unclean")
    if run["wall"] >= limit:
        issues.append("late")
    if run["cost"] is None:
        issues.append("missing cost")
    return issues


def _summarize_family(rows, direction):
    by_case = {}
    failures = []
    unsafe_base_pairs = rescued_pairs = 0
    for row in rows:
        gains = by_case.setdefault(row["case"], [])
        base_issues = _safety_issues(row["base"], row["limit"])
        trial_issues = _safety_issues(row["trial"], row["limit"])
        unsafe_base_pairs += bool(base_issues)
        if trial_issues:
            label = f"{row['family']}/{row['case']} (seed {row['seed']})"
            failures.append(f"{label}: trial is {', '.join(trial_issues)}")
        elif base_issues:
            rescued_pairs += 1
        else:
            baseline = Fraction(row["base"]["cost"])
            trial = Fraction(row["trial"]["cost"])
            gains.append(direction * (trial - baseline) / max(1, abs(baseline)))

    gains = [gain for case in by_case.values() for gain in case]
    case_means = [mean(case) for case in by_case.values() if case]
    return {
        "pairs": len(rows),
        "cases": len(by_case),
        "comparable_pairs": len(gains),
        "comparable_cases": len(case_means),
        "unsafe_base_pairs": unsafe_base_pairs,
        "unsafe_trial_pairs": len(failures),
        "rescued_pairs": rescued_pairs,
        "wins": sum(gain > 0 for gain in gains),
        "ties": sum(gain == 0 for gain in gains),
        "losses": sum(gain < 0 for gain in gains),
        "mean_gain": mean(case_means) if case_means else None,
        "worst_gain": min(gains, default=None),
    }, failures


def assess(rows, *, sense="minimize", min_gain=0.002, max_loss=0.02, min_families=2):
    """Return a JSON-safe promotion decision from matched case-and-seed runs.

    A safe run is valid, clean, has a finite objective, and exits strictly
    before its limit. Gain is (trial cost - base cost) / max(1, abs(base cost))
    for maximization, with the numerator reversed for minimization. The unit
    floor keeps zero and subunit baselines comparable. Gain is a fraction,
    so 0.002 represents 0.2%.

    Average safe pairs first across seeds within a case, then evenly across
    cases within a family, then evenly across families. A pair may lose at
    most min(0.02, max_loss) and a family mean at most min(0.005, max_loss). Promotion
    requires min_families observed, every trial safe, and a positive mean at
    least min_gain. A safe trial that rescues an unsafe base can instead
    promote at a nonnegative comparable mean. Rescued pairs count toward
    reliability and coverage. They have no paired quality score.
    """
    reasons = []
    result = {
        "promote": False, "mode": None, "reasons": reasons,
        "mean_gain": None, "worst_gain": None, "families": {},
        "pairs": 0, "comparable_pairs": 0, "unsafe_base_pairs": 0,
        "unsafe_trial_pairs": 0, "rescued_pairs": 0, "wins": 0, "ties": 0, "losses": 0,
    }
    if type(sense) is not str or sense not in ("minimize", "maximize"):
        reasons.append("sense must be minimize or maximize")
    for name, value in (("min_gain", min_gain), ("max_loss", max_loss)):
        if not _finite_number(value) or value < 0:
            reasons.append(f"{name} must be finite and nonnegative")
    if type(min_families) is not int or min_families < 1:
        reasons.append("min_families must be a positive integer")
    if reasons:
        return result
    try:
        groups = _group_rows(rows)
    except ValueError as error:
        reasons.append(str(error))
        return result

    direction = 1 if sense == "maximize" else -1
    family_floor = min(Fraction(1, 200), Fraction(str(max_loss)))
    pair_floor = min(Fraction(1, 50), Fraction(str(max_loss)))
    family_means = []
    worst = []
    for family, family_rows in sorted(groups.items()):
        summary, failures = _summarize_family(family_rows, direction)
        reasons.extend(failures)
        if summary["mean_gain"] is not None:
            family_means.append(summary["mean_gain"])
            worst.append(summary["worst_gain"])
            if summary["mean_gain"] < -family_floor:
                reasons.append(f"Family {family!r} mean loss exceeds {float(family_floor):g}")
        result["families"][family] = {
            key: float(value) if isinstance(value, Fraction) else value
            for key, value in summary.items()
        }
        for key in ("pairs", "comparable_pairs", "unsafe_base_pairs", "unsafe_trial_pairs",
                    "rescued_pairs", "wins", "ties", "losses"):
            result[key] += summary[key]

    if len(groups) < min_families:
        reasons.append(f"Need at least {min_families} observed families")
    if not family_means:
        reasons.append("Need at least one comparable safe pair")
        return result

    average = mean(family_means)
    worst_gain = min(worst)
    result.update(mean_gain=float(average), worst_gain=float(worst_gain))
    if worst_gain < -pair_floor:
        reasons.append(f"Worst paired loss exceeds {float(pair_floor):g}")
    rescue = result["rescued_pairs"] > 0
    if rescue and average < 0:
        reasons.append("Reliability rescue requires a nonnegative comparable mean gain")
    elif not rescue and (average <= 0 or average < Fraction(str(min_gain))):
        reasons.append(f"Comparable mean gain must be positive and at least {min_gain:g}")
    if not reasons:
        result.update(promote=True, mode="reliability" if rescue else "quality")
    return result
