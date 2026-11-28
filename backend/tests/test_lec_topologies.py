from __future__ import annotations

from httpx import AsyncClient


async def _setup(client: AsyncClient) -> tuple[dict[str, str], int, int]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "lec-topologies@example.com",
            "password": "password123",
            "name": "LEC Topologies User",
        },
    )
    assert resp.status_code == 201, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    env = await client.post(
        "/api/v1/environments",
        json={"name": "LEC Env", "environment_type": "LEC", "country": "NL"},
        headers=headers,
    )
    assert env.status_code == 201, env.text
    lec = await client.post(
        f"/api/v1/environments/{env.json()['id']}/lecs",
        json={
            "name": "Demo LEC",
            "description": "Community",
            "transformer_capacity_kw": 450.0,
        },
        headers=headers,
    )
    assert lec.status_code == 201, lec.text
    return headers, int(env.json()["id"]), int(lec.json()["id"])


async def test_save_and_load_lec_topologies(client: AsyncClient) -> None:
    headers, _, lec_id = await _setup(client)

    payload = {
        "topologies": {
            "Group": [
                {
                    "bus": 1,
                    "name": "Main bus",
                    "ps_limit_kw": 450.0,
                    "ph_limit_kw": 120.0,
                    "soc_ini_pct": 50.0,
                    "soc_max_pct": 90.0,
                    "soc_min_pct": 10.0,
                    "pess_limit_kw": 80.0,
                    "battery_capacity_kwh": 160.0,
                    "e_cycle": 1.0,
                    "pess_ramp_kw": 80.0,
                    "eff_ch_pct": 95.0,
                    "eff_dis_pct": 95.0,
                }
            ],
            "Individual": [],
        }
    }

    saved = await client.put(
        f"/api/v1/lecs/{lec_id}/topologies",
        json=payload,
        headers=headers,
    )

    assert saved.status_code == 200, saved.text
    assert saved.json()["topologies"]["Group"][0]["name"] == "Main bus"

    loaded = await client.get(f"/api/v1/lecs/{lec_id}/topologies", headers=headers)

    assert loaded.status_code == 200, loaded.text
    assert loaded.json() == saved.json()
