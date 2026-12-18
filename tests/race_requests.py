"""Check that offline strategy proposals stay distinct and replies stay bound."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'framework'), str(ROOT / 'examples')]
import flow
import race_demo
import race_requests
from round import training_request
from verify_race_response import verify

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

    def test_verify_recorded_bytes_and_replays(self):
        self.record('alpha', self.ids['alpha'], self.previous)
        trial = self.dest / 'alpha'
        request, receipt = trial / 'request.json', trial / 'response/receipt.json'
        pins = dict(request_sha256=flow.sha(request), receipt_sha256=flow.sha(receipt))
        result = verify(self.root, trial, **pins)
        self.assertEqual(result['model'], 'test model')
        self.assertEqual(result['replay_sha256'], [flow.sha(trial / 'response/solve.py')] * 2)

        raw = request.read_bytes()
        request.write_bytes(raw + b'\n')
        with self.assertRaisesRegex(ValueError, 'Changed request.json'):
            verify(self.root, trial, **pins)
        request.write_bytes(raw)

        solution = trial / 'response/solve.py'
        solution.write_bytes(solution.read_bytes() + b'\n')
        with self.assertRaisesRegex(ValueError, 'Changed solve.py'):
            verify(self.root, trial, **pins)
        changed = flow.read(receipt)
        changed['hashes']['solve.py'] = flow.sha(solution)
        flow.save(receipt, changed)
        with self.assertRaisesRegex(ValueError, 'Changed receipt.json'):
            verify(self.root, trial, **pins)
        with self.assertRaisesRegex(ValueError, 'Fresh replay differs'):
            verify(self.root, trial, **dict(pins, receipt_sha256=flow.sha(receipt)))

    def test_generation_paths_share_runtime_policy(self):
        for name in ('alpha', 'beta'):
            request = flow.read(self.dest / name / 'request.json')
            system, user = request['messages']
            self.assertIn('remaining_time(extra=0.0)', system['content'])
            self.assertIn('finish reserve already deducted', system['content'])
            self.assertIn('warm start, changed neighborhood, restart',
                          json.loads(user['content'])['instruction'])
        request = training_request(self.root, 'widget', 'candidate')
        prompt = json.loads(request['messages'][0]['content'])['instructions']
        self.assertIn('remaining_time(extra=0.0)', prompt)
        self.assertIn('warm start, changed neighborhood, restart', prompt)


if __name__ == '__main__':
    unittest.main()
