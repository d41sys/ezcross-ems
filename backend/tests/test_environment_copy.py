"""Copying an environment: a full site of its own, and nothing of the original's results."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text

from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import ProfileKind, WorkspaceRole
from app.models.environment import Environment
from app.models.workspace import Workspace, WorkspaceMember
from app.repositories import environment_copy
from app.services import environment_endpoint_service, environment_file_storage
from app.services.environment_copy import renumber_metadata
from app.services.troef import site_profiles
from tests.conftest import TestSession

HOURS = 8760
ROW = {
    "id": "1",
    "year": "2025",
    "pvFactor": "1",
    "batteryCapacity": "1",
    "batteryScale": "10",
    "batteryCycle": "1",
    "batteryUse": "100",
    "batteryRate": "5",
    "socMin": "10",
    "socMax": "90",
    "socLast": "50",
    "powerContract": "500",
    "chargeEff": "95",
    "dischargeEff": "95",
    "status": "completed",
}


@pytest.fixture(autouse=True)
def storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    root = tmp_path / "files"
    monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", root)
    monkeypatch.setattr(site_profiles, "SAMPLE_DIR", tmp_path / "samples")
    return root


async def send(
    client: AsyncClient, method: str, path: str, body: Any = None, expect: int = 200
) -> Any:
    response = await client.request(method, f"/api/v1{path}", json=body)
    assert response.status_code == expect, response.text
    return response.json() if response.content else None


async def upload(client: AsyncClient, env_id: int, kind: str, value: float) -> None:
    lines = "\n".join([str(value)] * HOURS)
    response = await client.post(
        f"/api/v1/environments/{env_id}/files/{kind}",
        files={"file": (f"my-{kind}.csv", io.BytesIO(lines.encode()), "text/csv")},
    )
    assert response.status_code == 200, response.text


async def add_site(client: AsyncClient, env_id: int) -> tuple[int, int, int]:
    """One community with one building that has one battery."""
    lec = await send(
        client,
        "POST",
        f"/environments/{env_id}/lecs",
        {"name": "North", "transformer_capacity_kw": 250.0},
        201,
    )
    building = await send(
        client,
        "POST",
        f"/environments/{env_id}/buildings",
        {"name": "School", "building_type": "RESIDENTIAL", "floor_area_m2": 200.0},
        201,
    )
    asset = await send(
        client,
        "POST",
        f"/environments/{env_id}/assets",
        {
            "name": "Battery",
            "asset_type": "BATTERY",
            "capacity_kw": 50.0,
            "building_id": building["id"],
        },
        201,
    )
    assigned = await client.post(
        f"/api/v1/lecs/{lec['id']}/buildings", json={"building_id": building["id"]}
    )
    assert assigned.is_success, assigned.text
    return lec["id"], building["id"], asset["id"]


async def copy(client: AsyncClient, env_id: int, name: str = "Copy") -> dict[str, Any]:
    made = await send(
        client, "POST", f"/environments/{env_id}/copy", {"name": name}, 201
    )
    assert made["id"] != env_id
    return dict(made)


async def site_ids(client: AsyncClient, env_id: int) -> tuple[int, int, int]:
    lecs = await send(client, "GET", f"/environments/{env_id}/lecs")
    buildings = await send(client, "GET", f"/environments/{env_id}/buildings")
    assets = await send(client, "GET", f"/environments/{env_id}/assets")
    assert (len(lecs), len(buildings), len(assets)) == (1, 1, 1)
    assert lecs[0]["building_ids"] == [buildings[0]["id"]]
    assert assets[0]["building_id"] == buildings[0]["id"]
    return lecs[0]["id"], buildings[0]["id"], assets[0]["id"]


async def test_the_copy_has_its_own_linked_site(
    auth_client: AsyncClient, environment_id: int
) -> None:
    original = await add_site(auth_client, environment_id)
    await send(
        auth_client,
        "PATCH",
        f"/environments/{environment_id}",
        {"status": "PUBLISHED", "description": "Two streets"},
    )
    async with TestSession() as db:
        env = await db.get_one(Environment, environment_id)
        workspace = Workspace(name="Lab", slug="lab", owner_id=env.user_id)
        db.add(workspace)
        await db.flush()
        db.add(
            WorkspaceMember(
                workspace_id=workspace.id,
                user_id=env.user_id,
                role=WorkspaceRole.OWNER,
            )
        )
        env.workspace_id = workspace.id
        await db.commit()

    made = await copy(auth_client, environment_id, "Winter")

    assert (made["name"], made["status"]) == ("Winter", "DRAFT")
    assert made["description"] == "Two streets"
    async with TestSession() as db:
        copied_env = await db.get_one(Environment, made["id"])
        assert copied_env.workspace_id is None, "the portfolio would count it twice"
    copied = await site_ids(auth_client, made["id"])
    assert all(new != old for new, old in zip(copied, original, strict=True))
    assert await site_ids(auth_client, environment_id) == original


async def test_pinned_values_are_copied_and_then_independent(
    auth_client: AsyncClient, environment_id: int
) -> None:
    original = await add_site(auth_client, environment_id)
    paths = ("lecs", "buildings", "assets")
    before = {"lec.price": 1.5, "lec.zone": "NL"}
    for path, row_id in zip(paths, original, strict=True):
        await send(
            auth_client, "PUT", f"/{path}/{row_id}/parameters", {"parameters": before}
        )

    made = await copy(auth_client, environment_id)

    copied = await site_ids(auth_client, made["id"])
    for path, row_id, source_id in zip(paths, copied, original, strict=True):
        url = f"/{path}/{row_id}/parameters"
        assert (await send(auth_client, "GET", url))["parameters"] == before
        await send(auth_client, "PUT", url, {"parameters": {"lec.price": 9.0}})
        source = await send(auth_client, "GET", f"/{path}/{source_id}/parameters")
        assert source["parameters"] == before


async def test_hourly_profiles_are_copied(
    auth_client: AsyncClient, environment_id: int
) -> None:
    _, building_id, _ = await add_site(auth_client, environment_id)
    values = [float(hour % 24) for hour in range(HOURS)]
    async with TestSession() as db:
        db.add(
            BuildingTimeSeries(
                building_id=building_id,
                kind=ProfileKind.DEMAND,
                year=2025,
                values=values,
                row_count=HOURS,
            )
        )
        await db.commit()

    made = await copy(auth_client, environment_id)

    _, copied_id, _ = await site_ids(auth_client, made["id"])
    async with TestSession() as db:
        rows = list(
            await db.scalars(
                select(BuildingTimeSeries).where(
                    BuildingTimeSeries.building_id.in_([building_id, copied_id])
                )
            )
        )
    assert {row.building_id for row in rows} == {building_id, copied_id}
    assert all(row.values == values and row.year == 2025 for row in rows)


async def test_a_run_of_the_copy_gives_the_same_result(
    auth_client: AsyncClient, environment_id: int
) -> None:
    await upload(auth_client, environment_id, "demand", 123)
    await upload(auth_client, environment_id, "pv", 7)
    await send(
        auth_client,
        "PATCH",
        f"/environments/{environment_id}",
        {
            "metadata": {
                **(await send(auth_client, "GET", f"/environments/{environment_id}"))[
                    "metadata"
                ],
                "simulation_rows": [ROW],
            }
        },
    )

    async def run(env_id: int) -> dict[str, Any]:
        env = await send(auth_client, "GET", f"/environments/{env_id}")
        done = await send(
            auth_client,
            "POST",
            f"/environments/{env_id}/runs",
            {
                "algorithm": "TROEF Building Model",
                "selected_simulation_ids": ["1"],
                "input_metadata_snapshot": env["metadata"],
            },
            201,
        )
        assert done["status"] == "COMPLETED", done["error_message"]
        return dict(done["result_summary"]["1"])

    expected = await run(environment_id)
    made = await copy(auth_client, environment_id)

    assert await send(auth_client, "GET", f"/environments/{made['id']}/runs") == []
    assert made["metadata"]["simulation_rows"] == [{**ROW, "status": "pending"}]
    # New files for the original do not reach the copy.
    await upload(auth_client, environment_id, "demand", 5)
    result = await run(made["id"])
    assert result["inputs"] == expected["inputs"]
    assert result["series"] == expected["series"]
    assert result["kpis"] == expected["kpis"]
    for record in made["metadata"]["uploaded_files"]:
        assert Path(record["filePath"]).parent.name == str(made["id"])
        assert Path(record["filePath"]).is_file()


async def test_a_file_that_is_gone_does_not_stop_the_copy(
    auth_client: AsyncClient, environment_id: int, storage: Path
) -> None:
    await upload(auth_client, environment_id, "demand", 1)
    (storage / str(environment_id) / f"{environment_id}_demand.csv").unlink()

    made = await copy(auth_client, environment_id)

    assert [f["fileName"] for f in made["metadata"]["uploaded_files"]] == [
        "my-demand.csv"
    ]


async def test_a_failed_copy_leaves_nothing_behind(
    auth_client: AsyncClient,
    environment_id: int,
    storage: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await upload(auth_client, environment_id, "demand", 1)

    def fail(*_: object, **__: object) -> None:
        raise RuntimeError("no room")

    monkeypatch.setattr(environment_endpoint_service, "renumber_metadata", fail)
    with pytest.raises(RuntimeError, match="no room"):
        await auth_client.post(
            f"/api/v1/environments/{environment_id}/copy", json={"name": "Copy"}
        )

    assert [path.name for path in storage.iterdir()] == [str(environment_id)]
    environments = await send(auth_client, "GET", "/environments")
    assert [env["id"] for env in environments] == [environment_id]


async def test_only_the_owner_can_copy(client: AsyncClient) -> None:
    async def sign_up(email: str) -> dict[str, str]:
        response = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "password123", "name": "Planner"},
        )
        assert response.status_code == 201, response.text
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    owner = await sign_up("owner@example.com")
    other = await sign_up("other@example.com")
    env = await client.post(
        "/api/v1/environments", json={"name": "Mine"}, headers=owner
    )
    url = f"/api/v1/environments/{env.json()['id']}/copy"

    refused = await client.post(url, json={"name": "Theirs"}, headers=other)
    blank = await client.post(url, json={"name": "   "}, headers=owner)

    assert refused.status_code == 404
    assert refused.json()["detail"] == "Environment not found"
    assert blank.status_code == 422


def test_metadata_follows_the_new_ids_and_leaves_text_alone() -> None:
    metadata: dict[str, Any] = {
        "year": 12,
        "source_building_id": 12,
        "lec_simulation_rows": [{"id": "lec-3"}],
        "troef_results": {"1": {}},
        "scope": {"kind": "community", "id": 3, "name": "N", "buildingIds": [12, 99]},
        "visualization_run": {"runId": 8, "jobId": "a", "tab": "day"},
        "building_info": {"name": "building-12", "groupBuildingId": "12"},
        "simulation_rows": [
            {"id": "12", "scopeKind": "building", "scopeId": "12", "lec_id": 3},
            {"id": "2", "scopeKind": "community", "scopeId": 3, "scopeName": "lec-3"},
            {"id": "3", "buildingId": 12},
        ],
        "uploaded_files": [{"fileName": "a.csv", "filePath": "/old/12/12_demand.csv"}],
        "asset_files": {"pv_generation_csv": {"filePath": "/old/12/12_production.csv"}},
        "canvas_state": {
            "nodeStates": {
                "pv": {"capacity_kw": 12, "pv_file_path": "/old/12/12_production.csv"},
                "load": {"demand_profile_file_path": "/elsewhere/own.csv"},
            }
        },
        "grid_canvas_state": {
            "version": 3,
            "buildingNodePositions": {"12": {"x": 12, "y": 3}, "99": {"x": 1, "y": 1}},
            "nodePositions": {"building-12": {"x": 1, "y": 2}, "lvBus-0": {"x": 0}},
            "nodeSizes": {"lec-3": {"width": 3, "height": 12}},
            "deletedEdgeIds": ["e-tap-bldg-12", "e-lv-tap-12", "e-grid-lec-3"],
            "deletedNodeIds": ["tap-12", "building-99"],
            "expandedBuildingId": 12,
            "customEdges": [
                {
                    "id": "custom-building-12-building-15",
                    "source": "building-12",
                    "target": "building-15",
                    "sourceHandle": "tap-12",
                    "label": "to building-12",
                }
            ],
            "annotations": [
                {"type": "text", "text": "See building-12"},
                {"type": "arrow", "source": "lec-3", "target": "building-15"},
            ],
        },
    }

    # The new ids overlap with old ones: 12 becomes 15, and 15 becomes 16.
    copied = renumber_metadata(
        metadata,
        buildings={12: 15, 15: 16},
        lecs={3: 12},
        files={
            "12_demand.csv": "/new/15_demand.csv",
            "12_production.csv": "/new/15_production.csv",
        },
    )

    assert copied == {
        "year": 12,
        "source_building_id": 12,
        "lec_simulation_rows": [{"id": "lec-3"}],
        "scope": {"kind": "community", "id": 12, "name": "N", "buildingIds": [15, 99]},
        "visualization_run": {"tab": "day"},
        "building_info": {"name": "building-12", "groupBuildingId": "15"},
        "simulation_rows": [
            {"id": "12", "scopeKind": "building", "scopeId": "15", "lec_id": 12},
            {"id": "2", "scopeKind": "community", "scopeId": 12, "scopeName": "lec-3"},
            {"id": "3", "buildingId": 15},
        ],
        "uploaded_files": [{"fileName": "a.csv", "filePath": "/new/15_demand.csv"}],
        "asset_files": {"pv_generation_csv": {"filePath": "/new/15_production.csv"}},
        "canvas_state": {
            "nodeStates": {
                "pv": {"capacity_kw": 12, "pv_file_path": "/new/15_production.csv"},
                "load": {"demand_profile_file_path": "/elsewhere/own.csv"},
            }
        },
        "grid_canvas_state": {
            "version": 3,
            "buildingNodePositions": {"15": {"x": 12, "y": 3}, "99": {"x": 1, "y": 1}},
            "nodePositions": {"building-15": {"x": 1, "y": 2}, "lvBus-0": {"x": 0}},
            "nodeSizes": {"lec-12": {"width": 3, "height": 12}},
            "deletedEdgeIds": ["e-tap-bldg-15", "e-lv-tap-15", "e-grid-lec-12"],
            "deletedNodeIds": ["tap-15", "building-99"],
            "expandedBuildingId": 15,
            "customEdges": [
                {
                    "id": "custom-building-15-building-16",
                    "source": "building-15",
                    "target": "building-16",
                    "sourceHandle": "tap-12",
                    "label": "to building-12",
                }
            ],
            "annotations": [
                {"type": "text", "text": "See building-12"},
                {"type": "arrow", "source": "lec-12", "target": "building-16"},
            ],
        },
    }
    assert metadata["grid_canvas_state"]["expandedBuildingId"] == 12


async def test_an_edit_during_the_copy_is_not_in_half_of_it(
    auth_client: AsyncClient, environment_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, building_id, asset_id = await add_site(auth_client, environment_id)
    copy_rows = environment_copy._copy_rows

    async def edited_halfway(db: Any, model: Any, *rest: Any) -> dict[int, int]:
        ids = await copy_rows(db, model, *rest)
        if model is Building:
            async with TestSession() as other:
                (await other.get_one(Building, building_id)).floor_area_m2 = 900.0
                (await other.get_one(Asset, asset_id)).capacity_kw = 900.0
                await other.commit()
        return ids

    monkeypatch.setattr(environment_copy, "_copy_rows", edited_halfway)
    made = await copy(auth_client, environment_id)

    url = f"/environments/{made['id']}"
    (building,) = await send(auth_client, "GET", f"{url}/buildings")
    (asset,) = await send(auth_client, "GET", f"{url}/assets")
    assert (building["floor_area_m2"], asset["capacity_kw"]) == (200.0, 50.0)


async def test_a_copy_that_waited_for_an_edit_has_it(
    auth_client: AsyncClient, environment_id: int
) -> None:
    waiting = text(
        "SELECT EXISTS (SELECT FROM pg_locks "
        "WHERE pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
    )
    async with TestSession() as other:
        env = await other.get_one(Environment, environment_id)
        env.description = "Two streets"
        await other.flush()
        copying = asyncio.create_task(copy(auth_client, environment_id))
        async with asyncio.timeout(10):
            while not await other.scalar(waiting):
                await asyncio.sleep(0.01)
        await other.commit()

    assert (await copying)["description"] == "Two streets"
