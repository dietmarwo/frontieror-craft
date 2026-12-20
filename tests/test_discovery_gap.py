"""Exercise competitive gap directives and cutoff with replayable campaigns."""

from pathlib import Path
import tempfile
import unittest

import test_discovery
from discovery import Session, read, verify
from discovery_gap import ARCHITECTURE_BRIEF, CompetitiveGap


GAP = {"incumbent_score": 80, "target_score": 100}
ADAPTER = test_discovery.ADAPTER.replace(
    'if scenario == "unsafe":\n            ideas',
    '''if scenario.startswith("gap-"):
            if number == 1:
                ideas = [dict(proposer("low-priority"), effort=1)]
            elif "fresh architectural hypotheses" in request["brief"] and scenario != "gap-empty":
                ideas = [proposer(f"architecture-{number}")]
            elif scenario == "gap-deferred":
                ideas = [proposer(f"follow-up-{number}")]
        elif scenario == "unsafe":
            ideas''',
).replace(
    '    if scenario != "pending":\n',
    '''    deferred = {}
    if scenario.startswith("gap-"):
        for idea in request["queue"]:
            idea_id = idea["id"]
            if idea_id == "low-priority" and scenario != "gap-active":
                deferred[idea_id] = "Lower priority than changing the formulation."
            elif (idea_id.startswith("follow-up-") or
                  idea_id in request.get("architectural_discovery", {}).get("fresh_idea_ids", [])):
                path = fixture / (idea_id + ".py")
                path.write_text("NAME = " + repr(idea_id) + "\\n")
                candidates.append(dict(id=idea_id, path=str(path)))
    elif scenario != "pending":
''',
).replace(
    'dict(candidates=candidates)', 'dict(candidates=candidates, deferred=deferred)',
).replace(
    'cost = 970 if strong else 990',
    'cost = 1000 if scenario.startswith("gap-") else (970 if strong else 990)',
).replace(
    'valid=scenario != "unsafe"', 'valid=scenario not in ("unsafe", "gap-unsafe")',
)


class CompetitiveGapTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = self.root
        self.adapter = self.root / "adapter.py"
        self.adapter.write_text(ADAPTER)
        self.original = self.root / "base.py"
        self.original.write_text("NAME = 'base'\n")
        self.work = self.root / "campaign"

    def run_campaign(self, scenario, **settings):
        options = dict(competitive_gap=GAP, patience=3, max_rounds=4)
        options.update(settings)
        config = test_discovery.DiscoveryIntegrationTests.config(self, scenario, **options)
        return Session(self.work).run(config)

    def test_new_architecture_completes_reset_and_explicit_deferral_allows_patience(self):
        result = self.run_campaign("gap-deferred")
        self.assertEqual(result["rounds"], 4)
        self.assertEqual(result["stop"], "patience")
        self.assertEqual(result, verify(self.work))
        gap = result["competitive_gap"]
        self.assertEqual(gap["residual_relative_gap"], .2)
        self.assertEqual(gap["incumbent_score"], 80)
        self.assertIsNone(gap["outstanding_reset"])
        self.assertEqual(gap["completed_resets"], [
            dict(triggered_round=1, next_round=2, completed_round=2,
                 tested_ideas=["architecture-2"]),
        ])
        self.assertEqual(set(gap["deferred"]), {"low-priority"})
        self.assertEqual(result["pending"], [])
        first = read(self.work / "r1-summary.json")
        self.assertEqual(first["flat"], 0)
        self.assertEqual(first["competitive_gap"]["outstanding_reset"]["next_round"], 2)
        prompts = read(self.work / "r2-prompts.json")
        for role in ("problem", "formulation"):
            self.assertIn(ARCHITECTURE_BRIEF, prompts[role]["brief"])
            self.assertFalse({"history", "incumbent", "competitive_gap"} & prompts[role].keys())

    def test_outstanding_reset_and_empty_rounds_end_at_budget(self):
        result = self.run_campaign("gap-empty", patience=1)
        self.assertEqual(result["rounds"], 4)
        self.assertEqual(result["stop"], "budget")
        self.assertEqual(result["flat"], 0)
        gap = result["competitive_gap"]
        self.assertEqual(gap["outstanding_reset"]["next_round"], 5)
        self.assertEqual(gap["completed_resets"], [])
        self.assertFalse(gap["flat_round_criterion_met"])

    def test_empty_rounds_do_not_advance_patience_after_architecture_experiment(self):
        result = self.run_campaign("gap-architecture-only", patience=2)
        self.assertTrue(result["competitive_gap"]["completed_resets"])
        self.assertEqual(result["stop"], "budget")
        self.assertEqual(result["flat"], 0)

    def test_active_backlog_blocks_patience_after_architecture_experiment(self):
        result = self.run_campaign("gap-active")
        self.assertEqual(result["stop"], "budget")
        self.assertEqual(result["flat"], 0)
        self.assertEqual(result["pending"], ["low-priority"])
        queue = read(self.work / "r2-queue.json")
        self.assertEqual([idea["id"] for idea in queue], ["architecture-2", "low-priority"])
        self.assertLess(queue[0]["score"], queue[1]["score"])
        self.assertTrue(result["competitive_gap"]["completed_resets"])

    def test_unsafe_architecture_does_not_clear_reset(self):
        result = self.run_campaign("gap-unsafe")
        self.assertEqual(result["stop"], "budget")
        self.assertEqual(result["flat"], 0)
        gap = result["competitive_gap"]
        self.assertEqual(gap["completed_resets"], [])
        self.assertIsNotNone(gap["outstanding_reset"])

    def test_blocked_challenge_does_not_clear_reset(self):
        self.adapter.write_text(ADAPTER.replace(
            'cost = 1000 if scenario.startswith("gap-")',
            'cost = 970 if scenario == "gap-challenge" and phase == "development" '
            'else 1000 if scenario.startswith("gap-")',
        ).replace(
            'valid=scenario not in ("unsafe", "gap-unsafe")',
            'valid=scenario not in ("unsafe", "gap-unsafe") and '
            '(scenario, phase) != ("gap-challenge", "challenge")',
        ))
        result = self.run_campaign("gap-challenge")
        self.assertEqual(read(self.work / "r2-summary.json")["finalist"], "architecture-2")
        self.assertEqual(result["stop"], "budget")
        self.assertIsNone(result["holdout"])
        gap = result["competitive_gap"]
        self.assertEqual(gap["completed_resets"], [])
        self.assertIsNotNone(gap["outstanding_reset"])

    def test_deferrals_are_ignored_without_gap(self):
        config = test_discovery.DiscoveryIntegrationTests.config(
            self, "gap-deferred", patience=3, max_rounds=4)
        result = Session(self.work).run(config)
        self.assertNotIn("competitive_gap", result)
        self.assertEqual((result["stop"], result["flat"]), ("budget", 0))
        self.assertEqual(result["pending"], ["low-priority"])
        self.assertNotIn("competitive_gap", read(self.work / "r1-summary.json"))

    def test_meaningful_gain_rearms_and_pending_reset_blocks_patience(self):
        tracker = CompetitiveGap(GAP)
        stall = dict(promoted=None, results=[])
        tracker.observe(dict(stall, round=1), set())
        tracker.observe(dict(stall, round=2), {"architecture"})
        self.assertTrue(tracker.allows_patience())
        tracker.observe(dict(stall, round=3), set())
        self.assertIsNone(tracker.outstanding)
        gain = dict(round=4, promoted="change", challenge={"mean_gain": .02},
                    results=[dict(id="change", development={"mean_gain": .02})])
        self.assertFalse(tracker.observe(gain, set()))
        tracker.observe(dict(stall, round=5), set())
        self.assertEqual(tracker.outstanding, {"triggered_round": 5, "next_round": 6})
        self.assertEqual(len(tracker.completed), 1)
        self.assertFalse(tracker.allows_patience())

    def test_small_promotions_are_local_stalls(self):
        tracker = CompetitiveGap(GAP)
        report = dict(round=1, promoted="change", challenge={"mean_gain": .005},
                      results=[dict(id="change", development={"mean_gain": .02})])
        self.assertTrue(tracker.observe(report, set()))
        self.assertEqual(tracker.status()["outstanding_reset"]["next_round"], 2)
        self.assertEqual(tracker.status()["incumbent_score"], 80)

    def test_nonmaterial_gap_preserves_patience(self):
        result = self.run_campaign("gap-empty", patience=1,
                                   competitive_gap=dict(incumbent_score=99, target_score=100))
        self.assertEqual((result["stop"], result["rounds"]), ("patience", 1))
        self.assertFalse(result["competitive_gap"]["material"])

    def test_trigger_threshold_and_input_validation(self):
        tracker = CompetitiveGap(dict(GAP, trigger_rounds=2))
        report = dict(round=1, promoted=None, results=[])
        tracker.observe(report, set())
        self.assertIsNone(tracker.status()["outstanding_reset"])
        tracker.observe(dict(report, round=2), set())
        self.assertEqual(tracker.status()["outstanding_reset"]["next_round"], 3)
        for settings in ({}, dict(GAP, target_score=True), dict(GAP, tolerance=-1),
                         dict(GAP, meaningful_gain=0), dict(GAP, trigger_rounds=0),
                         dict(GAP, trigger_rounds=True), dict(GAP, trigger_rounds=1.0),
                         dict(GAP, incumbent_score=float("nan")),
                         dict(GAP, target_score=float("inf")), dict(GAP, tolerance="0.01"),
                         dict(GAP, unknown=1), [GAP]):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                CompetitiveGap(settings)
