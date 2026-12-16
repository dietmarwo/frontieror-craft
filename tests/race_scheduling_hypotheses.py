"""Exercise scheduling experiment ideas through the offline race draft."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "framework"), str(ROOT / "examples")]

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

                before = root / "before"
                race_requests.draft(root, slug, previous, {"control": "Use the current strategy."},
                                    packages, before)
                control_path = before / "control" / "request.json"
                control_bytes = control_path.read_bytes()
                control = flow.read(control_path)
                ideas = hypotheses(control, workers=2)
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
                ids = race_requests.draft(root, slug, previous, flow.read(ideas_path), packages, after)
                result = flow.read(after / name / "request.json")
                self.assertEqual(result["request_id"], ids[name])
                self.assertEqual(result["packages"], control["packages"])
                new_message = json.loads(result["messages"][1]["content"])
                old_message = json.loads(control["messages"][1]["content"])
                self.assertEqual(new_message["api_guides"], old_message["api_guides"])
                self.assertEqual(new_message["hypothesis"], ideas[name])
                self.assertEqual(control_path.read_bytes(), control_bytes)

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
