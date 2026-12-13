"""Pydantic v2 request and response schemas for Transport Hubs Studio.

Covers three electrified transport-hub calculation modules:
1. Port cold-ironing OPS microgrid (ISO/IEC/IEEE 80005 + FuelEU Maritime)
2. Airport eGSE & regional electric aircraft turnaround microgrid
3. Rail / metro regenerative braking wayside ESS (EN 50163)
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STRICT_SCHEMA_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)


def _validate_series_length(
    value: float | list[float] | None,
    expected_len: int,
    field_name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> None:
    """Validate optional scalar-or-series inputs for length, finiteness, and bounds."""
    if value is None:
        return
    values = value if isinstance(value, list) else [value]
    if isinstance(value, list) and len(value) != expected_len:
        raise ValueError(
            f"{field_name} length ({len(value)}) must match horizon ({expected_len})"
        )
    for idx, item in enumerate(values):
        if not math.isfinite(item):
            raise ValueError(f"{field_name}[{idx}] must be finite")
        if strictly_positive and item <= 0.0:
            raise ValueError(f"{field_name}[{idx}] must be > 0")
        if min_value is not None and item < min_value:
            raise ValueError(f"{field_name}[{idx}] must be >= {min_value}")
        if max_value is not None and item > max_value:
            raise ValueError(f"{field_name}[{idx}] must be <= {max_value}")


# ---------------------------------------------------------------------------
# 1. Port Cold-Ironing OPS Microgrid (ISO/IEC/IEEE 80005 + FuelEU Maritime)
# ---------------------------------------------------------------------------


class PortBerthSpec(BaseModel):
    """Berth shore-power connection specification."""

    model_config = STRICT_SCHEMA_CONFIG

    berth_id: str = Field(..., min_length=1, max_length=64)
    ops_type: Literal["hvsc_6_6kv", "hvsc_11kv", "lvsc", "none"]
    max_power_kw: float = Field(..., ge=0.0)
    grid_frequency_hz: Literal[50, 60] = 50
    transformer_efficiency: float = Field(default=0.98, gt=0.0, le=1.0)
    sfc_efficiency: float = Field(default=0.96, gt=0.0, le=1.0)
    standby_loss_kw: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_ops_power_consistency(self) -> PortBerthSpec:
        if not self.berth_id.strip():
            raise ValueError("berth_id must not be blank")
        if self.ops_type == "none":
            if self.max_power_kw != 0.0:
                raise ValueError("max_power_kw must be 0.0 when ops_type == 'none'")
            if self.standby_loss_kw != 0.0:
                raise ValueError("standby_loss_kw must be 0.0 when ops_type == 'none'")
        elif self.max_power_kw <= 0.0:
            raise ValueError("max_power_kw must be > 0.0 when ops_type != 'none'")
        return self


class PortVesselCallSpec(BaseModel):
    """Vessel port-call schedule and auxiliary electrical load."""

    model_config = STRICT_SCHEMA_CONFIG

    call_id: str = Field(..., min_length=1, max_length=64)
    berth_id: str = Field(..., min_length=1, max_length=64)
    vessel_type: Literal["container", "passenger", "roro", "tanker", "bulk", "other"]
    gross_tonnage: float = Field(..., gt=0.0)
    arrival_step: int = Field(..., ge=0)
    departure_step: int = Field(..., ge=1)
    berth_load_kw: float = Field(..., ge=0.0)
    vessel_frequency_hz: Literal[50, 60] = 60
    ops_ready: bool = True
    connect_steps: int = Field(default=0, ge=0)
    disconnect_steps: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_call_window(self) -> PortVesselCallSpec:
        if not self.call_id.strip():
            raise ValueError("call_id must not be blank")
        if self.arrival_step >= self.departure_step:
            raise ValueError(
                f"call {self.call_id!r}: arrival_step ({self.arrival_step}) "
                f"must be < departure_step ({self.departure_step})"
            )
        stay_steps = self.departure_step - self.arrival_step
        if self.connect_steps + self.disconnect_steps > stay_steps:
            raise ValueError(
                f"call {self.call_id!r}: connect_steps + disconnect_steps "
                f"exceeds stay length ({stay_steps})"
            )
        return self


class PortBessSpec(BaseModel):
    """Shore-side battery energy storage specification for port OPS microgrid."""

    model_config = STRICT_SCHEMA_CONFIG

    capacity_kwh: float = Field(default=0.0, ge=0.0)
    max_charge_kw: float = Field(default=0.0, ge=0.0)
    max_discharge_kw: float = Field(default=0.0, ge=0.0)
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0)
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.90, ge=0.0, le=1.0)
    soc_init: float = Field(default=0.50, ge=0.0, le=1.0)
    peak_shave_target_kw: float | None = Field(default=None, ge=0.0)
    charge_price_threshold_eur_per_kwh: float | None = None
    discharge_price_threshold_eur_per_kwh: float | None = None

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> PortBessSpec:
        if not (self.soc_min <= self.soc_init <= self.soc_max):
            raise ValueError(
                f"BESS SoC must satisfy soc_min ({self.soc_min}) <= "
                f"soc_init ({self.soc_init}) <= soc_max ({self.soc_max})"
            )
        return self


class PortColdIroningRequest(BaseModel):
    """Request payload for port cold-ironing OPS microgrid simulation."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    horizon_steps: int = Field(..., ge=4, le=720)
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    substation_limit_kw: float = Field(..., ge=0.0)
    berths: list[PortBerthSpec] = Field(..., min_length=1, max_length=64)
    vessel_calls: list[PortVesselCallSpec] = Field(default_factory=list, max_length=256)
    pv_generation_kw: float | list[float] | None = None
    bess: PortBessSpec | None = None
    electricity_price_eur_per_kwh: float | list[float] | None = None
    export_price_eur_per_kwh: float | list[float] | None = None
    grid_co2_kg_per_kwh: float | list[float] | None = None
    allow_grid_export: bool = True
    export_limit_kw: float | None = Field(default=None, ge=0.0)
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    diesel_price_eur_per_l: float = Field(default=0.90, ge=0.0)
    carbon_price_eur_per_tonne: float = Field(default=75.0, ge=0.0)
    fueleu_penalty_eur_per_kwh: float = Field(default=1.50, ge=0.0)
    fueleu_min_gross_tonnage: float = Field(default=5000.0, gt=0.0)
    fueleu_min_stay_hours: float = Field(default=2.0, ge=0.0)
    round_up_non_compliant_hours: bool = False
    include_timeseries: bool = True

    @model_validator(mode="after")
    def _validate_port_schedule(self) -> PortColdIroningRequest:
        n = self.horizon_steps
        berth_ids: set[str] = set()
        for berth in self.berths:
            if berth.berth_id in berth_ids:
                raise ValueError(f"Duplicate berth_id {berth.berth_id!r}")
            berth_ids.add(berth.berth_id)

        seen_calls: set[str] = set()
        by_berth: dict[str, list[PortVesselCallSpec]] = {}
        for call in self.vessel_calls:
            if call.call_id in seen_calls:
                raise ValueError(f"Duplicate call_id {call.call_id!r}")
            seen_calls.add(call.call_id)
            if call.berth_id not in berth_ids:
                raise ValueError(
                    f"vessel_call {call.call_id!r} references unknown berth_id {call.berth_id!r}"
                )
            if call.departure_step > n:
                raise ValueError(
                    f"vessel_call {call.call_id!r} departure_step ({call.departure_step}) "
                    f"exceeds horizon_steps ({n})"
                )
            by_berth.setdefault(call.berth_id, []).append(call)

        for bid, berth_calls in by_berth.items():
            ordered = sorted(
                berth_calls, key=lambda c: (c.arrival_step, c.departure_step)
            )
            for prev, curr in zip(ordered, ordered[1:], strict=False):
                if curr.arrival_step < prev.departure_step:
                    raise ValueError(
                        f"Overlapping vessel calls on berth {bid!r}: "
                        f"{prev.call_id!r} [{prev.arrival_step}, {prev.departure_step}) "
                        f"overlaps {curr.call_id!r} [{curr.arrival_step}, {curr.departure_step})"
                    )

        _validate_series_length(
            self.pv_generation_kw, n, "pv_generation_kw", min_value=0.0
        )
        _validate_series_length(
            self.electricity_price_eur_per_kwh, n, "electricity_price_eur_per_kwh"
        )
        _validate_series_length(
            self.export_price_eur_per_kwh, n, "export_price_eur_per_kwh"
        )
        _validate_series_length(
            self.grid_co2_kg_per_kwh, n, "grid_co2_kg_per_kwh", min_value=0.0
        )
        return self


class PortColdIroningResponse(BaseModel):
    """Response payload for port cold-ironing OPS microgrid simulation."""

    hydrated_from_environment: dict[str, Any] | None = None
    horizon_steps: int
    step_hours: float
    horizon_hours: float
    substation_limit_kw: float
    effective_peak_shave_target_kw: float | None = None
    energy_summary: dict[str, Any]
    fueleu_maritime: dict[str, Any]
    emissions: dict[str, Any]
    financials: dict[str, Any]
    berth_summaries: list[dict[str, Any]]
    call_results: list[dict[str, Any]]
    timeseries: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# 2. Airport eGSE & Electric Aircraft Turnaround Microgrid
# ---------------------------------------------------------------------------


class AirportTurnaroundSpec(BaseModel):
    """Aircraft gate turnaround specification (GPU, PCA, and optional e-aircraft charging)."""

    model_config = STRICT_SCHEMA_CONFIG

    flight_id: str = Field(..., min_length=1, max_length=64)
    aircraft_class: Literal[
        "narrow_body", "wide_body", "regional_turboprop", "regional_electric"
    ] = "narrow_body"
    t_arr: int = Field(..., ge=0)
    t_dep: int = Field(..., ge=1)
    gpu_kw: float | None = Field(default=None, ge=0.0)
    pca_enabled: bool = True
    pca_vent_kw: float | None = Field(default=None, ge=0.0)
    pca_cool_slope_kw_per_c: float | None = Field(default=None, ge=0.0)
    pca_heat_slope_kw_per_c: float | None = Field(default=None, ge=0.0)
    pca_cool_setpoint_c: float | None = None
    pca_heat_setpoint_c: float | None = None
    pca_cop_cool: float | None = Field(default=None, gt=0.0)
    pca_cop_heat: float | None = Field(default=None, gt=0.0)
    pca_max_kw: float | None = Field(default=None, ge=0.0)
    apu_fuel_kg_per_hour: float | None = Field(default=None, ge=0.0)
    energy_kwh: float = Field(default=0.0, ge=0.0)
    p_max_kw: float = Field(default=0.0, ge=0.0)
    charge_efficiency: float = Field(default=0.94, gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_turnaround(self) -> AirportTurnaroundSpec:
        if not self.flight_id.strip():
            raise ValueError("flight_id must not be blank")
        if self.t_arr >= self.t_dep:
            raise ValueError(
                f"turnaround {self.flight_id!r}: t_arr ({self.t_arr}) must be < t_dep ({self.t_dep})"
            )
        heat_sp = 16.0 if self.pca_heat_setpoint_c is None else self.pca_heat_setpoint_c
        cool_sp = 22.0 if self.pca_cool_setpoint_c is None else self.pca_cool_setpoint_c
        if heat_sp > cool_sp:
            raise ValueError(
                f"turnaround {self.flight_id!r}: pca_heat_setpoint_c ({heat_sp}) "
                f"cannot exceed pca_cool_setpoint_c ({cool_sp})"
            )
        return self


class AirportEgseSessionSpec(BaseModel):
    """Shiftable electric ground support equipment (eGSE) charging / V2G session."""

    model_config = STRICT_SCHEMA_CONFIG

    session_id: str = Field(..., min_length=1, max_length=64)
    equipment_type: Literal[
        "baggage_tractor",
        "pushback_tug",
        "belt_loader",
        "catering_truck",
        "fuel_hydrant_truck",
        "passenger_stair",
    ] = "baggage_tractor"
    t_arr: int = Field(..., ge=0)
    t_dep: int = Field(..., ge=1)
    battery_capacity_kwh: float = Field(..., gt=0.0)
    soc_min: float = Field(default=0.15, ge=0.0, le=1.0)
    soc_max: float = Field(default=1.0, ge=0.0, le=1.0)
    soc_init: float = Field(..., ge=0.0, le=1.0)
    soc_target: float = Field(..., ge=0.0, le=1.0)
    v2g_enabled: bool = False
    p_charge_max_kw: float = Field(..., ge=0.0)
    p_discharge_max_kw: float | None = Field(default=None, ge=0.0)
    charge_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    degradation_eur_per_kwh: float = Field(default=0.02, ge=0.0)
    diesel_equiv_l_per_kwh: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _validate_egse_session(self) -> AirportEgseSessionSpec:
        if not self.session_id.strip():
            raise ValueError("session_id must not be blank")
        if self.t_arr >= self.t_dep:
            raise ValueError(
                f"egse_session {self.session_id!r}: t_arr ({self.t_arr}) must be < t_dep ({self.t_dep})"
            )
        if self.soc_min > self.soc_max:
            raise ValueError(
                f"egse_session {self.session_id!r}: soc_min ({self.soc_min}) > soc_max ({self.soc_max})"
            )
        if self.v2g_enabled:
            if not (self.soc_min <= self.soc_init <= self.soc_max):
                raise ValueError(
                    f"egse_session {self.session_id!r}: soc_init ({self.soc_init}) must lie in "
                    f"[{self.soc_min}, {self.soc_max}] when v2g_enabled is True"
                )
            if not (self.soc_min <= self.soc_target <= self.soc_max):
                raise ValueError(
                    f"egse_session {self.session_id!r}: soc_target ({self.soc_target}) must lie in "
                    f"[{self.soc_min}, {self.soc_max}] when v2g_enabled is True"
                )
        elif self.soc_target < self.soc_init:
            raise ValueError(
                f"egse_session {self.session_id!r}: soc_target ({self.soc_target}) cannot be "
                f"below soc_init ({self.soc_init}) when v2g_enabled is False"
            )
        return self


class AirportAircraftChargingSessionSpec(BaseModel):
    """Explicit regional electric aircraft fast-charging session."""

    model_config = STRICT_SCHEMA_CONFIG

    session_id: str = Field(..., min_length=1, max_length=64)
    t_arr: int = Field(..., ge=0)
    t_dep: int = Field(..., ge=1)
    energy_kwh: float = Field(..., ge=0.0)
    p_max_kw: float = Field(..., ge=0.0)
    charge_efficiency: float = Field(default=0.94, gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_window(self) -> AirportAircraftChargingSessionSpec:
        if not self.session_id.strip():
            raise ValueError("session_id must not be blank")
        if self.t_arr >= self.t_dep:
            raise ValueError(
                f"aircraft session {self.session_id!r}: t_arr ({self.t_arr}) must be < t_dep ({self.t_dep})"
            )
        return self


class AirportBessSpec(BaseModel):
    """Airport microgrid BESS configuration."""

    model_config = STRICT_SCHEMA_CONFIG

    capacity_kwh: float = Field(default=0.0, ge=0.0)
    p_charge_max_kw: float = Field(default=0.0, ge=0.0)
    p_discharge_max_kw: float = Field(default=0.0, ge=0.0)
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.95, ge=0.0, le=1.0)
    emergency_reserve_soc: float = Field(default=0.0, ge=0.0, le=1.0)
    soc_init: float = Field(default=0.50, ge=0.0, le=1.0)
    soc_terminal_min: float | None = Field(default=None, ge=0.0, le=1.0)
    soc_terminal_max: float | None = Field(default=None, ge=0.0, le=1.0)
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0)
    self_discharge_per_hour: float = Field(default=0.0, ge=0.0, lt=1.0)
    degradation_eur_per_kwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_bess_bounds(self) -> AirportBessSpec:
        if self.soc_min > self.soc_max:
            raise ValueError(
                f"soc_min ({self.soc_min}) cannot exceed soc_max ({self.soc_max})"
            )
        effective_min = max(self.soc_min, self.emergency_reserve_soc)
        if effective_min > self.soc_max:
            raise ValueError(
                f"max(soc_min, emergency_reserve_soc) ({effective_min}) exceeds soc_max ({self.soc_max})"
            )
        if self.capacity_kwh > 0.0 and not (
            effective_min <= self.soc_init <= self.soc_max
        ):
            raise ValueError(
                f"soc_init ({self.soc_init}) must lie in [{effective_min}, {self.soc_max}]"
            )
        term_min = (
            effective_min if self.soc_terminal_min is None else self.soc_terminal_min
        )
        term_max = (
            self.soc_max if self.soc_terminal_max is None else self.soc_terminal_max
        )
        if term_min < effective_min or term_max > self.soc_max:
            raise ValueError(
                f"terminal SoC bounds [{term_min}, {term_max}] must lie inside [{effective_min}, {self.soc_max}]"
            )
        if term_min > term_max:
            raise ValueError(
                f"soc_terminal_min ({term_min}) cannot exceed soc_terminal_max ({term_max})"
            )
        return self


class AirportEgseRequest(BaseModel):
    """Request payload for airport eGSE & electric aircraft microgrid simulation."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    import_prices_eur_per_kwh: list[float] = Field(..., min_length=4, max_length=720)
    export_prices_eur_per_kwh: list[float] | None = None
    export_price_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    dt_hours: float | list[float] = 1.0
    ambient_temp_c: float | list[float] = 15.0
    pv_generation_kw: float | list[float] | None = None
    terminal_base_load_kw: float | list[float] = 0.0
    grid_co2_kg_per_kwh: float | list[float] | None = None
    turnarounds: list[AirportTurnaroundSpec] = Field(
        default_factory=list, max_length=256
    )
    egse_sessions: list[AirportEgseSessionSpec] = Field(
        default_factory=list, max_length=256
    )
    aircraft_charging_sessions: list[AirportAircraftChargingSessionSpec] = Field(
        default_factory=list, max_length=128
    )
    bess: AirportBessSpec | None = None
    feeder_import_limit_kw: float | list[float] | None = None
    feeder_export_limit_kw: float | list[float] | None = None
    peak_demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    existing_peak_kw: float = Field(default=0.0, ge=0.0)
    allow_unserved_energy: bool = False
    jet_a1_co2_kg_per_kg: float = Field(default=3.16, ge=0.0)
    diesel_co2_kg_per_liter: float = Field(default=2.68, ge=0.0)

    @model_validator(mode="after")
    def _validate_airport_series_and_windows(self) -> AirportEgseRequest:
        n = len(self.import_prices_eur_per_kwh)
        _validate_series_length(
            self.import_prices_eur_per_kwh, n, "import_prices_eur_per_kwh"
        )
        _validate_series_length(
            self.export_prices_eur_per_kwh, n, "export_prices_eur_per_kwh"
        )
        _validate_series_length(
            self.dt_hours, n, "dt_hours", strictly_positive=True, max_value=24.0
        )
        _validate_series_length(self.ambient_temp_c, n, "ambient_temp_c")
        _validate_series_length(
            self.pv_generation_kw, n, "pv_generation_kw", min_value=0.0
        )
        _validate_series_length(
            self.terminal_base_load_kw, n, "terminal_base_load_kw", min_value=0.0
        )
        _validate_series_length(
            self.grid_co2_kg_per_kwh, n, "grid_co2_kg_per_kwh", min_value=0.0
        )
        _validate_series_length(
            self.feeder_import_limit_kw, n, "feeder_import_limit_kw", min_value=0.0
        )
        _validate_series_length(
            self.feeder_export_limit_kw, n, "feeder_export_limit_kw", min_value=0.0
        )

        dt_series = (
            self.dt_hours if isinstance(self.dt_hours, list) else [self.dt_hours] * n
        )

        for t_turn in self.turnarounds:
            if t_turn.t_dep > n:
                raise ValueError(
                    f"turnaround {t_turn.flight_id!r}: t_dep ({t_turn.t_dep}) exceeds horizon ({n})"
                )
            if not self.allow_unserved_energy and t_turn.energy_kwh > 0.0:
                window_h = math.fsum(dt_series[t_turn.t_arr : t_turn.t_dep])
                max_deliv = t_turn.p_max_kw * t_turn.charge_efficiency * window_h
                if t_turn.energy_kwh > max_deliv + 1e-9:
                    raise ValueError(
                        f"turnaround {t_turn.flight_id!r} deadline infeasible: "
                        f"required {t_turn.energy_kwh:.2f} kWh exceeds max deliverable {max_deliv:.2f} kWh"
                    )

        for sess in self.egse_sessions:
            if sess.t_dep > n:
                raise ValueError(
                    f"egse_session {sess.session_id!r}: t_dep ({sess.t_dep}) exceeds horizon ({n})"
                )
            if not self.allow_unserved_energy:
                req_kwh = max(
                    0.0, (sess.soc_target - sess.soc_init) * sess.battery_capacity_kwh
                )
                window_h = math.fsum(dt_series[sess.t_arr : sess.t_dep])
                max_deliv = sess.p_charge_max_kw * sess.charge_efficiency * window_h
                if req_kwh > max_deliv + 1e-9:
                    raise ValueError(
                        f"egse_session {sess.session_id!r} deadline infeasible: "
                        f"required {req_kwh:.2f} kWh exceeds max deliverable {max_deliv:.2f} kWh"
                    )

        for ac_sess in self.aircraft_charging_sessions:
            if ac_sess.t_dep > n:
                raise ValueError(
                    f"aircraft_charging_session {ac_sess.session_id!r}: "
                    f"t_dep ({ac_sess.t_dep}) exceeds horizon ({n})"
                )
            if not self.allow_unserved_energy:
                window_h = math.fsum(dt_series[ac_sess.t_arr : ac_sess.t_dep])
                max_deliv = ac_sess.p_max_kw * ac_sess.charge_efficiency * window_h
                if ac_sess.energy_kwh > max_deliv + 1e-9:
                    raise ValueError(
                        f"aircraft_charging_session {ac_sess.session_id!r} deadline infeasible: "
                        f"required {ac_sess.energy_kwh:.2f} kWh exceeds max deliverable {max_deliv:.2f} kWh"
                    )

        return self


class AirportEgseResponse(BaseModel):
    """Response payload for airport eGSE microgrid simulation."""

    hydrated_from_environment: dict[str, Any] | None = None
    baseline: dict[str, Any]
    flexible: dict[str, Any]
    kpis: dict[str, Any]
    apron_loads: dict[str, Any]
    profiles: dict[str, Any]


# ---------------------------------------------------------------------------
# 3. Rail / Metro Regenerative Braking Wayside ESS (EN 50163)
# ---------------------------------------------------------------------------


class RailRegenEssRequest(BaseModel):
    """Request payload for EN 50163 rail regenerative braking & wayside ESS dispatch."""

    model_config = STRICT_SCHEMA_CONFIG

    environment_id: int | None = Field(default=None, ge=1)
    traction_demand_kw: list[float] = Field(..., min_length=4, max_length=720)
    regen_braking_kw: list[float] = Field(..., min_length=4, max_length=720)
    import_price_eur_per_kwh: float | list[float]
    export_price_eur_per_kwh: float | list[float] = 0.0
    pv_kw: float | list[float] | None = None
    receptivity_fraction: float | list[float] = 0.5
    step_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    nominal_voltage_v: float = Field(default=1500.0, gt=0.0)
    eta_rectifier: float = Field(default=0.96, gt=0.0, le=1.0)
    reversible_substation: bool = False
    eta_inverter: float = Field(default=0.95, gt=0.0, le=1.0)
    substation_import_limit_kw: float | None = Field(default=None, ge=0.0)
    grid_export_limit_kw: float | None = Field(default=None, ge=0.0)
    capacity_kwh: float = Field(default=0.0, ge=0.0)
    p_charge_max_kw: float = Field(default=0.0, ge=0.0)
    p_discharge_max_kw: float = Field(default=0.0, ge=0.0)
    eta_charge: float = Field(default=0.95, gt=0.0, le=1.0)
    eta_discharge: float = Field(default=0.95, gt=0.0, le=1.0)
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.90, ge=0.0, le=1.0)
    soc_init: float = Field(default=0.50, ge=0.0, le=1.0)
    standby_loss_kw: float = Field(default=0.0, ge=0.0)
    enforce_terminal_soc: bool = True
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    billing_period_steps: int | None = Field(default=None, ge=1)
    emission_factor_kg_per_kwh: float | list[float] | None = None

    @model_validator(mode="after")
    def _validate_rail_inputs(self) -> RailRegenEssRequest:
        n = len(self.traction_demand_kw)
        _validate_series_length(
            self.traction_demand_kw, n, "traction_demand_kw", min_value=0.0
        )
        _validate_series_length(
            self.regen_braking_kw, n, "regen_braking_kw", min_value=0.0
        )
        _validate_series_length(
            self.import_price_eur_per_kwh, n, "import_price_eur_per_kwh"
        )
        _validate_series_length(
            self.export_price_eur_per_kwh, n, "export_price_eur_per_kwh"
        )
        _validate_series_length(self.pv_kw, n, "pv_kw", min_value=0.0)
        _validate_series_length(
            self.receptivity_fraction,
            n,
            "receptivity_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        _validate_series_length(
            self.emission_factor_kg_per_kwh,
            n,
            "emission_factor_kg_per_kwh",
            min_value=0.0,
        )
        if not (self.soc_min <= self.soc_init <= self.soc_max):
            raise ValueError(
                f"ESS SoC must satisfy soc_min ({self.soc_min}) <= "
                f"soc_init ({self.soc_init}) <= soc_max ({self.soc_max})"
            )
        return self


class RailRegenEssResponse(BaseModel):
    """Response payload for rail regenerative braking & wayside ESS dispatch."""

    hydrated_from_environment: dict[str, Any] | None = None
    horizon_steps: int
    step_hours: float
    nominal_voltage_v: float
    reversible_substation: bool
    enforce_terminal_soc: bool
    timeseries: dict[str, Any]
    baseline_no_ess: dict[str, Any]
    kpis: dict[str, Any]
    conservation: dict[str, Any]
