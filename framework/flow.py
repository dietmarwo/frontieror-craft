"""Portable, offline model exchange and reproducible Python submission builder.

The operator carries files between a model and this runner. Every request and
response is hashed, so a solver that reaches the archive is the one that was
recorded and tested. See README.md for the workflow.

The runner is not a sandbox. It limits wall-clock time, withholds most
environment variables and stops leftover processes. It does not restrict
network, memory, CPU or file access.
"""
import argparse
import ast
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath

import capabilities
import stage1

ROOT = Path(__file__).resolve().parents[1]

PROMPT_VERSION = 'practice-1'
PROMPT = ('Generate a complete Python solve.py using only the listed environment. Respect the supplied '
          'contracts and limit, include all I/O, and derive every decision from the input. Prefer a '
          'verified incumbent. No network, embedded answers or checker calls.')
RUNTIME = 'python-3.12, numpy and scipy, no extra packages'

MAX_SOURCE_BYTES = 256_000_000
MAX_ENTRIES = 10_000
MAX_ARCHIVE_BYTES = 3_800_000
MAX_OUTPUT_BYTES = 16_000_000
CHECKER_SECONDS = 60
DIAGNOSTIC_CHARS = 2_000
COMPRESS_LEVEL = 9

# Solvers and checkers see only these variables, any *_NUM_THREADS variable and
# the names listed in FLOW_PASS_ENV. Tokens in the operator's shell stay out.
PASS_ENV = ('PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ', 'TMPDIR', 'TEMP', 'TMP',
            'SYSTEMROOT', 'LD_LIBRARY_PATH', 'VIRTUAL_ENV', 'CONDA_PREFIX', 'PYTHONPATH', 'PYTHONHASHSEED')
MANIFEST_DIRS = ('framework', 'tests', 'inputs', 'exchange', 'history', 'results')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def save(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n')


def read(path):
    return json.loads(Path(path).read_bytes())


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def inventory(base):
    return {p.relative_to(base).as_posix(): sha(p) for p in sorted(base.rglob('*'))
            if p.is_file() and '__pycache__' not in p.parts}


def plain_name(name):
    """True for a bare filename, so a task cannot point outside its own folder."""
    return (isinstance(name, str) and name not in ('', '.', '..')
            and not any(c in name for c in '/\\\0') and name == Path(name).name)


LARGE_SHORT_BYTES = 380_000_000
LARGE_SHORT_NOTICE = (
    " A 10 s input is at least 380 MB. Request a separately qualified streaming or bounded-sample"
    " floor before promotion. The standard wrapper decodes the entire JSON before floor(instance)."
    " Avoid additional whole-input copies and use only a bounded sample for construction where valid."
    " Check every original constraint, including unsampled obligations, and the full objective."
    " If decoding alone misses 5 s, report the standard path ineligible. Do not bypass the checker."
)


def large_short_input(base, task):
    """Measure real on-disk bytes, including whitespace. No claim about smaller or hidden files."""
    sizes = ((base / name).stat().st_size for name in task["instances"]
             if task.get("limits", {}).get(name, task["seconds"]) == 10 and plain_name(name))
    largest = max(sizes, default=0)
    return largest if largest >= LARGE_SHORT_BYTES else None


# Floor trial and full trial rules. Reading a large file takes time that no solver can save,
# so the floor time grows with the bytes on disk and very large inputs skip the extra 10 s trial.
FLOOR_FREE_BYTES = 10_000_000
FLOOR_STEP_BYTES = 1_000_000
FLOOR_STEPS_PER_SECOND = 20
SINGLE_TRIAL_BYTES = 100_000_000


def floor_seconds(limit, size):
    """Seconds that a request allows for the floor: 0.05 s more per further MB above 10 MB, at most half the limit."""
    base = min(1, .1 * limit)
    steps = max(0, size - FLOOR_FREE_BYTES) // FLOOR_STEP_BYTES
    if not steps:
        return base
    return min(.5 * limit, (base * FLOOR_STEPS_PER_SECOND + steps) / FLOOR_STEPS_PER_SECOND)


def floor_trial_seconds(limit, size):
    """Seconds after which the floor trial fails: a tenth of the limit, at most 5 s, or the requested time if longer.

    Requests ask for floor_seconds. The trial also pays for process starts and up to two runs of the
    published checker. On a 2.3 MB instance with a slow checker that alone took more than one second,
    so no floor could pass although the official limit was 60 s. At 10 s both values agree.
    """
    return max(floor_seconds(limit, size), min(5, .1 * limit))


def trial_limits(limit, size):
    """Limits of the full trials: the official one and, below 100 MB, also 10 s."""
    return [limit] if size >= SINGLE_TRIAL_BYTES else sorted({10, limit})


def input_sizes(base, task):
    """Bytes on disk per instance. A missing file keeps the small-input rules and fails its own trial."""
    names = task.get("instances")
    return {name: (base / name).stat().st_size for name in (names if isinstance(names, list) else ())
            if plain_name(name) and (base / name).is_file()}


def floor_budgets(base, task):
    """Sorted [official limit, floor seconds] pairs, or None while every instance keeps the small-input rule."""
    sizes = input_sizes(base, task)
    pairs, changed = set(), False
    for name in task["instances"]:
        limit = task.get("limits", {}).get(name, task["seconds"])
        seconds = floor_seconds(limit, sizes.get(name, 0))
        changed = changed or seconds != floor_seconds(limit, 0)
        pairs.add((limit, seconds))
    return [list(pair) for pair in sorted(pairs)] if changed else None


def floor_notice(budgets):
    """Tell the model the floor time which the trial enforces, in place of the small-input rule."""
    times = {}
    for limit, seconds in budgets:
        times.setdefault(limit, []).append(seconds)
    listed = "; ".join(
        f"{' to '.join(f'{s:g}' for s in sorted({min(v), max(v)}))} s at the {limit:g} s limit"
        for limit, v in times.items())
    return (" Large inputs change the floor time. floor must publish a feasible answer within these seconds,"
            f" where a range means more time for a larger file: {listed}. They include process startup,"
            " reading and decoding the input file and validating the answer.")


# One Markdown fence around the whole reply, as chat interfaces often add.
FENCED_REPLY = re.compile(r"\s*(?:\ufeff\s*)?```[ \t]*(?i:python3?|py)?\s*\n(.*?)\r?\n```\s*", re.S)


def unfence(text):
    """Return the module inside a single surrounding fence, else the text unchanged. No guessing."""
    fenced = FENCED_REPLY.fullmatch(text)
    if not fenced:
        return text
    module = fenced.group(1)
    # A further fence line means several blocks, unless it sits inside a string of one valid module.
    if re.search(r"^[ \t]*```", module, re.M):
        try:
            ast.parse(module)
        except (SyntaxError, ValueError):
            return text
    return module


def stage1_floor_only(task):
    """An explicit task policy for submissions with a published feasibility checker."""
    enabled = task.get("stage1_floor_only", False)
    check(type(enabled) is bool, "stage1_floor_only must be a boolean")
    if enabled:
        check(plain_name(task.get("checker")) and task.get("checker_mode") != "local-independent",
              "Stage 1 floor-only requires a published independent checker")
    return enabled


def validate_task(slot, task):
    check(isinstance(slot, str) and slot.isidentifier(), 'invalid slug')
    check(isinstance(task, dict) and task.get('slug') == slot, 'invalid slug')
    names = task.get('instances')
    check(isinstance(names, list) and names, 'a task needs at least one instance')
    check(all(map(plain_name, names)) and plain_name(task.get('checker')), 'instances and checker must be plain filenames')
    check(len({Path(n).stem for n in names}) == len(names), 'instance names must differ before the extension')
    limit = task.get('seconds')
    check(isinstance(limit, (int, float)) and not isinstance(limit, bool) and math.isfinite(limit) and limit > 0,
          'seconds must be a positive number')


def prepare(root, slot):
    check(isinstance(slot, str) and slot.isidentifier(), 'invalid slug')
    src = root / 'inputs' / slot
    check((src / 'task.json').is_file(), 'missing task.json')
    task = read(src / 'task.json')
    validate_task(slot, task)
    check(not stage1_floor_only(task), "Use the supervised round workflow for Stage 1 floor-only")
    for item in task['instances'] + [task['checker']]:
        check((src / item).is_file(), 'missing ' + item)
    payload = dict(version=1, task=task, files=inventory(src), prompt_version=PROMPT_VERSION,
                   prompt=PROMPT, runtime=RUNTIME)
    payload['request_id'] = digest(payload)
    folder = root / 'exchange' / slot
    check(not (folder / 'request.json').exists(), 'use a fresh run directory')
    save(folder / 'request.json', payload)
    return payload['request_id']


def request(root, slot):
    check(isinstance(slot, str) and slot.isidentifier(), 'invalid slug')
    path = root / 'exchange' / slot / 'request.json'
    check(path.is_file(), 'no request for ' + slot)
    q = read(path)
    check(isinstance(q, dict) and 'request_id' in q, 'modified request')
    token = q.pop('request_id')
    check(token == digest(q), 'modified request')
    validate_task(slot, q.get('task'))
    check(not stage1_floor_only(q['task']), "Use the supervised round workflow for Stage 1 floor-only")
    check(q.get('files') == inventory(root / 'inputs' / slot), 'changed inputs')
    return token, q['task']


def record(root, slot, token, model='unspecified'):
    """Bind solve.py to its request. The model label is the operator's note, not proof of authorship."""
    folder = root / 'exchange' / slot
    check(not (folder / 'response.json').exists(), 'already recorded')
    check(token == request(root, slot)[0], 'stale response')
    solver = folder / 'solve.py'
    check(solver.is_file(), 'missing solve.py')
    try:
        source = solver.read_bytes()
        compile(source, str(solver), 'exec')
    except (SyntaxError, ValueError) as error:
        raise ValueError(f'solve.py does not compile: {error}') from None
    capabilities.check_solver(ast.parse(source, filename=str(solver)))
    save(folder / 'response.json', dict(request_id=token, sha256=sha(solver), model=model, source='solve.py'))


def approved(root, slot):
    token, task = request(root, slot)
    folder = root / 'exchange' / slot
    check((folder / 'response.json').is_file() and (folder / 'solve.py').is_file(), 'no recorded response for ' + slot)
    response = read(folder / 'response.json')
    check(token == response.get('request_id') and sha(folder / 'solve.py') == response.get('sha256'),
          'stale or edited solver')
    return folder / 'solve.py', task


def revise(root, slot, feedback, runtime=None):
    """Archive the current exchange and open a new request that carries the feedback."""
    old, _ = approved(root, slot)
    folder = old.parent
    q = read(folder / 'request.json')
    # Request ids form a chain, so they are unique. A solver hash is not: the
    # same solver can be recorded again after a failed revision.
    log = root / 'history' / slot / q['request_id']
    check(not log.exists(), 'history entry exists')
    log.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(folder, log)
    q['previous_request'] = q.pop('request_id')
    q['previous_solver'] = sha(old)
    q['feedback'] = feedback
    if runtime is not None:
        q['runtime'] = runtime
    q['request_id'] = digest(q)
    (folder / 'response.json').unlink()
    old.unlink()
    save(folder / 'request.json', q)
    return q['request_id']


def contents(zpath):
    """A digest of entry names and uncompressed bytes. Unlike the ZIP hash it does not depend on the zlib build."""
    with zipfile.ZipFile(zpath) as z:
        return digest([[name, hashlib.sha256(z.read(name)).hexdigest()] for name in z.namelist()])


def bundle(root, target):
    check((root / 'inputs').is_dir(), 'no tasks')
    slots = sorted(f.name for f in (root / 'inputs').iterdir() if f.is_dir())
    check(bool(slots), 'no tasks')
    files = {s: approved(root, s)[0].read_bytes() for s in slots}
    check(sum(map(len, files.values())) < MAX_SOURCE_BYTES and len(files) <= MAX_ENTRIES, 'too many entries or too large')
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, 'w') as z:
        for s, data in files.items():
            # Fixed metadata. The default timestamp is 1980-01-01.
            info = zipfile.ZipInfo(s + '/solve.py')
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=COMPRESS_LEVEL)
    check(target.stat().st_size <= MAX_ARCHIVE_BYTES, 'upload size')
    return slots


def child_env():
    extra = [name.strip() for name in os.environ.get('FLOW_PASS_ENV', '').split(',')]
    env = {k: v for k, v in os.environ.items() if k in PASS_ENV or k in extra or k.endswith('_NUM_THREADS')}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    return env


def group_size(pgid):
    """Count live processes in a group. None where /proc is unavailable."""
    try:
        entries = [e for e in os.listdir('/proc') if e.isdigit()]
    except OSError:
        return None
    count = 0
    for entry in entries:
        try:
            # The command name may hold spaces and brackets. Fields follow the last ')'.
            fields = Path('/proc', entry, 'stat').read_text().rsplit(')', 1)[1].split()
        except (OSError, IndexError):
            continue
        if fields[0] != 'Z' and int(fields[2]) == pgid:
            count += 1
    return count


GENERATED_FRAME = re.compile(r'^  File "<generated solver>", line (\d+), in ', re.M)
RAISED = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]{0,60})(?::|$)")


def solver_exception(log):
    """Name the last uncaught exception of the generated module and its line, never its text.

    The text can quote instance values, which a repair request must not repeat.
    """
    start = log.rfind("Traceback (most recent call last):")
    trace = log[start:] if start >= 0 else ""
    frames = GENERATED_FRAME.findall(trace)
    # The first line without indentation holds the type. Later lines belong to the message.
    raised = RAISED.match(next((line for line in trace.splitlines()[1:] if line and line[0] != " "), ""))
    return f"; solver raised {raised.group(1)} at module line {frames[-1]}" if frames and raised else ""


UNANSWERED = ", stopped before a first checked answer"


def unanswered(log):
    """Tell a solver that was stopped without any published answer from one that failed by itself."""
    events = {}
    for line in log.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and isinstance(item.get("event"), str):
            events[item["event"]] = item
    # Only the supervisor's own stop event has the field published.
    stopped = any(events.get(name, {}).get("published") is False for name in ("reserve_floor", "deadline"))
    return UNANSWERED if stopped and "no_valid_incumbent" in events and "memory" not in events else ""


class ProcessExit(ValueError):
    """A completed command returned a nonzero exit code within its deadline."""
    def __init__(self, label, code, tail, stray):
        self.code = code
        self.stray = stray
        super().__init__(f"{label}: exit code {code}{unanswered(tail or '')}{solver_exception(tail or '')}"
                         + (f"\n{tail}" if tail else ""))


def run_limited(args, cwd, seconds, label):
    """Run a command in its own process group and return (wall seconds, stderr tail, stray processes).

    The limit applies to the command itself. Whatever it started is stopped
    when it exits or when the limit passes, so workers cannot outlive a test.
    """
    grouped = hasattr(os, 'killpg')
    late = threading.Event()

    def stop(proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL) if grouped else proc.kill()
        except (ProcessLookupError, PermissionError):
            pass

    def expire(proc):
        late.set()
        stop(proc)

    with tempfile.TemporaryFile() as err:
        start = time.monotonic()
        proc = subprocess.Popen([str(a) for a in args], cwd=cwd, env=child_env(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=err, start_new_session=grouped)
        # A timer and a blocking wait time the exit exactly. Polling would add up to 50 ms.
        timer = threading.Timer(seconds, expire, [proc])
        timer.start()
        try:
            code = proc.wait()
        finally:
            timer.cancel()
        elapsed = time.monotonic() - start
        stray = (group_size(proc.pid) or 0) if grouped and not late.is_set() else 0
        stop(proc)
        err.seek(max(0, err.seek(0, os.SEEK_END) - 4 * DIAGNOSTIC_CHARS))
        tail = err.read().decode(errors='replace').strip()[-DIAGNOSTIC_CHARS:]
    check(not late.is_set(), f'{label}: timeout after {seconds} s' + (f'\n{tail}' if tail else ''))
    if code:
        raise ProcessExit(label, code, tail, stray)
    return elapsed, tail, stray


VALIDATOR_ENFORCEMENT = "linux-rlimit-as-and-sampled-group-rss"

# Install inherited hard limits in a fresh interpreter before any validator code.
_VALIDATOR_LIMITS = """
import os
import resource
import sys

try:
    memory, file_size = map(int, sys.argv[1:3])
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_FSIZE, (file_size, file_size))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.execv(sys.executable, [sys.executable, *sys.argv[3:]])
except (ValueError, OSError) as error:
    sys.stderr.write(str(error))
    sys.exit(125)
"""


def _group_memory(pgid):
    """Sample live process-group membership and summed RSS in bytes."""
    count, resident = 0, 0
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / "stat").read_text(errors="replace").rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if fields[0] not in ("Z", "X") and int(fields[2]) == pgid:
            count += 1
            resident += max(0, int(fields[21])) * os.sysconf("SC_PAGE_SIZE")
    return count, resident


def run_validator(args, cwd, policy):
    """Enforce inherited per-process limits and monitor aggregate group RSS."""
    start = time.monotonic()
    result = {"enforcement": "unavailable", "peak_group_rss_bytes": None,
              "exit_reason": "enforcement unavailable", "exit_code": None,
              "cleanup_complete": None, "diagnostic": ""}
    proc = None
    try:
        if (sys.platform != "linux" or not hasattr(os, "killpg")
                or policy.get("enforcement") != VALIDATOR_ENFORCEMENT):
            return result
        import resource

        if not all(hasattr(resource, key) for key in ("RLIMIT_AS", "RLIMIT_FSIZE", "RLIMIT_CORE")):
            return result
        if _group_memory(os.getpgrp())[0] < 1:
            return result
        cap = policy["memory_bytes"]
        command = [sys.executable, "-B", "-c", _VALIDATOR_LIMITS, str(cap),
                   str(policy["report_bytes"] + 1), *map(str, args)]
        # RLIMIT_FSIZE applies to every regular file the validator writes,
        # including an inherited stderr file. Drain stderr through a pipe and
        # keep only its tail, so diagnostics cannot trip the report limit.
        tail = bytearray()

        def drain(stream):
            for chunk in iter(lambda: stream.read1(65536), b""):
                tail.extend(chunk)
                del tail[:-4 * DIAGNOSTIC_CHARS]

        env = child_env()
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
            env[name] = "1"
        proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
        reader = threading.Thread(target=drain, args=(proc.stderr,), daemon=True)
        reader.start()
        result.update(enforcement=VALIDATOR_ENFORCEMENT, peak_group_rss_bytes=0)
        try:
            while True:
                code = proc.poll()
                live, rss = _group_memory(proc.pid)
                result["peak_group_rss_bytes"] = max(result["peak_group_rss_bytes"], rss)
                if rss > cap:
                    result["exit_reason"] = "group memory limit exceeded"
                    break
                if time.monotonic() - start >= policy["timeout_s"]:
                    result["exit_reason"] = "timeout"
                    break
                if code is not None:
                    result["exit_reason"] = "orphaned processes" if live else "completed"
                    break
                time.sleep(0.005)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            result["exit_code"] = proc.wait(timeout=1)
            cleanup_end = time.monotonic() + 0.25
            while _group_memory(proc.pid)[0] and time.monotonic() < cleanup_end:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    break
                time.sleep(0.005)
            result["cleanup_complete"] = _group_memory(proc.pid)[0] == 0
        # A descendant that left the process group still holds the pipe.
        reader.join(timeout=1)
        if reader.is_alive():
            result["cleanup_complete"] = False
        else:
            proc.stderr.close()
        if not result["cleanup_complete"]:
            result["exit_reason"] = "incomplete process cleanup"
        result["diagnostic"] = bytes(tail).decode(errors="replace")[-DIAGNOSTIC_CHARS:]
        if result["exit_reason"] == "completed":
            code = result["exit_code"]
            if code == 125:
                result.update(enforcement="unavailable", exit_reason="enforcement unavailable")
            elif code != 0:
                diagnostic = result["diagnostic"]
                if "MemoryError" in diagnostic or "Cannot allocate memory" in diagnostic:
                    result["exit_reason"] = "validator allocation failed under memory limit"
                elif code == -signal.SIGXFSZ or "File too large" in diagnostic:
                    result["exit_reason"] = "validator file size limit exceeded"
                else:
                    result["exit_reason"] = "validator failed"
    except (OSError, ValueError, ImportError, subprocess.SubprocessError) as error:
        result["exit_reason"] = "resource enforcement or cleanup failed"
        result["diagnostic"] = str(error)[:DIAGNOSTIC_CHARS]
    finally:
        result["elapsed_s"] = time.monotonic() - start
    return result


def execute(root, target):
    """Build the archive, run every solver from the extracted copy and keep the archive only if all pass."""
    runs, staged = [], []
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        zpath = temp / 'candidate.zip'
        slots = bundle(root, zpath)
        with zipfile.ZipFile(zpath) as z:
            check(z.namelist() == [s + '/solve.py' for s in slots], 'layout')
            z.extractall(temp)
        for s in slots:
            solver, task = approved(root, s)
            work = temp / s
            check(sha(work / 'solve.py') == sha(solver), 'unpacked hash')
            (work / 'solve.py').chmod(0o444)
            work.chmod(0o555)
            base = root / 'inputs' / s
            limit = task['seconds']
            for name in task['instances']:
                label = f'{s}/{name}'
                tmp = Path(tempfile.mkdtemp(dir=temp))
                inp, out, report = tmp / 'instance.json', tmp / 'solution.json', tmp / 'check.json'
                shutil.copyfile(base / name, inp)
                inp.chmod(0o444)
                runtime, diagnostics, stray = run_limited(
                    [sys.executable, 'solve.py', '--problem', s, '--instance', inp, '--output', out,
                     '--time-limit', limit], work, limit, label)
                check(runtime < limit, f'{label}: late')
                check(out.is_file() and not out.is_symlink(), f'{label}: no solution file')
                check(out.stat().st_size <= MAX_OUTPUT_BYTES, f'{label}: oversized')
                check(sha(inp) == sha(base / name), f'{label}: mutated input')
                run_limited([sys.executable, base / task['checker'], '--instance_path', inp, '--solution_path', out,
                             '--result_path', report], tmp, CHECKER_SECONDS, label + ' checker')
                check(report.is_file() and report.stat().st_size <= MAX_OUTPUT_BYTES, f'{label}: missing or oversized checker report')
                solution = read(out)
                check(isinstance(solution, dict) and 'objective_value' in solution, f'{label}: no objective')
                obj = solution['objective_value']
                try:
                    stage1.checker_objective_report(stage1.read_checker_report(report), obj, allow_rehearsal=True)
                except ValueError as error:
                    raise ValueError(f"{label}: {error}") from error
                staged.append((s, Path(name).stem, out, report))
                runs.append(dict(slug=s, instance=name, objective=obj, seconds=round(runtime, 4), feasible=True,
                                 diagnostics=diagnostics, stray_processes=stray))
                print(runs[-1], flush=True)
        # Nothing below runs unless every instance passed, so results, run.json
        # and the archive always describe the same candidate.
        for s, stem, out, report in staged:
            dest = root / 'results' / s / stem
            dest.mkdir(parents=True, exist_ok=True)
            for file in (out, report):
                shutil.copyfile(file, dest / file.name)
        save(root / 'results' / 'run.json', dict(archive=sha(zpath), contents=contents(zpath), results=runs))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(zpath, target)
    return runs


def manifest(root):
    """Record the hash of every file of a checkpoint in MANIFEST.json."""
    hashes = {}
    for name in MANIFEST_DIRS:
        if (root / name).is_dir():
            hashes.update({f'{name}/{path}': value for path, value in inventory(root / name).items()})
    if (root / 'candidate.zip').is_file():
        hashes['candidate.zip'] = sha(root / 'candidate.zip')
    check(bool(hashes), 'nothing to record')
    save(root / 'MANIFEST.json', hashes)
    return hashes


def verify(root):
    """Check a checkpoint against its manifest and rebuild the tested archive from the recorded responses."""
    check((root / 'MANIFEST.json').is_file(), 'missing MANIFEST.json')
    hashes = read(root / 'MANIFEST.json')
    check(isinstance(hashes, dict) and hashes, 'empty manifest')
    for path, value in hashes.items():
        pure = PurePosixPath(path)
        check(isinstance(path, str) and not pure.is_absolute() and '..' not in pure.parts and '\\' not in path,
              'invalid manifest path ' + str(path))
        check((root / path).is_file(), 'missing ' + path)
        check(sha(root / path) == value, 'mismatch ' + path)
    check((root / 'results' / 'run.json').is_file(), 'missing results/run.json')
    run = read(root / 'results' / 'run.json')
    check(isinstance(run, dict) and isinstance(run.get('archive'), str), 'invalid results/run.json')
    expected = run.get('contents')
    candidate = root / 'candidate.zip'
    if candidate.is_file():
        check(sha(candidate) == run['archive'], 'candidate.zip is not the tested archive')
        expected = expected or contents(candidate)
    with tempfile.TemporaryDirectory() as td:
        rebuilt = Path(td) / 'rebuilt.zip'
        bundle(root, rebuilt)
        same_bytes = sha(rebuilt) == run['archive']
        # Deflate output differs between zlib and zlib-ng. The contents decide.
        check(same_bytes or (expected is not None and contents(rebuilt) == expected), 'rebuild mismatch')
    if same_bytes:
        print('Verified', len(hashes), 'files and reproduced ZIP', run['archive'])
    else:
        print('Verified', len(hashes), 'files and reproduced the contents of ZIP', run['archive'])
        print('This zlib build', getattr(zlib, 'ZLIB_RUNTIME_VERSION', zlib.ZLIB_VERSION),
              'compresses to different bytes. Upload the recorded candidate.zip, not a rebuilt one.')
    return same_bytes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--root', type=Path, default=ROOT,
                        help='work directory holding inputs/ and exchange/ (default: the repository root)')
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare', help='write the generation request for each task')
    p.add_argument('slug', nargs='+')
    p = sub.add_parser('record', help='bind exchange/SLUG/solve.py to its request')
    p.add_argument('slug')
    p.add_argument('request_id')
    p.add_argument('model', nargs='?', default='unspecified', help='free-text label of the generating model')
    p = sub.add_parser('revise', help='archive the current exchange and request a new generation')
    p.add_argument('slug')
    p.add_argument('feedback')
    p.add_argument('runtime', nargs='?')
    sub.add_parser('test', help='build candidate.zip and run every solver and checker from it')
    sub.add_parser('pack', help='build candidate.zip without testing')
    sub.add_parser('manifest', help='write MANIFEST.json for the current checkpoint')
    sub.add_parser('verify', help='check MANIFEST.json and rebuild the tested archive')
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == 'prepare':
            for s in args.slug:
                print(s, prepare(root, s))
        elif args.command == 'record':
            record(root, args.slug, args.request_id, args.model)
        elif args.command == 'revise':
            print(revise(root, args.slug, args.feedback, args.runtime))
        elif args.command == 'test':
            execute(root, root / 'candidate.zip')
        elif args.command == 'pack':
            bundle(root, root / 'candidate.zip')
        elif args.command == 'manifest':
            print('Recorded', len(manifest(root)), 'files')
        else:
            verify(root)
    except ValueError as error:
        print('error:', error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
