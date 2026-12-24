"""Synthetic tests for the independent discovery portfolio analysis."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from discovery_portfolio import analyze


def start(case="case", method="search", seed=0, cost=100, **changes):
    row = dict(case=case, method=method, seed=seed, budget=1, cpus=1, limit=10,
               valid=True, clean=True, wall=0.8, cost=cost)
    row.update(changes)
    return row


class PortfolioTests(unittest.TestCase):
    def test_prefix_order_budget_and_hit_rates(self):
        rows = [start(method="base", budget=4, cpus=1, wall=3.4)]
        ordered_seeds = [90, 2, 60, 3, 10, 4, 80, 5, 1]
        costs = [105, 97, 60, None, 103, 99, 90, 101, 96]
        rows.extend(start(seed=seed, cost=cost, budget=0.5, cpus=2, limit=3,
                          wall=3 if seed == 60 else 0.45, valid=cost is not None)
                    for seed, cost in zip(ordered_seeds, costs))
        result = analyze(rows)
        case = result["cases"]["case"]
        method = case["methods"]["search"]
        prefixes = method["prefixes"]
        self.assertEqual(list(prefixes), ["1", "2", "4", "8"])
        self.assertEqual(prefixes["4"]["seeds"], ordered_seeds[:4])
        self.assertEqual(prefixes["1"]["outcome"], "loss")
        self.assertEqual(prefixes["2"]["budget_relation"], "lower")
        self.assertEqual(prefixes["4"]["budget_relation"], "equal")
        self.assertFalse(prefixes["4"]["same_cpus"])
        self.assertFalse(prefixes["4"]["same_process_limit"])
        self.assertEqual(prefixes["8"]["budget_relation"], "additional")
        self.assertEqual([prefixes[k]["best_cost"] for k in prefixes], [105, 97, 97, 90])
        self.assertEqual(prefixes["4"]["median_cost"], 101)
        self.assertEqual(prefixes["4"]["accepted"], 2)
        self.assertEqual(prefixes["4"]["unsafe"], 2)
        self.assertEqual(prefixes["4"]["safety_counts"]["late"], 1)
        self.assertEqual(prefixes["4"]["safety_counts"]["missing cost"], 1)
        self.assertEqual(prefixes["4"]["measured_wall_s"], dict(count=4, sum=4.35, median=0.45, maximum=3))
        self.assertFalse(prefixes["1"]["observed_material_hit"])
        self.assertTrue(prefixes["2"]["observed_material_hit"])
        self.assertEqual(prefixes["4"]["start_hit_rate"], 0.25)
        self.assertAlmostEqual(prefixes["2"]["best_of_k_hit_rate"], 1 - 15 / 36)
        self.assertEqual(method["full"]["count"], 9)
        self.assertEqual(method["full"]["nominal_cpu_seconds"], 9)
        self.assertEqual(method["full"]["best_of_k_hit_rate"], 1)
        self.assertEqual(method["full"]["start_hit_rate"], 3 / 9)
        self.assertEqual(case["headroom"], 0.1)
        self.assertEqual(case["sensitivity"], 0.15)
        self.assertTrue(method["feasibility_varies"])
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_outcomes_are_separate_and_keep_case_identity(self):
        rows = [start(case=c, method="base") for c in ("tie", "loss", "late", "unclean", "missing")]
        rows.extend([
            start(case="tie"), start(case="loss", cost=110),
            start(case="late", cost=1, wall=10), start(case="unclean", cost=1, clean=False),
            start(case="missing", cost=1, wall=None),
            start(case="rescue", method="base", valid=False, cost=None), start(case="rescue", cost=105),
            start(case="both", method="base", valid=False, cost=None), start(case="both", valid=False),
            start(case="absent"), start(case="no challenger", method="base"),
        ])
        result = analyze(rows)
        method = result["summary"]["methods"]["search"]
        equal = method["full"]["equal"]
        self.assertEqual(equal["outcomes"], dict(win=[], tie=["tie"], loss=["loss"], rescue=["rescue"],
                                                 feasibility_loss=["late", "missing", "unclean"],
                                                 both_unsafe=["both"], missing_base=[]))
        self.assertEqual(equal["late_cases"], ["late"])
        self.assertEqual(equal["missing_measurement_cases"], ["missing"])
        self.assertEqual(equal["unsafe_cases"], ["both", "late", "missing", "unclean"])
        self.assertEqual(method["full"]["missing_base"]["outcomes"]["missing_base"], ["absent"])
        self.assertEqual(method["missing_cases"], ["no challenger"])
        self.assertEqual(result["summary"]["rescued_cases"], ["rescue"])
        self.assertEqual(result["summary"]["missing_base_cases"], ["absent"])
        self.assertEqual(result["summary"]["unsafe_base_cases"], ["both", "rescue"])
        cases = result["cases"]
        self.assertEqual(cases["rescue"]["methods"]["search"]["full"]["start_rescue_rate"], 1)
        self.assertIsNone(cases["rescue"]["methods"]["search"]["full"]["start_hit_rate"])
        self.assertIsNone(cases["absent"]["methods"]["search"]["full"]["start_rescue_rate"])
        self.assertEqual(cases["missing"]["methods"]["search"]["starts"][0]["issues"], ["missing wall"])

    def test_oracle_marginals_and_seed_spread_maximize(self):
        rows = [start(method="base", cost=-100, budget=0.3),
                start(method="unique", cost=-90, budget=0.1),
                start(method="unique", seed=1, cost=-109, budget=0.1),
                start(method="unique", seed=2, cost=-104, budget=0.1),
                start(method="other", cost=-93), start(method="unsafe", cost=9000, clean=False)]
        result = analyze(rows, sense="maximize")
        case = result["cases"]["case"]
        self.assertTrue(result["diagnostic_only"])
        self.assertEqual(case["headroom"], 0.1)
        self.assertEqual(case["disagreement"], 0.1)
        self.assertEqual(case["sensitivity"], 0.19)
        self.assertEqual(case["methods_with_answers"], 3)
        self.assertEqual(case["oracle"]["winning_methods"], ["unique"])
        self.assertEqual(case["oracle"]["marginal_contributions"]["unique"],
                         dict(best_cost_without_method=-93, marginal_gain=0.03, unique_rescue=False))
        self.assertEqual(case["oracle"]["marginal_contributions"]["other"]["marginal_gain"], 0)
        self.assertEqual(result["summary"]["methods"]["unique"]["positive_marginal_cases"], ["case"])
        self.assertEqual(case["methods"]["unique"]["full"]["budget_relation"], "equal")
        self.assertEqual(case["methods"]["other"]["full"]["budget_relation"], "additional")

        tied = analyze(rows + [start(method="tied", cost=-90)], sense="maximize")["cases"]["case"]["oracle"]
        self.assertEqual(tied["winning_methods"], ["tied", "unique"])
        self.assertEqual(tied["marginal_contributions"]["unique"]["marginal_gain"], 0)
        self.assertEqual(tied["marginal_contributions"]["tied"]["marginal_gain"], 0)

    def test_oracle_alternative_rescue_and_objective_marginal_remain_distinct(self):
        rows = [start(method="base", valid=False, cost=None), start(method="best", cost=9),
                start(method="other", cost=12)]
        case = analyze(rows)["cases"]["case"]
        self.assertTrue(case["rescue"])
        self.assertEqual(case["headroom"], 0)
        self.assertFalse(case["oracle"]["marginal_contributions"]["best"]["unique_rescue"])
        self.assertAlmostEqual(case["oracle"]["marginal_contributions"]["best"]["marginal_gain"], 1 / 3)
        oracle = analyze(rows[:2])["cases"]["case"]["oracle"]
        self.assertIsNone(oracle["gain_over_base"])
        self.assertTrue(oracle["marginal_contributions"]["best"]["unique_rescue"])
        self.assertIsNone(oracle["marginal_contributions"]["best"]["marginal_gain"])

    def test_exact_gain_below_threshold_and_zero_baseline(self):
        base = 100 * 10**19
        rows = [start(method="base", cost=base), start(cost=97 * 10**19 + 1),
                start(seed=3, cost=97 * 10**19)]
        stats = analyze(rows)["cases"]["case"]["methods"]["search"]["prefixes"]
        self.assertEqual(stats["1"]["outcome"], "win")
        self.assertFalse(stats["1"]["observed_material_hit"])
        self.assertTrue(stats["2"]["observed_material_hit"])
        result = analyze([start(method="base", cost=0), start(cost=-0.03)])
        self.assertEqual(result["cases"]["case"]["headroom"], 0.03)

    def test_material_outcomes_use_the_exact_threshold(self):
        for base, cost, expected in ((100, 97, "win"), (100, 97.01, "flat"), (100, 100, "flat"), (100, 103, "loss"),
                                     (100, 102.99, "flat"), (0.5, 0.47, "win"), (0.5, 0.48, "flat"),
                                     (None, 5, "win"), (5, None, "loss"), (None, None, None)):
            rows = [start(method=name, cost=value, valid=value is not None)
                    for name, value in (("base", base), ("search", cost))]
            full = analyze(rows)["cases"]["case"]["methods"]["search"]["full"]
            self.assertEqual(full["material"], expected, (base, cost))
        full = analyze([start(cost=5)])["cases"]["case"]["methods"]["search"]["full"]
        self.assertIsNone(full["material"])

    def test_bad_rows_and_options_are_rejected(self):
        rows = [start(method="base"), start()]
        invalid = [([], "nonempty"), (rows + [start()], "duplicate seed"),
                   (rows + [start(method="base", seed=7)], "one incumbent"),
                   (rows + [start(seed=1, budget=0.5)], "changed resources"),
                   (rows + [start(seed=1, cpus=2)], "changed resources"),
                   (rows + [start(seed=1, limit=8)], "changed resources"),
                   (rows[:1] + [dict(rows[1], extra=1)], "fields")]
        for field, value in (("case", " "), ("method", ""), ("cost", True), ("cost", float("nan")),
                             ("wall", -1), ("wall", float("inf")), ("cpus", True), ("cpus", 0),
                             ("budget", 0), ("limit", 0), ("seed", False), ("valid", 1), ("clean", None)):
            invalid.append(([rows[0], dict(rows[1], **{field: value})], field))
        for bad_rows, message in invalid:
            with self.subTest(message=message, rows=bad_rows), self.assertRaisesRegex(ValueError, message):
                analyze(bad_rows)
        for options in (dict(sense="invalid"), dict(min_gain=0), dict(min_gain=float("inf"))):
            with self.subTest(options=options), self.assertRaises(ValueError):
                analyze(rows, **options)


if __name__ == "__main__":
    unittest.main()
