"""Independent examples for the offline contract audit."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from checker_contract import audit


class ContractTest(unittest.TestCase):
    def test_feasibility_only(self):
        answer = {"objective_value": 13, "units": [3, 2]}
        report = {"feasible": True}

        def cost(prices, decisions):
            self.assertNotIn("objective_value", decisions)
            return sum(p * u for p, u in zip(prices, decisions["units"], strict=True))

        r = audit(report, answer, instance=[3, 2], recompute=cost)
        self.assertFalse(r["compatible"])
        self.assertTrue(r["diagnostic_match"])
        self.assertEqual(r["reason"], "missing_computed_objective")
        self.assertEqual(answer["objective_value"], 13)
        self.assertNotIn("computed_objective_value", report)
        self.assertFalse(audit(report, answer, instance=[3, 3], recompute=cost)["diagnostic_match"])

    def test_exact_independent_values(self):
        for good in (0, 1, 2**53 + 1, -0.25, 1e-300):
            answer = {"objective_value": good}
            report = {"feasible": True, "computed_objective_value": good}
            self.assertTrue(audit(report, answer)["compatible"])
            bad = (True, None, float("nan"), float("inf"), math.nextafter(good, math.inf))
            for n in bad:
                self.assertFalse(audit(report, {"objective_value": n})["compatible"])
                self.assertFalse(audit(dict(report, computed_objective_value=n), answer)["compatible"])
                self.assertFalse(audit(report, answer, recompute=lambda _, __: n)["compatible"])
            self.assertFalse(audit(dict(report, feasible=1), answer)["compatible"])
            self.assertFalse(audit(dict(report, feasible=False), answer)["compatible"])
        self.assertFalse(audit({"feasible": True, "computed_objective_value": float(2**53)},
                               {"objective_value": 2**53 + 1})["compatible"])

    def test_invalid_input_does_not_pass(self):
        report = {"feasible": True, "computed_objective_value": 1}
        answer = {"objective_value": 1}
        self.assertFalse(audit(report, answer, recompute=lambda a, b: b["missing"])["compatible"])
        self.assertFalse(audit(None, answer)["compatible"])
        self.assertFalse(audit(report, [])["compatible"])


if __name__ == "__main__":
    unittest.main()
