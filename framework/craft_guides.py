"""API guidance for exact declared versions, without importing the packages."""

import guide_policy
from portfolio import (CARDINALITY_QP_HIGHS_PINS, PERIOD_ROUTING_HIGHS_PINS, PYVRP_PINS,
                       SHORT_LIMIT, package_declarations)
from scheduling_strategies import SECOND_PROCESS, external_strategy, second_process_pins
from worker_policy import alternative
from scheduling_strategies import MIP_PACKAGES, SCHEDULING_GUIDE_PINS, STRATEGIES as SCHEDULING_STRATEGIES


# Each backend lists the exact pins its guides were checked against, newest first.
# Guidance for an older pin stays byte-identical, so recorded requests replay.
ROUTING = ("vrp-craft", ("0.7.0", "0.6.2", "0.6.1", "0.6.0", "0.5.0", "0.4.0"))
SCHEDULING = ("scheduling-craft", ("0.5.0", "0.4.0", "0.2.0", "0.1.1", "0.1.0", "0.1.0a4"))
# Releases whose search runs on the time limit alone, with max_moves=None.
TIME_ONLY = ("0.5.0", "0.4.0", "0.2.0", "0.1.1")
LINEAR = ("lp-ip-craft", ("0.44.0", "0.42.0", "0.41.0", "0.39.0", "0.38.0", "0.37.0"))
BINARY_SELECTION_HIGHS_PINS = {
    "0.38.0": ("1.15.1",),
    "0.39.0": ("1.15.1", "1.16.1"),
    "0.41.0": ("1.15.1", "1.16.1"),
    "0.42.0": ("1.15.1", "1.16.1"),
    "0.44.0": ("1.15.1", "1.16.1"),
}

COMMON = (
    "Keep floor dependency-free. Import inside improve, reserve time for mapping and validation, "
    "and pass a positive budget shorter than the monotonic time remaining. Retain the floor "
    "through failures or missing incumbents. Decode to original IDs, independently recompute every "
    "original constraint and objective, and publish only feasible improvements. Claim optimality "
    "only with a checked global certificate or bound for the original problem."
)
SCHEDULE_SEARCH = (
    " Pass the encoded, checked floor as initial to scheduling_craft.solve with "
    "Limits(seconds=remaining, max_moves=work, workers=1), or use scheduling_craft.improve. "
    "Require result.solution and audit it with scheduling_craft.check."
)
# Text added for one strategy or one backend at one exact pin. It describes
# only calls that exist in that release.
DUAL_SEARCH = (
        " This release adds strategy='dual' with workers=2: one iterated local search keeps each "
        "customer's delivery and pickup together, a second treats them as separate visits, on one "
        "shared time limit. Use it when two CPUs are free. Keep the default strategy='classic' "
        "with workers=1 when deliveries and pickups differ strongly per customer (mean absolute "
        "difference above 0.4 of vehicle capacity). Pass a dict as stats and read "
        "stats['ils_workers'] for each search's mode, cost and iterations. Any other workers "
        "count for 'dual' raises ValueError. Keep the cheaper checked answer of floor and solver.")
# One native worker, as the worker policy requires. On the portal one 'separate' search
# beat 'dual' (testing upload T4), and locally it matched 'dual' with half the CPU.
SINGLE_WORKER_SEARCH = (
        " With one native worker use strategy='separate' with workers=1, an iterated local search "
        "that treats each customer's delivery and pickup as separate visits. Keep the default "
        "strategy='classic' when deliveries and pickups differ strongly per customer (mean absolute "
        "difference above 0.4 of vehicle capacity). Do not use strategy='dual', which needs two "
        "native workers. Pass a dict as stats and read stats['ils_workers'] for the search's mode, "
        "cost and iterations. Keep the cheaper checked answer of floor and solver.")
# Release 0.6.0 adds only opt-in experiments that did not beat strategy='dual', and every
# 0.5.0 call behaves identically, so its guide carries the 0.5.0 text unchanged. Release 0.6.1
# changes speed and proof handling only, with the same calls and result keys as 0.6.0. Release
# 0.6.2 makes the iterated local search faster with identical answers at fixed work. Release
# 0.7.0 adds only the opt-in Python module fixed_route; every earlier call answers as in 0.6.2.
COMPLETED_STOP = (
    " A kernel search that ends on its own before any limit reports stop_reason 'completed', "
    "which is not a proof. Only stop_reason 'proved' certifies optimality.")
TIME_ONLY_SEARCH = (
    " For a time-only search pass max_moves=None with finite positive seconds and a validation reserve. "
    "Use an explicit integer work limit for reproducible fixed-work tests.")
# From scheduling-craft 0.2.0 the wheels contain a native search for these twelve models. In 0.1.1
# the searches were Cargo features only. Whether a search runs depends on the input and limits.
NATIVE_SEARCH_IDS = frozenset((
    "baggage", "crew-recovery", "crew-roster", "cyclic-berth", "gantry", "lot-sizing", "personal-roster",
    "quay-calls", "robust-appointments", "shift-roster", "surgery", "vehicle-crew"))
NATIVE_SEARCH = (
    " In this release the same call can also run a native search for this model, depending on the "
    "input and limits. It returns before the time limit but can use most of it, so pass only the time left "
    "after the validation reserve. stop_reason 'completed' means that the search ended on its own, "
    "not that the schedule is optimal.")
# scheduling-craft 0.3.0 charges each lot-sizing simplex pivot as a move (work accounting
# version 2), so a fixed move cap allows less search than with 0.2.0. Time-only calls are not
# affected by the accounting. 0.4.0 and 0.5.0 keep this.
PIVOT_WORK = (
    " From scheduling-craft 0.3.0 on, lot sizing counts each simplex pivot as a move, so a fixed "
    "max_moves cap allows less search than in 0.2.0 and can change the answer. Use the time-only "
    "form, max_moves=None, which this accounting does not affect.")
RELEASE_NOTES = {
    ("divisible-delivery-pickup", "0.5.0"): DUAL_SEARCH,
    ("divisible-delivery-pickup", "0.6.0"): DUAL_SEARCH,
    ("divisible-delivery-pickup", "0.6.1"): DUAL_SEARCH,
    ("divisible-delivery-pickup", "0.6.2"): DUAL_SEARCH,
    ("divisible-delivery-pickup", "0.7.0"): DUAL_SEARCH,
    ("scheduling-craft", "0.5.0"): TIME_ONLY_SEARCH,
    ("scheduling-craft", "0.4.0"): TIME_ONLY_SEARCH,
    ("scheduling-craft", "0.2.0"): TIME_ONLY_SEARCH,
    ("scheduling-craft", "0.1.1"): TIME_ONLY_SEARCH,
    ("scheduling-craft", "0.1.0"): (
        " The default max_moves of one million can end a search long before the time limit. "
        "Scale max_moves with the budget, for example two million per second of remaining "
        "time, and test result.stop_reason: 'work_limit' with time left means the cap was too "
        "low, so continue from result.solution with scheduling_craft.improve."),
}
# LP-IP-craft 0.39.0 adds sparse cliques, a graph colouring mode and a stop reason. These notes
# follow the usage text of their guide.
KERNEL_NOTES = {
    ("binary-selection", "0.39.0"): COMPLETED_STOP,
    ("quadratic-selection", "0.39.0"): COMPLETED_STOP,
    ("binary-clique", "0.39.0"): (
        " For more than 32,768 vertices, up to two million, pass clique_mode='sparse' to SelectionModel; "
        "it stores adjacency lists. With quadratic edge weights in sparse mode the result has bound None "
        "and claims no optimality." + COMPLETED_STOP),
    ("binary-assignment", "0.39.0"): (
        " For pure graph colouring, where every vertex takes one colour, any colour is allowed, adjacent "
        "vertices differ and the number of colours used is minimized, use AssignmentModel(n, n, "
        "open_costs=[1] * n, conflicts=edges) and solve_assignment(model, mode='colouring', "
        "limits=AssignmentLimits(time_limit_seconds=remaining)). Its stop_reason is 'proved' only when "
        "the colour count equals diagnostics['lower_bound']. Selective colouring, one vertex per cluster, "
        "is outside this mode." + COMPLETED_STOP),
    ("graph-colouring", "0.39.0"): COMPLETED_STOP,
}
# LP-IP-craft 0.41.0 adds only the opt-in modules neighbourhood.repair_backbone (0.40.0) and
# perishable. Its solver is that of 0.39.0, so its guides read as with 0.39.0.
KERNEL_NOTES.update({(identifier, "0.41.0"): note for (identifier, version), note in list(KERNEL_NOTES.items())
                     if version == "0.39.0"})
# LP-IP-craft 0.42.0 changes only the opt-in module perishable (starting_plan, lp_start) and adds
# perishable_lp. Its native solver equals that of 0.41.0, so its guides read as with 0.41.0.
KERNEL_NOTES.update({(identifier, "0.42.0"): note for (identifier, version), note in list(KERNEL_NOTES.items())
                     if version == "0.41.0"})
# LP-IP-craft 0.44.0 adds only opt-in inventory functions: perishable.evaluate_batch,
# perishable_quantity and perishable_dp. Every earlier call answers as in 0.42.0. 0.43.0 was not published.
KERNEL_NOTES.update({(identifier, "0.44.0"): note for (identifier, version), note in list(KERNEL_NOTES.items())
                     if version == "0.42.0"})
SELECTION = (
    " Use lp_ip_craft.solve_selection with SelectionLimits(time_limit_seconds=remaining, "
    "max_work=work) and start as selected IDs. Decode result.selected_ids and check through "
    "model.check. Row and edge indices are positions even when results use custom IDs."
)
GUIDES = {
    "darp-routing": (("vrp-craft", ("0.7.0", "0.6.2", "0.6.1", "0.6.0")),
        "Use vrp_craft.darp for a homogeneous fleet with colocated depots, Euclidean travel time and cost, "
        "and a common ride limit and route duration. Map pickup i to 1..n, its delivery to i+n, "
        "depots to 0 and 2n+1, and include signed integer loads, service durations and service-start windows. "
        "Pass the checked floor as warm_start to darp.solve with workers=1 and time_limit=remaining; "
        "paths are keyed by zero-based vehicle strings and include both depots even when idle. "
        "Enable master=True only when highspy is declared and time remains for a route-pool solve. "
        "Keep the floor on None. Validate with darp.validate_solution, map original IDs back and independently "
        "recompute pairing, precedence, load, windows, duration, distance and ride time from pickup end to delivery start."),
    "period-routing": (("highspy", PERIOD_ROUTING_HIGHS_PINS),
        "Build and check a floor serving every customer in each period where replenishment is needed, "
        "using dedicated routes where fleet and capacity permit and merging or moving visits where necessary. "
        "Use HiGHS for upper-level visit days and quantities, with inventory balance, production and "
        "storage capacities, and a route-cost estimate per visit and period. Route each period separately "
        "using a checked constructor or, when declared and compatible, the tour oracle for a fixed "
        "single-vehicle subset or vrp_craft.solve with max_routes set to the fleet limit. "
        "Feed route insertion and removal costs back into the visit estimates, repeat within budget, "
        "and keep the best complete checked plan. Optionally collect feasible routes and run bounded "
        "set partitioning within a period for fixed visits and quantities. Model stochastic demand, "
        "multi-plant production set-ups or maritime travel times explicitly before applying this deterministic pattern."),
    "tour-oracle": (("vrp-craft", ("0.7.0", "0.6.2", "0.6.1", "0.6.0", "0.5.0")),
        "For a fixed subset and a single depot, build vrp_craft.Instance.from_matrix once using a symmetric "
        "integer matrix with the depot in position zero and integer IDs, demands and capacity. "
        "Use vrp_craft.solve(instance, exact_routes=1, iterations=20, threads=1) for short fixed-work calls; "
        "when wall time governs, replace iterations with time_limit=remaining. Accept only result.feasible "
        "with one route passing vrp_craft.check(instance, result.routes, exact_routes=1) and original-unit "
        "verification. Cache checked results by frozenset of customers within an immutable depot, cost and "
        "load profile. The route count is exact; the tour cost is heuristic."),
    "routing-dimensions": (("ortools", ("9.15.6755",)),
        "Use RoutingIndexManager and RoutingModel with integer travel costs, and add a Time dimension "
        "using transit equal to travel plus service at its origin, slack for waiting, and original "
        "service-start windows on CumulVar. Add a signed-load dimension with AddDimensionWithVehicleCapacity. "
        "For each request use AddPickupAndDelivery, constrain VehicleVar equality and pickup Time CumulVar "
        "less than or equal to delivery Time CumulVar; enforce strict visit order separately for zero-time "
        "arcs. Apply SetPickupAndDeliveryPolicyOfAllVehicles with PICKUP_AND_DELIVERY_LIFO or "
        "PICKUP_AND_DELIVERY_FIFO when required. Bound ride time by delivery start minus pickup end and "
        "use SetSpanUpperBoundForVehicle for route duration. For an optional pair, link both ActiveVar values, "
        "guard pair time inequalities by activity, and add singleton disjunctions with the penalty on "
        "one endpoint and zero on the other. For optional single visits with prizes, use one "
        "AddDisjunction penalty equal to the forfeited prize per visit when minimizing travel plus "
        "forfeited rewards. Try PARALLEL_CHEAPEST_INSERTION then GUIDED_LOCAL_SEARCH with a time_limit; "
        "pass a representable checked floor through ReadAssignmentFromRoutes and SolveFromAssignmentWithParameters. "
        "Recheck pairing, route order, loads, windows, optional coverage, and ride or duration limits in original units."),
    "divisible-delivery-pickup": (ROUTING,
        "Map to matrix JSON for vrp_craft.vrpddp.solve(data, time_limit=remaining, workers=1, "
        "warm_start=mapped_floor). Leave master and pricing disabled. Use validate_solution "
        "on the mapped output, and check depot, separate delivery/pickup coverage, per-leg load "
        "and total route cost when mapping back."),
    "pyvrp-routing": (("pyvrp", PYVRP_PINS),
        "Use pyvrp.Model. Create one location per depot and per client with add_location(x, y) and pass it "
        "as the first argument of add_depot or add_client; in 0.14.1 neither takes coordinates. "
        "Use add_client with delivery, "
        "service_duration, tw_early and tw_late for each service visit. For a penalty on omission set "
        "required=False and prize to that penalty in objective units. Keep mandatory clients required. "
        "Set each add_vehicle_type's num_available, capacity, start_depot, end_depot and shift_duration. "
        "For an unlimited fleet of independent routes, one vehicle per eligible client is a safe cap. "
        "Use directed add_edge calls between locations with integer distance and duration, scaling and rounding to preserve "
        "the checker contract. Confirm the cost coefficients, service-start windows and route duration convention. "
        "For a single vehicle type, map a checked floor to zero-based client lists in insertion order, "
        "build warm = pyvrp.Solution(model.data(), lists) and pass initial_solution=warm only if "
        "warm.is_feasible(). Call model.solve(stop=pyvrp.stop.MaxRuntime(budget), display=False) "
        "with time reserved for startup, "
        "conversion and validation. Require result.is_feasible(). Decode result.best.routes() using "
        "route.vehicle_type(), route.start_depot(), route.end_depot() and activity.idx for activities where "
        "activity.is_client() is true. Keep separate depot and client index maps in model insertion order."),
    "rich-routing": (ROUTING,
        "Use vrp_craft.rich.Problem, Task, Mode, Vehicle and Visit. Map separate travel cost "
        "and time, each vehicle’s depot and capacity, and edge orientations with Network "
        "where applicable. Budgeted(gamma, deviations) adds the largest demand deviations per "
        "route up to integer gamma. Scenarios(loads) checks each full task-load vector plus "
        "nominal capacity. Use solve(problem, time_limit=remaining, max_work=work, warm=plan, until_limit=True). "
        "Require outcome.plan and run check(problem, outcome.plan)."),
    "fixed-job-shop": (SCHEDULING,
        "Use scheduling_craft.shop.JobShop with zero-based machines and ordered per-job "
        "operations. Decode starts by job and operation. Check release, precedence, machine "
        "nonoverlap and weighted tardiness."),
    "duty-partition": (SCHEDULING,
        "Use scheduling_craft.roster.DutyPartition with indexed trips and fixed duty "
        "columns. Decode selected duty positions, check exactly one cover per trip and sum "
        "original duty costs."),
    "parallel-completion": (SCHEDULING,
        "Use scheduling_craft.parallel.WeightedCompletion with job-by-machine processing "
        "times and job weights. Recover machine assignment and sequence, and recompute the "
        "weighted sum of completion times."),
    "parallel-load": (SCHEDULING,
        "Use scheduling_craft.parallel.LoadBalance with one duration per job shared by all "
        "machines. Decode assignment and recompute the Euclidean norm of load deviations divided by mean load."),
    "project-rcpsp": (SCHEDULING,
        "Use scheduling_craft.project.MultimodeRCPSP. Map project source/sink, successor "
        "positions, durations and mode demands. Check renewable overlap loads and total "
        "nonrenewable usage. Recompute total project delay above release-adjusted critical "
        "paths, with makespan as tie-break."),
    "project-calendar": (SCHEDULING,
        "Use scheduling_craft.project.CalendarProject. Preserve signed start lags, indexed "
        "resource period budgets and deadline semantics, and verify start_times across "
        "period boundaries. Recompute sink start."),
    "shift-roster": (SCHEDULING,
        "Use scheduling_craft.roster.ShiftRoster for staffing deviations and request "
        "penalties. Preserve roster day/shift/worker order, shift minutes, forbidden "
        "successions and request weights when decoding assignments."),
    "nurse-roster": (SCHEDULING,
        "Use scheduling_craft.roster.NurseScheduling. Preserve day/shift/skill demand order, "
        "minimum versus optimal demand, eligibility, history, forbidden successions, "
        "weekends and penalty weights."),
    "binary-selection": (LINEAR,
        "Use lp_ip_craft.SelectionModel with costs, sense, Row constraints and conflicts. "
        "A conflict pair forbids simultaneous selection. Preserve signed row bounds."),
    "binary-clique": (LINEAR,
        "Use lp_ip_craft.SelectionModel(weights, sense='maximize', clique_edges=edges) with nonnegative "
        "vertex weights and no extra rows or quadratic terms. Edges are compatible pairs. "
        "For an independent set, supply the complement graph if its construction fits the "
        "budget, or use conflicts in ordinary selection."),
    "graph-colouring": (("lp-ip-craft", ("0.44.0", "0.42.0", "0.41.0", "0.39.0")),
        "Use this only when every vertex takes one colour, every colour is allowed for every vertex, "
        "adjacent vertices must differ and the objective is the number of colours used. Map vertex IDs to "
        "0..n-1, drop duplicate edges and stop on a self-loop, which admits no colouring. The model takes "
        "1 to 1,000,000 vertices; answer an empty graph directly. Build "
        "lp_ip_craft.AssignmentModel(n, n, open_costs=[1] * n, conflicts=edges) and call "
        "solve_assignment(model, start=colours, mode='colouring', limits=AssignmentLimits("
        "time_limit_seconds=remaining)), where colours is the checked floor as a zero-based colour per vertex. "
        "Count building the edge list in the budget. result.assignment holds a colour per vertex, or None; "
        "keep the floor if it is None or uses more colours. Relabel the colours used in the output's "
        "convention, for example 0..k-1 by first use, then recount the colours and recheck every edge. "
        "Its stop_reason is 'proved' only when the colour count equals diagnostics['lower_bound'], "
        "which can be None after a very short search. "
        "mode='colouring_tabu' runs the same search without crossover. Selective, weighted, sum, "
        "equitable, list and precoloured colouring are outside this mode."),
    "binary-assignment": (LINEAR,
        "Use lp_ip_craft.AssignmentModel with per-item eligible bins or a cost matrix, "
        "item-by-dimension weights, bin-by-dimension capacities and any opening costs. "
        "Item weights must be independent of the chosen bin. Conflicts forbid sharing a bin. Pass a bin ID per item to solve_assignment(model, start=assignment, "
        "limits=AssignmentLimits(time_limit_seconds=remaining, max_work=work)). None requires "
        "an optional item in a complete assignment. Check result.assignment with model.check."),
    "cardinality-qp": (("highspy", CARDINALITY_QP_HIGHS_PINS),
        "Confirm convex minimization and that fixing positions to zero respects their bounds. "
        "Maintain a feasible support of at most k positions. On that support use highspy.Highs.passHessian "
        "with one triangle of the positive semidefinite Hessian for 0.5*x^T Q x, preserving linear constraints. "
        "Retain the best checked vector and try swapping one active position for one inactive position. "
        "Recheck the original cardinality, bounds, linear rows and objective. A fixed-support proof is local."),
    "quadratic-selection": (LINEAR,
        "Use lp_ip_craft.SelectionModel(costs, sense=sense, quadratic=terms) with (i, j, q) adding q*x_i*x_j. "
        "Emit each unordered pair once with its total coefficient (sum both entries for "
        "x^T Q x), and fold diagonal terms into linear costs because x_i^2=x_i. "
        "Use the kernel's incremental flip gains and swaps against blocking items. "
        "Recompute the original objective after decoding."),
    "partition-repair": (LINEAR,
        "Use lp_ip_craft.PartitionSnapshot.from_model(model, model_id=name) on a unit binary exact-cover "
        "minimization model with stable IDs. Pass a verified complete start by ID to "
        "solve_partition, with PartitionLimits(time_limit_seconds=remaining, max_work=work). "
        "Set residual_fallback=True in PartitionLimits for bounded residual MIP after an exact repair hits "
        "its node limit. Match result revision and IDs, count each row exactly once, and "
        "fall back to the floor or a bounded native solve of the original model."),
    "scenario-recourse": (LINEAR,
        "Use lp_ip_craft.decomposition.Scenario and ScenarioRecourse for continuous "
        "minimizing recourse with probabilities summing to one and bounds shifted by "
        "technology times first-stage x. Consider extensive_form with a bounded native "
        "solve, or benders with deadline_seconds and a valid theta_lower. Integer first "
        "stages need a bounded master_solver for Benders. Recheck nonanticipativity and "
        "all scenario feasibility and weighted costs via bounded original-model checks, "
        "and close recourse sessions."),
    "budgeted-robust": (LINEAR,
        "Use expanded, mapping = lp_ip_craft.decomposition.budget_counterpart(model, uncertain) for one-sided <= rows with "
        "nonnegative uncertain variables. Use uncertain[row] = (deviations, gamma) with one deviation per stored CSR entry and "
        "integer gamma. Solve the expanded model with backend='native' and a time limit, "
        "project to original variables and independently add the largest gamma adverse "
        "deviation products to each nominal row activity."),
    "repeated-lp": (LINEAR,
        "Use one lp_ip_craft.LpSession context manager for the continuous model, with "
        "apply(edits, expected_revision=session.revision) and solve(SessionLimits("
        "time_limit_seconds=remaining)). Use stable row/column IDs in edits and preserve "
        "the basis across compatible revisions. Allow cold solves when reuse fails. Map "
        "the current revision result and check result.result.candidate against the current model."),
}
GUIDES.update({
    strategy.id: ((SCHEDULING[0], SCHEDULING_GUIDE_PINS), strategy.guide)
    for strategy in SCHEDULING_STRATEGIES
})
OPTIONAL_SCHEDULING = frozenset(strategy.id for strategy in SCHEDULING_STRATEGIES if strategy.optional_mip)
NEW_SCHEDULING_IDS = frozenset(strategy.id for strategy in SCHEDULING_STRATEGIES)


def candidate_guides(strategies: dict, packages: list[str], *, seconds=None, features=(), confidence=None, legacy=False,
                     policy_version=None) -> list[dict]:
    """Select guides in portfolio order, using the request's own declarations."""
    if policy_version is not None:
        if policy_version not in (guide_policy.PRE_PR19, guide_policy.PR19, guide_policy.CURRENT):
            raise ValueError(f"Unsupported guide_policy_version: {policy_version!r}")
        legacy = policy_version == guide_policy.PRE_PR19
    elif guide_policy.FIELD in strategies:
        guide_policy.resolve(strategies)
    declared = package_declarations(packages)
    guides = []
    for strategy in [strategies["primary"], *strategies["alternatives"]]:
        identifier = strategy.get("id")
        if identifier not in GUIDES:
            continue
        (backend, versions), guidance = GUIDES[identifier]
        pin = declared.get(backend)
        version = None if pin is None else pin.lower().removeprefix("v")
        if strategy.get("backend") != backend or version not in versions:
            continue
        if identifier in OPTIONAL_SCHEDULING and not declared.keys() >= set(MIP_PACKAGES):
            continue
        release_note = RELEASE_NOTES.get((identifier, version), "")
        if legacy or release_note != DUAL_SEARCH:
            guidance += release_note
        else:
            guidance += SINGLE_WORKER_SEARCH
        if identifier in ("partition-repair", "scenario-recourse", "budgeted-robust"):
            guidance += (" For a direct solve use lp_ip_craft.solve(model, backend='native', "
                         "backend_options=lp_ip_craft.NativeOptions(time_limit_seconds=remaining)). "
                         "The default backend is dummy. Require a checked result.candidate.")
        if (identifier == "robust-appointments" and declared.keys() >= set(MIP_PACKAGES)
                and (legacy or (seconds is not None and seconds >= 60 and confidence == "high"
                                and declared.get("highspy") in second_process_pins(identifier, version)))):
            guidance += (" For coupled continuous witnesses, use "
                         "scheduling_craft.robust_appointments_opt.solve(problem, seconds=remaining).")
        if identifier == "flexible-job-shop" and seconds is not None:
            if version in TIME_ONLY:
                pass  # Time-only guidance below replaces the integer work estimate.
            elif seconds <= SHORT_LIMIT:
                guidance += " Set work=max(1, int(2_000_000 * remaining)) for the short time class."
            else:
                guidance += " Set work=max(20_000_000, int(2_000_000 * remaining)) for the longer time class."
            if legacy and seconds >= 60 and "ortools" in declared and "preemption" not in features:
                guidance += (" If preemption_allowed is False and a second worker is available, "
                             "use scheduling_craft.flexible_cp.solve in its separate worker process "
                             "with a reserved deadline and keep the better checked schedule.")
            if not legacy:
                if "preemption" in features:
                    guidance += " CP-SAT omitted because the model uses preemption."
                else:
                    guidance += alternative(
                        declared, seconds, confidence, "ortools", ("9.15.6755",), "CP-SAT",
                        "nonpreemptive flexible job shops", "Check preemption_allowed is False.",
                        " Use scheduling_craft.flexible_cp.solve in a separate process.")
        if not legacy and identifier in SECOND_PROCESS:
            guidance += alternative(declared, seconds, confidence, *external_strategy(identifier, version))
        if (legacy and identifier in SECOND_PROCESS and seconds is not None and seconds >= 60
                and (identifier in NEW_SCHEDULING_IDS or version in TIME_ONLY)):
            package, _, solver, scope = SECOND_PROCESS[identifier]
            if declared.get(package) in second_process_pins(identifier, version):
                guidance += (f" For {scope}, consider {solver} in a second process if a worker is free. "
                             "Give each worker one thread and the same deadline with a validation reserve. "
                             "Use only a formulation preserving all constraints and keep the better checked schedule.")
        if backend == SCHEDULING[0] and identifier not in OPTIONAL_SCHEDULING:
            search = SCHEDULE_SEARCH
            if version in TIME_ONLY:
                search = search.replace("max_moves=work", "max_moves=None")
            guidance += search + RELEASE_NOTES.get((backend, version), "")
            if version in ("0.2.0", "0.4.0", "0.5.0") and identifier in NATIVE_SEARCH_IDS:
                guidance += NATIVE_SEARCH
            if version in ("0.4.0", "0.5.0") and identifier == "lot-sizing":
                guidance += PIVOT_WORK
        if identifier == "binary-selection":
            pins = BINARY_SELECTION_HIGHS_PINS.get(version, ())
            if not legacy:
                guidance += alternative(
                    declared, seconds, confidence, "highspy", pins, "HiGHS",
                    "one capacity row with conflicts and at most 500 items",
                    "Give HiGHS up to 30% of the available search time first. Check its incumbent and "
                    "pass selected IDs as start to the kernel for the remaining budget.", min_seconds=0,
                    in_process=True)
            elif declared.get("highspy") in pins:
                guidance += (" For one capacity row with conflicts and at most 500 items, give HiGHS up to "
                             "30% of the available search time first. Check its incumbent and pass selected "
                             "IDs as start to the kernel for the remaining budget. Keep the better checked answer.")
        if identifier in ("binary-selection", "binary-clique", "quadratic-selection"):
            guidance += SELECTION
        guidance += KERNEL_NOTES.get((identifier, version), "")
        guides.append(dict(id=identifier, backend=backend, version=version, guidance=guidance + " " + COMMON))
    return guides
