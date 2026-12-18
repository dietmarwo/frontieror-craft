"""Offline checker-contract audit. Never used for acceptance or solver selection.

Pass the checker result, the submitted answer and (optionally) a separately
implemented original-unit objective function. The function receives an answer
without its claimed objective. It must compute from decisions and instance data.
A matching diagnostic cannot make a missing official objective deployable.
"""
import argparse
import copy
import json
import math
from pathlib import Path


def finite(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def audit(report, answer, *, instance=None, recompute=None):
    """Report compatibility and independent agreement without modifying inputs."""
    result = {"compatible": False, "diagnostic_match": None}
    if not isinstance(report, dict) or report.get("feasible") is not True:
        return dict(result, reason="checker_rejected")
    if not isinstance(answer, dict) or not finite(answer.get("objective_value")):
        return dict(result, reason="invalid_claim")
    claimed = answer["objective_value"]
    if "computed_objective_value" not in report:
        reason = "missing_computed_objective"
    elif not finite(report["computed_objective_value"]):
        return dict(result, reason="invalid_computed_objective")
    elif report["computed_objective_value"] != claimed:
        return dict(result, reason="objective_disagreement")
    else:
        reason = "ok"
    if recompute is not None:
        decisions = copy.deepcopy(answer)
        del decisions["objective_value"]
        try:
            independent = recompute(copy.deepcopy(instance), decisions)
        except (ArithmeticError, KeyError, IndexError, TypeError, ValueError):
            return dict(result, reason="recomputation_failed", diagnostic_match=False)
        result["diagnostic_match"] = finite(independent) and independent == claimed
        if not result["diagnostic_match"]:
            return dict(result, reason="independent_disagreement")
    return dict(result, compatible=reason == "ok", reason=reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("answer", type=Path)
    args = parser.parse_args()
    result = audit(json.loads(args.report.read_bytes()), json.loads(args.answer.read_bytes()))
    print(json.dumps(result, sort_keys=True))
    return 0 if result["compatible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
