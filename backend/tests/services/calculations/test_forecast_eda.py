"""Unit tests for Forecast EDA pure calculation module."""

import datetime
import math

from app.services.calculations.forecast_eda import calculate_forecast_eda


def test_empty_dataset_returns_default_profile():
    res = calculate_forecast_eda([], target_column="load", timestamp_column="timestamp")
    assert res["row_count"] == 0
    assert res["series_count"] == 0
    assert res["resolution"] == "unknown"
    assert res["line_chart"] == []
    assert res["quality"]["missing_values"] == 0


def test_regular_hourly_dataset_detects_1h_resolution():
    base_time = datetime.datetime(2026, 1, 1, 0, 0, tzinfo=datetime.UTC)
    rows = []
    for i in range(168):  # 7 days
        ts = (base_time + datetime.timedelta(hours=i)).isoformat()
        # Diurnal pattern with 24h cycle
        val = 50.0 + 20.0 * math.sin(i * 2 * math.pi / 24)
        rows.append(
            {
                "timestamp": ts,
                "power_kw": val,
                "temp": 10.0 + 5.0 * math.sin(i * 2 * math.pi / 24),
            }
        )

    res = calculate_forecast_eda(
        rows, target_column="power_kw", timestamp_column="timestamp"
    )
    assert res["row_count"] == 168
    assert res["resolution"] == "1h"
    assert "7 days" in res["duration"]
    assert res["daily_seasonality"] is True
    assert res["missing_percentage"] == 0.0
    assert len(res["line_chart"]) > 0
    assert len(res["correlations"]) > 0
    assert res["correlations"][0]["feature"] == "temp"
    assert res["correlations"][0]["correlation"] > 0.8


def test_outlier_and_missing_detection():
    base_time = datetime.datetime(2026, 2, 1, 0, 0, tzinfo=datetime.UTC)
    rows = []
    for i in range(50):
        ts = (base_time + datetime.timedelta(hours=i)).isoformat()
        val = 100.0 if i == 10 else 10.0  # i=10 is outlier
        if i == 20:
            val = None  # missing
        rows.append({"timestamp": ts, "demand": val})

    res = calculate_forecast_eda(
        rows, target_column="demand", timestamp_column="timestamp"
    )
    assert res["quality"]["missing_values"] == 1
    assert res["outlier_count"] >= 1
    assert res["missing_percentage"] > 0.0


def _hourly_with_suffix(suffix: str, hours: int = 6) -> list[dict[str, object]]:
    return [
        {"timestamp": f"2024-01-01T{h:02d}:00:00{suffix}", "load": 1.0 + h}
        for h in range(hours)
    ]


def test_naive_timestamps_are_reported_not_tz_aware():
    res = calculate_forecast_eda(_hourly_with_suffix(""), "load", "timestamp")

    # start is still normalised to +00:00, which is why tz_aware must carry the fact
    assert res["time_coverage"]["start"] == "2024-01-01T00:00:00+00:00"
    assert res["time_coverage"]["tz_aware"] is False


def test_timestamps_with_utc_offset_are_reported_tz_aware():
    for suffix in ("+01:00", "Z", "+00:00"):
        res = calculate_forecast_eda(_hourly_with_suffix(suffix), "load", "timestamp")
        assert res["time_coverage"]["tz_aware"] is True, suffix


def test_mixed_naive_and_offset_timestamps_are_not_tz_aware():
    rows = _hourly_with_suffix("+01:00", 3) + _hourly_with_suffix("", 6)[3:]

    res = calculate_forecast_eda(rows, "load", "timestamp")

    assert res["time_coverage"]["tz_aware"] is False
