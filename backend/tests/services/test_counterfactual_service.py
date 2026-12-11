"""Integration tests for CounterfactualService with database operations.

Phase 2: Test full counterfactual service with DB reconstruction and storage.
"""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.models.simulation import Simulation
from app.repositories.explanation_repository import get_counterfactuals_by_simulation
from app.services.counterfactual_service import CounterfactualService


@pytest.fixture(autouse=True)
async def _setup_registry():
    """Ensure the algorithm registry is populated for all tests in this module."""
    from app.services.optimization.registry import registry

    registry.auto_discover()


@pytest.fixture
async def sample_simulation(db: AsyncSession) -> Simulation:
    """Create a sample completed simulation with dispatch and KPI data.

    Uses minimal DB objects to satisfy FK constraints.
    Uses unique email to avoid conflicts across test runs.
    """
    from app.core.security import hash_password
    from app.models.building import Building
    from app.models.enums import BuildingType
    from app.models.environment import Environment
    from app.models.scenario import Scenario
    from app.models.strategy import Strategy
    from app.models.user import User

    unique_id = uuid.uuid4().hex[:8]

    # Create unique user to avoid email constraint violations across tests
    user = User(
        email=f"test_{unique_id}@example.com",
        password_hash=hash_password("password123"),
        name="Test User",
    )
    db.add(user)
    await db.flush()

    # Create environment
    env = Environment(
        name="Test Environment",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    # Create building (required for BUILDING-scope strategy)
    building = Building(
        name="Test Building",
        building_type=BuildingType.OFFICE,
        floor_area_m2=100.0,
        num_floors=1,
        environment_id=env.id,
    )
    db.add(building)
    await db.flush()

    # Create scenario
    scenario = Scenario(
        name="Test Scenario",
        environment_id=env.id,
        strategy="SELF_CONSUMPTION",
    )
    db.add(scenario)
    await db.flush()

    # Create strategy (BUILDING scope requires building_id)
    strategy = Strategy(
        name="Test Strategy",
        scenario_id=scenario.id,
        scope="BUILDING",
        building_id=building.id,
        algorithm="RULE_BASED",
    )
    db.add(strategy)
    await db.flush()

    # Create simulation with complete data
    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="rule_based",
        horizon_hours=24,
        pv_factor=1.0,
        bess_factor=1.0,
        power_contract_kw=50.0,
        solve_time_s=0.5,
        # Dispatch data: HourlyDispatch rows, as simulation_runner persists them
        dispatch=[
            {
                "hour": h,
                "pv_kw": 1.0,
                "battery_charge_kw": 0.3,
                "battery_discharge_kw": 0.0,
                "grid_import_kw": 1.5,
                "grid_export_kw": 0.0,
                "battery_soc": 5.0,
            }
            for h in range(24)
        ],
        # KPIs
        kpis={
            "total_cost_eur": 7.20,  # 24h * 1.5kW * 0.20euro/kWh
            "grid_import_kwh": 36.0,
            "grid_export_kwh": 0.0,
            "self_consumption_pct": 100.0,
            "self_sufficiency_pct": 50.0,
            "peak_import_kw": 1.5,
        },
        # Forecast data (problem definition)
        forecast_data={
            "demand": [2.0] * 24,
            "pv": [1.0] * 24,
            "tariffs": {
                "import_prices": [0.20] * 24,
                "export_prices": [0.10] * 24,
            },
            "assets": [
                {
                    "asset_id": 1,
                    "asset_type": "BATTERY",
                    "capacity_kw": 5.0,
                    "capacity_kwh": 10.0,
                    "charge_efficiency": 0.95,
                    "discharge_efficiency": 0.95,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                }
            ],
        },
    )
    db.add(simulation)
    await db.commit()
    # Don't refresh after commit - return the simulation with its ID set
    # The caller can query it fresh if needed
    return simulation


@pytest.mark.asyncio
async def test_counterfactual_service_init(db: AsyncSession):
    """Test CounterfactualService initializes correctly."""
    service = CounterfactualService(db)
    assert service.db == db


@pytest.mark.asyncio
async def test_reconstruct_problem_inputs(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test reconstruction of ProblemInputs from simulation."""
    service = CounterfactualService(db)

    inputs = service._reconstruct_problem_inputs(sample_simulation)

    # Verify basic properties
    assert inputs.horizon_hours == 24
    assert len(inputs.demand_forecast) == 24
    assert len(inputs.pv_forecast_p50) == 24
    assert len(inputs.tariffs.import_prices) == 24
    assert len(inputs.tariffs.export_prices) == 24
    assert inputs.grid_limit_kw == 50.0

    # Verify demand/pv values
    assert all(d == 2.0 for d in inputs.demand_forecast)
    assert all(pv == 1.0 for pv in inputs.pv_forecast_p50)

    # Verify assets
    assert len(inputs.assets) == 1
    battery = inputs.assets[0]
    assert battery.asset_type == "BATTERY"
    assert battery.capacity_kwh == 10.0
    assert battery.capacity_kw == 5.0


@pytest.mark.asyncio
async def test_reconstruct_solution(db: AsyncSession, sample_simulation: Simulation):
    """Test reconstruction of Solution from simulation."""
    service = CounterfactualService(db)

    solution = service._reconstruct_solution(sample_simulation)

    # Verify solution properties
    assert solution.algorithm == "rule_based"
    assert solution.status == "optimal"
    assert len(solution.dispatch) == 24
    assert solution.solve_time_s == 0.5

    # Verify KPIs
    assert solution.kpis.total_cost_eur == 7.20
    assert solution.kpis.grid_import_kwh == 36.0
    assert solution.kpis.grid_export_kwh == 0.0
    assert solution.kpis.peak_import_kw == 1.5

    # Verify dispatch structure
    for h, dispatch in enumerate(solution.dispatch):
        assert dispatch.hour == h
        assert dispatch.grid_import_kw == 1.5
        assert dispatch.battery_soc == 5.0


@pytest.mark.asyncio
async def test_generate_battery_capacity_counterfactual(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test battery capacity counterfactual generation with DB integration."""
    service = CounterfactualService(db)

    # Generate counterfactual for 15 kWh battery (up from 10 kWh)
    result = await service.generate_counterfactual(
        simulation_id=sample_simulation.id,
        parameter="battery_capacity",
        value=15.0,
    )

    # Verify result structure
    assert result["simulation_id"] == sample_simulation.id
    assert result["parameter"] == "battery_capacity"
    assert result["base_value"] == 10.0
    assert result["counterfactual_value"] == 15.0

    # Verify deltas exist
    assert "cost_eur" in result["deltas"]
    assert "cost_pct" in result["deltas"]

    # Verify counterfactual was stored in database
    counterfactuals = await get_counterfactuals_by_simulation(db, sample_simulation.id)
    assert len(counterfactuals) == 1
    assert counterfactuals[0].simulation_id == sample_simulation.id
    assert counterfactuals[0].original_params == {"battery_capacity": 10.0}
    assert counterfactuals[0].counterfactual_params == {"battery_capacity": 15.0}


@pytest.mark.asyncio
async def test_generate_pv_capacity_counterfactual(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test PV capacity counterfactual generation."""
    service = CounterfactualService(db)

    # Generate counterfactual for 1.5x PV capacity
    result = await service.generate_counterfactual(
        simulation_id=sample_simulation.id,
        parameter="pv_capacity",
        value=1.5,
    )

    # Verify result - counterfactual_value is total PV kWh (24h * 1.0kW * 1.5 = 36 kWh)
    assert result["parameter"] == "pv_capacity"
    assert result["counterfactual_value"] == 36.0  # 24 hours * 1.5 kWh/hour
    assert "deltas" in result

    # Verify stored in DB
    counterfactuals = await get_counterfactuals_by_simulation(db, sample_simulation.id)
    assert len(counterfactuals) == 1


@pytest.mark.asyncio
async def test_generate_price_threshold_counterfactual(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test price threshold counterfactual generation."""
    service = CounterfactualService(db)

    # Generate counterfactual for 1.2x higher prices
    result = await service.generate_counterfactual(
        simulation_id=sample_simulation.id,
        parameter="price_threshold",
        value=1.2,
    )

    # Verify result
    assert result["parameter"] == "price_threshold"
    assert result["counterfactual_value"] == 1.2

    # Cost should increase with higher prices
    assert "cost_eur" in result["deltas"]


@pytest.mark.asyncio
async def test_generate_ev_charging_shift_counterfactual(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test EV charging shift counterfactual generation."""
    service = CounterfactualService(db)

    # EV profile: 2kW charging at hours 18-19 (reasonable for test data)
    ev_profile = [0.0] * 18 + [2.0, 2.0] + [0.0] * 4

    # Generate counterfactual shifting EV by 3 hours
    result = await service.generate_counterfactual(
        simulation_id=sample_simulation.id,
        parameter="ev_charging_shift",
        value=3.0,
        ev_load_profile=ev_profile,
    )

    # Verify result
    assert result["parameter"] == "ev_charging_shift"
    assert result["counterfactual_value"] == 3.0


@pytest.mark.asyncio
async def test_generate_counterfactual_simulation_not_found(db: AsyncSession):
    """Test error handling for non-existent simulation."""
    service = CounterfactualService(db)

    with pytest.raises(ValueError, match="not found"):
        await service.generate_counterfactual(
            simulation_id=99999,
            parameter="battery_capacity",
            value=15.0,
        )


@pytest.mark.asyncio
async def test_generate_counterfactual_simulation_not_completed(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test error handling for incomplete simulation."""
    # Mark simulation as pending
    sample_simulation.status = SimulationStatus.PENDING
    await db.commit()

    service = CounterfactualService(db)

    with pytest.raises(ValueError, match="not completed"):
        await service.generate_counterfactual(
            simulation_id=sample_simulation.id,
            parameter="battery_capacity",
            value=15.0,
        )


@pytest.mark.asyncio
async def test_generate_counterfactual_unknown_parameter(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test error handling for unknown parameter."""
    service = CounterfactualService(db)

    with pytest.raises(ValueError, match="Unknown parameter"):
        await service.generate_counterfactual(
            simulation_id=sample_simulation.id,
            parameter="unknown_param",
            value=999.0,
        )


@pytest.mark.asyncio
async def test_generate_counterfactual_ev_shift_without_profile(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test error handling for EV shift without profile."""
    service = CounterfactualService(db)

    with pytest.raises(ValueError, match="ev_load_profile required"):
        await service.generate_counterfactual(
            simulation_id=sample_simulation.id,
            parameter="ev_charging_shift",
            value=3.0,
            ev_load_profile=None,
        )


@pytest.mark.asyncio
async def test_list_counterfactuals_empty(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test listing counterfactuals when none exist."""
    service = CounterfactualService(db)

    counterfactuals = await service.list_counterfactuals(sample_simulation.id)

    assert counterfactuals == []


@pytest.mark.asyncio
async def test_list_counterfactuals_after_generation(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test listing counterfactuals after generating multiple."""
    service = CounterfactualService(db)

    # Generate two counterfactuals
    await service.generate_counterfactual(
        simulation_id=sample_simulation.id,
        parameter="battery_capacity",
        value=15.0,
    )

    await service.generate_counterfactual(
        simulation_id=sample_simulation.id,
        parameter="pv_capacity",
        value=1.5,
    )

    # List counterfactuals
    counterfactuals = await service.list_counterfactuals(sample_simulation.id)

    assert len(counterfactuals) == 2
    # Should be in reverse chronological order (most recent first)
    # The PV counterfactual_params stores the actual counterfactual value,
    # not the scale factor
    assert "pv_capacity" in counterfactuals[0].counterfactual_params
    assert counterfactuals[0].counterfactual_params["pv_capacity"] > 0
    assert counterfactuals[1].counterfactual_params == {"battery_capacity": 15.0}


@pytest.mark.asyncio
async def test_counterfactual_respects_constraints(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test counterfactual generation respects physical constraints."""
    service = CounterfactualService(db)

    # Generate counterfactual with larger battery
    result = await service.generate_counterfactual(
        simulation_id=sample_simulation.id,
        parameter="battery_capacity",
        value=20.0,
    )

    # Verify metadata shows power was scaled proportionally
    assert "metadata" in result
    assert result["metadata"].get("power_scaled")
    assert result["metadata"].get("capacity_ratio") == 2.0  # 20/10


@pytest.mark.asyncio
async def test_multiple_counterfactuals_different_parameters(
    db: AsyncSession, sample_simulation: Simulation
):
    """Test generating counterfactuals for different parameters."""
    service = CounterfactualService(db)

    # Generate multiple counterfactuals
    params_to_test = [
        ("battery_capacity", 12.0),
        ("battery_capacity", 15.0),
        ("pv_capacity", 1.2),
        ("price_threshold", 1.1),
    ]

    for parameter, value in params_to_test:
        await service.generate_counterfactual(
            simulation_id=sample_simulation.id,
            parameter=parameter,
            value=value,
        )

    # Verify all stored
    counterfactuals = await get_counterfactuals_by_simulation(db, sample_simulation.id)
    assert len(counterfactuals) == 4
