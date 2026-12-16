"""Compare the relaxation with an independent enumeration of small route sets."""
from itertools import permutations, product
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from vrptw_bounds import lower_bounds
from vrptw_oracle import solve
from race_vrptw_families import checked_objective, floor_routes, generate


class Bounds(unittest.TestCase):
    def test_versus_enumeration(self):
        rng = random.Random(29831)
        for _ in range(15):
            points = rng.sample(range(1, 45), 5)
            coords = [0, *points]
            matrix = [[abs(i-j) for j in coords] for i in coords]
            visits = [dict(id=i, demand=rng.randint(1, 4), window_open=x, due_time=x+15,
                           service_time=1) for i, x in enumerate(points, 1)]
            data = dict(num_customers=5, num_vehicles=3, vehicle_capacity=8,
                        distance_matrix=matrix, customers=visits,
                        depot=dict(id=0, window_open=0, due_time=100))
            best = float("inf")
            for order in permutations(range(1, 6)):
                for cuts in product((0, 1), repeat=4):
                    if sum(cuts) > 2:
                        continue
                    routes = [[order[0]]]
                    for stop, split in zip(order[1:], cuts):
                        if split:
                            routes.append([])
                        routes[-1].append(stop)
                    value = checked_objective(data, routes)
                    if value is not None:
                        best = min(best, value)
            self.assertLess(best, float("inf"))
            self.assertLessEqual(lower_bounds(data)["lower"], best)
            cert = solve(data)
            self.assertEqual(cert["status"], "closed")
            self.assertEqual(cert["objective"], best)
            self.assertEqual(checked_objective(data, cert["routes"]), best)
            self.assertLessEqual(cert.get("lower", 0), best)
            self.assertEqual(solve(data, cutoff=best)["objective"], best)
            self.assertNotEqual(solve(data, cutoff=best-1)["status"], "closed")
            self.assertEqual(solve(data, max_prefixes=1), {"status": "prefix_limit", "prefixes": 2})

    def test_full_design(self):
        for i in range(24):
            data = generate("development", i, 940 + i)
            self.assertLessEqual(lower_bounds(data)["lower"],
                                 checked_objective(data, floor_routes(data)))


if __name__ == "__main__":
    unittest.main()
