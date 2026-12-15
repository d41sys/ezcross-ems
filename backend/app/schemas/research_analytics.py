"""Pydantic v2 request and response schemas for Research Analytics Studio (P11/P13/P15/P16/P17/P19)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas._validators import (
    STRICT_REQUEST_CONFIG,
    FiniteFloat,
    NonBlankStr,
    NonNegativeFiniteFloat,
)

# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


class AnalyticsModuleCatalogItem(BaseModel):
    """Metadata describing one wired Research Analytics Studio module."""

    code: str
    slug: str
    title: str
    endpoint: str
    standards: list[str]
    description: str
    supports_simulation_input: bool
    status: Literal["ready"] = "ready"


class AnalyticsCatalogResponse(BaseModel):
    """Catalog of all 6 wired pure calculation analytics modules."""

    modules: list[AnalyticsModuleCatalogItem]


# ---------------------------------------------------------------------------
# P11 — Time-Resolved Carbon Accounting
# ---------------------------------------------------------------------------


class CarbonScenarioProfile(BaseModel):
    """Interval energy profile for baseline or controlled carbon accounting."""

    model_config = STRICT_REQUEST_CONFIG

    demand_kwh: list[NonNegativeFiniteFloat] = Field(..., min_length=1)
    grid_import_kwh: list[NonNegativeFiniteFloat] = Field(..., min_length=1)
    grid_export_kwh: list[NonNegativeFiniteFloat] | None = None
    self_consumed_cfe_kwh: list[NonNegativeFiniteFloat] | None = None
    contracted_gc_kwh: list[NonNegativeFiniteFloat] | None = None
    cfe_generation_kwh: list[NonNegativeFiniteFloat] | None = None


class CarbonAssetEmbodiedItem(BaseModel):
    """Asset entry for optional ISO 14040 / IEC 62933-5-2 lifecycle carbon payback."""

    model_config = STRICT_REQUEST_CONFIG

    type: NonBlankStr
    capacity_unit_value: NonNegativeFiniteFloat
    embodied_kg_per_unit: NonNegativeFiniteFloat | None = None
    lifetime_years: FiniteFloat | None = Field(default=None, gt=0.0)


class CarbonAccountingRequest(BaseModel):
    """Request schema for P11 Time-Resolved Carbon Accounting."""

    model_config = STRICT_REQUEST_CONFIG

    simulation_id: int | None = Field(default=None, gt=0)
    country: Literal["NL", "SE", "BE", "DE", "EU"] = "NL"
    interval_minutes: FiniteFloat = Field(default=60.0, gt=0.0, le=1440.0)
    baseline: CarbonScenarioProfile | None = None
    controlled: CarbonScenarioProfile | None = None
    grid_avg_factor_g_per_kwh: (
        NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] | None
    ) = None
    residual_mix_factor_g_per_kwh: (
        NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] | None
    ) = None
    contracted_factor_g_per_kwh: (
        NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] | None
    ) = None
    marginal_factor_g_per_kwh: (
        NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] | None
    ) = None
    export_credit_factor_g_per_kwh: (
        NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] | None
    ) = None
    grid_cfe_share: FiniteFloat | list[FiniteFloat] | None = None
    credit_exports: bool = True
    assets: list[CarbonAssetEmbodiedItem] | None = None
    annualization_factor: FiniteFloat | None = Field(default=None, gt=0.0)
    annual_operational_avoided_kg: FiniteFloat | None = None
    annualized_net_cost_eur: FiniteFloat | None = None
    analysis_horizon_years: FiniteFloat | None = Field(default=None, gt=0.0)


class CarbonAccountingResponse(BaseModel):
    """Response schema for P11 Time-Resolved Carbon Accounting."""

    source_simulation_id: int | None = None
    country: str
    intervals: int
    interval_minutes: float
    horizon_hours: float
    scope2_dual_reporting: dict[str, Any]
    cfe_247_matching: dict[str, Any]
    consequential_mef: dict[str, Any]
    lifecycle_payback: dict[str, Any] | None = None
    reconciliation: dict[str, Any]


# ---------------------------------------------------------------------------
# P13 — Battery Degradation & LCOS Wear Cost
# ---------------------------------------------------------------------------


class BatteryDegradationRequest(BaseModel):
    """Request schema for P13 ASTM E1049-85 Rainflow & LCOS Degradation."""

    model_config = STRICT_REQUEST_CONFIG

    simulation_id: int | None = Field(default=None, gt=0)
    soc_series: list[FiniteFloat] | None = None
    dt_hours: FiniteFloat = Field(default=1.0, gt=0.0)
    capacity_kwh: FiniteFloat = Field(default=100.0, gt=0.0)
    chemistry: Literal["LFP", "NMC", "NCA", "LTO"] = "LFP"
    chemistry_overrides: dict[str, FiniteFloat] | None = None
    ambient_temp_c: FiniteFloat | list[FiniteFloat] = 25.0
    reference_temp_c: FiniteFloat = 25.0
    initial_soh: FiniteFloat = Field(default=1.0, gt=0.0, le=1.0)
    eol_soh: FiniteFloat | None = Field(default=None, gt=0.0, lt=1.0)
    horizon_years: FiniteFloat | None = Field(default=None, gt=0.0)
    capex_eur: NonNegativeFiniteFloat | None = None
    capex_eur_per_kwh: NonNegativeFiniteFloat | None = 300.0
    replacement_cost_eur: NonNegativeFiniteFloat | None = None
    annual_opex_eur: NonNegativeFiniteFloat | None = None
    charging_price_eur_per_mwh: NonNegativeFiniteFloat | None = None
    round_trip_efficiency: FiniteFloat | None = Field(default=None, gt=0.0, le=1.0)
    discount_rate: FiniteFloat | None = Field(default=None, ge=0.0, le=1.0)
    project_life_years: int = Field(default=15, ge=1, le=50)
    residual_value_eur: NonNegativeFiniteFloat | None = None
    annual_discharged_kwh: NonNegativeFiniteFloat | None = None


class BatteryDegradationResponse(BaseModel):
    """Response schema for P13 Battery Degradation & LCOS Wear Cost."""

    source_simulation_id: int | None = None
    rainflow: dict[str, Any]
    aging: dict[str, Any]
    soh_trajectory: list[dict[str, Any]]
    economics: dict[str, Any]
    summary: dict[str, Any]
    audit_receipt: dict[str, Any]


# ---------------------------------------------------------------------------
# P15 — Capacity Sweep & Sensitivity Grid
# ---------------------------------------------------------------------------


class CapacitySweepRequest(BaseModel):
    """Request schema for P15 2D PV x BESS Capacity Sweep."""

    model_config = STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    load_kw: list[NonNegativeFiniteFloat] = Field(..., min_length=1)
    pv_unit_profile_kw_per_kwp: list[NonNegativeFiniteFloat] = Field(..., min_length=1)
    pv_capacities_kwp: list[NonNegativeFiniteFloat] | None = None
    bess_capacities_kwh: list[NonNegativeFiniteFloat] | None = None
    pv_min_kwp: NonNegativeFiniteFloat | None = None
    pv_max_kwp: NonNegativeFiniteFloat | None = None
    pv_steps: int = Field(default=5, ge=1, le=25)
    bess_min_kwh: NonNegativeFiniteFloat | None = None
    bess_max_kwh: NonNegativeFiniteFloat | None = None
    bess_steps: int = Field(default=5, ge=1, le=25)
    import_tariff_eur_per_kwh: NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] = (
        0.28
    )
    export_tariff_eur_per_kwh: NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] = (
        0.07
    )
    demand_charge_eur_per_kw_year: NonNegativeFiniteFloat = 0.0
    dt_hours: FiniteFloat = Field(default=1.0, gt=0.0)
    pv_capex_eur_per_kwp: NonNegativeFiniteFloat = 1100.0
    bess_capex_eur_per_kwh: NonNegativeFiniteFloat = 380.0
    pv_opex_pct_capex: FiniteFloat = Field(default=0.015, ge=0.0, le=1.0)
    bess_opex_pct_capex: FiniteFloat = Field(default=0.02, ge=0.0, le=1.0)
    bess_c_rate: FiniteFloat = Field(default=0.5, gt=0.0)
    bess_eta_charge: FiniteFloat = Field(default=0.95, gt=0.0, le=1.0)
    bess_eta_discharge: FiniteFloat = Field(default=0.95, gt=0.0, le=1.0)
    bess_soc_min: FiniteFloat = Field(default=0.1, ge=0.0, le=1.0)
    bess_soc_max: FiniteFloat = Field(default=0.9, ge=0.0, le=1.0)
    bess_soc_init: FiniteFloat = Field(default=0.5, ge=0.0, le=1.0)
    discount_rate: FiniteFloat = Field(default=0.06, ge=0.0, le=1.0)
    lifetime_years: int = Field(default=20, ge=1, le=100)


class CapacitySweepResponse(BaseModel):
    """Response schema for P15 2D PV x BESS Capacity Sweep."""

    source_environment_id: int | None = None
    methodology: str
    horizon_steps: int
    dt_hours: float
    annualization_factor: float
    pv_capacities_kwp: list[float]
    bess_capacities_kwh: list[float]
    grid_shape: dict[str, int]
    baseline: dict[str, Any]
    optimal: dict[str, Any]
    baseline_delta: dict[str, Any]
    matrices: dict[str, list[list[float | None]]]
    grid: list[dict[str, Any]]
    tornado_sensitivity: dict[str, Any]


# ---------------------------------------------------------------------------
# P16 — Conformal Day-Ahead Price Forecasting
# ---------------------------------------------------------------------------


class ConformalBessArbitrageConfig(BaseModel):
    """Optional downstream BESS arbitrage risk-band configuration for P16."""

    model_config = STRICT_REQUEST_CONFIG

    capacity_kwh: FiniteFloat = Field(..., gt=0.0)
    max_charge_kw: NonNegativeFiniteFloat
    max_discharge_kw: NonNegativeFiniteFloat
    soc_min: FiniteFloat = Field(default=0.1, ge=0.0, le=1.0)
    soc_max: FiniteFloat = Field(default=0.9, ge=0.0, le=1.0)
    soc_init: FiniteFloat | None = Field(default=None, ge=0.0, le=1.0)
    eta_ch: FiniteFloat = Field(default=0.95, gt=0.0, le=1.0)
    eta_dis: FiniteFloat = Field(default=0.95, gt=0.0, le=1.0)
    dt_hours: FiniteFloat = Field(default=1.0, gt=0.0)
    degradation_eur_per_kwh: NonNegativeFiniteFloat = 0.0
    enforce_terminal_soc: bool = False


class ConformalPriceForecastRequest(BaseModel):
    """Request schema for P16 Distribution-Free Conformal Day-Ahead Price Forecasting."""

    model_config = STRICT_REQUEST_CONFIG

    method: Literal["split", "aci", "rolling"] = "split"
    mode: Literal["symmetric", "asymmetric", "cqr"] = "symmetric"
    alpha: FiniteFloat = Field(default=0.1, gt=0.0, lt=1.0)

    # Split conformal series
    y_cal: list[FiniteFloat] | None = None
    y_hat_cal: list[FiniteFloat] | None = None
    y_hat_lo_cal: list[FiniteFloat] | None = None
    y_hat_hi_cal: list[FiniteFloat] | None = None
    cal_hours: list[int] | None = None
    y_hat_test: list[FiniteFloat] | None = None
    y_hat_lo_test: list[FiniteFloat] | None = None
    y_hat_hi_test: list[FiniteFloat] | None = None
    test_hours: list[int] | None = None
    y_test: list[FiniteFloat] | None = None

    # ACI / Rolling series
    y_actual: list[FiniteFloat] | None = None
    y_hat: list[FiniteFloat] | None = None
    y_hat_lo: list[FiniteFloat] | None = None
    y_hat_hi: list[FiniteFloat] | None = None
    hours: list[int] | None = None
    gamma: FiniteFloat | None = Field(default=None, ge=0.0, le=1.0)
    alpha_init: FiniteFloat | None = Field(default=None, gt=0.0, lt=1.0)
    window_size: int | None = Field(default=None, ge=1)
    decay: FiniteFloat | None = Field(default=None, gt=0.0, le=1.0)
    update_lag: int | None = Field(default=None, ge=1)
    initial_half_width: NonNegativeFiniteFloat | None = None
    initial_calibration_y: list[FiniteFloat] | None = None
    initial_calibration_y_hat: list[FiniteFloat] | None = None
    initial_calibration_y_hat_lo: list[FiniteFloat] | None = None
    initial_calibration_y_hat_hi: list[FiniteFloat] | None = None
    initial_calibration_hours: list[int] | None = None

    # Shared options
    stratify_by_hour: bool | None = None
    min_bucket_samples: int | None = Field(default=None, ge=1)
    price_floor: FiniteFloat | None = None
    price_cap: FiniteFloat | None = None
    bess: ConformalBessArbitrageConfig | None = None


class ConformalPriceForecastResponse(BaseModel):
    """Response schema for P16 Conformal Day-Ahead Price Forecasting."""

    method: str
    conformal: dict[str, Any]
    diagnostics: dict[str, Any] | None = None
    bess_arbitrage: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# P17 — Weather-Normalised IPMVP Option C M&V & ISO 50001 EnPI
# ---------------------------------------------------------------------------


class IpmvpMvRequest(BaseModel):
    """Request schema for P17 Weather-Normalised IPMVP M&V / EnPI Study."""

    model_config = STRICT_REQUEST_CONFIG

    baseline_temp_c: list[FiniteFloat] = Field(..., min_length=3)
    baseline_energy_kwh: list[FiniteFloat] = Field(..., min_length=3)
    reporting_temp_c: list[FiniteFloat] = Field(..., min_length=1)
    reporting_energy_kwh: list[FiniteFloat] = Field(..., min_length=1)
    model_type: Literal["2P", "3P_H", "3P_C", "5P"] = "3P_H"
    granularity: Literal["monthly", "hourly"] = "monthly"
    balance_temp_heat_c: FiniteFloat | None = None
    balance_temp_cool_c: FiniteFloat | None = None
    candidate_temps_c: list[FiniteFloat] | None = None
    grid_step_c: FiniteFloat | None = Field(default=None, gt=0.0)
    confidence_level_pct: FiniteFloat | None = None
    t_stat: FiniteFloat | None = Field(default=None, gt=0.0)
    non_routine_adjustments_kwh: list[FiniteFloat] | None = None
    enpi_denominator: FiniteFloat | None = Field(default=None, gt=0.0)
    anomaly_threshold_kwh: NonNegativeFiniteFloat | None = None
    min_consecutive_steps: int | None = Field(default=None, ge=1)


class IpmvpMvResponse(BaseModel):
    """Response schema for P17 IPMVP Option C M&V / EnPI Study."""

    standard_references: list[str]
    granularity: str
    model_type: str
    baseline_model: dict[str, Any]
    ashrae14_verification: dict[str, Any]
    reporting_savings: dict[str, Any]
    audit_summary: dict[str, Any]


# ---------------------------------------------------------------------------
# P19 — OpenADR 3.0 DR Event Simulator & High-X-of-Y CBL Settlement
# ---------------------------------------------------------------------------


class OpenAdrPayloadItem(BaseModel):
    """Single OpenADR 3.0 interval payload."""

    model_config = STRICT_REQUEST_CONFIG

    type: Literal[
        "IMPORT_CAPACITY_LIMIT",
        "EXPORT_CAPACITY_LIMIT",
        "LOAD_DISPATCH",
        "PRICE",
        "GHG",
    ]
    values: list[FiniteFloat] = Field(..., min_length=1)


class OpenAdrEventInterval(BaseModel):
    """Step-indexed interval within an OpenADR 3.0 event."""

    model_config = STRICT_REQUEST_CONFIG

    start_step: int = Field(..., ge=0)
    end_step: int = Field(..., ge=1)
    payloads: list[OpenAdrPayloadItem] = Field(..., min_length=1)


class OpenAdrEventDefinition(BaseModel):
    """OpenADR 3.0 event definition."""

    model_config = STRICT_REQUEST_CONFIG

    event_id: NonBlankStr
    program_id: NonBlankStr
    priority: int | None = Field(default=None, ge=0)
    opt_state: Literal["opt_in", "opt_out"] = "opt_in"
    intervals: list[OpenAdrEventInterval] = Field(default_factory=list)


class HistoricalCblDay(BaseModel):
    """Historical load day used to build High-X-of-Y Customer Baseline Load."""

    model_config = STRICT_REQUEST_CONFIG

    day_id: NonBlankStr
    load_kw: list[NonNegativeFiniteFloat] = Field(..., min_length=1)
    is_event_day: bool = False
    is_excluded: bool = False


class OpenAdrDrRequest(BaseModel):
    """Request schema for P19 OpenADR 3.0 DR Event Simulator & CBL Settlement."""

    model_config = STRICT_REQUEST_CONFIG

    site_net_import_kw: list[FiniteFloat] = Field(..., min_length=1)
    metered_load_kw: list[FiniteFloat] = Field(..., min_length=1)
    events: list[OpenAdrEventDefinition]
    historical_days: list[HistoricalCblDay] = Field(..., min_length=1)
    event_start_step: int = Field(..., ge=0)
    event_end_step: int = Field(..., ge=1)
    committed_reduction_kw: FiniteFloat = Field(..., gt=0.0)
    energy_payment_eur_per_kwh: NonNegativeFiniteFloat
    horizon: int | None = Field(default=None, ge=1)
    dt_hours: FiniteFloat = Field(default=0.25, gt=0.0)
    envelope_conflict_mode: Literal["conservative_min", "priority"] = "conservative_min"
    doe_tolerance_kw: NonNegativeFiniteFloat = 0.0
    x_days: int = Field(default=4, ge=1)
    y_days: int = Field(default=5, ge=1)
    adjustment_cap_pct: FiniteFloat = Field(default=20.0, ge=0.0, le=100.0)
    symmetric_adjustment: bool = True
    adjustment_window_steps: list[int] | None = None
    event_day_load_kw: list[FiniteFloat] | None = None
    use_adjusted_cbl: bool = True
    capacity_payment_eur_per_kw: NonNegativeFiniteFloat = 0.0
    under_delivery_penalty_eur_per_kwh: NonNegativeFiniteFloat = 0.0
    min_performance_ratio: FiniteFloat = Field(default=0.75, gt=0.0, le=1.0)
    program_id: NonBlankStr = "openadr3-dr-program"
    event_id: NonBlankStr = "dr-event"
    ven_id: NonBlankStr = "ven-site-01"


class OpenAdrDrResponse(BaseModel):
    """Response schema for P19 OpenADR 3.0 DR Event Simulator & CBL Settlement."""

    horizon: int
    dt_hours: float
    event_resolution: dict[str, Any]
    doe_enforcement: dict[str, Any]
    cbl: dict[str, Any]
    mv_settlement: dict[str, Any]
    openadr3_report: dict[str, Any]
    reconciliation_ok: bool
