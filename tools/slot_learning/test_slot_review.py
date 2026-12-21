import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


MODULE = Path(__file__).resolve().parent / "slot_review.py"
SPEC = importlib.util.spec_from_file_location("slot_review", MODULE)
slot_review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(slot_review)
HASH_A, HASH_B, HASH_C = (char * 64 for char in "abc")


def row(name, score, **fields):
    return {"name": name, "score": score, "set": "private", **fields}


def entry(key, algorithms, cases, *, status="completed"):
    return {"id": key, "algorithms": algorithms, "archive_sha256": HASH_C,
            "result": {"status": status, "problems": [
                {"slug": slug, "instances": instances} for slug, instances in cases.items()]}}


class SlotReviewTest(unittest.TestCase):
    def setUp(self):
        self.ledger = [
            entry("old", {"move": HASH_A}, {"move": [
                row("private-1", 0.5), row("case-sensitive", 0.5), row("site", 99, set="public")]}),
            entry(7, {"control": HASH_A}, {"control": [row("control sample", 0.5)]}),
            entry(12, {"move": HASH_B, "control": HASH_A}, {
                "move": [row("case-sensitive", 0.75), row("private-1", 1.0)], "control": [
                    row("control sample", 0.25)]}),
        ]
        self.plan = {"candidate_id": "12", "contexts": {key: "deploy1" for key in ("old", "7", "12")},
                     "archive_sha256": HASH_C, "algorithms": {"move": HASH_B, "control": HASH_A},
                     "problems": {"move": {"baseline_id": "old", "hypothesis": "Test stronger packing"},
                                  "control": {"baseline_id": 7}}}

        self.baselines = {"move": HASH_A, "control": HASH_A}

    def seal(self):
        """Complete the plan as plan_slot.py freezes it, for the current problems and hashes."""
        plan = self.plan
        plan.update(baseline_algorithms=dict(self.baselines), stage="qualification", reserved=1,
                    unreserved_after_this_slot=0,
                    changed=sorted(s for s in plan["problems"] if plan["algorithms"][s] != self.baselines[s]),
                    controls=sorted(s for s in plan["problems"] if plan["algorithms"][s] == self.baselines[s]))
        plan["plan_sha256"] = slot_review.plan_digest(plan)
        return plan

    def report(self):
        return slot_review.review(self.ledger, self.seal())["problems"]

    def test_exact_rows_from_distinct_explicit_baselines(self):
        report = self.report()
        move = report["move"]
        self.assertFalse(move["same_solver"])
        self.assertEqual(move["instances"]["private-1"]["delta"], 0.5)
        self.assertEqual(move["mean_private_score_change"], 0.375)
        self.assertEqual(move["private_rows"], 2)
        self.assertTrue(move["complete_comparison"])
        self.assertNotIn("site", move["instances"])
        self.assertTrue(report["control"]["same_solver"])
        self.assertEqual(report["control"]["baseline_id"], "7")
        self.assertEqual(report["control"]["mean_private_score_change"], -0.25)

    def test_missing_failed_zero_and_mismatched_sets(self):
        self.ledger[0]["result"]["problems"][0]["instances"] = [
            row("private-1", 0.5), row("case-Sensitive", 0.5), row("failed", 0.8), row("unscored", 0.5)]
        self.ledger[2]["result"]["problems"][0]["instances"] = [
            row("private-1", 0), row("case-sensitive", 0.75), row("failed", 1, error="checker"),
            row("unscored", None)]
        report = self.report()["move"]
        self.assertFalse(report["comparable_private_set"])
        self.assertIn("incomparable_private_sets", report["issues"])
        self.assertIsNone(report["mean_private_score_change"])
        self.assertEqual(report["instances"]["private-1"]["candidate"]["status"], "zero")
        self.assertEqual(report["instances"]["private-1"]["delta"], -0.5)
        for name, status in (("failed", "failed"), ("unscored", "missing_score"), ("case-Sensitive", "missing")):
            self.assertEqual(report["instances"][name]["candidate"]["status"], status)
            self.assertIsNone(report["instances"][name]["delta"])

    def test_duplicate_name_suppresses_deltas(self):
        self.ledger[2]["result"]["problems"][0]["instances"].append(row("private-1", 0.25))
        report = self.report()["move"]
        self.assertIn("candidate_duplicate_private_instance", report["issues"])
        self.assertFalse(report["comparable_private_set"])
        self.assertEqual(report["instances"]["private-1"]["candidate"]["status"], "duplicate")
        self.assertTrue(all(value["delta"] is None for value in report["instances"].values()))

    def test_context_must_match_exactly(self):
        self.plan["contexts"]["old"] = " deploy1"
        self.plan["contexts"]["7"] = " "
        report = self.report()
        self.assertEqual(report["move"]["issues"], ["deployment_context_changed"])
        self.assertEqual(report["control"]["issues"], ["missing_deployment_context"])
        for comparison in report.values():
            self.assertFalse(comparison["complete_comparison"])
            self.assertTrue(all(value["delta"] is None for value in comparison["instances"].values()))

    def test_failed_and_unknown_baselines(self):
        self.ledger[0]["result"]["status"] = "failed"
        report = self.report()
        self.assertIn("baseline_not_completed", report["move"]["issues"])
        self.assertIsNone(report["move"]["instances"]["private-1"]["delta"])
        self.ledger.pop(1)
        with self.assertRaisesRegex(ValueError, "control: baseline hash changed since planning"):
            self.report()

    def test_changed_solver_needs_a_hypothesis(self):
        del self.plan["problems"]["move"]["hypothesis"]
        with self.assertRaisesRegex(ValueError, "changed solver needs one hypothesis"):
            self.report()

    def test_unchanged_control_cannot_have_a_hypothesis(self):
        self.plan["problems"]["control"]["hypothesis"] = "Control hypothesis"
        with self.assertRaisesRegex(ValueError, "unchanged solver is a control"):
            self.report()

    def test_pinned_archive_and_algorithm_are_checked(self):
        self.plan["archive_sha256"] = HASH_A
        with self.assertRaisesRegex(ValueError, "archive hash"):
            self.report()
        self.plan["archive_sha256"] = HASH_C
        self.plan["algorithms"]["move"] = HASH_A
        with self.assertRaisesRegex(ValueError, "solver hashes"):
            self.report()

    def test_frozen_plan_cannot_be_edited_after_planning(self):
        frozen = json.loads(json.dumps(self.seal()))
        self.assertEqual(set(slot_review.review(self.ledger, frozen)["problems"]), {"move", "control"})
        # A second run of the same baseline code, scored differently, must not be swapped in.
        self.ledger.append(entry(5, {"move": HASH_A}, {"move": [row("private-1", 1.0), row("case-sensitive", 1.0)]}))
        edits = [
            lambda plan: plan["problems"]["move"].update(baseline_id=5) or plan["contexts"].update({"5": "deploy1"}),
            lambda plan: plan["problems"]["move"].update(hypothesis="Rewritten after the result"),
            lambda plan: plan["contexts"].update({"old": "deploy2"}),
            lambda plan: plan.update(changed=[], controls=["control", "move"]),
            lambda plan: plan.update(stage="testing"),
            lambda plan: plan.pop("baseline_algorithms"),
            lambda plan: plan.pop("archive_sha256"),
            lambda plan: plan.pop("plan_sha256"),
        ]
        for index, edit in enumerate(edits):
            plan = json.loads(json.dumps(frozen))
            edit(plan)
            with self.subTest(edit=index), self.assertRaisesRegex(ValueError, "(?i)frozen plan"):
                slot_review.review(self.ledger, plan)

    def test_resealed_plans_are_still_checked(self):
        self.seal()
        plan = json.loads(json.dumps(self.plan))
        plan.update(changed=["control", "move"], controls=[])
        plan["plan_sha256"] = slot_review.plan_digest(plan)
        with self.assertRaisesRegex(ValueError, "control: planned as change"):
            slot_review.review(self.ledger, plan)
        plan.update(changed=["move"], controls=[])
        plan["plan_sha256"] = slot_review.plan_digest(plan)
        with self.assertRaisesRegex(ValueError, "split the problems"):
            slot_review.review(self.ledger, plan)

    def test_candidate_identity(self):
        self.seal()
        cases = [
            ({"candidate_id": "PENDING"}, "rename the PENDING"),
            ({"contexts": dict(self.plan["contexts"], PENDING="deploy1")}, "(?i)frozen plan|PENDING"),
            ({"candidate_id": "old"}, "(?i)baseline must differ|frozen plan"),
        ]
        for change, message in cases:
            plan = dict(self.plan, **change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                slot_review.review(self.ledger, plan)
        self.ledger[2]["result"]["status"] = "running"
        with self.assertRaisesRegex(ValueError, "needs a completed result"):
            slot_review.review(self.ledger, self.plan)

    def test_measured_binds_the_candidate_without_touching_frozen_keys(self):
        self.seal()
        frozen = json.loads(json.dumps(self.plan))
        frozen["candidate_id"] = "PENDING"
        frozen["contexts"]["PENDING"] = frozen["contexts"].pop("12")
        bound = slot_review.measured(frozen, "12")
        self.assertEqual(slot_review.review(self.ledger, bound)["problems"]["move"]["mean_private_score_change"], 0.375)
        changed = slot_review.review(self.ledger, slot_review.measured(frozen, 12, "deploy2"))
        self.assertIn("deployment_context_changed", changed["problems"]["move"]["issues"])
        with self.assertRaisesRegex(ValueError, "equals a baseline"):
            slot_review.measured(frozen, "old")
        with self.assertRaisesRegex(ValueError, "unchanged frozen plan"):
            slot_review.measured(bound, "13")

    def test_ledger_and_rows_are_validated(self):
        self.seal()
        with self.assertRaisesRegex(ValueError, "Duplicate ledger submission ID"):
            slot_review.review(self.ledger + [dict(self.ledger[1])], self.plan)
        self.ledger[2]["result"]["problems"].append({"slug": "move", "instances": []})
        report = slot_review.review(self.ledger, self.plan)["problems"]["move"]
        self.assertIn("candidate_duplicate_problem", report["issues"])
        self.assertIsNone(report["mean_private_score_change"])

    def test_only_finite_numeric_private_scores_count(self):
        self.ledger[2]["result"]["problems"][0]["instances"] = [
            row("private-1", float("nan")), row("case-sensitive", "0.75"), row("public-only", 2.0, set="public")]
        report = self.report()["move"]
        self.assertEqual({name: value["candidate"]["status"] for name, value in report["instances"].items()},
                         {"private-1": "missing_score", "case-sensitive": "missing_score"})
        self.assertNotIn("public-only", report["instances"])
        self.assertIsNone(report["mean_private_score_change"])

    def resealed(self, edit):
        self.seal()
        plan = json.loads(json.dumps(self.plan))
        edit(plan)
        plan["plan_sha256"] = slot_review.plan_digest(plan)
        return plan

    def test_checks_behind_the_plan_hash(self):
        # Even a plan resealed with a consistent hash is refused by the narrower checks.
        cases = [
            (lambda plan: plan["problems"]["control"].update(baseline_id="12"), "baseline must differ"),
            (lambda plan: plan["problems"].pop("control"), "must match the candidate ledger"),
            (lambda plan: plan["problems"]["move"].update(hypothesis=" "), "nonempty hypothesis"),
        ]
        for edit, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                slot_review.review(self.ledger, self.resealed(edit))

    def test_only_private_rows_count(self):
        for index in (0, 2):
            self.ledger[index]["result"]["problems"][0]["instances"].append(row("held", 0.1, set="hidden"))
        report = self.report()["move"]
        self.assertNotIn("held", report["instances"])
        self.assertEqual(report["mean_private_score_change"], 0.375)

    def test_problem_sets_must_match(self):
        self.seal()
        plan = json.loads(json.dumps(self.plan))
        del plan["problems"]["control"]
        with self.assertRaisesRegex(ValueError, "(?i)frozen plan|must match"):
            slot_review.review(self.ledger, plan)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "ledger.json"
            plan = Path(temp) / "plan.json"
            ledger.write_text(json.dumps(self.ledger), encoding="utf-8")
            plan.write_text(json.dumps(self.seal()), encoding="utf-8")
            completed = subprocess.run([sys.executable, "-B", str(MODULE), str(ledger), str(plan)],
                                       text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(completed.stdout)["problems"], self.report())

    def test_json_rejects_ambiguous_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plan.json"
            path.write_text('{"move": {"hypothesis": "a", "hypothesis": "b"}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate JSON key 'hypothesis'"):
                slot_review.read_json(path)


if __name__ == "__main__":
    unittest.main()
