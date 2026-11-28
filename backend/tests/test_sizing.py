from httpx import AsyncClient


async def _register(client: AsyncClient, email: str) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "name": "Sizing User"},
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _environment(client: AsyncClient, headers: dict[str, str]) -> int:
    resp = await client.post(
        "/api/v1/environments",
        json={"name": "Sizing Env", "environment_type": "LEC", "country": "NL"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def test_recommend_sizing_for_environment_buildings(client: AsyncClient) -> None:
    headers = await _register(client, "sizing@example.com")
    eid = await _environment(client, headers)
    resp = await client.post(
        f"/api/v1/environments/{eid}/buildings",
        json={
            "name": "Office",
            "building_type": "OFFICE",
            "floor_area_m2": 2000.0,
            "num_floors": 4,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text

    resp = await client.post(
        f"/api/v1/environments/{eid}/sizing/recommend", headers=headers
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["environment_id"] == eid
    recs = {r["asset_type"]: r for r in data["recommendations"]}
    # asset_type values match Asset.asset_type so the UI can mark existing assets.
    assert set(recs) == {"SOLAR_PV", "BATTERY", "HEAT_PUMP", "EV_CHARGER"}
    # PV is capped by the 500 m² roof footprint (2000 m² / 4 floors × 0.15 kWp/m²).
    assert recs["SOLAR_PV"]["recommended_capacity_kw"] <= 75.0
    assert recs["EV_CHARGER"]["recommended_capacity_kw"] == 20 * 11.0
    assert all(r["recommended_capacity_kw"] > 0 for r in recs.values())


async def test_recommend_sizing_without_buildings_is_422(client: AsyncClient) -> None:
    headers = await _register(client, "sizing-empty@example.com")
    eid = await _environment(client, headers)

    resp = await client.post(
        f"/api/v1/environments/{eid}/sizing/recommend", headers=headers
    )

    assert resp.status_code == 422
    assert "building" in resp.json()["detail"]


async def test_recommend_sizing_other_users_environment_is_404(
    client: AsyncClient,
) -> None:
    owner = await _register(client, "sizing-owner@example.com")
    eid = await _environment(client, owner)
    intruder = await _register(client, "sizing-intruder@example.com")

    resp = await client.post(
        f"/api/v1/environments/{eid}/sizing/recommend", headers=intruder
    )

    assert resp.status_code == 404
