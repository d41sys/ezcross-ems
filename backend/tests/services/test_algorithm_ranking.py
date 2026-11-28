"""Tests for algorithm ranking engine.

Phase 6: Multi-criteria ranking with configurable weights.
"""

from app.services.optimization.algorithm_ranking import (
    RankingCriteria,
    _normalize_scores,
    get_ranking_presets,
    rank_algorithms,
)


class TestNormalizeScores:
    """Test score normalization."""

    def test_normalize_lower_is_better(self):
        """Lower values should get higher scores."""
        values = [10, 20, 30]
        scores = _normalize_scores(values, lower_is_better=True)
        # 10 → 1.0, 20 → 0.5, 30 → 0.0
        assert scores == [1.0, 0.5, 0.0]

    def test_normalize_higher_is_better(self):
        """Higher values should get higher scores."""
        values = [10, 20, 30]
        scores = _normalize_scores(values, lower_is_better=False)
        # 10 → 0.0, 20 → 0.5, 30 → 1.0
        assert scores == [0.0, 0.5, 1.0]

    def test_all_equal_values(self):
        """All equal values should get 1.0 score."""
        values = [10, 10, 10]
        scores = _normalize_scores(values, lower_is_better=True)
        assert scores == [1.0, 1.0, 1.0]

    def test_empty_list(self):
        """Empty list should return empty scores."""
        scores = _normalize_scores([], lower_is_better=True)
        assert scores == []

    def test_two_values(self):
        """Two values should normalize to 0.0 and 1.0."""
        values = [5, 15]
        scores = _normalize_scores(values, lower_is_better=True)
        assert scores == [1.0, 0.0]


class TestRankAlgorithms:
    """Test algorithm ranking."""

    def test_basic_ranking(self):
        """Basic ranking with 3 algorithms."""
        results = [
            {
                "algorithm": "SAC",
                "cost_eur": 45.5,
                "solve_time_s": 0.1,
                "violations": 2,
            },
            {
                "algorithm": "PPO",
                "cost_eur": 48.2,
                "solve_time_s": 0.08,
                "violations": 3,
            },
            {
                "algorithm": "MILP",
                "cost_eur": 42.0,
                "solve_time_s": 5.2,
                "violations": 0,
            },
        ]

        result = rank_algorithms(results)

        assert result.algorithms_ranked == 3
        assert result.best_algorithm in ["SAC", "PPO", "MILP"]
        assert len(result.scores) == 3

        # Check all algorithms ranked
        ranked_algorithms = [s.algorithm for s in result.scores]
        assert "SAC" in ranked_algorithms
        assert "PPO" in ranked_algorithms
        assert "MILP" in ranked_algorithms

    def test_milp_wins_balanced(self):
        """MILP should win in balanced ranking due to zero violations."""
        results = [
            {
                "algorithm": "SAC",
                "cost_eur": 45.5,
                "solve_time_s": 0.1,
                "violations": 2,
            },
            {
                "algorithm": "MILP",
                "cost_eur": 42.0,
                "solve_time_s": 5.2,
                "violations": 0,
            },
        ]

        result = rank_algorithms(results)

        # MILP has best cost AND zero violations
        assert result.best_algorithm == "MILP"
        milp_score = next(s for s in result.scores if s.algorithm == "MILP")
        sac_score = next(s for s in result.scores if s.algorithm == "SAC")
        assert milp_score.total_score > sac_score.total_score

    def test_cost_optimized_ranking(self):
        """SAC should win when cost is weighted heavily."""
        results = [
            {
                "algorithm": "SAC",
                "cost_eur": 45.5,
                "solve_time_s": 0.1,
                "violations": 2,
            },
            {
                "algorithm": "MILP",
                "cost_eur": 50.0,
                "solve_time_s": 5.2,
                "violations": 0,
            },
        ]

        criteria = RankingCriteria(
            cost_weight=0.6,
            speed_weight=0.1,
            reliability_weight=0.2,
            explainability_weight=0.1,
        )
        result = rank_algorithms(results, criteria=criteria)

        # SAC has better cost
        assert result.best_algorithm == "SAC"

    def test_speed_optimized_ranking(self):
        """Rule-based should win when speed is weighted heavily."""
        results = [
            {
                "algorithm": "SAC",
                "cost_eur": 42.0,
                "solve_time_s": 0.1,
                "violations": 1,
            },
            {
                "algorithm": "RuleBased",
                "cost_eur": 48.0,
                "solve_time_s": 0.001,
                "violations": 5,
            },
        ]

        criteria = RankingCriteria(
            cost_weight=0.2,
            speed_weight=0.5,
            reliability_weight=0.2,
            explainability_weight=0.1,
        )
        result = rank_algorithms(results, criteria=criteria)

        # RuleBased is 100x faster
        assert result.best_algorithm == "RuleBased"

    def test_single_algorithm(self):
        """Single algorithm should be ranked #1."""
        results = [
            {
                "algorithm": "SAC",
                "cost_eur": 45.5,
                "solve_time_s": 0.1,
                "violations": 2,
            },
        ]

        result = rank_algorithms(results)

        assert result.algorithms_ranked == 1
        assert result.best_algorithm == "SAC"
        assert result.scores[0].rank == 1

    def test_empty_results(self):
        """Empty results should return empty ranking."""
        result = rank_algorithms([])
        assert result.algorithms_ranked == 0
        assert result.best_algorithm == ""

    def test_score_range(self):
        """All scores should be in [0, 1] range."""
        results = [
            {"algorithm": "A", "cost_eur": 10, "solve_time_s": 1, "violations": 0},
            {"algorithm": "B", "cost_eur": 100, "solve_time_s": 100, "violations": 10},
            {"algorithm": "C", "cost_eur": 50, "solve_time_s": 50, "violations": 5},
        ]

        result = rank_algorithms(results)

        for score in result.scores:
            assert 0 <= score.total_score <= 1
            assert 0 <= score.cost_score <= 1
            assert 0 <= score.speed_score <= 1
            assert 0 <= score.reliability_score <= 1

    def test_scoring_explanation(self):
        """Should return scoring explanation."""
        results = [
            {
                "algorithm": "SAC",
                "cost_eur": 45.5,
                "solve_time_s": 0.1,
                "violations": 2,
            },
        ]

        result = rank_algorithms(results)

        assert len(result.scoring_explanation) == 4
        assert "cost" in result.scoring_explanation
        assert "speed" in result.scoring_explanation
        assert "reliability" in result.scoring_explanation
        assert "explainability" in result.scoring_explanation


class TestRankingPresets:
    """Test ranking presets."""

    def test_presets_exist(self):
        """All expected presets should exist."""
        presets = get_ranking_presets()
        assert "balanced" in presets
        assert "cost_optimized" in presets
        assert "speed_optimized" in presets
        assert "production_reliable" in presets
        assert "auditable" in presets

    def test_presets_sum_to_one(self):
        """All preset weights should sum to 1.0."""
        presets = get_ranking_presets()
        for name, weights in presets.items():
            total = sum(weights.values())
            assert abs(total - 1.0) < 0.001, f"Preset '{name}' weights sum to {total}"

    def test_balanced_preset(self):
        """Balanced preset should have equal weights."""
        presets = get_ranking_presets()
        balanced = presets["balanced"]
        assert balanced["cost_weight"] == 0.25
        assert balanced["speed_weight"] == 0.25
        assert balanced["reliability_weight"] == 0.25
        assert balanced["explainability_weight"] == 0.25


class TestRankingCriteria:
    """Test ranking criteria."""

    def test_default_criteria(self):
        """Default criteria should have equal weights."""
        criteria = RankingCriteria()
        assert criteria.cost_weight == 0.25
        assert criteria.speed_weight == 0.25
        assert criteria.reliability_weight == 0.25
        assert criteria.explainability_weight == 0.25

    def test_to_dict(self):
        """Criteria should serialize to dict."""
        criteria = RankingCriteria(cost_weight=0.5)
        d = criteria.to_dict()
        assert d["cost_weight"] == 0.5
        assert d["speed_weight"] == 0.25

    def test_from_dict(self):
        """Criteria should deserialize from dict."""
        d = {"cost_weight": 0.6, "speed_weight": 0.1}
        criteria = RankingCriteria.from_dict(d)
        assert criteria.cost_weight == 0.6
        assert criteria.speed_weight == 0.1
        assert criteria.reliability_weight == 0.25  # default
