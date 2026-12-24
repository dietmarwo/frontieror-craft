"""Upload without an unready problem, and recommend an archive of checked floors."""
from datetime import UTC, datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

from test_qualification import auto, flow, populate_qualification, profile, retain_slugs, q
from auto_batch import populate
import emit
import recommend
import round as workflow

FRAMEWORK = Path(__file__).resolve().parents[1] / "framework"
SKIPPED = "case_00"
REASON = "checked floors, no stress evidence yet"


def command(program, *args, status=0):
    """Run the real command line. Refusals go to stderr with a nonzero status."""
    done = subprocess.run([sys.executable, "-B", FRAMEWORK / program, *map(str, args)],
                          capture_output=True, text=True, timeout=300)
    if done.returncode != status:
        raise AssertionError(f"{program} {args}: {done.returncode}\n{done.stdout}\n{done.stderr}")
    return done.stdout if status == 0 else done.stderr + done.stdout


def receipt_of(text):
    """build prints its preflight lines before the JSON receipt."""
    return json.loads(text[text.index("{\n"):])


def use_model(root, slug):
    """Without a local contract the task waits for a chat reply."""
    path = root / "inputs" / slug / "task.json"
    task = flow.read(path)
    del task["auto_contract"]
    flow.save(path, task)


def relock(bundle):
    """Rewrite the inventory, as someone editing evidence and hashes together would."""
    workflow.save(bundle / "automation-lock.json", auto.archive_record(bundle))


def repack(bundle):
    with zipfile.ZipFile(bundle / "replay/candidate.zip", "w") as out:
        for path in sorted((bundle / "replay/algorithms").iterdir()):
            out.writestr(f"{path.name}/solve.py", (path / "solve.py").read_bytes())


class PartialRound(unittest.TestCase):
    """Ten tasks through the command line, one without a usable reply."""

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name)
        root = cls.root = cls.base / "round"
        populate_qualification(root)
        use_model(root, SKIPPED)
        cls.slugs = sorted(p.name for p in (root / "inputs").iterdir())
        cls.packed = [s for s in cls.slugs if s != SKIPPED]
        cls.config = profile()
        flow.save(cls.base / "config.json", cls.config)
        (cls.base / "slugs.txt").write_text("\n".join(cls.slugs) + "\n")
        command("qualification.py", "prepare", root, cls.base / "config.json", cls.base / "slugs.txt",
                "--stage", "qualification", "--round", 1, "--attempts", 1)
        report = json.loads(command("auto.py", "--root", root, "run", "--floor-only", status=2))
        bad = cls.base / "bad.py"
        bad.write_text("I cannot write this solver.\n")
        command("auto.py", "--root", root, "record", SKIPPED, report[SKIPPED]["request_id"], bad,
                "--model", "synthetic fixture")
        command("auto.py", "--root", root, "run", "--floor-only", status=1)
        cls.bundle = cls.base / "bundle"
        cls.refused = command("auto.py", "--root", root, "build", cls.bundle, status=1)
        assert not cls.bundle.exists()
        cls.built = receipt_of(command("auto.py", "--root", root, "build", cls.bundle,
                                       "--allow-missing", SKIPPED))
        cls.archive = cls.bundle / "replay/candidate.zip"
        cls.lock = flow.read(cls.bundle / "frozen/round-lock.json")

    def damaged(self, tag):
        copy = self.base / tag
        shutil.copytree(self.bundle, copy)
        self.addCleanup(shutil.rmtree, copy)
        return copy

    def plan(self, archive=None, bundle="bundle", name="plan.json"):
        identity = recommend.identities(archive or self.archive, self.root / "inputs")
        for record in identity["problems"].values():
            record["floor"] = True
        plan = {**identity, "version": 1, "image": self.config["image"], "packages": self.config["packages"],
                "inputs_root": "round/inputs", "floors": {"bundle": str(bundle), "reason": REASON}}
        flow.save(self.base / name, plan)
        return self.base / name, plan

    def test_build_refusals(self):
        self.assertIn(f"{SKIPPED}: missing selection", self.refused)
        self.assertIn(f"--allow-missing {SKIPPED}", self.refused)
        for names, message in ((["case_01"], "has a selection"), ([SKIPPED, "nowhere"], "no such input task"),
                               ([SKIPPED, SKIPPED], "only once")):
            options = [x for name in names for x in ("--allow-missing", name)]
            output = self.base / "refused"
            with self.subTest(names=names):
                text = command("auto.py", "--root", self.root, "build", output, *options, status=1)
                self.assertIn(message, text)
                self.assertFalse(output.exists())

    def test_bundle_verify_handoff_and_second_replay(self):
        self.assertEqual(self.built["problems"], 9)
        self.assertEqual(self.built["missing"], [SKIPPED])
        self.assertEqual(json.loads(command("auto.py", "--root", self.bundle, "verify")), self.built)
        self.assertEqual(list(self.lock["problems"]), self.packed)
        reason = self.lock["missing"][SKIPPED]
        self.assertTrue(reason.startswith("failed: "), reason)
        self.assertLessEqual(len(reason), 200)
        self.assertNotIn(str(self.base), reason)
        # The bundle keeps the left-out task for the roster check.
        self.assertTrue((self.bundle / "frozen/inputs" / SKIPPED / "task.json").is_file())
        self.assertTrue((self.bundle / "frozen/automation" / SKIPPED / "floor-1/reply.json").is_file())
        with zipfile.ZipFile(self.archive) as packed:
            self.assertEqual(packed.namelist(), [f"{s}/solve.py" for s in self.packed])

        handoff = json.loads(command("qualification.py", "handoff", self.bundle))
        self.assertEqual(handoff["problems"], 9)
        self.assertEqual(handoff["missing"], {SKIPPED: reason})
        self.assertEqual(sorted(handoff["tasks"]), self.packed)
        self.assertEqual(sorted(handoff["risks"]), self.packed)

        again = self.base / "again"
        self.addCleanup(shutil.rmtree, again)
        command("round.py", "--root", self.bundle / "frozen", "replay", again)
        self.assertEqual((again / "candidate.zip").read_bytes(), self.archive.read_bytes())

        class NoPortal:
            def __getattr__(self, name):
                raise AssertionError(f"portal call: {name}")

        def confirm(question):
            raise AssertionError("asked to confirm")

        with self.assertRaisesRegex(ValueError, f"leaves out {SKIPPED}.*portal dashboard"):
            workflow.submit(again, "python-3.14", None, NoPortal(), confirm,
                            now=lambda: datetime(2026, 12, 22, 12, tzinfo=UTC))
        self.assertFalse((again / "ledger.json").exists())

    def test_broken_records_of_a_left_out_task_do_not_block_handoff(self):
        copy = self.damaged("broken")
        result = copy / "frozen/automation" / SKIPPED / "floor-1/result.json"
        result.write_text(result.read_text() + "\n")
        relock(copy)
        self.assertEqual(q.handoff(copy)["problems"], 9)

    def test_handoff_needs_the_official_runs_and_lists_failed_extra_trials(self):
        slug = self.packed[0]
        for change, message in (("extra", None), ("official", "unchecked result"), ("absent", "unchecked result"),
                                ("unchecked", "unchecked result")):
            with self.subTest(change=change):
                copy = self.damaged(f"handoff-{change}")
                task = flow.read(copy / "frozen/inputs" / slug / "task.json")
                path = copy / "replay/preflight.json"
                report = flow.read(path)
                rows = report["problems"][slug]
                self.assertTrue(all(workflow.official_run(task, row) for row in rows))
                if change == "extra":
                    rows.append({"instance": rows[0]["instance"], "limit": rows[0]["limit"] + 1, "error": "late"})
                elif change == "official":
                    rows[0]["error"] = "late"
                elif change == "absent":
                    rows[0]["limit"] += 1
                else:
                    rows[0]["independent_checker"] = False
                flow.save(path, report)
                relock(copy)
                if message:
                    with self.assertRaisesRegex(ValueError, message):
                        q.handoff(copy)
                else:
                    risks = q.handoff(copy)["risks"]
                    self.assertEqual(risks[slug]["failed_extra_trials"], [rows[0]["instance"]])
                    self.assertNotIn("failed_extra_trials", risks[self.packed[1]])

    def test_after_accepts_nine_or_ten_rows(self):
        rows = [{"slug": s, "instances": []} for s in self.packed]
        skipped = {"slug": SKIPPED, "instances": []}
        entry = {"id": "synthetic-partial-fixture-0001", "at": "2026-12-22T15:30:00Z",
                 "archive_sha256": self.built["archive_sha256"]}
        (self.base / "installed.txt").write_text("\n".join(self.config["packages"]) + "\n")
        for name, given in (("nine", rows), ("ten", [skipped, *rows])):
            flow.save(self.base / f"{name}.json", {**entry, "problems": given})
            target = self.base / f"receipt-{name}.json"
            printed = json.loads(command("qualification.py", "receipt", self.bundle, self.base / f"{name}.json",
                                         self.base / "installed.txt", target))
            self.assertEqual(printed["missing"], [SKIPPED])
            record = flow.read(target)
            self.assertEqual(record["missing"], self.lock["missing"])
            self.assertEqual(record["problems"], given)
        other = {"slug": "nowhere", "instances": []}
        for given in (rows[:-1], rows[:-1] + [skipped], rows + rows[:1], rows + [skipped, skipped],
                      rows + [other], rows + [skipped, other]):
            with self.subTest(given=len(given)), self.assertRaisesRegex(ValueError, "exactly once"):
                q.after(self.bundle, {**entry, "problems": given}, self.config["packages"],
                        self.base / "refused.json")
        self.assertFalse((self.base / "refused.json").exists())

    def test_lock_coverage(self):
        frozen = self.bundle / "frozen"
        workflow.verify_record(frozen, self.lock)
        reason = self.lock["missing"][SKIPPED]
        for missing in (None, {}, {SKIPPED: reason, "case_01": reason}, {SKIPPED: reason, "nowhere": reason},
                        {SKIPPED: 1}, [SKIPPED]):
            changed = {**self.lock, "missing": missing}
            if missing is None:
                del changed["missing"]
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "Problem coverage"):
                workflow.verify_record(frozen, changed)
        short = {**self.lock, "problems": {s: r for s, r in self.lock["problems"].items() if s != "case_01"}}
        with self.assertRaisesRegex(ValueError, "Problem coverage"):
            workflow.verify_record(frozen, short)
        for missing in ({"nowhere": "x"}, dict.fromkeys(self.slugs, "x")):
            with self.assertRaisesRegex(ValueError, "keep at least one"):
                workflow.freeze(frozen, "unused", missing)

    def test_edited_missing_map(self):
        copy = self.damaged("edited")
        for name, message in (("frozen", "Round lock mismatch"), ("replay", "Build evidence or archive changed")):
            path = copy / name / "round-lock.json"
            lock = flow.read(path)
            lock["missing"][SKIPPED] = "nothing to see"
            workflow.save(path, lock)
            if name == "replay":
                report = flow.read(copy / "replay/preflight.json")
                report["lock_sha256"] = flow.sha(path)
                workflow.save(copy / "replay/preflight.json", report)
            with self.subTest(edited=name), self.assertRaisesRegex(ValueError, message):
                auto.verify(copy)

    def test_missing_task_with_a_selection(self):
        # Drop a selected task consistently from lock, replay, archive and inventory.
        copy = self.damaged("forged")
        for name in ("frozen", "replay"):
            path = copy / name / "round-lock.json"
            lock = flow.read(path)
            del lock["problems"]["case_01"]
            lock["missing"]["case_01"] = "forged"
            workflow.save(path, lock)
        shutil.rmtree(copy / "replay/algorithms/case_01")
        report = flow.read(copy / "replay/preflight.json")
        del report["problems"]["case_01"]
        report["lock_sha256"] = flow.sha(copy / "replay/round-lock.json")
        workflow.save(copy / "replay/preflight.json", report)
        repack(copy)
        relock(copy)
        with self.assertRaisesRegex(ValueError, "case_01: listed as missing but has a selection"):
            auto.verify(copy)

    def test_floor_gate_on_the_command_line(self):
        path, plan = self.plan()
        receipt = self.base / "recommendation.json"
        self.addCleanup(receipt.unlink)
        created = command("recommend.py", self.archive, path, "--output", receipt)
        self.assertEqual(command("recommend.py", self.archive, path, "--verify", receipt), created)
        result = flow.read(receipt)
        self.assertEqual(result["status"], "recommended-floors")
        self.assertEqual(result["evidence"], {slug: {"floor": {
            "reason": REASON, "bundle_archive_sha256": self.built["archive_sha256"], "public_cases": 2,
        }} for slug in self.packed})
        self.assertEqual(result["missing"], [SKIPPED])
        plan["floors"]["reason"] = "another reason"
        flow.save(path, plan)
        self.assertIn("stale or modified", command("recommend.py", self.archive, path, "--verify",
                                                   receipt, status=1))

    def test_floor_gate_plan_refusals(self):
        path, plan = self.plan(bundle=self.bundle)
        previous = {"archive": "bundle/replay/candidate.zip", "archive_sha256": self.built["archive_sha256"],
                    "submission_id": "synthetic"}

        def refused(message, change):
            changed = json.loads(json.dumps(plan))
            change(changed)
            flow.save(path, changed)
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                recommend.review(self.archive, path)

        def use_previous(value, slugs):
            for slug in slugs:
                del value["problems"][slug]["floor"]
                value["problems"][slug]["previous_upload"] = previous

        flow.save(path, {**plan, "stage": "testing"})
        self.assertEqual(recommend.review(self.archive, path)["status"], "recommended-floors")
        mixed = json.loads(json.dumps(plan))
        use_previous(mixed, self.packed[1:])
        flow.save(path, mixed)
        self.assertEqual(recommend.review(self.archive, path)["status"], "recommended-floors")

        refused("floors block in the plan", lambda p: p.pop("floors"))
        refused("floors block in the plan", lambda p: p["problems"]["case_01"].update(floor=False))
        refused("floors block in the plan", lambda p: p["problems"]["case_01"].update(floor=1))
        refused("exactly one", lambda p: p["problems"]["case_01"].update(previous_upload=previous))
        refused("exactly one", lambda p: p["problems"]["case_01"].pop("floor"))
        refused("No problem uses the floors block", lambda p: use_previous(p, self.packed))
        refused("differ from the floors bundle", lambda p: p.update(image="python-3.12"))
        refused("differ from the floors bundle", lambda p: p.update(packages=p["packages"][1:]))
        refused("differ from the floors bundle", lambda p: p.update(packages=p["packages"] + ["numpy==2.0.0"]))
        for block in ({"bundle": str(self.bundle)}, {"bundle": str(self.bundle), "reason": " "},
                      {"bundle": str(self.bundle), "reason": 1}, {"reason": REASON}, None,
                      {"bundle": str(self.bundle), "reason": REASON, "force": True}):
            refused("nonempty reason", lambda p: p.update(floors=block))

    def test_floor_gate_needs_the_same_verified_bundle(self):
        other = self.base / "other.zip"
        with zipfile.ZipFile(self.archive) as source, zipfile.ZipFile(other, "w") as out:
            for name in source.namelist():
                out.writestr(name, source.read(name) + (b"# changed\n" if name.startswith("case_01/") else b""))
        path, _ = self.plan(other, self.bundle)
        with self.assertRaisesRegex(ValueError, "built a different archive"):
            recommend.review(other, path)

        # The archive matches the bundle's zip, but not the solver the lock froze.
        copy = self.damaged("swapped")
        solver = copy / "replay/algorithms/case_01/solve.py"
        saved = solver.read_bytes()
        solver.write_bytes(saved + b"# changed\n")
        repack(copy)
        solver.write_bytes(saved)
        relock(copy)
        path, _ = self.plan(copy / "replay/candidate.zip", copy)
        with self.assertRaisesRegex(ValueError, "archived solver differs"):
            recommend.review(copy / "replay/candidate.zip", path)

        copy = self.damaged("unverified")
        source = copy / "frozen/generation/case_01.py"
        source.write_text(source.read_text() + "# changed\n")
        path, _ = self.plan(bundle=copy)
        with self.assertRaisesRegex(ValueError, "floors bundle failed verification"):
            recommend.review(self.archive, path)

    def test_floor_gate_needs_the_inputs_of_the_bundle(self):
        other = self.base / "other"
        shutil.copytree(self.root / "inputs", other / "inputs")
        self.addCleanup(shutil.rmtree, other)
        task = flow.read(other / "inputs/case_01/task.json")
        flow.save(other / "inputs/case_01/task.json", dict(task, note="edited after the build"))
        identity = recommend.identities(self.archive, other / "inputs")
        _, plan = self.plan(name="unused.json")
        problems = {slug: dict(record, floor=True) for slug, record in identity["problems"].items()}
        flow.save(self.base / "other.json", dict(plan, inputs_root="other/inputs", problems=problems))
        with self.assertRaisesRegex(ValueError, "case_01: inputs_root differs"):
            recommend.review(self.archive, self.base / "other.json")

    def test_floor_gate_needs_checked_public_runs(self):
        copy = self.damaged("unchecked")
        preflight = copy / "replay/preflight.json"
        original = flow.read(preflight)
        path, _ = self.plan(bundle=copy)

        def review(change):
            report = json.loads(json.dumps(original))
            change(report["problems"]["case_10"])
            workflow.save(preflight, report)
            relock(copy)
            return recommend.review(self.archive, path)

        def official(rows):
            return [row for row in rows if row["limit"] == 300]

        self.assertEqual({row["limit"] for row in original["problems"]["case_10"]}, {10, 300})
        for tag, change in (
            ("no run", lambda rows: rows.remove(official(rows)[0])),
            ("error", lambda rows: official(rows)[1].update(error="late")),
            ("unchecked", lambda rows: official(rows)[0].update(independent_checker=False)),
        ):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "case_10/.*at 300 s"):
                review(change)
        # Only the official limit is required.
        kept = lambda rows: rows.__setitem__(slice(None), official(rows))
        self.assertEqual(review(kept)["status"], "recommended-floors")


class PublicInstances(unittest.TestCase):
    def test_only_public_instances_count_as_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            frozen = Path(temp) / "frozen"
            task = {"instances": ["real.json", "made.json"], "public_instances": ["real.json"], "seconds": 60}
            for path, value in (("inputs/toy/task.json", task), ("inputs/toy/real.json", {}),
                                ("automation/toy/selected.json", {"winner": "floor"})):
                workflow.save(frozen / path, value)
            current = {"solver_sha256": "a", "inputs_sha256": recommend._input_hash(frozen / "inputs", "toy")}
            row = {"instance": "real.json", "limit": 60, "independent_checker": True}
            floors = {"path": Path(temp), "reason": REASON, "archive_sha256": "b",
                      "problems": {"toy": {"algorithm_sha256": "a"}}, "preflight": {"toy": [row]}}
            result = recommend._floor(floors, "toy", current)
            self.assertEqual(result["public_cases"], 1)
            self.assertNotIn("warning", result)
            (frozen / "automation/toy/selected.json").write_text(json.dumps({"winner": "floor", "warning": "slow"}))
            self.assertEqual(recommend._floor(floors, "toy", current), dict(result, warning="slow"))
            workflow.save(frozen / "inputs/toy/task.json", dict(task, public_instances=[]))
            current["inputs_sha256"] = recommend._input_hash(frozen / "inputs", "toy")
            with self.assertRaisesRegex(ValueError, "no public instance"):
                recommend._floor(floors, "toy", current)


class SmallRounds(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "round"
        populate(self.root)
        retain_slugs(self.root, ["case_00", "case_01"])

    def test_surprise_in_one_task_does_not_stop_the_others(self):
        def process(root, slug, settings):
            if slug == "a":
                raise RecursionError("too deep")
            return {"status": "selected"}

        with tempfile.TemporaryDirectory() as temp:
            for slug in ("a", "b"):
                (Path(temp) / "inputs" / slug).mkdir(parents=True)
            with mock.patch.object(auto, "process", process):
                self.assertEqual(auto.batch(Path(temp), {}), {
                    "a": {"status": "failed", "error": "RecursionError: too deep"}, "b": {"status": "selected"}})

    def test_unnamed_and_empty(self):
        for slug in ("case_00", "case_01"):
            use_model(self.root, slug)
        command("auto.py", "--root", self.root, "run", status=2)
        output = self.base / "bundle"
        for names, message in ((["case_00"], "--allow-missing case_01"),
                               (["case_00", "case_01"], "select at least one")):
            options = [x for name in names for x in ("--allow-missing", name)]
            self.assertIn(message, command("auto.py", "--root", self.root, "build", output, *options, status=1))
            self.assertFalse(output.exists())

    def test_complete_bundle_and_selected_candidate(self):
        command("auto.py", "--root", self.root, "run")
        bundle = self.base / "bundle"
        receipt = receipt_of(command("auto.py", "--root", self.root, "build", bundle))
        self.assertEqual(set(receipt), {"status", "problems", "archive_sha256"})
        self.assertEqual(recommend._floor_bundle({"bundle": str(bundle), "reason": REASON}, self.base,
                                                 {"image": "python-3.12", "packages": []})["missing"], [])
        self.assertEqual(recommend._pins(["Lp_Ip.craft==1.0"]), recommend._pins(["lp-ip-craft==1.0"]))
        lock = flow.read(bundle / "frozen/round-lock.json")
        self.assertNotIn("missing", lock)
        with self.assertRaisesRegex(ValueError, "Problem coverage"):
            workflow.verify_record(bundle / "frozen", {**lock, "missing": {}})
        archive = bundle / "replay/candidate.zip"
        identity = recommend.identities(archive, self.root / "inputs")
        for record in identity["problems"].values():
            record["floor"] = True
        plan = self.base / "plan.json"
        flow.save(plan, {**identity, "version": 1, "image": "python-3.12", "packages": [],
                         "inputs_root": "round/inputs", "floors": {"bundle": "bundle", "reason": REASON}})
        with self.assertRaisesRegex(ValueError, "case_00: the bundle selected a candidate"):
            recommend.review(archive, plan)

        # A selection that no longer verifies is neither packed nor silently dropped.
        sample = self.root / "inputs/case_01/sample-5.json"
        sample.write_text(sample.read_text() + "\n")
        refused = command("auto.py", "--root", self.root, "build", self.base / "stale", status=1)
        self.assertIn("move automation/case_01 out of the workspace and run", refused)
        self.assertIn("has a selection", command("auto.py", "--root", self.root, "build", self.base / "stale",
                                                 "--allow-missing", "case_01", status=1))
        (self.root / "automation/case_01").rename(self.base / "aside")
        built = receipt_of(command("auto.py", "--root", self.root, "build", self.base / "stale",
                                   "--allow-missing", "case_01"))
        self.assertEqual(built["missing"], ["case_01"])

        # The advice works: the task starts again on the changed input.
        command("auto.py", "--root", self.root, "run")
        built = receipt_of(command("auto.py", "--root", self.root, "build", self.base / "again"))
        self.assertEqual(built["problems"], len(lock["problems"]))

    def test_checked_floor_is_not_dropped(self):
        path = self.root / "inputs/case_00/task.json"
        task = flow.read(path)
        source = emit.generate(task, [flow.read(path.parent / name) for name in task["instances"]])["floor"]
        use_model(self.root, "case_00")
        (self.base / "floor.py").write_text(source)

        def cli(*args, status=0):
            return command("auto.py", "--root", self.root, *args, status=status)

        report = json.loads(cli("run", status=2))
        cli("record", "case_00", report["case_00"]["request_id"], self.base / "floor.py", "--model", "synthetic fixture")
        report = json.loads(cli("run", status=2))
        self.assertIn("candidate-1", report["case_00"]["request"])
        bundle = self.base / "bundle"
        refused = cli("build", bundle, status=1)
        self.assertIn("run --finish", refused)
        self.assertNotIn("--allow-missing", refused)
        self.assertIn("has a checked floor", cli("build", bundle, "--allow-missing", "case_00", status=1))

        # Starting again gives the same first request, so the recorded reply can be used again.
        first = flow.read(self.root / "automation/case_00/floor-1/request.json")["request_id"]
        (self.root / "automation/case_00").rename(self.base / "aside")
        built = receipt_of(cli("build", bundle, "--allow-missing", "case_00"))
        self.assertEqual(built["missing"], ["case_00"])
        self.assertEqual(json.loads(cli("run", status=2))["case_00"]["request_id"], first)
        cli("record", "case_00", first, self.base / "floor.py", "--model", "synthetic fixture")
        cli("run", "--floor-only")
        self.assertNotIn("missing", receipt_of(cli("build", self.base / "complete")))

    def test_floor_records(self):
        folder = self.base / "automation"
        ok, bad = {"phase": "floor"}, {"phase": "full", "error": "late"}

        def checked(*records):
            shutil.rmtree(folder, ignore_errors=True)
            for name, content in records:
                (folder / name).mkdir(parents=True)
                (folder / name / "result.json").write_text(content if isinstance(content, str) else json.dumps(content))
            return auto.checked_floor(folder)

        self.assertFalse(checked())
        self.assertTrue(checked(("floor-1", {"tests": [ok, ok]})))
        self.assertTrue(checked(("floor-1", {"tests": [bad]}), ("floor-2", {"tests": [ok]})))
        self.assertFalse(checked(("floor-1", {"tests": [ok, bad]})))
        self.assertFalse(checked(("floor-1", {"tests": []})))
        self.assertFalse(checked(("candidate-1", {"tests": [ok]})))
        for damaged in ("", "{", "{}", "[]", "null", '{"tests": 1}', '{"tests": [1]}'):
            with self.subTest(damaged=damaged):
                self.assertFalse(checked(("floor-1", damaged)))
                self.assertTrue(checked(("floor-1", damaged), ("floor-2", {"tests": [ok]})))

    def test_the_resources_of_a_slow_floor_are_known(self):
        slug = "case_00"
        workflow.save(self.root / f"automation/{slug}/floor-1/result.json", {"tests": [bad := {"error": "late"}]})
        seen = []
        with mock.patch.object(auto.local_checker, "enabled", return_value=True), \
                mock.patch.object(auto.local_checker, "configured_resources", return_value="configured"), \
                mock.patch.object(auto.choose, "choose", lambda task, rows, **options: seen.append((rows, options)) or {"winner": "floor"}):
            self.assertTrue(auto.packable(self.root, slug))
        [(rows, options)] = seen
        self.assertEqual((rows, options["resources"], options["official_only"]), ({"floor": [bad]}, "configured", True))

    def test_damaged_floor_record_does_not_stop_the_others(self):
        use_model(self.root, "case_00")
        command("auto.py", "--root", self.root, "run", status=2)
        (self.root / "automation/case_00/floor-1/result.json").write_text("")
        refused = command("auto.py", "--root", self.root, "build", self.base / "bundle", status=1)
        self.assertIn("Try run --finish first", refused)
        built = receipt_of(command("auto.py", "--root", self.root, "build", self.base / "bundle",
                                   "--allow-missing", "case_00"))
        self.assertEqual(built["missing"], ["case_00"])

    def test_stray_input_folder(self):
        command("auto.py", "--root", self.root, "run")
        (self.root / "inputs/stray").mkdir()
        refused = command("auto.py", "--root", self.root, "build", self.base / "bundle", status=1)
        self.assertIn("inputs/stray has no task.json", refused)
        self.assertNotIn("--allow-missing", refused)

    def test_reason_is_short_and_free_of_the_build_path(self):
        frozen = self.base / "stage/frozen"
        state = {"status": "failed", "error": f"Missing record: {frozen}/automation/x/plan.json\nsecond line"}
        self.assertEqual(auto.missing_reason(state, frozen), "failed: Missing record: automation/x/plan.json")
        self.assertEqual(auto.missing_reason({"status": "failed", "errors": [{"error": "e" * 300}]}, frozen),
                         ("failed: " + "e" * 300)[:200])
        self.assertEqual(auto.missing_reason({"status": "awaiting_reply"}, frozen), "awaiting_reply")


if __name__ == "__main__":
    unittest.main()
