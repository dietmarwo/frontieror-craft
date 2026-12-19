"""Exercise testing-only probe rendering and independent public preflight."""
import ast
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))

import assemble
import deployment
import testing_probe as probe


SOLVER = """def floor(instance):
    return {"objective_value": instance["value"]}


def improve(instance, start, deadline, publish):
    return "exhausted"


def set_workers(solver):
    solver.parameters.num_search_workers = 2
    solver.parameters.num_workers = 2
"""
CHECKER = """import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for flag in ("instance", "solution", "result"):
    parser.add_argument(f"--{flag}_path", type=Path, required=True)
args = parser.parse_args()
value = json.loads(args.instance_path.read_text())["value"]
answer = json.loads(args.solution_path.read_text())
args.result_path.write_text(json.dumps({"feasible": answer["objective_value"] == value,
                                        "computed_objective_value": value}))
"""


def pip_report():
    return {"environment": {"implementation_name": "cpython", "sys_platform": "linux",
                            "platform_machine": "x86_64", "python_version": "3.14",
                            "python_full_version": "3.14.1"},
            "install": [{"metadata": {"name": "ortools", "version": "1.2.3", "license": "Apache-2.0"},
                         "download_info": {"url": "https://example.org/ortools.whl",
                                           "archive_info": {"hashes": {"sha256": "a" * 64}}},
                         "requested": True}]}


class TestingProbe(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.task = self.root / "inputs" / "tiny"
        self.task.mkdir(parents=True)
        self.algorithm = self.root / "algorithms" / "tiny" / "solve.py"
        self.algorithm.parent.mkdir(parents=True)
        source = self.root / "source.py"
        source.write_text(SOLVER)
        (self.task / "case.json").write_text('{"value": 7}')
        checker = self.task / "checker.py"
        checker.write_text(CHECKER)
        assemble.assemble(source, checker, self.algorithm)
        self.original = self.algorithm.read_bytes()

    def test_deployment_accepts_only_explicit_testing(self):
        for stage in (None, "qualification", "final", "practice"):
            with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, "testing stage"):
                probe.make_plan(stage, "tiny", 60, native_workers=2)
        plan = probe.make_plan("testing", "tiny", 60, native_workers=2)
        profile = deployment.probe_profile("testing", [plan])
        self.assertEqual(profile, {"tiny": plan})
        configuration_args = (pip_report(), "python-3.14", ["ortools==1.2.3"], "b" * 40)
        ordinary = deployment.profile(*configuration_args)
        self.assertNotIn(probe.FIELD, ordinary)
        recorded = deployment.profile(*configuration_args, stage="testing", testing_probes=[plan])
        deployment.validate(recorded, stage="testing")
        self.assertEqual(recorded[probe.FIELD], profile)
        for stage in (None, "qualification", "final"):
            deployment.validate(ordinary, stage=stage)
            with self.assertRaisesRegex(ValueError, "testing stage"):
                deployment.profile(*configuration_args, stage=stage, testing_probes=[plan])
            with self.assertRaisesRegex(ValueError, "testing stage"):
                deployment.validate(recorded, stage=stage)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            deployment.probe_profile("testing", [plan, plan])

    def test_invalid_timing_and_worker_settings(self):
        for fields in ({}, {"search_stop_gap_s": 3.25}, {"emergency_gap_s": 1.75},
                       {"search_stop_gap_s": 1.75, "emergency_gap_s": 1.75},
                       {"search_stop_gap_s": 1.75, "emergency_gap_s": 0.1},
                       {"search_stop_gap_s": 61, "emergency_gap_s": 1.75},
                       {"search_stop_gap_s": float("inf"), "emergency_gap_s": 1.75},
                       {"native_workers": True}, {"native_workers": 3}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                probe.make_plan("testing", "tiny", 60, **fields)
        plan = probe.make_plan("testing", "tiny", 60, native_workers=2)
        self.assertEqual(probe.render_wrapper(self.original, plan), self.original)
        changed = self.original.replace(b"parameters.num_workers = 2", b"parameters.num_workers = 1")
        with self.assertRaisesRegex(ValueError, "literal 2"):
            probe.render_wrapper(changed, plan)

    def test_rendering_keeps_payload_and_supports_legacy_schedule(self):
        def indented(code):
            return "".join("    " + line + "\n" for line in code.splitlines()).encode()

        old = self.original.replace(indented(probe._TARGET_SETUP), indented(probe._LEGACY_SETUP), 1)
        plan = probe.make_plan("testing", "tiny", 60, search_stop_gap_s=3.25, emergency_gap_s=1.75)
        for original in (self.original, old):
            candidate = probe.render_wrapper(original, plan)
            probe.verify_wrapper(original, candidate, plan)
            self.assertEqual(probe.wrapper_plan(candidate), plan)
            for field in ("_SOLVER_SOURCE", "_CHECKER_SOURCE"):
                original_line = probe._assignment(ast.parse(original), field).lineno - 1
                candidate_line = probe._assignment(ast.parse(candidate), field).lineno - 1
                self.assertEqual(original.splitlines()[original_line], candidate.splitlines()[candidate_line])
            with self.assertRaisesRegex(ValueError, "already contains"):
                probe.render_wrapper(candidate, plan)
            with self.assertRaisesRegex(ValueError, "differs"):
                probe.verify_wrapper(original, candidate + b"\n", plan)
        unknown = self.original.replace(b"soft, hard = elapsed_targets", b"soft, hard = unrelated_targets")
        with self.assertRaisesRegex(ValueError, "deadline setup"):
            probe.render_wrapper(unknown, plan)

    def test_runtime_and_unmatched_limit(self):
        plan = probe.make_plan("testing", "tiny", 2, search_stop_gap_s=0.75, emergency_gap_s=0.5)
        self.algorithm.write_bytes(probe.render_wrapper(self.original, plan))
        row = probe.case(self.root, "tiny", "case.json", 2, "checker.py", probe=plan, original=self.original)
        self.assertTrue(row["independent_checker"])
        self.assertTrue(row["runtime"]["safe"])
        self.assertEqual(row["runtime"]["soft_s"], 1.25)
        self.assertEqual(row["runtime"]["hard_s"], 1.5)
        self.assertEqual(row["objective"], 7)
        default = probe.case(self.root, "tiny", "case.json", 3, "checker.py", probe=plan, original=self.original)
        self.assertTrue(default["runtime"]["safe"])
        self.assertAlmostEqual(default["runtime"]["soft_s"], 2.025)
        self.assertAlmostEqual(default["runtime"]["hard_s"], 2.475)


if __name__ == "__main__":
    unittest.main()
