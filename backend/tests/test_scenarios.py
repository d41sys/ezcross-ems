"""API tests for scenario endpoints."""

from httpx import AsyncClient


async def _setup(client: AsyncClient) -> tuple[dict[str, str], int]:
    """Register user, create environment with assets, return headers + id."""
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": "sc@example.com", "password": "password123", "name": "SC User"},
    )
    assert resp.status_code == 201, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    env = await client.post(
        "/api/v1/environments",
        json={
            "name": "SC Environment",
            "environment_type": "LEC",
            "country": "NL",
            "latitude": 52.37,
            "longitude": 4.89,
        },
        headers=headers,
    )
    assert env.status_code == 201, env.text
    return headers, env.json()["id"]


async def test_create_scenario_self_consumption(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/scenarios",
        json={"name": "SC Scenario", "strategy": "SELF_CONSUMPTION"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["name"] == "SC Scenario"
    assert data["strategy"] == "SELF_CONSUMPTION"
    assert data["environment_id"] == eid


async def test_create_scenario_market_maximizer(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/scenarios",
        json={"name": "MM Scenario", "strategy": "MARKET_MAXIMIZER"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["strategy"] == "MARKET_MAXIMIZER"


async def test_create_scenario_balanced(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/scenarios",
        json={"name": "Bal Scenario", "strategy": "BALANCED"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["strategy"] == "BALANCED"


async def test_list_scenarios(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    await client.post(
        f"/api/v1/environments/{eid}/scenarios",
        json={"name": "S1", "strategy": "SELF_CONSUMPTION"},
        headers=headers,
    )
    await client.post(
        f"/api/v1/environments/{eid}/scenarios",
        json={"name": "S2", "strategy": "BALANCED"},
        headers=headers,
    )
    resp = await client.get(f"/api/v1/environments/{eid}/scenarios", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()) == 2


async def test_list_scenarios_empty(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.get(f"/api/v1/environments/{eid}/scenarios", headers=headers)
    assert resp.status_code == 200
    assert resp.json() == []


async def test_create_scenario_requires_auth(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/environments/1/scenarios",
        json={"name": "Unauth", "strategy": "BALANCED"},
    )
    assert resp.status_code == 401


async def test_create_scenario_invalid_strategy(client: AsyncClient) -> None:
    headers, eid = await _setup(client)
    resp = await client.post(
        f"/api/v1/environments/{eid}/scenarios",
        json={"name": "Bad", "strategy": "NOT_A_STRATEGY"},
        headers=headers,
    )
    assert resp.status_code == 422
