"""Offline configuration and handoff for the automatic workflow. No network operations."""
import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import tempfile

import auto
import automation
import checker_intake
import deployment
import flow
import guide_policy
import round as workflow
from round import require, save


def prepare(root, config, stage, number, slugs, attempts=2):
    deployment.validate_automatic(config, stage)
    require(type(number) is int and number >= 1 and (stage != "qualification" or number <= 4),
            "Invalid round number")
    require(type(attempts) is int and 1 <= attempts <= 5, "Invalid attempt cap")
    automation.plain_tree(root / "inputs")
    tasks = deployment.roster(root, stage, slugs)
    intake = {}
    for slug in tasks:
        task, _, _ = automation.read_problem(root, slug)
        base = root / "inputs" / slug
        if task.get("checker"):
            intake[slug] = checker_intake.inspect_source(base / task["checker"])
    record = {"stage": stage, "round": number, "config": config, "tasks": tasks}
    directory = root / "automation"
    require(not directory.exists() and not directory.is_symlink(), "Prepare a fresh workspace")
    with tempfile.TemporaryDirectory(dir=root) as temp:
        stage_dir = Path(temp) / "automation"
        save(stage_dir / "deployment.json", record)
        save(stage_dir / "settings.json", {"packages": config["packages"], "attempts": attempts,
                                          "deployment_sha256": flow.digest(record)})
        stage_dir.rename(directory)
    return {"deployment_sha256": flow.digest(record), "tasks": len(slugs), "checker_intake": intake}


def progress(root, skip=()):
    """Summarize existing records without triggering generation or selection."""
    settings = auto.settings_for(root, readonly=True)
    record = flow.read(root / "automation/deployment.json")
    states = {}
    for slug in record["tasks"]:
        if slug in skip:
            continue
        folder = root / "automation" / slug
        state = {"floor": False, "pending": [], "errors": []}
        observations = []
        for file in sorted(folder.glob("*-*/request.json")):
            trial = file.parent
            if not (trial / "reply.json").exists():
                state["pending"].append(flow.read(file)["request_id"])
            elif (trial / "result.json").exists():
                result = trial / "result.json"
                rows = flow.read(result)["tests"]
                if (trial / "checked.json").exists():
                    require(flow.read(trial / "checked.json")["result_sha256"] == flow.sha(result),
                            f"{slug}: changed trial evidence")
                    observations.extend(rows)
                errors = [row["error"] for row in rows if "error" in row]
                state["errors"].extend(errors)
                if trial.name.startswith("floor-") and rows and not errors:
                    state["floor"] = True
        base = root / "inputs" / slug
        task = flow.read(base / "task.json")
        if task.get("checker"):
            state["checker_intake"] = checker_intake.inspect_source(base / task["checker"])
            state["checker_runtime"] = checker_intake.assessment(
                observations, record["stage"], floor_only=flow.stage1_floor_only(task))
        if (folder / "selected.json").exists():
            state["selected"] = automation.process(root, slug, settings, readonly=True)["selected"]
            warning = flow.read(folder / "selected.json").get("warning")
            state["errors"].extend([warning] if warning else [])
        states[slug] = state
    return {"round": record["round"], "stage": record["stage"], "tasks": states,
            "deployment_sha256": settings["deployment_sha256"]}


def handoff(bundle):
    receipt = auto.verify(bundle)
    frozen = bundle / "frozen"
    record = flow.read(frozen / "automation/deployment.json")
    config = record["config"]
    lock = flow.read(frozen / "round-lock.json")
    checks = flow.read(bundle / "replay/preflight.json")["problems"]
    missing = lock.get("missing", {})
    require(set(checks) == set(lock["problems"]) and set(record["tasks"]) == set(checks) | set(missing),
            "Incomplete handoff")
    tasks = {}
    for slug, item in lock["problems"].items():
        task = flow.read(frozen / "inputs" / slug / "task.json")
        official = [row for row in checks[slug] if workflow.official_run(task, row)]
        require({row["instance"] for row in official} == set(task["instances"])
                and all(row.get("independent_checker") and "error" not in row for row in official),
                f"{slug}: unchecked result")
        request = flow.read(frozen / item["request"])
        guide_policy.verify_request(request)
        require(request["deployment_sha256"] == flow.digest(record), f"{slug}: unbound request")
        tasks[slug] = {"model": item["model"], "algorithm_sha256": item["algorithm_sha256"],
                       "request_id": request["request_id"], "limits": record["tasks"][slug]["limits"]}
    status = progress(frozen, skip=missing)["tasks"]  # A broken left-out task must not block the rest.
    risks = {slug: {"retained_floor": row["selected"].startswith("floor-"),
                    "errors": row["errors"],
                    "local_checker": flow.read(frozen / "inputs" / slug / "task.json").get("checker_mode")}
             for slug, row in status.items()}
    for slug, risk in risks.items():
        late = [row["instance"] for row in checks[slug] if "error" in row]
        if late:
            risk["failed_extra_trials"] = late
        warnings = sorted({row["checker_warning"] for row in checks[slug] if row.get("checker_warning")})
        if warnings:
            risk["checker_warning"] = warnings
        if flow.stage1_floor_only(flow.read(frozen / "inputs" / slug / "task.json")):
            risk["stage1_floor_only"] = True
            risk["objective_evidence"] = sorted({row["objective_evidence"] for row in checks[slug]
                                                if "objective_evidence" in row})
    if missing:
        receipt["missing"] = missing  # slug -> reason, in place of the sorted list
    return {**receipt, "risks": risks, "stage": record["stage"], "round": record["round"],
            "deployment_sha256": flow.digest(record), guide_policy.FIELD: config[guide_policy.FIELD],
            "image": config["image"],
            "base_revision": config["base_revision"], "extra_packages": config["extras"],
            "image_packages": config["image_packages"], "expected_packages": config["packages"],
            "archive": "replay/candidate.zip", "tasks": tasks, "action": "owner review only"}


def compare_packages(expected, installed):
    """Compare bound direct pins to a complete, possibly larger installed inventory."""
    require(isinstance(installed, list) and all(
        isinstance(p, str) and re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+", p)
        for p in installed), "Expected a resolved package list")
    observed = {}
    for pin in sorted(installed):
        name, _, _ = pin.partition("==")
        observed.setdefault(deployment.canonical(name), []).append(pin)
    ambiguous = [{"package": name, "pins": pins}
                 for name, pins in sorted(observed.items()) if len(pins) != 1]
    missing, drift = [], []
    for pin in expected:
        name, _, version = pin.partition("==")
        name = deployment.canonical(name)
        pins = observed.get(name, [])
        if not pins:
            missing.append(pin)
        elif len(pins) == 1:
            found = pins[0].partition("==")[2]
            if found != version:
                drift.append({"package": name, "expected": version, "installed": found})
    return {"matched": not (missing or drift or ambiguous), "missing": missing,
            "version_drift": drift, "ambiguous": ambiguous}


def after(bundle, result, installed, destination):
    """Record an existing submission outside the frozen bundle. Never submit."""
    info = handoff(bundle)
    require(not destination.resolve().is_relative_to(bundle.resolve()), "Keep the bundle immutable")
    require(isinstance(result["id"], str) and re.fullmatch(r"[A-Za-z0-9_-]{16,128}", result["id"]),
            "Supply a full submission identifier, not a display prefix")
    require(datetime.fromisoformat(result["at"]).utcoffset() == timedelta(0), "Supply submission time in UTC")
    require(result["archive_sha256"] == info["archive_sha256"], "Result belongs to a different archive")
    rows = result.get("result", result)["problems"]
    slugs = [p["slug"] for p in rows]
    require(len(slugs) == len(set(slugs))
            and set(info["tasks"]) <= set(slugs) <= set(info["tasks"]) | set(info.get("missing", {})),
            "Record all problem rows exactly once")
    packages = compare_packages(info["expected_packages"], installed)
    record = {**info, "submission_id": result["id"], "captured_utc": workflow.timestamp(),
              "submitted_utc": result["at"], "installed": sorted(installed), "problems": rows,
              "package_comparison": packages}
    payload = json.dumps(record, sort_keys=True, indent=2, allow_nan=False) + "\n"
    with os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(payload)
    return {"record_sha256": flow.sha(destination), "package_comparison": packages,
            **({"missing": sorted(info["missing"])} if "missing" in info else {})}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(required=True, dest="action")
    p = commands.add_parser("profile")
    p.add_argument("report", type=Path)
    p.add_argument("--image", required=True)
    p.add_argument("--image-pin", action="append", default=[])
    p.add_argument("--revision", required=True)
    p = commands.add_parser("prepare")
    p.add_argument("root", type=Path)
    p.add_argument("config", type=Path)
    p.add_argument("slugs", type=Path, help="one expected slug per line")
    p.add_argument("--stage", choices=["testing", "qualification", "final"], required=True)
    p.add_argument("--round", type=int, required=True)
    p.add_argument("--attempts", type=int, default=2)
    commands.add_parser("status").add_argument("root", type=Path)
    commands.add_parser("handoff").add_argument("bundle", type=Path)
    p = commands.add_parser("receipt")
    for name in ("bundle", "result", "installed", "destination"):
        p.add_argument(name, type=Path)
    args = cli.parse_args()
    if args.action == "profile":
        data = deployment.profile(flow.read(args.report), args.image, args.image_pin, args.revision)
    elif args.action == "prepare":
        data = prepare(args.root, flow.read(args.config), args.stage, args.round,
                       args.slugs.read_text().splitlines(), args.attempts)
    elif args.action == "status":
        data = progress(args.root)
    elif args.action == "handoff":
        data = handoff(args.bundle)
    else:
        data = after(args.bundle, flow.read(args.result), args.installed.read_text().splitlines(),
                     args.destination)
    print(json.dumps(data, indent=2, sort_keys=True))
    return int(args.action == "receipt" and not data["package_comparison"]["matched"])


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except auto.ERRORS as exc:
        raise SystemExit(str(exc))
