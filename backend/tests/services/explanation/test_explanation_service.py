"""Unit tests for ExplanationService (Phase 4).

Tests the actual async ExplanationService that works with the database,
not the static backward-compatibility wrapper.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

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
from app.repositories.explanation_repository import create_shap_explanation
from app.services.explanation.explanation_service import ExplanationService


@pytest.fixture
async def sample_user(db: AsyncSession) -> User:
    """Create a test user with unique email."""
    import uuid

    unique_id = uuid.uuid4().hex[:8]
    user = User(
        email=f"test-explanation-{unique_id}@example.com",
        name="Test User",
        password_hash="fakehash",
    )
    db.add(user)
    await db.flush()
    return user


@pytest.fixture
async def sample_simulation(db: AsyncSession, sample_user: User) -> Simulation:
    """Create a completed simulation with dispatch data."""
    # Create environment
    env = Environment(
        name="Test Environment",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=sample_user.id,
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
        name="Test Scenario",
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
    )
    db.add(scenario)
    await db.flush()

    # Create strategy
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

    # Create simulation with realistic dispatch data
    dispatch_data = []
    for hour in range(24):
        # Simulate discharge at high-price hours (18-20)
        if 18 <= hour <= 20:
            dispatch_data.append(
                {
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 5.0,
                    "battery_soc": 0.7 - (hour - 18) * 0.1,
                    "grid_import_kw": 0.0,
                    "grid_export_kw": 0.0,
                    "pv_kw": 0.0,
                    "demand_kw": 5.0,
                }
            )
        # Simulate charge at low-price hours (2-4)
        elif 2 <= hour <= 4:
            dispatch_data.append(
                {
                    "battery_charge_kw": 4.0,
                    "battery_discharge_kw": 0.0,
                    "battery_soc": 0.3 + (hour - 2) * 0.1,
                    "grid_import_kw": 4.0,
                    "grid_export_kw": 0.0,
                    "pv_kw": 0.0,
                    "demand_kw": 0.0,
                }
            )
        else:
            dispatch_data.append(
                {
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 0.0,
                    "battery_soc": 0.5,
                    "grid_import_kw": 2.0,
                    "grid_export_kw": 0.0,
                    "pv_kw": 0.0,
                    "demand_kw": 2.0,
                }
            )

    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="sac",
        horizon_hours=24,
        dispatch=dispatch_data,
        forecast_data={
            "tariffs": {
                "import_prices": [0.35 if 18 <= h <= 20 else 0.12 for h in range(24)]
            },
            "demand": [5.0 if 18 <= h <= 20 else 2.0 for h in range(24)],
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


@pytest.mark.asyncio
async def test_explain_hour_discharge(db: AsyncSession, sample_simulation: Simulation):
    """Test explanation generation for battery discharge hour."""
    service = ExplanationService(db)

    # Hour 18 should be discharging
    result = await service.explain_hour(
        simulation_id=sample_simulation.id,
        hour=18,
        level="simple",
    )

    assert result["simulation_id"] == sample_simulation.id
    assert result["hour"] == 18
    assert result["level"] == "simple"
    assert "explanation" in result
    assert (
        "discharged" in result["explanation"].lower()
        or "discharge" in result["explanation"].lower()
    )
    assert result["template_used"] is not None
    assert result["used_fallback"] is False


@pytest.mark.asyncio
async def test_explain_hour_charge(db: AsyncSession, sample_simulation: Simulation):
    """Test explanation generation for battery charge hour."""
    service = ExplanationService(db)

    # Hour 2 should be charging
    result = await service.explain_hour(
        simulation_id=sample_simulation.id,
        hour=2,
        level="simple",
    )

    assert result["simulation_id"] == sample_simulation.id
    assert result["hour"] == 2
    assert "explanation" in result
    assert (
        "charged" in result["explanation"].lower()
        or "charge" in result["explanation"].lower()
    )
    assert result["template_used"] is not None


@pytest.mark.asyncio
async def test_explain_hour_detailed_includes_context(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test detailed explanation includes context."""
    service = ExplanationService(db)

    await service.explain_hour(
        simulation_id=sample_simulation.id,
        hour=18,
        level="simple",
    )

    detailed = await service.explain_hour(
        simulation_id=sample_simulation.id,
        hour=18,
        level="detailed",
    )

    # Detailed should include context
    assert detailed["level"] == "detailed"
    # Context is included when level is detailed
    assert detailed.get("context") is not None


@pytest.mark.asyncio
async def test_explain_hour_simulation_not_found(db: AsyncSession):
    """Test explanation fails gracefully for non-existent simulation."""
    service = ExplanationService(db)

    with pytest.raises(ValueError, match="Simulation 99999 not found"):
        await service.explain_hour(
            simulation_id=99999,
            hour=0,
            level="simple",
        )


@pytest.mark.asyncio
async def test_explain_hour_incomplete_simulation(db: AsyncSession, sample_user: User):
    """Test explanation fails for incomplete simulation."""
    # Create incomplete simulation
    env = Environment(
        name="Test Env",
        environment_type="BUILDING",
        country="NL",
        user_id=sample_user.id,
    )
    db.add(env)
    await db.flush()

    building = Building(
        environment_id=env.id,
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=100.0,
        name="Building",
    )
    db.add(building)
    await db.flush()

    scenario = Scenario(
        environment_id=env.id,
        name="Scenario",
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
    )
    db.add(scenario)
    await db.flush()

    strategy = Strategy(
        name="Strategy",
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
        status=SimulationStatus.RUNNING,  # Not completed
        algorithm_used="sac",
        horizon_hours=24,
    )
    db.add(simulation)
    await db.flush()
    await db.commit()

    service = ExplanationService(db)

    with pytest.raises(ValueError, match="not completed"):
        await service.explain_hour(
            simulation_id=simulation.id,
            hour=0,
            level="simple",
        )


@pytest.mark.asyncio
async def test_fallback_to_shap(db: AsyncSession, sample_simulation: Simulation):
    """Test fallback to SHAP when template generation fails."""
    # Create SHAP explanation
    await create_shap_explanation(
        db=db,
        simulation_id=sample_simulation.id,
        algorithm="sac",
        state_hash="test_hash",
        feature_importance={
            "price": 0.45,
            "soc": 0.30,
            "pv_kw": 0.15,
        },
        top_features=["price", "soc", "pv_kw"],
        computation_time_s=2.0,
        shap_method="KernelExplainer",
    )

    service = ExplanationService(db)

    # Test fallback by requesting hour out of range (will trigger fallback)
    result = await service._fallback_to_shap(
        simulation_id=sample_simulation.id,
        hour=18,
    )

    assert result["used_fallback"] is True
    assert result["simulation_id"] == sample_simulation.id
    assert "shap_top_features" in result
    assert result["shap_top_features"] == ["price", "soc", "pv_kw"]
    assert "importance" in result["explanation"].lower()


@pytest.mark.asyncio
async def test_fallback_no_shap_available(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test fallback when no SHAP explanation exists."""
    service = ExplanationService(db)

    result = await service._fallback_to_shap(
        simulation_id=sample_simulation.id,
        hour=18,
    )

    assert result["used_fallback"] is True
    assert "No detailed explanation available" in result["explanation"]
    assert result["template_used"] is None
