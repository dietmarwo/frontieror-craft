"""Published checker diagnostics shared by offline gates and assembled solvers."""
import json
import math
import re


def finite_objective(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def read_checker_report(path):
    """Reject ambiguous JSON. A nonfinite number outside the objective fields is the checker's business."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate checker report key")
            result[key] = value
        return result

    if not path.is_file() or path.is_symlink():
        raise ValueError("missing regular checker report")
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=pairs)
    except RecursionError as error:
        raise ValueError("checker report nesting exceeds parser limit") from error


class CheckerIssue(ValueError):
    """Only a separately executed published checker can support operational advice."""

    def __init__(self, code):
        self.code = code
        self.warning = None
        super().__init__(f"independent checker rejected output [{code}]")


def check_verdict(report):
    if not isinstance(report, dict) or type(report.get("feasible")) is not bool:
        raise CheckerIssue("malformed-verdict")
    if not report["feasible"]:
        raise CheckerIssue("infeasible")


def verdict_warning(report):
    """Name a feasible verdict that also lists violations. The evaluator follows the verdict,
    so this is for a person to read and never a reason to withhold an answer."""
    try:
        listed = isinstance(report, dict) and report.get("feasible") is True and bool(report.get("violations"))
    except Exception:
        listed = True
    return "feasible-with-violations" if listed else None


_ALTERNATE = re.compile(r"(?:(?:actual|calculated|computed|recomputed|total|true|verified)_)?"
                        r"(?:objective(?:_value)?|cost|profit|reward|score)")


def _nested_field(report):
    pending = list(report.values())
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if "computed_objective_value" in value:
                return True
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return False


def checker_objective_report(report, objective, *, allow_missing=False, allow_rehearsal=False):
    """Return evidence for a passing report. Never rank by an alternate key."""
    check_verdict(report)
    if "rehearsal_only" in report and not allow_rehearsal:
        raise CheckerIssue("rehearsal-adapter")
    if not finite_objective(objective):
        raise CheckerIssue("invalid-claim")
    if "computed_objective_value" not in report:
        # A possible renamed field requires inspection, not a silent downgrade.
        # An explicit floor-only opt-in already made that decision.
        if not allow_missing and (_nested_field(report) or any(
                isinstance(k, str) and _ALTERNATE.fullmatch(k.lower()) for k in report)):
            raise CheckerIssue("alternate-objective-key")
        if "reported_objective_value" in report:
            claimed = report["reported_objective_value"]
            if not finite_objective(claimed) or claimed != objective:
                raise CheckerIssue("invalid-reported-objective")
        if not allow_missing:
            raise CheckerIssue("missing-objective")
        return "feasibility-only"
    computed = report["computed_objective_value"]
    if computed is None:
        raise CheckerIssue("null-objective")
    if not finite_objective(computed):
        raise CheckerIssue("malformed-objective")
    if computed != objective:
        raise CheckerIssue("objective-mismatch")
    return "computed"
