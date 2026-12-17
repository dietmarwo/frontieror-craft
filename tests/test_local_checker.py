"""End-to-end checkerless intake and independent audit regression."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import auto
import flow
import local_checker
import round as workflow
from round_replay import ALGORITHM, CHECKER


class LocalCheckerWorkflow(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.root = self.work / "round"
        self.data = self.work / "starter"
        self.root_input = self.root / "inputs" / "toy"
        workflow.save(self.data / "problems" / "toy" / "problem.json", {
            "slug": "toy", "description": "Return the supplied value",
            "objective": "maximize", "instance_schema": {"type": "object"},
            "solution_schema": {"type": "object"},
            "solution_json_schema": json.dumps({
                "type": "object", "properties": {"objective_value": {"type": "integer"}},
                "required": ["objective_value"], "additionalProperties": False,
            }),
        })

    def call(self, *args, status=0):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(auto.main(["--root", str(self.root), *map(str, args)]), status)
        return output.getvalue()

    def test_statement_only_and_strict_default(self):
        with self.assertRaises(OSError):
            workflow.starter_intake(self.data, self.work / "strict")
        workflow.starter_intake(self.data, self.root, checkerless=True)
        self.assertEqual(json.loads(self.call("run", status=2))["toy"]["status"], "awaiting_instances")
        self.assertNotIn("instances", json.loads(Path(json.loads(self.call(
            "checker-request", "toy"))["request"]).read_text())["messages"][1]["content"])

    def test_disagreement_retains_floor_and_replays(self):
        cases = self.work / "synthetic"
        workflow.save(cases / "toy" / "index.json", [{"file": "one.json", "time_limit_s": 10}])
        workflow.save(cases / "toy" / "one.json", {"value": 7})
        workflow.starter_intake(self.data, self.root, checkerless=True, synthetic=cases)
        self.assertEqual(json.loads(self.call("run", "--attempts", 1, status=2))["toy"]["status"],
                         "awaiting_checker")
        request = json.loads(self.call("checker-request", "toy"))
        checker = self.work / "checker.py"
        checker.write_text(CHECKER)
        self.call("checker-record", "toy", request["request_id"], checker, "--author", "checker agent")
        floor = self.work / "floor.py"
        floor.write_text(ALGORITHM)
        revision = self.work / "revision.py"
        revision.write_text(ALGORITHM.replace('instance["value"]', '(instance["value"] + 1)'))

        pending = json.loads(self.call("run", status=2))["toy"]
        self.assertNotIn("published checker", (self.root / pending["request"]).read_text())
        self.call("record", "toy", pending["request_id"], floor, "--model", "solver agent")
        pending = json.loads(self.call("run", status=2))["toy"]
        self.call("record", "toy", pending["request_id"], revision, "--model", "solver agent")
        self.assertEqual(json.loads(self.call("run"))["toy"]["winner"], "floor")
        accepted = flow.read(self.root / "automation/toy/floor-1/result.json")["tests"][0]
        self.assertEqual(accepted["local_checker_audit"]["accepted_answer"], {"objective_value": 7})
        self.assertEqual(accepted["instance_source"], "synthetic")
        rejected = flow.read(self.root / "automation/toy/candidate-1/result.json")["tests"][0]
        audit = rejected["local_checker_audit"]
        self.assertTrue(audit["schema_valid"])
        self.assertTrue(audit["solver_feasible"])
        self.assertFalse(audit["independent_feasible"])
        self.assertEqual(audit["independent_objective"], 7)
        self.assertEqual(audit["solver_objective"], 8)
        self.assertTrue(audit["discrepancies"])

        bundle = self.work / "bundle"
        self.call("build", bundle)
        with zipfile.ZipFile(bundle / "replay" / "candidate.zip") as archive:
            self.assertEqual(archive.namelist(), ["toy/solve.py"])
            self.assertNotIn(b"checker agent", archive.read("toy/solve.py"))
            self.assertNotIn(CHECKER.encode(), archive.read("toy/solve.py"))
        (self.root_input / local_checker.CHECKER).write_text("# changed")
        self.assertEqual(json.loads(self.call("run", status=1))["toy"]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
