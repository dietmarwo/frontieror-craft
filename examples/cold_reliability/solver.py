"""Exact development solvers for a cold-wrapper reliability campaign."""

from bisect import bisect_right


def answer(instance, chosen):
    items = instance["items"]
    if instance["family"] == "assignment":
        value = sum(items[i][j] for i, j in enumerate(chosen))
    else:
        value = sum(items[i][-1] for i in chosen)
    return {"chosen": chosen, "objective_value": value}


def floor(instance):
    if instance["family"] == "assignment":
        chosen = list(range(len(instance["items"])))
    else:
        chosen = []
    return answer(instance, chosen)


def knapsack(items, capacity):
    import numpy as np

    best = np.zeros(capacity + 1, dtype=np.int64)
    take = np.zeros((len(items), capacity + 1), dtype=np.bool_)
    for i, (weight, value) in enumerate(items):
        proposal = best[:-weight] + value
        take[i, weight:] = proposal > best[weight:]
        np.maximum(best[weight:], proposal, out=best[weight:])
    chosen = []
    for i in range(len(items) - 1, -1, -1):
        if take[i, capacity]:
            chosen.append(i)
            capacity -= items[i][0]
    return chosen


def intervals(items):
    order = sorted(range(len(items)), key=lambda i: items[i][1])
    ends = [items[i][1] for i in order]
    previous = [bisect_right(ends, items[i][0], hi=k)
                for k, i in enumerate(order)]
    best = [0] * (len(order) + 1)
    for k, i in enumerate(order):
        best[k + 1] = max(best[k], best[previous[k]] + items[i][2])
    chosen = []
    k = len(order)
    while k:
        if best[k] == best[k - 1]:
            k -= 1
        else:
            chosen.append(order[k - 1])
            k = previous[k - 1]
    return chosen


def improve(instance, start, deadline, publish):
    family = instance["family"]
    items = instance["items"]
    if family == "assignment":
        from scipy.optimize import linear_sum_assignment
        _, columns = linear_sum_assignment(items, maximize=True)
        chosen = columns.tolist()
    elif family == "knapsack":
        chosen = knapsack(items, instance["capacity"])
    else:
        chosen = intervals(items)
    publish(answer(instance, chosen))
    prove("exact synthetic optimization completed")
