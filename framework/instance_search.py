"""Offline-only generation of candidate instance laws. No upload or admission path."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import importlib.util
import json
from math import isfinite
import os
from pathlib import Path
import sys
import time

from discovery_gate import _safety_issues
from instance_arms import Search, descriptor, vector


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


def write(path, value):
    temp = path.with_suffix(".writing")
    temp.write_bytes(encode(value))
    os.replace(temp, path)


def load(path):
    def pairs(items):
        data = dict(items)
        if len(data) != len(items):
            raise ValueError("duplicate key")
        return data
    data = json.loads(path.read_bytes(), object_pairs_hook=pairs)
    encode(data)
    return data


def validate(cfg):
    required = {"arm", "dimension", "structural_dim", "response_dim", "seed", "cells",
                "families", "parents", "batches", "stages", "limit", "sense"}
    if not isinstance(cfg, dict) or set(cfg) - required - {"warm"} or not required <= set(cfg):
        raise ValueError("invalid instance search fields")
    if cfg["arm"] not in ("Gen-A", "Gen-D", "Gen-F") or cfg["sense"] not in ("minimize", "maximize"):
        raise ValueError("unknown arm or sense")
    for name in ("dimension", "structural_dim", "response_dim", "cells", "batches", "limit", "seed"):
        if type(cfg[name]) is not int or cfg[name] < 1:
            raise ValueError(f"invalid {name}")
    if cfg["cells"] > 256:
        raise ValueError("at most 256 niches per family")
    if max(cfg["dimension"], cfg["structural_dim"], cfg["response_dim"]) > 64 or cfg["batches"] > 10_000:
        raise ValueError("at most 64 coordinates per block and 10,000 batches")
    families = cfg["families"]
    if (not isinstance(families, list) or not families or not isinstance(cfg["parents"], dict)
            or any(type(f) is not str or not f.strip() for f in families)
            or set(families) != set(cfg["parents"])):
        raise ValueError("one discovery parent per family")
    if any(type(n) is not int or n < 0 for n in cfg["parents"].values()):
        raise ValueError("invalid parent")
    if len(set(cfg["parents"].values())) != len(cfg["parents"]):
        raise ValueError("parent aliases")
    half = (len(families) + 1) // 2
    if cfg["arm"] != "Gen-A" and set(families[:half]) != set(families[half:]) and len(families) > 1:
        raise ValueError("assign each family to both the MAP-Elites and the DE half of the lanes")
    stages = cfg["stages"]
    if (not isinstance(stages, dict) or set(stages) != {"base", "trial"}
            or any(not isinstance(s, list) or not s or not all(type(k) is str and k for k in s)
                   for s in stages.values())):
        raise ValueError("declare required stages for both programs")
    warm = cfg.get("warm", {})
    if not isinstance(warm, dict) or (warm and cfg["arm"] == "Gen-A"):
        raise ValueError("only QD can be warm started")
    for family, points in warm.items():
        if family not in families or not isinstance(points, list):
            raise ValueError("invalid warm vectors")
        if len(points) > families[:(len(families)+1)//2].count(family):
            raise ValueError("one warm start per MAP-Elites lane")
        for point in points:
            vector(point, cfg["dimension"])


def assess(cfg, result):
    for name in ("base", "trial"):
        run = result[name]
        if (run["valid"] is not True or run["clean"] is not True
                or type(run["wall"]) not in (float, int) or not isfinite(run["wall"])
                or run["wall"] < 0 or type(run["cost"]) not in (int, float)
                or not isfinite(run["cost"]) or _safety_issues(run, cfg["limit"])):
            return {"status": "unsafe", "reason": name}
        if (not isinstance(run["stages"], list)
                or any(type(stage) is not str for stage in run["stages"])):
            raise ValueError("expected stage names")
        missing = sorted(set(cfg["stages"][name]) - set(run["stages"]))
        if missing:
            return {"status": "stage_miss", "reason": name, "missing": missing}
    base, trial = result["base"]["cost"], result["trial"]["cost"]
    sign = 1 if cfg["sense"] == "minimize" else -1
    gain = sign * (base - trial) / max(1, abs(base))
    if not isfinite(gain):
        raise ValueError("invalid gain")
    return {"status": "checked", "gain": gain}


def evaluate(adapter, cfg, directory, row, case):
    start = time.monotonic()
    try:
        result = adapter.evaluate(case, directory, row["lane"], cfg["limit"], row["batch"])
        encode(result)
        decision = assess(cfg, result)
        if decision["status"] == "checked":
            descriptor(dict(structural=row["structural"], response=result.get("response")), cfg)
        row.update(measurement=result, **decision)
        if "response" in result:
            row["response"] = result["response"]
    except Exception as exc:
        row.update(status="error", reason=f"{type(exc).__name__}: {exc}")
    row["elapsed"] = time.monotonic() - start
    return row


def adapter_module(path):
    spec = importlib.util.spec_from_file_location("instance_adapter", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run(cfg, adapter_path, root):
    validate(cfg)
    if root.exists():
        raise FileExistsError(root)
    adapter = adapter_module(adapter_path)
    root.mkdir(parents=True, exist_ok=False)
    manifest = dict(config=cfg, adapter_sha256=sha256(adapter_path.read_bytes()).hexdigest(),
                    context=adapter.identity(), python=sys.version, role="discovery-only",
                    sources={p.name: sha256(p.read_bytes()).hexdigest() for p in
                             [Path(__file__), Path(__file__).with_name("instance_arms.py")]})
    write(root / "manifest.json", manifest)
    begin = time.monotonic()
    search = Search(cfg)
    write(root / "centers.json", search.centers)
    seen, attempts = {}, []
    with ThreadPoolExecutor(max_workers=len(cfg["families"])) as pool:
        for batch in range(cfg["batches"]):
            rows = list(search.proposals(batch))
            jobs = []
            for row in rows:
                name = f"b{batch:04d}-w{row['lane']:03d}"
                row["id"] = name
                folder = root / name
                folder.mkdir()
                try:
                    case, shape = adapter.generate(row["family"], row["parent"], list(row["theta"]))
                    row["structural"] = vector(shape, cfg["structural_dim"])
                    key = row["input_sha256"] = digest(case)
                except Exception as exc:
                    row.update(status="rejected", reason=str(exc))
                    continue
                if key in seen:
                    row.update(status="duplicate", original=seen[key])
                    continue
                # A storage failure is not a generator rejection: let it stop the run.
                write(folder / "input.json", case)
                seen[key] = name
                jobs.append(pool.submit(evaluate, adapter, cfg, folder, row, case))
            for job in jobs:
                job.result()
            search.commit(rows)
            for row in rows:
                write(root / row["id"] / "record.json", row)
            attempts.extend(rows)
            write(root / "checkpoint.json", {"batches": batch+1, "attempts": len(attempts),
                  "elites": [r["id"] for r in search.elites.values()]})
            print(cfg["arm"], batch+1, [r["status"] for r in rows], flush=True)
    elites = [r for _,r in sorted(search.elites.items())]
    summary = dict(arm=cfg["arm"], role="discovery-only", manifest=digest(manifest),
                   attempts=digest(attempts), centers=digest(search.centers),
                   seconds=time.monotonic()-begin, lane_seconds=sum(r.get("elapsed",0) for r in attempts),
                   counts={s: sum(r["status"] == s for r in attempts)
                           for s in sorted({r["status"] for r in attempts})},
                   elites=[{k: row[k] for k in ("id","family","cell","theta","gain","input_sha256")}
                           for row in elites])
    if digest(adapter.identity()) != digest(manifest["context"]):
        raise ValueError("adapter context changed during search")
    if sha256(adapter_path.read_bytes()).hexdigest() != manifest["adapter_sha256"]:
        raise ValueError("adapter changed during search")
    write(root / "archive.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("adapter", type=Path, help="trusted local Python adapter")
    parser.add_argument("output", type=Path, help="new private directory")
    args = parser.parse_args()
    try:
        run(load(args.config), args.adapter.resolve(), args.output.resolve())
    except (ValueError, OSError, RuntimeError, RecursionError) as error:
        parser.exit(1, f"{parser.prog}: error: {error}\n")


if __name__ == "__main__":
    main()
