"""Pure computation of forecasting evidence blocks from experiment results."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from numbers import Real
from typing import Any

from app.services.explanations.contracts import normalize_zero

_UNIT_IN_NAME = re.compile(r"\[([^\]]+)\]")


def target_units(target: str) -> str:
    """Unit written in the target column name (``"Realisatie [kWh]"`` → ``"kWh"``).

    Empty when the name carries no bracketed unit: the evidence is then unitless
    rather than labelled with a guessed unit.
    """
    if not isinstance(target, str):
        return ""
    match = _UNIT_IN_NAME.search(target)
    return match.group(1).strip() if match else ""


def _safe_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (ValueError, TypeError, OverflowError):
        return None
    if not math.isfinite(f):
        return None
    return normalize_zero(f)


def _safe_round(val: float, ndigits: int) -> float:
    return normalize_zero(round(val, ndigits))


def _safe_mean(values: list[float]) -> float:
    n = len(values)
    if n == 0:
        return 0.0
    try:
        total = math.fsum(values)
        mean = total / n
        if math.isfinite(mean):
            return normalize_zero(mean)
    except OverflowError:
        pass
    return normalize_zero(math.fsum(v / n for v in values))


def _safe_rmse(values: list[float]) -> float:
    n = len(values)
    if n == 0:
        return 0.0
    scale = max(abs(v) for v in values)
    if scale == 0.0:
        return 0.0
    mean_sq = math.fsum((v / scale) ** 2 for v in values) / n
    result = scale * math.sqrt(mean_sq)
    return normalize_zero(result)


def _row_timestamp(row: Mapping[str, Any]) -> str | None:
    """ISO timestamp of a forecast row (``t`` is only a display label like ``"D1 00:00"``)."""
    for key in ("timestamp", "validTime"):
        value = row.get(key)
        if isinstance(value, str):
            stripped = value.strip()
            if stripped:
                return stripped
        elif value is not None and not isinstance(
            value, (bool, Mapping, list, tuple, set)
        ):
            if isinstance(value, (float, Real)) and not isinstance(value, int):
                try:
                    if not math.isfinite(float(value)):
                        continue
                except (OverflowError, ValueError, TypeError):
                    continue
            if isinstance(value, int):
                try:
                    float(value)
                except OverflowError:
                    continue
            text = str(value).strip()
            if text:
                return text
    return None


def _parse_hour(val: Any) -> int | None:
    """Parse an hour value into ``0..23``; rejects bool, NaN/Inf, and overflowing ints."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        try:
            float(val)
        except OverflowError:
            return None
        return val % 24
    if isinstance(val, float):
        if not math.isfinite(val) or not val.is_integer():
            return None
        return int(val) % 24
    if isinstance(val, str):
        stripped = val.strip()
        if not stripped:
            return None
        try:
            parsed = int(stripped)
            float(parsed)
        except (ValueError, OverflowError):
            return None
        return parsed % 24
    return None


def _sanitize_scalar(val: Any) -> str | int | float | None:
    """Keep only JSON-safe finite scalar values (str, finite int/float, or None)."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, str):
        return val
    if isinstance(val, int):
        try:
            as_float = float(val)
        except OverflowError:
            return None
        return val if math.isfinite(as_float) else None
    if isinstance(val, (float, Real)):
        return _safe_float(val)
    return None


def _pearson_correlation(x: list[float], y: list[float]) -> float:
    """Calculate scale-invariant Pearson correlation between x and y.

    Uses ``math.fsum`` and pre-scaling so extreme magnitudes (e.g. ``1e300`` or
    ``1e-300``) never overflow or underflow. Returns ``0.0`` on zero variance,
    length mismatch, or fewer than 2 finite non-boolean pairs.
    """
    if not isinstance(x, (list, tuple)) or not isinstance(y, (list, tuple)):
        return 0.0
    if len(x) != len(y) or len(x) < 2:
        return 0.0

    xs: list[float] = []
    ys: list[float] = []
    for raw_x, raw_y in zip(x, y):
        fx = _safe_float(raw_x)
        fy = _safe_float(raw_y)
        if fx is not None and fy is not None:
            xs.append(fx)
            ys.append(fy)

    n = len(xs)
    if n < 2:
        return 0.0

    max_x = max(abs(v) for v in xs)
    max_y = max(abs(v) for v in ys)
    if max_x == 0.0 or max_y == 0.0:
        return 0.0

    sx = [v / max_x for v in xs]
    sy = [v / max_y for v in ys]
    mean_sx = math.fsum(sx) / n
    mean_sy = math.fsum(sy) / n

    dx = [v - mean_sx for v in sx]
    dy = [v - mean_sy for v in sy]
    scale_dx = max(abs(d) for d in dx)
    scale_dy = max(abs(d) for d in dy)
    if scale_dx == 0.0 or scale_dy == 0.0:
        return 0.0

    ux = [d / scale_dx for d in dx]
    uy = [d / scale_dy for d in dy]

    cov = math.fsum(a * b for a, b in zip(ux, uy))
    norm_x = math.sqrt(math.fsum(a * a for a in ux))
    norm_y = math.sqrt(math.fsum(b * b for b in uy))
    denom = norm_x * norm_y
    if denom == 0.0 or not math.isfinite(denom):
        return 0.0

    corr = cov / denom
    if not math.isfinite(corr):
        return 0.0
    return normalize_zero(max(-1.0, min(1.0, corr)))


def compute_forecasting_blocks(
    results: dict[str, Any], target: str
) -> list[dict[str, Any]]:
    """Compute 5 evidence blocks.

    (residuals, uncertainty, driver_ranking, feature_time_attribution, sensitivity).
    Pure function: no DB access, dict in / list of strict-JSON-safe block dicts out.
    Never mutates ``results`` or shares mutable containers with the caller.
    """
    safe_results: Mapping[str, Any] = results if isinstance(results, Mapping) else {}
    safe_target = target if isinstance(target, str) else ""
    units = target_units(safe_target)

    raw_rows = safe_results.get("forecastRows")
    forecast_rows: list[Mapping[str, Any]] = (
        [r for r in raw_rows if isinstance(r, Mapping)]
        if isinstance(raw_rows, (list, tuple))
        else []
    )

    raw_config = safe_results.get("forecastConfig")
    forecast_config: Mapping[str, Any] = (
        raw_config if isinstance(raw_config, Mapping) else {}
    )

    raw_covs = forecast_config.get("covariateColumns")
    if not isinstance(raw_covs, (list, tuple)) or not raw_covs:
        raw_covs = safe_results.get("covariateColumns")
    covariate_columns: list[str] = []
    seen_covs: set[str] = set()
    if isinstance(raw_covs, (list, tuple)):
        for col in raw_covs:
            if isinstance(col, str) and col.strip() and col not in seen_covs:
                seen_covs.add(col)
                covariate_columns.append(col)

    n_rows = len(forecast_rows)

    def _make_provenance(method_tag: str) -> dict[str, Any]:
        return {
            "dataset": _sanitize_scalar(forecast_config.get("dataset")),
            "target": safe_target,
            "covariateColumns": list(covariate_columns),
            "validationRows": n_rows,
            "modelId": _sanitize_scalar(forecast_config.get("modelId")),
            "artifactSha256": _sanitize_scalar(forecast_config.get("artifactSha256")),
            "method": method_tag,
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
            diff = fc - act
            if math.isfinite(diff):
                err = normalize_zero(diff)

        h_int = _parse_hour(r.get("hour"))

        if err is not None:
            errors.append(err)
            if h_int is not None:
                by_hour_buckets[h_int].append(err)
            if base is not None and act is not None:
                base_diff = base - act
                if math.isfinite(base_diff):
                    paired_model_errors.append(err)
                    paired_baseline_errors.append(normalize_zero(base_diff))

        res_series.append(
            {
                "t": _sanitize_scalar(r.get("t")),
                "timestamp": _row_timestamp(r),
                "hour": h_int,
                "day": _sanitize_scalar(r.get("day")),
                "actual": act,
                "forecasted": fc,
                "baseline": base,
                "error": err,
            }
        )

    if errors:
        mae = _safe_mean([abs(e) for e in errors])
        rmse = _safe_rmse(errors)
        mean_error = _safe_mean(errors)
        max_abs_error = normalize_zero(max(abs(e) for e in errors))
    else:
        mae = rmse = mean_error = max_abs_error = 0.0

    by_hour: list[dict[str, Any]] = []
    for h in range(24):
        h_errs = by_hour_buckets[h]
        if h_errs:
            h_mae = _safe_mean([abs(e) for e in h_errs])
            h_mean = _safe_mean(h_errs)
        else:
            h_mae = 0.0
            h_mean = 0.0
        by_hour.append(
            {
                "hour": h,
                "mae": _safe_round(h_mae, 4),
                "mean_error": _safe_round(h_mean, 4),
            }
        )

    residuals_payload: dict[str, Any] = {
        "series": res_series,
        "summary": {
            "mae": _safe_round(mae, 4),
            "rmse": _safe_round(rmse, 4),
            "mean_error": _safe_round(mean_error, 4),
            "max_abs_error": _safe_round(max_abs_error, 4),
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
            "target": safe_target,
            "units": units,
            "scope": "global",
            "inline_payload": residuals_payload,
            "payload_ref": None,
            "quality": {
                "sample_count": len(errors),
                "mae": _safe_round(mae, 4),
                "rmse": _safe_round(rmse, 4),
            },
            "provenance": _make_provenance("direct_residual_v1"),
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
            raw_width = p90 - p10
            if math.isfinite(raw_width):
                widths.append(normalize_zero(max(0.0, raw_width)))
            if act is not None:
                total_with_bounds += 1
                if p10 <= act <= p90:
                    covered += 1

            unc_series.append(
                {
                    "t": _sanitize_scalar(r.get("t")),
                    "timestamp": _row_timestamp(r),
                    "p10": p10,
                    "p50": p50,
                    "p90": p90,
                    "actual": act,
                }
            )

    mean_width = _safe_mean(widths) if widths else None
    coverage = (
        normalize_zero(covered / total_with_bounds) if total_with_bounds > 0 else None
    )

    uncertainty_payload = {
        "series": unc_series,
        "summary": {
            "mean_interval_width": (
                _safe_round(mean_width, 4) if mean_width is not None else None
            ),
            "coverage_p10_p90": (
                _safe_round(coverage, 4) if coverage is not None else None
            ),
        },
    }

    blocks.append(
        {
            "block_id": "uncertainty",
            "kind": "uncertainty",
            "method": "quantile_band",
            "method_version": "1.0",
            "target": safe_target,
            "units": units,
            "scope": "global",
            "inline_payload": uncertainty_payload,
            "payload_ref": None,
            "quality": {
                "sample_count": total_with_bounds,
                "coverage_p10_p90": (
                    _safe_round(coverage, 4) if coverage is not None else None
                ),
                "mean_interval_width": (
                    _safe_round(mean_width, 4) if mean_width is not None else None
                ),
            },
            "provenance": _make_provenance("quantile_band_v1"),
        }
    )

    # -------------------------------------------------------------------------
    # 3. Driver Ranking Block (Association correlation)
    # -------------------------------------------------------------------------
    valid_covs: list[str] = [
        col for col in covariate_columns if any(col in r for r in forecast_rows)
    ]

    features_ranking: list[dict[str, Any]] = []
    for col in valid_covs:
        cov_vals: list[float] = []
        act_vals: list[float] = []
        for r in forecast_rows:
            c_val = _safe_float(r.get(col))
            a_val = _safe_float(r.get("actual"))
            if c_val is not None and a_val is not None:
                cov_vals.append(c_val)
                act_vals.append(a_val)
        corr = _pearson_correlation(cov_vals, act_vals)
        importance = _safe_round(abs(corr), 4)
        features_ranking.append({"feature": col, "importance": importance})

    features_ranking.sort(key=lambda x: (-x["importance"], x["feature"]))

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
            "target": safe_target,
            "units": "correlation",
            "scope": "global",
            "inline_payload": driver_payload,
            "payload_ref": None,
            "quality": {
                "method": "association",
                "causal": False,
                "sample_count": n_rows,
            },
            "provenance": _make_provenance("association_correlation_v1"),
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
                if _parse_hour(r.get("hour")) == h:
                    a_val = _safe_float(r.get("actual"))
                    c_val = _safe_float(r.get(col))
                    if a_val is not None and c_val is not None:
                        h_actuals.append(a_val)
                        h_covs.append(c_val)
            h_corr = abs(_pearson_correlation(h_covs, h_actuals))
            row_corrs.append(_safe_round(h_corr, 4))
        matrix.append(row_corrs)

    feature_time_payload = {
        "features": list(valid_covs),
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
            "target": safe_target,
            "units": "correlation",
            "scope": "global",
            "inline_payload": feature_time_payload,
            "payload_ref": None,
            "quality": {
                "method": "association",
                "causal": False,
                "sample_count": n_rows,
            },
            "provenance": _make_provenance("association_correlation_v1"),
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
    sensitivity.sort(key=lambda x: (-abs(x["effect_per_std"]), x["feature"]))

    blocks.append(
        {
            "block_id": "sensitivity",
            "kind": "sensitivity",
            "method": "observed_linear_response",
            "method_version": "1.0",
            "target": safe_target,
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
            "provenance": _make_provenance("observed_linear_response_v1"),
        }
    )

    return blocks


def _baseline_comparison(
    model_errors: list[float], baseline_errors: list[float]
) -> dict[str, Any] | None:
    """Model vs the dataset's reference forecast over the same rows; None without one."""
    if (
        not isinstance(model_errors, (list, tuple))
        or not isinstance(baseline_errors, (list, tuple))
        or len(model_errors) != len(baseline_errors)
        or len(model_errors) == 0
    ):
        return None

    clean_model: list[float] = []
    clean_base: list[float] = []
    for me, be in zip(model_errors, baseline_errors):
        fm = _safe_float(me)
        fb = _safe_float(be)
        if fm is not None and fb is not None:
            clean_model.append(fm)
            clean_base.append(fb)

    n = len(clean_model)
    if n == 0:
        return None

    model_mae = _safe_mean([abs(e) for e in clean_model])
    baseline_mae = _safe_mean([abs(e) for e in clean_base])
    model_rmse = _safe_rmse(clean_model)
    baseline_rmse = _safe_rmse(clean_base)

    skill: float | None = None
    if baseline_mae > 0.0:
        ratio = model_mae / baseline_mae
        candidate = 1.0 - ratio
        if math.isfinite(candidate):
            skill = normalize_zero(candidate)

    return {
        "rows": n,
        "model_mae": _safe_round(model_mae, 4),
        "baseline_mae": _safe_round(baseline_mae, 4),
        "model_rmse": _safe_round(model_rmse, 4),
        "baseline_rmse": _safe_round(baseline_rmse, 4),
        "mae_skill": _safe_round(skill, 4) if skill is not None else None,
    }


def _covariate_sensitivity(
    rows: list[Mapping[str, Any]], column: str
) -> dict[str, Any] | None:
    """Scale-invariant OLS slope of the target on one covariate; None when inestimable."""
    pairs = [
        (x, y)
        for r in rows
        if isinstance(r, Mapping)
        and (x := _safe_float(r.get(column))) is not None
        and (y := _safe_float(r.get("actual"))) is not None
    ]
    n = len(pairs)
    if n < 3:
        return None

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]

    max_x = max(abs(x) for x in xs)
    if max_x == 0.0:
        return None
    sx = [x / max_x for x in xs]
    mean_sx = math.fsum(sx) / n
    dx_raw = [v - mean_sx for v in sx]
    scale_dx = max(abs(d) for d in dx_raw)
    if scale_dx == 0.0:
        return None

    ux = [d / scale_dx for d in dx_raw]
    var_ux = math.fsum(u * u for u in ux) / n
    sqrt_var_ux = math.sqrt(var_ux)
    std_x = (max_x * sqrt_var_ux) * scale_dx
    if not math.isfinite(std_x) or std_x == 0.0:
        return None

    max_y = max(abs(y) for y in ys)
    if max_y == 0.0:
        slope = 0.0
        effect_per_std = 0.0
    else:
        sy = [y / max_y for y in ys]
        mean_sy = math.fsum(sy) / n
        dy_raw = [v - mean_sy for v in sy]
        scale_dy = max(abs(d) for d in dy_raw)
        if scale_dy == 0.0:
            slope = 0.0
            effect_per_std = 0.0
        else:
            uy = [d / scale_dy for d in dy_raw]
            cov_u = math.fsum(a * b for a, b in zip(ux, uy)) / n
            effect_per_std = (max_y * (cov_u / sqrt_var_ux)) * scale_dy
            if not math.isfinite(effect_per_std):
                return None
            slope = effect_per_std / std_x
            if not math.isfinite(slope):
                return None

    return {
        "feature": column,
        "slope": _safe_round(slope, 6),
        "std": _safe_round(std_x, 6),
        "effect_per_std": _safe_round(effect_per_std, 4),
        "correlation": _safe_round(_pearson_correlation(xs, ys), 4),
        "n": n,
    }
