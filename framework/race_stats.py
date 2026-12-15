"""Summarize paired objective gains and apply the statistical promotion criteria."""

import math
import random
import re
from fractions import Fraction
from statistics import mean


BOOTSTRAP_DRAWS = 4096
BOOTSTRAP_SEED = 0
SIGN_FLIP_DRAWS = 4096
SIGN_FLIP_SEED = 0
STRATUM_LABEL = re.compile(r"[a-z][a-z0-9_-]{0,31}")


def valid_label(label) -> bool:
    """Return whether a value is a valid stratum label."""
    return isinstance(label, str) and STRATUM_LABEL.fullmatch(label) is not None


def _finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _gain(baseline, challenger, direction, index):
    if not all(type(value) is int or _finite_number(value) for value in (baseline, challenger)):
        raise ValueError(f"Pair {index} must contain finite numeric objectives")
    if baseline == 0:
        if challenger == 0:
            return 0.0
        raise ValueError(f"Pair {index} has a zero baseline and a nonzero challenger")

    # Keep the difference and ratio exact until conversion to a reportable float.
    baseline = Fraction(baseline)
    percentage = direction * 100 * (Fraction(challenger) - baseline) / abs(baseline)
    try:
        gain = float(percentage)
    except OverflowError as error:
        raise ValueError(f"Pair {index} gain is outside finite float range") from error
    if gain == 0 and percentage:
        raise ValueError(f"Pair {index} gain is too small to represent")
    return gain


def _interval(gains):
    if gains[0] == gains[-1]:
        return [gains[0], gains[-1]]
    rng = random.Random(BOOTSTRAP_SEED)
    resampled = sorted(mean(rng.choices(gains, k=len(gains))) for _ in range(BOOTSTRAP_DRAWS))
    return [resampled[math.ceil(p * BOOTSTRAP_DRAWS) - 1] for p in (0.025, 0.975)]


def _sign_flip_p(gains):
    ratios = [gain.as_integer_ratio() for gain in gains if gain]
    if not ratios:
        return 1.0

    # Float denominators are powers of two. Compare sums exactly on a common
    # scale, using the negative magnitudes to compare signed totals.
    denominator = max(divisor for _, divisor in ratios)
    weights = [numerator * (denominator // divisor) for numerator, divisor in ratios]
    observed_negative = -sum(weight for weight in weights if weight < 0)
    magnitudes = sorted(map(abs, weights))
    bits_and_magnitudes = [(1 << index, weight) for index, weight in enumerate(magnitudes)]
    rng = random.Random(SIGN_FLIP_SEED)
    extreme = 0
    for _ in range(SIGN_FLIP_DRAWS):
        mask = rng.getrandbits(len(magnitudes))
        negative = sum(weight for bit, weight in bits_and_magnitudes if mask & bit)
        if negative <= observed_negative:
            extreme += 1
    return (extreme + 1) / (SIGN_FLIP_DRAWS + 1)


def summarize(pairs: list[tuple[int | float, int | float]], sense: str) -> dict:
    """Report equal-weight percentage gains for ordered (baseline, challenger) pairs.

    Positive gains favor the challenger, using the absolute baseline as the
    denominator. Two zero objectives tie. A zero baseline with a nonzero
    challenger and invalid or empty evidence raise ValueError for the full stage.
    `without_best_pct` is null for a single pair. The confidence interval uses
    the 2.5th and 97.5th empirical percentiles of fixed-seed bootstrap means,
    resampling whole pairs with replacement. The one-sided sign-flip p-value
    includes ties and adds one to the number of extreme draws and total draws.
    """
    if sense not in ("minimize", "maximize"):
        raise ValueError("Invalid objective sense")
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("A nonempty list of objective pairs is required")
    direction = 1 if sense == "maximize" else -1
    gains = []
    for index, pair in enumerate(pairs, start=1):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError(f"Pair {index} must contain a baseline and a challenger")
        gains.append(_gain(*pair, direction, index))

    ordered = sorted(gains)
    count = len(gains)
    middle = count // 2
    return {
        "gains_pct": gains,
        "wins": sum(gain > 0 for gain in gains),
        "ties": gains.count(0),
        "losses": sum(gain < 0 for gain in gains),
        "mean_pct": mean(ordered),
        "median_pct": ordered[middle] if count % 2 else mean(ordered[middle - 1:middle + 1]),
        "worst_pct": ordered[0],
        "without_best_pct": mean(ordered[:-1]) if count > 1 else None,
        "ci95_pct": _interval(ordered),
        "sign_flip_p": _sign_flip_p(ordered),
    }


def by_stratum(
    pairs: list[tuple[int | float, int | float]], labels: list[str], sense: str
) -> dict[str, dict]:
    """Summarize pairs within each stratum in first-occurrence order."""
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("A nonempty list of objective pairs is required")
    if not isinstance(labels, list) or len(labels) != len(pairs):
        raise ValueError("A list with one stratum label per objective pair is required")
    groups = {}
    for index, (pair, label) in enumerate(zip(pairs, labels), start=1):
        if not valid_label(label):
            raise ValueError(f"Invalid stratum label for pair {index}: {label!r}")
        groups.setdefault(label, []).append(pair)
    return {label: summarize(group, sense) for label, group in groups.items()}


def _valid_summary(summary):
    if not isinstance(summary, dict):
        return False
    gains = summary.get("gains_pct")
    interval = summary.get("ci95_pct")
    if not isinstance(gains, list) or not gains or not all(map(_finite_number, gains)):
        return False
    if not isinstance(interval, list) or len(interval) != 2 or not all(map(_finite_number, interval)):
        return False
    if interval[0] > interval[1]:
        return False
    counts = [summary.get(key) for key in ("wins", "ties", "losses")]
    if any(type(count) is not int or count < 0 for count in counts) or sum(counts) != len(gains):
        return False
    without_best = summary.get("without_best_pct")
    return (
        all(_finite_number(summary.get(key)) for key in ("mean_pct", "median_pct", "worst_pct"))
        and (without_best is None if len(gains) == 1 else _finite_number(without_best))
    )


def gate(blind: dict, repeats: dict, threshold: float = 0.3) -> list[str]:
    """Return reasons to retain the baseline, with repeats evaluated separately.

    The caller supplies the complete stage summaries after checking trial
    coverage and independent checker verdicts.
    """
    if not _finite_number(threshold) or threshold < 0:
        return ["Promotion threshold must be a finite nonnegative percentage"]

    reasons = []
    if not _valid_summary(blind):
        reasons.append("Blind validation summary is missing or invalid")
    else:
        if blind["mean_pct"] < threshold:
            reasons.append(f"Blind mean gain is below {threshold:g}%")
        if blind["median_pct"] < 0:
            reasons.append("Blind median gain is negative")
        if blind["without_best_pct"] is None or blind["without_best_pct"] <= 0:
            reasons.append("Blind mean gain after removing the strongest case must be positive")
        if blind["ci95_pct"][0] <= 0:
            reasons.append("Blind 95% confidence interval must have a positive lower bound")
    if not _valid_summary(repeats):
        reasons.append("Repetition summary is missing or invalid")
    elif repeats["mean_pct"] < 0:
        reasons.append("Repeated cases have a negative mean gain")
    return reasons
