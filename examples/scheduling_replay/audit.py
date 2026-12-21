"""Check a scheduling replay's source receipts, validation records and worker logs."""
import argparse
from collections import Counter
import json
from math import isclose, isfinite
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "framework")]
import automation
import flow
from requests_auto import parse_reply
from round import input_files, require
from scheduling_advice import TICKETS
from scheduling_hypotheses import hypotheses


def equal(a, b):
    return isclose(a, b, abs_tol=1e-6, rel_tol=1e-8)


_BACKEND_BRANCHES = {"cp_sat": ('    if arm == "cp_sat":\n', '    if arm == "highs":\n'),
                     "highs": ('    if arm == "highs":\n', '    raise RuntimeError(f"unknown external backend')}


def backend_template(template, backend):
    """Drop the other backend's branch, so one solver module never imports both native solvers.

    The source review rejects OR-Tools and HiGHS imports in one module, even in separate branches.
    """
    require(backend in _BACKEND_BRANCHES, f"Unsupported standalone backend {backend!r}")
    other = next(name for name in _BACKEND_BRANCHES if name != backend)
    start, end = _BACKEND_BRANCHES[other]
    require(template.count(start) == 1 and template.count(end) == 1
            and template.index(start) < template.index(end), "Unexpected worker template")
    return template[:template.index(start)] + template[template.index(end):]


def check_row(row, backend, enabled, floor):
    """Fail on a hidden fallback even if the independently checked answer survived."""
    require("error" not in row and row["independent_checker"] is True, "Rejected answer")
    limit = row["limit"]
    require(0 < row["elapsed_s"] < limit, "Invalid elapsed time")
    require(row["phase"] == ("floor" if limit == 1 else "full"), "Wrong phase")
    workers, checks, skips, events = {}, {}, {}, []
    for line in row["log"].splitlines():
        if line.startswith("{"):
            events.append(json.loads(line))
            continue
        require(line.startswith("solver "), f"Unrecognized diagnostic {line}")
        record = dict(field.split("=", 1) for field in shlex.split(line)[1:])
        arm, event = record["arm"], record["event"]
        if event == "started":
            require(arm not in workers, "Duplicate start")
            workers[arm] = (int(record["pid"]), int(record["ppid"]))
        elif event == "skipped":
            require(arm not in skips, "Duplicate skip")
            skips[arm] = record["reason"]
        else:
            require(event == "result" and record["checked"] == "True", f"Worker failure {record}")
            require(arm in workers and arm not in checks, "Unmatched result")
            require(isfinite(float(record["objective"])), "Nonfinite result")
            checks[arm] = record
    paired = enabled and limit == 60
    expected = set() if limit == 1 else ({"native", backend} if paired else {"native"})
    require(workers.keys() == checks.keys() == expected, "Missing or unexpected worker")
    require(skips == ({} if limit == 1 or paired else
                      {backend: "short budget" if enabled else "disabled"}), "Incorrect skip")
    if paired:
        require(workers["native"][0] != workers[backend][0] and
                workers["native"][1] == workers[backend][1], "Expected sibling processes")
    require(all(e["event"] in {"budget", "published", "runtime", "early_stop", "child_exit"} for e in events),
            "Unexpected supervisor event")
    if limit > 1:
        exit_event = events[-1]
        require(exit_event["event"] == "child_exit" and exit_event["code"] == 0
                and exit_event["published"] and not exit_event["remaining_pids"], "Unclean exit")
    published = [e["objective"] for e in events if e["event"] == "published"]
    require(published and equal(published[0], floor) and equal(published[-1], row["objective"]),
            "Publication mismatch")
    best = min([floor, *(float(r["objective"]) for r in checks.values())])
    require(equal(best, row["objective"]), "Checked improvement was lost")
    return checks


def audit(root, model):
    slug = model.replace("-", "_")
    inputs = root / "inputs" / slug
    task = flow.read(inputs / "task.json")
    names = task["instances"]
    expected = {(n, t) for n in names for t in (1, 10, 60)}
    require(names and len(expected) == len(names) * 3, "Invalid instance list")
    costs = {n: flow.read(inputs / n)["warm"]["objective_value"] for n in names}
    request = flow.read(root / "before/initial/request.json")
    key = model + "-second-process"
    ideas = hypotheses(request, workers=2, runtime_guard=True, historical_control=True)
    require(list(ideas) == [key], "Unexpected request eligibility")
    backend = "highs" if TICKETS[model][1][0] == "highspy" else "cp_sat"
    values, sources, statuses, times = {}, {}, Counter(), {1: [], 10: [], 60: []}
    for arm in ("native", key):
        directory = root / "race" / arm
        draft = flow.read(directory / "request.json")
        require(draft["framework"] == automation.framework()
                and draft["files"] == input_files(root, slug), "Inputs or framework changed")
        require(draft["alternative"] == arm and
                draft["request_id"] == flow.digest({k: v for k, v in draft.items() if k != "request_id"}),
                "Changed request")
        source = (directory / "answer.py").read_text()
        if (directory / "diagnostic.json").is_file():
            receipt = flow.read(directory / "diagnostic.json")
            require(receipt == dict(request_id=draft["request_id"],
                                    source_sha256=flow.sha(directory / "answer.py"),
                                    trials_sha256=flow.sha(directory / "trials.json")),
                    "Changed diagnostic source or trials")
        else:
            response = directory / "response"
            receipt = flow.read(response / "receipt.json")
            label, recorded = parse_reply(draft, flow.read(response / "reply.json"))
            require(receipt["model"] == label and receipt["request_id"] == draft["request_id"],
                    "Receipt mismatch")
            require(source == (response / "source.py").read_text() == recorded, "Changed answer")
            require(receipt["hashes"] == {n: flow.sha(response / n) for n in ("source.py", "solve.py", "reply.json")},
                    "Changed solver")
        if arm == key:
            prompt = json.loads(draft["messages"][1]["content"])
            require(prompt["hypothesis"] == ideas[key], "Changed hypothesis")
        sources[arm] = source
        rows = flow.read(directory / "trials.json")
        require(len(rows) == len(expected) and {(r["instance"], r["limit"]) for r in rows} == expected,
                "Incomplete trial inventory")
        values[arm] = {}
        for row in rows:
            name, limit = row["instance"], row["limit"]
            checks = check_row(row, backend, arm == key, costs[name])
            values[arm][name, limit] = row["objective"]
            times[limit].append(row["elapsed_s"])
            if backend in checks:
                statuses[checks[backend]["status"]] += 1
    require(sources[key].count("USE_EXTERNAL = True") == 1 and
            sources[key].replace("USE_EXTERNAL = True", "USE_EXTERNAL = False") == sources["native"],
            "Unmatched baseline")
    outcomes = {}
    for limit in (10, 60):
        tally = Counter()
        for name in names:
            a, b = values["native"][name, limit], values[key][name, limit]
            tally["ties" if equal(a, b) else "wins" if b < a else "losses"] += 1
        outcomes[limit] = dict(tally)
    return dict(model=model, cases=len(names), calls=2 * len(expected), backend=backend,
                statuses=dict(statuses), outcomes=outcomes, max_elapsed={k: max(v) for k, v in times.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Parent of model folders")
    parser.add_argument("--model", choices=TICKETS, help="Inspect only one model")
    args = parser.parse_args()
    models = [args.model] if args.model else TICKETS
    print(json.dumps([audit(args.root / model, model) for model in models], indent=2))
