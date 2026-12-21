"""Exercise scheduling experiment ideas through the offline race draft."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "framework"), str(ROOT / "examples")]

sys.path.insert(0, str(ROOT / "examples/scheduling_replay"))
import ast

from audit import backend_template, check_row
import capabilities
import flow
import race_requests
from scheduling_advice import SHIFT_STATEMENT, STATEMENTS, TICKETS, synthetic_request
from scheduling_hypotheses import hypotheses
from scheduling_strategies import SECOND_PROCESS


SOURCE = """def floor(instance):
    return {'objective_value': 0}

def improve(instance, start, deadline, publish):
    pass
"""
PROOF = dict(witnesses=2, families=['one', 'two'], min_gain=0.1, decision_sha256='a' * 64)


class SchedulingHypothesesTests(unittest.TestCase):
    def test_all_tickets_in_offline_races(self):
        for model, (_, external) in TICKETS.items():
            with self.subTest(model=model), tempfile.TemporaryDirectory() as scratch:
                root = Path(scratch)
                slug = model.replace("-", "_")
                inputs = root / "inputs" / slug
                inputs.mkdir(parents=True)
                statement = SHIFT_STATEMENT if model == "shift-roster" else STATEMENTS[model][0]
                flow.save(inputs / "task.json", dict(
                    slug=slug, statement=statement, objective="minimize", seconds=60,
                    instances=["tiny.json"], checker="checker.py",
                ))
                flow.save(inputs / "tiny.json", {})
                (inputs / "checker.py").write_text("pass\n")
                previous = root / "previous.py"
                previous.write_text(SOURCE)
                packages = synthetic_request(model, external, [60], external[1])["packages"]
                screen = root / "screen"

                before = root / "before"
                with patch('discovery.verify_screen', return_value=PROOF):
                    race_requests.draft(root, slug, previous, {"control": "Use the current strategy."},
                                        packages, before, screen=screen)
                control_path = before / "control" / "request.json"
                control_bytes = control_path.read_bytes()
                control = flow.read(control_path)
                self.assertEqual(hypotheses(control, workers=2), {})
                ideas = hypotheses(control, workers=2, historical_control=True)
                name = f"{model}-second-process"
                self.assertEqual(list(ideas), [name])
                _, _, solver, scope = SECOND_PROCESS[model]
                self.assertIn(solver, ideas[name])
                self.assertIn(scope, ideas[name])
                self.assertIn("only if", ideas[name])
                self.assertEqual(hypotheses(control, workers=1), {})
                ideas_path = root / "ideas.json"
                flow.save(ideas_path, ideas)
                after = root / "after"
                with patch('discovery.verify_screen', return_value=PROOF):
                    ids = race_requests.draft(root, slug, previous, flow.read(ideas_path), packages,
                                              after, screen=screen)
                result = flow.read(after / name / "request.json")
                self.assertEqual(result["request_id"], ids[name])
                self.assertEqual(result["packages"], control["packages"])
                new_message = json.loads(result["messages"][1]["content"])
                old_message = json.loads(control["messages"][1]["content"])
                self.assertEqual(new_message["api_guides"], old_message["api_guides"])
                self.assertEqual(new_message["hypothesis"], ideas[name])
                self.assertIn("Follow the worker policy", new_message["experiment"])
                self.assertEqual(control_path.read_bytes(), control_bytes)

    def test_guard_is_opt_in_and_preserves_eligibility(self):
        for model, (_, external) in TICKETS.items():
            pin = external[1]
            request = synthetic_request(model, external, [60], pin)
            before = flow.digest(request)
            normal = hypotheses(request, workers=2)
            guarded = hypotheses(request, workers=2, runtime_guard=True)
            self.assertEqual(normal.keys(), guarded.keys())
            name = f"{model}-second-process"
            self.assertTrue(guarded[name].startswith(normal[name]))
            self.assertNotIn("30 seconds", normal[name])
            self.assertIn("30 seconds", guarded[name])
            self.assertIn("stderr", guarded[name])
            self.assertIn("monotonic timestamps", guarded[name])
            self.assertIn("floor(instance)", guarded[name])
            self.assertIn("Do not relaunch __file__", guarded[name])
            self.assertFalse(hypotheses(request, workers=1, runtime_guard=True))
            self.assertEqual(flow.digest(request), before)
            short = synthetic_request(model, external, [60, 10], pin)
            self.assertFalse(hypotheses(short, workers=2, runtime_guard=True))

    def test_audit_rejects_a_masked_worker_failure(self):
        lines = [
            '{"event":"published","objective":12}',
            'solver arm=native event=started pid=11 ppid=10',
            'solver arm=cp_sat event=started pid=12 ppid=10',
            "solver arm=native event=result status='feasible' objective=12 checked=True",
            "solver arm=cp_sat event=result status='OPTIMAL' objective=8 checked=True",
            '{"event":"published","objective":8}',
            '{"event":"child_exit","code":0,"remaining_pids":[],"published":true}',
        ]
        row = dict(independent_checker=True, elapsed_s=0.8, phase="full",
                   limit=60, log="\n".join(lines), objective=8)
        self.assertEqual(len(check_row(row, "cp_sat", True, 12)), 2)
        for old, new in (("pid=12", "pid=11"), ("checked=True", "checked=False"),
                         ("objective=8", "objective=7"), ("result", "failed"),
                         ('"remaining_pids":[]', '"remaining_pids":[12]')):
            with self.subTest(new=new), self.assertRaises(ValueError):
                check_row(dict(row, log=row["log"].replace(old, new)), "cp_sat", True, 12)
        with self.assertRaises(ValueError):
            check_row(dict(row, limit=10), "cp_sat", True, 12)
        with self.assertRaises(ValueError):
            check_row(dict(row, log="\n".join([lines[0], lines[1], lines[3], lines[-1]]),
                           objective=12), "cp_sat", True, 12)

    def test_worker_template_passes_source_review_per_backend(self):
        template = (ROOT / "examples/scheduling_replay/worker.py").read_text()
        with self.assertRaisesRegex(ValueError, "separate Python processes"):
            capabilities.check_solver(ast.parse(template))
        for backend, kept, dropped in (("cp_sat", "ortools", "highspy"), ("highs", "highspy", "ortools")):
            with self.subTest(backend=backend):
                expanded = backend_template(template, backend)
                capabilities.check_solver(ast.parse(expanded))
                self.assertIn(f"import {kept}" if kept == "highspy" else f"from {kept}", expanded)
                self.assertNotIn(dropped, expanded)
                self.assertIn('raise RuntimeError(f"unknown external backend', expanded)
        with self.assertRaises(ValueError):
            backend_template(template, "native")

    def test_unsupported_requests(self):
        for model, (_, external) in TICKETS.items():
            pin = external[1]
            cases = [
                ([10], pin), ([10, 60], pin), ([60], None), ([60], "0.0.1"),
                ([60], pin, "floor"),
            ]
            for case in cases:
                with self.subTest(model=model, case=case):
                    self.assertEqual(hypotheses(synthetic_request(model, external, *case), workers=2), {})
        request = synthetic_request("baggage", TICKETS["baggage"][1], [60], "9.15.6755")
        context = json.loads(request["messages"][1]["content"])
        context.pop("api_guides")
        request["messages"][1]["content"] = json.dumps(context)
        self.assertEqual(hypotheses(request, workers=2), {})


if __name__ == "__main__":
    unittest.main()
