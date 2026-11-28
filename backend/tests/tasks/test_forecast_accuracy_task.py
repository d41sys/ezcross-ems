"""Tests for forecast accuracy Celery task."""

from app.tasks.forecast_accuracy_task import update_forecast_accuracy


def test_update_forecast_accuracy_basic():
    """Test that the task runs without errors."""
    result = update_forecast_accuracy()

    # Should return a dictionary with expected keys
    assert isinstance(result, dict)
    assert "processed_count" in result
    assert "experiments_updated" in result
    assert "degradation_alerts" in result

    # Currently returns placeholder values
    assert result["processed_count"] == 0
    assert result["experiments_updated"] == []
    assert result["degradation_alerts"] == []
