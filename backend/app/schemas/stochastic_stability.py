"""Pydantic v2 request and response schemas for stochastic risk, grid-forming BESS, and FBMC coupling."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

_PROB_SUM_TOL = 1e-6


class EnvironmentHydrationMetadata(BaseModel):
    """Provenance record when parameters are hydrated from an owned Environment."""

    model_config = ConfigDict(extra="forbid")

    environment_id: int
    environment_name: str
    country: str
    hydrated_fields: list[str] = Field(default_factory=list)
    battery_count: int = 0
    total_battery_power_kw: float | None = None
    total_battery_energy_kwh: float | None = None
    transformer_capacity_kw: float | None = None
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Two-Stage Stochastic CVaR / VSS / EVPI Dispatch (kW / kWh / EUR/kWh)
# ---------------------------------------------------------------------------


class StochasticBatteryConfig(BaseModel):
    """Battery configuration for two-stage stochastic dispatch (kW / kWh units)."""

    model_config = STRICT_SCHEMA_CONFIG

    capacity_kwh: float = Field(default=100.0, ge=0.0, le=1_000_000.0)
    max_charge_kw: float | None = Field(default=None, ge=0.0, le=500_000.0)
    max_discharge_kw: float | None = Field(default=None, ge=0.0, le=500_000.0)
    max_power_kw: float | None = Field(default=None, ge=0.0, le=500_000.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    soc_min_fraction: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max_fraction: float = Field(default=0.90, ge=0.0, le=1.0)
    initial_soc_fraction: float = Field(default=0.50, ge=0.0, le=1.0)
    self_discharge_rate_per_hour: float = Field(default=0.0, ge=0.0, lt=1.0)
    terminal_soc_mode: Literal["free", "at_least_initial", "equal_initial"] = (
        "at_least_initial"
    )
    degradation_eur_per_kwh: float = Field(default=0.02, ge=0.0, le=10.0)

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> StochasticBatteryConfig:
        if self.soc_min_fraction > self.soc_max_fraction:
            raise ValueError(
                "battery.soc_min_fraction must be <= battery.soc_max_fraction"
            )
        if not (
            self.soc_min_fraction <= self.initial_soc_fraction <= self.soc_max_fraction
        ):
            raise ValueError(
                "battery.initial_soc_fraction must lie within "
                "[soc_min_fraction, soc_max_fraction]"
            )
        return self


class StochasticScenarioInput(BaseModel):
    """Single scenario realization for two-stage stochastic dispatch."""

    model_config = STRICT_SCHEMA_CONFIG

    scenario_id: str = Field(..., min_length=1, max_length=64)
    probability: float = Field(..., gt=0.0, le=1.0)
    demand_kw: list[float] = Field(..., min_length=4, max_length=168)
    pv_kw: list[float] | None = Field(default=None, min_length=4, max_length=168)
    da_import_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=168
    )
    da_export_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=168
    )
    imb_deficit_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=168
    )
    imb_surplus_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=168
    )

    @field_validator("scenario_id")
    @classmethod
    def _strip_scenario_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("scenario_id must not be blank")
        return stripped

    @field_validator("demand_kw")
    @classmethod
    def _validate_non_negative_demand(cls, values: list[float]) -> list[float]:
        for idx, val in enumerate(values):
            if val < 0.0:
                raise ValueError(f"demand_kw[{idx}] must be >= 0 (got {val})")
        return values

    @field_validator("pv_kw")
    @classmethod
    def _validate_non_negative_pv(
        cls, values: list[float] | None
    ) -> list[float] | None:
        if values is None:
            return None
        for idx, val in enumerate(values):
            if val < 0.0:
                raise ValueError(f"pv_kw[{idx}] must be >= 0 (got {val})")
        return values


class StochasticCvarRequest(BaseModel):
    """Request payload for two-stage stochastic CVaR / VSS / EVPI dispatch."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    grid_import_limit_kw: float | None = Field(default=None, ge=0.0, le=1_000_000.0)
    grid_export_limit_kw: float | None = Field(default=None, ge=0.0, le=1_000_000.0)
    battery: StochasticBatteryConfig | None = None
    da_import_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=168
    )
    da_export_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=168
    )
    imb_deficit_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=168
    )
    imb_surplus_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=4, max_length=168
    )
    scenarios: list[StochasticScenarioInput] = Field(..., min_length=2, max_length=20)
    risk_aversion: float = Field(default=0.5, ge=0.0, le=1.0)
    cvar_alpha: float = Field(default=0.80, gt=0.0, lt=1.0)
    allow_pv_curtailment: bool = True
    pv_curtailment_cost_eur_per_kwh: float = Field(default=0.0, ge=0.0, le=100.0)
    allow_load_shedding: bool = True
    voll_eur_per_kwh: float = Field(default=3.0, ge=0.0, le=1000.0)
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0, le=1000.0)
    cost_budget_eur: float | None = None
    peak_threshold_kw: float | None = Field(default=None, ge=0.0)
    include_pareto_frontier: bool = True
    pareto_lambdas: list[float] | None = Field(default=None, min_length=2, max_length=9)

    @field_validator("pareto_lambdas")
    @classmethod
    def _validate_pareto_lambdas(cls, values: list[float] | None) -> list[float] | None:
        if values is None:
            return None
        for idx, lam in enumerate(values):
            if not (0.0 <= lam <= 1.0):
                raise ValueError(
                    f"pareto_lambdas[{idx}] must lie in [0, 1] (got {lam})"
                )
        return values

    @model_validator(mode="after")
    def _validate_scenarios_and_no_arbitrage(self) -> StochasticCvarRequest:
        horizon = len(self.scenarios[0].demand_kw)

        for name, series in (
            ("da_import_price_eur_per_kwh", self.da_import_price_eur_per_kwh),
            ("da_export_price_eur_per_kwh", self.da_export_price_eur_per_kwh),
            ("imb_deficit_price_eur_per_kwh", self.imb_deficit_price_eur_per_kwh),
            ("imb_surplus_price_eur_per_kwh", self.imb_surplus_price_eur_per_kwh),
        ):
            if series is not None and len(series) != horizon:
                raise ValueError(
                    f"{name} length ({len(series)}) must match scenario horizon ({horizon})"
                )

        if self.battery is not None:
            if self.battery.self_discharge_rate_per_hour * self.dt_hours >= 1.0:
                raise ValueError(
                    "battery.self_discharge_rate_per_hour * dt_hours must be < 1"
                )

        seen_ids: set[str] = set()
        probs: list[float] = []
        for idx, scen in enumerate(self.scenarios):
            if scen.scenario_id in seen_ids:
                raise ValueError(f"Duplicate scenario_id: {scen.scenario_id!r}")
            seen_ids.add(scen.scenario_id)
            probs.append(scen.probability)

            if len(scen.demand_kw) != horizon:
                raise ValueError(
                    f"scenarios[{idx}].demand_kw length ({len(scen.demand_kw)}) "
                    f"must match horizon ({horizon})"
                )
            if scen.pv_kw is not None and len(scen.pv_kw) != horizon:
                raise ValueError(
                    f"scenarios[{idx}].pv_kw length ({len(scen.pv_kw)}) "
                    f"must match horizon ({horizon})"
                )

            da_imp = (
                scen.da_import_price_eur_per_kwh
                if scen.da_import_price_eur_per_kwh is not None
                else self.da_import_price_eur_per_kwh
            )
            if da_imp is None:
                raise ValueError(
                    f"scenarios[{idx}] missing da_import_price_eur_per_kwh "
                    "and no top-level default provided"
                )
            if len(da_imp) != horizon:
                raise ValueError(
                    f"scenarios[{idx}].da_import_price_eur_per_kwh length "
                    f"({len(da_imp)}) must match horizon ({horizon})"
                )

            da_exp = (
                scen.da_export_price_eur_per_kwh
                if scen.da_export_price_eur_per_kwh is not None
                else (
                    self.da_export_price_eur_per_kwh
                    if self.da_export_price_eur_per_kwh is not None
                    else da_imp
                )
            )
            if len(da_exp) != horizon:
                raise ValueError(
                    f"scenarios[{idx}].da_export_price_eur_per_kwh length "
                    f"({len(da_exp)}) must match horizon ({horizon})"
                )

            imb_def = (
                scen.imb_deficit_price_eur_per_kwh
                if scen.imb_deficit_price_eur_per_kwh is not None
                else self.imb_deficit_price_eur_per_kwh
            )
            if imb_def is None:
                raise ValueError(
                    f"scenarios[{idx}] missing imb_deficit_price_eur_per_kwh "
                    "and no top-level default provided"
                )
            if len(imb_def) != horizon:
                raise ValueError(
                    f"scenarios[{idx}].imb_deficit_price_eur_per_kwh length "
                    f"({len(imb_def)}) must match horizon ({horizon})"
                )

            imb_sur = (
                scen.imb_surplus_price_eur_per_kwh
                if scen.imb_surplus_price_eur_per_kwh is not None
                else self.imb_surplus_price_eur_per_kwh
            )
            if imb_sur is None:
                raise ValueError(
                    f"scenarios[{idx}] missing imb_surplus_price_eur_per_kwh "
                    "and no top-level default provided"
                )
            if len(imb_sur) != horizon:
                raise ValueError(
                    f"scenarios[{idx}].imb_surplus_price_eur_per_kwh length "
                    f"({len(imb_sur)}) must match horizon ({horizon})"
                )

            for step in range(horizon):
                if da_exp[step] > da_imp[step]:
                    raise ValueError(
                        f"scenarios[{idx}] step {step}: da_export_price ({da_exp[step]}) "
                        f"exceeds da_import_price ({da_imp[step]})"
                    )
                if imb_sur[step] > imb_def[step]:
                    raise ValueError(
                        f"scenarios[{idx}] step {step}: imb_surplus_price ({imb_sur[step]}) "
                        f"exceeds imb_deficit_price ({imb_def[step]})"
                    )

        prob_sum = math.fsum(probs)
        if abs(prob_sum - 1.0) > _PROB_SUM_TOL:
            raise ValueError(
                f"Scenario probabilities must sum to 1.0 within {_PROB_SUM_TOL} "
                f"(got {prob_sum:.10f})"
            )
        return self


class StochasticCvarResponse(BaseModel):
    """Response payload for two-stage stochastic CVaR / VSS / EVPI dispatch."""

    model_config = ConfigDict(extra="forbid")

    status: str
    dispatch: dict[str, Any]
    rp_neutral: dict[str, Any]
    stochastic_value: dict[str, Any]
    risk_comparison: dict[str, Any]
    ev_first_stage: dict[str, Any]
    ws_scenarios: list[dict[str, Any]]
    eev_scenarios: list[dict[str, Any]]
    pareto_frontier: dict[str, Any] | None = None
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None


# ---------------------------------------------------------------------------
# 2. Grid-Forming BESS & ENTSO-E RfG 2.0 Stability (MW / MWh / EUR/MWh)
# ---------------------------------------------------------------------------


class FrequencyEventInput(BaseModel):
    """Optional frequency contingency event configuration for GFM vs GFL comparison."""

    model_config = STRICT_SCHEMA_CONFIG

    delta_p_mw: float = Field(..., ge=-5000.0, le=5000.0)
    f_nom_hz: float = Field(default=50.0, gt=0.0, le=100.0)
    s_sys_mva: float = Field(default=100.0, gt=0.0, le=1_000_000.0)
    h_sys_s: float = Field(default=2.5, gt=0.0, le=30.0)
    d_sys_pu: float = Field(default=1.0, ge=0.0, le=50.0)
    k_gov_pu: float = Field(default=20.0, ge=0.0, le=200.0)
    t_gov_s: float = Field(default=4.0, ge=0.0, le=60.0)
    d_vsm_pu: float = Field(default=20.0, ge=0.0, le=200.0)
    d_gfl_pu: float | None = Field(default=None, ge=0.0, le=200.0)
    i_max_pu: float = Field(default=1.2, gt=0.0, le=5.0)
    p_pre_mw: float = Field(default=0.0, ge=-5000.0, le=5000.0)
    q_pre_mvar: float = Field(default=0.0, ge=-5000.0, le=5000.0)
    t_delay_gfl_s: float = Field(default=0.15, ge=0.0, le=10.0)
    t_ramp_gfl_s: float = Field(default=0.25, ge=0.0, le=10.0)
    dt_s: float = Field(default=0.01, gt=0.0, le=1.0)
    duration_s: float = Field(default=10.0, gt=0.0, le=60.0)
    rocof_window_s: float = Field(default=0.5, gt=0.0, le=5.0)
    rocof_limit_hz_per_s: float = Field(default=1.0, gt=0.0, le=10.0)
    f_nadir_min_hz: float = Field(default=49.2, gt=0.0, le=50.0)
    f_zenith_max_hz: float = Field(default=50.8, ge=50.0, le=60.0)
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_event_bounds(self) -> FrequencyEventInput:
        if self.dt_s > self.duration_s:
            raise ValueError(
                f"frequency_event.dt_s ({self.dt_s}) must be <= duration_s ({self.duration_s})"
            )
        if self.duration_s / self.dt_s > 10_000:
            raise ValueError(
                "frequency_event step count (duration_s / dt_s) must be <= 10000"
            )
        if self.f_nadir_min_hz >= self.f_zenith_max_hz:
            raise ValueError("frequency_event.f_nadir_min_hz must be < f_zenith_max_hz")
        return self


class ColocatedIbrInput(BaseModel):
    """Co-located inverter-based resource entry for ESCR screening."""

    model_config = STRICT_SCHEMA_CONFIG

    p_mw: float = Field(..., ge=0.0, le=10_000.0)
    interaction_factor: float = Field(default=1.0, ge=0.0, le=1.0)


class WeakGridInput(BaseModel):
    """Optional weak-grid SCR / ESCR and fault-current screening configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    s_sc_mva: float = Field(..., gt=0.0, le=1_000_000.0)
    v_poc_kv: float = Field(default=20.0, gt=0.0, le=500.0)
    x_over_r_ratio: float = Field(default=5.0, gt=0.0, le=100.0)
    i_max_pu: float = Field(default=1.2, gt=0.0, le=5.0)
    colocated_ibrs: list[ColocatedIbrInput] = Field(default_factory=list, max_length=20)
    scr_weak_threshold: float = Field(default=2.0, gt=0.0, le=20.0)
    escr_critical_threshold: float = Field(default=1.5, gt=0.0, le=20.0)
    escr_target: float = Field(default=2.5, gt=0.0, le=20.0)
    h_vsm_target_s: float = Field(default=5.0, ge=0.0, le=30.0)
    delta_p_ref_mw: float | None = Field(default=None, ge=0.0, le=5000.0)


class GridFormingBessRequest(BaseModel):
    """Request payload for Grid-Forming BESS co-valuation & RfG 2.0 stability."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    prices_eur_per_mwh: list[float] = Field(..., min_length=4, max_length=720)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    p_rated_mw: float | None = Field(default=None, gt=0.0, le=5000.0)
    e_capacity_mwh: float | None = Field(default=None, gt=0.0, le=50_000.0)
    s_inv_mva: float | None = Field(default=None, gt=0.0, le=10_000.0)
    h_vsm_s: float = Field(default=5.0, ge=0.0, le=30.0)
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0)
    degradation_eur_per_mwh: float = Field(default=5.0, ge=0.0, le=500.0)
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.90, ge=0.0, le=1.0)
    soc_init: float = Field(default=0.50, ge=0.0, le=1.0)
    p_headroom_mw: float | None = Field(default=None, ge=0.0, le=5000.0)
    soc_reserve_lo: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_reserve_hi: float = Field(default=0.10, ge=0.0, le=1.0)
    gfm_tariff_eur_per_mw_h: float = Field(default=12.0, ge=0.0, le=10_000.0)
    gfm_tariff_eur_per_mvas_h: float = Field(default=1.5, ge=0.0, le=10_000.0)
    include_timeseries: bool = True
    frequency_event: FrequencyEventInput | None = None
    weak_grid: WeakGridInput | None = None

    @model_validator(mode="after")
    def _validate_bess_invariants(self) -> GridFormingBessRequest:
        if self.soc_min >= self.soc_max:
            raise ValueError(
                f"soc_min ({self.soc_min}) must be < soc_max ({self.soc_max})"
            )
        soc_lo_gfm = self.soc_min + self.soc_reserve_lo
        soc_hi_gfm = self.soc_max - self.soc_reserve_hi
        if soc_lo_gfm > soc_hi_gfm + 1e-12:
            raise ValueError(
                f"Reserved SoC band invalid: soc_min + soc_reserve_lo ({soc_lo_gfm}) "
                f"> soc_max - soc_reserve_hi ({soc_hi_gfm})"
            )
        if self.soc_init < soc_lo_gfm - 1e-12 or self.soc_init > soc_hi_gfm + 1e-12:
            raise ValueError(
                f"soc_init ({self.soc_init}) must lie within GFM reserved SoC band "
                f"[{soc_lo_gfm}, {soc_hi_gfm}]"
            )
        if (
            self.p_rated_mw is not None
            and self.s_inv_mva is not None
            and self.s_inv_mva < self.p_rated_mw
        ):
            raise ValueError(
                f"s_inv_mva ({self.s_inv_mva}) must be >= p_rated_mw ({self.p_rated_mw})"
            )
        if (
            self.p_rated_mw is not None
            and self.p_headroom_mw is not None
            and self.p_headroom_mw > self.p_rated_mw
        ):
            raise ValueError(
                f"p_headroom_mw ({self.p_headroom_mw}) must be <= p_rated_mw ({self.p_rated_mw})"
            )
        return self


class GridFormingBessResponse(BaseModel):
    """Response payload for Grid-Forming BESS co-valuation & RfG 2.0 stability."""

    model_config = ConfigDict(extra="forbid")

    n_steps: int
    dt_hours: float
    total_hours: float
    p_rated_mw: float
    e_capacity_mwh: float
    s_inv_mva: float
    h_vsm_s: float
    virtual_inertia_mvas: float
    p_headroom_mw: float
    p_available_arbitrage_mw: float
    soc_band_gfl: list[float]
    soc_band_gfm: list[float]
    e_reserve_lo_mwh: float
    e_reserve_hi_mwh: float
    gfl_arbitrage_revenue_eur: float
    gfm_arbitrage_revenue_eur: float
    gfm_power_service_revenue_eur: float
    gfm_inertia_service_revenue_eur: float
    gfm_stability_service_revenue_eur: float
    gfm_total_revenue_eur: float
    headroom_opportunity_cost_eur: float
    net_gfm_value_delta_eur: float
    breakeven_tariff_eur_per_mw_h: float | None = None
    breakeven_tariff_eur_per_mvas_h: float | None = None
    min_guaranteed_power_headroom_mw: float
    min_guaranteed_soc_reserve_lo: float
    min_guaranteed_soc_reserve_hi: float
    gfl_dispatch_summary: dict[str, Any]
    gfm_dispatch_summary: dict[str, Any]
    timeseries: dict[str, Any] | None = None
    frequency_event_comparison: dict[str, Any] | None = None
    weak_grid_screening: dict[str, Any] | None = None
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None


# ---------------------------------------------------------------------------
# 3. EU Core FBMC & 70% MinRAM Zonal Coupling (MW / EUR/MWh / mtu_hours)
# ---------------------------------------------------------------------------


class FbmcBidInput(BaseModel):
    """Single supply or demand bid block in a bidding zone."""

    model_config = STRICT_SCHEMA_CONFIG

    price_eur_mwh: float
    quantity_mw: float = Field(..., ge=0.0, le=1_000_000.0)
    bid_id: str | None = Field(default=None, min_length=1, max_length=64)


class FbmcZoneBidsInput(BaseModel):
    """Supply and demand bid curves for a single bidding zone."""

    model_config = STRICT_SCHEMA_CONFIG

    supply: list[FbmcBidInput] = Field(default_factory=list, max_length=50)
    demand: list[FbmcBidInput] = Field(default_factory=list, max_length=50)


class FbmcNpBoundsInput(BaseModel):
    """Optional net-position bounds (MW) for a bidding zone."""

    model_config = STRICT_SCHEMA_CONFIG

    np_min_mw: float | None = None
    np_max_mw: float | None = None

    @model_validator(mode="after")
    def _validate_bounds(self) -> FbmcNpBoundsInput:
        if (
            self.np_min_mw is not None
            and self.np_max_mw is not None
            and self.np_min_mw > self.np_max_mw
        ):
            raise ValueError(
                f"np_min_mw ({self.np_min_mw}) must be <= np_max_mw ({self.np_max_mw})"
            )
        return self


class FbmcCnecInput(BaseModel):
    """Critical Network Element with Contingency (CNEC) PTDF and RAM parameters."""

    model_config = STRICT_SCHEMA_CONFIG

    cnec_id: str = Field(..., min_length=1, max_length=64)
    ptdf: dict[str, float]
    f_max_mw: float | None = Field(default=None, gt=0.0, le=1_000_000.0)
    f_ref_mw: float = Field(default=0.0)
    frm_mw: float = Field(default=0.0, ge=0.0)
    fav_mw: float = Field(default=0.0)
    ram_mw: float | None = None
    presolved: bool = True

    @field_validator("cnec_id")
    @classmethod
    def _strip_cnec_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("cnec_id must not be blank")
        return stripped

    @model_validator(mode="after")
    def _validate_capacity_source(self) -> FbmcCnecInput:
        if self.f_max_mw is None and self.ram_mw is None:
            raise ValueError(
                f"CNEC {self.cnec_id!r} must provide f_max_mw or explicit ram_mw"
            )
        return self


class FbmcPeriodInput(BaseModel):
    """Single Market Time Unit (MTU) period input for FBMC simulation."""

    model_config = STRICT_SCHEMA_CONFIG

    period_id: str | int | None = None
    mtu_hours: float | None = Field(default=None, gt=0.0, le=24.0)
    zonal_bids: dict[str, FbmcZoneBidsInput]
    cnecs: list[FbmcCnecInput] | None = Field(default=None, max_length=50)
    np_bounds: dict[str, FbmcNpBoundsInput] | None = None


class FbmcZonalRequest(BaseModel):
    """Request payload for multi-period EU Core FBMC & 70% MinRAM coupling."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    zones: list[str] = Field(..., min_length=2, max_length=12)
    cnecs: list[FbmcCnecInput] = Field(default_factory=list, max_length=50)
    np_bounds: dict[str, FbmcNpBoundsInput] | None = None
    periods: list[FbmcPeriodInput] = Field(..., min_length=1, max_length=168)
    mtu_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    minram_fraction: float = Field(default=0.70, ge=0.0, le=1.0)
    price_floor_eur_mwh: float = Field(default=-500.0, ge=-10_000.0, le=10_000.0)
    price_cap_eur_mwh: float = Field(default=4000.0, ge=-10_000.0, le=50_000.0)
    include_period_details: bool = True
    include_bid_dispatch: bool = False

    @field_validator("zones")
    @classmethod
    def _validate_zones(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for idx, raw in enumerate(values):
            zone = raw.strip()
            if not zone:
                raise ValueError(f"zones[{idx}] must be a non-empty string")
            if zone in seen:
                raise ValueError(f"Duplicate zone_id: {zone!r}")
            seen.add(zone)
            cleaned.append(zone)
        return cleaned

    @model_validator(mode="after")
    def _validate_cross_references(self) -> FbmcZonalRequest:
        if self.price_floor_eur_mwh > self.price_cap_eur_mwh:
            raise ValueError(
                f"price_floor_eur_mwh ({self.price_floor_eur_mwh}) must be <= "
                f"price_cap_eur_mwh ({self.price_cap_eur_mwh})"
            )
        zone_set = set(self.zones)

        def _check_cnecs(cnecs: list[FbmcCnecInput], scope: str) -> None:
            seen_cnecs: set[str] = set()
            for cnec in cnecs:
                if cnec.cnec_id in seen_cnecs:
                    raise ValueError(f"Duplicate cnec_id in {scope}: {cnec.cnec_id!r}")
                seen_cnecs.add(cnec.cnec_id)
                for z_key in cnec.ptdf:
                    if z_key not in zone_set:
                        raise ValueError(
                            f"CNEC {cnec.cnec_id!r} ptdf references unknown zone: {z_key!r}"
                        )

        _check_cnecs(self.cnecs, "top-level cnecs")

        if self.np_bounds is not None:
            for z_key in self.np_bounds:
                if z_key not in zone_set:
                    raise ValueError(f"np_bounds references unknown zone_id: {z_key!r}")

        for p_idx, period in enumerate(self.periods):
            for z_key in period.zonal_bids:
                if z_key not in zone_set:
                    raise ValueError(
                        f"periods[{p_idx}].zonal_bids references unknown zone_id: {z_key!r}"
                    )
            if period.cnecs is not None:
                _check_cnecs(period.cnecs, f"periods[{p_idx}].cnecs")
            if period.np_bounds is not None:
                for z_key in period.np_bounds:
                    if z_key not in zone_set:
                        raise ValueError(
                            f"periods[{p_idx}].np_bounds references unknown zone_id: {z_key!r}"
                        )
        return self


class FbmcZonalResponse(BaseModel):
    """Response payload for multi-period EU Core FBMC & 70% MinRAM coupling."""

    model_config = ConfigDict(extra="forbid")

    period_count: int
    feasible_fbmc_periods: int
    infeasible_fbmc_periods: int
    iteration_limit_fbmc_periods: int
    feasible_minram70_periods: int
    infeasible_minram70_periods: int
    iteration_limit_minram70_periods: int
    total_mtu_hours: float
    isolated_kpis: dict[str, Any]
    fbmc_kpis: dict[str, Any]
    minram70_kpis: dict[str, Any]
    baseline_deltas: dict[str, Any]
    minram_compliance: dict[str, Any]
    periods: list[dict[str, Any]]
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None
