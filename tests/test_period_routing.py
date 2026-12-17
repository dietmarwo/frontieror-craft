import unittest
from dataclasses import replace
from unittest.mock import patch

from examples.period_routing import model_parts
from framework.period_routing import DeadlineReached, InfeasibleCalendar, PeriodRouting, Service


class PeriodRoutingTests(unittest.TestCase):
    def setUp(self):
        self.customers, self.periods = model_parts()
        self.model = PeriodRouting(self.customers, self.periods, service="before_consumption")

    def test_construct_split_merge_and_price(self):
        state = self.model.build(((4, 0), (0, 1), (0, 0)))
        split = self.model.price_move(state, customer="A", source="Mon", target="Tue", quantity=2)
        merged = self.model.price_move(state, customer="A", source="Mon", target="Tue")
        self.assertEqual((state.objective, split.objective, merged.objective), (22, 21, 10))
        self.assertIs(state.periods[2], merged.periods[2])
        self.assertEqual(self.model.build().calendar, merged.calendar)
        self.assertEqual(merged.periods[1].routes, (("truck-7", ("A", "B")),))
        self.assertEqual(merged.periods[1].timing[0].load, 5)
        self.assertEqual(merged.periods[1].timing[0].stops[0].start, 2)
        before = self.model._route.cache_info()
        self.model.price_move(state, customer="A", source="Mon", target="Tue")
        self.assertEqual(self.model._route.cache_info().hits - before.hits, 2)

    def test_alternate_service_and_storage(self):
        with self.assertRaises(InfeasibleCalendar):
            PeriodRouting(self.customers, self.periods, service="after_consumption").build(
                ((0, 0), (4, 1), (0, 0))
            )
        after = PeriodRouting(self.customers, self.periods, service="after_consumption")
        self.assertEqual(after.build().calendar, ((4, 1), (0, 0), (0, 0)))
        with self.assertRaises(InfeasibleCalendar):
            self.model.build(((1, 0), (4, 1), (0, 0)))

    def test_failed_route_is_atomic(self):
        periods = (self.periods[0], replace(self.periods[1], service=(
            Service(1, 0, 0, eligible=("truck-7",)), self.periods[1].service[1]
        )), self.periods[2])
        model = PeriodRouting(self.customers, periods, service="before_consumption")
        state = model.build(((4, 0), (0, 1), (0, 0)))
        self.assertIsNone(model.price_move(state, customer="A", source="Mon", target="Tue"))
        self.assertEqual(state, model.build(state.calendar))
        self.assertEqual(state.inventory, ((4, 0), (0, 0), (0, 0)))

    def test_original_objective_and_later_stock(self):
        def score(quantities, inventory, routes):
            return sum(route.cost for route in routes) + 20 * quantities[1][0]

        model = PeriodRouting(self.customers, self.periods, service="before_consumption",
                              objective=score)
        state = model.build(((4, 0), (0, 1), (0, 0)))
        merged = model.price_move(state, customer="A", source="Mon", target="Tue")
        self.assertGreater(merged.objective, state.objective)
        self.assertIsNone(model.price_move(merged, customer="A", source="Tue", target="Wed"))
        with self.assertRaises(ValueError):
            self.model.price_move(merged, customer="A", source="Tue", target="Mon")

    def test_improvement_finds_a_split_when_full_move_cannot_fit(self):
        key, truck = self.periods[1].fleet[0]
        monday = replace(self.periods[0], service=(self.periods[0].service[0], None))
        tuesday = replace(self.periods[1], fleet=((key, replace(truck, capacity=3)),))
        periods = (monday, tuesday, self.periods[2])
        model = PeriodRouting(self.customers, periods, service="before_consumption")
        state = model.build(((4, 0), (0, 1), (0, 0)))
        improved = model.improve(state)
        self.assertEqual(improved.calendar, ((2, 0), (2, 1), (0, 0)))
        self.assertEqual(improved.objective, 21)
        self.assertIs(model.improve(state, max_attempts=0), state)
        self.assertIs(model.improve(improved), improved)

    def test_absolute_deadline_and_solver_limits(self):
        from scipy.optimize import milp
        from vrp_craft import rich

        clock = [10.0]
        route_limits = []
        inventory_limits = []
        solve_route = rich.solve

        def solve_inventory(*args, **kwargs):
            inventory_limits.append(kwargs["options"]["time_limit"])
            clock[0] += 1
            return milp(*args, **kwargs)

        def route(*args, **kwargs):
            route_limits.append(kwargs["time_limit"])
            clock[0] += 1
            return solve_route(*args, **kwargs)

        with (
            patch("framework.period_routing.monotonic", side_effect=lambda: clock[0]),
            patch("scipy.optimize.milp", side_effect=solve_inventory),
            patch.object(rich, "solve", side_effect=route),
        ):
            model = PeriodRouting(self.customers, self.periods, service="before_consumption",
                                  deadline=15, reserve=1)
            state = model.build(((4, 0), (0, 1), (0, 0)))
            self.assertEqual(model.initial_calendar(), ((0, 0), (4, 1), (0, 0)))
            self.assertEqual(route_limits, [4, 3])
            self.assertEqual(inventory_limits, [2])
            # The next route returns after crossing the shared usable cutoff.
            self.assertIs(model.improve(state), state)
            self.assertEqual(route_limits, [4, 3, 1])
            self.assertIsNone(model.price_move(state, customer="A", source="Mon", target="Tue"))
            self.assertIs(model.improve(state), state)
            with self.assertRaises(DeadlineReached):
                model.build(state.calendar)
            with self.assertRaises(DeadlineReached):
                model.initial_calendar()


if __name__ == "__main__":
    unittest.main()
