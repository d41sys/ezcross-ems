"""Pure computation of forecasting evidence blocks from experiment results."""

from __future__ import annotations

import math
import re
from typing import Any

_UNIT_IN_NAME = re.compile(r"\[([^\]]+)\]")


def target_units(target: str) -> str:
    """Unit written in the target column name (``"Realisatie [kWh]"`` → ``"kWh"``).

    Empty when the name carries no bracketed unit: the evidence is then unitless
    rather than labelled with a guessed unit.
    """
    match = _UNIT_IN_NAME.search(target or "")
    return match.group(1).strip() if match else ""


def _row_timestamp(row: dict[str, Any]) -> str | None:
    """ISO timestamp of a forecast row (``t`` is only a display label like ``"D1 00:00"``)."""
    value = row.get("timestamp") or row.get("validTime")
    return str(value) if value else None


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return None if math.isnan(f) or math.isinf(f) else f
    except (ValueError, TypeError):
        return None


def _pearson_correlation(x: list[float], y: list[float]) -> float:
    """Calculate Pearson correlation between x and y.

    Returns 0.0 on zero variance or n < 2.
    """
    n = len(x)
    if n < 2 or len(y) != n:
        return 0.0

    mean_x = sum(x) / n
    mean_y = sum(y) / n

    cov = sum((xi - mean_x) * (yi - mean_y) for xi, yi in zip(x, y))
    var_x = sum((xi - mean_x) ** 2 for xi in x)
    var_y = sum((yi - mean_y) ** 2 for yi in y)

    denom = math.sqrt(var_x * var_y)
    if denom == 0.0 or math.isnan(denom):
        return 0.0

    corr = cov / denom
    if math.isnan(corr) or math.isinf(corr):
        return 0.0
    return max(-1.0, min(1.0, corr))


def compute_forecasting_blocks(
    results: dict[str, Any], target: str
) -> list[dict[str, Any]]:
    """Compute 5 evidence blocks.

    (residuals, uncertainty, driver_ranking, feature_time_attribution, sensitivity).
    Pure function: no DB access, dict in / list of block dicts out.
    """
    units = target_units(target)
    forecast_rows: list[dict[str, Any]] = results.get("forecastRows") or []
    forecast_config: dict[str, Any] = results.get("forecastConfig") or {}

    covariate_columns: list[str] = (
        forecast_config.get("covariateColumns") or results.get("covariateColumns") or []
    )

    n_rows = len(forecast_rows)
    common_provenance = {
        "dataset": forecast_config.get("dataset"),
        "target": target,
        "covariateColumns": covariate_columns,
        "validationRows": n_rows,
        "modelId": forecast_config.get("modelId"),
        "artifactSha256": forecast_config.get("artifactSha256"),
    }

    blocks: list[dict[str, Any]] = []

    # -------------------------------------------------------------------------
    # 1. Residuals Block
    # -------------------------------------------------------------------------
    res_series: list[dict[str, Any]] = []
    errors: list[float] = []
    by_hour_buckets: dict[int, list[float]] = {h: [] for h in range(24)}
    # Model vs reference-forecast errors on the rows where both exist.
    paired_model_errors: list[float] = []
    paired_baseline_errors: list[float] = []

    for r in forecast_rows:
        act = _safe_float(r.get("actual"))
        fc = _safe_float(r.get("forecasted"))
        base = _safe_float(r.get("baseline"))
        err = _safe_float(r.get("error"))
        if err is None and act is not None and fc is not None:
            err = fc - act

        hour = r.get("hour")
        if hour is not None:
            try:
                h_int = int(hour) % 24
            except (ValueError, TypeError):
                h_int = None
        else:
            h_int = None

        if err is not None:
            errors.append(err)
            if h_int is not None:
                by_hour_buckets[h_int].append(err)
            if base is not None and act is not None:
                paired_model_errors.append(err)
                paired_baseline_errors.append(base - act)

        res_series.append(
            {
                "t": r.get("t"),
                "timestamp": _row_timestamp(r),
                "hour": r.get("hour"),
                "day": r.get("day"),
                "actual": act,
                "forecasted": fc,
                "baseline": base,
                "error": err,
            }
        )

    if errors:
        mae = sum(abs(e) for e in errors) / len(errors)
        rmse = math.sqrt(sum(e**2 for e in errors) / len(errors))
        mean_error = sum(errors) / len(errors)
        max_abs_error = max(abs(e) for e in errors)
    else:
        mae = rmse = mean_error = max_abs_error = 0.0

    by_hour: list[dict[str, Any]] = []
    for h in range(24):
        h_errs = by_hour_buckets[h]
        if h_errs:
            h_mae = sum(abs(e) for e in h_errs) / len(h_errs)
            h_mean = sum(h_errs) / len(h_errs)
        else:
            h_mae = 0.0
            h_mean = 0.0
        by_hour.append(
            {
                "hour": h,
                "mae": round(h_mae, 4),
                "mean_error": round(h_mean, 4),
            }
        )

    residuals_payload: dict[str, Any] = {
        "series": res_series,
        "summary": {
            "mae": round(mae, 4),
            "rmse": round(rmse, 4),
            "mean_error": round(mean_error, 4),
            "max_abs_error": round(max_abs_error, 4),
        },
        "by_hour": by_hour,
        "baseline": _baseline_comparison(paired_model_errors, paired_baseline_errors),
    }

    blocks.append(
        {
            "block_id": "residuals",
            "kind": "residuals",
            "method": "direct_residual",
            "method_version": "1.0",
            "target": target,
            "units": units,
            "scope": "global",
            "inline_payload": residuals_payload,
            "payload_ref": None,
            "quality": {
                "sample_count": len(errors),
                "mae": round(mae, 4),
                "rmse": round(rmse, 4),
            },
            "provenance": {**common_provenance, "method": "direct_residual_v1"},
        }
    )

    # -------------------------------------------------------------------------
    # 2. Uncertainty Block
    # -------------------------------------------------------------------------
    unc_series: list[dict[str, Any]] = []
    widths: list[float] = []
    covered: int = 0
    total_with_bounds: int = 0

    for r in forecast_rows:
        act = _safe_float(r.get("actual"))
        p10 = _safe_float(r.get("p10"))
        p50 = _safe_float(r.get("p50"))
        p90 = _safe_float(r.get("p90"))

        if p10 is not None and p90 is not None:
            width = max(0.0, p90 - p10)
            widths.append(width)
            if act is not None:
                total_with_bounds += 1
                if p10 <= act <= p90:
                    covered += 1

            unc_series.append(
                {
                    "t": r.get("t"),
                    "timestamp": _row_timestamp(r),
                    "p10": p10,
                    "p50": p50,
                    "p90": p90,
                    "actual": act,
                }
            )

    mean_width = (sum(widths) / len(widths)) if widths else None
    coverage = (covered / total_with_bounds) if total_with_bounds > 0 else None

    uncertainty_payload = {
        "series": unc_series,
        "summary": {
            "mean_interval_width": (
                round(mean_width, 4) if mean_width is not None else None
            ),
            "coverage_p10_p90": (round(coverage, 4) if coverage is not None else None),
        },
    }

    blocks.append(
        {
            "block_id": "uncertainty",
            "kind": "uncertainty",
            "method": "quantile_band",
            "method_version": "1.0",
            "target": target,
            "units": units,
            "scope": "global",
            "inline_payload": uncertainty_payload,
            "payload_ref": None,
            "quality": {
                "sample_count": total_with_bounds,
                "coverage_p10_p90": (
                    round(coverage, 4) if coverage is not None else None
                ),
                "mean_interval_width": (
                    round(mean_width, 4) if mean_width is not None else None
                ),
            },
            "provenance": {**common_provenance, "method": "quantile_band_v1"},
        }
    )

    # -------------------------------------------------------------------------
    # 3. Driver Ranking Block (Association correlation)
    # -------------------------------------------------------------------------
    actuals: list[float] = [_safe_float(r.get("actual")) or 0.0 for r in forecast_rows]
    valid_covs: list[str] = [
        col for col in covariate_columns if any(col in r for r in forecast_rows)
    ]

    features_ranking: list[dict[str, Any]] = []
    for col in valid_covs:
        cov_vals: list[float] = [_safe_float(r.get(col)) or 0.0 for r in forecast_rows]
        corr = _pearson_correlation(cov_vals, actuals)
        importance = abs(corr)
        features_ranking.append({"feature": col, "importance": round(importance, 4)})

    features_ranking.sort(key=lambda x: x["importance"], reverse=True)

    driver_payload = {
        "features": features_ranking,
        "association_note": (
            "Absolute Pearson correlation with the target over the validation window; "
            "association, not causal attribution."
            if features_ranking
            else "No covariates were used for this run."
        ),
    }

    blocks.append(
        {
            "block_id": "driver_ranking",
            "kind": "driver_ranking",
            "method": "association_correlation",
            "method_version": "1.0",
            "target": target,
            "units": "correlation",
            "scope": "global",
            "inline_payload": driver_payload,
            "payload_ref": None,
            "quality": {
                "method": "association",
                "causal": False,
                "sample_count": n_rows,
            },
            "provenance": {
                **common_provenance,
                "method": "association_correlation_v1",
            },
        }
    )

    # -------------------------------------------------------------------------
    # 4. Feature Time Attribution Block (Hour-of-day correlation matrix)
    # -------------------------------------------------------------------------
    hours = list(range(24))
    matrix: list[list[float]] = []

    for col in valid_covs:
        row_corrs: list[float] = []
        for h in range(24):
            h_actuals: list[float] = []
            h_covs: list[float] = []
            for r in forecast_rows:
                h_val = r.get("hour")
                try:
                    if h_val is not None and int(h_val) % 24 == h:
                        h_actuals.append(_safe_float(r.get("actual")) or 0.0)
                        h_covs.append(_safe_float(r.get(col)) or 0.0)
                except (ValueError, TypeError):
                    continue
            h_corr = abs(_pearson_correlation(h_covs, h_actuals))
            row_corrs.append(round(h_corr, 4))
        matrix.append(row_corrs)

    feature_time_payload = {
        "features": valid_covs,
        "hours": hours,
        "matrix": matrix,
        "association_note": (
            "Per-hour-of-day absolute correlation with the target over the "
            "validation window (24-hour cycle); association, not causal. "
            "A causal 168-step lookback attribution is a planned upgrade."
            if valid_covs
            else "No covariates were used for this run."
        ),
    }

    blocks.append(
        {
            "block_id": "feature_time_attribution",
            "kind": "feature_time_attribution",
            "method": "association_correlation",
            "method_version": "1.0",
            "target": target,
            "units": "correlation",
            "scope": "global",
            "inline_payload": feature_time_payload,
            "payload_ref": None,
            "quality": {
                "method": "association",
                "causal": False,
                "sample_count": n_rows,
            },
            "provenance": {
                **common_provenance,
                "method": "association_correlation_v1",
            },
        }
    )

    # -------------------------------------------------------------------------
    # 5. Sensitivity Block (observed response of the target to each covariate)
    # -------------------------------------------------------------------------
    sensitivity = [
        entry
        for col in valid_covs
        if (entry := _covariate_sensitivity(forecast_rows, col)) is not None
    ]
    sensitivity.sort(key=lambda x: abs(x["effect_per_std"]), reverse=True)

    blocks.append(
        {
            "block_id": "sensitivity",
            "kind": "sensitivity",
            "method": "observed_linear_response",
            "method_version": "1.0",
            "target": target,
            "units": units,
            "scope": "global",
            "inline_payload": {
                "features": sensitivity,
                "note": (
                    "Least-squares slope of the observed target on each covariate over "
                    "the validation window: how much the target moved when the input "
                    "was one standard deviation higher. Observed association, not a "
                    "model re-run."
                    if sensitivity
                    else "No covariates were used for this run."
                ),
            },
            "payload_ref": None,
            "quality": {
                "method": "association",
                "causal": False,
                "sample_count": n_rows,
            },
            "provenance": {
                **common_provenance,
                "method": "observed_linear_response_v1",
            },
        }
    )

    return blocks


def _baseline_comparison(
    model_errors: list[float], baseline_errors: list[float]
) -> dict[str, Any] | None:
    """Model vs the dataset's reference forecast over the same rows; None without one."""
    n = len(model_errors)
    if n == 0:
        return None
    model_mae = sum(abs(e) for e in model_errors) / n
    baseline_mae = sum(abs(e) for e in baseline_errors) / n
    model_rmse = math.sqrt(sum(e**2 for e in model_errors) / n)
    baseline_rmse = math.sqrt(sum(e**2 for e in baseline_errors) / n)
    skill = 1.0 - model_mae / baseline_mae if baseline_mae > 0 else None
    return {
        "rows": n,
        "model_mae": round(model_mae, 4),
        "baseline_mae": round(baseline_mae, 4),
        "model_rmse": round(model_rmse, 4),
        "baseline_rmse": round(baseline_rmse, 4),
        "mae_skill": round(skill, 4) if skill is not None else None,
    }


def _covariate_sensitivity(
    rows: list[dict[str, Any]], column: str
) -> dict[str, Any] | None:
    """Slope of the observed target on one covariate; None when it cannot be estimated."""
    pairs = [
        (x, y)
        for r in rows
        if (x := _safe_float(r.get(column))) is not None
        and (y := _safe_float(r.get("actual"))) is not None
    ]
    n = len(pairs)
    if n < 3:
        return None
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mean_x = sum(xs) / n
    var_x = sum((x - mean_x) ** 2 for x in xs) / n
    if var_x == 0.0:
        return None
    mean_y = sum(ys) / n
    cov = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / n
    slope = cov / var_x
    std_x = math.sqrt(var_x)
    return {
        "feature": column,
        "slope": round(slope, 6),
        "std": round(std_x, 6),
        "effect_per_std": round(slope * std_x, 4),
        "correlation": round(_pearson_correlation(xs, ys), 4),
        "n": n,
    }
