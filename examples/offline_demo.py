"""A private-workdir example using only synthetic capacity allocation data."""

import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "framework"))
from edit_diagnosis import diagnose_edits


def replay(case, selected):
    # Each job uses scarce internal capacity or is outsourced at a fixed cost.
    weights, prices, limit = case
    if len(selected) != len(weights) or any(x not in (0, 1) for x in selected):
        raise ValueError("invalid assignment")
    if sum(w for w, x in zip(weights, selected) if x) > limit:
        return None
    return sum(p for p, x in zip(prices, selected) if not x)


def reference(case):
    weights, prices, limit = case
    states = {0: (0, ())}
    for weight, price in zip(weights, prices):
        nxt = {}
        for used, (cost, plan) in states.items():
            for use in (0, 1):
                key = used + weight * use
                new = (cost + price * (1 - use), plan + (use,))
                if key <= limit and (key not in nxt or new < nxt[key]):
                    nxt[key] = new
        states = nxt
    return min(states.values())


def inspect(case):
    remaining = case[2]
    regular = []
    for w in case[0]:
        regular.append(int(w <= remaining))
        remaining -= w * regular[-1]
    cost, winner = reference(case)
    values = [replay(case, y) for y in product((0, 1), repeat=len(regular))]
    if cost != min(v for v in values if v is not None) or replay(case, winner) != cost:
        raise ValueError("reference and independent enumeration disagree")
    changes = [f"job_{i}" for i, (a, b) in enumerate(zip(regular, winner)) if a != b]

    def evaluate(subset):
        plan = [winner[i] if f"job_{i}" in subset else v for i, v in enumerate(regular)]
        return replay(case, plan)

    return diagnose_edits(changes, evaluate, max_evaluations=256) if changes else None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path)
    root = ap.parse_args().output
    root.mkdir(exist_ok=False)
    cases = []
    reports = {}
    for seed in range(48):
        rng = Random(seed)
        case = ([rng.randint(1, 5) for _ in range(8)],
                [rng.randint(1, 25) for _ in range(8)], 6 if seed % 2 else 12)
        data = json.dumps(case, separators=(",", ":")).encode()
        key = sha256(data).hexdigest()
        (root / f"{key}.json").write_bytes(data)
        cases.append(dict(family="tight" if seed % 2 else "loose", input_sha256=key))
        reports[key] = inspect(case)
    # Placeholder campaign identity for a planner demonstration only.
    bank = dict(campaign_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), cases=cases)
    (root / "bank.json").write_text(json.dumps(bank, indent=2) + "\n")
    (root / "reports.json").write_text(json.dumps(reports, indent=2) + "\n")
    example = inspect(([2, 2, 3, 1], [4, 5, 11, 1], 4))
    print(json.dumps({k: v for k, v in example.items() if k != "subsets"}, indent=2))


if __name__ == "__main__":
    main()
