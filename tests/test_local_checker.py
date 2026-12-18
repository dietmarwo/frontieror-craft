"""End-to-end checkerless intake and independent audit regression."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import auto
import choose
import flow
import local_checker
import qualification
import round as workflow
from round_replay import ALGORITHM, CHECKER
from test_qualification import profile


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

    @unittest.skipUnless(sys.platform == "linux", "Resource enforcement needs Linux /proc")
    def test_disagreement_retains_floor_and_replays(self):
        cases = self.work / "synthetic"
        workflow.save(cases / "toy" / "index.json", [{"file": "one.json", "time_limit_s": 10}])
        workflow.save(cases / "toy" / "one.json", {"value": 7})
        workflow.starter_intake(self.data, self.root, checkerless=True, synthetic=cases)
        config = profile()
        field = local_checker.RESOURCE_FIELD
        bound_resources = {**config[field], "memory_bytes": 96 * 1024**2}
        config[field] = bound_resources
        qualification.prepare(self.root, config, "final", 1, ["toy"], attempts=1)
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
        evidence = accepted["local_checker_audit"]
        resources = evidence[field]
        self.assertEqual(resources, bound_resources)
        self.assertTrue(local_checker.accepted(evidence, resources))
        for validator in evidence["validators"].values():
            self.assertEqual(validator["enforcement"], flow.VALIDATOR_ENFORCEMENT)
            self.assertGreater(validator["peak_group_rss_bytes"], 0)
        evidence["independent_objective"] = True
        with self.assertRaisesRegex(ValueError, "incomplete local audit evidence"):
            choose._review([accepted], {("floor", "one.json", 1)}, True, resources=resources)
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
        replay = flow.read(bundle / "replay" / "preflight.json")["problems"]["toy"]
        for row in replay:
            self.assertTrue(local_checker.accepted(row["local_checker_audit"], bound_resources))
        with zipfile.ZipFile(bundle / "replay" / "candidate.zip") as archive:
            self.assertEqual(archive.namelist(), ["toy/solve.py"])
            self.assertNotIn(b"checker agent", archive.read("toy/solve.py"))
            self.assertNotIn(CHECKER.encode(), archive.read("toy/solve.py"))
        (self.root_input / local_checker.CHECKER).write_text("# changed")
        self.assertEqual(json.loads(self.call("run", status=1))["toy"]["status"], "failed")


class ValidatorLimits(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux", "Resource enforcement needs Linux /proc")
    def test_resource_failures(self):
        # The cap limits address space per process, and CPython 3.13 starts
        # with about 37 MiB of it (3.12: about 15 MiB). Two processes of
        # 44 MiB each stay under the per-process cap but exceed it together.
        policy = {**local_checker.DEFAULT_RESOURCES, "memory_bytes": 96 * 1024**2,
                  "report_bytes": 1024, "timeout_s": 1}
        cases = [
            ("validator allocation failed under memory limit", "bytearray(192 * 1024**2)"),
            ("group memory limit exceeded",
             "import os, time; os.fork(); data = bytearray(44 * 1024**2); time.sleep(5)"),
            ("orphaned processes", "import os, time; child = os.fork(); child or time.sleep(20)"),
            ("validator file size limit exceeded", "f = open('report.json', 'wb', buffering=0); f.write(b'x' * 2048); f.write(b'x')"),
            ("timeout", "import time; time.sleep(20)"),
            # Diagnostics go through a pipe, so they are not capped by the report limit.
            ("completed", "import sys; sys.stderr.write('x' * 100_000)"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            for expected, program in cases:
                with self.subTest(expected=expected):
                    outcome = flow.run_validator(["-B", "-c", program], Path(directory), policy)
                    self.assertEqual(outcome["exit_reason"], expected, outcome)
                    self.assertTrue(outcome["cleanup_complete"])
            report = Path(directory) / "report.json"
            report.write_bytes(b" " * 1025)
            with self.assertRaisesRegex(ValueError, "oversized"):
                local_checker._read_report(report, 1024)
            report.unlink()
            os.mkfifo(report)
            with self.assertRaisesRegex(ValueError, "regular file"):
                local_checker._read_report(report, 1024)

    def test_unavailable_resource_enforcement(self):
        with patch.object(sys, "platform", "darwin"):
            result = flow.run_validator([], Path("."), local_checker.DEFAULT_RESOURCES)
        self.assertEqual(result["exit_reason"], "enforcement unavailable")
        self.assertEqual(result["enforcement"], "unavailable")

    def test_exact_numeric_evidence(self):
        compare = local_checker.comparison
        big = 2**53 + 1
        equal = compare(big, big, big)
        self.assertTrue(equal["matched"])
        self.assertEqual(set(equal["numeric_types"].values()), {"int"})
        self.assertEqual(set(equal["pairwise_differences"].values()), {"0"})
        self.assertFalse(compare(big, big - 1, big)["matched"])
        self.assertFalse(compare(big, float(big), big)["matched"])
        ulp = compare(1., 1. + 2.**-52, 1.)
        self.assertFalse(ulp["matched"])
        self.assertIn("-1/4503599627370496", ulp["pairwise_differences"].values())
        self.assertFalse(compare(0., 5.e-324, 0.)["matched"])
        self.assertTrue(compare(-0., 0, 0.)["matched"])
        for invalid in (True, None, float("nan"), float("inf"), "7"):
            self.assertFalse(compare(invalid, 7, 7)["matched"])


if __name__ == "__main__":
    unittest.main()
