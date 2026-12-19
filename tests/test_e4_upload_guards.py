"""Exercise the Testing cutoff and January upload guards without portal access."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

FRAMEWORK = Path(__file__).resolve().parents[1] / "framework"
sys.path.insert(0, str(FRAMEWORK))

import flow
import recommend
import round as workflow


class RecommendationCutoff(unittest.TestCase):
    def test_probe_cutoff_and_legacy_receipt(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            inputs = root / "inputs" / "toy"
            inputs.mkdir(parents=True)
            flow.save(inputs / "example.json", {"value": 1})
            archive = root / "current.zip"
            previous = root / "previous.zip"
            for target, source in ((archive, "_TESTING_PROBE = {'slug': 'toy'}\n"), (previous, "pass\n")):
                with ZipFile(target, "w") as packed:
                    packed.writestr("toy/solve.py", source)
            plan = root / "plan.json"
            receipt = root / "receipt.json"
            selected = {
                "version": 1, "image": "python-3.12", "packages": [], "inputs_root": "inputs",
                **recommend.identities(archive, inputs.parent),
            }
            selected["problems"]["toy"]["previous_upload"] = {
                "archive": previous.name, "archive_sha256": flow.sha(previous), "submission_id": "synthetic",
            }
            flow.save(plan, selected)
            cutoff = datetime(2026, 12, 28, 5, tzinfo=timezone.utc)
            before = cutoff - timedelta(microseconds=1)
            flow.save(receipt, recommend.review(archive, plan, now=before))
            self.assertEqual(recommend.verify(archive, plan, receipt, now=before), flow.read(receipt))
            with self.assertRaisesRegex(ValueError, "testing probe marker"):
                recommend.verify(archive, plan, receipt, now=cutoff)
            selected["stage"] = "qualification"
            flow.save(plan, selected)
            with self.assertRaisesRegex(ValueError, "testing probe marker"):
                recommend.review(archive, plan, now=cutoff)
            selected["stage"] = "testing"
            flow.save(plan, selected)
            self.assertEqual(recommend.review(archive, plan, now=cutoff)["status"], "recommended")
            # After the board closed a Testing plan cannot create a new receipt.
            self.assertEqual(recommend.review(archive, plan, now=before, new_receipt=True)["status"],
                             "recommended")
            with self.assertRaisesRegex(ValueError, "can only verify an existing receipt"):
                recommend.review(archive, plan, now=cutoff, new_receipt=True)


class SyntheticPortal:
    def __init__(self):
        self.details = {"label": "verified-stage", "number": 2}
        self.calls = 0
        self.lookups = 0
        self.reply = {"id": "synthetic", "status": "pending"}

    def me(self):
        return {"submissions_left_today": 1, "details": self.details.copy()}

    def problems(self):
        return [{"slug": "toy"}]

    def submit_main(self, archive, image, requirements, acknowledge_missing):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def submission(self, submission_id):
        self.lookups += 1
        return {"id": submission_id, "status": "completed"}


class UploadGuards(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        lock_path = self.work / "round-lock.json"
        self.lock = {"problems": {"toy": {"algorithm_sha256": "synthetic"}}}
        flow.save(lock_path, self.lock)
        archive = self.work / "candidate.zip"
        with ZipFile(archive, "w") as packed:
            packed.writestr("toy/solve.py", "pass\n")
        self.archive = archive.read_bytes()
        self.package = self.enterContext(patch.object(workflow, "package", return_value=(self.lock, self.archive)))
        self.enterContext(patch.object(workflow, "preflight", return_value={
            "passed": True, "lock_sha256": flow.sha(lock_path),
        }))
        self.api = SyntheticPortal()
        self.schema = {
            "stage_path": ["details", "label"], "stage_value": "verified-stage",
            "round_path": ["details", "number"], "round_type": "integer",
        }

    @staticmethod
    def accept(prompt):
        return prompt.split("Type ")[1][:-2]

    def submit(self, *, schema=True, confirm=None):
        return workflow.submit(
            self.work, "python-3.12", None, self.api, confirm or self.accept,
            now=lambda: datetime(2027, 1, 11, 5, tzinfo=timezone.utc),
            portal_schema=self.schema if schema else None,
        )

    def test_confirmed_round_or_stage_mismatch_blocks_before_approval(self):
        for key, value in (("number", 1), ("number", "2"), ("label", "testing")):
            with self.subTest(key=key, value=value):
                self.api.details = {"label": "verified-stage", "number": 2}
                self.api.details[key] = value
                with self.assertRaisesRegex(ValueError, "does not match"):
                    self.submit(confirm=lambda _: self.fail("Mismatch must be checked before approval"))
                self.assertEqual(self.api.calls, 0)

    def test_second_check_blocks_portal_round_change(self):
        def confirm(prompt):
            self.api.details["number"] = 3
            return self.accept(prompt)

        with self.assertRaisesRegex(ValueError, "Portal round does not match"):
            self.submit(confirm=confirm)
        self.assertEqual(self.api.calls, 0)

    def test_changed_archive_invalidates_approval(self):
        def confirm(prompt):
            self.package.return_value = (self.lock, b"changed")
            return self.accept(prompt)

        with self.assertRaisesRegex(ValueError, "Algorithms changed"):
            self.submit(confirm=confirm)
        self.assertEqual(self.api.calls, 0)

    def test_match_and_legacy_fallback(self):
        self.schema["round_type"] = "decimal-string"
        self.api.details["number"] = "2"
        self.assertEqual(self.submit()["id"], "synthetic")
        self.api.details.clear()
        self.assertEqual(self.submit(schema=False)["id"], "synthetic")
        self.assertEqual(self.api.calls, 2)

    def test_missing_confirmed_field_blocks_upload(self):
        del self.api.details["number"]
        with self.assertRaisesRegex(ValueError, "field missing"):
            self.submit()
        self.assertEqual(self.api.calls, 0)

    def test_ambiguous_upload_has_no_retry_or_poll(self):
        for reply in (TimeoutError("sensitive transport detail"), {"status": "pending"}):
            with self.subTest(reply=type(reply).__name__):
                before = self.api.calls
                self.api.reply = reply
                with self.assertRaisesRegex(ValueError, "Check the portal submission history and quota") as failure:
                    self.submit()
                self.assertNotIn("sensitive transport", str(failure.exception))
                self.assertEqual(self.api.calls - before, 1)
                self.assertEqual(self.api.lookups, 0)
                self.assertEqual(workflow.ledger(self.work), [])


if __name__ == "__main__":
    unittest.main()
