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
import math
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    """Validate that a value is a finite non-boolean number within optional bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    return result


def _validate_and_normalize_criteria(criteria: RankingCriteria) -> RankingCriteria:
    """Validate RankingCriteria weights and return normalized effective criteria."""
    if not isinstance(criteria, RankingCriteria):
        raise ValueError("criteria must be a RankingCriteria instance")
    cw = _validate_finite_float(criteria.cost_weight, "cost_weight", min_value=0.0)
    sw = _validate_finite_float(criteria.speed_weight, "speed_weight", min_value=0.0)
    rw = _validate_finite_float(
        criteria.reliability_weight, "reliability_weight", min_value=0.0
    )
    ew = _validate_finite_float(
        criteria.explainability_weight, "explainability_weight", min_value=0.0
    )
    weight_sum = math.fsum([cw, sw, rw, ew])
    if not math.isfinite(weight_sum) or weight_sum <= 0.0:
        raise ValueError("RankingCriteria weights must have a strictly positive sum")
    if abs(weight_sum - 1.0) > 1e-12:
        return RankingCriteria(
            cost_weight=cw / weight_sum,
            speed_weight=sw / weight_sum,
            reliability_weight=rw / weight_sum,
            explainability_weight=ew / weight_sum,
        )
    return RankingCriteria(
        cost_weight=cw,
        speed_weight=sw,
        reliability_weight=rw,
        explainability_weight=ew,
    )


def _sanitize_raw_value(value: Any) -> Any:
    """Convert non-finite float raw metrics to None for strict JSON safety."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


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

    def __post_init__(self) -> None:
        """Validate weight finiteness, non-negativity, and positive sum."""
        self.cost_weight = _validate_finite_float(
            self.cost_weight, "cost_weight", min_value=0.0
        )
        self.speed_weight = _validate_finite_float(
            self.speed_weight, "speed_weight", min_value=0.0
        )
        self.reliability_weight = _validate_finite_float(
            self.reliability_weight, "reliability_weight", min_value=0.0
        )
        self.explainability_weight = _validate_finite_float(
            self.explainability_weight, "explainability_weight", min_value=0.0
        )
        weight_sum = math.fsum(
            [
                self.cost_weight,
                self.speed_weight,
                self.reliability_weight,
                self.explainability_weight,
            ]
        )
        if not math.isfinite(weight_sum) or weight_sum <= 0.0:
            raise ValueError(
                "RankingCriteria weights must have a strictly positive sum"
            )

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
        if not isinstance(d, dict):
            raise ValueError("RankingCriteria.from_dict expects a dict")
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
            "raw_metrics": {
                k: _sanitize_raw_value(v) for k, v in self.raw_metrics.items()
            },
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
            "scoring_explanation": dict(self.scoring_explanation),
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
    values: list[float | None],
    lower_is_better: bool = True,
) -> list[float]:
    """Min-max normalize scores to [0, 1] range without NaN/Inf corruption.

    Missing (None) or +inf (when lower_is_better=True) entries receive 0.0
    (worst normalized score), while finite entries are min-max normalized
    cleanly. NaN, -inf, booleans, and non-numeric values raise ValueError.

    For lower_is_better=True:
    - Lowest finite value → 1.0 (best score)
    - Highest finite value → 0.0 (worst score)

    For lower_is_better=False:
    - Highest finite value → 1.0 (best score)
    - Lowest finite value → 0.0 (worst score)
    """
    if not values:
        return []

    parsed: list[float | None] = []
    finite_vals: list[float] = []
    for idx, v in enumerate(values):
        if v is None:
            parsed.append(None)
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(
                f"Metric value at index {idx} must be a number or None, got {type(v).__name__}"
            )
        fv = float(v)
        if math.isnan(fv):
            raise ValueError(f"Metric value at index {idx} must not be NaN")
        if math.isinf(fv):
            if lower_is_better and fv > 0.0:
                parsed.append(None)
                continue
            raise ValueError(
                f"Metric value at index {idx} has invalid infinite value {fv}"
            )
        parsed.append(fv)
        finite_vals.append(fv)

    if not finite_vals:
        return [0.0] * len(values)

    min_val = min(finite_vals)
    max_val = max(finite_vals)
    range_val = max_val - min_val

    if range_val == 0.0:
        # All finite values equal → finite entries get 1.0, missing/+inf get 0.0
        return [1.0 if item is not None else 0.0 for item in parsed]

    normalized: list[float] = []
    if math.isinf(range_val):
        half_min = min_val / 2.0
        half_max = max_val / 2.0
        half_range = half_max - half_min
        for item in parsed:
            if item is None:
                normalized.append(0.0)
            elif lower_is_better:
                score = (half_max - item / 2.0) / half_range
                normalized.append(min(max(score, 0.0), 1.0))
            else:
                score = (item / 2.0 - half_min) / half_range
                normalized.append(min(max(score, 0.0), 1.0))
        return normalized

    for item in parsed:
        if item is None:
            normalized.append(0.0)
        elif lower_is_better:
            score = (max_val - item) / range_val
            normalized.append(min(max(score, 0.0), 1.0))
        else:
            score = (item - min_val) / range_val
            normalized.append(min(max(score, 0.0), 1.0))

    return normalized


def _validate_custom_explainability(
    custom_explainability: dict[str, float] | None,
) -> dict[str, float]:
    """Validate custom explainability scores are finite floats in [0.0, 1.0]."""
    if custom_explainability is None:
        return {}
    if not isinstance(custom_explainability, dict):
        raise ValueError(
            "custom_explainability must be a dict mapping algorithm names to scores"
        )
    normalized: dict[str, float] = {}
    for key, val in custom_explainability.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("custom_explainability keys must be non-blank strings")
        score = _validate_finite_float(
            val,
            f"custom_explainability['{key}']",
            min_value=0.0,
            max_value=1.0,
        )
        normalized[key.lower()] = score
    return normalized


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
        eff_criteria = RankingCriteria()
    else:
        eff_criteria = _validate_and_normalize_criteria(criteria)

    validated_custom_explain = _validate_custom_explainability(custom_explainability)

    if not isinstance(algorithm_results, list):
        raise ValueError("algorithm_results must be a list of dicts")

    if len(algorithm_results) < 1:
        return RankingResult(
            scores=[],
            criteria=eff_criteria,
            algorithms_ranked=0,
            best_algorithm="",
        )

    for idx, result in enumerate(algorithm_results):
        if not isinstance(result, dict):
            raise ValueError(f"algorithm_results[{idx}] must be a dict")
        if "algorithm" in result and (
            not isinstance(result["algorithm"], str) or not result["algorithm"].strip()
        ):
            raise ValueError(
                f"algorithm_results[{idx}]['algorithm'] must be a non-blank string"
            )

    # Extract raw metrics (missing/None/+inf handled cleanly by _normalize_scores)
    costs: list[float | None] = [r.get("cost_eur") for r in algorithm_results]
    runtimes: list[float | None] = [r.get("solve_time_s") for r in algorithm_results]
    violations: list[float | None] = [r.get("violations") for r in algorithm_results]

    # Explainability scores
    explain_scores: list[float] = []
    for i, r in enumerate(algorithm_results):
        algo_label = r.get("algorithm", f"algo_{i}")
        algo_key = algo_label.lower()
        if algo_key in validated_custom_explain:
            score = validated_custom_explain[algo_key]
        elif algo_key in EXPLAINABILITY_SCORES:
            score = EXPLAINABILITY_SCORES[algo_key]
        else:
            score = 0.5  # Default for unknown algorithms
        explain_scores.append(score)

    # Normalize each dimension
    cost_scores = _normalize_scores(costs, lower_is_better=True)
    speed_scores = _normalize_scores(runtimes, lower_is_better=True)
    reliability_scores = _normalize_scores(violations, lower_is_better=True)
    # Explainability is already validated in [0, 1], no normalization needed

    # Compute weighted total scores using math.fsum
    scored_algorithms: list[dict[str, Any]] = []
    for i, result in enumerate(algorithm_results):
        total = math.fsum(
            [
                eff_criteria.cost_weight * cost_scores[i],
                eff_criteria.speed_weight * speed_scores[i],
                eff_criteria.reliability_weight * reliability_scores[i],
                eff_criteria.explainability_weight * explain_scores[i],
            ]
        )
        total = min(max(total, 0.0), 1.0)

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
                    "violations": result.get("violations"),
                },
            }
        )

    # Sort deterministically: highest total_score first, ties broken by algorithm name
    scored_algorithms.sort(key=lambda x: (-x["total_score"], x["algorithm"]))

    # Create ranked scores
    scores: list[AlgorithmScore] = []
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
    scoring_explanation = _build_scoring_explanation(eff_criteria)

    return RankingResult(
        scores=scores,
        criteria=eff_criteria,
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
