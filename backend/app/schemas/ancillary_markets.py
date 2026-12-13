"""Pydantic v2 request and response schemas for Multi-Market Ancillary Services & VPP Prequalification."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import (
    FiniteFloat,
    NonBlankStr,
    NonNegativeFiniteFloat,
)

STRICT_FORBID_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

RevenueStackPresetId = Literal[
    "se_bengtsfors_3500kwh_fcr_afrr",
    "nl_commercial_bess_fcr_peak",
    "be_lec_bess_afrr_mfrr",
]

PortfolioPresetId = Literal[
    "se_bengtsfors_mixed_vpp",
    "nl_commercial_flex_pool",
    "be_lec_aggregated_ders",
]

VppAssetType = Literal[
    "bess",
    "flexible_load",
    "chp",
    "genset",
    "pv_curtailable",
    "wind_curtailable",
    "ev_fleet",
    "heat_pump",
]

CountryCode = Literal["NL", "SE", "BE"]

RevenueStackDataSource = Literal[
    "database_bess_with_market_prices",
    "database_environment_fallback_bess",
    "user_supplied",
    "sample_preset",
]

PortfolioDataSource = Literal[
    "database_assets_with_entsoe_defaults",
    "user_supplied",
    "sample_preset",
]


# ---------------------------------------------------------------------------
# Revenue Stacking Request & Response Schemas
# ---------------------------------------------------------------------------


class BessStackSpec(BaseModel):
    """BESS technical parameters for ENTSO-E multi-market ancillary service stacking."""

    model_config = STRICT_FORBID_CONFIG

    energy_capacity_kwh: float = Field(gt=0.0, le=1_000_000.0, allow_inf_nan=False)
    p_charge_max_kw: float = Field(ge=0.0, le=500_000.0, allow_inf_nan=False)
    p_discharge_max_kw: float = Field(ge=0.0, le=500_000.0, allow_inf_nan=False)
    soc_min_fraction: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    soc_max_fraction: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    soc_initial_fraction: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )
    soc_min_kwh: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    soc_max_kwh: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    soc_initial_kwh: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0, allow_inf_nan=False)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0, allow_inf_nan=False)
    grid_import_limit_kw: NonNegativeFiniteFloat | None = None
    grid_export_limit_kw: NonNegativeFiniteFloat | None = None

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> BessStackSpec:
        if self.soc_min_kwh is not None and self.soc_min_fraction is not None:
            raise ValueError("Provide either soc_min_kwh or soc_min_fraction, not both")
        if self.soc_max_kwh is not None and self.soc_max_fraction is not None:
            raise ValueError("Provide either soc_max_kwh or soc_max_fraction, not both")
        if self.soc_initial_kwh is not None and self.soc_initial_fraction is not None:
            raise ValueError(
                "Provide either soc_initial_kwh or soc_initial_fraction, not both"
            )

        cap = self.energy_capacity_kwh
        soc_min = (
            self.soc_min_kwh
            if self.soc_min_kwh is not None
            else (
                self.soc_min_fraction * cap
                if self.soc_min_fraction is not None
                else 0.10 * cap
            )
        )
        soc_max = (
            self.soc_max_kwh
            if self.soc_max_kwh is not None
            else (
                self.soc_max_fraction * cap
                if self.soc_max_fraction is not None
                else 0.90 * cap
            )
        )
        if soc_min > cap or soc_max > cap:
            raise ValueError("SoC bounds in kWh must not exceed energy_capacity_kwh")
        if soc_min > soc_max:
            raise ValueError(
                f"soc_min ({soc_min:.2f} kWh) must be <= soc_max ({soc_max:.2f} kWh)"
            )

        soc_init = (
            self.soc_initial_kwh
            if self.soc_initial_kwh is not None
            else (
                self.soc_initial_fraction * cap
                if self.soc_initial_fraction is not None
                else 0.5 * (soc_min + soc_max)
            )
        )
        if not (soc_min - 1e-9 <= soc_init <= soc_max + 1e-9):
            raise ValueError(
                f"soc_initial ({soc_init:.2f} kWh) must lie within "
                f"[{soc_min:.2f}, {soc_max:.2f}] kWh"
            )
        return self


class RevenueStackRequest(BaseModel):
    """Input payload for POST /api/v1/ancillary-markets/revenue-stack."""

    model_config = STRICT_FORBID_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    sample_preset: RevenueStackPresetId | None = None
    country: CountryCode | None = None
    horizon_steps: int = Field(default=24, ge=4, le=720)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0, allow_inf_nan=False)
    bess: BessStackSpec | None = None

    enable_fcr: bool = True
    enable_afrr: bool = True
    enable_mfrr: bool = True
    enable_da: bool = True
    enable_peak_shaving: bool | None = None
    enable_ler_recovery: bool = True

    fcr_ler_duration_h: float = Field(default=0.5, ge=0.0, le=4.0, allow_inf_nan=False)
    afrr_reserve_h: float = Field(default=0.25, ge=0.0, le=4.0, allow_inf_nan=False)
    mfrr_reserve_h: float = Field(default=0.25, ge=0.0, le=4.0, allow_inf_nan=False)
    fcr_block_hours: float = Field(default=4.0, gt=0.0, le=24.0, allow_inf_nan=False)
    enforce_fcr_blocks: bool = True
    min_bid_kw: NonNegativeFiniteFloat = 0.0
    degradation_eur_per_kwh: float = Field(
        default=0.015, ge=0.0, le=10.0, allow_inf_nan=False
    )
    non_delivery_penalty_eur_per_kwh: float = Field(
        default=0.50, ge=0.0, le=100.0, allow_inf_nan=False
    )
    capacity_tariff_eur_per_kw: NonNegativeFiniteFloat | None = None
    peak_threshold_kw: NonNegativeFiniteFloat | None = None

    # Optional custom market & load series (lengths must match horizon_steps)
    da_price_eur_per_mwh: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    fcr_capacity_eur_per_mw_h: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    afrr_up_capacity_eur_per_mw_h: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    afrr_down_capacity_eur_per_mw_h: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    mfrr_up_capacity_eur_per_mw_h: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    mfrr_down_capacity_eur_per_mw_h: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    afrr_up_energy_eur_per_mwh: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    afrr_down_energy_eur_per_mwh: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    mfrr_up_energy_eur_per_mwh: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    mfrr_down_energy_eur_per_mwh: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    site_load_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    fcr_activation_frac: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    afrr_up_activation_frac: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    afrr_down_activation_frac: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    mfrr_up_activation_frac: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )
    mfrr_down_activation_frac: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=720
    )

    @model_validator(mode="after")
    def _validate_blocks_and_series(self) -> RevenueStackRequest:
        if self.enforce_fcr_blocks:
            raw_steps = self.fcr_block_hours / self.dt_hours
            rounded = round(raw_steps)
            if rounded < 1 or not math.isclose(
                raw_steps, float(rounded), rel_tol=1e-9, abs_tol=1e-9
            ):
                raise ValueError(
                    f"fcr_block_hours ({self.fcr_block_hours}) must be a positive "
                    f"integer multiple of dt_hours ({self.dt_hours})"
                )

        series_fields = (
            "da_price_eur_per_mwh",
            "fcr_capacity_eur_per_mw_h",
            "afrr_up_capacity_eur_per_mw_h",
            "afrr_down_capacity_eur_per_mw_h",
            "mfrr_up_capacity_eur_per_mw_h",
            "mfrr_down_capacity_eur_per_mw_h",
            "afrr_up_energy_eur_per_mwh",
            "afrr_down_energy_eur_per_mwh",
            "mfrr_up_energy_eur_per_mwh",
            "mfrr_down_energy_eur_per_mwh",
            "site_load_kw",
            "fcr_activation_frac",
            "afrr_up_activation_frac",
            "afrr_down_activation_frac",
            "mfrr_up_activation_frac",
            "mfrr_down_activation_frac",
        )
        supplied_lengths: dict[str, int] = {}
        for field_name in series_fields:
            series = getattr(self, field_name)
            if series is not None:
                supplied_lengths[field_name] = len(series)

        if supplied_lengths:
            unique_lengths = set(supplied_lengths.values())
            if len(unique_lengths) > 1:
                raise ValueError(
                    f"All supplied time series must share the same length: {supplied_lengths}"
                )
            series_len = next(iter(unique_lengths))
            if (
                "horizon_steps" in self.model_fields_set
                and self.horizon_steps != series_len
            ):
                raise ValueError(
                    f"horizon_steps ({self.horizon_steps}) must match supplied series length ({series_len})"
                )
            self.horizon_steps = series_len

        if self.fcr_activation_frac is not None:
            for idx, val in enumerate(self.fcr_activation_frac):
                if val < -1.0 or val > 1.0:
                    raise ValueError(
                        f"fcr_activation_frac[{idx}] must be in [-1.0, 1.0]"
                    )
        for frac_field in (
            "afrr_up_activation_frac",
            "afrr_down_activation_frac",
            "mfrr_up_activation_frac",
            "mfrr_down_activation_frac",
        ):
            seq = getattr(self, frac_field)
            if seq is not None:
                for idx, val in enumerate(seq):
                    if val > 1.0:
                        raise ValueError(f"{frac_field}[{idx}] must be in [0.0, 1.0]")

        return self


class BessSummary(BaseModel):
    """Normalized BESS parameters (in kWh / kW) used by the ancillary stacking solver."""

    energy_capacity_kwh: float
    p_charge_max_kw: float
    p_discharge_max_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    soc_initial_kwh: float
    eta_charge: float
    eta_discharge: float
    grid_import_limit_kw: float | None = None
    grid_export_limit_kw: float | None = None
    fcr_ler_duration_h: float
    fcr_block_hours: float
    strategy_mode: str


class FeasibilitySummary(BaseModel):
    """Reserve headroom, FCR Cooperation LER SoC, and block feasibility summary."""

    feasible: bool
    total_violations: int
    power_up_violations: int
    power_down_violations: int
    soc_up_violations: int
    soc_down_violations: int
    block_constancy_violations: int
    min_bid_violations: int
    min_power_up_margin_kw: float
    min_power_down_margin_kw: float
    min_soc_up_margin_kwh: float
    min_soc_down_margin_kwh: float


class SimulationSummary(BaseModel):
    """Physical activation and energy conservation summary."""

    soc_initial_kwh: float
    soc_final_kwh: float
    total_charge_kwh: float
    total_discharge_kwh: float
    total_throughput_kwh: float
    requested_activation_kwh: float
    delivered_activation_kwh: float
    shortfall_activation_kwh: float
    soc_balance_residual_kwh: float


class RevenueStackTimeseries(BaseModel):
    """Per-step allocated power, SoC, LER headroom envelope, and price signals."""

    step_labels: list[str]
    p_fcr_kw: list[float]
    p_afrr_up_kw: list[float]
    p_afrr_down_kw: list[float]
    p_mfrr_up_kw: list[float]
    p_mfrr_down_kw: list[float]
    p_da_kw: list[float]
    p_peak_shave_kw: list[float]
    soc_kwh: list[float]
    ler_soc_lower_kwh: list[float]
    ler_soc_upper_kwh: list[float]
    da_price_eur_per_mwh: list[float]
    fcr_capacity_eur_per_mw_h: list[float]
    site_load_kw: list[float] | None = None


class RevenueStackResponse(BaseModel):
    """Response payload for POST /api/v1/ancillary-markets/revenue-stack."""

    data_source: RevenueStackDataSource
    preset_id: str | None = None
    environment_id: int | None = None
    environment_name: str | None = None
    country: str
    n_steps: int
    dt_hours: float
    bess_summary: BessSummary

    feasible: bool
    energy_reconciled: bool
    revenue_reconciled: bool
    availability_factor: float

    fcr_capacity_eur: float
    afrr_capacity_eur: float
    afrr_energy_eur: float
    mfrr_capacity_eur: float
    mfrr_energy_eur: float
    da_arbitrage_eur: float
    ler_recovery_energy_eur: float
    peak_shaving_savings_eur: float
    gross_revenue_eur: float
    non_delivery_penalty_eur: float
    degradation_cost_eur: float
    total_costs_eur: float
    net_value_eur: float

    da_only_da_arbitrage_eur: float
    da_only_degradation_cost_eur: float
    da_only_net_value_eur: float
    stacking_uplift_eur: float
    stacking_uplift_pct: float | None = None

    feasibility: FeasibilitySummary
    simulation_summary: SimulationSummary
    timeseries: RevenueStackTimeseries
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Portfolio Firm Capacity & ENTSO-E Prequalification Schemas
# ---------------------------------------------------------------------------


class VppAssetInput(BaseModel):
    """Single DER asset specification for aggregated portfolio firm-capacity evaluation."""

    model_config = STRICT_FORBID_CONFIG

    asset_id: NonBlankStr = Field(max_length=120)
    asset_type: VppAssetType
    p_max_kw: float = Field(ge=0.0, le=500_000.0, allow_inf_nan=False)
    availability_prob: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    ramp_kw_per_min: float = Field(ge=0.0, le=5_000_000.0, allow_inf_nan=False)
    response_time_s: float = Field(ge=0.0, le=86_400.0, allow_inf_nan=False)
    max_duration_hours: float = Field(ge=0.0, le=168.0, allow_inf_nan=False)
    marginal_activation_cost_eur_per_kwh: FiniteFloat
    co2_kg_per_kwh: NonNegativeFiniteFloat = 0.0
    label: str | None = Field(default=None, max_length=160)


class ProductSpecOverride(BaseModel):
    """Optional override for ENTSO-E balancing product prequalification gates."""

    model_config = STRICT_FORBID_CONFIG

    max_response_time_s: NonNegativeFiniteFloat | None = None
    full_activation_time_s: NonNegativeFiniteFloat | None = None
    min_duration_hours: NonNegativeFiniteFloat | None = None
    min_bid_kw: NonNegativeFiniteFloat | None = None


class PortfolioPrequalificationRequest(BaseModel):
    """Input payload for POST /api/v1/ancillary-markets/portfolio-prequalification."""

    model_config = STRICT_FORBID_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    sample_preset: PortfolioPresetId | None = None
    assets: list[VppAssetInput] | None = Field(
        default=None, min_length=1, max_length=100
    )
    confidence_level: float = Field(default=0.95, gt=0.0, lt=1.0, allow_inf_nan=False)
    product_specs: dict[str, ProductSpecOverride] | None = None
    activation_request_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=1, max_length=720
    )
    run_sample_activation: bool = False
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0, allow_inf_nan=False)
    activation_price_eur_per_kwh: FiniteFloat = 0.18
    capacity_price_eur_per_kw_h: NonNegativeFiniteFloat = 0.015
    penalty_eur_per_kwh: NonNegativeFiniteFloat = 0.50
    contracted_capacity_kw: NonNegativeFiniteFloat | None = None
    enforce_ramp_limits: bool = True
    enforce_energy_limits: bool = True

    @model_validator(mode="after")
    def _validate_unique_asset_ids(self) -> PortfolioPrequalificationRequest:
        if self.assets is not None:
            seen: set[str] = set()
            for asset in self.assets:
                if asset.asset_id in seen:
                    raise ValueError(f"Duplicate asset_id detected: {asset.asset_id!r}")
                seen.add(asset.asset_id)
        return self


class ExcludedAssetNote(BaseModel):
    """DB asset excluded from electrical balancing portfolio with transparent reason."""

    asset_id: str
    name: str
    asset_type: str
    reason: str


class AssetFirmBreakdown(BaseModel):
    """Per-asset contribution to expected and standalone firm capacity."""

    asset_id: str
    asset_type: str
    p_max_kw: float
    availability_prob: float
    expected_kw: float
    standalone_firm_kw: float


class FirmCapacityResult(BaseModel):
    """Exact Poisson-Binomial / conservative DP firm capacity & N-1/N-2 metrics."""

    asset_count: int
    stochastic_asset_count: int
    confidence_level: float
    method: str
    quantization_bins: int | None = None
    total_installed_kw: float
    expected_capacity_kw: float
    capacity_std_kw: float
    firm_capacity_kw: float
    achieved_confidence: float
    firm_capacity_ratio: float
    standalone_firm_capacity_sum_kw: float
    pooling_gain_kw: float
    n_minus_1_kw: float
    n_minus_2_kw: float
    asset_breakdown: list[AssetFirmBreakdown]


class AssetProductScreening(BaseModel):
    """Per-asset deliverability and bottleneck diagnostics for one ENTSO-E product."""

    asset_id: str
    asset_type: str
    p_max_kw: float
    deliverable_kw: float
    eligible: bool
    ramp_limited: bool
    bottlenecks: list[str]
    primary_bottleneck: str | None = None


class ProductSpecSummary(BaseModel):
    """ENTSO-E balancing product technical requirements."""

    max_response_time_s: float
    full_activation_time_s: float
    min_duration_hours: float
    min_bid_kw: float


class ProductPrequalificationResult(BaseModel):
    """Portfolio prequalification outcome for a single ENTSO-E product (FCR/aFRR/mFRR)."""

    product: str
    spec: ProductSpecSummary
    method: str
    total_installed_kw: float
    deliverable_capacity_kw: float
    expected_deliverable_kw: float
    firm_capacity_kw: float
    achieved_confidence: float
    n_minus_1_kw: float
    n_minus_2_kw: float
    min_bid_kw: float
    meets_min_bid: bool
    prequalified: bool
    prequalified_capacity_kw: float
    eligible_asset_count: int
    ineligible_asset_count: int
    bottlenecks: list[str]
    primary_bottleneck: str | None = None
    asset_results: list[AssetProductScreening]


class PrequalificationResult(BaseModel):
    """Cross-product ENTSO-E prequalification screening summary."""

    confidence_level: float
    asset_count: int
    products: dict[str, ProductPrequalificationResult]
    prequalified_products: list[str]
    max_prequalified_capacity_kw: float


class DispatchStrategyReport(BaseModel):
    """Financial and physical activation dispatch metrics for one strategy."""

    delivered_energy_kwh: float
    shortfall_energy_kwh: float
    delivery_rate: float
    capacity_revenue_eur: float
    activation_revenue_eur: float
    activation_cost_eur: float
    non_delivery_penalty_eur: float
    total_cost_and_penalty_eur: float
    net_profit_eur: float
    co2_emissions_kg: float
    max_conservation_error_kw: float
    per_asset_delivered_kwh: dict[str, float]
    per_asset_activation_cost_eur: dict[str, float]
    delivered_kw: list[float] | None = None
    shortfall_kw: list[float] | None = None


class DispatchComparison(BaseModel):
    """Merit-order vs equal-pro-rata baseline delta metrics."""

    activation_cost_savings_eur: float
    shortfall_reduction_kwh: float
    total_cost_and_penalty_savings_eur: float
    net_profit_gain_eur: float
    co2_delta_kg: float


class VppDispatchResult(BaseModel):
    """Activation dispatch simulation comparing merit-order against pro-rata baseline."""

    step_count: int
    step_hours: float
    horizon_hours: float
    event_count: int
    contracted_capacity_kw: float
    requested_energy_kwh: float
    activation_request_kw: list[float]
    merit_order: DispatchStrategyReport
    pro_rata: DispatchStrategyReport
    comparison: DispatchComparison


class PortfolioPrequalificationResponse(BaseModel):
    """Response payload for POST /api/v1/ancillary-markets/portfolio-prequalification."""

    data_source: PortfolioDataSource
    preset_id: str | None = None
    environment_id: int | None = None
    environment_name: str | None = None
    country: str | None = None
    included_assets: list[VppAssetInput]
    excluded_assets: list[ExcludedAssetNote] = Field(default_factory=list)
    firm_capacity: FirmCapacityResult
    prequalification: PrequalificationResult
    dispatch: VppDispatchResult | None = None
    notes: list[str] = Field(default_factory=list)
