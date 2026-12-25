"""Test-case requests: what the author sees, what a reply must satisfy, and the finished plan."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "framework"), str(ROOT / "examples")]
import independent_discovery_demo as demo
from discovery import digest, encode, read
import discovery_bank as bank
import discovery_study as study
from race_demo import BASELINE, CHECKER, STRONG, solver_source


# Orders on one machine. A long order competes with a chain of short ones.
MODULE = '''
import random

DESCRIPTORS = {
    "orders": {"path": ["orders"], "measure": "length"},
    "pay": {"path": ["orders", "*", 2], "measure": "mean"},
    "busy": {"path": ["orders", 0, 2], "other": ["orders", "*", 2], "measure": "ratio"},
}
SIZE = "orders"
KEEP = ["pay"]
TIGHT = {"feature": "busy", "min": 0.2, "max": None}
CHANGE = None
REASONS = "One long order blocks a chain, as in the example."


def generate(seed, scale, contrast):
    rng = random.Random(seed)
    n = rng.randint(5, 8) if scale == "medium" else rng.randint(12, 20)
    short = [[i, i + 1, rng.randint(2, 6)] for i in range(n)]
    return {"orders": [[0, n, sum(p for _, _, p in short) // 2], *short]}


def witness(seed, scale, contrast):
    orders = generate(seed, scale, contrast)["orders"]
    return {"accepted": [0], "objective_value": orders[0][2]}
'''


class BankTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.brief, _ = demo.fixtures(self.root / "inputs")
        self.brief["public"].update(checker=CHECKER, sources=["Journal of Orders, 1999"])
        self.brief["audit"] = {"secret": "PRIVATE-AUDIT"}
        self.work = self.root / "study"
        study.prepare(self.work, self.brief)
        replies = {role: demo.reply(role) for role in study.ROLES}
        replies["algorithm"]["finding"] = "PRIVATE-ALGORITHM"
        replies["adversarial"]["finding"] = "PRIVATE-REVIEW"
        self.replies = replies
        self.module = self.root / "reply.py"
        self.module.write_text(MODULE)

    def reviewed(self):
        study.collect(self.work, responses=self.replies)

    def methods(self):
        code = {"base": solver_source(BASELINE),
                "dp": solver_source(STRONG, "import sys\nfrom bisect import bisect_right\n")}
        for name, text in code.items():
            (self.root / (name + ".py")).write_text(text)
        path = self.root / "methods.json"
        path.write_bytes(encode([dict(method=name, solver=name + ".py", seeds=[1], cpus=1, budget=5, limit=5)
                                 for name in code]))
        return path

    def draw(self, text=None, **options):
        if text is not None:
            self.module.write_text(text)
        return bank.draw(self.module, self.brief["public"]["examples"], CHECKER.encode(), **{"seed": 7, **options})

    def test_request_is_public_complete_and_needs_the_reviews(self):
        with self.assertRaisesRegex(ValueError, "three reviews first"):
            bank.request(self.work, self.root / "early")
        self.reviewed()
        folder = self.root / "request"
        info = bank.request(self.work, folder)
        text = (folder / "request.md").read_text()
        self.assertEqual(info, {"request": str(folder.resolve() / "request.md"), "bytes": len(text.encode())})
        for part in (demo.STATEMENT, "Public source: Journal of Orders, 1999", "The example contains a lucrative long job.", "**vary-pay**",
                     "A long job displaces every shorter job.", CHECKER.strip(), "[[0, 3, 10]", str(folder.resolve()),
                     "Keep these proportions when you enlarge an example", "5. **Options that pay only together.**"):
            self.assertIn(part, text)
        self.assertNotIn("PRIVATE", text)
        self.assertNotIn("{{", text)
        self.assertEqual({p.name for p in folder.iterdir()}, {"request.md", "example-1.json", "checker.py"})
        self.assertEqual(read(folder / "example-1.json"), self.brief["public"]["examples"][0])
        report = bank.check(folder, self.module)
        self.assertEqual((report["accepted"], report["without_witness"]), (True, []))
        self.assertEqual(len(report["cases"]), 2 + bank.FRESH + bank.FRESH_LARGE)

    def test_long_examples_are_shortened_in_the_text_only(self):
        long = {"orders": [[i, i + 1, 3] for i in range(4000)]}
        self.brief["public"]["examples"].append(long)
        work = self.root / "long"
        study.prepare(work, self.brief)
        study.collect(work, responses=self.replies)
        bank.request(work, self.root / "long-request")
        text = (self.root / "long-request" / "request.md").read_text()
        self.assertIn("4000 entries in total", text)
        self.assertLess(len(text), 25_000)
        self.assertEqual(read(self.root / "long-request" / "example-2.json"), long)
        with self.assertRaisesRegex(ValueError, "smaller than a public example"):
            bank.check(self.root / "long-request", self.module)
        maps = bank._shorten({"cost": {str(i): i for i in range(1500)}, "capacity": 9})
        self.assertEqual(maps, {"cost": {"0": 0, "1": 1, "2": 2, "3": 3, "...": "1500 entries in total"}, "capacity": 9})

    def test_build_writes_nothing_that_freeze_would_refuse(self):
        self.reviewed()
        out, methods = self.root / "bank", self.methods()
        rows = read(methods)
        twin = self.root / "twin.json"
        twin.write_bytes(encode(self.brief["public"]["examples"][0]))
        for change, controls, error, message in (
                (rows[1:], (), ValueError, "one base start"), ([{"method": "base", "solver": "base.py"}], (), ValueError, "fields"),
                ([rows[0], rows[1] | {"solver": "missing.py"}], (), OSError, "missing.py"),
                (rows, [twin], ValueError, "duplicate digest")):
            methods.write_bytes(encode(change))
            with self.subTest(message), self.assertRaisesRegex(error, message):
                bank.build(self.work, self.module, out, methods, seed=7, controls=controls, sense="maximize")
            self.assertFalse(out.exists())
            self.assertEqual(list(self.root.glob(".bank-*")), [])
        methods.write_bytes(encode(rows))
        with self.assertRaisesRegex(ValueError, "lies inside the study"):
            bank.build(self.work, self.module, self.work / "bank", methods, seed=7, sense="maximize")
        with self.assertRaisesRegex(ValueError, "lies inside the study"):
            bank.request(self.work, self.work / "deep" / "request")
        bank.build(self.work, self.module, out, methods, seed=7, sense="maximize")
        with self.assertRaisesRegex(ValueError, "exists already"):
            bank.build(self.work, self.module, out, methods, seed=7, sense="maximize")

    def test_plan_freezes_runs_and_finds_the_room(self):
        self.reviewed()
        old = self.root / "old.json"
        old.write_bytes(encode({"orders": [[0, 2, 9], [0, 1, 2], [1, 2, 3]]}))
        out = self.root / "bank"
        report = bank.build(self.work, self.module, out, self.methods(), seed=7, controls=[old], sense="maximize")
        plan = read(out / "plan.json")
        self.assertEqual([c["case"] for c in plan["cases"]], [
            "public-1", "control-1", "development-medium-1", "development-large-1",
            "confirmation-medium-1", "confirmation-medium-2", *(f"confirmation-large-{n}" for n in range(1, 11))])
        self.assertEqual(plan["policy"]["min_parents"], {"development": 2, "confirmation": 12})
        self.assertEqual([(r["min"], r["min_parents"]) for r in plan["policy"]["required_regimes"]], [(4, 10), (0.2, 10)])
        self.assertEqual(report, read(out / "bank.json"))
        study.freeze(self.work, out / "plan.json")
        self.assertEqual(read(self.work / "design.json")["generator_sha256"], digest(MODULE.encode()))
        result = study.finish(self.work, path=out / "plan.json")
        self.assertTrue(result["ready"], result["issues"])
        self.assertIn("too easy", result["notes"][0])
        room = read(self.work / "analysis.json")["room"]
        self.assertEqual(room["control"]["parents_with_room"], 0)
        self.assertEqual(room["confirmation"]["parents_with_room"], 12)

    def test_same_seed_repeats_and_another_seed_differs(self):
        def content(seed):
            return [encode(case["instance"]) for case in self.draw(seed=seed)[2]]
        self.assertEqual(content(7), content(7))
        self.assertTrue(set(content(7)).isdisjoint(content(8)))
        few = self.draw(seed=8, explore=2, fresh=1, fresh_large=2)[2]
        cases = self.draw(seed=8, explore=2, fresh=3, fresh_large=4)[2]
        for scale, count in (("medium", 5), ("large", 6)):
            self.assertEqual([c["seed"] % 12 for c in cases if c["scale"] == scale], list(range(count)))
        # More draws only add cases, so an earlier bank can be extended with its seed.
        later = {case["case"]: case["instance"] for case in cases}
        self.assertEqual({case["case"]: case["instance"] for case in few}, {case["case"]: later[case["case"]] for case in few})
        for option in ("explore", "fresh", "fresh_large"):
            with self.assertRaisesRegex(ValueError, "counts must be positive"):
                self.draw(**{option: 0})

    def test_contrast_changes_exactly_the_named_descriptor(self):
        paired = MODULE.replace('CHANGE = None', 'CHANGE = "order"').replace('    "pay":', '''    "order": {
        "path": ["orders", 1, 2], "measure": "value"},
    "pay":''').replace('    return {"orders": [[0, n,', '''    pays = sorted(p for _, _, p in short)
    pays[0] -= 1
    pays = pays[::-1] if contrast else pays
    short = [[i, i + 1, p] for i, p in enumerate(pays)]
    return {"orders": [[0, n,''')
        self.module.write_text(paired)
        self.reviewed()
        out = self.root / "bank"
        bank.build(self.work, self.module, out, self.methods(), seed=7, fresh=1, fresh_large=1, sense="maximize")
        plan = read(out / "plan.json")
        self.assertEqual(plan["policy"]["changes"], {p: "order" for p in (
            "development-medium-1", "development-large-1", "confirmation-medium-1", "confirmation-large-1")})
        self.assertEqual([c["variant"] for c in plan["cases"]], ["control"] + ["anchor", "contrast"] * 4)
        study.freeze(self.work, out / "plan.json")
        with self.assertRaisesRegex(ValueError, "contrast changes .*pay"):
            self.draw(paired.replace("    short = [[i, i + 1, p] for", "    pays[-1] += contrast\n    short = [[i, i + 1, p] for"))

    def test_refused_replies_say_what_is_wrong(self):
        for old, new, message in (
            ("import random\n", "from __future__ import annotations\nimport random\nfrom dataclasses import dataclass\n\n\n"
             "@dataclass\nclass Order:\n    pay: int\n", None),
            ('    orders = generate(seed, scale, contrast)["orders"]\n', "    return {}\n    orders = []\n",
             "checker rejects the witness"),
            ("    rng = random.Random(seed)\n", "    return {'orders': [[0, 3, 10], [0, 1, 2], [1, 2, 4], [2, 3, 3]]}\n"
             "    rng = 0\n", "development-medium-1 equals public example 1"),
            ('"measure": "mean"', '"measure": "average"', "public example 1: cannot measure 'pay'"),
            ("rng = random.Random(seed)", "rng = random.Random()", "same seed gave another instance"),
            ("rng = random.Random(seed)", "rng = random.Random(1)", "equals"),
            ("rng = random.Random(seed)", "raise KeyError('capacity')", r"generate\(\d+, medium, False\) failed: KeyError"),
            ('return {"orders": [[0, n,', 'return {"jobs": 1, "orders": [[0, n,', "fields differ from the public format"),
            ('{"accepted": [0], "obj', '{"accepted": [0, 1], "obj', "checker rejects the witness: .*feasible"),
            ("rng.randint(12, 20)", "rng.randint(2, 4)", "larger than every medium"),
            ('"min": 0.2', '"min": 0.9', "outside TIGHT"),
            ('"min": 0.2', '"min": None', "at least one numeric bound"),
            ('SIZE = "orders"', 'SIZE = "count"', "SIZE must name"),
            ('KEEP = ["pay"]', 'KEEP = ["orders"]', "KEEP must list"),
            ('CHANGE = None', 'CHANGE = "orders"', "CHANGE must name"),
            ('["orders", "*", 2], "measure": "mean"', '["orders", "*", 9], "measure": "mean"', "public example 1: cannot measure 'pay'"),
            ('REASONS = "One', 'RATIONALE = "One', "settings failed: AttributeError"),
            ('REASONS = "One long order blocks a chain, as in the example."', 'REASONS = " "', "REASONS must"),
        ):
            with self.subTest(message=message):
                self.assertIn(old, MODULE)
                if message is None:
                    self.draw(MODULE.replace(old, new))
                    continue
                with self.assertRaisesRegex(ValueError, message):
                    self.draw(MODULE.replace(old, new))

    def test_missing_witness_is_reported_and_time_is_limited(self):
        settings, public, cases = self.draw(MODULE.replace("    orders = generate(seed, scale", "    return None\n    orders = generate(seed, scale"))
        report = bank._report(settings, public, cases, 7)
        self.assertEqual(report["without_witness"], [case["case"] for case in cases])
        seconds, bank.SECONDS = bank.SECONDS, 1
        self.addCleanup(setattr, bank, "SECONDS", seconds)
        with self.assertRaisesRegex(ValueError, "took more than 1 seconds"):
            self.draw(MODULE.replace("rng = random.Random(seed)", "import time; time.sleep(9)"))

    def test_command_line(self):
        self.reviewed()
        tool = [sys.executable, "-B", str(ROOT / "framework" / "discovery_bank.py")]
        folder, out = self.root / "request", self.root / "bank"
        for command in (["request", self.work, folder], ["check", folder, self.module],
                        ["build", self.work, self.module, out, "--methods", self.methods(), "--sense", "maximize",
                         "--fresh", "1", "--fresh-large", "3", "--seed", "5", "--min-gain", "0.02"]):
            run = subprocess.run([*tool, *map(str, command)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            json.loads(run.stdout)
        self.assertEqual(read(out / "plan.json")["min_gain"], 0.02)
        self.assertEqual(read(out / "bank.json")["seed"], 5)
        self.assertEqual([case["case"] for case in read(out / "bank.json")["cases"] if case["case"].startswith("conf")], [
            "confirmation-medium-1", *(f"confirmation-large-{n}" for n in (1, 2, 3))])
        # Without the two options the command draws the default numbers.
        run = subprocess.run([*tool, "build", str(self.work), str(self.module), str(self.root / "default"), "--methods",
                              str(self.root / "methods.json"), "--sense", "maximize"], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual([sum(case["scale"] == scale for case in json.loads(run.stdout)["cases"]) for scale in bank.SCALES],
                         [3, 11])
        run = subprocess.run([*tool, "check", str(folder), str(self.root / "missing.py")], capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertRegex(run.stderr, "test cases refused: .*missing.py")


if __name__ == "__main__":
    unittest.main()
