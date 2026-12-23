"""Name the public solvers of the three Craft libraries in every current improvement request.

An API guide reaches a request only when the classifier recognizes the task. The catalogue does not depend on
that: it says in one line per routine what it solves, so that a model can match the statement itself. It covers
only the exact pins below, whose calls tests/auto_catalogue.py runs against the installed wheels.
"""

import re

from craft_guides import GUIDES
from portfolio import package_declarations
from scheduling_strategies import STRATEGIES

PINS = {"lp-ip-craft": "0.44.0", "vrp-craft": "0.7.0", "scheduling-craft": "0.5.0"}

# What a routine brings into the process. highspy and OR-Tools cannot share one.
HIGHS, ORTOOLS = "highspy", "ortools"
# These have a mode without the package: backend='native' and use_highs=False.
WITHOUT_LOADS = ("lp_ip_craft.neighbourhood.", "vrp_craft.route_pool.")

_MODEL = ("lp_ip_craft.Model(objective=, lower=, upper=, row_lower=, row_upper=, indptr=, indices=, values=, kinds=, "
          "sense='minimize'): rows in CSR form with ascending indices, kinds 'binary', 'integer' or 'continuous', "
          "infinite bounds as math.inf")

# call: (what it solves and how to read the answer, what it loads)
LINEAR = {
    "lp_ip_craft.neighbourhood.fix_and_optimize(model, blocks, start=x, deadline=t, seed=0, on_incumbent=None, "
    "backend='highspy', slice_seconds=1.0, max_slices=256)": (
        "Improves a feasible start x of any linear mixed-integer model by solving it again and again with most integer "
        "columns fixed. For lot sizing, network design, facility location, multicommodity flow with setups and other models "
        "with groups of integer decisions. blocks = neighbourhood.Blocks(model, groups): lists of integer column "
        "positions per period, site, origin or commodity. t is an absolute time.monotonic() value. Result: x, objective, "
        "status, stop_reason. x is checked and never worse than the start. max_slices can end it early, so call it again "
        "with another seed while time is left. With HiGHS each slice runs presolve, which ignores the time limit on very large "
        "models. backend='native' needs no HiGHS.", HIGHS),
    "lp_ip_craft.neighbourhood.relax_and_fix(model, blocks, window=2, overlap=1, deadline=t, start=None, "
    "backend='highspy')": (
        "Builds a first answer of such a model block by block, for example period by period. x is None if a window is "
        "infeasible.", HIGHS),
    "lp_ip_craft.neighbourhood.kernel_search(model, deadline=t, start=None, bucket_size=25, backend='highspy')": (
        "Same purpose without natural groups: solves over the columns which the LP relaxation uses, then adds buckets by "
        "reduced cost.", HIGHS),
    "lp_ip_craft.neighbourhood.repair_backbone(model, blocks, start=x, deadline=t, radius=2, max_slices=32, "
    "backend='highspy')": (
        "Closes costly open sites, arcs or setups and reassigns the flow. blocks holds binary columns, neighbours next to each "
        "other. Often ends early.", HIGHS),
    "lp_ip_craft.solve_selection(model, start=ids, seed=0, limits=lp_ip_craft.SelectionLimits(time_limit_seconds=s))": (
        "Local search for yes or no decisions: SelectionModel(costs, sense=, rows=, conflicts=, quadratic=) for knapsack, "
        "cover, cardinality and quadratic terms; clique_edges= for maximum weight clique, with proof. Result: "
        "selected_ids.", None),
    "lp_ip_craft.solve_assignment(model, start=bins, seed=0, limits=lp_ip_craft.AssignmentLimits(time_limit_seconds=s))": (
        "Local search which gives each item one bin: AssignmentModel(items, bins, costs=, eligible=, weights=, "
        "capacities=, open_costs=, conflicts=) for generalized assignment, bin packing with conflicts, capacitated or "
        "uncapacitated location with single sourcing, p-median; mode='colouring' for graph colouring. Result: "
        "assignment.", None),
    "lp_ip_craft.solve_partition(snapshot, start=ids, seed=0, limits=lp_ip_craft.PartitionLimits(time_limit_seconds=s, "
    "residual_fallback=True))": (
        "Set partitioning, each row covered exactly once: crew pairing, or a pool of routes or shifts which you generate. "
        "snapshot = PartitionSnapshot.from_model(model, model_id='name'). Its default work limits end it early; raise "
        "max_work and improvement_iterations for long runs. Result: selected_ids or None.", None),
    "lp_ip_craft.decomposition.benders(first_stage, recourse, theta_lower=bound, deadline_seconds=s)": (
        "Two-stage stochastic linear programs with continuous recourse: ScenarioRecourse(model, scenarios, "
        "first_stage_size). theta_lower is a valid lower bound of the expected recourse cost. An integer first stage needs "
        "master_solver=. In the same module: extensive_form (one full model), budget_counterpart (robust rows with "
        "budgeted uncertainty) and adversarial_loop (your own worst-case oracle).", None),
    "lp_ip_craft.rcpsp.solve(durations, demands, capacities, arcs, start=None, time_limit_seconds=s, seed=0)": (
        "Shortest makespan of one project with precedence arcs (i, j) and renewable resources; demands[i][r]. Returns a dict "
        "with starts, makespan and lower_bound. status 'optimal' is a proof.", None),
    "lp_ip_craft.perishable.solve(instance, time_limit=s, seed=0, starting_plan=plan)": (
        "Replenishment of perishable items on a binary demand tree, with supplier fees and a few express days. "
        "perishable.evaluate(instance, plan) returns the cost.", None),
    "lp_ip_craft.perishable_dp.improve(instance, plan, time_limit=s, seed=0)": (
        "Same problem, up to ten days: optimizes the orders of one item over the whole tree, item after item, often in well "
        "below a second. Returns (plan, statistics). It stops where no single item can improve. To move several items "
        "together, run it with changed item prices, then with the true ones, and keep the cheaper plan.", None),
}
ROUTING = {
    "vrp_craft.solve(instance, max_routes=k, time_limit=s, seed=0, threads=1)": (
        "Vehicle routing with capacities, one depot and a symmetric integer matrix: Instance.from_matrix(matrix, demands, "
        "capacity), depot first. exact_routes=1 with iterations=20 gives a short tour through a subset, for example "
        "inside inventory or production routing. Result: feasible, cost, routes.", None),
    "vrp_craft.rich.solve(problem, time_limit=s, max_work=w, warm=plan, until_limit=True)": (
        "Time windows, several depots, different vehicles, arc routing, and load uncertainty by budget or scenarios. Build "
        "rich.Problem from Task, Mode and Vehicle.", None),
    "vrp_craft.darp.solve(instance, time_limit=s, seed=530, workers=1, warm_start=plan)": (
        "Dial-a-ride: paired pickups and deliveries, identical vehicles, time windows, ride time and route duration "
        "limits, Euclidean travel time and cost. darp.validate_solution(instance, answer) returns the cost.", None),
    "vrp_craft.vrpddp.solve(data, time_limit=s, workers=1, warm_start=plan, strategy='separate')": (
        "Deliveries and pickups at the same customers, together or on two visits. vrpddp.validate_solution checks it.",
        None),
    "vrp_craft.route_pool.optimize(routes, incumbent, seconds=s, max_routes=None, use_highs=True)": (
        "Recombines feasible routes of any routing method: routes are (cost, tuple of positive visit numbers), incumbent "
        "a complete plan of such routes. Collect routes during your search and call it near the end.", HIGHS),
    "vrp_craft.fixed_route.assign(instance, trips, time_limit=s)": (
        "Cheapest exact assignment of passengers to fixed shuttle trips.", None),
}
# Models without a scheduling strategy, by the guide which describes them.
_CLASSIC = {
    "fixed-job-shop": "Job shop with release dates and weighted tardiness",
    "duty-partition": "Choice from a pool of duties, each trip covered once",
    "parallel-completion": "Weighted completion time on unrelated parallel machines",
    "parallel-load": "Balanced load on identical machines",
    "project-rcpsp": "Projects with modes, shared renewable and total resources",
    "project-calendar": "Project with start lags and resource limits per calendar period",
    "shift-roster": "Shift roster with staffing deviations and requests",
    "nurse-roster": "Nurse roster with skills, history and weekends",
}
SCHEDULING_CALL = (
    "scheduling_craft.solve(problem, limits=scheduling_craft.Limits(seconds=s, max_moves=None, seed=41, workers=1), "
    "initial=solution)")
SCHEDULING_HELP = (
    "One call for all models below, in the modules of scheduling_craft. problem is an instance of the model class with "
    "zero-based indices and mostly integer data. Result: solution or None, objective, stop_reason. scheduling_craft.check(problem, solution) recomputes it.")
# These models have their own optional HiGHS solver instead of the common call.
MIP_MODELS = {
    "scheduling_craft.energy.ExpansionTree(...).solve(seconds, seed=41)": "expansion-tree",
    "scheduling_craft.energy.GasPower(...).solve(seconds, seed=41)": "gas-power",
    "scheduling_craft.grid_opt.solve(GridInvestment(...), seconds, seed=41)": "grid-investment",
    "scheduling_craft.grid_opt.solve(ClusterInvestment(...), seconds, seed=41)": "cluster-investment",
}
TITLES = {**{strategy.id: strategy.method for strategy in STRATEGIES}, **_CLASSIC}
SCHEDULING_EXTRA = {
    **{call: (TITLES[identifier] + ".", HIGHS) for call, identifier in MIP_MODELS.items()},
    "scheduling_craft.shuttle.solve(instance, time_limit=s, seed=0, initial=None)": (
        "Shuttle trips on a list of fixed routes with one depot, passengers waiting and vehicles used again.", ORTOOLS),
    "scheduling_craft.duty_mip.solve(problem, seconds, initial=solution)": (
        "HiGHS on the full pool of a DutyPartition problem, as a dict (dataclasses.asdict).", HIGHS),
    "scheduling_craft.flexible_cp.solve(problem, seconds, seed=41)": (
        "CP-SAT for a shop.Flexible problem without preemption.", ORTOOLS),
    "scheduling_craft.shop_cp.solve(problem, seconds)": ("CP-SAT for the fields of shop.JobShop.", ORTOOLS),
}
INSTRUCTION = (
    " library_catalogue names tested public solvers of the permitted packages. It does not depend on classification,"
    " which can be wrong. Compare the statement with it before you write your own search: a routine may solve the"
    " task, a part of it or a relaxation. An entry is only a summary. If you can run code, read help() of the routine and"
    " its model class first; otherwise call it only if the entry or an api_guide shows all arguments which you need."
    " Match every constraint, unit and sign. Start it from your checked answer where it takes one, give it a part of"
    " the search time, validate and rescore its answer yourself, and keep your own search beside it. Do not force"
    " a routine onto a different problem. A routine with loads brings that package into the process, so the rule about"
    " highspy, ortools and pyjobshop covers it too."
)


def _scheduling_models():
    rows = {}
    for identifier, title in TITLES.items():
        if identifier in MIP_MODELS.values():
            continue
        found = re.search(r"scheduling_craft\.(\w+\.\w+)", GUIDES[identifier][1])
        rows[found.group(1)] = title
    return dict(sorted(rows.items()))


def catalogue(packages):
    """Return the entries for exactly the qualified pins, or an empty list."""
    declared = package_declarations(packages)

    def rows(table):
        # A routine which needs an undeclared package is left out.
        return [dict(call=call, solves=text, **({"loads": loads} if loads else {}))
                for call, (text, loads) in table.items()
                if loads is None or loads in declared or call.startswith(WITHOUT_LOADS)]

    listed = [name for name, pin in PINS.items() if (declared.get(name) or "").lower().removeprefix("v") == pin]
    result = []
    for name in listed:
        entry = dict(package=f"{name}=={PINS[name]}")
        if name == "lp-ip-craft":
            entry.update(model=_MODEL, routines=rows(LINEAR))
        elif name == "vrp-craft":
            entry.update(routines=rows(ROUTING))
        else:
            entry.update(call=SCHEDULING_CALL, use=SCHEDULING_HELP, models=_scheduling_models(),
                         routines=rows(SCHEDULING_EXTRA))
        result.append(entry)
    return result
