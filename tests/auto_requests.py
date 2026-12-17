"""Offline request binding, model context and reply validation."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))

import flow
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


def run():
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
    # LP-IP-craft 0.39.0 keeps the 0.38.0 text and appends the note on its new stop reason.
    lp_old = context(packages=["lp-ip-craft==0.38.0"])["api_guides"]
    lp_new = context(packages=["lp-ip-craft==0.39.0"])["api_guides"]
    assert [guide["id"] for guide in lp_old] == [guide["id"] for guide in lp_new] == ["quadratic-selection"]
    assert lp_old[0]["guidance"] == guides[2]["guidance"]
    assert "'completed'" in lp_new[0]["guidance"] and "'completed'" not in lp_old[0]["guidance"]
    assert lp_new[0]["guidance"].replace(COMPLETED_STOP, "") == lp_old[0]["guidance"]
    assert "api_guides" not in context(packages=["lp-ip-craft==0.39.1"])
    time_only = context(packages=["scheduling-craft==0.1.1"])["api_guides"][0]
    assert "max_moves=None" in time_only["guidance"] and "max_moves=work" not in time_only["guidance"]
    assert "max_moves=None" not in current[1]["guidance"]
    # scheduling-craft 0.2.0 keeps the time-only call of 0.1.1. This model has no native search.
    searches = context(packages=["scheduling-craft==0.2.0"])["api_guides"][0]
    assert (searches["id"], searches["version"]) == (time_only["id"], "0.2.0")
    assert searches["guidance"] == time_only["guidance"]
    assert "api_guides" not in context(portfolio=PORTFOLIO)


if __name__ == "__main__":
    run()
    test_api_guides()
    print("auto requests passed")
