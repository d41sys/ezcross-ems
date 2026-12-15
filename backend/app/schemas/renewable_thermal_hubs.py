"""Pydantic v2 schemas for the Renewable District Thermal & Prosumer Hubs studio."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

MIN_HORIZON_STEPS = 4
MIN_GREENHOUSE_HORIZON_STEPS = 24
MAX_HORIZON_STEPS = 720


def _ensure_finite_scalar(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return value


def _validate_series(
    values: list[float],
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> list[float]:
    if expected_len is not None and len(values) != expected_len:
        raise ValueError(
            f"{name} length ({len(values)}) must match horizon length ({expected_len})"
        )
    for idx, raw in enumerate(values):
        val = _ensure_finite_scalar(raw, f"{name}[{idx}]")
        if min_value is not None:
            if strict_min and val <= min_value:
                raise ValueError(f"{name}[{idx}] must be > {min_value}")
            if not strict_min and val < min_value:
                raise ValueError(f"{name}[{idx}] must be >= {min_value}")
        if max_value is not None:
            if strict_max and val >= max_value:
                raise ValueError(f"{name}[{idx}] must be < {max_value}")
            if not strict_max and val > max_value:
                raise ValueError(f"{name}[{idx}] must be <= {max_value}")
    return values


def _validate_scalar_or_series(
    value: float | list[float] | None,
    horizon: int,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> None:
    if value is None:
        return
    if isinstance(value, list):
        _validate_series(
            value,
            name,
            expected_len=horizon,
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            strict_max=strict_max,
        )
        return
    val = _ensure_finite_scalar(value, name)
    if min_value is not None:
        if strict_min and val <= min_value:
            raise ValueError(f"{name} must be > {min_value}")
        if not strict_min and val < min_value:
            raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None:
        if strict_max and val >= max_value:
            raise ValueError(f"{name} must be < {max_value}")
        if not strict_max and val > max_value:
            raise ValueError(f"{name} must be <= {max_value}")


def _expand_scalar_or_series(
    value: float | list[float],
    horizon: int,
) -> list[float]:
    if isinstance(value, list):
        return value
    return [value] * horizon


# ---------------------------------------------------------------------------
# Engine 1: ISO 9806 Solar Thermal + Stratified PTES (kW_th / kWh / EUR/kWh)
# ---------------------------------------------------------------------------


class SolarCollectorInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    collector_area_m2: float = Field(..., ge=0.0, le=5_000_000.0)
    poa_irradiance_w_m2: list[float] | None = None
    poa_beam_w_m2: list[float] | None = None
    poa_diffuse_w_m2: list[float] | None = None
    ambient_temp_c: float | list[float]
    mean_fluid_temp_c: float | list[float]
    incidence_angle_deg: float | list[float] = 0.0
    eta0: float = Field(default=0.80, ge=0.0, le=1.0)
    a1_w_m2_k: float = Field(default=2.50, ge=0.0, le=50.0)
    a2_w_m2_k2: float = Field(default=0.008, ge=0.0, le=2.0)
    iam_model: Literal["ashrae", "ambrosetti", "biaxial"] = "ashrae"
    iam_b0: float = Field(default=0.15, ge=0.0, le=1.0)
    ambrosetti_r: float = Field(default=3.5, gt=0.0, le=20.0)
    diffuse_iam: float = Field(default=0.90, ge=0.0, le=2.0)
    max_operating_temp_c: float = Field(default=110.0, ge=20.0, le=300.0)
    max_collector_power_kw: float | None = Field(default=None, ge=0.0)
    pump_electric_fraction: float = Field(default=0.015, ge=0.0, le=0.5)
    pump_specific_power_w_m2: float = Field(default=2.0, ge=0.0, le=100.0)
    om_eur_per_kwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_irradiance_choice(self) -> SolarCollectorInput:
        has_total = self.poa_irradiance_w_m2 is not None
        has_beam = self.poa_beam_w_m2 is not None
        has_diffuse = self.poa_diffuse_w_m2 is not None
        if not has_total and not (has_beam and has_diffuse):
            raise ValueError(
                "collector requires either poa_irradiance_w_m2 or both "
                "poa_beam_w_m2 and poa_diffuse_w_m2"
            )
        if has_beam != has_diffuse:
            raise ValueError(
                "collector.poa_beam_w_m2 and collector.poa_diffuse_w_m2 must be "
                "provided together"
            )
        return self


class PtesInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    volume_m3: float = Field(..., gt=0.0, le=2_000_000.0)
    depth_m: float = Field(default=15.0, gt=0.0, le=100.0)
    sidewall_slope_deg: float = Field(default=30.0, gt=0.0, le=90.0)
    n_layers: StrictInt = Field(default=6, ge=1, le=20)
    u_lid_w_m2_k: float = Field(default=0.15, ge=0.0, le=10.0)
    u_side_w_m2_k: float = Field(default=0.25, ge=0.0, le=10.0)
    u_bot_w_m2_k: float = Field(default=0.20, ge=0.0, le=10.0)
    t_min_c: float = Field(default=35.0, ge=5.0, le=100.0)
    t_max_c: float = Field(default=90.0, ge=10.0, le=150.0)
    ground_temp_c: float | list[float] = 10.0
    ptes_max_charge_kw: float = Field(default=1500.0, ge=0.0)
    ptes_max_discharge_kw: float = Field(default=1500.0, ge=0.0)
    eta_charge: float = Field(default=0.98, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.98, gt=0.0, le=1.0)
    initial_soc_fraction: float = Field(default=0.45, ge=0.0, le=1.0)
    ptes_min_soc_kwh: float = Field(default=0.0, ge=0.0)
    ptes_initial_soc_kwh: float | None = Field(default=None, ge=0.0)
    ptes_capacity_kwh: float | None = Field(default=None, gt=0.0)
    throughput_cost_eur_per_kwh: float = Field(default=0.0, ge=0.0)
    enable_buoyancy_mixing: bool = True

    @model_validator(mode="after")
    def _validate_ptes_bounds(self) -> PtesInput:
        if self.t_max_c <= self.t_min_c:
            raise ValueError("ptes.t_max_c must be > ptes.t_min_c")
        if (
            self.ptes_capacity_kwh is not None
            and self.ptes_min_soc_kwh > self.ptes_capacity_kwh
        ):
            raise ValueError("ptes.ptes_min_soc_kwh must be <= ptes.ptes_capacity_kwh")
        if (
            self.ptes_initial_soc_kwh is not None
            and self.ptes_initial_soc_kwh < self.ptes_min_soc_kwh
        ):
            raise ValueError(
                "ptes.ptes_initial_soc_kwh must be >= ptes.ptes_min_soc_kwh"
            )
        if (
            self.ptes_initial_soc_kwh is not None
            and self.ptes_capacity_kwh is not None
            and self.ptes_initial_soc_kwh > self.ptes_capacity_kwh
        ):
            raise ValueError(
                "ptes.ptes_initial_soc_kwh must be <= ptes.ptes_capacity_kwh"
            )
        return self


class SolarPtesHeatPumpInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    max_thermal_kw: float = Field(default=0.0, ge=0.0)
    source_temp_c: float | list[float] | None = None
    supply_temp_c: float | list[float] = 75.0
    carnot_efficiency: float = Field(default=0.50, gt=0.0, le=1.0)
    min_cop: float = Field(default=1.5, gt=1.0, le=15.0)
    max_cop: float = Field(default=6.0, gt=1.0, le=15.0)
    cop: float | list[float] | None = None
    om_eur_per_kwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_cop_bounds(self) -> SolarPtesHeatPumpInput:
        if self.min_cop > self.max_cop:
            raise ValueError("heat_pump.min_cop must be <= heat_pump.max_cop")
        return self


class SolarPtesBackupInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    max_power_kw: float | None = Field(default=None, ge=0.0)
    efficiency: float = Field(default=0.90, gt=0.0, le=1.0)
    emission_factor_kg_per_kwh_fuel: float = Field(default=0.202, ge=0.0)
    om_eur_per_kwh: float = Field(default=0.0, ge=0.0)


class SolarPtesEconomicsInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    collector_capex_eur_per_m2: float = Field(default=250.0, ge=0.0)
    ptes_capex_eur_per_m3: float = Field(default=45.0, ge=0.0)
    hp_capex_eur_per_kw: float = Field(default=650.0, ge=0.0)
    backup_capex_eur: float = Field(default=0.0, ge=0.0)
    fixed_om_eur_per_year: float | None = Field(default=None, ge=0.0)
    discount_rate: float = Field(default=0.05, ge=0.0, le=0.5)
    project_lifetime_years: StrictInt = Field(default=25, ge=1, le=100)
    grid_emission_factor_kg_per_kwh: float | list[float] | None = None
    gas_baseline_efficiency: float = Field(default=0.90, gt=0.0, le=1.0)
    gas_baseline_emission_factor_kg_per_kwh: float = Field(default=0.202, ge=0.0)


class SolarPtesRequest(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    environment_id: StrictInt | None = Field(default=None, ge=1)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    demand_kw: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    electricity_price_eur_per_kwh: float | list[float]
    backup_heat_price_eur_per_kwh: float | list[float] | None = None
    fuel_price_eur_per_kwh: float | list[float] | None = None
    collector: SolarCollectorInput
    ptes: PtesInput
    heat_pump: SolarPtesHeatPumpInput | None = None
    backup: SolarPtesBackupInput | None = None
    economics: SolarPtesEconomicsInput | None = None
    allow_solar_curtailment: bool = True
    run_stratified_simulation: bool = True
    terminal_mode: Literal["free", "fixed", "bounds"] = "free"
    terminal_target_kwh: float | None = Field(default=None, ge=0.0)
    terminal_min_kwh: float | None = Field(default=None, ge=0.0)
    terminal_max_kwh: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _validate_horizon_alignment(self) -> SolarPtesRequest:
        horizon = len(self.demand_kw)
        _validate_series(self.demand_kw, "demand_kw", min_value=0.0)
        _validate_scalar_or_series(
            self.electricity_price_eur_per_kwh,
            horizon,
            "electricity_price_eur_per_kwh",
        )
        _validate_scalar_or_series(
            self.backup_heat_price_eur_per_kwh,
            horizon,
            "backup_heat_price_eur_per_kwh",
            min_value=0.0,
        )
        _validate_scalar_or_series(
            self.fuel_price_eur_per_kwh,
            horizon,
            "fuel_price_eur_per_kwh",
            min_value=0.0,
        )
        if self.collector.poa_irradiance_w_m2 is not None:
            _validate_series(
                self.collector.poa_irradiance_w_m2,
                "collector.poa_irradiance_w_m2",
                expected_len=horizon,
                min_value=0.0,
            )
        if self.collector.poa_beam_w_m2 is not None:
            _validate_series(
                self.collector.poa_beam_w_m2,
                "collector.poa_beam_w_m2",
                expected_len=horizon,
                min_value=0.0,
            )
        if self.collector.poa_diffuse_w_m2 is not None:
            _validate_series(
                self.collector.poa_diffuse_w_m2,
                "collector.poa_diffuse_w_m2",
                expected_len=horizon,
                min_value=0.0,
            )
        _validate_scalar_or_series(
            self.collector.ambient_temp_c, horizon, "collector.ambient_temp_c"
        )
        _validate_scalar_or_series(
            self.collector.mean_fluid_temp_c, horizon, "collector.mean_fluid_temp_c"
        )
        _validate_scalar_or_series(
            self.collector.incidence_angle_deg,
            horizon,
            "collector.incidence_angle_deg",
            min_value=-90.0,
            max_value=90.0,
        )
        _validate_scalar_or_series(
            self.ptes.ground_temp_c, horizon, "ptes.ground_temp_c"
        )
        if self.heat_pump is not None:
            _validate_scalar_or_series(
                self.heat_pump.source_temp_c, horizon, "heat_pump.source_temp_c"
            )
            _validate_scalar_or_series(
                self.heat_pump.supply_temp_c, horizon, "heat_pump.supply_temp_c"
            )
            _validate_scalar_or_series(
                self.heat_pump.cop,
                horizon,
                "heat_pump.cop",
                min_value=1.0,
                strict_min=True,
            )
        if self.economics is not None:
            _validate_scalar_or_series(
                self.economics.grid_emission_factor_kg_per_kwh,
                horizon,
                "economics.grid_emission_factor_kg_per_kwh",
                min_value=0.0,
            )
        if (
            self.terminal_min_kwh is not None
            and self.terminal_max_kwh is not None
            and self.terminal_min_kwh > self.terminal_max_kwh
        ):
            raise ValueError("terminal_min_kwh must be <= terminal_max_kwh")
        return self


class SolarPtesResponse(BaseModel):
    collector: dict[str, Any]
    ptes_geometry: dict[str, Any]
    stratified_ptes: dict[str, Any] | None
    hp_cop_series: list[float]
    dispatch: dict[str, Any]
    kpis: dict[str, Any]
    hydrated_from_environment: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Engine 2: Deep Geothermal Doublet + Binary ORC (MW_th / MWh / EUR/MWh)
# ---------------------------------------------------------------------------


class GeothermalTimeSeriesInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    heat_demand_mw_th: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    electricity_price_eur_per_mwh: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    ambient_temp_c: float | list[float]
    dt_hours: float | list[float] = 1.0
    dh_supply_temp_c: float | list[float] = 85.0
    dh_return_temp_c: float | list[float] = 50.0
    brine_prod_temp_c: float | list[float] | None = None
    gas_price_eur_per_mwh: float | list[float] | None = None

    @model_validator(mode="after")
    def _validate_time_series(self) -> GeothermalTimeSeriesInput:
        horizon = len(self.heat_demand_mw_th)
        _validate_series(
            self.heat_demand_mw_th, "time_series.heat_demand_mw_th", min_value=0.0
        )
        _validate_series(
            self.electricity_price_eur_per_mwh,
            "time_series.electricity_price_eur_per_mwh",
            expected_len=horizon,
        )
        _validate_scalar_or_series(
            self.ambient_temp_c,
            horizon,
            "time_series.ambient_temp_c",
            min_value=-50.0,
            max_value=60.0,
        )
        _validate_scalar_or_series(
            self.dt_hours,
            horizon,
            "time_series.dt_hours",
            min_value=0.0,
            max_value=24.0,
            strict_min=True,
        )
        _validate_scalar_or_series(
            self.dh_supply_temp_c,
            horizon,
            "time_series.dh_supply_temp_c",
            min_value=20.0,
            max_value=150.0,
        )
        _validate_scalar_or_series(
            self.dh_return_temp_c,
            horizon,
            "time_series.dh_return_temp_c",
            min_value=10.0,
            max_value=140.0,
        )
        _validate_scalar_or_series(
            self.brine_prod_temp_c,
            horizon,
            "time_series.brine_prod_temp_c",
            min_value=10.0,
            max_value=250.0,
        )
        _validate_scalar_or_series(
            self.gas_price_eur_per_mwh,
            horizon,
            "time_series.gas_price_eur_per_mwh",
            min_value=0.0,
        )

        sup = _expand_scalar_or_series(self.dh_supply_temp_c, horizon)
        ret = _expand_scalar_or_series(self.dh_return_temp_c, horizon)
        for idx in range(horizon):
            if sup[idx] <= ret[idx]:
                raise ValueError(
                    f"time_series.dh_supply_temp_c[{idx}] ({sup[idx]}) must be > "
                    f"time_series.dh_return_temp_c[{idx}] ({ret[idx]})"
                )
        return self


class GeothermalDoubletInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    production_temp_c: float = Field(default=135.0, ge=10.0, le=250.0)
    min_reinjection_temp_c: float = Field(default=55.0, ge=5.0, le=240.0)
    max_flow_rate_m3_h: float = Field(default=220.0, ge=0.0)
    salinity_ppm: float = Field(default=120_000.0, ge=0.0, le=350_000.0)
    pressure_mpa: float = Field(default=2.0, ge=0.1, le=60.0)
    static_pressure_drop_bar: float = Field(default=12.0, ge=0.0)
    reservoir_resistance_bar_per_m3_h: float = Field(default=0.08, ge=0.0)
    friction_coeff_bar_per_m3_h2: float = Field(default=0.00025, ge=0.0)
    esp_efficiency: float = Field(default=0.68, gt=0.0, le=1.0)
    flow_segments: StrictInt = Field(default=8, ge=1, le=64)
    brine_vom_eur_per_m3: float = Field(default=0.02, ge=0.0)


class GeothermalOrcConfigInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    enabled: bool = True
    cogeneration_mode: Literal["parallel", "series"] = "parallel"
    carnot_fraction: float = Field(default=0.42, gt=0.0, le=0.95)
    condenser_approach_k: float = Field(default=12.0, gt=0.0, le=50.0)
    pinch_point_k: float = Field(default=8.0, gt=0.0, le=30.0)
    max_efficiency: float = Field(default=0.18, gt=0.0, le=0.6)
    min_brine_inlet_c: float = Field(default=85.0, ge=30.0, le=200.0)
    cooling_parasitic_th_fraction: float = Field(default=0.02, ge=0.0, le=0.3)
    vom_eur_per_mwh_e: float = Field(default=4.0, ge=0.0)


class GeothermalDhInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    hx_effectiveness: float = Field(default=0.88, gt=0.0, le=1.0)
    hp_boost_enabled: bool = True
    hp_carnot_fraction: float = Field(default=0.50, gt=0.0, le=0.9)


class GeothermalAuxiliaryInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    boiler_max_mw_th: float = Field(default=25.0, ge=0.0)
    boiler_efficiency: float = Field(default=0.92, gt=0.0, le=1.05)
    boiler_vom_eur_per_mwh_th: float = Field(default=1.5, ge=0.0)
    aux_hp_max_mw_th: float = Field(default=8.0, ge=0.0)
    aux_hp_cop: float = Field(default=3.2, ge=1.0, le=10.0)
    aux_hp_vom_eur_per_mwh_th: float = Field(default=1.0, ge=0.0)


class GeothermalTesInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    capacity_mwh_th: float = Field(default=80.0, ge=0.0)
    min_soc_mwh_th: float = Field(default=5.0, ge=0.0)
    initial_soc_mwh_th: float = Field(default=35.0, ge=0.0)
    terminal_min_soc_mwh_th: float | None = Field(default=None, ge=0.0)
    terminal_max_soc_mwh_th: float | None = Field(default=None, ge=0.0)
    max_charge_mw_th: float = Field(default=15.0, ge=0.0)
    max_discharge_mw_th: float = Field(default=15.0, ge=0.0)
    charge_efficiency: float = Field(default=0.98, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.98, gt=0.0, le=1.0)
    standby_loss_per_hour: float = Field(default=0.001, ge=0.0, le=1.0)
    throughput_cost_eur_per_mwh_th: float = Field(default=0.25, ge=0.0)

    @model_validator(mode="after")
    def _validate_tes_bounds(self) -> GeothermalTesInput:
        if self.min_soc_mwh_th > self.capacity_mwh_th:
            raise ValueError("tes.min_soc_mwh_th must be <= tes.capacity_mwh_th")
        if not (self.min_soc_mwh_th <= self.initial_soc_mwh_th <= self.capacity_mwh_th):
            raise ValueError(
                "tes.initial_soc_mwh_th must be within [min_soc_mwh_th, capacity_mwh_th]"
            )
        term_min = (
            self.min_soc_mwh_th
            if self.terminal_min_soc_mwh_th is None
            else self.terminal_min_soc_mwh_th
        )
        term_max = (
            self.capacity_mwh_th
            if self.terminal_max_soc_mwh_th is None
            else self.terminal_max_soc_mwh_th
        )
        if term_min < self.min_soc_mwh_th or term_min > self.capacity_mwh_th:
            raise ValueError(
                "tes.terminal_min_soc_mwh_th must be within [min_soc_mwh_th, capacity_mwh_th]"
            )
        if term_max < self.min_soc_mwh_th or term_max > self.capacity_mwh_th:
            raise ValueError(
                "tes.terminal_max_soc_mwh_th must be within [min_soc_mwh_th, capacity_mwh_th]"
            )
        if term_min > term_max:
            raise ValueError(
                "tes.terminal_min_soc_mwh_th must be <= tes.terminal_max_soc_mwh_th"
            )
        return self


class GeothermalEconomicsInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    gas_price_eur_per_mwh: float = Field(default=42.0, ge=0.0)
    carbon_price_eur_per_tco2: float = Field(default=75.0, ge=0.0)
    grid_import_fee_eur_per_mwh: float = Field(default=12.0, ge=0.0)
    gas_emission_factor_tco2_per_mwh_th: float = Field(default=0.202, ge=0.0)
    grid_emission_factor_tco2_per_mwh_e: float | None = Field(default=None, ge=0.0)
    capex_eur: float = Field(default=28_000_000.0, ge=0.0)
    fixed_om_eur_per_year: float = Field(default=650_000.0, ge=0.0)
    discount_rate: float = Field(default=0.06, ge=0.0, le=0.5)
    project_lifetime_years: StrictInt = Field(default=30, ge=1, le=100)


class GeothermalOptionsInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    include_timeseries: bool = True


class GeothermalOrcRequest(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    environment_id: StrictInt | None = Field(default=None, ge=1)
    time_series: GeothermalTimeSeriesInput
    doublet: GeothermalDoubletInput | None = None
    orc: GeothermalOrcConfigInput | None = None
    district_heating: GeothermalDhInput | None = None
    auxiliary: GeothermalAuxiliaryInput | None = None
    tes: GeothermalTesInput | None = None
    economics: GeothermalEconomicsInput | None = None
    options: GeothermalOptionsInput | None = None


class GeothermalOrcResponse(BaseModel):
    horizon_steps: int
    total_hours: float
    cogeneration_mode: str
    optimized: dict[str, Any]
    baseline: dict[str, Any]
    kpis: dict[str, Any]
    hydrated_from_environment: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Engine 3: WtE / Biomass CHP Hub + Flue-Gas Condensation (MW_th / MWh / EUR/MWh)
# ---------------------------------------------------------------------------


class WteBiomassChpRequest(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    environment_id: StrictInt | None = Field(default=None, ge=1)
    heat_demand_mw: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    dt_hours: float | list[float] = 1.0
    elec_price_eur_per_mwh: float | list[float] = 65.0
    ets_price_eur_per_tonne: float | list[float] = 75.0

    # Fuel & flue-gas condensation
    lhv_dry_mj_per_kg: float | list[float] = 18.5
    moisture_fraction: float | list[float] = 0.35
    hydrogen_dry_fraction: float = Field(default=0.06, ge=0.0, le=0.25)
    ash_dry_fraction: float = Field(default=0.08, ge=0.0, le=0.6)
    stoich_dry_air_ratio: float = Field(default=5.8, ge=1.0, le=20.0)
    excess_air_ratio: float = Field(default=1.45, ge=1.0, le=5.0)
    flue_gas_pressure_kpa: float = Field(default=101.325, ge=50.0, le=250.0)
    flue_gas_inlet_temp_c: float | list[float] = 140.0
    dh_return_temp_c: float | list[float] = 45.0
    dh_supply_temp_c: float | list[float] = 85.0
    ambient_temp_c: float | list[float] = 5.0
    direct_cond_pinch_k: float = Field(default=4.0, ge=0.0, le=30.0)
    direct_cond_min_outlet_c: float = Field(default=35.0, ge=10.0, le=120.0)
    direct_cond_hx_eff: float = Field(default=0.90, ge=0.0, le=1.0)
    hp_flue_gas_outlet_c: float = Field(default=30.0, ge=5.0, le=100.0)
    hp_hx_eff: float = Field(default=0.90, ge=0.0, le=1.0)
    hp_evap_approach_k: float = Field(default=4.0, ge=0.0, le=25.0)
    hp_cond_approach_k: float = Field(default=4.0, ge=0.0, le=25.0)
    hp_carnot_eff: float = Field(default=0.52, ge=0.1, le=0.85)
    hp_cop_min: float = Field(default=1.5, ge=1.05, le=10.0)
    hp_cop_max: float = Field(default=8.0, ge=1.05, le=15.0)
    hp_min_lift_k: float = Field(default=10.0, ge=1.0, le=60.0)

    # Extraction-condensing CHP polygon
    boiler_efficiency: float = Field(default=0.88, gt=0.0, le=1.0)
    condensing_electric_efficiency: float = Field(default=0.28, gt=0.0, le=1.0)
    back_pressure_cm: float = Field(default=0.35, gt=0.0)
    power_loss_cv: float = Field(default=0.15, gt=0.0, lt=1.0)
    allow_turbine_bypass: bool = True
    turbine_bypass_efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    max_bypass_fraction: float = Field(default=0.60, ge=0.0, le=1.0)
    fuel_min_mw: float = Field(default=15.0, ge=0.0)
    fuel_max_mw: float = Field(default=60.0, ge=0.0)
    fuel_max_tph: float | None = Field(default=None, gt=0.0)
    fuel_co2_t_per_mwh_lhv: float = Field(default=0.36, ge=0.0)
    fossil_fraction: float = Field(default=0.38, ge=0.0, le=1.0)

    # Costs & capacities
    fuel_cost_eur_per_tonne: float | list[float] = 25.0
    gate_fee_eur_per_tonne: float | list[float] = 65.0
    chp_var_om_eur_per_mwh_fuel: float = Field(default=3.0, ge=0.0)
    direct_cond_om_eur_per_mwh: float = Field(default=0.5, ge=0.0)
    hp_max_thermal_mw: float = Field(default=12.0, ge=0.0)
    hp_var_om_eur_per_mwh: float = Field(default=1.2, ge=0.0)
    aux_boiler_max_mw: float = Field(default=30.0, ge=0.0)
    aux_boiler_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    aux_fuel_cost_eur_per_mwh: float | list[float] = 45.0
    aux_co2_t_per_mwh_fuel: float = Field(default=0.202, ge=0.0)
    aux_var_om_eur_per_mwh: float = Field(default=1.5, ge=0.0)
    heat_dump_cost_eur_per_mwh: float = Field(default=2.0, ge=0.0)
    allow_heat_dump: bool = True
    elec_export_fee_eur_per_mwh: float = Field(default=2.0, ge=0.0)
    hp_elec_grid_adder_eur_per_mwh: float = Field(default=10.0, ge=0.0)

    # TES & waste bunker
    tes_capacity_mwh: float = Field(default=120.0, ge=0.0)
    tes_min_soc_mwh: float = Field(default=10.0, ge=0.0)
    tes_initial_soc_mwh: float | None = Field(default=50.0, ge=0.0)
    tes_terminal_soc_mwh: float | None = Field(default=None, ge=0.0)
    tes_terminal_min_soc_mwh: float | None = Field(default=None, ge=0.0)
    tes_terminal_max_soc_mwh: float | None = Field(default=None, ge=0.0)
    tes_max_charge_mw: float = Field(default=25.0, ge=0.0)
    tes_max_discharge_mw: float = Field(default=25.0, ge=0.0)
    tes_charge_efficiency: float = Field(default=0.98, gt=0.0, le=1.0)
    tes_discharge_efficiency: float = Field(default=0.98, gt=0.0, le=1.0)
    tes_standby_loss_per_hour: float | list[float] = 0.001
    tes_charge_cost_eur_per_mwh: float = Field(default=0.2, ge=0.0)
    tes_discharge_cost_eur_per_mwh: float = Field(default=0.2, ge=0.0)
    bunker_capacity_tonnes: float = Field(default=2500.0, gt=0.0)
    bunker_min_tonnes: float = Field(default=300.0, ge=0.0)
    bunker_initial_tonnes: float | None = Field(default=1200.0, ge=0.0)
    waste_delivery_tph: float | list[float] | None = None

    @model_validator(mode="after")
    def _validate_wte_invariants(self) -> WteBiomassChpRequest:
        horizon = len(self.heat_demand_mw)
        _validate_series(self.heat_demand_mw, "heat_demand_mw", min_value=0.0)
        _validate_scalar_or_series(
            self.dt_hours,
            horizon,
            "dt_hours",
            min_value=0.0,
            max_value=24.0,
            strict_min=True,
        )
        _validate_scalar_or_series(
            self.elec_price_eur_per_mwh, horizon, "elec_price_eur_per_mwh"
        )
        _validate_scalar_or_series(
            self.ets_price_eur_per_tonne,
            horizon,
            "ets_price_eur_per_tonne",
            min_value=0.0,
        )
        _validate_scalar_or_series(
            self.lhv_dry_mj_per_kg,
            horizon,
            "lhv_dry_mj_per_kg",
            min_value=0.0,
            strict_min=True,
        )
        _validate_scalar_or_series(
            self.moisture_fraction,
            horizon,
            "moisture_fraction",
            min_value=0.0,
            max_value=1.0,
            strict_max=True,
        )
        _validate_scalar_or_series(
            self.flue_gas_inlet_temp_c,
            horizon,
            "flue_gas_inlet_temp_c",
            min_value=40.0,
            max_value=350.0,
        )
        _validate_scalar_or_series(
            self.dh_return_temp_c,
            horizon,
            "dh_return_temp_c",
            min_value=15.0,
            max_value=120.0,
        )
        _validate_scalar_or_series(
            self.dh_supply_temp_c,
            horizon,
            "dh_supply_temp_c",
            min_value=15.0,
            max_value=150.0,
        )
        _validate_scalar_or_series(
            self.ambient_temp_c,
            horizon,
            "ambient_temp_c",
            min_value=-40.0,
            max_value=50.0,
        )
        _validate_scalar_or_series(
            self.fuel_cost_eur_per_tonne,
            horizon,
            "fuel_cost_eur_per_tonne",
            min_value=0.0,
        )
        _validate_scalar_or_series(
            self.gate_fee_eur_per_tonne,
            horizon,
            "gate_fee_eur_per_tonne",
            min_value=0.0,
        )
        _validate_scalar_or_series(
            self.aux_fuel_cost_eur_per_mwh,
            horizon,
            "aux_fuel_cost_eur_per_mwh",
            min_value=0.0,
        )
        _validate_scalar_or_series(
            self.tes_standby_loss_per_hour,
            horizon,
            "tes_standby_loss_per_hour",
            min_value=0.0,
            max_value=1.0,
        )
        _validate_scalar_or_series(
            self.waste_delivery_tph,
            horizon,
            "waste_delivery_tph",
            min_value=0.0,
        )

        # DH supply >= return at every step
        sup = _expand_scalar_or_series(self.dh_supply_temp_c, horizon)
        ret = _expand_scalar_or_series(self.dh_return_temp_c, horizon)
        for idx in range(horizon):
            if sup[idx] < ret[idx]:
                raise ValueError(
                    f"dh_supply_temp_c[{idx}] ({sup[idx]}) must be >= "
                    f"dh_return_temp_c[{idx}] ({ret[idx]})"
                )

        if self.hp_cop_min > self.hp_cop_max:
            raise ValueError("hp_cop_min must be <= hp_cop_max")

        # CHP polygon feasibility invariant
        if self.condensing_electric_efficiency > self.boiler_efficiency:
            raise ValueError(
                "condensing_electric_efficiency must be <= boiler_efficiency"
            )
        total_bp_eff = (
            (1.0 + self.back_pressure_cm)
            * self.condensing_electric_efficiency
            / (self.back_pressure_cm + self.power_loss_cv)
        )
        if total_bp_eff > self.boiler_efficiency + 1e-12:
            raise ValueError(
                f"Inconsistent CHP polygon: back-pressure total efficiency "
                f"({total_bp_eff:.4f}) exceeds boiler_efficiency ({self.boiler_efficiency:.4f})"
            )
        if (
            self.turbine_bypass_efficiency is not None
            and self.turbine_bypass_efficiency > self.boiler_efficiency
        ):
            raise ValueError("turbine_bypass_efficiency must be <= boiler_efficiency")
        if self.fuel_min_mw > self.fuel_max_mw:
            raise ValueError("fuel_min_mw must be <= fuel_max_mw")

        # TES & bunker bounds
        if self.tes_min_soc_mwh > self.tes_capacity_mwh:
            raise ValueError("tes_min_soc_mwh must be <= tes_capacity_mwh")
        if self.tes_initial_soc_mwh is not None and not (
            self.tes_min_soc_mwh <= self.tes_initial_soc_mwh <= self.tes_capacity_mwh
        ):
            raise ValueError(
                "tes_initial_soc_mwh must be within [tes_min_soc_mwh, tes_capacity_mwh]"
            )
        if self.tes_terminal_soc_mwh is not None and not (
            self.tes_min_soc_mwh <= self.tes_terminal_soc_mwh <= self.tes_capacity_mwh
        ):
            raise ValueError(
                "tes_terminal_soc_mwh must be within [tes_min_soc_mwh, tes_capacity_mwh]"
            )
        if (
            self.tes_terminal_min_soc_mwh is not None
            and self.tes_terminal_max_soc_mwh is not None
            and self.tes_terminal_min_soc_mwh > self.tes_terminal_max_soc_mwh
        ):
            raise ValueError(
                "tes_terminal_min_soc_mwh must be <= tes_terminal_max_soc_mwh"
            )
        if self.bunker_min_tonnes > self.bunker_capacity_tonnes:
            raise ValueError("bunker_min_tonnes must be <= bunker_capacity_tonnes")
        if self.bunker_initial_tonnes is not None and not (
            self.bunker_min_tonnes
            <= self.bunker_initial_tonnes
            <= self.bunker_capacity_tonnes
        ):
            raise ValueError(
                "bunker_initial_tonnes must be within "
                "[bunker_min_tonnes, bunker_capacity_tonnes]"
            )
        return self


class WteBiomassChpResponse(BaseModel):
    thermodynamics: dict[str, Any]
    chp_polygon: dict[str, Any]
    dispatch: dict[str, Any]
    baseline_dispatch: dict[str, Any]
    economics: dict[str, Any]
    baseline_economics: dict[str, Any]
    kpis: dict[str, Any]
    emissions: dict[str, Any]
    bunker: dict[str, Any]
    solver_diagnostics: dict[str, Any]
    hydrated_from_environment: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Engine 4: Dutch Horticultural Greenhouse Multi-Energy Hub (kW / kWh / EUR/kWh)
# ---------------------------------------------------------------------------


class GreenhouseEnvelopeInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    floor_area_m2: float = Field(default=10_000.0, gt=0.0, le=1_000_000.0)
    average_height_m: float = Field(default=5.0, gt=0.0, le=30.0)
    cover_u_value_w_m2k: float = Field(default=5.8, gt=0.0, le=20.0)
    cover_area_ratio: float = Field(default=1.25, gt=0.0, le=5.0)
    screen_u_reduction: float = Field(default=0.45, ge=0.0, lt=1.0)
    screen_irradiance_threshold_w_m2: float = Field(default=30.0, ge=0.0)
    solar_transmittance: float = Field(default=0.72, gt=0.0, le=1.0)
    solar_heat_fraction: float = Field(default=0.65, gt=0.0, le=1.0)
    air_changes_per_hour: float = Field(default=0.5, ge=0.0, le=20.0)
    air_density_kg_m3: float = Field(default=1.2, gt=0.0, le=5.0)
    air_specific_heat_kj_kgk: float = Field(default=1.005, gt=0.0, le=5.0)
    co2_dosing_g_per_m2_h: float = Field(default=8.0, ge=0.0, le=200.0)


class GreenhouseLightingInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    led_max_kw: float = Field(default=850.0, ge=0.0)
    led_ppe_umol_per_j: float = Field(default=3.0, gt=0.0, le=10.0)
    led_heat_fraction: float = Field(default=0.45, ge=0.0, le=1.0)
    par_fraction: float = Field(default=0.45, gt=0.0, le=1.0)
    solar_ppfd_per_w: float = Field(default=4.57, gt=0.0, le=10.0)
    dli_target_mol_m2_day: float = Field(default=18.0, ge=0.0, le=100.0)
    photoperiod_start_hour: float = Field(default=4.0, ge=0.0, lt=24.0)
    photoperiod_end_hour: float = Field(default=22.0, ge=0.0, le=24.0)

    @model_validator(mode="after")
    def _validate_photoperiod(self) -> GreenhouseLightingInput:
        if self.photoperiod_start_hour == self.photoperiod_end_hour:
            raise ValueError(
                "lighting.photoperiod_start_hour and lighting.photoperiod_end_hour "
                "must differ"
            )
        return self


class GreenhouseChpInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    p_elec_max_kw: float = Field(default=1000.0, ge=0.0)
    eta_elec: float = Field(default=0.42, gt=0.0, lt=1.0)
    eta_th: float = Field(default=0.46, gt=0.0, lt=1.0)
    gas_co2_kg_per_kwh_fuel: float = Field(default=0.202, ge=0.0)
    flue_co2_capture_eff: float = Field(default=0.90, ge=0.0, le=1.0)
    om_eur_per_kwh_e: float = Field(default=0.012, ge=0.0)

    @model_validator(mode="after")
    def _validate_chp_efficiency(self) -> GreenhouseChpInput:
        if self.eta_elec + self.eta_th > 1.0 + 1e-12:
            raise ValueError(
                f"chp.eta_elec + chp.eta_th must be <= 1.0 "
                f"(got {self.eta_elec + self.eta_th:.6f})"
            )
        return self


class GreenhouseBufferInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    capacity_kwh_th: float = Field(default=6000.0, ge=0.0)
    max_charge_kw_th: float | None = Field(default=None, ge=0.0)
    max_discharge_kw_th: float | None = Field(default=None, ge=0.0)
    standby_loss_per_hour: float = Field(default=0.002, ge=0.0, lt=1.0)
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.95, ge=0.0, le=1.0)
    soc_init: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> GreenhouseBufferInput:
        if self.soc_min > self.soc_max:
            raise ValueError("thermal_buffer.soc_min must be <= thermal_buffer.soc_max")
        if self.soc_init is not None and not (
            self.soc_min <= self.soc_init <= self.soc_max
        ):
            raise ValueError(
                "thermal_buffer.soc_init must lie within [soc_min, soc_max]"
            )
        return self


class GreenhouseHeatPumpInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    max_th_kw: float = Field(default=400.0, ge=0.0)
    cop_nominal: float = Field(default=4.0, gt=0.0, le=15.0)
    use_ambient_cop: bool = True
    cop_min: float = Field(default=2.2, gt=0.0, le=15.0)
    cop_max: float = Field(default=6.0, gt=0.0, le=15.0)
    ref_outdoor_temp_c: float = Field(default=7.0, ge=-40.0, le=50.0)
    supply_temp_c: float = Field(default=45.0, ge=15.0, le=110.0)

    @model_validator(mode="after")
    def _validate_hp_bounds(self) -> GreenhouseHeatPumpInput:
        if self.cop_min > self.cop_max:
            raise ValueError("heat_pump.cop_min must be <= heat_pump.cop_max")
        if self.supply_temp_c <= self.ref_outdoor_temp_c:
            raise ValueError(
                "heat_pump.supply_temp_c must be > heat_pump.ref_outdoor_temp_c"
            )
        return self


class GreenhouseBoilerInput(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    eta_boiler: float = Field(default=0.95, gt=0.0, le=1.0)
    max_th_kw: float | None = Field(default=None, ge=0.0)
    gas_co2_kg_per_kwh_fuel: float = Field(default=0.202, ge=0.0)


class GreenhouseCo2Input(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    pure_co2_eur_per_kg: float = Field(default=0.28, ge=0.0)
    max_pure_co2_kg_per_hour: float | None = Field(default=None, ge=0.0)


class GreenhouseHubRequest(BaseModel):
    model_config = STRICT_SCHEMA_CONFIG

    environment_id: StrictInt | None = Field(default=None, ge=1)
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    start_hour_of_day: float = Field(default=0.0, ge=0.0, lt=24.0)
    outdoor_temp_c: list[float] = Field(
        ...,
        min_length=MIN_GREENHOUSE_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    solar_irradiance_w_m2: list[float] = Field(
        ...,
        min_length=MIN_GREENHOUSE_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    elec_price_eur_per_kwh: list[float] = Field(
        ...,
        min_length=MIN_GREENHOUSE_HORIZON_STEPS,
        max_length=MAX_HORIZON_STEPS,
    )
    elec_export_price_eur_per_kwh: float | list[float] | None = None
    gas_price_eur_per_kwh: float | list[float] | None = None
    indoor_temp_setpoint_c: float | list[float] | None = None
    co2_demand_kg_per_hour: float | list[float] | None = None
    aux_elec_kw: float | list[float] | None = None
    grid_co2_kg_per_kwh: float | list[float] | None = None
    screen_deployed: list[bool] | None = None

    greenhouse: GreenhouseEnvelopeInput | None = None
    lighting: GreenhouseLightingInput | None = None
    chp: GreenhouseChpInput | None = None
    thermal_buffer: GreenhouseBufferInput | None = None
    heat_pump: GreenhouseHeatPumpInput | None = None
    aux_boiler: GreenhouseBoilerInput | None = None
    co2: GreenhouseCo2Input | None = None

    @model_validator(mode="after")
    def _validate_greenhouse_invariants(self) -> GreenhouseHubRequest:
        steps_per_day_float = 24.0 / self.step_hours
        steps_per_day = round(steps_per_day_float)
        if steps_per_day <= 0 or abs(steps_per_day_float - steps_per_day) > 1e-9:
            raise ValueError(
                f"step_hours must evenly divide 24 hours (got step_hours={self.step_hours})"
            )

        horizon = len(self.outdoor_temp_c)
        _validate_series(self.outdoor_temp_c, "outdoor_temp_c")
        _validate_series(
            self.solar_irradiance_w_m2,
            "solar_irradiance_w_m2",
            expected_len=horizon,
            min_value=0.0,
        )
        _validate_series(
            self.elec_price_eur_per_kwh,
            "elec_price_eur_per_kwh",
            expected_len=horizon,
        )
        _validate_scalar_or_series(
            self.elec_export_price_eur_per_kwh,
            horizon,
            "elec_export_price_eur_per_kwh",
        )
        if self.elec_export_price_eur_per_kwh is not None:
            exp_series = _expand_scalar_or_series(
                self.elec_export_price_eur_per_kwh, horizon
            )
            for idx in range(horizon):
                if exp_series[idx] > self.elec_price_eur_per_kwh[idx] + 1e-12:
                    raise ValueError(
                        f"elec_export_price_eur_per_kwh[{idx}] ({exp_series[idx]}) "
                        f"must be <= elec_price_eur_per_kwh[{idx}] "
                        f"({self.elec_price_eur_per_kwh[idx]})"
                    )

        _validate_scalar_or_series(
            self.gas_price_eur_per_kwh,
            horizon,
            "gas_price_eur_per_kwh",
            min_value=0.0,
        )
        _validate_scalar_or_series(
            self.indoor_temp_setpoint_c,
            horizon,
            "indoor_temp_setpoint_c",
        )
        _validate_scalar_or_series(
            self.co2_demand_kg_per_hour,
            horizon,
            "co2_demand_kg_per_hour",
            min_value=0.0,
        )
        _validate_scalar_or_series(
            self.aux_elec_kw, horizon, "aux_elec_kw", min_value=0.0
        )
        _validate_scalar_or_series(
            self.grid_co2_kg_per_kwh,
            horizon,
            "grid_co2_kg_per_kwh",
            min_value=0.0,
        )
        if self.screen_deployed is not None and len(self.screen_deployed) != horizon:
            raise ValueError(
                f"screen_deployed length ({len(self.screen_deployed)}) must match "
                f"horizon length ({horizon})"
            )
        return self


class GreenhouseHubResponse(BaseModel):
    horizon: dict[str, Any]
    lighting: dict[str, Any]
    baseline: dict[str, Any]
    flexible: dict[str, Any]
    deltas: dict[str, Any]
    conservation: dict[str, Any]
    hydrated_from_environment: dict[str, Any] | None = None
