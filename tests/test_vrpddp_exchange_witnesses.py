"""End-to-end synthetic witnesses for simultaneous VRPDDP exchanges."""

from itertools import permutations
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from race_vrpddp_exchanges import MatrixWalk, audit


def witness(original, replacement, transfer, edits, route_order, customer_order):
    """Build a directed matrix and a complete transaction in the supplied labels."""
    n = len(customer_order)
    sites = {old: new for new, old in enumerate(customer_order, 1)}
    slots = {old: new for new, old in enumerate(route_order)}

    def service(node):
        return sites[node] if node <= n else n + sites[node - n]

    def renamed(route):
        return [service(node) for node in route]

    def physical(node):
        return node if node <= n else node - n

    matrix = [[2 if i == j else 19 for j in range(n + 1)] for i in range(n + 1)]
    for route in replacement:
        sequence = [0, *(sites[physical(node)] for node in route), 0]
        for left, right in zip(sequence, sequence[1:]):
            if left != right:
                matrix[left][right] = 1
    instance = dict(
        num_customers=n, vehicle_capacity=2, distance_matrix=matrix,
        customers=[dict(id=i, delivery_demand=1, pickup_demand=0) for i in range(1, n + 1)],
    )

    source, target, node, ejected = transfer
    initial_receiver = original[target].copy()
    gap = initial_receiver.index(ejected)
    initial_receiver[gap] = node
    initial_donor = [value for value in original[source] if value != node]
    trace = ";".join(
        f"{slots[slot]}/Some(({service(node)}, {gap}))/{renamed(removed)}"
        for slot, node, gap, removed in edits
    )
    before = [renamed(original[slot]) for slot in route_order]
    after = [renamed(replacement[slot]) for slot in route_order]
    walk = MatrixWalk(instance)
    cost = walk.cover(after)
    package = {
        "slots": list(range(len(before))), "routes": after, "pre_routes": after,
        "gain": walk.cover(before) - cost, "pre": cost,
        "from": slots[source], "to": slots[target], "block": [service(node)],
        "donor": renamed(initial_donor), "receiver": renamed(initial_receiver),
        "displaced": [service(ejected)], "trace": trace,
    }
    result = dict(routes=after, cost=cost, detail=dict(packages=[package], chosen=[0]))
    return instance, before, result


class ExchangeWitnesses(unittest.TestCase):
    original = [[1, 2, 7, 8], [3, 4, 9, 10], [5, 6, 11, 12]]
    customer_orders = [(1, 2, 3, 4, 5, 6), (6, 4, 2, 5, 1, 3)]

    def test_branching_requires_joint_edits_and_survives_relabeling(self):
        replacement = [[2, 5, 7, 9], [1, 4, 10, 11], [3, 6, 8, 12]]
        edits = [(2, 3, 0, [5]), (0, 5, 1, [8]), (2, 8, 2, [11]),
                 (1, 11, 3, [9]), (0, 9, 3, [])]
        costs = set()
        for route_order in permutations(range(3)):
            for customer_order in self.customer_orders:
                with self.subTest(route_order=route_order, customer_order=customer_order):
                    instance, before, result = witness(
                        self.original, replacement, (0, 1, 1, 3), edits, route_order,
                        customer_order,
                    )
                    walk = MatrixWalk(instance)
                    package = result["detail"]["packages"][0]
                    # Any insertion gap for the first transfer alone overloads the receiver.
                    receiver = before[package["to"]]
                    service = package["block"][0]
                    for gap in range(len(receiver) + 1):
                        with self.assertRaisesRegex(ValueError, "departure load"):
                            walk.route(receiver[:gap] + [service] + receiver[gap:])
                    report = audit(instance, before, result)
                    self.assertTrue(report["branched"])
                    self.assertTrue(report["receiver_changed"])
                    self.assertGreater(report["gain"], 0)
                    self.assertFalse(report["packages"][0]["cycle_compatible"])
                    with self.assertRaisesRegex(ValueError, "frozen receiver"):
                        audit(instance, before, result, frozen_receiver=True)
                    costs.add((report["baseline"], report["cost"]))
        self.assertEqual(len(costs), 1)

    def test_cycle_package_can_keep_its_first_receiver_frozen(self):
        replacement = [[2, 5, 7, 8], [1, 4, 9, 10], [3, 6, 11, 12]]
        # Eject each next delivery before placing the pending predecessor.
        edits = [(2, 3, 0, [5]), (0, 5, 1, [])]
        instance, before, result = witness(
            self.original, replacement, (0, 1, 1, 3), edits, range(3),
            self.customer_orders[0],
        )
        report = audit(instance, before, result, frozen_receiver=True)
        self.assertTrue(report["packages"][0]["cycle_compatible"])
        self.assertTrue(report["packages"][0]["exact_s"])
        self.assertFalse(report["branched"])
        self.assertFalse(report["receiver_changed"])
        self.assertGreater(report["gain"], 0)

    def test_all_zero_demands_keep_every_visit_and_direction(self):
        instance = dict(
            num_customers=2, vehicle_capacity=1,
            customers=[dict(id=i, delivery_demand=0, pickup_demand=0) for i in (1, 2)],
            distance_matrix=[[3, 5, 7], [11, 13, 17], [19, 23, 29]],
        )
        original = [[1, 3], [2, 4]]
        report = audit(instance, original, {"routes": [[1, 3, 2, 4]], "cost": 83})
        self.assertEqual(report["baseline"], 84)
        self.assertEqual(report["gain"], 1)
        with self.assertRaisesRegex(ValueError, "forbidden"):
            audit(instance, original, {"routes": [[3, 1, 2, 4]], "cost": 83})
        with self.assertRaisesRegex(ValueError, "supply each"):
            audit(instance, original, {"routes": [[1, 3, 2]], "cost": 54})


if __name__ == "__main__":
    unittest.main()
