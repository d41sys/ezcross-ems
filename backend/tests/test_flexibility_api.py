"""Async DB integration tests for /api/v1/flexibility endpoints."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_flexibility_endpoints_require_authentication(
    client: AsyncClient,
) -> None:
    region_resp = await client.post(
        "/api/v1/flexibility/region",
        json={"environment_id": 1},
    )
    offers_resp = await client.post(
        "/api/v1/flexibility/market-offers",
        json={"environment_id": 1},
    )
    products_resp = await client.get("/api/v1/flexibility/products")

    assert region_resp.status_code == 401
    assert offers_resp.status_code == 401
    assert products_resp.status_code == 401


@pytest.mark.asyncio
async def test_flexibility_idor_isolation_between_users(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    # Register a second distinct user and attempt to access the first user's environment
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"idor-flex-{uid}@example.com",
                "password": "testpassword123",
                "name": "Other Flex User",
            },
        )
        assert reg.status_code == 201
        other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        r_region = await other_client.post(
            "/api/v1/flexibility/region",
            json={"environment_id": environment_id},
            headers=other_headers,
        )
        r_offers = await other_client.post(
            "/api/v1/flexibility/market-offers",
            json={"environment_id": environment_id},
            headers=other_headers,
        )

    assert r_region.status_code == 404
    assert r_offers.status_code == 404


@pytest.mark.asyncio
async def test_real_environment_bess_pv_ev_computes_region_and_market_offers(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    # Create a real building + BESS + PV + EV assets in the DB
    bldg_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/buildings",
        json={
            "name": "Campus Hub Building",
            "building_type": "OFFICE",
            "floor_area_m2": 4500.0,
        },
    )
    assert bldg_resp.status_code == 201
    building_id = bldg_resp.json()["id"]

    assets_payload = [
        {
            "name": "Campus BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 400.0,
            "storage_kwh": 800.0,
            "efficiency": 0.92,
            "building_id": building_id,
        },
        {
            "name": "Roof PV Array",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 250.0,
            "building_id": building_id,
        },
        {
            "name": "Parking EV Chargers",
            "asset_type": "EV_CHARGER",
            "capacity_kw": 120.0,
            "storage_kwh": 480.0,
            "building_id": building_id,
        },
    ]
    for item in assets_payload:
        resp = await auth_client.post("/api/v1/assets", json=item)
        assert resp.status_code == 201, resp.text

    # 1. Compute conservative Flexibility Region at 80% vs 95% confidence
    region_80 = await auth_client.post(
        "/api/v1/flexibility/region",
        json={
            "environment_id": environment_id,
            "horizon_steps": 24,
            "dt_hours": 1.0,
            "confidence_level": 0.80,
        },
    )
    assert region_80.status_code == 200, region_80.text
    d80 = region_80.json()

    region_95 = await auth_client.post(
        "/api/v1/flexibility/region",
        json={
            "environment_id": environment_id,
            "horizon_steps": 24,
            "dt_hours": 1.0,
            "confidence_level": 0.95,
        },
    )
    assert region_95.status_code == 200, region_95.text
    d95 = region_95.json()

    assert d80["environment_id"] == environment_id
    assert d80["country"] == "NL"
    assert d80["asset_count"] == 3
    assert d80["building_count"] == 1
    assert len(d80["p_up_kw"]) == 24
    assert len(d80["p_down_kw"]) == 24
    assert len(d80["per_asset_contributions"]) == 3
    assert d80["peak_up_kw"] > d95["peak_up_kw"] > 0.0
    assert d80["peak_down_kw"] > d95["peak_down_kw"] > 0.0

    # 2. Generate Market Offers for NL
    offers_resp = await auth_client.post(
        "/api/v1/flexibility/market-offers",
        json={
            "environment_id": environment_id,
            "horizon_steps": 96,
            "dt_hours": 0.25,
            "confidence_level": 0.90,
        },
    )
    assert offers_resp.status_code == 200, offers_resp.text
    offers_data = offers_resp.json()

    assert offers_data["environment_id"] == environment_id
    assert offers_data["country"] == "NL"
    assert offers_data["eligible_product_count"] >= 3
    assert offers_data["total_estimated_revenue_eur"] > 0.0
    codes = {item["product_code"] for item in offers_data["offers"]}
    assert {"DA", "ID", "FCR", "aFRR", "GOPACS"}.issubset(codes)


@pytest.mark.asyncio
async def test_empty_environment_returns_zero_flex_and_ineligible_offers(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    offers_resp = await auth_client.post(
        "/api/v1/flexibility/market-offers",
        json={
            "environment_id": environment_id,
            "horizon_steps": 24,
            "dt_hours": 1.0,
        },
    )
    assert offers_resp.status_code == 200, offers_resp.text
    data = offers_resp.json()
    assert data["flexibility_region"]["asset_count"] == 0
    assert data["flexibility_region"]["peak_up_kw"] == 0.0
    assert data["eligible_product_count"] == 0
    assert all(not o["eligible"] for o in data["offers"])


@pytest.mark.asyncio
async def test_list_flexibility_products_endpoint(auth_client: AsyncClient) -> None:
    all_resp = await auth_client.get("/api/v1/flexibility/products")
    assert all_resp.status_code == 200, all_resp.text
    all_data = all_resp.json()
    assert set(all_data["by_country"].keys()) == {"NL", "SE", "BE"}
    assert len(all_data["products"]) == 18

    se_resp = await auth_client.get("/api/v1/flexibility/products?country=SE")
    assert se_resp.status_code == 200, se_resp.text
    se_data = se_resp.json()
    assert se_data["country"] == "SE"
    assert len(se_data["products"]) == 6
    assert all(item["country"] == "SE" for item in se_data["products"])
