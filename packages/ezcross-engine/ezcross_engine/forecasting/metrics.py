"""Proper scoring rules for probabilistic forecasts.

GEFCom-style evaluation: pinball (quantile) loss, an empirical CRPS
approximation from a quantile fan, and prediction-interval coverage. These
complement the point metrics (MAE/RMSE/MAPE/R²) computed in the workflow.
"""

from __future__ import annotations

import math
import random
from typing import Any

# Block bootstrap: resample whole blocks so day/week autocorrelation stays inside
# each draw (weekly blocks, as in the Innova day-ahead studies).
BOOTSTRAP_BLOCK_DAYS = 7
_BOOTSTRAP_DRAWS = 2000
_BOOTSTRAP_SEED = 0


def point_metrics(
    actual: list[float],
    forecasted: list[float],
) -> dict[str, float]:
    """Standard point-forecast error metrics (MAE, RMSE, MAPE %, R², sMAPE %)."""
    if not actual:
        return {"mae": 0.0, "rmse": 0.0, "mape": 0.0, "r2": 0.0, "smape": 0.0}
    errors = [
        pred - observed for pred, observed in zip(forecasted, actual, strict=True)
    ]
    abs_errors = [abs(error) for error in errors]
    sq_errors = [error * error for error in errors]
    mean_actual = sum(actual) / len(actual)
    total_variance = sum((observed - mean_actual) ** 2 for observed in actual)
    residual_variance = sum(sq_errors)

    mae = sum(abs_errors) / len(abs_errors)
    rmse = math.sqrt(sum(sq_errors) / len(sq_errors))
    mape_values = [
        abs(error) / abs(observed)
        for error, observed in zip(errors, actual, strict=True)
        if abs(observed) > 1e-9
    ]
    mape = (sum(mape_values) / len(mape_values) * 100.0) if mape_values else 0.0
    # sMAPE: symmetric MAPE using average of absolute values in denominator
    smape_values = [
        200.0 * abs(error) / (abs(observed) + abs(pred))
        for error, observed, pred in zip(errors, actual, forecasted, strict=True)
        if (abs(observed) + abs(pred)) > 1e-9
    ]
    smape = (sum(smape_values) / len(smape_values)) if smape_values else 0.0
    r2 = 1.0 if total_variance <= 1e-12 else 1.0 - residual_variance / total_variance

    return {
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "mape": round(mape, 4),
        "r2": round(max(0.0, min(1.0, r2)), 4),
        "smape": round(smape, 4),
    }


def pinball_loss(
    actual: list[float],
    quantiles: dict[float, list[float]],
) -> float:
    """Mean pinball loss averaged over all requested quantile levels."""
    if not quantiles or not actual:
        return 0.0
    total = 0.0
    count = 0
    for level, predicted in quantiles.items():
        for observed, q in zip(actual, predicted, strict=False):
            error = observed - q
            total += max(level * error, (level - 1.0) * error)
            count += 1
    return round(total / count, 4) if count else 0.0


def crps_from_quantiles(
    actual: list[float],
    quantiles: dict[float, list[float]],
) -> float:
    """Approximate CRPS as twice the mean pinball over a quantile grid.

    With a dense, evenly spaced quantile grid this converges to CRPS. Coarse
    (< 5 levels) fans make it a rough estimate — treat it as indicative.
    """
    if len(quantiles) < 2 or not actual:
        return 0.0
    return round(2.0 * pinball_loss(actual, quantiles), 4)


def weighted_quantile_loss(
    actual: list[float],
    quantiles: dict[float, list[float]],
) -> float:
    """Mean weighted quantile loss (GluonTS ``mean_wQuantileLoss``).

    Per level: ``2 * Σ pinball / Σ |actual|``; averaged over levels. Scale-free,
    so it compares across targets. ``0.0`` when actuals sum to zero.
    """
    if not quantiles or not actual:
        return 0.0
    scale = sum(abs(observed) for observed in actual)
    if scale <= 1e-12:
        return 0.0
    losses: list[float] = []
    for level, predicted in quantiles.items():
        total = 0.0
        for observed, q in zip(actual, predicted, strict=False):
            error = observed - q
            total += max(level * error, (level - 1.0) * error)
        losses.append(2.0 * total / scale)
    return round(sum(losses) / len(losses), 4)


def interval_coverage(
    actual: list[float],
    lower: list[float],
    upper: list[float],
) -> float:
    """Empirical fraction of actuals inside the [lower, upper] band (0–1)."""
    if not actual:
        return 0.0
    inside = sum(
        1
        for observed, lo, hi in zip(actual, lower, upper, strict=False)
        if lo <= observed <= hi
    )
    return round(inside / len(actual), 4)


def probabilistic_metrics(
    actual: list[float],
    quantiles: dict[float, list[float]],
) -> dict[str, float]:
    """Bundle pinball, CRPS, weighted quantile loss and (p10/p90) coverage."""
    if not quantiles:
        return {}
    metrics: dict[str, float] = {
        "pinball": pinball_loss(actual, quantiles),
        "crps": crps_from_quantiles(actual, quantiles),
        "wql": weighted_quantile_loss(actual, quantiles),
    }
    if 0.1 in quantiles and 0.9 in quantiles:
        metrics["coverage"] = interval_coverage(
            actual, quantiles[0.1], quantiles[0.9]
        )
    return metrics


def baseline_comparison(
    actual: list[float],
    forecasted: list[float],
    baseline: list[float | None],
    *,
    block_rows: int,
    draws: int = _BOOTSTRAP_DRAWS,
    seed: int = _BOOTSTRAP_SEED,
) -> dict[str, Any] | None:
    """Score an external baseline on the model's scored rows and compare MAE.

    Only rows where the baseline is present are used, for both the model and
    the baseline, so the two are scored on identical hours. ``mae_delta`` is
    model minus baseline (negative = model better). The 95 % interval comes
    from a moving-block bootstrap over contiguous ``block_rows`` blocks;
    ``significant`` means the interval excludes zero. Returns ``None`` when no
    row has a baseline value.
    """
    rows = [
        (observed, pred, float(base))
        for observed, pred, base in zip(actual, forecasted, baseline, strict=True)
        if base is not None and math.isfinite(float(base))
    ]
    if not rows:
        return None
    observed = [row[0] for row in rows]
    model_pred = [row[1] for row in rows]
    base_pred = [row[2] for row in rows]
    model = point_metrics(observed, model_pred)
    base = point_metrics(observed, base_pred)
    # Per-row loss difference; its mean is the MAE delta.
    diffs = [abs(m - o) - abs(b - o) for o, m, b in rows]
    size = len(diffs)
    block = max(1, min(block_rows, size))
    starts = size - block + 1
    blocks_per_draw = math.ceil(size / block)
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(draws):
        total = 0.0
        count = 0
        for _ in range(blocks_per_draw):
            start = rng.randrange(starts)
            chunk = diffs[start : start + block]
            total += sum(chunk)
            count += len(chunk)
        means.append(total / count)
    means.sort()
    low = means[int(0.025 * (draws - 1))]
    high = means[int(0.975 * (draws - 1))]
    delta = sum(diffs) / size
    return {
        "rows": size,
        "model": model,
        "baseline": base,
        "mae_delta": round(delta, 4),
        "mae_delta_ci95": [round(low, 4), round(high, 4)],
        "significant": low > 0 or high < 0,
        "block_rows": block,
        "draws": draws,
    }
