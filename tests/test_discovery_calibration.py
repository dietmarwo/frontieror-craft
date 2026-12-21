"""Check numeric distribution calibration and its independent holdout controls."""

import shutil
import unittest

import test_discovery
from discovery import Session, digest, encode, read, verify
from discovery_gate import assess
from discovery_replay import distribution_commitment
from distribution_calibration import _policy, compare, manifest


def response_profile(families, base_sha256="a" * 64, trial_sha256="b" * 64):
    anchors = []
    for family in families:
        for score in (80, 79):
            evidence_id = f"public-{family}-{score}"
            anchors.append(dict(family=family, stratum="small", evidence_id=evidence_id,
                                evidence_sha256=digest(evidence_id.encode()), baseline=score, trial=100))
    return dict(id="public-response", baseline_sha256=base_sha256, trial_sha256=trial_sha256,
                metric="score_ratio", tolerance=0.01, anchors=anchors)


def response(case, cost, seed=1):
    def run(value):
        return dict(cost=value, wall=0.5, valid=True, clean=True)

    return dict(case=case, family="sparse", stratum="small", seed=seed, limit=1,
                input_sha256=digest(case.encode()), base=run(100), trial=run(cost))


class ProfileComparisonTests(unittest.TestCase):
    def test_response_envelope_rejects_cancelling_outliers_even_when_medians_agree(self):
        profile = response_profile(["sparse"])
        good = compare(profile, [response("a", 80), response("b", 79)], "minimize")
        self.assertTrue(good["match"])

        wrong = compare(profile, [response("a", 95), response("b", 64)], "minimize")
        self.assertFalse(wrong["match"])
        [stratum] = wrong["strata"]
        self.assertEqual(stratum["observed_median"], stratum["expected_median"])
        self.assertTrue(any("range" in reason for reason in stratum["reasons"]))

    def test_repeated_seeds_on_one_input_and_unsafe_pairs_do_not_satisfy_calibration(self):
        profile = response_profile(["sparse"])
        repeats = [response("one-case", 80, seed=1), response("one-case", 80, seed=2)]
        result = compare(profile, repeats, "minimize")
        self.assertFalse(result["match"])
        self.assertEqual(result["strata"][0]["cases"], 1)

        unsafe = response("another-case", 80)
        unsafe["trial"]["wall"] = 1
        result = compare(profile, repeats + [unsafe], "minimize")
        self.assertFalse(result["match"])
        self.assertEqual(result["strata"][0]["cases"], 1)
        self.assertTrue(any("unusable" in reason for reason in result["strata"][0]["reasons"]))


def relative_profile(gains, tolerance):
    """Anchors whose relative_objective savings are exactly the given decimal fractions."""
    anchors = [dict(family="sparse", stratum="small", evidence_id=f"row-{index}",
                    evidence_sha256=digest(f"row-{index}".encode()), baseline=10000, trial=10000 - gain)
               for index, gain in enumerate(gains)]
    return dict(id="relative", baseline_sha256="a" * 64, trial_sha256="b" * 64,
                metric="relative_objective", tolerance=tolerance, anchors=anchors)


def saving(case, units, seed=1):
    """One checked minimization pair saving units / 10000."""
    row = response(case, 10000 - units, seed)
    row["base"]["cost"] = 10000
    return row


class ComparisonRuleTests(unittest.TestCase):
    def reasons(self, profile, rows):
        [stratum] = compare(profile, rows, "minimize")["strata"]
        return stratum["reasons"]

    def test_range_bounds_include_the_tolerance_edges(self):
        profile = relative_profile([100, 500], 0.003)  # 1% to 5%, plus or minus 0.3 points
        self.assertEqual(self.reasons(profile, [saving("a", 70), saving("b", 530)]), [])
        for units in (69, 531):
            outside = self.reasons(profile, [saving("a", units), saving("b", 300 + (units < 100) * 200)])
            self.assertTrue(any("range" in reason for reason in outside), (units, outside))

    def test_repeats_of_one_input_are_reduced_to_their_median(self):
        profile = relative_profile([100, 500], 0.003)
        repeated = [saving("a", 0, 1), saving("a", 120, 2), saving("a", 130, 3), saving("b", 480)]
        self.assertEqual(self.reasons(profile, repeated), [])
        reordered = [saving("a", 120, 1), saving("a", 0, 2), saving("a", 130, 3), saving("b", 480)]
        self.assertEqual(self.reasons(profile, reordered), [])

    def test_each_rule_rejects_on_its_own(self):
        cases = (
            # Positive targets, yet the local median is zero.
            ([20, 40], 0.005, [-20, 0, 20], "direction"),
            # Every local response sits in the middle of a wide historical range.
            ([100, 500], 0.003, [290, 300, 310], "cover"),
            # Range and coverage hold, but the medians disagree.
            ([100, 200, 500], 0.003, [100, 450, 500], "median"),
        )
        for gains, tolerance, units, expected in cases:
            with self.subTest(expected=expected):
                profile = relative_profile(gains, tolerance)
                rows = [saving(f"case-{index}", value) for index, value in enumerate(units)]
                reasons = self.reasons(profile, rows)
                self.assertEqual(len(reasons), 1, reasons)
                self.assertIn(expected, reasons[0])

    def test_objectives_outside_the_score_ratio_domain_reject_without_aborting(self):
        profile = response_profile(["sparse"])
        for cost in (0, -5):
            with self.subTest(cost=cost):
                reasons = self.reasons(profile, [response("a", 80), response("b", 79), response("c", cost)])
                self.assertTrue(any("unusable" in reason for reason in reasons), reasons)

    def test_policy_limits_tolerance_and_requires_anchors_in_every_stratum(self):
        strata = [dict(family="sparse", stratum="small"), dict(family="dense", stratum="small")]
        policy = dict(mode="historical", source="Synthetic record", sense="minimize", strata=strata,
                      profiles=[response_profile(["sparse", "dense"])])
        self.assertEqual(len(_policy(policy)), 2)
        for tolerance in (0.0501, 0, True):
            policy["profiles"][0]["tolerance"] = tolerance
            with self.subTest(tolerance=tolerance), self.assertRaisesRegex(ValueError, "tolerance"):
                _policy(policy)
        policy["profiles"] = [response_profile(["sparse"])]
        with self.assertRaisesRegex(ValueError, "cover every stratum"):
            _policy(policy)

    def test_numeric_manifest_needs_two_distinct_calibration_inputs_per_stratum(self):
        def row(case, seed=1):
            return dict(case=case, family="sparse", stratum="small", seed=seed, limit=1,
                        input_sha256=digest(case.encode()))

        policy = dict(mode="historical", source="Synthetic record", sense="minimize",
                      strata=[dict(family="sparse", stratum="small")], profiles=[response_profile(["sparse"])])
        panels = {"failure:1": [row("f")], "holdout:0": [row("h1"), row("h2")],
                  "calibration:0": [row("c1"), row("c2")]}
        self.assertIn("calibration:0", manifest("c" * 64, policy, panels)["panels"])
        panels["calibration:0"] = [row("c1", 1), row("c1", 2)]
        with self.assertRaisesRegex(ValueError, "calibration:0 lacks independent inputs"):
            manifest("c" * 64, policy, panels)


class CalibratedCampaignTests(unittest.TestCase):
    setUp = test_discovery.DiscoveryIntegrationTests.setUp
    config = test_discovery.DiscoveryIntegrationTests.config
    evaluations = test_discovery.DiscoveryIntegrationTests.evaluations

    def calibrated_config(self, scenario, **settings):
        cfg = self.config(scenario, max_rounds=1, **settings)
        bank_path = self.fixture / "bank.json"
        bank = read(bank_path)
        for key in ("calibration:0", "holdout:0"):
            first_samples = bank["panels"][key]
            for row in first_samples[:]:
                case = row["case"] + "-second"
                path = self.fixture / (case + ".json")
                path.write_bytes(encode(dict(case=case, values=[1])))
                first_samples.append(dict(row, case=case, path=path.name, input_sha256=digest(path.read_bytes())))
        bank["distribution_calibration"].update(mode="historical", sense="minimize")
        bank["distribution_calibration"]["strata"] = [
            dict(family=family, stratum="small") for family in test_discovery.FAMILIES
        ]
        solvers = {arm: self.fixture / f"profile-{arm}.py" for arm in ("base", "trial")}
        for arm, path in solvers.items():
            path.write_text(f"NAME = {arm!r}\n")
        base_sha, trial_sha = (digest(solvers[arm].read_bytes()) for arm in ("base", "trial"))
        profile = response_profile(test_discovery.FAMILIES, base_sha, trial_sha)
        bank["distribution_calibration"]["profiles"] = [profile]
        bank_path.write_bytes(encode(bank))
        cfg["distribution_calibration"] = distribution_commitment(bank_path) | {
            "solvers": {profile["id"]: {arm: str(path) for arm, path in solvers.items()}},
        }
        cfg["panel_sizes"]["holdout:0"] = 4
        return cfg

    def test_numeric_preflight_blocks_review_on_wrong_response(self):
        cfg = self.calibrated_config("historical-preflight-mismatch", review_command=["must-not-launch"])
        work = self.root / "campaign"
        result = Session(work).run(cfg)
        self.assertEqual((result["stop"], result["rounds"]), ("distribution_calibration", 0))
        self.assertEqual(result["selected_sha256"], result["original"])
        [profile] = result["distribution_calibration"]["profiles"]
        self.assertEqual([row["family"] for row in profile["strata"] if not row["match"]], ["sparse"])
        self.assertEqual([phase for phase, _, _ in self.evaluations()], ["calibration"])
        self.assertFalse((work / "r1-failure.json").exists())
        self.assertFalse((work / "r1-prompts.json").exists())
        self.assertFalse((work / "holdout-opened.json").exists())
        self.assertEqual(verify(work), result)

    def test_numeric_calibration_rejects_mismatched_held_cpu_width_before_evaluation(self):
        cfg = self.calibrated_config("historical-match", panel_cpus={"holdout:0": 2},
                                     evaluate_command=["must-not-launch"])
        work = self.root / "campaign"
        with self.assertRaisesRegex(ValueError, "same CPU width"):
            Session(work).run(cfg)
        self.assertEqual(self.evaluations(), [])
        self.assertFalse((work / "r1-failure.json").exists())

    def test_numeric_holdout_response_can_reject_a_high_scoring_finalist(self):
        for scenario in ("historical-match", "historical-holdout-mismatch"):
            with self.subTest(scenario=scenario):
                cfg = self.calibrated_config(scenario)
                work = self.root / scenario
                log = self.fixture / "evaluations.jsonl"
                log.unlink(missing_ok=True)
                result = Session(work).run(cfg)
                self.assertNotEqual(result["finalist"], result["original"])
                promoted = scenario == "historical-match"
                self.assertEqual(result["holdout"]["promote"], promoted)
                self.assertTrue(assess(read(work / "holdout.json")["rows"])["promote"])
                self.assertEqual(read(work / "holdout-decision.json"), result["holdout"])
                [profile] = result["holdout"]["distribution_profiles"]
                self.assertEqual(profile["match"], promoted)
                self.assertEqual(result["selected_sha256"], result["finalist" if promoted else "original"])
                calls = [phase for phase, _, _ in self.evaluations()]
                self.assertEqual(calls[0], "calibration")
                self.assertGreater(calls.index("calibration_holdout"), calls.index("challenge"))
                self.assertEqual(verify(work), result)
                if not promoted:
                    relocated = self.root / "relocated"
                    work.rename(relocated)
                    shutil.rmtree(self.fixture)
                    self.assertEqual(verify(relocated), result)


if __name__ == "__main__":
    unittest.main()
