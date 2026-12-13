"""Pydantic v2 request and response schemas for the Grid Code & VVO workbench.

Covers:
1. Unbalanced 3-phase 4-wire LV power flow & active phase-balancing dispatch.
2. Multi-period discrete OLTC + IEEE 1547 / EN 50549 Volt-Var Optimization.
3. End-to-end EN 50549-1 / EU 2016/631 / EN 50160 / IEC 60076-7 compliance.
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import (
    FiniteFloat,
    NonBlankStr,
    NonNegativeFiniteFloat,
)

_STRICT_EXTRA_FORBID_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

_MAX_HORIZON_STEPS = 720
_MIN_TIMESERIES_STEPS = 4
_MAX_BUSES = 64
_MAX_BRANCHES = 63
_MAX_INVERTERS = 32


def _validate_positive_float_or_series(
    value: float | list[float],
    field_name: str,
    expected_len: int | None = None,
) -> float | list[float]:
    if isinstance(value, list):
        if len(value) < _MIN_TIMESERIES_STEPS or len(value) > _MAX_HORIZON_STEPS:
            raise ValueError(
                f"{field_name} series length must be between "
                f"{_MIN_TIMESERIES_STEPS} and {_MAX_HORIZON_STEPS}"
            )
        if expected_len is not None and len(value) != expected_len:
            raise ValueError(
                f"{field_name} length ({len(value)}) must match horizon ({expected_len})"
            )
        for idx, item in enumerate(value):
            if not math.isfinite(item) or item <= 0.0:
                raise ValueError(
                    f"{field_name}[{idx}] must be a finite positive number"
                )
        return value
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"{field_name} must be a finite positive number")
    return value


def _validate_non_negative_float_or_series(
    value: float | list[float],
    field_name: str,
    expected_len: int | None = None,
) -> float | list[float]:
    if isinstance(value, list):
        if len(value) < _MIN_TIMESERIES_STEPS or len(value) > _MAX_HORIZON_STEPS:
            raise ValueError(
                f"{field_name} series length must be between "
                f"{_MIN_TIMESERIES_STEPS} and {_MAX_HORIZON_STEPS}"
            )
        if expected_len is not None and len(value) != expected_len:
            raise ValueError(
                f"{field_name} length ({len(value)}) must match horizon ({expected_len})"
            )
        for idx, item in enumerate(value):
            if not math.isfinite(item) or item < 0.0:
                raise ValueError(
                    f"{field_name}[{idx}] must be a finite non-negative number"
                )
        return value
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{field_name} must be a finite non-negative number")
    return value


def _validate_finite_float_or_series(
    value: float | list[float],
    field_name: str,
    expected_len: int | None = None,
    min_value: float | None = None,
) -> float | list[float]:
    if isinstance(value, list):
        if len(value) < _MIN_TIMESERIES_STEPS or len(value) > _MAX_HORIZON_STEPS:
            raise ValueError(
                f"{field_name} series length must be between "
                f"{_MIN_TIMESERIES_STEPS} and {_MAX_HORIZON_STEPS}"
            )
        if expected_len is not None and len(value) != expected_len:
            raise ValueError(
                f"{field_name} length ({len(value)}) must match horizon ({expected_len})"
            )
        for idx, item in enumerate(value):
            if not math.isfinite(item):
                raise ValueError(f"{field_name}[{idx}] must be a finite number")
            if min_value is not None and item < min_value:
                raise ValueError(f"{field_name}[{idx}] must be >= {min_value}")
        return value
    if not math.isfinite(value):
        raise ValueError(f"{field_name} must be a finite number")
    if min_value is not None and value < min_value:
        raise ValueError(f"{field_name} must be >= {min_value}")
    return value


class EnvironmentHydrationMetadata(BaseModel):
    """Provenance record for parameters hydrated from an owned DB environment."""

    environment_id: int
    environment_name: str
    country: str
    lec_transformer_capacity_kw: float | None = None
    total_solar_pv_kw: float = 0.0
    total_battery_power_kw: float = 0.0
    total_battery_storage_kwh: float = 0.0
    applied_fields: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Three-Phase Unbalanced LV Power Flow & Active Phase Balancing
# ---------------------------------------------------------------------------


class ThreePhaseBusInput(BaseModel):
    """Single 4-wire LV bus with per-phase active/reactive demand (kW / kvar)."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    bus_id: int = Field(ge=0)
    p_a_kw: FiniteFloat = 0.0
    p_b_kw: FiniteFloat = 0.0
    p_c_kw: FiniteFloat = 0.0
    q_a_kvar: FiniteFloat = 0.0
    q_b_kvar: FiniteFloat = 0.0
    q_c_kvar: FiniteFloat = 0.0
    zip_z: NonNegativeFiniteFloat | None = None
    zip_i: NonNegativeFiniteFloat | None = None
    zip_p: NonNegativeFiniteFloat | None = None
    zip_q_z: NonNegativeFiniteFloat | None = None
    zip_q_i: NonNegativeFiniteFloat | None = None
    zip_q_p: NonNegativeFiniteFloat | None = None
    g_shunt_a_s: NonNegativeFiniteFloat = 0.0
    b_shunt_a_s: FiniteFloat = 0.0
    g_shunt_b_s: NonNegativeFiniteFloat = 0.0
    b_shunt_b_s: FiniteFloat = 0.0
    g_shunt_c_s: NonNegativeFiniteFloat = 0.0
    b_shunt_c_s: FiniteFloat = 0.0


class ThreePhaseBranchInput(BaseModel):
    """Radial 4-wire LV branch specified via positive/zero-sequence per-km impedance."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    branch_id: NonBlankStr | None = None
    from_bus: int = Field(ge=0)
    to_bus: int = Field(ge=0)
    r1_ohm_per_km: NonNegativeFiniteFloat
    x1_ohm_per_km: NonNegativeFiniteFloat
    r0_ohm_per_km: NonNegativeFiniteFloat
    x0_ohm_per_km: NonNegativeFiniteFloat
    length_km: float = Field(gt=0.0, allow_inf_nan=False)
    phase_ampacity_a: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    neutral_ampacity_a: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)


class ThreePhaseInverterInput(BaseModel):
    """Controllable 3-phase phase-balancing inverter or BESS unit."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    inverter_id: NonBlankStr
    bus_id: int = Field(ge=0)
    s_max_phase_kva: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    s_max_total_kva: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    mode: Literal["phase_shifter", "bess", "pv_bess"] = "phase_shifter"
    balance_reactive: bool = True
    zero_net_active_power: bool | None = None
    p_net_target_kw: FiniteFloat | list[FiniteFloat] = 0.0
    energy_capacity_kwh: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    soc_init_kwh: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    soc_min_kwh: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    soc_max_kwh: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    eta_charge: float | None = Field(default=None, gt=0.0, le=1.0, allow_inf_nan=False)
    eta_discharge: float | None = Field(
        default=None, gt=0.0, le=1.0, allow_inf_nan=False
    )

    @model_validator(mode="after")
    def _validate_target_series(self) -> ThreePhaseInverterInput:
        if isinstance(self.p_net_target_kw, list):
            if (
                len(self.p_net_target_kw) < _MIN_TIMESERIES_STEPS
                or len(self.p_net_target_kw) > _MAX_HORIZON_STEPS
            ):
                raise ValueError(
                    "p_net_target_kw series length must be between "
                    f"{_MIN_TIMESERIES_STEPS} and {_MAX_HORIZON_STEPS}"
                )
        return self


class ThreePhaseBusProfileInput(BaseModel):
    """Optional per-phase time-series arrays (kW / kvar) for one bus."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    p_a_kw: list[FiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    p_b_kw: list[FiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    p_c_kw: list[FiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    q_a_kvar: list[FiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    q_b_kvar: list[FiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    q_c_kvar: list[FiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    pv_a_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    pv_b_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    pv_c_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )


class ThreePhaseUnbalancedRequest(BaseModel):
    """Request payload for 3-phase unbalanced LV power flow & active balancing."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    base_kv_ll: float = Field(default=0.4, gt=0.0, allow_inf_nan=False)
    slack_bus_id: int = Field(default=0, ge=0)
    slack_voltage_pu: float = Field(default=1.0, gt=0.5, le=1.5, allow_inf_nan=False)
    v_min_pu: float = Field(default=0.90, gt=0.5, le=1.2, allow_inf_nan=False)
    v_max_pu: float = Field(default=1.10, gt=0.8, le=1.5, allow_inf_nan=False)
    vuf_limit_pct: float = Field(default=2.0, ge=0.0, le=20.0, allow_inf_nan=False)
    tolerance_pu: float = Field(default=1e-6, gt=0.0, le=1e-2, allow_inf_nan=False)
    max_iterations: int = Field(default=100, ge=1, le=500)
    default_phase_ampacity_a: float | None = Field(
        default=None, gt=0.0, allow_inf_nan=False
    )
    default_neutral_ampacity_a: float | None = Field(
        default=None, gt=0.0, allow_inf_nan=False
    )
    buses: list[ThreePhaseBusInput] = Field(min_length=2, max_length=_MAX_BUSES)
    branches: list[ThreePhaseBranchInput] = Field(
        min_length=1, max_length=_MAX_BRANCHES
    )
    inverters: list[ThreePhaseInverterInput] = Field(
        default_factory=list, max_length=_MAX_INVERTERS
    )
    profiles: dict[str, ThreePhaseBusProfileInput] | None = None
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0, allow_inf_nan=False)
    include_step_details: bool = False

    @model_validator(mode="after")
    def _validate_limits(self) -> ThreePhaseUnbalancedRequest:
        if self.v_min_pu >= self.v_max_pu:
            raise ValueError("v_min_pu must be strictly less than v_max_pu")
        return self


class ThreePhaseUnbalancedResponse(BaseModel):
    """Response payload for 3-phase unbalanced LV power flow & balancing."""

    mode: Literal["snapshot", "timeseries"]
    baseline: dict[str, Any] | None = None
    balanced: dict[str, Any] | None = None
    power_flow: dict[str, Any] | None = None
    dispatches: list[dict[str, Any]] | None = None
    comparison: dict[str, Any] | None = None
    optimizer_iterations: int | None = None
    n_steps: int | None = None
    converged_steps: int | None = None
    dt_hours: float | None = None
    all_converged: bool | None = None
    max_kcl_err_a: float | None = None
    max_kvl_err_pu: float | None = None
    max_power_balance_error_kw: float | None = None
    baseline_summary: dict[str, Any] | None = None
    baseline_series: dict[str, Any] | None = None
    balanced_summary: dict[str, Any] | None = None
    balanced_series: dict[str, Any] | None = None
    bess_summary: list[dict[str, Any]] | None = None
    step_details: list[dict[str, Any]] | None = None
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None


# ---------------------------------------------------------------------------
# 2. Multi-Period OLTC + IEEE 1547 / EN 50549 Volt-Var Optimization (VVO)
# ---------------------------------------------------------------------------


class ZipCoefficientsInput(BaseModel):
    """ZIP voltage-dependent load coefficients summing to 1.0."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    z: NonNegativeFiniteFloat = 0.0
    i: NonNegativeFiniteFloat = 0.0
    p: NonNegativeFiniteFloat = 1.0

    @model_validator(mode="after")
    def _validate_sum(self) -> ZipCoefficientsInput:
        total = self.z + self.i + self.p
        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                f"ZIP coefficients (z + i + p) must sum to 1.0, got {total}"
            )
        return self


class OltcBusInput(BaseModel):
    """Radial feeder bus for OLTC VVO (bus identifier key is ``id``)."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    id: NonBlankStr
    is_slack: bool = False
    v0_pu: float = Field(default=1.0, gt=0.5, le=1.5, allow_inf_nan=False)
    zip_p: ZipCoefficientsInput | None = None
    zip_q: ZipCoefficientsInput | None = None
    v_min_pu: float | None = Field(default=None, gt=0.5, le=1.2, allow_inf_nan=False)
    v_max_pu: float | None = Field(default=None, gt=0.8, le=1.5, allow_inf_nan=False)


class OltcBranchInput(BaseModel):
    """Radial feeder branch with positive series resistance and reactance (Ohm)."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    id: NonBlankStr
    from_bus: NonBlankStr
    to_bus: NonBlankStr
    r_ohm: float = Field(gt=0.0, allow_inf_nan=False)
    x_ohm: float = Field(gt=0.0, allow_inf_nan=False)
    s_max_kva: NonNegativeFiniteFloat = 0.0


class OltcNetworkInput(BaseModel):
    """Radial feeder topology for discrete OLTC + Volt-Var optimization."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    base_kva: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    base_kv: float = Field(default=0.4, gt=0.0, allow_inf_nan=False)
    slack_bus: NonBlankStr | None = None
    default_zip_p: ZipCoefficientsInput | None = None
    default_zip_q: ZipCoefficientsInput | None = None
    buses: list[OltcBusInput] = Field(min_length=2, max_length=_MAX_BUSES)
    branches: list[OltcBranchInput] = Field(min_length=1, max_length=_MAX_BRANCHES)


class OltcBusLoadInput(BaseModel):
    """Per-step nominal bus load using exact engine keys ``p0_kw`` / ``q0_kvar``."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    p0_kw: FiniteFloat = 0.0
    q0_kvar: FiniteFloat = 0.0
    v0_pu: float | None = Field(default=None, gt=0.5, le=1.5, allow_inf_nan=False)
    zip_p: ZipCoefficientsInput | None = None
    zip_q: ZipCoefficientsInput | None = None


class OltcInverterInput(BaseModel):
    """IEEE 1547-2018 / EN 50549 inverter Volt-Var / Volt-Watt specification."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    s_rated_kva: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    p_rated_kw: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    p_avail_kw: NonNegativeFiniteFloat | None = None
    volt_var_enabled: bool | None = None
    v1_pu: float | None = Field(default=None, gt=0.5, le=1.5, allow_inf_nan=False)
    v2_pu: float | None = Field(default=None, gt=0.5, le=1.5, allow_inf_nan=False)
    v3_pu: float | None = Field(default=None, gt=0.5, le=1.5, allow_inf_nan=False)
    v4_pu: float | None = Field(default=None, gt=0.5, le=1.5, allow_inf_nan=False)
    q_max_pu: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    q_max_kvar: NonNegativeFiniteFloat | None = None
    volt_watt_enabled: bool | None = None
    v_vw1_pu: float | None = Field(default=None, gt=0.5, le=1.5, allow_inf_nan=False)
    v_vw2_pu: float | None = Field(default=None, gt=0.5, le=1.5, allow_inf_nan=False)
    p_min_pu: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)


class OltcTimestepInput(BaseModel):
    """Single timestep operating point for OLTC Volt-Var Optimization."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    loads: dict[str, OltcBusLoadInput] = Field(default_factory=dict)
    inverters: dict[str, OltcInverterInput] | None = None
    v_primary_pu: float | None = Field(
        default=None, gt=0.5, le=1.5, allow_inf_nan=False
    )
    energy_price_eur_per_kwh: FiniteFloat | None = None
    loss_price_eur_per_kwh: FiniteFloat | None = None
    cvr_price_eur_per_kwh: FiniteFloat | None = None
    curtailment_price_eur_per_kwh: FiniteFloat | None = None


class OltcTapConfigInput(BaseModel):
    """Discrete on-load tap changer (OLTC) bounds and switching constraints."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    tap_min: int = Field(default=-8, ge=-20, le=20)
    tap_max: int = Field(default=8, ge=-20, le=20)
    tap_init: int = Field(default=0, ge=-20, le=20)
    tap_step_pu: float = Field(default=0.00625, gt=0.0, le=0.05, allow_inf_nan=False)
    wear_cost_eur_per_step: NonNegativeFiniteFloat = 0.5
    max_tap_ops: int | None = Field(default=None, ge=0, le=500)
    max_tap_ops_per_day: int | None = Field(default=None, ge=0, le=200)
    max_step_per_interval: int | None = Field(default=None, ge=0, le=20)


class OltcEconomicsInput(BaseModel):
    """Economic weights and timestep duration for OLTC VVO objective."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0, allow_inf_nan=False)
    energy_price_eur_per_kwh: FiniteFloat = 0.15
    loss_price_eur_per_kwh: FiniteFloat | None = None
    cvr_price_eur_per_kwh: FiniteFloat | None = None
    curtailment_price_eur_per_kwh: FiniteFloat | None = None
    voltage_penalty_eur_per_pu_h: NonNegativeFiniteFloat = 5000.0
    thermal_penalty_eur_per_kva_h: NonNegativeFiniteFloat = 50.0


class OltcLimitsInput(BaseModel):
    """Operational and EN 50160 voltage bounds."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    v_min_pu: float = Field(default=0.95, gt=0.5, le=1.2, allow_inf_nan=False)
    v_max_pu: float = Field(default=1.05, gt=0.8, le=1.5, allow_inf_nan=False)
    en50160_v_min_pu: float = Field(default=0.90, gt=0.5, le=1.2, allow_inf_nan=False)
    en50160_v_max_pu: float = Field(default=1.10, gt=0.8, le=1.5, allow_inf_nan=False)


class OltcSolverInput(BaseModel):
    """Equilibrium solver tolerances and output flags."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    tol_pu: float = Field(default=1e-6, gt=0.0, le=1e-2, allow_inf_nan=False)
    max_iterations: int = Field(default=80, ge=1, le=500)
    include_timeseries: bool = True
    include_stage_costs: bool = False


class OltcVvoRequest(BaseModel):
    """Request payload for exact multi-period discrete OLTC Volt-Var Optimization."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    network: OltcNetworkInput
    timesteps: list[OltcTimestepInput] = Field(
        min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    inverters: dict[str, OltcInverterInput] | None = None
    oltc: OltcTapConfigInput = Field(default_factory=OltcTapConfigInput)
    economics: OltcEconomicsInput = Field(default_factory=OltcEconomicsInput)
    limits: OltcLimitsInput = Field(default_factory=OltcLimitsInput)
    solver: OltcSolverInput = Field(default_factory=OltcSolverInput)
    v_primary_pu: float = Field(default=1.0, gt=0.5, le=1.5, allow_inf_nan=False)


class OltcVvoResponse(BaseModel):
    """Response payload for exact multi-period discrete OLTC Volt-Var Optimization."""

    horizon_steps: int
    dt_hours: float
    tap_grid: list[int]
    tap_positions: list[int]
    tap_changes: list[int]
    total_tap_operations: int
    max_daily_tap_operations: int
    optimized: dict[str, Any]
    baseline: dict[str, Any]
    passive_baseline: dict[str, Any]
    comparison: dict[str, Any]
    timeseries: list[dict[str, Any]]
    stage_costs_eur: list[list[float]] | None = None
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None


# ---------------------------------------------------------------------------
# 3. EN 50549-1 / EU 2016/631 / EN 50160 / IEC 60076-7 Grid Code Compliance
# ---------------------------------------------------------------------------


class GridCodeInverterInput(BaseModel):
    """EN 50549-1 Volt-Var Q(U) and Volt-Watt P(U) inverter settings."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    s_rated_kva: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    pf_min: float = Field(default=0.90, gt=0.0, le=1.0, allow_inf_nan=False)
    q_u_points: list[float] | None = None
    p_u_points: list[float] | None = None
    p_min_pu: float = Field(default=0.0, ge=0.0, le=1.0, allow_inf_nan=False)
    priority: Literal["var", "watt"] = "var"
    volt_var_enabled: bool = True
    volt_watt_enabled: bool = True

    @model_validator(mode="after")
    def _validate_curves(self) -> GridCodeInverterInput:
        if self.q_u_points is not None:
            if len(self.q_u_points) != 4 or any(
                not math.isfinite(v) or v <= 0.0 for v in self.q_u_points
            ):
                raise ValueError("q_u_points must contain 4 finite positive numbers")
        if self.p_u_points is not None:
            if len(self.p_u_points) != 2 or any(
                not math.isfinite(v) or v <= 0.0 for v in self.p_u_points
            ):
                raise ValueError("p_u_points must contain 2 finite positive numbers")
        return self


class GridCodeDroopInput(BaseModel):
    """EU 2016/631 RfG / EN 50549-1 LFSM-O and LFSM-U frequency droop parameters."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    f_nom_hz: float = Field(default=50.0, gt=0.0, allow_inf_nan=False)
    f_over_hz: float = Field(default=50.2, gt=0.0, allow_inf_nan=False)
    f_under_hz: float = Field(default=49.8, gt=0.0, allow_inf_nan=False)
    s_pct: float = Field(default=5.0, ge=2.0, le=12.0, allow_inf_nan=False)
    p_min_kw: FiniteFloat | None = None
    p_max_kw: FiniteFloat | None = None
    p_ref_kw: NonNegativeFiniteFloat | None = None


class GridCodeFeederInput(BaseModel):
    """Radial feeder impedance, voltage limits, and optional zero/dynamic export limit."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    r_ohm: NonNegativeFiniteFloat
    x_ohm: NonNegativeFiniteFloat
    u_nominal_v: float = Field(default=400.0, gt=0.0, allow_inf_nan=False)
    u_source_pu: float | list[float] = 1.0
    i_max_a: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    export_limit_kw: NonNegativeFiniteFloat | list[NonNegativeFiniteFloat] | None = None
    u_min_pu: float = Field(default=0.90, gt=0.0, allow_inf_nan=False)
    u_max_pu: float = Field(default=1.10, gt=0.0, allow_inf_nan=False)
    u_hard_min_pu: float = Field(default=0.85, gt=0.0, allow_inf_nan=False)
    u_hard_max_pu: float = Field(default=1.10, gt=0.0, allow_inf_nan=False)
    compliance_threshold_pct: float = Field(
        default=95.0, ge=0.0, le=100.0, allow_inf_nan=False
    )


class GridCodeTransformerInput(BaseModel):
    """IEC 60076-7 oil-immersed transformer thermal parameters."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    s_rated_kva: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    ambient_temp_c: FiniteFloat | list[FiniteFloat] = 20.0
    loss_ratio_r: NonNegativeFiniteFloat = 6.0
    delta_theta_or_k: float = Field(default=55.0, gt=0.0, allow_inf_nan=False)
    delta_theta_hr_k: float = Field(default=23.0, gt=0.0, allow_inf_nan=False)
    oil_exponent_x: float = Field(default=0.8, gt=0.0, allow_inf_nan=False)
    winding_exponent_y: float = Field(default=1.3, gt=0.0, allow_inf_nan=False)
    tau_oil_min: float = Field(default=180.0, gt=0.0, allow_inf_nan=False)
    tau_winding_min: float = Field(default=10.0, gt=0.0, allow_inf_nan=False)
    thermally_upgraded: bool = False
    hot_spot_limit_c: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    top_oil_limit_c: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    initial_top_oil_temp_c: FiniteFloat | None = None
    initial_hot_spot_gradient_k: NonNegativeFiniteFloat | None = None


class GridCodeComplianceRequest(BaseModel):
    """Request payload for end-to-end DER grid-code compliance assessment."""

    model_config = _STRICT_EXTRA_FORBID_CONFIG

    environment_id: int | None = Field(default=None, gt=0)
    p_der_avail_kw: list[NonNegativeFiniteFloat] = Field(
        min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    p_load_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    q_load_kvar: list[FiniteFloat] | None = Field(
        default=None, min_length=_MIN_TIMESERIES_STEPS, max_length=_MAX_HORIZON_STEPS
    )
    frequency_hz: float | list[float] = 50.0
    dt_hours: float = Field(default=0.25, gt=0.0, le=24.0, allow_inf_nan=False)
    inverter: GridCodeInverterInput
    droop: GridCodeDroopInput | None = None
    feeder: GridCodeFeederInput
    transformer: GridCodeTransformerInput
    voltage_tolerance_pu: float = Field(
        default=1e-5, gt=0.0, le=1e-2, allow_inf_nan=False
    )
    max_control_iterations: int = Field(default=30, ge=1, le=200)

    @model_validator(mode="after")
    def _validate_series_lengths(self) -> GridCodeComplianceRequest:
        n = len(self.p_der_avail_kw)
        if self.p_load_kw is not None and len(self.p_load_kw) != n:
            raise ValueError(
                f"p_load_kw length ({len(self.p_load_kw)}) must match p_der_avail_kw ({n})"
            )
        if self.q_load_kvar is not None and len(self.q_load_kvar) != n:
            raise ValueError(
                f"q_load_kvar length ({len(self.q_load_kvar)}) must match p_der_avail_kw ({n})"
            )
        _validate_positive_float_or_series(self.frequency_hz, "frequency_hz", n)
        _validate_positive_float_or_series(
            self.feeder.u_source_pu, "feeder.u_source_pu", n
        )
        if self.feeder.export_limit_kw is not None:
            _validate_non_negative_float_or_series(
                self.feeder.export_limit_kw, "feeder.export_limit_kw", n
            )
        _validate_finite_float_or_series(
            self.transformer.ambient_temp_c,
            "transformer.ambient_temp_c",
            n,
            min_value=-272.9,
        )
        return self


class GridCodeComplianceResponse(BaseModel):
    """Response payload for end-to-end DER grid-code compliance assessment."""

    verdict: Literal["PASS", "WARN", "FAIL"]
    reasons: list[str]
    total_curtailed_energy_kwh: float
    droop_curtailed_energy_kwh: float
    volt_watt_curtailed_energy_kwh: float
    en50160_compliance_pct: float
    uncontrolled_peak_voltage_pu: float
    controlled_peak_voltage_pu: float
    peak_voltage_reduction_pu: float
    peak_hot_spot_temp_c: float
    export_limit_violations: int
    inverter_p_kw: list[float]
    inverter_q_kvar: list[float]
    curtailed_kw: list[float]
    droop_modes: list[str]
    uncontrolled_feeder: dict[str, Any]
    controlled_feeder: dict[str, Any]
    transformer: dict[str, Any]
    hydrated_from_environment: EnvironmentHydrationMetadata | None = None
