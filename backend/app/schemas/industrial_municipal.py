"""Strict Pydantic v2 schemas for Industrial & Municipal Flexibility Studio endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

MIN_HORIZON_STEPS = 4
MAX_HORIZON_STEPS = 720

_EN13201_M_CLASSES = ("M1", "M2", "M3", "M4", "M5", "M6")
_EN13201_P_CLASSES = ("P1", "P2", "P3", "P4", "P5", "P6")


class _StrictBaseModel(BaseModel):
    """Base schema rejecting extra fields and non-finite numeric values."""

    model_config = STRICT_SCHEMA_CONFIG


def _validate_non_bool_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"'{name}' must be a number, not bool")
    return float(value)


def _validate_series_values(
    value: float | list[float],
    name: str,
    expected_len: int | None = None,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float | list[float]:
    if isinstance(value, bool):
        raise ValueError(f"'{name}' must be a numeric scalar or sequence, not bool")
    if isinstance(value, list):
        if len(value) == 0:
            raise ValueError(f"'{name}' must not be empty")
        if expected_len is not None and len(value) != expected_len:
            raise ValueError(
                f"'{name}' length ({len(value)}) must match horizon ({expected_len})"
            )
        for idx, item in enumerate(value):
            if isinstance(item, bool):
                raise ValueError(f"'{name}[{idx}]' must be a number, not bool")
            if min_value is not None and item < min_value:
                raise ValueError(f"'{name}[{idx}]' must be >= {min_value}")
            if max_value is not None and item > max_value:
                raise ValueError(f"'{name}[{idx}]' must be <= {max_value}")
        return value
    if min_value is not None and value < min_value:
        raise ValueError(f"'{name}' must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"'{name}' must be <= {max_value}")
    return value


def _validate_en13201_class(name: str) -> tuple[str, int]:
    key = name.strip().upper()
    if key in _EN13201_M_CLASSES:
        return "M", _EN13201_M_CLASSES.index(key)
    if key in _EN13201_P_CLASSES:
        return "P", _EN13201_P_CLASSES.index(key)
    raise ValueError(
        f"Unsupported EN 13201 class '{name}'. Expected one of M1-M6 or P1-P6."
    )


# ---------------------------------------------------------------------------
# Endpoint 1: Industrial Fuel Switching & EU ETS / CBAM
# ---------------------------------------------------------------------------


class GasBoilerInput(_StrictBaseModel):
    max_th_kw: float = Field(..., ge=0.0)
    eta_gas: float = Field(default=0.90, gt=0.0, le=1.0)
    gas_co2_kg_per_kwh_fuel: float = Field(default=0.202, ge=0.0)
    om_eur_per_kwh_th: float = Field(default=0.0, ge=0.0)


class ElectricBoilerInput(_StrictBaseModel):
    max_th_kw: float = Field(default=0.0, ge=0.0)
    eta_elec_boiler: float = Field(default=0.99, gt=0.0, le=1.0)
    om_eur_per_kwh_th: float = Field(default=0.0, ge=0.0)


class HthpInput(_StrictBaseModel):
    max_th_kw: float = Field(default=0.0, ge=0.0)
    cop_hthp: float | list[float] = Field(default=2.8)
    om_eur_per_kwh_th: float = Field(default=0.0, ge=0.0)

    @field_validator("cop_hthp")
    @classmethod
    def _check_cop(cls, v: float | list[float]) -> float | list[float]:
        return _validate_series_values(v, "hthp.cop_hthp", min_value=1.0)


class CleanFuelBurnerInput(_StrictBaseModel):
    max_th_kw: float = Field(default=0.0, ge=0.0)
    eta_clean_fuel: float = Field(default=0.90, gt=0.0, le=1.0)
    clean_fuel_co2_kg_per_kwh_fuel: float = Field(default=0.0, ge=0.0)
    clean_fuel_eur_per_kwh: float | list[float] = Field(default=0.12)
    om_eur_per_kwh_th: float = Field(default=0.0, ge=0.0)
    fuel_name: str = Field(default="green_h2", min_length=1, max_length=64)

    @field_validator("clean_fuel_eur_per_kwh")
    @classmethod
    def _check_price(cls, v: float | list[float]) -> float | list[float]:
        return _validate_series_values(
            v, "clean_fuel_burner.clean_fuel_eur_per_kwh", min_value=0.0
        )

    @field_validator("fuel_name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("'clean_fuel_burner.fuel_name' must be non-empty")
        return stripped


class IndustrialTesInput(_StrictBaseModel):
    capacity_kwh_th: float = Field(default=0.0, ge=0.0)
    max_charge_kw_th: float = Field(default=0.0, ge=0.0)
    max_discharge_kw_th: float = Field(default=0.0, ge=0.0)
    eta_charge: float = Field(default=0.98, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.98, gt=0.0, le=1.0)
    standby_loss_per_hour: float = Field(default=0.005, ge=0.0, lt=1.0)
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.95, ge=0.0, le=1.0)
    soc_init: float = Field(default=0.50, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_soc_bounds(self) -> IndustrialTesInput:
        if self.soc_min > self.soc_max:
            raise ValueError(
                f"'tes.soc_min' ({self.soc_min}) must be <= 'tes.soc_max' ({self.soc_max})"
            )
        if not (self.soc_min <= self.soc_init <= self.soc_max):
            raise ValueError(
                f"'tes.soc_init' ({self.soc_init}) must be in "
                f"[{self.soc_min}, {self.soc_max}]"
            )
        return self


class EtsCbamInput(_StrictBaseModel):
    year: int = Field(default=2026, ge=1990, le=2100)
    production_tonnes: float = Field(default=0.0, ge=0.0)
    benchmark_tco2_per_tonne: float = Field(default=0.0, ge=0.0)
    include_scope2_in_carbon_price: bool = False
    tradeable_free_allocation: bool = False


class FuelSwitchingEtsRequest(_StrictBaseModel):
    environment_id: int | None = Field(default=None, ge=1)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    heat_demand_kw_th: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    electricity_price_eur_per_kwh: float | list[float]
    gas_price_eur_per_kwh: float | list[float]
    eua_price_eur_per_tco2: float | list[float] = Field(default=85.0)
    grid_co2_kg_per_kwh: float | list[float] | None = None
    pv_generation_kw: float | list[float] | None = None
    pv_export_price_eur_per_kwh: float | list[float] = Field(default=0.0)
    grid_import_limit_kw: float | None = Field(default=None, ge=0.0)
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    gas_boiler: GasBoilerInput
    electric_boiler: ElectricBoilerInput | None = None
    hthp: HthpInput | None = None
    clean_fuel_burner: CleanFuelBurnerInput | None = None
    tes: IndustrialTesInput | None = None
    ets_cbam: EtsCbamInput | None = None
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_horizon_series(self) -> FuelSwitchingEtsRequest:
        n = len(self.heat_demand_kw_th)
        _validate_series_values(
            self.heat_demand_kw_th, "heat_demand_kw_th", n, min_value=0.0
        )
        _validate_series_values(
            self.electricity_price_eur_per_kwh, "electricity_price_eur_per_kwh", n
        )
        _validate_series_values(
            self.gas_price_eur_per_kwh, "gas_price_eur_per_kwh", n, min_value=0.0
        )
        _validate_series_values(
            self.eua_price_eur_per_tco2, "eua_price_eur_per_tco2", n, min_value=0.0
        )
        if self.grid_co2_kg_per_kwh is not None:
            _validate_series_values(
                self.grid_co2_kg_per_kwh, "grid_co2_kg_per_kwh", n, min_value=0.0
            )
        if self.pv_generation_kw is not None:
            _validate_series_values(
                self.pv_generation_kw, "pv_generation_kw", n, min_value=0.0
            )
        _validate_series_values(
            self.pv_export_price_eur_per_kwh,
            "pv_export_price_eur_per_kwh",
            n,
            min_value=0.0,
        )
        if self.hthp is not None:
            _validate_series_values(
                self.hthp.cop_hthp, "hthp.cop_hthp", n, min_value=1.0
            )
        if self.clean_fuel_burner is not None:
            _validate_series_values(
                self.clean_fuel_burner.clean_fuel_eur_per_kwh,
                "clean_fuel_burner.clean_fuel_eur_per_kwh",
                n,
                min_value=0.0,
            )
        return self


class FuelSwitchingEtsResponse(BaseModel):
    hydrated_from_environment: dict[str, Any] | None = None
    metadata: dict[str, Any]
    baseline: dict[str, Any]
    hybrid: dict[str, Any]
    comparison: dict[str, Any]
    carbon_switching_prices: dict[str, Any]
    conservation: dict[str, Any]
    timeseries: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Endpoint 2: Industrial Compressed-Air Receiver & Steam Header Flexibility
# ---------------------------------------------------------------------------


class CompressedAirInput(_StrictBaseModel):
    demand_nm3_per_min: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    electricity_prices_eur_per_mwh: list[float] | None = None
    tank_volume_m3: float = Field(..., gt=0.0)
    p_min_bar_g: float = Field(..., ge=0.0)
    p_max_bar_g: float = Field(..., gt=0.0)
    t_tank_k: float = Field(default=293.15, gt=0.0)
    p_atm_bar: float = Field(default=1.01325, gt=0.0)
    p_init_bar_g: float | None = Field(default=None, ge=0.0)
    p_base_bar_g: float | None = Field(default=None, ge=0.0)
    p_ref_bar_g: float | None = Field(default=None, ge=0.0)
    compressor_type: Literal["vsd", "load_unload"] = "vsd"
    rated_power_kw: float = Field(..., gt=0.0)
    rated_flow_nm3_per_min: float = Field(..., gt=0.0)
    no_load_power_fraction: float | None = Field(default=None, ge=0.0, le=0.95)
    min_flow_nm3_per_min: float = Field(default=0.0, ge=0.0)
    pressure_power_penalty_per_bar: float = Field(default=0.08, ge=0.0)
    leak_rate_ref_nm3_per_min: float = Field(default=0.0, ge=0.0)
    dt_hours: float | None = Field(default=None, gt=0.0, le=24.0)
    enforce_terminal_pressure: bool = True
    grid_emission_factor_kg_per_kwh: float | list[float] | None = None
    carbon_price_eur_per_tco2: float = Field(default=0.0, ge=0.0)
    peak_threshold_kw: float | None = Field(default=None, ge=0.0)
    peak_surcharge_eur_per_kwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_air(self) -> CompressedAirInput:
        n = len(self.demand_nm3_per_min)
        _validate_series_values(
            self.demand_nm3_per_min,
            "compressed_air.demand_nm3_per_min",
            n,
            min_value=0.0,
        )
        if self.electricity_prices_eur_per_mwh is not None:
            _validate_series_values(
                self.electricity_prices_eur_per_mwh,
                "compressed_air.electricity_prices_eur_per_mwh",
                n,
            )
        if self.grid_emission_factor_kg_per_kwh is not None:
            _validate_series_values(
                self.grid_emission_factor_kg_per_kwh,
                "compressed_air.grid_emission_factor_kg_per_kwh",
                n,
                min_value=0.0,
            )
        if self.p_max_bar_g <= self.p_min_bar_g:
            raise ValueError(
                f"compressed_air.p_max_bar_g ({self.p_max_bar_g}) must be > "
                f"p_min_bar_g ({self.p_min_bar_g})"
            )
        if self.p_init_bar_g is not None and not (
            self.p_min_bar_g <= self.p_init_bar_g <= self.p_max_bar_g
        ):
            raise ValueError(
                "compressed_air.p_init_bar_g must lie in [p_min_bar_g, p_max_bar_g]"
            )
        if self.p_base_bar_g is not None and not (
            self.p_min_bar_g <= self.p_base_bar_g <= self.p_max_bar_g
        ):
            raise ValueError(
                "compressed_air.p_base_bar_g must lie in [p_min_bar_g, p_max_bar_g]"
            )
        if self.min_flow_nm3_per_min > self.rated_flow_nm3_per_min:
            raise ValueError(
                "compressed_air.min_flow_nm3_per_min must be <= rated_flow_nm3_per_min"
            )
        return self


class SteamHeaderInput(_StrictBaseModel):
    steam_demand_kw_th: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    electricity_prices_eur_per_mwh: list[float] | None = None
    gas_price_eur_per_mwh: float | list[float]
    p_eb_max_kw_th: float = Field(default=0.0, ge=0.0)
    eta_eb: float = Field(default=0.99, gt=0.0, le=1.0)
    p_gb_max_kw_th: float = Field(default=0.0, ge=0.0)
    eta_gb: float = Field(default=0.90, gt=0.0, le=1.0)
    ets_carbon_price_eur_per_tco2: float | list[float] = Field(default=0.0)
    gas_emission_factor_kg_per_kwh: float = Field(default=0.202, ge=0.0)
    grid_emission_factor_kg_per_kwh: float | list[float] | None = None
    grid_carbon_price_eur_per_tco2: float = Field(default=0.0, ge=0.0)
    accumulator_volume_m3: float = Field(default=0.0, ge=0.0)
    p_steam_min_bar: float = Field(default=5.0, ge=0.5, le=100.0)
    p_steam_max_bar: float = Field(default=15.0, ge=0.5, le=100.0)
    fill_frac: float = Field(default=0.85, gt=0.0, lt=1.0)
    initial_soc: float = Field(default=0.5, ge=0.0, le=1.0)
    dt_hours: float | None = Field(default=None, gt=0.0, le=24.0)
    eta_charge: float = Field(default=1.0, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=1.0, gt=0.0, le=1.0)
    standby_loss_per_h: float = Field(default=0.005, ge=0.0)
    enforce_terminal_state: bool = True
    baseline_mode: Literal["gas_only", "no_accumulator"] = "gas_only"
    max_charge_kw_th: float | None = Field(default=None, ge=0.0)
    max_discharge_kw_th: float | None = Field(default=None, ge=0.0)
    flash_condensate_flow_kg_per_h: float | list[float] = Field(default=0.0)
    flash_p_high_bar: float | None = Field(default=None, ge=0.5, le=100.0)
    flash_p_low_bar: float | None = Field(default=None, ge=0.5, le=100.0)

    @model_validator(mode="after")
    def _validate_steam(self) -> SteamHeaderInput:
        n = len(self.steam_demand_kw_th)
        _validate_series_values(
            self.steam_demand_kw_th, "steam_header.steam_demand_kw_th", n, min_value=0.0
        )
        if self.electricity_prices_eur_per_mwh is not None:
            _validate_series_values(
                self.electricity_prices_eur_per_mwh,
                "steam_header.electricity_prices_eur_per_mwh",
                n,
            )
        _validate_series_values(
            self.gas_price_eur_per_mwh,
            "steam_header.gas_price_eur_per_mwh",
            n,
            min_value=0.0,
        )
        _validate_series_values(
            self.ets_carbon_price_eur_per_tco2,
            "steam_header.ets_carbon_price_eur_per_tco2",
            n,
            min_value=0.0,
        )
        if self.grid_emission_factor_kg_per_kwh is not None:
            _validate_series_values(
                self.grid_emission_factor_kg_per_kwh,
                "steam_header.grid_emission_factor_kg_per_kwh",
                n,
                min_value=0.0,
            )
        _validate_series_values(
            self.flash_condensate_flow_kg_per_h,
            "steam_header.flash_condensate_flow_kg_per_h",
            n,
            min_value=0.0,
        )
        if (
            self.p_eb_max_kw_th + self.p_gb_max_kw_th <= 0.0
            and max(self.steam_demand_kw_th) > 0.0
        ):
            raise ValueError(
                "At least one of steam_header.p_eb_max_kw_th or p_gb_max_kw_th must be > 0"
            )
        if (
            self.accumulator_volume_m3 > 0.0
            and self.p_steam_max_bar <= self.p_steam_min_bar
        ):
            raise ValueError(
                "steam_header.p_steam_max_bar must be > p_steam_min_bar when accumulator_volume_m3 > 0"
            )
        if self.p_steam_max_bar < self.p_steam_min_bar:
            raise ValueError("steam_header.p_steam_max_bar must be >= p_steam_min_bar")
        flash_hi = (
            self.flash_p_high_bar
            if self.flash_p_high_bar is not None
            else self.p_steam_max_bar
        )
        flash_lo = (
            self.flash_p_low_bar
            if self.flash_p_low_bar is not None
            else self.p_steam_min_bar
        )
        if flash_hi < flash_lo:
            raise ValueError("steam_header.flash_p_high_bar must be >= flash_p_low_bar")
        return self


class SteamAirFlexRequest(_StrictBaseModel):
    environment_id: int | None = Field(default=None, ge=1)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    electricity_prices_eur_per_mwh: list[float] | None = Field(
        default=None, min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    grid_emission_factor_kg_per_kwh: float | list[float] | None = None
    compressed_air: CompressedAirInput | None = None
    steam_header: SteamHeaderInput | None = None

    @model_validator(mode="after")
    def _validate_coupled(self) -> SteamAirFlexRequest:
        if self.compressed_air is None and self.steam_header is None:
            raise ValueError(
                "At least one of 'compressed_air' or 'steam_header' must be provided"
            )
        if self.compressed_air is not None and self.steam_header is not None:
            air_n = len(self.compressed_air.demand_nm3_per_min)
            steam_n = len(self.steam_header.steam_demand_kw_th)
            if air_n != steam_n:
                raise ValueError(
                    f"Coupled plant horizon mismatch: compressed_air has {air_n} steps, "
                    f"steam_header has {steam_n} steps"
                )
            air_dt = self.compressed_air.dt_hours or self.dt_hours
            steam_dt = self.steam_header.dt_hours or self.dt_hours
            if abs(air_dt - steam_dt) > 1e-12:
                raise ValueError(
                    f"Coupled plant dt_hours mismatch: compressed_air={air_dt}, "
                    f"steam_header={steam_dt}"
                )

        horizon = (
            len(self.compressed_air.demand_nm3_per_min)
            if self.compressed_air is not None
            else len(self.steam_header.steam_demand_kw_th)  # type: ignore[union-attr]
        )
        if self.electricity_prices_eur_per_mwh is not None:
            _validate_series_values(
                self.electricity_prices_eur_per_mwh,
                "electricity_prices_eur_per_mwh",
                horizon,
            )
        if self.grid_emission_factor_kg_per_kwh is not None:
            _validate_series_values(
                self.grid_emission_factor_kg_per_kwh,
                "grid_emission_factor_kg_per_kwh",
                horizon,
                min_value=0.0,
            )
        if (
            self.compressed_air is not None
            and self.compressed_air.electricity_prices_eur_per_mwh is None
            and self.electricity_prices_eur_per_mwh is None
        ):
            raise ValueError(
                "Provide 'electricity_prices_eur_per_mwh' at top level or inside 'compressed_air'"
            )
        if (
            self.steam_header is not None
            and self.steam_header.electricity_prices_eur_per_mwh is None
            and self.electricity_prices_eur_per_mwh is None
        ):
            raise ValueError(
                "Provide 'electricity_prices_eur_per_mwh' at top level or inside 'steam_header'"
            )
        return self


class SteamAirFlexResponse(BaseModel):
    hydrated_from_environment: dict[str, Any] | None = None
    status: str
    mode: str
    compressed_air: dict[str, Any] | None = None
    steam_header: dict[str, Any] | None = None
    plant_summary: dict[str, Any]


# ---------------------------------------------------------------------------
# Endpoint 3: Municipal Water Pumping & WWTP Biogas CHP Flexibility
# ---------------------------------------------------------------------------


class WaterPumpInput(_StrictBaseModel):
    h_static_m: float = Field(..., ge=0.0)
    k_friction_h2_per_m5: float = Field(default=0.0, ge=0.0)
    q_max_m3_per_h: float = Field(..., gt=0.0)
    q_min_m3_per_h: float = Field(default=0.0, ge=0.0)
    q_bep_m3_per_h: float | None = Field(default=None, gt=0.0)
    eta_pump_bep: float = Field(default=0.82, gt=0.0, le=1.0)
    eta_pump_min: float | None = Field(default=None, gt=0.0, le=1.0)
    eff_drop_coeff: float = Field(default=0.35, ge=0.0)
    eta_vfd: float = Field(default=0.94, gt=0.0, le=1.0)
    water_density_kg_per_m3: float = Field(default=1000.0, gt=0.0)

    @model_validator(mode="after")
    def _validate_pump(self) -> WaterPumpInput:
        if self.q_min_m3_per_h > self.q_max_m3_per_h:
            raise ValueError("pump.q_min_m3_per_h must be <= pump.q_max_m3_per_h")
        if self.eta_pump_min is not None and self.eta_pump_min > self.eta_pump_bep:
            raise ValueError("pump.eta_pump_min must be <= pump.eta_pump_bep")
        return self


class WaterReservoirInput(_StrictBaseModel):
    capacity_m3: float = Field(..., gt=0.0)
    v_min_m3: float = Field(default=0.0, ge=0.0)
    v_fire_reserve_m3: float = Field(default=0.0, ge=0.0)
    v_max_m3: float | None = Field(default=None, gt=0.0)
    v_init_m3: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _validate_reservoir(self) -> WaterReservoirInput:
        if self.v_min_m3 > self.capacity_m3:
            raise ValueError("reservoir.v_min_m3 must be <= reservoir.capacity_m3")
        if self.v_fire_reserve_m3 > self.capacity_m3:
            raise ValueError(
                "reservoir.v_fire_reserve_m3 must be <= reservoir.capacity_m3"
            )
        v_min_eff = max(self.v_min_m3, self.v_fire_reserve_m3)
        v_max = self.v_max_m3 if self.v_max_m3 is not None else self.capacity_m3
        if v_max > self.capacity_m3:
            raise ValueError("reservoir.v_max_m3 must be <= reservoir.capacity_m3")
        if v_max < v_min_eff:
            raise ValueError(
                f"reservoir.v_max_m3 ({v_max}) must be >= effective min ({v_min_eff})"
            )
        if self.v_init_m3 is not None and not (v_min_eff <= self.v_init_m3 <= v_max):
            raise ValueError(
                f"reservoir.v_init_m3 ({self.v_init_m3}) must lie in [{v_min_eff}, {v_max}]"
            )
        return self


class BiogasChpInput(_StrictBaseModel):
    inflow_nm3_per_h: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    gasometer_capacity_nm3: float = Field(..., ge=0.0)
    g_min_nm3: float = Field(default=0.0, ge=0.0)
    g_max_nm3: float | None = Field(default=None, ge=0.0)
    g_init_nm3: float | None = Field(default=None, ge=0.0)
    biogas_lhv_kwh_per_nm3: float = Field(default=6.0, gt=0.0)
    chp_eta_elec: float = Field(default=0.38, gt=0.0, le=1.0)
    chp_eta_th: float = Field(default=0.45, ge=0.0, le=1.0)
    chp_p_elec_max_kw: float = Field(..., ge=0.0)
    chp_p_elec_min_kw: float = Field(default=0.0, ge=0.0)
    chp_var_om_eur_per_kwh: float = Field(default=0.0, ge=0.0)
    biogas_emission_factor_kg_per_kwh_elec: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_biogas(self) -> BiogasChpInput:
        _validate_series_values(
            self.inflow_nm3_per_h, "biogas.inflow_nm3_per_h", min_value=0.0
        )
        if self.chp_eta_elec + self.chp_eta_th > 1.0 + 1e-12:
            raise ValueError(
                f"biogas.chp_eta_elec + biogas.chp_eta_th must be <= 1.0, "
                f"got {self.chp_eta_elec + self.chp_eta_th}"
            )
        if self.chp_p_elec_min_kw > self.chp_p_elec_max_kw:
            raise ValueError(
                "biogas.chp_p_elec_min_kw must be <= biogas.chp_p_elec_max_kw"
            )
        if self.g_min_nm3 > self.gasometer_capacity_nm3:
            raise ValueError("biogas.g_min_nm3 must be <= gasometer_capacity_nm3")
        g_max = (
            self.g_max_nm3
            if self.g_max_nm3 is not None
            else self.gasometer_capacity_nm3
        )
        if g_max > self.gasometer_capacity_nm3 or g_max < self.g_min_nm3:
            raise ValueError(
                "biogas.g_max_nm3 must lie in [g_min_nm3, gasometer_capacity_nm3]"
            )
        if self.g_init_nm3 is not None and not (
            self.g_min_nm3 <= self.g_init_nm3 <= g_max
        ):
            raise ValueError("biogas.g_init_nm3 must lie in [g_min_nm3, g_max_nm3]")
        return self


class WaterPumpingRequest(_StrictBaseModel):
    environment_id: int | None = Field(default=None, ge=1)
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    water_demand_m3_per_h: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    electricity_price_eur_per_kwh: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    export_price_eur_per_kwh: list[float] | None = None
    pv_generation_kw: list[float] | None = None
    aux_load_kw: list[float] | None = None
    grid_emission_factor_kg_per_kwh: float | list[float] | None = None
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    billing_period_steps: int | None = Field(default=None, ge=1)
    allow_grid_export: bool = True
    grid_import_limit_kw: float | None = Field(default=None, ge=0.0)
    grid_export_limit_kw: float | None = Field(default=None, ge=0.0)
    pump: WaterPumpInput
    reservoir: WaterReservoirInput
    biogas: BiogasChpInput | None = None

    @model_validator(mode="after")
    def _validate_water(self) -> WaterPumpingRequest:
        n = len(self.water_demand_m3_per_h)
        _validate_series_values(
            self.water_demand_m3_per_h, "water_demand_m3_per_h", n, min_value=0.0
        )
        _validate_series_values(
            self.electricity_price_eur_per_kwh, "electricity_price_eur_per_kwh", n
        )
        if self.export_price_eur_per_kwh is not None:
            _validate_series_values(
                self.export_price_eur_per_kwh, "export_price_eur_per_kwh", n
            )
        if self.pv_generation_kw is not None:
            _validate_series_values(
                self.pv_generation_kw, "pv_generation_kw", n, min_value=0.0
            )
        if self.aux_load_kw is not None:
            _validate_series_values(self.aux_load_kw, "aux_load_kw", n, min_value=0.0)
        if self.grid_emission_factor_kg_per_kwh is not None:
            _validate_series_values(
                self.grid_emission_factor_kg_per_kwh,
                "grid_emission_factor_kg_per_kwh",
                n,
                min_value=0.0,
            )
        if self.biogas is not None and len(self.biogas.inflow_nm3_per_h) != n:
            raise ValueError(
                f"biogas.inflow_nm3_per_h length ({len(self.biogas.inflow_nm3_per_h)}) "
                f"must match horizon ({n})"
            )
        return self


class WaterPumpingResponse(BaseModel):
    hydrated_from_environment: dict[str, Any] | None = None
    step_hours: float
    horizon_steps: int
    v_min_effective_m3: float
    biogas_enabled: bool
    baseline: dict[str, Any]
    flexible: dict[str, Any]
    kpis: dict[str, Any]


# ---------------------------------------------------------------------------
# Endpoint 4: Urban Public Street Lighting (EN 13201) & Battery-Swap Cabinets
# ---------------------------------------------------------------------------


class StreetLightingInput(_StrictBaseModel):
    num_luminaires: int = Field(default=0, ge=0)
    rated_power_w: float = Field(default=80.0, gt=0.0)
    standby_power_w: float = Field(default=0.5, ge=0.0)
    core_loss_fraction: float = Field(default=0.06, ge=0.0, lt=1.0)
    droop_quadratic_coeff: float = Field(default=0.12, ge=0.0, lt=1.0)
    nominal_power_factor: float = Field(default=0.95, gt=0.0, le=1.0)
    pf_loss_coeff: float = Field(default=0.08, ge=0.0)
    daytime_standby_enabled: bool = True
    nominal_class: str = Field(default="M3")
    max_class_step_down: int = Field(default=2, ge=0, le=5)
    min_safety_class: str | None = None
    min_safety_dim_fraction: float | None = Field(default=None, gt=0.0, le=1.0)
    baseline_dim_fraction: float = Field(default=1.0, gt=0.0, le=1.0)
    max_dr_dim_step: float = Field(default=0.30, ge=0.0, le=1.0)
    dr_enabled: bool = True
    dr_event_mask: bool | list[bool] | None = None
    dr_price_threshold_eur_kwh: float | None = None
    dr_disutility_eur_kwh: float | list[float] | None = None
    traffic_index: float | list[float] | None = None
    traffic_step_thresholds: list[float] = Field(default_factory=lambda: [0.65, 0.25])
    active_classes: list[str] | None = None
    is_dark: bool | list[bool] | None = None
    solar_elevation_deg: list[float] | None = None
    latitude_deg: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude_deg: float | None = Field(default=None, ge=-180.0, le=180.0)
    day_of_year: int = Field(default=15, ge=1, le=366)
    start_hour_utc: float = Field(default=0.0, ge=0.0, lt=24.0)
    twilight_threshold_deg: float = Field(default=-6.0, ge=-18.0, le=18.0)

    @model_validator(mode="after")
    def _validate_lighting(self) -> StreetLightingInput:
        if self.standby_power_w > self.rated_power_w:
            raise ValueError(
                "street_lighting.standby_power_w must be <= street_lighting.rated_power_w"
            )
        fam, nom_idx = _validate_en13201_class(self.nominal_class)
        if self.min_safety_class is not None:
            s_fam, s_idx = _validate_en13201_class(self.min_safety_class)
            if s_fam != fam:
                raise ValueError(
                    f"street_lighting.min_safety_class family ({s_fam}) must match "
                    f"nominal_class family ({fam})"
                )
            if s_idx < nom_idx:
                raise ValueError(
                    "street_lighting.min_safety_class cannot be brighter than nominal_class"
                )
        for i in range(1, len(self.traffic_step_thresholds)):
            if self.traffic_step_thresholds[i] > self.traffic_step_thresholds[i - 1]:
                raise ValueError(
                    "street_lighting.traffic_step_thresholds must be non-increasing"
                )
        if self.active_classes is not None:
            for cls_name in self.active_classes:
                c_fam, _ = _validate_en13201_class(cls_name)
                if c_fam != fam:
                    raise ValueError(
                        f"street_lighting.active_classes entry '{cls_name}' family "
                        f"must match nominal_class family ({fam})"
                    )
        return self


class SwapCabinetInput(_StrictBaseModel):
    num_bays: int = Field(default=24, ge=1)
    pack_capacity_kwh: float = Field(default=1.5, gt=0.0)
    slot_charge_rate_kw: float = Field(default=0.75, ge=0.0)
    cabinet_feeder_cap_kw: float | list[float] | None = None
    charging_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    self_discharge_rate_per_hour: float = Field(default=0.0, ge=0.0, lt=1.0)
    returned_pack_soc_fraction: float = Field(default=0.15, ge=0.0, lt=1.0)
    swap_demand_packs: float | list[float] = Field(default=0.0)
    min_reserve_packs: float | list[float] = Field(default=0.0)
    min_reserve_packs_series: list[float] | None = None
    initial_soc_kwh: float | None = Field(default=None, ge=0.0)
    initial_ready_packs: float | None = Field(default=None, ge=0.0)
    terminal_soc_min_kwh: float | None = Field(default=None, ge=0.0)
    terminal_soc_max_kwh: float | None = Field(default=None, ge=0.0)
    terminal_ready_packs_min: float | None = Field(default=None, ge=0.0)
    terminal_ready_packs_max: float | None = Field(default=None, ge=0.0)
    allow_shortage: bool = True
    shortage_penalty_eur_per_pack: float = Field(default=5.0, ge=0.0)
    shortage_penalty_eur_kwh: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _validate_cabinet(self) -> SwapCabinetInput:
        e_max = self.num_bays * self.pack_capacity_kwh
        _validate_series_values(
            self.swap_demand_packs, "swap_cabinet.swap_demand_packs", min_value=0.0
        )
        _validate_series_values(
            self.min_reserve_packs,
            "swap_cabinet.min_reserve_packs",
            min_value=0.0,
            max_value=float(self.num_bays),
        )
        if self.min_reserve_packs_series is not None:
            _validate_series_values(
                self.min_reserve_packs_series,
                "swap_cabinet.min_reserve_packs_series",
                min_value=0.0,
                max_value=float(self.num_bays),
            )
        if self.cabinet_feeder_cap_kw is not None:
            _validate_series_values(
                self.cabinet_feeder_cap_kw,
                "swap_cabinet.cabinet_feeder_cap_kw",
                min_value=0.0,
            )
        if self.initial_soc_kwh is not None and self.initial_soc_kwh > e_max:
            raise ValueError(
                f"swap_cabinet.initial_soc_kwh ({self.initial_soc_kwh}) exceeds "
                f"cabinet capacity ({e_max} kWh)"
            )
        if (
            self.initial_ready_packs is not None
            and self.initial_ready_packs > self.num_bays
        ):
            raise ValueError(
                f"swap_cabinet.initial_ready_packs ({self.initial_ready_packs}) exceeds "
                f"num_bays ({self.num_bays})"
            )
        return self


class MunicipalFeederInput(_StrictBaseModel):
    import_cap_kw: float | list[float] | None = None
    export_cap_kw: float | list[float] | None = None
    pv_generation_kw: float | list[float] | None = None
    export_price_eur_kwh: float | list[float] | None = None
    allow_pv_curtailment: bool = True


class UrbanPublicFlexRequest(_StrictBaseModel):
    environment_id: int | None = Field(default=None, ge=1)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    import_price_eur_kwh: list[float] = Field(
        ..., min_length=MIN_HORIZON_STEPS, max_length=MAX_HORIZON_STEPS
    )
    co2_intensity_kg_per_kwh: float | list[float] | None = None
    imbalance_price_eur_kwh: float | list[float] = Field(default=0.0)
    include_imbalance_in_objective: bool = False
    street_lighting: StreetLightingInput | None = None
    swap_cabinet: SwapCabinetInput
    feeder: MunicipalFeederInput | None = None

    @model_validator(mode="after")
    def _validate_urban(self) -> UrbanPublicFlexRequest:
        n = len(self.import_price_eur_kwh)
        _validate_series_values(self.import_price_eur_kwh, "import_price_eur_kwh", n)
        if self.co2_intensity_kg_per_kwh is not None:
            _validate_series_values(
                self.co2_intensity_kg_per_kwh,
                "co2_intensity_kg_per_kwh",
                n,
                min_value=0.0,
            )
        _validate_series_values(
            self.imbalance_price_eur_kwh, "imbalance_price_eur_kwh", n
        )
        if self.swap_cabinet.self_discharge_rate_per_hour * self.dt_hours >= 1.0:
            raise ValueError(
                "Per-step swap cabinet self-discharge (rate * dt_hours) must be < 1.0"
            )
        _validate_series_values(
            self.swap_cabinet.swap_demand_packs,
            "swap_cabinet.swap_demand_packs",
            n,
            min_value=0.0,
        )
        _validate_series_values(
            self.swap_cabinet.min_reserve_packs,
            "swap_cabinet.min_reserve_packs",
            n,
            min_value=0.0,
            max_value=float(self.swap_cabinet.num_bays),
        )
        if self.swap_cabinet.min_reserve_packs_series is not None:
            _validate_series_values(
                self.swap_cabinet.min_reserve_packs_series,
                "swap_cabinet.min_reserve_packs_series",
                n,
                min_value=0.0,
                max_value=float(self.swap_cabinet.num_bays),
            )
        if self.swap_cabinet.cabinet_feeder_cap_kw is not None:
            _validate_series_values(
                self.swap_cabinet.cabinet_feeder_cap_kw,
                "swap_cabinet.cabinet_feeder_cap_kw",
                n,
                min_value=0.0,
            )
        if self.street_lighting is not None:
            sl = self.street_lighting
            if sl.traffic_index is not None:
                _validate_series_values(
                    sl.traffic_index,
                    "street_lighting.traffic_index",
                    n,
                    min_value=0.0,
                    max_value=1.0,
                )
            if sl.dr_disutility_eur_kwh is not None:
                _validate_series_values(
                    sl.dr_disutility_eur_kwh,
                    "street_lighting.dr_disutility_eur_kwh",
                    n,
                    min_value=0.0,
                )
            if isinstance(sl.dr_event_mask, list) and len(sl.dr_event_mask) != n:
                raise ValueError(
                    f"street_lighting.dr_event_mask length ({len(sl.dr_event_mask)}) "
                    f"must match horizon ({n})"
                )
            if isinstance(sl.is_dark, list) and len(sl.is_dark) != n:
                raise ValueError(
                    f"street_lighting.is_dark length ({len(sl.is_dark)}) "
                    f"must match horizon ({n})"
                )
            if sl.solar_elevation_deg is not None:
                _validate_series_values(
                    sl.solar_elevation_deg, "street_lighting.solar_elevation_deg", n
                )
            if sl.active_classes is not None and len(sl.active_classes) != n:
                raise ValueError(
                    f"street_lighting.active_classes length ({len(sl.active_classes)}) "
                    f"must match horizon ({n})"
                )
        if self.feeder is not None:
            if self.feeder.import_cap_kw is not None:
                _validate_series_values(
                    self.feeder.import_cap_kw, "feeder.import_cap_kw", n, min_value=0.0
                )
            if self.feeder.export_cap_kw is not None:
                _validate_series_values(
                    self.feeder.export_cap_kw, "feeder.export_cap_kw", n, min_value=0.0
                )
            if self.feeder.pv_generation_kw is not None:
                _validate_series_values(
                    self.feeder.pv_generation_kw,
                    "feeder.pv_generation_kw",
                    n,
                    min_value=0.0,
                )
            if self.feeder.export_price_eur_kwh is not None:
                _validate_series_values(
                    self.feeder.export_price_eur_kwh, "feeder.export_price_eur_kwh", n
                )
        return self


class UrbanPublicFlexResponse(BaseModel):
    hydrated_from_environment: dict[str, Any] | None = None
    series: dict[str, Any]
    kpis: dict[str, Any]
    lighting_summary: dict[str, Any]
    cabinet_summary: dict[str, Any]
