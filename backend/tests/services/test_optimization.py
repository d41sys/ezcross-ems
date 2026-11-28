"""Tests for optimization algorithms — Phase C.

Pure unit tests: no DB, no HTTP. Algorithms are imported to trigger registry
registration, then tested via the AlgorithmRegistry singleton.
"""

from __future__ import annotations

import pytest

# Import algorithm modules to trigger registry registration
import app.services.optimization.algorithms.milp  # noqa: F401
import app.services.optimization.algorithms.mpc  # noqa: F401
import app.services.optimization.algorithms.rule_based  # noqa: F401
from app.services.optimization.registry import registry
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    TariffSchedule,
)

# ---------------------------------------------------------------------------
# Shared test fixtures
# ---------------------------------------------------------------------------

_DEFAULT_IMPORT_PRICES_24H: list[float] = [
    0.08,
    0.08,
    0.08,
    0.08,
    0.08,
    0.09,
    0.12,
    0.18,
    0.22,
    0.20,
    0.18,
    0.16,
    0.15,
    0.14,
    0.14,
    0.16,
    0.19,
    0.22,
    0.21,
    0.19,
    0.17,
    0.14,
    0.10,
    0.08,
]
_DEFAULT_EXPORT_PRICES_24H: list[float] = [v * 0.6 for v in _DEFAULT_IMPORT_PRICES_24H]

_BATTERY_ASSET = AssetSpec(
    asset_id=1,
    asset_type="BATTERY",
    capacity_kw=5.0,
    capacity_kwh=10.0,
    soc_min=0.1,
    soc_max=0.9,
    charge_efficiency=0.95,
    discharge_efficiency=0.95,
)

_PV_ASSET = AssetSpec(
    asset_id=2,
    asset_type="SOLAR_PV",
    capacity_kw=8.0,
)

_PV_24H = (
    [0.0] * 6 + [1.0, 3.0, 5.0, 6.0, 7.0, 7.5, 7.0, 6.5, 6.0, 5.0, 3.5, 2.0] + [0.0] * 6
)
_DEMAND_24H = [1.0] * 4 + [
    1.5,
    2.0,
    2.5,
    3.0,
    3.5,
    3.5,
    3.0,
    3.0,
    3.0,
    3.0,
    3.5,
    4.0,
    4.5,
    4.0,
    3.5,
    3.0,
    2.5,
    2.0,
    1.5,
    1.2,
]


def _make_inputs(with_battery: bool = True) -> ProblemInputs:
    assets: list[AssetSpec] = [_PV_ASSET]
    if with_battery:
        assets = [_PV_ASSET, _BATTERY_ASSET]
    return ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        pv_forecast_p50=_PV_24H,
        demand_forecast=_DEMAND_24H,
        assets=assets,
        tariffs=TariffSchedule(
            import_prices=_DEFAULT_IMPORT_PRICES_24H,
            export_prices=_DEFAULT_EXPORT_PRICES_24H,
        ),
        grid_limit_kw=100.0,
    )


# ---------------------------------------------------------------------------
# Registry tests
# ---------------------------------------------------------------------------


def test_all_algorithms_registered() -> None:
    names = [a["name"] for a in registry.list_all()]
    assert "rule_based" in names
    assert "milp" in names
    assert "mpc" in names


def test_get_algorithm_unknown_raises() -> None:
    with pytest.raises(KeyError):
        registry.get("nonexistent_algo")


def test_registry_list_all_returns_metadata() -> None:
    all_algos = registry.list_all()
    for entry in all_algos:
        assert "name" in entry
        assert "description" in entry


# ---------------------------------------------------------------------------
# Rule-based algorithm tests
# ---------------------------------------------------------------------------


def test_rule_based_returns_solution() -> None:
    algo = registry.get("rule_based")
    solution = algo.solve(_make_inputs())
    assert solution.algorithm == "rule_based"
    assert solution.status in ("optimal", "feasible", "fallback")


def test_rule_based_dispatch_length() -> None:
    algo = registry.get("rule_based")
    solution = algo.solve(_make_inputs())
    assert len(solution.dispatch) == 24


def test_rule_based_non_negative_values() -> None:
    algo = registry.get("rule_based")
    solution = algo.solve(_make_inputs())
    for d in solution.dispatch:
        assert d.grid_import_kw >= -0.001, f"Negative grid_import at h={d.hour}"
        assert d.grid_export_kw >= -0.001, f"Negative grid_export at h={d.hour}"
        assert d.battery_charge_kw >= -0.001, f"Negative bat_charge at h={d.hour}"
        assert d.battery_discharge_kw >= -0.001, f"Negative bat_discharge at h={d.hour}"
        assert d.battery_soc >= -0.001, f"Negative SoC at h={d.hour}"


def test_rule_based_self_sufficiency_range() -> None:
    algo = registry.get("rule_based")
    solution = algo.solve(_make_inputs())
    assert 0.0 <= solution.kpis.self_sufficiency_pct <= 100.0


def test_rule_based_no_battery() -> None:
    """Without battery, all dispatch values should be zero for battery fields."""
    algo = registry.get("rule_based")
    solution = algo.solve(_make_inputs(with_battery=False))
    assert all(d.battery_charge_kw < 0.001 for d in solution.dispatch)
    assert all(d.battery_discharge_kw < 0.001 for d in solution.dispatch)


# ---------------------------------------------------------------------------
# MILP algorithm tests
# ---------------------------------------------------------------------------


def test_milp_returns_solution() -> None:
    algo = registry.get("milp")
    solution = algo.solve(_make_inputs())
    assert solution.algorithm == "milp"
    assert solution.status in ("optimal", "feasible", "infeasible", "error", "fallback")


def test_milp_dispatch_length() -> None:
    algo = registry.get("milp")
    solution = algo.solve(_make_inputs())
    assert len(solution.dispatch) == 24


def test_milp_self_sufficiency_range() -> None:
    algo = registry.get("milp")
    solution = algo.solve(_make_inputs())
    assert 0.0 <= solution.kpis.self_sufficiency_pct <= 100.0


def test_milp_kpis_present() -> None:
    algo = registry.get("milp")
    solution = algo.solve(_make_inputs())
    assert solution.kpis.grid_import_kwh >= 0.0
    assert solution.kpis.grid_export_kwh >= 0.0
    assert solution.kpis.peak_import_kw >= 0.0


# ---------------------------------------------------------------------------
# MPC algorithm tests
# ---------------------------------------------------------------------------


def test_mpc_returns_solution() -> None:
    algo = registry.get("mpc")
    solution = algo.solve(_make_inputs())
    assert solution.algorithm == "mpc"
    assert solution.status in ("optimal", "feasible", "infeasible", "error", "fallback")


def test_mpc_dispatch_length() -> None:
    algo = registry.get("mpc")
    solution = algo.solve(_make_inputs())
    assert len(solution.dispatch) == 24


def test_mpc_solve_time_positive() -> None:
    algo = registry.get("mpc")
    solution = algo.solve(_make_inputs())
    assert solution.solve_time_s >= 0.0


# ---------------------------------------------------------------------------
# Solve time tests
# ---------------------------------------------------------------------------


def test_solve_time_positive_all_algorithms() -> None:
    inputs = _make_inputs()
    for name in ("rule_based", "milp", "mpc"):
        algo = registry.get(name)
        solution = algo.solve(inputs)
        assert solution.solve_time_s >= 0.0, f"{name}: solve_time_s negative"
