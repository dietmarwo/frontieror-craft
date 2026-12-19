"""Optional, copyable helper for an already mapped, independently checked model."""


def structured_candidate(feature, instance, incumbent, validate, packages, deadline, seed=0,
                         events=None):
    """Try compatible installed helpers under an absolute monotonic deadline.

    Pass the allowed package names without pins, e.g. the keys of
    portfolio.package_declarations(packages). The caller owns the model mapping,
    an independent validate(instance, answer) and the process-level timeout.
    A valid prior is required. Only strict improvements survive validation.
    This function is self-contained for use in a generated solver.
    """
    from copy import deepcopy
    from math import isfinite
    from time import monotonic

    def record(stage, status):
        if events is not None:
            events.append((stage, status))

    def checked(candidate):
        report = validate(instance, candidate)
        value = report.get('computed_objective_value')
        if (report.get('feasible') is not True or type(value) not in (int, float)
                or not isfinite(value) or type(candidate.get('objective_value')) not in (int, float)
                or candidate['objective_value'] != value):
            raise ValueError('invalid candidate or inconsistent objective')
        return value

    if not isfinite(deadline) or isinstance(packages, str):
        raise ValueError('expected a finite deadline and a collection of package names')
    allowed = set(packages)
    best = incumbent
    cost = checked(incumbent)
    actions = []
    if feature == 'perishable_scenario_tree' and 'lp-ip-craft' in allowed:
        actions.append('inventory')
    if feature == 'fixed_route_shuttle':
        if 'scheduling-craft' in allowed and 'ortools' in allowed:
            actions.append('dispatch')
        if 'vrp-craft' in allowed:
            actions.append('assignment')

    for stage in actions:
        if monotonic() >= deadline:
            record(stage, 'expired')
            break
        try:
            if stage == 'inventory':
                from lp_ip_craft.perishable import solve as run
            elif stage == 'dispatch':
                from scheduling_craft.shuttle import solve as run
            else:
                from vrp_craft.fixed_route import assign as run
            if not callable(run):
                record(stage, 'unavailable')
                continue
            data = deepcopy(instance)
            args = {'trips': deepcopy(best['trips'])} if stage == 'assignment' else {'seed': seed}
            seconds = deadline - monotonic()
            if seconds <= 0:
                record(stage, 'expired')
                break
            reserve = min(0.2, seconds * 0.10) if stage == 'dispatch' and 'assignment' in actions else 0
            answer = run(data, time_limit=(seconds - reserve) * 0.96, **args)
            if answer is None:
                record(stage, 'no witness')
                continue
            value = checked(answer)
            if monotonic() >= deadline:
                record(stage, 'late')
                break
            if value < cost:
                best, cost = answer, value
                record(stage, 'improved')
            else:
                record(stage, 'retained')
        except Exception as error:
            # An optional backend failure must leave the checked answer usable.
            record(stage, type(error).__name__)
    return best
