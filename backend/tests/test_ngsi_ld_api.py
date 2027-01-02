"""Integration & security tests for NGSI-LD endpoints and historical IoE crawl."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.services import forecast_task_service, library_service
from app.services.ioe import ngsi_ld_client


async def _register_user(client: AsyncClient) -> dict[str, str]:
    email = f"ngsi-{uuid.uuid4().hex[:8]}@example.com"
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "testpassword123",
            "name": "NGSI Test User",
        },
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def _create_populated_environment(
    client: AsyncClient,
    headers: dict[str, str],
) -> int:
    env_resp = await client.post(
        "/api/v1/environments",
        headers=headers,
        json={
            "name": "Eindhoven Microgrid",
            "description": "NGSI-LD integration test site",
            "environment_type": "LEC",
            "country": "NL",
            "latitude": 51.4416,
            "longitude": 5.4697,
        },
    )
    assert env_resp.status_code == 201, env_resp.text
    env_id = int(env_resp.json()["id"])

    bldg_resp = await client.post(
        f"/api/v1/environments/{env_id}/buildings",
        headers=headers,
        json={
            "name": "Building Alpha",
            "building_type": "OFFICE",
            "floor_area_m2": 1500.0,
            "num_floors": 3,
            "latitude": 51.4420,
            "longitude": 5.4701,
        },
    )
    assert bldg_resp.status_code == 201, bldg_resp.text
    bldg_id = int(bldg_resp.json()["id"])

    pv_resp = await client.post(
        "/api/v1/assets",
        headers=headers,
        json={
            "name": "Roof PV",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 75.0,
            "efficiency": 0.2,
            "environment_id": env_id,
            "building_id": bldg_id,
        },
    )
    assert pv_resp.status_code == 201, pv_resp.text

    bat_resp = await client.post(
        "/api/v1/assets",
        headers=headers,
        json={
            "name": "Site Battery",
            "asset_type": "BATTERY",
            "capacity_kw": 50.0,
            "storage_kwh": 150.0,
            "efficiency": 0.91,
            "environment_id": env_id,
            "building_id": bldg_id,
        },
    )
    assert bat_resp.status_code == 201, bat_resp.text
    return env_id


@pytest.mark.asyncio
async def test_ngsi_ld_endpoints_require_authentication(client: AsyncClient) -> None:
    assert (
        await client.get("/api/v1/ngsi-ld/environments/1/export")
    ).status_code == 401
    assert (
        await client.post("/api/v1/ngsi-ld/validate", json={"bundle": {}})
    ).status_code == 401
    assert (
        await client.post("/api/v1/ngsi-ld/import", json={"bundle": {}})
    ).status_code == 401
    assert (
        await client.post("/api/v1/ngsi-ld/environments/1/push", json={})
    ).status_code == 401
    assert (
        await client.post(
            "/api/v1/ngsi-ld/temporal/query",
            json={
                "entity_id": "urn:ngsi-ld:Building:001",
                "attribute": "activePower",
                "start_date": "2026-04-01T00:00:00Z",
                "end_date": "2026-04-02T00:00:00Z",
            },
        )
    ).status_code == 401


@pytest.mark.asyncio
async def test_ngsi_ld_idor_isolation_blocks_foreign_user(client: AsyncClient) -> None:
    owner_headers = await _register_user(client)
    other_headers = await _register_user(client)
    env_id = await _create_populated_environment(client, owner_headers)

    export_resp = await client.get(
        f"/api/v1/ngsi-ld/environments/{env_id}/export",
        headers=other_headers,
    )
    assert export_resp.status_code == 404

    push_resp = await client.post(
        f"/api/v1/ngsi-ld/environments/{env_id}/push",
        headers=other_headers,
        json={"broker_url": "https://broker.example.org"},
    )
    assert push_resp.status_code == 404


@pytest.mark.asyncio
async def test_ngsi_ld_export_validate_and_import_round_trip(
    client: AsyncClient,
) -> None:
    headers = await _register_user(client)
    env_id = await _create_populated_environment(client, headers)

    # 1. Export
    export_resp = await client.get(
        f"/api/v1/ngsi-ld/environments/{env_id}/export",
        headers=headers,
    )
    assert export_resp.status_code == 200, export_resp.text
    exported = export_resp.json()
    assert exported["environment_id"] == env_id
    assert exported["entity_count"] == 4
    assert exported["entity_types"] == {
        "Battery": 1,
        "Building": 1,
        "EnergyCommunity": 1,
        "PhotovoltaicDevice": 1,
    }
    bundle = exported["bundle"]
    assert "@context" in bundle
    assert len(bundle["entities"]) == 4

    # 2. Validate valid & invalid bundles
    val_ok = await client.post(
        "/api/v1/ngsi-ld/validate",
        headers=headers,
        json={"bundle": bundle},
    )
    assert val_ok.status_code == 200, val_ok.text
    assert val_ok.json()["valid"] is True
    assert val_ok.json()["errors"] == []

    val_bad = await client.post(
        "/api/v1/ngsi-ld/validate",
        headers=headers,
        json={"bundle": {"entities": [{"id": "bad-urn", "type": "Building"}]}},
    )
    assert val_bad.status_code == 200, val_bad.text
    assert val_bad.json()["valid"] is False
    assert len(val_bad.json()["errors"]) >= 2

    # 3. Import into a brand new persisted Environment
    import_resp = await client.post(
        "/api/v1/ngsi-ld/import",
        headers=headers,
        json={
            "bundle": bundle,
            "name_override": "Re-imported Microgrid",
        },
    )
    assert import_resp.status_code == 201, import_resp.text
    imported = import_resp.json()
    new_env_id = imported["environment_id"]
    assert new_env_id != env_id
    assert imported["name"] == "Re-imported Microgrid"
    assert imported["country"] == "NL"
    assert imported["buildings_created"] == 1
    assert imported["assets_created"] == 2

    # Verify real rows exist in PostgreSQL via existing APIs
    get_env = await client.get(f"/api/v1/environments/{new_env_id}", headers=headers)
    assert get_env.status_code == 200
    assert get_env.json()["name"] == "Re-imported Microgrid"

    get_bldgs = await client.get(
        f"/api/v1/environments/{new_env_id}/buildings", headers=headers
    )
    assert get_bldgs.status_code == 200
    assert len(get_bldgs.json()) == 1
    assert get_bldgs.json()[0]["name"] == "Building Alpha"

    get_assets = await client.get(
        f"/api/v1/environments/{new_env_id}/assets", headers=headers
    )
    assert get_assets.status_code == 200
    assert len(get_assets.json()) == 2
    assert {a["asset_type"] for a in get_assets.json()} == {"SOLAR_PV", "BATTERY"}


@pytest.mark.asyncio
async def test_ngsi_ld_push_and_temporal_query_with_mocked_broker(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = await _register_user(client)
    env_id = await _create_populated_environment(client, headers)

    monkeypatch.setattr(settings, "NGSI_LD_AUTH_TOKEN", "server-token")
    captured_upsert: dict[str, Any] = {}

    def fake_upsert(
        broker_url: str,
        entities: list[dict[str, Any]],
        **kwargs: Any,
    ) -> dict[str, Any]:
        captured_upsert["broker_url"] = broker_url
        captured_upsert["count"] = len(entities)
        captured_upsert["tenant"] = kwargs.get("tenant")
        captured_upsert["auth_token"] = kwargs["auth_token"]
        return {
            "status_code": 201,
            "upserted_count": len(entities),
            "created_ids": [e["id"] for e in entities],
            "entity_ids": [e["id"] for e in entities],
            "errors": [],
        }

    def fake_fetch_temporal(
        broker_url: str,
        *,
        entity_id: str,
        attribute: str,
        start_iso: str,
        end_iso: str,
        **kwargs: Any,
    ) -> list[tuple[str, float]]:
        return [
            ("2026-04-01T00:00:00Z", 22.5),
            ("2026-04-01T01:00:00Z", 24.0),
        ]

    monkeypatch.setattr("app.services.ngsi_ld_service.upsert_entities", fake_upsert)
    monkeypatch.setattr(
        "app.services.ngsi_ld_service.fetch_temporal_timeseries", fake_fetch_temporal
    )

    push_resp = await client.post(
        f"/api/v1/ngsi-ld/environments/{env_id}/push",
        headers=headers,
        json={"broker_url": "https://broker.example.org", "tenant": "tue"},
    )
    assert push_resp.status_code == 200, push_resp.text
    assert push_resp.json()["upserted_count"] == 4
    assert captured_upsert == {
        "broker_url": "https://broker.example.org",
        "count": 4,
        "tenant": "tue",
        "auth_token": None,
    }

    query_resp = await client.post(
        "/api/v1/ngsi-ld/temporal/query",
        headers=headers,
        json={
            "broker_url": "https://broker.example.org",
            "entity_id": "urn:ngsi-ld:Building:001",
            "attribute": "activePower",
            "start_date": "2026-04-01T00:00:00Z",
            "end_date": "2026-04-02T00:00:00Z",
            "tenant": "tue",
        },
    )
    assert query_resp.status_code == 200, query_resp.text
    qdata = query_resp.json()
    assert qdata["point_count"] == 2
    assert qdata["points"][0] == {"timestamp": "2026-04-01T00:00:00Z", "value": 22.5}


@pytest.mark.asyncio
async def test_forecast_task_historical_crawl_ingests_from_ngsi_ld_broker(
    auth_client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(forecast_task_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(settings, "NGSI_LD_AUTH_TOKEN", "server-token")
    sent_tokens: list[str | None] = []

    def fake_fetch(
        broker_url: str,
        *,
        entity_id: str,
        attribute: str,
        start_iso: str,
        end_iso: str,
        **kwargs: Any,
    ) -> list[tuple[str, float]]:
        sent_tokens.append(kwargs["auth_token"])
        return [
            ("2026-04-01T00:00:00Z", 45.2),
            ("2026-04-01T01:00:00Z", 42.8),
            ("2026-04-01T02:00:00Z", 40.1),
            ("2026-04-01T03:00:00Z", 41.5),
        ]

    monkeypatch.setattr(ngsi_ld_client, "fetch_temporal_timeseries", fake_fetch)

    create_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "NGSI-LD Demand Crawl", "forecast_type": "electric_demand"},
    )
    assert create_resp.status_code == 201, create_resp.text
    task_id = int(create_resp.json()["id"])

    crawl_resp = await auth_client.post(
        f"/api/v1/forecast-tasks/{task_id}/historical-data/crawl",
        json={
            "provider": "ioe",
            "endpoint": "urn:ngsi-ld:Building:001",
            "broker_url": "https://broker.example.org",
            "attribute": "activePower",
            "tenant": "tue_lab",
            "start_date": "2026-04-01T00:00:00Z",
            "end_date": "2026-04-02T00:00:00Z",
        },
    )
    assert crawl_resp.status_code == 200, crawl_resp.text
    assert sent_tokens == [None]
    payload = crawl_resp.json()
    assert payload["status"] == "ingested"
    assert payload["point_count"] == 4
    assert payload["broker_url"] == "https://broker.example.org"
    assert payload["entity_id"] == "urn:ngsi-ld:Building:001"
    assert payload["attribute"] == "activePower"
    assert isinstance(payload["dataset_id"], int)
    assert payload["coverage"] == {
        "start": "2026-04-01T00:00:00Z",
        "end": "2026-04-01T03:00:00Z",
    }
    assert payload["eda_profile"] is not None

    task_after = (await auth_client.get(f"/api/v1/forecast-tasks/{task_id}")).json()
    assert task_after["dataset_id"] == payload["dataset_id"]
    assert task_after["target_column"] == "activePower"
    assert task_after["timestamp_column"] == "timestamp"
