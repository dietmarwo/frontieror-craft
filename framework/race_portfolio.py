"""Verify and assemble a solver-only portfolio for offline evaluation."""
import hashlib
import io
import json
import math
import os
import shutil
import stat
import tempfile
import unicodedata
import zipfile
import zlib
from pathlib import Path

import flow


class PortfolioError(ValueError):
    """A public check failed. Evidence remains available for the caller to save."""

    def __init__(self, message, evidence):
        super().__init__(message)
        self.evidence = evidence


def _compile(name, source):
    if not isinstance(source, bytes) or not source.strip():
        raise ValueError(f'{name}: expected nonempty Python source bytes')
    try:
        compile(source, name, 'exec')
    except (SyntaxError, ValueError) as error:
        raise ValueError(f'{name} does not compile: {error}') from error


def read_zip(path: Path) -> dict[str, bytes]:
    """Read exact solver bytes from a complete, size-bounded solver ZIP."""
    return _read_zip(path)[0]


def _read_zip(path):
    path = Path(path)
    with path.open('rb') as stream:
        data = stream.read(flow.MAX_ARCHIVE_BYTES + 1)
    if len(data) > flow.MAX_ARCHIVE_BYTES:
        raise ValueError(f'{path}: upload size exceeds {flow.MAX_ARCHIVE_BYTES} bytes')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if not 1 <= len(entries) <= flow.MAX_ENTRIES:
                raise ValueError(f'{path}: invalid number of solver entries')
            if sum(entry.file_size for entry in entries) >= flow.MAX_SOURCE_BYTES:
                raise ValueError(f'{path}: uncompressed solver sources are too large')
            paths = {}
            canonical = set()
            for entry in entries:
                slug, separator, filename = entry.orig_filename.partition('/')
                mode = entry.external_attr >> 16 if entry.create_system == 3 else 0
                if (not slug.isidentifier() or not separator or filename != 'solve.py'
                        or entry.filename != entry.orig_filename
                        or stat.S_IFMT(mode) not in (0, stat.S_IFREG) or entry.external_attr & 0x10):
                    raise ValueError(f'{path}: unexpected ZIP entry {entry.orig_filename!r}')
                key = unicodedata.normalize('NFKC', slug).casefold()
                if key in canonical:
                    raise ValueError(f'{path}: duplicate or colliding ZIP entry {entry.filename!r}')
                canonical.add(key)
                paths[slug] = entry
            solvers = {}
            for slug, entry in paths.items():
                source = archive.read(entry)
                if len(source) != entry.file_size:
                    raise ValueError(f'{path}: incorrect source size for {entry.filename!r}')
                _compile(entry.filename, source)
                solvers[slug] = source
            return solvers, hashlib.sha256(data).hexdigest()
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, zlib.error) as error:
        raise ValueError(f'{path}: invalid ZIP: {error}') from error


def _write_zip(path, solvers):
    with zipfile.ZipFile(path, 'w') as archive:
        for slug, source in sorted(solvers.items()):
            entry = zipfile.ZipInfo(f'{slug}/solve.py')
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, source, compress_type=zipfile.ZIP_DEFLATED,
                             compresslevel=flow.COMPRESS_LEVEL)


def _public_jobs(inputs, solvers, stage):
    if not inputs.is_dir():
        raise ValueError(f'{inputs}: missing public inputs directory')
    slots = {path.name for path in inputs.iterdir() if path.is_dir()}
    if slots != set(solvers):
        raise ValueError(f'public task inventory does not match base ZIP '
                         f'(missing tasks: {sorted(set(solvers) - slots)}, '
                         f'missing solvers: {sorted(slots - set(solvers))})')
    jobs = []
    for slug, source in sorted(solvers.items()):
        solver = stage / 'extracted' / slug / 'solve.py'
        solver.parent.mkdir(parents=True)
        solver.write_bytes(source)
        solver.chmod(0o444)
        folder = inputs / slug
        task_file = folder / 'task.json'
        if not task_file.is_file():
            raise ValueError(f'{slug}: missing task.json')
        task_bytes = task_file.read_bytes()
        try:
            task = json.loads(task_bytes)
            flow.validate_task(slug, task)
        except ValueError as error:
            raise ValueError(f'{slug}/task.json: {error}') from error
        checker = folder / task['checker']
        if not checker.is_file():
            raise ValueError(f'{slug}: missing public checker {checker.name!r}')
        checker_copy = stage / 'public' / slug / 'checker' / checker.name
        checker_copy.parent.mkdir(parents=True)
        shutil.copyfile(checker, checker_copy)
        checker_copy.chmod(0o444)
        checker_hash = flow.sha(checker_copy)
        task_hash = hashlib.sha256(task_bytes).hexdigest()
        solver_hash = hashlib.sha256(source).hexdigest()
        for name in task['instances']:
            instance = folder / name
            if not instance.is_file():
                raise ValueError(f'{slug}: missing public instance {name!r}')
            if instance.samefile(checker):
                raise ValueError(f'{slug}/{name}: instance and checker must be distinct files')
            instance_copy = stage / 'public' / slug / 'instances' / name
            instance_copy.parent.mkdir(exist_ok=True)
            shutil.copyfile(instance, instance_copy)
            instance_copy.chmod(0o444)
            limit = task.get('limits', {}).get(name, task['seconds'])
            if not _finite_number(limit) or limit <= 0:
                raise ValueError(f'{slug}/{name}: invalid time limit')
            jobs.append(dict(id=len(jobs), slug=slug, name=name, limit=limit,
                             solver=str(solver), instance=str(instance_copy), checker=str(checker_copy),
                             solver_sha256=solver_hash, instance_sha256=flow.sha(instance_copy),
                             checker_sha256=checker_hash, task_sha256=task_hash))
    return jobs


def _finite_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def build(base: Path, replacements: dict[str, bytes], inputs: Path, dest: Path,
          threads=8, job_mib=1024) -> dict:
    """Publish the verified deterministic ZIP and return separate public-check evidence."""
    from race_workers import run_jobs, runtime_error

    dest = Path(dest)
    if os.path.lexists(dest):
        raise FileExistsError(f'candidate destination already exists: {dest}')
    solvers, base_hash = _read_zip(base)
    unknown = replacements.keys() - solvers.keys()
    if unknown:
        raise ValueError(f'unknown replacement slugs: {sorted(unknown)}')
    for slug, source in replacements.items():
        _compile(f'{slug}/solve.py', source)
    solvers.update(replacements)
    if sum(map(len, solvers.values())) >= flow.MAX_SOURCE_BYTES:
        raise ValueError('uncompressed solver sources are too large')

    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.race-portfolio-', dir=dest.parent.resolve()) as directory:
        stage = Path(directory)
        archive = stage / 'candidate.zip'
        _write_zip(archive, solvers)
        extracted, archive_hash = _read_zip(archive)
        if extracted != solvers:
            raise ValueError('extracted portfolio does not match selected solver bytes')
        jobs = _public_jobs(Path(inputs).resolve(), extracted, stage)
        evidence = dict(archive_sha256=archive_hash, base_sha256=base_hash,
                        solvers={slug: hashlib.sha256(source).hexdigest() for slug, source in extracted.items()},
                        replacements=sorted(replacements), threads=threads, job_mib=job_mib, results=[])
        results = {}
        problems = []
        for job, result in run_jobs(jobs, threads=threads, job_mib=job_mib):
            index = job['id']
            if type(index) is not int or not 0 <= index < len(jobs) or job != jobs[index] or index in results:
                problems.append(f'unexpected or duplicate public check result for job {index!r}')
                continue
            results[index] = result
        for job in jobs:
            label = f"{job['slug']}/{job['name']}"
            result = results.get(job['id'])
            if not isinstance(result, dict):
                result = dict(ok=False, error='missing or invalid public check result')
            evidence['results'].append({**{key: job[key] for key in (
                'slug', 'name', 'limit', 'solver_sha256', 'instance_sha256', 'checker_sha256', 'task_sha256')},
                'result': result})
            elapsed = result.get('elapsed_s')
            timing_error = runtime_error(result, job['limit']) if result.get('ok') is True else None
            if (result.get('ok') is not True or result.get('independent_checker') is not True
                    or not _finite_number(result.get('objective')) or not _finite_number(elapsed)
                    or not 0 <= elapsed < job['limit']):
                problems.append(f"{label}: {result.get('error') or 'invalid public check evidence'}")
            elif timing_error:
                problems.append(f"{label}: {timing_error}")
        if flow.sha(archive) != archive_hash:
            problems.append('candidate ZIP changed during public checks')
        checked_files = {job[kind]: job[f'{kind}_sha256']
                         for job in jobs for kind in ('solver', 'instance', 'checker')}
        if any(not Path(path).is_file() or flow.sha(path) != sha for path, sha in checked_files.items()):
            problems.append('a staged public-check artifact changed during evaluation')
        if problems:
            raise PortfolioError('portfolio checks failed: ' + '; '.join(problems), evidence)

        json.dumps(evidence, allow_nan=False)
        # A hard link publishes the complete checked archive without replacing a concurrent destination.
        os.link(archive, dest)
    return evidence
