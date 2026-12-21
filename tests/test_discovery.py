"""Exercise discovery sessions with real subprocess adapters on synthetic evidence."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


FRAMEWORK = Path(__file__).resolve().parents[1] / "framework"
sys.path.insert(0, str(FRAMEWORK))
from discovery import Session, digest, encode, panel_signature, read, verify


ADAPTER = """\
import hashlib
import json
from pathlib import Path
import sys

action, scenario, fixture = sys.argv[1:]
fixture = Path(fixture)
request = json.load(sys.stdin)
number = request["round"]

def digest(value):
    return hashlib.sha256(value).hexdigest()

def proposer(name):
    return dict(id=name, proposal="Try " + name, impact=5, confidence=4, effort=2)

def run(cost, valid=True):
    return dict(cost=cost, valid=valid, clean=True, wall=0.25)

if action == "review":
    ideas = []
    if request["role"] == "problem":
        if scenario == "unsafe":
            ideas = [proposer(f"unsafe-{number}")]
        elif number == 1:
            ideas = [proposer("fast"), proposer("strong")]
    print(json.dumps(dict(finding="Synthetic discovery proposal", ideas=ideas)))
elif action == "build":
    candidates = []
    if scenario == "repeat-id":
        first, second = fixture / "same.py", fixture / "other.py"
        first.write_text("NAME = 'base'\\n")
        second.write_text("NAME = 'strong'\\n")
        print(json.dumps(dict(candidates=[dict(id="fast", path=str(first)),
                                          dict(id="fast", path=str(second))])))
        sys.exit(0)
    if scenario == "duplicate-bytes":
        path = fixture / "copy.py"
        path.write_text("NAME = 'base'\\n")
        print(json.dumps(dict(candidates=[dict(id=request["queue"][0]["id"], path=str(path))])))
        sys.exit(0)
    if scenario == "bad-dismissal":
        print(json.dumps(dict(candidates=[], dismissed=["fast"])))
        sys.exit(0)
    if scenario != "pending":
        for idea in request["queue"]:
            path = fixture / (idea["id"] + ".py")
            path.write_text("NAME = " + repr(idea["id"]) + "\\n")
            candidates.append(dict(id=idea["id"], path=str(path)))
    print(json.dumps(dict(candidates=candidates)))
elif action == "evaluate":
    base, trial = (Path(request[arm]) for arm in ("base", "trial"))
    trial_source = trial.read_bytes()
    strong = b"strong" in trial_source
    phase = request["phase"]
    checker = b"independent checker"
    evidence = dict(base_sha256=digest(base.read_bytes()), trial_sha256=digest(trial_source),
                    checker_sha256=digest(checker))
    if scenario == "quiet-evidence":
        evidence["quiet_acceptance"] = {"status": "complete"}
    if phase == "failure":
        panel = json.loads((fixture / "failure-panel.json").read_text())
        evidence["rows"] = [dict(row, base=run(1000), trial=run(900)) for row in panel]
        print(json.dumps(evidence))
        sys.exit(0)

    with (fixture / "evaluations.jsonl").open("a") as stream:
        stream.write(json.dumps([phase, number, trial.name]) + "\\n")
    if phase == "holdout":
        assert (trial.parent / "freeze.json").read_bytes() == (
            trial.parent / "holdout-opened.json"
        ).read_bytes()
    if scenario == "checker-drift" and phase == "challenge":
        evidence["checker_sha256"] = digest(checker + b" changed")

    rows = []
    for family in ("sparse", "dense"):
        case = f"{phase}-{number}-{family}"
        cost = 970 if strong else 990
        if phase == "holdout" and scenario != "accept-holdout":
            cost = 1020
        content = case
        if scenario == "panel-drift" and strong and family == "dense":
            content += " changed"
        if scenario == "reused" and phase == "challenge":
            content = f"development-{number}-{family}"
        if scenario == "aliased":
            content = "same input"
        rows.append(dict(case=case, family=family, seed=42, limit=1,
                         input_sha256=digest(content.encode()),
                         base=run(1000), trial=run(cost, valid=scenario != "unsafe")))
    if strong:
        rows.reverse()
    if scenario == "incomplete":
        rows.pop()
    evidence["rows"] = rows
    text = json.dumps(evidence)
    if scenario == "duplicate-keys":
        text = '{"rows": [], ' + text[1:]
    print(text)
"""


def failure_config(fixtures):
    reference = fixtures / "reference.py"
    reference.write_text("NAME = 'reference'\n")
    rows = [dict(case="failure-witness", family="sparse", seed=seed, limit=1,
                 input_sha256=digest(b"independent failure input")) for seed in (41, 42)]
    (fixtures / "failure-panel.json").write_bytes(encode(rows))
    return dict(checker_sha256=digest(b"independent checker"), failure_discovery=dict(
        reference=str(reference.resolve()), min_gain=0.05,
        panel_sha256=digest(encode(panel_signature(rows))),
    ))


class DiscoveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = self.root / "fixtures"
        self.fixture.mkdir()
        self.adapter = self.fixture / "adapter.py"
        self.adapter.write_text(ADAPTER)
        self.original = self.fixture / "base.py"
        self.original.write_text("NAME = 'base'\n")

    def config(self, scenario="normal", **settings):
        command = [sys.executable, "-B", str(self.adapter)]
        return {
            "problem": {"slug": "synthetic", "statement": "Find the lowest cost."},
            "base": str(self.original),
            "review_command": [*command, "review", scenario, str(self.fixture)],
            "implement_command": [*command, "build", scenario, str(self.fixture)],
            "evaluate_command": [*command, "evaluate", scenario, str(self.fixture)],
            "panel_sizes": {
                f"{phase}:{number}": 2 for phase in ("development", "challenge")
                for number in range(1, 6)
            } | {"holdout:0": 2},
            "max_rounds": 5, "patience": 2, "max_candidates": 2, "timeout": 5,
        } | failure_config(self.fixture) | settings

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(FRAMEWORK / "discovery.py"), *map(str, args)],
            capture_output=True, text=True, timeout=25,
        )

    def evaluations(self):
        path = self.fixture / "evaluations.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_configured_quiet_acceptance_refuses_legacy_evidence(self):
        config = self.root / "config.json"
        config.write_bytes(encode(self.config(quiet_acceptance={
            "calibration_id": "a" * 64,
            "cpu_lanes": {"1": [0]},
        })))
        campaign = self.root / "campaign"
        run = self.cli("run", config, campaign)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("complete serial acceptance evidence is required", run.stderr)
        self.assertTrue((campaign / "r1-failure.json").exists())
        self.assertFalse((campaign / "r1-prompts.json").exists())

    def test_quiet_evidence_requires_a_configured_policy(self):
        config = self.root / "config.json"
        config.write_bytes(encode(self.config("quiet-evidence")))
        campaign = self.root / "campaign"
        run = self.cli("run", config, campaign)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("quiet acceptance evidence without a configured policy", run.stderr)
        self.assertTrue((campaign / "r1-failure.json").exists())
        self.assertFalse((campaign / "r1-prompts.json").exists())

    def test_cli_patience_freeze_holdout_rejection_and_relocated_verification(self):
        config = self.root / "config.json"
        config.write_bytes(encode(self.config()))
        work = self.root / "work"
        proc = self.cli("run", config, work)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result, read(work / "result.json"))
        self.assertEqual(
            [result[key] for key in ("stop", "rounds", "flat", "selected")],
            ["patience", 3, 2, "original.py"],
        )
        self.assertEqual(result["selected_sha256"], result["original"])
        self.assertNotEqual(result["finalist"], result["original"])
        self.assertFalse(result["holdout"]["promote"])
        self.assertEqual(read(work / "r1-summary.json")["promoted"], "strong")
        self.assertEqual(read(work / "r2-summary.json")["flat"], 1)
        self.assertEqual(read(work / "holdout-opened.json"), read(work / "freeze.json"))
        self.assertEqual(self.evaluations(), [
            ["development", 1, "r1-c0.py"], ["development", 1, "r1-c1.py"],
            ["challenge", 1, "r1-c1.py"], ["holdout", 0, "r1-c1.py"],
        ])
        prompts = read(work / "r2-prompts.json")
        self.assertEqual(len(prompts), 7)
        self.assertEqual(prompts["problem"]["model"], "gpt-6.3-astra")
        self.assertNotIn("incumbent", prompts["problem"])
        self.assertEqual(prompts["skeptic"]["history"][0]["promoted"], "strong")

        moved = self.root / "relocated"
        work.rename(moved)
        shutil.rmtree(self.fixture)
        proc = self.cli("verify", moved)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), result)

    def test_verify_detects_solver_evidence_and_manifest_tampering(self):
        work = self.root / "work"
        result = Session(work).run(self.config(max_rounds=1))
        self.assertEqual(verify(work), result)

        extra = work / "unrecorded.log"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "unexpected campaign"):
            verify(work)
        extra.unlink()
        evidence = work / "r1-c0-dev.json"
        untouched = evidence.read_bytes()
        alternate = read(evidence)
        alternate["rows"][0]["trial"]["cost"] = 1000
        evidence.write_bytes(encode(alternate))
        with self.assertRaisesRegex(ValueError, "changed record"):
            verify(work)
        evidence.write_bytes(untouched)

        solver = work / "r1-c0.py"
        untouched = solver.read_bytes()
        solver.write_bytes(untouched + b"# changed solver\n")
        with self.assertRaisesRegex(ValueError, "solver drift"):
            verify(work)
        solver.write_bytes(untouched)

        manifest = work / "manifest.json"
        alternate = read(manifest)
        alternate.pop("result.json")
        manifest.write_bytes(encode(alternate))
        proc = self.cli("verify", work)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("changed record manifest.json", proc.stderr)

    def test_holdout_acceptance_selects_the_frozen_finalist(self):
        work = self.root / "work"
        result = Session(work).run(self.config("accept-holdout", max_rounds=1))
        self.assertEqual(result["stop"], "budget")
        self.assertEqual(result["selected"], "r1-c1.py")
        self.assertEqual(result["selected_sha256"], result["finalist"])
        self.assertTrue(result["holdout"]["promote"])
        holdout = read(work / "holdout.json")
        self.assertEqual(holdout["base_sha256"], result["original"])
        self.assertEqual(holdout["trial_sha256"], result["finalist"])
        self.assertEqual(verify(work), result)

    def test_duplicate_bytes_block_the_flat_counter_and_existing_work_is_refused(self):
        work = self.root / "duplicate"
        result = Session(work).run(self.config("duplicate-bytes", max_rounds=2, patience=1))
        self.assertEqual([result[key] for key in ("stop", "rounds", "flat")], ["budget", 2, 0])
        self.assertEqual(read(work / "r1-summary.json")["results"], [{"id": "fast", "duplicate": True}])
        self.assertEqual(self.evaluations(), [])
        existing = self.root / "existing"
        existing.mkdir()
        with self.assertRaises(FileExistsError):
            Session(existing).run(self.config())
        self.assertEqual(list(existing.iterdir()), [])

    def test_changed_or_unusable_panels_abort_without_freezing(self):
        for scenario, reason in (
            ("panel-drift", "different challenger panels"),
            ("reused", "input reused across panels"),
            ("aliased", "aliased input"),
            ("incomplete", "incomplete development:1"),
            ("checker-drift", "unexpected checker"),
        ):
            with self.subTest(scenario=scenario):
                work = self.root / scenario
                with self.assertRaisesRegex(ValueError, reason):
                    Session(work).run(self.config(scenario, max_rounds=1))
                self.assertFalse((work / "freeze.json").exists())
                self.assertFalse((work / "holdout-opened.json").exists())

    def test_repeated_ids_malformed_dismissals_and_duplicate_keys_abort(self):
        for scenario, error, reason in (
            ("repeat-id", ValueError, "repeated or unknown proposal"),
            ("bad-dismissal", ValueError, "invalid dismissal"),
            ("duplicate-keys", ValueError, "duplicate JSON object keys"),
        ):
            with self.subTest(scenario=scenario):
                work = self.root / scenario
                with self.assertRaisesRegex(error, reason):
                    Session(work).run(self.config(scenario, max_rounds=1, max_candidates=2))
                self.assertFalse((work / "freeze.json").exists())

    def test_candidate_cap_is_enforced_before_evaluation(self):
        work = self.root / "work"
        with self.assertRaisesRegex(ValueError, "invalid build count"):
            Session(work).run(self.config(max_candidates=1))
        self.assertEqual(self.evaluations(), [])
        self.assertFalse((work / "freeze.json").exists())

    def test_pending_ideas_and_safety_blockers_reach_round_cap(self):
        for scenario in ("pending", "unsafe"):
            with self.subTest(scenario=scenario):
                work = self.root / scenario
                result = Session(work).run(self.config(scenario, max_rounds=3, patience=1))
                self.assertEqual(result["stop"], "budget")
                self.assertEqual(result["rounds"], 3)
                self.assertEqual(result["flat"], 0)
                self.assertIsNone(result["holdout"])
                self.assertEqual(result["selected"], "original.py")
                self.assertFalse((work / "holdout-opened.json").exists())
                self.assertFalse((work / "r4-prompts.json").exists())
                self.assertEqual(result["pending"], ["fast", "strong"] if scenario == "pending" else [])
        self.assertEqual(self.evaluations(), [
            ["development", 1, "r1-c0.py"], ["development", 2, "r2-c0.py"],
            ["development", 3, "r3-c0.py"],
        ])


if __name__ == "__main__":
    unittest.main()
