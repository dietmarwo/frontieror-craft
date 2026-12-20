"""Paired scheduling contracts for dispatch and serialized requests."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))

from classify import classify
from portfolio import select
from requests_auto import build

PACKAGES = ["ortools==9.15.6755", "scheduling-craft==0.2.0"]
CP = "Job shop with machine processing times, precedence and integer variables. "
CALENDAR = ("Project scheduling with partially renewable resources and resource calendars. "
            "Project tasks have precedence and integer variables. Minimize the sink start as makespan. ")
RCPSP = ("Multimode RCPSP with renewable resources, precedence, integer variables "
         "and total project delay with a makespan tie-break. ")
CASES = {
    "completion_deadline": (CP + "All jobs must finish by the horizon in integer time ticks.", "scheduling-cp-sat"),
    "planning_horizon": (CP + "Use a fixed horizon for planning; some jobs may finish later.", "scheduling-cp-sat"),
    "sum_completion": (CP + "Minimize the sum of all job completion times. All jobs are mandatory.", "scheduling-cp-sat"),
    "sum_optional": (CP + "Minimize the sum of all job completion times. Some jobs are optional.", "scheduling-cp-sat"),
    "bounded_overtime": (
        CP + "Minimize overtime costs by choosing optional integer extra capacity for each resource and period, "
        "with a finite integer limit and a fixed integer tariff per extra capacity unit.", "scheduling-cp-sat"
    ),
    "mandatory_overtime": (
        CP + "Minimize overtime costs by assigning mandatory integer extra capacity for each resource and period, "
        "with a finite integer limit and a fixed integer tariff per extra capacity unit.", "scheduling-cp-sat"
    ),
    "calendar_all": (
        CALENDAR + "All activities must finish by the deadline in integer time ticks. "
        "The source and sink have zero duration.", "project-calendar"
    ),
    "calendar_sink": (
        CALENDAR + "Only the zero duration sink must finish by the deadline in integer time ticks.", "project-calendar"
    ),
    "calendar_sink_duration": (
        CALENDAR + "Only the positive duration sink must finish by the deadline in integer time ticks.", "project-calendar"
    ),
    "calendar_total": (CALENDAR + "Also minimize the sum of all job completion times.", "project-calendar"),
    "calendar_overtime": (CALENDAR + "Account for overtime costs.", "project-calendar"),
    "rcpsp_delay": (RCPSP, "project-rcpsp"),
    "rcpsp_deadline": (
        RCPSP + "All activities must finish by the deadline in integer time ticks.", "project-rcpsp"
    ),
    "rcpsp_total": (RCPSP + "Also minimize the sum of all job completion times.", "project-rcpsp"),
    "rcpsp_overtime": (RCPSP + "Account for overtime costs.", "project-rcpsp"),
}


def decision(statement, capability, packages=PACKAGES, objective="minimize"):
    task = {"statement": statement, "objective": objective, "instances": [], "seconds": 60}
    profile = classify(task, [], "")
    portfolio = select(profile, packages, 60)
    request = build(task, "", [], profile, portfolio, packages, {}, {}, "candidate", 1, "pass")
    match = next(row for row in portfolio["match_audit"] if row["id"] == capability)
    return {
        "profile": profile,
        "primary": portfolio["primary"],
        "alternatives": portfolio["alternatives"],
        "match": match,
        "messages": request["messages"],
    }


class SchedulingCompatibility(unittest.TestCase):
    def test_guarded_mappings(self):
        expected = {
            "completion_deadline": ("hard_horizon", "cp_completion_deadline"),
            "sum_completion": ("total_completion", "cp_completion_sum"),
            "bounded_overtime": ("overtime_costs", "cp_integer_overtime"),
            "calendar_all": ("hard_deadline", "calendar_all_deadline"),
            "calendar_sink": ("hard_deadline", "calendar_sink_deadline"),
        }
        from scheduling_strategies import MAPPING_GUIDANCE
        for name, (descriptor, mapping) in expected.items():
            with self.subTest(name=name):
                result = decision(*CASES[name])
                self.assertEqual(result["match"]["status"], "alternative")
                self.assertEqual(result["match"]["constraint_mappings"], {descriptor: mapping})
                self.assertIn(MAPPING_GUIDANCE[mapping], json.dumps(result["messages"]))
                self.assertEqual(result["primary"]["backend"], "python")

    def test_alternate_wording_and_missing_tariff(self):
        text = (CP + "Optional integer additional capacity per resource per period has a finite integer upper bound. "
                "Minimize total overtime costs.")
        capability = "scheduling-cp-sat"
        self.assertIn("overtime_costs", decision(text, capability)["match"]["unsupported_constraints"])
        priced = text + " Pay a fixed integer price per additional capacity unit."
        self.assertEqual(decision(priced, capability)["match"]["constraint_mappings"],
                         {"overtime_costs": "cp_integer_overtime"})
        due = CP + "Each job must complete by the horizon in integral ticks."
        self.assertEqual(decision(due, capability)["match"]["constraint_mappings"],
                         {"hard_horizon": "cp_completion_deadline"})

    def test_audited_near_misses(self):
        expected = {
            "planning_horizon": "hard_horizon",
            "sum_optional": "total_completion",
            "mandatory_overtime": "overtime_costs",
            "calendar_sink_duration": "hard_deadline",
            "calendar_total": "total_completion",
            "calendar_overtime": "overtime_costs",
            "rcpsp_deadline": "hard_deadline",
            "rcpsp_total": "total_completion",
            "rcpsp_overtime": "overtime_costs",
        }
        for name, descriptor in expected.items():
            with self.subTest(name=name):
                match = decision(*CASES[name])["match"]
                self.assertEqual(match["blockers"], ["unsupported_constraints"])
                self.assertIn(descriptor, match["unsupported_constraints"])
        self.assertEqual(decision(*CASES["rcpsp_delay"])["match"]["status"], "alternative")

    def test_qualified_near_misses(self):
        tardiness = "Schedule jobs on identical parallel machines to minimize total weighted tardiness. "
        cases = (
            (CP + "All jobs must finish by the horizon in integer time ticks. "
             "Late completion after the horizon is allowed at a cost.", "scheduling-cp-sat"),
            (CP + "All operations must finish by the horizon in integer time ticks, "
             "except maintenance jobs which may run later.", "scheduling-cp-sat"),
            (CP + "Minimize the total completion time weighted by job priority. All jobs must be scheduled.",
             "scheduling-cp-sat"),
            (CP + "Minimize the sum of all job completion times, each multiplied by the job weight. "
             "All jobs are mandatory.", "scheduling-cp-sat"),
            (CP + "Minimize the total completion time plus total tardiness. All jobs must be scheduled.",
             "scheduling-cp-sat"),
            (CP + "Minimize overtime costs by choosing optional integer extra capacity for each resource and "
             "period, with a finite integer limit and a fixed integer tariff per extra capacity unit for the "
             "first five units, doubling beyond that.", "scheduling-cp-sat"),
            (tardiness + "Each job should finish by the deadline; otherwise it is tardy.", "weighted-tardiness"),
            (tardiness + "Each job also has its own hard deadline.", "weighted-tardiness"),
        )
        for statement, capability in cases:
            with self.subTest(statement=statement):
                self.assertEqual(decision(statement, capability)["match"]["status"], "blocked")

    def test_backend_pin_integer_and_objective_guards(self):
        self.assertEqual(decision(*CASES["calendar_sink"], packages=[])["match"]["blockers"],
                         ["missing_dependencies"])
        self.assertEqual(decision(*CASES["calendar_sink"], packages=["scheduling-craft==0.1.0"])["match"]["blockers"],
                         ["pin_mismatch"])
        # The sink-only deadline field starts at 0.2.0; 0.4.0 and 0.5.0 keep it and 0.3.0 is not accepted.
        for release, blockers in (("0.2.0", []), ("0.4.0", []), ("0.5.0", []), ("0.3.0", ["pin_mismatch"]),
                                  ("0.5.1", ["pin_mismatch"]), ("0.1.1", ["pin_mismatch"])):
            packages = ["ortools==9.15.6755", "scheduling-craft==" + release]
            self.assertEqual(decision(*CASES["calendar_sink"], packages=packages)["match"]["blockers"], blockers)
        self.assertIn("unsupported_constraints",
                      decision(*CASES["sum_completion"], objective="maximize")["match"]["blockers"])
        statement, model = CASES["completion_deadline"]
        self.assertIn("missing_required_features",
                      decision(statement.replace(" and integer variables", ""), model)["match"]["blockers"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--snapshot"]:
        print(json.dumps({key: decision(*case) for key, case in CASES.items()}, indent=2))
    else:
        unittest.main()
