"""Pydantic v2 request and response schemas for EU Clean-Energy Compliance Studio."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import (
    FiniteFloat,
    NonBlankStr,
    NonNegativeFiniteFloat,
)

STRICT_COMPLIANCE_REQUEST_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

SriMethodLiteral = Literal["A", "B"]
SriBuildingTypeLiteral = Literal["non_residential", "residential"]
SriClimateZoneLiteral = Literal[
    "western_europe",
    "northern_europe",
    "central_europe",
    "southern_europe",
    "eastern_europe",
]
EpbdBuildingCategoryLiteral = Literal[
    "new_public_non_residential",
    "new_non_residential",
    "existing_public_non_residential",
    "existing_non_residential",
    "major_renovation_non_residential",
    "new_residential",
    "existing_residential",
    "major_renovation_residential",
]
EpbdPresetLiteral = Literal["nl_campus", "se_office", "be_industrial"]
HourlyGooPresetLiteral = Literal[
    "nl_campus_247",
    "se_nordic_247",
    "be_industrial_247",
]
PpaHedgePresetLiteral = Literal[
    "pap_ppa",
    "baseload_ppa",
    "two_way_cfd_collar",
    "multi_contract_overlay",
]
PpaContractTypeLiteral = Literal[
    "pay_as_produced",
    "baseload",
    "shaped",
    "pay_as_nominated",
]
PpaNegativePriceRuleLiteral = Literal[
    "none",
    "zero_floor",
    "suspend_on_streak",
    "curtail_on_negative",
]
HedgeTypeLiteral = Literal["ppa", "two_way_cfd"]


# ---------------------------------------------------------------------------
# Shared Environment Hydration Metadata
# ---------------------------------------------------------------------------


class EnvironmentHydrationInfo(BaseModel):
    """Metadata describing how a persisted DB environment was hydrated."""

    environment_id: int
    environment_name: str
    country: str
    bidding_zone: str
    building_count: int
    total_floor_area_m2: float
    solar_pv_kw: float
    solar_pv_mw: float
    battery_power_kw: float
    battery_power_mw: float
    battery_energy_kwh: float
    battery_energy_mwh: float
    ev_charger_count: int
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. EU SRI Catalogue
# ---------------------------------------------------------------------------


class SriServiceCatalogItem(BaseModel):
    """Single EU 2020/2155 SRI service definition."""

    service_id: str
    domain: str
    name: str
    method_a: bool
    max_level: int
    level_scores: list[dict[str, int]]


class SriCatalogueResponse(BaseModel):
    """Response for GET /api/v1/clean-energy-compliance/sri-catalogue."""

    method: SriMethodLiteral
    service_count: int
    domains: list[str]
    impact_criteria: list[str]
    services: dict[str, SriServiceCatalogItem]


# ---------------------------------------------------------------------------
# 2. EPBD 2024/1275 SRI & Retrofit Assessment
# ---------------------------------------------------------------------------


class SriServiceStateInput(BaseModel):
    """Explicit functionality level and applicability state for an SRI service."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    level: int = Field(default=0, ge=0, le=5)
    applicable: bool = True


class SriConfigInput(BaseModel):
    """SRI scoring input configuration."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    method: SriMethodLiteral = "A"
    country: NonBlankStr = Field(default="NL", min_length=2, max_length=16)
    building_type: SriBuildingTypeLiteral = "non_residential"
    climate_zone: SriClimateZoneLiteral | None = None
    service_states: dict[str, int | SriServiceStateInput] = Field(default_factory=dict)
    excluded_domains: list[str] = Field(default_factory=list, max_length=9)


class EpbdComplianceInput(BaseModel):
    """EPBD 2024/1275 Art. 10/11/13/14 compliance screening inputs."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    country: NonBlankStr | None = Field(default=None, min_length=2, max_length=16)
    building_category: EpbdBuildingCategoryLiteral = "existing_non_residential"
    assessment_year: int = Field(default=2026, ge=2020, le=2100)
    useful_floor_area_m2: float = Field(default=1000.0, gt=0.0, allow_inf_nan=False)
    hvac_rated_output_kw: NonNegativeFiniteFloat = 0.0
    has_bacs: bool | None = None
    has_automatic_hydronic_balancing: bool | None = None
    is_solar_ready: bool = False
    has_solar_installation: bool = False
    installed_solar_kwp: NonNegativeFiniteFloat = 0.0
    parking_spaces: int = Field(default=0, ge=0)
    ev_charging_points: int = Field(default=0, ge=0)
    ev_pre_cabled_spaces: int = Field(default=0, ge=0)
    ev_ducting_spaces: int = Field(default=0, ge=0)
    is_office_building: bool = False
    on_site_fossil_co2_kg_per_m2_yr: NonNegativeFiniteFloat = 0.0
    total_primary_energy_kwh_per_m2_yr: NonNegativeFiniteFloat = 55.0
    nzeb_primary_energy_threshold_kwh_per_m2_yr: float | None = Field(
        default=None, gt=0.0, allow_inf_nan=False
    )
    zeb_primary_energy_threshold_kwh_per_m2_yr: float | None = Field(
        default=None, gt=0.0, allow_inf_nan=False
    )


class SriRetrofitPackageInput(BaseModel):
    """Single smart-building retrofit upgrade package."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    package_id: NonBlankStr = Field(..., max_length=64)
    name: NonBlankStr | None = Field(default=None, max_length=160)
    capex_eur: NonNegativeFiniteFloat
    annual_energy_savings_eur: NonNegativeFiniteFloat = 0.0
    service_upgrades: dict[str, int] = Field(..., min_length=1)


class SriRetrofitsInput(BaseModel):
    """Retrofit candidate packages and optional capital budget."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    packages: list[SriRetrofitPackageInput] = Field(..., min_length=1, max_length=24)
    budget_eur: NonNegativeFiniteFloat | None = None


class EpbdSriRequest(BaseModel):
    """Request payload for POST /api/v1/clean-energy-compliance/epbd-sri."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    preset: EpbdPresetLiteral | None = None
    environment_id: int | None = Field(default=None, ge=1)
    sri: SriConfigInput | None = None
    epbd_compliance: EpbdComplianceInput | None = None
    retrofits: SriRetrofitsInput | None = None
    budget_eur_override: NonNegativeFiniteFloat | None = None
    assessment_year_override: int | None = Field(default=None, ge=2020, le=2100)


class EpbdSriSummary(BaseModel):
    """Executive summary returned by EPBD/SRI assessment."""

    sri_pct: float
    sri_class: str
    epbd_overall_compliant: bool | None
    recommended_retrofit_ids: list[str]
    post_retrofit_sri_pct: float | None
    post_retrofit_sri_class: str | None


class EpbdSriResponse(BaseModel):
    """Response payload for POST /api/v1/clean-energy-compliance/epbd-sri."""

    preset_used: str | None
    is_sample: bool
    hydration: EnvironmentHydrationInfo | None = None
    sri: dict[str, Any]
    epbd_compliance: dict[str, Any] | None
    retrofit_optimization: dict[str, Any] | None
    summary: EpbdSriSummary


# ---------------------------------------------------------------------------
# 3. 24/7 Hourly GoO / CFE Corporate Portfolio Matching
# ---------------------------------------------------------------------------


class GooLoadSiteInput(BaseModel):
    """Corporate electricity load site in MW."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    site_id: NonBlankStr = Field(..., max_length=64)
    bidding_zone: NonBlankStr = Field(..., max_length=16)
    load_mw: list[NonNegativeFiniteFloat] = Field(..., min_length=24, max_length=720)


class GooRenewableAssetInput(BaseModel):
    """Contracted renewable generation asset in MW."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    asset_id: NonBlankStr = Field(..., max_length=64)
    bidding_zone: NonBlankStr = Field(..., max_length=16)
    generation_mw: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=24, max_length=720
    )
    technology: NonBlankStr = Field(default="solar_pv", max_length=48)
    additional: bool = True
    direct_connection: bool = False
    ppa_price_eur_mwh: NonNegativeFiniteFloat = 55.0


class GooMarketInput(BaseModel):
    """Wholesale market, residual mix, carbon price, and GoO shortfall parameters."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    wholesale_price_eur_mwh: FiniteFloat | list[FiniteFloat] = 85.0
    export_price_eur_mwh: FiniteFloat | list[FiniteFloat] | None = None
    residual_mix_gco2_kwh: (
        NonNegativeFiniteFloat
        | list[NonNegativeFiniteFloat]
        | dict[str, NonNegativeFiniteFloat]
        | None
    ) = None
    carbon_price_eur_tco2: NonNegativeFiniteFloat = 80.0
    goo_shortfall_penalty_eur_mwh: NonNegativeFiniteFloat = 15.0


class GooStorageInput(BaseModel):
    """Co-located or virtual BESS / P2X flexibility buffer in MW / MWh."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    bidding_zone: NonBlankStr | None = Field(default=None, max_length=16)
    energy_capacity_mwh: NonNegativeFiniteFloat
    min_soc_mwh: NonNegativeFiniteFloat = 0.0
    initial_soc_mwh: NonNegativeFiniteFloat | None = None
    max_charge_mw: NonNegativeFiniteFloat
    max_discharge_mw: NonNegativeFiniteFloat
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0, allow_inf_nan=False)
    discharge_efficiency: float = Field(
        default=0.95, gt=0.0, le=1.0, allow_inf_nan=False
    )
    retention_per_step: float = Field(default=1.0, ge=0.0, le=1.0, allow_inf_nan=False)
    throughput_cost_eur_mwh: NonNegativeFiniteFloat = 2.0
    annualized_capex_eur: NonNegativeFiniteFloat = 0.0
    renewable_only_charging: bool = True

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> GooStorageInput:
        if self.min_soc_mwh > self.energy_capacity_mwh:
            raise ValueError("storage.min_soc_mwh cannot exceed energy_capacity_mwh")
        if self.initial_soc_mwh is not None and not (
            self.min_soc_mwh <= self.initial_soc_mwh <= self.energy_capacity_mwh
        ):
            raise ValueError(
                "storage.initial_soc_mwh must lie within [min_soc_mwh, energy_capacity_mwh]"
            )
        return self


class GooComplianceInput(BaseModel):
    """24/7 CFE and EU RFNBO compliance thresholds."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    target_cfe_score: float = Field(default=0.90, ge=0.0, le=1.0, allow_inf_nan=False)
    require_bidding_zone_match: bool = True
    require_additionality: bool = True
    rfnbo_temporal_mode: Literal["hourly", "monthly"] = "hourly"
    rfnbo_target_score: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )


class HourlyGooRequest(BaseModel):
    """Request payload for POST /api/v1/clean-energy-compliance/hourly-goo."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    preset: HourlyGooPresetLiteral | None = None
    environment_id: int | None = Field(default=None, ge=1)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0, allow_inf_nan=False)
    horizon_hours: int = Field(default=168, ge=24, le=720)
    load_sites: list[GooLoadSiteInput] | None = Field(
        default=None, min_length=1, max_length=20
    )
    renewable_assets: list[GooRenewableAssetInput] | None = Field(
        default=None, max_length=20
    )
    market: GooMarketInput | None = None
    storage: GooStorageInput | None = None
    disable_storage: bool = False
    compliance: GooComplianceInput | None = None
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_series_alignment(self) -> HourlyGooRequest:
        if self.load_sites is not None:
            horizon = len(self.load_sites[0].load_mw)
            for idx, site in enumerate(self.load_sites):
                if len(site.load_mw) != horizon:
                    raise ValueError(
                        f"load_sites[{idx}].load_mw length ({len(site.load_mw)}) "
                        f"must match horizon ({horizon})"
                    )
            if self.renewable_assets is not None:
                for idx, asset in enumerate(self.renewable_assets):
                    if len(asset.generation_mw) != horizon:
                        raise ValueError(
                            f"renewable_assets[{idx}].generation_mw length "
                            f"({len(asset.generation_mw)}) must match horizon ({horizon})"
                        )
            if self.market is not None:
                if (
                    isinstance(self.market.wholesale_price_eur_mwh, list)
                    and len(self.market.wholesale_price_eur_mwh) != horizon
                ):
                    raise ValueError(
                        "market.wholesale_price_eur_mwh series length must match horizon"
                    )
                if (
                    isinstance(self.market.export_price_eur_mwh, list)
                    and len(self.market.export_price_eur_mwh) != horizon
                ):
                    raise ValueError(
                        "market.export_price_eur_mwh series length must match horizon"
                    )
                if (
                    isinstance(self.market.residual_mix_gco2_kwh, list)
                    and len(self.market.residual_mix_gco2_kwh) != horizon
                ):
                    raise ValueError(
                        "market.residual_mix_gco2_kwh series length must match horizon"
                    )
        return self


class HourlyGooResponse(BaseModel):
    """Response payload for POST /api/v1/clean-energy-compliance/hourly-goo."""

    preset_used: str | None
    is_sample: bool
    hydration: EnvironmentHydrationInfo | None = None
    horizon_steps: int
    dt_hours: float
    portfolio: dict[str, Any]
    accounting: dict[str, Any]
    economics: dict[str, Any]
    storage_dispatch: dict[str, Any]
    compliance: dict[str, Any]
    timeseries: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# 4. PPA & EU EMD 2024/1711 Two-Way CfD Hedge Risk
# ---------------------------------------------------------------------------


class PpaHedgeContractItem(BaseModel):
    """Single PPA or Two-Way CfD contract leg inside a multi-contract overlay."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    hedge_type: HedgeTypeLiteral = "ppa"
    strike_eur_per_mwh: FiniteFloat
    contract_type: PpaContractTypeLiteral | None = None
    hedge_ratio: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    baseload_mw: NonNegativeFiniteFloat | None = None
    contracted_mw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=24, max_length=720
    )
    nominated_mw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=24, max_length=720
    )
    negative_price_rule: PpaNegativePriceRuleLiteral | None = None
    negative_price_threshold_eur_per_mwh: FiniteFloat | None = None
    suspension_streak_hours: float | None = Field(
        default=None, gt=0.0, allow_inf_nan=False
    )
    collar_low_eur_per_mwh: FiniteFloat | None = None
    collar_high_eur_per_mwh: FiniteFloat | None = None
    negative_price_suspension_hours: float | None = Field(
        default=None, gt=0.0, allow_inf_nan=False
    )
    imbalance_short_eur_per_mwh: FiniteFloat | list[FiniteFloat] | None = None
    imbalance_long_eur_per_mwh: FiniteFloat | list[FiniteFloat] | None = None

    @model_validator(mode="after")
    def _validate_contract_leg(self) -> PpaHedgeContractItem:
        if self.hedge_type == "two_way_cfd":
            low = (
                self.collar_low_eur_per_mwh
                if self.collar_low_eur_per_mwh is not None
                else self.strike_eur_per_mwh
            )
            high = (
                self.collar_high_eur_per_mwh
                if self.collar_high_eur_per_mwh is not None
                else self.strike_eur_per_mwh
            )
            if not (low <= self.strike_eur_per_mwh <= high):
                raise ValueError(
                    "Collar bounds must satisfy collar_low <= strike <= collar_high"
                )
        elif self.contract_type is None:
            raise ValueError("'contract_type' is required when hedge_type is 'ppa'")
        return self


class PpaHedgeRequest(BaseModel):
    """Request payload for POST /api/v1/clean-energy-compliance/ppa-hedge."""

    model_config = STRICT_COMPLIANCE_REQUEST_CONFIG

    preset: PpaHedgePresetLiteral | None = None
    environment_id: int | None = Field(default=None, ge=1)
    horizon_hours: int = Field(default=168, ge=24, le=720)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0, allow_inf_nan=False)
    generation_mw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=24, max_length=720
    )
    generation_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=24, max_length=720
    )
    spot_price_eur_per_mwh: list[FiniteFloat] | None = Field(
        default=None, min_length=24, max_length=720
    )
    hedge_type: HedgeTypeLiteral | None = None
    strike_eur_per_mwh: FiniteFloat | None = None
    contract_type: PpaContractTypeLiteral | None = None
    hedge_ratio: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    baseload_mw: NonNegativeFiniteFloat | None = None
    contracted_mw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=24, max_length=720
    )
    nominated_mw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=24, max_length=720
    )
    negative_price_rule: PpaNegativePriceRuleLiteral | None = None
    negative_price_threshold_eur_per_mwh: FiniteFloat | None = None
    suspension_streak_hours: float | None = Field(
        default=None, gt=0.0, allow_inf_nan=False
    )
    collar_low_eur_per_mwh: FiniteFloat | None = None
    collar_high_eur_per_mwh: FiniteFloat | None = None
    negative_price_suspension_hours: float | None = Field(
        default=None, gt=0.0, allow_inf_nan=False
    )
    imbalance_short_eur_per_mwh: FiniteFloat | list[FiniteFloat] | None = None
    imbalance_long_eur_per_mwh: FiniteFloat | list[FiniteFloat] | None = None
    contracts: list[PpaHedgeContractItem] | None = Field(
        default=None, min_length=1, max_length=20
    )
    bucket_steps: int | None = Field(default=None, ge=1, le=720)
    confidence_level: float = Field(default=0.95, gt=0.0, lt=1.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_hedge_payload(self) -> PpaHedgeRequest:
        if self.generation_mw is not None and self.generation_kw is not None:
            raise ValueError(
                "Provide either 'generation_mw' or 'generation_kw', never both"
            )

        gen_series = (
            self.generation_mw if self.generation_mw is not None else self.generation_kw
        )
        if gen_series is not None:
            if self.spot_price_eur_per_mwh is None and self.preset is None:
                raise ValueError(
                    "'spot_price_eur_per_mwh' is required when custom generation series is provided"
                )
            if self.spot_price_eur_per_mwh is not None and len(
                self.spot_price_eur_per_mwh
            ) != len(gen_series):
                raise ValueError(
                    "'spot_price_eur_per_mwh' length must match generation series length"
                )
            if self.bucket_steps is not None and self.bucket_steps > len(gen_series):
                raise ValueError(
                    "'bucket_steps' cannot exceed generation series length"
                )

        if self.contracts is not None and len(self.contracts) > 1:
            for idx, leg in enumerate(self.contracts):
                if (
                    leg.hedge_type == "ppa"
                    and leg.negative_price_rule == "curtail_on_negative"
                ):
                    raise ValueError(
                        f"contracts[{idx}]: 'curtail_on_negative' is not supported "
                        "in multi-contract overlays"
                    )

        if self.strike_eur_per_mwh is not None and (
            self.collar_low_eur_per_mwh is not None
            or self.collar_high_eur_per_mwh is not None
        ):
            low = (
                self.collar_low_eur_per_mwh
                if self.collar_low_eur_per_mwh is not None
                else self.strike_eur_per_mwh
            )
            high = (
                self.collar_high_eur_per_mwh
                if self.collar_high_eur_per_mwh is not None
                else self.strike_eur_per_mwh
            )
            if not (low <= self.strike_eur_per_mwh <= high):
                raise ValueError(
                    "Collar bounds must satisfy collar_low <= strike <= collar_high"
                )

        return self


class PpaHedgeResponse(BaseModel):
    """Response payload for POST /api/v1/clean-energy-compliance/ppa-hedge."""

    preset_used: str | None
    is_sample: bool
    hydration: EnvironmentHydrationInfo | None = None
    n_steps: int
    dt_hours: float
    bucket_steps: int
    n_buckets: int
    has_partial_final_bucket: bool
    confidence_level: float
    total_merchant_revenue_eur: float
    total_hedged_revenue_eur: float
    total_hedge_settlement_eur: float
    merchant_mean_bucket_eur: float
    hedged_mean_bucket_eur: float
    merchant_std_bucket_eur: float
    hedged_std_bucket_eur: float
    merchant_variance_bucket_eur2: float
    hedged_variance_bucket_eur2: float
    variance_reduction_pct: float | None
    merchant_var95_eur: float
    hedged_var95_eur: float
    var95_uplift_eur: float
    merchant_cvar95_eur: float
    hedged_cvar95_eur: float
    cvar95_uplift_eur: float
    cashflow_reconciled: bool
    merchant_bucket_cashflows_eur: list[float]
    hedged_bucket_cashflows_eur: list[float]
    settlement_summary: dict[str, Any] | list[dict[str, Any]] | None
    capture_metrics: dict[str, Any]
