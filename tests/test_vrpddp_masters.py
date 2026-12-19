"""Fixed-pool VRPDDP master tests.

Run the HiGHS and CP-SAT test methods in separate interpreter invocations
if the installed wheels cannot load their HiGHS libraries in one process.
"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import vrpddp_masters as masters


POOL = [
    (25, [1, 3]), (25, [2, 4]), (6, [3, 2]), (7, [1, 4]), (15, [1, 2, 3, 4]),
    (1, [1]), (1, [2]), (1, [3]), (1, [4]),
]
WARM = [0, 1]
BEST = [2, 3]
BEST_VALUES = [int(col in BEST) for col in range(len(POOL))]


class MasterEngines(unittest.TestCase):
    def check_engine(self, engine):
        result = masters.solve(POOL, 4, WARM, engine, 3.)
        if result["status"].startswith("unavailable:"):
            self.skipTest(result["status"])
        self.assertEqual(result["selected"], BEST, result)
        self.assertEqual(result["cost"], 13, result)
        self.assertEqual(result["bound"], 13., result)
        self.assertTrue(result["proved"], result)
        self.assertGreater(result["elapsed"], 0.)

    def test_highs(self):
        self.check_engine("highs")

    def test_cp(self):
        self.check_engine("cp")

    def test_craft(self):
        self.check_engine("craft")


class MasterFallback(unittest.TestCase):
    def test_zero_budget_preserves_warm(self):
        with patch.dict(masters._ENGINES, {"highs": None}):
            result = masters.solve(POOL, 4, WARM, "highs", 0.)
        self.assertEqual(result["selected"], WARM)
        self.assertEqual(result["cost"], 50)
        self.assertEqual(result["status"], "budget_exhausted")
        self.assertFalse(result["proved"])
        self.assertIsNone(result["bound"])

    def test_setup_expiration_prevents_native_call(self):
        with patch.object(masters, "monotonic", side_effect=[1., 1.1, 2., 2.01]):
            with patch.dict(masters._ENGINES, {"cp": None}):
                result = masters.solve(POOL, 4, WARM, "cp", .5)
        self.assertEqual(result["status"], "budget_exhausted")
        self.assertEqual(result["selected"], WARM)

    def test_time_limit_keeps_checked_improvement_without_proof(self):
        def backend(costs, members, start, deadline):
            self.assertEqual(start, [1, 1] + [0] * 7)
            return "limit", False, BEST_VALUES, 11.

        with patch.dict(masters._ENGINES, {"craft": backend}):
            result = masters.solve(POOL, 4, WARM, "craft", 1.)
        self.assertEqual(result["selected"], BEST)
        self.assertEqual(result["cost"], 13)
        self.assertEqual(result["bound"], 11.)
        self.assertFalse(result["proved"])

    def test_invalid_incumbent_or_bound_cannot_prove_pool(self):
        cases = [
            ([0] * 5 + [1] * 4, 4., WARM),  # Over the route count limit.
            ([.5, 1] + [0] * 7, 50., WARM),  # Fractional solution.
            (BEST_VALUES, 14., BEST),        # Lower bound exceeds candidate cost.
            (BEST_VALUES, 11., BEST),        # Lower bound does not match the cost.
        ]
        for values, bound, selected in cases:
            with self.subTest(bound=bound, values=values):
                def backend(*_):
                    return "optimal", True, values, bound

                with patch.dict(masters._ENGINES, {"highs": backend}):
                    result = masters.solve(POOL, 4, WARM, "highs", 1.)
                self.assertEqual(result["selected"], selected)
                self.assertFalse(result["proved"])

    def test_native_failure_leaves_warm_incumbent(self):
        def backend(*_):
            raise RuntimeError("native error")

        with patch.dict(masters._ENGINES, {"craft": backend}):
            result = masters.solve(POOL, 4, WARM, "craft", 1.)
        self.assertEqual(result["selected"], WARM)
        self.assertIn("native error", result["status"])
        self.assertFalse(result["proved"])


if __name__ == "__main__":
    unittest.main()
