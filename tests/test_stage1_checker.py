"""Exercise explicit Stage 1 floor selection with a feasibility-only checker."""
from contextlib import redirect_stdout
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from test_qualification import flow, populate_qualification, profile
import auto
import choose
import deployment
import qualification
import stage1


SOURCE = """def floor(instance):
    return {"pick": 1, "objective_value": instance["values"][1]}

def improve(instance, start, deadline, publish):
    raise AssertionError("floor-only runtime must skip improve")

def validate(instance, answer):
    return {"feasible": True, "computed_objective_value": instance["values"][answer["pick"]]}
"""

CHECKER = """import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for argument in ("instance_path", "solution_path", "result_path"):
    parser.add_argument("--" + argument, type=Path, required=True)
args = parser.parse_args()
instance = json.loads(args.instance_path.read_bytes())
answer = json.loads(args.solution_path.read_bytes())
feasible = answer["pick"] == 1 and answer["objective_value"] == instance["values"][1]
args.result_path.write_text(json.dumps({"feasible": feasible}))
"""


class Stage1Checker(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        self.root = self.workspace / "round"
        self.slug = "case_00"
        self.base = self.root / "inputs" / self.slug
        self.source = self.workspace / "floor.py"
        self.source.write_text(SOURCE)

    def init_task(self, *, enabled=True, assets=False):
        self.base.mkdir(parents=True, exist_ok=True)
        task = {"slug": self.slug, "instances": ["fixture.json"], "checker": "checker.py",
                "seconds": 10, "objective": "minimize", "stage1_floor_only": enabled}
        if assets:
            task["checker_assets"] = ["data.txt"]
            (self.base / "data.txt").write_text("checker asset")
        flow.save(self.base / "task.json", task)
        flow.save(self.base / "fixture.json", {"values": [3, 1]})
        (self.base / "checker.py").write_text(CHECKER)
        return task

    def test_missing_objective_requires_floor_opt_in(self):
        task = self.init_task(enabled=False)
        self.assertTrue(all("error" in row for row in choose.evaluate(self.root, self.slug, self.source)))
        task["stage1_floor_only"] = True
        flow.save(self.base / "task.json", task)
        rows = choose.evaluate(self.root, self.slug, self.source)
        self.assertEqual(len(rows), 2, rows)
        self.assertTrue(all(row.get("objective_evidence") == "feasibility-only" for row in rows), rows)
        self.assertEqual(rows[-1]["runtime"]["reason"], "floor_only")
        self.assertEqual(rows[-1]["runtime"]["count"], 1)
        self.assertEqual(choose.choose(task, {"candidate": rows})["winner"], None)
        self.assertEqual(choose.choose(task, {"floor": rows, "candidate": rows})["winner"], "floor")
        rows[0].pop("objective_evidence")
        self.assertEqual(choose.choose(task, {"floor": rows})["winner"], None)
        with self.assertRaisesRegex(ValueError, "qualification deployment"):
            deployment.roster(self.root, "final", [self.slug])
        for verdict in ("False", "1"):
            (self.base / "checker.py").write_text(CHECKER.replace('{"feasible": feasible}',
                                                                  '{"feasible": ' + verdict + '}'))
            self.assertTrue(all("error" in row for row in choose.evaluate(self.root, self.slug, self.source)))
        (self.base / "checker.py").write_text(CHECKER)
        self.source.write_text(SOURCE.replace(', "objective_value": instance["values"][1]', ""))
        self.assertTrue(all("error" in row for row in choose.evaluate(self.root, self.slug, self.source)))

    def test_external_checker_rejects_all_invalid_reports(self):
        self.init_task(assets=True)
        report_file = self.workspace / "report.json"
        for content in ('{}', '[]', '{"feasible":false}', '{"feasible":1}', '{"feasible":true',
                        '{"feasible":false,"feasible":true}', '{"feasible":true,"rehearsal_only":true}',
                        '{"feasible":true,"computed_objective_value":null}',
                        '{"feasible":true,"computed_objective_value":true}',
                        '{"feasible":true,"computed_objective_value":"1"}',
                        '{"feasible":true,"computed_objective_value":2}',
                        '{"feasible":true,"computed_objective_value":NaN}',
                        '{"feasible":true,"computed_objective_value":1e999}'):
            with self.subTest(report=content):
                report_file.write_text(content)
                with self.assertRaises(ValueError):
                    stage1.checker_objective_report(stage1.read_checker_report(report_file), 1,
                                                    allow_missing=True)
                (self.base / "checker.py").write_text(
                    CHECKER.rsplit("args.result_path.write_text", 1)[0] +
                    f"args.result_path.write_text({content!r})\n")
                rows = choose.evaluate(self.root, self.slug, self.source)
                self.assertEqual(len(rows), 2, rows)
                self.assertTrue(all("error" in row for row in rows), rows)
        (self.base / "checker.py").write_text(CHECKER.replace(
            '{"feasible": feasible}', '{"feasible": feasible, "computed_objective_value": 1}'))
        rows = choose.evaluate(self.root, self.slug, self.source)
        self.assertTrue(all(row.get("objective_evidence") == "computed" for row in rows), rows)
        (self.base / "checker.py").write_text(CHECKER)
        rows = choose.evaluate(self.root, self.slug, self.source)
        self.assertTrue(all(row.get("objective_evidence") == "feasibility-only" for row in rows), rows)

    def test_qualification_build_and_handoff(self):
        populate_qualification(self.root)
        task = self.init_task()
        for old in self.base.glob("sample-*.json"):
            old.unlink()
        slugs = sorted(path.name for path in (self.root / "inputs").iterdir())
        qualification.prepare(self.root, profile(), "qualification", 1, slugs, attempts=1)
        settings = auto.settings_for(self.root)
        pending = auto.batch(self.root, settings, floor_only=True)[self.slug]
        self.assertEqual(pending["status"], "awaiting_reply")
        auto.record(self.root, settings, self.slug, pending["request_id"], self.source, "fixture")
        result = auto.batch(self.root, settings)[self.slug]
        self.assertEqual(result["winner"], "floor")
        self.assertFalse((self.root / "automation" / self.slug / "candidate-1").exists())
        archive = self.workspace / "bundle"
        with redirect_stdout(io.StringIO()):
            receipt = auto.build(self.root, archive)
        handoff = qualification.handoff(archive)
        self.assertEqual(handoff["archive_sha256"], receipt["archive_sha256"])
        self.assertTrue(handoff["risks"][self.slug]["stage1_floor_only"])
        self.assertEqual(handoff["risks"][self.slug]["objective_evidence"], ["feasibility-only"])
        frozen_task = archive / "frozen" / "inputs" / self.slug / "task.json"
        self.assertEqual(flow.read(frozen_task), task)
        with zipfile.ZipFile(archive / handoff["archive"]) as saved:
            source = saved.read(self.slug + "/solve.py")
        self.assertIn(b"_child = _stage1_child", source)
        self.assertNotIn(b"rehearsal_adapter", source)


if __name__ == "__main__":
    unittest.main()
