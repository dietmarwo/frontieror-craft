"""Serial, affinity-pinned discovery evidence and its offline verification."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import time
from uuid import uuid4

import cpu_calibration
import race_workers


ROLE = "quiet_acceptance"
VERSION = 1
LOCK_PATH = Path("/tmp/frontieror-quiet-acceptance.lock")


def _require(condition, message):
    if not condition:
        raise ValueError(f"quiet acceptance: {message}")


def policy(value):
    """Validate the explicit evidence policy without accessing the benchmark host."""
    _require(isinstance(value, dict) and set(value) == {"calibration_id", "cpu_lanes"},
             "policy needs calibration_id and cpu_lanes")
    profile_id, lanes = value["calibration_id"], value["cpu_lanes"]
    _require(isinstance(profile_id, str) and re.fullmatch(r"[0-9a-f]{64}", profile_id),
             "invalid calibration ID")
    _require(isinstance(lanes, dict) and lanes and lanes.keys() <= {"1", "2"}, "invalid CPU lanes")
    for width, cpus in lanes.items():
        _require(isinstance(cpus, list) and len(cpus) == int(width)
                 and all(type(cpu) is int and cpu >= 0 for cpu in cpus)
                 and cpus == sorted(set(cpus)), f"invalid {width}-CPU lane")
    return value


def _stamp():
    return {"monotonic_ns": time.monotonic_ns(), "unix_ns": time.time_ns()}


class _Journal:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.id = uuid4().hex
        self.path = directory / f"{self.id}.jsonl"

    def write(self, event, **fields):
        with self.path.open("x" if event == "planned" else "a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": event, **_stamp(), **fields}, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())


@contextmanager
def _exclusive():
    # O_NONBLOCK keeps a FIFO planted at the lock path from blocking the open.
    fd = os.open(LOCK_PATH, os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    try:
        _require(stat.S_ISREG(os.fstat(fd).st_mode), "invalid host lock file")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("quiet acceptance: another acceptance job holds the host lock") from error
        yield fd
    finally:
        # The worker inherits the descriptor so a killed replay parent does not release its lock early.
        os.close(fd)


def configure_campaign(config, work, cpu_spec):
    """Calibrate an isolated allocation for the standard discovery replay adapter."""
    command = config.get("evaluate_command")
    _require(isinstance(command, list) and all(isinstance(arg, str) for arg in command)
             and any(Path(arg).name == "discovery_replay.py" for arg in command),
             "automatic calibration requires discovery_replay.py")
    _require(ROLE not in config and not any(
        arg.split("=", 1)[0] in ("--calibration", "--journal") for arg in command
    ), "choose either an existing calibration or automatic calibration")
    cpus = None if cpu_spec == "auto" else cpu_calibration._parse_cpu_list(cpu_spec)
    work = Path(work).resolve()
    _require(not work.exists(), "a new campaign directory is required")
    timing = work.with_name(work.name + ".timing")
    timing.mkdir(mode=0o700, parents=True, exist_ok=False)
    path = timing / "profile.json"
    try:
        with _exclusive():
            profile = cpu_calibration.calibrate(cpus, workers=1)
            cpu_calibration._save_profile(path, profile)
            _require(profile["status"] == "pass", f"no passing calibration, see {path}")
    except BaseException:
        # Keep a saved failing profile for inspection. An empty directory would only block a retry.
        try:
            timing.rmdir()
        except OSError:
            pass
        raise
    lane = profile["lanes"][0]
    selected = {"calibration_id": cpu_calibration.calibration_id(profile),
                "cpu_lanes": {"1": lane[:1], "2": lane}}
    return config | {ROLE: selected, "evaluate_command": [
        *command, "--calibration", str(path), "--journal", str(timing / "journals"),
    ]}


def _identity(request, hashes):
    return {"problem": request["problem"]["slug"], "phase": request["phase"],
            "round": request["round"], **hashes}


def _job_id(row, arm):
    return {key: row[key] for key in ("case", "family", "seed", "limit", "input_sha256")} | {"arm": arm}


def _check_probe(profile, probe, cpus):
    decision = cpu_calibration.evaluate_probe(profile, probe)
    _require(decision.get("status") == "pass", f"calibration check failed ({decision.get('reason')})")
    _require(any(set(cpus) <= set(lane) for lane in decision["lanes"]),
             "configured CPUs are not in the same calibrated lane")


def run_panel(request, batches, hashes, profile, journal_dir, normalize, check_staged):
    """Capture one paired panel under a single exclusive host lock."""
    selected = policy(request.get(ROLE))
    cpus = selected["cpu_lanes"].get(str(request.get("cpus", 1)))
    _require(cpus, "no selected lane for the requested CPU count")
    identity = _identity(request, hashes)
    journal = _Journal(Path(journal_dir))
    summary = dict(version=VERSION, role=ROLE, status="complete", journal_id=journal.id,
                   max_active_jobs=1, identity=identity, cpus=cpus, profile=profile,
                   trials=[])
    journal.write("planned", journal_id=journal.id, role=ROLE, cpus=cpus,
                  identity=identity, profile_id=selected["calibration_id"],
                  jobs=[_job_id(row, job["arm"]) for row, _, jobs in batches for job in jobs])
    try:
        _require(cpu_calibration.calibration_id(profile) == selected["calibration_id"],
                 "calibration profile does not match the configured ID")
        with _exclusive() as lock:
            summary["locked"] = _stamp()
            journal.write("lock_acquired")
            before_start = _stamp()
            before = cpu_calibration.capture_probe(profile)
            summary["before"] = {"evidence": before, "started": before_start, "finished": _stamp()}
            journal.write("drift_before", **summary["before"])
            _check_probe(profile, before, cpus)
            for row, _, jobs in batches:
                for job in jobs:
                    arm = job["arm"]
                    trial = {"job": _job_id(row, arm), "started": _stamp()}
                    journal.write("trial_started", **trial)

                    def on_launch(command):
                        journal.write("worker_launch", job=trial["job"], command=command, cpus=cpus)

                    result = race_workers.run_quiet_job(job, cpus, request.get("job_mib", 1024), lock, on_launch)
                    _require(not race_workers.not_started(result),
                             f"the machine could not start a trial: {result.get('error')}")
                    row[arm] = normalize(result, row["limit"])
                    trial.update(result=result, finished=_stamp(),
                                 status="passed" if row[arm]["valid"] else "failed")
                    journal.write("trial_finished", **trial)
                    summary["trials"].append(trial)
            after_start = _stamp()
            after = cpu_calibration.capture_probe(profile)
            summary["after"] = {"evidence": after, "started": after_start, "finished": _stamp()}
            journal.write("drift_after", **summary["after"])
            _check_probe(profile, after, cpus)
            check_staged()
            rows = [row for row, _, _ in batches]
            evidence = dict(rows=rows, **hashes, quiet_acceptance=summary)
            enforce(selected, request, evidence, normalize)
            journal.write("complete", status="complete", trials=len(summary["trials"]))
            return evidence
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, KeyboardInterrupt) as error:
        journal.write("aborted", status="incomplete", error=str(error))
        raise


def _tick(stamp):
    _require(isinstance(stamp, dict) and all(type(stamp.get(key)) is int and stamp[key] > 0
                 for key in ("monotonic_ns", "unix_ns")), "missing time provenance")
    return stamp["monotonic_ns"]


def enforce(selected, request, evidence, normalize):
    """Recompute drift and verify the captured run sequence before using scores."""
    quiet = evidence.get(ROLE)
    _require(isinstance(quiet, dict) and type(quiet.get("version")) is int
             and quiet["version"] == VERSION and quiet.get("role") == ROLE
             and quiet.get("status") == "complete" and type(quiet.get("max_active_jobs")) is int
             and quiet["max_active_jobs"] == 1,
             "complete serial acceptance evidence is required")
    journal_id = quiet.get("journal_id")
    _require(isinstance(journal_id, str) and re.fullmatch(r"[0-9a-f]{32}", journal_id),
             "missing journal identity")
    hashes = {key: evidence[key] for key in ("base_sha256", "trial_sha256", "checker_sha256")}
    _require(quiet.get("identity") == _identity(request, hashes), "panel identity does not match")
    cpus = selected["cpu_lanes"].get(str(request["cpus"]))
    _require(cpus and quiet.get("cpus") == cpus, "assigned CPUs do not match the policy")
    profile = quiet["profile"]
    _require(cpu_calibration.calibration_id(profile) == selected["calibration_id"],
             "calibration profile does not match the configured ID")
    before, after = quiet["before"], quiet["after"]
    for probe in (before, after):
        _check_probe(profile, probe["evidence"], cpus)
    previous = _tick(before["finished"])
    _require(_tick(quiet["locked"]) <= _tick(before["started"]) <= previous,
             "pre-run probe preceded the lock")
    rows, trials = evidence["rows"], quiet["trials"]
    _require(isinstance(trials, list) and len(trials) == 2 * len(rows), "paired trial coverage is incomplete")
    for index, row in enumerate(rows):
        order = ("base", "trial") if index % 2 == 0 else ("trial", "base")
        for offset, arm in enumerate(order):
            trial = trials[2 * index + offset]
            _require(trial["job"] == _job_id(row, arm), "trial identity or arm order does not match")
            start, finish = _tick(trial["started"]), _tick(trial["finished"])
            _require(previous <= start <= finish, "trials overlapped or are out of order")
            previous = finish
            result = trial["result"]
            command = result.get("worker_command")
            _require(isinstance(command, list) and len(command) == 9 + len(cpus)
                     and all(isinstance(arg, str) and arg for arg in command)
                     and Path(command[2]).name == "race_workers.py"
                     and command[4] == request["problem"]["slug"] and command[6] == str(row["limit"])
                     and command[8:] == [*map(str, cpus), "--record-affinity"]
                     and type(result.get("worker_returncode")) is int and result["worker_returncode"] == 0,
                     "trial lacks a completed worker invocation")
            _require(result.get("cpus") == result.get("observed_affinity") == cpus,
                     "trial did not report the selected CPU affinity")
            verdict = normalize(result, row["limit"])
            invocations = result.get("invocations")
            _require(isinstance(invocations, list) and all(
                isinstance(call, dict) and call.get("role") in ("solver", "checker")
                and isinstance(call.get("command"), list) and call["command"]
                and all(isinstance(arg, str) and arg for arg in call["command"])
                for call in invocations
            ), "invalid solver or checker invocation provenance")
            _require(not verdict["valid"] or [call["role"] for call in invocations] == ["solver", "checker"],
                     "passing trial did not record solver and checker invocations")
            _require(row[arm] == verdict and trial["status"] == ("passed" if verdict["valid"] else "failed"),
                     "trial verdict disagrees with the captured result")
    _require(previous <= _tick(after["started"]) <= _tick(after["finished"]),
             "post-run probe preceded the last trial")
