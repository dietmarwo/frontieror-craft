"""Audit synthetic evidence produced by the unmodified format 2 demo at f5ee22b."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'framework'))
import candidates
import flow
import race
from round import save


class Legacy(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # JSON rows use the original canonical writer. The small frozen demo
        # archive is hex so the fixture has no dependency on a zlib version.
        for name, value in flow.read(HERE / 'race_format2.json').items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix == '.json':
                save(path, value)
            elif path.suffix == '.zip':
                path.write_bytes(bytes.fromhex(value))
            else:
                path.write_text(value, encoding='utf-8')
        self.enterContext(patch.object(race.runpy, 'run_path', side_effect=AssertionError))
        self.enterContext(patch.object(race, 'run_jobs', side_effect=AssertionError))

    def check_read_only(self):
        original = flow.inventory(self.root)
        decision = race.compete(self.root, audit=True)
        self.assertEqual(decision, flow.read(self.root / 'decision.json'))
        self.assertEqual(decision['winner'], 'strong')
        for call in (lambda: race.compete(self.root, verify=True), lambda: race.compete(self.root),
                     lambda: candidates.portfolio([self.root], self.root / 'build')):
            with self.assertRaisesRegex(ValueError, 'format'):
                call()
        self.assertEqual(original, flow.inventory(self.root))

    def test_format_two(self):
        self.check_read_only()
        stage = self.root / 'blind.json'
        row = flow.read(stage)
        row['summaries']['strong']['mean_pct'] = 0
        save(stage, row)
        with self.assertRaisesRegex(ValueError, 'Changed evidence blind'):
            race.compete(self.root, audit=True)

    def test_format_one(self):
        # Rebind the same trials to a version 1 lock and its advance convention.
        lock = self.root / 'lock.json'
        save(lock, {**flow.read(lock), 'version': 1})
        decision = flow.read(self.root / 'decision.json')
        del decision['reference_valid']
        decision['lock'] = flow.sha(lock)
        for stage in decision['stages']:
            path = self.root / (stage + '.json')
            row = flow.read(path)
            for key in row['trials']:
                trial = self.root / 'trials' / (key + '.json')
                record = flow.read(trial)
                record['identity']['lock'] = decision['lock']
                digest = flow.digest([record['identity'], record['result']])
                row['trials'][key] = record['digest'] = digest
                save(trial, record)
            if stage == 'repeat':
                row['advance'] = ['baseline', 'strong']
            save(path, row)
            decision['stages'][stage] = flow.digest(row)
        save(self.root / 'decision.json', decision)
        self.check_read_only()


if __name__ == '__main__':
    unittest.main()
