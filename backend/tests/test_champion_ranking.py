"""Pure unit tests for Forecast Champion/Challenger ranking calculations."""

from __future__ import annotations

import math

import pytest

from app.services.calculations.champion_ranking import (
    compute_improvement_pct,
    is_higher_better,
    rank_forecast_candidates,
)


def test_lower_is_better_smape_promotes_when_threshold_met() -> None:
    result = rank_forecast_candidates(
        {
            "primary_metric": "smape",
            "min_improvement_pct": 2.0,
            "current_champion": {
                "experiment_id": 10,
                "algorithm": "seasonal_naive",
                "metric_value": 10.0,
            },
            "candidates": [
                {
                    "experiment_id": 10,
                    "algorithm": "seasonal_naive",
                    "metrics": {"smape": 10.0, "mae": 25.0, "rmse": 34.0, "r2": 0.72},
                },
                {
                    "experiment_id": 11,
                    "algorithm": "lightgbm",
                    "metrics": {"smape": 9.5, "mae": 22.0, "rmse": 30.0, "r2": 0.81},
                },
                {
                    "experiment_id": 12,
                    "algorithm": "ets",
                    "metrics": {"smape": 11.2, "mae": 28.0, "rmse": 36.0, "r2": 0.65},
                },
            ],
        }
    )

    assert result["higher_is_better"] is False
    assert result["should_promote"] is True
    assert result["winner"]["algorithm"] == "lightgbm"
    assert result["winner"]["experiment_id"] == 11
    assert [row["algorithm"] for row in result["ranked"]] == [
        "lightgbm",
        "seasonal_naive",
        "ets",
    ]
    assert result["ranked"][0]["rank"] == 1
    assert result["ranked"][0]["delta_vs_champion"] == pytest.approx(-0.5)
    assert result["ranked"][0]["improvement_pct_vs_champion"] == pytest.approx(5.0)
    assert result["ranked"][0]["beats_threshold"] is True
    assert result["ranked"][1]["role"] == "champion"
    assert result["ranked"][1]["beats_threshold"] is False


@pytest.mark.parametrize("metric", ["mae", "rmse", "pinball", "crps"])
def test_other_lower_is_better_metrics(metric: str) -> None:
    assert is_higher_better(metric) is False
    result = rank_forecast_candidates(
        {
            "primary_metric": metric,
            "min_improvement_pct": 5.0,
            "current_champion": {
                "experiment_id": 1,
                "algorithm": "ets",
                "metric_value": 20.0,
            },
            "candidates": [
                {"experiment_id": 1, "algorithm": "ets", "metrics": {metric: 20.0}},
                {"experiment_id": 2, "algorithm": "tide", "metrics": {metric: 18.0}},
            ],
        }
    )
    assert result["should_promote"] is True
    assert result["winner"]["algorithm"] == "tide"
    assert result["ranked"][0]["improvement_pct_vs_champion"] == pytest.approx(10.0)


def test_higher_is_better_r2_ranking_and_promotion() -> None:
    assert is_higher_better("r2") is True
    result = rank_forecast_candidates(
        {
            "primary_metric": "r2",
            "min_improvement_pct": 5.0,
            "current_champion": {
                "experiment_id": 100,
                "algorithm": "ets",
                "metric_value": 0.80,
            },
            "candidates": [
                {"experiment_id": 100, "algorithm": "ets", "metrics": {"r2": 0.80}},
                {
                    "experiment_id": 101,
                    "algorithm": "lightgbm",
                    "metrics": {"r2": 0.88},
                },
                {
                    "experiment_id": 102,
                    "algorithm": "seasonal_naive",
                    "metrics": {"r2": 0.75},
                },
            ],
        }
    )

    assert result["higher_is_better"] is True
    assert result["should_promote"] is True
    assert result["winner"]["algorithm"] == "lightgbm"
    assert [row["algorithm"] for row in result["ranked"]] == [
        "lightgbm",
        "ets",
        "seasonal_naive",
    ]
    assert result["ranked"][0]["delta_vs_champion"] == pytest.approx(0.08)
    assert result["ranked"][0]["improvement_pct_vs_champion"] == pytest.approx(10.0)
    assert result["ranked"][0]["beats_threshold"] is True


def test_threshold_exact_boundary_and_below_threshold_no_promotion() -> None:
    # Exact 2.0% improvement on smape (10.0 -> 9.8) meets threshold.
    exact = rank_forecast_candidates(
        {
            "primary_metric": "smape",
            "min_improvement_pct": 2.0,
            "current_champion": {
                "experiment_id": 1,
                "algorithm": "ets",
                "metric_value": 10.0,
            },
            "candidates": [
                {"experiment_id": 1, "algorithm": "ets", "metrics": {"smape": 10.0}},
                {
                    "experiment_id": 2,
                    "algorithm": "lightgbm",
                    "metrics": {"smape": 9.8},
                },
            ],
        }
    )
    assert exact["should_promote"] is True
    assert exact["ranked"][0]["beats_threshold"] is True

    # 1.5% improvement (10.0 -> 9.85) is strictly below 2.0% -> no promotion.
    below = rank_forecast_candidates(
        {
            "primary_metric": "smape",
            "min_improvement_pct": 2.0,
            "current_champion": {
                "experiment_id": 1,
                "algorithm": "ets",
                "metric_value": 10.0,
            },
            "candidates": [
                {"experiment_id": 1, "algorithm": "ets", "metrics": {"smape": 10.0}},
                {
                    "experiment_id": 2,
                    "algorithm": "lightgbm",
                    "metrics": {"smape": 9.85},
                },
            ],
        }
    )
    assert below["should_promote"] is False
    assert below["ranked"][0]["algorithm"] == "lightgbm"
    assert below["ranked"][0]["beats_threshold"] is False
    assert "below required 2.00% threshold" in below["reason"]


def test_tie_breaking_keeps_incumbent_champion_ahead_and_is_deterministic() -> None:
    result = rank_forecast_candidates(
        {
            "primary_metric": "rmse",
            "min_improvement_pct": 0.0,
            "current_champion": {
                "experiment_id": 20,
                "algorithm": "z_model",
                "metric_value": 12.5,
            },
            "candidates": [
                {
                    "experiment_id": 21,
                    "algorithm": "a_model",
                    "metrics": {"rmse": 12.5},
                },
                {
                    "experiment_id": 20,
                    "algorithm": "z_model",
                    "metrics": {"rmse": 12.5},
                },
                {
                    "experiment_id": 22,
                    "algorithm": "b_model",
                    "metrics": {"rmse": 12.5},
                },
            ],
        }
    )
    assert result["should_promote"] is False
    assert [row["algorithm"] for row in result["ranked"]] == [
        "z_model",
        "a_model",
        "b_model",
    ]
    assert result["ranked"][0]["is_champion"] is True
    assert all(not row["beats_threshold"] for row in result["ranked"])


def test_first_champion_bootstrap_when_no_champion_exists() -> None:
    result = rank_forecast_candidates(
        {
            "primary_metric": "mae",
            "min_improvement_pct": 5.0,
            "current_champion": None,
            "candidates": [
                {"experiment_id": 1, "algorithm": "ets", "metrics": {"mae": 14.0}},
                {"experiment_id": 2, "algorithm": "lightgbm", "metrics": {"mae": 11.2}},
            ],
        }
    )
    assert result["should_promote"] is True
    assert result["winner"]["algorithm"] == "lightgbm"
    assert result["winner"]["experiment_id"] == 2
    assert result["ranked"][0]["delta_vs_champion"] is None
    assert result["ranked"][0]["improvement_pct_vs_champion"] is None
    assert result["ranked"][0]["beats_threshold"] is True
    assert result["ranked"][1]["beats_threshold"] is False


def test_skips_candidates_missing_primary_metric_or_non_finite() -> None:
    result = rank_forecast_candidates(
        {
            "primary_metric": "smape",
            "candidates": [
                {"experiment_id": 1, "algorithm": "a", "metrics": {"mae": 5.0}},
                {
                    "experiment_id": 2,
                    "algorithm": "b",
                    "metrics": {"smape": math.nan},
                },
                {
                    "experiment_id": 3,
                    "algorithm": "c",
                    "metrics": {"smape": 7.5},
                },
            ],
        }
    )
    assert result["skipped_count"] == 2
    assert len(result["ranked"]) == 1
    assert result["ranked"][0]["algorithm"] == "c"


def test_empty_candidates_and_invalid_inputs() -> None:
    empty = rank_forecast_candidates({"primary_metric": "smape", "candidates": []})
    assert empty["should_promote"] is False
    assert empty["winner"] is None
    assert empty["ranked"] == []

    with pytest.raises(ValueError, match="Unsupported primary_metric"):
        rank_forecast_candidates({"primary_metric": "mape", "candidates": []})

    with pytest.raises(ValueError, match="min_improvement_pct"):
        rank_forecast_candidates(
            {"primary_metric": "smape", "min_improvement_pct": -1.0, "candidates": []}
        )


def test_compute_improvement_pct_zero_baseline() -> None:
    assert compute_improvement_pct(0.0, 0.0, higher_is_better=False) == 0.0
    assert compute_improvement_pct(-1.0, 0.0, higher_is_better=False) == 100.0
    assert compute_improvement_pct(1.0, 0.0, higher_is_better=False) == -100.0
    assert compute_improvement_pct(0.5, 0.0, higher_is_better=True) == 100.0
    assert compute_improvement_pct(-0.5, 0.0, higher_is_better=True) == -100.0
