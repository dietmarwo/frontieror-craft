"""Generate and verify explicit deployment probes for the testing stage."""
import argparse
import ast
import json
import math
from pathlib import Path


FIELD = "testing_probes"
MARKER = "_TESTING_PROBE"
_WORKER_FIELDS = {"num_workers", "num_search_workers"}
_TARGET_SETUP = """soft, hard = elapsed_targets(args.time_limit)
soft_end, hard_end = _START + soft, _START + hard
"""
_LEGACY_SETUP = """soft_margin, hard_margin = _margins(args.time_limit)
cushion = min(0.25, args.time_limit * 0.025)
soft_end = _START + args.time_limit - soft_margin - cushion
hard_end = _START + args.time_limit - hard_margin - cushion
"""
_BUDGET_LOG = '_log("budget", limit=args.time_limit, soft=soft_end - _START, hard=hard_end - _START)'


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def make_plan(stage, slug, time_limit_s, *, search_stop_gap_s=None, emergency_gap_s=None,
              native_workers=None):
    """Record a worker finish gap, supervisor emergency gap and/or CP-SAT worker count."""
    _require(stage == "testing", "Deployment probes require the testing stage")
    _require(isinstance(slug, str) and slug.isascii() and slug.isidentifier(), "Invalid probe slug")
    _require(_number(time_limit_s) and time_limit_s > 0, "Invalid probe time limit")
    timing = search_stop_gap_s is not None or emergency_gap_s is not None
    _require(timing or native_workers is not None, "Provide at least one probe setting")
    if timing:
        _require(_number(search_stop_gap_s) and _number(emergency_gap_s)
                 and 0.5 <= emergency_gap_s and emergency_gap_s + 0.25 <= search_stop_gap_s < time_limit_s,
                 "Provide both timing gaps, with 0.50s for cleanup and 0.25s between deadlines")
    if native_workers is not None:
        _require(type(native_workers) is int and native_workers in (1, 2),
                 "CP-SAT probe worker count must be 1 or 2")
    return {"stage": stage, "slug": slug, "time_limit_s": time_limit_s,
            "search_stop_gap_s": search_stop_gap_s, "emergency_gap_s": emergency_gap_s,
            "native_workers": native_workers}


def validate(plan):
    _require(isinstance(plan, dict) and set(plan) == {
        "stage", "slug", "time_limit_s", "search_stop_gap_s", "emergency_gap_s", "native_workers",
    }, "Invalid testing probe plan")
    return make_plan(**plan)


def targets(plan, limit):
    plan = validate(plan)
    if plan["search_stop_gap_s"] is None or limit != plan["time_limit_s"]:
        return None
    return limit - plan["search_stop_gap_s"], limit - plan["emergency_gap_s"]


def _assignment(tree, name):
    nodes = [node for node in tree.body if isinstance(node, ast.Assign)
             and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)]
    _require(len(nodes) == 1 and len(nodes[0].targets) == 1, f"Expected one wrapper assignment for {name}")
    return nodes[0]


def _payload(tree):
    solver = ast.literal_eval(_assignment(tree, "_SOLVER_SOURCE").value)
    checker = ast.literal_eval(_assignment(tree, "_CHECKER_SOURCE").value)
    _require(isinstance(solver, str) and isinstance(checker, str), "Expected literal wrapper payloads")
    return solver, checker


def _is_worker_field(node):
    return (isinstance(node, ast.Attribute) and node.attr in _WORKER_FIELDS
            and isinstance(node.value, ast.Attribute) and node.value.attr == "parameters")


def check_native_workers(source, count):
    """Verify explicit literal CP-SAT assignments in the generated source."""
    nodes = list(ast.walk(ast.parse(source)))
    assigned = []
    for node in nodes:
        if _is_worker_field(node) and isinstance(node.ctx, (ast.Store, ast.Del)):
            assigned.append(node)
    direct = [node for node in nodes if isinstance(node, ast.Assign)
              and len(node.targets) == 1 and _is_worker_field(node.targets[0])]
    _require(assigned and len(assigned) == len(direct) and all(
        isinstance(node.value, ast.Constant) and type(node.value.value) is int and node.value.value == count
        for node in direct), f"Expected all explicit CP-SAT worker assignments to be literal {count}")
    return len(assigned)


def _location(tree):
    parents = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_parent"]
    _require(len(parents) == 1, "Unknown standalone supervisor")
    parent = parents[0]
    for prefix in (_TARGET_SETUP, _LEGACY_SETUP):
        expected = ast.parse(prefix + _BUDGET_LOG).body
        if [ast.dump(node) for node in parent.body[:len(expected)]] == [ast.dump(node) for node in expected]:
            return parent.lineno - 1, parent.body[len(expected) - 1].lineno - 1
    raise ValueError("Unknown standalone supervisor deadline setup")


def render_wrapper(wrapper, plan):
    """Return a testing wrapper with the input algorithm/checker bytes preserved."""
    plan = validate(plan)
    _require(isinstance(wrapper, bytes), "Use the original wrapper bytes")
    tree = ast.parse(wrapper)
    _require(not any(isinstance(node, ast.Name) and node.id == MARKER for node in ast.walk(tree)),
             "Wrapper already contains a testing probe")
    solver, _ = _payload(tree)
    start, insert = _location(tree)
    if plan["native_workers"] is not None:
        check_native_workers(solver, plan["native_workers"])
    if plan["search_stop_gap_s"] is None:
        return wrapper
    lines = wrapper.splitlines(keepends=True)
    _require(lines[start].startswith(b"def _parent(") and lines[insert].startswith(b'    _log("budget",'),
             "Unexpected formatting at wrapper insertion point")
    newline = b"\r\n" if lines[start].endswith(b"\r\n") else b"\n"
    metadata = (f"{MARKER} = {plan!r}").encode("ascii") + newline * 3
    override = newline.join(line.encode("ascii") for line in (
        f'    if args.problem == {MARKER}["slug"] and args.time_limit == {MARKER}["time_limit_s"]:',
        f'        soft_end = (_START + args.time_limit) - {MARKER}["search_stop_gap_s"]',
        f'        hard_end = (_START + args.time_limit) - {MARKER}["emergency_gap_s"]',
    )) + newline
    rendered = b"".join(lines[:start]) + metadata + b"".join(lines[start:insert]) + override + b"".join(lines[insert:])
    compile(rendered, "<testing wrapper>", "exec")
    _require(_payload(ast.parse(rendered)) == _payload(tree), "Probe changed an embedded payload")
    return rendered


def verify_wrapper(original, candidate, plan):
    """Reject candidate changes beyond the renderer's exact output."""
    _require(candidate == render_wrapper(original, plan), "Wrapper differs from the recorded testing probe")


def wrapper_plan(wrapper):
    """Read the plan marker without executing the standalone wrapper."""
    if MARKER.encode() not in wrapper:
        return None
    assignment = _assignment(ast.parse(wrapper), MARKER)
    return validate(ast.literal_eval(assignment.value))


def _events(log):
    events = {}
    for line in log.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and isinstance(record.get("event"), str):
            events[record["event"]] = record
    return events


def _verify_timing(row, expected, *, legacy=False):
    soft, hard = expected
    events = _events(row["log"])
    budget = events.get("budget", {})
    child = events.get("child_exit", {})
    _require(budget.get("limit") == row["limit"] and all(
        _number(budget.get(name)) and math.isclose(budget[name], value, abs_tol=0.001)
        for name, value in zip(("soft", "hard"), expected)), "Probe budget log differs from the plan")
    _require(child.get("code") == 0 and child.get("floor_only") is False and child.get("remaining_pids") == []
             and child.get("published") is True and "retry_floor" not in events and "supervisor_error" not in events,
             "Probe had an abnormal worker exit or recovery")
    _require(row["elapsed_s"] < hard, "Probe process exceeded the emergency target")
    worker = events.get("runtime", {})
    if not legacy:
        milestones = [worker.get(key) for key in ("first_s", "last_s", "search_stop_s")]
        _require(worker.get("reason") in ("proof", "returned", "budget", "exhausted", "no_safe_step")
                 and all(map(_number, milestones)) and 0 <= milestones[0] <= milestones[1] <= milestones[2] <= soft
                 and milestones[2] <= row["elapsed_s"], "Probe worker exceeded the finish target or omitted milestones")
    return {**worker, "safe": True, "reason": "legacy clean exit" if legacy else worker["reason"],
            "soft_s": soft, "hard_s": hard, "exit_s": row["elapsed_s"],
            "margin_s": row["limit"] - row["elapsed_s"]}


def case(work, slug, name, seconds, checker, *, probe, original=None):
    """Check one public instance using the planned supervisor budget and published checker."""
    from round import case as check_case

    plan = validate(probe)
    _require(slug == plan["slug"] and checker, "Probe requires the planned slug and independent checker")
    wrapper = (work / "algorithms" / slug / "solve.py").read_bytes()
    if original is not None:
        verify_wrapper(original, wrapper, plan)
    expected_marker = plan if plan["search_stop_gap_s"] is not None else None
    _require(wrapper_plan(wrapper) == expected_marker, "Public preflight wrapper does not match the testing plan")
    if plan["native_workers"] is not None:
        check_native_workers(_payload(ast.parse(wrapper))[0], plan["native_workers"])
    row = check_case(work, slug, name, seconds, checker)
    _require(row["independent_checker"], "Probe output did not pass the independent checker")
    expected = targets(plan, seconds)
    if expected is not None:
        previous = row.get("runtime", {})
        if "error" in row and row["error"].endswith(": " + previous.get("reason", "")):
            del row["error"]
        modern = wrapper.splitlines()[1] == b"# FrontierOR runtime policy v1"
        row["runtime"] = _verify_timing(row, expected, legacy=not modern)
    row["testing_probe"] = plan
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("--stage", required=True, choices=["testing"])
    plan.add_argument("slug")
    plan.add_argument("time_limit_s", type=float)
    plan.add_argument("--search-stop-gap-s", type=float)
    plan.add_argument("--emergency-gap-s", type=float)
    plan.add_argument("--native-workers", type=int)
    for command in ("render", "verify"):
        child = commands.add_parser(command)
        for argument in ("plan", "source", "target"):
            child.add_argument(argument, type=Path)
    args = cli.parse_args()
    try:
        if args.command == "plan":
            print(json.dumps(make_plan(args.stage, args.slug, args.time_limit_s,
                                       search_stop_gap_s=args.search_stop_gap_s,
                                       emergency_gap_s=args.emergency_gap_s,
                                       native_workers=args.native_workers), sort_keys=True, indent=2))
        else:
            plan = json.loads(args.plan.read_text(encoding="utf-8"))
            original = args.source.read_bytes()
            if args.command == "verify":
                verify_wrapper(original, args.target.read_bytes(), plan)
            else:
                rendered = render_wrapper(original, plan)
                with args.target.open("xb") as target:
                    target.write(rendered)
    except (OSError, SyntaxError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
