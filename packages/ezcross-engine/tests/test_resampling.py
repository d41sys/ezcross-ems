"""Tests for time series resampling (Phase 4)."""

from __future__ import annotations

import pandas as pd
import pytest

from ezcross_engine.forecasting.resampling import (
    ResamplingError,
    calculate_resampling_factor,
    resample_timeseries,
)


def test_resample_identity_no_op() -> None:
    """Resampling to same resolution should be a no-op."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=4, freq="60min"),
        "load": [100, 110, 120, 130],
    })

    resampled = resample_timeseries(
        df, "DateTime", ["load"], from_resolution_minutes=60, to_resolution_minutes=60
    )

    assert len(resampled) == len(df)
    pd.testing.assert_frame_equal(resampled, df)


def test_resample_downsample_15min_to_60min() -> None:
    """Downsample from 15min to 60min (aggregate 4 values)."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=4, freq="15min"),
        "load": [100, 110, 120, 130],
    })

    resampled = resample_timeseries(
        df, "DateTime", ["load"], from_resolution_minutes=15, to_resolution_minutes=60
    )

    assert len(resampled) == 1
    assert resampled["load"].iloc[0] == 115.0  # Mean of [100, 110, 120, 130]


def test_resample_downsample_30min_to_60min() -> None:
    """Downsample from 30min to 60min (aggregate 2 values)."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=4, freq="30min"),
        "load": [100, 120, 140, 160],
    })

    resampled = resample_timeseries(
        df, "DateTime", ["load"], from_resolution_minutes=30, to_resolution_minutes=60
    )

    assert len(resampled) == 2
    assert resampled["load"].iloc[0] == 110.0  # Mean of [100, 120]
    assert resampled["load"].iloc[1] == 150.0  # Mean of [140, 160]


def test_resample_upsample_60min_to_15min() -> None:
    """Upsample from 60min to 15min (forward-fill)."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=2, freq="60min"),
        "load": [100, 200],
    })

    resampled = resample_timeseries(
        df, "DateTime", ["load"], from_resolution_minutes=60, to_resolution_minutes=15
    )

    assert len(resampled) == 5  # 2 original + 3 intermediate
    assert resampled["load"].iloc[0] == 100.0  # Original
    assert resampled["load"].iloc[1] == 100.0  # Forward-filled
    assert resampled["load"].iloc[2] == 100.0  # Forward-filled
    assert resampled["load"].iloc[3] == 100.0  # Forward-filled
    assert resampled["load"].iloc[4] == 200.0  # Original


def test_resample_multiple_columns() -> None:
    """Resample multiple value columns simultaneously."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=4, freq="15min"),
        "load": [100, 110, 120, 130],
        "temp": [20, 21, 22, 23],
    })

    resampled = resample_timeseries(
        df,
        "DateTime",
        ["load", "temp"],
        from_resolution_minutes=15,
        to_resolution_minutes=60,
    )

    assert len(resampled) == 1
    assert resampled["load"].iloc[0] == 115.0
    assert resampled["temp"].iloc[0] == 21.5


def test_resample_rejects_incompatible_factors() -> None:
    """Reject resolutions that are not clean multiples."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=4, freq="17min"),
        "load": [100, 110, 120, 130],
    })

    with pytest.raises(ResamplingError, match="target resolution must be a multiple"):
        resample_timeseries(
            df, "DateTime", ["load"], from_resolution_minutes=17, to_resolution_minutes=60
        )


def test_resample_rejects_negative_resolutions() -> None:
    """Reject negative or zero resolutions."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=4, freq="60min"),
        "load": [100, 110, 120, 130],
    })

    with pytest.raises(ResamplingError, match="Resolutions must be positive"):
        resample_timeseries(
            df, "DateTime", ["load"], from_resolution_minutes=-60, to_resolution_minutes=60
        )


def test_resample_auto_detects_downsample() -> None:
    """Auto method should detect downsampling."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=4, freq="15min"),
        "load": [100, 110, 120, 130],
    })

    resampled = resample_timeseries(
        df,
        "DateTime",
        ["load"],
        from_resolution_minutes=15,
        to_resolution_minutes=60,
        method="auto",
    )

    assert len(resampled) == 1  # Downsampled


def test_resample_auto_detects_upsample() -> None:
    """Auto method should detect upsampling."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=2, freq="60min"),
        "load": [100, 200],
    })

    resampled = resample_timeseries(
        df,
        "DateTime",
        ["load"],
        from_resolution_minutes=60,
        to_resolution_minutes=15,
        method="auto",
    )

    assert len(resampled) == 5  # Upsampled


def test_resample_converts_time_column_to_datetime() -> None:
    """Handle string datetime columns."""
    df = pd.DataFrame({
        "DateTime": ["2026-01-01 00:00", "2026-01-01 00:15", "2026-01-01 00:30", "2026-01-01 00:45"],
        "load": [100, 110, 120, 130],
    })

    resampled = resample_timeseries(
        df, "DateTime", ["load"], from_resolution_minutes=15, to_resolution_minutes=60
    )

    assert len(resampled) == 1
    assert pd.api.types.is_datetime64_any_dtype(resampled["DateTime"])


def test_calculate_resampling_factor_downsample() -> None:
    """Calculate factor for downsampling."""
    factor = calculate_resampling_factor(15, 60)
    assert factor == 0.25  # 15 / 60


def test_calculate_resampling_factor_upsample() -> None:
    """Calculate factor for upsampling."""
    factor = calculate_resampling_factor(60, 15)
    assert factor == 4.0  # 60 / 15


def test_calculate_resampling_factor_identity() -> None:
    """Calculate factor for same resolution."""
    factor = calculate_resampling_factor(60, 60)
    assert factor == 1.0


def test_resample_preserves_timezone() -> None:
    """Resampling should preserve timezone information."""
    df = pd.DataFrame({
        "DateTime": pd.date_range("2026-01-01", periods=4, freq="15min", tz="UTC"),
        "load": [100, 110, 120, 130],
    })

    resampled = resample_timeseries(
        df, "DateTime", ["load"], from_resolution_minutes=15, to_resolution_minutes=60
    )

    assert resampled["DateTime"].dt.tz is not None
