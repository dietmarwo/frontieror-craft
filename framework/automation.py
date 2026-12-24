"""Offline decision and trial records. Every resumed stage rechecks its dependencies."""
import math
from pathlib import Path
import time

import choose
import checker_intake
import classify
import emit
import flow
import guide_policy
import local_checker
import portfolio
import requests_auto
import round as workflow
from timing import validate_timing_profile
from round import require, save


def framework():
    directory = Path(__file__).parent
    modules = ("auto", "automation", "providers", "classify", "portfolio", "requests_auto",
               "craft_guides", "scheduling_strategies", "scheduling_features",
               "emit", "choose", "worker_policy", "deployment", "period_routing",
               "guide_policy", "qualification", "race_requests", "library_catalogue")
    return workflow.framework_hashes() | {
        name + ".py": flow.sha(directory / (name + ".py")) for name in modules
    }


def fixed(path, data, readonly=False):
    """Save once. A stale record must never be silently rebound to a new input."""
    if path.exists():
        require(flow.digest(flow.read(path)) == flow.digest(data), f"Changed record: {path}")
    else:
        require(not readonly, f"Missing record: {path}")
        save(path, data)


def plain_tree(folder):
    require(folder.is_dir() and not folder.is_symlink(), f"Expected local directory: {folder}")
    for path in folder.rglob("*"):
        require(not path.is_symlink() and (path.is_file() or path.is_dir()),
                f"Unsupported file or link: {path}")


def read_problem(root, slug):
    require(slug.isidentifier() and not (root / "inputs").is_symlink(), "Invalid input path")
    base = root / "inputs" / slug
    plain_tree(base)
    task = flow.read(base / "task.json")
    require(isinstance(task, dict), "Expected task object")
    validate_timing_profile(task.get("timing_profile"))
    checker = task.get("checker")
    local = local_checker.enabled(task)
    flow.stage1_floor_only(task)
    if local:
        public, synthetic = task.get("public_instances"), task.get("synthetic_instances")
        require(isinstance(public, list) and isinstance(synthetic, list) and
                public + synthetic == task["instances"], "Invalid organizer and synthetic case inventory")
    if not local or task["instances"]:
        flow.validate_task(slug, task if checker is not None else dict(task, checker="absent"))
    require(task.get("objective") in ("minimize", "maximize"), "Invalid objective sense")
    names = task["instances"]
    require(len(set(names + ["task.json", checker])) == len(names) + 2, "Input name collision")
    require(not set(names).intersection({"solution.json", "check.json", "floor", "peak-kib"}),
            "Instance conflicts with a reserved runner filename")
    for key in ("limits", "references"):
        values = task.get(key, {})
        require(isinstance(values, dict) and set(values) <= set(names), f"Invalid {key} keys")
        require(all(type(x) in (int, float) and math.isfinite(x)
                    and (key != "limits" or x > 0) for x in values.values()), f"Invalid {key}")
    assets = task.get("checker_assets", [])
    require(isinstance(assets, list) and all(
        isinstance(name, str) and not Path(name).is_absolute() and ".." not in Path(name).parts
        and (base / name).is_file() for name in assets), "Missing or invalid checker asset")
    instances = [flow.read(base / name) for name in names]
    require(all(isinstance(x, dict) for x in instances), "Expected an object per instance")
    checker_text = (base / checker).read_text(encoding="utf8") if checker else ""
    return task, instances, checker_text


def describe(root, slug, packages):
    task, instances, checker = read_problem(root, slug)
    seconds = min((task.get("limits", {}).get(name, task["seconds"]) for name in task["instances"]), default=None)
    profile = classify.classify(task, instances, checker)
    large = flow.large_short_input(root / "inputs" / slug, task)
    if large:
        profile["large_short_input_bytes"] = large
    budgets = flow.floor_budgets(root / "inputs" / slug, task)
    if budgets:
        profile["floor_seconds"] = budgets
    strategies = portfolio.select(profile, packages, seconds) if seconds is not None else None
    if strategies is not None:
        guide_policy.resolve(strategies)
    sources = emit.generate(task, instances) if not large and not local_checker.enabled(task) and not (
        flow.stage1_floor_only(task) and task.get("checker_assets")) else {}
    decision = {
        "version": 1, guide_policy.FIELD: guide_policy.CURRENT, "slug": slug, "files": workflow.input_files(root, slug),
        "framework": framework(), "profile": profile, "portfolio": strategies,
        "packages": packages, "minimum_seconds": seconds,
        "generator": task.get("auto_contract") if sources else "model",
    }
    return decision, task, checker, instances, sources


def feedback(rows):
    # Keep the identifier stable across machines. No stderr or wall times in the next prompt.
    # The rules named by the checker are filtered when the request is built.
    return [{"instance": row.get("instance", ""), "phase": row.get("phase", ""),
             "error": row["error"].split("\n", 1)[0][:300],
             **({"violations": row["checker_violations"]} if row.get("checker_violations") else {})}
            for row in rows if "error" in row][:8]


def trial(root, slug, folder, request, readonly):
    """Consume one immutable answer. A partial evaluation can safely be repeated."""
    reply_path = folder / "reply.json"
    fixed(folder / "received.json", {"reply_sha256": flow.sha(reply_path)}, readonly)
    source = folder / "source.py"
    result = folder / "result.json"
    reply = None
    try:
        reply = flow.read(reply_path)
        model, program = requests_auto.parse_reply(request, reply)
    except (ValueError, SyntaxError, TypeError) as exc:
        record = {"model": reply.get("model") if isinstance(reply, dict) else None,
                  "request_id": request["request_id"],
                  "tests": [{"phase": "source", "error": str(exc)[:500]}]}
        fixed(result, record, readonly)
        return record
    if source.exists():
        require(source.read_bytes() == program.encode(), f"Changed source: {folder}")
    else:
        require(not readonly and not result.exists(), f"Missing source: {folder}")
        source.write_bytes(program.encode())
    pins = {"request_id": request["request_id"], "model": model,
            "source_sha256": flow.sha(source), "reply_sha256": flow.sha(reply_path)}
    if not result.exists():
        require(not readonly, f"Missing evaluation: {folder}")
        started = time.monotonic()
        tests = choose.evaluate(root, slug, source)
        require(flow.sha(source) == pins["source_sha256"], "Solver source changed during testing")
        save(result, {**pins, "tests": tests, "elapsed_s": time.monotonic() - started})
    record = flow.read(result)
    require(all(record.get(k) == v for k, v in pins.items()), "Mismatched trial evidence")
    fixed(folder / "checked.json", {"result_sha256": flow.sha(result)}, readonly)
    return record


def repeated(root, slug, number, cases, folders, readonly):
    """Run both passing alternatives once more on the open cases and keep the round as evidence."""
    folder = folders["candidate"]
    sources = {name: path / "source.py" for name, path in folders.items()}
    path = folder / f"repeat-{number}.json"
    pins = {"round": number, "cases": cases, "sources": {name: flow.sha(p) for name, p in sources.items()}}
    if not path.exists():
        require(not readonly, f"Missing repeated runs, run the pending evaluation first: {folder}")
        save(path, {**pins, **workflow.repeat_source(root, slug, sources, cases, reverse=number % 2 == 0)})
    record = flow.read(path)
    require(all(record.get(key) == value for key, value in pins.items()), "Mismatched repeat evidence")
    fixed(folder / f"repeat-{number}-checked.json", {"result_sha256": flow.sha(path)}, readonly)
    return record


def compare(root, slug, task, alternatives, folders, *, resources, sizes, readonly, repeats, earlier, official_only=False):
    """Compare a passing candidate with the floor. A close decision gets up to repeats further rounds of runs.

    earlier holds the repeated floor runs of the comparisons with previous candidates.
    After an early stop the previous candidate takes the place of the floor.
    """
    folder = folders["candidate"]
    path = folder / "comparison.json"
    # The allowance of the first complete comparison stays, so a later run or replay decides the same.
    allowed = flow.read(path)["allowed_rounds"] if path.exists() else repeats
    while (folder / f"repeat-{allowed + 1}.json").exists():  # An interrupted run left this round.
        allowed += 1
    if local_checker.enabled(task):  # Its audit covers single runs only.
        allowed = 0
    require(type(allowed) is int and 0 <= allowed <= choose.REPEAT_ROUNDS, "Invalid number of repeated rounds")
    rounds = []
    while True:
        choice = choose.choose(task, alternatives, resources=resources, sizes=sizes, repeats=[*earlier, *rounds],
                               official_only=official_only)
        cases = choose.repeat_cases(choice) if len(rounds) < allowed else []
        if not cases:
            fixed(path, {"allowed_rounds": allowed, "rounds": len(rounds), "decision": choice}, readonly)
            return choice, rounds
        rounds.append(repeated(root, slug, len(rounds) + 1, cases, folders, readonly))


def failed_floor_repeat(folder):
    """The first error of a repeated floor run in any comparison, or None. The first trials had passed."""
    for path in sorted(folder.glob("candidate-*/repeat-[0-9].json")):
        for row in flow.read(path)["floor"]:
            if "error" in row:
                return row["error"].split("\n", 1)[0][:300]
    return None


def rounds_of(rounds, name):
    """Repeated runs of one alternative as further floor runs. A failed round gives the opponent no free win."""
    return [{"cases": record["cases"], "floor": record[name]} for record in rounds
            if not any("error" in row for row in record[name])]


def defeat(task, choice, rounds, earlier, attempt, source, sizes):
    """What the next request may say about a valid candidate that did not replace the floor."""
    small = choose.small_inputs(task, sizes) if choice["method"] == "floor-ratio" else []
    return {"attempt": attempt, "source": source, "decided_by": choice["method"], "against_floor_percent": [
        {"instance_number": number, "limit_s": task.get("limits", {}).get(name, task["seconds"]),
         "runs": 1 + sum(name in record["cases"] for record in rounds),
         "floor_runs": 1 + sum(name in record["cases"] for record in [*earlier, *rounds]),
         "percent": round(100 * (choice["case_ratios"][name] - 1), 1), **({"small": True} if name in small else {})}
        for number, name in enumerate(task["instances"], 1) if name in choice.get("case_ratios", {})]}


def follow_up_open(folder):
    """A candidate has won and only the request after its early stop is open."""
    for path in folder.glob("candidate-*/comparison.json"):
        try:
            number = int(path.parent.name.partition("-")[2])
            if (flow.read(path)["decision"]["winner"] == "candidate"
                    and (folder / f"candidate-{number + 1}/request.json").is_file()):
                return True
        except (ValueError, OSError, KeyError, TypeError):
            pass  # The evaluation itself reports a damaged record.
    return False


def process(root, slug, settings, *, plan_only=False, readonly=False, provider=None, floor_only=False, recording=False,
            repeats=choose.REPEAT_ROUNDS, finish=False):
    """Advance one task as far as the recorded answers allow.

    A winner ends the task, with one exception: a candidate that stops its search early gets one more request,
    and the better of the two stays. finish selects the best solver that has passed so far and waits for no reply.
    """
    folder = root / "automation" / slug
    decision, task, checker, instances, sources = describe(root, slug, settings["packages"])
    stage1_floor = flow.stage1_floor_only(task)
    floor_only = floor_only or stage1_floor
    summary = {"family": decision["profile"]["family"],
               "confidence": decision["profile"]["confidence"],
               "strategy": decision["portfolio"]["primary"]["id"] if instances else None,
               "generator": decision["generator"]}
    if local_checker.enabled(task):
        summary.update(checker_source=local_checker.MODE, public_cases=len(task["public_instances"]),
                       synthetic_cases=len(task["synthetic_instances"]))
        if not instances:
            return dict(summary, status="planned" if plan_only else "awaiting_instances")
        base = root / "inputs" / slug
        receipt = base / local_checker.RECORD
        if not receipt.exists():
            return dict(summary, status="planned" if plan_only else "awaiting_checker")
        local_checker.provenance(base, task)
    binding = {k: settings[k] for k in ("deployment_sha256",) if k in settings}
    decision.update(binding)
    plan = folder / "plan.json"
    if plan.exists():
        saved = flow.read(plan)
        if saved["portfolio"] is not None:
            guide_policy.resolve(saved["portfolio"])
        guide_policy.require_current(saved)
    fixed(plan, decision, readonly)
    if plan_only:
        return dict(summary, status="planned")
    require(not recording or not sources, "Local generators do not accept external replies")
    if not local_checker.enabled(task):
        require(checker.strip(), "Automatic selection requires an independent checker")
    require(not sources or not task.get("checker_assets"), "Local contracts need a standalone checker")
    selection = folder / "selected.json"
    stopped = []  # Attempts that finish left without a reply.
    if selection.exists():
        # Completed selections cannot change on resume, even if more replies arrive.
        readonly = True
        saved = flow.read(selection)
        guide_policy.require_current(saved)
        floor_only = saved["floor_only"] or stage1_floor
        finish = False
        stopped = saved.get("stopped_before", [])
    elif floor_only and not (readonly or recording or stage1_floor) and follow_up_open(folder):
        floor_only, finish = False, True  # Existing winners stay.
    alternatives = {}
    resources = local_checker.configured_resources(root) if local_checker.enabled(task) else None
    passed = {}
    sizes = flow.input_sizes(root / "inputs" / slug, task)
    floor = lost = None
    best = None
    floor_runs = []
    slow = {}  # Trial folders of solvers that pass only at the official limits.
    late_floors = []
    observations = []

    def passes(rows, official_only=False):
        name = "floor"  # choose() judges a single alternative the same way under either name.
        return choose.choose(task, {name: rows}, resources=resources, sizes=sizes,
                             official_only=official_only)["winner"] == name

    for stage in ("floor", "candidate"):
        if stage == "candidate" and floor_only:
            break
        failures = feedback(alternatives["floor"]) if stage == "candidate" and slow else []
        attempts = 1 if sources else settings["attempts"]
        previous = None  # The candidate that stopped early, while its successor is open.
        for attempt in range(1, attempts + 1):
            here = folder / f"{stage}-{attempt}"
            if here.name in stopped:
                break
            if finish and not sources and (stage == "candidate" or late_floors) and not (here / "reply.json").exists():
                stopped.append(here.name)
                break
            request = requests_auto.build(task, checker, instances, decision["profile"],
                                          decision["portfolio"], settings["packages"],
                                          decision["files"], decision["framework"],
                                          stage, attempt, floor, failures, lost,
                                          slow_floor=stage == "candidate" and passed["floor"] in slow,
                                          in_time=previous is not None and previous["name"] not in slow)
            if binding:
                deployment = flow.read(root / "automation/deployment.json")
                image = deployment["config"]["image"]
                request["messages"][0]["content"] += (
                    f" Target algorithm image {image}. Maintain compatibility with the Python 3.12 operator."
                )
                request.pop("request_id")
                request.update(binding)
                request["request_id"] = flow.digest(request)
            request_path = here / "request.json"
            if request_path.exists():
                guide_policy.verify_request(flow.read(request_path))
            fixed(request_path, request, readonly)
            key = request["request_id"]
            fixed(here / "chat.json", {"request_id": key, "messages": request["messages"]}, readonly)
            reply = here / "reply.json"
            if sources:
                fixed(reply, {"model": "local/" + decision["generator"],
                              "request_id": key, "source": sources[stage]}, readonly)
            elif not reply.exists():
                require(not readonly, f"Missing recorded answer: {here}")
                if provider is None:
                    return dict(summary, status="awaiting_reply", request_id=key,
                                request=(here / "chat.json").relative_to(root).as_posix())
                provider(here, request)
            if recording:
                require((here / "result.json").is_file(), "Run the pending evaluation first")
            record = trial(root, slug, here, request, readonly or recording)
            rows = record["tests"]
            if binding and task.get("checker"):
                observations.extend(rows)
                summary["checker_runtime"] = checker_intake.assessment(
                    observations, deployment["stage"], floor_only=stage1_floor)
            program = (here / "source.py").read_bytes().decode("utf8") if (here / "source.py").exists() else None
            strict = passes(rows)
            if stage == "floor":
                alternatives[stage] = rows
                if strict:
                    passed[stage] = here.name
                    floor = program
                    break
                if passes(rows, official_only=True):
                    late_floors.append((sum("error" in row for row in rows), -attempt, here.name, program, rows))
                failures = feedback(rows)
                continue
            against = previous or {"name": passed["floor"], "rows": alternatives["floor"], "runs": floor_runs}
            # Runs at the official limits alone count only while no solver passes the early trials.
            relaxed = not strict and against["name"] in slow and passes(rows, official_only=True)
            if not strict and not relaxed:
                if previous:
                    break
                alternatives[stage] = rows
                failures = feedback(rows)
                continue
            if relaxed:
                slow[here.name] = True
            choice, rounds = compare(root, slug, task, {"floor": against["rows"], "candidate": rows},
                                     {"floor": folder / against["name"], "candidate": here},
                                     resources=resources, sizes=sizes, readonly=readonly or recording,
                                     repeats=repeats, earlier=against["runs"], official_only=relaxed)
            if previous:
                if previous["name"] == passed["floor"]:
                    if choice["winner"] == stage:
                        best = choice, here.name
                    break
                # Two small losses in a row could exceed the limit, so the successor must beat the floor too.
                with_floor = choice["winner"] == stage and choose.choose(
                    task, {"floor": alternatives["floor"], "candidate": rows}, resources=resources, sizes=sizes,
                    repeats=[*previous["floor_runs"], *({"cases": record["cases"], "candidate": record[stage]}
                                                        for record in rounds)],
                    official_only=relaxed)
                if with_floor and with_floor["winner"] == stage:
                    losses = with_floor.get("small_input_losses")
                    best = {**choice, "replaced": previous["name"],
                            **({"small_input_losses_to_floor": losses} if losses else {})}, here.name
                elif "floor" in choice.get("failed_repeats", {}):  # Here that is the previous candidate.
                    best = {**best[0], "failed_repeat": choice["failed_repeats"]["floor"]}, best[1]
                break
            if best is None or choice["winner"] == stage or (
                    choice["scores"].get(stage, 0) > best[0]["scores"].get(stage, 0)):
                best = choice, here.name
            # Equal results on every case, decided by the time used, leave nothing to learn for another attempt.
            equal = "case_ratios" in choice and all(ratio == 1 for ratio in choice["case_ratios"].values())
            if choice["winner"] == stage or equal:
                early = choose.stopped_early(task, rows, sizes) if attempt < attempts else None
                if early is None:
                    break
                # The successor meets the candidate itself, or the floor if both gave equal results.
                previous = ({"name": here.name, "rows": rows, "runs": rounds_of(rounds, stage),
                             # With its failed runs: the successor may use a failure that decided this comparison.
                             "floor_runs": [*floor_runs, *({"cases": record["cases"], "floor": record["floor"]}
                                                           for record in rounds)]}
                            if choice["winner"] == stage else against)
                lost = {"attempt": attempt, "source": program, "decided_by": "early-stop", "largest_input": early}
                failures = []
                continue
            # A valid candidate that does not replace the floor uses up its attempt like a failed one.
            lost = defeat(task, choice, rounds, floor_runs, attempt, program, sizes)
            if relaxed:
                lost["missed_early_trials"] = True
            floor_runs.extend(rounds_of(rounds, "floor"))
            failures = feedback([*(row for record in rounds for row in record[stage]), *rows])
        if stage == "floor" and not passed:
            if not late_floors:
                return dict(summary, status="failed", errors=failures)
            # Last resort: an empty slot scores zero, a late first answer does not.
            _, _, passed[stage], floor, alternatives[stage] = min(late_floors, key=lambda item: item[:2])
            slow[passed[stage]] = True
    require(workflow.input_files(root, slug) == decision["files"], "Inputs changed during evaluation")
    if best:
        choice, passed["candidate"] = best
    else:
        choice = choose.choose(task, alternatives, resources=resources, sizes=sizes, official_only=bool(slow))
    winner = choice["winner"]
    require(winner in passed, "No complete checked alternative")
    trouble = failed_floor_repeat(folder) if winner == "floor" else choice.get("failed_repeat")
    if trouble:
        summary["warning"] = f"The selected {winner} failed a repeated run: {trouble}"
    selected = passed[winner]
    if selected in slow:
        text = (f"The selected {winner} failed an early trial or the extra 10 s trial. "
                "It passed every public case at its official limit")
        summary["warning"] = ". ".join(filter(None, (summary.get("warning"), text)))
    if "warning" in summary:
        choice = {**choice, "warning": summary["warning"]}
    source = folder / selected / "source.py"
    if stopped:
        choice = {**choice, "stopped_before": stopped}
    fixed(selection, {**binding, **choice, guide_policy.FIELD: guide_policy.CURRENT, "floor_only": floor_only, "selected": selected,
                      "source_sha256": flow.sha(source), "passing": passed}, readonly)
    return dict(summary, status="selected", winner=winner, selected=selected,
                source_sha256=flow.sha(source))
