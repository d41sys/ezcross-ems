"""API and service integration tests for P1 Alert Rules + P18 Dataset Quality."""

from __future__ import annotations

import datetime
import uuid
from io import BytesIO
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.main import app
from app.services import library_service
from tests.conftest import TestSession


async def _register_second_client() -> AsyncClient:
    async def override_get_db():  # type: ignore[no-untyped-def]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    uid = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"alerts-other-{uid}@example.com",
            "password": "testpassword123",
            "name": "Other Alert User",
        },
    )
    assert resp.status_code == 201, resp.text
    client.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
    return client


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest.mark.asyncio
async def test_alert_rule_crud_and_tenant_idor_isolation(
    auth_client: AsyncClient,
) -> None:
    create_resp = await auth_client.post(
        "/api/v1/alerts/rules",
        json={
            "name": "High Forecast Degradation",
            "rule_type": "forecast_degradation",
            "metric": "degradation_pct",
            "operator": "gt",
            "threshold": 20.0,
            "cooldown_minutes": 30,
            "is_enabled": True,
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    rule = create_resp.json()
    rule_id = rule["id"]
    assert rule["name"] == "High Forecast Degradation"
    assert rule["cooldown_minutes"] == 30
    assert rule["is_enabled"] is True

    list_resp = await auth_client.get("/api/v1/alerts/rules")
    assert list_resp.status_code == 200
    assert any(r["id"] == rule_id for r in list_resp.json())

    # Update own rule
    patch_resp = await auth_client.patch(
        f"/api/v1/alerts/rules/{rule_id}",
        json={"threshold": 25.5, "is_enabled": False},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["threshold"] == 25.5
    assert patch_resp.json()["is_enabled"] is False

    # Second tenant cannot see, update, or delete first tenant's rule (IDOR check)
    other = await _register_second_client()
    try:
        other_list = await other.get("/api/v1/alerts/rules")
        assert other_list.status_code == 200
        assert all(r["id"] != rule_id for r in other_list.json())

        other_patch = await other.patch(
            f"/api/v1/alerts/rules/{rule_id}",
            json={"threshold": 1.0},
        )
        assert other_patch.status_code == 404

        other_delete = await other.delete(f"/api/v1/alerts/rules/{rule_id}")
        assert other_delete.status_code == 404
    finally:
        await other.aclose()

    # Owner deletes rule
    del_resp = await auth_client.delete(f"/api/v1/alerts/rules/{rule_id}")
    assert del_resp.status_code == 204

    after_list = await auth_client.get("/api/v1/alerts/rules")
    assert after_list.status_code == 200
    assert all(r["id"] != rule_id for r in after_list.json())


@pytest.mark.asyncio
async def test_alert_evaluation_creates_notification_and_enforces_cooldown(
    auth_client: AsyncClient,
) -> None:
    create_resp = await auth_client.post(
        "/api/v1/alerts/rules",
        json={
            "name": "Grid Peak Limit",
            "rule_type": "grid_limit_breach",
            "metric": "peak_import_kw",
            "operator": "gte",
            "threshold": 100.0,
            "cooldown_minutes": 60,
            "is_enabled": True,
        },
    )
    assert create_resp.status_code == 201
    rule_id = create_resp.json()["id"]

    # Below threshold -> no trigger
    below_resp = await auth_client.post(
        "/api/v1/alerts/evaluate",
        json={
            "rule_type": "grid_limit_breach",
            "metric": "peak_import_kw",
            "value": 85.0,
        },
    )
    assert below_resp.status_code == 200
    assert below_resp.json()["notifications_created"] == 0
    assert below_resp.json()["triggered_rule_ids"] == []

    # Above threshold -> triggers and creates notification
    trigger_resp = await auth_client.post(
        "/api/v1/alerts/evaluate",
        json={
            "rule_type": "grid_limit_breach",
            "metric": "peak_import_kw",
            "value": 142.5,
            "title": "Grid import exceeded 100 kW",
        },
    )
    assert trigger_resp.status_code == 200
    result = trigger_resp.json()
    assert result["triggered_rule_ids"] == [rule_id]
    assert result["notifications_created"] == 1
    assert len(result["notification_ids"]) == 1

    # Immediate re-evaluation -> suppressed by cooldown
    cooldown_resp = await auth_client.post(
        "/api/v1/alerts/evaluate",
        json={
            "rule_type": "grid_limit_breach",
            "metric": "peak_import_kw",
            "value": 150.0,
        },
    )
    assert cooldown_resp.status_code == 200
    cd_result = cooldown_resp.json()
    assert cd_result["notifications_created"] == 0
    assert cd_result["triggered_rule_ids"] == []
    assert cd_result["skipped_cooldown_rule_ids"] == [rule_id]

    # Verify notification appears in /notifications and /alerts/summary
    notif_resp = await auth_client.get("/api/v1/notifications")
    assert notif_resp.status_code == 200
    notifs = notif_resp.json()
    assert any(n["id"] == result["notification_ids"][0] for n in notifs)

    summary_resp = await auth_client.get("/api/v1/alerts/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["total_rules"] == 1
    assert summary["enabled_rules"] == 1
    assert summary["unread_alerts_count"] == 1
    assert len(summary["recent_triggered"]) == 1


@pytest.mark.asyncio
async def test_dataset_quality_check_persists_and_triggers_alert_notification(
    auth_client: AsyncClient,
    upload_dir: Path,
) -> None:
    # 1. Create a data_quality_low alert rule (< 85)
    rule_resp = await auth_client.post(
        "/api/v1/alerts/rules",
        json={
            "name": "Low Dataset Quality",
            "rule_type": "data_quality_low",
            "metric": "quality_score",
            "operator": "lt",
            "threshold": 85.0,
            "cooldown_minutes": 10,
            "is_enabled": True,
        },
    )
    assert rule_resp.status_code == 201

    # 2. Upload a CSV dataset with stuck values, missing values, and a timestamp gap
    start = datetime.datetime(2026, 6, 1, 0, 0)
    lines = ["timestamp,load_kw"]
    for h in range(30):
        ts = start + datetime.timedelta(hours=h if h < 15 else h + 5)
        if h in (2, 3, 4, 5, 6):
            val = ""
        elif 8 <= h <= 16:
            val = "42.0"  # stuck run >= 6
        elif h == 22:
            val = "9999.0"  # spike
        else:
            val = f"{50.0 + (h % 6):.2f}"
        lines.append(f"{ts:%Y-%m-%d %H:%M:%S},{val}")
    csv_bytes = "\n".join(lines).encode("utf-8")

    upload_resp = await auth_client.post(
        "/api/v1/datasets",
        files={"file": ("degraded_meter.csv", BytesIO(csv_bytes), "text/csv")},
        data={"name": "Degraded Meter CSV", "category": "DEMAND"},
    )
    assert upload_resp.status_code == 201, upload_resp.text
    dataset_id = upload_resp.json()["id"]

    # 3. Trigger quality check -> persists score and fires alert notification
    check_resp = await auth_client.post(
        f"/api/v1/datasets/{dataset_id}/quality",
        json={"expected_interval_minutes": 60, "notify": True},
    )
    assert check_resp.status_code == 200, check_resp.text
    report = check_resp.json()
    assert report["dataset_id"] == dataset_id
    assert report["overall_score"] < 85.0
    assert report["gap_count"] >= 1
    assert report["stuck_run_count"] >= 1
    assert report["spike_count"] >= 1
    assert report["notifications_created"] == 1

    # 4. GET /datasets/{id}/quality returns persisted quality summary
    get_resp = await auth_client.get(f"/api/v1/datasets/{dataset_id}/quality")
    assert get_resp.status_code == 200
    stored = get_resp.json()
    assert stored["overall_score"] == report["overall_score"]
    assert stored["grade"] == report["grade"]

    # 5. Notification was actually created
    notifs_resp = await auth_client.get("/api/v1/notifications")
    assert notifs_resp.status_code == 200
    assert any(n["type"] == "alert.data_quality_low" for n in notifs_resp.json())
