"""Audit recorded search phases against a shared parent-relative clock."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from sys import float_info

CPU_RESOLUTION_S = 0.05


def read_jsonl(path):
    """Read one complete event per line, rejecting truncated and mixed logs."""
    with path.open(encoding="utf-8") as stream:
        for lineno, line in enumerate(stream, 1):
            try:
                yield json.loads(line)
            except ValueError as error:
                raise ValueError(f"Malformed JSON on trace line {lineno}") from error


def _time(value):
    return type(value) in (int, float) and 0 <= value <= float_info.max


def _phase_id(value):
    return (type(value) is int and value >= 0) or (isinstance(value, str) and bool(value.strip()))


def audit(events, *, cutoff_s, max_workers=1, allow_overlap=False, allow_empty=False, max_cpu_ratio=None):
    """Check explicit active spans. Use an independent process audit for cleanup.

    With max_cpu_ratio, every phase must carry cpu_s, and its CPU time may not
    exceed that multiple of workers times wall time (plus clock resolution).
    """
    if not _time(cutoff_s) or cutoff_s <= 0:
        raise ValueError("cutoff_s must be finite and positive")
    if type(max_workers) is not int or max_workers < 1:
        raise ValueError("max_workers must be a positive integer")
    if max_cpu_ratio is not None and (not _time(max_cpu_ratio) or max_cpu_ratio <= 0):
        raise ValueError("max_cpu_ratio must be finite and positive")

    starts = {}
    seen = set()
    intervals = []
    errors = []
    for lineno, item in enumerate(events, 1):
        if not isinstance(item, dict) or not isinstance(item.get("event"), str):
            errors.append(f"Malformed event on trace line {lineno}")
            continue
        event = item["event"]
        if event not in ("phase_start", "phase_end"):
            continue
        pid, phase_id = item.get("pid"), item.get("phase_id")
        phase, elapsed = item.get("phase"), item.get("elapsed_s")
        cpu = item.get("cpu_s")
        if (type(pid) is not int or pid <= 0 or not _phase_id(phase_id)
                or not isinstance(phase, str) or not phase.strip() or not _time(elapsed)
                or (cpu is not None and not _time(cpu))):
            errors.append(f"Malformed phase event on trace line {lineno}")
            continue
        key = (pid, phase_id)
        if elapsed > cutoff_s:
            errors.append(f"{phase} exceeded the search cutoff on trace line {lineno}")

        if event == "phase_start":
            workers = item.get("workers")
            if type(workers) is not int or not 1 <= workers <= max_workers:
                errors.append(f"{phase} has invalid worker count on trace line {lineno}")
                continue
            if key in seen:
                errors.append(f"Reused phase ID on trace line {lineno}")
                continue
            seen.add(key)
            starts[key] = (phase, elapsed, cpu, workers)
            continue

        start = starts.pop(key, None)
        if start is None:
            errors.append(f"End without a start on trace line {lineno}")
            continue
        name, begin, initial_cpu, workers = start
        if name != phase or elapsed < begin:
            errors.append(f"Invalid phase end on trace line {lineno}")
            continue
        if (initial_cpu is None) != (cpu is None) or (cpu is not None and cpu < initial_cpu):
            errors.append(f"Invalid process CPU clock on trace line {lineno}")
            continue
        charge = None if cpu is None else cpu - initial_cpu
        if max_cpu_ratio is not None and (
                charge is None or charge > max_cpu_ratio * workers * (elapsed - begin) + CPU_RESOLUTION_S):
            errors.append(f"{phase} CPU time exceeds its declared workers on trace line {lineno}")
        intervals.append(dict(pid=pid, phase_id=phase_id, phase=phase, start_s=begin, end_s=elapsed,
                              cpu_s=charge, workers=workers))

    for pid, phase_id in starts:
        errors.append(f"Unclosed phase {phase_id!r} in process {pid}")
    if not intervals and not allow_empty:
        errors.append("No complete search phases")

    # Half-open intervals permit an exact handoff. Grouping endpoints avoids
    # timestamp tie ordering and excludes sub-resolution zero-length spans.
    changes = defaultdict(lambda: [0, 0])
    for interval in intervals:
        begin, end, workers = interval["start_s"], interval["end_s"], interval["workers"]
        changes[begin][0] += 1
        changes[begin][1] += workers
        changes[end][0] -= 1
        changes[end][1] -= workers
    active = current_workers = peak_active = peak_workers = 0
    previous = overlap = 0
    for elapsed, (phase_delta, worker_delta) in sorted(changes.items()):
        if active > 1:
            overlap += elapsed - previous
        active += phase_delta
        current_workers += worker_delta
        peak_active = max(peak_active, active)
        peak_workers = max(peak_workers, current_workers)
        previous = elapsed
    if overlap and not allow_overlap:
        errors.append("Active search phases overlap")

    return dict(ok=not errors, errors=errors, phases=sorted(intervals, key=lambda item: item["start_s"]),
                overlap_s=overlap, peak_active=peak_active, peak_workers=peak_workers)


def publication_progress(run):
    """Measure silence against usable search time, including unused time on early return."""
    first, last, cutoff = (run.get(k) for k in ("first_s", "last_s", "search_s"))
    if not all(_time(x) for x in (first, last, cutoff)) or cutoff <= 0 or first > last:
        raise ValueError("Invalid supervisor publication times")
    # A final checked publication may land in the short window after the search cutoff.
    stop = run.get("search_stop_s", cutoff)
    if not _time(stop) or last > max(cutoff, stop):
        raise ValueError("Invalid supervisor publication times")
    return {"first_s": first, "last_s": last, "search_s": cutoff,
            "idle": last < cutoff / 2 and run.get("reason") != "proof"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--cutoff-s", type=float, required=True)
    parser.add_argument("--max-workers", type=int, default=1)
    parser.add_argument("--allow-overlap", action="store_true", help="Only for diagnostics")
    parser.add_argument("--allow-empty", action="store_true", help="For a confirmed floor-only or empty path")
    parser.add_argument("--max-cpu-ratio", type=float,
                        help="Fail phases whose CPU time exceeds this multiple of workers x wall time")
    args = parser.parse_args()
    try:
        result = audit(read_jsonl(args.trace), cutoff_s=args.cutoff_s, max_workers=args.max_workers,
                       allow_overlap=args.allow_overlap, allow_empty=args.allow_empty,
                       max_cpu_ratio=args.max_cpu_ratio)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
