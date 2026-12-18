"""Normalize explicitly pinned local benchmark files into a fresh round root.

Run on Linux with an existing output parent. The version-1 manifest contains a
"tasks" object keyed by slug. Each task supplies "objective", "seconds", "files",
and optionally "limits" keyed by instance filename. The "files" object pins
each source path (relative to its slug directory) with "bytes" and "sha256".
Every task needs feasibility_check.py, instance_schema.json,
solution_schema.json, problem_description.txt, and one or more instance/*.json.

Intake verifies the exact bytes and does not decode instance bodies. Subsequent
solver and checker entry points still have their own JSON and resource costs.
"""
import argparse
from contextlib import contextmanager, suppress
import ctypes
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys

import flow
from sample import MAX_BYTES as MAX_METADATA_BYTES, reserved

MAX_FILE_BYTES = 600_000_000
MAX_TOTAL_BYTES = 6_000_000_000
MAX_MANIFEST_BYTES = 1_000_000
CHUNK_BYTES = 1 << 20
METADATA = {
    "feasibility_check.py", "instance_schema.json", "solution_schema.json", "problem_description.txt",
}
INSTANCE_PATH = re.compile(r"instance/([A-Za-z0-9_][A-Za-z0-9_.-]{0,127}\.json)")
SHA256 = re.compile(r"[0-9a-f]{64}")
# getattr keeps the import harmless elsewhere; intake() itself refuses non-Linux.
O_DIRECTORY, O_NOFOLLOW = getattr(os, "O_DIRECTORY", 0), getattr(os, "O_NOFOLLOW", 0)
DIRECTORY_FLAGS = os.O_RDONLY | O_DIRECTORY | O_NOFOLLOW
READ_FLAGS = os.O_RDONLY | O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW


@contextmanager
def _directory(path, *, parent=None):
    fd = os.open(path, DIRECTORY_FLAGS, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _anchored_directory(path):
    """Open each path component separately, without resolving symlinks."""
    absolute = Path(path).absolute()
    if ".." in absolute.parts:
        raise ValueError("Directory path contains '..'")
    fd = os.open(absolute.anchor, DIRECTORY_FLAGS)
    try:
        for part in absolute.parts[1:]:
            child = os.open(part, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _regular_file(parent, name):
    if not stat.S_ISREG(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode):
        raise ValueError(f"{name}: expected a regular local file")
    with os.fdopen(os.open(name, READ_FLAGS, dir_fd=parent), "rb", buffering=0) as stream:
        status = os.fstat(stream.fileno())
        if not stat.S_ISREG(status.st_mode):
            raise ValueError(f"{name}: expected a regular local file")
        yield stream, status


def _unchanged(stream, before):
    after = os.fstat(stream.fileno())
    return (before.st_size, before.st_mtime_ns, before.st_ctime_ns) == (
        after.st_size, after.st_mtime_ns, after.st_ctime_ns)


def _copy_pinned(parent, name, pin, target):
    expected_size = pin["bytes"]
    expected_hash = pin["sha256"]
    digest = hashlib.sha256()
    with _regular_file(parent, name) as (stream, before):
        if before.st_size != expected_size:
            raise ValueError(f"{name}: size differs from manifest")
        remaining = expected_size
        while remaining:
            chunk = stream.read(min(CHUNK_BYTES, remaining))
            if not chunk:
                raise ValueError(f"{name}: size differs from manifest")
            digest.update(chunk)
            target.write(chunk)
            remaining -= len(chunk)
        if stream.read(1):
            raise ValueError(f"{name}: size differs from manifest")
        if not _unchanged(stream, before):
            raise ValueError(f"{name}: changed during intake")
    if digest.hexdigest() != expected_hash:
        raise ValueError(f"{name}: SHA-256 differs from manifest")


def _metadata(directory, name, files):
    output = io.BytesIO()
    _copy_pinned(directory, name, files[name], output)
    return output.getvalue()


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        value[key] = item
    return value


def _seconds(value):
    return type(value) in (float, int) and 0 < value <= sys.float_info.max


def _plan(manifest, max_file_bytes, max_total_bytes):
    with _anchored_directory(manifest.parent) as directory:
        with _regular_file(directory, manifest.name) as (stream, status):
            if not 0 < status.st_size <= MAX_MANIFEST_BYTES:
                raise ValueError("Manifest exceeds the size limit or is empty")
            with io.BufferedReader(stream) as reader:
                raw = reader.read(status.st_size + 1)
                if len(raw) != status.st_size or not _unchanged(stream, status):
                    raise ValueError("Manifest changed during intake")
    record = json.loads(raw, object_pairs_hook=_unique_object)
    if (not isinstance(record, dict) or set(record) != {"version", "tasks"}
            or type(record["version"]) is not int or record["version"] != 1):
        raise ValueError("Expected a version-1 local intake manifest")
    tasks = record["tasks"]
    if not isinstance(tasks, dict) or not tasks:
        raise ValueError("Select at least one task in the manifest")
    total = 0
    plans = {}
    for slug, task in sorted(tasks.items()):
        if not (slug.isascii() and slug.isidentifier() and len(slug) <= 64) or reserved(slug):
            raise ValueError(f"Invalid or reserved task: {slug!r}")
        if (not isinstance(task, dict) or not {"objective", "seconds", "files"} <= task.keys()
                or not task.keys() <= {"objective", "seconds", "files", "limits"}
                or task["objective"] not in ("minimize", "maximize") or not _seconds(task["seconds"])):
            raise ValueError(f"{slug}: invalid task metadata")
        files = task["files"]
        if not isinstance(files, dict) or not METADATA <= files.keys():
            raise ValueError(f"{slug}: missing file pins for task metadata")
        names = []
        for path, pin in sorted(files.items()):
            label = f"{slug}/{path}"
            limit = min(MAX_METADATA_BYTES, max_file_bytes)
            if path not in METADATA:
                match = INSTANCE_PATH.fullmatch(path)
                if not match or match[1] in {"task.json", "solution.json", "check.json"}:
                    raise ValueError(f"{label}: invalid instance path")
                names.append(match[1])
                limit = max_file_bytes
            if (not isinstance(pin, dict) or set(pin) != {"bytes", "sha256"}
                    or type(pin["bytes"]) is not int or not 0 < pin["bytes"] <= limit
                    or not isinstance(pin["sha256"], str) or not SHA256.fullmatch(pin["sha256"])):
                raise ValueError(f"{label}: invalid size limit or SHA-256 pin")
            total += pin["bytes"]
            if total > max_total_bytes:
                raise ValueError("Manifest exceeds the aggregate byte limit")
        limits = task.get("limits", {})
        if (not isinstance(limits, dict) or not limits.keys() <= set(names)
                or not all(map(_seconds, limits.values()))):
            raise ValueError(f"{slug}: invalid per-instance limits")
        descriptor = {"slug": slug, "objective": task["objective"], "seconds": task["seconds"],
                      "instances": names, "checker": "feasibility_check.py", "checker_assets": []}
        if limits:
            descriptor["limits"] = limits
        flow.validate_task(slug, descriptor)
        plans[slug] = (descriptor, files)
    return plans, hashlib.sha256(raw).hexdigest(), total


@contextmanager
def _create_file(directory, name):
    with os.fdopen(os.open(name, WRITE_FLAGS, 0o600, dir_fd=directory), "wb") as stream:
        yield stream


def _write_json(directory, name, value):
    with _create_file(directory, name) as stream:
        stream.write((json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode())


def _materialize(source, inputs, slug, task, files):
    os.mkdir(slug, 0o700, dir_fd=inputs)
    with _directory(slug, parent=source) as original, _directory(slug, parent=inputs) as target:
        input_schema = json.loads(_metadata(original, "instance_schema.json", files),
                                  object_pairs_hook=_unique_object)
        output_schema = json.loads(_metadata(original, "solution_schema.json", files),
                                   object_pairs_hook=_unique_object)
        statement = _metadata(original, "problem_description.txt", files).decode("utf-8")
        if not isinstance(input_schema, dict) or not isinstance(output_schema, dict) or not statement.strip():
            raise ValueError(f"{slug}: invalid description or schema")
        task = dict(task, input_schema=input_schema, output_schema=output_schema,
                    output_json_schema=output_schema, statement=statement)
        name = task["checker"]
        checker = _metadata(original, name, files)
        compile(checker, f"{slug}/{name}", "exec")
        with _create_file(target, name) as stream:
            stream.write(checker)
        with _directory("instance", parent=original) as instances:
            for name in task["instances"]:
                with _create_file(target, name) as stream:
                    _copy_pinned(instances, name, files[f"instance/{name}"], stream)
        _write_json(target, "task.json", task)


def _publish(parent, stage, output):
    # POSIX rename can overwrite an empty destination directory installed by
    # another process. Linux provides an atomic no-replace operation.
    renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if renameat2 is None:
        raise OSError(errno.ENOSYS, "Atomic no-replace directory publication is unavailable")
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    if renameat2(parent, os.fsencode(stage), parent, os.fsencode(output), 1) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), output)


def _trusted_parent(parent):
    """Other users must not be able to rename the stage before publication."""
    status = os.fstat(parent)
    sticky = status.st_mode & stat.S_ISVTX
    if (status.st_uid not in (0, os.geteuid())
            or (status.st_mode & stat.S_IWOTH and not sticky)
            or (status.st_mode & stat.S_IWGRP and not sticky and status.st_gid != os.getegid())):
        raise PermissionError(errno.EPERM, "Output parent must be owned by the user or root and "
                              "not writable by other users unless sticky")


def intake(source, manifest, output, *, max_file_bytes=MAX_FILE_BYTES, max_total_bytes=MAX_TOTAL_BYTES):
    """Copy exactly the selected files and publish a complete new round root."""
    if sys.platform != "linux":
        raise ValueError("Local intake requires Linux no-replace directory publication")
    if (type(max_file_bytes) is not int or not 0 < max_file_bytes <= MAX_FILE_BYTES
            or type(max_total_bytes) is not int or not 0 < max_total_bytes <= MAX_TOTAL_BYTES):
        raise ValueError("Local intake bounds must be positive and within the hard byte ceilings")
    plans, manifest_hash, total = _plan(Path(manifest), max_file_bytes, max_total_bytes)
    output = Path(output)
    if not output.name or output.name == "..":
        raise ValueError("Expected a fresh output directory")
    with _anchored_directory(source) as raw, _anchored_directory(output.parent) as parent:
        try:
            os.stat(output.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(errno.EEXIST, "Use a fresh output directory", output)
        _trusted_parent(parent)
        stage = ".local-intake-" + secrets.token_hex(16)
        # Creating the stage by a no-replace rename proves publication works
        # here before any payload is copied.
        os.mkdir(stage + "-probe", 0o700, dir_fd=parent)
        try:
            _publish(parent, stage + "-probe", stage)
        except BaseException:
            os.rmdir(stage + "-probe", dir_fd=parent)
            raise
        try:
            receipt = {
                "version": 1, "manifest_sha256": manifest_hash, "source_bytes": total,
                "max_file_bytes": max_file_bytes, "max_total_bytes": max_total_bytes,
                "files": {slug: files for slug, (_, files) in plans.items()},
            }
            with _directory(stage, parent=parent) as work:
                os.mkdir("inputs", 0o700, dir_fd=work)
                with _directory("inputs", parent=work) as inputs:
                    for slug, (task, files) in plans.items():
                        _materialize(raw, inputs, slug, task, files)
                _write_json(work, "local-intake.json", receipt)
            _publish(parent, stage, output.name)
        except BaseException:
            with suppress(FileNotFoundError):
                shutil.rmtree(stage, dir_fd=parent)
            raise
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="local directory of pinned source files")
    parser.add_argument("--manifest", required=True, type=Path, help="explicit version-1 task and file pins")
    parser.add_argument("--output", required=True, type=Path, help="fresh round root with an existing parent")
    parser.add_argument("--max-file-bytes", type=int, default=MAX_FILE_BYTES, help="lower the per-file limit")
    parser.add_argument("--max-total-bytes", type=int, default=MAX_TOTAL_BYTES, help="lower the aggregate limit")
    args = parser.parse_args(argv)
    try:
        receipt = intake(args.source, args.manifest, args.output,
                         max_file_bytes=args.max_file_bytes, max_total_bytes=args.max_total_bytes)
    except (OSError, ValueError, SyntaxError, RecursionError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({"tasks": len(receipt["files"]), "source_bytes": receipt["source_bytes"],
                      "manifest_sha256": receipt["manifest_sha256"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
