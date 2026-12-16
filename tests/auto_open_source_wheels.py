"""Known-answer checks for the declared OR-Tools Routing and PyVRP wheels."""

from importlib.metadata import version
from pathlib import Path
import sys
from time import monotonic
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from ortools.constraint_solver import pywrapcp
from pyvrp import Model, Solution
from pyvrp.stop import MaxRuntime
from routing_dimensions import decode, model, search


def line_cost(coordinates):
    return [[abs(a - b) for b in coordinates] for a in coordinates]


class OpenSourceWheel(unittest.TestCase):
    # Each known answer needs about 3 ms of search. The wide deadline covers a slow first
    # OR-Tools solve in a fresh environment.
    def test_ortools_version(self):
        self.assertEqual(version("ortools"), "9.15.6755")

    def test_two_pairs_with_load_windows_and_ride_time(self):
        costs = line_cost([0, 1, 3, 2, 4])
        transit = [[(1 if i in (1, 2) else 0) + arc for arc in row]
                   for i, row in enumerate(costs)]
        for policy in (pywrapcp.RoutingModel.PICKUP_AND_DELIVERY_LIFO,
                       pywrapcp.RoutingModel.PICKUP_AND_DELIVERY_FIFO):
            with self.subTest(policy=policy):
                manager, routing, clock = model(
                    costs, transit, [(0, 10), (1, 2), (4, 6), (3, 4), (6, 8)],
                    [0, 1, 1, -1, -1], [1], [0], [0], duration=10,
                    pairs=[(1, 3, None, 2), (2, 4, None, 2)], policy=policy,
                )
                answer = search(routing, monotonic() + 0.5, warm_routes=[[1, 3, 2, 4]])
                self.assertIsNotNone(answer)
                self.assertEqual(routing.GetPickupAndDeliveryPolicyOfVehicle(0), policy)
                [(route, times)] = decode(manager, routing, clock, answer, 1)
                self.assertEqual(route, [0, 1, 3, 2, 4, 0])
                self.assertEqual(times, [0, 1, 3, 4, 6, 10])
                self.assertEqual(answer.ObjectiveValue(), 8)

    def test_optional_request_has_one_penalty(self):
        cost = line_cost([0, 1, 6, 2, 7])
        manager, routing, clock = model(
            cost, cost, [(0, 25), (1, 3), (10, 11), (2, 4), (8, 9)],
            [0, 1, 1, -1, -1], [1], [0], [0], pairs=[(1, 3, None, 5), (2, 4, 7, None)],
        )
        answer = search(routing, monotonic() + 0.5)
        self.assertIsNotNone(answer)
        self.assertEqual(decode(manager, routing, clock, answer, 1)[0][0], [0, 1, 3, 0])
        self.assertEqual(answer.ObjectiveValue(), 11)

    def test_windows_and_prizes(self):
        cost = line_cost([0, 1, 9])
        manager, routing, clock = model(
            cost, cost, [(0, 20), (1, 2), (9, 10)], [0, 1, 1], [2], [0], [0],
            visit_penalties={1: 3, 2: 5},
        )
        answer = search(routing, monotonic() + 0.5)
        self.assertIsNotNone(answer)
        self.assertEqual(decode(manager, routing, clock, answer, 1)[0][0], [0, 1, 0])
        self.assertEqual(answer.ObjectiveValue(), 7)


class PyVRPWheel(unittest.TestCase):
    def test_checked_single_type_warm_start(self):
        model = Model()
        locations = [model.add_location(i, 0) for i in (0, 3, 1)]
        depot = model.add_depot(locations[0], tw_late=12)
        model.add_client(locations[1], delivery=1, tw_early=4, tw_late=4)
        model.add_client(locations[2], delivery=1, service_duration=1, tw_late=1)
        model.add_vehicle_type(num_available=1, capacity=2, start_depot=depot, end_depot=depot)
        for i, row in enumerate(line_cost([0, 3, 1])):
            for j, distance in enumerate(row):
                model.add_edge(locations[i], locations[j], distance=distance, duration=distance)
        warm = Solution(model.data(), [[1, 0]])
        self.assertTrue(warm.is_feasible())
        self.assertFalse(Solution(model.data(), [[0, 1]]).is_feasible())
        result = model.solve(stop=MaxRuntime(0.05), initial_solution=warm,
                             collect_stats=False, display=False)
        self.assertTrue(result.is_feasible())
        self.assertEqual(result.cost(), 6)
        [route] = result.best.routes()
        self.assertEqual([a.idx for a in route if a.is_client()], [1, 0])

    def test_asymmetric_multi_depot_windows_and_prizes(self):
        self.assertEqual(version("pyvrp"), "0.14.1")
        model = Model()
        coordinates = (0, 5, 1, 3, 4)
        locations = [model.add_location(x, 0) for x in coordinates]
        west = model.add_depot(locations[0], tw_late=20)
        east = model.add_depot(locations[1], tw_late=20)
        model.add_client(locations[2], delivery=2, service_duration=1, tw_early=2, tw_late=3)
        model.add_client(locations[3], delivery=1, service_duration=1, tw_early=3, tw_late=10,
                         prize=12, required=False)
        model.add_client(locations[4], delivery=1, tw_late=20, prize=1, required=False)
        model.add_vehicle_type(capacity=3, start_depot=west, end_depot=west, shift_duration=10)
        model.add_vehicle_type(capacity=1, start_depot=east, end_depot=east, shift_duration=3,
                               fixed_cost=5)
        for i, source in enumerate(locations):
            for j, target in enumerate(locations):
                travel = abs(coordinates[i] - coordinates[j])
                model.add_edge(source, target, distance=travel + int(i > j), duration=travel)

        result = model.solve(stop=MaxRuntime(0.1), seed=7, display=False)
        self.assertTrue(result.is_feasible())
        [route] = result.best.routes()
        self.assertEqual((route.vehicle_type(), route.start_depot(), route.end_depot()), (0, 0, 0))
        client_ids = ("mandatory", "high-prize", "low-prize")
        clients = [client_ids[activity.idx] for activity in route if activity.is_client()]
        self.assertEqual(clients, ["mandatory", "high-prize"])
        self.assertEqual(route.distance(), 7)
        # The route costs (1 + 2 + 4) and omits the client with penalty 1.
        self.assertEqual(result.cost(), 8)


if __name__ == "__main__":
    unittest.main()
