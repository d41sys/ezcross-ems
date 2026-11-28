"""Tests for forecasting evidence block computation."""

from __future__ import annotations

import math

import pytest

from app.services.explanations.forecasting_evidence import (
    _pearson_correlation,
    compute_forecasting_blocks,
)
from app.services.explanations.quality import compute_quality


def _build_synthetic_results() -> dict:
    """Construct 48 hourly forecast rows with known actuals and errors."""
    rows = []
    # 48 hours (2 full days)
    for i in range(48):
        h = i % 24
        d = i // 24
        # actual: base 10 + sinusoidal load
        actual = 10.0 + 5.0 * math.sin(2 * math.pi * h / 24)
        # forecast: actual + 1.0 (constant error = 1.0)
        forecasted = actual + 1.0
        error = 1.0
        p10 = forecasted - 2.0  # actual is within bounds (actual = forecasted - 1.0)
        p50 = forecasted
        p90 = forecasted + 2.0

        # strong: perfectly correlated (|r| = 1.0)
        strong = actual * 2.0 + 3.0
        # mid: moderately correlated (|r| ~ 0.6)
        mid = actual * 0.6 + math.cos(i) * 5.0
        # weak: almost uncorrelated (|r| ~ 0.0)
        weak = math.cos(i * 1.7) * 10.0

        rows.append(
            {
                "t": f"2026-05-0{d + 1}T{h:02d}:00:00Z",
                "hour": h,
                "day": d,
                "actual": round(actual, 3),
                "forecasted": round(forecasted, 3),
                "error": round(error, 3),
                "p10": round(p10, 3),
                "p50": round(p50, 3),
                "p90": round(p90, 3),
                "temperature_2m": round(strong, 3),
                "cloud_cover": round(mid, 3),
                "precipitation": round(weak, 3),
            }
        )

    return {
        "forecastRows": rows,
        "forecastConfig": {
            "dataset": "data_with_avg_weather_openmeteo",
            "modelId": "innova-tide-load-v1",
            "artifactSha256": "10c370cff0fd",
            "covariateColumns": ["precipitation", "cloud_cover", "temperature_2m"],
        },
    }


def test_pearson_correlation_edge_cases() -> None:
    """Test safe correlation calculation."""
    assert _pearson_correlation([], []) == 0.0
    assert _pearson_correlation([1.0], [2.0]) == 0.0
    # Zero variance
    assert _pearson_correlation([5.0, 5.0, 5.0], [1.0, 2.0, 3.0]) == 0.0
    # Perfect positive
    assert _pearson_correlation([1.0, 2.0, 3.0], [2.0, 4.0, 6.0]) == pytest.approx(1.0)
    # Perfect negative
    assert _pearson_correlation([1.0, 2.0, 3.0], [6.0, 4.0, 2.0]) == pytest.approx(-1.0)


def test_compute_forecasting_blocks_produces_five_blocks() -> None:
    """Residuals, uncertainty, driver ranking, feature-time attribution and sensitivity."""
    results = _build_synthetic_results()
    blocks = compute_forecasting_blocks(results, "Realisatie [kWh]")

    assert len(blocks) == 5
    block_ids = {b["block_id"] for b in blocks}
    assert block_ids == {
        "residuals",
        "uncertainty",
        "driver_ranking",
        "feature_time_attribution",
        "sensitivity",
    }


def test_error_blocks_carry_the_target_unit_or_none() -> None:
    """Error units come from the target name; no bracketed unit → unitless, never guessed."""
    results = _build_synthetic_results()
    for target, expected in (("Realisatie [kWh]", "kWh"), ("load", "")):
        blocks = compute_forecasting_blocks(results, target)
        for block_id in ("residuals", "uncertainty", "sensitivity"):
            block = next(b for b in blocks if b["block_id"] == block_id)
            assert block["units"] == expected


def test_series_carry_iso_timestamps_not_display_labels() -> None:
    """Calendar cohorts need the row timestamp; `t` stays the display label."""
    results = _build_synthetic_results()
    for i, row in enumerate(results["forecastRows"]):
        row["timestamp"] = f"2025-08-{25 + i // 24}T{i % 24:02d}:00:00"
        row["t"] = f"D{i // 24 + 1} {i % 24:02d}:00"
    blocks = compute_forecasting_blocks(results, "load")
    res = next(b for b in blocks if b["block_id"] == "residuals")["inline_payload"]
    unc = next(b for b in blocks if b["block_id"] == "uncertainty")["inline_payload"]

    assert res["series"][0]["timestamp"] == "2025-08-25T00:00:00"
    assert res["series"][0]["t"] == "D1 00:00"
    assert unc["series"][25]["timestamp"] == "2025-08-26T01:00:00"


def test_baseline_comparison_uses_only_rows_with_a_reference_forecast() -> None:
    """Model and baseline MAE are compared on the same rows; skill = 1 − model/baseline."""
    results = _build_synthetic_results()
    rows = results["forecastRows"]
    for i, row in enumerate(rows):
        # Baseline misses by 4 on the first 24 rows; the rest have no reference forecast.
        if i < 24:
            row["baseline"] = row["actual"] + 4.0
    blocks = compute_forecasting_blocks(results, "load")
    baseline = next(b for b in blocks if b["block_id"] == "residuals")[
        "inline_payload"
    ]["baseline"]

    assert baseline["rows"] == 24
    assert baseline["model_mae"] == pytest.approx(1.0, abs=1e-3)
    assert baseline["baseline_mae"] == pytest.approx(4.0, abs=1e-3)
    assert baseline["mae_skill"] == pytest.approx(0.75, abs=1e-3)


def test_baseline_comparison_absent_without_reference_forecast() -> None:
    blocks = compute_forecasting_blocks(_build_synthetic_results(), "load")
    res = next(b for b in blocks if b["block_id"] == "residuals")["inline_payload"]
    assert res["baseline"] is None


def test_sensitivity_is_observed_slope_times_std_ranked_by_effect() -> None:
    """temperature_2m = 2·actual + 3 → slope 0.5 target units per input unit."""
    blocks = compute_forecasting_blocks(_build_synthetic_results(), "load")
    features = next(b for b in blocks if b["block_id"] == "sensitivity")[
        "inline_payload"
    ]["features"]
    top = features[0]

    assert top["feature"] == "temperature_2m"
    assert top["slope"] == pytest.approx(0.5, abs=1e-3)
    assert top["effect_per_std"] == pytest.approx(top["slope"] * top["std"], rel=1e-3)
    assert top["correlation"] == pytest.approx(1.0, abs=1e-3)
    effects = [abs(f["effect_per_std"]) for f in features]
    assert effects == sorted(effects, reverse=True)


def test_sensitivity_skips_constant_covariates() -> None:
    results = _build_synthetic_results()
    for row in results["forecastRows"]:
        row["precipitation"] = 0.0
    blocks = compute_forecasting_blocks(results, "load")
    names = {
        f["feature"]
        for f in next(b for b in blocks if b["block_id"] == "sensitivity")[
            "inline_payload"
        ]["features"]
    }
    assert "precipitation" not in names


def test_residuals_block_payload() -> None:
    """Residuals block must compute summary stats and 24-hour breakdown accurately."""
    results = _build_synthetic_results()
    blocks = compute_forecasting_blocks(results, "Realisatie [kWh]")
    res_block = next(b for b in blocks if b["block_id"] == "residuals")

    payload = res_block["inline_payload"]
    assert len(payload["series"]) == 48
    summary = payload["summary"]
    # All errors are 1.0 -> MAE=1.0, RMSE=1.0, mean_error=1.0
    assert summary["mae"] == pytest.approx(1.0, abs=1e-2)
    assert summary["rmse"] == pytest.approx(1.0, abs=1e-2)
    assert summary["mean_error"] == pytest.approx(1.0, abs=1e-2)

    by_hour = payload["by_hour"]
    assert len(by_hour) == 24
    for h_entry in by_hour:
        assert h_entry["mae"] == pytest.approx(1.0, abs=1e-2)


def test_uncertainty_block_payload() -> None:
    """Uncertainty block must calculate interval width and empirical coverage."""
    results = _build_synthetic_results()
    blocks = compute_forecasting_blocks(results, "Realisatie [kWh]")
    unc_block = next(b for b in blocks if b["block_id"] == "uncertainty")

    payload = unc_block["inline_payload"]
    assert len(payload["series"]) == 48
    summary = payload["summary"]
    # p90 - p10 is 4.0 for all rows
    assert summary["mean_interval_width"] == pytest.approx(4.0, abs=1e-2)
    # All actuals fall between p10 and p90 -> coverage = 1.0 (100%)
    assert summary["coverage_p10_p90"] == pytest.approx(1.0)


def test_uncertainty_block_when_quantiles_missing() -> None:
    """When quantiles are absent, uncertainty series must be empty and summary null."""
    results = {
        "forecastRows": [
            {
                "t": "2026-05-01T00:00:00Z",
                "hour": 0,
                "actual": 10.0,
                "forecasted": 11.0,
                "error": 1.0,
            },
            {
                "t": "2026-05-01T01:00:00Z",
                "hour": 1,
                "actual": 12.0,
                "forecasted": 13.0,
                "error": 1.0,
            },
        ],
        "forecastConfig": {"dataset": "test", "covariateColumns": []},
    }
    blocks = compute_forecasting_blocks(results, "load")
    unc_block = next(b for b in blocks if b["block_id"] == "uncertainty")
    payload = unc_block["inline_payload"]

    assert payload["series"] == []
    assert payload["summary"]["mean_interval_width"] is None
    assert payload["summary"]["coverage_p10_p90"] is None


def test_driver_ranking_strict_ordering_and_feature_time_payload() -> None:
    """Driver ranking must sort features descending by absolute correlation."""
    results = _build_synthetic_results()
    blocks = compute_forecasting_blocks(results, "Realisatie [kWh]")

    # Driver ranking
    dr_block = next(b for b in blocks if b["block_id"] == "driver_ranking")
    dr_payload = dr_block["inline_payload"]
    features = dr_payload["features"]
    assert len(features) == 3

    # Must be ordered strictly descending
    importances = [f["importance"] for f in features]
    assert importances == sorted(importances, reverse=True)
    assert features[0]["feature"] == "temperature_2m"
    assert features[0]["importance"] > features[1]["importance"]
    assert features[1]["feature"] == "cloud_cover"
    assert features[1]["importance"] > features[2]["importance"]
    assert features[2]["feature"] == "precipitation"

    assert "association, not causal" in dr_payload["association_note"]
    assert dr_block["quality"]["causal"] is False

    # Feature-time attribution
    ft_block = next(b for b in blocks if b["block_id"] == "feature_time_attribution")
    ft_payload = ft_block["inline_payload"]
    assert len(ft_payload["features"]) == 3
    assert ft_payload["hours"] == list(range(24))
    matrix = ft_payload["matrix"]
    assert len(matrix) == 3  # 3 features
    assert all(len(row) == 24 for row in matrix)  # 24 hours each


def test_empty_results_handled_gracefully() -> None:
    """Empty or missing results should not raise exceptions."""
    blocks = compute_forecasting_blocks({}, "load")
    assert len(blocks) == 5
    for b in blocks:
        assert b["inline_payload"] is not None


def test_quality_metrics_computed_from_blocks() -> None:
    """compute_quality must derive real metrics from forecasting blocks."""
    results = _build_synthetic_results()
    blocks = compute_forecasting_blocks(results, "Realisatie [kWh]")
    report = compute_quality(blocks, "forecasting")

    summary = report.summary()
    assert "mae" in summary
    assert "rmse" in summary
    assert "coverage_p10_p90" in summary

    # MAE = 1.0, RMSE = 1.0, coverage = 1.0 (100%)
    assert summary["mae"]["value"] == pytest.approx(1.0, abs=1e-2)
    assert summary["mae"]["direction"] == "lower_is_better"
    assert summary["rmse"]["value"] == pytest.approx(1.0, abs=1e-2)
    assert summary["coverage_p10_p90"]["value"] == pytest.approx(1.0)
    assert summary["coverage_p10_p90"]["direction"] == "higher_is_better"
