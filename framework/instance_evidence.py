"""Audit an offline archive and generate a new, pinned failure panel from an elite."""
import argparse
from hashlib import sha256
from pathlib import Path
from statistics import median

from discovery_replay import commitment
from instance_arms import Search, vector
from instance_search import adapter_module, assess, digest, encode, load, validate, write


STATUSES = {"checked", "unsafe", "stage_miss", "error", "duplicate", "rejected"}


def _registry(value):
    _require(isinstance(value, dict) and set(value) == {"parents", "hashes"}
             and isinstance(value["parents"], list) and isinstance(value["hashes"], list)
             and all(type(p) is int and p >= 0 for p in value["parents"])
             and all(type(h) is str and len(h) == 64 and set(h) <= set("0123456789abcdef")
                     for h in value["hashes"]), "reserved registry")
    return value


def _require(condition, label):
    if not condition:
        raise ValueError(f"inconsistent discovery evidence: {label}")


def verify(root, adapter_path, *, same_environment=True):
    """Reconstruct proposals, decisions and cells without a new optimization run.

    The adapter identity must equal the recorded one. With ``same_environment=False`` only the
    recorded ``sources`` hashes must match, so an archive can be checked on another machine.
    """
    try:
        return _verify(Path(root), Path(adapter_path), same_environment)
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"inconsistent discovery evidence: malformed record ({error!r})") from error


def _verify(root, adapter_path, same_environment):
    archive = load(root / "archive.json")
    manifest = load(root / "manifest.json")
    cfg = manifest["config"]
    validate(cfg)
    _require(archive["manifest"] == digest(manifest), "manifest")
    _require(archive["arm"] == cfg["arm"], "arm")
    _require(sha256(adapter_path.read_bytes()).hexdigest() == manifest["adapter_sha256"], "adapter")
    adapter = adapter_module(adapter_path.resolve())
    identity = adapter.identity()
    context = manifest["context"]
    if same_environment:
        _require(digest(identity) == digest(context), "adapter identity")
    else:
        _require(isinstance(context, dict) and isinstance(identity, dict)
                 and identity.get("sources") == context.get("sources"), "adapter dependencies")
    _require(isinstance(archive.get("seconds"), (int, float)) and 0 <= archive["seconds"] < float("inf"),
             "elapsed seconds")
    search = Search(cfg)
    _require(load(root / "centers.json") == search.centers
             and archive["centers"] == digest(search.centers), "niches")
    attempts, seen = [], {}
    for batch in range(cfg["batches"]):
        rows = []
        for expected in search.proposals(batch):
            key = f"b{batch:04d}-w{expected['lane']:03d}"
            directory = root / key
            row = load(directory / "record.json")
            _require(row["id"] == key and all(row[k] == v for k, v in expected.items()), key)
            _require(row["status"] in STATUSES, "status")
            if row["status"] == "rejected":
                try:
                    case, shape = adapter.generate(row["family"], row["parent"], list(row["theta"]))
                    vector(shape, cfg["structural_dim"])
                    digest(case)
                except Exception:
                    pass
                else:
                    _require(False, "rejected proposal generates")
            else:
                case, shape = adapter.generate(row["family"], row["parent"], list(row["theta"]))
                _require(vector(shape, cfg["structural_dim"]) == row["structural"], "shape")
                signature = digest(case)
                _require(signature == row["input_sha256"], "generator")
                if signature in seen:
                    _require(row["status"] == "duplicate" and row["original"] == seen[signature],
                             "duplicate")
                else:
                    seen[signature] = key
                    _require((directory / "input.json").read_bytes() == encode(case), "input bytes")
                    if row["status"] == "error":
                        _require("measurement" not in row and "response" not in row, "error record")
                    else:
                        measurement = row["measurement"]
                        decision = assess(cfg, measurement)
                        _require(all(row[k] == v for k, v in decision.items()), "stage or score")
                        _require(row.get("response") == measurement.get("response"), "response")
            if row["status"] != "checked":
                _require("gain" not in row and "cell" not in row, "ineligible score")
            rows.append(row)
        before = digest(rows)
        search.commit(rows)
        _require(digest(rows) == before, "cell assignment")
        attempts.extend(rows)
    _require(digest(attempts) == archive["attempts"], "attempt ledger")
    _require(sum(row.get("elapsed", 0) for row in attempts) == archive["lane_seconds"],
             "lane accounting")
    _require(archive["counts"] == {s: sum(r["status"] == s for r in attempts)
             for s in {r["status"] for r in attempts}}, "counts")
    elites = [{k: row[k] for k in ("id", "family", "cell", "theta", "gain", "input_sha256")}
              for _, row in sorted(search.elites.items())]
    _require(elites == archive["elites"], "elite ledger")
    return cfg, attempts, elites


def ranking(elites):
    """At most one discovery winner per parent. Ties use proposal order."""
    seen, selected = set(), []
    for elite in sorted(elites, key=lambda e: (-e["gain"], e["id"])):
        if elite["family"] not in seen:
            selected.append(elite)
            seen.add(elite["family"])
    return selected


def warm_config(root, adapter_path, target, *, same_environment=True):
    """Reuse parameters only, with one seed per available MAP-Elites lane."""
    cfg, _, elites = verify(root, adapter_path, same_environment=same_environment)
    validate(target)
    if target["arm"] == "Gen-A" or target.get("warm") or cfg["dimension"] != target["dimension"]:
        raise ValueError("need a compatible, unseeded QD configuration")
    if set(target["parents"].values()) & set(cfg["parents"].values()):
        raise ValueError("use new parent draws when restarting")
    warm = {}
    lanes = target["families"][:(len(target["families"]) + 1) // 2]
    for elite in sorted(elites, key=lambda e: (-e["gain"], e["id"])):
        family = elite["family"]
        if lanes.count(family) > len(warm.get(family, [])):
            warm.setdefault(family, []).append(elite["theta"])
    if not warm:
        raise ValueError("no compatible elites")
    result = target | {"warm": warm}
    validate(result)
    return result


def freeze(root, adapter_path, output, checker, parents, limit, repeats=2, rank=1,
           reserved_parents=(), reserved_hashes=(), *, same_environment=True):
    """Create new inputs, not evidence of success. Each parent gets a separate case."""
    cfg, rows, elites = verify(root, adapter_path, same_environment=same_environment)
    choices = ranking(elites)
    if type(rank) is not int or not 1 <= rank <= len(choices):
        raise ValueError("unavailable nomination")
    if (type(limit) is not int or limit <= 0 or type(repeats) is not int or repeats < 2
            or not parents or any(type(p) is not int or p < 0 for p in parents)
            or len(set(parents)) != len(parents)):
        raise ValueError("invalid confirmation design")
    _registry(dict(parents=list(reserved_parents), hashes=list(reserved_hashes)))
    forbidden = set(cfg["parents"].values()) | set(reserved_parents)
    if forbidden.intersection(parents):
        raise ValueError("parent already used or reserved")
    blocked = {r.get("input_sha256") for r in rows} | set(reserved_hashes)
    adapter = adapter_module(adapter_path.resolve())
    choice = choices[rank-1]
    inputs, panel, lineage = {}, [], {}
    for index, parent in enumerate(parents):
        name = f"case{index:04d}"
        data, _ = adapter.generate(choice["family"], parent, list(choice["theta"]))
        sha = digest(data)
        if sha in blocked:
            raise ValueError("confirmation input overlaps another input")
        blocked.add(sha)
        inputs[name] = data
        lineage[name] = dict(parent=parent, input_sha256=sha)
        for rep in range(repeats):
            panel.append(dict(case=name, family=choice["family"], seed=rep, limit=limit,
                              path=f"{name}/input.json", input_sha256=sha, split="failure"))
    checker_bytes = checker.read_bytes()
    output.mkdir(parents=True, exist_ok=False)
    (output / "checker.py").write_bytes(checker_bytes)
    for name, case in inputs.items():
        (output / name).mkdir()
        write(output / name / "input.json", case)
    bank = output / "bank.json"
    write(bank, {"checker": "checker.py", "panels": {"failure:1": panel}})
    receipt = dict(pins=commitment(bank), lineage=lineage, nomination=choice,
                   archive=digest(load(root / "archive.json")), role="unmeasured")
    write(output / "freeze.json", receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("adapter", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--freeze", type=Path)
    mode.add_argument("--warm-config", type=Path, help="print a newly seeded QD configuration")
    parser.add_argument("--checker", type=Path)
    parser.add_argument("--parent", type=int, action="append")
    parser.add_argument("--limit", type=int, default=60)
    parser.add_argument("--rank", type=int, default=1)
    parser.add_argument("--reserved", type=Path, help="JSON with parents and hashes to exclude")
    parser.add_argument("--other-environment", action="store_true",
                        help="verify on another machine: only the adapter's source hashes must match")
    args = parser.parse_args()
    try:
        result = command(args, parser)
    except (ValueError, OSError, RuntimeError, RecursionError) as error:
        parser.exit(1, f"{parser.prog}: error: {error}\n")
    print(encode(result).decode().strip())


def command(args, parser):
    same = not args.other_environment
    if args.warm_config:
        result = warm_config(args.archive, args.adapter, load(args.warm_config), same_environment=same)
    elif args.freeze:
        if not args.checker or not args.parent:
            parser.error("--freeze requires --checker and at least one --parent")
        reserved = _registry(load(args.reserved)) if args.reserved else {"parents": [], "hashes": []}
        result = freeze(args.archive, args.adapter, args.freeze, args.checker, args.parent,
                        args.limit, rank=args.rank, reserved_parents=reserved["parents"],
                        reserved_hashes=reserved["hashes"], same_environment=same)
    else:
        cfg, rows, elites = verify(args.archive, args.adapter, same_environment=same)
        gains = [r["gain"] for r in rows if r["status"] == "checked"]
        result = dict(arm=cfg["arm"], attempts=len(rows), eligible=len(gains), occupied=len(elites),
                      median=median(gains) if gains else None, nominations=ranking(elites))
    return result


if __name__ == "__main__":
    main()
