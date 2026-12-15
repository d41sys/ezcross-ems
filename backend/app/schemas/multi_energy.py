"""Pydantic v2 schemas for the Multi-Energy District Thermal & Sector-Coupling Workbench."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STRICT_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

DataSourceKind = Literal["environment_db", "user_input", "sample_preset"]
ConstructionClass = Literal["very_light", "light", "medium", "heavy", "very_heavy"]
ComfortCategory = Literal["I", "II", "III", "IV"]
PipeConfiguration = Literal["single_pair", "twin"]
DhnNodeType = Literal["source", "junction", "substation"]


# ---------------------------------------------------------------------------
# 1. ISO 13790 5R1C Thermal Envelope & EN 16798-1 Flexibility
# ---------------------------------------------------------------------------
class ThermalFlexRequest(BaseModel):
    """Request payload for 5R1C building thermal envelope simulation & flexibility."""

    model_config = STRICT_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    building_id: int | None = Field(default=None, ge=1)
    floor_area_m2: float | None = Field(default=None, gt=0.0, le=1_000_000.0)
    construction_class: ConstructionClass = "medium"

    # Envelope conductances [W/K] or U*A geometry
    h_tr_op_w_per_k: float | None = Field(default=None, gt=0.0)
    u_opaque_w_per_m2k: float | None = Field(default=0.35, gt=0.0, le=10.0)
    a_opaque_m2: float | None = Field(default=None, gt=0.0)

    h_tr_w_w_per_k: float | None = Field(default=None, ge=0.0)
    u_window_w_per_m2k: float | None = Field(default=1.4, ge=0.0, le=10.0)
    a_window_m2: float | None = Field(default=None, ge=0.0)

    h_ve_w_per_k: float | None = Field(default=None, ge=0.0)
    ach: float | None = Field(default=0.5, ge=0.0, le=20.0)
    volume_m3: float | None = Field(default=None, gt=0.0)

    # Simulation horizon & forcing (ergonomic kW and dt_hours; converted to W and dt_seconds in service)
    t_m_init_c: float = Field(default=21.0, ge=-30.0, le=50.0)
    t_out_c: list[float] | None = Field(default=None, min_length=1, max_length=8760)
    t_sup_c: list[float] | float | None = None
    internal_gains_kw: list[float] | float = Field(default=0.0)
    solar_gains_kw: list[float] | float = Field(default=0.0)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)

    # Comfort bounds & HVAC capacity [kW]
    comfort_category: ComfortCategory | None = "II"
    t_min_c: float | None = Field(default=None, ge=5.0, le=35.0)
    t_max_c: float | None = Field(default=None, ge=5.0, le=40.0)
    t_heat_set_c: float | None = Field(default=21.0, ge=5.0, le=35.0)
    t_cool_set_c: float | None = Field(default=25.0, ge=5.0, le=40.0)
    max_heat_kw: float = Field(default=25.0, gt=0.0, le=100_000.0)
    max_cool_kw: float | None = Field(default=15.0, ge=0.0, le=100_000.0)

    flexibility_horizon_steps: int | None = Field(default=None, ge=1, le=8760)
    include_series: bool = True
    preset_label: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _validate_bounds(self) -> ThermalFlexRequest:
        if (
            self.t_min_c is not None
            and self.t_max_c is not None
            and self.t_min_c > self.t_max_c
        ):
            raise ValueError("t_min_c must be <= t_max_c.")
        if (
            self.t_heat_set_c is not None
            and self.t_cool_set_c is not None
            and self.t_heat_set_c > self.t_cool_set_c
        ):
            raise ValueError("t_heat_set_c must be <= t_cool_set_c.")
        return self


class ThermalComfortBand(BaseModel):
    """Resolved EN 16798-1 indoor operative temperature comfort bounds."""

    model_config = STRICT_CONFIG

    category: ComfortCategory | None = None
    t_min_c: float
    t_max_c: float


class ThermalFlexBaselineDelta(BaseModel):
    """Baseline setpoint control vs flexible pre-heating / coasting shift metrics."""

    model_config = STRICT_CONFIG

    preheat_shift_kwh_th: float
    shed_shift_kwh_th: float
    preheat_stored_mass_kwh_th: float
    preheat_hours: float
    coasting_hours: float
    comfort_compliance_pct: float
    time_constant_hours: float
    baseline_heating_kwh_th: float
    baseline_cooling_kwh_th: float
    underheat_kh: float
    overheat_kh: float
    theoretical_band_storage_kwh_th: float
    energy_balance_reconciled: bool


class ThermalFlexSeries(BaseModel):
    """Per-step thermal trajectory and HVAC power profiles [kW] for charting."""

    model_config = STRICT_CONFIG

    t_out_c: list[float]
    t_op_c: list[float]
    t_air_c: list[float]
    t_m_c: list[float]
    hvac_power_kw: list[float]
    envelope_loss_kw: list[float]
    comfort_min_c: list[float]
    comfort_max_c: list[float]


class ThermalFlexResponse(BaseModel):
    """Response payload for 5R1C building thermal envelope flexibility assessment."""

    model_config = STRICT_CONFIG

    data_source: DataSourceKind
    is_sample: bool
    preset_label: str | None = None
    environment_id: int | None = None
    environment_name: str | None = None
    building_id: int | None = None
    building_name: str | None = None
    hydration_notes: list[str]
    unit_conversions: dict[str, float]
    comfort_band: ThermalComfortBand
    baseline_delta: ThermalFlexBaselineDelta
    parameters: dict[str, Any]
    summary: dict[str, Any]
    thermal_flexibility: dict[str, Any]
    series: ThermalFlexSeries | None = None


# ---------------------------------------------------------------------------
# 2. Multi-Carrier Sector-Coupling Flexibility (kW / dt_hours)
# ---------------------------------------------------------------------------
class SectorBessInput(BaseModel):
    """Battery energy storage parameters for sector-coupling evaluation."""

    model_config = STRICT_CONFIG

    capacity_kwh: float = Field(..., gt=0.0)
    max_charge_kw: float = Field(..., ge=0.0)
    max_discharge_kw: float = Field(..., ge=0.0)
    min_soc: float = Field(default=0.1, ge=0.0, le=1.0)
    max_soc: float = Field(default=0.9, gt=0.0, le=1.0)
    initial_soc: float = Field(default=0.5, ge=0.0, le=1.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    dispatch_kw: list[float] | float = 0.0


class SectorHeatPumpInput(BaseModel):
    """EN 14511 / EN 14825 heat pump parameters for sector-coupling evaluation."""

    model_config = STRICT_CONFIG

    rated_thermal_kw: float = Field(..., gt=0.0)
    source_temp_c: list[float] | float = 5.0
    sink_temp_c: list[float] | float = 45.0
    source_out_temp_delta_c: float = Field(default=0.0, ge=0.0)
    sink_in_temp_delta_c: float = Field(default=0.0, ge=0.0)
    quality_grade: float = Field(default=0.45, gt=0.0, le=1.0)
    degradation_coeff: float = Field(default=0.25, ge=0.0, le=1.0)
    cop_min: float = Field(default=1.0, gt=0.0)
    cop_max: float = Field(default=8.0, gt=0.0)
    bivalent_temp_c: float = Field(default=-7.0, gt=-273.15)
    operation_limit_temp_c: float = Field(default=-15.0, gt=-273.15)
    enable_backup_heater: bool = True
    require_tes_backing: bool = True
    thermal_dispatch_kw: list[float] | float | None = None


class SectorThermalStorageInput(BaseModel):
    """Sensible thermal energy storage tank parameters."""

    model_config = STRICT_CONFIG

    volume_liters: float | None = Field(default=None, gt=0.0)
    mass_kg: float | None = Field(default=None, gt=0.0)
    density_kg_per_l: float = Field(default=1.0, gt=0.0)
    specific_heat_kj_per_kg_k: float = Field(default=4.186, gt=0.0)
    temp_min_c: float = Field(default=35.0, gt=-273.15)
    temp_max_c: float = Field(default=75.0, gt=-273.15)
    initial_temp_c: float = Field(default=55.0, gt=-273.15)
    ambient_temp_c: list[float] | float = 20.0
    ua_w_per_k: float = Field(default=2.0, ge=0.0)
    max_charge_kw: float = Field(..., ge=0.0)
    max_discharge_kw: float = Field(..., ge=0.0)
    charge_efficiency: float = Field(default=0.98, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.98, gt=0.0, le=1.0)
    charge_request_kw: list[float] | None = None
    discharge_request_kw: list[float] | None = None


class SectorChpInput(BaseModel):
    """CHP cogeneration unit parameters."""

    model_config = STRICT_CONFIG

    rated_electric_kw: float = Field(..., gt=0.0)
    eta_el: float = Field(default=0.35, gt=0.0, le=1.0)
    eta_th: float = Field(default=0.50, gt=0.0, le=1.0)
    min_load_ratio: float = Field(default=0.4, ge=0.0, le=1.0)
    dispatch_electric_kw: list[float] | float = 0.0
    allow_shutdown: bool = True


class SectorP2xInput(BaseModel):
    """Power-to-hydrogen electrolyser + H2 buffer tank parameters."""

    model_config = STRICT_CONFIG

    rated_electric_kw: float = Field(..., gt=0.0)
    eta_el_to_h2: float = Field(default=0.65, gt=0.0, le=1.0)
    min_load_ratio: float = Field(default=0.15, ge=0.0, le=1.0)
    standby_kw: float = Field(default=0.0, ge=0.0)
    h2_storage_capacity_kg: float = Field(..., gt=0.0)
    initial_h2_kg: float = Field(default=0.0, ge=0.0)
    min_h2_kg: float = Field(default=0.0, ge=0.0)
    electric_input_request_kw: list[float] | float = 0.0
    h2_demand_kg: list[float] | float = 0.0


class SectorEvSessionInput(BaseModel):
    """Single EV smart charging / V2G session for sector-coupling coordination."""

    model_config = STRICT_CONFIG

    session_id: str | None = None
    arrival_step: int = Field(..., ge=0)
    departure_step: int = Field(..., ge=1)
    battery_capacity_kwh: float = Field(..., gt=0.0)
    initial_soc: float = Field(..., ge=0.0, le=1.0)
    target_soc: float = Field(..., ge=0.0, le=1.0)
    min_soc: float = Field(default=0.1, ge=0.0, le=1.0)
    max_soc: float = Field(default=1.0, gt=0.0, le=1.0)
    max_charge_kw: float = Field(..., gt=0.0)
    max_discharge_kw: float = Field(default=0.0, ge=0.0)
    charge_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    ramp_rate_kw_per_step: float | None = Field(default=None, gt=0.0)
    proposed_profile_kw: list[float] | None = None


class SectorEvInput(BaseModel):
    """EV charging fleet block for sector-coupling coordination."""

    model_config = STRICT_CONFIG

    sessions: list[SectorEvSessionInput]
    schedule_limit_kw: list[float] | float | None = None
    v2g_export_limit_kw: list[float] | float | None = None


class SectorCouplingRequest(BaseModel):
    """Request payload for multi-energy cross-carrier flexibility assessment."""

    model_config = STRICT_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    horizon_steps: int = Field(default=24, ge=1, le=8760)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    base_electric_load_kw: list[float] | float = Field(default=0.0)
    thermal_demand_kw: list[float] | float = Field(default=0.0)
    pv_generation_kw: list[float] | float | None = None
    bess: SectorBessInput | None = None
    heat_pump: SectorHeatPumpInput | None = None
    thermal_storage: SectorThermalStorageInput | None = None
    chp: SectorChpInput | None = None
    p2x: SectorP2xInput | None = None
    ev: SectorEvInput | None = None
    hydrate_from_environment: bool = True
    preset_label: str | None = Field(default=None, max_length=120)


class SectorCouplingBaselineDelta(BaseModel):
    """Coupled multi-energy system vs uncoupled electricity-only baseline deltas."""

    model_config = STRICT_CONFIG

    uncoupled_grid_import_kwh: float
    coupled_grid_import_kwh: float
    grid_import_delta_kwh: float
    uncoupled_self_consumption_pct: float
    coupled_self_consumption_pct: float
    self_consumption_delta_pct: float
    uncoupled_thermal_deficit_kwh: float
    coupled_thermal_deficit_kwh: float
    thermal_served_gain_kwh: float
    peak_flex_up_kw: float
    peak_flex_down_kw: float
    total_flex_up_kwh: float
    total_flex_down_kwh: float
    energy_conserved: bool


class SectorCouplingResponse(BaseModel):
    """Response payload for cross-carrier sector-coupling flexibility."""

    model_config = STRICT_CONFIG

    data_source: DataSourceKind
    is_sample: bool
    preset_label: str | None = None
    environment_id: int | None = None
    environment_name: str | None = None
    hydration_notes: list[str]
    horizon_steps: int
    dt_hours: float
    active_subsystems: list[str]
    baseline_delta: SectorCouplingBaselineDelta
    summary_kpis: dict[str, float]
    uncoupled_summary_kpis: dict[str, float]
    energy_conservation: dict[str, Any]
    flex_up_kw: list[float]
    flex_down_kw: list[float]
    flex_by_asset: dict[str, dict[str, list[float]]]
    carriers: dict[str, dict[str, list[float]]]


# ---------------------------------------------------------------------------
# 3. 4GDH / 5GDHC District Heating Network Hydraulics & EN 13941 Thermal Loss
# ---------------------------------------------------------------------------
class DhnNodeInput(BaseModel):
    """Node in a rooted-tree district heating topology."""

    model_config = STRICT_CONFIG

    id: str = Field(..., min_length=1, max_length=120)
    type: DhnNodeType


class DhnSegmentInput(BaseModel):
    """Buried pre-insulated pipe segment connecting two DHN nodes."""

    model_config = STRICT_CONFIG

    id: str = Field(..., min_length=1, max_length=120)
    from_node: str = Field(..., min_length=1, max_length=120)
    to_node: str = Field(..., min_length=1, max_length=120)
    length_m: float = Field(..., gt=0.0)
    inner_diameter_m: float = Field(..., gt=0.0)
    outer_diameter_m: float | None = Field(default=None, gt=0.0)
    jacket_diameter_m: float | None = Field(default=None, gt=0.0)
    insulation_conductivity_w_m_k: float | None = Field(default=None, gt=0.0)
    soil_conductivity_w_m_k: float | None = Field(default=None, gt=0.0)
    burial_depth_m: float | None = Field(default=None, gt=0.0)
    configuration: PipeConfiguration | None = None
    pipe_spacing_m: float | None = Field(default=None, gt=0.0)
    twin_mutual_factor: float | None = Field(default=None, ge=0.0, lt=0.5)
    roughness_m: float | None = Field(default=None, ge=0.0)
    minor_loss_zeta: float | None = Field(default=None, ge=0.0)
    max_velocity_m_s: float | None = Field(default=None, gt=0.0)
    max_dp_pa_per_m: float | None = Field(default=None, gt=0.0)
    round_trip: bool | None = None


class DhnSupplyCurveInput(BaseModel):
    """Weather-compensated district heating supply temperature curve."""

    model_config = STRICT_CONFIG

    t_outdoor_design_c: float = -10.0
    t_outdoor_cutoff_c: float = 15.0
    t_supply_max_c: float = 70.0
    t_supply_min_c: float = 50.0


class DistrictHeatingRequest(BaseModel):
    """Request payload for 4GDH / 5GDHC network hydraulics and EN 13941 heat-loss evaluation."""

    model_config = STRICT_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    nodes: list[DhnNodeInput] = Field(..., min_length=2)
    segments: list[DhnSegmentInput] = Field(..., min_length=1)
    substation_demands_kw: dict[str, list[float]] = Field(..., min_length=1)
    supply_temp_c: list[float] | float | None = 55.0
    return_temp_c: list[float] | float | None = 30.0
    delta_t_c: float | None = Field(default=None, gt=0.0)
    outdoor_temp_c: list[float] | float | None = None
    supply_curve: DhnSupplyCurveInput | None = None
    ground_temp_c: list[float] | float = 10.0
    timestep_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    pump_efficiency: float = Field(default=0.70, gt=0.0, le=1.0)
    max_velocity_m_s: float = Field(default=2.5, gt=0.0)
    max_dp_pa_per_m: float = Field(default=250.0, gt=0.0)
    configuration: PipeConfiguration = "single_pair"
    max_source_capacity_kw: float | None = Field(default=None, gt=0.0)
    include_timeseries: bool = True
    compare_3gdh_baseline: bool = True
    baseline_supply_temp_c: float = Field(default=80.0, gt=0.0, le=140.0)
    baseline_return_temp_c: float = Field(default=50.0, gt=0.0, le=130.0)
    preset_label: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _validate_baseline_temps(self) -> DistrictHeatingRequest:
        if self.compare_3gdh_baseline and (
            self.baseline_supply_temp_c <= self.baseline_return_temp_c
        ):
            raise ValueError(
                "baseline_supply_temp_c must be strictly greater than baseline_return_temp_c."
            )
        return self


class DistrictHeatingBaselineDelta(BaseModel):
    """Candidate 4GDH/5GDHC network vs 3GDH high-temperature reference baseline."""

    model_config = STRICT_CONFIG

    baseline_compared: bool
    baseline_generation: str
    baseline_supply_temp_c: float
    baseline_return_temp_c: float
    baseline_heat_loss_kwh: float
    candidate_heat_loss_kwh: float
    heat_loss_reduction_kwh: float
    heat_loss_reduction_pct: float
    baseline_thermal_efficiency_pct: float
    candidate_thermal_efficiency_pct: float
    thermal_efficiency_delta_pct: float
    baseline_pump_energy_kwh: float
    candidate_pump_energy_kwh: float
    pump_energy_delta_kwh: float
    network_generation: str


class DistrictHeatingResponse(BaseModel):
    """Response payload for district heating network evaluation."""

    model_config = STRICT_CONFIG

    data_source: DataSourceKind
    is_sample: bool
    preset_label: str | None = None
    environment_id: int | None = None
    environment_name: str | None = None
    building_count: int | None = None
    connected_to_network_count: int | None = None
    hydration_notes: list[str]
    topology: dict[str, Any]
    summary: dict[str, Any]
    energy_balance: dict[str, Any]
    kpis: dict[str, Any]
    segments: list[dict[str, Any]]
    bottleneck_segments: list[dict[str, Any]]
    hydraulic_compliant: bool
    energy_reconciled: bool
    baseline_delta: DistrictHeatingBaselineDelta
    timeseries: dict[str, list[float]] | None = None
