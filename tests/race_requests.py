"""Check that offline strategy proposals stay distinct and replies stay bound."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'framework'), str(ROOT / 'examples')]
import flow
import race_demo
import race_requests

ALGORITHM = """def floor(instance):
    return {'objective_value': 0, 'accepted': []}

def improve(instance, start, deadline, publish):
    pass
"""


class Proposals(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.root = self.work / 'tasks'
        race_demo.create(self.root)
        self.previous = self.work / 'previous.py'
        self.previous.write_text(ALGORITHM)
        self.dest = self.work / 'briefs'
        self.ids = race_requests.draft(self.root, 'widget', self.previous,
                                       {'alpha': 'Use dynamic programming', 'beta': 'Use swaps'},
                                       ['scheduling-craft==0.1.0a4'], self.dest)

    def record(self, name, request, reply):
        return race_requests.record(self.root, self.dest / name, request, 'test model', reply)

    def test_distinct_bound_replies(self):
        self.assertNotEqual(self.ids['alpha'], self.ids['beta'])
        with self.assertRaisesRegex(ValueError, 'Stale'):
            self.record('alpha', self.ids['beta'], self.previous)
        receipt = self.record('alpha', self.ids['alpha'], self.previous)
        dst = self.dest / 'alpha/response'
        self.assertEqual(flow.sha(dst / 'solve.py'), receipt['hashes']['solve.py'])
        self.assertEqual((dst / 'source.py').read_bytes(), self.previous.read_bytes())
        with self.assertRaisesRegex(ValueError, 'Already recorded'):
            self.record('alpha', self.ids['alpha'], self.previous)

    def test_dependency_and_changed_inputs(self):
        self.previous.write_text('import fancy_solver\n' + ALGORITHM)
        with self.assertRaisesRegex(ValueError, 'Undeclared dependency'):
            self.record('alpha', self.ids['alpha'], self.previous)
        (self.root / 'inputs/widget/checker.py').write_text('pass')
        with self.assertRaisesRegex(ValueError, 'Inputs or framework changed'):
            self.record('alpha', self.ids['alpha'], self.previous)


if __name__ == '__main__':
    unittest.main()
