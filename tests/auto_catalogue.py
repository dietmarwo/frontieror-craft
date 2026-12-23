"""Run what the library catalogue says against the installed wheels of exactly its pins."""
import ast
import importlib
from importlib.metadata import version
import inspect
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import library_catalogue as library

PACKAGES = [*(f"{name}=={pin}" for name, pin in library.PINS.items()), "highspy==1", "ortools==1"]
ENTRIES = {entry["package"].partition("==")[0]: entry for entry in library.catalogue(PACKAGES)}
ROWS = [row for entry in ENTRIES.values() for row in entry["routines"]]


def find(path):
    """Resolve a dotted name whose first part is a package."""
    parts = path.split(".")
    for cut in range(len(parts), 0, -1):
        try:
            value = importlib.import_module(".".join(parts[:cut]))
        except ModuleNotFoundError:
            continue
        for name in parts[cut:]:
            value = getattr(value, name)
        return value
    raise ModuleNotFoundError(path)


def signature_calls(text):
    """Yield every dotted call of an entry, for example lp_ip_craft.PartitionLimits(...) as an argument."""
    for node in ast.walk(ast.parse(text, mode="eval")):
        if isinstance(node, ast.Call):
            yield ast.unparse(node.func), node


def facility():
    """Three sites, four customers with fractional demand: the optimum opens the last two sites and costs 30."""
    import lp_ip_craft as lp

    fixed, costs = [8, 7, 9], [[4, 3, 9, 6], [6, 5, 2, 7], [8, 6, 4, 3]]
    rows = [{3 + 4 * i + j: 1.0 for i in range(3)} for j in range(4)]
    rows += [{i: -3.0, **{3 + 4 * i + j: 1.0 for j in range(4)}} for i in range(3)]
    indptr, indices, values = [0], [], []
    for row in rows:
        indices += sorted(row)
        values += [row[k] for k in sorted(row)]
        indptr.append(len(indices))
    infinity = float("inf")
    model = lp.Model(objective=fixed + sum(costs, []), lower=[0] * 15, upper=[1] * 15, row_lower=[1] * 4 + [-infinity] * 3,
                     row_upper=[1] * 4 + [0] * 3, indptr=indptr, indices=indices, values=values,
                     kinds=["binary"] * 3 + ["continuous"] * 12, sense="minimize")
    return model, [1, 1, 1, *[0.75] * 4, *[0.25] * 4, *[0] * 4]


class Wheels(unittest.TestCase):
    def test_pins(self):
        for name, pin in library.PINS.items():
            self.assertEqual(version(name), pin)

    def test_calls_fit_the_signatures(self):
        checked = 0
        for text in [row["call"] for row in ROWS] + [library.SCHEDULING_CALL]:
            for name, node in signature_calls(text.replace("(...)", "()")):
                if not name.startswith(("lp_ip_craft", "vrp_craft", "scheduling_craft")):
                    continue
                target = find(name.replace("()", ""))
                if inspect.isclass(target) and not node.args and not node.keywords:
                    continue  # A model class shown as Name(...).
                with self.subTest(call=name):
                    given = inspect.signature(target)
                    given.bind(*node.args, **{word.arg: None for word in node.keywords})
                    self.assertTrue(callable(target))
                    # A literal with the same name as a default must not contradict it silently.
                    for word in node.keywords:
                        default = given.parameters[word.arg].default
                        chosen = {"max_moves", "max_slices", "seed", "residual_fallback", "strategy", "until_limit"}
                        if isinstance(word.value, ast.Constant) and word.arg not in chosen:
                            self.assertEqual(word.value.value, default, word.arg)
                    checked += 1
        self.assertGreaterEqual(checked, 25)

    def test_names_in_the_descriptions(self):
        import scheduling_craft

        for path in ENTRIES["scheduling-craft"]["models"]:
            self.assertTrue(inspect.isclass(find("scheduling_craft." + path)), path)
        self.assertEqual(len(ENTRIES["scheduling-craft"]["models"]), 42)
        for path in ("lp_ip_craft.neighbourhood.Blocks", "lp_ip_craft.SelectionModel", "lp_ip_craft.AssignmentModel",
                     "lp_ip_craft.PartitionSnapshot.from_model", "lp_ip_craft.decomposition.Scenario",
                     "lp_ip_craft.decomposition.ScenarioRecourse", "lp_ip_craft.decomposition.extensive_form",
                     "lp_ip_craft.decomposition.budget_counterpart", "lp_ip_craft.decomposition.adversarial_loop",
                     "lp_ip_craft.perishable.evaluate", "vrp_craft.Instance.from_matrix", "vrp_craft.rich.Task",
                     "vrp_craft.rich.Mode", "vrp_craft.rich.Vehicle", "vrp_craft.darp.validate_solution",
                     "vrp_craft.vrpddp.validate_solution", "scheduling_craft.grid_opt.GridInvestment",
                     "scheduling_craft.grid_opt.ClusterInvestment", "scheduling_craft.energy.GasPower.solve",
                     "scheduling_craft.energy.ExpansionTree.solve"):
            self.assertTrue(callable(find(path)), path)
        import lp_ip_craft as lp
        for owner, names in ((lp.SelectionModel, "costs sense rows conflicts quadratic clique_edges"),
                             (lp.AssignmentModel, "items bins costs eligible weights capacities open_costs conflicts"),
                             (lp.PartitionLimits, "max_work improvement_iterations"),
                             (find("lp_ip_craft.decomposition.ScenarioRecourse"), "recourse scenarios first_stage_size"),
                             (find("lp_ip_craft.decomposition.benders"), "theta_lower master_solver")):
            self.assertLessEqual(set(names.split()), set(inspect.signature(owner).parameters))
        self.assertTrue(callable(scheduling_craft.check))

    def test_general_integer_search(self):
        import lp_ip_craft as lp
        from lp_ip_craft import neighbourhood

        model, start = facility()
        blocks = neighbourhood.Blocks(model, [[0], [1], [2]])
        self.assertTrue(lp.evaluate(model, start).feasible_candidate)
        for backend in ("highspy", "native"):
            for run in (lambda t: neighbourhood.fix_and_optimize(model, blocks, start=start, deadline=t, backend=backend),
                        lambda t: neighbourhood.kernel_search(model, deadline=t, backend=backend),
                        lambda t: neighbourhood.repair_backbone(model, blocks, start=start, deadline=t, backend=backend)):
                result = run(monotonic() + 5)
                self.assertAlmostEqual(result.objective, 30)
                self.assertTrue(lp.evaluate(model, result.x).feasible_candidate)
            built = neighbourhood.relax_and_fix(model, blocks, deadline=monotonic() + 5, backend=backend)
            self.assertEqual(built.status, "feasible")

    def test_general_search_limits(self):
        from lp_ip_craft import neighbourhood

        model, start = facility()
        blocks = neighbourhood.Blocks(model, [[0], [1], [2]])
        # x is None: a start outside the tolerance, a relaxation or a window without time.
        for error, usable in ((1e-8, True), (1e-6, False)):
            moved = [*start[:3], start[3] + error, *start[4:]]
            result = neighbourhood.fix_and_optimize(model, blocks, start=moved, deadline=monotonic() + 2)
            self.assertEqual(result.x is not None, usable)
        self.assertIsNone(neighbourhood.kernel_search(model, deadline=monotonic() + 2, slice_seconds=1e-9).x)
        self.assertIsNone(neighbourhood.relax_and_fix(model, blocks, deadline=monotonic() + 2, slice_seconds=1e-9).x)
        # Half a unit is enough for a relaxed block, so every block needs its own window. The default max_slices
        # stops a long pass without an answer.
        import lp_ip_craft as lp
        many = 300
        separate = lp.Model(objective=[1] * many, lower=[0] * many, upper=[1] * many, row_lower=[1] * many,
                            row_upper=[2] * many, indptr=list(range(many + 1)), indices=list(range(many)),
                            values=[2] * many, kinds=["binary"] * many)
        groups = neighbourhood.Blocks(separate, [[k] for k in range(many)])
        for slices, status in ((256, "no_incumbent"), (10**6, "feasible")):
            result = neighbourhood.relax_and_fix(separate, groups, deadline=monotonic() + 60, max_slices=slices)
            self.assertEqual(result.status, status)
        # The deadline is absolute: this one has passed.
        self.assertIsNone(neighbourhood.kernel_search(model, deadline=monotonic() - 1).x)

    def test_project_and_route_pool(self):
        from lp_ip_craft import rcpsp
        from vrp_craft import route_pool

        answer = rcpsp.solve([0, 2, 3, 0], [[0], [1], [1], [0]], [1], [(0, 1), (0, 2), (1, 3), (2, 3)],
                             start=None, time_limit_seconds=5, node_limit=10**9, trials=10**6, seed=0)
        self.assertEqual((answer["status"], answer["makespan"], answer["lower_bound"]), ("optimal", 5, 5))
        self.assertEqual(len(answer["starts"]), 4)
        rcpsp.solve([1] * 256, [[1]] * 256, [256], [], time_limit_seconds=1)
        with self.assertRaises(NotImplementedError):
            rcpsp.solve([1] * 257, [[1]] * 257, [257], [], time_limit_seconds=1)
        single = [(9, (visit,)) for visit in (1, 2, 3, 4)]
        for use_highs in (True, False):
            best = route_pool.optimize([(10, (1, 2)), (12, (3, 4)), *single], single, seconds=5, max_routes=None,
                                       use_highs=use_highs)
            self.assertCountEqual(best, [(10, (1, 2)), (12, (3, 4))])

    def test_selection_and_assignment(self):
        import lp_ip_craft as lp

        limits = lp.SelectionLimits(time_limit_seconds=2)
        knapsack = lp.SelectionModel([5, 4, 3], sense="maximize", rows=[lp.Row([0, 1, 2], [2, 1, 1], upper=2)],
                                     conflicts=[(0, 2)], quadratic=[(1, 2, 1)])
        self.assertCountEqual(lp.solve_selection(knapsack, seed=0, limits=limits).selected_ids, [1, 2])
        clique = lp.SelectionModel([1, 1, 1, 5], sense="maximize", clique_edges=[(0, 1), (1, 2), (0, 2)])
        result = lp.solve_selection(clique, limits=limits)
        self.assertEqual((list(result.selected_ids), result.stop_reason), ([3], "proved"))
        with self.assertRaises(ValueError):
            lp.SelectionModel([1, 1], clique_edges=[(0, 1)])

        limits = lp.AssignmentLimits(time_limit_seconds=1)
        costs = [[0, 9, 9], [1, 9, 9], [9, 0, 9], [9, 1, 9], [9, 9, 9]]
        median = lp.AssignmentModel(5, 3, costs=costs, open_bins=(2, 2))
        self.assertEqual(list(lp.solve_assignment(median, limits=limits).assignment)[:4], [0, 0, 1, 1])
        packing = lp.AssignmentModel(3, 3, weights=[[2], [2], [1]], capacities=[[3]] * 3, open_costs=[1] * 3,
                                     conflicts=[(0, 2)])
        self.assertEqual(lp.solve_assignment(packing, limits=limits).assignment[1],
                         lp.solve_assignment(packing, limits=limits).assignment[2])
        listed = lp.AssignmentModel(2, 2, eligible=[{1: 3}, {0: 1, 1: 5}])
        self.assertEqual(list(lp.solve_assignment(listed, limits=limits).assignment), [1, 0])
        colours = lp.AssignmentModel(4, 4, open_costs=[1] * 4, conflicts=[(0, 1), (1, 2), (2, 3)])
        self.assertEqual(len(set(lp.solve_assignment(colours, mode="colouring", limits=limits).assignment)), 2)

    def test_partition(self):
        import lp_ip_craft as lp

        columns, costs = [(0, 1), (2, 3), (0,), (1,), (2,), (3,)], [3, 3, 2, 2, 2, 2]
        rows = [[k for k, column in enumerate(columns) if row in column] for row in range(4)]
        model = lp.Model(objective=costs, lower=[0] * 6, upper=[1] * 6, row_lower=[1] * 4, row_upper=[1] * 4,
                         indptr=[0, 2, 4, 6, 8], indices=sum(rows, []), values=[1] * 8, kinds=["binary"] * 6)
        snapshot = lp.PartitionSnapshot.from_model(model, model_id="name")
        limits = lp.PartitionLimits(time_limit_seconds=1, residual_fallback=True, max_work=10**9,
                                    improvement_iterations=1000)
        self.assertCountEqual(lp.solve_partition(snapshot, seed=0, limits=limits).selected_ids, [0, 1])

    def test_benders_bound_covers_each_scenario(self):
        import lp_ip_craft as lp
        from lp_ip_craft import decomposition

        infinity = float("inf")
        first = lp.Model(objective=[2], lower=[0], upper=[1], row_lower=[], row_upper=[], indptr=[0], indices=[],
                         values=[], kinds=["continuous"])
        second = lp.Model(objective=[3], lower=[0], upper=[infinity], row_lower=[0], row_upper=[infinity],
                          indptr=[0, 1], indices=[0], values=[1], kinds=["continuous"])
        # Demand 1 or 11, of which 10 x are covered: x = 1 costs 2 + 3 / 2.
        scenarios = [decomposition.Scenario(0.5, technology=([0, 1], [0], [10.0]), row_lower=[demand],
                                            row_upper=[infinity]) for demand in (1, 11)]

        def solve(bound):
            recourse = decomposition.ScenarioRecourse(second, scenarios, 1)
            return decomposition.benders(first, recourse, theta_lower=bound, deadline_seconds=5)

        self.assertAlmostEqual(solve(0).upper_bound, 3.5)
        # Without the first stage the expectation is at least 15 at x = 0, but the first scenario costs 3.
        wrong = solve(15)
        self.assertEqual(wrong.stop_reason, "optimal")
        self.assertGreater(wrong.upper_bound, 4)

    def test_perishable_item_search(self):
        from copy import deepcopy
        from lp_ip_craft import perishable, perishable_dp

        instance = dict(days=2, cold_capacity=9, regular_capacity=[9, 9], express_capacity=[9, 9], express_days=1,
                        express_fee=1, suppliers=[dict(fee=0, threshold=9, rebate=0)],
                        items=[dict(initial=[0], pack=1, volume=1, supplier=0, lead=1, minimum=1, regular=1, express=2,
                                    hold=0, expire=0, lost=5)], demand=[[0], [3], [3], [0], [0], [0]])
        nothing = dict(regular=[[0]] * 3, express=[[0]] * 3)
        start = perishable.evaluate(instance, nothing)
        plan, statistics = perishable_dp.improve(instance, nothing, time_limit=2, seed=0)
        self.assertLess(plan["objective_value"], start)
        self.assertEqual(perishable.evaluate(instance, plan), plan["objective_value"])
        self.assertIn("rounds", statistics)
        # Other prices, then the true ones, each time without the old cost.
        other = deepcopy(instance)
        other["items"][0]["regular"] = 4
        with self.assertRaises(ValueError):
            perishable_dp.improve(other, plan, time_limit=2)
        bare = {key: plan[key] for key in ("regular", "express")}
        moved, _ = perishable_dp.improve(other, bare, time_limit=2)
        moved.pop("objective_value")
        back, _ = perishable_dp.improve(instance, moved, time_limit=2)
        self.assertLessEqual(back["objective_value"], start)
        # Outside its limits it returns the start. One item fills no cold space, so all of it is free.
        shelf, space, fits = deepcopy(instance), deepcopy(instance), deepcopy(instance)
        shelf["items"][0].update(initial=[0] * 9)
        space["cold_capacity"], fits["cold_capacity"] = 256, 255
        for case, supported in ((shelf, False), (space, False), (fits, True)):
            found, statistics = perishable_dp.improve(case, nothing, time_limit=20)
            self.assertEqual(found["regular"] != nothing["regular"], supported)
            self.assertEqual("unsupported" not in json.dumps(statistics, default=str), supported)

    def test_routing(self):
        import random
        import vrp_craft
        from vrp_craft import rich, vrpddp

        instance = vrp_craft.Instance.from_matrix([[0, 3, 4], [3, 0, 2], [4, 2, 0]], [0, 1, 1], 2)
        self.assertEqual(vrp_craft.solve(instance, max_routes=1, time_limit=2, seed=0, threads=1).cost, 9)
        self.assertEqual(len(vrp_craft.solve(instance, exact_routes=1, iterations=20).routes), 1)
        for conflict in (dict(max_routes=1, iterations=20), dict(exact_routes=1, iterations=20, time_limit=1)):
            with self.assertRaises(ValueError):
                vrp_craft.solve(instance, **{"exact_routes": 1, **conflict})
        chance = random.Random(5)
        places = [(chance.randrange(100), chance.randrange(100)) for _ in range(41)]
        matrix = [[round(((a - c) ** 2 + (b - d) ** 2) ** 0.5) for c, d in places] for a, b in places]
        tasks = [rich.Task([rich.Mode(i, i, 0, 1)], chance.randint(1, 5), 0, 1000) for i in range(1, 41)]
        problem = rich.Problem(matrix, matrix, tasks, [rich.Vehicle(0, 30, 0, 1, 0, 1000) for _ in range(8)])
        self.assertEqual(rich.solve(problem, time_limit=60, until_limit=True).stop, "work_limit")
        outcome = rich.solve(problem, time_limit=0.5, max_work=10**12, warm=None, until_limit=True)
        self.assertEqual(outcome.stop, "time_limit")
        self.assertEqual(rich.check(problem, outcome.plan).cost, outcome.cost)
        self.assertLessEqual(rich.solve(problem, time_limit=60, warm=outcome.plan, until_limit=True).cost, outcome.cost)
        self.assertLessEqual({"joint", "separate"}, set(vrpddp.STRATEGIES))

    def test_loads(self):
        """The label decides whether a routine may share a process with the other backend."""
        code = """
import json, sys
sys.path[:0] = %r
from time import monotonic
import auto_catalogue as t
from lp_ip_craft import neighbourhood
from vrp_craft import route_pool
model, start = t.facility()
blocks = neighbourhood.Blocks(model, [[0], [1], [2]])
def seen():
    return [name for name in ("highspy", "ortools") if name in sys.modules]
log = [seen()]
neighbourhood.fix_and_optimize(model, blocks, start=start, deadline=monotonic() + 5, backend="native")
route_pool.optimize([(9, (1,))], [(9, (1,))], seconds=1, use_highs=False)
log.append(seen())
neighbourhood.fix_and_optimize(model, blocks, start=start, deadline=monotonic() + 5)
log.append(seen())
print(json.dumps(log))
""" % [str(Path(__file__).parent)]
        done = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [[], [], ["highspy"]])


if __name__ == "__main__":
    unittest.main()
