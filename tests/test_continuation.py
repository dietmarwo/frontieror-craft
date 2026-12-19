"""Boundary, roster and prompt regression tests on small public-shaped fixtures."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_qualification import (populate_qualification, retain_slugs, profile,
                                automation, flow, q)
import requests_auto
import round as workflow


class Continuation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "campaign"
        populate_qualification(self.root)
        self.slugs = sorted(d.name for d in (self.root / "inputs").iterdir())
        self.slug = self.slugs[0]
        self.base = self.root / "inputs" / self.slug
        self.task = flow.read(self.base / "task.json")

    def test_december_testing_has_its_own_exact_roster(self):
        with self.assertRaisesRegex(ValueError, "8 tasks"):
            q.prepare(self.root, profile(), "testing", 1, self.slugs)
        retain_slugs(self.root, self.slugs[:8])
        with self.assertRaisesRegex(ValueError, "10 tasks"):
            q.prepare(self.root, profile(), "qualification", 1, self.slugs[:8])
        rec = q.prepare(self.root, profile(), "testing", 1, self.slugs[:8])
        self.assertEqual(rec["tasks"], 8)
        self.assertEqual(q.progress(self.root)["stage"], "testing")

    def test_invalid_profile_rejected_at_intake(self):
        flow.save(self.base / "task.json", dict(self.task, timing_profile="experimental"))
        with self.assertRaisesRegex(ValueError, "timing profile"):
            automation.read_problem(self.root, self.slug)

    def test_size_trigger(self):
        self.assertEqual(flow.LARGE_SHORT_BYTES, 380_000_000)
        size = max((self.base / n).stat().st_size for n in self.task["instances"])
        with patch.object(flow, "LARGE_SHORT_BYTES", size + 1):
            self.assertIsNone(flow.large_short_input(self.base, self.task))
        with patch.object(flow, "LARGE_SHORT_BYTES", size):
            self.assertEqual(flow.large_short_input(self.base, self.task), size)
            self.assertIsNone(flow.large_short_input(self.base, dict(self.task, seconds=60, limits={})))
            d, task, checker, instances, sources = automation.describe(self.root, self.slug, [])
            self.assertFalse(sources)
            self.assertIn("bounded-sample", workflow.training_request(self.root, self.slug, "floor")["messages"][0]["content"])
            for stage in ("floor", "candidate"):
                task["timing_profile"] = "conservative_10s"
                r = requests_auto.build(task, checker, instances, d["profile"], d["portfolio"],
                                        [], d["files"], d["framework"], stage, 1, "pass")
                c = json.loads(r["messages"][1]["content"])
                self.assertEqual(c["large_short_input_bytes"], size)
                self.assertIn("bounded-sample", c["instruction"])
                if stage == "candidate":
                    self.assertEqual(c["worker_policy"]["latest_search_cutoff_from_start_s"], 5.6)


if __name__ == "__main__":
    unittest.main()
