"""Explanation services for Phase 4 template-based NL explanations."""

from app.services.explanation.algorithm_recommendation import (
    AlgorithmRecommendation,
    ScenarioProfile,
    get_algorithm_catalog,
    recommend_algorithms,
)
from app.services.explanation.explanation_service import ExplanationService
from app.services.explanation.templates import ExplanationContext, ExplanationTemplate

__all__ = [
    "AlgorithmRecommendation",
    "ExplanationContext",
    "ExplanationService",
    "ExplanationTemplate",
    "ScenarioProfile",
    "get_algorithm_catalog",
    "recommend_algorithms",
]
