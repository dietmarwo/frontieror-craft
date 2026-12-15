"""Rank offline strategy recommendations for an explicitly declared target."""
from dataclasses import dataclass
import math
import re


PACKAGES = ('highspy', 'lp-ip-craft', 'numpy', 'ortools', 'scheduling-craft', 'scipy', 'vrp-craft')
SHORT_LIMIT = 10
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
        if name not in PACKAGES or (separator and not VERSION.fullmatch(version)):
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
    'network_flow': ('Sparse augmenting paths and residual optimization',
                     'Route supply along admissible paths while enforcing conservation and capacities. For coupled '
                     'or unsplittable demands, construct and repair full commodity allocations.'),
    'facility_location': ('Feasible opening and reassignment search',
                          'Open facilities and assign customers with capacity and eligibility checks. Repair '
                          'unassigned customers before attempting closing or exchange moves.'),
    'exact_cover': ('Most-constrained-first covering search',
                    'Branch on an uncovered item with few compatible sets. Keep sets disjoint and return a '
                    'complete cover, using limited backtracking to repair dead ends.'),
    'assignment': ('Augmenting paths and feasible exchanges',
                   'Construct a full matching with augmenting paths on admissible pairs. For side constraints '
                   'check the entire assignment and repair conflicts before publication.'),
    'packing': ('Best-fit placement and bounded repacking',
                'Place the hardest items first using actual residual capacities or geometry. Repack a small group '
                'when a required item cannot be placed.'),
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


CVRP = ('capacitated_vehicle_routing', 'fixed_fleet', 'homogeneous_fleet', 'single_depot', 'symmetric_costs')
JOB_SHOP = ('job_shop', 'weighted_tardiness', 'integer', 'precedence', 'release_dates')
POINT_ROUTING = CVRP + ('integer', 'time_windows', 'heterogeneous_fleet', 'pickup_delivery', 'ride_time', 'precedence',
                       'service_times', 'route_duration', 'multiple_depots', 'open_routes', 'prizes',
                       'asymmetric_costs')
SCHEDULE = JOB_SHOP + ('time_windows', 'setup_times', 'machine_eligibility', 'nonidentical_machines',
                       'optional_jobs', 'makespan', 'load_balance')
MIP_FAMILIES = ('assignment', 'exact_cover', 'facility_location', 'integer', 'inventory', 'knapsack', 'linear',
                'network_flow', 'packing')

# Order is a preference for compatible backends, not an empirical performance ranking.
# Limited native adapters list the exact development versions documented locally.
CAPABILITIES = (
    Capability('divisible-delivery-pickup', 'vrp-craft', ('routing',),
               'Use vrp_craft.vrpddp with a separate feasible route constructor',
               'For an unlimited fleet and one depot, verify that each delivery and pickup is atomic, '
               'can travel separately and uses the required distance rounding. Translate expanded IDs '
               'and recompute the load after every operation.',
               requires=('separate_pickup_delivery', 'unlimited_fleet'),
               supports=('pickup_delivery', 'separate_pickup_delivery', 'unlimited_fleet', 'divisible',
                         'symmetric_costs', 'integer', 'single_depot', 'homogeneous_fleet'),
               pins=('0.3.0', '0.4.0a1', '0.4.0-alpha.1')),
    Capability('fixed-fleet-cvrp', 'vrp-craft', ('routing',), 'Fixed-fleet capacitated route search',
               'The dispatch solver fits a single depot, symmetric costs, a uniform fixed fleet and mandatory '
               'single-visit customers. Check that the instance satisfies all four requirements.',
               requires=CVRP, supports=CVRP + ('integer',)),
    Capability('rich-routing', 'vrp-craft', ('routing',), 'Rich routing with mode-aware insertion and exchange',
               'The declared development build can combine hard service-start windows, per-vehicle capacities '
               'and mandatory road services. Use it only for closed, single-trip routes with the same cost model.',
               requires=('time_windows',),
               supports=CVRP + ('integer', 'time_windows', 'heterogeneous_fleet', 'required_edges', 'service_times',
                                'route_duration', 'multiple_depots', 'asymmetric_costs'),
               pins=('0.4.0a1', '0.4.0-alpha.1')),
    Capability('fixed-job-shop', 'scheduling-craft', ('scheduling',), 'Fixed-machine weighted-tardiness job shop',
               'The declared development build supports ordered operations on fixed resources with release '
               'dates and weighted tardiness. Match the objective and integer time representation.',
               requires=('job_shop', 'weighted_tardiness'), supports=JOB_SHOP,
               pins=('0.1.0a4', '0.1.0-alpha.4')),
    Capability('duty-partition', 'scheduling-craft', ('exact_cover',), 'Search and repair over an enumerated duty pool',
               'The declared development build can choose minimum-cost duties from a supplied pool. Each trip '
               'must be covered exactly once and duty costs must be finite and nonnegative.',
               requires=('duty_partition',), supports=('duty_partition', 'integer'),
               pins=('0.1.0a4', '0.1.0-alpha.4')),
    Capability('routing-dimensions', 'ortools', ('routing',), 'Routing search with explicit resource dimensions',
               'Model point visits with dimensions for time and capacity. Represent pairing, eligibility, '
               'route endpoints and optional visits explicitly wherever the checker requires them. Use exact '
               'integer units for the modeled costs and resources.',
               supports=POINT_ROUTING),
    Capability('scheduling-cp-sat', 'ortools', ('scheduling',), 'Finite-domain CP-SAT scheduling',
               'Model integer starts and assignments with explicit precedence, resource and setup constraints. '
               'Check the horizon and coefficient ranges before building the model.',
               requires=('integer',), supports=SCHEDULE),
    Capability('sparse-set-partitioning', 'lp-ip-craft', ('exact_cover',), 'Sparse binary set-partitioning model',
               'Use one binary variable per supplied set and one exact coverage row per item. The repository '
               'comparison exercises this formulation with the native backend.',
               supports=('integer', 'duty_partition')),
    Capability('highs-linear-model', 'highspy', MIP_FAMILIES, 'Bounded sparse linear or mixed-integer optimization',
               'Use HiGHS when all objective terms and feasibility constraints have a sparse linear formulation. '
               'Retrieve an available incumbent and verify its original decision values and units.'),
    Capability('lp-ip-linear-model', 'lp-ip-craft', MIP_FAMILIES, 'Bounded native sparse LP or mixed-integer optimization',
               'Use the native LP-IP-craft backend for sparse linear rows and bounded variables if the declared '
               'build supports the model. Check residuals and integrality after translating the incumbent.'),
    Capability('scipy-linear-model', 'scipy', MIP_FAMILIES, 'Bounded sparse linear or mixed-integer optimization',
               'Use the declared SciPy release for a verified linear formulation, retaining integrality where '
               'required. Account for sparse model construction in the time budget.'),
)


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
    python = dict(id='construct-and-improve', backend='python', method=method,
                  reason='A standalone construction can yield a complete witness before spending time on improvement.')
    optional = {}
    risks = ['Confirm the full decision and objective contract against the independent checker.']
    if uncertain:
        risks.append('The task family is uncertain. Review the formulation before selecting a specialized backend.')
    else:
        for option in CAPABILITIES:
            if (option.backend not in declared or family not in option.families
                    or not features.issuperset(option.requires)
                    or (option.supports is not None and not features.issubset(option.supports))):
                continue
            if option.supports is None and features.intersection(('robust', 'stochastic')):
                # A generic LP/MIP adapter needs an explicit deterministic equivalent.
                continue
            pin = declared[option.backend]
            if option.pins and (pin is None or pin.lower().removeprefix('v') not in option.pins):
                risks.append(f'The {option.method.lower()} adapter requires {option.backend}=={option.pins[0]}.')
                continue
            optional.setdefault(option.backend, dict(id=option.id, backend=option.backend, method=option.method,
                                                     reason=option.reason))

    if optional:
        risks.append('Verify the declared build and account for imports, model construction and conversion in the budget.')
    if features.intersection(('pickup_delivery', 'required_edges', 'robust', 'stochastic', 'divisible')):
        risks.append('Recompute service or scenario constraints for every proposed move and complete witness.')
    if short:
        risks.append('Publish the floor first. Keep neighborhoods small and launch optional search only with time to return.')
    budget = ('Use the supplied monotonic deadline. Bound setup, search and decoding within the remaining time. '
              'Publish feasible improvements as they are found and retain the checked floor on failure.')
    # At short limits and medium confidence, prioritize the construction. With
    # time and strong evidence, try the most specific compatible search first.
    ranked = [*optional.values(), python] if not short and profile.get('confidence') == 'high' else [python, *optional.values()]
    return dict(primary=ranked[0], alternatives=ranked[1:], floor=floor, risks=risks,
                budget=budget, packages=declared)
