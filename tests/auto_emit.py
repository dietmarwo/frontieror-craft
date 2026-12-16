"""Independent feasibility and optimum checks for generated solver source."""
from itertools import permutations, product
from pathlib import Path
from random import Random
import sys
from time import monotonic
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from emit import generate


BAG = {"auto_contract": "knapsack-v1", "objective": "maximize"}
MATCH = {"auto_contract": "assignment-v1", "objective": "minimize"}
SHIFT = {"auto_contract": "parallel-machines-v1", "objective": "minimize"}

BAG_TRAP = {"weights": [10, 20, 30], "values": [60, 100, 120], "capacity": 50}
MATCH_TRAP = {"costs": [[1, 2], [1, 100]]}
SHIFT_TRAP = {"durations": [3, 3, 2, 2, 2], "machines": 2}


def subsets(size):
    for mask in product((False, True), repeat=size):
        yield [index for index, selected in enumerate(mask) if selected]


def total(costs, columns):
    return sum(costs[row][column] for row, column in enumerate(columns))


def makespan(durations, machines):
    loads = {}
    for duration, machine in zip(durations, machines, strict=True):
        loads[machine] = loads.get(machine, 0) + duration
    return max(loads.values(), default=0)


def module(source, proof):
    namespace = {"prove": proof.append}
    exec(compile(source, "<emitted solver>", "exec"), namespace)
    return namespace


class EmitTests(unittest.TestCase):
    def test_explicit_contract_gate(self):
        self.assertEqual(generate({"slug": "bag", "objective": "maximize"}, [BAG_TRAP]), {})
        for task, instances in [
            (dict(BAG, auto_contract=None), [BAG_TRAP]),
            (dict(BAG, auto_contract=[]), [BAG_TRAP]),
            (dict(BAG, auto_contract="knapsack-v2"), [BAG_TRAP]),
            (dict(BAG, objective="minimize"), [BAG_TRAP]),
            (BAG, []),
            (BAG, [BAG_TRAP, None]),
            (BAG, [BAG_TRAP, dict(BAG_TRAP, weights=[2, 0, 1])]),
            (BAG, [dict(BAG_TRAP, weights=[2])]),
            (BAG, [dict(BAG_TRAP, capacity=20.0)]),
            (BAG, [dict(BAG_TRAP, extra=True)]),
            (BAG, [dict(BAG_TRAP, values=[True, 1, 2])]),
            (MATCH, [{"costs": []}]),
            (MATCH, [{"costs": [[1, 2], [3]]}]),
            (MATCH, [{"costs": [[-1]]}]),
            (SHIFT, [{"durations": [0, 1], "machines": 1}]),
            (SHIFT, [{"durations": [7], "machines": True}]),
            (SHIFT, [{"durations": [7], "machines": 0}]),
        ]:
            with self.subTest(task=task, instances=instances), self.assertRaises(ValueError):
                generate(task, instances)

    def verify(self, task, trap, held_out, check, optimum):
        sources = generate(task, [trap])
        self.assertEqual(sources, generate(task, list(reversed(held_out))))
        for instance in [trap, *held_out]:
            with self.subTest(contract=task["auto_contract"], instance=instance):
                proof = []
                floor = module(sources["floor"], proof)
                candidate = module(sources["candidate"], proof)
                initial = floor["floor"](instance)
                self.assertEqual(initial, candidate["floor"](instance))
                best = check(instance, initial)
                exact = optimum(instance)
                if instance is trap:
                    self.assertNotEqual(best, exact)
                updates = []

                def publish(answer):
                    nonlocal best
                    value = check(instance, answer)
                    improved = value > best if task["objective"] == "maximize" else value < best
                    if improved:
                        best = value
                        updates.append(answer)
                    return improved

                start = monotonic()
                floor["improve"](instance, start, start + 2, publish)
                self.assertEqual((updates, proof), ([], []))
                candidate["improve"](instance, start, start + 2, publish)
                self.assertEqual(best, exact)
                if instance is trap:
                    self.assertTrue(proof)
                # Tie-breaking and improvement publications stay deterministic.
                expected = updates.copy(), proof.copy()
                updates.clear()
                proof.clear()
                best = check(instance, initial)
                start = monotonic()
                candidate["improve"](instance, start, start + 2, publish)
                self.assertEqual((updates, proof), expected)

    def test_knapsack(self):
        rng = Random(101)
        cases = [{"weights": [rng.randint(1, 20) for _ in range(size)],
                  "values": [rng.randint(0, 40) for _ in range(size)],
                  "capacity": rng.randint(0, 80)} for size in range(11)]
        cases += [{"weights": [5, 3, 2], "values": [5, 3, 2], "capacity": 5},
                  {"weights": [4, 5, 2], "values": [8, 9, 10], "capacity": 0},
                  {key: [item * 10**20 for item in value] if isinstance(value, list) else value * 10**20
                   for key, value in BAG_TRAP.items()}]

        def check(instance, answer):
            self.assertEqual(set(answer), {"selected", "objective_value"})
            indices = answer["selected"]
            self.assertEqual(len(set(indices)), len(indices))
            self.assertTrue(all(type(index) is int and 0 <= index < len(instance["weights"])
                                for index in indices))
            self.assertLessEqual(sum(instance["weights"][index] for index in indices), instance["capacity"])
            value = sum(instance["values"][index] for index in indices)
            self.assertEqual(answer["objective_value"], value)
            return value

        def optimum(instance):
            return max(sum(instance["values"][index] for index in selected)
                       for selected in subsets(len(instance["weights"]))
                       if sum(instance["weights"][index] for index in selected) <= instance["capacity"])

        self.verify(BAG, BAG_TRAP, cases, check, optimum)

    def test_assignment(self):
        rng = Random(102)
        cases = [{"costs": [[rng.randint(0, 12) for _ in range(size)] for _ in range(size)]}
                 for size in range(1, 8)]
        cases += [{"costs": [[0, 0], [0, 0]]},
                  {"costs": [[cost * 10**20 for cost in row] for row in MATCH_TRAP["costs"]]}]

        def check(instance, answer):
            self.assertEqual(set(answer), {"assignment", "objective_value"})
            columns = answer["assignment"]
            self.assertTrue(all(type(column) is int for column in columns))
            self.assertEqual(sorted(columns), list(range(len(instance["costs"]))))
            value = total(instance["costs"], columns)
            self.assertEqual(answer["objective_value"], value)
            return value

        def optimum(instance):
            return min(total(instance["costs"], columns)
                       for columns in permutations(range(len(instance["costs"]))))

        self.verify(MATCH, MATCH_TRAP, cases, check, optimum)

    def test_identical_machines(self):
        rng = Random(103)
        cases = [{"durations": [rng.randint(1, 8) for _ in range(size)],
                  "machines": rng.randint(1, 3)} for size in range(9)]
        cases += [{"durations": [4, 1, 9], "machines": 20},
                  {"durations": [4, 3, 3, 3, 3, 3, 3], "machines": 3},
                  {"durations": [duration * 10**20 for duration in SHIFT_TRAP["durations"]],
                   "machines": SHIFT_TRAP["machines"]}]

        def check(instance, answer):
            self.assertEqual(set(answer), {"machine_of", "objective_value"})
            machines = answer["machine_of"]
            self.assertEqual(len(machines), len(instance["durations"]))
            self.assertTrue(all(type(machine) is int and 0 <= machine < instance["machines"]
                                for machine in machines))
            value = makespan(instance["durations"], machines)
            self.assertEqual(answer["objective_value"], value)
            return value

        def optimum(instance):
            return min(makespan(instance["durations"], machines)
                       for machines in product(range(instance["machines"]), repeat=len(instance["durations"])))

        self.verify(SHIFT, SHIFT_TRAP, cases, check, optimum)

    def test_search_beyond_old_size_caps(self):
        # A greedy trap plus interchangeable full loads. The witness needs
        # more decisions than Python's default recursion depth.
        machine = {"durations": [6] * 1050 + [3, 3, 2, 2, 2], "machines": 1052}
        bag = {"weights": [4, 3, 3] + [6] * 600, "values": [7, 5, 5] + [1] * 600, "capacity": 6}
        for task, instance, optimum in ((SHIFT, machine, 6), (BAG, bag, 10)):
            proofs, updates = [], []
            solver = module(generate(task, [instance])["candidate"], proofs)
            self.assertEqual(solver["floor"](instance)["objective_value"], 7)
            start = monotonic()
            solver["improve"](instance, start, start + 5, lambda x: updates.append(x) or True)
            self.assertTrue(proofs)
            self.assertEqual(updates[-1]["objective_value"], optimum)
            if task == SHIFT:
                self.assertEqual(makespan(instance["durations"], updates[-1]["machine_of"]), 6)
            else:
                self.assertEqual(updates[-1]["selected"], [1, 2])

    def test_deadline_and_rejected_update_prevent_proof(self):
        for task, instance in [(BAG, BAG_TRAP), (MATCH, MATCH_TRAP), (SHIFT, SHIFT_TRAP)]:
            with self.subTest(contract=task["auto_contract"]):
                proof = []
                source = generate(task, [instance])["candidate"]
                candidate = module(source, proof)
                clock = iter([0, 0, 2])
                candidate["monotonic"] = lambda: next(clock, 2)
                candidate["improve"](instance, 0, 1, lambda answer: self.fail(answer))
                self.assertEqual(proof, [])
                candidate["monotonic"] = monotonic
                rejected = []

                def reject(answer):
                    rejected.append(answer)
                    return False

                start = monotonic()
                candidate["improve"](instance, start, start + 2, reject)
                self.assertEqual(len(rejected), 1)
                self.assertEqual(proof, [])


if __name__ == "__main__":
    unittest.main()
