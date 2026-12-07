"""Empirical residual quantile bands for point forecasters.

A point forecaster (e.g. seasonal-naive) carries no native uncertainty.
We approximate predictive quantiles by bucketing in-sample one-season-ahead
residuals by position-in-day and adding the empirical residual quantile to
the point forecast for the matching position. This is deterministic and
needs no extra dependencies.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import SupportsFloat, SupportsIndex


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


def _validate_int(value: object, *, name: str, minimum: int) -> int:
    if _is_bool(value) or not isinstance(value, SupportsIndex):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    result = int(value)
    if result < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {result}")
    return result


def _empirical_quantile(sorted_values: list[float], level: float) -> float:
    """Linear-interpolation quantile of an already-sorted list."""
    q = _as_finite_float(level, name="level")
    if not (0.0 <= q <= 1.0):
        raise ValueError(f"quantile level must be in [0, 1], got {q}")
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = q * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    lo_val = sorted_values[lower]
    hi_val = sorted_values[upper]
    return lo_val if lo_val == hi_val else lo_val * (1.0 - weight) + hi_val * weight


def residual_quantile_bands(
    *,
    values: tuple[float, ...] | list[float],
    point: list[float],
    rows: Sequence[int],
    train_rows: int,
    rows_per_day: int,
    quantile_levels: tuple[float, ...],
    season_rows: int | None = None,
    history_start: int = 0,
) -> dict[float, list[float]]:
    """Return per-level quantile forecasts derived from train residuals.

    Args:
        values: Full target series (train + validation).
        point: Point forecast, one value per entry of ``rows``.
        rows: Row index of each ``point`` value (its position in the day).
        train_rows: Residuals come from rows before this one (fit window end).
        rows_per_day: Rows per day (bucketing period: position in the day).
        quantile_levels: Requested quantile levels in (0, 1).
        season_rows: Lag of the one-season-ahead residual (default one day).
        history_start: First row eligible for residuals (lookback window).

    Returns:
        Mapping of quantile level → list aligned with ``point``. The 0.5
        level (when requested) reproduces the point forecast exactly.
    """
    valid_rpd = _validate_int(rows_per_day, name="rows_per_day", minimum=1)
    valid_train_rows = _validate_int(train_rows, name="train_rows", minimum=0)
    if valid_train_rows > len(values):
        raise ValueError(
            f"train_rows ({valid_train_rows}) exceeds values length ({len(values)})"
        )
    valid_history_start = _validate_int(history_start, name="history_start", minimum=0)
    if valid_history_start > valid_train_rows:
        raise ValueError(
            f"history_start ({valid_history_start}) exceeds "
            f"train_rows ({valid_train_rows})"
        )
    season = (
        valid_rpd
        if season_rows is None
        else _validate_int(season_rows, name="season_rows", minimum=1)
    )

    clean_values = [_as_finite_float(v, name="values") for v in values]
    clean_point = [_as_finite_float(p, name="point") for p in point]
    clean_rows = [_validate_int(r, name="rows", minimum=0) for r in rows]
    if len(clean_point) != len(clean_rows):
        raise ValueError(
            f"point length ({len(clean_point)}) does not match "
            f"rows length ({len(clean_rows)})"
        )

    levels: list[float] = []
    seen_levels: set[float] = set()
    for raw_level in quantile_levels:
        q = _as_finite_float(raw_level, name="quantile_levels")
        if not (0.0 < q < 1.0):
            raise ValueError(f"quantile level must be in (0, 1), got {q}")
        if q in seen_levels:
            raise ValueError(f"duplicate quantile level: {q}")
        seen_levels.add(q)
        levels.append(q)

    if not levels:
        return {}

    # In-sample one-season-ahead residuals, bucketed by position in the day.
    buckets: dict[int, list[float]] = {slot: [] for slot in range(valid_rpd)}
    for index in range(max(season, valid_history_start), valid_train_rows):
        residual = clean_values[index] - clean_values[index - season]
        if not math.isfinite(residual):
            raise ValueError("Residual computation overflowed to a non-finite value")
        buckets[index % valid_rpd].append(residual)

    # Global fallback bucket for positions with no observed residuals.
    global_residuals = sorted(
        residual for slot_residuals in buckets.values() for residual in slot_residuals
    )
    sorted_buckets = {slot: sorted(items) for slot, items in buckets.items()}

    bands: dict[float, list[float]] = {level: [] for level in levels}
    for predicted, row in zip(clean_point, clean_rows, strict=True):
        slot = row % valid_rpd
        residuals = sorted_buckets.get(slot) or global_residuals
        # Centre on the median residual so the 0.5 band equals the point
        # forecast and the spread reflects error dispersion, not bias.
        median_residual = _empirical_quantile(residuals, 0.5)
        for level in levels:
            if abs(level - 0.5) < 1e-9:
                value = round(predicted, 4)
            else:
                shift = _empirical_quantile(residuals, level) - median_residual
                shifted = predicted + shift
                if not math.isfinite(shifted):
                    raise ValueError("Quantile band overflowed to a non-finite value")
                value = round(shifted, 4)
            bands[level].append(value)

    # Enforce monotonic non-crossing across levels per step.
    ordered_levels = sorted(levels)
    for offset in range(len(clean_point)):
        running = float("-inf")
        for level in ordered_levels:
            running = max(running, bands[level][offset])
            bands[level][offset] = round(running, 4)
    return bands
