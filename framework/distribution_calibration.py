"""Pin the case distribution and compare checked responses before discovery."""

from collections import Counter, defaultdict
from fractions import Fraction
import json
from math import ceil
from pathlib import Path
import re
from statistics import median

from discovery_gate import _finite_number, _group_rows, _safety_issues, _summarize_family, assess


ROW_FIELDS = ("case", "family", "stratum", "seed", "limit", "input_sha256")
SHA = re.compile(r"[0-9a-f]{64}")
PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


def _require(ok, message):
    if not ok:
        raise ValueError(f"distribution calibration: {message}")


def _text(value):
    return type(value) is str and bool(value.strip()) and value == value.strip()


def _sha(value):
    return type(value) is str and SHA.fullmatch(value) is not None


def stratum(row):
    family, group = row.get("family"), row.get("stratum")
    _require(_text(family) and _text(group), "expected family and stratum labels")
    return family, group


def _gain(base, trial, sense, metric, *, anchor=False):
    _require(_finite_number(base) and _finite_number(trial), "nonfinite response score")
    base, trial = Fraction(str(base)), Fraction(str(trial))
    if metric == "score_ratio":
        _require(base > 0 and trial > 0, "score ratios require positive scores and objectives")
        if anchor:
            result = 1 - base / trial
        else:
            result = 1 - (trial / base if sense == "minimize" else base / trial)
    else:
        result = (trial - base) * (1 if sense == "maximize" else -1) / max(1, abs(base))
    try:
        float(result)
    except OverflowError as error:
        raise ValueError("distribution calibration: response gain exceeds a finite number") from error
    return result


def _policy(policy):
    required = {"mode", "source", "strata"}
    _require(isinstance(policy, dict) and required <= policy.keys(),
             "expected mode, source and strata")
    mode, strata = policy["mode"], policy["strata"]
    _require(mode in ("structural", "public", "historical") and _text(policy["source"]),
             "expected an evidence mode and provenance")
    stratum_fields = {"family", "stratum"} | ({"features"} if mode == "structural" else set())
    _require(isinstance(strata, list) and strata and all(
        isinstance(row, dict) and row.keys() == stratum_fields for row in strata
    ), "expected a nonempty list of evidence strata")
    groups = {stratum(row) for row in strata}
    _require(len(groups) == len(strata), "duplicate evidence strata")
    if mode == "structural":
        _require(policy.keys() == required, "unexpected structural evidence fields")
        for group in strata:
            features = group["features"]
            _require(isinstance(features, list) and features, "missing structural features")
            for feature in features:
                _require(isinstance(feature, dict) and feature.keys() == {"path", "measure", "min", "max"}
                         and isinstance(feature["path"], list) and feature["path"]
                         and all(_text(part) for part in feature["path"])
                         and feature["measure"] in ("length", "number")
                         and _finite_number(feature["min"]) and _finite_number(feature["max"])
                         and feature["min"] <= feature["max"],
                         f"invalid structural feature for {group['family']}/{group['stratum']}")
        return groups

    numerical = required | {"sense", "profiles"}
    _require(numerical <= policy.keys() <= numerical | {"min_share"}
             and policy["sense"] in ("minimize", "maximize"),
             "numerical evidence requires profiles and an objective sense")
    if "min_share" in policy:
        share = policy["min_share"]
        _require(_finite_number(share) and Fraction(1, 2) <= Fraction(str(share)) <= 1,
                 "min_share must be a number from 0.5 to 1")
    profiles = policy["profiles"]
    _require(isinstance(profiles, list) and profiles, "missing target response profiles")
    profile_ids, profile_pairs = set(), set()
    evidence_digests, evidence_ids, scores = {}, {}, {}
    counts = []
    for profile in profiles:
        _require(isinstance(profile, dict) and profile.keys() == {
            "id", "baseline_sha256", "trial_sha256", "metric", "tolerance", "anchors"
        }, "invalid response profile fields")
        name = profile["id"]
        pair = (profile["baseline_sha256"], profile["trial_sha256"])
        _require(type(name) is str and PROFILE.fullmatch(name) and name not in profile_ids
                 and all(_sha(value) for value in pair) and pair[0] != pair[1]
                 and frozenset(pair) not in profile_pairs, "duplicate or invalid response profile pins")
        profile_ids.add(name)
        profile_pairs.add(frozenset(pair))
        tolerance, metric = profile["tolerance"], profile["metric"]
        _require(_finite_number(tolerance) and 0 < tolerance <= 0.05
                 and metric in ("score_ratio", "relative_objective"),
                 f"{name}: invalid response metric or tolerance (maximum 0.05)")
        anchors = profile["anchors"]
        _require(isinstance(anchors, list) and anchors, f"{name}: missing response anchors")
        seen, distinct_records = set(), set()
        by_group = Counter()
        for anchor in anchors:
            _require(isinstance(anchor, dict) and anchor.keys() == {
                "family", "stratum", "evidence_id", "evidence_sha256", "baseline", "trial"
            }, f"{name}: invalid response anchor fields")
            group = stratum(anchor)
            key, sha = anchor["evidence_id"], anchor["evidence_sha256"]
            _require(group in groups and _text(key) and _sha(sha) and key not in seen
                     and sha not in distinct_records
                     and evidence_ids.setdefault(sha, key) == key
                     and evidence_digests.setdefault(key, (sha, group)) == (sha, group),
                     f"{name}: invalid, duplicate or inconsistent response anchor")
            seen.add(key)
            distinct_records.add(sha)
            by_group[group] += 1
            _gain(anchor["baseline"], anchor["trial"], policy["sense"], metric, anchor=True)
            for solver, field in zip(pair, ("baseline", "trial")):
                value = anchor[field]
                _require(scores.setdefault((key, solver, metric), value) == value,
                         f"{name}: a solver's recorded response changes for {key}")
        _require(groups == by_group.keys(), f"{name}: response anchors do not cover every stratum")
        counts.append(by_group)
    if len(profiles) == 1:
        _require(all(count >= 2 for count in counts[0].values()),
                 "each stratum needs two evidence rows or two distinct response profiles")
    return groups


def signature(rows):
    """Canonical metadata for the ordered-independent identity of a panel."""
    _require(isinstance(rows, list) and rows, "expected a nonempty panel")
    entries, identities, seen = [], {}, set()
    for row in rows:
        _require(isinstance(row, dict), "invalid panel row")
        labels = stratum(row)
        case, seed, limit, sha = (row.get(key) for key in ("case", "seed", "limit", "input_sha256"))
        _require(_text(case) and type(seed) is int and type(limit) is int and limit > 0 and _sha(sha),
                 "invalid case, seed, limit or input digest")
        _require((case, seed) not in seen and
                 identities.setdefault(("case", case), (*labels, limit, sha)) == (*labels, limit, sha)
                 and identities.setdefault(("input", sha), case) == case,
                 "duplicate or aliased case input or inconsistent case metadata")
        seen.add((case, seed))
        entries.append({key: row[key] for key in ROW_FIELDS})
    return sorted(entries, key=lambda row: (row["case"], row["seed"]))


def manifest(checker_sha256, policy, panels, observations=None, content=None):
    """Validate panel coverage and independence without opening reserved inputs."""
    groups = _policy(policy)
    _require(_sha(checker_sha256) and isinstance(panels, dict), "expected checker and panel registry")
    _require({"calibration:0", "failure:1", "holdout:0"} <= panels.keys(),
             "need independent calibration, failure and holdout panels")
    committed = {}
    membership = {}
    for key, rows in panels.items():
        _require(type(key) is str and (key in {"calibration:0", "failure:1", "holdout:0"}
                 or re.fullmatch(r"(development|challenge):[1-9][0-9]*", key)),
                 f"invalid panel name {key!r}")
        entries = signature(rows)
        for row in entries:
            _require(membership.setdefault(row["input_sha256"], key) == key,
                     "input reused across panels")
        committed[key] = entries

    floor = 1 if policy["mode"] == "structural" else 2
    budgets = {}
    for key in ("calibration:0", "failure:1", "holdout:0"):
        coverage = defaultdict(set)
        by_budget = defaultdict(set)
        for row in committed[key]:
            group = stratum(row)
            coverage[group].add(row["input_sha256"])
            if group in groups:
                by_budget[(*group, row["limit"])].add(row["input_sha256"])
        budgets[key] = by_budget
        if key == "calibration:0":
            _require(coverage.keys() <= groups, "calibration inputs must belong to declared strata")
        if key == "failure:1":
            _require(bool(coverage.keys() & groups), "failure panel has no calibrated strata")
            continue
        for group in sorted(groups):
            _require(len(coverage[group]) >= floor,
                     f"{key} lacks independent inputs for {group[0]}/{group[1]}")
    for key in ("calibration:0", "holdout:0"):
        for family, group, limit in sorted(budgets["failure:1"]):
            _require(len(budgets[key][(family, group, limit)]) >= floor,
                     f"{key} lacks independently matched inputs for {family}/{group} at {limit}s")

    result = {"schema": 1, "checker_sha256": checker_sha256, "policy": policy, "panels": committed}
    if observations is not None:
        verify_structure(policy, committed["calibration:0"], observations)
        result["observations"] = observations
    if content is not None:
        verify_content(committed["calibration:0"], content)
        result["content_sha256"] = content
    return result


def verify_structure(policy, rows, observations):
    """Recheck saved measurements against the feature rules and exact panel input pins."""
    rules = {stratum(group): group["features"] for group in policy["strata"]}
    expected = {row["input_sha256"]: stratum(row) for row in rows if stratum(row) in rules}
    _require(isinstance(observations, dict) and observations.keys() == expected.keys(),
             "structural observations differ from the calibrated input panel")
    for sha, group in expected.items():
        values, features = observations[sha], rules[group]
        _require(isinstance(values, list) and len(values) == len(features),
                 f"missing structural measurements for {group[0]}/{group[1]}")
        for feature, value in zip(features, values):
            _require(_finite_number(value) and feature["min"] <= value <= feature["max"]
                     and (feature["measure"] != "length" or (type(value) is int and value >= 0)),
                     f"structural feature {'.'.join(feature['path'])} outside the expected range "
                     f"for {group[0]}/{group[1]}")


def _input(bank_path, row):
    from discovery import digest, strict_object
    from discovery_replay import _file

    source = _file(row.get("path"), "calibration input", bank_path.parent)
    raw = source.read_bytes()
    _require(digest(raw) == row["input_sha256"], f"calibration input differs from pin: {row['case']}")
    value = json.loads(raw, object_pairs_hook=strict_object)
    _require(isinstance(value, dict), f"calibration input must contain a JSON object: {row['case']}")
    return value


def verify_content(rows, content):
    """Validate one normalized JSON digest per distinct pinned file."""
    _require(isinstance(content, dict) and set(content) == {row["input_sha256"] for row in rows}
             and all(_sha(value) for value in content.values()),
             "normalized input digests differ from the calibrated panel")
    _require(len(set(content.values())) == len(content), "equivalent JSON inputs in the same panel")


def _observe(bank_path, policy, rows):
    from discovery import digest, encode

    structural = policy["mode"] == "structural"
    rules = {stratum(group): group["features"] for group in policy["strata"]} if structural else {}
    observations, content = {}, {}
    for row in rows:
        group, sha = stratum(row), row["input_sha256"]
        if sha in content:
            continue
        obj = _input(bank_path, row)
        content[sha] = digest(encode(obj))
        if group not in rules:
            continue
        values = []
        for feature in rules[group]:
            value = obj
            for part in feature["path"]:
                _require(isinstance(value, dict) and part in value,
                         f"missing structural feature {'.'.join(feature['path'])} for {row['case']}")
                value = value[part]
            if feature["measure"] == "length":
                _require(isinstance(value, (list, dict)),
                         f"structural feature {'.'.join(feature['path'])} must be a list or object")
                value = len(value)
            values.append(value)
        observations[sha] = values
    verify_content(rows, content)
    result = {"content_sha256": content}
    if structural:
        verify_structure(policy, rows, observations)
        result["structural_features"] = observations
    return result


def observe_panel(bank_path, data, panel):
    """Check current inputs from an opened panel, never from another split."""
    from discovery import read

    rows = read(bank_path)["panels"][panel]
    _require(signature(rows) == data["panels"][panel], f"changed panel registry for {panel}")
    return _observe(bank_path, data["policy"], rows)


def read_bank(path):
    """Commit the registry and verify only the checker and calibration input bytes."""
    from discovery import read
    from discovery_replay import _file, _sha as file_sha

    bank = read(path)
    _require(isinstance(bank, dict), "invalid calibration bank")
    checker = _file(bank.get("checker"), "checker", path.parent)
    data = manifest(file_sha(checker), bank.get("distribution_calibration"), bank.get("panels"))
    _require(data["policy"]["mode"] == "structural" or "min_share" in data["policy"],
             "numerical calibration needs min_share fixed in the bank before any run; "
             "only manifests recorded without it verify under the earlier rule")
    paths = {}
    for key, rows in bank["panels"].items():
        for row in rows:
            value = row.get("path")
            _require(_text(value) and not Path(value).is_absolute(), "invalid panel input path")
            absolute = (path.parent / value).resolve()
            _require(absolute.is_relative_to(path.parent) and absolute != checker,
                     "panel input path escapes its bank or aliases the checker")
            _require(paths.setdefault(absolute, (key, row["input_sha256"]))
                     == (key, row["input_sha256"]), "input path reused across panels")
            _require(row.get("split", key.split(":")[0]) == key.split(":")[0], "incorrect panel split")
    evidence = _observe(path, data["policy"], bank["panels"]["calibration:0"])
    data["content_sha256"] = evidence["content_sha256"]
    if data["policy"]["mode"] == "structural":
        data["observations"] = evidence["structural_features"]
    return data


def prepare(data, config):
    """Check a canonical manifest against campaign policy before paired runs."""
    from discovery import digest, encode, panel_signature

    block = config.get("distribution_calibration")
    _require(isinstance(block, dict) and {"bank", "sha256"} <= block.keys()
             and block.keys() <= {"bank", "sha256", "solvers"}
             and _text(block["bank"]) and Path(block["bank"]).is_absolute() and _sha(block["sha256"]),
             "a pinned distribution_calibration bank is required")
    _require(isinstance(data, dict), "missing distribution manifest")
    policy = data.get("policy")
    _require(isinstance(policy, dict) and (("observations" in data) == (policy.get("mode") == "structural")),
             "structural observations are required in structural mode")
    _require("content_sha256" in data, "missing verified calibration input digests")
    rebuilt = manifest(data.get("checker_sha256"), policy, data.get("panels"),
                       data.get("observations"), data["content_sha256"])
    _require(data == rebuilt and digest(encode(data)) == block["sha256"],
             "distribution manifest differs from its pin")
    _require(data["checker_sha256"] == config.get("checker_sha256"), "checker differs from calibration")
    policy, panels = data["policy"], data["panels"]
    _require(digest(encode(panel_signature(panels["failure:1"])))
             == config["failure_discovery"]["panel_sha256"], "unplanned failure panel")
    for key, size in config.get("panel_sizes", {}).items():
        _require(key in panels and type(size) is int and len(panels[key]) == size,
                 f"{key} differs from the calibrated panel size")
    for key, sha in config.get("panel_sha256", {}).items():
        _require(key in panels and digest(encode(panel_signature(panels[key]))) == sha,
                 f"{key} differs from the calibrated panel pin")
    solvers = block.get("solvers", {})
    _require(isinstance(solvers, dict) and solvers.keys() == {p["id"] for p in policy.get("profiles", [])},
             "configure exactly the pinned calibration solver pairs")
    for name, paths in solvers.items():
        _require(isinstance(paths, dict) and paths.keys() == {"base", "trial"}
                 and all(_text(path) for path in paths.values()), f"{name}: invalid calibration solver paths")
    _require(policy.get("sense", config.get("gate", {}).get("sense", "minimize"))
             == config.get("gate", {}).get("sense", "minimize"),
             "historical objective sense differs from the campaign")
    if policy["mode"] != "structural":
        panel_cpus = config.get("panel_cpus", {})
        _require(isinstance(panel_cpus, dict), "invalid panel CPU allocations")
        widths = [panel_cpus.get(panel, config.get("cpus", 1))
                  for panel in ("calibration:0", "failure:1", "holdout:0")]
        _require(all(type(width) is int and width in (1, 2) for width in widths)
                 and len(set(widths)) == 1,
                 "numerical calibration, failure and holdout require the same CPU width")
    return data


def _samples(profile, rows, sense, keep):
    """Checked per-input gains of one solver pair, and the count of unusable pairs per stratum."""
    _group_rows(rows)
    signature(rows)
    samples = defaultdict(lambda: defaultdict(list))
    invalid = Counter()
    for row in rows:
        group = stratum(row)
        if group not in keep:
            continue
        if any(_safety_issues(row[arm], row["limit"]) for arm in ("base", "trial")):
            invalid[group] += 1
            continue
        try:
            gain = _gain(row["base"]["cost"], row["trial"]["cost"], sense, profile["metric"])
        except ValueError:
            # A checked objective outside the metric's domain cannot calibrate. Record a rejection.
            invalid[group] += 1
            continue
        samples[group][row["input_sha256"]].append(gain)
    return samples, invalid


def _share_needed(share, count):
    return ceil(Fraction(str(share)) * count)


def compare(profile, rows, sense, *, groups=None, min_share=None):
    """Compare checked per-input responses with evidence anchors for one pinned solver pair.

    Without ``min_share`` every local input must lie in the historical range plus tolerance
    (the rule of the first manifests). With it, that share of the inputs must, rounded up, and
    the median, direction and coverage of the range are judged on those inputs only, so an
    excluded outlier can neither cover the range nor move the median.
    """
    _require(sense in ("minimize", "maximize")
             and profile["metric"] in ("score_ratio", "relative_objective"),
             "invalid response sense or metric")
    _group_rows(rows)
    signature(rows)
    anchors = defaultdict(list)
    for anchor in profile["anchors"]:
        anchors[stratum(anchor)].append(
            _gain(anchor["baseline"], anchor["trial"], sense, profile["metric"], anchor=True)
        )
    samples, invalid = _samples(profile, rows, sense, anchors.keys())

    tolerance = Fraction(str(profile["tolerance"]))
    results = []
    for group in sorted(anchors if groups is None else groups):
        expected = anchors[group]
        observed = [median(values) for values in samples[group].values()]
        expected_center = median(expected)
        observed_center = median(observed) if observed else None
        low, high = min(expected), max(expected)
        reasons = []
        if invalid[group]:
            reasons.append("unusable paired response")
        if len(observed) < 2:
            reasons.append("fewer than two independent checked cases")
        kept = [value for value in observed if low - tolerance <= value <= high + tolerance]
        inside = len(kept)
        needed = len(observed) if min_share is None else _share_needed(min_share, len(observed))
        if inside < needed:
            reasons.append("a local response lies outside the historical range and tolerance"
                           if min_share is None else
                           f"only {inside} of {len(observed)} local responses lie inside the historical "
                           f"range and tolerance; the fixed share needs {needed}")
        shape = observed if min_share is None else kept
        center = observed_center if min_share is None else (median(kept) if kept else None)
        if center is not None and abs(center - expected_center) > tolerance:
            reasons.append("local median response does not match the historical median")
        if shape and (min(shape) > low + tolerance or max(shape) < high - tolerance):
            reasons.append("local responses do not cover the historical response range")
        if shape and ((low > 0 and center <= 0) or (high < 0 and center >= 0)):
            reasons.append("local responses miss the historical direction of change")
        result = dict(family=group[0], stratum=group[1], cases=len(observed),
                      evidence_rows=len(expected), expected_range=[float(low), float(high)],
                      expected_median=float(expected_center),
                      observed_median=float(observed_center) if observed else None,
                      observed_range=[float(min(observed)), float(max(observed))] if observed else None,
                      reasons=reasons, match=not reasons)
        if min_share is not None:
            result.update(in_range=inside, in_range_needed=needed,
                          in_range_median=float(center) if kept else None)
        results.append(result)
    return dict(profile=profile["id"], match=bool(results) and all(r["match"] for r in results),
                strata=results)


def joint(policy, rows_by_profile):
    """Check each local input's response vector against single historical records.

    Applies only to policies with ``min_share`` and two or more profiles. A historical record is
    an evidence ID that anchors every profile. A local input matches when, on every profile, its
    median response lies within that profile's tolerance of one and the same record. The fixed
    share of the distinct inputs per stratum must match. Strata without such a record report
    that their pairing cannot be checked and rely on the per-profile comparisons.
    """
    profiles = policy.get("profiles", [])
    if "min_share" not in policy or len(profiles) < 2:
        return None
    sense, share = policy["sense"], policy["min_share"]
    _require(isinstance(rows_by_profile, dict) and rows_by_profile.keys() == {p["id"] for p in profiles},
             "joint calibration needs the rows of every response profile")
    records = defaultdict(dict)
    medians, tolerances = {}, {}
    for profile in profiles:
        name = profile["id"]
        tolerances[name] = Fraction(str(profile["tolerance"]))
        for anchor in profile["anchors"]:
            records[(stratum(anchor), anchor["evidence_id"])][name] = _gain(
                anchor["baseline"], anchor["trial"], sense, profile["metric"], anchor=True)
        samples, _ = _samples(profile, rows_by_profile[name], sense,
                              {stratum(row) for row in policy["strata"]})
        medians[name] = {group: {sha: median(values) for sha, values in inputs.items()}
                         for group, inputs in samples.items()}
    names = [profile["id"] for profile in profiles]
    results = []
    for group in sorted(stratum(row) for row in policy["strata"]):
        complete = [vector for (where, _), vector in sorted(records.items())
                    if where == group and len(vector) == len(names)]
        inputs = sorted(set().union(*(medians[name].get(group, {}).keys() for name in names)))
        matched = 0
        for sha in inputs:
            vector = [medians[name].get(group, {}).get(sha) for name in names]
            if None in vector:
                continue
            matched += any(all(abs(value - record[name]) <= tolerances[name]
                               for name, value in zip(names, vector)) for record in complete)
        reasons = []
        needed = _share_needed(share, len(inputs))
        if complete:
            if len(inputs) < 2:
                reasons.append("fewer than two independent checked cases")
            if matched < needed:
                reasons.append(f"only {matched} of {len(inputs)} local inputs reproduce one historical "
                               f"record on every profile; the fixed share needs {needed}")
        results.append(dict(family=group[0], stratum=group[1], records=len(complete),
                            cases=len(inputs), matched=matched if complete else None,
                            needed=needed if complete else None, checked=bool(complete),
                            reasons=reasons, match=not reasons))
    return dict(profiles=names, min_share=share, match=all(r["match"] for r in results),
                strata=results)


def assess_matched(rows, witnesses, policy, *, complete):
    """Apply the paired quality gate to the relevant inputs and check coverage."""
    required = {(*stratum(w), w["limit"]) for w in witnesses}
    _require(required, "no witnessed strata")
    groups = defaultdict(list)
    covered = set()
    for row in rows:
        key = (*stratum(row), row["limit"])
        if key in required:
            groups[key].append(row)
            if not any(_safety_issues(row[arm], row["limit"]) for arm in ("base", "trial")):
                covered.add(key)
    missing = [dict(family=family, stratum=group, limit=limit)
               for family, group, limit in sorted(required - covered)]
    gate = assess([row for group in groups.values() for row in group],
                  **(policy | {"min_families": 1}))
    regressed = []
    loss_limit = min(Fraction(1, 200), Fraction(str(policy.get("max_loss", 0.02))))
    direction = 1 if policy.get("sense", "minimize") == "maximize" else -1
    for (family, group, limit), matched in sorted(groups.items()):
        summary, _ = _summarize_family(matched, direction)
        if summary["mean_gain"] is not None and summary["mean_gain"] < -loss_limit:
            regressed.append(dict(family=family, stratum=group, limit=limit,
                                  mean_gain=float(summary["mean_gain"])))
    promote = bool(covered) and gate["promote"] and not regressed and (not complete or not missing)
    return dict(promote=promote, missing=missing, regressed=regressed, gate=gate)


def assess_holdout(rows, witnesses, policy):
    """Require independent comparable inputs in every witnessed holdout stratum."""
    return assess_matched(rows, witnesses, policy, complete=True)
