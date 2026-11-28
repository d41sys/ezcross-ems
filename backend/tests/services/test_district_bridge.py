"""Standalone unit tests for the district optimisation bridge.

These tests exercise the ezcross-engine bridge WITHOUT the FastAPI app, database,
or settings — they construct synthetic building inputs and verify the District is
built correctly and the engine solves it.

    pytest tests/services/test_district_bridge.py -v -p no:cacheprovider
"""

from __future__ import annotations

import pytest

from app.services.optimization.district_bridge import (
    build_district,
    run_district_optimization,
)


def _building_inputs() -> list[dict]:
    """3 buildings: house-1 has BESS + PV, houses 2-3 are loads only."""
    pv = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        3.0,
        5.0,
        7.0,
        8.0,
        8.0,
        7.0,
        5.0,
        3.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
    zeros = [0.0] * 24
    return [
        {
            "name": "house-1",
            "demand": [2.0] * 24,
            "pv": pv,
            "battery": {
                "capacity_kwh": 10.0,
                "max_charge_kw": 5.0,
                "max_discharge_kw": 5.0,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
                "soc_min": 0.2,
                "soc_max": 0.9,
                "soc_initial": 0.5,
                "max_cycles_per_day": 1.0,
            },
        },
        {"name": "house-2", "demand": [1.5] * 24, "pv": zeros, "battery": None},
        {"name": "house-3", "demand": [1.0] * 24, "pv": zeros, "battery": None},
    ]


def test_build_district_constructs_engine_model() -> None:
    """build_district should produce a valid engine District."""
    district = build_district(
        name="lec-bridge-test",
        building_inputs=_building_inputs(),
        grid_limit_kw=50.0,
        transformer_limit_kw=30.0,
        horizon_hours=24,
    )

    assert district.name == "lec-bridge-test"
    assert district.n_buildings == 3
    assert district.transformer_limit_kw == 30.0
    assert district.buildings[0].battery is not None
    assert district.buildings[1].battery is None
    assert district.buildings[2].battery is None


def test_run_district_optimization_solves() -> None:
    """run_district_optimization should return a feasible/optimal solution."""
    solution = run_district_optimization(
        name="lec-bridge-solve",
        building_inputs=_building_inputs(),
        grid_limit_kw=50.0,
        transformer_limit_kw=30.0,
        horizon_hours=24,
        import_prices=[0.15] * 24,
        export_prices=[0.05] * 24,
        algorithm="district_milp",
    )

    assert solution.status in ("optimal", "feasible", "fallback")
    assert solution.metadata.supports_multi_building is True

    if solution.status == "fallback":
        pytest.skip("Pyomo/solver unavailable — fallback to rule-based")

    grid_imp = solution.sequences["grid_import_kw"].values
    grid_exp = solution.sequences["grid_export_kw"].values
    assert grid_imp.max() <= 30.0 + 1e-3
    assert grid_exp.max() <= 30.0 + 1e-3

    kpis = solution.kpis
    assert kpis.total_cost_eur > 0.0
    assert kpis.peak_import_kw <= 30.0 + 1e-3


def test_run_district_optimization_dispatch_serialisable() -> None:
    """Solution.dispatch should expose hourly records for persistence."""
    solution = run_district_optimization(
        name="lec-bridge-dispatch",
        building_inputs=_building_inputs(),
        grid_limit_kw=50.0,
        transformer_limit_kw=30.0,
        horizon_hours=24,
        import_prices=[0.15] * 24,
        export_prices=[0.05] * 24,
        algorithm="district_milp",
    )
    dispatch = solution.dispatch
    assert len(dispatch) == 24
    for record in dispatch:
        d = record.model_dump()
        assert "grid_import_kw" in d
        assert "battery_soc" in d
