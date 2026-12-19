"""Raw runtime summaries plus private stress evidence."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))

from first_upload import assess
from phase_trace import publication_progress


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


if __name__ == "__main__":
    unittest.main()
