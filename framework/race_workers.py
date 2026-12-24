"""Run offline race trials on disjoint sets of Linux logical CPUs."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import math
import os
from pathlib import Path
from queue import SimpleQueue
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import flow
import round as round_workflow
import stage1
from supervisor import elapsed_targets


MIB = 1024 * 1024
MEMORY_RESERVE = 256 * MIB
WORKER_SCRIPT = Path(__file__).resolve()
# The machine refused a trial with one of these errors. It says nothing about the solver.
NOT_STARTED = ("insufficient available memory", "assigned CPUs are unavailable", "trial setup failed")
THREAD_POOLS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
                "BLIS_NUM_THREADS", "GOTO_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "RAYON_NUM_THREADS")


def not_started(result):
    return str(result.get("error", "")).startswith(NOT_STARTED)


def runtime_error(result, limit):
    """Evaluate the process-exit reserve and any reported supervisor milestones."""
    soft, hard = elapsed_targets(limit)
    elapsed = result.get('elapsed_s')
    if type(elapsed) not in (float, int) or not math.isfinite(elapsed) or not 0 <= elapsed < hard:
        return f'Process exit missed the absolute {hard:g}s deadline or was unmeasured'
    runtime = result.get('runtime')
    if 'runtime' not in result:
        # A frozen standalone solver may have no supervisor timing output.
        # Its clean subprocess exit is still timed by the harness.
        return None
    if not isinstance(runtime, dict) or runtime.get('safe') is not True:
        reason = runtime.get('reason') if isinstance(runtime, dict) else None
        return f'Unsafe supervisor runtime ({reason or "invalid timing evidence"})'
    keys = ('first_s', 'last_s', 'search_stop_s', 'exit_s')
    times = [runtime.get(key) for key in keys]
    if any(type(t) not in (int, float) or not math.isfinite(t) for t in times):
        return 'Incomplete supervisor milestones'
    first, last, stop, exit_time = times
    if not 0 <= first <= last <= stop <= exit_time or stop > soft or exit_time >= hard:
        return 'Supervisor milestones breached the calibrated deadlines'
    return None


def _available_memory():
    fields = Path("/proc/meminfo").read_text().splitlines()
    available = next(int(line.split()[1]) * 1024 for line in fields if line.startswith("MemAvailable:"))
    # The host's MemAvailable can exceed the job's cgroup limit.
    group = next((line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines()
                  if line.startswith("0::")), "/")
    root = Path("/sys/fs/cgroup")
    leaf = root / group.lstrip("/")
    for path in (leaf, *leaf.parents):
        if not path.is_relative_to(root):
            break
        try:
            limit = (path / "memory.max").read_text().strip()
            if limit != "max":
                available = min(available, int(limit) - int((path / "memory.current").read_text()))
        except (OSError, ValueError):
            continue
    return max(0, available)


def _failure(cpus, error, elapsed_s=None, peak_process_kib=None, independent_checker=False, log="",
             solver_log=None):
    extra = {} if solver_log is None else {"solver_log": solver_log}
    return dict(**extra, ok=False, error=error, cpus=list(cpus), elapsed_s=elapsed_s,
                peak_process_kib=peak_process_kib, independent_checker=independent_checker, log=log)


def _launch(job, cpus, search_threads=None, *, acceptance_lock=None, on_launch=None):
    provenance = {}
    ran = False
    try:
        slug, limit = job["slug"], job["limit"]
        flow.check(flow.plain_name(slug), "invalid job slug")
        flow.check(type(limit) in (float, int) and math.isfinite(limit) and limit > 0, "invalid job limit")
        paths = {name: Path(job[name]) for name in ("solver", "instance", "checker")}
        for name, path in paths.items():
            flow.check(path.is_absolute() and path.is_file(), f"missing or non-absolute {name} file")
        flow.check(paths["instance"].name != paths["checker"].name, "instance and checker filenames collide")
        with tempfile.TemporaryDirectory(prefix="race-") as folder:
            work = Path(folder)
            inputs = work / "inputs" / slug
            algorithm = work / "algorithms" / slug
            inputs.mkdir(parents=True)
            algorithm.mkdir(parents=True)
            shutil.copyfile(paths["solver"], algorithm / "solve.py")
            for name in ("instance", "checker"):
                shutil.copyfile(paths[name], inputs / paths[name].name)
            env = flow.child_env()
            env.update({name: str(search_threads or len(cpus)) for name in THREAD_POOLS})
            env["OMP_MAX_ACTIVE_LEVELS"] = "1"
            env["TMPDIR"] = folder
            env["FLOW_PASS_ENV"] = ",".join((os.environ.get("FLOW_PASS_ENV", ""),
                                             "VECLIB_MAXIMUM_THREADS", "OMP_MAX_ACTIVE_LEVELS"))
            if "study_seed" in job:
                # The worker forwards these two values only for an offline study job.
                env["FRONTIEROR_STUDY_SEED"] = str(job["study_seed"])
                env["FRONTIEROR_STUDY_BUDGET"] = str(job["study_budget"])
                env["FLOW_PASS_ENV"] += ",FRONTIEROR_STUDY_SEED,FRONTIEROR_STUDY_BUDGET"
            command = [sys.executable, "-B", str(WORKER_SCRIPT), str(work), slug, paths["instance"].name,
                       str(limit), paths["checker"].name, *map(str, cpus)]
            if acceptance_lock is not None:
                command.append("--record-affinity")
                provenance["worker_command"] = command
                on_launch(command)
            run = subprocess.run(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, errors="replace",
                                 pass_fds=() if acceptance_lock is None else (acceptance_lock,))
            ran = True
            if acceptance_lock is not None:
                provenance["worker_returncode"] = run.returncode
            if run.returncode:
                return _failure(cpus, f"trial worker exit code {run.returncode}",
                                log=run.stderr.strip()[-flow.DIAGNOSTIC_CHARS:]) | provenance
            try:
                result = json.loads(run.stdout)
                flow.check(isinstance(result, dict), "expected one JSON object")
            except (ValueError, RecursionError) as error:
                # The trial ran, so this is no problem of its setup.
                return _failure(cpus, f"trial result unreadable: {error}",
                                log=run.stderr.strip()[-flow.DIAGNOSTIC_CHARS:]) | provenance
            result["cpus"] = list(cpus)
            return result | provenance
    except (KeyError, OSError, ValueError, TypeError, OverflowError, RecursionError) as error:
        # A solver can break the cleanup of its folder. Such a trial ran, so it must not get another chance.
        return _failure(cpus, f"trial {'cleanup' if ran else 'setup'} failed: {error}") | provenance


def run_quiet_job(job, cpus, job_mib, acceptance_lock, on_launch):
    """Invoke the regular isolated worker on these exact CPUs under the panel lock."""
    if not set(cpus) <= os.sched_getaffinity(0):
        return _failure(cpus, "assigned CPUs are unavailable")
    if _available_memory() < MEMORY_RESERVE + job_mib * MIB:
        return _failure(cpus, "insufficient available memory for a trial")
    return _launch(job, cpus, acceptance_lock=acceptance_lock, on_launch=on_launch)


def run_jobs(jobs, threads=8, job_mib=1024, *, cpus_per_job=2, single_search_thread=False,
             capacity=8):
    """Yield each original job and verdict as trials complete.

    The capacity limit defaults to eight logical CPUs. Allowed CPU affinity,
    the requested thread budget, and available memory can reduce concurrency.
    """
    flow.check(type(cpus_per_job) is int and cpus_per_job in (1, 2), "cpus_per_job must be one or two")
    flow.check(type(single_search_thread) is bool, "single_search_thread must be a boolean")
    flow.check(type(threads) is int and threads >= cpus_per_job, "threads must cover at least one trial")
    flow.check(type(job_mib) is int and job_mib > 0, "job_mib must be a positive integer")
    flow.check(type(capacity) is int and capacity >= cpus_per_job, "capacity must cover at least one trial")
    flow.check(hasattr(os, "sched_getaffinity"), "race workers require Linux CPU affinity")
    cpus = sorted(os.sched_getaffinity(0))[:min(capacity, threads)]
    idle = [tuple(cpus[i:i + cpus_per_job]) for i in range(0, len(cpus) - cpus_per_job + 1, cpus_per_job)]
    flow.check(idle, "race workers require enough available CPUs for one trial")
    remaining = iter(jobs)
    pending = next(remaining, None)
    active = 0
    completed = SimpleQueue()
    with ThreadPoolExecutor(max_workers=len(idle)) as pool:
        while pending is not None or active:
            while pending is not None and idle:
                needed = MEMORY_RESERVE + (active + 1) * job_mib * MIB
                if _available_memory() < needed:
                    break
                slot = idle.pop(0)
                submitted = pool.submit(_launch, pending, slot, 1 if single_search_thread else None)
                submitted.add_done_callback(lambda result, job=pending, cpus=slot: completed.put((job, cpus, result)))
                active += 1
                pending = next(remaining, None)
            if not active:
                while pending is not None:
                    yield pending, _failure([], "insufficient available memory for a trial")
                    pending = next(remaining, None)
                return
            job, slot, future = completed.get()
            active -= 1
            idle.append(slot)
            yield job, future.result()


def _adopt_orphans():
    # Different process sessions are common in assembled solvers. Adoption
    # catches these descendants after the direct subprocess has exited.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # Linux PR_SET_CHILD_SUBREAPER
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _children():
    pid = os.getpid()
    try:
        return [int(child) for child in Path(f"/proc/self/task/{pid}/children").read_text().split()]
    except FileNotFoundError:
        # Some procfs implementations omit task/<tid>/children.
        children = []
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit():
                try:
                    fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
                    if int(fields[1]) == pid:
                        children.append(int(entry.name))
                except (OSError, ValueError, IndexError):
                    continue
        return children


def _reap_orphans():
    stray = False
    while True:
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            return stray
        for child in _children():
            try:
                os.kill(child, signal.SIGKILL)
            except ProcessLookupError:
                continue
            stray = True
        time.sleep(0.002)


def _worker(work, slug, instance, limit, checker, cpus, invocations=None):
    diagnostics = dict(elapsed_s=None, peak_process_kib=None, independent_checker=False, log="")
    try:
        os.sched_setaffinity(0, cpus)
        _adopt_orphans()
        original = work / "inputs" / slug / instance
        original_hash = flow.sha(original)
        copies = (work / "algorithms" / slug / "solve.py", original.with_name(checker))
        pins = {path: flow.sha(path) for path in copies}
        study_job = "FRONTIEROR_STUDY_SEED" in os.environ

        def verify_sources():
            flow.check(flow.sha(original) == original_hash, "modified input")
            for path, expected in pins.items():
                flow.check(not path.is_symlink() and flow.sha(path) == expected,
                           f"modified trial source: {path.name}")
        run_limited, read = flow.run_limited, flow.read

        def checked_run(command, cwd, seconds, label):
            checking = label.endswith(" checker")
            if checking:
                verify_sources()
            start = time.monotonic()
            elapsed, log = None, ""
            if invocations is not None:
                invocations.append(dict(role="checker" if checking else "solver",
                                        command=list(map(str, command))))
            try:
                elapsed, log, stray = run_limited(command, cwd, seconds, label)
            except (ValueError, OSError) as error:
                elapsed = time.monotonic() - start
                log = str(error).partition("\n")[2]
                raise
            finally:
                orphaned = _reap_orphans()
                if not checking:
                    if study_job:
                        diagnostics["solver_log"] = log[-flow.DIAGNOSTIC_CHARS:] if log else ""
                    diagnostics["elapsed_s"] = elapsed
                    diagnostics["peak_process_kib"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss or None
                if log:
                    diagnostics["log"] = (diagnostics["log"] + "\n" + log).strip()[-flow.DIAGNOSTIC_CHARS:]
            flow.check(not (stray or orphaned), f"{label}: orphaned processes")
            return elapsed, log, stray

        def checked_read(path):
            flow.check(path.is_file() and not path.is_symlink(), f"missing or invalid {path.name}")
            flow.check(path.stat().st_size <= flow.MAX_OUTPUT_BYTES, f"oversized {path.name}")
            value = read(path)
            flow.check(isinstance(value, dict), f"invalid {path.name}")
            return value

        # These overrides are scoped to this disposable worker interpreter.
        flow.run_limited, flow.read = checked_run, checked_read
        result = round_workflow.case(work, slug, instance, limit, checker)
        verify_sources()
        if study_job:
            result["solver_log"] = diagnostics.get("solver_log", "")
        return {**result, "ok": True, "log": diagnostics["log"],
                "peak_process_kib": max(result["peak_process_kib"] or 0, diagnostics["peak_process_kib"] or 0) or None}
    except (KeyError, OSError, ValueError, TypeError, OverflowError) as error:
        message = str(error).split("\n", 1)[0][:flow.DIAGNOSTIC_CHARS]
        if isinstance(error, stage1.CheckerIssue):
            diagnostics["independent_checker"] = error.code != "malformed-report"
            warning = {"checker_warning": error.warning} if error.warning else {}
            return dict(_failure(cpus, message, **diagnostics), checker_status=error.code, **warning)
        return _failure(cpus, message, **diagnostics)


if __name__ == "__main__":
    directory, slug, instance, limit, checker, *cpus = sys.argv[1:]
    record_affinity = cpus[-1:] == ["--record-affinity"]
    if record_affinity:
        cpus.pop()
    invocations = [] if record_affinity else None
    verdict = _worker(Path(directory), slug, instance, float(limit), checker, [int(cpu) for cpu in cpus], invocations)
    if record_affinity:
        verdict["observed_affinity"] = sorted(os.sched_getaffinity(0))
        verdict["invocations"] = invocations
    print(json.dumps(verdict, allow_nan=False))
