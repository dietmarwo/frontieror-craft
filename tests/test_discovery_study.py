"""End-to-end, tamper, coverage and safety tests using original fixtures."""
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

import test_discovery
from discovery import Session, digest, encode, read, verify, verify_build, verify_promotion
import discovery_study as study
import study_trials

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import independent_discovery_demo as demo


class StudyTests(unittest.TestCase):
    def setUp(self):
        harness = test_discovery.DiscoveryIntegrationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        self.root = harness.root
        self.cfg = harness.config("accept-holdout", max_rounds=1, timeout=30)
        self.data = self.root / "sources"
        self.work = self.root / "study"
        self.campaign = self.root / "campaign"
        brief, _ = demo.fixtures(self.data, **self.cfg["problem"])
        study.prepare(self.work, brief)
        self.replies = {role: demo.reply(role) for role in study.ROLES}
        self.plan = demo.design(self.data, sense="minimize", base=harness.original.read_text(),
                                checker="# fixture\n")
        self.cfg["checker_sha256"] = digest((self.data / "checker.py").read_bytes())
        checker = harness.fixture / "checker.py"
        checker.write_bytes((self.data / "checker.py").read_bytes())
        harness.adapter.write_text(harness.adapter.read_text().replace(
            'checker = b"independent checker"', 'checker = (fixture / "checker.py").read_bytes()'))
        from discovery_replay import distribution_commitment
        self.cfg["distribution_calibration"] = distribution_commitment(harness.fixture / "bank.json")

    def rewrite(self, path, change):
        obj = read(path)
        change(obj)
        path.write_bytes(encode(obj))

    def freeze(self):
        study.collect(self.work, responses=self.replies)
        info = study.freeze(self.work, self.plan)
        rows = []
        for i, j, key in study_trials.schedule(read(self.work / "design.json")):
            rows.append(key | dict(valid=True, clean=True, wall=1, cost=100 if j == 0 else 90,
                                   stages=["dp"] if j else [], transient=None))
        self.assertEqual(info["starts"], len(rows))
        return {"design_sha256": info["design_sha256"], "rows": rows}

    def finish(self, payload):
        outcome = study.finish(self.work, imported=payload)
        self.cfg["independent_discovery"] = outcome["independent_discovery"]
        self.assertEqual(outcome, study.verify(self.work))
        return outcome

    def test_analysis_uses_checked_answers_and_exposes_transient_values(self):
        payload = self.freeze()
        payload["rows"][1].update(transient=3, wall=5.1)
        self.assertTrue(self.finish(payload)["ready"])
        result = read(self.work / "analysis.json")
        self.assertEqual(result["publication_warnings"][0]["logged"], 3)
        self.assertEqual(len(result["above_nominal_wall"]), 1)
        case = result["performance"]["cases"]["control-control"]
        self.assertEqual(case["oracle"]["best_cost"], 100)
        self.assertEqual(len(result["archives"]["headroom"]), 2)
        self.assertEqual(len(result["archives"]["disagreement"]), 3)
        self.assertEqual(len(result["archives"]["similarity"]), 3)
        self.assertEqual(result["archives"]["sensitivity"], [])

    def test_control_loss_can_hide_a_confirmation_win(self):
        payload = self.freeze()
        payload["rows"][1]["cost"] = 110
        self.finish(payload)
        contrasts = read(self.work / "analysis.json")["contrasts"]["dp"]
        self.assertEqual(contrasts["control_missed_signal"], ["equal"])
        self.assertEqual(contrasts["by_partition"]["control"]["equal"]["loss"], ["control-control"])
        self.assertEqual(contrasts["pairs"]["confirmation"]["anchor"]["outcome"], "win")

    def test_local_checks_seed_budget_and_solver_only_telemetry(self):
        data = self.root / "local"
        brief, command = demo.fixtures(data)
        plan = demo.design(data)
        solver = data / "dp.py"
        solver.write_text(
            'import os\nassert os.environ["FRONTIEROR_STUDY_SEED"] == "1"\n'
            'assert float(os.environ["FRONTIEROR_STUDY_BUDGET"]) == 5\n' + solver.read_text())
        checker = data / "checker.py"
        checker.write_text(checker.read_text() +
                           '\nimport sys\nprint(\'{"study_stage":"checker"}\', file=sys.stderr)\n')
        directory = self.root / "local-work"
        study.prepare(directory, brief)
        study.collect(directory, commands=command)
        study.freeze(directory, plan)
        result = study.finish(directory, path=plan)
        self.assertTrue(result["ready"], result["issues"])
        measured = read(directory / "measurements.json")
        self.assertEqual(len(measured["rows"]), 10)
        for row in measured["rows"]:
            self.assertTrue(row["valid"] and row["clean"], row)
            self.assertEqual(row["stages"], ["dp"] if row["method"] == "dp" else [])
        self.assertEqual(study.verify(directory), result)

    def test_unready_no_build_holdout_or_calibration(self):
        payload = self.freeze()
        payload["rows"][-1].update(clean=False)
        self.assertFalse(self.finish(payload)["ready"])
        self.assertIn("dp/dp", read(self.work / "analysis.json")["observed_stages"]["confirmation-contrast"])
        with patch("discovery.invoke", side_effect=AssertionError):
            result = Session(self.campaign).run(self.cfg)
            self.assertEqual(verify(self.campaign), result)
        self.assertEqual(result["stop"], "independent_discovery")
        self.assertEqual(result["selected"], "original.py")
        self.assertIsNone(result["holdout"])
        self.assertFalse((self.campaign / "holdout-opened.json").exists())

    def test_campaign_and_builder_replay_without_study_sources(self):
        self.finish(self.freeze())
        result = Session(self.campaign).run(self.cfg)
        self.assertTrue(result["holdout"]["promote"])
        self.assertTrue(result["independent_discovery"]["diagnostic_only"])
        prompts = read(self.campaign / "r1-prompts.json")
        for prompt in prompts.values():
            self.assertEqual("independent_discovery" in prompt, not prompt["blind"])
        shutil.rmtree(self.work)
        shutil.rmtree(self.data)
        shutil.rmtree(self.root / "fixtures")
        with patch("discovery.invoke", side_effect=AssertionError):
            self.assertEqual(verify(self.campaign), result)
            verify_promotion(self.campaign, slug="synthetic", base_sha256=result["original"],
                             trial_sha256=result["finalist"], checker_sha256=self.cfg["checker_sha256"],
                             sense="minimize")
            packet = dict(failure_round=1, problem=self.cfg["problem"],
                          distribution_calibration=result["distribution_calibration"]["sha256"],
                          failure_discovery=result["failure_discovery"]["brief"],
                          independent_discovery=result["independent_discovery"])
            source = self.campaign / "original.py"
            verify_build(packet, source, source.read_text())
            with self.assertRaisesRegex(ValueError, "stale independent"):
                verify_build(packet | {"independent_discovery": {}}, source, source.read_text())
        self.rewrite(self.campaign / "independent-discovery.json",
                     lambda x: x["measurements.json"]["rows"][0].update(cost=50))
        with self.assertRaisesRegex(ValueError, "manifest drift"):
            verify(self.campaign)

    def test_stale_pins_or_wrong_identity(self):
        self.finish(self.freeze())
        for index, cfg in enumerate((
            {"independent_discovery": self.cfg["independent_discovery"] | {"sha256": "a" * 64}},
            {"gate": {"sense": "maximize"}}, {"checker_sha256": "a" * 64},
            {"problem": dict(slug="synthetic", statement="Another task.")},
            {"base": str(self.data / "dp.py")},
        )):
            with self.subTest(case=index), self.assertRaisesRegex(ValueError, "study .*mismatch"):
                Session(self.root / str(index)).run(self.cfg | cfg)

    def test_wrong_rows_or_design(self):
        payload = self.freeze()
        rows = payload["rows"]
        for altered in (rows[1:], rows + rows[:1], rows[::-1], [rows[0] | {"seed": True}, *rows[1:]],
                        [rows[0] | {"stages": ["checked"]}, *rows[1:]]):
            with self.assertRaises(ValueError):
                study.finish(self.work, imported=dict(payload, rows=altered))
        with self.assertRaises(ValueError):
            study.finish(self.work, imported=dict(payload, design_sha256="b" * 64))
        self.rewrite(self.work / "design.json", lambda x: x.update(min_gain=.2))
        with self.assertRaisesRegex(ValueError, "commitment"):
            self.finish(payload)

    def test_changed_role_or_review(self):
        path = self.work / "algorithm.json"
        saved = path.read_bytes()
        self.rewrite(path, lambda x: x.update(brief="Different"))
        with self.assertRaisesRegex(ValueError, "commitment"):
            study.collect(self.work, responses=self.replies)
        path.write_bytes(saved)
        study.collect(self.work, responses=self.replies)
        self.rewrite(self.work / "reviews.json", lambda x: x["responses"]["algorithm"].update(finding="New"))
        with self.assertRaisesRegex(ValueError, "commitment"):
            study.freeze(self.work, self.plan)

    def test_tampering_with_completed_analysis_or_extra_file(self):
        self.finish(self.freeze())
        extra = self.work / "extra"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "unexpected"):
            study.verify(self.work)
        extra.unlink()
        self.rewrite(self.work / "analysis.json", lambda x: x.update(ready=False))
        self.rewrite(self.work / "manifest.json", lambda x: x.update(
            {"analysis.json": study.pin(read(self.work / "analysis.json"))}))
        with self.assertRaisesRegex(ValueError, "analysis drift"):
            study.verify(self.work)

    def test_frozen_sources_changed_before_measurement(self):
        self.freeze()
        (self.data / "base.py").write_text("pass\n")
        with self.assertRaisesRegex(ValueError, "design drift"):
            study.finish(self.work, path=self.plan)

    def test_reserved_canonical_raw_or_blocked_path(self):
        study.collect(self.work, responses=self.replies)
        p = self.data / "control-control.json"
        p.write_bytes(b"  " + p.read_bytes())
        for sha in (digest(p.read_bytes()), study.pin(read(p))):
            with self.assertRaisesRegex(ValueError, "reserved"):
                study.freeze(self.work, self.plan, reserved=[sha])
        with self.assertRaisesRegex(ValueError, "protected bank path"):
            study.freeze(self.work, self.plan, blocked={p})

    def test_reject_canonical_study_copy_in_calibration(self):
        bank = Path(self.cfg["distribution_calibration"]["bank"])
        case = read(bank)["panels"]["calibration:0"][0]
        obj = read(bank.parent / case["path"])
        (self.data / "control-control.json").write_bytes(b" " + encode(obj))
        # Measure fields supported by this alternative control in an independent fixture.
        session = Session(self.campaign)
        session.study_inputs = {study.pin(obj)}
        values = {case["input_sha256"]: study.pin(obj)}
        session.distribution = {"content_sha256": values}
        with self.assertRaisesRegex(ValueError, "study input reused"):
            session.bind_input_content("calibration:0", [case], values)

    def test_identity_change_at_runtime_and_missing_markers(self):
        self.freeze()
        def tamper(jobs, **options):
            Path(jobs[0]["solver"]).write_text("pass")
            yield jobs[0], {}
        with patch("race_workers.run_jobs", tamper), self.assertRaisesRegex(ValueError, "staged solver"):
            study.finish(self.work, path=self.plan)

    def test_descriptors_use_ordered_data(self):
        obj = dict(items=[dict(a=3, b=2), dict(a=2, b=3), dict(a=3, b=2)])
        series = dict(path=["items", "*", "a"], other=["items", "*", "b"])
        data = study_trials.measure(obj, {"lag": dict(series, measure="lag_share"),
                                        "r": dict(series, measure="correlation")})
        self.assertEqual(data["lag"], 1)
        self.assertAlmostEqual(data["r"], -1)
        with self.assertRaises(ValueError):
            study_trials.measure(obj, {"n": dict(measure="mean", path=["items", "*", "missing"])})

    def test_false_public_target(self):
        study.collect(self.work, responses=self.replies)
        self.rewrite(self.plan, lambda x: x["policy"]["public_targets"][0]["features"].update(count=99))
        with self.assertRaisesRegex(ValueError, "public example"):
            study.freeze(self.work, self.plan)


if __name__ == "__main__":
    unittest.main()
