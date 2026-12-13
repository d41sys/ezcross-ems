"""Pydantic v2 schemas for EV fleet depot scheduling and AFIR BESS booster sizing."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _StrictRequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class _StrictResponseModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


# ---------------------------------------------------------------------------
# Shared DB hydration metadata
# ---------------------------------------------------------------------------


class EvDepotHydrationContext(_StrictResponseModel):
    data_source: Literal["environment_db", "user_input", "mixed"]
    environment_id: int | None = None
    environment_name: str | None = None
    ev_charger_count: int = 0
    ev_charger_total_kw: float = 0.0
    battery_count: int = 0
    battery_capacity_kwh: float = 0.0
    battery_power_kw: float = 0.0
    lec_transformer_capacity_kw: float | None = None
    hydration_notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Endpoint 1: EV Fleet Depot Smart-Charging & V2G Schedule Simulation
# ---------------------------------------------------------------------------


class EvDepotSessionInput(_StrictRequestModel):
    session_id: str = Field(..., min_length=1, max_length=128)
    vehicle_id: str | None = Field(default=None, min_length=1, max_length=128)
    battery_capacity_kwh: float = Field(..., gt=0.0, le=5000.0)
    arrival_soc: float = Field(..., ge=0.0, le=1.0)
    target_soc: float = Field(..., ge=0.0, le=1.0)
    min_soc: float = Field(default=0.0, ge=0.0, le=1.0)
    v2g_min_soc: float | None = Field(default=None, ge=0.0, le=1.0)
    p_charge_max_kw: float | None = Field(default=None, gt=0.0, le=5000.0)
    p_v2g_max_kw: float = Field(default=0.0, ge=0.0, le=5000.0)
    eta_charge: float = Field(default=0.92, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.92, gt=0.0, le=1.0)
    cc_cv_knee_soc: float = Field(default=0.80, gt=0.0, le=1.0)
    cv_end_power_fraction: float = Field(default=0.15, gt=0.0, le=1.0)
    arrival_step: int = Field(..., ge=0)
    departure_step: int = Field(..., gt=0)

    @model_validator(mode="after")
    def _validate_session_bounds(self) -> EvDepotSessionInput:
        if not self.session_id.strip():
            raise ValueError("session_id must be non-empty")
        if self.departure_step <= self.arrival_step:
            raise ValueError(
                f"departure_step ({self.departure_step}) must be greater than "
                f"arrival_step ({self.arrival_step})"
            )
        if self.v2g_min_soc is not None and self.v2g_min_soc < self.min_soc:
            raise ValueError(
                f"v2g_min_soc ({self.v2g_min_soc}) must be >= min_soc ({self.min_soc})"
            )
        return self


def _validate_series_values(
    value: float | list[float],
    field_name: str,
    *,
    allow_negative: bool,
) -> int | None:
    if isinstance(value, list):
        if len(value) == 0:
            raise ValueError(f"{field_name} must not be empty")
        for idx, item in enumerate(value):
            if not math.isfinite(item):
                raise ValueError(f"{field_name}[{idx}] must be finite")
            if not allow_negative and item < 0.0:
                raise ValueError(f"{field_name}[{idx}] must be non-negative")
        return len(value)
    if not math.isfinite(value):
        raise ValueError(f"{field_name} must be finite")
    if not allow_negative and value < 0.0:
        raise ValueError(f"{field_name} must be non-negative")
    return None


class EvDepotSimulationRequest(_StrictRequestModel):
    environment_id: int | None = Field(default=None, gt=0)
    horizon_steps: int | None = Field(default=None, ge=1, le=2000)
    timestep_hours: float = Field(default=0.25, gt=0.0, le=24.0)
    strategy: Literal["edf", "llf", "price_v2g"] = "price_v2g"
    v2g_enabled: bool | None = None
    p_site_max_kw: float | list[float] | None = None
    base_load_kw: float | list[float] = 0.0
    price_eur_per_kwh: float | list[float] = 0.25
    export_price_eur_per_kwh: float | list[float] | None = None
    v2g_degradation_cost_eur_per_kwh: float = Field(default=0.0, ge=0.0)
    peak_shaving_target_kw: float | None = Field(default=None, ge=0.0)
    sessions: list[EvDepotSessionInput] = Field(..., min_length=1, max_length=500)

    @model_validator(mode="after")
    def _validate_depot_request(self) -> EvDepotSimulationRequest:
        lengths: dict[str, int] = {}
        if self.p_site_max_kw is not None:
            ln = _validate_series_values(
                self.p_site_max_kw, "p_site_max_kw", allow_negative=False
            )
            if ln is not None:
                lengths["p_site_max_kw"] = ln
        ln_base = _validate_series_values(
            self.base_load_kw, "base_load_kw", allow_negative=False
        )
        if ln_base is not None:
            lengths["base_load_kw"] = ln_base
        ln_price = _validate_series_values(
            self.price_eur_per_kwh, "price_eur_per_kwh", allow_negative=True
        )
        if ln_price is not None:
            lengths["price_eur_per_kwh"] = ln_price
        if self.export_price_eur_per_kwh is not None:
            ln_exp = _validate_series_values(
                self.export_price_eur_per_kwh,
                "export_price_eur_per_kwh",
                allow_negative=True,
            )
            if ln_exp is not None:
                lengths["export_price_eur_per_kwh"] = ln_exp

        inferred_horizon = self.horizon_steps
        for name, ln in lengths.items():
            if inferred_horizon is None:
                inferred_horizon = ln
            elif ln != inferred_horizon:
                raise ValueError(
                    f"{name} length ({ln}) must match horizon_steps ({inferred_horizon})"
                )

        seen_ids: set[str] = set()
        max_dep = 0
        for session in self.sessions:
            sid = session.session_id.strip()
            if sid in seen_ids:
                raise ValueError(f"Duplicate session_id '{sid}' in sessions")
            seen_ids.add(sid)
            if session.departure_step > max_dep:
                max_dep = session.departure_step

        if inferred_horizon is not None and max_dep > inferred_horizon:
            raise ValueError(
                f"Session departure_step ({max_dep}) exceeds horizon_steps ({inferred_horizon})"
            )

        if self.p_site_max_kw is None and self.environment_id is None:
            raise ValueError(
                "p_site_max_kw is required when environment_id is not provided"
            )

        return self


class OcppSchedulePeriod(_StrictResponseModel):
    start_step: int
    start_period_seconds: int
    limit_kw: float


class OcppChargingProfile(_StrictResponseModel):
    profile_purpose: str
    stack_level: int
    charging_rate_unit: str
    timestep_seconds: int
    charging_schedule_periods: list[OcppSchedulePeriod]


class EvDepotSessionResult(_StrictResponseModel):
    session_id: str
    vehicle_id: str
    arrival_step: int
    departure_step: int
    battery_capacity_kwh: float
    arrival_soc: float
    target_soc: float
    departure_soc: float
    min_observed_soc: float
    max_observed_soc: float
    target_reachable: bool
    target_met: bool
    unserved_energy_kwh: float
    unserved_grid_energy_kwh: float
    grid_charge_kwh: float
    v2g_discharge_kwh: float
    delta_soc_kwh: float
    expected_delta_soc_kwh: float
    energy_balance_error_kwh: float
    energy_reconciled: bool
    energy_cost_eur: float
    v2g_revenue_eur: float
    net_cost_eur: float
    v2g_floor_respected: bool
    charging_schedule_periods: list[OcppSchedulePeriod]


class EvDepotStrategyResult(_StrictResponseModel):
    strategy: str
    v2g_enabled: bool
    horizon_steps: int
    timestep_hours: float
    total_sessions: int
    fully_charged_sessions: int
    departure_fulfillment_rate: float
    total_unserved_kwh: float
    total_unserved_grid_kwh: float
    total_grid_charge_kwh: float
    total_v2g_discharge_kwh: float
    total_net_grid_energy_kwh: float
    total_delta_soc_kwh: float
    total_expected_delta_soc_kwh: float
    fleet_energy_balance_error_kwh: float
    energy_reconciled: bool
    peak_fleet_load_kw: float
    peak_v2g_discharge_kw: float
    peak_total_site_load_kw: float
    max_site_cap_excess_kw: float
    site_cap_respected: bool
    v2g_floor_respected: bool
    total_energy_cost_eur: float
    v2g_revenue_eur: float
    net_charging_cost_eur: float
    p_fleet_charge_kw: list[float]
    p_fleet_discharge_kw: list[float]
    p_fleet_net_kw: list[float]
    p_total_site_kw: list[float]
    p_site_available_kw: list[float]
    charging_schedule_periods: list[OcppSchedulePeriod]
    ocpp_charging_profile: OcppChargingProfile
    session_results: list[EvDepotSessionResult]


class EvDepotComparisonDelta(_StrictResponseModel):
    peak_reduction_kw: float
    peak_reduction_pct: float
    peak_fleet_reduction_kw: float
    peak_fleet_reduction_pct: float
    cost_savings_eur: float
    cost_savings_pct: float
    unserved_energy_reduction_kwh: float
    fulfillment_gain_pct: float
    baseline_site_cap_respected: bool
    smart_site_cap_respected: bool
    both_energy_reconciled: bool


class EvDepotSimulationResponse(_StrictResponseModel):
    hydration: EvDepotHydrationContext
    baseline_strategy: Literal["uncontrolled"] = "uncontrolled"
    smart_strategy: Literal["edf", "llf", "price_v2g"]
    horizon_steps: int
    timestep_hours: float
    p_site_max_kw: list[float]
    base_load_kw: list[float]
    price_eur_per_kwh: list[float]
    baseline: EvDepotStrategyResult
    smart: EvDepotStrategyResult
    comparison: EvDepotComparisonDelta
    energy_reconciled: bool
    site_cap_respected: bool


# ---------------------------------------------------------------------------
# Endpoint 2: AFIR EV Charging Hub & BESS Booster Sizing
# ---------------------------------------------------------------------------


class AfirDispenserInput(_StrictRequestModel):
    dispenser_id: str = Field(..., min_length=1, max_length=128)
    dispenser_type: Literal["ldv_fast", "hdv_ccs", "hdv_mcs", "overnight_hdv"] = (
        "ldv_fast"
    )
    rated_kw: float = Field(..., gt=0.0, le=5000.0)
    compatible_classes: (
        list[Literal["ldv", "hdv_ccs", "hdv_mcs", "hdv_overnight"]] | None
    ) = None


class AfirSessionInput(_StrictRequestModel):
    session_id: str = Field(..., min_length=1, max_length=128)
    vehicle_class: Literal["ldv", "hdv_ccs", "hdv_mcs", "hdv_overnight"] = "ldv"
    arrival_step: int = Field(..., ge=0)
    departure_step: int = Field(..., gt=0)
    battery_capacity_kwh: float = Field(..., gt=0.0, le=5000.0)
    arrival_soc: float = Field(..., ge=0.0, lt=1.0)
    target_soc: float = Field(..., gt=0.0, le=1.0)
    max_charge_kw: float = Field(..., gt=0.0, le=5000.0)
    taper_start_soc: float = Field(default=0.80, gt=0.0, lt=1.0)
    taper_end_power_fraction: float = Field(default=0.20, gt=0.0, le=1.0)
    priority: float | None = Field(default=None, gt=0.0)

    @model_validator(mode="after")
    def _validate_afir_session(self) -> AfirSessionInput:
        if self.departure_step <= self.arrival_step:
            raise ValueError(
                f"departure_step ({self.departure_step}) must be > arrival_step ({self.arrival_step})"
            )
        if self.target_soc <= self.arrival_soc:
            raise ValueError(
                f"target_soc ({self.target_soc}) must be > arrival_soc ({self.arrival_soc})"
            )
        return self


class AfirBoosterSizingRequest(_StrictRequestModel):
    environment_id: int | None = Field(default=None, gt=0)
    # Demand input: either direct profile OR dispenser+session simulation
    charging_demand_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=2000
    )
    dispensers: list[AfirDispenserInput] | None = Field(
        default=None, min_length=1, max_length=200
    )
    sessions: list[AfirSessionInput] | None = Field(default=None, max_length=500)
    horizon_steps: int | None = Field(default=None, ge=1, le=2000)
    dt_hours: float = Field(default=0.25, gt=0.0, le=24.0)
    power_sharing_mode: Literal["fair", "proportional", "priority"] = "fair"

    # Grid & tariff
    grid_import_cap_kw: float | None = Field(default=None, ge=0.0)
    grid_import_cap_profile_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=2000
    )
    grid_export_cap_kw: float = Field(default=0.0, ge=0.0)
    spot_price_eur_per_kwh: float | list[float] = 0.22
    export_price_eur_per_kwh: float | list[float] | None = None
    pv_generation_kw: float | list[float] | None = None
    peak_demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    voll_eur_per_kwh: float = Field(default=5.0, ge=0.0)
    curtailment_cost_eur_per_kwh: float = Field(default=0.0, ge=0.0)

    # BESS sizing & dispatch parameters
    auto_size_bess: bool = True
    bess_capacity_kwh: float | None = Field(default=None, ge=0.0)
    bess_power_kw: float | None = Field(default=None, ge=0.0)
    bess_charge_power_kw: float | None = Field(default=None, ge=0.0)
    bess_discharge_power_kw: float | None = Field(default=None, ge=0.0)
    max_bess_capacity_kwh: float = Field(default=50000.0, gt=0.0)
    charge_to_discharge_power_ratio: float = Field(default=1.0, gt=0.0)
    min_c_rate: float | None = Field(default=None, gt=0.0)
    max_c_rate: float | None = Field(default=None, gt=0.0)
    soc_min_fraction: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max_fraction: float = Field(default=0.90, ge=0.0, le=1.0)
    initial_soc_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    terminal_soc_min_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    terminal_soc_max_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    degradation_cost_eur_per_kwh: float = Field(default=0.02, ge=0.0)

    # Economics
    bess_capex_eur_per_kwh: float = Field(default=250.0, ge=0.0)
    bess_power_capex_eur_per_kw: float = Field(default=120.0, ge=0.0)
    bess_fixed_opex_eur_per_kw_year: float = Field(default=10.0, ge=0.0)
    grid_upgrade_capex_eur: float | None = Field(default=None, ge=0.0)
    grid_upgrade_capex_eur_per_kw: float | None = Field(default=450.0, ge=0.0)
    grid_upgrade_deferral_years: float | None = Field(default=None, ge=0.0)
    project_lifetime_years: int = Field(default=10, ge=1, le=40)
    discount_rate: float = Field(default=0.07, ge=0.0, le=1.0)
    annualization_factor: float | None = Field(default=None, gt=0.0)

    # EU AFIR (2023/1804) compliance
    corridor_tier: Literal["ten_t_core", "ten_t_comprehensive"] = "ten_t_core"
    milestone_year: Literal[2025, 2027, 2030, 2035] = 2030
    ldv_chargers_kw: list[float] | None = None
    hdv_chargers_kw: list[float] | None = None
    safe_parking_chargers_kw: list[float] | None = None
    evaluate_ldv: bool | None = None
    evaluate_hdv: bool | None = None
    evaluate_safe_parking: bool | None = None
    require_mcs: bool = False
    min_mcs_points: int | None = Field(default=None, ge=0)
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_afir_request(self) -> AfirBoosterSizingRequest:
        has_demand = self.charging_demand_kw is not None
        has_sessions = self.dispensers is not None and self.sessions is not None
        if not has_demand and not has_sessions:
            raise ValueError(
                "Provide either charging_demand_kw or both dispensers and sessions"
            )
        if self.charging_demand_kw is not None:
            _validate_series_values(
                self.charging_demand_kw, "charging_demand_kw", allow_negative=False
            )
        if self.grid_import_cap_profile_kw is not None:
            _validate_series_values(
                self.grid_import_cap_profile_kw,
                "grid_import_cap_profile_kw",
                allow_negative=False,
            )
        _validate_series_values(
            self.spot_price_eur_per_kwh, "spot_price_eur_per_kwh", allow_negative=True
        )
        if self.export_price_eur_per_kwh is not None:
            _validate_series_values(
                self.export_price_eur_per_kwh,
                "export_price_eur_per_kwh",
                allow_negative=True,
            )
        if self.pv_generation_kw is not None:
            _validate_series_values(
                self.pv_generation_kw, "pv_generation_kw", allow_negative=False
            )
        if (
            self.grid_import_cap_kw is None
            and self.grid_import_cap_profile_kw is None
            and self.environment_id is None
        ):
            raise ValueError(
                "grid_import_cap_kw (or grid_import_cap_profile_kw) is required "
                "when environment_id is not provided"
            )
        if self.soc_max_fraction < self.soc_min_fraction:
            raise ValueError("soc_max_fraction must be >= soc_min_fraction")
        if (
            self.min_c_rate is not None
            and self.max_c_rate is not None
            and self.min_c_rate > self.max_c_rate
        ):
            raise ValueError("min_c_rate must be <= max_c_rate")
        for list_name, vals in (
            ("ldv_chargers_kw", self.ldv_chargers_kw),
            ("hdv_chargers_kw", self.hdv_chargers_kw),
            ("safe_parking_chargers_kw", self.safe_parking_chargers_kw),
        ):
            if vals is not None:
                for idx, kw in enumerate(vals):
                    if not math.isfinite(kw) or kw <= 0.0:
                        raise ValueError(
                            f"{list_name}[{idx}] must be strictly positive"
                        )
        return self


class AfirUpgradeRecommendation(_StrictResponseModel):
    rule_id: str | None = None
    vehicle_class: str | None = None
    additional_qualifying_points: int
    min_point_kw: float
    additional_nameplate_kw: float
    additional_hub_power_kw: float
    summary: str


class AfirRuleAssessment(_StrictResponseModel):
    rule_id: str
    article: str
    vehicle_class: str
    required_pool_kw: float
    installed_pool_kw: float
    effective_pool_kw: float
    nameplate_power_deficit_kw: float
    pool_power_deficit_kw: float
    required_high_power_points: int
    min_point_kw: float
    installed_high_power_points: int
    point_count_deficit: int
    compliant: bool
    upgrade_recommendation: AfirUpgradeRecommendation


class AfirMilestoneRoadmapItem(_StrictResponseModel):
    milestone_year: int
    overall_compliant: bool
    total_required_pool_kw: float
    total_installed_pool_kw: float
    hub_power_ceiling_deficit_kw: float
    non_compliant_rules: list[str]


class AfirComplianceReport(_StrictResponseModel):
    corridor_tier: str
    milestone_year: int
    overall_compliant: bool
    rules: list[AfirRuleAssessment]
    total_installed_pool_kw: float
    total_required_pool_kw: float
    hub_simultaneous_power_kw: float | None = None
    hub_power_ceiling_deficit_kw: float
    mcs_capable_points: int
    mcs_ready: bool
    upgrade_recommendations: list[AfirUpgradeRecommendation]
    milestone_roadmap: list[AfirMilestoneRoadmapItem]


class AfirBoosterEconomics(_StrictResponseModel):
    bess_capex_eur: float
    annual_opex_eur: float
    annual_operational_savings_eur: float
    annual_net_cashflow_eur: float
    avoided_grid_upgrade_pv_eur: float
    net_initial_capex_eur: float
    bess_only_npv_eur: float
    total_npv_eur: float
    simple_payback_years: float | None = None
    discounted_payback_years: float | None = None
    project_lifetime_years: int
    discount_rate: float
    annualization_factor: float


class AfirDispatchCosts(_StrictResponseModel):
    energy_cost_eur: float
    export_revenue_eur: float
    peak_demand_cost_eur: float
    degradation_cost_eur: float
    shortage_cost_eur: float
    curtailment_cost_eur: float
    total_cost_eur: float


class AfirDispatchEnergySummary(_StrictResponseModel):
    total_demand_kwh: float
    total_pv_kwh: float
    total_pv_curtailed_kwh: float
    total_grid_import_kwh: float
    total_grid_export_kwh: float
    total_bess_charge_kwh: float
    total_bess_discharge_kwh: float
    total_bess_losses_kwh: float
    total_unserved_kwh: float
    peak_grid_import_kw: float
    initial_soc_kwh: float
    terminal_soc_kwh: float
    equivalent_full_cycles: float


class AfirDispatchBaseline(_StrictResponseModel):
    energy_cost_eur: float
    export_revenue_eur: float
    peak_demand_cost_eur: float
    shortage_cost_eur: float
    curtailment_cost_eur: float
    total_cost_eur: float
    peak_grid_import_kw: float
    total_unserved_kwh: float


class AfirDispatchSavings(_StrictResponseModel):
    total_savings_eur: float
    energy_and_export_savings_eur: float
    peak_demand_savings_eur: float
    shortage_savings_eur: float
    idle_bess_feasible: bool


class AfirDispatchTimeseries(_StrictResponseModel):
    grid_import_kw: list[float]
    grid_export_kw: list[float]
    bess_charge_kw: list[float]
    bess_discharge_kw: list[float]
    soc_kwh: list[float]
    soc_fraction: list[float]
    unserved_charging_kw: list[float]
    pv_curtailed_kw: list[float]
    shadow_price_eur_per_kwh: list[float]


class AfirDispatchDiagnostics(_StrictResponseModel):
    horizon_steps: int
    dt_hours: float
    renormalization_count: int
    peak_search_iterations: int
    max_power_balance_residual_kw: float
    max_soc_balance_residual_kwh: float


class AfirBessDispatchSummary(_StrictResponseModel):
    costs: AfirDispatchCosts
    energy_summary: AfirDispatchEnergySummary
    baseline: AfirDispatchBaseline
    savings: AfirDispatchSavings
    solver_diagnostics: AfirDispatchDiagnostics
    timeseries: AfirDispatchTimeseries | None = None


class AfirBessSizingSummary(_StrictResponseModel):
    feasible: bool
    infeasibility_reason: str | None = None
    min_bess_power_kw: float
    min_bess_charge_power_kw: float
    min_bess_capacity_kwh: float | None = None
    usable_bess_capacity_kwh: float | None = None
    c_rate_at_peak: float | None = None
    duration_hours: float | None = None
    baseline_unserved_kwh: float
    sized_unserved_kwh: float
    avoided_grid_upgrade_kw: float
    binary_search_iterations: int
    economics: AfirBoosterEconomics


class AfirBoosterBaselineDelta(_StrictResponseModel):
    grid_only_unserved_kwh: float
    booster_unserved_kwh: float
    unserved_energy_avoided_kwh: float
    grid_only_peak_import_kw: float
    booster_peak_import_kw: float
    peak_grid_import_avoided_kw: float
    avoided_grid_upgrade_kw: float
    horizon_total_savings_eur: float
    horizon_peak_demand_savings_eur: float
    horizon_shortage_savings_eur: float
    annual_operational_savings_eur: float
    bess_capex_eur: float
    avoided_grid_upgrade_pv_eur: float
    total_npv_eur: float
    simple_payback_years: float | None = None
    discounted_payback_years: float | None = None
    afir_compliant_without_booster: bool
    afir_compliant_with_booster: bool
    afir_unlocked_by_booster: bool
    milestone_year: int


class AfirBoosterSizingResponse(_StrictResponseModel):
    hydration: EvDepotHydrationContext
    horizon_steps: int
    dt_hours: float
    charging_demand_kw: list[float]
    grid_import_cap_kw: list[float]
    baseline_delta: AfirBoosterBaselineDelta
    afir_compliance_without_booster: AfirComplianceReport
    afir_compliance_with_booster: AfirComplianceReport
    bess_sizing: AfirBessSizingSummary | None = None
    bess_dispatch: AfirBessDispatchSummary | None = None
    session_simulation: dict[str, Any] | None = None
