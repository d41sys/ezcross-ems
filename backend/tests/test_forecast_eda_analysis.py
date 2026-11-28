"""Tests for the calendar/analysis additions of the forecast EDA profile."""

from __future__ import annotations

import datetime
import math
from typing import Any

from app.services.calculations.forecast_eda import calculate_forecast_eda

BASE = datetime.datetime(2026, 3, 2)  # a Monday


def _hourly_rows(
    hours: int, value_fn: Any, start: datetime.datetime = BASE
) -> list[dict[str, Any]]:
    return [
        {
            "timestamp": (start + datetime.timedelta(hours=i)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "load_kw": value_fn(i),
        }
        for i in range(hours)
    ]


def test_daily_overview_reports_null_for_days_without_values() -> None:
    rows = _hourly_rows(24, lambda i: 10.0 + i)
    # Two days later, after an empty calendar day.
    rows += _hourly_rows(24, lambda i: 100.0, start=BASE + datetime.timedelta(days=2))

    res = calculate_forecast_eda(
        rows, target_column="load_kw", timestamp_column="timestamp"
    )

    assert [d["date"] for d in res["daily_overview"]] == [
        "2026-03-02",
        "2026-03-03",
        "2026-03-04",
    ]
    first, empty, last = res["daily_overview"]
    assert first == {"date": "2026-03-02", "mean": 21.5, "min": 10.0, "max": 33.0}
    assert empty == {"date": "2026-03-03", "mean": None, "min": None, "max": None}
    assert last["mean"] == 100.0


def test_hourly_profile_splits_weekday_and_weekend() -> None:
    # Two full weeks: weekdays are 10, weekends are 50, plus the hour of day.
    def value(i: int) -> float:
        ts = BASE + datetime.timedelta(hours=i)
        return (50.0 if ts.weekday() >= 5 else 10.0) + ts.hour

    res = calculate_forecast_eda(_hourly_rows(14 * 24, value), "load_kw", "timestamp")
    profile = res["analysis"]["hourly_profile"]

    assert [row["hour"] for row in profile] == list(range(24))
    assert profile[0]["weekday_mean"] == 10.0
    assert profile[0]["weekend_mean"] == 50.0
    assert profile[7]["weekday_mean"] == 17.0
    assert profile[7]["weekend_mean"] == 57.0
    assert profile[7]["p10"] <= profile[7]["weekday_mean"] < profile[7]["p90"]

    heatmap = res["analysis"]["weekly_heatmap"]
    assert len(heatmap) == 168
    saturday_noon = next(c for c in heatmap if c["weekday"] == 5 and c["hour"] == 12)
    monday_noon = next(c for c in heatmap if c["weekday"] == 0 and c["hour"] == 12)
    assert saturday_noon["mean"] == 62.0
    assert monday_noon["mean"] == 22.0


def test_acf_peaks_at_24_hours_for_daily_sine() -> None:
    # 15-minute resolution: the ACF is computed on an hourly grid.
    rows = [
        {
            "timestamp": (BASE + datetime.timedelta(minutes=15 * i)).isoformat(),
            "load_kw": 50.0 + 20.0 * math.sin(2 * math.pi * i / 96),
        }
        for i in range(21 * 96)
    ]

    acf = calculate_forecast_eda(rows, "load_kw", "timestamp")["analysis"]["acf"]

    assert [p["lag_hours"] for p in acf] == [float(h) for h in range(1, 169)]
    by_lag = {p["lag_hours"]: p["value"] for p in acf}
    assert by_lag[24.0] > 0.99
    assert by_lag[12.0] < -0.99
    assert max(range(13, 36), key=lambda h: by_lag[float(h)]) == 24


def test_acf_empty_when_series_shorter_than_two_days() -> None:
    res = calculate_forecast_eda(
        _hourly_rows(30, lambda i: float(i % 5)), "load_kw", "timestamp"
    )
    assert res["analysis"]["acf"] == []


def test_gaps_longest_are_ordered_by_length() -> None:
    kept = [h for h in range(96) if not (10 <= h < 13 or 30 <= h < 40 or 60 <= h < 65)]
    rows = [
        {
            "timestamp": (BASE + datetime.timedelta(hours=h)).isoformat(),
            "load_kw": 1.0 + h % 3,
        }
        for h in kept
    ]

    gaps = calculate_forecast_eda(rows, "load_kw", "timestamp")["analysis"]["gaps"]

    assert gaps["count"] == 3
    assert [g["hours"] for g in gaps["longest"]] == [11.0, 6.0, 4.0]
    assert gaps["longest"][0]["start"] == "2026-03-03T05:00:00+00:00"
    assert gaps["longest"][0]["end"] == "2026-03-03T16:00:00+00:00"


def test_outlier_samples_ranked_by_distance_from_bounds() -> None:
    rows = _hourly_rows(
        100, lambda i: {10: 500.0, 20: 200.0, 30: -300.0}.get(i, 10.0 + i % 4)
    )

    outliers = calculate_forecast_eda(rows, "load_kw", "timestamp")["analysis"][
        "outliers"
    ]

    assert outliers["count"] == 3
    assert [s["value"] for s in outliers["samples"]] == [500.0, -300.0, 200.0]
    assert outliers["low_bound"] < 10.0 < outliers["high_bound"]


def test_summary_and_histogram_shape() -> None:
    rows = _hourly_rows(48, lambda i: float(i % 4) - 1.0)  # values -1, 0, 1, 2

    analysis = calculate_forecast_eda(rows, "load_kw", "timestamp")["analysis"]

    summary = analysis["summary"]
    assert summary["count"] == 48
    assert summary["min"] == -1.0 and summary["max"] == 2.0
    assert summary["zero_share"] == 0.25
    assert summary["negative_count"] == 12
    assert len(analysis["histogram"]["edges"]) == 31
    assert len(analysis["histogram"]["counts"]) == 30
    assert sum(analysis["histogram"]["counts"]) == 48


def test_auto_detects_timestamp_and_target_columns() -> None:
    rows = [
        {
            "site": "north",
            "Datum": (BASE + datetime.timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S"),
            "meter_id": "",
            "Realisatie [kWh]": f"{12.5 + i % 24:.2f}",
            "temp": f"{5 + i % 7}",
        }
        for i in range(72)
    ]

    res = calculate_forecast_eda(
        rows, target_column="value", timestamp_column="timestamp"
    )

    assert res["timestamp_column"] == "Datum"
    assert res["target_column"] == "Realisatie [kWh]"
    assert res["numeric_columns"] == ["Realisatie [kWh]", "temp"]
    assert res["resolution"] == "1h"
    assert res["analysis"]["summary"]["count"] == 72


def test_explicit_existing_columns_are_kept() -> None:
    rows = [
        {
            "timestamp": (BASE + datetime.timedelta(hours=i)).isoformat(),
            "a": i,
            "b": 2 * i,
        }
        for i in range(10)
    ]

    res = calculate_forecast_eda(rows, target_column="b", timestamp_column="timestamp")

    assert res["target_column"] == "b"
    assert res["numeric_columns"] == ["a", "b"]


def test_analysis_null_with_fewer_than_two_values() -> None:
    rows = _hourly_rows(5, lambda i: 3.0 if i == 0 else None)

    res = calculate_forecast_eda(rows, "load_kw", "timestamp")

    assert res["analysis"] is None
    assert res["daily_overview"] == [
        {"date": "2026-03-02", "mean": 3.0, "min": 3.0, "max": 3.0}
    ]
