"""Pydantic v2 request and response schemas for C&I demand-response flexibility endpoints."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

MIN_HORIZON_STEPS = 4
MAX_HORIZON_STEPS = 720
MAX_JOBS = 50
MAX_DR_EVENTS = 50


def _ensure_non_negative_series(values: list[float], field_name: str) -> None:
    for idx, value in enumerate(values):
        if not math.isfinite(value) or value < 0.0:
            raise ValueError(f"{field_name}[{idx}] must be a finite value >= 0")


def _ensure_matching_length_or_scalar(
    value: float | list[float] | None,
    expected_len: int,
    field_name: str,
    *,
    non_negative: bool = False,
) -> None:
    if value is None:
        return
    if isinstance(value, list):
        if len(value) != expected_len:
            raise ValueError(
                f"{field_name} length ({len(value)}) must match horizon length ({expected_len})"
            )
        if non_negative:
            _ensure_non_negative_series(value, field_name)
    elif non_negative and value < 0.0:
        raise ValueError(f"{field_name} must be >= 0")


class HydratedEnvironmentMetadata(BaseModel):
    """Provenance metadata describing DB parameters hydrated from an owned environment."""

    environment_id: int
    environment_name: str
    country: str
    transformer_capacity_kw: float | None = None
    solar_pv_kw: float = 0.0
    battery_capacity_kwh: float = 0.0
    battery_power_kw: float = 0.0
    default_emission_factor_kg_per_kwh: float
    applied_fields: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Industrial Batch DAG DR (EUR/MWh prices, kW loads)
# ---------------------------------------------------------------------------


class IndustrialBatchJobInput(BaseModel):
    """Single batch manufacturing job with release/deadline window and DAG predecessors."""

    model_config = STRICT_SCHEMA_CONFIG

    job_id: str = Field(..., min_length=1, max_length=128)
    duration_steps: int = Field(..., ge=1, le=MAX_HORIZON_STEPS)
    power_kw: float | list[float]
    release_step: int = Field(default=0, ge=0, le=MAX_HORIZON_STEPS - 1)
    deadline_step: int = Field(..., ge=1, le=MAX_HORIZON_STEPS)
    predecessors: list[str] = Field(default_factory=list, max_length=MAX_JOBS)
    interruptible: bool = False
    shed_compensation_eur_per_mwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_job(self) -> IndustrialBatchJobInput:
        if self.release_step + self.duration_steps > self.deadline_step:
            raise ValueError(
                f"Job '{self.job_id}' window [{self.release_step}, {self.deadline_step}) "
                f"cannot fit duration_steps={self.duration_steps}"
            )
        if isinstance(self.power_kw, list):
            if len(self.power_kw) != self.duration_steps:
                raise ValueError(
                    f"Job '{self.job_id}' power_kw length ({len(self.power_kw)}) "
                    f"must equal duration_steps ({self.duration_steps})"
                )
            _ensure_non_negative_series(
                self.power_kw, f"jobs['{self.job_id}'].power_kw"
            )
        elif self.power_kw < 0.0:
            raise ValueError(f"Job '{self.job_id}' power_kw must be >= 0")
        return self


class IndustrialDREventInput(BaseModel):
    """Optional demand-response curtailment window with EUR/MWh incentive."""

    model_config = STRICT_SCHEMA_CONFIG

    event_id: str = Field(..., min_length=1, max_length=128)
    start_step: int = Field(..., ge=0, le=MAX_HORIZON_STEPS - 1)
    end_step: int = Field(..., ge=1, le=MAX_HORIZON_STEPS)
    incentive_eur_per_mwh: float = Field(default=0.0, ge=0.0)
    target_shed_kw: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _validate_event_window(self) -> IndustrialDREventInput:
        if self.end_step <= self.start_step:
            raise ValueError(
                f"DR event '{self.event_id}' end_step ({self.end_step}) "
                f"must be > start_step ({self.start_step})"
            )
        return self


class IndustrialBatchDRRequest(BaseModel):
    """Request payload for industrial batch DAG load-shifting and DR valuation."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    electricity_price_eur_per_mwh: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    base_load_kw: list[float] | None = None
    p_site_max_kw: float | list[float] | None = None
    grid_ef_kg_per_kwh: float | list[float] | None = None
    carbon_price_eur_per_tco2: float = Field(default=0.0, ge=0.0)
    peak_tariff_eur_per_kw: float = Field(default=0.0, ge=0.0)
    jobs: list[IndustrialBatchJobInput] = Field(..., min_length=1, max_length=MAX_JOBS)
    dr_events: list[IndustrialDREventInput] = Field(
        default_factory=list, max_length=MAX_DR_EVENTS
    )

    @model_validator(mode="after")
    def _validate_horizon_consistency(self) -> IndustrialBatchDRRequest:
        horizon = len(self.electricity_price_eur_per_mwh)
        _ensure_matching_length_or_scalar(
            self.base_load_kw, horizon, "base_load_kw", non_negative=True
        )
        _ensure_matching_length_or_scalar(
            self.p_site_max_kw, horizon, "p_site_max_kw", non_negative=True
        )
        _ensure_matching_length_or_scalar(
            self.grid_ef_kg_per_kwh, horizon, "grid_ef_kg_per_kwh", non_negative=True
        )
        for job in self.jobs:
            if job.deadline_step > horizon:
                raise ValueError(
                    f"Job '{job.job_id}' deadline_step ({job.deadline_step}) exceeds horizon ({horizon})"
                )
        for event in self.dr_events:
            if event.end_step > horizon:
                raise ValueError(
                    f"DR event '{event.event_id}' end_step ({event.end_step}) exceeds horizon ({horizon})"
                )
        return self


class IndustrialBatchDRResponse(BaseModel):
    """Comparative baseline_asap vs optimized industrial batch DR response."""

    baseline: dict[str, Any]
    optimized: dict[str, Any]
    schedule_feasible: bool
    energy_cost_savings_eur: float
    carbon_cost_savings_eur: float
    co2_reduction_kg: float
    peak_demand_reduction_kw: float
    peak_tariff_savings_eur: float
    dr_incentive_eur: float
    shed_compensation_eur: float
    net_dr_value_eur: float
    total_value_eur: float
    baseline_total_cost_eur: float
    optimized_total_cost_eur: float
    optimized_gross_cost_eur: float
    baseline_batch_energy_kwh: float
    optimized_batch_energy_kwh: float
    shed_batch_energy_kwh: float
    energy_reconciled: bool
    cost_reconciled: bool
    shifted_job_count: int
    shed_job_count: int
    dr_event_results: list[dict[str, Any]]
    hydrated_from_environment: HydratedEnvironmentMetadata | None = None


# ---------------------------------------------------------------------------
# 2. HACCP Cold-Chain Refrigeration DR (t_ambient_c, step_hours, EUR/kWh)
# ---------------------------------------------------------------------------


class ColdChainDRRequest(BaseModel):
    """Request payload for HACCP-safe two-node cold-chain thermal-inertia DR."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    t_ambient_c: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    import_price_eur_per_kwh: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    c_air_kwh_per_k: float = Field(..., gt=0.0)
    c_product_kwh_per_k: float = Field(..., gt=0.0)
    ua_wall_kw_per_k: float = Field(..., ge=0.0)
    ua_air_product_kw_per_k: float = Field(..., ge=0.0)
    q_cool_max_kw: float = Field(..., gt=0.0)
    t_product_min_c: float
    t_product_max_c: float
    t_air_min_c: float | None = None
    t_air_max_c: float | None = None
    t_setpoint_c: float | None = None
    t_air_init_c: float | None = None
    t_product_init_c: float | None = None
    refrigerant: Literal["co2_r744", "ammonia_r717"] = "co2_r744"
    pv_kw: float | list[float] | None = None
    export_price_eur_per_kwh: float | list[float] | None = None
    grid_emission_factor_kg_per_kwh: float | list[float] | None = None
    q_infiltration_kw: float | list[float] | None = None
    defrost_heat_kw: float | list[float] | None = None
    aux_elec_kw: float | list[float] | None = None
    peak_demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    allow_grid_export: bool = True
    max_grid_export_kw: float | None = Field(default=None, ge=0.0)
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_cold_chain(self) -> ColdChainDRRequest:
        horizon = len(self.t_ambient_c)
        if len(self.import_price_eur_per_kwh) != horizon:
            raise ValueError(
                f"import_price_eur_per_kwh length ({len(self.import_price_eur_per_kwh)}) "
                f"must match t_ambient_c length ({horizon})"
            )
        if self.t_product_min_c >= self.t_product_max_c:
            raise ValueError(
                "t_product_min_c must be strictly less than t_product_max_c"
            )
        if (
            self.t_air_min_c is not None
            and self.t_air_max_c is not None
            and self.t_air_min_c >= self.t_air_max_c
        ):
            raise ValueError("t_air_min_c must be strictly less than t_air_max_c")

        _ensure_matching_length_or_scalar(
            self.pv_kw, horizon, "pv_kw", non_negative=True
        )
        _ensure_matching_length_or_scalar(
            self.export_price_eur_per_kwh,
            horizon,
            "export_price_eur_per_kwh",
            non_negative=False,
        )
        _ensure_matching_length_or_scalar(
            self.grid_emission_factor_kg_per_kwh,
            horizon,
            "grid_emission_factor_kg_per_kwh",
            non_negative=True,
        )
        _ensure_matching_length_or_scalar(
            self.q_infiltration_kw, horizon, "q_infiltration_kw", non_negative=True
        )
        _ensure_matching_length_or_scalar(
            self.defrost_heat_kw, horizon, "defrost_heat_kw", non_negative=True
        )
        _ensure_matching_length_or_scalar(
            self.aux_elec_kw, horizon, "aux_elec_kw", non_negative=True
        )
        return self


class ColdChainDRResponse(BaseModel):
    """Baseline thermostatic vs flexible HACCP cold-chain thermal-inertia DR response."""

    refrigerant: str
    step_count: int
    step_hours: float
    horizon_hours: float
    thermal_battery_capacity_kwh_th: float
    product_thermal_capacity_kwh_th: float
    baseline: dict[str, Any]
    flexible: dict[str, Any]
    kpis: dict[str, Any]
    hydrated_from_environment: HydratedEnvironmentMetadata | None = None


# ---------------------------------------------------------------------------
# 3. Data Center Flexibility, N+1 UPS & District Waste-Heat Recovery
# ---------------------------------------------------------------------------


class DatacenterWorkloadInput(BaseModel):
    """Deferrable IT batch workload constrained by SLA release and deadline steps."""

    model_config = STRICT_SCHEMA_CONFIG

    job_id: str = Field(..., min_length=1, max_length=128)
    release_step: int = Field(..., ge=0, le=MAX_HORIZON_STEPS - 1)
    deadline_step: int = Field(..., ge=1, le=MAX_HORIZON_STEPS)
    energy_kwh: float = Field(..., ge=0.0)
    p_max_kw: float = Field(..., ge=0.0)

    @model_validator(mode="after")
    def _validate_window(self) -> DatacenterWorkloadInput:
        if self.deadline_step <= self.release_step:
            raise ValueError(
                f"Workload '{self.job_id}' deadline_step ({self.deadline_step}) "
                f"must be > release_step ({self.release_step})"
            )
        return self


class DatacenterUpsInput(BaseModel):
    """N+1 UPS battery configuration for peak shaving and arbitrage above autonomy reserve."""

    model_config = STRICT_SCHEMA_CONFIG

    enabled: bool = True
    capacity_kwh: float = Field(..., gt=0.0)
    p_charge_max_kw: float | None = Field(default=None, ge=0.0)
    p_discharge_max_kw: float | None = Field(default=None, ge=0.0)
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0)
    soc_min_fraction: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max_fraction: float = Field(default=0.95, ge=0.0, le=1.0)
    soc_initial_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    autonomy_minutes: float = Field(default=10.0, ge=0.0)
    critical_it_kw: float | None = Field(default=None, ge=0.0)
    peak_shaving_target_kw: float | None = Field(default=None, ge=0.0)
    cycle_degradation_eur_per_kwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> DatacenterUpsInput:
        if self.soc_min_fraction > self.soc_max_fraction:
            raise ValueError("ups.soc_min_fraction must be <= ups.soc_max_fraction")
        return self


class DatacenterFlexRequest(BaseModel):
    """Request payload for data center workload shifting, UPS reserve, and waste-heat recovery."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    base_it_kw: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    ambient_temp_c: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    electricity_price_eur_per_kwh: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    cooling_type: Literal["air", "liquid", "direct_to_chip"] = "liquid"
    deferrable_workloads: list[DatacenterWorkloadInput] = Field(
        default_factory=list, max_length=MAX_JOBS
    )
    ups: DatacenterUpsInput | None = None
    enable_waste_heat_recovery: bool = True
    p_it_max_kw: float | None = Field(default=None, ge=0.0)
    renewable_kw: list[float] | None = None
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    carbon_price_eur_per_kg: float = Field(default=0.0, ge=0.0)
    grid_emission_factor_kg_per_kwh: float | list[float] | None = None
    heat_price_eur_per_kwh: float | list[float] = Field(default=0.04)
    t_dh_supply_c: float | None = None
    capture_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    grid_renewable_share: float = Field(default=0.0, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_datacenter(self) -> DatacenterFlexRequest:
        horizon = len(self.base_it_kw)
        _ensure_non_negative_series(self.base_it_kw, "base_it_kw")
        if len(self.ambient_temp_c) != horizon:
            raise ValueError(
                f"ambient_temp_c length ({len(self.ambient_temp_c)}) "
                f"must match base_it_kw length ({horizon})"
            )
        if len(self.electricity_price_eur_per_kwh) != horizon:
            raise ValueError(
                f"electricity_price_eur_per_kwh length ({len(self.electricity_price_eur_per_kwh)}) "
                f"must match base_it_kw length ({horizon})"
            )
        _ensure_matching_length_or_scalar(
            self.renewable_kw, horizon, "renewable_kw", non_negative=True
        )
        _ensure_matching_length_or_scalar(
            self.grid_emission_factor_kg_per_kwh,
            horizon,
            "grid_emission_factor_kg_per_kwh",
            non_negative=True,
        )
        _ensure_matching_length_or_scalar(
            self.heat_price_eur_per_kwh,
            horizon,
            "heat_price_eur_per_kwh",
            non_negative=True,
        )
        for workload in self.deferrable_workloads:
            if workload.deadline_step > horizon:
                raise ValueError(
                    f"Workload '{workload.job_id}' deadline_step ({workload.deadline_step}) "
                    f"exceeds horizon ({horizon})"
                )
            max_window_kwh = (
                (workload.deadline_step - workload.release_step)
                * self.dt_hours
                * workload.p_max_kw
            )
            if workload.energy_kwh > max_window_kwh + max(1e-12, 1e-9 * max_window_kwh):
                raise ValueError(
                    f"Workload '{workload.job_id}' requires {workload.energy_kwh} kWh "
                    f"but window capacity is {max_window_kwh} kWh"
                )
        return self


class DatacenterFlexResponse(BaseModel):
    """Comparative baseline vs flexible data center flexibility & ISO/IEC 30134 KPI response."""

    baseline: dict[str, Any]
    flexible: dict[str, Any]
    electricity_cost_savings_eur: float
    carbon_cost_savings_eur: float
    demand_charge_savings_eur: float
    cost_savings_eur: float
    waste_heat_revenue_eur: float
    net_flexibility_value_eur: float
    peak_reduction_kw: float
    peak_reduction_pct: float
    co2_reduction_kg: float
    co2_reduction_pct: float
    water_reduction_liters: float
    kpi_deltas: dict[str, float]
    all_reconciled: bool
    hydrated_from_environment: HydratedEnvironmentMetadata | None = None


# ---------------------------------------------------------------------------
# 4. Chiller Cooling TES (step_hours, chiller.q_max_kw_th, delta)
# ---------------------------------------------------------------------------


class ChillerConfigInput(BaseModel):
    """Commercial chiller plant parameters (ESEER/IPLV and free-cooling economizer)."""

    model_config = STRICT_SCHEMA_CONFIG

    q_max_kw_th: float = Field(..., gt=0.0)
    cop_nominal: float = Field(default=4.5, gt=0.0)
    ambient_rating_c: float | None = None
    ambient_cop_slope_per_c: float | None = Field(default=None, ge=0.0)
    min_plr: float = Field(default=0.2, gt=0.0, le=1.0)
    ice_cop_factor: float = Field(default=0.72, gt=0.0, le=1.0)
    free_cooling_enabled: bool = True
    free_cooling_max_temp_c: float | None = None
    free_cooling_cop: float | None = Field(default=None, gt=0.0)


class TesConfigInput(BaseModel):
    """Chilled-water or ice thermal energy storage configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    storage_type: Literal["chilled_water", "ice"] = "ice"
    capacity_kwh_th: float = Field(default=0.0, ge=0.0)
    max_charge_kw_th: float | None = Field(default=None, ge=0.0)
    max_discharge_kw_th: float | None = Field(default=None, ge=0.0)
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0)
    standby_gain_per_hour: float = Field(default=0.005, ge=0.0, lt=1.0)
    soc_min: float = Field(default=0.05, ge=0.0, le=1.0)
    soc_max: float = Field(default=1.0, ge=0.0, le=1.0)
    soc_init: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_tes_soc(self) -> TesConfigInput:
        if self.soc_min > self.soc_max:
            raise ValueError("tes.soc_min must be <= tes.soc_max")
        if self.soc_init is not None and not (
            self.soc_min <= self.soc_init <= self.soc_max
        ):
            raise ValueError("tes.soc_init must lie within [tes.soc_min, tes.soc_max]")
        return self


class ChillerTesRequest(BaseModel):
    """Request payload for commercial chiller plant + chilled-water or ice TES dispatch."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    cooling_demand_kw_th: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    ambient_temp_c: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    import_price_eur_per_kwh: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    chiller: ChillerConfigInput
    tes: TesConfigInput | None = None
    pv_kw: list[float] | None = None
    export_price_eur_per_kwh: float | list[float] | None = None
    emission_factor_kg_per_kwh: float | list[float] | None = None
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    demand_charge_period_steps: int | None = Field(default=None, ge=1)
    allow_pv_curtailment: bool = True

    @model_validator(mode="after")
    def _validate_chiller_tes(self) -> ChillerTesRequest:
        horizon = len(self.cooling_demand_kw_th)
        _ensure_non_negative_series(self.cooling_demand_kw_th, "cooling_demand_kw_th")
        if len(self.ambient_temp_c) != horizon:
            raise ValueError(
                f"ambient_temp_c length ({len(self.ambient_temp_c)}) "
                f"must match cooling_demand_kw_th length ({horizon})"
            )
        if len(self.import_price_eur_per_kwh) != horizon:
            raise ValueError(
                f"import_price_eur_per_kwh length ({len(self.import_price_eur_per_kwh)}) "
                f"must match cooling_demand_kw_th length ({horizon})"
            )
        _ensure_matching_length_or_scalar(
            self.pv_kw, horizon, "pv_kw", non_negative=True
        )
        _ensure_matching_length_or_scalar(
            self.export_price_eur_per_kwh,
            horizon,
            "export_price_eur_per_kwh",
            non_negative=False,
        )
        _ensure_matching_length_or_scalar(
            self.emission_factor_kg_per_kwh,
            horizon,
            "emission_factor_kg_per_kwh",
            non_negative=True,
        )
        return self


class ChillerTesResponse(BaseModel):
    """Comparative direct-cooling baseline vs flexible TES dispatch response."""

    config: dict[str, Any]
    baseline: dict[str, Any]
    flexible: dict[str, Any]
    delta: dict[str, Any]
    hydrated_from_environment: HydratedEnvironmentMetadata | None = None
