"""Integration tests for rule extraction API endpoint.

Phase 5: Test IF-THEN rule extraction from simulation dispatch via API.
"""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.simulation import Simulation


@pytest.fixture
async def completed_simulation_with_dispatch(
    db: AsyncSession, auth_client: AsyncClient
) -> Simulation:
    """Create a completed simulation with dispatch data suitable for rule extraction."""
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
        name="Rule Extraction Test Environment",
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
        name="Rule Extraction Test Scenario",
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

    # Create completed simulation with realistic dispatch data
    # Simulate 24 hourly timesteps with charge/discharge patterns
    power_flow = []
    for h in range(24):
        # Charge during low price hours (0-6), discharge during high price (16-20)
        if h < 6:
            power_flow.append(3.0)  # Charging
        elif 16 <= h <= 20:
            power_flow.append(-3.0)  # Discharging
        else:
            power_flow.append(0.0)  # Idle

    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="sac",
        horizon_hours=24,
        dispatch={
            "timestamps": [f"2024-01-01T{h:02d}:00:00" for h in range(24)],
            "power_flow": power_flow,
        },
        forecast_data={
            "prices": [
                0.10,
                0.08,
                0.07,
                0.06,
                0.05,
                0.04,  # Low price (0-5)
                0.12,
                0.15,
                0.18,
                0.22,
                0.28,
                0.32,  # Rising (6-11)
                0.35,
                0.30,
                0.28,
                0.30,
                0.38,
                0.42,  # High price (12-17)
                0.45,
                0.40,
                0.35,
                0.25,
                0.18,
                0.12,  # Declining (18-23)
            ],
            "pv_forecast": [0.0] * 6
            + [
                0.5,
                1.5,
                3.0,
                4.0,
                5.0,
                4.5,
                3.5,
                4.0,
                5.5,
                6.0,
                5.0,
                3.0,
                1.5,
                0.5,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
            ],
        },
        kpis={"total_cost": 125.50},
        solve_time_s=0.5,
    )
    db.add(simulation)
    await db.commit()
    await db.refresh(simulation)

    return simulation


@pytest.mark.asyncio
async def test_extract_rules_success(
    auth_client: AsyncClient,
    completed_simulation_with_dispatch: Simulation,
):
    """Test POST /simulations/{id}/extract-rules extracts IF-THEN rules."""
    sim = completed_simulation_with_dispatch

    response = await auth_client.post(
        f"/api/v1/simulations/{sim.id}/extract-rules",
    )

    assert response.status_code == 200
    data = response.json()

    assert data["simulation_id"] == sim.id
    assert data["algorithm"] == "sac"
    assert data["extraction_method"] == "dispatch_analysis"
    assert data["total_rules"] >= 0

    # All rules should have valid structure
    for rule in data["rules"]:
        assert "condition" in rule
        assert "action" in rule
        assert "confidence" in rule
        assert 0.0 <= rule["confidence"] <= 1.0
        assert "samples" in rule
        assert rule["samples"] >= 0

    # Rules should be sorted by confidence (descending)
    if len(data["rules"]) > 1:
        for i in range(len(data["rules"]) - 1):
            assert data["rules"][i]["confidence"] >= data["rules"][i + 1]["confidence"]


@pytest.mark.asyncio
async def test_extract_rules_simulation_not_found(
    auth_client: AsyncClient,
):
    """Test POST /simulations/{id}/extract-rules with non-existent simulation."""
    response = await auth_client.post("/api/v1/simulations/99999/extract-rules")

    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_extract_rules_simulation_not_completed(
    auth_client: AsyncClient,
    db: AsyncSession,
):
    """Test POST /simulations/{id}/extract-rules rejects incomplete simulations."""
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

    user_email = getattr(auth_client, "_test_user_email", "upload-test@example.com")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    env = Environment(
        name="Incomplete Test Env",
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

    response = await auth_client.post(
        f"/api/v1/simulations/{simulation.id}/extract-rules",
    )

    assert response.status_code == 400
    assert "completed" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_extract_rules_requires_auth(
    client: AsyncClient,
):
    """Test POST /simulations/{id}/extract-rules requires authentication."""
    response = await client.post("/api/v1/simulations/1/extract-rules")

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_extracted_rules_after_extraction(
    auth_client: AsyncClient,
    completed_simulation_with_dispatch: Simulation,
):
    """Test GET /simulations/{id}/extracted-rules returns previously extracted rules."""
    sim = completed_simulation_with_dispatch

    # First extract rules
    post_response = await auth_client.post(
        f"/api/v1/simulations/{sim.id}/extract-rules",
    )
    assert post_response.status_code == 200
    post_data = post_response.json()

    # Then retrieve them
    get_response = await auth_client.get(
        f"/api/v1/simulations/{sim.id}/extracted-rules",
    )
    assert get_response.status_code == 200
    get_data = get_response.json()

    # The returned rules should match
    assert get_data["simulation_id"] == sim.id
    assert get_data["total_rules"] == post_data["total_rules"]
    assert len(get_data["rules"]) == len(post_data["rules"])

    for i, rule in enumerate(get_data["rules"]):
        assert rule["condition"] == post_data["rules"][i]["condition"]
        assert rule["action"] == post_data["rules"][i]["action"]
        assert rule["confidence"] == post_data["rules"][i]["confidence"]


@pytest.mark.asyncio
async def test_get_extracted_rules_no_extraction_yet(
    auth_client: AsyncClient,
    completed_simulation_with_dispatch: Simulation,
):
    """Test GET /simulations/{id}/extracted-rules returns empty list when none exist."""
    sim = completed_simulation_with_dispatch

    response = await auth_client.get(
        f"/api/v1/simulations/{sim.id}/extracted-rules",
    )

    assert response.status_code == 200
    data = response.json()

    assert data["simulation_id"] == sim.id
    assert data["total_rules"] == 0
    assert data["rules"] == []


@pytest.mark.asyncio
async def test_get_extracted_rules_simulation_not_found(
    auth_client: AsyncClient,
):
    """Test GET /simulations/{id}/extracted-rules with non-existent simulation."""
    response = await auth_client.get("/api/v1/simulations/99999/extracted-rules")

    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_extract_rules_stores_in_kpis(
    auth_client: AsyncClient,
    db: AsyncSession,
    completed_simulation_with_dispatch: Simulation,
):
    """Test that extracted rules are stored in simulation KPIs."""
    sim = completed_simulation_with_dispatch

    # Extract rules via API
    response = await auth_client.post(
        f"/api/v1/simulations/{sim.id}/extract-rules",
    )
    assert response.status_code == 200

    # Verify rules were stored by querying fresh from DB (bypass ORM cache)
    stmt = (
        select(Simulation)
        .where(Simulation.id == sim.id)
        .execution_options(populate_existing=True)
    )
    result = await db.execute(stmt)
    fresh_sim = result.scalar_one()
    kpis = fresh_sim.kpis or {}
    assert "extracted_rules" in kpis
    assert "rule_extraction_method" in kpis
    assert kpis["rule_extraction_method"] == "dispatch_analysis"

    # Stored rules should have correct structure
    stored_rules = kpis["extracted_rules"]
    assert isinstance(stored_rules, list)
    for rule in stored_rules:
        assert "condition" in rule
        assert "action" in rule
        assert "confidence" in rule
        assert "samples" in rule
