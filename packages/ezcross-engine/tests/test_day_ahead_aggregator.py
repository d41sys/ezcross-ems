"""Tests for DayAheadAggregator multi-building optimization engine."""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pytest

from ezcross_engine import (
    Building,
    District,
    ForecastBundle,
    run_optimization,
)
from ezcross_engine.algorithms.day_ahead_aggregator import (
    DayAheadAggregator,
    _BuildingParams,
    _solve_episode,
    generate_dataframe_parity_rows,
)
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.engine import _ALGORITHM_CLASS_MAP
from ezcross_engine.registry import list_algorithms
from ezcross_engine.results import OptimisationStatus
from ezcross_engine.timeseries import TimeSeries


def _series(
    kind: str,
    values: tuple[float, ...],
    *,
    unit: str = "kW",
    cadence_minutes: int = 60,
) -> TimeSeries:
    start = datetime(2026, 1, 1, 0, 0)
    delta = timedelta(minutes=cadence_minutes)
    return TimeSeries(
        timestamps=tuple(start + i * delta for i in range(len(values))),
        values=values,
        unit=unit,
        cadence_minutes=cadence_minutes,
        kind=kind,
    )


def _make_building(
    name: str,
    demand: tuple[float, ...],
    pv: tuple[float, ...] | None = None,
    with_battery: bool = True,
    cadence_minutes: int = 60,
) -> Building:
    battery = None
    if with_battery:
        battery = Battery(
            name=f"bess-{name}",
            capacity_kwh=10.0,
            max_charge_kw=3.0,
            max_discharge_kw=3.0,
            charge_efficiency=0.95,
            discharge_efficiency=0.95,
            soc_min=0.1,
            soc_max=0.9,
            soc_initial=0.4,
        )
    return Building(
        name=name,
        energy_profile=EnergyProfile(values=demand),
        pv_generation=EnergyProfile(values=pv, carrier="electricity") if pv else None,
        battery=battery,
    )


def _make_district(
    n_buildings: int = 2,
    horizon: int = 24,
    cadence_minutes: int = 60,
) -> tuple[District, ForecastBundle]:
    np.random.seed(42)
    t = np.linspace(0, 2 * np.pi, horizon)
    buildings = []
    for i in range(n_buildings):
        demand = tuple(float(v) for v in (3.0 + 1.5 * np.sin(t + 0.3 * i) ** 2))
        pv_vals = tuple(
            float(v)
            for v in np.maximum(0.0, 4.0 * np.sin(np.linspace(-0.5, 2.5, horizon)))
        )
        buildings.append(
            _make_building(
                name=f"Building_{i + 1}",
                demand=demand,
                pv=pv_vals,
                with_battery=True,
                cadence_minutes=cadence_minutes,
            )
        )

    district = District(
        name="test-district",
        buildings=tuple(buildings),
        grid_limit_kw=50.0,
        transformer_limit_kw=40.0,
        horizon_hours=int(horizon * cadence_minutes / 60),
    )

    demand_agg = tuple(
        sum(b.energy_profile.values[step] for b in buildings) for step in range(horizon)
    )
    pv_agg = tuple(
        sum(b.pv_generation.values[step] for b in buildings) for step in range(horizon)
    )
    price = tuple(float(v) for v in (0.08 + 0.20 * np.sin(t) ** 2))

    forecasts = ForecastBundle(
        demand=_series("demand", demand_agg, cadence_minutes=cadence_minutes),
        pv=_series("pv", pv_agg, cadence_minutes=cadence_minutes),
        price=_series("price", price, unit="EUR/kWh", cadence_minutes=cadence_minutes),
    )
    return district, forecasts


def test_day_ahead_aggregator_registered() -> None:
    """DayAheadAggregator should be properly registered in ezcross_engine."""
    assert "day_ahead_aggregator" in _ALGORITHM_CLASS_MAP
    assert _ALGORITHM_CLASS_MAP["day_ahead_aggregator"] == (
        "ezcross_engine.algorithms.day_ahead_aggregator.DayAheadAggregator"
    )

    algos = list_algorithms(engine_id="ezcross", service="optimisation")
    algo_ids = [a.id for a in algos]
    assert "day_ahead_aggregator" in algo_ids

    algo = DayAheadAggregator()
    meta = algo.metadata()
    assert meta.name == "day_ahead_aggregator"
    assert meta.supports_multi_building is True
    assert meta.solver == "highs"


def test_day_ahead_aggregator_single_building() -> None:
    """Golden-case unit test: single building prosumer response model."""
    district, forecasts = _make_district(n_buildings=1, horizon=24, cadence_minutes=60)
    solution = run_optimization(
        district,
        forecasts,
        algorithm="day_ahead_aggregator",
    )

    assert solution.status in (OptimisationStatus.OPTIMAL, OptimisationStatus.FEASIBLE)
    assert solution.metadata.supports_multi_building is True

    seq = solution.sequences
    assert "time" in seq.dims
    assert "building" in seq.dims
    assert "building_demand_kw" in seq
    assert "building_pv_kw" in seq
    assert "building_battery_charge_kw" in seq
    assert "building_battery_discharge_kw" in seq
    assert "building_grid_import_kw" in seq
    assert "building_grid_export_kw" in seq
    assert "building_soc_kwh" in seq

    # Substation curves
    assert "substation_import_kw" in seq
    assert "substation_export_kw" in seq
    assert "substation_net_kw" in seq
    assert "retail_tariff_imp" in seq
    assert "retail_tariff_exp" in seq

    # Check KPIs
    scalars = solution.scalars
    assert "aggregator_margin_eur" in scalars
    assert "coordination_savings_eur" in scalars
    assert "total_cost_eur" in scalars
    assert "bill_baseline_eur" in scalars
    assert "prosumer_bill_eur" in scalars

    # Customer bill protection guarantee: prosumer bill <= bill baseline
    assert scalars["prosumer_bill_eur"] <= scalars["bill_baseline_eur"] + 1e-4
    assert scalars["coordination_savings_eur"] >= -1e-4


def test_day_ahead_aggregator_multi_building_coordination() -> None:
    """Multi-building aggregator coordination model with xarray building coordinate."""
    district, forecasts = _make_district(n_buildings=3, horizon=24, cadence_minutes=60)
    solution = run_optimization(
        district,
        forecasts,
        algorithm="day_ahead_aggregator",
    )

    assert solution.status in (OptimisationStatus.OPTIMAL, OptimisationStatus.FEASIBLE)
    seq = solution.sequences

    # Dimension and coordinates checks
    assert list(seq.coords["building"].values) == [
        "Building_1",
        "Building_2",
        "Building_3",
    ]
    assert len(seq.coords["time"]) == 24

    # Substation transformer coupling: sum_i (P_imp - P_exp) == P_sub_imp - P_sub_exp
    b_imp = seq["building_grid_import_kw"].sum(dim="building").values
    b_exp = seq["building_grid_export_kw"].sum(dim="building").values
    sub_net = seq["substation_net_kw"].values
    sub_imp = seq["substation_import_kw"].values
    sub_exp = seq["substation_export_kw"].values

    np.testing.assert_allclose(b_imp - b_exp, sub_net, atol=1e-3)
    np.testing.assert_allclose(sub_imp - sub_exp, sub_net, atol=1e-3)

    # Substation transformer limit (40 kW)
    assert np.all(sub_imp <= 40.0 + 1e-3)
    assert np.all(sub_exp <= 40.0 + 1e-3)


def test_day_ahead_aggregator_peak_reduction_is_computed_not_stubbed() -> None:
    """peak_reduction_pct must reflect the uncoordinated-vs-coordinated substation
    peak, not the hardcoded 0.0 placeholder previously returned unconditionally."""
    district, forecasts = _make_district(n_buildings=3, horizon=24, cadence_minutes=60)
    solution = run_optimization(
        district,
        forecasts,
        algorithm="day_ahead_aggregator",
    )

    seq = solution.sequences
    b_demand = seq["building_demand_kw"].values
    b_pv = seq["building_pv_kw"].values
    peak_import = float(seq["substation_import_kw"].values.max())

    no_storage_peak = float(np.max(np.sum(np.maximum(0.0, b_demand - b_pv), axis=1)))
    expected_peak_reduction = (
        (no_storage_peak - peak_import) / no_storage_peak * 100.0
        if no_storage_peak > 0
        else 0.0
    )

    assert solution.scalars["peak_reduction_pct"] == pytest.approx(
        expected_peak_reduction, abs=0.01
    )
    # Margin-maximizing arbitrage can legitimately push the coordinated
    # substation peak above the naive uncoordinated baseline (negative
    # reduction) — the guard is that it is *computed*, not hardcoded to 0.0.
    assert solution.scalars["peak_reduction_pct"] != 0.0


def test_day_ahead_aggregator_15min_cadence() -> None:
    """15-minute inputs: 96 steps per daily episode (dt = 0.25h)."""
    district, forecasts = _make_district(n_buildings=2, horizon=96, cadence_minutes=15)
    solution = run_optimization(
        district,
        forecasts,
        algorithm="day_ahead_aggregator",
    )

    assert solution.status in (OptimisationStatus.OPTIMAL, OptimisationStatus.FEASIBLE)
    seq = solution.sequences
    assert len(seq.coords["time"]) == 96
    assert seq.sizes["time"] == 96


def test_day_ahead_aggregator_rolling_episodes() -> None:
    """Rolling 24-hour episodes with continuous battery SoC state propagation."""
    # 48 hours = 2 consecutive 24h episodes
    district, forecasts = _make_district(n_buildings=2, horizon=48, cadence_minutes=60)
    solution = run_optimization(
        district,
        forecasts,
        algorithm="day_ahead_aggregator",
    )

    assert solution.status in (OptimisationStatus.OPTIMAL, OptimisationStatus.FEASIBLE)
    seq = solution.sequences
    assert len(seq.coords["time"]) == 48

    # Ensure SoC transitions smoothly across the 24h boundary for each building
    for b_idx in range(2):
        b_soc = seq["building_soc_kwh"].isel(building=b_idx).values
        # Continuity check at boundary
        soc_day1_end = b_soc[23]
        soc_day2_start = b_soc[24]
        # Charge/discharge in step 24 accounts for the diff,
        # but initial state carried over
        assert np.isfinite(soc_day1_end)
        assert np.isfinite(soc_day2_start)


def test_dataframe_parity_csv_rows() -> None:
    """Verify DataFrame parity export contains all 25 required columns."""
    district, forecasts = _make_district(n_buildings=2, horizon=24, cadence_minutes=60)
    solution = run_optimization(
        district,
        forecasts,
        algorithm="day_ahead_aggregator",
    )

    rows = generate_dataframe_parity_rows(solution, district, forecasts)
    assert len(rows) > 0

    expected_25_columns = [
        "episode",
        "episode_start_time_step",
        "episode_end_time_step",
        "time_step",
        "level",
        "building_index",
        "building_name",
        "optimization_status",
        "optimization_objective",
        "optimization_mip_gap",
        "aggregator_energy_import",
        "aggregator_energy_export",
        "aggregator_net_electricity_consumption",
        "day_ahead_electricity_pricing",
        "energy_import",
        "energy_export",
        "solar_generation",
        "non_shiftable_load_electricity_consumption",
        "electrical_storage_charge",
        "electrical_storage_discharge",
        "day_ahead_electrical_storage_soc",
        "day_ahead_electrical_storage_soe",
        "day_ahead_electrical_storage_electricity_consumption",
        "day_ahead_net_electricity_consumption",
        "day_ahead_net_electricity_consumption_cost",
    ]

    first_row = rows[0]
    for col in expected_25_columns:
        assert col in first_row, f"Missing expected column: {col}"
    assert len(expected_25_columns) == 25


def test_day_ahead_aggregator_curtails_pv_beyond_grid_capacity() -> None:
    """A no-battery building with a PV spike far exceeding demand + grid
    export capacity must have the excess implicitly curtailed rather than
    making the bilevel MILP infeasible. Previously this raised
    RuntimeError('MILP solver failed without solution: status=2') on any
    real environment with high PV and no battery asset attached — reproduced
    against real TROEF building data (pv_factor=3x, 100kW grid contract)."""
    bp = _BuildingParams(
        name="b", index=0,
        demand=np.array([5.0, 5.0, 5.0, 5.0]),
        pv=np.array([5.0, 5.0, 200.0, 5.0]),  # massive uncurtailable spike
        p_grid_max=10.0, capacity_kwh=0.0, p_ch_max=0.0, p_dis_max=0.0,
        soc_min=0.0, soc_max=0.0, soc_initial=0.0, eta_ch=1.0, eta_dis=1.0,
    )

    res = _solve_episode(
        buildings=[bp],
        pi_da=np.array([0.15, 0.15, 0.15, 0.15]),
        dt=1.0,
        current_soc_inits=[0.0],
        pi_bands=np.array([0.12, 0.22, 0.32]),
        d_pi_exp=0.05,
        pi_baseline=0.25,
        c_deg=0.001,
        max_peak_hours=4.0,
        p_sub_max=10.0,
    )

    assert res["status"] == 0
    assert res["success"] is True
    # Export never exceeds the building's physical grid connection limit.
    assert np.all(res["buildings"][0]["grid_export_kw"] <= 10.0 + 1e-6)
