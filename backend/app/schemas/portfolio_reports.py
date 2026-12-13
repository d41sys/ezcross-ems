"""Pydantic v2 schemas for P14 Workspace Portfolio Roll-up & P10 Run/Study Reports."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

ReportScope = Literal["environment", "portfolio"]
ReportRolePreset = Literal["business", "research"]
ReportFormat = Literal["json", "html", "xlsx"]


class EnvironmentSimulationOption(BaseModel):
    """Lightweight completed simulation entry for report baseline/candidate selection."""

    simulation_id: int
    strategy_name: str
    scenario_name: str
    algorithm: str
    total_cost_eur: float | None = None
    completed_at: str | None = None


class PortfolioEnvironmentRow(BaseModel):
    """Cross-environment benchmark row for a single environment in a portfolio."""

    environment_id: int
    environment_name: str
    country: str
    environment_type: str
    building_count: int
    asset_count: int
    installed_pv_kwp: float
    installed_bess_kwh: float
    simulation_count: int
    experiment_count: int
    latest_simulation_id: int | None = None
    latest_algorithm: str | None = None
    total_cost_eur: float | None = None
    baseline_cost_eur: float | None = None
    cost_savings_eur: float | None = None
    cost_savings_pct: float | None = None
    peak_import_kw: float | None = None
    self_sufficiency_pct: float | None = None
    co2_kg: float | None = None
    rank: int | None = None
    scorecard_composite_score: float | None = None
    simulations: list[EnvironmentSimulationOption] = Field(default_factory=list)


class PortfolioScorecardSynthesis(BaseModel):
    """Structured MCDA/TOPSIS/Pareto synthesis from ``ems_portfolio_scorecard.py``."""

    method: str = "topsis"
    benchmarked_count: int
    best_environment_id: int | None = None
    best_environment_name: str | None = None
    pareto_frontier_ids: list[int] = Field(default_factory=list)
    top_rank_stability_rate: float
    rank_reversal_detected: bool
    criteria_weights: dict[str, float] = Field(default_factory=dict)
    leaderboard: list[dict[str, Any]] = Field(default_factory=list)
    mean_metric_coverage_ratio: float | None = None


class PortfolioSummaryResponse(BaseModel):
    """P14 Workspace Portfolio Roll-up & Cross-Environment Benchmark response."""

    workspace_id: int | None = None
    workspace_name: str
    environment_count: int
    total_buildings: int
    total_assets: int
    total_pv_kwp: float
    total_bess_kwh: float
    fleet_total_cost_eur: float | None = None
    fleet_cost_savings_eur: float | None = None
    avg_self_sufficiency_pct: float | None = None
    fleet_co2_kg: float | None = None
    environments: list[PortfolioEnvironmentRow] = Field(default_factory=list)
    scorecard: PortfolioScorecardSynthesis | None = None


class ReportGenerateRequest(BaseModel):
    """P10 Request to generate an environment study or workspace portfolio report."""

    report_scope: ReportScope
    role_preset: ReportRolePreset = "business"
    format: ReportFormat = "json"
    environment_id: int | None = Field(default=None, ge=1)
    workspace_id: int | None = Field(default=None, ge=1)
    baseline_simulation_id: int | None = Field(default=None, ge=1)
    candidate_simulation_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _validate_scope_targets(self) -> ReportGenerateRequest:
        if self.report_scope == "environment" and self.environment_id is None:
            raise ValueError(
                "environment_id is required when report_scope is 'environment'"
            )
        return self


class ReportKpiDeltaRow(BaseModel):
    """Single KPI row comparing baseline and candidate values."""

    metric: str
    label: str
    unit: str
    baseline: float | None = None
    candidate: float | None = None
    delta: float | None = None
    delta_pct: float | None = None
    direction: Literal["cost", "benefit", "neutral"] = "neutral"


class ReportAssetRow(BaseModel):
    """Asset inventory item included in environment reports."""

    asset_id: int
    name: str
    asset_type: str
    capacity_kw: float
    storage_kwh: float | None = None
    efficiency: float | None = None


class ReportJsonPayload(BaseModel):
    """Structured P10 report payload returned for ``format='json'`` and rendered to HTML/XLSX."""

    report_id: str
    generated_at: str
    report_scope: ReportScope
    role_preset: ReportRolePreset
    title: str
    subtitle: str
    executive_summary: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    kpi_comparison: list[ReportKpiDeltaRow] = Field(default_factory=list)
    assets_fleet: list[ReportAssetRow] = Field(default_factory=list)
    portfolio_environments: list[PortfolioEnvironmentRow] = Field(default_factory=list)
    dispatch_summary: dict[str, Any] | None = None
    dispatch_sample: list[dict[str, Any]] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    scorecard: dict[str, Any] | None = None
