"""Inventory calendars coupled to checked, heterogeneous period routes.

Periods use integer quantities. Production is available for dispatch in its
period, with no upstream storage. Each positive delivery is one stop served
by one vehicle. Original customer, vehicle and period IDs survive translation.
"""

from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import chain
from math import isfinite
from time import monotonic
from typing import Literal

from vrp_craft import rich

Calendar = tuple[tuple[int, ...], ...]


@dataclass(frozen=True)
class Customer:
    id: Hashable
    initial: int
    storage: int
    demand: tuple[int, ...]
    holding: int = 0
    allow_split_edit: bool = False
    terminal_min: int = 0


@dataclass(frozen=True)
class Service:
    node: int
    opens: int
    closes: int
    duration: int = 0
    cost: int = 0
    eligible: tuple[Hashable, ...] = ()


@dataclass(frozen=True)
class Period:
    id: Hashable
    production_limit: int
    cost: tuple[tuple[int, ...], ...]
    time: tuple[tuple[int, ...], ...]
    fleet: tuple[tuple[Hashable, rich.Vehicle], ...]
    service: tuple[Service | None, ...]
    production_cost: int = 0


@dataclass(frozen=True)
class RouteTiming:
    vehicle: Hashable
    cost: int
    load: int
    finish: int
    stops: tuple[rich.Stop, ...]


@dataclass(frozen=True)
class RoutedPeriod:
    id: Hashable
    cost: int
    routes: tuple[tuple[Hashable, tuple[Hashable, ...]], ...]
    timing: tuple[RouteTiming, ...]


@dataclass(frozen=True)
class State:
    calendar: Calendar
    inventory: Calendar
    periods: tuple[RoutedPeriod, ...]
    objective: int | float
    _owner: object = field(repr=False, compare=False)


class InfeasibleCalendar(ValueError):
    """The calendar or one of its required period routes could not be built."""


class DeadlineReached(TimeoutError):
    """The shared monotonic deadline has no usable time remaining."""


class PeriodRouting:
    """Use one absolute monotonic deadline for construction and all edits.

    SciPy/HiGHS and the native tour oracle accept cooperative time limits.
    Neither call can be interrupted in Python. A reserve leaves time for
    solver return overhead and emission. Results arriving after the usable
    cutoff are discarded. User objective callbacks should return promptly.
    """
    def __init__(
        self,
        customers: tuple[Customer, ...],
        periods: tuple[Period, ...],
        *,
        service: Literal["before_consumption", "after_consumption"],
        objective: Callable[[Calendar, Calendar, tuple[RoutedPeriod, ...]], int | float]
        | None = None,
        exact: bool = True,
        max_work: int = 100000,
        time_limit: float | None = None,
        cache_size: int = 256,
        deadline: float | None = None,
        reserve: float = 0.01,
    ):
        if service not in ("before_consumption", "after_consumption"):
            raise ValueError("Specify when deliveries become available")
        if not customers or not periods:
            raise ValueError("At least one customer and period are required")
        if len({p.id for p in periods}) != len(periods):
            raise ValueError("Period IDs must be unique")
        if len({c.id for c in customers}) != len(customers):
            raise ValueError("Customer IDs must be unique")
        for c in customers:
            if len(c.demand) != len(periods) or any(
                type(q) is not int or q < 0
                for q in (*c.demand, c.initial, c.storage, c.terminal_min)
            ) or max(c.initial, c.terminal_min) > c.storage:
                raise ValueError(f"Invalid inventory data for {c.id!r}")
        for p in periods:
            ids = {key for key, _ in p.fleet}
            if len(p.service) != len(customers) or len(ids) != len(p.fleet):
                raise ValueError(f"Invalid service or fleet dimensions in {p.id!r}")
            if type(p.production_limit) is not int or p.production_limit < 0:
                raise ValueError(f"Invalid production limit in {p.id!r}")
            if any(s is not None and set(s.eligible) - ids for s in p.service):
                raise ValueError(f"Unknown eligible vehicle in {p.id!r}")

        if deadline is not None and not isfinite(deadline):
            raise ValueError("Deadline must be a finite absolute monotonic time")
        if not isfinite(reserve) or reserve < 0:
            raise ValueError("Deadline reserve must be finite and nonnegative")
        self._deadline = deadline
        self._reserve = reserve
        self.customers = customers
        self._owner = object()
        self._customers_by_id = {c.id: i for i, c in enumerate(customers)}
        self._periods_by_id = {p.id: t for t, p in enumerate(periods)}
        self.periods = periods
        self.before = service == "before_consumption"
        self.objective = objective
        # Cache successful immutable results by the whole period problem and
        # quantities. Exceptions (including search limits) are never cached.
        self._route = lru_cache(maxsize=cache_size)(self._make_route_solver(
            exact, max_work, time_limit
        ))

    def _remaining(self, limit=None):
        if self._deadline is None:
            return limit
        remaining = self._deadline - self._reserve - monotonic()
        if remaining <= 0:
            raise DeadlineReached("The period-routing deadline has been reached")
        return remaining if limit is None else min(remaining, limit)

    def _make_route_solver(self, exact, max_work, time_limit):
        customer_ids = tuple(c.id for c in self.customers)

        def solve(period: Period, quantities: tuple[int, ...]) -> RoutedPeriod:
            vehicle_index = {key: i for i, (key, _) in enumerate(period.fleet)}
            tasks, ids = [], []
            for customer, service, quantity in zip(customer_ids, period.service, quantities):
                if not quantity:
                    continue
                ids.append(customer)
                tasks.append(rich.Task(
                    (rich.Mode(service.node, service.node, service.cost, service.duration),),
                    quantity, service.opens, service.closes,
                    tuple(vehicle_index[key] for key in service.eligible),
                ))
            if not tasks:
                return RoutedPeriod(
                    period.id, 0, tuple((key, ()) for key, _ in period.fleet),
                    tuple(RouteTiming(key, 0, 0, vehicle.start, ()) for key, vehicle in period.fleet),
                )
            if not period.fleet:
                raise InfeasibleCalendar(f"No vehicle in period {period.id!r}")
            problem = rich.Problem(period.cost, period.time, tasks,
                                   tuple(v for _, v in period.fleet))
            result = rich.solve(problem, exact=exact, max_work=max_work,
                                time_limit=self._remaining(time_limit))
            self._remaining()
            if result.plan is None:
                raise InfeasibleCalendar(
                    f"Period {period.id!r} has no route incumbent ({result.status}, {result.stop})"
                )
            audit = rich.check(problem, result.plan)
            self._remaining()
            routes = tuple(
                (key, tuple(ids[visit.task] for visit in route))
                for (key, _), route in zip(period.fleet, result.plan)
            )
            timing = tuple(
                RouteTiming(key, route.cost, route.load, route.finish, tuple(route.stops))
                for (key, _), route in zip(period.fleet, audit.routes)
            )
            return RoutedPeriod(period.id, audit.cost, routes, timing)

        return solve

    def _delivery_bound(self, period, service):
        if service is None:
            return 0
        return max((v.capacity for key, v in period.fleet
                    if not service.eligible or key in service.eligible), default=0)

    def initial_calendar(self) -> Calendar:
        """Build an integer inventory witness with SciPy/HiGHS.

        It incorporates dispatch and individual stop capacity bounds. Joint
        routing feasibility is tested by build(); a caller can pass another
        calendar if a valid inventory witness cannot be routed.
        """
        self._remaining()
        import numpy as np
        from scipy.optimize import Bounds, LinearConstraint, milp
        from scipy.sparse import coo_matrix

        n = len(self.customers)
        size = len(self.periods) * n
        rows, cols, values, lower, upper = [], [], [], [], []

        def row(entries, minimum, maximum):
            for col, value in entries:
                rows.append(len(lower))
                cols.append(col)
                values.append(value)
            lower.append(minimum)
            upper.append(maximum)

        lb = np.zeros(2 * size)
        ub = np.zeros(2 * size)
        cost = np.zeros(2 * size)
        for t, period in enumerate(self.periods):
            self._remaining()
            row(((t * n + i, 1) for i in range(n)), 0, period.production_limit)
            for i, c in enumerate(self.customers):
                q = t * n + i
                stock = size + q
                demand = c.demand[t]
                ub[q] = self._delivery_bound(period, period.service[i])
                ub[stock] = c.storage - demand if self.before else c.storage
                if t == len(self.periods) - 1:
                    lb[stock] = c.terminal_min
                if ub[stock] < lb[stock]:
                    raise InfeasibleCalendar(f"Storage in period {period.id!r} is insufficient")
                balance = [(stock, 1), (q, -1)]
                rhs = -demand
                if t:
                    balance.append((stock - n, -1))
                    if not self.before:
                        row([(stock - n, 1)], demand, np.inf)
                else:
                    rhs += c.initial
                    if not self.before and c.initial < demand:
                        raise InfeasibleCalendar(f"Initial stock for {c.id!r} is insufficient")
                row(balance, rhs, rhs)
                cost[q] = period.production_cost
                cost[stock] = c.holding
        matrix = coo_matrix((values, (rows, cols)), shape=(len(lower), 2 * size)).tocsc()
        seconds = self._remaining()
        result = milp(cost, integrality=np.ones(2 * size), bounds=Bounds(lb, ub),
                      constraints=LinearConstraint(matrix, lower, upper),
                      options={} if seconds is None else {"time_limit": seconds})
        self._remaining()
        if result.x is None:
            raise InfeasibleCalendar(f"Inventory construction failed ({result.message})")
        return tuple(tuple(round(q) for q in result.x[t*n:(t+1)*n])
                     for t in range(len(self.periods)))

    def _inventory(self, calendar):
        if len(calendar) != len(self.periods):
            raise InfeasibleCalendar("Expected one delivery row per period")
        stock = tuple(c.initial for c in self.customers)
        inventory = []
        for t, (period, quantities) in enumerate(zip(self.periods, calendar)):
            self._remaining()
            if len(quantities) != len(self.customers) or any(
                type(q) is not int or q < 0 for q in quantities
            ) or sum(quantities) > period.production_limit:
                raise InfeasibleCalendar(f"Invalid dispatch in period {period.id!r}")
            ending = []
            for c, opening, quantity, service in zip(
                self.customers, stock, quantities, period.service
            ):
                if quantity > self._delivery_bound(period, service):
                    raise InfeasibleCalendar(f"Invalid delivery to {c.id!r} in {period.id!r}")
                closing = opening + quantity - c.demand[t]
                if self.before:
                    valid = closing >= 0 and opening + quantity <= c.storage
                else:
                    valid = opening >= c.demand[t] and closing <= c.storage
                if not valid:
                    raise InfeasibleCalendar(f"Invalid stock for {c.id!r} in {period.id!r}")
                ending.append(closing)
            stock = tuple(ending)
            inventory.append(stock)
        if any(q < c.terminal_min for q, c in zip(stock, self.customers)):
            raise InfeasibleCalendar("Terminal stock is insufficient")
        return tuple(inventory)

    def build(self, calendar: Calendar | None = None) -> State:
        """Build and independently check the inventory and route witness."""
        if calendar is None:
            calendar = self.initial_calendar()
        calendar = tuple(tuple(row) for row in calendar)
        return self._evaluate(calendar)

    def _evaluate(self, calendar, previous=None, affected=()):
        inventory = self._inventory(calendar)
        route_list = []
        for t, (period, quantities) in enumerate(zip(self.periods, calendar)):
            self._remaining()
            if previous is None or t in affected:
                route_list.append(self._route(period, quantities))
            else:
                route_list.append(previous.periods[t])
        routes = tuple(route_list)
        if self.objective is None:
            value = sum(route.cost + p.production_cost * sum(q)
                        for route, p, q in zip(routes, self.periods, calendar))
            value += sum(c.holding * q for row in inventory for c, q in zip(self.customers, row))
        else:
            value = self.objective(calendar, inventory, routes)
            if not isfinite(value):
                raise ValueError("The original objective must be finite")
        self._remaining()
        return State(calendar, inventory, routes, value, self._owner)

    def price_move(self, state: State, *, customer, source, target, quantity=None) -> State | None:
        """Return a fully checked adjacent-period edit, or None if no witness.

        Compare the two objective values to decide whether to keep the edit.
        The incumbent is immutable, including when either affected route fails.
        Internal matrix positions are never exposed as IDs.
        """
        if state._owner is not self._owner:
            raise ValueError("The incumbent belongs to another period model")
        try:
            i = self._customers_by_id[customer]
            a, b = self._periods_by_id[source], self._periods_by_id[target]
        except KeyError as exc:
            raise ValueError("Unknown customer or period") from exc
        if abs(a - b) != 1:
            raise ValueError("Move endpoints must be adjacent periods")
        available = state.calendar[a][i]
        quantity = available if quantity is None else quantity
        if type(quantity) is not int or quantity <= 0 or quantity > available:
            raise ValueError("Move quantity must be positive and available")
        if quantity < available and not self.customers[i].allow_split_edit:
            raise ValueError("Partial moves are disabled for this customer")
        calendar = [list(row) for row in state.calendar]
        calendar[a][i] -= quantity
        calendar[b][i] += quantity
        try:
            return self._evaluate(tuple(tuple(row) for row in calendar), state, (a, b))
        except (InfeasibleCalendar, DeadlineReached):
            return None

    def improve(self, state: State, *, max_attempts: int = 100) -> State:
        """Find strict improvements by restarting after each accepted edit.

        Try all whole moves before splits. For an allowed split, try integer
        quantities starting at one. Stop at a local minimum, the attempt
        limit or the shared deadline and return the last checked incumbent.
        """
        if state._owner is not self._owner:
            raise ValueError("The incumbent belongs to another period model")
        if type(max_attempts) is not int or max_attempts < 0:
            raise ValueError("The edit attempt limit must be a nonnegative integer")
        attempts = 0
        while attempts < max_attempts:
            try:
                for customer, source, target, quantity in chain(
                    self._moves(state, partial=False), self._moves(state, partial=True)
                ):
                    self._remaining()
                    candidate = self.price_move(state, customer=customer, source=source,
                                                target=target, quantity=quantity)
                    attempts += 1
                    self._remaining()
                    if candidate is not None and candidate.objective < state.objective:
                        state = candidate
                        break
                    if attempts >= max_attempts:
                        return state
                else:
                    return state
            except DeadlineReached:
                return state
        return state

    def _moves(self, state, *, partial):
        for t, row in enumerate(state.calendar):
            self._remaining()
            for c, quantity in zip(self.customers, row):
                self._remaining()
                if not quantity or (partial and not c.allow_split_edit):
                    continue
                amounts = range(1, quantity) if partial else (quantity,)
                for other in (t - 1, t + 1):
                    if 0 <= other < len(self.periods):
                        for amount in amounts:
                            yield c.id, self.periods[t].id, self.periods[other].id, amount
