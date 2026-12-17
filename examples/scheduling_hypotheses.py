"""Build an offline race ideas mapping from a candidate request and CPU budget."""
import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))
from portfolio import package_declarations
from scheduling_strategies import SECOND_PROCESS, second_process_pins


SCHEDULING_PIN = "0.1.0"


def hypotheses(request, *, workers, runtime_guard=False, historical_control=False):
    """Offer conditional alternatives for compatible scheduling guides."""
    if request["stage"] != "candidate" or workers < 2:
        return {}
    context = json.loads(request["messages"][1]["content"])
    if "worker_policy" in context and not historical_control:
        return {}
    limits = context["official_limits_s"]
    if context["stage"] != "candidate" or not limits or not all(
        type(limit) in (int, float) and math.isfinite(limit) and limit >= 60 for limit in limits
    ):
        return {}
    declared = package_declarations(context["permitted_packages"])
    if declared != package_declarations(request["packages"]):
        raise ValueError("Package declarations differ between request and message")
    if declared.get("scheduling-craft") != SCHEDULING_PIN:
        return {}

    ideas = {}
    for guide in context.get("api_guides", []):
        model = guide["id"]
        if (model not in SECOND_PROCESS or guide["backend"] != "scheduling-craft"
                or guide["version"] != SCHEDULING_PIN):
            continue
        package, _, solver, scope = SECOND_PROCESS[model]
        if declared.get(package) not in second_process_pins(model, SCHEDULING_PIN):
            continue
        ideas[f"{model}-second-process"] = (
            f"For {scope}, try {solver} from {package} in a second process only if the formulation "
            "preserves every constraint, the objective and units. Otherwise keep the existing strategy. "
            "Guard the optional import and check callable APIs. Give each worker one thread and "
            "the same deadline with time reserved for cleanup and validation. Independently "
            "validate decoded answers, publish only checked improvements, and retain the feasible floor."
        )
    if runtime_guard:
        for name in ideas:
            ideas[name] += (
                " In improve(instance, start, deadline, publish), start and deadline are "
                "monotonic timestamps. Never read a solution from start. Call floor(instance) "
                "again if you need its witness. The supervisor executes your source inside "
                "another file. Do not relaunch __file__ or use temporary files. Use an "
                "anonymous pipe for worker results and ensure child cleanup."
                " At runtime, recheck the remaining soft budget before launching the external "
                "worker. Skip it when fewer than 30 seconds remain, including short stress "
                "replays. Use a single native search then. Emit concise stderr diagnostics "
                "for each worker start, skip and checked result, including ties."
            )
    return ideas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path)
    parser.add_argument("--workers", type=int, required=True, help="Available worker slots")
    parser.add_argument("--runtime-guard", action="store_true",
                        help="Request a live budget check and worker diagnostics")
    args = parser.parse_args()
    try:
        request = json.loads(args.request.read_text(encoding="utf-8"))
        ideas = hypotheses(request, workers=args.workers, runtime_guard=args.runtime_guard)
    except (OSError, KeyError, ValueError, TypeError, IndexError) as error:
        parser.error(str(error))
    if not ideas:
        parser.error("No compatible scheduling hypothesis for this request and worker budget")
    print(json.dumps(ideas, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
