"""Offline analysis for matched VRPDDP fragment races and checkpoint covers."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
from statistics import mean, median


ARMS = ("d", "s", "f", "r", "g", "u")
DURATIONS = (500, 2000)


def _string(record, field):
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value


def _integer(record, field, minimum):
    value = record.get(field)
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer >= {minimum}")
    return value


def _boolean(record, field):
    value = record.get(field)
    if type(value) is not bool:
        raise ValueError(f"{field} must be boolean")
    return value


def _covers(record, size):
    for field in ("early", "middle", "full"):
        routes = record.get(field)
        if not isinstance(routes, list) or any(
            not isinstance(route, list) or not route for route in routes
        ):
            raise ValueError(f"{field} must be a list of nonempty service lists")
        services = [service for route in routes for service in route]
        if any(type(service) is not int for service in services) or sorted(services) != list(
            range(1, 2 * size + 1)
        ):
            raise ValueError(f"{field} must cover services 1 through {2 * size} exactly once")
        yield routes


def _fragments(routes, length, size):
    for route in routes:
        for start in range(len(route) - length + 1):
            fragment = tuple(route[start:start + length])
            if len({(service - 1) % size for service in fragment}) > 1:
                yield fragment


def persistence(records):
    """Return pooled counts and means weighted equally over comparable inputs."""
    rows = {length: {"all_routes": {}, "changed_routes": {}} for length in (2, 3, 4)}
    cases = set()
    for record in records:
        case = _string(record, "case")
        if case in cases:
            raise ValueError(f"duplicate case {case}")
        cases.add(case)
        size = _integer(record, "size", 1)
        early, middle, full = _covers(record, size)
        full_memberships = {frozenset(route) for route in full}
        changed = [route for route in middle if frozenset(route) not in full_memberships]
        for length, groups in rows.items():
            previous = set(_fragments(early, length, size))
            final = set(_fragments(full, length, size))
            for label, routes in (("all_routes", middle), ("changed_routes", changed)):
                fragments = set(_fragments(routes, length, size))
                recurring, new = fragments & previous, fragments - previous
                groups[label][case] = {
                    "recurring": len(recurring),
                    "recurring_retained": len(recurring & final),
                    "new": len(new),
                    "new_retained": len(new & final),
                }
    if not cases:
        raise ValueError("empty persistence input")
    for groups in rows.values():
        for label, per_case in groups.copy().items():
            comparable = [
                (Fraction(row["recurring_retained"], row["recurring"]),
                 Fraction(row["new_retained"], row["new"]))
                for row in per_case.values() if row["recurring"] and row["new"]
            ]
            groups[label] = {
                "pooled": {field: sum(row[field] for row in per_case.values())
                           for field in ("recurring", "recurring_retained", "new", "new_retained")},
                "comparable_cases": len(comparable),
                "recurring_retained_pct": float(100 * mean(a for a, _ in comparable))
                if comparable else None,
                "new_retained_pct": float(100 * mean(b for _, b in comparable))
                if comparable else None,
                "cases_favoring_recurrence": sum(a > b for a, b in comparable),
                "per_case": per_case,
            }
    return {"case_count": len(cases), "lengths": rows}


def _paired_records(records, expected_cases):
    pairs = {}
    common = {}
    for record in records:
        case = _string(record, "case")
        arm = _string(record, "arm")
        duration = _integer(record, "duration_ms", 1)
        baseline = _integer(record, "baseline", 1)
        cost = _integer(record, "cost", 0)
        layout = _string(record, "layout")
        valid = _boolean(record, "valid")
        moved = _boolean(record, "moved_recurring")
        key = case, duration, arm
        if arm not in ARMS or duration not in DURATIONS or key in pairs:
            raise ValueError(f"unexpected or duplicate record {key}")
        if common.setdefault(case, (baseline, layout)) != (baseline, layout):
            raise ValueError(f"inconsistent baseline or layout for {case}")
        if moved and (not valid or cost >= baseline):
            raise ValueError(f"recurring movement requires a verified improvement for {key}")
        pairs[key] = (Fraction(100 * (baseline - cost), baseline), valid, moved)
    if expected_cases < 2 or len(common) != expected_cases:
        raise ValueError(f"expected {expected_cases} cases and at least two, found {len(common)}")
    layouts = {layout for _, layout in common.values()}
    if len(layouts) != 2:
        raise ValueError("expected exactly two layouts")
    missing = [(case, duration, arm) for case in sorted(common) for duration in DURATIONS
               for arm in ARMS if (case, duration, arm) not in pairs]
    if missing:
        raise ValueError(f"missing {len(missing)} records, first is {missing[0]}")
    return common, pairs


def _mean_without_best(values):
    return (sum(values) - max(values)) / (len(values) - 1)


def decision(records, expected_cases=32):
    """Evaluate the gross screen with exact percentage-point comparisons."""
    common, pairs = _paired_records(records, expected_cases)
    summaries = {}
    for duration in DURATIONS:
        gains = {arm: [pairs[case, duration, arm][0] for case in common] for arm in ARMS}
        recurrence = gains["r"]
        advantages = {arm: [gain - control for gain, control in zip(recurrence, gains[arm])]
                      for arm in ARMS if arm != "r"}
        wins = {}
        for case, gain in zip(common, recurrence):
            layout = common[case][1]
            wins[layout] = wins.get(layout, 0) + (gain > 0)
        moved_cases = sorted(case for case in common if pairs[case, duration, "r"][2])
        summaries[duration] = {
            "arms": {arm: {"mean_saving_pct": mean(values), "median_saving_pct": median(values),
                           "wins": sum(value > 0 for value in values)}
                     for arm, values in gains.items()},
            "r_without_best_pct": _mean_without_best(recurrence),
            "r_advantage_pp": {arm: mean(values) for arm, values in advantages.items()},
            "r_advantage_f_without_best_pp": _mean_without_best(advantages["f"]),
            "r_wins_by_layout": wins,
            "r_moved_recurring_count": len(moved_cases),
            "r_moved_recurring_cases": moved_cases,
        }

    short, long = (summaries[duration] for duration in DURATIONS)
    checks = {
        "all_valid": all(valid for _, valid, _ in pairs.values()),
        "r_saving_at_least_0_10_pct": long["arms"]["r"]["mean_saving_pct"] >= Fraction(1, 10),
        "r_positive_without_best": long["r_without_best_pct"] > 0,
        "r_six_wins_both_layouts": sum(long["r_wins_by_layout"].values()) >= 6
        and all(long["r_wins_by_layout"].values()),
        "r_advantage_d_at_least_0_05_pp": long["r_advantage_pp"]["d"] >= Fraction(1, 20),
        **{f"r_positive_advantage_{arm}": long["r_advantage_pp"][arm] > 0
           for arm in ("s", "f", "g", "u")},
        "r_positive_advantage_f_without_best": long["r_advantage_f_without_best_pp"] > 0,
        "r_nonnegative_advantage_f_500ms": short["r_advantage_pp"]["f"] >= 0,
        "r_traced_recurring_movement": long["r_moved_recurring_count"] > 0,
    }
    best_mean = max(arm["mean_saving_pct"] for arm in long["arms"].values())
    leads = [arm for arm in ("f", "g") if checks["all_valid"] and best_mean > 0
             and long["arms"][arm]["mean_saving_pct"] == best_mean
             and long["r_advantage_pp"][arm] < 0]
    return {"case_count": len(common), "advance": all(checks.values()), "checks": checks,
            "research_leads": leads, "durations": summaries}


def read_jsonl(path):
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("expected an object")
            except ValueError as error:
                raise ValueError(f"{path}:{number}: {error}") from error
            yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="analysis", required=True)
    for name in ("decision", "persistence"):
        subcommand = subcommands.add_parser(name)
        subcommand.add_argument("records", type=Path)
        if name == "decision":
            subcommand.add_argument("--expected-cases", type=int, default=32)
    args = parser.parse_args()
    try:
        records = read_jsonl(args.records)
        result = decision(records, args.expected_cases) if args.analysis == "decision" else persistence(records)
        print(json.dumps(result, sort_keys=True, indent=2, default=float))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
