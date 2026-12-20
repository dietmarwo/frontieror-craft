"""Measure CPU contention and verify reusable Linux race allocations."""

import argparse
from hashlib import sha256
from itertools import combinations
import json
import multiprocessing
import os
from pathlib import Path
import platform
from statistics import median
import sys
import tempfile
from threading import BrokenBarrierError
import time


PROFILE_VERSION = 2
WORKLOAD = "integer-loop-v1"
DEFAULT_TOLERANCE = 0.20
DEFAULT_TRIALS = 3
DEFAULT_ITERATIONS = 100_000
DEFAULT_ALLOCATION_ATTEMPTS = 8
SEARCH_LIMIT = 100_000
TRIAL_TIMEOUT = 30.0


class AffinityUnavailable(RuntimeError):
    """CPU affinity is unavailable in this execution environment."""


class MeasurementError(RuntimeError):
    """A synchronized timing trial did not complete successfully."""


def available_cpus():
    """Return the logical CPUs available to the current Linux process."""
    if not (sys.platform.startswith("linux") and hasattr(os, "sched_getaffinity")
            and hasattr(os, "sched_setaffinity")):
        raise AffinityUnavailable("Linux CPU affinity is required")
    try:
        cpus = sorted(os.sched_getaffinity(0))
    except OSError as error:
        raise AffinityUnavailable(f"CPU affinity is inaccessible: {error}") from error
    if not cpus:
        raise AffinityUnavailable("CPU affinity contains no available CPUs")
    return cpus


def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def _cpu_quotas():
    root = Path("/sys/fs/cgroup")
    groups = _read("/proc/self/cgroup") or ""
    for group in groups.splitlines():
        _, controllers, location = group.split(":", 2)
        if controllers and "cpu" not in controllers.split(","):
            continue
        if controllers:
            mounts = (root / "cpu", root / "cpu,cpuacct", root / "cpuacct,cpu")
            names = ("cpu.cfs_quota_us", "cpu.cfs_period_us")
        else:
            mounts = (root,)
            names = ("cpu.max",)
        for mount in mounts:
            leaf = mount / location.lstrip("/")
            for directory in (leaf, *leaf.parents):
                if not directory.is_relative_to(mount):
                    break
                values = [_read(directory / name) for name in names]
                if all(value is not None for value in values):
                    yield values


def environment(cpus):
    """Describe affinity, CPU identity, and scheduling settings used by a profile."""
    allowed = available_cpus()
    if not set(cpus).issubset(allowed):
        raise ValueError("Requested CPUs are outside the current affinity")
    identities = {}
    cpuinfo = _read("/proc/cpuinfo") or ""
    identity_fields = {"vendor_id", "cpu family", "model", "model name", "stepping",
                       "microcode", "CPU implementer", "CPU architecture", "CPU variant",
                       "CPU part", "CPU revision"}
    for block in cpuinfo.split("\n\n"):
        fields = {key.strip(): value.strip() for line in block.splitlines() if ":" in line
                  for key, value in [line.split(":", 1)]}
        if fields.get("processor", "").isdigit():
            identities[int(fields["processor"])] = {key: fields[key] for key in fields.keys() & identity_fields}
    cpu_settings = {}
    for cpu in cpus:
        root = Path(f"/sys/devices/system/cpu/cpu{cpu}")
        cpu_settings[str(cpu)] = {
            "identity": identities.get(cpu, {}),
            "package": _read(root / "topology/physical_package_id"),
            "core": _read(root / "topology/core_id"),
            "thread_siblings": _read(root / "topology/thread_siblings_list"),
            "governor": _read(root / "cpufreq/scaling_governor"),
            "minimum_khz": _read(root / "cpufreq/scaling_min_freq"),
            "maximum_khz": _read(root / "cpufreq/scaling_max_freq"),
        }
    return {
        "machine": platform.machine(),
        "kernel": platform.release(),
        "python": [platform.python_implementation(), platform.python_version()],
        "allowed_cpus": allowed,
        "cpu_settings": cpu_settings,
        "cpu_quotas": list(_cpu_quotas()),
    }


def _integer_work(iterations):
    accumulator = 1
    for index in range(iterations):
        accumulator = (1664525 * accumulator + index + 1013904223) & 0xffffffff
    return accumulator


def _pinned_trial(cpu, iterations, barrier, output):
    try:
        try:
            os.sched_setaffinity(0, {cpu})
            if os.sched_getaffinity(0) != {cpu}:
                raise AffinityUnavailable(f"CPU {cpu} could not be pinned")
        except OSError as error:
            raise AffinityUnavailable(f"CPU {cpu} could not be pinned: {error}") from error
        _integer_work(iterations // 10)
        barrier.wait(timeout=TRIAL_TIMEOUT)
        started = time.perf_counter_ns()
        _integer_work(iterations)
        output.send(("ok", (time.perf_counter_ns() - started) / 1e9))
    except AffinityUnavailable as error:
        output.send(("unsupported", str(error)))
        barrier.abort()
    except BrokenBarrierError:
        output.send(("error", f"CPU {cpu} failed to synchronize"))
    finally:
        output.close()


def measure_trial(cpus, iterations):
    """Measure one fixed-work trial on all listed CPUs using pinned child processes."""
    cpus = list(cpus)
    if not _cpu_list(cpus) or not _positive_integer(iterations):
        raise ValueError("A trial needs distinct CPU IDs and positive iterations")
    if not set(cpus).issubset(available_cpus()):
        raise AffinityUnavailable("Trial CPUs are outside the current affinity")
    context = multiprocessing.get_context("fork")
    barrier = context.Barrier(len(cpus) + 1)
    processes = {}
    try:
        for cpu in cpus:
            reader, writer = context.Pipe(duplex=False)
            process = context.Process(target=_pinned_trial, args=(cpu, iterations, barrier, writer))
            try:
                process.start()
            except BaseException:
                reader.close()
                raise
            finally:
                writer.close()
            processes[cpu] = (process, reader)
        try:
            barrier.wait(timeout=TRIAL_TIMEOUT)
        except BrokenBarrierError:
            pass  # A child may have sent a more precise affinity failure.
        deadline = time.monotonic() + TRIAL_TIMEOUT
        outcomes = {}
        for cpu, (_, reader) in processes.items():
            if not reader.poll(max(0, deadline - time.monotonic())):
                raise MeasurementError(f"CPU {cpu} timing trial timed out")
            try:
                outcomes[cpu] = reader.recv()
            except EOFError as error:
                raise MeasurementError(f"CPU {cpu} timing trial exited without a sample") from error
        for status, detail in outcomes.values():
            if status == "unsupported":
                raise AffinityUnavailable(detail)
        for status, detail in outcomes.values():
            if status != "ok":
                raise MeasurementError(detail)
        return {cpu: value for cpu, (_, value) in outcomes.items()}
    finally:
        for process, reader in processes.values():
            reader.close()
            process.join(timeout=0.1)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()


def _positive_integer(value):
    return type(value) is int and value > 0


def _duration(value):
    return type(value) in (int, float) and 0 < value < sys.float_info.max


def _cpu_list(values):
    return (isinstance(values, list) and bool(values)
            and all(type(cpu) is int and cpu >= 0 for cpu in values)
            and len(values) == len(set(values)))


def _measurements_match(seconds, samples, cpus, trials):
    expected = {str(cpu) for cpu in cpus}
    return (isinstance(seconds, dict) and isinstance(samples, dict)
            and seconds.keys() == samples.keys() == expected
            and all(_duration(seconds[cpu]) and isinstance(values, list) and len(values) == trials
                    and all(_duration(value) for value in values) and seconds[cpu] == median(values)
                    for cpu, values in samples.items()))


def _group_measurements(cpus, trials, iterations, measure):
    samples = {str(cpu): [] for cpu in cpus}
    expected = set(cpus)
    for _ in range(trials):
        values = measure(cpus, iterations)
        if not (isinstance(values, dict) and values.keys() == expected
                and all(_duration(value) for value in values.values())):
            raise MeasurementError("Invalid timing samples")
        for cpu in cpus:
            samples[str(cpu)].append(values[cpu])
    return {cpu: median(values) for cpu, values in samples.items()}, samples


def _solo_measurements(cpus, trials, iterations, measure):
    seconds, samples = {}, {}
    for cpu in cpus:
        medians, series = _group_measurements((cpu,), trials, iterations, measure)
        seconds.update(medians)
        samples.update(series)
    return seconds, samples


def _pair_key(cpu_a, cpu_b):
    return f"{cpu_a},{cpu_b}"


def _slow_cpus(loaded, solo, tolerance):
    return sorted((cpu for cpu, seconds in loaded.items() if seconds > solo[cpu] * (1 + tolerance)), key=int)


def _conflicts(cpus, pairs, solo, tolerance):
    return [(a, b) for a, b in combinations(cpus, 2)
            if _slow_cpus(pairs[_pair_key(a, b)], solo, tolerance)]


def _allocation_sets(cpus, conflicts, size, *, search_limit=SEARCH_LIMIT):
    """Yield independent sets of the requested size with a bounded deterministic search."""
    neighbors = {cpu: set() for cpu in cpus}
    for a, b in conflicts:
        neighbors[a].add(b)
        neighbors[b].add(a)
    order = sorted(cpus, key=lambda cpu: (len(neighbors[cpu]), cpu))
    nodes = 0

    def capacity(candidates, needed):
        # At most one CPU can be selected from each mutually conflicting group.
        groups = []
        for cpu in candidates:
            for group in groups:
                if neighbors[cpu].issuperset(group):
                    group.add(cpu)
                    break
            else:
                groups.append({cpu})
                if len(groups) >= needed:
                    return True
        return False

    def search(selected, candidates):
        nonlocal nodes
        nodes += 1
        needed = size - len(selected)
        if not needed:
            yield tuple(sorted(selected))
        elif len(candidates) >= needed and capacity(candidates, needed):
            for index, cpu in enumerate(candidates[:len(candidates) - needed + 1]):
                if nodes >= search_limit:
                    return
                remaining = tuple(other for other in candidates[index + 1:] if other not in neighbors[cpu])
                yield from search((*selected, cpu), remaining)

    yield from search((), tuple(order))


def _validate_settings(workers, tolerance, trials, iterations):
    if not all(_positive_integer(value) for value in (workers, trials, iterations)):
        raise ValueError("Workers, trials, and iterations must be positive integers")
    if type(tolerance) not in (int, float) or not 0 <= tolerance < 1:
        raise ValueError("Tolerance must be at least zero and less than one")


def calibrate(cpus=None, *, workers=1, tolerance=DEFAULT_TOLERANCE, trials=DEFAULT_TRIALS,
              iterations=DEFAULT_ITERATIONS, allocation_attempts=DEFAULT_ALLOCATION_ATTEMPTS,
              measure=None):
    """Measure per-CPU and pair contention, then verify a full allocation under load."""
    _validate_settings(workers, tolerance, trials, iterations)
    if not _positive_integer(allocation_attempts):
        raise ValueError("Allocation attempts must be a positive integer")
    cpus = available_cpus() if cpus is None else list(cpus)
    if not _cpu_list(cpus) or len(cpus) < 2 * workers:
        raise ValueError("Calibration needs distinct CPUs covering two CPUs per worker")
    cpus.sort()
    settings = environment(cpus)
    measure = measure_trial if measure is None else measure
    solo, solo_samples = _solo_measurements(cpus, trials, iterations, measure)
    pairs, pair_samples = {}, {}
    for pair in combinations(cpus, 2):
        key = _pair_key(*pair)
        pairs[key], pair_samples[key] = _group_measurements(pair, trials, iterations, measure)
    conflicts = _conflicts(cpus, pairs, solo, tolerance)
    profile = {
        "version": PROFILE_VERSION, "workload": WORKLOAD, "status": "no_allocation",
        "environment": settings, "cpus": cpus, "workers": workers, "tolerance": tolerance,
        "trials": trials, "iterations": iterations, "solo_seconds": solo, "solo_samples": solo_samples,
        "pair_seconds": pairs, "pair_samples": pair_samples, "conflicts": [list(pair) for pair in conflicts],
        "allocation_checks": [], "lanes": [],
    }
    for selected in _allocation_sets(cpus, conflicts, 2 * workers):
        loaded, samples = _group_measurements(selected, trials, iterations, measure)
        slow = _slow_cpus(loaded, solo, tolerance)
        profile["allocation_checks"].append({"cpus": list(selected), "seconds": loaded,
                                             "samples": samples, "slow_cpus": slow})
        if not slow:
            if settings != environment(cpus):
                raise MeasurementError("Calibration environment changed during measurement")
            profile.update(status="pass", lanes=[list(selected[i:i + 2]) for i in range(0, len(selected), 2)])
            return profile
        if len(profile["allocation_checks"]) >= allocation_attempts:
            break
    profile["reason"] = "No nonconflicting allocation passed the full load check within the search limits"
    return profile


def _validate_environment(settings, cpus):
    if not isinstance(settings, dict):
        raise ValueError("Invalid calibration environment")
    allowed = settings.get("allowed_cpus")
    cpu_settings = settings.get("cpu_settings")
    if (not _cpu_list(allowed) or not set(cpus).issubset(allowed)
            or not isinstance(cpu_settings, dict) or cpu_settings.keys() != {str(cpu) for cpu in cpus}
            or not all(isinstance(item, dict) for item in cpu_settings.values())
            or not all(isinstance(settings.get(key), str) and settings[key] for key in ("machine", "kernel"))
            or not isinstance(settings.get("python"), list) or len(settings["python"]) != 2
            or not all(isinstance(part, str) and part for part in settings["python"])
            or not isinstance(settings.get("cpu_quotas"), list)
            or not all(isinstance(quota, list) and len(quota) in (1, 2)
                       and all(isinstance(value, str) and value for value in quota)
                       for quota in settings["cpu_quotas"])):
        raise ValueError("Invalid calibration environment")


def validate_profile(profile, *, workers=None):
    """Validate a passing profile and its measurement and allocation relationships."""
    if (not isinstance(profile, dict) or type(profile.get("version")) is not int
            or profile["version"] != PROFILE_VERSION or profile.get("workload") != WORKLOAD):
        raise ValueError("Unsupported CPU calibration profile format")
    if profile.get("status") != "pass":
        raise ValueError("CPU calibration has no passing allocation")
    count, tolerance, trials = profile.get("workers"), profile.get("tolerance"), profile.get("trials")
    _validate_settings(count, tolerance, trials, profile.get("iterations"))
    if workers is not None and (not _positive_integer(workers) or workers != count):
        raise ValueError("Requested worker count does not match the calibration")
    cpus = profile.get("cpus")
    if not _cpu_list(cpus) or cpus != sorted(cpus) or len(cpus) < 2 * count:
        raise ValueError("Invalid calibration CPU list")
    _validate_environment(profile.get("environment"), cpus)
    solo, pairs = profile.get("solo_seconds"), profile.get("pair_seconds")
    solo_samples, pair_samples = profile.get("solo_samples"), profile.get("pair_samples")
    expected_pairs = {_pair_key(*pair): pair for pair in combinations(cpus, 2)}
    if (not _measurements_match(solo, solo_samples, cpus, trials)
            or not isinstance(pairs, dict) or not isinstance(pair_samples, dict)
            or not pairs.keys() == pair_samples.keys() == expected_pairs.keys()
            or not all(_measurements_match(pairs[key], pair_samples[key], pair, trials)
                       for key, pair in expected_pairs.items())):
        raise ValueError("Invalid solo or paired timing evidence")
    conflicts = _conflicts(cpus, pairs, solo, tolerance)
    declared = profile.get("conflicts")
    if (not isinstance(declared, list) or not all(_cpu_list(pair) for pair in declared)
            or declared != [list(pair) for pair in conflicts]):
        raise ValueError("Calibration conflicts do not match paired timing evidence")
    lanes = profile.get("lanes")
    if (not isinstance(lanes, list) or len(lanes) != count
            or not all(_cpu_list(lane) and len(lane) == 2 for lane in lanes)):
        raise ValueError("Invalid calibrated lanes")
    selected = [cpu for lane in lanes for cpu in lane]
    if not _cpu_list(selected) or not set(selected).issubset(cpus):
        raise ValueError("Calibrated lanes must use distinct profiled CPUs")
    checks = profile.get("allocation_checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("Missing full allocation timing evidence")
    seen = set()
    for index, check in enumerate(checks):
        if not isinstance(check, dict):
            raise ValueError("Invalid full allocation timing evidence")
        tested, loaded = check.get("cpus"), check.get("seconds")
        if (not _cpu_list(tested) or len(tested) != 2 * count or tested != sorted(tested)
                or not set(tested).issubset(cpus) or tuple(tested) in seen
                or not _measurements_match(loaded, check.get("samples"), tested, trials)
                or any(a in tested and b in tested for a, b in conflicts)):
            raise ValueError("Invalid full allocation timing evidence")
        seen.add(tuple(tested))
        slow = _slow_cpus(loaded, solo, tolerance)
        if check.get("slow_cpus") != slow or bool(slow) != (index < len(checks) - 1):
            raise ValueError("Full allocation timings do not qualify the allocation")
    if sorted(selected) != checks[-1]["cpus"]:
        raise ValueError("Calibrated lanes do not match the passing full load check")
    return profile


def calibration_id(profile):
    """Return a stable identity for a validated calibration profile."""
    validate_profile(profile)
    return sha256(json.dumps(profile, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def capture_probe(profile, *, workers=None, measure=None):
    """Capture solo and full-load timing evidence on the calibrated lane CPUs."""
    validate_profile(profile, workers=workers)
    try:
        settings = environment(profile["cpus"])
    except ValueError as error:
        return {"environment": None, "reason": str(error)}
    evidence = {"environment": settings}
    if settings != profile["environment"]:
        return evidence
    cpus = tuple(sorted(cpu for lane in profile["lanes"] for cpu in lane))
    trials, iterations = profile["trials"], profile["iterations"]
    measure = measure_trial if measure is None else measure
    evidence["solo_seconds"], evidence["solo_samples"] = _solo_measurements(cpus, trials, iterations, measure)
    evidence["allocation_seconds"], evidence["allocation_samples"] = _group_measurements(cpus, trials, iterations, measure)
    try:
        final_settings = environment(profile["cpus"])
    except ValueError:
        final_settings = None
    if final_settings != settings:
        evidence["environment_after"] = final_settings
    return evidence


def _verdict(status, reason=None, lanes=None, **details):
    return {"status": status, "reason": reason, "lanes": lanes or [], **details}


def evaluate_probe(profile, evidence, *, workers=None):
    """Recompute a drift verdict from saved evidence and its calibration profile."""
    try:
        validate_profile(profile, workers=workers)
    except ValueError as error:
        return _verdict("invalid", str(error))
    if not isinstance(evidence, dict) or "environment" not in evidence:
        return _verdict("invalid", "Missing CPU calibration probe environment")
    if (evidence["environment"] != profile["environment"]
            or evidence.get("environment_after", evidence["environment"]) != evidence["environment"]):
        return _verdict("drift", "CPU calibration environment changed")
    cpus = sorted(cpu for lane in profile["lanes"] for cpu in lane)
    solo, loaded = evidence.get("solo_seconds"), evidence.get("allocation_seconds")
    trials = profile["trials"]
    if (not _measurements_match(solo, evidence.get("solo_samples"), cpus, trials)
            or not _measurements_match(loaded, evidence.get("allocation_samples"), cpus, trials)):
        return _verdict("invalid", "Invalid CPU calibration probe sample or median timings")
    tolerance = profile["tolerance"]
    checks = (("solo", solo, profile["solo_seconds"]),
              ("allocation", loaded, profile["allocation_checks"][-1]["seconds"]))
    changed = []
    for phase, current, baseline in checks:
        for cpu in map(str, cpus):
            seconds = current[cpu]
            reference = baseline[cpu]
            if not reference * (1 - tolerance) <= seconds <= reference * (1 + tolerance):
                changed.append({"phase": phase, "cpu": int(cpu), "baseline_seconds": reference,
                                "current_seconds": seconds})
    slow = _slow_cpus(loaded, solo, tolerance)
    if changed or slow:
        return _verdict("drift", "CPU timing exceeded the calibrated tolerance",
                        changed=changed, slow_cpus=slow)
    return _verdict("pass", lanes=profile["lanes"])


def compare_profile(profile, *, workers=None, measure=None):
    """Measure and classify drift, returning accepted lanes only on a passing result."""
    try:
        evidence = capture_probe(profile, workers=workers, measure=measure)
    except AffinityUnavailable as error:
        return _verdict("unsupported", str(error))
    except (MeasurementError, OSError) as error:
        return _verdict("error", str(error))
    except ValueError as error:
        return _verdict("invalid", str(error))
    return {**evaluate_probe(profile, evidence, workers=workers), "evidence": evidence}


def _unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate calibration field: {key}")
        fields[key] = value
    return fields


def load_profile(path):
    """Load a validated passing calibration profile from JSON."""
    def reject_constant(constant):
        raise ValueError(f"Invalid calibration JSON value: {constant}")

    with Path(path).open(encoding="utf-8") as source:
        return validate_profile(json.load(source, object_pairs_hook=_unique_fields,
                                          parse_constant=reject_constant))


def _save_profile(path, profile):
    path = Path(path)
    data = json.dumps(profile, indent=2, sort_keys=True, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(data)
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _parse_cpu_list(specification):
    parsed = []
    highest = available_cpus()[-1]
    try:
        for item in specification.split(","):
            start, separator, stop = item.strip().partition("-")
            first = int(start)
            last = int(stop) if separator else first
            if first < 0 or last < first or last > highest:
                raise ValueError
            parsed.extend(range(first, last + 1))
    except ValueError as error:
        raise ValueError("Use comma-separated CPU IDs or inclusive ranges within affinity") from error
    if not _cpu_list(parsed):
        raise ValueError("CPU IDs must be distinct")
    return parsed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    baseline = modes.add_parser("calibrate", help="measure and save a calibration profile")
    baseline.add_argument("--cpus", help="comma-separated CPU IDs or inclusive ranges")
    baseline.add_argument("--workers", type=int, required=True, help="number of disjoint two-CPU lanes")
    baseline.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    baseline.add_argument("--trials", type=int, default=DEFAULT_TRIALS)
    baseline.add_argument("--iterations", type=int, default=DEFAULT_ITERATIONS)
    baseline.add_argument("--allocation-attempts", type=int, default=DEFAULT_ALLOCATION_ATTEMPTS)
    baseline.add_argument("--output", type=Path, required=True)
    compare = modes.add_parser("compare", help="compare current CPU timings with a profile")
    compare.add_argument("profile", type=Path)
    compare.add_argument("--workers", type=int)
    args = parser.parse_args(argv)
    try:
        if args.mode == "calibrate":
            cpus = None if args.cpus is None else _parse_cpu_list(args.cpus)
            profile = calibrate(cpus, workers=args.workers, tolerance=args.tolerance, trials=args.trials,
                                iterations=args.iterations, allocation_attempts=args.allocation_attempts)
            _save_profile(args.output, profile)
            result = _verdict(profile["status"], profile.get("reason"), profile["lanes"], output=str(args.output))
        else:
            result = compare_profile(load_profile(args.profile), workers=args.workers)
    except AffinityUnavailable as error:
        result = _verdict("unsupported", str(error))
    except (MeasurementError, OSError) as error:
        result = _verdict("error", str(error))
    except ValueError as error:
        result = _verdict("invalid", str(error))
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
