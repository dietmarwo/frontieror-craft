"""Keep worker faults and resource stress separate from frozen ledger runs."""

import importlib.util
import os
from pathlib import Path
import random
import sys
import tempfile

from run import HERE, adopt_orphans, dump, measured, sha

ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from supervisor09 import FLOOR, run_fault
from assemble import assemble


def diagnostics(output):
    reports = {}
    for label, injected, event, code in (
        ("crash_after_floor", "os._exit(31)", "child_exit", 31),
        ("invalid_reply", "assert not publish({'value': -1})", "rejected", None),
        ("worker_cancellation", "os.kill(os.getpid(), 15)", "child_exit", -15),
        ("uncooperative_worker", "while True: time.sleep(0.01)", "deadline", None),
    ):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                events = run_fault(Path(tmp), FLOOR + f"    {injected}\n", event, None, code)
                reports[label] = {"detected_and_checked_floor_retained": True, "events": events}
            except Exception as error:
                reports[label] = {"detected_and_checked_floor_retained": False, "error": repr(error)}
        dump(output, reports)

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        rng = random.Random(9016013)
        instance = dict(family="knapsack", capacity=410000,
                        items=[(rng.randint(1, 5000), rng.randint(1, 5000)) for _ in range(1550)])
        source = work / "solver.py"
        fallback = ("    import sys\n    try:\n        import gurobipy\n"
                    "    except ImportError:\n"
                    "        print('{\"event\":\"optional_backend_unavailable\",\"backend\":\"gurobipy\"}', file=sys.stderr)\n"
                    "    else:\n        raise RuntimeError('diagnostic expects optional backend to be absent')\n")
        algorithm = (HERE / "solver.py").read_text()
        source.write_text(algorithm.replace("    import numpy as np\n", fallback + "    import numpy as np\n"))
        solver = work / "solve.py"
        fixture = work / "instance.json"
        report = {"optional_backend_present": importlib.util.find_spec("gurobipy") is not None,
                  "capacity": instance["capacity"], "size": len(instance["items"]),
                  "nominal_decision_table_bytes": (instance["capacity"] + 1) * len(instance["items"])}
        if not report["optional_backend_present"]:
            dump(fixture, instance)
            assemble(source, HERE / "checker.py", solver, "maximize")
            solver.chmod(0o444)
            report.update(measured(solver, fixture, instance, work / "solution.json", 60))
            report.update(fixture_sha256=sha(fixture), solver_sha256=sha(solver))
        reports["large_dp_missing_optional_backend"] = report
    dump(output, reports)
    return all(report.get("detected_and_checked_floor_retained", report.get("pass", False))
               for report in reports.values())


if __name__ == "__main__":
    if os.sched_getaffinity(0) != {7}:
        raise SystemExit("Set CPU affinity to CPU 7")
    adopt_orphans()
    sys.exit(not diagnostics(Path(sys.argv[1])))
