"""Offline regression for starter intake, replay integrity, and fake model/submission APIs."""

import json
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import round as workflow


ALGORITHM = """def floor(instance):
    return {"objective_value": instance["value"]}

def validate(instance, answer):
    return {"feasible": answer["objective_value"] == instance["value"],
            "computed_objective_value": instance["value"]}

def improve(instance, start, deadline, publish):
    prove("The only permitted answer has the input value.")
"""
CHECKER = """import argparse
import json
from pathlib import Path

def main():
    parser = argparse.ArgumentParser()
    for key in ('instance_path', 'solution_path', 'result_path'):
        parser.add_argument('--' + key, type=Path)
    args = parser.parse_args()
    value = json.loads(args.instance_path.read_text())['value']
    answer = json.loads(args.solution_path.read_text())
    args.result_path.write_text(json.dumps({
        'feasible': answer.get('objective_value') == value, 'computed_objective_value': value,
    }))

if __name__ == '__main__':
    main()
"""


def rejected(action, message):
    try:
        action()
    except ValueError as error:
        assert message in str(error), error
    else:
        raise AssertionError(f"Expected refusal containing {message!r}")


def starter_fixture(base):
    problem = base / "problems" / "toy"
    workflow.save(problem / "problem.json", {
        "slug": "toy", "name": "Toy", "description": "Copy value.",
        "objective": "minimize", "instance_schema": "object", "solution_schema": "object",
        "solution_json_schema": "{}", "checker": "checker/feasibility_check.py",
    })
    workflow.save(problem / "instances" / "index.json", [
        {"id": "sample", "name": "small", "file": "small.json", "time_limit_s": 10},
    ])
    workflow.save(problem / "instances" / "small.json", {"value": 7})
    (problem / "checker").mkdir()
    (problem / "checker" / "feasibility_check.py").write_text(CHECKER)
    (problem / "checker" / "sidecar.txt").write_text("checker asset")


class FakeSubmission:
    uploads = 0
    stage = "testing"
    round = 1
    quota = 1
    slugs = ("toy",)

    def me(self):
        return {"submissions_left_today": self.quota, "stage": self.stage, "round": self.round}

    def problems(self):
        return [{"slug": slug} for slug in self.slugs]

    def submit_main(self, archive, image, requirements, acknowledge_missing):
        assert archive.startswith(b"PK") and image == "python-3.12"
        assert requirements is None and not acknowledge_missing
        self.uploads += 1
        return {"id": "fake", "status": "pending"}

    def submission(self, key):
        return {"id": key, "status": "completed", "problems": [
            {"slug": "toy", "instances": [{"name": "sample", "set": "private", "score": 1.0}]},
        ]}


def accept(prompt):
    return prompt.split("Type ")[1][:-2]


def check_submission_windows(work):
    tick = timedelta(microseconds=1)
    for number, first in enumerate((4, 11, 18, 25), 1):
        opening = datetime(2027, 1, first, 5, tzinfo=UTC)
        closing = opening + timedelta(days=5)
        assert workflow.submission_slot(opening - tick) is None
        assert workflow.submission_slot(opening)[0] == number
        assert workflow.submission_slot(closing - tick)[0] == number
        assert workflow.submission_slot(closing) is None
    assert workflow.submission_slot(datetime(2026, 12, 19, 4, 59, tzinfo=UTC)) is None
    assert workflow.submission_slot(datetime(2026, 12, 19, 5, tzinfo=UTC)) is not None
    assert workflow.submission_slot(datetime(2027, 2, 9, 4, 59, tzinfo=UTC)) is None
    assert workflow.submission_slot(datetime(2027, 2, 9, 5, tzinfo=UTC)) is not None

    late_friday = datetime(2027, 1, 9, 4, 59, 59, tzinfo=UTC)
    midnight_utc = datetime(2027, 1, 9, tzinfo=UTC)
    api = FakeSubmission()
    api.stage = "qualification"
    moments = iter((midnight_utc - tick, midnight_utc, late_friday, late_friday))
    workflow.submit(work, "python-3.12", None, api, accept, lambda: next(moments))
    assert api.uploads == 1

    daily_open = datetime(2027, 1, 5, 5, tzinfo=UTC)
    next_round = datetime(2027, 1, 11, 5, tzinfo=UTC)
    for before, after in ((daily_open - tick, daily_open),
                          (late_friday, late_friday + timedelta(seconds=1)),
                          (late_friday, next_round)):
        api = FakeSubmission()
        moments = iter((before, before, after))
        rejected(lambda: workflow.submit(work, "python-3.12", None, api, accept,
                                         lambda: next(moments)), "Submission window changed")
        assert api.uploads == 0

    api = FakeSubmission()
    moments = iter((daily_open - tick, daily_open - tick, daily_open - tick, daily_open))
    rejected(lambda: workflow.submit(work, "python-3.12", None, api, accept,
                                     lambda: next(moments)), "Submission window changed")
    assert api.uploads == 0

    changes = (("quota", 0, "No submissions left"),
               ("slugs", ("different",), "Current round coverage differs"),
               ("round", 2, "Portal stage or round changed"))
    for field, replacement, message in changes:
        api = FakeSubmission()

        def accept_with_portal_change(prompt):
            setattr(api, field, replacement)
            return accept(prompt)

        rejected(lambda: workflow.submit(work, "python-3.12", None, api,
                                         accept_with_portal_change, lambda: daily_open), message)
        assert api.uploads == 0


def run(base):
    source, work = base / "source", base / "replay"
    starter_fixture(base / "data")
    workflow.starter_intake(base / "data", source)
    assert (source / "inputs/toy/sidecar.txt").read_text() == "checker asset"
    request = source / "exchange/toy/request.json"
    workflow.save(request, workflow.training_request(source, "toy", "candidate"))
    model_file = base / "model/solve.py"
    calls = []

    def mock(payload):
        calls.append(payload)
        return {"choices": [{"message": {"content": ALGORITHM}}], "usage": {"cost": .02}}

    def broken(payload):
        raise ValueError("synthetic transport failure")

    rejected(lambda: workflow.model_call(request, base / "over/solve.py", "mock", .01, .02, mock), "exceeds cap")
    rejected(lambda: workflow.model_call(request, base / "bad/solve.py", "mock", .10, .04, broken), "synthetic")
    assert workflow.flow.read(base / "bad/call.json")["status"] == "failed"
    record = workflow.model_call(request, model_file, "mock", .1, .05, mock)
    assert len(calls) == 1 and record["spend_usd"] == .02 and record["status"] == "ok"
    reply = source / "generation/toy.py"
    reply.parent.mkdir()
    reply.write_bytes(model_file.read_bytes())
    workflow.freeze(source, "mock")
    report = workflow.replay(source, work)
    assert report["passed"] and report["problems"]["toy"][0]["objective"] == 7
    assert (work / "candidate.zip").is_file()
    lock = workflow.verify_work(work)
    assert lock["problems"]["toy"]["model"] == "mock"
    with (work / "algorithms/toy/solve.py").open("a") as stream:
        stream.write("# tampered\n")
    rejected(lambda: workflow.preflight(work), "algorithm hash changed")
    (work / "algorithms/toy/solve.py").write_text("raise RuntimeError('intentional failure')\n")
    installed_lock = work / "round-lock.json"
    changed = workflow.flow.read(installed_lock)
    changed["problems"]["toy"]["algorithm_sha256"] = workflow.flow.sha(work / "algorithms/toy/solve.py")
    workflow.save(installed_lock, changed)
    assert not workflow.preflight(work)["passed"]
    second = base / "replay-clean"
    assert workflow.replay(source, second)["passed"]
    with reply.open("a") as stream:
        stream.write("# edited\n")
    rejected(lambda: workflow.replay(source, base / "bad-replay"), "changed generation/toy.py")
    api = FakeSubmission()
    clock = lambda: datetime(2026, 12, 14, 6, tzinfo=UTC)
    rejected(lambda: workflow.submit(second, "python-3.12", None, api, lambda _: "no", clock), "declined")
    assert api.uploads == 0
    result = workflow.submit(second, "python-3.12", None, api, accept, clock)
    assert result["result"]["status"] == "completed" and api.uploads == 1
    champion = base / "champion.zip"
    workflow.champion(second, champion)
    assert champion.read_bytes() == workflow.package(second)[1]
    check_submission_windows(second)

    chat = base / "chat"
    workflow.starter_intake(base / "data", chat)
    chat_request = base / "chat-request.json"
    workflow.save(chat_request, workflow.training_request(chat, "toy", "candidate"))
    workflow.record_chat(chat, chat_request, model_file, "mock-chat")
    recorded = workflow.record_chat(chat, chat_request, model_file, "mock-chat", select=True)
    checked = workflow.flow.read(recorded / "tests.json")
    assert len(checked) == 2 and all(row["objective"] == 7 for row in checked)
    workflow.freeze(chat, "unused")
    assert workflow.replay(chat, base / "chat-replay")["passed"]

    # Candidate ranking and rehearsal scoring share one reference ratio.
    task = {"objective": "maximize", "references": {"a": 0, "b": 10}}
    rows = [{"instance": "a", "objective": 1}, {"instance": "b", "objective": 5}]
    assert workflow.score(task, rows)[0] == (2.0 + 0.5) / 2


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
    print("Starter intake, checker replay, tamper detection, model cap, failure, and mock submission passed")
