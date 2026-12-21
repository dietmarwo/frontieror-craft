"""End-to-end selection, replay, failure and evidence integrity tests."""
import contextlib
import io
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / 'framework'), str(REPO / 'examples')]
# The test filename also occurs on sys.path, so put the implementation first.
import race
import race_demo
import candidates
import discovery_demo
import flow
from race_portfolio import read_zip
from round import save


class Campaign(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.source = self.work / 'source'
        self.out = self.work / 'race'
        self.out.mkdir()
        race_demo.create(self.source)
        self.config = self.source / 'config.json'
        self.c = flow.read(self.config)
        ctx = contextlib.redirect_stdout(io.StringIO())
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def freeze(self):
        save(self.config, self.c)
        race.snapshot(self.config, self.out)

    def test_real_checks_replay_and_packaging(self):
        self.freeze()
        result = race.compete(self.out)
        self.assertEqual(result['winner'], 'strong')
        self.assertEqual(len(list((self.out / 'trials').glob('*.json'))), 30)
        with patch.object(race.runpy, 'run_path', side_effect=AssertionError('generator executed')), \
             patch.object(race, 'environment', return_value={}):
            self.assertEqual(race.compete(self.out, audit=True), result)
            with self.assertRaisesRegex(ValueError, 'environment changed'):
                race.compete(self.out, verify=True)
        with patch.object(race, 'run_jobs', side_effect=AssertionError('unexpected new run')):
            self.assertEqual(race.compete(self.out, verify=True), result)
            self.assertEqual(race.compete(self.out), result)
            dest = self.work / 'portfolio'
            with self.assertRaisesRegex(ValueError, 'calibrat'):
                candidates.portfolio([self.out], dest)
            self.assertFalse(dest.exists())
            proof = discovery_demo.run_demo(self.work / 'calibration')
            calibrations = {'widget': Path(proof['campaign'])}
            receipt = candidates.portfolio([self.out], dest, calibrations=calibrations)
            self.assertEqual(receipt['changed'], ['widget'])
            manifest_sha = flow.sha(calibrations['widget'] / 'manifest.json')
            self.assertEqual(flow.read(dest / 'portfolio.json')['distribution_calibration'],
                             {'widget': manifest_sha})
            self.assertEqual(read_zip(dest / 'candidate.zip')['widget'], (self.source / 'strong.py').read_bytes())
            with self.assertRaisesRegex(ValueError, 'Duplicate decision'):
                candidates.portfolio([self.out, self.out], self.work / 'duplicate', calibrations=calibrations)
            path = self.out / 'trials/blind-1-strong.json'
            original = path.read_bytes()
            row = flow.read(path)
            row['result']['objective'] = 123456
            save(path, row)
            with self.assertRaisesRegex(ValueError, 'Corrupt trial'):
                race.compete(self.out, verify=True)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                race.compete(self.out)
            path.write_bytes(original)
            (self.out / 'trials/extra.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'Unexpected trial'):
                race.compete(self.out)
            (self.out / 'trials/extra.json').unlink()
            (self.out / 'frozen/solvers/strong.py').write_text('pass')
            with self.assertRaisesRegex(ValueError, 'Frozen'):
                race.compete(self.out)

    def fake(self, jobs, **kwargs):
        for job in jobs:
            stage = job['identity']['stage']
            if stage == 'blind':
                self.assertTrue((self.out / 'select.json').exists())
            if stage in ('public', 'screen', 'select'):
                self.assertFalse((self.out / 'cases/blind').exists())
            name = job['identity']['name']
            value = {'strong': 110, 'weak': 105, 'slow': 102, 'baseline': 100}[name]
            yield job, dict(ok=True, objective=value, elapsed_s=.1, independent_checker=True)

    def test_resume_only_missing_rows_and_protect(self):
        (self.source / 'slow.py').write_text('print(1)')
        self.c['candidates']['slow'] = 'slow.py'
        self.c['protect'] = 'slow'
        self.freeze()

        def stop(jobs, **kw):
            yield next(self.fake(jobs))
            raise KeyboardInterrupt

        with patch.object(race, 'run_jobs', stop), self.assertRaises(KeyboardInterrupt):
            race.compete(self.out)
        old = next((self.out / 'trials').glob('*.json'))
        stamp = old.stat().st_mtime_ns
        with patch.object(race, 'run_jobs', self.fake):
            self.assertEqual(race.compete(self.out)['winner'], 'strong')
        self.assertEqual(stamp, old.stat().st_mtime_ns)
        self.assertEqual(flow.read(self.out / 'screen.json')['advance'], ['baseline', 'strong', 'slow'])

    def test_merge_two_campaigns_and_retain_one_reference(self):
        base = self.source / 'base.zip'
        old = read_zip(base)['widget']
        with zipfile.ZipFile(base, 'a') as z:
            z.writestr('second/solve.py', old.replace(b'widget', b'second'))
        second = self.source / 'inputs/second'
        shutil.copytree(self.source / 'inputs/widget', second)
        task = flow.read(second / 'task.json')
        save(second / 'task.json', {**task, 'slug': 'second'})
        self.freeze()
        self.c.update(slug='second', threshold=15)
        save(self.config, self.c)
        other = self.work / 'other'
        other.mkdir()
        race.snapshot(self.config, other)
        with patch.object(race, 'run_jobs', self.fake):
            self.assertEqual(race.compete(self.out)['winner'], 'strong')
            with patch.object(self, "out", other):
                self.assertEqual(race.compete(other)['winner'], 'baseline')
        dest = self.work / 'combined'
        screen = self.work / 'widget-screen'
        extra = self.work / 'extra-approval'
        with patch('discovery.verify_promotion', return_value='d' * 64), \
             self.assertRaisesRegex(ValueError, 'without a replacement'):
            candidates.portfolio([self.out, other], extra, calibrations={'widget': screen, 'second': screen})
        self.assertFalse(extra.exists())
        with patch('discovery.verify_promotion', return_value='d' * 64) as verify_promotion:
            result = candidates.portfolio([self.out, other], dest, calibrations={'widget': screen})
        verify_promotion.assert_called_once_with(
            screen, slug='widget', base_sha256=flow.sha(self.out / 'frozen/solvers/baseline.py'),
            trial_sha256=flow.sha(self.source / 'strong.py'),
            checker_sha256=flow.sha(self.source / 'inputs/widget/checker.py'), sense='maximize',
        )
        self.assertEqual(result['changed'], ['widget'])
        loaded = read_zip(dest / 'candidate.zip')
        self.assertEqual(loaded['second'], read_zip(base)['second'])
        self.assertEqual(loaded['widget'], (self.source / 'strong.py').read_bytes())

    def test_bad_baseline_blocks_holdout(self):
        self.freeze()

        def fault(jobs, **kw):
            for job, record in self.fake(jobs):
                if job['identity']['name'] == 'baseline':
                    record['independent_checker'] = False
                yield job, record

        with patch.object(race, 'run_jobs', fault):
            result = race.compete(self.out)
        self.assertEqual(result['winner'], 'baseline')
        self.assertIn('Reference failed public', result['reasons'])
        self.assertFalse((self.out / 'cases').exists())
        with self.assertRaisesRegex(ValueError, 'reference failed checks'):
            candidates.portfolio([self.out], self.work / 'blocked')

    def test_no_promotion_or_second_finalist_when_blind_fails(self):
        self.freeze()

        def fault(jobs, **kw):
            for job, record in self.fake(jobs):
                if job['identity']['stage'] == 'blind' and job['identity']['name'] == 'strong':
                    record.update(ok=False, error='solver timeout')
                yield job, record

        with patch.object(race, 'run_jobs', fault):
            result = race.compete(self.out)
        self.assertEqual(result['winner'], 'baseline')
        self.assertEqual(result['finalist'], 'strong')
        self.assertFalse((self.out / 'repeat.json').exists())
        self.assertEqual(set(flow.read(self.out / 'blind.json')['objectives']), {'baseline'})

    def test_identical_generator_rejected(self):
        (self.source / 'generate.py').write_text('def generate(*args): return {"same":1}')
        self.freeze()
        with patch.object(race, 'run_jobs', self.fake), self.assertRaisesRegex(ValueError, 'Duplicate case'):
            race.compete(self.out)

    def test_automatic_seed_persisted_before_trials(self):
        self.c.pop('seed')
        self.freeze()
        config = self.out / 'frozen/config.json'
        self.assertGreater(flow.read(config)['seed'], 0)
        before = flow.sha(config)
        with patch.object(race, 'run_jobs', self.fake):
            race.compete(self.out)
        self.assertEqual(before, flow.sha(config))
        self.assertEqual(race.compete(self.out, verify=True)['winner'], 'strong')

    def test_duplicate_source(self):
        shutil.copyfile(self.source / 'weak.py', self.source / 'strong.py')
        with self.assertRaisesRegex(ValueError, 'Duplicate candidate'):
            self.freeze()

    def test_unknown_limits_and_missing_checker(self):
        for key, value in [('repeat', 5), ('threads', 1), ('blind', True), ('threshold', -1),
                           ('job_mib', 0), ('protect', 'unknown'), ('typo', 1)]:
            save(self.config, {**self.c, key: value})
            with self.assertRaises(ValueError):
                race.options(self.config)
        (self.source / 'inputs/widget/checker.py').unlink()
        with self.assertRaises(FileNotFoundError):
            self.freeze()


if __name__ == '__main__':
    unittest.main()
