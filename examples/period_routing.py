"""Move stock across days and verify the original objective after routing.

Run from the framework root with PYTHONPATH=. and the released vrp-craft and
SciPy installed. A caller can submit an existing audited delivery calendar.
"""

from framework.period_routing import Customer, Period, PeriodRouting, Service
from vrp_craft.rich import Vehicle


def model_parts():
    travel = ((0, 2, 2), (2, 0, 1), (2, 1, 0))
    customers = (
        Customer("A", 0, 4, (0, 4, 0), holding=1, allow_split_edit=True),
        Customer("B", 0, 1, (0, 1, 0), holding=1),
    )
    periods = tuple(
        Period(
            day, 5, travel, travel, (("truck-7", Vehicle(0, 5, 5, 1, 0, 10)),),
            (Service(1, 0, 8, eligible=("truck-7",)), Service(2, 0, 8)),
        )
        for day in ("Mon", "Tue", "Wed")
    )
    return customers, periods


def main():
    customers, periods = model_parts()
    model = PeriodRouting(customers, periods, service="before_consumption")
    incumbent = model.build(((4, 0), (0, 1), (0, 0)))
    split = model.price_move(incumbent, customer="A", source="Mon", target="Tue", quantity=2)
    merged = model.price_move(incumbent, customer="A", source="Mon", target="Tue")
    initialized = model.build()
    assert split.objective == 21
    assert merged.objective == initialized.objective == 10
    assert incumbent.objective == 22
    for state in (incumbent, split, merged, initialized):
        print(state.objective, state.calendar, state.inventory, state.periods)


if __name__ == "__main__":
    main()
