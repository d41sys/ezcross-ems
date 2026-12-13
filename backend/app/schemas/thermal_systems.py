"""Pydantic v2 request and response schemas for thermal systems and seasonal storage."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import FiniteFloat, NonNegativeFiniteFloat

THERMAL_REQUEST_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

MIN_SERIES_LEN = 4
MAX_SERIES_LEN = 720

PositiveFiniteFloat = Annotated[float, Field(gt=0.0, allow_inf_nan=False)]


def _validate_optional_series_length(
    value: float | list[float] | None,
    name: str,
    expected_len: int,
) -> None:
    if isinstance(value, list) and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) must match horizon length ({expected_len})"
        )


class HydratedEnvironmentInfo(BaseModel):
    """Provenance metadata when inputs are hydrated from a persisted Environment."""

    environment_id: int
    environment_name: str
    country: str
    asset_capacities_kw: dict[str, float]
    applied_defaults: dict[str, Any]


# ---------------------------------------------------------------------------
# 1. EU EED CHP Cogeneration
# ---------------------------------------------------------------------------


class ChpSystemRequest(BaseModel):
    """Request payload for EU EED CHP cogeneration evaluation and mode comparison."""

    model_config = THERMAL_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    heat_demand_kw: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=MIN_SERIES_LEN, max_length=MAX_SERIES_LEN
    )
    elec_demand_kw: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=MIN_SERIES_LEN, max_length=MAX_SERIES_LEN
    )
    elec_price_eur_per_kwh: NonNegativeFiniteFloat | list[NonNegativeFiniteFloat]
    elec_export_price_eur_per_kwh: (
        NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] | None
    ) = None
    fuel_price_eur_per_kwh: NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] = 0.04
    carbon_price_eur_per_ton: NonNegativeFiniteFloat = 0.0
    dt_hours: Annotated[float, Field(gt=0.0, le=168.0, allow_inf_nan=False)] = 1.0
    chp_type: Literal["back_pressure", "extraction_condensing"] = "back_pressure"
    dispatch_mode: Literal["spark_spread", "heat_led", "power_led"] = "spark_spread"
    p_rated_kw: PositiveFiniteFloat | None = None
    eta_e_rated: Annotated[float, Field(gt=0.0, lt=1.0, allow_inf_nan=False)] = 0.38
    eta_th_rated: Annotated[float, Field(gt=0.0, lt=1.0, allow_inf_nan=False)] = 0.47
    min_load_fraction: Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)] = (
        0.40
    )
    eta_boiler: Annotated[float, Field(gt=0.0, le=1.0, allow_inf_nan=False)] = 0.90
    grid_ef_kg_per_kwh: NonNegativeFiniteFloat | None = None
    fuel_ef_kg_per_kwh: NonNegativeFiniteFloat | None = None
    allow_heat_dump: bool = False
    allow_grid_export: bool = True
    compare_modes: bool = True
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_alignment_and_physics(self) -> ChpSystemRequest:
        n = len(self.heat_demand_kw)
        if len(self.elec_demand_kw) != n:
            raise ValueError(
                f"elec_demand_kw length ({len(self.elec_demand_kw)}) must match "
                f"heat_demand_kw length ({n})"
            )
        _validate_optional_series_length(
            self.elec_price_eur_per_kwh, "elec_price_eur_per_kwh", n
        )
        _validate_optional_series_length(
            self.elec_export_price_eur_per_kwh, "elec_export_price_eur_per_kwh", n
        )
        _validate_optional_series_length(
            self.fuel_price_eur_per_kwh, "fuel_price_eur_per_kwh", n
        )
        if self.eta_e_rated + self.eta_th_rated >= 1.0:
            raise ValueError(
                "eta_e_rated + eta_th_rated must be strictly less than 1.0"
            )
        return self


class ChpSystemResponse(BaseModel):
    """Response payload for EU EED CHP cogeneration evaluation."""

    chp_type: str
    dispatch_mode: str
    rated_operating_point: dict[str, Any]
    rated_eed: dict[str, Any]
    dispatch: dict[str, Any]
    dispatched_eed: dict[str, Any]
    annual_pes_pct: float
    high_efficiency_chp: bool
    total_system_cost_eur: float
    baseline_total_cost_eur: float
    cost_savings_eur: float
    cost_savings_pct: float
    co2_reduction_kg: float
    co2_reduction_pct: float
    energy_reconciled: bool
    cost_reconciled: bool
    mode_comparison: dict[str, dict[str, Any]] | None = None
    hydrated_from_environment: HydratedEnvironmentInfo | None = None


# ---------------------------------------------------------------------------
# 2. EN 14825 / NEN 7120 Bivalent Hybrid Heat Pump
# ---------------------------------------------------------------------------


class BivalentHybridHpRequest(BaseModel):
    """Request payload for EN 14825 / NEN 7120 bivalent hybrid HP comparison."""

    model_config = THERMAL_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    outdoor_temp_c: list[FiniteFloat] = Field(
        ..., min_length=MIN_SERIES_LEN, max_length=MAX_SERIES_LEN
    )
    heat_demand_kw: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=MIN_SERIES_LEN, max_length=MAX_SERIES_LEN
    )
    hp_rated_thermal_kw: PositiveFiniteFloat | None = None
    boiler_rated_thermal_kw: PositiveFiniteFloat | None = None
    elec_import_price_eur_per_kwh: FiniteFloat | list[FiniteFloat]
    gas_price_eur_per_kwh: NonNegativeFiniteFloat | list[NonNegativeFiniteFloat]
    step_hours: Annotated[float, Field(gt=0.0, le=168.0, allow_inf_nan=False)] = 1.0
    elec_export_price_eur_per_kwh: FiniteFloat | list[FiniteFloat] = 0.0
    pv_kw: NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] = 0.0
    carbon_price_eur_per_ton: NonNegativeFiniteFloat = 0.0
    elec_emission_factor_kg_per_kwh: NonNegativeFiniteFloat | None = None
    gas_emission_factor_kg_per_kwh: NonNegativeFiniteFloat | None = None
    demand_charge_eur_per_kw: NonNegativeFiniteFloat = 0.0
    t_bivalent_c: FiniteFloat | None = None
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_alignment(self) -> BivalentHybridHpRequest:
        n = len(self.outdoor_temp_c)
        if len(self.heat_demand_kw) != n:
            raise ValueError(
                f"heat_demand_kw length ({len(self.heat_demand_kw)}) must match "
                f"outdoor_temp_c length ({n})"
            )
        _validate_optional_series_length(
            self.elec_import_price_eur_per_kwh, "elec_import_price_eur_per_kwh", n
        )
        _validate_optional_series_length(
            self.gas_price_eur_per_kwh, "gas_price_eur_per_kwh", n
        )
        _validate_optional_series_length(
            self.elec_export_price_eur_per_kwh, "elec_export_price_eur_per_kwh", n
        )
        _validate_optional_series_length(self.pv_kw, "pv_kw", n)
        return self


class BivalentHybridHpResponse(BaseModel):
    """Response payload for bivalent hybrid heat pump 4-strategy comparison."""

    metadata: dict[str, Any]
    analytical: dict[str, Any]
    strategies: dict[str, dict[str, Any]]
    comparison: dict[str, Any]
    hydrated_from_environment: HydratedEnvironmentInfo | None = None


# ---------------------------------------------------------------------------
# 3. Multi-Node Stratified TES Tank & Legionella Pasteurization
# ---------------------------------------------------------------------------


class StratifiedTesRequest(BaseModel):
    """Request payload for multi-node stratified TES tank & Legionella analysis."""

    model_config = THERMAL_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    q_discharge_kw: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=MIN_SERIES_LEN, max_length=MAX_SERIES_LEN
    )
    num_nodes: int = Field(default=8, ge=1, le=50)
    volume_l: Annotated[float, Field(gt=0.0, le=1_000_000.0, allow_inf_nan=False)] = (
        500.0
    )
    height_to_diameter_ratio: Annotated[
        float, Field(gt=0.0, le=20.0, allow_inf_nan=False)
    ] = 2.5
    u_loss_w_m2_k: NonNegativeFiniteFloat = 0.45
    dt_hours: Annotated[float, Field(gt=0.0, le=24.0, allow_inf_nan=False)] = 1.0
    t_source_c: FiniteFloat | list[FiniteFloat] = 7.0
    eta_lorentz: Annotated[float, Field(gt=0.0, le=1.0, allow_inf_nan=False)] = 0.48
    p_hp_elec_max_kw: PositiveFiniteFloat | None = None
    t_charge_target_c: Annotated[
        float, Field(gt=10.0, le=95.0, allow_inf_nan=False)
    ] = 55.0
    t_charge_trigger_c: Annotated[
        float, Field(gt=10.0, le=95.0, allow_inf_nan=False)
    ] = 48.0
    p_aux_max_kw: NonNegativeFiniteFloat = 6.0
    pasteurization_enabled: bool = True
    pasteurization_interval_hours: Annotated[
        float, Field(gt=0.0, le=720.0, allow_inf_nan=False)
    ] = 168.0
    pasteurization_temp_c: Annotated[
        float, Field(gt=20.0, le=95.0, allow_inf_nan=False)
    ] = 62.0
    pasteurization_hold_hours: Annotated[
        float, Field(gt=0.0, le=168.0, allow_inf_nan=False)
    ] = 1.0
    pasteurization_scope: Literal["all", "top"] = "all"

    @model_validator(mode="after")
    def _validate_tank_and_legionella(self) -> StratifiedTesRequest:
        n = len(self.q_discharge_kw)
        _validate_optional_series_length(self.t_source_c, "t_source_c", n)
        if self.t_charge_trigger_c > self.t_charge_target_c:
            raise ValueError(
                "t_charge_trigger_c must be less than or equal to t_charge_target_c"
            )
        if self.pasteurization_enabled:
            if self.pasteurization_temp_c < 60.0:
                raise ValueError(
                    "pasteurization_temp_c must be >= 60.0 C per EN 806 / ISSO 55.1"
                )
            if self.pasteurization_hold_hours > self.pasteurization_interval_hours:
                raise ValueError(
                    "pasteurization_hold_hours cannot exceed pasteurization_interval_hours"
                )
        return self


class StratifiedTesResponse(BaseModel):
    """Response payload for stratified TES vs 1-node mixed baseline benchmark."""

    num_nodes: int
    num_steps: int
    dt_hours: float
    stratified: dict[str, Any]
    mixed_baseline: dict[str, Any]
    stratified_scop: float
    mixed_scop: float
    stratified_system_spf: float
    mixed_system_spf: float
    cop_uplift_pct: float
    stratified_total_elec_kwh: float
    mixed_total_elec_kwh: float
    electricity_savings_kwh: float
    electricity_savings_pct: float
    exergy_retained_ratio: float
    pasteurization_enabled: bool
    pasteurization_cycles_scheduled: int
    pasteurization_cycles_completed: int
    pasteurization_compliance_rate: float
    pasteurization_compliant: bool
    pasteurization_elec_overhead_kwh: float
    energy_reconciled: bool
    hydrated_from_environment: HydratedEnvironmentInfo | None = None


# ---------------------------------------------------------------------------
# 4. ATES / Dutch WKO Seasonal Aquifer Storage (BRL 6000-21)
# ---------------------------------------------------------------------------


class AtesSeasonalRequest(BaseModel):
    """Request payload for ATES / Dutch WKO seasonal aquifer storage simulation."""

    model_config = THERMAL_REQUEST_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    heating_demand_kw: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=MIN_SERIES_LEN, max_length=MAX_SERIES_LEN
    )
    cooling_demand_kw: list[NonNegativeFiniteFloat] = Field(
        ..., min_length=MIN_SERIES_LEN, max_length=MAX_SERIES_LEN
    )
    ambient_temp_c: list[FiniteFloat] = Field(
        ..., min_length=MIN_SERIES_LEN, max_length=MAX_SERIES_LEN
    )
    step_hours: Annotated[float, Field(gt=0.0, le=2200.0, allow_inf_nan=False)] = 1.0
    pv_kw: NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] = 0.0
    electricity_import_price_eur_per_kwh: FiniteFloat | list[FiniteFloat] = 0.25
    electricity_export_price_eur_per_kwh: FiniteFloat | list[FiniteFloat] = 0.07
    grid_emission_factor_kg_per_kwh: (
        NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] | None
    ) = None
    t_warm_c: FiniteFloat = 16.0
    t_cold_c: FiniteFloat = 8.0
    hp_max_th_kw: PositiveFiniteFloat | None = None
    t_heating_supply_c: Annotated[
        float, Field(gt=15.0, le=90.0, allow_inf_nan=False)
    ] = 45.0
    free_cooling_max_th_kw: NonNegativeFiniteFloat = 500.0
    max_well_flow_m3_per_h: NonNegativeFiniteFloat | None = None
    max_imbalance_ratio: Annotated[
        float, Field(ge=0.0, lt=1.0, allow_inf_nan=False)
    ] = 0.15
    regeneration_enabled: bool = True
    regen_max_th_kw: NonNegativeFiniteFloat | None = None
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_alignment_and_temperatures(self) -> AtesSeasonalRequest:
        n = len(self.heating_demand_kw)
        if len(self.cooling_demand_kw) != n:
            raise ValueError(
                f"cooling_demand_kw length ({len(self.cooling_demand_kw)}) must match "
                f"heating_demand_kw length ({n})"
            )
        if len(self.ambient_temp_c) != n:
            raise ValueError(
                f"ambient_temp_c length ({len(self.ambient_temp_c)}) must match "
                f"heating_demand_kw length ({n})"
            )
        _validate_optional_series_length(self.pv_kw, "pv_kw", n)
        _validate_optional_series_length(
            self.electricity_import_price_eur_per_kwh,
            "electricity_import_price_eur_per_kwh",
            n,
        )
        _validate_optional_series_length(
            self.electricity_export_price_eur_per_kwh,
            "electricity_export_price_eur_per_kwh",
            n,
        )
        _validate_optional_series_length(
            self.grid_emission_factor_kg_per_kwh,
            "grid_emission_factor_kg_per_kwh",
            n,
        )
        if self.t_cold_c >= self.t_warm_c:
            raise ValueError(
                f"t_cold_c ({self.t_cold_c}) must be strictly less than "
                f"t_warm_c ({self.t_warm_c})"
            )
        return self


class AtesSeasonalResponse(BaseModel):
    """Response payload for ATES / WKO seasonal aquifer storage simulation."""

    config: dict[str, Any]
    energy_summary: dict[str, Any]
    aquifer_balance: dict[str, Any]
    kpis: dict[str, Any]
    baseline_summary: dict[str, Any]
    conservation: dict[str, Any]
    timeseries: dict[str, Any] | None = None
    hydrated_from_environment: HydratedEnvironmentInfo | None = None
