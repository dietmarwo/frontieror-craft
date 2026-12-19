"""Checker contract diagnostics must never turn a failed trial into a selection."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_stage1_checker import CHECKER, SOURCE, auto, choose, flow, populate_qualification, profile, qualification
import automation
import checker_intake
import stage1


class Diagnostics(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "work"
        self.slug = "case_00"
        self.base = self.root / "inputs" / self.slug
        self.source = Path(folder.name) / "algorithm.py"
        self.source.write_text(SOURCE.replace('raise AssertionError("floor-only runtime must skip improve")',
                                              'return "exhausted"'))

    def fixture(self, fields="", assets=False):
        self.base.mkdir(parents=True, exist_ok=True)
        task = dict(slug=self.slug, checker="checker.py", instances=["case.json"],
                    seconds=10, objective="minimize")
        if assets:
            task["checker_assets"] = ["sidecar.txt"]
            (self.base / "sidecar.txt").write_text("fixture")
        flow.save(self.base / "task.json", task)
        flow.save(self.base / "case.json", {"values": [3, 1]})
        (self.base / "checker.py").write_text(CHECKER.replace('"feasible": feasible', '"feasible": True' + fields))
        return task

    def test_first_independent_report_and_recommendation(self):
        populate_qualification(self.root)
        for old in self.base.glob("sample-*.json"):
            old.unlink()
        task = self.fixture()
        slugs = sorted(p.name for p in self.base.parent.iterdir())
        prepared = qualification.prepare(self.root, profile(), "qualification", 1, slugs, attempts=2)
        self.assertEqual(prepared["checker_intake"][self.slug]["status"], "field-not-found")
        settings = auto.settings_for(self.root)
        state = qualification.progress(self.root)["tasks"][self.slug]
        self.assertEqual(state["checker_runtime"], {"status": "unverified"})
        first = automation.process(self.root, self.slug, settings)
        auto.record(self.root, settings, self.slug, first["request_id"], self.source, "fixture")
        result = automation.process(self.root, self.slug, settings)
        self.assertEqual(result["status"], "awaiting_reply")
        self.assertNotEqual(first["request_id"], result["request_id"])
        advice = result["checker_runtime"]
        self.assertEqual(advice["recommendation"], "stage1_floor_only")
        self.assertEqual(advice["status"], "missing-objective")
        self.assertEqual(qualification.progress(self.root)["tasks"][self.slug]["checker_runtime"], advice)
        self.assertEqual(flow.read(self.base / "task.json"), task)
        trial = self.root / "automation" / self.slug / "floor-1"
        self.assertFalse((trial.parent / "selected.json").exists())
        record = flow.read(trial / "result.json")
        self.assertTrue(all("error" in row for row in record["tests"]))
        record["tests"][0]["checker_status"] = "computed"
        flow.save(trial / "result.json", record)
        with self.assertRaisesRegex(ValueError, "changed trial evidence"):
            qualification.progress(self.root)

    def test_reports_are_distinct(self):
        for suffix, status in (
            ("", "missing-objective"),
            (', "computed_objective_value": None', "null-objective"),
            (', "computed_objective_value": True', "malformed-objective"),
            (', "computed_objective_value": "1"', "malformed-objective"),
            (', "computed_objective_value": 1.0000000000000002', "objective-mismatch"),
            (', "computed_cost": 1', "alternate-objective-key"),
            (', "rehearsal_only": True', "rehearsal-adapter"),
            (', "violations": ["impossible"]', "contradictory-violations"),
            (', "violations": None', "malformed-violations"),
            (', "reported_objective_value": 3', "invalid-reported-objective"),
        ):
            with self.subTest(status=status):
                self.fixture(suffix, assets=True)
                rows = choose.evaluate(self.root, self.slug, self.source)
                self.assertTrue(all("error" in row and row.get("checker_status") == status
                                    for row in rows), rows)
                advice = checker_intake.assessment(rows, "qualification")
                self.assertEqual("recommendation" in advice, status == "missing-objective")

    def test_no_unsafe_fallback(self):
        rows = [{"checker_status": "missing-objective"}]
        for stage in ("testing", "final", None):
            self.assertNotIn("recommendation", checker_intake.assessment(rows, stage))
        self.assertNotIn("recommendation", checker_intake.assessment(rows, "qualification", floor_only=True))
        for other in ("computed", "infeasible", "contradictory-violations", "malformed-report",
                      "objective-mismatch", "null-objective", "alternate-objective-key"):
            mixed = rows + [{"checker_status": other}]
            self.assertNotIn("recommendation", checker_intake.assessment(mixed, "qualification"))
        for data in ({"feasible": True, "violations": ["broken"]},
                     {"feasible": True, "computed_objective_value": True},
                     {"feasible": True, "reported_objective_value": False},
                     {"feasible": True, "objective_value": 1},
                     {"feasible": True, "rehearsal_only": True}):
            with self.assertRaises(stage1.CheckerIssue):
                stage1.checker_objective_report(data, 1, allow_missing=True)

    def test_embedded_contradiction_and_correction(self):
        task = self.fixture(', "computed_objective_value": 1, "violations": ["capacity"]')
        for enabled in (False, True):
            task["stage1_floor_only"] = enabled
            flow.save(self.base / "task.json", task)
            rows = choose.evaluate(self.root, self.slug, self.source)
            self.assertEqual(rows[0]["checker_status"], "contradictory-violations", rows)
            self.assertTrue(all("error" in row for row in rows))
        self.fixture(', "computed_objective_value": 1.0000000000000002, "violations": []')
        rows = choose.evaluate(self.root, self.slug, self.source)
        self.assertTrue(all(row.get("objective") == 1.0000000000000002 and
                            row.get("checker_status") == "computed" for row in rows), rows)

    def test_malformed_report_cannot_trigger_advice(self):
        self.fixture(assets=True)
        for malformed in ('{"feasible":true,"feasible":true}', '{"feasible":true',
                          '{"feasible":true,"computed_objective_value":NaN}'):
            (self.base / "checker.py").write_text(
                CHECKER.rsplit("args.result_path.write_text", 1)[0] +
                f"args.result_path.write_text({malformed!r})\n")
            rows = choose.evaluate(self.root, self.slug, self.source)
            self.assertTrue(all(r.get("checker_status") == "malformed-report" for r in rows), rows)
            self.assertNotIn("recommendation", checker_intake.assessment(rows, "qualification"))

    def test_slow_floor_diagnosed_from_full_failure(self):
        self.fixture()
        self.source.write_text(self.source.read_text().replace(
            "def floor(instance):", "def floor(instance):\n    import time\n    time.sleep(1.1)"))
        rows = choose.evaluate(self.root, self.slug, self.source)
        self.assertIn("timeout", rows[0]["error"])
        self.assertEqual(rows[1]["checker_status"], "missing-objective", rows)
        self.assertTrue(all("error" in row for row in rows))

    def test_rejected_worker_output_is_never_a_verdict(self):
        self.fixture(', "computed_objective_value": 1')
        self.source.write_text(self.source.read_text().replace('return {"pick": 1,',
            'raise ValueError("missing-objective")\n    return {"pick": 1,'))
        rows = choose.evaluate(self.root, self.slug, self.source)
        self.assertTrue(all("error" in row for row in rows))
        self.assertEqual(checker_intake.assessment(rows, "qualification"), {"status": "unverified"})


if __name__ == "__main__":
    unittest.main()
