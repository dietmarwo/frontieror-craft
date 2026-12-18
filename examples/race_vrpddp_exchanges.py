"""Independent accounting and offline decision for matched VRPDDP exchanges."""

import argparse
import ast
from collections import Counter
from fractions import Fraction
from itertools import permutations
import json
from pathlib import Path
from statistics import mean, median

from race_vrpddp_fragments import _boolean, _integer, _string, read_jsonl


ARMS = ("d", "s", "b", "j", "f", "l")
DURATIONS = (500, 2000)
INDEPENDENT_CHECKS = ("invariants", "packing", "memory", "deadline", "frozen_receiver_replay")
I64_MAX = 2**63 - 1


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _services(routes):
    return Counter(service for route in routes for service in route)


def _orders(routes):
    return [tuple(route) for route in routes]


def _contains(route, block):
    return any(route[i:i + len(block)] == block for i in range(len(route) - len(block) + 1))


class MatrixWalk:
    """Direct load and directed arc walk on physical sites."""

    def __init__(self, instance):
        self.n = _integer(instance, "num_customers", 0)
        self.capacity = _integer(instance, "vehicle_capacity", 1)
        customers = sorted(instance["customers"], key=lambda row: row["id"])
        _require([row["id"] for row in customers] == list(range(1, self.n + 1)),
                 "customer IDs must be contiguous")
        self.demands = [0] + [
            _integer(row, field, 0)
            for field in ("delivery_demand", "pickup_demand") for row in customers
        ]
        _require(max(self.demands) <= self.capacity <= I64_MAX, "invalid capacity or demand")
        self.matrix = instance["distance_matrix"]
        _require(len(self.matrix) == self.n + 1
                 and all(len(row) == self.n + 1 for row in self.matrix),
                 "wrong matrix dimensions")
        _require(all(type(arc) is int and 0 <= arc <= I64_MAX
                     for row in self.matrix for arc in row), "invalid matrix arc")

    def route(self, route):
        if not route:
            return 0
        n = self.n
        _require(all(type(service) is int and 1 <= service <= 2 * n for service in route),
                 "invalid service ID")
        load = sum(self.demands[service] for service in route if service <= n)
        _require(load <= self.capacity, "invalid departure load")
        previous = site = cost = 0
        for service in route:
            pickup = service > n
            next_site = service - n if pickup else service
            _require(previous <= n or previous - n != service, "forbidden pickup-delivery arc")
            cost += self.matrix[site][next_site]
            load += self.demands[service] if pickup else -self.demands[service]
            _require(0 <= load <= self.capacity, "invalid prefix load")
            previous, site = service, next_site
        cost += self.matrix[site][0]
        _require(cost <= I64_MAX, "route cost overflow")
        return cost

    def cover(self, routes):
        _require(all(routes), "empty route in emitted cover")
        cost = self.window(routes)
        _require(_services(routes) == Counter(range(1, 2 * self.n + 1)),
                 "cover must supply each expanded ID once")
        return cost

    def window(self, routes):
        cost = sum(map(self.route, routes))
        _require(cost <= I64_MAX, "cover cost overflow")
        return cost


def _components(edges):
    unseen = {slot for pair in edges for slot in pair}
    count = 0
    while unseen:
        component = {unseen.pop()}
        while True:
            adjacent = {slot for pair in edges if component.intersection(pair) for slot in pair}
            if adjacent <= component:
                break
            component.update(adjacent)
        unseen.difference_update(component)
        count += 1
    return count


def classify(original, replacement):
    """Use every relabeling of the changed memberships as a classification witness."""
    _require(len(replacement) <= len(original) <= 4, "expected up to four original slots")
    before = list(map(frozenset, original))
    after = list(map(frozenset, replacement))
    after.extend(frozenset() for _ in range(len(before) - len(after)))
    _require(_services(before) == _services(after), "membership is not conserved")
    unchanged = [(i, after.index(route)) for i, route in enumerate(before)
                 if route and route in after]
    old_slots = [i for i in range(len(before)) if all(i != a for a, _ in unchanged)]
    new_slots = [j for j in range(len(after)) if all(j != b for _, b in unchanged)]
    owners = {service: i for i in old_slots for service in before[i]}

    patterns = set()
    exact_s = False
    best = None
    for relabeling in permutations(new_slots):
        edges = Counter((owners[service], slot) for slot, route in zip(old_slots, relabeling)
                        for service in after[route] if owners[service] != slot)
        outgoing = Counter(source for source, _ in edges)
        incoming = Counter(target for _, target in edges)
        if not edges:
            pattern = "pure_reordering"
        elif max(outgoing.values()) > 1 or max(incoming.values()) > 1:
            pattern = "branching"
        elif incoming != outgoing:
            pattern = "path"
        elif _components(edges) > 1:
            pattern = "disjoint_cycles"
        else:
            pattern = "simple_cycle"
            exact_s |= len(edges) == 3 and all(value == 1 for value in edges.values())
        patterns.add(pattern)
        overlap = sum(len(before[slot] & after[route]) for slot, route in zip(old_slots, relabeling))
        if best is None or overlap > best["overlap"]:
            best = {
                "overlap": overlap,
                "transfers": [[a, b, count] for (a, b), count in sorted(edges.items())],
                "pattern": pattern,
            }

    return {
        "branched": patterns == {"branching"},
        "cycle_compatible": bool(patterns & {"simple_cycle", "disjoint_cycles"}),
        "simple_cycle": "simple_cycle" in patterns,
        "disjoint_cycles": "disjoint_cycles" in patterns,
        "exact_s": exact_s,
        "path": "path" in patterns,
        "route_elimination": sum(map(bool, after)) < sum(map(bool, before)),
        "pure_reordering": "pure_reordering" in patterns,
        "patterns": sorted(patterns),
        "descriptive": best,
    }


def _remove_block(route, block):
    if not block:
        return route
    for i in range(len(route) - len(block) + 1):
        if route[i:i + len(block)] == block:
            return route[:i] + route[i + len(block):]
    raise ValueError("trace removal must be contiguous")


def _replay(package, original, block, receiver, walk, frozen_receiver):
    slots = package["slots"]
    source, target = package["from"], package["to"]
    donor = tuple(package["donor"])
    displaced = tuple(package["displaced"])
    _require(donor == _remove_block(original[source], block), "initial donor mismatch")
    before_receiver = original[target]
    _require(len(displaced) <= 2 and any(
        before_receiver[gap:gap + len(displaced)] == displaced
        and before_receiver[:gap] + block + before_receiver[gap + len(displaced):] == receiver
        for gap in range(len(before_receiver) - len(displaced) + 1)
    ), "initial receiver mismatch")
    routes = {slot: original[slot] for slot in slots}
    routes[source], routes[target] = donor, receiver
    pending = set(displaced)
    for edit in package["trace"].split(";") if package["trace"] else ():
        slot, insertion, removal = edit.split("/")
        slot = int(slot)
        removed = tuple(ast.literal_eval(removal))
        _require(not frozen_receiver or slot != target, "trace edited the frozen receiver")
        _require(slot in routes and len(removed) <= 2 and not set(removed).intersection(block),
                 "invalid trace removal")
        route = _remove_block(routes[slot], removed)
        if insertion == "None":
            _require(len(removed) == 1, "invalid standalone ejection")
        else:
            _require(insertion.startswith("Some(") and insertion.endswith(")"),
                     "invalid trace insertion")
            service, gap = ast.literal_eval(insertion[5:-1])
            _require(service in pending and 0 <= gap <= len(route), "invalid pending placement")
            route = route[:gap] + (service,) + route[gap:]
            pending.remove(service)
        routes[slot] = route
        pending.update(removed)
        _require(_contains(routes[target], block), "trace splits the protected transfer")
    replayed = [routes[slot] for slot in slots]
    _require(not pending and replayed == _orders(package["pre_routes"]),
             "trace does not reproduce the closed routes")
    _require(walk.window(replayed) == package["pre"], "trace pre-polish cost mismatch")
    return replayed


def _polish_witness(replayed, replacements, prior, target, block, walk, frozen):
    for index, (route, final, incoming) in enumerate(zip(replayed, replacements, prior)):
        best_order = route
        best_cost = walk.route(route)
        if route != incoming and (index != target or not frozen):
            for i, service in enumerate(route):
                if service in block:
                    continue
                shorter = route[:i] + route[i + 1:]
                for gap in range(len(route)):
                    if gap == i:
                        continue
                    trial = shorter[:gap] + (service,) + shorter[gap:]
                    if index == target and not _contains(trial, block):
                        continue
                    try:
                        cost = walk.route(trial)
                    except ValueError:
                        continue
                    if cost < best_cost:
                        best_order, best_cost = trial, cost
        _require(final == best_order, "polishing does not reproduce the emitted order")


def audit(instance_dict, orig_routes, result, *, frozen_receiver=False):
    """Reprice the incoming cover, every retained package and the emitted cover."""
    walk = MatrixWalk(instance_dict)
    original = _orders(orig_routes)
    baseline = walk.cover(original)
    emitted = _orders(result["routes"])
    cost = walk.cover(emitted)
    _require(cost == _integer(result, "cost", 0), "emitted cost mismatch")
    _require(len(emitted) <= len(original), "vehicle count increased")
    detail = result.get("detail") or {}
    packages = detail.get("packages", [])
    chosen = detail.get("chosen", [])
    _require(all(type(index) is int and 0 <= index < len(packages) for index in chosen)
             and len(set(chosen)) == len(chosen), "invalid selected package indices")
    _require(len(packages) <= 128, "retained package cap exceeded")
    reports = []
    masks = set()
    for package in packages:
        slots = package["slots"]
        replacements = _orders(package["routes"])
        _require(2 <= len(slots) <= 4 and len(slots) == len(replacements)
                 and all(type(slot) is int and 0 <= slot < len(original) for slot in slots)
                 and slots == sorted(set(slots)), "invalid package slots")
        mask = tuple(slots)
        _require(mask not in masks, "duplicate retained package mask")
        masks.add(mask)
        prior = [original[slot] for slot in slots]
        _require(_services(prior) == _services(replacements), "package loses or duplicates services")
        before_cost = walk.window(prior)
        after_cost = walk.window(replacements)
        gain = _integer(package, "gain", 1)
        _require(gain == before_cost - after_cost, "package gain mismatch")
        pre = _integer(package, "pre", 0)
        _require(after_cost <= pre <= I64_MAX, "invalid cost before polishing")
        block = tuple(package["block"])
        source, target = package["from"], package["to"]
        _require(type(source) is int and type(target) is int
                 and source in slots and target in slots and source != target,
                 "invalid transfer endpoints")
        receiver = tuple(package["receiver"])
        recipient = replacements[slots.index(target)]
        _require(len(block) in (1, 2) and _contains(original[source], block)
                 and _contains(receiver, block) and _contains(recipient, block),
                 "missing protected transfer")
        walk.route(receiver)
        replayed = _replay(package, original, block, receiver, walk, frozen_receiver)
        recipient_slot = slots.index(target)
        if frozen_receiver:
            _require(recipient == receiver and replayed[recipient_slot] == receiver,
                     "frozen receiver changed")
        _polish_witness(replayed, replacements, prior, recipient_slot, block, walk, frozen_receiver)
        reports.append({
            **classify(prior, replacements),
            "slots": slots,
            "gain": gain,
            "gain_before_polish": before_cost - pre,
            "polish_gain": pre - after_cost,
            "receiver_changed": recipient != receiver,
        })

    taken = set()
    assembled = original.copy()
    packed_gain = 0
    for index in chosen:
        package = packages[index]
        slots = package["slots"]
        _require(not taken.intersection(slots), "selected packages overlap")
        taken.update(slots)
        for slot, route in zip(slots, package["routes"]):
            assembled[slot] = tuple(route)
        packed_gain += reports[index]["gain"]
    if "packages" in detail or "chosen" in detail:
        assembled = [route for route in assembled if route]
        _require(assembled == emitted and walk.cover(assembled) == baseline - packed_gain,
                 "selected packages do not reproduce the emitted cover")
    return {
        "baseline": baseline,
        "cost": cost,
        "gain": baseline - cost,
        "best_single_gain": max((report["gain"] for report in reports), default=0),
        "packed_gain": packed_gain,
        "branched": any(reports[index]["branched"] for index in chosen),
        "receiver_changed": any(reports[index]["receiver_changed"] for index in chosen),
        "chosen": chosen,
        "packages": reports,
    }


def _summarize(values):
    return {
        "mean_saving_pct": mean(values),
        "median_saving_pct": median(values),
        "wins": sum(value > 0 for value in values),
        "ties": sum(value == 0 for value in values),
        "losses": sum(value < 0 for value in values),
        "worst_saving_pct": min(values),
        "without_best_pct": mean(sorted(values)[:-1]),
    }


def _json_numbers(value):
    if isinstance(value, Fraction):
        return float(value)
    if isinstance(value, dict):
        return {key: _json_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_numbers(item) for item in value]
    return value


def decide(rows, *, independent_checks=None, expected_cases=32):
    """Check matched quality using exact arithmetic and require external audit outcomes."""
    cases = {}
    paired = {}
    for row in rows:
        case, layout, arm = (_string(row, key) for key in ("case", "layout", "arm"))
        ref, cost, ms = (_integer(row, key, 0) for key in ("ref", "cost", "ms"))
        branched = _boolean(row, "branched")
        key = case, ms, arm
        _require(layout in ("C", "U") and arm in ARMS and ms in DURATIONS,
                 f"unexpected record {key}")
        _require(key not in paired, f"duplicate record {key}")
        _require(cases.setdefault(case, (ref, layout)) == (ref, layout),
                 f"inconsistent layout or baseline for {case}")
        _require(not branched or cost < ref, f"branching requires a strict gain for {key}")
        paired[key] = (cost, Fraction(100 * (ref - cost), ref) if ref else Fraction(0), branched)
    _require(len(cases) == expected_cases and expected_cases >= 2, "unexpected case count")
    _require({layout for _, layout in cases.values()} == {"C", "U"}, "expected both layouts")
    _require(len(paired) == len(cases) * len(DURATIONS) * len(ARMS), "missing matched records")

    summaries = {}
    ordered = sorted(cases)
    for duration in DURATIONS:
        gains = {arm: [paired[case, duration, arm][1] for case in ordered] for arm in ARMS}
        advantages = {arm: [a - b for a, b in zip(gains["j"], gains[arm])]
                      for arm in ARMS if arm != "j"}
        branch_cases = [case for case in ordered if paired[case, duration, "j"][2]]
        summaries[duration] = {
            "arms": {arm: _summarize(values) for arm, values in gains.items()},
            "j_advantage_pp": {arm: mean(values) for arm, values in advantages.items()},
            "j_advantage_without_best_pp": {
                arm: mean(sorted(values)[:-1]) for arm, values in advantages.items()
            },
            "j_wins_by_layout": {
                layout: sum(paired[case, duration, "j"][0] < cases[case][0]
                            for case in ordered if cases[case][1] == layout)
                for layout in ("C", "U")
            },
            "selected_branching_cases": branch_cases,
            "selected_branching_beats_s": [
                case for case in branch_cases
                if paired[case, duration, "j"][0] < paired[case, duration, "s"][0]
            ],
        }

    short, long = (summaries[duration] for duration in DURATIONS)
    wins = long["j_wins_by_layout"]
    checks = {
        "no_zero_cost_losses": all(cases[case][0] or not cost
                                   for (case, _, _), (cost, _, _) in paired.items()),
        "j_saving_at_least_0_10_pct": long["arms"]["j"]["mean_saving_pct"] >= Fraction(1, 10),
        "j_positive_without_best": long["arms"]["j"]["without_best_pct"] > 0,
        "j_six_wins_both_layouts": sum(wins.values()) >= 6 and all(wins.values()),
        "j_no_losses": all(paired[case, 2000, "j"][0] <= cases[case][0] for case in ordered),
        "j_advantage_d_at_least_0_05_pp": long["j_advantage_pp"]["d"] >= Fraction(1, 20),
        **{f"j_positive_advantage_{arm}": long["j_advantage_pp"][arm] > 0
           for arm in ("s", "b", "f", "l")},
        **{f"j_positive_advantage_{arm}_without_best": long["j_advantage_without_best_pp"][arm] > 0
           for arm in ("s", "f")},
        "j_nonnegative_advantage_f_500ms": short["j_advantage_pp"]["f"] >= 0,
        "j_two_selected_branching_cases": len(long["selected_branching_cases"]) >= 2,
        "j_selected_branching_beats_s": bool(long["selected_branching_beats_s"]),
    }
    external = {name: (independent_checks or {}).get(name) is True
                for name in INDEPENDENT_CHECKS}
    return _json_numbers({
        "case_count": len(cases),
        "quality_pass": all(checks.values()),
        "advance": all(checks.values()) and all(external.values()),
        "checks": checks,
        "independent_checks": external,
        "durations": summaries,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path)
    parser.add_argument("--independent-checks", type=Path)
    parser.add_argument("--expected-cases", type=int, default=32)
    args = parser.parse_args()
    try:
        checks = json.loads(args.independent_checks.read_text()) if args.independent_checks else None
        _require(checks is None or isinstance(checks, dict), "independent checks must be a JSON object")
        print(json.dumps(decide(read_jsonl(args.records), independent_checks=checks,
                                expected_cases=args.expected_cases),
                         sort_keys=True, indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
