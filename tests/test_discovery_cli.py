"""Run the CLI bridge against deterministic local mock providers."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


import test_discovery
from discovery import Session


BRIDGE = Path(__file__).resolve().parents[1] / "framework/discovery_cli.py"
MOCK = """
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
assert list(Path.cwd().iterdir()) == []
prompt = sys.stdin.read()
packet = json.loads(prompt.splitlines()[-1])
output = json.loads(os.environ["DISCOVERY_MOCK_REPLY"])
if "base_source" in packet:
    assert "base" not in packet
    assert "VALUE = 3" in packet["base_source"]
    assert ("mapping low-priority idea IDs" in prompt) == packet.get("allow_deferrals", False)
    if "architectural_discovery" in packet:
        assert "Prioritize the fresh_idea_ids" in prompt
        assert packet["queue"][0]["id"] in packet["architectural_discovery"]["fresh_idea_ids"]
else:
    assert packet["problem"]["statement"] == "Inline synthetic statement."
model = packet.get("model", "default")
assert ("--model" in args) == (model != "default")
if model != "default":
    assert args[args.index("--model") + 1] == model
effort = packet.get("reasoning_effort", "default")
if "exec" in args:
    for option in ("--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config"):
        assert option in args
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert args[args.index("--ask-for-approval") + 1] == "never"
    assert args.index("--ask-for-approval") < args.index("exec")
    assert (f'model_reasoning_effort="{effort}"' in args) == (effort != "default")
    print(json.dumps({"type": "item.completed",
                      "item": {"type": "agent_message", "text": json.dumps(output)}}))
    print(json.dumps({"type": "turn.completed"}))
else:
    for option in ("--print", "--no-session-persistence", "--strict-mcp-config"):
        assert option in args
    assert args[args.index("--tools") + 1] == ""
    assert ("--effort" in args) == (effort != "default")
    if effort != "default":
        assert args[args.index("--effort") + 1] == effort
    print(json.dumps(output))
"""


class DiscoveryCli(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.executable = self.root / "mock-cli"
        self.executable.write_text(f"#!{sys.executable}\n" + MOCK)
        self.executable.chmod(0o700)
        self.campaign = self.root / "campaign"
        self.fixture = self.root
        self.original = self.root / "input.py"
        self.original.write_bytes(b"VALUE = 3\r\nOTHER = 3\r\nraise RuntimeError('would execute')\r\n")
        self.adapter = self.root / "adapter.py"
        self.adapter.write_text(test_discovery.ADAPTER)
        self.problem = {"slug": "synthetic", "statement": "Inline synthetic statement."}
        cfg = test_discovery.DiscoveryIntegrationTests.config(self, problem=self.problem)
        result = Session(self.campaign).run(cfg, screen_only=True)
        self.base = self.campaign / "original.py"
        self.proof = dict(failure_round=1, failure_discovery=result["failure_discovery"]["brief"],
                          distribution_calibration=cfg["distribution_calibration"]["sha256"])

    def test_missing_or_stale_screen_fails_before_build(self):
        request = {"problem": self.problem, "base": str(self.base), "queue": [{"id": "a"}],
                   "max_candidates": 1}
        failed = self.run_mock("codex", request, {})
        self.assertIn("missing failure screen", failed.stderr)
        stale = self.proof | {"distribution_calibration": "0" * 64}
        failed = self.run_mock("codex", request | stale, {})
        self.assertIn("stale distribution calibration", failed.stderr)
        self.base.write_bytes(b"pass")
        failed = self.run_mock("codex", request | self.proof, {})
        self.assertIn("solver drift", failed.stderr)

    def run_mock(self, provider, packet, response):
        env = os.environ | {"DISCOVERY_MOCK_REPLY": json.dumps(response), "TMPDIR": str(self.campaign)}
        return subprocess.run([sys.executable, "-B", str(BRIDGE), provider,
                               "--executable", str(self.executable), "--timeout", "5"],
                              input=json.dumps(packet), env=env, capture_output=True, text=True, timeout=10)

    def test_review_uses_inline_packet_and_provider_flags(self):
        packet = {"problem": self.problem, "role": "problem", "response_schema": {}}
        expected = {"finding": "A bounded test case.", "ideas": []}
        cases = [("codex", packet | {"model": "gpt-example", "reasoning_effort": "xhigh"}),
                 ("claude", packet | {"model": "default", "reasoning_effort": "high"})]
        for provider, request in cases:
            with self.subTest(provider=provider):
                run = self.run_mock(provider, request, expected)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.loads(run.stdout), expected)

    def test_build_writes_independent_candidates_without_running_them(self):
        request = {**self.proof, "problem": self.problem, "base": str(self.base),
                   "queue": [{"id": "a"}, {"id": "b"}, {"id": "c"}], "max_candidates": 2}
        reply = {"candidates": [
            {"id": "a", "edits": [{"search": "VALUE = 3", "replace": "VALUE = 4"}]},
            {"id": "b", "edits": [{"search": "OTHER = 3", "replace": "OTHER = 5"}]},
        ], "dismissed": {"c": "Requires a different solver contract."}}
        run = self.run_mock("codex", request, reply)
        self.assertEqual(run.returncode, 0, run.stderr)
        response = json.loads(run.stdout)
        paths = [Path(item["path"]) for item in response["candidates"]]
        self.addCleanup(shutil.rmtree, paths[0].parent)
        self.assertFalse(paths[0].is_relative_to(self.campaign))
        self.assertEqual(paths[0].parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(paths[0].read_bytes(), self.base.read_bytes().replace(b"VALUE = 3", b"VALUE = 4"))
        self.assertEqual(paths[1].read_bytes(), self.base.read_bytes().replace(b"OTHER = 3", b"OTHER = 5"))
        self.assertEqual(response["dismissed"], reply["dismissed"])

    def test_competitive_build_prioritizes_architecture_and_returns_deferrals(self):
        request = {**self.proof, "problem": self.problem, "base": str(self.base),
                   "queue": [{"id": "fresh"}, {"id": "later"}], "max_candidates": 1,
                   "allow_deferrals": True,
                   "architectural_discovery": {"fresh_idea_ids": ["fresh"]}}
        reply = {"candidates": [
            {"id": "fresh", "edits": [{"search": "VALUE = 3", "replace": "VALUE = 4"}]},
        ], "deferred": {"later": "Lower expected impact than the structural test."}}
        run = self.run_mock("codex", request, reply)
        self.assertEqual(run.returncode, 0, run.stderr)
        response = json.loads(run.stdout)
        candidate = response["candidates"][0]
        self.addCleanup(shutil.rmtree, Path(candidate["path"]).parent)
        self.assertEqual(candidate["id"], "fresh")
        self.assertEqual(response["deferred"], reply["deferred"])

        bad_reply = dict(reply, deferred={"fresh": "Already selected"})
        failed = self.run_mock("codex", request, bad_reply)
        self.assertIn("reused candidate ID", failed.stderr)
        failed = self.run_mock("codex", dict(request, allow_deferrals=False), reply)
        self.assertIn("invalid build response fields", failed.stderr)

    def test_rejects_ambiguous_overlap_and_noncompiling_edits(self):
        request = {**self.proof, "problem": self.problem, "base": str(self.base),
                   "queue": [{"id": "a"}], "max_candidates": 1}
        cases = [
            ([{"search": "= 3", "replace": "= 4"}], "exactly once"),
            ([{"search": "VALUE = 3", "replace": "VALUE = 4"},
              {"search": "VALUE", "replace": "OTHER_VALUE"}], "overlap"),
            ([{"search": "VALUE = 3", "replace": "VALUE === 3"}], "failed to compile"),
        ]
        for edits, message in cases:
            with self.subTest(message=message):
                reply = {"candidates": [{"id": "a", "edits": edits}]}
                run = self.run_mock("claude", request, reply)
                self.assertEqual(run.returncode, 1)
                self.assertEqual(run.stdout, "")
                self.assertIn(message, run.stderr)
                self.assertEqual(list(self.root.glob("discovery-candidates-*")), [])


if __name__ == "__main__":
    unittest.main()
