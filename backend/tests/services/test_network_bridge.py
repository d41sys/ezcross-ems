"""Standalone unit tests for the network optimisation bridge.

Exercise the ezcross-engine Network bridge WITHOUT the FastAPI app or database:
construct synthetic per-district inputs and verify the Network is built and the
NetworkMILP solves it.

    pytest tests/services/test_network_bridge.py -v -p no:cacheprovider
"""

from __future__ import annotations

import pytest

from app.services.optimization.network_bridge import (
    build_network,
    run_network_optimization,
)

_PV = [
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
_BATTERY = {
    "capacity_kwh": 10.0,
    "max_charge_kw": 5.0,
    "max_discharge_kw": 5.0,
    "charge_efficiency": 0.95,
    "discharge_efficiency": 0.95,
    "soc_min": 0.2,
    "soc_max": 0.9,
    "soc_initial": 0.5,
    "max_cycles_per_day": 1.0,
}


def _district_inputs() -> list[dict]:
    """2 LECs: lec-1 has a BESS + PV building, lec-2 is loads only."""
    return [
        {
            "name": "lec-1",
            "transformer_limit_kw": 25.0,
            "building_inputs": [
                {
                    "name": "l1-h1",
                    "demand": [2.0] * 24,
                    "pv": _PV,
                    "battery": _BATTERY,
                },
                {
                    "name": "l1-h2",
                    "demand": [1.5] * 24,
                    "pv": [0.0] * 24,
                    "battery": None,
                },
            ],
        },
        {
            "name": "lec-2",
            "transformer_limit_kw": 25.0,
            "building_inputs": [
                {
                    "name": "l2-h1",
                    "demand": [1.0] * 24,
                    "pv": [0.0] * 24,
                    "battery": None,
                },
            ],
        },
    ]


def test_build_network_constructs_engine_model() -> None:
    network = build_network(
        name="net-bridge-test",
        district_inputs=_district_inputs(),
        substation_limit_kw=40.0,
        horizon_hours=24,
    )
    assert network.name == "net-bridge-test"
    assert network.n_districts == 2
    assert network.total_buildings == 3
    assert network.substation_limit_kw == 40.0
    # lec-1 first building has a battery; lec-2 building has none.
    assert network.districts[0].buildings[0].battery is not None
    assert network.districts[1].buildings[0].battery is None


def test_run_network_optimization_solves() -> None:
    solution = run_network_optimization(
        name="net-bridge-solve",
        district_inputs=_district_inputs(),
        substation_limit_kw=40.0,
        horizon_hours=24,
        import_prices=[0.30] * 24,
        export_prices=[0.05] * 24,
    )
    assert solution.status.value in ("optimal", "feasible", "fallback")
    assert solution.metadata.supports_multi_building is True

    if solution.status.value == "fallback":
        pytest.skip("Pyomo/solver unavailable — fallback path")

    grid_import = solution.sequences["grid_import_kw"].values
    assert grid_import.max() <= 40.0 + 1e-3
    assert solution.kpis.peak_import_kw <= 40.0 + 1e-3


def test_run_network_optimization_dispatch_serialisable() -> None:
    solution = run_network_optimization(
        name="net-bridge-dispatch",
        district_inputs=_district_inputs(),
        substation_limit_kw=40.0,
        horizon_hours=24,
        import_prices=[0.30] * 24,
        export_prices=[0.05] * 24,
    )
    dispatch = solution.dispatch
    assert len(dispatch) == 24
    for record in dispatch:
        d = record.model_dump()
        assert "grid_import_kw" in d
