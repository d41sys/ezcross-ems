"""Pydantic v2 request and response schemas for Community Markets endpoints.

Covers LEC Peer-to-Peer Double Auction clearing and Network Tariff Fairness /
Cooperative Game-Theoretic (Shapley, least-core, nucleolus) equity analysis.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import (
    STRICT_REQUEST_CONFIG,
    FiniteFloat,
    FiniteJsonDict,
    NonBlankStr,
    NonNegativeFiniteFloat,
)

P2PMechanismLiteral = Literal["uniform", "pay_as_bid", "mcafee", "ptdf_lmp"]
P2PTieBreakingLiteral = Literal["pro_rata", "deterministic_priority"]
P2PSettlementRuleLiteral = Literal["bilateral_k", "bid_ask_spread"]

TariffTypeLiteral = Literal[
    "volumetric_net",
    "volumetric_gross",
    "non_coincident_capacity",
    "coincident_peak_capacity",
    "two_part",
    "ramsey",
]
TwoPartResidualBasisLiteral = Literal[
    "volumetric_net",
    "volumetric_gross",
    "non_coincident_capacity",
    "coincident_peak_capacity",
]
RamseyModeLiteral = Literal["harberger", "lerner"]
RamseyVolumeBasisLiteral = Literal["volumetric_net", "volumetric_gross"]

MAX_COOPERATIVE_CUSTOMERS = 12


# ---------------------------------------------------------------------------
# Environment hydration provenance
# ---------------------------------------------------------------------------
class EnvironmentParticipantHydration(BaseModel):
    """Per-participant metadata hydrated from an owned Environment's buildings & assets."""

    participant_id: str
    building_id: int
    building_name: str
    building_type: str
    has_pv: bool
    has_ev: bool
    has_heat_pump: bool
    pv_capacity_kw: float
    inferred_prosumer: bool


class HydratedEnvironmentProvenance(BaseModel):
    """Summary of DB hydration applied from an owned Environment."""

    environment_id: int
    environment_name: str
    country: str
    buildings_found: int
    assets_found: int
    hydrated_participant_count: int
    prosumer_count: int
    participants: list[EnvironmentParticipantHydration] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# P2P Double Auction schemas (kWh per period)
# ---------------------------------------------------------------------------
class P2PAgentInput(BaseModel):
    """Single community participant for multi-period P2P double auction."""

    model_config = STRICT_REQUEST_CONFIG

    agent_id: NonBlankStr
    label: str | None = Field(default=None, max_length=120)
    load_kwh: list[NonNegativeFiniteFloat] = Field(..., min_length=4, max_length=720)
    generation_kwh: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=4, max_length=720
    )
    bus_id: NonBlankStr | None = None
    priority: int = Field(default=0, ge=0, le=1000)
    bid_price_eur_per_kwh: FiniteFloat | list[FiniteFloat] | None = None
    ask_price_eur_per_kwh: FiniteFloat | list[FiniteFloat] | None = None


class P2PAuctionRequest(BaseModel):
    """Request payload for LEC P2P double auction market clearing."""

    model_config = STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    agents: list[P2PAgentInput] = Field(..., min_length=2, max_length=50)
    retail_price_eur_per_kwh: FiniteFloat | list[FiniteFloat]
    feed_in_tariff_eur_per_kwh: FiniteFloat | list[FiniteFloat]
    mechanism: P2PMechanismLiteral = "uniform"
    k_factor: FiniteFloat = Field(default=0.5, ge=0.0, le=1.0)
    tie_breaking: P2PTieBreakingLiteral = "pro_rata"
    settlement_rule: P2PSettlementRuleLiteral = "bilateral_k"
    network: FiniteJsonDict | None = None
    dt_hours: FiniteFloat = Field(default=1.0, gt=0.0, le=24.0)
    include_period_results: bool = False
    compare_all_mechanisms: bool = True

    @model_validator(mode="after")
    def _validate_consistency(self) -> P2PAuctionRequest:
        horizon = len(self.agents[0].load_kwh)
        seen_ids: set[str] = set()
        for idx, agent in enumerate(self.agents):
            if agent.agent_id in seen_ids:
                raise ValueError(f"Duplicate agent_id {agent.agent_id!r}")
            seen_ids.add(agent.agent_id)
            if len(agent.load_kwh) != horizon:
                raise ValueError(
                    f"agents[{idx}].load_kwh length ({len(agent.load_kwh)}) "
                    f"must match horizon ({horizon})"
                )
            if len(agent.generation_kwh) != horizon:
                raise ValueError(
                    f"agents[{idx}].generation_kwh length ({len(agent.generation_kwh)}) "
                    f"must match horizon ({horizon})"
                )
            if (
                isinstance(agent.bid_price_eur_per_kwh, list)
                and len(agent.bid_price_eur_per_kwh) != horizon
            ):
                raise ValueError(
                    f"agents[{idx}].bid_price_eur_per_kwh length must match horizon ({horizon})"
                )
            if (
                isinstance(agent.ask_price_eur_per_kwh, list)
                and len(agent.ask_price_eur_per_kwh) != horizon
            ):
                raise ValueError(
                    f"agents[{idx}].ask_price_eur_per_kwh length must match horizon ({horizon})"
                )
            if self.mechanism == "ptdf_lmp" and agent.bus_id is None:
                raise ValueError(
                    f"agents[{idx}].bus_id is required when mechanism is 'ptdf_lmp'"
                )

        if self.mechanism == "ptdf_lmp" and self.network is None:
            raise ValueError("network is required when mechanism is 'ptdf_lmp'")

        retail_series = (
            self.retail_price_eur_per_kwh
            if isinstance(self.retail_price_eur_per_kwh, list)
            else [self.retail_price_eur_per_kwh] * horizon
        )
        fit_series = (
            self.feed_in_tariff_eur_per_kwh
            if isinstance(self.feed_in_tariff_eur_per_kwh, list)
            else [self.feed_in_tariff_eur_per_kwh] * horizon
        )
        if len(retail_series) != horizon:
            raise ValueError(
                f"retail_price_eur_per_kwh length ({len(retail_series)}) "
                f"must match horizon ({horizon})"
            )
        if len(fit_series) != horizon:
            raise ValueError(
                f"feed_in_tariff_eur_per_kwh length ({len(fit_series)}) "
                f"must match horizon ({horizon})"
            )
        for t in range(horizon):
            if retail_series[t] < fit_series[t]:
                raise ValueError(
                    f"retail_price_eur_per_kwh[{t}] ({retail_series[t]}) must be >= "
                    f"feed_in_tariff_eur_per_kwh[{t}] ({fit_series[t]})"
                )
        return self


class P2PAgentSummary(BaseModel):
    """Per-agent energy and settlement summary."""

    agent_id: str
    label: str
    bus_id: str | None = None
    building_type: str | None = None
    has_pv: bool | None = None
    has_ev: bool | None = None
    has_heat_pump: bool | None = None
    total_load_kwh: float
    total_generation_kwh: float
    behind_meter_self_consumption_kwh: float
    p2p_bought_kwh: float
    p2p_sold_kwh: float
    baseline_bill_eur: float
    p2p_bill_eur: float
    bill_savings_eur: float
    market_surplus_eur: float


class P2PInvariants(BaseModel):
    """Aggregated physical and economic invariant audit flags."""

    all_periods_volume_balanced: bool
    all_periods_individually_rational: bool
    all_periods_weakly_budget_balanced: bool
    all_periods_zero_thermal_violations: bool
    mechanism_is_dsic: bool
    max_volume_imbalance_kwh: float
    max_thermal_violation_kwh: float
    min_platform_surplus_eur: float


class P2PPeriodResult(BaseModel):
    """Optional per-period clearing trace."""

    period: int
    cleared_volume_kwh: float
    platform_budget_surplus_eur: float
    congestion_rent_eur: float
    social_welfare_eur: float


class MechanismBenchmarkSummary(BaseModel):
    """Side-by-side clearing mechanism comparison entry."""

    mechanism: P2PMechanismLiteral
    total_p2p_traded_kwh: float
    p2p_community_bill_eur: float
    community_bill_savings_eur: float
    community_bill_savings_pct: float
    total_social_welfare_eur: float
    total_platform_budget_surplus_eur: float
    p2p_self_sufficiency_pct: float
    savings_gini_index: float
    savings_jain_fairness_index: float
    mechanism_is_dsic: bool
    trade_reduced_periods: int


class P2PAuctionResponse(BaseModel):
    """Full LEC P2P double auction response."""

    model_config = ConfigDict(extra="ignore")

    mechanism: P2PMechanismLiteral
    horizon_periods: int
    dt_hours: float
    total_load_kwh: float
    total_generation_kwh: float
    total_behind_meter_self_consumption_kwh: float
    total_p2p_traded_kwh: float
    baseline_grid_import_kwh: float
    baseline_grid_export_kwh: float
    p2p_grid_import_kwh: float
    p2p_grid_export_kwh: float
    baseline_community_bill_eur: float
    p2p_community_bill_eur: float
    community_bill_savings_eur: float
    community_bill_savings_pct: float
    community_net_savings_including_platform_surplus_eur: float
    total_social_welfare_eur: float
    total_platform_budget_surplus_eur: float
    total_congestion_rent_eur: float
    baseline_self_sufficiency_pct: float
    p2p_self_sufficiency_pct: float
    self_sufficiency_gain_pct_pts: float
    local_trading_share_pct: float
    p2p_share_of_total_load_pct: float
    savings_gini_index: float
    savings_jain_fairness_index: float
    surplus_gini_index: float
    surplus_jain_fairness_index: float
    congested_periods: int
    trade_reduced_periods: int
    agent_summaries: list[P2PAgentSummary]
    invariants: P2PInvariants
    period_results: list[P2PPeriodResult] | None = None
    mechanism_comparison: list[MechanismBenchmarkSummary] | None = None
    hydrated_from_environment: HydratedEnvironmentProvenance | None = None


# ---------------------------------------------------------------------------
# Network Tariff Fairness & Cooperative Allocation schemas (kW units!)
# ---------------------------------------------------------------------------
class TariffCustomerInput(BaseModel):
    """Single feeder customer/prosumer profile in kW units."""

    model_config = STRICT_REQUEST_CONFIG

    customer_id: NonBlankStr
    label: str | None = Field(default=None, max_length=120)
    load_kw: list[NonNegativeFiniteFloat] = Field(..., min_length=4, max_length=720)
    pv_generation_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    bess_net_kw: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    is_prosumer: bool | None = None
    contracted_capacity_kw: NonNegativeFiniteFloat | None = None
    price_elasticity: FiniteFloat = Field(default=0.2, gt=0.0, le=10.0)
    marginal_cost_eur_per_kwh: NonNegativeFiniteFloat = 0.02
    annual_income_eur: FiniteFloat | None = Field(default=None, gt=0.0)


class CooperativeParamsInput(BaseModel):
    """Optional parameters for the exact coalition cost game c(S)."""

    model_config = STRICT_REQUEST_CONFIG

    capacity_rate_eur_per_kw: NonNegativeFiniteFloat | None = None
    import_rate_eur_per_kwh: NonNegativeFiniteFloat | None = None
    export_credit_eur_per_kwh: NonNegativeFiniteFloat | None = None
    fixed_coalition_cost_eur: NonNegativeFiniteFloat | None = None
    compute_nucleolus: bool = True


class TariffFairnessRequest(BaseModel):
    """Request payload for network tariff fairness and cooperative equity analysis."""

    model_config = STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    customers: list[TariffCustomerInput] = Field(..., min_length=2, max_length=50)
    dso_revenue_requirement_eur: NonNegativeFiniteFloat
    dt_hours: FiniteFloat = Field(default=1.0, gt=0.0, le=24.0)
    benchmark_tariff: TariffTypeLiteral = "coincident_peak_capacity"
    tariff_types: list[TariffTypeLiteral] | None = Field(
        default=None, min_length=1, max_length=6
    )
    coincident_peak_top_k: int = Field(default=1, ge=1, le=720)
    use_bidirectional_peak: bool = False
    two_part_fixed_share: FiniteFloat = Field(default=0.4, ge=0.0, le=1.0)
    fixed_charge_per_customer_eur: NonNegativeFiniteFloat | None = None
    two_part_residual_basis: TwoPartResidualBasisLiteral = "volumetric_net"
    ramsey_mode: RamseyModeLiteral = "harberger"
    ramsey_volume_basis: RamseyVolumeBasisLiteral = "volumetric_net"
    reference_price_eur_per_kwh: FiniteFloat | None = Field(default=None, gt=0.0)
    atkinson_epsilon: FiniteFloat = Field(default=0.5, gt=0.0, le=10.0)
    include_cooperative_allocation: bool | None = None
    cooperative_params: CooperativeParamsInput | None = None

    @model_validator(mode="after")
    def _validate_consistency(self) -> TariffFairnessRequest:
        if (
            self.include_cooperative_allocation is True
            and len(self.customers) > MAX_COOPERATIVE_CUSTOMERS
        ):
            raise ValueError(
                f"include_cooperative_allocation=True requires at most "
                f"{MAX_COOPERATIVE_CUSTOMERS} customers (got {len(self.customers)}); "
                "exact 2^N coalition enumeration is bounded to N <= 12"
            )

        horizon = len(self.customers[0].load_kw)
        if self.coincident_peak_top_k > horizon:
            raise ValueError(
                f"coincident_peak_top_k ({self.coincident_peak_top_k}) "
                f"must be <= horizon ({horizon})"
            )

        seen_ids: set[str] = set()
        for idx, cust in enumerate(self.customers):
            if cust.customer_id in seen_ids:
                raise ValueError(f"Duplicate customer_id {cust.customer_id!r}")
            seen_ids.add(cust.customer_id)
            if len(cust.load_kw) != horizon:
                raise ValueError(
                    f"customers[{idx}].load_kw length ({len(cust.load_kw)}) "
                    f"must match horizon ({horizon})"
                )
            if (
                cust.pv_generation_kw is not None
                and len(cust.pv_generation_kw) != horizon
            ):
                raise ValueError(
                    f"customers[{idx}].pv_generation_kw length "
                    f"({len(cust.pv_generation_kw)}) must match horizon ({horizon})"
                )
            if cust.bess_net_kw is not None and len(cust.bess_net_kw) != horizon:
                raise ValueError(
                    f"customers[{idx}].bess_net_kw length "
                    f"({len(cust.bess_net_kw)}) must match horizon ({horizon})"
                )

        if self.tariff_types is not None:
            deduped = list(dict.fromkeys(self.tariff_types))
            self.tariff_types = deduped
        return self


class TariffScorecardRow(BaseModel):
    """Multi-objective fairness, efficiency, and stability scorecard row."""

    tariff_type: TariffTypeLiteral
    revenue_adequate: bool
    revenue_residual_eur: float
    gini_coefficient: float
    jains_fairness_index: float
    theil_t_index: float
    atkinson_index: float
    kakwani_progressivity_index: float | None = None
    suits_progressivity_index: float | None = None
    regressivity_penalty: float
    cross_subsidy_to_prosumers_eur: float
    abs_cross_subsidy_eur: float
    cross_subsidy_pct_of_dso_revenue: float
    deadweight_loss_eur: float
    core_excess_penalty_eur: float
    is_in_core: bool | None = None
    is_pareto_optimal: bool


class TariffFairnessResponse(BaseModel):
    """Full network tariff fairness & cooperative equity response."""

    model_config = ConfigDict(extra="ignore")

    dso_revenue_requirement_eur: float
    benchmark_tariff: TariffTypeLiteral
    all_revenue_adequate: bool
    tariffs: dict[str, dict[str, Any]]
    scorecard: list[TariffScorecardRow]
    pareto_objectives: list[str]
    pareto_frontier: list[str]
    dominated_tariffs: list[str]
    cooperative_allocation: dict[str, Any] | None = None
    customer_labels: dict[str, str] = Field(default_factory=dict)
    hydrated_from_environment: HydratedEnvironmentProvenance | None = None
