from httpx import AsyncClient


async def _setup(client: AsyncClient) -> tuple[dict[str, str], int]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "asset@example.com",
            "password": "password123",
            "name": "Asset User",
        },
    )
    assert resp.status_code == 201, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    env = await client.post(
        "/api/v1/environments",
        json={"name": "Asset Env", "environment_type": "LEC", "country": "NL"},
        headers=headers,
    )
    assert env.status_code == 201, env.text
    return headers, env.json()["id"]


async def test_create_asset_solar(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/assets",
        json={"name": "Rooftop Solar", "asset_type": "SOLAR_PV", "capacity_kw": 50.0},
        headers=headers,
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["asset_type"] == "SOLAR_PV"
    assert data["capacity_kw"] == 50.0


async def test_create_asset_battery(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/assets",
        json={
            "name": "BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 100.0,
            "storage_kwh": 200.0,
            "efficiency": 0.92,
        },
        headers=headers,
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["storage_kwh"] == 200.0


async def test_create_asset_invalid_type(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/assets",
        json={"name": "Bad", "asset_type": "WINDMILL", "capacity_kw": 10.0},
        headers=headers,
    )
    assert resp.status_code == 422


async def test_create_asset_zero_capacity(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/assets",
        json={"name": "Bad", "asset_type": "SOLAR_PV", "capacity_kw": 0.0},
        headers=headers,
    )
    assert resp.status_code == 422


async def test_list_assets(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    await client.post(
        f"/api/v1/environments/{eid}/assets",
        json={"name": "Solar", "asset_type": "SOLAR_PV", "capacity_kw": 50.0},
        headers=headers,
    )
    await client.post(
        f"/api/v1/environments/{eid}/assets",
        json={
            "name": "Battery",
            "asset_type": "BATTERY",
            "capacity_kw": 100.0,
            "storage_kwh": 200.0,
        },
        headers=headers,
    )
    resp = await client.get(f"/api/v1/environments/{eid}/assets", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()) == 2


async def test_delete_asset(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    create = await client.post(
        f"/api/v1/environments/{eid}/assets",
        json={"name": "Del", "asset_type": "SOLAR_PV", "capacity_kw": 10.0},
        headers=headers,
    )
    aid = create.json()["id"]
    resp = await client.delete(f"/api/v1/assets/{aid}", headers=headers)
    assert resp.status_code == 204
    resp2 = await client.get(f"/api/v1/assets/{aid}", headers=headers)
    assert resp2.status_code == 404
