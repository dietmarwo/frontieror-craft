"""List all remaining development IDs from a pinned file index and private usage lists, offline."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import sample


# Hash of sorted tasks/ filenames at sample.REVISION. Checking the full projection
# also catches a missing checker sidecar even if the task IDs themselves survive.
TASK_PATHS_SHA256 = "e1e152cabb924a37e483c4928817a70c73f70dd8062792997b6ea3260beb35cd"
CONTRACTS = ("release_contract.py", "solverless_witness.py")


class CountError(ValueError):
    """The only refusal whose text is printed. It contains no task ID."""


def inventory(index):
    if (index["id"] != sample.DATASET or index["sha"] != sample.REVISION
            or index["private"] is not False or index["gated"] is not False):
        raise ValueError("Wrong benchmark index")
    paths = [entry["rfilename"] for entry in index["siblings"]]
    if not all(isinstance(p, str) for p in paths):
        raise ValueError("Invalid index path")
    files = set(paths)
    if len(files) != len(paths) or not {sample.PAPER_META, sample.REFERENCE_CSV} <= files:
        raise ValueError("Incomplete or duplicated index")
    tasks = sorted(p for p in paths if p.startswith("tasks/"))
    raw = json.dumps(tasks, separators=(",", ":")).encode()
    if sha256(raw).hexdigest() != TASK_PATHS_SHA256:
        raise ValueError("Pinned task filenames changed")
    ids = sorted({p.split("/")[1] for p in tasks})
    sample.distinct_ids(ids)
    return ids, files


def select(index, used, expected):
    ids, files = inventory(index)
    lookup = {name.casefold(): name for name in ids}
    practice = {name for name in ids if name.casefold() in sample.PRACTICE}
    reserved = {name for name in ids if sample.reserved(name)}
    if (len(practice) != len(sample.PRACTICE) or len(reserved) != len(sample.RESERVED)
            or not practice.isdisjoint(reserved)):
        raise ValueError("Registry and index disagree")

    seen = set()
    records = []
    for path in used:
        raw = path.read_bytes()
        entries = json.loads(raw)
        sample.distinct_ids(entries)
        if any(s.casefold() not in lookup for s in entries):
            raise ValueError("Unknown ID in usage history")
        previous = {lookup[s.casefold()] for s in entries}
        records.append(dict(count=len(entries), overlap=len(seen & previous),
                            sha256=sha256(raw).hexdigest()))
        seen.update(previous)
    remaining = sorted(set(ids) - practice - reserved - seen)
    if not records:
        raise ValueError("Supply at least one usage list")
    if not remaining or len(remaining) != expected:
        raise CountError(f"Found {len(remaining)} remaining IDs, expected {expected}. A roster needs at least one")
    sample.validate_ids(remaining)
    contracts = {}
    for slug in remaining:
        prefix = f"tasks/{slug}/"
        if any(prefix + name not in files for name in sample.FILES):
            raise ValueError("Missing standard task files")
        extra = [name for name in CONTRACTS if prefix + name in files]
        if extra:
            contracts[slug] = extra
    standard = [s for s in remaining if s not in contracts]
    receipt = dict(dataset=sample.DATASET, revision=sample.REVISION,
                   task_paths_sha256=TASK_PATHS_SHA256, catalog_count=len(ids),
                   practice_count=len(practice), reserved_count=len(reserved),
                   history=records, history_distinct=len(seen),
                   excluded_count=len(ids) - len(remaining), remaining_count=len(remaining),
                   standard_count=len(standard), contract_count=len(contracts))
    return remaining, standard, contracts, receipt


def write_selection(output, selection, expected_hash=None):
    remaining, standard, contracts, receipt = selection
    canonical = (json.dumps(remaining, indent=2) + "\n").encode()
    if expected_hash is not None and sha256(canonical).hexdigest() != expected_hash:
        raise ValueError("Unexpected roster digest")
    # Exclusive directory creation refuses stale results and dangling symlinks.
    output.mkdir(mode=0o700)
    hashes = {}
    for name, value in (("remaining.json", remaining), ("standard.json", standard),
                        ("contracts.json", contracts)):
        if name == "remaining.json":
            (output / name).write_bytes(canonical)
        else:
            sample.dump(output / name, value)
        hashes[name] = sha256((output / name).read_bytes()).hexdigest()
    result = dict(receipt, sha256=hashes)
    sample.dump(output / "receipt.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path, help="Local public file index at the pinned revision")
    parser.add_argument("output", type=Path, help="Fresh private directory")
    parser.add_argument("--used", type=Path, action="append", required=True,
                        help="JSON ID list of past usage, repeatable")
    parser.add_argument("--expect", type=int, required=True, help="Expected remaining count")
    parser.add_argument("--expect-sha256", help="Require this SHA-256 of the sorted remaining.json")
    args = parser.parse_args()
    try:
        index = json.loads(args.index.read_bytes())
        result = write_selection(args.output, select(index, args.used, args.expect), args.expect_sha256)
    except CountError as error:
        parser.error(str(error))
    except (ValueError, KeyError, TypeError, RecursionError, OSError):
        parser.error("Check the pinned index, usage lists, roster digest and fresh output path")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
