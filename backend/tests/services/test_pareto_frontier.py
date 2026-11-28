"""Tests for Pareto frontier computation.

Phase 6: Multi-objective optimization with dominated/non-dominated classification.
"""

from __future__ import annotations

import pytest

from app.services.optimization.pareto_frontier import (
    _dominates,
    compute_pareto_frontier,
    get_trade_off_recommendations,
)


class TestDominates:
    """Test dominance relationship between points."""

    def test_clear_dominance_minimization(self) -> None:
        """Point with lower values in all objectives dominates (minimization)."""
        point_a = {"cost": 100.0, "runtime": 5.0}
        point_b = {"cost": 120.0, "runtime": 7.0}
        is_max = {"cost": False, "runtime": False}
        objectives = ["cost", "runtime"]

        assert _dominates(point_a, point_b, is_max, objectives) is True
        assert _dominates(point_b, point_a, is_max, objectives) is False

    def test_clear_dominance_maximization(self) -> None:
        """Point with higher values in all objectives dominates (maximization)."""
        point_a = {"accuracy": 0.95, "coverage": 0.90}
        point_b = {"accuracy": 0.85, "coverage": 0.80}
        is_max = {"accuracy": True, "coverage": True}
        objectives = ["accuracy", "coverage"]

        assert _dominates(point_a, point_b, is_max, objectives) is True
        assert _dominates(point_b, point_a, is_max, objectives) is False

    def test_no_dominance_trade_off(self) -> None:
        """No dominance when one is better in one objective, worse in another."""
        point_a = {"cost": 100.0, "runtime": 10.0}
        point_b = {"cost": 120.0, "runtime": 5.0}
        is_max = {"cost": False, "runtime": False}
        objectives = ["cost", "runtime"]

        assert _dominates(point_a, point_b, is_max, objectives) is False
        assert _dominates(point_b, point_a, is_max, objectives) is False

    def test_equal_values_no_dominance(self) -> None:
        """Equal values in all objectives means no dominance."""
        point_a = {"cost": 100.0, "runtime": 5.0}
        point_b = {"cost": 100.0, "runtime": 5.0}
        is_max = {"cost": False, "runtime": False}
        objectives = ["cost", "runtime"]

        assert _dominates(point_a, point_b, is_max, objectives) is False
        assert _dominates(point_b, point_a, is_max, objectives) is False

    def test_mixed_optimization_directions(self) -> None:
        """Handles mixed maximization/minimization objectives correctly."""
        point_a = {"cost": 100.0, "quality": 0.95}
        point_b = {"cost": 120.0, "quality": 0.85}
        is_max = {"cost": False, "quality": True}
        objectives = ["cost", "quality"]

        # A has lower cost (better) AND higher quality (better) → dominates
        assert _dominates(point_a, point_b, is_max, objectives) is True
        assert _dominates(point_b, point_a, is_max, objectives) is False


class TestComputeParetoFrontier:
    """Test Pareto frontier computation."""

    def test_two_algorithms_clear_dominance(self) -> None:
        """One algorithm clearly dominates another."""
        results = [
            {
                "algorithm": "fast",
                "objectives": {"cost_eur": 100.0, "solve_time_s": 5.0},
                "metadata": {},
            },
            {
                "algorithm": "slow",
                "objectives": {"cost_eur": 120.0, "solve_time_s": 10.0},
                "metadata": {},
            },
        ]

        frontier = compute_pareto_frontier(results)

        assert len(frontier.non_dominated) == 1
        assert frontier.non_dominated[0].algorithm == "fast"
        assert len(frontier.dominated) == 1
        assert frontier.dominated[0].algorithm == "slow"

    def test_three_algorithms_two_non_dominated(self) -> None:
        """Two algorithms on frontier, one dominated."""
        results = [
            {
                "algorithm": "cheap",
                "objectives": {"cost_eur": 80.0, "solve_time_s": 15.0},
                "metadata": {},
            },
            {
                "algorithm": "fast",
                "objectives": {"cost_eur": 110.0, "solve_time_s": 3.0},
                "metadata": {},
            },
            {
                "algorithm": "bad",
                "objectives": {"cost_eur": 120.0, "solve_time_s": 20.0},
                "metadata": {},
            },
        ]

        frontier = compute_pareto_frontier(results)

        assert len(frontier.non_dominated) == 2
        non_dom_names = {p.algorithm for p in frontier.non_dominated}
        assert non_dom_names == {"cheap", "fast"}
        assert len(frontier.dominated) == 1
        assert frontier.dominated[0].algorithm == "bad"

    def test_all_non_dominated(self) -> None:
        """All algorithms are non-dominated (no clear winner)."""
        results = [
            {
                "algorithm": "cheap",
                "objectives": {"cost_eur": 80.0, "solve_time_s": 15.0},
                "metadata": {},
            },
            {
                "algorithm": "fast",
                "objectives": {"cost_eur": 110.0, "solve_time_s": 3.0},
                "metadata": {},
            },
            {
                "algorithm": "balanced",
                "objectives": {"cost_eur": 95.0, "solve_time_s": 8.0},
                "metadata": {},
            },
        ]

        frontier = compute_pareto_frontier(results)

        assert len(frontier.non_dominated) == 3
        assert len(frontier.dominated) == 0

    def test_pareto_ratio_calculation(self) -> None:
        """Pareto ratio is computed correctly."""
        results = [
            {
                "algorithm": "a",
                "objectives": {"cost_eur": 100.0, "solve_time_s": 5.0},
                "metadata": {},
            },
            {
                "algorithm": "b",
                "objectives": {"cost_eur": 120.0, "solve_time_s": 10.0},
                "metadata": {},
            },
        ]

        frontier = compute_pareto_frontier(results)
        data = frontier.to_dict()

        assert data["num_non_dominated"] == 1
        assert data["num_total"] == 2
        assert data["pareto_ratio"] == pytest.approx(0.5)

    def test_custom_objectives(self) -> None:
        """Can specify custom objectives."""
        results = [
            {
                "algorithm": "a",
                "objectives": {"emissions_kg": 50.0, "comfort_violation": 2.0},
                "metadata": {},
            },
            {
                "algorithm": "b",
                "objectives": {"emissions_kg": 60.0, "comfort_violation": 1.0},
                "metadata": {},
            },
        ]

        frontier = compute_pareto_frontier(
            results, objectives=["emissions_kg", "comfort_violation"]
        )

        assert frontier.objectives == ["emissions_kg", "comfort_violation"]
        assert len(frontier.non_dominated) == 2  # Trade-off

    def test_insufficient_algorithms_raises(self) -> None:
        """Fewer than 2 algorithms raises ValueError."""
        results = [
            {
                "algorithm": "a",
                "objectives": {"cost_eur": 100.0, "solve_time_s": 5.0},
                "metadata": {},
            },
        ]

        with pytest.raises(ValueError, match="at least 2 algorithm results"):
            compute_pareto_frontier(results)

    def test_missing_objective_raises(self) -> None:
        """Missing objective in result raises ValueError."""
        results = [
            {
                "algorithm": "a",
                "objectives": {"cost_eur": 100.0},
                "metadata": {},
            },
            {
                "algorithm": "b",
                "objectives": {"cost_eur": 120.0, "solve_time_s": 5.0},
                "metadata": {},
            },
        ]

        with pytest.raises(ValueError, match="Objective 'solve_time_s' not found"):
            compute_pareto_frontier(results)


class TestGetTradeOffRecommendations:
    """Test trade-off recommendation extraction."""

    def test_best_for_each_objective(self) -> None:
        """Identifies best algorithm for each objective."""
        results = [
            {
                "algorithm": "cheap",
                "objectives": {"cost_eur": 80.0, "solve_time_s": 15.0},
                "metadata": {},
            },
            {
                "algorithm": "fast",
                "objectives": {"cost_eur": 110.0, "solve_time_s": 3.0},
                "metadata": {},
            },
        ]

        frontier = compute_pareto_frontier(results)
        recommendations = get_trade_off_recommendations(frontier)

        assert "best_cost_eur" in recommendations
        assert recommendations["best_cost_eur"]["algorithm"] == "cheap"
        assert recommendations["best_cost_eur"]["value"] == 80.0

        assert "best_solve_time_s" in recommendations
        assert recommendations["best_solve_time_s"]["algorithm"] == "fast"
        assert recommendations["best_solve_time_s"]["value"] == 3.0

    def test_most_balanced_recommendation(self) -> None:
        """Identifies most balanced solution."""
        results = [
            {
                "algorithm": "cheap",
                "objectives": {"cost_eur": 80.0, "solve_time_s": 15.0},
                "metadata": {},
            },
            {
                "algorithm": "fast",
                "objectives": {"cost_eur": 110.0, "solve_time_s": 3.0},
                "metadata": {},
            },
            {
                "algorithm": "balanced",
                "objectives": {"cost_eur": 95.0, "solve_time_s": 8.0},
                "metadata": {},
            },
        ]

        frontier = compute_pareto_frontier(results)
        recommendations = get_trade_off_recommendations(frontier)

        assert "most_balanced" in recommendations
        # Balanced should be recommended (closest to utopia point)
        assert recommendations["most_balanced"]["algorithm"] == "balanced"

    def test_empty_frontier_no_recommendations(self) -> None:
        """Empty frontier returns no recommendations."""
        from app.services.optimization.pareto_frontier import ParetoFrontier

        frontier = ParetoFrontier(
            non_dominated=[],
            dominated=[],
            objectives=["cost_eur"],
            is_maximization={"cost_eur": False},
        )

        recommendations = get_trade_off_recommendations(frontier)
        assert recommendations == {}
