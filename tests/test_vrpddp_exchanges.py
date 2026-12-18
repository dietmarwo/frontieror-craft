"""Synthetic tests for the independent VRPDDP exchange race audit."""

from copy import deepcopy
from itertools import permutations
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from race_vrpddp_exchanges import ARMS, DURATIONS, INDEPENDENT_CHECKS, MatrixWalk, audit, classify, decide


class ExchangeAudit(unittest.TestCase):
    def setUp(self):
        self.instance = {
            "num_customers": 2,
            "vehicle_capacity": 1,
            "customers": [dict(id=i, delivery_demand=0, pickup_demand=0) for i in (1, 2)],
            "distance_matrix": [[7, 1, 1], [1, 0, 8], [1, 8, 1]],
        }
        self.original = [[1, 2], [4, 3]]
        self.package = {
            "slots": [0, 1], "routes": [[2], [4, 1, 3]], "gain": 8,
            "from": 0, "to": 1, "block": [1], "receiver": [4, 1],
            "trace": "1/Some((3, 2))/[]", "pre": 12,
            "pre_routes": [[2], [4, 1, 3]], "donor": [2], "displaced": [3],
        }

    def test_replay_and_classification(self):
        result = {"routes": [[2], [4, 1, 3]], "cost": 12,
                  "detail": {"packages": [self.package], "chosen": [0]}}
        report = audit(self.instance, self.original, result)
        self.assertEqual(report["packed_gain"], 8)
        self.assertTrue(report["receiver_changed"])
        self.assertTrue(report["packages"][0]["path"])
        self.assertFalse(report["branched"])
        with self.assertRaisesRegex(ValueError, "frozen receiver"):
            audit(self.instance, self.original, result, frozen_receiver=True)
        broken = deepcopy(result)
        broken["detail"]["packages"][0]["trace"] = "1/Some((2, 2))/[]"
        with self.assertRaisesRegex(ValueError, "pending placement"):
            audit(self.instance, self.original, broken)

    def test_matrix_walk(self):
        self.instance["distance_matrix"][0][1] = 5
        self.instance["distance_matrix"][1][1] = 3
        walk = MatrixWalk(self.instance)
        self.assertEqual(walk.route((1, 3)), 9)
        with self.assertRaisesRegex(ValueError, "forbidden"):
            walk.route((3, 1))
        with self.assertRaisesRegex(ValueError, "supply each"):
            walk.cover([(1, 3)])
        self.instance["distance_matrix"][0][1] = 2**63 - 1
        with self.assertRaisesRegex(ValueError, "overflow"):
            MatrixWalk(self.instance).route((1, 3))

    def test_all_relabelings(self):
        original = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
        branched = [[2, 6, 7], [1, 5, 9], [3, 4, 8]]
        for replacement in permutations(branched):
            self.assertTrue(classify(original, replacement)["branched"])
        cycle = [[2, 3, 7], [1, 5, 6], [4, 8, 9]]
        self.assertTrue(classify(original, cycle)["exact_s"])
        self.assertTrue(classify(original, [[3, 2, 1], *original[1:]])["pure_reordering"])
        self.assertTrue(classify([[1], [2]], [[1, 2]])["route_elimination"])
        report = classify([[1, 2], [3, 4], [5, 6], [7, 8]],
                          [[1, 3], [2, 4], [5, 7], [6, 8]])
        self.assertTrue(report["disjoint_cycles"])
        self.assertFalse(report["branched"])


class OfflineDecision(unittest.TestCase):
    def setUp(self):
        self.rows = [
            dict(case=str(case), layout="C" if case < 3 else "U", arm=arm, ms=ms,
                 ref=2000, cost=1998 if arm == "j" else 1999,
                 branched=case < 2 and arm == "j" and ms == 2000)
            for case in range(6) for arm in ARMS for ms in DURATIONS
        ]
        self.checks = dict.fromkeys(INDEPENDENT_CHECKS, True)

    def test_exact_threshold_and_external_requirements(self):
        report = decide(self.rows, expected_cases=6, independent_checks=self.checks)
        self.assertTrue(report["advance"])
        json.dumps(report)
        self.assertFalse(decide(self.rows, expected_cases=6)["advance"])

    def test_drop_largest_paired_difference(self):
        for row in self.rows:
            if row["ms"] == 2000 and row["arm"] == "f" and row["case"] != "0":
                row["cost"] = 1998
        report = decide(self.rows, expected_cases=6, independent_checks=self.checks)
        self.assertTrue(report["checks"]["j_positive_advantage_f"])
        self.assertFalse(report["checks"]["j_positive_advantage_f_without_best"])
        self.assertFalse(report["advance"])

    def test_missing_and_duplicate(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            decide(self.rows[:-1], expected_cases=6)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            decide(self.rows + self.rows[:1], expected_cases=6)


if __name__ == "__main__":
    unittest.main()
