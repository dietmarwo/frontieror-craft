"""Check numeric distribution calibration and its independent holdout controls."""

import shutil
import unittest
from unittest.mock import patch

import test_discovery
from discovery import Session, digest, encode, read, verify
from discovery_gate import assess
from discovery_replay import distribution_commitment
from distribution_calibration import _policy, compare, joint, manifest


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


def two_profiles(tolerance=0.003):
    """Records A (1%, 5%) and B (5%, 1%) seen through two solver pairs."""
    first = relative_profile([100, 500], tolerance)
    second = relative_profile([500, 100], tolerance)
    second.update(id="second", baseline_sha256="c" * 64, trial_sha256="d" * 64)
    return first, second


def joint_policy(*profiles, share=0.8):
    return dict(mode="historical", source="Synthetic record", sense="minimize", min_share=share,
                strata=[dict(family="sparse", stratum="small")], profiles=list(profiles))


class ShareRuleTests(unittest.TestCase):
    def stratum(self, units, **share):
        profile = relative_profile([100, 500], 0.003)
        rows = [saving(f"case-{index}", value) for index, value in enumerate(units)]
        [result] = compare(profile, rows, "minimize", **share)["strata"]
        return result

    def test_fixed_share_tolerates_one_outlier_in_five_but_not_two(self):
        one = [100, 300, 350, 500, 900]
        self.assertFalse(self.stratum(one)["match"])
        self.assertNotIn("in_range", self.stratum(one))
        result = self.stratum(one, min_share=0.8)
        self.assertTrue(result["match"], result["reasons"])
        self.assertEqual((result["in_range"], result["in_range_needed"]), (4, 4))
        two = self.stratum([100, 300, 500, 900, 950], min_share=0.8)
        self.assertFalse(two["match"])
        self.assertEqual((two["in_range"], two["in_range_needed"]), (3, 4))
        self.assertTrue(any("fixed share needs 4" in reason for reason in two["reasons"]))
        self.assertFalse(self.stratum(one, min_share=1)["match"])

    def test_an_excluded_outlier_neither_covers_the_range_nor_moves_the_median(self):
        profile = relative_profile([100, 300, 500], 0.003)
        rows = [saving(f"case-{index}", value) for index, value in enumerate([100, 100, 300, 300, 5000])]
        [result] = compare(profile, rows, "minimize", min_share=0.8)["strata"]
        self.assertEqual(result["in_range"], 4)
        self.assertEqual(result["in_range_median"], 0.02)
        self.assertTrue(any("cover" in reason for reason in result["reasons"]))
        self.assertTrue(any("median" in reason for reason in result["reasons"]))
        rows[-1] = saving("case-4", 500)
        self.assertTrue(compare(profile, rows, "minimize", min_share=0.8)["match"])

    def test_share_rounds_up_and_keeps_the_other_checks(self):
        # Two inputs at 80% need both; four need four; ten need eight.
        self.assertFalse(self.stratum([100, 900], min_share=0.8)["match"])
        self.assertEqual(self.stratum([100, 200, 400, 500], min_share=0.8)["in_range_needed"], 4)
        self.assertEqual(self.stratum(list(range(100, 600, 50)), min_share=0.8)["in_range_needed"], 8)
        # Inside the share, yet the median and the coverage of the range still decide.
        result = self.stratum([290, 300, 310, 320, 900], min_share=0.8)
        self.assertFalse(result["match"])
        self.assertTrue(any("cover" in reason for reason in result["reasons"]))

    def test_policy_accepts_a_share_from_one_half_to_one(self):
        first, _ = two_profiles()
        for share in (0.5, 0.8, 1):
            self.assertEqual(len(_policy(joint_policy(first, share=share))), 1)
        for share in (0.49, 1.01, True, "0.8", float("nan")):
            with self.subTest(share=share), self.assertRaisesRegex(ValueError, "min_share"):
                _policy(joint_policy(first, share=share))
        structural = dict(mode="structural", source="Spec", min_share=0.8, strata=[dict(
            family="sparse", stratum="small",
            features=[dict(path=["jobs"], measure="length", min=1, max=2)])])
        with self.assertRaisesRegex(ValueError, "structural"):
            _policy(structural)


class JointResponseTests(unittest.TestCase):
    def vectors(self, pairs, *profiles, share=0.8):
        first, second = profiles or two_profiles()
        rows = {first["id"]: [], second["id"]: []}
        for index, (a, b) in enumerate(pairs):
            if a is not None:
                rows[first["id"]].append(saving(f"case-{index}", a))
            if b is not None:
                rows[second["id"]].append(saving(f"case-{index}", b))
        return joint(joint_policy(first, second, share=share), rows)

    def test_separate_profiles_can_pass_while_no_input_reproduces_a_record(self):
        first, second = two_profiles()
        crossed = [(100, 100), (500, 500)]
        for profile, index in ((first, 0), (second, 1)):
            rows = [saving(f"case-{n}", pair[index]) for n, pair in enumerate(crossed)]
            self.assertTrue(compare(profile, rows, "minimize", min_share=0.8)["match"])
        result = self.vectors(crossed)
        self.assertFalse(result["match"])
        [stratum] = result["strata"]
        self.assertEqual((stratum["records"], stratum["cases"], stratum["matched"]), (2, 2, 0))
        self.assertTrue(self.vectors([(100, 500), (500, 100)])["match"])

    def test_tolerance_is_per_coordinate_and_inclusive(self):
        self.assertTrue(self.vectors([(130, 470), (470, 130)])["match"])
        [stratum] = self.vectors([(131, 500), (500, 100)])["strata"]
        self.assertEqual((stratum["matched"], stratum["needed"], stratum["match"]), (1, 2, False))

    def test_share_of_inputs_and_unpaired_inputs(self):
        good = [(100, 500), (500, 100), (110, 490), (490, 110)]
        self.assertTrue(self.vectors(good + [(300, 300)])["match"])      # 4 of 5
        self.assertFalse(self.vectors(good[:3] + [(300, 300)])["match"])  # 3 of 4
        unpaired = self.vectors(good + [(100, None)])
        self.assertEqual(unpaired["strata"][0]["matched"], 4)
        self.assertEqual(unpaired["strata"][0]["cases"], 5)
        self.assertFalse(self.vectors(good[:1])["match"])                 # one input only

    def test_records_seen_by_one_profile_only_leave_pairing_unchecked(self):
        first, second = two_profiles()
        for anchor in second["anchors"]:
            anchor["evidence_id"] += "-other"
            anchor["evidence_sha256"] = digest(anchor["evidence_id"].encode())
        result = self.vectors([(100, 100), (500, 500)], first, second)
        self.assertTrue(result["match"])
        self.assertEqual(result["strata"][0]["checked"], False)

    def test_each_profile_uses_its_own_tolerance(self):
        first, second = two_profiles()
        second["tolerance"] = 0.01
        pairs = [(100, 580), (500, 20)]  # 0.8 points off on the second profile only
        self.assertTrue(self.vectors(pairs, first, second)["match"])
        first["tolerance"], second["tolerance"] = 0.01, 0.003
        self.assertFalse(self.vectors(pairs, first, second)["match"])

    def test_repeats_reduce_to_the_median_per_input(self):
        first, second = two_profiles()
        rows = {first["id"]: [saving("a", 900, 1), saving("a", 100, 2), saving("a", 110, 3),
                              saving("b", 500)],
                second["id"]: [saving("a", 500), saving("b", 0, 1), saving("b", 100, 2),
                               saving("b", 90, 3)]}
        [stratum] = joint(joint_policy(first, second), rows)["strata"]
        self.assertEqual((stratum["cases"], stratum["matched"]), (2, 2))

    def test_records_belong_to_their_own_stratum(self):
        first, second = two_profiles()
        for profile in (first, second):
            for anchor in profile["anchors"]:
                if anchor["evidence_id"] == "row-1":
                    anchor["family"] = "dense"
        policy = joint_policy(first, second)
        policy["strata"].append(dict(family="dense", stratum="small"))
        rows = {name: [saving(f"case-{index}", pair[k]) for index, pair in enumerate([(100, 500), (500, 100)])]
                for k, name in enumerate((first["id"], second["id"]))}
        sparse = joint(policy, rows)["strata"][1]
        self.assertEqual((sparse["family"], sparse["records"], sparse["matched"]), ("sparse", 1, 1))
        self.assertFalse(sparse["match"])

    def test_an_input_missing_from_one_profile_never_matches(self):
        first, second = two_profiles()
        second["anchors"][1]["trial"] = 10000  # record row-1 at (5%, 0%)
        rows = {first["id"]: [saving("a", 100), saving("b", 500)],
                second["id"]: [saving("a", 500)]}
        [stratum] = joint(joint_policy(first, second), rows)["strata"]
        self.assertEqual((stratum["cases"], stratum["matched"]), (2, 1))

    def test_not_applied_without_a_share_or_with_one_profile(self):
        first, second = two_profiles()
        policy = joint_policy(first, second)
        del policy["min_share"]
        self.assertIsNone(joint(policy, {}))
        self.assertIsNone(joint(joint_policy(first), {first["id"]: []}))


class CalibratedCampaignTests(unittest.TestCase):
    setUp = test_discovery.DiscoveryIntegrationTests.setUp
    config = test_discovery.DiscoveryIntegrationTests.config
    evaluations = test_discovery.DiscoveryIntegrationTests.evaluations

    def calibrated_config(self, scenario, share=0.8, second_profile=False, **settings):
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
        if share is not None:
            bank["distribution_calibration"]["min_share"] = share
        pairs = {profile["id"]: {arm: str(path) for arm, path in solvers.items()}}
        if second_profile:
            # The same evidence records seen through a second solver pair, with crosswise responses.
            other = {arm: self.fixture / f"second-{arm}.py" for arm in ("base", "trial")}
            for arm, path in other.items():
                path.write_text(f"NAME = 'second {arm}'\n")
            second = response_profile(test_discovery.FAMILIES, *(digest(other[arm].read_bytes())
                                                                 for arm in ("base", "trial")))
            second["id"] = "second-response"
            for anchor in second["anchors"]:
                anchor["baseline"] = 159 - anchor["baseline"]
            profile["tolerance"] = second["tolerance"] = 0.002
            bank["distribution_calibration"]["profiles"].append(second)
            pairs[second["id"]] = {arm: str(path) for arm, path in other.items()}
        bank_path.write_bytes(encode(bank))
        cfg["distribution_calibration"] = distribution_commitment(bank_path) | {"solvers": pairs}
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

    def test_runs_of_a_calibration_profile_are_no_record_of_a_solver(self):
        seen = []
        original = Session.record_safety

        def record(session, key, evidence, reference_limit=None):
            seen.append(key)
            return original(session, key, evidence, reference_limit)

        with patch.object(Session, "record_safety", record):
            Session(self.root / "work").run(self.calibrated_config("historical-match"))
        phases = [phase for phase, _, _ in self.evaluations()]
        self.assertIn("calibration", phases)
        self.assertIn("calibration_holdout", phases)
        self.assertEqual(len(seen), 1 + sum(not phase.startswith("calibration") for phase in phases))
        self.assertIn("r1-failure", seen)
        self.assertFalse([key for key in seen if "calib" in key])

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


    def test_numerical_bank_needs_a_share_fixed_before_the_run(self):
        with self.assertRaisesRegex(ValueError, "min_share"):
            self.calibrated_config("historical-match", share=None)

    def test_per_input_response_vectors_decide_calibration_and_holdout(self):
        for scenario in ("historical-joint-match", "historical-joint-mismatch"):
            with self.subTest(scenario=scenario):
                cfg = self.calibrated_config(scenario, second_profile=True)
                work = self.root / scenario
                (self.fixture / "evaluations.jsonl").unlink(missing_ok=True)
                result = Session(work).run(cfg)
                receipt = result["distribution_calibration"]
                self.assertTrue(all(profile["match"] for profile in receipt["profiles"]))
                self.assertTrue(all(row["in_range_needed"] == 2 for profile in receipt["profiles"]
                                    for row in profile["strata"]))
                matched = scenario == "historical-joint-match"
                self.assertEqual((receipt["allow"], receipt["joint"]["match"]), (matched, matched))
                if matched:
                    self.assertTrue(result["holdout"]["promote"])
                    self.assertTrue(result["holdout"]["distribution_joint"]["match"])
                else:
                    self.assertEqual((result["stop"], result["rounds"]), ("distribution_calibration", 0))
                    self.assertEqual(result["selected_sha256"], result["original"])
                    [row] = receipt["joint"]["strata"][:1]
                    self.assertEqual((row["matched"], row["needed"]), (0, 2))
                self.assertEqual(verify(work), result)

    def test_holdout_inputs_that_lose_the_record_pairing_keep_the_original(self):
        cfg = self.calibrated_config("historical-joint-holdout-mismatch", second_profile=True)
        work = self.root / "campaign"
        result = Session(work).run(cfg)
        self.assertTrue(result["distribution_calibration"]["joint"]["match"])
        self.assertNotEqual(result["finalist"], result["original"])
        holdout = result["holdout"]
        self.assertTrue(all(profile["match"] for profile in holdout["distribution_profiles"]))
        self.assertFalse(holdout["distribution_joint"]["match"])
        self.assertFalse(holdout["promote"])
        self.assertIn("Held inputs do not reproduce single historical records", holdout["reasons"])
        self.assertEqual(result["selected_sha256"], result["original"])
        self.assertEqual(verify(work), result)


if __name__ == "__main__":
    unittest.main()
