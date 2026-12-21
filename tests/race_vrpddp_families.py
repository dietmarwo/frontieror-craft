"""Check the four delivery families and run a small checked campaign."""

from collections import Counter
from contextlib import redirect_stdout
from inspect import getsource
from io import StringIO
from itertools import product
from math import isqrt
from pathlib import Path
import shutil
from statistics import correlation, mean
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile


REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "framework"), str(REPO)]
import candidates
import flow
import race
from examples.race_vrpddp import SMALL_EXAMPLE_OPTIMUM, small_example
from examples.race_vrpddp_families import FAMILIES, ORDER, generate, stratum
from race_portfolio import read_zip
from round import save


def checked_objective(data, routes):
    """Check coverage and route loads, then compute the exact distance sum."""
    customers = {customer["id"]: customer for customer in data["customers"]}
    if not isinstance(routes, list) or any(not isinstance(route, list) or not route for route in routes):
        return None
    ids = [i for route in routes for i in route]
    if any(type(i) is not int for i in ids) or sorted(ids) != sorted(customers):
        return None

    capacity = data["vehicle_capacity"]
    distances = data["distance_matrix"]
    objective = 0
    for route in routes:
        load = sum(customers[i]["delivery_demand"] for i in route)
        if load > capacity:
            return None
        for i in route:
            load -= customers[i]["delivery_demand"]
            if load < 0:
                return None
            load += customers[i]["pickup_demand"]
            if load > capacity:
                return None
        path = [0, *route, 0]
        objective += sum(distances[i][j] for i, j in zip(path, path[1:]))
    return objective


def singleton_routes(data):
    return [[customer["id"]] for customer in data["customers"]]


def paired_routes(data):
    customers = sorted(data["customers"], key=lambda customer: customer["id"])
    capacity = data["vehicle_capacity"]
    distances = data["distance_matrix"]
    routes = []
    for first, second in zip(customers[::2], customers[1::2]):
        i, j = first["id"], second["id"]
        start = first["delivery_demand"] + second["delivery_demand"]
        between = first["pickup_demand"] + second["delivery_demand"]
        end = first["pickup_demand"] + second["pickup_demand"]
        if max(start, between, end) <= capacity and distances[i][j] < distances[i][0] + distances[0][j]:
            routes.append([i, j])
        else:
            routes.extend([[i], [j]])
    if len(customers) % 2:
        routes.append([customers[-1]["id"]])
    return routes


SCRIPT_IMPORTS = "import argparse\nimport json\nfrom pathlib import Path\n\n\n"
CHECKER_CLI = """

parser = argparse.ArgumentParser()
parser.add_argument("--instance_path", type=Path, required=True)
parser.add_argument("--solution_path", type=Path, required=True)
parser.add_argument("--result_path", type=Path, required=True)
args = parser.parse_args()
data = json.loads(args.instance_path.read_text(encoding="utf-8"))
answer = json.loads(args.solution_path.read_text(encoding="utf-8"))
objective = checked_objective(data, answer.get("routes"))
claimed = answer.get("objective_value")
result = {"feasible": type(claimed) is int and claimed == objective,
          "computed_objective_value": objective}
args.result_path.write_text(json.dumps(result), encoding="utf-8")
"""
SOLVER_CLI = """

parser = argparse.ArgumentParser()
parser.add_argument("--problem", choices=["delivery_toy"], required=True)
parser.add_argument("--instance", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
parser.add_argument("--time-limit", type=float, required=True)
args = parser.parse_args()
data = json.loads(args.instance.read_text(encoding="utf-8"))
routes = make_routes(data)
distances = data["distance_matrix"]
objective = 0
for route in routes:
    objective += distances[0][route[0]] + distances[route[-1]][0]
    objective += sum(distances[i][j] for i, j in zip(route, route[1:]))
answer = {"routes": routes, "objective_value": objective}
args.output.write_text(json.dumps(answer), encoding="utf-8")
"""


def solver_source(solver):
    return SCRIPT_IMPORTS + getsource(solver) + f"\nmake_routes = {solver.__name__}\n" + SOLVER_CLI


def rounded_distance(first, second):
    square = (first[0] - second[0]) ** 2 + (first[1] - second[1]) ** 2
    floor = isqrt(square)
    return floor + (square > floor * (floor + 1))


class GeneratorTests(unittest.TestCase):
    def test_cell_and_prefix_balance(self):
        cells = set(product((100, 150, 200), (False, True), (1000, 100), FAMILIES))
        self.assertEqual(Counter(ORDER), Counter(cells))
        for count in (8, 12, 24, 48, 96):
            with self.subTest(count=count):
                self.assertEqual(Counter(stratum("blind", i) for i in range(count)),
                                 {family: count // 4 for family in FAMILIES})
        self.assertEqual(Counter(extent for _, _, extent, _ in ORDER[:8]), {1000: 4, 100: 4})
        self.assertEqual(Counter(layout for _, layout, _, _ in ORDER[:8]), {False: 4, True: 4})
        self.assertEqual(Counter(size for size, _, _, _ in ORDER[:12]), {100: 4, 150: 4, 200: 4})

    def test_demand_ranges_means_and_correlation(self):
        expected = {"low": (1, 44, 8, 1.5), "moderate": (20, 196, 52, 4),
                    "opposed": (40, 194, 103, 3), "independent": (3, 115, 59, 4)}
        for family in FAMILIES:
            with self.subTest(family=family):
                indices = [i for i, cell in enumerate(ORDER) if cell[-1] == family][:6]
                customers = [customer for i in indices for customer in generate("blind", i, 610)["customers"]]
                deliveries = [customer["delivery_demand"] for customer in customers]
                pickups = [customer["pickup_demand"] for customer in customers]
                lower, upper, average, tolerance = expected[family]
                for values in (deliveries, pickups):
                    self.assertTrue(all(type(value) is int and lower <= value <= upper for value in values))
                    self.assertAlmostEqual(mean(values), average, delta=tolerance)
                if family == "moderate":
                    self.assertTrue(all((value - 20) % 4 == 0 for value in deliveries + pickups))
                if family == "opposed":
                    for customer, delivery, pickup in zip(customers, deliveries, pickups):
                        high, low = (delivery, pickup) if customer["id"] % 2 else (pickup, delivery)
                        self.assertTrue(150 <= high <= 194 and 40 <= low <= 84)
                    self.assertLess(correlation(deliveries, pickups), -0.5)
                if family == "independent":
                    self.assertLessEqual(abs(correlation(deliveries, pickups)), 0.15)

    def test_schema_geometry_and_exact_singleton_objective(self):
        for i, (size, clustered, extent, family) in enumerate(ORDER):
            with self.subTest(index=i):
                self.assertEqual(stratum("select", i), family)
                data = generate("select", i, 50)
                self.assertEqual(set(data), {"num_customers", "vehicle_capacity", "depot",
                                             "customers", "distance_matrix"})
                self.assertEqual(data["num_customers"], size)
                self.assertEqual(data["vehicle_capacity"], 200)
                self.assertEqual(data["depot"], {"id": 0, "x": extent // 2, "y": extent // 2})
                ids = [customer["id"] for customer in data["customers"]]
                self.assertEqual(sorted(ids), list(range(1, size + 1)))
                self.assertNotEqual(ids, sorted(ids))
                customers = sorted(data["customers"], key=lambda customer: customer["id"])
                for customer in customers:
                    self.assertEqual(set(customer), {"id", "x", "y", "delivery_demand", "pickup_demand"})
                points = [(record["x"], record["y"]) for record in [data["depot"], *customers]]
                self.assertEqual(len(set(points)), size + 1)
                self.assertTrue(all(0 <= x < extent and 0 <= y < extent for x, y in points))
                if clustered:
                    width = extent // 4
                    occupancy = Counter((x // width, y // width) for x, y in points[1:])
                    self.assertEqual(len(occupancy), 7)
                    self.assertLessEqual(max(occupancy.values()) - min(occupancy.values()), 1)

                matrix = data["distance_matrix"]
                self.assertEqual(len(matrix), size + 1)
                for point, row in zip(points, matrix):
                    self.assertEqual(row, [rounded_distance(point, other) for other in points])
                expected = 2 * sum(rounded_distance(points[0], point) for point in points[1:])
                self.assertEqual(checked_objective(data, singleton_routes(data)), expected)

    def test_checker_reproduces_small_fixture(self):
        data = small_example()
        self.assertEqual(checked_objective(data, [[1, 2, 3]]), SMALL_EXAMPLE_OPTIMUM)
        self.assertIsNone(checked_objective(data, [[1, 2, 2]]))
        data["customers"][0]["pickup_demand"] = 200
        self.assertIsNone(checked_objective(data, [[1, 2, 3]]))

    def test_replay_and_independent_cases(self):
        original = generate("select", 0, 1)
        self.assertEqual(generate("select", 0, 1), original)
        self.assertNotEqual(generate("select", 48, 1), original)
        self.assertNotEqual(generate("screen", 0, 1), original)
        self.assertNotEqual(generate("select", 0, 2), original)
        self.assertEqual(stratum("blind", 500), ORDER[500 % 48][-1])
        self.assertEqual(generate("blind", 500, 1)["num_customers"], ORDER[500 % 48][0])

    def test_refuses_invalid_indices_and_seeds(self):
        for invalid in (-1, 1.0, True, "1", None):
            with self.subTest(index=invalid):
                with self.assertRaises(ValueError):
                    generate("blind", invalid, 1)
                with self.assertRaises(ValueError):
                    stratum("blind", invalid)
        with self.assertRaises(ValueError):
            generate("screen", 0, "1")


class CampaignTests(unittest.TestCase):
    def test_checked_family_campaign(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            task = root / "inputs/delivery_toy"
            task.mkdir(parents=True)
            save(task / "task.json", {"slug": "delivery_toy", "objective": "minimize",
                                     "seconds": 10, "instances": ["small.json"], "checker": "checker.py"})
            save(task / "small.json", small_example())
            (task / "checker.py").write_text(SCRIPT_IMPORTS + getsource(checked_objective) + CHECKER_CLI,
                                             encoding="utf-8")
            with ZipFile(root / "base.zip", "x") as archive:
                archive.writestr("delivery_toy/solve.py", solver_source(singleton_routes))
            challenger = root / "paired.py"
            challenger.write_text(solver_source(paired_routes), encoding="utf-8")
            shutil.copyfile(REPO / "examples/race_vrpddp_families.py", root / "generate.py")
            config = root / "config.json"
            save(config, dict(baseline="base.zip", inputs="inputs", slug="delivery_toy",
                              candidates={"paired": "paired.py"}, generator="generate.py", seed=610,
                              threads=2, job_mib=128, screen=4, select=4, blind=4, repeat=2,
                              min_stratum_cases=1, require_positive=list(FAMILIES)))

            campaign = root / "campaign"
            campaign.mkdir()
            race.snapshot(config, campaign)
            trial_log = StringIO()
            with redirect_stdout(trial_log):
                decision = race.compete(campaign)
            self.assertEqual(decision["winner"], "paired", trial_log.getvalue())
            self.assertEqual(flow.read(campaign / "blind.json")["strata"], list(FAMILIES))
            with patch.object(race.runpy, "run_path", side_effect=AssertionError("generator executed")):
                self.assertEqual(race.compete(campaign, audit=True), decision)
            self.assertEqual(race.compete(campaign, verify=True), decision)

            report = StringIO()
            with redirect_stdout(report):
                candidates.report(campaign)
            self.assertIn("| Candidate | Stratum | Cases |", report.getvalue())
            for family in FAMILIES:
                self.assertIn(f"| paired | {family} | 1 |", report.getvalue())

            build = root / "portfolio"
            screen = root / "discovery"
            with patch("discovery.verify_promotion", return_value="d" * 64) as verify_promotion:
                receipt = candidates.portfolio([campaign], build, calibrations={"delivery_toy": screen})
            self.assertEqual(receipt["changed"], ["delivery_toy"])
            verify_promotion.assert_called_once()
            self.assertEqual(read_zip(build / "candidate.zip"), {"delivery_toy": challenger.read_bytes()})


if __name__ == "__main__":
    unittest.main()
