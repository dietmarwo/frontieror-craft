"""Check the advisory method slate: bound requests, strict replies and second-family hypotheses."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'framework'), str(ROOT / 'examples')]
import automation
import deployment
import flow
import method_slate
import race_demo
import race_requests
import round as workflow

PACKAGES = ['scheduling-craft==0.1.0a4', 'highspy==1.16.1', 'ortools']
ALGORITHM = """def floor(instance):
    return {'objective_value': 0, 'accepted': []}

def improve(instance, start, deadline, publish):
    pass
"""


def family(fits='yes', plan='Model it and solve within the limit.', packages=()):
    return {'fits': fits, 'reason': 'Fits the structure.', 'plan': plan, 'packages': list(packages)}


def valid_slate():
    families = {name: family() for name in method_slate.FAMILIES}
    families['full_model'] = family(packages=['highspy'])
    families['cp_sat'] = family(fits='unclear', packages=['ortools'])
    families['decomposition'] = family(fits='no', plan='')
    families['paper_method'] = family(fits='no', plan='')
    families['reduction'] = family(plan='Weighted interval scheduling by dynamic programming.')
    return {'families': families,
            'bound': {'available': True, 'method': 'LP relaxation', 'cheap': True},
            'primary': 'construct_search', 'second': 'reduction',
            'second_reason': 'Exact structure from a different group.'}


class MethodSlate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.root = self.work / 'tasks'
        race_demo.create(self.root)
        self.folder = self.work / 'slate'
        self.drafted = method_slate.draft(self.root, 'widget', PACKAGES, self.folder)
        self.reply = self.work / 'reply.json'

    def write(self, slate, raw=None):
        self.reply.write_bytes(raw if raw is not None else json.dumps(slate).encode())
        return self.reply

    def record(self, slate=None, raw=None, model='test model'):
        self.write(valid_slate() if slate is None else slate, raw)
        return method_slate.record(self.root, self.folder, self.drafted['request_id'], model, self.reply)

    def test_draft_is_bound_and_leaks_no_fixture(self):
        request = flow.read(self.folder / 'request.json')
        self.assertEqual(request['request_id'],
                         flow.digest({k: v for k, v in request.items() if k != 'request_id'}))
        self.assertEqual(flow.read(self.folder / 'manifest.json')['request_sha256'],
                         flow.sha(self.folder / 'request.json'))
        system, user = request['messages']
        context = json.loads(user['content'])
        self.assertEqual(user['content'], json.dumps(context, sort_keys=True, ensure_ascii=False))
        self.assertEqual([row['id'] for row in context['family_checklist']], list(method_slate.FAMILIES))
        self.assertEqual(context['official_limits_s'], [10])
        self.assertEqual(context['permitted_packages'], sorted(PACKAGES))
        for clause in ('Assess EVERY family', '2 vCPUs', 'one busy process', 'same process',
                       'subprocess', 'declared packages', 'one JSON object'):
            self.assertIn(clause, context['instruction'])
        self.assertIn('Return no code', system['content'])
        task = flow.read(self.root / 'inputs/widget/task.json')
        text = json.dumps(request['messages'])
        checker = (self.root / 'inputs/widget' / task['checker']).read_text()
        self.assertNotIn(checker[:200], text)
        for name in task['instances']:
            self.assertNotIn(name, text)
            orders = flow.read(self.root / 'inputs/widget' / name)['orders']
            self.assertNotIn(json.dumps(orders), text)
            self.assertNotIn(json.dumps(orders[0]), text)
        self.assertNotIn('references', context['task'])
        # The id follows the task text.
        path = self.root / 'inputs/widget/task.json'
        task['statement'] += ' Orders arrive in batches.'
        flow.save(path, task)
        other = method_slate.draft(self.root, 'widget', PACKAGES, self.work / 'other')
        self.assertNotEqual(other['request_id'], self.drafted['request_id'])
        with self.assertRaisesRegex(ValueError, 'Inputs or framework changed'):
            self.record()

    def test_record_valid_idempotent_and_refuses_other_bytes(self):
        receipt = self.record()
        self.assertEqual(receipt['slate'], valid_slate())
        self.assertEqual(receipt['reply_sha256'], flow.sha(self.reply))
        self.assertEqual(receipt['request_sha256'], flow.sha(self.folder / 'request.json'))
        self.assertEqual(self.record(), receipt)
        self.assertEqual((self.folder / 'reply.raw').read_bytes(), self.reply.read_bytes())
        with self.assertRaisesRegex(ValueError, 'Already recorded'):
            self.record(raw=json.dumps(valid_slate(), indent=1).encode())
        with self.assertRaisesRegex(ValueError, 'Already recorded'):
            self.record(model='other model')

    def test_binding(self):
        self.write(valid_slate())
        with self.assertRaisesRegex(ValueError, 'Stale'):
            method_slate.record(self.root, self.folder, '0' * 64, 'm', self.reply)
        for model in ('', 'local/generator', 'bad\nlabel'):
            with self.assertRaisesRegex(ValueError, 'printable'):
                method_slate.record(self.root, self.folder, self.drafted['request_id'], model, self.reply)
        path = self.folder / 'request.json'
        request = flow.read(path)
        request['max_tokens'] += 1
        flow.save(path, request)
        with self.assertRaisesRegex(ValueError, 'Modified request'):
            self.record()

    def test_rules_reject_counterexamples(self):
        def case(edit):
            slate = valid_slate()
            edit(slate)
            return slate

        cases = {
            'Missing family': case(lambda s: s['families'].pop('cp_sat')),
            'Unknown family': case(lambda s: s['families'].update(genetic=family())),
            'exactly families': case(lambda s: s.update(note='x')),
            'needs exactly fits': case(lambda s: s['families']['cp_sat'].update(score=1)),
            'fits must be': case(lambda s: s['families']['cp_sat'].update(fits='maybe')),
            'primary must not have fits no': case(lambda s: s.update(primary='decomposition')),
            'second must differ': case(lambda s: s.update(second='construct_search')),
            'second must not have fits no': case(lambda s: s.update(second='paper_method')),
            'another group': case(lambda s: s.update(primary='full_model', second='cp_sat')),
            'null only if': case(lambda s: s.update(second=None)),
            'undeclared package': case(lambda s: s['families']['reduction'].update(packages=['pyvrp'])),
            'cannot share one process': case(
                lambda s: s['families']['cp_sat'].update(packages=['ortools', 'highspy==1.16.1'])),
            'reason exceeds 600': case(lambda s: s['families']['cp_sat'].update(reason='x' * 601)),
            'plan exceeds 1200': case(lambda s: s['families']['cp_sat'].update(plan='x' * 1201)),
            'plan must be a non-empty': case(lambda s: s['families']['cp_sat'].update(plan=' ')),
            'reason must be a non-empty': case(lambda s: s['families']['cp_sat'].update(reason='')),
            'second_reason': case(lambda s: s.update(second_reason='')),
            'booleans': case(lambda s: s['bound'].update(cheap=1)),
        }
        for message, slate in cases.items():
            with self.subTest(message):
                with self.assertRaisesRegex(ValueError, message):
                    self.record(slate)
        raw = json.dumps(valid_slate())
        for message, text in {
            'Duplicate JSON key': raw[:-1] + ', "primary": "reduction"}',
            'Non-finite': raw.replace('true', 'NaN', 1),
            'one JSON object': '[1]',
            'not one JSON object': '```json\n' + raw + '\n```',
            'not UTF-8': None,
        }.items():
            with self.subTest(message):
                data = b'\xff\xfe' if text is None else text.encode()
                with self.assertRaisesRegex(ValueError, message):
                    self.record(raw=data)
        self.assertFalse((self.folder / 'slate.json').exists())

    def test_group_and_null_second_allowed_when_nothing_else_fits(self):
        slate = valid_slate()
        for name in ('lp_rounding', 'decomposition', 'reduction', 'construct_search', 'paper_method'):
            slate['families'][name] = family(fits='no', plan='')
        slate.update(primary='full_model', second='cp_sat')
        method_slate.validate(slate, ['highspy', 'ortools'])
        slate['families']['cp_sat'] = family(fits='no', plan='')
        slate['second'] = None
        method_slate.validate(slate, ['highspy', 'ortools'])

    def test_ideas_feed_race_requests(self):
        self.record()
        first = method_slate.ideas(self.folder)
        self.assertEqual(list(first), ['slate_reduction'])
        self.assertEqual(method_slate.ideas(self.folder), first)
        hypothesis = first['slate_reduction']
        for clause in ('Weighted interval scheduling', 'starting solution', "main mechanism",
                       'checked answer early', 'one busy process', 'ortools and highspy'):
            self.assertIn(clause, hypothesis)
        many = method_slate.ideas(self.folder, limit=10)
        self.assertEqual(list(many), ['slate_reduction', 'slate_full_model', 'slate_lp_rounding', 'slate_cp_sat'])
        self.assertNotIn('slate_construct_search', many)
        other = method_slate.ideas(self.folder, incumbent='reduction', limit=10)
        self.assertNotIn('slate_reduction', other)
        self.assertEqual(list(other)[:1], ['slate_full_model'])
        previous = self.work / 'previous.py'
        previous.write_text(ALGORITHM)
        ids = race_requests.draft(self.root, 'widget', previous, many, ['scheduling-craft==0.1.0a4'],
                                  self.work / 'race')
        self.assertEqual(set(ids), set(many))
        for name, text in many.items():
            request = flow.read(self.work / 'race' / name / 'request.json')
            self.assertEqual(json.loads(request['messages'][1]['content'])['hypothesis'], text)
        with self.assertRaisesRegex(ValueError, 'Incumbent'):
            method_slate.ideas(self.folder, incumbent='magic')
        raw = self.folder / 'reply.raw'
        raw.write_bytes(raw.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'Changed slate record'):
            method_slate.ideas(self.folder)

    def test_cli_and_status(self):
        script = str(ROOT / 'framework/method_slate.py')
        run = lambda *a: subprocess.run([sys.executable, '-B', script, *a], capture_output=True, text=True)
        self.assertEqual(method_slate.status(self.folder)['status'], 'awaiting_reply')
        self.write(valid_slate())
        bad = run('--root', str(self.root), 'record', str(self.folder), '0' * 64, str(self.reply), '--model', 'm')
        self.assertEqual(bad.returncode, 2)
        self.assertIn('Stale', bad.stderr)
        done = run('--root', str(self.root), 'record', str(self.folder), self.drafted['request_id'],
                   str(self.reply), '--model', 'test model')
        self.assertEqual(done.returncode, 0, done.stderr)
        out = self.work / 'ideas.json'
        for _ in range(2):
            made = run('ideas', str(self.folder), str(out), '--limit', '2')
            self.assertEqual(made.returncode, 0, made.stderr)
        self.assertEqual(flow.read(out), method_slate.ideas(self.folder, limit=2))
        shown = run('status', str(self.folder))
        self.assertEqual(shown.returncode, 0, shown.stderr)
        summary = json.loads(shown.stdout)
        self.assertEqual((summary['slug'], summary['primary'], summary['second']),
                         ('widget', 'construct_search', 'reduction'))
        self.assertEqual(summary['bound'], {'available': True, 'cheap': True})
        self.assertEqual(summary['ideas'], ['full_model', 'reduction'])
        self.assertNotIn('decomposition', summary['fits'])
        self.assertEqual(method_slate.status(self.work)['slate'], summary)
        drafted = run('--root', str(self.root), 'draft', 'widget', str(self.work / 'cli'),
                      '--package', 'scheduling-craft==0.1.0a4')
        self.assertEqual(drafted.returncode, 0, drafted.stderr)


class ReviewFixes(unittest.TestCase):
    """Counterexamples from the independent review."""
    setUp, write, record = MethodSlate.setUp, MethodSlate.write, MethodSlate.record

    def test_deep_nesting_is_a_clear_rejection(self):
        raw = b'{"families": ' + b'[' * 200000 + b']' * 200000 + b'}'
        with self.assertRaisesRegex(ValueError, 'nested too deeply'):
            self.record(raw=raw)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ['chat.json', 'manifest.json', 'request.json'])

    def test_interrupted_record_completes_for_the_same_bytes(self):
        receipt = self.record()
        (self.folder / 'slate.json').unlink()
        self.assertEqual(self.record(), receipt)
        (self.folder / 'slate.json').unlink()
        with self.assertRaisesRegex(ValueError, 'Already recorded'):
            self.record(raw=json.dumps(valid_slate(), indent=1).encode())
        self.assertFalse((self.folder / 'slate.json').exists())

    def test_status_reports_a_corrupt_ledger(self):
        self.record()
        (self.folder / method_slate.LEDGER).write_text('{bad')
        self.assertEqual(method_slate.status(self.folder)['status'], 'invalid')
        self.assertEqual(method_slate.status(self.work)['slate']['status'], 'invalid')

    def test_cheap_bound_requires_an_available_bound(self):
        slate = valid_slate()
        slate['bound'] = {'available': False, 'method': '', 'cheap': True}
        with self.assertRaisesRegex(ValueError, 'bound.cheap requires bound.available'):
            self.record(slate)
        slate['bound']['cheap'] = False
        self.record(slate)

    def test_request_says_packages_name_the_main_process_only(self):
        context = json.loads(flow.read(self.folder / 'request.json')['messages'][1]['content'])
        self.assertIn('main process', context['reply_schema']['families']['<family id>']['packages'][0])
        self.assertIn('main process', context['instruction'])
        self.assertIn('official_limits_s', context['instruction'])
        self.assertIn('permitted_packages', context['instruction'])
        self.assertIn('false when available is false', context['reply_schema']['bound']['cheap'])
        self.assertIn('non-empty when available is true', context['reply_schema']['bound']['method'])

    def test_package_names_are_normalized(self):
        slate = valid_slate()
        slate['families']['full_model']['packages'] = ['HighsPy==1.16.1']
        slate['families']['reduction']['packages'] = ['Scheduling_Craft']
        method_slate.validate(slate, ['highspy', 'ortools', 'scheduling-craft'])
        for packages, message in ((['highspy', 'HIGHSPY'], 'duplicate package'),
                                  (['OrTools', 'HighsPy'], 'cannot share one process')):
            slate['families']['cp_sat']['packages'] = packages
            with self.assertRaisesRegex(ValueError, message):
                method_slate.validate(slate, ['highspy', 'ortools'])

    def test_ideas_limit_and_group_order(self):
        slate = valid_slate()
        slate['families']['lp_rounding'] = family(fits='no', plan='')
        slate['families']['paper_method'] = family()
        slate.update(primary='full_model', second='construct_search')
        self.record(slate)
        # second first, then other groups (reduction, paper_method), then the incumbent's group (cp_sat)
        self.assertEqual(list(method_slate.ideas(self.folder, limit=10)),
                         ['slate_construct_search', 'slate_reduction', 'slate_paper_method', 'slate_cp_sat'])
        for limit in (0, -1, True, 1.0):
            with self.assertRaisesRegex(ValueError, 'positive integer'):
                method_slate.ideas(self.folder, limit=limit)

    def test_edited_slate_record_is_refused(self):
        self.record()
        path = self.folder / 'slate.json'
        receipt = flow.read(path)
        receipt['slate']['second'] = 'full_model'
        flow.save(path, receipt)
        with self.assertRaisesRegex(ValueError, 'Changed slate record'):
            method_slate.ideas(self.folder)

    def test_framework_change_refuses_record(self):
        self.write(valid_slate())
        request = flow.read(self.folder / 'request.json')
        original = method_slate.framework
        self.addCleanup(setattr, method_slate, 'framework', original)
        method_slate.framework = lambda: dict(original(), **{'method_slate.py': '0' * 64})
        with self.assertRaisesRegex(ValueError, 'Inputs or framework changed'):
            method_slate.record(self.root, self.folder, request['request_id'], 'm', self.reply)


class Untouched(unittest.TestCase):
    def test_hashed_framework_lists(self):
        # Requests, plans and round manifests hash explicit module lists without this file.
        self.assertNotIn('method_slate.py', automation.framework())
        self.assertNotIn('method_slate.py', workflow.framework_hashes())
        # The deployment profile hashes every framework module, so a new file needs a fresh profile.
        self.assertIn('method_slate.py', deployment.framework_files())

    def test_only_new_module_in_framework(self):
        git = lambda *a: subprocess.run(['git', '-C', str(ROOT), *a], capture_output=True, text=True)
        if git('rev-parse', '--git-dir').returncode:
            self.skipTest('not a git checkout')
        added = git('log', '--diff-filter=A', '--format=%H', '--', 'framework/method_slate.py').stdout.split()
        if added:
            commit = added[-1]
            changes = git('diff', '--name-status', commit + '~', commit, '--', 'framework').stdout.split('\n')
            self.assertEqual([line for line in changes if line], ['A\tframework/method_slate.py'])
        else:
            self.assertEqual(git('diff', '--name-only', 'HEAD', '--', 'framework').stdout, '')
            untracked = git('ls-files', '--others', '--exclude-standard', '--', 'framework').stdout.split()
            self.assertEqual(untracked, ['framework/method_slate.py'])


if __name__ == '__main__':
    unittest.main()
