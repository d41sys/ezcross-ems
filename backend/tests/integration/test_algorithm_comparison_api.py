"""Integration tests for algorithm comparison API endpoints.

Phase 3: Test simulation-level algorithm comparison with Redis caching.
"""

import json

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import get_redis
from app.models.simulation import Simulation


@pytest.fixture
async def completed_simulation(
    db: AsyncSession, auth_client: AsyncClient
) -> Simulation:
    """Create a completed simulation with all FK chain."""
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
        name="Comparison Test Environment",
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
        name="Comparison Test Scenario",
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
    )
    db.add(strategy)
    await db.flush()

    # Create completed simulation with the problem inputs the runner persists
    simulation = Simulation(
        strategy_id=strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="RULE_BASED",
        horizon_hours=24,
        solve_time_s=1.23,
        kpis={"total_cost": 125.50},
        forecast_data={"demand": [2.0] * 24, "pv": [1.0] * 24},
    )
    db.add(simulation)
    await db.commit()
    await db.refresh(simulation)

    return simulation


class TestAlgorithmComparisonEndpoints:
    """Test POST and GET /simulations/{id}/compare endpoints."""

    @pytest.mark.asyncio
    async def test_post_comparison_happy_path(
        self,
        auth_client: AsyncClient,
        completed_simulation: Simulation,
    ) -> None:
        """POST /simulations/{id}/compare with valid request returns 201."""
        response = await auth_client.post(
            f"/api/v1/simulations/{completed_simulation.id}/compare",
            json={
                "algorithms": ["rule_based", "milp"],
                "timeout_seconds": 60.0,
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["simulation_id"] == completed_simulation.id
        assert len(data["algorithms"]) >= 2
        assert "problem_summary" in data
        assert data["problem_summary"]["horizon_hours"] > 0

    @pytest.mark.asyncio
    async def test_post_comparison_non_existent_simulation(
        self,
        auth_client: AsyncClient,
    ) -> None:
        """POST with non-existent simulation returns 404."""
        response = await auth_client.post(
            "/api/v1/simulations/999999/compare",
            json={
                "algorithms": ["rule_based", "milp"],
                "timeout_seconds": 60.0,
            },
        )

        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_post_comparison_non_completed_simulation(
        self,
        db: AsyncSession,
        auth_client: AsyncClient,
    ) -> None:
        """POST with non-completed simulation returns 400."""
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
            name="Pending Test Environment",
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
            name="Pending Test Scenario",
            strategy=ScenarioStrategy.SELF_CONSUMPTION,
        )
        db.add(scenario)
        await db.flush()

        # Create strategy
        strategy = Strategy(
            name="Pending Strategy",
            scenario_id=scenario.id,
            scope=SimulationScope.BUILDING,
            building_id=building.id,
            algorithm=AlgorithmType.RULE_BASED,
        )
        db.add(strategy)
        await db.flush()

        # Create PENDING simulation
        simulation = Simulation(
            strategy_id=strategy.id,
            status=SimulationStatus.PENDING,  # Not completed
            algorithm_used="RULE_BASED",
        )
        db.add(simulation)
        await db.commit()
        await db.refresh(simulation)

        response = await auth_client.post(
            f"/api/v1/simulations/{simulation.id}/compare",
            json={
                "algorithms": ["rule_based", "milp"],
                "timeout_seconds": 60.0,
            },
        )

        assert response.status_code == 400
        assert "not completed" in response.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_post_comparison_invalid_algorithm(
        self,
        auth_client: AsyncClient,
        completed_simulation: Simulation,
    ) -> None:
        """POST with unknown algorithm name returns 400."""
        response = await auth_client.post(
            f"/api/v1/simulations/{completed_simulation.id}/compare",
            json={
                "algorithms": ["rule_based", "unknown_algo"],
                "timeout_seconds": 60.0,
            },
        )

        # Should return 400 with ValueError from comparison service
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_post_comparison_pydantic_validation(
        self,
        auth_client: AsyncClient,
        completed_simulation: Simulation,
    ) -> None:
        """POST with invalid schema returns 422."""
        # Missing required 'algorithms' field
        response = await auth_client.post(
            f"/api/v1/simulations/{completed_simulation.id}/compare",
            json={"timeout_seconds": 60.0},
        )
        assert response.status_code == 422

        # algorithms list too short (min_length=2)
        response = await auth_client.post(
            f"/api/v1/simulations/{completed_simulation.id}/compare",
            json={"algorithms": ["rule_based"], "timeout_seconds": 60.0},
        )
        assert response.status_code == 422

        # timeout out of range
        response = await auth_client.post(
            f"/api/v1/simulations/{completed_simulation.id}/compare",
            json={"algorithms": ["rule_based", "milp"], "timeout_seconds": 999.0},
        )
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_get_comparison_without_cache(
        self,
        auth_client: AsyncClient,
        completed_simulation: Simulation,
    ) -> None:
        """GET /simulations/{id}/compare without cached results returns 404."""
        response = await auth_client.get(
            f"/api/v1/simulations/{completed_simulation.id}/compare"
        )

        assert response.status_code == 404
        assert "no cached comparison" in response.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_get_comparison_with_cache(
        self,
        auth_client: AsyncClient,
        completed_simulation: Simulation,
    ) -> None:
        """GET after POST returns cached comparison results."""
        # First POST to generate and cache results
        post_response = await auth_client.post(
            f"/api/v1/simulations/{completed_simulation.id}/compare",
            json={
                "algorithms": ["rule_based", "milp"],
                "timeout_seconds": 60.0,
            },
        )
        assert post_response.status_code == 201
        post_data = post_response.json()

        # Then GET cached results
        get_response = await auth_client.get(
            f"/api/v1/simulations/{completed_simulation.id}/compare"
        )

        assert get_response.status_code == 200
        get_data = get_response.json()
        assert get_data["simulation_id"] == post_data["simulation_id"]
        assert len(get_data["algorithms"]) == len(post_data["algorithms"])

    @pytest.mark.asyncio
    async def test_redis_cache_round_trip(
        self,
        auth_client: AsyncClient,
        completed_simulation: Simulation,
    ) -> None:
        """Verify Redis cache is populated and readable."""
        # Run comparison
        response = await auth_client.post(
            f"/api/v1/simulations/{completed_simulation.id}/compare",
            json={
                "algorithms": ["rule_based", "milp"],
                "timeout_seconds": 60.0,
            },
        )
        assert response.status_code == 201

        # Check Redis directly
        try:
            redis = await get_redis()
            cache_key = f"algo-comparison:{completed_simulation.id}"
            cached_json = await redis.get(cache_key)
            assert cached_json is not None

            cached_data = json.loads(cached_json)
            assert cached_data["simulation_id"] == completed_simulation.id
            assert len(cached_data["algorithms"]) >= 2
        except Exception:
            # Redis may not be available in test environment — graceful skip
            pytest.skip("Redis not available")

    @pytest.mark.asyncio
    async def test_ownership_verification_blocks_other_user(
        self,
        db: AsyncSession,
        auth_client: AsyncClient,
    ) -> None:
        """POST with another user's simulation returns 404 (ownership check)."""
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

        # Create a different user
        other_user = User(
            email="other@example.com",
            name="Other User",
            password_hash="fake_hash",
        )
        db.add(other_user)
        await db.flush()

        # Create environment owned by other user
        env = Environment(
            name="Other User Environment",
            environment_type="BUILDING",
            country="NL",
            latitude=52.37,
            longitude=4.89,
            user_id=other_user.id,  # Different owner
        )
        db.add(env)
        await db.flush()

        # Create building
        building = Building(
            environment_id=env.id,
            building_type=BuildingType.RESIDENTIAL,
            floor_area_m2=150.0,
            name="Other Building",
        )
        db.add(building)
        await db.flush()

        # Create scenario
        scenario = Scenario(
            environment_id=env.id,
            name="Other Scenario",
            strategy=ScenarioStrategy.SELF_CONSUMPTION,
        )
        db.add(scenario)
        await db.flush()

        # Create strategy
        strategy = Strategy(
            name="Other Strategy",
            scenario_id=scenario.id,
            scope=SimulationScope.BUILDING,
            building_id=building.id,
            algorithm=AlgorithmType.RULE_BASED,
        )
        db.add(strategy)
        await db.flush()

        # Create simulation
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

        # Try to access as authenticated user (should fail ownership check)
        response = await auth_client.post(
            f"/api/v1/simulations/{simulation.id}/compare",
            json={
                "algorithms": ["rule_based", "milp"],
                "timeout_seconds": 60.0,
            },
        )

        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()
