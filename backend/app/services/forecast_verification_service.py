"""Service layer for multivariate forecast verification and conformalized MinT reconciliation.

Handles strict DB ownership enforcement, real Experiment / ForecastActual
hydration (never fabricating missing series), and delegates all mathematical
scoring and reconciliation to the pure ``forecast_verification_suite`` module.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.experiment import Experiment
from app.models.forecast_actual import ForecastActual
from app.schemas.forecast_verification import (
    ConformalMintRequest,
    CoverageBacktestRequest,
    DieboldMarianoRequest,
    MultivariateScoreRequest,
)
from app.services.calculations.forecast_verification_suite import (
    compute_multivariate_forecast_scores,
    reconcile_conformal_mint,
    run_diebold_mariano_test,
    run_interval_coverage_backtest,
)


class ForecastVerificationNotFoundError(LookupError):
    """Raised when a requested Experiment does not exist or is not owned by the caller."""


class ForecastVerificationValidationError(ValueError):
    """Raised when payload inputs or hydrated experiment series are invalid/incomplete."""


def _as_finite_float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


async def _load_owned_experiment(
    db: AsyncSession,
    experiment_id: int,
    user_id: int,
) -> Experiment:
    result = await db.execute(
        select(Experiment).where(
            Experiment.id == experiment_id,
            Experiment.created_by == user_id,
        )
    )
    experiment = result.scalar_one_or_none()
    if experiment is None:
        raise ForecastVerificationNotFoundError(f"Experiment {experiment_id} not found")
    return experiment


async def _load_forecast_actuals(
    db: AsyncSession,
    experiment_id: int,
) -> list[ForecastActual]:
    result = await db.execute(
        select(ForecastActual)
        .where(ForecastActual.experiment_id == experiment_id)
        .order_by(ForecastActual.valid_time.asc(), ForecastActual.id.asc())
    )
    return list(result.scalars().all())


def _extract_intervals_from_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    only_scored: bool = False,
) -> tuple[list[float], list[float], list[float], str] | None:
    """Extract paired (actuals, lower, upper) from forecastRows or forecastWindows rows."""
    candidate_pairs: tuple[tuple[str, str, str], ...] = (
        ("lower", "upper", "lower/upper"),
        ("lower_bound", "upper_bound", "lower_bound/upper_bound"),
        ("p05", "p95", "p05/p95"),
        ("p10", "p90", "p10/p90"),
    )
    for lo_key, hi_key, pair_label in candidate_pairs:
        actuals: list[float] = []
        lowers: list[float] = []
        uppers: list[float] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            if only_scored and row.get("scored") is False:
                continue
            y = _as_finite_float_or_none(row.get("actual", row.get("actual_value")))
            lo = _as_finite_float_or_none(row.get(lo_key))
            hi = _as_finite_float_or_none(row.get(hi_key))
            if y is None or lo is None or hi is None:
                continue
            actuals.append(y)
            lowers.append(lo)
            uppers.append(hi)
        if len(actuals) >= 2:
            return actuals, lowers, uppers, pair_label
    return None


def _extract_experiment_coverage_series(
    experiment: Experiment,
    actual_rows: Sequence[ForecastActual],
) -> tuple[list[float], list[float], list[float], list[str]]:
    """Extract paired (actuals, lower, upper) from an owned Experiment's real stored outputs."""
    results = experiment.results if isinstance(experiment.results, Mapping) else {}
    notes: list[str] = []

    # 1. forecastWindows (day-ahead rolling forecast windows with p10/p90 and actual)
    windows = results.get("forecastWindows")
    if isinstance(windows, list) and windows:
        flat_rows: list[Mapping[str, Any]] = []
        for window in windows:
            if isinstance(window, Mapping) and isinstance(window.get("rows"), list):
                flat_rows.extend(r for r in window["rows"] if isinstance(r, Mapping))
        extracted = _extract_intervals_from_rows(flat_rows, only_scored=True)
        if extracted is not None:
            actuals, lowers, uppers, pair_label = extracted
            notes.append(
                f"Hydrated {len(actuals)} scored steps from Experiment #{experiment.id} "
                f"forecastWindows ({pair_label})."
            )
            return actuals, lowers, uppers, notes

    # 2. forecastRows (per-step rows with actual + lower/upper or quantile bounds)
    forecast_rows = results.get("forecastRows")
    if isinstance(forecast_rows, list) and forecast_rows:
        extracted = _extract_intervals_from_rows(forecast_rows, only_scored=False)
        if extracted is not None:
            actuals, lowers, uppers, pair_label = extracted
            notes.append(
                f"Hydrated {len(actuals)} steps from Experiment #{experiment.id} "
                f"forecastRows ({pair_label})."
            )
            return actuals, lowers, uppers, notes

    # 3. Direct interval arrays in results paired with results.actuals or ForecastActual rows
    intervals_obj = results.get("prediction_intervals") or results.get("intervals")
    if isinstance(intervals_obj, Mapping):
        raw_lo = intervals_obj.get("lower")
        raw_hi = intervals_obj.get("upper")
        raw_act = results.get("actuals")
        if (
            raw_act is None
            and actual_rows
            and isinstance(raw_lo, list)
            and len(actual_rows) == len(raw_lo)
        ):
            raw_act = [float(r.actual_value) for r in actual_rows]
        if (
            isinstance(raw_act, list)
            and isinstance(raw_lo, list)
            and isinstance(raw_hi, list)
            and len(raw_act) == len(raw_lo) == len(raw_hi)
            and len(raw_act) >= 2
        ):
            actuals_f: list[float] = []
            lowers_f: list[float] = []
            uppers_f: list[float] = []
            for a_v, l_v, u_v in zip(raw_act, raw_lo, raw_hi, strict=True):
                y = _as_finite_float_or_none(a_v)
                lo = _as_finite_float_or_none(l_v)
                hi = _as_finite_float_or_none(u_v)
                if y is not None and lo is not None and hi is not None:
                    actuals_f.append(y)
                    lowers_f.append(lo)
                    uppers_f.append(hi)
            if len(actuals_f) >= 2:
                notes.append(
                    f"Hydrated {len(actuals_f)} steps from Experiment #{experiment.id} "
                    f"prediction intervals."
                )
                return actuals_f, lowers_f, uppers_f, notes

    raise ForecastVerificationValidationError(
        f"Experiment #{experiment.id} has no paired actuals and prediction intervals "
        f"(lower/upper or p10/p90) suitable for coverage backtesting."
    )


def _extract_experiment_point_series(
    experiment: Experiment,
    actual_rows: Sequence[ForecastActual],
) -> tuple[list[str | None], list[float], list[float], str]:
    """Extract paired (keys, actuals, predictions, source_note) for Diebold-Mariano testing."""
    # 1. Primary source: persisted ForecastActual table rows
    if actual_rows:
        keys: list[str | None] = []
        actuals: list[float] = []
        preds: list[float] = []
        for row in actual_rows:
            y = _as_finite_float_or_none(row.actual_value)
            yhat = _as_finite_float_or_none(row.predicted_value)
            if y is None or yhat is None:
                continue
            keys.append(row.valid_time.isoformat())
            actuals.append(y)
            preds.append(yhat)
        if len(actuals) >= 2:
            return (
                keys,
                actuals,
                preds,
                f"Experiment #{experiment.id}: {len(actuals)} ForecastActual rows",
            )

    # 2. Fallback: Experiment.results forecastWindows / forecastRows
    results = experiment.results if isinstance(experiment.results, Mapping) else {}
    windows = results.get("forecastWindows")
    if isinstance(windows, list) and windows:
        keys_w: list[str | None] = []
        actuals_w: list[float] = []
        preds_w: list[float] = []
        for window in windows:
            if not isinstance(window, Mapping) or not isinstance(
                window.get("rows"), list
            ):
                continue
            for row in window["rows"]:
                if not isinstance(row, Mapping) or row.get("scored") is False:
                    continue
                y = _as_finite_float_or_none(row.get("actual", row.get("actual_value")))
                yhat = _as_finite_float_or_none(
                    row.get("forecasted", row.get("forecast", row.get("p50")))
                )
                if y is None or yhat is None:
                    continue
                ts = row.get("timestamp")
                keys_w.append(str(ts) if ts is not None else None)
                actuals_w.append(y)
                preds_w.append(yhat)
        if len(actuals_w) >= 2:
            return (
                keys_w,
                actuals_w,
                preds_w,
                f"Experiment #{experiment.id}: {len(actuals_w)} forecastWindows rows",
            )

    forecast_rows = results.get("forecastRows")
    if isinstance(forecast_rows, list) and forecast_rows:
        keys_r: list[str | None] = []
        actuals_r: list[float] = []
        preds_r: list[float] = []
        for row in forecast_rows:
            if not isinstance(row, Mapping):
                continue
            y = _as_finite_float_or_none(row.get("actual", row.get("actual_value")))
            yhat = _as_finite_float_or_none(
                row.get("forecasted", row.get("forecast", row.get("p50")))
            )
            if y is None or yhat is None:
                continue
            ts = row.get("timestamp", row.get("time"))
            keys_r.append(str(ts) if ts is not None else None)
            actuals_r.append(y)
            preds_r.append(yhat)
        if len(actuals_r) >= 2:
            return (
                keys_r,
                actuals_r,
                preds_r,
                f"Experiment #{experiment.id}: {len(actuals_r)} forecastRows entries",
            )

    raise ForecastVerificationValidationError(
        f"Experiment #{experiment.id} has no paired actual and predicted forecast series."
    )


def _align_experiment_pair(
    cand_keys: Sequence[str | None],
    cand_actuals: Sequence[float],
    cand_preds: Sequence[float],
    base_keys: Sequence[str | None],
    base_actuals: Sequence[float],
    base_preds: Sequence[float],
) -> tuple[list[float], list[float], list[float], str]:
    """Align candidate and baseline series by timestamp intersection or exact index match."""
    cand_has_ts = all(k is not None for k in cand_keys)
    base_has_ts = all(k is not None for k in base_keys)

    if cand_has_ts and base_has_ts:
        base_map: dict[str, tuple[float, float]] = {
            str(k): (y, yhat)
            for k, y, yhat in zip(base_keys, base_actuals, base_preds, strict=True)
        }
        aligned_actuals: list[float] = []
        aligned_cand: list[float] = []
        aligned_base: list[float] = []
        for k, y_c, yhat_c in zip(cand_keys, cand_actuals, cand_preds, strict=True):
            key = str(k)
            if key not in base_map:
                continue
            y_b, yhat_b = base_map[key]
            if abs(y_c - y_b) > 1e-4 * max(1.0, abs(y_c), abs(y_b)):
                raise ForecastVerificationValidationError(
                    f"Candidate and baseline experiments have mismatched actuals at timestamp {key}."
                )
            aligned_actuals.append(y_c)
            aligned_cand.append(yhat_c)
            aligned_base.append(yhat_b)
        if len(aligned_actuals) < 2:
            raise ForecastVerificationValidationError(
                "Candidate and baseline experiments share fewer than 2 overlapping timestamps."
            )
        return (
            aligned_actuals,
            aligned_cand,
            aligned_base,
            f"Aligned {len(aligned_actuals)} paired steps on shared timestamps.",
        )

    if len(cand_actuals) != len(base_actuals) or len(cand_actuals) < 2:
        raise ForecastVerificationValidationError(
            f"Cannot align candidate ({len(cand_actuals)} steps) and baseline "
            f"({len(base_actuals)} steps) series without shared timestamps."
        )
    for idx, (y_c, y_b) in enumerate(zip(cand_actuals, base_actuals, strict=True)):
        if abs(y_c - y_b) > 1e-4 * max(1.0, abs(y_c), abs(y_b)):
            raise ForecastVerificationValidationError(
                f"Candidate and baseline actuals differ at step {idx}."
            )
    return (
        list(cand_actuals),
        list(cand_preds),
        list(base_preds),
        f"Aligned {len(cand_actuals)} paired steps by index.",
    )


# ---------------------------------------------------------------------------
# Service entrypoints
# ---------------------------------------------------------------------------


async def evaluate_multivariate_scores_service(
    request: MultivariateScoreRequest,
) -> dict[str, Any]:
    """Compute multivariate Energy Score & Variogram Score via pure calculation module."""
    payload: dict[str, Any] = {
        "actuals": request.actuals,
        "candidate_ensembles": request.candidate_ensembles,
        "baseline_ensembles": request.baseline_ensembles,
        "variogram_order_p": request.variogram_order_p,
        "weights": request.weights,
    }
    try:
        result = await asyncio.to_thread(compute_multivariate_forecast_scores, payload)
    except ValueError as exc:
        raise ForecastVerificationValidationError(str(exc)) from exc
    return {**result, "data_source": "user_supplied"}


async def run_coverage_backtest_service(
    db: AsyncSession,
    user_id: int,
    request: CoverageBacktestRequest,
) -> dict[str, Any]:
    """Run Kupiec/Christoffersen interval backtest with optional owned Experiment hydration."""
    hydration_notes: list[str] = []
    hydrated_experiment_id: int | None = None
    data_source: str = "user_supplied"

    if request.experiment_id is not None:
        experiment = await _load_owned_experiment(db, request.experiment_id, user_id)
        actual_rows = await _load_forecast_actuals(db, experiment.id)
        actuals, lower, upper, notes = _extract_experiment_coverage_series(
            experiment, actual_rows
        )
        hydration_notes.extend(notes)
        hydrated_experiment_id = experiment.id
        data_source = "database_experiment"
    else:
        if request.actuals is None or request.lower is None or request.upper is None:
            raise ForecastVerificationValidationError(
                "Provide either 'experiment_id' or all of 'actuals', 'lower', and 'upper'."
            )
        actuals = request.actuals
        lower = request.lower
        upper = request.upper

    payload: dict[str, Any] = {
        "actuals": actuals,
        "lower": lower,
        "upper": upper,
        "alpha": request.alpha,
        "significance_level": request.significance_level,
        "baseline_lower": request.baseline_lower,
        "baseline_upper": request.baseline_upper,
    }
    try:
        result = await asyncio.to_thread(run_interval_coverage_backtest, payload)
    except ValueError as exc:
        raise ForecastVerificationValidationError(str(exc)) from exc

    return {
        **result,
        "data_source": data_source,
        "hydrated_experiment_id": hydrated_experiment_id,
        "hydration_notes": hydration_notes,
    }


async def run_diebold_mariano_service(
    db: AsyncSession,
    user_id: int,
    request: DieboldMarianoRequest,
) -> dict[str, Any]:
    """Run Finite-Sample Modified Diebold-Mariano test with optional owned Experiment hydration."""
    hydration_notes: list[str] = []
    hydrated_cand_id: int | None = None
    hydrated_base_id: int | None = None
    data_source: str = "user_supplied"

    has_exp_ids = (
        request.candidate_experiment_id is not None
        or request.baseline_experiment_id is not None
    )
    if has_exp_ids:
        if (
            request.candidate_experiment_id is None
            or request.baseline_experiment_id is None
        ):
            raise ForecastVerificationValidationError(
                "Provide both 'candidate_experiment_id' and 'baseline_experiment_id'."
            )
        cand_exp = await _load_owned_experiment(
            db, request.candidate_experiment_id, user_id
        )
        base_exp = await _load_owned_experiment(
            db, request.baseline_experiment_id, user_id
        )
        cand_rows = await _load_forecast_actuals(db, cand_exp.id)
        base_rows = await _load_forecast_actuals(db, base_exp.id)

        c_keys, c_act, c_pred, c_note = _extract_experiment_point_series(
            cand_exp, cand_rows
        )
        b_keys, b_act, b_pred, b_note = _extract_experiment_point_series(
            base_exp, base_rows
        )
        aligned_actuals, aligned_cand, aligned_base, align_note = (
            _align_experiment_pair(c_keys, c_act, c_pred, b_keys, b_act, b_pred)
        )
        hydration_notes.extend([c_note, b_note, align_note])
        hydrated_cand_id = cand_exp.id
        hydrated_base_id = base_exp.id
        data_source = "database_experiments"

        payload: dict[str, Any] = {
            "actuals": aligned_actuals,
            "candidate_forecast": aligned_cand,
            "baseline_forecast": aligned_base,
            "loss_fn": request.loss_fn,
            "horizon": request.horizon,
            "max_lag": request.max_lag,
            "significance_level": request.significance_level,
            "alternative": request.alternative,
        }
    else:
        payload = {
            "candidate_losses": request.candidate_losses,
            "baseline_losses": request.baseline_losses,
            "actuals": request.actuals,
            "candidate_forecast": request.candidate_forecast,
            "baseline_forecast": request.baseline_forecast,
            "loss_fn": request.loss_fn,
            "horizon": request.horizon,
            "max_lag": request.max_lag,
            "significance_level": request.significance_level,
            "alternative": request.alternative,
        }

    try:
        result = await asyncio.to_thread(run_diebold_mariano_test, payload)
    except ValueError as exc:
        raise ForecastVerificationValidationError(str(exc)) from exc

    return {
        **result,
        "data_source": data_source,
        "hydrated_candidate_experiment_id": hydrated_cand_id,
        "hydrated_baseline_experiment_id": hydrated_base_id,
        "hydration_notes": hydration_notes,
    }


async def run_conformal_mint_service(
    request: ConformalMintRequest,
) -> dict[str, Any]:
    """Run non-Gaussian conformalized MinT reconciliation via pure calculation module."""
    payload: dict[str, Any] = {
        "hierarchy": request.hierarchy,
        "summing_matrix": request.summing_matrix,
        "series_names": request.series_names,
        "calibration_base_forecasts": request.calibration_base_forecasts,
        "calibration_actuals": request.calibration_actuals,
        "test_base_forecasts": request.test_base_forecasts,
        "test_actuals": request.test_actuals,
        "alpha": request.alpha,
        "method": request.method,
        "non_negative": request.non_negative,
        "asymmetric_conformal": request.asymmetric_conformal,
    }
    try:
        result = await asyncio.to_thread(reconcile_conformal_mint, payload)
    except ValueError as exc:
        raise ForecastVerificationValidationError(str(exc)) from exc
    return {**result, "data_source": "user_supplied"}
