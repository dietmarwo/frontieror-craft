"""Exercise the archive recommendation gate with private synthetic evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

FRAMEWORK = Path(__file__).resolve().parents[1] / "framework"
sys.path.insert(0, str(FRAMEWORK))

import flow
import recommend


class Recommend(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.inputs = self.root / "inputs"
        for slug in ("new", "repeat"):
            folder = self.inputs / slug
            folder.mkdir(parents=True)
            flow.save(folder / "public.json", {"public_example": True})
        self.candidate = self.root / "candidate.zip"
        self.previous = self.root / "previous.zip"
        self.pack(self.candidate, {"new": "pass", "repeat": "pass"})
        self.pack(self.previous, {"repeat": "print('original')"})
        self.plan = self.root / "plan.json"
        self.manifest = self.root / "stress.json"
        self.receipt = self.root / "recommendation.json"
        self.artifact = self.root / "preflight.json"
        self.stress = self.root / "generated.json"
        self.log = self.root / "solver.log"
        flow.save(self.stress, {"artificial_stress_case": True})
        flow.save(self.artifact, {"passed": True})
        self.log.write_text("\n".join(map(json.dumps, [
            dict(event="runtime", first_s=0.2, last_s=25, search_s=50,
                 search_stop_s=50, reason="budget", objective=100),
            dict(event="child_exit", floor_only=False, code=0, remaining_pids=[]),
        ])))
        self.selected = {
            **recommend.identities(self.candidate, self.inputs),
            "version": 1, "image": "python-3.14", "packages": [],
            "inputs_root": "inputs",
            "artifacts": {"public_preflight": "preflight.json"},
        }
        new = self.selected["problems"]["new"]
        self.panel = {
            **new, "sense": "minimize", "yardstick": "earliest",
            "start_policy": "batch", "image": "python-3.14", "packages": [],
            "cases": [{
                "case": "large-tight", "large": True, "tight": True,
                "input": "generated.json", "input_sha256": flow.sha(self.stress),
                "log": "solver.log", "checked": True, "cost": 100,
                "yardstick_checked": True, "yardstick_cost": 110, "elapsed_s": 51, "limit_s": 60,
            }],
        }
        new["first_upload"] = "stress.json"
        self.selected["problems"]["repeat"]["previous_upload"] = {
            "archive": "previous.zip", "archive_sha256": flow.sha(self.previous),
            "submission_id": "example-submission",
        }
        flow.save(self.plan, self.selected)
        flow.save(self.manifest, self.panel)

    @staticmethod
    def pack(path, source):
        with ZipFile(path, "w") as out:
            for slug, solver in source.items():
                out.writestr(f"{slug}/solve.py", solver)

    def test_command_writes_and_checks_one_receipt(self):
        command = [sys.executable, "-B", str(FRAMEWORK / "recommend.py"), str(self.candidate), str(self.plan)]
        created = subprocess.run([*command, "--output", str(self.receipt)], check=True, capture_output=True)
        checked = subprocess.run([*command, "--verify", str(self.receipt)], check=True, capture_output=True)
        self.assertEqual(created.stdout, checked.stdout)
        evidence = flow.read(self.receipt)["evidence"]
        self.assertTrue(evidence["new"]["first_upload"]["audit"]["ok"])
        self.assertFalse(evidence["repeat"]["previous_upload"]["solver_unchanged"])

    def test_missing_and_failed_audit_block_recommendation(self):
        del self.selected["problems"]["new"]["first_upload"]
        flow.save(self.plan, self.selected)
        with self.assertRaisesRegex(ValueError, "supply first-upload evidence"):
            recommend.review(self.candidate, self.plan)
        self.selected["problems"]["new"]["first_upload"] = "stress.json"
        flow.save(self.plan, self.selected)
        self.panel["cases"][0]["checked"] = False
        flow.save(self.manifest, self.panel)
        with self.assertRaisesRegex(ValueError, "first-upload audit failed"):
            recommend.review(self.candidate, self.plan)

    def test_evidence_bytes_must_match(self):
        flow.save(self.receipt, recommend.review(self.candidate, self.plan))
        self.log.write_text(self.log.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "stale or modified"):
            recommend.verify(self.candidate, self.plan, self.receipt)
        flow.save(self.receipt, recommend.review(self.candidate, self.plan))
        self.artifact.write_text("{}")
        with self.assertRaisesRegex(ValueError, "stale or modified"):
            recommend.verify(self.candidate, self.plan, self.receipt)
        self.stress.write_text("{}")
        with self.assertRaisesRegex(ValueError, "stress input hash changed"):
            recommend.review(self.candidate, self.plan)

    def test_public_inputs_and_solver_are_bound(self):
        (self.inputs / "new" / "public.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "plan solver or input hash"):
            recommend.review(self.candidate, self.plan)
        self.pack(self.candidate, {"new": "print('different')", "repeat": "pass"})
        with self.assertRaisesRegex(ValueError, "archive hash changed"):
            recommend.review(self.candidate, self.plan)
        binding = recommend.identities(self.candidate, self.inputs)
        self.selected["archive_sha256"] = binding["archive_sha256"]
        self.selected["problems"]["new"].update(binding["problems"]["new"])
        flow.save(self.plan, self.selected)
        with self.assertRaisesRegex(ValueError, "first-upload manifest is missing current solver"):
            recommend.review(self.candidate, self.plan)

    def test_previous_upload_must_contain_problem(self):
        self.selected["problems"]["new"]["previous_upload"] = (
            self.selected["problems"]["repeat"]["previous_upload"]
        )
        del self.selected["problems"]["new"]["first_upload"]
        flow.save(self.plan, self.selected)
        with self.assertRaisesRegex(ValueError, "prior upload does not contain this problem"):
            recommend.review(self.candidate, self.plan)

    def test_stress_environment_must_match(self):
        self.selected["packages"] = ["scheduling-craft==0.4.1"]
        flow.save(self.plan, self.selected)
        with self.assertRaisesRegex(ValueError, "image or package pins differ"):
            recommend.review(self.candidate, self.plan)


if __name__ == "__main__":
    unittest.main()
