"""Classify checked counterexamples before spending on algorithm development."""
from fractions import Fraction
import re

from discovery_gate import _finite_number, _group_rows, _safety_issues


def validate(policy):
    required = {"reference", "panel_sha256", "min_gain"}
    if (not isinstance(policy, dict) or not required <= policy.keys()
            or policy.keys() - required - {"min_cases", "reference_limit"}):
        raise ValueError("failure_discovery requires reference, panel_sha256 and min_gain")
    if not isinstance(policy["reference"], str) or not policy["reference"].strip():
        raise ValueError("expected a failure discovery reference solver")
    if not re.fullmatch("[0-9a-f]{64}", str(policy["panel_sha256"])):
        raise ValueError("expected a failure panel digest")
    thresholds(policy["min_gain"], policy.get("min_cases", 1), policy.get("reference_limit"))


def thresholds(min_gain, min_cases, reference_limit):
    if not _finite_number(min_gain) or min_gain <= 0 or type(min_cases) is not int or min_cases < 1:
        raise ValueError("invalid failure threshold")
    if reference_limit is not None and (type(reference_limit) is not int or reference_limit <= 0):
        raise ValueError("invalid reference limit")


def _exact(value):
    """Order and compare objectives as written in JSON, never by their binary approximation."""
    return Fraction(str(value))


def classify(rows, *, min_gain, sense="minimize", min_cases=1, reference_limit=None, strata=None):
    """One case per input. Feasible references can prove room without proving optimality."""
    if sense not in ("minimize", "maximize"):
        raise ValueError("invalid failure objective sense")
    thresholds(min_gain, min_cases, reference_limit)
    _group_rows(rows)
    sign = 1 if sense == "maximize" else -1
    cases, names = {}, {}
    for row in rows:
        case, sha = row["case"], row.get("input_sha256")
        if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
            raise ValueError("invalid failure input digest")
        if names.setdefault(sha, case) != case:
            raise ValueError("aliased failure input")
        if row.get("split", "failure") != "failure":
            raise ValueError("only the failure split may authorize development")
        cases.setdefault(case, []).append(row)

    ledger = []
    for case, group in sorted(cases.items()):
        first = group[0]
        if any((r["input_sha256"], r["limit"]) != (first["input_sha256"], first["limit"])
               for r in group):
            raise ValueError("changed input or budget across failure repeats")
        bases, trials, bounds = [], [], []
        for r in group:
            if not _safety_issues(r["base"], r["limit"]):
                bases.append(r["base"]["cost"])
            if not _safety_issues(r["trial"], reference_limit or r["limit"]):
                trials.append(r["trial"]["cost"])
            if "bound" in r:
                bound = r["bound"]
                if (not isinstance(bound, dict) or set(bound) != {"scope", "value"}
                        or bound["scope"] not in ("global", "restricted")
                        or not _finite_number(bound["value"])):
                    raise ValueError("invalid failure bound")
                if bound["scope"] == "global":
                    bounds.append(bound["value"])

        def best(values):
            return max(values, key=lambda x: sign * _exact(x), default=None)

        base, trial = best(bases), best(trials)
        bound = min(bounds, key=lambda x: sign * _exact(x), default=None)
        if bound is not None and any(sign * _exact(x) > sign * _exact(bound) for x in bases + trials):
            raise ValueError("global bound contradicts a checked feasible objective")
        entry = dict(case=case, family=first["family"], input_sha256=first["input_sha256"],
                     valid_bases=len(bases), valid_references=len(trials), base=base,
                     reference=trial, global_bound=bound, status="unresolved")
        if strata is not None:
            from distribution_calibration import stratum

            entry.update(stratum=first["stratum"], limit=first["limit"])
        if strata is not None and stratum(first) not in strata:
            entry["reason"] = "outside the calibrated distribution"
        elif len(bases) != len(group):
            entry["reason"] = "repair baseline or measurement failures"
        else:
            # Compare decimal inputs exactly, including equality at the target.
            b = _exact(base)
            threshold = _exact(min_gain) * max(1, abs(b))

            def reaches(value):
                return value is not None and sign * (_exact(value) - b) >= threshold

            if bound is not None and not reaches(bound):
                entry.update(status="ruled_out", reason="global bound excludes the target")
            elif reaches(trial) and len(bases) >= 2:
                entry.update(status="witness", reason="checked reference beats the best repeated baseline")
            elif reaches(trial):
                entry["reason"] = "repeat the baseline"
            else:
                entry["reason"] = "strengthen the reference or bound, or broaden the bank"
        ledger.append(entry)
    counts = {label: sum(e["status"] == label for e in ledger)
              for label in ("witness", "ruled_out", "unresolved")}
    return dict(allow=counts["witness"] >= min_cases, counts=counts, cases=ledger,
                min_gain=min_gain, min_cases=min_cases, sense=sense)


def brief(decision, decision_sha256):
    covered = [c for c in decision["cases"] if c["status"] == "witness"]
    result = dict(witnesses=decision["counts"]["witness"],
                  families=sorted({c["family"] for c in covered}),
                  min_gain=decision["min_gain"], decision_sha256=decision_sha256)
    if covered and "stratum" in covered[0]:
        result["strata"] = [dict(family=family, stratum=stratum, limit=limit)
                            for family, stratum, limit in sorted({
                                (c["family"], c["stratum"], c["limit"]) for c in covered
                            })]
    return result
