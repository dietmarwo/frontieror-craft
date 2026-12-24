"""Exercise the three independent preparation tracks using original fixtures."""

import json
from pathlib import Path
import sys
from threading import Barrier, Lock
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import discovery_tracks as tracks


def example_replies():
    return {
        "benchmark": {
            "finding": "The examples pair small jobs with ample capacity.",
            "proposals": [{
                "id": "matched-load",
                "correlation": "Separate capacity slack from job count.",
                "size_regime": "Include more jobs than the largest example.",
                "constraint_interaction": "Test sparse compatibility under tight capacity.",
                "comparison": "Compare matched high- and low-slack children of fresh job sets.",
            }],
        },
        "algorithm": {
            "finding": "Splitting jobs into compatibility groups may reduce search.",
            "proposals": [{
                "id": "compatibility-groups",
                "method": "Build a feasible partial assignment per compatibility group.",
                "rationale": "Independent group choices can reduce the number of open states.",
                "falsification": "Add cross-group jobs and compare checked costs at equal budgets.",
            }],
        },
        "adversarial": {
            "finding": "Each measurement requires an independent check.",
            "proposals": [
                {"id": "check-reference", "target": "reference", "concern": "Witness may fail.",
                 "check": "Run the independent feasibility checker on the witness."},
                {"id": "check-distribution", "target": "distribution", "concern": "Sizes may be narrow.",
                 "check": "Compare measured scale against the largest public input."},
                {"id": "check-scores", "target": "scores", "concern": "Logs could show unchecked costs.",
                 "check": "Score only the final checked output."},
                {"id": "check-timing", "target": "timing", "concern": "A late repair may cross the limit.",
                 "check": "Record the elapsed time until the process exits."},
                {"id": "check-bounds", "target": "bounds", "concern": "The witness may be suboptimal.",
                 "check": "Enumerate a reduced instance and compare with its optimum."},
            ],
        },
    }


class TrackPackets(unittest.TestCase):
    def setUp(self):
        self.problem = {"slug": "jobs", "statement": "Assign jobs.", "examples": [{"jobs": [1, 2]}],
                        "checker": "Public feasibility description.", "sources": ["public problem page"]}
        self.audit = {"incumbent": "private-marker", "history": [{"score": 5}]}

    def test_isolation_and_provenance(self):
        requests = tracks.packets(self.problem, self.audit, {"algorithm": {"model": "model-a"},
                                  "adversarial": {"reasoning_effort": "high"}})
        self.assertEqual(tuple(requests), tracks.ROLES)
        self.assertEqual(tracks.validate_packets(requests), requests)
        for role, request in requests.items():
            self.assertEqual(request["role"], role)
            self.assertEqual(request["problem"], self.problem)
            self.assertIn("caller declares", request["public_provenance"])
            self.assertEqual(request["blind"], role != "adversarial")
        self.assertEqual(len({request["brief"] for request in requests.values()}), 3)
        self.assertEqual(len({json.dumps(request["response_schema"]) for request in requests.values()}), 3)
        for role in ("benchmark", "algorithm"):
            self.assertNotIn("audit", requests[role])
            self.assertNotIn("private-marker", json.dumps(requests[role]))
        self.assertEqual(requests["adversarial"]["audit"], self.audit)
        self.assertEqual(requests["algorithm"]["model"], "model-a")
        self.assertNotIn("model", requests["benchmark"])
        self.assertNotIn("model", requests["adversarial"])
        requests["benchmark"]["problem"]["examples"][0]["jobs"].append(3)
        requests["adversarial"]["audit"]["history"][0]["score"] = 1
        self.assertEqual(requests["algorithm"]["problem"], self.problem)
        self.assertEqual(self.audit["history"][0]["score"], 5)

    def test_rejects_unexpected_or_non_json_context(self):
        for public in ({**self.problem, "history": []}, {**self.problem, "examples": [1]},
                       {**self.problem, "examples": [{1: "numeric key"}]},
                       {**self.problem, "examples": [{"cost": float("inf")}]},
                       {**self.problem, "sources": "a source"}):
            with self.subTest(public=public), self.assertRaises(ValueError):
                tracks.packets(public, self.audit)
        for audit in ({"cost": float("nan")}, {"tuple": (1, 2)}, []):
            with self.subTest(audit=audit), self.assertRaises(ValueError):
                tracks.packets(self.problem, audit)
        for route in ({"unknown": {}}, {"benchmark": {"audit": self.audit}},
                      {"benchmark": {"model": ["too", "many"]}}, {"algorithm": {"model": "--flag"}}):
            with self.subTest(route=route), self.assertRaises(ValueError):
                tracks.packets(self.problem, self.audit, route)

    def test_rejects_tampered_packets_before_any_launch(self):
        for mutate in (
            lambda requests: requests.pop("algorithm"),
            lambda requests: requests["benchmark"].update(audit=self.audit),
            lambda requests: requests["benchmark"]["problem"]["examples"][0].update(self.audit),
            lambda requests: requests["benchmark"].update(blind=1),
            lambda requests: requests["algorithm"]["response_schema"].update(additionalProperties=True),
            lambda requests: requests["adversarial"].pop("audit"),
        ):
            requests = tracks.packets(self.problem, self.audit)
            mutate(requests)
            with self.subTest(requests=requests), patch.object(tracks.subprocess, "run") as launched:
                with self.assertRaises(ValueError):
                    tracks.dispatch(requests, ["reviewer"])
                launched.assert_not_called()


class TrackReplies(unittest.TestCase):
    def test_imports_all_replies_with_independent_proposals(self):
        replies = example_replies()
        summary = tracks.summarize(replies)
        self.assertEqual(tuple(summary), tracks.ROLES)
        self.assertEqual(summary, replies)
        self.assertEqual(tracks.summarize(json.dumps(replies).encode("utf-8")), summary)
        replies["algorithm"]["proposals"][0]["rationale"] = "Changed."
        self.assertNotEqual(summary, replies)

    def test_invalid_schemas_cannot_produce_a_summary(self):
        for mutate in (
            lambda replies: replies.pop("benchmark"),
            lambda replies: replies.update(unexpected={}),
            lambda replies: replies["benchmark"].update(finding="\t "),
            lambda replies: replies["benchmark"].update(ideas=[]),
            lambda replies: replies["benchmark"].update(proposals=[]),
            lambda replies: replies["algorithm"]["proposals"][0].pop("falsification"),
            lambda replies: replies["algorithm"]["proposals"].append(replies["algorithm"]["proposals"][0]),
            lambda replies: replies["algorithm"]["proposals"][0].update(method=42),
            lambda replies: replies["adversarial"]["proposals"].pop(),
            lambda replies: replies["adversarial"]["proposals"][0].update(target="mystery"),
        ):
            replies = example_replies()
            mutate(replies)
            with self.subTest(replies=replies), self.assertRaises(ValueError):
                tracks.summarize(replies)

    def test_rejects_non_strict_imports(self):
        for encoded in ('{"benchmark":{},"benchmark":{}}', '{"finding": NaN}',
                        '{"finding": Infinity}', '{"finding": 1e500}', b'"\xff"', '{} {}'):
            with self.subTest(encoded=encoded), self.assertRaises(ValueError):
                tracks.summarize(encoded)


class TrackDispatch(unittest.TestCase):
    def setUp(self):
        self.requests = tracks.packets({"slug": "jobs", "statement": "Assign jobs.", "examples": []},
                                       {"context": "private-marker"})

    def test_subprocess_protocol(self):
        program = """
import json
import sys

packet = json.load(sys.stdin)
role = packet['role']
assert len(sys.argv) == 2 or sys.argv[2] == role
assert packet['blind'] == (role != 'adversarial')
assert ('private-marker' in json.dumps(packet)) == (role == 'adversarial')
print(json.dumps(json.loads(sys.argv[1])[role]))
"""
        replies = example_replies()
        command = [sys.executable, "-c", program, json.dumps(replies)]
        for commands in (command, {role: [*command, role] for role in tracks.ROLES}):
            self.assertEqual(tracks.dispatch(self.requests, commands), replies)

    def test_parallel_dispatch_with_bounded_workers(self):
        ready = Barrier(2, timeout=5)
        lock = Lock()
        active = peak = 0
        replies = example_replies()

        def run(argv, *, input, stdout, stderr, timeout):
            nonlocal active, peak
            role = json.loads(input)["role"]
            with lock:
                active += 1
                peak = max(active, peak)
            try:
                if role != "adversarial":
                    ready.wait()
                return tracks.subprocess.CompletedProcess(argv, 0, json.dumps(replies[role]).encode())
            finally:
                with lock:
                    active -= 1

        with patch.object(tracks.subprocess, "run", side_effect=run) as launched:
            self.assertEqual(tracks.dispatch(self.requests, ["reviewer"], workers=2), replies)
            self.assertEqual(launched.call_count, 3)
        self.assertEqual(peak, 2)

    def test_failed_or_invalid_reply_never_returns_partial_results(self):
        replies = example_replies()
        commands = {role: [sys.executable, "-c", f"print({json.dumps(reply)!r})"]
                    for role, reply in replies.items()}
        for bad_program, kind, message in (
            ("import sys; sys.exit(7)", RuntimeError, "status 7"),
            ("import time; time.sleep(10)", RuntimeError, "timeout"),
            ("print('{}')", ValueError, "finding and proposals"),
            ("print('{\"finding\":\"A\",\"finding\":\"B\",\"proposals\":[]}')", ValueError, "strict UTF-8 JSON"),
            ("print('{\"finding\":1e500,\"proposals\":[]}')", ValueError, "strict UTF-8 JSON"),
        ):
            commands["algorithm"] = [sys.executable, "-c", bad_program]
            with self.subTest(program=bad_program), self.assertRaisesRegex(kind, f"algorithm:.*{message}"):
                tracks.dispatch(self.requests, commands, timeout=0.5)

    def test_checks_every_command_and_limit_before_launching(self):
        for commands, options in (({"benchmark": ["reviewer"]}, {}), ([""], {}),
                                  (["reviewer", "a\0b"], {}), (["reviewer"], {"workers": False}),
                                  (["reviewer"], {"timeout": float("inf")})):
            with self.subTest(commands=commands, options=options), patch.object(tracks.subprocess, "run") as launched:
                with self.assertRaises(ValueError):
                    tracks.dispatch(self.requests, commands, **options)
                launched.assert_not_called()


if __name__ == "__main__":
    unittest.main()
