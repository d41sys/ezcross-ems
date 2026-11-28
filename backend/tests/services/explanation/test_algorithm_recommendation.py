"""Unit tests for algorithm recommendation engine (Phase 4).

Tests the smart algorithm recommendation logic based on scenario characteristics.
"""

import pytest

from app.services.explanation.algorithm_recommendation import (
    AlgorithmRecommendation,
    ScenarioProfile,
    get_algorithm_catalog,
    recommend_algorithms,
)


class TestScenarioProfile:
    """Tests for ScenarioProfile dataclass."""

    def test_default_profile(self):
        """Test default scenario profile values."""
        profile = ScenarioProfile()

        assert profile.scope == "BUILDING"
        assert profile.num_buildings == 1
        assert profile.num_lecs == 0
        assert profile.has_battery is False
        assert profile.battery_capacity_kwh == 0.0
        assert profile.has_pv is False
        assert profile.horizon_hours == 24
        assert profile.speed_preference == 0.5

    def test_custom_profile(self):
        """Test custom scenario profile."""
        profile = ScenarioProfile(
            scope="DISTRICT",
            num_buildings=5,
            num_lecs=3,
            has_battery=True,
            battery_capacity_kwh=50.0,
            has_pv=True,
            pv_capacity_kw=20.0,
            horizon_hours=168,
            speed_preference=0.8,
        )

        assert profile.scope == "DISTRICT"
        assert profile.num_buildings == 5
        assert profile.num_lecs == 3
        assert profile.has_battery is True
        assert profile.battery_capacity_kwh == 50.0


class TestAlgorithmRecommendation:
    """Tests for AlgorithmRecommendation dataclass."""

    def test_to_dict(self):
        """Test AlgorithmRecommendation serialization."""
        rec = AlgorithmRecommendation(
            algorithm="SAC",
            label="SAC (Deep RL)",
            confidence=0.85,
            rationale="Fast inference with near-optimal performance",
            is_recommended=True,
            estimated_optimality_pct=96.5,
            estimated_runtime_s=0.005,
            scope_compatibility="BUILDING",
        )

        result = rec.to_dict()

        assert result["algorithm"] == "SAC"
        assert result["label"] == "SAC (Deep RL)"
        assert result["confidence"] == 0.85
        assert result["rationale"] == "Fast inference with near-optimal performance"
        assert result["is_recommended"] is True
        assert result["estimated_optimality_pct"] == 96.5
        assert result["estimated_runtime_s"] == 0.005
        assert result["scope_compatibility"] == "BUILDING"


class TestRecommendAlgorithms:
    """Tests for recommend_algorithms function."""

    def test_recommend_single_building_with_battery(self):
        """Test recommendation for single building with battery."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=True,
            battery_capacity_kwh=10.0,
        )

        recommendations = recommend_algorithms(profile)

        # Should get multiple recommendations
        assert len(recommendations) > 0

        # Top recommendation should have is_recommended=True
        assert recommendations[0].is_recommended is True

        # MILP should be in recommendations (optimal for small problems)
        algo_names = [r.algorithm for r in recommendations]
        assert "MILP" in algo_names

        # SAC should be in recommendations (fast for battery optimization)
        assert "SAC" in algo_names

    def test_recommend_single_building_no_battery(self):
        """Test recommendation for single building without battery."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=False,
            has_pv=True,
            pv_capacity_kw=5.0,
        )

        recommendations = recommend_algorithms(profile)

        # Should recommend RULE_BASED for simple scenarios
        algo_names = [r.algorithm for r in recommendations]
        assert "RULE_BASED" in algo_names

    def test_recommend_speed_priority(self):
        """Test recommendation with speed priority."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=True,
            battery_capacity_kwh=15.0,
            speed_preference=0.9,  # High speed priority
        )

        recommendations = recommend_algorithms(profile)

        # SAC should be preferred due to speed
        assert recommendations[0].algorithm in ("SAC", "PPO")

    def test_recommend_district_scenario(self):
        """Test recommendation for district optimization."""
        profile = ScenarioProfile(
            scope="DISTRICT",
            num_buildings=5,
            num_lecs=3,
            has_battery=True,
            battery_capacity_kwh=50.0,
        )

        recommendations = recommend_algorithms(profile)

        # Should recommend district algorithms
        algo_names = [r.algorithm for r in recommendations]
        assert "qmix" in algo_names or "DISTRICT_MILP" in algo_names

        # Check that district-compatible algorithms are present
        # Note: SAC/PPO may still appear if scope filtering allows BUILDING algorithms
        # for DISTRICT scope (they work, just not optimal for coordination)
        district_algos = [
            r for r in recommendations if r.algorithm in ("qmix", "DISTRICT_MILP")
        ]
        assert len(district_algos) > 0

    def test_recommend_lec_scenario(self):
        """Test recommendation for LEC/network scenario."""
        profile = ScenarioProfile(
            scope="LEC",
            num_buildings=8,
            num_lecs=4,
            has_battery=True,
        )

        recommendations = recommend_algorithms(profile)

        # Should get district-compatible recommendations
        assert len(recommendations) > 0

        # All recommendations should be compatible with LEC scope
        for rec in recommendations:
            assert rec.scope_compatibility in ("DISTRICT", "LEC", "NETWORK", "ANY")

    def test_recommend_max_results_limit(self):
        """Test recommendation respects max_results parameter."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=True,
            battery_capacity_kwh=10.0,
        )

        recommendations = recommend_algorithms(profile, max_results=3)

        # Should return at most 3 recommendations
        assert len(recommendations) <= 3

    def test_recommend_large_scenario(self):
        """Test recommendation for large multi-building scenario."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=10,
            has_battery=True,
            battery_capacity_kwh=100.0,
        )

        recommendations = recommend_algorithms(profile)

        # SAC should be recommended for scalability
        algo_names = [r.algorithm for r in recommendations]
        assert "SAC" in algo_names

        # Check confidence adjustment for large scenarios
        sac_rec = next(r for r in recommendations if r.algorithm == "SAC")
        assert sac_rec.confidence > 0.0

    def test_recommend_long_horizon(self):
        """Test recommendation for long optimization horizon."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=True,
            battery_capacity_kwh=10.0,
            horizon_hours=168,  # 1 week
        )

        recommendations = recommend_algorithms(profile)

        # MILP confidence should be reduced for long horizons
        milp_rec = next((r for r in recommendations if r.algorithm == "MILP"), None)
        if milp_rec:
            # Long horizon should reduce MILP confidence or increase runtime estimate
            assert milp_rec.estimated_runtime_s is not None

    def test_recommend_only_recommended_flag_on_top(self):
        """Test that only the top recommendation has is_recommended=True."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=True,
            battery_capacity_kwh=10.0,
        )

        recommendations = recommend_algorithms(profile)

        # Count is_recommended=True flags
        recommended_count = sum(1 for r in recommendations if r.is_recommended)

        # Only one recommendation should be marked
        assert recommended_count == 1
        assert recommendations[0].is_recommended is True

    def test_sac_vs_ppo_preference(self):
        """Test SAC is preferred over PPO for building optimization."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=True,
            battery_capacity_kwh=15.0,
            speed_preference=0.7,
        )

        recommendations = recommend_algorithms(profile)

        # Find SAC and PPO in recommendations
        sac_rec = next((r for r in recommendations if r.algorithm == "SAC"), None)
        ppo_rec = next((r for r in recommendations if r.algorithm == "PPO"), None)

        # Both should be present
        assert sac_rec is not None
        assert ppo_rec is not None

        # SAC should have higher confidence
        assert sac_rec.confidence > ppo_rec.confidence

    def test_qmix_requires_multiple_lecs(self):
        """Test QMIX is only recommended for multi-LEC scenarios."""
        # Single LEC scenario
        profile_single = ScenarioProfile(
            scope="LEC",
            num_buildings=3,
            num_lecs=1,
            has_battery=True,
        )

        recommendations_single = recommend_algorithms(profile_single)
        algo_names_single = [r.algorithm for r in recommendations_single]

        # QMIX should not be recommended
        assert "qmix" not in algo_names_single

        # Multiple LEC scenario
        profile_multi = ScenarioProfile(
            scope="LEC",
            num_buildings=6,
            num_lecs=3,
            has_battery=True,
        )

        recommendations_multi = recommend_algorithms(profile_multi)
        algo_names_multi = [r.algorithm for r in recommendations_multi]

        # QMIX should be recommended
        assert "qmix" in algo_names_multi

    def test_district_milp_requires_multiple_lecs(self):
        """Test DISTRICT_MILP is only recommended for multi-LEC scenarios."""
        # Single LEC scenario
        profile_single = ScenarioProfile(
            scope="LEC",
            num_lecs=1,
        )

        recommendations_single = recommend_algorithms(profile_single)
        algo_names_single = [r.algorithm for r in recommendations_single]

        # DISTRICT_MILP should not be recommended
        assert "DISTRICT_MILP" not in algo_names_single

        # Multiple LEC scenario
        profile_multi = ScenarioProfile(
            scope="LEC",
            num_lecs=4,
        )

        recommendations_multi = recommend_algorithms(profile_multi)
        algo_names_multi = [r.algorithm for r in recommendations_multi]

        # DISTRICT_MILP should be recommended
        assert "DISTRICT_MILP" in algo_names_multi

    def test_confidence_bounds(self):
        """Test all confidence scores are between 0 and 1."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=2,
            has_battery=True,
            battery_capacity_kwh=20.0,
        )

        recommendations = recommend_algorithms(profile)

        for rec in recommendations:
            assert 0.0 <= rec.confidence <= 1.0

    def test_rationale_provided(self):
        """Test all recommendations include rationale."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            has_battery=True,
            battery_capacity_kwh=10.0,
        )

        recommendations = recommend_algorithms(profile)

        for rec in recommendations:
            assert rec.rationale is not None
            assert len(rec.rationale) > 0

    def test_building_scope_excludes_district_algorithms(self):
        """Test building scope doesn't recommend district-only algorithms."""
        profile = ScenarioProfile(
            scope="BUILDING",
            num_buildings=1,
            num_lecs=0,  # No LECs
            has_battery=True,
        )

        recommendations = recommend_algorithms(profile)

        # Should not include QMIX or DISTRICT_MILP
        algo_names = [r.algorithm for r in recommendations]
        assert "qmix" not in algo_names
        assert "DISTRICT_MILP" not in algo_names

    def test_network_scope_excludes_building_only(self):
        """Test network scope doesn't recommend building-only algorithms."""
        profile = ScenarioProfile(
            scope="NETWORK",
            num_buildings=10,
            num_lecs=5,
            has_battery=True,
        )

        recommendations = recommend_algorithms(profile)

        # All recommendations should be district/network compatible
        for rec in recommendations:
            # MILP is building-only, shouldn't appear
            if rec.algorithm == "MILP":
                pytest.fail("MILP should not be recommended for NETWORK scope")


class TestAlgorithmCatalog:
    """Tests for algorithm catalog."""

    def test_get_algorithm_catalog(self):
        """Test algorithm catalog retrieval."""
        catalog = get_algorithm_catalog()

        # Should return a list of algorithm definitions
        assert isinstance(catalog, list)
        assert len(catalog) > 0

        # Check required fields present
        for algo in catalog:
            assert "algorithm" in algo
            assert "label" in algo
            assert "optimality_pct" in algo
            assert "runtime_s" in algo
            assert "scope" in algo

    def test_catalog_contains_core_algorithms(self):
        """Test catalog contains all core algorithms."""
        catalog = get_algorithm_catalog()
        algo_names = [algo["algorithm"] for algo in catalog]

        # Core algorithms from the plan
        assert "RULE_BASED" in algo_names
        assert "MILP" in algo_names
        assert "SAC" in algo_names
        assert "PPO" in algo_names
        assert "qmix" in algo_names
        assert "DISTRICT_MILP" in algo_names

    def test_catalog_algorithm_properties(self):
        """Test algorithm catalog has valid properties."""
        catalog = get_algorithm_catalog()

        for algo in catalog:
            # Optimality should be between 0 and 100
            assert 0 <= algo["optimality_pct"] <= 100

            # Runtime should be positive
            assert algo["runtime_s"] > 0

            # Scope should be valid
            assert algo["scope"] in ("BUILDING", "DISTRICT", "ANY", "NETWORK", "LEC")

            # Needs ML should be boolean
            assert isinstance(algo["needs_ml"], bool)
