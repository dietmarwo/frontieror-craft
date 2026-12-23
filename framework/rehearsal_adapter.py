"""Opt-in wrapper for offline evaluation with an independently recomputed objective."""

import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile


PIN_FIELDS = ("checker", "adapter", "instance_schema", "solution_schema")
MAX_REPORT_BYTES = 1024**2
DEFAULT_TIMEOUT_SECONDS = 300


class Rejected(ValueError):
    """A stable rejection reason, safe to include in the rehearsal report."""


def _finite(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _float(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("nonfinite JSON number")
    return value


def _constant(_token):
    raise ValueError("nonfinite JSON constant")


def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate JSON key")
        result[name] = value
    return result


def _open_regular(path):
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with_fd = os.fdopen(fd, "rb")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        with_fd.close()
        raise ValueError("expected regular file")
    return with_fd


def _load(path, maximum=None, *, objective_key=None):
    with _open_regular(path) as stream:
        if maximum is None:
            with io.TextIOWrapper(stream, encoding="utf-8") as text:
                data = text.read()
        else:
            data = stream.read(maximum + 1)
    if maximum is not None and len(data) > maximum:
        raise ValueError("oversized JSON file")
    value = json.loads(data, object_pairs_hook=_unique_object,
                       parse_float=_float, parse_constant=_constant)
    # Avoid a distinct decimal claim being rounded into equality. Preserve
    # ordinary Python types for the adapter and avoid re-parsing instances.
    if (objective_key is not None and isinstance(value, dict)
            and type(value.get(objective_key)) is float):
        try:
            token = json.loads(data, parse_float=Decimal)[objective_key]
            if token != Decimal(str(value[objective_key])):
                raise ValueError("lossy objective token")
        except InvalidOperation as error:
            raise ValueError("invalid objective token") from error
    return value


def _hash(path, copy_to=None):
    digest = hashlib.sha256()
    with _open_regular(path) as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            digest.update(block)
            if copy_to is not None:
                copy_to.write(block)
    return digest.hexdigest()


def _config(path):
    try:
        config = _load(path, MAX_REPORT_BYTES)
        if (not isinstance(config, dict) or not set(PIN_FIELDS) <= config.keys()
                or config.keys() - {*PIN_FIELDS, "sidecars", "timeout_seconds", "statement_adapter"}):
            raise ValueError("invalid config fields")

        def pin(value):
            if (not isinstance(value, dict) or value.keys() != {"path", "sha256"}
                    or not isinstance(value["path"], str) or not value["path"]
                    or not isinstance(value["sha256"], str)
                    or not re.fullmatch(r"[0-9a-fA-F]{64}", value["sha256"])):
                raise ValueError("invalid pin")
            return path.parent / value["path"], value["sha256"].lower()

        sidecars = config.get("sidecars", [])
        if not isinstance(sidecars, list):
            raise ValueError("invalid sidecars")
        pins = {name: pin(config[name]) for name in PIN_FIELDS}
        if "statement_adapter" in config:
            pins["statement_adapter"] = pin(config["statement_adapter"])
            if pins["statement_adapter"][1] == pins["adapter"][1]:
                raise ValueError("the statement needs an independent implementation")
        pins.update((f"sidecar_{index}", pin(value)) for index, value in enumerate(sidecars))
        seconds = config.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
        if not _finite(seconds) or not 0 < seconds <= 86400:
            raise ValueError("invalid timeout")
        return pins, seconds
    except (OSError, ValueError, RecursionError) as error:
        raise Rejected("invalid_config") from error


def _verify(pins):
    for name, (path, expected) in pins.items():
        try:
            matches = _hash(path) == expected
        except (OSError, ValueError):
            matches = False
        if not matches:
            raise Rejected(f"{name}_pin_mismatch")


def _importable(entry):
    """Top-level names that a script directory on sys.path can supply to `import`."""
    if entry.is_dir():
        return any(os.path.lexists(os.path.join(entry.path, "__init__" + suffix))
                   for suffix in (".py", ".pyc", ".so"))
    return entry.name.endswith((".py", ".pyc", ".so"))


def _verify_checker_directory(pins):
    # The checker's directory is first on its sys.path, so an unpinned json.py
    # or similar file there would shadow the standard library unchecked.
    checker = pins["checker"][0]
    pinned = {os.path.realpath(path) for path, _ in pins.values()}
    try:
        entries = list(os.scandir(checker.parent))
    except OSError as error:
        raise Rejected("checker_directory_unreadable") from error
    for entry in entries:
        if entry.name == "__pycache__" or not _importable(entry):
            continue
        path = entry.path
        if entry.is_dir():
            path = os.path.join(path, "__init__.py")
        if os.path.realpath(path) not in pinned:
            raise Rejected("unpinned_checker_module")


def _snapshot(source, folder):
    folder.mkdir()
    snapshot = folder / source.name
    try:
        with snapshot.open("xb") as copied:
            expected = _hash(source, copied)
        snapshot.chmod(0o444)
    except (OSError, ValueError) as error:
        raise Rejected("input_snapshot_failed") from error
    return snapshot, expected


def _run(arguments, cwd, seconds, stage):
    env = {name: value for name, value in os.environ.items()
           if name in {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SYSTEMROOT"}}
    env.update(dict.fromkeys(("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
                              "BLIS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"), "1"))
    grouped = hasattr(os, "killpg")
    with subprocess.Popen(arguments, cwd=cwd, env=env, start_new_session=grouped,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as process:
        try:
            return process.wait(timeout=seconds)
        except subprocess.TimeoutExpired as error:
            raise Rejected(f"{stage}_timeout") from error
        finally:
            try:
                if grouped:
                    os.killpg(process.pid, signal.SIGKILL)
                elif process.poll() is None:
                    process.kill()
            except ProcessLookupError:
                pass


def _read_report(path, stage):
    try:
        report = _load(path, MAX_REPORT_BYTES, objective_key="computed_objective_value")
    except (OSError, ValueError, RecursionError) as error:
        raise Rejected(f"invalid_{stage}_report") from error
    if not isinstance(report, dict) or type(report.get("feasible")) is not bool:
        raise Rejected(f"invalid_{stage}_report")
    return report


def _write_report(path, report):
    # Publishing a fresh file avoids clobbering inputs and exposes only complete JSON.
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".rehearsal-report-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, allow_nan=False)
            stream.write("\n")
        os.link(name, path)
    finally:
        os.unlink(name)


def _recompute(adapter, expected, instance_path, solution_path, result_path):
    """Run inside the disposable adapter interpreter."""
    try:
        instance = _load(instance_path)
        solution = _load(solution_path, objective_key="objective_value")
    except (OSError, ValueError, RecursionError, MemoryError):
        report = {"feasible": False, "reason": "invalid_input_json"}
    else:
        if not isinstance(instance, dict) or not isinstance(solution, dict):
            report = {"feasible": False, "reason": "invalid_input_json"}
        else:
            claim = solution.pop("objective_value", None)
            report = _objective_report(adapter, expected, instance, solution, claim)
    _write_report(result_path, report)


def _agree(first, second):
    """Compare two implementations. Another order of summation changes the last bits of a float."""
    if type(first) is int and type(second) is int:
        return first == second
    try:
        return math.isclose(first, second, rel_tol=1e-11, abs_tol=1e-9)
    except OverflowError:  # An integer beyond the range of a float.
        return False


def _objective_report(adapter, expected, instance, solution, claim):
    if not _finite(claim):
        return {"feasible": False, "reason": "invalid_claim"}
    try:
        with _open_regular(adapter) as stream:
            source = stream.read()
        if hashlib.sha256(source).hexdigest() != expected:
            return {"feasible": False, "reason": "adapter_pin_mismatch"}
        namespace = {"__file__": str(adapter), "__name__": "_rehearsal_objective"}
        exec(compile(source, str(adapter), "exec"), namespace)
        objective = namespace["recompute"](instance, solution)
    except Exception:
        return {"feasible": False, "reason": "recomputation_failed"}
    if not _finite(objective):
        return {"feasible": False, "reason": "invalid_independent_objective"}
    if objective != claim:
        # JSON cannot carry integers of thousands of digits.
        shown = {"recomputed_value": objective} if abs(objective) <= sys.float_info.max else {}
        return {"feasible": False, "reason": "independent_objective_mismatch", **shown}
    return {"feasible": True, "computed_objective_value": objective}


def _evaluate(config_path, instance_path, solution_path):
    native = None
    corroboration = {}
    try:
        pins, seconds = _config(config_path)
        _verify(pins)
        with tempfile.TemporaryDirectory(prefix="rehearsal-adapter-") as directory:
            work = Path(directory)
            inputs = {
                "instance": _snapshot(instance_path, work / "instance"),
                "solution": _snapshot(solution_path, work / "solution"),
            }
            instance = inputs["instance"][0]
            solution = inputs["solution"][0]
            native_path = work / "native.json"
            checker = pins["checker"][0]
            _verify(pins)
            _verify_checker_directory(pins)
            status = _run([sys.executable, "-E", "-s", "-B", checker, "--instance_path",
                           instance, "--solution_path", solution, "--result_path", native_path],
                          checker.parent, seconds, "checker")
            _verify(pins)
            _verify(inputs)
            native = _read_report(native_path, "checker")
            if not native["feasible"]:
                return native
            if status != 0:
                raise Rejected("checker_failed")

            def calculate(stage):
                adapter, expected = pins[stage]
                path = work / (stage + ".json")
                status = _run([sys.executable, "-I", "-B", Path(__file__).resolve(), "--_recompute",
                               adapter, expected, instance, solution, path], adapter.parent, seconds, stage)
                _verify(pins)
                _verify(inputs)
                if status != 0:
                    raise Rejected(f"{stage}_failed")
                report = _read_report(path, stage)
                path.unlink()  # The second implementation must not find the first result.
                return report

            def compare(objective):
                """Report the objective of the statement beside the primary one."""
                stated = calculate("statement_adapter")
                # A difference from the claim is expected here. Only the two implementations are compared.
                if not stated["feasible"] and stated.get("reason") != "independent_objective_mismatch":
                    raise Rejected("statement_recomputation_failed")
                value = stated.get("computed_objective_value" if stated["feasible"] else "recomputed_value")
                if not _finite(value):
                    raise Rejected("statement_recomputation_failed")
                digest = pins["statement_adapter"][1]
                if _agree(objective, value):
                    return {"statement_check": {"objective": value, "sha256": digest}}
                return {"objective_disagreement": {"primary": objective, "statement": value,
                                                   "adapter_sha256": pins["adapter"][1],
                                                   "statement_adapter_sha256": digest}}

            independent = calculate("adapter")
            if not independent["feasible"]:
                recomputed = independent.get("recomputed_value")
                if "statement_adapter" in pins and _finite(recomputed):
                    # The solver may have followed the statement, so show both definitions.
                    try:
                        corroboration = compare(recomputed)
                    except Rejected as error:
                        corroboration = {"statement_error": str(error)}
                raise Rejected(independent["reason"])
            objective = independent.get("computed_objective_value")
            if not _finite(objective):
                raise Rejected("invalid_independent_objective")
            if "computed_objective_value" in native:
                published = native["computed_objective_value"]
                if not _finite(published) or published != objective:
                    raise Rejected("checker_objective_mismatch")
            if "statement_adapter" in pins:
                corroboration = compare(objective)
                if "objective_disagreement" in corroboration:
                    raise Rejected("statement_objective_mismatch")
            return {**native, **corroboration, "computed_objective_value": objective, "rehearsal_only": True,
                    "checked_sha256": {name: pin[1] for name, pin in inputs.items()},
                    "native_report": native}
    except (Rejected, OSError) as error:
        reason = str(error) if isinstance(error, Rejected) else "evaluation_io_error"
        report = {"feasible": False, "reason": reason, "rehearsal_only": True, **corroboration}
        if native is not None:
            report["native_report"] = native
        return report


def evaluate(config_path, instance_path, solution_path, report_path):
    """Write a fresh report. Return 0 for acceptance, 1 for rejection, or 2 for output errors."""
    report_path = Path(report_path).absolute()
    if os.path.lexists(report_path) or not report_path.parent.is_dir():
        return 2
    report = _evaluate(*(Path(path).absolute()
                         for path in (config_path, instance_path, solution_path)))
    try:
        _write_report(report_path, report)
    except OSError:
        return 2
    return 0 if report["feasible"] is True else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("instance", type=Path)
    parser.add_argument("solution", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    status = evaluate(args.config, args.instance, args.solution, args.report)
    if status == 2:
        print("Unable to create a fresh rehearsal report at the requested path.", file=sys.stderr)
    return status


if __name__ == "__main__":
    if len(sys.argv) == 7 and sys.argv[1] == "--_recompute":
        adapter_path, expected_hash, instance_file, solution_file, result_file = sys.argv[2:]
        _recompute(Path(adapter_path), expected_hash, Path(instance_file), Path(solution_file),
                   Path(result_file))
    else:
        raise SystemExit(main())
