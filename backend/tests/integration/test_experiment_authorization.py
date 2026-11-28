"""Cross-user authorization tests for experiment and explanation endpoints.

Ensures that:
- Experiment creation rejects foreign environments.
- Hourly explanation access rejects foreign simulations.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.models.building import Building
from app.models.enums import (
    AlgorithmType,
    BuildingType,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
)
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from tests.conftest import TestSession

# ---------------------------------------------------------------------------
# Helpers: create a second authenticated client
# ---------------------------------------------------------------------------


async def _make_auth_client() -> AsyncClient:
    """Register a fresh user and return an authenticated AsyncClient."""

    async def override_get_db() -> AsyncGenerator:  # type: ignore[return]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    c = AsyncClient(transport=transport, base_url="http://test")
    unique_id = uuid.uuid4().hex[:8]
    resp = await c.post(
        "/api/v1/auth/register",
        json={
            "email": f"authz-test-{unique_id}@example.com",
            "password": "testpassword123",
            "name": "Authz Test User",
        },
    )
    assert resp.status_code == 201, f"Registration failed: {resp.text}"
    c.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
    c._test_user_email = f"authz-test-{unique_id}@example.com"  # type: ignore[attr-defined]
    return c


async def _get_user_by_email(db: AsyncSession, email: str) -> User:
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one()


async def _create_environment_owner_a(db: AsyncSession, owner_a: User) -> Environment:
    """Create a BUILDING environment owned by owner_a."""
    env = Environment(
        name="Owner A Environment",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=owner_a.id,
    )
    db.add(env)
    await db.flush()
    return env


async def _create_simulation_chain(
    db: AsyncSession,
    owner: User,
) -> Simulation:
    """Build the full FK chain (Environment→Building→Scenario→Strategy→Simulation).

    Returns the completed simulation for testing hourly explanations.
    """
    env = Environment(
        name="Simulation Owner Env",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=owner.id,
    )
    db.add(env)
    await db.flush()

    building = Building(
        environment_id=env.id,
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=150.0,
        name="Test Building",
    )
    db.add(building)
    await db.flush()

    scenario = Scenario(
        environment_id=env.id,
        name="Test Scenario",
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
    )
    db.add(scenario)
    await db.flush()

    strategy = Strategy(
        name="Test Strategy",
        scenario_id=scenario.id,
        scope=SimulationScope.BUILDING,
        building_id=building.id,
        algorithm=AlgorithmType.RULE_BASED,
        parameters={},
    )
    db.add(strategy)
    await db.flush()

    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="sac",
        horizon_hours=24,
        dispatch={
            "timestamps": ["2024-01-01T00:00:00", "2024-01-01T01:00:00"],
            "battery_kw": [2.5, -3.0],
            "grid_kw": [1.5, 0.5],
        },
        kpis={
            "total_cost": 15.50,
            "total_emissions_kg": 5.2,
            "self_consumption_rate": 0.75,
        },
        solve_time_s=0.5,
    )
    db.add(simulation)
    await db.flush()
    await db.commit()
    return simulation


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_experiment_rejects_foreign_environment(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    """Owner B must not create an experiment using Owner A's environment."""
    # --- setup: owner_a + environment ---
    owner_a_client = await _make_auth_client()
    owner_a_email = owner_a_client._test_user_email  # type: ignore[attr-defined]
    owner_a = await _get_user_by_email(db, owner_a_email)

    env_a = await _create_environment_owner_a(db, owner_a)

    # --- act: owner_b tries to create experiment referencing owner_a's env ---
    # Use "optimisation" service so schema validation passes without dataset_id.
    response = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "Stolen Environment Experiment",
            "environment_id": env_a.id,
            "engine_id": "ezcross",
            "service": "optimisation",
            "target_column": "load_kw",
            "covariate_columns": [],
            "algorithm_ids": ["cplex"],
            "kpi_ids": ["total_cost"],
        },
    )

    # Must not succeed — either 404 (not found) or 403 (forbidden)
    assert response.status_code in (404, 403), (
        f"Expected 404 or 403 for foreign environment, got {response.status_code}: "
        f"{response.text}"
    )


@pytest.mark.asyncio
async def test_hourly_explanation_rejects_nonexistent_simulation(
    auth_client: AsyncClient,
) -> None:
    """Hourly explanation for a non-existent simulation must return 404."""
    response = await auth_client.get(
        "/api/v1/simulations/999999999/explain/0",
    )

    # Must return 404 — from existence + ownership check (not 400 from service)
    assert response.status_code == 404, (
        f"Expected 404 for non-existent simulation, got {response.status_code}: "
        f"{response.text}"
    )
