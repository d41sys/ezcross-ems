"""Test district_milp (multi-building LEC coordination)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ezcross_engine import Building, District, ForecastBundle, Scenario, run_optimization
from ezcross_engine.algorithms import district_milp
from ezcross_engine.algorithms.district_milp import DistrictMILP
from ezcross_engine.algorithms.qmix import QMIX
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.timeseries import TimeSeries


def _series(kind: str, values: tuple[float, ...], *, unit: str = "kW") -> TimeSeries:
    start = datetime(2021, 6, 15)
    return TimeSeries(
        timestamps=tuple(start + timedelta(hours=i) for i in range(len(values))),
        values=values,
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _district_scenario() -> District:
    """Create a 3-building district mirroring TROEF case1.csv."""
    demand_h1 = tuple([2.0] * 24)
    demand_h2 = tuple([1.5] * 24)
    demand_h3 = tuple([1.0] * 24)
    pv = (
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 3.0, 5.0, 7.0, 8.0,
        8.0, 7.0, 5.0, 3.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    )
    # House 1: has BESS
    building1 = Building(
        name="house-1",
        energy_profile=EnergyProfile(values=demand_h1),
        pv_generation=EnergyProfile(values=pv, carrier="electricity"),
        battery=Battery(
            name="bess-1",
            capacity_kwh=10.0,
            max_charge_kw=5.0,
            max_discharge_kw=5.0,
            charge_efficiency=0.95,
            discharge_efficiency=0.95,
            soc_min=0.2,
            soc_max=0.9,
            soc_initial=0.5,
            max_cycles_per_day=1.0,
        ),
    )
    # House 2, 3: loads only
    building2 = Building(
        name="house-2",
        energy_profile=EnergyProfile(values=demand_h2),
    )
    building3 = Building(
        name="house-3",
        energy_profile=EnergyProfile(values=demand_h3),
    )
    return District(
        name="lec-test",
        buildings=(building1, building2, building3),
        grid_limit_kw=50.0,
        transformer_limit_kw=30.0,
        horizon_hours=24,
    )


@pytest.mark.parametrize("fallback_on_pyomo_missing", [True])
def test_district_milp_coordinates_multi_building(fallback_on_pyomo_missing: bool) -> None:
    """DistrictMILP should coordinate all buildings under one transformer."""
    district = _district_scenario()
    pv_total = sum(
        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 3.0, 5.0, 7.0, 8.0,
         8.0, 7.0, 5.0, 3.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    )
    demand_total = 2.0 * 24 + 1.5 * 24 + 1.0 * 24  # 108 kWh
    forecasts = ForecastBundle(
        demand=_series("electric_demand", tuple([demand_total / 24.0] * 24)),
        pv=_series(
            "pv_generation",
            (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 3.0, 5.0, 7.0, 8.0,
             8.0, 7.0, 5.0, 3.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        ),
        price=_series("price", tuple([0.15] * 24), unit="EUR/kWh"),
    )

    solution = run_optimization(
        Scenario(
            name="lec-test",
            district=district,
            forecasts=forecasts,
            horizon_hours=24,
        ),
        algorithm="district_milp",
        fallback_on_error=fallback_on_pyomo_missing,
    )

    # Should be OPTIMAL or FALLBACK (if Pyomo/solver unavailable)
    assert solution.status in ("optimal", "feasible", "fallback")
    assert solution.metadata.supports_multi_building is True

    # If fallback, skip constraints checks (rule-based has no coordination)
    if solution.status == "fallback":
        pytest.skip("Pyomo/solver unavailable — fallback to rule-based")

    # Verify coordination: grid import/export should balance demand/PV
    grid_imp = solution.sequences["grid_import_kw"].values
    grid_exp = solution.sequences["grid_export_kw"].values
    assert grid_imp.sum() > 0.0 or grid_exp.sum() > 0.0

    # BESS should charge/discharge
    bess_ch = solution.sequences["battery_charge_kw"].values
    bess_dis = solution.sequences["battery_discharge_kw"].values
    assert bess_ch.sum() > 0.0
    assert bess_dis.sum() > 0.0

    # Anti-simultaneity: no hour has both import AND export
    assert all(
        not (imp > 1e-6 and exp > 1e-6)
        for imp, exp in zip(grid_imp, grid_exp, strict=True)
    )
    # Anti-simultaneity: no hour has both charge AND discharge
    assert all(
        not (ch > 1e-6 and dis > 1e-6)
        for ch, dis in zip(bess_ch, bess_dis, strict=True)
    )

    # Transformer limit respected (PS_imp, PS_exp ≤ transformer_limit_kw)
    assert grid_imp.max() <= 30.0 + 1e-3
    assert grid_exp.max() <= 30.0 + 1e-3

    # KPIs exist
    kpis = solution.kpis
    assert kpis.total_cost_eur > 0.0
    assert kpis.peak_import_kw <= 30.0 + 1e-3
    assert kpis.self_consumption_pct >= 0.0
    assert kpis.self_sufficiency_pct >= 0.0


def test_district_milp_fallback_when_pyomo_missing() -> None:
    """DistrictMILP should fall back to rule-based if Pyomo unavailable."""
    district = _district_scenario()
    forecasts = ForecastBundle(
        demand=_series("electric_demand", tuple([4.5] * 24)),
        pv=_series("pv_generation", tuple([2.0] * 12 + [0.0] * 12)),
        price=_series("price", tuple([0.1] * 24), unit="EUR/kWh"),
    )
    solution = run_optimization(
        Scenario(
            name="lec-fallback",
            district=district,
            forecasts=forecasts,
            horizon_hours=24,
        ),
        algorithm="district_milp",
        fallback_on_error=True,
    )
    # Should never raise — either OPTIMAL or FALLBACK
    assert solution.status in ("optimal", "feasible", "fallback")
    if solution.status == "fallback":
        assert "fallback_reason" in solution.metadata.extra_info


def test_a_fallback_names_the_algorithm_that_ran(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("no memory left")

    monkeypatch.setattr(QMIX, "_solve_with_torch", broken)
    scenario = Scenario(
        name="lec-fallback",
        district=_district_scenario(),
        forecasts=ForecastBundle(
            demand=_series("electric_demand", tuple([4.5] * 24)),
            pv=_series("pv_generation", tuple([2.0] * 12 + [0.0] * 12)),
            price=_series("price", tuple([0.1] * 24), unit="EUR/kWh"),
        ),
        horizon_hours=24,
    )

    def ran() -> object:
        solution = run_optimization(scenario, algorithm="qmix")
        assert solution.status == "fallback"
        return solution.metadata.extra_info["fallback_algorithm"]

    solved = RuleBasedDispatch().solve(scenario)
    with monkeypatch.context() as patch:
        patch.setattr(DistrictMILP, "solve", lambda *_: solved)
        assert ran() == "district_milp"
    # district_milp has no solver either.
    monkeypatch.setattr(district_milp, "_find_solver", lambda: None)
    assert ran() == "rule_based"
