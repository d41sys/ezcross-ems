"""Pydantic v2 request and response schemas for the Agrivoltaics, BIPV & SWRO studio."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

_DEFAULT_COLLECTOR_WIDTH_M = 2.0
_DEFAULT_MAX_TILT_DEG = 55.0


def _ensure_finite_non_negative_seq(values: list[float], name: str) -> None:
    for idx, val in enumerate(values):
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(f"{name}[{idx}] must be a finite number >= 0")


def _expand_scalar_or_seq(
    value: float | list[float],
    expected_len: int,
    name: str,
) -> list[float]:
    if isinstance(value, bool):
        raise ValueError(
            f"{name} must be a finite number or sequence of finite numbers"
        )
    if isinstance(value, (int, float)):
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError(f"{name} must be finite")
        return [fval] * expected_len
    if len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) must match horizon length ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        fval = float(item)
        if not math.isfinite(fval):
            raise ValueError(f"{name}[{idx}] must be finite")
        out.append(fval)
    return out


class HydratedEnvironmentInfo(BaseModel):
    """Provenance record for optional database environment hydration."""

    model_config = ConfigDict(extra="forbid")

    environment_id: int
    environment_name: str
    country: str
    applied_fields: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Agrivoltaics Co-Optimization
# ---------------------------------------------------------------------------


class AgrivoltaicsRequest(BaseModel):
    """Request schema for bifacial agrivoltaic tracker & crop co-optimization."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)

    # Required market price horizon in EUR/MWh (mixed units: PV capacity is in kW)
    epex_price_eur_per_mwh: list[float] = Field(min_length=12, max_length=720)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)

    # Solar position: either explicit (elevation, azimuth) series or latitude_deg
    solar_elevation_deg: list[float] | None = None
    solar_azimuth_deg: list[float] | None = None
    latitude_deg: float | None = Field(default=None, ge=-90.0, le=90.0)
    start_day_of_year: float | None = Field(default=None, ge=1.0, le=366.0)
    start_solar_hour: float | None = Field(default=None, ge=0.0, le=24.0)

    # Irradiance: either (dni_w_m2, dhi_w_m2) or ghi_w_m2
    dni_w_m2: list[float] | None = None
    dhi_w_m2: list[float] | None = None
    ghi_w_m2: list[float] | None = None

    ambient_temp_c: float | list[float] | None = None
    wind_speed_m_s: float | list[float] | None = None

    # Array geometry & bifacial PV parameters (kW)
    collector_width_m: float | None = Field(default=None, gt=0.0)
    row_pitch_m: float | None = Field(default=None, gt=0.0)
    gcr: float | None = Field(default=None, gt=0.0, lt=1.0)
    hub_height_m: float | None = Field(default=None, gt=0.0)
    axis_azimuth_deg: float | None = None
    max_tilt_deg: float | None = Field(default=None, gt=0.0, le=90.0)
    albedo: float | None = Field(default=None, ge=0.0, le=1.0)
    bifaciality: float | None = Field(default=None, ge=0.0, le=1.0)
    structural_shading_loss: float | None = Field(default=None, ge=0.0, lt=1.0)
    faiman_u0: float | None = Field(default=None, gt=0.0)
    faiman_u1: float | None = Field(default=None, ge=0.0)
    dc_capacity_kw: float | None = Field(default=None, gt=0.0)
    inverter_ac_kw: float | None = Field(default=None, gt=0.0)
    inverter_efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    temp_coeff_per_c: float | None = Field(default=None, ge=-0.02, le=0.0)
    system_loss_fraction: float | None = Field(default=None, ge=0.0, lt=1.0)

    # Crop & agronomic parameters
    crop_type: Literal["lettuce", "berries", "potato", "wheat", "maize", "custom"] = (
        "lettuce"
    )
    shade_tolerance: str | None = None
    dli_half_sat_mol_m2_day: float | None = Field(default=None, gt=0.0)
    dli_optimal_mol_m2_day: float | None = Field(default=None, gt=0.0)
    dli_photoinhibition_mol_m2_day: float | None = Field(default=None, gt=0.0)
    photoinhibition_penalty_per_mol: float | None = Field(default=None, ge=0.0)
    reference_yield_t_ha: float | None = Field(default=None, gt=0.0)
    crop_price_eur_per_t: float | None = Field(default=None, ge=0.0)
    baseline_irrigation_m3_ha_yr: float | None = Field(default=None, ge=0.0)
    water_saving_sensitivity: float | None = Field(default=None, ge=0.0, le=1.0)

    # Site, DIN SPEC 91434, and solver controls
    land_area_ha: float | None = Field(default=None, gt=0.0)
    par_conversion_umol_per_j: float | None = Field(default=None, gt=0.0)
    water_price_eur_per_m3: float | None = Field(default=None, ge=0.0)
    min_crop_yield_ratio: float | None = Field(default=None, gt=0.0, le=1.0)
    max_crop_yield_ratio: float | None = Field(default=None, ge=1.0)
    horizon_fraction: float | None = Field(default=None, gt=0.0)
    din_noncompliance_penalty_eur: float | None = Field(default=None, ge=0.0)
    fixed_tilt_deg: float | None = Field(default=None, ge=-90.0, le=90.0)
    fixed_tilt_azimuth_deg: float | None = None
    reference_pv_gcr: float | None = Field(default=None, gt=0.0, lt=1.0)
    allow_negative_price_curtailment: bool = False
    tilt_step_deg: float | None = Field(default=None, gt=0.0, le=90.0)
    max_coord_sweeps: int | None = Field(default=None, ge=1, le=50)
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_agrivoltaics_physics(self) -> AgrivoltaicsRequest:
        n_steps = len(self.epex_price_eur_per_mwh)

        has_elev = self.solar_elevation_deg is not None
        has_az = self.solar_azimuth_deg is not None
        if has_elev != has_az:
            raise ValueError(
                "solar_elevation_deg and solar_azimuth_deg must be provided together"
            )
        if has_elev and has_az:
            assert (
                self.solar_elevation_deg is not None
                and self.solar_azimuth_deg is not None
            )
            if (
                len(self.solar_elevation_deg) != n_steps
                or len(self.solar_azimuth_deg) != n_steps
            ):
                raise ValueError(
                    "solar_elevation_deg and solar_azimuth_deg lengths must match epex_price_eur_per_mwh"
                )
        elif self.latitude_deg is None and self.environment_id is None:
            raise ValueError(
                "Provide either (solar_elevation_deg, solar_azimuth_deg), latitude_deg, or environment_id"
            )

        has_dni = self.dni_w_m2 is not None
        has_dhi = self.dhi_w_m2 is not None
        if has_dni != has_dhi:
            raise ValueError("dni_w_m2 and dhi_w_m2 must be provided together")
        if has_dni and has_dhi:
            assert self.dni_w_m2 is not None and self.dhi_w_m2 is not None
            if len(self.dni_w_m2) != n_steps or len(self.dhi_w_m2) != n_steps:
                raise ValueError(
                    "dni_w_m2 and dhi_w_m2 lengths must match epex_price_eur_per_mwh"
                )
            _ensure_finite_non_negative_seq(self.dni_w_m2, "dni_w_m2")
            _ensure_finite_non_negative_seq(self.dhi_w_m2, "dhi_w_m2")
        elif self.ghi_w_m2 is not None:
            if len(self.ghi_w_m2) != n_steps:
                raise ValueError("ghi_w_m2 length must match epex_price_eur_per_mwh")
            _ensure_finite_non_negative_seq(self.ghi_w_m2, "ghi_w_m2")
        else:
            raise ValueError("Provide either (dni_w_m2, dhi_w_m2) or ghi_w_m2")

        width = (
            self.collector_width_m
            if self.collector_width_m is not None
            else _DEFAULT_COLLECTOR_WIDTH_M
        )
        if self.row_pitch_m is not None and self.gcr is not None:
            implied_gcr = width / self.row_pitch_m
            if abs(implied_gcr - self.gcr) > 1e-6:
                raise ValueError(
                    f"gcr ({self.gcr}) conflicts with collector_width_m / row_pitch_m ({implied_gcr:.6f})"
                )
        elif self.row_pitch_m is not None and self.row_pitch_m <= width:
            raise ValueError(
                f"row_pitch_m ({self.row_pitch_m}) must be > collector_width_m ({width})"
            )

        max_tilt = (
            self.max_tilt_deg
            if self.max_tilt_deg is not None
            else _DEFAULT_MAX_TILT_DEG
        )
        if self.hub_height_m is not None:
            min_clearance = 0.5 * width * math.sin(math.radians(max_tilt))
            if self.hub_height_m <= min_clearance:
                raise ValueError(
                    f"hub_height_m ({self.hub_height_m}) must exceed ground clearance "
                    f"0.5 * collector_width_m * sin(max_tilt_deg) ({min_clearance:.4f} m)"
                )

        if self.fixed_tilt_deg is not None:
            if self.fixed_tilt_azimuth_deg is not None and self.fixed_tilt_deg < 0.0:
                raise ValueError(
                    "fixed_tilt_deg must be >= 0 when fixed_tilt_azimuth_deg is specified"
                )
            if (
                self.fixed_tilt_azimuth_deg is None
                and abs(self.fixed_tilt_deg) > max_tilt + 1e-9
            ):
                raise ValueError(
                    f"fixed_tilt_deg ({self.fixed_tilt_deg}) must lie within [-{max_tilt}, +{max_tilt}]"
                )

        return self


class AgrivoltaicsResponse(BaseModel):
    """Response schema for agrivoltaic dual-harvest co-optimization."""

    model_config = ConfigDict(extra="forbid")

    horizon: dict[str, Any]
    reference: dict[str, Any]
    strategies: dict[str, Any]
    comparison: dict[str, Any]
    hydrated_from_environment: HydratedEnvironmentInfo | None = None


# ---------------------------------------------------------------------------
# 2. BIPV Smart Glazing
# ---------------------------------------------------------------------------


class ElectrochromicStateSpec(BaseModel):
    """Optical and thermal state for an electrochromic glazing tint level."""

    model_config = STRICT_SCHEMA_CONFIG

    name: str = Field(min_length=1, max_length=64)
    shgc: float = Field(ge=0.0, le=1.0)
    t_vis: float = Field(ge=0.0, le=1.0)
    u_value_w_m2k: float = Field(gt=0.0, le=15.0)


class AdditionalBipvFacadeSpec(BaseModel):
    """Optional secondary BIPV facade orientation specification."""

    model_config = STRICT_SCHEMA_CONFIG

    facade_azimuth_deg: float = Field(default=180.0, ge=0.0, le=360.0)
    facade_tilt_deg: float = Field(default=90.0, ge=0.0, le=90.0)
    ground_albedo: float | None = Field(default=None, ge=0.0, le=1.0)
    iam_model: Literal["martin_ruiz", "ashrae"] | None = None
    iam_ar: float | None = Field(default=None, gt=0.0, le=1.0)
    iam_b0: float | None = Field(default=None, ge=0.0, lt=1.0)
    horizon_elevation_deg: float | None = Field(default=None, ge=0.0, le=90.0)
    overhang_depth_m: float | None = Field(default=None, ge=0.0)
    overhang_gap_m: float | None = Field(default=None, ge=0.0)
    facade_height_m: float | None = Field(default=None, gt=0.0)
    bipv_area_m2: float | None = Field(default=None, ge=0.0)
    bipv_efficiency_stc: float | None = Field(default=None, gt=0.0, le=1.0)
    bipv_rated_kwp: float | None = Field(default=None, ge=0.0)
    bipv_temp_coeff_per_c: float | None = Field(default=None, ge=-0.02, le=0.0)
    bipv_thermal_model: Literal["faiman", "inoct"] | None = None
    faiman_u0: float | None = Field(default=None, gt=0.0)
    faiman_u1: float | None = Field(default=None, ge=0.0)
    bipv_inoct_c: float | None = Field(default=None, gt=20.0, le=100.0)
    soiling_loss_fraction: float | None = Field(default=None, ge=0.0, lt=1.0)
    inverter_efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    inverter_ac_limit_kw: float | None = Field(default=None, gt=0.0)
    external_shading_factor: float | list[float] | None = None


class BipvSmartGlazingRequest(BaseModel):
    """Request schema for BIPV facade + electrochromic smart-glazing co-simulation."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)

    # Required meteorological & solar geometry series (zenith = 90 - elevation!)
    dni_w_m2: list[float] = Field(min_length=4, max_length=720)
    dhi_w_m2: list[float] = Field(min_length=4, max_length=720)
    solar_zenith_deg: list[float] = Field(min_length=4, max_length=720)
    solar_azimuth_deg: list[float] = Field(min_length=4, max_length=720)
    outdoor_temp_c: list[float] = Field(min_length=4, max_length=720)
    import_price_eur_per_kwh: float | list[float]

    # Optional weather / tariff / load inputs
    ghi_w_m2: list[float] | None = None
    dni_extra_w_m2: float | list[float] | None = None
    wind_speed_m_s: float | list[float] | None = None
    dt_hours: float | list[float] = 1.0
    export_price_eur_per_kwh: float | list[float] | None = None
    occupancy: float | list[float] | None = None
    internal_heat_gain_kw: float | list[float] | None = None
    base_electric_load_kw: float | list[float] | None = None
    t_min_c: float | list[float] | None = None
    t_max_c: float | list[float] | None = None
    cop_cool: float | list[float] | None = None
    cop_heat: float | list[float] | None = None
    grid_carbon_intensity_kg_per_kwh: float | list[float] | None = None
    external_shading_factor: float | list[float] | None = None

    # Primary facade Perez & BIPV configuration
    facade_azimuth_deg: float | None = Field(default=None, ge=0.0, le=360.0)
    facade_tilt_deg: float | None = Field(default=None, ge=0.0, le=90.0)
    ground_albedo: float | None = Field(default=None, ge=0.0, le=1.0)
    iam_model: Literal["martin_ruiz", "ashrae"] | None = None
    iam_ar: float | None = Field(default=None, gt=0.0, le=1.0)
    iam_b0: float | None = Field(default=None, ge=0.0, lt=1.0)
    horizon_elevation_deg: float | None = Field(default=None, ge=0.0, le=90.0)
    overhang_depth_m: float | None = Field(default=None, ge=0.0)
    overhang_gap_m: float | None = Field(default=None, ge=0.0)
    facade_height_m: float | None = Field(default=None, gt=0.0)
    bipv_area_m2: float | None = Field(default=None, ge=0.0)
    bipv_efficiency_stc: float | None = Field(default=None, gt=0.0, le=1.0)
    bipv_rated_kwp: float | None = Field(default=None, ge=0.0)
    bipv_temp_coeff_per_c: float | None = Field(default=None, ge=-0.02, le=0.0)
    bipv_thermal_model: Literal["faiman", "inoct"] | None = None
    faiman_u0: float | None = Field(default=None, gt=0.0)
    faiman_u1: float | None = Field(default=None, ge=0.0)
    bipv_inoct_c: float | None = Field(default=None, gt=20.0, le=100.0)
    soiling_loss_fraction: float | None = Field(default=None, ge=0.0, lt=1.0)
    inverter_efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    inverter_ac_limit_kw: float | None = Field(default=None, gt=0.0)
    additional_bipv_facades: list[AdditionalBipvFacadeSpec] | None = None

    # Electrochromic glazing & daylight/glare controls
    ec_states: list[ElectrochromicStateSpec] | None = Field(default=None, min_length=1)
    window_area_m2: float | None = Field(default=None, ge=0.0)
    window_frame_fraction: float | None = Field(default=None, ge=0.0, le=0.5)
    luminous_efficacy_lm_per_w: float | None = Field(default=None, gt=0.0)
    daylight_transfer_factor: float | None = Field(default=None, gt=0.0, le=1.0)
    target_illuminance_lux: float | None = Field(default=None, gt=0.0)
    glare_illuminance_threshold_lux: float | None = Field(default=None, gt=0.0)
    eye_illuminance_factor: float | None = Field(default=None, gt=0.0, le=1.0)
    floor_area_m2: float | None = Field(default=None, gt=0.0)
    lighting_power_density_w_m2: float | None = Field(default=None, ge=0.0)
    lighting_min_power_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    lighting_heat_gain_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    enforce_glare_limit: bool = False
    glare_penalty_eur_per_klux_h: float = Field(default=0.0, ge=0.0)
    glazing_control_mode: Literal["continuous", "discrete"] = "continuous"

    # Zone thermal mass & HVAC parameters
    c_thermal_kwh_per_k: float | None = Field(default=None, gt=0.0)
    ua_opaque_kw_per_k: float | None = Field(default=None, ge=0.0)
    t_init_c: float | None = Field(default=None, ge=-60.0, le=70.0)
    q_cool_max_kw: float | None = Field(default=None, ge=0.0)
    q_heat_max_kw: float | None = Field(default=None, ge=0.0)
    baseline_heat_setpoint_c: float | None = Field(default=None, ge=-60.0, le=70.0)
    baseline_cool_setpoint_c: float | None = Field(default=None, ge=-60.0, le=70.0)
    terminal_mode: Literal["free", "fixed", "bounds"] = "free"
    allow_bipv_curtailment: bool = True
    export_carbon_credit_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_bipv_physics(self) -> BipvSmartGlazingRequest:
        n_steps = len(self.dni_w_m2)
        for field_name, seq in (
            ("dhi_w_m2", self.dhi_w_m2),
            ("solar_zenith_deg", self.solar_zenith_deg),
            ("solar_azimuth_deg", self.solar_azimuth_deg),
            ("outdoor_temp_c", self.outdoor_temp_c),
        ):
            if len(seq) != n_steps:
                raise ValueError(
                    f"{field_name} length ({len(seq)}) must match dni_w_m2 ({n_steps})"
                )

        _ensure_finite_non_negative_seq(self.dni_w_m2, "dni_w_m2")
        _ensure_finite_non_negative_seq(self.dhi_w_m2, "dhi_w_m2")
        for idx, z in enumerate(self.solar_zenith_deg):
            if z < 0.0 or z > 180.0:
                raise ValueError(f"solar_zenith_deg[{idx}] ({z}) must be in [0, 180]")
        for idx, az in enumerate(self.solar_azimuth_deg):
            if az < 0.0 or az > 360.0:
                raise ValueError(f"solar_azimuth_deg[{idx}] ({az}) must be in [0, 360]")
        for idx, tc in enumerate(self.outdoor_temp_c):
            if tc < -60.0 or tc > 70.0:
                raise ValueError(f"outdoor_temp_c[{idx}] ({tc}) must be in [-60, 70]")

        imp = _expand_scalar_or_seq(
            self.import_price_eur_per_kwh, n_steps, "import_price_eur_per_kwh"
        )
        if self.export_price_eur_per_kwh is not None:
            exp = _expand_scalar_or_seq(
                self.export_price_eur_per_kwh, n_steps, "export_price_eur_per_kwh"
            )
            for t in range(n_steps):
                if exp[t] > imp[t] + 1e-12:
                    raise ValueError(
                        f"export_price_eur_per_kwh[{t}] ({exp[t]}) must be <= "
                        f"import_price_eur_per_kwh[{t}] ({imp[t]})"
                    )

        if (
            self.baseline_heat_setpoint_c is not None
            and self.baseline_cool_setpoint_c is not None
            and self.baseline_heat_setpoint_c > self.baseline_cool_setpoint_c
        ):
            raise ValueError(
                "baseline_heat_setpoint_c must be <= baseline_cool_setpoint_c"
            )

        return self


class BipvSmartGlazingResponse(BaseModel):
    """Response schema for BIPV facade + electrochromic smart-glazing co-simulation."""

    model_config = ConfigDict(extra="forbid")

    n_steps: int
    total_hours: float
    occupied_hours: float
    glazing_control_mode: str
    terminal_mode: str
    bipv: dict[str, Any]
    baseline: dict[str, Any]
    optimized: dict[str, Any]
    kpis: dict[str, Any]
    diagnostics: dict[str, Any]
    timeseries: dict[str, Any] | None = None
    hydrated_from_environment: HydratedEnvironmentInfo | None = None


# ---------------------------------------------------------------------------
# 3. SWRO Desalination Demand Response
# ---------------------------------------------------------------------------


class SwroSecBandSpec(BaseModel):
    """Convex piecewise-linear SEC operating band for SWRO trains."""

    model_config = STRICT_SCHEMA_CONFIG

    capacity_m3_per_h: float = Field(gt=0.0)
    marginal_sec_kwh_per_m3: float = Field(gt=0.0)
    wear_cost_eur_per_m3: float = Field(default=0.0, ge=0.0)


class SwroMembranePhysicsSpec(BaseModel):
    """SWRO osmotic thermodynamics, PX-ERD, and brine outfall compliance inputs."""

    model_config = STRICT_SCHEMA_CONFIG

    feed_salinity_g_per_l: float = Field(default=35.0, ge=1.0, le=60.0)
    feed_temperature_c: float = Field(default=25.0, ge=1.0, le=45.0)
    recovery_ratio: float = Field(default=0.45, gt=0.20, lt=0.65)
    nominal_permeate_flow_m3_per_h: float = Field(default=500.0, gt=0.0)
    load_fraction: float | None = Field(default=None, gt=0.0, le=1.5)
    net_driving_pressure_nom_bar: float | None = Field(default=None, ge=1.0, le=30.0)
    fouling_resistance_factor: float | None = Field(default=None, ge=0.0, le=2.0)
    feed_spacer_dp_nom_bar: float | None = Field(default=None, ge=0.0, le=10.0)
    concentration_polarization_factor: float | None = Field(
        default=None, ge=1.0, le=1.5
    )
    intake_supply_pressure_bar: float | None = Field(default=None, ge=0.0, le=10.0)
    hp_pump_efficiency: float | None = Field(default=None, gt=0.30, le=0.99)
    booster_pump_efficiency: float | None = Field(default=None, gt=0.30, le=0.99)
    erd_efficiency: float = Field(default=0.96, ge=0.80, le=0.98)
    pretreatment_aux_sec_kwh_per_m3: float | None = Field(default=None, ge=0.0, le=5.0)
    salt_rejection: float | None = Field(default=None, ge=0.95, le=1.0)
    osmotic_van_t_hoff_factor: float | None = Field(default=None, ge=0.5, le=3.0)
    molar_mass_g_per_mol: float | None = Field(default=None, ge=20.0, le=120.0)
    max_brine_salinity_g_per_l: float | None = Field(default=None, gt=0.0)
    max_brine_enrichment_factor: float | None = Field(default=None, gt=1.0)
    n_sec_bands: int = Field(default=3, ge=1, le=10)
    max_load_fraction: float | None = Field(default=None, gt=0.0, le=1.5)


class SwroDesalinationRequest(BaseModel):
    """Request schema for SWRO desalination demand response & LCOW optimization."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)

    # Required time-series & storage capacity
    water_demand_m3: list[float] = Field(min_length=4, max_length=720)
    electricity_price_eur_per_kwh: list[float] = Field(min_length=4, max_length=720)
    tank_capacity_m3: float = Field(gt=0.0)

    # Optional renewable coupling & time-step configuration
    pv_generation_kw: list[float] | None = None
    dt_hours: float | list[float] = 1.0
    grid_emission_factor_kg_co2_per_kwh: float | list[float] | None = None

    # SEC specification (explicit bands, membrane_physics, or flat fallback)
    sec_bands: list[SwroSecBandSpec] | None = Field(default=None, min_length=1)
    membrane_physics: SwroMembranePhysicsSpec | None = None
    max_permeate_flow_m3_per_h: float | None = Field(default=None, gt=0.0)
    sec_kwh_per_m3: float | None = Field(default=None, gt=0.0)

    # Plant operational constraints & potable storage parameters
    min_train_flow_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    chemical_membrane_vom_eur_per_m3: float | None = Field(default=None, ge=0.0)
    grid_import_cap_kw: float | None = Field(default=None, ge=0.0)
    fire_reserve_m3: float | None = Field(default=None, ge=0.0)
    initial_tank_volume_m3: float | None = Field(default=None, ge=0.0)
    terminal_volume_min_m3: float | None = Field(default=None, ge=0.0)
    terminal_volume_max_m3: float | None = Field(default=None, ge=0.0)
    retention_per_hour: float | None = Field(default=None, ge=0.0, le=1.0)
    evaporation_loss_per_hour: float | None = Field(default=None, ge=0.0, le=1.0)
    tank_inflow_efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    tank_outflow_efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    unserved_water_penalty_eur_per_m3: float | None = Field(default=None, gt=0.0)

    # LCOW financial parameters
    plant_capex_eur: float | None = Field(default=None, ge=0.0)
    tank_capex_eur: float | None = Field(default=None, ge=0.0)
    fixed_om_eur_per_year: float | None = Field(default=None, ge=0.0)
    discount_rate: float | None = Field(default=None, ge=0.0, le=0.50)
    project_lifetime_years: int | None = Field(default=None, ge=1, le=60)

    @model_validator(mode="after")
    def _validate_swro_physics(self) -> SwroDesalinationRequest:
        n_steps = len(self.water_demand_m3)
        _ensure_finite_non_negative_seq(self.water_demand_m3, "water_demand_m3")
        if len(self.electricity_price_eur_per_kwh) != n_steps:
            raise ValueError(
                f"electricity_price_eur_per_kwh length ({len(self.electricity_price_eur_per_kwh)}) "
                f"must match water_demand_m3 ({n_steps})"
            )
        if self.pv_generation_kw is not None:
            if len(self.pv_generation_kw) != n_steps:
                raise ValueError(
                    f"pv_generation_kw length ({len(self.pv_generation_kw)}) "
                    f"must match water_demand_m3 ({n_steps})"
                )
            _ensure_finite_non_negative_seq(self.pv_generation_kw, "pv_generation_kw")

        if (
            self.retention_per_hour is not None
            and self.evaporation_loss_per_hour is not None
        ):
            raise ValueError(
                "Specify at most one of 'evaporation_loss_per_hour' or 'retention_per_hour'"
            )

        fire_reserve = self.fire_reserve_m3 if self.fire_reserve_m3 is not None else 0.0
        if fire_reserve > self.tank_capacity_m3:
            raise ValueError(
                f"fire_reserve_m3 ({fire_reserve}) must be <= tank_capacity_m3 ({self.tank_capacity_m3})"
            )

        init_vol = (
            self.initial_tank_volume_m3
            if self.initial_tank_volume_m3 is not None
            else fire_reserve + 0.5 * (self.tank_capacity_m3 - fire_reserve)
        )
        if init_vol < fire_reserve or init_vol > self.tank_capacity_m3:
            raise ValueError(
                f"initial_tank_volume_m3 ({init_vol}) must be in [{fire_reserve}, {self.tank_capacity_m3}]"
            )

        term_min = (
            self.terminal_volume_min_m3
            if self.terminal_volume_min_m3 is not None
            else init_vol
        )
        if term_min < fire_reserve or term_min > self.tank_capacity_m3:
            raise ValueError(
                f"terminal_volume_min_m3 ({term_min}) must be in [{fire_reserve}, {self.tank_capacity_m3}]"
            )

        term_max = (
            self.terminal_volume_max_m3
            if self.terminal_volume_max_m3 is not None
            else self.tank_capacity_m3
        )
        if term_max < term_min or term_max > self.tank_capacity_m3:
            raise ValueError(
                f"terminal_volume_max_m3 ({term_max}) must be in [{term_min}, {self.tank_capacity_m3}]"
            )

        if self.sec_bands is not None:
            for idx in range(1, len(self.sec_bands)):
                prev = self.sec_bands[idx - 1]
                curr = self.sec_bands[idx]
                if curr.marginal_sec_kwh_per_m3 < prev.marginal_sec_kwh_per_m3 - 1e-12:
                    raise ValueError(
                        f"sec_bands[{idx}].marginal_sec_kwh_per_m3 must be >= previous band SEC"
                    )
                if curr.wear_cost_eur_per_m3 < prev.wear_cost_eur_per_m3 - 1e-12:
                    raise ValueError(
                        f"sec_bands[{idx}].wear_cost_eur_per_m3 must be >= previous band wear cost"
                    )

        return self


class SwroDesalinationResponse(BaseModel):
    """Response schema for SWRO desalination demand response & LCOW optimization."""

    model_config = ConfigDict(extra="forbid")

    dispatch: dict[str, Any]
    baseline: dict[str, Any]
    economics: dict[str, Any]
    membrane_physics: dict[str, Any] | None = None
    hydrated_from_environment: HydratedEnvironmentInfo | None = None
