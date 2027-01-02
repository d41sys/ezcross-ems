"""Simulations of a building or a community, created from its environment."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from kombu.exceptions import OperationalError  # type: ignore[import-untyped]

from app.models.asset import Asset
from app.models.enums import AssetType
from app.services.simulation_runner import run_simulation
from tests.conftest import TestSession

_ENQUEUE = "app.tasks.simulation_task.run_simulation_task.apply_async"


async def _create_building(
    client: AsyncClient, headers: dict[str, str], environment_id: int
) -> int:
    response = await client.post(
        f"/api/v1/environments/{environment_id}/buildings",
        headers=headers,
        json={"name": "Hall", "building_type": "OFFICE", "floor_area_m2": 100},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def test_simulation_of_a_building_is_queued_listed_and_runs(
    client: AsyncClient, auth_headers: dict[str, str], environment_id: int
) -> None:
    building_id = await _create_building(client, auth_headers, environment_id)
    url = f"/api/v1/environments/{environment_id}/simulations"

    with patch(_ENQUEUE) as enqueue:
        created = await client.post(
            url,
            headers=auth_headers,
            json={"name": " Double PV ", "building_id": building_id, "pv_factor": 2},
        )
    assert created.status_code == 201, created.text
    enqueue.assert_called_once()
    assert enqueue.call_args.args == ((created.json()["id"],),)

    async with TestSession() as session:
        await run_simulation(created.json()["id"], session)

    [listed] = (await client.get(url, headers=auth_headers)).json()
    assert listed["name"] == "Double PV"
    assert (listed["building_id"], listed["building_name"]) == (building_id, "Hall")
    assert listed["pv_factor"] == 2
    assert listed["status"] == "COMPLETED"
    assert listed["algorithm_used"] == "rule_based"
    assert listed["kpis"]["grid_import_kwh"] > 0


async def _create_community(
    client: AsyncClient, headers: dict[str, str], environment_id: int, limit: float
) -> int:
    response = await client.post(
        f"/api/v1/environments/{environment_id}/lecs",
        headers=headers,
        json={"name": "North", "transformer_capacity_kw": limit},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _create_member(
    client: AsyncClient, headers: dict[str, str], environment_id: int, lec_id: int
) -> int:
    building_id = await _create_building(client, headers, environment_id)
    joined = await client.post(
        f"/api/v1/lecs/{lec_id}/buildings",
        headers=headers,
        json={"building_id": building_id},
    )
    assert joined.status_code == 200, joined.text
    return building_id


@pytest.mark.parametrize(("asked", "used"), [(None, 3.0), (500.0, 3.0), (2.0, 2.0)])
async def test_a_community_is_simulated_whole_and_within_its_transformer(
    client: AsyncClient,
    auth_headers: dict[str, str],
    environment_id: int,
    asked: float | None,
    used: float,
) -> None:
    lec_id = await _create_community(client, auth_headers, environment_id, 3.0)
    for _ in range(2):
        await _create_member(client, auth_headers, environment_id, lec_id)
    url = f"/api/v1/environments/{environment_id}/simulations"

    with patch(_ENQUEUE):
        created = await client.post(
            url,
            headers=auth_headers,
            json={"name": "All", "lec_id": lec_id, "power_contract_kw": asked},
        )
    assert created.status_code == 201, created.text
    async with TestSession() as session:
        await run_simulation(created.json()["id"], session)

    [listed] = (await client.get(url, headers=auth_headers)).json()
    assert listed["status"] == "COMPLETED", listed["error_message"]
    assert (listed["lec_id"], listed["lec_name"]) == (lec_id, "North")
    assert (listed["building_id"], listed["building_name"]) == (None, None)
    assert listed["power_contract_kw"] == used
    assert listed["kpis"]["peak_import_kw"] == used
    detail = await client.get(
        f"/api/v1/simulations/{created.json()['id']}/detail", headers=auth_headers
    )
    assert detail.json()["forecast_data"]["buildings_count"] == 2


async def test_a_community_has_the_panels_and_batteries_of_all_its_buildings(
    client: AsyncClient, auth_headers: dict[str, str], environment_id: int
) -> None:
    lec_id = await _create_community(client, auth_headers, environment_id, 50.0)
    members = [
        await _create_member(client, auth_headers, environment_id, lec_id)
        for _ in range(2)
    ]
    outsider = await _create_building(client, auth_headers, environment_id)

    def asset(building_id: int, kind: AssetType, kw: float, kwh: float | None) -> Asset:
        return Asset(
            name=kind.value,
            asset_type=kind,
            capacity_kw=kw,
            storage_kwh=kwh,
            environment_id=environment_id,
            building_id=building_id,
        )

    async with TestSession() as session:
        # A large environment: those of the community come after a thousand others.
        session.add_all(
            asset(outsider, AssetType.SOLAR_PV, 1.0, None) for _ in range(1000)
        )
        await session.flush()
        for building_id, kw in zip(members, (5.0, 7.0), strict=True):
            session.add(asset(building_id, AssetType.SOLAR_PV, kw, None))
            session.add(asset(building_id, AssetType.BATTERY, kw, 2 * kw))
        await session.commit()

    with patch(_ENQUEUE):
        created = await client.post(
            f"/api/v1/environments/{environment_id}/simulations",
            headers=auth_headers,
            json={"name": "All", "lec_id": lec_id},
        )
    assert created.status_code == 201, created.text
    async with TestSession() as session:
        await run_simulation(created.json()["id"], session)

    detail = await client.get(
        f"/api/v1/simulations/{created.json()['id']}/detail", headers=auth_headers
    )
    assert detail.json()["status"] == "COMPLETED", detail.json()["error_message"]
    used = [
        (one["asset_type"], one["capacity_kw"], one["capacity_kwh"])
        for one in detail.json()["forecast_data"]["assets"]
    ]
    assert sorted(used, key=str) == [
        ("BATTERY", 5.0, 10.0),
        ("BATTERY", 7.0, 14.0),
        ("SOLAR_PV", 5.0, None),
        ("SOLAR_PV", 7.0, None),
    ]
    assert detail.json()["forecast_data"]["pv_assets_count"] == 2


@pytest.mark.parametrize(
    ("with_building", "lec", "expected"),
    [
        (False, "missing", 404),
        (False, "elsewhere", 404),
        (False, "empty", 422),
        (True, "empty", 422),
    ],
)
async def test_a_community_that_can_not_be_simulated_is_refused(
    client: AsyncClient,
    auth_headers: dict[str, str],
    environment_id: int,
    with_building: bool,
    lec: str,
    expected: int,
) -> None:
    lec_id = 999_999
    if lec == "empty":
        lec_id = await _create_community(client, auth_headers, environment_id, 3.0)
    elif lec == "elsewhere":
        other = await client.post(
            "/api/v1/environments",
            headers=auth_headers,
            json={"name": "Other", "environment_type": "LEC", "country": "NL"},
        )
        other_id = int(other.json()["id"])
        lec_id = await _create_community(client, auth_headers, other_id, 3.0)
        await _create_member(client, auth_headers, other_id, lec_id)
    body: dict[str, object] = {"name": "All", "lec_id": lec_id}
    if with_building:
        body["building_id"] = await _create_building(
            client, auth_headers, environment_id
        )
    base = f"/api/v1/environments/{environment_id}"

    with patch(_ENQUEUE) as enqueue:
        response = await client.post(
            f"{base}/simulations", headers=auth_headers, json=body
        )

    assert response.status_code == expected, response.text
    enqueue.assert_not_called()
    assert (await client.get(f"{base}/scenarios", headers=auth_headers)).json() == []


@pytest.mark.parametrize(
    ("body", "queue_error", "expected"),
    [
        ({"name": "Run", "building_id": 999_999}, None, 404),
        ({"name": "  "}, None, 422),
        ({"name": "Run", "building_id": None}, None, 422),
        ({"name": "Run"}, OperationalError("no broker"), 503),
    ],
)
async def test_refused_simulation_leaves_nothing_behind(
    client: AsyncClient,
    auth_headers: dict[str, str],
    environment_id: int,
    body: dict[str, object],
    queue_error: Exception | None,
    expected: int,
) -> None:
    building_id = await _create_building(client, auth_headers, environment_id)
    base = f"/api/v1/environments/{environment_id}"

    with patch(_ENQUEUE, side_effect=queue_error):
        response = await client.post(
            f"{base}/simulations",
            headers=auth_headers,
            json={"building_id": building_id, **body},
        )

    assert response.status_code == expected, response.text
    for path in ("simulations", "scenarios"):
        assert (await client.get(f"{base}/{path}", headers=auth_headers)).json() == []


@pytest.mark.parametrize("target", ["building", "environment"])
async def test_building_and_environment_with_a_simulation_can_be_deleted(
    client: AsyncClient, auth_headers: dict[str, str], environment_id: int, target: str
) -> None:
    building_id = await _create_building(client, auth_headers, environment_id)
    with patch(_ENQUEUE):
        created = await client.post(
            f"/api/v1/environments/{environment_id}/simulations",
            headers=auth_headers,
            json={"name": "Run", "building_id": building_id},
        )
    path = (
        f"buildings/{building_id}"
        if target == "building"
        else f"environments/{environment_id}"
    )

    deleted = await client.delete(f"/api/v1/{path}", headers=auth_headers)

    assert deleted.status_code == 204, deleted.text
    simulation = await client.get(
        f"/api/v1/simulations/{created.json()['id']}", headers=auth_headers
    )
    assert simulation.status_code == 404
