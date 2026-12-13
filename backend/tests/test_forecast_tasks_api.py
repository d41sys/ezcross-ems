"""Integration and API tests for Forecast Tasks endpoints."""

import datetime
import math
from io import BytesIO
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.services import forecast_task_service, library_service


@pytest.mark.asyncio
async def test_create_forecast_task_with_defaults(auth_client: AsyncClient):
    # Test electric demand defaults
    payload = {
        "name": "District Demand Forecast",
        "forecast_type": "electric_demand",
    }
    resp = await auth_client.post("/api/v1/forecast-tasks", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "District Demand Forecast"
    assert data["forecast_type"] == "electric_demand"
    assert data["primary_metric"] == "rmse"
    assert "rmse" in data["metrics"]
    assert "mae" in data["metrics"]
    assert data["model_id"] == "auto"

    # Test PV generation defaults
    resp_pv = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Rooftop PV Forecast", "forecast_type": "pv_generation"},
    )
    assert resp_pv.status_code == 201
    assert resp_pv.json()["primary_metric"] == "mae"

    # Test Market price defaults
    resp_price = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Day-ahead Price Forecast", "forecast_type": "market_price"},
    )
    assert resp_price.status_code == 201
    assert resp_price.json()["primary_metric"] == "mae"

    # Test Heat demand defaults
    resp_heat = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "District Heat Forecast", "forecast_type": "heat_demand"},
    )
    assert resp_heat.status_code == 201
    assert resp_heat.json()["primary_metric"] == "rmse"


@pytest.mark.asyncio
async def test_get_and_list_forecast_tasks(auth_client: AsyncClient):
    # Create two tasks
    await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Task 1", "forecast_type": "electric_demand"},
    )
    resp2 = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Task 2", "forecast_type": "heat_demand"},
    )
    task2_id = resp2.json()["id"]

    # List
    list_resp = await auth_client.get("/api/v1/forecast-tasks")
    assert list_resp.status_code == 200
    tasks = list_resp.json()
    assert len(tasks) >= 2
    task_ids = [t["id"] for t in tasks]
    assert task2_id in task_ids

    # Get single
    get_resp = await auth_client.get(f"/api/v1/forecast-tasks/{task2_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["name"] == "Task 2"


@pytest.mark.asyncio
async def test_update_forecast_task_resets_incompatible_fields(
    auth_client: AsyncClient,
):
    create_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={
            "name": "Initial Demand",
            "forecast_type": "electric_demand",
            "target_column": "power_kw",
        },
    )
    task_id = create_resp.json()["id"]
    assert create_resp.json()["primary_metric"] == "rmse"
    assert create_resp.json()["target_column"] == "power_kw"

    # Changing forecast_type to pv_generation should reset target_column and update primary_metric to mae
    patch_resp = await auth_client.patch(
        f"/api/v1/forecast-tasks/{task_id}",
        json={"forecast_type": "pv_generation"},
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()
    assert updated["forecast_type"] == "pv_generation"
    assert updated["primary_metric"] == "mae"
    assert updated["target_column"] is None


@pytest.mark.asyncio
async def test_historical_crawl_is_refused_without_provider(auth_client: AsyncClient):
    create_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "API Crawl Task", "forecast_type": "electric_demand"},
    )
    task_id = create_resp.json()["id"]

    # Test invalid date range (start >= end)
    inv_crawl = await auth_client.post(
        f"/api/v1/forecast-tasks/{task_id}/historical-data/crawl",
        json={
            "provider": "ioe",
            "endpoint": "urn:ngsi-ld:Building:001",
            "start_date": "2026-05-10T00:00:00Z",
            "end_date": "2026-05-01T00:00:00Z",
        },
    )
    assert inv_crawl.status_code == 422

    # No NGSI-LD Context Broker URL is configured: a valid request must be
    # refused with 503 rather than fabricating data.
    crawl_resp = await auth_client.post(
        f"/api/v1/forecast-tasks/{task_id}/historical-data/crawl",
        json={
            "provider": "ioe",
            "endpoint": "urn:ngsi-ld:Building:001",
            "start_date": "2026-04-01T00:00:00Z",
            "end_date": "2026-04-30T00:00:00Z",
        },
    )
    assert crawl_resp.status_code == 503

    # Nothing was attached to the task
    task_data = (await auth_client.get(f"/api/v1/forecast-tasks/{task_id}")).json()
    assert task_data["dataset_id"] is None
    assert task_data["eda_profile"] is None


@pytest.mark.asyncio
async def test_forecast_covariates_crawl(auth_client: AsyncClient):
    create_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Covariate Task", "forecast_type": "electric_demand"},
    )
    task_id = create_resp.json()["id"]

    crawl_resp = await auth_client.post(
        f"/api/v1/forecast-tasks/{task_id}/forecast-data/crawl",
        json={
            "provider": "open_meteo",
            "latitude": 51.4416,
            "longitude": 5.4697,
            "horizon_hours": 24,
        },
    )
    assert crawl_resp.status_code == 200
    res = crawl_resp.json()
    assert res["covered"] is True
    assert res["horizon_hours"] == 24
    assert len(res["features"]) > 0


def _hourly_demand_csv(days: int = 14) -> bytes:
    start = datetime.datetime(2026, 5, 1)
    lines = ["timestamp,load_kw"]
    for h in range(days * 24):
        ts = start + datetime.timedelta(hours=h)
        load = 50 + 20 * math.sin(2 * math.pi * (h % 24) / 24)
        lines.append(f"{ts:%Y-%m-%d %H:%M:%S},{load:.2f}")
    return "\n".join(lines).encode()


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(forecast_task_service, "UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest.mark.asyncio
async def test_run_forecast_task_execution(auth_client: AsyncClient, upload_dir: Path):
    workspace_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    upload = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "Hourly demand", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("demand.csv", BytesIO(_hourly_demand_csv()), "text/csv")},
    )
    assert upload.status_code == 201, upload.text

    create_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={
            "name": "Executable Task",
            "forecast_type": "electric_demand",
            "dataset_id": upload.json()["id"],
        },
    )
    task_id = create_resp.json()["id"]
    profile = await auth_client.post(
        f"/api/v1/forecast-tasks/{task_id}/profile", json={}
    )
    assert profile.status_code == 200, profile.text

    # Run forecast
    run_resp = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")
    assert run_resp.status_code == 200
    run_data = run_resp.json()
    assert "experiment_id" in run_data
    # Runs are dispatched to a Celery worker; the API only enqueues them.
    assert run_data["status"] == "queued"

    # Verify task has latest_experiment_id set and returned
    task_resp = await auth_client.get(f"/api/v1/forecast-tasks/{task_id}")
    task_json = task_resp.json()
    assert task_json["latest_experiment_id"] == run_data["experiment_id"]
    assert task_json["latest_experiment"] is not None
    assert task_json["latest_experiment"]["id"] == run_data["experiment_id"]


@pytest.mark.asyncio
async def test_schedule_management(auth_client: AsyncClient):
    create_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Schedulable Task", "forecast_type": "electric_demand"},
    )
    task_id = create_resp.json()["id"]

    # Put schedule
    sched_resp = await auth_client.put(
        f"/api/v1/forecast-tasks/{task_id}/schedule",
        json={
            "first_run_at": "2026-06-01T08:00:00Z",
            "timezone": "Europe/Amsterdam",
            "repeat_every_days": 1,
        },
    )
    assert sched_resp.status_code == 200
    sched_data = sched_resp.json()
    assert sched_data["enabled"] is True
    assert sched_data["timezone"] == "Europe/Amsterdam"

    # Delete schedule
    del_resp = await auth_client.delete(f"/api/v1/forecast-tasks/{task_id}/schedule")
    assert del_resp.status_code == 204

    # Verify schedule policy cleared
    task_resp = await auth_client.get(f"/api/v1/forecast-tasks/{task_id}")
    assert task_resp.json()["schedule_policy"] is None


@pytest.mark.asyncio
async def test_delete_forecast_task(auth_client: AsyncClient):
    create_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "To be deleted", "forecast_type": "electric_demand"},
    )
    task_id = create_resp.json()["id"]

    del_resp = await auth_client.delete(f"/api/v1/forecast-tasks/{task_id}")
    assert del_resp.status_code == 204

    get_resp = await auth_client.get(f"/api/v1/forecast-tasks/{task_id}")
    assert get_resp.status_code == 404
