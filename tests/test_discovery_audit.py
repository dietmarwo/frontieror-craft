"""Cold reliability is independent of whether discovery found a quality gap."""

import json
from pathlib import Path
import sys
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
