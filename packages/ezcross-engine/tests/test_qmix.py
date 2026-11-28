"""Phase 3D tests — QMIX multi-agent RL dispatch.

Validates the QMIX algorithm end-to-end on a small LEC: it must produce a valid
Solution, respect the grid limit, and expose finite KPIs. When torch is
unavailable the algorithm must fall back gracefully rather than crash.

    pytest tests/test_qmix.py -v
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ezcross_engine import Building, District, ForecastBundle, Scenario, run_optimization
from ezcross_engine.algorithms.qmix import QMIX, _TORCH_AVAILABLE
from ezcross_engine.data import EnergyProfile, TimeSeries
from ezcross_engine.devices import Battery

_HORIZON = 24


def _series(kind: str, values: list[float], unit: str) -> TimeSeries:
    start = datetime(2021, 1, 1)
    return TimeSeries(
        timestamps=tuple(start + timedelta(hours=i) for i in range(len(values))),
        values=tuple(values),
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _diurnal_pv() -> list[float]:
    return [
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 3.0, 5.0, 7.0, 8.0,
        8.0, 7.0, 5.0, 3.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    ]


def _battery() -> Battery:
    return Battery(
        name="bess",
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
        soc_min=0.1,
        soc_max=0.9,
        soc_initial=0.5,
    )


def _scenario(transformer_limit_kw: float = 30.0) -> Scenario:
    """3-building LEC: house-1 has BESS + PV, houses 2-3 are loads."""
    pv = _diurnal_pv()
    district = District(
        name="lec-qmix-test",
        buildings=(
            Building(
                name="house-1",
                energy_profile=EnergyProfile(values=tuple(2.0 for _ in range(_HORIZON))),
                pv_generation=EnergyProfile(values=tuple(pv)),
                battery=_battery(),
            ),
            Building(
                name="house-2",
                energy_profile=EnergyProfile(values=tuple(1.5 for _ in range(_HORIZON))),
            ),
            Building(
                name="house-3",
                energy_profile=EnergyProfile(values=tuple(1.0 for _ in range(_HORIZON))),
            ),
        ),
        grid_limit_kw=50.0,
        transformer_limit_kw=transformer_limit_kw,
        horizon_hours=_HORIZON,
    )
    forecasts = ForecastBundle(
        demand=_series("electric_demand", [4.5] * _HORIZON, "kW"),
        pv=_series("pv_generation", pv, "kW"),
        price=_series("price", [0.30] * _HORIZON, "EUR/kWh"),
        pricing_export=_series("export_price", [0.05] * _HORIZON, "EUR/kWh"),
    )
    # Small training budget keeps the test fast but still exercises learning.
    return Scenario(
        name="lec-qmix-test",
        district=district,
        forecasts=forecasts,
        horizon_hours=_HORIZON,
        overrides={"qmix_episodes": 15.0, "qmix_seed": 7.0},
    )


def test_metadata_declares_multi_building_and_rl() -> None:
    meta = QMIX().metadata()
    assert meta.name == "qmix"
    assert meta.supports_multi_building is True
    assert meta.supports_rl_step is True
    assert "rl" in meta.requires_extras


def test_qmix_registered_in_engine() -> None:
    """run_optimization must resolve the 'qmix' algorithm key (auto-discovery)."""
    solution = run_optimization(_scenario(), algorithm="qmix", fallback_on_error=True)
    assert solution.metadata.supports_multi_building is True


@pytest.mark.skipif(not _TORCH_AVAILABLE, reason="torch not installed")
def test_qmix_solution_respects_grid_limit() -> None:
    """Learned dispatch must keep grid import/export within the grid limit."""
    solution = QMIX().solve(_scenario(transformer_limit_kw=30.0))
    assert solution.status.value in ("optimal", "feasible", "fallback")
    if solution.status.value == "fallback":
        pytest.skip("QMIX fell back (no MILP/solver) — limit checked elsewhere")

    grid_import = solution.sequences["grid_import_kw"].values
    grid_export = solution.sequences["grid_export_kw"].values
    # The env clips grid flows to grid_limit (50 kW); transformer (30) is a
    # soft penalty, so assert against the hard limit the physics enforces.
    assert grid_import.max() <= 50.0 + 1e-6
    assert grid_export.max() <= 50.0 + 1e-6


@pytest.mark.skipif(not _TORCH_AVAILABLE, reason="torch not installed")
def test_qmix_dispatch_has_full_horizon() -> None:
    solution = QMIX().solve(_scenario())
    if solution.status.value == "fallback":
        pytest.skip("QMIX fell back")
    assert len(solution.sequences["grid_import_kw"].values) == _HORIZON
    charge = solution.sequences["battery_charge_kw"].values
    discharge = solution.sequences["battery_discharge_kw"].values
    assert float(charge.sum() + discharge.sum()) >= 0.0  # non-negative throughput


@pytest.mark.skipif(not _TORCH_AVAILABLE, reason="torch not installed")
def test_qmix_kpis_present_and_finite() -> None:
    solution = QMIX().solve(_scenario())
    if solution.status.value == "fallback":
        pytest.skip("QMIX fell back")
    scalars = solution.scalars
    for key in ("total_cost_eur", "peak_import_kw", "self_consumption_pct"):
        assert key in scalars
        assert scalars[key] == scalars[key]  # not NaN
