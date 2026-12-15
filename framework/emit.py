"""Emit standalone solvers only for explicitly versioned synthetic contracts."""
from textwrap import dedent


def _integer(value, minimum):
    return type(value) is int and value >= minimum


def _integers(values, minimum):
    return isinstance(values, list) and all(_integer(value, minimum) for value in values)


def _knapsack(instance):
    return (instance.keys() == {"weights", "values", "capacity"}
            and _integers(instance["weights"], 1) and _integers(instance["values"], 0)
            and len(instance["weights"]) == len(instance["values"])
            and _integer(instance["capacity"], 0))


def _assignment(instance):
    if instance.keys() != {"costs"}:
        return False
    costs = instance["costs"]
    return (isinstance(costs, list) and bool(costs)
            and all(_integers(row, 0) and len(row) == len(costs) for row in costs))


def _machines(instance):
    return (instance.keys() == {"durations", "machines"}
            and _integers(instance["durations"], 1) and _integer(instance["machines"], 1))


def generate(task: dict, instances: list[dict]) -> dict[str, str]:
    """Check all input shapes and return source independent of instance data."""
    if "auto_contract" not in task:
        return {}
    contract = task["auto_contract"]
    if not isinstance(contract, str) or contract not in _CONTRACTS:
        raise ValueError(f"unsupported auto_contract: {contract!r}")
    sense, validate, constructor, improve = _CONTRACTS[contract]
    if task.get("objective") != sense:
        raise ValueError(f"{contract} requires objective {sense!r}")
    if not isinstance(instances, list) or not instances:
        raise ValueError(f"{contract} requires at least one instance")
    for index, instance in enumerate(instances, start=1):
        if not isinstance(instance, dict) or not validate(instance):
            raise ValueError(f"{contract}: instance {index} does not match the contract")
    source = dedent(constructor)
    return {"floor": source + dedent(_NO_IMPROVEMENT), "candidate": source + dedent(improve)}


_NO_IMPROVEMENT = """

def improve(instance, start, deadline, publish):
    return
"""

_KNAPSACK_FLOOR = """\
from fractions import Fraction


def _items(instance):
    weights, values = instance["weights"], instance["values"]
    fitting = [index for index, weight in enumerate(weights)
               if weight <= instance["capacity"] and values[index] > 0]
    return sorted(fitting, key=lambda index: Fraction(values[index], weights[index]), reverse=True)


def _greedy(instance, items):
    weights, values = instance["weights"], instance["values"]
    remaining = instance["capacity"]
    selected, objective = [], 0
    for index in items:
        if weights[index] <= remaining:
            remaining -= weights[index]
            selected.append(index)
            objective += values[index]
    if items:
        singleton = max(items, key=values.__getitem__)
        if values[singleton] > objective:
            selected, objective = [singleton], values[singleton]
    return {"selected": sorted(selected), "objective_value": objective}


def floor(instance):
    return _greedy(instance, _items(instance))
"""

_KNAPSACK_IMPROVE = """

from heapq import merge
from time import monotonic


def improve(instance, start, deadline, publish):
    if monotonic() >= deadline:
        return
    items = _items(instance)
    # Bound the stored witnesses and overall work independently of capacity.
    if len(items) > 512 or monotonic() >= deadline:
        return
    best = _greedy(instance, items)["objective_value"]
    weights, values = instance["weights"], instance["values"]
    capacity = instance["capacity"]
    states = [(0, 0, 0)]
    work = 0
    for step, index in enumerate(items):
        if monotonic() >= deadline:
            return
        bit = 1 << step
        taking = ((weight + weights[index], value + values[index], mask | bit)
                  for weight, value, mask in states if weight + weights[index] <= capacity)
        # At a given weight the higher value comes first. States with lower
        # value and equal or higher weight can never improve a future result.
        frontier = []
        for weight, value, mask in merge(states, taking, key=lambda state: (state[0], -state[1])):
            work += 1
            if work > 1_000_000 or (work % 256 == 0 and monotonic() >= deadline):
                return
            if not frontier or value > frontier[-1][1]:
                frontier.append((weight, value, mask))
                if len(frontier) > 16_384:
                    return
        states = frontier
        _, value, mask = states[-1]
        if value > best:
            if monotonic() >= deadline:
                return
            selected = sorted(item for offset, item in enumerate(items[:step + 1]) if mask >> offset & 1)
            if not publish({"selected": selected, "objective_value": value}):
                return
            best = value
    prove("Completed the knapsack Pareto frontier")
"""

_ASSIGNMENT_FLOOR = """\
def floor(instance):
    costs = instance["costs"]
    available = set(range(len(costs)))
    assignment = []
    objective = 0
    for row in costs:
        column = min(available, key=lambda column: (row[column], column))
        available.remove(column)
        assignment.append(column)
        objective += row[column]
    return {"assignment": assignment, "objective_value": objective}
"""

_ASSIGNMENT_IMPROVE = """

from time import monotonic


def improve(instance, start, deadline, publish):
    if monotonic() >= deadline:
        return
    costs = instance["costs"]
    size = len(costs)
    # Hungarian algorithm. Column zero holds the current unmatched row.
    row_price = [0] * (size + 1)
    column_price = [0] * (size + 1)
    matched_row = [0] * (size + 1)
    predecessor = [0] * (size + 1)
    for row in range(1, size + 1):
        matched_row[0] = row
        slack = [None] * (size + 1)
        used = [False] * (size + 1)
        column = 0
        while True:
            if monotonic() >= deadline:
                return
            used[column] = True
            active_row = matched_row[column]
            active_costs = costs[active_row - 1]
            delta, next_column = None, 0
            for option in range(1, size + 1):
                if option % 256 == 0 and monotonic() >= deadline:
                    return
                if used[option]:
                    continue
                reduced = active_costs[option - 1] - row_price[active_row] - column_price[option]
                if slack[option] is None or reduced < slack[option]:
                    slack[option] = reduced
                    predecessor[option] = column
                if delta is None or slack[option] < delta:
                    delta, next_column = slack[option], option
            for option in range(size + 1):
                if option % 256 == 0 and monotonic() >= deadline:
                    return
                if used[option]:
                    row_price[matched_row[option]] += delta
                    column_price[option] -= delta
                else:
                    slack[option] -= delta
            column = next_column
            if matched_row[column] == 0:
                break
        while column:
            previous = predecessor[column]
            matched_row[column] = matched_row[previous]
            column = previous
    if monotonic() >= deadline:
        return
    assignment = [0] * size
    for column in range(1, size + 1):
        assignment[matched_row[column] - 1] = column - 1
    objective = sum(costs[row][column] for row, column in enumerate(assignment))
    if publish({"assignment": assignment, "objective_value": objective}):
        prove("Completed Hungarian augmentation for every row")
"""

_MACHINES_FLOOR = """\
from heapq import heapify, heapreplace


def _order(durations):
    return sorted(range(len(durations)), key=durations.__getitem__, reverse=True)


def floor(instance):
    durations = instance["durations"]
    count = min(instance["machines"], len(durations))
    loads = [(0, machine) for machine in range(count)]
    heapify(loads)
    allocation = [0] * len(durations)
    makespan = 0
    for job in _order(durations):
        load, machine = loads[0]
        allocation[job] = machine
        load += durations[job]
        heapreplace(loads, (load, machine))
        makespan = max(makespan, load)
    return {"machine_of": allocation, "objective_value": makespan}
"""

_MACHINES_IMPROVE = """

from time import monotonic


def improve(instance, start, deadline, publish):
    if monotonic() >= deadline:
        return
    durations = instance["durations"]
    if not durations:
        prove("No jobs to schedule")
        return
    if len(durations) > 64:
        return
    count = min(instance["machines"], len(durations))
    lower = max(max(durations), (sum(durations) + count - 1) // count)
    best = floor(instance)["objective_value"]
    if best == lower:
        prove("The makespan meets the largest-job and average-load bound")
        return
    order = _order(durations)
    loads = [0] * count
    allocation = [0] * len(order)
    nodes = 0

    def search(depth, maximum):
        nonlocal best, nodes
        nodes += 1
        if nodes > 150_000 or monotonic() >= deadline:
            return False
        if maximum >= best or best == lower:
            return True
        if depth == len(order):
            if not publish({"machine_of": allocation.copy(), "objective_value": maximum}):
                return False
            best = maximum
            return True
        job = order[depth]
        visited_loads = set()
        for machine, load in enumerate(loads):
            # Machines with identical loads offer identical residual capacity.
            following = load + durations[job]
            if load in visited_loads or following >= best:
                continue
            visited_loads.add(load)
            loads[machine] = following
            allocation[job] = machine
            complete = search(depth + 1, max(maximum, following))
            loads[machine] = load
            if not complete:
                return False
        return True

    complete = search(0, 0)
    if best == lower:
        prove("The makespan meets the largest-job and average-load bound")
    elif complete:
        prove("Completed the search for a better machine allocation")
"""

_CONTRACTS = {
    "knapsack-v1": ("maximize", _knapsack, _KNAPSACK_FLOOR, _KNAPSACK_IMPROVE),
    "assignment-v1": ("minimize", _assignment, _ASSIGNMENT_FLOOR, _ASSIGNMENT_IMPROVE),
    "parallel-machines-v1": ("minimize", _machines, _MACHINES_FLOOR, _MACHINES_IMPROVE),
}
