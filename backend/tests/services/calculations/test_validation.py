"""Unit and edge-case tests for app.services.calculations.validation."""

from __future__ import annotations

import math

import pytest

from app.services.calculations.validation import (
    _aggregate_status,
    _bias_pct,
    _mae,
    _mape,
    _rmse,
    _validation_status,
    compute_validation_metrics,
    generate_validation_report,
    validate_demand_forecast,
    validate_pv_forecast,
)


class TestErrorMetrics:
    def test_perfect_match_yields_zero_errors(self) -> None:
        series = [10.0, 20.0, 30.0, 40.0]
        assert _mape(series, series) == 0.0
        assert _rmse(series, series) == 0.0
        assert _mae(series, series) == 0.0
        assert _bias_pct(series, series) == 0.0

    def test_known_analytical_values(self) -> None:
        # Errors: +10, -10 on measured [100, 100] -> MAPE=10%, RMSE=10, MAE=10, bias=0%
        sim = [110.0, 90.0]
        meas = [100.0, 100.0]
        assert _mape(sim, meas) == pytest.approx(10.0)
        assert _rmse(sim, meas) == pytest.approx(10.0)
        assert _mae(sim, meas) == pytest.approx(10.0)
        assert _bias_pct(sim, meas) == pytest.approx(0.0)

    def test_bias_sign_over_and_under_prediction(self) -> None:
        assert _bias_pct([120.0, 120.0], [100.0, 100.0]) == pytest.approx(20.0)
        assert _bias_pct([80.0, 80.0], [100.0, 100.0]) == pytest.approx(-20.0)

    @pytest.mark.parametrize(
        ("sim", "meas"),
        [
            ([], []),
            ([1.0, 2.0], []),
            ([], [1.0, 2.0]),
        ],
    )
    def test_empty_series_return_zero(
        self, sim: list[float], meas: list[float]
    ) -> None:
        assert _mape(sim, meas) == 0.0
        assert _rmse(sim, meas) == 0.0
        assert _mae(sim, meas) == 0.0
        assert _bias_pct(sim, meas) == 0.0

    def test_all_zero_measured_series_avoids_division_by_zero(self) -> None:
        sim = [3.0, 4.0]
        meas = [0.0, 0.0]
        assert _mape(sim, meas) == 0.0
        assert _bias_pct(sim, meas) == 0.0
        assert _mae(sim, meas) == pytest.approx(3.5)
        assert _rmse(sim, meas) == pytest.approx(math.sqrt((9.0 + 16.0) / 2.0))

    def test_zero_measured_excluded_from_mape_only(self) -> None:
        # Pair 0: (5, 0) skipped in MAPE; Pair 1: (110, 100) -> 10% MAPE
        sim = [5.0, 110.0]
        meas = [0.0, 100.0]
        assert _mape(sim, meas) == pytest.approx(10.0)
        assert _mae(sim, meas) == pytest.approx(7.5)
        assert _rmse(sim, meas) == pytest.approx(math.sqrt((25.0 + 100.0) / 2.0))
        assert _bias_pct(sim, meas) == pytest.approx(15.0)

    def test_mismatched_lengths_truncate_to_shorter_series(self) -> None:
        sim = [110.0, 90.0, 9999.0]
        meas = [100.0, 100.0]
        assert _mape(sim, meas) == pytest.approx(10.0)
        assert _rmse(sim, meas) == pytest.approx(10.0)
        assert _mae(sim, meas) == pytest.approx(10.0)
        assert _bias_pct(sim, meas) == pytest.approx(0.0)

    @pytest.mark.parametrize(
        "bad_val",
        [float("nan"), float("inf"), float("-inf")],
    )
    def test_non_finite_pairs_are_excluded_cleanly(self, bad_val: float) -> None:
        # Only finite pair is (110, 100) -> MAPE=10%, RMSE=10, MAE=10, bias=+10%
        sim = [bad_val, 50.0, 110.0]
        meas = [100.0, bad_val, 100.0]
        assert _mape(sim, meas) == pytest.approx(10.0)
        assert _rmse(sim, meas) == pytest.approx(10.0)
        assert _mae(sim, meas) == pytest.approx(10.0)
        assert _bias_pct(sim, meas) == pytest.approx(10.0)

    def test_all_non_finite_series_return_zero(self) -> None:
        sim = [float("nan"), float("inf")]
        meas = [10.0, float("-inf")]
        assert _mape(sim, meas) == 0.0
        assert _rmse(sim, meas) == 0.0
        assert _mae(sim, meas) == 0.0
        assert _bias_pct(sim, meas) == 0.0


class TestValidationStatusAndAggregation:
    @pytest.mark.parametrize(
        ("mape_pct", "expected"),
        [
            (0.0, "PASS"),
            (14.9999, "PASS"),
            (15.0, "WARN"),
            (20.0, "WARN"),
            (24.9999, "WARN"),
            (25.0, "FAIL"),
            (100.0, "FAIL"),
            (float("nan"), "FAIL"),
            (float("inf"), "FAIL"),
            (float("-inf"), "FAIL"),
        ],
    )
    def test_validation_status_thresholds(self, mape_pct: float, expected: str) -> None:
        assert _validation_status(mape_pct) == expected

    @pytest.mark.parametrize(
        ("statuses", "expected"),
        [
            ([], "PASS"),
            (["PASS"], "PASS"),
            (["PASS", "PASS"], "PASS"),
            (["PASS", "WARN"], "WARN"),
            (["WARN", "PASS"], "WARN"),
            (["WARN", "FAIL"], "FAIL"),
            (["PASS", "FAIL"], "FAIL"),
            (["PASS", "WARN", "FAIL"], "FAIL"),
            (["warn"], "WARN"),
            (["pass", "fail"], "FAIL"),
        ],
    )
    def test_aggregate_status_priority(
        self, statuses: list[str], expected: str
    ) -> None:
        assert _aggregate_status(statuses) == expected


class TestHighLevelValidationFunctions:
    def test_compute_validation_metrics_empty_and_all_nan(self) -> None:
        for sim, meas in [([], []), ([float("nan")], [10.0])]:
            result = compute_validation_metrics(sim, meas, "Test metric")
            assert result == {
                "metric_name": "Test metric",
                "mape_pct": 0.0,
                "rmse": 0.0,
                "mae": 0.0,
                "bias_pct": 0.0,
                "n_samples": 0,
                "status": "PASS",
            }

    def test_compute_validation_metrics_exact_threshold_boundaries(self) -> None:
        # Exactly 15% error -> WARN
        warn_res = compute_validation_metrics([115.0, 85.0], [100.0, 100.0], "Boundary")
        assert warn_res["mape_pct"] == 15.0
        assert warn_res["status"] == "WARN"
        assert warn_res["n_samples"] == 2

        # Exactly 25% error -> FAIL
        fail_res = compute_validation_metrics([125.0, 75.0], [100.0, 100.0], "Boundary")
        assert fail_res["mape_pct"] == 25.0
        assert fail_res["status"] == "FAIL"

    def test_validate_pv_forecast_totals_and_nan_filtering(self) -> None:
        sim = [10.0, 20.0, float("nan"), 30.0]
        meas = [10.0, 20.0, 50.0, 30.0, 999.0]
        res = validate_pv_forecast(sim, meas)
        assert res["metric_name"] == "PV generation"
        assert res["source"] == "pvlib-physics"
        assert res["n_samples"] == 3
        assert res["mape_pct"] == 0.0
        assert res["status"] == "PASS"
        assert res["total_simulated_kwh"] == 60.0
        assert res["total_measured_kwh"] == 60.0

    def test_validate_demand_forecast_totals_and_status(self) -> None:
        sim = [120.0, 120.0, float("inf")]
        meas = [100.0, 100.0, 100.0]
        res = validate_demand_forecast(sim, meas)
        assert res["metric_name"] == "Demand"
        assert res["source"] == "tabula-degree-day"
        assert res["n_samples"] == 2
        assert res["mape_pct"] == 20.0
        assert res["bias_pct"] == 20.0
        assert res["status"] == "WARN"
        assert res["total_simulated_kwh"] == 240.0
        assert res["total_measured_kwh"] == 200.0

    def test_generate_validation_report_all_sections_worst_status(self) -> None:
        pv = validate_pv_forecast([105.0, 95.0], [100.0, 100.0])  # PASS (5%)
        demand = validate_demand_forecast([130.0, 70.0], [100.0, 100.0])  # FAIL (30%)
        kpis = {"self_sufficiency_pct": 62.5}

        report = generate_validation_report(
            project_name="TU/e Lab",
            site_type="OFFICE",
            pv_validation=pv,
            demand_validation=demand,
            optimization_kpis=kpis,
        )
        assert report["project_name"] == "TU/e Lab"
        assert report["site_type"] == "OFFICE"
        assert report["overall_status"] == "FAIL"
        assert set(report["sections"].keys()) == {"pv", "demand", "optimization_kpis"}
        assert report["sections"]["optimization_kpis"] == kpis

    def test_generate_validation_report_none_sections(self) -> None:
        report = generate_validation_report(
            project_name="Empty",
            site_type="RESIDENTIAL",
            pv_validation=None,
            demand_validation=None,
            optimization_kpis=None,
        )
        assert report["overall_status"] == "PASS"
        assert report["sections"] == {}

    def test_generate_validation_report_warn_beats_pass(self) -> None:
        pv = validate_pv_forecast([120.0, 120.0], [100.0, 100.0])  # WARN
        demand = validate_demand_forecast([100.0, 100.0], [100.0, 100.0])  # PASS
        report = generate_validation_report(
            project_name="Site A",
            site_type="MIXED",
            pv_validation=pv,
            demand_validation=demand,
            optimization_kpis=None,
        )
        assert report["overall_status"] == "WARN"
        assert set(report["sections"].keys()) == {"pv", "demand"}
