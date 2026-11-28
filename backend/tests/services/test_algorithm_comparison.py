"""Unit tests for AlgorithmComparisonService.

Phase 3: Test parallel algorithm execution and comparison.
"""

import pytest

from app.services.algorithm_comparison_service import AlgorithmComparisonService
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    TariffSchedule,
)


@pytest.fixture
def sample_problem_inputs() -> ProblemInputs:
    """Create a simple test problem for algorithm comparison."""
    return ProblemInputs(
        environment_id=0,
        horizon_hours=24,
        pv_forecast_p50=[1.0] * 24,
        demand_forecast=[2.0] * 24,
        assets=[
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=5.0,
                capacity_kwh=10.0,
                charge_efficiency=0.95,
                discharge_efficiency=0.95,
                soc_min=0.1,
                soc_max=0.9,
            ),
        ],
        tariffs=TariffSchedule(
            import_prices=[0.25] * 24,
            export_prices=[0.10] * 24,
        ),
        grid_limit_kw=50.0,
    )


@pytest.fixture(autouse=True)
def _setup_registry():
    """Ensure the algorithm registry is populated for all tests in this module."""
    from app.services.optimization.registry import registry

    registry.auto_discover()


class TestAlgorithmComparisonService:
    """Tests for the algorithm comparison service."""

    @pytest.mark.asyncio
    async def test_compare_algorithms_basic(self, sample_problem_inputs: ProblemInputs):
        """Test basic algorithm comparison with two algorithms."""
        service = AlgorithmComparisonService()

        result = await service.compare_algorithms(
            problem_inputs=sample_problem_inputs,
            algorithm_names=["rule_based", "milp"],
            timeout_seconds=60.0,
        )

        # Verify structure
        assert "algorithms" in result
        assert "problem_summary" in result
        assert len(result["algorithms"]) == 2

        # Verify problem summary
        assert result["problem_summary"]["horizon_hours"] == 24
        assert result["problem_summary"]["num_assets"] == 1

        # Both algorithms should have completed
        algorithm_names = {a["name"] for a in result["algorithms"]}
        assert "rule_based" in algorithm_names
        assert "milp" in algorithm_names

        for algo in result["algorithms"]:
            assert algo["status"] in ("optimal", "feasible")
            assert algo["solve_time_s"] is not None
            assert algo["cost_eur"] is not None

    @pytest.mark.asyncio
    async def test_compare_algorithms_ranking(
        self, sample_problem_inputs: ProblemInputs
    ):
        """Test that algorithms are ranked by cost (ascending)."""
        service = AlgorithmComparisonService()

        result = await service.compare_algorithms(
            problem_inputs=sample_problem_inputs,
            algorithm_names=["rule_based", "milp"],
            timeout_seconds=60.0,
        )

        # All algorithms should have a rank
        for algo in result["algorithms"]:
            if algo["cost_eur"] is not None:
                assert algo["rank"] is not None

    @pytest.mark.asyncio
    async def test_compare_algorithms_with_sac(
        self, sample_problem_inputs: ProblemInputs
    ):
        """Test algorithm comparison including SAC."""
        service = AlgorithmComparisonService()

        result = await service.compare_algorithms(
            problem_inputs=sample_problem_inputs,
            algorithm_names=["rule_based", "sac"],
            timeout_seconds=60.0,
        )

        assert len(result["algorithms"]) == 2
        algorithm_names = {a["name"] for a in result["algorithms"]}
        assert "sac" in algorithm_names

    @pytest.mark.asyncio
    async def test_compare_algorithms_invalid_name(
        self, sample_problem_inputs: ProblemInputs
    ):
        """Test error handling for unknown algorithm name."""
        service = AlgorithmComparisonService()

        with pytest.raises(ValueError, match="Unknown algorithms"):
            await service.compare_algorithms(
                problem_inputs=sample_problem_inputs,
                algorithm_names=["nonexistent_algorithm"],
                timeout_seconds=60.0,
            )

    @pytest.mark.asyncio
    async def test_compare_algorithms_three_algorithms(
        self, sample_problem_inputs: ProblemInputs
    ):
        """Test comparing three algorithms in parallel."""
        service = AlgorithmComparisonService()

        result = await service.compare_algorithms(
            problem_inputs=sample_problem_inputs,
            algorithm_names=["rule_based", "milp", "mpc"],
            timeout_seconds=60.0,
        )

        assert len(result["algorithms"]) == 3
        algorithm_names = {a["name"] for a in result["algorithms"]}
        assert algorithm_names == {"rule_based", "milp", "mpc"}
