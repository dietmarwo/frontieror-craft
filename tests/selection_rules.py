"""Run the portfolio tests with the image's declared HiGHS wheel."""
import sys
from pathlib import Path
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from classify import classify
from portfolio import select
from craft_guides import candidate_guides

class SelectionRules(unittest.TestCase):
    def test_cardinality(self):
        label = "Continuous portfolio weights with a convex quadratic objective. At most k assets."
        def plan(text, objective="minimize", packages=("highspy==1.15.1",)):
            profile = classify({"statement": text, "objective": objective}, [], "")
            ranked = select(profile, packages, 60)
            return [r["id"] for r in candidate_guides(ranked, packages)]
        self.assertIn("cardinality-qp", plan(label))
        self.assertIn("cardinality-qp", plan(label, packages=("highspy==1.16.1",)))
        for bad in ("Binary variables, convex quadratic objective, at most k assets.",
                    "Continuous weights, convex quadratic objective.", label + " Nonconvex constraints.",
                    label + " Quadratic constraints."):
            self.assertNotIn("cardinality-qp", plan(bad))
        self.assertNotIn("cardinality-qp", plan(label, objective="maximize"))
        for declaration in ((), ("highspy",), ("highspy==1.14.0",)):
            self.assertNotIn("cardinality-qp", plan(label, packages=declaration))

    def test_knapsack(self):
        p = dict(family="knapsack", confidence="high", features=["binary_selection"])
        pins = ["lp-ip-craft==0.37.0"]
        original = select(p, pins, 60)
        self.assertIn("500,000", original["floor"])
        self.assertNotIn("500,000", select(dict(p, features=["quadratic"]), pins, 60)["floor"])
        self.assertNotIn("500 items", candidate_guides(original, pins, legacy=True)[0]["guidance"])
        pins.append("highspy==1.15.1")
        self.assertNotIn("500 items", candidate_guides(select(p, pins, 60), pins, legacy=True)[0]["guidance"])
        pins[0] = "lp-ip-craft==0.38.0"
        text = candidate_guides(select(p, pins, 60), pins, legacy=True)[0]["guidance"]
        for token in ("500 items", "30%", "as start", "better checked answer"):
            self.assertIn(token, text)
        self.assertNotIn("'completed'", text)
        pins[0] = "lp-ip-craft==0.39.0"
        newer = candidate_guides(select(p, pins, 60), pins, legacy=True)[0]["guidance"]
        for token in ("500 items", "30%", "as start", "better checked answer", "'completed'"):
            self.assertIn(token, newer)

        pins[1] = "highspy==1.16.1"
        upgraded = candidate_guides(select(p, pins, 60), pins, legacy=True)[0]["guidance"]
        self.assertEqual(upgraded, newer)
        # 0.41.0, 0.42.0 and 0.44.0 have the solver of 0.39.0 and read the same with both HiGHS versions.
        for release in ("0.41.0", "0.42.0", "0.44.0"):
            for highs in ("highspy==1.15.1", "highspy==1.16.1"):
                same = ["lp-ip-craft==" + release, highs]
                self.assertEqual(candidate_guides(select(p, same, 60), same, legacy=True)[0]["guidance"], newer)
        for older in ("0.38.0", "0.37.0"):
            pins[0] = "lp-ip-craft==" + older
            historical = candidate_guides(select(p, pins, 60), pins, legacy=True)[0]["guidance"]
            self.assertNotIn("500 items", historical)

    def test_support_swap(self):
        import highspy as hp
        # min x0^2 + 2*x1^2 + 4*x2^2, sum x=1, at most two nonzeros
        def value(support):
            h = hp.Highs()
            h.setOptionValue("output_flag", False)
            h.setOptionValue("threads", 1)
            h.setOptionValue("time_limit", 1.)
            h.addVars(3, [0.]*3, [float(i in support) for i in range(3)])
            h.addRow(1., 1., 3, [0,1,2], [1.]*3)
            h.passHessian(3, 3, hp.HessianFormat.kTriangular, [0,1,2,3], [0,1,2], [2.,4.,8.])
            h.run()
            self.assertEqual(h.getModelStatus(), hp.HighsModelStatus.kOptimal)
            x = h.getSolution().col_value
            self.assertAlmostEqual(sum(x), 1.)
            self.assertTrue(all(0 <= a <= 1 for a in x))
            self.assertLessEqual(sum(a > 1e-8 for a in x), 2)
            obj = sum(d*a*a for d,a in zip([1,2,4],x))
            self.assertAlmostEqual(obj, h.getObjectiveValue())
            return obj
        self.assertAlmostEqual(value([1,2]), 4/3)
        self.assertAlmostEqual(min(value([0,1]), value([0,2])), 2/3)

if __name__ == "__main__":
    unittest.main()
