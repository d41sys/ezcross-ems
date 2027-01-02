"""The list of environments says how many experiments each one has."""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.simulation import create_environment_simulation
from app.schemas.simulation import EnvironmentSimulationCreate


async def test_an_environment_counts_its_experiments_and_not_its_editor_rows(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    async def make(path: str, body: dict[str, object]) -> int:
        response = await auth_client.post(f"/api/v1{path}", json=body)
        assert response.status_code == 201, response.text
        return int(response.json()["id"])

    kind = {"environment_type": "BUILDING", "country": "NL"}
    busy = await make("/environments", {"name": "Busy", **kind})
    quiet = await make("/environments", {"name": "Quiet", **kind})
    rows = {"metadata": {"simulation_rows": [{"id": "1"}]}}
    patched = await auth_client.patch(f"/api/v1/environments/{quiet}", json=rows)
    assert patched.status_code == 200, patched.text
    building = await make(
        f"/environments/{busy}/buildings",
        {"name": "School", "building_type": "RESIDENTIAL", "floor_area_m2": 200.0},
    )
    for name in ("First", "Second"):
        await create_environment_simulation(
            db, busy, EnvironmentSimulationCreate(name=name, building_id=building)
        )

    listed = (await auth_client.get("/api/v1/environments")).json()
    assert {e["name"]: e["experiment_count"] for e in listed} == {"Busy": 2, "Quiet": 0}
