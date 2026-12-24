"""Prepare, freeze, measure and replay an independent pre-campaign discovery study."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys

from discovery import digest, encode, read, require, strict_object
from discovery_gate import _finite_number
import discovery_panel
import discovery_portfolio
import discovery_tracks
import flow
import study_trials


ROLES = ("benchmark", "algorithm", "adversarial")
FILES = (*[role + ".json" for role in ROLES], "prepared.json", "reviews.json", "reviewed.json",
         "design.json", "frozen.json",
         "measurements.json", "analysis.json", "manifest.json")
HIDDEN = ".study-"


def pin(value):
    return digest(encode(value))


def _put(work, name, value):
    """Write a new record completely or not at all. A kill can leave a hidden file, which nothing reads."""
    require(not (work / name).exists(), f"{name} exists already")
    scratch = work / (HIDDEN + name)
    with scratch.open("wb") as stream:
        stream.write(encode(value))
        stream.flush()
        os.fsync(stream.fileno())
    scratch.replace(work / name)


@contextmanager
def _alone(work):
    """One command at a time may complete a stage. Another one would replace its records."""
    folder = os.open(work, os.O_RDONLY)
    try:
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError(f"another command is using {work}") from None
        yield
    finally:
        os.close(folder)


def _load(work, end, *, leftovers=()):
    expected = set(FILES[:FILES.index(end) + 1])
    names = {p.name for p in work.iterdir() if not p.name.startswith(HIDDEN)}
    require(not work.is_symlink() and names - set(leftovers) == expected,
            "unexpected or incomplete study directory")
    records = {}
    for name in sorted(expected):
        path = work / name
        require(not path.is_symlink() and path.is_file(), "invalid study record")
        value = read(path)
        require(encode(value) == path.read_bytes(), "changed study record " + name)
        records[name] = value
    _check_stages(records)
    return records


def _check_stages(records):
    for name in ("prepared.json", "reviewed.json", "frozen.json"):
        if name in records:
            previous = FILES[:FILES.index(name)]
            require(records[name] == {key: pin(records[key]) for key in previous},
                    "stage commitment changed: " + name)


def _seal(work, records, name):
    _put(work, name, {key: pin(value) for key, value in records.items()})


def task_brief(folder, audit=None):
    """Make the public brief from a normalized task folder, inputs/SLUG of a round workspace."""
    task = read(folder / "task.json")
    flow.validate_task(folder.resolve().name, task)
    limits = sorted({task.get("limits", {}).get(name, task["seconds"]) for name in task["instances"]})
    statement = "\n\n".join((
        task["statement"].strip(),
        "Input format:\n" + json.dumps(task["input_schema"], indent=1, ensure_ascii=False),
        "Output format:\n" + json.dumps(task["output_schema"], indent=1, ensure_ascii=False),
        f"Objective: {task['objective']}. Time limit per instance: {', '.join(f'{v:g}' for v in limits)} s."))
    public = dict(slug=task["slug"], statement=statement, examples=[read(folder / name) for name in task["instances"]],
                  checker=(folder / task["checker"]).read_bytes().decode("utf-8"))
    return dict(public=public, audit={} if audit is None else audit)


def prepare(work, brief):
    require({"public", "audit"} <= brief.keys() <= {"public", "audit", "routes"}, "invalid brief")
    packets = discovery_tracks.packets(brief["public"], brief["audit"], brief.get("routes"))
    require(flow.plain_name(brief["public"]["slug"]), "invalid study slug")
    work.mkdir(mode=0o700, parents=True, exist_ok=False)
    for role in ROLES:
        _put(work, role + ".json", packets[role])
    _seal(work, {role + ".json": packets[role] for role in ROLES}, "prepared.json")
    return {"packets_sha256": pin(packets)}


def _packets(records):
    packets = {role: records[role + ".json"] for role in ROLES}
    discovery_tracks.validate_packets(packets)
    return packets


def collect(work, *, responses=None, commands=None, workers=3, timeout=120):
    """Complete all three roles before the panel designer can use any reply."""
    with _alone(work):
        records = _load(work, "prepared.json")
        packets = _packets(records)
        require((responses is None) != (commands is None), "provide replies or commands")
        if commands is not None:
            responses = discovery_tracks.dispatch(packets, commands, workers=workers, timeout=timeout)
        reviews = dict(packets_sha256=pin(packets), responses=discovery_tracks.summarize(responses))
        _put(work, "reviews.json", reviews)
        _seal(work, records | {"reviews.json": reviews}, "reviewed.json")
    return {"reviews_sha256": pin(reviews)}


def _reviews(records):
    packets = _packets(records)
    reviews = records["reviews.json"]
    require(set(reviews) == {"packets_sha256", "responses"} and
            reviews["packets_sha256"] == pin(packets), "review packet drift")
    return discovery_tracks.summarize(reviews["responses"])


def _sha(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


def _design(records):
    _reviews(records)
    design = records["design.json"]
    require(set(design) == {"reviews_sha256", "checker_sha256", "sense", "cases", "rules", "methods",
                            "policy", "min_gain", "reserved", "generator_sha256"} and
            design["reviews_sha256"] == pin(records["reviews.json"]), "review or design drift")
    require(_sha(design["checker_sha256"]) and design["sense"] in ("minimize", "maximize")
            and (design["generator_sha256"] is None or _sha(design["generator_sha256"]))
            and _finite_number(design["min_gain"]) and design["min_gain"] > 0, "invalid study options")
    methods = {}
    for method in design["methods"]:
        key, seeds = method["method"], method["seeds"]
        require(set(method) == {"method", "seeds", "solver_sha256", "cpus", "budget", "limit"} and
                isinstance(key, str) and key.strip() == key and key and "/" not in key
                and key not in methods and _sha(method["solver_sha256"])
                and type(method["cpus"]) is int and method["cpus"] in (1, 2)
                and _finite_number(method["limit"]) and _finite_number(method["budget"])
                and 0 < method["budget"] <= method["limit"]
                and isinstance(seeds, list) and seeds and all(type(s) is int for s in seeds)
                and len(set(seeds)) == len(seeds), "invalid method, budget or seeds")
        methods[key] = method
    require("base" in methods and len(methods) > 1 and len(methods["base"]["seeds"]) == 1,
            "need one base start and at least one challenger")
    require(isinstance(design["reserved"], list) and all(map(_sha, design["reserved"])),
            "invalid protected identities")
    reserved = set(design["reserved"])
    public = records["benchmark.json"]["problem"]
    require(flow.plain_name(public["slug"]), "invalid public task slug")
    for case in design["cases"]:
        require(not {case["input_sha256"], case["content_sha256"]} & reserved, "reserved study input")
        require(set(case["features"]) == set(design["rules"]), "measurement schema mismatch")
    audit = discovery_panel.audit(design["cases"], design["policy"])
    issues = audit["issues"] + _undeclared(design, audit)
    require(not issues, "incomplete design: " + ", ".join(issues))
    for target in design["policy"]["public_targets"]:
        rules = {key: design["rules"][key] for key in target["features"]}
        require(any(study_trials.measure(example, rules) == target["features"]
                    for example in public["examples"]), "target not measured in a public example")
    return design


def _undeclared(design, audit):
    """What a design must say before anything runs. Hours of measurements cannot repair an omission."""
    policy, issues = design["policy"], []
    if {case["partition"] for case in design["cases"]} != {"control", "development", "confirmation"}:
        issues.append("need controls and separate development and confirmation draws")
    for part in ("development", "confirmation"):
        if not policy["required_scales"].get(part):
            issues.append("declare the scales to cover in " + part)
    if not policy["required_regimes"]:
        issues.append("declare a measured target regime")
    if not audit["coverage"]["similarity_compared"]:
        issues.append("no comparable public descriptors")
    return issues


def _read_plan(records, path, reserved=(), blocked=()):
    _reviews(records)
    design = study_trials.snapshot(path, reserved, blocked=blocked)
    design["reviews_sha256"] = pin(records["reviews.json"])
    return _design(records | {"design.json": design})


def plan_check(work, path):
    """Raise what freeze would raise, without changing the study."""
    names = {*[role + ".json" for role in ROLES], "reviews.json"}
    _read_plan({name: read(work / name) for name in names}, path)


def freeze(work, path, *, reserved=(), blocked=()):
    with _alone(work):
        records = _load(work, "reviewed.json")
        design = _read_plan(records, path, reserved, blocked)
        _put(work, "design.json", design)
        _seal(work, records | {"design.json": design}, "frozen.json")
    return {"design_sha256": pin(design), **effort(design)}


def effort(design):
    """How long the starts take one after another, without start-up and checker times."""
    starts = [design["methods"][j] for _, j, _ in study_trials.schedule(design)]
    return dict(starts=len(starts), nominal_minutes=round(sum(m["budget"] for m in starts) / 60, 1),
                limit_minutes=round(sum(m["limit"] for m in starts) / 60, 1))


def _rows(design, measurements):
    require(set(measurements) == {"design_sha256", "mode", "restarts", "rows"} and
            measurements["design_sha256"] == pin(design) and
            measurements["mode"] in ("local", "imported") and
            type(measurements["restarts"]) is int and measurements["restarts"] >= 0,
            "wrong measurement design or mode")
    raw = measurements["rows"]
    require(isinstance(raw, list), "expected a measurement list")
    flat, stages, observed, warnings = [], {}, {}, []
    for (_, j, key), row in zip(study_trials.schedule(design), raw, strict=True):
        require(isinstance(row, dict) and set(row) == key.keys() |
                {"cost", "valid", "clean", "wall", "stages", "transient"} and
                encode({k: row[k] for k in key}) == encode(key), "out-of-order or invalid measurement")
        method = design["methods"][j]
        phase, transient = row["stages"], row["transient"]
        require(isinstance(phase, list) and all(map(study_trials.stage_name, phase))
                and len(phase) == len(set(phase)) and (transient is None or _finite_number(transient)),
                "invalid stage or transient observation")
        job = {k: row[k] for k in (*key, "cost", "valid", "clean", "wall")}
        job.update({k: method[k] for k in ("limit", "cpus", "budget")})
        flat.append(job)
        seen = stages.setdefault(row["case"], set())
        observed.setdefault(row["case"], set()).update(row["method"] + "/" + s for s in phase)
        if row["valid"] is True and row["clean"] is True and _finite_number(row["wall"]) and (
                0 <= row["wall"] < method["limit"]) and _finite_number(row["cost"]):
            seen.add(row["method"] + "/checked")
            seen.update(row["method"] + "/" + s for s in phase)
            if transient is None or (transient >= row["cost"] if design["sense"] == "minimize"
                                     else transient <= row["cost"]):
                continue
        if transient is not None:
            warnings.append(key | {"logged": transient, "file": row["cost"]})
    return (flat, {k: sorted(v) for k, v in stages.items()},
            {k: sorted(v) for k, v in observed.items()}, warnings)


def shortlists(cases, audit, performance):
    """Preserve distinct objectives. Keep the highest ranked variant per parent in each list."""
    result = {}
    compared = set(audit["coverage"]["similarity_compared"])
    excluded = set(audit["coverage"]["excluded"])
    for metric in ("similarity", "headroom", "disagreement", "sensitivity"):
        ranked = []
        for case in cases:
            name = case["case"]
            if name in excluded:
                continue
            outcome = performance["cases"][name]
            feasibility = False
            if metric == "similarity":
                if name not in compared:
                    continue
                value = audit["similarity"][name]
            else:
                value = outcome[metric]
                if metric == "disagreement":
                    feasibility = 0 < outcome["methods_with_answers"] < len(outcome["methods"]) + 1
                elif metric == "sensitivity":
                    feasibility = any(m["feasibility_varies"] for m in outcome["methods"].values())
                if not value and not feasibility and not (metric == "headroom" and outcome["rescue"]):
                    continue
            ranked.append({k: case[k] for k in ("case", "family", "parent", "scale", "partition")} |
                          dict(value=value, feasibility_differs=feasibility, rescue=metric == "headroom" and outcome["rescue"]))
        parents = {}
        for row in sorted(ranked, key=lambda x: (not x["rescue"], -x["value"], x["case"])):
            parents.setdefault(row["parent"], row)
        result[metric] = list(parents.values())
    return result


def contrasts(cases, audit, performance):
    """Expose changes of winner without pooling different inputs or nominal budgets."""
    by_case = performance["cases"]
    result = {}
    for method in performance["summary"]["methods"]:
        partitions, pairs = {}, {}
        for case in cases:
            name = case["case"]
            run = by_case[name]["methods"][method]["full"]
            group = partitions.setdefault(case["partition"], {}).setdefault(run["budget_relation"], {})
            group.setdefault(run["outcome"], []).append(name)
        for key, pair in audit["pairs"].items():
            arms = {label: by_case[ids[0]]["methods"][method]["full"]
                    for label, ids in pair["variants"].items()}
            pairs[key] = {label: {k: run[k] for k in ("outcome", "material", "best_gain", "budget_relation")}
                          for label, run in arms.items()}
        result[method] = dict(by_partition=partitions, pairs=pairs,
                              control_missed_signal=_missed(cases, by_case, method))
    return result


def _missed(cases, by_case, method):
    """Fresh draws show a material gain that no old control shows, per nominal budget relation.

    Controls that are merely flat miss the gain as much as controls that show a
    loss. A gain below the threshold neither hides nor creates the signal.
    """
    seen = {}
    for case in cases:
        run = by_case[case["case"]]["methods"][method]["full"]
        if run["material"] is not None:
            group = seen.setdefault(run["budget_relation"], {}).setdefault(case["partition"], {})
            group.setdefault(run["material"], []).append(case["case"])
    return [dict(budget_relation=relation, controls="loss" if "loss" in parts["control"] else "flat",
                 confirmation=parts["confirmation"]["win"])
            for relation, parts in sorted(seen.items())
            if "control" in parts and "win" not in parts["control"]
            and "win" in parts.get("confirmation", {})]


def room(cases, performance):
    """How much better than the incumbent any method was, by partition. One vote per parent."""
    result = {}
    for part in ("control", "development", "confirmation"):
        rows = [(case, performance["cases"][case["case"]]) for case in cases if case["partition"] == part]
        found = [case for case, entry in rows
                 if any(m["full"]["material"] == "win" for m in entry["methods"].values())]
        gains = [entry["headroom"] for _, entry in rows if entry["base"]["accepted"]]
        result[part] = dict(
            cases=len(rows), parents=len({case["parent"] for case, _ in rows}),
            cases_with_room=[case["case"] for case in found],
            parents_with_room=len({case["parent"] for case in found}),
            base_failures=[case["case"] for case, entry in rows if not entry["base"]["accepted"]],
            median_gain=median(gains) if gains else None, largest_gain=max(gains, default=None))
    return result


def notes(found, contrast, performance, min_gain):
    """Plain statements for the next decision. They never change readiness."""
    level, said = f"{100 * min_gain:g}%", []
    entries = performance["cases"]
    silent = [name for name, entry in entries.items() if not entry["methods_with_answers"]]
    if silent:
        said.append(f"No method has an accepted answer on {len(silent)} of {len(entries)} cases. "
                    "Look at the limits, the solver logs and the checker first.")
    signals = {kind: [name for name, entry in sorted(contrast.items())
                      if any(item["controls"] == kind for item in entry["control_missed_signal"])]
               for kind in ("flat", "loss")}
    if signals["flat"]:
        said.append(f"The old controls are too easy to judge {', '.join(signals['flat'])}: no difference of {level} "
                    "there, but a gain on fresh confirmation cases. Do not judge solvers by the controls alone.")
    if signals["loss"]:
        said.append(f"{', '.join(signals['loss'])} loses on the old controls and gains at least {level} on fresh "
                    "confirmation cases. Do not reject it because of the controls.")
    explored, fresh = found["development"], found["confirmation"]
    if fresh["parents_with_room"] == 1:
        said.append("Only one independent confirmation draw shows a material gain. Add fresh draws before "
                    "relying on it.")
    elif not fresh["parents_with_room"] and explored["parents_with_room"]:
        said.append("Development cases show a material gain, no confirmation case does. Take it as a hint.")
    elif not fresh["parents_with_room"] and len(silent) < len(entries):
        longer = any(m["full"]["budget_relation"] == "additional"
                     for entry in entries.values() for m in entry["methods"].values())
        said.append(f"No method gained at least {level} on a fresh case. This does not show that the "
                    "incumbent is near the optimum. " + (
                        "Make the cases larger or tighter, or try another kind of method." if longer else
                        "Repeat it with a much longer run of the incumbent, or with another kind of method."))
    failed = [name for name in explored["base_failures"] + fresh["base_failures"] if name not in silent]
    if failed:
        said.append(f"The incumbent has no accepted answer on {len(failed)} fresh cases that another method solves. "
                    "Repair that first: such a case scores zero.")
    return said


def analyze(records):
    design = _design(records)
    jobs, stages, observed, warnings = _rows(design, records["measurements.json"])
    panel = discovery_panel.audit(design["cases"], design["policy"], stages)
    performance = discovery_portfolio.analyze(jobs, sense=design["sense"], min_gain=design["min_gain"])
    archives = shortlists(design["cases"], panel, performance)
    issues = list(panel["issues"])
    for case, reached in stages.items():
        if not reached:
            issues.append(f"{case}: no checked result")
    overruns = [{k: row[k] for k in ("case", "method", "seed", "budget", "wall")}
                for row in jobs if row["wall"] is not None and row["wall"] > row["budget"]]
    found, contrast = room(design["cases"], performance), contrasts(design["cases"], panel, performance)
    said = notes(found, contrast, performance, design["min_gain"])
    longer = sum(row["wall"] > 1.1 * row["budget"] for row in overruns)
    if longer:
        said.append(f"{longer} of {len(jobs)} starts ran more than 10% longer than their nominal budget. "
                    "Do not read their results as equal work.")
    return dict(schema=1, ready=not issues, issues=issues, room=found, notes=said, panel=panel, performance=performance,
                above_nominal_wall=overruns, contrasts=contrast,
                archives=archives, publication_warnings=warnings, observed_stages=observed)


def _manifest(records):
    return {name: pin(value) for name, value in records.items() if name != "manifest.json"}


def journal_path(work):
    """Finished starts of an unfinished run. The study directory itself holds complete records only."""
    work = Path(os.path.abspath(work))
    return work.with_name(work.name + ".partial")


def _journal(stream, name, design):
    """Read the finished starts. A line cut off by a kill counts as not measured."""
    stream.seek(0)
    data = stream.read()
    stream.truncate(data.rfind(b"\n") + 1)
    lines = [json.loads(line, object_pairs_hook=strict_object) for line in data.split(b"\n")[:-1]]
    require(not lines or lines[0] == {"design_sha256": pin(design)},
            f"partial run belongs to another design: {name}")
    restarts = sum(set(row) == {"restart"} for row in lines)
    rows = [row for row in lines[1:] if set(row) != {"restart"}]
    keys = [key for _, _, key in study_trials.schedule(design)]
    require(len(rows) <= len(keys) and all({k: row.get(k) for k in key} == key for key, row in zip(keys, rows)),
            f"partial run does not follow the schedule: {name}")
    return bool(lines), rows, restarts


@contextmanager
def _exclusive(work, resume):
    """Hold the partial file of a study, so that one command at a time measures or writes results."""
    partial = journal_path(work)
    require(partial.exists() or not resume, f"nothing to resume, {partial} does not exist")
    with partial.open("a+b") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held = partial.exists() and os.path.samestat(partial.stat(), os.fstat(stream.fileno()))
        except OSError:
            held = False
        require(held, f"another run of this study is active, see {partial}")
        try:
            yield stream
        finally:
            if not os.fstat(stream.fileno()).st_size:
                partial.unlink(missing_ok=True)


def _measure(slug, stream, path, design, job_mib, resume):
    """Run the schedule and write every finished start to disk at once."""
    begun, rows, restarts = _journal(stream, stream.name, design)
    require(resume or not rows, f"unfinished run found: use --resume or remove {stream.name}")
    opening = {"restart": restarts + 1} if begun else {"design_sha256": pin(design)}
    count = effort(design)["starts"]

    def keep(record):
        stream.write(json.dumps(record, allow_nan=False, sort_keys=True).encode() + b"\n")
        stream.flush()
        os.fsync(stream.fileno())

    trials = {k: v for k, v in design.items() if k != "reviews_sha256"}
    for row in study_trials.execute(slug, path, trials, job_mib, skip=len(rows)):
        if opening is not None:
            keep(opening)
            restarts, opening = restarts + ("restart" in opening), None
        rows.append(row)
        keep(row)
        print(f"{len(rows)}/{count} {row['case']} {row['method']} seed {row['seed']}: "
              + (f"cost {row['cost']}" if row["valid"] else "no accepted answer")
              + ("" if row["wall"] is None else f", {row['wall']:.1f} s"), file=sys.stderr, flush=True)
    return dict(design_sha256=pin(design), mode="local", restarts=restarts, rows=rows)


def finish(work, *, path=None, imported=None, job_mib=1024, resume=False):
    require((path is None) != (imported is None), "supply the design file or imported observations")
    with _exclusive(work, resume) as stream:
        if not resume or not (work / "manifest.json").exists():
            # An interruption between the last three records leaves some of them. They can be made again.
            records = _load(work, "frozen.json", leftovers=("measurements.json", "analysis.json"))
            design = _design(records)
            if path is not None:
                slug = records["benchmark.json"]["problem"]["slug"]
                measured = _measure(slug, stream, path, design, job_mib, resume)
            else:
                require(not os.fstat(stream.fileno()).st_size, f"unfinished run found: resume it or remove {stream.name}")
                require(set(imported) == {"design_sha256", "rows"}, "invalid imported evidence")
                measured = dict(imported, mode="imported", restarts=0)
            records["measurements.json"] = measured
            records["analysis.json"] = analyze(records)
            records["manifest.json"] = _manifest(records)
            for name in ("measurements.json", "analysis.json"):
                (work / name).unlink(missing_ok=True)
            for key in ("measurements.json", "analysis.json", "manifest.json"):
                _put(work, key, records[key])
        # With a manifest, the last run was stopped before it could remove the partial file.
        result = verify(work)
        stream.truncate(0)
    return result


def replay(records):
    require(set(records) == set(FILES) and records["manifest.json"] == _manifest(records),
            "study manifest drift")
    _check_stages(records)
    result = analyze(records)
    require(encode(records["analysis.json"]) == encode(result), "study analysis drift")
    return result


def verify(work):
    records = _load(work, "manifest.json")
    result = replay(records)
    return dict(independent_discovery={"path": str(work.resolve()), "sha256": pin(records["manifest.json"])},
                ready=result["ready"], issues=result["issues"], notes=result["notes"], room=result["room"])


def bind(session, original):
    """Pin the complete offline decision in a campaign. Never execute commands in verification."""
    option = session.cfg["independent_discovery"]
    require(isinstance(option, dict) and set(option) == {"path", "sha256"} and
            isinstance(option["path"], str) and Path(option["path"]).is_absolute() and _sha(option["sha256"]),
            "expected pinned independent discovery")
    records = session.exchange("independent-discovery", lambda: _load(Path(option["path"]), "manifest.json"))
    require(pin(records["manifest.json"]) == option["sha256"], "study pin mismatch")
    result = replay(records)
    public = records["benchmark.json"]["problem"]
    design = records["design.json"]
    base = next(m for m in design["methods"] if m["method"] == "base")
    require(public["slug"] == session.cfg["problem"]["slug"] and
            public["statement"] == session.cfg["problem"].get("statement") and
            base["solver_sha256"] == session.files[original] and
            design["checker_sha256"] == session.cfg["checker_sha256"] and
            design["sense"] == session.policy.get("sense", "minimize"), "study identity mismatch")
    for case in design["cases"]:
        session.study_inputs.update((case["content_sha256"], case["input_sha256"]))
    return dict(sha256=option["sha256"], ready=result["ready"], issues=result["issues"],
                mode=records["measurements.json"]["mode"], room=result["room"], notes=result["notes"],
                proposals=records["reviews.json"]["responses"],
                control_missed_signal={k: v["control_missed_signal"] for k, v in result["contrasts"].items()
                                       if v["control_missed_signal"]},
                examples={k: v[:3] for k, v in result["archives"].items()},
                publication_warnings=len(result["publication_warnings"]),
                above_nominal_wall=len(result["above_nominal_wall"]),
                diagnostic_only=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    sub = subs.add_parser("brief", help="write the public brief of a normalized task folder")
    sub.add_argument("work", type=Path, metavar="TASK_FOLDER")
    sub.add_argument("source", type=Path, metavar="BRIEF")
    sub.add_argument("--audit", type=Path, help="JSON object for the adversarial reviewer only")
    for name in ("prepare", "collect", "freeze", "run", "import", "verify"):
        sub = subs.add_parser(name)
        sub.add_argument("work", type=Path)
        if name == "collect":
            group = sub.add_mutually_exclusive_group(required=True)
            group.add_argument("--commands", type=Path)
            group.add_argument("--responses", type=Path)
            sub.add_argument("--workers", type=int, default=3)
            sub.add_argument("--timeout", type=int, default=120)
        elif name != "verify":
            sub.add_argument("source", type=Path)
        if name == "freeze":
            sub.add_argument("--reserve-bank", type=Path)
        if name == "run":
            sub.add_argument("--job-mib", type=int, default=1024)
            sub.add_argument("--resume", action="store_true", help="continue an interrupted run")
    args = parser.parse_args()
    action, work = args.action, args.work
    try:
        if action == "brief":
            brief = task_brief(work, read(args.audit) if args.audit else None)
            with args.source.open("xb") as stream:
                stream.write(encode(brief))
            result = {"slug": brief["public"]["slug"], "examples": len(brief["public"]["examples"])}
        elif action == "prepare":
            result = prepare(work, read(args.source))
        elif action == "collect":
            result = collect(work, commands=read(args.commands) if args.commands else None,
                             responses=read(args.responses) if args.responses else None,
                             workers=args.workers, timeout=args.timeout)
        elif action == "freeze":
            reserved, blocked = set(), set()
            if args.reserve_bank:
                bank = read(args.reserve_bank)
                for rows in bank["panels"].values():
                    for row in rows:
                        reserved.add(row["input_sha256"])
                        if "content_sha256" in row:
                            reserved.add(row["content_sha256"])
                        blocked.add((args.reserve_bank.resolve().parent / row["path"]).resolve())
            result = freeze(work, args.source, reserved=reserved, blocked=blocked)
        elif action == "run":
            result = finish(work, path=args.source, job_mib=args.job_mib, resume=args.resume)
        elif action == "import":
            require(args.source.resolve().parent != work.resolve(), "keep the measurements outside the study directory")
            result = finish(work, imported=read(args.source))
        else:
            result = verify(work)
        sys.stdout.buffer.write(encode(result))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError,
            AttributeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"independent discovery failed: {error}\n")


if __name__ == "__main__":
    main()
