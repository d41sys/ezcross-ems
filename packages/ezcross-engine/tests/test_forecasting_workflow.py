from __future__ import annotations

import hashlib
import json
import pickle
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from ezcross_engine.forecasting import run_forecasting_workflow
from ezcross_engine.forecasting.forecasters import ForecastContext, ForecastResult


def _write_hourly_csv(path: Path, *, days: int = 5) -> None:
    start = datetime(2026, 1, 1)
    rows = []
    for index in range(days * 24):
        timestamp = start + timedelta(hours=index)
        hour = timestamp.hour
        day = index // 24
        rows.append(
            {
                "DateTime": timestamp.isoformat(),
                "Realisatie [kWh]": 100.0 + day * 10.0 + hour,
                "Nominatie [kWh]": 98.0 + day * 10.0 + hour,
                "temperature_2m": 5.0 + hour / 10.0,
                "hour": hour,
            }
        )
    pd.DataFrame(rows).to_csv(path, index=False)


def _write_quarter_hour_csv(path: Path, *, days: int = 4) -> None:
    start = datetime(2026, 1, 1)
    rows = []
    for index in range(days * 96):
        timestamp = start + timedelta(minutes=15 * index)
        day = index // 96
        slot = index % 96
        rows.append(
            {
                "DateTime": timestamp.isoformat(),
                "Realisatie [kWh]": 100.0 + day * 10.0 + slot / 4,
                "Nominatie [kWh]": 98.0 + day * 10.0 + slot / 4,
                "temperature_2m": 5.0 + slot / 100.0,
            }
        )
    pd.DataFrame(rows).to_csv(path, index=False)


def _write_trusted_model(root: Path) -> None:
    model_dir = root / "innova-tide-load-v1"
    model_dir.mkdir(parents=True)
    artifact = pickle.dumps({"loaded": True})
    (model_dir / "model.pkl").write_bytes(artifact)
    # Write companion .pkl.ckpt file (production code expects both)
    (model_dir / "model.pkl.ckpt").write_bytes(artifact)
    manifest = {
        "model_id": "innova-tide-load-v1",
        "model_name": "Innova TiDE Load",
        "model_version": 3,
        "algorithm_id": "tide",
        "target_role": "load",
        "resolution_minutes": 15,
        "horizon_steps": 96,
        "created_at": datetime(2026, 5, 1, tzinfo=UTC).isoformat(),
        "artifact": "model.pkl",
        "artifact_sha256": hashlib.sha256(artifact).hexdigest(),
        "feature_columns": ["load", "price"],
        "time_column": "DateTime",
        "input_chunk_length": 168,
        "output_chunk_length": 96,
        "compatible_engine_version": "0.1.0",
    }
    (model_dir / "model.json").write_text(json.dumps(manifest), encoding="utf-8")


def _write_trusted_model_v2(
    root: Path,
    *,
    trained_resolution_minutes: int = 60,
    min_resolution_minutes: int = 15,
    max_resolution_minutes: int = 60,
    output_chunk_length: int = 24,
) -> None:
    """Write a v2 manifest model with explicit training + inference constraints."""
    model_dir = root / "innova-tide-load-v1"
    model_dir.mkdir(parents=True)
    artifact = pickle.dumps({"loaded": True})
    (model_dir / "model.pkl").write_bytes(artifact)
    manifest = {
        "model_id": "innova-tide-load-v1",
        "model_name": "Innova TiDE Load",
        "model_version": 3,
        "algorithm_id": "tide",
        "target_role": "load",
        "created_at": datetime(2026, 5, 1, tzinfo=UTC).isoformat(),
        "artifact": "model.pkl",
        "artifact_sha256": hashlib.sha256(artifact).hexdigest(),
        "compatible_engine_version": "0.1.0",
        "training_config": {
            "input_chunk_length": 168,
            "output_chunk_length": output_chunk_length,
            "trained_resolution_minutes": trained_resolution_minutes,
            "trained_covariates": ["load", "price"],
            "time_column": "DateTime",
        },
        "inference_constraints": {
            "min_resolution_minutes": min_resolution_minutes,
            "max_resolution_minutes": max_resolution_minutes,
            "min_horizon_steps": 1,
            "max_horizon_steps": None,
            "required_covariates": [],
            "optional_covariates": ["load", "price"],
        },
        # v1 compat field used by workflow for covariate ordering
        "feature_columns": ["load", "price"],
    }
    (model_dir / "model.json").write_text(json.dumps(manifest), encoding="utf-8")


def _patch_model_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bypass Darts/PyTorch artifact loading for workflow integration tests.

    Reads the real manifest (with v1→v2 migration) but substitutes a fake
    artifact so tests can exercise model selection, config validation, and
    resampling without torch/darts installed.
    """
    from ezcross_engine.forecasting import workflow as wf_module
    from ezcross_engine.forecasting.models import (
        LoadedForecastModel,
        _manifest_path,
        _read_manifest,
        _resolve_model_dir,
    )

    def _fake_load(model_id: str, model_dir: str | Path | None = None) -> LoadedForecastModel:
        root = _resolve_model_dir(model_dir)
        manifest = _read_manifest(_manifest_path(model_id, root))
        return LoadedForecastModel(
            manifest=manifest,
            artifact={"fake_loaded": True},
            artifact_path=root / model_id / "model.pkl",
        )

    monkeypatch.setattr(wf_module, "load_forecast_model", _fake_load)


def test_run_forecasting_workflow_returns_full_validation_forecast(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "forecast.csv"
    _write_hourly_csv(csv_path, days=5)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        covariate_columns=["temperature_2m", "hour"],
        validation_days=2,
        algorithm_ids=["tide"],
        kpi_ids=["mae", "rmse", "mape", "r2", "smape"],
    )

    assert result["forecastConfig"]["targetColumn"] == "Realisatie [kWh]"
    assert result["forecastConfig"]["covariateColumns"] == ["temperature_2m", "hour"]
    assert result["split"]["validationRows"] == 48
    assert result["split"]["trainRows"] == 72
    assert len(result["chartData"]) == 48
    assert result["chartData"][0]["t"] == "D1 00:00"
    assert result["chartData"][-1]["t"] == "D2 23:00"
    assert result["chartData"][-1]["day"] == 2
    assert len(result["forecastRows"]) == 48
    assert result["forecastRows"][0]["timestamp"] == "2026-01-04T00:00:00"
    assert result["forecastRows"][0]["actual"] == pytest.approx(130.0)
    assert result["forecastRows"][0]["forecasted"] == pytest.approx(120.0)
    assert result["forecastRows"][0]["baseline"] == pytest.approx(128.0)
    assert set(result["metrics"]) == {"mae", "rmse", "mape", "r2", "smape"}
    assert result["perAlgorithm"]["tide"]["kpis"] == result["metrics"]


def test_run_forecasting_workflow_rejects_target_covariate_overlap(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "forecast.csv"
    _write_hourly_csv(csv_path)

    with pytest.raises(ValueError, match="target_column cannot also be a covariate"):
        run_forecasting_workflow(
            csv_path=csv_path,
            target_column="Realisatie [kWh]",
            covariate_columns=["Realisatie [kWh]"],
            validation_days=1,
            algorithm_ids=["tide"],
            kpi_ids=["mae"],
        )


def test_run_forecasting_workflow_scores_nomination_on_the_scored_hours(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "forecast.csv"
    _write_hourly_csv(csv_path, days=5)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        covariate_columns=["temperature_2m"],
        validation_days=2,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
    )

    comparison = result["baselineComparison"]
    # Nomination is 2 kWh under the realisation every hour; seasonal naive repeats
    # yesterday, which is 10 kWh under, so the model loses by 8 on all 48 hours.
    assert comparison["column"] == "Nominatie [kWh]"
    assert comparison["rows"] == 48
    assert comparison["baseline"]["mae"] == pytest.approx(2.0)
    assert comparison["model"]["mae"] == pytest.approx(result["metrics"]["mae"])
    assert comparison["mae_delta"] == pytest.approx(8.0)
    assert comparison["mae_delta_ci95"] == [pytest.approx(8.0), pytest.approx(8.0)]
    assert comparison["significant"] is True
    assert result["effective_config"]["baseline"] == comparison


def test_run_forecasting_workflow_has_no_baseline_when_target_is_the_nomination(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "forecast.csv"
    _write_hourly_csv(csv_path, days=5)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Nominatie [kWh]",
        validation_days=2,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
    )

    assert result["baselineComparison"] is None


@pytest.mark.parametrize("column", ["Nominatie [kWh]", "Onbalans Vol [kWh]"])
def test_run_forecasting_workflow_rejects_nomination_derived_covariates(
    tmp_path: Path,
    column: str,
) -> None:
    csv_path = tmp_path / "forecast.csv"
    _write_hourly_csv(csv_path)

    with pytest.raises(ValueError, match="scoring reference only"):
        run_forecasting_workflow(
            csv_path=csv_path,
            target_column="Realisatie [kWh]",
            covariate_columns=["temperature_2m", column],
            validation_days=1,
            algorithm_ids=["seasonal_naive"],
            kpi_ids=["mae"],
        )


def _write_issued_weather_csv(path: Path, *, days: int = 20) -> None:
    """Hourly load driven by temperature, plus a 48 h-lead temperature forecast."""
    start = datetime(2026, 1, 1)
    rows = []
    for index in range(days * 24):
        timestamp = start + timedelta(hours=index)
        temperature = 5.0 + (index % 24) / 2.0 + (index // 24 % 3)
        rows.append(
            {
                "DateTime": timestamp.isoformat(),
                "Realisatie [kWh]": 100.0 + 4.0 * temperature,
                "temperature_2m": temperature,
                "temperature_2m_same": temperature,
                "temperature_2m_d2": temperature + 3.0,
            }
        )
    pd.DataFrame(rows).to_csv(path, index=False)


class _CovariateEcho:
    """Forecasts each output row as the covariate it was given for that row."""

    name = "seasonal_naive"
    supports_quantiles = False

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        point = []
        for origin, steps in ctx.blocks():
            seen = ctx.window_covariates(origin)["temperature_2m"]
            point.extend(seen[origin + step] for step in range(steps))
        return ForecastResult(point=point)


def _issued_run(
    csv_path: Path,
    issued: dict[str, dict[str, object]] | None,
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> dict:
    if monkeypatch is not None:
        monkeypatch.setattr(
            "ezcross_engine.forecasting.workflow.build_forecaster",
            lambda *args, **kwargs: _CovariateEcho(),
        )
    return run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        covariate_columns=["temperature_2m"],
        validation_days=3,
        forecast_horizon_hours=40,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
        issued_covariates=issued,
    )


def test_issued_weather_replaces_observed_weather_from_each_issue_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_path = tmp_path / "weather.csv"
    _write_issued_weather_csv(csv_path)
    frame = pd.read_csv(csv_path)
    scored = frame["temperature_2m"].tolist()[-72:]

    observed = _issued_run(csv_path, None, monkeypatch)
    issued = _issued_run(
        csv_path,
        {"temperature_2m": {"column": "temperature_2m_d2", "lead_hours": 48}},
        monkeypatch,
    )

    def points(result: dict) -> list[float]:
        return [row["forecasted"] for row in result["forecastRows"]]

    # Without issued weather the model sees the observation on scored hours (an
    # oracle); with it, the forecast that was published before the issue time.
    assert points(observed) == pytest.approx(scored)
    assert points(issued) == pytest.approx([value + 3.0 for value in scored])
    assert issued["effective_config"]["issued_covariates"] == {
        "temperature_2m": {"column": "temperature_2m_d2", "lead_hours": 48}
    }


def test_issued_weather_published_after_the_issue_time_is_rejected(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "weather.csv"
    _write_issued_weather_csv(csv_path)

    # A 40 h forecast reaches 39 h past its issue time; a 24 h-lead forecast for
    # those hours was published after the issue time.
    with pytest.raises(ValueError, match="not available at the issue time"):
        _issued_run(
            csv_path,
            {"temperature_2m": {"column": "temperature_2m_d2", "lead_hours": 24}},
        )


def test_issued_weather_with_gaps_in_the_forecast_period_is_rejected(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "weather.csv"
    _write_issued_weather_csv(csv_path)
    frame = pd.read_csv(csv_path)
    frame.loc[len(frame) - 30, "temperature_2m_d2"] = None
    frame.to_csv(csv_path, index=False)

    with pytest.raises(ValueError, match="empty row"):
        _issued_run(
            csv_path,
            {"temperature_2m": {"column": "temperature_2m_d2", "lead_hours": 48}},
        )


def test_issued_weather_must_name_a_selected_covariate(tmp_path: Path) -> None:
    csv_path = tmp_path / "weather.csv"
    _write_issued_weather_csv(csv_path)

    with pytest.raises(ValueError, match="not among the covariate columns"):
        _issued_run(
            csv_path,
            {"cloud_cover": {"column": "temperature_2m_d2", "lead_hours": 48}},
        )


def test_run_forecasting_workflow_uses_calendar_days_for_quarter_hour_data(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "quarter-hour.csv"
    _write_quarter_hour_csv(csv_path, days=4)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        covariate_columns=["temperature_2m"],
        validation_days=1,
        forecast_horizon_steps=96,
        algorithm_ids=["lstm"],
        kpi_ids=["mae"],
    )

    assert result["forecastConfig"]["sourceRowsPerDay"] == 96
    assert result["forecastConfig"]["rowsPerDay"] == 96
    assert result["forecastConfig"]["resolution"] == "15min"
    assert result["forecastConfig"]["resolutionMinutes"] == 15
    assert result["forecastConfig"]["forecastHorizonSteps"] == 96
    assert result["forecastConfig"]["forecastHorizonLabel"] == "96 steps at 15 min"
    assert result["split"]["validationRows"] == 96
    assert len(result["chartData"]) == 96
    assert result["chartData"][0]["t"] == "D1 00:00"
    assert result["chartData"][1]["t"] == "D1 00:15"
    assert result["chartData"][95]["t"] == "D1 23:45"
    assert result["chartData"][-1]["day"] == 1
    assert result["forecastRows"][0]["validTime"] == "2026-01-04T00:00:00"
    assert (
        result["forecastRows"][0]["forecast"] == result["forecastRows"][0]["forecasted"]
    )
    assert result["forecastRows"][0]["targetRole"] == "load"
    assert result["forecastRows"][0]["modelName"] == "seasonal-naive"
    assert result["forecastRows"][0]["modelVersion"] == 1
    assert "updateTime" in result["forecastRows"][0]
    assert "asOf" in result["forecastRows"][0]


def test_run_forecasting_workflow_accepts_role_based_time_series_inputs(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "roles.csv"
    _write_quarter_hour_csv(csv_path, days=4)

    result = run_forecasting_workflow(
        time_series_inputs=[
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
        ],
        target_role="load",
        validation_window_days=1,
        forecast_horizon_steps=96,
        algorithm_ids=["tide", "xgboost"],
        kpi_ids=["mae"],
    )

    assert result["forecastConfig"]["seriesRoles"] == ["load", "price"]
    assert result["forecastConfig"]["targetRole"] == "load"
    assert result["split"]["validationRows"] == 96
    assert set(result["perAlgorithm"]) == {"tide", "xgboost"}
    assert result["perAlgorithm"]["tide"]["modelName"] == "seasonal-naive"


def test_run_forecasting_workflow_loads_selected_trusted_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_path = tmp_path / "roles.csv"
    model_root = tmp_path / "models"
    _write_quarter_hour_csv(csv_path, days=4)
    _write_trusted_model(model_root)
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(model_root))

    result = run_forecasting_workflow(
        time_series_inputs=[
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
        ],
        target_role="load",
        validation_window_days=1,
        forecast_horizon_steps=96,
        algorithm_ids=["tide"],
        kpi_ids=["mae"],
        model_selection={"tide": "innova-tide-load-v1"},
    )

    assert result["forecastConfig"]["modelName"] == "Innova TiDE Load"
    assert result["forecastConfig"]["modelVersion"] == 3
    assert result["forecastConfig"]["artifactSha256"]
    assert result["forecastRows"][0]["modelName"] == "Innova TiDE Load"
    assert result["forecastRows"][0]["modelVersion"] == 3
    assert result["perAlgorithm"]["tide"]["modelId"] == "innova-tide-load-v1"
    assert result["perAlgorithm"]["tide"]["artifactSha256"]


def test_run_forecasting_workflow_skips_model_covariates_absent_from_dataset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pre-trained model may declare covariates the uploaded dataset lacks.

    Regression for experiment 89: innova-tide-load-v1 was trained with weather
    covariates (temperature_2m, ...) but the dataset had only the load column.
    validate_inference_config defaults covariate_columns to the model's trained
    covariates when none are requested, so the workflow tried df["temperature_2m"]
    and raised KeyError. The workflow must drop absent covariates and still run.
    """
    csv_path = tmp_path / "load_only.csv"
    model_root = tmp_path / "models"
    _write_quarter_hour_csv(csv_path, days=4)  # has no "load"/"price" columns
    _write_trusted_model_v2(model_root)  # trained_covariates: ["load", "price"]
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(model_root))
    _patch_model_loading(monkeypatch)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        covariate_columns=[],  # user supplies none -> model defaults kick in
        validation_days=1,
        forecast_horizon_steps=96,
        algorithm_ids=["tide"],
        kpi_ids=["mae"],
        model_selection={"tide": "innova-tide-load-v1"},
    )

    # Ran to completion instead of raising KeyError, and reported no covariates
    # since none of the model's trained covariates existed in the dataset.
    assert result["forecastConfig"]["covariateColumns"] == []
    assert result["forecastRows"]


def test_run_forecasting_workflow_rejects_missing_selected_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_path = tmp_path / "roles.csv"
    _write_quarter_hour_csv(csv_path, days=4)
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(tmp_path / "models"))

    with pytest.raises(ValueError, match="could not be loaded"):
        run_forecasting_workflow(
            csv_path=csv_path,
            target_column="Realisatie [kWh]",
            covariate_columns=["temperature_2m"],
            validation_days=1,
            forecast_horizon_steps=96,
            algorithm_ids=["tide"],
            kpi_ids=["mae"],
            model_selection={"tide": "missing-model"},
        )


def test_run_forecasting_workflow_rejects_short_dataset_instead_of_clipping(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "short.csv"
    _write_hourly_csv(csv_path, days=4)

    with pytest.raises(ValueError, match="Dataset is too short.*requested 60 day"):
        run_forecasting_workflow(
            csv_path=csv_path,
            target_column="Realisatie [kWh]",
            covariate_columns=["temperature_2m"],
            validation_days=60,
            algorithm_ids=["tide"],
            kpi_ids=["mae"],
        )
