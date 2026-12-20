"""Exercise paired replay with local synthetic solvers and a standalone checker."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import discovery_replay as replay


_SOLVER = """
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

parser = argparse.ArgumentParser()
parser.add_argument("--problem")
parser.add_argument("--instance", type=Path)
parser.add_argument("--output", type=Path)
parser.add_argument("--time-limit", type=float)
args = parser.parse_args()
assert args.problem == "synthetic"
data = json.loads(args.instance.read_text())
if SLOT == 1:
    if data.get("action") == "malformed":
        args.output.write_text("{")
        sys.exit(0)
    if data.get("action") == "late":
        time.sleep(15)
    if data.get("action") == "orphan":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"],
                                 start_new_session=True)
        Path(data["marker"]).write_text(str(child.pid))
    if data.get("action") == "modify":
        args.instance.write_text("{}")
cost = data["values"][SLOT] + (SLOT if data.get("action") == "wrong-cost" else 0)
args.output.write_text(json.dumps({"choice": SLOT, "objective_value": cost}))
"""

_CHECKER = """
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for field in ("instance_path", "solution_path", "result_path"):
    parser.add_argument("--" + field, type=Path)
args = parser.parse_args()
values = json.loads(args.instance_path.read_text())["values"]
answer = json.loads(args.solution_path.read_text())
slot = answer["choice"]
feasible = type(slot) is int and 0 <= slot < len(values)
args.result_path.write_text(json.dumps({"feasible": feasible,
                                       "computed_objective_value": values[slot] if feasible else None}))
"""


class PairedReplay(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bank_path = self.root / "bank.json"
        self.request = {"problem": {"slug": "synthetic"}, "phase": "development", "round": 1}
        for arm, slot in (("base", 0), ("trial", 1)):
            source = self.root / f"{arm}.py"
            source.write_text(f"SLOT = {slot}\n" + _SOLVER)
            self.request[arm] = str(source)
        (self.root / "checker.py").write_text(_CHECKER)

    def case(self, name, *, action=None, limit=4):
        data = {"values": [24, 19], "action": action, "marker": str(self.root / f"{name}.pid")}
        path = self.root / f"{name}.json"
        path.write_text(json.dumps(data))
        return {"path": path.name, "case": name, "family": "synthetic", "seed": 13, "limit": limit}

    def bank(self, cases, **panels):
        bank = {"checker": "checker.py", "panels": {"development:1": cases, **panels}}
        self.bank_path.write_text(json.dumps(bank))

    def test_cli_evaluates_and_hashes_checked_arms(self):
        item = self.case("valid")
        self.bank([item])
        run = subprocess.run(
            [sys.executable, "-B", replay.__file__, str(self.bank_path)],
            input=json.dumps(self.request), text=True, capture_output=True, timeout=20, check=True,
        )
        result = json.loads(run.stdout)
        [row] = result["rows"]
        self.assertEqual(row["case"], "valid")
        self.assertEqual(row["seed"], item["seed"])
        for label, path in (
            ("input", item["path"]), ("checker", "checker.py"), ("base", "base.py"), ("trial", "trial.py")
        ):
            record = row if label == "input" else result
            self.assertEqual(record[f"{label}_sha256"], hashlib.sha256((self.root / path).read_bytes()).hexdigest())
        for arm, cost in (("base", 24), ("trial", 19)):
            verdict = row[arm]
            self.assertEqual(verdict["cost"], cost)
            self.assertTrue(verdict["valid"] and verdict["clean"])
            self.assertLess(verdict["wall"], item["limit"])

    def test_preserves_unsafe_trials_as_failed_pairs(self):
        cases = [self.case(name, action=name, limit=1 if name == "late" else 4)
                 for name in ("malformed", "wrong-cost", "orphan", "late", "modify")]
        self.bank(cases)
        report = replay.evaluate(self.request, self.bank_path)
        self.assertEqual(len(report["rows"]), len(cases))
        for row in report["rows"]:
            with self.subTest(case=row["case"]):
                self.assertTrue(row["base"]["valid"])
                self.assertFalse(row["trial"]["valid"])
                self.assertFalse(row["trial"]["clean"])
                self.assertIsNone(row["trial"]["cost"])
                if row["case"] == "late":
                    self.assertGreaterEqual(row["trial"]["wall"], row["limit"])
        pid = int((self.root / "orphan.pid").read_text())
        self.assertFalse(Path(f"/proc/{pid}").exists())
        self.assertEqual(json.loads((self.root / "modify.json").read_text())["action"], "modify")

    def test_panel_selection_and_alternating_arm_order(self):
        cases = [self.case("case-a"), self.case("case-b"), self.case("case-c")]
        self.bank([], **{"challenge:2": cases[:2], "holdout:0": cases})
        orders = []

        def run_jobs(jobs, **options):
            orders.append([job["arm"] for job in jobs])
            self.assertEqual(jobs[0]["instance"], jobs[1]["instance"])
            self.assertEqual(options["threads"], 1)
            for job in jobs:
                yield job, dict(ok=True, independent_checker=True, checker_status="computed",
                                elapsed_s=0.25, objective=20)

        with patch.object(replay.race_workers, "run_jobs", side_effect=run_jobs):
            challenge = replay.evaluate(self.request | {"phase": "challenge", "round": 2}, self.bank_path)
            holdout = replay.evaluate(self.request | {"phase": "holdout", "round": 9}, self.bank_path)

        self.assertEqual([row["case"] for row in challenge["rows"]], ["case-a", "case-b"])
        self.assertEqual([row["case"] for row in holdout["rows"]], ["case-a", "case-b", "case-c"])
        self.assertEqual(orders, [["base", "trial"], ["trial", "base"], ["base", "trial"],
                                  ["trial", "base"], ["base", "trial"]])

    def test_parallel_replay_can_schedule_sixteen_mock_slots_in_panel_order(self):
        cases = [self.case(f"case-{i}") for i in range(8)]
        self.bank(cases)
        workers = replay.race_workers
        affinity = set(range(20, 36))
        available = workers.MEMORY_RESERVE + 16 * 32 * workers.MIB

        def launch(job, cpus, search_threads):
            self.assertEqual(search_threads, 1)
            self.assertEqual(len(cpus), 1)
            index = int(Path(job["instance"]).stem.split("-")[1])
            cost = index + (24 if job["arm"] == "base" else 19)
            return dict(ok=True, independent_checker=True, checker_status="computed",
                        elapsed_s=0.25, objective=cost)

        with (
            patch.object(workers.os, "sched_getaffinity", return_value=affinity),
            patch.object(workers, "_available_memory", return_value=available),
            patch.object(workers, "_launch", side_effect=launch) as starts,
        ):
            result = replay.evaluate(self.request | {"host_cpus": 16, "job_mib": 32}, self.bank_path)
        self.assertEqual(starts.call_count, 16)
        self.assertEqual({call.args[1][0] for call in starts.call_args_list}, affinity)
        self.assertEqual([row["case"] for row in result["rows"]], [item["case"] for item in cases])
        self.assertEqual([row["trial"]["cost"] for row in result["rows"]], list(range(19, 27)))

    def test_parallel_replay_isolates_identically_named_inputs_and_arms(self):
        cases = [self.case("rewritten", action="modify"), self.case("untouched")]
        for index, item in enumerate(cases):
            source = self.root / item["path"]
            data = json.loads(source.read_text())
            if index == 1:
                data["values"] = [38, 27]
            folder = self.root / item["case"]
            folder.mkdir()
            path = folder / "input.json"
            path.write_text(json.dumps(data))
            item["path"] = str(path.relative_to(self.root))
        self.bank(cases)
        result = replay.evaluate(self.request | {"host_cpus": 2, "job_mib": 32}, self.bank_path)
        first, second = result["rows"]
        self.assertEqual(first["base"]["cost"], 24)
        self.assertFalse(first["trial"]["valid"])
        self.assertEqual(second["base"]["cost"], 38)
        self.assertEqual(second["trial"]["cost"], 27)
        for item, row in zip(cases, result["rows"]):
            self.assertEqual(row["input_sha256"],
                             hashlib.sha256((self.root / item["path"]).read_bytes()).hexdigest())

    def test_worker_capacity_default_affinity_and_memory_limits(self):
        workers = replay.race_workers
        jobs = [{"id": i} for i in range(16)]
        with (
            patch.object(workers.os, "sched_getaffinity", return_value=set(range(16))) as affinity,
            patch.object(workers, "_available_memory", return_value=32 * 1024 * workers.MIB) as memory,
            patch.object(workers, "_launch", return_value={"ok": True}) as launch,
        ):
            completed = list(workers.run_jobs(jobs, threads=16, cpus_per_job=1))
            self.assertCountEqual([job for job, _ in completed], jobs)
            self.assertEqual({call.args[1][0] for call in launch.call_args_list}, set(range(8)))

            launch.reset_mock()
            affinity.return_value = {10, 11, 12, 13, 14}
            list(workers.run_jobs(jobs, threads=16, capacity=16))
            self.assertEqual({call.args[1] for call in launch.call_args_list}, {(10, 11), (12, 13)})

            launch.reset_mock()
            memory.return_value = workers.MEMORY_RESERVE + 31 * workers.MIB
            completed = list(workers.run_jobs(jobs, threads=16, capacity=16, job_mib=32))
            launch.assert_not_called()
            self.assertEqual([job for job, _ in completed], jobs)
            self.assertTrue(all(not result["ok"] for _, result in completed))

    def test_invalid_parallel_budgets_fail_before_launch(self):
        self.bank([self.case("valid")])
        with patch.object(replay.race_workers, "run_jobs") as launch:
            for change, field in (
                ({"host_cpus": True}, "host_cpus"),
                ({"host_cpus": 1, "cpus": 2}, "host_cpus"),
                ({"job_mib": 0}, "job_mib"),
                ({"job_mib": 32.0}, "job_mib"),
            ):
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, field):
                    replay.evaluate(self.request | change, self.bank_path)
            launch.assert_not_called()

    def test_entire_panel_is_validated_before_any_launch(self):
        valid = self.case("valid")
        self.bank([valid, dict(valid)])
        with patch.object(replay.race_workers, "run_jobs") as launch:
            with self.assertRaisesRegex(ValueError, "duplicates"):
                replay.evaluate(self.request, self.bank_path)
            launch.assert_not_called()

    def test_bank_paths_must_stay_inside_the_bank_directory(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        stray = Path(outside.name) / "stray.json"
        stray.write_text(json.dumps({"values": [24, 19]}))
        (self.root / "link.json").symlink_to(stray)
        valid = self.case("valid")
        escapes = (str(stray), str(Path("..") / Path(outside.name).name / "stray.json"), "link.json")
        with patch.object(replay.race_workers, "run_jobs") as launch:
            for path in escapes:
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "case bank"):
                    self.bank([valid | {"path": path}])
                    replay.evaluate(self.request, self.bank_path)
            self.bank([valid])
            bank = json.loads(self.bank_path.read_text()) | {"checker": str(self.root / "checker.py")}
            self.bank_path.write_text(json.dumps(bank))
            with self.assertRaisesRegex(ValueError, "case bank"):
                replay.evaluate(self.request, self.bank_path)
            launch.assert_not_called()

    def test_missing_panel_or_relative_solver_raises(self):
        self.bank([])
        with self.assertRaisesRegex(ValueError, "nonempty panel"):
            replay.evaluate(self.request, self.bank_path)
        with self.assertRaisesRegex(ValueError, "absolute path"):
            replay.evaluate(self.request | {"trial": "trial.py"}, self.bank_path)


if __name__ == "__main__":
    unittest.main()
