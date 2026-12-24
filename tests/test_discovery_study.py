"""End-to-end, tamper, coverage and safety tests using original fixtures."""
from pathlib import Path
import shutil
import subprocess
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
        self.assertEqual(contrasts["control_missed_signal"], [dict(
            budget_relation="equal", controls="loss", confirmation=["confirmation-anchor", "confirmation-contrast"])])
        self.assertEqual(contrasts["by_partition"]["control"]["equal"]["loss"], ["control-control"])
        self.assertEqual(contrasts["pairs"]["confirmation"]["anchor"]["outcome"], "win")

    def signal(self, control, fresh, base=100):
        """Outcome of a study whose control and fresh starts of the challenger have these costs."""
        payload = self.freeze()
        for row in payload["rows"]:
            if row["method"] == "dp":
                row["cost"] = control if row["case"].startswith("control") else fresh
            elif base is None and not row["case"].startswith("control"):
                row.update(cost=None, valid=False)
        outcome = self.finish(payload)
        result = read(self.work / "analysis.json")
        return result["contrasts"]["dp"]["control_missed_signal"], result["room"], outcome["notes"]

    def test_flat_controls_are_reported_as_too_easy(self):
        missed, found, notes = self.signal(100, 70)
        self.assertEqual([item["controls"] for item in missed], ["flat"])
        self.assertEqual(found["control"]["parents_with_room"], 0)
        self.assertEqual(found["confirmation"], dict(
            cases=2, parents=1, cases_with_room=["confirmation-anchor", "confirmation-contrast"], parents_with_room=1,
            base_failures=[], median_gain=0.3, largest_gain=0.3))
        self.assertEqual(notes, [
            "The old controls are too easy to judge dp: no difference of 3% there, but a gain on fresh confirmation "
            "cases. Do not judge solvers by the controls alone.",
            "Only one independent confirmation draw shows a material gain. Add fresh draws before relying on it."])

    def test_controls_that_speak_against_a_better_method(self):
        missed, _, notes = self.signal(150, 70)
        self.assertEqual([item["controls"] for item in missed], ["loss"])
        self.assertIn("dp loses on the old controls and gains at least 3%", notes[0])
        self.assertNotIn("too easy", " ".join(notes))

    def test_gain_on_development_cases_only_is_a_hint(self):
        payload = self.freeze()
        for row in payload["rows"]:
            if row["method"] == "dp":
                row["cost"] = 70 if row["case"].startswith("development") else 100
        notes = self.finish(payload)["notes"]
        self.assertEqual(notes, ["Development cases show a material gain, no confirmation case does. "
                                 "Take it as a hint."])

    def test_no_answers_at_all_is_said_first(self):
        payload = self.freeze()
        for row in payload["rows"]:
            row.update(cost=None, valid=False)
        notes = self.finish(payload)["notes"]
        self.assertEqual(notes, ["No method has an accepted answer on 5 of 5 cases. Look at the limits, the solver "
                                 "logs and the checker first."])

    def test_small_control_gain_does_not_hide_the_signal(self):
        self.assertEqual([item["controls"] for item in self.signal(99.99, 70)[0]], ["flat"])

    def test_small_control_loss_is_flat(self):
        self.assertEqual([item["controls"] for item in self.signal(100.01, 70)[0]], ["flat"])

    def test_controls_without_any_answer_say_nothing(self):
        payload = self.freeze()
        for row in payload["rows"]:
            if row["case"].startswith("control"):
                row.update(cost=None, valid=False)
            elif row["method"] == "base" and row["case"].startswith("confirmation"):
                row.update(cost=None, valid=False)
        outcome = self.finish(payload)
        self.assertFalse(outcome["ready"])
        self.assertEqual(read(self.work / "analysis.json")["contrasts"]["dp"]["control_missed_signal"], [])
        self.assertIn("No method has an accepted answer on 1 of 5 cases", outcome["notes"][0])
        self.assertIn("no accepted answer on 2 fresh cases that another method solves", outcome["notes"][-1])

    def test_small_fresh_gain_is_no_signal(self):
        missed, found, notes = self.signal(110, 99.99)
        self.assertEqual(missed, [])
        self.assertEqual(found["confirmation"]["parents_with_room"], 0)
        self.assertEqual(len(notes), 1)
        self.assertIn("does not show that the incumbent is near the optimum. Repeat it with a much longer", notes[0])

    def test_material_control_gain_is_no_missed_signal(self):
        missed, found, notes = self.signal(97, 70)
        self.assertEqual(missed, [])
        self.assertEqual(found["control"]["cases_with_room"], ["control-control"])
        self.assertNotIn("too easy", " ".join(notes))

    def test_rescue_is_material_and_a_failing_incumbent_is_named(self):
        missed, found, notes = self.signal(100, 70, base=None)
        self.assertEqual(missed[0]["confirmation"], ["confirmation-anchor", "confirmation-contrast"])
        self.assertEqual(found["confirmation"]["base_failures"], ["confirmation-anchor", "confirmation-contrast"])
        self.assertIsNone(found["confirmation"]["median_gain"])
        self.assertIn("no accepted answer on 4 fresh cases that another method solves", notes[-1])

    def local(self, name="local"):
        data, directory = self.root / name, self.root / (name + "-work")
        brief, command = demo.fixtures(data)
        plan = demo.design(data)
        study.prepare(directory, brief)
        study.collect(directory, commands=command)
        info = study.freeze(directory, plan)
        self.assertEqual({k: info[k] for k in ("starts", "nominal_minutes", "limit_minutes")},
                         dict(starts=10, nominal_minutes=.8, limit_minutes=.8))
        return directory, plan

    def test_interrupted_run_keeps_finished_starts(self):
        directory, plan = self.local()
        partial = study.journal_path(directory)
        import race_workers
        real, count = race_workers.run_jobs, []

        def limited(jobs, **options):
            count.append(1)
            if len(count) == 4:
                raise KeyboardInterrupt
            return real(jobs, **options)

        with patch("race_workers.run_jobs", limited), self.assertRaises(KeyboardInterrupt):
            study.finish(directory, path=plan)
        saved = partial.read_bytes()
        self.assertEqual(saved.count(b"\n"), 4)
        with self.assertRaisesRegex(ValueError, "unfinished run found"):
            study.finish(directory, path=plan)
        partial.write_bytes(saved + b'{"case": "cut o')
        count.clear()
        with patch("race_workers.run_jobs", limited), self.assertRaises(KeyboardInterrupt):
            study.finish(directory, path=plan, resume=True)
        with patch("race_workers.run_jobs", side_effect=real) as jobs:
            result = study.finish(directory, path=plan, resume=True)
        self.assertEqual(jobs.call_count, 4)
        self.assertTrue(result["ready"], result["issues"])
        measured = read(directory / "measurements.json")
        self.assertEqual((measured["restarts"], len(measured["rows"])), (2, 10))
        self.assertEqual([encode(row) for row in measured["rows"][:3]],
                         [encode(study.json.loads(line)) for line in saved.splitlines()[1:]])
        self.assertFalse(partial.exists())

    def test_partial_run_of_another_design_or_order(self):
        directory, plan = self.local()
        partial = study.journal_path(directory)
        header = {"design_sha256": study.pin(read(directory / "design.json"))}
        keys = [key for _, _, key in study_trials.schedule(read(directory / "design.json"))]
        for lines, message in (([{"design_sha256": "a" * 64}], "another design"),
                               ([header, keys[1]], "follow the schedule"), ([header, *keys, keys[0]], "follow the schedule")):
            partial.write_text("".join(study.json.dumps(line) + "\n" for line in lines))
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                study.finish(directory, path=plan, resume=True)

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
        self.assertIn("Revisit panel coverage", result["investigate"])
        base = self.campaign / "original.py"
        packet = dict(failure_round=1, problem=self.cfg["problem"], independent_discovery=result["independent_discovery"])
        with self.assertRaisesRegex(ValueError, "missing or stale independent"):
            verify_build(packet, base, base.read_text())
        self.assertEqual(result["selected"], "original.py")
        self.assertIsNone(result["holdout"])
        self.assertFalse((self.campaign / "holdout-opened.json").exists())

    def test_campaign_and_builder_replay_without_study_sources(self):
        self.finish(self.freeze())
        result = Session(self.campaign).run(self.cfg)
        self.assertTrue(result["holdout"]["promote"])
        self.assertTrue(result["independent_discovery"]["diagnostic_only"])
        self.assertNotIn("investigate", result)
        self.assertEqual(result["independent_discovery"]["notes"], read(self.work / "analysis.json")["notes"])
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
            {"base": str(self.data / "dp.py")}, {"problem": dict(self.cfg["problem"], slug="other")},
        )):
            with self.subTest(case=index), self.assertRaisesRegex(ValueError, "study .*mismatch"):
                Session(self.root / str(index)).run(self.cfg | cfg)

    def test_builder_gets_the_study_and_an_open_gap_is_named(self):
        self.finish(self.freeze())
        import discovery
        real, builds = discovery.invoke, []

        def invoke(command, packet, timeout):
            if "queue" in packet:
                builds.append(packet)
            return real(command, packet, timeout)

        cfg = self.cfg | {"competitive_gap": {"incumbent_score": 50, "target_score": 100}}
        with patch("discovery.invoke", invoke):
            result = Session(self.campaign).run(cfg)
        self.assertEqual(len(builds), 1)
        self.assertEqual(encode(builds[0]["independent_discovery"]), encode(result["independent_discovery"]))
        self.assertIn("External deficit remains", result["investigate"])
        packet = dict(failure_round=1, problem=self.cfg["problem"],
                      distribution_calibration=result["distribution_calibration"]["sha256"],
                      failure_discovery=result["failure_discovery"]["brief"])
        base = self.campaign / "original.py"
        with self.assertRaisesRegex(ValueError, "missing or stale independent"):
            verify_build(packet, base, base.read_text())
        plain = self.root / "plain"
        config = {k: v for k, v in self.cfg.items() if k != "independent_discovery"}
        result = Session(plain).run(config)
        packet = packet | dict(distribution_calibration=result["distribution_calibration"]["sha256"],
                               failure_discovery=result["failure_discovery"]["brief"], independent_discovery={})
        base = plain / "original.py"
        with self.assertRaisesRegex(ValueError, "unexpected independent"):
            verify_build(packet, base, base.read_text())

    def test_campaign_needs_an_absolute_path_and_keeps_study_inputs_out_of_its_bank(self):
        self.finish(self.freeze())
        relative = self.cfg["independent_discovery"] | {"path": "study"}
        with self.assertRaisesRegex(ValueError, "expected pinned"):
            Session(self.root / "relative").run(self.cfg | {"independent_discovery": relative})
        bank = read(Path(self.cfg["distribution_calibration"]["bank"]))
        reused = next(row["input_sha256"] for name, rows in bank["panels"].items() for row in rows
                      if name.startswith("holdout"))
        real = study.bind

        def bind(session, original):
            summary = real(session, original)
            session.study_inputs.add(reused)
            return summary

        with patch("discovery_study.bind", bind), \
                self.assertRaisesRegex(ValueError, "study input reused in calibrated bank"):
            Session(self.campaign).run(self.cfg)
        self.assertEqual(self.campaign.stat().st_mode & 0o777, 0o700)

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

    def test_omissions_and_bad_methods_are_refused_at_freeze(self):
        study.collect(self.work, responses=self.replies)
        saved = self.plan.read_bytes()

        def policy(**change):
            return lambda x: x["policy"].update(change)

        def method(index, **change):
            return lambda x: x["methods"][index].update(change)

        for change, message in (
            (lambda x: x["cases"].pop(0), "need controls"),
            (lambda x: x.update(cases=[c for c in x["cases"] if c["partition"] != "development"]), "need controls"),
            (policy(required_scales={"confirmation": ["large"]}), "scales to cover in development"),
            (policy(required_scales={"development": ["large"]}), "scales to cover in confirmation"),
            (policy(required_regimes=[]), "target regime"), (policy(public_targets=[]), "public descriptors"),
            (policy(min_parents={"confirmation": 2}), "needs 2 distinct designed parents"),
            (method(0, seeds=[1, 2]), "one base start"), (method(0, method="other"), "one base start"),
            (lambda x: x["methods"].pop(), "one base start"), (method(1, budget=6), "invalid method"),
            (method(1, cpus=3), "invalid method"), (method(1, seeds=[1, 1]), "invalid method"),
            (lambda x: x.update(min_gain=0), "invalid study options"),
        ):
            self.rewrite(self.plan, change)
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                study.freeze(self.work, self.plan)
            self.plan.write_bytes(saved)
        self.assertFalse((self.work / "design.json").exists())
        study.freeze(self.work, self.plan)

    def test_records_must_be_plain_private_and_canonical(self):
        self.assertEqual(self.work.stat().st_mode & 0o777, 0o700)
        self.finish(self.freeze())
        path = self.work / "analysis.json"
        saved = path.read_bytes()
        path.write_bytes(saved + b" ")
        with self.assertRaisesRegex(ValueError, "changed study record"):
            study.verify(self.work)
        copy = self.root / "copy.json"
        copy.write_bytes(saved)
        path.unlink()
        path.symlink_to(copy)
        with self.assertRaisesRegex(ValueError, "invalid study record"):
            study.verify(self.work)
        path.unlink()
        path.write_bytes(saved)
        link = self.root / "link"
        link.symlink_to(self.work)
        with self.assertRaisesRegex(ValueError, "unexpected or incomplete"):
            study.verify(link)
        records = {name: read(self.work / name) for name in study.FILES}
        records["reviewed.json"] = dict(records["reviewed.json"], **{"reviews.json": "0" * 64})
        records["manifest.json"] = study._manifest(records)
        with self.assertRaisesRegex(ValueError, "stage commitment changed: reviewed.json"):
            study.replay(records)
        records["design.json"]["comment"] = "extra"
        with self.assertRaisesRegex(ValueError, "review or design drift"):
            study._design(records)

    def test_late_missing_or_unclean_answers_never_count(self):
        payload = self.freeze()
        keys = [row["case"] for row in payload["rows"]]
        for index, change in ((2, dict(wall=5)), (3, dict(wall=4.99)), (4, dict(clean=False)), (5, dict(valid=False)),
                              (6, dict(wall=None)), (7, dict(cost=None))):
            payload["rows"][index].update(change)
        result = self.finish(payload)
        self.assertFalse(result["ready"])
        analysis = read(self.work / "analysis.json")
        self.assertEqual([i for i in result["issues"] if "no checked result" in i],
                         [f"{name}: no checked result" for name in dict.fromkeys(keys) if name in (keys[4], keys[6])])
        started = {(row["case"], row["method"]): i for i, row in enumerate(payload["rows"])}
        for (case, name), i in started.items():
            stages = analysis["panel"]["coverage"]["partitions"][case.split("-")[0]]["stages"]
            self.assertEqual(case in stages.get(name + "/checked", []), i in (0, 1, 3, 8, 9), (case, name))
        self.assertIn("more than 10% longer", " ".join(self.overrun()))

    def overrun(self):
        design = read(self.work / "design.json")
        for method in design["methods"]:
            method["budget"] = 1
        records = {name: read(self.work / name) for name in study.FILES}
        records["design.json"] = design
        records["measurements.json"].update(design_sha256=study.pin(design))
        return study.analyze(records)["notes"]

    def test_shortlists_rank_rescues_first_and_keep_one_case_per_parent(self):
        rows = [("a", "p", .1, False), ("b", "p", .3, False), ("c", "q", 0, True), ("d", "r", .2, False),
                ("e", "s", .9, False), ("f", "t", 0, False)]
        cases = [dict(case=c, family="f", parent=p, scale="large", partition="development") for c, p, _, _ in rows]
        entries = {c: dict(headroom=gain, rescue=rescue, disagreement=0, sensitivity=0, methods={},
                           methods_with_answers=1) for c, _, gain, rescue in rows}
        audit = dict(coverage=dict(similarity_compared=["a", "e"], excluded=["e"]), similarity=dict(a=.5, e=.6))
        lists = study.shortlists(cases, audit, dict(cases=entries))
        self.assertEqual([x["case"] for x in lists["headroom"]], ["c", "b", "d"])
        self.assertEqual([x["case"] for x in lists["similarity"]], ["a"])

    def test_solver_log_gives_plain_stages_and_the_best_transient_value(self):
        log = "\n".join(('{"study_stage": "repair"}', "text", '{"study_stage": "repair"}', '{"study_stage": "a/b"}',
                         '{"study_stage": "checked"}', '{"study_stage": " "}', '{"study_stage": 3}', "[1]", "[" * 9999,
                         '{"study_candidate": 5}', '{"study_candidate": 7}', '{"study_candidate": NaN}',
                         '{"study_candidate": 6, "study_stage": "end"}'))
        self.assertEqual(study_trials._telemetry(log, "minimize"), (["repair", "end"], 5))
        self.assertEqual(study_trials._telemetry(log, "maximize"), (["repair", "end"], 7))
        self.assertEqual(study_trials._telemetry("", "maximize"), ([], None))

    def test_trials_get_their_own_seed_budget_threads_and_order(self):
        self.rewrite(self.plan, lambda x: x["methods"][1].update(seeds=[7, 3], budget=2, cpus=2))
        self.freeze()
        calls = []

        def trial(jobs, **options):
            calls.append((jobs[0], options))
            yield jobs[0], dict(ok=False, error="crash", elapsed_s=None)

        with patch("race_workers.run_jobs", trial), patch("os.sched_getaffinity", return_value={0, 1}):
            self.assertFalse(study.finish(self.work, path=self.plan)["ready"])
        self.assertEqual([(Path(job["solver"]).name, job["study_seed"], job["study_budget"], job["limit"],
                           options["cpus_per_job"], options["single_search_thread"]) for job, options in calls[:6]],
                         [("s0.py", 1, 5, 5, 1, True), ("s1.py", 7, 2, 5, 2, False), ("s1.py", 3, 2, 5, 2, False),
                          ("s1.py", 7, 2, 5, 2, False), ("s1.py", 3, 2, 5, 2, False), ("s0.py", 1, 5, 5, 1, True)])
        self.assertTrue(all(row["wall"] is None for row in read(self.work / "measurements.json")["rows"]))

    def test_too_few_cpus_or_a_refused_start_stop_with_the_reason(self):
        directory, plan = self.local()
        with patch("os.sched_getaffinity", return_value=set()), self.assertRaisesRegex(ValueError, "needs 1 CPUs, only 0"):
            study.finish(directory, path=plan)
        import race_workers
        refused = race_workers._failure([], "insufficient available memory for a trial")
        with patch("race_workers.run_jobs", lambda jobs, **_: iter([(jobs[0], refused)])), \
                patch("discovery_replay._RETRY_PAUSES_S", (0,)), \
                self.assertRaisesRegex(RuntimeError, "could not start a trial: insufficient available memory"):
            study.finish(directory, path=plan)
        self.assertTrue(study.finish(directory, path=plan)["ready"])
        self.assertEqual(read(directory / "measurements.json")["restarts"], 0)

    def test_run_never_touches_a_foreign_or_busy_folder(self):
        foreign = self.root / "foreign"
        foreign.mkdir()
        for name in ("measurements.json", "analysis.json"):
            (foreign / name).write_text("valuable")
        for options in (dict(path=self.plan), dict(imported={"design_sha256": "", "rows": []})):
            with self.assertRaisesRegex(ValueError, "unexpected or incomplete"):
                study.finish(foreign, **options)
        self.assertEqual([p.read_text() for p in foreign.iterdir()], ["valuable"] * 2)
        directory, plan = self.local()
        with study.journal_path(directory).open("ab") as stream:
            study.fcntl.flock(stream, study.fcntl.LOCK_EX)
            for options in (dict(path=plan), dict(path=plan, resume=True), dict(imported={})):
                with self.assertRaisesRegex(ValueError, "another run of this study is active"):
                    study.finish(directory, **options)
        inside = directory / "rows.json"
        inside.write_text("{}")
        run = subprocess.run([sys.executable, "-B", study.__file__, "import", str(directory), str(inside)],
                             capture_output=True, text=True)
        self.assertIn("keep the measurements outside", run.stderr)
        self.assertEqual(inside.read_text(), "{}")

    def test_mistakes_and_kills_around_a_run_can_be_repaired(self):
        directory, plan = self.local()
        with self.assertRaisesRegex(ValueError, "nothing to resume"):
            study.finish(directory, path=plan, resume=True)
        with self.assertRaises(OSError):
            study.finish(directory, path=plan.with_name("typo.json"))
        partial = study.journal_path(directory)
        self.assertFalse(partial.exists())
        partial.write_text(study.json.dumps({"design_sha256": study.pin(read(directory / "design.json"))}) + "\n")
        replace = Path.replace

        def interrupted(source, target):
            if target.name == "manifest.json":
                raise KeyboardInterrupt
            return replace(source, target)

        with patch.object(Path, "replace", interrupted), self.assertRaises(KeyboardInterrupt):
            study.finish(directory, path=plan)
        self.assertTrue((directory / "analysis.json").exists())
        self.assertTrue((directory / ".study-manifest.json").exists())
        saved = partial.read_bytes()
        with self.assertRaisesRegex(ValueError, "unfinished run found: resume it"):
            study.finish(directory, imported={"design_sha256": "", "rows": []})
        self.assertEqual(partial.read_bytes(), saved)
        with patch("race_workers.run_jobs", side_effect=AssertionError):
            result = study.finish(directory, path=plan, resume=True)
            self.assertFalse(partial.exists())
            partial.write_bytes(saved)
            self.assertEqual(study.finish(directory, path=plan, resume=True), result)
        self.assertFalse(partial.exists())
        self.assertEqual(read(directory / "measurements.json")["restarts"], 1)
        self.assertEqual({p.name for p in directory.iterdir()}, set(study.FILES))
        with self.assertRaisesRegex(ValueError, "exists already"):
            study._put(directory, "design.json", {})

    def test_two_commands_cannot_complete_the_same_stage(self):
        def refused(command):
            folder = study.os.open(self.work, study.os.O_RDONLY)
            study.fcntl.flock(folder, study.fcntl.LOCK_EX)
            before = {p.name for p in self.work.iterdir()}
            with self.assertRaisesRegex(ValueError, "another command is using"):
                command()
            self.assertEqual({p.name for p in self.work.iterdir()}, before)
            study.os.close(folder)
            command()

        refused(lambda: study.collect(self.work, responses=self.replies))
        refused(lambda: study.freeze(self.work, self.plan))

    def test_lock_on_a_removed_partial_file_does_not_count(self):
        directory, plan = self.local()
        partial = study.journal_path(directory)
        real = study.fcntl.flock

        def removed(stream, how):
            real(stream, how)
            partial.unlink()

        with patch("fcntl.flock", removed), self.assertRaisesRegex(ValueError, "another run"):
            study.finish(directory, path=plan)

    def test_records_without_a_manifest_are_made_again(self):
        payload = self.freeze()
        with patch("discovery_study.analyze", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            study.finish(self.work, imported=payload)
        (self.work / "measurements.json").write_text("{}")
        (self.work / "analysis.json").write_text("{}")
        self.assertTrue(self.finish(payload)["ready"])
        with self.assertRaisesRegex(ValueError, "unexpected or incomplete"):
            study.finish(self.work, imported=payload)
        self.assertTrue(study.verify(self.work)["ready"])

    def test_reserved_bank_on_the_command_line(self):
        study.collect(self.work, responses=self.replies)
        case = self.data / "control-control.json"
        case.write_bytes(b" " + case.read_bytes())
        bank = self.root / "protected.json"
        other = "0" * 64

        def freeze(row):
            bank.write_bytes(encode(dict(panels={"holdout:0": [row]})))
            return subprocess.run([sys.executable, "-B", study.__file__, "freeze", str(self.work), str(self.plan),
                                   "--reserve-bank", str(bank)], capture_output=True, text=True)
        for row, message in ((dict(path="x.json", input_sha256=digest(case.read_bytes())), "reserved study input"),
                             (dict(path="x.json", input_sha256=other, content_sha256=study.pin(read(case))), "content"),
                             (dict(path=str(case.relative_to(self.root)), input_sha256=other), "protected bank path")):
            run = freeze(row)
            self.assertEqual(run.returncode, 1)
            self.assertIn(message, run.stderr)
        self.assertEqual(freeze(dict(path="x.json", input_sha256=other)).returncode, 0)
        self.assertEqual(read(self.work / "design.json")["reserved"], [other])
        records = {name: read(self.work / name) for name in study.FILES if (self.work / name).exists()}
        records["design.json"]["reserved"] = [records["design.json"]["cases"][0]["input_sha256"]]
        with self.assertRaisesRegex(ValueError, "reserved study input"):
            study._design(records)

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

        def tamper_last(jobs, **options):
            count.append(1)
            if len(count) == 10:
                Path(jobs[0]["checker"]).write_text("pass")
            yield jobs[0], dict(ok=False, error="crash", elapsed_s=1)

        count = []
        with patch("race_workers.run_jobs", tamper_last), self.assertRaisesRegex(ValueError, "staged checker"):
            study.finish(self.work, path=self.plan)
        self.assertEqual(len(count), 10)

    def test_descriptors_use_ordered_data(self):
        obj = dict(items=[dict(a=3, b=2), dict(a=2, b=3), dict(a=3, b=2)])
        series = dict(path=["items", "*", "a"], other=["items", "*", "b"])
        data = study_trials.measure(obj, {"lag": dict(series, measure="lag_share"),
                                        "r": dict(series, measure="correlation")})
        self.assertEqual(data["lag"], 1)
        self.assertAlmostEqual(data["r"], -1)
        with self.assertRaises(ValueError):
            study_trials.measure(obj, {"n": dict(measure="mean", path=["items", "*", "missing"])})

    def test_descriptors_for_maps_load_and_spread(self):
        obj = dict(need={"10": 7, "2": 1, "b": 4}, room={"b": 8, "2": 2, "10": 14}, cap=[4, 8], flat=[2, 2], zero=[1, -1])
        rules = dict(load=dict(path=["need", "*"], other=["cap", "*"], measure="ratio"),
                     link=dict(path=["need", "*"], other=["room", "*"], measure="correlation"),
                     top=dict(path=["need", "*"], measure="max"), spread=dict(path=["cap", "*"], measure="cv"),
                     none=dict(path=["flat", "*"], measure="cv"),
                     total=dict(path=["need", "+"], measure="value"),
                     busy=dict(measure="quotient", over=[dict(path=["need", "*"], measure="sum"),
                                                         dict(path=["flat", 0], measure="value")],
                               under=[dict(path=["cap", 0], measure="value"), dict(path=["cap", 1], measure="value")]))
        self.assertEqual(study_trials._values(obj, ["need", "*"]), [1, 7, 4])
        self.assertEqual(study_trials._values({"day": [{"d": [1, 2]}, {"d": [3]}]}, ["day", "*", "d", "+"]), [3, 3])
        self.assertEqual({k: round(v, 12) for k, v in study_trials.measure(obj, rules).items()},
                         dict(load=1, link=1, top=7, spread=round(1 / 3, 12), none=0, total=12, busy=.75))
        deep = dict(path=["flat", 0], measure="value")
        for _ in range(5):
            deep = dict(measure="quotient", over=[deep], under=[dict(path=["flat", 0], measure="value")])
        for rule in (dict(path=["need", "*"], other=["zero", "*"], measure="ratio"),
                     dict(path=["zero", "*"], measure="cv"), dict(path=["need", "*"], measure="ratio"), deep,
                     dict(measure="quotient", over=[], under=[dict(path=["flat", 0], measure="value")]),
                     dict(measure="quotient", over=[dict(path=["flat", 0], measure="value")],
                          under=[dict(path=["zero", "+"], measure="value")]),
                     dict(path=["need"], measure="value"), dict(path=["cap", 0, "+"], measure="value"), 3):
            with self.assertRaises(ValueError):
                study_trials.measure(obj, {"x": rule})
        numbers = [1e16, 1.0, -1e16, 1.0]
        rule = {"x": dict(path=["v", "*"], measure="sum")}
        self.assertEqual(study_trials.measure({"v": numbers}, rule), {"x": 2})
        self.assertEqual(study_trials.measure({"v": numbers[::-1]}, rule), {"x": 2})
        with self.assertRaisesRegex(ValueError, "only numbers"):
            study_trials.measure({"v": [True, 1]}, {"x": dict(path=["v", "+"], measure="value")})
        self.assertIs(type(study_trials.measure({"v": [2**60, 1]}, rule)["x"]), int)

    def test_brief_from_a_task_folder(self):
        folder = self.root / "widget"
        folder.mkdir()
        task = dict(slug="widget", statement=" Pick orders. ", instances=["a.json"], checker="check.py", seconds=60,
                    limits={"a.json": 300}, objective="maximize", input_schema={"orders": "<list>"},
                    output_schema={"objective_value": "<int>"})
        (folder / "task.json").write_bytes(encode(task))
        (folder / "a.json").write_text('{"orders": [1]}')
        (folder / "check.py").write_bytes(b"# check\r\n")
        brief = study.task_brief(folder)
        self.assertEqual({k: brief["public"][k] for k in ("slug", "examples", "checker")},
                         dict(slug="widget", examples=[{"orders": [1]}], checker="# check\r\n"))
        for part in ("Pick orders.\n\nInput format:", '"orders": "<list>"', '"objective_value": "<int>"',
                     "Objective: maximize. Time limit per instance: 300 s."):
            self.assertIn(part, brief["public"]["statement"])
        self.assertEqual(study.task_brief(folder, {"private": 1})["audit"], {"private": 1})
        study.prepare(self.root / "from-task", brief)

    def test_false_public_target(self):
        study.collect(self.work, responses=self.replies)
        self.rewrite(self.plan, lambda x: x["policy"]["public_targets"][0]["features"].update(count=99))
        with self.assertRaisesRegex(ValueError, "public example"):
            study.freeze(self.work, self.plan)


if __name__ == "__main__":
    unittest.main()
