"""Use two synthetic chat replies to exercise a pinned solver under the supervisor."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "framework"))
import auto
import flow
from round import save

FLOOR = '''def floor(instance):
    return {"selected": [], "objective_value": 0}
'''
CANDIDATE = FLOOR + '''
def improve(instance, start, deadline, publish):
    import time
    import lp_ip_craft as lp
    model = lp.SelectionModel(instance["profits"], sense="maximize", conflicts=instance["conflict_edges"])
    remaining = min(0.3, deadline - time.monotonic() - 0.1)
    if remaining > 0:
        result = lp.solve_selection(model, limits=lp.SelectionLimits(time_limit_seconds=remaining, max_work=5000))
        if result.status == "feasible":
            publish({"selected": list(result.selected_ids), "objective_value": result.objective})
'''
CHECKER = '''import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for name in ("instance_path", "solution_path", "result_path"):
    parser.add_argument("--" + name, type=Path)
args = parser.parse_args()
data = json.loads(args.instance_path.read_text())
answer = json.loads(args.solution_path.read_text())
ids = answer["selected"]
selected = set(ids)
ok = len(ids) == len(selected) and selected <= set(range(len(data["profits"])))
ok = ok and all(i not in selected or j not in selected for i, j in data["conflict_edges"])
value = sum(data["profits"][i] for i in selected) if ok else 0
args.result_path.write_text(json.dumps({"feasible": ok and answer["objective_value"] == value,
                                       "computed_objective_value": value}))
'''


class NativeReplay(unittest.TestCase):
    def test_pinned_improvement_survives_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "work"
            inputs = root / "inputs" / "subset"
            save(inputs / "task.json", dict(slug="subset", objective="maximize", instances=["x.json"],
                 statement="Find a maximum weight independent set on a graph with conflict edges.",
                 checker="checker.py", seconds=10, references={"x.json": 9}))
            save(inputs / "x.json", {"profits": [4, 7, 5], "conflict_edges": [[0, 1], [1, 2]]})
            (inputs / "checker.py").write_text(CHECKER)
            pins = [line.strip() for line in Path(os.getenv("CRAFT_REQUIREMENTS", HERE / "requirements-craft.txt")).read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith("#")]
            settings = auto.settings_for(root, pins, attempts=1)
            for candidate, source in enumerate((FLOOR + "\ndef improve(instance, start, deadline, publish): pass\n",
                                                CANDIDATE)):
                state = auto.batch(root, settings)["subset"]
                self.assertEqual(state["status"], "awaiting_reply", state)
                chat = flow.read(root / state["request"])
                ctx = json.loads(chat["messages"][1]["content"])
                guides = [g["id"] for g in ctx.get("api_guides", [])]
                self.assertEqual(guides, ["binary-selection"] if candidate else [])
                reply = root / "reply.py"
                reply.write_text(source)
                auto.record(root, settings, "subset", chat["request_id"], reply, "recorded-test")
            result = auto.batch(root, settings)["subset"]
            self.assertEqual(result.get("winner"), "candidate", result)
            bundle = Path(folder) / "bundle"
            auto.build(root, bundle)
            self.assertEqual(auto.verify(bundle)["status"], "verified")
            rows = flow.read(bundle / "replay/preflight.json")["problems"]["subset"]
            self.assertEqual([r["objective"] for r in rows], [9])
            self.assertTrue(rows[0]["independent_checker"])
            self.assertEqual((bundle / "frozen/generation/subset.py").read_text(), CANDIDATE)


if __name__ == "__main__":
    unittest.main()
