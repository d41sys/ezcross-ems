"""Pydantic v2 request and response schemas for Asset Diagnostics endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_STRICT_DIAGNOSTICS_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

SecondLifePreset = Literal["bengtsfors_3500kwh", "mixed_ev_fleet_800kwh"]
BessThermalPreset = Literal[
    "summer_peak_lfp", "hot_continental_nmc", "nordic_winter_lfp"
]
BessChemistry = Literal["lfp", "nmc_622", "nmc_811", "lto"]
BessTmsArchitecture = Literal["liquid_cooled", "air_cooled"]
BessHeatingMode = Literal["ptc", "heat_pump"]
PvDiagnosticPreset = Literal[
    "healthy_clear_sky", "soiling_drift", "inverter_clipping", "string_outage"
]


def _reject_bool_value(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


def _reject_bool_in_sequence(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    if isinstance(value, list):
        for item in value:
            if isinstance(item, bool):
                raise ValueError("Boolean value is not allowed inside numeric series")
    return value


class EnvironmentHydrationInfo(BaseModel):
    """Metadata describing real database environment fields applied to a diagnostic run."""

    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    environment_name: str
    country: str
    hydrated_fields: list[str] = Field(default_factory=list)


class SecondLifeModuleInput(BaseModel):
    """Single retired EV battery module entering rack binning."""

    model_config = _STRICT_DIAGNOSTICS_CONFIG

    module_id: str | None = Field(default=None, min_length=1, max_length=64)
    nominal_capacity_kwh: float = Field(..., gt=0.0, le=5000.0)
    soh: float = Field(..., gt=0.0, le=1.0)
    internal_resistance_ohm: float = Field(..., gt=0.0, le=5.0)
    nominal_voltage_v: float = Field(..., gt=0.0, le=2000.0)
    cycle_count: float | None = Field(default=None, ge=0.0, le=50000.0)
    chemistry: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator(
        "nominal_capacity_kwh",
        "soh",
        "internal_resistance_ohm",
        "nominal_voltage_v",
        "cycle_count",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool_value(value)


class SecondLifeRacksRequest(BaseModel):
    """Request payload for second-life BESS rack binning, KKT sharing, and economics."""

    model_config = _STRICT_DIAGNOSTICS_CONFIG

    preset: SecondLifePreset | None = None
    environment_id: int | None = Field(default=None, ge=1)
    modules: list[SecondLifeModuleInput] | None = Field(
        default=None, min_length=2, max_length=200
    )
    modules_per_string: int = Field(default=4, ge=1, le=50)
    min_soh_threshold: float = Field(default=0.60, gt=0.0, lt=1.0)
    max_resistance_ohm: float | None = Field(default=None, gt=0.0, le=5.0)
    reference_crate: float = Field(default=0.5, gt=0.0, le=5.0)
    prices_eur_per_mwh: list[float] | None = Field(
        default=None, min_length=4, max_length=720
    )
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.90, ge=0.0, le=1.0)
    initial_soc: float | None = Field(default=None, ge=0.0, le=1.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    capex_eur_per_kwh: float | None = Field(default=None, ge=0.0, le=5000.0)
    discount_rate: float | None = Field(default=None, ge=0.0, le=0.5)
    eol_soh_threshold: float | None = Field(default=None, gt=0.0, lt=1.0)

    @field_validator(
        "environment_id",
        "modules_per_string",
        "min_soh_threshold",
        "max_resistance_ohm",
        "reference_crate",
        "dt_hours",
        "soc_min",
        "soc_max",
        "initial_soc",
        "charge_efficiency",
        "discharge_efficiency",
        "capex_eur_per_kwh",
        "discount_rate",
        "eol_soh_threshold",
        mode="before",
    )
    @classmethod
    def _no_bool_scalars(cls, value: Any) -> Any:
        return _reject_bool_value(value)

    @field_validator("prices_eur_per_mwh", mode="before")
    @classmethod
    def _no_bool_prices(cls, value: Any) -> Any:
        return _reject_bool_in_sequence(value)

    @model_validator(mode="after")
    def _validate_bounds(self) -> SecondLifeRacksRequest:
        if self.soc_min >= self.soc_max:
            raise ValueError("soc_min must be strictly less than soc_max")
        if self.initial_soc is not None and not (
            self.soc_min <= self.initial_soc <= self.soc_max
        ):
            raise ValueError("initial_soc must lie within [soc_min, soc_max]")
        if self.modules is not None and len(self.modules) < self.modules_per_string:
            raise ValueError(
                "modules count must be at least modules_per_string to assemble one string"
            )
        return self


class SecondLifeRacksResponse(BaseModel):
    """Integrated second-life BESS rack synthesis, dispatch, KKT sharing, and LCOS result."""

    model_config = ConfigDict(allow_inf_nan=False)

    preset_used: str | None = None
    is_sample_data: bool
    environment_hydration: EnvironmentHydrationInfo | None = None
    binning: dict[str, Any]
    dispatch: dict[str, Any]
    rack_sharing: dict[str, Any]
    economics: dict[str, Any]
    summary: dict[str, Any]


class BessThermalRequest(BaseModel):
    """Request payload for coupled electro-thermal BESS TMS simulation and setpoint sweep."""

    model_config = _STRICT_DIAGNOSTICS_CONFIG

    preset: BessThermalPreset | None = None
    environment_id: int | None = Field(default=None, ge=1)
    prices_eur_per_mwh: list[float] | None = Field(
        default=None, min_length=4, max_length=720
    )
    t_ambient_c: float | list[float] | None = None
    bess_power_kw: float | list[float] | None = None
    solar_irradiance_w_m2: float | list[float] | None = None
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    soc_series: list[float] | None = Field(default=None, min_length=4, max_length=720)
    energy_capacity_kwh: float | None = Field(default=None, gt=0.0, le=100000.0)
    p_charge_max_kw: float | None = Field(default=None, ge=0.0, le=50000.0)
    p_discharge_max_kw: float | None = Field(default=None, ge=0.0, le=50000.0)
    chemistry: BessChemistry = "lfp"
    tms_architecture: BessTmsArchitecture = "liquid_cooled"
    heating_mode: BessHeatingMode = "ptc"
    baseline_cool_setpoint_c: float = Field(default=28.0, ge=5.0, le=45.0)
    baseline_heat_setpoint_c: float = Field(default=10.0, ge=-20.0, le=30.0)
    t_min_c: float = Field(default=10.0, ge=-20.0, le=40.0)
    t_max_c: float = Field(default=35.0, ge=15.0, le=55.0)
    include_setpoint_tradeoff: bool = True
    candidate_cool_setpoints_c: list[float] = Field(
        default_factory=lambda: [15.0, 20.0, 25.0, 30.0, 35.0],
        min_length=2,
        max_length=15,
    )
    include_timeseries: bool = True

    @field_validator(
        "environment_id",
        "dt_hours",
        "energy_capacity_kwh",
        "p_charge_max_kw",
        "p_discharge_max_kw",
        "baseline_cool_setpoint_c",
        "baseline_heat_setpoint_c",
        "t_min_c",
        "t_max_c",
        mode="before",
    )
    @classmethod
    def _no_bool_scalars(cls, value: Any) -> Any:
        return _reject_bool_value(value)

    @field_validator(
        "prices_eur_per_mwh",
        "t_ambient_c",
        "bess_power_kw",
        "solar_irradiance_w_m2",
        "soc_series",
        "candidate_cool_setpoints_c",
        mode="before",
    )
    @classmethod
    def _no_bool_series(cls, value: Any) -> Any:
        return _reject_bool_in_sequence(value)

    @model_validator(mode="after")
    def _validate_thermal_inputs(self) -> BessThermalRequest:
        if self.t_min_c >= self.t_max_c:
            raise ValueError("t_min_c must be strictly less than t_max_c")
        if self.baseline_heat_setpoint_c > self.baseline_cool_setpoint_c:
            raise ValueError(
                "baseline_heat_setpoint_c must be <= baseline_cool_setpoint_c"
            )
        for sp in self.candidate_cool_setpoints_c:
            if not (-20.0 <= sp <= 60.0):
                raise ValueError(
                    "candidate_cool_setpoints_c values must be in [-20, 60] degC"
                )

        if self.t_ambient_c is not None:
            temps = (
                self.t_ambient_c
                if isinstance(self.t_ambient_c, list)
                else [self.t_ambient_c]
            )
            if isinstance(self.t_ambient_c, list) and not (4 <= len(temps) <= 720):
                raise ValueError("t_ambient_c list length must be between 4 and 720")
            for temp in temps:
                if not (-60.0 <= temp <= 70.0):
                    raise ValueError("t_ambient_c values must be in [-60, 70] degC")

        if self.solar_irradiance_w_m2 is not None:
            solars = (
                self.solar_irradiance_w_m2
                if isinstance(self.solar_irradiance_w_m2, list)
                else [self.solar_irradiance_w_m2]
            )
            if isinstance(self.solar_irradiance_w_m2, list) and not (
                4 <= len(solars) <= 720
            ):
                raise ValueError(
                    "solar_irradiance_w_m2 list length must be between 4 and 720"
                )
            for irr in solars:
                if irr < 0.0:
                    raise ValueError("solar_irradiance_w_m2 must be >= 0")

        if self.soc_series is not None:
            for soc in self.soc_series:
                if not (0.0 <= soc <= 1.0):
                    raise ValueError("soc_series values must be in [0, 1]")

        if isinstance(self.bess_power_kw, list) and not (
            4 <= len(self.bess_power_kw) <= 720
        ):
            raise ValueError("bess_power_kw list length must be between 4 and 720")

        if self.prices_eur_per_mwh is not None:
            n = len(self.prices_eur_per_mwh)
            for field_name, series in (
                ("t_ambient_c", self.t_ambient_c),
                ("bess_power_kw", self.bess_power_kw),
                ("solar_irradiance_w_m2", self.solar_irradiance_w_m2),
                ("soc_series", self.soc_series),
            ):
                if isinstance(series, list) and len(series) != n:
                    raise ValueError(
                        f"{field_name} length ({len(series)}) must match prices_eur_per_mwh ({n})"
                    )
        return self


class BessThermalResponse(BaseModel):
    """Coupled electro-thermal BESS TMS baseline vs pre-cooling & Pareto response."""

    model_config = ConfigDict(allow_inf_nan=False)

    preset_used: str | None = None
    is_sample_data: bool
    environment_hydration: EnvironmentHydrationInfo | None = None
    inputs_summary: dict[str, Any]
    baseline: dict[str, Any]
    optimized: dict[str, Any]
    comparison: dict[str, float]
    setpoint_tradeoff: dict[str, Any] | None = None
    prices_eur_per_mwh: list[float]
    t_ambient_c: list[float]


class PvIec61724Request(BaseModel):
    """Request payload for Faiman thermal, IEC 61724-1 PR, clipping & fault diagnostics."""

    model_config = _STRICT_DIAGNOSTICS_CONFIG

    preset: PvDiagnosticPreset | None = None
    environment_id: int | None = Field(default=None, ge=1)
    poa_irradiance_w_m2: list[float] | None = Field(
        default=None, min_length=4, max_length=720
    )
    ambient_temp_c: list[float] | None = Field(
        default=None, min_length=4, max_length=720
    )
    wind_speed_m_s: list[float] | None = Field(
        default=None, min_length=4, max_length=720
    )
    p0_kwp: float | None = Field(default=None, gt=0.0, le=500000.0)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    ac_energy_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=720
    )
    ac_power_kw: list[float] | None = Field(default=None, min_length=4, max_length=720)
    measured_ac_power_kw: list[float] | None = Field(
        default=None, min_length=4, max_length=720
    )
    dc_energy_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=720
    )
    dc_power_kw: list[float] | None = Field(default=None, min_length=4, max_length=720)
    inverter_ac_rated_kw: float | None = Field(default=None, gt=0.0, le=500000.0)
    inverter_efficiency: float = Field(default=0.96, gt=0.0, le=1.0)
    nominal_pr: float = Field(default=0.85, gt=0.0, le=1.0)
    u0: float = Field(default=25.0, gt=0.0, le=200.0)
    u1: float = Field(default=6.84, ge=0.0, le=100.0)
    gamma_per_c: float = Field(default=-0.0035, ge=-0.02, le=0.0)

    @field_validator(
        "environment_id",
        "p0_kwp",
        "dt_hours",
        "inverter_ac_rated_kw",
        "inverter_efficiency",
        "nominal_pr",
        "u0",
        "u1",
        "gamma_per_c",
        mode="before",
    )
    @classmethod
    def _no_bool_scalars(cls, value: Any) -> Any:
        return _reject_bool_value(value)

    @field_validator(
        "poa_irradiance_w_m2",
        "ambient_temp_c",
        "wind_speed_m_s",
        "ac_energy_kwh",
        "ac_power_kw",
        "measured_ac_power_kw",
        "dc_energy_kwh",
        "dc_power_kw",
        mode="before",
    )
    @classmethod
    def _no_bool_series(cls, value: Any) -> Any:
        return _reject_bool_in_sequence(value)

    @model_validator(mode="after")
    def _validate_pv_inputs(self) -> PvIec61724Request:
        ac_fields = [
            name
            for name, val in (
                ("ac_energy_kwh", self.ac_energy_kwh),
                ("ac_power_kw", self.ac_power_kw),
                ("measured_ac_power_kw", self.measured_ac_power_kw),
            )
            if val is not None
        ]
        if len(ac_fields) > 1:
            raise ValueError(
                f"Provide at most one AC series, got multiple: {', '.join(ac_fields)}"
            )

        if self.poa_irradiance_w_m2 is not None:
            if any(v < 0.0 for v in self.poa_irradiance_w_m2):
                raise ValueError("poa_irradiance_w_m2 values must be >= 0")
            if len(ac_fields) == 0:
                raise ValueError(
                    "When poa_irradiance_w_m2 is supplied, one of ac_energy_kwh, "
                    "ac_power_kw, or measured_ac_power_kw is required"
                )
            n = len(self.poa_irradiance_w_m2)
            for field_name, series in (
                ("ambient_temp_c", self.ambient_temp_c),
                ("wind_speed_m_s", self.wind_speed_m_s),
                ("ac_energy_kwh", self.ac_energy_kwh),
                ("ac_power_kw", self.ac_power_kw),
                ("measured_ac_power_kw", self.measured_ac_power_kw),
                ("dc_energy_kwh", self.dc_energy_kwh),
                ("dc_power_kw", self.dc_power_kw),
            ):
                if series is not None and len(series) != n:
                    raise ValueError(
                        f"{field_name} length ({len(series)}) must match poa_irradiance_w_m2 ({n})"
                    )
        elif len(ac_fields) > 0:
            raise ValueError(
                "poa_irradiance_w_m2 is required when supplying custom AC series"
            )

        for field_name, non_neg_series in (
            ("wind_speed_m_s", self.wind_speed_m_s),
            ("ac_energy_kwh", self.ac_energy_kwh),
            ("ac_power_kw", self.ac_power_kw),
            ("measured_ac_power_kw", self.measured_ac_power_kw),
            ("dc_energy_kwh", self.dc_energy_kwh),
            ("dc_power_kw", self.dc_power_kw),
        ):
            if non_neg_series is not None and any(v < 0.0 for v in non_neg_series):
                raise ValueError(f"{field_name} values must be >= 0")

        if self.ambient_temp_c is not None and any(
            t <= -273.15 for t in self.ambient_temp_c
        ):
            raise ValueError("ambient_temp_c values must be > -273.15 degC")

        return self


class PvIec61724Response(BaseModel):
    """End-to-end Faiman, IEC 61724-1 PR, clipping, fault diagnosis, and reconciliation."""

    model_config = ConfigDict(allow_inf_nan=False)

    preset_used: str | None = None
    is_sample_data: bool
    environment_hydration: EnvironmentHydrationInfo | None = None
    p0_kwp: float
    inverter_ac_rated_kw: float | None = None
    poa_irradiance_w_m2: list[float]
    measured_ac_power_kw: list[float]
    faiman: dict[str, Any]
    iec61724: dict[str, Any]
    clipping: dict[str, Any] | None = None
    diagnostics: dict[str, Any]
    reconciliation: dict[str, Any]


class SiteValidationIssue(BaseModel):
    """Deterministic commissioning validation issue from site_validation."""

    model_config = ConfigDict(allow_inf_nan=False)

    code: str
    severity: Literal["error", "warning"]
    target_id: str
    message: str


class SiteValidationResponse(BaseModel):
    """Pre-simulation commissioning validation report for a real DB Environment."""

    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    environment_name: str
    country: str
    valid: bool
    error_count: int = Field(ge=0)
    warning_count: int = Field(ge=0)
    asset_count: int = Field(ge=0)
    building_count: int = Field(ge=0)
    grid_export_limit_kw: float | None = None
    issues: list[SiteValidationIssue]
