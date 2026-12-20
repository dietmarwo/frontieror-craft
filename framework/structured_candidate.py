"""Optional, copyable helper for an already mapped, independently checked model."""


def structured_candidate(feature, instance, incumbent, validate, packages, deadline, seed=0,
                         events=None):
    """Try compatible installed helpers under an absolute monotonic deadline.

    Pass the allowed package names without pins, e.g. the keys of
    portfolio.package_declarations(packages). The caller owns the model mapping,
    an independent validate(instance, answer) and the process-level timeout.
    A valid prior is required. Only strict improvements survive validation.
    This function is self-contained for use in a generated solver: it uses the
    standard library only and imports the optional modules by name at run time.
    Installed helpers are probed, never their versions: an entry point with a
    start parameter gets the incumbent, and the LP-guided inventory start runs
    only with 'highspy' named, OR-Tools and PyJobShop absent and 30 s left.
    """
    from copy import deepcopy
    from importlib import import_module
    from inspect import signature
    import re
    import sys
    from math import isfinite
    from numbers import Real
    from time import monotonic

    def record(stage, status):
        if events is not None:
            events.append((stage, status))

    def number(value):
        # Accept NumPy scalars from a validator, never bool or NaN.
        return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)

    def checked(candidate):
        report = validate(instance, candidate)
        value = report.get('computed_objective_value')
        feasible = report.get('feasible')
        feasible = feasible is True or (type(feasible).__module__ == 'numpy'
                                        and type(feasible).__name__ in ('bool', 'bool_') and bool(feasible))
        if (not feasible or not number(value) or not number(candidate.get('objective_value'))
                or candidate['objective_value'] != value):
            raise ValueError('invalid candidate or inconsistent objective')
        return value

    if not isfinite(deadline) or isinstance(packages, str):
        raise ValueError('expected a finite deadline and a collection of package names')
    # Accept declarations such as 'lp_ip_craft==0.40.0' as well as bare names.
    allowed = {re.sub(r'[-_.]+', '-', str(name).partition('==')[0].strip().lower()) for name in packages}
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

    def whole(value):
        # Helpers take Python ints; convert integral NumPy or float values, refuse anything else.
        if isinstance(value, (list, tuple)):
            return [whole(item) for item in value]
        if isinstance(value, bool) or not number(value) or value != int(value):
            raise TypeError('not an integer')
        return int(value)

    def start(stage, plan):
        # The incumbent in the helper's start format, or None without those fields.
        try:
            if stage == 'inventory':
                return {'regular': whole(plan['regular']), 'express': whole(plan['express'])}
            return {'trips': [{key: whole(trip[key]) for key in ('vehicle', 'departure', 'route', 'board')}
                              for trip in plan['trips']], 'objective_value': whole(plan['objective_value'])}
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    # An LP-guided inventory start needs HiGHS, which cannot share a process with OR-Tools.
    if ('inventory' in actions and 'highspy' in allowed and not allowed & {'ortools', 'pyjobshop'}
            and not {'ortools', 'pyjobshop'} & set(sys.modules) and deadline - monotonic() >= 30):
        try:
            lp_start = getattr(import_module('lp_ip_craft.perishable'), 'lp_start', None)
            build_stages = getattr(import_module('lp_ip_craft.perishable_lp'), 'build_stages', None)
        except Exception:
            lp_start = None
        plan = start('inventory', best)
        if callable(lp_start) and callable(build_stages) and plan is not None:
            try:
                data = deepcopy(instance)
                budget = min(10.0, 0.23 * (deadline - monotonic()))
                answer = lp_start(data, time_limit=budget, model=build_stages(data), starting_plan=plan).plan
                value = checked(answer)
                if monotonic() >= deadline:
                    record('lp_start', 'late')
                elif value < cost:
                    best, cost = answer, value
                    record('lp_start', 'improved')
                else:
                    record('lp_start', 'retained')
            except Exception as error:
                record('lp_start', type(error).__name__)

    for stage in actions:
        if monotonic() >= deadline:
            record(stage, 'expired')
            break
        try:
            # Import by name, so the pasted source names no package that the request does not permit.
            module, name = {'inventory': ('lp_ip_craft.perishable', 'solve'),
                            'dispatch': ('scheduling_craft.shuttle', 'solve'),
                            'assignment': ('vrp_craft.fixed_route', 'assign')}[stage]
            run = getattr(import_module(module), name, None)
            if not callable(run):
                record(stage, 'unavailable')
                continue
            data = deepcopy(instance)
            args = {'trips': deepcopy(best['trips'])} if stage == 'assignment' else {'seed': seed}
            keyword = {'inventory': 'starting_plan', 'dispatch': 'initial'}.get(stage)
            try:
                keyword = keyword if keyword in signature(run).parameters else None
            except (TypeError, ValueError):
                keyword = None
            plan = start(stage, best) if keyword else None
            if plan is not None:
                # The installed helper takes a start: pass the checked incumbent.
                args[keyword] = plan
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
