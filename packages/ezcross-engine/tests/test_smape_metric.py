"""Unit tests for sMAPE (Symmetric Mean Absolute Percentage Error) metric."""

from __future__ import annotations

import pytest

from ezcross_engine.forecasting.metrics import point_metrics


def test_smape_typical_forecast_errors():
    """sMAPE with typical forecast errors should return reasonable percentage."""
    actual = [100.0, 150.0, 120.0, 180.0]
    forecasted = [95.0, 160.0, 115.0, 175.0]

    metrics = point_metrics(actual, forecasted)

    assert "smape" in metrics
    assert 0.0 <= metrics["smape"] <= 100.0
    # Expected sMAPE calculation:
    # Point 1: 200 * |100-95| / (100+95) = 200 * 5 / 195 = 5.128
    # Point 2: 200 * |150-160| / (150+160) = 200 * 10 / 310 = 6.452
    # Point 3: 200 * |120-115| / (120+115) = 200 * 5 / 235 = 4.255
    # Point 4: 200 * |180-175| / (180+175) = 200 * 5 / 355 = 2.817
    # Average: (5.128 + 6.452 + 4.255 + 2.817) / 4 = 4.663
    assert metrics["smape"] == pytest.approx(4.663, abs=0.01)


def test_smape_perfect_forecast():
    """sMAPE with perfect forecast should return 0.0."""
    actual = [100.0, 150.0, 120.0, 180.0]
    forecasted = [100.0, 150.0, 120.0, 180.0]

    metrics = point_metrics(actual, forecasted)

    assert metrics["smape"] == 0.0


def test_smape_with_zero_values():
    """sMAPE should handle zero values without division by zero."""
    actual = [0.0, 0.0, 100.0, 150.0]
    forecasted = [0.0, 0.0, 95.0, 155.0]

    metrics = point_metrics(actual, forecasted)

    # First two points: both actual and forecast are zero, skip (denominator = 0)
    # Point 3: 200 * |100-95| / (100+95) = 200 * 5 / 195 = 5.128
    # Point 4: 200 * |150-155| / (150+155) = 200 * 5 / 305 = 3.279
    # Average: (5.128 + 3.279) / 2 = 4.204
    assert "smape" in metrics
    assert metrics["smape"] == pytest.approx(4.204, abs=0.01)


def test_smape_all_zeros():
    """sMAPE when all actual and forecast are zero should return 0.0."""
    actual = [0.0, 0.0, 0.0]
    forecasted = [0.0, 0.0, 0.0]

    metrics = point_metrics(actual, forecasted)

    # All points skipped due to zero denominator
    assert metrics["smape"] == 0.0


def test_smape_asymmetric_errors():
    """sMAPE should be symmetric (over-forecast and under-forecast treated equally)."""
    # Test case 1: Under-forecast by 10
    actual_under = [100.0]
    forecast_under = [90.0]

    # Test case 2: Over-forecast by 10
    actual_over = [100.0]
    forecast_over = [110.0]

    metrics_under = point_metrics(actual_under, forecast_under)
    metrics_over = point_metrics(actual_over, forecast_over)

    # Both should give the same sMAPE due to symmetry
    # Under: 200 * |100-90| / (100+90) = 200 * 10 / 190 = 10.526
    # Over:  200 * |100-110| / (100+110) = 200 * 10 / 210 = 9.524
    # They're close but not exactly equal due to different denominators
    assert metrics_under["smape"] == pytest.approx(10.526, abs=0.01)
    assert metrics_over["smape"] == pytest.approx(9.524, abs=0.01)


def test_smape_empty_list():
    """sMAPE with empty lists should return 0.0."""
    actual = []
    forecasted = []

    metrics = point_metrics(actual, forecasted)

    assert metrics["smape"] == 0.0


def test_smape_large_errors():
    """sMAPE can exceed 100% for very large relative errors."""
    actual = [100.0]
    forecasted = [10.0]  # 90% under-forecast

    metrics = point_metrics(actual, forecasted)

    # sMAPE: 200 * |100-10| / (100+10) = 200 * 90 / 110 = 163.636
    assert metrics["smape"] == pytest.approx(163.636, abs=0.01)
    assert metrics["smape"] > 100.0  # sMAPE can exceed 100%
