"""Run supervised trials and select a solver from independent checker evidence."""

import math
import tempfile
from pathlib import Path

import flow
import local_checker
import round as workflow
from requests_auto import validate_source


PHASES = ("floor", "full")
ALTERNATIVES = ("floor", "candidate")
TRIAL_ERRORS = (OSError, ValueError, KeyError, TypeError, SyntaxError, OverflowError)


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _cases(task):
    workflow.require(isinstance(task.get("instances"), list), "Invalid task instance inventory")
    names, _ = workflow.task_paths(task)
    workflow.require(task.get("objective") in ("minimize", "maximize"), "Invalid objective sense")
    seconds, limits = task.get("seconds"), task.get("limits", {})
    workflow.require(_number(seconds) and seconds > 0 and isinstance(limits, dict), "Invalid task limits")
    cases = {phase: [] for phase in PHASES}
    for name in names:
        limit = limits.get(name, seconds)
        workflow.require(_number(limit) and limit > 0 and .1 * limit > 0, f"Invalid time limit for {name}")
        cases["floor"].append((name, min(1, .1 * limit)))
        cases["full"].extend((name, full) for full in sorted({10, limit}))
    return cases


def _failures(cases, phases, error):
    return [{"phase": phase, "instance": name, "limit": limit, "error": str(error)}
            for phase in phases for name, limit in cases[phase]]


def evaluate(root: Path, slug: str, source: Path) -> list[dict]:
    """Test exact source bytes in separate floor and full round workspaces."""
    try:
        workflow.require(flow.plain_name(slug), "Invalid task slug")
        base = root / "inputs" / slug
        task = flow.read(base / "task.json")
        workflow.require(isinstance(task, dict), "Invalid task object")
        cases = _cases(task)
    except TRIAL_ERRORS as error:
        return [{"phase": phase, "error": str(error)} for phase in PHASES]

    try:
        if local_checker.enabled(task):
            local_checker.provenance(base, task)
        else:
            workflow.require(task.get("checker"), "A published independent checker is required")
            checker = base / task["checker"]
            workflow.require(checker.is_file() and not checker.is_symlink(), "Missing published independent checker")
        workflow.require(source.is_file() and not source.is_symlink(), "Missing regular solver source")
        content = source.read_bytes()
        validate_source(content.decode("utf-8"))
    except TRIAL_ERRORS as error:
        return _failures(cases, PHASES, error)

    rows = []
    for phase in PHASES:
        try:
            # check_source writes tests.json next to its source. Keep the phases
            # isolated from each other and the caller's trial records.
            with tempfile.TemporaryDirectory(prefix=f".{phase}-", dir=source.parent) as folder:
                staged = Path(folder) / "solve.py"
                staged.write_bytes(content)
                results = workflow.check_source(root, slug, staged, floor=(phase == "floor"))
                rows.extend({**row, "phase": phase} for row in results)
        except TRIAL_ERRORS as error:
            rows.extend(_failures(cases, (phase,), error))
    try:
        workflow.require(not source.is_symlink() and source.read_bytes() == content, "Solver source changed during trials")
    except TRIAL_ERRORS as error:
        rows.extend(_failures(cases, PHASES, error))
    return rows


def _review(rows, expected, local=False):
    """Index complete evidence by phase, instance and limit."""
    checked = {}
    if not isinstance(rows, list):
        raise ValueError("trial evidence must be a list")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid trial row")
        if "error" in row:
            raise ValueError(str(row["error"]).split("\n", 1)[0])
        phase, name, limit = row.get("phase"), row.get("instance"), row.get("limit")
        if not isinstance(phase, str) or not isinstance(name, str) or not _number(limit):
            raise ValueError("invalid trial case")
        key = (phase, name, limit)
        label = f"{phase} {name} at {limit:g}s"
        if key not in expected or key in checked:
            raise ValueError(f"unexpected or duplicate trial case {label}")
        if row.get("independent_checker") is not True:
            raise ValueError(f"missing independent checker pass for {label}")
        if local:
            audit = row.get("local_checker_audit", {})
            provenance = audit.get("provenance") if isinstance(audit, dict) else None
            if (not isinstance(provenance, dict) or audit.get("schema_valid") is not True
                    or audit.get("solver_feasible") is not True
                    or audit.get("independent_feasible") is not True or audit.get("discrepancies") != []
                    or not provenance.get("checker_sha256")
                    or any(audit.get(key) != row.get("objective") for key in (
                        "claimed_objective", "solver_objective", "independent_objective"))):
                raise ValueError(f"incomplete local audit evidence for {label}")
        value = row.get("objective")
        if not _number(value):
            raise ValueError(f"invalid objective for {label}")
        if "elapsed_s" in row and (not _number(row["elapsed_s"]) or not 0 <= row["elapsed_s"] < limit):
            raise ValueError(f"invalid elapsed time or timeout for {label}")
        if "runtime" in row and (not isinstance(row["runtime"], dict) or row["runtime"].get("safe") is not True):
            raise ValueError(f"unsafe runtime for {label}")
        checked[key] = value
    if checked.keys() != expected:
        raise ValueError("incomplete trial coverage")
    return checked


def _ratio(value, reference, sense):
    try:
        return workflow.reference_ratio(value, reference, sense)
    except ZeroDivisionError:
        # The reciprocal of an underflowed ratio exceeds the score cap.
        return 2.0


def choose(task: dict, alternatives: dict[str, list[dict]]) -> dict:
    """Choose by full-run quality after every floor and full case passes."""
    reasons, scores = [], {}
    decision = {"winner": None, "reasons": reasons, "eligible": [], "method": None, "scores": scores}
    try:
        workflow.require(task.get("checker") or local_checker.enabled(task), "An independent checker is required")
        cases = _cases(task)
    except TRIAL_ERRORS as error:
        reasons.append(str(error))
        return decision

    expected = {(phase, name, limit) for phase in PHASES for name, limit in cases[phase]}
    checked = {}
    for alternative in ALTERNATIVES:
        if alternative in alternatives:
            try:
                checked[alternative] = _review(alternatives[alternative], expected, local_checker.enabled(task))
            except ValueError as error:
                reasons.append(f"{alternative}: {error}")
    decision["eligible"] = list(checked)
    if not checked:
        reasons.append("No alternative passed all floor and full cases")
        return decision
    if len(checked) == 1:
        winner = next(iter(checked))
        decision.update(winner=winner, method="only-passing")
        reasons.append(f"{winner} was the only alternative to pass every case")
        return decision

    sense = task["objective"]
    # The extra 10 s trial checks robustness. Only the official limit measures
    # quality, otherwise a slow starter gets penalized twice on a long task.
    full = [("full", name, task.get("limits", {}).get(name, task["seconds"]))
            for name in task["instances"]]
    references = task.get("references", {})
    if isinstance(references, dict) and all(_number(references.get(name)) for _, name, _ in full):
        method = "reference-ratio"
        for alternative, values in checked.items():
            scores[alternative] = math.fsum(_ratio(values[key], references[key[1]], sense) for key in full) / len(full)
    else:
        method = "paired-objectives"
        direction = 1 if sense == "maximize" else -1
        floor, candidate = (checked[alternative] for alternative in ALTERNATIVES)
        scores["floor"] = sum(direction * floor[key] > direction * candidate[key] for key in full)
        scores["candidate"] = sum(direction * candidate[key] > direction * floor[key] for key in full)

    winner = max(ALTERNATIVES, key=scores.__getitem__)
    decision.update(winner=winner, method=method)
    if scores["floor"] == scores["candidate"]:
        if method == "reference-ratio":
            official = {name: [r for r in alternatives[name]
                               if (r["phase"], r["instance"], r["limit"]) in full]
                        for name in checked}
            if all("elapsed_s" in row for rows in official.values() for row in rows):
                shares = {name: math.fsum(r["elapsed_s"] / r["limit"] for r in rows) / len(rows)
                          for name, rows in official.items()}
                decision["winner"] = min(ALTERNATIVES, key=shares.__getitem__)
                decision["normalized_time"] = shares
        reasons.append(f"The {method} comparison tied, so {decision['winner']} was selected")
    else:
        reasons.append(f"{winner} had the higher {method} score")
    return decision
