"""Proper scoring rules for probabilistic forecasts.

GEFCom-style evaluation: pinball (quantile) loss, an empirical CRPS
approximation from a quantile fan, and prediction-interval coverage. These
complement the point metrics (MAE/RMSE/MAPE/R²) computed in the workflow.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from typing import Any, SupportsFloat, SupportsIndex

# Block bootstrap: resample whole blocks so day/week autocorrelation stays inside
# each draw (weekly blocks, as in the Innova day-ahead studies).
BOOTSTRAP_BLOCK_DAYS = 7
_BOOTSTRAP_DRAWS = 2000
_BOOTSTRAP_SEED = 0


def _is_bool(value: object) -> bool:
    if isinstance(value, bool):
        return True
    dtype = getattr(value, "dtype", None)
    return getattr(dtype, "kind", None) == "b"


def _as_finite_float(value: object, *, name: str) -> float:
    if _is_bool(value) or not isinstance(value, SupportsFloat):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _validate_series(values: Sequence[float], *, name: str) -> list[float]:
    return [_as_finite_float(item, name=name) for item in values]


def _validate_int(value: object, *, name: str, minimum: int | None = None) -> int:
    if _is_bool(value) or not isinstance(value, SupportsIndex):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    result = int(value)
    if minimum is not None and result < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {result}")
    return result


def _validate_quantile_level(level: object) -> float:
    q = _as_finite_float(level, name="quantile level")
    if not (0.0 < q < 1.0):
        raise ValueError(f"quantile level must be in (0, 1), got {q}")
    return q


def _validate_quantiles(
    actual: list[float],
    quantiles: Mapping[float, Sequence[float]],
) -> list[tuple[float, list[float]]]:
    parsed: list[tuple[float, list[float]]] = []
    for level, predicted in quantiles.items():
        q = _validate_quantile_level(level)
        preds = _validate_series(predicted, name=f"quantiles[{level!r}]")
        if len(preds) != len(actual):
            raise ValueError(
                f"quantiles[{level!r}] length ({len(preds)}) "
                f"does not match actual length ({len(actual)})"
            )
        parsed.append((q, preds))
    return parsed


def _pinball_loss_raw(
    actual: list[float],
    parsed_quantiles: list[tuple[float, list[float]]],
) -> float:
    if not parsed_quantiles or not actual:
        return 0.0
    level_means = [
        math.fsum(
            max(level * (observed - q), (level - 1.0) * (observed - q))
            for observed, q in zip(actual, predicted, strict=True)
        )
        / len(actual)
        for level, predicted in parsed_quantiles
    ]
    return math.fsum(level_means) / len(level_means)


def point_metrics(
    actual: Sequence[float],
    forecasted: Sequence[float],
) -> dict[str, float]:
    """Standard point-forecast error metrics (MAE, RMSE, MAPE %, R², sMAPE %)."""
    obs = _validate_series(actual, name="actual")
    preds = _validate_series(forecasted, name="forecasted")
    if len(obs) != len(preds):
        raise ValueError(
            f"actual length ({len(obs)}) does not match "
            f"forecasted length ({len(preds)})"
        )
    if not obs:
        return {"mae": 0.0, "rmse": 0.0, "mape": 0.0, "r2": 0.0, "smape": 0.0}

    n = len(obs)
    errors = [pred - observed for pred, observed in zip(preds, obs, strict=True)]
    mae = math.fsum(abs(error) for error in errors) / n
    rms_residual = math.hypot(*errors)
    rmse = rms_residual / math.sqrt(n)
    mean_actual = math.fsum(obs) / n
    rms_total = math.hypot(*(observed - mean_actual for observed in obs))

    mape_values = [
        abs(error) / abs(observed)
        for error, observed in zip(errors, obs, strict=True)
        if abs(observed) > 1e-9
    ]
    mape = (math.fsum(mape_values) / len(mape_values) * 100.0) if mape_values else 0.0
    # sMAPE: symmetric MAPE using average of absolute values in denominator
    smape_values = [
        200.0 * abs(error) / (abs(observed) + abs(pred))
        for error, observed, pred in zip(errors, obs, preds, strict=True)
        if (abs(observed) + abs(pred)) > 1e-9
    ]
    smape = (math.fsum(smape_values) / len(smape_values)) if smape_values else 0.0
    if rms_total <= 1e-6:
        r2 = 1.0 if rms_residual <= 1e-6 else 0.0
    else:
        ratio = rms_residual / rms_total
        r2 = 0.0 if ratio >= 1.0 else 1.0 - ratio * ratio

    return {
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "mape": round(mape, 4),
        "r2": round(max(0.0, min(1.0, r2)), 4),
        "smape": round(smape, 4),
    }


def pinball_loss(
    actual: Sequence[float],
    quantiles: Mapping[float, Sequence[float]],
) -> float:
    """Mean pinball loss averaged over all requested quantile levels."""
    obs = _validate_series(actual, name="actual")
    parsed = _validate_quantiles(obs, quantiles)
    return round(_pinball_loss_raw(obs, parsed), 4)


def crps_from_quantiles(
    actual: Sequence[float],
    quantiles: Mapping[float, Sequence[float]],
) -> float:
    """Approximate CRPS as twice the mean pinball over a quantile grid.

    With a dense, evenly spaced quantile grid this converges to CRPS. Coarse
    (< 5 levels) fans make it a rough estimate — treat it as indicative.
    """
    obs = _validate_series(actual, name="actual")
    parsed = _validate_quantiles(obs, quantiles)
    if len(parsed) < 2 or not obs:
        return 0.0
    return round(2.0 * _pinball_loss_raw(obs, parsed), 4)


def weighted_quantile_loss(
    actual: Sequence[float],
    quantiles: Mapping[float, Sequence[float]],
) -> float:
    """Mean weighted quantile loss (GluonTS ``mean_wQuantileLoss``).

    Per level: ``2 * Σ pinball / Σ |actual|``; averaged over levels. Scale-free,
    so it compares across targets. ``0.0`` when actuals sum to zero.
    """
    obs = _validate_series(actual, name="actual")
    parsed = _validate_quantiles(obs, quantiles)
    if not parsed or not obs:
        return 0.0
    scale = math.fsum(abs(observed) for observed in obs)
    if scale <= 1e-12:
        return 0.0
    losses: list[float] = []
    for level, predicted in parsed:
        total = math.fsum(
            max(level * (observed - q), (level - 1.0) * (observed - q))
            for observed, q in zip(obs, predicted, strict=True)
        )
        losses.append(2.0 * total / scale)
    return round(math.fsum(losses) / len(losses), 4)


def interval_coverage(
    actual: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
) -> float:
    """Empirical fraction of actuals inside the [lower, upper] band (0–1)."""
    obs = _validate_series(actual, name="actual")
    lo_vals = _validate_series(lower, name="lower")
    hi_vals = _validate_series(upper, name="upper")
    if len(obs) != len(lo_vals) or len(obs) != len(hi_vals):
        raise ValueError(
            f"actual ({len(obs)}), lower ({len(lo_vals)}), and upper ({len(hi_vals)}) "
            "must have identical lengths"
        )
    if any(lo > hi for lo, hi in zip(lo_vals, hi_vals, strict=True)):
        raise ValueError("lower bound must not exceed upper bound")
    if not obs:
        return 0.0
    inside = sum(
        1
        for observed, lo, hi in zip(obs, lo_vals, hi_vals, strict=True)
        if lo <= observed <= hi
    )
    return round(inside / len(obs), 4)


def probabilistic_metrics(
    actual: Sequence[float],
    quantiles: Mapping[float, Sequence[float]],
) -> dict[str, float]:
    """Bundle pinball, CRPS, weighted quantile loss and (p10/p90) coverage."""
    obs = _validate_series(actual, name="actual")
    parsed = _validate_quantiles(obs, quantiles)
    if not parsed:
        return {}
    raw_pinball = _pinball_loss_raw(obs, parsed)
    metrics: dict[str, float] = {
        "pinball": round(raw_pinball, 4),
        "crps": round(2.0 * raw_pinball, 4) if len(parsed) >= 2 and obs else 0.0,
        "wql": weighted_quantile_loss(obs, quantiles),
    }
    by_level = dict(parsed)
    if 0.1 in by_level and 0.9 in by_level:
        metrics["coverage"] = interval_coverage(obs, by_level[0.1], by_level[0.9])
    return metrics


def baseline_comparison(
    actual: Sequence[float],
    forecasted: Sequence[float],
    baseline: Sequence[float | None],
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
    obs = _validate_series(actual, name="actual")
    preds = _validate_series(forecasted, name="forecasted")
    if len(obs) != len(preds) or len(obs) != len(baseline):
        raise ValueError(
            f"actual ({len(obs)}), forecasted ({len(preds)}), and baseline "
            f"({len(baseline)}) must have identical lengths"
        )
    valid_block_rows = _validate_int(block_rows, name="block_rows", minimum=1)
    valid_draws = _validate_int(draws, name="draws", minimum=1)
    valid_seed = _validate_int(seed, name="seed")

    rows: list[tuple[float, float, float]] = []
    for observed, pred, base in zip(obs, preds, baseline, strict=True):
        if base is None:
            continue
        if _is_bool(base) or not isinstance(base, SupportsFloat):
            raise ValueError(
                f"baseline values must be finite real numbers or None, got {base!r}"
            )
        base_float = float(base)
        if math.isnan(base_float):
            continue
        if math.isinf(base_float):
            raise ValueError(f"baseline must not contain infinite values, got {base!r}")
        rows.append((observed, pred, base_float))
    if not rows:
        return None
    observed_rows = [row[0] for row in rows]
    model_pred = [row[1] for row in rows]
    base_pred = [row[2] for row in rows]
    model = point_metrics(observed_rows, model_pred)
    base_metrics = point_metrics(observed_rows, base_pred)
    # Per-row loss difference; its mean is the MAE delta.
    diffs = [abs(m - o) - abs(b - o) for o, m, b in rows]
    size = len(diffs)
    block = min(valid_block_rows, size)
    starts = size - block + 1
    blocks_per_draw = math.ceil(size / block)
    rng = random.Random(valid_seed)
    means: list[float] = []
    for _ in range(valid_draws):
        chunk_sums: list[float] = []
        count = 0
        for _ in range(blocks_per_draw):
            start = rng.randrange(starts)
            chunk = diffs[start : start + block]
            chunk_sums.append(math.fsum(chunk))
            count += len(chunk)
        means.append(math.fsum(chunk_sums) / count)
    means.sort()
    low = means[int(0.025 * (valid_draws - 1))]
    high = means[int(0.975 * (valid_draws - 1))]
    delta = math.fsum(diffs) / size
    return {
        "rows": size,
        "model": model,
        "baseline": base_metrics,
        "mae_delta": round(delta, 4),
        "mae_delta_ci95": [round(low, 4), round(high, 4)],
        "significant": low > 0 or high < 0,
        "block_rows": block,
        "draws": valid_draws,
    }
