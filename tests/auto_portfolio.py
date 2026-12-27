"""Exercise offline strategy eligibility and ranking on synthetic profiles."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'framework'))
from classify import classify
from craft_guides import candidate_guides
import portfolio
from portfolio import PACKAGES, select
from requests_auto import build
from unittest import mock


def profile(family, *features, confidence='high'):
    return dict(family=family, features=list(features), confidence=confidence)


def ranked(plan):
    return [plan['primary'], *plan['alternatives']]


def backends(plan):
    return [strategy['backend'] for strategy in ranked(plan)]


class PortfolioTests(unittest.TestCase):
    def test_reviewed_numba_extras(self):
        pins = ['numba==0.68.1', 'llvmlite==0.50.0']
        self.assertEqual(portfolio.package_declarations(pins), {'llvmlite': '0.50.0', 'numba': '0.68.1'})
        self.assertEqual(portfolio.package_declarations(['Numba==0.68.1', 'LLVMLITE==0.50.0']),
                         portfolio.package_declarations(pins))
        for bad in (['numba'], ['llvmlite'], ['numba==0.68.0'], ['llvmlite==0.50.1'], ['numba==0.50.0'],
                    ['numba0.68.1'], ['numba==0.68.10'], ['numba-scipy==0.68.1'], ['numba== 0.68.1'],
                    ['numba==v0.68.1'], ['numba==0.68.1+local'], pins + ['Numba==0.68.1']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                portfolio.package_declarations(bad)
        base = ['lp-ip-craft==0.44.0', 'vrp-craft==0.7.0', 'scheduling-craft==0.5.0', 'pyvrp==0.14.1',
                'pyjobshop==0.0.9', 'ortools==9.15.6755', 'highspy==1.15.1']
        for family, feature in (('scheduling', 'job_shop'), ('routing', 'capacitated_vehicle_routing')):
            task = profile(family, feature)
            for limit in (10, 60, 300):
                with self.subTest(family=family, limit=limit):
                    plain, extended = select(task, base, limit), select(task, base + pins, limit)
                    self.assertEqual(extended.pop('packages'),
                                     plain.pop('packages') | {'numba': '0.68.1', 'llvmlite': '0.50.0'})
                    self.assertEqual(extended, plain)

    def test_reviewed_environment_extra(self):
        pin = 'PyJobShop==0.0.9'
        self.assertEqual(portfolio.package_declarations([pin]), {'pyjobshop': '0.0.9'})
        for bad in (['pyjobshop'], ['pyjobshop==0.0.10'], [pin, pin.lower()], ['unlisted==0.0.9']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                portfolio.package_declarations(bad)
        for packages in (
            ['lp-ip-craft==0.44.0', 'vrp-craft==0.7.0', 'scheduling-craft==0.5.0'],
            ['lp-ip-craft==0.42.0', 'vrp-craft==0.7.0', 'scheduling-craft==0.5.0'],
            ['lp-ip-craft==0.41.0', 'vrp-craft==0.7.0', 'scheduling-craft==0.4.0'],
            ['lp-ip-craft==0.39.0', 'vrp-craft==0.6.2', 'scheduling-craft==0.2.0'],
        ):
            packages += ['pyvrp==0.14.1', 'ortools==9.15.6755', 'highspy==1.15.1']
            task = profile('scheduling', 'job_shop')
            self.assertEqual(backends(select(task, packages, 60)),
                             backends(select(task, packages + [pin], 60)))


    def test_perishable_dispatch_contract(self):
        statement = (
            'Plan procurement for bakery stock on a scenario tree. Use FEFO against sampled demand. '
            'Shelf life is measured in days. Supplier activation and optional regular deliveries are '
            'charged at each information node.'
        )
        input_schema = {
            'days': 'integer', 'demand': 'integer matrix', 'items': [{'initial': [], 'lead': 1}],
            'suppliers': [{'fee': 4, 'threshold': 10, 'rebate': 1}], 'cold_capacity': 'integer',
            'regular_capacity': [], 'express_capacity': [], 'express_days': 'integer',
        }
        output_schema = {'regular': 'integer matrix', 'express': 'integer matrix'}
        for task, instances in (
            ({'statement': statement}, []),
            ({'input_schema': input_schema, 'output_schema': output_schema}, []),
            ({'output_schema': output_schema}, [input_schema]),
        ):
            for checker in ('', "def checker(instance):\n    return instance['demand']"):
                with self.subTest(task=task, case_count=len(instances), checker=bool(checker)):
                    problem = classify(task, instances, checker)
                    self.assertEqual(problem['family'], 'inventory')
                    self.assertIn('perishable_scenario_tree', problem['features'])
                    plan = select(problem, ['ortools', 'lp-ip-craft==0.1.0'], 60)
                    # CP-SAT leads only with high confidence; otherwise the construction comes first.
                    ranked = [plan['primary'], *plan['alternatives']]
                    self.assertEqual([s['id'] for s in ranked].index('perishable-scenario-tree-cp-sat'),
                                     0 if problem['confidence'] == 'high' else 1)
                    model = next(s for s in ranked if s['id'] == 'perishable-scenario-tree-cp-sat')
                    self.assertIn('successive min', ' '.join(model['translation']))
                    self.assertIn('branch-state simulation', plan['floor'])
                    for pin in ('0.1.0', '0.39.0', '0.40.0', '0.41.1', '0.42.1', '0.43.0', '0.44.1'):
                        unreleased = select(problem, ['ortools', 'lp-ip-craft==' + pin], 60)
                        self.assertNotIn('lp_ip_craft.perishable', str(unreleased))
                    # lp-ip-craft 0.41.0, 0.42.0 and 0.44.0 are the releases that ship lp_ip_craft.perishable.
                    for pin in ('0.41.0', 'v0.41.0', '0.42.0', 'v0.42.0', '0.44.0', 'v0.44.0'):
                        shipped = select(problem, ['ortools', 'lp-ip-craft==' + pin], 60)
                        shipped_model = next(s for s in [shipped['primary'], *shipped['alternatives']]
                                             if s['id'] == model['id'])
                        self.assertIn('lp_ip_craft.perishable.solve', ' '.join(shipped_model['translation']))
                    with mock.patch.dict(portfolio.STRUCTURED_HELPER_PINS, {'lp-ip-craft': ('0.1.0',)}):
                        released = select(problem, ['ortools', 'lp-ip-craft==0.1.0'], 60)
                        released_model = next(s for s in [released['primary'], *released['alternatives']]
                                              if s['id'] == model['id'])
                        self.assertIn('lp_ip_craft.perishable.solve', ' '.join(released_model['translation']))
                        self.assertNotIn('lp_ip_craft.perishable', str(select(problem, ['ortools', 'lp-ip-craft'], 60)))
                    without_cp = select(problem, ['lp-ip-craft==0.1.0'], 60)
                    self.assertEqual(backends(without_cp), ['python'])
                    audit = next(row for row in without_cp['match_audit'] if row['id'] == model['id'])
                    self.assertEqual(audit['missing_dependencies'], ['ortools'])

    def test_shuttle_dispatch_request(self):
        statement = (
            'Passengers arrive in batches and board shuttles at the station. Dispatch trips from a catalogue '
            'of routes, each with a fixed duration. Minimize waiting time and time spent riding.'
        )
        task = dict(statement=statement, objective='minimize', instances=[], seconds=60,
                    checker_mode='local-independent')
        problem = classify(task, [], '')
        self.assertEqual(problem['family'], 'scheduling')
        self.assertIn('fixed_route_shuttle', problem['features'])
        self.assertEqual(problem['confidence'], 'medium')
        packages = ['ortools==9.15.6755', 'scheduling-craft==0.2.0', 'vrp-craft==0.6.2']
        published = select(problem, packages, 60)
        # Medium confidence keeps the construction first, as for every other external model.
        self.assertEqual([s['id'] for s in [published['primary'], *published['alternatives']]],
                         ['construct-and-improve', 'fixed-route-shuttle-cp-sat'])
        self.assertEqual(select(dict(problem, confidence='high'), packages, 60)['primary']['id'],
                         'fixed-route-shuttle-cp-sat')
        for pins in (packages, ['ortools', 'scheduling-craft==0.3.0', 'vrp-craft==0.6.2'],
                     ['ortools', 'scheduling-craft', 'vrp-craft'],
                     ['ortools', 'scheduling-craft==0.4.1', 'vrp-craft==0.7.1'],
                     ['ortools', 'scheduling-craft==0.5.1', 'vrp-craft==0.6.2']):
            request = build(task, '', [], problem, select(problem, pins, 60), pins, {}, {}, 'candidate', 1,
                            floor='def floor(instance):\n    return dict(trips=[])\n')
            self.assertNotRegex(request['messages'][1]['content'], 'scheduling_craft[.]shuttle|vrp_craft[.]fixed_route')
        with mock.patch.dict(portfolio.STRUCTURED_HELPER_PINS,
                             {'scheduling-craft': ('0.2.0',), 'vrp-craft': ('0.6.2',)}):
            selected = select(problem, packages, 60)
            self.assertEqual(backends(selected), ['python', 'ortools'])
            request = build(task, '', [], problem, selected, packages, {}, {}, 'candidate', 1,
                            floor='def floor(instance):\n    return dict(trips=[])\n')
            context = json.loads(request['messages'][1]['content'])['portfolio']
            guidance = ' '.join(context['alternatives'][0]['translation'])
            for text in ('half-open trip intervals', 'cumulative boardings', 'scheduling_craft.shuttle.solve',
                         'vrp_craft.fixed_route.assign', 'entry point is callable'):
                self.assertIn(text, guidance)
            without_helpers = select(problem, ['ortools'], 60)
            self.assertNotIn('scheduling_craft.shuttle', str(without_helpers))
            without_cp = select(problem, ['scheduling-craft==0.2.0', 'vrp-craft==0.6.2'], 60)
            self.assertNotIn('scheduling_craft.shuttle', str(without_cp))
            self.assertIn('vrp_craft.fixed_route.assign', ' '.join(without_cp['primary']['translation']))
        # The published releases that ship the helpers advertise them without a patch.
        for shuttle_pin in ('scheduling-craft==0.4.0', 'scheduling-craft==0.5.0'):
            released = ['ortools==9.15.6755', shuttle_pin, 'vrp-craft==0.7.0']
            guidance = ' '.join(select(problem, released, 60)['alternatives'][0]['translation'])
            for text in ('scheduling_craft.shuttle.solve', 'vrp_craft.fixed_route.assign'):
                self.assertIn(text, guidance)
            # Without OR-Tools the shuttle solver is not advertised; the boarding post-pass still is.
            boarding = select(problem, released[1:], 60)
            self.assertNotIn('scheduling_craft.shuttle', str(boarding))
            self.assertIn('vrp_craft.fixed_route.assign', ' '.join(boarding['primary']['translation']))
        for mixed in (['ortools', 'scheduling-craft==0.4.0', 'vrp-craft==0.6.2'],
                      ['ortools', 'scheduling-craft==0.5.0', 'vrp-craft==0.6.2'],
                      ['ortools', 'scheduling-craft==0.2.0', 'vrp-craft==0.7.0']):
            text = str(select(problem, mixed, 60))
            self.assertEqual('scheduling_craft.shuttle' in text, 'scheduling-craft==0.2.0' not in mixed)
            self.assertEqual('vrp_craft.fixed_route' in text, 'vrp-craft==0.7.0' in mixed)
        self.assertEqual(select(problem, [], 60)['primary']['backend'], 'python')
        self.assertEqual(select(problem, packages, 10)['primary']['backend'], 'python')

    def test_shuttle_dispatch_schema_paths(self):
        def typed(example):
            if isinstance(example, dict):
                return {'type': 'object',
                        'properties': {key: typed(value) for key, value in example.items()}}
            if isinstance(example, list):
                return {'type': 'array', 'items': typed(example[0])}
            return {'type': 'integer'}

        data = {'fleet_size': 3, 'capacity': 8, 'last_departure': 42, 'wait_weight': 5, 'ride_weight': 2,
                'arrivals': [{'time': 9, 'counts': [6]}],
                'routes': [{'stops': [0], 'ride_times': [3], 'duration': 7}]}
        result = {'trips': [{'vehicle': 0, 'departure': 9, 'route': 0, 'board': [6]}]}
        problem = classify({'input_schema': typed(data), 'output_schema': typed(result)}, [], '')
        self.assertEqual((problem['family'], problem['confidence']), ('scheduling', 'high'))
        self.assertIn('fixed_route_shuttle', problem['features'])
        data['duration'] = data['routes'][0].pop('duration')
        malformed = classify({'input_schema': typed(data), 'output_schema': typed(result)}, [], '')
        self.assertNotIn('fixed_route_shuttle', malformed['features'])

    def test_a_knapsack_label_by_vocabulary_is_marked(self):
        data = [{'weights': [3, 2], 'values': [5, 8], 'capacity': 4}]
        packages = ['numpy', 'highspy==1.15.1', 'lp-ip-craft==0.44.0']
        for statement, marked in (
                ('Schedule wafer lots with weights in furnaces of limited capacity and minimize the value lost.', False),
                ('Select items with weights and values within the capacity.', True),
                ('0-1 knapsack with weights, values and a capacity.', False),
                ('Fit all pieces into the fewest bins of equal capacity.', False)):
            profile = classify({'statement': statement}, data, '')
            plan = select(profile, packages, 60)
            notes = [risk for risk in plan['risks'] if 'label knapsack rests only on words' in risk]
            self.assertEqual(len(notes), int(marked), statement)
            # Only a risk is added. Family, strategies and floor advice of a genuine knapsack stay.
            bare = select({key: value for key, value in profile.items() if key != 'evidence'}, packages, 60)
            self.assertEqual({**plan, 'risks': [risk for risk in plan['risks'] if risk not in notes]}, bare)

        for statement, family, confidence, marked in (
                ('Select items with weights and values within the capacity. Customers have demand from a warehouse with '
                 'fixed costs.', 'knapsack', 'high', 1),
                ('Network design: decide which arcs to open and route commodity flows within arc capacity; weights and values.',
                 'network_design', 'medium', 0)):
            profile = classify({'statement': statement}, data, '')
            self.assertEqual((profile['family'], profile['confidence']), (family, confidence))
            self.assertGreater(len(profile['scores']), 1)
            self.assertEqual('knapsack' in profile['scores'], family == 'knapsack')
            risks = select(profile, packages, 60)['risks']
            self.assertEqual(sum('label knapsack rests' in risk for risk in risks), marked)

        # A cached classification can still contain the original vocabulary-only evidence.
        legacy = {'family': 'knapsack', 'confidence': 'medium',
                  'evidence': [{'family': 'knapsack', 'signal': 'value under weight limit'}]}
        risks = select(legacy, packages, 60)['risks']
        self.assertEqual(sum('label knapsack rests' in risk for risk in risks), 1)
        risks = select(dict(legacy, confidence='low'), packages, 60)['risks']
        self.assertEqual(sum('label knapsack rests' in risk for risk in risks), 0)

    def test_constrained_constructive_guidance(self):
        for text, family, advice in (
                ('Plan trips for electric vehicles with departure times, charging and deadheads.',
                 'scheduling', 'charger capacity'),
                ('Jobs have stages with checkpoints, start slots, release dates and shared capacity.',
                 'scheduling', 'transfer windows'),
                ('Pick vertex-disjoint cycles and chains from directed arcs.', 'graph', 'disjointness'),
                ('Build a policy for scenarios. Given the same observed history of tests, '
                 'require the same next action.', 'adaptive_policy', 'observed history')):
            with self.subTest(text=text):
                profile = classify({'statement': text}, [], '')
                self.assertEqual(profile['family'], family)
                plan = select(profile, ['highspy==1.16.1', 'ortools'], 60)
                self.assertEqual(plan['primary']['id'], 'construct-and-improve')
                self.assertIn(advice, plan['floor'])
        profile = classify({'statement': 'Score a policy across scenarios using observed data.'}, [], '')
        self.assertNotEqual(profile['family'], 'adaptive_policy')

    def test_reentrant_jobs_keep_their_specialists(self):
        packages = ['ortools==9.15.6755', 'scheduling-craft==0.5.0']
        for text, specialist in (
                ('Flexible job shop{}. Each operation may run on any of its eligible machines. Processing times are '
                 'integers. Minimize the makespan.', 'flexible-job-shop'),
                ('Job shop scheduling{} with integer processing times in a fixed order. Minimize total weighted '
                 'tardiness.', 'fixed-job-shop')):
            plans = []
            for words in ('', ' with re-entrant routes'):
                profile = classify({'statement': text.format(words)}, [], '')
                self.assertEqual('reentrant_processing' in profile['features'], bool(words))
                plans.append([strategy['id'] for strategy in ranked(select(profile, packages, 60))])
            self.assertIn(specialist, plans[0])
            self.assertEqual(plans[0], plans[1])

    def test_batches_on_machines_block_job_shop_models(self):
        profile = classify({'statement': 'Job shop scheduling with integer processing times. Machines process jobs in '
                                         'batches up to their batch capacity. Minimize total weighted tardiness.'}, [], '')
        self.assertIn('batch_processing', profile['features'])
        self.assertNotIn('timed batch processing', {row['signal'] for row in profile['evidence']})
        plan = select(profile, ['ortools==9.15.6755', 'scheduling-craft==0.5.0'], 60)
        self.assertNotIn('fixed-job-shop', [strategy['id'] for strategy in ranked(plan)])

    def test_policy_with_tests_chosen_by_results(self):
        profile = classify({'statement': 'A policy chooses which test to perform next, depending on the results seen '
                                         'so far. Each scenario is a possible fault.'}, [], '')
        self.assertEqual(profile['family'], 'adaptive_policy')

    def test_batch_and_reentrant_scheduling_stays_on_generic_construction(self):
        task = {'statement': 'Reentrant job-shop scheduling with integer variables. Schedule batches in '
                             'furnaces with start times. Minimize weighted tardiness.'}
        profile = classify(task, [{'batches': [{'start': 0, 'furnace': 1}]}], '')
        self.assertEqual(profile['family'], 'scheduling')
        self.assertTrue({'batch_processing', 'reentrant_processing'}.issubset(profile['features']))
        plan = select(profile, ['ortools', 'scheduling-craft==0.5.0', 'highspy==1.16.1'], 60)
        self.assertEqual(plan['primary']['id'], 'construct-and-improve')

    def test_dispatch_near_misses(self):
        statements = (
            'Deterministic inventory planning for perishable stock. Receive regular deliveries, '
            'sell by FEFO and pay supplier activation fees.',
            'Procurement on a scenario tree with supplier activation fees and regular deliveries. '
            'Use a balance for durable inventory.',
            'Inventory replenishment on a scenario tree for baked goods with a short shelf life. '
            'Sell earliest expiry first and pay a fee once per express day.',
            'Passengers released at each stop board vehicles for individual deliveries. Choose visit order '
            'to minimize waiting time and ride time. Each vehicle returns to its depot.',
            'Passengers arrive at the station before departures. Begin from a catalogue of routes '
            'but choose the stop sequence to reduce waiting time and fixed duration.',
            'Schedule fixed routes for inspection crews. Each job has a fixed duration and release time.',
        )
        for statement in statements:
            with self.subTest(statement=statement):
                problem = classify({'statement': statement}, [], '')
                self.assertTrue({'perishable_scenario_tree', 'fixed_route_shuttle'}.isdisjoint(problem['features']))
                selected = select(problem, ['ortools'], 60)
                self.assertNotIn(selected['primary']['id'],
                                 ('perishable-scenario-tree-cp-sat', 'fixed-route-shuttle-cp-sat'))

    def test_match_audit_separates_model_mismatch_and_uncertainty(self):
        problem = profile('scheduling', 'job_shop', 'weighted_tardiness', 'machine_eligibility')
        problem['objective'] = 'maximize'
        plan = select(problem, [], 60)
        checked = next(row for row in plan['match_audit'] if row['id'] == 'fixed-job-shop')
        self.assertEqual(checked['unsupported_constraints'], ['machine_eligibility'])
        self.assertEqual(checked['missing_dependencies'], ['scheduling-craft'])
        self.assertEqual(checked['required_objective'], 'minimize')
        self.assertIn('objective_mismatch', checked['blockers'])
        self.assertNotIn('classifier_uncertain', checked['blockers'])
        uncertain = select({**problem, 'confidence': 'low'}, [], 60)
        self.assertIn('classifier_uncertain', uncertain['match_audit'][0]['blockers'])
        self.assertEqual(uncertain['primary']['backend'], 'python')

    def test_narrow_routing_requires_pin_and_resolved_service_contract(self):
        fixed = profile('routing', 'capacitated_vehicle_routing', 'fixed_fleet',
                        'homogeneous_fleet', 'single_depot', 'symmetric_costs')
        for package in ('vrp-craft', 'vrp-craft==99.0'):
            plan = select(fixed, [package], 60)
            self.assertEqual(plan['primary']['backend'], 'python')
            checked = next(row for row in plan['match_audit'] if row['id'] == 'fixed-fleet-cvrp')
            self.assertEqual(checked['blockers'], ['pin_mismatch'])
        mixed = classify({
            'statement': 'Vehicle routing with an unlimited fleet and separate pickup and delivery. '
                         'Paired pickup and delivery must use the same vehicle.',
            'objective': 'minimize',
        }, [], '')
        plan = select(mixed, ['vrp-craft==0.6.2', 'ortools==9.15.6755'], 60)
        self.assertEqual(plan['primary']['backend'], 'python')
        self.assertIn(['separate_pickup_delivery', 'paired_pickup_delivery'],
                      plan['match_audit'][0]['contradictions'])

    def test_retained_scheduling_terms_keep_compatible_models(self):
        # The classifier keeps scheduling evidence without a complete specialist
        # match. Descriptors these models already cover must not block them.
        pins = ['scheduling-craft==0.2.0', 'ortools==9.15.6755']
        cases = {
            'Job shop scheduling where jobs have due dates; minimize total weighted tardiness.': 'fixed-job-shop',
            'Job shop scheduling where each operation must be processed on one machine; '
            'minimize total weighted tardiness with release dates.': 'fixed-job-shop',
            'Assign jobs to identical parallel machines to minimize weighted completion times.': 'parallel-completion',
            'Nurse rostering assigns nurses to shifts to meet minimum staffing levels.': 'nurse-roster',
            'Shift rostering: assign employees to shifts meeting minimum staffing levels each day.': 'shift-roster',
        }
        for statement, expected in cases.items():
            with self.subTest(statement=statement):
                problem = classify({'statement': statement, 'objective': 'minimize'}, [], '')
                self.assertIn(expected, [item['id'] for item in ranked(select(problem, pins, 60))])
        # Terms outside a model's contract still block it.
        personal = classify({'statement': 'Nurse rostering with personal work rules; coverage is delegated '
                                          'to an outside contractor.', 'objective': 'minimize'}, [], '')
        self.assertNotIn('nurse-roster', [item['id'] for item in ranked(select(personal, pins, 60))])

    def test_classified_variants_and_network_design_floor(self):
        flexible = classify({
            'statement': 'Flexible job shop scheduling with weighted tardiness and machine downtime.',
            'input_schema': {'operations': 'durations and alternative machines per job'},
        }, [], '')
        self.assertIn('machine_eligibility', flexible['features'])
        self.assertIn('machine_downtime', flexible['features'])
        plan = select(flexible, ['scheduling-craft==0.2.0'], 60)
        self.assertEqual(plan['primary']['backend'], 'python')
        design = classify({
            'statement': 'Fixed-charge network design. Select links with installation costs and shared capacities.',
            'output_schema': {'selected_links': 'links to install'},
        }, [], '')
        self.assertEqual(design['family'], 'network_design')
        plan = select(design, [], 60)
        self.assertIn('shared capacities', plan['floor'])
        capacitated = classify({
            'statement': 'Capacitated network design: select arcs to open with fixed charges, '
                         'route multicommodity flow within shared capacities.',
        }, [], '')
        self.assertEqual((capacitated['family'], capacitated['confidence']), ('network_design', 'medium'))
        self.assertIn('highspy', backends(select(capacitated, ['highspy==1.16.1'], 60)))

    def test_pyvrp_exact_pin_guides_and_budget(self):
        packages = ['pyvrp==0.14.1', 'vrp-craft==0.6.0']
        problem = profile('routing', 'capacitated_vehicle_routing', 'time_windows', 'prizes')
        plan = select(problem, packages, 60)
        self.assertEqual(backends(plan), ['pyvrp', 'python'])
        [guide] = candidate_guides(plan, packages)
        self.assertEqual(guide['id'], 'pyvrp-routing')
        for phrase in ('MaxRuntime', 'result.is_feasible()', 'activity.idx', 'Retain the floor'):
            self.assertIn(phrase, guide['guidance'])
        for bad_pin in ('pyvrp', 'pyvrp==0.14.0', 'pyvrp==0.14.1.post1', 'pyvrp==0.14.1+test'):
            with self.subTest(pin=bad_pin):
                self.assertEqual(backends(select(problem, [bad_pin], 60)), ['python'])
                self.assertEqual(candidate_guides(plan, [bad_pin]), [])
        self.assertEqual(backends(select(problem, packages, 10)), ['python', 'pyvrp'])
        self.assertEqual(backends(select({**problem, 'objective': 'maximize'}, packages, 60)), ['python'])
        for pin in ('0.7.0', '0.6.2', '0.6.1', '0.6.0', '0.5.0', '0.4.0'):
            both = [f'vrp-craft=={pin}', 'pyvrp==0.14.1']
            common = profile('routing', 'time_windows', 'route_duration', 'service_times')
            self.assertEqual(backends(select(common, both, 60)), ['pyvrp', 'vrp-craft', 'python'])
            self.assertEqual(backends(select(common, both, 10)), ['python', 'pyvrp', 'vrp-craft'])
            plain = profile('routing', 'heterogeneous_fleet')
            self.assertEqual(backends(select(plain, both, 60)), ['vrp-craft', 'pyvrp', 'python'])
            for issue in [('required_edges',), ('robust_capacity', 'budgeted_uncertainty')]:
                blocked = profile('routing', 'time_windows', *issue)
                self.assertEqual(backends(select(blocked, both, 60)), ['vrp-craft', 'python'])

    def test_pyvrp_near_misses(self):
        for feature in ('pickup_delivery', 'paired_pickup_delivery', 'ride_time', 'split_demands',
                        'divisible', 'required_edges', 'robust_capacity', 'demand_scenarios',
                        'stochastic', 'travel_uncertainty', 'period_routing', 'visit_groups', 'open_routes'):
            with self.subTest(feature=feature):
                problem = profile('routing', 'time_windows', 'prizes', feature)
                self.assertEqual(backends(select(problem, ['pyvrp==0.14.1'], 60)), ['python'])

    def test_visit_group_language_blocks_pyvrp(self):
        problem = classify({
            'statement': ('Solve capacitated vehicle routing with time windows. '
                          'Visit exactly one of the candidate locations for each group.'),
            'output_schema': 'Vehicle routes listing the visited customers.',
        }, [], '')
        self.assertEqual(problem['family'], 'routing')
        self.assertIn('visit_groups', problem['features'])
        self.assertEqual(backends(select(problem, ['pyvrp==0.14.1'], 60)), ['python'])

    def test_period_routing_primary_with_tour_oracle_alternative(self):
        packages = ['vrp-craft==0.5.0', 'highspy==1.15.1', 'ortools==9.15.6755']
        problem = profile('routing', 'period_routing', 'fixed_fleet')
        self.assertEqual([row['id'] for row in ranked(select(problem, packages, 60))],
                         ['period-routing', 'construct-and-improve', 'tour-oracle'])
        self.assertEqual(select(problem, packages, 10)['primary']['backend'], 'python')
        for feature in ('stochastic', 'multi_plant', 'maritime_travel_times', 'required_edges', 'visit_groups'):
            mixed = profile('routing', *problem['features'], feature)
            self.assertNotIn('period-routing', [row['id'] for row in ranked(select(mixed, packages, 60))])
        upgraded = select(problem, ['highspy==1.16.1'], 60)
        self.assertEqual(upgraded['primary']['id'], 'period-routing')
        for declarations in ([], ['highspy'], ['highspy==0.0.1']):
            self.assertEqual(backends(select(problem, declarations, 60)), ['python'])

    def test_tour_oracle_is_only_an_alternative_for_supported_outer_decisions(self):
        for feature in ('visit_groups', 'period_routing'):
            for pin in ('0.5.0', '0.6.0', '0.6.1', '0.6.2', '0.7.0'):
                with self.subTest(feature=feature, pin=pin):
                    packages = [f'vrp-craft=={pin}']
                    problem = profile('routing', 'symmetric_costs', feature)
                    options = ranked(select(problem, packages, 60))
                    self.assertEqual([row['id'] for row in options], ['construct-and-improve', 'tour-oracle'])
                    for incompatible in ('required_edges', 'asymmetric_costs', 'time_windows', 'paired_pickup_delivery'):
                        mixed = profile('routing', *problem['features'], incompatible)
                        self.assertEqual(backends(select(mixed, packages, 60)), ['python'])
        for pins in (['vrp-craft'], ['vrp-craft==0.4.0']):
            self.assertEqual(backends(select(profile('routing', 'visit_groups'), pins, 60)), ['python'])
        self.assertEqual(backends(select(profile('routing'), ['vrp-craft==0.5.0'], 60)), ['python'])

    def test_backend_availability_is_explicit_and_ranking_is_stable(self):
        problem = profile('exact_cover', 'integer', 'duty_partition')
        self.assertEqual(backends(select(problem, [], 60)), ['python'])
        only_scipy = select(problem, ['scipy'], 60)
        self.assertEqual(backends(only_scipy), ['scipy', 'python'])
        packages = ['highspy==1.15.1', 'numpy', 'LP-IP-craft==0.35.0']
        plan = select(problem, packages, 60)
        self.assertEqual(backends(plan), ['lp-ip-craft', 'highspy', 'python'])
        self.assertEqual(plan['packages'], {'highspy': '1.15.1', 'numpy': None, 'lp-ip-craft': '0.35.0'})
        problem['features'].reverse()
        self.assertEqual(plan, select(problem, packages[::-1], 60))
        for strategy in ranked(plan):
            self.assertTrue(all(strategy[key] for key in ('id', 'backend', 'reason', 'method')))

    def test_short_limit_and_uncertain_family_use_dependency_free_floor(self):
        problem = profile('scheduling', 'integer', 'precedence', 'machine_eligibility')
        short = select(problem, ['ortools'], 10)
        self.assertEqual(backends(short), ['python', 'ortools'])
        self.assertIn('eligible resources', short['floor'])
        self.assertIn('deadline', short['budget'])
        self.assertTrue(any('floor first' in risk for risk in short['risks']))
        self.assertEqual(backends(select(problem, ['ortools'], 60)), ['ortools', 'python'])
        for problem in (profile('unknown'), profile('scheduling', 'integer', confidence='low')):
            plan = select(problem, list(PACKAGES), 60)
            self.assertEqual(backends(plan), ['python'])
            self.assertTrue(any('uncertain' in risk for risk in plan['risks']))

    def test_native_routing_adapters_require_supported_features_and_build(self):
        fixed_fleet = profile('routing', 'capacitated_vehicle_routing', 'fixed_fleet',
                              'homogeneous_fleet', 'single_depot', 'symmetric_costs')
        self.assertEqual(select(fixed_fleet, ['vrp-craft==0.3.0'], 60)['primary']['id'], 'fixed-fleet-cvrp')
        self.assertEqual(backends(select(profile('routing'), ['vrp-craft'], 60)), ['python'])

        rich = profile('routing', 'time_windows', 'heterogeneous_fleet', 'required_edges')
        for package in ('vrp-craft', 'vrp-craft==0.3.0'):
            self.assertEqual(backends(select(rich, [package, 'ortools'], 60)), ['python'])
        packages = ['vrp-craft==0.4.0a1', 'ortools']
        self.assertEqual(select(rich, packages, 60)['primary']['id'], 'rich-routing')
        for feature in ('divisible', 'open_routes', 'pickup_delivery', 'prizes', 'robust', 'stochastic'):
            with self.subTest(feature=feature):
                mixed = profile('routing', *rich['features'], feature)
                self.assertEqual(backends(select(mixed, packages, 60)), ['python'])

        point_visits = profile('routing', 'time_windows', 'heterogeneous_fleet', 'pickup_delivery', 'ride_time')
        self.assertEqual(backends(select(point_visits, packages, 60)), ['ortools', 'python'])

    def test_scheduling_craft_requires_documented_model_and_build(self):
        pin = 'scheduling-craft==0.1.0a4'
        fixed_routes = profile('scheduling', 'integer', 'job_shop', 'weighted_tardiness', 'release_dates')
        self.assertEqual(select(fixed_routes, [pin], 60)['primary']['id'], 'fixed-job-shop')
        self.assertEqual(backends(select(fixed_routes, ['scheduling-craft'], 60)), ['python'])
        makespan = profile('scheduling', 'integer', 'job_shop', 'makespan')
        self.assertEqual(backends(select(makespan, [pin, 'ortools'], 60)), ['ortools', 'python'])
        for feature in ('machine_eligibility', 'robust'):
            mixed = profile('scheduling', *fixed_routes['features'], feature)
            self.assertNotIn('scheduling-craft', backends(select(mixed, [pin, 'ortools'], 60)))

    def test_separate_delivery_and_pickup_needs_positive_evidence(self):
        required = ['pickup_delivery', 'separate_pickup_delivery', 'unlimited_fleet']
        model = profile('routing', *required)
        package = ['vrp-craft==0.3.0']
        self.assertEqual(select(model, package, 60)['primary']['id'], 'divisible-delivery-pickup')
        for blocked in (required[:-1], required + ['time_windows'], required + ['fixed_fleet']):
            self.assertEqual(backends(select(profile('routing', *blocked), package, 60)), ['python'])
        self.assertEqual(backends(select(model, ['vrp-craft==0.2.0'], 60)), ['python'])

    def test_pinned_strategies_and_conflicting_features(self):
        for pins in (['vrp-craft==0.4.0', 'scheduling-craft==0.1.0a4', 'lp-ip-craft==0.37.0'],
                     ['vrp-craft==0.5.0', 'scheduling-craft==0.1.0', 'lp-ip-craft==0.37.0'],
                     ['vrp-craft==0.6.0', 'scheduling-craft==0.1.0', 'lp-ip-craft==0.37.0'],
                     ['vrp-craft==0.6.1', 'scheduling-craft==0.1.1', 'lp-ip-craft==0.39.0'],
                     ['vrp-craft==0.6.2', 'scheduling-craft==0.2.0', 'lp-ip-craft==0.39.0'],
                     ['vrp-craft==0.7.0', 'scheduling-craft==0.4.0', 'lp-ip-craft==0.41.0'],
                     ['vrp-craft==0.7.0', 'scheduling-craft==0.5.0', 'lp-ip-craft==0.42.0'],
                     ['vrp-craft==0.7.0', 'scheduling-craft==0.5.0', 'lp-ip-craft==0.44.0']):
            with self.subTest(pins=pins):
                self.check_pinned_strategies(pins)

    def test_unknown_newer_pins_get_no_specialized_strategy(self):
        problem = profile('routing', 'required_edges', 'heterogeneous_fleet')
        for unknown in ('vrp-craft==0.5.1', 'vrp-craft==0.6.3', 'vrp-craft==0.7.1'):
            plan = select(problem, [unknown], 60)
            self.assertEqual(backends(plan), ['python'])
            self.assertTrue(any('vrp-craft==0.7.0' in risk for risk in plan['risks']))
        shop = profile('scheduling', 'integer', 'job_shop', 'weighted_tardiness')
        for known in ('0.1.1', '0.2.0', '0.4.0', '0.5.0'):
            self.assertEqual(backends(select(shop, [f'scheduling-craft=={known}'], 60)), ['scheduling-craft', 'python'])
        # 0.3.0 was published but never accepted.
        for unknown in ('0.1.2', '0.2.1', '0.3.0', '0.4.1', '0.5.1'):
            self.assertEqual(backends(select(shop, [f'scheduling-craft=={unknown}'], 60)), ['python'])

    def check_pinned_strategies(self, pins):
        cases = (
            ('divisible-delivery-pickup', 'routing',
             ('pickup_delivery', 'separate_pickup_delivery', 'unlimited_fleet', 'divisible'), 'split_demands'),
            ('divisible-delivery-pickup', 'routing',
             ('pickup_delivery', 'separate_pickup_delivery', 'unlimited_fleet'), 'paired_pickup_delivery'),
            ('rich-routing', 'routing', ('required_edges', 'heterogeneous_fleet'), 'open_routes'),
            ('rich-routing', 'routing', ('required_edges', 'robust_capacity', 'budgeted_uncertainty'), 'demand_scenarios'),
            ('rich-routing', 'routing', ('robust_capacity', 'demand_scenarios', 'scenarios'), 'travel_uncertainty'),
            ('fixed-job-shop', 'scheduling', ('job_shop', 'weighted_tardiness'), 'machine_downtime'),
            ('parallel-completion', 'scheduling',
             ('parallel_machines', 'weighted_completion', 'nonidentical_machines'), 'setup_times'),
            ('parallel-load', 'scheduling', ('parallel_machines', 'load_deviation', 'load_balance'), 'makespan'),
            ('project-rcpsp', 'scheduling',
             ('project_scheduling', 'renewable_resources', 'project_delay', 'multimode'), 'resource_calendar'),
            ('project-calendar', 'scheduling',
             ('project_scheduling', 'period_resource_budget', 'makespan', 'resource_calendar'), 'machine_downtime'),
            ('shift-roster', 'scheduling', ('shift_roster',), 'unsupported_scheduling_objective'),
            ('nurse-roster', 'scheduling', ('shift_roster', 'nurse_roster'), 'resource_calendar'),
            ('duty-partition', 'exact_cover', ('duty_partition', 'exact_partition', 'binary'), 'set_covering'),
            ('partition-repair', 'exact_cover', ('exact_partition',), 'set_covering'),
            ('binary-selection', 'knapsack', ('binary_selection', 'conflicts'), 'nonlinear'),
            ('binary-selection', 'graph', ('independent_set', 'conflicts'), 'clique'),
            ('binary-clique', 'graph', ('clique', 'binary'), 'set_packing'),
            ('binary-assignment', 'packing', ('bin_packing', 'multidimensional'), 'geometric_packing'),
            ('binary-assignment', 'assignment', ('generalized_assignment',), 'quadratic'),
            ('quadratic-selection', 'integer', ('quadratic', 'binary', 'conflicts'), 'nonlinear'),
            ('scenario-recourse', 'facility_location',
             ('two_stage', 'continuous_recourse', 'scenarios', 'stochastic', 'integer', 'divisible'), 'integer_recourse'),
            ('budgeted-robust', 'linear', ('budgeted_uncertainty', 'budgeted_rows', 'robust'), 'stochastic'),
            ('repeated-lp', 'linear', ('repeated_lp',), 'integer'),
        )
        for strategy, family, features, conflicting in cases:
            with self.subTest(strategy=strategy, features=features):
                problem = profile(family, *features)
                long = select(problem, pins, 60)
                self.assertEqual(long['primary']['id'], strategy)
                self.assertEqual(long, select(problem, pins[::-1], 60))
                self.assertEqual(len(backends(long)), len(set(backends(long))))
                for plan in (select(problem, pins, 10),
                             select(profile(family, *features, confidence='medium'), pins, 60)):
                    self.assertEqual(plan['primary']['backend'], 'python')
                    self.assertEqual(plan['alternatives'][0]['id'], strategy)
                self.assertEqual(backends(select(profile(family, *features, confidence='low'), pins, 60)),
                                 ['python'])
                for declarations in ([], list(PACKAGES),
                                     ['vrp-craft==0.2.0', 'scheduling-craft==0.1.0a3', 'lp-ip-craft==0.35.0']):
                    self.assertNotIn(strategy, [option['id'] for option in ranked(select(problem, declarations, 60))])
                mixed = select(profile(family, *features, conflicting), pins, 60)
                self.assertNotIn(strategy, [option['id'] for option in ranked(mixed)])

    def test_graph_colouring_requires_0_39_0_and_minimization(self):
        new = ['lp-ip-craft==0.39.0']
        problem = profile('graph', 'graph_coloring', 'conflicts')
        plan = select(problem, new, 60)
        self.assertEqual(backends(plan), ['lp-ip-craft', 'python'])
        self.assertEqual(plan['primary']['id'], 'graph-colouring')
        self.assertIn('DSATUR', plan['floor'])
        [guide] = candidate_guides(plan, new)
        self.assertEqual((guide['id'], guide['version']), ('graph-colouring', '0.39.0'))
        for phrase in ('AssignmentModel(n, n, open_costs=[1] * n, conflicts=edges)', "mode='colouring'",
                       'start=colours', "diagnostics['lower_bound']", 'recheck every edge', 'Selective',
                       "'completed'", 'Retain the floor'):
            self.assertIn(phrase, guide['guidance'])
        self.assertEqual(backends(select(problem, new, 10)), ['python', 'lp-ip-craft'])
        for family in ('integer', 'assignment'):
            self.assertEqual(select(profile(family, 'graph_coloring'), new, 60)['primary']['id'], 'graph-colouring')
        for old in ('lp-ip-craft==0.38.0', 'lp-ip-craft==0.37.0'):
            with self.subTest(pin=old):
                legacy = select(problem, [old], 60)
                self.assertEqual(backends(legacy), ['python'])
                self.assertIn('The minimum graph colouring adapter requires one of lp-ip-craft==0.44.0, lp-ip-craft==0.42.0, '
                              'lp-ip-craft==0.41.0, lp-ip-craft==0.39.0.', legacy['risks'])
                self.assertIn('DSATUR', legacy['floor'])
                self.assertEqual(candidate_guides(plan, [old]), [])
        self.assertEqual(backends(select({**problem, 'objective': 'maximize'}, new, 60)), ['python'])
        for blocked in (profile('graph', 'graph_coloring', 'colouring_variant'),
                        profile('graph', 'graph_coloring', 'binary_selection'),
                        profile('packing', 'graph_coloring'),
                        profile('graph', 'graph_coloring', confidence='low')):
            with self.subTest(problem=blocked):
                self.assertNotIn('graph-colouring', [option['id'] for option in ranked(select(blocked, new, 60))])
        self.assertNotIn('DSATUR', select(profile('graph', 'graph_coloring', 'colouring_variant'), new, 60)['floor'])
        self.assertNotIn('DSATUR', select(profile('graph', 'clique'), new, 60)['floor'])
        self.assertNotIn('DSATUR', select({**problem, 'objective': 'maximize'}, new, 60)['floor'])
        # A clique named as a bound leaves the direction to an explicit objective.
        both = profile('graph', 'graph_coloring', 'clique')
        self.assertEqual(backends(select(both, new, 60)), ['python'])
        self.assertNotIn('DSATUR', select(both, new, 60)['floor'])
        self.assertIn('DSATUR', select({**both, 'objective': 'minimize'}, new, 60)['floor'])
        self.assertEqual(select({**both, 'objective': 'minimize'}, new, 60)['primary']['id'], 'graph-colouring')
        for pins in (new, ['lp-ip-craft==0.38.0']):
            self.assertEqual(select({**both, 'objective': 'maximize'}, pins, 60)['primary']['id'], 'binary-clique')
        self.assertEqual(select(profile('graph', 'clique'), new, 60)['primary']['id'], 'binary-clique')
        # lp-ip-craft 0.41.0, 0.42.0 and 0.44.0 have the solver of 0.39.0: same strategy, same guide text.
        for release in ('0.41.0', '0.42.0', '0.44.0'):
            newest = ['lp-ip-craft==' + release]
            later = select(problem, newest, 60)
            self.assertEqual(later['primary']['id'], 'graph-colouring')
            [same] = candidate_guides(later, newest)
            self.assertEqual((same['version'], same['guidance']), (release, guide['guidance']))
        for skipped in ('0.40.0', '0.42.1', '0.43.0'):
            self.assertEqual(candidate_guides(plan, ['lp-ip-craft==' + skipped]), [])

    def test_lp_ip_strategies_only_at_listed_pins(self):
        clique = {**profile('graph', 'clique'), 'objective': 'maximize'}
        for pin in ('0.37.0', '0.38.0', '0.39.0', '0.41.0', '0.42.0', '0.44.0'):
            self.assertEqual(select(clique, ['lp-ip-craft==' + pin], 60)['primary']['id'], 'binary-clique', pin)
        for pin in ('0.36.0', '0.39.1', '0.40.0', '0.43.0', '0.44.1'):
            self.assertEqual(backends(select(clique, ['lp-ip-craft==' + pin], 60)), ['python'], pin)

    def test_specialized_eligibility_requires_the_model_and_objective(self):
        packages = ['vrp-craft==0.4.0', 'scheduling-craft==0.1.0a4', 'lp-ip-craft==0.37.0', 'highspy']
        near_misses = (
            profile('routing', 'time_windows', 'robust_capacity'),
            profile('routing', 'required_edges', 'budgeted_uncertainty'),
            profile('routing', 'time_windows', 'robust_capacity', 'budgeted_uncertainty', 'scenarios'),
            profile('routing', 'time_windows', 'travel_uncertainty'),
            profile('routing', 'time_windows', 'fixed_fleet', 'unlimited_fleet'),
            profile('routing', 'time_windows', 'single_depot', 'multiple_depots'),
            profile('scheduling', 'parallel_machines', 'makespan'),
            profile('scheduling', 'parallel_machines', 'load_balance'),
            profile('scheduling', 'project_scheduling', 'multimode', 'renewable_resources', 'makespan'),
            profile('scheduling', 'project_scheduling', 'resource_calendar', 'makespan'),
            profile('linear', 'two_stage', 'scenarios'),
            profile('linear', 'stochastic', 'scenarios'),
            profile('integer', 'robust', 'budgeted_uncertainty'),
            profile('integer', 'nonlinear'),
            profile('integer', 'quadratic'),
            profile('packing', 'bin_packing', 'geometric_packing'),
        )
        for problem in near_misses:
            with self.subTest(problem=problem):
                self.assertEqual(backends(select(problem, packages, 60)), ['python'])

    def test_invalid_capabilities_and_budgets(self):
        problem = profile('integer')
        for packages in ('ortools', ['python'], ['ortools>=9'], ['ortools==9.*'], ['ortools==9junk'], ['ortools=='],
                         ['ortools==9.12', 'ORtools'], [True]):
            with self.subTest(packages=packages), self.assertRaises(ValueError):
                select(problem, packages, 10)
        for seconds in (True, 0, -1, float('inf'), float('nan'), '10'):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                select(problem, [], seconds)


if __name__ == '__main__':
    unittest.main()
