"""Check routing and profile overrides without calling model services."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "framework"))
from discovery import Session, read, verify
from discovery_profiles import resolve
from test_discovery import ADAPTER, failure_config


class ProfileTests(unittest.TestCase):
    def test_named_profiles_and_isolation(self):
        profiles = read(ROOT / "examples/discovery_profiles.json")
        cfg = {"cpus": 2, "problem": {"slug": "test"}, "review_command": ["ask"],
               "implement_command": ["build"]}
        travel = resolve(cfg, profiles, "travel")
        self.assertEqual((travel["host_cpus"], travel["discovery_effort"]), (8, "xhigh"))
        self.assertEqual(travel["implementation_model"], "gpt-6.2-sol")
        home = resolve(cfg, profiles, "home16")
        self.assertEqual((home["host_cpus"], home["cpus"]), (16, 2))
        self.assertEqual(home["roles"]["skeptic"]["command"][-1], "claude")
        self.assertEqual(home["implement_command"][-1], "codex")
        self.assertEqual(cfg["review_command"], ["ask"])
        for bad in ({"gate": {}}, {"roles": {"typo": {}}}, {"bad": 7}):
            with self.assertRaises(ValueError):
                resolve(cfg, {"bad": bad}, "bad")

    def test_split_dispatch_and_replay(self):
        script = """import json,sys
p = json.load(sys.stdin)
assert p['role'] != 'problem' or 'incumbent' not in p
print(json.dumps({'ideas': [],'finding': sys.argv[1] + '/' + p['model'] + '/' + p['reasoning_effort']}))
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "base.py"
            base.write_text("pass")
            adapter = root / "adapter.py"
            adapter.write_text(ADAPTER)
            cfg = dict(base=str(base), problem={"slug":"x"}, patience=1,
                       review_command=[sys.executable, "-c", script, "main"],
                       evaluate_command=[sys.executable, "-B", str(adapter), "evaluate",
                                         "normal", str(root)],
                       roles={"skeptic":dict(command=[sys.executable, "-c", script, "peer"],
                                             model="alternate", reasoning_effort="high")},
                       **failure_config(root))
            result = Session(root / "work").run(cfg)
            reports = read(root / "work/r1-reviews.json")
            self.assertEqual(reports["problem"]["finding"], "main/gpt-6.3-astra/xhigh")
            self.assertEqual(reports["skeptic"]["finding"], "peer/alternate/high")
            self.assertEqual(result, verify(root / "work"))


if __name__ == "__main__":
    unittest.main()
