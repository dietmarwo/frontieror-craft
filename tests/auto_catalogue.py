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
                        chosen = {"max_moves", "seed", "exact_routes", "residual_fallback", "strategy", "until_limit"}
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

    def test_project_and_route_pool(self):
        from lp_ip_craft import rcpsp
        from vrp_craft import route_pool

        answer = rcpsp.solve([0, 2, 3, 0], [[0], [1], [1], [0]], [1], [(0, 1), (0, 2), (1, 3), (2, 3)],
                             start=None, time_limit_seconds=5, seed=0)
        self.assertEqual((answer["status"], answer["makespan"], answer["lower_bound"]), ("optimal", 5, 5))
        self.assertEqual(len(answer["starts"]), 4)
        single = [(9, (visit,)) for visit in (1, 2, 3, 4)]
        for use_highs in (True, False):
            best = route_pool.optimize([(10, (1, 2)), (12, (3, 4)), *single], single, seconds=5, max_routes=None,
                                       use_highs=use_highs)
            self.assertCountEqual(best, [(10, (1, 2)), (12, (3, 4))])

    def test_perishable_item_search(self):
        from lp_ip_craft import perishable, perishable_dp

        instance = dict(days=2, cold_capacity=9, regular_capacity=[9, 9], express_capacity=[9, 9], express_days=1,
                        express_fee=1, suppliers=[dict(fee=0, threshold=9, rebate=0)],
                        items=[dict(initial=[0], pack=1, volume=1, supplier=0, lead=1, minimum=1, regular=1, express=2,
                                    hold=0, expire=0, lost=5)], demand=[[0], [3], [3], [0], [0], [0], [0]][:6])
        nothing = dict(regular=[[0]] * 3, express=[[0]] * 3)
        start = perishable.evaluate(instance, nothing)
        plan, statistics = perishable_dp.improve(instance, nothing, time_limit=2, seed=0)
        self.assertLess(plan["objective_value"], start)
        self.assertEqual(perishable.evaluate(instance, plan), plan["objective_value"])
        self.assertIn("rounds", statistics)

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
