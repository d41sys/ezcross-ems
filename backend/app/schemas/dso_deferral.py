"""Pydantic v2 request and response schemas for DSO deferral, DLR, and harmonics studio."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    Field,
    field_validator,
    model_validator,
)

from app.schemas._validators import (
    STRICT_REQUEST_CONFIG,
    FiniteFloat,
    NonBlankStr,
    NonNegativeFiniteFloat,
)

ConductorPresetName = Literal[
    "drake_795_acsr",
    "drake_795_acsr_new",
    "hawk_477_acsr",
    "cardinal_954_acsr",
]
TransformerCoolingMode = Literal["ONAN", "ONAF", "OFAF", "ODAF"]
TransformerInsulationType = Literal["thermally_upgraded", "non_thermally_upgraded"]
LoadSharingMode = Literal["impedance", "optimal_thermal", "optimal_loss"]
SubstationComplianceMode = Literal["n_minus_1", "n_minus_0"]
ApfControlMode = Literal["proportional", "k_factor_priority"]

_MIN_HORIZON_STEPS = 4
_MAX_HORIZON_STEPS = 720


def _reject_bool_value(value: Any) -> Any:
    """Reject Python bools where numeric values are expected."""
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


def _reject_bool_in_numeric_or_seq(value: Any) -> Any:
    """Reject booleans in scalar numeric or sequence-of-numeric inputs."""
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    if isinstance(value, list):
        for item in value:
            if isinstance(item, bool):
                raise ValueError("Boolean value is not allowed inside numeric series")
    return value


def _validate_series_or_scalar_bounds(
    value: float | list[float],
    field_name: str,
    expected_len: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> None:
    """Validate finiteness, length match, and numeric bounds for scalar-or-series fields."""
    items = value if isinstance(value, list) else [value]
    if isinstance(value, list) and len(value) != expected_len:
        raise ValueError(
            f"{field_name} length ({len(value)}) must match series length ({expected_len})"
        )
    for idx, num in enumerate(items):
        if not math.isfinite(num):
            raise ValueError(f"{field_name}[{idx}] must be finite")
        if min_value is not None:
            if strict_min and num <= min_value:
                raise ValueError(f"{field_name}[{idx}] must be > {min_value}")
            if not strict_min and num < min_value:
                raise ValueError(f"{field_name}[{idx}] must be >= {min_value}")
        if max_value is not None:
            if strict_max and num >= max_value:
                raise ValueError(f"{field_name}[{idx}] must be < {max_value}")
            if not strict_max and num > max_value:
                raise ValueError(f"{field_name}[{idx}] must be <= {max_value}")


# ---------------------------------------------------------------------------
# Shared Environment Hydration Provenance
# ---------------------------------------------------------------------------


class EnvironmentHydrationProvenance(BaseModel):
    """Metadata describing which inputs were hydrated from an owned Environment."""

    model_config = STRICT_REQUEST_CONFIG

    environment_id: int
    environment_name: str
    country: str
    lec_count: int = 0
    total_lec_transformer_mva: float | None = None
    battery_count: int = 0
    total_battery_power_mw: float | None = None
    total_battery_energy_mwh: float | None = None
    solar_pv_count: int = 0
    total_solar_pv_mw: float | None = None
    hydrated_fields: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Substation CapEx Deferral (IEC 60076-7 + N-1 + BESS Peak Shaving)
# ---------------------------------------------------------------------------


class TransformerSpecInput(BaseModel):
    """Single substation power transformer specification in MVA."""

    model_config = STRICT_REQUEST_CONFIG

    id: NonBlankStr = Field(default="T1", max_length=64)
    rated_mva: float = Field(..., gt=0.0, le=2000.0)
    impedance_pu: float = Field(default=0.10, gt=0.0, le=1.0)
    cooling_mode: TransformerCoolingMode = Field(default="ONAN")
    insulation_type: TransformerInsulationType = Field(default="thermally_upgraded")
    insulation_life_hours: float = Field(default=180_000.0, gt=0.0, le=1e7)
    no_load_loss_kw: float | None = Field(default=None, ge=0.0, le=10_000.0)
    load_loss_kw: float | None = Field(default=None, ge=0.0, le=100_000.0)

    @field_validator(
        "rated_mva",
        "impedance_pu",
        "insulation_life_hours",
        "no_load_loss_kw",
        "load_loss_kw",
        mode="before",
    )
    @classmethod
    def _no_bools(cls, value: Any) -> Any:
        return _reject_bool_value(value)


class BessSpecInput(BaseModel):
    """Substation BESS specification in MW / MWh."""

    model_config = STRICT_REQUEST_CONFIG

    energy_capacity_mwh: float = Field(..., ge=0.0, le=10_000.0)
    max_power_mw: float = Field(..., ge=0.0, le=5_000.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    soc_min_fraction: float = Field(default=0.1, ge=0.0, le=1.0)
    soc_max_fraction: float = Field(default=0.9, ge=0.0, le=1.0)
    soc_init_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    cyclic_soc: bool = Field(default=True)
    degradation_cost_eur_per_mwh: float = Field(default=5.0, ge=0.0, le=500.0)
    annual_degradation_rate: float = Field(default=0.02, ge=0.0, le=0.25)

    @field_validator(
        "energy_capacity_mwh",
        "max_power_mw",
        "charge_efficiency",
        "discharge_efficiency",
        "soc_min_fraction",
        "soc_max_fraction",
        "soc_init_fraction",
        "degradation_cost_eur_per_mwh",
        "annual_degradation_rate",
        mode="before",
    )
    @classmethod
    def _no_bools(cls, value: Any) -> Any:
        return _reject_bool_value(value)

    @model_validator(mode="after")
    def _check_soc_bounds(self) -> BessSpecInput:
        if self.soc_max_fraction < self.soc_min_fraction:
            raise ValueError("bess.soc_max_fraction must be >= bess.soc_min_fraction")
        if not (
            self.soc_min_fraction <= self.soc_init_fraction <= self.soc_max_fraction
        ):
            raise ValueError(
                "bess.soc_init_fraction must lie within [soc_min_fraction, soc_max_fraction]"
            )
        return self


class SubstationEconomicsInput(BaseModel):
    """Multi-year load growth and discounted NPV deferral parameters."""

    model_config = STRICT_REQUEST_CONFIG

    upgrade_capex_eur: float = Field(..., ge=0.0, le=1e11)
    load_growth_cagr: float = Field(default=0.04, ge=0.0, le=0.5)
    planning_horizon_years: int = Field(default=15, ge=1, le=30)
    discount_rate: float = Field(default=0.06, ge=0.0, le=0.5)
    bess_capex_eur_per_mwh: float = Field(default=250_000.0, ge=0.0, le=1e8)
    bess_capex_eur_per_mw: float = Field(default=150_000.0, ge=0.0, le=1e8)
    bess_fixed_capex_eur: float = Field(default=0.0, ge=0.0, le=1e10)
    bess_opex_eur_per_mw_year: float = Field(default=10_000.0, ge=0.0, le=1e7)
    bess_lifetime_years: int | None = Field(default=None, ge=1, le=30)
    transformer_replacement_cost_eur: float | None = Field(
        default=None, ge=0.0, le=1e11
    )

    @field_validator(
        "upgrade_capex_eur",
        "load_growth_cagr",
        "planning_horizon_years",
        "discount_rate",
        "bess_capex_eur_per_mwh",
        "bess_capex_eur_per_mw",
        "bess_fixed_capex_eur",
        "bess_opex_eur_per_mw_year",
        "bess_lifetime_years",
        "transformer_replacement_cost_eur",
        mode="before",
    )
    @classmethod
    def _no_bools(cls, value: Any) -> Any:
        return _reject_bool_value(value)


class SubstationDeferralRequest(BaseModel):
    """Request payload for IEC 60076-7 N-1 substation CapEx deferral analysis."""

    model_config = STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    transformers: list[TransformerSpecInput] | None = Field(
        default=None, min_length=1, max_length=12
    )
    load_mw: list[FiniteFloat] = Field(
        ..., min_length=_MIN_HORIZON_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    reactive_mvar: list[FiniteFloat] | None = Field(
        default=None, min_length=_MIN_HORIZON_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    power_factor: float = Field(default=0.95, gt=0.0, le=1.0)
    ambient_temp_c: list[FiniteFloat] | FiniteFloat = Field(default=20.0)
    price_eur_per_mwh: list[FiniteFloat] | FiniteFloat = Field(default=80.0)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    bess: BessSpecInput | None = Field(default=None)
    economics: SubstationEconomicsInput
    sharing_mode: LoadSharingMode = Field(default="impedance")
    compliance_mode: SubstationComplianceMode | None = Field(default=None)
    bess_unity_pf: bool = Field(default=True)
    include_timeseries: bool = Field(default=True)

    @field_validator(
        "environment_id",
        "power_factor",
        "dt_hours",
        mode="before",
    )
    @classmethod
    def _no_bool_scalars(cls, value: Any) -> Any:
        return _reject_bool_value(value)

    @field_validator(
        "load_mw",
        "reactive_mvar",
        "ambient_temp_c",
        "price_eur_per_mwh",
        mode="before",
    )
    @classmethod
    def _no_bool_series(cls, value: Any) -> Any:
        return _reject_bool_in_numeric_or_seq(value)

    @model_validator(mode="after")
    def _validate_consistency(self) -> SubstationDeferralRequest:
        n_steps = len(self.load_mw)
        if self.reactive_mvar is not None and len(self.reactive_mvar) != n_steps:
            raise ValueError(
                f"reactive_mvar length ({len(self.reactive_mvar)}) must match load_mw ({n_steps})"
            )
        _validate_series_or_scalar_bounds(
            self.ambient_temp_c,
            "ambient_temp_c",
            n_steps,
            min_value=-100.0,
            max_value=150.0,
            strict_min=True,
            strict_max=True,
        )
        _validate_series_or_scalar_bounds(
            self.price_eur_per_mwh,
            "price_eur_per_mwh",
            n_steps,
        )
        if self.transformers is None and self.environment_id is None:
            raise ValueError(
                "transformers must be provided unless environment_id is supplied for hydration"
            )
        if self.bess is None and self.environment_id is None:
            raise ValueError(
                "bess must be provided unless environment_id is supplied for hydration"
            )
        if (
            self.transformers is not None
            and self.compliance_mode == "n_minus_1"
            and len(self.transformers) < 2
        ):
            raise ValueError(
                "compliance_mode='n_minus_1' requires at least 2 transformers"
            )
        return self


class SubstationDeferralResponse(BaseModel):
    """Response payload for IEC 60076-7 N-1 substation CapEx deferral analysis."""

    model_config = STRICT_REQUEST_CONFIG

    configuration: dict[str, Any]
    load_sharing: dict[str, Any]
    contingency_year_0: dict[str, Any]
    deferral: dict[str, Any]
    npv_economics: dict[str, Any]
    baseline: dict[str, Any]
    with_bess: dict[str, Any]
    delta: dict[str, Any]
    yearly_projection: list[dict[str, Any]]
    year_0_bess_timeseries: dict[str, Any] | None = None
    hydrated_from_environment: EnvironmentHydrationProvenance | None = None


# ---------------------------------------------------------------------------
# 2. IEEE 738 Dynamic Line Rating (DLR vs SLR Corridor Congestion Relief)
# ---------------------------------------------------------------------------


class DynamicLineRatingRequest(BaseModel):
    """Request payload for IEEE Std 738 Dynamic Line Rating corridor analysis."""

    model_config = STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    conductor: ConductorPresetName = Field(default="drake_795_acsr")
    voltage_kv: float = Field(
        default=110.0,
        gt=0.0,
        le=1000.0,
        validation_alias=AliasChoices("voltage_kv", "voltage_ll_kv"),
    )
    n_conductors_per_phase: int = Field(default=1, ge=1, le=8)
    t_max_c: float = Field(default=100.0, ge=40.0, le=250.0)
    elevation_m: float = Field(default=0.0, ge=-500.0, le=5000.0)
    ambient_temp_c: list[FiniteFloat] = Field(
        ..., min_length=_MIN_HORIZON_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    wind_speed_m_per_s: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=_MIN_HORIZON_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    wind_angle_deg: list[FiniteFloat] | FiniteFloat = Field(default=90.0)
    solar_irradiance_w_m2: list[NonNegativeFiniteFloat] | NonNegativeFiniteFloat = (
        Field(
            default=0.0,
            validation_alias=AliasChoices("solar_irradiance_w_m2", "q_solar_w_per_m2"),
        )
    )
    generation_mw: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=_MIN_HORIZON_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    timestep_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    power_factor: float = Field(default=1.0, gt=0.0, le=1.0)
    electricity_price_eur_per_mwh: list[FiniteFloat] | FiniteFloat = Field(default=65.0)
    co2_intensity_kg_per_mwh: list[NonNegativeFiniteFloat] | NonNegativeFiniteFloat = (
        Field(default=250.0)
    )
    wind_speed_derate_factor: float = Field(default=1.0, gt=0.0, le=1.0)
    ambient_temp_margin_c: float = Field(default=0.0, ge=0.0, le=50.0)
    solar_margin_factor: float = Field(default=1.0, ge=1.0, le=3.0)
    rating_confidence_factor: float = Field(default=1.0, gt=0.0, le=1.0)
    i_terminal_limit_a: float | None = Field(default=None, gt=0.0, le=50_000.0)
    include_timeseries: bool = Field(default=True)

    @field_validator(
        "environment_id",
        "voltage_kv",
        "n_conductors_per_phase",
        "t_max_c",
        "elevation_m",
        "timestep_hours",
        "power_factor",
        "wind_speed_derate_factor",
        "ambient_temp_margin_c",
        "solar_margin_factor",
        "rating_confidence_factor",
        "i_terminal_limit_a",
        mode="before",
    )
    @classmethod
    def _no_bool_scalars(cls, value: Any) -> Any:
        return _reject_bool_value(value)

    @field_validator(
        "ambient_temp_c",
        "wind_speed_m_per_s",
        "wind_angle_deg",
        "solar_irradiance_w_m2",
        "generation_mw",
        "electricity_price_eur_per_mwh",
        "co2_intensity_kg_per_mwh",
        mode="before",
    )
    @classmethod
    def _no_bool_series(cls, value: Any) -> Any:
        return _reject_bool_in_numeric_or_seq(value)

    @model_validator(mode="after")
    def _validate_series(self) -> DynamicLineRatingRequest:
        n_steps = len(self.ambient_temp_c)
        if len(self.wind_speed_m_per_s) != n_steps:
            raise ValueError(
                f"wind_speed_m_per_s length ({len(self.wind_speed_m_per_s)}) must match ambient_temp_c ({n_steps})"
            )
        if len(self.generation_mw) != n_steps:
            raise ValueError(
                f"generation_mw length ({len(self.generation_mw)}) must match ambient_temp_c ({n_steps})"
            )
        _validate_series_or_scalar_bounds(
            self.ambient_temp_c,
            "ambient_temp_c",
            n_steps,
            min_value=-60.0,
            max_value=80.0,
        )
        _validate_series_or_scalar_bounds(
            self.wind_speed_m_per_s,
            "wind_speed_m_per_s",
            n_steps,
            min_value=0.0,
            max_value=150.0,
        )
        _validate_series_or_scalar_bounds(
            self.wind_angle_deg,
            "wind_angle_deg",
            n_steps,
            min_value=0.0,
            max_value=90.0,
        )
        _validate_series_or_scalar_bounds(
            self.solar_irradiance_w_m2,
            "solar_irradiance_w_m2",
            n_steps,
            min_value=0.0,
            max_value=2000.0,
        )
        _validate_series_or_scalar_bounds(
            self.electricity_price_eur_per_mwh,
            "electricity_price_eur_per_mwh",
            n_steps,
        )
        _validate_series_or_scalar_bounds(
            self.co2_intensity_kg_per_mwh,
            "co2_intensity_kg_per_mwh",
            n_steps,
            min_value=0.0,
        )
        return self


class DynamicLineRatingResponse(BaseModel):
    """Response payload for IEEE Std 738 Dynamic Line Rating corridor analysis."""

    model_config = STRICT_REQUEST_CONFIG

    n_steps: int
    timestep_hours: float
    total_hours: float
    i_slr_per_conductor_a: float
    i_slr_circuit_a: float
    p_slr_mw: float
    i_terminal_limit_a: float | None = None
    total_generation_mwh: float
    slr_exported_mwh: float
    slr_curtailed_mwh: float
    dlr_exported_mwh: float
    dlr_curtailed_mwh: float
    slr_conservation_error_mwh: float
    dlr_conservation_error_mwh: float
    curtailment_avoided_mwh: float
    curtailment_avoided_pct: float
    redispatch_cost_saved_eur: float
    co2_avoided_tco2: float
    dlr_uplift_ratio: dict[str, float]
    steps_dlr_below_slr: int
    hours_dlr_below_slr: float
    fraction_dlr_below_slr: float
    steps_terminal_limited: int
    hours_terminal_limited: float
    steps_solar_exceeds_cooling: int
    slr_congested_steps: int
    dlr_congested_steps: int
    congestion_hours_relieved: float
    safety_warnings: list[str]
    timeseries: dict[str, Any] | None = None
    hydrated_from_environment: EnvironmentHydrationProvenance | None = None


# ---------------------------------------------------------------------------
# 3. IEEE 519 Harmonics, Transformer K-Factor & Reactive/APF Compensation
# ---------------------------------------------------------------------------


class PowerQualityHarmonicsRequest(BaseModel):
    """Request payload for IEEE 519-2022 harmonics, K-factor, and APF/STATCOM study."""

    model_config = STRICT_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    p_kw: list[FiniteFloat] = Field(
        ..., min_length=_MIN_HORIZON_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    q_kvar: list[FiniteFloat] = Field(
        ..., min_length=_MIN_HORIZON_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    v_ll_kv: float = Field(..., gt=0.0, le=500.0)
    s_sc_mva: float = Field(..., gt=0.0, le=100_000.0)
    x_over_r: float = Field(default=5.0, ge=0.0, le=100.0)
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    i_demand_a: float | None = Field(default=None, gt=0.0, le=1e6)
    feeder_resistance_ohm: float | None = Field(default=None, ge=0.0, le=100.0)
    harmonic_spectrum_ratios: dict[int, NonNegativeFiniteFloat] = Field(
        default_factory=dict
    )
    transformer_rated_kva: float | None = Field(default=None, gt=0.0, le=1e6)
    transformer_pec_r: float = Field(default=0.15, ge=0.0, le=2.0)
    tan_phi_inductive_limit: float = Field(default=0.33, ge=0.0, le=5.0)
    tan_phi_capacitive_limit: float = Field(default=0.0, ge=0.0, le=5.0)
    reactive_penalty_eur_per_kvarh: float = Field(default=0.02, ge=0.0, le=10.0)
    capacitive_penalty_eur_per_kvarh: float | None = Field(
        default=None, ge=0.0, le=10.0
    )
    energy_price_eur_per_kwh: list[NonNegativeFiniteFloat] | NonNegativeFiniteFloat = (
        Field(default=0.15)
    )
    apparent_demand_charge_eur_per_kva: float = Field(default=0.0, ge=0.0, le=500.0)
    cap_step_kvar: float = Field(default=0.0, ge=0.0, le=50_000.0)
    cap_num_steps: int = Field(default=0, ge=0, le=50)
    statcom_max_kvar: float = Field(default=0.0, ge=0.0, le=50_000.0)
    loss_kw_per_kvar: float = Field(default=0.0, ge=0.0, le=0.5)
    apf_max_current_a: float = Field(default=0.0, ge=0.0, le=50_000.0)
    apf_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    apf_loss_factor: float = Field(default=0.0, ge=0.0, le=0.5)
    apf_mode: ApfControlMode = Field(default="proportional")
    apf_cost_gated: bool = Field(default=False)
    include_timeseries: bool = Field(default=True)

    @field_validator(
        "environment_id",
        "v_ll_kv",
        "s_sc_mva",
        "x_over_r",
        "step_hours",
        "i_demand_a",
        "feeder_resistance_ohm",
        "transformer_rated_kva",
        "transformer_pec_r",
        "tan_phi_inductive_limit",
        "tan_phi_capacitive_limit",
        "reactive_penalty_eur_per_kvarh",
        "capacitive_penalty_eur_per_kvarh",
        "apparent_demand_charge_eur_per_kva",
        "cap_step_kvar",
        "cap_num_steps",
        "statcom_max_kvar",
        "loss_kw_per_kvar",
        "apf_max_current_a",
        "apf_efficiency",
        "apf_loss_factor",
        mode="before",
    )
    @classmethod
    def _no_bool_scalars(cls, value: Any) -> Any:
        return _reject_bool_value(value)

    @field_validator(
        "p_kw",
        "q_kvar",
        "energy_price_eur_per_kwh",
        mode="before",
    )
    @classmethod
    def _no_bool_series(cls, value: Any) -> Any:
        return _reject_bool_in_numeric_or_seq(value)

    @field_validator("harmonic_spectrum_ratios", mode="before")
    @classmethod
    def _validate_raw_harmonic_dict(cls, value: Any) -> Any:
        if isinstance(value, dict):
            for raw_k, raw_v in value.items():
                if isinstance(raw_k, bool) or isinstance(raw_v, bool):
                    raise ValueError(
                        "Boolean values are not allowed in harmonic_spectrum_ratios"
                    )
        return value

    @model_validator(mode="after")
    def _validate_series_and_harmonics(self) -> PowerQualityHarmonicsRequest:
        n_steps = len(self.p_kw)
        if len(self.q_kvar) != n_steps:
            raise ValueError(
                f"q_kvar length ({len(self.q_kvar)}) must match p_kw ({n_steps})"
            )
        _validate_series_or_scalar_bounds(
            self.energy_price_eur_per_kwh,
            "energy_price_eur_per_kwh",
            n_steps,
            min_value=0.0,
        )
        if len(self.harmonic_spectrum_ratios) > 50:
            raise ValueError("harmonic_spectrum_ratios may specify at most 50 orders")
        for order, ratio in self.harmonic_spectrum_ratios.items():
            if order < 2 or order > 50:
                raise ValueError(f"Harmonic order must be in [2, 50], got {order}")
            if ratio > 5.0:
                raise ValueError(
                    f"Harmonic spectrum ratio for order {order} must be <= 5.0"
                )
        return self


class PowerQualityHarmonicsResponse(BaseModel):
    """Response payload for IEEE 519-2022 harmonics, K-factor, and APF/STATCOM study."""

    model_config = STRICT_REQUEST_CONFIG

    network: dict[str, Any]
    limits: dict[str, Any]
    baseline: dict[str, Any]
    compensated: dict[str, Any]
    mitigation: dict[str, Any]
    delta: dict[str, Any]
    reconciliation: dict[str, float]
    timeseries: dict[str, Any] | None = None
    hydrated_from_environment: EnvironmentHydrationProvenance | None = None
