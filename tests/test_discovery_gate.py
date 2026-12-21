"""Synthetic tests for the paired discovery gate."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from discovery_gate import assess
from distribution_calibration import assess_holdout


def pair(case, family, base=1000, trial=990, seed=0):
    return {
        "case": case, "family": family, "seed": seed, "limit": 10,
        "base": {"cost": base, "valid": True, "clean": True, "wall": 4.0},
        "trial": {"cost": trial, "valid": True, "clean": True, "wall": 4.0},
    }


class DiscoveryGateTests(unittest.TestCase):
    def assert_rejected(self, result, reason):
        self.assertFalse(result["promote"])
        self.assertIsNone(result["mode"])
        self.assertIn(reason, " ".join(result["reasons"]).lower())
        json.dumps(result, allow_nan=False)

    def test_configured_loss_cap_can_only_tighten_the_pair_cap(self):
        rows = [pair("a", "A", 1000, 900), pair("a2", "A", 1000, 1030),
                pair("b", "B", 1000, 900), pair("b2", "B", 1000, 1030)]
        self.assert_rejected(assess(rows, max_loss=0.5), "worst paired loss exceeds 0.02")

    def test_minimize_maximize_and_negative_costs(self):
        for sense, rows in (
            ("minimize", [pair("a", "A", -100, -101), pair("b", "B")]),
            ("maximize", [pair("a", "A", -100, -99), pair("b", "B", 100, 101)]),
        ):
            with self.subTest(sense=sense):
                result = assess(rows, sense=sense)
                self.assertTrue(result["promote"], result["reasons"])
                self.assertEqual(result["mode"], "quality")
                self.assertEqual(result["mean_gain"], 0.01)
                self.assertEqual(result["worst_gain"], 0.01)
                self.assertEqual(result["wins"], 2)
                self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_zero_is_a_valid_cost(self):
        rows = [pair("a", "A", 0, 0), pair("b", "B", 0, -0.01)]
        result = assess(rows)
        self.assertTrue(result["promote"], result["reasons"])
        self.assertEqual(result["mean_gain"], 0.005)
        self.assertEqual(result["ties"], 1)
        result = assess(rows, sense="maximize")
        self.assert_rejected(result, "mean loss")
        self.assertEqual(result["mean_gain"], -0.005)

    def test_averages_balance_seeds_cases_and_families(self):
        rows = [pair("a", "A", trial=990, seed=seed) for seed in range(10)]
        rows += [pair("b", "A", trial=1000), pair("c", "B", trial=1000)]
        result = assess(rows)
        self.assertTrue(result["promote"], result["reasons"])
        self.assertEqual(result["mean_gain"], 0.0025)
        self.assertEqual(result["families"]["A"]["mean_gain"], 0.005)
        self.assertEqual(result["families"]["A"]["comparable_cases"], 2)
        self.assertEqual(result["families"]["A"]["comparable_pairs"], 11)
        self.assertEqual(result, assess(rows[::-1]))

    def test_noise_controls_and_exact_threshold(self):
        rows = [pair("a", "A", trial=1000), pair("b", "B", trial=1000)]
        self.assert_rejected(assess(rows), "positive")
        self.assert_rejected(assess(rows, min_gain=0), "positive")

        rows = [pair("a", "A", trial=999), pair("b", "B", trial=999)]
        self.assert_rejected(assess(rows), "at least 0.002")
        rows = [pair("a", "A", trial=998), pair("b", "B", trial=998)]
        self.assertTrue(assess(rows)["promote"])

    def test_worst_pair_and_family_regression_are_independent(self):
        rows = [pair("a", "A", trial=1021), pair("b", "A", trial=950), pair("c", "B", trial=990)]
        result = assess(rows)
        self.assert_rejected(result, "worst paired loss")
        self.assertGreater(result["families"]["A"]["mean_gain"], 0)
        rows[0]["trial"]["cost"] = 1020
        self.assertTrue(assess(rows)["promote"])

        rows = [pair("a", "A", trial=1006), pair("b", "B", trial=980)]
        result = assess(rows)
        self.assert_rejected(result, "family 'a' mean loss")
        self.assertEqual(len(result["reasons"]), 1)

        rows = [pair("a", "A", trial=1005), pair("b", "B", trial=980)]
        self.assertTrue(assess(rows)["promote"])
        self.assert_rejected(assess(rows, max_loss=0.004), "mean loss exceeds 0.004")

    def test_unsafety_overrides_gains(self):
        for change, reason in (
            ({"valid": False}, "invalid"),
            ({"clean": False}, "unclean"),
            ({"wall": 10}, "late"),
            ({"wall": 11}, "late"),
            ({"cost": None}, "missing cost"),
        ):
            with self.subTest(change=change):
                rows = [pair("a", "A", trial=990), pair("b", "B", trial=999)]
                rows[1]["trial"].update(change)
                result = assess(rows)
                self.assert_rejected(result, reason)
                self.assertEqual(result["unsafe_trial_pairs"], 1)
                self.assertEqual(result["comparable_pairs"], 1)

    def test_reliability_rescue_preserves_comparable_quality(self):
        rows = [pair("a", "A"), pair("b", "B", trial=1000)]
        rows[0]["base"].update(cost=None, valid=False)
        result = assess(rows)
        self.assertTrue(result["promote"], result["reasons"])
        self.assertEqual(result["mode"], "reliability")
        self.assertEqual(result["rescued_pairs"], 1)
        self.assertEqual(result["mean_gain"], 0.0)
        self.assertIsNone(result["families"]["A"]["mean_gain"])

        rows[1]["trial"]["cost"] = 1001
        self.assert_rejected(assess(rows), "nonnegative comparable mean")
        risky = [rows[0], pair("b", "B", trial=1021), pair("c", "B", trial=950)]
        self.assert_rejected(assess(risky), "worst paired loss")
        rows[1]["trial"].update(cost=1000, clean=False)
        self.assert_rejected(assess(rows), "unclean")
        rows[1]["trial"]["clean"] = True
        rows[1]["base"]["wall"] = 10
        self.assert_rejected(assess(rows), "comparable safe pair")

    def test_malformed_evidence_is_rejected(self):
        reference = [pair("a", "A"), pair("b", "B")]
        for rows, reason in (
            ([], "nonempty list"),
            (tuple(reference), "nonempty list"),
            ([reference[0], None], "paired dictionary"),
            (reference + [reference[0]], "duplicate"),
            (reference + [pair("a", "B", seed=1)], "inconsistent family"),
            ([dict(reference[0], seed=True), reference[1]], "invalid seed"),
            ([dict(reference[0], case=" "), reference[1]], "invalid case"),
            ([dict(reference[0], family=2), reference[1]], "invalid family"),
            ([dict(reference[0], limit=False), reference[1]], "limit"),
            ([dict(reference[0], limit=float("inf")), reference[1]], "limit"),
            ([dict(reference[0], base={}), reference[1]], "base.valid"),
        ):
            with self.subTest(reason=reason):
                result = assess(rows)
                self.assert_rejected(result, reason)
                self.assertIsNone(result["mean_gain"])

        for change, reason in (
            ({"wall": -1}, "trial.wall"),
            ({"cost": float("nan")}, "trial.cost"),
            ({"cost": True}, "trial.cost"),
            ({"cost": 10**1000}, "trial.cost"),
            ({"clean": 1}, "trial.clean"),
        ):
            with self.subTest(reason=reason):
                rows = [pair("a", "A"), pair("b", "B")]
                rows[1]["trial"].update(change)
                self.assert_rejected(assess(rows), reason)

    def test_coverage_and_configuration_validation(self):
        rows = [pair("a", "A"), pair("b", "A")]
        self.assert_rejected(assess(rows), "at least 2 observed families")
        self.assertTrue(assess(rows, min_families=1)["promote"])
        for settings, reason in (
            ({"sense": "unknown"}, "sense"),
            ({"min_gain": -1}, "min_gain"),
            ({"max_loss": float("nan")}, "max_loss"),
            ({"min_families": False}, "min_families"),
        ):
            with self.subTest(reason=reason):
                self.assert_rejected(assess(rows, **settings), reason)


class CalibratedHoldoutTests(unittest.TestCase):
    def test_requires_safely_comparable_coverage_at_the_witnessed_limit(self):
        witnesses = [dict(family="A", stratum="small", limit=10),
                     dict(family="A", stratum="large", limit=10)]
        rows = [dict(pair("small", "A"), stratum="small"),
                dict(pair("large", "A", trial=900), stratum="large", limit=11),
                dict(pair("unrelated", "B", trial=800), stratum="large")]
        self.assertTrue(assess(rows)["promote"])
        decision = assess_holdout(rows, witnesses, {})
        self.assertFalse(decision["promote"])
        self.assertEqual(decision["missing"], [witnesses[1]])

        rows[1]["limit"] = 10
        rows[1]["base"]["wall"] = 10
        decision = assess_holdout(rows, witnesses, {})
        self.assertFalse(decision["promote"])
        self.assertEqual(decision["missing"], [witnesses[1]])

        rows[1]["base"]["wall"] = 9.99
        decision = assess_holdout(rows, witnesses, {})
        self.assertTrue(decision["promote"])
        self.assertEqual(decision["missing"], [])
        self.assertEqual(decision["gate"]["pairs"], 2)

    def test_unrelated_gains_cannot_make_a_tied_matched_pair_pass(self):
        witness = dict(family="A", stratum="small", limit=10)
        rows = [dict(pair("matched", "A", trial=1000), stratum="small"),
                dict(pair("same-family", "A", trial=970), stratum="large"),
                dict(pair("different-family", "B", trial=950), stratum="small")]
        self.assertTrue(assess(rows)["promote"])
        decision = assess_holdout(rows, [witness], {})
        self.assertFalse(decision["promote"])
        self.assertEqual(decision["missing"], [])
        self.assertEqual(decision["gate"]["mean_gain"], 0)

    def test_gain_in_one_stratum_cannot_mask_excess_loss_in_the_same_family(self):
        small = dict(family="A", stratum="small", limit=10)
        large = dict(family="A", stratum="large", limit=10)
        rows = [dict(pair("small", "A", trial=800), stratum="small"),
                dict(pair("large", "A", trial=1006), stratum="large"),
                dict(pair("other", "B", trial=1000), stratum="small")]
        self.assertTrue(assess(rows)["promote"])
        decision = assess_holdout(rows, [small, large], {})
        self.assertFalse(decision["promote"])
        self.assertTrue(decision["gate"]["promote"])
        self.assertEqual(decision["regressed"], [dict(large, mean_gain=-0.006)])


if __name__ == "__main__":
    unittest.main()
