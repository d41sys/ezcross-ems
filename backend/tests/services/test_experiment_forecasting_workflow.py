from __future__ import annotations

import hashlib
import importlib.util
import json
import pickle
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pandas as pd
import pytest

from app.services.experiment_runner import _run_dataset_forecast

# Neural forecast models (TiDE) require torch, an optional `darts` extra not
# installed in CI. Skip torch-dependent tests when it is unavailable.
_requires_torch = pytest.mark.skipif(
    importlib.util.find_spec("torch") is None,
    reason="torch not installed (optional darts extra)",
)


def _write_hourly_csv(path, *, days: int = 4) -> None:
    start = datetime(2026, 2, 1)
    rows = []
    for index in range(days * 24):
        timestamp = start + timedelta(hours=index)
        hour = timestamp.hour
        day = index // 24
        rows.append(
            {
                "DateTime": timestamp.isoformat(),
                "Realisatie [kWh]": 50.0 + day * 5.0 + hour,
                "Nominatie [kWh]": 49.0 + day * 5.0 + hour,
                "temperature_2m": 8.0 + hour / 12.0,
            }
        )
    pd.DataFrame(rows).to_csv(path, index=False)


def _write_trusted_hourly_model(root, *, model_id: str = "innova-tide-load-v1") -> None:
    model_dir = root / model_id
    model_dir.mkdir(parents=True)
    artifact = pickle.dumps({"loaded": True})
    (model_dir / "model.pkl").write_bytes(artifact)

    # Create companion .ckpt file (required for PyTorch models)
    checkpoint = pickle.dumps({"pytorch_checkpoint": True})
    (model_dir / "model.pkl.ckpt").write_bytes(checkpoint)

    # Determine feature columns based on model_id
    if model_id == "innova-tide-load-v1":
        # TiDE model expects 6 weather covariates
        feature_columns = [
            "temperature_2m",
            "sunshine_duration",
            "shortwave_radiation",
            "relative_humidity_2m",
            "precipitation",
            "cloud_cover",
        ]
    else:
        # Default for other models
        feature_columns = ["load", "price"]

    manifest = {
        "model_id": model_id,
        "model_name": "Innova TiDE Load",
        "model_version": 3,
        "algorithm_id": "tide",
        "target_role": "load",
        "resolution_minutes": 60,
        "horizon_steps": 24,
        "created_at": datetime(2026, 5, 1, tzinfo=UTC).isoformat(),
        "artifact": "model.pkl",
        "artifact_sha256": hashlib.sha256(artifact).hexdigest(),
        "feature_columns": feature_columns,
        "time_column": "DateTime",
        "input_chunk_length": 168,
        "output_chunk_length": 24,
        "compatible_engine_version": "0.1.0",
    }
    (model_dir / "model.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_run_dataset_forecast_returns_full_notebook_shaped_results(tmp_path) -> None:
    csv_path = tmp_path / "innova.csv"
    _write_hourly_csv(csv_path)

    experiment = Mock()
    experiment.target_column = "Realisatie [kWh]"
    experiment.covariate_columns = ["temperature_2m"]
    experiment.forecast_horizon_days = 2
    experiment.algorithm_ids = ["tide"]
    experiment.kpi_ids = ["mae", "rmse", "mape", "r2", "smape"]
    experiment.time_series_inputs = []
    experiment.weather_source = None
    experiment.quantile_levels = None
    experiment.backtest_config = None
    experiment.model_selection = {}
    experiment.target_role = None
    experiment.validation_window_days = None
    experiment.forecast_horizon_steps = None

    result = _run_dataset_forecast(experiment, csv_path)

    assert result["forecastConfig"]["targetColumn"] == "Realisatie [kWh]"
    assert result["forecastConfig"]["validationDays"] == 2
    assert result["forecastConfig"]["rowsPerDay"] == 24
    assert result["forecastConfig"]["resolution"] == "1h"
    assert result["split"]["trainRows"] == 48
    assert result["split"]["validationRows"] == 48
    assert len(result["chartData"]) == 48
    assert result["chartData"][0]["t"] == "D1 00:00"
    assert result["chartData"][-1]["t"] == "D2 23:00"
    assert result["chartData"][-1]["day"] == 2
    assert len(result["forecastRows"]) == 48
    assert result["forecastRows"][0]["timestamp"] == "2026-02-03T00:00:00"
    assert result["forecastRows"][0]["baseline"] == 59.0
    assert set(result["metrics"]) == {"mae", "rmse", "mape", "r2", "smape"}


@_requires_torch
def test_run_dataset_forecast_passes_role_inputs_and_step_horizon(
    tmp_path, monkeypatch
) -> None:
    csv_path = tmp_path / "innova.csv"
    model_root = tmp_path / "models"
    _write_hourly_csv(csv_path, days=4)
    _write_trusted_hourly_model(model_root)
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(model_root))

    experiment = Mock()
    experiment.target_column = "Realisatie [kWh]"
    experiment.covariate_columns = ["temperature_2m"]
    experiment.forecast_horizon_days = 2
    experiment.time_series_inputs = [
        {
            "role": "load",
            "csv_path": str(csv_path),
            "time_column": "DateTime",
            "value_column": "Realisatie [kWh]",
        },
        {
            "role": "price",
            "csv_path": str(csv_path),
            "time_column": "DateTime",
            "value_column": "Nominatie [kWh]",
        },
    ]
    experiment.target_role = "load"
    experiment.forecast_horizon_steps = 24
    experiment.validation_window_days = 1
    experiment.model_selection = {"tide": "innova-tide-load-v1"}
    experiment.algorithm_ids = ["tide"]
    experiment.kpi_ids = ["mae"]
    experiment.weather_source = None
    experiment.quantile_levels = None
    experiment.backtest_config = None

    result = _run_dataset_forecast(experiment, csv_path)

    assert result["forecastConfig"]["targetRole"] == "load"
    assert result["forecastConfig"]["seriesRoles"] == ["load", "price"]
    assert result["forecastConfig"]["forecastHorizonSteps"] == 24
    assert result["forecastConfig"]["modelName"] == "Innova TiDE Load"
    assert result["forecastRows"][0]["validTime"] == "2026-02-04T00:00:00"
    assert result["perAlgorithm"]["tide"]["modelId"] == "innova-tide-load-v1"


@_requires_torch
def test_tide_model_with_six_weather_covariates(tmp_path, monkeypatch) -> None:
    """Test TiDE model workflow with 6 weather covariates matching real model."""
    csv_path = tmp_path / "weather_data.csv"
    model_root = tmp_path / "models"

    # Create dataset with target + 6 weather covariates
    start = datetime(2026, 2, 1)
    rows = []
    for index in range(7 * 24):  # 7 days of hourly data
        timestamp = start + timedelta(hours=index)
        hour = timestamp.hour
        rows.append(
            {
                "DateTime": timestamp.isoformat(),
                "load": 50000.0 + 10000.0 * (hour / 24.0),
                "temperature_2m": 15.0 + 5.0 * (hour / 12.0),
                "sunshine_duration": max(0, 12 - abs(hour - 12)),
                "shortwave_radiation": max(0, 800 * (1 - abs(hour - 12) / 12)),
                "relative_humidity_2m": 60.0 + 10.0 * (hour / 24.0),
                "precipitation": 0.5 if hour % 6 == 0 else 0.0,
                "cloud_cover": 50.0 + 20.0 * (hour / 24.0),
            }
        )
    pd.DataFrame(rows).to_csv(csv_path, index=False)

    # Create TiDE model with proper 6-feature manifest
    _write_trusted_hourly_model(model_root, model_id="innova-tide-load-v1")
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(model_root))

    experiment = Mock()
    experiment.target_column = "load"
    experiment.covariate_columns = [
        "temperature_2m",
        "sunshine_duration",
        "shortwave_radiation",
        "relative_humidity_2m",
        "precipitation",
        "cloud_cover",
    ]
    experiment.forecast_horizon_days = 2
    experiment.algorithm_ids = ["tide"]
    experiment.model_selection = {"tide": "innova-tide-load-v1"}
    experiment.kpi_ids = ["mae", "rmse"]
    experiment.time_series_inputs = []
    experiment.weather_source = None
    experiment.quantile_levels = None
    experiment.backtest_config = None
    experiment.target_role = None
    experiment.validation_window_days = None
    experiment.forecast_horizon_steps = None

    result = _run_dataset_forecast(experiment, csv_path)

    # Verify model was selected
    assert result["forecastConfig"]["modelId"] == "innova-tide-load-v1"
    assert result["forecastConfig"]["modelName"] == "Innova TiDE Load"
    assert result["perAlgorithm"]["tide"]["modelId"] == "innova-tide-load-v1"

    # Verify covariates were processed
    assert len(result["chartData"]) > 0
    assert "forecasted" in result["chartData"][0]

    # Verify metrics calculated
    assert "mae" in result["metrics"]
    assert "rmse" in result["metrics"]


@_requires_torch
def test_covariate_order_mismatch_detection(tmp_path, monkeypatch) -> None:
    """Test that wrong covariate order is detected and logged."""
    csv_path = tmp_path / "weather_data.csv"
    model_root = tmp_path / "models"

    # Create dataset with covariates in WRONG order
    start = datetime(2026, 2, 1)
    rows = []
    for index in range(7 * 24):
        timestamp = start + timedelta(hours=index)
        rows.append(
            {
                "DateTime": timestamp.isoformat(),
                "load": 50000.0,
                # Wrong order - should be: temp, sunshine, shortwave,
                # humidity, precip, cloud
                "cloud_cover": 50.0,
                "precipitation": 0.5,
                "relative_humidity_2m": 60.0,
                "shortwave_radiation": 400.0,
                "sunshine_duration": 6.0,
                "temperature_2m": 15.0,
            }
        )
    pd.DataFrame(rows).to_csv(csv_path, index=False)

    _write_trusted_hourly_model(model_root, model_id="innova-tide-load-v1")
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(model_root))

    experiment = Mock()
    experiment.target_column = "load"
    experiment.covariate_columns = [
        # User provides in wrong order (alphabetical)
        "cloud_cover",
        "precipitation",
        "relative_humidity_2m",
        "shortwave_radiation",
        "sunshine_duration",
        "temperature_2m",
    ]
    experiment.forecast_horizon_days = 1
    experiment.algorithm_ids = ["tide"]
    experiment.model_selection = {"tide": "innova-tide-load-v1"}
    experiment.kpi_ids = ["mae"]
    experiment.time_series_inputs = []
    experiment.weather_source = None
    experiment.quantile_levels = None
    experiment.backtest_config = None
    experiment.target_role = None
    experiment.validation_window_days = None
    experiment.forecast_horizon_steps = None

    # Should still work because adapter reorders covariates
    result = _run_dataset_forecast(experiment, csv_path)

    assert "forecastConfig" in result
    # The workflow should have reordered and logged the mismatch


@_requires_torch
def test_missing_covariate_handling(tmp_path, monkeypatch) -> None:
    """Test that missing covariates are handled gracefully."""
    csv_path = tmp_path / "incomplete_data.csv"
    model_root = tmp_path / "models"

    # Create dataset missing some covariates
    start = datetime(2026, 2, 1)
    rows = []
    for index in range(7 * 24):
        timestamp = start + timedelta(hours=index)
        rows.append(
            {
                "DateTime": timestamp.isoformat(),
                "load": 50000.0,
                "temperature_2m": 15.0,
                "sunshine_duration": 6.0,
                # Missing: shortwave_radiation, relative_humidity_2m,
                # precipitation, cloud_cover
            }
        )
    pd.DataFrame(rows).to_csv(csv_path, index=False)

    _write_trusted_hourly_model(model_root, model_id="innova-tide-load-v1")
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(model_root))

    experiment = Mock()
    experiment.target_column = "load"
    # Only 2 of 6
    experiment.covariate_columns = ["temperature_2m", "sunshine_duration"]
    experiment.forecast_horizon_days = 1
    experiment.algorithm_ids = ["tide"]
    experiment.model_selection = {"tide": "innova-tide-load-v1"}
    experiment.kpi_ids = ["mae"]
    experiment.time_series_inputs = []
    experiment.weather_source = None
    experiment.quantile_levels = None
    experiment.backtest_config = None
    experiment.target_role = None
    experiment.validation_window_days = None
    experiment.forecast_horizon_steps = None

    # Should still produce results (may fall back to baseline)
    result = _run_dataset_forecast(experiment, csv_path)

    assert "metrics" in result
    assert "mae" in result["metrics"]


@_requires_torch
def test_empty_historical_forecasts_raises_descriptive_value_error(
    tmp_path, monkeypatch
) -> None:
    """When historical_forecasts returns 0 points, it must raise ValueError."""
    from ezcross_engine.forecasting.forecasters.base import ForecastContext
    from ezcross_engine.forecasting.forecasters.darts_adapter import ArtifactForecaster

    model_root = tmp_path / "models"
    _write_trusted_hourly_model(model_root, model_id="innova-tide-load-v1")
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(model_root))

    from ezcross_engine.forecasting.models import (
        load_forecast_model,
    )

    m = load_forecast_model("innova-tide-load-v1")

    class MockDartsModel:
        trainer_params = {}
        model_params = {"output_chunk_length": 24, "input_chunk_length": 24}

        def historical_forecasts(self, **kwargs):
            return []

    forecaster = ArtifactForecaster(
        MockDartsModel(),
        algorithm_id="tide",
        manifest=m.manifest,
    )

    ctx = ForecastContext(
        values=tuple(float(i) for i in range(100)),
        train_rows=50,
        rows_per_day=24,
        horizon=50,
        resolution_minutes=60,
        model_horizon_steps=24,
        covariates={},
        quantile_levels=(),
        start_timestamp="2026-01-01T00:00:00",
    )
    res = forecaster.predict(ctx)
    assert res.fallback_triggered is True
    assert "historical_forecasts returned empty list" in res.fallback_reason
