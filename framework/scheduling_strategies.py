"""Strategy contracts for scheduling-craft 0.1.0 to 0.5.0."""

from dataclasses import dataclass


SCHEDULING_GUIDE_PINS = ("0.1.0", "0.1.1", "0.2.0", "0.4.0", "0.5.0")
MIP_PACKAGES = ("numpy", "scipy", "highspy")


@dataclass(frozen=True)
class SchedulingStrategy:
    id: str
    family: str
    method: str
    requires: tuple[str, ...]
    supports: tuple[str, ...]
    guide: str
    optional_mip: bool = False


STRATEGIES = (
    SchedulingStrategy(
        "bus-timetable", "scheduling", "Timetable selection and bus rotations",
        ("candidate_departures", "line_headways", "vehicle_rotation"),
        ("single_depot", "unlimited_fleet", "time_windows", "route_duration"),
        "Use scheduling_craft.transit.BusTimetable with zero-based line, terminal and candidate-trip indices. "
        "Use one integer unit for travel and dwell, and retain the first and last eligibility flags and "
        "increasing main-stop times. Decode routes as candidate-trip positions and check unique trips, line "
        "headways and depot and terminal connections. Recompute squared headway deviation and fleet costs.",
    ),
    SchedulingStrategy(
        "rail-timetable", "scheduling", "Capacity-constrained rail departure times",
        ("passenger_queue", "piecewise_arrivals", "fixed_service_count"),
        ("time_windows",),
        "Use scheduling_craft.transit.RailTimetable with consecutive equal-length rate periods starting at time zero. "
        "Decode chronological departures strictly before the horizon and check headways between consecutive trains. "
        "Board up to capacity and carry the remaining queue across intervals. Recompute waiting using each interval "
        "length times its starting queue plus half its integrated arrivals inside the same multiplier, including "
        "the initial and terminal intervals.",
    ),
    SchedulingStrategy(
        "vehicle-crew", "scheduling", "Integrated vehicle blocks and crew pieces",
        ("vehicle_rotation", "crew_pieces"),
        ("single_depot", "multiple_depots", "unlimited_fleet", "route_duration", "time_windows", "exact_partition",
         "fixed_timed_trips", "same_home_depot"),
        "Use scheduling_craft.transit.VehicleCrew with trip positions and depot locations indexing the travel matrix. "
        "Preserve vehicle routes, their home depots and the one- or two-piece duty decomposition. Check each "
        "trip and piece is covered once, and verify depot travel, breaks, sign-on and sign-off, and duty limits. "
        "Recompute the total number of vehicles and duties.",
    ),
    SchedulingStrategy(
        "crew-recovery", "scheduling", "Recovery of existing crew duties",
        ("existing_duties", "crew_transfers"),
        ("time_windows", "release_dates", "precedence", "optional_jobs"),
        "Use scheduling_craft.roster.CrewRecovery with zero-based tasks and stations, integer minutes and directed taxis. "
        "Decode completions in original duty order and recheck licenses, timings and the return to base or eligible relief. "
        "Recompute duty changes, new task and transfer costs, one taxi charge per duty and the penalty "
        "for each task with zero coverage.",
    ),
    SchedulingStrategy(
        "baggage", "scheduling", "Baggage handling and peak threshold minimization",
        ("carousel_assignment", "baggage_storage", "peak_thresholds"),
        ("time_windows", "release_dates"),
        "Use scheduling_craft.terminal.Baggage with zero-based periods, carousel positions and flight positions. "
        "Preserve carousel, station count, handling and depletion starts and threshold indicators. "
        "Reconstruct per-flight stock, belt load and parking and station usage over half-open handling intervals. "
        "Check each inclusive peak interval and sum the penalties of the threshold indicators.",
    ),
    SchedulingStrategy(
        "lock-quay", "scheduling", "Geometric lockages and berth queues",
        ("lockage", "berth_queues", "geometric_mooring"),
        ("geometric_packing", "time_windows", "release_dates", "unsupported_scheduling_objective"),
        "Use scheduling_craft.terminal.LockQuay with ship and berth list positions and null handling times for "
        "ineligible berths. Preserve ordered lockages, ship coordinates and wall or neighbor moorings, and "
        "berth queue order. Recheck geometry, lock spacing and earliest berth service times. "
        "Recompute flow time or the configured position-weighted berth cost, plus transshipment penalties.",
    ),
    SchedulingStrategy(
        "gantry", "scheduling", "Cooperative cranes on a shared track",
        ("shared_crane_track", "crane_handover", "crane_trajectory"),
        ("makespan", "precedence", "time_windows", "release_dates", "optional_jobs"),
        "Use scheduling_craft.terminal.Gantry with integer slots from zero through end_slot and service lengths in ticks. "
        "Decode both cranes' positions at every tick and preserve all lifts, drops and transfer timing. "
        "Check movement, separation, service boundaries, seaside pickup order and required outbound deadlines. "
        "Recompute the last seaside delivery completion.",
    ),
    SchedulingStrategy(
        "crane-profile", "scheduling", "Berth placements with shift crane profiles",
        ("berth_placement", "shift_crane_profiles", "pooled_cranes"),
        ("time_windows", "release_dates", "machine_eligibility"),
        "Use scheduling_craft.terminal.CraneProfile with zero-based berth, start step and profile positions. "
        "Reconstruct the first partial shift and every subsequent full profile shift. "
        "Check half-open start and berth windows, occupancy and shared crane capacity across berths. "
        "Recompute the weighted deviations from the preferred berth and start.",
    ),
    SchedulingStrategy(
        "lot-sizing", "inventory", "Fractional production and setup carryover",
        ("production_lots", "setup_carryover", "stock_balance"),
        ("divisible", "parallel_machines", "nonidentical_machines", "setup_times", "machine_eligibility", "multidimensional"),
        "Use scheduling_craft.project.LotSizing with item-by-period demand, machine-by-period capacities and "
        "zero-based predecessor and successor item positions in the setup matrices. Preserve ordered lots and initial "
        "machine states across periods. Check opening-state setup limits and minimum run sizes through each change "
        "or horizon end. Recompute inventory balances, require zero ending stock, and sum holding and changeover costs.",
    ),
    SchedulingStrategy(
        "robust-appointments", "scheduling", "Appointment sequencing with a sparse robust witness",
        ("appointment_order", "robust_witness_rows"),
        ("robust", "divisible", "time_windows", "precedence", "scenarios", "stochastic", "continuous_recourse",
         "two_stage", "unrecognized_uncertainty", "budgeted_rows", "budgeted_uncertainty"),
        "Use scheduling_craft.scenario.RobustAppointments with the derived sparse linear counterpart and zero-based "
        "assignment, time and integer column positions. Preserve the patient order, nondecreasing times and every "
        "witness column. Check assignment and time links, bounds and all rows, then recompute the supplied "
        "linear objective and its offset.",
    ),
    SchedulingStrategy(
        "grid-investment", "scheduling", "Generation, storage and grid investments with cyclic operations",
        ("capacity_expansion", "cyclic_power_dispatch"),
        ("divisible", "thermal_commitment", "thermal_dispatch", "unsupported_scheduling_objective"),
        "Use scheduling_craft.grid_opt.GridInvestment with zero-based zones and hour offsets within weighted "
        "representative periods. Preserve capacity increments and retirements and dispatch, storage and signed line "
        "flows. Call grid_opt.solve with seconds inside the deadline and pass its solution to grid_opt.check. "
        "Recompute cyclic operation, balances, policy slack and annualized investment and operating cost.",
        optional_mip=True,
    ),
    SchedulingStrategy(
        "cluster-investment", "scheduling", "Clustered thermal capacity expansion and dispatch",
        ("capacity_expansion", "cyclic_power_dispatch", "physical_unit_size"),
        ("divisible", "thermal_commitment", "thermal_dispatch", "unsupported_scheduling_objective"),
        "Use scheduling_craft.grid_opt.ClusterInvestment and keep physical thermal unit sizes distinct from investment "
        "increments. Index zones and cyclic hours from zero and keep the separate storage energy and power decisions. "
        "Call grid_opt.solve with seconds inside the deadline and pass its solution to grid_opt.check. Recompute "
        "commitment and ramps, storage and network balances, and annualized investment, operating and policy costs.",
        optional_mip=True,
    ),
    SchedulingStrategy(
        "expansion-tree", "scheduling", "Capacity expansion on a scenario tree with dispatch",
        ("capacity_expansion", "investment_tree", "node_dispatch"),
        ("scenarios", "stochastic", "two_stage", "continuous_recourse", "integer_recourse", "divisible",
         "cyclic_power_dispatch", "thermal_commitment", "thermal_dispatch", "unsupported_scheduling_objective"),
        "Use scheduling_craft.energy.ExpansionTree with supplied asset IDs, parent-first nodes and unconditional "
        "probabilities. Preserve node build arrays and the hour-by-asset blocks for each representative day "
        "scenario. Estimate size with witness_entries, run problem.solve with seconds inside the deadline and "
        "check the returned witness with problem.check. Recompute inherited builds, dispatch feasibility and "
        "expected investment and operating costs.",
        optional_mip=True,
    ),
    SchedulingStrategy(
        "gas-power", "scheduling", "Joint gas and power dispatch with commitment",
        ("gas_network", "gas_power_coupling", "dc_power_balance"),
        ("divisible", "nonlinear", "thermal_commitment", "thermal_dispatch", "unsupported_scheduling_objective"),
        "Use scheduling_craft.energy.GasPower and preserve asset IDs and one-based periods, with period zero "
        "reserved for initial commitment and generation. Call problem.solve(seconds, seed=...) and audit the "
        "returned decisions with problem.check. Recompute nodal balances, original fuel and pipeline relations, "
        "commitment and weighted power and gas costs.",
        optional_mip=True,
    ),
    SchedulingStrategy(
        "flexible-job-shop", "scheduling", "Flexible operation scheduling on eligible machines",
        ("job_shop", "machine_eligibility", "makespan"),
        ("precedence", "nonidentical_machines", "preemption", "reentrant_processing"),
        "Use scheduling_craft.shop.Flexible with operations nested in job order and zero-based machine alternatives. "
        "Set preemption_allowed from the modeled constraint and decode by job and operation, keeping all fragments "
        "on the selected machine. Check processing totals, fragment disjointness, precedence and machine occupancy. "
        "Recompute makespan as the latest fragment end.",
    ),
    SchedulingStrategy(
        "compact-tardiness", "scheduling", "Back-to-back weighted tardiness with a hard horizon",
        ("weighted_tardiness", "identical_job_machines", "hard_horizon", "compact_sequences"),
        ("parallel_machines",),
        "Use scheduling_craft.parallel.CompactTardiness and keep zero-based job IDs in each machine sequence. "
        "Reconstruct back-to-back starts at time zero, enforce the horizon and recompute the weighted positive "
        "parts of completion minus due date. For one machine with a horizon equal to total processing time, "
        "consider scheduling_craft.tardiness_beam.solve and read result.beam.optimal before exiting early "
        "on a claim of optimality.",
    ),
    SchedulingStrategy(
        "weighted-tardiness", "scheduling", "Total weighted tardiness with a hard horizon",
        ("weighted_tardiness", "identical_job_machines", "hard_horizon"),
        ("parallel_machines", "voluntary_idle"),
        "Use scheduling_craft.parallel.WeightedTardiness with nonnegative weights and zero-based job IDs. "
        "Preserve machine rows and start times, checking that each job appears once, never overlaps another "
        "on its machine, and completes by the hard horizon. Recompute the sum of weight times positive "
        "completion-minus-due-date.",
    ),
    SchedulingStrategy(
        "late-jobs", "scheduling", "Selection and sequencing of on-time jobs",
        ("late_job_weight", "job_due_dates"),
        ("parallel_machines", "identical_job_machines", "nonidentical_machines", "optional_jobs", "divisible",
         "unsupported_scheduling_objective"),
        "Use scheduling_craft.parallel.LateJobs with due dates and either one duration per job or a complete "
        "row indexed by zero-based machine. Decode zero-based job sequences from time zero and check each "
        "selected job completes by its due date. Recompute the total weight of omitted jobs once each.",
    ),
    SchedulingStrategy(
        "batch-machines", "scheduling", "Parallel capacitated batches with sum of completion times",
        ("batch_machines", "simultaneous_batch", "total_completion"),
        ("parallel_machines", "identical_job_machines", "release_dates", "voluntary_idle", "batch_processing"),
        "Use scheduling_craft.parallel.Batch with identical capacities and one ordered batch sequence per machine. "
        "Preserve batch starts and zero-based job positions. Check that each job runs once, batch sizes fit and "
        "starts respect all releases and earlier batches. Recompute each job's completion from its batch's "
        "longest duration and sum over all jobs.",
    ),
    SchedulingStrategy(
        "permutation-flow-shop", "scheduling", "Permutation flow-shop makespan with optional no-idle flags",
        ("shared_machine_order", "common_job_permutation", "makespan"),
        ("precedence", "no_idle_machines", "compact_sequences", "voluntary_idle", "operation_waiting"),
        "Use scheduling_craft.shop.FlowShop with job rows, machine columns in visiting order and a no_idle flag "
        "for each machine. Preserve zero-based job permutation and completion columns in permutation order. "
        "Check machine occupancy and job precedence and check contiguous processing after the first job on "
        "any no-idle machine. Recompute makespan from the last completion.",
    ),
    SchedulingStrategy(
        "no-wait-flow-shop", "scheduling", "No-wait flow-shop makespan with hard due dates",
        ("shared_machine_order", "no_wait", "job_due_dates", "makespan"),
        ("precedence", "common_job_permutation", "voluntary_idle"),
        "Use scheduling_craft.shop.NoWait with a job-by-machine processing matrix and hard per-job due dates. "
        "Preserve the zero-based sequence and first-machine start times indexed by job. Reconstruct later "
        "starts using duration prefix sums and check machine capacity and each due date. Recompute the latest "
        "job completion.",
    ),
    SchedulingStrategy(
        "peak-resource-cost", "scheduling", "Project completion under paid peak resource provision",
        ("resource_provision", "peak_demand_cost", "project_scheduling"),
        ("precedence", "renewable_resources", "signed_start_lags", "time_windows", "resource_provisioning"),
        "Use scheduling_craft.project.PeakCost with zero-based activities and a zero-duration source and sink. "
        "Encode signed start lags and preserve both start times and resource provisions. Check the deadline and "
        "all lags, sweep starts and finishes to find each resource peak, and price the submitted provision.",
    ),
    SchedulingStrategy(
        "lag-packing", "packing", "Capacitated bin-period assignment with time lags",
        ("period_bins", "signed_start_lags"),
        ("bin_packing", "precedence", "time_windows"),
        "Use scheduling_craft.project.LagPacking and map periods to 1 through the horizon and items and bins "
        "to zero-based positions. Preserve signed lag arcs, including implicit nodes n and n+1 at periods zero "
        "and horizon plus one. Check item placements, per-period limits, bin capacity and lags. Recompute the "
        "number of occupied bin-period pairs.",
    ),
    SchedulingStrategy(
        "line-balance", "scheduling", "Ordered assembly station workloads at a fixed cycle time",
        ("ordered_stations", "fixed_station_count", "station_idle_objective"),
        ("precedence", "time_windows", "load_balance", "fixed_cycle_time"),
        "Use this only if every task has one known time that is the same at every station, every position is a single "
        "station with the same available time, and no sequence has to be decided. "
        "Use scheduling_craft.project.LineBalance with zero-based tasks and stations and a common cycle time. "
        "Preserve inclusive station windows and map tasks back by original ID. Check predecessor stations "
        "and cycle capacity, and subtract the smallest station load, including empty stations, from cycle time.",
    ),
    SchedulingStrategy(
        "u-line", "scheduling", "Assembly station sequencing with cyclic changeovers",
        ("ordered_stations", "fixed_station_count", "cyclic_station_setups", "cycle_time_objective"),
        ("precedence", "setup_times"),
        "Use scheduling_craft.project.ULine with zero-based tasks and nonempty stations in order. Preserve "
        "the task sequence within each station and check precedence across and within stations. Add directed "
        "forward setup times and the last-to-first setup, including on singleton stations, to processing "
        "times. Recompute the maximum station time and verify its cycle-time bounds.",
    ),
    SchedulingStrategy(
        "order-windows", "scheduling", "Contiguous work order windows with shared labor and overtime",
        ("contiguous_order_windows", "work_intensity", "shared_staff_overtime"),
        ("release_dates", "overtime_costs", "unbounded_overtime", "divisible", "weighted_tardiness",
         "unsupported_scheduling_objective", "time_windows"),
        "Use scheduling_craft.project.OrderWindows with zero-based periods, an inclusive finish and continuous "
        "intensity bounds. Preserve each start and contiguous intensity vector in original order and check "
        "intensities sum to one. Recompute shared period loads, overtime beyond regular capacity and "
        "tardiness from the original due dates.",
    ),
    SchedulingStrategy(
        "crew-roster", "scheduling", "Aircrew pairing coverage with fixed activities and flight limits",
        ("aircrew_pairings", "crew_activities", "flight_time_limits"),
        ("time_windows", "optional_jobs"),
        "Use scheduling_craft.roster.CrewRoster with zero-based pairing positions and minutes from Monday "
        "of day zero. Preserve each chronological roster and fixed leaves and reserve blocks. Recheck "
        "qualification, rest windows, carry-in flight minutes and assignment eligibility. Recompute uncovered "
        "pairing minutes using the number of crew required.",
    ),
    SchedulingStrategy(
        "personal-roster", "scheduling", "Skill and shift rostering with personalized work rules",
        ("nurse_roster", "personal_work_rules", "roster_coverage_mode"),
        ("shift_roster",),
        "Use scheduling_craft.roster.PersonalRoster with zero-based shift and skill grids indexed by nurse "
        "and day, using null entries for days off. Preserve the selected coverage mode and verify staffing "
        "and both shared and individual work rules, applying the boundary exemption for short runs. "
        "Recompute penalties for the submitted staffing, preferences, and soft-rule violations.",
    ),
    SchedulingStrategy(
        "unit-commitment", "scheduling", "Single-bus commitment with nameplate reserve",
        ("thermal_commitment", "single_power_bus", "nameplate_reserve"),
        ("thermal_dispatch", "divisible", "unsupported_scheduling_objective"),
        "Use scheduling_craft.energy.UnitCommitment with generator-major online, output and available "
        "matrices indexed from zero. Preserve signed initial on or off durations and the output before "
        "the horizon. Check exact demand, nameplate reserves, dwell and ramp limits. Recompute no-load, "
        "production-segment and downtime-tier startup costs.",
    ),
    SchedulingStrategy(
        "common-commitment", "scheduling", "Shared thermal commitment with separate scenario dispatch",
        ("common_commitment", "scenario_dispatch", "demand_reserve_forecasts"),
        ("thermal_commitment", "thermal_dispatch", "scenarios", "stochastic", "divisible",
         "two_stage", "continuous_recourse", "unsupported_scheduling_objective"),
        "Use scheduling_craft.energy.CommonCommitment with one shared zero-based unit-by-period "
        "on/off schedule and dispatch by scenario. Preserve the initially offline convention and check "
        "every scenario's demand lower bound, reserves and generator transitions. Recompute fixed costs "
        "once and probability-weight the production costs, applying the startup rule for the first period.",
    ),
    SchedulingStrategy(
        "tree-profit", "scheduling", "Expected generation profit on a branching price tree",
        ("single_generator", "price_scenario_tree", "expected_profit", "thermal_commitment"),
        ("scenarios", "stochastic", "divisible", "nonlinear", "thermal_dispatch"),
        "Use scheduling_craft.energy.TreeProfit with zero-based parent-first nodes and unconditional "
        "reach probabilities. Preserve sparse node decisions and defaults, and check commitment and power "
        "transitions on each parent-child edge. Recompute weighted revenues minus all costs. A completed "
        "search-grid result establishes a continuous optimum only with an independent continuous bound.",
    ),
    SchedulingStrategy(
        "scenario-assignment", "scheduling", "Shared facility assignment with scenario start times",
        ("shared_facility_assignment", "scenario_processing_times", "scenario_starts", "makespan"),
        ("scenarios", "stochastic", "release_dates", "two_stage", "integer_recourse"),
        "Use scheduling_craft.scenario.ScenarioAssignment with zero-based job and facility indices, "
        "facility-by-job duration and demand arrays, and nonnegative integer releases. Preserve the single "
        "assignment vector and the separate start-time vectors. Sweep each scenario's facility capacities "
        "and recompute the probability-weighted makespan.",
    ),
    SchedulingStrategy(
        "surgery", "scheduling", "Operating room placement with surgeon calendars",
        ("operating_rooms", "surgeon_calendars", "incision_timing"),
        ("optional_jobs", "time_windows", "overtime_costs", "machine_eligibility"),
        "Use scheduling_craft.scenario.Surgery with zero-based patients, rooms, surgeons, days and "
        "hospitals. Preserve room, surgeon and incision time for each case. Check the room and surgeon "
        "intervals, qualifications, due days, mandatory cases and overtime limits. Recompute opening, "
        "deployment and overtime charges and deduct optional patient rewards.",
    ),
    SchedulingStrategy(
        "surgery-recourse", "scheduling", "Shared operating room plans with cancellation recourse",
        ("operating_rooms", "shared_room_openings", "cancel_surgery_recourse"),
        ("scenarios", "stochastic", "two_stage", "integer_recourse", "optional_jobs"),
        "Use scheduling_craft.scenario.SurgeryRecourse with zero-based room indices flattened in suite "
        "order. Preserve shared openings and patient assignments and each scenario's performed cases. "
        "Check suite and room consistency and realized room capacities. Recompute openings, scheduling "
        "and postponement costs and the uniformly averaged cancellation penalties.",
    ),
    SchedulingStrategy(
        "cyclic-berth", "scheduling", "Cyclic berth and crane placement with yard reservations",
        ("berth_placement", "cyclic_berth_use", "yard_reservations"),
        ("time_windows", "shift_crane_profiles", "pooled_cranes"),
        "Use scheduling_craft.terminal.CyclicBerth with zero-based starts and berth, profile and yard "
        "positions. Preserve vessel placements and exclusive yard allocations. Fold berth occupancy and "
        "crane use over the repeating period, including services that cross its boundary. Recompute "
        "time penalties and transport costs using equally divided loading work across reserved blocks.",
    ),
    SchedulingStrategy(
        "quay-calls", "scheduling", "Continuous quay geometry and linked port calls",
        ("continuous_quay", "linked_port_calls", "sailing_choices"),
        ("time_windows", "geometric_packing", "precedence", "release_dates"),
        "Use scheduling_craft.terminal.QuayCalls and map ports, ships and sailing options by list position. "
        "Preserve the leftmost continuous quay position, start and selected leg for each visit. Check "
        "port space-time rectangles including fixed vessels, and propagate arrivals and handling changes "
        "along each route. Recompute waiting, handling, completion and sailing costs.",
    ),
    SchedulingStrategy(
        "air-traffic", "scheduling", "Shared flight slots and weather-dependent delay",
        ("shared_flight_slots", "weather_capacity", "actual_flight_delays"),
        ("scenarios", "stochastic", "two_stage", "integer_recourse", "time_windows", "precedence"),
        "Use scheduling_craft.terminal.AirTraffic with zero-based periods, flights and airports. Preserve "
        "planned slots shared across scenarios and actual times by weather, and apply planned passenger "
        "and aircraft connections and actual aircraft connections. Check airport departure/arrival envelopes "
        "and recompute displacement and expected positive delay cost.",
    ),
    SchedulingStrategy(
        "depot-routes", "scheduling", "Fixed-time trip routes with finite home-depot fleets",
        ("fixed_timed_trips", "finite_fleet_inventory", "same_home_depot", "vehicle_rotation"),
        ("single_depot", "multiple_depots", "fixed_fleet", "time_windows", "exact_partition"),
        "Use scheduling_craft.transit.DepotRoutes with zero-based trips, depots and compatible trip "
        "connections. Keep each route closed at its assigned depot and respect depot capacities and "
        "directional endpoint eligibility. Check complete trip coverage and timing, and sum pull-out, "
        "connection and pull-in costs.",
    ),
)


# Separate-process controls had a positive paired mean at 60s on these domains.
SECOND_PROCESS = {
    "baggage": ("ortools", "9.15.6755", "CP-SAT",
        "carousel assignment with fully enumerated handling and depletion profiles"),
    "bus-timetable": ("ortools", "9.15.6755", "CP-SAT",
        "integral bidirectional candidate timetables"),
    "compact-tardiness": ("ortools", "9.15.6755", "CP-SAT",
        "positive integer parallel jobs"),
    "crew-recovery": ("ortools", "9.15.6755", "CP-SAT",
        "short, exhaustively enumerable duty pools allowing taxis and duplicate coverage"),
    "crew-roster": ("ortools", "9.15.6755", "CP-SAT",
        "single weeks with carry-in, rest tails, qualifications and fixed leave but no reserve"),
    "cyclic-berth": ("ortools", "9.15.6755", "CP-SAT",
        "repeating occupancy with wraparound and distinct yard blocks"),
    "depot-routes": ("ortools", "9.15.6755", "CP-SAT",
        "same-depot trip flows with finite fleets"),
    "gantry": ("ortools", "9.15.6755", "CP-SAT",
        "short integer crane paths with explicit handovers"),
    "lock-quay": ("ortools", "9.15.6755", "CP-SAT",
        "flow-time with wall moorings and at most two ships per lockage"),
    "personal-roster": ("ortools", "9.15.6755", "CP-SAT",
        "complete short roster rows with skills, runs, requests and penalized coverage"),
    "quay-calls": ("ortools", "9.15.6755", "CP-SAT",
        "two calls per ship with fixed rectangles and adjustable sailing speeds, only if half-unit positions and eighth-unit times preserve feasibility"),
    "scenario-assignment": ("ortools", "9.15.6755", "CP-SAT",
        "small shared order assignments with scenario-specific cumulative capacity"),
    "shift-roster": ("ortools", "9.15.6755", "CP-SAT",
        "enumerable weekly rows with runs, weekend rules, totals and requests"),
    "surgery": ("ortools", "9.15.6755", "CP-SAT",
        "small integer schedules with room preparation, surgeon availability and overtime"),
    "surgery-recourse": ("ortools", "9.15.6755", "CP-SAT",
        "shared suite decisions with duration scenarios and capacity-driven cancellations"),
    "vehicle-crew": ("ortools", "9.15.6755", "CP-SAT",
        "short enumerated pieces with two depots and legal changeovers"),
    "weighted-tardiness": ("ortools", "9.15.6755", "CP-SAT",
        "identical parallel machines with integer jobs available at time zero and nonnegative penalties"),
    "common-commitment": ("highspy", "1.15.1", "HiGHS",
        "short two-unit paths with nonnegative costs and two demand and reserve forecasts"),
    "lot-sizing": ("highspy", "1.15.1", "HiGHS",
        "two items on one machine with continuous quantities and enumerated setup paths"),
    "order-windows": ("highspy", "1.15.1", "HiGHS",
        "small instances with continuous intensities, variable windows and exact overtime"),
    "robust-appointments": ("highspy", "1.15.1", "HiGHS",
        "small appointments models with a full linear certificate"),
    "tree-profit": ("highspy", "1.15.1", "HiGHS",
        "small binary trees with piecewise convex fuel costs and continuous output"),
    "unit-commitment": ("highspy", "1.15.1", "HiGHS",
        "short two-unit horizons with reserve, startup tiers and normal initial state"),
}


# Additional pins qualified with the current scheduling wheel. The default
# SECOND_PROCESS pin continues to apply to the historical scheduling guides.
CURRENT_SECOND_PROCESS_PINS = {
    "lot-sizing": ("1.16.1",),
    "order-windows": ("1.16.1",),
    "robust-appointments": ("1.16.1",),
    "tree-profit": ("1.16.1",),
    "unit-commitment": ("1.16.1",),
}


def second_process_pins(identifier, scheduling_version):
    tested = (SECOND_PROCESS[identifier][1],)
    if scheduling_version in ("0.1.1", "0.2.0", "0.4.0", "0.5.0"):
        return tested + CURRENT_SECOND_PROCESS_PINS.get(identifier, ())
    return tested


def external_strategy(identifier, version):
    """Return eligible pins and formulation scope, independent of allocation."""
    package, _, solver, scope = SECOND_PROCESS[identifier]
    basis = "The paired comparison used scheduling-craft 0.1.1."
    detail = ""
    if identifier == "lot-sizing":
        detail = (
            " For multi-machine lots with a known construction or repair weakness, use a sequential "
            "construction or repair that preserves machine eligibility, setup carryover, minimum "
            "runs and stock balances. Verify any proposed setup path with continuous quantities."
        )
    elif identifier == "robust-appointments":
        detail = " A sequential repair must retain all coupled continuous witnesses."
    elif identifier == "crew-roster":
        detail = " The current native search can take about 31 seconds on a larger tie case."
    elif identifier == "quay-calls":
        detail = " Estimate model and search memory before building a quay alternative."
    elif identifier == "common-commitment":
        detail = " The HiGHS 1.16.1 timing comparison remains unresolved."
    return package, second_process_pins(identifier, version), solver, scope, basis, detail


# Recorded with the selected strategy, so older plans replay their own text.
MAPPING_GUIDANCE = {
    "calendar_all_deadline": (
        "With sink_deadline_only=False, require start[i] + duration[i] <= deadline for every activity."
    ),
    "calendar_sink_deadline": (
        "With sink_deadline_only=True, apply deadline only to the last activity. Preserve explicit "
        "lags into the sink and verify any activity finishing after it against the original rules."
    ),
    "cp_completion_deadline": (
        "Define bounded integer starts and ends in exact original ticks. Enforce end = start + duration "
        "and end <= deadline, including equality. Resource occupancy is [start, end); preserve all "
        "original release and due-date constraints and recheck deadlines after decoding."
    ),
    "cp_completion_sum": (
        "Minimize the sum of one end time per original mandatory job, using the end of its final "
        "operation or the required maximum over its operations. Preserve original indexing, check the "
        "sum's finite integer bounds and recompute it from the decoded required jobs."
    ),
    "cp_integer_overtime": (
        "Choose integer extra[r,p] between zero and the supplied limit for each original resource and "
        "period. Over each half-open period, cap occupancy by base capacity plus chosen extra. Convert "
        "time and tariff units exactly and verify that coefficients and bounded linear sums fit CP-SAT's "
        "integer range. Reconstruct total cost as sum(tariff[r,p] * extra[r,p]) in original units."
    ),
}
CALENDAR_MAPPING = (
    "Validate zero-duration source and sink at the first and last zero-based activity indices. "
    "Fix the source at zero. Use exact integer ticks and inclusive resource periods "
    "start[i]+1 through start[i]+duration[i]. Resource period sets must be expressed in "
    "1..deadline and charges are capacity consumption summed across each set. Recompute sink "
    "start as makespan and verify every signed lag and resource budget."
)


def mapping_guidance(mappings):
    mappings = list(dict.fromkeys(mappings))
    guidance = [MAPPING_GUIDANCE[mapping] for mapping in mappings]
    if any(mapping.startswith("calendar_") for mapping in mappings):
        guidance.append(CALENDAR_MAPPING)
    return guidance
