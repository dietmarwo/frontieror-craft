import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Demo(unittest.TestCase):
    def test_demo_and_plan(self):
        with tempfile.TemporaryDirectory() as work:
            sample = Path(work) / "sample"
            output = Path(work) / "plan.json"
            command = [sys.executable, "-B", "examples/offline_demo.py", str(sample)]
            report = json.loads(subprocess.check_output(command, cwd=ROOT))
            self.assertEqual(report["smallest_improving"]["cost"], 10)
            self.assertEqual(report["best"]["cost"], 9)
            self.assertEqual(report["evaluations"], 16)
            reports = json.loads((sample / "reports.json").read_bytes())
            self.assertEqual(len(reports), 48)
            command = [sys.executable, "-B", "framework/offline_search.py",
                       "examples/offline_pool.json", str(sample / "bank.json"), str(output)]
            summary = json.loads(subprocess.check_output(command, cwd=ROOT))
            self.assertEqual(summary["planned_elapsed_seconds"], 5040)
            self.assertEqual(summary["calls"], 480)
            before = output.read_bytes()
            self.assertEqual(set(reports), {x["input_sha256"] for x in json.loads(before)["bundles"]})
            result = subprocess.run(command, cwd=ROOT, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(output.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
