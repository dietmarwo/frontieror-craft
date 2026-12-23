"""Offline rehearsal adapter boundary and exact-agreement checks."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from rehearsal_adapter import evaluate


NATIVE = """\
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for name in ("instance_path", "solution_path", "result_path"):
    parser.add_argument("--" + name, type=Path, required=True)
args = parser.parse_args()
assert Path("weights.txt").read_text() == "5"
assert args.instance_path.name == "input.json"
assert args.solution_path.name == "answer.json"
report = {"feasible": True, "note": "original"}
"""

ADAPTER = """\
def recompute(instance, solution):
    assert "objective_value" not in solution
    return instance["weight"] * solution["amount"]
"""


class RehearsalAdapterTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        raw = self.work / "raw"
        raw.mkdir()
        self.checker = raw / "feasibility_check.py"
        self.checker.write_text(NATIVE + "args.result_path.write_text(json.dumps(report))\n")
        self.sidecar = raw / "weights.txt"
        self.sidecar.write_text("5")
        self.instance_schema = raw / "instance_schema.json"
        self.instance_schema.write_text("{}")
        self.solution_schema = raw / "solution_schema.json"
        self.solution_schema.write_text("{}")
        self.adapter = self.work / "independent.py"
        self.adapter.write_text(ADAPTER)
        self.instance = raw / "input.json"
        self.instance.write_text('{"weight": 5}')
        self.solution = self.work / "answer.json"
        self.solution.write_text('{"objective_value": 15, "amount": 3}')
        self.config = self.work / "config.json"
        self.report = self.work / "result.json"

    def config_value(self, **overrides):
        def pin(path, absolute=False):
            return {"path": str(path if absolute else path.relative_to(self.work)),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

        return dict({
            "checker": pin(self.checker, absolute=True),
            "adapter": pin(self.adapter),
            "instance_schema": pin(self.instance_schema),
            "solution_schema": pin(self.solution_schema),
            "sidecars": [pin(self.sidecar)],
        }, **overrides)

    def run_adapter(self, expected=1, **overrides):
        self.config.write_text(json.dumps(self.config_value(**overrides)))
        return self.evaluate(expected)

    def evaluate(self, expected):
        self.report.unlink(missing_ok=True)
        self.assertEqual(evaluate(self.config, self.instance, self.solution, self.report), expected)
        return json.loads(self.report.read_bytes())

    def assert_rejection(self, reason, **overrides):
        report = self.run_adapter(**overrides)
        self.assertIs(report["feasible"], False)
        self.assertEqual(report["reason"], reason)
        return report

    def set_native(self, script):
        self.checker.write_text(NATIVE + script + "\n")

    def statement_pin(self, body):
        path = self.work / "statement.py"
        path.write_text("def recompute(instance, solution):\n    " + body + "\n")
        return {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

    def test_statement_must_agree_even_when_native_accepts(self):
        pin = self.statement_pin("assert 'objective_value' not in solution\n    return solution['amount'] * 4")
        report = self.assert_rejection("statement_objective_mismatch", statement_adapter=pin)
        self.assertTrue(report["native_report"]["feasible"])
        self.assertNotIn("computed_objective_value", report)
        self.assertEqual(report["objective_disagreement"]["primary"], 15)
        self.assertEqual(report["objective_disagreement"]["statement"], 12)
        self.assertEqual(report["objective_disagreement"]["statement_adapter_sha256"], pin["sha256"])

    def test_statement_agreement_and_drift(self):
        pin = self.statement_pin("return sum(instance['weight'] for _ in range(solution['amount']))")
        report = self.run_adapter(0, statement_adapter=pin)
        self.assertEqual(report["statement_check"], {"sha256": pin["sha256"], "objective": 15})
        (self.work / pin["path"]).write_text("pass")
        self.assert_rejection("statement_adapter_pin_mismatch", statement_adapter=pin)
        self.assert_rejection("invalid_config", statement_adapter=self.config_value()["adapter"])

    def test_statement_may_add_floats_in_another_order(self):
        instance = {"weight": 5, "values": [round(0.1 * k * k + 0.37, 2) for k in range(1000)]}
        self.instance.write_text(json.dumps(instance))
        self.adapter.write_text("def recompute(instance, solution):\n    total = 0.0\n"
                                "    for v in instance['values']: total += v * 0.1\n    return total\n")
        forward = backward = 0.0
        for v in instance["values"]:
            forward += v * 0.1
        for v in reversed(instance["values"]):
            backward += v * 0.1
        self.assertNotEqual(forward, backward)
        self.solution.write_text(json.dumps({"objective_value": forward, "amount": 3}))
        loop = "total = 0.0\n    for v in reversed(instance['values']): total += v * 0.1\n    return total"
        pin = self.statement_pin(loop)
        report = self.run_adapter(0, statement_adapter=pin)
        self.assertEqual(report["computed_objective_value"], forward)
        self.assertEqual(report["statement_check"], {"sha256": pin["sha256"], "objective": backward})
        # A small difference in the definition stays visible.
        pin = self.statement_pin(loop + " * (1 + 1e-10)")
        self.assert_rejection("statement_objective_mismatch", statement_adapter=pin)
        # The claim itself still needs the exact value.
        self.solution.write_text(json.dumps({"objective_value": backward, "amount": 3}))
        self.assert_rejection("independent_objective_mismatch")

    def test_integers_need_exact_agreement(self):
        self.solution.write_text('{"objective_value": 5000000000000, "amount": 1000000000000}')
        pin = self.statement_pin("return instance['weight'] * solution['amount'] + 1")
        report = self.assert_rejection("statement_objective_mismatch", statement_adapter=pin)
        self.assertEqual(report["objective_disagreement"]["statement"], 5000000000001)

    def test_statement_values_near_zero_and_beyond_floats(self):
        self.adapter.write_text("def recompute(instance, solution): return 0.0")
        self.solution.write_text('{"objective_value": 0, "amount": 3}')
        self.run_adapter(0, statement_adapter=self.statement_pin("return -1e-10"))
        self.assert_rejection("statement_objective_mismatch", statement_adapter=self.statement_pin("return 1e-8"))
        for value in ("10 ** 400", "10 ** 5000"):
            report = self.run_adapter(statement_adapter=self.statement_pin(f"return {value}"))
            self.assertIs(report["feasible"], False)
            self.assertIn(report["reason"], ("statement_objective_mismatch", "statement_recomputation_failed"))
        for value in ("10 ** 400", "10 ** 5000"):
            self.adapter.write_text(f"def recompute(instance, solution): return {value}")
            for extra in ({}, {"statement_adapter": self.statement_pin("return 1.0")}):
                report = self.run_adapter(**extra)
                self.assertIs(report["feasible"], False)
                self.assertNotIn("objective_disagreement", report)

    def test_equal_huge_claim_against_a_float_of_the_statement(self):
        self.adapter.write_text("def recompute(instance, solution): return 10 ** 400")
        self.solution.write_text(json.dumps({"objective_value": 10 ** 400, "amount": 3}))
        report = self.assert_rejection("statement_objective_mismatch", statement_adapter=self.statement_pin("return 1.0"))
        self.assertEqual(report["objective_disagreement"]["statement"], 1.0)

    def test_claim_of_the_statement_shows_both_definitions(self):
        self.solution.write_text('{"objective_value": 12, "amount": 3}')
        report = self.assert_rejection("independent_objective_mismatch",
                                       statement_adapter=self.statement_pin("return solution['amount'] * 4"))
        self.assertEqual([report["objective_disagreement"][key] for key in ("primary", "statement")], [15, 12])
        report = self.assert_rejection("independent_objective_mismatch",
                                       statement_adapter=self.statement_pin("return solution['amount'] * 5"))
        self.assertEqual(report["statement_check"]["objective"], 15)
        self.assertNotIn("objective_disagreement", report)
        report = self.assert_rejection("independent_objective_mismatch",
                                       statement_adapter=self.statement_pin("raise RuntimeError"))
        self.assertEqual(report["statement_error"], "statement_recomputation_failed")
        report = self.assert_rejection("independent_objective_mismatch")
        self.assertEqual(set(report), {"feasible", "reason", "rehearsal_only", "native_report"})

    def test_statement_cannot_read_the_first_result(self):
        pin = self.statement_pin("import sys, pathlib\n    folder = pathlib.Path(sys.argv[-1]).parent\n"
                                 "    assert not list(folder.glob('adapter*'))\n    return solution['amount'] * 5")
        self.run_adapter(0, statement_adapter=pin)

    def test_unusable_statement_cannot_be_ignored(self):
        for body in ("return True", "return float('nan')", "raise RuntimeError"):
            self.assert_rejection("statement_recomputation_failed", statement_adapter=self.statement_pin(body))

    def test_feasibility_only_and_absolute_original_checker_cwd(self):
        report = self.run_adapter(0)
        self.assertIs(report["feasible"], True)
        self.assertEqual(report["computed_objective_value"], 15)
        self.assertEqual(report["checked_sha256"], {
            "instance": hashlib.sha256(self.instance.read_bytes()).hexdigest(),
            "solution": hashlib.sha256(self.solution.read_bytes()).hexdigest(),
        })
        self.assertEqual(report["native_report"], {"feasible": True, "note": "original"})
        self.assertIs(report["rehearsal_only"], True)

    def test_native_rejection_passes_through_without_adapter(self):
        self.adapter.write_text("raise AssertionError('unused adapter')")
        self.set_native('args.result_path.write_text(json.dumps({"feasible": False, "note": "uncovered"}))')
        self.assertEqual(self.run_adapter(), {"feasible": False, "note": "uncovered"})

    def test_exact_independent_and_native_agreement(self):
        for objective in ("15.0", "15.000000000000002", "True", "None"):
            with self.subTest(objective=objective):
                self.set_native(f'report["computed_objective_value"] = {objective}\n'
                                'args.result_path.write_text(json.dumps(report))')
                if objective == "15.0":
                    self.assertEqual(self.run_adapter(0)["computed_objective_value"], 15)
                else:
                    self.assert_rejection("checker_objective_mismatch")
        self.instance.write_text('{"weight": 9007199254740993}')
        self.solution.write_text('{"objective_value": 9007199254740993, "amount": 1}')
        self.set_native('report["computed_objective_value"] = float(9007199254740993)\n'
                        'args.result_path.write_text(json.dumps(report))')
        self.assert_rejection("checker_objective_mismatch")
        self.adapter.write_text("def recompute(instance, solution): return float(instance['weight'])")
        self.assert_rejection("independent_objective_mismatch")

    def test_lossy_decimal_objectives(self):
        for token in ("15.00", "150e-1"):
            self.solution.write_text('{"objective_value": ' + token + ', "amount": 3}')
            self.assertTrue(self.run_adapter(0)["feasible"])
        self.solution.write_text('{"objective_value":15.0000000000000000001,"amount":3}')
        self.assert_rejection("invalid_input_json")
        self.solution.write_text('{"objective_value":15,"amount":3}')
        self.set_native("""args.result_path.write_text(
            '{"feasible":true,"computed_objective_value":15.0000000000000000001}')""")
        self.assert_rejection("invalid_checker_report")

    def test_invalid_claim_and_adapter_return(self):
        for objective in ("true", "null", '"15"'):
            with self.subTest(objective=objective):
                self.solution.write_text('{"objective_value": ' + objective + ', "amount": 3}')
                self.assert_rejection("invalid_claim")
        self.solution.write_text('{"objective_value": 15, "amount": 3}')
        for value in ("True", "float('nan')", "float('inf')", "'15'"):
            with self.subTest(value=value):
                self.adapter.write_text(f"def recompute(instance, solution): return {value}")
                self.assert_rejection("invalid_independent_objective")
        self.adapter.write_text("def recompute(instance, solution): raise RuntimeError()")
        self.assert_rejection("recomputation_failed")

    def test_invalid_json_at_all_external_boundaries(self):
        for raw in ('{"amount":3,"objective_value":15,"objective_value":15}',
                    '{"amount":3,"objective_value":NaN}',
                    '{"amount":3,"objective_value":Infinity}',
                    '{"amount":3,"objective_value":1e999}',
                    '[]'):
            with self.subTest(raw=raw):
                self.solution.write_text(raw)
                self.assert_rejection("invalid_input_json")
        self.solution.write_text('{"objective_value": 15, "amount": 3}')
        self.instance.write_text('{"weight": 5, "extra":{"x":0,"x":1}}')
        self.assert_rejection("invalid_input_json")
        self.instance.write_text('{"weight": 5}')
        for raw in ('{"feasible":false,"feasible":true}', '{"feasible":1}',
                    '{"feasible":true,"computed_objective_value":NaN}', '{"feasible":true',
                    '{"feasible":true,"computed_objective_value":1e999}'):
            with self.subTest(raw=raw):
                self.set_native(f"args.result_path.write_text({raw!r})")
                self.assert_rejection("invalid_checker_report")

    def test_failed_native_process_cannot_accept(self):
        self.set_native("args.result_path.write_text(json.dumps(report))\nraise SystemExit(5)")
        self.assert_rejection("checker_failed")

    def test_timeouts(self):
        self.adapter.write_text("import time\ntime.sleep(5)\n" + ADAPTER)
        self.assert_rejection("adapter_timeout", timeout_seconds=0.3)
        self.set_native("import time\ntime.sleep(5)")
        self.assert_rejection("checker_timeout", timeout_seconds=0.3)

    def test_pin_drift_and_required_schemas(self):
        for name in ("checker", "adapter", "instance_schema", "solution_schema", "sidecars"):
            with self.subTest(name=name):
                config = self.config_value()
                pin = config[name][0] if name == "sidecars" else config[name]
                pin["sha256"] = "0" * 64
                self.config.write_text(json.dumps(config))
                expected = name if name != "sidecars" else "sidecar_0"
                self.assertEqual(self.evaluate(1)["reason"], f"{expected}_pin_mismatch")
        for name in ("instance_schema", "solution_schema"):
            config = self.config_value()
            del config[name]
            self.config.write_text(json.dumps(config))
            self.assertEqual(self.evaluate(1)["reason"], "invalid_config")
        self.config.write_text('{"checker":{},"checker":{}}')
        self.assertEqual(self.evaluate(1)["reason"], "invalid_config")
        self.set_native('Path("weights.txt").write_text("6")\n'
                        'args.result_path.write_text(json.dumps(report))')
        self.assert_rejection("sidecar_0_pin_mismatch")

    def test_copied_inputs_and_fresh_output(self):
        proposed = self.instance.read_bytes()
        self.set_native('args.instance_path.chmod(0o644)\n'
                        'args.instance_path.write_text("{}")\n'
                        'args.result_path.write_text(json.dumps(report))')
        self.assert_rejection("instance_pin_mismatch")
        self.assertEqual(self.instance.read_bytes(), proposed)
        self.assertEqual(evaluate(self.config, self.instance, self.solution, self.instance), 2)
        self.assertEqual(self.instance.read_bytes(), proposed)
        self.report.unlink()
        self.report.symlink_to(self.work / "missing")
        self.assertEqual(evaluate(self.config, self.instance, self.solution, self.report), 2)
        self.assertTrue(self.report.is_symlink())

    def test_unpinned_checker_modules_cannot_shadow_imports(self):
        marker = self.work / "imported"
        for name in ("json.py", "json.pyc", "json/__init__.py"):
            with self.subTest(name=name):
                shadow = self.checker.parent / name
                shadow.parent.mkdir(exist_ok=True)
                shadow.write_text(f"open({str(marker)!r}, 'w').close()\n")
                self.assert_rejection("unpinned_checker_module")
                self.assertFalse(marker.exists())
                shadow.unlink()
                if shadow.parent != self.checker.parent:
                    shadow.parent.rmdir()
        helper = self.checker.parent / "helper.py"
        helper.write_text("WEIGHT = 5\n")
        self.assert_rejection("unpinned_checker_module")
        config = self.config_value()
        config["sidecars"].append({"path": str(helper.relative_to(self.work)),
                                   "sha256": hashlib.sha256(helper.read_bytes()).hexdigest()})
        self.config.write_text(json.dumps(config))
        self.assertIs(self.evaluate(0)["feasible"], True)

    def test_cli(self):
        self.config.write_text(json.dumps(self.config_value()))
        command = [sys.executable, "-B", "-m", "framework.rehearsal_adapter",
                   self.config, self.instance, self.solution, self.report]
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1], check=False)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.report.read_bytes())["computed_objective_value"], 15)


if __name__ == "__main__":
    unittest.main()
