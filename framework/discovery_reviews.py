"""Prepare, run, and rank independent reviews in a solver discovery round."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
import json
import math
import re
import subprocess


ROLES = ("problem", "formulation", "external", "native", "runtime", "validation", "skeptic")
_BLIND_ROLES = frozenset(("problem", "formulation"))
_BRIEFS = {
    "problem": (
        "Read the public problem on its own. Identify the exact objective, feasibility conditions, "
        "edge cases, and exploitable optimization structure. Propose concrete solver directions."
    ),
    "formulation": (
        "Develop independent mathematical formulations and decompositions from the public problem. "
        "Explain how the proposed formulations preserve feasibility and the objective."
    ),
    "external": (
        "Compare suitable external solver families or published algorithms with the incumbent. "
        "Name the relevant capabilities and the assumptions to check before testing a proposal."
    ),
    "native": (
        "Look for native search operators, construction heuristics, or hybrid approaches. "
        "Identify where they should improve the incumbent and how to test that expectation."
    ),
    "runtime": (
        "Analyze startup, memory, and runtime costs. Propose changes or experiments that could "
        "improve the quality reached within the available budget."
    ),
    "validation": (
        "Identify the independent feasibility, objective, and regression checks needed to "
        "evaluate solver changes. Include cases likely to separate the proposed approaches."
    ),
    "skeptic": (
        "Challenge the incumbent and the prior conclusions. Look for confounders, failure cases, "
        "and inexpensive experiments that can disprove the strongest claims."
    ),
}
_SLUG = r"[a-z0-9]+(?:[-_][a-z0-9]+)*"
_RATINGS = ("impact", "confidence", "effort")
_REVIEW_FIELDS = ("finding", "ideas")
_IDEA_FIELDS = ("id", "proposal", *_RATINGS)
_RESPONSE_SCHEMA = {
    "type": "object",
    "required": list(_REVIEW_FIELDS),
    "additionalProperties": False,
    "properties": {
        "finding": {"type": "string", "minLength": 1},
        "ideas": {
            "type": "array",
            "items": {
                "type": "object",
                "required": list(_IDEA_FIELDS),
                "additionalProperties": False,
                "properties": {
                    "id": {"type": "string", "pattern": f"^{_SLUG}$"},
                    "proposal": {"type": "string", "minLength": 1},
                    **{key: {"type": "integer", "minimum": 1, "maximum": 5}
                       for key in _RATINGS},
                },
            },
        },
    },
}


def _encode(value, label):
    try:
        return json.dumps(value, allow_nan=False, ensure_ascii=True)
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError(f"{label} must be JSON-serializable") from error


def packets(problem, incumbent, history, round_no):
    """Build seven separate prompts. Supply only public-safe data in problem."""
    if type(round_no) is not int or round_no < 1:
        raise ValueError("round_no must be a positive integer")
    if not isinstance(problem, dict) or not isinstance(incumbent, dict):
        raise ValueError("problem and incumbent must be objects")
    if not isinstance(history, list) or any(not isinstance(report, dict) for report in history):
        raise ValueError("history must be an array of report objects")

    public = _encode(problem, "problem")
    context = _encode({"incumbent": incumbent, "history": history}, "incumbent and history")
    schema = _encode(_RESPONSE_SCHEMA, "response schema")
    result = {}
    for role in ROLES:
        blind = role in _BLIND_ROLES
        packet = {
            "role": role,
            "round": round_no,
            "blind": blind,
            "brief": _BRIEFS[role] + (
                " Return one JSON object matching response_schema. Each idea should be testable."
                " Rate impact, confidence, and effort from 1 (lowest) to 5 (highest)."
                " Return an empty ideas array if you have no proposal."
            ),
            "problem": json.loads(public),
            "response_schema": json.loads(schema),
        }
        if not blind:
            packet.update(json.loads(context))
        result[role] = packet
    return result


def _require_roles(records, label):
    if not isinstance(records, dict) or records.keys() != set(ROLES):
        raise ValueError(f"{label} must contain exactly these roles: {', '.join(ROLES)}")


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _validate_review(role, report):
    if not isinstance(report, dict) or report.keys() != set(_REVIEW_FIELDS):
        raise ValueError(f"{role}: review must contain finding and ideas")
    if not _nonempty(report["finding"]) or not isinstance(report["ideas"], list):
        raise ValueError(f"{role}: finding must be nonempty text and ideas must be an array")
    for index, idea in enumerate(report["ideas"], start=1):
        label = f"{role}: idea {index}"
        if not isinstance(idea, dict) or idea.keys() != set(_IDEA_FIELDS):
            raise ValueError(f"{label} must contain id, proposal, impact, confidence, and effort")
        if not isinstance(idea["id"], str) or not re.fullmatch(_SLUG, idea["id"]):
            raise ValueError(f"{label} id must be a lowercase slug")
        if not _nonempty(idea["proposal"]):
            raise ValueError(f"{label} proposal must be nonempty text")
        for key in _RATINGS:
            if type(idea[key]) is not int or not 1 <= idea[key] <= 5:
                raise ValueError(f"{label} {key} must be an integer between 1 and 5")


def rank(reviews):
    """Rank unique ideas by mean impact × confidence / effort across endorsing roles.

    Break score ties by number of endorsers, then by ascending idea ID. Repeated IDs
    must use the same proposal, and each role contributes at most one set of ratings.
    """
    _require_roles(reviews, "reviews")
    proposals = {}
    ratings = {}
    for role in ROLES:
        review = reviews[role]
        _validate_review(role, review)
        for idea in review["ideas"]:
            idea_id, proposal = idea["id"], idea["proposal"].strip()
            if proposals.setdefault(idea_id, proposal) != proposal:
                raise ValueError(f"conflicting proposals for idea {idea_id!r}")
            scores = ratings.setdefault(idea_id, {})
            score = tuple(idea[key] for key in _RATINGS)
            if scores.setdefault(role, score) != score:
                raise ValueError(f"{role}: conflicting ratings for idea {idea_id!r}")

    averages = {
        idea_id: sum(Fraction(impact * confidence, effort)
                     for impact, confidence, effort in scores.values()) / len(scores)
        for idea_id, scores in ratings.items()
    }
    ids = sorted(proposals, key=lambda idea_id: (-averages[idea_id], -len(ratings[idea_id]), idea_id))
    return [
        {"id": idea_id, "proposal": proposals[idea_id], "roles": list(ratings[idea_id]),
         "score": float(averages[idea_id])}
        for idea_id in ids
    ]


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON object keys")
    return obj


def _run_review(role, payload, command, timeout):
    try:
        run = subprocess.run(command, input=payload, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{role}: reviewer exceeded its {timeout:g}s timeout") from None
    except (OSError, ValueError) as error:
        raise RuntimeError(f"{role}: could not start reviewer") from error
    if run.returncode:
        raise RuntimeError(f"{role}: reviewer exited with status {run.returncode}")
    try:
        report = json.loads(run.stdout.decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        raise RuntimeError(f"{role}: reviewer stdout must contain one UTF-8 JSON object") from None
    _validate_review(role, report)
    return report


def dispatch(packets, command, *, workers=4, timeout=120):
    """Run one command per role, with a worker limit and a timeout in seconds per command.

    Each command receives one UTF-8 JSON prompt on stdin and returns one UTF-8 JSON
    review on stdout. Any launch, execution, or validation failure raises an exception.
    """
    _require_roles(packets, "packets")
    commands = command if isinstance(command, dict) else {role: command for role in ROLES}
    _require_roles(commands, "commands")
    for argv in commands.values():
        if not isinstance(argv, list) or not argv or not argv[0] or any(
            not isinstance(argument, str) for argument in argv
        ):
            raise ValueError("command must be a nonempty list of strings")
    if type(workers) is not int or workers < 1:
        raise ValueError("workers must be a positive integer")
    if type(timeout) not in (int, float) or not 0 < timeout or not math.isfinite(timeout):
        raise ValueError("timeout must be a positive finite number of seconds")

    payloads = {}
    for role in ROLES:
        packet = packets[role]
        if not isinstance(packet, dict) or packet.get("role") != role:
            raise ValueError(f"{role}: packet must be an object for its specified role")
        if role in _BLIND_ROLES and ("incumbent" in packet or "history" in packet):
            raise ValueError(f"{role}: blind packet must omit incumbent and history")
        payloads[role] = (_encode(packet, f"{role} packet") + "\n").encode("utf-8")

    with ThreadPoolExecutor(max_workers=min(workers, len(ROLES))) as pool:
        pending = {pool.submit(_run_review, role, payload, commands[role], timeout): role
                   for role, payload in payloads.items()}
        reviews = {}
        try:
            for future in as_completed(pending):
                reviews[pending[future]] = future.result()
        finally:
            for future in pending:
                future.cancel()
    return {role: reviews[role] for role in ROLES}
