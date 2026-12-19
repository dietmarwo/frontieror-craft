"""Check immutable configuration and private handoff on synthetic inputs."""
from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from auto_batch import populate, auto, flow
import automation
import deployment
import emit
import guide_policy
import qualification as q


def profile(version="1.15.1"):
    entry = {"metadata": {"name": "highspy", "version": version, "license": "MIT"},
             "download_info": {"url": "https://example.org/highspy.whl?private=1",
                               "archive_info": {"hashes": {"sha256": "1" * 64}}}, "requested": True}
    report = {"environment": {"implementation_name": "cpython", "python_version": "3.14",
                              "python_full_version": "3.14.1", "platform_machine": "x86_64",
                              "sys_platform": "linux"}, "install": [entry]}
    return deployment.profile(report, "python-3.14", [f"highspy=={version}"], "b" * 40)


QUALIFICATION_LIMITS = {
    **dict.fromkeys(("case_00", "case_01", "case_02", "case_03"), 10),
    **dict.fromkeys(("case_05", "case_06", "case_07"), 60),
    **dict.fromkeys(("case_10", "case_11", "case_12"), 300),
}


def retain_slugs(root, slugs):
    for task in (root / "inputs").iterdir():
        if task.name not in slugs:
            shutil.rmtree(task)


def populate_qualification(root):
    populate(root)
    retain_slugs(root, QUALIFICATION_LIMITS)


class Qualification(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "round"
        populate_qualification(self.root)
        self.slugs = sorted(p.name for p in (self.root / "inputs").iterdir())

    def test_complete_roster(self):
        config = profile()
        self.assertNotIn("private=1", str(config))
        with self.assertRaises(ValueError):
            q.prepare(self.root, config, "qualification", 1, self.slugs[:-1])
        with self.assertRaises(ValueError):
            q.prepare(self.root, config, "qualification", 5, self.slugs)
        record = q.prepare(self.root, config, "qualification", 1, self.slugs)
        self.assertEqual(record["tasks"], 10)
        self.assertEqual(q.progress(self.root)["deployment_sha256"], record["deployment_sha256"])
        with self.assertRaises(ValueError):
            auto.settings_for(self.root, packages=[])
        with self.assertRaises(ValueError):
            q.prepare(self.root, config, "qualification", 1, self.slugs)
        (self.root / "inputs/case_00/sample-5.json").write_text("{}")
        with self.assertRaises(ValueError):
            auto.settings_for(self.root)

    def test_wrong_qualification_sizes(self):
        for count in (9, 11, 15):
            root = self.root.parent / f"round-{count}"
            populate(root)
            slugs = sorted(p.name for p in (root / "inputs").iterdir())[:count]
            retain_slugs(root, slugs)
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "exactly 10 tasks"):
                q.prepare(root, profile(), "qualification", 1, slugs)
            self.assertFalse((root / "automation").exists())

    def test_final_uses_announced_roster(self):
        retain_slugs(self.root, self.slugs[:1])
        slug = self.slugs[0]
        task_path = self.root / "inputs" / slug / "task.json"
        task = flow.read(task_path)
        (task_path.parent / task.pop("checker")).unlink()
        task["seconds"] = 120
        flow.save(task_path, task)
        record = q.prepare(self.root, profile(), "final", 1, [slug])
        self.assertEqual(record["tasks"], 1)
        self.assertEqual(set(q.progress(self.root)["tasks"]), {slug})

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
        with self.assertRaisesRegex(ValueError, "requires organizer instances and checker"):
            q.prepare(self.root, profile(), "qualification", 1, self.slugs)

    def test_record_outside_bundle(self):
        target = self.root / "receipt.json"
        bundle = self.root / "bundle"
        info = {"tasks": {"toy": {}}, "archive_sha256": "e" * 64,
                "expected_packages": ["highspy==1.15.1"]}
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


    def test_receipt_package_comparison_and_cli_status(self):
        bundle = self.root / "bundle"
        result_path = self.root / "submission.json"
        installed_path = self.root / "installed.txt"
        receipt_path = self.root / "receipt.json"
        info = {"tasks": {"toy": {}}, "archive_sha256": "e" * 64,
                "expected_packages": ["lp-ip-craft==0.39.0", "numpy==2.5.3", "scipy==1.18.1"]}
        flow.save(result_path, {"id": "a" * 20, "at": "2026-12-17T15:30:00Z",
                                "archive_sha256": info["archive_sha256"],
                                "problems": [{"slug": "toy", "instances": []}]})
        installed = ["LP_IP.Craft==0.39.0", "NumPy==2.5.0", "numpy==2.5.0", "typing_extensions==4.16.0"]
        installed_path.write_text("\n".join(installed) + "\n")
        args = ["qualification.py", "receipt", str(bundle), str(result_path),
                str(installed_path), str(receipt_path)]
        with patch.object(q, "handoff", return_value=info), patch("sys.argv", args):
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(q.main(), 1)
            result = json.loads(stdout.getvalue())
            receipt = flow.read(receipt_path)
            self.assertEqual(result["record_sha256"], flow.sha(receipt_path))
            self.assertEqual(receipt["installed"], sorted(installed))
            self.assertEqual(result["package_comparison"], receipt["package_comparison"])
            self.assertEqual(result["package_comparison"], {
                "matched": False, "missing": ["scipy==1.18.1"], "version_drift": [],
                "ambiguous": [{"package": "numpy", "pins": ["NumPy==2.5.0", "numpy==2.5.0"]}],
            })
            installed_path.write_text("LP_IP.Craft==0.39.0\nnumpy==2.5.0\nscipy==1.18.1\n")
            with self.assertRaises(FileExistsError), redirect_stdout(io.StringIO()):
                q.main()
            self.assertEqual(result["record_sha256"], flow.sha(receipt_path))
            drift = q.after(bundle, flow.read(result_path), installed_path.read_text().splitlines(),
                            self.root / "version-drift.json")
            self.assertFalse(drift["package_comparison"]["matched"])
            self.assertEqual(drift["package_comparison"]["version_drift"],
                             [{"package": "numpy", "expected": "2.5.3", "installed": "2.5.0"}])
            installed_path.write_text("LP_IP.Craft==0.39.0\nnumpy==2.5.3\nscipy==1.18.1\n")
            args[-1] = str(self.root / "valid-receipt.json")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(q.main(), 0)

    def call(self, *args, status=0):
        output = io.StringIO()
        with redirect_stdout(output):
            actual = auto.main(["--root", str(self.root), *map(str, args)])
        self.assertEqual(actual, status, output.getvalue())
        return json.loads(output.getvalue())

    def test_real_offline_handoff(self):
        slug = "case_00"
        base = self.root.parent
        task_path = self.root / "inputs" / slug / "task.json"
        task = flow.read(task_path)
        instances = [flow.read(task_path.parent / name) for name in task["instances"]]
        source = base / "floor.py"
        source.write_text(emit.generate(task, instances)["candidate"])
        del task["auto_contract"]
        flow.save(task_path, task)
        rejected = base / "rejected.py"
        rejected.write_text(
            "def floor(instance):\n    return {'objective_value': -1, 'selected': [999]}\n"
            "def improve(instance, start, deadline, publish):\n    pass\n"
        )
        config = profile()
        expected_slugs = sorted(QUALIFICATION_LIMITS)
        self.assertEqual(self.slugs, expected_slugs)
        prepared = q.prepare(self.root, config, "qualification", 1, self.slugs, attempts=1)
        deployed = flow.read(self.root / "automation/deployment.json")
        self.assertEqual(prepared["deployment_sha256"], flow.digest(deployed))
        self.assertEqual(deployed["config"]["framework"], deployment.framework_files())
        self.assertTrue(all(r["status"] == "planned" for r in self.call("plan").values()))

        first = self.call("run", status=2)
        pending = first[slug]["request_id"]
        paused = flow.inventory(self.root)
        status = q.progress(self.root)
        self.assertEqual(status["tasks"][slug]["pending"], [pending])
        self.assertEqual(status["deployment_sha256"], prepared["deployment_sha256"])
        second = self.call("run", status=2)
        self.assertEqual(first, second)
        self.assertEqual(flow.inventory(self.root), paused)

        self.call("record", slug, pending, source, "--model", "synthetic fixture")
        candidate = self.call("run", status=2)[slug]["request_id"]
        self.assertNotEqual(candidate, pending)
        self.assertTrue(q.progress(self.root)["tasks"][slug]["floor"])
        self.call("record", slug, candidate, rejected, "--model", "synthetic fixture")
        final = self.call("run")
        self.assertEqual(final[slug]["winner"], "floor")
        self.assertEqual(set(final), set(expected_slugs))
        self.assertTrue(all(r["status"] == "selected" for r in final.values()))
        self.assertEqual(self.call("run"), final)

        bundle = base / "bundle"
        verified = auto.build(self.root, bundle)
        self.assertEqual(auto.verify(bundle), verified)
        handoff = q.handoff(bundle)
        self.assertEqual(handoff["problems"], 10)
        self.assertTrue(handoff["risks"][slug]["retained_floor"])
        self.assertTrue(handoff["risks"][slug]["errors"])
        self.assertEqual(handoff["deployment_sha256"], prepared["deployment_sha256"])
        self.assertEqual(handoff["image"], config["image"])
        self.assertEqual(handoff["extra_packages"], config["extras"])
        self.assertEqual(handoff["expected_packages"], config["packages"])
        self.assertEqual(handoff["image_packages"], config["image_packages"])
        self.assertEqual(handoff[guide_policy.FIELD], guide_policy.CURRENT)
        archive = bundle / handoff["archive"]
        self.assertEqual(handoff["archive_sha256"], flow.sha(archive))
        lock = flow.read(bundle / "frozen/round-lock.json")
        evidence = flow.read(bundle / "replay/preflight.json")["problems"]
        self.assertEqual(sum(map(len, evidence.values())), 32)
        self.assertEqual(sorted(evidence), expected_slugs)
        self.assertEqual(sorted(handoff["tasks"]), expected_slugs)
        with zipfile.ZipFile(archive) as zf:
            self.assertEqual(set(zf.namelist()), {f"{s}/solve.py" for s in expected_slugs})
            for name in expected_slugs:
                item = handoff["tasks"][name]
                frozen = bundle / "frozen"
                generation = frozen / "generation" / f"{name}.py"
                self.assertEqual(flow.sha(generation), final[name]["source_sha256"])
                self.assertEqual(item["algorithm_sha256"], sha256(zf.read(f"{name}/solve.py")).hexdigest())
                request = flow.read(frozen / lock["problems"][name]["request"])
                self.assertEqual(request["request_id"], item["request_id"])
                self.assertEqual(request["packages"], config["packages"])
                self.assertEqual(request["framework"], automation.framework())
                self.assertEqual(request[guide_policy.FIELD], guide_policy.CURRENT)
                task = flow.read(frozen / "inputs" / name / "task.json")
                seconds = QUALIFICATION_LIMITS[name]
                names = {"sample-5.json", "sample-7.json"}
                self.assertEqual(item["limits"], dict.fromkeys(names, seconds))
                self.assertEqual(len(evidence[name]), len(names) * len({10, seconds}))
                self.assertEqual({(r["instance"], r["limit"]) for r in evidence[name]},
                                 {(case, limit) for case in names for limit in {10, seconds}})
                self.assertTrue(all(r["independent_checker"] and
                                    r["objective"] == task["references"][r["instance"]]
                                    for r in evidence[name]))

        inventory = flow.inventory(bundle)
        result = {"id": "synthetic-qualification-fixture-001", "at": "2026-12-17T15:30:00Z",
                  "archive_sha256": handoff["archive_sha256"],
                  "problems": [{"slug": name, "instances": [
                      {"file": case, "time_limit_s": seconds}
                      for case, seconds in item["limits"].items()
                  ]} for name, item in handoff["tasks"].items()]}
        destination = base / "receipt.json"
        installed = config["packages"]
        for change, message in (
            ({"id": "truncated"}, "full submission identifier"),
            ({"archive_sha256": "0" * 64}, "different archive"),
            ({"problems": result["problems"][:-1]}, "all problem rows exactly once"),
            ({"problems": result["problems"] + result["problems"][:1]}, "all problem rows exactly once"),
            ({"problems": result["problems"][:-1] + [{"slug": "unexpected"}]},
             "all problem rows exactly once"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                q.after(bundle, result | change, installed, destination)
        receipt = q.after(bundle, result, installed, destination)
        self.assertEqual(receipt["record_sha256"], flow.sha(destination))
        self.assertEqual(flow.read(destination)["submission_id"], result["id"])
        self.assertEqual(flow.read(destination)["installed"], installed)
        with self.assertRaises(FileExistsError):
            q.after(bundle, result, installed, destination)
        self.assertEqual(receipt["record_sha256"], flow.sha(destination))
        self.assertEqual(flow.inventory(bundle), inventory)

        for path, mutate, message in (
            ("replay/candidate.zip", lambda p: p.write_bytes(b"altered"), "archive"),
            ("frozen/generation/case_00.py", lambda p: p.write_text("# changed"), "changed generation"),
        ):
            copy = base / "damaged"
            shutil.copytree(bundle, copy)
            mutate(copy / path)
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, message):
                q.handoff(copy)
            shutil.rmtree(copy)

        copy = base / "different-profile"
        populate_qualification(copy)
        distinct = q.prepare(copy, profile("1.16.0"), "qualification", 1, expected_slugs)
        self.assertNotEqual(distinct["deployment_sha256"], prepared["deployment_sha256"])
        self.assertEqual(flow.inventory(bundle), inventory)
        self.assertEqual(q.progress(self.root)["deployment_sha256"], prepared["deployment_sha256"])

    def test_fails_closed_before_generation(self):
        base = self.root.parent
        for tag, slugs in (
            ("missing", self.slugs[:-1]),
            ("duplicate", self.slugs[:-1] + self.slugs[:1]),
            ("different", self.slugs[:-1] + ["unexpected"]),
        ):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "roster differs"):
                q.prepare(self.root, profile(), "qualification", 1, slugs)
            self.assertFalse((self.root / "automation").exists())

        missing_checker = base / "missing-checker"
        shutil.copytree(self.root, missing_checker)
        (missing_checker / "inputs/case_00/checker.py").unlink()
        with self.assertRaisesRegex(ValueError, "requires organizer instances and checker"):
            q.prepare(missing_checker, profile(), "qualification", 1, self.slugs)
        self.assertFalse((missing_checker / "automation").exists())

        for changes, message in (({"slug": "unexpected"}, "Mismatched slug"),
                                 ({"limits": {"sample-5.json": 120}}, "unexpected time limit")):
            task_path = self.root / "inputs/case_00/task.json"
            task = flow.read(task_path)
            flow.save(task_path, task | changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                q.prepare(self.root, profile(), "qualification", 1, self.slugs)
            self.assertFalse((self.root / "automation").exists())
            flow.save(task_path, task)

        q.prepare(self.root, profile(), "qualification", 1, self.slugs)
        for tag, path, changes, message in (
            ("packages", "settings.json", {"packages": []}, "Package set changed"),
            ("policy", "deployment.json", {}, "Unsupported guide_policy_version"),
        ):
            copy = base / tag
            shutil.copytree(self.root, copy)
            target = copy / "automation" / path
            value = flow.read(target)
            if tag == "policy":
                value["config"][guide_policy.FIELD] = "unknown-fixture-version"
            flow.save(target, value | changes)
            before = flow.inventory(copy)
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, message):
                auto.settings_for(copy)
            self.assertEqual(flow.inventory(copy), before)


if __name__ == "__main__":
    unittest.main()
