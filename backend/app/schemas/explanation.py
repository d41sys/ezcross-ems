"""Pydantic schemas for XAI explanations and compliance."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


def _require_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Value must not be empty or whitespace-only")
    return value


def _validate_finite_payload(value: Any) -> Any:
    """Iteratively reject NaN/±Inf floats anywhere inside arbitrary payloads."""
    if value is None:
        return value
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError(
                    "Payload must not contain NaN or infinite float values"
                )
        elif isinstance(current, dict):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, (list, tuple, set, frozenset)):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current)
    return value


class ShapExplanationRequest(BaseModel):
    """Request body for SHAP computation."""

    model_config = ConfigDict(allow_inf_nan=False)

    force_recompute: bool = Field(
        default=False,
        description="Force recomputation even if cached explanation exists",
    )
    hours: list[int] | None = Field(
        default=None,
        description="Specific hours to explain (default: all hours)",
    )

    @field_validator("hours", mode="before")
    @classmethod
    def _no_bool_in_hours(cls, value: Any) -> Any:
        if isinstance(value, list):
            for item in value:
                if isinstance(item, bool):
                    raise ValueError("Boolean value is not allowed in hours")
        return value

    @field_validator("hours")
    @classmethod
    def _validate_hours_range(cls, value: list[int] | None) -> list[int] | None:
        if value is not None:
            for hour in value:
                if hour < 0 or hour >= 8784:
                    raise ValueError("Hour index must be between 0 and 8783")
        return value


class ShapExplanationResponse(BaseModel):
    """SHAP explanation response."""

    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    simulation_id: int
    algorithm: str = Field(min_length=1)
    state_hash: str = Field(min_length=1)
    feature_importance: dict[str, float]
    top_features: list[str]
    computation_time_s: float | None = Field(..., ge=0.0)
    shap_method: str = Field(min_length=1)
    created_at: datetime
    expires_at: datetime | None

    @field_validator("algorithm", "state_hash", "shap_method")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("id", "simulation_id", "computation_time_s", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class FeatureImportanceSummary(BaseModel):
    """Feature importance summary for a single feature."""

    model_config = ConfigDict(allow_inf_nan=False)

    feature_name: str = Field(min_length=1)
    mean_importance: float
    std_importance: float = Field(ge=0.0)
    rank: int = Field(ge=1)

    @field_validator("feature_name")
    @classmethod
    def _non_blank_feature_name(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("mean_importance", "std_importance", "rank", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class ShapSummaryResponse(BaseModel):
    """Aggregated SHAP summary across all hours."""

    model_config = ConfigDict(allow_inf_nan=False)

    simulation_id: int
    algorithm: str = Field(min_length=1)
    feature_summary: list[FeatureImportanceSummary]
    num_hours_explained: int = Field(ge=0)
    total_computation_time_s: float | None = Field(..., ge=0.0)
    created_at: datetime

    @field_validator("algorithm")
    @classmethod
    def _non_blank_algorithm(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator(
        "simulation_id",
        "num_hours_explained",
        "total_computation_time_s",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class CounterfactualRequest(BaseModel):
    """Request body for counterfactual generation."""

    model_config = ConfigDict(allow_inf_nan=False)

    parameter: str = Field(
        min_length=1,
        description=(
            "Parameter to change: battery_capacity, pv_capacity, "
            "ev_charging_shift, price_threshold"
        ),
    )
    value: float = Field(description="New value for the parameter")
    ev_load_profile: list[float] | None = Field(
        default=None,
        description="EV load profile (required only for ev_charging_shift)",
    )

    @field_validator("parameter")
    @classmethod
    def _non_blank_parameter(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("value", mode="before")
    @classmethod
    def _no_bool_value(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("ev_load_profile", mode="before")
    @classmethod
    def _no_bool_in_profile(cls, value: Any) -> Any:
        if isinstance(value, list):
            for item in value:
                if isinstance(item, bool):
                    raise ValueError("Boolean value is not allowed in ev_load_profile")
        return value


class CounterfactualResponse(BaseModel):
    """Counterfactual "what-if" analysis response."""

    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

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

    @field_validator(
        "id",
        "simulation_id",
        "original_cost",
        "counterfactual_cost",
        "cost_delta",
        "cost_delta_pct",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class AIDecisionResponse(BaseModel):
    """AI decision audit log response."""

    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    simulation_id: int
    user_id: int
    decision_type: str = Field(min_length=1)
    algorithm: str = Field(min_length=1)
    input_data: dict[str, Any]
    output_decision: dict[str, Any]
    human_override: bool
    override_reason: str | None
    override_by_user_id: int | None
    decision_timestamp: datetime

    @field_validator("decision_type", "algorithm")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator(
        "id", "simulation_id", "user_id", "override_by_user_id", mode="before"
    )
    @classmethod
    def _no_bool_ids(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("input_data", "output_decision")
    @classmethod
    def _finite_payloads(cls, value: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = _validate_finite_payload(value)
        return result


class AIDecisionOverrideRequest(BaseModel):
    """Request body for human override of AI decision."""

    model_config = ConfigDict(allow_inf_nan=False)

    override_reason: str = Field(
        min_length=10,
        description="Reason for overriding AI decision (EU AI Act requirement)",
    )
    new_parameters: dict[str, float] = Field(
        description="New parameter values after override",
    )

    @field_validator("override_reason")
    @classmethod
    def _non_blank_override_reason(cls, value: str) -> str:
        if len(value.strip()) < 10:
            raise ValueError(
                "override_reason must contain at least 10 non-whitespace characters"
            )
        return value

    @field_validator("new_parameters", mode="before")
    @classmethod
    def _validate_new_parameters_raw(cls, value: Any) -> Any:
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(key, str) and not key.strip():
                    raise ValueError(
                        "Parameter names must not be empty or whitespace-only"
                    )
                if isinstance(item, bool):
                    raise ValueError("Boolean value is not allowed in new_parameters")
        return value


# -------------------------------------------------------------------------
# Phase 4: Template-based Natural Language Explanations
# -------------------------------------------------------------------------


class HourlyExplanationResponse(BaseModel):
    """Natural language explanation for a specific hour."""

    model_config = ConfigDict(allow_inf_nan=False)

    simulation_id: int
    hour: int = Field(ge=0)
    level: str = Field(min_length=1, description="simple or detailed")
    explanation: str = Field(
        min_length=1, description="Human-readable explanation text"
    )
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

    @field_validator("level", "explanation")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("simulation_id", "hour", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("context")
    @classmethod
    def _finite_context(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        result: dict[str, Any] | None = _validate_finite_payload(value)
        return result


class AlgorithmRecommendationResponse(BaseModel):
    """Single algorithm recommendation with rationale."""

    model_config = ConfigDict(allow_inf_nan=False)

    algorithm: str = Field(min_length=1)
    label: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0, description="Confidence score 0-1")
    rationale: str = Field(min_length=1, description="Human-readable rationale")
    is_recommended: bool = Field(description="True if this is the top recommendation")
    estimated_optimality_pct: float | None = Field(
        ..., ge=0.0, le=100.0, description="Estimated cost optimality percentage"
    )
    estimated_runtime_s: float | None = Field(
        ..., ge=0.0, description="Estimated runtime in seconds"
    )
    scope_compatibility: str = Field(
        min_length=1, description="BUILDING, DISTRICT, or ANY"
    )

    @field_validator("algorithm", "label", "rationale", "scope_compatibility")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator(
        "confidence",
        "estimated_optimality_pct",
        "estimated_runtime_s",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class ScenarioRecommendationRequest(BaseModel):
    """Request body for algorithm recommendation."""

    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int = Field(ge=1)
    horizon_hours: int = Field(default=24, ge=1, le=8760)
    speed_preference: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="0.0=cost-first, 0.5=balanced, 1.0=speed-first",
    )

    @field_validator(
        "environment_id", "horizon_hours", "speed_preference", mode="before"
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class ScenarioRecommendationResponse(BaseModel):
    """Algorithm recommendations for a scenario."""

    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    recommendations: list[AlgorithmRecommendationResponse]
    scenario_summary: dict[str, Any] = Field(
        description="Summary of scenario characteristics used for recommendation"
    )

    @field_validator("environment_id", mode="before")
    @classmethod
    def _no_bool_environment_id(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("scenario_summary")
    @classmethod
    def _finite_scenario_summary(cls, value: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = _validate_finite_payload(value)
        return result
