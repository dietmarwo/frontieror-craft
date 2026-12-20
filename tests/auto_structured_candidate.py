"""Operator-side adapter checks. No solver wheel is required."""
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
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


def installed(**attributes):
    """Fake modules: installed(lp_ip_craft__perishable={'solve': f, 'lp_start': g})."""
    result = {}
    for name, members in attributes.items():
        package, module = name.split('__')
        result.setdefault(package, ModuleType(package))
        result[package + '.' + module] = sub = ModuleType(module)
        for attr, value in members.items():
            setattr(sub, attr, value)
    return result


class Clock:
    """A monotonic clock that only the fakes advance, patched into time.monotonic."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def plan(cost, orders=1):
    return answer(cost, regular=[[orders], [0], [0]], express=[[0], [0], [0]])


class Starts(unittest.TestCase):
    """Capability probing for lp-ip-craft 0.42.0 and scheduling-craft 0.5.0, with fakes."""

    def setUp(self):
        self.events = []
        self.calls = []
        self.clock = Clock()
        self.inc = plan(10)

    def old_solve(self, instance, time_limit=1.0, seed=0):
        # The signature of lp-ip-craft 0.41.0.
        self.calls.append(('solve', dict(time_limit=time_limit, seed=seed)))
        return plan(9, orders=2)

    def new_solve(self, instance, time_limit=1.0, seed=0, *, starting_plan=None, on_incumbent=None):
        self.calls.append(('solve', dict(time_limit=time_limit, seed=seed, starting_plan=starting_plan)))
        return plan(7, orders=3)

    def lp_module(self, lp_answer=None, error=None, advance=0.0, solve=None):
        def lp_start(instance, time_limit=10.0, *, model=None, method='ipm', threshold=0.5,
                     starting_plan=None, on_incumbent=None):
            self.calls.append(('lp_start', dict(time_limit=time_limit, model=model, starting_plan=starting_plan)))
            self.clock.now += advance
            if error is not None:
                raise error
            return SimpleNamespace(plan=lp_answer if lp_answer is not None else starting_plan)

        def build_stages(instance):
            self.calls.append(('build_stages', {}))
            return 'stage model'
        return installed(lp_ip_craft__perishable={'solve': solve or self.new_solve, 'lp_start': lp_start},
                         lp_ip_craft__perishable_lp={'build_stages': build_stages})

    def run_inventory(self, names, seconds, fakes):
        with patch.dict(sys.modules, fakes), patch('time.monotonic', self.clock):
            return structured_candidate('perishable_scenario_tree', {}, self.inc, validate, names,
                                        self.clock.now + seconds, events=self.events)

    def test_old_solve_gets_no_start(self):
        for names in (['lp-ip-craft'], ['lp-ip-craft', 'highspy']):
            self.calls.clear()
            self.events.clear()
            fakes = installed(lp_ip_craft__perishable={'solve': self.old_solve})
            self.assertEqual(self.run_inventory(names, 60, fakes), plan(9, orders=2))
            self.assertEqual(self.events, [('inventory', 'improved')])
            self.assertEqual([name for name, _ in self.calls], ['solve'])
            self.assertNotIn('starting_plan', self.calls[0][1])

    def test_new_solve_gets_the_checked_incumbent(self):
        self.inc['regular'] = [[1.0], [0], [0]]  # integral floats become Python ints
        fakes = installed(lp_ip_craft__perishable={'solve': self.new_solve})
        self.assertEqual(self.run_inventory(['lp-ip-craft'], 5, fakes), plan(7, orders=3))
        [(_, call)] = self.calls
        self.assertEqual(call['starting_plan'], {'regular': [[1], [0], [0]], 'express': [[0], [0], [0]]})
        self.assertIs(type(call['starting_plan']['regular'][0][0]), int)
        self.assertEqual(self.events, [('inventory', 'improved')])
        # Without order matrices, or with fractional orders, solve runs without a start.
        for incumbent in (answer(10), plan(10, orders=0.5)):
            self.calls.clear()
            self.inc = incumbent
            self.run_inventory(['lp-ip-craft'], 5, fakes)
            self.assertIsNone(self.calls[0][1]['starting_plan'])

    def test_lp_start_improves_then_solve_starts_from_it(self):
        fakes = self.lp_module(lp_answer=plan(8, orders=4), solve=self.old_solve)
        best = self.run_inventory(['lp-ip-craft', 'highspy', 'numpy'], 100, fakes)
        self.assertEqual(self.events, [('lp_start', 'improved'), ('inventory', 'retained')])
        self.assertEqual(best, plan(8, orders=4))
        self.assertEqual([name for name, _ in self.calls], ['build_stages', 'lp_start', 'solve'])
        lp_call = self.calls[1][1]
        self.assertEqual((lp_call['model'], lp_call['time_limit']), ('stage model', 10.0))
        self.assertEqual(lp_call['starting_plan'], {'regular': [[1], [0], [0]], 'express': [[0], [0], [0]]})
        # With the new solve, the cheaper LP plan becomes the start of the library search.
        self.calls.clear()
        self.events.clear()
        best = self.run_inventory(['lp-ip-craft', 'highspy'], 40, self.lp_module(lp_answer=plan(8, orders=4)))
        self.assertAlmostEqual(self.calls[1][1]['time_limit'], 0.23 * 40)
        self.assertEqual(self.calls[2][1]['starting_plan'], {'regular': [[4], [0], [0]], 'express': [[0], [0], [0]]})
        self.assertEqual(self.events, [('lp_start', 'improved'), ('inventory', 'improved')])
        self.assertEqual(best, plan(7, orders=3))

    def test_lp_start_failures_keep_the_incumbent(self):
        for kwargs, status in ((dict(error=RuntimeError('no HiGHS')), 'RuntimeError'),
                               (dict(lp_answer=answer(3, bad=True)), 'ValueError'),
                               (dict(lp_answer=dict(cost=4, objective_value=2)), 'ValueError'),
                               (dict(lp_answer=plan(12)), 'retained'),
                               # A different plan at the same cost is no improvement.
                               (dict(lp_answer=plan(10, orders=5)), 'retained')):
            with self.subTest(status=status):
                self.calls.clear()
                self.events.clear()
                self.run_inventory(['lp-ip-craft', 'highspy'], 100, self.lp_module(**kwargs))
                self.assertEqual(self.events, [('lp_start', status), ('inventory', 'improved')])
                # The library search starts from the original incumbent.
                self.assertEqual(self.calls[-1][1]['starting_plan']['regular'], [[1], [0], [0]])

    def test_late_lp_start_is_discarded(self):
        best = self.run_inventory(['lp-ip-craft', 'highspy'], 31, self.lp_module(lp_answer=plan(1), advance=40))
        self.assertIs(best, self.inc)
        self.assertEqual(self.events, [('lp_start', 'late'), ('inventory', 'expired')])

    def test_lp_start_preconditions(self):
        cases = (
            (['lp-ip-craft'], 100, {}),                                   # highspy not named
            (['lp-ip-craft', 'highspy', 'ortools'], 100, {}),             # OR-Tools named
            (['lp-ip-craft', 'highspy', 'pyjobshop==0.0.9'], 100, {}),    # PyJobShop named
            (['lp-ip-craft', 'highspy'], 100, {'ortools': ModuleType('ortools')}),  # OR-Tools loaded
            (['lp-ip-craft', 'highspy'], 100, {'pyjobshop': ModuleType('pyjobshop')}),
            (['lp-ip-craft', 'highspy'], 29.9, {}),                       # less than 30 s left
        )
        for names, seconds, loaded in cases:
            with self.subTest(names=names, seconds=seconds, loaded=sorted(loaded)):
                self.calls.clear()
                self.events.clear()
                self.run_inventory(names, seconds, {**self.lp_module(lp_answer=plan(1)), **loaded})
                self.assertEqual([name for name, _ in self.calls], ['solve'])
                self.assertEqual(self.events, [('inventory', 'improved')])
        # A wheel without lp_start or build_stages behaves as without highspy.
        for members in ({'solve': self.old_solve}, {'solve': self.old_solve, 'lp_start': self.old_solve}):
            self.events.clear()
            self.run_inventory(['lp-ip-craft', 'highspy'], 100, installed(lp_ip_craft__perishable=members))
            self.assertEqual(self.events, [('inventory', 'improved')])

    def test_dispatch_initial(self):
        trips = [dict(vehicle=0, departure=0, route=1, board=[2, 1])]
        incumbent = dict(cost=10, objective_value=10.0, trips=trips)
        received = []

        def new_solve(instance, time_limit=1.0, seed=0, *, initial=None):
            # Like scheduling-craft 0.5.0: return a better plan, or the start when nothing better is found.
            received.append(initial)
            return dict(initial, cost=10)

        def old_solve(instance, time_limit=1.0, seed=0):
            received.append('no start')
            return None

        for solve, expected, status in ((new_solve, dict(trips=trips, objective_value=10), 'retained'),
                                        (old_solve, 'no start', 'no witness')):
            with self.subTest(solve=solve.__name__):
                received.clear()
                events = []
                with patch.dict(sys.modules, installed(scheduling_craft__shuttle={'solve': solve})):
                    best = structured_candidate('fixed_route_shuttle', {}, incumbent, validate,
                                                ['scheduling-craft', 'ortools'], monotonic() + 1, events=events)
                self.assertIs(best, incumbent)
                self.assertEqual(received, [expected])
                self.assertEqual(events, [('dispatch', status)])
                if solve is new_solve:
                    self.assertIs(type(received[0]['objective_value']), int)
        self.assertEqual(incumbent['trips'], trips)
        # A trip without the four start keys gives no start.
        received.clear()
        with patch.dict(sys.modules, installed(scheduling_craft__shuttle={'solve': new_solve})):
            structured_candidate('fixed_route_shuttle', {}, dict(incumbent, trips=[dict(vehicle=0)]), validate,
                                 ['scheduling-craft', 'ortools'], monotonic() + 1)
        self.assertEqual(received, [None])


if __name__ == '__main__':
    unittest.main()
