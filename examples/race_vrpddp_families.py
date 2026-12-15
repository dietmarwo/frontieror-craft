"""Generate original delivery and pickup instances with four demand families."""

from math import hypot
from random import Random


VEHICLE_CAPACITY = 200
FAMILIES = ("low", "moderate", "opposed", "independent")
# Each placement gets one case per family. Alternate extents, vary layouts
# from the second placement, and cycle through all three sizes.
PLACEMENTS = (
    (100, False, 1000), (150, True, 100), (200, True, 1000),
    (100, False, 100), (150, False, 1000), (200, True, 100),
    (100, True, 1000), (150, False, 100), (200, False, 1000),
    (100, True, 100), (150, True, 1000), (200, False, 100),
)
ORDER = tuple((*placement, family) for placement in PLACEMENTS for family in FAMILIES)


def _cell(index: int) -> tuple[int, bool, int, str]:
    if type(index) is not int or index < 0:
        raise ValueError("Case index must be a nonnegative integer")
    return ORDER[index % len(ORDER)]


def stratum(stage: str, index: int) -> str:
    """Return the demand family of this case."""
    return _cell(index)[3]


def _demands(family: str, customer_id: int, delivery: Random, pickup: Random) -> tuple[int, int]:
    if family == "independent":
        return delivery.randint(3, 115), pickup.randint(3, 115)

    # Skew the base quantities toward zero while keeping a tail through 44.
    # The base mean is about 8 units (4% of capacity).
    deliver = round(44 * delivery.random() ** 4.5)
    collect = round(44 * pickup.random() ** 4.5)
    if family == "low":
        return max(1, deliver), max(1, collect)
    if family == "moderate":
        return 20 + 4 * deliver, 20 + 4 * collect
    # In opposed cases the larger demand alternates by ID before shuffling.
    high, low = (150, 40) if customer_id % 2 else (40, 150)
    return high + deliver, low + collect


def _customer_points(size: int, clustered: bool, extent: int, depot: tuple[int, int],
                     rng: Random) -> list[tuple[int, int]]:
    points = []
    occupied = {depot}
    if clustered:
        # Seven distinct tiles of a 4 by 4 grid, each containing one disk.
        tile_width = extent // 4
        jitter = 32 * extent // 1000
        radius = 60 * extent // 1000
        centers = [
            ((tile % 4) * tile_width + tile_width // 2 + rng.randint(-jitter, jitter),
             (tile // 4) * tile_width + tile_width // 2 + rng.randint(-jitter, jitter))
            for tile in rng.sample(range(16), 7)
        ]
        assigned = [centers[i % len(centers)] for i in range(size)]
        rng.shuffle(assigned)
        for center_x, center_y in assigned:
            while True:
                dx = rng.randint(-radius, radius)
                dy = rng.randint(-radius, radius)
                point = center_x + dx, center_y + dy
                if dx * dx + dy * dy <= radius * radius and point not in occupied:
                    break
            occupied.add(point)
            points.append(point)
    else:
        while len(points) < size:
            point = rng.randrange(extent), rng.randrange(extent)
            if point not in occupied:
                occupied.add(point)
                points.append(point)
    return points


def generate(stage: str, index: int, seed: int) -> dict:
    """Return a deterministic instance with distances indexed by location ID."""
    size, clustered, extent, family = _cell(index)
    if type(seed) is not int:
        raise ValueError("Generator seed must be an integer")

    key = f"{stage}:{index}:{seed}"
    depot = (extent // 2, extent // 2)
    points = _customer_points(size, clustered, extent, depot, Random(f"{key}:layout"))
    delivery = Random(f"{key}:delivery")
    pickup = Random(f"{key}:pickup")
    customers = []
    for customer_id, (x, y) in enumerate(points, 1):
        deliver, collect = _demands(family, customer_id, delivery, pickup)
        customers.append({"id": customer_id, "x": x, "y": y,
                          "delivery_demand": deliver, "pickup_demand": collect})
    Random(f"{key}:order").shuffle(customers)

    points.insert(0, depot)
    distances = [[0] * len(points) for _ in points]
    for i, (x, y) in enumerate(points):
        for j in range(i):
            other_x, other_y = points[j]
            distances[i][j] = distances[j][i] = round(hypot(x - other_x, y - other_y))
    return {
        "num_customers": size,
        "vehicle_capacity": VEHICLE_CAPACITY,
        "depot": {"id": 0, "x": depot[0], "y": depot[1]},
        "customers": customers,
        "distance_matrix": distances,
    }
