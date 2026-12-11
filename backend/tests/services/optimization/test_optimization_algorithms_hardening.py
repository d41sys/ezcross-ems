"""Comprehensive hardening, physics-invariant, and fuzz tests for Issue #267.

Covers:
  - backend/app/services/optimization/schemas.py
  - backend/app/services/optimization/algorithms/milp.py
  - backend/app/services/optimization/algorithms/mpc.py
  - backend/app/services/optimization/algorithms/rule_based.py
  - backend/app/services/optimization/algorithms/hybrid_milp_reg.py
"""

from __future__ import annotations

import copy
import json
import math
import random
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest
from pydantic import ValidationError

import app.services.optimization.algorithms.milp as milp_mod
import app.services.optimization.algorithms.mpc as mpc_mod
from app.services.optimization.algorithms.hybrid_milp_reg import (
    HybridMILPAlgorithm,
    solve_hybrid_milp_reg,
)
from app.services.optimization.algorithms.milp import (
    MILPAlgorithm,
    solve_milp,
)
from app.services.optimization.algorithms.milp import (
    _find_battery as milp_find_battery,
)
from app.services.optimization.algorithms.mpc import (
    MPCAlgorithm,
    _aggregate_status,
    _extract_soc_at,
    _slice_inputs,
    solve_mpc,
)
from app.services.optimization.algorithms.mpc import (
    _find_battery as mpc_find_battery,
)
from app.services.optimization.algorithms.rule_based import (
    RuleBasedAlgorithm,
    _rule_based_hour,
    solve_rule_based,
)
from app.services.optimization.algorithms.rule_based import (
    _find_battery as rb_find_battery,
)
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
    aggregate_batteries,
    compute_dispatch_kpis,
    normalize_zero,
    validate_initial_soc,
)

# ---------------------------------------------------------------------------
# Helpers & physics invariant verifier
# ---------------------------------------------------------------------------


def _is_neg_zero(value: float) -> bool:
    return value == 0.0 and math.copysign(1.0, value) < 0.0


def _make_battery(
    asset_id: int = 1,
    capacity_kw: float = 10.0,
    capacity_kwh: float | None = 20.0,
    soc_min: float = 0.1,
    soc_max: float = 0.9,
    charge_efficiency: float = 0.95,
    discharge_efficiency: float = 0.92,
) -> AssetSpec:
    return AssetSpec(
        asset_id=asset_id,
        asset_type="BATTERY",
        capacity_kw=capacity_kw,
        capacity_kwh=capacity_kwh,
        soc_min=soc_min,
        soc_max=soc_max,
        charge_efficiency=charge_efficiency,
        discharge_efficiency=discharge_efficiency,
    )


def _make_problem(
    horizon_hours: int = 8,
    step_minutes: int = 60,
    pv: list[float] | None = None,
    demand: list[float] | None = None,
    import_prices: list[float] | None = None,
    export_prices: list[float] | None = None,
    assets: list[AssetSpec] | None = None,
    grid_limit_kw: float = 100.0,
) -> ProblemInputs:
    steps = horizon_hours * (60 // step_minutes)
    pv_vals = [2.0] * steps if pv is None else pv
    dem_vals = [3.0] * steps if demand is None else demand
    imp_vals = [0.20] * steps if import_prices is None else import_prices
    exp_vals = [0.08] * steps if export_prices is None else export_prices
    return ProblemInputs(
        environment_id=1,
        horizon_hours=horizon_hours,
        step_minutes=step_minutes,  # type: ignore[arg-type]
        pv_forecast_p50=pv_vals,
        demand_forecast=dem_vals,
        assets=[] if assets is None else assets,
        tariffs=TariffSchedule(
            import_prices=imp_vals,
            export_prices=exp_vals,
            step_minutes=step_minutes,  # type: ignore[arg-type]
        ),
        grid_limit_kw=grid_limit_kw,
    )


def _assert_strict_json_and_no_neg_zero(sol: Solution) -> None:
    payload = sol.model_dump()
    serialized = json.dumps(payload, allow_nan=False)
    assert serialized

    assert math.isfinite(sol.solve_time_s) and sol.solve_time_s >= 0.0
    assert not _is_neg_zero(sol.solve_time_s)

    for field_name in (
        "total_cost_eur",
        "grid_import_kwh",
        "grid_export_kwh",
        "self_consumption_pct",
        "self_sufficiency_pct",
        "peak_import_kw",
    ):
        val = getattr(sol.kpis, field_name)
        assert math.isfinite(val), f"KPI {field_name} not finite: {val}"
        assert not _is_neg_zero(val), f"KPI {field_name} is -0.0"

    for d in sol.dispatch:
        for field_name in (
            "pv_kw",
            "battery_charge_kw",
            "battery_discharge_kw",
            "grid_import_kw",
            "grid_export_kw",
            "battery_soc",
        ):
            val = getattr(d, field_name)
            assert math.isfinite(val), f"dispatch[{d.hour}].{field_name} not finite"
            assert not _is_neg_zero(val), f"dispatch[{d.hour}].{field_name} is -0.0"


def _assert_physics_invariants(
    inputs: ProblemInputs,
    sol: Solution,
    initial_soc: float | None = None,
    *,
    check_kirchhoff: bool = True,
) -> None:
    """Verify Kirchhoff balance, SoC recurrence, power/grid caps, non-simultaneity."""
    _assert_strict_json_and_no_neg_zero(sol)

    n_steps = inputs.horizon_steps
    dt = float(inputs.step_minutes) / 60.0
    assert len(sol.dispatch) == n_steps
    assert [d.hour for d in sol.dispatch] == list(range(n_steps))

    bat = aggregate_batteries(inputs.assets)
    soc_prev = validate_initial_soc(initial_soc, bat)
    bat_kw = bat.capacity_kw if bat is not None else 0.0

    for h, d in enumerate(sol.dispatch):
        pv_kw = (
            inputs.pv_forecast_p50[h] / dt if h < len(inputs.pv_forecast_p50) else 0.0
        )
        dem_kw = (
            inputs.demand_forecast[h] / dt if h < len(inputs.demand_forecast) else 0.0
        )

        # Non-negativity and upper bounds
        assert 0.0 <= d.pv_kw <= pv_kw + 1e-4
        assert 0.0 <= d.battery_charge_kw <= bat_kw + 1e-4
        assert 0.0 <= d.battery_discharge_kw <= bat_kw + 1e-4
        assert 0.0 <= d.grid_import_kw <= inputs.grid_limit_kw + 1e-4
        assert 0.0 <= d.grid_export_kw <= inputs.grid_limit_kw + 1e-4

        # Non-simultaneity
        assert min(d.battery_charge_kw, d.battery_discharge_kw) <= 1e-5
        assert min(d.grid_import_kw, d.grid_export_kw) <= 1e-5

        # Kirchhoff energy/power balance (for feasible solutions)
        if check_kirchhoff and sol.status in ("optimal", "feasible", "fallback"):
            lhs = d.pv_kw + d.grid_import_kw + d.battery_discharge_kw
            rhs = dem_kw + d.grid_export_kw + d.battery_charge_kw
            assert abs(lhs - rhs) <= 1e-3, (
                f"Kirchhoff mismatch at step {h} ({sol.algorithm}): "
                f"lhs={lhs:.6f}, rhs={rhs:.6f}"
            )

        # SoC recurrence & bounds
        if bat is None:
            assert d.battery_charge_kw == 0.0
            assert d.battery_discharge_kw == 0.0
            assert d.battery_soc == 0.0
        else:
            assert bat.soc_min_kwh - 1e-4 <= d.battery_soc <= bat.soc_max_kwh + 1e-4
            expected_soc = (
                soc_prev
                + (
                    d.battery_charge_kw * bat.charge_efficiency
                    - d.battery_discharge_kw / bat.discharge_efficiency
                )
                * dt
            )
            assert abs(d.battery_soc - expected_soc) <= 1e-3, (
                f"SoC recurrence mismatch at step {h} ({sol.algorithm}): "
                f"actual={d.battery_soc:.6f}, expected={expected_soc:.6f}"
            )
            soc_prev = d.battery_soc


# ---------------------------------------------------------------------------
# 1. Schema validation hardening tests
# ---------------------------------------------------------------------------


class TestSchemaHardening:
    @pytest.mark.parametrize(
        "bad", [float("nan"), float("inf"), float("-inf"), True, False, np.bool_(True)]
    )
    def test_asset_spec_rejects_nonfinite_and_bool_floats(self, bad: Any) -> None:
        for field in (
            "capacity_kw",
            "capacity_kwh",
            "soc_min",
            "soc_max",
            "charge_efficiency",
            "discharge_efficiency",
        ):
            kwargs: dict[str, Any] = {
                "asset_id": 1,
                "asset_type": "BATTERY",
                "capacity_kw": 5.0,
                "capacity_kwh": 10.0,
            }
            kwargs[field] = bad
            with pytest.raises(ValidationError):
                AssetSpec(**kwargs)

    @pytest.mark.parametrize("bad_id", [True, False, np.bool_(False)])
    def test_asset_spec_rejects_bool_asset_id(self, bad_id: Any) -> None:
        with pytest.raises(ValidationError):
            AssetSpec(asset_id=bad_id, asset_type="SOLAR_PV", capacity_kw=5.0)

    def test_asset_spec_physical_bounds(self) -> None:
        # Zero capacity_kwh is allowed (degenerate storage), negative is rejected
        zero_cap = _make_battery(capacity_kwh=0.0)
        assert zero_cap.capacity_kwh == 0.0

        with pytest.raises(ValidationError):
            _make_battery(capacity_kwh=-1.0)
        with pytest.raises(ValidationError):
            _make_battery(soc_min=0.8, soc_max=0.2)
        with pytest.raises(ValidationError):
            _make_battery(charge_efficiency=0.0)
        with pytest.raises(ValidationError):
            _make_battery(discharge_efficiency=1.1)

        # Negative zero normalized
        spec = _make_battery(capacity_kwh=-0.0, soc_min=-0.0)
        assert not _is_neg_zero(spec.capacity_kwh or 0.0)
        assert not _is_neg_zero(spec.soc_min)

    @pytest.mark.parametrize(
        "bad", [float("nan"), float("inf"), float("-inf"), True, False, "bad"]
    )
    def test_tariff_schedule_rejects_bad_elements(self, bad: Any) -> None:
        with pytest.raises(ValidationError):
            TariffSchedule(import_prices=[bad], export_prices=[0.05])
        with pytest.raises(ValidationError):
            TariffSchedule(import_prices=[0.10], export_prices=[bad])

    def test_tariff_schedule_lengths_and_negatives(self) -> None:
        # Empty default TariffSchedule is allowed for backwards compatibility
        empty_t = TariffSchedule()
        assert empty_t.import_prices == []
        assert empty_t.export_prices == []

        with pytest.raises(ValidationError):
            TariffSchedule(import_prices=[0.1, 0.2], export_prices=[0.05])
        with pytest.raises(ValidationError):
            TariffSchedule(import_prices=[0.1], export_prices=[])
        with pytest.raises(ValidationError):
            TariffSchedule(import_prices=[0.1], export_prices=[0.05], step_minutes=True)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            TariffSchedule(import_prices="not-a-list", export_prices=[0.05])  # type: ignore[arg-type]

        # Negative tariffs are valid in EU markets; -0.0 is normalized
        t = TariffSchedule(import_prices=[-0.15, -0.0], export_prices=[-0.05, -0.0])
        assert t.import_prices[0] == -0.15
        assert not _is_neg_zero(t.import_prices[1])
        assert not _is_neg_zero(t.export_prices[1])

    def test_problem_inputs_validation_and_consistency(self) -> None:
        with pytest.raises(ValidationError):
            ProblemInputs(
                environment_id=True,  # type: ignore[arg-type]
                horizon_hours=1,
                pv_forecast_p50=[0.0],
                demand_forecast=[1.0],
                assets=[],
                tariffs=TariffSchedule(import_prices=[0.1], export_prices=[0.05]),
            )
        with pytest.raises(ValidationError):
            ProblemInputs(
                environment_id=1,
                horizon_hours=True,  # type: ignore[arg-type]
                pv_forecast_p50=[0.0],
                demand_forecast=[1.0],
                assets=[],
                tariffs=TariffSchedule(import_prices=[0.1], export_prices=[0.05]),
            )
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=2, pv=[1.0])  # length mismatch
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=2, demand=[1.0, 2.0, 3.0])  # length mismatch
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=2, import_prices=[0.1], export_prices=[0.05])
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=1, pv=[-1.0])  # negative PV rejected
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=1, grid_limit_kw=-1.0)
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=1, grid_limit_kw=float("inf"))
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=1, grid_limit_kw=True)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            ProblemInputs(
                environment_id=1,
                horizon_hours=1,
                step_minutes=15,
                pv_forecast_p50=[0.5] * 4,
                demand_forecast=[1.0] * 4,
                assets=[],
                tariffs=TariffSchedule(
                    import_prices=[0.2] * 4, export_prices=[0.05] * 4, step_minutes=60
                ),
            )

        # Non-empty mismatched lengths are rejected
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=24, pv=[1.0] * 5)
        with pytest.raises(ValidationError):
            _make_problem(horizon_hours=2, demand=[1.0, 2.0, 3.0])
        with pytest.raises(ValidationError):
            _make_problem(
                horizon_hours=24, import_prices=[0.1] * 5, export_prices=[0.05] * 5
            )

        # Backwards-compatible default/empty forecasts & tariffs succeed cleanly
        default_inputs = ProblemInputs(
            environment_id=0,
            horizon_hours=24,
            grid_limit_kw=100.0,
        )
        assert default_inputs.pv_forecast_p50 == []
        assert default_inputs.demand_forecast == []
        assert default_inputs.assets == []
        assert default_inputs.tariffs.import_prices == []

        # Empty forecasts with populated tariffs + battery (algorithm comparison API pattern)
        reconstructed = ProblemInputs(
            environment_id=0,
            horizon_hours=24,
            pv_forecast_p50=[],
            demand_forecast=[],
            assets=[_make_battery(asset_id=0, capacity_kw=5.0, capacity_kwh=10.0)],
            tariffs=TariffSchedule(
                import_prices=[0.25] * 24,
                export_prices=[0.10] * 24,
            ),
            grid_limit_kw=100.0,
        )
        for sample in (default_inputs, reconstructed):
            for solver in (
                solve_milp,
                solve_mpc,
                solve_rule_based,
                solve_hybrid_milp_reg,
            ):
                sol = solver(sample)
                assert sol.status in ("optimal", "feasible", "fallback")
                _assert_physics_invariants(sample, sol)

        # Islanded zero grid_limit_kw is valid
        islanded = _make_problem(horizon_hours=2, grid_limit_kw=0.0)
        assert islanded.grid_limit_kw == 0.0

    def test_problem_inputs_copies_caller_lists(self) -> None:
        pv = [1.0, 2.0]
        dem = [3.0, 4.0]
        imp = [0.2, 0.3]
        exp = [0.05, 0.05]
        assets = [_make_battery()]
        inputs = _make_problem(
            horizon_hours=2,
            pv=pv,
            demand=dem,
            import_prices=imp,
            export_prices=exp,
            assets=assets,
        )
        pv[0] = 999.0
        dem[0] = 999.0
        imp[0] = 999.0
        exp[0] = 999.0
        assets.clear()
        assert inputs.pv_forecast_p50 == [1.0, 2.0]
        assert inputs.demand_forecast == [3.0, 4.0]
        assert inputs.tariffs.import_prices == [0.2, 0.3]
        assert inputs.tariffs.export_prices == [0.05, 0.05]
        assert len(inputs.assets) == 1

    @pytest.mark.parametrize(
        "bad", [float("nan"), float("inf"), float("-inf"), True, False]
    )
    def test_hourly_dispatch_kpis_solution_reject_bad_values(self, bad: Any) -> None:
        with pytest.raises(ValidationError):
            HourlyDispatch(
                hour=bad,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=0.0,
                battery_soc=0.0,
            )
        with pytest.raises(ValidationError):
            HourlyDispatch(
                hour=0,
                pv_kw=bad,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=0.0,
                battery_soc=0.0,
            )
        with pytest.raises(ValidationError):
            KPIs(
                total_cost_eur=bad,
                grid_import_kwh=0.0,
                grid_export_kwh=0.0,
                self_consumption_pct=100.0,
                self_sufficiency_pct=100.0,
                peak_import_kw=0.0,
            )
        with pytest.raises(ValidationError):
            Solution(
                algorithm="milp",
                status="optimal",
                dispatch=[],
                kpis=KPIs(
                    total_cost_eur=0.0,
                    grid_import_kwh=0.0,
                    grid_export_kwh=0.0,
                    self_consumption_pct=100.0,
                    self_sufficiency_pct=100.0,
                    peak_import_kw=0.0,
                ),
                solve_time_s=bad,
            )

    def test_compute_dispatch_kpis_fsum_and_zero_denominators(self) -> None:
        # Empty dispatch
        kpis_empty = compute_dispatch_kpis(
            [], TariffSchedule(import_prices=[0.2], export_prices=[0.1]), []
        )
        assert kpis_empty.total_cost_eur == 0.0
        assert kpis_empty.self_consumption_pct == 100.0
        assert kpis_empty.self_sufficiency_pct == 100.0
        assert kpis_empty.peak_import_kw == 0.0

        # Catastrophic cancellation resisted by math.fsum
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1e12,
                grid_export_kw=0.0,
                battery_soc=0.0,
            ),
            HourlyDispatch(
                hour=1,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1.0,
                grid_export_kw=0.0,
                battery_soc=0.0,
            ),
            HourlyDispatch(
                hour=2,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=1e12,
                battery_soc=0.0,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[1.0, 0.25, 1.0],
            export_prices=[1.0, 0.0, 1.0],
        )
        kpis = compute_dispatch_kpis(dispatch, tariffs, [0.0, 0.0, 0.0])
        assert kpis.total_cost_eur == pytest.approx(0.25, abs=1e-4)
        assert not _is_neg_zero(normalize_zero(-0.0))

    def test_aggregate_batteries_and_validate_initial_soc(self) -> None:
        assert aggregate_batteries([]) is None
        assert aggregate_batteries([_make_battery(capacity_kwh=0.0)]) is None
        assert aggregate_batteries([_make_battery(capacity_kwh=None)]) is None

        b1 = _make_battery(
            asset_id=1,
            capacity_kw=5.0,
            capacity_kwh=10.0,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.90,
            discharge_efficiency=0.80,
        )
        b2 = _make_battery(
            asset_id=2,
            capacity_kw=15.0,
            capacity_kwh=30.0,
            soc_min=0.2,
            soc_max=0.8,
            charge_efficiency=0.96,
            discharge_efficiency=0.92,
        )
        agg = aggregate_batteries([b1, b2])
        assert agg is not None
        assert agg.battery_count == 2
        assert agg.capacity_kwh == pytest.approx(40.0)
        assert agg.capacity_kw == pytest.approx(20.0)
        assert agg.soc_min_kwh == pytest.approx(7.0)
        assert agg.soc_max_kwh == pytest.approx(33.0)
        assert agg.charge_efficiency == pytest.approx((0.90 * 10 + 0.96 * 30) / 40)
        assert agg.discharge_efficiency == pytest.approx((0.80 * 10 + 0.92 * 30) / 40)

        # validate_initial_soc error paths
        assert validate_initial_soc(None, None) == 0.0
        assert validate_initial_soc(0.0, None) == 0.0
        with pytest.raises(ValueError):
            validate_initial_soc(True, agg)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            validate_initial_soc("5.0", agg)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            validate_initial_soc(float("nan"), agg)
        with pytest.raises(ValueError):
            validate_initial_soc(-1.0, agg)
        with pytest.raises(ValueError):
            validate_initial_soc(2.0, None)
        with pytest.raises(ValueError):
            validate_initial_soc(1.0, agg)  # below soc_min_kwh=7.0
        with pytest.raises(ValueError):
            validate_initial_soc(35.0, agg)  # above soc_max_kwh=33.0
        # Tiny rounding tolerance clamped cleanly
        assert validate_initial_soc(7.0 - 1e-6, agg) == pytest.approx(7.0)
        assert validate_initial_soc(33.0 + 1e-6, agg) == pytest.approx(33.0)


# ---------------------------------------------------------------------------
# 2. MILP hardening tests
# ---------------------------------------------------------------------------


class TestMILPHardening:
    def test_negative_import_prices_no_simultaneous_charge_discharge(self) -> None:
        """Under negative import prices + lossy battery, MILP must NOT burn energy."""
        bat = _make_battery(
            capacity_kw=10.0,
            capacity_kwh=20.0,
            charge_efficiency=0.85,
            discharge_efficiency=0.85,
        )
        inputs = _make_problem(
            horizon_hours=6,
            pv=[0.0, 2.0, 5.0, 5.0, 1.0, 0.0],
            demand=[3.0, 3.0, 3.0, 3.0, 3.0, 3.0],
            import_prices=[-0.20, -0.15, 0.25, 0.30, -0.10, 0.20],
            export_prices=[-0.25, -0.20, 0.10, 0.12, -0.15, 0.08],
            assets=[bat],
        )
        sol = solve_milp(inputs)
        assert sol.status == "optimal"
        assert sol.metadata["n_binary_variables"] > 0
        _assert_physics_invariants(inputs, sol)

    def test_inverted_tariffs_no_simultaneous_grid_import_export(self) -> None:
        """When export_price > import_price, MILP must NOT import and export simultaneously."""
        bat = _make_battery(capacity_kw=5.0, capacity_kwh=10.0)
        inputs = _make_problem(
            horizon_hours=4,
            pv=[2.0, 6.0, 1.0, 0.0],
            demand=[3.0, 2.0, 4.0, 2.0],
            import_prices=[0.05, 0.05, 0.10, 0.10],
            export_prices=[0.25, 0.25, 0.20, 0.20],
            assets=[bat],
            grid_limit_kw=30.0,
        )
        sol = solve_milp(inputs)
        assert sol.status == "optimal"
        _assert_physics_invariants(inputs, sol)

    def test_zero_and_equal_tariffs_clean_degeneracy(self) -> None:
        bat_lossless = _make_battery(charge_efficiency=1.0, discharge_efficiency=1.0)
        inputs = _make_problem(
            horizon_hours=4,
            pv=[4.0, 0.0, 4.0, 0.0],
            demand=[2.0, 4.0, 2.0, 4.0],
            import_prices=[0.0, 0.15, 0.0, 0.15],
            export_prices=[0.0, 0.15, 0.0, 0.15],
            assets=[bat_lossless],
        )
        sol = solve_milp(inputs)
        assert sol.status == "optimal"
        _assert_physics_invariants(inputs, sol)

    def test_zero_capacity_battery_and_multiple_batteries(self) -> None:
        # Zero-capacity battery behaves identically to no battery
        inputs_zero = _make_problem(
            horizon_hours=4,
            assets=[_make_battery(capacity_kwh=0.0)],
        )
        sol_zero = solve_milp(inputs_zero)
        assert sol_zero.status == "optimal"
        assert milp_find_battery(inputs_zero.assets) is None
        _assert_physics_invariants(inputs_zero, sol_zero)

        # Multiple batteries aggregated cleanly
        b1 = _make_battery(
            asset_id=1,
            capacity_kw=4.0,
            capacity_kwh=8.0,
            charge_efficiency=0.90,
            discharge_efficiency=0.88,
        )
        b2 = _make_battery(
            asset_id=2,
            capacity_kw=6.0,
            capacity_kwh=12.0,
            charge_efficiency=0.96,
            discharge_efficiency=0.94,
        )
        inputs_multi = _make_problem(
            horizon_hours=6,
            pv=[0.0, 8.0, 12.0, 4.0, 0.0, 0.0],
            demand=[5.0, 2.0, 2.0, 5.0, 8.0, 6.0],
            import_prices=[0.10, 0.10, 0.10, 0.35, 0.40, 0.30],
            export_prices=[0.05] * 6,
            assets=[b1, b2],
        )
        sol_multi = solve_milp(inputs_multi)
        assert sol_multi.status == "optimal"
        assert sol_multi.metadata["battery_count"] == 2
        assert milp_find_battery(inputs_multi.assets) == b1
        _assert_physics_invariants(inputs_multi, sol_multi)

    def test_15min_mtu_and_islanded_zero_grid_limit(self) -> None:
        bat = _make_battery(capacity_kw=10.0, capacity_kwh=20.0)
        inputs_15m = _make_problem(
            horizon_hours=2,
            step_minutes=15,
            pv=[0.5, 1.0, 1.5, 2.0, 1.0, 0.5, 0.0, 0.0],
            demand=[1.0] * 8,
            import_prices=[0.10] * 4 + [0.35] * 4,
            export_prices=[0.05] * 8,
            assets=[bat],
        )
        sol_15m = solve_milp(inputs_15m)
        assert sol_15m.status == "optimal"
        _assert_physics_invariants(inputs_15m, sol_15m)

        # Islanded microgrid (grid_limit_kw=0.0) feasible via battery
        inputs_island = _make_problem(
            horizon_hours=2,
            pv=[5.0, 0.0],
            demand=[2.0, 3.0],
            assets=[bat],
            grid_limit_kw=0.0,
        )
        sol_island = solve_milp(inputs_island)
        assert sol_island.status == "optimal"
        _assert_physics_invariants(inputs_island, sol_island)

    def test_tight_grid_cap_infeasible_and_fallbacks(self) -> None:
        # Infeasible tight grid cap
        inputs_inf = _make_problem(
            horizon_hours=3,
            pv=[0.0, 0.0, 0.0],
            demand=[80.0, 80.0, 80.0],
            grid_limit_kw=10.0,
        )
        sol_inf = solve_milp(inputs_inf)
        assert sol_inf.status == "infeasible"
        assert sol_inf.metadata["fallback"] == "rule_based"
        _assert_physics_invariants(inputs_inf, sol_inf, check_kirchhoff=False)

        # Fallback when scipy unavailable
        inputs_ok = _make_problem(horizon_hours=3, assets=[_make_battery()])
        with patch.object(milp_mod, "_SCIPY_AVAILABLE", False):
            sol_no_scipy = solve_milp(inputs_ok)
            assert sol_no_scipy.status == "fallback"
            assert "scipy" in sol_no_scipy.metadata["fallback_reason"]
            _assert_physics_invariants(inputs_ok, sol_no_scipy)

        # Fallback when _linprog raises exception
        with patch.object(
            milp_mod, "_linprog", side_effect=RuntimeError("solver crash")
        ):
            sol_err = solve_milp(inputs_ok)
            assert sol_err.status == "error"
            assert sol_err.metadata["fallback"] == "rule_based"
            _assert_physics_invariants(inputs_ok, sol_err)

        # Fallback when _linprog returns non-finite x
        bad_res = SimpleNamespace(
            status=0,
            x=np.array([float("nan")] * 15),
            message="corrupt",
        )
        with patch.object(milp_mod, "_linprog", return_value=bad_res):
            sol_nan = solve_milp(inputs_ok)
            assert sol_nan.status == "error"
            _assert_physics_invariants(inputs_ok, sol_nan)

        # Second-pass complementarity re-solve when LP returns simultaneous bat flows
        # (e.g., crafted synthetic LP output with bc=2, bd=2 on hour 0)
        sim_x = np.zeros(15, dtype=np.float64)
        sim_x[2] = 2.0  # bc[0]
        sim_x[3] = 2.0  # bd[0]
        sim_x[4] = 10.0
        sim_x[9] = 10.0
        sim_x[14] = 10.0
        real_linprog: Any = getattr(milp_mod, "_linprog")
        call_count = {"n": 0}

        def _flaky_first_pass(*args: Any, **kwargs: Any) -> Any:
            call_count["n"] += 1
            if call_count["n"] == 1:
                return SimpleNamespace(status=0, x=sim_x, message="degenerate")
            return real_linprog(*args, **kwargs)

        with patch.object(milp_mod, "_linprog", side_effect=_flaky_first_pass):
            sol_re = solve_milp(inputs_ok)
            assert call_count["n"] == 2
            assert sol_re.status == "optimal"
            _assert_physics_invariants(inputs_ok, sol_re)

        # Second-pass exception handled gracefully
        call_count["n"] = 0

        def _crash_second_pass(*args: Any, **kwargs: Any) -> Any:
            call_count["n"] += 1
            if call_count["n"] == 1:
                return SimpleNamespace(status=0, x=sim_x, message="degenerate")
            raise RuntimeError("second pass boom")

        with patch.object(milp_mod, "_linprog", side_effect=_crash_second_pass):
            sol_re_err = solve_milp(inputs_ok)
            assert sol_re_err.status == "error"
            _assert_physics_invariants(inputs_ok, sol_re_err)

    def test_milp_invalid_initial_soc_raises(self) -> None:
        inputs = _make_problem(horizon_hours=2, assets=[_make_battery()])
        for bad in (True, False, float("nan"), float("inf"), -1.0, 999.0):
            with pytest.raises(ValueError):
                solve_milp(inputs, initial_soc=bad)  # type: ignore[arg-type]

        # Algorithm class smoke check
        algo = MILPAlgorithm()
        assert algo.name == "milp"
        assert algo.metadata()["supports_battery"] is True

    def test_iterative_complementarity_prevents_shifting_loss_burn(self) -> None:
        """Regression test (PR #273 Round 14): HiGHS must not shift simultaneous
        charge+discharge loss-burning to an unconstrained hour on pass 2 and
        return status='optimal' on a physically infeasible problem."""
        bat = _make_battery(
            capacity_kw=10.0,
            capacity_kwh=10.0,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.8,
            discharge_efficiency=0.8,
        )
        # Initial SoC = 5.0 kWh, max headroom = 4.0 kWh -> max absorbable PV = 5.0 kWh.
        # With grid_limit_kw=0 and positive tariffs, LP relaxation burns SoC via
        # simultaneous charge+discharge in any unconstrained hour 0..2 to fit pv[3]=6.0.
        inputs_shift = _make_problem(
            horizon_hours=4,
            pv=[0.0, 0.0, 0.0, 6.0],
            demand=[0.0, 0.0, 0.0, 0.0],
            import_prices=[0.20, 0.20, 0.20, 0.20],
            export_prices=[0.10, 0.10, 0.10, 0.10],
            assets=[bat],
            grid_limit_kw=0.0,
        )
        sol_shift = solve_milp(inputs_shift)
        assert sol_shift.status == "infeasible"
        assert sol_shift.metadata["fallback"] == "rule_based"
        _assert_physics_invariants(inputs_shift, sol_shift, check_kirchhoff=False)

        # Multi-pass shifting complementarity: pass 1 violates h=0, pass 2 shifts to h=1,
        # pass 3 resolves cleanly with binaries on both h=0 and h=1.
        inputs_ok = _make_problem(horizon_hours=3, assets=[_make_battery()])
        real_linprog: Any = getattr(milp_mod, "_linprog")
        sim_h0 = np.zeros(15, dtype=np.float64)
        sim_h0[2] = 2.0
        sim_h0[3] = 2.0
        sim_h0[4] = sim_h0[9] = sim_h0[14] = 10.0
        sim_h1 = np.zeros(16, dtype=np.float64)
        sim_h1[7] = 2.0
        sim_h1[8] = 2.0
        sim_h1[4] = sim_h1[9] = sim_h1[14] = 10.0

        calls = {"n": 0}

        def _shift_twice(*args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                return SimpleNamespace(status=0, x=sim_h0, message="burn h0")
            if calls["n"] == 2:
                return SimpleNamespace(status=0, x=sim_h1, message="burn h1")
            return real_linprog(*args, **kwargs)

        with patch.object(milp_mod, "_linprog", side_effect=_shift_twice):
            sol_resolved = solve_milp(inputs_ok)
            assert calls["n"] == 3
            assert sol_resolved.status == "optimal"
            _assert_physics_invariants(inputs_ok, sol_resolved)

        # Persistent violation even after violating hours have binaries must NEVER
        # return status="optimal".
        persist_calls = {"n": 0}

        def _always_violate(*args: Any, **kwargs: Any) -> Any:
            persist_calls["n"] += 1
            return SimpleNamespace(status=0, x=sim_h0, message="persistent burn")

        with patch.object(milp_mod, "_linprog", side_effect=_always_violate):
            sol_persist = solve_milp(inputs_ok)
            assert persist_calls["n"] == 2
            assert sol_persist.status == "error"
            assert sol_persist.metadata.get("complementarity_violation") is True
            assert sol_persist.metadata.get("fallback") == "rule_based"
            _assert_physics_invariants(inputs_ok, sol_persist)


# ---------------------------------------------------------------------------
# 3. MPC hardening tests
# ---------------------------------------------------------------------------


class TestMPCHardening:
    @pytest.mark.parametrize(
        "pred_h,ctrl_h",
        [
            (0, 1),
            (-4, 1),
            (8761, 1),
            (True, 1),
            (4, 0),
            (4, -1),
            (4, True),
            (4, 5),
            (4.5, 2),  # type: ignore[arg-type]
            (4, 2.5),  # type: ignore[arg-type]
        ],
    )
    def test_mpc_invalid_horizon_parameters_raise(
        self, pred_h: Any, ctrl_h: Any
    ) -> None:
        inputs = _make_problem(horizon_hours=6)
        with pytest.raises(ValueError):
            solve_mpc(inputs, prediction_horizon=pred_h, control_step=ctrl_h)
        with pytest.raises(ValueError):
            MPCAlgorithm(prediction_horizon=pred_h, control_step=ctrl_h)

    def test_mpc_shrinking_horizon_avoids_spurious_tail_infeasibility(self) -> None:
        """Peak demand in final 2 hours feasible with battery must NOT go infeasible
        from fabricated tail padding."""
        bat = _make_battery(
            capacity_kw=10.0,
            capacity_kwh=20.0,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
        )
        # First 4 hours: light load, last 2 hours: demand=14 > grid_limit=10 (battery covers 4 kW x 2h = 8 kWh)
        inputs = _make_problem(
            horizon_hours=6,
            pv=[0.0] * 6,
            demand=[2.0, 2.0, 2.0, 2.0, 14.0, 14.0],
            assets=[bat],
            grid_limit_kw=10.0,
        )
        sol = solve_mpc(inputs, prediction_horizon=24, control_step=4)
        assert sol.status == "optimal"
        assert sol.metadata["windows_solved"] == 2
        _assert_physics_invariants(inputs, sol)

    def test_mpc_soc_handoff_repeating_decimals_and_custom_windows(self) -> None:
        """Repeating-decimal capacity_kwh must not drift out of [soc_min, soc_max] across windows."""
        bat = _make_battery(
            capacity_kw=5.0,
            capacity_kwh=10.0 / 3.0,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.93,
            discharge_efficiency=0.89,
        )
        inputs = _make_problem(
            horizon_hours=10,
            pv=[0.0, 6.0, 6.0, 0.0, 0.0, 6.0, 6.0, 0.0, 0.0, 0.0],
            demand=[4.0, 1.0, 1.0, 4.0, 4.0, 1.0, 1.0, 4.0, 4.0, 4.0],
            import_prices=[0.30, 0.10, 0.10, 0.35, 0.35, 0.10, 0.10, 0.35, 0.35, 0.35],
            export_prices=[0.05] * 10,
            assets=[bat],
        )
        sol = solve_mpc(inputs, prediction_horizon=4, control_step=2)
        assert sol.status == "optimal"
        assert sol.metadata["windows_solved"] == 5
        _assert_physics_invariants(inputs, sol)

    def test_mpc_15min_mtu_and_multi_battery_and_negative_prices(self) -> None:
        b1 = _make_battery(asset_id=1, capacity_kw=3.0, capacity_kwh=6.0)
        b2 = _make_battery(asset_id=2, capacity_kw=4.0, capacity_kwh=8.0)
        inputs = _make_problem(
            horizon_hours=3,
            step_minutes=15,
            pv=[0.5] * 12,
            demand=[1.0] * 12,
            import_prices=[-0.10] * 4 + [0.25] * 8,
            export_prices=[-0.15] * 4 + [0.05] * 8,
            assets=[b1, b2],
        )
        algo = MPCAlgorithm(prediction_horizon=2, control_step=1)
        sol = algo.solve(inputs)
        assert sol.status == "optimal"
        assert sol.metadata["windows_solved"] == 3
        assert sol.metadata["battery_count"] == 2
        _assert_physics_invariants(inputs, sol)

    def test_mpc_status_aggregation_and_helpers(self) -> None:
        assert _extract_soc_at([]) == 0.0
        assert _aggregate_status([]) == "error"
        assert _aggregate_status(["optimal", "feasible"]) == "feasible"
        assert _aggregate_status(["optimal", "fallback"]) == "fallback"
        assert _aggregate_status(["fallback", "infeasible"]) == "infeasible"
        assert _aggregate_status(["infeasible", "error"]) == "error"

        inputs = _make_problem(horizon_hours=4)
        assert mpc_find_battery(inputs.assets) is None
        bat = _make_battery()
        assert mpc_find_battery([bat]) == bat
        with pytest.raises(ValueError):
            _slice_inputs(inputs, start_hour=4, length_hours=4)

        # Fallback propagation when inner MILP returns fallback
        fallback_sol = solve_rule_based(inputs)
        patched_sol = Solution(
            algorithm="milp",
            status="fallback",
            dispatch=fallback_sol.dispatch,
            kpis=fallback_sol.kpis,
            solve_time_s=0.001,
        )
        with patch.object(mpc_mod, "solve_milp", return_value=patched_sol):
            sol = solve_mpc(inputs)
            assert sol.status == "fallback"

        # Empty inner dispatch guard breaks safely
        empty_sol = Solution(
            algorithm="milp",
            status="error",
            dispatch=[],
            kpis=fallback_sol.kpis,
            solve_time_s=0.001,
        )
        with patch.object(mpc_mod, "solve_milp", return_value=empty_sol):
            sol_empty = solve_mpc(inputs)
            assert sol_empty.status == "error"
            assert sol_empty.dispatch == []


# ---------------------------------------------------------------------------
# 4. Rule-based hardening tests
# ---------------------------------------------------------------------------


class TestRuleBasedHardening:
    def test_exported_pv_preserved_in_dispatch_and_kpis(self) -> None:
        """Regression test: exported PV must be included in HourlyDispatch.pv_kw
        so Kirchhoff balance and self_consumption_pct are physically accurate."""
        inputs = _make_problem(
            horizon_hours=2,
            pv=[10.0, 10.0],
            demand=[3.0, 3.0],
            assets=[],
        )
        sol = solve_rule_based(inputs)
        assert sol.status == "optimal"
        for d in sol.dispatch:
            assert d.pv_kw == pytest.approx(10.0, abs=1e-6)
            assert d.grid_export_kw == pytest.approx(7.0, abs=1e-6)
        # 3 kW self-consumed out of 10 kW PV = 30%
        assert sol.kpis.self_consumption_pct == pytest.approx(30.0, abs=0.01)
        _assert_physics_invariants(inputs, sol)

    def test_charge_headroom_accounts_for_charge_efficiency(self) -> None:
        """With eta_c=0.8, 4 kWh headroom must absorb 4/0.8 = 5 kW from excess PV."""
        bat = _make_battery(
            capacity_kw=10.0,
            capacity_kwh=10.0,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.8,
            discharge_efficiency=0.9,
        )
        inputs = _make_problem(
            horizon_hours=1,
            pv=[10.0],
            demand=[0.0],
            assets=[bat],
        )
        # Initial SoC midpoint = 5.0 kWh, max = 9.0 kWh, headroom = 4.0 kWh
        sol = solve_rule_based(inputs)
        d = sol.dispatch[0]
        assert d.battery_charge_kw == pytest.approx(5.0, abs=1e-5)
        assert d.battery_soc == pytest.approx(9.0, abs=1e-5)
        assert d.grid_export_kw == pytest.approx(5.0, abs=1e-5)
        _assert_physics_invariants(inputs, sol)

    def test_curtailment_tight_grid_negative_demand_and_direct_helper(self) -> None:
        # Tight grid cap causes unserved demand -> status="infeasible"
        inputs_unserved = _make_problem(
            horizon_hours=2,
            pv=[0.0, 0.0],
            demand=[50.0, 50.0],
            grid_limit_kw=20.0,
        )
        sol_unserved = solve_rule_based(inputs_unserved)
        assert sol_unserved.status == "infeasible"
        assert sol_unserved.metadata["unserved_demand_kwh"] == pytest.approx(60.0)
        _assert_physics_invariants(inputs_unserved, sol_unserved, check_kirchhoff=False)

        # Excess PV > grid_limit_kw curtails PV while preserving Kirchhoff balance
        inputs_curtail = _make_problem(
            horizon_hours=1,
            pv=[50.0],
            demand=[5.0],
            grid_limit_kw=10.0,
        )
        sol_curtail = solve_rule_based(inputs_curtail)
        assert sol_curtail.status == "optimal"
        assert sol_curtail.metadata["curtailed_pv_kwh"] == pytest.approx(35.0)
        assert sol_curtail.dispatch[0].pv_kw == pytest.approx(15.0)
        _assert_physics_invariants(inputs_curtail, sol_curtail)

        # Negative demand (prosumer/V2G export) preserves Kirchhoff balance
        inputs_neg_dem = _make_problem(
            horizon_hours=1,
            pv=[3.0],
            demand=[-2.0],
            assets=[_make_battery(capacity_kw=10.0, capacity_kwh=20.0)],
        )
        sol_neg_dem = solve_rule_based(inputs_neg_dem)
        assert sol_neg_dem.status == "optimal"
        _assert_physics_invariants(inputs_neg_dem, sol_neg_dem)

        # Direct helper calls
        bat = _make_battery(capacity_kw=5.0, capacity_kwh=10.0)
        assert rb_find_battery([bat]) == bat
        assert rb_find_battery([]) is None
        disp = _rule_based_hour(
            hour=0,
            pv_kw=6.0,
            demand_kw=2.0,
            soc_kwh=5.0,
            battery=bat,
            grid_limit_kw=10.0,
        )
        assert disp.battery_charge_kw > 0.0
        assert RuleBasedAlgorithm().name == "rule_based"

    def test_negative_demand_exceeding_export_and_battery_capacity_is_infeasible(
        self,
    ) -> None:
        """Regression test (PR #273 Round 14): non-PV surplus from negative demand
        must not be misattributed as curtailed_pv_kw or marked status='optimal'."""
        # Exact reproducer: pv=0, demand=-20, grid_limit_kw=5, no battery
        inputs_no_pv = _make_problem(
            horizon_hours=1,
            pv=[0.0],
            demand=[-20.0],
            assets=[],
            grid_limit_kw=5.0,
        )
        sol_no_pv = solve_rule_based(inputs_no_pv)
        assert sol_no_pv.status == "infeasible"
        assert sol_no_pv.metadata["curtailed_pv_kwh"] == 0.0
        assert sol_no_pv.metadata["unexported_surplus_kwh"] == pytest.approx(15.0)
        assert sol_no_pv.dispatch[0].pv_kw == 0.0
        assert sol_no_pv.dispatch[0].grid_export_kw == pytest.approx(5.0)
        _assert_physics_invariants(inputs_no_pv, sol_no_pv, check_kirchhoff=False)

        # Partial PV + battery: PV curtailment is capped at actual pv_kw, remainder
        # is tracked as unexported_surplus_kwh -> status="infeasible".
        inputs_partial_pv = _make_problem(
            horizon_hours=1,
            pv=[3.0],
            demand=[-20.0],
            assets=[_make_battery(capacity_kw=5.0, capacity_kwh=20.0)],
            grid_limit_kw=5.0,
        )
        sol_partial = solve_rule_based(inputs_partial_pv)
        assert sol_partial.status == "infeasible"
        assert sol_partial.metadata["curtailed_pv_kwh"] == pytest.approx(3.0)
        assert sol_partial.metadata["unexported_surplus_kwh"] == pytest.approx(10.0)
        assert sol_partial.dispatch[0].pv_kw == 0.0
        assert sol_partial.dispatch[0].battery_charge_kw == pytest.approx(5.0)
        assert sol_partial.dispatch[0].grid_export_kw == pytest.approx(5.0)
        _assert_physics_invariants(
            inputs_partial_pv, sol_partial, check_kirchhoff=False
        )

        # Negative demand + sufficient PV so PV curtailment alone restores Kirchhoff balance
        inputs_curtailable = _make_problem(
            horizon_hours=1,
            pv=[10.0],
            demand=[-2.0],
            assets=[],
            grid_limit_kw=5.0,
        )
        sol_curt = solve_rule_based(inputs_curtailable)
        assert sol_curt.status == "optimal"
        assert sol_curt.metadata["curtailed_pv_kwh"] == pytest.approx(7.0)
        assert sol_curt.metadata["unexported_surplus_kwh"] == 0.0
        assert sol_curt.dispatch[0].pv_kw == pytest.approx(3.0)
        _assert_physics_invariants(inputs_curtailable, sol_curt)


# ---------------------------------------------------------------------------
# 5. Hybrid MILP reg hardening tests
# ---------------------------------------------------------------------------


class TestHybridMILPRegHardening:
    def test_uses_real_forecasts_and_kwh_soc_units(self) -> None:
        """Regression test: hybrid_milp_reg must use ProblemInputs PV/demand and kWh SoC."""
        bat = _make_battery(
            capacity_kw=5.0,
            capacity_kwh=20.0,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.92,
            discharge_efficiency=0.88,
        )
        inputs = _make_problem(
            horizon_hours=6,
            pv=[0.0, 4.0, 8.0, 6.0, 1.0, 0.0],
            demand=[3.0, 3.0, 2.0, 4.0, 5.0, 3.0],
            import_prices=[0.15, 0.12, 0.10, 0.25, 0.35, 0.20],
            export_prices=[0.05] * 6,
            assets=[bat],
        )
        sol = solve_hybrid_milp_reg(inputs)
        assert sol.algorithm == "hybrid_milp"
        assert sol.status in ("optimal", "feasible", "fallback")
        # Must reflect real PV forecast (not zeros!)
        assert [d.pv_kw for d in sol.dispatch] == pytest.approx(inputs.pv_forecast_p50)
        # SoC must be in kWh (between 2.0 and 18.0), NOT [0, 1] fraction!
        assert all(2.0 - 1e-4 <= d.battery_soc <= 18.0 + 1e-4 for d in sol.dispatch)
        _assert_physics_invariants(inputs, sol)

    def test_no_battery_and_zero_capacity_battery_do_not_crash(self) -> None:
        inputs_no_bat = _make_problem(
            horizon_hours=4,
            pv=[0.0, 5.0, 8.0, 0.0],
            demand=[3.0, 2.0, 2.0, 4.0],
            assets=[],
        )
        sol = solve_hybrid_milp_reg(inputs_no_bat)
        assert sol.status == "optimal"
        assert sol.metadata["method"] == "no_battery_direct"
        _assert_physics_invariants(inputs_no_bat, sol)

        # Zero-capacity battery handled cleanly via no-battery direct path
        inputs_zero_cap = _make_problem(
            horizon_hours=2,
            assets=[_make_battery(capacity_kwh=0.0)],
        )
        sol_zero = solve_hybrid_milp_reg(inputs_zero_cap)
        assert sol_zero.status == "optimal"
        _assert_physics_invariants(inputs_zero_cap, sol_zero)

        # No-battery infeasible tight grid cap
        inputs_inf = _make_problem(
            horizon_hours=2,
            pv=[0.0, 50.0],
            demand=[40.0, 0.0],
            grid_limit_kw=10.0,
            assets=[],
        )
        sol_inf = solve_hybrid_milp_reg(inputs_inf)
        assert sol_inf.status == "infeasible"
        _assert_physics_invariants(inputs_inf, sol_inf, check_kirchhoff=False)

    def test_grid_limit_repair_and_infeasibility_and_fallbacks(self) -> None:
        bat = _make_battery(capacity_kw=10.0, capacity_kwh=20.0)
        # Feasible ONLY if battery discharges/charges to respect tight grid_limit_kw=5.0
        inputs_tight = _make_problem(
            horizon_hours=4,
            pv=[0.0, 0.0, 12.0, 0.0],
            demand=[8.0, 8.0, 0.0, 8.0],
            assets=[bat],
            grid_limit_kw=5.0,
        )
        sol_tight = solve_hybrid_milp_reg(inputs_tight)
        assert sol_tight.status in ("optimal", "feasible", "fallback")
        _assert_physics_invariants(inputs_tight, sol_tight)

        # Truly infeasible even with battery
        inputs_impossible = _make_problem(
            horizon_hours=3,
            pv=[0.0, 0.0, 0.0],
            demand=[50.0, 50.0, 50.0],
            assets=[bat],
            grid_limit_kw=5.0,
        )
        sol_impossible = solve_hybrid_milp_reg(inputs_impossible)
        assert sol_impossible.status == "infeasible"
        _assert_physics_invariants(
            inputs_impossible, sol_impossible, check_kirchhoff=False
        )

        # Exception in HybridMILPOptimizer.optimize -> MILP fallback
        with patch(
            "app.services.optimization.algorithms.hybrid_milp_reg.HybridMILPOptimizer.optimize",
            side_effect=RuntimeError("optimizer failed"),
        ):
            sol_fb = solve_hybrid_milp_reg(inputs_tight)
            assert sol_fb.status == "fallback"
            assert sol_fb.metadata["fallback"] == "milp"
            _assert_physics_invariants(inputs_tight, sol_fb)

        # Malformed schedule outputs -> clean MILP fallback
        for bad_schedule in (
            [],
            ["not-a-dict"] * 4,
            [{"charge_kw": float("nan"), "discharge_kw": 0.0}] * 4,
            [{"charge_kw": True, "discharge_kw": 0.0}] * 4,
        ):
            with patch(
                "app.services.optimization.algorithms.hybrid_milp_reg.HybridMILPOptimizer.optimize",
                return_value={
                    "schedule": bad_schedule,
                    "cost_eur": 0.0,
                    "status": "unknown_status",
                    "metadata": {
                        "nan_field": float("nan"),
                        "nested": {"inf": float("inf")},
                        "obj": object(),
                    },
                },
            ):
                sol_bad = solve_hybrid_milp_reg(inputs_tight)
                assert sol_bad.status == "fallback"
                _assert_physics_invariants(inputs_tight, sol_bad)

        # Projection triggers grid-limit MILP repair when schedule forces infeasible trajectory
        bad_warmstart = [{"charge_kw": 10.0, "discharge_kw": 0.0}] * 4
        with patch(
            "app.services.optimization.algorithms.hybrid_milp_reg.HybridMILPOptimizer.optimize",
            return_value={
                "schedule": bad_warmstart,
                "cost_eur": 1.0,
                "status": "optimal",
                "metadata": {"warmstart_cost_eur": 1.0},
            },
        ):
            # Force battery near empty with huge demand so greedy projection hits grid limit
            inputs_repair = _make_problem(
                horizon_hours=4,
                pv=[0.0, 0.0, 0.0, 0.0],
                demand=[0.0, 0.0, 12.0, 12.0],
                assets=[
                    _make_battery(
                        capacity_kw=10.0, capacity_kwh=20.0, soc_min=0.1, soc_max=0.9
                    )
                ],
                grid_limit_kw=8.0,
            )
            # Start at soc_min=2.0 kWh: warmstart wants charge, projection succeeds or MILP repairs
            sol_rep = solve_hybrid_milp_reg(inputs_repair, initial_soc=2.0)
            assert sol_rep.status in ("optimal", "feasible")
            _assert_physics_invariants(inputs_repair, sol_rep, initial_soc=2.0)

        # Direct projection failure triggering is_repair=True -> MILP repair
        with patch(
            "app.services.optimization.algorithms.hybrid_milp_reg.HybridMILPOptimizer.optimize",
            return_value={
                "schedule": [{"charge_kw": 0.0, "discharge_kw": 10.0}] * 4,
                "cost_eur": 1.0,
                "status": "weird_status",
                "metadata": {"ok": True},
            },
        ):
            # Start at soc_min=2.0; warmstart tries to discharge (not charge) during hours 0-1,
            # leaving battery empty at hour 2 when demand=12 > grid_limit=8 -> MILP repair pre-charges!
            inputs_need_precharge = _make_problem(
                horizon_hours=4,
                pv=[0.0, 0.0, 0.0, 0.0],
                demand=[0.0, 0.0, 12.0, 12.0],
                assets=[
                    _make_battery(
                        capacity_kw=10.0, capacity_kwh=20.0, soc_min=0.1, soc_max=0.9
                    )
                ],
                grid_limit_kw=8.0,
            )
            sol_pre = solve_hybrid_milp_reg(inputs_need_precharge, initial_soc=2.0)
            assert sol_pre.status == "feasible"
            assert sol_pre.metadata.get("repaired_by") == "milp"
            _assert_physics_invariants(inputs_need_precharge, sol_pre, initial_soc=2.0)

    def test_hybrid_algorithm_class_and_clamped_helpers(self) -> None:
        algo = HybridMILPAlgorithm()
        assert algo.name == "hybrid_milp"
        meta = algo.metadata()
        assert meta["supports_battery"] is True
        assert meta["fallback_available"] is True

        # Clamped [0, 100] and zero denominators
        assert algo._calculate_self_consumption([], [], []) == 0.0
        assert algo._calculate_self_consumption([5.0], [10.0], [0.0]) == 0.0
        assert algo._calculate_self_consumption([5.0], [0.0], [0.0]) == 100.0
        assert algo._calculate_self_sufficiency([], []) == 0.0
        assert algo._calculate_self_sufficiency([5.0], [10.0]) == 0.0
        assert algo._calculate_self_sufficiency([5.0], [0.0]) == 100.0

        sol = algo.solve(_make_problem(horizon_hours=4, assets=[_make_battery()]))
        _assert_physics_invariants(
            _make_problem(horizon_hours=4, assets=[_make_battery()]), sol
        )


# ---------------------------------------------------------------------------
# 6. Caller immutability across all 4 algorithms
# ---------------------------------------------------------------------------


class TestCallerImmutability:
    @pytest.mark.parametrize(
        "solver",
        [solve_milp, solve_mpc, solve_rule_based, solve_hybrid_milp_reg],
    )
    def test_solver_does_not_mutate_inputs(self, solver: Any) -> None:
        inputs = _make_problem(
            horizon_hours=6,
            pv=[0.0, 3.5, 7.2, 6.1, 2.0, 0.0],
            demand=[2.5, 3.0, 2.0, 4.0, 5.0, 3.5],
            import_prices=[0.12, -0.05, 0.10, 0.28, 0.35, 0.18],
            export_prices=[0.05, -0.10, 0.06, 0.10, 0.12, 0.07],
            assets=[
                AssetSpec(asset_id=1, asset_type="SOLAR_PV", capacity_kw=10.0),
                _make_battery(asset_id=2, capacity_kw=6.0, capacity_kwh=15.0),
            ],
        )
        snapshot = copy.deepcopy(inputs.model_dump())
        sol = solver(inputs)
        assert inputs.model_dump() == snapshot
        _assert_physics_invariants(inputs, sol)


# ---------------------------------------------------------------------------
# 7. Randomized physics-conservation fuzz suite (64 scenarios x 4 solvers = 256 runs)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(64))
def test_randomized_physics_conservation_fuzz(seed: int) -> None:
    """Fuzz all 4 solvers across 64 randomized scenarios (256 solver invocations)
    verifying Kirchhoff balance, SoC recurrence/bounds, power/grid caps,
    non-simultaneity, and strict JSON finiteness."""
    rng = random.Random(267000 + seed)

    horizon = rng.choice([1, 2, 3, 4, 6, 8, 12, 16])
    n_batteries = rng.choice([0, 1, 1, 2, 3])
    assets: list[AssetSpec] = []
    if rng.random() < 0.5:
        assets.append(
            AssetSpec(
                asset_id=100,
                asset_type="SOLAR_PV",
                capacity_kw=round(rng.uniform(2.0, 30.0), 3),
            )
        )
    for b_idx in range(n_batteries):
        soc_min = round(rng.uniform(0.0, 0.35), 3)
        soc_max = round(rng.uniform(max(soc_min + 0.05, 0.5), 1.0), 3)
        # Occasionally include a zero-capacity degenerate battery
        cap_kwh = (
            0.0
            if (b_idx == 2 and rng.random() < 0.3)
            else round(rng.uniform(2.0, 30.0), 3)
        )
        assets.append(
            AssetSpec(
                asset_id=b_idx + 1,
                asset_type="BATTERY",
                capacity_kw=round(rng.uniform(1.0, 15.0), 3),
                capacity_kwh=cap_kwh,
                soc_min=soc_min,
                soc_max=soc_max,
                charge_efficiency=round(rng.uniform(0.75, 1.0), 3),
                discharge_efficiency=round(rng.uniform(0.75, 1.0), 3),
            )
        )

    pv = [round(rng.uniform(0.0, 12.0), 3) for _ in range(horizon)]
    demand = [round(rng.uniform(0.0, 12.0), 3) for _ in range(horizon)]

    # Mix normal, zero, negative, and inverted tariffs
    price_mode = seed % 4
    if price_mode == 0:
        import_prices = [round(rng.uniform(0.05, 0.45), 4) for _ in range(horizon)]
        export_prices = [round(p * rng.uniform(0.2, 0.8), 4) for p in import_prices]
    elif price_mode == 1:
        import_prices = [round(rng.uniform(-0.20, 0.35), 4) for _ in range(horizon)]
        export_prices = [round(rng.uniform(-0.25, 0.20), 4) for _ in range(horizon)]
    elif price_mode == 2:
        import_prices = [round(rng.uniform(0.0, 0.25), 4) for _ in range(horizon)]
        export_prices = [round(rng.uniform(0.0, 0.35), 4) for _ in range(horizon)]
    else:
        import_prices = [0.0] * horizon
        export_prices = [0.0] * horizon

    # Ensure feasible grid limit for clean Kirchhoff conservation check
    max_net = max(abs(d - p) for d, p in zip(demand, pv, strict=True))
    grid_limit_kw = round(max_net + rng.uniform(2.0, 30.0), 3)

    inputs = _make_problem(
        horizon_hours=horizon,
        pv=pv,
        demand=demand,
        import_prices=import_prices,
        export_prices=export_prices,
        assets=assets,
        grid_limit_kw=grid_limit_kw,
    )

    sol_milp = solve_milp(inputs)
    sol_rb = solve_rule_based(inputs)
    pred_h = min(max(2, horizon // 2), 8)
    ctrl_h = max(1, pred_h // 2)
    sol_mpc = solve_mpc(inputs, prediction_horizon=pred_h, control_step=ctrl_h)
    sol_hybrid = solve_hybrid_milp_reg(inputs)

    for sol in (sol_milp, sol_rb, sol_mpc, sol_hybrid):
        assert sol.status in ("optimal", "feasible", "fallback")
        _assert_physics_invariants(inputs, sol)

    # On normal positive tariffs (price_mode == 0), globally optimal MILP must be
    # <= greedy rule-based total cost (within numerical tolerance).
    if price_mode == 0:
        assert sol_milp.kpis.total_cost_eur <= sol_rb.kpis.total_cost_eur + 1e-2
