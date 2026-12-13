"""Pydantic v2 request and response schemas for the System Adequacy Studio.

Covers four physics-based planning & pre-study verification engines:
1. ENTSO-E ERAA Resource Adequacy & Portfolio ELCC Synergy (MW / MWh)
2. Multi-Week Dunkelflaute LDES Dispatch vs 4h BESS Benchmark (MW / MWh / EUR/MWh)
3. IEC 61400 Wind Turbine & Farm Yield with Jensen Wake & Betz Verification (kW / kWh)
4. IEC 62351 / ISO 15118-20 DER Meter Telemetry Integrity & Physics Reconstruction (kW / kWh)
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)


class EnvironmentHydrationMetadata(BaseModel):
    """Provenance metadata describing optional database environment hydration."""

    model_config = ConfigDict(extra="forbid")

    environment_id: int
    environment_name: str
    country: str
    solar_pv_kw: float
    solar_pv_mw: float
    battery_power_kw: float
    battery_power_mw: float
    battery_energy_kwh: float
    battery_energy_mwh: float
    transformer_capacity_kw: float | None = None
    transformer_capacity_mw: float | None = None
    pv_asset_count: int
    battery_asset_count: int
    lec_count: int
    applied_fields: list[str]


# ---------------------------------------------------------------------------
# 1. ENTSO-E ERAA Resource Adequacy & Portfolio ELCC Synergy
# ---------------------------------------------------------------------------


class ThermalUnitInput(BaseModel):
    """Dispatchable thermal or firm generating unit in the base COPT fleet."""

    model_config = STRICT_SCHEMA_CONFIG

    capacity_mw: float = Field(gt=0.0, le=100_000.0)
    forced_outage_rate: float = Field(ge=0.0, lt=1.0)
    name: str | None = Field(default=None, max_length=120)


class AdequacyBessInput(BaseModel):
    """Duration-limited BESS specification for adequacy and ELCC evaluation (MW / MWh)."""

    model_config = STRICT_SCHEMA_CONFIG

    power_mw: float = Field(gt=0.0, le=100_000.0)
    energy_mwh: float | None = Field(default=None, gt=0.0, le=1_000_000.0)
    duration_hours: float | None = Field(default=None, gt=0.0, le=1_000.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    initial_soc_fraction: float = Field(default=0.5, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_energy_duration(self) -> AdequacyBessInput:
        if self.energy_mwh is None and self.duration_hours is None:
            raise ValueError(
                "bess must specify either 'energy_mwh' or 'duration_hours'"
            )
        if self.energy_mwh is not None and self.duration_hours is not None:
            expected = self.power_mw * self.duration_hours
            if abs(self.energy_mwh - expected) > 1e-6 * max(1.0, self.energy_mwh):
                raise ValueError(
                    "bess 'energy_mwh' and 'power_mw * duration_hours' are inconsistent"
                )
        return self


class ElccSynergyRequest(BaseModel):
    """Request for ENTSO-E ERAA adequacy and portfolio ELCC synergy calculation."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    load_mw: list[float] = Field(min_length=4, max_length=720)
    units: list[ThermalUnitInput] = Field(min_length=1, max_length=64)
    pv_profile_mw: list[float] | None = None
    pv_nameplate_mw: float | None = Field(default=None, gt=0.0, le=100_000.0)
    wind_profile_mw: list[float] | None = None
    wind_nameplate_mw: float | None = Field(default=None, gt=0.0, le=100_000.0)
    bess: AdequacyBessInput | None = None
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    metric: Literal["lole", "eens"] = "lole"
    dispatch_mode: Literal["optimal", "greedy"] = "optimal"
    country_code: Literal["NL", "BE", "FR", "DE", "SE", "CUSTOM"] | None = None
    reliability_standard_lole_hours: float | None = Field(default=None, ge=0.0)
    target_lole_hours: float | None = Field(default=None, gt=0.0, le=720.0)
    voll_eur_per_mwh: float = Field(default=10_000.0, ge=0.0, le=1_000_000.0)

    @model_validator(mode="after")
    def _validate_profiles_and_portfolio(self) -> ElccSynergyRequest:
        horizon = len(self.load_mw)
        if any(v < 0.0 for v in self.load_mw):
            raise ValueError("load_mw values must be non-negative")
        if self.pv_profile_mw is not None:
            if len(self.pv_profile_mw) != horizon:
                raise ValueError("pv_profile_mw length must match load_mw")
            if any(v < 0.0 for v in self.pv_profile_mw):
                raise ValueError("pv_profile_mw values must be non-negative")
        if self.wind_profile_mw is not None:
            if len(self.wind_profile_mw) != horizon:
                raise ValueError("wind_profile_mw length must match load_mw")
            if any(v < 0.0 for v in self.wind_profile_mw):
                raise ValueError("wind_profile_mw values must be non-negative")
        if (
            self.country_code == "CUSTOM"
            and self.reliability_standard_lole_hours is None
        ):
            raise ValueError(
                "reliability_standard_lole_hours is required when country_code='CUSTOM'"
            )
        if self.environment_id is None:
            component_count = (
                int(self.pv_profile_mw is not None)
                + int(self.wind_profile_mw is not None)
                + int(self.bess is not None)
            )
            if component_count < 2:
                raise ValueError(
                    "Portfolio synergy requires at least two of 'pv_profile_mw', "
                    "'wind_profile_mw', and 'bess'"
                )
        return self


class ElccSynergyResponse(BaseModel):
    """Combined portfolio ELCC synergy and baseline-vs-portfolio ERAA adequacy KPIs."""

    metric: str
    standalone_elcc_mw: dict[str, float]
    standalone_elcc_pct: dict[str, float]
    standalone_nameplate_mw: dict[str, float]
    sum_standalone_elcc_mw: float
    portfolio_elcc_mw: float
    portfolio_nameplate_mw: float
    portfolio_elcc_pct: float
    synergy_bonus_mw: float
    synergy_bonus_pct_of_standalone: float
    synergy_bonus_pct_of_nameplate: float
    baseline_adequacy: dict[str, Any]
    portfolio_adequacy: dict[str, Any]
    lole_reduction_hours: float
    eens_reduction_mwh: float
    voll_risk_cost_savings_eur: float
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None


# ---------------------------------------------------------------------------
# 2. Multi-Week Dunkelflaute LDES Dispatch vs 4h BESS Benchmark
# ---------------------------------------------------------------------------


class LdesDunkelflauteRequest(BaseModel):
    """Request for exact O(T log T) multi-week LDES arbitrage & Dunkelflaute dispatch."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    technology: Literal["phs", "acaes", "flow", "gravity"] = "phs"
    prices_eur_per_mwh: list[float] = Field(min_length=4, max_length=720)
    net_load_mw: list[float] | None = None
    grid_import_limit_mw: float | None = Field(default=None, ge=0.0)
    voll_eur_per_mwh: float = Field(default=3_000.0, gt=0.0, le=1_000_000.0)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    p_charge_max_mw: float = Field(gt=0.0, le=100_000.0)
    p_discharge_max_mw: float = Field(gt=0.0, le=100_000.0)
    initial_soc_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    min_soc_fraction: float = Field(default=0.0, ge=0.0, lt=1.0)
    max_soc_fraction: float = Field(default=1.0, gt=0.0, le=1.0)
    enforce_terminal_soc: bool = True
    compare_4h_bess: bool = True
    include_timeseries: bool = True

    # PHS archetype physics
    volume_max_m3: float | None = Field(default=None, gt=0.0)
    head_min_m: float | None = Field(default=None, gt=0.0)
    head_max_m: float | None = Field(default=None, gt=0.0)
    eta_pump: float | None = Field(default=None, gt=0.0, le=1.0)
    eta_turbine: float | None = Field(default=None, gt=0.0, le=1.0)
    inflow_m3_per_h: float | None = Field(default=None, ge=0.0)

    # A-CAES archetype physics
    cavern_volume_m3: float | None = Field(default=None, gt=0.0)
    p_min_bar: float | None = Field(default=None, gt=0.0)
    p_max_bar: float | None = Field(default=None, gt=0.0)
    p_ambient_bar: float | None = Field(default=None, gt=0.0)
    eta_compressor: float | None = Field(default=None, gt=0.0, le=1.0)
    eta_expander: float | None = Field(default=None, gt=0.0, le=1.0)
    eta_tes: float | None = Field(default=None, gt=0.0, le=1.0)

    # Flow / Gravity decoupled storage physics
    energy_capacity_mwh: float | None = Field(default=None, gt=0.0)
    duration_h: float | None = Field(default=None, gt=0.0)
    eta_charge: float | None = Field(default=None, gt=0.0, le=1.0)
    eta_discharge: float | None = Field(default=None, gt=0.0, le=1.0)

    # Shared optional loss & O&M overrides
    self_discharge_rate_per_h: float | None = Field(default=None, ge=0.0, lt=1.0)
    vom_eur_per_kwh: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _validate_tech_and_coupling(self) -> LdesDunkelflauteRequest:
        n_steps = len(self.prices_eur_per_mwh)
        if self.max_soc_fraction <= self.min_soc_fraction:
            raise ValueError("max_soc_fraction must be > min_soc_fraction")
        if (
            self.initial_soc_fraction < self.min_soc_fraction
            or self.initial_soc_fraction > self.max_soc_fraction
        ):
            raise ValueError(
                "initial_soc_fraction must lie within [min_soc_fraction, max_soc_fraction]"
            )
        if self.net_load_mw is not None and len(self.net_load_mw) != n_steps:
            raise ValueError("net_load_mw length must match prices_eur_per_mwh")
        if self.grid_import_limit_mw is not None:
            if self.net_load_mw is None:
                raise ValueError(
                    "grid_import_limit_mw requires net_load_mw to be provided"
                )
            max_price = max(self.prices_eur_per_mwh)
            if self.voll_eur_per_mwh < max_price:
                raise ValueError(
                    f"voll_eur_per_mwh ({self.voll_eur_per_mwh}) must be >= "
                    f"max(prices_eur_per_mwh) ({max_price})"
                )

        if self.technology == "phs":
            if self.volume_max_m3 is None or self.head_min_m is None:
                raise ValueError(
                    "PHS technology requires 'volume_max_m3' and 'head_min_m'"
                )
            if self.head_max_m is not None and self.head_max_m < self.head_min_m:
                raise ValueError("head_max_m must be >= head_min_m")
        elif self.technology == "acaes":
            if (
                self.cavern_volume_m3 is None
                or self.p_min_bar is None
                or self.p_max_bar is None
            ):
                raise ValueError(
                    "A-CAES technology requires 'cavern_volume_m3', 'p_min_bar', and 'p_max_bar'"
                )
            p_amb = self.p_ambient_bar if self.p_ambient_bar is not None else 1.01325
            if self.p_min_bar < p_amb:
                raise ValueError(f"p_min_bar ({self.p_min_bar}) must be >= {p_amb}")
            if self.p_max_bar <= self.p_min_bar:
                raise ValueError("p_max_bar must be > p_min_bar")
        else:
            if self.energy_capacity_mwh is None and self.duration_h is None:
                raise ValueError(
                    "Flow/gravity LDES requires either 'energy_capacity_mwh' or 'duration_h'"
                )
            if self.energy_capacity_mwh is not None and self.duration_h is not None:
                expected = self.p_discharge_max_mw * self.duration_h
                if abs(self.energy_capacity_mwh - expected) > 1e-6 * max(1.0, expected):
                    raise ValueError(
                        "energy_capacity_mwh and p_discharge_max_mw * duration_h are inconsistent"
                    )
        return self


class LdesDunkelflauteResponse(BaseModel):
    """Multi-week LDES dispatch KPIs, 4h BESS benchmark, LCOS, and timeseries."""

    technology: str
    physics: dict[str, Any]
    horizon_steps: int
    dt_hours: float
    horizon_hours: float
    enforce_terminal_soc: bool
    initial_soc_mwh: float
    terminal_soc_mwh: float
    min_soc_mwh: float
    max_soc_mwh: float
    charged_mwh: float
    discharged_mwh: float
    self_discharge_loss_mwh: float
    inflow_mwh: float
    inflow_kept_mwh: float
    spill_mwh: float
    realized_rte: float | None
    equivalent_full_cycles: float
    no_storage_cost_eur: float
    no_storage_unserved_mwh: float
    ldes_dispatch_cost_eur: float
    ldes_energy_cost_eur: float
    ldes_unserved_cost_eur: float
    ldes_vom_cost_eur: float
    ldes_standby_cost_eur: float
    ldes_total_cost_eur: float
    ldes_arbitrage_revenue_eur: float
    ldes_unserved_mwh: float
    dunkelflaute_unserved_mwh_avoided: float
    cost_savings_vs_no_storage_eur: float
    cost_savings_vs_4h_bess_eur: float | None
    unserved_reduction_vs_4h_bess_mwh: float | None
    bess_4h_benchmark: dict[str, Any] | None
    lcos_eur_per_mwh: float | None
    lcos_ex_charging_eur_per_mwh: float | None
    annualized_discharged_mwh: float
    max_step_energy_balance_error_mwh: float
    global_energy_balance_error_mwh: float
    max_head_volume_energy_error_mwh: float | None
    max_cavern_exergy_error_mwh: float | None
    timeseries: dict[str, list[float]] | None
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None


# ---------------------------------------------------------------------------
# 3. IEC 61400 Wind Turbine & Farm Yield
# ---------------------------------------------------------------------------


class WindShearInput(BaseModel):
    """Vertical wind shear extrapolation configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    method: Literal["power_law", "log_law"] = "power_law"
    reference_height_m: float = Field(gt=0.0, le=500.0)
    hub_height_m: float = Field(gt=0.0, le=500.0)
    shear_exponent: float | None = Field(default=None, ge=0.0, le=1.5)
    roughness_length_m: float | None = Field(default=None, gt=0.0, le=20.0)

    @model_validator(mode="after")
    def _validate_log_law_bounds(self) -> WindShearInput:
        if self.method == "log_law":
            z0 = (
                self.roughness_length_m if self.roughness_length_m is not None else 0.03
            )
            if self.reference_height_m <= z0 or self.hub_height_m <= z0:
                raise ValueError(
                    "reference_height_m and hub_height_m must be > roughness_length_m"
                )
        return self


class WindAirDensityInput(BaseModel):
    """IEC 61400-12-1 air-density normalization configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    regulation_type: Literal["pitch_regulated", "stall_regulated"] = "pitch_regulated"
    temperature_c: float | None = Field(default=None, gt=-273.15, le=80.0)
    altitude_m: float | None = Field(default=None, ge=-500.0, le=6_000.0)
    pressure_pa: float | None = Field(default=None, gt=0.0, le=200_000.0)
    air_density_kg_m3: float | None = Field(default=None, gt=0.0, le=3.0)
    reference_density_kg_m3: float = Field(default=1.225, gt=0.0, le=3.0)

    @model_validator(mode="after")
    def _validate_thermodynamic_exclusivity(self) -> WindAirDensityInput:
        has_state = any(
            v is not None
            for v in (self.temperature_c, self.altitude_m, self.pressure_pa)
        )
        if self.air_density_kg_m3 is not None and has_state:
            raise ValueError(
                "Provide either 'air_density_kg_m3' or thermodynamic state fields, not both"
            )
        if self.pressure_pa is not None and self.altitude_m is not None:
            raise ValueError("Provide at most one of 'pressure_pa' or 'altitude_m'")
        return self


class WindJensenWakeInput(BaseModel):
    """Jensen / Katic-Park wake deficit specification."""

    model_config = STRICT_SCHEMA_CONFIG

    thrust_coefficient_ct: float = Field(ge=0.0, le=1.0)
    downwind_distances_m: list[float] = Field(min_length=1, max_length=64)
    terrain: Literal["onshore", "offshore"] = "onshore"
    wake_decay_k: float | None = Field(default=None, gt=0.0, le=0.5)
    rotor_diameter_m: float | None = Field(default=None, gt=0.0, le=400.0)

    @model_validator(mode="after")
    def _validate_distances(self) -> WindJensenWakeInput:
        if any(d <= 0.0 for d in self.downwind_distances_m):
            raise ValueError("downwind_distances_m entries must be > 0")
        return self


class WindIec61400Request(BaseModel):
    """Request for IEC 61400 wind farm yield, wake, curtailment, and Betz audit."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    wind_speeds_m_s: list[float] = Field(min_length=4, max_length=720)
    power_curve: list[tuple[float, float]] = Field(min_length=2, max_length=128)
    timestep_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    turbine_count: int = Field(default=1, ge=1, le=500)
    rated_power_kw: float | None = Field(default=None, gt=0.0)
    cut_in_speed_m_s: float | None = Field(default=None, ge=0.0)
    cut_out_speed_m_s: float | None = Field(default=None, gt=0.0)
    rotor_diameter_m: float | None = Field(default=None, gt=0.0, le=400.0)
    shear: WindShearInput | None = None
    air_density: WindAirDensityInput | None = None
    jensen_wake: WindJensenWakeInput | None = None
    wake_loss_factor: float | None = Field(default=None, ge=0.0, le=1.0)
    curtailment_limit_kw: float | None = Field(default=None, ge=0.0)
    curtailment_limits_kw: list[float] | None = None
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_wind_inputs(self) -> WindIec61400Request:
        if any(v < 0.0 for v in self.wind_speeds_m_s):
            raise ValueError("wind_speeds_m_s values must be non-negative")
        prev_v = -1.0
        for v_pt, p_kw in self.power_curve:
            if v_pt < 0.0 or p_kw < 0.0:
                raise ValueError("power_curve values must be non-negative")
            if v_pt <= prev_v:
                raise ValueError("power_curve wind speeds must be strictly increasing")
            prev_v = v_pt
        if (
            self.cut_in_speed_m_s is not None
            and self.cut_out_speed_m_s is not None
            and self.cut_out_speed_m_s <= self.cut_in_speed_m_s
        ):
            raise ValueError("cut_out_speed_m_s must be > cut_in_speed_m_s")
        if self.wake_loss_factor is not None and self.jensen_wake is not None:
            raise ValueError(
                "Provide at most one of 'wake_loss_factor' or 'jensen_wake'"
            )
        if self.jensen_wake is not None:
            if (
                self.rotor_diameter_m is None
                and self.jensen_wake.rotor_diameter_m is None
            ):
                raise ValueError(
                    "jensen_wake requires rotor_diameter_m on request or jensen_wake"
                )
        if (
            self.curtailment_limit_kw is not None
            and self.curtailment_limits_kw is not None
        ):
            raise ValueError(
                "Provide at most one of 'curtailment_limit_kw' or 'curtailment_limits_kw'"
            )
        if self.curtailment_limits_kw is not None:
            if len(self.curtailment_limits_kw) != len(self.wind_speeds_m_s):
                raise ValueError(
                    "curtailment_limits_kw length must match wind_speeds_m_s"
                )
            if any(v < 0.0 for v in self.curtailment_limits_kw):
                raise ValueError("curtailment_limits_kw values must be non-negative")
        return self


class WindIec61400Response(BaseModel):
    """IEC 61400 wind farm energy yield, Betz compliance, and reconciled timeseries."""

    step_count: int
    timestep_hours: float
    total_hours: float
    turbine_count: int
    rated_power_kw: float
    farm_rated_power_kw: float
    mean_wind_speed_m_s: float
    air_density_kg_m3: float
    regulation_type: str
    jensen_velocity_deficit: float
    wake_loss_factor: float
    gross_energy_kwh: float
    wake_loss_kwh: float
    curtailed_energy_kwh: float
    net_energy_kwh: float
    max_net_power_kw: float
    capacity_factor_pct: float
    gross_capacity_factor_pct: float
    full_load_hours: float
    betz_limit: float
    rotor_swept_area_m2: float | None
    betz_compliant: bool | None
    max_cp_observed: float | None
    betz_violations: list[dict[str, float]]
    reconciliation_error_kwh: float
    all_reconciled: bool
    gross_power_kw_series: list[float] | None = None
    net_power_kw_series: list[float] | None = None
    curtailed_power_kw_series: list[float] | None = None
    effective_wind_speeds_m_s: list[float] | None = None
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None


# ---------------------------------------------------------------------------
# 4. IEC 62351 / ISO 15118-20 DER Telemetry Integrity
# ---------------------------------------------------------------------------


class TelemetryIntegrityRequest(BaseModel):
    """Request for pre-study DER meter telemetry physics & CUSUM integrity audit."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    p_grid_kw: list[float] = Field(min_length=4, max_length=720)
    p_load_kw: list[float] = Field(min_length=4, max_length=720)
    p_pv_kw: list[float] | None = None
    p_bess_ch_kw: list[float] | None = None
    p_bess_dis_kw: list[float] | None = None
    p_ev_ch_kw: list[float] | None = None
    p_ev_v2g_kw: list[float] | None = None
    e_bess_kwh: list[float] | None = None
    e_bess_init_kwh: float | None = None
    timestamps_s: list[float] | None = None
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    sigma_kcl_kw: float = Field(default=1.0, gt=0.0)
    sigma_soc_kwh: float = Field(default=1.0, gt=0.0)
    eta_ch: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_dis: float = Field(default=0.95, gt=0.0, le=1.0)
    p_pv_max_kw: float | None = Field(default=None, ge=0.0)
    p_bess_ch_max_kw: float | None = Field(default=None, ge=0.0)
    p_bess_dis_max_kw: float | None = Field(default=None, ge=0.0)
    p_grid_max_kw: float | None = Field(default=None, ge=0.0)
    soc_min_kwh: float | None = Field(default=None, ge=0.0)
    soc_max_kwh: float | None = Field(default=None, ge=0.0)
    alpha: float = Field(default=0.01, gt=0.0, lt=0.5)
    k_slack: float = Field(default=0.5, gt=0.0)
    h_threshold: float = Field(default=5.0, gt=0.0)
    cusum_reset_on_alarm: bool = False
    ground_truth_anomaly_mask: list[bool] | None = None

    @model_validator(mode="after")
    def _validate_telemetry_series(self) -> TelemetryIntegrityRequest:
        n_steps = len(self.p_grid_kw)
        if len(self.p_load_kw) != n_steps:
            raise ValueError("p_load_kw length must match p_grid_kw")
        optional_series = (
            ("p_pv_kw", self.p_pv_kw),
            ("p_bess_ch_kw", self.p_bess_ch_kw),
            ("p_bess_dis_kw", self.p_bess_dis_kw),
            ("p_ev_ch_kw", self.p_ev_ch_kw),
            ("p_ev_v2g_kw", self.p_ev_v2g_kw),
            ("e_bess_kwh", self.e_bess_kwh),
            ("timestamps_s", self.timestamps_s),
            ("ground_truth_anomaly_mask", self.ground_truth_anomaly_mask),
        )
        for name, seq in optional_series:
            if seq is not None and len(seq) != n_steps:
                raise ValueError(f"{name} length must match p_grid_kw")
        if self.e_bess_init_kwh is not None and self.e_bess_kwh is None:
            raise ValueError("e_bess_init_kwh cannot be supplied without e_bess_kwh")
        if (
            self.soc_min_kwh is not None
            and self.soc_max_kwh is not None
            and self.soc_min_kwh > self.soc_max_kwh
        ):
            raise ValueError("soc_min_kwh must be <= soc_max_kwh")
        return self


class TelemetryIntegrityResponse(BaseModel):
    """Physics residuals, chi-square/CUSUM alarms, fault attribution, and reconstruction."""

    n_steps: int
    residuals: dict[str, Any]
    statistical: dict[str, Any]
    anomaly_mask: list[bool]
    anomaly_count: int
    anomaly_rate: float
    dominant_fault_per_step: list[str]
    active_faults_per_step: list[list[str]]
    fault_counts: dict[str, int]
    dominant_fault_overall: str
    benchmark_metrics: dict[str, Any] | None
    reconstructed_p_grid: list[float]
    reconstructed_e_bess: list[float] | None
    reconstruction: dict[str, Any]
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None
