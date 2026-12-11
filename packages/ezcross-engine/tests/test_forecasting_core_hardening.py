"""Hardening tests for core ezcross-engine forecasting utilities and baselines."""

from __future__ import annotations

import math
import sys
from datetime import date
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
import pytest

from ezcross_engine.forecasting.calendar_features import (
    _builtin_nl_holidays,
    calendar_covariates,
    computed_calendar_covariates,
    dutch_holidays,
    solar_elevation_degrees,
)
from ezcross_engine.forecasting.forecasters.base import ForecastContext
from ezcross_engine.forecasting.forecasters.residual_bands import (
    _empirical_quantile,
    residual_quantile_bands,
)
from ezcross_engine.forecasting.forecasters.seasonal_naive import (
    SeasonalNaiveForecaster,
    _block_seasonal_point,
)
from ezcross_engine.forecasting.inference_validation import (
    InferenceConfigError,
    validate_inference_config,
)
from ezcross_engine.forecasting.issue_windows import (
    issue_lead_hours,
    plan_issue_windows,
)
from ezcross_engine.forecasting.metrics import (
    baseline_comparison,
    crps_from_quantiles,
    interval_coverage,
    pinball_loss,
    point_metrics,
    probabilistic_metrics,
    weighted_quantile_loss,
)
from ezcross_engine.forecasting.resampling import (
    ResamplingError,
    calculate_resampling_factor,
    resample_timeseries,
)

# ---------------------------------------------------------------------------
# 1. calendar_features.py
# ---------------------------------------------------------------------------


def test_computed_calendar_covariates_deduplicates_and_rejects_strings() -> None:
    result = computed_calendar_covariates(
        ["hour", "hour", "holiday", "temp", "weekday"],
        ["weekday", "load"],
    )
    assert result == ["hour", "holiday"]

    with pytest.raises(ValueError, match="requested must be an iterable"):
        computed_calendar_covariates("hour", [])
    with pytest.raises(ValueError, match="available_columns must be an iterable"):
        computed_calendar_covariates(["hour"], "hour")


def test_dutch_holidays_builtin_fallback_and_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    days_pkg, src_pkg = dutch_holidays([2025])
    assert src_pkg == "holidays package"
    assert date(2025, 4, 26) in days_pkg
    assert date(2025, 5, 5) in days_pkg

    # Built-in calendar rules: Sunday Koningsdag (2025 -> Apr 26), Sunday
    # Koninginnedag (2006 -> Apr 29 or May 1: pre-2014 shifted +1 -> May 1),
    # lustrum Bevrijdingsdag (2025 -> May 5).
    builtin_2025 = _builtin_nl_holidays(2025)
    assert date(2025, 4, 26) in builtin_2025
    assert date(2025, 5, 5) in builtin_2025
    builtin_2006 = _builtin_nl_holidays(2006)
    assert date(2006, 5, 1) in builtin_2006

    monkeypatch.setitem(sys.modules, "holidays", None)
    days_builtin, src_builtin = dutch_holidays(cast(list[int], [2025, np.int64(2025)]))
    assert src_builtin == "built-in NL list"
    assert days_builtin == builtin_2025

    for bad_year in (True, np.bool_(False), 2025.5, "2025", 0, 10000):
        with pytest.raises(ValueError, match="year"):
            dutch_holidays(cast(list[int], [bad_year]))


def test_solar_elevation_degrees_validation_and_bounds() -> None:
    utc = pd.date_range("2025-06-21 10:00", periods=3, freq="h", tz="UTC")
    elev = solar_elevation_degrees(utc, latitude=51.4416, longitude=5.4697)
    assert elev.dtype == np.float64
    assert np.all(np.isfinite(elev))
    assert np.all((elev >= -90.0) & (elev <= 90.0))

    empty_utc = pd.DatetimeIndex([], tz="UTC")
    assert len(solar_elevation_degrees(empty_utc, latitude=0.0, longitude=0.0)) == 0

    with pytest.raises(ValueError, match="timezone-aware"):
        solar_elevation_degrees(
            pd.date_range("2025-06-21", periods=2, freq="h"),
            latitude=51.0,
            longitude=5.0,
        )
    with pytest.raises(ValueError, match="DatetimeIndex"):
        solar_elevation_degrees(
            cast(pd.DatetimeIndex, ["2025-06-21T00:00:00+00:00"]),
            latitude=51.0,
            longitude=5.0,
        )
    with pytest.raises(ValueError, match="NaT"):
        solar_elevation_degrees(
            pd.DatetimeIndex([pd.Timestamp("2025-06-21", tz="UTC"), pd.NaT]),
            latitude=51.0,
            longitude=5.0,
        )
    for bad_lat in (True, np.bool_(True), float("nan"), float("inf"), -91.0, 91.0):
        with pytest.raises(ValueError, match="latitude"):
            solar_elevation_degrees(utc, latitude=cast(float, bad_lat), longitude=5.0)
    for bad_lon in (False, float("nan"), float("-inf"), -181.0, 181.0):
        with pytest.raises(ValueError, match="longitude"):
            solar_elevation_degrees(utc, latitude=51.0, longitude=cast(float, bad_lon))


def test_calendar_covariates_dst_aware_naive_and_invalid_inputs() -> None:
    # Naive stamps across spring-forward nonexistent (02:00) and fall-back ambiguous
    naive_dst = pd.DatetimeIndex(
        ["2024-03-31 01:00", "2024-03-31 02:00", "2024-10-27 02:00", "2024-10-27 03:00"]
    )
    arrays, holiday_src = calendar_covariates(
        naive_dst,
        ["hour", "weekday", "holiday", "solar_elevation"],
        timezone="Europe/Amsterdam",
    )
    assert holiday_src is not None
    assert len(arrays["solar_elevation"]) == 4
    assert all(math.isfinite(v) for v in arrays["solar_elevation"])

    # Tz-aware DST series
    aware_dst = pd.date_range(
        "2024-03-31 00:00", periods=4, freq="h", tz="Europe/Amsterdam"
    )
    aware_arrays, none_src = calendar_covariates(aware_dst, ["hour", "solar_elevation"])
    assert none_src is None
    assert aware_arrays["hour"] == (0.0, 1.0, 3.0, 4.0)

    # Reject bare strings, unknown covariates, invalid timezone, NaT, mixed timezones
    with pytest.raises(ValueError, match="names must be an iterable"):
        calendar_covariates(aware_dst, "hour")
    with pytest.raises(ValueError, match="timestamps must be a sequence"):
        calendar_covariates(cast(Any, "2024-01-01"), ["hour"])
    with pytest.raises(ValueError, match="not a calendar covariate"):
        calendar_covariates(aware_dst, ["moon_phase"])
    with pytest.raises(ValueError, match="non-empty IANA"):
        calendar_covariates(aware_dst, ["hour"], timezone="")
    with pytest.raises(ValueError, match="valid IANA"):
        calendar_covariates(aware_dst, ["hour"], timezone="Mars/Olympus")
    with pytest.raises(ValueError, match="NaT"):
        calendar_covariates([pd.Timestamp("2024-01-01"), pd.NaT], ["hour"])
    with pytest.raises(ValueError, match="mixed-timezone"):
        calendar_covariates(
            [
                pd.Timestamp("2024-01-01 00:00", tz="UTC"),
                pd.Timestamp("2024-01-01 01:00", tz="Europe/Amsterdam"),
            ],
            ["hour"],
        )
    with pytest.raises(ValueError, match="mixed-timezone"):
        calendar_covariates(
            [pd.Timestamp("2024-01-01"), pd.Timestamp("2024-01-01 01:00", tz="UTC")],
            ["hour"],
        )


# ---------------------------------------------------------------------------
# 2. metrics.py
# ---------------------------------------------------------------------------


def test_point_metrics_edge_cases_and_numerical_stability() -> None:
    # Empty matching series returns zero metrics
    assert point_metrics([], []) == {
        "mae": 0.0,
        "rmse": 0.0,
        "mape": 0.0,
        "r2": 0.0,
        "smape": 0.0,
    }

    # Constant actuals: perfect forecast -> r2=1.0; imperfect forecast -> r2=0.0
    perfect_const = point_metrics([10.0, 10.0, 10.0], [10.0, 10.0, 10.0])
    assert perfect_const == {
        "mae": 0.0,
        "rmse": 0.0,
        "mape": 0.0,
        "r2": 1.0,
        "smape": 0.0,
    }
    bad_const = point_metrics([10.0, 10.0, 10.0], [15.0, 20.0, 25.0])
    assert bad_const["r2"] == 0.0
    assert bad_const["mae"] == 10.0

    # Zero actuals: MAPE skips zero denominators safely; sMAPE computes cleanly
    zeros = point_metrics([0.0, 0.0], [5.0, 5.0])
    assert zeros["mape"] == 0.0
    assert zeros["smape"] == 200.0
    assert zeros["r2"] == 0.0

    # Very large magnitudes do not overflow RMSE/R² (math.hypot)
    large = point_metrics([1e160, 2e160], [1e160, 2e160])
    assert large["rmse"] == 0.0
    assert large["r2"] == 1.0

    # Poor non-constant forecast clamps R² to 0.0
    terrible = point_metrics([1.0, 2.0, 3.0], [100.0, -100.0, 100.0])
    assert terrible["r2"] == 0.0

    # Extreme finite magnitudes overflow cleanly to ValueError (never inf/nan/Overflow)
    with pytest.raises(ValueError, match="overflowed"):
        point_metrics([1e308, -1e308], [-1e308, 1e308])
    with pytest.raises(ValueError, match="overflowed"):
        point_metrics([1e308, 1e308], [1e308, 1e308])

    # Reject length mismatch (including empty vs non-empty), NaN, Inf, bool, np.bool_
    with pytest.raises(ValueError, match="does not match"):
        point_metrics([], [1.0])
    with pytest.raises(ValueError, match="does not match"):
        point_metrics([1.0, 2.0], [1.0])
    for bad in (float("nan"), float("inf"), float("-inf"), True, np.bool_(False)):
        with pytest.raises(ValueError):
            point_metrics(cast(list[float], [bad]), [1.0])
        with pytest.raises(ValueError):
            point_metrics([1.0], cast(list[float], [bad]))


def test_probabilistic_metrics_and_quantile_validation() -> None:
    actual = [10.0, 20.0, 30.0]
    quantiles = {
        0.1: [8.0, 18.0, 28.0],
        0.5: [10.0, 20.0, 30.0],
        0.9: [12.0, 22.0, 32.0],
    }
    bundle = probabilistic_metrics(actual, quantiles)
    assert bundle["pinball"] == pinball_loss(actual, quantiles)
    assert bundle["crps"] == crps_from_quantiles(actual, quantiles)
    assert bundle["wql"] == weighted_quantile_loss(actual, quantiles)
    assert bundle["coverage"] == 1.0

    # Empty / degenerate cases
    assert probabilistic_metrics(actual, {}) == {}
    assert pinball_loss([], {0.5: []}) == 0.0
    assert crps_from_quantiles(actual, {0.5: actual}) == 0.0
    assert weighted_quantile_loss([0.0, 0.0], {0.5: [1.0, 1.0]}) == 0.0
    assert weighted_quantile_loss([], {0.5: []}) == 0.0
    assert interval_coverage([], [], []) == 0.0

    # Reject invalid quantile levels (<=0, >=1, NaN, Inf, bool)
    bad_quantiles = (
        0.0,
        1.0,
        -0.1,
        1.2,
        float("nan"),
        float("inf"),
        True,
        np.bool_(True),
    )
    for bad_q in bad_quantiles:
        with pytest.raises(ValueError, match="quantile level"):
            pinball_loss(actual, {cast(float, bad_q): actual})
        with pytest.raises(ValueError, match="quantile level"):
            crps_from_quantiles(actual, {cast(float, bad_q): actual})

    # Reject mismatched lengths
    with pytest.raises(ValueError, match="does not match"):
        pinball_loss(actual, {0.5: [10.0, 20.0]})
    with pytest.raises(ValueError, match="does not match"):
        weighted_quantile_loss(actual, {0.5: [10.0]})
    with pytest.raises(ValueError, match="identical lengths"):
        interval_coverage(actual, [1.0, 2.0], [5.0, 6.0, 7.0])

    # Reject crossed prediction interval (lower > upper)
    with pytest.raises(ValueError, match="lower bound must not exceed upper bound"):
        interval_coverage([10.0], [15.0], [5.0])
    with pytest.raises(ValueError, match="lower bound must not exceed upper bound"):
        probabilistic_metrics([10.0], {0.1: [15.0], 0.9: [5.0]})

    # Reject NaN/Inf/bool inside quantiles
    with pytest.raises(ValueError):
        pinball_loss(actual, {0.5: [10.0, float("nan"), 30.0]})
    with pytest.raises(ValueError):
        interval_coverage(actual, [8.0, float("-inf"), 28.0], [12.0, 22.0, 32.0])

    # Extreme finite magnitudes raise ValueError (never inf or uncaught OverflowError)
    with pytest.raises(ValueError, match="overflowed"):
        pinball_loss([1e308, -1e308], {0.5: [-1e308, 1e308]})
    with pytest.raises(ValueError, match="overflowed"):
        crps_from_quantiles(
            [1e308, -1e308],
            {0.1: [-1e308, 1e308], 0.9: [-1e308, 1e308]},
        )
    with pytest.raises(ValueError, match="overflowed"):
        weighted_quantile_loss([1e308, 1e308], {0.5: [1e308, 1e308]})
    with pytest.raises(ValueError, match="overflowed"):
        probabilistic_metrics(
            [1e308, 1e308],
            {0.1: [1e308, 1e308], 0.9: [1e308, 1e308]},
        )


def test_baseline_comparison_validation_and_pandas_nan_compat() -> None:
    # Missing baseline as None or pandas float NaN is skipped cleanly
    res = baseline_comparison(
        [10.0, 20.0, 30.0],
        [11.0, 20.0, 31.0],
        [12.0, float("nan"), None],
        block_rows=1,
        draws=20,
        seed=42,
    )
    assert res is not None
    assert res["rows"] == 1
    assert res["mae_delta"] == -1.0

    # Empty inputs return None
    assert baseline_comparison([], [], [], block_rows=1) is None

    # Reject length mismatches
    with pytest.raises(ValueError, match="identical lengths"):
        baseline_comparison([1.0, 2.0], [1.0], [1.0, 2.0], block_rows=1)

    # Reject invalid block_rows, draws, seed
    for bad_block in (0, -3, True, np.bool_(True), 1.5):
        with pytest.raises(ValueError, match="block_rows"):
            baseline_comparison([1.0], [1.0], [1.0], block_rows=cast(int, bad_block))
    for bad_draws in (0, -1, False, 10.5):
        with pytest.raises(ValueError, match="draws"):
            baseline_comparison(
                [1.0], [1.0], [1.0], block_rows=1, draws=cast(int, bad_draws)
            )
    with pytest.raises(ValueError, match="seed"):
        baseline_comparison([1.0], [1.0], [1.0], block_rows=1, seed=cast(int, True))

    # Reject NaN/Inf/bool in actual/forecasted and bool/Inf in baseline
    with pytest.raises(ValueError):
        baseline_comparison([float("nan")], [1.0], [1.0], block_rows=1)
    with pytest.raises(ValueError):
        baseline_comparison([1.0], [float("inf")], [1.0], block_rows=1)
    with pytest.raises(ValueError, match="infinite"):
        baseline_comparison([1.0], [1.0], [float("inf")], block_rows=1)
    with pytest.raises(ValueError, match="finite real numbers"):
        baseline_comparison([1.0], [1.0], [cast(float, True)], block_rows=1)

    # Extreme finite magnitudes raise ValueError cleanly
    with pytest.raises(ValueError, match="overflowed"):
        baseline_comparison(
            [1e308, -1e308],
            [-1e308, 1e308],
            [1e308, -1e308],
            block_rows=1,
            draws=10,
        )


# ---------------------------------------------------------------------------
# 3. resampling.py
# ---------------------------------------------------------------------------


def test_resampling_dst_and_explicit_methods() -> None:
    # Spring-forward DST 15min -> 60min
    sf_idx = pd.date_range(
        "2024-03-31 00:00", periods=16, freq="15min", tz="Europe/Amsterdam"
    )
    sf_df = pd.DataFrame({"DateTime": sf_idx, "load": np.arange(16, dtype=float)})
    sf_out = resample_timeseries(
        sf_df,
        "DateTime",
        ["load"],
        from_resolution_minutes=15,
        to_resolution_minutes=60,
        method="downsample",
    )
    assert len(sf_out) == 4
    assert list(sf_out["DateTime"].dt.hour) == [0, 1, 3, 4]

    # Fall-back DST 60min -> 15min
    fb_idx = pd.date_range(
        "2024-10-27 00:00", periods=5, freq="60min", tz="Europe/Amsterdam"
    )
    fb_df = pd.DataFrame({"DateTime": fb_idx, "load": [10.0, 20.0, 30.0, 40.0, 50.0]})
    fb_out = resample_timeseries(
        fb_df,
        "DateTime",
        ["load"],
        from_resolution_minutes=60,
        to_resolution_minutes=15,
        method="upsample",
    )
    assert len(fb_out) == 17
    assert fb_out["DateTime"].dt.tz is not None


def test_resampling_validation_and_error_cases() -> None:
    df = pd.DataFrame(
        {
            "DateTime": pd.date_range("2026-01-01", periods=4, freq="15min"),
            "load": [100.0, 110.0, 120.0, 130.0],
        }
    )

    # Invalid/contradictory method
    with pytest.raises(ResamplingError, match="Invalid resampling method"):
        resample_timeseries(df, "DateTime", ["load"], 15, 60, method="median")
    with pytest.raises(ResamplingError, match="Cannot downsample"):
        resample_timeseries(df, "DateTime", ["load"], 60, 15, method="downsample")
    with pytest.raises(ResamplingError, match="Cannot upsample"):
        resample_timeseries(df, "DateTime", ["load"], 15, 60, method="upsample")

    # Equal invalid resolutions (previously bypassed by from == to early return!)
    for bad_res in (0, -15, True, np.bool_(True), 15.5):
        with pytest.raises(ResamplingError):
            resample_timeseries(
                df,
                "DateTime",
                ["load"],
                cast(int, bad_res),
                cast(int, bad_res),
            )
        with pytest.raises(ResamplingError):
            calculate_resampling_factor(cast(int, bad_res), 60)
        with pytest.raises(ResamplingError):
            calculate_resampling_factor(60, cast(int, bad_res))

    # Identity no-op, auto method, and factor calculation
    id_out = resample_timeseries(df, "DateTime", ["load"], 15, 15)
    pd.testing.assert_frame_equal(id_out, df)
    auto_out = resample_timeseries(df, "DateTime", ["load"], 15, 60)
    assert len(auto_out) == 1
    assert calculate_resampling_factor(15, 60) == 0.25

    # Incompatible downsampling & upsampling multiples
    with pytest.raises(ResamplingError, match="target resolution must be a multiple"):
        resample_timeseries(df, "DateTime", ["load"], 17, 60)
    with pytest.raises(ResamplingError, match="source resolution must be a multiple"):
        resample_timeseries(df, "DateTime", ["load"], 60, 17)

    # Empty DataFrame
    with pytest.raises(ResamplingError, match="empty DataFrame"):
        resample_timeseries(df.iloc[0:0], "DateTime", ["load"], 15, 60)

    # Missing/empty/duplicate value columns, missing time column
    with pytest.raises(ResamplingError, match="non-empty list"):
        resample_timeseries(df, "DateTime", [], 15, 60)
    with pytest.raises(ResamplingError, match="duplicate"):
        resample_timeseries(df, "DateTime", ["load", "load"], 15, 60)
    with pytest.raises(ResamplingError, match="Missing value column"):
        resample_timeseries(df, "DateTime", ["missing"], 15, 60)
    with pytest.raises(ResamplingError, match="Missing time column"):
        resample_timeseries(df, "no_time", ["load"], 15, 60)

    # Bool, object-bool, string, numeric-string, NaN, Inf value columns
    for bad_vals in (
        [True, False, True, False],
        pd.Series([1.0, True, 2.0, 3.0], dtype=object),
        ["a", "b", "c", "d"],
        ["10.0", "20.0", "30.0", "40.0"],
        [100.0, float("nan"), 120.0, 130.0],
        [100.0, float("inf"), 120.0, 130.0],
    ):
        bad_df = df.copy()
        bad_df["load"] = bad_vals
        with pytest.raises(ResamplingError):
            resample_timeseries(bad_df, "DateTime", ["load"], 15, 60)

    # Bad time columns: numeric, unparseable string, NaT, non-monotonic, duplicate,
    # mixed timezones
    bad_time_frames = [
        pd.DataFrame({"DateTime": [1, 2, 3, 4], "load": [1.0, 2.0, 3.0, 4.0]}),
        pd.DataFrame(
            {"DateTime": ["bad", "x", "y", "z"], "load": [1.0, 2.0, 3.0, 4.0]}
        ),
        pd.DataFrame(
            {
                "DateTime": [
                    pd.Timestamp("2026-01-01 00:00"),
                    pd.NaT,
                    pd.Timestamp("2026-01-01 00:30"),
                    pd.Timestamp("2026-01-01 00:45"),
                ],
                "load": [1.0, 2.0, 3.0, 4.0],
            }
        ),
        pd.DataFrame(
            {
                "DateTime": pd.DatetimeIndex(
                    [
                        "2026-01-01 00:15",
                        "2026-01-01 00:00",
                        "2026-01-01 00:30",
                        "2026-01-01 00:45",
                    ]
                ),
                "load": [1.0, 2.0, 3.0, 4.0],
            }
        ),
        pd.DataFrame(
            {
                "DateTime": pd.DatetimeIndex(
                    [
                        "2026-01-01 00:00",
                        "2026-01-01 00:00",
                        "2026-01-01 00:30",
                        "2026-01-01 00:45",
                    ]
                ),
                "load": [1.0, 2.0, 3.0, 4.0],
            }
        ),
        pd.DataFrame(
            {
                "DateTime": [
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T01:15:00+01:00",
                    "2026-01-01T01:30:00+01:00",
                    "2026-01-01T01:45:00+01:00",
                ],
                "load": [1.0, 2.0, 3.0, 4.0],
            }
        ),
    ]
    for bad_frame in bad_time_frames:
        with pytest.raises(ResamplingError):
            resample_timeseries(bad_frame, "DateTime", ["load"], 15, 60)


# ---------------------------------------------------------------------------
# 4. issue_windows.py
# ---------------------------------------------------------------------------


def test_issue_lead_hours_and_plan_issue_windows_edge_cases() -> None:
    assert issue_lead_hours(40) == 15.0
    assert issue_lead_hours(24) == 0.0
    for bad_h in (0, -5, float("nan"), float("inf"), True, np.bool_(True), "40"):
        with pytest.raises(ValueError, match="horizon_hours"):
            issue_lead_hours(cast(float, bad_h))

    # Rolling schedule when horizon_rows < rows_per_day
    stamps = list(pd.date_range("2026-01-01", periods=30, freq="h"))
    rolling, lead = plan_issue_windows(
        stamps, train_rows=20, horizon_rows=6, rows_per_day=24
    )
    assert lead == 0
    assert [(w.origin, w.steps, w.scored_start, w.scored_end) for w in rolling] == [
        (20, 6, 20, 26),
        (26, 4, 26, 30),
    ]

    # DST fall-back 25-hour day with 24h horizon keeps origin + steps >= scored_end
    fb_grid = list(
        pd.date_range(
            "2024-10-25 00:00", "2024-10-28 00:00", freq="h", tz="Europe/Amsterdam"
        )
    )
    fb_midnight = pd.Timestamp("2024-10-27 00:00", tz="Europe/Amsterdam")
    fb_start = next(i for i, t in enumerate(fb_grid) if t == fb_midnight)
    fb_windows, fb_lead = plan_issue_windows(
        fb_grid, train_rows=fb_start, horizon_rows=24, rows_per_day=24
    )
    assert fb_lead == 0
    assert fb_windows[0].scored_end - fb_windows[0].scored_start == 25
    assert fb_windows[0].origin + fb_windows[0].steps >= fb_windows[0].scored_end

    # Insufficient history before midnight raises clear ValueError
    short_stamps = list(pd.date_range("2026-01-01", periods=36, freq="h"))
    with pytest.raises(ValueError, match="Not enough history"):
        plan_issue_windows(
            short_stamps, train_rows=12, horizon_rows=40, rows_per_day=24
        )

    # Reject empty, NaT, non-monotonic, duplicate, mixed-tz timestamps
    with pytest.raises(ValueError, match="non-empty"):
        plan_issue_windows([], train_rows=1, horizon_rows=24, rows_per_day=24)
    with pytest.raises(ValueError, match="NaT"):
        plan_issue_windows(
            [pd.Timestamp("2026-01-01"), pd.NaT],
            train_rows=1,
            horizon_rows=1,
            rows_per_day=24,
        )
    with pytest.raises(ValueError, match="monotonically increasing"):
        plan_issue_windows(
            [pd.Timestamp("2026-01-02"), pd.Timestamp("2026-01-01")],
            train_rows=1,
            horizon_rows=1,
            rows_per_day=24,
        )
    with pytest.raises(ValueError, match="duplicate"):
        plan_issue_windows(
            [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-01")],
            train_rows=1,
            horizon_rows=1,
            rows_per_day=24,
        )
    with pytest.raises(ValueError, match="mixed-timezone"):
        plan_issue_windows(
            [
                pd.Timestamp("2026-01-01 00:00", tz="UTC"),
                pd.Timestamp("2026-01-01 02:00", tz="Europe/Amsterdam"),
            ],
            train_rows=1,
            horizon_rows=1,
            rows_per_day=24,
        )

    # Reject invalid integer bounds and extreme rows_per_day
    with pytest.raises(ValueError, match="train_rows"):
        plan_issue_windows(stamps, train_rows=30, horizon_rows=6, rows_per_day=24)
    with pytest.raises(ValueError, match="train_rows"):
        plan_issue_windows(
            stamps, train_rows=cast(int, True), horizon_rows=6, rows_per_day=24
        )
    with pytest.raises(ValueError, match="horizon_rows"):
        plan_issue_windows(stamps, train_rows=10, horizon_rows=0, rows_per_day=24)
    with pytest.raises(ValueError, match="rows_per_day"):
        plan_issue_windows(stamps, train_rows=10, horizon_rows=6, rows_per_day=0)
    with pytest.raises(ValueError, match="exceeds resolution"):
        plan_issue_windows(stamps, train_rows=10, horizon_rows=6, rows_per_day=10**15)


# ---------------------------------------------------------------------------
# 5. inference_validation.py
# ---------------------------------------------------------------------------


def _fake_manifest(
    *,
    output_chunk_length: object = 24,
    trained_resolution_minutes: object = 60,
    trained_covariates: list[str] | None = None,
    min_horizon_steps: object = 1,
    max_horizon_steps: object = 168,
    min_resolution_minutes: object = 15,
    max_resolution_minutes: object = 120,
    required_covariates: list[str] | None = None,
    optional_covariates: list[str] | None = None,
) -> SimpleNamespace:
    trained = ["temp", "humidity"] if trained_covariates is None else trained_covariates
    optional = trained if optional_covariates is None else optional_covariates
    return SimpleNamespace(
        model_id="mock-model",
        training_config=SimpleNamespace(
            output_chunk_length=output_chunk_length,
            trained_resolution_minutes=trained_resolution_minutes,
            trained_covariates=trained,
        ),
        inference_constraints=SimpleNamespace(
            min_horizon_steps=min_horizon_steps,
            max_horizon_steps=max_horizon_steps,
            min_resolution_minutes=min_resolution_minutes,
            max_resolution_minutes=max_resolution_minutes,
            required_covariates=required_covariates or [],
            optional_covariates=optional,
        ),
    )


def test_inference_validation_rejects_nan_bool_and_malformed_configs() -> None:
    manifest = _fake_manifest()

    # Deterministic covariate order and deduplication
    valid = validate_inference_config(
        manifest,
        {"covariate_columns": ["humidity", "temp", "humidity", "unknown"]},
    )
    assert valid["covariate_columns"] == ["humidity", "temp"]

    # Reject non-mapping config and missing manifest structure
    with pytest.raises(InferenceConfigError, match="must be a mapping"):
        validate_inference_config(manifest, cast(Any, ["not", "a", "mapping"]))
    with pytest.raises(InferenceConfigError, match="has no inference constraints"):
        validate_inference_config(None, {})

    # Reject bool, np.bool_, NaN, Inf, float, str for horizon & resolution
    for bad in (True, np.bool_(True), float("nan"), float("inf"), 24.5, "24"):
        with pytest.raises(InferenceConfigError, match="horizon_steps"):
            validate_inference_config(manifest, {"horizon_steps": bad})
        with pytest.raises(InferenceConfigError, match="resolution_minutes"):
            validate_inference_config(manifest, {"resolution_minutes": bad})

    # Reject <= 0 resolution even when min_resolution_minutes is None
    unbounded_res = _fake_manifest(
        min_resolution_minutes=None, max_resolution_minutes=None
    )
    with pytest.raises(InferenceConfigError, match="positive resolution_minutes"):
        validate_inference_config(unbounded_res, {"resolution_minutes": 0})

    # Reject malformed covariate_columns (bare string, non-iterable, empty entry)
    with pytest.raises(InferenceConfigError, match="covariate_columns"):
        validate_inference_config(manifest, {"covariate_columns": "temp"})
    with pytest.raises(InferenceConfigError, match="covariate_columns"):
        validate_inference_config(manifest, {"covariate_columns": 123})
    with pytest.raises(InferenceConfigError, match="non-empty strings"):
        validate_inference_config(manifest, {"covariate_columns": ["temp", "   "]})
    with pytest.raises(InferenceConfigError, match="non-empty strings"):
        validate_inference_config(manifest, {"covariate_columns": [1]})

    # Reject contradictory or invalid manifest constraints
    with pytest.raises(InferenceConfigError, match="min_horizon_steps"):
        validate_inference_config(_fake_manifest(min_horizon_steps=0), {})
    with pytest.raises(InferenceConfigError, match="contradictory horizon"):
        validate_inference_config(
            _fake_manifest(min_horizon_steps=48, max_horizon_steps=24), {}
        )
    with pytest.raises(InferenceConfigError, match="min_resolution_minutes"):
        validate_inference_config(_fake_manifest(min_resolution_minutes=0), {})
    with pytest.raises(InferenceConfigError, match="max_resolution_minutes"):
        validate_inference_config(_fake_manifest(max_resolution_minutes=0), {})
    with pytest.raises(InferenceConfigError, match="contradictory resolution"):
        validate_inference_config(
            _fake_manifest(min_resolution_minutes=60, max_resolution_minutes=15), {}
        )
    with pytest.raises(InferenceConfigError, match="output_chunk_length"):
        validate_inference_config(_fake_manifest(output_chunk_length=0), {})
    with pytest.raises(InferenceConfigError, match="trained_resolution_minutes"):
        validate_inference_config(_fake_manifest(trained_resolution_minutes=0), {})

    # Default covariates missing required covariate raises InferenceConfigError
    bad_defaults = _fake_manifest(
        trained_covariates=["humidity"],
        required_covariates=["temp"],
        optional_covariates=["humidity"],
    )
    with pytest.raises(InferenceConfigError, match="requires covariates"):
        validate_inference_config(bad_defaults, {})

    # Horizon and resolution min/max bounds & missing required covariate
    with pytest.raises(InferenceConfigError, match="requires horizon >= 1"):
        validate_inference_config(manifest, {"horizon_steps": 0})
    with pytest.raises(InferenceConfigError, match="supports max horizon 168"):
        validate_inference_config(manifest, {"horizon_steps": 200})
    with pytest.raises(InferenceConfigError, match="requires resolution >= 15"):
        validate_inference_config(manifest, {"resolution_minutes": 5})
    with pytest.raises(InferenceConfigError, match="requires resolution <= 120"):
        validate_inference_config(manifest, {"resolution_minutes": 240})
    req_manifest = _fake_manifest(required_covariates=["temp"])
    with pytest.raises(InferenceConfigError, match="requires covariates"):
        validate_inference_config(req_manifest, {"covariate_columns": ["humidity"]})

    # Autoregressive horizon > trained logs info and succeeds; diff resolution warns
    over = validate_inference_config(
        manifest,
        {"horizon_steps": 48, "resolution_minutes": 30, "covariate_columns": ["temp"]},
    )
    assert over == {
        "horizon_steps": 48,
        "resolution_minutes": 30,
        "covariate_columns": ["temp"],
    }


# ---------------------------------------------------------------------------
# 6. forecasters/residual_bands.py
# ---------------------------------------------------------------------------


def test_residual_bands_monotonicity_short_history_and_validation() -> None:
    assert _empirical_quantile([], 0.5) == 0.0
    assert _empirical_quantile([7.0], 0.9) == 7.0
    assert _empirical_quantile([5.0, 5.0, 5.0], 0.25) == 5.0
    with pytest.raises(ValueError, match="quantile level"):
        _empirical_quantile([1.0, 2.0], 1.5)

    # Normal series: unordered quantile levels still yield strict monotonicity
    values = tuple(100.0 + 10.0 * math.sin(i * 0.5) + (i % 5) for i in range(96))
    point = [105.0, 110.0, 95.0, 100.0]
    rows = [72, 73, 74, 75]
    bands = residual_quantile_bands(
        values=values,
        point=point,
        rows=rows,
        train_rows=72,
        rows_per_day=24,
        quantile_levels=(0.9, 0.5, 0.1),
    )
    assert bands[0.5] == [round(p, 4) for p in point]
    for i in range(len(point)):
        assert math.isfinite(bands[0.1][i])
        assert math.isfinite(bands[0.9][i])
        assert bands[0.1][i] <= bands[0.5][i] <= bands[0.9][i]
        assert bands[0.9][i] - bands[0.1][i] >= 0.0

    # Short history (no residuals available): finite zero-width bands equal to point
    short_bands = residual_quantile_bands(
        values=(10.0, 12.0, 14.0),
        point=[11.0, 13.0],
        rows=[3, 4],
        train_rows=3,
        rows_per_day=24,
        quantile_levels=(0.1, 0.5, 0.9),
    )
    assert short_bands[0.1] == short_bands[0.5] == short_bands[0.9] == [11.0, 13.0]

    # Empty quantile_levels returns {}
    assert (
        residual_quantile_bands(
            values=(10.0, 20.0),
            point=[15.0],
            rows=[2],
            train_rows=2,
            rows_per_day=2,
            quantile_levels=(),
        )
        == {}
    )

    # Validation errors: duplicates, out-of-range quantiles, NaN/Inf/bool, bad bounds
    with pytest.raises(ValueError, match="duplicate quantile level"):
        residual_quantile_bands(
            values=(1.0, 2.0),
            point=[1.0],
            rows=[2],
            train_rows=2,
            rows_per_day=1,
            quantile_levels=(0.1, 0.1),
        )
    for bad_q in (0.0, 1.0, -0.2, float("nan"), True, np.bool_(False)):
        with pytest.raises(ValueError):
            residual_quantile_bands(
                values=(1.0, 2.0),
                point=[1.0],
                rows=[2],
                train_rows=2,
                rows_per_day=1,
                quantile_levels=(cast(float, bad_q),),
            )
    with pytest.raises(ValueError, match="rows_per_day"):
        residual_quantile_bands(
            values=(1.0, 2.0),
            point=[1.0],
            rows=[2],
            train_rows=2,
            rows_per_day=cast(int, True),
            quantile_levels=(0.5,),
        )
    with pytest.raises(ValueError, match="rows_per_day"):
        residual_quantile_bands(
            values=(1.0, 2.0),
            point=[1.0],
            rows=[2],
            train_rows=2,
            rows_per_day=0,
            quantile_levels=(0.5,),
        )
    with pytest.raises(ValueError, match="season_rows"):
        residual_quantile_bands(
            values=(1.0, 2.0),
            point=[1.0],
            rows=[2],
            train_rows=2,
            rows_per_day=1,
            season_rows=0,
            quantile_levels=(0.5,),
        )
    with pytest.raises(ValueError, match="train_rows"):
        residual_quantile_bands(
            values=(1.0, 2.0),
            point=[1.0],
            rows=[2],
            train_rows=5,
            rows_per_day=1,
            quantile_levels=(0.5,),
        )
    with pytest.raises(ValueError, match="history_start"):
        residual_quantile_bands(
            values=(1.0, 2.0),
            point=[1.0],
            rows=[2],
            train_rows=2,
            rows_per_day=1,
            history_start=3,
            quantile_levels=(0.5,),
        )
    with pytest.raises(ValueError, match="does not match"):
        residual_quantile_bands(
            values=(1.0, 2.0),
            point=[1.0, 2.0],
            rows=[2],
            train_rows=2,
            rows_per_day=1,
            quantile_levels=(0.5,),
        )
    with pytest.raises(ValueError):
        residual_quantile_bands(
            values=(1.0, float("nan")),
            point=[1.0],
            rows=[2],
            train_rows=2,
            rows_per_day=1,
            quantile_levels=(0.5,),
        )
    with pytest.raises(ValueError):
        residual_quantile_bands(
            values=(1.0, 2.0),
            point=[float("inf")],
            rows=[2],
            train_rows=2,
            rows_per_day=1,
            quantile_levels=(0.5,),
        )
    with pytest.raises(ValueError, match="overflowed"):
        residual_quantile_bands(
            values=(-1e308, 1e308),
            point=[0.0],
            rows=[2],
            train_rows=2,
            rows_per_day=1,
            season_rows=1,
            quantile_levels=(0.1, 0.9),
        )
    with pytest.raises(ValueError, match="overflowed"):
        residual_quantile_bands(
            values=(0.0, 1e308, 0.0, 0.0),
            point=[1e308],
            rows=[4],
            train_rows=4,
            rows_per_day=1,
            season_rows=1,
            quantile_levels=(0.1, 0.9),
        )


# ---------------------------------------------------------------------------
# 7. forecasters/seasonal_naive.py
# ---------------------------------------------------------------------------


def test_seasonal_naive_short_history_fallback_and_quantiles() -> None:
    # History shorter than 1 day -> deterministic fit-window mean fallback
    ctx = ForecastContext(
        values=(10.0, 20.0, 30.0, 40.0),
        train_rows=4,
        rows_per_day=24,
        horizon=3,
        resolution_minutes=60,
        model_horizon_steps=3,
        quantile_levels=(0.1, 0.5, 0.9),
    )
    res = SeasonalNaiveForecaster().predict(ctx)
    assert res.point == [25.0, 25.0, 25.0]
    assert res.quantiles is not None
    assert (
        res.quantiles[0.1]
        == res.quantiles[0.5]
        == res.quantiles[0.9]
        == [
            25.0,
            25.0,
            25.0,
        ]
    )
    assert res.effective_params == {"season": "day"}

    # Explicit None season falls back cleanly to default "day"
    res_none = SeasonalNaiveForecaster().predict(
        ForecastContext(
            values=(10.0, 20.0, 30.0, 40.0),
            train_rows=4,
            rows_per_day=2,
            horizon=2,
            resolution_minutes=720,
            model_horizon_steps=2,
            params={"season": None},
            lookback_rows=4,
        )
    )
    assert res_none.point == [30.0, 40.0]

    # Explicit valid windows path
    win_res = SeasonalNaiveForecaster().predict(
        ForecastContext(
            values=(10.0, 20.0, 30.0, 40.0),
            train_rows=2,
            rows_per_day=2,
            horizon=2,
            resolution_minutes=720,
            model_horizon_steps=2,
            windows=((2, 2),),
        )
    )
    assert win_res.point == [10.0, 20.0]


def test_seasonal_naive_rejects_invalid_inputs() -> None:
    forecaster = SeasonalNaiveForecaster()

    def _ctx(**overrides: object) -> ForecastContext:
        base: dict[str, Any] = {
            "values": (10.0, 20.0, 30.0, 40.0),
            "train_rows": 2,
            "rows_per_day": 2,
            "horizon": 2,
            "resolution_minutes": 720,
            "model_horizon_steps": 2,
        }
        base.update(overrides)
        return ForecastContext(**base)

    # Invalid season parameter
    with pytest.raises(ValueError, match="Unsupported season"):
        forecaster.predict(_ctx(params={"season": "month"}))
    with pytest.raises(ValueError, match="Unsupported season"):
        forecaster.predict(_ctx(params={"season": 7}))

    # Empty, NaN, Inf, bool, np.bool_ values
    with pytest.raises(ValueError, match="must not be empty"):
        forecaster.predict(_ctx(values=()))
    for bad_val in (float("nan"), float("inf"), float("-inf"), True, np.bool_(False)):
        with pytest.raises(ValueError, match="finite"):
            forecaster.predict(_ctx(values=(10.0, bad_val, 30.0, 40.0)))

    # Invalid train_rows, rows_per_day, horizon, model_horizon_steps, lookback_rows
    with pytest.raises(ValueError, match="train_rows"):
        forecaster.predict(_ctx(train_rows=0))
    with pytest.raises(ValueError, match="train_rows"):
        forecaster.predict(_ctx(train_rows=10))
    with pytest.raises(ValueError, match="rows_per_day"):
        forecaster.predict(_ctx(rows_per_day=0))
    with pytest.raises(ValueError, match="rows_per_day"):
        forecaster.predict(_ctx(rows_per_day=True))
    with pytest.raises(ValueError, match="horizon"):
        forecaster.predict(_ctx(horizon=0))
    with pytest.raises(ValueError, match="model_horizon_steps"):
        forecaster.predict(_ctx(model_horizon_steps=-1))
    with pytest.raises(ValueError, match="lookback_rows"):
        forecaster.predict(_ctx(lookback_rows=True))

    # Rolling ctx.blocks() whose later block origin exceeds len(values)
    with pytest.raises(ValueError, match="exceeds values length"):
        forecaster.predict(
            ForecastContext(
                values=tuple(float(i) for i in range(48)),
                train_rows=48,
                rows_per_day=24,
                horizon=48,
                resolution_minutes=60,
                model_horizon_steps=24,
            )
        )

    # Invalid explicit windows (negative origin, origin > len, steps <= 0)
    with pytest.raises(ValueError, match="window origin"):
        forecaster.predict(_ctx(windows=((-1, 2),)))
    with pytest.raises(ValueError, match="window origin"):
        forecaster.predict(_ctx(windows=((99, 2),)))
    with pytest.raises(ValueError, match="window steps"):
        forecaster.predict(_ctx(windows=((2, 0),)))

    # Direct _block_seasonal_point with invalid season_rows
    with pytest.raises(ValueError, match="season_rows"):
        _block_seasonal_point(_ctx(), 0)
