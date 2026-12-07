"""Forecast accuracy-trend and input data-drift detection.

All functions are pure (no DB, no I/O) so they can be unit-tested without
any infrastructure. The endpoint in experiments.py calls these and persists
nothing — drift is computed on-demand from stored experiment results.
"""

from __future__ import annotations

import math
from typing import Any, TypeGuard


def _is_finite_number(value: object) -> TypeGuard[int | float]:
    """Return True if value is a finite int or float (excluding bool)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _mae(actual: list[float], forecasted: list[float]) -> float:
    if not actual:
        return 0.0
    for value in actual:
        if not _is_finite_number(value):
            raise ValueError(
                f"actual contains non-finite or non-numeric value: {value!r}"
            )
    for value in forecasted:
        if not _is_finite_number(value):
            raise ValueError(
                f"forecasted contains non-finite or non-numeric value: {value!r}"
            )
    total = math.fsum(
        abs(float(a) - float(f)) for a, f in zip(actual, forecasted, strict=False)
    )
    return round(total / len(actual), 4)


def accuracy_trend(
    experiments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Extract a per-run accuracy time-series from a list of experiment dicts.

    Each dict must contain at least:
        ``id``, ``created_at``, ``results.metrics`` (with 'mae' or 'rmse').

    Returns a sorted list of ``{experimentId, createdAt, mae, rmse}`` dicts.
    """
    trend: list[dict[str, Any]] = []
    for exp in experiments:
        if not isinstance(exp, dict):
            continue
        results = exp.get("results")
        if not isinstance(results, dict):
            continue
        metrics = results.get("metrics")
        if not isinstance(metrics, dict):
            continue
        raw_mae = metrics.get("mae")
        raw_rmse = metrics.get("rmse")
        mae = raw_mae if _is_finite_number(raw_mae) else None
        rmse = raw_rmse if _is_finite_number(raw_rmse) else None
        if mae is None and rmse is None:
            continue
        trend.append(
            {
                "experimentId": exp.get("id"),
                "createdAt": exp.get("created_at"),
                "mae": mae,
                "rmse": rmse,
            }
        )
    trend.sort(key=lambda r: str(r.get("createdAt") or ""))
    return trend


def population_stability_index(
    reference: list[float],
    current: list[float],
    *,
    bins: int = 10,
) -> float:
    """Compute the Population Stability Index (PSI) between two distributions.

    PSI < 0.1  → stable; 0.1–0.25 → some drift; > 0.25 → significant drift.
    """
    if isinstance(bins, bool) or not isinstance(bins, int) or bins < 1:
        raise ValueError(f"bins must be a positive integer, got {bins!r}")

    ref_vals: list[float] = []
    for value in reference:
        if not _is_finite_number(value):
            raise ValueError(
                f"reference contains non-finite or non-numeric value: {value!r}"
            )
        ref_vals.append(float(value))

    cur_vals: list[float] = []
    for value in current:
        if not _is_finite_number(value):
            raise ValueError(
                f"current contains non-finite or non-numeric value: {value!r}"
            )
        cur_vals.append(float(value))

    if not ref_vals or not cur_vals:
        return 0.0

    lo = min(min(ref_vals), min(cur_vals))
    hi = max(max(ref_vals), max(cur_vals))
    if hi == lo:
        return 0.0

    span = hi - lo
    ref_counts = [0] * bins
    cur_counts = [0] * bins

    if math.isfinite(span) and span > 0.0:
        width = span / bins
        if width > 0.0:
            for value in ref_vals:
                idx = max(0, min(int((value - lo) / width), bins - 1))
                ref_counts[idx] += 1
            for value in cur_vals:
                idx = max(0, min(int((value - lo) / width), bins - 1))
                cur_counts[idx] += 1
        else:
            # Tiny subnormal spans where span / bins underflows to 0.0:
            # normalize by span first so (value - lo) / span stays in [0.0, 1.0].
            for value in ref_vals:
                idx = max(0, min(int(((value - lo) / span) * bins), bins - 1))
                ref_counts[idx] += 1
            for value in cur_vals:
                idx = max(0, min(int(((value - lo) / span) * bins), bins - 1))
                cur_counts[idx] += 1
    else:
        # Extreme finite float ranges (e.g. -1e308..1e308) where hi - lo overflows:
        # halve both endpoints so span stays finite without losing bin ordering.
        half_lo = lo * 0.5
        half_width = (hi * 0.5 - half_lo) / bins
        for value in ref_vals:
            idx = max(0, min(int((value * 0.5 - half_lo) / half_width), bins - 1))
            ref_counts[idx] += 1
        for value in cur_vals:
            idx = max(0, min(int((value * 0.5 - half_lo) / half_width), bins - 1))
            cur_counts[idx] += 1

    n_ref = len(ref_vals)
    n_cur = len(cur_vals)
    terms: list[float] = []
    for ref_c, cur_c in zip(ref_counts, cur_counts, strict=True):
        ref_pct = max(ref_c / n_ref, 1e-6)
        cur_pct = max(cur_c / n_cur, 1e-6)
        terms.append((cur_pct - ref_pct) * math.log(cur_pct / ref_pct))

    return round(math.fsum(terms), 4)


def drift_verdict(psi: float) -> str:
    """Return a human-readable drift verdict based on PSI."""
    if not _is_finite_number(psi):
        raise ValueError(f"psi must be a finite number, got {psi!r}")
    if psi < 0.1:
        return "stable"
    if psi < 0.25:
        return "warning"
    return "drift"


def compute_drift_report(
    experiment: dict[str, Any],
    historical_experiments: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute a drift + accuracy-trend report for a completed forecasting experiment.

    Args:
        experiment: The target experiment dict (must include ``results``).
        historical_experiments: Previous experiments by the same user on
            the same dataset/algorithm (for accuracy-trend context).

    Returns:
        ``{accuracyTrend, psi, driftVerdict, message}``
    """
    safe_history = (
        list(historical_experiments) if isinstance(historical_experiments, list) else []
    )
    trend = accuracy_trend(safe_history + [experiment])
    results = experiment.get("results") if isinstance(experiment, dict) else None
    forecast_rows = results.get("forecastRows") if isinstance(results, dict) else None

    # Compute PSI on finite paired residuals (forecasted - actual) if we have enough data.
    psi = 0.0
    verdict = "stable"
    message = "Not enough data for drift analysis."
    if isinstance(forecast_rows, list):
        residuals: list[float] = []
        for row in forecast_rows:
            if not isinstance(row, dict):
                continue
            actual_val = row.get("actual")
            if "forecasted" in row and row["forecasted"] is not None:
                forecast_val = row["forecasted"]
            else:
                forecast_val = row.get("forecast")
            if not _is_finite_number(actual_val) or not _is_finite_number(forecast_val):
                continue
            residual = float(forecast_val) - float(actual_val)
            if math.isfinite(residual):
                residuals.append(residual)

        if len(residuals) >= 20:
            # Use the first half vs second half as "reference" vs "current" —
            # a simple temporal drift check without needing an external reference.
            half = len(residuals) // 2
            psi = population_stability_index(residuals[:half], residuals[half:])
            verdict = drift_verdict(psi)
            message = {
                "stable": "Residual distribution is stable across the validation window.",
                "warning": "Residual distribution shows some shift — consider retraining.",
                "drift": "Significant residual drift detected — model may need retraining.",
            }[verdict]

    return {
        "accuracyTrend": trend,
        "psi": psi,
        "driftVerdict": verdict,
        "message": message,
    }
