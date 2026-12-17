"""Check immutable configuration and private handoff on synthetic inputs."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from auto_batch import populate, auto, flow
import deployment
import qualification as q


def profile():
    entry = {"metadata": {"name": "highspy", "version": "1.15.1", "license": "MIT"},
             "download_info": {"url": "https://example.org/highspy.whl?private=1",
                               "archive_info": {"hashes": {"sha256": "1" * 64}}}, "requested": True}
    report = {"environment": {"implementation_name": "cpython", "python_version": "3.14",
                              "python_full_version": "3.14.1", "platform_machine": "x86_64",
                              "sys_platform": "linux"}, "install": [entry]}
    return deployment.profile(report, "python-3.14", ["highspy==1.15.1"], "b" * 40)


class Qualification(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "round"
        populate(self.root)
        self.slugs = sorted(p.name for p in (self.root / "inputs").iterdir())

    def test_complete_roster(self):
        config = profile()
        self.assertNotIn("private=1", str(config))
        with self.assertRaises(ValueError):
            q.prepare(self.root, config, "qualification", 1, self.slugs[:-1])
        with self.assertRaises(ValueError):
            q.prepare(self.root, config, "qualification", 5, self.slugs)
        record = q.prepare(self.root, config, "qualification", 1, self.slugs)
        self.assertEqual(record["tasks"], 15)
        self.assertEqual(q.progress(self.root)["deployment_sha256"], record["deployment_sha256"])
        with self.assertRaises(ValueError):
            auto.settings_for(self.root, packages=[])
        with self.assertRaises(ValueError):
            q.prepare(self.root, config, "qualification", 1, self.slugs)
        (self.root / "inputs/case_00/sample-5.json").write_text("{}")
        with self.assertRaises(ValueError):
            auto.settings_for(self.root)

    def test_unresolved_or_changed(self):
        config = profile()
        config["wheels"]["highspy"]["version"] = "1.16.1"
        with self.assertRaises(ValueError):
            deployment.validate(config)
        config = profile()
        config["framework"]["auto.py"] = "0" * 64
        with self.assertRaises(ValueError):
            deployment.validate(config)
        (self.root / "inputs/case_00/checker.py").unlink()
        with self.assertRaises(OSError):
            q.prepare(self.root, profile(), "qualification", 1, self.slugs)

    def test_record_outside_bundle(self):
        target = self.root / "receipt.json"
        bundle = self.root / "bundle"
        info = {"tasks": {"toy": {}}, "archive_sha256": "e" * 64}
        result = {"id": "a" * 20, "at": "2026-12-17T15:30:00Z", "archive_sha256": "e" * 64,
                  "problems": [{"slug": "toy", "instances": []}]}
        with patch.object(q, "handoff", return_value=info):
            for change in (dict(id="abcd"), dict(at="2026-12-17"), dict(problems=[]),
                           dict(archive_sha256="bad")):
                with self.assertRaises(ValueError):
                    q.after(bundle, result | change, ["highspy==1.15.1"], target)
            with self.assertRaises(ValueError):
                q.after(bundle, result, ["highspy==1.15.1"], bundle / "receipt.json")
            q.after(bundle, result, ["highspy==1.15.1"], target)
            self.assertEqual(flow.read(target)["submission_id"], result["id"])
            with self.assertRaises(FileExistsError):
                q.after(bundle, result, ["highspy==1.15.1"], target)


if __name__ == "__main__":
    unittest.main()
