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

    def test_inconsistent_plan(self):
        for changes, message in ((dict(reference="10"), "Bad reference"), (dict(reference=True), "Bad reference"),
                                 (dict(reference=11), "Plan varies"), (dict(objective_sense="best"), "Bad direction")):
            with self.subTest(changes=changes), patch.dict(self.slots[0], changes), patch.dict(self.rows[0], changes):
                same = {} if message == "Plan varies" else changes
                with patch.dict(self.slots[1], same), patch.dict(self.rows[1], same):
                    with self.assertRaisesRegex(ValueError, message):
                        self.audit()
        absent = dict(present=False)
        with patch.dict(self.slots[0], absent), patch.dict(self.slots[1], absent):
            with self.assertRaisesRegex(ValueError, "selected task with missing input"):
                self.audit()
        opposite = dict(objective_sense="maximize")
        with patch.dict(self.slots[0], opposite), patch.dict(self.slots[1], opposite):
            with self.assertRaisesRegex(ValueError, "Inconsistent task direction"):
                self.audit()

    def test_malformed_records(self):
        for seconds in (None, True, -1, float("nan")):
            with self.assertRaisesRegex(ValueError, "Invalid elapsed time"):
                self.audit(seconds)
        for limits in ((), (10, 10), (10, 0), (10.0, 60), (True, 60)):
            with self.assertRaisesRegex(ValueError, "Invalid limits"):
                ra.audit(self.ids, self.slots, self.tasks, self.rows, 1, limits)
        extra = {**self.tasks, "third": dict(selected=True)}
        for tasks in (extra, {"other": self.tasks["other"]}, list(self.tasks)):
            with self.assertRaisesRegex(ValueError, "Unexpected task lock"):
                ra.audit(self.ids, self.slots, tasks, self.rows, 1)
        with self.assertRaisesRegex(ValueError, "Wrong planned count"):
            ra.audit(self.ids, [*self.slots, self.slots[0]], self.tasks, self.rows, 1)
        with self.assertRaisesRegex(ValueError, "Expected replay rows"):
            ra.audit(self.ids, self.slots, self.tasks, tuple(self.rows), 1)
        with patch.dict(self.tasks["other"], selected=1), self.assertRaisesRegex(ValueError, "Invalid selection"):
            self.audit()
        with patch.dict(self.rows[0], attempted=1), self.assertRaisesRegex(ValueError, "Bad attempt"):
            self.audit()
        with patch.dict(self.rows[0], objective=True), self.assertRaisesRegex(ValueError, "Invalid objective"):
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
                rows = Path(paths[3])
                complete = rows.read_bytes()
                rows.write_text(json.dumps(self.rows[2:]))
                self.assertEqual(ra.main(), 1)
                rows.write_bytes(complete)
                for i, value, message in (
                        (1, b' ' + plan, "Slot digest mismatch"), (4, b'{"elapsed_s":1,"elapsed_s":2}', "Repeated JSON key"),
                        (4, b"{}", "Missing field 'elapsed_s'"), (4, b"[]", "Wrong record type")):
                    with self.subTest(i=i), redirect_stderr(io.StringIO()) as errors:
                        p = Path(paths[i])
                        saved = p.read_bytes()
                        p.write_bytes(value)
                        with self.assertRaises(SystemExit) as exc:
                            ra.main()
                        self.assertEqual(exc.exception.code, 2)
                        self.assertIn(message, errors.getvalue())
                        p.write_bytes(saved)


if __name__ == "__main__":
    unittest.main()
