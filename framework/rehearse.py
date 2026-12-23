"""Run a frozen FrontierOR public benchmark rehearsal locally."""
import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import math
from pathlib import Path
import sys
import time

import round as workflow
import flow

LIMITS = (10, 60, 300)
PASS_SECONDS = 12 * 3600
DATASET = "frontieror/FrontierOR"


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def selection(work, catalog, task_count=24, per_category=4, class_count=5, instance_count=6,
              limits=LIMITS, slate=None):
    workflow.require(catalog["dataset"] == DATASET and catalog.get("revision"),
                     "Declare the public benchmark and its dataset revision")
    lock = workflow.verify_work(work)
    tasks = catalog["tasks"]
    workflow.require(isinstance(tasks, dict) and set(tasks) == set(lock["problems"]),
                     "The sample must exactly match the frozen workspace")
    workflow.require(len(tasks) == task_count, f"Expected {task_count} benchmark tasks")
    workflow.require(len({item["benchmark_id"] for item in tasks.values()}) == task_count,
                     "Duplicate benchmark task")
    import sample
    if slate:
        expected = 30 if slate == "holdout" else 15
        workflow.require(task_count == expected and len(tasks) == expected, "Incorrect slate size")
        held = slate == "holdout"
        if held:
            workflow.require(catalog["revision"] == sample.REVISION, "Holdout requires the pinned benchmark revision")
        sample.validate_ids(list(tasks), holdout=held, complete=held)
        workflow.require(all(item["benchmark_id"] == slug for slug, item in tasks.items()),
                         "Slate benchmark IDs must match their workspace slugs")
    else:
        workflow.require(not any(sample.reserved(name) for slug, item in tasks.items() for name in (slug, str(item["benchmark_id"]))),
                         "Reserved tasks need --slate holdout")
    categories = Counter(item["category"] for item in tasks.values())
    formulations = Counter(item["formulation"] for item in tasks.values())
    workflow.require(all(key for key in categories | formulations),
                     "Missing category or formulation")
    workflow.require(per_category is None or all(total == per_category for total in categories.values()),
                     f"Expected {per_category} tasks per category")
    workflow.require(class_count is None or len(formulations) == class_count, f"Expected {class_count} formulations")
    queue = []
    for slug, item in sorted(tasks.items()):
        workflow.require(item.get("public") is True and item.get("practice") is False
                         and item["benchmark_id"],
                         f"{slug}: sample must be a public benchmark task outside practice")
        base = work / "inputs" / slug
        task = flow.read(base / "task.json")
        names, checker = workflow.task_paths(task)
        references = item["references"]
        assets = item.get("checker_assets", [])
        workflow.require(len(names) == len(set(names)) == instance_count and set(names) == set(references),
                         f"{slug}: incomplete instance/reference coverage")
        if slate == "holdout":
            workflow.require(set(names) == set(sample.INSTANCES.values()),
                             f"{slug}: holdout requires all six published instance filenames")
        workflow.require(checker and task["objective"] in ("minimize", "maximize"),
                         f"{slug}: published checker and objective sense required")
        for asset in assets:
            asset_path = Path(asset)
            terms = asset_path.as_posix().lower()
            workflow.require(asset_path.is_relative_to(".") and ".." not in asset_path.parts
                             and "gurobi" not in terms and "formulation" not in terms
                             and asset_path.suffix.lower() in (".json", ".json.gz", ".gz", ".txt"),
                             f"{slug}: invalid checker asset {asset}")
        allowed = {"task.json", checker, *names, *assets}
        actual = {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()}
        workflow.require(allowed == actual, f"{slug}: unexpected or missing benchmark files")
        for name in names:
            workflow.require(number(references[name]), f"{slug}/{name}: invalid reference")
            for limit in limits:
                queue.append((slug, name, limit, checker, task["objective"], references[name]))
    return lock, queue, categories, formulations


score = workflow.reference_ratio


def execute(work, item):
    slug, name, limit, checker, sense, reference = item
    started = time.monotonic()
    data = dict(slug=slug, instance=name, limit=limit, reference=reference,
                accepted=False, score=0.0)
    try:
        result = workflow.case(work, slug, name, limit, checker, cause="rehearsal")
        data.update(result)
        if "error" not in result and result["independent_checker"] is True:
            workflow.require(number(reference) and number(result["objective"]), "Invalid replay value")
            workflow.require(sense in ("minimize", "maximize"), "Invalid replay direction")
            value = score(result["objective"], reference, sense)
            workflow.require(number(value) and 0 <= value <= 2, "Invalid replay score")
            data.update(accepted=True, score=value)
    except Exception as error:
        data.update(accepted=False, score=0.0, error=str(error))
    data["wall_s"] = time.monotonic() - started
    return data


def summary(report, started):
    rows = report["results"]
    total = report["planned_runs"]
    completed = len(rows)
    accepted = sum(row["accepted"] for row in rows)
    elapsed = time.monotonic() - started
    counts = {}
    for limit in report.get("limits", LIMITS):
        runs = [row for row in rows if row["limit"] == limit]
        counts[str(limit)] = dict(completed=len(runs), accepted=sum(row["accepted"] for row in runs))
    if "class_by_slug" in report:
        report["by_class"] = {}
        for label, size in report["categories"].items():
            by_limit = {}
            for limit in report["limits"]:
                subset = [r for r in rows if report["class_by_slug"][r["slug"]] == label and r["limit"] == limit]
                expected = size * report["instances_per_task"]
                by_limit[str(limit)] = dict(planned=expected, completed=len(subset),
                                            accepted=sum(r["accepted"] for r in subset),
                                            score=sum(r["score"] for r in subset) / expected)
            report["by_class"][label] = by_limit
    report.update(completed_runs=completed, accepted_runs=accepted, elapsed_s=elapsed,
                  acceptance=accepted / total, mean_reference_score=sum(row["score"] for row in rows) / total,
                  runs_by_limit=counts, passed=(completed == total and accepted / total >= 0.95
                                                and elapsed < PASS_SECONDS))


def rehearse(work, catalog_path, output, jobs, **selection_options):
    started = time.monotonic()
    stop = started + PASS_SECONDS
    report = dict(mode="frozen_offline_replay", timestamp=workflow.timestamp(), results=[], passed=False)
    try:
        workflow.require(jobs > 0, "Jobs must be positive")
        catalog = flow.read(catalog_path)
        lock, queue, categories, formulations = selection(work, catalog, **selection_options)
        report.update(limits=list(selection_options.get("limits", LIMITS)),
                      instances_per_task=selection_options.get("instance_count", 6),
                      class_by_slug={k: v["category"] for k, v in catalog["tasks"].items()})
        spend = {slug: record.get("spend_usd") for slug, record in lock["problems"].items()}
        report.update(dataset=catalog["dataset"], revision=catalog["revision"],
                      catalog_sha256=flow.sha(catalog_path), lock_sha256=flow.sha(work / "round-lock.json"),
                      planned_runs=len(queue), categories=categories, formulations=formulations,
                      spend_usd_by_task=spend, spend_usd_known_total=sum(x for x in spend.values() if number(x)),
                      spend_unknown_tasks=sorted(slug for slug, value in spend.items() if not number(value)),
                      model_generation_included=False, jobs=jobs)
        # Dispatch long runs first and reserve verifier time for each execution.
        queue.sort(key=lambda item: -item[2])
        pending = {}
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            while queue or pending:
                while queue and len(pending) < jobs:
                    item = queue.pop(0)
                    if time.monotonic() + item[2] + 65 >= stop:
                        report.setdefault("skipped", []).append(
                            dict(slug=item[0], instance=item[1], limit=item[2], reason="pass time budget"))
                        continue
                    future = pool.submit(execute, work, item)
                    pending[future] = item
                if pending:
                    done, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for future in done:
                        pending.pop(future)
                        row = future.result()
                        report["results"].append(row)
                        print(row["slug"], row["instance"], row["limit"],
                              "PASS" if row["accepted"] else "FAIL", flush=True)
                    summary(report, started)
                    workflow.save(output, report)
        summary(report, started)
    except (ValueError, OSError, KeyError, TypeError) as error:
        report["error"] = str(error)
        report["elapsed_s"] = time.monotonic() - started
        print(error, file=sys.stderr)
    workflow.save(output, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="Verified workspace produced by round.py replay")
    parser.add_argument("catalog", type=Path, help="Selected public benchmark metadata and references")
    parser.add_argument("report", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--slate", choices=("holdout", "chat15"),
                        help="Use the frozen 30-task set or the separate 15-task rehearsal")
    args = parser.parse_args()
    output = args.report.resolve()
    work = args.work.resolve()
    if output.is_relative_to(work):
        parser.error("Report must be outside the frozen workspace")
    options = {}
    if args.slate:
        options.update(task_count=30 if args.slate == "holdout" else 15, per_category=None,
                       class_count=None, limits=(10, 60), slate=args.slate)
    return int(not rehearse(work, args.catalog, output, args.jobs, **options)["passed"])


if __name__ == "__main__":
    sys.exit(main())
