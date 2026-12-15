"""Check the synthetic witnesses and references independently by exhaustive search."""

from itertools import combinations, permutations, product
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "framework"))
import round as workflow


FIELDS = {"bag": "selected", "matching": "assignment", "shifts": "machine_of"}
CONTRACTS = {"bag": "knapsack-v1", "matching": "assignment-v1", "shifts": "parallel-machines-v1"}


def exhaustive(slug, data):
    if slug == "bag":
        weights, values = data["weights"], data["values"]
        return max(
            (sum(values[i] for i in selected), selected)
            for size in range(len(weights) + 1)
            for selected in combinations(range(len(weights)), size)
            if sum(weights[i] for i in selected) <= data["capacity"]
        )
    if slug == "matching":
        costs = data["costs"]
        return min(
            (sum(costs[i][j] for i, j in enumerate(columns)), columns)
            for columns in permutations(range(len(costs)))
        )
    durations, machines = data["durations"], range(data["machines"])
    return min(
        (max(sum(d for d, assigned in zip(durations, placement) if assigned == m)
             for m in machines), placement)
        for placement in product(machines, repeat=len(durations))
    )


class SyntheticTasks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.workspace = Path(workspace.name)
        cls.root = cls.workspace / "demo"
        subprocess.run([sys.executable, "-B", str(REPO / "examples/auto_demo.py"), str(cls.root)],
                       check=True, timeout=5)

    def task(self, slug):
        return workflow.flow.read(self.root / "inputs" / slug / "task.json")

    def checker(self, slug, instance, answer):
        base = self.root / "inputs" / slug
        solution = self.workspace / "solution.json"
        result = self.workspace / "result.json"
        result.unlink(missing_ok=True)
        solution.write_text(json.dumps(answer), encoding="utf-8")
        subprocess.run([sys.executable, "-B", str(base / self.task(slug)["checker"]),
                        "--instance_path", str(base / instance), "--solution_path", str(solution),
                        "--result_path", str(result)], check=True, timeout=5)
        return workflow.flow.read(result)

    def test_references_and_publishable_witnesses(self):
        self.assertEqual({path.name for path in (self.root / "inputs").iterdir()}, set(CONTRACTS))
        for slug, contract in CONTRACTS.items():
            task = self.task(slug)
            names, checker = workflow.task_paths(task)
            self.assertTrue(checker)
            self.assertEqual(task["slug"], slug)
            self.assertEqual(task["auto_contract"], contract)
            self.assertEqual(task["seconds"], 10)
            self.assertGreaterEqual(len(names), 2)
            self.assertEqual(set(task["references"]), set(names))
            for name in names:
                with self.subTest(slug=slug, name=name):
                    data = workflow.flow.read(self.root / "inputs" / slug / name)
                    optimum, witness = exhaustive(slug, data)
                    self.assertEqual(task["references"][name], optimum)
                    for claim in (optimum, optimum + 1, float(optimum)):
                        answer = {FIELDS[slug]: witness, "objective_value": claim}
                        self.assertEqual(self.checker(slug, name, answer), {
                            "feasible": type(claim) is int and claim == optimum,
                            "computed_objective_value": optimum,
                        })

    def test_checkers_reject_invalid_witnesses(self):
        examples = [
            ("bag", "field-kit.json", [[0, 1, 2], [0, 0], [-1], [5], [True], [0.0]]),
            ("matching", "repair-crew.json", [[0, 0, 1], [0, 1], [0, 1, 3], [False, 1, 2]]),
            ("shifts", "evening-run.json", [[0] * 5, [0] * 5 + [2], [False] + [0] * 5]),
        ]
        for slug, instance, invalid in examples:
            for witness in [*invalid, None, "0"]:
                with self.subTest(slug=slug, witness=witness):
                    self.assertEqual(self.checker(slug, instance, {
                        FIELDS[slug]: witness, "objective_value": 0,
                    }), {"feasible": False, "computed_objective_value": None})

    def test_checkers_accept_suboptimal_witnesses(self):
        for slug, name, witness, value in [
            ("bag", "field-kit.json", [0], 16),
            ("matching", "repair-crew.json", [0, 1, 2], 33),
            ("shifts", "evening-run.json", [0] * 6, 64),
        ]:
            with self.subTest(slug=slug):
                answer = {FIELDS[slug]: witness, "objective_value": value}
                self.assertEqual(self.checker(slug, name, answer), {
                    "feasible": True, "computed_objective_value": value,
                })

    def test_generated_candidates_reach_optima_under_supervisor(self):
        from emit import generate

        for slug in CONTRACTS:
            with self.subTest(slug=slug):
                task = self.task(slug)
                names = task["instances"]
                instances = [workflow.flow.read(self.root / "inputs" / slug / name) for name in names]
                sources = generate(task, instances)
                output = self.workspace / slug
                output.mkdir()
                floor, candidate = output / "floor.py", output / "candidate.py"
                floor.write_text(sources["floor"], encoding="utf-8")
                candidate.write_text(sources["candidate"], encoding="utf-8")
                initial = workflow.check_source(self.root, slug, floor, floor=True)
                full = workflow.check_source(self.root, slug, candidate)
                for rows in (initial, full):
                    self.assertEqual({row["instance"] for row in rows}, set(names))
                    self.assertTrue(all(row.get("independent_checker") for row in rows), rows)
                optima = {name: exhaustive(slug, instance)[0] for name, instance in zip(names, instances)}
                self.assertEqual({row["instance"]: row["objective"] for row in full}, optima)
                self.assertTrue(any(row["objective"] != optima[row["instance"]] for row in initial))


if __name__ == "__main__":
    unittest.main()
