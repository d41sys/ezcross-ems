from httpx import AsyncClient


async def _setup(client: AsyncClient) -> tuple[dict, int]:  # type: ignore[type-arg]
    """Register user, create environment, return (headers, environment_id)."""
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "bld@example.com",
            "password": "password123",
            "name": "Bld User",
        },
    )
    assert resp.status_code == 201, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    env = await client.post(
        "/api/v1/environments",
        json={
            "name": "Env A",
            "environment_type": "LEC",
            "country": "NL",
            "latitude": 52.37,
            "longitude": 4.89,
        },
        headers=headers,
    )
    assert env.status_code == 201, env.text
    return headers, env.json()["id"]


async def test_create_building(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/buildings",
        json={
            "name": "Office A",
            "building_type": "OFFICE",
            "floor_area_m2": 1000.0,
        },
        headers=headers,
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Office A"
    assert data["floor_area_m2"] == 1000.0


async def test_list_buildings(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    await client.post(
        f"/api/v1/environments/{eid}/buildings",
        json={"name": "B1", "building_type": "OFFICE", "floor_area_m2": 500.0},
        headers=headers,
    )
    await client.post(
        f"/api/v1/environments/{eid}/buildings",
        json={"name": "B2", "building_type": "RESIDENTIAL", "floor_area_m2": 200.0},
        headers=headers,
    )
    resp = await client.get(f"/api/v1/environments/{eid}/buildings", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()) == 2


async def test_update_building(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    bld = await client.post(
        f"/api/v1/environments/{eid}/buildings",
        json={
            "name": "Original",
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 100.0,
        },
        headers=headers,
    )
    bid = bld.json()["id"]
    resp = await client.patch(
        f"/api/v1/buildings/{bid}",
        json={"name": "Renamed", "floor_area_m2": 120.0},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Renamed"
    assert data["floor_area_m2"] == 120.0


async def test_delete_building(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    bld = await client.post(
        f"/api/v1/environments/{eid}/buildings",
        json={"name": "ToDelete", "building_type": "OFFICE", "floor_area_m2": 300.0},
        headers=headers,
    )
    bid = bld.json()["id"]
    resp = await client.delete(f"/api/v1/buildings/{bid}", headers=headers)
    assert resp.status_code == 204
    resp2 = await client.get(f"/api/v1/buildings/{bid}", headers=headers)
    assert resp2.status_code == 404


async def test_get_buildings_filters_by_ids(client: AsyncClient, db) -> None:  # type: ignore[no-untyped-def]
    from app.repositories.building import get_buildings

    headers, eid = await _setup(client)
    ids = []
    for name in ("A", "B", "C"):
        resp = await client.post(
            f"/api/v1/environments/{eid}/buildings",
            json={"name": name, "building_type": "OFFICE", "floor_area_m2": 100.0},
            headers=headers,
        )
        ids.append(resp.json()["id"])

    filtered = await get_buildings(db, eid, ids=[ids[0], ids[2]])
    assert {b.id for b in filtered} == {ids[0], ids[2]}

    unfiltered = await get_buildings(db, eid)
    assert {b.id for b in unfiltered} == set(ids)

    empty_ids = await get_buildings(db, eid, ids=[])
    assert {b.id for b in empty_ids} == set(ids)
