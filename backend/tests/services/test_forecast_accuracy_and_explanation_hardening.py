"""Hardening tests for forecast accuracy, explanation quality, and algorithm recommendation.

Covers Issue #241:
- ForecastAccuracyService input validation, non-finite row filtering, zero-warning SMAPE,
  -0.0 normalization, strict JSON safety, and run_daily_accuracy_update hardening.
- explanations.quality malformed block/payload tolerance, non-finite/bool/non-numeric skipping,
  math.fsum reconstruction accuracy, -0.0 normalization, and strict JSON safety.
- explanation.algorithm_recommendation ScenarioProfile & AlgorithmRecommendation validation,
  post-mutation checks, deterministic tie-breaking, overflow guards, and catalog isolation.
"""

from __future__ import annotations

import json
import math
import sys
import warnings
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.services.explanation.algorithm_recommendation import (
    AlgorithmRecommendation,
    ScenarioProfile,
    _evaluate_algorithm,
    get_algorithm_catalog,
    recommend_algorithms,
)
from app.services.explanations.quality import (
    QualityMetric,
    QualityReport,
    compute_quality,
)
from app.services.forecast_accuracy_service import ForecastAccuracyService


def _is_positive_zero(value: float) -> bool:
    return value == 0.0 and math.copysign(1.0, value) > 0.0


def _assert_strict_json(payload: Any) -> None:
    serialized = json.dumps(payload, allow_nan=False)
    assert isinstance(serialized, str)


def _row(
    predicted: Any,
    actual: Any,
    valid_time: Any = None,
    model_id: str = "tide",
) -> SimpleNamespace:
    if valid_time is None:
        valid_time = datetime.now(UTC) - timedelta(hours=1)
    return SimpleNamespace(
        predicted_value=predicted,
        actual_value=actual,
        valid_time=valid_time,
        model_id=model_id,
    )


def _make_service() -> tuple[ForecastAccuracyService, AsyncMock]:
    service = ForecastAccuracyService(db=AsyncMock())
    mock_repo = AsyncMock()
    service.repo = mock_repo
    return service, mock_repo


# ---------------------------------------------------------------------------
# 1. ForecastAccuracyService hardening
# ---------------------------------------------------------------------------


class TestForecastAccuracyValidation:
    """Validate public method arguments on ForecastAccuracyService."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_id", [0, -1, -100, True, False, 1.5, "1", None])
    async def test_rolling_accuracy_rejects_invalid_experiment_id(
        self, bad_id: Any
    ) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="experiment_id"):
            await service.calculate_rolling_accuracy(experiment_id=bad_id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_days", [0, -1, -7, True, False, 7.0, "7", None])
    async def test_rolling_accuracy_rejects_invalid_window_days(
        self, bad_days: Any
    ) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="window_days"):
            await service.calculate_rolling_accuracy(
                experiment_id=1, window_days=bad_days
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_model", [123, True, ["tide"]])
    async def test_rolling_accuracy_rejects_invalid_model_id(
        self, bad_model: Any
    ) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="model_id"):
            await service.calculate_rolling_accuracy(
                experiment_id=1, model_id=bad_model
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_baseline",
        [
            -0.1,
            -10.0,
            float("nan"),
            float("inf"),
            float("-inf"),
            True,
            False,
            "5.0",
            None,
        ],
    )
    async def test_check_degradation_rejects_invalid_baseline_smape(
        self, bad_baseline: Any
    ) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="baseline_smape"):
            await service.check_degradation_alert(
                experiment_id=1, baseline_smape=bad_baseline
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_threshold",
        [float("nan"), float("inf"), float("-inf"), True, False, "20.0", None],
    )
    async def test_check_degradation_rejects_invalid_threshold_pct(
        self, bad_threshold: Any
    ) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="threshold_pct"):
            await service.check_degradation_alert(
                experiment_id=1, baseline_smape=5.0, threshold_pct=bad_threshold
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_id", [0, -5, True, False, "1"])
    async def test_check_degradation_rejects_invalid_experiment_id(
        self, bad_id: Any
    ) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="experiment_id"):
            await service.check_degradation_alert(
                experiment_id=bad_id, baseline_smape=5.0
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_days", [0, -1, -30, True, False, 30.0, "30", None])
    async def test_time_series_rejects_invalid_days_including_zero(
        self, bad_days: Any
    ) -> None:
        """days=0 previously silently returned 1 day due to max(0, days - 1)."""
        service, _ = _make_service()
        with pytest.raises(ValueError, match="days"):
            await service.get_accuracy_time_series(experiment_id=1, days=bad_days)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_id", [0, -1, True, False, 1.0, None])
    async def test_time_series_rejects_invalid_experiment_id(self, bad_id: Any) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="experiment_id"):
            await service.get_accuracy_time_series(experiment_id=bad_id, days=7)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_hours", [0, -24, True, False, 24.0, "24", None])
    async def test_daily_update_rejects_invalid_lookback_hours(
        self, bad_hours: Any
    ) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="lookback_hours"):
            await service.run_daily_accuracy_update(lookback_hours=bad_hours)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_threshold",
        [float("nan"), float("inf"), float("-inf"), True, False, "20"],
    )
    async def test_daily_update_rejects_invalid_degradation_threshold(
        self, bad_threshold: Any
    ) -> None:
        service, _ = _make_service()
        with pytest.raises(ValueError, match="degradation_threshold_pct"):
            await service.run_daily_accuracy_update(
                degradation_threshold_pct=bad_threshold
            )


class TestForecastAccuracyNumericalHardening:
    """Verify non-finite filtering, zero-warning SMAPE, -0.0 normalization, and JSON safety."""

    @pytest.mark.asyncio
    async def test_rolling_accuracy_filters_non_finite_and_corrupt_rows(self) -> None:
        now = datetime.now(UTC)
        rows = [
            _row(10.0, 10.0, now - timedelta(hours=1)),
            _row(12.0, 10.0, now - timedelta(hours=2)),
            _row(float("nan"), 10.0, now - timedelta(hours=3)),
            _row(10.0, float("inf"), now - timedelta(hours=4)),
            _row(float("-inf"), 10.0, now - timedelta(hours=5)),
            _row(None, 10.0, now - timedelta(hours=6)),
            _row(10.0, None, now - timedelta(hours=7)),
            _row(True, 10.0, now - timedelta(hours=8)),
            _row(10.0, False, now - timedelta(hours=9)),
            _row("bad", 10.0, now - timedelta(hours=10)),
            SimpleNamespace(
                predicted_value=10.0,
                actual_value=10.0,
                valid_time="not-a-datetime",
                model_id="tide",
            ),
            _row(10.0, 10.0, now - timedelta(days=30)),  # outside 7-day window
            _row(10.0, 10.0, now - timedelta(hours=1), model_id="other"),
        ]
        service, repo = _make_service()
        repo.get_by_experiment.return_value = rows

        metrics = await service.calculate_rolling_accuracy(
            experiment_id=1, window_days=7, model_id="tide"
        )

        assert metrics["count"] == 2
        assert metrics["mae"] == pytest.approx(1.0)
        assert all(math.isfinite(v) for v in metrics.values())
        _assert_strict_json(metrics)

    @pytest.mark.asyncio
    async def test_rolling_accuracy_all_corrupt_rows_returns_clean_zeros(self) -> None:
        now = datetime.now(UTC)
        service, repo = _make_service()
        repo.get_by_experiment.return_value = [
            _row(float("nan"), float("nan"), now - timedelta(hours=1)),
            _row(float("inf"), 1.0, now - timedelta(hours=2)),
        ]

        metrics = await service.calculate_rolling_accuracy(experiment_id=1)

        assert metrics == {
            "smape": 0.0,
            "mae": 0.0,
            "rmse": 0.0,
            "r2": 0.0,
            "count": 0,
        }
        _assert_strict_json(metrics)

    @pytest.mark.asyncio
    async def test_rolling_accuracy_all_zeros_no_runtime_warning_and_no_negative_zero(
        self,
    ) -> None:
        now = datetime.now(UTC)
        service, repo = _make_service()
        repo.get_by_experiment.return_value = [
            _row(-0.0, -0.0, now - timedelta(hours=1)),
            _row(0.0, 0.0, now - timedelta(hours=2)),
        ]

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            metrics = await service.calculate_rolling_accuracy(experiment_id=1)

        assert metrics["count"] == 2
        for key in ("smape", "mae", "rmse", "r2"):
            assert _is_positive_zero(metrics[key])
        _assert_strict_json(metrics)

    @pytest.mark.asyncio
    async def test_rolling_accuracy_huge_magnitudes_stay_finite(self) -> None:
        now = datetime.now(UTC)
        service, repo = _make_service()
        repo.get_by_experiment.return_value = [
            _row(1e200, 2e200, now - timedelta(hours=1)),
            _row(3e200, 1e200, now - timedelta(hours=2)),
        ]

        metrics = await service.calculate_rolling_accuracy(experiment_id=1)

        assert metrics["count"] == 2
        assert all(math.isfinite(v) for v in metrics.values())
        assert metrics["rmse"] > 0.0
        _assert_strict_json(metrics)

    @pytest.mark.asyncio
    async def test_rolling_accuracy_opposite_sign_extreme_floats_no_overflow_or_warnings(
        self,
    ) -> None:
        now = datetime.now(UTC)
        service, repo = _make_service()
        repo.get_by_experiment.return_value = [
            _row(1e308, -1e308, now - timedelta(hours=1)),
        ]

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            metrics = await service.calculate_rolling_accuracy(experiment_id=1)

        assert metrics["count"] == 1
        assert metrics["smape"] == pytest.approx(200.0)
        assert metrics["mae"] == sys.float_info.max
        assert metrics["rmse"] == sys.float_info.max
        assert all(math.isfinite(v) for v in metrics.values())
        _assert_strict_json(metrics)

    @pytest.mark.asyncio
    async def test_rolling_accuracy_same_sign_extreme_floats_exact_mae_and_rmse(
        self,
    ) -> None:
        now = datetime.now(UTC)
        service, repo = _make_service()
        repo.get_by_experiment.return_value = [
            _row(1e308, 0.0, now - timedelta(hours=1)),
            _row(1e308, 0.0, now - timedelta(hours=2)),
        ]

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            metrics = await service.calculate_rolling_accuracy(experiment_id=1)

        assert metrics["count"] == 2
        assert metrics["smape"] == pytest.approx(200.0)
        assert metrics["mae"] == 1e308
        assert metrics["rmse"] == 1e308
        assert all(math.isfinite(v) for v in metrics.values())
        _assert_strict_json(metrics)

    @pytest.mark.asyncio
    async def test_rolling_accuracy_terminates_when_small_batch_all_filtered_out(
        self,
    ) -> None:
        old = datetime.now(UTC) - timedelta(days=90)
        service, repo = _make_service()
        repo.get_by_experiment.return_value = [_row(10.0, 10.0, old)]

        metrics = await service.calculate_rolling_accuracy(
            experiment_id=1, window_days=7
        )

        assert metrics["count"] == 0
        assert repo.get_by_experiment.await_count == 1

    @pytest.mark.asyncio
    async def test_check_degradation_alert_edge_cases(self) -> None:
        now = datetime.now(UTC)
        service, repo = _make_service()
        repo.get_by_experiment.return_value = [
            _row(10.0, 10.0, now - timedelta(hours=1)),
        ]

        # baseline_smape = -0.0 normalizes to 0.0 and returns 0.0 degradation
        res_zero = await service.check_degradation_alert(
            experiment_id=1, baseline_smape=-0.0, threshold_pct=-0.0
        )
        assert res_zero["degraded"] is False
        assert _is_positive_zero(res_zero["baseline_smape"])
        assert _is_positive_zero(res_zero["threshold_pct"])
        assert _is_positive_zero(res_zero["degradation_pct"])
        _assert_strict_json(res_zero)

        # Tiny baseline causing float overflow in ratio stays JSON-safe and flags degraded
        repo.get_by_experiment.return_value = [
            _row(20.0, 10.0, now - timedelta(hours=1)),
        ]
        res_overflow = await service.check_degradation_alert(
            experiment_id=1, baseline_smape=1e-320, threshold_pct=20.0
        )
        assert res_overflow["degraded"] is True
        assert math.isfinite(res_overflow["degradation_pct"])
        _assert_strict_json(res_overflow)

    @pytest.mark.asyncio
    async def test_time_series_filters_corrupt_rows_and_emits_no_warnings(self) -> None:
        service, repo = _make_service()
        repo.get_by_time_range.side_effect = [
            [_row(0.0, 0.0), _row(float("nan"), 1.0)],  # day 1: 1 valid zero pair
            [_row(float("nan"), 2.0), _row(None, 3.0)],  # day 2: all corrupt -> None
            [],  # day 3: empty
        ]

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            series = await service.get_accuracy_time_series(experiment_id=1, days=3)

        assert len(series) == 3
        assert series[0]["count"] == 1
        assert _is_positive_zero(series[0]["smape"])
        assert _is_positive_zero(series[0]["mae"])
        assert series[1]["smape"] is None
        assert series[1]["mae"] is None
        assert series[1]["count"] == 0
        assert series[2]["smape"] is None
        assert series[2]["count"] == 0
        _assert_strict_json(series)

    @pytest.mark.asyncio
    async def test_run_daily_accuracy_update_skips_invalid_ids_and_corrupt_rows(
        self,
    ) -> None:
        now = datetime.now(UTC)
        service, repo = _make_service()
        repo.list_experiment_ids_since.return_value = [0, -1, True, 7, 8]
        # Experiment 7 has only corrupt rows; experiment 8 has valid rows
        repo.get_by_time_range.side_effect = [
            [_row(float("nan"), 10.0, now - timedelta(hours=1))],
            [
                _row(20.0, 10.0, now - timedelta(hours=1)),
                _row(float("inf"), 10.0, now - timedelta(hours=2)),
            ],
        ]
        repo.get_by_experiment.return_value = [
            _row(10.0, 10.0, now - timedelta(days=10)),
            _row(20.0, 10.0, now - timedelta(hours=1)),
        ]

        result = await service.run_daily_accuracy_update(
            lookback_hours=24, degradation_threshold_pct=10.0
        )

        assert result["processed_count"] == 1
        assert result["experiments_updated"] == [8]
        assert len(result["degradation_alerts"]) == 1
        assert result["degradation_alerts"][0]["experiment_id"] == 8
        _assert_strict_json(result)


# ---------------------------------------------------------------------------
# 2. explanations/quality.py hardening
# ---------------------------------------------------------------------------


class TestExplanationQualityHardening:
    """Verify malformed block tolerance, non-finite skipping, and math.fsum accuracy."""

    def test_tolerates_non_dict_blocks_and_non_iterable_input(self) -> None:
        mixed_blocks: Any = [
            None,
            42,
            "not-a-dict",
            ["nested"],
            {
                "kind": "residuals",
                "inline_payload": {"summary": {"mae": 1.5, "rmse": 2.0}},
                "quality": {"sample_count": 24},
            },
        ]
        report = compute_quality(mixed_blocks, "forecasting")
        summary = report.summary()
        assert summary["mae"]["value"] == 1.5
        assert summary["rmse"]["value"] == 2.0
        assert report.metrics[0].sample_count == 24
        _assert_strict_json(summary)

        # Non-iterable / string input for blocks returns empty report
        assert compute_quality("not-a-list", "forecasting").metrics == []  # type: ignore[arg-type]

    def test_tolerates_non_dict_inline_payload_summary_quality_components(self) -> None:
        blocks: list[dict[str, Any]] = [
            {
                "kind": "residuals",
                "inline_payload": "corrupt",
                "quality": ["bad"],
            },
            {
                "kind": "uncertainty",
                "inline_payload": {"summary": 12345},
                "quality": None,
            },
            {
                "kind": "objective_decomposition",
                "inline_payload": {"components": "not-a-dict", "total": 10.0},
            },
        ]
        report = compute_quality(blocks, "optimisation")
        assert report.metrics == []
        _assert_strict_json(report.summary())

    @pytest.mark.parametrize(
        "bad_val",
        [
            float("nan"),
            float("inf"),
            float("-inf"),
            "nan",
            "inf",
            "-inf",
            "not-a-number",
            "",
            True,
            False,
            None,
            [],
            {},
        ],
    )
    def test_skips_non_finite_bool_and_non_numeric_metrics(self, bad_val: Any) -> None:
        blocks: list[dict[str, Any]] = [
            {
                "kind": "residuals",
                "inline_payload": {"summary": {"mae": bad_val, "rmse": bad_val}},
                "quality": {"mae": bad_val, "rmse": bad_val, "sample_count": True},
            },
            {
                "kind": "uncertainty",
                "inline_payload": {"summary": {"coverage_p10_p90": bad_val}},
                "quality": {"coverage_p10_p90": bad_val, "sample_count": -5},
            },
        ]
        report = compute_quality(blocks, "forecasting")
        assert report.metrics == []
        _assert_strict_json(report.summary())

    def test_falls_back_to_quality_when_summary_metric_invalid(self) -> None:
        blocks = [
            {
                "kind": "residuals",
                "inline_payload": {"summary": {"mae": float("nan"), "rmse": None}},
                "quality": {"mae": 1.23456, "rmse": "2.5", "sample_count": 48},
            },
            {
                "kind": "uncertainty",
                "inline_payload": {"summary": {"coverage_p10_p90": True}},
                "quality": {"coverage_p10_p90": 0.85, "sample_count": "bad"},
            },
        ]
        report = compute_quality(blocks, "forecasting")
        by_name = {m.name: m for m in report.metrics}
        assert by_name["mae"].value == 1.2346
        assert by_name["mae"].sample_count == 48
        assert by_name["rmse"].value == 2.5
        assert by_name["coverage_p10_p90"].value == 0.85
        assert by_name["coverage_p10_p90"].sample_count is None
        _assert_strict_json(report.summary())

    def test_normalizes_negative_zero_in_metrics_and_summary(self) -> None:
        blocks = [
            {
                "kind": "residuals",
                "inline_payload": {"summary": {"mae": -0.0, "rmse": -0.00001}},
            },
        ]
        report = compute_quality(blocks, "forecasting")
        for m in report.metrics:
            assert _is_positive_zero(m.value)

        # Direct QualityReport.summary() also filters non-finite and normalizes -0.0
        manual_report = QualityReport(
            metrics=[
                QualityMetric(name="mae", direction="lower_is_better", value=-0.0),
                QualityMetric(
                    name="bad_nan", direction="lower_is_better", value=float("nan")
                ),
                QualityMetric(
                    name="bad_inf", direction="lower_is_better", value=float("inf")
                ),
            ]
        )
        summary = manual_report.summary()
        assert list(summary.keys()) == ["mae"]
        assert _is_positive_zero(summary["mae"]["value"])
        _assert_strict_json(summary)

    def test_optimisation_uses_math_fsum_for_cancellation_precision(self) -> None:
        # Bare sum([1e16, 1.0, -1e16]) evaluates to 0.0; math.fsum evaluates to 1.0
        blocks = [
            {
                "kind": "objective_decomposition",
                "inline_payload": {
                    "components": {
                        "large_pos": 1e16,
                        "small": 1.0,
                        "large_neg": -1e16,
                    },
                    "total": 1.0,
                },
            }
        ]
        report = compute_quality(blocks, "optimisation")
        assert len(report.metrics) == 1
        assert _is_positive_zero(report.metrics[0].value)
        _assert_strict_json(report.summary())

    def test_optimisation_skips_invalid_component_values_and_invalid_total(
        self,
    ) -> None:
        # Mixed valid and invalid component entries
        blocks_mixed = [
            {
                "kind": "objective_decomposition",
                "inline_payload": {
                    "components": {
                        "energy": 10.0,
                        "nan_term": float("nan"),
                        "inf_term": float("inf"),
                        "bool_term": True,
                        "str_term": "corrupt",
                    },
                    "total": 9.5,
                },
            }
        ]
        report = compute_quality(blocks_mixed, "optimisation")
        assert len(report.metrics) == 1
        assert report.metrics[0].value == pytest.approx(0.5)
        _assert_strict_json(report.summary())

        # All component entries invalid -> skipped
        blocks_all_bad = [
            {
                "kind": "objective_decomposition",
                "inline_payload": {
                    "components": {"a": float("nan"), "b": True, "c": "bad"},
                    "total": 5.0,
                },
            }
        ]
        assert compute_quality(blocks_all_bad, "optimisation").metrics == []

        # Corrupt total -> skipped
        blocks_bad_total = [
            {
                "kind": "objective_decomposition",
                "inline_payload": {
                    "components": {"a": 10.0},
                    "total": float("nan"),
                },
            }
        ]
        assert compute_quality(blocks_bad_total, "optimisation").metrics == []

        # Explicit valid recomputed_total is honored
        blocks_recomputed = [
            {
                "kind": "objective_decomposition",
                "inline_payload": {
                    "components": {"a": 10.0},
                    "recomputed_total": 11.25,
                    "total": 10.0,
                },
            }
        ]
        report_rec = compute_quality(blocks_recomputed, "optimisation")
        assert report_rec.metrics[0].value == pytest.approx(1.25)
        _assert_strict_json(report_rec.summary())

    def test_optimisation_handles_fsum_overflow_without_raising(self) -> None:
        blocks = [
            {
                "kind": "objective_decomposition",
                "inline_payload": {
                    "components": {"a": 1e308, "b": 1e308},
                    "total": 1e308,
                },
            }
        ]
        report = compute_quality(blocks, "optimisation")
        assert report.metrics == []
        _assert_strict_json(report.summary())


# ---------------------------------------------------------------------------
# 3. explanation/algorithm_recommendation.py hardening
# ---------------------------------------------------------------------------


class TestAlgorithmRecommendationHardening:
    """Validate ScenarioProfile, AlgorithmRecommendation, tie-breaking, and JSON safety."""

    @pytest.mark.parametrize(
        "bad_scope", ["", "   ", "UNKNOWN", "building", "ANY", 123, None]
    )
    def test_rejects_invalid_scope(self, bad_scope: Any) -> None:
        with pytest.raises(ValueError, match="scope"):
            ScenarioProfile(scope=bad_scope)

    @pytest.mark.parametrize("bad_count", [-1, -10, True, False, 1.5, "2", None])
    def test_rejects_invalid_num_buildings_and_num_lecs(self, bad_count: Any) -> None:
        with pytest.raises(ValueError, match="num_buildings"):
            ScenarioProfile(num_buildings=bad_count)
        with pytest.raises(ValueError, match="num_lecs"):
            ScenarioProfile(num_lecs=bad_count)

    @pytest.mark.parametrize("bad_horizon", [0, -24, True, False, 24.0, "24", None])
    def test_rejects_invalid_horizon_hours(self, bad_horizon: Any) -> None:
        with pytest.raises(ValueError, match="horizon_hours"):
            ScenarioProfile(horizon_hours=bad_horizon)

    @pytest.mark.parametrize(
        "bad_float",
        [
            -0.01,
            -5.0,
            float("nan"),
            float("inf"),
            float("-inf"),
            True,
            False,
            "10.0",
            None,
        ],
    )
    def test_rejects_invalid_non_negative_float_fields(self, bad_float: Any) -> None:
        with pytest.raises(ValueError, match="battery_capacity_kwh"):
            ScenarioProfile(battery_capacity_kwh=bad_float)
        with pytest.raises(ValueError, match="pv_capacity_kw"):
            ScenarioProfile(pv_capacity_kw=bad_float)
        with pytest.raises(ValueError, match="total_demand_kw"):
            ScenarioProfile(total_demand_kw=bad_float)

    @pytest.mark.parametrize(
        "bad_speed",
        [
            -0.01,
            1.01,
            float("nan"),
            float("inf"),
            float("-inf"),
            True,
            False,
            "0.5",
            None,
        ],
    )
    def test_rejects_invalid_speed_preference(self, bad_speed: Any) -> None:
        with pytest.raises(ValueError, match="speed_preference"):
            ScenarioProfile(speed_preference=bad_speed)

    @pytest.mark.parametrize(
        "field_name", ["has_battery", "has_pv", "has_ev_charger", "has_heat_pump"]
    )
    def test_rejects_non_bool_flag_fields(self, field_name: str) -> None:
        with pytest.raises(ValueError, match=field_name):
            ScenarioProfile(**{field_name: 1})  # type: ignore[arg-type]

    def test_normalizes_negative_zero_fields_and_accepts_boundary_values(self) -> None:
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=0,
            num_lecs=0,
            battery_capacity_kwh=-0.0,
            pv_capacity_kw=-0.0,
            total_demand_kw=-0.0,
            speed_preference=-0.0,
            horizon_hours=1,
        )
        assert _is_positive_zero(profile.battery_capacity_kwh)
        assert _is_positive_zero(profile.pv_capacity_kw)
        assert _is_positive_zero(profile.total_demand_kw)
        assert _is_positive_zero(profile.speed_preference)

        recs = recommend_algorithms(profile)
        assert len(recs) > 0
        for rec in recs:
            assert 0.0 <= rec.confidence <= 1.0
            assert math.isfinite(rec.confidence)
            _assert_strict_json(rec.to_dict())

    def test_rejects_mutated_profile_and_invalid_recommend_args(self) -> None:
        profile = ScenarioProfile()
        profile.speed_preference = float("nan")
        with pytest.raises(ValueError, match="speed_preference"):
            recommend_algorithms(profile)

        with pytest.raises(ValueError, match="ScenarioProfile"):
            recommend_algorithms("not-a-profile")  # type: ignore[arg-type]

        valid = ScenarioProfile()
        assert recommend_algorithms(valid, max_results=0) == []
        for bad_max in (-1, True, False, 2.5, "3"):
            with pytest.raises(ValueError, match="max_results"):
                recommend_algorithms(valid, max_results=bad_max)  # type: ignore[arg-type]

    def test_algorithm_recommendation_validates_bounds(self) -> None:
        with pytest.raises(ValueError, match="confidence"):
            AlgorithmRecommendation(
                algorithm="MILP", label="MILP", confidence=1.5, rationale="test"
            )
        with pytest.raises(ValueError, match="confidence"):
            AlgorithmRecommendation(
                algorithm="MILP",
                label="MILP",
                confidence=float("nan"),
                rationale="test",
            )
        with pytest.raises(ValueError, match="estimated_optimality_pct"):
            AlgorithmRecommendation(
                algorithm="MILP",
                label="MILP",
                confidence=0.5,
                rationale="test",
                estimated_optimality_pct=-1.0,
            )
        with pytest.raises(ValueError, match="estimated_runtime_s"):
            AlgorithmRecommendation(
                algorithm="MILP",
                label="MILP",
                confidence=0.5,
                rationale="test",
                estimated_runtime_s=float("inf"),
            )

    def test_deterministic_tie_breaking_and_overflow_guards(self) -> None:
        # MILP (0.9) and SAC (0.9) tie -> alphabetical tie-break puts MILP first
        tie_profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=True,
            battery_capacity_kwh=10.0,
            speed_preference=0.5,
            horizon_hours=24,
        )
        recs = recommend_algorithms(tie_profile)
        top_two = [(r.algorithm, r.confidence) for r in recs[:2]]
        assert top_two == [("MILP", 0.9), ("SAC", 0.9)]
        assert recs[0].is_recommended is True
        assert recs[1].is_recommended is False

        # Huge counts must not raise OverflowError and must cap runtime at 300.0
        huge_building = ScenarioProfile(
            scope="BUILDING",
            num_buildings=10**308,
            horizon_hours=10**308,
            has_battery=True,
            battery_capacity_kwh=100.0,
        )
        recs_huge = recommend_algorithms(huge_building)
        milp_rec = next(r for r in recs_huge if r.algorithm == "MILP")
        assert milp_rec.estimated_runtime_s == 300.0
        _assert_strict_json([r.to_dict() for r in recs_huge])

        huge_district = ScenarioProfile(
            scope="DISTRICT",
            num_buildings=10,
            num_lecs=10**308,
        )
        recs_dist = recommend_algorithms(huge_district)
        dist_milp = next(r for r in recs_dist if r.algorithm == "DISTRICT_MILP")
        assert dist_milp.estimated_runtime_s == 300.0
        assert dist_milp.confidence == 0.7
        _assert_strict_json([r.to_dict() for r in recs_dist])

    def test_unknown_catalog_algorithm_returns_none_and_catalog_is_isolated(
        self,
    ) -> None:
        assert (
            _evaluate_algorithm(
                {"algorithm": "UNKNOWN", "scope": "ANY"}, ScenarioProfile()
            )
            is None
        )

        catalog_copy = get_algorithm_catalog()
        catalog_copy[0]["label"] = "MUTATED"
        fresh_catalog = get_algorithm_catalog()
        assert fresh_catalog[0]["label"] != "MUTATED"
