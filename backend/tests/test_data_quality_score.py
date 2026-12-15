"""Pure unit tests for continuous time-series data-quality scoring (P18)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

from app.services.calculations.data_quality_score import (
    compute_data_quality_score,
    score_to_grade,
)


def _hourly_timestamps(
    count: int, gap_after: int | None = None, gap_hours: int = 5
) -> list[str]:
    start = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    result: list[str] = []
    current = start
    for i in range(count):
        result.append(current.isoformat())
        step = gap_hours if gap_after is not None and i == gap_after else 1
        current = current + timedelta(hours=step)
    return result


def test_clean_series_scores_excellent() -> None:
    values = [50.0 + 15.0 * math.sin(2.0 * math.pi * i / 24.0) for i in range(48)]
    timestamps = _hourly_timestamps(48)

    result = compute_data_quality_score(
        {
            "values": values,
            "timestamps": timestamps,
            "expected_interval_minutes": 60,
            "min_bound": 0.0,
            "max_bound": 120.0,
        }
    )

    assert result["total_points"] == 48
    assert result["missing_count"] == 0
    assert result["missing_pct"] == 0.0
    assert result["gap_count"] == 0
    assert result["spike_count"] == 0
    assert result["stuck_run_count"] == 0
    assert result["stuck_points"] == 0
    assert result["out_of_bounds_count"] == 0
    assert result["quality_score"] == 100.0
    assert result["grade"] == "excellent"
    assert result["issues"] == []


def test_detects_timestamp_gaps_exceeding_1_5x_interval() -> None:
    values = [10.0 + (i % 5) for i in range(24)]
    timestamps = _hourly_timestamps(24, gap_after=10, gap_hours=4)

    result = compute_data_quality_score(
        {
            "values": values,
            "timestamps": timestamps,
            "expected_interval_minutes": 60,
        }
    )

    assert result["gap_count"] == 1
    assert result["quality_score"] < 100.0
    assert any(issue["code"] == "timestamp_gaps" for issue in result["issues"])


def test_detects_missing_nan_and_inf_values() -> None:
    values: list[object] = [
        10.0,
        None,
        float("nan"),
        float("inf"),
        float("-inf"),
        12.0,
        13.0,
        14.0,
        15.0,
        16.0,
    ]
    result = compute_data_quality_score({"values": values})

    assert result["total_points"] == 10
    assert result["missing_count"] == 4
    assert result["missing_pct"] == 40.0
    assert result["quality_score"] < 70.0
    assert any(issue["code"] == "missing_values" for issue in result["issues"])


def test_detects_statistical_spikes_with_mad() -> None:
    values = [50.0 + (i % 4) for i in range(40)]
    values[15] = 950.0
    values[30] = -400.0

    result = compute_data_quality_score({"values": values, "spike_z_threshold": 4.5})

    assert result["spike_count"] == 2
    assert any(issue["code"] == "spikes" for issue in result["issues"])
    assert result["quality_score"] < 95.0


def test_detects_stuck_sensor_runs_ignoring_zero_nighttime_runs() -> None:
    # 10 consecutive zeros (PV nighttime) should NOT count as stuck;
    # 8 consecutive 42.5 values MUST count as 1 stuck run of 8 points.
    values = [0.0] * 10 + [10.0, 20.0, 30.0] + [42.5] * 8 + [25.0, 15.0]

    result = compute_data_quality_score({"values": values, "stuck_run_threshold": 6})

    assert result["stuck_run_count"] == 1
    assert result["stuck_points"] == 8
    assert any(issue["code"] == "stuck_sensor" for issue in result["issues"])


def test_detects_out_of_bounds_values() -> None:
    values = [10.0, 20.0, -5.0, 30.0, 250.0, 40.0, 50.0, 60.0]
    result = compute_data_quality_score(
        {"values": values, "min_bound": 0.0, "max_bound": 100.0}
    )

    assert result["out_of_bounds_count"] == 2
    assert any(issue["code"] == "out_of_bounds" for issue in result["issues"])
    assert result["quality_score"] < 80.0


def test_empty_series_and_all_missing_edge_cases() -> None:
    empty_res = compute_data_quality_score({"values": []})
    assert empty_res["total_points"] == 0
    assert empty_res["quality_score"] == 0.0
    assert empty_res["grade"] == "poor"
    assert empty_res["issues"][0]["code"] == "empty_series"

    all_nan_res = compute_data_quality_score(
        {"values": [None, float("nan"), float("inf")]}
    )
    assert all_nan_res["total_points"] == 3
    assert all_nan_res["missing_count"] == 3
    assert all_nan_res["missing_pct"] == 100.0
    assert all_nan_res["quality_score"] == 0.0
    assert all_nan_res["grade"] == "poor"
    assert all_nan_res["issues"][0]["code"] == "all_missing"


def test_all_constant_series_is_safe_and_penalized() -> None:
    constant_nonzero = compute_data_quality_score({"values": [25.0] * 20})
    assert constant_nonzero["spike_count"] == 0
    assert constant_nonzero["stuck_run_count"] == 1
    assert constant_nonzero["stuck_points"] == 20
    assert 0.0 <= constant_nonzero["quality_score"] < 75.0

    constant_zero = compute_data_quality_score({"values": [0.0] * 20})
    assert constant_zero["spike_count"] == 0
    assert constant_zero["stuck_run_count"] == 0
    assert constant_zero["quality_score"] == 100.0


def test_deterministic_output_and_grade_mapping() -> None:
    payload = {
        "values": [10.0, 11.0, 12.0, None, 14.0, 15.0, 500.0, 16.0, 17.0, 18.0],
        "timestamps": _hourly_timestamps(10, gap_after=4, gap_hours=3),
        "min_bound": 0.0,
        "max_bound": 200.0,
        "column_name": "load_kw",
    }
    first = compute_data_quality_score(payload)
    second = compute_data_quality_score(payload)
    assert first == second
    assert all(issue.get("column") == "load_kw" for issue in first["issues"])

    assert score_to_grade(95.0) == "excellent"
    assert score_to_grade(80.0) == "good"
    assert score_to_grade(60.0) == "fair"
    assert score_to_grade(40.0) == "poor"
