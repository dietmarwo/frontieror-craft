"""Raw runtime summaries plus private stress evidence."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))

from first_upload import assess
from phase_trace import publication_progress
from round import digest


class FirstUpload(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.row = dict(case="stress", log="log", cost=100, yardstick_cost=110, large=True,
                        tight=True, checked=True, yardstick_checked=True, elapsed_s=51, limit_s=60)
        self.panel = dict(sense="minimize", start_policy="batch", yardstick="earliest",
                          cases=[self.row])
        self.emit()

    def emit(self, last=25, reason="budget", code=0):
        events = [dict(event="runtime", first_s=0.2, last_s=last, search_s=50,
                       search_stop_s=50, reason=reason, objective=100),
                  dict(event="child_exit", floor_only=False, code=code, remaining_pids=[])]
        (self.root / "log").write_text("messages\n" + "\n".join(map(json.dumps, events)))

    def test_boundary_and_progress(self):
        result = assess(self.panel, self.root)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["mean_ratio"], 1.1)
        self.panel["sense"] = "maximize"
        self.assertAlmostEqual(assess(self.panel, self.root)["mean_ratio"], 100 / 110)
        self.assertFalse(assess(self.panel, self.root)["ok"])
        self.panel["sense"] = "minimize"
        self.emit(last=24.99)
        self.assertFalse(assess(self.panel, self.root)["ok"])
        self.row["second_mechanism"] = "restart"
        self.assertTrue(assess(self.panel, self.root)["ok"])
        del self.row["second_mechanism"]
        self.emit(last=1, reason="proof")
        self.assertTrue(assess(self.panel, self.root)["ok"])

    def test_checked_but_expensive(self):
        self.row["yardstick_cost"] = 98
        self.assertTrue(assess(self.panel, self.root)["ok"])
        self.row["yardstick_cost"] = 97
        result = assess(self.panel, self.root)
        self.assertFalse(result["ok"])
        self.assertIn("yardstick tolerance", result["issues"][0])

    def test_evidence(self):
        for k, v in (("large", False), ("tight", False), ("checked", False),
                     ("yardstick_checked", False), ("cost", 101), ("elapsed_s", 60)):
            panel = dict(self.panel, cases=[{**self.row, k: v}])
            self.assertFalse(assess(panel, self.root)["ok"], k)
        for k in ("start_policy", "yardstick"):
            self.assertFalse(assess({**self.panel, k: " "}, self.root)["ok"])
        self.emit(code=-9)
        self.assertFalse(assess(self.panel, self.root)["ok"])

    def test_bad_evidence(self):
        with self.assertRaises(ValueError):
            assess(dict(self.panel, cases=[self.row] * 2), self.root)
        for last in (-1, True, float("nan"), 52):
            with self.assertRaises(ValueError):
                publication_progress(dict(first_s=0, last_s=last, search_s=51))
        # Malformed rows stop the audit even when the evidence flags are missing.
        for k, v in (("elapsed_s", "x"), ("limit_s", 0), ("log", ""), ("log", "../log"),
                     ("log", str(self.root / "log"))):
            with self.assertRaises(ValueError, msg=k):
                assess(dict(self.panel, cases=[{**self.row, k: v, "checked": False}]), self.root)
        for loss in (True, -1, 2, float("nan")):
            with self.assertRaises(ValueError):
                assess(self.panel, self.root, loss)

    def test_external_log_symlink_is_rejected(self):
        (self.root / "outside").symlink_to(self.root.parent / "outside.log")
        self.row["log"] = "outside"
        with self.assertRaisesRegex(ValueError, "stay below the manifest directory"):
            assess(self.panel, self.root)

    def test_publication_after_search_cutoff(self):
        # A final checked publication may land between the search cutoff and the search stop.
        events = [dict(event="runtime", first_s=0.2, last_s=50.0, search_s=49.9,
                       search_stop_s=50.05, reason="budget", objective=100),
                  dict(event="child_exit", floor_only=False, code=0, remaining_pids=[])]
        (self.root / "log").write_text("\n".join(map(json.dumps, events)))
        result = assess(self.panel, self.root)
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["cases"][0]["idle"])
        self.assertEqual(publication_progress(dict(first_s=1, last_s=50, search_s=49.9,
                                                   search_stop_s=50.05))["last_s"], 50)
        with self.assertRaises(ValueError):
            publication_progress(dict(first_s=1, last_s=50.1, search_s=49.9, search_stop_s=50.05))

    def test_missing_search_time_is_an_issue(self):
        events = [dict(event="runtime", first_s=0.2, last_s=25, search_stop_s=50,
                       reason="budget", objective=100),
                  dict(event="child_exit", floor_only=False, code=0, remaining_pids=[])]
        (self.root / "log").write_text("\n".join(map(json.dumps, events)))
        result = assess(self.panel, self.root)
        self.assertFalse(result["ok"])
        self.assertIn("publication times", result["issues"][0])

    def test_tolerance_option(self):
        self.row["yardstick_cost"] = 97
        self.assertFalse(assess(self.panel, self.root)["ok"])
        self.assertTrue(assess(self.panel, self.root, 0.05)["ok"])

    def instead(self, *runs, sense="minimize"):
        """Three cases, two large. This solver costs 105, 104, 100, the yardstick 100; runs belong to the other one."""
        self.panel["sense"] = sense
        self.panel.update(solver_sha256="a" * 64, instead=dict(solver="first solver", solver_sha256="b" * 64))
        self.panel["cases"] = []
        for i, (cost, run) in enumerate(zip((105, 104, 100), runs)):
            for log, objective in ((f"log{i}", cost), (f"other{i}", run)):
                events = [dict(event="runtime", first_s=0.2, last_s=30, search_s=50, search_stop_s=50,
                               reason="budget", objective=objective),
                          dict(event="child_exit", floor_only=False, code=0, remaining_pids=[])]
                (self.root / log).write_text("\n".join(map(json.dumps, events)))
            self.panel["cases"].append(dict(
                self.row, case=f"case{i}", log=f"log{i}", cost=cost, yardstick_cost=100, large=i < 2, tight=i == 0,
                instead=dict(checked=run is not None, cost=run, elapsed_s=12.5, log=f"other{i}")))
        return assess(self.panel, self.root)

    def test_loss_to_the_yardstick_is_a_warning_when_the_packed_solver_is_worse(self):
        result = self.instead(150, 140, 100)
        self.assertTrue(result["ok"], result)
        self.assertEqual([w.split(":")[0] for w in result["warnings"]], ["case0", "case1"])
        self.assertTrue(result["instead"]["clearly_beaten"])
        self.assertAlmostEqual(result["instead"]["mean_large_ratio"], (150 / 105 + 140 / 104) / 2)
        del self.panel["instead"]  # the rule without this evidence is unchanged
        self.assertEqual(len(assess(self.panel, self.root)["issues"]), 2)

    def test_no_answer_of_the_packed_solver(self):
        result = self.instead(None, 140, 100)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["instead"]["without_answer"], ["case0"])
        # Without any answer on a large case the runs of the other solver are not trusted.
        self.assertFalse(self.instead(None, None, 100)["ok"])

    def test_not_clearly_better_than_the_packed_solver(self):
        for runs in ((106, 105, 100), (102, 200, 100)):  # 1% better on average, a loss of 3% on one large case
            result = self.instead(*runs)
            self.assertFalse(result["ok"], runs)
            self.assertEqual(result["warnings"], [])
            self.assertIn("yardstick tolerance", result["issues"][0])
        self.assertTrue(self.instead(150, 140, 90)["ok"])  # a loss on a small case is only listed
        # The mean has to pass the tolerance, not to reach it.
        result = self.instead(150, 140, 100)
        mean = result["instead"]["mean_large_ratio"]
        self.assertFalse(assess(self.panel, self.root, mean - 1)["instead"]["clearly_beaten"])
        self.assertTrue(assess(self.panel, self.root, mean - 1.001)["instead"]["clearly_beaten"])

    def test_the_other_evidence_still_counts(self):
        self.instead(150, 140, 100)
        for k, v in (("checked", False), ("yardstick_checked", False), ("elapsed_s", 60)):
            cases = [dict(self.panel["cases"][0], **{k: v}), *self.panel["cases"][1:]]
            self.assertFalse(assess(dict(self.panel, cases=cases), self.root)["ok"], k)
        self.assertFalse(assess(dict(self.panel, cases=[dict(c, tight=False) for c in self.panel["cases"]]), self.root)["ok"])
        # No answer on one case is not made up for by better costs on the others, whether the other solver has one or not.
        for run in (150, None):
            self.instead(run, 140, 100)
            cases = [dict(self.panel["cases"][0], checked=False), *self.panel["cases"][1:]]
            result = assess(dict(self.panel, cases=cases), self.root)
            self.assertFalse(result["instead"]["clearly_beaten"])
            self.assertEqual(result["warnings"], [])
            self.assertTrue(any(i.startswith("case1: ratio") for i in result["issues"]))

    def test_maximize(self):
        self.assertFalse(self.instead(150, 140, 100, sense="maximize")["instead"]["clearly_beaten"])
        self.assertTrue(self.instead(80, 70, 100, sense="maximize")["instead"]["clearly_beaten"])

    def test_bad_evidence_of_the_packed_solver(self):
        self.instead(150, 140, 100)
        first, rest = self.panel["cases"][0], self.panel["cases"][1:]
        good = first["instead"]
        for bad in (None, {**good, "checked": 1}, {**good, "cost": None}, {**good, "elapsed_s": 0},
                    {**good, "log": "../log"}, {k: v for k, v in good.items() if k != "log"}):
            with self.assertRaises(ValueError, msg=bad):
                assess(dict(self.panel, cases=[dict(first, instead=bad), *rest]), self.root)
        for other in ("first", {}, dict(solver=" ", solver_sha256="b" * 64), dict(solver="x", solver_sha256="b"),
                      dict(solver="itself", solver_sha256="a" * 64)):
            with self.assertRaises(ValueError, msg=other):
                assess(dict(self.panel, instead=other), self.root)
        wrong = dict(self.panel, cases=[dict(first, instead={**good, "cost": 151}), *rest])
        self.assertIn("logged objective", " ".join(assess(wrong, self.root)["issues"]))
        taken = [dict(rest[0], case="case0 (instead)"), rest[1]]
        with self.assertRaisesRegex(ValueError, "rename this case"):
            assess(dict(self.panel, cases=[first, *taken]), self.root)
        for run in (150, None):
            self.instead(run, 140, 100)
            logs = {}
            assess(self.panel, self.root, log_hashes=logs)
            self.assertEqual(len(logs), 6)
            self.assertEqual(logs["case0 (instead)"], digest((self.root / "other0").read_bytes()))

    def test_order_of_issues_without_the_other_solver(self):
        self.row["yardstick_cost"] = 97
        self.panel["cases"] = [dict(self.row, case="unchecked", checked=False), self.row]
        self.assertEqual([i.split(":")[0] for i in assess(self.panel, self.root)["issues"]], ["unchecked", "stress"])


if __name__ == "__main__":
    unittest.main()
