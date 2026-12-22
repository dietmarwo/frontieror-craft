"""Small public inventory example. The exact action is enumerable without a solver."""
from random import Random
from time import monotonic


def identity():
    return {"model": "one-period-inventory-v1", "baseline": "round down mean",
            "alternative": "enumerate all order quantities"}


def generate(family, parent, theta):
    if family != "inventory":
        raise ValueError(family)
    rng = Random(parent)
    capacity = 1 + round(14 * theta[0])
    penalty = 1 + round(8 * theta[1])
    spread = 1 + round(11 * theta[2])
    demand = [rng.randrange(spread + 1) for _ in range(12)]
    return dict(capacity=capacity, penalty=penalty, demand=demand), [
        capacity / 15, sum(demand) / 144, penalty / 9]


def evaluate(case, directory, lane, limit, batch):
    demand = case["demand"]
    cap = case["capacity"]

    def cost(order):
        if not 0 <= order <= cap:
            raise ValueError("outside capacity")
        return sum(max(0, order - d) + case["penalty"] * max(0, d - order) for d in demand)

    def checked(order, start):
        value = cost(order)
        return dict(cost=value, order=order, valid=True, clean=True,
                    wall=monotonic()-start, stages=["scored"])

    begin = monotonic()
    base = checked(min(cap, sum(demand) // len(demand)), begin)
    begin = monotonic()
    trial = checked(min(range(cap + 1), key=cost), begin)
    return dict(base=base, trial=trial, response=[abs(base["order"]-trial["order"]) / cap])


def config(arm):
    return dict(arm=arm, dimension=3, structural_dim=3, response_dim=1,
                families=["inventory"] * 8, parents={"inventory": 1774},
                seed=4481, cells=12, batches=6, sense="minimize", limit=1,
                stages={"base": ["scored"], "trial": ["scored"]})


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
    from instance_search import run
    from instance_evidence import verify, ranking

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--arm", default="Gen-A", choices=("Gen-A", "Gen-D", "Gen-F"))
    args = parser.parse_args()
    here = Path(__file__).resolve()
    run(config(args.arm), here, args.output)
    _, _, elites = verify(args.output, here)
    print(json.dumps(ranking(elites), indent=2))
