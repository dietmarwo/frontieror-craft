"""Recommend an exact candidate archive from private, problem-level evidence."""

import argparse
from datetime import datetime
from functools import cache
import io
import json
from pathlib import Path
import re
import stat
import zipfile

import first_upload
import flow
from round import EST, digest, require, save
from testing_probe import MARKER

PROBE_CUTOFF = datetime(2026, 12, 28, tzinfo=EST)
PROBE_MARKER = re.compile(rb"\b" + MARKER.encode("ascii") + rb"\b")


def archive_inventory(path, *, reject_probes=False):
    with path.open("rb") as stream:
        data = stream.read(flow.MAX_ARCHIVE_BYTES + 1)
    require(len(data) <= flow.MAX_ARCHIVE_BYTES, "Archive exceeds Main-track size limit")
    with zipfile.ZipFile(io.BytesIO(data)) as packed:
        entries = packed.infolist()
        require(0 < len(entries) <= flow.MAX_ENTRIES
                and sum(entry.file_size for entry in entries) <= flow.MAX_SOURCE_BYTES,
                "Unexpected archive size or entry count")
        solvers = {}
        for entry in entries:
            slug, _, name = entry.filename.partition("/")
            mode = stat.S_IFMT(entry.external_attr >> 16)
            require(slug.isidentifier() and name == "solve.py" and slug not in solvers
                    and entry.filename == entry.orig_filename
                    and entry.file_size > 0 and mode in (0, stat.S_IFREG),
                    f"Unexpected or duplicate archive entry {entry.filename!r}")
            source = packed.read(entry)
            require(not reject_probes or PROBE_MARKER.search(source) is None,
                    f"{slug}: testing probe marker requires a plan with stage set to testing")
            solvers[slug] = digest(source)
    return digest(data), solvers


def _input_hash(inputs_root, slug):
    folder = inputs_root / slug
    require(folder.is_dir() and not folder.is_symlink(), f"{slug}: missing input directory")
    files = {}
    for path in sorted(folder.rglob("*")):
        if "__pycache__" in path.relative_to(folder).parts or path.suffix == ".pyc":
            continue
        require(not path.is_symlink() and (path.is_file() or path.is_dir()), f"{slug}: invalid input file {path}")
        if path.is_file():
            files[path.relative_to(folder).as_posix()] = flow.sha(path)
    require(any(name.endswith(".json") and name != "task.json" for name in files),
            f"{slug}: missing public input JSON")
    return flow.digest(files)


def _identities(archive_record, inputs_root):
    archive_hash, solvers = archive_record
    return {"archive_sha256": archive_hash, "problems": {
        slug: {"solver_sha256": solver, "inputs_sha256": _input_hash(inputs_root, slug)}
        for slug, solver in sorted(solvers.items())
    }}


def identities(archive, inputs_root):
    """Return the exact archive payload and public input identities for a review plan."""
    return _identities(archive_inventory(archive), inputs_root)


def _path(base, value):
    require(isinstance(value, str) and value.strip(), "Expected a nonempty evidence path")
    return (base / value).resolve(strict=True)


def _audit(path, slug, binding, environment, inputs_root):
    data = path.read_bytes()
    panel = json.loads(data)
    require(isinstance(panel, dict) and all(panel.get(k) == v for k, v in binding.items()),
            f"{slug}: first-upload manifest is missing current solver or input identity")
    require(all(panel.get(k) == v for k, v in environment.items()),
            f"{slug}: first-upload manifest image or package pins differ from the review plan")
    task_path = inputs_root / slug / "task.json"
    task = flow.read(task_path) if task_path.is_file() else None
    if task is not None:
        require(isinstance(task, dict) and task.get("objective") == panel.get("sense"),
                f"{slug}: first-upload objective differs from the task")
    logs = {}
    # Judge the stress logs against the wrapper this task builds: Stage 1 floor-only
    # wrappers publish exactly one floor, and a timing profile changes the 10 s budget.
    result = first_upload.assess(panel, path.parent, log_hashes=logs,
                                 floor_only=task is not None and flow.stage1_floor_only(task),
                                 timing_profile=None if task is None else task.get("timing_profile"))
    require(result["ok"], f"{slug}: first-upload audit failed: " + ", ".join(result["issues"]))
    if task is not None and task.get("instances") and "seconds" in task:
        limits = {task.get("limits", {}).get(name, task["seconds"]) for name in task["instances"]}
        require(all(row["limit_s"] in limits for row in panel["cases"]),
                f"{slug}: stress run used a limit outside the official task profile")
    inputs = {}
    for row in panel["cases"]:
        name = row["case"]
        input_path = first_upload.evidence_path(path.parent, row.get("input"), name)
        inputs[name] = flow.sha(input_path)
        require(row.get("input_sha256") == inputs[name], f"{slug}/{name}: stress input hash changed or missing")
    return {"manifest_sha256": digest(data), "stress_inputs": inputs, "logs": logs, "audit": result}


def _previous(record, slug, known_archives, base, binding):
    require(isinstance(record, dict) and set(record) == {"archive", "archive_sha256", "submission_id"},
            f"{slug}: expected previous archive, archive digest and portal submission ID")
    reference = record["submission_id"]
    require(isinstance(reference, str) and reference.strip(), f"{slug}: missing prior submission ID")
    previous_hash, solvers = known_archives(_path(base, record["archive"]))
    require(previous_hash == record["archive_sha256"] and slug in solvers,
            f"{slug}: prior upload does not contain this problem or its archive changed")
    # The rows of an upload say nothing about a solver which replaces the uploaded one.
    require(solvers[slug] == binding["solver_sha256"],
            f"{slug}: solver differs from the one in upload {reference}, supply first-upload evidence for it")
    return {"archive_sha256": previous_hash, "submission_id": reference, "solver_sha256": solvers[slug],
            "solver_unchanged": True}


def _cold_audit(record, base, slug, current, inputs_root):
    import discovery_audit

    require(isinstance(record, dict) and record.keys() == {"work", "plan", "report"},
            f"{slug}: cold audit needs work, plan and report paths")
    work, plan, report = (_path(base, record[key]) for key in ("work", "plan", "report"))
    hashes = {"plan_sha256": flow.sha(plan), "report_sha256": flow.sha(report)}
    try:
        audit = discovery_audit.verify(work, plan, report)
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError(f"{slug}: cold audit cannot be verified: {error}") from error
    require(isinstance(audit, dict), f"{slug}: cold audit failed")
    counts = [f"{len(audit[key])} {key}" for key in ("failures", "not_started", "campaign_failures") if audit.get(key)]
    require(audit.get("ok") is True, f"{slug}: cold audit failed ({', '.join(counts) or 'no reason recorded'})")
    require(audit.get("slug") == slug and audit.get("selected_sha256") == current["solver_sha256"],
            f"{slug}: cold audit problem or solver differs from the archive")
    limits = audit.get("limits")
    require(isinstance(limits, list) and limits and all(map(discovery_audit.positive_limit, limits)),
            f"{slug}: cold audit has invalid limits")
    task_path = inputs_root / slug / "task.json"
    if task_path.is_file():
        task = flow.read(task_path)
        require(isinstance(task, dict) and task.get("objective") in ("minimize", "maximize")
                and task["objective"] == audit.get("sense"),
                f"{slug}: cold audit objective differs from the task")
        require("instances" in task and "seconds" in task, f"{slug}: the cold audit needs instances and seconds in task.json")
        official = {task.get("limits", {}).get(name, task["seconds"]) for name in task["instances"]}
        require(official <= set(limits), f"{slug}: cold audit is missing required official limits")
    require(hashes == {"plan_sha256": flow.sha(plan), "report_sha256": flow.sha(report)},
            f"{slug}: cold audit evidence changed during verification")
    return hashes


def _pins(packages):
    return {(re.sub(r"[-_.]+", "-", name.lower()), version)
            for name, _, version in (pin.partition("==") for pin in packages)}


def _floor_bundle(block, base, environment):
    """Verify the build that produced the floors named in a plan."""
    import auto  # Only this route needs the build chain. auto must never import this module.

    require(isinstance(block, dict) and set(block) == {"bundle", "reason"}
            and isinstance(block["reason"], str) and block["reason"].strip(),
            "Expected floors with a bundle path and a nonempty reason")
    bundle = _path(base, block["bundle"])
    try:
        archive_hash = auto.verify(bundle)["archive_sha256"]
    except auto.ERRORS as exc:
        raise ValueError(f"floors bundle failed verification, build it again with this checkout: {exc}") from exc
    deployment = bundle / "frozen/automation/deployment.json"
    if deployment.is_file():
        config = flow.read(deployment)["config"]
        require(environment["image"] == config["image"]
                and _pins(environment["packages"]) == _pins(config["packages"]),
                f"Plan image or packages differ from the floors bundle, which was prepared for {config['image']} "
                f"with {', '.join(config['packages'])}")
    lock = flow.read(bundle / "frozen/round-lock.json")
    return {"path": bundle, "reason": block["reason"], "archive_sha256": archive_hash,
            "problems": lock["problems"], "missing": sorted(lock.get("missing", {})),
            "preflight": flow.read(bundle / "replay/preflight.json")["problems"]}


def _floor(floors, slug, current):
    """Accept a checked floor which the bundle selected and replayed on every public instance."""
    frozen = floors["path"] / "frozen"
    require(flow.read(frozen / "automation" / slug / "selected.json")["winner"] == "floor",
            f"{slug}: the bundle selected a candidate, supply first-upload evidence or a previous upload of the same solver")
    require(current["solver_sha256"] == floors["problems"][slug]["algorithm_sha256"],
            f"{slug}: archived solver differs from the floors bundle")
    require(_input_hash(frozen / "inputs", slug) == current["inputs_sha256"],
            f"{slug}: inputs_root differs from the inputs which the floors bundle ran on")
    task = flow.read(frozen / "inputs" / slug / "task.json")
    names = task.get("public_instances", task["instances"])
    require(names, f"{slug}: the floors bundle has no public instance to show a checked floor")
    for name in names:
        limit = task.get("limits", {}).get(name, task["seconds"])
        rows = [row for row in floors["preflight"][slug] if row["instance"] == name and row["limit"] == limit]
        require(rows and all("error" not in row and row.get("independent_checker") is True for row in rows),
                f"{slug}/{name}: the floors bundle lacks a passing independently checked run at {limit} s")
    # A slow floor or one with a failed repeat. The receipt shows it to the owner.
    warning = flow.read(frozen / "automation" / slug / "selected.json").get("warning")
    return {"reason": floors["reason"], "bundle_archive_sha256": floors["archive_sha256"],
            "public_cases": len(names), **({"warning": warning} if warning else {})}


def review(archive, plan, *, now=None, new_receipt=False):
    """Run the gate and return evidence bound to the exact reviewed artifacts."""
    data = plan.read_bytes()
    selected = json.loads(data)
    require(isinstance(selected, dict) and type(selected.get("version")) is int and selected["version"] == 1,
            "Expected version 1 recommendation plan")
    image, packages = selected.get("image"), selected.get("packages")
    require(image in ("python-3.12", "python-3.14") and isinstance(packages, list)
            and all(isinstance(pin, str) and re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+", pin)
                    for pin in packages)
            and len({re.sub(r"[-_.]+", "-", pin.partition("==")[0].lower()) for pin in packages}) == len(packages),
            "Expected a supported image and distinct exact package pins")
    environment = {"image": image, "packages": packages}
    base = plan.parent
    inputs_root = _path(base, selected.get("inputs_root"))
    instant = datetime.now(EST) if now is None else now
    require(instant.utcoffset() is not None, "Recommendation clock must have a time zone")
    reject_probes = instant >= PROBE_CUTOFF and selected.get("stage") != "testing"
    # The Testing board closed before the cutoff. A Testing plan may still verify an old receipt,
    # but must not create a new one for a probe-carrying archive.
    require(not (new_receipt and instant >= PROBE_CUTOFF and selected.get("stage") == "testing"),
            "Testing closed on 27 December. A testing plan can only verify an existing receipt")
    candidate = archive.resolve()

    @cache
    def known_archives(path):
        return archive_inventory(path, reject_probes=reject_probes and path == candidate)

    binding = _identities(known_archives(candidate), inputs_root)
    archive_hash = binding["archive_sha256"]
    require(selected.get("archive_sha256") == archive_hash, "Plan archive hash changed or missing")
    problems = selected.get("problems")
    require(isinstance(problems, dict) and set(problems) == set(binding["problems"]),
            "Recommendation plan must cover every archived problem exactly")
    evidence, floors = {}, None
    for slug, current in binding["problems"].items():
        record = problems[slug]
        require(isinstance(record, dict) and all(record.get(k) == v for k, v in current.items()),
                f"{slug}: plan solver or input hash changed or missing")
        primary = record.keys() - {"cold_audit"}
        if primary == set(current) | {"first_upload"}:
            path = _path(base, record["first_upload"])
            evidence[slug] = {"first_upload": _audit(path, slug, current, environment, inputs_root)}
        elif primary == set(current) | {"previous_upload"}:
            evidence[slug] = {"previous_upload": _previous(record["previous_upload"], slug, known_archives,
                                                            base, current)}
        elif primary == set(current) | {"floor"}:
            require(record["floor"] is True and "floors" in selected,
                    f'{slug}: a floor needs "floor": true here and a floors block in the plan')
            if floors is None:
                floors = _floor_bundle(selected["floors"], base, environment)
                require(floors["archive_sha256"] == archive_hash,
                        "The floors bundle built a different archive, review its replay/candidate.zip")
            evidence[slug] = {"floor": _floor(floors, slug, current)}
        else:
            raise ValueError(f"{slug}: supply first-upload evidence or a verified previous upload "
                             "of the same solver, or mark a checked floor; exactly one of them")
        if "cold_audit" in record:
            evidence[slug]["cold_audit"] = _cold_audit(record["cold_audit"], base, slug, current, inputs_root)
    require("floors" not in selected or floors is not None, "No problem uses the floors block, remove it")
    artifacts = selected.get("artifacts", {})
    require(isinstance(artifacts, dict), "Expected a map of supporting artifact names to files")
    return {
        "version": 1, "status": "recommended" if floors is None else "recommended-floors",
        **binding, "plan_sha256": digest(data),
        **environment, "evidence": evidence,
        "artifacts": {name: flow.sha(_path(base, path)) for name, path in artifacts.items()},
        **({"missing": floors["missing"]} if floors and floors["missing"] else {}),
    }


def verify(archive, plan, receipt, *, now=None):
    checked = review(archive, plan, now=now)
    require(flow.read(receipt) == checked, "Recommendation receipt is stale or modified")
    return checked


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("plan", type=Path, nargs="?")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--inputs-root", type=Path, help="print the identities required in a review plan")
    modes.add_argument("--output", type=Path, help="write a passing recommendation receipt")
    modes.add_argument("--verify", type=Path, help="rerun the gate and verify a saved receipt")
    args = parser.parse_args(argv)
    if (args.plan is None) != (args.inputs_root is not None):
        parser.error("Use --inputs-root alone, or supply a plan with --output or --verify")
    try:
        if args.inputs_root is not None:
            result = identities(args.archive, args.inputs_root)
        elif args.verify is not None:
            result = verify(args.archive, args.plan, args.verify)
        else:
            require(not args.output.exists() and not args.output.is_symlink(), "Use a fresh receipt path")
            result = review(args.archive, args.plan, new_receipt=True)
            save(args.output, result)
    except (ValueError, OSError, OverflowError, RuntimeError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
