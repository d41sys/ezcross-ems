"""Pydantic v2 request and response schemas for conformal calibration & UQ APIs."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

ReconciliationMethod = Literal[
    "bu",
    "td_ahp",
    "td_pha",
    "ols",
    "wls_structural",
    "wls_variance",
    "mint_sample",
    "mint_shrink",
]


def _validate_non_negative_list(values: list[float], field_name: str) -> None:
    for idx, val in enumerate(values):
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(
                f"{field_name}[{idx}] must be finite and >= 0.0, got {val!r}"
            )


def _series_matrix_shape(
    data: dict[str, list[float]] | list[list[float]],
    field_name: str,
) -> tuple[int, int]:
    """Return ``(n_rows, n_series)`` and verify finite bounded values."""
    if isinstance(data, dict):
        if not data:
            raise ValueError(f"{field_name} mapping must not be empty")
        n_series = len(data)
        lengths: set[int] = set()
        for key, col in data.items():
            if not col:
                raise ValueError(f"{field_name}[{key!r}] must not be empty")
            for idx, v in enumerate(col):
                if not math.isfinite(v):
                    raise ValueError(f"{field_name}[{key!r}][{idx}] must be finite")
            lengths.add(len(col))
        if len(lengths) != 1:
            raise ValueError(f"All series in {field_name} must have identical lengths")
        n_rows = next(iter(lengths))
        return n_rows, n_series

    if not data:
        raise ValueError(f"{field_name} matrix must not be empty")
    n_rows = len(data)
    widths: set[int] = set()
    for r_idx, row in enumerate(data):
        if not row:
            raise ValueError(f"{field_name}[{r_idx}] must not be empty")
        for c_idx, v in enumerate(row):
            if not math.isfinite(v):
                raise ValueError(f"{field_name}[{r_idx}][{c_idx}] must be finite")
        widths.add(len(row))
    if len(widths) != 1:
        raise ValueError(f"All rows in {field_name} must have identical widths")
    return n_rows, next(iter(widths))


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class LoadPvAciRequest(BaseModel):
    """Request payload for online ACI / EnbPI conformal calibration."""

    model_config = STRICT_SCHEMA_CONFIG

    series_kind: Literal["pv", "load"] = "pv"
    experiment_id: int | None = Field(default=None, ge=1)
    actual_kw: list[float] | None = Field(default=None, min_length=24, max_length=720)
    point_forecast_kw: list[float] | None = Field(
        default=None, min_length=24, max_length=720
    )
    clear_sky_kw: list[float] | None = Field(
        default=None, min_length=24, max_length=720
    )
    alpha: float = Field(default=0.10, gt=0.01, lt=0.5)
    calibration_window: int = Field(default=48, ge=12, le=600)
    enbpi_window: int = Field(default=24, ge=8, le=360)
    gamma_base: float = Field(default=0.05, gt=0.0, le=0.5)
    gamma_drift_boost: float = Field(default=0.15, ge=0.0, le=0.5)
    imbalance_price_eur_per_kwh: float = Field(default=0.18, ge=0.0, le=100.0)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)

    @model_validator(mode="after")
    def _validate_series_and_windows(self) -> LoadPvAciRequest:
        if self.experiment_id is None:
            if self.actual_kw is None or self.point_forecast_kw is None:
                raise ValueError(
                    "Provide both actual_kw and point_forecast_kw, or supply experiment_id"
                )
        elif (self.actual_kw is None) != (self.point_forecast_kw is None):
            raise ValueError(
                "actual_kw and point_forecast_kw must either both be provided or both omitted when hydrating from experiment_id"
            )

        if self.actual_kw is not None and self.point_forecast_kw is not None:
            _validate_non_negative_list(self.actual_kw, "actual_kw")
            _validate_non_negative_list(self.point_forecast_kw, "point_forecast_kw")
            if len(self.actual_kw) != len(self.point_forecast_kw):
                raise ValueError(
                    "actual_kw and point_forecast_kw must have equal length"
                )
            if self.calibration_window >= len(self.actual_kw):
                raise ValueError(
                    "calibration_window must be strictly less than series length"
                )
            if self.clear_sky_kw is not None:
                _validate_non_negative_list(self.clear_sky_kw, "clear_sky_kw")
                if len(self.clear_sky_kw) != len(self.actual_kw):
                    raise ValueError(
                        "clear_sky_kw must have the same length as actual_kw"
                    )
        elif self.clear_sky_kw is not None:
            _validate_non_negative_list(self.clear_sky_kw, "clear_sky_kw")

        return self


class RegimeShiftBacktestRequest(LoadPvAciRequest):
    """Request payload for deterministic variance/bias regime-shift stress backtest."""

    model_config = STRICT_SCHEMA_CONFIG

    shift_step: int | None = Field(default=None, ge=13, le=712)
    variance_multiplier: float = Field(default=2.5, ge=0.5, le=10.0)
    bias_shift_kw: float = Field(default=0.0, ge=-10000.0, le=10000.0)
    recovery_tolerance: float = Field(default=0.05, gt=0.0, le=0.25)
    recovery_window: int = Field(default=12, ge=4, le=48)

    @model_validator(mode="after")
    def _validate_shift_step(self) -> RegimeShiftBacktestRequest:
        if self.actual_kw is not None:
            n_steps = len(self.actual_kw)
            if n_steps - self.calibration_window < 10:
                raise ValueError(
                    "Regime-shift backtest requires at least 10 steps after calibration_window"
                )
            if self.shift_step is not None and not (
                self.calibration_window < self.shift_step < n_steps - 8
            ):
                raise ValueError(
                    f"shift_step must satisfy calibration_window ({self.calibration_window}) "
                    f"< shift_step < len(actual_kw) - 8 ({n_steps - 8})"
                )
        elif self.shift_step is not None and self.shift_step <= self.calibration_window:
            raise ValueError(
                "shift_step must be strictly greater than calibration_window"
            )
        return self


class HierarchySpec(BaseModel):
    """Cross-sectional hierarchy specification (exactly one representation)."""

    model_config = STRICT_SCHEMA_CONFIG

    children: dict[str, list[str]] | None = None
    edges: list[tuple[str, str]] | None = None
    groups: dict[str, dict[str, str]] | None = None

    @model_validator(mode="after")
    def _validate_single_spec(self) -> HierarchySpec:
        provided = (
            (1 if self.children is not None else 0)
            + (1 if self.edges is not None else 0)
            + (1 if self.groups is not None else 0)
        )
        if provided != 1:
            raise ValueError(
                "hierarchy must provide exactly one of 'children', 'edges', or 'groups'"
            )
        return self


class HierarchicalReconciliationRequest(BaseModel):
    """Request payload for coherent hierarchical forecast reconciliation."""

    model_config = STRICT_SCHEMA_CONFIG

    hierarchy: HierarchySpec | None = None
    summing_matrix: list[list[float]] | None = None
    series_names: list[str] | None = None
    method: ReconciliationMethod = "mint_shrink"
    base_forecasts: dict[str, list[float]] | list[list[float]]
    residuals: dict[str, list[float]] | list[list[float]] | None = None
    base_covariance: list[list[float]] | None = None
    historical_actuals: dict[str, list[float]] | list[list[float]] | None = None
    historical_bottom_actuals: dict[str, list[float]] | list[list[float]] | None = None
    actuals: dict[str, list[float]] | list[list[float]] | None = None
    non_negative: bool = True
    clip_intervals_non_negative: bool = True
    confidence_levels: list[float] | None = None
    quantiles: list[float] | None = None
    center_residuals: bool = False
    include_matrices: bool = False

    @model_validator(mode="after")
    def _validate_hierarchy_and_bounds(self) -> HierarchicalReconciliationRequest:
        spec_count = (1 if self.hierarchy is not None else 0) + (
            1 if self.summing_matrix is not None else 0
        )
        if spec_count != 1:
            raise ValueError("Provide exactly one of 'hierarchy' or 'summing_matrix'")

        n_horizons, n_series = _series_matrix_shape(
            self.base_forecasts, "base_forecasts"
        )
        if not (1 <= n_horizons <= 168):
            raise ValueError(
                f"base_forecasts horizon length must be in [1, 168], got {n_horizons}"
            )
        if not (2 <= n_series <= 64):
            raise ValueError(
                f"base_forecasts series count must be in [2, 64], got {n_series}"
            )

        if self.residuals is not None:
            res_rows, res_series = _series_matrix_shape(self.residuals, "residuals")
            if res_rows < 2 or res_rows > 720:
                raise ValueError(
                    f"residuals must have between 2 and 720 rows, got {res_rows}"
                )
            if res_series != n_series:
                raise ValueError(
                    f"residuals series count ({res_series}) must match base_forecasts ({n_series})"
                )

        if self.actuals is not None:
            act_rows, act_series = _series_matrix_shape(self.actuals, "actuals")
            if act_rows != n_horizons or act_series != n_series:
                raise ValueError(
                    f"actuals shape ({act_rows}, {act_series}) must match base_forecasts ({n_horizons}, {n_series})"
                )

        if self.confidence_levels is not None:
            if not self.confidence_levels:
                raise ValueError("confidence_levels must not be empty")
            for idx, lvl in enumerate(self.confidence_levels):
                if not math.isfinite(lvl) or not (0.0 < lvl < 1.0):
                    raise ValueError(
                        f"confidence_levels[{idx}] must be strictly in (0, 1)"
                    )

        if self.quantiles is not None:
            if not self.quantiles:
                raise ValueError("quantiles must not be empty")
            for idx, q in enumerate(self.quantiles):
                if not math.isfinite(q) or not (0.0 < q < 1.0):
                    raise ValueError(f"quantiles[{idx}] must be strictly in (0, 1)")

        if (self.confidence_levels is not None or self.quantiles is not None) and (
            self.residuals is None and self.base_covariance is None
        ):
            raise ValueError(
                "confidence_levels and quantiles require 'residuals' (T >= 2) or 'base_covariance'"
            )

        return self


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class HydratedExperimentMeta(BaseModel):
    id: int
    name: str
    rows_extracted: int
    total_rows: int


class ResidualDriftSummary(BaseModel):
    psi: float
    verdict: str
    reference_count: int
    current_count: int


class StrategyMetricsOut(BaseModel):
    picp: float | None
    nominal_coverage: float
    ace: float | None
    abs_ace: float
    winkler_score: float | None
    mean_width_kw: float | None
    pinaw: float | None
    mean_pinball_loss: float | None
    crps: float | None
    quantile_crossings_count: int
    inverted_interval_count: int
    n_samples: int
    miss_count: int
    max_miss_streak: int
    conservative_reserve_headroom_kw: float
    imbalance_exposure_eur: float
    mean_alpha_t: float
    drift_boost_steps: int


class StrategySeriesOut(BaseModel):
    lower_kw: list[float]
    point_kw: list[float]
    upper_kw: list[float]
    width_kw: list[float]
    covered: list[bool]
    alpha_t: list[float]
    rolling_picp: list[float]
    psi_trace: list[float]
    drift_verdict_trace: list[str]


class StrategyResultOut(BaseModel):
    strategy: str
    metrics: StrategyMetricsOut
    series: StrategySeriesOut


class BaselineDeltasOut(BaseModel):
    abs_ace_reduction: float
    winkler_reduction: float
    winkler_reduction_pct: float
    pinaw_delta: float | None
    max_miss_streak_reduction: int
    conservative_reserve_headroom_kw_delta: float
    imbalance_exposure_eur_delta: float
    imbalance_exposure_saved_eur: float


class PhysicsAuditOut(BaseModel):
    nighttime_steps_count: int
    nighttime_zero_collapse_ok: bool
    clear_sky_ceiling_ok: bool
    non_negative_ok: bool
    quantile_crossings_count: int


class LoadPvAciResponse(BaseModel):
    series_kind: Literal["pv", "load"]
    alpha: float
    nominal_coverage: float
    n_total_steps: int
    calibration_window: int
    enbpi_window: int
    evaluation_steps: int
    evaluation_indices: list[int]
    actual_kw: list[float]
    clear_sky_kw: list[float] | None
    strategies: dict[str, StrategyResultOut]
    deltas: BaselineDeltasOut
    deltas_by_strategy: dict[str, BaselineDeltasOut]
    physics_audit: PhysicsAuditOut
    residual_drift_summary: ResidualDriftSummary
    hydrated_from_experiment: HydratedExperimentMeta | None = None


class ShiftConfigOut(BaseModel):
    shift_step: int
    shift_eval_offset: int
    variance_multiplier: float
    bias_shift_kw: float
    recovery_tolerance: float
    recovery_window: int
    post_shift_steps: int


class PostShiftStrategyMetricsOut(BaseModel):
    post_shift_picp: float | None
    post_shift_ace: float | None
    post_shift_abs_ace: float
    post_shift_winkler: float | None
    post_shift_mean_width_kw: float | None
    post_shift_pinaw: float | None
    post_shift_imbalance_exposure_eur: float
    recovery_latency_steps: int | None
    post_shift_steps: int


class PostShiftDeltasOut(BaseModel):
    post_shift_abs_ace_reduction: float
    post_shift_winkler_reduction: float
    post_shift_winkler_reduction_pct: float
    post_shift_imbalance_saved_eur: float
    candidate_recovery_latency_steps: int | None
    baseline_recovery_latency_steps: int | None


class RegimeShiftBacktestResponse(LoadPvAciResponse):
    shift_config: ShiftConfigOut
    post_shift: dict[str, PostShiftStrategyMetricsOut]
    post_shift_deltas: PostShiftDeltasOut
    post_shift_deltas_by_strategy: dict[str, PostShiftDeltasOut]


class CoherenceDiagnosticsOut(BaseModel):
    base_max_incoherence: float
    reconciled_max_incoherence: float
    is_coherent: bool


class UnbiasednessDiagnosticsOut(BaseModel):
    is_unbiased: bool
    unbiasedness_error: float | None
    sps_error: float | None
    idempotence_error: float | None


class HierarchicalReconciliationResponse(BaseModel):
    method: str
    n_total: int
    n_aggregate: int
    n_bottom: int
    n_horizons: int
    series_names: list[str]
    aggregate_names: list[str]
    bottom_names: list[str]
    base_by_series: dict[str, list[float]]
    reconciled_forecasts: list[list[float]]
    reconciled_by_series: dict[str, list[float]]
    reconciled_bottom: list[list[float]]
    shrinkage_intensity: float | None = None
    non_negative: bool
    non_negative_projected_horizons: int
    coherence: CoherenceDiagnosticsOut
    unbiasedness: UnbiasednessDiagnosticsOut
    reconciled_covariance: list[list[float]] | None = None
    reconciled_std: list[float] | None = None
    reconciled_trace: float | None = None
    prediction_intervals: dict[str, dict[str, list[list[float]]]] | None = None
    reconciled_quantiles: dict[str, list[list[float]]] | None = None
    evaluation: dict[str, Any] | None = None
    summing_matrix: list[list[float]] | None = None
    projection_matrix: list[list[float]] | None = None
    reconciliation_matrix: list[list[float]] | None = None
