"""Offline regression tests for paired race statistics and promotion criteria."""

import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from framework.race_stats import gate, summarize


class RaceStatsTests(unittest.TestCase):
    def test_signed_gains_and_equal_case_weight(self):
        summary = summarize([(100, 95), (200, 220), (-10, -10), (-20, -21), (0, -0.0)], "minimize")
        self.assertEqual(summary["gains_pct"], [5, -10, 0, 5, 0])
        self.assertEqual((summary["wins"], summary["ties"], summary["losses"]), (2, 2, 1))
        self.assertEqual(summary["mean_pct"], 0)
        self.assertEqual(summary["median_pct"], 0)
        self.assertEqual(summary["worst_pct"], -10)
        self.assertEqual(summary["without_best_pct"], -1.25)
        self.assertEqual(json.loads(json.dumps(summary, allow_nan=False)), summary)

        maximizing = summarize([(-100, -90), (100, 90), (-100, 100), (100, -100)], "maximize")
        self.assertEqual(maximizing["gains_pct"], [10, -10, 200, -200])
        self.assertEqual(maximizing["median_pct"], 0)

    def test_bootstrap_reproducibility_and_sampling(self):
        pairs = [(100, 100), (100, 100), (100, 97), (100, 97)]
        state = random.getstate()
        first = summarize(pairs, "minimize")
        self.assertEqual(first["ci95_pct"], [0, 3])
        self.assertEqual(random.getstate(), state)
        self.assertEqual(summarize(pairs[::-1], "minimize")["ci95_pct"], first["ci95_pct"])
        self.assertEqual(summarize([(100, 99)] * 4, "minimize")["ci95_pct"], [1, 1])

    def test_no_overflow_when_the_gain_and_statistics_are_finite(self):
        summary = summarize([(1e308, -1e308), (1e308, 1e308)], "minimize")
        self.assertEqual(summary["gains_pct"], [200, 0])
        self.assertEqual(summary["mean_pct"], 100)
        large = summarize([(100, 1e308)] * 2, "maximize")
        self.assertEqual(large["mean_pct"], 1e308)
        self.assertEqual(large["median_pct"], 1e308)

    def test_bad_evidence_fails_the_full_summary(self):
        for pairs in (
            [], None, [(1,)], [(None, 1)], [(True, 1)], [("1", 1)],
            [(float("nan"), 1)], [(1, float("inf"))], [(1e-308, 1e308)],
        ):
            with self.subTest(pairs=pairs), self.assertRaises(ValueError):
                summarize(pairs, "minimize")
        with self.assertRaisesRegex(ValueError, "zero baseline"):
            summarize([(1, 0), (0, 1)], "minimize")
        with self.assertRaisesRegex(ValueError, "objective sense"):
            summarize([(100, 99)], "maximum")

    def test_gate_accepts_threshold_and_repeat_boundaries(self):
        blind = summarize([(1000, 997)] * 4, "minimize")
        repeats = summarize([(100, 97), (100, 103)], "minimize")
        self.assertEqual(blind["mean_pct"], 0.3)
        self.assertEqual(repeats["mean_pct"], 0)
        self.assertEqual(gate(blind, repeats), [])
        self.assertTrue(any("below" in reason for reason in gate(blind, repeats, 0.31)))

    def test_gate_rejects_uncertain_or_unrepeatable_gains(self):
        uncertain = summarize([(100, 100), (100, 100), (100, 97), (100, 97)], "minimize")
        positive = summarize([(100, 95)] * 4, "minimize")
        negative = summarize([(100, 101)] * 2, "minimize")
        reasons = gate(uncertain, positive)
        self.assertEqual(len(reasons), 1)
        self.assertIn("confidence interval", reasons[0])
        self.assertIn("negative mean", gate(positive, negative)[0])
        one_big_win = summarize([(100, 101), (100, 101), (100, 90)], "minimize")
        reasons = gate(one_big_win, positive)
        self.assertTrue(any("median" in reason for reason in reasons))
        self.assertTrue(any("strongest case" in reason for reason in reasons))

    def test_gate_rejects_invalid_summaries_and_singleton_blind_evidence(self):
        good = summarize([(100, 95)] * 2, "minimize")
        singleton = summarize([(100, 95)], "minimize")
        self.assertIsNone(singleton["without_best_pct"])
        self.assertTrue(gate(singleton, good))
        self.assertTrue(gate(good, None))
        for summary in (
            {}, {**good, "gains_pct": []}, {**good, "mean_pct": True},
            {**good, "wins": 1}, {**good, "ci95_pct": [10, 5]},
            {**good, "ci95_pct": [float("nan"), 5]},
        ):
            with self.subTest(summary=summary):
                self.assertTrue(gate(summary, good))
                self.assertTrue(gate(good, summary))
        for threshold in (True, float("nan"), -1, "0.3"):
            self.assertTrue(gate(good, good, threshold))


if __name__ == "__main__":
    unittest.main()
