"""Exercise task classification with original public-input shapes."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from classify import classify
from portfolio import select


class ClassifierTests(unittest.TestCase):
    def test_provisioning_tariff_in_schema(self):
        statement = ("Choose start times for activities subject to precedence. "
                     "Select the capacities to install for renewable resources.")
        tariff = "Resource investment costs are given per resource."
        result = classify({"statement": statement, "input_schema": tariff}, [], "")
        self.assertEqual(result["family"], "scheduling")
        self.assertEqual(result["confidence"], "medium")
        self.assertEqual(result["confidence_explanation"]["supporting_sources"], ["statement"])
        self.assertIn("resource_provisioning", result["features"])
        for task in (
            {"statement": statement},
            {"statement": "Choose start times subject to precedence under fixed renewable resources.",
             "input_schema": tariff},
        ):
            self.assertNotIn("resource_provisioning", classify(task, [], "")["features"])

    def test_explicit_peak_cost_remains_compatible(self):
        statement = ("Project scheduling with renewable resources. Choose the activity start times that respect "
                     "precedence and the deadline. Choose provision levels and minimize the resource provision costs. "
                     "Pay for peak concurrent demand.")
        result = classify({"statement": statement, "objective": "minimize"}, [], "")
        self.assertIn("resource_provisioning", result["features"])
        plan = select(result, ["scheduling-craft==0.5.0"], 10)
        self.assertIn("peak-resource-cost", [option["id"] for option in plan["alternatives"]])

    def test_combined_maritime_model_guidance_across_rankings(self):
        statement = ("Choose a sequence of ports for each vessel and how much is loaded or discharged on each visit. "
                     "Port inventory must remain within limits.")
        packages = ["highspy==1.16.1", "pyvrp==0.13.4"]
        for prefix, family in (
            ("", "inventory"),
            ("This maritime inventory routing model minimizes sailing cost. ", "inventory"),
            ("This vehicle routing problem for a fleet of ships has routes from a depot with known travel times. ", "routing"),
        ):
            with self.subTest(family=family):
                result = classify({"statement": prefix + statement}, [], "")
                self.assertEqual(result["family"], family)
                self.assertEqual(result["confidence"], "medium")
                self.assertIn("maritime_inventory_routing", result["features"])
                plan = select(result, packages, 10)
                self.assertIn("Replay vessel cargo and port stock over time", plan["floor"])
                offered = [option["id"] for option in (plan["primary"], *plan["alternatives"])]
                # The usual model is a mixed-integer program. A plain routing backend knows no port stock.
                self.assertEqual("highs-linear-model" in offered, family == "inventory")
                self.assertFalse([name for name in offered if "routing" in name])
        independent = statement.replace("Choose a sequence of ports for each vessel and how much",
                                        "For fixed vessel routes, choose how much")
        result = classify({"statement": independent}, [], "")
        self.assertNotIn("maritime_inventory_routing", result["features"])
        self.assertNotIn("Replay vessel cargo and port stock over time", select(result, packages, 10)["floor"])

    def test_domain_specific_decisions_and_objectives(self):
        examples = (
            ("scheduling", "resource_provisioning", "project-calendar",
             "Choose activity start times that respect precedence and the deadline. "
             "Choose provision levels for renewable resources and minimize resource provision costs.",
             "Choose activity start times that respect precedence and minimize makespan given fixed renewable resources.",
             ["scheduling-craft==0.5.0"]),
            ("knapsack", "submodular_selection", "binary-selection",
             "Select a subset of at most k items by binary selection to maximize a submodular set function. "
             "One oracle mode is facility location and another is weighted coverage.",
             "Select at most k items by binary selection to maximize their total additive value.",
             ["lp-ip-craft==0.44.0"]),
        )
        for family, feature, specialist, positive, negative, packages in examples:
            with self.subTest(feature=feature):
                result = classify({"statement": positive}, [], "")
                self.assertEqual(result["family"], family)
                self.assertIn(feature, result["features"])
                self.assertNotIn(feature, classify({"statement": negative}, [], "")["features"])
                plan = select(result, packages, 10)
                self.assertNotIn("descending-capacity", plan["floor"])
                match = next(row for row in plan["match_audit"] if row["id"] == specialist)
                self.assertIn(feature, match["unsupported_constraints"])
                self.assertEqual(match["status"], "blocked")

    def test_mentions_do_not_replace_the_named_problem(self):
        packages = ["highspy==1.16.1", "lp-ip-craft==0.44.0"]
        knapsack = "Knapsack problem: select a subset of at most k items with weights within the capacity. "
        voyages = "Inventory at each port must meet demand in every period for all vessels. Minimize holding costs. "
        project = ("Project scheduling with renewable resources of fixed capacity. Choose start times under precedence and "
                   "minimize the makespan. ")
        for family, feature, context, mentions in (
            ("knapsack", "submodular_selection", knapsack, (
                "Maximize the total value, a special case of a submodular function.",
                "Pairwise synergies give a non-submodular utility.",
                "The value is linear, not a submodular function.",
                "The value may not be a submodular function.",
                "It is a general, not necessarily submodular, objective.",
                "It is neither a monotone nor a submodular function.",
                "Unlike a submodular function, the value has complements.",
                "Compared with a submodular function, the value is simple.",
                "As opposed to a submodular function, the value is a plain sum.",
            )),
            ("inventory", "maritime_inventory_routing", voyages, (
                "Choose the quantities for the given voyage plans that are loaded or discharged.",
                "Select quantities shipped on the existing vessel routes, with loading or discharging at each port.",
                "Determine the load along each vessel route, to be loaded or discharged.",
                "Determine for each vessel route the cargo loaded and discharged.",
                "Determine the speed of each published vessel route. Cargo is loaded or discharged.",
                "Select berths along the sailing route where cargo is loaded or unloaded.",
                "All vessels sail planned voyage routes. Choose how much cargo is loaded and unloaded.",
                "Unlike maritime inventory routing, all routes are fixed.",
            )),
            ("scheduling", "resource_provisioning", project, (
                "In contrast to the resource investment problem, capacities are not decisions.",
                "Unlike the well-known resource investment problem, capacities are given.",
                "Unlike in the resource investment problem, capacities are given.",
                "The model differs from the well-known classical related resource investment problem.",
                "The resource investment problem is not considered here.",
                "The resource investment problem is a different model.",
                "This is not a resource availability cost problem.",
            )),
        ):
            for mention in mentions:
                with self.subTest(mention=mention):
                    result = classify({"statement": context + mention}, [], "")
                    self.assertEqual((result["family"], result["confidence"]), (family, "medium"))
                    self.assertNotIn(feature, result["features"])
                    plan = select(result, packages, 10)
                    offered = [option["id"] for option in (plan["primary"], *plan["alternatives"])]
                    self.assertEqual("highs-linear-model" in offered, family != "scheduling")

    def test_submodular_value_leaves_other_structures_in_place(self):
        value = " Choose a subset of at most k {}. Its value is a submodular set function."
        for statement, family in (
            ("Schedule jobs on identical machines so that the makespan stays within the horizon." + value.format("jobs"), "scheduling"),
            ("Uncapacitated facility location: open facilities at candidate sites and assign customers to them. "
             "Each open facility has a fixed cost." + value.format("sites"), "facility_location"),
            ("Uncapacitated facility location: open at most k facilities. Costs are given. Choose a subset of the sites. "
             "The objective is a submodular set function of the open sites.", "facility_location"),
            ("One mode is facility location and another is weighted coverage." + value.format("items"), "knapsack"),
        ):
            with self.subTest(statement=statement):
                task = {"statement": statement, "objective": "maximize"}
                result = classify(task, [], "")
                self.assertEqual((result["family"], result["confidence"]), (family, "medium"))
                self.assertIn("submodular_selection", result["features"])
                minimized = classify(task | {"objective": "minimize"}, [], "")
                self.assertNotIn("submodular_selection", minimized["features"])
                self.assertNotIn("submodular", json.dumps(minimized["evidence"]))
        single_clue = ("Select a subset of at most k sensors to maximize a submodular function. Each sensor covers parts of "
                       "the routes used by vehicles.")
        result = classify({"statement": single_clue}, [], "")
        self.assertEqual((result["family"], result["confidence"]), ("knapsack", "medium"))

    def test_qualified_names_still_count(self):
        choice = " Select a subset of at most k items."
        project = " Schedule the project activities under precedence."
        ports = " Ports hold stocks."
        for text, feature in (
            ("Maximize a non-monotone submodular set function." + choice, "submodular_selection"),
            ("Maximize a non-negative submodular function." + choice, "submodular_selection"),
            ("Maximize a monotone non-decreasing submodular function." + choice, "submodular_selection"),
            ("Maximize a not necessarily monotone submodular function." + choice, "submodular_selection"),
            ("The submodular function is not necessarily monotone." + choice, "submodular_selection"),
            ("This model is a special case of submodular maximization." + choice, "submodular_selection"),
            ("Rather than additive, the submodular function rewards diversity." + choice, "submodular_selection"),
            ("Unlike RCPSP, the resource investment problem treats capacities as decisions." + project, "resource_provisioning"),
            ("The resource investment problem is not easy." + project, "resource_provisioning"),
            ("We study the case of maritime inventory routing with one product." + ports, "maritime_inventory_routing"),
            ("Determine optimal vessel routes. Inventory at each port is limited. Cargo is loaded and discharged.",
             "maritime_inventory_routing"),
            ("Choose the best sequence of ports for each ship. Port stocks are limited. Cargo is loaded and discharged.",
             "maritime_inventory_routing"),
        ):
            with self.subTest(text=text):
                self.assertIn(feature, classify({"statement": text}, [], "")["features"])

    def test_each_new_structure_needs_all_of_its_parts(self):
        complete = {
            "resource_provisioning": ("Activities use renewable resources. ", "Precedence relations hold. ", "Choose start times. ",
                                      "Minimize resource provision costs. ", "Choose provision levels. "),
            "submodular_selection": ("Maximize a submodular set function. ", "Choose a subset. ", "There is a cardinality limit. "),
            "maritime_inventory_routing": ("Vessels sail between terminals. ", "Port inventory stays within bounds. ",
                                           "Determine the sequence of ports. ", "Cargo is loaded and discharged. "),
        }
        for feature, parts in complete.items():
            self.assertIn(feature, classify({"statement": "".join(parts)}, [], "")["features"])
            for part in parts:
                with self.subTest(feature=feature, missing=part):
                    rest = "".join(text for text in parts if text != part)
                    self.assertNotIn(feature, classify({"statement": rest}, [], "")["features"])

    def test_provisioning_tariff_counts_once(self):
        statement = ("Choose start times for activities subject to precedence. Select the capacities to install for "
                     "renewable resources. Minimize resource investment costs.")
        result = classify({"statement": statement, "input_schema": "Resource investment costs per resource."}, [], "")
        self.assertEqual([row["signal"] for row in result["evidence"] if "provisioning" in row["signal"] or "tariff" in row["signal"]],
                         ["priced renewable resource provisioning"])

    def test_named_problems(self):
        for text, family, feature in (
            ("Resource investment problem. Activities have durations and precedence relations. Every unit of a resource has "
             "a price. Minimize the total resource cost within the deadline.", "scheduling", "resource_provisioning"),
            ("Resource availability cost problem: schedule the activities under precedence constraints before the due date.",
             "scheduling", "resource_provisioning"),
            ("Maritime inventory routing: tankers move a product between supply terminals and demand terminals.",
             "inventory", "maritime_inventory_routing"),
            ("Maritime inventory routing: decide which ships sail between which ports and how much they load. Stock levels at "
             "each port stay within bounds in every period.", "inventory", "maritime_inventory_routing"),
            ("Maximize a monotone submodular function over subsets of sensors, choosing at most k sensors.",
             "knapsack", "submodular_selection"),
        ):
            with self.subTest(text=text):
                result = classify({"statement": text}, [], "")
                self.assertEqual((result["family"], result["confidence"]), (family, "medium"))
                self.assertIn(feature, result["features"])

    def test_cardinality_oracle_paraphrase(self):
        task = {"statement": "Choose a subset of up to k elements of a ground set to maximize "
                             "a monotone submodular objective."}
        self.assertIn("submodular_selection", classify(task, [], "")["features"])

    def test_decision_variable_vs_network_data(self):
        task = {"statement": "Origins, destinations and commodity flows on capacitated arcs. "
                             "Precomputed shortest paths. Open charging stations at candidate sites.",
                "output_schema": "The chosen stations and total traffic served."}
        evidence = {"arcs": [], "commodities": [], "paths": [], "origins": [], "destinations": []}
        task["input_schema"] = evidence
        self.assertEqual(classify(task, [evidence], "")["family"], "facility_location")
        order = {"statement": "Schedule orders with release dates and due dates using overtime."}
        self.assertEqual(classify(order, [], "")["family"], "scheduling")

    def test_covers_families(self):
        examples = {
            "routing": ("Return a tour from the depot that visits the stops with minimum travel time.",
                        {"depot": 0, "travel_times": [[0, 4], [4, 0]]}),
            "scheduling": ("Schedule jobs on parallel machines to minimize makespan.",
                           {"machines": 2, "job_durations": [5, 1]}),
            "network_flow": ("Route as much network flow as possible from the source to the sink.",
                             {"source_node": 0, "sink": 4, "arcs": [{"capacity": 5}]}),
            "facility_location": ("Open facilities to serve customer demands with minimum fixed and shipping costs.",
                                  {"facilities": [{"opening_cost": 5}], "customers": [10]}),
            "exact_cover": ("Choose sets to cover each element exactly once.",
                            {"subsets": [[0, 2], [1]], "elements": [0, 1, 2]}),
            "assignment": ("Find a one-to-one assignment of workers to jobs at minimum cost.",
                           {"costs": [[9, 3], [2, 5]]}),
            "packing": ("Fit all pieces into the fewest bins, keeping each bin within capacity.",
                        {"piece_sizes": [3, 2], "bin_capacity": 5}),
            "knapsack": ("Choose items with the greatest total value and total weight within the capacity.",
                         {"weights": [3, 2], "values": [5, 8], "capacity": 4}),
            "graph": ("Return a minimum spanning tree of the undirected graph.",
                      {"vertices": [0, 1], "edges": [[0, 1]]}),
            "inventory": ("Plan replenishment orders over periods under demand and inventory holding costs.",
                          {"period_demand": [8, 4], "stock": 5, "holding_cost": 4}),
            "linear": ("Solve a linear program with continuous variables and bounded constraints.",
                       {"constraint_matrix": [[1, 3]], "bounds": [[0, 2], [0, 4]]}),
            "integer": ("Find a mixed-integer solution to the linear program.",
                        {"constraint_matrix": [[1, 4]], "variable_types": ["B", "I"]}),
        }
        for family, (statement, data) in examples.items():
            with self.subTest(family=family):
                profile = classify({"statement": statement}, [data], "")
                self.assertEqual(profile["family"], family)
                self.assertIn(profile["confidence"], {"medium", "high"})

    def test_scheduling_decisions_expressed_as_assignments(self):
        cases = (
            ({"statement": "Assign each task to exactly one of five workstations arranged in series. "
                           "Respect task precedence and the common cycle time. Minimize idle time.",
              "output_schema": "For each task, report the assigned workstation and the assignment costs."},
             {"tasks": [{"duration": 2, "predecessors": []}], "cycle_time": 5},
             "serial station workloads", {"station_idle_objective"}),
            ({"statement": "Assign each patient to exactly one operating room across several hospitals. "
                           "When durations are realized, decide which surgeries to cancel in each scenario. "
                           "Scenarios carry unequal probabilities.",
              "output_schema": "Report the hospital and room assignment costs and the cancellations by scenario."},
             {"hospitals": [{"operating_rooms": [{}]}], "scenarios": [{"probability": 0.6}]},
             "surgical scheduling recourse", {"shared_room_openings"}),
        )
        for task, instance, signal, specialist_only in cases:
            with self.subTest(signal=signal):
                profile = classify(task, [instance], "")
                self.assertEqual(profile["family"], "scheduling")
                self.assertTrue(any(row["signal"] == signal for row in profile["evidence"]))
                self.assertTrue(specialist_only.isdisjoint(profile["features"]))

    def test_line_and_surgery_signals_need_their_terms(self):
        def signals(statement):
            return {row["signal"] for row in classify({"statement": statement}, [], "")["evidence"]}
        self.assertIn("named line balancing model", signals("A small assembly line balancing problem."))
        line = "Tasks of an assembly line are given to stations within the cycle time. {}"
        self.assertIn("serial station workloads", signals(line.format("Precedence holds.")))
        self.assertNotIn("serial station workloads", signals(line.format("There is no idle time.")))
        surgery = "Patients get operating rooms. The duration depends on the scenario. {}"
        self.assertIn("surgical scheduling recourse", signals(surgery.format("Cases can be cancelled later.")))
        self.assertNotIn("surgical scheduling recourse", signals(surgery.format("The plan never changes.")))
        # A cycle time alone is no line.
        profile = classify({"statement": "Schedule jobs on one machine with a common cycle time. Processing times are "
                                         "given. Minimize the makespan."}, [], "")
        self.assertEqual(profile["family"], "scheduling")
        self.assertNotIn("fixed_cycle_time", profile["features"])
        # "In order to" gives a purpose and no order.
        profile = classify({"statement": "Schedule charging jobs with processing times on a fixed number of stations in "
                                         "order to meet all due dates."}, [], "")
        self.assertEqual(profile["family"], "scheduling")
        self.assertIn("fixed_station_count", profile["features"])
        self.assertNotIn("ordered_stations", profile["features"])

    def test_station_and_cycle_wording_keeps_other_scheduling_models(self):
        for statement, model in (
                ("Flexible job shop. Each operation may run on any of its eligible machines. Processing times are "
                 "integers. Minimize the makespan. {}", "flexible-job-shop"),
                ("Job shop scheduling with integer processing times in a fixed order. Minimize total weighted "
                 "tardiness. {}", "fixed-job-shop"),
                ("Permutation flow shop. Processing times are integers. Minimize the makespan. {}",
                 "permutation-flow-shop"),
                ("Schedule jobs on identical parallel machines to minimize total weighted completion time. Processing "
                 "times are integers. {}", "parallel-completion")):
            for addition in ("", "Machines are grouped at stations in order to shorten transport.",
                             "All jobs visit the stations in order.", "Jobs pass the stations in sequence.",
                             "Jobs visit the stations in order. The plant repeats its plan with a given cycle time.",
                             "Jobs visit the stations in order. Report the machine idle time.",
                             "There is a fixed number of work stations arranged in series on an assembly line floor.",
                             "The plant repeats its plan with a given cycle time."):
                with self.subTest(model=model, addition=addition):
                    profile = classify({"statement": statement.format(addition)}, [], "")
                    plan = select(profile, ["ortools==9.15.6755", "scheduling-craft==0.5.0"], 60)
                    self.assertIn(model, {row["id"] for row in (plan["primary"], *plan["alternatives"])})

    def test_station_and_hospital_assignment_without_scheduling_structure(self):
        statements = (
            "Find a one-to-one assignment of workers to workstations arranged in series. Minimize travel costs.",
            "Find a one-to-one assignment of staff to operating rooms across hospitals. "
            "Staff availability is given for different scenarios. There are no cancellations.",
            "Assign one worker to each of the stations of an assembly line. Every worker takes all tasks of the "
            "station. The cycle time is given. Minimize the total cost of the one-to-one assignment, ignoring idle time.",
        )
        for statement in statements:
            with self.subTest(statement=statement):
                profile = classify({"statement": statement}, [{"cost_matrix": [[2, 4], [4, 2]]}], "")
                self.assertEqual(profile["family"], "assignment")

    def test_fixed_line_idle_objective_and_specialist_guards(self):
        statement = ("Assign each task to a fixed number of workstations arranged in series. "
                     "The fixed cycle time caps each station's workload. Respect precedence and minimize "
                     "the worst-case station idle time.")
        data = {"workstations": [{"capacity": 10}], "tasks": [{"duration": 2}], "cycle_time": 10}

        def line_profile(text):
            return classify({"statement": text, "objective": "minimize"}, [data], "")

        def line_audit(profile):
            plan = select(profile, ["scheduling-craft==0.2.0"], 10)
            return next(row for row in plan["match_audit"] if row["id"] == "line-balance")

        profile = line_profile(statement)
        self.assertTrue({"ordered_stations", "fixed_station_count", "fixed_cycle_time", "precedence",
                         "station_idle_objective"}.issubset(profile["features"]))
        self.assertNotIn("robust", profile["features"])
        self.assertEqual(line_audit(profile)["blockers"], [])

        for text in ("Assign each task to one of a fixed number of stations on the assembly line. Stations share a common "
                     "cycle time. Respect precedence. Minimize the largest station idle time.",
                     "There is a fixed number of work stations arranged in series. The cycle time is fixed. Respect the "
                     "precedence graph of the tasks and minimize the worst-case idle time across stations."):
            with self.subTest(text=text):
                self.assertEqual(line_audit(line_profile(text))["blockers"], [])

        uncertain = line_profile(statement + " Task processing times vary across scenarios.")
        self.assertIn("robust", uncertain["features"])
        self.assertIn("robust", line_audit(uncertain)["unsupported_constraints"])
        for addition in ("Task times lie in intervals, and at most three tasks take their longest duration.",
                         "Each task time may increase by up to 20 percent.",
                         "Only a lower and an upper value are given for each task.",
                         "Task times deviate from their nominal values under a budget of Gamma.",
                         "Task times vary between two values.",
                         "The duration of a task is only estimated and may turn out longer than planned.",
                         "How long a task takes depends on the station.", "A matrix gives the time per task and station.",
                         "Each operator has an efficiency factor.", "Task times have a mean and a variance.",
                         "The cycle time must be met with 95 percent probability.",
                         "Optimistic, likely and pessimistic times are listed.", "Some stations are shut in part of the cycle.",
                         "Up to two identical parallel stations may be opened at any position.",
                         "Task times lie in intervals.", "Only nominal task times are given.",
                         "Maintenance calendars reduce the available time of some stations."):
            with self.subTest(addition=addition):
                for text in (statement, statement.replace("worst-case", "largest")):
                    profile = line_profile(f"{text} {addition}")
                    self.assertIn("irregular_station_times", line_audit(profile)["unsupported_constraints"])
        for addition in ("Tasks are numbered in the range 1 to 200.", "Report the line efficiency.",
                         "Calendar weeks play no role.", "Report a nominal objective.", "Count the tasks per station."):
            with self.subTest(addition=addition):
                self.assertEqual(line_audit(line_profile(f"{statement} {addition}"))["blockers"], [])
        explicit = line_profile(statement + " A robust model accounts for uncertain task times.")
        self.assertIn("robust", explicit["features"])

        changeovers = line_profile(statement + " Include sequence-dependent setup times.")
        self.assertIn("setup_times", line_audit(changeovers)["unsupported_constraints"])
        variable = line_profile(statement.replace("The fixed cycle time", "A decision-dependent cycle time"))
        self.assertIn("station_idle_objective", line_audit(variable)["missing_features"])

    def test_renaming_ignores_provenance_and_reference_data(self):
        original = {
            "slug": "sample",
            "source": "source note",
            "checker": "local.py",
            "statement": "Serve each customer on a depot route using one fleet of identical vehicles.",
            "input_schema": {"properties": {"depot": {}, "routes": {}, "vehicleCapacity": {}}},
            "output_schema": {"description": "Routes by vehicle."},
        }
        instances = [{"depot": 0, "vehicleCapacity": 6}, {"routes": [[0, 1, 0]], "depot": 0}]
        checker = 'assert len(solution["routes"]) <= len(instance["vehicles"])'
        profile = classify(original, instances, checker)
        renamed = dict(original, slug="bin-packing", source="solve a knapsack", checker="integer_program.py",
                       references={"graph": {"label": "graph coloring"}})
        rewritten = [{**case, "metadata": {"knapsack": "assignment"}} for case in reversed(instances)]
        new_checker = '# This external filename says linear programming.py\n"packing"\n' + checker
        self.assertEqual(classify(renamed, rewritten, new_checker), profile)
        self.assertEqual(json.loads(json.dumps(profile)), profile)
        self.assertEqual(profile["family"], "routing")
        self.assertEqual(profile["confidence"], "high")
        self.assertEqual({row["source"] for row in profile["evidence"]},
                         {"statement", "input_schema", "output_schema", "instances", "checker"})

    def test_unknown_and_ambiguous_are_low_confidence(self):
        unknown = classify({"statement": "Minimize cost under the capacity limit."},
                           [{"capacity": 6, "cost": 3, "label": "bin packing"}], "import knapsack")
        self.assertEqual((unknown["family"], unknown["confidence"]), ("unknown", "low"))
        unclear = classify({"statement": "Compare graph coloring and bin packing."}, [], "bad Python (")
        self.assertEqual(unclear["confidence"], "low")
        self.assertEqual({unclear["family"], *(item["family"] for item in unclear["alternatives"])},
                         {"graph", "packing"})

    def test_route_features_are_explicit(self):
        task = {
            "statement": "Use a fixed fleet of identical vehicles with symmetric distances and a single depot. "
                         "Enforce precedence between pickups and deliveries and respect maximum ride time. "
                         "The instance has no open routes.",
            "output_schema": "Routes by vehicle, with an earliest and latest service time for each stop.",
        }
        profile = classify(task, [{"earliestTime": [2], "latestTime": [6], "required_edges": False}], "")
        self.assertTrue({"fixed_fleet", "homogeneous_fleet", "symmetric_costs", "single_depot", "precedence",
                         "pickup_delivery", "ride_time", "time_windows"}.issubset(profile["features"]))
        self.assertTrue({"open_routes", "required_edges", "heterogeneous_fleet"}.isdisjoint(profile["features"]))
        self.assertEqual(profile["features"], sorted(set(profile["features"])))

    def test_separates_generic_variables_from_domain(self):
        profile = classify({"statement": "This mixed-integer program will open facilities to satisfy demand. "
                                         "Use the worst case across scenarios and then probability-weighted costs. "
                                         "Choose binary variables for open facilities and continuous shipments."}, [], "")
        self.assertEqual(profile["family"], "facility_location")
        self.assertEqual(profile["alternatives"][0]["family"], "integer")
        self.assertTrue({"integer", "divisible", "scenarios", "robust", "stochastic"}.issubset(profile["features"]))

    def test_incidental_quantities_are_not_constraints(self):
        profile = classify({"statement": "A depot tour connects the report collections and deliveries."},
                           [{"depot": 0, "fleet_type": "standard"}],
                           'expected_value = 3\nvehicle_type = route["vehicle_type"]')
        self.assertTrue({"stochastic", "heterogeneous_fleet", "pickup_delivery"}.isdisjoint(profile["features"]))
        with_scenarios = classify({}, [{"scenarios": [{"probability": 1}]}], "")
        self.assertIn("stochastic", with_scenarios["features"])

    def test_capacity_weight_and_reported_value_are_not_item_selection(self):
        examples = (
            ("Minimize total cost over commodity flows on capacitated arcs. Each scenario has a weight.",
             "network_flow"),
            ("Schedule operations with planned start times in rooms. Stay within ward capacity and "
             "minimize losses weighted by scenario.", "scheduling"),
            ("Schedule batches of metal parts in furnaces. Each batch has a duration, and the same furnaces "
             "serve both passes. Limit capacity and charge a weight times each late minute.", "scheduling"),
        )
        for statement, family in examples:
            with self.subTest(family=family, statement=statement):
                task = {"statement": statement + " Return the objective_value.",
                        "output_schema": "Include the objective value and an array of summary items selected for reporting."}
                data = [{"capacity": 4, "priority_weight": 2, "objectiveValue": 17}]
                checker = 'assert solution["objective_value"] == weight * capacity + expected_value'
                profile = classify(task, data, checker)
                self.assertEqual(profile["family"], family)
                self.assertNotIn("knapsack", profile["scores"])
                if "furnaces" in statement:
                    self.assertTrue({"batch_processing", "reentrant_processing"}.issubset(profile["features"]))

    def test_item_selection_corroborates_capacity_data(self):
        data = [{"weights": [3, 2], "values": [5, 8], "capacity": 4}]
        profile = classify({"statement": "Select a subset of items with the largest total value "
                                         "whose combined weight fits the capacity."}, data, "")
        self.assertEqual((profile["family"], profile["confidence"]), ("knapsack", "high"))
        score_only = [{"weights": [3, 2], "objective_value": 8, "capacity": 4}]
        profile = classify({"statement": "Select items subject to rules. Return the objective value."},
                           score_only, 'assert expected_value == sum(weights) * capacity')
        self.assertFalse(any(row["signal"] == "value under weight limit" for row in profile["evidence"]))

    def test_a_choice_among_other_things_is_a_knapsack_too(self):
        for statement in (
                "Choose which projects to fund. Each project has a weight and a profit within the capacity.",
                "Select a subset of projects within the weight budget and maximize the total reward.",
                "Accept or reject orders. Every order has a size and a profit, and the capacity is limited.",
                "Load cargo pieces on an aircraft. Each has a weight and a value. The weight limit must hold.",
                "Choose exactly one option from each class. Options have weights and profits within a capacity.",
                "Extract blocks. Each block has a profit and a weight. The capacity limits every period.",
                "There are n items with weights and values and a capacity. Maximize the value of the chosen subset.",
                "Decide for every item whether it is taken. Item weights respect the capacity. Maximize value.",
                "Assign items to knapsacks with capacities. Each item has a weight and a profit.",
                "Several knapsacks have capacities, weights and profits.",
                "Each item has a value and a weight. Find the best subset that fits the capacity.",
                "Every piece of equipment has a weight and a usefulness value. The capacity of the bag is given.",
                "Items are described by weight, value and category. The capacity is given.",
                "Given are weights and values for n entries and a capacity. Return the entries you take."):
            with self.subTest(statement=statement):
                profile = classify({"statement": statement}, [], "")
                self.assertEqual((profile["family"], profile["confidence"]), ("knapsack", "medium"))
        # The choice alone, without a weight, a value and a capacity, adds no knapsack evidence.
        for statement in ("Accept bids with values so that every item is sold at most once.",
                          "Select products. Each product has a profit."):
            self.assertNotIn("knapsack", classify({"statement": statement}, [], "")["scores"], statement)

    def test_schemas_can_name_the_choice_too(self):
        statement = {"statement": "Maximize the total value subject to the weight capacity."}
        self.assertEqual(classify(statement, [], "")["family"], "unknown")
        for more in ({"output_schema": "The list of selected items."},
                     {"input_schema": '{"items": [{"weight": "integer", "value": "integer"}], "capacity": "integer"}'}):
            self.assertEqual(classify(statement | more, [], "")["family"], "knapsack", more)
        self.assertEqual(classify(statement, [{"items": [{"size": 3, "profit": 4}]}], "")["family"], "knapsack")
        # Parallel arrays also occur in scheduling data. A weight and a value of different records say nothing.
        for data in ({"weights": [3], "values": [4]}, {"items": [{"weight": 3}], "orders": [{"value": 4}]},
                     {"item": {"weight": 3, "value": 4}}, {"jobs": [{"size": 3, "value": 4}]}):
            self.assertEqual(classify(statement, [data], "")["family"], "unknown", data)

    def test_neighbouring_problems_keep_their_family(self):
        for statement, family, absent in (
                ("General lot sizing and scheduling problem. Several products are made on parallel machines with setup "
                 "times and holding costs of inventory. Demand must be met.", "inventory", "timed batch processing"),
                ("Cut lots from stock rolls on a slitting machine. The start of each roll is trimmed.", "unknown",
                 "timed batch processing"),
                ("Multistage stochastic inventory: a policy orders stock. Demand scenarios with the same observed "
                 "history must agree on the next decision after each observation. Holding costs and backorders apply.",
                 "inventory", "decisions conditioned on observations"),
                ("Find a shortest tour over all cities. Subtours are vertex disjoint cycles and not allowed. Arcs form "
                 "a path with travel distances.", "routing", "disjoint cycles and chains"),
                ("Decide the size of each production lot for every week. Stock left over costs money, machines offer "
                 "limited processing time and demand must be met from inventory.", "inventory", "timed batch processing"),
                ("Distribute each mini batch of training samples over several machines. The processing times differ.",
                 "unknown", "timed batch processing"),
                ("Each job on the single press has a size and a value lost per hour of delay. The buffer has a limited "
                 "capacity. Decide in which order the products are made.", "unknown", "value under weight limit"),
                ("Every shipment has a weight and a value. The van has a capacity. Deliver the shipments in whatever "
                 "order you choose.", "unknown", "value under weight limit"),
                ("Choose which forest roads to construct. Trucks haul freight and may only traverse constructed roads.",
                 "unknown", "freight movements on roads"),
                ("A treasurer links accounts so that cash flows keep each balance nonnegative.", "unknown",
                 "commodities on arcs")):
            with self.subTest(statement=statement):
                profile = classify({"statement": statement}, [], "")
                self.assertEqual(profile["family"], family, profile["evidence"])
                self.assertNotIn(absent, {row["signal"] for row in profile["evidence"]})

    def test_other_item_decisions_and_singular_batch(self):
        for phrase in ("Pick items", "Decide which items to pack", "Take some items"):
            task = {"statement": phrase + " with maximum total profit within the weight limit."}
            self.assertEqual(classify(task, [], "")["family"], "knapsack")
        task = {"statement": "Schedule each batch with its own start time on a reactor."}
        self.assertEqual(classify(task, [], "")["family"], "scheduling")

    def test_freight_with_transfer_hubs_and_half_open_road_intervals(self):
        profile = classify({"statement": "Deliver shipments by truck over directed roads. Each truck "
                                         "departure reserves a half-open traversal interval. Some roads "
                                         "have closures. Cargo can change trucks at a transfer hub."}, [], "")
        self.assertEqual(profile["family"], "routing")
        self.assertNotIn("facility_location", profile["scores"])
        self.assertIn("time_dependent_travel", profile["features"])

    def test_scheduled_activities_with_data_storage(self):
        profile = classify({"statement": "Sort each spacecraft's activities by start time. Transmit some "
                                         "buffered data at contact completion. Data produced by each "
                                         "image must fit available storage."}, [], "")
        self.assertEqual(profile["family"], "scheduling")
        self.assertIn("buffered_activities", profile["features"])

    def test_additional_inventory_facility_and_scheduling_language(self):
        cases = {
            "Set an order-up-to level for the retail store for every product.": "inventory",
            "Establish hubs at selected candidate sites and allocate terminals to hubs.": "facility_location",
            "Install refueling stations at candidate sites for the freight corridor.": "facility_location",
            "Match technicians to work periods to meet demand while respecting availability.": "scheduling",
            "Choose among the supplied driver duties to staff the service.": "scheduling",
            "Schedule lots in furnaces of limited capacity.": "scheduling",
        }
        for statement, family in cases.items():
            with self.subTest(statement=statement):
                self.assertEqual(classify({"statement": statement}, [], "")["family"], family)

    def test_set_covering_and_exact_cover_are_distinct(self):
        covering = classify({"statement": "Choose subsets to cover every element at least once."}, [], "")
        self.assertEqual(covering["family"], "integer")
        self.assertIn("set_covering", covering["features"])
        partition = classify({"statement": "Select supplied driver duties to cover each trip exactly once."}, [], "")
        self.assertEqual(partition["family"], "exact_cover")
        self.assertNotIn("set_covering", partition["features"])

    def test_separate_pickups_and_unlimited_fleet_require_positive_evidence(self):
        separate = classify({"statement": "Use an unlimited number of depot-to-depot routes. Each delivery and pickup "
                                          "is indivisible, must be handled exactly once, and can use separate vehicles."}, [], "")
        paired = classify({"statement": "Use different vehicles on the depot routes. Each pickup and delivery "
                                        "must be handled by the same vehicle."}, [], "")
        distinctive = {"separate_pickup_delivery", "unlimited_fleet"}
        self.assertTrue(distinctive.issubset(separate["features"]))
        self.assertTrue(distinctive.isdisjoint(paired["features"]))
        self.assertIn("pickup_delivery", paired["features"])


    def test_unrestricted_machine_choice_is_not_eligibility(self):
        unrestricted = classify({"statement": "Jobs are assigned to parallel machines with machine-dependent "
                                              "processing times; each job may run on any of the machines."}, [], "")
        self.assertNotIn("machine_eligibility", unrestricted["features"])
        flexible = classify({"statement": "Flexible job shop scheduling to minimize makespan; operations have "
                                          "alternative machines."}, [], "")
        self.assertIn("machine_eligibility", flexible["features"])

    def test_specialized_structures(self):
        cases = [
            ("routing", "Design vehicle routes from one depot. Enforce robust vehicle capacity with an "
             "uncertainty budget for customer demand and demand scenarios.", {},
             {"robust_capacity", "budgeted_uncertainty", "demand_scenarios"}),
            ("scheduling", "Assign jobs to identical parallel machines to minimize weighted completion times.", {},
             {"parallel_machines", "weighted_completion"}),
            ("scheduling", "Project scheduling with renewable resources and precedence between activities.",
             {"activityModes": [], "resourceCalendar": []},
             {"project_scheduling", "renewable_resources", "multimode", "resource_calendar"}),
            ("scheduling", "Assign workers to shifts to meet shift coverage requirements.", {}, {"shift_roster"}),
            ("scheduling", "Nurse rostering assigns nurses to shifts to meet shift demands.", {}, {"nurse_roster"}),
            ("knapsack", "Select a subset of items in a knapsack with profits and capacity. Use binary variables "
             "and add pairwise bonuses to the objective.", {"conflict_pairs": []},
             {"binary_selection", "binary", "quadratic", "conflicts"}),
            ("graph", "Find a maximum weight clique.", {}, {"clique"}),
            ("graph", "Find a maximum weight independent set.", {}, {"independent_set"}),
            ("packing", "Fit all items into the fewest bins with fixed bin capacity.", {}, {"bin_packing"}),
            ("packing", "Solve set packing by selecting pairwise disjoint sets.", {}, {"set_packing"}),
            ("assignment", "Solve a generalized assignment with per-worker capacities.", {}, {"generalized_assignment"}),
            ("exact_cover", "Select supplied driver duties to cover each trip exactly once.", {},
             {"duty_partition", "exact_partition"}),
            ("facility_location", "Open facilities in a two-stage stochastic model with continuous recourse.", {},
             {"two_stage", "continuous_recourse"}),
            ("linear", "Solve a sequence of related linear programs with the same constraint matrix.", {},
             {"repeated_lp"}),
        ]
        for family, statement, data, features in cases:
            with self.subTest(statement=statement):
                profile = classify({"statement": statement}, [data], "")
                self.assertEqual(profile["family"], family)
                self.assertTrue(features.issubset(profile["features"]), profile)

    def test_shared_openings_with_explicit_continuous_scenario_output(self):
        task = {
            "statement": "Use a shared set of open facilities across all scenarios. "
                         "Minimize fixed costs plus probability-weighted shipping costs.",
            "output_schema": "Binary numbers for open facilities, continuous shipments by scenario.",
        }
        features = {"two_stage", "continuous_recourse"}
        profile = classify(task, [], "")
        self.assertEqual(profile["family"], "facility_location")
        self.assertTrue(features.issubset(profile["features"]))
        del task["output_schema"]
        self.assertTrue(features.isdisjoint(classify(task, [], "")["features"]))

    def test_graph_colouring_and_variants(self):
        output = {"type": "object", "properties": {"colors": {
            "type": "array", "items": {"type": "integer"}, "description": "Color index of each vertex."}}}
        instance = {"num_vertices": 5, "edges": [[0, 1], [1, 2], [2, 3], [3, 4], [4, 0]]}
        pure = (
            "Graph coloring: assign a color to every vertex so that adjacent vertices receive different colors. "
            "Minimize the number of colors used.",
            "Find a proper vertex coloring of the graph that uses as few colors as possible.",
            "Color each vertex such that no two adjacent vertices share the same color. "
            "The objective is to minimize the number of distinct colors.",
            "Vertex colouring problem: the two endpoints of every edge must receive different colours. "
            "Minimise the number of colours.",
            "Minimum graph coloring of a conflict graph whose vertices are exams. Use the fewest colors.",
        )
        for statement in pure:
            with self.subTest(statement=statement):
                full = classify({"statement": statement, "output_schema": output}, [instance], "")
                self.assertEqual((full["family"], full["confidence"]), ("graph", "high"))
                self.assertIn("graph_coloring", full["features"])
                self.assertNotIn("colouring_variant", full["features"])
                alone = classify({"statement": statement}, [], "")
                self.assertEqual((alone["family"], alone["confidence"]), ("graph", "medium"))
                self.assertIn("graph_coloring", alone["features"])
        variants = (
            "Selective graph coloring: the vertices are partitioned into clusters. Choose exactly one vertex from "
            "each cluster and color the chosen vertices. Minimize the number of colors.",
            "Partition coloring: select one vertex per partition and minimize the number of colors.",
            "Weighted vertex coloring: the weight of a color class is its largest vertex weight. "
            "Minimize the sum of the color class weights.",
            "Each vertex has a weight. Color the graph so that adjacent vertices receive different colors. "
            "Minimize the number of colors.",
            "Minimum sum coloring: find a proper coloring minimizing the sum of the colors.",
            "Bandwidth coloring: colors of adjacent vertices must differ by at least the edge distance.",
            "Equitable graph coloring: the sizes of the color classes differ by at most one. "
            "Minimize the number of colors.",
            "List coloring: each vertex has a list of allowed colors. Minimize the number of colors used.",
            "Edge coloring: edges sharing an endpoint get different colors. Minimize the number of colors.",
            "Extend the precoloring to a proper vertex coloring with the fewest colors.",
            "Given k colors, color the vertices of the graph to minimize the number of monochromatic edges.",
        )
        for statement in variants:
            with self.subTest(statement=statement):
                features = classify({"statement": statement, "output_schema": output}, [instance], "")["features"]
                self.assertIn("colouring_variant", features)
        unrelated = (
            "Find a maximum weight clique in the graph.",
            "Find a shortest path through the graph. Edges are colored for display only.",
            "Assign jobs to machines to minimize makespan. No graph coloring is involved.",
            "Graph coloring is not required. Minimize the number of colors used for display.",
        )
        for statement in unrelated:
            with self.subTest(statement=statement):
                self.assertNotIn("graph_coloring", classify({"statement": statement}, [], "")["features"])
        # Review cases: wording that belongs to pure colouring, and variants without a named variant.
        reworded = (
            ("Colour the vertices so that no two adjacent vertices share a colour. Use the fewest colours possible.", ""),
            ("Vertices joined by an edge must get different colors. Minimize num_colors.", ""),
            ("Neighbouring nodes cannot have the same colour. Determine the chromatic number.", ""),
            ("Minimum vertex coloring. Output the coloring and num_colors.", ""),
            ("Vertex colouring problem: the vertices are partitioned into colour classes. Minimise the number of colours.", ""),
            ("Graph coloring: minimize the number of colors. A solution with monochromatic edges is infeasible.", ""),
            ("Graph coloring: minimize the number of colors used. The number of conflicts must be zero.", ""),
            ("Graph coloring: adjacent vertices receive different colors. Minimize the number of colors used.",
             "A list of colors, one integer per vertex."),
            ("Graph colouring: the available colours for each vertex are 0..n-1. Minimise the number of colours.", ""),
        )
        for statement, schema in reworded:
            with self.subTest(statement=statement, schema=schema):
                features = classify({"statement": statement, "output_schema": schema}, [], "")["features"]
                self.assertIn("graph_coloring", features)
                self.assertNotIn("colouring_variant", features)
        hidden_variants = (
            "Extend the pre-coloured vertices to a proper colouring with the fewest colours.",
            "Graph coloring with at most C vertices per color. Minimize the number of colors.",
            "Distance-2 vertex coloring: vertices at distance at most two get different colors. Minimize the number of colors.",
            "Acyclic graph coloring: every cycle uses at least three colors. Minimize the number of colors.",
            "Color the vertices of the hypergraph so that no hyperedge is monochromatic. Minimize the number of colors.",
            "Each vertex may only take admissible colors. Adjacent vertices get different colors. Minimize the number of colors.",
            "L(2,1) labelling: labels of adjacent vertices differing by at least two. Minimize the number of colors.",
            "Partition the vertices into cliques by colouring the complement graph. Minimize the number of colours.",
            "Graph coloring with vertex costs: colouring vertex i with colour c costs cost[i][c]. Minimize the number of colors.",
            "Graph colouring with k = 3 colours: minimise the number of edges whose endpoints receive the same colour.",
            "Achromatic number: find a complete proper colouring that uses the maximum number of colours.",
        )
        for statement in hidden_variants:
            with self.subTest(statement=statement):
                features = classify({"statement": statement}, [], "")["features"]
                self.assertIn("colouring_variant", features)
        edges_given = classify({"statement": "Minimum label spanning tree: a colouring of the graph edges is given. "
                                             "Find a spanning tree with the minimum number of colours."}, [], "")
        self.assertNotIn("graph_coloring", edges_given["features"])
        bound = classify({"statement": pure[0] + " A maximum clique gives a lower bound."}, [], "")
        self.assertTrue({"graph_coloring", "clique"}.issubset(bound["features"]))

    def test_structured_scheduling_evidence(self):
        statement = "Assign jobs to machines and minimize makespan."
        baseline = classify({"statement": statement}, [], "")
        self.assertEqual(baseline["confidence"], "medium")
        self.assertEqual(baseline["confidence_explanation"]["supporting_sources"], ["statement"])

        duration = {"type": "integer", "units": "minutes"}
        predecessors = {"type": "array", "items": {"type": "integer"}}
        tasks = {"type": "array", "items": {"type": "object",
                 "required": ["duration", "predecessors"],
                 "properties": {"duration": duration, "predecessors": predecessors}}}
        inputs = {"type": "object", "properties": {"tasks": tasks}}
        profile = classify({"statement": statement, "input_schema": json.dumps(inputs)}, [], "")
        self.assertEqual((profile["family"], profile["confidence"]), ("scheduling", "high"))
        explanation = profile["confidence_explanation"]
        self.assertEqual(explanation["supporting_sources"], ["input_schema", "statement"])
        self.assertEqual(explanation["failed_conditions"], [])
        relation, = [row for row in profile["evidence"] if "schema_fields" in row]
        self.assertEqual(relation["weight"], 9)
        self.assertEqual(relation["schema_fields"][0],
                         {"path": ["tasks", "[]", "duration"], "type": "integer",
                          "required": True, "units": "minutes"})

        output = {"properties": {"jobs": {"items": {"properties": {
            "startTime": {"type": "integer"}, "machineId": {"type": "integer"}}}}}}
        profile = classify({"statement": statement, "output_schema": output,
                            "output_json_schema": json.dumps(output)}, [], "")
        self.assertEqual(profile["confidence"], "high")
        self.assertEqual(profile["confidence_explanation"]["supporting_sources"], ["output_schema", "statement"])
        self.assertEqual(len([row for row in profile["evidence"] if "schema_fields" in row]), 1)

        for paired_input in (
            {"properties": {"jobs": {"items": {"properties": {
                "processingTimes": {"type": "object", "additionalProperties": duration},
                "assignedMachine": {"type": "integer"}}}}}},
            {"properties": {"projects": {"items": {"properties": {
                "modes": {"items": {"properties": {
                    "demands": {"type": "object", "additionalProperties": {"type": "integer"}}}}}}}},
                "resourceCapacities": {"type": "object", "additionalProperties": {"type": "integer"}}}},
        ):
            with self.subTest(paired_input=paired_input):
                profile = classify({"statement": statement, "input_schema": paired_input}, [], "")
                self.assertEqual(profile["confidence"], "high")

    def test_schema_definitions_keep_terms(self):
        # Generated JSON Schemas place nested objects under $defs and $ref.
        customer = {"type": "object", "properties": {
            "demand": {"type": "integer"}, "time window": {"type": "array", "items": {"type": "integer"}},
            "service time": {"type": "integer"}}}
        vehicle = {"type": "object", "properties": {"capacity": {"type": "integer"}}}
        inline = {"type": "object", "properties": {
            "vehicles": {"type": "array", "items": vehicle}, "customers": {"type": "array", "items": customer}}}
        referenced = {"$defs": {"Vehicle": vehicle, "Customer": customer}, "type": "object", "properties": {
            "vehicles": {"type": "array", "items": {"$ref": "#/$defs/Vehicle"}},
            "customers": {"type": "array", "items": {"$ref": "#/$defs/Customer"}}}}
        statement = "Plan delivery tours for a fleet. Minimize the total travel distance."
        expected = classify({"statement": statement, "input_schema": inline}, [], "")
        for schema in (referenced, json.dumps(referenced)):
            profile = classify({"statement": statement, "input_schema": schema}, [], "")
            self.assertEqual((profile["family"], profile["confidence"], profile["features"]),
                             (expected["family"], expected["confidence"], expected["features"]))
            self.assertIn("time_windows", profile["features"])

    def test_schema_near_misses_do_not_promote(self):
        statement = "Assign jobs to machines and minimize makespan."
        dur = {"type": "integer"}
        pred = {"type": "array", "items": {"type": "integer"}}
        separate = {"properties": {"tasks": {"items": {"anyOf": [
            {"properties": {"duration": dur}}, {"properties": {"predecessors": pred}}
        ]}}}}
        cyclic = {"properties": {}}
        cyclic["properties"]["tasks"] = {"items": cyclic}
        generic = {"properties": {"jobs": {"type": "array", "items": {"type": "integer"}},
                                   "startTime": dur, "machineId": dur}}
        examples = {"properties": {"tasks": {"items": {"type": "object",
            "examples": [{"duration": 3, "predecessors": [2]}], "description": statement}}}}
        negated = {"properties": {"tasks": {"items": {"properties": {
            "duration": dur, "predecessors": {**pred, "description": "Predecessors are not used."}}}}}}
        for schema in (separate, cyclic, generic, examples, negated, statement):
            for source in ("input_schema", "output_json_schema"):
                profile = classify({"statement": statement, source: schema}, [], "")
                self.assertEqual(profile["confidence"], "medium")
                self.assertFalse(any("schema_fields" in row for row in profile["evidence"]))

        valid = {"properties": {"tasks": {"items": {"properties": {"duration": dur, "predecessors": pred}}}}}
        profile = classify({"statement": statement, "input_schema": valid,
                            "output_schema": {"description": "Vehicle routing with tours by vehicle."}}, [], "")
        self.assertNotEqual(profile["confidence"], "high")
        self.assertEqual(profile["confidence_explanation"]["schema_conflicts"], ["routing"])
        self.assertIn("conflicting_schema_families", profile["confidence_explanation"]["failed_conditions"])

    def test_specialized_near_misses(self):
        cases = [
            ("Vehicle routes face uncertain travel times. These scenarios have no demand deviations.", {},
             {"travel_uncertainty"}, {"robust_capacity", "demand_scenarios", "budgeted_uncertainty"}),
            ("Vehicle routing with ellipsoidal uncertainty.", {}, {"unrecognized_uncertainty"},
             {"robust_capacity", "budgeted_uncertainty"}),
            ("Schedule jobs on parallel machines. Minimize total tardiness with machine downtime. "
             "Weighted completion times are not used.", {},
             {"parallel_machines", "machine_downtime", "unsupported_scheduling_objective"},
             {"weighted_completion", "makespan"}),
            ("The graph is annotated with shifts and scenarios for reference.", {},
             set(), {"shift_roster", "nurse_roster", "two_stage", "binary_selection", "clique"}),
            ("Rectangle packing requires dimensions, rotations and placements, with no conflicts.", {},
             {"geometric_packing"}, {"binary_selection", "conflicts"}),
            ("Use a two-stage stochastic model with integer recourse and without continuous recourse.", {},
             {"two_stage", "integer_recourse"}, {"continuous_recourse"}),
            ("Choose subsets to cover every element at least once.", {}, {"set_covering"}, {"exact_partition"}),
            ("Minimize the quadratic objective with continuous variables and nonlinear constraints.", {},
             {"quadratic", "nonlinear"}, {"binary", "binary_selection"}),
            ("The pickup and delivery must use the same vehicle. Customer demands may be split.", {},
             {"paired_pickup_delivery", "split_demands"}, {"separate_pickup_delivery"}),
        ]
        for statement, data, required, forbidden in cases:
            with self.subTest(statement=statement):
                profile = classify({"statement": statement}, [data],
                                   'budgeted_uncertainty = graph["nurse_roster"]')
                self.assertTrue(required.issubset(profile["features"]), profile)
                self.assertTrue(forbidden.isdisjoint(profile["features"]), profile)


if __name__ == "__main__":
    unittest.main()
