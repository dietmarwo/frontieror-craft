"""Fixed runtime copied into each standalone submission by assemble.py."""
# FrontierOR runtime policy v1
from time import monotonic

_START = monotonic()

import argparse
from contextlib import redirect_stdout
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from time import sleep

_MEMORY_BYTES = 3_400_000_000
_OUTPUT_BYTES = 16_000_000
_PAGE_BYTES = os.sysconf("SC_PAGE_SIZE")
_SCAN_SECONDS = 0.05


def _log(event, **fields):
    print(json.dumps(dict(event=event, elapsed=round(monotonic() - _START, 4), **fields)),
          file=sys.stderr, flush=True)


def _margins(limit):
    if limit <= 10:
        return 0.30 * limit, 0.15 * limit
    if limit <= 60:
        fraction = (limit - 10) / 50
        return 3 + 5 * fraction, 1.5 + 2.5 * fraction
    fraction = min(1, (limit - 60) / 240)
    return 8 + 7 * fraction, 4 + 3 * fraction


def elapsed_targets(limit):
    """Worker finish and emergency stop measured from the parent start."""
    soft_margin, hard_margin = _margins(limit)
    cushion = min(0.25, limit * 0.025)
    return limit - soft_margin - cushion, limit - hard_margin - cushion


def finish_allowance(limit, check_seconds):
    """Allow a checked publication, possible objective correction and jitter."""
    baseline = min(0.75, 0.10 + limit * 0.005)
    return max(baseline, 2 * check_seconds + 0.05)


def _members(group):
    """Resident bytes of each live process in the group."""
    members = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return members
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as stream:
                fields = stream.read().rsplit(")", 1)[1].split()
            if int(fields[2]) == group and fields[0] != "Z":
                members[int(name)] = max(0, int(fields[21])) * _PAGE_BYTES
        except (OSError, ValueError, IndexError):
            continue
    return members


def _proportional(pids):
    """Summed proportional set size, or None where the kernel does not report it.

    Resident sizes count a page once per process that maps it, so a solver and
    a worker it forked look twice as large as they are. This counts it once.
    """
    total = 0
    for pid in pids:
        try:
            with open(f"/proc/{pid}/smaps_rollup") as stream:
                size = next(int(line.split()[1]) for line in stream if line.startswith("Pss:"))
            total += size * 1024
        except (OSError, ValueError, IndexError, StopIteration):
            if os.path.exists(f"/proc/{pid}/stat"):
                return None
    return total


def _kill(group):
    try:
        os.killpg(group, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _run_child(args, work, soft_end, hard_end, floor_only):
    command = [sys.executable, "-B", str(Path(__file__).resolve()),
               "--problem", args.problem, "--instance", str(args.instance),
               "--output", str(work / "legacy.json"), "--time-limit",
               format(max(0.001, soft_end - monotonic()), ".6f"),
               "--supervised-work", str(work), "--soft-end", str(soft_end),
               "--parent-start", str(_START), "--portal-limit", str(args.time_limit)]
    if floor_only:
        command.append("--floor-only")
    child = subprocess.Popen(command, start_new_session=True)
    peak = 0
    shared = None
    stop = None
    scan_at = 0
    incumbent = work / "incumbent.json"
    reserve = min(2.25, (hard_end - _START) * 0.45)
    try:
        while child.poll() is None:
            if monotonic() >= scan_at:
                members = _members(child.pid)
                used = sum(members.values())
                peak = max(peak, used)
                scan_at = monotonic() + _SCAN_SECONDS
                if used >= _MEMORY_BYTES:
                    exact = _proportional(members)
                    if exact is not None:
                        shared = max(shared or 0, exact)
                        used = exact
                        scan_at = monotonic() + 5 * _SCAN_SECONDS
                if used >= _MEMORY_BYTES:
                    stop = "memory"
                    break
            cutoff = hard_end
            if not floor_only and not incumbent.exists():
                cutoff -= reserve
            remaining = cutoff - monotonic()
            if remaining <= 0:
                stop = "deadline" if floor_only or incumbent.exists() else "reserve_floor"
                break
            sleep(min(0.015, remaining))
    finally:
        if stop is None and child.poll() is not None and _members(child.pid):
            stop = "orphan"
        _kill(child.pid)
        try:
            child.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            pass
        survivors = _members(child.pid)
        cleanup_end = min(hard_end + 0.15, monotonic() + 0.15)
        while survivors and monotonic() < cleanup_end:
            _kill(child.pid)
            sleep(0.005)
            survivors = _members(child.pid)
    if stop is None and child.returncode and incumbent.exists():
        _log("early_stop", reason="child exited after publishing", code=child.returncode)
    _log(stop or "child_exit", code=child.returncode, floor_only=floor_only,
         rss_peak_bytes=peak, pss_peak_bytes=shared, remaining_pids=sorted(survivors),
         published=incumbent.exists())


def _parent(args):
    soft, hard = elapsed_targets(args.time_limit)
    soft_end, hard_end = _START + soft, _START + hard
    _log("budget", limit=args.time_limit, soft=soft_end - _START, hard=hard_end - _START)
    # Nothing after a published answer may turn it into a failure: not a
    # supervisor error, not a child that is slow to die, not a cleanup error.
    with tempfile.TemporaryDirectory(prefix=".solve-", dir=args.output.parent,
                                     ignore_cleanup_errors=True) as name:
        work = Path(name)
        incumbent = work / "incumbent.json"
        for floor_only in (False, True):
            if floor_only:
                if incumbent.exists() or monotonic() >= hard_end:
                    break
                _log("retry_floor")
            try:
                _run_child(args, work, hard_end if floor_only else soft_end, hard_end, floor_only)
            except Exception as error:
                _log("supervisor_error", reason=repr(error))
        if not incumbent.is_file():
            _log("no_valid_incumbent")
            return 1
        os.replace(incumbent, args.output)
        return 0


def _child(args):
    work = args.supervised_work
    incumbent = work / "incumbent.json"
    incoming = work / "checking.json"
    report = work / "report.json"
    logged_at = -math.inf
    best = None
    proof = False
    published = 0
    first = last = None
    stop_reason = "returned"
    origin = args.parent_start if args.parent_start is not None else _START
    limit = args.portal_limit if args.portal_limit is not None else args.time_limit
    search_end = args.soft_end - finish_allowance(limit, 0.0)

    def remaining_time(extra=0.0):
        # Accept any real number (e.g. numpy scalars), but not booleans or text.
        try:
            extra = math.nan if isinstance(extra, (bool, str, bytes)) else float(extra)
        except (TypeError, ValueError):
            extra = math.nan
        if not math.isfinite(extra) or extra < 0:
            raise ValueError("extra overhead must be finite and nonnegative")
        return max(0.0, search_end - monotonic() - extra)

    solver_globals = dict(__name__="__main__" if not _FUNCTION_API else "_generated_solver",
                          __file__=__file__)
    checker_source = _CHECKER_SOURCE
    checker_code = compile(checker_source, "<published checker>", "exec") if checker_source else None
    instance = None

    def check(answer):
        if not checker_source:
            return solver_globals["validate"](instance, answer)
        report.unlink(missing_ok=True)
        with incoming.open("w") as out:
            json.dump(answer, out, allow_nan=False, separators=(",", ":"))
        previous = sys.argv
        try:
            sys.argv = [__file__, "--instance_path", str(args.instance),
                        "--solution_path", str(incoming), "--result_path", str(report)]
            with redirect_stdout(sys.stderr):
                # Run it as a script, as the evaluator does. This covers a
                # checker without main() and one that ends with sys.exit(0).
                try:
                    exec(checker_code, dict(__name__="__main__", __file__=__file__))
                except SystemExit as stop:
                    if stop.code not in (0, None):
                        raise
        finally:
            sys.argv = previous
        return read_checker_report(report)

    def publish(answer):
        nonlocal best, published, logged_at, first, last
        try:
            candidate = dict(answer)
            candidate.setdefault("objective_value", 0)
            result = check(candidate)
            # A wrong claim can itself cause infeasibility. Preserve the one
            # correction and recheck, but never repair a contradictory verdict.
            if not isinstance(result, dict) or result.get("feasible") is not False:
                check_verdict(result)
            objective = result.get("computed_objective_value")
            if not finite_objective(objective):
                checker_objective_report(result, candidate["objective_value"], allow_rehearsal=True)
            if candidate["objective_value"] != objective or not result["feasible"]:
                candidate["objective_value"] = objective
                result = check(candidate)
            checker_objective_report(result, objective, allow_rehearsal=True)
            if best is not None and (
                (_SENSE == "minimize" and objective >= best)
                or (_SENSE == "maximize" and objective <= best)
            ):
                return False
            candidate["objective_value"] = objective
            payload = json.dumps(candidate, allow_nan=False, separators=(",", ":")).encode()
            if len(payload) > _OUTPUT_BYTES:
                _log("rejected", reason="output too large")
                return False
            # Write at once. A buffered improvement is lost if the solver
            # never publishes again and is stopped at the deadline.
            temporary = work / "incumbent.tmp"
            temporary.write_bytes(payload)
            os.replace(temporary, incumbent)
            best = objective
            published += 1
            last = monotonic() - origin
            if first is None:
                first = last
            # Log the first improvements in full, then at most four a second.
            if published <= 20 or monotonic() - logged_at >= 0.25:
                logged_at = monotonic()
                _log("published", objective=objective, count=published)
            return True
        except (Exception, SystemExit) as error:
            _log("rejected", reason=str(error))
            return False

    def prove(reason):
        nonlocal proof
        if best is not None:
            proof = True
            _log("proof", reason=str(reason), objective=best)
            raise SystemExit(0)

    if _FUNCTION_API or not checker_source:
        instance = json.loads(args.instance.read_bytes())
    sys.argv = [__file__, "--problem", args.problem, "--instance", str(args.instance),
                "--output", str(args.output), "--time-limit",
                format(max(0.001, remaining_time()), ".6f")]
    solver_globals.update(publish=publish, prove=prove, FLOOR_ONLY=args.floor_only,
                          SOFT_END=search_end, remaining_time=remaining_time)
    try:
        exec(compile(_SOLVER_SOURCE, "<generated solver>", "exec"), solver_globals)
        if _FUNCTION_API:
            answer = solver_globals["floor"](instance)
            checking = monotonic()
            if not publish(answer):
                return 1
            search_end = args.soft_end - finish_allowance(limit, monotonic() - checking)
            solver_globals["SOFT_END"] = search_end
            if not args.floor_only and remaining_time() > 0:
                outcome = solver_globals["improve"](instance, origin, search_end, publish)
                if isinstance(outcome, str) and outcome in ("exhausted", "no_safe_step"):
                    stop_reason = outcome
            elif not args.floor_only:
                stop_reason = "no_safe_step"
        return 0
    finally:
        if best is not None:
            now = monotonic()
            reason = ("proof" if proof else "floor_only" if args.floor_only else
                      "budget" if now >= search_end - 0.01 else stop_reason)
            _log("runtime", reason=reason, first_s=first, last_s=last,
                 search_s=search_end - origin, search_stop_s=now - origin,
                 count=published, objective=best, unused_s=max(0.0, search_end - now))
            if now >= args.soft_end:
                _log("deadline", objective=best, count=published)
            elif reason not in ("proof", "budget"):
                _log("early_stop", objective=best, count=published)


def _main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", required=True)
    parser.add_argument("--instance", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--time-limit", type=float, required=True)
    parser.add_argument("--supervised-work", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--soft-end", type=float, help=argparse.SUPPRESS)
    parser.add_argument("--parent-start", type=float, help=argparse.SUPPRESS)
    parser.add_argument("--portal-limit", type=float, help=argparse.SUPPRESS)
    parser.add_argument("--floor-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not math.isfinite(args.time_limit) or args.time_limit <= 0:
        parser.error("--time-limit must be finite and positive")
    args.instance = args.instance.resolve()
    args.output = args.output.resolve()
    if args.supervised_work is not None:
        return _child(args)
    return _parent(args)
