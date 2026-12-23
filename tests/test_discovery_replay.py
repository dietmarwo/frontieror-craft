"""Exercise paired replay with local synthetic solvers and a standalone checker."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import discovery_replay as replay
import quiet_acceptance as quiet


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

    def calibrated_bank(self):
        def stratum(name):
            item = self.case(name)
            path = self.root / item["path"]
            return dict(item, stratum="small", input_sha256=hashlib.sha256(path.read_bytes()).hexdigest())

        failure = stratum("witness")
        bank = {
            "checker": "checker.py",
            "distribution_calibration": {
                "mode": "structural",
                "source": "The synthetic problem compares two choices with discrete integer costs.",
                "strata": [{"family": "synthetic", "stratum": "small", "features": [
                    {"path": ["values"], "measure": "length", "min": 2, "max": 2},
                ]}],
            },
            "panels": {
                "calibration:0": [stratum("calibration")],
                "development:1": [stratum("development")],
                "challenge:1": [stratum("challenge")],
                "holdout:0": [stratum("holdout")],
                "failure:1": [failure, dict(failure, seed=14)],
            },
        }
        self.bank_path.write_text(json.dumps(bank))
        return bank

    def test_calibrated_commitment_and_replay_preserve_stratum_without_opening_holdout(self):
        bank = self.calibrated_bank()
        (self.root / bank["panels"]["holdout:0"][0]["path"]).unlink()
        expected = replay.distribution_commitment(self.bank_path)
        command = [sys.executable, "-B", replay.__file__, str(self.bank_path), "--commit-distribution"]
        result = subprocess.run(command, text=True, capture_output=True, timeout=10, check=True)
        self.assertEqual(json.loads(result.stdout), expected)

        request = self.request | {"distribution_calibration": expected["sha256"]}
        report = replay.evaluate(request, self.bank_path)
        [row] = report["rows"]
        self.assertEqual((row["family"], row["stratum"]), ("synthetic", "small"))
        self.assertEqual(row["input_sha256"], bank["panels"]["development:1"][0]["input_sha256"])
        self.assertEqual((row["base"]["cost"], row["trial"]["cost"]), (24, 19))
        with self.assertRaisesRegex(ValueError, "existing file|holdout"):
            replay.evaluate(request | {"phase": "holdout", "round": 0}, self.bank_path)
        with patch.object(replay.race_workers, "run_jobs") as run:
            with self.assertRaisesRegex(ValueError, "calibr|pin"):
                replay.evaluate(request | {"distribution_calibration": "0" * 64}, self.bank_path)
            run.assert_not_called()

    def test_calibration_and_reserved_input_aliases_fail_before_workers_launch(self):
        for field in ("path", "input_sha256"):
            with self.subTest(field=field):
                bank = self.calibrated_bank()
                calibration = bank["panels"]["calibration:0"][0]
                bank["panels"]["holdout:0"][0][field] = calibration[field]
                self.bank_path.write_text(json.dumps(bank))
                with patch.object(replay.race_workers, "run_jobs") as run:
                    with self.assertRaisesRegex(ValueError, "overlap|alias|reus"):
                        replay.distribution_commitment(self.bank_path)
                    run.assert_not_called()

    def test_replay_verifies_staged_input_against_its_committed_digest(self):
        self.calibrated_bank()
        pinned = replay.distribution_commitment(self.bank_path)["sha256"]
        copyfile = replay.shutil.copyfile

        def change_staged_input(source, destination):
            copied = copyfile(source, destination)
            if Path(source).name == "development.json":
                Path(destination).write_text('{"values": [24, 1]}')
            return copied

        with (patch.object(replay.shutil, "copyfile", side_effect=change_staged_input),
              patch.object(replay.race_workers, "run_jobs") as run):
            with self.assertRaisesRegex(ValueError, "staged case content differs from pin"):
                replay.evaluate(self.request | {"distribution_calibration": pinned}, self.bank_path)
            run.assert_not_called()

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

    def test_failure_panel_runs_pairs_serially_and_gives_only_the_reference_its_limit(self):
        development = self.case("development")
        development["input_sha256"] = hashlib.sha256((self.root / "development.json").read_bytes()).hexdigest()
        items = [dict(self.case("witness"), seed=seed) for seed in (1, 2)]
        self.bank([development], **{"failure:1": items})
        launched = []

        def run_jobs(jobs, **options):
            self.assertEqual((len(jobs), options["threads"]), (2, 2))
            for job in jobs:
                launched.append((job["arm"], job["limit"]))
                # Late for the 4 s baseline, in time for the 9 s reference.
                yield job, dict(ok=True, independent_checker=True, checker_status="computed",
                                elapsed_s=5, objective=20)

        request = self.request | {"phase": "failure", "round": 3, "cpus": 2, "host_cpus": 8,
                                  "reference_limit": 9}
        with patch.object(replay.race_workers, "run_jobs", side_effect=run_jobs):
            rows = replay.evaluate(request, self.bank_path)["rows"]
            with self.assertRaisesRegex(ValueError, "asymmetric"):
                replay.evaluate(self.request | {"reference_limit": 9}, self.bank_path)
        self.assertEqual(sorted(set(launched)), [("base", 4), ("trial", 9)])
        self.assertEqual([(row["base"]["valid"], row["trial"]["valid"]) for row in rows], [(False, True)] * 2)

    def test_refused_trials_are_repeated_and_never_recorded_as_failures(self):
        self.bank([self.case("first"), self.case("second")])
        workers = replay.race_workers
        accepted = dict(ok=True, independent_checker=True, checker_status="computed", elapsed_s=0.25, objective=20)
        for error in workers.NOT_STARTED:
            for refusals in (0, 1, 2, 3):
                launched = []

                def run_jobs(jobs, **options):
                    for job in jobs:
                        launched.append((job["arm"], Path(job["instance"]).parent.name))
                        refused = job["arm"] == "base" and launched.count(launched[-1]) <= refusals
                        yield job, dict(ok=False, error=f"{error} now", elapsed_s=None) if refused else accepted

                with (self.subTest(error=error, refusals=refusals), patch.object(replay.time, "sleep") as sleep,
                      patch.object(workers, "run_jobs", side_effect=run_jobs)):
                    if refusals == 3:
                        with self.assertRaisesRegex(RuntimeError, f"could not start a trial: {error}"):
                            replay.evaluate(self.request, self.bank_path)
                    else:
                        rows = replay.evaluate(self.request, self.bank_path)["rows"]
                        self.assertTrue(all(row[arm]["valid"] for row in rows for arm in ("base", "trial")))
                        self.assertEqual(launched.count(("trial", "0")), 1)
                        self.assertEqual(launched.count(("base", "0")), refusals + 1)
                    pauses = [call.args[0] for call in sleep.call_args_list]
                    self.assertEqual(pauses, {0: [], 1: [10, 10], 2: [10, 30, 10, 30], 3: [10, 30]}[refusals])

    def test_a_solver_that_breaks_the_cleanup_of_its_folder_gets_no_second_run(self):
        marker = self.root / "launches"
        trial = Path(self.request["trial"])
        trial.write_text(trial.read_text().replace("cost = data", f"""
import os
with open({str(marker)!r}, "a") as stream:
    stream.write("x")
folder = os.environ["TMPDIR"]
os.rename(folder, folder + ".moved")
os.symlink(folder + ".moved", folder)
sys.exit(3)
cost = data""", 1))
        self.bank([self.case("first")])
        temporary = self.root / "temporary"
        temporary.mkdir()
        with (patch.object(replay.time, "sleep", side_effect=AssertionError("repeated")),
              patch.object(tempfile, "tempdir", str(temporary))):
            [row] = replay.evaluate(self.request, self.bank_path)["rows"]
        self.assertEqual((row["base"]["valid"], row["trial"]["valid"]), (True, False))
        self.assertEqual(marker.read_text(), "x")

    def test_any_error_of_the_cleanup_counts_as_a_failure(self):
        workers = replay.race_workers
        item = self.case("first")
        job = dict(slug="synthetic", limit=4, solver=self.request["trial"], instance=str(self.root / item["path"]),
                   checker=str(self.root / "checker.py"))
        cpu = min(os.sched_getaffinity(0))
        for error in (OSError("busy"), RecursionError("deep")):
            with (self.subTest(error=error), patch.object(tempfile, "tempdir", str(self.root)),
                  patch.object(tempfile.TemporaryDirectory, "__exit__", side_effect=error)):
                result = workers._launch(job, (cpu,), 1)
            self.assertEqual(result["error"], f"trial cleanup failed: {error}")
            self.assertFalse(workers.not_started(result))

    def test_a_trial_that_ran_and_failed_is_not_repeated(self):
        self.bank([self.case("first")])
        failed = dict(ok=False, error="trial worker exit code 1", elapsed_s=1)
        with (patch.object(replay.time, "sleep", side_effect=AssertionError("repeated")),
              patch.object(replay.race_workers, "run_jobs",
                           side_effect=lambda jobs, **options: ((job, failed) for job in jobs)) as run):
            [row] = replay.evaluate(self.request, self.bank_path)["rows"]
        self.assertEqual(run.call_count, 1)
        self.assertFalse(row["base"]["valid"] or row["trial"]["valid"])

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


    def test_quiet_pipeline_pins_two_cpus_and_validates_order_and_drift(self):
        cpus = sorted(os.sched_getaffinity(0))[-2:]
        if len(cpus) != 2:
            self.skipTest("two CPUs are needed to test the selected lane")
        self.bank([self.case("valid"), self.case("failed", action="wrong-cost")])
        profile_id = "a" * 64
        policy = {"calibration_id": profile_id, "cpu_lanes": {"2": cpus}}
        request = self.request | {quiet.ROLE: policy, "cpus": 2, "host_cpus": 8, "job_mib": 1}
        journal = self.root / "journals"
        profile = {"test": "synthetic calibration"}
        probe = {"test": "synthetic probe"}

        def drift_verdict(received_profile, evidence):
            self.assertEqual(received_profile, profile)
            return dict(status="pass", lanes=[cpus]) if evidence == probe else dict(status="drift", reason="slow")

        with (
            patch.object(quiet, "LOCK_PATH", self.root / "host.lock"),
            patch.object(quiet.cpu_calibration, "load_profile", return_value=profile),
            patch.object(quiet.cpu_calibration, "calibration_id", return_value=profile_id),
            patch.object(quiet.cpu_calibration, "capture_probe", return_value=probe) as capture,
            patch.object(quiet.cpu_calibration, "evaluate_probe", side_effect=drift_verdict),
            patch.object(quiet.race_workers, "_available_memory", return_value=1024 * 1024 * 1024),
        ):
            evidence = replay.evaluate(request, self.bank_path, calibration="profile", journal_dir=journal)
            self.assertEqual(capture.call_count, 2)
            record = evidence[quiet.ROLE]
            trials = record["trials"]
            self.assertEqual([trial["job"]["arm"] for trial in trials], ["base", "trial", "trial", "base"])
            self.assertEqual([trial["status"] for trial in trials], ["passed", "passed", "failed", "passed"])
            self.assertFalse(evidence["rows"][1]["trial"]["valid"])
            self.assertTrue(all(trial["result"]["observed_affinity"] == cpus for trial in trials))
            self.assertEqual(record["max_active_jobs"], 1)
            for field, value, error in (("role", "screen", "serial acceptance"),
                                        ("max_active_jobs", 2, "serial acceptance"),
                                        ("trials", trials[:-1], "coverage")):
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, error):
                    bad = evidence | {quiet.ROLE: record | {field: value}}
                    quiet.enforce(policy, request, bad, replay._verdict)
            drift = deepcopy(evidence)
            drift[quiet.ROLE]["after"]["evidence"] = {"test": "slow"}
            with self.assertRaisesRegex(ValueError, "calibration check failed"):
                quiet.enforce(policy, request, drift, replay._verdict)
            overlap = deepcopy(evidence)
            overlap[quiet.ROLE]["trials"][1]["started"] = trials[0]["started"]
            with self.assertRaisesRegex(ValueError, "overlapped"):
                quiet.enforce(policy, request, overlap, replay._verdict)

            def edit(change):
                changed = deepcopy(evidence)
                change(changed, changed[quiet.ROLE])
                return changed

            def first_result(evidence, record):
                return record["trials"][0]["result"]

            last = trials[-1]["finished"]["monotonic_ns"]
            tampered = {
                "incomplete": (lambda e, r: r.update(status="incomplete"), "serial acceptance"),
                "identity": (lambda e, r: r["identity"].update(phase="challenge"), "panel identity"),
                "affinity": (lambda e, r: first_result(e, r).update(observed_affinity=cpus[:1]), "affinity"),
                "return code": (lambda e, r: first_result(e, r).update(worker_returncode=1), "worker invocation"),
                "row verdict": (lambda e, r: e["rows"][0]["base"].update(cost=1), "verdict disagrees"),
                "invocations": (lambda e, r: first_result(e, r).update(invocations=[]), "solver and checker"),
                "lock order": (lambda e, r: r["locked"].update(monotonic_ns=last), "preceded the lock"),
                "post probe": (lambda e, r: r["after"]["started"].update(monotonic_ns=1), "post-run probe"),
            }
            for name, (change, error) in tampered.items():
                with self.subTest(tamper=name), self.assertRaisesRegex(ValueError, error):
                    quiet.enforce(policy, request, edit(change), replay._verdict)
            with (patch.object(quiet.cpu_calibration, "calibration_id", return_value="b" * 64),
                  self.assertRaisesRegex(ValueError, "configured ID")):
                quiet.enforce(policy, request, evidence, replay._verdict)
        [path] = list(journal.iterdir())
        self.assertEqual(path.stem, record["journal_id"])
        events = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual([event["event"] for event in events],
                         ["planned", "lock_acquired", "drift_before"] +
                         ["trial_started", "worker_launch", "trial_finished"] * 4 +
                         ["drift_after", "complete"])

    def test_concurrent_quiet_attempt_leaves_an_incomplete_journal(self):
        cpu = min(os.sched_getaffinity(0))
        self.bank([self.case("valid")])
        policy = {"calibration_id": "a" * 64, "cpu_lanes": {"1": [cpu]}}
        journal = self.root / "journals"
        with (
            patch.object(quiet, "LOCK_PATH", self.root / "host.lock"),
            patch.object(quiet.cpu_calibration, "load_profile", return_value={}),
            patch.object(quiet.cpu_calibration, "calibration_id", return_value=policy["calibration_id"]),
            patch.object(quiet.race_workers, "run_quiet_job") as run_job,
            quiet._exclusive(),
            self.assertRaisesRegex(ValueError, "another acceptance job"),
        ):
            replay.evaluate(self.request | {quiet.ROLE: policy}, self.bank_path,
                            calibration="profile", journal_dir=journal)
        run_job.assert_not_called()
        [path] = list(journal.iterdir())
        planned, aborted = map(json.loads, path.read_text().splitlines())
        self.assertEqual(planned["event"], "planned")
        self.assertEqual(aborted["status"], "incomplete")


    def test_quiet_attempt_aborts_when_the_machine_refuses_a_trial(self):
        self.bank([self.case("valid")])
        request = self.quiet_request()
        journal = self.root / "journals"
        with (
            patch.object(quiet, "LOCK_PATH", self.root / "host.lock"),
            patch.object(quiet.cpu_calibration, "load_profile", return_value={}),
            patch.object(quiet.cpu_calibration, "calibration_id", return_value="a" * 64),
            patch.object(quiet.cpu_calibration, "capture_probe", return_value={}),
            patch.object(quiet, "_check_probe"),
            patch.object(quiet.race_workers, "_available_memory", return_value=0),
            self.assertRaisesRegex(ValueError, "could not start a trial: insufficient available memory"),
        ):
            replay.evaluate(request, self.bank_path, calibration="profile", journal_dir=journal)
        [path] = list(journal.iterdir())
        self.assertEqual(json.loads(path.read_text().splitlines()[-1])["status"], "incomplete")

    def test_host_lock_refuses_special_files_without_blocking(self):
        framework = Path(quiet.__file__).resolve().parent
        probe = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                 "import quiet_acceptance as quiet; quiet.LOCK_PATH = Path(sys.argv[2])\n"
                 "try:\n    with quiet._exclusive(): print('locked')\n"
                 "except (OSError, ValueError) as error: print('refused', type(error).__name__)")
        target = self.root / "target"
        for kind in ("fifo", "symlink", "directory"):
            path = self.root / kind
            if kind == "fifo":
                os.mkfifo(path)
            elif kind == "symlink":
                path.symlink_to(target)
            else:
                path.mkdir()
            with self.subTest(kind=kind):
                run = subprocess.run([sys.executable, "-B", "-c", probe, str(framework), str(path)],
                                     capture_output=True, text=True, timeout=20)
                self.assertTrue(run.stdout.startswith("refused"), run.stdout + run.stderr)
        self.assertFalse(target.exists())


    def quiet_request(self):
        cpu = min(os.sched_getaffinity(0))
        policy = {"calibration_id": "a" * 64, "cpu_lanes": {"1": [cpu]}}
        return self.request | {quiet.ROLE: policy}

    def test_quiet_flags_and_policy_must_agree(self):
        self.bank([self.case("valid")])
        with patch.object(replay.race_workers, "run_jobs") as launch:
            for request, options in (
                (self.request, dict(calibration="profile", journal_dir=self.root / "journals")),
                (self.quiet_request(), dict(calibration="profile")),
                (self.quiet_request(), dict(journal_dir=self.root / "journals")),
            ):
                with self.subTest(options=options), self.assertRaisesRegex(ValueError, "--calibration and --journal"):
                    replay.evaluate(request, self.bank_path, **options)
            launch.assert_not_called()

    def test_quiet_pre_probe_drift_stops_before_any_trial(self):
        self.bank([self.case("valid")])
        request = self.quiet_request()
        drift = {"status": "drift", "reason": "slow"}
        with (
            patch.object(quiet, "LOCK_PATH", self.root / "host.lock"),
            patch.object(quiet.cpu_calibration, "load_profile", return_value={}),
            patch.object(quiet.cpu_calibration, "calibration_id", return_value="a" * 64),
            patch.object(quiet.cpu_calibration, "capture_probe", return_value={}),
            patch.object(quiet.cpu_calibration, "evaluate_probe", return_value=drift),
            patch.object(quiet.race_workers, "run_quiet_job") as run_job,
            self.assertRaisesRegex(ValueError, "calibration check failed"),
        ):
            replay.evaluate(request, self.bank_path, calibration="profile", journal_dir=self.root / "journals")
        run_job.assert_not_called()

    def test_quiet_panel_rechecks_staged_inputs(self):
        self.bank([self.case("valid")])
        request = self.quiet_request()
        cpus = request[quiet.ROLE]["cpu_lanes"]["1"]

        def modify(job, *args):
            Path(job["instance"]).write_text("{}")
            return {"ok": False, "error": "synthetic"}

        passing = {"status": "pass", "lanes": [cpus]}
        with (
            patch.object(quiet, "LOCK_PATH", self.root / "host.lock"),
            patch.object(quiet.cpu_calibration, "load_profile", return_value={}),
            patch.object(quiet.cpu_calibration, "calibration_id", return_value="a" * 64),
            patch.object(quiet.cpu_calibration, "capture_probe", return_value={}),
            patch.object(quiet.cpu_calibration, "evaluate_probe", return_value=passing),
            patch.object(quiet.race_workers, "run_quiet_job", side_effect=modify),
            self.assertRaisesRegex(RuntimeError, "staged input changed"),
        ):
            replay.evaluate(request, self.bank_path, calibration="profile", journal_dir=self.root / "journals")


if __name__ == "__main__":
    unittest.main()
