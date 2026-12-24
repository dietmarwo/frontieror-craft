"""A valid but slow first solver as a last resort, and one more request after an early end of the search."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_close_decisions as base
from test_close_decisions import auto, automation, choose, flow, module, requests_auto, workflow

LATE = "timeout after 5 s"


def solver(one=100, two=100, *, floor=None, extra=None, official=None, reason="budget", unused=0.0, tag=""):
    """A valid module. The faked trials read its last line."""
    facts = dict(values={"one.json": one, "two.json": two}, floor=floor, extra=extra, official=official,
                 reason=reason, unused=unused, tag=tag)
    return module({"one": one, "two": two}) + "# " + json.dumps(facts) + "\n"


def facts_of(source):
    return json.loads(source.read_text().splitlines()[-1][2:])


def full_row(facts, name, limit):
    return {"phase": "full", "instance": name, "limit": limit, "objective": facts["values"][name], "elapsed_s": 1.0,
            "independent_checker": True, "runtime": {"safe": True, "reason": facts["reason"], "search_s": 50.0,
                                                     "unused_s": 50.0 * facts["unused"]}}


def evaluate(root, slug, source):
    facts = facts_of(source)
    rows = []
    for name in ("one.json", "two.json"):
        early = {"phase": "floor", "instance": name, "limit": 5, "objective": facts["values"][name],
                 "elapsed_s": 1.0, "independent_checker": True}
        rows.append(early)
        rows.extend(full_row(facts, name, limit) for limit in (10, 60))
        for row, error in zip(rows[-3:], (facts["floor"], facts["extra"], facts["official"])):
            if error:
                del row["objective"]
                row["error"] = error
    return rows


def repeat_source(root, slug, sources, names, reverse=False):
    return {label: [full_row(facts_of(path), name, 60) for name in names] for label, path in sources.items()}


class Case(unittest.TestCase):
    command = base.Workflow.command
    answer = base.Workflow.answer
    context = base.Workflow.context

    def setUp(self):
        base.Workflow.setUp(self)
        self.inputs = self.root / "inputs/toy"
        self.folder = self.root / "automation/toy"
        workflow.save(self.inputs / "task.json", flow.read(self.inputs / "task.json") | {"seconds": 60})
        workflow.save(self.inputs / "two.json", {"name": "two", "limit": 200, "padding": "x" * choose.SMALL_INPUT_BYTES})

    def fake(self):
        for target, name, value in ((choose, "evaluate", evaluate), (workflow, "repeat_source", repeat_source)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def selected(self):
        """The selection, which must also replay without any new trial."""
        with patch.object(choose, "evaluate", side_effect=AssertionError("new trial")), \
                patch.object(workflow, "repeat_source", side_effect=AssertionError("new trial")):
            settings = auto.settings_for(self.root, readonly=True)
            state = automation.process(self.root, "toy", settings, readonly=True)
        record = flow.read(self.folder / "selected.json")
        self.assertEqual((state["status"], state["selected"]), ("selected", record["selected"]))
        return record


class SlowFloor(Case):
    def setUp(self):
        super().setUp()
        self.fake()

    def test_the_best_slow_floor_is_kept_after_the_last_attempt(self):
        for first, second, expected in (
                (dict(floor=LATE, extra=LATE), dict(floor=LATE, extra=LATE), "floor-2"),
                (dict(floor=LATE), dict(floor=LATE, extra=LATE), "floor-1"),
                (dict(floor=LATE), dict(official=LATE), "floor-1"),
                (dict(official=LATE), dict(extra=LATE), "floor-2")):
            with self.subTest(first=first, second=second):
                state = self.answer(solver(**first))
                self.assertIn("floor-2", state["request"])
                state = self.answer(solver(**second, tag="second"))
                self.assertIn("candidate-1", state["request"])
                context = self.context(state)
                self.assertIn(requests_auto.SLOW_FLOOR_POLICY + " previous_failures come from that floor.",
                              context["instruction"])
                self.assertEqual(context["previous_floor_source"], (self.folder / expected / "source.py").read_text())
                self.assertEqual(len(context["previous_failures"]), 2 * sum(
                    key in (first if expected == "floor-1" else second) for key in ("floor", "extra")))
                with self.assertRaisesRegex(ValueError, "this task has a checked floor"):
                    self.command("build", self.tmp / "bundle", "--allow-missing", "toy")
                state = self.command("run", "--floor-only")["toy"]
                self.assertEqual((state["winner"], state["selected"]), ("floor", expected))
                self.assertIn("It passed every public case at its official limit", state["warning"])
                record = self.selected()
                self.assertEqual((record["warning"], record["official_only"]), (state["warning"], True))
            automation_folder = self.root / "automation"
            automation_folder.rename(self.tmp / f"done-{len(list(self.tmp.iterdir()))}")

    def test_a_floor_that_passes_the_early_trials_comes_first(self):
        self.answer(solver(150, 150, floor=LATE))
        state = self.answer(solver(50, 50))
        self.assertNotIn(requests_auto.SLOW_FLOOR_POLICY, self.context(state)["instruction"])
        state = self.command("run", "--floor-only")["toy"]
        self.assertEqual((state["selected"], state.get("warning")), ("floor-2", None))
        self.assertNotIn("official_only", self.selected())

    def test_a_floor_that_fails_at_the_official_limit_is_never_kept(self):
        self.answer(solver(official="independent checker rejected output"))
        state = self.answer("pass", expected=1)
        self.assertEqual(state["status"], "failed")

    def slow_floor(self):
        self.answer(solver(floor=LATE))
        return self.answer(solver(floor=LATE, extra=LATE))

    def test_a_slow_floor_can_be_taken_before_its_second_attempt(self):
        self.answer(solver(floor=LATE, extra=LATE))
        with self.assertRaisesRegex(ValueError, "checked floor, use run --finish"):
            self.command("build", self.tmp / "bundle", "--allow-missing", "toy")
        self.assertIn("floor-2", self.command("run", "--floor-only", expected=2)["toy"]["request"])
        state = self.command("run", "--finish")["toy"]
        self.assertEqual(state["selected"], "floor-1")
        self.assertEqual(self.selected()["stopped_before"], ["floor-2", "candidate-1"])

    def test_finish_waits_for_the_first_valid_floor(self):
        self.assertIn("floor-1", self.command("run", "--finish", expected=2)["toy"]["request"])
        self.answer(solver(official=LATE))
        self.assertIn("floor-2", self.command("run", "--finish", expected=2)["toy"]["request"])

    def test_early_stops_of_slow_solvers(self):
        early = dict(reason="exhausted", unused=0.9)
        self.slow_floor()
        state = self.answer(solver(120, 120, extra=LATE, **early))
        instruction = self.context(state)["instruction"]
        self.assertIn(requests_auto.EARLY_STOP_POLICY, instruction)
        self.assertIn(requests_auto.SLOW_FLOOR_POLICY, instruction)
        self.assertNotIn(requests_auto.KEEP_CANDIDATE_FLOOR, instruction)
        self.assertTrue(instruction.startswith("Return a complete module with a much faster floor. "))
        self.assertNotIn("passed every", instruction)
        state = self.answer(solver(90, 90), expected=0)  # In time, so it replaces the better slow one.
        self.assertEqual((state["selected"], state.get("warning")), ("candidate-2", None))
        self.selected()

    def test_a_slow_successor_must_beat_the_slow_floor_too(self):
        self.slow_floor()
        self.answer(solver(120, 120, extra=LATE, reason="exhausted", unused=0.9))
        state = self.answer(solver(140, 140, extra=LATE), expected=0)
        self.assertEqual(state["selected"], "candidate-2")
        self.assertIn("The selected candidate failed an early trial", state["warning"])
        self.assertEqual(self.selected()["replaced"], "candidate-1")

    def test_no_slow_note_after_a_candidate_in_time(self):
        self.slow_floor()
        state = self.answer(solver(120, 120, reason="exhausted", unused=0.9))
        self.assertIn("candidate-2", state["request"])
        instruction = self.context(state)["instruction"]
        self.assertNotIn(requests_auto.SLOW_FLOOR_POLICY, instruction)
        self.assertIn(requests_auto.KEEP_CANDIDATE_FLOOR, instruction)
        self.assertTrue(instruction.startswith("Return a complete module with the floor of previous_candidate. "))
        self.assertNotIn("preserving the accepted floor", instruction)
        # The open request must not cost the candidate that already won.
        state = self.command("run", "--floor-only")["toy"]
        self.assertEqual((state["selected"], state.get("warning")), ("candidate-1", None))
        self.assertIs(self.selected()["floor_only"], False)

    def test_a_candidate_that_passes_the_early_trials_replaces_a_slow_floor(self):
        self.slow_floor()
        state = self.answer(solver(90, 90), expected=0)
        self.assertEqual((state["selected"], state.get("warning")), ("candidate-1", None))
        self.assertEqual(self.selected()["method"], "only-passing")

    def test_two_slow_solvers_are_compared_at_the_official_limit(self):
        self.slow_floor()
        state = self.answer(solver(90, 90, extra=LATE))
        self.assertIn("candidate-2", state["request"])
        context = self.context(state)
        instruction = context["instruction"]
        self.assertIn(requests_auto.SLOW_FLOOR_POLICY, instruction)
        self.assertNotIn("come from that floor", instruction)
        # The usual text says that every first trial passed.
        self.assertNotIn("Every first trial of it passed", instruction)
        self.assertIn("It passed its first runs at the official limits but failed trials with less time, and it did not replace "
                      "the floor. A candidate that still fails such trials replaces the floor only if it is better on average and at"
                      " most 2 percent worse on every instance that against_floor_percent does not mark as small."
                      " against_floor_percent", instruction)
        self.assertNotIn("A candidate replaces the floor only if", instruction)
        self.assertIn(" previous_failures come from attempt 1.", instruction)
        self.assertIs(context["previous_candidate"]["missed_early_trials"], True)
        self.assertEqual([(row["phase"], row["error"]) for row in context["previous_failures"]], [("full", LATE)] * 2)
        state = self.answer(solver(103, 104, extra=LATE), expected=0)
        self.assertEqual(state["selected"], "candidate-2")
        self.assertIn("The selected candidate failed", state["warning"])
        record = self.selected()
        self.assertEqual((record["official_only"], record["repeat_rounds"]), (True, 2))

    def test_a_slow_candidate_that_fails_a_repeated_run(self):
        self.slow_floor()

        def repeats(root, slug, sources, names, reverse=False):
            rows = repeat_source(root, slug, sources, names)
            rows["candidate"] = [{"phase": "full", "instance": name, "limit": 60, "error": "timeout after 60 s"} for name in names]
            return rows
        with patch.object(workflow, "repeat_source", repeats):
            state = self.answer(solver(101, 101, floor=LATE, extra=LATE))
        context = self.context(state)
        self.assertIn("It passed its first runs at the official limits but failed trials with less time, and it did not replace "
                      "the floor. " + requests_auto.LOST_RULES["repeat-failure"] + " previous_failures come",
                      context["instruction"])
        # The list has room for eight entries, and the failure that decided comes first.
        self.assertEqual([row["error"] for row in context["previous_failures"]], ["timeout after 60 s"] * 2 + [LATE] * 4)

    def test_a_lost_or_failed_candidate_leaves_the_slow_floor(self):
        self.slow_floor()
        self.answer(solver(official=LATE))
        state = self.answer(solver(90, 90, floor=LATE), expected=0)
        self.assertEqual(state["selected"], "floor-1")
        self.assertIn("The selected floor failed", state["warning"])
        self.selected()

    def test_both_warnings_of_a_slow_floor_are_kept(self):
        self.slow_floor()
        late = lambda root, slug, sources, names, reverse=False: {  # noqa: E731
            label: [{"phase": "full", "instance": name, "limit": 60, "error": "late run"} for name in names]
            for label in sources}
        with patch.object(workflow, "repeat_source", late):
            self.answer(solver(101, 101, extra=LATE))
            state = self.answer(solver(50, 50, extra=LATE), expected=0)
        self.assertEqual(state["selected"], "floor-1")
        self.assertIn("The selected floor failed a repeated run: late run. The selected floor failed an early", state["warning"])
        self.assertEqual(self.selected()["warning"], state["warning"])

    def test_a_slow_candidate_never_replaces_a_floor_that_is_in_time(self):
        self.answer(solver())
        state = self.answer(solver(150, 150, extra=LATE))
        self.assertIn("candidate-2", state["request"])
        self.assertEqual({row["error"] for row in self.context(state)["previous_failures"]}, {LATE})
        state = self.answer(solver(150, 150, floor=LATE), expected=0)
        self.assertEqual((state["selected"], state.get("warning")), ("floor-1", None))
        self.selected()


class EarlyStop(Case):
    EARLY = dict(reason="exhausted", unused=0.97)

    def setUp(self):
        super().setUp()
        self.fake()
        self.answer(solver())

    def pending(self, *values, **facts):
        state = self.answer(solver(*values, **{**self.EARLY, **facts}))
        self.assertIn("candidate-2", state["request"])
        return state

    def test_the_request_names_the_early_end(self):
        state = self.pending(120, 120)
        context = self.context(state)
        self.assertEqual(context["previous_candidate"], {
            "attempt": 1, "source": (self.folder / "candidate-1/source.py").read_text(), "decided_by": "early-stop",
            "largest_input": {"instance_number": 2, "limit_s": 60, "stop_reason": "exhausted", "unused_percent": 100}})
        self.assertIn(requests_auto.EARLY_STOP_POLICY, context["instruction"])
        self.assertNotIn(requests_auto.LOST_POLICY, context["instruction"])
        self.assertNotIn(requests_auto.SLOW_FLOOR_POLICY, context["instruction"])
        self.assertNotIn(requests_auto.KEEP_CANDIDATE_FLOOR, context["instruction"])
        self.assertTrue(context["instruction"].startswith(
            "Return a complete module preserving the accepted floor's behavior. "))
        self.assertEqual(context["previous_failures"], [])
        self.assertEqual(context["previous_floor_source"], (self.folder / "floor-1/source.py").read_text())

    def test_the_better_of_the_two_candidates_stays(self):
        for values, facts, expected in (((140, 140), {}, "candidate-2"), ((110, 110), {}, "candidate-1"),
                                        ((122, 121), {}, "candidate-2"), ((140, 140), dict(extra=LATE), "candidate-1"),
                                        ((140, 140), dict(official=LATE), "candidate-1"),
                                        ((120, 120), {}, "candidate-2"), ((140, 140), self.EARLY, "candidate-2")):
            with self.subTest(values=values, facts=facts):
                self.pending(120, 120)
                state = self.answer(solver(*values, **facts), expected=0)
                self.assertEqual((state["winner"], state["selected"]), ("candidate", expected))
                record = self.selected()
                self.assertEqual(record.get("replaced"), "candidate-1" if expected == "candidate-2" else None)
                self.assertNotIn("stopped_before", record)
                for name in ("candidate-1", "candidate-2"):
                    for path in sorted((self.folder / name).rglob("*"), reverse=True):
                        path.unlink()
                    (self.folder / name).rmdir()
                (self.folder / "selected.json").unlink()

    def test_the_repeated_runs_of_the_first_candidate_count(self):
        self.pending(103, 102)
        seen = []
        real = choose.choose

        def spy(*args, **options):
            seen.append(options.get("repeats", ()))
            return real(*args, **options)
        with patch.object(choose, "choose", spy):
            self.answer(solver(104, 104), expected=0)
        first = max(seen, key=len)[0]
        self.assertEqual([row["objective"] for row in first["floor"]], [103, 102])
        self.assertEqual(set(first), {"cases", "floor"})

    def test_the_successor_must_beat_the_floor_too(self):
        # Each step loses at most 2 percent on the large instance, but both together lose 3.
        self.pending(150, 98.5)
        state = self.answer(solver(300, 97), expected=0)
        self.assertEqual(state["selected"], "candidate-1")
        self.assertEqual(flow.read(self.folder / "candidate-2/comparison.json")["decision"]["winner"], "candidate")
        self.selected()

    def test_a_loss_on_a_small_input_does_not_decide(self):
        state = self.answer(solver(96, 150), expected=0)
        self.assertEqual(state["selected"], "candidate-1")
        record = self.selected()
        self.assertEqual(record["small_input_losses"], {"one.json": 0.96})
        self.assertEqual(flow.read(self.folder / "candidate-1/comparison.json")["decision"]["small_input_losses"],
                         record["small_input_losses"])

    def test_a_successor_keeps_the_record_of_its_small_losses(self):
        self.pending(96, 150)
        state = self.answer(solver(95.5, 200), expected=0)
        self.assertEqual(state["selected"], "candidate-2")
        record = self.selected()
        self.assertNotIn("small_input_losses", record)  # Against candidate-1 the loss is below 2 percent.
        self.assertEqual(record["small_input_losses_to_floor"], {"one.json": 0.955})

    def test_reference_values_need_no_mark(self):
        task = {"instances": ["one.json", "two.json"], "seconds": 60}
        for method, marked in (("floor-ratio", True), ("reference-ratio", False), ("repeat-failure", False)):
            choice = {"method": method, "case_ratios": {"one.json": 0.9, "two.json": 1.0}}
            rows = automation.defeat(task, choice, [], [], 1, "", {"one.json": 10, "two.json": 20_000})["against_floor_percent"]
            self.assertEqual([row.get("small", False) for row in rows], [marked, False])

    def test_the_request_marks_small_inputs(self):
        context = self.context(self.answer(solver(150, 90)))
        self.assertEqual([(row["instance_number"], row["percent"], row.get("small"))
                          for row in context["previous_candidate"]["against_floor_percent"]], [(1, 50.0, True), (2, -10.0, None)])
        self.assertIn("at most 2 percent worse on every instance that against_floor_percent does not mark as small.",
                      context["instruction"])

    def test_repeats_count_against_the_floor(self):
        def repeats(root, slug, sources, names, reverse=False):
            values = {"floor": 100, "candidate": 104} if sources["floor"].parent.name == "floor-1" else {"floor": 104, "candidate": 108}
            return {label: [full_row(facts_of(path), name, 60) | {"objective": values[label]} for name in names]
                    for label, path in sources.items()}
        with patch.object(workflow, "repeat_source", repeats):
            self.pending(104, 104)
            real, seen = choose.choose, []

            def spy(task, alternatives, **options):
                seen.append((alternatives, options.get("repeats", ())))
                return real(task, alternatives, **options)
            with patch.object(choose, "choose", spy):
                state = self.answer(solver(108, 108), expected=0)
        self.assertEqual(state["selected"], "candidate-2")
        [records] = [records for alternatives, records in seen
                     if any("floor" not in record for record in records)]
        self.assertEqual([sorted(record) for record in records], [["cases", "floor"]] * 2 + [["candidate", "cases"]] * 2)
        self.assertEqual([[row["objective"] for row in record.get("floor", record.get("candidate"))] for record in records],
                         [[100, 100]] * 2 + [[108, 108]] * 2)

    def test_a_failed_floor_run_counts_for_the_successor_too(self):
        def repeats(root, slug, sources, names, reverse=False):
            rows = repeat_source(root, slug, sources, names)
            if sources["floor"].parent.name == "floor-1":
                rows["floor"] = [{"phase": "full", "instance": name, "limit": 60, "error": "late run"} for name in names]
            return rows
        with patch.object(workflow, "repeat_source", repeats):
            self.pending(99, 99)  # It wins because the floor failed its repeated run.
            state = self.answer(solver(99.5, 99.5), expected=0)
        self.assertEqual((state["selected"], state.get("warning")), ("candidate-2", None))
        self.selected()

    def test_all_earlier_floor_runs_count(self):
        (self.root / "automation").rename(self.tmp / "before")
        self.command("run", "--attempts", 4, expected=2)
        self.answer(solver())
        self.assertIn("candidate-2", self.answer(solver(97, 102))["request"])  # Close, so it is repeated.
        self.assertIn("candidate-3", self.answer(solver(104, 104, **self.EARLY))["request"])
        real, seen = choose.choose, []

        def spy(task, alternatives, **options):
            seen.append(options.get("repeats", ()))
            return real(task, alternatives, **options)
        with patch.object(choose, "choose", spy):
            state = self.answer(solver(120, 120), expected=0)
        self.assertEqual(state["selected"], "candidate-3")
        rounds = [flow.read(self.folder / name / "comparison.json")["decision"]["repeat_rounds"]
                  for name in ("candidate-1", "candidate-2")]
        self.assertEqual(rounds, [2, 2])
        # The last comparison is the one with the floor.
        self.assertEqual(sum("floor" in record for record in seen[-1]), 4)
        self.selected()

    def test_a_failed_repeat_of_the_kept_candidate_is_a_warning(self):
        self.pending(103, 103)
        late = lambda root, slug, sources, names, reverse=False: {  # noqa: E731
            label: [{"phase": "full", "instance": name, "limit": 60, "error": "late run"} for name in names]
            for label in sources}
        with patch.object(workflow, "repeat_source", late):
            state = self.answer(solver(104, 104), expected=0)
        self.assertEqual((state["selected"], state["warning"]),
                         ("candidate-1", "The selected candidate failed a repeated run: late run"))
        self.assertEqual(self.selected()["warning"], state["warning"])

    def test_the_open_request_can_be_left(self):
        for options in (("--finish",), ("--floor-only",), ("--floor-only", "--finish")):
            with self.subTest(options=options):
                self.pending(120, 120)
                state = self.command("run", *options)["toy"]
                self.assertEqual(state["selected"], "candidate-1")
                record = self.selected()
                self.assertEqual((record["stopped_before"], record["floor_only"]), (["candidate-2"], False))
                self.assertEqual(self.command("run")["toy"], state)
                # A reply that arrives after the selection changes nothing.
                workflow.save(self.folder / "candidate-2/reply.json", {"model": "late"})
                self.assertEqual(self.command("run")["toy"], state)
                self.selected()
                for name in ("candidate-1", "candidate-2"):
                    for path in sorted((self.folder / name).rglob("*"), reverse=True):
                        path.unlink()
                    (self.folder / name).rmdir()
                (self.folder / "selected.json").unlink()

    def test_finish_and_floor_only_without_a_winner(self):
        for candidate, options, stopped in ((None, ("--finish",), ["candidate-1"]), (90, ("--finish",), ["candidate-2"]),
                                            (None, ("--floor-only",), None)):
            with self.subTest(candidate=candidate, options=options):
                if candidate:
                    self.answer(solver(candidate, candidate))
                state = self.command("run", *options)["toy"]
                self.assertEqual(state["selected"], "floor-1")
                record = self.selected()
                self.assertEqual((record.get("stopped_before"), record["floor_only"]), (stopped, options == ("--floor-only",)))
                (self.folder / "selected.json").unlink()

    def test_the_floor_after_an_ordinary_win(self):
        self.answer(solver(120, 120), expected=0)
        (self.folder / "selected.json").unlink()
        self.assertEqual(self.command("run", "--floor-only")["toy"]["selected"], "floor-1")

    def test_the_floor_after_moving_a_selection_away(self):
        # The guide names this way to upload the floor while the audit of a selected candidate is not ready.
        self.pending(120, 120)
        self.command("run", "--finish")
        aside = self.tmp / "aside"
        aside.mkdir()
        for path in (self.folder / "selected.json", *self.folder.glob("candidate-*")):
            path.rename(aside / path.name)
        self.assertEqual(self.command("run", "--floor-only")["toy"]["selected"], "floor-1")
        self.selected()

    def test_a_recorded_answer_is_never_ignored(self):
        state = self.pending(120, 120)
        reply = self.tmp / "reply.py"
        reply.write_text(solver(140, 140))
        self.command("record", "toy", state["request_id"], reply, "--model", "offline-test")
        # Both commands evaluate it first.
        state = self.command("run", "--floor-only")["toy"]
        self.assertEqual(state["selected"], "candidate-2")
        self.assertNotIn("stopped_before", self.selected())
        (self.folder / "selected.json").unlink()
        self.assertEqual(self.command("run", "--finish")["toy"], state)

    def test_no_second_request_without_an_early_end(self):
        for facts in (dict(reason="proof"), dict(reason="budget"), dict(unused=0.5)):
            with self.subTest(facts=facts):
                state = self.answer(solver(120, 120, **{**self.EARLY, **facts}), expected=0)
                self.assertEqual(state["selected"], "candidate-1")
                for path in sorted((self.folder / "candidate-1").rglob("*"), reverse=True):
                    path.unlink()
                (self.folder / "candidate-1").rmdir()
                (self.folder / "selected.json").unlink()

    def test_equal_results_with_an_early_end_ask_again(self):
        path = self.inputs / "task.json"
        workflow.save(path, flow.read(path) | {"references": {"one.json": 100, "two.json": 100}})
        (self.root / "automation").rename(self.tmp / "before")
        self.answer(solver())
        self.pending(100, 100)
        state = self.answer(solver(110, 110), expected=0)
        self.assertEqual(state["selected"], "candidate-2")
        self.assertNotIn("replaced", self.selected())

    def test_the_last_attempt_asks_for_nothing(self):
        self.answer(solver(90, 90))
        state = self.answer(solver(120, 120, **self.EARLY), expected=0)
        self.assertEqual(state["selected"], "candidate-2")

    def test_one_follow_up_at_most(self):
        (self.root / "automation").rename(self.tmp / "before")
        self.command("run", "--attempts", 4, expected=2)
        self.answer(solver())
        self.pending(120, 120)
        state = self.answer(solver(140, 140, **self.EARLY), expected=0)
        self.assertEqual(state["selected"], "candidate-2")

    def test_a_failed_follow_up_ends_the_task(self):
        (self.root / "automation").rename(self.tmp / "before")
        self.command("run", "--attempts", 4, expected=2)
        self.answer(solver())
        self.pending(120, 120)
        state = self.answer("pass", expected=0)
        self.assertEqual(state["selected"], "candidate-1")
        self.selected()


class Rules(unittest.TestCase):
    TASK = dict(slug="toy", instances=["a", "b"], seconds=60, limits={"a": 10}, objective="maximize", checker="checker.py")
    SIZES = {"a": 20_000, "b": 30_000}

    def rows(self, **runtime):
        runtime = {"safe": True, "reason": "exhausted", "search_s": 50.0, "unused_s": 40.0} | runtime
        rows = [dict(phase="floor", instance="a", limit=1), dict(phase="full", instance="a", limit=10),
                dict(phase="floor", instance="b", limit=5), dict(phase="full", instance="b", limit=10),
                dict(phase="full", instance="b", limit=60)]
        return [row | dict(objective=1, independent_checker=True, runtime=runtime) for row in rows]

    def test_only_the_official_run_on_the_largest_input_counts(self):
        self.assertEqual(choose.stopped_early(self.TASK, self.rows(), self.SIZES),
                         {"instance_number": 2, "limit_s": 60, "stop_reason": "exhausted", "unused_percent": 80})
        swapped = {"a": 30_000, "b": 20_000}
        self.assertEqual(choose.stopped_early(self.TASK, self.rows(), swapped)["limit_s"], 10)
        rows = self.rows()
        rows[-1]["runtime"] = {"reason": "budget", "search_s": 50.0, "unused_s": 0.0}
        self.assertIsNone(choose.stopped_early(self.TASK, rows, self.SIZES))
        self.assertIsNotNone(choose.stopped_early(self.TASK, rows, swapped))
        self.assertIsNone(choose.stopped_early(self.TASK, self.rows(), {"a": 1, "b": choose.SMALL_INPUT_BYTES - 1}))
        for runtime in (dict(search_s=None), dict(unused_s="40"), dict(search_s=0.0), dict(unused_s=25.0)):
            self.assertIsNone(choose.stopped_early(self.TASK, self.rows(**runtime), self.SIZES), runtime)
        del rows[-1]["runtime"]
        self.assertIsNone(choose.stopped_early(self.TASK, rows, self.SIZES))

    def judge(self, rows, **options):
        return choose.choose(self.TASK, {"floor": rows}, official_only=True, **options)["winner"]

    def test_official_runs_need_complete_evidence(self):
        rows = self.rows()
        for index in (0, 2, 3):
            rows[index] = {key: rows[index][key] for key in ("phase", "instance", "limit")} | {"error": "late"}
        self.assertEqual(self.judge(rows), "floor")
        self.assertIsNone(choose.choose(self.TASK, {"floor": rows})["winner"])
        for index in (1, 4):  # The 10 s run of instance a is its official one.
            broken = [dict(row) for row in rows]
            broken[index]["error"] = "late"
            self.assertIsNone(self.judge(broken))
            self.assertIsNone(self.judge([row for i, row in enumerate(rows) if i != index]))
            self.assertIsNone(self.judge([*rows, rows[index]]))
            broken = [dict(row) for row in rows]
            broken[index]["independent_checker"] = False
            self.assertIsNone(self.judge(broken))
        # With an official limit below 10 s the extra run is the longer one.
        short = self.TASK | {"limits": {"a": 5, "b": 5}}
        rows = [dict(phase="full", instance=name, limit=limit, **result) for name in "ab" for limit, result in (
            (5, dict(objective=1, independent_checker=True)), (10, dict(error="late")))]
        self.assertEqual(choose.choose(short, {"floor": rows}, official_only=True)["winner"], "floor")
        rows = self.rows()
        self.assertIsNone(self.judge([*rows, {"phase": "source", "error": "Undeclared dependency: x"}]))
        self.assertIsNone(self.judge([*rows, {"phase": "full", "error": "no case"}]))
        self.assertIsNone(self.judge("rows"))


class RealRun(Case):
    """Real trials and a real archive. The floor needs 6.3 s: too late for the 5 s and 10 s trials, valid at 60 s."""

    def test_slow_solver_reaches_the_archive(self):
        path = self.inputs / "task.json"
        workflow.save(path, flow.read(path) | {"instances": ["one.json"]})
        slow = module({"one": 100}).replace("    x = ", "    import time\n    time.sleep(6.3)\n    x = ")
        self.command("run", "--attempts", 1, expected=2)
        state = self.answer(slow)
        self.assertIn("candidate-1", state["request"])
        state = self.command("run", "--floor-only")["toy"]
        self.assertIn("extra 10 s trial", state["warning"])
        self.command("build", self.tmp / "bundle")
        self.assertEqual(auto.verify(self.tmp / "bundle")["problems"], 1)
        report = flow.read(self.tmp / "bundle/replay/preflight.json")
        self.assertIs(report["passed"], True)
        self.assertEqual([(row["limit"], "error" in row) for row in report["problems"]["toy"]], [(10, True), (60, False)])
        # A failure at the official limit still blocks the archive.
        real = workflow.case

        def case(work, slug, name, seconds, *args, **options):
            workflow.require(seconds != 60, "late")
            return real(work, slug, name, seconds, *args, **options)
        with patch.object(workflow, "case", case), self.assertRaisesRegex(ValueError, "Replay failed preflight"):
            self.command("build", self.tmp / "second")


if __name__ == "__main__":
    unittest.main()
