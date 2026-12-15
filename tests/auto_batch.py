"""Deterministic synthetic round across three time classes and 15 independent tasks."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import random
import sys
import tempfile
import time

from auto_fixtures import exhaustive

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
import auto
import flow

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import auto_demo as demo


def populate(root):
    rng = random.Random(20261214)
    for index in range(15):
        kind = ("bag", "matching", "shifts")[index % 3]
        specification = demo.TASKS[kind]
        slug = f"case_{index:02}"
        base = root / "inputs" / slug
        base.mkdir(parents=True)
        cases = {}
        for n in (5, 7):
            if kind == "bag":
                data = {"weights": rng.choices(range(1, 14), k=n + 4),
                        "values": rng.choices(range(1, 70), k=n + 4), "capacity": 4 * n}
            elif kind == "matching":
                data = {"costs": [rng.choices(range(70), k=n) for _ in range(n)]}
            else:
                data = {"durations": rng.choices(range(1, 30), k=n + 1), "machines": 3}
            filename = f"sample-{n}.json"
            cases[filename] = exhaustive(kind, data)[0]
            flow.save(base / filename, data)
        task = {k: v for k, v in specification.items() if k not in ("cases", "checker")}
        task.update(slug=slug, references=cases, instances=list(cases), checker="checker.py",
                    seconds=(10, 60, 300)[index // 5])
        flow.save(base / "task.json", task)
        (base / "checker.py").write_text(demo.CHECKER_HEADER + specification["checker"]
                                         + demo.CHECKER_CLI)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root, bundle = Path(tmp) / "round", Path(tmp) / "delivered"
        populate(root)
        started = time.monotonic()
        with redirect_stdout(io.StringIO()):
            assert auto.main(["--root", str(root), "run"]) == 0
            assert auto.main(["--root", str(root), "build", str(bundle)]) == 0
        rows = []
        evidence = flow.read(bundle / "replay/preflight.json")["problems"]
        for slug, trials in evidence.items():
            task = flow.read(root / "inputs" / slug / "task.json")
            selection = flow.read(root / "automation" / slug / "selected.json")
            expected = {(name, limit) for name in task["instances"] for limit in {10, task["seconds"]}}
            assert {(row["instance"], row["limit"]) for row in trials} == expected
            assert all(row["independent_checker"] and row["objective"] == task["references"][row["instance"]]
                       for row in trials)
            rows.append({"task": slug, "contract": task["auto_contract"], "winner": selection["winner"],
                         "seconds": task["seconds"], "replay_cases": len(trials),
                         "objectives": [row["objective"] for row in trials]})
        assert len(rows) == 15
        print(json.dumps({"elapsed_s": time.monotonic() - started, "rows": rows}, indent=2))


if __name__ == "__main__":
    main()
