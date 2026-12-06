"""Hardening tests for optimization KPI, confidence intervals, and counterfactuals.

Covers Issue #229 boundary validation, NaN/Inf/bool rejection, numerical stability,
zero-denominator safety, and strict JSON serialization (allow_nan=False).
"""

from __future__ import annotations

import json
import math
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest

from app.services.optimization.confidence_intervals import (
    _compute_ci,
    compute_confidence_intervals,
)
from app.services.optimization.counterfactual import (
    CounterfactualGenerator,
    generate_counterfactuals,
)
from app.services.optimization.kpi import compute_kpis
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_dispatch(
    n_hours: int = 4,
    *,
    pv_kw: float = 2.0,
    grid_import_kw: float = 1.0,
    grid_export_kw: float = 0.5,
    battery_charge_kw: float = 0.25,
    battery_discharge_kw: float = 0.0,
    battery_soc: float = 0.5,
) -> list[HourlyDispatch]:
    return [
        HourlyDispatch(
            hour=h,
            pv_kw=pv_kw,
            battery_charge_kw=battery_charge_kw,
            battery_discharge_kw=battery_discharge_kw,
            grid_import_kw=grid_import_kw,
            grid_export_kw=grid_export_kw,
            battery_soc=battery_soc,
        )
        for h in range(n_hours)
    ]


def _make_kpis(
    total_cost_eur: float = 4.8,
    grid_import_kwh: float = 24.0,
    grid_export_kwh: float = 2.0,
    self_consumption_pct: float = 80.0,
    self_sufficiency_pct: float = 50.0,
    peak_import_kw: float = 2.0,
) -> KPIs:
    return KPIs(
        total_cost_eur=total_cost_eur,
        grid_import_kwh=grid_import_kwh,
        grid_export_kwh=grid_export_kwh,
        self_consumption_pct=self_consumption_pct,
        self_sufficiency_pct=self_sufficiency_pct,
        peak_import_kw=peak_import_kw,
    )


def _make_solution(
    *,
    algorithm: str = "sac",
    total_cost_eur: float = 4.8,
    n_hours: int = 4,
    solve_time_s: float = 0.05,
    dispatch: list[HourlyDispatch] | None = None,
    kpis: KPIs | None = None,
) -> Solution:
    return Solution(
        algorithm=algorithm,
        status="optimal",
        dispatch=_make_dispatch(n_hours) if dispatch is None else dispatch,
        kpis=_make_kpis(total_cost_eur=total_cost_eur) if kpis is None else kpis,
        solve_time_s=solve_time_s,
    )


def _make_inputs(
    horizon_hours: int = 4,
    *,
    with_battery: bool = True,
    battery_kwh: float | None = 10.0,
    battery_kw: float = 5.0,
) -> ProblemInputs:
    assets: list[AssetSpec] = []
    if with_battery:
        assets.append(
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=battery_kw,
                capacity_kwh=battery_kwh,
                soc_min=0.1,
                soc_max=0.9,
                charge_efficiency=0.95,
                discharge_efficiency=0.95,
            )
        )
    return ProblemInputs(
        environment_id=1,
        horizon_hours=horizon_hours,
        pv_forecast_p50=[1.0] * horizon_hours,
        demand_forecast=[2.0] * horizon_hours,
        assets=assets,
        tariffs=TariffSchedule(
            import_prices=[0.25] * horizon_hours,
            export_prices=[0.10] * horizon_hours,
        ),
        grid_limit_kw=50.0,
    )


def _assert_positive_zero(value: float) -> None:
    assert value == 0.0
    assert math.copysign(1.0, value) == 1.0


def _assert_strict_json(payload: Any) -> None:
    dumped = json.dumps(payload, allow_nan=False)
    assert isinstance(dumped, str)


# ===========================================================================
# 1. confidence_intervals.py hardening
# ===========================================================================


class TestComputeCIHardening:
    """Boundary and numerical stability tests for _compute_ci."""

    def test_empty_values_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            _compute_ci([])

    @pytest.mark.parametrize(
        "bad_values",
        [
            [float("nan")],
            [1.0, float("nan"), 2.0],
            [float("inf")],
            [1.0, float("-inf")],
            [True],
            [1.0, False],
            [np.bool_(True)],
            ["1.0"],
            [None],
        ],
    )
    def test_rejects_non_finite_bool_and_non_numeric_values(
        self, bad_values: list[Any]
    ) -> None:
        with pytest.raises(ValueError):
            _compute_ci(bad_values)

    @pytest.mark.parametrize(
        "bad_confidence",
        [
            0.0,
            1.0,
            -0.5,
            1.5,
            float("nan"),
            float("inf"),
            float("-inf"),
            True,
            False,
            np.bool_(True),
            "0.95",
            1.0 - 1e-17,  # rounds to 1.0 in float64 -> infinite t_critical
        ],
    )
    def test_rejects_invalid_confidence(self, bad_confidence: Any) -> None:
        with pytest.raises(ValueError):
            _compute_ci([1.0, 2.0, 3.0], confidence=bad_confidence)

    def test_constant_sequence_has_exact_zero_std_and_no_drift(self) -> None:
        # 0.3 repeated triggers non-zero float64 std in naive np.std(..., ddof=1)
        ci = _compute_ci([0.3, 0.3, 0.3])
        assert ci.mean == 0.3
        assert ci.std == 0.0
        assert ci.ci_lower == ci.mean == ci.ci_upper
        assert ci.n_runs == 3
        _assert_strict_json(ci.to_dict())

    def test_extreme_constant_sequence_avoids_sum_overflow(self) -> None:
        ci = _compute_ci([1e308, 1e308, 1e308])
        assert ci.mean == 1e308
        assert ci.std == 0.0
        assert ci.ci_lower == ci.mean == ci.ci_upper
        _assert_strict_json(ci.to_dict())

    def test_negative_zero_normalized_to_positive_zero(self) -> None:
        ci_single = _compute_ci([-0.0])
        _assert_positive_zero(ci_single.mean)
        _assert_positive_zero(ci_single.std)
        _assert_positive_zero(ci_single.ci_lower)
        _assert_positive_zero(ci_single.ci_upper)

        ci_const = _compute_ci([-0.0, -0.0, -0.0])
        _assert_positive_zero(ci_const.mean)
        _assert_positive_zero(ci_const.std)
        _assert_positive_zero(ci_const.ci_lower)
        _assert_positive_zero(ci_const.ci_upper)

        ci_sym = _compute_ci([-1.0, 1.0])
        _assert_positive_zero(ci_sym.mean)
        assert ci_sym.ci_lower < ci_sym.mean < ci_sym.ci_upper

    def test_extreme_scale_non_constant_values_stay_finite(self) -> None:
        # Squaring 1e200 overflows float64 without deviation scaling
        ci = _compute_ci([1e200, -1e200])
        assert ci.mean == 0.0
        assert math.isfinite(ci.std) and ci.std > 0.0
        assert ci.ci_lower <= ci.mean <= ci.ci_upper
        _assert_strict_json(ci.to_dict())

        # Sum overflows math.fsum -> uses per-element / n fallback
        ci_large = _compute_ci([1e308, 0.9e308, 1.1e308])
        assert math.isfinite(ci_large.mean)
        assert math.isfinite(ci_large.std)
        assert ci_large.ci_lower <= ci_large.mean <= ci_large.ci_upper
        _assert_strict_json(ci_large.to_dict())

    def test_extreme_spread_ci_overflow_raises_value_error(self) -> None:
        # [-1e308, 1e308] with 95% CI has t_crit ~ 12.7 -> margin > 1.79e308
        with pytest.raises(ValueError, match="overflowed"):
            _compute_ci([-1e308, 1e308], confidence=0.95)

    def test_extreme_spread_with_narrow_confidence_scales_safely(self) -> None:
        # Triggers the non-finite diffs scaling path while margin stays finite
        ci = _compute_ci([-1.5e308, 1.5e308, -1.5e308], confidence=0.05)
        assert math.isfinite(ci.mean)
        assert math.isfinite(ci.std)
        assert ci.ci_lower <= ci.mean <= ci.ci_upper
        _assert_strict_json(ci.to_dict())

    def test_confidence_near_one_with_infinite_t_critical_raises(self) -> None:
        # 1 - 1e-16 is strictly < 1.0, but (1 + conf) / 2 rounds to 1.0
        with pytest.raises(ValueError, match="non-finite"):
            _compute_ci([1.0, 2.0, 3.0], confidence=1.0 - 1e-16)


class TestComputeConfidenceIntervalsHardening:
    """Validation and rollout integrity tests for compute_confidence_intervals."""

    @pytest.mark.parametrize("bad_n_runs", [0, -1, True, False, 1.5, "3"])
    def test_invalid_n_runs_raises_value_error(self, bad_n_runs: Any) -> None:
        inputs = _make_inputs()
        with pytest.raises(ValueError, match="n_runs"):
            compute_confidence_intervals(
                inputs, algorithm_name="sac", n_runs=bad_n_runs
            )

    @pytest.mark.parametrize(
        "bad_seeds",
        [
            [True],
            [False],
            [-1],
            [2**32],
            [1.5],
            ["0"],
            [np.bool_(False)],
        ],
    )
    def test_invalid_seed_values_raise_value_error(self, bad_seeds: list[Any]) -> None:
        inputs = _make_inputs()
        with pytest.raises(ValueError, match="seeds"):
            compute_confidence_intervals(
                inputs, algorithm_name="sac", n_runs=1, seeds=bad_seeds
            )

    def test_valid_boundary_seeds_and_sac_json_serializable(self) -> None:
        inputs = _make_inputs(horizon_hours=3)
        rollouts = [
            _make_solution(
                algorithm="sac", total_cost_eur=10.0, n_hours=3, solve_time_s=0.1
            ),
            _make_solution(
                algorithm="sac", total_cost_eur=12.0, n_hours=3, solve_time_s=0.2
            ),
        ]

        with patch(
            "app.services.optimization.algorithms.sac_dispatch.solve_sac",
            side_effect=rollouts,
        ):
            result = compute_confidence_intervals(
                inputs,
                algorithm_name="sac",
                n_runs=2,
                seeds=[0, 2**32 - 1],
            )

        assert result.seeds == [0, 2**32 - 1]
        assert len(result.hourly_bands) == 3
        assert result.kpis_with_confidence.total_cost_eur.mean == pytest.approx(11.0)
        assert result.metadata["cost_coefficient_of_variation"] > 0.0
        _assert_strict_json(result.to_dict())

    def test_ppo_default_seeds_and_zero_cost_cv(self) -> None:
        inputs = _make_inputs(horizon_hours=2)
        rollouts = [
            _make_solution(
                algorithm="ppo", total_cost_eur=0.0, n_hours=2, solve_time_s=0.1
            ),
            _make_solution(
                algorithm="ppo", total_cost_eur=0.0, n_hours=2, solve_time_s=0.1
            ),
            _make_solution(
                algorithm="ppo", total_cost_eur=0.0, n_hours=2, solve_time_s=0.1
            ),
        ]

        with patch(
            "app.services.optimization.algorithms.ppo_dispatch.solve_ppo",
            side_effect=rollouts,
        ):
            result = compute_confidence_intervals(
                inputs, algorithm_name="ppo", n_runs=3
            )

        assert result.seeds == [0, 1, 2]
        assert result.metadata["cost_coefficient_of_variation"] == 0.0
        assert result.metadata["cost_variance_eur2"] == 0.0
        _assert_strict_json(result.to_dict())

    def test_empty_rollout_dispatch_raises_value_error(self) -> None:
        inputs = _make_inputs(horizon_hours=2)
        empty_sol = _make_solution(algorithm="sac", n_hours=0, dispatch=[])

        with (
            patch(
                "app.services.optimization.algorithms.sac_dispatch.solve_sac",
                return_value=empty_sol,
            ),
            pytest.raises(ValueError, match="must not be empty"),
        ):
            compute_confidence_intervals(inputs, algorithm_name="sac", n_runs=1)

    def test_mismatched_rollout_horizons_raises_value_error_not_index_error(
        self,
    ) -> None:
        inputs = _make_inputs(horizon_hours=4)
        rollouts = [
            _make_solution(algorithm="sac", n_hours=4),
            _make_solution(algorithm="sac", n_hours=2),
        ]

        with (
            patch(
                "app.services.optimization.algorithms.sac_dispatch.solve_sac",
                side_effect=rollouts,
            ),
            pytest.raises(ValueError, match="dispatch length"),
        ):
            compute_confidence_intervals(inputs, algorithm_name="sac", n_runs=2)

    def test_non_finite_solver_kpi_raises_value_error(self) -> None:
        inputs = _make_inputs(horizon_hours=2)
        bad_kpi = KPIs.model_construct(
            total_cost_eur=float("nan"),
            grid_import_kwh=1.0,
            grid_export_kwh=0.0,
            self_consumption_pct=100.0,
            self_sufficiency_pct=50.0,
            peak_import_kw=1.0,
        )
        bad_sol = Solution.model_construct(
            algorithm="sac",
            status="optimal",
            dispatch=_make_dispatch(2),
            kpis=bad_kpi,
            solve_time_s=0.1,
            metadata={},
            confidence_intervals=None,
        )

        with (
            patch(
                "app.services.optimization.algorithms.sac_dispatch.solve_sac",
                return_value=bad_sol,
            ),
            pytest.raises(ValueError, match="finite"),
        ):
            compute_confidence_intervals(inputs, algorithm_name="sac", n_runs=1)

    def test_cost_variance_overflow_raises_value_error(self) -> None:
        inputs = _make_inputs(horizon_hours=1)
        rollouts = [
            _make_solution(algorithm="sac", total_cost_eur=1e200, n_hours=1),
            _make_solution(algorithm="sac", total_cost_eur=-1e200, n_hours=1),
        ]

        with (
            patch(
                "app.services.optimization.algorithms.sac_dispatch.solve_sac",
                side_effect=rollouts,
            ),
            pytest.raises(ValueError, match="cost_variance_eur2"),
        ):
            compute_confidence_intervals(inputs, algorithm_name="sac", n_runs=2)


# ===========================================================================
# 2. kpi.py hardening
# ===========================================================================


class TestComputeKpisHardening:
    """Validation, precision, and -0.0 normalization tests for compute_kpis."""

    @pytest.mark.parametrize(
        "bad_val",
        [float("nan"), float("inf"), float("-inf"), True, False, "1.0"],
    )
    def test_rejects_bad_dispatch_fields(self, bad_val: Any) -> None:
        tariffs = TariffSchedule(import_prices=[0.25], export_prices=[0.10])
        pv_forecast = [1.0]

        for field in ("grid_import_kw", "grid_export_kw", "pv_kw"):
            kwargs: dict[str, Any] = {
                "hour": 0,
                "pv_kw": 1.0,
                "battery_charge_kw": 0.0,
                "battery_discharge_kw": 0.0,
                "grid_import_kw": 1.0,
                "grid_export_kw": 0.0,
                "battery_soc": 0.5,
            }
            kwargs[field] = bad_val
            disp = [HourlyDispatch.model_construct(**kwargs)]
            with pytest.raises(ValueError):
                compute_kpis(disp, tariffs, pv_forecast)

    @pytest.mark.parametrize(
        "bad_val",
        [float("nan"), float("inf"), float("-inf"), True, False, "0.25"],
    )
    def test_rejects_bad_tariffs_and_pv_forecast(self, bad_val: Any) -> None:
        dispatch = _make_dispatch(1)

        with pytest.raises(ValueError):
            compute_kpis(
                dispatch,
                TariffSchedule.model_construct(
                    import_prices=[bad_val], export_prices=[0.10], step_minutes=60
                ),
                [1.0],
            )

        with pytest.raises(ValueError):
            compute_kpis(
                dispatch,
                TariffSchedule.model_construct(
                    import_prices=[0.25], export_prices=[bad_val], step_minutes=60
                ),
                [1.0],
            )

        with pytest.raises(ValueError):
            compute_kpis(
                dispatch,
                TariffSchedule(import_prices=[0.25], export_prices=[0.10]),
                [bad_val],
            )

    def test_8760h_fsum_zero_drift_and_catastrophic_cancellation(self) -> None:
        # 8,760 hours of 0.1 kWh: naive sum([0.1]*8760) drifts; math.fsum is exact
        dispatch = _make_dispatch(
            8760,
            pv_kw=0.1,
            grid_import_kw=0.1,
            grid_export_kw=0.0,
            battery_charge_kw=0.0,
        )
        tariffs = TariffSchedule(
            import_prices=[0.1] * 8760,
            export_prices=[0.05] * 8760,
        )
        pv_forecast = [0.1] * 8760

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)
        assert kpis.grid_import_kwh == 876.0
        assert kpis.total_cost_eur == 87.6
        assert kpis.self_consumption_pct == 100.0
        assert kpis.self_sufficiency_pct == 50.0
        _assert_strict_json(kpis.model_dump())

        # Catastrophic cancellation: large balanced cost at hour 0 + tiny costs
        cancel_dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1e12,
                grid_export_kw=1e12,
                battery_soc=0.5,
            ),
            *[
                HourlyDispatch(
                    hour=h,
                    pv_kw=0.0,
                    battery_charge_kw=0.0,
                    battery_discharge_kw=0.0,
                    grid_import_kw=0.0001,
                    grid_export_kw=0.0,
                    battery_soc=0.5,
                )
                for h in range(1, 8760)
            ],
        ]
        cancel_tariffs = TariffSchedule(
            import_prices=[1.0] * 8760,
            export_prices=[1.0] * 8760,
        )
        cancel_kpis = compute_kpis(cancel_dispatch, cancel_tariffs, [0.0] * 8760)
        assert cancel_kpis.total_cost_eur == 0.8759

    def test_negative_zero_normalized_to_positive_zero(self) -> None:
        # Tiny export revenue rounds to -0.0 without normalization
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=1e-6,
                battery_soc=0.5,
            )
        ]
        tariffs = TariffSchedule(import_prices=[-0.25], export_prices=[0.01])
        kpis = compute_kpis(dispatch, tariffs, [0.0])

        _assert_positive_zero(kpis.total_cost_eur)
        _assert_positive_zero(kpis.grid_import_kwh)
        _assert_positive_zero(kpis.grid_export_kwh)
        _assert_positive_zero(kpis.peak_import_kw)

    def test_empty_dispatch_returns_clean_defaults(self) -> None:
        tariffs = TariffSchedule(import_prices=[0.25], export_prices=[0.10])
        kpis = compute_kpis([], tariffs, [1.0])
        assert kpis.total_cost_eur == 0.0
        assert kpis.grid_import_kwh == 0.0
        assert kpis.grid_export_kwh == 0.0
        assert kpis.self_consumption_pct == 100.0
        assert kpis.self_sufficiency_pct == 100.0
        assert kpis.peak_import_kw == 0.0

    def test_overflow_conditions_raise_value_error(self) -> None:
        # Cost multiplication overflow
        disp_mul = [
            HourlyDispatch(
                hour=0,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1e308,
                grid_export_kw=0.0,
                battery_soc=0.5,
            )
        ]
        with pytest.raises(ValueError, match="overflowed"):
            compute_kpis(
                disp_mul,
                TariffSchedule(import_prices=[10.0], export_prices=[0.0]),
                [0.0],
            )

        # fsum overflow across hours
        disp_sum = [
            HourlyDispatch(
                hour=h,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1e308,
                grid_export_kw=0.0,
                battery_soc=0.5,
            )
            for h in range(2)
        ]
        with pytest.raises(ValueError, match="overflowed"):
            compute_kpis(
                disp_sum,
                TariffSchedule(import_prices=[0.0, 0.0], export_prices=[0.0, 0.0]),
                [0.0, 0.0],
            )

        # demand_served = total_import_kwh + total_pv_generated overflow
        with pytest.raises(ValueError, match="demand_served"):
            compute_kpis(
                disp_mul,
                TariffSchedule(import_prices=[0.0], export_prices=[0.0]),
                [1e308],
            )


# ===========================================================================
# 3. counterfactual.py hardening
# ===========================================================================


class TestCounterfactualHardening:
    """NaN/Inf/bool bypass regressions and zero-denominator guards."""

    @staticmethod
    def _mock_solver(total_cost: float = 4.0) -> Any:
        def _solve(inputs: ProblemInputs) -> Solution:
            return _make_solution(
                total_cost_eur=total_cost, n_hours=len(inputs.demand_forecast)
            )

        return _solve

    @staticmethod
    def _assert_result_json_safe(result: dict[str, Any]) -> None:
        serializable = {
            k: v
            for k, v in result.items()
            if k not in {"base_solution", "counterfactual_solution"}
        }
        _assert_strict_json(serializable)

    @pytest.mark.parametrize(
        "bad_cap",
        [0.0, -5.0, float("nan"), float("inf"), float("-inf"), True, False, "15"],
    )
    def test_battery_capacity_rejects_nan_inf_bool_and_non_positive(
        self, bad_cap: Any
    ) -> None:
        gen = CounterfactualGenerator(_make_inputs(), _make_solution())
        with pytest.raises(ValueError):
            gen.generate_battery_capacity_variant(bad_cap, self._mock_solver())

    def test_battery_capacity_without_battery_raises_value_error(self) -> None:
        gen = CounterfactualGenerator(
            _make_inputs(with_battery=False), _make_solution()
        )
        with pytest.raises(ValueError, match="No battery found"):
            gen.generate_battery_capacity_variant(15.0, self._mock_solver())

    @pytest.mark.parametrize("old_kwh", [None, 0.0])
    def test_battery_capacity_defaults_to_half_c_rate_when_base_kwh_missing(
        self, old_kwh: float | None
    ) -> None:
        gen = CounterfactualGenerator(
            _make_inputs(battery_kwh=old_kwh), _make_solution()
        )
        res = gen.generate_battery_capacity_variant(20.0, self._mock_solver())
        assert res["metadata"]["new_power_kw"] == 10.0
        assert res["metadata"]["capacity_ratio"] == 1.0
        self._assert_result_json_safe(res)

    def test_battery_capacity_scaled_power_overflow_raises(self) -> None:
        inputs = _make_inputs(battery_kwh=1e-20, battery_kw=1e300)
        gen = CounterfactualGenerator(inputs, _make_solution())
        with pytest.raises(ValueError, match="overflowed"):
            gen.generate_battery_capacity_variant(1e10, self._mock_solver())

    @pytest.mark.parametrize(
        "bad_scale",
        [-0.01, float("nan"), float("inf"), float("-inf"), True, False, "1.5"],
    )
    def test_pv_capacity_rejects_nan_inf_bool_and_negative(
        self, bad_scale: Any
    ) -> None:
        gen = CounterfactualGenerator(_make_inputs(), _make_solution())
        with pytest.raises(ValueError):
            gen.generate_pv_capacity_variant(bad_scale, self._mock_solver())

    def test_pv_capacity_zero_scale_allowed_and_positive_zero(self) -> None:
        gen = CounterfactualGenerator(_make_inputs(), _make_solution())
        res = gen.generate_pv_capacity_variant(0.0, self._mock_solver())
        _assert_positive_zero(res["counterfactual_value"])
        self._assert_result_json_safe(res)

    def test_pv_capacity_rejects_non_finite_or_overflowing_forecast(self) -> None:
        bad_inputs = _make_inputs(horizon_hours=2)
        nan_inputs = bad_inputs.model_copy(
            update={"pv_forecast_p50": [1.0, float("nan")]}
        )
        gen_nan = CounterfactualGenerator(nan_inputs, _make_solution(n_hours=2))
        with pytest.raises(ValueError, match="finite"):
            gen_nan.generate_pv_capacity_variant(1.5, self._mock_solver())

        huge_inputs = bad_inputs.model_copy(update={"pv_forecast_p50": [1e308, 1.0]})
        gen_huge = CounterfactualGenerator(huge_inputs, _make_solution(n_hours=2))
        with pytest.raises(ValueError, match="overflowed"):
            gen_huge.generate_pv_capacity_variant(2.0, self._mock_solver())

    @pytest.mark.parametrize(
        "bad_shift",
        [True, False, float("nan"), float("inf"), float("-inf"), 1.5, "3"],
    )
    def test_ev_shift_rejects_bool_float_nan_inf(self, bad_shift: Any) -> None:
        gen = CounterfactualGenerator(_make_inputs(horizon_hours=4), _make_solution())
        with pytest.raises(ValueError, match="shift_hours"):
            gen.generate_ev_charging_shift_variant(
                bad_shift, [0.0, 1.0, 0.0, 0.0], self._mock_solver()
            )

    def test_ev_shift_validates_profile_length_emptiness_and_finiteness(self) -> None:
        gen = CounterfactualGenerator(_make_inputs(horizon_hours=4), _make_solution())

        with pytest.raises(ValueError, match="length"):
            gen.generate_ev_charging_shift_variant(1, [0.0, 1.0], self._mock_solver())

        for bad_elem in (float("nan"), float("inf"), True):
            with pytest.raises(ValueError):
                gen.generate_ev_charging_shift_variant(
                    1, [bad_elem, 0.0, 0.0, 0.0], self._mock_solver()
                )

        empty_inputs = ProblemInputs.model_construct(
            environment_id=1,
            horizon_hours=1,
            step_minutes=60,
            pv_forecast_p50=[],
            demand_forecast=[],
            assets=[],
            tariffs=TariffSchedule(import_prices=[], export_prices=[]),
            grid_limit_kw=50.0,
        )
        gen_empty = CounterfactualGenerator(empty_inputs, _make_solution(n_hours=1))
        with pytest.raises(ValueError, match="empty"):
            gen_empty.generate_ev_charging_shift_variant(1, [], self._mock_solver())

        # Overflow in counterfactual demand calculation
        huge_demand = _make_inputs(horizon_hours=2).model_copy(
            update={"demand_forecast": [1e308, 1.0]}
        )
        gen_overflow = CounterfactualGenerator(huge_demand, _make_solution(n_hours=2))
        with pytest.raises(ValueError, match="overflowed"):
            gen_overflow.generate_ev_charging_shift_variant(
                1, [-1e308, 0.0], self._mock_solver()
            )

    @pytest.mark.parametrize(
        "bad_mult",
        [0.0, -1.0, float("nan"), float("inf"), float("-inf"), True, False, "1.2"],
    )
    def test_price_threshold_rejects_nan_inf_bool_and_non_positive(
        self, bad_mult: Any
    ) -> None:
        gen = CounterfactualGenerator(_make_inputs(), _make_solution())
        with pytest.raises(ValueError):
            gen.generate_price_threshold_variant(bad_mult, self._mock_solver())

    def test_price_threshold_handles_empty_tariffs_and_rejects_overflow(self) -> None:
        empty_tariff_inputs = _make_inputs(horizon_hours=2).model_copy(
            update={"tariffs": TariffSchedule(import_prices=[], export_prices=[])}
        )
        gen_empty = CounterfactualGenerator(
            empty_tariff_inputs, _make_solution(n_hours=2)
        )
        res = gen_empty.generate_price_threshold_variant(1.2, self._mock_solver())
        assert res["metadata"]["base_avg_import_price"] == 0.0
        assert res["metadata"]["counterfactual_avg_import_price"] == 0.0
        self._assert_result_json_safe(res)

        huge_imp = _make_inputs(horizon_hours=2).model_copy(
            update={
                "tariffs": TariffSchedule(
                    import_prices=[1e308, 0.1], export_prices=[0.1, 0.1]
                )
            }
        )
        with pytest.raises(ValueError, match="overflowed"):
            CounterfactualGenerator(
                huge_imp, _make_solution(n_hours=2)
            ).generate_price_threshold_variant(2.0, self._mock_solver())

        huge_exp = _make_inputs(horizon_hours=2).model_copy(
            update={
                "tariffs": TariffSchedule(
                    import_prices=[0.1, 0.1], export_prices=[1e308, 0.1]
                )
            }
        )
        with pytest.raises(ValueError, match="overflowed"):
            CounterfactualGenerator(
                huge_exp, _make_solution(n_hours=2)
            ).generate_price_threshold_variant(2.0, self._mock_solver())

    @pytest.mark.parametrize("base_cost", [0.0, -0.0, 0.005, -0.005])
    def test_zero_and_near_zero_base_cost_deltas_stay_finite(
        self, base_cost: float
    ) -> None:
        base_sol = _make_solution(total_cost_eur=base_cost)
        gen = CounterfactualGenerator(_make_inputs(), base_sol)

        res = gen.generate_battery_capacity_variant(
            15.0, self._mock_solver(total_cost=2.5)
        )
        assert res["deltas"]["cost_eur"] == pytest.approx(2.5 - base_cost)
        _assert_positive_zero(res["deltas"]["cost_pct"])
        self._assert_result_json_safe(res)

        # Identical costs yield positive zero (never -0.0)
        res_same = gen.generate_pv_capacity_variant(
            1.0, self._mock_solver(total_cost=base_cost)
        )
        _assert_positive_zero(res_same["deltas"]["cost_eur"])
        _assert_positive_zero(res_same["deltas"]["cost_pct"])
        self._assert_result_json_safe(res_same)

    def test_non_finite_solver_output_or_cost_delta_overflow_raises(self) -> None:
        inputs = _make_inputs()
        gen = CounterfactualGenerator(inputs, _make_solution(total_cost_eur=0.02))

        def nan_solver(_: ProblemInputs) -> Solution:
            bad_kpi = KPIs.model_construct(
                total_cost_eur=float("nan"),
                grid_import_kwh=1.0,
                grid_export_kwh=0.0,
                self_consumption_pct=100.0,
                self_sufficiency_pct=50.0,
                peak_import_kw=1.0,
            )
            return Solution.model_construct(
                algorithm="test",
                status="optimal",
                dispatch=_make_dispatch(),
                kpis=bad_kpi,
                solve_time_s=0.01,
                metadata={},
                confidence_intervals=None,
            )

        with pytest.raises(ValueError, match="finite"):
            gen.generate_battery_capacity_variant(15.0, nan_solver)

        # cost_pct overflow: (1e308 - 0.02) / 0.02 * 100 -> inf
        with pytest.raises(ValueError, match="overflowed"):
            gen.generate_price_threshold_variant(
                1.5, self._mock_solver(total_cost=1e308)
            )

        # cost_eur delta overflow: 1e308 - (-1e308) -> inf
        gen_neg_huge = CounterfactualGenerator(
            inputs, _make_solution(total_cost_eur=-1e308)
        )
        with pytest.raises(ValueError, match="overflowed"):
            gen_neg_huge.generate_price_threshold_variant(
                1.5, self._mock_solver(total_cost=1e308)
            )

    def test_batch_generate_counterfactuals_skips_nan_inf_bool_variants(self) -> None:
        inputs = _make_inputs(horizon_hours=4)
        base_sol = _make_solution(total_cost_eur=0.0, n_hours=4)
        ev_profile = [0.0, 1.0, 1.0, 0.0]

        variants: list[dict[str, Any]] = [
            {"parameter": "battery_capacity", "value": float("nan")},
            {"parameter": "battery_capacity", "value": float("inf")},
            {"parameter": "battery_capacity", "value": True},
            {"parameter": "pv_capacity", "value": float("nan")},
            {"parameter": "pv_capacity", "value": False},
            {"parameter": "price_threshold", "value": float("inf")},
            {
                "parameter": "ev_charging_shift",
                "value": True,
                "ev_load_profile": ev_profile,
            },
            {
                "parameter": "ev_charging_shift",
                "value": 1.5,
                "ev_load_profile": ev_profile,
            },
            {
                "parameter": "ev_charging_shift",
                "value": float("nan"),
                "ev_load_profile": ev_profile,
            },
            {
                "parameter": "ev_charging_shift",
                "value": "3",
                "ev_load_profile": ev_profile,
            },
            {
                "parameter": "ev_charging_shift",
                "value": 2.0,
                "ev_load_profile": ev_profile,
            },
            {"parameter": "battery_capacity", "value": 15.0},
        ]

        results = generate_counterfactuals(
            inputs, base_sol, variants, self._mock_solver(total_cost=3.0)
        )
        assert len(results) == 2
        assert results[0]["parameter"] == "ev_charging_shift"
        assert results[0]["counterfactual_value"] == 2
        assert results[1]["parameter"] == "battery_capacity"
        for res in results:
            self._assert_result_json_safe(res)
