"""Offline request binding, model context and reply validation."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))

import flow
import guide_policy
from requests_auto import build, parse_reply
from craft_guides import COMPLETED_STOP


TASK = {
    "slug": "fixture",
    "statement": "Maximize the number of selected jobs subject to the capacity.",
    "input_schema": "Input has jobs and capacity.",
    "output_schema": "Output has chosen jobs and objective_value.",
    "output_json_schema": {"type": "object", "required": ["objective_value"]},
    "checker": "checker.py",
    "checker_assets": ["private-path/asset.json"],
    "objective": "maximize",
    "seconds": 10,
    "limits": {"large.json": 20},
    "instances": ["small.json", "large.json"],
    "references": {"small.json": 477_310},
    "private_feedback": {"notes": "private-feedback-fixture"},
    "credentials": "credential-fixture",
}
INSTANCES = [
    {"jobs": [{"cost": 3, "label": "nonpublic-scalar"}], "capacity": 850_351},
    {"jobs": [{"cost": 2, "label": "larger"}, {"cost": 4}], "capacity": 10},
]
CHECKER = "def check(instance, answer):\n    return 'independent-checker-fixture'\n"
FLOOR = """# Original line endings and whitespace are part of the answer.
def floor(instance):
    return {"objective_value": 0, "chosen": []}

def improve(instance, start, deadline, publish):
    pass
""".replace("\n", "\r\n")
PROFILE = {"family": "packing", "features": ["integer"], "confidence": "medium",
           "alternatives": [{"family": "knapsack", "score": 2}]}
PORTFOLIO = {"primary": {"id": "construct", "backend": "python", "reason": "Capacity",
                        "method": "Greedy constructor"}, "floor": "Pick cheap jobs",
             "alternatives": [], "risks": ["schema review"]}
CURRENT_PORTFOLIO = PORTFOLIO | {guide_policy.FIELD: guide_policy.CURRENT, "budget": "", "packages": {},
                                 "fallback_reason": "", "match_audit": []}


def request(**changes):
    fields = dict(task=TASK, checker=CHECKER, instances=INSTANCES, profile=PROFILE,
                  portfolio=PORTFOLIO, packages=["numpy"], files={"checker.py": "file hash"},
                  framework={"auto.py": "source hash"}, stage="floor", attempt=1)
    return build(**(fields | changes))


def reject(action, expected):
    try:
        action()
    except ValueError as exc:
        assert expected in str(exc), str(exc)
    else:
        raise AssertionError(f"Expected ValueError containing {expected!r}")


def generation_guidance():
    from classify import classify

    def instruction(**kwargs):
        return json.loads(request(**kwargs)["messages"][1]["content"])["instruction"]

    candidate = {"stage": "candidate", "floor": FLOOR}
    current_floor = instruction(portfolio=CURRENT_PORTFOLIO)
    current_candidate = instruction(portfolio=CURRENT_PORTFOLIO, **candidate)
    for feature, advice in (
        ("resource_provisioning", "If the amount of a renewable resource is a decision"),
        ("submodular_selection", "follow the checker, because it decides the score"),
        ("maritime_inventory_routing", "Check whatever the task limits"),
    ):
        profile = PROFILE | {"features": [feature]}
        for stage_fields in ({}, candidate):
            assert advice in instruction(portfolio=CURRENT_PORTFOLIO, profile=profile, **stage_fields)
            assert advice not in instruction(portfolio=PORTFOLIO, profile=profile, **stage_fields)
            unsure = profile | {"confidence": "low"}
            assert advice not in instruction(portfolio=CURRENT_PORTFOLIO, profile=unsure, **stage_fields)
        assert advice not in current_floor
    assert "a first feasible answer before any expensive optimization" in current_floor
    assert "time left after its model is built" in current_candidate
    # floor keeps searching without an answer, and improve starts from a good plan, not from a trivial floor.
    assert "Start improve from the checked floor" not in current_candidate
    assert "floor's actual wall-clock budget" not in current_floor
    assert "fixed cap such as 3 seconds" in current_candidate
    assert "CP-SAT" not in current_candidate
    pyjobshop = instruction(portfolio=CURRENT_PORTFOLIO, **candidate, packages=["pyjobshop==0.0.9"])
    assert "one search worker" in pyjobshop
    ortools = {"packages": ["ortools==9.15.6755"]}
    cp_sat = instruction(portfolio=CURRENT_PORTFOLIO, **candidate, **ortools)
    assert "one search worker" in cp_sat and "UNKNOWN proves nothing" in cp_sat
    assert "one search worker" not in instruction(portfolio=CURRENT_PORTFOLIO, **ortools)

    def scheduling_case(statement):
        task = TASK | {"statement": statement, "objective": "minimize"}
        return {"task": task, "profile": classify(task, INSTANCES, CHECKER)}

    line_balance = scheduling_case("Assign tasks to a fixed number of stations in an assembly line with ordered "
                             "stations and minimize the largest station idle time.")
    line_floor = instruction(portfolio=CURRENT_PORTFOLIO, **line_balance)
    assert "topological order" in line_floor and "calendar availability" in line_floor
    assert "including empty stations" in line_floor and "upper bound on minimum load" not in line_floor
    line_candidate = instruction(portfolio=CURRENT_PORTFOLIO, **candidate, **line_balance)
    assert "upper bound on minimum load" in line_candidate and "station-count bound" in line_candidate
    assert "upper bound on minimum load" not in current_candidate
    uncertain = scheduling_case("Assign tasks to a fixed number of stations in an assembly line with ordered stations "
                                "and minimize the largest station idle time. Task times are uncertain.")
    uncertain = instruction(portfolio=CURRENT_PORTFOLIO, **candidate, **uncertain)
    assert "topological order" in uncertain and "upper bound on minimum load" not in uncertain
    min_stations = scheduling_case("Assign tasks to ordered stations and minimize the number of stations needed.")
    assert "upper bound on minimum load" not in instruction(portfolio=CURRENT_PORTFOLIO, **candidate, **min_stations)

    serial = scheduling_case("Assign tasks with precedence to a fixed number of workstations arranged in series "
                             "with a fixed cycle time. Minimize worst-case idle time.")
    assert "upper bound on minimum load" in instruction(portfolio=CURRENT_PORTFOLIO, **candidate, **serial)
    # No word list finds every irregular line, so the guide of the line model names its conditions.
    from portfolio import select
    packages = ["scheduling-craft==0.5.0"]
    offered = request(**serial, **candidate, packages=packages, portfolio=select(serial["profile"], packages, 10))
    guides = json.loads(offered["messages"][1]["content"])["api_guides"]
    assert any("one known time that is the same at every station" in guide["guidance"] for guide in guides)
    surgery = scheduling_case("Schedule surgeries for patients in operating rooms with stochastic duration "
                              "scenarios and cancellation recourse.")
    assert "after recourse in every scenario" in instruction(portfolio=CURRENT_PORTFOLIO, **candidate, **surgery)
    assert "after recourse in every scenario" not in line_candidate
    assert "same available time at every station" in line_candidate and "Skip it if" in line_candidate
    # The surgery text needs scenarios and a scheduling label, the line texts need the idle objective.
    calm = surgery | {"profile": surgery["profile"] | {
        "features": [name for name in surgery["profile"]["features"] if name != "scenarios"]}}
    assert "after recourse in every scenario" not in instruction(portfolio=CURRENT_PORTFOLIO, **candidate, **calm)
    other = surgery | {"profile": surgery["profile"] | {"family": "assignment"}}
    assert "after recourse in every scenario" not in instruction(portfolio=CURRENT_PORTFOLIO, **candidate, **other)
    cycle = scheduling_case("Assign tasks with precedence to a fixed number of ordered stations on an assembly line. "
                            "Minimize the cycle time.")
    assert "topological order" not in instruction(portfolio=CURRENT_PORTFOLIO, **cycle)

    for historical in (PORTFOLIO, PORTFOLIO | {"match_audit": []}):
        recorded = instruction(portfolio=historical, **candidate, **line_balance, **ortools)
        assert "a first feasible answer before" not in recorded and "time left after its model" not in recorded
        assert "one search worker" not in recorded and "upper bound on minimum load" not in recorded


def run():
    generation_guidance()
    floor = request()
    token = floor["request_id"]
    assert floor == request()
    assert flow.digest({key: value for key, value in floor.items() if key != "request_id"}) == token
    assert floor["task"] == TASK and floor["task"] is not TASK
    messages = floor["messages"]
    assert [message["role"] for message in messages] == ["system", "user"]
    assert "raw Python source" in messages[0]["content"] and "publish(answer)" in messages[0]["content"]
    assert "remaining_time(extra=0.0)" in messages[0]["content"]
    assert "finish reserve already deducted" in messages[0]["content"]
    content = messages[1]["content"]
    context = json.loads(content)
    assert context["published_checker"] == CHECKER
    assert context["task"]["output_json_schema"] == TASK["output_json_schema"]
    assert context["official_limits_s"] == [10, 20]
    assert context["portfolio"]["primary"] == PORTFOLIO["primary"]
    assert context["classification"] == PROFILE | {"alternatives": [{"family": "knapsack"}]}
    assert context["permitted_packages"] == ["numpy"]
    assert "validate(instance, answer)" in context["validation_instruction"]
    assert context["first_instance_shapes"][0]["fields"]["jobs"]["array_length"] == 1
    assert all(value not in content for value in (
        "477310", "850351", "nonpublic-scalar", "small.json", "private-feedback-fixture",
        "credential-fixture", "private-path/asset.json", "source hash", "file hash",
    ))

    diagnostics = [{"phase": "floor", "instance": "small.json",
                    "error": "/private/path: independent checker rejected output\nraw child secrets"},
                   {"phase": "full", "instance": "large.json",
                    "error": "fixture/large.json/10s/full checker: exit code 2\nTraceback"},
                   {"phase": "source", "error": "Invalid Python source"}]
    retry = request(attempt=2, feedback=diagnostics)
    retry_content = retry["messages"][1]["content"]
    assert json.loads(retry_content)["previous_failures"] == [
        {"error": "independent checker rejected output", "phase": "floor", "instance_number": 1},
        {"error": "Independent checker exit code 2", "phase": "full", "instance_number": 2},
        {"error": "Invalid Python source", "phase": "source"},
    ]
    assert all(secret not in retry_content for secret in ("raw child secrets", "Traceback", "/private/path"))
    sanitized_change = [diagnostics[0] | {"error": diagnostics[0]["error"] + " more text"}, *diagnostics[1:]]
    assert retry["messages"] == request(attempt=2, feedback=sanitized_change)["messages"]
    assert retry["request_id"] != request(attempt=2, feedback=sanitized_change)["request_id"]

    reject(lambda: request(stage="candidate"), "accepted floor")
    candidate = request(stage="candidate", floor=FLOOR)
    candidate_context = json.loads(candidate["messages"][1]["content"])
    assert candidate_context["previous_floor_source"] == FLOOR
    assert "immediately before expensive setup and every solver call" in candidate_context["instruction"]
    assert "warm start, changed neighborhood, restart" in candidate_context["instruction"]
    assert "Never idle to fill the budget" in candidate_context["instruction"]
    # The note on HiGHS concerns improvement requests which may use it, directly or through SciPy.
    for packages, stage, expected in ((["numpy"], "candidate", 0), (["highspy==1.15.1"], "candidate", 1),
                                      (["numpy", "scipy"], "candidate", 1), (["highspy==1.15.1"], "floor", 0)):
        text = request(stage=stage, packages=packages, portfolio=CURRENT_PORTFOLIO,
                       **({"floor": FLOOR} if stage == "candidate" else {}))["messages"][1]["content"]
        for part in ("time limit does not bound presolve", "with presolve switched off, or in a child started with subprocess"):
            assert text.count(part) == expected, (packages, stage)
    historical = request(stage="candidate", floor=FLOOR, packages=["highspy==1.15.1"])
    assert "does not bound presolve" not in historical["messages"][1]["content"]
    assert candidate["request_id"] != request(stage="candidate", floor=FLOOR + "\n")["request_id"]
    assert request(packages=["numpy", "scipy"]) == request(packages=["scipy", "numpy"])
    for change in (
        {"checker": CHECKER + "# changed\n"},
        {"instances": [INSTANCES[0] | {"capacity": 9}, INSTANCES[1]]},
        {"task": TASK | {"references": {"small.json": 0}}},
        {"files": {"checker.py": "different hash"}},
        {"framework": {"auto.py": "changed implementation"}},
        {"packages": []},
    ):
        assert request(**change)["request_id"] != token, change

    reply = {"request_id": token, "model": "fixture-model", "source": FLOOR}
    assert parse_reply(floor, reply) == ("fixture-model", FLOOR)
    # Even an unconditional exception in the source is never executed by validation.
    assert parse_reply(floor, reply | {"source": "raise RuntimeError()\r\n" + FLOOR})[0] == "fixture-model"
    allowed = "import numpy as np\n" + FLOOR
    assert parse_reply(floor, reply | {"source": allowed})[1] == allowed
    reject(lambda: parse_reply(floor, reply | {"source": "import scipy\n" + FLOOR}), "Undeclared")
    reject(lambda: parse_reply(candidate, reply), "Stale response")
    reject(lambda: parse_reply(floor | {"attempt": 2}, reply), "Modified request")
    for invalid in ([reply], {"request_id": token}, reply | {"extra": 1}):
        reject(lambda: parse_reply(floor, invalid), "Expected a reply object")
    for bad_model in (None, " ", "fixture\nmodel"):
        reject(lambda: parse_reply(floor, reply | {"model": bad_model}), "printable label")
    for source, error in (
        (3, "Python text"),
        ("", "Python text"),
        ("```python\n" + FLOOR + "```", "Invalid Python"),
        ("return 0\n" + FLOOR, "Invalid Python"),
        (FLOOR.replace("def floor(", "async def floor("), "top-level synchronous floor"),
        (FLOOR + "\ndef floor(instance):\n    pass\n", "top-level synchronous floor"),
        (FLOOR.replace("instance, start,", "instance, start=0,"), "Invalid Python"),
        (FLOOR.replace("deadline, publish", "deadline, *publish"), "Expected improve("),
        (FLOOR.replace("def floor(instance)", "def floor(foo)"), "Expected floor("),
        (FLOOR.split("def improve")[0], "top-level synchronous improve"),
    ):
        reject(lambda: parse_reply(floor, reply | {"source": source}), error)


def test_api_guides():
    pins = ["lp-ip-craft==0.37.0", "vrp-craft==0.4.0", "scheduling-craft==0.1.0a4"]
    selected = PORTFOLIO | {"alternatives": [
        {"id": "divisible-delivery-pickup", "backend": "vrp-craft"},
        {"id": "parallel-load", "backend": "scheduling-craft"},
        {"id": "quadratic-selection", "backend": "lp-ip-craft"},
        {"id": "binary-assignment", "backend": "vrp-craft"},
    ]}
    settings = dict(packages=pins, portfolio=selected, stage="candidate", floor=FLOOR)

    def context(**changes):
        return json.loads(request(**(settings | changes))["messages"][1]["content"])

    assert "def missing_native_mip" in context()["native_mip_probe"]
    assert "native_mip_probe" not in context(stage="floor", floor=None)
    assert "native_mip_probe" not in context(packages=["vrp-craft==0.4.0"])
    guides = context()["api_guides"]
    assert [(guide["id"], guide["backend"], guide["version"]) for guide in guides] == [
        ("divisible-delivery-pickup", "vrp-craft", "0.4.0"),
        ("parallel-load", "scheduling-craft", "0.1.0a4"),
        ("quadratic-selection", "lp-ip-craft", "0.37.0"),
    ]
    for guide in guides:
        assert "independently recompute" in guide["guidance"]
        assert "monotonic" in guide["guidance"]
    assert "vrp_craft.vrpddp.solve" in guides[0]["guidance"]
    assert "parallel.LoadBalance" in guides[1]["guidance"]
    assert "unordered pair once" in guides[2]["guidance"]
    assert context(attempt=2, packages=list(reversed(pins)))["api_guides"] == guides
    assert "api_guides" not in context(stage="floor", floor=None)
    # A portfolio recorded before the current guide policy gets no first-submission checks.
    assert "first_submission_checks" not in context(stage="candidate", floor=FLOOR)
    assert "first_submission_checks" not in context(stage="candidate", floor=FLOOR)["instruction"]
    assert "api_guides" not in context(packages=["vrp-craft==0.4.1", "scheduling-craft"])

    # Newer exact pins keep the same guides and add what their release introduced.
    newer = ["lp-ip-craft==0.37.0", "vrp-craft==0.5.0", "scheduling-craft==0.1.0"]
    current = context(packages=newer)["api_guides"]
    assert [(guide["id"], guide["version"]) for guide in current] == [
        ("divisible-delivery-pickup", "0.5.0"), ("parallel-load", "0.1.0"),
        ("quadratic-selection", "0.37.0"),
    ]
    for old, new in zip(guides[:2], current[:2]):
        assert old["guidance"] != new["guidance"]
        assert new["guidance"].endswith(old["guidance"][-200:])
    assert "strategy='dual'" in current[0]["guidance"] and "strategy=" not in guides[0]["guidance"]
    assert "stop_reason" in current[1]["guidance"] and "stop_reason" not in guides[1]["guidance"]
    assert current[2] == guides[2]
    # Release 0.6.0 of vrp-craft adds only opt-in calls: its guide equals the 0.5.0 guide.
    latest = context(packages=["lp-ip-craft==0.37.0", "vrp-craft==0.6.0", "scheduling-craft==0.1.0"])["api_guides"]
    assert [(guide["id"], guide["version"]) for guide in latest] == [
        ("divisible-delivery-pickup", "0.6.0"), ("parallel-load", "0.1.0"),
        ("quadratic-selection", "0.37.0"),
    ]
    assert [guide["guidance"] for guide in latest] == [guide["guidance"] for guide in current]
    assert "api_guides" not in context(packages=["vrp-craft==0.5.1", "scheduling-craft==0.1.2"])
    assert "api_guides" not in context(packages=["vrp-craft==0.6.3", "scheduling-craft==0.2.1"])
    # Release 0.6.1 of vrp-craft changes speed and proof handling only: its guide equals 0.6.0's.
    speed = context(packages=["lp-ip-craft==0.37.0", "vrp-craft==0.6.1", "scheduling-craft==0.1.0"])["api_guides"]
    assert [(guide["id"], guide["version"]) for guide in speed] == [
        ("divisible-delivery-pickup", "0.6.1"), ("parallel-load", "0.1.0"),
        ("quadratic-selection", "0.37.0"),
    ]
    assert [guide["guidance"] for guide in speed] == [guide["guidance"] for guide in latest]
    # Release 0.6.2 makes the iterated local search faster with identical answers at fixed work.
    faster = context(packages=["lp-ip-craft==0.37.0", "vrp-craft==0.6.2", "scheduling-craft==0.1.0"])["api_guides"]
    assert [(guide["id"], guide["version"]) for guide in faster] == [
        ("divisible-delivery-pickup", "0.6.2"), ("parallel-load", "0.1.0"),
        ("quadratic-selection", "0.37.0"),
    ]
    assert [guide["guidance"] for guide in faster] == [guide["guidance"] for guide in speed]
    # Release 0.7.0 adds only the opt-in fixed_route module: its guides equal 0.6.2's.
    routed = context(packages=["lp-ip-craft==0.37.0", "vrp-craft==0.7.0", "scheduling-craft==0.1.0"])["api_guides"]
    assert [(guide["id"], guide["version"]) for guide in routed] == [
        ("divisible-delivery-pickup", "0.7.0"), ("parallel-load", "0.1.0"),
        ("quadratic-selection", "0.37.0"),
    ]
    assert [guide["guidance"] for guide in routed] == [guide["guidance"] for guide in faster]
    assert "api_guides" not in context(packages=["vrp-craft==0.7.1", "scheduling-craft==0.3.0"])
    assert "api_guides" not in context(packages=["vrp-craft==0.6.3", "scheduling-craft==0.4.1"])
    # LP-IP-craft 0.39.0 keeps the 0.38.0 text and appends the note on its new stop reason.
    lp_old = context(packages=["lp-ip-craft==0.38.0"])["api_guides"]
    lp_new = context(packages=["lp-ip-craft==0.39.0"])["api_guides"]
    assert [guide["id"] for guide in lp_old] == [guide["id"] for guide in lp_new] == ["quadratic-selection"]
    assert lp_old[0]["guidance"] == guides[2]["guidance"]
    assert "'completed'" in lp_new[0]["guidance"] and "'completed'" not in lp_old[0]["guidance"]
    assert lp_new[0]["guidance"].replace(COMPLETED_STOP, "") == lp_old[0]["guidance"]
    assert "api_guides" not in context(packages=["lp-ip-craft==0.39.1"])
    # LP-IP-craft 0.41.0 has the solver of 0.39.0, so its guide reads as with 0.39.0. 0.40.0 is not accepted.
    lp_latest = context(packages=["lp-ip-craft==0.41.0"])["api_guides"]
    assert [(guide["id"], guide["version"]) for guide in lp_latest] == [("quadratic-selection", "0.41.0")]
    assert lp_latest[0]["guidance"] == lp_new[0]["guidance"]
    assert "native_mip_probe" in context(packages=["lp-ip-craft==0.41.0"])
    for skipped in ("0.40.0", "0.41.1", "0.42.1", "0.43.0", "0.44.1"):
        assert "api_guides" not in context(packages=["lp-ip-craft==" + skipped])
    # LP-IP-craft 0.42.0 changes only the opt-in perishable modules, so its guide reads as with 0.41.0.
    lp_042 = context(packages=["lp-ip-craft==0.42.0"])
    assert [(guide["id"], guide["version"]) for guide in lp_042["api_guides"]] == [("quadratic-selection", "0.42.0")]
    assert lp_042["api_guides"][0]["guidance"] == lp_latest[0]["guidance"]
    assert "native_mip_probe" in lp_042
    # LP-IP-craft 0.44.0 adds opt-in inventory functions only, so its guide reads as with 0.42.0.
    lp_044 = context(packages=["lp-ip-craft==0.44.0"])
    assert [(guide["id"], guide["version"]) for guide in lp_044["api_guides"]] == [("quadratic-selection", "0.44.0")]
    assert lp_044["api_guides"][0]["guidance"] == lp_042["api_guides"][0]["guidance"]
    assert "native_mip_probe" in lp_044
    time_only = context(packages=["scheduling-craft==0.1.1"])["api_guides"][0]
    assert "max_moves=None" in time_only["guidance"] and "max_moves=work" not in time_only["guidance"]
    assert "max_moves=None" not in current[1]["guidance"]
    # scheduling-craft 0.2.0 keeps the time-only call of 0.1.1. This model has no native search.
    searches = context(packages=["scheduling-craft==0.2.0"])["api_guides"][0]
    assert (searches["id"], searches["version"]) == (time_only["id"], "0.2.0")
    assert searches["guidance"] == time_only["guidance"]
    # scheduling-craft 0.4.0 keeps the call of 0.2.0 for this model as well.
    later = context(packages=["scheduling-craft==0.4.0"])["api_guides"][0]
    assert (later["id"], later["version"], later["guidance"]) == (time_only["id"], "0.4.0", time_only["guidance"])
    # scheduling-craft 0.5.0 changes only the opt-in shuttle modules: its guides read as with 0.4.0.
    newest = context(packages=["scheduling-craft==0.5.0"])["api_guides"][0]
    assert (newest["id"], newest["version"], newest["guidance"]) == (time_only["id"], "0.5.0", time_only["guidance"])
    for skipped in ("0.3.0", "0.4.1", "0.5.1"):
        assert "api_guides" not in context(packages=["scheduling-craft==" + skipped])
    assert "api_guides" not in context(portfolio=PORTFOLIO)


def test_structured_helpers():
    import inspect
    import re
    from classify import classify
    import portfolio
    from portfolio import HELPER_ADVICE, HELPER_NOTES, SHUTTLE_HELPER_USAGE, select
    from structured_candidate import structured_candidate

    inventory = ("Plan contingent order plans for a pharmacy over a branching demand tree. Medicines are "
                 "perishable with remaining shelf life tracked in age buckets; sell oldest units first (FEFO). "
                 "Supplier fixed charges apply once per order day and vendors give discounts for large orders. "
                 "Procurement uses regular orders with lead times and limited express days. Minimize total cost.")
    shuttle = ("Passengers arrive at the station in batches when trains come in. A fleet of identical shuttles "
               "dispatches trips from a catalogue of routes; each route has a fixed duration and the vehicle is "
               "available again after it returns. Choose departure times, routes and how many passengers board "
               "each trip. Minimize weighted waiting time plus ride time.")
    names = re.compile(r"lp_ip_craft\.perishable|scheduling_craft\.shuttle|vrp_craft\.fixed_route|structured_candidate")

    def helper_request(statement, packages, stage="candidate", seconds=60):
        task = dict(statement=statement, objective="minimize", instances=["a.json"], seconds=seconds)
        problem = classify(task, [{}], CHECKER)
        plan = select(problem, packages, seconds)
        floor = FLOOR if stage == "candidate" else None
        return build(task, CHECKER, [{}], problem, plan, packages, {}, {}, stage, 1, floor=floor)

    def helper_context(*args, **kwargs):
        return json.loads(helper_request(*args, **kwargs)["messages"][1]["content"])

    advertised = (
        (inventory, ["ortools==9.15.6755", "lp-ip-craft==0.41.0"], "perishable_scenario_tree",
         ["lp_ip_craft.perishable.solve"]),
        # The pure-Python inventory helper needs no OR-Tools.
        (inventory, ["lp-ip-craft==0.41.0"], "perishable_scenario_tree", ["lp_ip_craft.perishable.solve"]),
        (shuttle, ["ortools==9.15.6755", "scheduling-craft==0.4.0", "vrp-craft==0.7.0"], "fixed_route_shuttle",
         ["scheduling_craft.shuttle.solve", "vrp_craft.fixed_route.assign"]),
        (shuttle, ["scheduling-craft==0.4.0", "vrp-craft==0.7.0"], "fixed_route_shuttle",
         ["vrp_craft.fixed_route.assign"]),
        (shuttle, ["ortools==9.15.6755", "scheduling-craft==0.4.0"], "fixed_route_shuttle",
         ["scheduling_craft.shuttle.solve"]),
    )
    # lp-ip-craft 0.42.0 and scheduling-craft 0.5.0 ship the same entry points with a start argument.
    newer = (
        (inventory, ["lp-ip-craft==0.42.0", "highspy==1.15.1", "numpy"], "perishable_scenario_tree",
         ["lp_ip_craft.perishable.solve"]),
        (inventory, ["lp-ip-craft==0.42.0", "highspy"], "perishable_scenario_tree", ["lp_ip_craft.perishable.solve"]),
        (inventory, ["lp-ip-craft==0.42.0"], "perishable_scenario_tree", ["lp_ip_craft.perishable.solve"]),
        (inventory, ["ortools==9.15.6755", "lp-ip-craft==0.42.0", "highspy==1.15.1"], "perishable_scenario_tree",
         ["lp_ip_craft.perishable.solve"]),
        (inventory, ["pyjobshop==0.0.9", "lp-ip-craft==0.42.0", "highspy==1.15.1"], "perishable_scenario_tree",
         ["lp_ip_craft.perishable.solve"]),
        (shuttle, ["ortools==9.15.6755", "scheduling-craft==0.5.0", "vrp-craft==0.7.0"], "fixed_route_shuttle",
         ["scheduling_craft.shuttle.solve", "vrp_craft.fixed_route.assign"]),
        (shuttle, ["scheduling-craft==0.5.0", "vrp-craft==0.7.0"], "fixed_route_shuttle",
         ["vrp_craft.fixed_route.assign"]),
        (shuttle, ["ortools==9.15.6755", "scheduling-craft==0.5.0"], "fixed_route_shuttle",
         ["scheduling_craft.shuttle.solve"]),
    )
    # lp-ip-craft 0.44.0 is described as 0.42.0.
    newer += tuple((statement, [pin.replace("==0.42.0", "==0.44.0") for pin in packages], feature, helpers)
                   for statement, packages, feature, helpers in newer if statement is inventory)
    source = inspect.getsource(structured_candidate)
    for statement, packages, feature, helpers in advertised + newer:
        declared = portfolio.package_declarations(packages)
        for seconds in (10, 60, 300):
            data = helper_context(statement, packages, seconds=seconds)
            assert data["structured_candidate_source"] == source
            block = data["structured_helpers"]
            assert block["feature"] == feature
            assert block["helpers"] == [portfolio.helper_note(name, declared) for name in helpers]
            assert block["advice"] == portfolio.helper_advice(helpers, declared)
            if (statement, packages, feature, helpers) in advertised:
                # The notes and advice for the earlier pins keep their bytes.
                assert block["helpers"] == [HELPER_NOTES[name] for name in helpers]
                assert block["advice"] == HELPER_ADVICE + ("" if feature == "perishable_scenario_tree"
                                                           else " " + SHUTTLE_HELPER_USAGE)
            assert "main line" in block["advice"] and "your own incumbent" in block["advice"]
            assert ("Name only 'vrp-craft'" in block["advice"]) == (feature == "fixed_route_shuttle")
            assert "paste the self-contained structured_candidate_source" in data["instruction"]
            # Bounded additions: the adapter source plus a few lines per helper.
            assert all(len(note) <= 2500 for note in block["helpers"])
            assert len(json.dumps(block)) + len(source) <= 12000
        assert "structured_helpers" not in helper_context(statement, packages, stage="floor")
        # Current candidate requests carry the four first-submission checks; floor requests do not.
        candidate, floor = helper_context(statement, packages), helper_context(statement, packages, stage="floor")
        checks = candidate["first_submission_checks"]
        assert len(checks) == 4 and all(isinstance(text, str) and text.endswith(".") for text in checks), checks
        assert "Apply first_submission_checks." in candidate["instruction"]
        assert "Call only public library functions documented for the exact declared package version." in candidate["instruction"]
        assert "Never name highspy together with ortools or pyjobshop in one module" in candidate["instruction"]
        assert "first_submission_checks" not in floor and "first_submission_checks" not in floor["instruction"]
        # The pasted adapter names no package import, so it passes the reply's dependency check.
        reply_request = helper_request(statement, packages)
        pasted = data["structured_candidate_source"] + "\n\n" + FLOOR
        assert parse_reply(reply_request, {"request_id": reply_request["request_id"], "model": "m",
                                           "source": pasted})[1] == pasted
    for note, facts in ((HELPER_NOTES["lp_ip_craft.perishable.solve"], ("1.5% worse", "no bound", "ValueError")),
                        (HELPER_NOTES["scheduling_craft.shuttle.solve"], ("17% worse", "None", "OR-Tools")),
                        (HELPER_NOTES["vrp_craft.fixed_route.assign"], ("post-pass", "2.7%", "never made"))):
        for fact in facts:
            assert fact in note, fact
    # The 0.42.0 inventory note depends on the declared backends: the LP start needs HiGHS without OR-Tools.
    note = portfolio.helper_note
    solve = "lp_ip_craft.perishable.solve"
    with_lp = note(solve, {"lp-ip-craft": "0.42.0", "highspy": "1.15.1", "numpy": None})
    for fact in ("starting_plan", "never returns a costlier plan", "lp_start", "build_stages(instance)",
                 "60 s or more", "at most 10 s", "23%", "always pass the stage model", "valid but weak",
                 "stopping rule", "OR-Tools or PyJobShop", "outer deadline", "library authors measured",
                 "24 unseen generated trees at 60 s", "7.78%", "{regular, express}", "objective_value key"):
        assert fact.lower() in with_lp.lower(), fact
    # The described call builds the stage model itself: build_stages raises for a zero item volume,
    # which the instance fields allow, so the fallback covers only a missing HiGHS and no better plan.
    assert "the build fails" not in with_lp and "build_stages raises ValueError" in with_lp
    assert "zero item volume" in with_lp
    assert with_lp.startswith(portfolio.PERISHABLE_START_NOTE)
    for declared, reason in (({"lp-ip-craft": "0.42.0"}, portfolio.PERISHABLE_NO_HIGHS),
                             ({"lp-ip-craft": "0.42.0", "numpy": None}, portfolio.PERISHABLE_NO_HIGHS),
                             ({"lp-ip-craft": "0.42.0", "highspy": None, "ortools": "9.15.6755"},
                              portfolio.PERISHABLE_HIGHS_CONFLICT),
                             ({"lp-ip-craft": "v0.42.0", "highspy": "1.16.1", "pyjobshop": "0.0.9"},
                              portfolio.PERISHABLE_HIGHS_CONFLICT)):
        text = note(solve, declared)
        assert text == portfolio.PERISHABLE_START_NOTE + reason, declared
        assert "build_stages" not in text and "7.78%" not in text and "left out" in text
        assert portfolio.helper_advice([solve], declared) == HELPER_ADVICE + " " + portfolio.INVENTORY_START_USAGE
    assert portfolio.helper_advice([solve], {"lp-ip-craft": "0.42.0", "highspy": None}) == (
        HELPER_ADVICE + " " + portfolio.INVENTORY_START_USAGE + portfolio.INVENTORY_LP_USAGE)
    # The 0.44.0 notes differ only in the version, and name none of its opt-in additions.
    for others in ({}, {"highspy": "1.15.1"}, {"highspy": None, "ortools": "9.15.6755"}):
        text = note(solve, {"lp-ip-craft": "v0.44.0", **others})
        older = note(solve, {"lp-ip-craft": "0.42.0", **others})
        assert text.count("0.44.0") == 1 and "0.42.0" not in text
        assert text.replace("0.44.0", "0.42.0") == older
        assert not any(name in text for name in ("evaluate_batch", "perishable_quantity", "perishable_dp"))
        assert portfolio.helper_advice([solve], {"lp-ip-craft": "0.44.0", **others}) == portfolio.helper_advice(
            [solve], {"lp-ip-craft": "0.42.0", **others})
    for declared in ({"lp-ip-craft": "0.41.0"}, {"lp-ip-craft": "0.41.0", "highspy": "1.15.1"}):
        assert note(solve, declared) == HELPER_NOTES[solve]
        assert portfolio.helper_advice([solve], declared) == HELPER_ADVICE
    # The 0.5.0 shuttle note: initial, recovery, None still possible; the flow modules are not advertised.
    dispatch = "scheduling_craft.shuttle.solve"
    shuttle_note = note(dispatch, {"scheduling-craft": "0.5.0", "ortools": "9.15.6755"})
    for fact in ("initial=None", "returned when nothing better is found", "near-saturated",
                 "None remains possible", "must not share a process with the CP-SAT phase", "not advertised"):
        assert fact in shuttle_note, fact
    # 0.5.0 changes the searches for saturated fleets and keeps the library's overrun warning.
    assert "Its searches equal those of 0.4.0" not in shuttle_note and "tens of milliseconds" not in shuttle_note
    assert "a tenth of a second or more late" in shuttle_note
    assert shuttle_note.count("shuttle_flow") == 1 and "hybrid" not in shuttle_note
    assert note(dispatch, {"scheduling-craft": "0.4.0", "ortools": None}) == HELPER_NOTES[dispatch]
    assert portfolio.helper_advice([dispatch], {"scheduling-craft": "0.5.0", "ortools": None}) == (
        HELPER_ADVICE + " " + SHUTTLE_HELPER_USAGE + portfolio.SHUTTLE_START_USAGE)
    assert portfolio.helper_advice(["vrp_craft.fixed_route.assign"], {"scheduling-craft": "0.5.0"}) == (
        HELPER_ADVICE + " " + SHUTTLE_HELPER_USAGE)
    for text in (with_lp, shuttle_note, *(note(dispatch, {"scheduling-craft": v}) for v in ("0.4.0", "0.5.0"))):
        assert "shuttle_hybrid" not in text
    # Every other pin, or a missing pin, leaves the request free of helper names.
    for statement, packages in (
        (inventory, ["ortools==9.15.6755", "lp-ip-craft==0.39.0"]),
        (inventory, ["ortools==9.15.6755", "lp-ip-craft==0.40.0"]),
        (inventory, ["ortools==9.15.6755", "lp-ip-craft"]),
        (shuttle, ["ortools==9.15.6755", "scheduling-craft==0.2.0", "vrp-craft==0.6.2"]),
        (shuttle, ["ortools==9.15.6755", "scheduling-craft==0.3.0", "vrp-craft==0.6.2"]),
        (shuttle, ["ortools==9.15.6755", "scheduling-craft==0.5.1", "vrp-craft==0.6.2"]),
        (inventory, ["highspy==1.15.1", "lp-ip-craft==0.42.1"]),
        (inventory, ["highspy==1.15.1", "lp-ip-craft==0.43.0"]),
        (shuttle, ["ortools==9.15.6755", "scheduling-craft", "vrp-craft"]),
        (shuttle, ["scheduling-craft==0.4.0"]),
        (shuttle, ["ortools==9.15.6755"]),
    ):
        message = helper_request(statement, packages)["messages"][1]["content"]
        assert not names.search(message), (packages, names.findall(message))
    # Helper pins on a task without the two features add nothing either.
    for plain in (["ortools==9.15.6755", "lp-ip-craft==0.41.0", "scheduling-craft==0.4.0", "vrp-craft==0.7.0"],
                  ["ortools==9.15.6755", "lp-ip-craft==0.42.0", "scheduling-craft==0.5.0", "vrp-craft==0.7.0"],
                  ["highspy==1.15.1", "lp-ip-craft==0.42.0"]):
        message = request(packages=plain, stage="candidate", floor=FLOOR)["messages"][1]["content"]
        assert not names.search(message)


if __name__ == "__main__":
    run()
    test_api_guides()
    test_structured_helpers()
    print("auto requests passed")
