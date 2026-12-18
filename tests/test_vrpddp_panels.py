"""Synthetic tests for the delivery/pickup panel utilities."""

from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import race_vrpddp_panels as panels


class PanelUtilities(unittest.TestCase):
    def test_seed(self):
        digest = sha256(b"project/screen/family/150/C/2/9").hexdigest()
        expected = int(digest, 16) >> (256 - 53)
        self.assertEqual(panels.draw_seed("project", "screen", "family", 150, "C", 2, 9),
                         expected)

    def test_canonical_content(self):
        case = panels.historical(25, "L", "C", 5)
        changed = dict(case, description="other", customers=case["customers"][::-1])
        self.assertEqual(panels.instance_digest(case), panels.instance_digest(changed))
        changed["customers"] = [dict(row) for row in changed["customers"]]
        changed["customers"][0]["delivery_demand"] += 1
        self.assertNotEqual(panels.instance_digest(case), panels.instance_digest(changed))

    def test_stress_transforms(self):
        case = panels.historical(25, "L", "U", 5)
        initial = panels.instance_digest(case)
        corner = panels.stress(case, "corner")
        colocated = panels.stress(case, "colocate")
        zeros = panels.stress(case, "zero")
        self.assertEqual((corner["depot"]["x"], corner["depot"]["y"]), (0, 0))
        self.assertNotEqual(corner["distance_matrix"], case["distance_matrix"])
        self.assertEqual(colocated["distance_matrix"][9], colocated["distance_matrix"][10])
        self.assertEqual(colocated["distance_matrix"][19], colocated["distance_matrix"][20])
        for row in zeros["customers"][4::5]:
            self.assertEqual(min(row["delivery_demand"], row["pickup_demand"]), 0)
        self.assertEqual(zeros["distance_matrix"], case["distance_matrix"])
        self.assertEqual([row["id"] for row in zeros["customers"]], list(range(1, 26)))
        self.assertEqual(panels.instance_digest(case), initial)


if __name__ == "__main__":
    unittest.main()
