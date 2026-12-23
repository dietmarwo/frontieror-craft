"""Cold replays of a frozen discovery selection, independent of quality decisions."""

import argparse
import json
import math
import os
from pathlib import Path
import tempfile

import discovery
from discovery import digest, encode, read, require
import discovery_replay as replay
import distribution_calibration as distribution
import flow
import race_workers
import sample
from supervisor import elapsed_targets


# The machine refused these trials. They say nothing about the solver, and the audit does not pass either.
NOT_STARTED = ("insufficient available memory", "assigned CPUs are unavailable", "trial setup failed")


def positive_limit(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def _snapshot(path):
    raw = path.read_bytes()
    return json.loads(raw, object_pairs_hook=discovery.strict_object), digest(raw)


def _prepare(work, plan):
    """Bind the schedule without reading a sealed case or computing a new selection."""
    work, plan = work.resolve(), plan.resolve()
    config = read(work / "config.json")
    slug = config["problem"]["slug"]
    require(flow.plain_name(slug) and not sample.reserved(slug), "invalid or reserved problem")
    session, result = discovery.verified_session(work)
    require(config == session.cfg, "campaign changed during verification")
    require((result.get("distribution_calibration") or {}).get("allow") is True,
            "audit requires a calibrated discovery record")
    source = work / result["selected"]
    bank = Path(config["distribution_calibration"]["bank"]).resolve()
    registry, bank_sha = _snapshot(bank)
    checker = replay._file(registry["checker"], "checker", bank.parent)
    require(replay._sha(checker) == config["checker_sha256"], "checker changed")
    manifest = session.distribution
    current = distribution.manifest(config["checker_sha256"], registry["distribution_calibration"],
                                    registry["panels"])
    require(all(encode(manifest[k]) == encode(v) for k, v in current.items()), "panel registry changed")
    sealed = {row["input_sha256"] for row in manifest["panels"]["holdout:0"]}
    blocked = {(bank.parent / row["path"]).resolve() for row in registry["panels"]["holdout:0"]}
    known = {row["input_sha256"] for rows in manifest["panels"].values() for row in rows}
    unopened = known - {sha for _, sha in session.input_content.values()}
    spec, plan_sha = _snapshot(plan)
    require(isinstance(spec, dict) and set(spec) == {"slug", "cases", "limits", "repeats"}
            and spec["slug"] == slug, "expected matching slug, cases, limits and repeats")
    cases, limits, repeats = spec["cases"], spec["limits"], spec["repeats"]
    require(type(repeats) is int and repeats >= 2, "need at least two cold runs per input and limit")
    require(isinstance(limits, list) and limits and all(map(positive_limit, limits))
            and len(limits) == len(set(limits)), "expected distinct positive limits")
    require(isinstance(cases, list) and len(cases) >= 2, "need two or more different inputs")
    paths, content = {}, set()
    fresh = False
    for case in cases:
        require(isinstance(case, dict) and set(case) == {"case", "path", "input_sha256"},
                "expected case, path and input_sha256")
        name, pin = case["case"], case["input_sha256"]
        require(isinstance(name, str) and name.strip() and name not in paths, "invalid or duplicate case")
        require(isinstance(pin, str) and pin not in sealed, "sealed input digest")
        require(pin not in unopened, "input of a panel that has not run")
        path = replay._file(case["path"], name, plan.parent)
        require(path not in blocked and path != checker, "sealed or checker path")
        raw = path.read_bytes()
        require(digest(raw) == pin, "audit input differs from pin")
        obj = json.loads(raw, object_pairs_hook=discovery.strict_object)
        require(isinstance(obj, dict), "expected an instance object")
        normalized = digest(encode(obj))
        require(normalized not in content, "duplicate JSON input")
        previous = session.input_content.get(normalized)
        require(not previous or previous[0] != "holdout:0", "sealed input content")
        fresh |= pin not in known and previous is None
        paths[name] = path
        content.add(normalized)
    require(fresh, "include an input outside the discovery panels")
    cpus = config.get("panel_cpus", {}).get("failure:1", config.get("cpus", 1))
    require(type(cpus) is int and cpus in (1, 2), "invalid CPU count")
    binding = dict(schema=1, slug=slug, sense=config.get("gate", {}).get("sense", "minimize"),
                   selected_sha256=result["selected_sha256"], checker_sha256=config["checker_sha256"],
                   campaign_sha256=session.files["manifest.json"], plan_sha256=plan_sha,
                   bank_sha256=bank_sha, cpus=cpus, limits=limits, repeats=repeats,
                   job_mib=config.get("job_mib", 1024))
    # Preserve the report format for campaigns without a known failure.
    prior = session.unsafe_runs.get(result["selected_sha256"])
    if prior:
        binding["campaign_failures"] = prior
    schedule = [dict(case=item["case"], input_sha256=item["input_sha256"], limit=t, repeat=i)
                for i in range(1, repeats + 1) for t in limits for item in cases]
    return binding, schedule, source, checker, paths


def _assess(binding, schedule, runs):
    require(isinstance(runs, list) and len(runs) == len(schedule), "incomplete cold runs")
    failures, not_started, warnings = [], [], []
    for expected, row in zip(schedule, runs):
        require(isinstance(row, dict) and set(row) == {"trial", "result"}
                and encode(row["trial"]) == encode(expected) and isinstance(row["result"], dict),
                "cold run does not match the schedule")
        result = row["result"]
        limit = expected["limit"]
        verdict = replay._verdict(result, limit)
        reason = result.get("error") or result.get("checker_warning") or race_workers.runtime_error(result, limit)
        if str(result.get("error", "")).startswith(NOT_STARTED):
            not_started.append(dict(**expected, reason=reason))
        elif reason or not verdict["valid"] or verdict["wall"] <= 0:
            reason = reason or "unsafe or unchecked result"
            failures.append(dict(**expected, reason=reason))
        elif verdict["wall"] >= elapsed_targets(limit)[0]:
            warnings.append(dict(**expected, margin_s=limit - verdict["wall"]))
    ok = not (failures or not_started or binding.get("campaign_failures"))
    return dict(**binding, ok=ok, planned=len(schedule),
                passed=len(schedule) - len(failures) - len(not_started), failures=failures, not_started=not_started,
                late_exit_warnings=warnings, runs=runs)


def audit(work, plan, report):
    """Run each cell cold, retaining failures even when a later attempt succeeds."""
    require(not report.exists() and not report.is_symlink(), "use a fresh report path")
    require(not report.resolve().is_relative_to(work.resolve()), "write outside the campaign")
    require(report.parent.is_dir() and os.access(report.parent, os.W_OK), "the report folder must exist and be writable")
    binding, schedule, source, checker, paths = _prepare(work, plan)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)

        def stage(path, name, pin):
            raw = path.read_bytes()
            require(digest(raw) == pin, "source changed before cold replay")
            target = root / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(raw)
            return str(target)

        program = stage(source, "selected.py", binding["selected_sha256"])
        validator = stage(checker, "checker.py", binding["checker_sha256"])
        inputs = {}
        for case in schedule:
            name = case["case"]
            if name not in inputs:
                # The solver sees the same file name as in the screen.
                shown = "instance.json" if paths[name].name in replay._RESERVED_NAMES else paths[name].name
                inputs[name] = stage(paths[name], f"case-{len(inputs)}/{shown}", case["input_sha256"])
        jobs = [dict(slug=binding["slug"], solver=program, checker=validator, instance=inputs[t["case"]],
                     limit=t["limit"], trial=t) for t in schedule]
        # One job at a time. Reuse the discovery runner's process and checker isolation and its thread setting.
        results = race_workers.run_jobs(jobs, threads=binding["cpus"], cpus_per_job=binding["cpus"],
                                        job_mib=binding["job_mib"], single_search_thread=binding["cpus"] == 1)
        runs = []
        for job, result in results:
            require(replay._sha(Path(program)) == binding["selected_sha256"]
                    and replay._sha(Path(validator)) == binding["checker_sha256"]
                    and replay._sha(Path(job["instance"])) == job["trial"]["input_sha256"],
                    "staged cold replay files changed")
            runs.append(dict(trial=job["trial"], result=result))
    decision = _assess(binding, schedule, runs)
    require(_prepare(work, plan)[:2] == (binding, schedule), "audit inputs changed during replay")
    with report.open("xb") as stream:
        stream.write(encode(decision))
    return decision


def verify(work, plan, report):
    """Check pins, exact coverage and decision against saved trusted worker results."""
    binding, schedule, *_ = _prepare(work, plan)
    saved = read(report)
    require(isinstance(saved, dict), "expected a cold audit report")
    decision = _assess(binding, schedule, saved.get("runs"))
    require(encode(saved) == encode(decision), "stale or changed cold audit report")
    return decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="completed discovery run or standalone screen")
    parser.add_argument("plan", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--verify", action="store_true", help="recompute from recorded evidence only")
    args = parser.parse_args()
    try:
        decision = (verify if args.verify else audit)(args.work, args.plan, args.report)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, OverflowError) as exc:
        parser.error(str(exc))
    print(encode({k: v for k, v in decision.items() if k != "runs"}).decode().rstrip())
    return int(not decision["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
