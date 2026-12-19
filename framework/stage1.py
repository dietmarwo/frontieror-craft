"""Published feasibility checker policy for an explicit Stage 1 floor build.

The functions below are also appended to the standalone supervisor when this
policy is selected.
"""
from contextlib import redirect_stdout
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from time import monotonic


def finite_objective(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def read_checker_report(path):
    """Reject ambiguous JSON, including duplicate keys and nonfinite numbers."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate checker report key")
            result[key] = value
        return result

    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("nonfinite checker report number")
        return number

    if not path.is_file() or path.is_symlink():
        raise ValueError("missing regular checker report")
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=pairs, parse_float=finite,
                          parse_constant=finite)
    except RecursionError as error:
        raise ValueError("checker report nesting exceeds parser limit") from error


def checker_objective_report(report, objective, *, allow_missing=False):
    """Return the evidence type for a passing report."""
    if (not isinstance(report, dict) or report.get("feasible") is not True
            or "rehearsal_only" in report or not finite_objective(objective)):
        raise ValueError("independent checker rejected output")
    if allow_missing and "computed_objective_value" not in report:
        return "feasibility-only"
    computed = report.get("computed_objective_value")
    if not finite_objective(computed) or computed != objective:
        raise ValueError("independent checker objective mismatch")
    return "computed"


def _stage1_parent(args):
    soft, hard = elapsed_targets(args.time_limit)
    _log("budget", limit=args.time_limit, soft=soft, hard=hard)
    with tempfile.TemporaryDirectory(prefix=".solve-", dir=args.output.parent,
                                     ignore_cleanup_errors=True) as name:
        work = Path(name)
        try:
            _run_child(args, work, _START + soft, _START + hard, True)
        except Exception as error:
            _log("supervisor_error", reason=repr(error))
        incumbent = work / "incumbent.json"
        if not incumbent.is_file():
            _log("no_valid_incumbent")
            return 1
        os.replace(incumbent, args.output)
        return 0


def _stage1_child(args):
    work = args.supervised_work
    origin = args.parent_start if args.parent_start is not None else _START
    limit = args.portal_limit if args.portal_limit is not None else args.time_limit
    search_end = args.soft_end - finish_allowance(limit, 0.0)

    def remaining_time(extra=0.0):
        if isinstance(extra, (bool, str, bytes)):
            raise ValueError("extra overhead must be finite and nonnegative")
        extra = float(extra)
        if not math.isfinite(extra) or extra < 0:
            raise ValueError("extra overhead must be finite and nonnegative")
        return max(0.0, search_end - monotonic() - extra)

    try:
        instance = json.loads(args.instance.read_bytes())
        environment = dict(__name__="_generated_solver", __file__=__file__, FLOOR_ONLY=True,
                           SOFT_END=search_end, remaining_time=remaining_time)
        exec(compile(_SOLVER_SOURCE, "<generated solver>", "exec"), environment)
        answer = environment["floor"](instance)
        objective = answer.get("objective_value") if isinstance(answer, dict) else None
        if not finite_objective(objective):
            raise ValueError("floor returned no finite objective")
        payload = json.dumps(answer, allow_nan=False, separators=(",", ":")).encode()
        if len(payload) > _OUTPUT_BYTES:
            raise ValueError("output too large")
        if _CHECKER_SOURCE:
            incoming, report = work / "checking.json", work / "report.json"
            incoming.write_bytes(payload)
            previous = sys.argv
            try:
                sys.argv = [__file__, "--instance_path", str(args.instance),
                            "--solution_path", str(incoming), "--result_path", str(report)]
                with redirect_stdout(sys.stderr):
                    try:
                        exec(compile(_CHECKER_SOURCE, "<published checker>", "exec"),
                             dict(__name__="__main__", __file__=__file__))
                    except SystemExit as stop:
                        if stop.code not in (0, None):
                            raise
            finally:
                sys.argv = previous
            result = read_checker_report(report)
        else:
            # Asset-backed checker remains external. Pass a copy so validate
            # cannot mutate the payload that will be published.
            result = environment["validate"](instance, json.loads(payload))
        evidence = checker_objective_report(result, objective, allow_missing=bool(_CHECKER_SOURCE))
        incoming = work / "incumbent.tmp"
        incoming.write_bytes(payload)
        if monotonic() >= args.soft_end:
            raise ValueError("floor reached its soft deadline")
        os.replace(incoming, work / "incumbent.json")
        now = monotonic()
        _log("published", objective=objective, count=1, objective_evidence=evidence)
        _log("runtime", reason="floor_only", first_s=now - origin, last_s=now - origin,
             search_s=search_end - origin, search_stop_s=now - origin, count=1,
             objective=objective, unused_s=max(0.0, search_end - now))
        return 0
    except (Exception, SystemExit) as error:
        _log("rejected", reason=str(error))
        return 1
