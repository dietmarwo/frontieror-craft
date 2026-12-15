"""Exercise offline strategy eligibility and ranking on synthetic profiles."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'framework'))
from portfolio import PACKAGES, select


def profile(family, *features, confidence='high'):
    return dict(family=family, features=list(features), confidence=confidence)


def ranked(plan):
    return [plan['primary'], *plan['alternatives']]


def backends(plan):
    return [strategy['backend'] for strategy in ranked(plan)]


class PortfolioTests(unittest.TestCase):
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
