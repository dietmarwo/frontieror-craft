"""Known-answer smoke tests for the three exact native wheels."""
from dataclasses import replace
from importlib.metadata import version
from math import inf
import unittest

import lp_ip_craft as lp
from lp_ip_craft import decomposition as dec
import scheduling_craft as sc
from vrp_craft import rich, vrpddp


def box(objective, upper, *, sense="minimize"):
    return lp.Model(sense=sense, objective=objective, lower=[0] * len(objective),
                    upper=upper, kinds=["continuous"] * len(objective),
                    row_lower=[], row_upper=[], indptr=[0], indices=[], values=[])


class WheelSmoke(unittest.TestCase):
    def test_versions(self):
        for name, expected in {
            "vrp-craft": "0.5.0", "scheduling-craft": "0.1.0", "lp-ip-craft": "0.37.0",
        }.items():
            with self.subTest(name=name):
                self.assertEqual(version(name), expected)

    def test_divisible_delivery_pickup(self):
        data = {
            "num_customers": 2, "vehicle_capacity": 4,
            "customers": [
                {"id": 1, "delivery_demand": 4, "pickup_demand": 4},
                {"id": 2, "delivery_demand": 3, "pickup_demand": 2},
            ],
            "distance_matrix": [[0, 3, 3], [3, 0, 1], [3, 1, 0]],
        }
        result = vrpddp.solve(data, time_limit=None, iterations=20, workers=1, seed=17)
        self.assertEqual(vrpddp.validate_solution(data, result), 12)
        self.assertEqual(result["objective_value"], 12)

    def test_paired_delivery_pickup_search(self):
        # The call that the 0.5.0 guide describes: two searches, per-worker results.
        data = {
            "num_customers": 3, "vehicle_capacity": 10,
            "customers": [
                {"id": 1, "delivery_demand": 8, "pickup_demand": 2},
                {"id": 2, "delivery_demand": 2, "pickup_demand": 8},
                {"id": 3, "delivery_demand": 0, "pickup_demand": 0},
            ],
            "distance_matrix": [[0, 5, 5, 2], [5, 0, 1, 3], [5, 1, 0, 3], [2, 3, 3, 0]],
        }
        stats = {}
        result = vrpddp.solve(data, strategy="dual", workers=2, time_limit=None, iterations=40,
                              seed=17, stats=stats)
        self.assertEqual(vrpddp.validate_solution(data, result), result["objective_value"])
        self.assertEqual([worker["mode"] for worker in stats["ils_workers"]], ["joint", "separate"])
        classic = vrpddp.solve(data, time_limit=None, iterations=40, seed=17)
        self.assertLessEqual(result["objective_value"], classic["objective_value"])
        with self.assertRaises(ValueError):
            vrpddp.solve(data, strategy="dual", workers=1, time_limit=0)

    def test_schedule_work_cap_is_reported(self):
        # The 0.1.0 guide tells the solver to test stop_reason and continue with improve.
        jobs = [[{"alternatives": [{"machine": (j + k) % 3, "duration": 2 + (3 * j + k) % 5},
                                   {"machine": (j + k + 1) % 3, "duration": 3 + (j + 2 * k) % 4}]}
                 for k in range(3)] for j in range(6)]
        problem = sc.shop.Flexible(3, jobs)
        capped = sc.solve(problem, limits=sc.Limits(seconds=5, max_moves=200, seed=41))
        self.assertEqual(capped.stop_reason, "work_limit")
        self.assertTrue(sc.check(problem, capped.solution).feasible)
        longer = sc.improve(problem, capped.solution,
                            limits=sc.Limits(seconds=5, max_moves=20_000, seed=41))
        self.assertLessEqual(longer.objective, capped.objective)
        self.assertTrue(sc.check(problem, longer.solution).feasible)

    def test_robust_required_edge_routing(self):
        network = rich.Network(3, [
            rich.Edge(0, 1, 2), rich.Edge(1, 2, 2, True), rich.Edge(2, 0, 2),
        ])
        problem = rich.Problem(
            network.matrix, network.matrix,
            tasks=[rich.Task(network.modes(1, cost=2, duration=2), demand=2, open=0, close=20),
                   rich.Task([rich.Mode(2, 2, cost=0, duration=0)], demand=1, open=0, close=20)],
            vehicles=[rich.Vehicle(depot=0, capacity=4, fixed=1, rate=1, start=0, end=20),
                      rich.Vehicle(depot=0, capacity=3, fixed=2, rate=1, start=0, end=20)],
            uncertainty=rich.Budgeted(1, [1, 1]),
        )
        for risk, cost in [(problem.uncertainty, 7), (rich.Budgeted(2, [1, 1]), 15),
                           (rich.Scenarios([[3, 2]]), 15)]:
            with self.subTest(risk=risk):
                case = replace(problem, uncertainty=risk)
                result = rich.solve(case, exact=True)
                self.assertEqual(result.status, "optimal")
                self.assertEqual(result.cost, cost)
                self.assertEqual(rich.check(case, result.plan).cost, cost)

        impossible = replace(problem, vehicles=problem.vehicles[:1], uncertainty=rich.Budgeted(2, [1, 1]))
        rejected = rich.solve(impossible, exact=True)
        self.assertEqual(rejected.status, "infeasible")
        self.assertIsNone(rejected.plan)

    def test_binary_kernels(self):
        limits = lp.SelectionLimits(time_limit_seconds=None, max_work=100_000)
        for model, chosen, expected in [
            (lp.SelectionModel([4, 7, 6], sense="maximize",
                               rows=[lp.Row([0, 1, 2], [1, 3, 2], upper=3)]), (0, 2), 10),
            (lp.SelectionModel([4, 7, 6], sense="maximize",
                               conflicts=[(0, 2), (1, 2)]), (0, 1), 11),
            (lp.SelectionModel([2, 1, 3], sense="maximize", conflicts=[(0, 2)],
                               quadratic=[(0, 1, 5)]), (0, 1), 8),
        ]:
            result = lp.solve_selection(model, limits=limits)
            self.assertEqual(result.status, "feasible")
            self.assertEqual(set(result.selected_ids), set(chosen))
            self.assertEqual(result.objective, expected)

        weights = [4, 2, 2]
        assignment = lp.AssignmentModel(3, 3, weights=[[w] for w in weights],
                                        capacities=[[4]] * 3, open_costs=[1] * 3)
        result = lp.solve_assignment(
            assignment, limits=lp.AssignmentLimits(time_limit_seconds=None, max_work=100_000))
        self.assertEqual(result.status, "feasible")
        self.assertEqual(sorted(item for items in result.bins().values() for item in items), [0, 1, 2])
        self.assertEqual(sorted(sum(weights[item] for item in items) for items in result.bins().values()),
                         [4, 4])
        self.assertEqual(result.objective, 2)

    def test_partition_opt_in_and_fallback(self):
        snapshot = lp.PartitionSnapshot("cover", 0, [10, 20], [71, 83, 95],
                                        [0, 1, 2, 4], [0, 1, 0, 1], [5, 8, 9], [71, 83])
        limits = lp.PartitionLimits(time_limit_seconds=None, max_work=100_000, residual_node_limit=1)
        operations = [
            lp.PartitionDestroy("highest_cost", 2),
            lp.PartitionRepair("exact_cover", 12),
            lp.PartitionAccept(),
        ]
        baseline = lp.solve_partition(snapshot, start=[71, 83], limits=limits,
                                      operations=operations, seed=17)
        repair = lp.solve_partition(snapshot, start=[71, 83], operations=operations,
                                    limits=replace(limits, residual_fallback=True), seed=17)
        self.assertEqual(baseline.selected_ids, (71, 83))
        self.assertEqual(baseline.objective, 13)
        self.assertEqual(baseline.diagnostics.truncated_node_limit, 1)
        self.assertEqual(baseline.diagnostics.residual_fallbacks, 0)
        self.assertEqual(repair.status, "feasible")
        self.assertEqual(repair.selected_ids, (95,))
        self.assertEqual(repair.objective, 9)
        self.assertEqual(repair.diagnostics.residual_fallbacks, 1)
        exhausted = lp.solve_partition(snapshot, limits=replace(limits, max_work=0),
                                       start=[71, 83], seed=17)
        self.assertEqual(exhausted.selected_ids, (71, 83))
        self.assertEqual(exhausted.objective, 13)

    def test_lp_session(self):
        with lp.LpSession(box([2], [7], sense="maximize")) as session:
            first = session.solve()
            self.assertEqual(first.result.status, "optimal")
            self.assertEqual(first.result.candidate, [7])
            session.apply([lp.AppendRows([lp.SessionRow(31, [0], [1], upper=3)])], first.revision)
            second = session.solve()
            self.assertEqual(second.result.status, "optimal")
            self.assertEqual(second.result.candidate, [3])
            self.assertEqual(second.result.evaluation.objective, 6)
            self.assertEqual(second.reuse, "basis")

    def test_budgeted_lp(self):
        model = lp.Model(sense="maximize", objective=[5], lower=[0], upper=[10],
                         row_lower=[-inf], row_upper=[12], indptr=[0, 1], indices=[0], values=[2])
        counterpart, mapping = dec.budget_counterpart(model, {0: ([1], 1)})
        result = lp.solve(counterpart, backend="native")
        self.assertEqual(result.status, "optimal")
        x = result.candidate[:mapping.original_columns]
        self.assertAlmostEqual(x[0], 4)
        self.assertAlmostEqual(dec.worst_case_activity([0], [2], [1], 1, x), 12)
        self.assertAlmostEqual(result.evaluation.objective, 20)

    def test_scenario_recourse(self):
        # Pay 2 per reserved unit, then 5 per unit of residual demand.
        first = box([2], [8])
        residual = lp.Model(objective=[5], lower=[0], upper=[inf], row_lower=[0],
                            row_upper=[inf], indptr=[0, 1], indices=[0], values=[1])
        scenarios = [dec.Scenario(p, technology=([0, 1], [0], [1]), row_lower=[d])
                     for p, d in [(0.25, 2), (0.75, 5)]]
        recourse = dec.ScenarioRecourse(residual, scenarios, 1)
        self.addCleanup(recourse.close)
        self.assertAlmostEqual(recourse.evaluate([3]).value, 7.5)
        extensive = lp.solve(dec.extensive_form(first, recourse), backend="native")
        self.assertEqual(extensive.status, "optimal")
        self.assertAlmostEqual(extensive.evaluation.objective, 10)
        result = dec.benders(first, recourse, theta_lower=0)
        self.assertEqual(result.stop_reason, "optimal")
        self.assertAlmostEqual(result.x[0], 5)
        self.assertAlmostEqual(result.upper_bound, 10)

    def test_scheduling_families(self):
        marker = {"duration": 0, "renewable": [0], "nonrenewable": [0]}
        work = {"duration": 3, "renewable": [1], "nonrenewable": [1]}
        bounds = {"minimum": 1, "maximum": 1}
        cases = [
            (sc.shop.JobShop(machine_count=1, jobs=[
                {"release_date": 0, "due_date": 1, "weight": 2,
                 "operations": [{"machine": 0, "duration": 3}]},
            ]), 4),
            (sc.roster.DutyPartition(2, [
                {"trips": [0], "cost": 4}, {"trips": [1], "cost": 6},
                {"trips": [0, 1], "cost": 7},
            ]), 7),
            (sc.parallel.WeightedCompletion(machines=2, processing_times=[[3, 9], [7, 2]],
                                            weights=[3, 4]), 17),
            (sc.parallel.LoadBalance(processing_times=[5, 3, 2], machines=2), 0),
            (sc.project.MultimodeRCPSP(
                projects=[{"release": 1, "source": 0, "sink": 2}],
                jobs=[{"project": 0, "successors": next_jobs, "modes": modes}
                      for next_jobs, modes in [([1], [marker]), ([2], [work]), ([], [marker])]],
                renewable_capacities=[1], nonrenewable_capacities=[1],
            ), 0),
            (sc.project.CalendarProject([0, 2, 0], [(0, 1, 0), (1, 2, 2)], 5, [
                {"periods": [1], "capacity": 0, "demands": [0, 1, 0]},
            ]), 3),
            (sc.roster.ShiftRoster([240], [{
                "max_shifts": [1], "min_minutes": 240, "max_minutes": 240,
                "min_work_run": 1, "max_work_run": 1, "min_rest_run": 1,
                "max_weekends": 1, "unavailable": [],
            }], [[{"preferred": 1, "under": 7, "over": 2}]]), 0),
            (sc.roster.NurseScheduling(
                skill_count=1, shifts=[{"consecutive": bounds}],
                nurses=[{"skills": [0], "total_work": bounds, "consecutive_work": bounds,
                         "consecutive_rest": bounds, "max_worked_weekends": 1, "preferred_off": []}],
                demand=[[[{"minimum": 1, "optimal": 1}]]],
                weights=dict.fromkeys(["coverage", "consecutive_work", "consecutive_shift",
                                       "consecutive_rest", "preference", "incomplete_weekend",
                                       "total_work", "worked_weekends"], 2),
            ), 0),
        ]
        for problem, expected in cases:
            with self.subTest(model=problem.model):
                result = sc.solve(problem, limits=sc.Limits(seconds=0.1, seed=17))
                self.assertIsNotNone(result.solution, result)
                audit = sc.check(problem, result.solution)
                self.assertTrue(audit.feasible, audit)
                self.assertAlmostEqual(audit.objective, expected)
                self.assertAlmostEqual(result.objective, audit.objective)


if __name__ == "__main__":
    unittest.main()
