"""Prepare a bounded input sample from the pinned public FrontierOR benchmark."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import gzip
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import subprocess
import tempfile

DATASET = "frontieror/FrontierOR"
REVISION = "ef42a2eac13595453f986d9df0b62e86e75ab596"
BASE = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}"
PAPER_META = "metadata/paper_meta_info.json"
REFERENCE_CSV = "metadata/gurobi_references.csv.gz"
STRATA = ("Facility Location", "Graph Optimization", "Inventory & Lot Sizing",
          "Knapsack & Selection", "Routing", "Scheduling")
FORMULATIONS = {"LP", "IP", "BIP", "MILP", "BQP"}
PRACTICE = {"barnhart2000", "bodur2017", "cordeau2006", "fischetti1998", "hoffman1993", "nagy2015"}
INSTANCES = {"tiny": "tiny_instance.json", **{
    f"large_{index}": f"large_instance_{index}.json" for index in range(1, 6)}}
FILES = ["feasibility_check.py", "instance_schema.json", "solution_schema.json",
         "problem_description.txt", *[f"instance/{name}" for name in INSTANCES.values()]]
MAX_BYTES = 10_000_000


def dump(target, value):
    target.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                      encoding="utf-8")


def fetch(relative):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "download"
        url = f"{BASE}/{relative}"
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error",
                        "--proto", "=https", "--proto-redir", "=https", "--max-time", "45",
                        "--retry", "1", "--retry-max-time", "55", "--max-filesize",
                        str(MAX_BYTES), "--output", str(path), url], check=True, capture_output=True)
        if not 0 < path.stat().st_size <= MAX_BYTES:
            raise ValueError(f"Invalid size for {relative}")
        return path.read_bytes()


def references(blob):
    values = {}
    with gzip.GzipFile(fileobj=io.BytesIO(blob)) as source:
        raw = source.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Reference objectives CSV exceeds the decoded size cap")
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8"))):
        key = row["instance"]
        if key in INSTANCES and row["feasible"].lower() == "true":
            try:
                objective = float(row["objective_value"])
            except ValueError:
                continue
            if math.isfinite(objective):
                task = values.setdefault(row["task_id"], {})
                name = INSTANCES[key]
                if name in task:
                    raise ValueError(f"Duplicate reference for {row['task_id']}/{name}")
                task[name] = objective
    return values


def choose(metadata, indexed, objectives):
    eligible = []
    for paper in metadata:
        slug = paper["paper_id"]
        prefix = f"tasks/{slug}"
        if (not slug.isascii() or not slug.isalnum() or slug in PRACTICE
                or paper["problem_class"] not in STRATA or paper["formulation_type"] not in FORMULATIONS
                or paper["direction"] not in ("min", "max")
                or set(objectives.get(slug, {})) != set(INSTANCES.values())
                or any(f"{prefix}/{name}" not in indexed for name in FILES)
                or f"{prefix}/solverless_witness.py" in indexed):
            continue
        eligible.append(paper)

    def prefer(paper):
        return (paper.get("num_vars") or math.inf,
                paper.get("num_total_constraints") or math.inf, paper["paper_id"])

    selected = []
    strata = Counter()
    pairs = Counter()
    original_categories = Counter()
    coverage = set()
    while len(selected) < 24:
        candidates = [p for p in eligible if strata[p["problem_class"]] < 4]
        if not candidates:
            raise ValueError("Insufficient eligible benchmark tasks for six groups of four")
        chosen = min(candidates, key=lambda p: (
            p["formulation_type"] in coverage, strata[p["problem_class"]],
            pairs[p["problem_class"], p["formulation_type"]], original_categories[p["category"]],
            prefer(p)))
        selected.append(chosen)
        eligible.remove(chosen)
        strata[chosen["problem_class"]] += 1
        pairs[chosen["problem_class"], chosen["formulation_type"]] += 1
        original_categories[chosen["category"]] += 1
        coverage.add(chosen["formulation_type"])
    for index, paper in enumerate(selected):
        if f"tasks/{paper['paper_id']}/release_contract.py" not in indexed:
            continue
        replacements = [p for p in eligible
                        if p["problem_class"] == paper["problem_class"]
                        and p["formulation_type"] == paper["formulation_type"]
                        and f"tasks/{p['paper_id']}/release_contract.py" not in indexed]
        if not replacements:
            raise ValueError(f"No sidecar-free replacement for {paper['paper_id']}")
        replacement = min(replacements, key=prefer)
        selected[index] = replacement
        eligible.remove(replacement)
    if coverage != FORMULATIONS:
        raise ValueError(f"Formulation coverage incomplete: {sorted(coverage)}")
    return selected


def prepare_task(paper, target):
    slug = paper["paper_id"]
    contents = {}
    hashes = {}
    for relative in FILES:
        origin = f"tasks/{slug}/{relative}"
        data = fetch(origin)
        contents[relative] = data
        hashes[origin] = dict(sha256=sha256(data).hexdigest(), bytes=len(data))
    input_schema = json.loads(contents["instance_schema.json"])
    output_schema = json.loads(contents["solution_schema.json"])
    checker = contents["feasibility_check.py"]
    compile(checker, "feasibility_check.py", "exec")
    statement = contents["problem_description.txt"].decode("utf-8")
    if not statement.strip() or not isinstance(input_schema, dict) or not isinstance(output_schema, dict):
        raise ValueError(f"{slug}: invalid description or schema")
    for name in INSTANCES.values():
        if not isinstance(json.loads(contents[f"instance/{name}"]), dict):
            raise ValueError(f"{slug}/{name}: expected JSON object")
    normalized = dict(slug=slug, objective={"min": "minimize", "max": "maximize"}[paper["direction"]],
                      seconds=300, checker="feasibility_check.py", instances=list(INSTANCES.values()),
                      statement=statement, input_schema=input_schema,
                      output_schema=output_schema, output_json_schema=output_schema,
                      source=f"{BASE}/tasks/{slug}")
    path = target / slug
    path.mkdir()
    dump(path / "task.json", normalized)
    (path / "feasibility_check.py").write_bytes(checker)
    for name in INSTANCES.values():
        (path / name).write_bytes(contents[f"instance/{name}"])
    return dict(original=hashes, normalized={p.name: sha256(p.read_bytes()).hexdigest()
                                             for p in sorted(path.iterdir())})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--resume", action="store_true", help="Reuse complete, hash-verified tasks")
    args = parser.parse_args()
    if not 1 <= args.jobs <= 8:
        parser.error("--jobs must be between 1 and 8")
    index = json.loads(args.index.read_bytes())
    if index["id"] != DATASET or index["sha"] != REVISION or index["private"] or index["gated"]:
        parser.error("Index must describe the pinned, ungated, public benchmark revision")
    indexed = {entry["rfilename"] for entry in index["siblings"]}
    if not {PAPER_META, REFERENCE_CSV} <= indexed:
        parser.error("Pinned index lacks required metadata")
    args.output.mkdir(exist_ok=args.resume, parents=True)
    raw_metadata = fetch(PAPER_META)
    raw_objectives = fetch(REFERENCE_CSV)
    objectives = references(raw_objectives)
    tasks = choose(json.loads(raw_metadata), indexed, objectives)
    catalog = dict(dataset=DATASET, revision=REVISION, license="CC BY 4.0", tasks={})
    provenance = dict(source=BASE, metadata_sha256=sha256(raw_metadata).hexdigest(),
                      references_csv_gz_sha256=sha256(raw_objectives).hexdigest(),
                      index_sha256=sha256(args.index.read_bytes()).hexdigest(), complete=False,
                      selection={"strata": STRATA, "formulation_types": sorted(FORMULATIONS),
                                 "official_category_field": "benchmark_category",
                                 "file_limit_bytes": MAX_BYTES}, files={}, errors={})
    target = args.output / "inputs"
    target.mkdir(exist_ok=args.resume)
    for paper in tasks:
        slug = paper["paper_id"]
        catalog["tasks"][slug] = dict(benchmark_id=slug, public=True, practice=False,
                                      category=paper["problem_class"], formulation=paper["formulation_type"],
                                      benchmark_category=paper["category"], paper_title=paper["paper_title"],
                                      paper_source=paper["source_link"], references=objectives[slug])
    if args.resume:
        old = json.loads((args.output / "provenance.json").read_bytes())
        for key in ("source", "metadata_sha256", "references_csv_gz_sha256", "index_sha256"):
            if provenance[key] != old[key]:
                raise ValueError(f"Resume input differs: {key}")
        unselected = {p.name for p in target.iterdir()} - catalog["tasks"].keys()
        if unselected:
            raise ValueError(f"Move unselected directories before resuming: {sorted(unselected)}")
        for slug in catalog["tasks"].keys() & old["files"].keys():
            stored = old["files"][slug]
            path = target / slug
            actual = {p.name: sha256(p.read_bytes()).hexdigest() for p in path.iterdir()}
            if actual != stored["normalized"]:
                raise ValueError(f"Resume file hashes differ for {slug}")
            provenance["files"][slug] = stored
    dump(args.output / "catalog.json", catalog)

    def download(paper):
        slug = paper["paper_id"]
        try:
            return slug, prepare_task(paper, target), None
        except subprocess.CalledProcessError as exc:
            remote = exc.cmd[-1]
            return slug, None, f"{remote}: {exc.stderr.decode(errors='replace').strip()}"
        except (ValueError, OSError, SyntaxError) as exc:
            return slug, None, str(exc)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        remaining = [p for p in tasks if p["paper_id"] not in provenance["files"]]
        for slug, record, error in pool.map(download, remaining):
            if error:
                provenance["errors"][slug] = error
            else:
                provenance["files"][slug] = record
            print(slug, error or "READY", flush=True)
            dump(args.output / "provenance.json", provenance)
    provenance["complete"] = not provenance["errors"] and len(provenance["files"]) == 24
    dump(args.output / "provenance.json", provenance)
    return int(not provenance["complete"])


if __name__ == "__main__":
    raise SystemExit(main())
