"""Offline race worker checks using original toy deliveries."""

import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import race_workers


SOLVER = """import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

parser = argparse.ArgumentParser()
parser.add_argument('--problem')
parser.add_argument('--instance', type=Path)
parser.add_argument('--output', type=Path)
parser.add_argument('--time-limit', type=float)
args = parser.parse_args()
data = json.loads(args.instance.read_text())
assert args.problem == 'toy'
assert Path.cwd() == Path(__file__).parent
assert args.instance.parent != Path.cwd()
assert len(os.sched_getaffinity(0)) == data.get('cpus', 2)
assert os.environ['OMP_NUM_THREADS'] == os.environ['OPENBLAS_NUM_THREADS'] == str(data.get('threads', 2))

action = data.get('action')
if action == 'crash':
    raise RuntimeError('intentional solver crash')
if action == 'modify':
    args.instance.write_text('{}')
if action in ('orphan', 'late'):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'],
                             start_new_session=True)
    Path(data['marker']).write_text(str(child.pid))
if action == 'late':
    time.sleep(20)
if action == 'bad_json':
    args.output.write_text('{')
    sys.exit(0)
time.sleep(data.get('sleep', 0))
objective = {'wrong': 4, 'nonfinite': float('nan')}.get(action, 5)
args.output.write_text(json.dumps({'objective_value': objective,
                                  'affinity': sorted(os.sched_getaffinity(0))}))
"""

CHECKER = """import argparse
import json
import os
from pathlib import Path

parser = argparse.ArgumentParser()
for item in ('instance_path', 'solution_path', 'result_path'):
    parser.add_argument('--' + item, type=Path)
args = parser.parse_args()
data = json.loads(args.instance_path.read_text())
solution = json.loads(args.solution_path.read_text())
assert sorted(os.sched_getaffinity(0)) == solution['affinity']
assert os.environ['OPENBLAS_NUM_THREADS'] == str(data.get('threads', 2))
args.result_path.write_text(json.dumps({'feasible': True, 'computed_objective_value': 5}))
"""


def run(base):
    solver, checker = base / "solver.py", base / "checker.py"
    solver.write_text(SOLVER)
    checker.write_text(CHECKER)
    fixtures = {
        "valid": {}, "slow": {"sleep": 0.7}, "wrong": {"action": "wrong"},
        "nonfinite": {"action": "nonfinite"}, "modify": {"action": "modify"},
        "crash": {"action": "crash"}, "bad_json": {"action": "bad_json"},
        "orphan": {"action": "orphan", "marker": str(base / "pid-orphan")},
        "late": {"action": "late", "marker": str(base / "pid-late")},
    }
    jobs = {}
    for name, fixture in fixtures.items():
        instance = base / (name + ".json")
        instance.write_text(json.dumps(fixture))
        jobs[name] = dict(solver=str(solver), checker=str(checker), instance=str(instance), name=name,
                          slug="toy", limit=0.6 if name == "late" else 3)

    parent_env = os.environ.copy()
    parent_cpus = os.sched_getaffinity(0)
    with patch.object(race_workers, "_available_memory", return_value=1000 * race_workers.MIB):
        order = list(race_workers.run_jobs([jobs["slow"], jobs["valid"]], threads=4, job_mib=16))
    results = {job["name"]: result for job, result in order}
    for result in results.values():
        assert result["ok"] and result["objective"] == 5 and result["independent_checker"], result
        assert len(result["cpus"]) == 2 and set(result["cpus"]) <= parent_cpus
        assert result["elapsed_s"] > 0 and result["peak_process_kib"] > 0, result
    if len(parent_cpus) >= 4:
        assert order[0][0] is jobs["valid"], order
        assert not set(results["valid"]["cpus"]).intersection(results["slow"]["cpus"])

    failures = {"wrong": "independent checker rejected", "nonfinite": "invalid objective",
                "modify": "modified input", "crash": "exit code", "bad_json": "property name",
                "orphan": "orphaned processes", "late": "timeout"}
    with patch.object(race_workers, "_available_memory", return_value=1000 * race_workers.MIB):
        tried = list(race_workers.run_jobs([jobs[name] for name in failures], threads=4, job_mib=16))
    for job, result in tried:
        name = job["name"]
        assert job is jobs[name] and not result["ok"] and failures[name] in result["error"], (job, result)
        assert result["elapsed_s"] > 0 and len(result["log"]) <= race_workers.flow.DIAGNOSTIC_CHARS
        if name == "crash":
            assert "intentional solver crash" in result["log"], result
        if name in {"orphan", "late"}:
            pid = int((base / ("pid-" + name)).read_text())
            assert not Path(f"/proc/{pid}").exists(), pid
    assert len(tried) == len(failures)
    assert json.loads(Path(jobs["modify"]["instance"]).read_text()) == fixtures["modify"]
    assert os.environ == parent_env and os.sched_getaffinity(0) == parent_cpus

    one_slot = race_workers.MEMORY_RESERVE + 16 * race_workers.MIB
    with patch.object(race_workers, "_available_memory", return_value=one_slot):
        order = list(race_workers.run_jobs([jobs["slow"], jobs["valid"]], threads=4, job_mib=16))
        assert [job["name"] for job, _ in order] == ["slow", "valid"], order
    with patch.object(race_workers, "_available_memory", return_value=one_slot - 1):
        [(job, result)] = race_workers.run_jobs([jobs["valid"]], threads=2, job_mib=16)
        assert job is jobs["valid"] and not result["ok"] and "available memory" in result["error"]
    with patch.object(race_workers, "_available_memory", return_value=one_slot):
        [(job, result)] = race_workers.run_jobs([dict(jobs["valid"], checker=str(base / "missing"))],
                                              threads=2, job_mib=16)
        assert not result["ok"] and "checker file" in result["error"]


REWRITE = "from pathlib import Path\nimport sys\n{}\n"


def changed_sources(base):
    """Neither the solver nor the checker may change the programs that judge a trial."""
    solver, checker, instance = base / "changed.py", base / "changed-checker.py", base / "changed.json"
    job = dict(solver=str(solver), checker=str(checker), instance=str(instance), slug="toy", limit=3)
    instance.write_text(json.dumps(dict(cpus=1, threads=1)))
    inputs = "Path(sys.argv[0]).parents[2] / 'inputs' / 'toy'"
    link = "p = Path(__file__); q = p.with_name('copy.py'); q.write_bytes(p.read_bytes()); p.unlink(); p.symlink_to(q)"
    grow = "p = {}; p.write_text(p.read_text() + '\\n# changed\\n')"
    for before, after, error in (
            ("", "", None),
            (grow.format("Path(__file__)"), "", "modified trial source: solve.py"),
            (link, "", "modified trial source: solve.py"),
            (grow.format(inputs + " / 'changed-checker.py'"), "", "modified trial source: changed-checker.py"),
            (f"p = {inputs} / 'changed.json'; p.write_text(p.read_text() + ' ')", "", "modified input"),
            ("", grow.format("Path(__file__)"), "modified trial source: changed-checker.py"),
            ("", "p = Path(__file__).parents[2] / 'algorithms' / 'toy' / 'solve.py'; p.write_text('')",
             "modified trial source: solve.py")):
        solver.write_text(REWRITE.format(before) + SOLVER)
        checker.write_text(REWRITE.format(after) + CHECKER)
        checked = base / "checked"
        checker.write_text(checker.read_text() + f"open({str(checked)!r}, 'w').close()\n")
        checked.unlink(missing_ok=True)
        [(_, result)] = race_workers.run_jobs([job], threads=1, cpus_per_job=1, single_search_thread=True, job_mib=16)
        if error is None:
            assert result["ok"] and "solver_log" not in result, result
        else:
            assert not result["ok"] and error in result["error"], (before, after, result)
        # A changed program is found before its verdict is asked for.
        assert checked.exists() == (not before), (before, after)


def study_values(base):
    """A study job passes its seed and budget on, zero included, and returns the solver log."""
    solver, checker, instance = base / "seeded.py", base / "checker.py", base / "seeded.json"
    solver.write_text(SOLVER + "print(os.environ.get('FRONTIEROR_STUDY_SEED'), "
                      "os.environ.get('FRONTIEROR_STUDY_BUDGET'), file=sys.stderr)\n")
    checker.write_text(CHECKER)
    instance.write_text(json.dumps(dict(cpus=1, threads=1)))
    job = dict(solver=str(solver), checker=str(checker), instance=str(instance), slug="toy", limit=3)
    for extra, seen in (({}, None), (dict(study_seed=0, study_budget=2.5), "0 2.5")):
        [(_, result)] = race_workers.run_jobs([job | extra], threads=1, cpus_per_job=1, single_search_thread=True,
                                              job_mib=16)
        assert result["ok"] and result.get("solver_log") == seen, result


def serial_trials(base):
    solver, checker, instance = base / "solver.py", base / "checker.py", base / "serial.json"
    solver.write_text(SOLVER)
    checker.write_text(CHECKER)
    job = dict(solver=str(solver), checker=str(checker), instance=str(instance), slug="toy", limit=3)
    for slots in range(1, min(2, len(os.sched_getaffinity(0))) + 1):
        instance.write_text(json.dumps(dict(cpus=slots, threads=1)))
        [(original, result)] = race_workers.run_jobs([job], threads=slots, cpus_per_job=slots,
                                                    single_search_thread=True, job_mib=16)
        assert original is job and result["ok"] and result["independent_checker"], result
        assert len(result["cpus"]) == slots, result


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        if len(os.sched_getaffinity(0)) >= 2:
            run(base)
            print("Paired race worker affinity, memory admission, checking and process cleanup passed")
        serial_trials(base)
        changed_sources(base)
        study_values(base)
    print("Serial race worker affinity and independent checking passed")
