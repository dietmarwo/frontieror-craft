"""Check the offline delivery and pickup routing fixture generator."""

from collections import Counter
from itertools import product
import json
from math import isqrt
from pathlib import Path
import sys
import unittest


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from examples.race_vrpddp import SMALL_EXAMPLE_OPTIMUM, design, generate, small_example


class GeneratorTests(unittest.TestCase):
    def test_stage_balance(self):
        cells = set(product((100, 150, 200), (False, True), ("moderate", "tight")))
        select = Counter(design("select", i) for i in range(12))
        self.assertEqual(select, Counter(cells))
        blind = [design("blind", i) for i in range(24)]
        self.assertEqual(Counter(blind[:12]), select)
        self.assertEqual(Counter(blind[12:]), select)

        screen = [design("screen", i) for i in range(8)]
        self.assertEqual(len(set(screen)), 8)
        self.assertLess(set(screen), cells)
        self.assertEqual(Counter(size for size, _, _ in screen), {100: 3, 150: 3, 200: 2})
        self.assertEqual(Counter((clustered, regime) for _, clustered, regime in screen),
                         {cell: 2 for cell in product((False, True), ("moderate", "tight"))})

    def test_generated_schema_geometry_and_feasibility(self):
        demand_ranges = {"moderate": (3, 115), "tight": (42, 186)}
        for i in range(12):
            with self.subTest(index=i):
                size, clustered, regime = design("select", i)
                low, high = demand_ranges[regime]
                data = generate("select", i, 300 + i)
                self.assertEqual(set(data), {"num_customers", "vehicle_capacity", "depot",
                                             "customers", "distance_matrix"})
                self.assertEqual(data["num_customers"], size)
                self.assertEqual(data["vehicle_capacity"], 200)
                ids = [record["id"] for record in data["customers"]]
                self.assertEqual(sorted(ids), list(range(1, size + 1)))
                self.assertNotEqual(ids, sorted(ids))
                self.assertEqual(data["depot"]["id"], 0)
                customers = sorted(data["customers"], key=lambda record: record["id"])
                points = [(record["x"], record["y"]) for record in [data["depot"], *customers]]
                self.assertEqual(len(set(points)), size + 1)
                self.assertTrue(all(0 <= x < 1000 and 0 <= y < 1000 for x, y in points))
                if clustered:
                    occupancy = Counter((x // 250, y // 250) for x, y in points[1:])
                    self.assertEqual(len(occupancy), 7)
                    self.assertLessEqual(max(occupancy.values()) - min(occupancy.values()), 1)

                for record in customers:
                    delivery = record["delivery_demand"]
                    pickup = record["pickup_demand"]
                    self.assertEqual(set(record), {"id", "x", "y", "delivery_demand", "pickup_demand"})
                    self.assertLessEqual(low, delivery)
                    self.assertLessEqual(delivery, high)
                    self.assertLessEqual(low, pickup)
                    self.assertLessEqual(pickup, high)
                    # A dedicated route starts with the delivery and brings back the pickup.
                    self.assertLessEqual(max(delivery, pickup), data["vehicle_capacity"])
                self.assertTrue(any(c["delivery_demand"] != c["pickup_demand"] for c in customers))

                distances = data["distance_matrix"]
                self.assertEqual(len(distances), size + 1)
                for point_id, (x, y) in enumerate(points):
                    expected = []
                    for other_x, other_y in points:
                        square = (x - other_x) ** 2 + (y - other_y) ** 2
                        floor = isqrt(square)
                        expected.append(floor + (square > floor * (floor + 1)))
                    self.assertEqual(distances[point_id], expected)
                    self.assertEqual(distances[point_id][point_id], 0)
                    self.assertEqual(distances[point_id].count(0), 1)

    def test_seed_replay_and_independent_cases(self):
        def canonical(stage, index, seed):
            return json.dumps(generate(stage, index, seed), sort_keys=True, separators=(",", ":"))

        original = canonical("select", 0, 1234)
        self.assertEqual(original, canonical("select", 0, 1234))
        self.assertNotEqual(original, canonical("select", 0, 1235))
        self.assertNotEqual(original, canonical("screen", 0, 1234))
        self.assertEqual(design("blind", 0), design("blind", 12))
        self.assertNotEqual(canonical("blind", 0, 1234), canonical("blind", 12, 1234))

    def test_stage_bounds_and_seed_type(self):
        for stage, index in [("public", 0), ("screen", -1), ("screen", 8),
                             ("select", 12), ("blind", 24), ("blind", True), ("blind", 1.0)]:
            with self.subTest(stage=stage, index=index), self.assertRaises(ValueError):
                generate(stage, index, 1234)
        with self.assertRaises(ValueError):
            generate("screen", 0, "1234")

    def test_small_example_attains_the_lower_bound(self):
        data = small_example()
        matrix = data["distance_matrix"]
        # Exact collinear distances give a lower bound of twice the furthest depot leg.
        self.assertEqual(matrix, [[abs(i - j) * 10 for j in range(4)] for i in range(4)])
        lower_bound = 2 * max(matrix[0])
        customers = sorted(data["customers"], key=lambda record: record["id"])
        load = sum(record["delivery_demand"] for record in customers)
        self.assertLessEqual(load, data["vehicle_capacity"])
        for record in customers:
            load -= record["delivery_demand"]
            self.assertGreaterEqual(load, 0)
            load += record["pickup_demand"]
            self.assertLessEqual(load, data["vehicle_capacity"])
        route = [0, *(record["id"] for record in customers), 0]
        objective = sum(matrix[i][j] for i, j in zip(route, route[1:]))
        self.assertEqual(objective, lower_bound)
        self.assertEqual(objective, SMALL_EXAMPLE_OPTIMUM)


if __name__ == "__main__":
    unittest.main()
