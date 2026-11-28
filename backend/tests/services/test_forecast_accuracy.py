"""Tests for forecast accuracy service.

Note: These are unit tests focused on the calculation logic.
Integration tests with real database will be added separately.
"""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from app.models.forecast_actual import ForecastActual
from app.services.forecast_accuracy_service import ForecastAccuracyService


def _make_mock_actual(
    predicted: float, actual: float, valid_time: datetime, model_id: str = "tide"
) -> Mock:
    """Create a mock ForecastActual for testing."""
    mock = Mock(spec=ForecastActual)
    mock.predicted_value = predicted
    mock.actual_value = actual
    mock.valid_time = valid_time
    mock.model_id = model_id
    mock.error = predicted - actual
    return mock


@pytest.mark.asyncio
async def test_calculate_rolling_accuracy_basic():
    """Test basic rolling accuracy calculation with consistent error."""
    # Mock repository
    mock_repo = AsyncMock()

    # Create 10 actuals with consistent 5-unit error (timezone-naive to match service)
    base_time = datetime.utcnow() - timedelta(days=1)
    actuals = [
        _make_mock_actual(100.0 + i, 95.0 + i, base_time + timedelta(hours=i))
        for i in range(10)
    ]
    mock_repo.get_by_experiment.return_value = actuals

    # Create service with mocked repo
    mock_db = AsyncMock()
    service = ForecastAccuracyService(mock_db)
    service.repo = mock_repo

    metrics = await service.calculate_rolling_accuracy(
        experiment_id=1,
        window_days=7,
    )

    # Should have calculated metrics
    assert metrics["count"] == 10
    assert metrics["smape"] > 0
    assert metrics["mae"] > 0
    assert metrics["rmse"] > 0
    # R² can be negative if prediction is worse than mean (this is valid)
    assert metrics["r2"] is not None

    # With consistent 5-unit error on values ~100, MAE should be ~5
    assert 4.5 <= metrics["mae"] <= 5.5


@pytest.mark.asyncio
async def test_calculate_rolling_accuracy_empty_dataset():
    """Test with no actuals returns zeros."""
    mock_repo = AsyncMock()
    mock_repo.get_by_experiment.return_value = []

    mock_db = AsyncMock()
    service = ForecastAccuracyService(mock_db)
    service.repo = mock_repo

    metrics = await service.calculate_rolling_accuracy(
        experiment_id=1,
        window_days=7,
    )

    assert metrics["count"] == 0
    assert metrics["smape"] == 0.0
    assert metrics["mae"] == 0.0
    assert metrics["rmse"] == 0.0
    assert metrics["r2"] == 0.0


@pytest.mark.asyncio
async def test_calculate_rolling_accuracy_performance():
    """Test that vectorized operations handle large datasets efficiently."""
    import time

    mock_repo = AsyncMock()

    # Create 2000 actuals within the time window (recent, within 1 day)
    base_time = datetime.utcnow() - timedelta(hours=12)
    actuals = []
    for i in range(2000):
        # Spread across 12 hours (2000 records every ~20 seconds)
        time_offset = timedelta(seconds=i * 20)
        actuals.append(
            _make_mock_actual(
                100.0 + (i % 100), 95.0 + (i % 100), base_time + time_offset
            )
        )

    # Simulate batch processing
    def mock_get_by_experiment(experiment_id, limit, offset):
        start = offset
        end = min(offset + limit, len(actuals))
        return actuals[start:end]

    mock_repo.get_by_experiment.side_effect = mock_get_by_experiment

    mock_db = AsyncMock()
    service = ForecastAccuracyService(mock_db)
    service.repo = mock_repo

    start = time.time()
    metrics = await service.calculate_rolling_accuracy(
        experiment_id=1,
        window_days=7,  # All actuals are within last 7 days
    )
    elapsed = time.time() - start

    # Should process 2000 rows quickly (vectorized NumPy)
    assert elapsed < 1.0

    # Should have processed all actuals
    assert metrics["count"] == 2000
    assert metrics["mae"] > 0


@pytest.mark.asyncio
async def test_check_degradation_alert_no_degradation():
    """Test degradation check when accuracy is stable."""
    mock_repo = AsyncMock()

    base_time = datetime.utcnow() - timedelta(days=1)
    actuals = [
        _make_mock_actual(100.0 + i, 95.0 + i, base_time + timedelta(hours=i))
        for i in range(10)
    ]
    mock_repo.get_by_experiment.return_value = actuals

    mock_db = AsyncMock()
    service = ForecastAccuracyService(mock_db)
    service.repo = mock_repo

    result = await service.check_degradation_alert(
        experiment_id=1,
        baseline_smape=5.0,  # Similar to current
        threshold_pct=20.0,
    )

    assert result["degraded"] is False
    assert result["degradation_pct"] < 20.0
    assert result["baseline_smape"] == 5.0
    assert result["threshold_pct"] == 20.0


@pytest.mark.asyncio
async def test_check_degradation_alert_degraded():
    """Test degradation check when accuracy has degraded."""
    mock_repo = AsyncMock()

    base_time = datetime.utcnow() - timedelta(days=1)
    actuals = [
        _make_mock_actual(100.0 + i, 95.0 + i, base_time + timedelta(hours=i))
        for i in range(10)
    ]
    mock_repo.get_by_experiment.return_value = actuals

    mock_db = AsyncMock()
    service = ForecastAccuracyService(mock_db)
    service.repo = mock_repo

    # Current SMAPE is ~5%, baseline is 1% (5x worse)
    result = await service.check_degradation_alert(
        experiment_id=1,
        baseline_smape=1.0,
        threshold_pct=20.0,
    )

    assert result["degraded"] is True
    assert result["degradation_pct"] > 20.0
    assert result["current_smape"] > result["baseline_smape"]


@pytest.mark.asyncio
async def test_get_accuracy_time_series():
    """Test time series accuracy calculation."""
    mock_repo = AsyncMock()

    base_time = datetime.utcnow() - timedelta(days=1)
    actuals = [
        _make_mock_actual(100.0 + i, 95.0 + i, base_time + timedelta(hours=i))
        for i in range(10)
    ]
    mock_repo.get_by_time_range.return_value = actuals

    mock_db = AsyncMock()
    service = ForecastAccuracyService(mock_db)
    service.repo = mock_repo

    time_series = await service.get_accuracy_time_series(
        experiment_id=1,
        days=7,
    )

    # days=7 covers the last 7 calendar days including today: one point per day
    assert len(time_series) == 7

    # Each point should have required fields
    for point in time_series:
        assert "date" in point
        assert "smape" in point
        assert "mae" in point
        assert "count" in point
