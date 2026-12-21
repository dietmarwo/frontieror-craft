"""Prepare an offline multi-problem experiment against explicit completed ledger entries."""

import argparse
import json
from pathlib import Path
import sys
import tempfile
import zipfile

from slot_review import (PENDING, plan_digest, private_rows, read_json, result, solver_hash, submission_id,
                         text_present)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "framework"))
from recommend import archive_inventory  # noqa: E402


def inventory(source, *, reject_probes):
    """Hash a candidate ZIP, or the archive round.py submit would upload from a round workspace."""
    if not Path(source).is_dir():
        return archive_inventory(Path(source), reject_probes=reject_probes)
    from round import package
    _, data = package(Path(source))
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "candidate.zip"
        path.write_bytes(data)
        return archive_inventory(path, reject_probes=reject_probes)


def prepare(archive, ledger, request):
    if not isinstance(ledger, list) or not all(isinstance(entry, dict) for entry in ledger):
        raise ValueError("Expected a round ledger list of entry objects")
    if not isinstance(request, dict):
        raise ValueError("Expected a request object")
    stage = request.get("stage")
    if stage not in ("testing", "qualification", "final"):
        raise ValueError("Unknown stage")
    remaining, reserved = request.get("remaining"), request.get("reserved")
    if type(remaining) is not int or type(reserved) is not int or not 0 <= reserved < remaining:
        raise ValueError("No unreserved learning slot. Check remaining and reserved totals.")
    context = request.get("context")
    if not text_present(context):
        raise ValueError("Provide a deployment context")
    declared, selection = request.get("contexts"), request.get("problems")
    if not isinstance(declared, dict) or not isinstance(selection, dict):
        raise ValueError("Expected request contexts and problems objects")
    digest, algorithms = inventory(archive, reject_probes=stage != "testing")
    entries = {submission_id(entry.get("id")): entry for entry in ledger}
    if len(entries) != len(ledger) or PENDING in entries:
        raise ValueError("Ambiguous ledger IDs")
    if set(selection) != set(algorithms):
        raise ValueError("Declare one selection for each archive problem")

    controls, changes, baseline_hashes = [], [], {}
    contexts = {PENDING: context}
    for slug, algorithm in sorted(algorithms.items()):
        row = selection[slug]
        if not isinstance(row, dict) or set(row) - {"baseline_id", "hypothesis"}:
            raise ValueError(f"{slug}: use baseline_id and optional hypothesis only")
        old = submission_id(row.get("baseline_id"))
        if old not in entries:
            raise ValueError(f"{slug}: baseline {old!r} is not in the ledger")
        if old not in declared:
            raise ValueError(f"{slug}: declare the deployment context of baseline {old!r}")
        contexts[old] = declared[old]
        previous = entries[old]
        if contexts[old] != context or result(previous).get("status") != "completed":
            raise ValueError(f"{slug}: require completed baseline with matching deployment")
        rows, issue = private_rows(previous, slug)
        prior = solver_hash(previous, slug)
        if not prior or issue or any(item["score"] is None for item in rows.values()):
            raise ValueError(f"{slug}: incomplete baseline or private rows")
        baseline_hashes[slug] = prior
        if prior == algorithm:
            if "hypothesis" in row:
                raise ValueError(f"{slug}: no new code, designate a control")
            controls.append(slug)
        else:
            if not text_present(row.get("hypothesis")):
                raise ValueError(f"{slug}: missing testable hypothesis")
            changes.append(slug)
    if not changes:
        raise ValueError("All solvers unchanged. A repeat requires a separate timing decision.")
    plan = dict(algorithms=algorithms, archive_sha256=digest, contexts=contexts,
                problems=selection, baseline_algorithms=baseline_hashes,
                candidate_id=PENDING, stage=stage, changed=changes, controls=controls,
                unreserved_after_this_slot=remaining - reserved - 1, reserved=reserved)
    plan["plan_sha256"] = plan_digest(plan)
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="exact candidate ZIP, or the round workspace to submit")
    parser.add_argument("ledger", type=Path)
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    try:
        plan = prepare(args.archive, read_json(args.ledger), read_json(args.request))
    except (KeyError, TypeError, ValueError, OSError, RuntimeError, NotImplementedError,
            RecursionError, zipfile.BadZipFile) as error:
        parser.error(str(error))
    print(json.dumps(plan, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
