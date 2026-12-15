"""Generate original delivery and pickup routing instances for a candidate race."""

from itertools import product
from math import hypot
from random import Random


VEHICLE_CAPACITY = 200
DEPOT = (500, 500)
DEMAND_RANGES = {"moderate": (3, 115), "tight": (42, 186)}
DESIGN = tuple(product((100, 150, 200), (False, True), DEMAND_RANGES))
# The screen covers each layout and demand combination twice, with 3/3/2 cases by size.
SCREEN = tuple(DESIGN[i] for i in (0, 1, 2, 5, 6, 7, 8, 11))
STAGES = {"screen": SCREEN, "select": DESIGN, "blind": DESIGN * 2}
SMALL_EXAMPLE_OPTIMUM = 60


def design(stage: str, index: int) -> tuple[int, bool, str]:
    """Return the size, clustered flag, and demand regime for a stage's case."""
    cases = STAGES.get(stage)
    if cases is None:
        raise ValueError(f"Unknown generator stage: {stage!r}")
    if type(index) is not int or not 0 <= index < len(cases):
        raise ValueError(f"Case index for {stage} must be in 0..{len(cases) - 1}")
    return cases[index]


def generate(stage: str, index: int, seed: int) -> dict:
    """Return a deterministic instance for a stage, zero-based index, and integer seed."""
    size, clustered, demand_regime = design(stage, index)
    if type(seed) is not int:
        raise ValueError("Generator seed must be an integer")

    key = f"{stage}:{index}:{seed}"
    layout = Random(f"{key}:layout")
    pickup = Random(f"{key}:pickup")
    delivery = Random(f"{key}:delivery")
    minimum, maximum = DEMAND_RANGES[demand_regime]
    points = _customer_points(size, clustered, layout)
    customers = [
        {"id": customer_id, "x": x, "y": y,
         "delivery_demand": delivery.randint(minimum, maximum),
         "pickup_demand": pickup.randint(minimum, maximum)}
        for customer_id, (x, y) in enumerate(points, 1)
    ]
    Random(f"{key}:order").shuffle(customers)
    return _instance(customers)


def _customer_points(size: int, clustered: bool, rng: Random) -> list[tuple[int, int]]:
    points = []
    occupied = {DEPOT}
    if clustered:
        # Use seven distinct tiles of a 4 by 4 grid. Each disk fits inside its tile.
        centers = [
            ((tile % 4) * 250 + 125 + rng.randint(-32, 32),
             (tile // 4) * 250 + 125 + rng.randint(-32, 32))
            for tile in rng.sample(range(16), 7)
        ]
        assigned = [centers[i % len(centers)] for i in range(size)]
        rng.shuffle(assigned)
        for center_x, center_y in assigned:
            while True:
                dx = rng.randint(-60, 60)
                dy = rng.randint(-60, 60)
                point = center_x + dx, center_y + dy
                if dx * dx + dy * dy <= 60 * 60 and point not in occupied:
                    break
            occupied.add(point)
            points.append(point)
    else:
        while len(points) < size:
            point = rng.randrange(1000), rng.randrange(1000)
            if point not in occupied:
                occupied.add(point)
                points.append(point)
    return points


def _instance(customers: list[dict]) -> dict:
    # The matrix is indexed by location ID even when records arrive in a different order.
    points = [DEPOT, *((record["x"], record["y"])
                       for record in sorted(customers, key=lambda record: record["id"]))]
    distances = [[0] * len(points) for _ in points]
    for i, (x, y) in enumerate(points):
        for j in range(i):
            other_x, other_y = points[j]
            distance = round(hypot(x - other_x, y - other_y))
            distances[i][j] = distances[j][i] = distance
    return {
        "num_customers": len(customers),
        "vehicle_capacity": VEHICLE_CAPACITY,
        "depot": {"id": 0, "x": DEPOT[0], "y": DEPOT[1]},
        "customers": customers,
        "distance_matrix": distances,
    }


def small_example() -> dict:
    """Return a three-customer example with optimum 60.

    Visiting the furthest customer and returning to the depot costs at least 60.
    One feasible route through customers 1, 2, and 3 in that order attains it.
    """
    return _instance([
        {"id": 2, "x": 520, "y": 500, "delivery_demand": 17, "pickup_demand": 27},
        {"id": 1, "x": 510, "y": 500, "delivery_demand": 42, "pickup_demand": 9},
        {"id": 3, "x": 530, "y": 500, "delivery_demand": 30, "pickup_demand": 16},
    ])
