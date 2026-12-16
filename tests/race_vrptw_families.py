"""Generate original Solomon-like point routing cases and their common floor."""

from math import isqrt
from random import Random


SIZES = (25, 50, 100, 200)
LAYOUTS = ("random", "clustered", "mixed")
WINDOWS = ("tight", "wide")
FAMILIES = tuple(f"{layout}-{windows}" for layout in LAYOUTS for windows in WINDOWS)
ORDER = tuple(
    (SIZES[(round_index + family_index) % len(SIZES)], layout, windows)
    for round_index in range(len(SIZES))
    for family_index, (layout, windows) in enumerate(
        (layout, windows) for layout in LAYOUTS for windows in WINDOWS
    )
)


def _cell(index):
    if type(index) is not int or index < 0:
        raise ValueError("Case index must be a nonnegative integer")
    return ORDER[index % len(ORDER)]


def stratum(stage, index):
    """Return the layout and window family used in campaign reporting."""
    _, layout, windows = _cell(index)
    return f"{layout}-{windows}"


def floor_routes(data):
    """Compute the common sweep floor from coordinates, without using windows."""
    from math import atan2

    depot = data["depot"]
    customers = sorted(
        data["customers"],
        key=lambda customer: (
            atan2(customer["y"] - depot["y"], customer["x"] - depot["x"]),
            customer["id"],
        ),
    )
    ids = [customer["id"] for customer in customers]
    return [ids[start:start + 6] for start in range(0, len(ids), 6)]


def checked_objective(data, routes):
    """Independently check coverage, vehicle count, capacity, timing and distance."""
    customers = {customer["id"]: customer for customer in data["customers"]}
    if not isinstance(routes, list) or len(routes) > data["num_vehicles"]:
        return None
    if any(not isinstance(route, list) or not route for route in routes):
        return None
    served = [customer_id for route in routes for customer_id in route]
    if any(type(customer_id) is not int for customer_id in served):
        return None
    if sorted(served) != sorted(customers):
        return None

    depot = data["depot"]
    distances = data["distance_matrix"]
    objective = 0
    for route in routes:
        if sum(customers[customer_id]["demand"] for customer_id in route) > data["vehicle_capacity"]:
            return None
        time = depot["window_open"]
        last = depot["id"]
        for customer_id in route:
            customer = customers[customer_id]
            travel = distances[last][customer_id]
            time = max(time + travel, customer["window_open"])
            if time > customer["due_time"]:
                return None
            time += customer["service_time"]
            objective += travel
            last = customer_id
        travel = distances[last][depot["id"]]
        if time + travel > depot["due_time"]:
            return None
        objective += travel
    return objective


def _points(size, layout, rng, depot):
    extent = 1000
    centers = [
        (125 + 250 * (tile % 4) + rng.randint(-24, 24),
         125 + 250 * (tile // 4) + rng.randint(-24, 24))
        for tile in rng.sample(range(16), 6)
    ]
    clustered = {"random": 0, "clustered": size, "mixed": size // 2}[layout]
    assigned = [centers[i % len(centers)] for i in range(clustered)]
    assigned.extend([None] * (size - clustered))
    rng.shuffle(assigned)
    occupied = {depot}
    for center in assigned:
        while True:
            if center is None:
                point = (rng.randrange(extent), rng.randrange(extent))
            else:
                dx, dy = rng.randint(-55, 55), rng.randint(-55, 55)
                if dx * dx + dy * dy > 55 * 55:
                    continue
                point = (center[0] + dx, center[1] + dy)
            if point not in occupied:
                occupied.add(point)
                yield point
                break


def _distances(points):
    distances = [[0] * len(points) for _ in points]
    for i, (x, y) in enumerate(points):
        for j, (other_x, other_y) in enumerate(points[:i]):
            square = (x - other_x) ** 2 + (y - other_y) ** 2
            root = isqrt(square)
            # Ceiling Euclidean distance keeps the integer matrix metric.
            distances[i][j] = distances[j][i] = root + (root * root < square)
    return distances


def _add_windows(data, windows, rng):
    by_id = {customer["id"]: customer for customer in data["customers"]}
    distances = data["distance_matrix"]
    max_return = 0
    for route in floor_routes(data):
        time = 0
        last = 0
        for customer_id in route:
            customer = by_id[customer_id]
            time += distances[last][customer_id]
            width = rng.randint(110, 260) if windows == "tight" else rng.randint(1000, 2000)
            early = rng.randint(0, width)
            customer["window_open"] = max(0, time - early)
            customer["due_time"] = customer["window_open"] + width
            time += customer["service_time"]
            last = customer_id
        max_return = max(max_return, time + distances[last][0])
    data["depot"]["due_time"] = max_return + (200 if windows == "tight" else 1000)


def generate(stage, index, seed):
    """Build one reproducible instance without including the floor in its data."""
    size, layout, windows = _cell(index)
    if type(seed) is not int:
        raise ValueError("Generator seed must be an integer")

    key = f"{stage}:{index}:{seed}"
    depot = (500, 500)
    points = [depot, *_points(size, layout, Random(f"{key}:geometry"), depot)]
    details = Random(f"{key}:details")
    # Each six-customer floor route has demand at most 96.
    customers = [
        {"id": i, "x": x, "y": y, "demand": details.randint(8, 16),
         "service_time": details.randint(20, 50)}
        for i, (x, y) in enumerate(points[1:], 1)
    ]
    data = {
        "num_customers": size,
        "num_vehicles": (size + 5) // 6,
        "vehicle_capacity": 100,
        "depot": {"id": 0, "x": depot[0], "y": depot[1], "window_open": 0},
        "customers": customers,
        "distance_matrix": _distances(points),
    }
    _add_windows(data, windows, Random(f"{key}:windows"))
    Random(f"{key}:order").shuffle(customers)
    return data
