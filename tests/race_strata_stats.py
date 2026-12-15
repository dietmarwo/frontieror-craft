"""Offline regression tests for stratified summaries and sign-flip p-values."""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from framework.race_stats import by_stratum, summarize, valid_label


class RaceStrataStatsTests(unittest.TestCase):
    def test_each_stratum_gets_its_own_summary_in_case_order(self):
        pairs = [(100, 95), (100, 106), (100, 100), (100, 97)]
        groups = by_stratum(pairs, ["win", "loss", "win", "win"], "minimize")
        self.assertEqual(list(groups), ["win", "loss"])
        self.assertEqual(groups["win"], summarize([pairs[0], pairs[2], pairs[3]], "minimize"))
        self.assertEqual(groups["loss"], summarize([pairs[1]], "minimize"))
        self.assertIsNone(groups["loss"]["without_best_pct"])

    def test_invalid_labels_and_unequal_coverage_are_rejected(self):
        for label in ("a", "a0_b-c", "a" * 32):
            self.assertTrue(valid_label(label))
        for label in ("", "A", "0a", "a.b", "a\n", "aé", "a" * 33, 3, None):
            self.assertFalse(valid_label(label))
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "Invalid stratum label"):
                by_stratum([(100, 95)], [label], "minimize")
        for labels in ([], ["all", "other"], "all"):
            with self.subTest(labels=labels), self.assertRaisesRegex(ValueError, "one stratum label"):
                by_stratum([(100, 95)], labels, "minimize")
        with self.assertRaisesRegex(ValueError, "nonempty list"):
            by_stratum([], [], "minimize")

    def test_fixed_seed_inclusive_one_sided_p_value(self):
        rng = random.Random(0)
        # With gains +2 and -2, three of the four assignments reach a gain of zero.
        extreme = sum(rng.getrandbits(2) != 3 for _ in range(4096))
        pairs = [(100, 98), (100, 102), (100, 100)]
        state = random.getstate()
        summary = summarize(pairs, "minimize")
        self.assertEqual(summary["sign_flip_p"], (extreme + 1) / 4097)
        self.assertEqual(random.getstate(), state)
        self.assertEqual(summarize(pairs[::-1], "minimize")["sign_flip_p"], summary["sign_flip_p"])
        self.assertEqual(summarize([(100, 100)], "minimize")["sign_flip_p"], 1.0)
        self.assertEqual(summarize([(100, 110)] * 4, "minimize")["sign_flip_p"], 1.0)

    def test_small_differences_affect_the_tail_even_with_large_gains(self):
        rng = random.Random(0)
        extreme = sum(rng.getrandbits(2) == 0 for _ in range(4096))
        expected = (extreme + 1) / 4097
        pairs = [(100, 1e308), (100, 101)]
        self.assertEqual(summarize(pairs, "maximize")["sign_flip_p"], expected)
        self.assertEqual(summarize(pairs[::-1], "maximize")["sign_flip_p"], expected)


if __name__ == "__main__":
    unittest.main()
