"""Trace each pinned recommendation from task text to the offline candidate prompt."""
import json
import os
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "framework"))
import classify
import portfolio
import requests_auto

PINS = [line.strip() for line in Path(os.getenv("CRAFT_REQUIREMENTS", HERE / "requirements-craft.txt")).read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")]
FLOOR = 'def floor(instance):\n    return {"objective_value": 0}\n'
CASES = (
    ("divisible-delivery-pickup", "Vehicle routing with an unlimited fleet. "
     "Deliveries and pickups may use separate vehicles.", "vrpddp"),
    ("rich-routing", "Vehicle routing with time windows and a heterogeneous fleet.", "rich"),
    ("rich-routing", "Capacitated arc routing. Serve each required edge once.", "rich"),
    ("rich-routing", "Vehicle routing with robust capacity under budgeted demand uncertainty.", "Budgeted"),
    ("rich-routing", "Vehicle routing with robust capacity for all demand scenarios.", "Scenarios"),
    ("fixed-job-shop", "Job shop scheduling with fixed machines and weighted tardiness.", "JobShop"),
    ("parallel-completion", "Parallel machines. Minimize total weighted completion time.", "WeightedCompletion"),
    ("parallel-load", "Load balancing on identical parallel machines. Minimize the normalized Euclidean norm of load deviations from mean machine load.", "LoadBalance"),
    ("project-rcpsp", "Multi-mode resource-constrained project scheduling with renewable resources. Minimize total project delay.",
     "MultimodeRCPSP"),
    ("project-calendar", "Project scheduling with partially renewable resources and a resource calendar "
     "limiting total consumption over selected periods. Minimize makespan.", "CalendarProject"),
    ("shift-roster", "Shift rostering for employees with coverage penalties and forbidden shift successions.",
     "ShiftRoster"),
    ("nurse-roster", "Nurse rostering with minimum coverage by shift and skill.", "NurseScheduling"),
    ("duty-partition", "Set partitioning over supplied crew duties. Cover each trip exactly once.", "DutyPartition"),
    ("binary-selection", "Knapsack with item conflicts. Maximize profits under a weight limit.", "solve_selection"),
    ("binary-selection", "Find a maximum weight independent set on a graph with conflict edges.", "solve_selection"),
    ("binary-clique", "Find a maximum weight clique in an undirected graph.", "clique_edges"),
    ("binary-assignment", "Bin packing. Minimize bins used for items with sizes and conflicts.", "solve_assignment"),
    ("quadratic-selection", "Quadratic knapsack with binary variables and pairwise profits.", "quadratic"),
    ("quadratic-selection", "Quadratic unconstrained binary optimization.", "quadratic"),
    ("binary-selection", "Set packing. Select pairwise disjoint subsets.", "solve_selection"),
    ("partition-repair", "Set partitioning. Cover each element exactly once at minimum cost.", "residual_fallback"),
    ("scenario-recourse", "Two-stage stochastic linear program with continuous recourse in each scenario.",
     "ScenarioRecourse"),
    ("budgeted-robust", "Robust linear program with budgeted uncertainty in row coefficients and uncertain constraint coefficients.", "budget"),
    ("repeated-lp", "Repeated LP solves for a linear program with changing row bounds.", "LpSession"),
)


def context(statement, *, schema="", seconds=60, packages=PINS, stage="candidate"):
    task = dict(statement=statement, input_schema=schema, instances=["x.json"], seconds=seconds,
                objective="maximize" if "Maximize" in statement or "maximum" in statement else "minimize")
    profile = classify.classify(task, [{}], "")
    strategies = portfolio.select(profile, packages, seconds)
    request = requests_auto.build(task, "", [{}], profile, strategies, packages, {}, {}, stage, 1,
                                  floor=FLOOR if stage == "candidate" else None)
    return json.loads(request["messages"][1]["content"])


class Integration(unittest.TestCase):
    def test_new_request_requires_original_contract_validation(self):
        for stage in ('floor', 'candidate'):
            data = context('Vehicle routing with an unlimited fleet and time windows.', stage=stage)
            self.assertIn('self-contained feasibility check', data['instruction'])
            self.assertIn('fallback_reason', data['portfolio'])
            self.assertIn('translation', data['portfolio']['primary'])
            self.assertEqual('worker_policy' in data, stage == 'candidate')

    def test_local_independent_requests_omit_checker_source(self):
        task = dict(statement='Assign jobs to eligible workers.', instances=['x.json'],
                    seconds=60, objective='minimize', checker_mode='local-independent')
        profile = classify.classify(task, [{}], '')
        strategies = portfolio.select(profile, [], 60)
        checker = 'PRIVATE_CHECKER_SENTINEL'
        request = requests_auto.build(task, checker, [{}], profile, strategies, [], {}, {}, 'floor', 1)
        data = json.loads(request['messages'][1]['content'])
        self.assertNotIn(checker, json.dumps(request))
        self.assertNotIn('published_checker', data)
        self.assertIn('validate(instance, answer)', data['validation_instruction'])
        self.assertIn('independently', data['validation_instruction'])

    def test_point_windows_and_unsupported_variants(self):
        pins = ["vrp-craft==0.6.0", "pyvrp==0.14.1"]
        statement = "Capacitated vehicle routing with time windows and service times. "
        schema = "Vehicles at the depot serve customers with ready_time and due_time."

        def guides(extra):
            reply = context(statement + extra, schema=schema, packages=pins)
            return [g["id"] for g in reply.get("api_guides", [])]

        self.assertEqual(guides(""), ["pyvrp-routing", "rich-routing"])
        self.assertEqual(guides("Optional visits with prizes."), ["pyvrp-routing"])
        for variant in ("Demand is uncertain.", "Demand uncertainty.", "Uncertain demands.",
                        "Travel times are uncertain.", "Pick up and deliver pairs.",
                        "Robust capacity under budgeted demand uncertainty. Travel times are uncertain.",
                        "Paired customers require service on the same vehicle.",
                        "Demands may be split.", "Orders have separate release times."):
            with self.subTest(variant=variant):
                self.assertEqual(guides(variant), [])
        for variant in ("Serve required edges.", "Robust capacity under budgeted demand uncertainty.",
                        "Robust capacity for all demand scenarios."):
            with self.subTest(variant=variant):
                self.assertEqual(guides(variant), ["rich-routing"])
        self.assertNotIn("pyvrp-routing", guides("Customers require periodic visits."))
        self.assertNotIn("pyvrp-routing", guides("Visit exactly one of a set of locations."))

    def test_native_darp_has_the_ortools_alternative(self):
        statement = ("Dial-a-ride vehicle routing with time windows and identical vehicles. "
                     "Paired pickups and deliveries use Euclidean travel, with hard ride time limits.")
        schema = "Depot, vehicles and routes serving customers."
        options = ["vrp-craft==0.6.0", "ortools==9.15.6755"]
        bound = context(statement, schema=schema, packages=options)
        self.assertEqual([guide["id"] for guide in bound["api_guides"]], ["darp-routing", "routing-dimensions"])
        self.assertIn("darp.validate_solution", bound["api_guides"][0]["guidance"])
        for feature in ("LIFO.", "Prizes for optional visits.", "Split demands.", "Multiple depots."):
            datum = context(f"{statement} {feature}", schema=schema, packages=options)
            self.assertNotIn("darp-routing", [guide["id"] for guide in datum.get("api_guides", [])])
        for unsupported in (statement.replace("identical vehicles", "a heterogeneous fleet"),
                            statement.replace("Euclidean travel", "asymmetric costs"),
                            f"{statement} Each passenger has an individual ride limit."):
            datum = context(unsupported, schema=schema, packages=options)
            self.assertEqual([guide["id"] for guide in datum["api_guides"]], ["routing-dimensions"])
        legacy = context(statement, schema=schema, packages=["vrp-craft==0.5.0", options[1]])
        self.assertEqual([guide["id"] for guide in legacy["api_guides"]], ["routing-dimensions"])

    def test_period_routing_and_group_visit_markers(self):
        schema = "Depot, vehicles, distance matrix and routes serving customers."
        statement = ("Vehicle routing with one depot and a fixed fleet. "
                     "Choose each customer's replenishment periods and production quantity.")
        data = context(statement, schema=schema, packages=["highspy==1.15.1", "vrp-craft==0.5.0"])
        self.assertEqual([guide["id"] for guide in data["api_guides"]], ["period-routing", "tour-oracle"])
        self.assertIn("insertion and removal costs", data["api_guides"][0]["guidance"])
        named_inventory_routes = context("Inventory routing with replenishment periods. "
                                         "Plan stock balances at each customer.",
                                         schema="Vehicle routes and delivery quantities by period.",
                                         packages=["highspy==1.15.1", "vrp-craft==0.5.0"])
        self.assertEqual(named_inventory_routes["api_guides"][0]["id"], "period-routing")
        group_data = context("Vehicle routing. Visit exactly one location from each group.",
                             schema=schema, packages=["vrp-craft==0.5.0", "ortools==9.15.6755"])
        self.assertEqual(group_data["portfolio"]["primary"]["backend"], "python")
        self.assertEqual([guide["id"] for guide in group_data["api_guides"]], ["tour-oracle"])
        inventory_only = classify.classify(
            {"statement": "Inventory planning over periods with demand and replenishment decisions."}, [], "")
        self.assertNotIn("period_routing", inventory_only["features"])
        plain = classify.classify(
            {"statement": "Vehicle routing. Visit each location exactly once.", "input_schema": schema}, [], "")
        self.assertNotIn("visit_groups", plain["features"])

    def test_ortools_routing_guide_at_exact_pin(self):
        for statement, methods in (
            ("Vehicle routing. Pickups and deliveries must use the same vehicle. "
             "Time windows constrain service starts.", ("AddPickupAndDelivery", "VehicleVar",
                "PICKUP_AND_DELIVERY_LIFO", "PICKUP_AND_DELIVERY_FIFO", "ActiveVar", "original units")),
            ("Vehicle routing with service time windows and prizes for optional visits.",
             ("AddDisjunction", "forfeited prize", "GUIDED_LOCAL_SEARCH", "time_limit")),
        ):
            with self.subTest(statement=statement):
                data = context(statement, packages=["ortools==9.15.6755"])
                [guide] = data["api_guides"]
                self.assertEqual(guide["id"], "routing-dimensions")
                self.assertEqual(guide["version"], "9.15.6755")
                for method in methods:
                    self.assertIn(method, guide["guidance"])
                for packages in (["ortools"], ["ortools==9.15.6754"]):
                    legacy = context(statement, packages=packages)
                    self.assertNotIn("api_guides", legacy)

    def test_applicable_guides(self):
        versions = dict(pin.split("==") for pin in PINS)
        for strategy, statement, api in CASES:
            with self.subTest(statement=statement):
                data = context(statement)
                guide = next((g for g in data.get("api_guides", []) if g["id"] == strategy), None)
                self.assertIsNotNone(guide, (data["classification"], data["portfolio"]["primary"]["id"]))
                self.assertEqual(guide["version"], versions[guide["backend"]])
                self.assertIn(api, guide["guidance"])
                self.assertEqual(data, context(statement, packages=PINS[::-1]))
                self.assertNotIn("api_guides", context(statement, stage="floor"))
                self.assertNotIn("api_guides", context(statement, packages=[]))

    def test_graph_colouring_guide_at_exact_pin(self):
        statement = ("Graph coloring: color every vertex so that adjacent vertices receive different colors. "
                     "Minimize the number of colors used.")
        schema = "An undirected graph with num_vertices and an edge list."
        data = context(statement, schema=schema, packages=["lp-ip-craft==0.39.0"])
        self.assertIn("graph_coloring", data["classification"]["features"])
        [guide] = data["api_guides"]
        self.assertEqual((guide["id"], guide["version"]), ("graph-colouring", "0.39.0"))
        self.assertIn("mode='colouring'", guide["guidance"])
        for release in ("0.41.0", "0.42.0", "0.44.0"):
            newest = context(statement, schema=schema, packages=["lp-ip-craft==" + release])["api_guides"]
            self.assertEqual([(g["id"], g["version"], g["guidance"]) for g in newest],
                             [("graph-colouring", release, guide["guidance"])])
        for packages in (["lp-ip-craft==0.38.0"], ["lp-ip-craft==0.37.0"], ["lp-ip-craft==0.40.0"],
                         ["lp-ip-craft==0.42.1"], ["lp-ip-craft==0.43.0"], []):
            self.assertNotIn("api_guides", context(statement, schema=schema, packages=packages))
        selective = context("Selective graph coloring: choose one vertex from each cluster and color the chosen "
                            "vertices. Minimize the number of colors.", schema=schema, packages=["lp-ip-craft==0.39.0"])
        self.assertNotIn("api_guides", selective)

    def test_stable_vrpddp_primary_and_short_budget(self):
        statement = CASES[0][1]
        schema = "Depot, vehicles, distance matrix and routes serving customers."
        long = context(statement, schema=schema)
        self.assertEqual(long["portfolio"]["primary"]["id"], "divisible-delivery-pickup")
        short = context(statement, schema=schema, seconds=10)
        self.assertEqual(short["portfolio"]["primary"]["backend"], "python")
        self.assertEqual(short["api_guides"][0]["id"], "divisible-delivery-pickup")

    def test_implied_recourse_with_shared_openings(self):
        task = dict(statement="Choose the same facilities in every scenario. Minimize opening costs plus "
                    "the expected transportation costs.", objective="minimize",
                    input_schema="Facilities with opening costs and scenarios with probabilities.",
                    output_schema="Binary numbers for open facilities and a scenario table of continuous flows.")
        profile = classify.classify(task, [], "")
        self.assertEqual(portfolio.select(profile, PINS, 60)["primary"]["id"], "scenario-recourse")
        task["output_schema"] = "For each scenario return integer recourse decisions."
        profile = classify.classify(task, [], "")
        self.assertEqual(portfolio.select(profile, PINS, 60)["primary"]["backend"], "python")

    def test_reversed_objectives(self):
        for statement, objective, strategy in (
            ("Find a maximum clique on a graph.", "minimize", "binary-clique"),
            ("Job shop scheduling with weighted tardiness.", "maximize", "fixed-job-shop"),
            ("Vehicle routing with service time windows.", "maximize", "rich-routing"),
        ):
            with self.subTest(statement=statement):
                profile = classify.classify(dict(statement=statement, objective=objective), [], "")
                options = portfolio.select(profile, PINS, 60)
                self.assertNotIn(strategy, [s["id"] for s in [options["primary"], *options["alternatives"]]])

    def test_near_misses(self):
        for statement in (
            "Dial-a-ride vehicle routing with pickup and delivery time windows and maximum ride times.",
            "Vehicle routing with time windows and uncertain travel times under worst case conditions.",
            "Parallel machines with sequence dependent setup times and weighted completion time.",
            "Rectangle packing in two dimensions with widths and heights.",
            "2D bin packing with rotation.",
            "Fractional knapsack with item weights and profits.",
            "Generalized assignment with agent-dependent weights.",
            "Project scheduling with a resource calendar for machine downtime. Minimize makespan.",
            "Load balancing on identical parallel machines to minimize makespan.",
            "Two-stage stochastic linear program with integer recourse.",
            "Facility location with scenarios.",
            "Find a shortest path in a graph with weighted edges.",
        ):
            with self.subTest(statement=statement):
                self.assertNotIn("api_guides", context(statement))


if __name__ == "__main__":
    unittest.main()
