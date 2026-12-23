"""The catalogue of library routines reaches every current improvement request, and only there."""
import json
from pathlib import Path
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import automation
import classify
from craft_guides import GUIDES, SCHEDULING
import guide_policy
import library_catalogue as library
import portfolio
import requests_auto

CRAFT = [f"{name}=={pin}" for name, pin in library.PINS.items()]
ALL = [*CRAFT, "highspy==1.15.1", "ortools==9.15.6755", "numpy==2.5.3"]
UNKNOWN = "Arrange the exhibits of a museum so that visitors are pleased."


def request(statement=UNKNOWN, packages=ALL, stage="candidate", version=None):
    task = dict(statement=statement, input_schema="", instances=["x.json"], seconds=60, objective="minimize")
    profile = classify.classify(task, [{}], "")
    strategies = portfolio.select(profile, packages, 60)
    if version is not None:
        strategies.pop(guide_policy.FIELD, None)
    if version == guide_policy.PRE_PR19:
        strategies.pop("match_audit", None)
    built = requests_auto.build(task, "", [{}], profile, strategies, packages, {}, {}, stage, 1,
                                floor="def floor(instance): pass" if stage == "candidate" else None)
    return json.loads(built["messages"][1]["content"])


def calls(context):
    return [row["call"] for entry in context["library_catalogue"] for row in entry["routines"]]


class Catalogue(unittest.TestCase):
    def test_unrecognized_task_gets_every_library(self):
        context = request()
        self.assertEqual(context["classification"]["family"], "unknown")
        self.assertNotIn("api_guides", context)
        self.assertEqual([entry["package"] for entry in context["library_catalogue"]], CRAFT)
        self.assertEqual(context["library_catalogue"], library.catalogue(ALL))
        self.assertEqual(context["instruction"].count(library.INSTRUCTION), 1)
        text = " ".join(calls(context))
        for name in ("neighbourhood.fix_and_optimize", "perishable_dp.improve", "darp.solve", "route_pool.optimize",
                     "rcpsp.solve", "solve_partition"):
            self.assertIn(name, text)

    def test_recognized_task_keeps_its_guide(self):
        context = request("Set partitioning. Cover each element exactly once at minimum cost.")
        self.assertIn("partition-repair", [guide["id"] for guide in context["api_guides"]])
        self.assertIn("library_catalogue", context)

    def test_absent_from_floors_and_recorded_policies(self):
        for options in (dict(stage="floor"), dict(version=guide_policy.PR19), dict(version=guide_policy.PRE_PR19)):
            with self.subTest(**options):
                context = request(**options)
                self.assertNotIn("library_catalogue", context)
                self.assertNotIn("library_catalogue", context["instruction"])

    def test_exact_pins_only(self):
        for packages in ([], ["numpy==2.5.3"], ["lp-ip-craft==0.42.0", "vrp-craft==0.6.2", "scheduling-craft==0.4.0"],
                         ["lp-ip-craft", "highspy==1.15.1"]):
            with self.subTest(packages=packages):
                self.assertEqual(library.catalogue(packages), [])
                context = request(packages=packages)
                self.assertNotIn("library_catalogue", context)
                self.assertNotIn("library_catalogue", context["instruction"])
        for spelling, listed in (("lp-ip-craft==v0.44.0", True), ("LP_IP_craft==0.44.0", True),
                                 ("lp-ip-craft==0.44.0.post1", False), ("lp-ip-craft==0.44", False)):
            self.assertEqual(bool(library.catalogue([spelling])), listed, spelling)
        for one in CRAFT:
            self.assertEqual([entry["package"] for entry in library.catalogue([one])], [one])

    def test_undeclared_backends(self):
        def rows(*extra):
            return {row["call"].partition("(")[0]: row for entry in library.catalogue([*CRAFT, *extra])
                    for row in entry["routines"]}

        highs, ortools = "highspy==1.15.1", "ortools==9.15.6755"
        search = {"lp_ip_craft.neighbourhood." + name
                  for name in ("fix_and_optimize", "relax_and_fix", "kernel_search", "repair_backbone")}
        # Written out, because a missing label lets a module load HiGHS and OR-Tools into one process.
        in_process = {name: "highspy" for name in search | {
            "scheduling_craft.duty_mip.solve", "scheduling_craft.grid_opt.solve", "scheduling_craft.energy.GasPower",
            "scheduling_craft.energy.ExpansionTree"}} | {"scheduling_craft.shuttle.solve": "ortools"}
        both = rows(highs, ortools)
        self.assertEqual({name: row["loads"] for name, row in both.items() if "loads" in row}, in_process)
        for name in search:
            self.assertIn("backend='highspy'", both[name]["call"])
        self.assertIn("use_highs=True", both["vrp_craft.route_pool.optimize"]["call"])

        neither = rows()
        self.assertFalse([name for name, row in neither.items() if "loads" in row])
        for name in search:
            self.assertIn("backend='native'", neither[name]["call"])
        self.assertIn("use_highs=False", neither["vrp_craft.route_pool.optimize"]["call"])
        need_highs = {name for name, package in in_process.items() if package == "highspy"} - search
        need_ortools = {"scheduling_craft.flexible_cp.solve", "scheduling_craft.shop_cp.solve",
                        "scheduling_craft.shuttle.solve"}
        self.assertEqual(set(both) - set(neither), need_highs | need_ortools)
        self.assertEqual(set(both) - set(rows(highs)), need_ortools)
        self.assertEqual(set(both) - set(rows(ortools)), need_highs)

    def test_rules_of_use(self):
        for rule in ("Compare the statement with it before you write your own search", "Match every constraint",
                     "validate and rescore its answer yourself", "keep your own search beside it",
                     "Import each submodule by name", "Keep these imports inside improve", "loads"):
            self.assertIn(rule, library.INSTRUCTION)

    def test_every_scheduling_guide_has_one_line(self):
        [entry] = library.catalogue([CRAFT[2], "highspy==1.15.1"])
        special = {re.search(r"(ExpansionTree|GasPower|GridInvestment|ClusterInvestment)", call)[1]
                   for call in library.MIP_MODELS}
        shown = {name.partition(".")[2] for name in entry["models"]} | special
        expected = {re.search(r"scheduling_craft\.\w+\.(\w+)", text)[1]
                    for (backend, _), text in GUIDES.values() if backend == SCHEDULING[0]}
        self.assertEqual(shown, expected)
        self.assertEqual(len(shown), len(entry["models"]) + 4)

    def test_size(self):
        # The whole request of a rehearsal task had 48,000 to 69,000 characters.
        self.assertLess(len(json.dumps(library.catalogue(ALL))) + len(library.INSTRUCTION), 16_000)

    def test_part_of_the_framework_digest(self):
        self.assertIn("library_catalogue.py", automation.framework())


if __name__ == "__main__":
    unittest.main()
