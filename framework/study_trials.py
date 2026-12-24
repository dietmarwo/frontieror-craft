"""Measure case descriptors and run frozen offline jobs using the existing race worker."""
import json
from pathlib import Path
import statistics
import tempfile

from discovery import digest, encode, require, strict_object
from discovery_gate import _finite_number
from discovery_replay import _file, _verdict


def _values(obj, path):
    require(isinstance(path, list), "feature path must be an array")
    nodes = [obj]
    for key in path:
        out = []
        for node in nodes:
            if key == "*" and isinstance(node, list):
                out.extend(node)
            elif isinstance(key, str) and isinstance(node, dict) and key in node:
                out.append(node[key])
            elif type(key) is int and isinstance(node, list) and 0 <= key < len(node):
                out.append(node[key])
            else:
                raise ValueError(f"missing feature path component {key!r}")
        nodes = out
    require(nodes, "empty feature selection")
    return nodes


def measure(obj, rules):
    """Measure numeric fields, array summaries and aligned or shifted dependence."""
    require(isinstance(obj, dict) and isinstance(rules, dict) and rules, "missing instance or features")
    features = {}
    for name, rule in rules.items():
        kind = rule["measure"]
        paired = kind in ("correlation", "lag_share")
        require(set(rule) == ({"path", "measure", "other"} if paired else {"path", "measure"}),
                "unknown feature fields")
        values = _values(obj, rule["path"])
        if kind == "length":
            require(len(values) == 1 and isinstance(values[0], (list, dict)), "length needs a container")
            value = len(values[0])
        else:
            require(all(map(_finite_number, values)), "expected finite numeric observations")
            if paired:
                other = _values(obj, rule["other"])
                require(len(values) == len(other) >= 2 and all(map(_finite_number, other)),
                        "invalid paired feature series")
                if kind == "correlation":
                    value = statistics.correlation(values, other)
                else:
                    value = sum(a == b for a, b in zip(values, other[1:])) / (len(values) - 1)
            elif kind in ("sum", "mean"):
                value = sum(values) if kind == "sum" else statistics.mean(values)
            else:
                require(kind == "value" and len(values) == 1, "invalid scalar feature")
                value = values[0]
        require(_finite_number(value), "nonfinite feature")
        features[name] = value
    return features


def snapshot(path, reserved, stage=None, *, blocked=()):
    """Read development sources only. A second pass stages exactly the bytes just measured."""
    path = Path(path).resolve()
    spec = json.loads(path.read_bytes(), object_pairs_hook=strict_object)
    require(set(spec) == {"sense", "checker", "rules", "cases", "methods", "policy", "min_gain"},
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
    return {k: spec[k] for k in ("sense", "rules", "policy", "min_gain")} | dict(
        checker_sha256=digest(checker), cases=cases, methods=methods, reserved=sorted(reserved))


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


def execute(slug, path, design, job_mib):
    import race_workers

    with tempfile.TemporaryDirectory(prefix="study-") as directory:
        stage = Path(directory)
        require(encode(snapshot(path, design["reserved"], stage)) == encode(design), "design drift")
        for i, j, key in schedule(design):
            method = design["methods"][j]
            limit, cpus = method["limit"], method["cpus"]
            task = dict(slug=slug, limit=limit, solver=str(stage / f"s{j}.py"),
                        instance=str(stage / f"i{i}.json"), checker=str(stage / "checker.py"),
                        study_seed=key["seed"], study_budget=method["budget"])
            _check_sources(task, design, i, j)
            [(_, result)] = race_workers.run_jobs(
                [task], threads=cpus, cpus_per_job=cpus, job_mib=job_mib,
                single_search_thread=cpus == 1)
            _check_sources(task, design, i, j)
            require(not race_workers.not_started(result), "study worker could not start")
            stages = []
            transient = None
            for line in result.get("solver_log", "").splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    phase = event.get("study_stage")
                    if isinstance(phase, str) and phase.strip() and phase not in stages:
                        stages.append(phase)
                    value = event.get("study_candidate")
                    if _finite_number(value):
                        best = min if design["sense"] == "minimize" else max
                        transient = value if transient is None else best(value, transient)
            verdict = _verdict(result, limit)
            if result.get("elapsed_s") is None:
                verdict["wall"] = None
            yield key | verdict | dict(stages=stages, transient=transient)
