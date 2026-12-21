"""Check that offline strategy proposals stay distinct and replies stay bound."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'framework'), str(ROOT / 'examples')]
import flow
import race_demo
import race_requests
from round import assemble_task, training_request
from verify_race_response import verify

ALGORITHM = """def floor(instance):
    return {'objective_value': 0, 'accepted': []}

def improve(instance, start, deadline, publish):
    pass
"""
PROOF = dict(witnesses=2, families=['one', 'two'], min_gain=0.1, decision_sha256='a' * 64,
             distribution_calibration='b' * 64)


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
        self.screen = self.work / 'screen'
        self.screen.mkdir()
        self.ideas = {'alpha': 'Use dynamic programming', 'beta': 'Use swaps'}
        self.packages = ['scheduling-craft==0.1.0a4']
        with patch('discovery.verify_screen', return_value=PROOF) as verified:
            self.ids = self.draft(self.dest, screen=self.screen)
        self.screen_call = verified.call_args

    def draft(self, out, **options):
        return race_requests.draft(self.root, 'widget', self.previous, self.ideas, self.packages, out,
                                   **options)

    def record(self, name, request, reply):
        with patch('discovery.verify_screen', return_value=PROOF):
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

    def test_positive_screen_binds_request_metadata(self):
        inputs = self.root / 'inputs/widget'
        task = flow.read(inputs / 'task.json')
        solver = self.work / 'solve.py'
        assemble_task(self.previous, task, inputs, solver)
        self.assertEqual(self.screen_call.args, (self.screen,))
        self.assertEqual(self.screen_call.kwargs, dict(
            slug='widget', base_sha256=flow.sha(solver), checker_sha256=flow.sha(inputs / task['checker']),
            sense=task['objective'],
        ))
        for name, request_id in self.ids.items():
            request = flow.read(self.dest / name / 'request.json')
            self.assertEqual(request['screen'], PROOF)
            self.assertEqual(request['screen_directory'], str(self.screen))
            self.assertEqual(request.pop('request_id'), request_id)
            self.assertEqual(flow.digest(request), request_id)
            self.assertNotEqual(flow.digest(dict(request, screen=dict(PROOF, min_gain=0.2))), request_id)
            self.assertNotIn(PROOF['decision_sha256'], json.dumps(request['messages']))
            self.assertNotIn(PROOF['distribution_calibration'], json.dumps(request['messages']))
            self.assertNotIn(str(self.screen), json.dumps(request['messages']))
            self.assertNotIn('screen', json.loads(request['messages'][1]['content']))

    def test_uncalibrated_draft_cannot_record_a_new_alternative(self):
        path = self.dest / 'alpha' / 'request.json'
        request = flow.read(path)
        request.pop('request_id')
        request['screen'].pop('distribution_calibration')
        request['request_id'] = flow.digest(request)
        flow.save(path, request)
        with self.assertRaisesRegex(ValueError, 'calibrat'):
            self.record('alpha', request['request_id'], self.previous)
        self.assertFalse((path.parent / 'response').exists())

    def test_record_reverifies_the_screen_against_the_original_request(self):
        folder = self.dest / 'alpha'
        with patch('discovery.verify_screen', return_value=PROOF) as verify_screen:
            race_requests.record(self.root, folder, self.ids['alpha'], 'test model', self.previous)
        self.assertEqual(verify_screen.call_args, self.screen_call)

        folder = self.dest / 'beta'
        stale = dict(PROOF, distribution_calibration='c' * 64)
        with patch('discovery.verify_screen', return_value=stale):
            with self.assertRaisesRegex(ValueError, 'screen|calibrat'):
                race_requests.record(self.root, folder, self.ids['beta'], 'test model', self.previous)
        self.assertFalse((folder / 'response').exists())

    def test_missing_screen_fails_before_request_creation(self):
        out = self.work / 'no-screen'
        with self.assertRaisesRegex(ValueError, 'Require a positive discovery screen'):
            self.draft(out)
        result = subprocess.run([
            sys.executable, '-B', str(ROOT / 'framework/race_requests.py'), '--root', str(self.root),
            'draft', 'widget', str(self.previous), str(self.work / 'missing-ideas.json'), str(out),
        ], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--screen', result.stderr)
        self.assertFalse(out.exists())

    def test_mismatched_screen_fails_before_request_creation(self):
        def verify_screen(directory, **identity):
            if directory != self.screen or identity != self.screen_call.kwargs:
                raise ValueError('Screen identity mismatch')
            return PROOF

        self.previous.write_text(ALGORITHM.replace("'objective_value': 0", "'objective_value': 1"))
        out = self.work / 'wrong-screen'
        with patch('discovery.verify_screen', side_effect=verify_screen):
            with self.assertRaisesRegex(ValueError, 'Screen identity mismatch'):
                self.draft(out, screen=self.screen)
        self.assertFalse(out.exists())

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
