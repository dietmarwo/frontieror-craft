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
import re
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
TASK_ID = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")


# Hash individual IDs as well as the canonical manifest. A public checkout
# can enforce the exclusion even without a copy of the private kit.
HOLDOUT_SHA256 = "233489a6416e97de67237e254e83818a3679834d542b6a0e32a6c1de3a867f2e"
RESERVED = frozenset((
    "017e183ce06c781d17f7dbdf135bec5188e8cc8c9877555b6090641e0a9faf83",
    "01a04125ae918409b6c691e2473c24f148a404d7f7f7bde315c819b0c90ddce3",
    "022fb602b75b3c89b8fc675e5a1c7cba7a9f1a4308d4a696f561bd4837144445",
    "0499757d0ab7ba35316c72fd19f35d843d979d6e7b7e0b884765f101d25be616",
    "049de12b9c129e7cc7aacc3d671c57674295ac16a5f7bbd038347fa6771a41fc",
    "0780f5aee7d3b66e8c2f87ec0c4f8f37a5b34f32d0af35180a417c9fd0bf7abd",
    "087e7e1be9b7dba9501001d69d6a0dfad32902ef67e774736dfa72c65443a720",
    "090cb2cca03c734c3f89c2bcd4c4e0d78536d38f305346f016e004747516eb1a",
    "0a1cb77cadb46f60bac5bbc82af816fb081e89cfaaf537323eba6364e364c5ae",
    "0b6f2950f005a6d2a89d7af89a6a3999fe445a4bcb18edf3950a0bc7d50313e5",
    "0c00710641dfcea13fc2b58596436b79ffd216265e4c8898f16209acfc197032",
    "0c1d42015a21470b004ebefb99ed32ded489900a3579c9843c59999715aa9075",
    "0da04e13f2b9ff34bb1b22e625c30fdbcb6bd1781d3cfb976c6f550b5113c72a",
    "13ff83da154748880e9aacb5ac2c0d3bb3eeed08c8b1bbe40aa243636d074573",
    "15e5d1e46f09554b1dadc58badbe2c24b71e7692aaf90ee7c67347266e6c2907",
    "18c91d0a7de6c21ee5974fd23112ed3a505034671b6943e6070d032b147900d8",
    "1a56d759bcd313fe143e04829b0852a4da77f866fb3875834eb68f14911c6e2c",
    "1be9f475c269469c8cfd3720dce9881da0fc2c58b73b47dadbafc279f19cddc4",
    "1c1a4f6ded4ae8801d6e49ed2fc9e68e6ccda84198c8f634723b2c5ccb5c8e2f",
    "1c8c9dbdf6054051d651ce59f2a51793bbf4bc76596745dad2d3859bd443ac9e",
    "1e447664e41e2689cd3054448a39b51f69e0b5b468a0d40ef450151b2fea0ea4",
    "1e71b0dd637b4d65bbd8b276bc31180ffadc64feaddd42c6a6138908d1d6f34b",
    "1f4fbc5407b42c0e3eafa62f62e232f6322cc6fc632a337916160cefd83f1237",
    "20d16bbeac7789091c75c85715cea7e93dd9913bb09e4c747448b0b1fb752b6b",
    "2134ef6122ec41f10110c13a85c8785e3abcbbf5cd558c12d465fb20ff6569d2",
    "22b2fd6897b2e2be2e5a947ccd71a0c3291778dd9bdc923e65b92eced01cfb8e",
    "23c7e30f6bd966fa216c179168b8e269147daad5003dd0c65bcd30f75556b651",
    "24b46c818ba359926954f11b1b0d37709ad7542e54b1a19d7f9934c034987033",
    "250048215920080267781d7bd92b69ff19210e445e3fd85165c94311192b912b",
    "2575064b257e11d897da68b2060d39190cae34da26d2bcdbb0c5ccae72a98c47",
))


def id_digest(slug):
    return sha256(slug.casefold().encode()).hexdigest()


def reserved(slug):
    return id_digest(slug) in RESERVED


def distinct_ids(slugs):
    if not isinstance(slugs, list) or not slugs or not all(
            isinstance(s, str) and TASK_ID.fullmatch(s) for s in slugs):
        raise ValueError("Expected a nonempty list of ASCII alphanumeric task IDs with optional interior hyphens")
    if len({s.casefold() for s in slugs}) != len(slugs):
        raise ValueError("Expected distinct task IDs")


def validate_ids(slugs, *, holdout=False, complete=False):
    distinct_ids(slugs)
    if any(s.casefold() in PRACTICE for s in slugs):
        raise ValueError("Excluded practice task")
    digests = {id_digest(s) for s in slugs}
    if not holdout and digests & RESERVED:
        raise ValueError("Reserved task requires --holdout")
    if holdout and not digests <= RESERVED:
        raise ValueError("--holdout accepts only reserved tasks")
    # A reserved task keeps its ID as the workspace name, which allows no hyphen.
    if holdout and not all(s.isalnum() for s in slugs):
        raise ValueError("A reserved task ID cannot contain a hyphen")
    if complete and digests != RESERVED:
        raise ValueError("Expected the complete frozen set of 30 reserved tasks")


def read_manifest(path, *, holdout=False):
    raw = path.read_bytes()
    if holdout and sha256(raw).hexdigest() != HOLDOUT_SHA256:
        raise ValueError("Private hold-out manifest hash mismatch")
    ids = json.loads(raw)
    validate_ids(ids, holdout=holdout, complete=holdout)
    return ids


def verify_holdout(manifest_path, exclusions):
    """Check only private ID lists. Return no IDs, task paths or payloads."""
    ids = read_manifest(manifest_path, holdout=True)
    records = []
    for path in exclusions:
        raw = path.read_bytes()
        previous = json.loads(raw)
        distinct_ids(previous)
        if any(map(reserved, previous)):
            raise ValueError("Exclusion list overlaps the reserved set")
        records.append(dict(count=len(previous), sha256=sha256(raw).hexdigest()))
    return dict(dataset=DATASET, revision=REVISION, manifest_sha256=HOLDOUT_SHA256,
                reserved_count=len(ids), practice_count=len(PRACTICE), exclusions=records)


def explicit_tasks(slugs, metadata, indexed, holdout=False):
    validate_ids(slugs, holdout=holdout)
    lookup = {p["paper_id"]: p for p in metadata}
    tasks = []
    for slug in slugs:
        if slug not in lookup:
            raise ValueError("Unknown or excluded task ID")
        if any(f"tasks/{slug}/{name}" not in indexed for name in FILES):
            raise ValueError(f"Missing task files for {slug}")
        if any(f"tasks/{slug}/{name}" in indexed for name in ("solverless_witness.py", "release_contract.py")):
            raise ValueError(f"Additional validation contract for {slug} requires a separate adapter")
        tasks.append(lookup[slug])
    return tasks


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
        if (not slug.isascii() or not slug.isalnum() or slug in PRACTICE or reserved(slug)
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


def workspace_slug(paper_id):
    """Map a validated ID to a workspace name. Only development IDs may contain hyphens."""
    if "-" not in paper_id:
        return paper_id
    slug = paper_id.replace("-", "_")
    return f"_{slug}" if slug[0].isdigit() else slug


def prepare_task(paper, target, *, holdout=False):
    paper_id = paper["paper_id"]
    validate_ids([paper_id], holdout=holdout)
    slug = workspace_slug(paper_id)
    contents = {}
    hashes = {}
    for relative in FILES:
        origin = f"tasks/{paper_id}/{relative}"
        data = fetch(origin)
        contents[relative] = data
        hashes[origin] = dict(sha256=sha256(data).hexdigest(), bytes=len(data))
    input_schema = json.loads(contents["instance_schema.json"])
    output_schema = json.loads(contents["solution_schema.json"])
    checker = contents["feasibility_check.py"]
    compile(checker, "feasibility_check.py", "exec")
    statement = contents["problem_description.txt"].decode("utf-8")
    if not statement.strip() or not isinstance(input_schema, dict) or not isinstance(output_schema, dict):
        raise ValueError(f"{paper_id}: invalid description or schema")
    for name in INSTANCES.values():
        if not isinstance(json.loads(contents[f"instance/{name}"]), dict):
            raise ValueError(f"{paper_id}/{name}: expected JSON object")
    normalized = dict(slug=slug, objective={"min": "minimize", "max": "maximize"}[paper["direction"]],
                      seconds=300, checker="feasibility_check.py", instances=list(INSTANCES.values()),
                      statement=statement, input_schema=input_schema,
                      output_schema=output_schema, output_json_schema=output_schema,
                      source=f"{BASE}/tasks/{paper_id}")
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
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--task", action="append", help="Explicit benchmark ID, repeat to select several")
    source.add_argument("--manifest", type=Path, help="Private JSON list of task IDs")
    parser.add_argument("--holdout", action="store_true", help="Permit explicit reserved tasks after freeze")
    args = parser.parse_args()
    ids = args.task
    try:
        if args.manifest:
            ids = read_manifest(args.manifest, holdout=args.holdout)
        elif ids:
            validate_ids(ids, holdout=args.holdout)
        elif args.holdout:
            parser.error("--holdout requires --manifest or --task")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if (args.output.exists() or args.output.is_symlink()) and not (args.resume and args.output.is_dir()):
        parser.error("The output already exists. Use a fresh path, or --resume for a started sample")
    if not 1 <= args.jobs <= 8:
        parser.error("--jobs must be between 1 and 8")
    index = json.loads(args.index.read_bytes())
    if index["id"] != DATASET or index["sha"] != REVISION or index["private"] or index["gated"]:
        parser.error("Index must describe the pinned, ungated, public benchmark revision")
    indexed = {entry["rfilename"] for entry in index["siblings"]}
    if not {PAPER_META, REFERENCE_CSV} <= indexed:
        parser.error("Pinned index lacks required metadata")
    raw_metadata = fetch(PAPER_META)
    raw_objectives = fetch(REFERENCE_CSV)
    objectives = references(raw_objectives)
    if ids:
        tasks = explicit_tasks(ids, json.loads(raw_metadata), indexed, args.holdout)
        if args.holdout and any(p.get("direction") not in ("min", "max")
                                or set(objectives.get(p["paper_id"], {})) != set(INSTANCES.values())
                                for p in tasks):
            parser.error("Reserved tasks need an objective direction and all reference values")
    else:
        tasks = choose(json.loads(raw_metadata), indexed, objectives)
    args.output.mkdir(exist_ok=args.resume, parents=True)
    catalog = dict(dataset=DATASET, revision=REVISION, license="CC BY 4.0", tasks={})
    provenance = dict(source=BASE, metadata_sha256=sha256(raw_metadata).hexdigest(),
                      references_csv_gz_sha256=sha256(raw_objectives).hexdigest(),
                      index_sha256=sha256(args.index.read_bytes()).hexdigest(), complete=False,
                      selection={"strata": STRATA, "formulation_types": sorted(FORMULATIONS),
                                 "official_category_field": "benchmark_category",
                                 "file_limit_bytes": MAX_BYTES}, files={}, errors={})
    target = args.output / "inputs"
    target.mkdir(exist_ok=args.resume)
    task_by_slug = {workspace_slug(paper["paper_id"]): paper for paper in tasks}
    for slug, paper in task_by_slug.items():
        paper_id = paper["paper_id"]
        catalog["tasks"][slug] = dict(benchmark_id=paper_id, public=True, practice=False,
                                      category=paper["problem_class"], formulation=paper["formulation_type"],
                                      benchmark_category=paper["category"], paper_title=paper["paper_title"],
                                      paper_source=paper["source_link"], references=objectives.get(paper_id, {}))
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

    def download(slug):
        try:
            return slug, prepare_task(task_by_slug[slug], target, holdout=args.holdout), None
        except subprocess.CalledProcessError as exc:
            remote = exc.cmd[-1]
            return slug, None, f"{remote}: {exc.stderr.decode(errors='replace').strip()}"
        except (ValueError, OSError, SyntaxError) as exc:
            return slug, None, str(exc)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        remaining = [slug for slug in task_by_slug if slug not in provenance["files"]]
        for slug, record, error in pool.map(download, remaining):
            if error:
                provenance["errors"][slug] = error
            else:
                provenance["files"][slug] = record
            print(slug, error or "READY", flush=True)
            dump(args.output / "provenance.json", provenance)
    provenance["complete"] = not provenance["errors"] and len(provenance["files"]) == len(tasks)
    dump(args.output / "provenance.json", provenance)
    return int(not provenance["complete"])


if __name__ == "__main__":
    raise SystemExit(main())
