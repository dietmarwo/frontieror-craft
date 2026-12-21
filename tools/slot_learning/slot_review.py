"""Review a completed round submission against explicit per-problem baselines offline."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import mean

PENDING = "PENDING"
BINDING = ("algorithms", "archive_sha256", "baseline_algorithms", "changed", "controls", "problems",
           "reserved", "stage", "unreserved_after_this_slot")


def plan_digest(plan):
    """Hash of everything a frozen plan commits to, apart from the candidate's ID and context."""
    contexts = plan.get("contexts")
    if not isinstance(contexts, dict):
        raise ValueError("Expected plan contexts object")
    candidate = plan.get("candidate_id")
    bound = {key: plan[key] for key in BINDING if key in plan}
    bound["baseline_contexts"] = {key: value for key, value in contexts.items()
                                  if key not in (PENDING, str(candidate))}
    return hashlib.sha256(json.dumps(bound, sort_keys=True, ensure_ascii=True,
                                     allow_nan=False).encode()).hexdigest()


def submission_id(value):
    if type(value) is int or isinstance(value, str) and value.strip():
        return str(value)
    raise ValueError("Expected an integer or nonempty string submission ID")


def text_present(value):
    return isinstance(value, str) and bool(value.strip())


def finite_score(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def solver_hash(entry, slug):
    algorithms = entry.get("algorithms")
    value = algorithms.get(slug) if isinstance(algorithms, dict) else None
    return value if is_sha256(value) else None


def is_sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def result(entry):
    value = entry.get("result")
    return value if isinstance(value, dict) else {}


def private_rows(entry, slug):
    problems = result(entry).get("problems")
    if not isinstance(problems, list):
        return {}, "missing_problem_results"
    matches = [item for item in problems if isinstance(item, dict) and item.get("slug") == slug]
    if len(matches) != 1:
        return {}, "duplicate_problem" if matches else "missing_problem"
    instances = matches[0].get("instances")
    if not isinstance(instances, list):
        return {}, "missing_instances"
    rows = {}
    issue = None
    for item in instances:
        if not isinstance(item, dict) or not text_present(item.get("set")):
            issue = "invalid_instance_identity"
            continue
        if item["set"] != "private":
            continue
        name = item.get("name")
        if not text_present(name):
            issue = "invalid_instance_identity"
            continue
        if name in rows:
            rows[name] = {"score": None, "status": "duplicate"}
            issue = "duplicate_private_instance"
            continue
        score = item.get("score")
        if item.get("error") or item.get("status") in ("failed", "error", "invalid", "timeout", "timed_out"):
            rows[name] = {"score": None, "status": "failed"}
        elif not finite_score(score):
            rows[name] = {"score": None, "status": "missing_score"}
        else:
            rows[name] = {"score": score, "status": "zero" if score == 0 else "scored"}
    return rows, issue if rows or issue else "missing_private_instances"


def compare(candidate, baseline, slug, candidate_context, baseline_context, hypothesis):
    hashes = {side: solver_hash(entry, slug)
              for side, entry in (("candidate", candidate), ("baseline", baseline))}
    same_solver = None if None in hashes.values() else hashes["candidate"] == hashes["baseline"]
    if same_solver is False and not text_present(hypothesis):
        raise ValueError(f"{slug}: changed solver needs one hypothesis")
    if same_solver is True and hypothesis is not None:
        raise ValueError(f"{slug}: unchanged solver is a control and cannot have a hypothesis")

    issues = []
    if not text_present(candidate_context) or not text_present(baseline_context):
        issues.append("missing_deployment_context")
    elif candidate_context != baseline_context:
        issues.append("deployment_context_changed")
    for side, key in hashes.items():
        if key is None:
            issues.append(f"{side}_missing_algorithm_sha256")
    if not baseline:
        issues.append("baseline_not_found")
    elif result(baseline).get("status") != "completed":
        issues.append("baseline_not_completed")

    candidate_rows, candidate_issue = private_rows(candidate, slug)
    baseline_rows, baseline_issue = private_rows(baseline, slug)
    for side, issue in (("candidate", candidate_issue), ("baseline", baseline_issue)):
        if issue:
            issues.append(f"{side}_{issue}")
    can_compare = not issues
    same_set = bool(candidate_rows) and candidate_rows.keys() == baseline_rows.keys()
    if not same_set:
        issues.append("incomparable_private_sets")

    rows = {}
    missing = {"score": None, "status": "missing"}
    for name in sorted(candidate_rows.keys() | baseline_rows.keys()):
        left = candidate_rows.get(name, missing)
        right = baseline_rows.get(name, missing)
        delta = None
        if can_compare and left["score"] is not None and right["score"] is not None:
            change = left["score"] - right["score"]
            delta = change if finite_score(change) else None
        rows[name] = {"candidate": left, "baseline": right, "delta": delta}
    complete = can_compare and same_set and all(row["delta"] is not None for row in rows.values())
    return {"same_solver": same_solver, "algorithm_sha256": hashes, "hypothesis": hypothesis,
            "issues": issues, "comparable_private_set": same_set and not candidate_issue and not baseline_issue,
            "complete_comparison": complete, "private_rows": len(rows),
            "mean_private_score_change": mean(row["delta"] for row in rows.values()) if complete else None,
            "instances": rows}


def review(ledger, plan):
    if not isinstance(ledger, list) or not isinstance(plan, dict):
        raise ValueError("Expected a round ledger list and a plan object")
    records = {}
    for entry in ledger:
        if not isinstance(entry, dict):
            raise ValueError("Expected ledger entry objects")
        key = submission_id(entry.get("id"))
        if key in records:
            raise ValueError(f"Duplicate ledger submission ID {key!r}")
        records[key] = entry
    missing = [name for name in BINDING + ("contexts", "plan_sha256") if name not in plan]
    if missing:
        raise ValueError(f"Not a frozen plan from plan_slot.py: missing {', '.join(missing)}")
    key = submission_id(plan.get("candidate_id"))
    contexts = plan["contexts"]
    if key == PENDING or not isinstance(contexts, dict) or PENDING in contexts:
        raise ValueError("Set candidate_id and rename the PENDING context to the candidate ID")
    if plan["plan_sha256"] != plan_digest(plan):
        raise ValueError("Frozen plan changed after planning: only candidate_id and the candidate "
                         "context may be set")
    candidate = records.get(key, {})
    if result(candidate).get("status") != "completed":
        raise ValueError(f"Candidate {key!r} needs a completed result")
    algorithms = candidate.get("algorithms")
    problems = plan["problems"]
    if not isinstance(problems, dict):
        raise ValueError("Expected plan problems object")
    if not isinstance(algorithms, dict) or not algorithms or set(problems) != set(algorithms):
        raise ValueError("Plan problems must match the candidate ledger algorithm slugs")
    if plan["algorithms"] != algorithms or not all(is_sha256(value) for value in algorithms.values()):
        raise ValueError("Plan solver hashes do not match the candidate ledger entry")
    if not is_sha256(plan["archive_sha256"]) or plan["archive_sha256"] != candidate.get("archive_sha256"):
        raise ValueError("Plan archive hash does not match the candidate ledger entry: plan with the "
                         "exact uploaded ZIP or with the round workspace that round.py submit packages")
    changed, controls = plan["changed"], plan["controls"]
    if (not isinstance(changed, list) or not isinstance(controls, list) or set(changed) & set(controls)
            or sorted(changed + controls) != sorted(problems) or len(set(changed + controls)) != len(problems)):
        raise ValueError("Plan changed and controls must split the problems")

    comparisons = {}
    for slug, selection in sorted(problems.items()):
        if not isinstance(selection, dict) or set(selection) - {"baseline_id", "hypothesis"}:
            raise ValueError(f"{slug}: expected a baseline ID and an optional hypothesis")
        baseline_id = submission_id(selection.get("baseline_id"))
        if baseline_id == key:
            raise ValueError(f"{slug}: baseline must differ from the candidate")
        expected = plan["baseline_algorithms"]
        if (not isinstance(expected, dict) or not is_sha256(expected.get(slug))
                or expected[slug] != solver_hash(records.get(baseline_id, {}), slug)):
            raise ValueError(f"{slug}: baseline hash changed since planning")
        hypothesis = selection.get("hypothesis")
        if "hypothesis" in selection and not text_present(hypothesis):
            raise ValueError(f"{slug}: expected one nonempty hypothesis string")
        comparison = compare(candidate, records.get(baseline_id, {}), slug, contexts.get(key),
                             contexts.get(baseline_id), hypothesis)
        if comparison["same_solver"] is not (slug in controls):
            raise ValueError(f"{slug}: planned as {'control' if slug in controls else 'change'}, "
                             "but the solver hashes say otherwise")
        comparisons[slug] = {"baseline_id": baseline_id, **comparison}
    return {"candidate_id": key, "sign": "candidate minus baseline; a higher portal score is better",
            "problems": comparisons}


def unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path, help="Saved round ledger.json")
    parser.add_argument("plan", type=Path, help="frozen.json from plan_slot.py, unchanged, or a measured copy")
    parser.add_argument("--candidate-id", help="submission ID of the upload, if the plan still says PENDING")
    parser.add_argument("--candidate-context", help="actual deployment context, if it differs from the plan")
    args = parser.parse_args()
    try:
        plan = read_json(args.plan)
        if args.candidate_id is not None or args.candidate_context is not None:
            plan = measured(plan, args.candidate_id, args.candidate_context)
        report = review(read_json(args.ledger), plan)
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


def measured(plan, candidate_id, context=None):
    """Return the frozen plan bound to the uploaded candidate, leaving every frozen key as it was."""
    if not isinstance(plan, dict) or plan.get("candidate_id") != PENDING or not isinstance(plan.get("contexts"), dict) \
            or PENDING not in plan["contexts"]:
        raise ValueError("--candidate-id needs an unchanged frozen plan")
    key = submission_id(candidate_id)
    contexts = dict(plan["contexts"])
    declared = contexts.pop(PENDING)
    if key in contexts:
        raise ValueError("Candidate ID equals a baseline ID")
    contexts[key] = declared if context is None else context
    return dict(plan, candidate_id=candidate_id, contexts=contexts)


if __name__ == "__main__":
    main()
