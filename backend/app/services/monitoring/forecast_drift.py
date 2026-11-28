"""Forecast accuracy-trend and input data-drift detection.

All functions are pure (no DB, no I/O) so they can be unit-tested without
any infrastructure. The endpoint in experiments.py calls these and persists
nothing — drift is computed on-demand from stored experiment results.
"""

from __future__ import annotations

import math
from typing import Any


def _mae(actual: list[float], forecasted: list[float]) -> float:
    if not actual:
        return 0.0
    return round(
        sum(abs(a - f) for a, f in zip(actual, forecasted, strict=False)) / len(actual),
        4,
    )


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
        results = exp.get("results") or {}
        metrics = results.get("metrics") or {}
        mae = metrics.get("mae")
        rmse = metrics.get("rmse")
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
    if not reference or not current:
        return 0.0

    lo = min(min(reference), min(current))
    hi = max(max(reference), max(current))
    if hi == lo:
        return 0.0

    width = (hi - lo) / bins
    ref_counts = [0] * bins
    cur_counts = [0] * bins

    for value in reference:
        idx = min(int((value - lo) / width), bins - 1)
        ref_counts[idx] += 1
    for value in current:
        idx = min(int((value - lo) / width), bins - 1)
        cur_counts[idx] += 1

    n_ref = len(reference)
    n_cur = len(current)
    psi = 0.0
    for ref_c, cur_c in zip(ref_counts, cur_counts, strict=True):
        ref_pct = max(ref_c / n_ref, 1e-6)
        cur_pct = max(cur_c / n_cur, 1e-6)
        psi += (cur_pct - ref_pct) * math.log(cur_pct / ref_pct)

    return round(psi, 4)


def drift_verdict(psi: float) -> str:
    """Return a human-readable drift verdict based on PSI."""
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
    trend = accuracy_trend(historical_experiments + [experiment])
    results = experiment.get("results") or {}
    forecast_rows = results.get("forecastRows") or []

    # Compute PSI on residuals (forecasted - actual) if we have enough data.
    psi = 0.0
    verdict = "stable"
    message = "Not enough data for drift analysis."
    if len(forecast_rows) >= 20:
        actuals = [
            float(r["actual"])
            for r in forecast_rows
            if isinstance(r.get("actual"), (int, float))
        ]
        forecasted = [
            float(r.get("forecasted", r.get("forecast", 0)))
            for r in forecast_rows
            if isinstance(r.get("actual"), (int, float))
        ]
        residuals = [f - a for f, a in zip(forecasted, actuals, strict=False)]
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
