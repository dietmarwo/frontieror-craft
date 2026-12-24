"""Run an offline widget discovery campaign and verify its saved evidence.

From the repository root, run `python -B examples/discovery_demo.py "$(mktemp -d)"`.
The supplied directory receives the synthetic inputs and a campaign directory.
"""

import argparse
import json
from pathlib import Path
import sys

from race_demo import BASELINE, CHECKER, STRONG, WEAK, solver_source


FRAMEWORK = Path(__file__).resolve().parents[1] / "framework"
sys.path.insert(0, str(FRAMEWORK))
from discovery import Session, digest, encode, panel_signature, verify
from discovery_replay import distribution_commitment


IDEA_ID = "interval-dp"


def review(prompt):
    findings = {
        "problem": "The feasible schedules are sets of nonoverlapping intervals.",
        "formulation": "Sorting by finish time gives a predecessor for each interval.",
    }
    role = prompt["role"]
    ideas = []
    if role in findings and prompt["round"] == 1:
        ideas.append(dict(
            id=IDEA_ID,
            proposal="Use weighted interval scheduling instead of chronological greedy selection.",
            impact=5, confidence=5, effort=2,
        ))
    return dict(finding=findings.get(role, "This template has no additional proposal."), ideas=ideas)


def build(request, candidate):
    if any(idea["id"] == IDEA_ID for idea in request["queue"]):
        candidate.write_text(solver_source(STRONG, "from bisect import bisect_right\n"),
                             encoding="utf-8")
        return {"candidates": [{"id": IDEA_ID, "path": str(candidate)}]}
    return {"candidates": []}


def make_bank(fixtures):
    panels = {}
    commitments = {}
    names = ("calibration:0", "development:1", "challenge:1", "development:2", "challenge:2",
             "holdout:0")
    for index, panel in enumerate(names, start=1):
        families = {
            "adjacent": [[0, 4, 10 + index], [0, 2, 14], [2, 4, 15 + index]],
            "staggered": [[0, 8, 27 + index], [1, 3, 16], [4, 6, 18], [6, 8, 9 + index]],
        }
        rows = []
        for family, orders in families.items():
            case = f"{panel.replace(':', '-')}-{family}"
            path = case + ".json"
            data = encode({"orders": orders})
            (fixtures / path).write_bytes(data)
            rows.append(dict(case=case, family=family, stratum="one-machine", seed=index,
                             limit=3, path=path,
                             input_sha256=digest(data)))
        panels[panel] = rows
        if panel != "calibration:0":
            commitments[panel] = digest(encode(panel_signature(rows)))

    failure_rows = []
    witness_orders = {
        "adjacent": [[0, 5, 3], [0, 2, 17], [2, 5, 11]],
        "staggered": [[0, 5, 3], [1, 4, 17], [4, 5, 11], [5, 7, 2]],
    }
    for family, orders in witness_orders.items():
        case = f"failure-{family}"
        path = case + ".json"
        data = encode({"orders": orders})
        (fixtures / path).write_bytes(data)
        failure_rows.extend(dict(case=case, family=family, stratum="one-machine", seed=seed,
                                 limit=3, path=path, input_sha256=digest(data)) for seed in (1, 2))
    panels["failure:1"] = failure_rows
    bank = fixtures / "case-bank.json"
    bank.write_bytes(encode({
        "checker": "checker.py",
        "distribution_calibration": {
            "mode": "structural",
            "source": "Single-machine interval scheduling permits both adjacent and staggered "
                      "compatible orders. The structural groups exercise these two patterns.",
            "strata": [dict(family=family, stratum="one-machine", features=[
                dict(path=["orders"], measure="length", min=len(orders), max=len(orders)),
            ]) for family, orders in witness_orders.items()],
        },
        "panels": panels,
    }))
    return bank, commitments, digest(encode(panel_signature(failure_rows)))


def run_demo(directory, calibration=None, *, study=None):
    directory = directory.resolve()
    fixtures = directory / "fixtures"
    fixtures.mkdir(parents=True)
    baseline = fixtures / "baseline.py"
    baseline.write_text(solver_source(BASELINE), encoding="utf-8")
    reference = fixtures / "reference.py"
    reference.write_text(solver_source(WEAK), encoding="utf-8")
    (fixtures / "checker.py").write_text(CHECKER, encoding="utf-8")
    bank, commitments, failure_commitment = make_bank(fixtures)
    python = [sys.executable, "-B"]
    local_adapter = [*python, str(Path(__file__).resolve())]
    config = {
        "problem": {
            "slug": "widget",
            "statement": "Choose nonoverlapping orders on one machine to maximize total revenue.",
            "input_schema": "Each order is an integer triple [start, end, revenue].",
            "output_schema": "Return accepted order indices and their summed revenue.",
        },
        "base": str(baseline),
        "review_command": [*local_adapter, "--review"],
        "implement_command": [*local_adapter, "--implement", str(fixtures / "candidate.py")],
        "evaluate_command": [*python, str(FRAMEWORK / "discovery_replay.py"), str(bank)],
        "discovery_model": "offline-review-template",
        "implementation_model": "offline-implementation-template",
        "checker_sha256": digest((fixtures / "checker.py").read_bytes()),
        "distribution_calibration": distribution_commitment(bank),
        "failure_discovery": {"reference": str(reference), "min_gain": 0.05,
                              "panel_sha256": failure_commitment},
        "panel_sizes": dict.fromkeys(commitments, 2),
        "panel_sha256": commitments,
        "gate": {"sense": "maximize"},
        "max_rounds": 2,
        "max_candidates": 1,
        "patience": 1,
        "timeout": 20,
    }
    if study is not None:
        config["independent_discovery"] = study
    if calibration is not None:
        from cpu_calibration import calibration_id, load_profile

        profile = load_profile(calibration)
        lane = sorted(profile["lanes"][0])
        config["cpus"] = 2
        config["quiet_acceptance"] = {
            "calibration_id": calibration_id(profile),
            "cpu_lanes": {"2": lane},
        }
        config["evaluate_command"].extend([
            "--calibration", str(calibration.resolve()), "--journal", str(directory / "quiet-journals"),
        ])
    campaign = directory / "campaign"
    result = Session(campaign).run(config)
    if verify(campaign) != result:
        raise RuntimeError("Campaign verification returned a different result")
    if result["stop"] != "failure_discovery":
        raise RuntimeError(f"The failure panel did not close discovery. See {campaign / 'result.json'}")
    if not result["holdout"] or not result["holdout"]["promote"]:
        raise RuntimeError(f"The example candidate failed promotion. See {campaign / 'result.json'}")
    return dict(campaign=str(campaign), verified=True, result=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", help="workspace for the demo")
    parser.add_argument("--quiet-calibration", type=Path, help="use the first calibrated two-CPU lane for the demo")
    adapter = parser.add_mutually_exclusive_group()
    adapter.add_argument("--review", action="store_true", help=argparse.SUPPRESS)
    adapter.add_argument("--implement", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.review:
        result = review(json.load(sys.stdin))
    elif args.implement is not None:
        result = build(json.load(sys.stdin), args.implement)
    elif args.directory is not None:
        result = run_demo(args.directory, args.quiet_calibration)
    else:
        parser.error("the directory argument is required")
    sys.stdout.buffer.write(encode(result))


if __name__ == "__main__":
    main()
