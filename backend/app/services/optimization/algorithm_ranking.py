"""Algorithm ranking engine for multi-criteria comparison.

Phase 6: Rank algorithms based on configurable weights across multiple dimensions.

Ranks algorithms by:
- Cost efficiency (EUR)
- Runtime speed (seconds)
- Reliability (violations count)
- Explainability (features available)

Weights are configurable by user preference.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class RankingCriteria:
    """Weights for each ranking dimension.

    All weights should sum to 1.0 for normalized ranking.
    Default weights give equal importance to all dimensions.
    """

    cost_weight: float = 0.25
    speed_weight: float = 0.25
    reliability_weight: float = 0.25
    explainability_weight: float = 0.25

    def to_dict(self) -> dict[str, float]:
        """Serialize weights to a JSON-compatible dictionary."""
        return {
            "cost_weight": self.cost_weight,
            "speed_weight": self.speed_weight,
            "reliability_weight": self.reliability_weight,
            "explainability_weight": self.explainability_weight,
        }

    @classmethod
    def from_dict(cls, d: dict[str, float]) -> RankingCriteria:
        """Deserialize a dict into RankingCriteria, using defaults for missing keys."""
        return cls(
            cost_weight=d.get("cost_weight", 0.25),
            speed_weight=d.get("speed_weight", 0.25),
            reliability_weight=d.get("reliability_weight", 0.25),
            explainability_weight=d.get("explainability_weight", 0.25),
        )


@dataclass
class AlgorithmScore:
    """Score breakdown for a single algorithm."""

    algorithm: str
    rank: int
    total_score: float
    cost_score: float
    speed_score: float
    reliability_score: float
    explainability_score: float
    raw_metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize score breakdown to a JSON-compatible dictionary."""
        return {
            "algorithm": self.algorithm,
            "rank": self.rank,
            "total_score": round(self.total_score, 4),
            "cost_score": round(self.cost_score, 4),
            "speed_score": round(self.speed_score, 4),
            "reliability_score": round(self.reliability_score, 4),
            "explainability_score": round(self.explainability_score, 4),
            "raw_metrics": self.raw_metrics,
        }


@dataclass
class RankingResult:
    """Complete ranking result with scores and criteria."""

    scores: list[AlgorithmScore]
    criteria: RankingCriteria
    algorithms_ranked: int
    best_algorithm: str
    scoring_explanation: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the complete ranking result to a JSON-compatible dictionary."""
        return {
            "scores": [s.to_dict() for s in self.scores],
            "criteria": self.criteria.to_dict(),
            "algorithms_ranked": self.algorithms_ranked,
            "best_algorithm": self.best_algorithm,
            "scoring_explanation": self.scoring_explanation,
        }


# Explainability scores for known algorithms (0-1 scale)
EXPLAINABILITY_SCORES: dict[str, float] = {
    "rule_based": 1.0,  # Fully interpretable rules
    "milp": 0.9,  # Mathematical formulation, deterministic
    "hybrid_milp": 0.85,  # Warm-start + MILP, partly interpretable
    "sac": 0.6,  # RL with SHAP explanations
    "ppo": 0.6,  # RL with SHAP explanations
    "qmix": 0.5,  # Multi-agent RL, more complex
    "mpc": 0.7,  # Model predictive control
}


def _normalize_scores(
    values: list[float],
    lower_is_better: bool = True,
) -> list[float]:
    """Min-max normalize scores to [0, 1] range.

    For lower_is_better=True:
    - Lowest value → 1.0 (best score)
    - Highest value → 0.0 (worst score)

    For lower_is_better=False:
    - Highest value → 1.0 (best score)
    - Lowest value → 0.0 (worst score)
    """
    if not values:
        return []

    min_val = min(values)
    max_val = max(values)
    range_val = max_val - min_val

    if range_val == 0:
        # All values equal → everyone gets 1.0
        return [1.0] * len(values)

    if lower_is_better:
        # Invert: (max - val) / range
        return [(max_val - v) / range_val for v in values]
    else:
        # Standard: (val - min) / range
        return [(v - min_val) / range_val for v in values]


def rank_algorithms(
    algorithm_results: list[dict[str, Any]],
    criteria: RankingCriteria | None = None,
    custom_explainability: dict[str, float] | None = None,
) -> RankingResult:
    """Rank algorithms based on multi-criteria weighted scoring.

    Parameters
    ----------
    algorithm_results : list[dict]
        List of algorithm results with keys:
        - algorithm: str (algorithm name)
        - cost_eur: float (total cost)
        - solve_time_s: float (runtime)
        - violations: int (constraint violations)
        - self_consumption_pct: float (optional)
        - self_sufficiency_pct: float (optional)
    criteria : RankingCriteria, optional
        Weights for each dimension. Default: equal weights.
    custom_explainability : dict[str, float], optional
        Custom explainability scores (0-1) for algorithms.

    Returns
    -------
    RankingResult
        Scores and rankings for all algorithms
    """
    if criteria is None:
        criteria = RankingCriteria()

    if len(algorithm_results) < 1:
        return RankingResult(
            scores=[],
            criteria=criteria,
            algorithms_ranked=0,
            best_algorithm="",
        )

    # Extract raw metrics
    costs = [r.get("cost_eur", float("inf")) for r in algorithm_results]
    runtimes = [r.get("solve_time_s", float("inf")) for r in algorithm_results]
    violations = [r.get("violations", 0) for r in algorithm_results]

    # Explainability scores
    explain_scores = []
    for r in algorithm_results:
        algo_name = r.get("algorithm", "").lower()
        if custom_explainability and algo_name in custom_explainability:
            score = custom_explainability[algo_name]
        elif algo_name in EXPLAINABILITY_SCORES:
            score = EXPLAINABILITY_SCORES[algo_name]
        else:
            score = 0.5  # Default for unknown algorithms
        explain_scores.append(score)

    # Normalize each dimension
    cost_scores = _normalize_scores(costs, lower_is_better=True)
    speed_scores = _normalize_scores(runtimes, lower_is_better=True)
    reliability_scores = _normalize_scores(violations, lower_is_better=True)
    # Explainability is already 0-1, no normalization needed

    # Compute weighted total scores
    scored_algorithms = []
    for i, result in enumerate(algorithm_results):
        total = (
            criteria.cost_weight * cost_scores[i]
            + criteria.speed_weight * speed_scores[i]
            + criteria.reliability_weight * reliability_scores[i]
            + criteria.explainability_weight * explain_scores[i]
        )

        scored_algorithms.append(
            {
                "algorithm": result.get("algorithm", f"algo_{i}"),
                "total_score": total,
                "cost_score": cost_scores[i],
                "speed_score": speed_scores[i],
                "reliability_score": reliability_scores[i],
                "explainability_score": explain_scores[i],
                "raw_metrics": {
                    "cost_eur": result.get("cost_eur"),
                    "solve_time_s": result.get("solve_time_s"),
                    "violations": result.get("violations", 0),
                },
            }
        )

    # Sort by total score (highest first = best)
    scored_algorithms.sort(key=lambda x: x["total_score"], reverse=True)

    # Create ranked scores
    scores = []
    for rank, algo in enumerate(scored_algorithms, start=1):
        scores.append(
            AlgorithmScore(
                algorithm=algo["algorithm"],
                rank=rank,
                total_score=algo["total_score"],
                cost_score=algo["cost_score"],
                speed_score=algo["speed_score"],
                reliability_score=algo["reliability_score"],
                explainability_score=algo["explainability_score"],
                raw_metrics=algo["raw_metrics"],
            )
        )

    # Build scoring explanation
    scoring_explanation = _build_scoring_explanation(criteria)

    return RankingResult(
        scores=scores,
        criteria=criteria,
        algorithms_ranked=len(scores),
        best_algorithm=scores[0].algorithm if scores else "",
        scoring_explanation=scoring_explanation,
    )


def _build_scoring_explanation(criteria: RankingCriteria) -> dict[str, str]:
    """Build human-readable explanation of scoring criteria."""
    explanations = {}

    if criteria.cost_weight > 0:
        explanations["cost"] = (
            f"Cost efficiency ({criteria.cost_weight:.0%} weight): "
            "Lower cost = higher score"
        )
    if criteria.speed_weight > 0:
        explanations["speed"] = (
            f"Runtime speed ({criteria.speed_weight:.0%} weight): "
            "Faster execution = higher score"
        )
    if criteria.reliability_weight > 0:
        explanations["reliability"] = (
            f"Reliability ({criteria.reliability_weight:.0%} weight): "
            "Fewer constraint violations = higher score"
        )
    if criteria.explainability_weight > 0:
        explanations["explainability"] = (
            f"Explainability ({criteria.explainability_weight:.0%} weight): "
            "More interpretable algorithms = higher score"
        )

    return explanations


def get_ranking_presets() -> dict[str, dict[str, float]]:
    """Get predefined ranking presets for common use cases.

    Returns
    -------
    dict[str, dict[str, float]]
        Named presets with weight configurations
    """
    return {
        "balanced": {
            "cost_weight": 0.25,
            "speed_weight": 0.25,
            "reliability_weight": 0.25,
            "explainability_weight": 0.25,
        },
        "cost_optimized": {
            "cost_weight": 0.6,
            "speed_weight": 0.1,
            "reliability_weight": 0.2,
            "explainability_weight": 0.1,
        },
        "speed_optimized": {
            "cost_weight": 0.2,
            "speed_weight": 0.5,
            "reliability_weight": 0.2,
            "explainability_weight": 0.1,
        },
        "production_reliable": {
            "cost_weight": 0.15,
            "speed_weight": 0.15,
            "reliability_weight": 0.6,
            "explainability_weight": 0.1,
        },
        "auditable": {
            "cost_weight": 0.1,
            "speed_weight": 0.1,
            "reliability_weight": 0.3,
            "explainability_weight": 0.5,
        },
    }
