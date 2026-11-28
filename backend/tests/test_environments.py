from httpx import AsyncClient


async def _setup(client: AsyncClient) -> tuple[dict[str, str], int]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "env@example.com",
            "password": "password123",
            "name": "Env User",
        },
    )
    assert resp.status_code == 201, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    env = await client.post(
        "/api/v1/environments",
        json={"name": "Canvas Env", "environment_type": "BUILDING", "country": "NL"},
        headers=headers,
    )
    assert env.status_code == 201, env.text
    return headers, env.json()["id"]


async def test_update_environment_persists_metadata(client: AsyncClient) -> None:
    headers, env_id = await _setup(client)
    canvas_state = {
        "nodePositions": {"pv": {"x": 610, "y": 318}},
        "nodeStates": {
            "pv": {
                "enabled": True,
                "capacity_kw": 80,
                "efficiency": 1,
                "storage_kwh": 0,
            }
        },
        "hasPv": True,
        "hasBess": False,
        "hasHeatPump": False,
        "hasBoiler": False,
    }

    patch = await client.patch(
        f"/api/v1/environments/{env_id}",
        json={"metadata": {"canvas_state": canvas_state}},
        headers=headers,
    )

    assert patch.status_code == 200, patch.text
    assert patch.json()["metadata"] == {"canvas_state": canvas_state}

    fetched = await client.get(f"/api/v1/environments/{env_id}", headers=headers)

    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["metadata"] == {"canvas_state": canvas_state}
