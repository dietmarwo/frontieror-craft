"""Test exact subset diagnosis with independently scored fixtures."""

from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from edit_diagnosis import diagnose_edits


class EditDiagnosisTests(unittest.TestCase):
    def test_joint_improvement_and_infeasible_subset(self):
        costs = {
            (): 10,
            ("first",): 12,
            ("second",): 10,
            ("third",): None,
            ("first", "second"): 8,
            ("first", "third"): 9,
            ("second", "third"): 8,
            ("first", "second", "third"): 6,
        }
        called = []

        def evaluate(subset):
            called.append(subset)
            return costs[subset]

        result = diagnose_edits(("first", "second", "third"), evaluate, max_evaluations=8)
        self.assertEqual(called, list(costs))
        self.assertEqual((result["evaluations"], result["feasible"], result["infeasible"]), (8, 7, 1))
        self.assertEqual(result["baseline"], dict(changes=(), cost=10, gain=0))
        self.assertEqual(result["full"], dict(changes=("first", "second", "third"), cost=6, gain=4))
        self.assertEqual(result["best"], result["full"])
        self.assertEqual(result["smallest_improving"], dict(changes=("first", "second"), cost=8, gain=2))
        self.assertEqual(result["singleton_gains"], {"first": -2, "second": 0, "third": None})
        self.assertEqual(result["subsets"][4:7], [
            dict(changes=("first", "second"), cost=8, gain=2),
            dict(changes=("first", "third"), cost=9, gain=1),
            dict(changes=("second", "third"), cost=8, gain=2),
        ])

    def test_maximizes_and_keeps_large_integer_gains_exact(self):
        base = 10**400
        costs = {(): base, ("a",): base + 1, ("b",): base + 2, ("a", "b"): base + 3}
        result = diagnose_edits(("a", "b"), costs.__getitem__, direction="max", max_evaluations=4)
        self.assertEqual(result["best"], dict(changes=("a", "b"), cost=base + 3, gain=3))
        self.assertEqual(result["smallest_improving"], dict(changes=("b",), cost=base + 2, gain=2))
        self.assertEqual(result["singleton_gains"], {"a": 1, "b": 2})
        self.assertIs(type(result["best"]["gain"]), int)

    def test_handles_infeasible_baseline_and_no_feasible_subsets(self):
        costs = {(): None, ("a",): 5, ("b",): None, ("a", "b"): None}
        result = diagnose_edits(("a", "b"), costs.__getitem__, max_evaluations=4)
        self.assertEqual(result["baseline"], dict(changes=(), cost=None, gain=None))
        self.assertEqual(result["full"], dict(changes=("a", "b"), cost=None, gain=None))
        self.assertEqual(result["best"], dict(changes=("a",), cost=5, gain=None))
        self.assertIsNone(result["smallest_improving"])
        self.assertEqual(result["singleton_gains"], {"a": None, "b": None})
        result = diagnose_edits(("a",), lambda _: None, max_evaluations=2)
        self.assertIsNone(result["best"])
        self.assertEqual(result["infeasible"], 2)

    def test_zero_edits_evaluates_baseline_once(self):
        called = []
        result = diagnose_edits((), lambda subset: called.append(subset) or 3, max_evaluations=1)
        self.assertEqual(called, [()])
        self.assertEqual(result["baseline"], result["full"])
        self.assertEqual(result["baseline"], result["best"])
        self.assertIsNone(result["smallest_improving"])
        self.assertEqual(result["singleton_gains"], {})

    def test_keeps_mixed_and_overflowing_gains_exact(self):
        for baseline, cost, expected in (
            (2**53 + 1, float(2**53), 1),
            (Decimal("0.3"), Fraction(1, 5), Fraction(1, 10)),
            (1.5, 1.25, 0.25),
            (1e308, -1e308, 2 * Fraction(1e308)),
        ):
            with self.subTest(baseline=baseline, cost=cost):
                result = diagnose_edits(("a",), lambda subset: cost if subset else baseline,
                                        max_evaluations=2)
                self.assertEqual(result["singleton_gains"]["a"], expected)
                self.assertEqual(result["smallest_improving"], result["full"])

    def test_preflight_rejects_invalid_requests_without_evaluating(self):
        for changes, options, message in (
            (("a", "b"), {"max_evaluations": 3}, "exceed max_evaluations"),
            (("a", "a"), {"max_evaluations": 4}, "unique"),
            ((" ",), {"max_evaluations": 2}, "nonempty strings"),
            ("a", {"max_evaluations": 2}, "collection"),
            ((), {"max_evaluations": True}, "positive integer"),
            ((), {"max_evaluations": 0}, "positive integer"),
            ((), {"direction": "average", "max_evaluations": 1}, "direction"),
        ):
            with self.subTest(changes=changes, options=options):
                with self.assertRaisesRegex(ValueError, message):
                    diagnose_edits(changes, lambda _: self.fail("evaluated before preflight"), **options)

    def test_rejects_unchecked_result_types_and_nonfinite_costs(self):
        for cost in (True, "10", 1j, float("nan"), float("inf"), Decimal("-Infinity")):
            with self.subTest(cost=cost):
                with self.assertRaisesRegex(ValueError, "finite real cost"):
                    diagnose_edits((), lambda _: cost, max_evaluations=1)

    def test_ties_keep_the_first_subset(self):
        costs = {(): 5, ("a",): 3, ("b",): 3, ("a", "b"): 3}
        for direction, sign in (("min", 1), ("max", -1)):
            with self.subTest(direction=direction):
                result = diagnose_edits(("a", "b"), lambda s: sign * costs[s],
                                        direction=direction, max_evaluations=4)
                self.assertEqual(result["best"]["changes"], ("a",))
                self.assertEqual(result["smallest_improving"]["changes"], ("a",))

    def test_evaluator_failure_propagates(self):
        error = RuntimeError("checker failed")

        def evaluate(_):
            raise error

        with self.assertRaises(RuntimeError) as caught:
            diagnose_edits(("a",), evaluate, max_evaluations=2)
        self.assertIs(caught.exception, error)


if __name__ == "__main__":
    unittest.main()
