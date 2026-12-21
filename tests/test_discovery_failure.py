"""A checked counterexample precedes any improvement campaign."""
from pathlib import Path
import unittest

import test_discovery
from discovery import Session, digest, encode, panel_signature, read, verify, verify_build, verify_screen
from discovery_replay import commitment, distribution_commitment
from failure_discovery import classify


def paired(base=100, trial=91):
    def arm(cost):
        return dict(valid=True, clean=True, wall=1, cost=cost)
    return [dict(case="a", family="wide", seed=i, limit=2, input_sha256="a" * 64,
                 base=arm(base), trial=arm(trial)) for i in (0, 1)]


class Evidence(unittest.TestCase):
    def test_direction_exact_threshold_and_scale(self):
        for base, trial, sense in [(100, 91, "minimize"), (-100, -91, "maximize"),
                                   (0, .09, "maximize"), (100, 109, "maximize"),
                                   (100 * 10**19, 91 * 10**19, "minimize")]:
            result = classify(paired(base, trial), sense=sense, min_gain=.09)
            self.assertTrue(result["allow"])
        self.assertFalse(classify(paired(100 * 10**19, 91 * 10**19 + 1), min_gain=.09)["allow"])
        self.assertFalse(classify(paired(), min_gain=.09, min_cases=2)["allow"])

    def test_mixed_int_and_float_objectives_compare_as_written(self):
        # 1.3333333333333333e20 exceeds 133333333333333329999 as written but not in binary.
        rows = paired(10**20, 133333333333333329999)
        rows[1]["trial"]["cost"] = 1.3333333333333333e20
        result = classify(rows, sense="maximize", min_gain=0.3333333333333333)
        self.assertTrue(result["allow"])
        self.assertEqual(result["cases"][0]["reference"], 1.3333333333333333e20)
        rows = paired(-5, 5e22)
        rows[0]["bound"] = dict(scope="global", value=49999999999999999999995)
        with self.assertRaisesRegex(ValueError, "contradicts"):
            classify(rows, sense="maximize", min_gain=.09)

    def test_global_bound_is_one_sided_and_strict(self):
        for sense, base, bound in [("minimize", 100, 92), ("maximize", 100, 108)]:
            rows = paired(base, base)
            for scope, value, label in [
                ("restricted", bound, "unresolved"), ("global", bound, "ruled_out"),
                ("global", 91 if sense == "minimize" else 109, "unresolved"),
            ]:
                rows[0]["bound"] = dict(scope=scope, value=value)
                result = classify(rows, sense=sense, min_gain=.09)
                self.assertFalse(result["allow"])
                self.assertEqual(result["cases"][0]["status"], label)
        rows = paired()
        rows[0]["bound"] = dict(scope="global", value=92)
        with self.assertRaisesRegex(ValueError, "contradicts"):
            classify(rows, min_gain=.09)

    def test_unsafe_missing_and_unreplicated_results_never_prove_a_gap(self):
        self.assertFalse(classify(paired()[:1], min_gain=.09)["allow"])
        for arm in ("base", "trial"):
            for change in (dict(valid=False), dict(clean=False), dict(wall=2), dict(cost=None)):
                rows = paired()
                for row in rows:
                    row[arm].update(change)
                self.assertFalse(classify(rows, min_gain=.09)["allow"])
        rows = paired()
        rows[0]["base"]["cost"] = 99
        self.assertFalse(classify(rows, min_gain=.09)["allow"])
        rows = paired()
        for r in rows:
            r["trial"]["wall"] = 3
        self.assertFalse(classify(rows, min_gain=.09)["allow"])
        self.assertTrue(classify(rows, min_gain=.09, reference_limit=4)["allow"])

    def test_one_unsafe_repeat_zero_scale_and_baseline_limit(self):
        rows = paired()
        rows[1]["base"]["wall"] = 2
        result = classify(rows, min_gain=.09)
        self.assertEqual((result["allow"], result["cases"][0]["reason"]),
                         (False, "repair baseline or measurement failures"))
        self.assertFalse(classify(paired(0, .05), sense="maximize", min_gain=.09)["allow"])
        rows = paired()
        rows[0]["base"]["wall"] = 3
        self.assertFalse(classify(rows, min_gain=.09, reference_limit=4)["allow"])

    def test_tightest_global_bound_decides(self):
        rows = paired(100, 100)
        rows[0]["bound"] = dict(scope="global", value=120)
        rows[1]["bound"] = dict(scope="global", value=105)
        self.assertEqual(classify(rows, sense="maximize", min_gain=.09)["cases"][0]["status"], "ruled_out")
        rows[0]["bound"]["value"], rows[1]["bound"]["value"] = 80, 95
        self.assertEqual(classify(rows, min_gain=.09)["cases"][0]["status"], "ruled_out")

    def test_relabels_and_invalid_evidence(self):
        for changes in [dict(seed=0), dict(input_sha256="b" * 64), dict(case="other"),
                        dict(limit=3), dict(split="holdout"), dict(split="challenge"),
                        dict(bound=dict(scope="guess", value=99))]:
            rows = paired()
            rows[1].update(changes)
            with self.assertRaises(ValueError):
                classify(rows, min_gain=.09)
        for value in (0, -1, True, "5%", float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                classify(paired(), min_gain=value)


class Campaign(unittest.TestCase):
    setUp = test_discovery.DiscoveryIntegrationTests.setUp
    config = test_discovery.DiscoveryIntegrationTests.config
    cli = test_discovery.DiscoveryIntegrationTests.cli

    def test_missing_stale_or_uncovered_calibration_blocks_before_evaluation(self):
        for defect in ("missing", "bad-pin", "tampered-input", "missing-holdout-stratum", "unplanned-round"):
            with self.subTest(defect=defect):
                cfg = self.config()
                work = self.root / defect
                bank_path = Path(cfg["distribution_calibration"]["bank"])
                bank = read(bank_path)
                if defect == "missing":
                    del cfg["distribution_calibration"]
                elif defect == "bad-pin":
                    cfg["distribution_calibration"]["sha256"] = "0" * 64
                elif defect == "tampered-input":
                    local = bank_path.parent / bank["panels"]["calibration:0"][0]["path"]
                    local.write_bytes(b"changed calibration input")
                elif defect == "missing-holdout-stratum":
                    bank["panels"]["holdout:0"].pop()
                    bank_path.write_bytes(encode(bank))
                else:
                    del bank["panels"]["development:5"]
                    del cfg["panel_sizes"]["development:5"]
                    bank_path.write_bytes(encode(bank))
                    cfg["distribution_calibration"] = distribution_commitment(bank_path)
                cfg["evaluate_command"] = ["must-not-launch"]
                with self.assertRaisesRegex(ValueError, "calibr|coverage|holdout|pin"):
                    Session(work).run(cfg)
                self.assertFalse((work / "r1-failure.json").exists())
                self.assertFalse((work / "r1-prompts.json").exists())

    def test_out_of_scope_checked_gaps_do_not_authorize_discovery(self):
        cfg = self.config("matched-tie", review_command=["must-not-launch"],
                          implement_command=["must-not-launch"])
        bank_path = Path(cfg["distribution_calibration"]["bank"])
        bank = read(bank_path)
        for row in bank["panels"]["failure:1"]:
            if row["family"] == "sparse":
                row["stratum"] = "outside-calibration"
        bank_path.write_bytes(encode(bank))
        (self.fixture / "failure-panel.json").write_bytes(encode(bank["panels"]["failure:1"]))
        cfg["distribution_calibration"] = distribution_commitment(bank_path)
        work = self.root / "out-of-scope"
        result = Session(work).run(cfg)
        self.assertEqual((result["stop"], result["rounds"]), ("failure_discovery", 0))
        self.assertFalse(result["failure_discovery"]["allow"])
        self.assertFalse((work / "r1-prompts.json").exists())
        self.assertEqual(verify(work), result)

    def test_planning_and_screening_do_not_open_sealed_holdout_inputs(self):
        cfg = self.config()
        bank = Path(cfg["distribution_calibration"]["bank"])
        for row in read(bank)["panels"]["holdout:0"]:
            (bank.parent / row["path"]).unlink()
        self.assertEqual(distribution_commitment(bank), cfg["distribution_calibration"])
        work = self.root / "sealed"
        result = Session(work).run(cfg, screen_only=True)
        self.assertEqual((result["stop"], result["rounds"]), ("screen", 0))
        self.assertFalse((work / "holdout-opened.json").exists())
        self.assertEqual(verify(work), result)

    def test_structural_calibration_requires_actual_features_even_with_fresh_byte_pins(self):
        cfg = self.config()
        bank_path = Path(cfg["distribution_calibration"]["bank"])
        bank = read(bank_path)
        sparse = next(row for row in bank["panels"]["calibration:0"] if row["family"] == "sparse")
        path = bank_path.parent / sparse["path"]
        invalid = encode(read(path) | {"values": [1, 2]})
        path.write_bytes(invalid)
        sparse["input_sha256"] = digest(invalid)
        bank_path.write_bytes(encode(bank))
        with self.assertRaisesRegex(ValueError, "feature|range|strat"):
            distribution_commitment(bank_path)

    def test_structural_holdout_labels_checked_only_after_freeze(self):
        cfg = self.config("accept-holdout", max_rounds=1)
        bank_path = Path(cfg["distribution_calibration"]["bank"])
        bank = read(bank_path)
        sparse = next(row for row in bank["panels"]["holdout:0"] if row["family"] == "sparse")
        path = bank_path.parent / sparse["path"]
        invalid = encode(read(path) | {"values": [1, 2]})
        path.write_bytes(invalid)
        sparse["input_sha256"] = digest(invalid)
        bank_path.write_bytes(encode(bank))
        cfg["distribution_calibration"] = distribution_commitment(bank_path)

        screen = Session(self.root / "screen").run(cfg, screen_only=True)
        self.assertEqual(screen["stop"], "screen")
        work = self.root / "invalid-held-input"
        with self.assertRaisesRegex(ValueError, "structural feature.*outside the expected range"):
            Session(work).run(cfg)
        self.assertEqual(read(work / "freeze.json"), read(work / "holdout-opened.json"))
        self.assertFalse((work / "holdout.json").exists())

    def test_offline_replay_rejects_inconsistent_saved_structural_measurement(self):
        work = self.root / "calibrated"
        Session(work).run(self.config(), screen_only=True)
        record = work / "r1-failure.json"
        evidence = read(record)
        observations = evidence["structural_features"]
        observations[next(iter(observations))] = [99]
        record.write_bytes(encode(evidence))
        manifest = work / "manifest.json"
        manifest.write_bytes(encode(read(manifest) | {record.name: digest(record.read_bytes())}))
        with self.assertRaisesRegex(ValueError, "structural feature.*outside the expected range"):
            verify(work)

    def test_relocated_replay_rejects_calibration_record_tampering(self):
        work = self.root / "calibrated"
        result = Session(work).run(self.config(), screen_only=True)
        moved = self.root / "relocated"
        work.rename(moved)
        self.assertEqual(verify(moved), result)
        record = moved / "distribution-calibration.json"
        altered = read(record) | {"mode": "public"}
        record.write_bytes(encode(altered))
        manifest = moved / "manifest.json"
        hashes = read(manifest) | {record.name: digest(record.read_bytes())}
        manifest.write_bytes(encode(hashes))
        with self.assertRaisesRegex(ValueError, "calibr|changed record"):
            verify(moved)

    def test_no_evidence_no_adapter_calls_even_with_competitive_gap(self):
        cfg = self.config(competitive_gap={"incumbent_score": 50, "target_score": 100},
                          review_command=["does-not-exist"], implement_command=["does-not-exist"])
        cfg["failure_discovery"]["min_gain"] = .11
        work = self.root / "blocked"
        result = Session(work).run(cfg)
        self.assertEqual((result["stop"], result["rounds"]), ("failure_discovery", 0))
        self.assertEqual(result["selected_sha256"], result["original"])
        self.assertFalse(result["failure_discovery"]["allow"])
        self.assertIsNone(result["holdout"])
        self.assertFalse((work / "r1-prompts.json").exists())
        self.assertEqual(verify(work), result)
        del cfg["failure_discovery"]
        with self.assertRaisesRegex(ValueError, "failure_discovery"):
            Session(self.root / "missing").run(cfg)

    def test_checker_pin_denied_screen_and_stale_build(self):
        cfg = self.config()
        del cfg["checker_sha256"]
        with self.assertRaisesRegex(ValueError, "pin checker_sha256"):
            Session(self.root / "unpinned").run(cfg, screen_only=True)
        cfg = self.config()
        cfg["failure_discovery"]["min_gain"] = .11
        work = self.root / "denied"
        result = Session(work).run(cfg, screen_only=True)
        self.assertEqual(result["stop"], "failure_discovery")
        with self.assertRaisesRegex(ValueError, "need a passing screen"):
            verify_screen(work, slug="synthetic", base_sha256=result["original"],
                          checker_sha256=cfg["checker_sha256"], sense="minimize")
        base = work / "original.py"
        packet = dict(problem=cfg["problem"], failure_round=1,
                      failure_discovery=result["failure_discovery"]["brief"],
                      distribution_calibration=cfg["distribution_calibration"]["sha256"])
        with self.assertRaisesRegex(ValueError, "stale build evidence"):
            verify_build(packet, base, base.read_text())

    def test_pin_and_input_overlap(self):
        cfg = self.config()
        cfg["failure_discovery"]["panel_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "unplanned failure"):
            Session(self.root / "wrong").run(cfg)
        panel = self.fixture / "failure-panel.json"
        rows = read(panel)
        for row in rows:
            if row["family"] == "sparse":
                row["input_sha256"] = digest((self.fixture / "development-1-sparse.json").read_bytes())
        panel.write_bytes(encode(rows))
        cfg["failure_discovery"]["panel_sha256"] = digest(encode(panel_signature(rows)))
        with self.assertRaisesRegex(ValueError, "input reused|commit|panel"):
            Session(self.root / "alias").run(cfg)

    def test_promotion_requires_new_evidence_and_keeps_blind_roles_blind(self):
        self.adapter.write_text(test_discovery.ADAPTER.replace("trial=run(900)",
                                                              "trial=run(900 if number == 1 else 980)"))
        work = self.root / "campaign"
        result = Session(work).run(self.config("accept-holdout"))
        self.assertEqual((result["rounds"], result["stop"]), (1, "failure_discovery"))
        self.assertEqual(verify(work), result)
        self.assertTrue(result["holdout"]["promote"])
        self.assertFalse((work / "r2-prompts.json").exists())
        for role, packet in read(work / "r1-prompts.json").items():
            self.assertEqual("failure_discovery" in packet, role not in ("problem", "formulation"))
            self.assertNotIn("failure-witness", str(packet))

    def test_screen_cli_identity_and_tamper(self):
        cfg = self.config()
        config = self.root / "config.json"
        config.write_bytes(encode(cfg))
        work = self.root / "standalone"
        run = self.cli("screen", config, work)
        self.assertEqual(run.returncode, 0, run.stderr)
        args = dict(slug="synthetic", base_sha256=digest(self.original.read_bytes()),
                    checker_sha256=cfg["checker_sha256"], sense="minimize")
        self.assertEqual(verify_screen(work, **args)["witnesses"], 2)
        for key in args:
            with self.assertRaises(ValueError):
                verify_screen(work, **(args | {key: "different"}))
        path = work / "r1-failure.json"
        obj = read(path)
        obj["rows"][0]["base"]["cost"] = 910
        path.write_bytes(encode(obj))
        with self.assertRaisesRegex(ValueError, "changed record"):
            verify(work)

    def test_commitment_checks_registry_without_opening_sealed_files(self):
        bank = self.root / "bank.json"
        (self.root / "case.json").write_bytes(b"case")
        data = {"checker": self.original.relative_to(self.root).as_posix(),
                "panels": {"failure:1": [dict(row, path="case.json", input_sha256=digest(b"case")) for row in paired()],
                           "holdout:0": [{"path": "sealed/missing.json", "input_sha256": "f"*64}]}}
        bank.write_bytes(encode(data))
        self.assertEqual(commitment(bank)["checker_sha256"], digest(self.original.read_bytes()))
        del data["panels"]["holdout:0"][0]["input_sha256"]
        bank.write_bytes(encode(data))
        with self.assertRaisesRegex(ValueError, "pin input_sha256"):
            commitment(bank)
        data["panels"]["holdout:0"] = [{"path": "sealed/missing.json", "input_sha256": "f"*64}]
        for change, message in ((dict(input_sha256="e"*64), "differs from pin"),
                                (dict(split="holdout"), "invalid failure split")):
            failure = data["panels"]["failure:1"]
            data["panels"]["failure:1"] = [dict(failure[0], **change)] + failure[1:]
            bank.write_bytes(encode(data))
            with self.assertRaisesRegex(ValueError, message):
                commitment(bank)
            data["panels"]["failure:1"] = failure
        for item in (dict(path="case.json", input_sha256="b"*64), dict(path="other", input_sha256=digest(b"case"))):
            data["panels"]["holdout:0"] = [item]
            bank.write_bytes(encode(data))
            with self.assertRaisesRegex(ValueError, "overlaps"):
                commitment(bank)


if __name__ == "__main__":
    unittest.main()
