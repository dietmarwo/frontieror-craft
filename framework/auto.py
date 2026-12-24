"""Classify problems, generate and compare solvers, then build a fresh replayable round."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from automation import fixed, plain_tree, process
import choose
import deployment
import flow
import guide_policy
import local_checker
import portfolio
import providers
import round as workflow
from round import require, save

ERRORS = (ValueError, OSError, KeyError, TypeError, SyntaxError, OverflowError, IndexError)


def settings_for(root, packages=None, attempts=None, readonly=False):
    path = root / "automation" / "settings.json"
    saved = flow.read(path) if path.exists() else {"packages": [], "attempts": 2}
    declared = saved["packages"] if packages is None else packages
    portfolio.package_declarations(declared)
    count = saved["attempts"] if attempts is None else attempts
    require(type(count) is int and 1 <= count <= 5, "Expected one to five attempts per stage")
    settings = {"packages": sorted(declared), "attempts": count}
    key = deployment.bind(root, {**saved, **settings})
    if key is not None:
        settings["deployment_sha256"] = key
    fixed(path, settings, readonly)
    return settings


def batch(root, settings, **options):
    inputs = root / "inputs"
    require(inputs.is_dir() and not inputs.is_symlink(), "Missing local inputs directory")
    tasks = sorted(p.name for p in inputs.iterdir() if p.is_dir() or p.is_symlink())
    require(tasks, "No problems")
    report = {}
    for slug in tasks:
        try:
            report[slug] = process(root, slug, settings, **options)
        except ERRORS as exc:
            report[slug] = {"status": "failed", "error": str(exc)[:800]}
        except Exception as exc:  # A surprise in one task, such as deep recursion, must not stop the others.
            report[slug] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:800]}
    return report


def record(root, settings, slug, request_id, path, model):
    """Record only the pending request. The next run checks the answer and can request repair."""
    require(isinstance(model, str) and model.isprintable() and model.strip() and not model.startswith("local/"),
            "Use a nonempty chat model label")
    state = process(root, slug, settings, recording=True)
    require(state["status"] == "awaiting_reply" and state["request_id"] == request_id,
            "No matching pending request")
    folder = (root / state["request"]).parent
    require(not (folder / "hosted").exists(), "Review the existing hosted call first")
    target = folder / "reply.json"
    require(not target.exists(), "An answer is already recorded")
    raw = path.read_bytes()
    text = raw.decode("utf8")
    source = flow.unfence(text)
    removed = {"fence_removed": True} if source != text else {}
    # Keep what the model sent. Drop a copy left by an interrupted earlier call.
    (folder / "reply.raw").unlink(missing_ok=True)
    if removed:
        (folder / "reply.raw").write_bytes(raw)
    save(target, {"request_id": request_id, "model": model, "source": source})
    fixed(folder / "received.json", {"reply_sha256": flow.sha(target)})
    return {"status": "recorded", "request_id": request_id, "model": model, **removed}


def checker_record(root, slug, request_id=None, source=None, author=None):
    """Prepare or record an isolated checker reply before generating solvers."""
    require(slug.isidentifier() and not (root / "inputs").is_symlink(), "Invalid checker slug")
    base = root / "inputs" / slug
    plain_tree(base)
    request = local_checker.request(flow.read(base / "task.json"))
    fixed(base / local_checker.REQUEST, request)
    if source is None:
        return {"request_id": request["request_id"], "request": str(base / local_checker.REQUEST)}
    require(request_id == request["request_id"], "Checker reply does not match the isolated request")
    require(isinstance(author, str) and author.strip() and author.isprintable(), "Record checker author")
    target = base / local_checker.CHECKER
    receipt = base / local_checker.RECORD
    require(not (root / "automation" / slug / "plan.json").exists(), "Solver generation already started")
    require(not receipt.exists(), "A checker answer is already recorded")
    program = source.read_bytes()
    compile(program, str(source), "exec")
    if target.exists():
        require(target.read_bytes() == program, "Incomplete checker record has different source")
    else:
        with target.open("xb") as stream:
            stream.write(program)
    fixed(receipt, {"author": author, "source": local_checker.MODE,
                    "request_id": request_id, "checker_sha256": flow.sha(target)})
    return local_checker.provenance(base, flow.read(base / "task.json"))


def archive_record(output):
    frozen, work = output / "frozen", output / "replay"
    for path in (frozen, work):
        plain_tree(path)
    lock = flow.read(frozen / "round-lock.json")
    workflow.verify_record(frozen, lock)
    require(workflow.verify_work(work) == lock, "Round lock mismatch")
    preflight = flow.read(work / "preflight.json")
    require(preflight["passed"] is True and preflight["lock_sha256"] == flow.sha(work / "round-lock.json"),
            "Incomplete preflight")
    return {"version": 1, "frozen": flow.inventory(frozen), "replay": flow.inventory(work)}


def verify(output):
    expected = flow.read(output / "automation-lock.json")
    require(archive_record(output) == expected, "Build evidence or archive changed")
    frozen = output / "frozen"
    missing = flow.read(frozen / "round-lock.json").get("missing", {})
    decisions = batch(frozen, settings_for(frozen, readonly=True), readonly=True)
    for slug, record in decisions.items():
        if slug in missing:
            require(not (frozen / "automation" / slug / "selected.json").exists(),
                    f"{slug}: listed as missing but has a selection, build a fresh bundle that packs it")
            continue
        require(record["status"] == "selected", f"{slug}: invalid selection: {record.get('error', record['status'])}")
        require(flow.sha(frozen / "generation" / (slug + ".py")) == record["source_sha256"],
                f"{slug}: generation differs from the selected answer")
    receipt = {"status": "verified", "problems": len(decisions) - len(missing),
               "archive_sha256": expected["replay"]["candidate.zip"]}
    if missing:
        receipt["missing"] = sorted(missing)
    return receipt


def missing_reason(state, frozen):
    """Last status and first error line, without the temporary build path."""
    error = state.get("error") or next((row["error"] for row in state.get("errors", [])), "")
    for prefix in (frozen.resolve(), frozen):
        error = error.replace(str(prefix) + os.sep, "")
    line = error.split("\n", 1)[0]
    return (state["status"] + (": " + line if line else ""))[:200]


def checked_floor(folder, task=None, sizes=None, resources=None):
    """A floor attempt that ran without an error row, so the task can still be packed.

    With a task, a slow floor counts too: one that passed every case at its official limit.
    """
    for path in sorted(folder.glob("floor-*/result.json")):
        try:
            tests = flow.read(path)["tests"]
            if tests and all("error" not in case for case in tests):
                return True
            if task and choose.choose(task, {"floor": tests}, resources=resources, sizes=sizes, official_only=True)["winner"]:
                return True
        except ERRORS:
            pass  # A damaged record must not stop the other tasks.
    return False


def packable(frozen, slug):
    base = frozen / "inputs" / slug
    try:
        task = flow.read(base / "task.json")
        sizes = flow.input_sizes(base, task)
        resources = local_checker.configured_resources(frozen) if local_checker.enabled(task) else None
    except ERRORS:
        task = sizes = resources = None
    return checked_floor(frozen / "automation" / slug, task, sizes, resources)


def build(root, output, allow_missing=()):
    """Stage beside the destination. Publish only a complete independent replay.

    allow_missing names unselected tasks to leave out of the archive.
    """
    require(not output.exists() and not output.is_symlink(), "Use a fresh output path")
    for name in ("inputs", "automation"):
        require(not output.resolve().is_relative_to(root / name), "Build outside input and trial trees")
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as stage:
        tmp = Path(stage) / "bundle"
        frozen = tmp / "frozen"
        for name in ("inputs", "automation"):
            plain_tree(root / name)
            shutil.copytree(root / name, frozen / name)
        decisions = batch(frozen, settings_for(frozen, readonly=True), readonly=True)
        require(len(set(allow_missing)) == len(allow_missing), "Name each --allow-missing slug only once")
        for slug in allow_missing:
            require(slug in decisions and (frozen / "inputs" / slug / "task.json").is_file(),
                    f"--allow-missing {slug}: no such input task, check the spelling and the folders under inputs/")
            require(not (frozen / "automation" / slug / "selected.json").exists(),
                    f"--allow-missing {slug}: this task has a selection, remove the option to pack it")
            require(not packable(frozen, slug),
                    f"--allow-missing {slug}: this task has a checked floor, use run --finish to pack it. "
                    f"If that fails, move automation/{slug} out of the workspace and run the task again. "
                    "With that folder moved out, the option also works")
        require(len(allow_missing) < len(decisions), "Nothing to pack, select at least one task first")
        missing = {}
        for slug, state in decisions.items():
            folder = frozen / "automation" / slug
            if slug in allow_missing:
                missing[slug] = missing_reason(state, frozen)
                continue
            if state["status"] != "selected":
                if not (frozen / "inputs" / slug / "task.json").is_file():
                    advice = f"inputs/{slug} has no task.json, move it out of inputs/ if it is no problem"
                elif (folder / "selected.json").exists():
                    advice = ("Its selection no longer verifies: restore the changed files, or move "
                              f"automation/{slug} out of the workspace and run the task again")
                elif packable(frozen, slug):
                    advice = ("It has a checked floor: use run --finish to pack its best solver. If that fails, move "
                              f"automation/{slug} out of the workspace and run the task again")
                else:
                    advice = (f"Try run --finish first. If its attempts are used up, move automation/{slug} "
                              f"out of the workspace for new ones. To upload without it, add --allow-missing {slug}")
                raise ValueError(f"{slug}: missing selection, {state}. {advice}")
            trial = folder / state["selected"]
            result = flow.read(trial / "result.json")
            source = frozen / "generation" / (slug + ".py")
            request = frozen / "exchange" / slug / "request.json"
            for target in (source, request):
                target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(trial / "source.py", source)
            shutil.copyfile(trial / "request.json", request)
            save(frozen / "runs" / slug / "selected.json", {
                "model": result["model"], "tests": result["tests"],
                guide_policy.FIELD: guide_policy.CURRENT,
                "spend_usd": providers.spending(folder, state["generator"] != "model"),
                "selected_source": (trial / "source.py").relative_to(frozen).as_posix(),
                "algorithm_sha256": flow.sha(source),
            })
        workflow.freeze(frozen, "unspecified", missing)
        report = workflow.replay(frozen, tmp / "replay")
        require(report["passed"], "Replay failed preflight, no archive published")
        save(tmp / "automation-lock.json", archive_record(tmp))
        receipt = verify(tmp)
        require(not output.exists(), "Output already exists")
        tmp.rename(output)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="local inputs and automation records")
    modes = parser.add_subparsers(dest="action", required=True)
    plan = modes.add_parser("plan")
    cmd = modes.add_parser("run")
    for sub in (plan, cmd):
        sub.add_argument("--package", action="append", help="allowed target package or exact pin")
        sub.add_argument("--attempts", type=int, help="maximum attempts per stage (default 2)")
    cmd.add_argument("--floor-only", action="store_true", help="select a checked floor, or keep a candidate that has won and waits only for its second request")
    cmd.add_argument("--repeats", type=int, choices=range(choose.REPEAT_ROUNDS + 1), default=choose.REPEAT_ROUNDS,
                     help="further rounds of runs for a close decision between floor and candidate (default %(default)s)")
    cmd.add_argument("--finish", action="store_true",
                     help="select the best solver that has passed so far and wait for no further reply")
    cmd.add_argument("--hosted", type=Path, metavar="CONFIG",
                     help="opt in to paid calls via round.model_call using this TOML configuration")
    cmd = modes.add_parser("record")
    cmd.add_argument("slug")
    cmd.add_argument("request_id")
    cmd.add_argument("source", type=Path)
    cmd.add_argument("--model", required=True)
    modes.add_parser("checker-request").add_argument("slug")
    cmd = modes.add_parser("checker-record")
    cmd.add_argument("slug")
    cmd.add_argument("request_id")
    cmd.add_argument("source", type=Path)
    cmd.add_argument("--author", required=True)
    cmd = modes.add_parser("build")
    cmd.add_argument("output", type=Path)
    cmd.add_argument("--allow-missing", action="append", default=[], metavar="SLUG",
                     help="leave this unselected task out of the archive; repeat for each one")
    modes.add_parser("verify")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.action == "verify":
        print(json.dumps(verify(root), indent=2))
        return 0
    require((root / "inputs").is_dir(), "Use round.py intake or create inputs first")
    # Serialize the whole offline transaction, including hosted budget reservations.
    with os.fdopen(os.open(root / ".auto.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        folder = root / "automation"
        if folder.exists() or folder.is_symlink():
            plain_tree(folder)
        if args.action == "build":
            print(json.dumps(build(root, args.output.absolute(), args.allow_missing), indent=2))
            return 0
        if args.action in ("checker-request", "checker-record"):
            print(json.dumps(checker_record(root, args.slug, getattr(args, "request_id", None),
                                            getattr(args, "source", None), getattr(args, "author", None)), indent=2))
            return 0
        settings = settings_for(root, getattr(args, "package", None), getattr(args, "attempts", None))
        if args.action == "record":
            print(json.dumps(record(root, settings, args.slug, args.request_id, args.source, args.model)))
            return 0
        provider = providers.hosted(root, args.hosted) if getattr(args, "hosted", None) else None
        report = batch(root, settings, plan_only=args.action == "plan", provider=provider,
                       floor_only=getattr(args, "floor_only", False),
                       repeats=getattr(args, "repeats", choose.REPEAT_ROUNDS),
                       finish=getattr(args, "finish", False))
        print(json.dumps(report, indent=2, sort_keys=True))
        statuses = {r["status"] for r in report.values()}
        if "failed" in statuses:
            return 1
        return 2 if statuses.intersection({"awaiting_reply", "awaiting_instances", "awaiting_checker"}) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ERRORS as exc:
        sys.exit(str(exc))
