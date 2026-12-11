from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from ezcross_engine import Building, District, ForecastBundle, Scenario
from ezcross_engine.algorithms.ai_dispatch import (
    SimpleAIDispatch,
    _Action,
    _simulate_step,
)
from ezcross_engine.algorithms.day_ahead_aggregator import DayAheadAggregator
from ezcross_engine.algorithms.qmix import QMIX
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.timeseries import TimeSeries


def _building(
    name: str,
    demand: tuple[float, ...],
    pv: tuple[float, ...] | None = None,
    battery: Battery | None = None,
) -> Building:
    return Building(
        name=name,
        energy_profile=EnergyProfile(values=demand),
        pv_generation=EnergyProfile(values=pv) if pv is not None else None,
        battery=battery,
    )


def _scenario(
    buildings: tuple[Building, ...],
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    *,
    grid_limit: float = 10.0,
    offset: int = 0,
    horizon: int | None = None,
    price: float = 0.25,
    export_price: float = 0.08,
) -> Scenario:
    timestamps = tuple(
        datetime(2021, 1, 1) + timedelta(minutes=15 * i) for i in range(len(demand))
    )

    def series(kind: str, values: tuple[float, ...], unit: str = "kW") -> TimeSeries:
        return TimeSeries(
            timestamps=timestamps,
            values=values,
            cadence_minutes=15,
            kind=kind,
            unit=unit,
        )

    return Scenario(
        name="dispatch-accounting",
        district=District(
            buildings=buildings, grid_limit_kw=grid_limit, horizon_hours=len(demand)
        ),
        forecasts=ForecastBundle(
            demand=series("electric_demand", demand),
            pv=series("pv_generation", pv),
            price=series("price", (price,) * len(demand), "EUR/kWh"),
            pricing_export=series(
                "export_price", (export_price,) * len(demand), "EUR/kWh"
            ),
        ),
        horizon_hours=horizon if horizon is not None else len(demand),
        start_offset_hours=offset,
        runtime_cadence_minutes=15,
        overrides={"qmix_episodes": 1.0, "ai_episodes": 32.0},
    )


def test_day_ahead_does_not_assign_already_accounted_pv_to_other_buildings() -> None:
    scenario = _scenario(
        (_building("solar", (5.0,), (6.0,)), _building("load", (5.0,))),
        (10.0,),
        (6.0,),
    )

    solution = DayAheadAggregator().solve(scenario)

    assert solution.sequences["building_pv_kw"].values.tolist() == [[6.0, 0.0]]
    assert solution.kpis.grid_import_kwh == pytest.approx((10.0 - 6.0) * 0.25)


def test_day_ahead_reports_quarter_hour_pv_curtailment() -> None:
    scenario = _scenario((_building("solar", (5.0,), (20.0,)),), (5.0,), (20.0,))

    solution = DayAheadAggregator().solve(scenario)

    assert solution.kpis.pv_curtailed_kwh == pytest.approx((20.0 - 5.0 - 10.0) * 0.25)
    assert solution.kpis.self_consumption_pct == pytest.approx(5.0 / 20.0 * 100.0)


def test_ai_dispatch_charges_to_soc_ceiling_with_losses() -> None:
    battery = Battery(
        capacity_kwh=10.0,
        max_charge_kw=8.0,
        max_discharge_kw=8.0,
        charge_efficiency=0.8,
        soc_min=0.1,
        soc_max=0.9,
        soc_initial=0.8,
    )

    step = _simulate_step(
        demand_kw=5.0,
        pv_kw=12.0,
        action=_Action("charge", 1.0),
        soc=8.0,
        battery=battery,
        grid_limit_kw=10.0,
        dt_hours=0.25,
        power_use_factor=1.0,
    )

    # 1 kWh of headroom at 80% efficiency over a quarter hour is 5 kW at the terminals.
    assert step.charge_kw == pytest.approx(1.0 / (0.25 * 0.8))
    assert step.soc == pytest.approx(9.0)


def test_ai_dispatch_rejects_nonfinite_tariff(monkeypatch: pytest.MonkeyPatch) -> None:
    building = _building("load", (2.0,))
    with pytest.raises(ValidationError, match="finite number"):
        _scenario((building,), (2.0,), (0.0,), price=float("nan"))

    # TimeSeries rejects NaN at construction and slicing rebuilds the series, so
    # bypass both to reach the dispatch guard.
    scenario = _scenario((building,), (2.0,), (0.0,))
    assert scenario.forecasts.price is not None
    nan_price = scenario.forecasts.price.model_copy(update={"values": (float("nan"),)})
    forecasts = scenario.forecasts.model_copy(update={"price": nan_price})
    monkeypatch.setattr(Scenario, "slice_forecasts", lambda self: forecasts)

    with pytest.raises(ValueError, match="price forecast contains non-finite values"):
        SimpleAIDispatch().solve(scenario)


def test_qmix_solves_requested_forecast_window() -> None:
    pytest.importorskip("torch")
    scenario = _scenario(
        (_building("load", (1.0, 4.0, 5.0, 9.0)),),
        (1.0, 4.0, 5.0, 9.0),
        (0.0, 0.0, 0.0, 0.0),
        offset=1,
        horizon=2,
    )

    solution = QMIX().solve(scenario)

    assert solution.metadata.solver == "qmix-torch"
    assert solution.sequences.indexes["time"].to_pydatetime().tolist() == list(
        scenario.forecasts.demand.timestamps[1:3]
    )
    assert [step.grid_import_kw for step in solution.dispatch] == [4.0, 5.0]
    assert solution.kpis.grid_import_kwh == pytest.approx((4.0 + 5.0) * 0.25)


def test_qmix_leaves_caller_torch_rng_stream_unchanged() -> None:
    torch = pytest.importorskip("torch")
    scenario = _scenario((_building("load", (2.0,)),), (2.0,), (0.0,))

    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(197)
        expected = torch.rand(4)
        torch.random.default_generator.manual_seed(197)
        solution = QMIX().solve(scenario)
        actual = torch.rand(4)

    assert solution.metadata.solver == "qmix-torch"
    torch.testing.assert_close(actual, expected)


def test_qmix_counts_curtailment_in_pv_kpis() -> None:
    pytest.importorskip("torch")
    scenario = _scenario(
        (_building("solar", (2.0,), (8.0,)),), (2.0,), (8.0,), grid_limit=3.0
    )

    solution = QMIX().solve(scenario)

    assert solution.metadata.solver == "qmix-torch"
    assert solution.kpis.pv_curtailed_kwh == pytest.approx((8.0 - 2.0 - 3.0) * 0.25)
    assert solution.kpis.self_consumption_pct == pytest.approx(2.0 / 8.0 * 100.0)
    assert solution.kpis.self_sufficiency_pct == pytest.approx(100.0)
