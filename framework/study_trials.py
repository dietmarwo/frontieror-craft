"""Measure case descriptors and run frozen offline jobs using the existing race worker."""
from itertools import islice
import json
import math
import os
from pathlib import Path
import statistics
import tempfile

from discovery import digest, encode, require, strict_object
from discovery_gate import _finite_number
from discovery_replay import _file, _finished, _verdict


def _natural(key):
    """Order object keys such as "2" and "10" as numbers, so that two maps by ID stay aligned."""
    return (0, int(key), key) if key.isascii() and key.isdigit() else (1, 0, key)


def _total(values):
    """The sum of the same numbers in another order is the same number."""
    return sum(values) if all(type(v) is int for v in values) else math.fsum(values)


def _values(obj, path):
    require(isinstance(path, list), "feature path must be an array")
    nodes = [obj]
    for key in path:
        out = []
        for node in nodes:
            if key == "*" and isinstance(node, list):
                out.extend(node)
            elif key == "*" and isinstance(node, dict):
                out.extend(node[name] for name in sorted(node, key=_natural))
            elif key == "+" and isinstance(node, (list, dict)):
                members = list(node.values() if isinstance(node, dict) else node)
                require(all(map(_finite_number, members)), "only numbers can be added up")
                out.append(_total(members))
            elif isinstance(key, str) and isinstance(node, dict) and key in node:
                out.append(node[key])
            elif type(key) is int and isinstance(node, list) and 0 <= key < len(node):
                out.append(node[key])
            else:
                raise ValueError(f"missing feature path component {key!r}")
        nodes = out
    require(nodes, "empty feature selection")
    return nodes


def _feature(obj, rule, depth=0):
    require(isinstance(rule, dict) and depth < 4, "invalid or too deeply nested feature")
    kind = rule.get("measure")
    if kind == "quotient":
        require(set(rule) == {"measure", "over", "under"} and all(
            isinstance(rule[side], list) and rule[side] for side in ("over", "under")), "unknown feature fields")
        over, under = (math.prod(_feature(obj, part, depth + 1) for part in rule[side]) for side in ("over", "under"))
        require(under != 0, "quotient needs a nonzero divisor")
        return over / under
    paired = kind in ("correlation", "lag_share", "ratio")
    require(set(rule) == ({"path", "measure", "other"} if paired else {"path", "measure"}), "unknown feature fields")
    values = _values(obj, rule["path"])
    if kind == "length":
        require(len(values) == 1 and isinstance(values[0], (list, dict)), "length needs a container")
        return len(values[0])
    require(all(map(_finite_number, values)), "expected finite numeric observations")
    if paired:
        other = _values(obj, rule["other"])
        require(all(map(_finite_number, other)) and (kind == "ratio" or len(values) == len(other) >= 2),
                "invalid paired feature series")
        if kind == "ratio":
            require(_total(other) != 0, "ratio needs a nonzero divisor")
            return _total(values) / _total(other)
        if kind == "correlation":
            return statistics.correlation(values, other)
        return sum(a == b for a, b in zip(values, other[1:])) / (len(values) - 1)
    if kind == "sum":
        return _total(values)
    if kind == "mean":
        return statistics.mean(values)
    if kind == "max":
        return max(values)
    if kind == "cv":
        require(statistics.mean(values) != 0, "variation needs a nonzero mean")
        return statistics.pstdev(values) / abs(statistics.mean(values))
    require(kind == "value" and len(values) == 1, "invalid scalar feature")
    return values[0]


def measure(obj, rules):
    """Measure numeric fields, summaries, load quotients and aligned or shifted dependence."""
    require(isinstance(obj, dict) and isinstance(rules, dict) and rules, "missing instance or features")
    features = {name: _feature(obj, rule) for name, rule in rules.items()}
    require(all(map(_finite_number, features.values())), "nonfinite feature")
    return features


def snapshot(path, reserved, stage=None, *, blocked=()):
    """Read development sources only. A second pass stages exactly the bytes just measured."""
    path = Path(path).resolve()
    spec = json.loads(path.read_bytes(), object_pairs_hook=strict_object)
    require(set(spec) - {"generator"} == {"sense", "checker", "rules", "cases", "methods", "policy", "min_gain"},
            "unexpected study design fields")
    require(isinstance(spec["policy"], dict) and isinstance(spec["policy"].get("excluded_sha256"), list),
            "missing reserved digest list")
    excluded = set(spec["policy"]["excluded_sha256"]) | set(reserved)

    def capture(name, label):
        source = _file(name, label, path.parent)
        require(source not in blocked, "protected bank path")
        raw = source.read_bytes()
        if stage is not None:
            (stage / label).write_bytes(raw)
        return raw

    checker = capture(spec["checker"], "checker.py")
    compile(checker, "checker.py", "exec")
    cases = []
    for i, case in enumerate(spec["cases"]):
        require(set(case) == {"case", "family", "parent", "pair", "variant", "partition", "scale", "path"},
                "unexpected case fields")
        raw = capture(case["path"], f"i{i}.json")
        require(digest(raw) not in excluded, "reserved study input")
        obj = json.loads(raw, object_pairs_hook=strict_object)
        content = digest(encode(obj))
        require(content not in excluded, "reserved study input content")
        cases.append({k: v for k, v in case.items() if k != "path"} |
                     dict(input_sha256=digest(raw), content_sha256=content,
                          features=measure(obj, spec["rules"])))
    methods = []
    for i, method in enumerate(spec["methods"]):
        require(set(method) == {"method", "seeds", "budget", "limit", "cpus", "solver"},
                "unexpected study method fields")
        raw = capture(method["solver"], f"s{i}.py")
        compile(raw, f"s{i}.py", "exec")
        methods.append({k: v for k, v in method.items() if k != "solver"} |
                       {"solver_sha256": digest(raw)})
    generator = digest(capture(spec["generator"], "generator.py")) if "generator" in spec else None
    return {k: spec[k] for k in ("sense", "rules", "policy", "min_gain")} | dict(
        checker_sha256=digest(checker), cases=cases, methods=methods, reserved=sorted(reserved),
        generator_sha256=generator)


def schedule(design):
    """Alternate method order across inputs without changing each method's seed order."""
    for i, case in enumerate(design["cases"]):
        methods = list(enumerate(design["methods"]))
        for j, method in (methods[::-1] if i % 2 else methods):
            for seed in method["seeds"]:
                yield i, j, dict(case=case["case"], method=method["method"], seed=seed)


def _check_sources(task, design, i, j):
    for name, expected in (("solver", design["methods"][j]["solver_sha256"]),
                           ("instance", design["cases"][i]["input_sha256"]),
                           ("checker", design["checker_sha256"])):
        path = Path(task[name])
        require(not path.is_symlink() and digest(path.read_bytes()) == expected, "changed staged " + name)


def stage_name(value):
    """A solver reports plain stage names. The study itself awards "checked"."""
    return isinstance(value, str) and bool(value.strip()) and "/" not in value and value != "checked"


def _telemetry(log, sense):
    """Reported stages and the best transient value. Anything else in the log is ignored."""
    stages, values = [], []
    for line in log.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict):
            if stage_name(event.get("study_stage")) and event["study_stage"] not in stages:
                stages.append(event["study_stage"])
            if _finite_number(event.get("study_candidate")):
                values.append(event["study_candidate"])
    return stages, (min if sense == "minimize" else max)(values, default=None)


def execute(slug, path, design, job_mib, *, skip=0):
    """Run the schedule in order, without the first skip starts."""
    needed, available = max(method["cpus"] for method in design["methods"]), len(os.sched_getaffinity(0))
    require(needed <= available, f"a method needs {needed} CPUs, only {available} available")
    with tempfile.TemporaryDirectory(prefix="study-") as directory:
        stage = Path(directory)
        require(encode(snapshot(path, design["reserved"], stage)) == encode(design), "design drift")
        for i, j, key in islice(schedule(design), skip, None):
            method = design["methods"][j]
            limit, cpus = method["limit"], method["cpus"]
            task = dict(slug=slug, limit=limit, solver=str(stage / f"s{j}.py"),
                        instance=str(stage / f"i{i}.json"), checker=str(stage / "checker.py"),
                        study_seed=key["seed"], study_budget=method["budget"])
            _check_sources(task, design, i, j)
            # A start that the machine refuses is repeated after a pause, then the run stops with the reason.
            [(_, result)] = _finished([task], dict(threads=cpus, cpus_per_job=cpus, job_mib=job_mib,
                                                   single_search_thread=cpus == 1))
            _check_sources(task, design, i, j)
            stages, transient = _telemetry(result.get("solver_log", ""), design["sense"])
            verdict = _verdict(result, limit)
            if result.get("elapsed_s") is None:
                verdict["wall"] = None
            yield key | verdict | dict(stages=stages, transient=transient)
