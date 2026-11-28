"""Empirical residual quantile bands for point forecasters.

A point forecaster (e.g. seasonal-naive) carries no native uncertainty.
We approximate predictive quantiles by bucketing in-sample one-season-ahead
residuals by position-in-day and adding the empirical residual quantile to
the point forecast for the matching position. This is deterministic and
needs no extra dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence


def _empirical_quantile(sorted_values: list[float], level: float) -> float:
    """Linear-interpolation quantile of an already-sorted list."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = level * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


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
    if not quantile_levels:
        return {}

    # In-sample one-season-ahead residuals, bucketed by position in the day.
    season = season_rows or rows_per_day
    buckets: dict[int, list[float]] = {slot: [] for slot in range(rows_per_day)}
    for index in range(max(season, history_start), train_rows):
        residual = values[index] - values[index - season]
        buckets[index % rows_per_day].append(residual)

    # Global fallback bucket for positions with no observed residuals.
    global_residuals = sorted(
        residual for slot_residuals in buckets.values() for residual in slot_residuals
    )
    sorted_buckets = {slot: sorted(items) for slot, items in buckets.items()}

    bands: dict[float, list[float]] = {level: [] for level in quantile_levels}
    for predicted, row in zip(point, rows, strict=True):
        slot = row % rows_per_day
        residuals = sorted_buckets.get(slot) or global_residuals
        # Centre on the median residual so the 0.5 band equals the point
        # forecast and the spread reflects error dispersion, not bias.
        median_residual = _empirical_quantile(residuals, 0.5)
        for level in quantile_levels:
            if abs(level - 0.5) < 1e-9:
                bands[level].append(round(predicted, 4))
            else:
                shift = _empirical_quantile(residuals, level) - median_residual
                bands[level].append(round(predicted + shift, 4))

    # Enforce monotonic non-crossing across levels per step.
    ordered_levels = sorted(quantile_levels)
    for offset in range(len(point)):
        running = float("-inf")
        for level in ordered_levels:
            running = max(running, bands[level][offset])
            bands[level][offset] = round(running, 4)
    return bands
