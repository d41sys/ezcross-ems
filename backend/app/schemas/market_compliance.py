"""Pydantic v2 request and response schemas for EU NC DR & 15-min MTU compliance."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import FiniteFloat, NonNegativeFiniteFloat

STRICT_MARKET_COMPLIANCE_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

NcDrPresetId = Literal[
    "clean_weather_shift_nl",
    "pre_event_sandbagging_30pct",
    "high_rebound_ev_depot_se",
]

MtuPresetId = Literal[
    "nl_solar_ramp_negative_prices",
    "be_capacity_peak_15min",
    "se_bess_intraday_arbitrage",
]

CblMethodId = Literal[
    "ten_of_ten",
    "high_4_of_5",
    "middle_4_of_6",
    "same_day_adjusted",
    "weather_regression",
]

GamingRiskTier = Literal["low", "moderate", "high"]

ComplianceDataSource = Literal[
    "database_environment_with_sample_profile",
    "database_environment_with_custom_series",
    "sample_preset",
    "user_supplied",
]


class EnvironmentComplianceContext(BaseModel):
    """Summary of DB environment parameters hydrated into a compliance run."""

    environment_id: int
    environment_name: str
    country: str
    transformer_capacity_kw: float | None = None
    pv_capacity_kw: float = 0.0
    bess_power_kw: float = 0.0
    bess_storage_kwh: float = 0.0
    asset_count: int = 0


class NcDrAuditRequest(BaseModel):
    """Request payload for EU NC DR 5-CBL benchmark and gaming-risk audit."""

    model_config = STRICT_MARKET_COMPLIANCE_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    preset: NcDrPresetId | None = Field(default=None)

    historical_days_kw: list[list[NonNegativeFiniteFloat]] | None = Field(
        default=None, min_length=10, max_length=60
    )
    event_day_metered_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=192
    )
    counterfactual_true_load_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=192
    )
    event_window_indices: list[int] | None = Field(
        default=None, min_length=1, max_length=192
    )
    pre_event_window_indices: list[int] | None = Field(
        default=None, min_length=1, max_length=192
    )
    post_event_window_indices: list[int] | None = Field(default=None, max_length=192)

    historical_days_temp_c: list[list[FiniteFloat]] | None = Field(
        default=None, min_length=10, max_length=60
    )
    event_day_temp_c: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=192
    )
    heating_base_temp_c: FiniteFloat = Field(default=18.0, ge=-20.0, le=35.0)
    cooling_base_temp_c: FiniteFloat = Field(default=22.0, ge=-10.0, le=45.0)

    dt_hours: FiniteFloat | None = Field(default=None, gt=0.0, le=24.0)
    dr_activation_price_eur_per_mwh: NonNegativeFiniteFloat | None = Field(
        default=None, le=10000.0
    )
    brp_imbalance_price_eur_per_mwh: NonNegativeFiniteFloat | None = Field(
        default=None, le=10000.0
    )
    sda_cap_fraction: FiniteFloat | None = Field(default=None, ge=0.0, le=1.0)
    dmd_submeter_curtailment_kwh: NonNegativeFiniteFloat | None = None
    expected_weather_shift_kw: FiniteFloat | None = Field(
        default=None, ge=-100000.0, le=100000.0
    )

    @model_validator(mode="after")
    def _validate_custom_series_consistency(self) -> NcDrAuditRequest:
        if self.heating_base_temp_c > self.cooling_base_temp_c:
            raise ValueError("heating_base_temp_c must be <= cooling_base_temp_c")

        custom_fields = (
            self.historical_days_kw,
            self.event_day_metered_kw,
            self.counterfactual_true_load_kw,
            self.event_window_indices,
        )
        any_custom = any(f is not None for f in custom_fields)
        all_custom = all(f is not None for f in custom_fields)
        if any_custom and not all_custom:
            raise ValueError(
                "Custom NC DR audit requires historical_days_kw, event_day_metered_kw, "
                "counterfactual_true_load_kw, and event_window_indices together"
            )

        if all_custom:
            assert self.historical_days_kw is not None
            assert self.event_day_metered_kw is not None
            assert self.counterfactual_true_load_kw is not None
            n_steps = len(self.event_day_metered_kw)
            if not (4 <= n_steps <= 192):
                raise ValueError("Daily series length must be between 4 and 192")
            if len(self.counterfactual_true_load_kw) != n_steps:
                raise ValueError(
                    "counterfactual_true_load_kw length must match event_day_metered_kw"
                )
            for idx, day in enumerate(self.historical_days_kw):
                if len(day) != n_steps:
                    raise ValueError(
                        f"historical_days_kw[{idx}] length {len(day)} must match {n_steps}"
                    )

        if (self.historical_days_temp_c is None) != (self.event_day_temp_c is None):
            raise ValueError(
                "historical_days_temp_c and event_day_temp_c must both be provided or both omitted"
            )

        return self


class CblMethodResult(BaseModel):
    """Per-methodology accuracy and Aggregator/BRP settlement accounting."""

    method_id: CblMethodId
    method_label: str
    cbl_kw: list[float]
    event_window_cbl_kw: list[float]
    true_curtailment_kwh: float
    claimed_curtailment_kwh: float
    signed_curtailment_error_kwh: float
    bias_kw: float
    relative_bias_pct: float
    rrmse_pct: float
    mae_kw: float
    fair_dmd_value_eur: float
    aggregator_settlement_eur: float
    brp_transfer_eur: float
    settlement_conservation_error_eur: float
    settlement_conserved: bool
    brp_imbalance_exposure_eur: float
    rrmse_reduction_vs_ten_of_ten_pct: float
    abs_settlement_error_reduction_vs_ten_of_ten_eur: float
    used_temperature: bool | None = None


class BaselineDeltaEntry(BaseModel):
    """Delta vs the named ``ten_of_ten`` unadjusted baseline."""

    rrmse_reduction_pct: float
    abs_settlement_error_reduction_eur: float


class NcDrCblBenchmarkResponse(BaseModel):
    """Benchmark output comparing 5 canonical NC DR CBL methods against DMD."""

    n_historical_days: int
    n_steps: int
    dt_hours: float
    event_window_indices: list[int]
    pre_event_window_indices: list[int]
    dr_activation_price_eur_per_mwh: float
    brp_imbalance_price_eur_per_mwh: float
    sda_cap_fraction: float
    sda_raw_ratio: float
    sda_applied_ratio: float
    sda_was_capped: bool
    weather_regression_used_temperature: bool
    true_curtailment_kwh: float
    fair_dmd_value_eur: float
    best_method_id: CblMethodId
    all_settlements_conserved: bool
    methods: list[CblMethodResult]
    baseline_delta_vs_ten_of_ten: dict[str, BaselineDeltaEntry]


class GamingScoreBreakdown(BaseModel):
    """Weighted contribution of each gaming indicator to the 0..100 score."""

    pre_event_zscore_points: float
    sda_manipulation_points: float
    dmd_divergence_points: float
    post_event_rebound_points: float


class GamingRiskAuditResponse(BaseModel):
    """4-indicator NC DR baseline-gaming risk audit response."""

    pre_event_window_indices: list[int]
    post_event_window_indices: list[int]
    historical_pre_event_mean_kw: float
    historical_pre_event_std_kw: float
    event_pre_event_mean_kw: float
    expected_weather_shift_kw: float
    unexplained_pre_event_shift_kw: float
    pre_event_inflation_zscore: float
    sda_manipulation_index_raw: float
    sda_manipulation_index: float
    post_event_excess_kwh: float
    post_event_rebound_ratio: float
    true_dmd_curtailment_kwh: float
    sda_claimed_curtailment_kwh: float
    ten_of_ten_claimed_curtailment_kwh: float
    dmd_divergence_kwh: float
    dmd_divergence_ratio: float
    unearned_payout_eur: float
    ten_of_ten_overpayment_eur: float
    sda_vs_unadjusted_overpayment_delta_eur: float
    score_breakdown: GamingScoreBreakdown
    composite_risk_score: float
    risk_tier: GamingRiskTier
    mitigation_flags: list[str]


class NcDrAuditResponse(BaseModel):
    """Combined response for ``POST /api/v1/market-compliance/nc-dr-audit``."""

    scenario_id: str
    scenario_label: str
    scenario_description: str
    is_sample_preset: bool
    data_source: ComplianceDataSource
    country: str
    environment_context: EnvironmentComplianceContext | None = None
    event_day_metered_kw: list[float]
    counterfactual_true_load_kw: list[float]
    benchmark: NcDrCblBenchmarkResponse
    gaming_audit: GamingRiskAuditResponse


class Mtu15MinImpactRequest(BaseModel):
    """Request payload for 60-min vs 15-min MTU SDAC/MARI/PICASSO alignment."""

    model_config = STRICT_MARKET_COMPLIANCE_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    preset: MtuPresetId | None = Field(default=None)

    load_15min_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=2880
    )
    pv_15min_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=2880
    )
    bess_dispatch_15min_kw: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=2880
    )
    price_15min_eur_per_mwh: list[FiniteFloat] | None = Field(
        default=None, min_length=4, max_length=2880
    )
    imbalance_price_15min_eur_per_mwh: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=4, max_length=2880
    )
    committed_schedule_60min_kw: list[FiniteFloat] | None = Field(
        default=None, min_length=1, max_length=720
    )
    capacity_tariff_eur_per_kw: NonNegativeFiniteFloat | None = Field(
        default=None, le=500.0
    )

    @model_validator(mode="after")
    def _validate_mtu_arrays(self) -> Mtu15MinImpactRequest:
        core_fields = (
            self.load_15min_kw,
            self.pv_15min_kw,
            self.price_15min_eur_per_mwh,
        )
        any_custom = any(f is not None for f in core_fields)
        all_custom = all(f is not None for f in core_fields)
        if any_custom and not all_custom:
            raise ValueError(
                "Custom 15-min MTU evaluation requires load_15min_kw, pv_15min_kw, "
                "and price_15min_eur_per_mwh together"
            )

        if all_custom:
            assert self.load_15min_kw is not None
            assert self.pv_15min_kw is not None
            assert self.price_15min_eur_per_mwh is not None
            n = len(self.load_15min_kw)
            if n % 4 != 0:
                raise ValueError(
                    f"load_15min_kw length must be divisible by 4, got {n}"
                )
            if len(self.pv_15min_kw) != n:
                raise ValueError("pv_15min_kw length must match load_15min_kw")
            if len(self.price_15min_eur_per_mwh) != n:
                raise ValueError(
                    "price_15min_eur_per_mwh length must match load_15min_kw"
                )
            if (
                self.bess_dispatch_15min_kw is not None
                and len(self.bess_dispatch_15min_kw) != n
            ):
                raise ValueError(
                    "bess_dispatch_15min_kw length must match load_15min_kw"
                )
            if (
                self.imbalance_price_15min_eur_per_mwh is not None
                and len(self.imbalance_price_15min_eur_per_mwh) != n
            ):
                raise ValueError(
                    "imbalance_price_15min_eur_per_mwh length must match load_15min_kw"
                )
            if (
                self.committed_schedule_60min_kw is not None
                and len(self.committed_schedule_60min_kw) != n // 4
            ):
                raise ValueError(
                    "committed_schedule_60min_kw length must equal len(load_15min_kw) // 4"
                )
        return self


class Mtu15MinSeries(BaseModel):
    """Quarter-hourly time series for 60-min vs 15-min MTU overlay charts."""

    net_15min_kw: list[float]
    net_60min_expanded_kw: list[float]
    price_15min_eur_per_mwh: list[float]
    price_60min_expanded_eur_per_mwh: list[float]
    bess_dispatch_15min_kw: list[float]
    committed_60min_expanded_kw: list[float]


class Mtu15MinImpactResponse(BaseModel):
    """Response for ``POST /api/v1/market-compliance/mtu-15min-impact``."""

    scenario_id: str
    scenario_label: str
    scenario_description: str
    is_sample_preset: bool
    data_source: ComplianceDataSource
    country: str
    environment_context: EnvironmentComplianceContext | None = None
    n_quarters: int
    n_hours: int
    dt_hours: float
    total_net_energy_15min_kwh: float
    total_net_energy_60min_kwh: float
    energy_conservation_error_kwh: float
    energy_conserved: bool
    energy_cost_60min_eur: float
    energy_cost_15min_eur: float
    energy_cost_delta_eur: float
    intra_hour_ramp_capture_kwh: float
    intra_hour_arbitrage_gain_eur: float
    peak_60min_kw: float
    peak_15min_kw: float
    peak_visibility_delta_kw: float
    capacity_tariff_eur_per_kw: float
    peak_tariff_60min_eur: float
    peak_tariff_15min_eur: float
    peak_tariff_delta_eur: float
    negative_price_export_kwh_60min: float
    negative_price_export_kwh_15min: float
    negative_price_exposure_avoided_eur: float
    brp_imbalance_kwh_60min: float
    brp_imbalance_kwh_15min: float
    brp_imbalance_penalty_60min_eur: float
    brp_imbalance_penalty_15min_eur: float
    brp_imbalance_reduction_eur: float
    brp_imbalance_reduction_pct: float
    series: Mtu15MinSeries
