import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan_slot import prepare  # noqa: E402
from slot_review import plan_digest, review  # noqa: E402


def entry(index, sources):
    problems = [dict(slug=slug, instances=[dict(name="row1", set="private", score=1 + index / 100)])
                for slug in sources]
    return dict(id=index, algorithms={slug: hashlib.sha256(source).hexdigest() for slug, source in sources.items()},
                result=dict(status="completed", problems=problems))


class TestPlan(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / "test.zip"
        self.data = dict(a=b"x=1", b=b"y=1", c=b"z=2")
        with zipfile.ZipFile(self.archive, "w") as packed:
            for slug, source in self.data.items():
                packed.writestr(slug + "/solve.py", source)
        self.ledger = [entry(1, dict(self.data, a=b"x=2")), entry(2, dict(self.data, b=b"y=2"))]
        self.request = dict(stage="testing", remaining=2, reserved=1, context="same",
                            contexts={"1": "same", "2": "same"},
                            problems=dict(a=dict(baseline_id=1, hypothesis="improve cost"),
                                          b=dict(baseline_id=2, hypothesis="avoid invalid output"),
                                          c=dict(baseline_id=1)))

    def test_mix(self):
        plan = prepare(self.archive, self.ledger, self.request)
        self.assertEqual(plan["changed"], ["a", "b"])
        self.assertEqual(plan["controls"], ["c"])
        self.assertEqual(plan["unreserved_after_this_slot"], 0)
        candidate = entry(3, self.data)
        candidate["archive_sha256"] = plan["archive_sha256"]
        plan["candidate_id"] = 3
        plan["contexts"]["3"] = plan["contexts"].pop("PENDING")
        out = review(self.ledger + [candidate], plan)["problems"]
        self.assertAlmostEqual(out["a"]["mean_private_score_change"], .02)
        self.assertAlmostEqual(out["b"]["mean_private_score_change"], .01)
        self.assertTrue(out["c"]["same_solver"])
        self.ledger[0]["algorithms"]["a"] = "d" * 64
        with self.assertRaises(ValueError):
            review(self.ledger + [candidate], plan)

    def test_last_slot_and_context(self):
        with self.assertRaises(ValueError):
            prepare(self.archive, self.ledger, dict(self.request, remaining=1))
        with self.assertRaises(ValueError):
            prepare(self.archive, self.ledger, dict(self.request, context="changed"))
        self.request["problems"]["a"].pop("hypothesis")
        with self.assertRaises(ValueError):
            prepare(self.archive, self.ledger, self.request)

    def test_unknown_baseline_and_undeclared_context_are_named(self):
        self.request["problems"]["c"]["baseline_id"] = 9
        with self.assertRaisesRegex(ValueError, "c: baseline '9' is not in the ledger"):
            prepare(self.archive, self.ledger, self.request)
        self.request["problems"]["c"]["baseline_id"] = 1
        del self.request["contexts"]["2"]
        with self.assertRaisesRegex(ValueError, "b: declare the deployment context of baseline '2'"):
            prepare(self.archive, self.ledger, self.request)

    def test_malformed_request(self):
        for request in ([], dict(self.request, problems=[]), dict(self.request, contexts="same"),
                        dict(self.request, problems=dict(self.request["problems"], c="1"))):
            with self.subTest(request=request), self.assertRaises(ValueError):
                prepare(self.archive, self.ledger, request)
        with self.assertRaisesRegex(ValueError, "ledger list"):
            prepare(self.archive, {"id": 1}, self.request)

    def test_baselines_must_be_complete_and_scored(self):
        self.ledger[1]["result"]["status"] = "failed"
        with self.assertRaisesRegex(ValueError, "b: require completed baseline"):
            prepare(self.archive, self.ledger, self.request)
        self.ledger[1]["result"]["status"] = "completed"
        self.ledger[1]["result"]["problems"][1]["instances"].append(dict(name="row2", set="private", score=None))
        with self.assertRaisesRegex(ValueError, "b: incomplete baseline"):
            prepare(self.archive, self.ledger, self.request)

    def test_every_archive_problem_and_nothing_else(self):
        extra = dict(self.request, problems=dict(self.request["problems"], d=dict(baseline_id=1)))
        missing = dict(self.request, problems={k: v for k, v in self.request["problems"].items() if k != "c"})
        for request in (extra, missing):
            with self.subTest(problems=sorted(request["problems"])), \
                    self.assertRaisesRegex(ValueError, "one selection for each archive problem"):
                prepare(self.archive, self.ledger, request)

    def test_controls_and_changes(self):
        self.request["problems"]["c"]["hypothesis"] = "Unchanged code cannot test this"
        with self.assertRaisesRegex(ValueError, "c: no new code, designate a control"):
            prepare(self.archive, self.ledger, self.request)
        same = [entry(1, self.data)]
        request = dict(self.request, contexts={"1": "same"},
                       problems={slug: dict(baseline_id=1) for slug in self.data})
        with self.assertRaisesRegex(ValueError, "All solvers unchanged"):
            prepare(self.archive, same, request)

    def test_ambiguous_ledger_ids(self):
        pending, text = entry(3, self.data), entry(3, self.data)
        pending["id"], text["id"] = "PENDING", "1"
        for ledger in (self.ledger + [entry(1, self.data)], self.ledger + [pending], [text] + self.ledger):
            with self.subTest(ids=[e["id"] for e in ledger]), self.assertRaisesRegex(ValueError, "Ambiguous"):
                prepare(self.archive, ledger, self.request)

    def test_plan_is_sealed(self):
        plan = prepare(self.archive, self.ledger, self.request)
        self.assertEqual(plan["plan_sha256"], plan_digest(plan))
        plan["problems"]["c"]["baseline_id"] = 2
        self.assertNotEqual(plan["plan_sha256"], plan_digest(plan))

    def test_round_workspace_is_hashed_as_round_submit_packages_it(self):
        import plan_slot
        original = plan_slot.archive_inventory
        seen = []

        def fake_package(work):
            seen.append(work)
            return {}, self.archive.read_bytes()

        def fake_inventory(path, *, reject_probes):
            self.assertEqual(Path(path).read_bytes(), self.archive.read_bytes())
            return original(path, reject_probes=reject_probes)

        import round as round_module
        package = round_module.package
        round_module.package, plan_slot.archive_inventory = fake_package, fake_inventory
        try:
            plan = prepare(self.archive.parent, self.ledger, self.request)
        finally:
            round_module.package, plan_slot.archive_inventory = package, original
        self.assertEqual(seen, [self.archive.parent])
        self.assertEqual(plan["archive_sha256"], hashlib.sha256(self.archive.read_bytes()).hexdigest())

    def test_marker(self):
        with zipfile.ZipFile(self.archive, "w") as packed:
            packed.writestr("a/solve.py", b"_TESTING_PROBE = {}")
        with self.assertRaisesRegex(ValueError, "probe marker"):
            prepare(self.archive, self.ledger, dict(self.request, stage="qualification"))


if __name__ == "__main__":
    unittest.main()
