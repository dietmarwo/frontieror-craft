"""Run supervised trials and select a solver from independent checker evidence."""

import math
import tempfile
from fractions import Fraction
from pathlib import Path

import flow
import local_checker
import round as workflow
import stage1
from requests_auto import validate_source


PHASES = ("floor", "full")
ALTERNATIVES = ("floor", "candidate")
TRIAL_ERRORS = (OSError, ValueError, KeyError, TypeError, SyntaxError, OverflowError)
DEFAULT_MAX_NORMALIZED_LOSS = 0.02
# Bytes on disk. Smaller public inputs are examples and say little about the hidden ones, which are larger.
SMALL_INPUT_BYTES = 10_000
# One run of a time-limited search is one draw. In the practice round of 23 December a lucky floor run of
# 347,078 hid that its next three runs gave 299,344 to 321,581, and a better candidate was rejected.
# Such a difference on one of three cases moves the mean by about 0.04.
REPEAT_ROUNDS = 2
CLOSE_MARGIN = 0.05
# In the evaluations of 23 December most solvers ended their search within a second of 60 s.
EARLY_STOP_UNUSED = 0.5


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _cases(task, sizes=None):
    workflow.require(isinstance(task.get("instances"), list), "Invalid task instance inventory")
    names, _ = workflow.task_paths(task)
    workflow.require(task.get("objective") in ("minimize", "maximize"), "Invalid objective sense")
    seconds, limits = task.get("seconds"), task.get("limits", {})
    workflow.require(_number(seconds) and seconds > 0 and isinstance(limits, dict), "Invalid task limits")
    cases = {phase: [] for phase in PHASES}
    for name in names:
        limit = limits.get(name, seconds)
        workflow.require(_number(limit) and limit > 0 and .1 * limit > 0, f"Invalid time limit for {name}")
        size = (sizes or {}).get(name, 0)
        cases["floor"].append((name, flow.floor_trial_seconds(limit, size)))
        cases["full"].extend((name, full) for full in flow.trial_limits(limit, size))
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
        cases = _cases(task, flow.input_sizes(base, task))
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


def _review(rows, expected, local=False, *, resources=None, stage1_floor=False):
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
        if stage1_floor and row.get("objective_evidence") not in ("computed", "feasibility-only"):
            raise ValueError(f"missing published checker evidence for {label}")
        if local:
            audit = row.get("local_checker_audit", {})
            if (not local_checker.finite_number(row.get("objective"))
                    or not local_checker.accepted(audit, resources)
                    or audit["claimed_objective"] != row.get("objective")):
                raise ValueError(f"incomplete local audit evidence for {label}")
        value = row.get("objective")
        if not local and not (stage1.finite_objective(value) if stage1_floor else _number(value)):
            raise ValueError(f"invalid objective for {label}")
        if "elapsed_s" in row and (not _number(row["elapsed_s"]) or not 0 <= row["elapsed_s"] < limit):
            raise ValueError(f"invalid elapsed time or timeout for {label}")
        if "runtime" in row and (not isinstance(row["runtime"], dict) or row["runtime"].get("safe") is not True):
            raise ValueError(f"unsafe runtime for {label}")
        checked[key] = value
    if checked.keys() != expected:
        raise ValueError("incomplete trial coverage")
    return checked


def oriented_ratio(value, floor, sense):
    """Capped oriented ratio that also accepts integers too large for a float."""
    try:
        return workflow.reference_ratio(value, floor, sense)
    except OverflowError:
        # Local checker evidence accepts integers larger than a float can hold.
        # The usual ratio handles ties, zeros and sign changes before division.
        worse = value > floor if sense == "minimize" else value < floor
        smaller, larger = sorted((abs(value), abs(floor)))
        ratio = Fraction(smaller) / Fraction(larger)
        return float(ratio if worse else min(2, 1 / ratio))


def _mean(values):
    """Exact mean of the runs of one case. A single value keeps its type and bytes."""
    if len(values) == 1:
        return values[0]
    mean = sum(map(Fraction, values)) / len(values)
    if mean.denominator == 1:
        return int(mean)
    try:
        return float(mean)
    except OverflowError:
        return round(mean)


def _averages(checked, repeats, limits):
    """Join the first full runs with the repeated ones. Also name the alternatives with a failed repeat.

    A record without the candidate holds floor runs from the comparison with an earlier candidate.
    """
    runs = {name: {key: [value] for key, value in values.items()} for name, values in checked.items()}
    failed = {}
    for record in repeats:
        expected = {("full", case, limits[case]) for case in record["cases"]}
        for name in runs:
            if name not in record:
                continue
            try:
                for key, value in _review(record[name], expected).items():
                    runs[name][key].append(value)
            except ValueError as error:
                failed.setdefault(name, str(error))
    return {name: {key: _mean(values) for key, values in cases.items()} for name, cases in runs.items()}, failed


def stopped_early(task, rows, sizes):
    """Describe the official run on the largest input if it left most of its search time unused without a proof.

    Small public examples are often solved at once and say nothing about larger hidden inputs.
    """
    name = max(task["instances"], key=lambda item: sizes.get(item, 0))
    if sizes.get(name, 0) < SMALL_INPUT_BYTES:
        return None
    limit = official_limit(task, name)
    for row in rows:
        if (row.get("phase"), row.get("instance"), row.get("limit")) != ("full", name, limit):
            continue
        runtime = row.get("runtime", {})
        search, unused = runtime.get("search_s"), runtime.get("unused_s")
        if (runtime.get("reason") in ("proof", "budget") or not _number(search) or not _number(unused)
                or search <= 0 or unused <= EARLY_STOP_UNUSED * search):
            return None
        # Rounded, so that small timing differences do not change the next request.
        return {"instance_number": task["instances"].index(name) + 1, "limit_s": limit,
                "stop_reason": runtime.get("reason"), "unused_percent": 10 * round(10 * min(1, unused / search))}
    return None


def repeat_cases(choice):
    """Cases to run again before a close decision between two passing alternatives is final.

    Close means a mean within CLOSE_MARGIN of the floor's, or a floor that wins only by the worst case.
    Cases with equal results stay out: more runs of them rarely tell anything.
    """
    scores = choice["scores"]
    if len(choice["eligible"]) != 2 or not scores or "failed_repeats" in choice:
        return []
    margin = scores["candidate"] - scores["floor"]
    if abs(margin) > CLOSE_MARGIN and not (choice["winner"] == "floor" and margin > 0):
        return []
    return [name for name, ratio in choice["case_ratios"].items() if ratio != 1]


def small_inputs(task, sizes):
    """Inputs whose loss alone does not stop a candidate that is better on average.

    The largest public input always counts, and so does every input if a size is unknown.
    """
    names, public = task["instances"], task.get("public_instances", task["instances"])
    if not public or not sizes or any(name not in sizes for name in [*names, *public]):
        return []
    largest = max(sizes[name] for name in public)
    return [name for name in names if sizes[name] < min(SMALL_INPUT_BYTES, largest)]


def official_limit(task, name):
    return task.get("limits", {}).get(name, task["seconds"])


def _official(rows, expected):
    """Drop the results of the early trials and of the extra 10 s trials. Anything else stays for the review."""
    if not isinstance(rows, list):
        return rows
    known = {name: limit for _, name, limit in expected}
    return [row for row in rows if not (
        isinstance(row, dict) and row.get("instance") in known and _number(row.get("limit"))
        and (row.get("phase") == "floor" or row.get("phase") == "full" and row["limit"] != known[row["instance"]]))]


def choose(task: dict, alternatives: dict[str, list[dict]], *, resources=None,
           max_normalized_loss=DEFAULT_MAX_NORMALIZED_LOSS, sizes=None, repeats=(), official_only=False) -> dict:
    """Choose by full-run quality after every floor and full case passes.

    official_only is the last resort for a task without any solver that passes the early trials.
    It counts only the runs at the official limits.

    sizes maps instance names to bytes on disk. It sets the expected coverage of large inputs and names the
    small ones, where a loss beyond max_normalized_loss is only recorded.
    repeats lists further runs of one or both alternatives at the official limits. Averages then decide.
    """
    if not _number(max_normalized_loss) or not 0 <= max_normalized_loss <= 1:
        raise ValueError("Maximum normalized loss must be a finite number between 0 and 1")
    reasons, scores = [], {}
    decision = {"winner": None, "reasons": reasons, "eligible": [], "method": None, "scores": scores}
    try:
        workflow.require(task.get("checker") or local_checker.enabled(task), "An independent checker is required")
        stage1_floor = flow.stage1_floor_only(task)
        cases = _cases(task, sizes)
        if local_checker.enabled(task):
            resources = local_checker.resource_policy(local_checker.DEFAULT_RESOURCES if resources is None else resources)
    except TRIAL_ERRORS as error:
        reasons.append(str(error))
        return decision

    if official_only:
        decision["official_only"] = True
        expected = {("full", name, official_limit(task, name)) for name in task["instances"]}
        alternatives = {name: _official(rows, expected) for name, rows in alternatives.items()}
    else:
        expected = {(phase, name, limit) for phase in PHASES for name, limit in cases[phase]}
    checked = {}
    for alternative in (("floor",) if stage1_floor else ALTERNATIVES):
        if alternative in alternatives:
            try:
                checked[alternative] = _review(alternatives[alternative], expected, local_checker.enabled(task),
                                               resources=resources, stage1_floor=stage1_floor)
            except ValueError as error:
                reasons.append(f"{alternative}: {error}")
    decision["eligible"] = list(checked)
    if not checked:
        reasons.append("No alternative passed every case at its official limit" if official_only else
                       "No alternative passed all floor and full cases")
        return decision
    if len(checked) == 1:
        winner = next(iter(checked))
        decision.update(winner=winner, method="only-passing")
        reasons.append(f"{winner} was the only alternative to pass every case"
                       + (" at its official limit" if official_only else ""))
        return decision

    sense = task["objective"]
    limits = {name: official_limit(task, name) for name in task["instances"]}
    if repeats:
        checked, failed = _averages(checked, repeats, limits)
        decision["repeat_rounds"] = sum("candidate" in record for record in repeats)
        if failed:
            # Both passed once. An unreliable solver loses to one without a failure, else the floor stays.
            winner = "candidate" if set(failed) == {"floor"} else "floor"
            decision.update(winner=winner, method="repeat-failure", failed_repeats=failed)
            reasons.append("A repeated run failed: " + "; ".join(f"{k}: {v}" for k, v in sorted(failed.items())))
            return decision
    # The extra 10 s trial checks robustness. Only the official limit measures
    # quality, otherwise a slow starter gets penalized twice on a long task.
    full = [("full", name, limits[name]) for name in task["instances"]]
    decision["case_ratios"] = {key[1]: oriented_ratio(checked["candidate"][key], checked["floor"][key], sense)
                               for key in full}
    references = task.get("references", {})
    if isinstance(references, dict) and all(_number(references.get(name)) for _, name, _ in full):
        method = "reference-ratio"
        for alternative, values in checked.items():
            scores[alternative] = math.fsum(
                oriented_ratio(values[key], references[key[1]], sense) for key in full) / len(full)
    else:
        method = "floor-ratio"
        ratios = list(decision["case_ratios"].values())
        scores.update(floor=1.0, candidate=math.fsum(ratios) / len(ratios))
        decision["worst_candidate_score"] = min(ratios)
        minimum = 1 - max_normalized_loss
        small = small_inputs(task, sizes)
        accepted = {name: decision["case_ratios"][name] for name in small if decision["case_ratios"][name] < minimum}
        if accepted:
            decision["small_input_losses"] = accepted
        name, worst = min(((name, ratio) for name, ratio in decision["case_ratios"].items() if name not in small),
                          key=lambda item: item[1])
        if worst < minimum:
            decision.update(winner="floor", method=method)
            reasons.append(f"Candidate's floor-ratio score {worst:.6g} on {name} fell below {minimum:.6g}")
            return decision
        if accepted:
            reasons.append(f"A floor-ratio score below {minimum:.6g} on a small input does not decide: "
                           + ", ".join(f"{name} {ratio:.6g}" for name, ratio in accepted.items()))

    winner = max(ALTERNATIVES, key=scores.__getitem__)
    decision.update(winner=winner, method=method)
    if scores["floor"] == scores["candidate"]:
        # Small public cases often cannot separate the two. The candidate passed the same trials and
        # searches longer, so it goes on to the stress audit, which the recommendation gate requires.
        if method == "floor-ratio" and all(ratio == 1 for ratio in ratios):
            decision["winner"] = "candidate"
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
