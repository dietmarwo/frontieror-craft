"""Check the generated VRPTW cells and the standalone solution checker."""

from collections import Counter
from copy import deepcopy
from itertools import product
from math import ceil, hypot
import unittest

from race_vrptw_families import (
    FAMILIES, LAYOUTS, ORDER, SIZES, WINDOWS,
    checked_objective, floor_routes, generate, stratum,
)


class GeneratorTests(unittest.TestCase):
    def test_design(self):
        self.assertEqual(Counter(ORDER), Counter(product(SIZES, LAYOUTS, WINDOWS)))
        for start in range(0, len(ORDER), len(FAMILIES)):
            self.assertEqual(set(FAMILIES), {
                stratum("blind", i) for i in range(start, start + len(FAMILIES))
            })
        self.assertEqual({size for size, _, _ in ORDER[:6]}, set(SIZES))

    def test_all_cell_instances_and_floor(self):
        for index, (size, _, windows) in enumerate(ORDER):
            with self.subTest(index=index):
                data = generate("blind", index, 8121)
                self.assertEqual(set(data), {
                    "num_customers", "num_vehicles", "vehicle_capacity", "depot",
                    "customers", "distance_matrix",
                })
                self.assertEqual(data["num_customers"], size)
                self.assertEqual(data["num_vehicles"], ceil(size / 6))
                customers = sorted(data["customers"], key=lambda customer: customer["id"])
                self.assertEqual([customer["id"] for customer in customers], list(range(1, size + 1)))
                points = [(record["x"], record["y"]) for record in [data["depot"], *customers]]
                self.assertEqual(len(set(points)), size + 1)
                for (x, y), row in zip(points, data["distance_matrix"], strict=True):
                    self.assertEqual(row, [ceil(hypot(x - a, y - b)) for a, b in points])
                low, high = (110, 260) if windows == "tight" else (1000, 2000)
                for customer in customers:
                    self.assertEqual(set(customer), {
                        "id", "x", "y", "demand", "service_time", "window_open", "due_time",
                    })
                    self.assertTrue(low <= customer["due_time"] - customer["window_open"] <= high)
                floor = floor_routes(data)
                self.assertEqual(len(floor), data["num_vehicles"])
                self.assertGreater(checked_objective(data, floor), 0)

    def test_replay_and_independence(self):
        original = generate("select", 0, 1)
        self.assertEqual(original, generate("select", 0, 1))
        self.assertNotEqual(original, generate("select", 0, 2))
        self.assertNotEqual(original, generate("blind", 0, 1))
        self.assertNotEqual(original, generate("select", len(ORDER), 1))
        for invalid in (-1, True, 1.0, "1"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    generate("blind", invalid, 1)
        with self.assertRaises(ValueError):
            generate("blind", 0, "1")


class CheckerTests(unittest.TestCase):
    def test_exact_objective_and_failed_constraints(self):
        data = {
            "num_vehicles": 1,
            "vehicle_capacity": 10,
            "depot": {"id": 0, "window_open": 2, "due_time": 30},
            "customers": [
                {"id": 1, "window_open": 10, "due_time": 10, "service_time": 4, "demand": 5},
                {"id": 2, "window_open": 12, "due_time": 20, "service_time": 4, "demand": 5},
            ],
            "distance_matrix": [[0, 3, 7], [3, 0, 5], [7, 5, 0]],
        }
        self.assertEqual(checked_objective(data, [[1, 2]]), 15)
        for routes in ([[1], [2]], [[2, 1]], [[1, 1]], [[True, 2]], [[1]], [[1, 3]], [[1, 2], []]):
            with self.subTest(routes=routes):
                self.assertIsNone(checked_objective(data, routes))
        overload = {**data, "vehicle_capacity": 9}
        self.assertIsNone(checked_objective(overload, [[1, 2]]))
        too_late = deepcopy(data)
        too_late["depot"]["due_time"] = 29
        self.assertIsNone(checked_objective(too_late, [[1, 2]]))
        service_too_long = deepcopy(data)
        service_too_long["customers"][0]["service_time"] = 6
        self.assertIsNone(checked_objective(service_too_long, [[1, 2]]))


if __name__ == "__main__":
    unittest.main()
