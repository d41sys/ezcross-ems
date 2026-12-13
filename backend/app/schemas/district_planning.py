"""Pydantic v2 request and response schemas for District Planning endpoints.

Covers:
1. Project Finance & Bankability (NPV/IRR/MIRR, DSCR/LLCR, LCOE, Tornado sensitivity)
2. Microgrid Outage Resilience (IEEE 1547 / EN 50549 islanding, sweep, N-0/N-1 reserve)
3. EU RED II / EMD 2024/1711 LEC Energy-Sharing Allocation, Settlement & Shapley Fairness
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DataSourceKind = Literal[
    "database_environment",
    "database_environment_with_user_inputs",
    "user_supplied",
    "sample_preset",
]


class EnvironmentContextSummary(BaseModel):
    """Real database summary of an owned environment attached to a planning study."""

    environment_id: int
    name: str
    country: str
    environment_type: str
    building_count: int
    asset_count: int
    lec_count: int
    total_pv_kw: float
    total_bess_kwh: float
    total_bess_kw: float
    total_chp_kw: float


# ---------------------------------------------------------------------------
# 1. Project Finance & Bankability
# ---------------------------------------------------------------------------


class ProjectFinanceStudyRequest(BaseModel):
    """Input payload for district project finance and bankability evaluation."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    environment_id: int | None = None
    is_sample_preset: bool = False

    capex_eur: float = Field(ge=0.0)
    annual_opex_eur: float = Field(ge=0.0)
    lifetime_years: int = Field(ge=1, le=50)
    discount_rate: float = Field(gt=-1.0, le=1.0)

    # ADR 0003: prefer explicit separation of avoided retail cost vs FaaS market revenue
    energy_savings_eur: float | None = None
    faas_revenue_eur: float | None = None
    annual_revenue_eur: float | None = None

    degradation_rate: float = Field(default=0.0, ge=0.0, lt=1.0)
    escalation_rate: float = Field(default=0.0, gt=-1.0, le=1.0)
    residual_value_eur: float = 0.0
    swing_pct: float = Field(default=20.0, gt=0.0, lt=100.0)
    finance_rate: float | None = Field(default=None, gt=-1.0, le=1.0)
    reinvestment_rate: float | None = Field(default=None, gt=-1.0, le=1.0)

    # Optional debt sizing / DSCR bankability parameters
    debt_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    interest_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    tenor_years: int | None = Field(default=None, ge=1, le=50)
    grace_years: int = Field(default=0, ge=0)
    min_dscr_covenant: float = Field(default=1.20, gt=0.0)

    # Optional energy output for LCOE calculation
    annual_energy_kwh: float | None = Field(default=None, gt=0.0)

    # Optional explicit baseline overrides (defaults to no-FaaS baseline when omitted)
    baseline_capex_eur: float | None = Field(default=None, ge=0.0)
    baseline_annual_opex_eur: float | None = Field(default=None, ge=0.0)
    baseline_energy_savings_eur: float | None = None

    @model_validator(mode="after")
    def _validate_consistency(self) -> ProjectFinanceStudyRequest:
        has_total = self.annual_revenue_eur is not None
        has_split = (
            self.energy_savings_eur is not None or self.faas_revenue_eur is not None
        )
        if has_total and has_split:
            raise ValueError(
                "Provide either annual_revenue_eur or energy_savings_eur/faas_revenue_eur, not both"
            )
        if not has_total and not has_split:
            raise ValueError(
                "Must provide annual_revenue_eur or energy_savings_eur/faas_revenue_eur"
            )
        if (
            self.debt_ratio is not None
            and self.debt_ratio > 0.0
            and self.interest_rate is None
        ):
            raise ValueError("interest_rate is required when debt_ratio > 0")
        if self.tenor_years is not None and self.tenor_years > self.lifetime_years:
            raise ValueError("tenor_years must be <= lifetime_years")
        if self.debt_ratio is not None:
            effective_tenor = (
                self.tenor_years
                if self.tenor_years is not None
                else self.lifetime_years
            )
            if self.grace_years >= effective_tenor:
                raise ValueError("grace_years must be < tenor_years")
        return self


class ProjectFinanceRevenueStreams(BaseModel):
    """ADR 0003 revenue stream breakdown separating avoided cost from market FaaS."""

    energy_savings_eur: float | None
    faas_revenue_eur: float | None
    annual_revenue_eur: float
    streams_separated: bool


class ProjectFinanceBaselineDelta(BaseModel):
    """Explicit candidate-vs-baseline bankability delta including O1 payback target."""

    baseline_label: str
    baseline_npv_eur: float
    baseline_simple_payback_years: float | None
    baseline_discounted_payback_years: float | None
    baseline_irr: float | None
    npv_delta_eur: float
    payback_delta_years: float | None
    payback_delta_pct: float | None
    o1_payback_target_met: bool | None
    irr_delta: float | None


class ProjectFinanceStudyResponse(BaseModel):
    """Full response from POST /api/v1/district-planning/project-finance."""

    data_source: DataSourceKind
    environment_id: int | None
    environment_context: EnvironmentContextSummary | None
    hydration_notes: list[str]
    revenue_streams: ProjectFinanceRevenueStreams
    baseline_delta: ProjectFinanceBaselineDelta
    inputs: dict[str, Any]
    cashflows_eur: list[float]
    operating_cashflows_eur: list[float]
    annual_revenues_eur: list[float]
    annual_opex_series_eur: list[float]
    valuation: dict[str, Any]
    debt: dict[str, Any] | None
    lcoe_and_sensitivity: dict[str, Any]
    reconciliation: dict[str, Any]


# ---------------------------------------------------------------------------
# 2. Microgrid Outage Resilience
# ---------------------------------------------------------------------------


class ResilienceBessConfig(BaseModel):
    """Battery energy storage configuration for islanding simulation."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    capacity_kwh: float = Field(ge=0.0)
    initial_soc: float = Field(default=0.5, ge=0.0, le=1.0)
    min_soc: float = Field(default=0.1, ge=0.0, le=1.0)
    max_soc: float = Field(default=0.95, ge=0.0, le=1.0)
    max_charge_kw: float | None = Field(default=None, ge=0.0)
    max_discharge_kw: float | None = Field(default=None, ge=0.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> ResilienceBessConfig:
        if self.min_soc > self.max_soc:
            raise ValueError("bess.min_soc must be <= bess.max_soc")
        return self


class ResilienceGeneratorConfig(BaseModel):
    """Backup generator / CHP configuration for islanding simulation."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    rated_kw: float = Field(ge=0.0)
    min_load_kw: float = Field(default=0.0, ge=0.0)
    fuel_reserve_kwh_e: float | None = Field(default=None, ge=0.0)
    fuel_reserve_liters: float | None = Field(default=None, ge=0.0)
    kwh_per_liter: float = Field(default=3.5, gt=0.0)

    @model_validator(mode="after")
    def _validate_generator(self) -> ResilienceGeneratorConfig:
        if self.min_load_kw > self.rated_kw:
            raise ValueError("generator.min_load_kw must be <= generator.rated_kw")
        if self.fuel_reserve_kwh_e is not None and self.fuel_reserve_liters is not None:
            raise ValueError(
                "Specify either fuel_reserve_kwh_e or fuel_reserve_liters, not both"
            )
        return self


class ReserveAssetInput(BaseModel):
    """Single asset entry for N-0 and N-1 spinning/grid-forming reserve checks."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    asset_id: str = Field(min_length=1, max_length=128)
    kind: Literal["bess", "chp", "generator", "pv"]
    available_kw: float = Field(ge=0.0)
    grid_forming: bool | None = None
    ramp_headroom_kw: float | None = Field(default=None, ge=0.0)


class OutageSimulationInput(BaseModel):
    """Single-window islanding outage input."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    critical_load_kw: list[float] = Field(min_length=1, max_length=8760)
    pv_available_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    dt_hours: float | None = Field(default=None, gt=0.0)
    bess: ResilienceBessConfig | None = None
    generator: ResilienceGeneratorConfig | None = None
    voll_eur_per_kwh: float | None = Field(default=None, ge=0.0)
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_series(self) -> OutageSimulationInput:
        if any(v < 0.0 for v in self.critical_load_kw):
            raise ValueError("critical_load_kw values must be >= 0")
        if self.pv_available_kw is not None:
            if len(self.pv_available_kw) != len(self.critical_load_kw):
                raise ValueError(
                    "pv_available_kw must have the same length as critical_load_kw"
                )
            if any(v < 0.0 for v in self.pv_available_kw):
                raise ValueError("pv_available_kw values must be >= 0")
        return self


class ReserveAssessmentInput(BaseModel):
    """N-0 / N-1 spinning and grid-forming reserve input."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    assets: list[ReserveAssetInput]
    critical_load_kw: float = Field(ge=0.0)
    pv_cloud_ramp_drop_kw: float = Field(default=0.0, ge=0.0)
    min_spinning_reserve_pct: float = Field(default=10.0, ge=0.0)
    min_grid_forming_units: int = Field(default=1, ge=1)


class OutageSweepInput(BaseModel):
    """Sliding-window outage survivability sweep input."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    critical_load_kw: list[float] = Field(min_length=1, max_length=8760)
    pv_available_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    outage_duration_hours: float = Field(gt=0.0)
    dt_hours: float | None = Field(default=None, gt=0.0)
    stride: int = Field(default=1, ge=1)
    wrap_around: bool = False

    @model_validator(mode="after")
    def _validate_sweep_series(self) -> OutageSweepInput:
        if any(v < 0.0 for v in self.critical_load_kw):
            raise ValueError("sweep.critical_load_kw values must be >= 0")
        if self.pv_available_kw is not None:
            if len(self.pv_available_kw) != len(self.critical_load_kw):
                raise ValueError(
                    "sweep.pv_available_kw must have the same length as sweep.critical_load_kw"
                )
            if any(v < 0.0 for v in self.pv_available_kw):
                raise ValueError("sweep.pv_available_kw values must be >= 0")
        return self


class MicrogridResilienceStudyRequest(BaseModel):
    """Input payload for microgrid islanding resilience and N-1 reserve audit."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    environment_id: int | None = None
    is_sample_preset: bool = False

    outage: OutageSimulationInput
    reserve: ReserveAssessmentInput | None = None
    sweep: OutageSweepInput | None = None
    bess: ResilienceBessConfig | None = None
    generator: ResilienceGeneratorConfig | None = None
    voll_eur_per_kwh: float = Field(default=10.0, ge=0.0)
    dt_hours: float = Field(default=1.0, gt=0.0)
    min_sweep_survival_pct: float = Field(default=95.0, ge=0.0, le=100.0)
    min_partial_served_pct: float = Field(default=80.0, ge=0.0, le=100.0)


class MicrogridResilienceBaselineDelta(BaseModel):
    """Candidate islanded microgrid resilience vs no-backup grid-only outage baseline."""

    baseline_label: str
    baseline_hours_survived: float
    baseline_critical_load_served_pct: float
    baseline_unserved_energy_kwh: float
    baseline_voll_cost_eur: float
    hours_survived_delta: float
    critical_load_served_pct_delta: float
    unserved_energy_avoided_kwh: float
    voll_avoided_eur: float


class OutageDispatchTrace(BaseModel):
    """Per-step islanded dispatch stack aligned with the outage simulation totals."""

    critical_load_kw: list[float]
    pv_to_load_kw: list[float]
    bess_discharge_kw: list[float]
    generator_to_load_kw: list[float]
    unserved_kw: list[float]
    soc_trace: list[float] | None


class MicrogridResilienceStudyResponse(BaseModel):
    """Full response from POST /api/v1/district-planning/microgrid-resilience."""

    data_source: DataSourceKind
    environment_id: int | None
    environment_context: EnvironmentContextSummary | None
    hydration_notes: list[str]
    verdict: Literal["RESILIENT", "PARTIAL", "AT_RISK"]
    baseline_delta: MicrogridResilienceBaselineDelta
    dispatch_trace: OutageDispatchTrace | None
    outage: dict[str, Any]
    sweep: dict[str, Any] | None
    reserve: dict[str, Any]
    audit: dict[str, Any]


# ---------------------------------------------------------------------------
# 3. EU RED II / III LEC Energy Sharing
# ---------------------------------------------------------------------------


class LecMemberProfileInput(BaseModel):
    """Individual community member demand/generation profile."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    member_id: str = Field(min_length=1, max_length=128)
    demand_kwh: list[float] = Field(min_length=1, max_length=35040)
    generation_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=35040
    )
    static_share: float | None = Field(default=None, ge=0.0, le=1.0)
    priority_tier: int | None = Field(default=None, ge=0)


class LecEnergySharingStudyRequest(BaseModel):
    """Input payload for EU RED II / EMD 2024/1711 LEC energy-sharing evaluation."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    environment_id: int | None = None
    is_sample_preset: bool = False

    members: list[LecMemberProfileInput] | None = Field(
        default=None, min_length=1, max_length=100
    )
    community_generation_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=35040
    )
    key_type: Literal["static", "dynamic_proportional", "priority_weighted"] = (
        "dynamic_proportional"
    )
    retail_import_eur_per_kwh: float | list[float]
    feed_in_eur_per_kwh: float | list[float]
    community_sharing_eur_per_kwh: float | list[float] | None = None
    local_grid_fee_discount_eur_per_kwh: float | list[float] = 0.0
    include_shapley: bool = True
    shapley_seed: int = Field(default=42, ge=0)
    shapley_samples: int = Field(default=2000, ge=100, le=20000)


class LecEnergySharingBaselineDelta(BaseModel):
    """Community sharing vs standalone individual billing baseline delta."""

    baseline_label: str
    standalone_total_bill_eur: float
    community_total_bill_eur: float
    community_savings_eur: float
    community_savings_pct: float | None
    grid_import_reduction_kwh: float
    self_consumption_gain_kwh: float
    individually_rational: bool


class LecEnergySharingStudyResponse(BaseModel):
    """Full response from POST /api/v1/district-planning/lec-energy-sharing."""

    data_source: DataSourceKind
    environment_id: int | None
    environment_context: EnvironmentContextSummary | None
    hydration_notes: list[str]
    key_type: Literal["static", "dynamic_proportional", "priority_weighted"]
    horizon_steps: int
    baseline_delta: LecEnergySharingBaselineDelta
    allocation: dict[str, Any]
    settlement: dict[str, Any]
    shapley: dict[str, Any] | None
    fairness: dict[str, Any]
    shapley_comparison: dict[str, Any] | None
    conservation_receipt: dict[str, Any]
