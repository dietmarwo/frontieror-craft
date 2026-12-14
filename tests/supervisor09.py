"""Subprocess fault tests for the standalone supervisor."""
import json
from pathlib import Path
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from assemble import assemble


CHECKER = r"""
import argparse
import json

def main():
    parser = argparse.ArgumentParser()
    for name in ('instance_path', 'solution_path', 'result_path'):
        parser.add_argument('--' + name)
    args = parser.parse_args()
    with open(args.instance_path) as stream:
        instance = json.load(stream)
    with open(args.solution_path) as stream:
        solution = json.load(stream)
    actual = solution['value']
    with open(args.result_path, 'w') as stream:
        json.dump({'feasible': actual >= instance['minimum'],
                   'computed_objective_value': actual}, stream)

if __name__ == '__main__':
    main()
"""

FLOOR = """
import json
import os
from pathlib import Path
import subprocess
import sys
import time

def floor(instance):
    return {'value': instance['minimum'], 'objective_value': 1}

def improve(instance, start, deadline, publish):
"""


class SupervisorTests(unittest.TestCase):
    def exercise(self, source, event, memory=None, code=None):
        with TemporaryDirectory() as directory:
            run_fault(Path(directory), source, event, memory, code)

    def test_hanging_grandchild(self):
        self.exercise(FLOOR + "    subprocess.Popen([sys.executable, '-c', 'while True: pass']).wait()\n",
                      "deadline")

    def test_crash_after_floor(self):
        self.exercise(FLOOR + "    os._exit(31)\n", "child_exit", code=31)

    def test_memory_limit(self):
        self.exercise(FLOOR + "    data = bytearray(140_000_000)\n"
                      "    data[::4096] = bytes([1]) * len(data[::4096])\n"
                      "    time.sleep(60)\n", "memory", memory=80_000_000)

    def test_infeasible_candidate(self):
        self.exercise(FLOOR + "    assert not publish({'value': -1})\n", "rejected")

    def test_ignored_budget(self):
        self.exercise(FLOOR + "    while time.monotonic() < deadline + 60: time.sleep(0.01)\n",
                      "deadline")

    def test_retry_floor_and_protect_output(self):
        self.exercise("""
from pathlib import Path
import sys

if not FLOOR_ONLY:
    raise RuntimeError("crash before publishing")
assert publish({'value': 4})
Path(sys.argv[sys.argv.index('--output') + 1]).write_text('invalid')
""", "retry_floor")

    def test_proof_exits_immediately(self):
        self.exercise(FLOOR + '    prove("matches lower bound")\n'
                      '    raise AssertionError("proof should stop improvement")\n', "proof")


def run_fault(path, source, event, memory, expected_code=None):
    algorithm, checker, solver, instance, solution, result = [
        path / name for name in ("algorithm.py", "checker.py", "solve.py", "instance.json",
                                 "solution.json", "result.json")]
    algorithm.write_text(source)
    checker.write_text(CHECKER)
    instance.write_text('{"minimum":4}')
    assemble(algorithm, checker, solver, memory_bytes=memory)
    start = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-B", str(solver), "--problem", "fault", "--instance", str(instance),
         "--output", str(solution), "--time-limit", "10"],
        capture_output=True, text=True, timeout=10)
    wall = time.monotonic() - start
    assert proc.returncode == 0, proc.stderr
    assert wall < 10, (wall, proc.stderr)
    logs = [json.loads(line) for line in proc.stderr.splitlines() if line.startswith("{")]
    assert any(row["event"] == event and
               (expected_code is None or row.get("code") == expected_code) for row in logs), logs
    assert all(not row.get("remaining_pids") for row in logs), logs
    if event == "proof":
        assert wall < 2, (wall, proc.stderr)
    assert json.loads(solution.read_bytes()) == {"objective_value": 4, "value": 4}
    subprocess.run(
        [sys.executable, "-B", str(checker), "--instance_path", str(instance),
         "--solution_path", str(solution), "--result_path", str(result)],
        check=True, timeout=2)
    assert json.loads(result.read_bytes()) == {"feasible": True, "computed_objective_value": 4}


if __name__ == "__main__":
    unittest.main()
