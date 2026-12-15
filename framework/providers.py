"""Use an explicit hosted configuration only when requested. All other calls are local."""
from decimal import Decimal
import math
import tomllib

import flow
import round as workflow
from round import require, save


def money(value):
    require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
            "Invalid model cost or cap")
    return Decimal(str(value))


def hosted(root, config, sender=None):
    """Make a sequential, budgeted adapter for the existing round.model_call."""
    options = tomllib.loads(config.read_text(encoding="utf8"))["round"]
    reserve = money(options["reserve_per_call_usd"])
    per_problem = money(options["problem_cap_usd"])
    total = money(options["round_cap_usd"])
    require(reserve > 0, "Missing positive reservation")
    models = options["models"]
    require(all(isinstance(models[k], str) and models[k].strip() for k in ("floor", "candidate")),
            "A floor and candidate model are required")

    def answer(folder, request):
        call_dir = folder / "hosted"
        record = call_dir / "call.json"
        source = call_dir / "source.txt"
        model = models[request["stage"]]
        if not record.exists():
            remaining, local = total, per_problem
            for path in (root / "automation").glob("*/*/hosted/call.json"):
                saved = flow.read(path)
                # An uncertain charge must be reconciled before more spending.
                require(saved.get("status") == "ok", f"Review incomplete model call: {path}")
                spent = money(saved["spend_usd"])
                remaining -= spent
                if path.is_relative_to(folder.parent):
                    local -= spent
            require(reserve <= min(remaining, local), "Model reservation exceeds available budget")
            workflow.model_call(folder / "request.json", source, model, float(min(remaining, local)),
                                float(reserve), sender=sender or workflow.openrouter, code=False)
        # Resume an interrupted write without duplicating the paid request.
        saved = flow.read(record)
        require(saved.get("status") == "ok" and saved["model"] == model
                and saved["request_sha256"] == flow.sha(folder / "request.json")
                and saved["output_sha256"] == flow.sha(source)
                and saved["reply_sha256"] == flow.sha(call_dir / "reply.json"),
                "Cannot reuse an unverified hosted response")
        save(folder / "reply.json", {"request_id": request["request_id"], "model": model,
                                     "source": source.read_bytes().decode("utf8")})
    return answer


def spending(folder, local):
    if local:
        return 0.0
    records = [p.parent / "hosted" / "call.json" for p in folder.glob("*/reply.json")]
    if not records or not all(p.is_file() for p in records):
        return None
    return float(sum(money(flow.read(p)["spend_usd"]) for p in records))
