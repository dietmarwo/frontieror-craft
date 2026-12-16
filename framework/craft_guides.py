"""API guidance for exact declared versions, without importing the packages."""

from portfolio import package_declarations


# Each backend lists the exact pins its guides were checked against, newest first.
# Guidance for an older pin stays byte-identical, so recorded requests replay.
ROUTING = ("vrp-craft", ("0.6.0", "0.5.0", "0.4.0"))
SCHEDULING = ("scheduling-craft", ("0.1.0", "0.1.0a4"))
LINEAR = ("lp-ip-craft", ("0.37.0",))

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
# Release 0.6.0 adds only opt-in experiments that did not beat strategy='dual', and every
# 0.5.0 call behaves identically, so its guide carries the 0.5.0 text unchanged.
RELEASE_NOTES = {
    ("divisible-delivery-pickup", "0.5.0"): DUAL_SEARCH,
    ("divisible-delivery-pickup", "0.6.0"): DUAL_SEARCH,
    ("scheduling-craft", "0.1.0"): (
        " The default max_moves of one million can end a search long before the time limit. "
        "Scale max_moves with the budget, for example two million per second of remaining "
        "time, and test result.stop_reason: 'work_limit' with time left means the cap was too "
        "low, so continue from result.solution with scheduling_craft.improve."),
}
SELECTION = (
    " Use lp_ip_craft.solve_selection with SelectionLimits(time_limit_seconds=remaining, "
    "max_work=work) and start as selected IDs. Decode result.selected_ids and check through "
    "model.check. Row and edge indices are positions even when results use custom IDs."
)
GUIDES = {
    "divisible-delivery-pickup": (ROUTING,
        "Map to matrix JSON for vrp_craft.vrpddp.solve(data, time_limit=remaining, workers=1, "
        "warm_start=mapped_floor). Leave master and pricing disabled. Use validate_solution "
        "on the mapped output, and check depot, separate delivery/pickup coverage, per-leg load "
        "and total route cost when mapping back."),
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
    "binary-assignment": (LINEAR,
        "Use lp_ip_craft.AssignmentModel with per-item eligible bins or a cost matrix, "
        "item-by-dimension weights, bin-by-dimension capacities and any opening costs. "
        "Item weights must be independent of the chosen bin. Conflicts forbid sharing a bin. Pass a bin ID per item to solve_assignment(model, start=assignment, "
        "limits=AssignmentLimits(time_limit_seconds=remaining, max_work=work)). None requires "
        "an optional item in a complete assignment. Check result.assignment with model.check."),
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


def candidate_guides(strategies: dict, packages: list[str]) -> list[dict]:
    """Select guides in portfolio order, using the request's own declarations."""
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
        guidance += RELEASE_NOTES.get((identifier, version), "")
        if identifier in ("partition-repair", "scenario-recourse", "budgeted-robust"):
            guidance += (" For a direct solve use lp_ip_craft.solve(model, backend='native', "
                         "backend_options=lp_ip_craft.NativeOptions(time_limit_seconds=remaining)). "
                         "The default backend is dummy. Require a checked result.candidate.")
        if backend == SCHEDULING[0]:
            guidance += SCHEDULE_SEARCH + RELEASE_NOTES.get((backend, version), "")
        if identifier in ("binary-selection", "binary-clique", "quadratic-selection"):
            guidance += SELECTION
        guides.append(dict(id=identifier, backend=backend, version=version, guidance=guidance + " " + COMMON))
    return guides
