"""Exercise the rehearsal path with original synthetic tasks."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import rehearse
import round as workflow
from supervisor09 import CHECKER, FLOOR


class RehearsalTests(unittest.TestCase):
    def test_atomic_report_and_fail_closed_coverage(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "source"
            work = base / "work"
            slug = "original_toy"
            inputs = root / "inputs" / slug
            inputs.mkdir(parents=True)
            inputs.joinpath("minimum.json").write_text('{"minimum":4}')
            inputs.joinpath("checker.py").write_text(CHECKER)
            task = dict(slug=slug, instances=["minimum.json"], checker="checker.py",
                        objective="minimize", seconds=10)
            workflow.save(inputs / "task.json", task)
            workflow.save(root / "exchange" / slug / "request.json", {"task": task})
            (root / "generation").mkdir()
            (root / "generation" / (slug + ".py")).write_text(FLOOR + "    return\n")
            workflow.freeze(root, "synthetic")
            self.assertTrue(workflow.replay(root, work)["passed"])

            catalog = base / "catalog.json"
            report = base / "report.json"
            document = dict(dataset=rehearse.DATASET, revision="toy-fixture",
                            tasks={slug: dict(benchmark_id="original_toy", public=True,
                                              practice=False, category="toy", formulation="binary",
                                              references={"minimum.json": 4})})
            workflow.save(catalog, document)
            proc = subprocess.run([sys.executable, "-B", rehearse.__file__, work, catalog, report],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("24 benchmark tasks", json.loads(report.read_text())["error"])

            options = dict(task_count=1, per_category=1, class_count=1, instance_count=1)
            result = rehearse.rehearse(work, catalog, report, 2, **options)
            self.assertTrue(result["passed"])
            self.assertEqual(result["mean_reference_score"], 1)
            self.assertEqual(result["accepted_runs"], 3)
            self.assertEqual(result["spend_unknown_tasks"], [slug])
            self.assertEqual(set(result["runs_by_limit"]), {"10", "60", "300"})

            self.assertEqual(result["by_class"]["toy"]["60"]["score"], 1)
            self.assertEqual(result["by_class"]["toy"]["300"]["accepted"], 1)
            lock, cases, _, _ = rehearse.selection(work, document, task_count=1, instance_count=1,
                                                    class_count=None, per_category=None, limits=(10, 60))
            self.assertEqual([r[2] for r in cases], [10, 60])
            with self.assertRaisesRegex(ValueError, "Incorrect slate size"):
                rehearse.selection(work, document, slate="holdout", **options)

            document["tasks"][slug]["practice"] = True
            workflow.save(catalog, document)
            result = rehearse.rehearse(work, catalog, report, 2, **options)
            self.assertFalse(result["passed"])
            self.assertEqual(result["results"], [])

    def test_reference_ratios(self):
        cases = [(10, 5, "minimize", 0.5), (-5, -10, "minimize", 0.5),
                 (-10, -5, "maximize", 0.5), (0, 0, "maximize", 1),
                 (-1, 0, "maximize", 0), (1, 0, "maximize", 2),
                 (30, 10, "maximize", 2)]
        for value, reference, sense, expected in cases:
            self.assertEqual(rehearse.score(value, reference, sense), expected)


if __name__ == "__main__":
    unittest.main()
