"""Forecast playground API: model catalog, run configuration and runs list."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.experiment import Experiment, ExperimentStatus
from app.models.experiment_schedule import ExperimentSchedule
from app.services import experiment_runner, forecast_task_service, library_service
from app.services.job_service import NO_WORKER, create_in_memory_job_service
from app.services.schedule_service import run_due_schedules
from app.tasks.experiment_task import run_experiment_task


class _DummyResult:
    id = "celery-task-id"


def _csv_bytes(days: int = 14) -> bytes:
    """Hourly load with a daily sine and a weekday offset; 'Datum' timestamps."""
    start = datetime(2026, 3, 2)
    lines = ["Datum,load_kw,temp_c"]
    for i in range(days * 24):
        ts = start + timedelta(hours=i)
        load = 50 + 10 * math.sin(2 * math.pi * (i % 24) / 24) + 3 * ((i // 24) % 7)
        lines.append(f"{ts:%Y-%m-%d %H:%M:%S},{load:.3f},{5 + (i % 24) / 4:.2f}")
    return "\n".join(lines).encode()


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(forecast_task_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(experiment_runner, "UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def empty_model_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No trained artifacts: pretrained models must report unavailable."""
    registry = tmp_path / "model-artifacts"
    registry.mkdir()
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(registry))


@pytest.fixture
def queued_runs(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    queued: list[int] = []

    def _delay(experiment_id: int) -> _DummyResult:
        queued.append(experiment_id)
        return _DummyResult()

    monkeypatch.setattr(run_experiment_task, "delay", _delay)
    return queued


async def _create_task(
    client: AsyncClient,
    *,
    model_id: str,
    advanced_config: dict[str, Any],
    covariates: list[str] | None = None,
) -> int:
    workspaces = await client.get("/api/v1/workspaces")
    workspace_id = workspaces.json()[0]["id"]
    upload = await client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "Playground CSV", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("load.csv", BytesIO(_csv_bytes()), "text/csv")},
    )
    assert upload.status_code == 201, upload.text
    task = await client.post(
        "/api/v1/forecast-tasks",
        json={
            "name": "Playground",
            "forecast_type": "electric_demand",
            "dataset_id": upload.json()["id"],
            "target_column": "load_kw",
            "timestamp_column": "Datum",
            "selected_covariates": covariates or [],
            "model_id": model_id,
            "advanced_config": advanced_config,
        },
    )
    assert task.status_code == 201, task.text
    return task.json()["id"]


async def _experiment(db: AsyncSession, experiment_id: int) -> Experiment:
    exp = await db.get(Experiment, experiment_id)
    assert exp is not None
    return exp


@pytest.mark.asyncio
async def test_a_forecast_run_that_can_not_be_queued_has_failed(
    auth_client: AsyncClient,
    db: AsyncSession,
    upload_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = await _create_task(
        auth_client, model_id="seasonal_naive", advanced_config={}
    )

    def no_broker(_experiment_id: int) -> None:
        raise ConnectionError("no broker")

    monkeypatch.setattr(run_experiment_task, "delay", no_broker)
    response = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert response.status_code == 503, response.text
    run = (await db.execute(select(Experiment))).scalar_one()
    assert run.status == ExperimentStatus.FAILED
    assert run.error_message == NO_WORKER


@pytest.mark.asyncio
async def test_model_catalog_lists_runnable_models(
    auth_client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "IOE_DIGIRES_DIR", tmp_path)  # no M1 inputs here
    resp = await auth_client.get(
        "/api/v1/forecast-tasks/model-catalog",
        params={"forecast_type": "electric_demand"},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["engines"] == [
        {
            "id": "ezcross",
            "name": "ezcross-engine",
            "description": body["engines"][0]["description"],
        }
    ]
    models = {m["id"]: m for m in body["models"]}
    assert body["models"][0]["id"] == "auto"
    assert set(models) == {
        "auto",
        "seasonal_naive",
        "ets",
        "quantile_gbm",
        "tide",
        "lstm",
        "gru",
        "xgboost",
        "innova_m1_tide",
    }
    assert models["innova_m1_tide"]["available"] is False  # empty IOE_DIGIRES_DIR
    assert models["ets"]["available"] is True  # statsmodels is a backend dependency
    assert models["quantile_gbm"]["lookback"]["editable"] is True
    for pretrained in ("tide", "lstm", "gru", "xgboost"):
        assert models[pretrained]["available"] is False
        assert models[pretrained]["unavailable_reason"]
    assert body["auto"]["candidates"] == ["seasonal_naive", "ets", "quantile_gbm"]


@pytest.mark.asyncio
async def test_model_catalog_rejects_unknown_forecast_type(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.get(
        "/api/v1/forecast-tasks/model-catalog", params={"forecast_type": "gas"}
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_the_schedule_of_a_task_runs_it_as_run_does(
    auth_client: AsyncClient, db: AsyncSession, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client,
        model_id="ets",
        covariates=["temp_c"],
        advanced_config={"horizon_hours": 48, "validation_days": 3},
    )
    await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")
    by_hand = await _experiment(db, queued_runs[0])
    set_up = await auth_client.put(
        f"/api/v1/forecast-tasks/{task_id}/schedule",
        json={
            "first_run_at": "2026-01-01T06:00:00Z",
            "timezone": "UTC",
            "repeat_every_days": 1,
        },
    )
    assert set_up.status_code == 200, set_up.text

    service = create_in_memory_job_service(dispatcher=lambda job: job.job_id)
    jobs = await run_due_schedules(db, job_service=service)

    made = [
        await _experiment(db, job.target_id)
        for job in jobs
        if job.target_id is not None
    ]
    [run] = [run for run in made if run.forecast_task_id == task_id]
    for column in (
        "dataset_id",
        "target_column",
        "covariate_columns",
        "algorithm_ids",
        "kpi_ids",
        "forecast_horizon_steps",
        "validation_window_days",
        "forecast_run_config",
        "workspace_id",
    ):
        assert getattr(run, column) == getattr(by_hand, column), column
    assert run.source_schedule_id is not None
    runs = await auth_client.get(f"/api/v1/forecast-tasks/{task_id}/runs")
    assert run.id in [item["experiment_id"] for item in runs.json()]


@pytest.mark.asyncio
async def test_a_schedule_that_is_moved_stays_at_its_new_time(
    auth_client: AsyncClient, db: AsyncSession, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client,
        model_id="ets",
        covariates=["temp_c"],
        advanced_config={"horizon_hours": 48, "validation_days": 3},
    )
    service = create_in_memory_job_service(dispatcher=lambda job: job.job_id)

    for first_run_at in ("2026-01-01T06:00:00Z", "2026-01-01T14:00:00Z"):
        set_up = await auth_client.put(
            f"/api/v1/forecast-tasks/{task_id}/schedule",
            json={
                "first_run_at": first_run_at,
                "timezone": "UTC",
                "repeat_every_days": 1,
            },
        )
        assert set_up.status_code == 200, set_up.text
        db.expire_all()
        await run_due_schedules(db, job_service=service)

    db.expire_all()
    next_run = await db.scalar(
        select(ExperimentSchedule.next_run_at).where(
            ExperimentSchedule.forecast_task_id == task_id
        )
    )
    assert next_run is not None and next_run.astimezone(UTC).hour == 14


@pytest.mark.asyncio
async def test_run_stores_validated_model_config_on_experiment(
    auth_client: AsyncClient, db: AsyncSession, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client,
        model_id="ets",
        covariates=["temp_c", "not_a_column"],
        advanced_config={
            "engine_id": "ezcross",
            "horizon_hours": 24,
            "lookback_days": 10,
            "model_params": {"ets": {"trend": "add", "seasonal": "mul", "bogus": 1}},
            "validation_days": 3,
            "rolling_backtest_windows": 2,
            "rolling_stride": 12,
            "quantiles": [0.9, 0.1, 0.5],
        },
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 200, run.text
    exp = await _experiment(db, run.json()["experiment_id"])
    assert queued_runs == [exp.id]
    assert exp.algorithm_ids == ["ets"]
    assert exp.validation_window_days == 3
    assert exp.quantile_levels == [0.1, 0.5, 0.9]
    assert exp.covariate_columns == ["temp_c"]
    assert exp.backtest_config == {
        "windows": 2,
        "stride_hours": 12,
        "horizon_hours": 24,
    }
    config = exp.forecast_run_config
    assert config["requested_model_id"] == "ets"
    assert config["model_params"] == {
        "ets": {"trend": "add", "seasonal": "mul", "seasonal_period": "day"}
    }
    assert config["lookback_days"] == {"ets": 10}
    assert config["time_column"] == "Datum"
    assert config["ignored_covariates"] == ["not_a_column"]


@pytest.mark.asyncio
async def test_auto_run_records_candidates_with_their_default_lookback(
    auth_client: AsyncClient, db: AsyncSession, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client,
        model_id="auto",
        advanced_config={"model_params": {"seasonal_naive": {"season": "week"}}},
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 200, run.text
    exp = await _experiment(db, run.json()["experiment_id"])
    config = exp.forecast_run_config
    assert exp.algorithm_ids == ["auto"]
    assert config["auto_candidates"] == ["seasonal_naive", "ets", "quantile_gbm"]
    assert config["model_params"]["seasonal_naive"] == {"season": "week"}
    assert config["lookback_days"] == {
        "seasonal_naive": None,
        "ets": 28,
        "quantile_gbm": 90,
    }
    assert exp.backtest_config is None


@pytest.mark.asyncio
async def test_run_records_issue_lead_and_computed_calendar_covariates(
    auth_client: AsyncClient, db: AsyncSession, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client,
        model_id="quantile_gbm",
        covariates=["temp_c", "hour", "solar_elevation", "not_a_column"],
        advanced_config={"horizon_hours": 40, "latitude": 52.1},
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 200, run.text
    exp = await _experiment(db, run.json()["experiment_id"])
    config = exp.forecast_run_config
    # The CSV has no hour/solar_elevation column: the engine computes them, so they are kept.
    assert exp.covariate_columns == ["temp_c", "hour", "solar_elevation"]
    assert config["computed_covariates"] == ["hour", "solar_elevation"]
    assert config["ignored_covariates"] == ["not_a_column"]
    # A 40 h forecast for day D is issued 15 h before D starts.
    assert config["horizon_hours"] == 40
    assert config["issue_lead_hours"] == 15
    assert (config["latitude"], config["longitude"]) == (52.1, 5.4697)


@pytest.mark.asyncio
async def test_run_records_the_site_and_data_time_zones_and_defaults_to_none(
    auth_client: AsyncClient, db: AsyncSession, upload_dir: Path, queued_runs: list[int]
) -> None:
    with_zone = await _create_task(
        auth_client,
        model_id="seasonal_naive",
        advanced_config={
            "horizon_hours": 40,
            "timezone": "Europe/Amsterdam",
            "data_timezone": "UTC",
        },
    )
    without_zone = await _create_task(
        auth_client, model_id="seasonal_naive", advanced_config={"horizon_hours": 40}
    )

    configs = []
    for task_id in (with_zone, without_zone):
        run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")
        assert run.status_code == 200, run.text
        configs.append(
            (await _experiment(db, run.json()["experiment_id"])).forecast_run_config
        )

    assert (configs[0]["timezone"], configs[0]["data_timezone"]) == (
        "Europe/Amsterdam",
        "UTC",
    )
    assert (configs[1]["timezone"], configs[1]["data_timezone"]) == (None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("advanced_config", "bad_name"),
    [
        ({"timezone": "Mars/Olympus"}, "Mars/Olympus"),
        ({"timezone": "Europe/Amsterdam", "data_timezone": "UTC+1"}, "UTC+1"),
        ({"timezone": 42}, "42"),
    ],
)
async def test_run_rejects_an_unknown_time_zone(
    auth_client: AsyncClient,
    upload_dir: Path,
    queued_runs: list[int],
    advanced_config: dict[str, Any],
    bad_name: str,
) -> None:
    task_id = await _create_task(
        auth_client, model_id="seasonal_naive", advanced_config=advanced_config
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 422
    assert bad_name in run.json()["detail"] and "IANA" in run.json()["detail"]
    assert queued_runs == []


@pytest.mark.asyncio
async def test_auto_runs_only_the_chosen_candidates(
    auth_client: AsyncClient, db: AsyncSession, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client,
        model_id="auto",
        advanced_config={"auto_candidates": ["quantile_gbm", "seasonal_naive", "tide"]},
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 200, run.text
    exp = await _experiment(db, run.json()["experiment_id"])
    # Catalog order is kept; the unavailable pretrained TiDE is dropped.
    assert exp.forecast_run_config["auto_candidates"] == [
        "seasonal_naive",
        "quantile_gbm",
    ]


@pytest.mark.asyncio
async def test_auto_without_a_runnable_candidate_is_rejected(
    auth_client: AsyncClient, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client, model_id="auto", advanced_config={"auto_candidates": ["tide"]}
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 422
    assert "auto candidate" in run.json()["detail"]
    assert queued_runs == []


@pytest.mark.asyncio
async def test_test_range_sets_validation_window_and_cuts_the_data_after_it(
    auth_client: AsyncClient, db: AsyncSession, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client,
        model_id="seasonal_naive",
        advanced_config={
            "validation_days": 1,
            "test_start": "2026-03-03",
            "test_end": "2026-03-05",
        },
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 200, run.text
    exp = await _experiment(db, run.json()["experiment_id"])
    # Three inclusive test days replace the trailing 1-day window; rows from 6 March on are dropped.
    assert exp.validation_window_days == 3
    assert exp.forecast_run_config["data_end"] == "2026-03-06"
    assert exp.forecast_run_config["test_start"] == "2026-03-03"


@pytest.mark.asyncio
async def test_test_range_that_ends_before_it_starts_is_rejected(
    auth_client: AsyncClient, upload_dir: Path, queued_runs: list[int]
) -> None:
    task_id = await _create_task(
        auth_client,
        model_id="seasonal_naive",
        advanced_config={"test_start": "2026-03-05", "test_end": "2026-03-03"},
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 422
    assert "test range" in run.json()["detail"]
    assert queued_runs == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model_id", "advanced_config", "detail"),
    [
        ("tide", {}, "unavailable"),
        ("arima", {}, "unknown model"),
        ("ets", {"engine_id": "metalearn"}, "engine"),
    ],
)
async def test_run_rejects_unrunnable_configuration(
    auth_client: AsyncClient,
    upload_dir: Path,
    queued_runs: list[int],
    model_id: str,
    advanced_config: dict[str, Any],
    detail: str,
) -> None:
    task_id = await _create_task(
        auth_client, model_id=model_id, advanced_config=advanced_config
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 422
    assert detail in run.json()["detail"]
    assert queued_runs == []


@pytest.mark.asyncio
async def test_runs_list_reports_real_workflow_results_newest_first(
    auth_client: AsyncClient,
    db: AsyncSession,
    upload_dir: Path,
    queued_runs: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run the actual runner + engine workflow, then read the runs list."""
    monkeypatch.setattr(
        experiment_runner, "_dispatch_auto_explanation", lambda **_: None
    )
    task_id = await _create_task(
        auth_client,
        model_id="ets",
        covariates=["hour"],
        advanced_config={
            "horizon_hours": 40,
            "validation_days": 2,
            "lookback_days": 7,
            "model_params": {"ets": {"trend": "none", "seasonal": "add"}},
            "rolling_backtest_windows": 2,
            "rolling_stride": 24,
        },
    )
    first = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")
    second = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")
    first_id, second_id = first.json()["experiment_id"], second.json()["experiment_id"]

    await experiment_runner.run_experiment(first_id, db)

    resp = await auth_client.get(f"/api/v1/forecast-tasks/{task_id}/runs")

    assert resp.status_code == 200, resp.text
    runs = resp.json()
    assert [r["experiment_id"] for r in runs] == [second_id, first_id]
    queued, completed = runs
    assert queued["status"] == "queued"
    assert queued["metrics"] is None
    assert queued["chosen_model_id"] is None
    assert completed["status"] == "completed", completed["error_message"]
    assert completed["model_id"] == "ets"
    assert completed["model_label"] == "Holt-Winters (ETS)"
    assert completed["chosen_model_id"] == "ets"
    assert completed["fallback_reason"] is None
    assert completed["primary_metric"] == "rmse"
    assert {"mae", "rmse", "smape", "wql"} <= set(completed["metrics"])
    assert completed["duration_sec"] is not None
    assert (completed["horizon_hours"], completed["issue_lead_hours"]) == (40, 15)

    exp = await _experiment(db, first_id)
    await db.refresh(exp)
    effective = exp.results["effective_config"]
    assert effective["lookback_days"] == 7
    assert effective["model_params"]["trend"] == "none"
    assert exp.results["backtest"]["folds"] == 2
    assert effective["computed_covariates"] == ["hour"]
    # One 40 h forecast per test day, issued at 09:00 the day before, scored on its day only.
    windows = exp.results["forecastWindows"]
    assert [w["issued_at"] for w in windows] == [
        "2026-03-13T09:00:00",
        "2026-03-14T09:00:00",
    ]
    assert [sum(r["scored"] for r in w["rows"]) for w in windows] == [24, 24]
    assert len(exp.results["forecastRows"]) == 48
