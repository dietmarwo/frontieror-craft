"""Rank offline strategy recommendations for an explicitly declared target."""
from dataclasses import dataclass
import math
import re

import guide_policy
from scheduling_features import SCHEDULING_MAPPING_EVIDENCE
from scheduling_strategies import (MIP_PACKAGES, SCHEDULING_GUIDE_PINS,
                                   STRATEGIES as SCHEDULING_STRATEGIES, mapping_guidance)

PACKAGES = ('highspy', 'lp-ip-craft', 'numpy', 'ortools', 'pyvrp', 'scheduling-craft', 'scipy', 'vrp-craft')
PINNED_EXTRAS = {('pyjobshop', '0.0.9'), ('numba', '0.68.1'), ('llvmlite', '0.50.0')}
CARDINALITY_QP_HIGHS_PINS = ('1.15.1', '1.16.1')
PERIOD_ROUTING_HIGHS_PINS = ('1.15.1', '1.16.1')
SHORT_LIMIT = 10
FIXED_CVRP_PINS = ('0.7.0', '0.6.2', '0.6.1', '0.6.0', '0.5.0', '0.4.0', '0.3.0')
VERSION = re.compile(
    r'v?(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*'
    r'(?:[-_.]?(?:a|b|c|rc|alpha|beta|pre|preview)[-_.]?[0-9]*)?'
    r'(?:-[0-9]+|[-_.]?(?:post|rev|r)[-_.]?[0-9]*)?'
    r'(?:[-_.]?dev[-_.]?[0-9]*)?(?:\+[a-z0-9]+(?:[-_.][a-z0-9]+)*)?',
    re.IGNORECASE | re.ASCII,
)


def package_declarations(packages):
    """Return exact package declarations without inspecting the local environment."""
    if not isinstance(packages, (list, tuple)):
        raise ValueError('packages must be a list of package names or exact pins')
    declared = {}
    for item in packages:
        if not isinstance(item, str):
            raise ValueError('package declarations must be strings')
        name, separator, version = item.partition('==')
        name = re.sub(r'[-_.]+', '-', name.lower())
        # Keep these environment-only extras out of the generic backend list.
        # The reviewed pins may appear in a deployment profile and receipt.
        pinned_extra = (name, version) in PINNED_EXTRAS
        if not pinned_extra and (name not in PACKAGES or (separator and not VERSION.fullmatch(version))):
            raise ValueError(f'unsupported package declaration {item!r}')
        if name in declared:
            raise ValueError(f'duplicate package declaration {name!r}')
        declared[name] = version if separator else None
    return dict(sorted(declared.items()))


# The floor is always a standard-library construction. These are approaches to
# adapt to the actual input and checker, rather than ready-made schema mappings.
PYTHON = {
    'routing': ('Constraint-aware insertion and route repair',
                'Build routes by constrained insertion. Track fleet use, route loads and timing, and move paired '
                'visits together where required. Check complete service coverage before publication.'),
    'scheduling': ('Dispatch and precedence-preserving neighborhood search',
                   'Dispatch ready jobs onto eligible resources while enforcing precedence and availability. '
                   'Recompute resource use after repairing conflicts.'),
    'network_design': ('Connect required terminals and repair capacity deficits',
                       'Build an eligible network from paths joining required terminals. Track selected arc IDs, '
                       'fixed charges and shared capacities. Reroute unmet demand before opening more links, '
                       'then try closing or replacing links and recheck every required connection and flow.'),
    'network_flow': ('Sparse augmenting paths and residual optimization',
                     'Route supply along admissible paths while enforcing conservation and capacities. For coupled '
                     'or unsplittable demands, reserve residual capacity by commodity and reroute a bounded group of commodities '
                     'together when a path blocks another. Check each commodity balance and shared arc usage.'),
    'facility_location': ('Feasible opening and reassignment search',
                          'Open facilities and assign customers with capacity and eligibility checks. Repair '
                          'unassigned customers before attempting closing or exchange moves.'),
    'exact_cover': ('Most-constrained-first covering search',
                    'Branch on an uncovered item with few compatible sets. Keep sets disjoint and return a '
                    'complete cover, using limited backtracking to repair dead ends.'),
    'assignment': ('Augmenting paths and feasible exchanges',
                   'Construct a full matching with augmenting paths on admissible pairs. For side constraints '
                   'track quotas, eligibility and agent-specific loads. Use swaps or short reassignment chains, and '
                   'validate the whole assignment after each repair.'),
    'packing': ('Best-fit placement and bounded repacking',
                'Place the hardest items first using actual residual capacities or geometry. Repack a small group '
                'when a required item cannot be placed. In geometric cases, enumerate admissible orientations and verify '
                'boundary containment and pairwise non-overlap in original units.'),
    'knapsack': ('Greedy construction and bounded exchanges or dynamic programming',
                 'Insert admissible items in a value-aware order and check every capacity and selection rule. '
                 'Keep the empty selection only if the contract permits it.'),
    'graph': ('Constraint-aware sparse graph search',
              'Build adjacency lists and construct the required path, tree, coloring or other witness. '
              'Use the checker to identify invariants before designing moves.'),
    'inventory': ('Balance-preserving replenishment and local repair',
                  'Construct period decisions in order and recompute balances, lead times and stock limits. '
                  'Check any scenario or terminal-stock constraints before publication.'),
    'linear': ('Structure-specific feasibility and bounded optimization',
               'Find a point within variable bounds that satisfies every row. Exploit separable, network or other '
               'explicit structure and recompute residuals before publishing.'),
    'integer': ('Constraint propagation and bounded feasibility search',
                'Propagate bounds, branch on constrained choices and repair violated rows. Verify integrality '
                'and every row before publishing a complete assignment.'),
    'adaptive_policy': ('Observation tree construction and subtree repair',
                        'Group scenarios by observed history. Each group must agree on the next action, '
                        'including a decision to stop. Start with a common feasible action if one exists. '
                        'Split only on observed outcomes. Check path budgets, resources shared across '
                        'branches and the complete risk objective after every subtree change.'),
    'unknown': ('Schema-driven construction and bounded repair',
                'Derive decisions and feasibility rules from the statement, schemas and checker. Build a complete '
                'witness before designing local moves or choosing a specialized model.'),
}


@dataclass(frozen=True)
class Capability:
    id: str
    backend: str
    families: tuple[str, ...]
    method: str
    reason: str
    requires: tuple[str, ...] = ()
    supports: tuple[str, ...] | None = None
    pins: tuple[str, ...] = ()
    requires_any: tuple[str, ...] = ()
    requires_packages: tuple[str, ...] = ()


CVRP = ('capacitated_vehicle_routing', 'fixed_fleet', 'homogeneous_fleet', 'single_depot', 'symmetric_costs')
EUCLIDEAN = ('euclidean_travel',)
# Due dates are intrinsic to weighted tardiness. The machine descriptor also matches
# 'one machine' per operation. The classifier keeps both terms for scheduling models.
JOB_SHOP = ('job_shop', 'weighted_tardiness', 'integer', 'precedence', 'release_dates',
            'job_due_dates', 'identical_job_machines', 'reentrant_processing')
POINT_ROUTING = CVRP + EUCLIDEAN + ('integer', 'time_windows', 'heterogeneous_fleet', 'pickup_delivery', 'paired_pickup_delivery', 'ride_time', 'precedence',
                       'service_times', 'route_duration', 'multiple_depots', 'open_routes', 'prizes',
                       'asymmetric_costs', 'route_queue_policy', 'individual_ride_limits')
TOUR_ROUTING = CVRP + EUCLIDEAN + ('integer', 'period_routing', 'visit_groups', 'unlimited_fleet')
DARP = CVRP + EUCLIDEAN + ('integer', 'time_windows', 'paired_pickup_delivery', 'pickup_delivery',
                           'ride_time', 'route_duration', 'service_times', 'precedence')
SCHEDULE = JOB_SHOP + ('time_windows', 'setup_times', 'machine_eligibility', 'nonidentical_machines',
                       'optional_jobs', 'makespan', 'load_balance', 'machine_downtime')
MIP_FAMILIES = ('assignment', 'exact_cover', 'facility_location', 'integer', 'inventory', 'knapsack', 'linear',
                'network_design', 'network_flow', 'packing')

PERISHABLE_TREE = 'perishable_scenario_tree'
FIXED_ROUTE_SHUTTLE = 'fixed_route_shuttle'
DISPATCH_FEATURES = frozenset((PERISHABLE_TREE, FIXED_ROUTE_SHUTTLE))
DISPATCH_GUIDANCE = {
    PERISHABLE_TREE: (
        'inventory',
        'Simulate a complete policy over the demand tree',
        'Try zero orders first when lost sales are penalized and the initial inventory meets all hard rules. '
        'Walk the full tree to validate this floor. If it fails, construct a complete policy with explicit '
        'branch-state simulation and bounded repair. Maintain expiry buckets, pending deliveries and remaining '
        'express days on each path. Reject any move that overfills stock in any affected descendant.',
        'Use one integer order quantity per decision node, product and ordering mode. Share each node decision '
        'before demand branches. Link each regular arrival to the ancestor order at its lead-time offset. '
        'For each demand edge allocate sales by successive min of remaining demand and available units, oldest '
        'first. Link leftover lots to the correct child age buckets and distinguish holding from expiry and final '
        'disposal. Model inbound order volume and storage immediately before sales separately. '
        'Use indicator equivalences for minimum regular packs, supplier activation and rebate thresholds; '
        'bound and reify the discounted pack counts. Link express activation to positive orders and carry the day '
        'quota along each path. When costs are summed over paths, multiply node and edge costs by the number of '
        'leaves that share them. Use finite integer bounds and check objective/coefficient ranges before solving.',
    ),
    FIXED_ROUTE_SHUTTLE: (
        'scheduling',
        'Construct and color fixed-route departures',
        'Schedule positive-load trips from the catalogue, track released queues by destination and maintain '
        'a heap of vehicle return times. Check coverage by the last permissible departure and release and reuse '
        'at ties. Preserve a checked floor while repairing trips. Provide a bounded feasibility search when '
        'greedy departures strand passengers or leave too few vehicles for later releases.',
        'Index departures by allowed time and route, with bounded integer trip counts and boarding counts per '
        'destination. Bound aggregate boardings between one per trip and capacity per trip, and disaggregate '
        'into positive-load trips. Enforce cumulative boardings through each minute at most cumulative arrivals '
        'for that destination and exact final coverage. Enforce fleet capacity on half-open trip intervals '
        '[departure, departure + duration), permitting a return and departure at the same minute. Keep the '
        'departure cutoff separate from delivery and return. Assign vehicle IDs after dispatch by interval '
        'coloring, freeing every vehicle whose return is at or before the next departure. Waiting cost with '
        'complete coverage is weighted departure-time sum minus the fixed arrival-time sum. Add each boarding '
        'times its route-specific cumulative ride time to the objective. Explore bounded neighborhoods around a '
        'checked schedule when the full route-by-minute model is too large.',
    ),
}

ROUTING_RICH = CVRP + EUCLIDEAN + ('integer', 'time_windows', 'heterogeneous_fleet', 'required_edges', 'service_times',
                       'route_duration', 'multiple_depots', 'asymmetric_costs')
PYVRP_PINS = ('0.14.1',)
PYVRP_ROUTING = CVRP + EUCLIDEAN + (
    'integer', 'time_windows', 'service_times', 'route_duration', 'heterogeneous_fleet',
    'multiple_depots', 'prizes', 'asymmetric_costs', 'unlimited_fleet',
)
ROUTING_UNCERTAINTY = ('robust', 'robust_capacity', 'budgeted_uncertainty', 'demand_scenarios', 'scenarios')
ROUTING_CONTRADICTIONS = (('fixed_fleet', 'unlimited_fleet'), ('homogeneous_fleet', 'heterogeneous_fleet'),
                          ('single_depot', 'multiple_depots'), ('symmetric_costs', 'asymmetric_costs'))
SCHEDULING_PINS = ('0.1.0', '0.1.1', '0.2.0', '0.4.0', '0.5.0', '0.1.0a4', '0.1.0-alpha.4')
LP_PINS = ('0.37.0', '0.38.0', '0.39.0', '0.41.0', '0.42.0', '0.44.0')
SELECTION_FAMILIES = ('knapsack', 'integer', 'graph', 'packing', 'assignment')
SELECTION = ('integer', 'binary', 'binary_selection', 'conflicts', 'independent_set', 'set_packing',
             'multidimensional')
PARTITION = ('integer', 'binary', 'duty_partition', 'exact_partition')
ASSIGNMENT = ('integer', 'binary', 'bin_packing', 'generalized_assignment', 'multidimensional', 'conflicts')
# A colouring statement can name a clique as a lower bound. With both features,
# only an explicit objective direction chooses between colouring and clique.
COLOURING = ('graph_coloring', 'clique', 'conflicts', 'integer', 'binary')
RECOURSE = ('integer', 'binary', 'two_stage', 'continuous_recourse', 'stochastic', 'scenarios', 'divisible')
GENERIC_EXCLUSIONS = frozenset(ROUTING_UNCERTAINTY + (
    'stochastic', 'unrecognized_uncertainty', 'travel_uncertainty', 'two_stage',
    'continuous_recourse', 'integer_recourse', 'budgeted_rows', 'nonlinear', 'quadratic', 'geometric_packing', 'clique', 'colouring_variant',
)) | DISPATCH_FEATURES

FEATURE_CONSTRUCTION = {
    ('scheduling', 'resource_provisioning'): (
        'Precedence-feasible scheduling with peak-load cost',
        'Find precedence-feasible start times within any project deadline. Replay concurrent resource use over the project '
        'and provide the smallest allowed amount of each resource that covers its peak. Keep every fixed capacity. '
        'Recheck all precedences and the objective when moving activities.'),
    ('knapsack', 'submodular_selection'): (
        'Cardinality-constrained construction using marginal gains',
        'Score feasible additions by their gain for the current subset, using your own implementation of the set function. '
        'Keep the best checked subset and evaluate bounded exchanges using the full set function.'),
    ('inventory', 'maritime_inventory_routing'): (
        'Joint voyage and inventory construction with bounded repair',
        'Construct complete timed voyages with transfers. Replay vessel cargo and port stock over time '
        'across all voyages. Repair stock or cargo violations before evaluating complete voyage costs.'),
}

# The specialized APIs below have a fixed objective direction. A transform
# would require an independent, problem-specific check before recommending it.
MINIMIZATION = frozenset((
    'divisible-delivery-pickup', 'fixed-fleet-cvrp', 'rich-routing', 'pyvrp-routing', 'routing-dimensions', 'fixed-job-shop', 'duty-partition',
    'parallel-completion', 'parallel-load', 'project-rcpsp', 'project-calendar', 'nurse-roster',
    'cardinality-qp', 'shift-roster', 'partition-repair', 'scenario-recourse', 'period-routing', 'darp-routing',
    'graph-colouring', 'perishable-scenario-tree-cp-sat', 'fixed-route-shuttle-cp-sat',
)) | {strategy.id for strategy in SCHEDULING_STRATEGIES if strategy.id != 'tree-profit'}


NEW_SCHEDULING_CAPABILITIES = tuple(
    Capability(strategy.id, 'scheduling-craft', (strategy.family,), strategy.method,
               'Check that the scheduling model represents every original decision and constraint.',
               requires=strategy.requires,
               supports=(*strategy.requires, *strategy.supports, 'integer'),
               pins=SCHEDULING_GUIDE_PINS,
               requires_packages=MIP_PACKAGES if strategy.optional_mip else ())
    for strategy in SCHEDULING_STRATEGIES
)

# Earlier compatible entries take precedence within each backend.
CAPABILITIES = (
    Capability('divisible-delivery-pickup', 'vrp-craft', ('routing',),
               'Use vrp_craft.vrpddp with a separate feasible route constructor',
               'For an unlimited fleet and one depot, verify that each delivery and pickup is atomic, '
               'can travel separately and uses the required distance rounding. Translate expanded IDs '
               'and recompute the load after every operation.',
               requires=('separate_pickup_delivery', 'unlimited_fleet'),
               supports=EUCLIDEAN + ('pickup_delivery', 'separate_pickup_delivery', 'unlimited_fleet', 'divisible',
                         'symmetric_costs', 'integer', 'single_depot', 'homogeneous_fleet'),
               pins=('0.7.0', '0.6.2', '0.6.1', '0.6.0', '0.5.0', '0.4.0', '0.3.0', '0.4.0a1', '0.4.0-alpha.1')),
    Capability('darp-routing', 'vrp-craft', ('routing',), 'Continuous-time dial-a-ride with homogeneous vehicles',
               'Improve a checked paired solution when travel is Euclidean and vehicle, route and ride limits '
               'fit the common depot and fleet model.',
               requires=('paired_pickup_delivery', 'time_windows', 'homogeneous_fleet', 'euclidean_travel'),
               supports=DARP, pins=('0.7.0', '0.6.2', '0.6.1', '0.6.0'), requires_any=('ride_time', 'route_duration')),
    Capability('fixed-fleet-cvrp', 'vrp-craft', ('routing',), 'Fixed-fleet capacitated route search',
               'The dispatch solver fits a single depot, symmetric costs, a uniform fixed fleet and mandatory '
               'single-visit customers. Check that the instance satisfies all four requirements.',
               requires=CVRP, supports=CVRP + EUCLIDEAN + ('integer',), pins=FIXED_CVRP_PINS),
    Capability('rich-routing', 'vrp-craft', ('routing',), 'Rich routing with mode-aware insertion and exchange',
               'Use closed, single-trip routes to combine hard service-start windows, per-vehicle capacities '
               'or required road services. For robust capacity, match the route-load uncertainty definition.',
               supports=ROUTING_RICH + ROUTING_UNCERTAINTY, pins=('0.7.0', '0.6.2', '0.6.1', '0.6.0', '0.5.0', '0.4.0'),
               requires_any=('time_windows', 'required_edges', 'heterogeneous_fleet', 'robust_capacity')),
    Capability('rich-routing', 'vrp-craft', ('routing',), 'Rich routing with mode-aware insertion and exchange',
               'Use closed, single-trip routes with hard service-start windows, per-vehicle capacities '
               'and mandatory road services where required.',
               requires=('time_windows',), supports=ROUTING_RICH, pins=('0.4.0a1', '0.4.0-alpha.1')),
    Capability('tour-oracle', 'vrp-craft', ('routing',), 'Cached single-tour cost for a fixed subset',
               'Price an already selected subset using symmetric travel costs and a single depot. '
               'Check coverage and cache by subset only within a fixed cost and depot profile.',
               supports=TOUR_ROUTING, pins=('0.7.0', '0.6.2', '0.6.1', '0.6.0', '0.5.0'), requires_any=('period_routing', 'visit_groups')),
    Capability('fixed-job-shop', 'scheduling-craft', ('scheduling',), 'Fixed-machine weighted-tardiness job shop',
               'The declared build supports ordered operations on fixed resources with release '
               'dates and weighted tardiness. Match the objective and integer time representation.',
               requires=('job_shop', 'weighted_tardiness'), supports=JOB_SHOP,
               pins=SCHEDULING_PINS),
    Capability('duty-partition', 'scheduling-craft', ('exact_cover',), 'Search and repair over an enumerated duty pool',
               'The declared build can choose minimum-cost duties from a supplied pool. Each trip '
               'must be covered exactly once and duty costs must be finite and nonnegative.',
               requires=('duty_partition',), supports=PARTITION,
               pins=SCHEDULING_PINS),
    Capability('parallel-completion', 'scheduling-craft', ('scheduling',), 'Parallel weighted completion',
               'Minimize the weighted sum of completion times using each job’s machine-specific duration.',
               requires=('parallel_machines', 'weighted_completion'),
               supports=('parallel_machines', 'weighted_completion', 'identical_job_machines', 'nonidentical_machines', 'integer'),
               pins=SCHEDULING_PINS),
    Capability('parallel-load', 'scheduling-craft', ('scheduling',), 'Normalized load deviation on identical parallel machines',
               'Assign each job to one identical machine and minimize the Euclidean load deviation divided by mean load.',
               requires=('parallel_machines', 'load_deviation'),
               supports=('parallel_machines', 'load_balance', 'load_deviation', 'identical_job_machines', 'integer'),
               pins=SCHEDULING_PINS),
    Capability('project-rcpsp', 'scheduling-craft', ('scheduling',), 'Resource-constrained project scheduling',
               'Map job modes, precedence and renewable and nonrenewable capacities. Verify the project '
               'objective against the solver’s total project delay and makespan tie-break.',
               requires=('project_scheduling', 'renewable_resources', 'project_delay'),
               supports=('project_scheduling', 'renewable_resources', 'project_delay', 'makespan',
                         'precedence', 'multimode', 'integer'),
               pins=SCHEDULING_PINS),
    Capability('project-calendar', 'scheduling-craft', ('scheduling',), 'Project makespan with resource periods',
               'Map precedence lags and total resource use over specified periods. Check that the zero-duration '
               'sink represents the objective and validate the deadline convention.',
               requires=('project_scheduling', 'period_resource_budget', 'makespan'),
               supports=('project_scheduling', 'period_resource_budget', 'resource_calendar', 'makespan',
                         'precedence', 'renewable_resources', 'integer', 'signed_start_lags'), pins=SCHEDULING_PINS),
    Capability('nurse-roster', 'scheduling-craft', ('scheduling',), 'Skill and shift nurse rostering',
               'Map shift and skill coverage, nurse contracts and penalties to their corresponding fields.',
               requires=('nurse_roster',), supports=('nurse_roster', 'shift_roster', 'roster_coverage_mode', 'integer'),
               pins=SCHEDULING_PINS),
    Capability('shift-roster', 'scheduling-craft', ('scheduling',), 'Shift coverage and request penalties',
               'Match staffing deviation penalties, individual bounds and forbidden shift successions.',
               requires=('shift_roster',), supports=('shift_roster', 'roster_coverage_mode', 'integer'), pins=SCHEDULING_PINS),
    *NEW_SCHEDULING_CAPABILITIES,
    Capability('partition-repair', 'lp-ip-craft', ('exact_cover',), 'Opt-in exact partition repair',
               'Supply an explicit exact-cover pool. Keep a checked feasible partition and a fallback if repair stalls.',
               supports=PARTITION, pins=LP_PINS, requires_any=('duty_partition', 'exact_partition')),
    Capability('graph-colouring', 'lp-ip-craft', ('graph', 'integer', 'assignment'), 'Minimum graph colouring',
               'Give every vertex every colour with unit opening costs and the edges as conflicts. '
               'Recount colours and recheck every edge after decoding.',
               requires=('graph_coloring',), supports=COLOURING, pins=('0.44.0', '0.42.0', '0.41.0', '0.39.0')),
    Capability('binary-clique', 'lp-ip-craft', ('graph', 'integer'), 'Maximum weighted clique',
               'Supply allowed clique edges and nonnegative vertex weights for a maximization objective.',
               requires=('clique',), supports=('clique', 'integer', 'binary', 'binary_selection', 'graph_coloring'),
               pins=LP_PINS),
    Capability('cardinality-qp', 'highspy', ('linear', 'integer'), 'Convex quadratic optimization on limited supports',
               'Fix excluded positions to zero, solve the convex continuous model and try one-for-one exchanges.',
               requires=('cardinality_qp', 'quadratic'), supports=('cardinality_qp', 'nonlinear', 'quadratic', 'divisible'),
               pins=CARDINALITY_QP_HIGHS_PINS),
    Capability('quadratic-selection', 'lp-ip-craft', SELECTION_FAMILIES, 'Binary pairwise objective selection',
               'Use binary decisions with linear rows and enumerate each pairwise objective term once.',
               requires=('quadratic',), supports=SELECTION + ('quadratic',), pins=LP_PINS,
               requires_any=('binary', 'binary_selection')),
    Capability('binary-assignment', 'lp-ip-craft', ('assignment', 'packing', 'integer'), 'Capacitated binary assignment',
               'Assign items to eligible bins and enforce capacities, mandatory assignment and opening costs.',
               supports=ASSIGNMENT, pins=LP_PINS, requires_any=('bin_packing', 'generalized_assignment')),
    Capability('binary-selection', 'lp-ip-craft', SELECTION_FAMILIES, 'Binary selection with sparse rows and conflicts',
               'Use a binary variable per item and enforce every capacity row and forbidden selection pair.',
               supports=SELECTION, pins=LP_PINS, requires_any=('binary_selection', 'independent_set', 'set_packing')),
    Capability('scenario-recourse', 'lp-ip-craft', MIP_FAMILIES, 'Finite-scenario continuous LP recourse',
               'Model common first-stage decisions and scenario-specific continuous recourse with linked rows.',
               requires=('two_stage', 'continuous_recourse', 'scenarios'), supports=RECOURSE, pins=LP_PINS),
    Capability('budgeted-robust', 'lp-ip-craft', MIP_FAMILIES, 'Budgeted robust linear rows',
               'Confirm the uncertain coefficients and row deviation budget before building the counterpart.',
               requires=('budgeted_rows',),
               supports=('integer', 'binary', 'divisible', 'budgeted_uncertainty', 'budgeted_rows', 'robust'), pins=LP_PINS),
    Capability('repeated-lp', 'lp-ip-craft', MIP_FAMILIES, 'Related continuous LP solves with a persistent session',
               'Reuse immutable matrix structure and a compatible basis across related objective or bound changes.',
               requires=('repeated_lp',), supports=('repeated_lp', 'divisible'), pins=LP_PINS),
    Capability('pyvrp-routing', 'pyvrp', ('routing',), 'Capacitated point routing with time windows and prizes',
               'Use integer travel costs and times, bounded vehicle types and one visit per served customer. '
               'Match the penalty for an omitted optional visit and validate the full original route set.',
               supports=PYVRP_ROUTING, pins=PYVRP_PINS,
               requires_any=('capacitated_vehicle_routing', 'time_windows', 'service_times', 'route_duration',
                             'heterogeneous_fleet', 'multiple_depots', 'prizes', 'asymmetric_costs')),
    Capability('routing-dimensions', 'ortools', ('routing',), 'Routing search with explicit resource dimensions',
               'Model point visits with dimensions for time and capacity. Represent pairing, eligibility, '
               'route endpoints and optional visits explicitly wherever the checker requires them. Use exact '
               'integer units for the modeled costs and resources.',
               supports=POINT_ROUTING),
    Capability('period-routing', 'highspy', ('routing',), 'Alternate replenishment decisions and route costs',
               'Assign visits and quantities across periods before routing each period. '
               'Keep a complete feasible plan while refining estimated transportation costs.',
               requires=('period_routing',),
               supports=CVRP + EUCLIDEAN + ('integer', 'period_routing', 'unlimited_fleet', 'divisible', 'production_setups'),
               pins=PERIOD_ROUTING_HIGHS_PINS),
    Capability('scheduling-cp-sat', 'ortools', ('scheduling',), 'Finite-domain CP-SAT scheduling',
               'Model integer starts and assignments with explicit precedence, resource and setup constraints. '
               'Check the horizon and coefficient ranges before building the model.',
               requires=('integer',), supports=SCHEDULE),
    Capability('sparse-set-partitioning', 'lp-ip-craft', ('exact_cover',), 'Sparse binary set-partitioning model',
               'Use one binary variable per supplied set and one exact coverage row per item. The repository '
               'comparison exercises this formulation with the native backend.',
               supports=PARTITION),
    Capability('highs-linear-model', 'highspy', MIP_FAMILIES, 'Bounded sparse linear or mixed-integer optimization',
               'Use HiGHS when all objective terms and feasibility constraints have a sparse linear formulation. '
               'Retrieve an available incumbent and verify its original decision values and units.'),
    Capability('lp-ip-linear-model', 'lp-ip-craft', MIP_FAMILIES, 'Bounded native sparse LP or mixed-integer optimization',
               'Use the native LP-IP-craft backend for sparse linear rows and bounded variables if the declared '
               'build supports the model. Check residuals and integrality after translating the incumbent.'),
    Capability('scipy-linear-model', 'scipy', MIP_FAMILIES, 'Bounded sparse linear or mixed-integer optimization',
               'Use the declared SciPy release for a verified linear formulation, retaining integrality where '
               'required. Account for sparse model construction in the time budget.'),
    Capability('perishable-scenario-tree-cp-sat', 'ortools', ('inventory',),
               'Scenario-tree CP-SAT with expiry-ordered stock and supplier activation',
               'The declared CP-SAT backend can model integer node orders, lot transitions and reified charges.',
               requires=(PERISHABLE_TREE,),
               supports=(PERISHABLE_TREE, 'integer', 'binary', 'stochastic', 'scenarios', 'demand_scenarios',
                         'integer_recourse')),
    Capability('fixed-route-shuttle-cp-sat', 'ortools', ('scheduling',),
               'Fixed-route trip dispatch CP-SAT with reusable fleet intervals',
               'Integer dispatch chooses departure times, catalogue routes and boardings subject to release and fleet limits.',
               requires=(FIXED_ROUTE_SHUTTLE,),
               supports=(FIXED_ROUTE_SHUTTLE, 'integer', 'binary', 'ride_time', 'fixed_fleet',
                         'homogeneous_fleet', 'single_depot', 'release_dates', 'route_duration',
                         'capacitated_vehicle_routing', 'deadline_exception', 'passenger_queue')),
)

DISPATCH_CP_SAT = frozenset(option.id for option in CAPABILITIES if DISPATCH_FEATURES.intersection(option.requires))


# Exact releases that ship the optional structured-model entry points, each checked
# against its wheel: lp_ip_craft.perishable (0.41.0, 0.42.0, 0.44.0),
# scheduling_craft.shuttle (0.4.0, 0.5.0) and vrp_craft.fixed_route (0.7.0). A package name
# or any other pin never advertises them.
STRUCTURED_HELPER_PINS = {'lp-ip-craft': ('0.41.0', '0.42.0', '0.44.0'), 'scheduling-craft': ('0.4.0', '0.5.0'),
                          'vrp-craft': ('0.7.0',)}
HELPER_PACKAGES = {
    'lp_ip_craft.perishable.solve': 'lp-ip-craft',
    'scheduling_craft.shuttle.solve': 'scheduling-craft',
    'vrp_craft.fixed_route.assign': 'vrp-craft',
}
HELPER_CALLS = {
    'lp_ip_craft.perishable.solve': 'lp_ip_craft.perishable.solve(instance, time_limit=remaining, seed=0)',
    'scheduling_craft.shuttle.solve': 'scheduling_craft.shuttle.solve(instance, time_limit=remaining, seed=0)',
    'vrp_craft.fixed_route.assign': 'vrp_craft.fixed_route.assign(instance, trips, time_limit=remaining)',
}
SHUTTLE_FIELDS = ('fleet_size, capacity, last_departure (inclusive), wait_weight, ride_weight, '
                  'arrivals [{time, counts}] with counts by destination, routes [{stops, ride_times, duration}]; '
                  'integers, zero-based IDs')
PERISHABLE_FIELDS = (
    'instance: days, cold_capacity, regular_capacity and express_capacity by day, express_days, express_fee, '
    'suppliers [{fee, threshold, rebate}], items [{initial, pack, volume, supplier, lead, minimum, regular, '
    'express, hold, expire, lost}] with initial as units by remaining shelf life, earliest expiry first, and '
    'demand with rows 2*b and 2*b+1 for the two outcomes after decision node b of a complete binary tree '
    'numbered breadth-first; nonnegative Python ints. Answer: {regular, express, objective_value} with '
    'node-by-item orders in packs; objective_value sums all complete paths (divide by 1 << days for the mean).')
# What a request states about each advertised helper. Field names follow the library docs.
# The comparisons are the review measurements of 19 December 2026 on large generated cases.
HELPER_NOTES = {
    'lp_ip_craft.perishable.solve': (
        'lp_ip_craft.perishable.solve(instance, time_limit=1.0, seed=0), lp-ip-craft 0.41.0, standard library. '
        + PERISHABLE_FIELDS + ' It takes no start and gives no bound. ValueError means malformed input or no feasible policy; '
        'lp_ip_craft.perishable.evaluate(instance, plan) returns the cost or raises ValueError. The limit is '
        'cooperative; input preparation and the first policy check are not interrupted. On large generated cases '
        'it was 1.5% worse than a good custom solver.'),
    'scheduling_craft.shuttle.solve': (
        'scheduling_craft.shuttle.solve(instance, time_limit=1.0, seed=0), scheduling-craft 0.4.0, with a CP-SAT '
        'phase only if OR-Tools is installed. instance: ' + SHUTTLE_FIELDS + '. Vehicles are ready at time zero, '
        'a trip holds its vehicle for the route duration and carries at least one passenger, and returns may '
        'pass last_departure. Answer: {trips [{vehicle, departure, route, board}], objective_value} with board '
        "aligned with the route's stops, or None when no timetable was found, which proves nothing. Invalid input "
        'raises ValueError; scheduling_craft.shuttle.evaluate(instance, solution) checks a plan. The limit is '
        'cooperative and a call can end tens of milliseconds late. On large generated cases it was 17% worse '
        'than a good custom solver.'),
    'vrp_craft.fixed_route.assign': (
        'vrp_craft.fixed_route.assign(instance, trips, *, time_limit=None), vrp-craft 0.7.0, standard library. '
        'instance: ' + SHUTTLE_FIELDS + '; trips: slots with vehicle, departure and route (any board is ignored). '
        'It reassigns boarding at minimum cost, wait_weight * (departure - arrival time) + ride_weight * ride '
        'time per passenger, and keeps every departure, vehicle and route; unused slots are omitted. Answer: '
        '{trips with board, objective_value}, or None when the slots cannot carry every passenger or the time '
        'runs out. Malformed input or overlapping slots on one vehicle raise ValueError. Pass a finite '
        'time_limit; None is unbounded. Run it as a post-pass on your own feasible timetable: on large generated '
        'cases it improved a custom timetable by 2.7% and never made a result worse.'),
}
HELPER_ADVICE = (
    'Keep your own constructor and search as the main line. A helper is an optional extra candidate: give it '
    'a bounded share of the remaining time, validate its answer with your own independent check, compare it '
    'with your own incumbent and keep the better one.')
SHUTTLE_HELPER_USAGE = (
    "For fixed_route_shuttle the adapter tries scheduling_craft.shuttle.solve only when 'scheduling-craft' "
    "and 'ortools' are both named, then vrp_craft.fixed_route.assign on the better timetable when 'vrp-craft' "
    "is named. Name only 'vrp-craft' for the boarding post-pass on your own timetable.")


# HiGHS (highspy 1.15.1) and OR-Tools 9.15.6755, which PyJobShop loads, cannot share a process.
HIGHS_CONFLICTS = ('ortools', 'pyjobshop')
# lp-ip-craft 0.42.0 adds starting_plan to perishable.solve and the LP-guided perishable.lp_start;
# scheduling-craft 0.5.0 adds initial to shuttle.solve and recovery steps. Their notes replace
# those above only for these pins, so requests for 0.41.0 and 0.4.0 keep their bytes. The
# measurement is the library authors' on generated instances (lp-ip-craft 0.42.0 release).
PERISHABLE_START_NOTE = (
    'lp_ip_craft.perishable.solve(instance, time_limit=1.0, seed=0, *, starting_plan=None), lp-ip-craft 0.42.0, '
    'standard library. ' + PERISHABLE_FIELDS + ' starting_plan takes your own checked plan as {regular, '
    'express}; an objective_value key is accepted only as the exact Python int cost, so leave it out. solve '
    'checks the start, also at time_limit=0, and never returns a costlier plan, so pass your own checked plan. '
    'It gives no bound. ValueError means malformed input, an invalid start or no feasible policy; '
    'lp_ip_craft.perishable.evaluate(instance, plan) returns the cost or raises ValueError. The limit is '
    'cooperative; input preparation and policy checks are not interrupted, so keep an outer deadline. On large '
    'generated cases solve without a start was 1.5% worse than a good custom solver.')
# lp-ip-craft 0.44.0 keeps these calls. Its additions (evaluate_batch, perishable_quantity and
# perishable_dp) are not advertised, so its notes differ from those of 0.42.0 only in the version.
PERISHABLE_START_PINS = ('0.42.0', '0.44.0')
PERISHABLE_LP_START = (
    ' LP-guided start, needs highspy and NumPy: lp_ip_craft.perishable.lp_start(instance, time_limit=budget, '
    'model=lp_ip_craft.perishable_lp.build_stages(instance), starting_plan=plan).plan is a checked integral plan '
    '(the checked fallback when HiGHS is missing or nothing better is found); build_stages raises ValueError for a '
    'zero item volume, so guard the call. Use it only when '
    'the time limit is 60 s or more, with a budget of at most 10 s and at most 23% of the remaining search time, '
    'then pass the cheaper checked plan to solve(..., starting_plan=...). Always pass the stage model: without '
    'model, lp_start builds the full model, which is too large beyond small trees. The LP bound of the stage '
    'model is valid but weak; do not use it as a stopping rule. Never load HiGHS in a process that also uses '
    'OR-Tools or PyJobShop. Its limits are cooperative too. The library authors measured on 24 unseen generated '
    'trees at 60 s that the pipeline better of two own policies, stage LP start, library search was 7.78% '
    'cheaper on average than a strong custom solver.')
PERISHABLE_NO_HIGHS = (
    ' The LP-guided start perishable.lp_start is left out because it needs highspy, which is not declared.')
PERISHABLE_HIGHS_CONFLICT = (
    ' The LP-guided start perishable.lp_start is left out because it loads HiGHS, which cannot share a process '
    'with the declared OR-Tools or PyJobShop.')
SHUTTLE_START_NOTE = (
    'scheduling_craft.shuttle.solve(instance, time_limit=1.0, seed=0, *, initial=None), scheduling-craft 0.5.0, '
    'with a CP-SAT phase only if OR-Tools is installed. instance: ' + SHUTTLE_FIELDS + '. Vehicles are ready at '
    'time zero, a trip holds its vehicle for the route duration and carries at least one passenger, and returns '
    'may pass last_departure. Answer: {trips [{vehicle, departure, route, board}], objective_value} with board '
    "aligned with the route's stops, or None when no timetable was found, which proves nothing. initial takes "
    'your own checked plan in the same format (trips with exactly these four keys and an int objective_value); '
    'an invalid one raises ValueError, and it is returned when nothing better is found. Recovery steps give more '
    'near-saturated instances a plan than 0.4.0, but None remains possible without initial. Invalid input raises '
    'ValueError; scheduling_craft.shuttle.evaluate(instance, solution) checks a plan. The limit is cooperative '
    'and on large instances a call can end a tenth of a second or more late. Apart from the recovery steps and '
    'a tighter dispatch model for saturated fleets, its searches are those of 0.4.0, which on large generated '
    'cases was 17% worse than a good custom solver. The optional flow module scheduling_craft.shuttle_flow '
    'needs HiGHS and therefore must not share a process with the CP-SAT phase; it is not advertised here.')
INVENTORY_START_USAGE = (
    'For perishable_scenario_tree the adapter passes your checked incumbent to solve as starting_plan.')
INVENTORY_LP_USAGE = (
    " Name 'highspy' as well, and neither 'ortools' nor 'pyjobshop', only when the time limit is 60 s or more: "
    'with at least 30 s left before your deadline and neither module loaded, the adapter first tries lp_start '
    'with the stage model for min(10 s, 23% of the remaining time) and keeps its plan only if it is checked and '
    'strictly cheaper.')
SHUTTLE_START_USAGE = ' The adapter passes your checked timetable to shuttle.solve as initial.'


def helper_pin(declared, package):
    pin = declared.get(package)
    return None if pin is None else pin.lower().removeprefix('v')


def lp_start_advertised(declared):
    """The LP-guided inventory start needs HiGHS in a process without OR-Tools."""
    return 'highspy' in declared and not any(name in declared for name in HIGHS_CONFLICTS)


def helper_note(name, declared):
    """Return the request note on an advertised helper for the declared pins."""
    pin = helper_pin(declared, HELPER_PACKAGES[name])
    if name == 'lp_ip_craft.perishable.solve' and pin in PERISHABLE_START_PINS:
        note = PERISHABLE_START_NOTE.replace('lp-ip-craft 0.42.0', f'lp-ip-craft {pin}')
        if lp_start_advertised(declared):
            return note + PERISHABLE_LP_START
        return note + (PERISHABLE_HIGHS_CONFLICT if 'highspy' in declared else PERISHABLE_NO_HIGHS)
    if name == 'scheduling_craft.shuttle.solve' and pin == '0.5.0':
        return SHUTTLE_START_NOTE
    return HELPER_NOTES[name]


def helper_advice(names, declared):
    """Return the advice of a request that advertises these helpers."""
    if 'lp_ip_craft.perishable.solve' in names:
        if helper_pin(declared, 'lp-ip-craft') not in PERISHABLE_START_PINS:
            return HELPER_ADVICE
        return (HELPER_ADVICE + ' ' + INVENTORY_START_USAGE
                + (INVENTORY_LP_USAGE if lp_start_advertised(declared) else ''))
    advice = HELPER_ADVICE + ' ' + SHUTTLE_HELPER_USAGE
    if 'scheduling_craft.shuttle.solve' in names and helper_pin(declared, 'scheduling-craft') == '0.5.0':
        advice += SHUTTLE_START_USAGE
    return advice


def helper_released(declared, package):
    pin = declared.get(package)
    return pin is not None and pin.lower().removeprefix('v') in STRUCTURED_HELPER_PINS[package]


def advertised_helpers(feature, declared):
    """Return the helper names for the declared exact pins, in call order."""
    names = []
    if feature == PERISHABLE_TREE and helper_released(declared, 'lp-ip-craft'):
        names.append('lp_ip_craft.perishable.solve')
    if feature == FIXED_ROUTE_SHUTTLE:
        # The shuttle solver is advertised with OR-Tools only, which enables its CP-SAT phase.
        if 'ortools' in declared and helper_released(declared, 'scheduling-craft'):
            names.append('scheduling_craft.shuttle.solve')
        if helper_released(declared, 'vrp-craft'):
            names.append('vrp_craft.fixed_route.assign')
    return names


def dispatch_translation(feature, declared):
    """Advertise optional helpers only for exact pins known to contain them."""
    calls = [HELPER_CALLS[name] for name in advertised_helpers(feature, declared)]
    if not calls:
        return []
    return [
        'Optional helper calls to consider if the actual installed API matches the original contract: '
        + ' or '.join(calls) + '.',
        'Import each optional module lazily inside improve. Treat ImportError as unavailable, and verify the '
        'entry point is callable and its contract and arguments match before use. A permitted package or '
        'version pin does not establish module availability. Keep the checked floor and run the standalone '
        'strategy when a helper is absent, fails, times out or yields an invalid candidate.',
    ]


def translation(family):
    """State the checks required of a generated adapter in the original contract."""
    guide = {
        'routing': 'Preserve depots, customer and request IDs, visit order, fleet limits, physical time and load units. '
                   'Verify window boundaries and rounding, then recompute load and time at every stop.',
        'scheduling': 'Preserve job, operation and resource IDs, physical time, calendars and initial machine states. '
                      'Decode every start, resource and mode, then check precedence, setup, coverage and resource usage.',
        'network_design': 'Decode selected arc IDs and per-commodity usage. Check connectivity, shared capacity and fixed charges.',
        'network_flow': 'Keep original arc IDs even for parallel arcs. Decode each commodity and verify node balances and shared capacity.',
        'assignment': 'Decode original item and agent IDs. Check coverage, eligibility, quotas and original resource consumption.',
        'packing': 'Decode original item and container IDs and any coordinates or orientation. Check capacity and all geometric constraints.',
    }
    return [
        'Write the mapping for every original decision and constraint. Preserve IDs, indexing, units, '
        'time conventions, calendars, initial state and every objective term.',
        *([guide[family]] if family in guide else []),
        'Decode and independently check the complete solution in original units before publication. '
        'Recompute the objective from the decoded decisions.',
        'If any rule or objective term is omitted or relaxed, use the result only to propose moves or solve '
        'a subproblem. Repair omitted rules and publish only a complete checked original solution.',
    ]


def scheduling_mappings(identifier, features, objective):
    """Return the proven exceptions to each candidate's scheduling constraints."""
    accepted = {}
    unresolved = {}
    all_deadline = 'integer_completion_deadline' in features
    sink_deadline = 'integer_sink_deadline' in features
    sink_scope = sink_deadline or 'sink_deadline_scope' in features
    exception = 'deadline_exception' in features
    for descriptor in ('hard_horizon', 'hard_deadline'):
        if descriptor not in features:
            continue
        if identifier == 'project-calendar':
            if all_deadline and not sink_scope and not exception and 'zero_duration_sink' in features:
                accepted[descriptor] = 'calendar_all_deadline'
            elif sink_deadline and not all_deadline and not exception:
                accepted[descriptor] = 'calendar_sink_deadline'
            else:
                unresolved[descriptor] = (
                    'Require one exact integer deadline convention and a zero-duration sink.'
                )
        elif identifier == 'project-rcpsp':
            unresolved[descriptor] = 'MultimodeRCPSP has no external deadline field.'
        elif identifier == 'scheduling-cp-sat':
            if all_deadline and not sink_scope and not exception:
                accepted[descriptor] = 'cp_completion_deadline'
            else:
                unresolved[descriptor] = 'Require an explicit inclusive completion bound for all activities in integer ticks.'
    if identifier in ('project-calendar', 'project-rcpsp'):
        if 'total_completion' in features:
            unresolved['total_completion'] = (
                'The project API minimizes sink start.' if identifier == 'project-calendar'
                else 'The project API minimizes total project delay with a makespan tie-break.'
            )
        if 'overtime_costs' in features:
            unresolved['overtime_costs'] = 'The project API has no priced extra-capacity decision.'
    if identifier == 'scheduling-cp-sat':
        # A referenced metric is not sufficient evidence of an objective.
        competing = features.intersection({
            'makespan', 'weighted_completion', 'weighted_tardiness', 'load_balance',
            'unsupported_scheduling_objective',
        })
        if 'total_completion' in features:
            if ('required_completion_sum' in features and objective != 'maximize'
                    and not features.intersection({'optional_jobs', 'optional_completion_jobs', 'overtime_costs',
                                                   'qualified_completion_sum'})
                    and not competing):
                accepted['total_completion'] = 'cp_completion_sum'
            else:
                unresolved['total_completion'] = (
                    'Require explicit minimization of unweighted completion times for mandatory jobs '
                    'and an unambiguous objective. No absent-job contribution is inferred.'
                )
        if 'overtime_costs' in features:
            if ('bounded_integer_overtime' in features and objective != 'maximize'
                    and not features.intersection({
                        'unbounded_overtime', 'divisible', 'work_intensity', 'total_completion',
                        'nonlinear_overtime_tariff',
                    }) and not competing):
                accepted['overtime_costs'] = 'cp_integer_overtime'
            else:
                unresolved['overtime_costs'] = (
                    'Require optional integer capacity with finite bounds and an explicit '
                    'resource-period index, linear tariff, units and minimization objective.'
                )
    return accepted, unresolved


def assess(option, family, features, objective, declared, uncertain, contradictions):
    """Explain the contract of one candidate, including every failed guard."""
    expected = ('minimize' if option.id in MINIMIZATION else
                'maximize' if option.id in ('binary-clique', 'tree-profit') else None)
    missing = sorted(set(option.requires) - features)
    missing_any = list(option.requires_any) if option.requires_any and not features.intersection(option.requires_any) else []
    pin = declared.get(option.backend)
    mapped, unresolved = scheduling_mappings(option.id, features, objective)
    unsupported = sorted(features - set(option.supports) - SCHEDULING_MAPPING_EVIDENCE.keys() - mapped.keys()
                         if option.supports is not None else features.intersection(GENERIC_EXCLUSIONS))
    dependencies = sorted(({option.backend} | set(option.requires_packages)) - declared.keys())
    accepted_pins = ('0.2.0', '0.4.0', '0.5.0') if 'calendar_sink_deadline' in mapped.values() else option.pins
    pin_mismatch = option.backend in declared and accepted_pins and (
        pin is None or pin.lower().removeprefix('v') not in accepted_pins)
    robust_features = features.intersection(ROUTING_UNCERTAINTY)
    robust_modes = features.intersection(('budgeted_uncertainty', 'demand_scenarios'))
    robust_mismatch = option.id == 'rich-routing' and robust_features and (
        'robust_capacity' not in features or len(robust_modes) != 1
        or ('scenarios' in features and 'demand_scenarios' not in robust_modes))
    ambiguous_colour = (option.id in ('graph-colouring', 'binary-clique')
                        and features.issuperset(('clique', 'graph_coloring'))
                        and objective not in ('minimize', 'maximize'))
    blockers = [reason for blocked, reason in (
        (uncertain, 'classifier_uncertain'),
        (family not in option.families, 'family_mismatch'),
        (contradictions, 'contradictory_features'),
        (missing, 'missing_required_features'),
        (missing_any, 'missing_any_required_feature'),
        (unsupported, 'unsupported_constraints'),
        (dependencies, 'missing_dependencies'),
        (pin_mismatch, 'pin_mismatch'),
        (expected and objective in ('minimize', 'maximize') and objective != expected, 'objective_mismatch'),
        (ambiguous_colour, 'ambiguous_colour_objective'),
        (robust_mismatch, 'unmatched_uncertainty_model'),
    ) if blocked]
    return dict(id=option.id, backend=option.backend, families=list(option.families),
                objective=objective, required_objective=expected, model_reason=option.reason, required_features=list(option.requires),
                requires_any_features=list(option.requires_any), missing_features=missing,
                missing_any_features=missing_any, contradictions=contradictions,
                unsupported_constraints=unsupported, missing_dependencies=dependencies,
                accepted_pins=list(accepted_pins), declared_pin=pin, blockers=blockers,
                status='blocked' if blockers else 'compatible',
                **({'constraint_mappings': mapped} if mapped else {}),
                **({'unresolved_constraints': unresolved} if unresolved else {}))


# These signals of the classifier hold for many scheduling, flow and storage tasks too.
KNAPSACK_VOCABULARY = {'value under weight limit', 'chosen items'}


def select(profile: dict, packages: list[str], seconds: float) -> dict:
    """Return an ordered portfolio with a dependency-free fallback and floor."""
    if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
            or not math.isfinite(seconds) or seconds <= 0):
        raise ValueError('seconds must be a positive finite number')
    declared = package_declarations(packages)
    family = profile.get('family', 'unknown')
    features = set(profile.get('features', ()))
    uncertain = family not in PYTHON or family == 'unknown' or profile.get('confidence') not in ('high', 'medium')
    short = seconds <= SHORT_LIMIT

    method, floor = PYTHON['unknown' if uncertain else family]
    if not uncertain:
        construction_family = 'inventory' if family == 'routing' and 'maritime_inventory_routing' in features else family
        for (domain, feature), construction in FEATURE_CONSTRUCTION.items():
            if construction_family == domain and feature in features:
                method, floor = construction
        if family == 'graph' and 'cycle_chain_packing' in features:
            floor += (' Build directed cycles and chains from eligible starts. Enforce global vertex '
                      'disjointness, length limits and quotas when exchanging whole paths.')
        if family == 'scheduling' and 'checkpointed_jobs' in features:
            floor += (' Map both sides of each checkpoint. If stages move, reserve their transfer windows separately. Always '
                      'check concurrent loads, release times and deadlines after reinsertion.')
        if family == 'scheduling' and 'charging_duties' in features:
            floor += (' Link trips using feasible deadheads. Replay energy chronologically and reserve '
                      'charger capacity across all duties before accepting a move.')
        if family == 'scheduling' and 'batch_processing' in features:
            floor += (' Track each batch membership, resource occupation and capacity. For repeated visits '
                      'preserve the visit order and check eligibility anew on every pass.')
    dispatch = next((feature for feature, guide in DISPATCH_GUIDANCE.items()
                     if not uncertain and family == guide[0] and feature in features), None)
    if dispatch:
        _, method, floor, model = DISPATCH_GUIDANCE[dispatch]
    if not uncertain and family == 'knapsack' and not features.intersection(
            ('quadratic', 'fractional_selection', 'nonlinear', 'stochastic', 'robust', 'submodular_selection')):
        floor += (' For plain 0-1 knapsack with nonnegative integer weights and integer capacity, '
                  'use exact descending-capacity dynamic programming with witness recovery when '
                  'items times (capacity + 1) is at most 500,000 and the floor deadline allows it.')
    if (not uncertain and 'graph_coloring' in features and 'colouring_variant' not in features
            and profile.get('objective') != 'maximize'
            and ('clique' not in features or profile.get('objective') == 'minimize')):
        floor += (' For pure graph colouring, use DSATUR: repeatedly colour the uncoloured vertex with the most '
                  'distinct neighbour colours, ties by degree, with the smallest colour no neighbour uses. '
                  'Update neighbour colour sets incrementally. On very large graphs or short limits, '
                  'colour greedily in descending degree order instead.')
    python = dict(id='construct-and-improve', backend='python', method=method,
                  reason='A standalone construction can yield a complete witness before spending time on improvement.')
    optional = {}
    missing_pins = {}
    risks = ['Confirm the full decision and objective contract against the independent checker.']
    contradictions = [
        list(pair) for pair in (*ROUTING_CONTRADICTIONS, ('separate_pickup_delivery', 'paired_pickup_delivery'))
        if family == 'routing' and features.issuperset(pair)
    ]
    if uncertain:
        risks.append('The task family is uncertain. Review the formulation before selecting a specialized backend.')
    signals = {row['signal'] for row in profile.get('evidence', ()) if row['family'] == 'knapsack'}
    if not uncertain and family == 'knapsack' and signals and signals <= KNAPSACK_VOCABULARY:
        risks.append('The label knapsack rests only on words such as weight, value, capacity and item, which many other '
                     'tasks use. If the statement describes another problem, for example a schedule or a flow, ignore '
                     'the label, the floor advice and the strategies.')
    elif not uncertain and profile.get('confidence') == 'medium':
        risks.append(f'The family {family} is only a likely match. If the statement describes another problem, ignore '
                     'the floor advice and the strategies for this family.')
    if contradictions:
        risks.append('Resolve conflicting fleet, depot, service or travel-cost evidence against the checker.')
    audit = []
    for option in CAPABILITIES:
        match = assess(option, family, features, profile.get('objective'), declared, uncertain, contradictions)
        audit.append(match)
        if match['status'] != 'compatible':
            if match['blockers'] == ['pin_mismatch'] and option.backend not in optional:
                versions = ', '.join(f'{option.backend}=={pin}' for pin in match['accepted_pins'])
                requirement = f'one of {versions}' if len(match['accepted_pins']) > 1 else versions
                missing_pins.setdefault(option.backend,
                                        f'The {option.method.lower()} adapter requires {requirement}.')
            continue
        if option.backend in optional:
            match['status'] = 'superseded'
            match['selected_instead'] = optional[option.backend]['id']
            continue
        guidance = translation(family) + mapping_guidance(match.get('constraint_mappings', {}).values())
        if option.id in DISPATCH_CP_SAT:
            guidance.extend([
                model,
                'Import ortools.sat.python.cp_model lazily inside improve and keep the Python fallback if '
                'the import fails. Use one search worker, bound each call by remaining_time() and reserve time '
                'for decoding and original-contract validation. Read values only from a feasible or optimal result.',
                *dispatch_translation(dispatch, declared),
            ])
        optional[option.backend] = dict(id=option.id, backend=option.backend, method=option.method,
                                        reason=option.reason, translation=guidance)
    python['translation'] = translation('unknown' if uncertain else family)
    if dispatch:
        python['translation'].extend([floor, *dispatch_translation(dispatch, declared)])

    # The paired point-routing comparison only covers time windows. Change
    # the relative order of these two compatible guides in that class.
    if ('time_windows' in features and 'pyvrp' in optional
            and optional.get('vrp-craft', {}).get('id') == 'rich-routing'):
        preferred = optional.pop('pyvrp')
        ordered = {}
        for backend, strategy in optional.items():
            if backend == 'vrp-craft':
                ordered['pyvrp'] = preferred
            ordered[backend] = strategy
        optional = ordered

    risks.extend(message for backend, message in missing_pins.items() if backend not in optional)
    if optional:
        risks.append('Verify the declared build and account for imports, model construction and conversion in the budget.')
    if features.intersection(('pickup_delivery', 'required_edges', 'robust', 'stochastic', 'divisible')):
        risks.append('Recompute service or scenario constraints for every proposed move and complete witness.')
    if short:
        risks.append('Publish the floor first. Keep neighborhoods small and launch optional search only with time to return.')
    budget = ('Use the supplied monotonic search deadline with its finish allowance already deducted. '
              'Recompute remaining_time() for each bounded step and reuse unused time for productive search. '
              'Publish feasible improvements as they are found and retain the checked floor on failure.')
    # At short limits and medium confidence, prioritize the construction. With
    # time and strong evidence, try the most specific compatible search first.
    leading = [option for option in optional.values() if option['id'] != 'tour-oracle']
    trailing = [option for option in optional.values() if option['id'] == 'tour-oracle']
    ranked = ([*leading, python, *trailing] if not short and profile.get('confidence') == 'high'
              else [python, *optional.values()])
    fallback_reason = (
        'The classifier could not establish one model family.' if uncertain else
        'Resolve contradictory model requirements before specializing.' if contradictions else
        'No standalone optional optimizer matched all detected constraints and declarations.' if not leading else
        'Publish a checked construction before optional search within this deadline.' if short else
        'Publish a checked construction while confirming the inferred formulation.' if profile.get('confidence') != 'high' else
        'Retain a checked construction if translation, optimization or validation fails.'
    )
    for match in audit:
        if match['status'] == 'compatible':
            match['status'] = 'primary' if ranked[0]['id'] == match['id'] else 'alternative'
        elif match['status'] == 'blocked':
            match['fallback_reason'] = fallback_reason
    return dict(primary=ranked[0], alternatives=ranked[1:], floor=floor, risks=risks,
                budget=budget, packages=declared, fallback_reason=fallback_reason,
                match_audit=audit, guide_policy_version=guide_policy.CURRENT)
