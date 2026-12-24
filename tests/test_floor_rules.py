"""Floor time and trial limits for large inputs, and replies wrapped in a Markdown fence."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import auto
import automation
import choose
import flow
import requests_auto
import round as workflow
from round_replay import ALGORITHM, CHECKER


def make_task(root, seconds=60, slug="toy"):
    base = root / "inputs" / slug
    workflow.save(base / "task.json", dict(slug=slug, statement="Copy the supplied value.",
                  objective="maximize", checker="checker.py", instances=["one.json"], seconds=seconds))
    workflow.save(base / "one.json", {"value": 7})
    (base / "checker.py").write_text(CHECKER)
    return base


def messages(root):
    """Every request text of both request paths for one fixed task."""
    base = make_task(root)
    decision, task, checker, instances, _ = automation.describe(root, "toy", [])
    result = {}
    for stage in ("floor", "candidate"):
        built = requests_auto.build(task, checker, instances, decision["profile"], decision["portfolio"],
                                    [], decision["files"], decision["framework"], stage, 1, "pass")
        result["auto " + stage] = built["messages"]
    for stage in ("analyst", "floor", "candidate"):
        result["chat " + stage] = workflow.training_request(root, base.name, stage)["messages"]
    return result


def large_inputs():
    """Every byte of an input counts as a further step, so tiny files act like very large ones."""
    return patch.multiple(flow, FLOOR_FREE_BYTES=0, FLOOR_STEP_BYTES=1, SINGLE_TRIAL_BYTES=1)


# Digests of messages(root) as the framework produced them before the floor time could depend on size.
SMALL_INPUT_MESSAGES = {
    "auto floor": "e2e985d2a11a3c1f705f910f08bf10fb72f2f292b1ee2a55fd83e3ef3a6b9573",
    "auto candidate": "a72f3f00d8eec52e5de0d7b5df97870eae19497736dbf75f711acf23f71b1317",
    "chat analyst": "26902c0e74487abdced650cc68ce3269ab4079b772889d7042d82e32ee0a90e0",
    "chat floor": "dc3b2871772712b7616f8080ffc1c460c1f3af7909098f789b5347520e5f0a72",
    "chat candidate": "e56e755191f1925c6f7997d97401fb94742568e8f90315f03df2ff3f1ed5a7b7",
}


class Temporary(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.root = self.tmp / "round"


class Rules(unittest.TestCase):
    def test_floor_seconds(self):
        for limit, size, expected in (
                (10, 0, 1), (10, 10_000_000, 1), (10, 10_999_999, 1), (10, 11_000_000, 1.05),
                (10, 43_000_000, 2.65), (10, 90_000_000, 5), (10, 400_000_000, 5),
                (60, 10_000_000, 1), (60, 171_000_000, 9.05), (60, 10**10, 30),
                (300, 26_000_000, 1.8), (5, 10_000_000, .5), (5, 30_000_000, 1.5), (2, 10**9, 1.0)):
            self.assertEqual(flow.floor_seconds(limit, size), expected, (limit, size))
        for limit in (.5, 2, 10, 60, 300):
            for size in (0, 9_999_999, 12_345_678, 10**9):
                self.assertGreaterEqual(flow.floor_seconds(limit, size), min(1, .1 * limit))

    def test_floor_trial_seconds(self):
        for limit, size, expected in ((10, 0, 1), (5, 0, .5), (20, 0, 2), (50, 0, 5), (60, 0, 5), (300, 0, 5),
                                      (10, 43_000_000, 2.65), (10, 200_000_000, 5), (60, 43_000_000, 5),
                                      (60, 171_000_000, 9.05), (300, 171_000_000, 9.05)):
            self.assertAlmostEqual(flow.floor_trial_seconds(limit, size), expected, msg=(limit, size))
            # The trial never fails a floor that keeps to the time in the request.
            self.assertGreaterEqual(flow.floor_trial_seconds(limit, size), flow.floor_seconds(limit, size))

    def test_trial_limits(self):
        for limit, size, expected in (
                (60, 0, [10, 60]), (60, 99_999_999, [10, 60]), (60, 100_000_000, [60]),
                (10, 5, [10]), (300, 400_000_000, [300]), (2, 0, [2, 10]), (2, 100_000_000, [2])):
            self.assertEqual(flow.trial_limits(limit, size), expected, (limit, size))


class Coverage(Temporary):
    TASK = dict(slug="toy", instances=["a.json", "b.json"], seconds=60, objective="maximize",
                checker="checker.py")

    def rows(self, floors, full):
        cases = [("floor", name, limit) for name, limit in floors] + [("full", *case) for case in full]
        return [dict(phase=phase, instance=name, limit=limit, objective=1, independent_checker=True)
                for phase, name, limit in cases]

    def test_choose_expects_coverage_by_size(self):
        sizes = {"a.json": 100_000_000, "b.json": 5}
        large = self.rows([("a.json", 5.5), ("b.json", 5)], [("a.json", 60), ("b.json", 10), ("b.json", 60)])
        small = self.rows([("a.json", 5), ("b.json", 5)],
                          [(name, limit) for name in ("a.json", "b.json") for limit in (10, 60)])
        winner = lambda rows, **kw: choose.choose(self.TASK, {"floor": rows}, **kw)["winner"]
        self.assertEqual(winner(large, sizes=sizes), "floor")
        self.assertEqual(winner(small), "floor")
        self.assertIsNone(winner(large))
        self.assertIsNone(winner(small, sizes=sizes))

    def test_trials_give_the_longer_floor_time_and_drop_the_short_run(self):
        base = make_task(self.root, seconds=20)
        source = self.tmp / "solve.py"
        # A floor which needs 1.3 s passes the 2 s of a 20 s problem and misses the 1 s of a 10 s problem.
        source.write_text("import time\n" + ALGORITHM.replace(
            '    return {"objective_value"', '    time.sleep(1.3)\n    return {"objective_value"', 1))
        shape = lambda rows: [(r["phase"], r["limit"], "error" in r) for r in rows]
        rows = choose.evaluate(self.root, "toy", source)
        self.assertEqual(shape(rows), [("floor", 2, False), ("full", 10, False), ("full", 20, False)], rows)
        [checked] = workflow.check_source(self.root, "toy", source, floor=True)
        self.assertEqual((checked["limit"], "error" in checked), (2, False))
        make_task(self.root, seconds=10)
        self.assertEqual(shape(choose.evaluate(self.root, "toy", source)), [("floor", 1, True), ("full", 10, False)])
        make_task(self.root, seconds=20)
        with large_inputs():
            rows = choose.evaluate(self.root, "toy", source)
            self.assertEqual(shape(rows), [("floor", 2, False), ("full", 20, False)], rows)
            task = flow.read(base / "task.json")
            sizes = flow.input_sizes(base, task)
            self.assertEqual(sizes, {"one.json": (base / "one.json").stat().st_size})
            self.assertEqual(choose.choose(task, {"floor": rows}, sizes=sizes)["winner"], "floor")
            # A source which never reaches a trial reports the same cases.
            source.write_text("pass")
            self.assertEqual(shape(choose.evaluate(self.root, "toy", source)),
                             [("floor", 2, True), ("full", 20, True)])

    def test_missing_input_stays_a_failed_trial(self):
        base = make_task(self.root)
        source = self.tmp / "solve.py"
        source.write_text(ALGORITHM)
        (base / "one.json").unlink()
        rows = choose.evaluate(self.root, "toy", source)
        self.assertEqual({(r["phase"], r["limit"]) for r in rows}, {("floor", 5), ("full", 10), ("full", 60)})
        self.assertTrue(all("error" in r for r in rows))


class Requests(Temporary):
    def test_small_inputs_keep_their_messages(self):
        # Check each added policy once and keep the original message digests
        # as an independent guard on all surrounding text.
        sent = messages(self.root)
        plain = {}
        for key, value in sent.items():
            for policy, expected in (
                (requests_auto.MODULE_POLICY, key != "chat analyst"),
                (requests_auto._FEASIBLE_FIRST, key.startswith("auto ")),
                (requests_auto._NATIVE_SEARCH_BUDGET, key == "auto candidate"),
            ):
                self.assertEqual(sum(m["content"].count(policy) for m in value), int(expected), key)
                value = [dict(m, content=m["content"].replace(policy, "")) for m in value]
            plain[key] = flow.digest(value)
        self.assertEqual(plain, SMALL_INPUT_MESSAGES)

    def test_large_inputs_state_the_floor_time(self):
        with patch.multiple(flow, FLOOR_FREE_BYTES=0, FLOOR_STEP_BYTES=1):
            sent = messages(self.root)
            decision = automation.describe(self.root, "toy", [])[0]
        self.assertEqual(decision["profile"]["floor_seconds"], [[60, 1.85]])
        self.assertEqual(flow.digest(sent.pop("chat analyst")), SMALL_INPUT_MESSAGES["chat analyst"])
        for key, value in sent.items():
            text = " ".join(m["content"] for m in value).replace("\\n", " ").replace("\n", " ")
            self.assertIn("1.85 s at the 60 s limit", text, key)
            self.assertIn("reading and decoding the input file", text, key)
            self.assertNotIn("ten percent", text, key)
            self.assertNotIn("10 percent", text, key)

    def test_one_large_file_among_small_ones_is_stated(self):
        base = make_task(self.root)
        workflow.save(base / "two.json", {"value": 7, "padding": " " * 40})
        task = dict(flow.read(base / "task.json"), instances=["one.json", "two.json"])
        small, large = ((base / name).stat().st_size for name in task["instances"])
        with patch.multiple(flow, FLOOR_FREE_BYTES=small, FLOOR_STEP_BYTES=1):
            self.assertEqual(flow.floor_budgets(base, task), [[60, 1], [60, flow.floor_seconds(60, large)]])

    def test_one_limit_with_two_file_sizes_is_a_range(self):
        self.assertIn(": 1 to 9.05 s at the 60 s limit.", flow.floor_notice([[60, 1], [60, 9.05]]))


class Failures(Temporary):
    """A repair request names the kind and the line of an exception, and none of its text."""

    def repair(self, module):
        make_task(self.root, seconds=10)
        source = self.tmp / "solve.py"
        source.write_text(module)
        rows = choose.evaluate(self.root, "toy", source)
        return [d["error"] for d in requests_auto._diagnostics(automation.feedback(rows), ["one.json"])]

    def test_exception_in_improve(self):
        module = ALGORITHM.replace('    prove("The only permitted answer has the input value.")', '    return start.get("secret 4711")')
        line = module.splitlines().index('    return start.get("secret 4711")') + 1
        [error] = self.repair(module)
        self.assertEqual(error, "The solver process ended with an error or needed a second floor run, "
                                f"solver raised AttributeError at module line {line}")

    def test_exception_in_floor(self):
        module = 'def floor(instance):\n    raise KeyError("secret 4711")\n\ndef improve(instance, start, deadline, publish):\n    pass\n'
        errors = self.repair(module)
        self.assertEqual(set(errors), {"exit code 1, solver raised KeyError at module line 2"})

    def test_floor_past_the_deadline(self):
        module = ('import time\n\ndef floor(instance):\n    time.sleep(9)\n    return {"x": 1, "objective_value": 1}\n\n'
                  'def improve(instance, start, deadline, publish):\n    pass\n')
        self.assertEqual(self.repair(module), [
            "timeout after 1 s",
            "floor had published no checked answer when the 10 s run was stopped. Publish a valid first answer much earlier"])

    def test_only_a_stopped_run_without_an_answer_is_late(self):
        def log(*events):
            return "\n".join(["noise", "7", *(json.dumps(e) for e in events)])
        none = {"event": "no_valid_incumbent"}
        for event, extra, late in (("reserve_floor", {"published": False}, True), ("deadline", {"published": False}, True),
                                   ("deadline", {"published": True}, False), ("deadline", {"count": 0}, False),
                                   ("child_exit", {"published": False}, False), ("memory", {"published": False}, False)):
            with self.subTest(event=event, extra=extra):
                self.assertEqual(bool(flow.unanswered(log({"event": event, **extra}, none))), late)
        self.assertEqual(flow.unanswered(log({"event": "reserve_floor", "published": False})), "")
        self.assertEqual(flow.unanswered(log({"event": "memory", "published": False}, {"event": "deadline", "published": False}, none)), "")
        [item] = requests_auto._diagnostics([{"error": f"exit code 1{flow.UNANSWERED}; solver raised KeyError at module line 2"}], [])
        self.assertEqual(item["error"], "floor had published no checked answer when the run was stopped."
                                        " Publish a valid first answer much earlier, solver raised KeyError at module line 2")

    def test_improve_past_the_deadline(self):
        module = ALGORITHM.replace('    prove("The only permitted answer has the input value.")', "    while True:\n        pass")
        [error] = self.repair(module)
        self.assertEqual(error, "improve or its process was still running at the final deadline of the 10 s run and was"
                                " killed. floor had published an answer. Look for a loop or a library call which runs past the deadline,"
                                " or for a thread or an executor which was left running")

    def test_forced_stops_are_named(self):
        def reason(*events):
            log = "\n".join(json.dumps(e) for e in events)
            return workflow.runtime_report(log, 60, 55.8)["reason"]
        stop = dict(event="deadline", code=-9, floor_only=False, published=True, remaining_pids=[])
        plain = "abnormal worker exit or recovery"
        self.assertEqual(reason(stop), plain + ", stopped at the deadline")
        self.assertEqual(reason({**stop, "event": "memory"}), plain + ", stopped at the memory limit")
        self.assertEqual(reason({**stop, "event": "orphan", "code": 0}), plain + ", child process left running")
        # Before a first answer, in a recovery run of floor or in the worker's own note, improve is not the cause.
        for other in ({**stop, "published": False}, {**stop, "floor_only": True}, {**stop, "event": "reserve_floor"},
                      {**stop, "event": "orphan", "code": -6},
                      dict(event="deadline", objective=1, count=2)):
            self.assertEqual(reason(other), plain, other)
        crash = dict(event="child_exit", code=1, floor_only=False, published=True, remaining_pids=[])
        self.assertEqual(reason(dict(event="deadline", objective=1, count=2), crash), plain)

    def test_time_and_memory_messages(self):
        for reason, message in (
                ("abnormal worker exit or recovery", "The solver process ended with an error or needed a second floor run"),
                ("abnormal worker exit or recovery, stopped at the deadline",
                 "improve or its process was still running at the final deadline of the 300 s run and was killed. floor had"
                 " published an answer. Look for a loop or a library call which runs past the deadline, or for a thread or an executor"
                 " which was left running"),
                ("abnormal worker exit or recovery, stopped at the memory limit",
                 "The solver reached the memory limit of the 300 s run and was killed. floor had published an answer"),
                ("abnormal worker exit or recovery, child process left running",
                 "The solver ended but left a process running in the 300 s run. Kill and wait for every child."
                 " multiprocessing with spawn or forkserver and shared_memory leave a helper process. Use subprocess"),
                ("worker or process exceeded its safety budget",
                 "The solver returned too late, after the deadline of the 300 s run")):
            row = dict(phase="full", instance="b.json", error=f"toy/b.json/300s/candidate: {reason}")
            self.assertEqual(requests_auto._diagnostics(automation.feedback([row]), ["a.json", "b.json"]),
                             [dict(error=message, phase="full", instance_number=2)])

    def test_a_child_left_running(self):
        module = ALGORITHM.replace('    prove("The only permitted answer has the input value.")',
                                   "    import subprocess\n    subprocess.Popen(['sleep', '60'])\n    return 'exhausted'")
        [error] = self.repair(module)
        self.assertIn("The solver ended but left a process running in the 10 s run. Kill and wait for every child.", error)
        # A child which is killed and waited for passes, as the request advises.
        self.assertEqual(self.repair(module.replace("subprocess.Popen(['sleep', '60'])",
                                                    "child = subprocess.Popen(['sleep', '60']); child.kill(); child.wait()")), [])

    def test_the_limit_comes_from_the_label_of_the_trial(self):
        for label, expected in (("toy/b.json/2.65s/floor", " of the 2.65 s run"), ("toy/10s/60s/full", " of the 60 s run"),
                                ("toy/b.json", "")):
            [item] = requests_auto._diagnostics([dict(error=f"{label}: worker or process exceeded its safety budget")], [])
            self.assertEqual(item["error"], "The solver returned too late, after the deadline" + expected)

    def test_syntax_error_names_type_and_line(self):
        for old, new, where in (("    pass\n", "    pass\n      x = 1\n", ": IndentationError at line 6"),
                                ("    pass\n", "    x = (secret_4711\n", ": SyntaxError at line 5"),
                                ("    pass\n", "    return '\ud800'\n", "")):
            source = ("def floor(instance):\n    return {}\n\ndef improve(instance, start, deadline, publish):\n"
                      "    pass\n").replace(old, new)
            with self.assertRaises(ValueError) as caught:
                requests_auto.validate_source(source)
            row = dict(phase="source", error=str(caught.exception))
            self.assertEqual(requests_auto._diagnostics([row], []),
                             [dict(error="Invalid Python source" + where, phase="source")])

    def test_only_the_last_exception_of_the_module(self):
        frame = '  File "<generated solver>", line {}, in floor\n    x\n'
        head = "Traceback (most recent call last):\n"
        self.assertEqual(flow.solver_exception(head + frame.format(3) + "ValueError: 1\n\nDuring handling\n\n"
                                               + head + frame.format(7) + frame.format(9) + "highspy.Error: 4711\n"),
                         "; solver raised highspy.Error at module line 9")
        # The type line comes first. A line of the message is never taken for a type.
        local = head + frame.format(3) + "floor.<locals>.Infeasible: first\nSECRET_NOTE\n"
        self.assertEqual(flow.solver_exception(local), "")
        for other in ("", "ValueError: no trace", head + '  File "x.py", line 3, in f\nValueError: outside\n',
                      head + frame.format(3)):
            self.assertEqual(flow.solver_exception(other), "")


class TryModule(Temporary):
    def setUp(self):
        super().setUp()
        self.input = make_task(self.root, seconds=10) / "one.json"

    def command(self, module, instance=None, *options, expected=0):
        source = self.tmp / "module.py"
        source.write_text(module)
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        done = subprocess.run([sys.executable, "-B", Path(flow.__file__).with_name("try_module.py"), "--root", self.root,
                               *options, "toy", source, instance or self.input], capture_output=True, text=True,
                              env={**os.environ, "OPENROUTER_API_KEY": "secret 4711"})
        self.assertEqual(done.returncode, expected, done.stdout + done.stderr)
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)
        self.assertNotIn("secret 4711", done.stdout + done.stderr)
        return json.loads(done.stdout) if done.stdout else None, done.stderr

    def errors(self, module, *options):
        result, _ = self.command(module, None, *options, expected=1)
        self.assertIs(result["ok"], False)
        return [(row["trial"], row["error"].partition(": ")[2]) for row in result["trials"] if "error" in row]

    def test_same_trials_as_a_round(self):
        own = self.tmp / "own.json"
        own.write_text('{"value": 9}')
        for path, value in ((None, 7), (own, 9)):
            result, log = self.command("```python\n" + ALGORITHM + "```\n", path)
            self.assertIs(result["ok"], True)
            self.assertEqual([(row["trial"], row["limit_s"], row["objective"]) for row in result["trials"]],
                             [("floor", 1, value), ("full", 10, value)])
            self.assertIn('"event": "child_exit"', log)
            self.assertNotIn('"event": "published"', log)
        result, _ = self.command(ALGORITHM, None, "--limit", "20")
        self.assertEqual([row["limit_s"] for row in result["trials"]], [2, 10, 20])

    def test_instance_named_like_a_file_of_the_trial(self):
        # These clash with files which the task or a trial keeps beside its copy of the instance.
        for name in ("task.json", "solution.json", "check.json", "floor", "peak-kib"):
            own = self.tmp / "own" / name
            own.parent.mkdir(exist_ok=True)
            own.write_text('{"value": 9}')
            with self.subTest(name=name):
                result, _ = self.command(ALGORITHM, own)
                self.assertEqual([row["objective"] for row in result["trials"]], [9, 9])

    def test_failures(self):
        body = '    prove("The only permitted answer has the input value.")'
        # The wrapper passes a time as start. Expecting an answer there crashes after the floor was published.
        self.assertEqual(self.errors(ALGORITHM.replace(body, "    start.get(1)")), [
            ("full", "abnormal worker exit or recovery; solver raised AttributeError at module line 9")])
        late = ALGORITHM.replace("    return {", "    import time; time.sleep(1.5)\n    return {", 1)
        self.assertEqual(self.errors(late), [("floor", "timeout after 1 s")])
        self.assertEqual([trial for trial, _ in self.errors(ALGORITHM.replace('instance["value"]}', 'instance["x"]}', 1))],
                         ["floor", "full"])
        self.assertIn("FileNotFoundError", self.command(ALGORITHM, self.tmp / "none.json", expected=2)[1])
        self.assertIn("positive limit", self.command(ALGORITHM, None, "--limit", "0", expected=2)[1])

    def test_source_rules_of_a_recorded_reply(self):
        for module, message in ((ALGORITHM.replace("publish):", "publish, extra=None):"), "Expected improve"),
                                (ALGORITHM + "\ndef floor(instance):\n    pass\n", "Expected one top-level"),
                                ("publish({})\n", "Expected one top-level"), ("def floor(:\n", "Invalid Python source: SyntaxError at line 1")):
            self.assertIn(message, self.command(module, expected=2)[1])
        unused = ALGORITHM + "\nif not True:\n    import pytest\n"
        self.command(unused)
        workflow.save(self.root / "automation/toy/plan.json", {"packages": ["numpy"]})
        self.assertIn("Undeclared dependency: pytest", self.command(unused, expected=2)[1])

    def test_task_settings_reach_the_trials(self):
        base = self.input.parent
        task = flow.read(base / "task.json")
        (base / "data").mkdir()
        (base / "data/rule.txt").write_text("one.json")
        # This checker needs its asset and the public file name.
        text = CHECKER.replace("def main():\n", "def main():\n    import sys\n    assert Path(sys.argv[sys.argv.index("
                               "'--instance_path') + 1]).name == Path(__file__).with_name('data').joinpath('rule.txt')"
                               ".read_text()\n", 1)
        (base / "checker.py").write_text(text)
        workflow.save(base / "task.json", {**task, "checker_assets": ["data/rule.txt"], "limits": {"one.json": 20}})
        result, _ = self.command(ALGORITHM)
        self.assertEqual([row["limit_s"] for row in result["trials"]], [2, 10, 20])
        (base / "checker.py").write_text(CHECKER)
        workflow.save(base / "task.json", {**task, "stage1_floor_only": True})
        result, _ = self.command(ALGORITHM)
        self.assertEqual([row["trial"] for row in result["trials"]], ["floor", "full"])

    def test_module_sees_neither_keys_nor_the_original_input(self):
        module = ALGORITHM.replace("def floor(instance):\n", "def floor(instance):\n"
            "    import os, sys\n    print(os.environ.get('OPENROUTER_API_KEY'), file=sys.stderr)\n"
            "    open(sys.argv[sys.argv.index('--instance') + 1], 'a').write(' ')\n", 1)
        self.assertEqual({error for _, error in self.errors(module)}, {"modified input"})


class Fences(unittest.TestCase):
    def test_one_surrounding_fence_is_removed(self):
        for reply, module in (
                ("```python\nx = 1\n```", "x = 1"),
                ("```PY\nx = 1\n```\n", "x = 1"),
                ("```\nx = 1\n```", "x = 1"),
                ("```python3\nx = 1\n```", "x = 1"),
                ("``` python\nx = 1\n```", "x = 1"),
                ("\ufeff\r\n```Python\r\nx = 1\r\ny = 2\r\n```\r\n", "x = 1\r\ny = 2"),
                ("  \n\ufeff```python \n  \nx = 1\n```  \n\n", "x = 1"),
                ('```python\nx = """\n```\ncode\n```\n"""\n```', 'x = """\n```\ncode\n```\n"""')):
            self.assertEqual(flow.unfence(reply), module, repr(reply))

    def test_everything_else_is_left_alone(self):
        for reply in (
                "x = 1\r\n", "\ufeffx = 1\n",
                "Here it is:\n```python\nx = 1\n```",
                "```python\nx = 1\n```\nThat is all.",
                "```python\nx = 1\n```\n\n```python\ny = 2\n```",
                "```\nx = 1\n```\nor\n```\ny = 2\n```",
                "```json\n{}\n```", "```python2\nx = 1\n```", "````python\nx = 1\n````",
                "```python\nx = 1", 'x = """\n```\n"""\n'):
            self.assertEqual(flow.unfence(reply), reply, repr(reply))


class Recording(Temporary):
    def command(self, *args, expected=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            status = auto.main(["--root", str(self.root), *map(str, args)])
        self.assertEqual(status, expected, stream.getvalue())
        text = stream.getvalue()
        # A build prints preflight lines ahead of its receipt.
        return json.loads(text[max(0, text.find("\n{\n")):])

    def record(self, data):
        state = self.command("run", expected=2)["toy"]
        reply = self.tmp / "reply.txt"
        reply.write_bytes(data)
        result = self.command("record", "toy", state["request_id"], reply, "--model", "test")
        return result, (self.root / state["request"]).parent

    def test_fenced_reply_and_large_input_build_and_verify(self):
        make_task(self.root)
        raw = ("\ufeff```python\r\n" + ALGORITHM.replace("\n", "\r\n") + "```\r\n").encode()
        with large_inputs():
            result, folder = self.record(raw)
            self.assertIs(result["fence_removed"], True)
            self.assertEqual((folder / "reply.raw").read_bytes(), raw)
            stored = flow.read(folder / "reply.json")
            self.assertEqual(sorted(stored), ["model", "request_id", "source"])
            self.assertEqual(stored["source"], ALGORITHM.rstrip("\n").replace("\n", "\r\n"))
            plain = ALGORITHM.replace("\n", "\r\n").encode()
            result, second = self.record(plain)
            self.assertNotIn("fence_removed", result)
            self.assertFalse((second / "reply.raw").exists())
            self.assertEqual(flow.read(second / "reply.json")["source"].encode(), plain)
            self.assertIn("s at the 60 s limit", flow.read(second / "request.json")["messages"][1]["content"])
            self.assertEqual(self.command("run")["toy"]["status"], "selected")
            output = self.tmp / "bundle"
            with contextlib.redirect_stderr(io.StringIO()):
                self.command("build", output)
            self.assertEqual(auto.verify(output)["status"], "verified")
            checks = flow.read(output / "replay/preflight.json")["problems"]["toy"]
            self.assertEqual([row["limit"] for row in checks], [60])
            kept = output / "frozen" / folder.relative_to(self.root) / "reply.raw"
            self.assertEqual(kept.read_bytes(), raw)
            kept.write_bytes(raw + b" ")
            with self.assertRaisesRegex(ValueError, "changed"):
                auto.verify(output)

    def test_copy_of_an_interrupted_recording_is_dropped(self):
        make_task(self.root)
        state = self.command("run", expected=2)["toy"]
        left = (self.root / state["request"]).with_name("reply.raw")
        left.write_bytes(b"left over")
        self.record(ALGORITHM.encode())
        self.assertFalse(left.exists())

    def test_chat_record_and_hosted_call(self):
        make_task(self.root, seconds=10)
        request = self.tmp / "request.json"
        workflow.save(request, workflow.training_request(self.root, "toy", "floor"))
        reply = self.tmp / "reply.py"
        reply.write_bytes(("\ufeff```PY\r\n" + ALGORITHM.replace("\n", "\r\n") + "```").encode())
        output = workflow.record_chat(self.root, request, reply, "test")
        self.assertEqual((output / "solve.py").read_text(), ALGORITHM.rstrip("\n"))
        sender = lambda payload: {"choices": [{"message": {"content": "```Python\n" + ALGORITHM + "```"}}],
                                  "usage": {"cost": .01}}
        target = self.tmp / "call/solve.py"
        workflow.model_call(request, target, "test", .1, .05, sender)
        self.assertEqual(target.read_text(), ALGORITHM.rstrip("\n"))


if __name__ == "__main__":
    unittest.main()
