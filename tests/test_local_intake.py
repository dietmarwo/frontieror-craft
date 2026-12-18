"""Regression coverage for the separate pinned local intake route."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import flow
import local_intake
import sample


@unittest.skipUnless(sys.platform == "linux", "Atomic local intake requires Linux")
class LocalIntake(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.source = self.work / "raw"
        self.manifest = self.work / "pinned.json"
        self.output = self.work / "round"
        self.files = {
            "problem_description.txt": b"Maximize the supplied value",
            "instance_schema.json": b'{"type":"object"}',
            "solution_schema.json": b'{"type":"object"}',
            "feasibility_check.py": b"def check(instance, solution):\n    return True\n",
            "instance/tiny_instance.json": b'{"value":7}',
            "instance/large_instance_1.json": b'{"value":9}',
        }
        pins = {}
        for name, content in self.files.items():
            self._source_file(name, content)
            pins[name] = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        self.task = {"objective": "maximize", "seconds": 300, "files": pins,
                     "limits": {"tiny_instance.json": 10}}
        self._write_manifest()

    def _source_file(self, name, content):
        path = self.source / "test_task" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def _write_manifest(self):
        self.manifest.write_text(json.dumps({"version": 1, "tasks": {"test_task": self.task}}))

    def _run(self, **kwargs):
        return local_intake.intake(self.source, self.manifest, self.output, **kwargs)

    def _no_output(self):
        self.assertFalse(os.path.lexists(self.output))
        self.assertFalse(list(self.work.glob(".local-intake-*")))

    def test_cli_normalizes_selected_bytes_and_remains_compatible(self):
        self._source_file("instance/unlisted_instance.json", b"excluded")
        self._source_file("unlisted_task_file.txt", b"excluded")
        total = sum(map(len, self.files.values()))
        maximum = max(map(len, self.files.values()))
        command = [sys.executable, local_intake.__file__, "--source", str(self.source),
                   "--manifest", str(self.manifest), "--output", str(self.output),
                   "--max-file-bytes", str(maximum), "--max-total-bytes", str(total)]
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        receipt = flow.read(self.output / "local-intake.json")
        self.assertEqual(json.loads(result.stdout),
                         {"tasks": 1, "source_bytes": total, "manifest_sha256": flow.sha(self.manifest)})
        self.assertEqual(receipt["files"], {"test_task": self.task["files"]})
        self.assertEqual(receipt["max_file_bytes"], maximum)
        base = self.output / "inputs" / "test_task"
        task = flow.read(base / "task.json")
        self.assertEqual(task["limits"], self.task["limits"])
        self.assertEqual(task["instances"], ["large_instance_1.json", "tiny_instance.json"])
        self.assertEqual(task["output_json_schema"], {"type": "object"})
        self.assertEqual({path.name for path in base.iterdir()},
                         {"task.json", task["checker"], *task["instances"]})
        for path in [task["checker"], *task["instances"]]:
            raw = path if path == task["checker"] else f"instance/{path}"
            self.assertEqual((base / path).read_bytes(), self.files[raw])
        self.assertTrue(flow.prepare(self.output, "test_task"))
        self.assertEqual(sample.MAX_BYTES, 10_000_000)
        self.assertEqual(flow.MAX_SOURCE_BYTES, 256_000_000)
        self.assertEqual(flow.MAX_ARCHIVE_BYTES, 3_800_000)

    def test_wrong_size_and_same_size_wrong_hash_publish_nothing(self):
        path = self._source_file("instance/tiny_instance.json", b"oops extra bytes")
        with self.assertRaisesRegex(ValueError, "size differs"):
            self._run()
        self._no_output()
        path.write_bytes(b'{"value":8}')
        with self.assertRaisesRegex(ValueError, "SHA-256 differs"):
            self._run()
        self._no_output()
        path.write_bytes(self.files["instance/tiny_instance.json"])
        self.assertTrue(self._run())

    def test_manifest_paths_and_pins_are_strict(self):
        files = self.task["files"]
        pin = files["instance/tiny_instance.json"]
        for path in ("../escape.json", "/instance/tiny_instance.json", "instance/../escape.json",
                     "instance//tiny.json", "instance/./tiny.json", "instance\\tiny.json",
                     "instance/a/b.json", "instance/task.json", "instance/check.json",
                     "instance/solution.json", "instance/tiny.json.gz", "other.json"):
            with self.subTest(path=path):
                files[path] = pin
                self._write_manifest()
                with self.assertRaisesRegex(ValueError, "invalid instance path"):
                    self._run()
                self._no_output()
                del files[path]
        for bad_pin in ({"bytes": True, "sha256": pin["sha256"]},
                        {"bytes": 0, "sha256": pin["sha256"]},
                        {"bytes": pin["bytes"], "sha256": "1" * 63},
                        {"bytes": pin["bytes"], "sha256": "J" * 64}):
            with self.subTest(pin=bad_pin):
                files["instance/tiny_instance.json"] = bad_pin
                self._write_manifest()
                with self.assertRaisesRegex(ValueError, "invalid size limit or SHA-256 pin"):
                    self._run()
                self._no_output()

    def test_duplicate_keys_and_reserved_slug_are_rejected_before_copy(self):
        raw = self.manifest.read_text()
        self.manifest.write_text(raw.replace('"version": 1', '"version": 1, "version": 1'))
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            self._run()
        self._no_output()
        self._write_manifest()
        with patch.object(local_intake, "reserved", return_value=True) as exclusion:
            with self.assertRaisesRegex(ValueError, "reserved task"):
                self._run()
        exclusion.assert_called_once_with("test_task")
        self._no_output()

    def test_caps_are_validated_before_reading_payloads(self):
        missing_source = self.work / "not-present"
        with self.assertRaisesRegex(ValueError, "aggregate byte limit"):
            local_intake.intake(missing_source, self.manifest, self.output, max_total_bytes=1)
        with self.assertRaisesRegex(ValueError, "invalid size limit"):
            local_intake.intake(missing_source, self.manifest, self.output, max_file_bytes=1)
        with self.assertRaisesRegex(ValueError, "hard byte ceilings"):
            self._run(max_file_bytes=local_intake.MAX_FILE_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "hard byte ceilings"):
            self._run(max_total_bytes=local_intake.MAX_TOTAL_BYTES + 1)
        self._no_output()

    def test_symlink_regular_file_and_nested_directories_are_rejected(self):
        path = self.source / "test_task/instance/tiny_instance.json"
        real = path.with_name("real.json")
        path.rename(real)
        path.symlink_to(real.name)
        with self.assertRaisesRegex(ValueError, "regular local file"):
            self._run()
        self._no_output()
        path.unlink()
        real.rename(path)
        directory = path.parent
        real_directory = directory.with_name("real_instances")
        directory.rename(real_directory)
        directory.symlink_to(real_directory.name, target_is_directory=True)
        with self.assertRaises(OSError):
            self._run()
        self._no_output()
        directory.unlink()
        real_directory.rename(directory)
        raw_link = self.work / "raw_link"
        raw_link.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(OSError):
            local_intake.intake(raw_link, self.manifest, self.output)
        self._no_output()

    def test_manifest_links_and_fifo_are_rejected(self):
        real = self.work / "real_manifest.json"
        self.manifest.rename(real)
        self.manifest.symlink_to(real.name)
        with self.assertRaisesRegex(ValueError, "regular local file"):
            self._run()
        self._no_output()
        self.manifest.unlink()
        real.rename(self.manifest)
        path = self.source / "test_task/instance/tiny_instance.json"
        path.unlink()
        os.mkfifo(path)
        with self.assertRaisesRegex(ValueError, "regular local file"):
            self._run()
        self._no_output()

    def test_destination_links_and_publish_race_cannot_clobber(self):
        self.output.symlink_to("missing")
        with self.assertRaises(FileExistsError):
            self._run()
        self.assertTrue(self.output.is_symlink())
        self.output.unlink()
        linked_parent = self.work / "other_parent"
        linked_parent.symlink_to(self.work, target_is_directory=True)
        with self.assertRaises(OSError):
            local_intake.intake(self.source, self.manifest, linked_parent / self.output.name)
        self._no_output()
        publish = local_intake._publish

        def destination_wins(parent, stage, output):
            if output == self.output.name:
                os.mkdir(output, dir_fd=parent)
            publish(parent, stage, output)

        with patch.object(local_intake, "_publish", side_effect=destination_wins):
            with self.assertRaises(FileExistsError):
                self._run()
        self.assertTrue(self.output.is_dir())
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertFalse(list(self.work.glob(".local-intake-*")))

    def test_output_parent_must_be_trusted(self):
        shared = self.work / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        with self.assertRaisesRegex(PermissionError, "not writable by other users"):
            local_intake.intake(self.source, self.manifest, shared / "round")
        self.assertEqual(list(shared.iterdir()), [])
        shared.chmod(0o1777)
        self.assertTrue(local_intake.intake(self.source, self.manifest, shared / "round"))

    def test_publication_support_is_checked_before_copying(self):
        with patch.object(local_intake, "_publish", side_effect=OSError(38, "unsupported")), \
                patch.object(local_intake, "_copy_pinned") as copy:
            with self.assertRaises(OSError):
                self._run()
        copy.assert_not_called()
        self._no_output()
        self.assertEqual([p.name for p in self.work.iterdir() if p.name.startswith(".")], [])

    def test_streaming_copy_retains_exact_multi_chunk_instance(self):
        file_name = "instance/large_instance_1.json"
        content = b'{"values":"' + b"0" * (2 * local_intake.CHUNK_BYTES) + b'"}\n'
        self._source_file(file_name, content)
        self.task["files"][file_name] = {
            "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(),
        }
        self._write_manifest()
        self._run()
        output = self.output / "inputs/test_task/large_instance_1.json"
        self.assertEqual(flow.sha(output), self.task["files"][file_name]["sha256"])

    def test_invalid_pinned_metadata_does_not_publish(self):
        name = "instance_schema.json"
        malformed = b'{"type":"object","type":"integer"}'
        self._source_file(name, malformed)
        self.task["files"][name] = {"bytes": len(malformed), "sha256": hashlib.sha256(malformed).hexdigest()}
        self._write_manifest()
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            self._run()
        self._no_output()


if __name__ == "__main__":
    unittest.main()
