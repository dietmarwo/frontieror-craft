"""Prepare and validate three independent solver discovery tracks.

Declare the public problem separately from any private audit context. Local
reviewer commands are trusted processes and receive one request per invocation.
Packet redaction controls their input, while processes retain their host access.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import json
import math
import re
import subprocess


ROLES = ("benchmark", "algorithm", "adversarial")
_ROUTE_FIELDS = {"model", "reasoning_effort"}
_PUBLIC_REQUIRED = {"slug", "statement", "examples"}
_PUBLIC_FIELDS = _PUBLIC_REQUIRED | {"checker", "sources"}
_PUBLIC_PROVENANCE = (
    "The caller declares every field in problem public. When supplied, "
    "problem.sources lists the public source references."
)
_BRIEFS = {
    "benchmark": (
        "Design a panel from the public problem and examples. Identify correlations, size "
        "regimes and constraint interactions an existing generator could miss. Propose "
        "matched comparisons that isolate one factor. Keep old controls, scale public-like "
        "examples to plausible larger sizes, and reserve fresh independent parent draws."
    ),
    "algorithm": (
        "Design a different construction or formulation from the public problem and examples. "
        "Explain how it scales and propose an experiment that could disprove it. Compare "
        "one longer search with diverse shorter starts at equal nominal work. Report typical "
        "and peak performance, including the risk of no valid result."
    ),
    "adversarial": (
        "Challenge the reference, distribution, scores, timing and claimed bounds using "
        "the public problem and declared audit context. Propose at least one check for each "
        "target. A feasible witness alone supplies no proof of optimality."
    ),
}
_PROPOSAL_FIELDS = {
    "benchmark": ("id", "correlation", "size_regime", "constraint_interaction", "comparison"),
    "algorithm": ("id", "method", "rationale", "falsification"),
    "adversarial": ("id", "target", "concern", "check"),
}
_TARGETS = ("reference", "distribution", "scores", "timing", "bounds")
_ID_PATTERN = r"[a-z0-9]+(?:[-_][a-z0-9]+)*"


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _nonblank(value):
    return type(value) is str and bool(value.strip())


def _copy_json(value, label):
    if type(value) is dict:
        _require(all(type(key) is str for key in value), f"{label}: JSON keys must be strings")
        return {key: _copy_json(item, label) for key, item in value.items()}
    if type(value) is list:
        return [_copy_json(item, label) for item in value]
    _require(value is None or type(value) in (str, bool, int)
             or (type(value) is float and math.isfinite(value)), f"{label}: invalid JSON value")
    return value


def _encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True)


def _unique_object(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "duplicate JSON object keys")
    return obj


def _invalid_constant(_):
    raise ValueError("nonfinite JSON value")


def _finite_float(value):
    number = float(value)
    _require(math.isfinite(number), "nonfinite JSON value")
    return number


def _decode(value):
    text = value.decode("utf-8") if isinstance(value, bytes) else value
    try:
        return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant,
                          parse_float=_finite_float)
    except RecursionError:
        raise ValueError("JSON value is too deeply nested") from None


def _require_roles(records, label):
    _require(type(records) is dict and records.keys() == set(ROLES),
             f"{label} must contain exactly these roles: {', '.join(ROLES)}")


def _public_problem(public):
    _require(type(public) is dict and _PUBLIC_REQUIRED <= public.keys() <= _PUBLIC_FIELDS,
             "public problem fields must be slug, statement, examples, and optional checker or sources")
    for field in ("slug", "statement", "checker"):
        if field in public:
            _require(_nonblank(public[field]), f"public problem {field} must be nonempty text")
    examples = public["examples"]
    _require(type(examples) is list and all(type(example) is dict for example in examples),
             "public examples must be a list of JSON objects")
    sources = public.get("sources", [])
    _require(type(sources) is list and all(_nonblank(source) for source in sources),
             "public sources must be a list of nonempty text references")
    return public


def _route_options(routes):
    _require(type(routes) is dict and routes.keys() <= set(ROLES), "invalid route roles")
    for role, options in routes.items():
        _require(type(options) is dict and options.keys() <= _ROUTE_FIELDS, f"{role}: invalid route fields")
        for field, value in options.items():
            _require(_nonblank(value) and value.isprintable() and value == value.strip()
                     and not value.startswith("-"), f"{role}: invalid {field}")
    return routes


def _object_schema(properties):
    return {"type": "object", "required": list(properties), "additionalProperties": False,
            "properties": properties}


def _response_schema(role):
    text = {"type": "string", "pattern": r"\S"}
    fields = {field: text.copy() for field in _PROPOSAL_FIELDS[role]}
    fields["id"] = {"type": "string", "pattern": f"^{_ID_PATTERN}$"}
    if role == "adversarial":
        fields["target"] = {"type": "string", "enum": list(_TARGETS)}
    proposals = {"type": "array", "minItems": 1, "items": _object_schema(fields)}
    if role == "adversarial":
        proposals["allOf"] = [
            {"contains": {"properties": {"target": {"const": target}}}} for target in _TARGETS
        ]
    return _object_schema({"finding": text, "proposals": proposals})


def packets(public, audit, routes=None):
    """Build all three request packets before dispatching or importing any replies."""
    _public_problem(public)
    _require(type(audit) is dict, "audit context must be a JSON object")
    try:
        public = _copy_json(public, "public problem")
        audit = _copy_json(audit, "audit context")
    except RecursionError:
        raise ValueError("public problem or audit context is too deeply nested") from None
    options = _route_options({} if routes is None else routes)
    requests = {}
    for role in ROLES:
        blind = role != "adversarial"
        request = {
            "role": role,
            "blind": blind,
            "brief": _BRIEFS[role] + " Return one JSON object matching response_schema, "
            "with a unique lowercase slug for each proposal ID.",
            "public_provenance": _PUBLIC_PROVENANCE,
            "problem": deepcopy(public),
            "response_schema": _response_schema(role),
            **options.get(role, {}),
        }
        if not blind:
            request["audit"] = audit
        requests[role] = request
    return requests


def validate_packets(requests):
    """Validate complete frozen requests against the exact packet and redaction rules."""
    _require_roles(requests, "packets")
    routes = {}
    for role in ROLES:
        request = requests[role]
        _require(type(request) is dict, f"{role}: packet must be a JSON object")
        routes[role] = {field: request[field] for field in _ROUTE_FIELDS if field in request}
    public = requests["adversarial"].get("problem")
    audit = requests["adversarial"].get("audit")
    expected = packets(public, audit, routes)
    for role in ROLES:
        try:
            actual = _copy_json(requests[role], f"{role} packet")
            _require(_encode(actual) == _encode(expected[role]),
                     f"{role}: packet does not match the declared context and schema")
        except RecursionError:
            raise ValueError(f"{role}: packet is too deeply nested") from None
    return expected


def _validate_reply(role, reply):
    _require(type(reply) is dict and reply.keys() == {"finding", "proposals"},
             f"{role}: reply must contain exactly finding and proposals")
    _require(_nonblank(reply["finding"]), f"{role}: finding must be nonempty text")
    proposals = reply["proposals"]
    _require(type(proposals) is list and proposals, f"{role}: proposals must be a nonempty array")
    fields = set(_PROPOSAL_FIELDS[role])
    ids, targets = set(), set()
    for proposal in proposals:
        _require(type(proposal) is dict and proposal.keys() == fields,
                 f"{role}: invalid proposal fields")
        _require(all(_nonblank(value) for value in proposal.values()),
                 f"{role}: proposal fields must be nonempty text")
        proposal_id = proposal["id"]
        _require(re.fullmatch(_ID_PATTERN, proposal_id) and proposal_id not in ids,
                 f"{role}: invalid or duplicate proposal ID")
        ids.add(proposal_id)
        if role == "adversarial":
            target = proposal["target"]
            _require(target in _TARGETS, f"{role}: unknown challenge target")
            targets.add(target)
    if role == "adversarial":
        _require(targets == set(_TARGETS), f"{role}: all challenge targets must be covered")


def summarize(replies):
    """Validate complete replies, including an optional imported UTF-8 JSON object."""
    if isinstance(replies, (bytes, str)):
        replies = _decode(replies)
    _require_roles(replies, "replies")
    for role in ROLES:
        _validate_reply(role, replies[role])
    return {role: deepcopy(replies[role]) for role in ROLES}


def _run(role, payload, argv, timeout):
    try:
        run = subprocess.run(argv, input=payload, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{role}: reviewer exceeded its {timeout:g}s timeout") from None
    except (OSError, ValueError) as error:
        raise RuntimeError(f"{role}: could not start reviewer") from error
    if run.returncode:
        raise RuntimeError(f"{role}: reviewer exited with status {run.returncode}")
    try:
        reply = _decode(run.stdout)
    except ValueError:
        raise ValueError(f"{role}: reviewer stdout must contain one strict UTF-8 JSON object") from None
    _validate_reply(role, reply)
    return reply


def dispatch(packets, commands, *, workers=3, timeout=120):
    """Run trusted reviewer commands in parallel and return replies only on full success."""
    requests = validate_packets(packets)
    if type(commands) is list:
        commands = {role: commands for role in ROLES}
    _require_roles(commands, "commands")
    for argv in commands.values():
        _require(type(argv) is list and argv and all(type(arg) is str and "\0" not in arg for arg in argv)
                 and bool(argv[0]), "command must be a nonempty list of strings")
    _require(type(workers) is int and workers > 0, "workers must be a positive integer")
    try:
        _require(type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0,
                 "timeout must be a positive finite number of seconds")
    except OverflowError:
        raise ValueError("timeout must be a positive finite number of seconds") from None

    payloads = {role: (_encode(requests[role]) + "\n").encode("utf-8") for role in ROLES}
    replies = {}
    with ThreadPoolExecutor(max_workers=min(workers, len(ROLES))) as pool:
        pending = {pool.submit(_run, role, payloads[role], commands[role], timeout): role for role in ROLES}
        for future in as_completed(pending):
            replies[pending[future]] = future.result()
    return {role: replies[role] for role in ROLES}
