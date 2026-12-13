"""Pydantic v2 request and response schemas for heavy-industry & offshore hybrid endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

H2_LHV_KWH_PER_KG: float = 33.33

FloatOrSeries = float | list[float]


def _validate_series_length(
    value: FloatOrSeries | None,
    expected_len: int,
    field_name: str,
    *,
    min_value: float | None = None,
    strict_min: bool = False,
) -> None:
    if value is None:
        return
    items = value if isinstance(value, list) else [value]
    if isinstance(value, list) and len(value) != expected_len:
        raise ValueError(
            f"{field_name} length ({len(value)}) must match horizon length ({expected_len})"
        )
    if min_value is not None:
        for idx, item in enumerate(items):
            if strict_min and item <= min_value:
                raise ValueError(f"{field_name}[{idx}] must be > {min_value}")
            if not strict_min and item < min_value:
                raise ValueError(f"{field_name}[{idx}] must be >= {min_value}")


class HydrationProvenance(BaseModel):
    """Documents environment fields applied and kW->MW unit conversions."""

    model_config = ConfigDict(extra="forbid")

    environment_id: int
    environment_name: str
    country: str
    kw_to_mw_factor: float = 0.001
    applied_fields: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. TMP Pulp Refiner + Hybrid Drying Kiln Portfolio (MW / MWh / EUR/MWh / dt_h)
# ---------------------------------------------------------------------------


class TmpRefinerConfig(BaseModel):
    """Thermomechanical pulp (TMP) refiner & pulp chest buffer configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    pulp_draw_adt_per_h: FloatOrSeries = Field(default=12.0)
    specific_energy_mwh_per_adt: float = Field(default=2.1, gt=0.0)
    min_refiner_load_mw: FloatOrSeries = Field(default=10.0)
    max_refiner_load_mw: FloatOrSeries = Field(default=40.0)
    standby_power_mw: float = Field(default=3.0, ge=0.0)
    chest_min_adt: float = Field(default=50.0, ge=0.0)
    chest_max_adt: float = Field(default=350.0, ge=0.0)
    chest_initial_adt: float = Field(default=180.0, ge=0.0)
    chest_terminal_target_adt: float | None = Field(default=None, ge=0.0)
    chest_terminal_min_adt: float | None = Field(default=None, ge=0.0)
    chest_terminal_max_adt: float | None = Field(default=None, ge=0.0)
    retention_alpha: float | None = Field(default=None, ge=0.0, le=1.0)
    decay_rate_per_h: float | None = Field(default=None, ge=0.0)
    steam_recovery_mwh_th_per_mwh_e: float | None = Field(default=None, ge=0.0, le=1.0)
    steam_value_eur_per_mwh_th: FloatOrSeries | None = None
    grid_emission_factor_tco2_per_mwh: FloatOrSeries | None = None
    steam_displaced_emission_factor_tco2_per_mwh_th: float | None = Field(
        default=None, ge=0.0
    )

    @model_validator(mode="after")
    def _validate_tmp_bounds(self) -> TmpRefinerConfig:
        if self.chest_max_adt < self.chest_min_adt:
            raise ValueError("chest_max_adt must be >= chest_min_adt")
        if not (self.chest_min_adt <= self.chest_initial_adt <= self.chest_max_adt):
            raise ValueError(
                "chest_initial_adt must lie within [chest_min_adt, chest_max_adt]"
            )
        if (
            self.chest_terminal_min_adt is not None
            and self.chest_terminal_max_adt is not None
            and self.chest_terminal_min_adt > self.chest_terminal_max_adt
        ):
            raise ValueError("chest_terminal_min_adt must be <= chest_terminal_max_adt")
        return self


class DryingKilnConfig(BaseModel):
    """Hybrid electric + natural-gas drying kiln configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    dry_mass_tonnes: float = Field(default=120.0, gt=0.0)
    initial_moisture: float = Field(default=0.35, gt=0.0)
    critical_moisture: float = Field(default=0.18, gt=0.0)
    equilibrium_moisture: float = Field(default=0.02, ge=0.0)
    target_final_moisture: float = Field(default=0.06, gt=0.0)
    min_final_moisture: float | None = Field(default=None, gt=0.0)
    page_exponent_n: float = Field(default=1.0, gt=0.0)
    latent_heat_mwh_per_tonne: float = Field(default=0.68, gt=0.0)
    evaporation_efficiency: float = Field(default=0.82, gt=0.0, le=1.0)
    electric_max_thermal_mw: FloatOrSeries = Field(default=12.0)
    electric_cop: FloatOrSeries = Field(default=2.6)
    gas_max_thermal_mw: FloatOrSeries = Field(default=15.0)
    gas_efficiency: float = Field(default=0.88, gt=0.0, le=1.0)
    kiln_min_thermal_mw: FloatOrSeries = Field(default=0.0)
    kiln_max_thermal_mw: FloatOrSeries | None = None
    ambient_temp_c: FloatOrSeries = Field(default=20.0)
    max_product_temp_c: float = Field(default=160.0)
    thermal_resistance_c_per_mw: float = Field(default=5.0, gt=0.0)
    grid_emission_factor_tco2_per_mwh: FloatOrSeries | None = None
    gas_emission_factor_tco2_per_mwh: float | None = Field(default=None, ge=0.0)
    baseline_fuel_mode: Literal["gas_first", "electric_first"] = "gas_first"

    @model_validator(mode="after")
    def _validate_moisture_bounds(self) -> DryingKilnConfig:
        if not (
            self.equilibrium_moisture
            < self.target_final_moisture
            < self.initial_moisture
        ):
            raise ValueError(
                "Moisture bounds must satisfy equilibrium_moisture < target_final_moisture < initial_moisture"
            )
        if self.min_final_moisture is not None and not (
            self.equilibrium_moisture
            < self.min_final_moisture
            <= self.target_final_moisture
        ):
            raise ValueError(
                "min_final_moisture must satisfy equilibrium_moisture < min_final_moisture <= target_final_moisture"
            )
        return self


class KilnTmpPortfolioRequest(BaseModel):
    """Request payload for co-optimized TMP refiner + hybrid drying kiln portfolio."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    electricity_prices_eur_per_mwh: list[float] = Field(
        ..., min_length=4, max_length=720
    )
    gas_prices_eur_per_mwh: FloatOrSeries
    dt_h: float = Field(default=1.0, gt=0.0, le=24.0)
    feeder_cap_mw: FloatOrSeries | None = None
    grid_emission_factor_tco2_per_mwh: FloatOrSeries | None = None
    gas_emission_factor_tco2_per_mwh: float | None = Field(default=None, ge=0.0)
    steam_value_eur_per_mwh_th: FloatOrSeries | None = None
    steam_displaced_emission_factor_tco2_per_mwh_th: float | None = Field(
        default=None, ge=0.0
    )
    tmp: TmpRefinerConfig
    kiln: DryingKilnConfig

    @model_validator(mode="after")
    def _validate_series(self) -> KilnTmpPortfolioRequest:
        n = len(self.electricity_prices_eur_per_mwh)
        _validate_series_length(
            self.gas_prices_eur_per_mwh, n, "gas_prices_eur_per_mwh"
        )
        _validate_series_length(self.feeder_cap_mw, n, "feeder_cap_mw", min_value=0.0)
        _validate_series_length(
            self.grid_emission_factor_tco2_per_mwh,
            n,
            "grid_emission_factor_tco2_per_mwh",
            min_value=0.0,
        )
        _validate_series_length(
            self.steam_value_eur_per_mwh_th, n, "steam_value_eur_per_mwh_th"
        )
        _validate_series_length(
            self.tmp.pulp_draw_adt_per_h, n, "tmp.pulp_draw_adt_per_h", min_value=0.0
        )
        _validate_series_length(
            self.tmp.min_refiner_load_mw, n, "tmp.min_refiner_load_mw", min_value=0.0
        )
        _validate_series_length(
            self.tmp.max_refiner_load_mw, n, "tmp.max_refiner_load_mw", min_value=0.0
        )
        _validate_series_length(
            self.kiln.electric_max_thermal_mw,
            n,
            "kiln.electric_max_thermal_mw",
            min_value=0.0,
        )
        _validate_series_length(
            self.kiln.electric_cop,
            n,
            "kiln.electric_cop",
            min_value=0.0,
            strict_min=True,
        )
        _validate_series_length(
            self.kiln.gas_max_thermal_mw,
            n,
            "kiln.gas_max_thermal_mw",
            min_value=0.0,
        )
        _validate_series_length(
            self.kiln.kiln_min_thermal_mw,
            n,
            "kiln.kiln_min_thermal_mw",
            min_value=0.0,
        )
        _validate_series_length(
            self.kiln.kiln_max_thermal_mw,
            n,
            "kiln.kiln_max_thermal_mw",
            min_value=0.0,
        )
        _validate_series_length(self.kiln.ambient_temp_c, n, "kiln.ambient_temp_c")
        return self


class KilnTmpPortfolioResponse(BaseModel):
    """Response payload from ``optimize_industrial_plant_portfolio``."""

    model_config = ConfigDict(extra="allow")

    status: str
    horizon_steps: int
    dt_h: float
    feeder_cap_binding: bool
    duality_gap_bound_eur: float
    lagrange_multiplier_eur_per_mwh_th: float
    tmp: dict[str, Any]
    kiln: dict[str, Any]
    plant: dict[str, Any]
    kpis: dict[str, Any]
    hydrated_from_environment: HydrationProvenance | None = None


# ---------------------------------------------------------------------------
# 2. Aluminum Smelter Potline & Steel EAF Interruptible DR (MW / EUR/MWh / dt_hours)
# ---------------------------------------------------------------------------


class PotlineHardwareConfig(BaseModel):
    """Physical Hall-Heroult aluminum potline hardware specification."""

    model_config = STRICT_SCHEMA_CONFIG

    n_pots: int = Field(default=200, ge=1)
    pot_resistance_ohm: float = Field(default=7.5e-6, gt=0.0)
    back_emf_v: float = Field(default=1.75, ge=0.0)
    rectifier_efficiency: float = Field(default=0.975, gt=0.0, le=1.0)
    current_efficiency: float = Field(default=0.94, gt=0.0, le=1.0)
    reaction_enthalpy_mwh_per_t_al: float = Field(default=6.34, ge=0.0)
    thermal_capacitance_mwh_per_c: float = Field(default=14.0, gt=0.0)
    heat_loss_ua_mw_per_c: float = Field(default=0.156, ge=0.0)
    t_freeze_c: float = Field(default=940.0)
    t_max_c: float = Field(default=980.0)
    nominal_power_mw: float = Field(default=285.0, gt=0.0)
    min_power_mw: float | None = Field(default=None, ge=0.0)
    max_power_mw: float | None = Field(default=None, ge=0.0)
    ramp_rate_mw_per_min: float = Field(default=120.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_potline(self) -> PotlineHardwareConfig:
        if self.t_freeze_c >= self.t_max_c:
            raise ValueError("t_freeze_c must be < t_max_c")
        if self.min_power_mw is not None and self.min_power_mw > self.nominal_power_mw:
            raise ValueError("min_power_mw must be <= nominal_power_mw")
        if self.max_power_mw is not None and self.max_power_mw < self.nominal_power_mw:
            raise ValueError("max_power_mw must be >= nominal_power_mw")
        return self


class SmelterDispatchConfig(BaseModel):
    """Aluminum potline virtual-battery modulation and reserve co-optimization config."""

    model_config = STRICT_SCHEMA_CONFIG

    potline: PotlineHardwareConfig | None = None
    electricity_prices_eur_per_mwh: list[float] = Field(
        ..., min_length=4, max_length=720
    )
    dt_hours: FloatOrSeries = Field(default=1.0)
    ambient_temp_c: FloatOrSeries = Field(default=25.0)
    initial_bath_temp_c: float = Field(default=960.0)
    t_min_c: float | None = None
    t_max_c: float | None = None
    thermal_reserve_margin_c: float = Field(default=0.0, ge=0.0)
    terminal_bath_temp_min_c: float | None = None
    terminal_bath_temp_max_c: float | None = None
    min_power_mw: FloatOrSeries | None = None
    max_power_mw: FloatOrSeries | None = None
    nominal_power_mw: FloatOrSeries | None = None
    production_opportunity_cost_eur_per_mwh: FloatOrSeries = Field(default=0.0)
    overcurrent_wear_cost_eur_per_mwh: FloatOrSeries = Field(default=0.0)
    fcr_capacity_price_eur_per_mw_h: FloatOrSeries = Field(default=0.0)
    mfrr_up_capacity_price_eur_per_mw_h: FloatOrSeries = Field(default=0.0)
    mfrr_down_capacity_price_eur_per_mw_h: FloatOrSeries = Field(default=0.0)
    fcr_max_mw: FloatOrSeries | None = None
    mfrr_up_max_mw: FloatOrSeries | None = None
    mfrr_down_max_mw: FloatOrSeries | None = None
    grid_carbon_intensity_kg_per_mwh: FloatOrSeries | None = None
    thermal_gain_mw_th_per_mw_ac: float | None = Field(default=None, gt=0.0)
    thermal_intercept_mw_th: float | None = None
    thermal_retention_override: FloatOrSeries | None = None

    @model_validator(mode="after")
    def _validate_smelter(self) -> SmelterDispatchConfig:
        n = len(self.electricity_prices_eur_per_mwh)
        _validate_series_length(
            self.dt_hours, n, "smelter.dt_hours", min_value=0.0, strict_min=True
        )
        _validate_series_length(self.ambient_temp_c, n, "smelter.ambient_temp_c")
        _validate_series_length(
            self.grid_carbon_intensity_kg_per_mwh,
            n,
            "smelter.grid_carbon_intensity_kg_per_mwh",
            min_value=0.0,
        )
        t_freeze = self.potline.t_freeze_c if self.potline is not None else 940.0
        t_max_hw = self.potline.t_max_c if self.potline is not None else 980.0
        t_lo = (self.t_min_c if self.t_min_c is not None else t_freeze) + (
            self.thermal_reserve_margin_c
        )
        t_hi = (self.t_max_c if self.t_max_c is not None else t_max_hw) - (
            self.thermal_reserve_margin_c
        )
        if t_lo > t_hi:
            raise ValueError(
                "thermal_reserve_margin_c leaves an empty bath temperature envelope"
            )
        if not (t_lo - 1e-9 <= self.initial_bath_temp_c <= t_hi + 1e-9):
            raise ValueError(
                f"initial_bath_temp_c ({self.initial_bath_temp_c}) must lie in [{t_lo}, {t_hi}] C"
            )
        return self


class ReserveProductSpec(BaseModel):
    """Single ENTSO-E reserve product delivery and activation definition."""

    model_config = STRICT_SCHEMA_CONFIG

    delivery_duration_hours: float = Field(..., gt=0.0)
    full_activation_time_seconds: float = Field(..., ge=0.0)


class SmelterHeadroomConfig(BaseModel):
    """Optional explicit override for potline freeze-out & ENTSO-E headroom analysis."""

    model_config = STRICT_SCHEMA_CONFIG

    potline: PotlineHardwareConfig | None = None
    bath_temp_c: float = Field(default=960.0)
    ambient_temp_c: float = Field(default=25.0)
    operating_power_mw: float | None = Field(default=None, ge=0.0)
    t_min_c: float | None = None
    t_max_c: float | None = None
    shed_power_mw: float = Field(default=0.0, ge=0.0)
    post_event_temp_c: float | None = None
    recovery_target_temp_c: float | None = None
    recovery_power_mw: float | None = Field(default=None, ge=0.0)
    min_bid_mw: float = Field(default=1.0, ge=0.0)
    reserve_products: dict[str, ReserveProductSpec] | None = None


class EafHeatModeConfig(BaseModel):
    """Discrete tap-to-tap operating mode for a steel Electric Arc Furnace."""

    model_config = STRICT_SCHEMA_CONFIG

    name: str = Field(..., min_length=1, max_length=64)
    power_profile_mw: list[float] = Field(..., min_length=1, max_length=64)
    overhead_eur: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_profile(self) -> EafHeatModeConfig:
        if any(p < 0.0 for p in self.power_profile_mw):
            raise ValueError("power_profile_mw values must be >= 0")
        return self


class EafBatchConfig(BaseModel):
    """Steel Electric Arc Furnace (EAF) discrete batch & interruptible DR config."""

    model_config = STRICT_SCHEMA_CONFIG

    electricity_prices_eur_per_mwh: list[float] = Field(
        ..., min_length=4, max_length=720
    )
    dt_hours: FloatOrSeries = Field(default=1.0)
    tonnes_per_heat: float = Field(default=100.0, gt=0.0)
    target_heats: int | None = Field(default=None, ge=0)
    target_tonnes: float | None = Field(default=None, ge=0.0)
    heat_modes: list[EafHeatModeConfig] | None = Field(default=None, min_length=1)
    heat_power_profile_mw: list[float] | None = Field(default=None, min_length=1)
    min_turnaround_steps: int = Field(default=0, ge=0)
    idle_power_mw: float = Field(default=2.0, ge=0.0)
    base_site_load_mw: FloatOrSeries = Field(default=0.0)
    transformer_cap_mw: FloatOrSeries | None = None
    peak_demand_charge_eur_per_mw: float = Field(default=0.0, ge=0.0)
    interruptible_event_mask: list[bool] | None = None
    event_power_cap_mw: FloatOrSeries | None = None
    event_payment_eur_per_mwh: FloatOrSeries = Field(default=0.0)
    event_reference_power_mw: float | None = Field(default=None, ge=0.0)
    interruptible_reserve_price_eur_per_mw_h: FloatOrSeries = Field(default=0.0)
    min_interruptible_power_mw: float | None = Field(default=None, ge=0.0)
    max_interruptible_mw: float | None = Field(default=None, ge=0.0)
    grid_carbon_intensity_kg_per_mwh: FloatOrSeries | None = None

    @model_validator(mode="after")
    def _validate_eaf(self) -> EafBatchConfig:
        has_heats = self.target_heats is not None
        has_tonnes = self.target_tonnes is not None
        if has_heats == has_tonnes:
            raise ValueError(
                "Specify exactly one of 'target_heats' or 'target_tonnes' on eaf"
            )
        n = len(self.electricity_prices_eur_per_mwh)
        _validate_series_length(
            self.dt_hours, n, "eaf.dt_hours", min_value=0.0, strict_min=True
        )
        _validate_series_length(
            self.base_site_load_mw, n, "eaf.base_site_load_mw", min_value=0.0
        )
        _validate_series_length(
            self.transformer_cap_mw, n, "eaf.transformer_cap_mw", min_value=0.0
        )
        if (
            self.interruptible_event_mask is not None
            and len(self.interruptible_event_mask) != n
        ):
            raise ValueError(
                f"eaf.interruptible_event_mask length ({len(self.interruptible_event_mask)}) "
                f"must match horizon length ({n})"
            )
        _validate_series_length(
            self.grid_carbon_intensity_kg_per_mwh,
            n,
            "eaf.grid_carbon_intensity_kg_per_mwh",
            min_value=0.0,
        )
        return self


class SmelterEafInterruptibleRequest(BaseModel):
    """Request payload for integrated aluminum smelter + steel EAF interruptible DR."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    smelter: SmelterDispatchConfig | None = None
    smelter_headroom: SmelterHeadroomConfig | None = None
    eaf: EafBatchConfig | None = None

    @model_validator(mode="after")
    def _require_at_least_one_asset(self) -> SmelterEafInterruptibleRequest:
        if self.smelter is None and self.eaf is None:
            raise ValueError(
                "Provide at least one of 'smelter' or 'eaf' configurations"
            )
        return self


class SmelterEafInterruptibleResponse(BaseModel):
    """Response payload from ``evaluate_industrial_interruptible_portfolio``."""

    model_config = ConfigDict(extra="allow")

    smelter: dict[str, Any] | None = None
    smelter_headroom: dict[str, Any] | None = None
    eaf: dict[str, Any] | None = None
    portfolio_kpis: dict[str, Any]
    hydrated_from_environment: HydrationProvenance | None = None


# ---------------------------------------------------------------------------
# 3. Offshore Wind + Floating PV + BESS + H2 Hybrid Export Park
# ---------------------------------------------------------------------------


class OffshoreGenerationConfig(BaseModel):
    """Offshore wind + marine floating solar PV generation configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    wind_speed_m_s: list[float] = Field(..., min_length=4, max_length=720)
    wind_rated_mw: float = Field(..., ge=0.0)
    dt_hours: FloatOrSeries | None = None
    wind_cut_in_m_s: float = Field(default=3.0, ge=0.0)
    wind_rated_m_s: float = Field(default=12.0, gt=0.0)
    wind_cut_out_m_s: float = Field(default=25.0, gt=0.0)
    air_density_kg_m3: FloatOrSeries | None = None
    wind_wake_loss_fraction: float = Field(default=0.08, ge=0.0, lt=1.0)
    wind_array_efficiency: float = Field(default=0.985, gt=0.0, le=1.0)
    wind_availability: float = Field(default=0.97, ge=0.0, le=1.0)
    fpv_dc_capacity_mw: float = Field(default=0.0, ge=0.0)
    fpv_ac_capacity_mw: float | None = Field(default=None, ge=0.0)
    irradiance_w_m2: FloatOrSeries = Field(default=0.0)
    ambient_temp_c: FloatOrSeries = Field(default=12.0)
    sea_surface_temp_c: FloatOrSeries | None = None
    significant_wave_height_m: FloatOrSeries = Field(default=0.0)
    fpv_water_coupling_alpha: float = Field(default=0.55, ge=0.0, le=1.0)
    fpv_faiman_u0: float = Field(default=31.0, gt=0.0)
    fpv_faiman_u1: float = Field(default=7.2, ge=0.0)
    fpv_land_ref_u0: float = Field(default=25.0, gt=0.0)
    fpv_land_ref_u1: float = Field(default=6.84, ge=0.0)
    fpv_surface_wind_factor: float = Field(default=0.65, ge=0.0, le=1.0)
    fpv_temp_coeff_per_c: float = Field(default=-0.0035, le=0.0)
    fpv_albedo_boost_fraction: float = Field(default=0.03, ge=0.0)
    fpv_wave_tilt_loss_per_m: float = Field(default=0.025, ge=0.0)
    fpv_soiling_loss_fraction: float = Field(default=0.02, ge=0.0, lt=1.0)
    fpv_bos_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    fpv_availability: float = Field(default=0.98, ge=0.0, le=1.0)
    export_cable_rating_mw: FloatOrSeries | None = None

    @model_validator(mode="after")
    def _validate_wind_and_fpv(self) -> OffshoreGenerationConfig:
        if any(v < 0.0 for v in self.wind_speed_m_s):
            raise ValueError("wind_speed_m_s values must be >= 0")
        if not (self.wind_cut_in_m_s < self.wind_rated_m_s < self.wind_cut_out_m_s):
            raise ValueError(
                "Require wind_cut_in_m_s < wind_rated_m_s < wind_cut_out_m_s"
            )
        n = len(self.wind_speed_m_s)
        _validate_series_length(
            self.irradiance_w_m2, n, "generation.irradiance_w_m2", min_value=0.0
        )
        _validate_series_length(self.ambient_temp_c, n, "generation.ambient_temp_c")
        _validate_series_length(
            self.sea_surface_temp_c, n, "generation.sea_surface_temp_c"
        )
        _validate_series_length(
            self.significant_wave_height_m,
            n,
            "generation.significant_wave_height_m",
            min_value=0.0,
        )
        return self


class SubseaCableConfig(BaseModel):
    """Subsea HVAC or HVDC-VSC export cable electrical & thermal configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    technology: Literal["hvac", "hvdc_vsc"]
    cable_length_km: float = Field(..., gt=0.0)
    n_circuits: int = Field(default=1, ge=1)
    rated_current_a: float = Field(..., gt=0.0)
    resistance_ohm_per_km: float = Field(..., ge=0.0)
    export_pwl_segments: int = Field(default=8, ge=1, le=64)
    max_conductor_temp_c: float = Field(default=90.0, ge=20.0, le=150.0)
    ref_seabed_temp_c: float = Field(default=15.0, ge=-5.0)
    seabed_temp_c: FloatOrSeries | None = None
    # HVAC fields
    voltage_kv: float | None = Field(default=None, gt=0.0)
    frequency_hz: float | None = Field(default=None, gt=0.0)
    capacitance_uf_per_km: float | None = Field(default=None, ge=0.0)
    reactive_compensation_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    dielectric_loss_mw: float | None = Field(default=None, ge=0.0)
    # HVDC-VSC fields
    dc_voltage_kv: float | None = Field(default=None, gt=0.0)
    n_converter_stations: int | None = Field(default=None, ge=1)
    converter_rated_mw: float | None = Field(default=None, gt=0.0)
    converter_no_load_loss_fraction: float | None = Field(default=None, ge=0.0, le=0.25)
    converter_linear_loss_fraction: float | None = Field(default=None, ge=0.0, le=0.25)
    converter_quad_loss_fraction: float | None = Field(default=None, ge=0.0, le=0.25)

    @model_validator(mode="after")
    def _validate_cable_voltage(self) -> SubseaCableConfig:
        if self.ref_seabed_temp_c >= self.max_conductor_temp_c:
            raise ValueError("ref_seabed_temp_c must be < max_conductor_temp_c")
        if self.technology == "hvac" and self.voltage_kv is None:
            raise ValueError("cable.voltage_kv is required when technology='hvac'")
        if (
            self.technology == "hvdc_vsc"
            and self.dc_voltage_kv is None
            and self.voltage_kv is None
        ):
            raise ValueError(
                "cable.dc_voltage_kv (or cable.voltage_kv) is required when technology='hvdc_vsc'"
            )
        return self


class OffshoreElectrolyserConfig(BaseModel):
    """Offshore or onshore PEM/alkaline electrolyser configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    location: Literal["offshore", "onshore"] = "offshore"
    max_power_mw: float = Field(default=0.0, ge=0.0)
    nominal_load_fraction: float = Field(default=1.0, gt=0.0, le=1.0)
    sec_nominal_kwh_per_kg: float = Field(default=52.0, ge=H2_LHV_KWH_PER_KG)
    sec_overload_kwh_per_kg: float | None = Field(default=None, ge=H2_LHV_KWH_PER_KG)
    h2_price_eur_per_kg: FloatOrSeries = Field(default=4.0)
    var_om_eur_per_kg: float = Field(default=0.20, ge=0.0)

    @model_validator(mode="after")
    def _validate_sec(self) -> OffshoreElectrolyserConfig:
        if (
            self.sec_overload_kwh_per_kg is not None
            and self.sec_overload_kwh_per_kg < self.sec_nominal_kwh_per_kg
        ):
            raise ValueError(
                "sec_overload_kwh_per_kg must be >= sec_nominal_kwh_per_kg"
            )
        return self


class OffshoreBessConfig(BaseModel):
    """Offshore platform battery energy storage system configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    capacity_mwh: float = Field(default=0.0, ge=0.0)
    min_soc_mwh: float = Field(default=0.0, ge=0.0)
    max_soc_mwh: float | None = Field(default=None, ge=0.0)
    initial_soc_mwh: float | None = Field(default=None, ge=0.0)
    terminal_min_soc_mwh: float | None = Field(default=None, ge=0.0)
    terminal_max_soc_mwh: float | None = Field(default=None, ge=0.0)
    max_charge_mw: float = Field(default=0.0, ge=0.0)
    max_discharge_mw: float = Field(default=0.0, ge=0.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    retention_per_hour: FloatOrSeries = Field(default=1.0)
    charge_degradation_eur_per_mwh: float = Field(default=0.0, ge=0.0)
    discharge_degradation_eur_per_mwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> OffshoreBessConfig:
        s_max = self.capacity_mwh if self.max_soc_mwh is None else self.max_soc_mwh
        if self.min_soc_mwh > s_max or s_max > self.capacity_mwh:
            raise ValueError("Require 0 <= min_soc_mwh <= max_soc_mwh <= capacity_mwh")
        if self.initial_soc_mwh is not None and not (
            self.min_soc_mwh <= self.initial_soc_mwh <= s_max
        ):
            raise ValueError(
                "initial_soc_mwh must lie within [min_soc_mwh, max_soc_mwh]"
            )
        return self


class OffshoreH2BufferConfig(BaseModel):
    """Hydrogen buffer storage tank & pipeline off-take configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    h2_offtake_price_eur_per_kg: FloatOrSeries | None = None
    h2_offtake_demand_kg: FloatOrSeries = Field(default=0.0)
    shortfall_penalty_eur_per_kg: float = Field(default=0.0, ge=0.0)
    max_offtake_kg_per_h: FloatOrSeries | None = None
    capacity_kg: float = Field(default=0.0, ge=0.0)
    min_inventory_kg: float = Field(default=0.0, ge=0.0)
    max_inventory_kg: float | None = Field(default=None, ge=0.0)
    initial_inventory_kg: float | None = Field(default=None, ge=0.0)
    terminal_min_inventory_kg: float | None = Field(default=None, ge=0.0)
    terminal_max_inventory_kg: float | None = Field(default=None, ge=0.0)
    max_injection_kg_per_h: float = Field(default=0.0, ge=0.0)
    max_withdrawal_kg_per_h: float = Field(default=0.0, ge=0.0)
    injection_efficiency: float = Field(default=0.99, gt=0.0, le=1.0)
    withdrawal_efficiency: float = Field(default=0.99, gt=0.0, le=1.0)
    retention_per_hour: FloatOrSeries = Field(default=1.0)
    compression_cost_eur_per_kg: float = Field(default=0.0, ge=0.0)
    withdrawal_cost_eur_per_kg: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_inventory_bounds(self) -> OffshoreH2BufferConfig:
        h_max = (
            self.capacity_kg if self.max_inventory_kg is None else self.max_inventory_kg
        )
        if self.min_inventory_kg > h_max or h_max > self.capacity_kg:
            raise ValueError(
                "Require 0 <= min_inventory_kg <= max_inventory_kg <= capacity_kg"
            )
        if self.initial_inventory_kg is not None and not (
            self.min_inventory_kg <= self.initial_inventory_kg <= h_max
        ):
            raise ValueError(
                "initial_inventory_kg must lie within [min_inventory_kg, max_inventory_kg]"
            )
        return self


class OffshoreEconomicsConfig(BaseModel):
    """CAPEX, fixed O&M, WACC, and emissions parameters for LCOH & NPV."""

    model_config = STRICT_SCHEMA_CONFIG

    discount_rate: float = Field(default=0.07, ge=0.0, lt=1.0)
    project_lifetime_years: int = Field(default=25, ge=1)
    fpv_capex_eur: float = Field(default=0.0, ge=0.0)
    bess_capex_eur: float = Field(default=0.0, ge=0.0)
    electrolyser_capex_eur: float = Field(default=0.0, ge=0.0)
    h2_buffer_capex_eur: float = Field(default=0.0, ge=0.0)
    fpv_fixed_om_eur_per_yr: float = Field(default=0.0, ge=0.0)
    bess_fixed_om_eur_per_yr: float = Field(default=0.0, ge=0.0)
    electrolyser_fixed_om_eur_per_yr: float = Field(default=0.0, ge=0.0)
    h2_buffer_fixed_om_eur_per_yr: float = Field(default=0.0, ge=0.0)
    grid_emission_factor_tco2e_per_mwh: float | None = Field(default=None, ge=0.0)
    smr_h2_emission_factor_kg_co2e_per_kg_h2: float = Field(default=11.28, ge=0.0)


class OffshoreHybridParkRequest(BaseModel):
    """Request payload for offshore wind + floating PV + subsea cable + BESS + H2."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    generation: OffshoreGenerationConfig
    cable: SubseaCableConfig
    spot_price_eur_per_mwh: list[float] = Field(..., min_length=4, max_length=720)
    dt_hours: FloatOrSeries = Field(default=1.0)
    export_var_cost_eur_per_mwh: float = Field(default=0.0, ge=0.0)
    include_cable_no_load_cost: bool = True
    electrolyser: OffshoreElectrolyserConfig | None = None
    bess: OffshoreBessConfig | None = None
    h2_buffer: OffshoreH2BufferConfig | None = None
    economics: OffshoreEconomicsConfig | None = None

    @model_validator(mode="after")
    def _validate_horizon_alignment(self) -> OffshoreHybridParkRequest:
        n = len(self.generation.wind_speed_m_s)
        if len(self.spot_price_eur_per_mwh) != n:
            raise ValueError(
                f"spot_price_eur_per_mwh length ({len(self.spot_price_eur_per_mwh)}) "
                f"must match generation.wind_speed_m_s length ({n})"
            )
        _validate_series_length(
            self.dt_hours, n, "dt_hours", min_value=0.0, strict_min=True
        )
        return self


class OffshoreHybridParkResponse(BaseModel):
    """Response payload from ``evaluate_offshore_hybrid_park``."""

    model_config = ConfigDict(extra="allow")

    generation: dict[str, Any]
    cable: dict[str, Any]
    baseline: dict[str, Any]
    dispatch: dict[str, Any]
    h2_buffer_dispatch: dict[str, Any] | None = None
    economics: dict[str, Any]
    hydrated_from_environment: HydrationProvenance | None = None
