"""Review one problem's generated stress cases before recommending an upload.

The caller supplies private independent evidence. This does not replace official
checker replay, archive verification or the operator's submission decision.

A malformed manifest (wrong types, duplicate names, bad timing or log path) raises
ValueError and exits with status 2. Missing or failing evidence is listed under
"issues" and exits with status 1.

Refusing an improved solver means packing another one instead: the checked floor, or
the solver uploaded before. With its runs on the same cases under "instead", a loss
against the yardstick is a warning when the improved solver clearly beats that solver.
"""

import argparse
import json
import math
from pathlib import Path
import re

import phase_trace
from choose import DEFAULT_MAX_NORMALIZED_LOSS, _number, oriented_ratio
from round import digest, runtime_report


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def evidence_path(base, value, name):
    if not _text(value):
        raise ValueError(f"{name}: missing evidence path")
    path = Path(value)
    target = base / path
    try:
        confined = not path.is_absolute() and ".." not in path.parts and target.resolve().is_relative_to(base.resolve())
    except RuntimeError as exc:
        raise ValueError(f"{name}: invalid evidence path") from exc
    if not confined:
        raise ValueError(f"{name}: evidence path must stay below the manifest directory")
    return target


def compare_instead(manifest, base, max_normalized_loss, log_hashes=None):
    """Compare with the solver that would be packed if this one is refused. None without its runs.

    It is clearly beaten when this solver answers every case and, over the large cases which both answer,
    is better by more than the tolerance on average and loses more than the tolerance on none. Small cases
    are only listed, they say little about the hidden ones. If the other solver answers no large case,
    there is no comparison: its runs are more likely broken than its method.
    """
    other = manifest.get("instead")
    if other is None:
        return None
    if (not isinstance(other, dict) or not _text(other.get("solver"))
            or not re.fullmatch(r"[0-9a-f]{64}", str(other.get("solver_sha256")))):
        raise ValueError("instead: name the solver that would be packed and its solver_sha256")
    if other["solver_sha256"] == manifest.get("solver_sha256"):
        raise ValueError("instead: this is the audited solver itself")
    ratios, large, missing, issues, complete = {}, [], [], [], True
    names = {row["case"] for row in manifest["cases"]}
    for row in manifest["cases"]:
        name = f"{row['case']} (instead)"
        if name in names:
            raise ValueError(f"{name}: rename this case, the name is taken by the other solver's run")
        run = row.get("instead")
        if (not isinstance(run, dict) or type(run.get("checked")) is not bool or not _text(run.get("log"))
                or not _number(run.get("elapsed_s")) or run["elapsed_s"] <= 0
                or run["checked"] and not _number(run.get("cost"))):
            raise ValueError(f"{name}: record checked, cost, elapsed_s and log of its run on this case")
        log = evidence_path(base, run["log"], name).read_bytes()
        if log_hashes is not None:
            log_hashes[name] = digest(log)
        answered = row.get("checked") is True and _number(row.get("cost"))
        complete = complete and answered
        if not run["checked"]:
            missing.append(row["case"])
            continue
        report = runtime_report(log.decode("utf-8"), row["limit_s"], run["elapsed_s"])
        if report.get("objective") != run["cost"]:
            issues.append(f"{name}: logged objective differs from the checked cost")
        if not answered:
            continue
        ratios[row["case"]] = oriented_ratio(row["cost"], run["cost"], manifest["sense"])
        if row.get("large") is True:
            large.append(ratios[row["case"]])
    mean = math.fsum(large) / len(large) if large else None
    beaten = (complete and not issues and mean is not None and mean > 1 + max_normalized_loss
              and min(large) >= 1 - max_normalized_loss)
    return {"solver": other["solver"], "solver_sha256": other["solver_sha256"], "clearly_beaten": beaten,
            "ratios": ratios, "mean_large_ratio": mean, "without_answer": missing, "issues": issues}


def assess(manifest, base, max_normalized_loss=DEFAULT_MAX_NORMALIZED_LOSS, *, log_hashes=None,
           floor_only=False, timing_profile=None):
    if not _number(max_normalized_loss) or not 0 <= max_normalized_loss <= 1:
        raise ValueError("Maximum normalized loss must be a finite number between 0 and 1")
    if not isinstance(manifest, dict) or manifest.get("sense") not in ("minimize", "maximize"):
        raise ValueError("Set sense to minimize or maximize")
    rows = manifest.get("cases")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Provide nonempty cases")
    issues, shortfalls, results, seen = [], [], [], set()
    if not _text(manifest.get("start_policy")):
        issues.append("describe the domain-informed search start")
    if not _text(manifest.get("yardstick")):
        issues.append("identify the independent yardstick")
    tight = False
    for row in rows:
        if not isinstance(row, dict) or not _text(row.get("case")) or row["case"] in seen:
            raise ValueError("Expected distinct nonempty case names")
        name = row["case"]
        seen.add(name)
        if row.get("large") is True and row.get("tight") is True:
            tight = True
        limit, elapsed = row.get("limit_s"), row.get("elapsed_s")
        if not all(_number(v) and v > 0 for v in (limit, elapsed)) or not _text(row.get("log")):
            raise ValueError(f"{name}: invalid timing or log path")
        path = evidence_path(base, row["log"], name)
        if row.get("checked") is not True or not _number(row.get("cost")):
            issues.append(f"{name}: no independently verified answer")
            continue
        if row.get("yardstick_checked") is not True or not _number(row.get("yardstick_cost")):
            issues.append(f"{name}: verify independent cost")
            continue
        log = path.read_bytes()
        if log_hashes is not None:
            log_hashes[name] = digest(log)
        run = runtime_report(log.decode("utf-8"), limit, elapsed, floor_only=floor_only,
                             timing_profile=timing_profile)
        if not run["safe"]:
            issues.append(f"{name}: unsafe run ({run.get('reason')})")
            continue
        if run.get("objective") != row["cost"]:
            issues.append(f"{name}: logged objective differs from the checked cost")
            continue
        ratio = oriented_ratio(row["cost"], row["yardstick_cost"], manifest["sense"])
        if ratio < 1 - max_normalized_loss:
            shortfalls.append(f"{name}: ratio {ratio:.6g} below independent yardstick tolerance")
            issues.append(shortfalls[-1])
        # Use the final runtime milestone. Individual publication messages are throttled.
        try:
            progress = phase_trace.publication_progress(run)
        except ValueError:
            issues.append(f"{name}: runtime summary lacks usable publication times")
            continue
        if progress["idle"] and not floor_only and not _text(row.get("second_mechanism")):
            issues.append(f"{name}: document a restart or second search mechanism")
        results.append(dict(case=name, ratio=ratio, **progress))
    if not tight:
        issues.append("include a large case with a binding resource")
    instead = compare_instead(manifest, base, max_normalized_loss, log_hashes)
    if instead is not None and instead["clearly_beaten"]:
        issues = [issue for issue in issues if issue not in shortfalls]
    elif instead is not None:
        issues, shortfalls = issues + instead["issues"], []
    return {"ok": not issues, "issues": issues, "cases": results,
            **({} if instead is None else {"warnings": shortfalls, "instead": instead}),
            "mean_ratio": math.fsum(r["ratio"] for r in results) / len(rows)
            if len(results) == len(rows) else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--max-loss", type=float, default=DEFAULT_MAX_NORMALIZED_LOSS,
                        help="largest accepted loss in normalized score against the yardstick")
    args = parser.parse_args()
    try:
        result = assess(json.loads(args.manifest.read_text(encoding="utf-8")), args.manifest.parent,
                        args.max_loss)
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
