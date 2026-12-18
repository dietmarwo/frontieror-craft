"""Audit advice in offline candidate messages for the twelve Increment 7 tickets.

Run with Python 3.12. The synthetic statements exercise model classification,
portfolio selection and request assembly. No solver or hosted adapter runs.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from auto_scheduling_guides import STATEMENTS, portfolio
from requests_auto import build
from scheduling_strategies import MIP_PACKAGES
from scheduling_hypotheses import SCHEDULING_PIN


CONTROL_REVISION = "be78dfc97aabd60bd54eb1ed7e6a408740422539"
CONTROL_PATH = "benchmarks/s3_controls/increment7-results.md"
ORTOOLS = ("ortools", "9.15.6755", "CP-SAT")
HIGHS = ("highspy", "1.15.1", "HiGHS")
TICKETS = {
    "baggage": (8.33, ORTOOLS),
    "crew-recovery": (14.27, ORTOOLS),
    "crew-roster": (1.52, ORTOOLS),
    "cyclic-berth": (2.64, ORTOOLS),
    "gantry": (4.64, ORTOOLS),
    "lot-sizing": (10.01, HIGHS),
    "personal-roster": (354.14, ORTOOLS),
    "quay-calls": (2.09, ORTOOLS),
    "robust-appointments": (248.99, HIGHS),
    "shift-roster": (116.14, ORTOOLS),
    "surgery": (1.23, ORTOOLS),
    "vehicle-crew": (6.25, ORTOOLS),
}
SHIFT_STATEMENT = (
    "Build a weekly shift roster for employees with staffing coverage penalties, "
    "forbidden shift successions and individual shift requests."
)
FLOOR = "def floor(instance): return {}"


def synthetic_request(model, external, limits, external_version, stage="candidate"):
    name, _, _ = external
    # Isolate the external-pin gate while preserving the other model dependencies.
    packages = [f"scheduling-craft=={SCHEDULING_PIN}", *(pkg for pkg in MIP_PACKAGES if pkg != name)]
    if external_version is not None:
        packages.append(f"{name}=={external_version}")
    statement = SHIFT_STATEMENT if model == "shift-roster" else STATEMENTS[model][0]
    names = [f"synthetic-{index}.json" for index in range(len(limits))]
    task = dict(statement=statement, objective="minimize", instances=names,
                seconds=max(limits), limits=dict(zip(names, limits)))
    profile, options = portfolio(statement, packages, min(limits))
    # Reconstruct the unversioned pre-PR19 control, before match audits.
    historical = {key: value for key, value in options.items()
                  if key not in {"guide_policy_version", "match_audit"}}
    return build(task, "", [{} for _ in names], profile, historical, packages, {}, {},
                 stage, 1, floor=FLOOR if stage == "candidate" else None)


def message_case(model, external, *args):
    request = synthetic_request(model, external, *args)
    _, _, solver = external
    message = json.loads(request["messages"][1]["content"])
    ranked = [message["portfolio"]["primary"], *message["portfolio"]["alternatives"]]
    guide = next((guide for guide in message.get("api_guides", []) if guide["id"] == model), None)
    guidance = "" if guide is None else guide["guidance"]
    marker = f"{solver} in a second process"
    advice = ""
    if marker in guidance:
        start = guidance.rfind(" For ", 0, guidance.index(marker))
        end_marker = "keep the better checked schedule."
        end = guidance.find(end_marker, guidance.index(marker))
        advice = guidance[start:end + len(end_marker)].strip() if start >= 0 and end >= 0 else guidance
    return dict(stage=message["stage"], scheduling_version=SCHEDULING_PIN,
                external_version=args[1],
                official_limits_s=message["official_limits_s"],
                portfolio_ids=[item["id"] for item in ranked],
                guide_version=guide["version"] if guide else None,
                second_process_advice=advice or None)


def audit():
    tickets = {}
    failures = []
    for model, (gap, external) in TICKETS.items():
        _, pin, _ = external
        cases = {
            "pinned_60": ([60], pin),
            "pinned_10": ([10], pin),
            "mixed_10_60": ([10, 60], pin),
            "external_absent": ([60], None),
            "external_wrong": ([60], "0.0.1"),
            "floor_control": ([60], pin, "floor"),
        }
        results = {label: message_case(model, external, *args) for label, args in cases.items()}
        for label, row in results.items():
            expected_advice = label == "pinned_60" and model != "shift-roster"
            # An absent package can also remove an optional native strategy.
            if label != "external_absent" and model not in row["portfolio_ids"]:
                failures.append(f"{model}/{label}: matching strategy missing")
            if label not in ("external_absent", "floor_control") and row["guide_version"] != row["scheduling_version"]:
                failures.append(f"{model}/{label}: guide missing or wrong version")
            if bool(row["second_process_advice"]) != expected_advice:
                failures.append(f"{model}/{label}: unexpected second-process advice result")
        tickets[model] = dict(native_loss_percent_60s=gap, external_package=external[0],
                              tested_external_pin=pin, cases=results)
    return {
        "control_revision": CONTROL_REVISION,
        "control_path": CONTROL_PATH,
        "scope": "synthetic offline request construction; generated source and runtime not evaluated",
        "pinned_60_advice_count": sum(
            bool(ticket["cases"]["pinned_60"]["second_process_advice"]) for ticket in tickets.values()
        ),
        "tickets": tickets,
        "unexpected_results": failures,
    }


if __name__ == "__main__":
    report = audit()
    print(json.dumps(report, indent=2, sort_keys=True))
    sys.exit(bool(report["unexpected_results"]))
