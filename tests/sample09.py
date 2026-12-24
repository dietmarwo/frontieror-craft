"""Exercise the bounded benchmark sampler entirely with original synthetic data."""
from contextlib import redirect_stderr, redirect_stdout
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import automation
import sample
import verify_holdout
from supervisor09 import CHECKER


class SampleTests(unittest.TestCase):
    def test_holdout(self):
        key = "reservedexample"
        reserved = sha256(key.encode()).hexdigest()
        self.assertEqual(len(sample.RESERVED), 30)
        with patch.object(sample, 'RESERVED', {reserved}), patch.object(sample, 'fetch') as get:
            with self.assertRaisesRegex(ValueError, 'holdout'):
                sample.prepare_task({"paper_id": key}, Path("."))
            with self.assertRaisesRegex(ValueError, 'holdout'):
                sample.explicit_tasks([key], [], set())
            get.assert_not_called()
            meta = [{"paper_id": key}]
            files = {f"tasks/{key}/{name}" for name in sample.FILES}
            self.assertEqual(sample.explicit_tasks([key], meta, files, True), meta)
            for ids in ([key, key], ["../invalid"]):
                with self.assertRaises(ValueError):
                    sample.explicit_tasks(ids, meta, files, True)

    def test_validate_holdout_membership_and_completeness(self):
        ids = [f"syntheticHoldout{index}" for index in range(30)]
        hashes = frozenset(sha256(slug.casefold().encode()).hexdigest() for slug in ids)
        with patch.object(sample, "RESERVED", hashes):
            sample.validate_ids(ids[:1], holdout=True)
            sample.validate_ids(ids, holdout=True, complete=True)
            for entries, options in [
                (ids[:1], {}),
                (["syntheticOrdinary"], {"holdout": True}),
                ([ids[0], "syntheticOrdinary"], {"holdout": True}),
                (ids[:-1], {"holdout": True, "complete": True}),
                ([ids[0], ids[0].upper()], {"holdout": True}),
                (["invalid/path"], {}),
                (["Unicodeé"], {}),
                ([next(iter(sample.PRACTICE)).upper()], {}),
            ]:
                with self.subTest(entries=entries, options=options), self.assertRaises(ValueError):
                    sample.validate_ids(entries, **options)

    def test_frozen_manifest_requires_exact_bytes_and_reserved_identity(self):
        ids = [f"syntheticholdout{index}" for index in range(30)]
        raw = json.dumps(ids).encode()
        hashes = frozenset(sha256(slug.encode()).hexdigest() for slug in ids)
        with TemporaryDirectory() as directory, patch.object(sample, "RESERVED", hashes):
            manifest = Path(directory) / "manifest.json"
            manifest.write_bytes(raw)
            with patch.object(sample, "HOLDOUT_SHA256", sha256(raw).hexdigest()):
                self.assertEqual(sample.read_manifest(manifest, holdout=True), ids)
                with self.assertRaises(ValueError):
                    sample.read_manifest(manifest)
                manifest.write_bytes(raw + b"\n")
                with self.assertRaises(ValueError):
                    sample.read_manifest(manifest, holdout=True)

            ordinary = [f"syntheticordinary{index}" for index in range(30)]
            wrong_identity = json.dumps(ordinary).encode()
            manifest.write_bytes(wrong_identity)
            self.assertEqual(sample.read_manifest(manifest), ordinary)
            incomplete = json.dumps(ids[:-1]).encode()
            for content in (wrong_identity, incomplete):
                manifest.write_bytes(content)
                with patch.object(sample, "HOLDOUT_SHA256", sha256(content).hexdigest()):
                    with self.assertRaises(ValueError):
                        sample.read_manifest(manifest, holdout=True)

    def test_invalid_holdout_arguments_fail_before_index_and_fetch(self):
        with TemporaryDirectory() as directory, patch.object(sample, "fetch") as fetch:
            root = Path(directory)
            manifest = root / "ordinary.json"
            manifest.write_text(json.dumps(["syntheticordinary"]), encoding="utf-8")
            output = root / "output"
            for source, value in [("--manifest", str(manifest)), ("--task", "syntheticordinary")]:
                argv = ["sample.py", str(root / "absent-index.json"), str(output),
                        "--holdout", source, value]
                with self.subTest(source=source), patch.object(sys, "argv", argv):
                    with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                        sample.main()
                    self.assertEqual(error.exception.code, 2)
            fetch.assert_not_called()
            self.assertFalse(output.exists())

    def test_explicit_manifest_selects_hyphenated_task(self):
        paper_id = "1Synthetic-Task-01"
        slug = "_1Synthetic_Task_01"
        paper = dict(paper_id=paper_id, direction="min", problem_class="Synthetic",
                     formulation_type="LP", category="Synthetic", paper_title="Toy",
                     source_link="https://example.test")
        rows = f"task_id,instance,objective_value,feasible\n{paper_id},tiny,4,true\n"
        resources = {sample.PAPER_META: json.dumps([paper]).encode(),
                     sample.REFERENCE_CSV: gzip.compress(rows.encode()),
                     **{f"tasks/{paper_id}/{name}": b"{}" for name in sample.FILES}}
        resources[f"tasks/{paper_id}/feasibility_check.py"] = CHECKER.encode()
        resources[f"tasks/{paper_id}/problem_description.txt"] = b"Return the input minimum."
        self.assertEqual(sample.workspace_slug("Synthetic-Task-01"), "Synthetic_Task_01")
        with patch.object(sample, "RESERVED", {sample.id_digest(paper_id)}), patch.object(sample, "fetch") as fetch:
            with self.assertRaisesRegex(ValueError, "Reserved task requires --holdout"):
                sample.prepare_task(paper, Path("."))
            with self.assertRaisesRegex(ValueError, "cannot contain a hyphen"):
                sample.validate_ids([paper_id], holdout=True)
            fetch.assert_not_called()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            index = root / "index.json"
            sample.dump(index, dict(id=sample.DATASET, sha=sample.REVISION, private=False,
                                    gated=False, siblings=[dict(rfilename=name) for name in resources]))
            manifest = root / "manifest.json"
            sample.dump(manifest, [paper_id])
            output = root / "output"
            args = ["sample.py", str(index), str(output), "--manifest", str(manifest)]
            with patch.object(sys, "argv", args), patch.object(sample, "fetch", side_effect=resources.__getitem__), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(sample.main(), 0)
            task, instances, checker = automation.read_problem(output, slug)
            self.assertEqual(task["slug"], slug)
            self.assertEqual(task["source"], f"{sample.BASE}/tasks/{paper_id}")
            self.assertEqual(len(instances), len(sample.INSTANCES))
            self.assertEqual(checker, CHECKER)
            catalog = json.loads((output / "catalog.json").read_bytes())
            self.assertEqual(set(catalog["tasks"]), {slug})
            self.assertEqual(catalog["tasks"][slug]["benchmark_id"], paper_id)
            self.assertEqual(catalog["tasks"][slug]["references"], {sample.INSTANCES["tiny"]: 4})
            provenance = (output / "provenance.json").read_bytes()
            files = json.loads(provenance)["files"]
            self.assertEqual(set(files), {slug})
            self.assertEqual(set(files[slug]["original"]), {f"tasks/{paper_id}/{name}" for name in sample.FILES})

            with patch.object(sys, "argv", [*args, "--resume"]), \
                    patch.object(sample, "fetch", side_effect=resources.__getitem__) as fetch:
                self.assertEqual(sample.main(), 0)
                self.assertEqual([call.args[0] for call in fetch.call_args_list],
                                 [sample.PAPER_META, sample.REFERENCE_CSV])
            self.assertEqual(automation.read_problem(output, slug), (task, instances, checker))
            self.assertEqual((output / "provenance.json").read_bytes(), provenance)

            for entries in ([paper_id, paper_id.lower()], ["-bad"], ["bad-"], ["bad--id"], ["bad/id"],
                            ["bad\\id"], ["bad.id"], ["bad_id"], ["bad id"], ["bád-id"], ["bad-id\n"]):
                sample.dump(manifest, entries)
                with self.subTest(entries=entries), self.assertRaises(ValueError):
                    sample.read_manifest(manifest)

    def test_unreadable_manifest_and_used_output_fail_before_index_and_fetch(self):
        with TemporaryDirectory() as directory, patch.object(sample, "fetch") as fetch:
            root = Path(directory)
            used = root / "used"
            used.mkdir()
            plain = root / "plain"
            plain.write_text("x")
            (root / "broken.json").write_text("{")
            (root / "dangling").symlink_to(root / "nowhere")
            index = str(root / "absent-index.json")
            for argv, message in (
                ([index, str(root / "new"), "--manifest", str(root / "missing.json")], "missing.json"),
                ([index, str(root / "new"), "--manifest", str(root / "broken.json")], "Expecting"),
                ([index, str(used)], "already exists"),
                ([index, str(plain)], "already exists"),
                ([index, str(plain), "--resume"], "already exists"),
                ([index, str(root / "dangling")], "already exists"),
            ):
                with self.subTest(argv=argv), patch.object(sys, "argv", ["sample.py", *argv]):
                    with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as error:
                        sample.main()
                    self.assertEqual(error.exception.code, 2)
                    self.assertIn(message, errors.getvalue())
            with patch.object(sys, "argv", ["sample.py", index, str(used), "--resume"]):
                with self.assertRaises(FileNotFoundError):
                    sample.main()
            fetch.assert_not_called()

    def test_explicit_reserved_subset_passes_cli_validation(self):
        slug = "syntheticholdout"
        hashes = frozenset({sha256(slug.encode()).hexdigest()})
        with TemporaryDirectory() as directory:
            root = Path(directory)
            index = root / "absent-index.json"
            argv = ["sample.py", str(index), str(root / "output"), "--holdout", "--task", slug]
            with patch.object(sample, "RESERVED", hashes), patch.object(sys, "argv", argv):
                with patch.object(sample, "fetch") as fetch, self.assertRaises(FileNotFoundError) as error:
                    sample.main()
                self.assertEqual(error.exception.filename, str(index))
                fetch.assert_not_called()

    def test_holdout_audit_reports_aggregate_exclusions(self):
        ids = [f"syntheticholdout{index}" for index in range(30)]
        raw = json.dumps(ids).encode()
        hashes = frozenset(sha256(slug.encode()).hexdigest() for slug in ids)
        with TemporaryDirectory() as directory, patch.object(sample, "RESERVED", hashes), \
                patch.object(sample, "HOLDOUT_SHA256", sha256(raw).hexdigest()):
            root = Path(directory)
            manifest = root / "manifest.json"
            manifest.write_bytes(raw)
            exclusions = root / "exclusions.json"
            prior = json.dumps(["synthetic-prior", next(iter(sample.PRACTICE))]).encode()
            exclusions.write_bytes(prior)
            report = sample.verify_holdout(manifest, [exclusions])
            self.assertEqual(report["reserved_count"], 30)
            self.assertEqual(len(report["exclusions"]), 1)
            self.assertEqual(report["exclusions"][0]["count"], 2)
            self.assertEqual(report["exclusions"][0]["sha256"], sha256(prior).hexdigest())
            self.assertNotIn("synthetic", json.dumps(report))

            for invalid in [{"id": "synthetic-prior"}, ["synthetic-prior", "SYNTHETIC-PRIOR"],
                            ["synthetic--prior"], [ids[0].upper()]]:
                with self.subTest(invalid=invalid):
                    exclusions.write_text(json.dumps(invalid), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        sample.verify_holdout(manifest, [exclusions])

    def test_offline_cli_does_not_expose_names_or_fetch(self):
        ids = [f"private{index}" for index in range(30)]
        with TemporaryDirectory() as directory, patch.object(sample, "fetch") as fetch:
            manifest = Path(directory) / "private-list.json"
            sample.dump(manifest, ids)
            argv = ["verify_holdout.py", str(manifest)]
            with patch.object(sample, "RESERVED", set(map(sample.id_digest, ids))), \
                    patch.object(sample, "HOLDOUT_SHA256", sha256(manifest.read_bytes()).hexdigest()), \
                    patch.object(sys, "argv", argv):
                with redirect_stdout(io.StringIO()) as success:
                    verify_holdout.main()
                self.assertEqual(json.loads(success.getvalue())["reserved_count"], 30)
                self.assertNotIn("private", success.getvalue())
                nested = Path(directory) / "private-nested.json"
                nested.write_text("[" * 200_000)
                for exclusion in (manifest, nested, Path(directory) / "private-missing.json"):
                    with self.subTest(exclusion=exclusion.name), patch.object(sys, "argv", [*argv, "--exclude", str(exclusion)]):
                        with redirect_stderr(io.StringIO()) as failure, self.assertRaises(SystemExit) as error:
                            verify_holdout.main()
                        self.assertEqual(error.exception.code, 2)
                        self.assertNotIn("private", failure.getvalue())
            fetch.assert_not_called()

    def test_holdout_missing_reference_stops_before_task_fetch(self):
        slug = "syntheticreserved"
        files = [sample.PAPER_META, sample.REFERENCE_CSV, *[f"tasks/{slug}/{f}" for f in sample.FILES]]
        rows = [f"{slug},{name},1,true" for name in sample.INSTANCES]
        for direction, references in (("min", []), ("min", rows[:-1]), ("", rows)):
            table = "\n".join(["task_id,instance,objective_value,feasible", *references])
            data = {sample.PAPER_META: json.dumps([dict(paper_id=slug, direction=direction)]).encode(),
                    sample.REFERENCE_CSV: gzip.compress(table.encode())}
            with self.subTest(direction=direction, references=len(references)), TemporaryDirectory() as directory, \
                    patch.object(sample, "RESERVED", {sample.id_digest(slug)}):
                root = Path(directory)
                sample.dump(root / "index", dict(id=sample.DATASET, sha=sample.REVISION, private=False,
                                                 gated=False, siblings=[dict(rfilename=f) for f in files]))
                argv = ["sample.py", str(root / "index"), str(root / "output"), "--holdout", "--task", slug]
                with patch.object(sys, "argv", argv), patch.object(sample, "fetch", side_effect=data.__getitem__):
                    with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                        sample.main()
                    self.assertIn("all reference values", errors.getvalue())
                    self.assertFalse((root / "output").exists())
                # An ordinary explicit task may lack references. It gets past this check to its own missing title.
                with patch.object(sample, "RESERVED", frozenset()), patch.object(sys, "argv", [a for a in argv if a != "--holdout"]), \
                        patch.object(sample, "fetch", side_effect=data.__getitem__), self.assertRaises(KeyError):
                    sample.main()

    def test_selection_and_normalization_without_downloads(self):
        metadata = []
        indexed = set()
        references = ["task_id,instance,objective_value,feasible"]
        for group, category in enumerate(sample.STRATA):
            for index, formulation in enumerate(sorted(sample.FORMULATIONS)):
                slug = f"toy{group}{index}"
                metadata.append({"paper_id": slug, "problem_class": category, "category": "synthetic",
                                 "formulation_type": formulation, "direction": "min"})
                indexed.update(f"tasks/{slug}/{name}" for name in sample.FILES)
                references.extend(f"{slug},{key},4,true" for key in sample.INSTANCES)
        values = sample.references(gzip.compress("\n".join(references).encode()))
        selected = sample.choose(metadata, indexed, values)
        self.assertEqual(len(selected), 24)
        self.assertEqual({paper["formulation_type"] for paper in selected}, sample.FORMULATIONS)

        def fixture(relative):
            if relative.endswith("feasibility_check.py"):
                return CHECKER.encode()
            if relative.endswith("problem_description.txt"):
                return b"Return the input minimum."
            return b'{"minimum":4}'

        with TemporaryDirectory() as directory, patch.object(sample, "fetch", side_effect=fixture) as fetch:
            root = Path(directory)
            slug = selected[0]["paper_id"]
            record = sample.prepare_task(selected[0], root)
            self.assertEqual(set(record["normalized"]),
                             {"task.json", "feasibility_check.py", *sample.INSTANCES.values()})
            self.assertTrue((root / slug / "task.json").is_file())
            self.assertEqual({call.args[0] for call in fetch.call_args_list},
                             {f"tasks/{slug}/{name}" for name in sample.FILES})


if __name__ == "__main__":
    unittest.main()
