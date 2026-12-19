"""Synthetic screen-gate checks, with no benchmark dependencies."""

import json
import unittest

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from paired_stagnation import decide, decide_text


def observations():
    rows = []
    for layout in ("C", "U"):
        for size in (100, 199):
            for index in range(8):
                for ms in (2000, 10000):
                    for arm in ("c", "shadow", "mut", "x"):
                        cost = 10000 if arm == "c" else 9995
                        if arm == "x":
                            cost = 10005 if ms == 2000 else 9990
                        rows.append(dict(
                            case=f"{layout}-{size}-{index}", layout=layout, n=size,
                            arm=arm, ms=ms, cost=cost, reaped=True, valid=True,
                            us=ms * 1000, hwm_kib=131072,
                            stats={"adoptions": int(arm == "x" and index < 4)},
                        ))
    return rows


class PairedStagnationTests(unittest.TestCase):
    def test_inclusive_thresholds_and_json_output(self):
        verdict = decide(observations()[::-1])
        self.assertTrue(verdict["passed"], verdict["failures"])
        self.assertEqual(verdict["aggregates"]["2000"]["x_vs_c"]["mean_pct"], -0.05)
        stats = verdict["aggregates"]["10000"]
        self.assertEqual(stats["x_vs_c"]["mean_pct"], 0.1)
        self.assertEqual(stats["x_vs_mut"]["mean_pct"], 0.05)
        self.assertEqual(stats["x_adopting_cases"], 16)
        json.dumps(verdict, allow_nan=False)

    def test_structural_and_row_validation(self):
        original = observations()
        bad_inputs = {
            "rows": original[:-1],
            "duplicate": [original[1]] + original[1:],
            "layout": [dict(original[0], layout="U")] + original[1:],
            "cost": [dict(original[0], cost=True)] + original[1:],
            "us": [dict(original[0], us=2000001)] + original[1:],
            "hwm_kib": [dict(original[0], hwm_kib=131073)] + original[1:],
            "valid": [dict(original[0], valid=False)] + original[1:],
            "reaped": [dict(original[0], reaped=False)] + original[1:],
            "adoption": [dict(original[0], stats={"adoptions": -1})] + original[1:],
        }
        for message, rows in bad_inputs.items():
            with self.subTest(message=message):
                result = decide(rows)
                self.assertFalse(result["passed"])
                self.assertIn(message, " ".join(result["failures"]))

    def test_drop_best_requires_independent_wins(self):
        rows = observations()
        for row in rows:
            if row["arm"] == "mut" and row["ms"] == 10000:
                row["cost"] = 9990
        next(row for row in rows if row["arm"] == "mut" and row["ms"] == 10000)["cost"] = 10000
        verdict = decide(rows)
        self.assertEqual(verdict["failures"],
                         ["10000 ms: x vs mut mean after dropping best is nonpositive"])

    def test_adoptions_count_cases_and_each_deadline(self):
        rows = observations()
        adopted = next(row for row in rows if row["arm"] == "x" and row["ms"] == 2000)
        adopted["stats"]["adoptions"] = 0
        verdict = decide(rows)
        self.assertEqual(verdict["failures"], ["2000 ms: fewer than 16 adopting x cases"])

    def test_comparisons_use_c_denominator(self):
        rows = observations()
        for row in rows:
            if row["case"].endswith("-0") and row["ms"] == 10000:
                row["cost"] *= 2
        stats = decide(rows)["aggregates"]["10000"]
        self.assertEqual(stats["x_vs_shadow"]["mean_pct"], 0.05)
        self.assertEqual(stats["x_vs_c_n199"]["drop_best_mean_pct"], 0.1)

    def test_text_entry_rejects_malformed_json_with_a_message(self):
        verdict = decide_text("[1")
        self.assertFalse(verdict["passed"])
        self.assertEqual(len(verdict["failures"]), 1)
        self.assertTrue(verdict["failures"][0].startswith("invalid JSON: "))
        self.assertEqual(decide_text(json.dumps(observations())), decide(observations()))


if __name__ == "__main__":
    unittest.main()
