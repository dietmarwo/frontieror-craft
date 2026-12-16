"""Paired winners, stratum vetoes, screen budgets and sealed label verification."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / 'framework'), str(REPO / 'examples')]
import candidates
import flow
import race
import race_demo
from round import save


class Strata(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.work / 'demo'
        race_demo.create(self.src)
        self.config = self.src / 'config.json'
        self.settings = dict(flow.read(self.config), blind=16, repeat=6)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(race, 'run_jobs', self.jobs))
        self.loss = 99
        self.labels()

    def labels(self, expression="'hard' if index < 4 else 'easy'"):
        (self.src / 'generate.py').write_text(
            race_demo.GENERATOR + f'\ndef stratum(stage, index): return {expression}\n')

    def jobs(self, jobs, **kwargs):
        for job in jobs:
            trial = job['identity']
            score = {'baseline': 100, 'strong': 110, 'weak': 101}[trial['name']]
            if trial['name'] == 'strong' and trial['stage'] == 'blind' and trial['index'] < 4:
                score = self.loss
            yield job, dict(ok=True, independent_checker=True, objective=score,
                            elapsed_s=.25, peak_process_kib=16384)

    def run_campaign(self, **settings):
        save(self.config, {**self.settings, **settings})
        self.out = Path(tempfile.mkdtemp(dir=self.work))
        race.snapshot(self.config, self.out)
        return race.compete(self.out)

    def test_pooled_win_vetoed_and_relaxed(self):
        decision = self.run_campaign()
        blind = flow.read(self.out / 'blind.json')
        repeat = flow.read(self.out / 'repeat.json')
        self.assertFalse(race.gate(blind['summaries']['strong'], repeat['summaries']['strong']))
        self.assertEqual(decision['winner'], 'baseline')
        self.assertEqual(decision['reasons'], ['Blind stratum hard mean -1% below floor -0.2%'])
        self.assertEqual(self.run_campaign(stratum_floor=-1)['winner'], 'strong')
        self.loss = 100
        self.assertEqual(self.run_campaign(require_positive=['hard'])['reasons'],
                         ['Blind stratum hard mean 0% must exceed 0%'])

    def test_small_groups_and_sealed_evidence(self):
        self.labels("'rare' if index < 2 else 'common'")
        decision = self.run_campaign(screen_seconds=1.5, require_positive=['common'], soak=3)
        self.assertEqual(decision['winner'], 'strong')
        self.assertEqual(flow.read(self.out / 'lock.json')['version'], race.FORMAT)
        blind = flow.read(self.out / 'blind.json')
        self.assertEqual(blind['too_small'], ['rare'])
        self.assertEqual(set(flow.read(self.out / 'cases/blind/0.json')), {'orders'})
        for stage in ('repeat', 'soak'):
            row = flow.read(self.out / (stage + '.json'))
            self.assertEqual(row['strata'], [blind['strata'][i] for i in row['blind_indices']])
        for stage in ('screen', 'select', 'blind', 'repeat'):
            row = flow.read(self.out / (stage + '.json'))
            self.assertIn('strong', row['by_stratum'])
            for key in row['trials']:
                identity = flow.read(self.out / 'trials' / (key + '.json'))['identity']
                self.assertEqual(identity['limit'], 1.5 if stage == 'screen' else 10)
        with patch.object(race.runpy, 'run_path', side_effect=AssertionError('executed generator')):
            self.assertEqual(decision, race.compete(self.out, audit=True))
        with contextlib.redirect_stdout(io.StringIO()) as report:
            candidates.report(self.out)
        text = report.getvalue()
        for part in ('Blind strata too small to gate: rare', 'n = 25', '3/n = 0.12',
                     'per process', 'Sign-flip p', '| strong | rare | 2 |'):
            self.assertIn(part, text)

        original = race.runpy.run_path
        with patch.object(race.runpy, 'run_path',
                          lambda path: dict(original(path), stratum=lambda *args: 'changed')):
            with self.assertRaisesRegex(ValueError, 'Changed evidence screen'):
                race.compete(self.out, verify=True)
        blind['strata'][0] = 'common'
        save(self.out / 'blind.json', blind)
        for mode in ('audit', 'verify'):
            with self.assertRaisesRegex(ValueError, 'Changed evidence blind'):
                race.compete(self.out, **{mode: True})

    def test_bad_configuration(self):
        for name, message in [('absent', 'Unknown'), ('hard', 'too small')]:
            with self.assertRaisesRegex(ValueError, message):
                self.run_campaign(require_positive=[name], min_stratum_cases=5)
            # The design is refused when frozen, before any trial is spent.
            self.assertFalse((self.out / 'lock.json').exists())
            self.assertFalse((self.out / 'trials').exists())
        with self.assertRaisesRegex(ValueError, 'exceeds task limit'):
            self.run_campaign(screen_seconds=10.1)
        for key, value in [('screen_seconds', 0), ('time_slack_s', -1), ('soak', 1.1),
                           ('soak', True), ('min_stratum_cases', 0), ('memory_slack', False),
                           ('stratum_floor', '0'), ('memory_floor_mib', -1),
                           ('require_positive', 'hard'), ('require_positive', ['Bad'])]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                self.run_campaign(**{key: value})
        # A label that is only wrong for a late blind case is found at the freeze too.
        for expression in ("'bad label'", "'ok' if stage != 'blind' or index < 15 else 'Bad'"):
            self.labels(expression)
            with self.assertRaisesRegex(ValueError, 'Invalid stratum'):
                self.run_campaign()
            self.assertFalse((self.out / 'lock.json').exists())
        (self.src / 'generate.py').write_text('def stratum(stage, index): return "all"\n')
        with self.assertRaisesRegex(ValueError, 'must define generate'):
            self.run_campaign()

    def test_soak_runs_only_for_a_finalist_that_passed_the_gain_rules(self):
        # 'hard' loses, so the stratum floor keeps the reference after the repeat stage.
        decision = self.run_campaign(soak=5)
        self.assertEqual(decision['winner'], 'baseline')
        self.assertTrue(any('stratum hard' in reason for reason in decision['reasons']))
        self.assertEqual(list(decision['stages']), ['public', 'screen', 'select', 'blind', 'repeat'])
        self.assertFalse((self.out / 'soak.json').exists())
        self.assertFalse(list((self.out / 'trials').glob('soak-*')))
        self.assertEqual(flow.read(self.out / 'repeat.json')['advance'], ['baseline'])
        for mode in ('audit', 'verify'):
            self.assertEqual(race.compete(self.out, **{mode: True}), decision)
        # With the floor relaxed the same finalist passes and the soak runs.
        decision = self.run_campaign(soak=5, stratum_floor=-2)
        self.assertEqual(decision['winner'], 'strong')
        self.assertEqual(len(list((self.out / 'trials').glob('soak-*'))), 5)
        self.assertEqual(race.compete(self.out, verify=True), decision)


if __name__ == '__main__':
    unittest.main()
