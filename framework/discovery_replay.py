"""Replay matched discovery panels with the offline solver and checker runner."""

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
import shutil
import sys
import tempfile
import time

import flow
import race_workers


_PHASES = ("development", "challenge", "holdout", "failure", "calibration", "calibration_holdout")
_ARMS = ("base", "trial")
_RETRY_PAUSES_S = (10, 30)
_RESERVED_NAMES = {"checker.py", "solution.json", "check.json", "task.json", "peak-kib"}


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON object keys")
    return fields


def _file(value, label, directory=None):
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must name a file")
    path = Path(value)
    if directory is not None:
        if path.is_absolute():
            raise ValueError(f"{label} must be relative to the case bank")
        path = directory / path
    elif not path.is_absolute():
        raise ValueError(f"{label} must be an absolute path")
    path = path.resolve()
    if directory is not None and not path.is_relative_to(directory.resolve()):
        raise ValueError(f"{label} escapes the case bank directory")
    if not path.is_file():
        raise ValueError(f"{label} does not name an existing file")
    return path


def _request(request):
    if not isinstance(request, dict):
        raise ValueError("request must be an object")
    problem = request.get("problem")
    slug = problem.get("slug") if isinstance(problem, dict) else None
    if not flow.plain_name(slug):
        raise ValueError("problem.slug must be a plain name")
    phase, round_no = request.get("phase"), request.get("round")
    early = phase in ("development", "challenge", "failure")
    if (phase not in _PHASES or type(round_no) is not int or round_no < int(early)
            or (phase.startswith("calibration") and round_no != 0)):
        raise ValueError("invalid phase or round")
    sources = {arm: _file(request.get(arm), arm) for arm in _ARMS}
    panel = "holdout:0" if phase in ("holdout", "calibration_holdout") else f"{phase}:{round_no}"
    return slug, "failure:1" if phase == "failure" else panel, sources


def _panel(bank_path, key):
    with bank_path.open(encoding="utf-8") as stream:
        bank = json.load(stream, object_pairs_hook=_unique_fields)
    if not isinstance(bank, dict) or not isinstance(bank.get("panels"), dict):
        raise ValueError("case bank must contain a panels object")
    checker = _file(bank.get("checker"), "checker", bank_path.parent)
    data = bank["panels"].get(key)
    if not isinstance(data, list) or not data:
        raise ValueError(f"case bank lacks a nonempty panel {key!r}")

    if key == "failure:1":
        # Inspect the registry only. Never open sealed inputs to check separation.
        paths, hashes = set(), set()
        for name, items in bank["panels"].items():
            if name == key:
                continue
            if not isinstance(items, list):
                raise ValueError("invalid panel registry")
            for item in items:
                if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                        or not re.fullmatch("[0-9a-f]{64}", str(item.get("input_sha256")))):
                    raise ValueError("pin input_sha256 for each reserved case before screening")
                paths.add((bank_path.parent / item["path"]).resolve())
                hashes.add(item["input_sha256"])
        for item in data:
            if not isinstance(item, dict) or item.get("split", "failure") != "failure":
                raise ValueError("invalid failure split")
            source = _file(item.get("path"), "failure case", bank_path.parent)
            if source in paths or _sha(source) in hashes:
                raise ValueError("failure case overlaps another panel")
    seen = set()
    families = {}
    cases = []
    for index, item in enumerate(data, start=1):
        label = f"{key} case {index}"
        if not isinstance(item, dict):
            raise ValueError(f"{label} must be an object")
        case, family, seed, limit = (item.get(field) for field in ("case", "family", "seed", "limit"))
        if any(not isinstance(name, str) or not name.strip() for name in (case, family)):
            raise ValueError(f"{label} needs a case and family")
        if type(seed) is not int or type(limit) is not int or limit < 1:
            raise ValueError(f"{label} needs an integer seed and positive integer limit")
        if (case, seed) in seen or families.setdefault(case, family) != family:
            raise ValueError(f"{label} duplicates a case and seed or changes a case family")
        seen.add((case, seed))
        path = _file(item.get("path"), label, bank_path.parent)
        pinned = item.get("input_sha256")
        if "input_sha256" in item and pinned != _sha(path):
            raise ValueError("case content differs from pin")
        row = dict(case=case, family=family, seed=seed, limit=limit)
        if "stratum" in item:
            row["stratum"] = item["stratum"]
        if "input_sha256" in item:
            row["input_sha256"] = pinned
        cases.append((path, row))
    return checker, cases


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _finite(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def _verdict(result, limit):
    elapsed, cost = result.get("elapsed_s"), result.get("objective")
    measured = _finite(elapsed) and elapsed >= 0
    accepted = (
        result.get("ok") is True and not result.get("error")
        and result.get("independent_checker") is True and result.get("checker_status") == "computed"
        and measured and elapsed < limit and _finite(cost)
    )
    return dict(cost=cost if accepted else None, valid=accepted, clean=accepted,
                wall=elapsed if measured else float(limit))


def _finished(jobs, options):
    """Yield trials that ran. The evidence has no place for a trial that the machine refused, so
    repeat it after a pause and abort without evidence if it still cannot start."""
    for pause in (*_RETRY_PAUSES_S, None):
        refused = []
        for job, result in race_workers.run_jobs(jobs, **options):
            if race_workers.not_started(result):
                refused.append((job, result["error"]))
            else:
                yield job, result
        if not refused:
            return
        if pause is None:
            raise RuntimeError(f"the machine could not start a trial: {refused[0][1]}")
        time.sleep(pause)
        jobs = [job for job, _ in refused]


def _stage_pairs(cases, inputs, staged, slug):
    input_hashes = {}
    for index, (source, row) in enumerate(cases):
        name = "instance.json" if source.name in _RESERVED_NAMES else source.name
        folder = inputs / str(index)
        folder.mkdir()
        instance = folder / name
        shutil.copyfile(source, instance)
        digest = _sha(instance)
        if row.get("input_sha256", digest) != digest:
            raise ValueError("staged case content differs from pin")
        if input_hashes.setdefault(source, digest) != digest:
            raise ValueError("case bank input changed between pairs")
        row["input_sha256"] = digest

        order = _ARMS if index % 2 == 0 else _ARMS[::-1]
        jobs = [
            dict(arm=arm, slug=slug, limit=row["limit"], solver=str(staged[arm]),
                 instance=str(instance), checker=str(staged["checker"]))
            for arm in order
        ]
        yield row, instance, jobs


def evaluate(request, bank_path, *, calibration=None, journal_dir=None):
    """Run a whole paired panel. Paths in the case bank are relative to its directory."""
    slug, key, sources = _request(request)
    bank_path = Path(bank_path).resolve()
    distribution = request.get("distribution_calibration")
    if "distribution_calibration" in request:
        if distribution_commitment(bank_path)["sha256"] != distribution:
            raise ValueError("case bank differs from the distribution calibration pin")
    elif request["phase"] in ("calibration", "calibration_holdout"):
        raise ValueError("a distribution calibration pin is required")
    cpus = request.get("cpus", 1)
    if type(cpus) is not int or cpus not in (1, 2):
        raise ValueError("expected one or two CPUs")
    host_cpus = request.get("host_cpus", cpus)
    job_mib = request.get("job_mib", 1024)
    if type(host_cpus) is not int or host_cpus < cpus:
        raise ValueError("host_cpus must be an integer covering at least one trial")
    if type(job_mib) is not int or job_mib < 1:
        raise ValueError("job_mib must be a positive integer")
    quiet = "quiet_acceptance" in request
    if (quiet and (calibration is None or journal_dir is None)) or (
        not quiet and (calibration is not None or journal_dir is not None)
    ):
        raise ValueError("quiet acceptance requires both --calibration and --journal and an explicit request policy")
    if request["phase"] in ("failure", "calibration", "calibration_holdout"):
        host_cpus = cpus  # prevent paired arms from competing for the same CPU allocation
    options = dict(threads=host_cpus, job_mib=job_mib, cpus_per_job=cpus,
                   single_search_thread=cpus == 1)
    checker, cases = _panel(bank_path, key)
    sources["checker"] = checker
    rows = []
    hashes = {}
    with tempfile.TemporaryDirectory(prefix="discovery-replay-") as directory:
        work = Path(directory)
        staged = {}
        for name, source in sources.items():
            target = work / f"{name}.py"
            shutil.copyfile(source, target)
            staged[name] = target
            hashes[f"{name}_sha256"] = _sha(target)
        inputs = work / "inputs"
        inputs.mkdir()
        pairs = _stage_pairs(cases, inputs, staged, slug)
        if "reference_limit" in request:
            limit = request["reference_limit"]
            if key != "failure:1" or quiet or type(limit) is not int or limit < 1:
                raise ValueError("invalid asymmetric failure replay")
            pairs = list(pairs)
            for _, _, jobs in pairs:
                for job in jobs:
                    if job["arm"] == "trial":
                        job["limit"] = limit
        if quiet:
            from cpu_calibration import load_profile
            from quiet_acceptance import run_panel

            batches = list(pairs)

            def check_staged():
                if any(_sha(instance) != row["input_sha256"] for row, instance, _ in batches):
                    raise RuntimeError("staged input changed during quiet replay")
                if any(_sha(path) != hashes[f"{name}_sha256"] for name, path in staged.items()):
                    raise RuntimeError("staged solver or checker changed during quiet replay")

            return run_panel(request | {"cpus": cpus}, batches, hashes, load_profile(calibration),
                             journal_dir, _verdict, check_staged)
        if host_cpus > cpus:
            options["capacity"] = host_cpus
            batches = [list(pairs)]
        else:
            batches = ([pair] for pair in pairs)

        for batch in batches:
            by_instance = {str(instance): row for row, instance, _ in batch}
            jobs = [job for _, _, pair in batch for job in pair]
            for job, result in _finished(jobs, options):
                row = by_instance[job["instance"]]
                row[job["arm"]] = _verdict(result, job["limit"])
            for row, instance, _ in batch:
                if any(arm not in row for arm in _ARMS):
                    raise RuntimeError("race worker did not evaluate the whole pair")
                if _sha(instance) != row["input_sha256"]:
                    raise RuntimeError("staged input changed during pair")
                rows.append(row)

        if any(_sha(path) != hashes[f"{name}_sha256"] for name, path in staged.items()):
            raise RuntimeError("staged solver or checker changed during replay")
    return {"rows": rows, **hashes}


def commitment(bank_path):
    """Compute the pins from diagnostic inputs alone, before a campaign starts."""
    from discovery import digest, encode, panel_signature

    checker, cases = _panel(bank_path.resolve(), "failure:1")
    rows = [dict(row, input_sha256=_sha(path)) for path, row in cases]
    return dict(checker_sha256=_sha(checker), panel_sha256=digest(encode(panel_signature(rows))))


def distribution_commitment(bank_path):
    """Pin checked calibration inputs and the sealed panel registry without running solvers."""
    from discovery import digest, encode
    from distribution_calibration import read_bank

    bank_path = Path(bank_path).resolve()
    return dict(bank=str(bank_path), sha256=digest(encode(read_bank(bank_path))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_bank", type=Path)
    parser.add_argument("--commit-failure", action="store_true",
                        help="print the checker and failure panel pins without running solvers")
    parser.add_argument("--commit-distribution", action="store_true",
                        help="pin calibration inputs and the sealed panel registry")
    parser.add_argument("--calibration", type=Path, help="calibrated CPU profile for quiet acceptance")
    parser.add_argument("--journal", type=Path, help="directory for durable quiet acceptance event logs")
    args = parser.parse_args()
    try:
        if args.commit_failure or args.commit_distribution:
            output = commitment(args.case_bank) if args.commit_failure else {}
            if args.commit_distribution:
                block = distribution_commitment(args.case_bank)
                output = {**output, "distribution_calibration": block} if output else block
            print(json.dumps(output))
            return
        request = json.load(sys.stdin, object_pairs_hook=_unique_fields)
        result = evaluate(request, args.case_bank, calibration=args.calibration, journal_dir=args.journal)
    except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
