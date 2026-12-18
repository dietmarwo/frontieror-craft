"""Test schedule, independent integer route verification, and the timed gate."""

from collections import Counter
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import race_vrpddp_initial as initial


CHECKS = dict(mismatch_free=True, memory_cap=True)


def panel():
    return [dict(case=str(i), arm=arm, ms=ms, cost=999 if arm == "m" else 1000,
                 imported=arm != "c", valid=True, late=False, layout="C" if i % 2 else "U")
            for i in range(32) for ms in initial.DEADLINES for arm in initial.ARMS]


class TimedRace(unittest.TestCase):
    def test_schedule(self):
        for deadline in initial.DEADLINES:
            for i in range(32):
                order = initial.order(i, deadline)
                self.assertCountEqual(order, initial.ARMS)
                self.assertEqual(abs(order.index("c") - order.index("m")), 1)
                first, second = sorted((order.index("c"), order.index("m")))
                other = initial.order(i, 12000 - deadline)
                self.assertEqual(other[first:second + 1], order[first:second + 1][::-1])
            self.assertEqual(Counter(initial.order(i, deadline).index("c") <
                                     initial.order(i, deadline).index("m") for i in range(32)),
                             {True: 16, False: 16})

    def test_matrix_walk(self):
        case = dict(num_customers=2, vehicle_capacity=5,
                    customers=[dict(id=i, delivery_demand=delivery, pickup_demand=pickup)
                               for i, delivery, pickup in [(2, 2, 1), (1, 3, 4)]],
                    distance_matrix=[[0, 2, 4], [5, 10, 6], [7, 3, 20]])
        self.assertTrue(initial.verify(case, [[1, 3], [2, 4]], 48))
        self.assertTrue(initial.verify(case, [[1, 2, 4, 3]], 36))
        self.assertFalse(initial.verify(case, [[1, 3, 2, 4]], 45))
        self.assertFalse(initial.verify(case, [[3, 1], [2, 4]], 48))
        self.assertFalse(initial.verify(case, [[1, 3], [2, 3]], 48))
        self.assertFalse(initial.verify(case, [[1, 3], [2, 4]], 47))
        self.assertFalse(initial.verify(case, [[1, 3], [2, 4], []], 48))
        self.assertFalse(initial.verify(case, [[True, 3], [2, 4]], 48))

    def test_persistence(self):
        start = [[1, 4], [2, 3, 5, 6]]
        control = [[1, 2, 4, 5], [3, 6]]
        final = [[2, 5], [1, 3, 4, 6]]
        report = initial.persistence(start, control, final)
        self.assertEqual(report["moved"], 2)
        self.assertEqual(report["vs_control"]["moved"], 2)
        self.assertEqual(initial.persistence(start, control, start[::-1])["moved"], 0)
        self.assertEqual(initial.split_partners(final, n=3), 0)
        self.assertEqual(initial.pair_persistence(start, control, final, n=3),
                         dict(initial=4, retained=0, share=0))
        self.assertIsNone(initial.pair_persistence(start, start, final, n=3)["share"])

    def test_gate_and_missing_cell(self):
        rows = panel()
        self.assertTrue(initial.decide(rows, independent_checks=CHECKS)["passed"])
        self.assertFalse(initial.decide(rows, independent_checks={})["passed"])
        self.assertFalse(initial.decide(rows[:-1] + [rows[0]], independent_checks=CHECKS)["passed"])
        self.assertIn("invalid_row_key", initial.decide(rows[:-1] + [[1]], independent_checks=CHECKS)["failures"])
        self.assertIn("independent:not_an_object", initial.decide(rows, independent_checks=[1])["failures"])
        rows[0]["late"] = True
        self.assertIn("late:0:2000:c", initial.decide(rows, independent_checks=CHECKS)["failures"])

    def test_drop_best_uses_paired_difference(self):
        rows = panel()
        for row in rows:
            if row["ms"] == 10000 and row["arm"] == "v":
                row["cost"] = 1031 if row["case"] == "0" else 998
        report = initial.decide(rows, independent_checks=CHECKS)
        self.assertEqual(report["failures"], ["contrast_drop_best:v:10000"])
        self.assertGreater(report["deadlines"][10000]["contrasts"]["v"]["mean"], 0)

    def test_zero_baseline_and_layout(self):
        rows = panel()
        for row in rows:
            if row["ms"] == 10000 and row["case"] == "0":
                row["cost"] = 0
            elif row["ms"] == 10000 and row["layout"] == "U" and row["arm"] == "m":
                row["cost"] = 1000
        self.assertIn("primary_win_layouts:10000", initial.decide(rows, independent_checks=CHECKS)["failures"])
        next(row for row in rows if row["ms"] == 10000 and row["case"] == "0" and row["arm"] == "m")["cost"] = 1
        self.assertIn("zero_control_loss:0:10000:m", initial.decide(rows, independent_checks=CHECKS)["failures"])


if __name__ == "__main__":
    unittest.main()
