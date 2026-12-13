"""Pydantic v2 schemas for European grid congestion, GOPACS/ATR85, and cable pooling endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class GridEnvironmentContext(_StrictModel):
    """Real environment asset/LEC context attached when environment_id is supplied."""

    environment_id: int | None = None
    environment_name: str | None = None
    country: str | None = None
    building_count: int = Field(default=0, ge=0)
    lec_transformer_capacity_kw: float | None = Field(default=None, ge=0)
    solar_pv_capacity_kw: float | None = Field(default=None, ge=0)
    bess_power_kw: float | None = Field(default=None, ge=0)
    bess_energy_kwh: float | None = Field(default=None, ge=0)
    data_source: Literal["environment_hydrated", "user_input"] = "user_input"
    hydration_notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Radial Feeder Hosting Capacity & Volt-Var Study
# ---------------------------------------------------------------------------
class FeederBusInput(_StrictModel):
    id: str = Field(..., min_length=1, max_length=128)
    p_load_kw: float = 0.0
    q_load_kvar: float = 0.0
    is_slack: bool = False


class FeederBranchInput(_StrictModel):
    id: str | None = Field(default=None, min_length=1, max_length=128)
    from_bus: str = Field(..., min_length=1, max_length=128)
    to_bus: str = Field(..., min_length=1, max_length=128)
    r_ohm: float | None = Field(default=None, ge=0.0)
    x_ohm: float | None = Field(default=None, ge=0.0)
    r_ohm_per_km: float | None = Field(default=None, ge=0.0)
    x_ohm_per_km: float | None = Field(default=None, ge=0.0)
    length_km: float | None = Field(default=None, gt=0.0)
    i_max_a: float | None = Field(default=None, gt=0.0)
    s_max_kva: float | None = Field(default=None, gt=0.0)


class FeederSpecInput(_StrictModel):
    v_nom_kv: float = Field(..., gt=0.0)
    v_slack_pu: float = Field(default=1.0, gt=0.0)
    v_min_pu: float = Field(default=0.90, gt=0.0)
    v_max_pu: float = Field(default=1.10, gt=0.0)
    s_rated_kva: float | None = Field(default=None, gt=0.0)
    slack_bus_id: str | None = Field(default=None, min_length=1, max_length=128)
    buses: list[FeederBusInput] = Field(..., min_length=2)
    branches: list[FeederBranchInput] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate_voltage_band(self) -> FeederSpecInput:
        if self.v_min_pu >= self.v_max_pu:
            raise ValueError("v_min_pu must be strictly less than v_max_pu")
        return self


class FeederProfilesInput(_StrictModel):
    bus_loads_kw: dict[str, list[float]] | None = None
    bus_q_kvar: dict[str, list[float]] | None = None
    bus_pv_kw: dict[str, list[float]] | None = None

    @model_validator(mode="after")
    def _require_any_profile(self) -> FeederProfilesInput:
        has_any = any(
            mapping and len(mapping) > 0
            for mapping in (self.bus_loads_kw, self.bus_q_kvar, self.bus_pv_kw)
        )
        if not has_any:
            raise ValueError(
                "profiles must include at least one non-empty mapping in "
                "bus_loads_kw, bus_q_kvar, or bus_pv_kw"
            )
        return self


class VoltVarConfigInput(_StrictModel):
    v1_pu: float = Field(default=0.92, gt=0.0)
    v2_pu: float = Field(default=0.98, gt=0.0)
    v3_pu: float = Field(default=1.02, gt=0.0)
    v4_pu: float = Field(default=1.08, gt=0.0)
    q_max_ratio: float = Field(default=0.44, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_breakpoints(self) -> VoltVarConfigInput:
        if not (self.v1_pu < self.v2_pu <= self.v3_pu < self.v4_pu):
            raise ValueError(
                "volt_var_config breakpoints must satisfy v1_pu < v2_pu <= v3_pu < v4_pu"
            )
        return self


class FeederHostingStudyRequest(_StrictModel):
    environment_id: int | None = Field(default=None, ge=1)
    feeder: FeederSpecInput
    profiles: FeederProfilesInput
    dt_hours: float = Field(default=1.0, gt=0.0)
    volt_var_enabled: bool = True
    volt_var_config: VoltVarConfigInput | None = None
    ev_power_factor: float = Field(default=0.98, gt=0.0, le=1.0)
    target_buses: list[str] | None = Field(default=None, min_length=1)
    include_timeseries: bool = True


class FeederBusSummaryItem(_StrictModel):
    v_min_pu: float | None
    v_max_pu: float | None
    under_voltage_steps: int
    over_voltage_steps: int


class FeederBranchSummaryItem(_StrictModel):
    id: str
    from_bus: str
    to_bus: str
    max_i_mag_a: float
    max_loading_pct: float | None
    loss_kwh: float
    violation_steps: int


class FeederTimeseriesPoint(_StrictModel):
    step: int
    converged: bool
    v_min_pu: float | None
    v_max_pu: float | None
    p_slack_kw: float | None
    p_loss_kw: float | None
    s_slack_kva: float | None


class FeederStudySummary(_StrictModel):
    n_steps: int
    dt_hours: float
    horizon_hours: float
    all_converged: bool
    non_converged_steps: int
    max_iterations_used: int
    mean_iterations: float
    slack_energy_kwh: float
    slack_import_kwh: float
    slack_export_kwh: float
    net_load_energy_kwh: float
    gross_load_energy_kwh: float
    pv_generation_kwh: float
    loss_kwh: float
    loss_pct: float
    q_slack_kvarh: float
    q_load_kvarh: float
    q_loss_kvarh: float
    energy_balance_error_kwh: float
    q_energy_balance_error_kvarh: float
    energy_reconciled: bool
    v_min_pu: float | None
    v_min_bus_id: str | None
    v_min_step: int | None
    v_max_pu: float | None
    v_max_bus_id: str | None
    v_max_step: int | None
    en50160_violation_steps: int
    voltage_under_steps: int
    voltage_over_steps: int
    en50160_compliance_pct: float
    thermal_violation_steps: int
    transformer_violation_steps: int
    peak_branch_loading_pct: float | None
    peak_branch_id: str | None
    peak_branch_step: int | None
    peak_transformer_loading_pct: float | None
    peak_transformer_step: int | None
    peak_slack_kva: float
    peak_loss_kw: float
    per_bus_summary: dict[str, FeederBusSummaryItem]
    per_branch_summary: list[FeederBranchSummaryItem]
    timeseries: list[FeederTimeseriesPoint] | None = None


class BusHostingCapacityItem(_StrictModel):
    bus_id: str
    pv_hosting_capacity_kw: float
    pv_binding_constraint: str
    pv_binding_element_id: str | None
    pv_hosting_capacity_unity_pf_kw: float
    pv_hosting_capacity_volt_var_kw: float | None
    volt_var_uplift_kw: float | None
    volt_var_uplift_pct: float | None
    ev_hosting_capacity_kw: float
    ev_binding_constraint: str
    ev_binding_element_id: str | None


class HostingCapacitySummary(_StrictModel):
    slack_bus_id: str
    base_case_converged: bool
    base_case_compliant: bool
    volt_var_enabled: bool
    ev_power_factor: float
    tol_kw: float
    buses: dict[str, BusHostingCapacityItem]
    min_pv_hosting_capacity_kw: float | None
    bottleneck_pv_bus_id: str | None
    min_ev_hosting_capacity_kw: float | None
    bottleneck_ev_bus_id: str | None


class FeederHostingBaselineDelta(_StrictModel):
    en50160_compliance_delta_pct: float
    v_max_reduction_pu: float
    pv_hosting_uplift_kw: float
    pv_hosting_uplift_pct: float
    bottleneck_pv_unity_pf_kw: float
    bottleneck_pv_volt_var_kw: float
    energy_reconciled: bool


class FeederHostingStudyResponse(_StrictModel):
    environment_context: GridEnvironmentContext
    v_min_pu: float
    v_max_pu: float
    volt_var_enabled: bool
    baseline_study: FeederStudySummary
    active_study: FeederStudySummary
    hosting_capacity: HostingCapacitySummary
    baseline_delta: FeederHostingBaselineDelta


# ---------------------------------------------------------------------------
# 2. GOPACS IDCONS & ATR85 / TDTR Flexible Connections Study
# ---------------------------------------------------------------------------
class GopacsOrderInput(_StrictModel):
    order_id: str = Field(..., min_length=1, max_length=128)
    zone_id: str = Field(..., min_length=1, max_length=128)
    side: Literal["buy", "sell"]
    volume_mw: float = Field(..., gt=0.0)
    price_eur_per_mwh: float
    divisible: bool = True


class GopacsIdconsMtuInput(_StrictModel):
    mtu_id: str | None = Field(default=None, min_length=1, max_length=128)
    congestion_direction: Literal["over_injection", "over_consumption"]
    required_relief_mw: float = Field(..., gt=0.0)
    congested_zone_id: str | None = Field(default=None, min_length=1, max_length=128)
    orders: list[GopacsOrderInput] = Field(default_factory=list)
    max_spread_eur_per_mwh: float | None = Field(default=None, ge=0.0)
    mtu_hours: float | None = Field(default=None, gt=0.0)
    art13_compensation_eur_per_mwh: float | None = Field(default=None, ge=0.0)


class FlexibleConnectionInput(_StrictModel):
    site_id: str | None = Field(default=None, min_length=1, max_length=128)
    baseline_net_kw: list[float] = Field(..., min_length=1)
    timestep_hours: float | None = Field(default=None, gt=0.0)
    p_import_limit_kw: float | list[float] | None = None
    p_export_limit_kw: float | list[float] | None = None
    p_firm_kw: float | None = Field(default=None, ge=0.0)
    p_firm_import_kw: float | None = Field(default=None, ge=0.0)
    p_firm_export_kw: float | None = Field(default=None, ge=0.0)
    non_firm_hour_budget_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    art13_compensation_eur_per_mwh: float | None = Field(default=None, ge=0.0)
    include_timeseries: bool | None = None


class GopacsAtr85StudyRequest(_StrictModel):
    environment_id: int | None = Field(default=None, ge=1)
    congested_zone_id: str | None = Field(default=None, min_length=1, max_length=128)
    mtu_hours: float = Field(default=0.25, gt=0.0)
    max_spread_eur_per_mwh: float | None = Field(default=None, ge=0.0)
    art13_compensation_eur_per_mwh: float = Field(default=120.0, ge=0.0)
    timestep_hours: float = Field(default=1.0, gt=0.0)
    non_firm_hour_budget_fraction: float = Field(default=0.15, ge=0.0, le=1.0)
    include_timeseries: bool = True
    idcons_mtus: list[GopacsIdconsMtuInput] = Field(default_factory=list)
    flexible_connections: list[FlexibleConnectionInput] = Field(default_factory=list)

    @model_validator(mode="after")
    def _require_non_empty_study(self) -> GopacsAtr85StudyRequest:
        if len(self.idcons_mtus) == 0 and len(self.flexible_connections) == 0:
            raise ValueError(
                "At least one of idcons_mtus or flexible_connections must be non-empty"
            )
        return self


class GopacsMatchLeg(_StrictModel):
    in_zone_order_id: str
    counter_order_id: str
    in_zone_id: str
    counter_zone_id: str
    in_zone_side: Literal["buy", "sell"]
    counter_side: Literal["buy", "sell"]
    in_zone_price_eur_per_mwh: float
    counter_price_eur_per_mwh: float
    matched_mw: float
    matched_mwh: float
    raw_spread_eur_per_mwh: float
    spread_eur_per_mwh: float
    dso_spread_cost_eur: float


class GopacsMtuResult(_StrictModel):
    mtu_id: str
    congestion_direction: Literal["over_injection", "over_consumption"]
    congested_zone_id: str
    mtu_hours: float
    required_relief_mw: float
    required_relief_mwh: float
    matched_in_zone_mw: float
    matched_counter_zone_mw: float
    net_system_imbalance_mw: float
    matched_volume_mw: float
    matched_energy_mwh: float
    dso_spread_cost_eur: float
    weighted_avg_spread_eur_per_mwh: float
    unsolved_congestion_mw: float
    unsolved_congestion_mwh: float
    art13_curtailment_mw: float
    art13_curtailment_mwh: float
    art13_compensation_eur: float
    total_dso_cost_eur: float
    market_relief_share: float
    art13_relief_share: float
    congestion_fully_solved_by_market: bool
    matches: list[GopacsMatchLeg]
    matched_by_counter_zone_mw: dict[str, float]
    system_balance_reconciled: bool
    relief_reconciled: bool
    cost_reconciled: bool
    indivisible_orders_reconciled: bool
    all_reconciled: bool


class FlexibleConnectionResult(_StrictModel):
    site_id: str
    total_steps: int
    timestep_hours: float
    total_hours: float
    baseline_import_kwh: float
    baseline_export_kwh: float
    delivered_import_kwh: float
    delivered_export_kwh: float
    curtailed_import_kwh: float
    curtailed_export_kwh: float
    total_curtailed_kwh: float
    voluntary_curtailed_import_kwh: float
    voluntary_curtailed_export_kwh: float
    voluntary_curtailed_kwh: float
    involuntary_curtailed_import_kwh: float
    involuntary_curtailed_export_kwh: float
    involuntary_curtailed_kwh: float
    art13_compensation_eur: float
    curtailed_steps: int
    curtailed_hours: float
    curtailed_hours_fraction: float
    non_firm_hour_budget_fraction: float
    atr85_budget_hours: float
    atr85_budget_compliant: bool
    atr85_budget_excess_hours: float
    p_firm_import_kw: float | None
    p_firm_export_kw: float | None
    peak_baseline_import_kw: float
    peak_baseline_export_kw: float
    peak_delivered_import_kw: float
    peak_delivered_export_kw: float
    import_reconciled: bool
    export_reconciled: bool
    curtailment_split_reconciled: bool
    energy_reconciled: bool
    delivered_net_kw: list[float] | None = None
    curtailed_import_kw: list[float] | None = None
    curtailed_export_kw: list[float] | None = None


class GopacsAtr85BaselineDelta(_StrictModel):
    market_relief_mwh: float
    contractual_atr85_relief_mwh: float
    art13_mandatory_relief_mwh: float
    art13_only_baseline_cost_eur: float
    actual_total_dso_cost_eur: float
    dso_cost_vs_art13_only_savings_eur: float
    dso_cost_savings_pct: float
    all_reconciled: bool


class GopacsAtr85StudyResponse(_StrictModel):
    environment_context: GridEnvironmentContext
    mtu_count: int
    site_count: int
    mtu_results: list[GopacsMtuResult]
    site_results: list[FlexibleConnectionResult]
    total_required_relief_mwh: float
    total_gopacs_matched_mwh: float
    total_gopacs_unsolved_mwh: float
    total_gopacs_spread_cost_eur: float
    total_gopacs_art13_compensation_eur: float
    weighted_avg_gopacs_spread_eur_per_mwh: float
    max_abs_system_imbalance_mw: float
    total_doe_curtailed_mwh: float
    total_doe_voluntary_curtailed_mwh: float
    total_doe_involuntary_curtailed_mwh: float
    total_doe_art13_compensation_eur: float
    all_sites_atr85_compliant: bool
    non_compliant_site_ids: list[str]
    market_based_relief_mwh: float
    contractual_flex_relief_mwh: float
    art13_mandatory_relief_mwh: float
    total_congestion_relieved_mwh: float
    market_based_share: float
    contractual_flex_share: float
    art13_mandatory_share: float
    total_art13_compensation_eur: float
    total_dso_cost_eur: float
    all_mtus_reconciled: bool
    all_sites_reconciled: bool
    portfolio_relief_reconciled: bool
    portfolio_cost_reconciled: bool
    system_balance_reconciled: bool
    all_reconciled: bool
    baseline_delta: GopacsAtr85BaselineDelta


# ---------------------------------------------------------------------------
# 3. Hybrid Cable Pooling (PV + Wind + DC/AC BESS)
# ---------------------------------------------------------------------------
class CablePoolingStudyRequest(_StrictModel):
    environment_id: int | None = Field(default=None, ge=1)
    pv_dc_kw: list[float] | None = Field(default=None, min_length=1)
    wind_ac_kw: list[float] | None = Field(default=None, min_length=1)
    pv_inverter_ac_max_kw: float | None = Field(default=None, ge=0.0)
    eta_inverter: float = Field(default=0.97, gt=0.0, le=1.0)
    eta_inverter_rectifier: float | None = Field(default=None, gt=0.0, le=1.0)
    site_load_kw: list[float] | None = Field(default=None, min_length=1)
    grid_export_limit_kw: float | list[float] | None = None
    grid_import_limit_kw: float | list[float] | None = None
    export_price_eur_per_kwh: float | list[float]
    import_price_eur_per_kwh: float | list[float] | None = None
    step_hours: float = Field(default=1.0, gt=0.0)
    bess_coupling: Literal["dc", "ac"] = "dc"
    bess_energy_kwh: float | None = Field(default=None, ge=0.0)
    bess_power_kw: float | None = Field(default=None, ge=0.0)
    bess_charge_power_kw: float | None = Field(default=None, ge=0.0)
    bess_discharge_power_kw: float | None = Field(default=None, ge=0.0)
    soc_min: float = Field(default=0.1, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.9, ge=0.0, le=1.0)
    soc_init: float | None = Field(default=None, ge=0.0, le=1.0)
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_dc_dc: float = Field(default=1.0, gt=0.0, le=1.0)
    degradation_cost_eur_per_kwh: float = Field(default=0.02, ge=0.0)
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    export_demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    grid_expansion_capex_eur_per_kw: float = Field(default=350.0, ge=0.0)
    pv_installed_kwp: float | None = Field(default=None, ge=0.0)
    wind_installed_kw: float | None = Field(default=None, ge=0.0)
    allow_grid_charging: bool = True
    allow_dc_bess_ac_charge: bool = True
    allow_economic_curtailment: bool = True
    enforce_terminal_soc: bool = False
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_generators_and_soc(self) -> CablePoolingStudyRequest:
        if self.pv_dc_kw is None and self.wind_ac_kw is None:
            raise ValueError("At least one of pv_dc_kw or wind_ac_kw must be provided")
        if self.soc_min > self.soc_max:
            raise ValueError("soc_min must be <= soc_max")
        if self.soc_init is not None and not (
            self.soc_min <= self.soc_init <= self.soc_max
        ):
            raise ValueError("soc_init must lie within [soc_min, soc_max]")
        return self


class CablePoolingTimeseries(_StrictModel):
    pv_dc_kw: list[float]
    pv_dc_used_kw: list[float]
    pv_dc_to_inverter_kw: list[float]
    pv_dc_to_bess_kw: list[float]
    pv_ac_to_bus_kw: list[float]
    wind_ac_kw: list[float]
    wind_ac_used_kw: list[float]
    site_load_kw: list[float]
    bess_dc_charge_kw: list[float]
    bess_dc_discharge_kw: list[float]
    bess_ac_charge_kw: list[float]
    bess_ac_discharge_kw: list[float]
    bess_soc_kwh: list[float]
    bess_soc_pct: list[float]
    grid_export_kw: list[float]
    grid_import_kw: list[float]
    grid_export_limit_kw: list[float]
    grid_import_limit_kw: list[float]
    curtailed_inverter_kw: list[float]
    curtailed_grid_kw: list[float]
    curtailed_negative_price_kw: list[float]
    pv_dc_curtailed_kw: list[float]
    wind_ac_curtailed_kw: list[float]
    inverter_dc_input_kw: list[float]
    net_revenue_eur: list[float]


class CablePoolingEnergySummary(_StrictModel):
    pv_dc_available_mwh: float
    pv_dc_used_mwh: float
    pv_ac_to_bus_mwh: float
    pv_dc_to_bess_mwh: float
    pv_dc_clipped_recovered_mwh: float
    wind_ac_available_mwh: float
    wind_ac_used_mwh: float
    site_load_mwh: float
    grid_export_mwh: float
    grid_import_mwh: float
    bess_charged_mwh: float
    bess_discharged_mwh: float
    bess_losses_mwh: float
    curtailed_inverter_dc_mwh: float
    curtailed_inverter_ac_equiv_mwh: float
    curtailed_grid_mwh: float
    curtailed_negative_price_mwh: float
    total_curtailed_ac_equiv_mwh: float
    baseline_total_curtailed_ac_equiv_mwh: float
    curtailment_rate_pct: float
    baseline_curtailment_rate_pct: float
    recovered_curtailment_mwh: float
    recovered_curtailment_pct: float
    bess_equivalent_full_cycles: float


class CablePoolingFinancialSummary(_StrictModel):
    export_revenue_eur: float
    import_cost_eur: float
    demand_charge_eur: float
    degradation_cost_eur: float
    hybrid_net_revenue_eur: float
    baseline_no_bess_net_revenue_eur: float
    bess_value_uplift_eur: float
    negative_price_loss_avoided_eur: float
    negative_price_curtailment_loss_avoided_eur: float
    peak_import_kw: float
    baseline_peak_import_kw: float
    peak_import_reduction_kw: float
    peak_export_kw: float
    baseline_peak_export_kw: float


class CablePoolingKpis(_StrictModel):
    connection_utilization_pv_only_pct: float
    connection_utilization_pv_wind_pct: float
    connection_utilization_hybrid_pct: float
    connection_utilization_uplift_cable_pooling_pp: float
    connection_utilization_uplift_bess_pp: float
    effective_grid_connection_kw: float
    mean_grid_export_limit_kw: float
    pv_installed_kwp: float
    wind_installed_kw: float
    combined_renewable_peak_kw: float
    grid_connection_oversizing_ratio: float
    ac_connection_oversizing_ratio: float
    dc_ac_inverter_ratio: float
    avoided_grid_expansion_kw: float
    avoided_grid_expansion_capex_eur: float


class CablePoolingConservation(_StrictModel):
    max_dc_bus_balance_error_kw: float
    max_ac_bus_balance_error_kw: float
    max_pv_dc_balance_error_kw: float
    max_wind_ac_balance_error_kw: float
    bess_soc_energy_balance_error_kwh: float
    power_balance_tolerance_kw: float
    soc_balance_tolerance_kwh: float
    all_balances_conserved: bool


class CablePoolingMetadata(_StrictModel):
    steps: int
    step_hours: float
    bess_coupling: Literal["dc", "ac"]
    allow_dc_bess_ac_charge: bool
    allow_grid_charging: bool
    allow_economic_curtailment: bool
    enforce_terminal_soc: bool
    soc_init_kwh: float
    soc_final_kwh: float
    soc_min_kwh: float
    soc_max_kwh: float


class CablePoolingBaselineDelta(_StrictModel):
    recovered_curtailment_mwh: float
    recovered_curtailment_pct: float
    curtailment_rate_delta_pct: float
    net_revenue_delta_eur: float
    negative_price_loss_avoided_eur: float
    deferred_grid_capex_eur: float
    connection_utilization_uplift_cable_pooling_pp: float
    connection_utilization_uplift_bess_pp: float
    all_conserved: bool


class CablePoolingStudyResponse(_StrictModel):
    environment_context: GridEnvironmentContext
    timeseries: CablePoolingTimeseries | None = None
    energy_summary: CablePoolingEnergySummary
    financial_summary: CablePoolingFinancialSummary
    cable_pooling_kpis: CablePoolingKpis
    conservation: CablePoolingConservation
    metadata: CablePoolingMetadata
    baseline_delta: CablePoolingBaselineDelta
