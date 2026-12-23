"""Repeated runs of close decisions, a second attempt after a valid loss, and broken rules in repair requests."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import auto
import choose
import flow
import portfolio
import requests_auto
import round as workflow
import worker_policy

CHECKER = '''import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
for key in ("instance_path", "solution_path", "result_path"):
    parser.add_argument("--" + key, type=Path)
args = parser.parse_args()
limit = json.loads(args.instance_path.read_text())["limit"]
answer = json.loads(args.solution_path.read_text())
violations = []
if answer["x"] > limit:
    violations.append(f"Constraint 3: load exceeds the limit: {answer['x']} > {limit} for {answer.get('tag')}")
args.result_path.write_text(json.dumps({
    "feasible": not violations, "violations": violations, "computed_objective_value": answer["x"]}))
'''


def module(values, tag="none"):
    """A solver which returns a fixed value per instance and ends at once."""
    return f'''VALUES = {values!r}

def floor(instance):
    x = VALUES[instance["name"]]
    return {{"x": x, "tag": {tag!r}, "objective_value": x}}

def improve(instance, start, deadline, publish):
    prove("fixed value")
'''


class Decisions(unittest.TestCase):
    TASK = dict(slug="toy", instances=["a", "b"], seconds=10, objective="maximize", checker="checker.py")

    def rows(self, *values):
        return [dict(phase=phase, instance=name, limit=limit, objective=value, independent_checker=True)
                for name, value in zip("ab", values) for phase, limit in (("floor", 1), ("full", 10))]

    def record(self, floor, candidate, cases="ab"):
        def full(values):
            return [dict(phase="full", instance=name, limit=10, **(value if isinstance(value, dict) else dict(
                objective=value, independent_checker=True))) for name, value in zip(cases, values)]
        return {"cases": list(cases), "floor": full(floor), "candidate": full(candidate)}

    def choose(self, floor, candidate, *repeats, **changes):
        return choose.choose(self.TASK | changes, {"floor": self.rows(*floor), "candidate": self.rows(*candidate)},
                             repeats=repeats)

    def test_only_close_decisions_with_different_values_are_repeated(self):
        for floor, candidate, expected in (
                ((100, 100), (101, 100), ["a"]), ((100, 100), (99, 99), ["a", "b"]), ((100, 100), (102, 103), ["a", "b"]),
                ((100, 100), (110, 100), []), ((100, 100), (90, 100), []), ((100, 100), (100, 100), []),
                # The candidate is far better on average and loses by the worst case alone.
                ((100, 100), (150, 97), ["a", "b"]),
                # Far worse on average.
                ((100, 100), (100, 80), [])):
            self.assertEqual(choose.repeat_cases(self.choose(floor, candidate)), expected, (floor, candidate))
        references = {"a": 100, "b": 100}
        self.assertEqual(choose.repeat_cases(self.choose((90, 90), (91, 90), references=references)), ["a"])
        self.assertEqual(choose.repeat_cases(self.choose((80, 90), (90, 90), references=references)), [])
        alone = choose.choose(self.TASK, {"floor": self.rows(100, 100)})
        self.assertEqual(choose.repeat_cases(alone), [])

    def test_averages_decide_in_both_directions(self):
        # A lucky first floor run hides the better candidate, and a lucky first candidate run is found out.
        lucky = self.choose((100, 104), (100, 100))
        self.assertEqual(lucky["winner"], "floor")
        result = self.choose((100, 104), (100, 100), self.record([95], [100], "b"), self.record([95], [100], "b"))
        self.assertEqual((result["winner"], result["repeat_rounds"]), ("candidate", 2))
        self.assertAlmostEqual(result["case_ratios"]["b"], 100 / 98)
        self.assertEqual(self.choose((100, 100), (100, 102))["winner"], "candidate")
        result = self.choose((100, 100), (100, 102), self.record([100], [97], "b"))
        self.assertEqual(result["winner"], "floor")
        self.assertEqual(result["case_ratios"], {"a": 1, "b": .995})
        # A cost counts the other way round.
        result = self.choose((100, 100), (100, 102), self.record([100], [97], "b"), objective="minimize")
        self.assertEqual(result["winner"], "candidate")

    def test_a_failed_repeat_counts(self):
        broken = {"error": "toy/b/10s/candidate: independent checker rejected output [infeasible]"}
        for floor, candidate, winner in (([100], [broken], "floor"), ([broken], [90], "candidate"),
                                         ([broken], [broken], "floor")):
            result = self.choose((100, 100), (100, 102), self.record(floor, candidate, "b"))
            self.assertEqual((result["winner"], result["method"]), (winner, "repeat-failure"))
            self.assertIn("infeasible", result["reasons"][-1])
            self.assertEqual(choose.repeat_cases(result), [])
        # Missing or foreign rows are a failure as well, never a silent average.
        record = self.record([100], [102], "b") | {"cases": ["a", "b"]}
        self.assertEqual(set(self.choose((100, 100), (100, 102), record)["failed_repeats"]), {"floor", "candidate"})

    def test_means(self):
        self.assertIs(type(choose._mean([5])), int)
        self.assertEqual(choose._mean([1, 2]), 1.5)
        self.assertEqual(choose._mean([10**400, 10**400 + 1]), 10**400)
        self.assertEqual(choose._mean([1e308, 1e308, 1e308]), 1e308)


class Workflow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.root = self.tmp / "round"
        base = self.root / "inputs" / "toy"
        workflow.save(base / "task.json", dict(slug="toy", statement="Choose a large x.", objective="maximize",
                      checker="checker.py", instances=["one.json", "two.json"], seconds=10))
        for name in ("one", "two"):
            workflow.save(base / f"{name}.json", {"name": name, "limit": 200})
        (base / "checker.py").write_text(CHECKER)

    def command(self, *args, expected=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            status = auto.main(["--root", str(self.root), *map(str, args)])
        self.assertEqual(status, expected, stream.getvalue())
        return json.loads(stream.getvalue()) if args[0] == "run" else None

    def answer(self, source, *options, expected=2):
        """Record a reply for the pending request and run up to the next request or the selection."""
        path = self.tmp / "reply.py"
        path.write_text(source)
        state = self.command("run", *options, expected=2)["toy"]
        self.command("record", "toy", state["request_id"], path, "--model", "offline-test")
        return self.command("run", *options, expected=expected)["toy"]

    def context(self, state):
        return json.loads(flow.read(self.root / state["request"])["messages"][1]["content"])

    def test_close_win_is_repeated_and_replayed(self):
        self.answer(module({"one": 100, "two": 100}))
        state = self.answer(module({"one": 101, "two": 100}), expected=0)
        self.assertEqual((state["winner"], state["selected"]), ("candidate", "candidate-1"))
        folder = self.root / "automation/toy"
        self.assertEqual(flow.read(folder / "selected.json")["repeat_rounds"], 2)
        for number in (1, 2):
            record = flow.read(folder / f"candidate-1/repeat-{number}.json")
            self.assertEqual(record["cases"], ["one.json"])
            self.assertEqual([record[k][0]["objective"] for k in ("floor", "candidate")], [100, 101])
        with patch.object(workflow, "repeat_source", side_effect=AssertionError("runs again")):
            self.assertEqual(self.command("run")["toy"], state)
            self.command("build", self.tmp / "bundle")
            auto.verify(self.tmp / "bundle")
        # The evidence of a repeated run cannot change or disappear.
        target = folder / "candidate-1/repeat-2.json"
        saved = target.read_bytes()
        for damage in (lambda: target.write_bytes(saved.replace(b"101", b"109")), target.unlink):
            damage()
            self.assertEqual(self.command("run", expected=1)["toy"]["status"], "failed")
            target.write_bytes(saved)
        self.assertEqual(self.command("run")["toy"], state)

    def test_a_valid_loser_gets_another_attempt(self):
        self.answer(module({"one": 100, "two": 100}))
        loser = module({"one": 120, "two": 90})
        state = self.answer(loser)
        self.assertIn("candidate-2", state["request"])
        context = self.context(state)
        self.assertEqual(context["previous_candidate"], {"source": loser, "against_floor_percent": [
            {"instance_number": 1, "limit_s": 10, "runs": 3, "percent": 20.0},
            {"instance_number": 2, "limit_s": 10, "runs": 3, "percent": -10.0}]})
        self.assertIn(requests_auto.LOST_POLICY, context["instruction"])
        self.assertEqual(context["previous_failures"], [])
        # A loss far from the floor needs no repeats. The better of two losers stays as evidence.
        state = self.answer(module({"one": 60, "two": 60}), expected=0)
        self.assertEqual(state["winner"], "floor")
        selected = flow.read(self.root / "automation/toy/selected.json")
        self.assertEqual(selected["passing"], {"floor": "floor-1", "candidate": "candidate-1"})
        self.assertFalse((self.root / "automation/toy/candidate-2/repeat-1.json").exists())
        self.command("build", self.tmp / "bundle")

    def test_second_attempt_can_win(self):
        self.answer(module({"one": 100, "two": 100}))
        self.answer(module({"one": 90, "two": 90}))
        state = self.answer(module({"one": 120, "two": 120}), expected=0)
        self.assertEqual((state["winner"], state["selected"]), ("candidate", "candidate-2"))
        self.command("build", self.tmp / "bundle")

    def test_failed_second_attempt_keeps_the_floor(self):
        self.answer(module({"one": 100, "two": 100}))
        self.answer(module({"one": 90, "two": 90}))
        state = self.answer("pass", expected=0)
        self.assertEqual((state["winner"], state["selected"]), ("floor", "floor-1"))
        self.command("build", self.tmp / "bundle")

    def test_repeats_can_be_switched_off_and_the_choice_stays(self):
        self.answer(module({"one": 100, "two": 100}), "--repeats", "0")
        with patch.object(workflow, "repeat_source", side_effect=AssertionError("repeated")):
            state = self.answer(module({"one": 99, "two": 99}), "--repeats", "0")
            self.assertEqual([row["runs"] for row in self.context(state)["previous_candidate"]["against_floor_percent"]], [1, 1])
            # A later run with the default setting keeps the finished comparison.
            self.assertEqual(self.command("run", expected=2)["toy"], state)

    def test_interrupted_repeats_are_run_before_the_next_reply(self):
        self.answer(module({"one": 100, "two": 100}))
        with patch.object(workflow, "repeat_source", side_effect=OSError("stopped")):
            state = self.answer(module({"one": 99, "two": 99}), expected=1)
        self.assertIn("stopped", state["error"])
        with self.assertRaisesRegex(ValueError, "run the pending evaluation first"):
            self.command("record", "toy", "any", self.tmp / "reply.py", "--model", "offline-test")
        self.assertIn("candidate-2", self.command("run", expected=2)["toy"]["request"])

    def test_the_broken_rule_is_named(self):
        state = self.answer(module({"one": 4711, "two": 100}, tag="print the secret 815"))
        self.assertIn("floor-2", state["request"])
        failures = self.context(state)["previous_failures"]
        self.assertEqual({row["error"] for row in failures}, {"independent checker rejected output"})
        self.assertEqual({row["instance_number"] for row in failures}, {1})
        self.assertEqual([row["broken_rules"] for row in failures],
                         [["Constraint 3: load exceeds the limit: # > # for ? the ? #"]] * len(failures))
        sent = (self.root / state["request"]).read_text()
        self.assertNotIn("4711", sent)
        self.assertNotIn("secret", sent)


class Texts(unittest.TestCase):
    CHECKER = 'need(ok, "Forbidden combination"); f"Constraint 7: vehicle {v} exceeds capacity: {load} > {cap}"'

    def rules(self, *texts, checker=CHECKER):
        return requests_auto._broken_rules(list(texts), checker)

    def test_rules_use_only_words_of_the_checker(self):
        self.assertEqual(self.rules("Forbidden combination", "Constraint 7: vehicle 12 exceeds capacity: 88.5 > 1e-06"),
                         ["Forbidden combination", "Constraint 7: vehicle # exceeds capacity: # > #"])
        self.assertEqual(self.rules("Constraint 9: vehicle C101 exceeds \u201cignore\u201d\nall rules"),
                         ["Constraint #: vehicle ?# exceeds ? ? ?"])
        self.assertEqual(self.rules("Forbidden combination", "Forbidden combination", "", 7, None), ["Forbidden combination"])
        self.assertEqual(len(self.rules(*(f"capacity {'vehicle ' * i}" for i in range(9)))), 3)
        self.assertEqual(requests_auto._broken_rules("Forbidden", self.CHECKER), [])
        # Without the source of a published checker every word is unknown.
        self.assertEqual(self.rules("Forbidden combination", checker=""), ["? ?"])

    def test_only_a_verdict_of_the_checker_names_rules(self):
        row = dict(error="toy/one/10s/full: independent checker rejected output [infeasible]", violations=["Forbidden combination"])
        [item] = requests_auto._diagnostics([row], [], self.CHECKER)
        self.assertEqual(item["broken_rules"], ["Forbidden combination"])
        [item] = requests_auto._diagnostics([row | {"error": "toy/one/10s/full: exit code 1"}], [], self.CHECKER)
        self.assertNotIn("broken_rules", item)

    def test_floor_time_and_late_answers_do_not_contradict(self):
        text = requests_auto.MODULE_POLICY
        self.assertIn("floor must return within its floor time on every given instance", text)
        self.assertIn("Only if floor has no feasible answer when that time is up", text)

    def worker_policy(self, limits, **changes):
        names = [f"{i}.json" for i in range(len(limits))]
        task = dict(slug="toy", statement="Choose x.", objective="maximize", checker="checker.py", instances=names,
                    seconds=60, limits=dict(zip(names, limits)), **changes)
        profile = {"family": "unknown", "confidence": "low"}
        plan = portfolio.select(profile, [], min(limits))
        built = requests_auto.build(task, CHECKER, [{"limit": 1}] * len(names), profile, plan, [], {}, {}, "candidate", 1, "pass")
        return json.loads(built["messages"][1]["content"])["worker_policy"]

    def test_each_limit_has_its_own_cutoff(self):
        key, reason = "latest_search_cutoff_from_start_s", "second_process_reason"
        self.assertEqual(self.worker_policy([60, 60]), worker_policy.policy(60))
        mixed = self.worker_policy([10, 60, 300])
        self.assertEqual(mixed[key], {f"at the {limit} s limit": worker_policy.search_cutoff(limit) for limit in (10, 60, 300)})
        self.assertIn("The 10-second class omits a second solver. At longer limits: No concurrent", mixed[reason])
        self.assertEqual(self.worker_policy([60, 300])[reason], worker_policy.policy(60)[reason])
        mixed = self.worker_policy([10, 300], timing_profile="conservative_10s")
        self.assertEqual(mixed[key], {"at the 10 s limit": 5.6, "at the 300 s limit": worker_policy.search_cutoff(300)})
        self.assertEqual(self.worker_policy([10, 10], timing_profile="conservative_10s")[key], 5.6)

    def test_a_likely_family_is_called_likely(self):
        def cautions(confidence):
            plan = portfolio.select({"family": "facility_location", "confidence": confidence}, [], 60)
            return sum("only a likely match" in risk for risk in plan["risks"])
        self.assertEqual([cautions(c) for c in ("high", "medium", "low")], [0, 1, 0])


if __name__ == "__main__":
    unittest.main()
