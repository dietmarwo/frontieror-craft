"""Audit saved offline replay rows against a frozen public development roster."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

import rehearse
import sample


def require(condition, message):
    if not condition:
        raise ValueError(message)


def key(row):
    require(type(row) is dict and type(row["slug"]) is str and type(row["instance"]) is str
            and type(row["limit"]) is int, "Invalid replay key")
    return row["slug"], row["instance"], row["limit"]


def audit(roster, slots, tasks, rows, elapsed_s, limits=(10, 60)):
    """Reconcile a complete plan with a possibly partial execution.

    The caller supplies the verified task lock, plan and measured replay time.
    No task code, checker, or submitted source is executed here.
    """
    sample.validate_ids(roster)
    names = set(sample.INSTANCES.values())
    ids = {sample.workspace_slug(s) for s in roster}
    require(ids and type(tasks) is dict and set(tasks) == ids, "Unexpected task lock")
    require(rehearse.number(elapsed_s) and elapsed_s >= 0, "Invalid elapsed time")
    require(limits and all(type(t) is int and t > 0 for t in limits)
            and len(set(limits)) == len(limits), "Invalid limits")
    expected = {(s, n, t) for s in ids for n in names for t in limits}
    require(type(slots) is list and len(slots) == len(expected), "Wrong planned count")
    plan = {key(r): r for r in slots}
    require(set(plan) == expected, "Missing, duplicate or unexpected plan key")
    for s, task in tasks.items():
        require(type(task["selected"]) is bool, "Invalid selection")
        for n in names:
            group = [plan[s, n, t] for t in limits]
            for p in group:
                require(type(p["present"]) is bool and (p["present"] or not task["selected"]),
                        "Invalid availability or selected task with missing input")
                require(p["reference"] is None or rehearse.number(p["reference"]), "Bad reference")
                require(p["objective_sense"] in ("minimize", "maximize"), "Bad direction")
                require(all(p[f] == group[0][f] for f in ("present", "reference", "objective_sense")),
                        "Plan varies by time limit")
        require(len({plan[s, n, limits[0]]["objective_sense"] for n in names}) == 1,
                "Inconsistent task direction")

    require(type(rows) is list, "Expected replay rows")
    observed = {}
    for row in rows:
        k = key(row)
        require(k in expected and k not in observed, "Unexpected or repeated replay row")
        observed[k] = row
    counts = {}
    values = {}
    failures = []
    for k in sorted(expected):
        s, n, t = k
        p = plan[k]
        selected = tasks[s]["selected"]
        r = observed.get(k)
        accepted = attempted = False
        value = 0.0
        if r is not None:
            require(r["selected"] is selected and r["present"] is p["present"]
                    and r["objective_sense"] == p["objective_sense"]
                    and (r["reference"] is None or rehearse.number(r["reference"]))
                    and r["reference"] == p["reference"], "Row differs from plan or lock")
            attempted = r["attempted"]
            require(type(attempted) is bool and (not attempted or p["present"]), "Bad attempt")
            passed = r.get("observed_pass", False)
            require(type(passed) is bool and passed == (attempted and "error" not in r
                    and r.get("independent_checker") is True), "Inconsistent checker outcome")
            accepted = passed and selected and p["reference"] is not None
            if passed:
                require(rehearse.number(r["elapsed_s"]) and 0 <= r["elapsed_s"] < t, "Late result")
                require(rehearse.number(r["objective"]), "Invalid objective")
            if accepted:
                value = rehearse.score(r["objective"], p["reference"], p["objective_sense"])
            require(r["accepted"] is accepted and rehearse.number(r["score"])
                    and r["score"] == value, "Incorrect acceptance or score")
        if not accepted:
            reason = ("input_absent" if not p["present"] else "row_absent" if r is None
                      else "diagnostic" if not selected else "not_attempted" if not attempted
                      else "reference_absent" if p["reference"] is None else "rejected")
            failures.append(dict(slug=s, instance=n, limit=t, reason=reason))
        counts[k] = (attempted, selected and attempted, accepted)
        values[k] = value

    def aggregate(keys):
        attempts, eligible, successes = (sum(counts[k][i] for k in keys) for i in range(3))
        return dict(planned=len(keys), attempted=attempts, eligible=eligible, accepted=successes,
                    mean=math.fsum(values[k] for k in keys) / len(keys))

    result = aggregate(expected)
    result["by_limit"] = {str(t): aggregate([k for k in expected if k[2] == t]) for t in limits}
    result["by_task"] = {s: aggregate([k for k in expected if k[0] == s]) for s in sorted(ids)}
    failed = {r["slug"] for r in failures}
    result.update(rows=len(rows), elapsed_s=elapsed_s, failures=failures,
                  complete_tasks=len(ids - failed),
                  stress_mean=math.fsum(values[k] for k in expected if k[0] not in failed) / len(expected),
                  passed=(result["eligible"] == len(expected)
                          and result["accepted"] / len(expected) >= 0.95
                          and elapsed_s < rehearse.PASS_SECONDS))
    return result


def unique(pairs):
    record = dict(pairs)
    require(len(pairs) == len(record), "Repeated JSON key")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "slots", "lock", "rows", "finished"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--limits", nargs="+", type=int, default=[10, 60])
    args = parser.parse_args()
    try:
        roster = sample.read_manifest(args.manifest)
        raw = {name: getattr(args, name).read_bytes() for name in ("slots", "lock", "rows", "finished")}
        data = {k: json.loads(v, object_pairs_hook=unique) for k, v in raw.items()}
        require(data["lock"]["slots"] == sha256(raw["slots"]).hexdigest(), "Slot digest mismatch")
        result = audit(roster, data["slots"], data["lock"]["tasks"], data["rows"],
                       data["finished"]["elapsed_s"], args.limits)
        result["sha256"] = {k: sha256(v).hexdigest() for k, v in raw.items()}
    except KeyError as error:
        parser.error(f"Missing field {error}")
    except TypeError as error:
        parser.error(f"Wrong record type: {error}")
    except (OSError, ValueError, RecursionError, OverflowError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
