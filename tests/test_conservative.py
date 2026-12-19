"""Qualification regressions for the optional conservative timing profile."""

import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from assemble import assemble
import auto
import round as workflow
from round_replay import ALGORITHM, CHECKER, starter_fixture
from timing import CONSERVATIVE_10S, elapsed_targets


class ConservativeTiming(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "source.py"
        self.source.write_text("""def floor(instance):
    return {"value": instance["value"], "objective_value": instance["value"]}

def improve(instance, start, deadline, publish):
    return "exhausted"

def validate(instance, answer):
    return {"feasible": answer["value"] == instance["value"],
            "computed_objective_value": answer["value"]}
""", encoding="utf-8")

    def assemble(self, name, profile=None, *, floor_only=False):
        target = self.root / name
        assemble(self.source, None, target, timing_profile=profile, stage1_floor_only=floor_only)
        return target

    def test_profile_is_explicit_and_regeneratable(self):
        normal = self.assemble("normal.py")
        conservative = self.assemble("conservative.py", CONSERVATIVE_10S)
        replay = self.assemble("replay.py", CONSERVATIVE_10S)
        self.assertNotEqual(conservative.read_bytes(), normal.read_bytes())
        self.assertEqual(conservative.read_bytes(), replay.read_bytes())
        self.assertEqual(normal.read_bytes(), self.assemble("normal_again.py").read_bytes())
        with self.assertRaisesRegex(ValueError, "Unknown timing profile"):
            self.assemble("unsupported.py", "extra")
        self.assertFalse((self.root / "unsupported.py").exists())

    def test_standalone_and_framework_targets_agree(self):
        default = runpy.run_path(str(self.assemble("default.py")))
        tuned = runpy.run_path(str(self.assemble("tuned.py", CONSERVATIVE_10S)))
        self.assertEqual(default["elapsed_targets"](10), (6.75, 8.25))
        self.assertEqual(tuned["elapsed_targets"](10), (5.75, 7.25))
        self.assertAlmostEqual(5.75 - tuned["finish_allowance"](10, 0), 5.6)
        for limit in (1, 9.9, 10, 10.1, 60, 300, 420):
            with self.subTest(limit=limit):
                self.assertEqual(default["elapsed_targets"](limit), elapsed_targets(limit))
                self.assertEqual(tuned["elapsed_targets"](limit),
                                 elapsed_targets(limit, CONSERVATIVE_10S))
                if limit != 10:
                    self.assertEqual(tuned["elapsed_targets"](limit),
                                     default["elapsed_targets"](limit))

    def solve(self, *, profile=CONSERVATIVE_10S, floor_only=False):
        wrapper = self.assemble("tuned.py", profile, floor_only=floor_only)
        instance = self.root / "instance.json"
        instance.write_text('{"value": 42}', encoding="utf-8")
        output = self.root / "output.json"
        process = subprocess.run(
            [sys.executable, "-B", str(wrapper), "--problem", "test",
             "--instance", str(instance), "--output", str(output), "--time-limit", "10"],
            capture_output=True, check=True, text=True, timeout=8,
        )
        rows = (json.loads(line) for line in process.stderr.splitlines() if line.startswith("{"))
        events = {row["event"]: row for row in rows}
        return events, json.loads(output.read_bytes())

    def test_entry_point_publishes_checked_floor_with_conservative_targets(self):
        events, output = self.solve()
        self.assertAlmostEqual(events["budget"]["soft"], 5.75)
        self.assertAlmostEqual(events["budget"]["hard"], 7.25)
        self.assertLessEqual(events["runtime"]["search_s"], 5.600001)
        self.assertEqual(events["child_exit"]["remaining_pids"], [])
        self.assertEqual(output, {"value": 42, "objective_value": 42})

    def test_retry_keeps_the_checked_floor(self):
        source = self.source.read_text(encoding="utf-8")
        source = source.replace("def floor(instance):", """def floor(instance):
    if not FLOOR_ONLY:
        raise ValueError("first child failed before it published")""")
        self.source.write_text(source, encoding="utf-8")
        events, output = self.solve()
        self.assertIn("retry_floor", events)
        self.assertEqual(events["runtime"]["reason"], "floor_only")
        self.assertLess(events["runtime"]["last_s"], 7.25)
        self.assertTrue(events["child_exit"]["floor_only"])
        self.assertEqual(events["child_exit"]["remaining_pids"], [])
        self.assertEqual(output, {"value": 42, "objective_value": 42})

    def test_floor_only_build_uses_conservative_targets(self):
        source = self.source.read_text(encoding="utf-8")
        source = source.replace('return "exhausted"', 'raise AssertionError("improve should not run")')
        self.source.write_text(source, encoding="utf-8")
        events, output = self.solve(floor_only=True)
        self.assertAlmostEqual(events["budget"]["soft"], 5.75)
        self.assertAlmostEqual(events["budget"]["hard"], 7.25)
        self.assertEqual(events["runtime"]["reason"], "floor_only")
        self.assertTrue(events["child_exit"]["floor_only"])
        self.assertEqual(output, {"value": 42, "objective_value": 42})

    def test_faster_default_wrapper_cannot_pass_as_conservative(self):
        events, _ = self.solve(profile=None)
        log = "\n".join(map(json.dumps, events.values()))
        report = workflow.runtime_report(log, 10, 1, timing_profile=CONSERVATIVE_10S)
        self.assertFalse(report["safe"])
        self.assertIn("conservative timing profile", report["reason"])

    def test_round_replay_binds_task_and_archive(self):
        root = self.root / "round"
        data = self.root / "data"
        starter_fixture(data)
        instances = data / "problems" / "toy" / "instances"
        index = workflow.flow.read(instances / "index.json")
        index.append({"id": "long", "name": "long", "file": "long.json", "time_limit_s": 60})
        workflow.save(instances / "index.json", index)
        workflow.save(instances / "long.json", {"value": 8})
        workflow.starter_intake(data, root)
        task_path = root / "inputs" / "toy" / "task.json"
        task = workflow.flow.read(task_path)
        task["timing_profile"] = CONSERVATIVE_10S
        workflow.save(task_path, task)
        request = workflow.training_request(root, "toy", "candidate")
        workflow.save(root / "exchange" / "toy" / "request.json", request)
        generation = root / "generation" / "toy.py"
        generation.parent.mkdir()
        generation.write_text(ALGORITHM, encoding="utf-8")
        lock = workflow.freeze(root, "fixture")
        self.assertIn("timing.py", lock["framework"])
        work = self.root / "replay"
        report = workflow.replay(root, work)
        self.assertTrue(report["passed"], report)
        targets = {10: (5.75, 7.25), 60: (51.75, 55.75)}
        self.assertEqual({row["limit"] for row in report["problems"]["toy"]}, set(targets))
        for row in report["problems"]["toy"]:
            runtime = row["runtime"]
            self.assertTrue(runtime["safe"])
            self.assertEqual((runtime["soft_s"], runtime["hard_s"]), targets[row["limit"]])
        wrapper = work / "algorithms" / "toy" / "solve.py"
        with ZipFile(work / "candidate.zip") as archive:
            self.assertEqual(archive.read("toy/solve.py"), wrapper.read_bytes())
        self.assertEqual(workflow.flow.sha(wrapper), lock["problems"]["toy"]["algorithm_sha256"])
        del task["timing_profile"]
        workflow.save(task_path, task)
        with self.assertRaisesRegex(ValueError, "input inventory changed"):
            workflow.replay(root, self.root / "tampered")

    def test_automatic_floor_fallback_uses_profile(self):
        root = self.root / "auto"
        task_dir = root / "inputs" / "toy"
        workflow.save(task_dir / "task.json", {
            "slug": "toy", "statement": "Copy the supplied value.", "objective": "maximize",
            "checker": "checker.py", "instances": ["one.json"], "seconds": 10,
            "timing_profile": CONSERVATIVE_10S,
        })
        workflow.save(task_dir / "one.json", {"value": 7})
        (task_dir / "checker.py").write_text(CHECKER, encoding="utf-8")
        settings = auto.settings_for(root, attempts=1)
        floor = auto.batch(root, settings)["toy"]
        self.assertEqual(floor["status"], "awaiting_reply", floor)
        self.source.write_text(ALGORITHM, encoding="utf-8")
        auto.record(root, settings, "toy", floor["request_id"], self.source, "fixture")
        candidate = auto.batch(root, settings)["toy"]
        self.assertEqual(candidate["status"], "awaiting_reply", candidate)
        self.source.write_text("pass\n", encoding="utf-8")
        auto.record(root, settings, "toy", candidate["request_id"], self.source, "fixture")
        selected = auto.batch(root, settings)["toy"]
        self.assertEqual(selected["winner"], "floor", selected)
        built = self.root / "built"
        auto.build(root, built)
        self.assertEqual(auto.verify(built)["status"], "verified")
        preflight = workflow.flow.read(built / "replay" / "preflight.json")
        runtime = preflight["problems"]["toy"][0]["runtime"]
        self.assertEqual((runtime["soft_s"], runtime["hard_s"]), (5.75, 7.25))


if __name__ == "__main__":
    unittest.main()
