"""Verify the paired ledger and publish exact coverage and timing summaries."""

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import statistics
import sys

from checker import check
from run import LIMITS, design, generate


def verify(directory):
    manifest = json.loads((directory / "manifest.json").read_bytes())
    expected = {row["id"]: row for row in design()}
    assert manifest["design"] == list(expected.values())
    pairs = defaultdict(dict)
    with (directory / "runs.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            assert row["arm"] in ("candidate", "control")
            assert row["arm"] not in pairs[row["id"]], row["id"]
            pairs[row["id"]][row["arm"]] = row
    assert pairs.keys() == expected.keys()
    summary = {"matched_pairs": 0, "score_mismatches": [], "failures": [], "by_stratum": [],
               "aggregate_peak_rss": {}, "candidate_rss_higher_pairs": 0,
               "candidate_rss_delta_bytes_range": None,
               "identical_assembled_solvers": (
                   manifest["hashes"]["candidate"]["solver"] == manifest["hashes"]["control"]["solver"])}
    rss_deltas = []
    strata = defaultdict(list)
    fixture_hashes = set()
    for number, (key, case) in enumerate(expected.items()):
        arms = pairs[key]
        assert arms.keys() == {"candidate", "control"}, key
        instance = generate(case)
        payload = json.dumps(instance, separators=(",", ":")) + "\n"
        fixture_hash = hashlib.sha256(payload.encode()).hexdigest()
        assert fixture_hash not in fixture_hashes, key
        fixture_hashes.add(fixture_hash)
        for arm, row in arms.items():
            assert all(row[field] == value for field, value in case.items()), (key, arm)
            assert row["fixture_sha256"] == fixture_hash, (key, arm)
            assert row["pair_position"] == (number + (arm == "control")) % 2, (key, arm)
            strata[arm, case["limit"], case["family"]].append(row)
            if not row["pass"]:
                summary["failures"].append((key, arm))
                continue
            for witness in (row["expected_floor_witness"], row["final_witness"]):
                report = check(instance, witness)
                assert report["feasible"] and report["computed_objective_value"] == witness["objective_value"]
            assert row["score"] == row["final_witness"]["objective_value"], (key, arm)
        candidate, control = arms["candidate"], arms["control"]
        if candidate.get("score") != control.get("score"):
            summary["score_mismatches"].append(key)
        if candidate["pass"] and control["pass"]:
            rss_deltas.append(candidate["peak_child_group_rss"] - control["peak_child_group_rss"])
        summary["matched_pairs"] += 1
    for (arm, limit, family), rows in sorted(strata.items()):
        good = [row for row in rows if row["pass"]]
        block = dict(arm=arm, limit=limit, family=family, total=len(rows), passed=len(good))
        if good:
            block.update(max_peak_rss_bytes=max(r["peak_child_group_rss"] for r in good),
                         min_hard_margin_s=min(r["hard_margin_s"] for r in good),
                         max_elapsed_s=max(r["elapsed"] for r in good),
                         median_elapsed_s=statistics.median(r["elapsed"] for r in good),
                         max_first_publish_s=max(next(e["elapsed"] for e in r["events"]
                                                      if e["event"] == "published") for r in good))
            peaks = summary["aggregate_peak_rss"]
            peaks[arm] = max(peaks.get(arm, 0), block["max_peak_rss_bytes"])
        summary["by_stratum"].append(block)
    summary["acceptance_by_arm_and_limit"] = {
        arm: {limit: sum(row["passed"] for row in summary["by_stratum"]
                         if row["limit"] == limit and row["arm"] == arm)
              for limit in LIMITS} for arm in ("candidate", "control")}
    summary["candidate_rss_higher_pairs"] = Counter(d > 0 for d in rss_deltas)[True]
    if rss_deltas:
        summary["candidate_rss_delta_bytes_range"] = [min(rss_deltas), max(rss_deltas)]
    return summary


if __name__ == "__main__":
    print(json.dumps(verify(Path(sys.argv[1])), indent=2))
