"""Deadline, recovery and search-quality regressions without a long wall-clock run."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from assemble import assemble
from choose import choose
from round import case, runtime_report, score
from supervisor import elapsed_targets, finish_allowance
from supervisor09 import CHECKER, FLOOR


class Timing(unittest.TestCase):
    def test_time_classes(self):
        for limit, soft, hard, search in [(10, 6.75, 8.25, 6.60), (60, 51.75, 55.75, 51.35),
                                          (300, 284.75, 292.75, 284.00)]:
            self.assertEqual(elapsed_targets(limit), (soft, hard))
            self.assertAlmostEqual(soft - finish_allowance(limit, 0), search)
            self.assertLess(soft - finish_allowance(limit, 0.7), search)
            self.assertLess(soft, hard)
            self.assertLess(hard, limit)

    def exercise(self, limit, body, checker=CHECKER):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        base = root / "inputs" / "test"
        target = root / "algorithms" / "test" / "solve.py"
        target.parent.mkdir(parents=True)
        base.mkdir(parents=True)
        (base / "data.json").write_text('{"minimum":4}')
        (base / "check.py").write_text(checker)
        source = root / "model.py"
        source.write_text(FLOOR + body)
        assemble(source, base / "check.py", target, "maximize")
        return case(root, "test", "data.json", limit, "check.py")

    def test_cooperative_clock_and_proof(self):
        for limit in (10, 60, 300):
            row = self.exercise(limit, """    available = remaining_time()
    assert 0 < available <= deadline - start
    assert remaining_time(0.1) <= available - 0.1
    assert remaining_time(1000) == 0
    import decimal, fractions
    assert remaining_time(decimal.Decimal('0.1')) <= available - 0.1
    assert remaining_time(fractions.Fraction(1, 10)) <= available - 0.1
    for extra in (-1, float('nan'), float('inf'), True, '0.1', None):
        try:
            remaining_time(extra)
        except ValueError:
            continue
        raise AssertionError("invalid overhead accepted")
    assert publish({'value': 9})
    assert not publish({'value': 7})
    prove("fixture bound")
""")
            t = row["runtime"]
            self.assertTrue(t["safe"], row)
            self.assertEqual(t["reason"], "proof")
            self.assertEqual(row["objective"], 9)
            self.assertEqual(t["count"], 2)
            self.assertLess(t["first_s"], t["last_s"])
            self.assertLess(t["search_stop_s"], t["search_s"])
            self.assertLess(t["exit_s"], t["hard_s"])

    def test_costly_validation_reserves_time(self):
        checker = "import time\ntime.sleep(.06)\n" + CHECKER
        row = self.exercise(10, "    return 'exhausted'\n", checker)
        t = row["runtime"]
        self.assertTrue(t["safe"])
        self.assertEqual(t["reason"], "exhausted")
        # The fixture's initial objective needs a second checker call.
        self.assertGreater(t["soft_s"] - t["search_s"], .25)

    def test_fallback_survives_but_fails_preflight(self):
        for body in ("    os._exit(17)\n", "    time.sleep(9)\n"):
            row = self.exercise(2, body)
            self.assertEqual(row["objective"], 4)
            self.assertTrue(row["independent_checker"])
            self.assertFalse(row["runtime"]["safe"])
            self.assertIn("error", row)

    def test_deadline_and_recovery_signals(self):
        worker = dict(event="runtime", reason="budget", first_s=.15, last_s=5, search_stop_s=6.6)
        child = dict(event="child_exit", floor_only=False, code=0, published=True, remaining_pids=[])
        def report(w=worker, c=child, wall=6.9, legacy=False):
            return runtime_report("noise\n" + json.dumps(w) + "\n" + json.dumps(c), 10, wall, legacy=legacy)
        self.assertTrue(report()["safe"])
        self.assertIsNone(report({}, legacy=True))
        # A legacy worker returning at its own soft deadline exits cleanly.
        self.assertIsNone(report(dict(event="deadline", objective=9, count=3), legacy=True))
        self.assertFalse(report({}, legacy=True, wall=8.25)["safe"])
        forced = dict(event="deadline", code=-9, floor_only=False, published=True, remaining_pids=[])
        self.assertFalse(report({}, forced, wall=8.2, legacy=True)["safe"])
        self.assertFalse(report({}, dict(child, code=2), legacy=True)["safe"])
        self.assertFalse(report({})["safe"])
        self.assertFalse(report(dict(worker, search_stop_s=6.8))["safe"])
        self.assertFalse(report(wall=8.25)["safe"])
        for bad in (dict(code=1), dict(floor_only=True), dict(remaining_pids=[5])):
            self.assertFalse(report(c={**child, **bad})["safe"])

    def test_short_screen_and_faster_baseline_cannot_veto_full_gain(self):
        task = dict(instances=["x"], seconds=60, references={"x": 1}, objective="maximize", checker="c")
        def rows(short, full, elapsed):
            return [dict(instance="x", phase=phase, independent_checker=True, limit=limit,
                         elapsed_s=seconds, objective=value)
                    for phase, limit, value, seconds in
                    [("floor", 5, 0, .1), ("full", 10, short, 1), ("full", 60, full, elapsed)]]
        a, b = rows(1, 1, 2), rows(.5, 1.000001, 51.5)
        self.assertGreater(score(task, b), score(task, a))
        self.assertGreater(score({**task, "references": {}}, b), score({**task, "references": {}}, a))
        self.assertEqual(choose(task, {"floor": a, "candidate": b})["winner"], "candidate")
        b[-1]["objective"] = 1
        self.assertEqual(choose(task, {"floor": b, "candidate": a})["winner"], "candidate")
        a[-1]["runtime"] = {"safe": False}
        self.assertEqual(choose(task, {"floor": b, "candidate": a})["winner"], "floor")


if __name__ == "__main__":
    unittest.main()
