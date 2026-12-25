"""Ask an independent author for realistic test cases and turn the reply into a study plan.

    request STUDY FOLDER            write the request for the author, after the three reviews
    check FOLDER MODULE             test a reply; the author can run this
    build STUDY MODULE OUT --methods METHODS   draw the cases and write OUT/plan.json

The author sees public material and the benchmark review only. The seeds are
drawn here, so an author cannot choose convenient cases. A reply is trusted
local code. It runs in a separate process with a time limit, not in a sandbox.
"""
import argparse
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile

from discovery import digest, encode, read, require, strict_object
import discovery_study
import flow
import study_trials


SCALES = ("medium", "large")
SETTINGS = ("DESCRIPTORS", "SIZE", "KEEP", "TIGHT", "CHANGE", "REASONS")
# Confirmation draws. The gap between two good solvers varies from case to case by more than its
# average, so a decision between them needs about ten large cases.
FRESH, FRESH_LARGE = 2, 10
SECONDS = 120
MAX_BYTES = 200_000_000
SHOWN = 20_000
REASON = 600

_DRIVER = """
import importlib.util, json, sys
path, target, what, *call = sys.argv[1:]
spec = importlib.util.spec_from_file_location("bank_module", path)
module = sys.modules[spec.name] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
if what == "settings":
    value = {name: getattr(module, name) for name in call}
else:
    value = getattr(module, what)(int(call[0]), call[1], call[2] == "True")
with open(target, "w", encoding="utf-8") as stream:
    json.dump(value, stream, allow_nan=False)
"""

REQUEST = """# Test cases for `{slug}`

You design test instances for an optimization problem. Several solvers will be compared on them.
The real evaluation uses hidden instances that nobody here has seen. Earlier test cases were too
easy: different solvers looked equal on them, and a better method was rejected. Your cases must
show the differences that will count on the hidden instances.

You see public material only: the statement, the public examples and the checker. Do not look for
existing solvers, existing test cases or results. Your view must stay independent of them.

## What makes a case useful

1. **The structure of the public examples.** Analyse the examples with code before you write
   anything. Look for relations between fields, not only for ranges: values that repeat, rise
   together or are sorted, a field that is a shifted copy of another one, groups, arrivals in
   bursts, ties, whole numbers. Independent random values destroy such relations.
   Look at the proportions as well: a penalty compared with a price, demand compared with a lot or a
   load, a capacity compared with the daily need, the share of periods in which an option is allowed.
   Keep these proportions when you enlarge an example. Depart from them only where points 3 and 5 need
   it, or to tell types of instance apart, and say so in `REASONS`. If you return several types (see
   below), let each change at most one group of related proportions, for example only those concerning
   costs. Wide random ranges for everything give easy instances.
2. **A realistic size.** The hidden instances are probably much larger than a tiny public example.
   Estimate their size from the statement, the source publication, the time limit and the largest
   public example. `large` is the largest size you find plausible, `medium` a quarter to a half of it.
   No large instance may be smaller than the largest public example, and every large instance must be
   larger than every medium one.
3. **A scarce resource.** At least one capacity, fleet, budget or time window must bind, so that
   simple rules pay for their mistakes. A feasible solution must still exist. If nothing is limited in
   number, take the resource that drives the cost, for example the load per vehicle.
4. **Interaction.** The parts of the problem must influence each other. If an instance splits into
   independent small problems, every solver finds the optimum.
5. **Options that pay only together.** List the options that a plan may leave unused, for example an
   extra delivery day, a supplier, a vehicle, a facility, a setup or overtime. If using one costs a
   fixed amount that several parts can share, let some large instances reward it only when many parts
   use it at the same time. A search that changes one part at a time never opens such an option, and
   small instances hide this. More parts per instance usually bring this about without a change of the
   costs. Raise a fixed cost no further than needed, and name the option in `REASONS`. Skip this point
   if the problem has no such option.

## What to return

One Python file, standard library only, no input and no output:

```python
DESCRIPTORS = {{                       # numbers that describe an instance
    "jobs": {{"path": ["jobs"], "measure": "length"}},
    "load": {{"measure": "quotient",       # total work / (machines * horizon)
             "over": [{{"path": ["jobs", "*", "time"], "measure": "sum"}}],
             "under": [{{"path": ["machines"], "measure": "value"}},
                       {{"path": ["horizon"], "measure": "value"}}]}},
}}
SIZE = "jobs"                         # the descriptor that grows with the instance
KEEP = ["load"]                       # descriptors that must stay close to the public examples
TIGHT = {{"feature": "load", "min": 0.9, "max": None}}   # when the scarce resource binds
CHANGE = None                         # or the one descriptor that contrast=True changes
REASONS = "Where the sizes come from, which relations you found and which you kept."

def generate(seed, scale, contrast):  # one instance as a dict in the public format
    ...

def witness(seed, scale, contrast):   # a feasible solution for the same arguments, or None
    ...
```

- `scale` is `"medium"` or `"large"`. Different seeds must give clearly different instances. Draw the
  exact size at random within the scale. The same arguments must always give the same instance: use
  `random.Random(seed)`, never the time, and do not iterate over sets.
  No instance may equal a public example.
- If there are two or three types of instance, choose the type by `seed % 2` or `seed % 3`. A scale
  normally has three or more draws, `large` about eleven, and their seeds go through the remainders in turn.
- `path` walks through the instance: field names, list positions, `"*"` for all members of a list or
  an object, `"+"` for the total of its members (`["days", "*", "demand", "+"]` is one total per day).
  `measure` is one of `length`, `value`, `sum`, `mean`, `max`, `cv` (standard deviation divided by the
  mean), or, with a second path `other`: `ratio` (sum of `path` divided by sum of `other`),
  `correlation`, `lag_share` (how often a value of `path` equals the next value of `other`).
  `quotient` divides the product of the measures in `over` by the product of those in `under`.
  Every descriptor must be measurable on every public example too. Give at least two.
- `KEEP` holds one or more descriptors other than `SIZE`. It has no fixed tolerance. A person compares the values with the public ones. If a public
  example is so tiny that a relation has no meaning there, leave it out and say so in `REASONS`.
- `TIGHT` names a descriptor with a lower or an upper bound (the other one `None`) that shows how busy
  the scarce resource is, for example needed vehicle time divided by available vehicle time. Every
  large instance must lie inside.
- With `CHANGE = None`, `contrast` is always `False`. Otherwise `CHANGE` is not `SIZE`, and `contrast=True` must return the same
  instance with exactly this one descriptor changed. Use it for the relation that you find most
  important, for example the order of arrivals with unchanged totals. All other descriptors are
  compared without a tolerance.
- `witness` proves that the instance can be solved. Its quality does not matter. Return `None` if you
  cannot build one. The published checker tests it.
- Each call has {seconds} seconds.
{tools}
## Findings of the benchmark review

{review}

## Problem statement

{statement}
{sources}
{examples}
## Checker

{checker}
"""

TOOLS = """
The folder of this request holds the complete examples and the checker as files. Test your file with

    python -B {tool} check {folder} YOUR_FILE.py
"""


def _shorten(value):
    """Show the start of long lists and maps only. The full example is in its own file."""
    if isinstance(value, dict):
        some = list(value.items())[:4 if len(value) > 40 else None]
        return {key: _shorten(item) for key, item in some} | (
            {"...": f"{len(value)} entries in total"} if len(some) < len(value) else {})
    if isinstance(value, list):
        short = [_shorten(item) for item in value[:4]]
        return short + [f"... {len(value)} entries in total"] if len(value) > 6 else [_shorten(v) for v in value]
    return value


def _study(work):
    """Public problem and benchmark review of a study whose three reviews are complete."""
    names = {path.name for path in work.iterdir()}
    stage = next((end for end in ("manifest.json", "frozen.json", "reviewed.json") if end in names), None)
    require(stage is not None, "collect the three reviews first")
    records = discovery_study._load(work, stage)
    review = discovery_study._reviews(records)["benchmark"]
    public = records["benchmark.json"]["problem"]
    require(public["examples"], "the study needs a public example")
    return public, review


def _outside(work, folder):
    """A study folder holds its own records only."""
    require(work.resolve() not in (folder.resolve(), *folder.resolve().parents), f"{folder} lies inside the study")


def request(work, folder, checker=None):
    _outside(work, folder)
    public, review = _study(work)
    code = _checker(public, checker)
    folder.mkdir(parents=True, exist_ok=False)
    examples = []
    for number, example in enumerate(public["examples"], 1):
        name = f"example-{number}.json"
        (folder / name).write_text(json.dumps(example, allow_nan=False))
        text = json.dumps(example, allow_nan=False)
        if len(text) > SHOWN:
            text = json.dumps(_shorten(example), allow_nan=False)[:SHOWN]
            name += ", shortened"
        examples.append(f"## Public example {number} (`{name}`)\n\n```json\n{text}\n```\n")
    (folder / "checker.py").write_bytes(code)
    text = REQUEST.format(
        slug=public["slug"], seconds=SECONDS, statement=public["statement"].strip(), examples="\n".join(examples),
        sources="".join(f"\nPublic source: {source}\n" for source in public.get("sources", [])),
        review=_review(review), checker="```python\n" + code.decode("utf-8").strip() + "\n```",
        tools=TOOLS.format(tool=Path(__file__).resolve(), folder=folder.resolve()))
    (folder / "request.md").write_text(text)
    return {"request": str((folder / "request.md").resolve()), "bytes": len(text.encode())}


def _review(review):
    lines = [review["finding"].strip()]
    for proposal in review["proposals"]:
        lines.append(f"- **{proposal['id']}**: " + " ".join(
            proposal[field].strip()
            for field in ("correlation", "size_regime", "constraint_interaction", "comparison")))
    return "\n".join(lines)


def _checker(public, path):
    if path is not None:
        return Path(path).read_bytes()
    require("checker" in public, "the study has no public checker, use --checker")
    return public["checker"].encode()


def _call(module, folder, what, *arguments):
    target = folder / "value.json"
    target.unlink(missing_ok=True)
    label = what if what == "settings" else f"{what}({', '.join(map(str, arguments))})"
    try:
        run = subprocess.run(
            [sys.executable, "-B", "-c", _DRIVER, str(module), str(target), what, *map(str, arguments)],
            cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=SECONDS)
    except subprocess.TimeoutExpired:
        raise ValueError(f"{label} took more than {SECONDS} seconds") from None
    if run.returncode:
        lines = run.stderr.decode(errors="replace").strip().splitlines()
        raise ValueError(f"{label} failed: " + (lines[-1] if lines else f"exit code {run.returncode}"))
    require(target.stat().st_size <= MAX_BYTES, f"{label} is larger than {MAX_BYTES:,} bytes")
    return json.loads(target.read_bytes(), object_pairs_hook=strict_object)


def _settings(module, folder):
    values = _call(module, folder, "settings", *SETTINGS)
    rules, keep, tight, change = (values[name] for name in ("DESCRIPTORS", "KEEP", "TIGHT", "CHANGE"))
    require(isinstance(rules, dict) and len(rules) > 1, "DESCRIPTORS needs at least two descriptors")
    require(values["SIZE"] in rules, "SIZE must name a descriptor")
    require(isinstance(keep, list) and keep and len(set(keep)) == len(keep) and set(keep) <= rules.keys()
            and values["SIZE"] not in keep, "KEEP must list descriptors other than SIZE")
    require(isinstance(tight, dict) and set(tight) == {"feature", "min", "max"} and tight["feature"] in rules
            and any(tight[k] is not None for k in ("min", "max"))
            and all(tight[k] is None or type(tight[k]) in (int, float) for k in ("min", "max")),
            "TIGHT needs a descriptor and at least one numeric bound")
    require(change is None or (change in rules and change != values["SIZE"]),
            "CHANGE must name a descriptor other than SIZE, or be None")
    require(isinstance(values["REASONS"], str) and values["REASONS"].strip(), "REASONS must explain the choices")
    return values


def _measure(instance, rules, label):
    features = {}
    for name, rule in rules.items():
        try:
            features |= study_trials.measure(instance, {name: rule})
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as error:
            raise ValueError(f"{label}: cannot measure {name!r}: {error!r}") from None
    return features


def _refusal(checker, instance, solution, folder):
    """Why the published checker refuses a witness, or None if it accepts it."""
    paths = {name: folder / (name + ".json") for name in ("instance", "solution", "report")}
    paths["report"].unlink(missing_ok=True)
    for name, value in (("instance", instance), ("solution", solution)):
        paths[name].write_text(json.dumps(value))
    try:
        flow.run_limited([sys.executable, "-B", checker, "--instance_path", paths["instance"], "--solution_path",
                          paths["solution"], "--result_path", paths["report"]], folder, SECONDS, "checker")
        report = json.loads(paths["report"].read_bytes())
    except (OSError, ValueError) as error:
        return str(error)[-REASON:]
    if isinstance(report, dict) and report.get("feasible") is True:
        return None
    return json.dumps(report)[:REASON]


def draw(module, examples, checker, *, seed, explore=1, fresh=FRESH, fresh_large=FRESH_LARGE):
    """Generate, measure and check all cases. Any breach of the contract raises ValueError."""
    require(all(type(n) is int and n > 0 for n in (seed, explore, fresh, fresh_large)),
            "seed and counts must be positive")
    with tempfile.TemporaryDirectory(prefix="bank-") as directory:
        folder = Path(directory)
        (folder / "checker.py").write_bytes(checker)
        source = folder / "module.py"
        shutil.copyfile(module, source)
        settings = _settings(source, folder)
        rules, size, tight = settings["DESCRIPTORS"], settings["SIZE"], settings["TIGHT"]
        public = [_measure(example, rules, f"public example {n}") for n, example in enumerate(examples, 1)]
        shapes = {frozenset(example) for example in examples}
        cases, drawn = [], dict.fromkeys(SCALES, 0)
        seen = {digest(encode(example)): f"public example {n}" for n, example in enumerate(examples, 1)}
        for partition, counts in (("development", (explore, explore)), ("confirmation", (fresh, fresh_large))):
            for scale, count in zip(SCALES, counts):
                for index in range(1, count + 1):
                    parent = f"{partition}-{scale}-{index}"
                    # Successive draws of a scale have successive remainders, see REQUEST.
                    number = 12 * int(digest(f"{seed}/{parent}".encode())[:12], 16) + drawn[scale] % 12
                    drawn[scale] += 1
                    pair = []
                    for contrast in (False, True) if settings["CHANGE"] else (False,):
                        name = parent + ("-contrast" if contrast else "")
                        instance = _call(source, folder, "generate", number, scale, contrast)
                        require(isinstance(instance, dict) and frozenset(instance) in shapes,
                                f"{name}: the fields differ from the public format")
                        content = encode(instance)
                        require(encode(_call(source, folder, "generate", number, scale, contrast)) == content,
                                f"{name}: the same seed gave another instance")
                        twin = seen.setdefault(digest(content), name)
                        require(twin == name, f"{name} equals {twin}")
                        solution = _call(source, folder, "witness", number, scale, contrast)
                        refusal = None if solution is None else _refusal(
                            folder / "checker.py", instance, solution, folder)
                        require(not refusal, f"{name}: the checker rejects the witness: {refusal}")
                        pair.append(dict(case=name, parent=parent, partition=partition, scale=scale, seed=number,
                                         contrast=contrast, features=_measure(instance, rules, name),
                                         witness=solution is not None, instance=instance))
                    if settings["CHANGE"]:
                        one, two = (case["features"] for case in pair)
                        changed = sorted(key for key in one if one[key] != two[key])
                        require(changed == [settings["CHANGE"]], f"{parent}: contrast changes {changed}")
                    cases += pair
    sizes = {scale: [case["features"][size] for case in cases if case["scale"] == scale] for scale in SCALES}
    require(max(sizes["medium"]) < min(sizes["large"]),
            f"{size}: every large case must be larger than every medium one")
    largest = max(features[size] for features in public)
    require(min(sizes["large"]) >= largest, f"{size}: a large case is smaller than a public example ({largest})")
    for case in cases:
        value = case["features"][tight["feature"]]
        case["tight"] = ((tight["min"] is None or value >= tight["min"]) and
                         (tight["max"] is None or value <= tight["max"]))
        require(case["tight"] or case["scale"] != "large",
                f"{case['case']}: {tight['feature']} is {value:g}, outside TIGHT")
    return settings, public, cases


def _report(settings, public, cases, seed):
    """What a person should look at before using the cases."""
    keep = {key: dict(public=[features[key] for features in public],
                      cases=[round(case["features"][key], 6) for case in cases]) for key in settings["KEEP"]}
    size = settings["SIZE"]
    return dict(accepted=True, seed=seed, reasons=settings["REASONS"].strip(),
                size={"descriptor": size, "public": [features[size] for features in public],
                      **{scale: [c["features"][size] for c in cases if c["scale"] == scale] for scale in SCALES}},
                keep=keep, without_witness=[case["case"] for case in cases if not case["witness"]],
                cases=[{k: case[k] for k in ("case", "seed", "scale", "contrast", "features", "tight", "witness")}
                       for case in cases])


def check(folder, module):
    examples = [read(path) for path in sorted(folder.glob("example-*.json"),
                                              key=lambda path: int(path.stem.split("-")[1]))]
    require(examples, "no public examples in " + str(folder))
    seed = 1 + secrets.randbelow(2**31)
    return _report(*draw(module, examples, (folder / "checker.py").read_bytes(), seed=seed), seed)


def _regimes(settings, public, fresh_large):
    size, tight = settings["SIZE"], settings["TIGHT"]
    common = dict(partition="confirmation", scale="large", min_parents=fresh_large, stages=[])
    return [dict(common, name="realistic size", feature=size, min=max(f[size] for f in public), max=None),
            dict(common, name="scarce resource", **tight)]


def build(work, module, out, methods, *, seed=None, explore=1, fresh=FRESH, fresh_large=FRESH_LARGE,
          controls=(), checker=None, min_gain=0.01, sense="minimize"):
    """Write cases, solvers and plan.json. The plan is ready for discovery_study.py freeze."""
    _outside(work, out)
    public, _ = _study(work)
    code = _checker(public, checker)
    rows = read(methods)
    require(isinstance(rows, list) and rows and all(
        isinstance(row, dict) and isinstance(row.get("solver"), str) and flow.plain_name(row.get("method"))
        for row in rows), "METHODS must be a list with method and solver")
    seed = 1 + secrets.randbelow(2**31) if seed is None else seed
    settings, features, cases = draw(module, public["examples"], code, seed=seed, explore=explore, fresh=fresh,
                                     fresh_large=fresh_large)
    old = [("public-" + str(n), example) for n, example in enumerate(public["examples"], 1)]
    old += [("control-" + str(n), read(Path(path))) for n, path in enumerate(controls, 1)]
    for name, instance in old:
        _measure(instance, settings["DESCRIPTORS"], name)

    require(not out.exists(), f"{out} exists already")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".bank-") as directory:
        report = _write(Path(directory) / "new", public, code, module, methods, rows, settings, features, cases, old,
                        dict(seed=seed, explore=explore, fresh=fresh, fresh_large=fresh_large, min_gain=min_gain,
                             sense=sense))
        discovery_study.plan_check(work, Path(directory) / "new" / "plan.json")
        (Path(directory) / "new").rename(out)
    return report


def _write(out, public, code, module, methods, rows, settings, features, cases, old, options):
    explore, fresh, fresh_large = (options[key] for key in ("explore", "fresh", "fresh_large"))
    out.mkdir(mode=0o700)
    for name in ("cases", "solvers"):
        (out / name).mkdir()
    plan = []
    for name, instance in old:
        (out / "cases" / (name + ".json")).write_bytes(encode(instance))
        plan.append(dict(case=name, parent=name, pair="", variant="control", partition="control", scale="old"))
    for case in cases:
        (out / "cases" / (case["case"] + ".json")).write_bytes(encode(case["instance"]))
        paired = settings["CHANGE"] is not None
        plan.append(dict(case=case["case"], parent=case["parent"], pair=case["parent"] if paired else "",
                         variant=("contrast" if case["contrast"] else "anchor") if paired else "single",
                         partition=case["partition"], scale=case["scale"]))
    for row in rows:
        shutil.copyfile(methods.resolve().parent / row["solver"], out / "solvers" / (row["method"] + ".py"))
    (out / "checker.py").write_bytes(code)
    shutil.copyfile(module, out / "generator.py")
    targets = [dict(features={key: measured[key] for key in settings["KEEP"]},
                    normalizers={key: abs(measured[key]) or 1 for key in settings["KEEP"]}) for measured in features]
    policy = dict(invariants=[], changes={c["pair"]: settings["CHANGE"] for c in plan if c["pair"]},
                  public_targets=targets, required_scales={p: list(SCALES) for p in ("development", "confirmation")},
                  min_parents={"development": len(SCALES) * explore, "confirmation": fresh + fresh_large},
                  required_regimes=_regimes(settings, features, fresh_large), required_stages={}, excluded_sha256=[])
    (out / "plan.json").write_bytes(encode(dict(
        sense=options["sense"], min_gain=options["min_gain"], checker="checker.py", generator="generator.py",
        rules=settings["DESCRIPTORS"],
        cases=[dict(row, family=public["slug"], path=f"cases/{row['case']}.json") for row in plan],
        methods=[dict(row, solver=f"solvers/{row['method']}.py") for row in rows], policy=policy)))
    report = _report(settings, features, cases, options["seed"])
    (out / "bank.json").write_bytes(encode(report))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subs = parser.add_subparsers(dest="action", required=True)
    sub = subs.add_parser("request")
    sub.add_argument("study", type=Path)
    sub.add_argument("folder", type=Path)
    sub.add_argument("--checker", type=Path)
    sub = subs.add_parser("check")
    sub.add_argument("folder", type=Path)
    sub.add_argument("module", type=Path)
    sub = subs.add_parser("build")
    sub.add_argument("study", type=Path)
    sub.add_argument("module", type=Path)
    sub.add_argument("out", type=Path)
    sub.add_argument("--methods", type=Path, required=True, help="JSON list, as in the study plan")
    sub.add_argument("--checker", type=Path)
    sub.add_argument("--control", type=Path, action="append", default=[], help="an old test case, repeatable")
    sub.add_argument("--seed", type=int, help="reproduce earlier draws; random by default")
    sub.add_argument("--explore", type=int, default=1, help="development draws per scale")
    sub.add_argument("--fresh", type=int, default=FRESH, help="medium confirmation draws")
    sub.add_argument("--fresh-large", type=int, default=FRESH_LARGE, help="large confirmation draws")
    sub.add_argument("--min-gain", type=float, default=0.01)
    sub.add_argument("--sense", choices=("minimize", "maximize"), required=True)
    args = parser.parse_args()
    try:
        if args.action == "request":
            result = request(args.study, args.folder, args.checker)
        elif args.action == "check":
            result = check(args.folder, args.module)
        else:
            result = build(args.study, args.module, args.out, args.methods, seed=args.seed, explore=args.explore,
                           fresh=args.fresh, fresh_large=args.fresh_large, controls=args.control,
                           checker=args.checker, min_gain=args.min_gain, sense=args.sense)
        sys.stdout.buffer.write(encode(result))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        parser.exit(1, f"test cases refused: {error}\n")


if __name__ == "__main__":
    main()
