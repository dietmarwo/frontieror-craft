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
    members = {}
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = path.read_text().rsplit(")", 1)[1].split()
            if int(fields[2]) == group and fields[0] != "Z":
                members[int(path.parent.name)] = max(0, int(fields[21])) * _PAGE_BYTES
        except (OSError, ValueError, IndexError):
            continue
    return members


def _kill(group):
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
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
    stop = None
    incumbent = work / "incumbent.json"
    reserve = min(2.25, (hard_end - _START) * 0.45)
    try:
        while child.poll() is None:
            peak = max(peak, sum(_members(child.pid).values()))
            if peak >= _MEMORY_BYTES:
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
        child.wait(timeout=0.25)
        survivors = _members(child.pid)
        cleanup_end = min(hard_end + 0.15, monotonic() + 0.15)
        while survivors and monotonic() < cleanup_end:
            _kill(child.pid)
            sleep(0.005)
            survivors = _members(child.pid)
    if stop is None and child.returncode and incumbent.exists():
        _log("early_stop", reason="child exited after publishing", code=child.returncode)
    _log(stop or "child_exit", code=child.returncode, floor_only=floor_only,
         rss_peak_bytes=peak, remaining_pids=sorted(survivors), published=incumbent.exists())


def _parent(args):
    soft_margin, hard_margin = _margins(args.time_limit)
    cushion = min(0.25, args.time_limit * 0.025)
    soft_end = _START + args.time_limit - soft_margin - cushion
    hard_end = _START + args.time_limit - hard_margin - cushion
    _log("budget", limit=args.time_limit, soft=soft_end - _START, hard=hard_end - _START)
    with tempfile.TemporaryDirectory(prefix=".solve-", dir=args.output.parent) as name:
        work = Path(name)
        incumbent = work / "incumbent.json"
        _run_child(args, work, soft_end, hard_end, False)
        if not incumbent.exists() and monotonic() < hard_end:
            _log("retry_floor")
            _run_child(args, work, hard_end, hard_end, True)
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
    saved_at = -math.inf
    best = None
    proof = False
    pending = None
    solver_globals = dict(__name__="__main__" if not _FUNCTION_API else "_generated_solver",
                          __file__=__file__)
    checker_source = _CHECKER_SOURCE
    checker_globals = dict(__name__="_published_checker", __file__=__file__)
    if checker_source:
        exec(compile(checker_source, "<published checker>", "exec"), checker_globals)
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
                checker_globals["main"]()
        finally:
            sys.argv = previous
        return json.loads(report.read_bytes())

    def flush():
        nonlocal saved_at, best, pending
        if pending is None:
            return
        payload, objective = pending
        temporary = work / "incumbent.tmp"
        temporary.write_bytes(payload)
        os.replace(temporary, incumbent)
        best = objective
        pending = None
        saved_at = monotonic()
        _log("published", objective=objective)

    def publish(answer):
        nonlocal pending
        if monotonic() - saved_at >= 1:
            flush()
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
            incumbent_objective = pending[1] if pending else best
            if incumbent_objective is not None and (
                (_SENSE == "minimize" and objective >= incumbent_objective)
                or (_SENSE == "maximize" and objective <= incumbent_objective)
            ):
                return False
            candidate["objective_value"] = objective
            payload = json.dumps(candidate, allow_nan=False, separators=(",", ":")).encode()
            if len(payload) > _OUTPUT_BYTES:
                _log("rejected", reason="output too large")
                return False
            pending = payload, objective
            if monotonic() - saved_at >= 1:
                flush()
                return best == objective
            return True
        except (Exception, SystemExit) as error:
            _log("rejected", reason=str(error))
            return False

    def prove(reason):
        nonlocal proof
        if best is not None:
            flush()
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
        flush()
        return 0
    except SystemExit as stop:
        if stop.code in (0, None):
            flush()
        raise
    finally:
        if best is not None and not proof:
            _log("deadline" if monotonic() >= args.soft_end else "early_stop", objective=best)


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
