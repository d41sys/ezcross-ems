"""Tests for forecasting dataset and model artifact seeding in seed_demo.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.seed_demo import (
    _FORECAST_DATASET_NAME,
    _FORECAST_MODEL_IDS,
    FORECAST_CSV,
    _upsert_forecasting_model_artifacts,
)
from app.services.library_service import LibraryService

needs_forecast_csv = pytest.mark.skipif(
    not FORECAST_CSV.exists(),
    reason="the forecasting dataset is not shipped in this repo",
)


@needs_forecast_csv
def test_forecast_csv_path_and_name() -> None:
    """FORECAST_CSV must point to data_with_avg_weather_openmeteo.csv and exist."""
    assert FORECAST_CSV.name == "data_with_avg_weather_openmeteo.csv"
    assert FORECAST_CSV.exists(), f"Expected {FORECAST_CSV} to exist"
    assert _FORECAST_DATASET_NAME == "data_with_avg_weather_openmeteo"


@needs_forecast_csv
def test_forecast_csv_contains_required_openmeteo_columns() -> None:
    """The seeded dataset must contain target, baseline, and 6 weather covariates."""
    metadata = LibraryService.extract_csv_metadata(FORECAST_CSV)
    columns = metadata.get("columns", [])
    required_weather = [
        "temperature_2m",
        "sunshine_duration",
        "shortwave_radiation",
        "relative_humidity_2m",
        "precipitation",
        "cloud_cover",
    ]
    for col in required_weather:
        assert col in columns, (
            f"Expected weather covariate '{col}' in {FORECAST_CSV.name}"
        )
    assert "Realisatie [kWh]" in columns, "Expected target 'Realisatie [kWh]'"
    assert "Nominatie [kWh]" in columns, "Expected baseline 'Nominatie [kWh]'"


def test_upsert_forecasting_model_artifacts_preserves_existing_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a model directory already has model.json, it must not be overwritten."""
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(tmp_path))

    # Pre-create an existing model.json for tide
    tide_dir = tmp_path / _FORECAST_MODEL_IDS["tide"]
    tide_dir.mkdir(parents=True, exist_ok=True)
    custom_manifest = {
        "custom": "existing_real_manifest",
        "model_id": _FORECAST_MODEL_IDS["tide"],
    }
    (tide_dir / "model.json").write_text(json.dumps(custom_manifest))
    # Run seeder helper
    _upsert_forecasting_model_artifacts()

    # The existing model.json must be untouched
    content = json.loads((tide_dir / "model.json").read_text())
    assert content == custom_manifest, "Existing model.json was overwritten by seeder"

    # Other models without model.json should have been created
    lstm_dir = tmp_path / _FORECAST_MODEL_IDS["lstm"]
    assert (lstm_dir / "model.json").exists()


@needs_forecast_csv
def test_forecast_results_payload_contains_explorable_rows() -> None:
    """The forecast results payload must drive real explanation blocks:
    non-empty forecastRows with actual/forecasted/error for every row
    computed by the real forecasting engine workflow."""
    from app.seed_demo import _forecast_results_payload

    payload = _forecast_results_payload(dataset_id=123)
    rows = payload["forecastRows"]
    assert len(rows) == 168, "7-day demo forecast must carry 168 hourly rows"
    for row in rows:
        assert row["actual"] is not None
        assert row["forecasted"] is not None
        assert abs(row["error"] - (row["forecasted"] - row["actual"])) < 1e-4
        assert row["p10"] <= row["p90"]
    config = payload["forecastConfig"]
    assert config["algorithmId"] == "seasonal_naive"
    assert payload["datasetId"] == 123
    assert "mae" in payload["metrics"]
    assert "rmse" in payload["metrics"]


@pytest.mark.skipif(
    not (
        Path(__file__).parents[2] / "packages/metalearn/data/datasets/metalearn_data_15"
    ).exists(),
    reason="the MetaLearn datasets are not shipped in this repo",
)
def test_optimisation_results_payload_shape() -> None:
    from app.seed_demo import _LEC_BUILDING_NAMES, _optimisation_results_payload

    try:
        payload = _optimisation_results_payload()
    except Exception as exc:
        # The MetaLearnCop aggregator always solves with Gurobi; the pip
        # size-limited license cannot hold the 5-building, 96-step model.
        if "size-limited license" in str(exc):
            pytest.skip("needs a full Gurobi license")
        raise
    assert (
        "cost_saving" in payload["metrics"]
        or "aggregator_margin_eur" in payload["metrics"]
    )
    assert payload["metrics"].get("aggregator_margin_eur", 0) > 0
    assert len(payload["aggregatorChartData"]) == 96, (
        "Substation chart needs 96 15-min points"
    )
    assert "metalearn_gurobi_aggregator" in payload["perAlgorithm"]
    assert payload["buildingNames"] == list(_LEC_BUILDING_NAMES)
