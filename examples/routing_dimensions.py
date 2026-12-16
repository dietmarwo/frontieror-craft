"""Construct and improve integer point routes with OR-Tools Routing."""

from time import monotonic

from ortools.constraint_solver import pywrapcp, routing_enums_pb2


def model(cost, transit, windows, loads, capacities, starts, ends, *, duration=None,
          pairs=(), visit_penalties=None, policy=None):
    """Build with service included at the origin in each transit time.

    Pair tuples hold pickup, delivery, optional penalty, and an optional upper
    bound on the difference between their service starts. Cumul clocks are
    service-start times. Time windows must be nonnegative integer bounds.
    """
    manager = pywrapcp.RoutingIndexManager(len(cost), len(capacities), starts, ends)
    routing = pywrapcp.RoutingModel(manager)

    def binary(matrix):
        return lambda i, j: matrix[manager.IndexToNode(i)][manager.IndexToNode(j)]

    routing.SetArcCostEvaluatorOfAllVehicles(routing.RegisterTransitCallback(binary(cost)))
    transit_id = routing.RegisterTransitCallback(binary(transit))
    horizon = max(hi for _, hi in windows)
    routing.AddDimension(transit_id, horizon, horizon, False, "Time")
    clock = routing.GetDimensionOrDie("Time")
    load_id = routing.RegisterUnaryTransitCallback(lambda i: loads[manager.IndexToNode(i)])
    routing.AddDimensionWithVehicleCapacity(load_id, 0, capacities, True, "Load")

    for node, window in enumerate(windows):
        if node not in starts and node not in ends:
            clock.CumulVar(manager.NodeToIndex(node)).SetRange(*window)
    for v, (start, end) in enumerate(zip(starts, ends, strict=True)):
        clock.CumulVar(routing.Start(v)).SetRange(*windows[start])
        clock.CumulVar(routing.End(v)).SetRange(*windows[end])
        if duration is not None:
            clock.SetSpanUpperBoundForVehicle(duration, v)

    solver = routing.solver()
    for pickup, delivery, penalty, ride_span in pairs:
        p, d = manager.NodeToIndex(pickup), manager.NodeToIndex(delivery)
        routing.AddPickupAndDelivery(p, d)
        solver.Add(routing.VehicleVar(p) == routing.VehicleVar(d))
        active = routing.ActiveVar(p)
        if penalty is not None:
            routing.AddDisjunction([p], penalty)
            routing.AddDisjunction([d], 0)
            solver.Add(active == routing.ActiveVar(d))
        # Guard all pair time inequalities when either visit can be unperformed.
        unconstrained = 0 if penalty is None else horizon * (1 - active)
        solver.Add(clock.CumulVar(p) <= clock.CumulVar(d) + unconstrained)
        if ride_span is not None:
            solver.Add(clock.CumulVar(d) <= clock.CumulVar(p) + ride_span + unconstrained)
    if policy is not None:
        routing.SetPickupAndDeliveryPolicyOfAllVehicles(policy)
    for vertex, penalty in (visit_penalties or {}).items():
        routing.AddDisjunction([manager.NodeToIndex(vertex)], penalty)

    return manager, routing, clock


def search(routing, deadline, *, warm_routes=None, guided_search=True):
    """Search within the remaining wall time and retain a separate checked floor."""
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    if guided_search:
        params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    millis = int(1000 * (deadline - monotonic()))
    if millis <= 0:
        return None
    params.time_limit.FromMilliseconds(millis)
    if warm_routes is not None:
        routing.CloseModelWithParameters(params)
        warm = routing.ReadAssignmentFromRoutes(warm_routes, True)
    else:
        warm = None
    millis = int(1000 * (deadline - monotonic()))
    if millis <= 0:
        return None
    params.time_limit.FromMilliseconds(millis)
    if warm is not None:
        return routing.SolveFromAssignmentWithParameters(warm, params)
    return routing.SolveWithParameters(params)


def decode(manager, routing, clock, answer, vehicle_count):
    """Return original node positions and service-start clocks for every vehicle."""
    decoded = []
    for vehicle in range(vehicle_count):
        route, times = [], []
        index = routing.Start(vehicle)
        while not routing.IsEnd(index):
            route.append(manager.IndexToNode(index))
            times.append(answer.Min(clock.CumulVar(index)))
            index = answer.Value(routing.NextVar(index))
        route.append(manager.IndexToNode(index))
        times.append(answer.Min(clock.CumulVar(index)))
        decoded.append((route, times))
    return decoded
