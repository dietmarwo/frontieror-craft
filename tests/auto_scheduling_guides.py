"""Check allowed structural matches and near misses from scheduling contracts."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from classify import classify
from craft_guides import candidate_guides
from portfolio import package_declarations, select
from requests_auto import build
from scheduling_strategies import MIP_PACKAGES, STRATEGIES


PACKAGE = "scheduling-craft==0.1.0"
PACKAGES = [PACKAGE, *MIP_PACKAGES]
STATEMENTS = {
    "bus-timetable": (
        "Select candidate bus departures with target headways and construct vehicle rotations for an unlimited fleet at a single depot.",
        "Fix every bus departure in advance and construct vehicle rotations from a single depot.",
        "Choose candidate departures to meet target headways, with no vehicle rotations.",
        "Select candidate departures with target headways and vehicle rotations from a fixed fleet.",
    ),
    "rail-timetable": (
        "Choose a fixed number of train departures, with piecewise constant arrival rates and capacity-limited passenger queues.",
        "Choose a fixed number of train departures under piecewise constant arrival rates, minimizing only headway deviations.",
        "Choose train departures to minimize passenger waiting under piecewise constant arrival rates, with an unlimited number of services.",
        "Choose a fixed number of train departures to minimize passenger waiting; arrival rates are continuously varying.",
    ),
    "vehicle-crew": (
        "Construct vehicle blocks for fixed timed trips and cover depot-to-depot crew pieces with one- or two-piece duties.",
        "Construct vehicle blocks for fixed timed trips from multiple depots; crew assignments are excluded.",
        "Choose crew pieces with legal breaks for already-fixed vehicle routes.",
        "Construct vehicle blocks and crew pieces jointly, with finite fleet at each depot and binding per depot fleet limits.",
    ),
    "crew-recovery": (
        "Replace disrupted crew duties with ordered completions using directed taxi transfers, charging for canceled tasks.",
        "Reassign disrupted crew duties with extra overtime costs and directed taxi transfers.",
        "Plan new duties with taxi transfers, without disrupted crew duties.",
        "Retain the original duties and only cancel train trips under fixed crew paths. Taxi transfers are available.",
    ),
    "baggage": (
        "Assign outbound flights to carousels and schedule station counts and storage depletion subject to peak utilization thresholds.",
        "Assign flights to carousels with peak utilization thresholds and no storage depletion.",
        "Assign flights to carousels with baggage storage, minimizing conveyor travel alone.",
        "Schedule baggage storage depletion subject to peak utilization thresholds while carousel assignments are fixed.",
    ),
    "lock-quay": (
        "Assign ships to lockages and berth queues, including mooring coordinates for ships in the same lock chamber.",
        "Assign ships to berth queues with fixed handling times and no lockages.",
        "Pack ships into lockages with wall moorings while berth orders are already fixed.",
        "Assign ships to berth queues or lockages where feasible groups are given and no mooring coordinates are required.",
    ),
    "gantry": (
        "Schedule two cranes on a shared track with container handovers, crane separation and crane positions at every tick.",
        "Schedule two rail-mounted cranes with crane positions at every tick but no container handovers.",
        "Coordinate container handovers between cranes on independent tracks with fixed crane trajectories.",
        "Choose interior slots for container handovers on a shared track; reconstruct static transfers without crane positions or separation.",
    ),
    "crane-profile": (
        "Assign vessels to berths with shift-based crane profiles and a shared crane pool across berths.",
        "Assign vessels to berths with a shared crane pool and crane assignment independently chosen every hour.",
        "Assign vessels to berths with shift-based crane profiles and dedicated cranes for each berth.",
        "Use a shared crane pool and shift-based crane profiles, with each vessel and service start already fixed.",
    ),
    "lot-sizing": (
        "Schedule fractional production lots over periods with inventory balances and setup carryover on nonidentical machines.",
        "Schedule production lots with setup carryover and job deadlines; each job is produced and consumed together.",
        "Schedule production lots with inventory balances and independent setups at the beginning of each period.",
        "Plan continuous replenishment with inventory balances and setup carryover, with quantities determined outside the model.",
    ),
    "robust-appointments": (
        "Choose appointment order and nondecreasing times with the sparse linear rows of a robust counterpart.",
        "Choose appointment times under uncertain attendance with simulation estimating expected cost.",
        "Find an optimum with sparse linear certificate rows for a robust counterpart of warehouse location.",
        "Choose appointment order with linear robust witness rows and nonlinear constraints.",
    ),
    "grid-investment": (
        "Choose generation and transmission capacity expansion with cyclic hourly dispatch in representative periods.",
        "Choose grid capacity expansion with cyclic hourly dispatch for clustered thermal resources.",
        "Choose generation capacity expansion with peak-only adequacy constraints and no hourly dispatch.",
        "Optimize cyclic hourly dispatch with existing capacity and no generation investment.",
    ),
    "cluster-investment": (
        "Choose generation capacity expansion with cyclic power dispatch and fixed physical unit sizes for clustered thermal resources.",
        "Choose generation capacity expansion with cyclic power dispatch and aggregated thermal generation.",
        "Dispatch clustered thermal units with known capacities using cyclic hourly dispatch and no generation investment.",
        "Choose generation capacity expansion with physical unit sizes but only peak demand adequacy and no dispatch.",
    ),
    "expansion-tree": (
        "Choose generation capacity expansion at scenario tree investment nodes with inherited builds and node-specific dispatch.",
        "Choose generation capacity expansion with node-specific dispatch on independent branches, with no scenario tree.",
        "Choose generation capacity expansion over a scenario tree with inherited builds, enforcing only aggregate adequacy.",
        "Use node-specific dispatch at scenario tree investment nodes with fixed capacity and no capacity expansion.",
    ),
    "gas-power": (
        "Schedule DC power flow and directed gas flows, with gas-fired generators coupling fuel withdrawals to production.",
        "Schedule DC power flow with gas-fired generators whose fuel can be purchased at a fixed price without a gas network.",
        "Schedule directed gas flows and DC power flow on two independent systems with no gas-fired generators.",
        "Schedule gas pipelines and fuel withdrawal by gas-fired generators under a single-node power balance.",
    ),
    "flexible-job-shop": (
        "Schedule a job shop with eligible machines for each operation and minimize makespan.",
        "Schedule a job shop with fixed machines to minimize makespan.",
        "Schedule a job shop with eligible machines for each operation and minimize weighted tardiness.",
        "Schedule a job shop with eligible machines and release dates to minimize makespan.",
    ),
    "compact-tardiness": (
        "Schedule jobs back-to-back from time zero on identical parallel machines, minimizing weighted tardiness under a hard horizon.",
        "Minimize weighted tardiness on identical parallel machines within a hard horizon; idle gaps are allowed.",
        "Minimize weighted tardiness with back-to-back jobs on identical parallel machines and no hard horizon.",
        "Minimize weighted tardiness in back-to-back schedules on unrelated parallel machines under a hard horizon.",
    ),
    "weighted-tardiness": (
        "Minimize weighted tardiness on identical parallel machines within a hard horizon; idle gaps are allowed.",
        "Minimize weighted tardiness on identical parallel machines within a hard horizon and require back-to-back jobs.",
        "Minimize weighted tardiness on identical parallel machines under a hard horizon with release dates.",
        "Minimize weighted tardiness on identical parallel machines under a hard horizon with preemption.",
    ),
    "late-jobs": (
        "Schedule parallel machines with machine-dependent processing times and job due dates, minimizing the total weights of late jobs.",
        "Schedule parallel machines with job due dates, minimizing weighted tardiness under a hard horizon.",
        "Minimum weights of late jobs with job due dates, machine eligibility and precedence constraints.",
        "Minimize weights of late jobs with job due dates and variable machine speed.",
    ),
    "batch-machines": (
        "Schedule capacitated batches on parallel batch machines, with each batch running for its longest job duration. Minimize the sum of job completion times.",
        "Schedule capacitated batches on parallel machines with batch duration equal to the sum of job durations. Minimize total job completion times.",
        "Schedule parallel batch machines with batches running for their longest member duration and minimize makespan.",
        "Run capacitated batches for the longest member duration on parallel batch machines with sequence-dependent setup times. Minimize total completion time.",
    ),
    "permutation-flow-shop": (
        "In a permutation flow shop use a common job permutation with optional no-idle flags. Minimize makespan.",
        "In a flow shop, machines can use different orders and the objective is makespan.",
        "In a permutation flow shop with a common job permutation and no-wait operations, minimize makespan.",
        "In a permutation flow shop with a common job permutation and machine downtime, minimize makespan.",
    ),
    "no-wait-flow-shop": (
        "In a no-wait flow shop with job due dates, minimize makespan.",
        "In a permutation flow shop with job due dates, waiting between operations is allowed; minimize makespan.",
        "Minimize makespan in a no-wait flow shop without job due dates.",
        "Minimize makespan in a no-wait flow shop with job due dates and machine downtime.",
    ),
    "peak-resource-cost": (
        "In project scheduling with renewable resources, provision resources by paying for the peak concurrent demand subject to a project deadline.",
        "In project scheduling with renewable resources and specified renewable capacities, minimize makespan.",
        "In project scheduling, provision resources by paying for peak concurrent demand and use several execution modes per activity.",
        "In project scheduling, provision resources by paying for peak concurrent demand with a seasonal resource calendar.",
    ),
    "lag-packing": (
        "Pack items into capacitated bins per period with signed time lags and minimize occupied bin-period pairs.",
        "Pack items into capacitated bins per period with item-specific costs and no time lags.",
        "Use signed time lags between project activities and minimize their makespan without bins.",
        "Pack items into capacitated bins per period with signed time lags and bin-dependent loads.",
    ),
    "line-balance": (
        "Assign tasks to a fixed number of stations in an assembly line with ordered stations and minimize the largest station idle time.",
        "Assign tasks to ordered stations and minimize the number of stations needed.",
        "Use a fixed number of ordered stations; minimize the largest station idle time with sequence-dependent setup times.",
        "Use a fixed number of ordered stations and minimize cycle time.",
    ),
    "u-line": (
        "Use a fixed number of ordered stations and include forward and backward setups in each station to minimize line cycle time.",
        "Use a fixed number of ordered stations to minimize line cycle time with forward setups only.",
        "Choose the station count for ordered stations with backward setups and a given cycle time.",
        "Use a fixed number of ordered stations and backward setups to minimize line cycle time with machine downtime.",
    ),
    "order-windows": (
        "Choose contiguous work windows for orders with work intensities, shared workforce and unlimited overtime.",
        "Choose contiguous work windows and work intensities for orders under a hard labor cap with no overtime.",
        "Choose contiguous order windows with unlimited overtime on a shared workforce, holding output constant by period.",
        "Choose contiguous order windows with work intensities and shared workforce and unlimited overtime, subject to precedence.",
    ),
    "crew-roster": (
        "Assign aircrew pairings around fixed crew activities, observing rolling flight time limits and minimizing uncovered minutes.",
        "Assign aircrew pairings around fixed activities without limits on flight time.",
        "Assign aircrew pairings with rolling flight time limits; fixed activities are absent.",
        "Assign aircrew pairings around fixed activities with rolling flight time limits and overtime costs.",
    ),
    "personal-roster": (
        "Nurse rostering by shift and skill with minimum staffing and nurse-specific roster rules in addition to shared rules.",
        "Nurse rostering by shift and skill with minimum staffing and identical legal rules for every nurse.",
        "Nurse rostering with personal work rules; coverage is delegated to an outside contractor.",
        "Nurse rostering by shift and skill with minimum staffing and personal roster rules under several stochastic demand scenarios.",
    ),
    "unit-commitment": (
        "Use thermal unit commitment and generation dispatch on a single bus with reserves based on online nameplate capacity.",
        "Use thermal unit commitment on a single bus with ramp-deliverable reserve requirements.",
        "Use thermal unit commitment with nameplate reserve and transmission between two buses.",
        "Use thermal unit commitment on a single bus with nameplate reserve and ramp-deliverable reserves.",
    ),
    "common-commitment": (
        "Use a shared commitment sequence and scenario dispatch for each set of demand and reserve forecasts.",
        "Solve scenario dispatch with independent commitment by weather and demand and reserve forecasts.",
        "Use a shared commitment sequence for the baseline demand and reserve forecast, with no scenario dispatch.",
        "Use a shared commitment sequence and scenario dispatch for demand and reserve forecasts with a DC power network.",
    ),
    "tree-profit": (
        "Maximize expected generator profit with thermal unit commitment of a single generator on an electricity price scenario tree.",
        "Maximize expected generator profit with thermal unit commitment of a single generator against a deterministic price.",
        "Maximize expected generator profit with thermal unit commitment on a price scenario tree for multiple generators.",
        "Maximize expected generator profit with thermal unit commitment of a single generator on a price scenario tree subject to a DC power transmission network.",
    ),
    "scenario-assignment": (
        "Assign jobs to facilities before uncertain processing times are known. Choose scenario-specific start times to minimize expected makespan.",
        "Assign jobs to facilities before uncertain processing times are known. Keep identical start times in every scenario and minimize expected makespan.",
        "Assign jobs to facilities separately in every scenario with uncertain processing times and scenario-specific starts to minimize makespan.",
        "Assign jobs to facilities before uncertain processing times are known. Choose scenario-specific starts to minimize worst case makespan.",
    ),
    "surgery": (
        "Plan operating rooms and surgeon calendars jointly with case incision times, preparation and cleaning and overtime costs.",
        "Plan operating rooms and surgeon calendars around fixed incision times.",
        "Assign operating rooms and incision times with unbounded surgeon availability and no surgeon calendars.",
        "Plan operating rooms and surgeon calendars with incision times under stochastic surgery duration scenarios.",
    ),
    "surgery-recourse": (
        "Choose shared suite and room openings and assignments for operating rooms under uncertain surgery durations with cancellation recourse in every scenario.",
        "Choose operating room openings separately in each scenario and allow cancellation recourse by scenario.",
        "Choose shared room openings for operating rooms under uncertain durations and perform all assigned cases under every scenario.",
        "Choose shared room openings for operating rooms under uncertain durations and cancellation recourse with unequal scenario probabilities.",
    ),
    "cyclic-berth": (
        "Assign vessels to berths with cyclic berth occupancy in a repeating crane period and exclusive yard blocks.",
        "Assign vessels to berths with a repeating crane period and yard blocks which are preassigned.",
        "Assign vessels to berths and reserve exclusive yard blocks within a nonrepeating single horizon.",
        "Assign vessels to berths with cyclic berth occupancy and yard reservations; vessels may share yard blocks.",
    ),
    "quay-calls": (
        "Choose continuous quay positions and starts for linked port calls with sailing options traded against fuel costs.",
        "Choose continuous quay positions for a single port with no sailing options.",
        "Choose sailing options for linked port calls, assigning each visit to one numbered berth.",
        "Choose continuous quay coordinates and sailing choices for linked port calls under uncertain travel times.",
    ),
    "air-traffic": (
        "Choose shared flight slots under weather-dependent airport capacity and minimize scenario-specific actual flight delays.",
        "Choose a separate slot plan for every weather state under weather-dependent airport capacity and scenario-specific delays.",
        "Choose shared flight slots under weather-dependent airport capacity to minimize cancellations alone.",
        "Choose shared flight slots and actual flight delays under equal airport capacities, with no weather-dependent capacity.",
    ),
    "depot-routes": (
        "Construct vehicle rotations for fixed-time trips, returning to the same home depot. Per depot fleet limits apply.",
        "Construct vehicle rotations for fixed-time trips returning to the same depot with an unlimited fleet.",
        "Construct vehicle rotations for fixed-time trips with per depot fleet limits; vehicles may finish at a different depot.",
        "Construct vehicle rotations for candidate departures returning to the same depot with per depot fleet limits.",
    ),
}


def portfolio(statement, packages=PACKAGES, seconds=60, objective="minimize"):
    task = {"statement": statement, "objective": objective}
    profile = classify(task, [], "")
    strategies = select(profile, packages, seconds)
    return profile, strategies


def scheduling_ids(strategies):
    return {row["id"] for row in (strategies["primary"], *strategies["alternatives"])
            if row["backend"] == "scheduling-craft"}


class SchedulingGuideTests(unittest.TestCase):
    def test_registration_and_closed_support_sets(self):
        self.assertEqual(set(STATEMENTS), {strategy.id for strategy in STRATEGIES})
        for model in STRATEGIES:
            statement = STATEMENTS[model.id][0]
            objective = "maximize" if model.id == "tree-profit" else "minimize"
            profile, _ = portfolio(statement, objective=objective)
            profile["features"].append("unsupported_constraint")
            with self.subTest(model=model.id):
                self.assertNotIn(model.id, scheduling_ids(select(profile, PACKAGES, 60)))

    def test_positive_statements_and_guides(self):
        for model, (statement, *_) in STATEMENTS.items():
            objective = "maximize" if model == "tree-profit" else "minimize"
            with self.subTest(model=model):
                profile, strategies = portfolio(statement, objective=objective)
                self.assertEqual(scheduling_ids(strategies), {model}, profile)
                guide, = candidate_guides(strategies, PACKAGES)
                self.assertEqual(guide["id"], model)
                self.assertEqual(guide["version"], "0.1.0")
                self.assertIn("independently recompute", guide["guidance"])

    def test_near_misses(self):
        for model, (_, *misses) in STATEMENTS.items():
            self.assertEqual(len(misses), 3)
            for statement in misses:
                with self.subTest(model=model, statement=statement):
                    objective = "maximize" if model == "tree-profit" else "minimize"
                    profile, strategies = portfolio(statement, objective=objective)
                    self.assertNotIn(model, scheduling_ids(strategies), profile)

    def test_optional_modules_require_each_declaration(self):
        for model in STRATEGIES:
            if not model.optional_mip:
                continue
            for missing in MIP_PACKAGES:
                with self.subTest(model=model.id, missing=missing):
                    packages = [item for item in PACKAGES if item != missing]
                    _, strategies = portfolio(STATEMENTS[model.id][0], packages)
                    self.assertNotIn(model.id, scheduling_ids(strategies))
                    _, complete = portfolio(STATEMENTS[model.id][0])
                    self.assertFalse(candidate_guides(complete, packages))

    def test_flexible_time_budget_and_preemption(self):
        statement = STATEMENTS["flexible-job-shop"][0]
        for seconds, extra, restriction, expect_cp in [
            (10, True, "", False), (59, True, "", False), (60, False, "", False),
            (60, True, " Preemption is allowed.", False),
            (60, True, " Operations are non-preemptive.", True),
            (60, True, " Preemption is forbidden.", True),
            (60, True, "", True),
        ]:
            with self.subTest(seconds=seconds, extra=extra, restriction=restriction):
                packages = PACKAGES + (["ortools"] if extra else [])
                text = statement + restriction
                profile, options = portfolio(text, packages, seconds)
                self.assertEqual(scheduling_ids(options), {"flexible-job-shop"})
                guide, = candidate_guides(options, packages, seconds=seconds, features=profile["features"], legacy=True)
                self.assertEqual("flexible_cp.solve" in guide["guidance"], expect_cp)
                self.assertIn("short time class" if seconds <= 10 else "longer time class", guide["guidance"])


    def test_flexible_guide_respects_instance_limit(self):
        packages = [*PACKAGES, "ortools"]
        statement = STATEMENTS["flexible-job-shop"][0]
        profile, options = portfolio(statement, packages, 60)
        task = dict(statement=statement, objective="minimize", seconds=60,
                    instances=["short.json", "long.json"], limits={"short.json": 59})
        request = build(task, "", [{}, {}], profile, options, packages, {}, {}, "candidate", 1,
                        floor="def floor(instance): return {}")
        content = json.loads(request["messages"][1]["content"])
        guide, = content["api_guides"]
        self.assertEqual(content["official_limits_s"], [59, 60])
        self.assertNotIn("flexible_cp.solve", guide["guidance"])


    def test_comparison_scope(self):
        from scheduling_strategies import SECOND_PROCESS
        for key, (pkg, pin, solver, scope) in SECOND_PROCESS.items():
            def advice(version="0.1.0", seconds=60, external=pin):
                selected = dict(primary=dict(id=key, backend="scheduling-craft"), alternatives=[])
                pins = ["scheduling-craft==" + version, f"{pkg}=={external}", "numpy", "scipy"]
                if external is None:
                    pins[1] = pkg
                elif external == "absent":
                    del pins[1]
                # A version without a guide for this model gives no advice at all.
                guides = candidate_guides(selected, pins, seconds=seconds, legacy=True)
                return guides[0]["guidance"] if guides else ""
            for current in ("0.1.1", "0.2.0", "0.4.0", "0.5.0"):
                with self.subTest(key=key, version=current):
                    self.assertIn(solver + " in a second process", advice(version=current))
                    self.assertIn(scope, advice(version=current))
                    self.assertIn(scope, advice(version=current, seconds=300))
                    for seconds in (10, 59):
                        self.assertNotIn(scope, advice(version=current, seconds=seconds))
                    for declaration in (None, "absent"):
                        self.assertNotIn(scope, advice(version=current, external=declaration))
                    self.assertNotIn(scope, advice(version=current, external="0.0.1"))
            with self.subTest(key=key):
                # Releases that are not accepted give no advice at all.
                for unknown in ("0.1.2", "0.2.1", "0.3.0", "0.4.1", "0.5.1"):
                    self.assertEqual(advice(version=unknown), "")
                if pkg == "highspy":
                    for older in ("0.1.0", "0.1.0a4"):
                        self.assertNotIn(scope, advice(version=older, external="1.16.1"))
                if key in {model.id for model in STRATEGIES}:
                    self.assertIn(scope, advice())
                else:
                    self.assertNotIn(scope, advice())

    def test_native_search_note_starts_at_0_2_0(self):
        from craft_guides import GUIDES, NATIVE_SEARCH, NATIVE_SEARCH_IDS, SCHEDULING

        def text(model, version, seconds=60):
            selected = dict(primary=dict(id=model, backend="scheduling-craft"), alternatives=[])
            guides = candidate_guides(selected, ["scheduling-craft==" + version, *MIP_PACKAGES], seconds=seconds)
            return guides[0]["guidance"] if guides else None

        models = [model for model, ((backend, _), _) in GUIDES.items() if backend == SCHEDULING[0]]
        self.assertEqual(len(NATIVE_SEARCH_IDS), 12)
        self.assertLessEqual(NATIVE_SEARCH_IDS, set(models))
        for model in models:
            for seconds in (None, 10, 60, 300):
                with self.subTest(model=model, seconds=seconds):
                    new, old = text(model, "0.2.0", seconds), text(model, "0.1.1", seconds)
                    self.assertIsNotNone(new)
                    # The 0.2.0 guide is the 0.1.1 guide, plus one note for the twelve models.
                    self.assertEqual(new.replace(NATIVE_SEARCH, ""), old)
                    self.assertEqual(NATIVE_SEARCH in new, model in NATIVE_SEARCH_IDS)
                    self.assertNotIn(NATIVE_SEARCH, old)
                    for older in ("0.1.0", "0.1.0a4"):
                        self.assertNotIn(NATIVE_SEARCH, text(model, older, seconds) or "")

    def test_0_4_0_reads_as_0_2_0_with_the_pivot_note(self):
        from craft_guides import GUIDES, OPTIONAL_SCHEDULING, PIVOT_WORK, SCHEDULING

        def text(model, version, seconds, packages, legacy):
            selected = dict(primary=dict(id=model, backend="scheduling-craft"), alternatives=[])
            guides = candidate_guides(selected, ["scheduling-craft==" + version, *packages], seconds=seconds,
                                      confidence="high", legacy=legacy)
            return guides[0]["guidance"] if guides else None

        models = [model for model, ((backend, _), _) in GUIDES.items() if backend == SCHEDULING[0]]
        extras = ([], list(MIP_PACKAGES), [*MIP_PACKAGES[:2], "highspy==1.15.1", "ortools==9.15.6755"],
                  [*MIP_PACKAGES[:2], "highspy==1.16.1", "ortools==9.15.6755"])
        for model in models:
            for seconds, packages, legacy in ((s, p, l) for s in (None, 10, 60, 300) for p in extras
                                              for l in (False, True)):
                with self.subTest(model=model, seconds=seconds, packages=packages, legacy=legacy):
                    new, old = (text(model, version, seconds, packages, legacy) for version in ("0.4.0", "0.2.0"))
                    self.assertEqual(new is None, old is None)
                    if new is None:
                        continue
                    # Only lot sizing gains a note: its move cap counts simplex pivots from 0.3.0 on.
                    self.assertEqual(new.replace(PIVOT_WORK, ""), old)
                    self.assertEqual(PIVOT_WORK in new, model == "lot-sizing")
                    self.assertEqual("max_moves=None" in new, model not in OPTIONAL_SCHEDULING)
                    self.assertNotIn(PIVOT_WORK, old)

    def test_0_5_0_reads_as_0_4_0(self):
        # scheduling-craft 0.5.0 changes only the opt-in shuttle modules; the native searches equal 0.4.0.
        from craft_guides import GUIDES, SCHEDULING

        models = [model for model, ((backend, _), _) in GUIDES.items() if backend == SCHEDULING[0]]
        extras = ([], list(MIP_PACKAGES), [*MIP_PACKAGES[:2], "highspy==1.15.1", "ortools==9.15.6755"],
                  [*MIP_PACKAGES[:2], "highspy==1.16.1", "ortools==9.15.6755"], ["ortools==9.15.6755"])
        compared = 0
        for model in models:
            for seconds, packages, confidence, legacy in (
                    (s, p, c, l) for s in (None, 10, 60, 300) for p in extras for c in ("high", "medium", None)
                    for l in (False, True)):
                selected = dict(primary=dict(id=model, backend="scheduling-craft"), alternatives=[])
                new, old = (candidate_guides(selected, ["scheduling-craft==" + version, *packages], seconds=seconds,
                                             confidence=confidence, legacy=legacy) for version in ("0.5.0", "0.4.0"))
                with self.subTest(model=model, seconds=seconds, packages=packages, legacy=legacy):
                    self.assertEqual([dict(guide, version="0.4.0") for guide in new], old)
                    self.assertEqual({guide["version"] for guide in new}, {"0.5.0"} if new else set())
                    compared += 1
        self.assertGreater(compared, 1000)

    def test_highs_requests_use_qualified_guides(self):
        from scheduling_strategies import SECOND_PROCESS

        for model, (package, _, solver, _) in SECOND_PROCESS.items():
            if package != "highspy":
                continue
            objective = "maximize" if model == "tree-profit" else "minimize"
            task = dict(statement=STATEMENTS[model][0], objective=objective, seconds=60,
                        instances=["instance.json"])
            for pin, release in ((pin, release) for pin in ("1.15.1", "1.16.1") for release in ("0.1.1", "0.2.0", "0.4.0", "0.5.0")):
                with self.subTest(model=model, highspy=pin, release=release):
                    packages = [f"scheduling-craft=={release}", f"highspy=={pin}", "numpy", "scipy"]
                    profile = classify(task, [], "")
                    ranked = select(profile, packages, task["seconds"])
                    request = build(task, "", [{}], profile, ranked, packages, {}, {}, "candidate", 1,
                                    floor="def floor(instance): return {}")
                    content = json.loads(request["messages"][1]["content"])
                    guide, = (g for g in content["api_guides"] if g["id"] == model)
                    expect = pin == "1.15.1" or model != "common-commitment"
                    self.assertNotIn(solver + " in a second process", guide["guidance"])
                    self.assertEqual(content["worker_policy"]["active_processes"], 1)
                    self.assertEqual(solver + " is eligible for a bounded sequential phase" in guide["guidance"],
                                     expect and profile["confidence"] == "high")
                    for seconds in (10, 59, 300):
                        scoped = next(g for g in candidate_guides(ranked, packages, seconds=seconds, confidence="high")
                                      if g["id"] == model)
                        self.assertEqual(solver + " is eligible for a bounded sequential phase" in scoped["guidance"],
                                         expect and seconds == 300)

    def test_worker_policy_limits_and_sequential_scope(self):
        from worker_policy import policy

        for seconds, cutoff in [(10, 6.60), (30, 24.50), (60, 51.35), (300, 284.00)]:
            allocation = policy(seconds)
            self.assertEqual(allocation["active_processes"], 1)
            self.assertEqual(allocation["native_workers"], 1)
            self.assertEqual(allocation["latest_search_cutoff_from_start_s"], cutoff)
        self.assertIn("separate processes", policy(60)["instruction"])

        model = dict(primary=dict(id="lot-sizing", backend="scheduling-craft"), alternatives=[])
        pins = ["scheduling-craft==0.2.0", "highspy==1.16.1", "numpy", "scipy"]
        for seconds, confidence, reason in [
            (10, "high", "10-second class"),
            (59, "high", "comparison starts at 60 seconds"),
            (60, "medium", "model match is uncertain"),
            (60, "high", "construction or repair"),
        ]:
            with self.subTest(seconds=seconds, confidence=confidence):
                guide, = candidate_guides(model, pins, seconds=seconds, confidence=confidence)
                self.assertIn(reason, guide["guidance"])
                self.assertNotIn("in a second process", guide["guidance"])

        routing = dict(primary=dict(id="divisible-delivery-pickup", backend="vrp-craft"), alternatives=[])
        guide, = candidate_guides(routing, ["vrp-craft==0.6.2"], seconds=300, confidence="high")
        self.assertIn("strategy='separate' with workers=1", guide["guidance"])
        self.assertIn("Do not use strategy='dual'", guide["guidance"])
        self.assertNotIn("Use it when two CPUs are free", guide["guidance"])
        legacy, = candidate_guides(routing, ["vrp-craft==0.6.2"], seconds=300, confidence="high", legacy=True)
        self.assertIn("Use it when two CPUs are free", legacy["guidance"])
        # The HiGHS-first phase runs in the same process before the kernel. It was
        # measured at 10 seconds, so the 10-second class keeps it.
        selection = dict(primary=dict(id="binary-selection", backend="lp-ip-craft"), alternatives=[])
        for seconds in (10, 60):
            guide, = candidate_guides(selection, ["lp-ip-craft==0.38.0", "highspy==1.15.1"],
                                      seconds=seconds, confidence="high")
            self.assertIn("HiGHS is eligible for a bounded sequential phase", guide["guidance"])
            self.assertIn("Give HiGHS up to 30%", guide["guidance"])
            self.assertNotIn("omits a second solver", guide["guidance"])
        guide, = candidate_guides(selection, ["lp-ip-craft==0.38.0", "highspy==1.15.1"],
                                  seconds=10, confidence="medium")
        self.assertIn("HiGHS omitted because the model match is uncertain", guide["guidance"])

    def test_reject_ambiguous_external_package_declarations(self):
        for packages in (["unknown==1.0"], ["highspy==1.15.1", "highspy==1.16.1"]):
            with self.assertRaises(ValueError):
                package_declarations(packages)

    def test_wrong_pin_and_objective(self):
        for model, (statement, *_) in STATEMENTS.items():
            compatible = "maximize" if model == "tree-profit" else "minimize"
            incompatible = "minimize" if model == "tree-profit" else "maximize"
            with self.subTest(model=model):
                _, old = portfolio(statement, ["scheduling-craft==0.1.0a4", *MIP_PACKAGES], objective=compatible)
                self.assertNotIn(model, scheduling_ids(old))
                _, wrong_sense = portfolio(statement, objective=incompatible)
                self.assertNotIn(model, scheduling_ids(wrong_sense))


if __name__ == "__main__":
    unittest.main()
