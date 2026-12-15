"""Service layer for online conformal calibration, probabilistic UQ, and reconciliation."""

from __future__ import annotations

import math
from typing import Any, TypeGuard

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.experiment import Experiment
from app.repositories import experiment_repository
from app.schemas.conformal_calibration import (
    HierarchicalReconciliationRequest,
    LoadPvAciRequest,
    RegimeShiftBacktestRequest,
)
from app.services.calculations.conformal_load_pv import (
    calibrate_online_conformal_load_pv,
    simulate_regime_shift_backtest,
)
from app.services.calculations.hierarchical_forecast_reconciliation import (
    reconcile_hierarchical_forecasts,
)
from app.services.monitoring.forecast_drift import (
    drift_verdict,
    population_stability_index,
)

_MIN_EXTRACTED_ROWS = 24
_MAX_EXTRACTED_ROWS = 720


class ConformalCalibrationError(Exception):
    """Base domain error for conformal calibration endpoints."""

    status_code: int = 422


class ConformalExperimentNotFoundError(ConformalCalibrationError):
    """Raised when a requested experiment does not exist or belongs to another user."""

    status_code: int = 404


class ConformalInvalidInputError(ConformalCalibrationError):
    """Raised when calibration inputs or hydrated experiment rows are invalid."""

    status_code: int = 422


def _is_finite_number(value: object) -> TypeGuard[int | float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _extract_experiment_forecast_series(
    experiment: Experiment,
) -> tuple[list[float], list[float], dict[str, Any]]:
    """Extract finite paired (actual, forecast) series from Experiment.results.forecastRows."""
    results = experiment.results
    forecast_rows = results.get("forecastRows") if isinstance(results, dict) else None
    if not isinstance(forecast_rows, list) or not forecast_rows:
        raise ConformalInvalidInputError(
            f"Experiment #{experiment.id} does not contain persisted forecastRows "
            "for conformal calibration"
        )

    actuals: list[float] = []
    forecasts: list[float] = []
    for row in forecast_rows:
        if not isinstance(row, dict):
            continue
        raw_actual = row.get("actual")
        raw_forecast = (
            row["forecasted"]
            if "forecasted" in row and row["forecasted"] is not None
            else row.get("forecast")
        )
        if not _is_finite_number(raw_actual) or not _is_finite_number(raw_forecast):
            continue
        actual_val = float(raw_actual)
        forecast_val = float(raw_forecast)
        if actual_val < 0.0:
            continue
        actuals.append(actual_val)
        forecasts.append(max(0.0, forecast_val))

    if len(actuals) < _MIN_EXTRACTED_ROWS:
        raise ConformalInvalidInputError(
            f"Experiment #{experiment.id} has {len(actuals)} valid finite paired "
            f"forecast rows; at least {_MIN_EXTRACTED_ROWS} are required"
        )

    if len(actuals) > _MAX_EXTRACTED_ROWS:
        actuals = actuals[-_MAX_EXTRACTED_ROWS:]
        forecasts = forecasts[-_MAX_EXTRACTED_ROWS:]

    meta: dict[str, Any] = {
        "id": experiment.id,
        "name": experiment.name,
        "rows_extracted": len(actuals),
        "total_rows": len(forecast_rows),
    }
    return actuals, forecasts, meta


async def _resolve_calibration_payload(
    db: AsyncSession,
    *,
    user_id: int,
    request: LoadPvAciRequest,
    require_post_shift_room: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Hydrate series from an owned DB experiment when experiment_id is provided."""
    hydrated_meta: dict[str, Any] | None = None
    actual_kw = request.actual_kw
    point_forecast_kw = request.point_forecast_kw
    clear_sky_kw = request.clear_sky_kw
    calibration_window = request.calibration_window
    enbpi_window = request.enbpi_window

    if request.experiment_id is not None:
        experiment = await experiment_repository.get_experiment(
            db,
            request.experiment_id,
            created_by=user_id,
        )
        if experiment is None:
            raise ConformalExperimentNotFoundError(
                f"Experiment {request.experiment_id} not found"
            )

        if actual_kw is None or point_forecast_kw is None:
            actual_kw, point_forecast_kw, hydrated_meta = (
                _extract_experiment_forecast_series(experiment)
            )
            n_rows = len(actual_kw)
            min_eval_tail = 10 if require_post_shift_room else 1
            max_cal_w = n_rows - min_eval_tail
            if calibration_window > max_cal_w:
                if (
                    "calibration_window" not in request.model_fields_set
                    and max_cal_w >= 12
                ):
                    calibration_window = max(12, min(max_cal_w, n_rows // 3))
                else:
                    raise ConformalInvalidInputError(
                        f"calibration_window ({calibration_window}) leaves fewer than "
                        f"{min_eval_tail} evaluation steps for hydrated experiment "
                        f"#{experiment.id} ({n_rows} rows)"
                    )
            if clear_sky_kw is not None and len(clear_sky_kw) != n_rows:
                raise ConformalInvalidInputError(
                    f"clear_sky_kw length ({len(clear_sky_kw)}) must match "
                    f"hydrated experiment series length ({n_rows})"
                )
        else:
            hydrated_meta = {
                "id": experiment.id,
                "name": experiment.name,
                "rows_extracted": len(actual_kw),
                "total_rows": len(actual_kw),
            }

    if actual_kw is None or point_forecast_kw is None:
        raise ConformalInvalidInputError("actual_kw and point_forecast_kw are required")

    payload: dict[str, Any] = {
        "series_kind": request.series_kind,
        "actual_kw": actual_kw,
        "point_forecast_kw": point_forecast_kw,
        "clear_sky_kw": clear_sky_kw,
        "alpha": request.alpha,
        "calibration_window": calibration_window,
        "enbpi_window": enbpi_window,
        "gamma_base": request.gamma_base,
        "gamma_drift_boost": request.gamma_drift_boost,
        "imbalance_price_eur_per_kwh": request.imbalance_price_eur_per_kwh,
        "dt_hours": request.dt_hours,
    }
    return payload, hydrated_meta


async def run_load_pv_aci(
    db: AsyncSession,
    *,
    user_id: int,
    request: LoadPvAciRequest,
) -> dict[str, Any]:
    """Run online ACI / EnbPI conformal calibration with optional DB hydration."""
    payload, hydrated_meta = await _resolve_calibration_payload(
        db,
        user_id=user_id,
        request=request,
        require_post_shift_room=False,
    )
    try:
        result = calibrate_online_conformal_load_pv(
            payload,
            psi_fn=population_stability_index,
            verdict_fn=drift_verdict,
        )
    except ValueError as exc:
        raise ConformalInvalidInputError(str(exc)) from exc

    result["hydrated_from_experiment"] = hydrated_meta
    return result


async def run_regime_shift_backtest(
    db: AsyncSession,
    *,
    user_id: int,
    request: RegimeShiftBacktestRequest,
) -> dict[str, Any]:
    """Run deterministic variance/bias regime-shift stress backtest."""
    payload, hydrated_meta = await _resolve_calibration_payload(
        db,
        user_id=user_id,
        request=request,
        require_post_shift_room=True,
    )
    if request.shift_step is not None:
        payload["shift_step"] = request.shift_step
    payload["variance_multiplier"] = request.variance_multiplier
    payload["bias_shift_kw"] = request.bias_shift_kw
    payload["recovery_tolerance"] = request.recovery_tolerance
    payload["recovery_window"] = request.recovery_window

    try:
        result = simulate_regime_shift_backtest(
            payload,
            psi_fn=population_stability_index,
            verdict_fn=drift_verdict,
        )
    except ValueError as exc:
        raise ConformalInvalidInputError(str(exc)) from exc

    result["hydrated_from_experiment"] = hydrated_meta
    return result


def _extract_base_by_series(
    base_forecasts: dict[str, list[float]] | list[list[float]],
    series_names: list[str],
) -> dict[str, list[float]]:
    if isinstance(base_forecasts, dict):
        return {
            name: [float(v) for v in base_forecasts[name]]
            for name in series_names
            if name in base_forecasts
        }
    return {
        series_names[col_idx]: [float(row[col_idx]) for row in base_forecasts]
        for col_idx in range(len(series_names))
    }


def run_hierarchical_reconciliation(
    *,
    request: HierarchicalReconciliationRequest,
) -> dict[str, Any]:
    """Run coherent hierarchical forecast reconciliation (MinT/WLS/OLS/BU/TD)."""
    payload: dict[str, Any] = {
        "method": request.method,
        "base_forecasts": request.base_forecasts,
        "non_negative": request.non_negative,
        "clip_intervals_non_negative": request.clip_intervals_non_negative,
        "center_residuals": request.center_residuals,
        "include_matrices": request.include_matrices,
    }
    if request.hierarchy is not None:
        payload["hierarchy"] = request.hierarchy.model_dump(exclude_none=True)
    if request.summing_matrix is not None:
        payload["summing_matrix"] = request.summing_matrix
    if request.series_names is not None:
        payload["series_names"] = request.series_names
    if request.residuals is not None:
        payload["residuals"] = request.residuals
    if request.base_covariance is not None:
        payload["base_covariance"] = request.base_covariance
    if request.historical_actuals is not None:
        payload["historical_actuals"] = request.historical_actuals
    if request.historical_bottom_actuals is not None:
        payload["historical_bottom_actuals"] = request.historical_bottom_actuals
    if request.actuals is not None:
        payload["actuals"] = request.actuals

    has_variance_source = (
        request.residuals is not None or request.base_covariance is not None
    )
    if has_variance_source:
        if request.confidence_levels is not None:
            payload["confidence_levels"] = request.confidence_levels
        if request.quantiles is not None:
            payload["quantiles"] = request.quantiles

    try:
        result = reconcile_hierarchical_forecasts(payload)
    except ValueError as exc:
        raise ConformalInvalidInputError(str(exc)) from exc

    series_names: list[str] = list(result["series_names"])
    result["base_by_series"] = _extract_base_by_series(
        request.base_forecasts, series_names
    )
    return result
