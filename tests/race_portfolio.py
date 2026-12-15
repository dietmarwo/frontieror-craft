"""Exercise checked portfolio assembly using original synthetic fixtures."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'framework')]
from framework.race_portfolio import PortfolioError, build, read_zip


SOLVER = b'''import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for argument in ('problem', 'instance', 'output', 'time-limit'):
    parser.add_argument('--' + argument, required=True)
args = parser.parse_args()
x = json.loads(Path(args.instance).read_text())['value']
Path(args.output).write_text(json.dumps({'x': x, 'objective_value': x + 1}))
'''

CHECKER = '''import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for argument in ('instance_path', 'solution_path', 'result_path'):
    parser.add_argument('--' + argument, type=Path, required=True)
args = parser.parse_args()
expected = json.loads(args.instance_path.read_text())['value']
solution = json.loads(args.solution_path.read_text())
args.result_path.write_text(json.dumps({'feasible': solution['x'] == expected,
                                       'computed_objective_value': expected + 1}))
'''


class Portfolios(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.root / 'base.zip'
        self.dest = self.root / 'nested' / 'candidate.zip'
        self.inputs = self.root / 'inputs'

    def write_zip(self, entries):
        with zipfile.ZipFile(self.base, 'w') as archive:
            for name, data in entries:
                archive.writestr(name, data)

    def public(self, slug, seconds, count=1):
        folder = self.inputs / slug
        folder.mkdir(parents=True)
        names = [f'example{index}.json' for index in range(count)]
        for index, name in enumerate(names):
            (folder / name).write_text(json.dumps({'value': index + 1}))
        (folder / 'check.py').write_text(CHECKER)
        (folder / 'task.json').write_text(json.dumps(dict(
            slug=slug, instances=names, checker='check.py', seconds=seconds)))

    def test_archive_requires_exact_regular_paths_and_valid_sources(self):
        symbolic = zipfile.ZipInfo('alpha/solve.py')
        symbolic.create_system = 3
        symbolic.external_attr = (stat.S_IFLNK | 0o777) << 16
        good = ('alpha/solve.py', b'pass\n')
        for entries in ([], [good, ('alpha/data.json', b'{}')], [good, ('beta/', b'')],
                        [('../alpha/solve.py', b'pass\n')], [('alpha\\solve.py', b'pass\n')],
                        [('/alpha/solve.py', b'pass\n')], [(symbolic, b'pass\n')],
                        [good, ('Alpha/solve.py', b'pass\n')],
                        [good, ('ａｌｐｈａ/solve.py', b'pass\n')], [good, good],
                        [('alpha/solve.py', b'def broken(:\n')]):
            with self.subTest(entries=entries), warnings.catch_warnings():
                warnings.filterwarnings('ignore', message='Duplicate name:.*', category=UserWarning)
                self.write_zip(entries)
                with self.assertRaises(ValueError):
                    read_zip(self.base)

    def test_archive_limits_match_flow(self):
        self.write_zip([('alpha/solve.py', b'pass\n'), ('beta/solve.py', b'pass\n')])
        for limit, value, message in (('MAX_ENTRIES', 1, 'solver entries'),
                                      ('MAX_SOURCE_BYTES', 10, 'sources are too large'),
                                      ('MAX_ARCHIVE_BYTES', 10, 'upload size')):
            with self.subTest(limit=limit), patch(f'flow.{limit}', value):
                with self.assertRaisesRegex(ValueError, message):
                    read_zip(self.base)

    def test_build_checks_final_bytes_for_every_task_and_preserves_others(self):
        old = {'alpha': b'# alpha\n', 'beta': b'# beta\r\n', 'gamma': b'pass\n'}
        self.write_zip([(f'{slug}/solve.py', source) for slug, source in reversed(list(old.items()))])
        self.public('gamma', 300)
        self.public('alpha', 10, count=2)
        self.public('beta', 60)
        task_path = self.inputs / 'alpha/task.json'
        task = json.loads(task_path.read_text())
        task['limits'] = {'example1.json': 17}
        task_path.write_text(json.dumps(task))
        changes = {'gamma': b'# changed gamma\n', 'alpha': b'# changed alpha\n'}
        selected = {**old, **changes}
        destination = self.dest

        def public_runner(jobs, *, threads, job_mib):
            self.assertEqual((threads, job_mib), (4, 128))
            self.assertFalse(destination.exists())
            self.assertEqual([(job['slug'], job['name'], job['limit']) for job in jobs], [
                ('alpha', 'example0.json', 10), ('alpha', 'example1.json', 17),
                ('beta', 'example0.json', 60), ('gamma', 'example0.json', 300)])
            for job in reversed(jobs):
                solver = Path(job['solver'])
                self.assertTrue(solver.is_absolute())
                archive = solver.parents[2] / 'candidate.zip'
                self.assertEqual(solver.read_bytes(), read_zip(archive)[job['slug']])
                self.assertEqual(solver.read_bytes(), selected[job['slug']])
                yield job, dict(ok=True, independent_checker=True, objective=1, elapsed_s=0.1, log='')

        with patch('race_workers.run_jobs', public_runner):
            evidence = build(self.base, changes, self.inputs, self.dest, threads=4, job_mib=128)
            destination = self.dest.with_name('copy.zip')
            build(self.base, dict(reversed(list(changes.items()))), self.inputs, destination,
                  threads=4, job_mib=128)
        self.assertEqual(read_zip(self.dest), selected)
        self.assertEqual(self.dest.read_bytes(), destination.read_bytes())
        self.assertEqual(evidence['archive_sha256'], hashlib.sha256(self.dest.read_bytes()).hexdigest())
        self.assertEqual([row['slug'] for row in evidence['results']], ['alpha', 'alpha', 'beta', 'gamma'])
        json.dumps(evidence, allow_nan=False)

    def test_rejects_incomplete_or_failed_public_evidence(self):
        self.write_zip([('alpha/solve.py', SOLVER)])
        self.public('alpha', 10, count=2)
        success = dict(ok=True, independent_checker=True, objective=1, elapsed_s=0.1, log='')
        fail = dict(ok=False, error='infeasible', log='the checker rejected this solution')
        for second, reason in ((None, 'missing or invalid'), (fail, 'infeasible'),
                               (dict(success, independent_checker=False), 'invalid public check'),
                               (dict(success, objective=float('inf')), 'invalid public check'),
                               (dict(success, elapsed_s=10), 'invalid public check')):
            def public_runner(jobs, **_):
                yield jobs[0], success
                if second is not None:
                    yield jobs[1], second

            with self.subTest(second=second), patch('race_workers.run_jobs', public_runner):
                with self.assertRaisesRegex(PortfolioError, f'alpha/example1.json: {reason}') as caught:
                    build(self.base, {}, self.inputs, self.dest)
                self.assertFalse(self.dest.exists())
                self.assertEqual(len(caught.exception.evidence['results']), 2)

    def test_rejects_missing_tasks_and_checker_before_running(self):
        self.write_zip([('alpha/solve.py', SOLVER), ('beta/solve.py', SOLVER)])
        self.public('alpha', 10)
        with patch('race_workers.run_jobs') as runner:
            with self.assertRaisesRegex(ValueError, 'inventory does not match'):
                build(self.base, {}, self.inputs, self.dest)
            self.public('beta', 60)
            (self.inputs / 'beta' / 'check.py').unlink()
            with self.assertRaisesRegex(ValueError, 'missing public checker'):
                build(self.base, {}, self.inputs, self.dest)
            runner.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_destination_never_overwrites_an_existing_archive(self):
        original = b'older candidate archive'
        self.dest.parent.mkdir()
        self.dest.write_bytes(original)
        with self.assertRaises(FileExistsError):
            build(self.base, {}, self.inputs, self.dest)
        self.assertEqual(self.dest.read_bytes(), original)

    def test_destination_created_during_checks_is_preserved(self):
        self.write_zip([('alpha/solve.py', SOLVER)])
        self.public('alpha', 10)
        concurrent = b'another candidate archive'

        def public_runner(jobs, **_):
            self.dest.write_bytes(concurrent)
            yield jobs[0], dict(ok=True, independent_checker=True, objective=1, elapsed_s=0.1, log='')

        with patch('race_workers.run_jobs', public_runner), self.assertRaises(FileExistsError):
            build(self.base, {}, self.inputs, self.dest)
        self.assertEqual(self.dest.read_bytes(), concurrent)

    @unittest.skipUnless(hasattr(os, 'sched_getaffinity') and len(os.sched_getaffinity(0)) >= 2,
                         'race workers require two Linux logical CPUs')
    def test_extracted_solver_passes_real_independent_checker(self):
        self.write_zip([('alpha/solve.py', SOLVER)])
        self.public('alpha', 10, count=2)
        evidence = build(self.base, {}, self.inputs, self.dest, threads=2, job_mib=32)
        self.assertEqual(read_zip(self.dest), {'alpha': SOLVER})
        self.assertEqual([row['result']['objective'] for row in evidence['results']], [2, 3])
        self.assertTrue(all(row['result']['independent_checker'] for row in evidence['results']))


if __name__ == '__main__':
    unittest.main()
