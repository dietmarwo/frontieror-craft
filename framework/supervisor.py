"""Fixed runtime copied into each standalone submission by assemble.py."""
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
               "--supervised-work", str(work), "--soft-end", str(soft_end)]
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
    soft_margin, hard_margin = _margins(args.time_limit)
    cushion = min(0.25, args.time_limit * 0.025)
    soft_end = _START + args.time_limit - soft_margin - cushion
    hard_end = _START + args.time_limit - hard_margin - cushion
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


def _objective(value):
    return type(value) in (float, int) and math.isfinite(value)


def _child(args):
    work = args.supervised_work
    incumbent = work / "incumbent.json"
    incoming = work / "checking.json"
    report = work / "report.json"
    logged_at = -math.inf
    best = None
    proof = False
    published = 0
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
        return json.loads(report.read_bytes())

    def publish(answer):
        nonlocal best, published, logged_at
        try:
            candidate = dict(answer)
            candidate.setdefault("objective_value", 0)
            result = check(candidate)
            objective = result.get("computed_objective_value")
            if not _objective(objective):
                _log("rejected", reason="checker supplied no finite objective")
                return False
            if candidate["objective_value"] != objective or result.get("feasible") is not True:
                candidate["objective_value"] = objective
                result = check(candidate)
            if result.get("feasible") is not True or result.get("computed_objective_value") != objective:
                _log("rejected", reason="checker rejected candidate")
                return False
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
                format(max(0.001, args.soft_end - monotonic()), ".6f")]
    solver_globals.update(publish=publish, prove=prove, FLOOR_ONLY=args.floor_only,
                          SOFT_END=args.soft_end)
    try:
        exec(compile(_SOLVER_SOURCE, "<generated solver>", "exec"), solver_globals)
        if _FUNCTION_API:
            if not publish(solver_globals["floor"](instance)):
                return 1
            if not args.floor_only and "improve" in solver_globals:
                solver_globals["improve"](instance, _START, args.soft_end, publish)
        return 0
    finally:
        if best is not None and not proof:
            _log("deadline" if monotonic() >= args.soft_end else "early_stop", objective=best,
                 count=published)


def _main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", required=True)
    parser.add_argument("--instance", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--time-limit", type=float, required=True)
    parser.add_argument("--supervised-work", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--soft-end", type=float, help=argparse.SUPPRESS)
    parser.add_argument("--floor-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not math.isfinite(args.time_limit) or args.time_limit <= 0:
        parser.error("--time-limit must be finite and positive")
    args.instance = args.instance.resolve()
    args.output = args.output.resolve()
    if args.supervised_work is not None:
        return _child(args)
    return _parent(args)
