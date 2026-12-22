"""Known-answer smoke tests for the three exact native wheels."""
from dataclasses import replace
from importlib.metadata import PackageNotFoundError, version
from math import inf
import os
from pathlib import Path
import sys
from time import monotonic
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from capabilities import missing_native_mip

import lp_ip_craft as lp
from lp_ip_craft import decomposition as dec
import scheduling_craft as sc
from vrp_craft import rich, vrpddp
import vrp_craft as vrp


def box(objective, upper, *, sense="minimize"):
    return lp.Model(sense=sense, objective=objective, lower=[0] * len(objective),
                    upper=upper, kinds=["continuous"] * len(objective),
                    row_lower=[], row_upper=[], indptr=[0], indices=[], values=[])

# Releases with the colouring and sparse clique modes.
COLOURING = version("lp-ip-craft") in ("0.39.0", "0.41.0", "0.42.0", "0.44.0")


class WheelSmoke(unittest.TestCase):
    @unittest.skipUnless(version("vrp-craft") in ("0.6.0", "0.6.1", "0.6.2", "0.7.0"),
                         "dial-a-ride API starts at vrp-craft 0.6.0")
    def test_darp_checked_warm_start(self):
        from vrp_craft import darp

        def node(i, x, load):
            return dict(node_id=i, x=x, y=0, earliest_time=0, latest_time=10,
                        service_duration=0, load=load)

        data = dict(num_users=2, num_vehicles=1, vehicle_capacity=1, maximum_ride_time=2,
                    maximum_route_duration=10, nodes=[node(i, x, load) for i, (x, load) in enumerate(
                        [(0, 0), (1, 1), (3, 1), (2, -1), (4, -1), (0, 0)])])
        warm = darp.evaluate(data, {"0": [0, 1, 3, 2, 4, 5]})
        self.assertEqual(darp.validate_solution(data, warm), 8)
        answer = darp.solve(data, workers=1, time_limit=0.1, warm_start=warm)
        self.assertEqual(darp.validate_solution(data, answer), 8)
        self.assertEqual(darp.solve(data, workers=1, time_limit=0, warm_start=warm), warm)
        self.assertIsNone(darp.solve(data, time_limit=0))

    @unittest.skipUnless(version("scheduling-craft") in ("0.2.0", "0.4.0", "0.5.0"),
                         "native_searches() starts at scheduling-craft 0.2.0")
    def test_native_search_note_matches_the_wheel(self):
        from craft_guides import NATIVE_SEARCH_IDS

        renamed = {"appointment": "robust-appointments", "personal": "personal-roster", "shift": "shift-roster"}
        compiled = {name.removesuffix("-search") for name in sc.native_searches()}
        self.assertEqual({renamed.get(name, name) for name in compiled}, set(NATIVE_SEARCH_IDS))

    def test_subset_tour_uses_original_ids(self):
        # Exhaustive comparison over 3! visits gives a tour of cost 8.
        costs = [[0, 2, 4, 3], [2, 0, 1, 4], [4, 1, 0, 2], [3, 4, 2, 0]]
        instance = vrp.Instance.from_matrix(costs, [0, 1, 1, 1], 3, ids=[10, 20, 40, 80])
        for budget in (dict(iterations=20), dict(time_limit=0.1)):
            with self.subTest(budget=budget):
                result = vrp.solve(instance, exact_routes=1, threads=1, **budget)
                self.assertTrue(result.feasible)
                self.assertEqual(len(result.routes), 1)
                self.assertCountEqual(result.routes[0], [20, 40, 80])
                self.assertEqual(vrp.check(instance, result.routes, exact_routes=1).cost, 8)

    def test_versions(self):
        path = Path(os.getenv("CRAFT_REQUIREMENTS", Path(__file__).with_name("requirements-craft.txt")))
        pins = dict(line.strip().split("==") for line in path.read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith("#"))
        self.assertEqual(set(pins), {"vrp-craft", "scheduling-craft", "lp-ip-craft"})
        for name, expected in pins.items():
            with self.subTest(name=name):
                self.assertEqual(version(name), expected)

    def test_checked_native_mip(self):
        self.assertIsNone(missing_native_mip(lp, evaluate=True))
        model = lp.Model(objective=[1., 3.], sense="minimize", lower=[0., 0.], upper=[1., 1.],
                         kinds=["binary", "binary"], row_lower=[1.], row_upper=[1.],
                         indptr=[0, 2], indices=[0, 1], values=[1., 1.])
        hint = [0., 1.]
        self.assertTrue(lp.evaluate(model, hint).feasible_candidate)
        result = lp.solve(model, backend="native", start=hint, options=lp.Options(threads=1),
                          backend_options=lp.NativeOptions(time_limit_seconds=3., mip_relative_gap=0.))
        self.assertEqual(result.status, "optimal")
        self.assertEqual(list(result.candidate), [1., 0.])
        self.assertAlmostEqual(result.best_bound, 1.)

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

    @unittest.skipUnless(COLOURING,
                         "colouring and sparse cliques start at 0.39.0")
    def test_colouring_and_sparse_clique(self):
        # The calls that the 0.39.0 binary-assignment and binary-clique guides describe.
        n = 5
        cycle = [(i, (i + 1) % n) for i in range(n)]
        model = lp.AssignmentModel(n, n, open_costs=[1] * n, conflicts=cycle)
        result = lp.solve_assignment(model, mode="colouring",
                                     limits=lp.AssignmentLimits(time_limit_seconds=1.0))
        self.assertEqual(result.objective, 3)
        self.assertEqual(model.check(result.assignment), result.objective)
        self.assertEqual(result.stop_reason, "proved")
        self.assertEqual(result.diagnostics["lower_bound"], result.objective)
        edges = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)] + [(i, i + 1) for i in range(4, 39)]
        clique = lp.SelectionModel([1.0] * 40, sense="maximize", clique_edges=edges, clique_mode="sparse")
        found = lp.solve_selection(clique, limits=lp.SelectionLimits(time_limit_seconds=1.0))
        self.assertEqual(sorted(found.selected_ids), [0, 1, 2, 3])
        self.assertEqual((found.stop_reason, found.bound), ("proved", 4))
        weighted = lp.SelectionModel([1.0] * 40, sense="maximize", clique_edges=edges, clique_mode="sparse",
                                     quadratic=[(0, 1, 0.5)])
        heuristic = lp.solve_selection(weighted, limits=lp.SelectionLimits(time_limit_seconds=0.3))
        self.assertIsNone(heuristic.bound)
        self.assertNotEqual(heuristic.stop_reason, "proved")
        self.assertEqual(weighted.check(heuristic.selected_ids), heuristic.objective)

    @unittest.skipUnless(COLOURING, "colouring starts at 0.39.0")
    def test_graph_colouring_guide_steps(self):
        # The steps of the graph-colouring guide on string vertex IDs with duplicate edges.
        import random
        rng = random.Random(5)
        names = [f"v{i}" for i in range(60)]
        raw = [(rng.choice(names), rng.choice(names)) for _ in range(400)]
        raw = [(a, b) for a, b in raw if a != b] + [("v0", "v1"), ("v1", "v0")]
        index = {name: i for i, name in enumerate(names)}
        edges = sorted({tuple(sorted((index[a], index[b]))) for a, b in raw})
        n = len(names)
        neighbours = [set() for _ in range(n)]
        for a, b in edges:
            neighbours[a].add(b)
            neighbours[b].add(a)
        floor = [None] * n
        for vertex in sorted(range(n), key=lambda v: -len(neighbours[v])):
            used = {floor[u] for u in neighbours[vertex]}
            floor[vertex] = next(c for c in range(n) if c not in used)
        model = lp.AssignmentModel(n, n, open_costs=[1] * n, conflicts=edges)
        result = lp.solve_assignment(model, start=floor, mode="colouring",
                                     limits=lp.AssignmentLimits(time_limit_seconds=0.5))
        self.assertIsNotNone(result.assignment)
        labels = {}
        colours = {names[v]: labels.setdefault(c, len(labels)) for v, c in enumerate(result.assignment)}
        self.assertTrue(all(colours[a] != colours[b] for a, b in raw))
        self.assertEqual(len(labels), result.objective)
        self.assertLessEqual(result.objective, len(set(floor)))
        self.assertLessEqual(result.diagnostics["lower_bound"], result.objective)
        if result.stop_reason == "proved":
            self.assertEqual(result.diagnostics["lower_bound"], result.objective)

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


    def assert_schedule(self, problem, expected):
        result = sc.solve(problem, limits=sc.Limits(seconds=0.2, seed=41))
        self.assertIsNotNone(result.solution, result)
        audit = sc.check(problem, result.solution)
        self.assertTrue(audit.feasible, audit)
        self.assertAlmostEqual(audit.objective, expected)
        self.assertAlmostEqual(result.objective, expected)

    def test_transit_and_crew_scheduling(self):
        # BusTimetable: one required departure per line; simultaneous trips require two buses.
        trips = [
            dict(line=k, origin=k, destination=1-k, depart=0, arrive=9, stop=4,
                 initial=True, terminal=True, ideal=10, min_gap=8, max_gap=15,
                 min_dwell=2, max_dwell=4, depot_dwell=1, pull_in=4, pull_out=4)
            for k in range(2)
        ]
        self.assert_schedule(sc.transit.BusTimetable(trips=trips, lines=2, vehicle_cost=150, weight=1), 316)
        # RailTimetable: one clearing with nonbinding capacity at the midpoint gives two area-four triangles.
        self.assert_schedule(sc.transit.RailTimetable(
            rates=[2], period=4, capacity=15, services=1, min_gap=1, max_gap=6,
        ), 8)
        # VehicleCrew: one block and one two-piece duty cover all three trips.
        self.assert_schedule(sc.transit.VehicleCrew(
            trips=[dict(start=60, end=75, origin=1, destination=2),
                   dict(start=78, end=90, origin=2, destination=1),
                   dict(start=130, end=148, origin=1, destination=1)],
            depots=[0], travel_times=[[0, 6, 8], [6, 0, 4], [8, 4, 0]],
            duty_types=[dict(piece_count=1, piece_min=15, piece_max=55),
                        dict(piece_count=2, piece_min=15, piece_max=55, break_min=20, duty_max=120)],
            sign_on=5, sign_off=4, changeovers=True,
        ), 2)
        # CrewRecovery: change one duty and add two tasks and one transfer.
        self.assert_schedule(sc.roster.CrewRecovery(
            stations=2,
            tasks=[dict(departure_station=0, arrival_station=1, departure=420, arrival=445,
                        required_license=0, cancellation_cost=300),
                   dict(departure_station=1, arrival_station=0, departure=455, arrival=480,
                        required_license=0, cancellation_cost=220)],
            duties=[dict(base=0, current_station=0, ready=410, latest_end=495,
                         known_stations=[0, 1], licenses=[0], original_tasks=[])],
            taxis=[{"from": 1, "to": 0, "minutes": 33}],
            minimum_connection=5, duty_change_cost=25, reassignment_cost=10,
            new_transfer_cost=3, taxi_cost=50,
        ), 25 + 10 * 2 + 3)

    def test_terminal_scheduling(self):
        self.assert_schedule(sc.terminal.Baggage(
            periods=6, carousels=[dict(stations=2, parking=4, belt=8)],
            flights=[dict(earliest=0, latest=1, end=4, containers=1,
                          arrivals=[3, 3, 0, 0], station_bounds=[[1, 1]]),
                     dict(earliest=1, latest=2, end=6, containers=2,
                          arrivals=[1, 3, 4, 0, 0], station_bounds=[[1, 2]])],
            storage_capacity=[10] * 6, depletion_rate=2, depletion_offset=1,
            working_rate=3, peaks=[[1, 4]], target=0.5, thresholds=[0.1, 0.25], penalties=[1, 4],
        ), 0)
        # LockQuay: the two lock-only ships fit side by side, completing at time seven.
        self.assert_schedule(sc.terminal.LockQuay(
            chamber_width=10.0, chamber_length=13.0, lock_open=0.0, lock_duration=6.0,
            lock_spacing=6.0, horizon=35.0, berth_objective="flow_time",
            ships=[dict(width=5.0, length=9.0, arrival=0.0, penalty=4.0, lock_allowed=True,
                        moor_to=[], berth_times=[None]),
                   dict(width=5.0, length=11.0, arrival=1.0, penalty=3.0, lock_allowed=True,
                        moor_to=[], berth_times=[None]),
                   dict(width=7.0, length=9.0, arrival=2.0, penalty=1.0, lock_allowed=False,
                        moor_to=[], berth_times=[2.0])],
            berths=[dict(open=0.0, close=35.0)],
        ), 7 + 6 + 2 + 1)
        # Gantry: one lift, three movement ticks and one drop.
        self.assert_schedule(sc.terminal.Gantry(
            end_slot=8, service=2, initial=[0, 4], targets=[3], landside=[],
        ), 2 + 3 + 2)
        self.assert_schedule(sc.terminal.CraneProfile(
            horizon=12, steps_per_shift=3, crane_capacity=3, berth_windows=[[0, 12], [0, 12]],
            vessels=[dict(start_window=[1, 5], preferred_berth=0, preferred_start=2, profiles=[[2, 1], [3]]),
                     dict(start_window=[2, 8], preferred_berth=1, preferred_start=4, profiles=[[2], [1, 1]])],
            berth_weight=3, time_weight=1,
        ), 0)

    def test_production_and_appointments(self):
        # LotSizing: finish item one's minimum run before changing over once to item zero.
        self.assert_schedule(sc.project.LotSizing(
            demands=[[0.25, 0.5], [0.5, 0.25]], holding_costs=[2.0, 3.0],
            minimum_lots=[0.25, 0.75], production_limits=[[1.0, 1.0], [1.0, 1.0]],
            machines=[dict(periods=[dict(capacity=2.0, processing_times=[1.0, 1.0], setup_limits=[2, 2])] * 2,
                           setup_times=[[0.0, 0.5], [0.5, 0.0]], setup_costs=[[0.0, 2.0], [2.0, 0.0]])],
        ), 2 + 0.25 * 3)
        from scheduling_craft.robust_appointments_opt import solve

        problem = sc.scenario.RobustAppointments(
            horizon=12, assignment_columns=[[0, 1], [2, 3]], time_columns=[4, 5], initial_order=[0, 1],
            variable_lower=[0] * 8, variable_upper=[1, 1, 1, 1, 12, 12, None, None],
            integer_columns=[0, 1, 2, 3], objective=[0, 0, 0, 0, 0, 0, 0.75, 0.25], objective_offset=0,
            row_offsets=[0, 2, 4, 6, 8], columns=[5, 6, 5, 6, 5, 7, 5, 7],
            coefficients=[-1, 1, 1, 1, -1, 1, 1, 1], row_lower=[-4, 7, -3, 9], row_upper=[None] * 4,
        )
        result = solve(problem, seconds=1)
        self.assertIsNotNone(result)
        solution, objective = result
        audit = sc.check(problem, solution)
        self.assertTrue(audit.feasible, audit)
        # The heavier regime's V-shaped cost is minimized at time 5.5.
        expected = 0.75 * 1.5 + 0.25 * 3.5
        self.assertAlmostEqual(audit.objective, expected)
        self.assertAlmostEqual(objective, expected)

    def test_grid_and_cluster_investments(self):
        from scheduling_craft import grid_opt as grid

        cases = [
            (grid.GridInvestment, grid.Resource(0, grid.Capacity(10, 0, 2, 12, 2), [1, 1], 6),
             2 * 8 + 6 * (4 + 8) / 2),
            (grid.ClusterInvestment, grid.Resource(
                0, grid.Capacity(8, 0, 4, 25, 6, can_retire=False), [1, 1], 2,
                commitment=grid.Commitment(4, 2, 2, 0.5),
            ), 6 * 8 + 2 * (4 + 8) / 2),
        ]
        for model, resource, expected in cases:
            with self.subTest(model=model.__name__):
                problem = model(demand=[[4, 8]], period_hours=2, period_weights=[1], resources=[resource])
                result = grid.solve(problem, seconds=1)
                self.assertIsNotNone(result)
                self.assertAlmostEqual(grid.check(problem, result["solution"]), expected)
                self.assertAlmostEqual(result["objective"], expected)

    def test_expansion_tree(self):
        generator = dict(bus=0, minimum=0, ramp=20, min_on=1, min_off=1, marginal_cost=4,
                         fixed_cost=0, start_cost=0, derating=1, profile=None)
        problem = sc.energy.ExpansionTree(
            buses=[0], generators=[dict(generator, id="thermal", existing=True, maximum=10, capital_cost=0),
                                   dict(generator, id="additional", existing=False, maximum=10, capital_cost=150)],
            peak_demand={0: 8}, lines=[], storage=[],
            nodes=[dict(id="initial", parent=None, probability=1, demand_factor=1, capital_factor=1),
                   dict(id="high", parent="initial", probability=0.4, demand_factor=1.5, capital_factor=0.9),
                   dict(id="low", parent="initial", probability=0.6, demand_factor=0.9, capital_factor=1.1)],
            days=[dict(id="weekday", scenarios=[dict(demand_profile=[0.8, 1], availability={})])],
            reserve_fraction=0, adequacy_margin=0.1,
        )
        result = problem.solve(1)
        self.assertIsNotNone(result)
        expected = 150 * 0.9 * 0.4 + 4 * 8 * (0.8 + 1) * (1 + 0.4 * 1.5 + 0.6 * 0.9)
        self.assertAlmostEqual(problem.check(result), expected)
        self.assertAlmostEqual(result["objective"], expected)

    def test_gas_power(self):
        demand = [10.0, 12.0, 9.0]
        gas_demand = [1.0, 1.5, 1.0]
        problem = sc.energy.GasPower(
            periods=3, power_weight=0.65,
            buses=[dict(id=0, voltage_angle_lb=-2, voltage_angle_ub=2, demand_profile=[0.0] * 3),
                   dict(id=1, voltage_angle_lb=-2, voltage_angle_ub=2, demand_profile=demand)],
            lines=[dict(id=0, from_bus=0, to_bus=1, thermal_limit=20, angle_diff_limit=2, susceptance=10)],
            generators=[dict(id=0, bus=0, initial_status=1, initial_gen=10, min_power=3, max_power=18,
                             no_load_cost=2, min_down_time=1, min_up_time=1, ramp_up=6, ramp_down=6,
                             gas_junction=1, heat_rate_coefficients={"H_u2": 0, "H_u1": 0.3, "H_u0": 0.1},
                             startup_cost_params=[(1, 10)],
                             bids=[dict(id=0, max_amount=18, price=6, gas_price_limit=10)])],
            junctions=[dict(id=0, pressure_lb_squared=20, pressure_ub_squared=80, is_source=True,
                            gas_demand_profile=[0.0] * 3, demand_shedding_cost=20,
                            supply_intervals=[dict(id=0, interval_lb=0, interval_ub=30, slope=1)]),
                       dict(id=1, pressure_lb_squared=15, pressure_ub_squared=80, is_source=False,
                            gas_demand_profile=gas_demand, demand_shedding_cost=20, supply_intervals=[])],
            connections=[dict(id=0, from_junction=0, to_junction=1, type="pipeline", weymouth_factor=0.2)],
            zones=[dict(id=0, junctions=[0, 1])], price_bounds=(1, 25),
        )
        result = problem.solve(1)
        self.assertIsNotNone(result)
        power = 6 * sum(demand) + 2 * len(demand)
        gas = 0.3 * sum(demand) + 0.1 * len(demand) + sum(gas_demand)
        expected = 0.65 * power + 0.35 * gas
        self.assertAlmostEqual(problem.check(result["decisions"]), expected)
        self.assertAlmostEqual(result["objective"], expected)


    def test_flexible_job_shop(self):
        jobs = [
            [{"alternatives": [{"machine": 0, "duration": 4}]}],
            [{"alternatives": [{"machine": 1, "duration": 1}]},
             {"alternatives": [{"machine": 0, "duration": 1}, {"machine": 1, "duration": 3}]},
             {"alternatives": [{"machine": 1, "duration": 3}]}],
        ]
        # Splitting the first job fills the gap around the second job's short middle operation.
        self.assert_schedule(sc.shop.Flexible(machine_count=2, preemption_allowed=True, jobs=jobs), 5)
        problem = sc.shop.Flexible(machine_count=2, preemption_allowed=False, jobs=jobs)
        self.assert_schedule(problem, 6)
        from scheduling_craft import flexible_cp

        control = flexible_cp.solve(problem, seconds=10, seed=41)
        self.assertIsNotNone(control)
        audit = sc.check(problem, control)
        self.assertTrue(audit.feasible, audit)
        self.assertAlmostEqual(audit.objective, 6)

    def test_tardiness_and_late_jobs(self):
        from scheduling_craft import tardiness_beam

        compact_jobs = [dict(processing_time=p, weight=w, due_date=d)
                        for p, w, d in [(4, 3, 5), (2, 4, 2), (3, 1, 6), (2, 5, 3), (2, 6, 4)]]
        self.assert_schedule(sc.parallel.CompactTardiness(jobs=compact_jobs, machines=2, horizon=8), 4)
        one_machine = sc.parallel.CompactTardiness(jobs=compact_jobs[:2], machines=1, horizon=6)
        result = tardiness_beam.solve(one_machine, limits=sc.Limits(seconds=0.2, seed=41))
        self.assertIsNotNone(result.solution)
        audit = sc.check(one_machine, result.solution)
        self.assertTrue(audit.feasible, audit)
        self.assertTrue(result.beam.optimal)
        self.assertAlmostEqual(audit.objective, 3)
        self.assertAlmostEqual(result.objective, 3)

        weighted_jobs = [dict(processing_time=p, weight=w, due_date=d)
                         for p, w, d in [(4, 3, 4), (2, 2, 3), (3, 1, 5), (5, 4, 7)]]
        self.assert_schedule(sc.parallel.WeightedTardiness(jobs=weighted_jobs, machines=2, horizon=8), 2)
        self.assert_schedule(sc.parallel.LateJobs(
            machines=2, processing_times=[[work, work / 2] for work in [3, 5, 3, 2]],
            weights=[5, 8, 2, 4], due_dates=[2, 3, 3, 2],
        ), 5 + 2)

    def test_batch_flow_shop_and_no_wait(self):
        jobs = [dict(release=r, duration=d, size=s)
                for r, d, s in [(0, 2, 2), (0, 3, 3), (2, 3, 2), (3, 2, 2), (1, 4, 4)]]
        self.assert_schedule(sc.parallel.Batch(jobs=jobs, machines=2, capacity=5), 2 * 3 + 2 * 6 + 5)
        self.assert_schedule(sc.shop.FlowShop(
            processing_times=[[4, 3, 1], [2, 2, 5], [1, 6, 1], [2, 1, 3]],
            no_idle=[False, True, False],
        ), 15)
        self.assert_schedule(sc.shop.NoWait(
            processing_times=[[3, 6, 5], [4, 5, 2], [1, 4, 5], [3, 2, 5], [7, 5, 1]],
            due_dates=[30, 28, 22, 26, 20],
        ), 28)

    def test_project_provision_and_packing(self):
        self.assert_schedule(sc.project.PeakCost(
            durations=[0, 2, 2, 0], demands=[[0, 0], [3, 2], [2, 1], [0, 0]],
            lags=[(0, 1, 0), (0, 2, 0), (1, 3, 2), (2, 3, 2)], deadline=4, costs=[7, 3],
        ), 3 * 7 + 2 * 3)
        self.assert_schedule(sc.project.LagPacking(
            weights=[4, 3, 2], capacity=6, horizon=6, bins_per_period=1,
            arcs=[{"from": source, "to": destination, "lag": lag}
                  for source, destination, lag in [(3, 0, 3), (0, 1, 2), (1, 0, -2), (1, 4, 1)]],
        ), 2)

    def test_assembly_lines_and_order_windows(self):
        self.assert_schedule(sc.project.LineBalance(
            processing_times=[4, 3, 4, 2], stations=2, cycle_time=10, precedence=[[0, 1], [1, 2]],
            station_windows=[[0, 0], [0, 1], [1, 1], [0, 1]],
        ), 10 - 6)
        self.assert_schedule(sc.project.ULine(
            processing_times=[3, 4, 5, 4], stations=2, precedence=[[0, 1], [1, 2]],
            forward_setup_times=[[0, 0, 2, 3], [1, 0, 1, 3], [1, 4, 0, 0], [2, 4, 1, 0]],
            backward_setup_times=[[0, 2, 9, 9], [3, 0, 9, 9], [9, 9, 0, 1], [9, 9, 1, 0]],
        ), 5 + 4 + 1)
        self.assert_schedule(sc.project.OrderWindows(
            capacities=[3.0, 6.0, 4.0], overtime_cost=2.0,
            orders=[dict(work=w, release=r, due=d, tardiness_cost=c, min_intensity=0.25, max_intensity=0.75)
                    for w, r, d, c in [(8.0, 0, 1, 5.0), (4.0, 1, 2, 3.0)]],
        ), 0)


    def test_crew_and_personal_rosters(self):
        self.assert_schedule(sc.roster.CrewRoster(
            horizon_days=7, rules={"monthly_extra_rest_minutes": 0},
            pairings=[
                dict(departure=540, arrival=780, flight_minutes=150, uncovered_minutes=240, aircraft=0, demand=1),
                dict(departure=3420, arrival=3600, flight_minutes=105, uncovered_minutes=180, aircraft=1, demand=1),
            ],
            crew=[dict(qualifications=[0, 1], prior_flight_minutes=600,
                       fixed_activities=[dict(start=0, end=1440, kind="leave")]),
                  dict(qualifications=[0], prior_flight_minutes=510)],
        ), 0)
        self.assert_schedule(sc.roster.PersonalRoster(
            shift_count=2, skill_count=2,
            nurses=[dict(skills=[0], preferences=[dict(day=0, shifts=[None], want=True, penalty=4)]),
                    dict(skills=[1])],
            demand=[[[1, 0], [0, 1]]], weekends=[],
            rules=[dict(kind="forbidden_pattern", shifts=[1, 0], penalty=None)],
            skill_mismatch_penalty=None, demand_penalty=20, coverage="penalized",
        ), 4)

    def test_commitment_and_price_tree(self):
        self.assert_schedule(sc.energy.UnitCommitment(
            generators=[dict(minimum_output=20, maximum_output=65, ramp_up=15, ramp_down=16,
                             startup_limit=35, shutdown_limit=37, minimum_up=2, minimum_down=2,
                             initial_duration=2, initial_output=32, no_load_cost=120,
                             production_cost=[dict(width=30, marginal_cost=15), dict(width=15, marginal_cost=21)],
                             startup_cost=[dict(maximum_downtime=3, cost=250),
                                           dict(maximum_downtime=None, cost=450)])],
            demand=[38, 46], reserve=[6, 8],
        ), 2 * 120 + (18 + 26) * 15)
        self.assert_schedule(sc.energy.CommonCommitment(
            units=[dict(min_power=10, max_power=60, min_up=2, min_down=2,
                        ramp_up=15, ramp_down=18, startup_ramp=35, shutdown_ramp=24,
                        operating_cost=70, variable_cost=12, startup_costs=[40, 55, 70])],
            scenarios=[dict(probability=0.7, demand=[24, 36, 27], reserve=[6, 10, 9]),
                       dict(probability=0.3, demand=[35, 50, 33], reserve=[7, 7, 8])],
        ), 3 * 70 + 12 * (0.7 * (24 + 36 + 27) + 0.3 * (35 + 50 + 33)))
        self.assert_schedule(sc.energy.TreeProfit(
            nodes=[dict(parent=parent, probability=probability, price=price)
                   for parent, probability, price in [(None, 1.0, 18), (0, 0.6, 32), (0, 0.4, 4),
                                                      (1, 0.6, 37), (2, 0.4, 12)]],
            min_power=12, max_power=45, ramp_up=12, ramp_down=9, min_up=2, min_down=2,
            startup_cost=35, shutdown_cost=15, operating_cost=40, variable_cost=11,
            fuel_segments=[dict(slope=14, intercept=-90)],
        ), 230 + 0.6 * (860 + 1085) - 0.4 * 15)

    def test_scenario_assignment_and_surgery(self):
        self.assert_schedule(sc.scenario.ScenarioAssignment(
            capacities=[3, 4], demands=[[3, 2, 1], [2, 2, 3]], release_times=[0, 1, 2],
            scenarios=[dict(probability=0.4, durations=[[2, 5, 3], [7, 2, 4]]),
                       dict(probability=0.6, durations=[[8, 2, 5], [3, 5, 2]])],
        ), 0.4 * 7 + 0.6 * 7)
        self.assert_schedule(sc.scenario.Surgery(
            days=1,
            rooms=[dict(hospital=0, day=0, regular_time=120, max_overtime=30, opening_cost=100, overtime_cost=2),
                   dict(hospital=0, day=0, regular_time=90, max_overtime=20, opening_cost=80, overtime_cost=2)],
            availability=[[105], [80]], deployment_costs=[[35, 30]],
            patients=[dict(mandatory=True, due_day=0, preparation=10, cleaning=10, reward=0,
                           durations=[55, None], eligible_rooms=[0, 1]),
                      dict(mandatory=False, due_day=0, preparation=5, cleaning=10, reward=110,
                           durations=[35, 45], eligible_rooms=[0])],
            alpha=0.7,
        ), 100 + 35 + 2 * 5 - 110)
        self.assert_schedule(sc.scenario.SurgeryRecourse(
            days=2,
            suites=[dict(day=0, rooms=1, capacity=125, opening_cost=25, room_cost=40),
                    dict(day=1, rooms=1, capacity=150, opening_cost=30, room_cost=45)],
            patients=[dict(mandatory=True, scheduling_costs=[-100, -95], postponement_cost=0, cancellation_cost=65),
                      dict(mandatory=False, scheduling_costs=[-90, -80], postponement_cost=10, cancellation_cost=40)],
            scenarios=[[80, 40], [100, 65], [75, 55]],
        ), 25 + 40 - 100 - 90 + (2 / 3) * 40)

    def test_berth_and_quay_calls(self):
        self.assert_schedule(sc.terminal.CyclicBerth(
            crane_capacity=[4] * 8, loading_distances=[[2., 9.], [7., 3.], [4., 5.], [6., 4.]],
            unloading_distances=[5., 6.], transport_weight=0.02,
            vessels=[dict(feasible_window=[5, 10], expected_window=[6, 9], time_weight=12,
                          loading=9, unloading=3, yard_blocks=2, profiles=[[1, 2, 2], [3, 2]]),
                     dict(feasible_window=[0, 5], expected_window=[0, 3], time_weight=10,
                          loading=8, unloading=4, yard_blocks=1, profiles=[[2, 1]])],
        ), 0.02 * (9 * (3 + 4) / 2 + 3 * 6 + 8 * 2 + 4 * 5))
        self.assert_schedule(sc.terminal.QuayCalls(
            ports=[dict(length=850, fixed=[dict(position=100, length=200, start=6, duration=8)]),
                   dict(length=700, fixed=[])],
            ships=[dict(length=180,
                        calls=[dict(port=0, ideal_position=190, minimum_handling=9, earliest=7,
                                    expected_finish=16, latest_finish=20),
                               dict(port=1, ideal_position=300, minimum_handling=8, earliest=25,
                                    expected_finish=33, latest_finish=39)],
                        sailing=[[dict(duration=8, cost=270), dict(duration=10, cost=160)]])],
            position_factor=0.002, waiting_weight=8, handling_weight=20, delay_weight=45, late_weight=120,
        ), 20 * (10.98 + 8) + 45 * (1.98 + 2.98) + 160)

    def test_air_traffic_and_depot_routes(self):
        flight = dict(origin=0, destination=1, requested=0, duration=1, shortest=1,
                      longest=2, delays=[1, 1], costs=[1., 1.2])
        self.assert_schedule(sc.terminal.AirTraffic(
            flights=[flight, flight.copy()], displacement=0, aircraft=[], passengers=[], rho=0.67,
            envelopes=[[[[1, 0, 2]], [[1, 0, 1]]], [[[0, 1, 2]]]],
            scenarios=[dict(probability=0.5, condition=[[c] * 4, [0] * 4]) for c in (0, 1)],
        ), 0.5 * (1 - 0.67) * (1 + 1.2))
        self.assert_schedule(sc.transit.DepotRoutes(
            trips=[dict(start=10, end=20), dict(start=20, end=30), dict(start=22, end=29)],
            depots=[dict(capacity=1, pull_out=[2, 4, 6], pull_in=[3, 4, None]),
                    dict(capacity=1, pull_out=[5, 3, 2], pull_in=[2, 4, 2])],
            connections=[{"from": 0, "to": 1, "cost": 1}, {"from": 0, "to": 2, "cost": 2}],
        ), 2 + 1 + 4 + 2 + 2)


# Tiny instances made up for these checks, in the field names of the library docs.
PERISHABLE = {
    "days": 2, "cold_capacity": 6, "regular_capacity": [4, 4], "express_capacity": [2, 2],
    "express_days": 1, "express_fee": 3, "suppliers": [{"fee": 2, "threshold": 3, "rebate": 1}],
    "items": [{"initial": [1, 0], "pack": 1, "volume": 1, "supplier": 0, "lead": 0, "minimum": 1,
               "regular": 2, "express": 4, "hold": 1, "expire": 3, "lost": 9}],
    "demand": [[2], [1], [3], [0], [2], [1]],
}
SHUTTLE = {
    "fleet_size": 2, "capacity": 4, "last_departure": 10, "wait_weight": 2, "ride_weight": 1,
    "arrivals": [{"time": 0, "counts": [2, 1]}, {"time": 2, "counts": [1, 2]}, {"time": 5, "counts": [2, 0]}],
    "routes": [{"stops": [0], "ride_times": [2], "duration": 4},
               {"stops": [0, 1], "ride_times": [2, 3], "duration": 6}],
}
# A valid but weak timetable: the first trip leaves waiting passengers behind.
WEAK_TRIPS = [{"vehicle": 0, "departure": 0, "route": 1, "board": [1, 0]},
              {"vehicle": 1, "departure": 2, "route": 1, "board": [1, 3]},
              {"vehicle": 0, "departure": 6, "route": 0, "board": [3]}]
INSTALLED = (version("lp-ip-craft"), version("scheduling-craft"), version("vrp-craft"))
STARTS = INSTALLED in (("0.42.0", "0.5.0", "0.7.0"), ("0.44.0", "0.5.0", "0.7.0"))
HELPERS = STARTS or INSTALLED == ("0.41.0", "0.4.0", "0.7.0")
CURRENT = dict(line.split("==") for line in
               (Path(__file__).parent / "requirements-craft-current.txt").read_text().split())


class CurrentPins(unittest.TestCase):
    @unittest.skipUnless(INSTALLED == tuple(CURRENT[name] for name in ("lp-ip-craft", "scheduling-craft", "vrp-craft")),
                         "another row of the matrix")
    def test_current_pins_skip_nothing(self):
        # A new pin that is missing in one of these gates would skip its tests silently.
        self.assertTrue(STARTS and HELPERS and COLOURING)


def perishable_check(instance, answer):
    from lp_ip_craft import perishable
    try:
        return dict(feasible=True, computed_objective_value=perishable.evaluate(instance, answer))
    except ValueError:
        return dict(feasible=False, computed_objective_value=None)


def shuttle_check(instance, answer):
    """Independent check: fleet intervals, horizon, capacity, release queues and cost."""
    routes, arrivals = instance["routes"], instance["arrivals"]
    width = len(arrivals[0]["counts"])
    boarded, busy, cost = [], {}, 0
    try:
        for trip in answer["trips"]:
            route, vehicle, start = routes[trip["route"]], trip["vehicle"], trip["departure"]
            board = trip["board"]
            if not (0 <= vehicle < instance["fleet_size"] and 0 <= start <= instance["last_departure"]
                    and len(board) == len(route["stops"]) and min(board) >= 0
                    and 0 < sum(board) <= instance["capacity"]):
                return dict(feasible=False, computed_objective_value=None)
            busy.setdefault(vehicle, []).append((start, start + route["duration"]))
            for stop, ride, count in zip(route["stops"], route["ride_times"], board):
                boarded.append((start, stop, count))
                cost += count * (instance["wait_weight"] * start + instance["ride_weight"] * ride)
    except (KeyError, IndexError, TypeError):
        return dict(feasible=False, computed_objective_value=None)
    for intervals in busy.values():
        intervals.sort()
        if any(end > nxt for (_, end), (nxt, _) in zip(intervals, intervals[1:])):
            return dict(feasible=False, computed_objective_value=None)
    for stop in range(width):
        events = sorted([(a["time"], 0, a["counts"][stop]) for a in arrivals]
                        + [(time, 1, -count) for time, s, count in boarded if s == stop])
        queue = 0
        for _, _, change in events:
            queue += change
            if queue < 0:
                return dict(feasible=False, computed_objective_value=None)
        if queue:
            return dict(feasible=False, computed_objective_value=None)
    cost -= instance["wait_weight"] * sum(a["time"] * sum(a["counts"]) for a in arrivals)
    return dict(feasible=True, computed_objective_value=cost)


def checked_answer(check, instance, answer):
    report = check(instance, answer)
    assert report["feasible"], answer
    return dict(answer, objective_value=report["computed_objective_value"])


@unittest.skipUnless(HELPERS, "the structured helpers ship with lp-ip-craft 0.41.0, scheduling-craft 0.4.0 "
                              "and vrp-craft 0.7.0, and with lp-ip-craft 0.42.0 or 0.44.0 and "
                              "scheduling-craft 0.5.0")
class StructuredHelpers(unittest.TestCase):
    """The helper calls that a request describes, directly and through structured_candidate."""

    def test_described_fields(self):
        from portfolio import HELPER_NOTES
        for name, instance in (("lp_ip_craft.perishable.solve", PERISHABLE),
                               ("scheduling_craft.shuttle.solve", SHUTTLE),
                               ("vrp_craft.fixed_route.assign", SHUTTLE)):
            for field in [*instance, *instance[next(k for k in ("items", "routes") if k in instance)][0]]:
                self.assertIn(field, HELPER_NOTES[name], (name, field))

    def test_perishable(self):
        from copy import deepcopy
        from lp_ip_craft import perishable
        from structured_candidate import structured_candidate

        original = deepcopy(PERISHABLE)
        plan = perishable.solve(PERISHABLE, time_limit=0.5, seed=0)
        self.assertEqual(set(plan), {"regular", "express", "objective_value"})
        self.assertEqual(perishable.evaluate(PERISHABLE, plan), plan["objective_value"])
        self.assertEqual(PERISHABLE, original)
        nodes = (1 << PERISHABLE["days"]) - 1
        weak = checked_answer(perishable_check, PERISHABLE, {"regular": [[0]] * nodes, "express": [[0]] * nodes})
        self.assertLessEqual(plan["objective_value"], weak["objective_value"])
        events = []
        best = structured_candidate("perishable_scenario_tree", PERISHABLE, weak, perishable_check,
                                    ["lp-ip-craft==0.41.0"], monotonic() + 1.0, events=events)
        self.assertEqual(perishable_check(PERISHABLE, best)["computed_objective_value"], best["objective_value"])
        self.assertLessEqual(best["objective_value"], weak["objective_value"])
        self.assertIn(events, ([("inventory", "improved")], [("inventory", "retained")]))
        with mock.patch.dict(sys.modules, {"lp_ip_craft.perishable": None}):
            self.assertIs(structured_candidate("perishable_scenario_tree", PERISHABLE, weak, perishable_check,
                                               ["lp-ip-craft"], monotonic() + 1.0), weak)

    def test_shuttle_and_boarding_post_pass(self):
        from copy import deepcopy
        from scheduling_craft import shuttle
        from vrp_craft.fixed_route import assign
        from structured_candidate import structured_candidate

        original = deepcopy(SHUTTLE)
        weak = checked_answer(shuttle_check, SHUTTLE, {"trips": deepcopy(WEAK_TRIPS)})
        solved = shuttle.solve(SHUTTLE, time_limit=0.5, seed=0)
        self.assertIsNotNone(solved)
        self.assertEqual(shuttle.evaluate(SHUTTLE, solved), solved["objective_value"])
        self.assertEqual(shuttle_check(SHUTTLE, solved)["computed_objective_value"], solved["objective_value"])
        self.assertEqual(shuttle.evaluate(SHUTTLE, weak), weak["objective_value"])
        # The post-pass keeps every slot and changes boarding only.
        slots = [{key: trip[key] for key in ("vehicle", "departure", "route")} for trip in WEAK_TRIPS]
        boarding = assign(SHUTTLE, slots, time_limit=0.5)
        self.assertEqual([{key: trip[key] for key in ("vehicle", "departure", "route")}
                          for trip in boarding["trips"]], slots)
        self.assertEqual(shuttle_check(SHUTTLE, boarding)["computed_objective_value"], boarding["objective_value"])
        self.assertLess(boarding["objective_value"], weak["objective_value"])
        self.assertIsNone(assign(SHUTTLE, slots[:1], time_limit=0.5))
        self.assertEqual(SHUTTLE, original)
        for names, stages in ((["vrp-craft==0.7.0"], ["assignment"]),
                              (["ortools==9.15.6755", "scheduling-craft==0.4.0", "vrp-craft==0.7.0"],
                               ["dispatch", "assignment"])):
            with self.subTest(names=names):
                events = []
                best = structured_candidate("fixed_route_shuttle", SHUTTLE, weak, shuttle_check, names,
                                            monotonic() + 1.5, events=events)
                self.assertEqual([stage for stage, _ in events], stages)
                self.assertEqual(shuttle_check(SHUTTLE, best)["computed_objective_value"], best["objective_value"])
                self.assertLessEqual(best["objective_value"], boarding["objective_value"])
                self.assertEqual(weak["trips"], WEAK_TRIPS)
        with mock.patch.dict(sys.modules, {"vrp_craft.fixed_route": None, "scheduling_craft.shuttle": None}):
            events = []
            self.assertIs(structured_candidate("fixed_route_shuttle", SHUTTLE, weak, shuttle_check,
                                               ["ortools", "scheduling-craft", "vrp-craft"], monotonic() + 1.0,
                                               events=events), weak)
            self.assertEqual([status for _, status in events], ["ModuleNotFoundError"] * 2)


def installed(name):
    try:
        version(name)
    except PackageNotFoundError:
        return False
    return True


# Run in a fresh interpreter that never loads OR-Tools: HiGHS 1.15.1 and OR-Tools 9.15.6755 cannot
# share a process. The script prints one JSON line.
LP_START_SCRIPT = r"""
import json, sys
from time import monotonic
sys.path.insert(0, sys.argv[1])
from lp_ip_craft import perishable, perishable_lp
from structured_candidate import structured_candidate

instance, weak = json.loads(sys.argv[2]), json.loads(sys.argv[3])

def check(instance, answer):
    try:
        return dict(feasible=True, computed_objective_value=perishable.evaluate(instance, answer))
    except ValueError:
        return dict(feasible=False, computed_objective_value=None)

model = perishable_lp.build_stages(instance)
bound = model.solve(2.0, method="dual")
start = perishable.lp_start(instance, time_limit=2.0, model=model,
                            starting_plan={"regular": weak["regular"], "express": weak["express"]})
searched = perishable.solve(instance, time_limit=0.5, seed=0, starting_plan=start.plan)
original = perishable.solve

def capped(instance, time_limit=1.0, seed=0, *, starting_plan=None, on_incumbent=None):
    # Keep the test short: the adapter gives the library search the rest of its 31 s.
    return original(instance, min(time_limit, 0.5), seed, starting_plan=starting_plan, on_incumbent=on_incumbent)

perishable.solve = capped
runs = {}
for names in (["lp-ip-craft", "highspy"], ["lp-ip-craft", "highspy", "ortools"]):
    events = []
    before = monotonic()
    best = structured_candidate("perishable_scenario_tree", instance, weak, check, names, monotonic() + 31,
                                events=events)
    runs[",".join(names)] = dict(events=events, best=best, check=check(instance, best),
                                 seconds=monotonic() - before)
print(json.dumps(dict(
    bound=bound.bound, start=start.plan, start_cost=perishable.evaluate(instance, start.plan),
    build_error=start.build_error, solves=[entry.status for entry in start.solves],
    searched=searched["objective_value"], runs=runs,
    loaded=sorted(name for name in ("ortools", "pyjobshop", "highspy") if name in sys.modules))))
"""


@unittest.skipUnless(STARTS, "starting_plan, lp_start and initial ship with lp-ip-craft 0.42.0 or 0.44.0 and "
                             "scheduling-craft 0.5.0")
class StartedHelpers(unittest.TestCase):
    """The start arguments and the LP-guided start that the 0.42.0 and 0.5.0 notes describe."""

    def setUp(self):
        nodes = (1 << PERISHABLE["days"]) - 1
        self.weak = checked_answer(perishable_check, PERISHABLE,
                                   {"regular": [[0]] * nodes, "express": [[0]] * nodes})

    def test_described_fields(self):
        from portfolio import helper_note
        declared = {"lp-ip-craft": INSTALLED[0], "scheduling-craft": "0.5.0", "highspy": "1.15.1", "ortools": None}
        for name, instance in (("lp_ip_craft.perishable.solve", PERISHABLE),
                               ("scheduling_craft.shuttle.solve", SHUTTLE)):
            for field in [*instance, *instance[next(k for k in ("items", "routes") if k in instance)][0]]:
                self.assertIn(field, helper_note(name, declared), (name, field))

    def test_perishable_starting_plan(self):
        from lp_ip_craft import perishable
        from structured_candidate import structured_candidate

        start = {"regular": self.weak["regular"], "express": self.weak["express"]}
        self.assertEqual(perishable.solve(PERISHABLE, time_limit=0, starting_plan=start)["objective_value"],
                         self.weak["objective_value"])
        improved = perishable.solve(PERISHABLE, time_limit=0.5, seed=0, starting_plan=start)
        self.assertLessEqual(improved["objective_value"], self.weak["objective_value"])
        self.assertEqual(perishable.evaluate(PERISHABLE, improved), improved["objective_value"])
        self.assertEqual(start["regular"], self.weak["regular"])
        # An exact int objective_value is accepted; any other value, or an invalid plan, is not.
        perishable.solve(PERISHABLE, time_limit=0, starting_plan=dict(start, objective_value=self.weak["objective_value"]))
        for bad in (dict(start, objective_value=float(self.weak["objective_value"])),
                    dict(start, regular=[[99]] * len(start["regular"]))):
            with self.assertRaises(ValueError):
                perishable.solve(PERISHABLE, time_limit=0, starting_plan=bad)
        # The adapter passes the checked incumbent as starting_plan.
        calls = []
        original = perishable.solve

        def spy(instance, time_limit=1.0, seed=0, *, starting_plan=None, on_incumbent=None):
            calls.append(starting_plan)
            return original(instance, time_limit, seed, starting_plan=starting_plan, on_incumbent=on_incumbent)

        events = []
        with mock.patch.object(perishable, "solve", spy):
            best = structured_candidate("perishable_scenario_tree", PERISHABLE, self.weak, perishable_check,
                                        ["lp-ip-craft==" + INSTALLED[0]], monotonic() + 1.0, events=events)
        self.assertEqual(calls, [start])
        self.assertLessEqual(best["objective_value"], self.weak["objective_value"])
        self.assertEqual(perishable_check(PERISHABLE, best)["computed_objective_value"], best["objective_value"])
        self.assertIn(events, ([("inventory", "improved")], [("inventory", "retained")]))

    def test_shuttle_initial(self):
        from copy import deepcopy
        from scheduling_craft import shuttle
        from structured_candidate import structured_candidate

        weak = checked_answer(shuttle_check, SHUTTLE, {"trips": deepcopy(WEAK_TRIPS)})
        self.assertEqual(shuttle.solve(SHUTTLE, time_limit=0, initial=weak)["objective_value"], weak["objective_value"])
        solved = shuttle.solve(SHUTTLE, time_limit=0.5, seed=0, initial=weak)
        self.assertLessEqual(solved["objective_value"], weak["objective_value"])
        self.assertEqual(shuttle_check(SHUTTLE, solved)["computed_objective_value"], solved["objective_value"])
        self.assertEqual(weak["trips"], WEAK_TRIPS)
        with self.assertRaises(ValueError):
            shuttle.solve(SHUTTLE, time_limit=0, initial=dict(weak, objective_value=weak["objective_value"] + 1))
        calls = []
        original = shuttle.solve

        def spy(instance, time_limit=1.0, seed=0, *, initial=None):
            calls.append(initial)
            return original(instance, time_limit, seed, initial=initial)

        events = []
        with mock.patch.object(shuttle, "solve", spy):
            best = structured_candidate("fixed_route_shuttle", SHUTTLE, dict(weak, objective_value=float(
                weak["objective_value"])), shuttle_check, ["ortools", "scheduling-craft"], monotonic() + 1.0,
                events=events)
        self.assertEqual(calls, [weak])
        self.assertLessEqual(best["objective_value"], weak["objective_value"])
        self.assertEqual(shuttle_check(SHUTTLE, best)["computed_objective_value"], best["objective_value"])
        self.assertEqual([stage for stage, _ in events], ["dispatch"])

    @unittest.skipUnless(installed("highspy") and installed("numpy"), "the LP start needs highspy and NumPy")
    def test_lp_start_without_ortools(self):
        import json
        import subprocess

        framework = str(Path(__file__).resolve().parents[1] / "framework")
        result = subprocess.run([sys.executable, "-c", LP_START_SCRIPT, framework, json.dumps(PERISHABLE),
                                 json.dumps(self.weak)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertIsNone(data["build_error"])
        self.assertTrue(data["solves"], data)
        self.assertLessEqual(data["bound"], data["searched"] + 1e-6)
        self.assertLessEqual(data["start_cost"], self.weak["objective_value"])
        self.assertEqual(data["start"]["objective_value"], data["start_cost"])
        self.assertLessEqual(data["searched"], data["start_cost"])
        self.assertEqual(data["loaded"], ["highspy"])
        lp = data["runs"]["lp-ip-craft,highspy"]
        self.assertEqual([stage for stage, _ in lp["events"]], ["lp_start", "inventory"])
        self.assertIn(lp["events"][0][1], ("improved", "retained"))
        self.assertTrue(lp["check"]["feasible"])
        self.assertEqual(lp["check"]["computed_objective_value"], lp["best"]["objective_value"])
        self.assertLessEqual(lp["best"]["objective_value"], self.weak["objective_value"])
        self.assertLess(lp["seconds"], 31)
        # OR-Tools named: no LP start.
        self.assertEqual([stage for stage, _ in data["runs"]["lp-ip-craft,highspy,ortools"]["events"]], ["inventory"])


if __name__ == "__main__":
    unittest.main()
