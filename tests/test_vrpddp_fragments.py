"""Synthetic replay of the offline fragment comparison."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import race_vrpddp_fragments as fragments


def trials():
    return [
        dict(case=f"case-{case}", arm=arm, duration_ms=duration, baseline=2000,
             cost=1998 if arm == "r" else 1999, layout="A" if case < 3 else "B",
             valid=True, moved_recurring=(case, duration, arm) == (0, 2000, "r"))
        for case in range(6) for duration in fragments.DURATIONS for arm in fragments.ARMS
    ]


class OfflineFragments(unittest.TestCase):
    def test_exact_thresholds_and_paired_drop(self):
        rows = trials()
        self.assertTrue(fragments.decision(iter(rows), 6)["advance"])
        for row in rows:
            if row["duration_ms"] == 2000 and row["arm"] == "f" and row["case"] != "case-0":
                row["cost"] = 1998
        result = fragments.decision(rows, 6)
        self.assertTrue(result["checks"]["r_positive_advantage_f"])
        self.assertFalse(result["checks"]["r_positive_advantage_f_without_best"])
        self.assertFalse(result["advance"])

    def test_invalids_halt_and_missing_or_inconsistent_pairs_rejected(self):
        rows = trials()
        rows[0]["valid"] = False
        self.assertFalse(fragments.decision(rows, 6)["advance"])
        with self.assertRaisesRegex(ValueError, "missing"):
            fragments.decision(rows[1:], 6)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            fragments.decision(rows + [rows[0]], 6)
        rows[0]["baseline"] = 2001
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            fragments.decision(rows, 6)

    def test_persistence_excludes_unchanged_membership_and_same_site(self):
        case = dict(case="example", size=4,
                    early=[[1, 2, 4], [3, 5], [6, 7, 8]],
                    middle=[[1, 2, 3], [4, 8], [5, 6, 7]],
                    full=[[1, 2], [3, 5, 6, 7], [8, 4]])
        result = fragments.persistence([case])["lengths"][2]
        self.assertEqual(result["changed_routes"]["comparable_cases"], 1)
        self.assertEqual(result["changed_routes"]["pooled"],
                         dict(recurring=2, recurring_retained=2, new=2, new_retained=1))
        self.assertEqual(result["changed_routes"], result["all_routes"])
        case["full"] = [[3, 2, 1], [4, 8], [5, 6, 7]]
        self.assertIsNone(fragments.persistence([case])["lengths"][2]["changed_routes"]
                          ["recurring_retained_pct"])
        case["full"] = [[3, 2, 1, 1], [4, 8], [5, 6, 7]]
        with self.assertRaisesRegex(ValueError, "exactly once"):
            fragments.persistence([case])


if __name__ == "__main__":
    unittest.main()
