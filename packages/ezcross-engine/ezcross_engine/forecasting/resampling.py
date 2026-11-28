"""Time series resampling utilities for resolution flexibility.

Phase 4: Enables experiments to use data at different temporal resolutions
than the model was trained on.
"""

from __future__ import annotations

import logging

import pandas as pd

logger = logging.getLogger(__name__)


class ResamplingError(ValueError):
    """Raised when resampling cannot be performed."""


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
        ...     df, "DateTime", ["load"], from_resolution_minutes=15, to_resolution_minutes=60
        ... )
        >>> len(resampled)
        1
    """
    if from_resolution_minutes == to_resolution_minutes:
        # No resampling needed
        return df.copy()

    # Validate compatible resolutions (must be clean multiples)
    _validate_resolution_compatibility(from_resolution_minutes, to_resolution_minutes)

    # Determine resampling direction
    if method == "auto":
        if from_resolution_minutes < to_resolution_minutes:
            method = "downsample"
        else:
            method = "upsample"

    # Ensure time column is datetime
    if not pd.api.types.is_datetime64_any_dtype(df[time_column]):
        try:
            df = df.copy()
            df[time_column] = pd.to_datetime(df[time_column])
        except Exception as exc:
            raise ResamplingError(
                f"Could not convert {time_column} to datetime: {exc}"
            ) from exc

    # Set time column as index for resampling
    df_indexed = df.set_index(time_column)

    # Perform resampling
    if method == "downsample":
        resampled = _downsample(
            df_indexed, value_columns, to_resolution_minutes, from_resolution_minutes
        )
    elif method == "upsample":
        resampled = _upsample(
            df_indexed, value_columns, to_resolution_minutes, from_resolution_minutes
        )
    else:
        raise ResamplingError(
            f"Invalid resampling method: {method}. Must be 'downsample', 'upsample', or 'auto'"
        )

    # Reset index to restore time column
    resampled = resampled.reset_index()

    logger.info(
        f"Resampled {len(df)} rows ({from_resolution_minutes}min) "
        f"to {len(resampled)} rows ({to_resolution_minutes}min) "
        f"using {method}"
    )

    return resampled


def _validate_resolution_compatibility(
    from_minutes: int, to_minutes: int
) -> None:
    """Validate that resolutions are compatible (clean multiples)."""
    if from_minutes <= 0 or to_minutes <= 0:
        raise ResamplingError(
            f"Resolutions must be positive: from={from_minutes}, to={to_minutes}"
        )

    # Check if one is a clean multiple of the other
    if from_minutes < to_minutes:
        # Downsampling: to_minutes must be divisible by from_minutes
        if to_minutes % from_minutes != 0:
            raise ResamplingError(
                f"Cannot downsample {from_minutes}min to {to_minutes}min: "
                f"target resolution must be a multiple of source resolution"
            )
    else:
        # Upsampling: from_minutes must be divisible by to_minutes
        if from_minutes % to_minutes != 0:
            raise ResamplingError(
                f"Cannot upsample {from_minutes}min to {to_minutes}min: "
                f"source resolution must be a multiple of target resolution"
            )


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
    freq_str = f"{to_minutes}min"

    # Aggregate using mean (appropriate for most energy data)
    # For cumulative data (e.g., energy consumption), sum would be appropriate
    # Here we default to mean as it works for both instantaneous (load, temp)
    # and averaged values (solar radiation)
    resampled = df[value_columns].resample(freq_str).mean()

    # Drop any NaN rows (incomplete windows at boundaries)
    resampled = resampled.dropna()

    return resampled


def _upsample(
    df: pd.DataFrame,
    value_columns: list[str],
    to_minutes: int,
    from_minutes: int,
) -> pd.DataFrame:
    """Upsample time series (lower → higher frequency).

    Uses forward-fill interpolation to increase temporal granularity.
    Example: 60min → 15min (1 value → 4 values)

    Note: This creates synthetic intermediate points. Use cautiously
    for forecasting as it doesn't add real information.
    """
    freq_str = f"{to_minutes}min"

    # Resample to higher frequency and forward-fill
    # Forward-fill is conservative: repeats last known value
    # Alternative: linear interpolation (more synthetic but smoother)
    resampled = df[value_columns].resample(freq_str).ffill()

    return resampled


def calculate_resampling_factor(
    from_minutes: int, to_minutes: int
) -> float:
    """Calculate resampling factor.

    Returns:
        > 1.0 for downsampling (15min → 60min = 4.0)
        < 1.0 for upsampling (60min → 15min = 0.25)
        1.0 for no resampling
    """
    return from_minutes / to_minutes
