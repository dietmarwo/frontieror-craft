"""Freeze, replay, preflight and review FrontierOR Main-track rounds."""
import argparse
import ast
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from assemble import assemble
import capabilities
import checker_intake
import flow
import local_checker
import stage1
from timing import elapsed_targets, validate_timing_profile
import requests_auto

ROOT = Path(__file__).resolve().parents[1]
FORMAT = 1
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
EST = timezone(timedelta(hours=-5), "EST")
QUALIFICATION_START_DAYS = (4, 11, 18, 25)


def timestamp():
    return datetime.now(UTC).isoformat()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, item):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write((json.dumps(item, sort_keys=True, indent=2, allow_nan=False) + "\n").encode())
    Path(stream.name).replace(path)


def slugs(root):
    result = sorted(p.parent.name for p in (root / "inputs").glob("*/task.json"))
    require(result and all(flow.plain_name(s) for s in result), "No eligible problem inputs")
    return result


def bytes_at(root, relative):
    path = root / relative
    require(path.is_file() and path.resolve().is_relative_to(root.resolve()), f"Missing or external file {relative}")
    return path.read_bytes()


def input_files(root, slug):
    base = root / "inputs" / slug
    return {
        p.relative_to(root).as_posix(): digest(bytes_at(root, p.relative_to(root)))
        for p in sorted(base.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    }


def task_paths(task):
    validate_timing_profile(task.get("timing_profile"))
    names = task["instances"]
    require(bool(names) and len(names) == len(set(names)) and all(flow.plain_name(n) for n in names),
            "Invalid task instance names")
    checker = task.get("checker")
    require(checker is None or flow.plain_name(checker), "Invalid checker filename")
    flow.stage1_floor_only(task)
    return names, checker


def embedded_checker(task, base):
    checker = task.get("checker")
    return base / checker if checker and not task.get("checker_assets") else None


def assemble_task(source, task, base, target):
    assemble(source, embedded_checker(task, base), target, task["objective"],
             timing_profile=task.get("timing_profile"),
             stage1_floor_only=flow.stage1_floor_only(task))


def freeze(root, model, missing=None):
    """Bind authentic, locally recorded responses to the exact source and assembled product.

    missing maps each input task left out of the archive to a short reason.
    """
    missing = missing or {}
    names = slugs(root)
    require(set(missing) < set(names), "Leave out input tasks only, and keep at least one")
    manifest = {"version": FORMAT, "framework": framework_hashes(), "problems": {}}
    if missing:  # A complete lock keeps its bytes.
        manifest["missing"] = dict(missing)
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "solve.py"
        for slug in names:
            if slug in missing:
                continue
            base = Path("inputs") / slug
            request_path = Path("exchange") / slug / "request.json"
            response_path = request_path.with_name("response.json")
            code = Path("generation") / (slug + ".py")
            request = json.loads(bytes_at(root, request_path))
            request_id = request.get("request_id")
            if request_id:
                require(flow.digest({k: v for k, v in request.items() if k != "request_id"}) == request_id,
                        f"{slug}: modified request")
            task = json.loads(bytes_at(root, base / "task.json"))
            require(request.get("task") == task, f"{slug}: request task differs")
            _, checker = task_paths(task)
            if flow.stage1_floor_only(task):
                require(request.get("stage") == "floor", f"{slug}: Stage 1 requires a floor request")
            if local_checker.enabled(task):
                manifest[local_checker.RESOURCE_FIELD] = local_checker.configured_resources(root)
            selected_path = root / "runs" / slug / "selected.json"
            selected = flow.read(selected_path) if selected_path.is_file() else {}
            response = json.loads(bytes_at(root, response_path)) if (root / response_path).is_file() else {}
            if response:
                require(response.get("request_id") == request_id, f"{slug}: recorded response request differs")
                saved_solver = response_path.with_name("solve.py")
                require(digest(bytes_at(root, saved_solver)) == response.get("sha256"),
                        f"{slug}: recorded response solver differs")
            source_hash = digest(bytes_at(root, code))
            if response.get("generation_sha256"):
                require(response["generation_sha256"] == source_hash, f"{slug}: recorded generation differs")
            assemble_task(root / code, task, root / base, target)
            if response:
                require(flow.sha(target) == response["sha256"], f"{slug}: assembled bytes differ from recorded solver")
            paths = {request_path.as_posix(): digest(bytes_at(root, request_path)), code.as_posix(): source_hash}
            if response:
                paths[response_path.as_posix()] = digest(bytes_at(root, response_path))
            manifest["problems"][slug] = {
                "files": input_files(root, slug) | paths,
                "source": code.as_posix(),
                "request": request_path.as_posix(),
                "algorithm_sha256": flow.sha(target),
                "model": response.get("model") or selected.get("model") or model,
                "spend_usd": selected.get("spend_usd"),
            }
    save(root / "round-lock.json", manifest)
    return manifest


def framework_hashes():
    folder = Path(__file__).resolve().parent
    modules = ("flow.py", "assemble.py", "timing.py", "capabilities.py", "supervisor.py",
               "round.py", "local_checker.py", "stage1.py", "stage1_runtime.py", "checker_intake.py")
    return {name: flow.sha(folder / name) for name in modules}


def verify_record(root, manifest):
    require(manifest["version"] == FORMAT and manifest["framework"] == framework_hashes(), "Framework hash changed")
    names, missing = slugs(root), manifest.get("missing", {})
    require("missing" not in manifest or (isinstance(missing, dict) and missing and set(missing) <= set(names)
            and all(isinstance(reason, str) for reason in missing.values())), "Problem coverage changed")
    packed = [slug for slug in names if slug not in missing]
    require(packed and list(manifest["problems"]) == packed, "Problem coverage changed")
    for slug, record in manifest["problems"].items():
        stored = {k: v for k, v in record["files"].items() if k.startswith(f"inputs/{slug}/")}
        task = flow.read(root / "inputs" / slug / "task.json")
        if local_checker.enabled(task):
            require(manifest.get(local_checker.RESOURCE_FIELD) == local_checker.configured_resources(root),
                    "Local checker resource policy changed")
        require(input_files(root, slug) == stored, f"{slug}: input inventory changed")
        for path, value in record["files"].items():
            require(digest(bytes_at(root, path)) == value, f"{slug}: changed {path}")


def replay(root, work):
    lock = flow.read(root / "round-lock.json")
    verify_record(root, lock)
    require(not work.exists() or (work.is_dir() and not any(work.iterdir())), "Replay requires an empty work directory")
    work.mkdir(parents=True, exist_ok=True)
    for slug, record in lock["problems"].items():
        started = time.monotonic()
        for relative in record["files"]:
            if relative.startswith(f"inputs/{slug}/"):
                target = work / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bytes_at(root, relative))
        task = flow.read(work / "inputs" / slug / "task.json")
        task_paths(task)
        target = work / "algorithms" / slug / "solve.py"
        target.parent.mkdir(parents=True)
        assemble_task(root / record["source"], task, work / "inputs" / slug, target)
        require(flow.sha(target) == record["algorithm_sha256"], f"{slug}: assembled hash mismatch")
        save(work / "runs" / slug / "replay.json", {
            **record, "elapsed_s": time.monotonic() - started, "at": timestamp(),
        })
    save(work / "round-lock.json", lock)
    result = preflight(work)
    if result["passed"]:
        _, archive = package(work)
        (work / "candidate.zip").write_bytes(archive)
    return result


def verify_work(work):
    lock = flow.read(work / "round-lock.json")
    require(lock["version"] == FORMAT and lock["framework"] == framework_hashes(), "Framework hash changed")
    require(sorted(p.name for p in (work / "algorithms").iterdir()) == list(lock["problems"]), "Algorithm coverage changed")
    for slug, record in lock["problems"].items():
        algorithm = work / "algorithms" / slug / "solve.py"
        require(not algorithm.is_symlink() and sorted(p.name for p in algorithm.parent.iterdir()) == ["solve.py"],
                f"{slug}: unexpected algorithm files")
        require(flow.sha(algorithm) == record["algorithm_sha256"], f"{slug}: algorithm hash changed")
        require(input_files(work, slug) == {k: v for k, v in record["files"].items() if k.startswith(f"inputs/{slug}/")},
                f"{slug}: inputs changed")
    return lock


def runtime_report(log, limit, elapsed, *, legacy=False, floor_only=False, timing_profile=None):
    """Join the final worker milestones with parent status and process time."""
    soft, hard = elapsed_targets(limit, timing_profile)
    events = {}
    for line in log.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and isinstance(item.get("event"), str):
            events[item["event"]] = item
    worker = events.get("runtime", {})
    child = events.get("child_exit", {})
    issue = None
    budget = events.get("budget", {})
    if timing_profile and limit == 10 and not all(
        type(budget.get(k)) in (float, int) and abs(budget[k] - v) <= 1e-5
        for k, v in (("limit", limit), ("soft", soft), ("hard", hard))
    ):
        issue = "wrong or absent conservative timing profile"
    elif child.get("code") != 0 or child.get("floor_only") is not floor_only or child.get("remaining_pids"):
        issue = "abnormal worker exit or recovery"
        # Only the supervisor's own stop event lists the remaining processes. A published answer means that floor passed.
        for name, ending in (("deadline", "stopped at the deadline"), ("memory", "stopped at the memory limit"),
                             ("orphan", "child process left running")):
            stop = events.get(name, {})
            if ("remaining_pids" in stop and stop.get("published") and not stop.get("floor_only")
                    and (name != "orphan" or stop.get("code") == 0)):
                issue += f", {ending}"
    elif legacy:
        # Prior supervisors lack ordered milestones. Still enforce a clean exit.
        # Their worker logs "deadline" when it returns at its own soft deadline,
        # as that contract required. A forced stop has no clean child_exit.
        if elapsed < hard:
            return None
        issue = "legacy supervisor exceeded the safety budget"
    elif floor_only and (worker.get("reason") != "floor_only" or worker.get("count") != 1):
        issue = "expected one floor publication"
    elif not floor_only and worker.get("reason") not in ("proof", "returned", "budget", "exhausted", "no_safe_step"):
        issue = "missing worker report"
    else:
        times = [worker.get(k) for k in ("first_s", "last_s", "search_stop_s")]
        if (not all(type(x) in (float, int) and math.isfinite(x) for x in times)
                or not 0 <= times[0] <= times[1] <= times[2] <= soft
                or not times[2] <= elapsed < hard):
            issue = "worker or process exceeded its safety budget"
    return {**worker, "safe": issue is None, "reason": issue or worker["reason"],
            "soft_s": soft, "hard_s": hard, "exit_s": elapsed, "margin_s": limit - elapsed}


def _published_check(base, checker, original, inp, out, report, label, *,
                     allow_missing=False, allow_rehearsal=False):
    """Only independently rerun published checkers contribute checker diagnostics."""
    require(out.is_file() and not out.is_symlink() and out.stat().st_size <= flow.MAX_OUTPUT_BYTES,
            f"{label}: invalid checker input")
    answer_hash = flow.sha(out)
    solution = flow.read(out)
    claim = solution.get("objective_value") if isinstance(solution, dict) else None
    report.unlink(missing_ok=True)
    _, _, stray = flow.run_limited(
        [sys.executable, "-B", base / checker, "--instance_path", inp, "--solution_path", out,
         "--result_path", report], report.parent, flow.CHECKER_SECONDS, label + " checker")
    require(not stray and flow.sha(inp) == flow.sha(original) and flow.sha(out) == answer_hash,
            f"{label}: checker left processes or modified trial files")
    try:
        if report.stat().st_size > flow.MAX_OUTPUT_BYTES:
            raise ValueError("oversized checker report")
        result = stage1.read_checker_report(report)
    except (OSError, ValueError) as exc:
        raise stage1.CheckerIssue("malformed-report") from exc
    # A historical rehearsal may have its own computed value, but an
    # adapter can never establish that a published field is missing.
    allow_rehearsal = allow_rehearsal and isinstance(result, dict) and "computed_objective_value" in result
    warning = stage1.verdict_warning(result)
    try:
        return stage1.checker_objective_report(result, claim, allow_missing=allow_missing,
                                               allow_rehearsal=allow_rehearsal), warning
    except stage1.CheckerIssue as issue:
        issue.warning = warning
        if issue.code == "infeasible":
            listed = result.get("violations")
            issue.violations = [text[:300] for text in listed if isinstance(text, str)][:3] if isinstance(listed, list) else []
        raise


def _trial_failure(name, limit, error):
    row = {"instance": name, "limit": limit, "error": str(error)}
    if isinstance(error, stage1.CheckerIssue):
        row["checker_status"] = error.code
        if error.warning:
            row["checker_warning"] = error.warning
        if getattr(error, "violations", None):
            row["checker_violations"] = error.violations
    return row


def case(work, slug, name, seconds, checker, cause="full", *, resources=None, deployed=False):
    base = work / "inputs" / slug
    algorithm = work / "algorithms" / slug / "solve.py"
    label = f"{slug}/{name}/{seconds:g}s/{cause}"
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        original = base / name
        inp, out, report = (tmp / name, tmp / "solution.json", tmp / "check.json")
        shutil.copyfile(original, inp)
        command = [sys.executable, "-B", algorithm, "--problem", slug, "--instance", inp,
                   "--output", out, "--time-limit", seconds]
        if cause == "floor":
            floor_work = tmp / "floor"
            floor_work.mkdir()
            out = floor_work / "incumbent.json"
            command.extend(["--supervised-work", floor_work, "--soft-end", time.monotonic() + seconds, "--floor-only"])
        usage = tmp / "peak-kib"
        command = measure_command(command, usage)
        try:
            elapsed, log, stray = flow.run_limited(command, algorithm.parent, seconds, label)
        except flow.ProcessExit as error:
            # A missing objective can stop the worker before publication. Use
            # the unpublished proposal only to obtain a fresh checker verdict.
            # Never trust solver stderr or turn the failed trial into a pass.
            if (not checker or error.code != 1 or error.stray or out.exists()
                    or flow.sha(inp) != flow.sha(original)):
                raise
            if cause == "floor":
                proposal = floor_work / "checking.json"
                if not floor_work.is_symlink() and proposal.is_file() and not proposal.is_symlink():
                    _published_check(base, checker, original, inp, proposal, report, label)
            elif cause == "candidate":
                # A full run cleans up its private worker files. A slow floor
                # may only have reached the checker there. One bounded local
                # floor replay can recover the diagnosis, never a selection.
                with algorithm.open("rb") as source:
                    supervised = source.readline(160).startswith(b'"""Fixed runtime copied into each standalone')
                if supervised:
                    try:
                        case(work, slug, name, min(10, seconds), checker, "floor",
                             resources=resources, deployed=deployed)
                    except stage1.CheckerIssue:
                        raise
                    except (ValueError, OSError, KeyError):
                        pass
            raise
        require(elapsed < seconds and not stray and out.is_file(), f"{label}: late, orphaned or missing solution")
        require(flow.sha(inp) == flow.sha(original), f"{label}: modified input")
        answer = flow.read(out)
        task_file = base / "task.json"
        task = flow.read(task_file) if not checker or task_file.is_file() else {}
        stage1_floor = flow.stage1_floor_only(task)
        require(not stage1_floor or checker == task["checker"], f"{label}: published checker required")
        audit = None
        if not checker and local_checker.enabled(task):
            resources = local_checker.configured_resources(work) if resources is None else resources
            audit = local_checker.audit(base, task, algorithm, inp, out, answer, tmp, label, resources)
        objective = answer.get("objective_value") if isinstance(answer, dict) else None
        if not stage1_floor:
            require(audit is not None or (isinstance(objective, (int, float))
                    and not isinstance(objective, bool) and math.isfinite(objective)), f"{label}: invalid objective")
        if checker:
            objective_evidence, warning = _published_check(
                base, checker, original, inp, out, report, label,
                allow_missing=stage1_floor, allow_rehearsal=not (stage1_floor or deployed))
        row = {"instance": name, "limit": seconds, "elapsed_s": elapsed,
               "peak_process_kib": int(usage.read_text()) if usage.is_file() else None,
               "objective": objective if audit is None else audit["claimed_objective"],
               "independent_checker": bool(checker), "log": log}
        if checker:
            row["checker_status"] = objective_evidence
            if warning:
                row["checker_warning"] = warning
        if stage1_floor:
            row["objective_evidence"] = objective_evidence
        if audit is not None:
            row["instance_source"] = "synthetic" if name in task["synthetic_instances"] else "organizer"
            row["local_checker_audit"] = audit
            row["independent_checker"] = local_checker.accepted(audit, resources)
            if not row["independent_checker"]:
                row["error"] = f"{label}: independent checker discrepancy"
        if cause != "floor":
            with algorithm.open("rb") as source:
                supervised = source.readline(160).startswith(b'"""Fixed runtime copied into each standalone')
                legacy = source.readline(160).strip() != b"# FrontierOR runtime policy v1"
            if supervised:
                runtime = runtime_report(log, seconds, elapsed, legacy=legacy, floor_only=stage1_floor,
                                         timing_profile=task.get("timing_profile"))
                if runtime:
                    row["runtime"] = runtime
                    if not runtime["safe"] and "error" not in row:
                        row["error"] = f"{label}: {runtime['reason']}{flow.solver_exception(log)}"
        return row


def official_run(task, row):
    """The extra 10 s trial of a longer task warns about slow starts. Only the official limit counts on the portal."""
    return row["limit"] == task.get("limits", {}).get(row["instance"], task["seconds"])


def preflight(work):
    """Run every public case. One failed extra trial must not block the archive with all other tasks."""
    work = work.resolve()
    lock = verify_work(work)
    rows = {}
    failed = False
    for slug in lock["problems"]:
        task = flow.read(work / "inputs" / slug / "task.json")
        names, checker = task_paths(task)
        values = []
        sizes = flow.input_sizes(work / "inputs" / slug, task)
        for name in names:
            official = task.get("limits", {}).get(name, task["seconds"])
            for limit in flow.trial_limits(official, sizes.get(name, 0)):
                try:
                    values.append(case(work, slug, name, limit, checker, resources=lock.get(local_checker.RESOURCE_FIELD)))
                except (ValueError, OSError, KeyError, SyntaxError) as error:
                    values.append(_trial_failure(name, limit, error))
        rows[slug] = values
        summary = ", ".join(
            f"{x['instance']} {x['limit']}s {x['elapsed_s']:.2f}s/{x['peak_process_kib']}KiB" if "error" not in x else
            f"{x['instance']} {x['limit']}s {'FAIL' if official_run(task, x) else 'extra trial failed'} "
            f"{x['error'].splitlines()[0]}" for x in values
        )
        failed = failed or any("error" in x and official_run(task, x) for x in values)
        print(f"{slug} hashes OK  {summary}", flush=True)
    report = {"lock_sha256": flow.sha(work / "round-lock.json"), "problems": rows,
              "passed": not failed, "at": timestamp()}
    save(work / "preflight.json", report)
    return report


def starter_intake(data, root, *, checkerless=False, synthetic=None):
    """Read the starter's downloaded data/problems layout, including checker assets."""
    require(synthetic is None or (checkerless and synthetic.is_dir()),
            "Supply an existing synthetic case directory with checkerless intake")
    target = root / "inputs"
    require(not target.exists() and not target.is_symlink(), "Use a fresh destination for intake")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".intake-", dir=root) as directory:
        stage = Path(directory)
        _starter_intake(data, stage, checkerless, synthetic)
        require(not target.exists() and not target.is_symlink(), "Intake destination already exists")
        audit = {slug: checker_intake.inspect_source(stage / "inputs" / slug / checker)
                 for slug in slugs(stage)
                 if (checker := flow.read(stage / "inputs" / slug / "task.json").get("checker"))}
        (stage / "inputs").rename(target)
    return audit


def _starter_intake(data, root, checkerless, synthetic):
    problems = sorted((data / "problems").glob("*/problem.json"))
    require(problems, "No starter init data found")
    for problem_file in problems:
        problem = flow.read(problem_file)
        slug = problem["slug"]
        require(flow.plain_name(slug) and slug == problem_file.parent.name, "Invalid starter slug")
        model_dir = problem_file.parent
        target = root / "inputs" / slug
        target.mkdir(parents=True)
        index_path = model_dir / "instances" / "index.json"
        index = flow.read(index_path) if index_path.exists() or not checkerless else []
        limits = {}
        for instance in index:
            name = instance["file"]
            require(flow.plain_name(name) and name not in limits and name != "task.json",
                    "Duplicate or invalid instance name")
            (target / name).write_bytes(bytes_at(model_dir, Path("instances") / name))
            limits[name] = instance["time_limit_s"]
        checker = None
        assets = []
        if problem.get("checker"):
            require(problem["checker"] == "checker/feasibility_check.py", "Unexpected starter checker path")
            source = model_dir / "checker"
            for entry in source.rglob("*"):
                if entry.is_file():
                    destination = target / entry.relative_to(source)
                    require(destination.name != "task.json" and destination.name not in limits, "Checker asset collision")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(bytes_at(source, entry.relative_to(source)))
                    if destination.name != "feasibility_check.py":
                        assets.append(destination.relative_to(target).as_posix())
            checker = "feasibility_check.py"
        if checker:
            require((target / checker).is_file(), f"{slug}: missing declared organizer checker")
        public = list(limits)
        examples = []
        if synthetic is not None and not checker:
            source = synthetic / slug
            if source.exists():
                for entry in flow.read(source / "index.json"):
                    name = entry["file"]
                    require(flow.plain_name(name) and name not in limits and name != "task.json",
                            "Duplicate or invalid synthetic instance name")
                    (target / name).write_bytes(bytes_at(source, Path(name)))
                    limits[name] = entry["time_limit_s"]
                    examples.append(name)
        require(public or (checkerless and not checker), f"{slug}: no public instances")
        task = {
            "slug": slug, "objective": problem["objective"], "statement": problem["description"],
            "input_schema": problem["instance_schema"], "output_schema": problem["solution_schema"],
            "output_json_schema": problem["solution_json_schema"], "checker": checker, "checker_assets": sorted(assets),
            "seconds": max(limits.values()) if limits else None, "instances": list(limits), "limits": limits,
        }
        if checkerless and not checker:
            task.update(checker_mode=local_checker.MODE, public_instances=public, synthetic_instances=examples)
        save(target / "task.json", task)


def openrouter(payload, url=OPENROUTER):
    token = os.environ.get("OPENROUTER_API_KEY")
    require(token, "OPENROUTER_API_KEY is required")
    request = urllib.request.Request(url, json.dumps(payload).encode(),
                                     {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)


def model_call(request_path, output, model, cap, estimate, sender=openrouter, code=True):
    """Read request.json and save one response. Reserve its declared maximum against the cap."""
    require(math.isfinite(cap) and math.isfinite(estimate) and 0 < estimate <= cap, "Model spend estimate exceeds cap")
    request = flow.read(request_path)
    run = output.parent
    run.mkdir(parents=True, exist_ok=True)
    require(not output.exists() and not (run / "call.json").exists(), "Use a fresh model output directory")
    prompt = request.get("messages") or [{"role": "user", "content": json.dumps(request, ensure_ascii=False)}]
    started = time.monotonic()
    record = {"request_sha256": flow.sha(request_path), "model": model, "messages": prompt,
              "spend_usd": None, "reserved_usd": estimate, "at": timestamp()}
    save(run / "call.json", record)
    try:
        response = sender({"model": model, "messages": prompt, "max_tokens": request.get("max_tokens", 12000),
                           "usage": {"include": True}})
        save(run / "reply.json", response)
        text = response["choices"][0]["message"]["content"]
        spend = response.get("usage", {}).get("cost")
        record.update(reply_sha256=flow.sha(run / "reply.json"), spend_usd=spend)
        require(isinstance(spend, (int, float)) and not isinstance(spend, bool) and 0 <= spend <= estimate,
                "Model cost missing or above reserved estimate")
        if code:
            text = flow.unfence(text)
            compile(text, str(output), "exec")
            capabilities.check_solver(ast.parse(text, filename=str(output)))
        output.write_text(text, encoding="utf-8")
        record.update(output_sha256=flow.sha(output), status="ok")
    except Exception as exc:
        record.update(status="failed", error=type(exc).__name__)
        raise
    finally:
        record["elapsed_s"] = time.monotonic() - started
        save(run / "call.json", record)
    return record


# Replaced by flow.floor_notice for large inputs.
FLOOR_RULE = ("The floor must produce a feasible solution in one second or ten percent of the solver limit, "
              "whichever is smaller. ")


def training_request(root, slug, stage, previous=()):
    base = root / "inputs" / slug
    task = flow.read(base / "task.json")
    _, checker = task_paths(task)
    if flow.stage1_floor_only(task):
        require(stage in ("analyst", "floor"), "Stage 1 floor-only cannot request a candidate")
    contract = {
        "analyst": "Explain the problem, all hard constraints, exact objective, and two candidate approaches.",
        "floor": "Write a complete Python module defining floor(instance), improve(instance,start,deadline,publish), "
                 "and validate(instance,answer) when the checker is absent or needs sidecars. "
                 + FLOOR_RULE +
                 "The improve function may be empty at this stage.",
        "candidate": "Return a complete Python module preserving the feasible floor and validator. Implement a different "
                     "improvement algorithm as improve(instance,start,deadline,publish). " + requests_auto.SEARCH_POLICY,
    }
    if stage != "analyst":
        contract[stage] += " " + requests_auto.RUNTIME_API + requests_auto.MODULE_POLICY + capabilities.POLICY
    if task.get("checker_assets") and stage != "analyst":
        contract[stage] += " The published checker relies on assets, so define validate(instance, answer) returning a dict with feasible and computed_objective_value."
    if flow.stage1_floor_only(task) and stage == "floor":
        contract[stage] += (" Only floor will run. Return a finite numeric objective_value computed from"
                            " the instance and your returned decisions, in the task's original units.")
    budgets = None if stage == "analyst" else flow.floor_budgets(base, task)
    if budgets:
        contract[stage] = contract[stage].replace(FLOOR_RULE, "") + flow.floor_notice(budgets)
    if flow.large_short_input(base, task):
        contract[stage] += flow.LARGE_SHORT_NOTICE
    if task.get("timing_profile"):
        contract[stage] += " On 10 s calls, plan for 5.60 s search, 5.75 s soft and 7.25 s hard cutoffs."
    prompt = {"instructions": contract[stage] + " Derive all solutions from the input. Use no network or embedded answers.",
              "task": task, "checker": (base / checker).read_text() if checker else None, "prior": list(previous)}
    return {"task": task, "stage": stage, "max_tokens": 12000, "messages": [{"role": "user", "content": json.dumps(prompt)}]}


def reference_ratio(value, reference, sense):
    """Local reference ratio, oriented so a larger score is better and capped at 2."""
    if value == reference:
        return 1.0
    worse = value > reference if sense == "minimize" else value < reference
    if not value or not reference or (value < 0) != (reference < 0):
        return 0.0 if worse else 2.0
    ratio = abs(value) / abs(reference)
    if ratio == 0:  # Both operands are nonzero, but the quotient underflowed.
        return 0.0 if worse else 2.0
    if (ratio > 1) == worse:
        ratio = 1 / ratio
    return min(2.0, ratio)


def score(task, results):
    """Rank eligible solvers on official-limit trials, excluding floor and smoke runs."""
    official = [row for row in results if "error" not in row and
                row.get("limit") == task.get("limits", {}).get(row["instance"], task.get("seconds"))]
    references = task.get("references") or {}
    if all(row["instance"] in references for row in official):
        gains = [reference_ratio(row["objective"], references[row["instance"]], task["objective"])
                 for row in official]
    else:
        # No common reference scale. Never let runtime alone outrank better answers.
        direction = 1 if task["objective"] == "maximize" else -1
        gains = [direction * row["objective"] for row in official]
    count = max(1, len(official))
    return (math.fsum(gains) / count, -sum("error" in row for row in results),
            -math.fsum(row.get("elapsed_s", 0.) / row.get("limit", 1) for row in official) / count)


def check_source(root, slug, path, floor=False):
    task = flow.read(root / "inputs" / slug / "task.json")
    names, checker = task_paths(task)
    resources = local_checker.configured_resources(root) if local_checker.enabled(task) else None
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        shutil.copytree(root / "inputs" / slug, tmp / "inputs" / slug)
        target = tmp / "algorithms" / slug / "solve.py"
        target.parent.mkdir(parents=True)
        base = root / "inputs" / slug
        assemble_task(path, task, base, target)
        results = []
        sizes = flow.input_sizes(base, task)
        for name in names:
            official = task.get("limits", {}).get(name, task["seconds"])
            size = sizes.get(name, 0)
            for limit in ([flow.floor_trial_seconds(official, size)] if floor else flow.trial_limits(official, size)):
                try:
                    results.append(case(tmp, slug, name, limit, checker, "floor" if floor else "candidate",
                                        resources=resources, deployed=(root / "automation/deployment.json").is_file()))
                except (OSError, ValueError, KeyError) as error:
                    results.append(_trial_failure(name, limit, error))
        save(path.parent / "tests.json", results)
        return results


def repeat_source(root, slug, sources, names, reverse=False):
    """Run each named case once more per source at its official limit. Neighbouring runs alternate the order."""
    base = root / "inputs" / slug
    task = flow.read(base / "task.json")
    _, checker = task_paths(task)
    deployed = (root / "automation/deployment.json").is_file()
    rows = {label: [] for label in sources}
    with tempfile.TemporaryDirectory() as temporary:
        for label, path in sources.items():
            work = Path(temporary) / label
            shutil.copytree(base, work / "inputs" / slug)
            target = work / "algorithms" / slug / "solve.py"
            target.parent.mkdir(parents=True)
            assemble_task(path, task, base, target)
        for index, name in enumerate(names):
            limit = task.get("limits", {}).get(name, task["seconds"])
            for label in sorted(sources, reverse=bool((index + reverse) % 2)):
                try:
                    row = case(Path(temporary) / label, slug, name, limit, checker, "candidate", deployed=deployed)
                except (OSError, ValueError, KeyError) as error:
                    row = _trial_failure(name, limit, error)
                rows[label].append({**row, "phase": "full"})
    return rows


def generate(root, slug, config, sender=openrouter):
    """Run analyst, floor and one candidate with bounded feedback attempts."""
    import tomllib

    settings = tomllib.loads(config.read_text())["round"]
    methods = settings["models"]
    estimate = float(settings["reserve_per_call_usd"])
    max_attempts = int(settings.get("candidate_attempts", 2))
    require(1 <= max_attempts <= 10, "candidate_attempts must be in 1..10")
    run = root / "runs" / slug
    task = flow.read(root / "inputs" / slug / "task.json")
    require(not (root / "generation" / (slug + ".py")).exists(), "Generation already selected; use a fresh root")
    require(not (root / "exchange" / slug / "request.json").exists(), "Generation request already present")

    def call(stage, attempt, prior, output, code):
        used = {"problem": 0., "round": 0.}
        for item in (root / "runs").glob("*/*/call.json"):
            record = flow.read(item)
            cost = record.get("spend_usd")
            reserved = record["reserved_usd"] if cost is None else cost
            used["round"] += reserved
            if item.is_relative_to(run):
                used["problem"] += reserved
        remaining = min(settings["round_cap_usd"] - used["round"], settings["problem_cap_usd"] - used["problem"])
        folder = run / f"{stage}-{attempt}"
        request_path = folder / "request.json"
        require(not request_path.exists(), f"Model stage output exists: {folder}")
        save(request_path, training_request(root, slug, stage, prior))
        return model_call(request_path, folder / output, methods[stage], remaining, estimate, sender, code)


    call("analyst", 1, (), "analysis.txt", False)
    analysis = (run / "analyst-1" / "analysis.txt").read_text()
    call("floor", 1, (analysis,), "solve.py", True)
    floor = run / "floor-1" / "solve.py"
    require(all("error" not in row for row in check_source(root, slug, floor, floor=True)), f"{slug}: floor gate failed")
    alternatives = [(floor, check_source(root, slug, floor))]
    feedback = []
    candidate_attempts = 0 if flow.stage1_floor_only(task) else max_attempts
    for attempt in range(1, candidate_attempts + 1):
        try:
            call("candidate", attempt, [analysis, floor.read_text(), *feedback], "solve.py", True)
            answer = run / f"candidate-{attempt}" / "solve.py"
            results = check_source(root, slug, answer, floor=True) + check_source(root, slug, answer)
            save(answer.parent / "tests.json", results)
        except (ValueError, SyntaxError, OSError, KeyError) as error:
            feedback.append(str(error))
            continue
        alternatives.append((answer, results))
        if all("error" not in row for row in results):
            break
        # The rules named by the checker can quote the instance. Only the automatic workflow filters them.
        feedback.append(json.dumps([{k: v for k, v in row.items() if k != "checker_violations"} for row in results]))
    eligible = [(path, results) for path, results in alternatives if all("error" not in row for row in results)]
    require(eligible, f"{slug}: no candidate passed")
    source, results = eligible[0] if flow.stage1_floor_only(task) else max(
        eligible, key=lambda item: score(task, item[1]))
    target = root / "generation" / (slug + ".py")
    target.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(source, target)
    request_path = root / "exchange" / slug / "request.json"
    selection = flow.read(source.parent / "call.json")
    require(not request_path.exists(), "Generation request already present")
    request_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source.parent / "request.json", request_path)
    save(run / "selected.json", {"algorithm_sha256": flow.sha(target), "model": selection["model"],
                                 "spend_usd": selection["spend_usd"], "tests": results,
                                 "selected_source": source.relative_to(root).as_posix()})
    return results


def record_chat(root, request_path, reply, model, select=False):
    request = flow.read(request_path)
    slug = request["task"]["slug"]
    require(slug in slugs(root), "Unknown problem")
    task = flow.read(root / "inputs" / slug / "task.json")
    require(request["task"] == task, "Chat request task changed")
    stage = request["stage"]
    require(stage in {"analyst", "floor", "candidate"}, "Unknown chat stage")
    if flow.stage1_floor_only(task):
        require(stage in {"analyst", "floor"}, "Stage 1 floor-only cannot record a candidate")
    require(not select or stage in {"floor", "candidate"}, "Only solver replies can be selected")
    request_hash = flow.sha(request_path)
    output = root / "runs" / slug / f"chat-{stage}-{request_hash[:16]}"
    already_recorded = output.exists()
    require(not already_recorded or select, "Chat reply already recorded")
    raw = reply.read_text()
    text = raw
    if stage != "analyst":
        text = flow.unfence(text)
        compile(text, str(reply), "exec")
        capabilities.check_solver(ast.parse(text, filename=str(reply)))
    source = output / ("analysis.txt" if stage == "analyst" else "solve.py")
    if already_recorded:
        record = flow.read(output / "call.json")
        require(record["model"] == model and record["request_sha256"] == request_hash
                and record["reply_sha256"] == flow.sha(reply)
                and record["reply_sha256"] == flow.sha(output / "reply.txt")
                and record["output_sha256"] == flow.sha(source), "Chat reply or provenance changed")
    else:
        output.mkdir(parents=True)
        shutil.copyfile(request_path, output / "request.json")
        shutil.copyfile(reply, output / "reply.txt")
        source.write_text(text)
        record = {"model": model, "request_sha256": request_hash, "reply_sha256": flow.sha(output / "reply.txt"),
                  "output_sha256": flow.sha(source), "elapsed_s": None, "spend_usd": None, "at": timestamp()}
        save(output / "call.json", record)
    if stage == "analyst":
        return output
    checked = check_source(root, slug, source, floor=True)
    if stage == "candidate" or select:
        checked += check_source(root, slug, source)
        save(output / "tests.json", checked)
    require(all("error" not in row for row in checked), f"{slug}: chat reply failed checker or timing gate; see {output}")
    if select:
        target = root / "generation" / (slug + ".py")
        request_target = root / "exchange" / slug / "request.json"
        require(not target.exists() and not request_target.exists(), "A reply is already selected")
        target.parent.mkdir(parents=True, exist_ok=True)
        request_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        shutil.copyfile(request_path, request_target)
        save(root / "runs" / slug / "selected.json", {
            "model": model, "spend_usd": None, "algorithm_sha256": flow.sha(target),
            "tests": checked, "selected_source": source.relative_to(root).as_posix(),
        })
    return output


def package(work):
    lock = verify_work(work)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for slug in lock["problems"]:
            entry = zipfile.ZipInfo(f"{slug}/solve.py", (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, bytes_at(work, Path("algorithms") / slug / "solve.py"),
                             compress_type=zipfile.ZIP_DEFLATED, compresslevel=flow.COMPRESS_LEVEL)
    data = buffer.getvalue()
    require(len(data) <= flow.MAX_ARCHIVE_BYTES, "Archive exceeds Main-track size limit")
    return lock, data


def ledger(work):
    path = work / "ledger.json"
    return flow.read(path) if path.exists() else []


def submission_api():
    # Uses the starter's API formats and client without modifying the starter.
    from frontieror.api import api
    return api


def submission_slot(instant):
    """Return the local round and upload date for an admitted instant."""
    require(instant.utcoffset() is not None, "Submission clock must have a time zone")
    est = instant.astimezone(EST)
    if (est.year, est.month) == (2027, 1):
        for number, first in enumerate(QUALIFICATION_START_DAYS, 1):
            if first <= est.day < first + 5:
                return number, est.date()
        return None
    if instant.astimezone(UTC).hour >= 5:
        return None, est.date()
    return None


def portal_field(me, path):
    for key in path:
        require(isinstance(me, dict) and key in me, "Portal /me field missing from confirmed schema")
        me = me[key]
    return me


def confirmed_portal_round(schema, local_round):
    """Bind an operator-confirmed /me schema to the calendar round."""
    require(local_round is not None, "Confirmed portal schema is only supported in January qualification")
    require(isinstance(schema, dict) and set(schema) == {
        "stage_path", "stage_value", "round_path", "round_type",
    }, "Invalid confirmed portal schema")
    stage_path, round_path = schema["stage_path"], schema["round_path"]
    require(all(isinstance(path, list) and path
                and all(isinstance(key, str) and key for key in path)
                for path in (stage_path, round_path))
            and stage_path != round_path, "Invalid confirmed portal field paths")
    stage = schema["stage_value"]
    require(type(stage) is int or isinstance(stage, str) and stage.strip(),
            "Invalid confirmed portal stage value")
    round_type = schema["round_type"]
    require(round_type in ("integer", "decimal-string"), "Invalid confirmed portal round type")
    number = local_round if round_type == "integer" else str(local_round)
    return ((tuple(stage_path), stage, "stage"), (tuple(round_path), number, "round"))


def check_submission_portal(api, problems, confirmed_round=()):
    me = api.me()
    require(me.get("submissions_left_today", 0) > 0, "No submissions left today")
    for path, expected, label in confirmed_round:
        observed = portal_field(me, path)
        require(type(observed) is type(expected) and observed == expected,
                f"Portal {label} does not match the expected qualification {label}")
    require(set(problems) == {p["slug"] for p in api.problems()}, "Current round coverage differs")
    return me.get("stage"), me.get("round")


def submit(work, image, requirements, api, confirm=input, now=None, wait=time.sleep, attempts=180, *,
           portal_schema=None):
    require(image in {"python-3.12", "python-3.14"}, "Unsupported submission image")
    require(not requirements or all(re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+", p)
                                    for p in requirements.splitlines()), "Extra packages must be pinned")
    clock = now or (lambda: datetime.now(UTC))
    slot = submission_slot(clock())
    require(slot is not None, "Outside submission window")
    confirmed_round = confirmed_portal_round(portal_schema, slot[0]) if portal_schema is not None else ()
    lock, archive = package(work)
    # The API path would have to acknowledge missing folders. That stays a decision in the dashboard.
    require(not lock.get("missing"), f"This archive leaves out {', '.join(sorted(lock.get('missing', {})))}. "
            "The owner must upload candidate.zip in the portal dashboard, which asks to confirm missing folders.")
    report = preflight(work)
    require(report["passed"] and report["lock_sha256"] == flow.sha(work / "round-lock.json"), "Preflight unavailable or stale")
    portal_round = check_submission_portal(api, lock["problems"], confirmed_round)
    require(submission_slot(clock()) == slot, "Submission window changed")
    archive_hash = digest(archive)
    phrase = f"yes {archive_hash[:12]}"
    question = f"Submit {archive_hash} in {image}, packages {requirements or '(none)'}? Type {phrase}: "
    require(confirm(question).strip() == phrase, "Submission declined")
    require(submission_slot(clock()) == slot, "Submission window changed")
    require(package(work) == (lock, archive), "Algorithms changed after confirmation")
    require(check_submission_portal(api, lock["problems"], confirmed_round) == portal_round,
            "Portal stage or round changed after confirmation")
    require(submission_slot(clock()) == slot, "Submission window changed")
    try:
        queued = api.submit_main(archive, image, requirements, acknowledge_missing=False)
        submission_id = queued["id"]
        require(type(submission_id) is int or isinstance(submission_id, str) and submission_id.strip(),
                "Missing submission ID")
    except Exception:
        raise ValueError("Upload outcome unknown. Check the portal submission history and quota before retrying.") from None
    records = ledger(work)
    entry = {"id": submission_id, "at": timestamp(), "archive_sha256": archive_hash,
             "algorithms": {s: r["algorithm_sha256"] for s, r in lock["problems"].items()}, "result": queued}
    records.append(entry)
    save(work / "ledger.json", records)
    versions = work / "versions"
    versions.mkdir(exist_ok=True)
    for slug, key in entry["algorithms"].items():
        with zipfile.ZipFile(io.BytesIO(archive)) as packed:
            (versions / (key + ".py")).write_bytes(packed.read(f"{slug}/solve.py"))
    for _ in range(attempts):
        result = api.submission(submission_id)
        entry["result"] = result
        save(work / "ledger.json", records)
        if result["status"] in {"completed", "failed"}:
            break
        wait(10)
    return entry


def private_scores(entry):
    for problem in entry["result"].get("problems", []):
        scores = [i["score"] for i in problem.get("instances", [])
                  if i.get("set") == "private" and isinstance(i.get("score"), (int, float))]
        if scores:
            yield problem["slug"], sum(scores) / len(scores)


def status(work):
    records = ledger(work)
    if not records:
        print("No recorded submissions.")
        return
    previous = dict(private_scores(records[-2])) if len(records) > 1 else {}
    latest = records[-1]
    print(latest["id"], latest["result"]["status"])
    for slug, score in private_scores(latest):
        print(slug, score, "change", score - previous[slug] if slug in previous else None)
    for problem in latest["result"].get("problems", []):
        for instance in problem.get("instances", []):
            if instance.get("error") or instance.get("score") == 0:
                print(problem["slug"], instance["name"], instance.get("error") or "zero")


def champion(work, destination):
    lock = verify_work(work)
    best = {}
    for entry in ledger(work):
        if entry["result"]["status"] != "completed":
            continue
        for slug, score in private_scores(entry):
            if slug not in best or score > best[slug][0]:
                best[slug] = score, entry["algorithms"][slug]
    require(set(best) == set(lock["problems"]), "No complete privately scored champion")
    require(not destination.exists(), "Champion target already exists")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for slug, (_, key) in sorted(best.items()):
            data = bytes_at(work, Path("versions") / (key + ".py"))
            require(digest(data) == key, f"{slug}: champion algorithm changed")
            entry = zipfile.ZipInfo(f"{slug}/solve.py", (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED,
                             compresslevel=flow.COMPRESS_LEVEL)
    archive_bytes = buffer.getvalue()
    require(len(archive_bytes) <= flow.MAX_ARCHIVE_BYTES, "Champion exceeds Main-track size limit")
    with destination.open("xb") as stream:
        stream.write(archive_bytes)


def measure_command(command, usage):
    return [sys.executable, "-B", "-c", """
import resource
import runpy
import sys
from pathlib import Path

usage = Path(sys.argv[1])
sys.argv = sys.argv[2:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    peak = max(resource.getrusage(who).ru_maxrss
               for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN))
    usage.write_text(str(peak))
""", usage, *command[2:]]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="mode", required=True)
    command = sub.add_parser("intake")
    command.add_argument("data", type=Path)
    command.add_argument("--checkerless", action="store_true")
    command.add_argument("--synthetic", type=Path, help="Separate slug directories containing index.json and synthetic cases")
    command = sub.add_parser("freeze")
    command.add_argument("--model", default="unspecified",
                         help="label for responses that record no model; a note, not proof of authorship")
    for name in ("replay", "preflight", "status", "submit", "champion"):
        command = sub.add_parser(name)
        command.add_argument("work", type=Path)
        if name == "submit":
            command.add_argument("--image", choices=("python-3.12", "python-3.14"), default="python-3.12")
            command.add_argument("--requirements", type=Path)
            command.add_argument("--confirmed-portal-schema", type=Path,
                                 help="operator-confirmed /me stage and round field mapping for January")
        if name == "champion":
            command.add_argument("archive", type=Path)
    command = sub.add_parser("request")
    command.add_argument("slug")
    command.add_argument("stage", choices=("analyst", "floor", "candidate"))
    command.add_argument("output", type=Path)
    command.add_argument("--prior", type=Path, action="append", default=[])
    command = sub.add_parser("record-chat")
    command.add_argument("request", type=Path)
    command.add_argument("reply", type=Path)
    command.add_argument("--model", required=True)
    command.add_argument("--select", action="store_true")
    command = sub.add_parser("generate")
    command.add_argument("slug")
    command.add_argument("config", type=Path)
    command = sub.add_parser("model")
    command.add_argument("request", type=Path)
    command.add_argument("output", type=Path)
    command.add_argument("--model", required=True)
    command.add_argument("--cap", type=float, required=True)
    command.add_argument("--estimate", type=float, required=True)
    command.add_argument("--text", action="store_true")
    args = parser.parse_args(argv)
    if args.mode == "intake":
        audit = starter_intake(args.data, args.root, checkerless=args.checkerless, synthetic=args.synthetic)
        print(json.dumps({"checker_intake": audit}, indent=2, sort_keys=True))
    elif args.mode == "freeze":
        lock = freeze(args.root, args.model)
        print(f"Frozen {len(lock['problems'])} problem responses")
    elif args.mode == "replay":
        return int(not replay(args.root, args.work)["passed"])
    elif args.mode == "preflight":
        return int(not preflight(args.work)["passed"])
    elif args.mode == "status":
        status(args.work)
    elif args.mode == "submit":
        require(sys.stdin.isatty(), "Submission requires an interactive terminal for fresh confirmation")
        requirements = args.requirements.read_text().strip() if args.requirements else None
        portal_schema = flow.read(args.confirmed_portal_schema) if args.confirmed_portal_schema else None
        require(args.confirmed_portal_schema is None or isinstance(portal_schema, dict),
                "Expected a confirmed portal schema object")
        print(submit(args.work, args.image, requirements, submission_api(), portal_schema=portal_schema)["id"])
    elif args.mode == "champion":
        champion(args.work, args.archive)
    elif args.mode == "request":
        require(args.slug in slugs(args.root), "Unknown problem")
        save(args.output, training_request(args.root, args.slug, args.stage, [p.read_text() for p in args.prior]))
    elif args.mode == "record-chat":
        print(record_chat(args.root, args.request, args.reply, args.model, args.select))
    elif args.mode == "generate":
        require(args.slug in slugs(args.root), "Unknown problem")
        generate(args.root, args.slug, args.config)
    elif args.mode == "model":
        model_call(args.request, args.output, args.model, args.cap, args.estimate, code=not args.text)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, SyntaxError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
