"""Offline selection tests using only synthetic history and filenames."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import remaining
import sample


class RemainingTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.files = [f"tasks/{slug}/{file}" for slug in
                      ("practice", "spent", "earlier", "trial", "toy-case", "extra", "asset")
                      for file in sample.FILES]
        self.files.extend(["tasks/extra/release_contract.py", "tasks/asset/solverless_witness.py"])
        self.index = self.root / "index.json"
        self.output = self.root / "selection"
        self.index_data = dict(id=sample.DATASET, sha=sample.REVISION, private=False, gated=False,
                               siblings=[dict(rfilename=p) for p in
                                         [sample.PAPER_META, sample.REFERENCE_CSV, *self.files]])
        sample.dump(self.index, self.index_data)
        self.usage = [self.root / name for name in ("past", "recent")]
        sample.dump(self.usage[0], ["EARLIER", "Spent"])
        sample.dump(self.usage[1], ["earlier", "trial", "practice"])
        self.enterContext(patch.object(sample, "PRACTICE", {"practice"}))
        self.enterContext(patch.object(sample, "RESERVED", {sample.id_digest("spent")}))
        self.enterContext(patch.object(remaining, "TASK_PATHS_SHA256", self.digest(self.files)))
        self.enterContext(patch.object(sample, "fetch", side_effect=AssertionError("network access")))

    @staticmethod
    def digest(paths):
        return sha256(json.dumps(sorted(paths), separators=(",", ":")).encode()).hexdigest()

    def invoke(self, expect=3, digest=None):
        argv = ["remaining.py", str(self.index), str(self.output), "--expect", str(expect)]
        if digest is not None:
            argv.extend(["--expect-sha256", digest])
        for path in self.usage:
            argv.extend(["--used", str(path)])
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as out, \
                redirect_stderr(io.StringIO()) as err:
            try:
                remaining.main()
            except SystemExit as exc:
                self.assertEqual(exc.code, 2)
                self.message = err.getvalue()
                self.assertNotIn("toy-case", err.getvalue())
                self.assertEqual(out.getvalue(), "")
                return None
        self.assertNotIn("toy-case", out.getvalue())
        return json.loads(out.getvalue())

    def test_exact_complement_with_overlapping_history_and_contracts(self):
        receipt = self.invoke()
        self.assertEqual(receipt["history_distinct"], 4)
        self.assertEqual(receipt["history"][1]["overlap"], 1)
        self.assertEqual(receipt["remaining_count"], 3)
        self.assertEqual(receipt["contract_count"], 2)
        for name, digest in receipt["sha256"].items():
            self.assertEqual(sha256((self.output / name).read_bytes()).hexdigest(), digest)
        self.assertEqual(json.loads((self.output / "receipt.json").read_bytes()), receipt)
        self.assertEqual(sample.read_manifest(self.output / "remaining.json"), ["asset", "extra", "toy-case"])
        self.assertEqual(sample.read_manifest(self.output / "standard.json"), ["toy-case"])
        self.assertEqual(json.loads((self.output / "contracts.json").read_bytes()),
                         {"asset": ["solverless_witness.py"], "extra": ["release_contract.py"]})
        self.assertEqual(self.output.stat().st_mode & 0o077, 0)
        self.assertIsNone(self.invoke())

    def test_builtin_exclusions_and_index_order(self):
        sample.dump(self.usage[0], ["earlier"])
        sample.dump(self.usage[1], ["trial"])
        self.index_data["siblings"].reverse()
        sample.dump(self.index, self.index_data)
        self.assertEqual(self.invoke()["excluded_count"], 4)

    def test_no_truncated_wrong_or_changed_index(self):
        files = self.index_data["siblings"]
        for changes in (dict(sha="other"), dict(id="other"), dict(private=True), dict(gated=True),
                        dict(private=0), dict(siblings=files[:-1]), dict(siblings=files[1:]),
                        dict(siblings=files + files[-1:]), dict(siblings=[{}]),
                        dict(siblings=[dict(rfilename=None)])):
            with self.subTest(case=list(changes)):
                sample.dump(self.index, {**self.index_data, **changes})
                self.assertIsNone(self.invoke())
                self.assertFalse(self.output.exists())

    def test_a_usage_list_is_required(self):
        with self.assertRaisesRegex(ValueError, "at least one usage list"):
            remaining.select(self.index_data, [], 5)

    def test_changed_names_and_registry(self):
        with patch.object(remaining, "TASK_PATHS_SHA256", "0" * 64):
            self.assertIsNone(self.invoke())
        for name, value in (("PRACTICE", {"practice", "absent"}), ("PRACTICE", {"practice", "spent"}),
                            ("RESERVED", {sample.id_digest("spent"), "0" * 64})):
            with self.subTest(name=name), patch.object(sample, name, value):
                self.assertIsNone(self.invoke())
                self.assertIn("Check the pinned index", self.message)
        self.assertFalse(self.output.exists())
        self.assertIsNotNone(self.invoke())

    def test_missing_standard_file_even_with_matching_digest(self):
        missing = "tasks/toy-case/instance/tiny_instance.json"
        self.index_data["siblings"].remove({"rfilename": missing})
        self.files.remove(missing)
        sample.dump(self.index, self.index_data)
        with patch.object(remaining, "TASK_PATHS_SHA256", self.digest(self.files)):
            self.assertIsNone(self.invoke())
        self.assertFalse(self.output.exists())

    def test_swapped_identity_preserves_count_but_fails_roster_pin(self):
        raw = (json.dumps(["asset", "extra", "toy-case"], indent=2) + "\n").encode()
        digest = sha256(raw).hexdigest()
        sample.dump(self.usage[1], ["earlier", "asset", "practice"])
        self.assertIsNone(self.invoke(digest=digest))
        self.assertFalse(self.output.exists())
        sample.dump(self.usage[1], ["earlier", "trial", "practice"])
        self.assertEqual(self.invoke(digest=digest)["sha256"]["remaining.json"], digest)

    def test_bad_history_count_or_output(self):
        self.assertIsNone(self.invoke(expect=2))
        self.assertIn("Found 3 remaining IDs, expected 2", self.message)
        sample.dump(self.usage[0], ["earlier", "toy-case", "extra", "asset"])
        self.assertIsNone(self.invoke(expect=0))
        self.assertIn("Found 0 remaining IDs", self.message)
        for bad in ([], ["unknown"], ["../old"], ["EARLIER", "earlier"], {"earlier": 1}):
            sample.dump(self.usage[0], bad)
            self.assertIsNone(self.invoke())
            self.assertFalse(self.output.exists())
        sample.dump(self.usage[0], ["earlier"])
        self.output.symlink_to(self.root / "absent")
        self.assertIsNone(self.invoke())
        self.assertFalse((self.root / "absent").exists())


if __name__ == "__main__":
    unittest.main()
