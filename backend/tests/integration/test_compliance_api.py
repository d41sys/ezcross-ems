"""Integration tests for compliance API endpoints.

Phase 5: Test EU AI Act compliance report generation via API.
"""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.simulation import Simulation


@pytest.fixture
async def completed_simulation(
    db: AsyncSession, auth_client: AsyncClient
) -> Simulation:
    """Create a completed simulation with algorithm metadata."""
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
    from app.models.strategy import Strategy
    from app.models.user import User

    # Fetch authenticated user
    user_email = getattr(auth_client, "_test_user_email", "upload-test@example.com")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    # Create environment
    env = Environment(
        name="Compliance Test Environment",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    # Create building
    building = Building(
        environment_id=env.id,
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=150.0,
        name="Test Building",
    )
    db.add(building)
    await db.flush()

    # Create scenario
    scenario = Scenario(
        environment_id=env.id,
        name="Compliance Test Scenario",
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
    )
    db.add(scenario)
    await db.flush()

    # Create strategy
    strategy = Strategy(
        name="SAC Strategy",
        scenario_id=scenario.id,
        scope=SimulationScope.BUILDING,
        building_id=building.id,
        algorithm=AlgorithmType.RULE_BASED,
    )
    db.add(strategy)
    await db.flush()

    # Create completed simulation with algorithm used field
    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="RULE_BASED",
        solve_time_s=1.23,
        kpis={"total_cost": 125.50},
    )
    db.add(simulation)
    await db.commit()
    await db.refresh(simulation)

    return simulation


@pytest.mark.asyncio
async def test_get_compliance_checklist(
    auth_client: AsyncClient,
    completed_simulation: Simulation,
):
    """Test retrieving EU AI Act compliance checklist."""
    response = await auth_client.get(
        f"/api/v1/simulations/{completed_simulation.id}/compliance-checklist"
    )

    assert response.status_code == 200
    data = response.json()

    # Check required checklist structure
    assert "regulation" in data
    assert "checks" in data
    assert "certification_status" in data
    assert data["regulation"] == "EU AI Act (Regulation 2024/1689)"

    # Each check item should have status
    for check in data["checks"]:
        assert "requirement" in check
        assert "status" in check
        assert check["status"] in ["completed", "partial", "not_applicable"]


@pytest.mark.asyncio
async def test_get_compliance_checklist_not_found(
    auth_client: AsyncClient,
):
    """Test checklist endpoint with non-existent simulation."""
    response = await auth_client.get("/api/v1/simulations/99999/compliance-checklist")

    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_get_compliance_report_basic(
    auth_client: AsyncClient,
    completed_simulation: Simulation,
):
    """Test retrieving basic compliance report."""
    response = await auth_client.get(
        f"/api/v1/simulations/{completed_simulation.id}/compliance-report"
    )

    assert response.status_code == 200
    data = response.json()

    # Check report structure
    assert "report_id" in data
    assert "simulation_id" in data
    assert "generated_at" in data
    assert "algorithm_summary" in data
    assert "compliance_checklist" in data

    # Algorithm summary should have key fields
    algo_summary = data["algorithm_summary"]
    assert "algorithm_type" in algo_summary


@pytest.mark.asyncio
async def test_get_compliance_report_with_optional_sections(
    auth_client: AsyncClient,
    completed_simulation: Simulation,
):
    """Test compliance report with optional sections disabled."""
    response = await auth_client.get(
        f"/api/v1/simulations/{completed_simulation.id}/compliance-report",
        params={
            "include_shap": False,
            "include_rules": False,
            "include_override_history": False,
        },
    )

    assert response.status_code == 200
    data = response.json()

    # Optional sections should be None or empty
    assert data.get("shap_summaries") is None or data.get("shap_summaries") == []
    assert data.get("extracted_rules") is None or data.get("extracted_rules") == []
    assert data.get("override_history") is None or data.get("override_history") == []


@pytest.mark.asyncio
async def test_get_compliance_report_requires_auth(
    client,
    completed_simulation: Simulation,
):
    """Test that compliance report endpoint requires authentication."""
    response = await client.get(
        f"/api/v1/simulations/{completed_simulation.id}/compliance-report"
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_compliance_report_simulation_not_found(
    auth_client: AsyncClient,
):
    """Test compliance report with non-existent simulation."""
    response = await auth_client.get("/api/v1/simulations/99999/compliance-report")

    assert response.status_code == 404  # Simulation not found
    assert "not found" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_get_compliance_report_simulation_not_completed(
    auth_client: AsyncClient,
    db: AsyncSession,
):
    """Test compliance report with incomplete simulation."""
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
    from app.models.strategy import Strategy
    from app.models.user import User

    # Fetch authenticated user
    user_email = getattr(auth_client, "_test_user_email", "upload-test@example.com")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    # Create incomplete simulation
    env = Environment(
        name="Test Env",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=user.id,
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
    )
    db.add(strategy)
    await db.flush()

    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.RUNNING,  # Not completed
    )
    db.add(simulation)
    await db.commit()
    await db.refresh(simulation)

    response = await auth_client.get(
        f"/api/v1/simulations/{simulation.id}/compliance-report"
    )

    assert response.status_code == 400
    assert "not complete" in response.json()["detail"].lower()
