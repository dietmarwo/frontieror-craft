"""Operator-side adapter checks. No solver wheel is required."""
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch
from time import monotonic, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'framework'))
from structured_candidate import structured_candidate


def validate(instance, output):
    return dict(feasible=not output.get('bad'), computed_objective_value=output['cost'])


def answer(cost, **kw):
    return dict(cost=cost, objective_value=cost, trips=[cost], **kw)


def modules(**functions):
    result = {}
    for name, function in functions.items():
        package, module, attr = name.split('__')
        result[package] = ModuleType(package)
        result[package + '.' + module] = sub = ModuleType(module)
        setattr(sub, attr, function)
    return result


class Adapter(unittest.TestCase):
    def setUp(self):
        self.inc = answer(10)
        self.events = []

    def inventory(self, names=('lp-ip-craft',), seconds=1.0):
        return structured_candidate('perishable_scenario_tree', {}, self.inc, validate,
                                    names, monotonic() + seconds, events=self.events)

    def test_missing_or_disallowed_or_expired(self):
        with patch.dict(sys.modules, {'lp_ip_craft.perishable': None}):
            self.assertIs(self.inventory([]), self.inc)
            self.assertEqual(self.events, [])
            self.assertIs(self.inventory(), self.inc)
            self.assertIn(self.events[-1][1], ('ImportError', 'ModuleNotFoundError'))
            self.assertIs(self.inventory(seconds=-1), self.inc)
            self.assertEqual(self.events[-1][1], 'expired')

    def test_guard(self):
        for response in [None, answer(3, bad=True), dict(cost=4, objective_value=0), answer(14)]:
            with patch.dict(sys.modules, modules(lp_ip_craft__perishable__solve=lambda *a, **k: response)):
                self.assertIs(self.inventory(), self.inc)
        with patch.dict(sys.modules, modules(lp_ip_craft__perishable__solve=lambda *a, **k: answer(4))):
            self.assertEqual(self.inventory(), answer(4))

    def test_two_stages(self):
        def assign(data, trips, time_limit):
            self.assertEqual(trips, [8])
            trips.clear()
            raise TimeoutError()
        installed = modules(scheduling_craft__shuttle__solve=lambda *a, **k: answer(8),
                            vrp_craft__fixed_route__assign=assign)
        with patch.dict(sys.modules, installed):
            best = structured_candidate('fixed_route_shuttle', {}, self.inc, validate,
                                        ['ortools', 'vrp-craft', 'scheduling-craft'],
                                        monotonic() + 2, events=self.events)
        self.assertEqual(self.events, [('dispatch', 'improved'), ('assignment', 'TimeoutError')])
        self.assertEqual(best, answer(8))
        self.assertEqual(self.inc, answer(10))

    def test_pinned_names_and_numeric_reports(self):
        with patch.dict(sys.modules, modules(lp_ip_craft__perishable__solve=lambda *a, **k: answer(4))):
            self.assertEqual(self.inventory(['lp_ip_craft==0.40.0']), answer(4))

        class Scalar(float):
            pass
        numeric = lambda instance, output: dict(feasible=True, computed_objective_value=Scalar(output['cost']))
        boolean = lambda *a, **k: answer(True)
        with patch.dict(sys.modules, modules(lp_ip_craft__perishable__solve=boolean)):
            best = structured_candidate('perishable_scenario_tree', {}, self.inc, numeric, ['lp-ip-craft'],
                                        monotonic() + 1, events=self.events)
        self.assertIs(best, self.inc)
        self.assertEqual(self.events[-1], ('inventory', 'ValueError'))

    def test_late_answer_is_discarded(self):
        def slow(*a, time_limit, **k):
            sleep(time_limit + 0.05)
            return answer(1)
        with patch.dict(sys.modules, modules(lp_ip_craft__perishable__solve=slow)):
            self.assertIs(self.inventory(seconds=0.05), self.inc)
        self.assertEqual(self.events, [('inventory', 'late')])

    def test_source_is_self_contained(self):
        # Generated solvers paste this source; a static import of an undeclared package would be rejected.
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(structured_candidate))
        imported = {(node.module if isinstance(node, ast.ImportFrom) else alias.name).split('.')[0]
                    for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                    for alias in node.names}
        self.assertLessEqual(imported, set(sys.stdlib_module_names))
        self.assertNotIn('framework', inspect.getsource(structured_candidate).split('"""')[-1])

    def test_missing_entry_point(self):
        with patch.dict(sys.modules, {'lp_ip_craft': ModuleType('lp_ip_craft'),
                                      'lp_ip_craft.perishable': ModuleType('perishable')}):
            self.assertIs(self.inventory(), self.inc)
        self.assertEqual(self.events, [('inventory', 'unavailable')])

    def test_invalid_floor(self):
        self.inc['bad'] = True
        with self.assertRaises(ValueError):
            self.inventory()


if __name__ == '__main__':
    unittest.main()
