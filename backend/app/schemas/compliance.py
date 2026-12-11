"""Pydantic schemas for EU AI Act compliance reports."""

from __future__ import annotations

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


# ── Metadata section ─────────────────────────────────────────────────────────


class ComplianceMetadata(BaseModel):
    """Report metadata linking to the simulation."""

    model_config = ConfigDict(allow_inf_nan=False)

    simulation_id: int = Field(..., description="Simulation ID")
    algorithm: str = Field(..., min_length=1, description="Algorithm used")
    status: str = Field(..., min_length=1, description="Simulation status")
    created_at: datetime | None = Field(None, description="Creation timestamp")
    completed_at: datetime | None = Field(None, description="Completion timestamp")
    strategy_id: int = Field(..., description="Strategy ID")

    @field_validator("algorithm", "status")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("simulation_id", "strategy_id", mode="before")
    @classmethod
    def _no_bool_ids(cls, value: Any) -> Any:
        return _reject_bool(value)


# ── Algorithm summary section ────────────────────────────────────────────────


class AlgorithmSummary(BaseModel):
    """Algorithm usage summary for the compliance report."""

    model_config = ConfigDict(allow_inf_nan=False)

    algorithm_used: str = Field(..., min_length=1, description="Algorithm name")
    algorithm_type: str = Field(
        ...,
        min_length=1,
        description=(
            "Category: Deep Reinforcement Learning, "
            "Mathematical Optimization, or Heuristic"
        ),
    )
    objective: str = Field(..., min_length=1, description="Optimization objective")
    constraints_satisfied: bool = Field(
        ..., description="Whether all constraints were satisfied"
    )
    violations: int = Field(
        default=0, ge=0, description="Number of constraint violations"
    )
    total_cost_eur: float | None = Field(None, description="Total cost in EUR")
    solve_time_s: float | None = Field(
        None, ge=0.0, description="Solve time in seconds"
    )
    optimality_gap_pct: float | None = Field(
        None, description="Optimality gap percentage"
    )

    @field_validator("algorithm_used", "algorithm_type", "objective")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator(
        "violations",
        "total_cost_eur",
        "solve_time_s",
        "optimality_gap_pct",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


# ── SHAP summary section ────────────────────────────────────────────────────


class ShapFeature(BaseModel):
    """Single SHAP feature importance entry."""

    model_config = ConfigDict(allow_inf_nan=False)

    feature: str = Field(..., min_length=1, description="Feature name")
    importance: float = Field(..., description="Importance value")

    @field_validator("feature")
    @classmethod
    def _non_blank_feature(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("importance", mode="before")
    @classmethod
    def _no_bool_importance(cls, value: Any) -> Any:
        return _reject_bool(value)


class ShapSummary(BaseModel):
    """SHAP explanation summary for the compliance report."""

    model_config = ConfigDict(allow_inf_nan=False)

    available: bool = Field(..., description="Whether SHAP data is available")
    top_features: list[ShapFeature] = Field(
        default_factory=list,
        description="Top features by importance",
    )
    disclaimer: str = Field(
        default="", description="Importance != causation disclaimer"
    )
    method: str = Field(default="", description="SHAP method used")
    computed_at: datetime | None = Field(None, description="Computation timestamp")
    message: str | None = Field(
        None, description="Human-readable message when unavailable"
    )


# ── Extracted rules section ──────────────────────────────────────────────────


class ExtractedRule(BaseModel):
    """Single extracted IF-THEN decision rule."""

    model_config = ConfigDict(populate_by_name=True, allow_inf_nan=False)

    if_condition: str = Field(..., alias="if", description="Condition part of the rule")
    then_action: str = Field(..., alias="then", description="Action part of the rule")
    confidence: float = Field(
        default=0.0, ge=0.0, le=1.0, description="Rule confidence (0-1)"
    )

    @field_validator("confidence", mode="before")
    @classmethod
    def _no_bool_confidence(cls, value: Any) -> Any:
        return _reject_bool(value)


class ExtractedRulesSummary(BaseModel):
    """Extracted decision rules from the RL policy."""

    model_config = ConfigDict(allow_inf_nan=False)

    available: bool = Field(..., description="Whether rules are available")
    rules: list[ExtractedRule] = Field(
        default_factory=list,
        description="Formatted IF-THEN rules",
    )
    total_rules: int = Field(default=0, ge=0, description="Total number of rules")
    fidelity_score: float | None = Field(
        None, ge=0.0, le=1.0, description="Fidelity score (tree vs policy)"
    )
    message: str | None = Field(
        None, description="Human-readable message when unavailable"
    )

    @field_validator("total_rules", "fidelity_score", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


# ── Override history section ─────────────────────────────────────────────────


class OverrideEntry(BaseModel):
    """Single human override record."""

    model_config = ConfigDict(allow_inf_nan=False)

    timestamp: datetime | None = Field(None, description="Override timestamp")
    user: int | None = Field(None, description="User ID who performed override")
    action: str = Field(default="", description="Action taken")
    reason: str | None = Field(None, description="Reason for override")
    original_decision: str | None = Field(None, description="Original AI decision")

    @field_validator("user", mode="before")
    @classmethod
    def _no_bool_user(cls, value: Any) -> Any:
        return _reject_bool(value)


class OverrideHistory(BaseModel):
    """Human override history for the simulation."""

    model_config = ConfigDict(allow_inf_nan=False)

    available: bool = Field(..., description="Whether override data is available")
    total_overrides: int = Field(
        default=0, ge=0, description="Total number of overrides"
    )
    overrides: list[OverrideEntry] = Field(
        default_factory=list, description="Override records"
    )
    human_oversight_active: bool = Field(
        default=False,
        description="Whether human oversight is active",
    )
    message: str | None = Field(
        None, description="Human-readable message when unavailable"
    )

    @field_validator("total_overrides", mode="before")
    @classmethod
    def _no_bool_total_overrides(cls, value: Any) -> Any:
        return _reject_bool(value)


# ── Compliance checklist section ─────────────────────────────────────────────


class ComplianceCheck(BaseModel):
    """Single EU AI Act compliance check item."""

    model_config = ConfigDict(allow_inf_nan=False)

    requirement: str = Field(
        ..., min_length=1, description="EU AI Act requirement description"
    )
    status: str = Field(
        ...,
        min_length=1,
        description="Status: completed, pending, or not-applicable",
    )
    details: str = Field(default="", description="Details about compliance status")

    @field_validator("requirement", "status")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)


class ComplianceChecklist(BaseModel):
    """EU AI Act compliance checklist."""

    model_config = ConfigDict(allow_inf_nan=False)

    regulation: str = Field(
        default="EU AI Act (Regulation 2024/1689)",
        min_length=1,
        description="Regulation reference",
    )
    risk_category: str = Field(
        default="High-risk AI system",
        min_length=1,
        description="Risk classification",
    )
    checks: list[ComplianceCheck] = Field(
        default_factory=list,
        description="Compliance check items",
    )
    certification_status: str = Field(
        default="Self-assessed",
        min_length=1,
        description="Certification status",
    )
    last_review_date: datetime | None = Field(
        default=None, description="Last review timestamp"
    )

    @field_validator("regulation", "risk_category", "certification_status")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)


# ── Top-level response schemas ───────────────────────────────────────────────


class ComplianceReportResponse(BaseModel):
    """Full EU AI Act compliance report response."""

    model_config = ConfigDict(allow_inf_nan=False)

    report_id: str = Field(..., min_length=1, description="Unique report identifier")
    generated_at: str = Field(
        ..., min_length=1, description="Report generation timestamp (ISO)"
    )
    simulation_id: int = Field(..., description="Simulation ID")
    metadata: ComplianceMetadata
    algorithm_summary: AlgorithmSummary
    shap_summary: ShapSummary | None = Field(
        None, description="SHAP explanation summary"
    )
    extracted_rules: ExtractedRulesSummary | None = Field(
        None, description="Extracted decision rules"
    )
    override_history: OverrideHistory | None = Field(
        None, description="Human override history"
    )
    compliance_checklist: ComplianceChecklist = Field(
        default_factory=ComplianceChecklist,
        description="EU AI Act compliance checklist",
    )

    @field_validator("report_id", "generated_at")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("simulation_id", mode="before")
    @classmethod
    def _no_bool_simulation_id(cls, value: Any) -> Any:
        return _reject_bool(value)


class ComplianceChecklistResponse(BaseModel):
    """Standalone compliance checklist response."""

    model_config = ConfigDict(allow_inf_nan=False)

    regulation: str = Field(default="EU AI Act (Regulation 2024/1689)", min_length=1)
    risk_category: str = Field(default="High-risk AI system", min_length=1)
    checks: list[ComplianceCheck] = Field(default_factory=list)
    certification_status: str = Field(default="Self-assessed", min_length=1)
    last_review_date: datetime | None = None

    @field_validator("regulation", "risk_category", "certification_status")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)
