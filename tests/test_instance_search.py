"""Public toy problems only. Gen-A also runs without an optimizer installation."""
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "framework"))
import instance_search as search
from instance_arms import Search, cvt, descriptor, loss, vector
from instance_evidence import freeze, ranking, verify, warm_config

TOY = """
def identity():
    return {"version": 1}

def generate(family, parent, theta):
    return {"family": family, "theta": theta}, theta

def evaluate(case, directory, lane, limit, batch):
    theta = case["theta"]
    run = dict(valid=True, clean=True, cost=100, wall=.1, stages=["scored"])
    return dict(base=run, trial=dict(run, cost=100 - round(10 * theta[0])), response=[theta[1]])
"""


class Stub:
    """Records what the coordinator tells an emitter."""

    def __init__(self, kind, point=None):
        self.kind, self.point, self.told, self.pools = kind, point or [.5, .5, .5], [], []

    def ask(self, pool):
        self.pools.append(list(pool))
        return self.point

    def tell(self, value):
        self.told.append(value)

DEMO = ROOT / "examples/instance_search_demo.py"


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "archive"
        self.cfg = search.adapter_module(DEMO).config("Gen-A")
        self.cfg.update(cells=4, batches=2)

    def launch(self, path=DEMO, dest=None):
        with redirect_stdout(StringIO()):
            return search.run(self.cfg, path, dest or self.archive)


class Cases(Base):
    def test_strict_input(self):
        for bad in ({"arm": "Gen-B"}, {"families": []}, {"limit": False},
                    {"dimension": 0}, {"batches": -3}, {"sense": "wrong"},
                    {"warm": {"inventory": [[0, 0, 1]]}}, {"extra": 7}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                search.validate(self.cfg | bad)
        for point in ([2], [float("nan")], [True], [], ["1"]):
            with self.assertRaises(ValueError):
                vector(point, 1)
        p = self.root / "bad.json"
        for text in ('{"x":1,"x":2}', '{"x":NaN}'):
            p.write_text(text)
            with self.assertRaises(ValueError):
                search.load(p)

    def test_signed_score_and_safety(self):
        base = dict(valid=True, clean=True, cost=100, wall=.1, stages=["scored"])
        pair = dict(base=base, trial=dict(base, cost=95))
        self.assertEqual(search.assess(self.cfg, pair)["gain"], .05)
        self.assertEqual(search.assess(self.cfg | {"sense": "maximize"}, pair)["gain"], -.05)
        self.assertLess(loss(.01), loss(0))
        self.assertLess(loss(0), loss(-.01))
        for bad in ({"clean": False}, {"valid": False}, {"wall": 1},
                    {"cost": None}, {"cost": float("inf")}, {"wall": -.01}):
            result = search.assess(self.cfg, pair | {"trial": base | bad})
            self.assertEqual(result["status"], "unsafe")
            self.assertNotIn("gain", result)
        result = search.assess(self.cfg, pair | {"base": dict(base, stages=[])})
        self.assertEqual(result["status"], "stage_miss")
        self.assertNotIn("gain", result)

    def test_half_weight(self):
        cfg = self.cfg | {"arm": "Gen-F"}
        d = descriptor(dict(structural=[1, 1, 1], response=[1]), cfg)
        self.assertAlmostEqual(sum(v*v for v in d[:3]), .5)
        self.assertAlmostEqual(d[3]**2, .5)
        with self.assertRaises(ValueError):
            descriptor(dict(structural=[1, 1, 1], response=[]), cfg)

    def test_random_replay_and_refuse_overwrite(self):
        self.launch()
        with self.assertRaises(FileExistsError):
            self.launch()
        _, rows, elites = verify(self.archive, DEMO)
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(r["emitter"] == "random" for r in rows))
        self.assertEqual(len(ranking(elites)), 1)
        self.assertEqual(ranking(elites)[0]["gain"], max(r.get("gain", 0) for r in rows))

    def test_duplicate_before_work(self):
        script = self.root / "toy.py"
        script.write_text(DEMO.read_text().replace("rng = Random(parent)", "theta = [.5]*3\n    rng = Random(parent)"))
        result = self.launch(script)
        self.assertEqual(result["counts"], {"checked": 1, "duplicate": 15})
        verify(self.archive, script)

    def test_concurrent_lanes_and_failed_callback(self):
        script = self.root / "lanes.py"
        script.write_text("""
from threading import Barrier
barrier = Barrier(8, timeout=5)

def identity():
    return {"version": 1}

def generate(family, parent, theta):
    return theta, theta

def evaluate(case, directory, lane, limit, batch):
    barrier.wait()
    if lane == 0:
        raise TimeoutError("late")
    run = dict(valid=True, clean=True, cost=7, wall=.1, stages=["scored"])
    return dict(base=run, trial=run)
""")
        result = self.launch(script)
        self.assertEqual(result["counts"], {"checked": 14, "error": 2})
        _, _, elites = verify(self.archive, script)
        self.assertFalse(any(row["id"].endswith("w000") for row in elites))

    def test_changed_adapter_is_rejected(self):
        self.launch()
        path = self.root / "changed.py"
        path.write_text(DEMO.read_text() + "\n# another revision\n")
        with self.assertRaisesRegex(ValueError, "adapter"):
            verify(self.archive, path)

    def test_missing_stage_never_becomes_elite(self):
        self.cfg["stages"]["trial"] = ["missing"]
        self.assertEqual(self.launch()["elites"], [])
        self.assertEqual(verify(self.archive, DEMO)[2], [])
        with self.assertRaises(ValueError):
            freeze(self.archive, DEMO, self.root / "no", DEMO, [99], 60)

    def test_restart_reuses_only_parameters(self):
        self.launch()
        target = self.cfg | {"arm": "Gen-F", "parents": {"inventory": 1819}}
        result = warm_config(self.archive, DEMO, target)
        for point in result["warm"]["inventory"]:
            self.assertEqual(len(point), target["dimension"])
            self.assertTrue(all(isinstance(x, float) for x in point))
        with self.assertRaises(ValueError):
            warm_config(self.archive, DEMO, self.cfg | {"arm": "Gen-D"})

    def test_tamper(self):
        self.launch()
        case = self.archive / "b0000-w000/input.json"
        original = case.read_bytes()
        case.write_text("{}")
        with self.assertRaisesRegex(ValueError, "input bytes"):
            verify(self.archive, DEMO)
        case.write_bytes(original)
        record = case.with_name("record.json")
        data = search.load(record)
        search.write(record, data | {"gain": 4})
        with self.assertRaisesRegex(ValueError, "stage or score"):
            verify(self.archive, DEMO)

    def test_fresh_panel(self):
        self.launch()
        for parents in ([1774], [42, 42], [97]):
            with self.assertRaises(ValueError):
                freeze(self.archive, DEMO, self.root / "no", DEMO, parents, 60, reserved_parents=[97])
        dest = self.root / "fresh"
        receipt = freeze(self.archive, DEMO, dest, DEMO, [18, 19], 60)
        self.assertEqual(len(receipt["pins"]["panel_sha256"]), 64)
        self.assertEqual(len(search.load(dest / "bank.json")["panels"]["failure:1"]), 4)
        sha = receipt["lineage"]["case0000"]["input_sha256"]
        with self.assertRaisesRegex(ValueError, "overlaps"):
            freeze(self.archive, DEMO, self.root / "blocked", DEMO, [18], 60, reserved_hashes=[sha])

    @unittest.skipUnless(find_spec("fcmaes"), "optional optimizer")
    def test_qd_emitters_and_cold_controls(self):
        for arm in ("Gen-D", "Gen-F"):
            target = self.root / arm
            self.cfg.update(arm=arm, batches=6, warm={"inventory": [[.2, .3, .4]]})
            self.launch(dest=target)
            _, rows, elites = verify(target, DEMO)
            self.assertTrue(elites)
            self.assertEqual(rows[0]["emitter"], "warm")
            self.assertEqual(sum(r["emitter"] == "de" for r in rows), 24)
            self.assertTrue(all("measurement" in r for r in rows if r["status"] == "checked"))
            self.assertEqual(len({(v['family'], v['cell']) for v in elites}), len(elites))


class Coordinator(unittest.TestCase):
    """Feedback and proposal rules, without an optimizer installation."""

    def search(self, families, **extra):
        cfg = dict(arm="Gen-A", dimension=3, structural_dim=3, response_dim=1, seed=7, cells=1,
                   families=families, parents={f: i for i, f in enumerate(dict.fromkeys(families))},
                   batches=1, stages={"base": ["s"], "trial": ["s"]}, limit=1, sense="minimize") | extra
        engine = Search(cfg)
        return cfg, engine

    def row(self, family, gain, lane, status="checked"):
        row = dict(family=family, lane=lane, id=f"b0000-w{lane:03d}", status=status,
                   structural=[.5, .5, .5], theta=[.1 * lane, .2, .3])
        if status == "checked":
            row["gain"] = gain
        return row

    def test_feedback_new_niche_improvement_failure_and_ties(self):
        _, engine = self.search(["a"] * 4)
        engine.emitters = [Stub("de") for _ in range(4)]
        first = [self.row("a", .02, 0), self.row("a", .05, 1), self.row("a", .05, 2),
                 self.row("a", 0, 3, status="unsafe")]
        engine.commit(first)
        told = [e.told[0] for e in engine.emitters]
        # The cell was empty when the batch began: both scores count as new niches.
        self.assertAlmostEqual(told[0], loss(.02) - 2.0)
        self.assertAlmostEqual(told[1], loss(.05) - 2.0)
        self.assertEqual(told[3], 2.0)
        self.assertNotIn("gain", first[3])
        self.assertEqual(engine.elites[("a", 0)]["id"], "b0000-w001", "an equal gain keeps the earlier row")
        second = [self.row("a", .08, 0), self.row("a", .01, 1), self.row("a", 0, 2, status="error"),
                  self.row("a", .05, 3)]
        engine.commit(second)
        told = [e.told[1] for e in engine.emitters]
        self.assertAlmostEqual(told[0], loss(.08) - loss(.05))
        self.assertGreater(told[1], 0)
        self.assertEqual(told[2], 2.0)
        self.assertEqual(engine.elites[("a", 0)]["gain"], .08)

    def test_pools_stay_within_a_family_and_warm_starts_only_open_batch_zero(self):
        cfg, engine = self.search(["a", "b", "a", "b"], warm={"a": [[.9, .9, .9]]})
        engine.emitters = [Stub("elites"), Stub("elites"), Stub("de"), Stub("de")]
        rows = list(engine.proposals(0))
        self.assertEqual([r["emitter"] for r in rows], ["warm", "elites", "de", "de"])
        self.assertEqual(rows[0]["theta"], [.9, .9, .9])
        engine.elites = {("a", 0): dict(theta=[.1, .1, .1]), ("b", 0): dict(theta=[.7, .7, .7])}
        rows = list(engine.proposals(1))
        self.assertEqual(rows[0]["emitter"], "elites")
        self.assertEqual(engine.emitters[0].pools[-1], [[.1, .1, .1]])
        self.assertEqual(engine.emitters[1].pools[-1], [[.7, .7, .7]])

    def test_scales_and_pinned_niches(self):
        self.assertAlmostEqual(loss(.1), .25)
        self.assertAlmostEqual(loss(-.1), .75)
        cfg = dict(arm="Gen-D", structural_dim=2, response_dim=1, seed=11, cells=5)
        self.assertEqual(search.digest(cvt(cfg))[:16], "d40b87b9f4921b4f")
        base = dict(valid=True, clean=True, cost=.5, wall=.1, stages=["s"])
        pair = dict(base=base, trial=dict(base, cost=0))
        self.assertEqual(search.assess(dict(sense="minimize", limit=1, stages={"base": ["s"], "trial": ["s"]}),
                                       pair)["gain"], .5, "the unit floor applies below one")


class Hardening(Base):
    def toy(self, name="toy.py", text=TOY):
        path = self.root / name
        path.write_text(text)
        return path

    def test_config_bounds(self):
        for bad in ({"cells": 257}, {"dimension": 65}, {"batches": 10_001},
                    {"parents": {"inventory": True}}, {"stages": {"base": [], "trial": ["scored"]}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                search.validate(self.cfg | bad)
        two = self.cfg | {"families": ["a", "b", "a", "b"], "parents": {"a": 1, "b": 1}}
        with self.assertRaisesRegex(ValueError, "parent aliases"):
            search.validate(two)
        one_sided = self.cfg | {"arm": "Gen-D", "families": ["a"] * 2 + ["b"] * 2,
                                "parents": {"a": 1, "b": 2}}
        with self.assertRaisesRegex(ValueError, "both the MAP-Elites and the DE half"):
            search.validate(one_sided)
        search.validate(one_sided | {"arm": "Gen-A"})
        two_lanes = self.cfg | {"arm": "Gen-D", "families": ["inventory"] * 2}
        search.validate(two_lanes | {"warm": {"inventory": [[.1, .1, .1]]}})
        with self.assertRaisesRegex(ValueError, "one warm start per MAP-Elites lane"):
            search.validate(two_lanes | {"warm": {"inventory": [[.1, .1, .1], [.2, .2, .2]]}})

    def test_adapter_identity_must_hold_during_the_run(self):
        path = self.toy("moving.py", TOY.replace('return {"version": 1}', 'COUNT[0] += 1\n    return {"n": COUNT[0]}')
                        .replace("def identity", "COUNT = [0]\n\ndef identity"))
        self.cfg["families"] = ["a"] * 8
        self.cfg["parents"] = {"a": 1}
        with self.assertRaisesRegex(ValueError, "adapter context changed"):
            self.launch(path)

    def tampered(self, edit, path=None, archive=None):
        archive = archive or self.archive
        edit(archive)
        return lambda: verify(archive, path or DEMO)

    def test_every_verify_check(self):
        self.cfg["batches"] = 3
        self.launch()
        first = self.archive / "b0002-w000/record.json"
        pristine = {p: p.read_bytes() for p in self.archive.rglob("*.json")}

        def rewrite(path, change):
            data = search.load(path)
            change(data)
            search.write(path, data)

        cases = [
            ("rejected proposal generates", lambda a: rewrite(first, lambda r: [r.update(status="rejected"),
                                                                              r.pop("gain"), r.pop("cell")])),
            ("status", lambda a: rewrite(first, lambda r: r.update(status="weird"))),
            ("error record", lambda a: rewrite(first, lambda r: [r.update(status="error"), r.pop("gain"),
                                                               r.pop("cell")])),
            ("cell assignment", lambda a: rewrite(first, lambda r: r.update(cell=r["cell"] + 1))),
            ("shape", lambda a: rewrite(first, lambda r: r.update(structural=[0, 0, 0]))),
            ("response", lambda a: rewrite(first, lambda r: r.update(response=[.123]))),
            ("malformed record", lambda a: rewrite(first, lambda r: r.pop("measurement"))),
            ("elite ledger", lambda a: rewrite(a / "archive.json", lambda d: d["elites"].pop())),
            ("adapter identity", lambda a: [rewrite(a / "manifest.json", lambda m: m["context"].update(x=1)),
                                            rewrite(a / "archive.json", lambda d: d.update(
                                                manifest=search.digest(search.load(a / "manifest.json"))))]),
        ]
        for label, edit in cases:
            with self.subTest(label=label):
                with self.assertRaisesRegex(ValueError, label):
                    self.tampered(edit)()
                for path, data in pristine.items():
                    path.write_bytes(data)
        verify(self.archive, DEMO)

    def test_other_environment_still_pins_sources(self):
        path = self.toy("pinned.py", TOY.replace('{"version": 1}', '{"version": 1, "cpus": CPUS, "sources": SRC}')
                        .replace("def identity", "CPUS = [0, 1]\nSRC = {'solver': 'a'}\n\ndef identity"))
        self.cfg.update(families=["a"] * 8, parents={"a": 1})
        self.launch(path)
        manifest = search.load(self.archive / "manifest.json")
        manifest["context"]["cpus"] = list(range(9))
        search.write(self.archive / "manifest.json", manifest)
        rewrite = search.load(self.archive / "archive.json")
        rewrite["manifest"] = search.digest(manifest)
        search.write(self.archive / "archive.json", rewrite)
        with self.assertRaisesRegex(ValueError, "adapter identity"):
            verify(self.archive, path)
        verify(self.archive, path, same_environment=False)
        manifest["context"]["sources"] = {"solver": "b"}
        search.write(self.archive / "manifest.json", manifest)
        rewrite["manifest"] = search.digest(manifest)
        search.write(self.archive / "archive.json", rewrite)
        with self.assertRaisesRegex(ValueError, "adapter dependencies"):
            verify(self.archive, path, same_environment=False)

    def test_duplicates_and_ineligible_scores(self):
        script = self.root / "same.py"
        script.write_text(DEMO.read_text().replace("rng = Random(parent)", "theta = [.5]*3\n    rng = Random(parent)"))
        self.launch(script)
        record = self.archive / "b0001-w003/record.json"
        data = search.load(record)
        for change, label in ((dict(original="b0000-w001"), "duplicate"), (dict(gain=.5), "ineligible score")):
            search.write(record, data | change)
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, label):
                verify(self.archive, script)
        search.write(record, data)
        verify(self.archive, script)

    def test_reserved_registry_and_parameter_only_overlap(self):
        path = self.toy("blind.py", TOY)
        self.cfg.update(families=["a"] * 8, parents={"a": 1})
        self.launch(path)
        for parents, hashes in (([31001], "f" * 64), (["31001"], []), ([-1], []), ([], ["xyz"])):
            with self.subTest(parents=parents, hashes=hashes), self.assertRaisesRegex(ValueError, "reserved registry"):
                freeze(self.archive, path, self.root / "no", path, [31001], 60,
                       reserved_parents=parents, reserved_hashes=hashes)
        # This generator ignores the parent, so a fresh parent repeats a history input.
        with self.assertRaisesRegex(ValueError, "overlaps"):
            freeze(self.archive, path, self.root / "no", path, [31001], 60)

    def test_no_family_may_confirm_on_any_search_parent(self):
        path = self.toy("parents.py", TOY.replace('{"family": family,', '{"parent": parent, "family": family,'))
        self.cfg.update(families=["a", "b"] * 4, parents={"a": 1, "b": 2})
        self.launch(path)
        # The other family's draw gives an input absent from the history: only the parent check stops it.
        for parent in (1, 2):
            with self.subTest(parent=parent), self.assertRaisesRegex(ValueError, "parent already used"):
                freeze(self.archive, path, self.root / "no", path, [parent], 60)

    def test_storage_failure_stops_the_run(self):
        from unittest.mock import patch

        real = search.write

        def full(path, value):
            if path.name == "input.json":
                raise OSError("no space left")
            real(path, value)

        with patch.object(search, "write", full), self.assertRaisesRegex(OSError, "no space"):
            self.launch()
        self.assertFalse((self.archive / "archive.json").exists())

    def test_cli_errors_without_traceback(self):
        import subprocess

        self.launch()
        search.write(self.archive / "b0000-w000/record.json", {"id": "b0000-w000"})
        tool = ROOT / "framework/instance_evidence.py"
        done = subprocess.run([sys.executable, "-B", str(tool), str(self.archive), str(DEMO)],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("inconsistent discovery evidence", done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        bad = self.root / "bad.json"
        bad.write_text('{"arm": "Gen-B"}')
        done = subprocess.run([sys.executable, "-B", str(ROOT / "framework/instance_search.py"), str(bad),
                               str(DEMO), str(self.root / "out")], capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertNotIn("Traceback", done.stderr)

    @unittest.skipUnless(find_spec("fcmaes"), "optional optimizer")
    def test_iso_line_variation_uses_two_parents(self):
        from statistics import pvariance
        from instance_arms import Emitter

        cfg = dict(self.cfg, arm="Gen-D", seed=5, families=["inventory"] * 2)
        emitter = Emitter(cfg, 0)
        points = [emitter.ask([[.2, .2, .2], [.8, .8, .8]]) for _ in range(400)]
        across = pvariance([x[0] - x[1] for x in points])
        along = pvariance([x[0] + x[1] for x in points])
        # One parent alone gives about 0.03 for this seed; two parents spread along the line.
        self.assertGreater(across / along, .07)

    @unittest.skipUnless(find_spec("fcmaes"), "optional optimizer")
    def test_odd_lane_count_rounds_the_elite_half_up(self):
        cfg = dict(self.cfg, arm="Gen-D", families=["inventory"] * 3)
        self.assertEqual([e.kind for e in Search(cfg).emitters], ["elites", "elites", "de"])


if __name__ == "__main__":
    unittest.main()
