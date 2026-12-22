"""Exercise the automatic workflow through generated code and recorded model replies."""
from pathlib import Path
import contextlib
import io
import json
import sys
import tempfile
import unittest
import zipfile

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "framework"), str(REPO / "examples")]
import auto
import auto_demo
import flow
import providers
import round as workflow
from round_replay import ALGORITHM, CHECKER


class Pipeline(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.root = self.base / "round"
        self.output = self.base / "bundle"

    def model_task(self, slug="open"):
        base = self.root / "inputs" / slug
        workflow.save(base / "task.json", dict(slug=slug, statement="Copy the supplied value.",
                      objective="maximize", checker="checker.py", instances=["one.json"], seconds=10))
        workflow.save(base / "one.json", {"value": 7})
        (base / "checker.py").write_text(CHECKER)
        return base

    def command(self, *args, expected=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            status = auto.main(["--root", str(self.root), *map(str, args)])
        self.assertEqual(status, expected, stream.getvalue())
        return stream.getvalue()

    def answer(self, source, state):
        path = self.base / "model.py"
        path.write_bytes(source.encode())
        self.command("record", "open", state["request_id"], path, "--model", "offline-test")

    def test_local_generation_build_and_replay(self):
        auto_demo.create(self.root)
        first = self.command("plan")
        self.assertEqual(first, self.command("plan"))
        self.assertEqual(len(json.loads(first)), 3)
        report = json.loads(self.command("run"))
        self.assertTrue(all(r["winner"] == "candidate" for r in report.values()))
        self.assertEqual(report, json.loads(self.command("run")))
        self.command("build", self.output)
        with self.assertRaises(ValueError):
            self.command("build", self.output)
        archive = self.output / "replay" / "candidate.zip"
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(sorted(z.namelist()), [k + "/solve.py" for k in sorted(report)])
        self.assertEqual(auto.verify(self.output)["archive_sha256"], flow.sha(archive))
        replay = self.base / "again"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(workflow.replay(self.output / "frozen", replay)["passed"])
        self.assertEqual(archive.read_bytes(), (replay / "candidate.zip").read_bytes())
        frozen = self.output / "frozen"
        for target in (frozen / "automation/bag/candidate-1/result.json",
                       frozen / "generation/matching.py", archive):
            saved = target.read_bytes()
            target.write_bytes(saved + b" ")
            with self.assertRaises(ValueError):
                auto.verify(self.output)
            target.write_bytes(saved)

    def test_chat_stale_repair_and_fallback(self):
        base = self.model_task()
        pending = lambda: json.loads(self.command("run", expected=2))["open"]
        floor1 = pending()
        self.assertEqual(floor1, pending())
        with self.assertRaises(ValueError):
            self.answer(ALGORITHM, {"request_id": "wrong"})
        self.answer("def floor(:", floor1)
        floor2 = pending()
        self.assertNotEqual(floor1["request_id"], floor2["request_id"])
        self.assertIn("Invalid Python source", (self.root / floor2["request"]).read_text())
        source = ALGORITHM.replace("\n", "\r\n")
        self.answer(source, floor2)
        candidate = pending()
        self.assertIn("candidate-1", candidate["request"])
        context = json.loads(flow.read(self.root / candidate["request"])["messages"][1]["content"])
        self.assertEqual(context["previous_floor_source"], source)
        self.answer(ALGORITHM.replace('return {"objective_value": instance["value"]}', "return None"), candidate)
        repair = pending()
        self.assertIn("candidate-2", repair["request"])
        self.answer("pass", repair)
        report = json.loads(self.command("run"))["open"]
        self.assertEqual(report["winner"], "floor")
        self.command("build", self.output)
        self.assertEqual((self.output / "frozen/generation/open.py").read_bytes(), source.encode())
        self.assertIsNone(flow.read(self.output / "frozen/runs/open/selected.json")["spend_usd"])
        (base / "one.json").write_text('{"value": 9}')
        self.command("run", expected=1)
        with self.assertRaises(ValueError):
            self.command("build", self.base / "other")
        self.assertFalse((self.base / "other").exists())
        self.assertEqual(auto.verify(self.output)["status"], "verified")

    def test_input_failures_stay_local(self):
        base = self.model_task("invalid")
        self.model_task("ok")
        (base / "shortcut").symlink_to(self.base)
        report = json.loads(self.command("run", expected=1))
        self.assertEqual(report["invalid"]["status"], "failed")
        self.assertEqual(report["ok"]["status"], "awaiting_reply")
        (base / "shortcut").unlink()
        task = flow.read(base / "task.json")
        for changes in ({"checker": "../external.py"}, {"instances": ["one.json"] * 2},
                        {"objective": "unknown"}, {"seconds": False}, {"limits": {"one.json": 0}}):
            workflow.save(base / "task.json", task | changes)
            self.assertEqual(json.loads(self.command("plan", expected=1))["invalid"]["status"], "failed")

    def test_optional_hosted_calls_and_spend(self):
        self.model_task()
        config = self.base / "settings.toml"
        config.write_text("""[round]
reserve_per_call_usd = 0.1
problem_cap_usd = 0.2
round_cap_usd = 0.2
[round.models]
floor = "mock-floor"
candidate = "mock-candidate"
""")
        calls = []

        def fake(payload):
            calls.append(payload["model"])
            return {"choices": [{"message": {"content": ALGORITHM}}], "usage": {"cost": 0.1}}

        settings = auto.settings_for(self.root)
        adapter = providers.hosted(self.root, config, fake)
        for _ in range(2):
            report = auto.batch(self.root, settings, provider=adapter)
            self.assertEqual(report["open"]["winner"], "candidate")
        self.assertEqual(calls, ["mock-floor", "mock-candidate"])
        self.assertEqual(providers.spending(self.root / "automation/open", False), 0.2)
        self.model_task("extra")
        report = auto.batch(self.root, settings, provider=adapter)
        self.assertIn("budget", report["extra"]["error"])
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
