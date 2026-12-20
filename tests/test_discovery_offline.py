import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "framework"))
from offline_search import plan


class OfflinePlan(unittest.TestCase):
    def setUp(self):
        self.pool = json.loads((ROOT / "examples/offline_pool.json").read_bytes())
        self.bank = dict(campaign_sha256="c" * 64,
                         cases=[dict(family="sample", input_sha256=f"{i:064x}") for i in range(48)])

    def test_sizing_and_distinct_slots(self):
        result = plan(self.pool, self.bank)
        self.assertEqual(result["calls"], 480)
        self.assertEqual(result["scheduled_core_seconds"], 483840)
        self.assertEqual(result["planned_elapsed_seconds"], 5040)
        rows = result["bundles"]
        self.assertEqual(len(rows), 96)
        self.assertEqual(len({r["id"] for r in rows}), 96)
        self.assertEqual({(r["wave"], r["host"], r["lane"]) for r in rows},
                         {(w, h, i) for w in range(2) for h in range(6) for i in range(8)})

    def test_repartition_and_memory(self):
        ids = lambda result: [r["id"] for r in result["bundles"]]
        orig = ids(plan(self.pool, self.bank))
        self.bank["cases"].reverse()
        changed = dict(self.pool, host_mib=8192, hosts=4, max_elapsed_seconds=100000)
        new = plan(changed, self.bank)
        self.assertEqual(new["lanes_per_host"], 2)
        self.assertEqual(ids(new), orig)
        self.bank["campaign_sha256"] = "b" * 64
        self.assertTrue(set(orig).isdisjoint(ids(plan(changed, self.bank))))

    def test_fail_before_fanout(self):
        for args in [dict(hosts=0), dict(job_mib=True), dict(host_mib=4000),
                     dict(max_core_seconds=483839), dict(max_elapsed_seconds=5039),
                     dict(solver_seeds=[1, 1]), dict(solver_seeds=[-1]),
                     dict(methods=self.pool["methods"][1:]), dict(methods=self.pool["methods"] * 2)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                plan(dict(self.pool, **args), self.bank)
        self.bank["cases"][0] = self.bank["cases"][1]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            plan(self.pool, self.bank)

    def test_exact_budgets_job_array_rule_and_bound_limits(self):
        exact = dict(self.pool, max_core_seconds=483840, max_elapsed_seconds=5040)
        rows = plan(exact, self.bank)["bundles"]
        for index, row in enumerate(rows):
            slot = index % 48
            self.assertEqual((row["wave"], row["host"], row["lane"]), (index // 48, slot % 6, slot // 6))
        methods = [dict(m) for m in self.pool["methods"]]
        methods[1]["seconds"] -= 1
        for change in (dict(methods=methods), dict(job_mib=2048), dict(job_cores=1)):
            with self.subTest(change=change):
                ids = {r["id"] for r in plan(dict(self.pool, **change), self.bank)["bundles"]}
                self.assertTrue(ids.isdisjoint(r["id"] for r in rows))

    def test_rejects_oversized_manifest(self):
        many = dict(self.pool, solver_seeds=list(range(1_000_001)),
                    max_core_seconds=10**15, max_elapsed_seconds=10**15)
        with self.assertRaisesRegex(ValueError, "partition"):
            plan(many, dict(self.bank, cases=self.bank["cases"][:1]))

    def test_cli_rejects_duplicate_json_keys(self):
        text = json.dumps(self.pool).replace('"hosts": 6', '"hosts": 600, "hosts": 6')
        with tempfile.TemporaryDirectory() as work:
            config, bank, output = (Path(work) / name for name in ("c.json", "b.json", "m.json"))
            config.write_text(text)
            bank.write_text(json.dumps(self.bank))
            result = subprocess.run([sys.executable, "-B", str(ROOT / "framework/offline_search.py"),
                                     str(config), str(bank), str(output)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("duplicate JSON key", result.stderr.splitlines()[-1])
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
