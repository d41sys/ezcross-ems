"""Time series resampling utilities for resolution flexibility.

Phase 4: Enables experiments to use data at different temporal resolutions
than the model was trained on.
"""

from __future__ import annotations

import logging
from typing import SupportsIndex

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

logger = logging.getLogger(__name__)

_VALID_METHODS = frozenset({"auto", "downsample", "upsample"})


class ResamplingError(ValueError):
    """Raised when resampling cannot be performed."""


def _validate_positive_minutes(value: object, *, name: str) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, SupportsIndex):
        raise ResamplingError(
            f"Resolutions must be positive integers: {name}={value!r}"
        )
    minutes = int(value)
    if minutes <= 0:
        raise ResamplingError(f"Resolutions must be positive: {name}={minutes}")
    return minutes


def _validate_time_series(df: pd.DataFrame, time_column: str) -> pd.Series:
    if time_column not in df.columns:
        raise ResamplingError(f"Missing time column: {time_column!r}")
    series = df[time_column]
    if not pd.api.types.is_datetime64_any_dtype(series):
        if pd.api.types.is_bool_dtype(series) or pd.api.types.is_numeric_dtype(series):
            raise ResamplingError(
                f"Time column {time_column!r} must contain datetimes, "
                f"got dtype {series.dtype}"
            )
        try:
            series = pd.to_datetime(series)
        except Exception as exc:
            raise ResamplingError(
                f"Could not convert {time_column} to datetime: {exc}"
            ) from exc
    if series.isna().any():
        raise ResamplingError(
            f"Time column {time_column!r} contains missing (NaT) timestamps"
        )
    index = pd.DatetimeIndex(series)
    if not index.is_monotonic_increasing:
        raise ResamplingError(
            f"Time column {time_column!r} must be monotonically increasing"
        )
    if index.has_duplicates:
        raise ResamplingError(
            f"Time column {time_column!r} must not contain duplicate timestamps"
        )
    return series


def _validate_value_columns(df: pd.DataFrame, value_columns: list[str]) -> None:
    if isinstance(value_columns, (str, bytes)) or not value_columns:
        raise ResamplingError("value_columns must be a non-empty list of column names")
    if len(value_columns) != len(set(value_columns)):
        raise ResamplingError("value_columns must not contain duplicate column names")
    for column in value_columns:
        if column not in df.columns:
            raise ResamplingError(f"Missing value column: {column!r}")
        series = df[column]
        if pd.api.types.is_bool_dtype(series):
            raise ResamplingError(
                f"Value column {column!r} must be numeric, not boolean"
            )
        if series.dtype == object and any(
            isinstance(item, (bool, np.bool_)) for item in series
        ):
            raise ResamplingError(
                f"Value column {column!r} must be numeric, not boolean"
            )
        try:
            arr = series.to_numpy(dtype=np.float64)
        except (TypeError, ValueError) as exc:
            raise ResamplingError(
                f"Value column {column!r} must contain numeric values: {exc}"
            ) from exc
        if np.isnan(arr).any() or np.isinf(arr).any():
            raise ResamplingError(
                f"Value column {column!r} must not contain NaN or infinite values"
            )


def resample_timeseries(
    df: pd.DataFrame,
    time_column: str,
    value_columns: list[str],
    from_resolution_minutes: int,
    to_resolution_minutes: int,
    method: str = "auto",
) -> pd.DataFrame:
    """Resample time series data to target resolution.

    Supports both downsampling (higher → lower frequency, e.g. 15min → 60min)
    and upsampling (lower → higher frequency, e.g. 60min → 15min).

    Args:
        df: DataFrame with time series data
        time_column: Name of datetime column
        value_columns: Numeric columns to resample
        from_resolution_minutes: Current data resolution
        to_resolution_minutes: Target model resolution
        method: "downsample", "upsample", or "auto" (detect automatically)

    Returns:
        Resampled DataFrame with target resolution

    Raises:
        ResamplingError: If resolutions are incompatible or resampling fails

    Example:
        >>> df = pd.DataFrame({
        ...     "DateTime": pd.date_range("2026-01-01", periods=4, freq="15min"),
        ...     "load": [100, 110, 120, 130]
        ... })
        >>> resampled = resample_timeseries(
        ...     df, "DateTime", ["load"],
        ...     from_resolution_minutes=15, to_resolution_minutes=60,
        ... )
        >>> len(resampled)
        1
    """
    if not isinstance(method, str) or method not in _VALID_METHODS:
        raise ResamplingError(
            f"Invalid resampling method: {method}. "
            "Must be 'downsample', 'upsample', or 'auto'"
        )

    from_minutes, to_minutes = _validate_resolution_compatibility(
        from_resolution_minutes, to_resolution_minutes
    )

    if not isinstance(df, pd.DataFrame) or df.empty:
        raise ResamplingError("Cannot resample an empty DataFrame")

    _validate_value_columns(df, value_columns)
    time_series = _validate_time_series(df, time_column)

    if from_minutes == to_minutes:
        return df.copy()

    # Determine resampling direction and reject contradictory explicit methods
    if method == "auto":
        resolved_method = "downsample" if from_minutes < to_minutes else "upsample"
    elif method == "downsample" and from_minutes > to_minutes:
        raise ResamplingError(
            f"Cannot downsample from {from_minutes}min to {to_minutes}min: "
            "target resolution is finer than source resolution"
        )
    elif method == "upsample" and from_minutes < to_minutes:
        raise ResamplingError(
            f"Cannot upsample from {from_minutes}min to {to_minutes}min: "
            "target resolution is coarser than source resolution"
        )
    else:
        resolved_method = method

    work = df.copy()
    work[time_column] = time_series
    df_indexed = work.set_index(time_column)

    if resolved_method == "downsample":
        resampled = _downsample(df_indexed, value_columns, to_minutes, from_minutes)
    else:
        resampled = _upsample(df_indexed, value_columns, to_minutes, from_minutes)

    resampled = resampled.reset_index()

    logger.info(
        f"Resampled {len(df)} rows ({from_minutes}min) "
        f"to {len(resampled)} rows ({to_minutes}min) "
        f"using {resolved_method}"
    )

    return resampled


def _validate_resolution_compatibility(
    from_minutes: int, to_minutes: int
) -> tuple[int, int]:
    """Validate that resolutions are compatible (clean multiples)."""
    valid_from = _validate_positive_minutes(from_minutes, name="from")
    valid_to = _validate_positive_minutes(to_minutes, name="to")

    if valid_from == valid_to:
        return valid_from, valid_to

    if valid_from < valid_to:
        if valid_to % valid_from != 0:
            raise ResamplingError(
                f"Cannot downsample {valid_from}min to {valid_to}min: "
                "target resolution must be a multiple of source resolution"
            )
    elif valid_from % valid_to != 0:
        raise ResamplingError(
            f"Cannot upsample {valid_from}min to {valid_to}min: "
            "source resolution must be a multiple of target resolution"
        )
    return valid_from, valid_to


def _downsample(
    df: pd.DataFrame,
    value_columns: list[str],
    to_minutes: int,
    from_minutes: int,
) -> pd.DataFrame:
    """Downsample time series (higher → lower frequency).

    Uses aggregation (mean) to reduce temporal granularity.
    Example: 15min → 60min (4 values → 1 value)
    """
    del from_minutes
    freq_str = f"{to_minutes}min"
    resampled = df[value_columns].resample(freq_str).mean()
    return resampled.dropna()


def _upsample(
    df: pd.DataFrame,
    value_columns: list[str],
    to_minutes: int,
    from_minutes: int,
) -> pd.DataFrame:
    """Upsample time series (lower → higher frequency).

    Uses forward-fill interpolation to increase temporal granularity.
    Example: 60min → 15min (1 value → 4 values)
    """
    del from_minutes
    freq_str = f"{to_minutes}min"
    return df[value_columns].resample(freq_str).ffill()


def calculate_resampling_factor(from_minutes: int, to_minutes: int) -> float:
    """Calculate resampling ratio ``from_minutes / to_minutes``.

    Returns:
        < 1.0 for downsampling (15min → 60min = 0.25)
        > 1.0 for upsampling (60min → 15min = 4.0)
        1.0 for no resampling
    """
    valid_from = _validate_positive_minutes(from_minutes, name="from")
    valid_to = _validate_positive_minutes(to_minutes, name="to")
    return valid_from / valid_to
