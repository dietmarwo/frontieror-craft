"""Exercise the archive recommendation gate with private synthetic evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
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
        self.pack(self.previous, {"repeat": "pass", "other": "print('original')"})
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
        self.assertTrue(evidence["repeat"]["previous_upload"]["solver_unchanged"])

    def test_changed_solver_needs_the_audit_despite_a_previous_upload(self):
        # The earlier archive holds the current bytes too, but for another problem.
        self.pack(self.previous, {"repeat": "print('original')", "other": "pass"})
        repeat = self.selected["problems"]["repeat"]
        repeat["previous_upload"]["archive_sha256"] = flow.sha(self.previous)
        flow.save(self.plan, self.selected)
        with self.assertRaisesRegex(ValueError, "repeat: solver differs from the one in upload example-submission"):
            recommend.review(self.candidate, self.plan)
        del repeat["previous_upload"]
        panel = {**self.panel, **repeat, "yardstick": "the uploaded solver"}
        repeat["first_upload"] = "repeat.json"
        flow.save(self.plan, self.selected)
        flow.save(self.root / "repeat.json", panel)
        self.assertEqual(recommend.review(self.candidate, self.plan)["status"], "recommended")
        panel["cases"][0]["yardstick_cost"] = 97
        flow.save(self.root / "repeat.json", panel)
        with self.assertRaisesRegex(ValueError, "repeat: first-upload audit failed: large-tight: ratio"):
            recommend.review(self.candidate, self.plan)

    def test_solvers_may_come_from_different_previous_uploads(self):
        other = self.root / "other.zip"
        self.pack(other, {"new": "pass", "repeat": "print('original')"})
        new = self.selected["problems"]["new"]
        del new["first_upload"]
        new["previous_upload"] = {"archive": "other.zip", "archive_sha256": flow.sha(other), "submission_id": "second"}
        flow.save(self.plan, self.selected)
        evidence = recommend.review(self.candidate, self.plan)["evidence"]
        self.assertEqual({slug: row["previous_upload"]["submission_id"] for slug, row in evidence.items()},
                         {"new": "second", "repeat": "example-submission"})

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

    def test_cold_audit_supplements_primary_evidence_and_binds_its_files(self):
        work, plan, report = (self.root / name for name in ("work", "cold-plan.json", "cold-report.json"))
        work.mkdir()
        flow.save(plan, {"plan": True})
        flow.save(report, {"report": True})
        new = self.selected["problems"]["new"]
        new["cold_audit"] = {"work": work.name, "plan": plan.name, "report": report.name}
        (self.inputs / "new" / "short.json").write_text("{}")
        events = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.bind_task({"instances": ["public.json", "short.json"], "limits": {"short.json": 10}}, events, 60)
        audit = {"ok": True, "slug": "new", "selected_sha256": new["solver_sha256"],
                 "limits": [10, 60], "sense": "minimize"}
        verifier = Mock(return_value=audit)
        with patch.dict(sys.modules, {"discovery_audit": SimpleNamespace(
                verify=verifier, positive_limit=lambda value: value > 0)}):
            receipt = recommend.review(self.candidate, self.plan)
            verifier.assert_called_once_with(work, plan, report)
            self.assertEqual(receipt["evidence"]["new"]["cold_audit"],
                             {"plan_sha256": flow.sha(plan), "report_sha256": flow.sha(report)})
            self.assertTrue(receipt["evidence"]["new"]["first_upload"]["audit"]["ok"])
            flow.save(self.receipt, receipt)
            self.assertEqual(recommend.verify(self.candidate, self.plan, self.receipt), receipt)
            flow.save(report, {"report": "changed"})
            with self.assertRaisesRegex(ValueError, "stale or modified"):
                recommend.verify(self.candidate, self.plan, self.receipt)
            for fields, reason in [
                ({"ok": False}, "cold audit failed"),
                ({"ok": False, "failures": [], "campaign_failures": [{}, {}]}, "2 campaign_failures"),
                ({"ok": False, "not_started": [{}], "failures": [{}, {}]}, "2 failures, 1 not_started"),
                ({"slug": "repeat"}, "cold audit problem or solver differs"),
                ({"selected_sha256": "wrong"}, "cold audit problem or solver differs"),
                ({"limits": [60]}, "cold audit is missing required official limits"),
                ({"sense": "maximize"}, "cold audit objective differs"),
            ]:
                with self.subTest(fields=fields):
                    verifier.return_value = audit | fields
                    with self.assertRaisesRegex(ValueError, reason):
                        recommend.review(self.candidate, self.plan)
            verifier.return_value = audit
            verifier.side_effect = KeyError("runs")
            with self.assertRaisesRegex(ValueError, "new: cold audit cannot be verified"):
                recommend.review(self.candidate, self.plan)

            def moved(*_):
                flow.save(report, {"report": "changed while it was read"})
                return audit
            verifier.side_effect = moved
            with self.assertRaisesRegex(ValueError, "changed during verification"):
                recommend.review(self.candidate, self.plan)
            verifier.side_effect = None
            del new["first_upload"]
            flow.save(self.plan, self.selected)
            with self.assertRaisesRegex(ValueError, "supply first-upload evidence"):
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

    def test_solver_beating_the_one_packed_instead_passes_with_a_warning(self):
        case = self.panel["cases"][0]
        case["yardstick_cost"] = 90
        flow.save(self.manifest, self.panel)
        with self.assertRaisesRegex(ValueError, "below independent yardstick tolerance"):
            recommend.review(self.candidate, self.plan)
        other = self.root / "first-solver.log"
        other.write_text(self.log.read_text().replace('"objective": 100', '"objective": 140'))
        self.panel["instead"] = {"solver": "first solver", "solver_sha256": "0" * 64}
        case["instead"] = {"checked": True, "cost": 140, "elapsed_s": 51, "log": other.name}
        flow.save(self.manifest, self.panel)
        receipt = recommend.review(self.candidate, self.plan)
        evidence = receipt["evidence"]["new"]["first_upload"]
        self.assertIn("large-tight", evidence["audit"]["warnings"][0])
        self.assertEqual(evidence["logs"]["large-tight (instead)"], flow.sha(other))
        flow.save(self.receipt, receipt)
        other.write_text(other.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "stale or modified"):
            recommend.verify(self.candidate, self.plan, self.receipt)

    def test_stress_environment_must_match(self):
        self.selected["packages"] = ["scheduling-craft==0.4.1"]
        flow.save(self.plan, self.selected)
        with self.assertRaisesRegex(ValueError, "image or package pins differ"):
            recommend.review(self.candidate, self.plan)

    def bind_task(self, task, events, limit):
        flow.save(self.inputs / "new" / "task.json", {
            "slug": "new", "objective": "minimize", "seconds": limit, "instances": ["public.json"],
            "checker": "checker.py", **task})
        self.log.write_text("\n".join(map(json.dumps, events)))
        new = recommend.identities(self.candidate, self.inputs)["problems"]["new"]
        self.selected["problems"]["new"].update(new)
        self.panel.update(new)
        self.panel["cases"][0].update(limit_s=limit, elapsed_s=min(51, limit - 3))
        flow.save(self.plan, self.selected)
        flow.save(self.manifest, self.panel)

    def test_stage1_floor_only_logs_are_judged_as_floor_only(self):
        floor = [dict(event="runtime", reason="floor_only", count=1, first_s=0.3, last_s=0.3,
                      search_s=50, search_stop_s=0.3, objective=100),
                 dict(event="child_exit", floor_only=True, code=0, remaining_pids=[])]
        self.bind_task({"stage1_floor_only": True}, floor, 60)
        evidence = recommend.review(self.candidate, self.plan)["evidence"]["new"]["first_upload"]
        self.assertTrue(evidence["audit"]["ok"])
        # A floor-only log does not pass for an ordinary task.
        self.bind_task({}, floor, 60)
        with self.assertRaisesRegex(ValueError, "abnormal worker exit"):
            recommend.review(self.candidate, self.plan)

    def test_conservative_profile_requires_its_budget(self):
        def events(soft, hard):
            return [dict(event="budget", limit=10.0, soft=soft, hard=hard),
                    dict(event="runtime", first_s=0.2, last_s=5.5, search_s=5.6,
                         search_stop_s=5.6, reason="budget", objective=100),
                    dict(event="child_exit", floor_only=False, code=0, remaining_pids=[])]
        self.bind_task({"timing_profile": "conservative_10s"}, events(6.75, 8.25), 10)
        with self.assertRaisesRegex(ValueError, "conservative timing profile"):
            recommend.review(self.candidate, self.plan)
        self.bind_task({"timing_profile": "conservative_10s"}, events(5.75, 7.25), 10)
        self.assertEqual(recommend.review(self.candidate, self.plan)["status"], "recommended")


if __name__ == "__main__":
    unittest.main()
