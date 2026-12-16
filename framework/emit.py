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

from bisect import bisect_right
from heapq import merge
from time import monotonic


def improve(instance, start, deadline, publish):
    if monotonic() >= deadline:
        return
    items = _items(instance)
    if monotonic() >= deadline:
        return
    best = _greedy(instance, items)["objective_value"]
    weights, values = instance["weights"], instance["values"]
    capacity = instance["capacity"]
    if len(items) > 512:
        _branch(instance, items, best, deadline, publish)
        return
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
            if work % 256 == 0 and monotonic() >= deadline:
                return
            if not frontier or value > frontier[-1][1]:
                frontier.append((weight, value, mask))
                if len(frontier) > 16_384:
                    _branch(instance, items, best, deadline, publish)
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
    if monotonic() < deadline:
        prove("Completed the knapsack Pareto frontier")

def _branch(instance, items, best, deadline, publish):
    # A depth-first fractional relaxation keeps memory linear when a
    # Pareto frontier would be too large.
    weights, values = instance["weights"], instance["values"]
    capacity = instance["capacity"]
    prefix_weight, prefix_value = [0], [0]
    for index in items:
        if monotonic() >= deadline:
            return
        prefix_weight.append(prefix_weight[-1] + weights[index])
        prefix_value.append(prefix_value[-1] + values[index])

    selected = []
    pending = [(0, capacity, 0, 0, False)]
    while pending:
        if monotonic() >= deadline:
            return
        step, remaining, value, selected_count, included = pending.pop()
        del selected[selected_count:]
        # Include frames are visited first and inherit the current prefix.
        if included:
            selected.append(items[step - 1])
        end = bisect_right(prefix_weight, prefix_weight[step] + remaining) - 1
        feasible = value + prefix_value[end] - prefix_value[step]
        bound = feasible
        if end < len(items):
            index = items[end]
            spare = remaining - (prefix_weight[end] - prefix_weight[step])
            bound += spare * values[index] // weights[index]
        if bound <= best:
            continue
        if feasible > best:
            answer = sorted(selected + items[step:end])
            if monotonic() >= deadline or not publish(
                    {"selected": answer, "objective_value": feasible}):
                return
            best = feasible
        if bound <= best:
            continue
        index = items[step]
        pending.append((step + 1, remaining, value, len(selected), False))
        if weights[index] <= remaining:
            pending.append((step + 1, remaining - weights[index],
                            value + values[index], len(selected), True))
    if monotonic() < deadline:
        prove("Completed the knapsack branch-and-bound search")

"""

_ASSIGNMENT_FLOOR = """\
def floor(instance):
    return _greedy_assignment(instance["costs"])


def _greedy_assignment(costs, expired=None):
    available = set(range(len(costs)))
    assignment = []
    objective = 0
    for row in costs:
        if expired is not None and expired():
            return None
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
    initial = _greedy_assignment(costs, lambda: monotonic() >= deadline)
    if initial is None:
        return
    assignment = initial["assignment"]
    objective = best = initial["objective_value"]
    owner = [0] * size
    for row, column in enumerate(assignment):
        owner[column] = row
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
            if monotonic() >= deadline:
                return
            previous = predecessor[column]
            active_row = matched_row[previous] - 1
            matched_row[column] = active_row + 1

            # Complete the partial matching with the current assignments of
            # unprocessed rows. A swap keeps this witness feasible.
            target = column - 1
            old_column = assignment[active_row]
            if target != old_column:
                displaced = owner[target]
                objective += (costs[active_row][target] - costs[active_row][old_column]
                              + costs[displaced][old_column] - costs[displaced][target])
                assignment[active_row], assignment[displaced] = target, old_column
                owner[target], owner[old_column] = active_row, displaced
            column = previous
        if objective < best:
            if monotonic() >= deadline or not publish(
                    {"assignment": assignment.copy(), "objective_value": objective}):
                return
            best = objective
    if monotonic() < deadline:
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
    count = min(instance["machines"], len(durations))
    lower = max(max(durations), (sum(durations) + count - 1) // count)
    best = floor(instance)["objective_value"]
    if best == lower:
        prove("The makespan meets the largest-job and average-load bound")
        return
    order = _order(durations)
    loads = [0] * count
    allocation = [0] * len(order)
    # Each frame stores the next machine to try and the move to undo.
    # Scan earlier machines for symmetry so frames need only constant space.
    frames = [(0, -1, 0, 0)]
    while frames and best > lower:
        if monotonic() >= deadline:
            return
        depth = len(frames) - 1
        machine, parent_machine, parent_load, maximum = frames[-1]
        if maximum >= best:
            machine = count
        if machine < count and depth == len(order):
            if not publish({"machine_of": allocation.copy(), "objective_value": maximum}):
                return
            best = maximum
            machine = count
        if machine == count:
            frames.pop()
            if parent_machine >= 0:
                loads[parent_machine] = parent_load
            continue
        frames[-1] = (machine + 1, parent_machine, parent_load, maximum)
        job = order[depth]
        load = loads[machine]
        following = load + durations[job]
        if following >= best:
            continue
        for earlier in range(machine):
            if earlier % 256 == 0 and monotonic() >= deadline:
                return
            if loads[earlier] == load:
                break
        else:
            loads[machine] = following
            allocation[job] = machine
            frames.append((0, machine, load, max(maximum, following)))

    if monotonic() >= deadline:
        return
    if best == lower:
        prove("The makespan meets the largest-job and average-load bound")
    else:
        prove("Completed the search for a better machine allocation")
"""

_CONTRACTS = {
    "knapsack-v1": ("maximize", _knapsack, _KNAPSACK_FLOOR, _KNAPSACK_IMPROVE),
    "assignment-v1": ("minimize", _assignment, _ASSIGNMENT_FLOOR, _ASSIGNMENT_IMPROVE),
    "parallel-machines-v1": ("minimize", _machines, _MACHINES_FLOOR, _MACHINES_IMPROVE),
}
