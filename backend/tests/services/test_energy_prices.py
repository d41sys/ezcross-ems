"""Every algorithm is charged the same for the same energy."""

import numpy as np
import pytest
from ezcross_engine import Scenario, run_optimization
from ezcross_engine.building import Building
from ezcross_engine.devices import Battery
from ezcross_engine.district import District

from app.services.energy_prices import cost_without_batteries, energy_prices
from app.services.experiment_runner import (
    _build_energy_profile,
    _build_forecast,
    _opt_metrics,
)

HOURS = 48
ALGORITHMS = ("rule_based", "milp", "mpc", "district_milp", "ai_dispatch")
SUN = tuple(6.0 if 9 <= hour % 24 <= 16 else 0.0 for hour in range(HOURS))
LOAD = tuple(3.0 if 17 <= hour % 24 <= 22 else 1.0 for hour in range(HOURS))


def scenario(
    uploaded: list[float] | None, *, battery: bool = True, limit: float = 50.0
):
    prices = energy_prices(uploaded, HOURS)
    forecast = _build_forecast(
        demand_values=LOAD, pv_values=SUN, year=2024, prices=prices
    )
    cells = Battery(
        name="battery", capacity_kwh=10.0, max_charge_kw=4.0, max_discharge_kw=4.0
    )
    district = District(
        name="street",
        buildings=(
            Building(
                name="home",
                energy_profile=_build_energy_profile(LOAD),
                battery=cells if battery else None,
            ),
        ),
        grid_limit_kw=limit,
        horizon_hours=HOURS,
    )
    return prices, Scenario(
        name="street",
        district=district,
        forecasts=forecast,
        horizon_hours=HOURS,
    )


def test_energy_is_bought_and_sold_at_flat_prices_without_a_file() -> None:
    for missing in (None, []):
        prices = energy_prices(missing, 3)
        assert prices.import_eur_kwh.tolist() == [0.25] * 3
        assert prices.export_eur_kwh.tolist() == [0.08] * 3
        assert prices.summary()["source"] == "flat"


def test_energy_is_sold_at_the_price_of_the_file() -> None:
    prices = energy_prices([0.1, -0.02, 0.3], 3)
    assert prices.import_eur_kwh.tolist() == [0.1, -0.02, 0.3]
    assert prices.export_eur_kwh.tolist() == [0.1, -0.02, 0.3]


def test_a_file_in_mwh_or_quarter_hours_or_too_short_is_read_as_hours() -> None:
    assert energy_prices([200.0, 300.0], 2).import_eur_kwh.tolist() == [0.2, 0.3]
    quarters = energy_prices([0.1, 0.2, 0.3, 0.4] * 2, 2)
    assert quarters.import_eur_kwh.tolist() == pytest.approx([0.25, 0.25])
    short = energy_prices([200.0], 2)
    assert short.import_eur_kwh.tolist() == [0.2, 0.25]
    assert short.export_eur_kwh.tolist() == [0.2, 0.08]


def test_a_file_with_a_hole_or_a_run_of_no_hours_is_refused() -> None:
    with pytest.raises(ValueError, match="non-finite"):
        energy_prices([0.1, float("nan")], 2)
    with pytest.raises(ValueError, match="at least one hour"):
        energy_prices(None, 0)


@pytest.mark.parametrize("uploaded", [None, [0.05, 0.2, 0.35, 0.1] * 12])
def test_the_same_energy_costs_the_same_whichever_algorithm_planned_it(
    uploaded: list[float] | None,
) -> None:
    prices, street = scenario(uploaded, battery=False)
    costs = {
        name: prices.cost(run_optimization(street, algorithm=name))
        for name in ALGORITHMS
    }
    bought = sum(
        max(0.0, d - s) * p for d, s, p in zip(LOAD, SUN, prices.import_eur_kwh)
    )
    sold = sum(max(0.0, s - d) * p for d, s, p in zip(LOAD, SUN, prices.export_eur_kwh))
    for name, cost in costs.items():
        assert cost == pytest.approx(bought - sold, abs=0.02), name


@pytest.mark.parametrize("name", ALGORITHMS)
@pytest.mark.parametrize("uploaded", [None, [0.05, 0.2, 0.35, 0.1] * 12])
def test_an_algorithm_reports_the_cost_at_the_prices_it_got(
    name: str, uploaded: list[float] | None
) -> None:
    prices, street = scenario(uploaded)
    solution = run_optimization(street, algorithm=name)
    assert solution.scalars["total_cost_eur"] == pytest.approx(
        prices.cost(solution), abs=0.02
    )
    both_ways = np.minimum(
        solution.sequences["grid_import_kw"].values,
        solution.sequences["grid_export_kw"].values,
    )
    assert both_ways.max() < 1e-3


def test_a_battery_saves_what_the_bill_is_lower_than_without_it() -> None:
    prices, street = scenario(None)
    without = cost_without_batteries(street, prices)
    kpis, bills = _opt_metrics(
        run_optimization(street, algorithm="milp"), ["total_cost_eur"], prices, without
    )
    assert bills["battery_saving_eur"] == pytest.approx(
        without - kpis["total_cost_eur"]
    )
    assert bills["battery_saving_eur"] > 0


def test_a_grid_too_small_without_batteries_gives_no_saving() -> None:
    prices, street = scenario(None, limit=2.0)
    assert cost_without_batteries(street, prices) is None


def test_the_saving_of_an_aggregator_is_that_of_its_customers() -> None:
    prices, street = scenario(None)
    street = street.model_copy(update={"metadata": {"mip_rel_gap": 0.5}})
    solution = run_optimization(street, algorithm="day_ahead_aggregator")
    kpis, bills = _opt_metrics(solution, ["total_cost_eur"], prices, 1.0)
    assert bills["battery_saving_eur"] == solution.scalars["coordination_savings_eur"]
    assert kpis["total_cost_eur"] == pytest.approx(prices.cost(solution))
