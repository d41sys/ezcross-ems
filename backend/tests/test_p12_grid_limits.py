"""Pure unit tests for P12 time-varying grid connection limits & zero-export windows."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.algorithms.mpc import solve_mpc
from app.services.optimization.algorithms.rule_based import solve_rule_based
from app.services.optimization.kpi import compute_kpis
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    TariffSchedule,
)


def _battery(cap_kw: float = 10.0, cap_kwh: float = 20.0) -> AssetSpec:
    return AssetSpec(
        asset_id=1,
        asset_type="BATTERY",
        capacity_kw=cap_kw,
        capacity_kwh=cap_kwh,
        soc_min=0.1,
        soc_max=0.9,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
    )


def _base_inputs(
    *,
    horizon: int = 24,
    step_minutes: int = 60,
    pv: list[float] | None = None,
    demand: list[float] | None = None,
    import_prices: list[float] | None = None,
    export_prices: list[float] | None = None,
    assets: list[AssetSpec] | None = None,
    grid_limit_kw: float = 50.0,
    grid_import_limit_profile_kw: list[float] | None = None,
    grid_export_limit_profile_kw: list[float] | None = None,
    zero_export_hours: list[int] | None = None,
) -> ProblemInputs:
    steps = horizon * (60 // step_minutes)
    return ProblemInputs(
        environment_id=1,
        horizon_hours=horizon,
        step_minutes=step_minutes,  # type: ignore[arg-type]
        pv_forecast_p50=pv if pv is not None else [0.0] * steps,
        demand_forecast=demand if demand is not None else [4.0] * steps,
        assets=assets if assets is not None else [],
        tariffs=TariffSchedule(
            import_prices=(
                import_prices if import_prices is not None else [0.25] * steps
            ),
            export_prices=(
                export_prices if export_prices is not None else [0.10] * steps
            ),
            step_minutes=step_minutes,  # type: ignore[arg-type]
        ),
        grid_limit_kw=grid_limit_kw,
        grid_import_limit_profile_kw=grid_import_limit_profile_kw,
        grid_export_limit_profile_kw=grid_export_limit_profile_kw,
        zero_export_hours=zero_export_hours,
    )


class TestProblemInputsGridLimitValidation:
    def test_defaults_fallback_to_scalar_grid_limit(self) -> None:
        inputs = _base_inputs(horizon=6, grid_limit_kw=42.5)
        assert inputs.effective_import_limits_kw() == [42.5] * 6
        assert inputs.effective_export_limits_kw() == [42.5] * 6

    def test_profile_length_mismatch_rejected(self) -> None:
        with pytest.raises(ValidationError, match="grid_import_limit_profile_kw"):
            _base_inputs(horizon=6, grid_import_limit_profile_kw=[10.0] * 5)
        with pytest.raises(ValidationError, match="grid_export_limit_profile_kw"):
            _base_inputs(horizon=6, grid_export_limit_profile_kw=[10.0] * 7)

    def test_negative_non_finite_and_bool_profiles_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _base_inputs(
                horizon=4, grid_import_limit_profile_kw=[10.0, -1.0, 10.0, 10.0]
            )
        with pytest.raises(ValidationError):
            _base_inputs(
                horizon=4, grid_export_limit_profile_kw=[10.0, float("nan"), 10.0, 10.0]
            )
        with pytest.raises(ValidationError):
            _base_inputs(
                horizon=4, grid_export_limit_profile_kw=[10.0, float("inf"), 10.0, 10.0]
            )
        with pytest.raises(ValidationError):
            _base_inputs(
                horizon=4,
                grid_import_limit_profile_kw=[True, 10.0, 10.0, 10.0],  # type: ignore[list-item]
            )

    def test_zero_export_hours_validation_and_resolution(self) -> None:
        # 24h hourly
        inputs = _base_inputs(
            horizon=24,
            grid_limit_kw=50.0,
            zero_export_hours=[11, 12, 13, 14],
        )
        exp_limits = inputs.effective_export_limits_kw()
        for h in range(24):
            assert exp_limits[h] == (0.0 if h in {11, 12, 13, 14} else 50.0)

        # 48h multi-day hour-of-day repetition when all indices < 24
        inputs_48 = _base_inputs(
            horizon=48,
            grid_limit_kw=50.0,
            zero_export_hours=[12, 13],
        )
        exp_48 = inputs_48.effective_export_limits_kw()
        for h in range(48):
            assert exp_48[h] == (0.0 if (h % 24) in {12, 13} else 50.0)

        # Explicit step indices >= 24 on 48h horizon
        inputs_step = _base_inputs(
            horizon=48,
            grid_limit_kw=50.0,
            zero_export_hours=[12, 30],
        )
        exp_step = inputs_step.effective_export_limits_kw()
        assert exp_step[12] == 0.0
        assert exp_step[30] == 0.0
        assert exp_step[36] == 50.0

        # 15-min MTU hour-of-day expansion
        inputs_15m = _base_inputs(
            horizon=24,
            step_minutes=15,
            grid_limit_kw=40.0,
            zero_export_hours=[12],
        )
        exp_15m = inputs_15m.effective_export_limits_kw()
        for step in range(96):
            expected = 0.0 if 48 <= step <= 51 else 40.0
            assert exp_15m[step] == expected

        # Invalid zero_export_hours
        with pytest.raises(ValidationError):
            _base_inputs(horizon=24, zero_export_hours=[-1])
        with pytest.raises(ValidationError):
            _base_inputs(horizon=24, zero_export_hours=[24])
        with pytest.raises(ValidationError):
            _base_inputs(horizon=24, zero_export_hours=[True])  # type: ignore[list-item]


class TestZeroExportAndTimeVaryingLimitsAcrossAlgorithms:
    @pytest.mark.parametrize("solver_name", ["milp", "rule_based", "mpc"])
    def test_zero_export_hours_strictly_caps_export_to_zero(
        self, solver_name: str
    ) -> None:
        # High midday PV (25 kW) vs low demand (2 kW), small battery (5 kW / 10 kWh)
        # forces curtailment + battery charging during zero-export hours [11, 12, 13, 14].
        pv = [
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            2.0,
            6.0,
            12.0,
            18.0,
            22.0,
            25.0,
            25.0,
            25.0,
            22.0,
            16.0,
            10.0,
            4.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
        ]
        demand = [3.0] * 24
        zero_hours = [11, 12, 13, 14]
        inputs = _base_inputs(
            horizon=24,
            pv=pv,
            demand=demand,
            assets=[_battery(cap_kw=5.0, cap_kwh=10.0)],
            grid_limit_kw=50.0,
            zero_export_hours=zero_hours,
        )

        if solver_name == "milp":
            sol = solve_milp(inputs)
        elif solver_name == "rule_based":
            sol = solve_rule_based(inputs)
        else:
            sol = solve_mpc(inputs, prediction_horizon=12, control_step=4)

        assert sol.status == "optimal"
        assert len(sol.dispatch) == 24
        for h in zero_hours:
            assert sol.dispatch[h].grid_export_kw <= 1e-6, (
                f"{solver_name} exported {sol.dispatch[h].grid_export_kw} kW "
                f"during zero-export hour {h}"
            )
        # Export still permitted outside zero-export hours (e.g. hour 10 has 22 kW PV)
        assert sol.kpis.grid_export_kwh > 0.0
        assert sol.kpis.grid_limit_breach_steps == 0
        assert sol.kpis.zero_export_window_steps == len(zero_hours)
        assert sol.kpis.curtailed_during_zero_export_kwh > 0.0

    @pytest.mark.parametrize("solver_name", ["milp", "rule_based", "mpc"])
    def test_grid_export_limit_profile_enforces_per_step_export_cap(
        self, solver_name: str
    ) -> None:
        pv = [0.0, 15.0, 20.0, 20.0, 15.0, 0.0, 0.0, 0.0]
        demand = [2.0] * 8
        export_cap = [50.0, 5.0, 0.0, 0.0, 3.0, 50.0, 50.0, 50.0]
        inputs = _base_inputs(
            horizon=8,
            pv=pv,
            demand=demand,
            assets=[_battery(cap_kw=4.0, cap_kwh=8.0)],
            grid_limit_kw=50.0,
            grid_export_limit_profile_kw=export_cap,
        )

        if solver_name == "milp":
            sol = solve_milp(inputs)
        elif solver_name == "rule_based":
            sol = solve_rule_based(inputs)
        else:
            sol = solve_mpc(inputs, prediction_horizon=6, control_step=2)

        assert sol.status == "optimal"
        for h, cap in enumerate(export_cap):
            assert sol.dispatch[h].grid_export_kw <= cap + 1e-4, (
                f"{solver_name} exceeded export cap at h={h}: "
                f"{sol.dispatch[h].grid_export_kw} > {cap}"
            )
        assert sol.kpis.grid_limit_breach_steps == 0
        assert sol.kpis.zero_export_window_steps == 2

    @pytest.mark.parametrize("solver_name", ["milp", "rule_based", "mpc"])
    def test_time_varying_import_limit_profile_caps_evening_congestion(
        self, solver_name: str
    ) -> None:
        # Midday PV charges the battery during hours 0..3; evening hours 4..7
        # impose a tight 10 kW DSO congestion import cap while demand is 14 kW.
        # Battery discharges 4 kW to keep grid import <= 10 kW at every step.
        pv = [8.0, 8.0, 8.0, 8.0, 0.0, 0.0, 0.0, 0.0]
        demand = [4.0, 4.0, 4.0, 4.0, 14.0, 14.0, 14.0, 14.0]
        import_cap = [30.0, 30.0, 30.0, 30.0, 10.0, 10.0, 10.0, 10.0]
        inputs = _base_inputs(
            horizon=8,
            pv=pv,
            demand=demand,
            import_prices=[0.12, 0.12, 0.12, 0.12, 0.35, 0.35, 0.35, 0.35],
            assets=[_battery(cap_kw=6.0, cap_kwh=40.0)],
            grid_limit_kw=30.0,
            grid_import_limit_profile_kw=import_cap,
        )

        if solver_name == "milp":
            sol = solve_milp(inputs)
        elif solver_name == "rule_based":
            sol = solve_rule_based(inputs)
        else:
            sol = solve_mpc(inputs, prediction_horizon=8, control_step=2)

        assert sol.status == "optimal"
        for h, cap in enumerate(import_cap):
            assert sol.dispatch[h].grid_import_kw <= cap + 1e-4, (
                f"{solver_name} exceeded import cap at h={h}: "
                f"{sol.dispatch[h].grid_import_kw} > {cap}"
            )
        assert sol.kpis.grid_limit_breach_steps == 0
        assert 0.0 < sol.kpis.max_import_utilization_pct <= 100.0 + 1e-2

    def test_milp_and_mpc_precharge_for_evening_congestion_cap(self) -> None:
        demand = [4.0, 4.0, 4.0, 4.0, 14.0, 14.0, 14.0, 14.0]
        import_cap = [30.0, 30.0, 30.0, 30.0, 10.0, 10.0, 10.0, 10.0]
        inputs = _base_inputs(
            horizon=8,
            pv=[0.0] * 8,
            demand=demand,
            import_prices=[0.12, 0.12, 0.12, 0.12, 0.35, 0.35, 0.35, 0.35],
            assets=[_battery(cap_kw=6.0, cap_kwh=40.0)],
            grid_limit_kw=30.0,
            grid_import_limit_profile_kw=import_cap,
        )
        for sol in (
            solve_milp(inputs),
            solve_mpc(inputs, prediction_horizon=8, control_step=2),
        ):
            assert sol.status == "optimal"
            assert sol.kpis.grid_limit_breach_steps == 0
            for h, cap in enumerate(import_cap):
                assert sol.dispatch[h].grid_import_kw <= cap + 1e-4

        rb = solve_rule_based(inputs)
        assert rb.kpis.grid_limit_breach_steps == 0
        for h, cap in enumerate(import_cap):
            assert rb.dispatch[h].grid_import_kw <= cap + 1e-4

    def test_compute_kpis_reports_grid_metrics(self) -> None:
        inputs = _base_inputs(
            horizon=4,
            pv=[0.0, 15.0, 15.0, 0.0],
            demand=[5.0, 2.0, 2.0, 5.0],
            grid_limit_kw=20.0,
            grid_import_limit_profile_kw=[10.0, 10.0, 10.0, 10.0],
            zero_export_hours=[1, 2],
        )
        sol = solve_milp(inputs)
        recomputed = compute_kpis(
            sol.dispatch,
            inputs.tariffs,
            inputs.pv_forecast_p50,
            import_limits_kw=inputs.effective_import_limits_kw(),
            export_limits_kw=inputs.effective_export_limits_kw(),
        )
        assert recomputed.grid_limit_breach_steps == 0
        assert recomputed.zero_export_window_steps == 2
        assert math.isclose(recomputed.max_import_utilization_pct, 50.0, abs_tol=0.1)
        assert math.isclose(
            recomputed.curtailed_during_zero_export_kwh, 26.0, abs_tol=0.1
        )
