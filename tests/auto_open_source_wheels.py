"""Known-answer checks for the declared OR-Tools Routing wheel."""

from importlib.metadata import version
from pathlib import Path
import sys
from time import monotonic
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from ortools.constraint_solver import pywrapcp
from routing_dimensions import decode, model, search


def line_cost(coordinates):
    return [[abs(a - b) for b in coordinates] for a in coordinates]


class OpenSourceWheel(unittest.TestCase):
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
                answer = search(routing, monotonic() + 0.05, warm_routes=[[1, 3, 2, 4]])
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
        answer = search(routing, monotonic() + 0.05)
        self.assertIsNotNone(answer)
        self.assertEqual(decode(manager, routing, clock, answer, 1)[0][0], [0, 1, 3, 0])
        self.assertEqual(answer.ObjectiveValue(), 11)

    def test_windows_and_prizes(self):
        cost = line_cost([0, 1, 9])
        manager, routing, clock = model(
            cost, cost, [(0, 20), (1, 2), (9, 10)], [0, 1, 1], [2], [0], [0],
            visit_penalties={1: 3, 2: 5},
        )
        answer = search(routing, monotonic() + 0.05)
        self.assertIsNotNone(answer)
        self.assertEqual(decode(manager, routing, clock, answer, 1)[0][0], [0, 1, 0])
        self.assertEqual(answer.ObjectiveValue(), 7)


if __name__ == "__main__":
    unittest.main()
