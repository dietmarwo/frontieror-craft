"""Synthetic full-slate arithmetic, including partial and corrupted replays."""
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import replay_audit as ra
import sample


class TestAudit(unittest.TestCase):
    def setUp(self):
        self.ids = ["toy-a", "other"]
        self.tasks = {sample.workspace_slug(s): dict(selected=True) for s in self.ids}
        self.slots = [dict(slug=s, instance=n, limit=t, reference=10, present=True,
                           objective_sense="minimize" if s == "toy_a" else "maximize")
                      for s in self.tasks for n in sample.INSTANCES.values() for t in (10, 60)]
        self.rows = [dict(p, attempted=True, accepted=True, selected=True, independent_checker=True,
                          elapsed_s=1, observed_pass=True, score=0.5 if p["slug"] == "toy_a" else 2, objective=20)
                     for p in self.slots]

    def audit(self, seconds=100):
        return ra.audit(self.ids, self.slots, self.tasks, self.rows, seconds)

    def test_strict_gate(self):
        self.assertEqual(self.audit()["mean"], 1.25)
        self.assertFalse(self.audit(43200)["passed"])
        self.rows[0].update(error="timeout", observed_pass=False, accepted=False, score=0)
        self.assertTrue(self.audit()["passed"])
        self.assertEqual(self.audit()["stress_mean"], 1)
        self.rows[1].update(error="timeout", observed_pass=False, accepted=False, score=0)
        self.assertFalse(self.audit()["passed"])

    def test_partial(self):
        self.rows.pop()
        result = self.audit()
        self.assertEqual((result["planned"], result["eligible"], result["complete_tasks"]), (24, 23, 1))
        self.assertEqual(result["mean"], 28 / 24)
        self.assertEqual(result["stress_mean"], 0.25)
        self.assertFalse(result["passed"])
        self.assertEqual(result["failures"][0]["reason"], "row_absent")

    def test_diagnostics(self):
        self.tasks["toy_a"]["selected"] = False
        for r in self.rows[:12]:
            r.update(selected=False, accepted=False, score=0)
        for i in (0, 1):
            self.slots[i]["present"] = False
            self.rows[i].update(present=False, attempted=False, observed_pass=False)
        result = self.audit()
        self.assertEqual((result["attempted"], result["eligible"], result["accepted"]), (22, 12, 12))
        self.rows[2]["accepted"] = True
        with self.assertRaises(ValueError):
            self.audit()

    def test_corruption(self):
        for field, v in (("objective", float("inf")), ("objective", True), ("score", 1),
                         ("observed_pass", 1), ("independent_checker", False), ("error", "rejected"),
                         ("reference", 20), ("objective_sense", "maximize"), ("present", False),
                         ("slug", "unknown"), ("elapsed_s", 10), ("limit", 10.0), ("selected", False)):
            with self.subTest(field=field), patch.dict(self.rows[0], {field: v}):
                with self.assertRaises(ValueError):
                    self.audit()
        for seq in (self.rows, self.slots):
            with patch.dict(seq[0], seq[1]):
                with self.assertRaises(ValueError):
                    self.audit()
        self.slots.pop()
        with self.assertRaises(ValueError):
            self.audit()

    def test_no_reference(self):
        for i in (0, 1):
            self.slots[i]["reference"] = None
            self.rows[i].update(reference=None, score=0, accepted=False)
        self.assertEqual(self.audit()["accepted"], 22)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            plan = json.dumps(self.slots).encode()
            lock = dict(tasks=self.tasks, slots=sha256(plan).hexdigest())
            paths = []
            for i, data in enumerate((self.ids, self.slots, lock, self.rows, dict(elapsed_s=2))):
                p = root / str(i)
                p.write_text(json.dumps(data))
                paths.append(str(p))
            with patch.object(sys, "argv", ["audit", *paths]), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(ra.main(), 0)
                self.assertTrue(json.loads(out.getvalue())["passed"])
                for i, value in ((1, b' ' + plan), (4, b'{"elapsed_s":1,"elapsed_s":2}')):
                    with self.subTest(i=i), redirect_stderr(io.StringIO()):
                        p = Path(paths[i])
                        saved = p.read_bytes()
                        p.write_bytes(value)
                        with self.assertRaises(SystemExit) as exc:
                            ra.main()
                        self.assertEqual(exc.exception.code, 2)
                        p.write_bytes(saved)


if __name__ == "__main__":
    unittest.main()
