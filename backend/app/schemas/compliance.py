"""Pydantic schemas for EU AI Act compliance reports."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

# ── Metadata section ─────────────────────────────────────────────────────────


class ComplianceMetadata(BaseModel):
    """Report metadata linking to the simulation."""

    simulation_id: int = Field(..., description="Simulation ID")
    algorithm: str = Field(..., description="Algorithm used")
    status: str = Field(..., description="Simulation status")
    created_at: datetime | None = Field(None, description="Creation timestamp")
    completed_at: datetime | None = Field(None, description="Completion timestamp")
    strategy_id: int = Field(..., description="Strategy ID")


# ── Algorithm summary section ────────────────────────────────────────────────


class AlgorithmSummary(BaseModel):
    """Algorithm usage summary for the compliance report."""

    algorithm_used: str = Field(..., description="Algorithm name")
    algorithm_type: str = Field(
        ...,
        description=(
            "Category: Deep Reinforcement Learning, "
            "Mathematical Optimization, or Heuristic"
        ),
    )
    objective: str = Field(..., description="Optimization objective")
    constraints_satisfied: bool = Field(
        ..., description="Whether all constraints were satisfied"
    )
    violations: int = Field(default=0, description="Number of constraint violations")
    total_cost_eur: float | None = Field(None, description="Total cost in EUR")
    solve_time_s: float | None = Field(None, description="Solve time in seconds")
    optimality_gap_pct: float | None = Field(
        None, description="Optimality gap percentage"
    )


# ── SHAP summary section ────────────────────────────────────────────────────


class ShapFeature(BaseModel):
    """Single SHAP feature importance entry."""

    feature: str = Field(..., description="Feature name")
    importance: float = Field(..., description="Importance value")


class ShapSummary(BaseModel):
    """SHAP explanation summary for the compliance report."""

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

    if_condition: str = Field(..., alias="if", description="Condition part of the rule")
    then_action: str = Field(..., alias="then", description="Action part of the rule")
    confidence: float = Field(default=0.0, description="Rule confidence (0-1)")

    model_config = {"populate_by_name": True}


class ExtractedRulesSummary(BaseModel):
    """Extracted decision rules from the RL policy."""

    available: bool = Field(..., description="Whether rules are available")
    rules: list[ExtractedRule] = Field(
        default_factory=list,
        description="Formatted IF-THEN rules",
    )
    total_rules: int = Field(default=0, description="Total number of rules")
    fidelity_score: float | None = Field(
        None, description="Fidelity score (tree vs policy)"
    )
    message: str | None = Field(
        None, description="Human-readable message when unavailable"
    )


# ── Override history section ─────────────────────────────────────────────────


class OverrideEntry(BaseModel):
    """Single human override record."""

    timestamp: datetime | None = Field(None, description="Override timestamp")
    user: int | None = Field(None, description="User ID who performed override")
    action: str = Field(default="", description="Action taken")
    reason: str | None = Field(None, description="Reason for override")
    original_decision: str | None = Field(None, description="Original AI decision")


class OverrideHistory(BaseModel):
    """Human override history for the simulation."""

    available: bool = Field(..., description="Whether override data is available")
    total_overrides: int = Field(default=0, description="Total number of overrides")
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


# ── Compliance checklist section ─────────────────────────────────────────────


class ComplianceCheck(BaseModel):
    """Single EU AI Act compliance check item."""

    requirement: str = Field(..., description="EU AI Act requirement description")
    status: str = Field(
        ...,
        description="Status: completed, pending, or not-applicable",
    )
    details: str = Field(default="", description="Details about compliance status")


class ComplianceChecklist(BaseModel):
    """EU AI Act compliance checklist."""

    regulation: str = Field(
        default="EU AI Act (Regulation 2024/1689)",
        description="Regulation reference",
    )
    risk_category: str = Field(
        default="High-risk AI system",
        description="Risk classification",
    )
    checks: list[ComplianceCheck] = Field(
        default_factory=list,
        description="Compliance check items",
    )
    certification_status: str = Field(
        default="Self-assessed",
        description="Certification status",
    )
    last_review_date: datetime | None = Field(
        default=None, description="Last review timestamp"
    )


# ── Top-level response schemas ───────────────────────────────────────────────


class ComplianceReportResponse(BaseModel):
    """Full EU AI Act compliance report response."""

    report_id: str = Field(..., description="Unique report identifier")
    generated_at: str = Field(..., description="Report generation timestamp (ISO)")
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


class ComplianceChecklistResponse(BaseModel):
    """Standalone compliance checklist response."""

    regulation: str = Field(default="EU AI Act (Regulation 2024/1689)")
    risk_category: str = Field(default="High-risk AI system")
    checks: list[ComplianceCheck] = Field(default_factory=list)
    certification_status: str = Field(default="Self-assessed")
    last_review_date: datetime | None = None
