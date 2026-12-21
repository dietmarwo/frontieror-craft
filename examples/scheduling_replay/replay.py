"""Exercise fixed synthetic scheduling templates through the offline supervisor.

Run under Python 3.12 on Linux, with the pinned scheduling-craft source
checkout on PYTHONPATH for its campaign generators. See CANDIDATES.md.
"""
import argparse
from dataclasses import asdict
from importlib.metadata import version
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "framework")]
import automation
import choose
import flow
import race_requests
from scheduling_advice import SHIFT_STATEMENT, STATEMENTS, TICKETS
from scheduling_hypotheses import hypotheses
from benchmarks.s3_controls.campaign import CONTROLS, checked_objective
import scheduling_craft as sc
from audit import backend_template
from models import source


FLOOR = """def floor(instance):
    return instance["warm"]
"""
CHECKER = """import argparse
import json
from math import isclose, isfinite
from pathlib import Path
import scheduling_craft as sc
from {module} import {cls}

parser = argparse.ArgumentParser()
for name in ('instance_path', 'solution_path', 'result_path'):
    parser.add_argument('--' + name, type=Path, required=True)
args = parser.parse_args()
p = {cls}(**json.loads(args.instance_path.read_bytes())['data'])
answer = json.loads(args.solution_path.read_bytes())
result = dict(feasible=False, computed_objective_value=None)
try:
    audit = sc.check(p, answer['solution'])
    value = answer['objective_value']
    if (audit.feasible and type(value) in (int, float) and isfinite(value)
            and isclose(value, audit.objective, abs_tol=1e-6, rel_tol=1e-8)):
        result.update(feasible=True, computed_objective_value=audit.objective)
except (ValueError, KeyError, TypeError, OverflowError):
    pass
args.result_path.write_text(json.dumps(result, allow_nan=False))
"""


def fixtures(root, slug, seeds):
    c = CONTROLS[slug]
    if c.maximize:
        raise ValueError("This experiment requires a minimization model")
    folder = root / "inputs" / slug
    folder.mkdir(parents=True)
    names = []
    for seed in seeds:
        problem = c.generate(seed)
        start = sc.construct(problem, limits=sc.Limits(seconds=1, max_moves=1000, workers=1, seed=19))
        cost = checked_objective(c, problem, dict(solution=start.solution, objective=start.objective))
        if cost is None:
            raise ValueError(f"Missing supplied start for {slug} seed {seed}")
        name = f"generated_{seed}.json"
        flow.save(folder / name, dict(data=asdict(problem),
                                     warm=dict(solution=start.solution, objective_value=cost)))
        names.append(name)
    cls = type(problem)
    model = slug.replace("_", "-")
    statement = SHIFT_STATEMENT if model == "shift-roster" else STATEMENTS[model][0]
    scope = " Use half-unit positions and eighth-unit times for the optional search." if slug == "quay_calls" else ""
    flow.save(folder / "task.json", dict(
        slug=slug, statement=statement, seconds=60, instances=names, objective="minimize",
        checker="checker.py",
        input_schema=f"data contains the {cls.__name__} constructor fields. warm is a checked feasible start." + scope,
        output_schema="Return solution in native witness format and its objective_value.",
    ))
    (folder / "checker.py").write_text(CHECKER.format(module=cls.__module__, cls=cls.__name__))


def prepare(root, model, first, count):
    slug = model.replace("-", "_")
    fixtures(root, slug, range(first, first + count))
    # The template is expanded with only this model's backend branch and imports.
    packages = ["scheduling-craft==0.1.0", "numpy", "scipy", "highspy==1.15.1", "ortools==9.15.6755"]
    for package in packages:
        name, _, expected = package.partition("==")
        if expected and expected != version(name):
            raise ValueError(f"Expected {package}")
    previous = root / "floor.py"
    previous_source = FLOOR + "\n\ndef improve(instance, start, deadline, publish):\n    pass\n"
    previous.write_text(previous_source)
    decision, task, checker, instances, _ = automation.describe(root, slug, packages)
    # Reproduce recorded prompt shapes for the fixed offline templates below.
    race_requests._render_requests(decision, task, checker, instances, previous_source,
                                   {"initial": "Preserve the feasible start."}, packages, root / "before")
    request = flow.read(root / "before/initial/request.json")
    ideas = hypotheses(request, workers=2, runtime_guard=True, historical_control=True)
    key = model + "-second-process"
    if list(ideas) != [key]:
        raise ValueError(f"Missing or ambiguous second process for {slug}: {list(ideas)}")
    ideas["native"] = "Use one native search and disable the external worker."
    ids = race_requests._render_requests(decision, task, checker, instances, previous_source,
                                         ideas, packages, root / "race")
    for arm in ids:
        directory = root / "race" / arm
        prompt = json.loads(flow.read(directory / "request.json")["messages"][1]["content"])
        if prompt["hypothesis"] != ideas[arm]:
            raise ValueError("Incorrect experiment in candidate request")
        # Evaluate the fixed historical templates as diagnostic solver sources.
        template = backend_template((HERE / "worker.py").read_text(), CONTROLS[slug].backend)
        if arm == "native":
            template = template.replace("USE_EXTERNAL = True", "USE_EXTERNAL = False")
        reply = directory / "answer.py"
        reply.write_text(FLOOR + "\n\n" + source(slug) + "\n" + template)


def evaluate(root, model):
    slug = model.replace("-", "_")
    for arm in ("native", model + "-second-process"):
        directory = root / "race" / arm
        reply = directory / "answer.py"
        rows = choose.evaluate(root, slug, reply)
        trials = directory / "trials.json"
        flow.save(trials, rows)
        request = flow.read(directory / "request.json")
        flow.save(directory / "diagnostic.json", dict(request_id=request["request_id"],
                  source_sha256=flow.sha(reply), trials_sha256=flow.sha(trials)))
        print(model, arm, len(rows), "checks", flush=True)
        errors = [row for row in rows if "error" in row]
        if errors:
            raise ValueError(errors[:2])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=TICKETS)
    parser.add_argument("root", type=Path)
    parser.add_argument("--first", type=int, default=26121701)
    parser.add_argument("--count", type=int, default=24)
    args = parser.parse_args()
    if args.count <= 0:
        parser.error("Use a positive count")
    out = args.root.resolve()
    out.mkdir(parents=True)
    prepare(out, args.model, args.first, args.count)
    evaluate(out, args.model)
