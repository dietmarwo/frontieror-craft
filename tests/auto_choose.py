"""Offline trial coverage, independent checker and selection regressions."""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from choose import choose, evaluate
import round as workflow


CHECKER = """import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for key in ('instance_path', 'solution_path', 'result_path'):
    parser.add_argument('--' + key, type=Path)
args = parser.parse_args()
instance = json.loads(args.instance_path.read_bytes())
answer = json.loads(args.solution_path.read_bytes())
value = answer['objective_value']
args.result_path.write_text(json.dumps({
    'feasible': value in instance['allowed'], 'computed_objective_value': value,
}))
"""

SOLVER = """def floor(instance):
    return {'objective_value': instance['allowed'][0]}

def improve(instance, start, deadline, publish):
    publish({'objective_value': instance['allowed'][-1]})
"""

TASK = {
    "slug": "toy", "instances": ["a.json", "b.json"], "seconds": 10,
    "limits": {"b.json": 2}, "objective": "maximize", "checker": "checker.py",
}


def evidence(a, b_short, b_long, elapsed=.01):
    cases = [("floor", "a.json", 1, 0), ("floor", "b.json", .2, 0),
             ("full", "a.json", 10, a), ("full", "b.json", 2, b_short), ("full", "b.json", 10, b_long)]
    return [{"phase": phase, "instance": name, "limit": limit, "objective": value,
             "independent_checker": True, "elapsed_s": elapsed} for phase, name, limit, value in cases]


def ranking():
    floor, candidate = evidence(0, -3, -2), evidence(1, -2, -5)
    rows = {"floor": floor, "candidate": candidate}
    result = choose(TASK, rows)
    assert result["winner"] == "candidate" and result["scores"] == {"floor": 0, "candidate": 2}, result
    minimizing = {**TASK, "objective": "minimize", "references": {"a.json": 0}}
    result = choose(minimizing, rows)
    assert result["winner"] == "floor" and result["method"] == "paired-objectives", result

    # Complete references can favor the larger of two paired improvements.
    rows = {"floor": evidence(10, 9, 9), "candidate": evidence(0, 10, 10)}
    references = {"a.json": 0, "b.json": 10}
    result = choose({**TASK, "references": references}, rows)
    assert result["winner"] == "floor" and result["method"] == "reference-ratio", result
    signed_references = {"a.json": 0, "b.json": -5}
    rows = {"floor": evidence(0, -4, -4), "candidate": evidence(0, -6, -6)}
    result = choose({**TASK, "objective": "minimize", "references": signed_references}, rows)
    assert result["winner"] == "candidate", result
    rows = {"floor": evidence(1e300, 10, 10), "candidate": evidence(1e-300, 10, 10)}
    result = choose({**TASK, "objective": "minimize", "references": {"a.json": 1e300, "b.json": 10}}, rows)
    assert result["winner"] == "candidate", result

    # Floor-run objectives and relative speed have no effect on equal full runs.
    floor, candidate = evidence(0, 0, 0, .02), evidence(0, 0, 0)
    candidate[0]["objective"] = 100
    result = choose(TASK, {"candidate": candidate, "floor": floor})
    assert result["winner"] == "floor" and "tied" in result["reasons"][-1], result
    for invalid in (
        [], candidate[:-1], candidate + [candidate[0]],
        [{**candidate[0], "independent_checker": False}, *candidate[1:]],
        [{**candidate[0], "objective": float("nan")}, *candidate[1:]],
        [{**candidate[0], "objective": True}, *candidate[1:]],
        [{**candidate[0], "limit": 10}, *candidate[1:]],
        [{**candidate[0], "phase": "unknown"}, *candidate[1:]],
        [{**candidate[0], "elapsed_s": 1}, *candidate[1:]],
        [{**candidate[0], "error": "checker rejected output"}, *candidate[1:]],
    ):
        result = choose(TASK, {"floor": floor, "candidate": invalid})
        assert result["winner"] == "floor" and result["eligible"] == ["floor"], result
        assert choose(TASK, {"candidate": invalid})["winner"] is None
    assert choose({**TASK, "checker": None}, {"floor": floor})["winner"] is None


def trials(base):
    root = base / "input-root"
    problem = root / "inputs" / "toy"
    workflow.save(problem / "task.json", TASK)
    workflow.save(problem / "a.json", {"allowed": [0, 1]})
    workflow.save(problem / "b.json", {"allowed": [-2, -1]})
    checker = problem / "checker.py"
    checker.write_text(CHECKER, encoding="utf-8")

    source = base / "arbitrary" / "source.py"
    source.parent.mkdir()
    solver_bytes = SOLVER.replace("\n", "\r\n").encode()
    source.write_bytes(solver_bytes)
    prior = source.parent / "tests.json"
    prior.write_bytes(b"previous evidence")
    rows = evaluate(root, "toy", source)
    assert [(row["phase"], row["instance"], row["limit"]) for row in rows] == [
        (row["phase"], row["instance"], row["limit"]) for row in evidence(1, -1, -1)
    ], rows
    assert [r.get("objective") for r in rows] == [0, -2, 1, -1, -1], rows
    assert choose(TASK, {"floor": rows})["winner"] == "floor"
    assert source.read_bytes() == solver_bytes and prior.read_bytes() == b"previous evidence"
    assert sorted(p.name for p in source.parent.iterdir()) == ["source.py", "tests.json"]

    # A known source edit during evaluation invalidates the promotion evidence.
    def mutate(root, slug, staged, floor=False):
        assert staged.read_bytes() == solver_bytes
        source.write_bytes(b"# changed after trial start\n")
        phase = "floor" if floor else "full"
        return [row for row in rows if row["phase"] == phase]

    with patch.object(workflow, "check_source", mutate):
        changed = evaluate(root, "toy", source)
    assert choose(TASK, {"floor": changed})["winner"] is None
    assert any("changed during trials" in row.get("error", "") for row in changed)

    # A generated validator cannot substitute for the published checker.
    source.write_text(SOLVER + "\ndef validate(instance, answer):\n    return {'feasible': True}\n", encoding="utf-8")
    checker.unlink()
    with patch.object(workflow, "check_source", side_effect=AssertionError("unexpected solver run")):
        missing = evaluate(root, "toy", source)
    assert len(missing) == 5 and all("independent checker" in row["error"] for row in missing), missing
    assert choose(TASK, {"floor": missing})["winner"] is None

    checker.write_text(CHECKER, encoding="utf-8")
    source.write_text("def floor(\n", encoding="utf-8")
    invalid = evaluate(root, "toy", source)
    assert len(invalid) == 5 and all("error" in row for row in invalid), invalid

    source.write_text(SOLVER.replace("instance['allowed'][0]", "42"), encoding="utf-8")
    rejected = evaluate(root, "toy", source)
    assert len(rejected) == 5 and all("error" in row for row in rejected), rejected
    assert choose(TASK, {"floor": rows, "candidate": rejected})["winner"] == "floor"

    # A solution accepted by the generated validator still needs to pass the
    # external checker when the published checker depends on assets.
    asset_task = {**TASK, "checker_assets": ["allowed.json"]}
    workflow.save(problem / "task.json", asset_task)
    workflow.save(problem / "allowed.json", [0, 1, -2, -1])
    checker.write_text(CHECKER.replace("instance['allowed']", "json.loads(Path(__file__).with_name('allowed.json').read_bytes())"),
                       encoding="utf-8")
    source.write_text(source.read_text(encoding="utf-8") + """
def validate(instance, answer):
    return {'feasible': True, 'computed_objective_value': answer['objective_value']}
""", encoding="utf-8")
    rejected = evaluate(root, "toy", source)
    assert len(rejected) == 5 and all("independent checker rejected output" in row["error"] for row in rejected), rejected
    assert choose(asset_task, {"candidate": rejected})["winner"] is None


if __name__ == "__main__":
    ranking()
    with tempfile.TemporaryDirectory() as folder:
        trials(Path(folder))
    print("Supervised trial coverage, checker requirement, source integrity and objective selection passed")
