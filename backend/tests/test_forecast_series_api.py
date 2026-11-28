"""API tests for the forecast task day-series endpoint and profile auto-detection."""

from __future__ import annotations

import datetime
from io import BytesIO
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.services import forecast_task_service, library_service

# Data on Mar 2 (full day), Mar 3 (morning only) and Mar 5; Mar 4 has no rows.
_DAYS = {
    datetime.date(2026, 3, 2): 96,
    datetime.date(2026, 3, 3): 8,
    datetime.date(2026, 3, 5): 96,
}


def _csv_bytes() -> bytes:
    lines = ["site,Datum,load_kw"]
    for day, count in _DAYS.items():
        start = datetime.datetime.combine(day, datetime.time())
        for i in range(count):
            ts = start + datetime.timedelta(minutes=15 * i)
            value = "" if (day.day == 3 and i == 2) else f"{10 + i * 0.5:.2f}"
            lines.append(f"north,{ts:%Y-%m-%d %H:%M:%S},{value}")
    return "\n".join(lines).encode()


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(forecast_task_service, "UPLOAD_DIR", tmp_path)
    return tmp_path


async def _create_task_with_dataset(client: AsyncClient) -> int:
    workspaces = await client.get("/api/v1/workspaces")
    assert workspaces.status_code == 200, workspaces.text
    workspace_id = workspaces.json()[0]["id"]

    upload = await client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "Series CSV", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("series.csv", BytesIO(_csv_bytes()), "text/csv")},
    )
    assert upload.status_code == 201, upload.text

    task = await client.post(
        "/api/v1/forecast-tasks",
        json={
            "name": "Series Task",
            "forecast_type": "electric_demand",
            "dataset_id": upload.json()["id"],
        },
    )
    assert task.status_code == 201, task.text
    return task.json()["id"]


@pytest.mark.asyncio
async def test_series_for_given_date_with_prev_next(
    auth_client: AsyncClient, upload_dir: Path
) -> None:
    task_id = await _create_task_with_dataset(auth_client)

    resp = await auth_client.get(
        f"/api/v1/forecast-tasks/{task_id}/series", params={"date": "2026-03-03"}
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["date"] == "2026-03-03"
    assert body["prev_date"] == "2026-03-02"
    assert body["next_date"] == "2026-03-05"  # Mar 4 has no rows
    assert body["first_date"] == "2026-03-02"
    assert body["last_date"] == "2026-03-05"
    assert len(body["points"]) == 8
    assert body["points"][0] == {"timestamp": "2026-03-03T00:00:00", "value": 10.0}
    assert body["points"][2] == {"timestamp": "2026-03-03T00:30:00", "value": None}
    assert body["points"][-1]["timestamp"] == "2026-03-03T01:45:00"


@pytest.mark.asyncio
async def test_series_defaults_to_last_day(
    auth_client: AsyncClient, upload_dir: Path
) -> None:
    task_id = await _create_task_with_dataset(auth_client)

    resp = await auth_client.get(f"/api/v1/forecast-tasks/{task_id}/series")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["date"] == "2026-03-05"
    assert body["prev_date"] == "2026-03-03"
    assert body["next_date"] is None
    assert len(body["points"]) == 96


@pytest.mark.asyncio
async def test_series_for_day_without_rows_links_neighbours(
    auth_client: AsyncClient, upload_dir: Path
) -> None:
    task_id = await _create_task_with_dataset(auth_client)

    resp = await auth_client.get(
        f"/api/v1/forecast-tasks/{task_id}/series", params={"date": "2026-03-04"}
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["points"] == []
    assert body["prev_date"] == "2026-03-03"
    assert body["next_date"] == "2026-03-05"


@pytest.mark.asyncio
async def test_series_rejects_bad_date(
    auth_client: AsyncClient, upload_dir: Path
) -> None:
    task_id = await _create_task_with_dataset(auth_client)

    resp = await auth_client.get(
        f"/api/v1/forecast-tasks/{task_id}/series", params={"date": "2026-13-01"}
    )

    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_series_404_without_dataset(auth_client: AsyncClient) -> None:
    task = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "No Data", "forecast_type": "electric_demand"},
    )

    resp = await auth_client.get(f"/api/v1/forecast-tasks/{task.json()['id']}/series")

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_profile_auto_detects_and_persists_columns(
    auth_client: AsyncClient, upload_dir: Path
) -> None:
    task_id = await _create_task_with_dataset(auth_client)

    resp = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/profile", json={})

    assert resp.status_code == 200, resp.text
    profile = resp.json()
    assert profile["timestamp_column"] == "Datum"
    assert profile["target_column"] == "load_kw"
    assert profile["numeric_columns"] == ["load_kw"]
    assert [d["date"] for d in profile["daily_overview"]] == [
        "2026-03-02",
        "2026-03-03",
        "2026-03-04",
        "2026-03-05",
    ]
    assert profile["daily_overview"][2]["mean"] is None
    assert profile["analysis"]["summary"]["count"] == 96 + 7 + 96

    task = (await auth_client.get(f"/api/v1/forecast-tasks/{task_id}")).json()
    assert task["timestamp_column"] == "Datum"
    assert task["target_column"] == "load_kw"
    assert task["eda_profile"]["analysis"] is not None
