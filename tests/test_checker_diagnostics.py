"""Checker contract diagnostics must never turn a failed trial into a selection."""
from contextlib import redirect_stdout
import io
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
            (', "result": {"computed_objective_value": 1}', "alternate-objective-key"),
            (', "rehearsal_only": True', "rehearsal-adapter"),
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
        for other in ("computed", "infeasible", "malformed-report",
                      "objective-mismatch", "null-objective", "alternate-objective-key"):
            mixed = rows + [{"checker_status": other}]
            self.assertNotIn("recommendation", checker_intake.assessment(mixed, "qualification"))
        warned = checker_intake.assessment(
            rows + [{"checker_status": "missing-objective", "checker_warning": "feasible-with-violations"}],
            "qualification")
        self.assertNotIn("recommendation", warned)
        self.assertEqual(warned["warnings"], {"feasible-with-violations": 1})
        self.assertIn("lists violations", warned["action"])
        for data in ({"feasible": True, "computed_objective_value": True},
                     {"feasible": True, "rehearsal_only": True}):
            with self.assertRaises(stage1.CheckerIssue):
                stage1.checker_objective_report(data, 1, allow_missing=True)

    def test_floor_only_accepts_similar_keys(self):
        for data in ({"feasible": True, "objective_value": 1}, {"feasible": True, "total_cost": 7}):
            self.assertEqual(stage1.checker_objective_report(data, 1, allow_missing=True), "feasibility-only")
            with self.assertRaisesRegex(stage1.CheckerIssue, "alternate-objective-key"):
                stage1.checker_objective_report(data, 1)
        task = self.fixture(', "total_cost": 3')
        task["stage1_floor_only"] = True
        flow.save(self.base / "task.json", task)
        rows = choose.evaluate(self.root, self.slug, self.source)
        self.assertTrue(rows and all(row.get("objective_evidence") == "feasibility-only" for row in rows), rows)

    SHAPES = (', "violations": None', ', "violations": 0', ', "violations": ""', ', "violations": {}',
              ', "violations": []', ', "gap": float("nan")', ', "bound": float("inf")')
    LISTED = (', "violations": ["capacity"]', ', "violations": {"capacity": 0}', ', "violations": 2')

    def test_feasible_verdict_is_followed_and_listed_violations_only_warn(self):
        """The evaluator follows the verdict, so the wrapper and the gate must publish what main published."""
        for enabled in (False, True):
            for fields in self.SHAPES + self.LISTED:
                with self.subTest(floor_only=enabled, fields=fields):
                    task = self.fixture(', "computed_objective_value": 1' + fields)
                    task["stage1_floor_only"] = enabled
                    flow.save(self.base / "task.json", task)
                    rows = choose.evaluate(self.root, self.slug, self.source)
                    self.assertTrue(rows and all("error" not in row and row["checker_status"] == "computed"
                                                 and row["objective"] == 1 for row in rows), rows)
                    self.assertEqual([row.get("checker_warning") for row in rows],
                                     [("feasible-with-violations" if fields in self.LISTED else None)] * len(rows))
        self.assertIsNone(stage1.verdict_warning({"feasible": False, "violations": ["capacity"]}))
        self.assertIsNone(stage1.verdict_warning([]))

        class Unclear:
            def __bool__(self):
                raise ValueError("ambiguous")
        self.assertEqual(stage1.verdict_warning({"feasible": True, "violations": Unclear()}),
                         "feasible-with-violations")

    def test_listed_violations_withhold_the_recommendation(self):
        self.fixture(', "violations": ["capacity"]', assets=True)
        rows = choose.evaluate(self.root, self.slug, self.source)
        self.assertTrue(all("error" in row and row["checker_status"] == "missing-objective"
                            and row["checker_warning"] == "feasible-with-violations" for row in rows), rows)
        self.assertNotIn("recommendation", checker_intake.assessment(rows, "qualification"))

    def test_listed_violations_reach_status_and_handoff(self):
        populate_qualification(self.root)
        for old in self.base.glob("sample-*.json"):
            old.unlink()
        task = self.fixture(', "violations": ["capacity"]')
        task["stage1_floor_only"] = True
        flow.save(self.base / "task.json", task)
        slugs = sorted(p.name for p in self.base.parent.iterdir())
        qualification.prepare(self.root, profile(), "qualification", 1, slugs, attempts=1)
        settings = auto.settings_for(self.root)
        pending = auto.batch(self.root, settings, floor_only=True)[self.slug]
        auto.record(self.root, settings, self.slug, pending["request_id"], self.source, "fixture")
        self.assertEqual(auto.batch(self.root, settings)[self.slug]["winner"], "floor")
        state = qualification.progress(self.root)["tasks"][self.slug]["checker_runtime"]
        self.assertEqual(state["status"], "feasibility-only")
        self.assertEqual(set(state["warnings"]), {"feasible-with-violations"})
        archive = self.root.parent / "bundle"
        with redirect_stdout(io.StringIO()):
            auto.build(self.root, archive)
        risks = qualification.handoff(archive)["risks"]
        self.assertEqual(risks[self.slug]["checker_warning"], ["feasible-with-violations"])
        self.assertTrue(all("checker_warning" not in risk for slug, risk in risks.items() if slug != self.slug))

    def test_correction_of_a_claim(self):
        """Both wrappers take the checker's recomputation once, also when the first verdict is false."""
        verdicts = ('"feasible": True, "computed_objective_value": 1.0000000000000002, "violations": []',
                    '"feasible": answer["objective_value"] == 1.5, "computed_objective_value": 1.5')
        for enabled in (False, True):
            for verdict in verdicts:
                with self.subTest(floor_only=enabled, verdict=verdict):
                    task = self.fixture()
                    task["stage1_floor_only"] = enabled
                    flow.save(self.base / "task.json", task)
                    (self.base / "checker.py").write_text(CHECKER.replace('"feasible": feasible', verdict))
                    rows = choose.evaluate(self.root, self.slug, self.source)
                    expected = 1.5 if "1.5" in verdict else 1.0000000000000002
                    self.assertTrue(rows and all(row.get("objective") == expected and
                                                 row.get("checker_status") == "computed" for row in rows), rows)

    def test_floor_only_follows_a_feasible_verdict_whatever_the_claim_echo(self):
        for echo in ("None", "7", '"1"'):
            with self.subTest(echo=echo):
                task = self.fixture(', "reported_objective_value": ' + echo)
                self.assertTrue(all(row.get("checker_status") == "invalid-reported-objective"
                                    for row in choose.evaluate(self.root, self.slug, self.source)))
                task["stage1_floor_only"] = True
                flow.save(self.base / "task.json", task)
                rows = choose.evaluate(self.root, self.slug, self.source)
                self.assertTrue(rows and all(row.get("checker_status") == "feasibility-only" for row in rows), rows)

    def test_malformed_report_cannot_trigger_advice(self):
        self.fixture(assets=True)
        for malformed, status in (('{"feasible":true,"feasible":true}', "malformed-report"),
                                  ('{"feasible":true', "malformed-report"),
                                  ('{"feasible":true,"computed_objective_value":NaN}', "malformed-objective"),
                                  ('{"feasible":true,"computed_objective_value":1e999}', "malformed-objective")):
            (self.base / "checker.py").write_text(
                CHECKER.rsplit("args.result_path.write_text", 1)[0] +
                f"args.result_path.write_text({malformed!r})\n")
            rows = choose.evaluate(self.root, self.slug, self.source)
            self.assertTrue(all(r.get("checker_status") == status for r in rows), rows)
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
