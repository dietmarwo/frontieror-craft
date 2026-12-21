"""Exercise resource and soak gates with real solvers and sealed trial evidence."""
import contextlib
import io
from pathlib import Path
import random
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


class FailureGate(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.work / 'source'
        race_demo.create(self.source)
        self.config = self.source / 'config.json'
        self.c = flow.read(self.config)
        self.c.update(candidates={'strong': 'strong.py'}, threads=2, screen=1, select=1,
                      blind=2, repeat=1)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def campaign(self, name='race', **options):
        save(self.config, {**self.c, **options})
        out = self.work / name
        out.mkdir()
        race.snapshot(self.config, out)
        return out

    def prepend_solver(self, code):
        source = self.source / 'strong.py'
        source.write_text(code + '\n' + source.read_text())

    def assert_stage_resources(self, out, stage_name):
        stage = flow.read(out / (stage_name + '.json'))
        trials = [flow.read(out / 'trials' / (key + '.json')) for key in stage['trials']]
        self.assertEqual(set(stage['resources']), {row['identity']['name'] for row in trials})
        for name, resource in stage['resources'].items():
            rows = [row for row in trials if row['identity']['name'] == name]
            timed = [row for row in rows if row['result']['elapsed_s'] is not None]
            peaks = [row['result']['peak_process_kib'] for row in rows
                     if row['result']['peak_process_kib'] is not None]
            self.assertEqual(resource['min_margin_s'],
                             min(row['identity']['limit'] - row['result']['elapsed_s'] for row in timed))
            self.assertEqual(resource['max_elapsed_s'], max(row['result']['elapsed_s'] for row in timed))
            self.assertEqual(resource['max_peak_kib'], max(peaks))

    def assert_rejection(self, decision, reason):
        self.assertEqual(decision['finalist'], 'strong')
        self.assertEqual(decision['winner'], 'baseline')
        self.assertTrue(any(reason in line.lower() for line in decision['reasons']), decision['reasons'])

    def test_later_clean_finish_can_win(self):
        self.prepend_solver('import time\ntime.sleep(0.45)')
        out = self.campaign()
        decision = race.compete(out)
        self.assertEqual(decision['winner'], 'strong')
        for stage in decision['stages']:
            self.assert_stage_resources(out, stage)

    def test_real_memory_growth_breaches_slack_and_floor(self):
        self.prepend_solver('held = bytearray(64 * 1024 * 1024)\n'
                            'held[::4096] = b"x" * (len(held) // 4096)')
        out = self.campaign(memory_slack=0.25, memory_floor_mib=32)
        self.assert_rejection(race.compete(out), 'peak')
        self.assert_stage_resources(out, 'repeat')
        resources = flow.read(out / 'repeat.json')['resources']
        self.assertGreater(resources['strong']['max_peak_kib'], 32 * 1024)
        self.assertLess(resources['strong']['max_peak_kib'], self.c['job_mib'] * 1024)

    def test_ninth_invocation_fails_during_seeded_soak_cycle(self):
        # Seven finalist runs precede soak, so invocation nine is its second trial.
        counter = self.work / 'counter'
        self.prepend_solver('from pathlib import Path\n'
                            f'counter = Path({str(counter)!r})\n'
                            'count = int(counter.read_text()) + 1 if counter.exists() else 1\n'
                            'counter.write_text(str(count))\n'
                            'if count == 9:\n'
                            '    raise RuntimeError("intentional soak failure")')
        soak = 5
        out = self.campaign(soak=soak)
        decision = race.compete(out)
        self.assert_rejection(decision, 'soak')
        row = flow.read(out / 'soak.json')
        self.assertFalse(row.get('summaries'))
        self.assertEqual(set(row['failures']), {'strong'})
        self.assertEqual([index for index, _ in row['failures']['strong']], [1])
        self.assertEqual(row['resources']['strong']['clean_runs'], soak - 1)
        self.assert_stage_resources(out, 'soak')

        indices = list(range(self.c['blind']))
        random.Random(race.derived(self.c, 'soak')).shuffle(indices)
        self.assertEqual(row['blind_indices'], [indices[i % len(indices)] for i in range(soak)])
        task = flow.read(self.source / 'inputs/widget/task.json')
        self.assertEqual(set(row['trials']), {f'soak-{i}-strong' for i in range(soak)})
        for i, blind_index in enumerate(row['blind_indices']):
            trial = flow.read(out / 'trials' / f'soak-{i}-strong.json')['identity']
            self.assertEqual(trial['instance_sha'], flow.sha(out / 'cases/blind' / f'{blind_index}.json'))
            self.assertEqual(trial['limit'], task['seconds'])

        with patch.object(race, 'run_jobs', side_effect=AssertionError('solver executed')):
            self.assertEqual(race.compete(out, verify=True), decision)
            with patch.object(race.runpy, 'run_path', side_effect=AssertionError('generator executed')):
                self.assertEqual(race.compete(out, audit=True), decision)
        self.assertEqual(counter.read_text(), str(7 + soak))

    def sample_jobs(self, jobs, **kwargs):
        for job in jobs:
            identity = job['identity']
            stage = identity['stage']
            reference = identity['name'] == 'baseline'
            elapsed, mib = 0.2, 32
            if stage == 'blind' and reference:
                elapsed, mib = 1.2, 100
            elif stage == 'repeat' and not reference:
                elapsed, mib = 1.1, 104
            objective = 100 if reference else 110
            if stage == 'soak':
                objective = 1
            yield job, dict(ok=True, independent_checker=True, objective=objective,
                            elapsed_s=elapsed, peak_process_kib=mib * 1024)

    def test_soak_rejects_late_or_unchecked_trials(self):
        for condition in ('late', 'unchecked', 'forced', 'soft-overrun', 'missing-stop'):
            with self.subTest(condition=condition):
                def fault(jobs, **kwargs):
                    for job, result in self.sample_jobs(jobs, **kwargs):
                        if job['identity']['stage'] == 'soak':
                            if condition == 'late':
                                result['elapsed_s'] = 9.0
                            elif condition == 'unchecked':
                                result['independent_checker'] = False
                            else:
                                result['elapsed_s'] = 7.5
                                result['runtime'] = dict(
                                    safe=condition != 'forced', reason=condition,
                                    first_s=0.1, last_s=0.5, search_stop_s=0.6, exit_s=7.4)
                                if condition == 'soft-overrun':
                                    result['runtime']['search_stop_s'] = 7.0
                                if condition == 'missing-stop':
                                    del result['runtime']['search_stop_s']
                        yield job, result

                out = self.campaign(condition, soak=1)
                with patch.object(race, 'run_jobs', fault):
                    self.assert_rejection(race.compete(out), 'soak')
                self.assertEqual(flow.read(out / 'soak.json')['resources']['strong']['clean_runs'], 0)

    def test_upload_readiness_is_separate_from_comparison(self):
        cases = ((296, False, False), (297, True, False), (297, True, True))
        for soak, count_passed, memory_passed in cases:
            with self.subTest(soak=soak, memory_passed=memory_passed):
                def trials(jobs, **kwargs):
                    for job, result in self.sample_jobs(jobs, **kwargs):
                        if memory_passed and job['identity']['name'] == 'strong':
                            result['peak_process_kib'] = 32 * 1024
                        yield job, result

                out = self.campaign(f'{soak}-{memory_passed}', soak=soak)
                with patch.object(race, 'run_jobs', trials):
                    decision = race.compete(out)
                self.assertEqual(decision['winner'], 'strong')
                status = race.upload_readiness(out)
                self.assertEqual(status['clean_full_limit_runs'], 3 + soak)
                self.assertEqual(status['run_count_gate_passed'], count_passed)
                self.assertEqual(status['memory_gate_passed'], memory_passed)
                self.assertFalse(status['distribution_calibration_passed'])
                self.assertFalse(status['evidence_gates_passed'])
                directory = self.work / 'calibrated'
                with patch('discovery.verify_promotion', return_value='d' * 64) as verify_promotion:
                    status = race.upload_readiness(out, discovery_campaign=directory)
                frozen = out / 'frozen'
                verify_promotion.assert_called_once_with(
                    directory, slug='widget', base_sha256=flow.sha(frozen / 'solvers/baseline.py'),
                    trial_sha256=flow.sha(frozen / 'solvers/strong.py'),
                    checker_sha256=flow.sha(frozen / 'inputs/widget/checker.py'), sense='maximize',
                )
                self.assertTrue(status['distribution_calibration_passed'])
                self.assertEqual(status['discovery_manifest_sha256'], 'd' * 64)
                self.assertEqual(status['evidence_gates_passed'], count_passed and memory_passed)

    def test_resource_extremes_aggregate_across_full_limit_stages(self):
        cases = (
            ('pooled', None, {}, None),
            ('screen-is-excluded', 'screen', {'elapsed_s': 2.0, 'peak_process_kib': 512 * 1024}, None),
            ('blind-later', 'blind', {'elapsed_s': 1.6}, None),
            ('repeat-later', 'repeat', {'elapsed_s': 1.6}, None),
            ('soak-later', 'soak', {'elapsed_s': 1.6}, None),
            ('repeat-peak', 'repeat', {'peak_process_kib': 112 * 1024}, 'peak'),
            ('soak-peak', 'soak', {'peak_process_kib': 112 * 1024}, 'peak'),
            ('repeat-job', 'repeat', {'peak_process_kib': 129 * 1024}, 'job_mib'),
            ('soak-job', 'soak', {'peak_process_kib': 129 * 1024}, 'job_mib'),
            ('default-peak', 'repeat', {'elapsed_s': 2.0, 'peak_process_kib': 512 * 1024}, 'peak'),
        )
        for name, stage, change, reason in cases:
            with self.subTest(name=name):
                def trial_records(jobs, **kwargs):
                    for job, result in self.sample_jobs(jobs, **kwargs):
                        if job['identity']['stage'] == stage and job['identity']['name'] == 'strong':
                            result.update(change)
                        yield job, result

                options = {}
                if name != 'default-peak':
                    floor = 256 if reason == 'job_mib' else 16
                    options = dict(soak=1, memory_floor_mib=floor)
                out = self.campaign(name, **options)
                with patch.object(race, 'run_jobs', trial_records):
                    decision = race.compete(out)
                if reason:
                    self.assert_rejection(decision, reason)
                else:
                    self.assertEqual(decision['winner'], 'strong', decision['reasons'])
                    self.assertEqual(decision['reasons'], [])
                    if options:
                        self.assertFalse(flow.read(out / 'soak.json').get('summaries'))
                if name == 'pooled':
                    with contextlib.redirect_stdout(io.StringIO()) as report:
                        candidates.report(out)
                    self.assertIn('n = 4', report.getvalue())
                    self.assertIn('3/n = 0.75', report.getvalue())
                    self.assertIn('per process', report.getvalue())


if __name__ == '__main__':
    unittest.main()
