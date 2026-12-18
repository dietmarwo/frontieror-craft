"""Resolve guide behavior without changing historical plan or request records."""

FIELD = "guide_policy_version"
CURRENT = "p1.6"
PRE_PR19 = "pre-pr19"
PR19 = "pr19"


def require_current(record):
    if FIELD not in record:
        raise ValueError("Missing guide_policy_version: the record predates p1.6, so prepare a fresh workspace")
    if record[FIELD] != CURRENT:
        raise ValueError(f"Unsupported guide_policy_version: {record[FIELD]!r}")


def resolve(portfolio):
    """Resolve an explicit version, or infer behavior solely for historical records."""
    if FIELD not in portfolio:
        return PR19 if "match_audit" in portfolio else PRE_PR19
    require_current(portfolio)
    required = {"primary": dict, "alternatives": list, "floor": str, "risks": list,
                "budget": str, "packages": dict, "fallback_reason": str, "match_audit": list}
    for key, kind in required.items():
        if not isinstance(portfolio.get(key), kind):
            raise ValueError(f"Malformed {FIELD} {CURRENT!r}: expected {key} as {kind.__name__}")
    for strategy in [portfolio["primary"], *portfolio["alternatives"]]:
        if not isinstance(strategy, dict) or not all(
            isinstance(strategy.get(key), str) and strategy[key] for key in ("id", "backend")
        ):
            raise ValueError(f"Malformed {FIELD} {CURRENT!r}: invalid strategy")
    if not all(isinstance(item, dict) for item in portfolio["match_audit"]):
        raise ValueError(f"Malformed {FIELD} {CURRENT!r}: invalid match_audit entry")
    return CURRENT


def verify_request(request):
    portfolio = request["decision"]["portfolio"]
    version = resolve(portfolio)
    if version == CURRENT or FIELD in request:
        require_current(request)
        if version != CURRENT:
            raise ValueError("Request guide_policy_version differs from portfolio")
