"""Deterministic tools for generating and auditing delivery/pickup race panels."""

import hashlib
import json
import math
import random


def draw_seed(namespace, stage, family, size, layout, replicate, draw):
    key = f"{namespace}/{stage}/{family}/{size}/{layout}/{replicate}/{draw}"
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:7], "big") >> 3


def canonical_bytes(instance):
    """Fingerprint solver inputs independent of metadata and record order."""
    rows = sorted(instance["customers"], key=lambda row: row["id"])
    payload = [
        instance["num_customers"],
        instance["vehicle_capacity"],
        [[row["id"], row["delivery_demand"], row["pickup_demand"]] for row in rows],
        instance["distance_matrix"],
    ]
    # Integers as given; an integral float such as 12.0 gives a different digest.
    return json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()


def instance_digest(instance):
    return hashlib.sha256(canonical_bytes(instance)).hexdigest()


def dispatch_branch(instance):
    """Apply the baseline's floating-point threshold arithmetic."""
    size = instance["num_customers"]
    capacity = instance["vehicle_capacity"]
    rows = instance["customers"]
    quantities = [(row["delivery_demand"], row["pickup_demand"]) for row in rows]
    load = sum(d + p for d, p in quantities) / (2 * max(1, size) * capacity)
    least = min((min(d, p) for d, p in quantities), default=0)
    skew = sum(abs(d - p) for d, p in quantities)
    if size > 24 and least * 8 < capacity and load < .48:
        if skew <= .40 * size * capacity:
            return "light"
        return "skew"
    return "heavy"


def historical(size, band, layout, seed):
    """Draw rounded Euclidean data using the two historical demand bands."""
    rng = random.Random(seed)
    centers = [(rng.randint(8, 92), rng.randint(8, 92)) for _ in range(5)]
    depot = {"id": 0, "x": 50, "y": 50}
    rows = []
    for i in range(1, size + 1):
        if layout == "U":
            x, y = rng.randrange(101), rng.randrange(101)
        else:
            x, y = [
                max(0, min(100, round(rng.gauss(coordinate, 6.5))))
                for coordinate in rng.choice(centers)
            ]
        delivery, pickup = [rng.randint(2, 52 if band == "L" else 135) for _ in range(2)]
        rows.append(dict(id=i, x=x, y=y, delivery_demand=delivery, pickup_demand=pickup))
    return dict(
        instance_id=seed, seed_used=seed, problem_type="nagy2015", num_customers=size,
        vehicle_capacity=200, depot=depot, customers=rows,
        distance_matrix=rounded_matrix(depot, rows), clustered=layout == "C",
        description="Generated development case",
    )


def rounded_matrix(depot, rows):
    points = [(point["x"], point["y"]) for point in [depot, *rows]]
    return [[round(math.dist(left, right)) for right in points] for left in points]


def stress(instance, transform):
    """Produce a fresh variant with matrix indices and service IDs preserved."""
    depot = dict(instance["depot"])
    rows = [dict(row) for row in sorted(instance["customers"], key=lambda row: row["id"])]
    if transform == "corner":
        depot.update(x=0, y=0)
    elif transform == "colocate":
        for index in range(9, len(rows), 10):
            rows[index].update(x=rows[index - 1]["x"], y=rows[index - 1]["y"])
    elif transform == "zero":
        for row in rows[4::5]:
            field = min(("delivery_demand", "pickup_demand"), key=row.__getitem__)
            row[field] = 0
    else:
        raise ValueError(f"unknown transform {transform!r}")
    return dict(instance, depot=depot, customers=rows, distance_matrix=rounded_matrix(depot, rows))
