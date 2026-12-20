"""Plan independent offline discovery bundles. No remote execution or promotion."""

import argparse
import hashlib
import json
from pathlib import Path
import re


def _keys(obj, names):
    if not isinstance(obj, dict) or set(obj) != set(names.split()):
        raise ValueError(f"expected exactly {names}")


def _positive(value, key):
    if type(value) is not int or value <= 0:
        raise ValueError(f"{key} must be a positive integer")
    return value


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("expected a lowercase SHA-256 digest")
    return value


def _name(value):
    if not isinstance(value, str) or not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,79}", value):
        raise ValueError("use a simple family or method identifier")
    return value


def _hash(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def plan(config, bank):
    """Place each complete case and solver seed on one lane, regular method first."""
    _keys(config, "hosts host_cores host_mib job_cores job_mib max_core_seconds "
                  "max_elapsed_seconds overhead_seconds methods solver_seeds")
    _keys(bank, "campaign_sha256 cases")
    campaign = _digest(bank["campaign_sha256"])
    for k in config.keys() - {"methods", "solver_seeds"}:
        _positive(config[k], k)
    lanes = min(config["host_cores"] // config["job_cores"],
                config["host_mib"] // config["job_mib"])
    if not lanes:
        raise ValueError("one job exceeds usable host resources")
    methods = config["methods"]
    if not isinstance(methods, list) or len(methods) < 2:
        raise ValueError("supply the regular method and at least one alternative")
    for m in methods:
        _keys(m, "name seconds")
        _name(m["name"])
        _positive(m["seconds"], "seconds")
    if methods[0]["name"] != "regular" or len({m["name"] for m in methods}) != len(methods):
        raise ValueError("regular must come first and method names must be unique")
    seeds = config["solver_seeds"]
    if (not isinstance(seeds, list) or not seeds or
            any(type(s) is not int or s < 0 for s in seeds) or len(set(seeds)) != len(seeds)):
        raise ValueError("expected unique nonnegative integer solver seeds")
    cases = bank["cases"]
    if not isinstance(cases, list) or not cases:
        raise ValueError("missing development cases")
    seen = set()
    for case in cases:
        _keys(case, "family input_sha256")
        _name(case["family"])
        digest = _digest(case["input_sha256"])
        if digest in seen:
            raise ValueError("duplicate input content")
        seen.add(digest)

    count = len(cases) * len(seeds)
    slots = lanes * config["hosts"]
    waves = (count + slots - 1) // slots
    seconds = sum(m["seconds"] + config["overhead_seconds"] for m in methods)
    core_seconds = seconds * count * config["job_cores"]
    elapsed = seconds * waves
    if core_seconds > config["max_core_seconds"] or elapsed > config["max_elapsed_seconds"]:
        raise ValueError("campaign exceeds planned core or elapsed budget")
    if count > 1_000_000:
        raise ValueError("partition this manifest into smaller banks")
    # No host, lane, row index or pool size in the ID. Resharding preserves identity.
    spec = _hash([campaign, methods, config["job_cores"], config["job_mib"]])
    bundles = []
    for seed in sorted(seeds):
        for case in sorted(cases, key=lambda c: c["input_sha256"]):
            wave, slot = divmod(len(bundles), slots)
            bundles.append(dict(case, solver_seed=seed,
                                id=_hash([spec, case["input_sha256"], seed]),
                                host=slot % config["hosts"], lane=slot // config["hosts"],
                                wave=wave))
    return dict(schema=1, purpose="offline_development", campaign_sha256=campaign,
                config=config, lanes_per_host=lanes, parallel_capacity=slots,
                waves=waves, scheduled_core_seconds=core_seconds,
                planned_elapsed_seconds=elapsed, calls=count * len(methods),
                bundles=bundles)


def _load(path):
    def unique(pairs):
        if len({k for k, _ in pairs}) != len(pairs):
            raise ValueError(f"duplicate JSON key in {path}")
        return dict(pairs)
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("bank", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    manifest = plan(_load(args.config), _load(args.bank))
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(manifest, out, indent=2, sort_keys=True)
        out.write("\n")
    print(json.dumps({k: v for k, v in manifest.items() if k not in {"bundles", "config"}}))


if __name__ == "__main__":
    main()
