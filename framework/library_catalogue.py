"""Name the public solvers of the three Craft libraries in every current improvement request.

An API guide reaches a request only when the classifier recognizes the task. The catalogue does not depend on
that: it says in one line per routine what it solves, so that a model can match the statement itself. It covers
only the exact pins below, whose calls tests/auto_catalogue.py runs against the installed wheels.
"""

import re
from typing import NamedTuple

from craft_guides import GUIDES
from portfolio import package_declarations
from scheduling_strategies import STRATEGIES

PINS = {"lp-ip-craft": "0.44.0", "vrp-craft": "0.7.0", "scheduling-craft": "0.5.0"}

HIGHS, ORTOOLS = "highspy", "ortools"


class Routine(NamedTuple):
    call: str
    solves: str
    needs: str | None = None  # Optional package behind it.
    loads: bool = False  # It enters the calling process. Otherwise the routine starts a child for it.
    instead: tuple | None = None  # (old, new) text of the call without that package; None: leave the routine out.


_MODEL = ("lp_ip_craft.Model(objective=, lower=, upper=, row_lower=, row_upper=, indptr=, indices=, values=, kinds=, "
          "sense='minimize'): rows in CSR form with ascending indices, kinds 'binary', 'integer' or 'continuous', "
          "infinite bounds as math.inf")
_NATIVE = ("backend='highspy'", "backend='native'")

LINEAR = (
    Routine(
        "lp_ip_craft.neighbourhood.fix_and_optimize(model, blocks, start=x, deadline=t, seed=0, on_incumbent=None, "
        "backend='highspy', slice_seconds=1.0, max_slices=256)",
        "Improves a feasible start x of any linear mixed-integer model by solving it again and again with most integer "
        "columns fixed. For models with groups of integer decisions, such as setups per period or openings per region, "
        "when the full model is too large for a direct solve. If it is not, solve it directly first: on 504 generated "
        "lot-sizing, network-design and facility-location runs this search showed no reliable gain over plain HiGHS. "
        "blocks = neighbourhood.Blocks(model, groups): lists of integer column positions. t is an absolute "
        "time.monotonic() value. Result: x, objective, status, stop_reason. x is checked and never worse than the start; "
        "it is None if the start violates a row by more than 1e-7. max_slices can end it early, so call it again with "
        "another seed while time is left. HiGHS runs with presolve here, so for very large models use a child process "
        "which improve can kill.",
        HIGHS, True, _NATIVE),
    Routine(
        "lp_ip_craft.neighbourhood.relax_and_fix(model, blocks, window=2, overlap=1, deadline=t, start=None, "
        "backend='highspy', slice_seconds=1.0, max_slices=10**6)",
        "Builds a first answer of such a model block by block, for example period by period. Each window gets at most "
        "slice_seconds, so raise it for large models. x is None if a window is infeasible or finds nothing in its time. "
        "The default max_slices also ends it without an answer beyond about 256 blocks.",
        HIGHS, True, _NATIVE),
    Routine(
        "lp_ip_craft.neighbourhood.kernel_search(model, deadline=t, start=None, bucket_size=25, backend='highspy', "
        "slice_seconds=1.0)",
        "Same purpose without natural groups: solves over the columns which the LP relaxation uses, then adds buckets by "
        "reduced cost. The LP relaxation must finish within slice_seconds, otherwise nothing is found, so raise it for "
        "large models.",
        HIGHS, True, _NATIVE),
    Routine(
        "lp_ip_craft.neighbourhood.repair_backbone(model, blocks, start=x, deadline=t, radius=2, max_slices=32, "
        "backend='highspy')",
        "Closes costly open sites, arcs or setups and reassigns the flow. blocks holds binary columns, neighbours next "
        "to each other. Often ends early.",
        HIGHS, True, _NATIVE),
    Routine(
        "lp_ip_craft.solve_selection(model, start=ids, seed=0, limits=lp_ip_craft.SelectionLimits(time_limit_seconds=s))",
        "Local search for yes or no decisions, for example knapsack, cover, cardinality and pairwise profits: "
        "SelectionModel(costs, sense='maximize', rows=[lp_ip_craft.Row(indices, values, lower=, upper=)], conflicts=pairs, "
        "quadratic=[(i, j, q)]). For a maximum weight clique pass clique_edges=pairs and sense='maximize' without rows; "
        "stop_reason 'proved' means optimal. Result: selected_ids."),
    Routine(
        "lp_ip_craft.solve_assignment(model, start=bins, seed=0, limits=lp_ip_craft.AssignmentLimits(time_limit_seconds=s))",
        "Local search which gives each item one bin: AssignmentModel(items, bins, costs=matrix, weights=[[w]], "
        "capacities=[[c]], open_costs=, conflicts=pairs) for generalized assignment, bin packing with conflicts and "
        "location with single sourcing. eligible=[{bin: cost}] replaces costs. open_bins=(p, p) fixes the number of open "
        "bins, as in the p-median problem. For graph colouring use open_costs=[1] * n with n bins and pass "
        "mode='colouring' to solve_assignment. Result: assignment, one bin per item."),
    Routine(
        "lp_ip_craft.solve_partition(snapshot, start=ids, seed=0, limits=lp_ip_craft.PartitionLimits(time_limit_seconds=s, "
        "residual_fallback=True))",
        "Set partitioning, each row covered exactly once: crew pairing, or a pool of routes or shifts which you generate. "
        "snapshot = lp_ip_craft.PartitionSnapshot.from_model(model, model_id='name') with unit coefficients. Its default "
        "work limits end it early; raise max_work and improvement_iterations for long runs. Result: selected_ids or "
        "None."),
    Routine(
        "lp_ip_craft.decomposition.benders(first_stage, recourse, theta_lower=bound, deadline_seconds=s)",
        "Two-stage stochastic linear programs with continuous recourse: ScenarioRecourse(model, scenarios, "
        "first_stage_size). theta_lower must bound the recourse cost of every single scenario from below, not only the "
        "expectation; 0 is right if no cost is negative. A wrong bound gives a wrong answer with stop_reason 'optimal'. "
        "An integer first stage needs master_solver=. In the same module: extensive_form (one full model), "
        "budget_counterpart (robust rows with budgeted uncertainty) and adversarial_loop (your own worst-case oracle)."),
    Routine(
        "lp_ip_craft.rcpsp.solve(durations, demands, capacities, arcs, start=None, time_limit_seconds=s, "
        "node_limit=10**9, trials=10**6, seed=0)",
        "Shortest makespan of one project with precedence arcs (i, j) and renewable resources; demands[i][r]. At most "
        "256 activities, 32 resources and a total duration of 20,000. With its default node_limit and trials it can "
        "end long before the time limit. Returns a dict with starts, makespan and lower_bound. status 'optimal' is a proof."),
    Routine(
        "lp_ip_craft.perishable.solve(instance, time_limit=s, seed=0, starting_plan=plan)",
        "Replenishment of perishable items on a binary demand tree, with supplier fees and a few express days. "
        "perishable.evaluate(instance, plan) returns the cost."),
    Routine(
        "lp_ip_craft.perishable_dp.improve(instance, plan, time_limit=s, seed=0)",
        "Same problem: optimizes the orders of one item over the whole tree, item after item. Returns (plan, statistics). "
        "An item is skipped with status 'unsupported' unless its lead and shelf life are 1 to 8 and orders and free cold "
        "space (capacity less the other items' stock, over its volume) are at most 255 at every node. Nothing is searched "
        "beyond ten days, 18,000 pairs of node and item, or 120,000 for nodes times the sum of all shelf lives. Often well "
        "below a second with small quantities, slow with large ones. It stops where no single item can improve. To move several items together, "
        "run it on a copy of the instance with changed integer item prices, then on the true instance, and keep the "
        "cheaper plan. Remove objective_value from the plan before each of these calls."),
)
ROUTING = (
    Routine(
        "vrp_craft.solve(instance, max_routes=k, time_limit=s, seed=0, threads=1)",
        "Vehicle routing with capacities, one depot and a symmetric integer matrix: "
        "vrp_craft.Instance.from_matrix(matrix, demands, capacity), depot first. Result: feasible, cost, routes (None "
        "without a plan). For a short tour through a subset, for example inside inventory or production routing, call "
        "vrp_craft.solve(instance, exact_routes=1, iterations=20) without max_routes and time_limit."),
    Routine(
        "vrp_craft.rich.solve(problem, time_limit=s, max_work=10**12, warm=plan, until_limit=True)",
        "Time windows, several depots, different vehicles, arc routing, and load uncertainty by budget or scenarios. "
        "Build rich.Problem from Task, Mode and Vehicle. The default max_work ends it long before the time limit. Returns "
        "an outcome with plan (None without one), cost and stop; outcome.plan is what warm and rich.check take."),
    Routine(
        "vrp_craft.darp.solve(instance, time_limit=s, seed=530, workers=1, warm_start=plan)",
        "Dial-a-ride: paired pickups and deliveries, identical vehicles, time windows, ride time and route duration "
        "limits, Euclidean travel time and cost. Returns None without a plan. darp.validate_solution(instance, answer) "
        "returns the cost."),
    Routine(
        "vrp_craft.vrpddp.solve(data, time_limit=s, workers=1, warm_start=plan, strategy='joint')",
        "Deliveries and pickups at the same customers, unlimited fleet, vehicle capacity only, symmetric integer matrix. "
        "'joint' serves each customer in one visit. strategy='separate' may split delivery and pickup into two visits, "
        "also of different vehicles, and is better where the task allows that. vrpddp.validate_solution allows both."),
    Routine(
        "vrp_craft.route_pool.optimize(routes, incumbent, seconds=s, max_routes=None, use_highs=True)",
        "Recombines feasible routes of any routing method: routes are (cost, tuple of positive visit numbers), incumbent "
        "a complete plan of such routes. Returns a list of them. Collect routes during your search and call it near the "
        "end. HiGHS runs in a child process.",
        HIGHS, False, ("use_highs=True", "use_highs=False")),
    Routine(
        "vrp_craft.fixed_route.assign(instance, trips, time_limit=s)",
        "Cheapest exact assignment of passengers to fixed shuttle trips, or None."),
)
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
TITLES = {**{strategy.id: strategy.method for strategy in STRATEGIES}, **_CLASSIC,
          "lot-sizing": "Lot sizing on parallel machines with setup carryover, sequence-dependent changeovers and minimum lots"}
SCHEDULING_EXTRA = (
    *(Routine(call, TITLES[identifier] + ".", HIGHS, True) for call, identifier in MIP_MODELS.items()),
    Routine("scheduling_craft.shuttle.solve(instance, time_limit=s, seed=0, initial=None)",
            "Shuttle trips on a list of fixed routes with one depot, passengers waiting and vehicles used again.",
            ORTOOLS, True),
    Routine("scheduling_craft.duty_mip.solve(problem, seconds, initial=solution)",
            "HiGHS on the full pool of a DutyPartition problem, as a dict (dataclasses.asdict).", HIGHS, True),
    Routine("scheduling_craft.flexible_cp.solve(problem, seconds, seed=41)",
            "CP-SAT in a child process for a shop.Flexible problem without preemption. Can return up to a second late, "
            "so pass less time.", ORTOOLS),
    Routine("scheduling_craft.shop_cp.solve(problem, seconds)",
            "CP-SAT in a child process for the fields of shop.JobShop, as a dict. Can return more than a second late on "
            "large problems, so pass at least 2 s less.", ORTOOLS),
)
INSTRUCTION = (
    " library_catalogue names tested public solvers of the permitted packages. It does not depend on classification,"
    " which can be wrong. Compare the statement with it before you write your own search: a routine may solve the"
    " task, a part of it or a relaxation. An entry is only a summary. If you can run code, read help() of the routine and"
    " its model class first; otherwise call it only if the entry or an api_guide shows all arguments which you need."
    " Import each submodule by name, for example from lp_ip_craft import neighbourhood, because import lp_ip_craft alone"
    " does not provide it. Keep these imports inside improve."
    " Match every constraint, unit and sign. Start it from your checked answer where it takes one, give it a part of"
    " the search time, validate and rescore its answer yourself, and keep your own search beside it. Do not force"
    " a routine onto a different problem. A routine with loads brings that package into the calling process, so the rule"
    " about highspy, ortools and pyjobshop covers it too."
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
        result = []
        for routine in table:
            call, loads = routine.call, routine.needs if routine.loads else None
            if routine.needs is not None and routine.needs not in declared:
                if routine.instead is None:
                    continue
                call, loads = call.replace(*routine.instead), None
            result.append(dict(call=call, solves=routine.solves, **({"loads": loads} if loads else {})))
        return result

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
