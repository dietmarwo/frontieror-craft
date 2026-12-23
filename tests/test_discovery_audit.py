"""Cold reliability is independent of whether discovery found a quality gap."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import test_discovery_replay as paired

import discovery
import discovery_audit as cold
import discovery_replay as replay
import recommend


def result(**changes):
    return dict(ok=True, elapsed_s=0.1, objective=19, independent_checker=True,
                checker_status="computed") | changes


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = paired.PairedReplay()
        fixture.setUp()
        cls.addClassCleanup(fixture.doCleanups)
        cls.root, cls.bank = fixture.root, fixture.bank_path
        cls.registry = fixture.calibrated_bank()
        cls.work = cls.root / "screen"
        cls.plan = cls.root / "plan.json"
        pins = replay.commitment(cls.bank)
        base = str(cls.root / "trial.py")
        config = dict(problem={"slug": "synthetic"}, base=base, checker_sha256=pins["checker_sha256"],
                      gate={"sense": "minimize"}, distribution_calibration=replay.distribution_commitment(cls.bank),
                      failure_discovery={"reference": base, "min_gain": .01, "panel_sha256": pins["panel_sha256"]},
                      evaluate_command=[sys.executable, "-B", replay.__file__, str(cls.bank)],
                      cpus=1, host_cpus=1, job_mib=128)
        cls.sealed = cls.registry["panels"]["holdout:0"][0]
        (cls.root / cls.sealed["path"]).unlink()
        cls.screen = discovery.Session(cls.work).run(config, screen_only=True)

    def case(self, name, obj):
        path = self.root / (name + ".json")
        path.write_bytes(discovery.encode(obj))
        return dict(case=name, path=path.name, input_sha256=replay._sha(path))

    def setUp(self):
        self.report = self.root / (self._testMethodName + ".json")
        self.cases = [self.case("small", {"values": [24, 19]}), self.case("large", {"values": [24, 21]})]
        self.spec = dict(slug="synthetic", cases=self.cases, limits=[4], repeats=2)
        self.plan.write_bytes(discovery.encode(self.spec))

    def test_previous_failure_of_exact_selection_blocks_clean_repeats(self):
        session, decision = discovery.verified_session(self.work)
        selected = decision["selected_sha256"]
        pair = dict(case="stress", seed=1, limit=4, base=dict(valid=False, clean=True, cost=None, wall=1),
                    trial=dict(valid=True, clean=True, cost=23, wall=5))
        evidence = dict(base_sha256="b" * 64, trial_sha256=selected, rows=[pair])
        session.record_safety("screen", evidence, reference_limit=7)
        self.assertNotIn(selected, session.unsafe_runs)
        self.assertIn("b" * 64, session.unsafe_runs)
        session.record_safety("development", evidence)
        pair["trial"]["wall"] = 1
        session.record_safety("retry", evidence)
        with patch.object(discovery, "verified_session", return_value=(session, decision)):
            binding, schedule, *_ = cold._prepare(self.work, self.plan)
        report = cold._assess(binding, schedule, [dict(trial=t, result=result()) for t in schedule])
        self.assertEqual(report["passed"], report["planned"])
        self.assertFalse(report["ok"])
        self.assertEqual(report["campaign_failures"], [dict(record="development", arm="trial", case="stress",
                                                            seed=1, limit=4, issues=["late"])])

    def test_campaign_with_a_failed_run_cannot_pass_the_audit(self):
        fixture = paired.PairedReplay()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        bank = fixture.calibrated_bank()
        witness = fixture.root / "witness.json"
        witness.write_text(json.dumps({"values": [24, 19], "action": "wrong-cost"}))
        for item in bank["panels"]["failure:1"]:
            item["input_sha256"] = replay._sha(witness)
        fixture.bank_path.write_text(json.dumps(bank))
        pins = replay.commitment(fixture.bank_path)
        base = str(fixture.root / "trial.py")
        config = discovery.read(self.work / "config.json") | dict(
            base=base, checker_sha256=pins["checker_sha256"],
            distribution_calibration=replay.distribution_commitment(fixture.bank_path),
            failure_discovery={"reference": base, "min_gain": .01, "panel_sha256": pins["panel_sha256"],
                               "reference_limit": 9},
            evaluate_command=[sys.executable, "-B", replay.__file__, str(fixture.bank_path)])
        work = self.root / "unsafe-screen"
        discovery.Session(work).run(config, screen_only=True)
        report = cold.audit(work, self.plan, self.report)
        self.assertEqual((report["passed"], report["planned"], report["failures"]), (4, 4, []))
        self.assertFalse(report["ok"])
        # The reference arm is the same file, but its runs had the longer time.
        self.assertEqual([(row["record"], row["arm"], row["case"], row["seed"], row["limit"])
                          for row in report["campaign_failures"]],
                         [("r1-failure", "base", "witness", seed, 4) for seed in (13, 14)])
        self.assertEqual(cold.verify(work, self.plan, self.report), report)
        for changed in ({k: v for k, v in report.items() if k != "campaign_failures"},
                        report | dict(campaign_failures=report["campaign_failures"][:1]), report | dict(ok=True)):
            self.report.write_bytes(discovery.encode(changed))
            with self.assertRaises(ValueError):
                cold.verify(work, self.plan, self.report)

    def test_tied_screen_does_not_clear_new_checker_failure(self):
        self.assertFalse(self.screen["failure_discovery"]["allow"])
        self.cases[0] = self.case("bad", {"values": [24, 19], "action": "wrong-cost"})
        self.plan.write_bytes(discovery.encode(self.spec))
        report = cold.audit(self.work, self.plan, self.report)
        self.assertFalse(report["ok"])
        self.assertEqual((report["planned"], report["passed"]), (4, 2))
        self.assertEqual([x["case"] for x in report["failures"]], ["bad", "bad"])
        self.assertEqual(cold.verify(self.work, self.plan, self.report), report)
        self.assertEqual(discovery.verify(self.work), self.screen)
        with self.assertRaisesRegex(ValueError, "fresh report"):
            cold.audit(self.work, self.plan, self.report)

    def test_cold_report_through_archive_review(self):
        report = cold.audit(self.work, self.plan, self.report)
        self.assertTrue(report["ok"])
        folder = self.root / "inputs" / "synthetic"
        folder.mkdir(parents=True)
        (folder / "public.json").write_bytes((self.root / "small.json").read_bytes())
        (folder / "task.json").write_bytes(discovery.encode(
            dict(instances=["public.json"], objective="minimize", seconds=4)))
        archive = self.root / "candidate.zip"
        with ZipFile(archive, "w") as out:
            out.write(self.work / self.screen["selected"], "synthetic/solve.py")
        plan = self.root / "recommend.json"
        info = recommend.identities(archive, folder.parent)
        item = info["problems"]["synthetic"]
        item["previous_upload"] = dict(archive=archive.name, archive_sha256=info["archive_sha256"],
                                       submission_id="synthetic-replay")
        item["cold_audit"] = dict(work=self.work.name, plan=self.plan.name, report=self.report.name)
        plan.write_bytes(discovery.encode(dict(**info, version=1, inputs_root="inputs",
                                               image="python-3.14", packages=[])))
        receipt = self.root / "receipt.json"
        receipt.write_bytes(discovery.encode(recommend.review(archive, plan)))
        verified = recommend.verify(archive, plan, receipt)
        self.assertEqual(verified["evidence"]["synthetic"]["cold_audit"]["report_sha256"],
                         replay._sha(self.report))

    def test_verify_recomputes_complete_schedule_and_binds_inputs(self):
        self.spec["limits"].append(10)
        self.plan.write_bytes(discovery.encode(self.spec))
        with patch.object(cold.race_workers, "run_jobs", lambda jobs, **kw: [(j, result()) for j in jobs]):
            report = cold.audit(self.work, self.plan, self.report)
        self.assertTrue(report["ok"])
        self.assertEqual(report["passed"], 8)
        self.assertEqual(cold.verify(self.work, self.plan, self.report), report)
        rows = report["runs"]
        for changes in (dict(runs=rows[:-1]), dict(runs=rows[::-1]), dict(passed=1),
                        dict(selected_sha256="a"*64), dict(runs=[dict(rows[0], result=result(ok=False)), *rows[1:]])):
            self.report.write_bytes(discovery.encode(report | changes))
            with self.assertRaises(ValueError):
                cold.verify(self.work, self.plan, self.report)
        self.report.write_bytes(discovery.encode(report))
        self.case("large", {"values": [0, 0]})
        with self.assertRaisesRegex(ValueError, "differs from pin"):
            cold.verify(self.work, self.plan, self.report)

    def test_rejects_bad_plan_before_launch(self):
        sealed = dict(self.cases[0], input_sha256=self.sealed["input_sha256"])
        formatted = [self.case(k + "-copy", discovery.read(self.root / (k + ".json")))
                     for k in ("calibration", "witness")]
        for changes in (dict(cases=[sealed, self.cases[1]]), dict(cases=formatted),
                        dict(cases=[self.cases[0], dict(self.cases[0], case="alias")]),
                        dict(repeats=True), dict(repeats=1), dict(slug="other"), dict(limits=[10, 10])):
            self.plan.write_bytes(discovery.encode(self.spec | changes))
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                cold._prepare(self.work, self.plan)
        with patch.object(cold.sample, "reserved", return_value=True), self.assertRaisesRegex(ValueError, "reserved"):
            cold._prepare(self.work, self.plan)
        with self.assertRaisesRegex(ValueError, "outside"):
            cold.audit(self.work, self.plan, self.work / "report.json")

    def refused(self, reason, *cases):
        self.plan.write_bytes(discovery.encode(self.spec | {"cases": [*cases, self.cases[1]]}))
        with self.assertRaisesRegex(ValueError, reason):
            cold._prepare(self.work, self.plan)

    def test_sealed_and_unopened_inputs_are_refused(self):
        copy = self.case("copy", {"values": [31, 32]})
        self.refused("sealed input digest", dict(copy, input_sha256=self.sealed["input_sha256"]))
        # A file at the path of the sealed input, whatever it holds.
        path = self.root / self.sealed["path"]
        path.write_bytes((self.root / copy["path"]).read_bytes())
        self.addCleanup(path.unlink)
        self.refused("sealed or checker path", dict(copy, path=self.sealed["path"]))
        # The content of a sealed input in another format, once the campaign has used it.
        prepared = discovery.verified_session

        def opened(root):
            session, result = prepared(root)
            session.input_content[discovery.digest(discovery.encode({"values": [31, 32]}))] = ("holdout:0", "0" * 64)
            return session, result
        with patch.object(discovery, "verified_session", opened):
            self.refused("sealed input content", copy)
        # The screen has not run these panels, so a campaign still needs them unseen.
        for panel in ("development:1", "challenge:1"):
            [row] = self.registry["panels"][panel]
            self.refused("panel that has not run", dict(case=panel, path=row["path"], input_sha256=row["input_sha256"]))

    def test_the_report_folder_is_checked_before_any_trial(self):
        with patch.object(cold.race_workers, "run_jobs", side_effect=AssertionError("started")), \
                self.assertRaisesRegex(ValueError, "report folder must exist"):
            cold.audit(self.work, self.plan, self.root / "missing" / "report.json")

    def test_trials_that_never_started_are_not_blamed_on_the_solver(self):
        replies = [result(), dict(ok=False, error="insufficient available memory for a trial"),
                   dict(ok=False, error="trial setup failed: no space"), dict(ok=False, error="trial worker exit code 1")]
        with patch.object(cold.race_workers, "run_jobs", lambda jobs, **kw: list(zip(jobs, replies))):
            report = cold.audit(self.work, self.plan, self.report)
        self.assertEqual((report["ok"], report["passed"], len(report["failures"]), len(report["not_started"])),
                         (False, 1, 1, 2))
        self.assertEqual(cold.verify(self.work, self.plan, self.report), report)
        report = cold._assess({}, [dict(limit=4)], [dict(trial=dict(limit=4), result=replies[1])])
        self.assertFalse(report["ok"])

    def test_a_solver_cannot_pose_as_a_trial_that_never_started(self):
        # A solver that writes to the output of its worker spoils the result line.
        workers = cold.race_workers
        for output in ("x{}", "[]", "", "[" * 200_000):
            with patch.object(workers.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=output, stderr="")):
                job = dict(slug="synthetic", limit=4, **{name: str(self.root / file) for name, file in (
                    ("solver", "trial.py"), ("checker", "checker.py"), ("instance", "small.json"))})
                row = workers._launch(job, [0])
            self.assertTrue(row["error"].startswith("trial result unreadable"), row)
            trial = dict(limit=4)
            report = cold._assess({}, [trial], [dict(trial=trial, result=row)])
            self.assertEqual((len(report["failures"]), report["not_started"]), (1, []))

    def test_trials_run_as_in_the_screen(self):
        self.cases[0] = dict(self.cases[0], path="task.json")
        (self.root / "task.json").write_bytes((self.root / "small.json").read_bytes())
        self.spec = dict(self.spec, cases=self.cases, limits=[4.5])
        self.plan.write_bytes(discovery.encode(self.spec))
        seen = []

        def run(jobs, **options):
            seen.append((sorted({Path(job["instance"]).name for job in jobs}), options))
            return [(job, result()) for job in jobs]
        binding, *rest = cold._prepare(self.work, self.plan)
        with patch.object(cold.race_workers, "run_jobs", run):
            self.assertTrue(cold.audit(self.work, self.plan, self.report)["ok"])
            with patch.object(cold, "_prepare", return_value=(dict(binding, cpus=2), *rest)):
                cold.audit(self.work, self.plan, self.root / "two.json")
        self.assertEqual([names for names, _ in seen], [["instance.json", "large.json"]] * 2)
        self.assertEqual([(o["threads"], o["cpus_per_job"], o["single_search_thread"]) for _, o in seen],
                         [(1, 1, True), (2, 2, False)])

    def test_the_cpu_setting_of_the_screen_applies(self):
        config = dict(discovery.read(self.work / "config.json"), panel_cpus={"failure:1": 2})
        session, screened = discovery.verified_session(self.work)
        session.cfg = config
        with patch.object(discovery, "verified_session", return_value=(session, screened)), \
                patch.object(cold, "read", return_value=config):
            self.assertEqual(cold._prepare(self.work, self.plan)[0]["cpus"], 2)

    def test_inputs_changed_during_the_replay_block_the_report(self):
        def run(jobs, **options):
            self.case("large", {"values": [5, 5]})
            return [(job, result()) for job in jobs]
        with patch.object(cold.race_workers, "run_jobs", run), self.assertRaisesRegex(ValueError, "differs from pin"):
            cold.audit(self.work, self.plan, self.report)
        self.assertFalse(self.report.exists())

    def test_staged_file_drift_blocks_report(self):
        def changed(jobs, **options):
            Path(jobs[0]["solver"]).write_text("pass")
            yield jobs[0], result()

        with patch.object(cold.race_workers, "run_jobs", changed), self.assertRaisesRegex(ValueError, "staged"):
            cold.audit(self.work, self.plan, self.report)
        self.assertFalse(self.report.exists())

    def test_changed_registry(self):
        before = self.bank.read_bytes()
        self.addCleanup(self.bank.write_bytes, before)
        registry = json.loads(before)
        registry["panels"]["holdout:0"][0]["input_sha256"] = "1" * 64
        self.bank.write_bytes(discovery.encode(registry))
        with self.assertRaisesRegex(ValueError, "registry changed"):
            cold._prepare(self.work, self.plan)

    def test_one_failure_blocks_even_if_next_trial_succeeds(self):
        binding, schedule, *_ = cold._prepare(self.work, self.plan)
        rows = [dict(trial=trial, result=result()) for trial in schedule]
        soft, hard = cold.elapsed_targets(4)
        rows[-1]["result"] = result(elapsed_s=(soft + hard) / 2)
        receipt = cold._assess(binding, schedule, rows)
        self.assertTrue(receipt["ok"])
        self.assertEqual(len(receipt["late_exit_warnings"]), 1)
        for changes in (dict(elapsed_s=0), dict(elapsed_s=hard), dict(elapsed_s=4), dict(runtime={"safe": False}),
                        dict(checker_status="feasibility-only"), dict(checker_warning="inconsistent"),
                        dict(independent_checker=False), dict(error="timeout"), dict(objective=None)):
            rows[0]["result"] = result(**changes)
            receipt = cold._assess(binding, schedule, rows)
            self.assertFalse(receipt["ok"], changes)
            self.assertEqual(receipt["passed"], 3)


if __name__ == "__main__":
    unittest.main()
