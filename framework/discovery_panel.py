"""Audit matched discovery panels and report structural and observed stage coverage."""

from collections import defaultdict
from fractions import Fraction
import math
import re


_PARTITIONS = ("control", "development", "confirmation")
_VARIANTS = ("anchor", "contrast")
_MATCH_FIELDS = ("parent", "family", "scale", "partition")
_CASE_FIELDS = {
    "case", "family", "parent", "pair", "variant", "partition", "scale",
    "input_sha256", "content_sha256", "features",
}
_POLICY_FIELDS = {
    "invariants", "changes", "public_targets", "required_scales", "min_parents",
    "required_regimes", "required_stages", "excluded_sha256",
}
_REGIME_FIELDS = {"name", "partition", "scale", "feature", "min", "max", "min_parents", "stages"}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _object(value, fields, label):
    _require(isinstance(value, dict) and value.keys() == fields,
             f"{label} must contain exactly {', '.join(sorted(fields))}")


def _name(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _names(value, label):
    _require(isinstance(value, list) and all(map(_name, value)) and len(value) == len(set(value)),
             f"{label} must be a list of distinct nonempty names")


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _features(value, label):
    _require(isinstance(value, dict) and all(_name(key) and _number(number) for key, number in value.items()),
             f"{label} must map feature names to finite numbers")


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value) is not None


def _case_index(cases):
    _require(isinstance(cases, list), "cases must be a list")
    indexed, owners, parents = {}, {}, {}
    for row in cases:
        _object(row, _CASE_FIELDS, "case")
        name = row["case"]
        _require(_name(name), "case ID must be a nonempty name")
        _require(name not in indexed, f"duplicate case ID {name!r}")
        for field in ("family", "parent", "scale"):
            _require(_name(row[field]), f"case {name!r} has an invalid {field}")
        partition = row["partition"]
        _require(partition in _PARTITIONS, f"case {name!r} has an invalid partition")
        pair, variant = row["pair"], row["variant"]
        unpaired = "control" if partition == "control" else "single"
        _require((_name(pair) and variant in _VARIANTS) or (pair == "" and variant == unpaired),
                 f"case {name!r} must belong to a matched pair or be an unpaired {unpaired}")
        _features(row["features"], f"case {name!r} features")
        for field in ("input_sha256", "content_sha256"):
            value = row[field]
            _require(_hash(value), f"case {name!r} has an invalid {field}")
            owner = owners.setdefault(value.lower(), name)
            _require(owner == name, f"duplicate digest for cases {owner!r} and {name!r}")
        parent = row["parent"]
        _require(parents.setdefault(parent, partition) == partition,
                 f"parent {parent!r} is reused across partitions")
        indexed[name] = row
    return indexed


def _validate_policy(policy):
    _object(policy, _POLICY_FIELDS, "policy")
    _names(policy["invariants"], "invariants")
    changes = policy["changes"]
    _require(isinstance(changes, dict) and all(_name(pair) and _name(feature) for pair, feature in changes.items()),
             "changes must map pair IDs to feature names")
    _require(set(changes.values()).isdisjoint(policy["invariants"]),
             "a declared change cannot also be an invariant")

    targets = policy["public_targets"]
    _require(isinstance(targets, list), "public_targets must be a list")
    for target in targets:
        _object(target, {"features", "normalizers"}, "public target")
        _features(target["features"], "public target features")
        _features(target["normalizers"], "public target normalizers")
        _require(target["features"] and target["normalizers"].keys() == target["features"].keys()
                 and all(value > 0 for value in target["normalizers"].values()),
                 "public target requires a positive normalizer for each declared feature")

    for field in ("required_scales", "required_stages", "min_parents"):
        setting = policy[field]
        _require(isinstance(setting, dict) and set(setting).issubset(_PARTITIONS),
                 f"{field} must be keyed by panel partition")
        for partition, value in setting.items():
            label = f"{field}.{partition}"
            if field == "min_parents":
                _require(type(value) is int and value >= 0, f"{label} must be a nonnegative integer")
            else:
                _names(value, label)

    regimes = policy["required_regimes"]
    _require(isinstance(regimes, list), "required_regimes must be a list")
    regime_names = set()
    for regime in regimes:
        _object(regime, _REGIME_FIELDS, "regime")
        name = regime["name"]
        _require(_name(name) and name not in regime_names, "regime name must be nonempty and unique")
        regime_names.add(name)
        _require(regime["partition"] in _PARTITIONS and _name(regime["scale"]) and _name(regime["feature"]),
                 f"regime {name!r} requires a partition, scale and feature")
        lower, upper = regime["min"], regime["max"]
        _require((lower is None or _number(lower)) and (upper is None or _number(upper))
                 and (lower is not None or upper is not None)
                 and (lower is None or upper is None or lower <= upper),
                 f"regime {name!r} requires an ordered interval with at least one finite bound")
        _require(type(regime["min_parents"]) is int and regime["min_parents"] > 0,
                 f"regime {name!r} requires a positive min_parents")
        _names(regime["stages"], f"regime {name!r} stages")

    exclusions = policy["excluded_sha256"]
    _require(isinstance(exclusions, list) and all(map(_hash, exclusions)),
             "excluded_sha256 must be a list of SHA-256 digests")
    excluded = {value.lower() for value in exclusions}
    _require(len(excluded) == len(exclusions), "excluded_sha256 contains duplicate digests")
    return excluded


def _pair_report(cases, policy, issues):
    groups = defaultdict(list)
    for row in cases.values():
        if row["pair"]:
            groups[row["pair"]].append(row)
    changes = policy["changes"]
    for pair in sorted(changes.keys() - groups.keys()):
        issues.append(f"declared pair {pair!r} has no cases")

    report = {}
    for pair, rows in sorted(groups.items()):
        problems = []
        variants = {variant: [row for row in rows if row["variant"] == variant] for variant in _VARIANTS}
        record = {
            "variants": {variant: sorted(row["case"] for row in members) for variant, members in variants.items()},
            "declared_change": changes.get(pair),
            "changed_features": [],
        }
        for field in _MATCH_FIELDS:
            values = {row[field] for row in rows}
            record[field] = next(iter(values)) if len(values) == 1 else None
            if len(values) > 1:
                problems.append(f"variants disagree on {field}")
        if pair not in changes:
            problems.append("no changed feature was declared")
        if any(len(members) != 1 for members in variants.values()):
            problems.append("requires exactly one anchor and one contrast")
        else:
            anchor, contrast = (variants[variant][0]["features"] for variant in _VARIANTS)
            shared_features = anchor.keys() & contrast.keys()
            changed = {feature for feature in shared_features if anchor[feature] != contrast[feature]}
            record["changed_features"] = sorted(changed)
            if anchor.keys() != contrast.keys():
                problems.append("variants have different descriptor fields")
            if not shared_features - changed:
                problems.append("has no unchanged measured descriptor")
            for feature in sorted(policy["invariants"]):
                if feature not in shared_features:
                    problems.append(f"missing invariant {feature!r}")
                elif feature in changed:
                    problems.append(f"changed invariant {feature!r}")
            if pair in changes and changed != {changes[pair]}:
                problems.append(f"must change exactly the declared feature {changes[pair]!r}")
        issues.extend(f"pair {pair!r} {problem}" for problem in problems)
        record["valid"] = not problems
        report[pair] = record
    return report


def _similarity(cases, targets, excluded, issues):
    similarity, compared = {}, []
    for name, row in sorted(cases.items()):
        similarity[name] = 0.0
        if name in excluded or not targets:
            continue
        features = row["features"]
        scores = []
        for target in targets:
            wanted = target["features"]
            if wanted.keys() <= features.keys():
                # Use exact arithmetic to preserve signed differences and avoid overflow.
                distance = sum(abs(Fraction(features[key]) - Fraction(value)) / Fraction(target["normalizers"][key])
                               for key, value in wanted.items()) / len(wanted)
                scores.append(float(1 / (1 + distance)))
        if scores:
            similarity[name] = max(scores)
            compared.append(name)
        else:
            issues.append(f"case {name!r} lacks the descriptors for a public similarity target")
    return similarity, compared


def _case_names(rows):
    return sorted(row["case"] for row in rows)


def _parents(rows):
    return sorted({row["parent"] for row in rows})


def _scales(rows):
    scales = defaultdict(set)
    for row in rows:
        scales[row["scale"]].add(row["parent"])
    return {scale: sorted(parents) for scale, parents in sorted(scales.items())}


def _measured(rows, stages, required):
    return [row for row in rows if stages.get(row["case"]) and required <= set(stages[row["case"]])]


def _partition_coverage(rows, policy, partition, stages, issues):
    coverage = dict(cases=_case_names(rows), parents=_parents(rows), scales=_scales(rows),
                    stages=None, measured_cases=None, measured_parents=None, measured_scales=None)
    active_parents, active_scales = coverage["parents"], coverage["scales"]
    required = set(policy["required_stages"].get(partition, ()))
    phase = "designed"
    if stages is not None:
        phase = "measured"
        observed = defaultdict(list)
        for row in rows:
            name = row["case"]
            actual = stages.get(name, ())
            for stage in actual:
                observed[stage].append(name)
            missing = required.difference(actual)
            if missing:
                issues.append(f"case {name!r} is missing required stages: {', '.join(sorted(missing))}")
        if required and not rows:
            issues.append(f"partition {partition!r} has no cases for its required stages")
        measured = _measured(rows, stages, required)
        active_parents, active_scales = _parents(measured), _scales(measured)
        coverage.update(stages={stage: sorted(ids) for stage, ids in sorted(observed.items())},
                        measured_cases=_case_names(measured), measured_parents=active_parents,
                        measured_scales=active_scales)
    minimum = policy["min_parents"].get(partition, 0)
    if len(active_parents) < minimum:
        issues.append(f"partition {partition!r} needs {minimum} distinct {phase} parents, has {len(active_parents)}")
    for scale in sorted(policy["required_scales"].get(partition, ())):
        if scale not in active_scales:
            issues.append(f"partition {partition!r} lacks {phase} coverage for scale {scale!r}")
    return coverage


def _regime_coverage(rows, policy, regime, stages, issues):
    name, partition = regime["name"], regime["partition"]
    feature, lower, upper = regime["feature"], regime["min"], regime["max"]
    matched = []
    for row in rows:
        if row["scale"] != regime["scale"]:
            continue
        value = row["features"].get(feature)
        if value is None:
            issues.append(f"case {row['case']!r} lacks feature {feature!r} for regime {name!r}")
        elif (lower is None or lower <= value) and (upper is None or value <= upper):
            matched.append(row)
    active_parents = _parents(matched)
    coverage = dict(cases=_case_names(matched), parents=active_parents, measured_cases=None, measured_parents=None)
    phase = "designed"
    if stages is not None:
        phase = "measured"
        required = set(regime["stages"]).union(policy["required_stages"].get(partition, ()))
        measured = _measured(matched, stages, required)
        active_parents = _parents(measured)
        coverage.update(measured_cases=_case_names(measured), measured_parents=active_parents)
    minimum = regime["min_parents"]
    if len(active_parents) < minimum:
        issues.append(f"regime {name!r} needs {minimum} distinct {phase} parents, has {len(active_parents)}")
    return coverage


def audit(cases, policy, stages=None):
    """Audit JSON records for a proposed panel or its measured stage coverage.

    An unpaired control has an empty pair ID and variant ``control``, any other
    unpaired draw the variant ``single``. Matched pairs have one anchor and one
    contrast. Case identities, input digests and canonical content digests are
    validated across the whole panel.

    The policy declares invariant feature names, one changed feature per
    pair, and public targets with feature values and positive normalizers.
    Every pair must have at least one unchanged measured descriptor.
    Similarity is the best inverse of one plus the mean normalized absolute
    difference among comparable targets. ``similarity_compared`` identifies
    which cases had a comparison. Scores never inform coverage or readiness.

    ``required_scales``, ``required_stages`` and ``min_parents`` are keyed by
    partition. A regime names its partition, scale, feature, inclusive bounds
    (null for an open end), minimum distinct parents and required stages.
    ``excluded_sha256`` lists reserved raw or canonical digests.

    Supply actual stages as a case-to-list mapping for a measured audit.
    An absent case or an empty list supplies no measured coverage. A measured
    case must reach the required stages in its partition and the stages of
    each regime to which it contributes. Policy omissions, failed matches,
    exclusions and coverage gaps make the audit unready. Malformed records
    and ambiguous case identities raise ValueError.
    """
    indexed = _case_index(cases)
    excluded_hashes = _validate_policy(policy)
    if stages is not None:
        _require(isinstance(stages, dict) and stages.keys() <= indexed.keys(),
                 "stages must map known case IDs to lists of observed stages")
        for name, observed in stages.items():
            _names(observed, f"case {name!r} observed stages")

    issues = [] if indexed else ["panel has no cases"]
    excluded = set()
    by_partition = {partition: [] for partition in _PARTITIONS}
    for name, row in sorted(indexed.items()):
        if row["input_sha256"].lower() in excluded_hashes or row["content_sha256"].lower() in excluded_hashes:
            excluded.add(name)
            issues.append(f"case {name!r} matches an excluded digest")
        else:
            by_partition[row["partition"]].append(row)
    pairs = _pair_report(indexed, policy, issues)
    similarity, compared = _similarity(indexed, policy["public_targets"], excluded, issues)
    partitions = {key: _partition_coverage(rows, policy, key, stages, issues)
                  for key, rows in by_partition.items()}
    regimes = {regime["name"]: _regime_coverage(by_partition[regime["partition"]], policy, regime, stages, issues)
               for regime in sorted(policy["required_regimes"], key=lambda item: item["name"])}
    return dict(ready=not issues, issues=issues, similarity=similarity, pairs=pairs,
                coverage=dict(phase="design" if stages is None else "measured", partitions=partitions,
                              regimes=regimes, excluded=sorted(excluded), similarity_compared=compared))
