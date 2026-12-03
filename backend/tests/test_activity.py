"""Activity feed: GET /api/v1/activity."""

from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dataset import Dataset
from app.models.enums import (
    AlgorithmType,
    DatasetCategory,
    ExperimentStatus,
    FileType,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
)
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.experiment import Experiment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy


async def _create_environment(client: AsyncClient, name: str) -> int:
    resp = await client.post(
        "/api/v1/environments",
        json={"name": name, "environment_type": "LEC", "country": "NL"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


@pytest.mark.asyncio
async def test_activity_is_a_filterable_newest_first_change_log(
    auth_client: AsyncClient, db
) -> None:
    env_id = await _create_environment(auth_client, "Delft Harbour")
    other_env_id = await _create_environment(auth_client, "Utrecht Campus")
    task = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Harbour load", "forecast_type": "electric_demand"},
    )
    assert task.status_code == 201, task.text

    # An edit an hour after creation is a change; a creation stamp alone is not.
    await db.execute(
        update(Environment)
        .where(Environment.id == env_id)
        .values(updated_at=Environment.created_at + timedelta(hours=1))
    )
    await db.commit()

    resp = await auth_client.get("/api/v1/activity")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    kinds = [(i["category"], i["action"], i["object_name"]) for i in body["items"]]
    assert body["total"] == 4
    assert kinds[0] == ("environment", "updated", "Delft Harbour")
    assert set(kinds[1:]) == {
        ("forecast", "created", "Harbour load"),
        ("environment", "created", "Utrecht Campus"),
        ("environment", "created", "Delft Harbour"),
    }
    assert body["items"][0]["actor_name"] == "Upload Test User"
    assert body["items"][0]["status"] == "draft"

    by_category = (
        await auth_client.get("/api/v1/activity", params={"category": "forecast"})
    ).json()
    assert [i["object_name"] for i in by_category["items"]] == ["Harbour load"]

    by_env = (
        await auth_client.get(
            "/api/v1/activity", params={"environment_id": other_env_id}
        )
    ).json()
    assert [(i["action"], i["object_id"]) for i in by_env["items"]] == [
        ("created", other_env_id)
    ]

    by_search = (
        await auth_client.get("/api/v1/activity", params={"q": "harbour"})
    ).json()
    assert by_search["total"] == 3

    page = (
        await auth_client.get("/api/v1/activity", params={"limit": 3, "skip": 3})
    ).json()
    assert len(page["items"]) == 1
    assert page["has_more"] is False
    first = (await auth_client.get("/api/v1/activity", params={"limit": 3})).json()
    assert first["has_more"] is True


@pytest.mark.asyncio
async def test_activity_hides_other_users_changes(auth_client: AsyncClient) -> None:
    await _create_environment(auth_client, "Mine")
    other = await auth_client.post(
        "/api/v1/auth/register",
        json={
            "email": "activity-other@example.com",
            "password": "testpassword123",
            "name": "Other User",
        },
    )
    assert other.status_code == 201, other.text
    headers = {"Authorization": f"Bearer {other.json()['access_token']}"}

    resp = await auth_client.get("/api/v1/activity", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


@pytest.mark.asyncio
async def test_inventory_lists_current_owned_items_and_live_run_status(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    env_id = await _create_environment(auth_client, "Delft Harbour")
    owner = await db.scalar(select(Environment.user_id).where(Environment.id == env_id))
    assert owner is not None
    task = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={"name": "Harbour load", "forecast_type": "electric_demand"},
    )
    assert task.status_code == 201, task.text

    await db.execute(
        update(Environment)
        .where(Environment.id == env_id)
        .values(updated_at=Environment.created_at + timedelta(hours=1))
    )
    scenario = Scenario(
        environment_id=env_id,
        name="High demand",
        strategy=ScenarioStrategy.BALANCED,
    )
    db.add(scenario)
    await db.flush()
    strategy = Strategy(
        scenario_id=scenario.id,
        name="Network sizing",
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.MILP,
    )
    db.add(strategy)
    await db.flush()
    simulation = Simulation(strategy_id=strategy.id, status=SimulationStatus.RUNNING)
    run = EnvironmentRun(
        environment_id=env_id, algorithm="milp", status=SimulationStatus.COMPLETED
    )
    forecast = Experiment(
        created_by=owner,
        service="forecasting",
        name="Harbour load run",
        engine_id="forecast",
        forecast_task_id=task.json()["id"],
    )
    dataset = Dataset(
        uploaded_by=owner,
        name="Meter readings",
        category=DatasetCategory.DEMAND,
        file_type=FileType.CSV,
        file_path="meter.csv",
        file_size_bytes=100,
    )
    db.add_all((simulation, run, forecast, dataset))
    await db.commit()

    async def get_page(skip: int) -> dict[str, Any]:
        response = await auth_client.get(
            "/api/v1/activity", params={"inventory": True, "limit": 3, "skip": skip}
        )
        assert response.status_code == 200, response.text
        return response.json()

    first, second = await get_page(0), await get_page(3)
    assert first["total"] == second["total"] == 5
    assert first["has_more"] and not second["has_more"]
    assert {
        (item["object_type"], item["object_id"], item["status"])
        for item in first["items"] + second["items"]
    } == {
        ("environment", env_id, "draft"),
        ("simulation", simulation.id, "running"),
        ("environment_run", run.id, "completed"),
        ("experiment", forecast.id, "queued"),
        ("dataset", dataset.id, None),
    }

    simulation.status = SimulationStatus.COMPLETED
    forecast.status = ExperimentStatus.FAILED
    await db.commit()
    refreshed = await auth_client.get(
        "/api/v1/activity",
        params=[
            ("inventory", "true"),
            ("category", "simulation"),
            ("category", "forecast"),
        ],
    )
    assert refreshed.status_code == 200, refreshed.text
    assert {
        (item["object_type"], item["environment_id"], item["status"])
        for item in refreshed.json()["items"]
    } == {
        ("simulation", env_id, "completed"),
        ("environment_run", env_id, "completed"),
        ("experiment", None, "failed"),
    }

    other = await auth_client.post(
        "/api/v1/auth/register",
        json={
            "email": "inventory-other@example.com",
            "password": "testpassword123",
            "name": "Other User",
        },
    )
    assert other.status_code == 201, other.text
    response = await auth_client.get(
        "/api/v1/activity",
        params={"inventory": True},
        headers={"Authorization": f"Bearer {other.json()['access_token']}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
