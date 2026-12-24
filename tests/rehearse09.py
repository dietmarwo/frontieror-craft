"""Exercise the rehearsal path with original synthetic tasks."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import rehearse
import round as workflow
import sample
from supervisor09 import CHECKER, FLOOR


class RehearsalTests(unittest.TestCase):
    def test_exact_holdout_selection(self):
        names = list(sample.INSTANCES.values())
        ids = [f"synthetic{index:02d}" for index in range(30)]
        reserved = {sha256(slug.encode()).hexdigest() for slug in ids}
        options = dict(task_count=30, per_category=None, class_count=None, limits=(10, 60), slate="holdout")
        with TemporaryDirectory() as directory:
            work = Path(directory)
            tasks = {}
            for slug in ids:
                root = work / "inputs" / slug
                task = dict(slug=slug, instances=names, checker="checker.py",
                            objective="minimize", seconds=300)
                workflow.save(root / "task.json", task)
                (root / "checker.py").write_text(CHECKER)
                for name in names:
                    (root / name).write_text("{}")
                tasks[slug] = dict(benchmark_id=slug, public=True, practice=False, category="toy",
                                   formulation="binary", references=dict.fromkeys(names, 4))
            catalog = dict(dataset=sample.DATASET, revision=sample.REVISION, tasks=tasks)
            with patch.object(sample, "RESERVED", reserved), patch.object(
                    workflow, "verify_work", side_effect=lambda _: {"problems": dict.fromkeys(tasks)}):
                _, queue, _, _ = rehearse.selection(work, catalog, **options)
                self.assertEqual(len(queue), 360)
                self.assertEqual({row[:3] for row in queue},
                                 {(slug, name, limit) for slug in ids for name in names for limit in (10, 60)})
                with self.assertRaisesRegex(ValueError, "pinned benchmark revision"):
                    rehearse.selection(work, {**catalog, "revision": "other"}, **options)
                for wrong_slug in (ids[0].upper(), "unreserved"):
                    removed = tasks.pop(ids[-1])
                    tasks[wrong_slug] = {**removed, "benchmark_id": wrong_slug}
                    with self.assertRaises(ValueError):
                        rehearse.selection(work, catalog, **options)
                    del tasks[wrong_slug]
                    tasks[ids[-1]] = removed

                tasks[ids[0]]["benchmark_id"] = "synthetic99"
                with self.assertRaisesRegex(ValueError, "must match their workspace slugs"):
                    rehearse.selection(work, catalog, **options)
                tasks[ids[0]]["benchmark_id"] = ids[0]
                with self.assertRaisesRegex(ValueError, "complete frozen set"), \
                        patch.object(sample, "RESERVED", reserved | {"0" * 64}):
                    rehearse.selection(work, catalog, **options)
                ordinary = {**options, "slate": None}
                with self.assertRaisesRegex(ValueError, "Reserved tasks need --slate holdout"):
                    rehearse.selection(work, catalog, **ordinary)
                for reserved_name, name, refused in (
                    (ids[-1], "synthetic99", True), ("other", "OTHER", True), ("other", 7, False),
                ):
                    with self.subTest(name=name), patch.object(sample, "RESERVED", {sample.id_digest(reserved_name)}):
                        tasks[ids[-1]]["benchmark_id"] = name
                        if refused:
                            with self.assertRaisesRegex(ValueError, "Reserved tasks need --slate holdout"):
                                rehearse.selection(work, catalog, **ordinary)
                        else:
                            self.assertEqual(len(rehearse.selection(work, catalog, **ordinary)[1]), 360)
                tasks[ids[-1]]["benchmark_id"] = ids[-1]

                root = work / "inputs" / ids[-1]
                task = json.loads((root / "task.json").read_text())
                task["instances"] = names[:-1] + ["extra.json"]
                workflow.save(root / "task.json", task)
                tasks[ids[-1]]["references"] = dict.fromkeys(task["instances"], 4)
                (root / names[-1]).rename(root / "extra.json")
                with self.assertRaisesRegex(ValueError, "published instance filenames"):
                    rehearse.selection(work, catalog, **options)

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

    def test_replay_scoring_errors_never_pass(self):
        item = ("toy", "input.json", 10, "check.py", "minimize", 1)
        with patch.object(workflow, "case", return_value=dict(independent_checker=True, objective=1)):
            for bad in (None, float("nan"), True):
                result = rehearse.execute(None, (*item[:-1], bad))
                self.assertIn("error", result)
                self.assertFalse(result["accepted"])
                self.assertEqual(result["score"], 0)
            self.assertIn("error", rehearse.execute(None, (*item[:4], "best", 1)))
            for problem in (ArithmeticError("failed"), lambda *_: float("inf")):
                with patch.object(rehearse, "score", side_effect=problem):
                    result = rehearse.execute(None, item)
                    self.assertIn("error", result)
                    self.assertFalse(result["accepted"])
                    self.assertEqual(result["score"], 0)
            self.assertTrue(rehearse.execute(None, item)["accepted"])
        with patch.object(workflow, "case", return_value=dict(independent_checker=False, objective=1)):
            self.assertFalse(rehearse.execute(None, item)["accepted"])

    def test_reference_ratios(self):
        cases = [(10, 5, "minimize", 0.5), (-5, -10, "minimize", 0.5),
                 (-10, -5, "maximize", 0.5), (0, 0, "maximize", 1),
                 (-1, 0, "maximize", 0), (1, 0, "maximize", 2),
                 (30, 10, "maximize", 2), (5e-324, 1e308, "minimize", 2),
                 (-5e-324, -1e308, "minimize", 0)]
        for value, reference, sense, expected in cases:
            self.assertEqual(rehearse.score(value, reference, sense), expected)


if __name__ == "__main__":
    unittest.main()
