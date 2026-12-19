import math
from pathlib import Path
from random import Random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from audit_vrpddp_initial import (
    Instance, endpoint, exhaustive_matching, exhaustive_shuffle, graph, greedy,
    highs_matching, matching_gain, orientations, shuffle,
)


def make_instance(capacity, deliveries, pickups, matrix):
    return Instance({
        "num_customers": len(deliveries),
        "vehicle_capacity": capacity,
        "distance_matrix": matrix,
        "customers": [
            {"id": index, "delivery_demand": delivery, "pickup_demand": pickup}
            for index, (delivery, pickup) in enumerate(zip(deliveries, pickups), 1)
        ],
    })


class OracleTests(unittest.TestCase):
    def test_documented_example(self):
        sites = [(0, 0), (1, 7), (9, 5), (2, 10), (11, 10)]
        matrix = [[math.ceil(math.dist(a, b)) for b in sites] for a in sites]
        instance = make_instance(13, [3, 4, 2, 4], [1, 1, 4, 2], matrix)
        a, b = (1, 5, 2, 6), (3, 7, 4, 8)
        self.assertEqual((instance.cost(a), instance.cost(b)), (28, 35))
        self.assertEqual(shuffle(instance, a, b), (38, (1, 5, 3, 7, 4, 8, 2, 6)))
        eligible, retained = graph(instance, {0: a, 1: b})
        self.assertEqual(eligible, retained)
        self.assertEqual(min(endpoint(instance, x, y)[0] for x in orientations(instance, a)
                             for y in orientations(instance, b)), 43)

    def test_exhaustive_shuffles(self):
        rng = Random(530)
        for case in range(2048):
            n = rng.randint(1, 5)
            ids = list(range(1, 2 * n + 1))
            rng.shuffle(ids)
            cut = rng.randrange(len(ids) + 1)
            capacity = rng.randrange(13)
            matrix = [[rng.randrange(1, 20) for _ in range(n + 1)] for _ in range(n + 1)]
            if case % 16 == 0:
                matrix[0][1] = 2**63
            instance = make_instance(capacity, [rng.randrange(5) for _ in range(n)],
                                     [rng.randrange(5) for _ in range(n)], matrix)
            a, b = tuple(ids[:cut]), tuple(ids[cut:])
            with self.subTest(case=case):
                self.assertEqual(shuffle(instance, a, b), exhaustive_shuffle(instance, a, b))

    def test_highs_and_greedy(self):
        weights = {(0, 1): 4, (0, 2): 3, (1, 3): 3, (3, 4): 1, (4, 5): 3}
        vertices = range(7)
        expected = exhaustive_matching(vertices, weights)
        actual = highs_matching(vertices, weights)
        self.assertTrue(actual["proved"])
        self.assertEqual(actual["gain"], matching_gain(weights, expected))
        self.assertGreater(actual["gain"], matching_gain(weights, greedy(weights)))


if __name__ == "__main__":
    unittest.main()
