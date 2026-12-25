"""Simulations created for a building from its environment."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from kombu.exceptions import OperationalError  # type: ignore[import-untyped]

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


@pytest.mark.parametrize(
    ("body", "queue_error", "expected"),
    [
        ({"name": "Run", "building_id": 999_999}, None, 404),
        ({"name": "  "}, None, 422),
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
