"""Pydantic schemas for XAI explanations and compliance."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ShapExplanationRequest(BaseModel):
    """Request body for SHAP computation."""

    force_recompute: bool = Field(
        default=False,
        description="Force recomputation even if cached explanation exists",
    )
    hours: list[int] | None = Field(
        default=None,
        description="Specific hours to explain (default: all hours)",
    )


class ShapExplanationResponse(BaseModel):
    """SHAP explanation response."""

    model_config = {"from_attributes": True}

    id: int
    simulation_id: int
    algorithm: str
    state_hash: str
    feature_importance: dict[str, float]
    top_features: list[str]
    computation_time_s: float | None
    shap_method: str
    created_at: datetime
    expires_at: datetime | None


class FeatureImportanceSummary(BaseModel):
    """Feature importance summary for a single feature."""

    feature_name: str
    mean_importance: float
    std_importance: float
    rank: int


class ShapSummaryResponse(BaseModel):
    """Aggregated SHAP summary across all hours."""

    simulation_id: int
    algorithm: str
    feature_summary: list[FeatureImportanceSummary]
    num_hours_explained: int
    total_computation_time_s: float | None
    created_at: datetime


class CounterfactualRequest(BaseModel):
    """Request body for counterfactual generation."""

    parameter: str = Field(
        description=(
            "Parameter to change: battery_capacity, pv_capacity, "
            "ev_charging_shift, price_threshold"
        )
    )
    value: float = Field(description="New value for the parameter")
    ev_load_profile: list[float] | None = Field(
        default=None,
        description="EV load profile (required only for ev_charging_shift)",
    )


class CounterfactualResponse(BaseModel):
    """Counterfactual "what-if" analysis response."""

    model_config = {"from_attributes": True}

    id: int
    simulation_id: int
    original_params: dict[str, float]
    counterfactual_params: dict[str, float]
    original_cost: float
    counterfactual_cost: float
    cost_delta: float
    cost_delta_pct: float
    kpi_deltas: dict[str, float] | None
    created_at: datetime


class AIDecisionResponse(BaseModel):
    """AI decision audit log response."""

    model_config = {"from_attributes": True}

    id: int
    simulation_id: int
    user_id: int
    decision_type: str
    algorithm: str
    input_data: dict[str, Any]
    output_decision: dict[str, Any]
    human_override: bool
    override_reason: str | None
    override_by_user_id: int | None
    decision_timestamp: datetime


class AIDecisionOverrideRequest(BaseModel):
    """Request body for human override of AI decision."""

    override_reason: str = Field(
        min_length=10,
        description="Reason for overriding AI decision (EU AI Act requirement)",
    )
    new_parameters: dict[str, float] = Field(
        description="New parameter values after override",
    )


# -------------------------------------------------------------------------
# Phase 4: Template-based Natural Language Explanations
# -------------------------------------------------------------------------


class HourlyExplanationResponse(BaseModel):
    """Natural language explanation for a specific hour."""

    simulation_id: int
    hour: int
    level: str = Field(description="simple or detailed")
    explanation: str = Field(description="Human-readable explanation text")
    template_used: str | None = Field(
        description="Template category used (battery_discharge, grid_import, etc.)"
    )
    used_fallback: bool = Field(
        description="True if SHAP fallback was used instead of templates"
    )
    shap_top_features: list[str] | None = Field(
        default=None, description="Top SHAP features (only if fallback used)"
    )
    context: dict[str, Any] | None = Field(
        default=None, description="Raw context data (only in detailed mode)"
    )


class AlgorithmRecommendationResponse(BaseModel):
    """Single algorithm recommendation with rationale."""

    algorithm: str
    label: str
    confidence: float = Field(ge=0.0, le=1.0, description="Confidence score 0-1")
    rationale: str = Field(description="Human-readable rationale")
    is_recommended: bool = Field(description="True if this is the top recommendation")
    estimated_optimality_pct: float | None = Field(
        description="Estimated cost optimality percentage"
    )
    estimated_runtime_s: float | None = Field(
        description="Estimated runtime in seconds"
    )
    scope_compatibility: str = Field(description="BUILDING, DISTRICT, or ANY")


class ScenarioRecommendationRequest(BaseModel):
    """Request body for algorithm recommendation."""

    environment_id: int
    horizon_hours: int = Field(default=24, ge=1, le=8760)
    speed_preference: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="0.0=cost-first, 0.5=balanced, 1.0=speed-first",
    )


class ScenarioRecommendationResponse(BaseModel):
    """Algorithm recommendations for a scenario."""

    environment_id: int
    recommendations: list[AlgorithmRecommendationResponse]
    scenario_summary: dict[str, Any] = Field(
        description="Summary of scenario characteristics used for recommendation"
    )
