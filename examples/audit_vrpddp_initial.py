"""Independent offline oracles for the VRPDDP merge constructor."""
from collections import defaultdict
from functools import lru_cache
from itertools import combinations, product
from math import isfinite


class Instance:
    def __init__(self, data):
        self.n = data["num_customers"]
        self.capacity = data["vehicle_capacity"]
        customers = sorted(data["customers"], key=lambda customer: customer["id"])
        assert [customer["id"] for customer in customers] == list(range(1, self.n + 1))
        self.delivery = (0,) + tuple(c["delivery_demand"] for c in customers)
        self.pickup = (0,) + tuple(c["pickup_demand"] for c in customers)
        self.matrix = data["distance_matrix"]
        self.site = (0,) + tuple(range(1, self.n + 1)) * 2
        self.change = tuple(-value for value in self.delivery) + self.pickup[1:]

    def distance(self, first, second):
        return self.matrix[self.site[first]][self.site[second]]

    def totals(self, route):
        return (
            sum(self.delivery[service] for service in route if service <= self.n),
            sum(self.pickup[service - self.n] for service in route if service > self.n),
        )

    def forbidden(self, first, second):
        return 0 < second <= self.n and first == second + self.n

    def cost(self, route):
        load, _ = self.totals(route)
        if not 0 <= load <= self.capacity:
            return None
        cost = previous = 0
        for service in route:
            load += self.change[service]
            if not 0 <= load <= self.capacity or self.forbidden(previous, service):
                return None
            cost += self.distance(previous, service)
            previous = service
        return cost + self.distance(previous, 0)

    def cover(self, routes):
        assert all(routes) and sorted(service for route in routes for service in route) == list(range(1, 2 * self.n + 1))
        costs = [self.cost(route) for route in routes]
        assert None not in costs
        return sum(costs)


def orientations(instance, route):
    route = tuple(route)
    blocks = []
    index = 0
    while index < len(route):
        own_pair = (
            index + 1 < len(route)
            and route[index] <= instance.n
            and route[index + 1] == route[index] + instance.n
        )
        width = 2 if own_pair else 1
        blocks.append(route[index:index + width])
        index += width
    reverse = tuple(service for block in reversed(blocks) for service in block)
    return tuple(order for order in dict.fromkeys((route, reverse)) if instance.cost(order) is not None)


def exhaustive_shuffle(instance, first, second):
    """Enumerate every admissible order as an independent small-instance reference."""
    best = None
    for positions in combinations(range(len(first) + len(second)), len(first)):
        take_first = set(positions)
        a, b = iter(first), iter(second)
        order = tuple(next(a) if pos in take_first else next(b) for pos in range(len(first) + len(second)))
        cost = instance.cost(order)
        if cost is not None:
            best = min(best, (cost, order)) if best is not None else (cost, order)
    return best


def shuffle(instance, first, second):
    """Keep cheapest prefixes by last service in the prefix lattice."""
    n = instance.n
    change = instance.change
    site = instance.site
    matrix = instance.matrix
    a, b = len(first), len(second)
    initial_load = instance.totals(first)[0] + instance.totals(second)[0]
    if initial_load > instance.capacity:
        return None
    first_loads, second_loads = [initial_load], [0]
    for service in first:
        first_loads.append(first_loads[-1] + change[service])
    for service in second:
        second_loads.append(second_loads[-1] + change[service])
    lattice = [[{} for _ in range(b + 1)] for _ in range(a + 1)]
    lattice[0][0][0] = (0, ())
    for i, row in enumerate(lattice):
        for j, states in enumerate(row):
            for last, (cost, path) in states.items():
                for ni, nj, service in (
                    (i + 1, j, first[i] if i < a else 0),
                    (i, j + 1, second[j] if j < b else 0),
                ):
                    if (
                        not service
                        or not 0 <= first_loads[ni] + second_loads[nj] <= instance.capacity
                        or (service <= n and last == service + n)
                    ):
                        continue
                    candidate = (cost + matrix[site[last]][site[service]], path + (service,))
                    destination = lattice[ni][nj]
                    if service not in destination or candidate < destination[service]:
                        destination[service] = candidate
    return min(
        ((cost + matrix[site[last]][0], path) for last, (cost, path) in lattice[a][b].items()),
        default=None,
    )


def endpoint(instance, first, second):
    choices = (first + second, second + first)
    return min(((cost, path) for path in choices if (cost := instance.cost(path)) is not None), default=None)


def graph(instance, paths):
    """Return eligible pairs in the prescribed evaluation order and the shortlist."""
    costs = {key: instance.cost(path) for key, path in paths.items()}
    totals = {key: instance.totals(path) for key, path in paths.items()}
    sites = {key: set(instance.site[service] for service in path) for key, path in paths.items()}
    neighbours = defaultdict(list)
    eligible = []
    for left, right in combinations(sorted(paths), 2):
        if any(a + b > instance.capacity for a, b in zip(totals[left], totals[right])):
            continue
        distance = min(instance.matrix[a][b] for a, b in product(sites[left], sites[right]))
        pair = (left, right)
        eligible.append((distance, pair))
        priority = (distance, costs[left] + costs[right], pair)
        neighbours[left].append(priority)
        neighbours[right].append(priority)
    ordered = [pair for _, pair in sorted(eligible)]
    if len(paths) <= 24:
        return ordered, ordered
    retained = {row[2] for rows in neighbours.values() for row in sorted(rows)[:12]}
    return ordered, [pair for pair in ordered if pair in retained]


def price(instance, paths, pairs, *, interleave=True):
    variants = {key: orientations(instance, path) for key, path in paths.items()}
    costs = {key: instance.cost(path) for key, path in paths.items()}
    kernel = shuffle if interleave else endpoint
    edges = {}
    for left, right in pairs:
        merged = min(
            (result for a, b in product(variants[left], variants[right]) if (result := kernel(instance, a, b)) is not None),
            default=None,
        )
        if merged is not None:
            cost, route = merged
            gain = costs[left] + costs[right] - cost
            if gain > 0:
                edges[left, right] = (gain, route)
    return edges


def greedy(weights, routes=None):
    used = set()
    chosen = []
    for pair in sorted(weights, key=lambda pair: (-weights[pair], () if routes is None else routes[pair], pair)):
        if used.isdisjoint(pair):
            chosen.append(pair)
            used.update(pair)
    return tuple(sorted(chosen))


def matching_gain(weights, pairs):
    assert len({vertex for pair in pairs for vertex in pair}) == 2 * len(pairs)
    return sum(weights[pair] for pair in pairs)


def exhaustive_matching(vertices, weights, routes=None):
    def edge_key(pair):
        return (() if routes is None else routes[pair], pair)

    @lru_cache(maxsize=None)
    def solve(remaining):
        if not remaining:
            return 0, ()
        left, *tail = remaining
        best = solve(tuple(tail))
        for right in tail:
            pair = (left, right)
            if pair in weights:
                gain, edges = solve(tuple(vertex for vertex in tail if vertex != right))
                chosen = tuple(sorted((pair,) + edges, key=edge_key))
                candidate = (gain - weights[pair], chosen)
                if (candidate[0], tuple(map(edge_key, chosen))) < (best[0], tuple(map(edge_key, best[1]))):
                    best = candidate
        return best

    _, edges = solve(tuple(sorted(vertices)))
    return tuple(sorted(edges))


def highs_matching(vertices, weights):
    """Solve the degree-constrained binary edge model and report its proof status."""
    import highspy
    import numpy as np

    pairs = sorted(weights)
    if not pairs:
        return {"status": "kOptimal", "gain": 0, "bound": 0, "pairs": [], "proved": True}
    incident = defaultdict(list)
    for index, pair in enumerate(pairs):
        for vertex in pair:
            incident[vertex].append(index)
    vertices = list(vertices)
    starts = [0]
    indices = []
    for vertex in vertices:
        indices.extend(incident[vertex])
        starts.append(len(indices))
    model = highspy.Highs()
    ok = highspy.HighsStatus.kOk
    for option, value in (("output_flag", False), ("threads", 1), ("mip_rel_gap", 0.0),
                          ("mip_abs_gap", 0.0), ("time_limit", 30.0)):
        assert model.setOptionValue(option, value) == ok
    size = len(pairs)
    assert model.addCols(size, [-weights[pair] for pair in pairs], np.zeros(size), np.ones(size),
                         0, [0], [], []) == ok
    assert model.changeColsIntegrality(size, np.arange(size, dtype=np.int32), np.ones(size, dtype=np.uint8)) == ok
    assert model.addRows(len(vertices), np.zeros(len(vertices)), np.ones(len(vertices)),
                         len(indices), starts, indices, np.ones(len(indices))) == ok
    model.run()
    status = model.getModelStatus()
    info = model.getInfo()
    solution = model.getSolution()
    chosen = [pair for pair, value in zip(pairs, solution.col_value) if value > 0.5] if solution.value_valid else []
    gain = matching_gain(weights, chosen)
    proved = status == highspy.HighsModelStatus.kOptimal
    bound = -info.mip_dual_bound if isfinite(info.mip_dual_bound) else None
    if proved:
        assert abs(bound - gain) < 1e-5
    return {"status": status.name, "gain": gain, "bound": bound, "pairs": chosen, "proved": proved}


def components(weights):
    neighbours = defaultdict(set)
    for left, right in weights:
        neighbours[left].add(right)
        neighbours[right].add(left)
    remaining = set(neighbours)
    while remaining:
        pending = [min(remaining)]
        connected = set()
        while pending:
            vertex = pending.pop()
            if vertex in remaining:
                remaining.remove(vertex)
                connected.add(vertex)
                pending.extend(neighbours[vertex] & remaining)
        yield connected


def verify_round(instance, recorded, arm):
    paths = {key: tuple(route) for key, route in enumerate(recorded["before"])}
    before_cost = instance.cover(list(paths.values()))
    eligible, retained = graph(instance, paths)
    expected = price(instance, paths, retained, interleave=arm != "e")
    actual = {
        (row["a"], row["b"]): (row["weight"], tuple(row["route"]))
        for row in recorded["edges"]
    }
    assert len(actual) == len(recorded["edges"])
    assert actual == expected, (arm, len(paths), next(iter(actual.items() ^ expected.items()), None))
    weights = {pair: gain for pair, (gain, _) in expected.items()}
    selected = tuple(sorted((row["a"], row["b"]) for row in recorded["edges"] if row["selected"]))
    greedy_pairs = greedy(weights, {pair: route for pair, (_, route) in expected.items()})
    assert recorded["greedy_weight"] == matching_gain(weights, greedy_pairs)
    assert recorded["improved_weight"] == matching_gain(weights, selected)
    if arm == "g":
        assert selected == greedy_pairs
    else:
        assert recorded["improved_weight"] >= recorded["greedy_weight"]
        for vertices in components(weights):
            if len(vertices) <= 14:
                chosen = tuple(pair for pair in selected if pair[0] in vertices)
                assert chosen == exhaustive_matching(vertices, weights, {pair: route for pair, (_, route) in expected.items()}), (arm, vertices, chosen)
    # Compare a multiset of route sequences, since the next round assigns new indices.
    consumed = {vertex for pair in selected for vertex in pair}
    after = [route for vertex, route in paths.items() if vertex not in consumed]
    after.extend(expected[pair][1] for pair in selected)
    assert instance.cover(after) == before_cost - recorded["improved_weight"]
    return paths, eligible, retained, expected, selected, sorted(after)


def strict_interleavings(instance, paths, prices, selected):
    strict = []
    for pair in selected:
        merged_gain, route = prices[pair]
        base = sum(instance.cost(paths[vertex]) for vertex in pair)
        left, right = pair
        options = [
            result for a, b in product(orientations(instance, paths[left]), orientations(instance, paths[right]))
            if (result := endpoint(instance, a, b)) is not None
        ]
        best = min(options, default=None)
        if best is None or base - merged_gain < best[0]:
            strict.append({"pair": pair, "inputs": [paths[left], paths[right]], "route": route,
                           "cost": base - merged_gain, "endpoint": best})
    return strict


def contrast(instance, paths, retained, prices, selected, endpoint_matching):
    weights = {pair: gain for pair, (gain, _) in prices.items()}
    endpoints = price(instance, paths, retained, interleave=False)
    endpoint_result = endpoint_matching(len(paths), endpoints)
    greedy_pairs = greedy(weights, {pair: route for pair, (_, route) in prices.items()})
    greedy_gain = matching_gain(weights, greedy_pairs)
    gain = matching_gain(weights, selected)
    strict = strict_interleavings(instance, paths, prices, selected)
    proof = highs_matching(paths, weights)
    if proof["proved"]:
        assert gain <= proof["gain"]
    changed = set(selected) ^ set(greedy_pairs)
    return {
        "paths": len(paths), "retained": len(retained), "interleaving_edges": len(weights),
        "endpoint_edges": len(endpoints), "greedy_gain": greedy_gain, "selected_gain": gain,
        "greedy_pairs": greedy_pairs, "selected_pairs": selected, "strict_interleavings": strict,
        "changed_edges": [
            {"pair": pair, "inputs": [paths[vertex] for vertex in pair],
             "gain": weights[pair], "route": prices[pair][1], "selected": pair in selected}
            for pair in sorted(changed)
        ],
        "interleaving_highs": proof, "endpoint_matching": endpoint_result,
    }


def shortlist(instance, paths, eligible, retained, prices):
    all_prices = price(instance, paths, eligible)
    assert {pair: all_prices[pair] for pair in retained if pair in all_prices} == prices
    all_proof = highs_matching(paths, {pair: gain for pair, (gain, _) in all_prices.items()})
    kept_proof = highs_matching(paths, {pair: gain for pair, (gain, _) in prices.items()})
    loss = None
    if all_proof["proved"] and kept_proof["proved"]:
        loss = all_proof["gain"] - kept_proof["gain"]
        assert loss >= 0
    return {
        "paths": len(paths), "eligible": len(eligible), "retained": len(retained),
        "omitted_positive": len(all_prices) - len(prices), "loss": loss,
        "all_highs": all_proof, "retained_highs": kept_proof,
    }
