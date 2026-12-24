"""Run three fixture reviewers and real, checked interval-scheduling trials on Linux."""
import argparse
import json
from pathlib import Path
import sys

import discovery_demo
from race_demo import BASELINE, CHECKER, STRONG, solver_source
from discovery import encode
import discovery_study as study


STATEMENT = "Choose nonoverlapping orders on one machine to maximize total revenue."


def reply(role):
    if role == "benchmark":
        return dict(finding="The example contains a lucrative long job.", proposals=[dict(
            id="vary-pay", correlation="Duration and reward move together.",
            size_regime="Keep an old control and test longer lists of short jobs.",
            constraint_interaction="A long job displaces every shorter job.",
            comparison="Change only the revenue of the longest job.")])
    if role == "algorithm":
        return dict(finding="Sort by completion time and use an interval DP.", proposals=[dict(
            id="schedule-dp", method="Compute compatible predecessors and optimize each prefix.",
            rationale="Choosing one long job can block a higher total from short jobs.",
            falsification="Repeat with a uniquely profitable long job.")])
    return dict(finding="Vary rewards and check the returned schedule.", proposals=[
        dict(id="check-" + key, target=key, concern=concern, check=check)
        for key, concern, check in (
            ("reference", "Weak heuristic", "Compare with interval DP."),
            ("distribution", "Constant job count", "Use a fresh count and a new draw."),
            ("scores", "Incorrect sum", "Recompute accepted revenue."),
            ("timing", "Output at the deadline", "Time through exit."),
            ("bounds", "Relaxation too loose", "Enumerate a short instance."),
        )])


def fixtures(root, slug="widget", statement=STATEMENT):
    root.mkdir(parents=True, exist_ok=True)
    public = {"orders": [[0, 3, 10], [0, 1, 2], [1, 2, 4], [2, 3, 3]]}
    brief = dict(public=dict(slug=slug, statement=statement, examples=[public]),
                 audit={"assumption": "Chronological greedy selection looks sufficient."})
    command = [sys.executable, "-B", str(Path(__file__).resolve()), "--review"]
    for name, value in (("brief", brief), ("commands", command)):
        (root / f"{name}.json").write_bytes(encode(value))
    return brief, command


def design(root, *, sense="maximize", base=None, checker=None):
    if base is None:
        base = solver_source(BASELINE)
    (root / "base.py").write_text(base)
    (root / "checker.py").write_text(CHECKER if checker is None else checker)
    code = solver_source(STRONG, "import sys\nfrom bisect import bisect_right\n")
    code = code.replace("    sequence =", '    print(\'{"study_stage":"dp"}\', file=sys.stderr)\n    sequence =')
    (root / "dp.py").write_text(code)
    cases = []
    for split, n, reward in (("control", 2, 12), ("development", 5, 23), ("confirmation", 7, 37)):
        short = [[i, i + 1, 2 + i] for i in range(n)]
        for label, amount in ([("control", reward)] if split == "control"
                              else [("anchor", reward), ("contrast", 3)]):
            case = split + "-" + label
            orders = [[0, n, amount], *short]
            (root / (case + ".json")).write_bytes(encode(dict(orders=orders)))
            cases.append(dict(case=case, family="interval", parent=f"draw-{n}",
                              pair="" if split == "control" else split, partition=split, variant=label,
                              scale="small" if split == "control" else "large", path=case + ".json"))
    splits = ("development", "confirmation")
    policy = dict(invariants=["count"], changes={s: "reward" for s in splits},
                  public_targets=[dict(features=dict(count=4, reward=10),
                                       normalizers=dict(count=4, reward=10))],
                  required_scales={s: ["large"] for s in splits}, min_parents={s: 1 for s in splits},
                  required_regimes=[dict(name="low-reward", partition="confirmation", scale="large",
                                         feature="reward", min=0, max=4, min_parents=1, stages=["dp/dp"])],
                  required_stages={s: ["dp/checked"] for s in splits}, excluded_sha256=[])
    methods = [dict(method=name, seeds=[1], cpus=1, limit=5, budget=5, solver=name + ".py")
               for name in ("base", "dp")]
    plan = dict(sense=sense, min_gain=0.03, checker="checker.py", cases=cases, policy=policy,
                methods=methods, rules=dict(count=dict(path=["orders"], measure="length"),
                                            reward=dict(path=["orders", 0, 2], measure="value")))
    path = root / "plan.json"
    path.write_bytes(encode(plan))
    return path


def run(root, campaign=False):
    data, work = root / "study-inputs", root / "study"
    brief, command = fixtures(data)
    study.prepare(work, brief)
    study.collect(work, commands=command)
    plan = design(data)
    study.freeze(work, plan)
    result = study.finish(work, path=plan)
    if not result["ready"]:
        raise RuntimeError(result["issues"])
    if campaign:
        result["campaign"] = discovery_demo.run_demo(root, study=result["independent_discovery"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?")
    parser.add_argument("--review", action="store_true")
    parser.add_argument("--campaign", action="store_true")
    args = parser.parse_args()
    if args.review:
        output = reply(json.load(sys.stdin)["role"])
    elif args.root:
        output = run(args.root.resolve(), args.campaign)
    else:
        parser.error("supply a fresh output directory")
    sys.stdout.buffer.write(encode(output))
