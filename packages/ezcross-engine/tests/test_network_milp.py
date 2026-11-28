"""Phase 4B tests — NetworkMILP coupled multi-LEC optimisation.

Validates the network-level MILP: it must produce a valid Solution, keep the
substation import within the substation limit, and fall back gracefully when no
MIP solver is available.

    pytest tests/test_network_milp.py -v
"""

from __future__ import annotations

import pytest

from ezcross_engine import Building, District, Network
from ezcross_engine.algorithms.network_milp import NetworkMILP, _find_solver
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery

_HORIZON = 24
_SOLVER = _find_solver()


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


def _diurnal_pv() -> list[float]:
    return [
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 3.0, 5.0, 7.0, 8.0,
        8.0, 7.0, 5.0, 3.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    ]


def _district(name: str, transformer_kw: float, with_battery: bool) -> District:
    pv = _diurnal_pv()
    return District(
        name=name,
        buildings=(
            Building(
                name=f"{name}-h1",
                energy_profile=EnergyProfile(values=tuple(2.0 for _ in range(_HORIZON))),
                pv_generation=EnergyProfile(values=tuple(pv)),
                battery=_battery() if with_battery else None,
            ),
            Building(
                name=f"{name}-h2",
                energy_profile=EnergyProfile(values=tuple(1.5 for _ in range(_HORIZON))),
            ),
        ),
        grid_limit_kw=50.0,
        transformer_limit_kw=transformer_kw,
        horizon_hours=_HORIZON,
    )


def _network(substation_kw: float = 40.0) -> Network:
    return Network(
        name="net-milp-test",
        districts=(
            _district("lec-1", transformer_kw=25.0, with_battery=True),
            _district("lec-2", transformer_kw=25.0, with_battery=False),
        ),
        substation_limit_kw=substation_kw,
        horizon_hours=_HORIZON,
    )


def test_metadata_declares_multi_building() -> None:
    meta = NetworkMILP().metadata()
    assert meta.name == "network_milp"
    assert meta.supports_multi_building is True
    assert "milp" in meta.requires_extras


def test_network_milp_returns_valid_solution() -> None:
    solution = NetworkMILP().solve(_network(), price=[0.30] * _HORIZON)
    assert solution.status.value in ("optimal", "feasible", "fallback")
    assert len(solution.sequences["grid_import_kw"].values) == _HORIZON


@pytest.mark.skipif(_SOLVER is None, reason="no MIP solver available")
def test_network_milp_respects_substation_limit() -> None:
    """Substation import/export must stay within the substation capacity."""
    substation_kw = 40.0
    solution = NetworkMILP().solve(
        _network(substation_kw=substation_kw), price=[0.30] * _HORIZON
    )
    if solution.status.value == "fallback":
        pytest.skip("fell back — limit enforced only in the MILP path")
    grid_import = solution.sequences["grid_import_kw"].values
    grid_export = solution.sequences["grid_export_kw"].values
    assert grid_import.max() <= substation_kw + 1e-3
    assert grid_export.max() <= substation_kw + 1e-3


@pytest.mark.skipif(_SOLVER is None, reason="no MIP solver available")
def test_network_milp_kpis_finite() -> None:
    solution = NetworkMILP().solve(_network(), price=[0.30] * _HORIZON)
    if solution.status.value == "fallback":
        pytest.skip("fell back")
    for key in ("total_cost_eur", "peak_import_kw", "self_consumption_pct"):
        assert key in solution.scalars
        assert solution.scalars[key] == solution.scalars[key]  # not NaN


def test_network_milp_fallback_is_safe() -> None:
    """Even if the MILP path is unavailable, solve() returns a usable Solution."""
    solution = NetworkMILP().solve(_network(), price=[0.30] * _HORIZON)
    # Fallback or optimal — either way sequences and KPIs must be present.
    assert "grid_import_kw" in solution.sequences
    assert "total_cost_eur" in solution.scalars
