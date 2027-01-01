"""Tests for the lec/building/asset parameter endpoints.

Covers:
- GET returns empty map when nothing set
- PUT upserts; subsequent GET returns the merged map
- PUT is additive (doesn't drop keys not in payload)
- Foreign user (404 ownership check)
- ConfigService priority: asset > building > lec > environment > workspace > global
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from tests.conftest import TEST_DATABASE_URL


async def _register(client: AsyncClient, email: str) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "name": "Param User"},
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _make_env(client: AsyncClient, headers: dict[str, str]) -> int:
    resp = await client.post(
        "/api/v1/environments",
        json={"name": "Param Env", "environment_type": "LEC", "country": "NL"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _make_lec(client: AsyncClient, headers: dict[str, str], env_id: int) -> int:
    resp = await client.post(
        f"/api/v1/environments/{env_id}/lecs",
        json={"name": "Param LEC", "transformer_capacity_kw": 250.0},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _make_building(
    client: AsyncClient, headers: dict[str, str], env_id: int
) -> int:
    resp = await client.post(
        f"/api/v1/environments/{env_id}/buildings",
        json={
            "name": "Param Building",
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 200.0,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _make_asset(
    client: AsyncClient, headers: dict[str, str], env_id: int, building_id: int
) -> int:
    resp = await client.post(
        f"/api/v1/environments/{env_id}/assets",
        json={
            "name": "Param Asset",
            "asset_type": "BATTERY",
            "capacity_kw": 50.0,
            "building_id": building_id,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _assign_building_to_lec(
    client: AsyncClient, headers: dict[str, str], lec_id: int, building_id: int
) -> None:
    resp = await client.post(
        f"/api/v1/lecs/{lec_id}/buildings",
        json={"building_id": building_id},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text


# ---------- LEC parameters ----------


async def test_lec_parameters_get_empty(client: AsyncClient) -> None:
    headers = await _register(client, "lec-params-empty@example.com")
    env_id = await _make_env(client, headers)
    lec_id = await _make_lec(client, headers, env_id)

    resp = await client.get(f"/api/v1/lecs/{lec_id}/parameters", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"parameters": {}}


async def test_lec_parameters_round_trip(client: AsyncClient) -> None:
    headers = await _register(client, "lec-params-rt@example.com")
    env_id = await _make_env(client, headers)
    lec_id = await _make_lec(client, headers, env_id)

    body = {"parameters": {"lec.transformer_kw": 480.0, "lec.tariff_zone": "NL-1"}}
    put = await client.put(
        f"/api/v1/lecs/{lec_id}/parameters", json=body, headers=headers
    )
    assert put.status_code == 200, put.text
    assert put.json()["parameters"]["lec.transformer_kw"] == 480.0

    got = await client.get(f"/api/v1/lecs/{lec_id}/parameters", headers=headers)
    assert got.json() == put.json()


async def test_lec_parameters_put_is_additive(client: AsyncClient) -> None:
    headers = await _register(client, "lec-params-additive@example.com")
    env_id = await _make_env(client, headers)
    lec_id = await _make_lec(client, headers, env_id)

    await client.put(
        f"/api/v1/lecs/{lec_id}/parameters",
        json={"parameters": {"lec.transformer_kw": 200.0}},
        headers=headers,
    )
    second = await client.put(
        f"/api/v1/lecs/{lec_id}/parameters",
        json={"parameters": {"lec.tariff_zone": "NL-2"}},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    params = second.json()["parameters"]
    assert params["lec.transformer_kw"] == 200.0
    assert params["lec.tariff_zone"] == "NL-2"


async def test_lec_has_one_transformer_capacity(client: AsyncClient) -> None:
    headers = await _register(client, "lec-params-capacity@example.com")
    env_id = await _make_env(client, headers)
    lec = f"/api/v1/lecs/{await _make_lec(client, headers, env_id)}"

    async def capacities() -> tuple[Any, Any]:
        column = (await client.get(lec, headers=headers)).json()
        saved = (await client.get(f"{lec}/parameters", headers=headers)).json()
        return (
            column["transformer_capacity_kw"],
            saved["parameters"].get("lec.transformer_kw"),
        )

    async def save(value: Any) -> int:
        body = {"parameters": {"lec.transformer_kw": value, "lec.type": "REC"}}
        return (
            await client.put(f"{lec}/parameters", json=body, headers=headers)
        ).status_code

    # A change of the community does not add a parameter that was never saved.
    body = {"transformer_capacity_kw": 300.0}
    await client.patch(lec, json=body, headers=headers)
    assert await capacities() == (300.0, None)

    assert await save(480) == 200
    assert await capacities() == (480.0, 480)

    body = {"transformer_capacity_kw": 250.0}
    await client.patch(lec, json=body, headers=headers)
    assert await capacities() == (250.0, 250.0)
    await client.patch(lec, json={"name": "Renamed"}, headers=headers)
    assert await capacities() == (250.0, 250.0)

    for refused in (0, -5, "480", None, True):
        assert await save(refused) == 422
    assert await capacities() == (250.0, 250.0)


async def test_lec_parameters_foreign_user_404(client: AsyncClient) -> None:
    owner = await _register(client, "lec-params-owner@example.com")
    env_id = await _make_env(client, owner)
    lec_id = await _make_lec(client, owner, env_id)

    intruder = await _register(client, "lec-params-intruder@example.com")
    resp = await client.get(f"/api/v1/lecs/{lec_id}/parameters", headers=intruder)
    assert resp.status_code == 404


# ---------- Building parameters ----------


async def test_building_parameters_round_trip(client: AsyncClient) -> None:
    headers = await _register(client, "bldg-params-rt@example.com")
    env_id = await _make_env(client, headers)
    bid = await _make_building(client, headers, env_id)

    body = {"parameters": {"building.heating_setpoint_c": 21.0}}
    put = await client.put(
        f"/api/v1/buildings/{bid}/parameters", json=body, headers=headers
    )
    assert put.status_code == 200, put.text

    got = await client.get(f"/api/v1/buildings/{bid}/parameters", headers=headers)
    assert got.json()["parameters"]["building.heating_setpoint_c"] == 21.0


async def test_building_update_enforces_single_energy_hub_per_lec(
    client: AsyncClient,
) -> None:
    headers = await _register(client, "single-hub@example.com")
    env_id = await _make_env(client, headers)
    lec_id = await _make_lec(client, headers, env_id)
    first = await _make_building(client, headers, env_id)
    second = await _make_building(client, headers, env_id)
    await _assign_building_to_lec(client, headers, lec_id, first)
    await _assign_building_to_lec(client, headers, lec_id, second)

    first_resp = await client.patch(
        f"/api/v1/buildings/{first}",
        json={"is_energy_hub": True},
        headers=headers,
    )
    assert first_resp.status_code == 200, first_resp.text
    assert first_resp.json()["is_energy_hub"] is True

    second_resp = await client.patch(
        f"/api/v1/buildings/{second}",
        json={"is_energy_hub": True},
        headers=headers,
    )
    assert second_resp.status_code == 200, second_resp.text
    assert second_resp.json()["is_energy_hub"] is True

    first_after = await client.get(f"/api/v1/buildings/{first}", headers=headers)
    assert first_after.status_code == 200, first_after.text
    assert first_after.json()["is_energy_hub"] is False


# ---------- Asset parameters ----------


async def test_asset_create_requires_building_when_environment_has_lecs(
    client: AsyncClient,
) -> None:
    headers = await _register(client, "asset-requires-building@example.com")
    env_id = await _make_env(client, headers)
    await _make_lec(client, headers, env_id)

    resp = await client.post(
        f"/api/v1/environments/{env_id}/assets",
        json={
            "name": "Floating battery",
            "asset_type": "BATTERY",
            "capacity_kw": 50.0,
        },
        headers=headers,
    )

    assert resp.status_code == 400, resp.text
    assert "building_id is required" in resp.json()["detail"]


async def test_asset_create_rejects_building_from_another_environment(
    client: AsyncClient,
) -> None:
    headers = await _register(client, "asset-building-env@example.com")
    source_env_id = await _make_env(client, headers)
    target_env_id = await _make_env(client, headers)
    building_id = await _make_building(client, headers, source_env_id)

    resp = await client.post(
        f"/api/v1/environments/{target_env_id}/assets",
        json={
            "name": "Misplaced battery",
            "asset_type": "BATTERY",
            "capacity_kw": 50.0,
            "building_id": building_id,
        },
        headers=headers,
    )

    assert resp.status_code == 400, resp.text
    assert "building_id must belong" in resp.json()["detail"]


async def test_asset_parameters_round_trip(client: AsyncClient) -> None:
    headers = await _register(client, "asset-params-rt@example.com")
    env_id = await _make_env(client, headers)
    bid = await _make_building(client, headers, env_id)
    aid = await _make_asset(client, headers, env_id, bid)

    body = {
        "parameters": {
            "assets.soc_min": 0.1,
            "assets.soc_max": 0.95,
            "assets.charge_efficiency": 0.96,
        }
    }
    put = await client.put(
        f"/api/v1/assets/{aid}/parameters", json=body, headers=headers
    )
    assert put.status_code == 200, put.text

    got = await client.get(f"/api/v1/assets/{aid}/parameters", headers=headers)
    p = got.json()["parameters"]
    assert p["assets.soc_min"] == 0.1
    assert p["assets.soc_max"] == 0.95
    assert p["assets.charge_efficiency"] == 0.96


async def _asset_after(
    client: AsyncClient, headers: dict[str, str], asset_id: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    asset = await client.get(f"/api/v1/assets/{asset_id}", headers=headers)
    saved = await client.get(f"/api/v1/assets/{asset_id}/parameters", headers=headers)
    return asset.json(), saved.json()["parameters"]


async def test_asset_has_one_size_however_it_is_saved(client: AsyncClient) -> None:
    headers = await _register(client, "asset-one-size@example.com")
    env_id = await _make_env(client, headers)
    bid = await _make_building(client, headers, env_id)
    aid = await _make_asset(client, headers, env_id, bid)
    url = f"/api/v1/assets/{aid}"

    # As the building panel saves a battery.
    put = await client.put(
        f"{url}/parameters",
        json={"parameters": {"assets.battery_rate": 150, "assets.storage_kwh": 400}},
        headers=headers,
    )
    assert put.status_code == 200, put.text
    asset, _ = await _asset_after(client, headers, aid)
    assert (asset["capacity_kw"], asset["storage_kwh"]) == (150, 400)

    # And as the API does.
    patch = await client.patch(url, json={"capacity_kw": 80}, headers=headers)
    assert patch.status_code == 200, patch.text
    asset, saved = await _asset_after(client, headers, aid)
    assert (asset["capacity_kw"], asset["storage_kwh"]) == (80, 400)
    assert (saved["assets.battery_rate"], saved["assets.storage_kwh"]) == (80, 400)


@pytest.mark.parametrize("size", [0, -5, "large", True, None])
async def test_asset_size_that_is_none_saves_nothing(
    client: AsyncClient, size: object
) -> None:
    headers = await _register(client, "asset-bad-size@example.com")
    env_id = await _make_env(client, headers)
    bid = await _make_building(client, headers, env_id)
    aid = await _make_asset(client, headers, env_id, bid)

    put = await client.put(
        f"/api/v1/assets/{aid}/parameters",
        json={"parameters": {"assets.storage_kwh": 90, "assets.battery_rate": size}},
        headers=headers,
    )

    assert put.status_code == 422, put.text
    asset, saved = await _asset_after(client, headers, aid)
    assert (asset["capacity_kw"], asset["storage_kwh"], saved) == (50, None, {})


# ---------- ConfigService priority resolution ----------

_test_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        # global only
        ([("global", None, "k", "g")], "g"),
        # workspace overrides global
        ([("global", None, "k", "g"), ("workspace", 1, "k", "w")], "w"),
        # environment overrides workspace
        (
            [
                ("global", None, "k", "g"),
                ("workspace", 1, "k", "w"),
                ("environment", 2, "k", "e"),
            ],
            "e",
        ),
        # asset wins overall
        (
            [
                ("global", None, "k", "g"),
                ("workspace", 1, "k", "w"),
                ("environment", 2, "k", "e"),
                ("lec", 3, "k", "l"),
                ("building", 4, "k", "b"),
                ("asset", 5, "k", "a"),
            ],
            "a",
        ),
    ],
)
async def test_config_service_priority(
    client: AsyncClient,  # ensures clean_db fixture runs around this test
    rows: list[tuple[str, int | None, str, str]],
    expected: str,
) -> None:
    """ConfigService.get applies the documented priority order."""
    from sqlalchemy import delete

    from app.models.config_parameter import ConfigParameter
    from app.services.config_service import ConfigService

    async with _TestSession() as db:
        # Wipe any leftover rows for this test key so cases don't pollute each other.
        await db.execute(delete(ConfigParameter).where(ConfigParameter.key == "k"))
        await db.commit()

        for scope, scope_id, key, value in rows:
            await ConfigService.set_param(
                db, key=key, value=value, scope=scope, scope_id=scope_id
            )
        got = await ConfigService.get(
            db,
            "k",
            workspace_id=1,
            environment_id=2,
            lec_id=3,
            building_id=4,
            asset_id=5,
        )
        assert got == expected
