"""EU EED / HACCP cold-chain warehouse transcritical CO2 refrigeration DR engine.

Pure calculation module (stdlib-only, zero DB/IO, deterministic, dict in / dict out).
Models:
1. Transcritical CO2 (R744) and subcritical ammonia (R717) refrigeration COP physics
   with C0-continuous transcritical gas-cooler derating above the CO2 critical point.
2. Exact closed-form implicit backward-Euler two-node (zone air + product mass)
   thermal network with strict HACCP temperature-band enforcement.
3. Baseline thermostatic hold vs flexible thermal-inertia demand response with
   terminal thermal-state anti-cheating enforcement and guaranteed cost/HACCP dominance.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

# ---------------------------------------------------------------------------
# Module-level physical & regulatory constants
# ---------------------------------------------------------------------------
_KELVIN_OFFSET: Final[float] = 273.15
_SUPPORTED_REFRIGERANTS: Final[frozenset[str]] = frozenset({"co2_r744", "ammonia_r717"})

_DEFAULT_ETA_CARNOT: Final[dict[str, float]] = {
    "co2_r744": 0.48,
    "ammonia_r717": 0.55,
}
_DEFAULT_DT_EVAP_K: Final[float] = 7.0
_DEFAULT_DT_COND_K: Final[float] = 8.0
_DEFAULT_COP_MIN: Final[float] = 0.8
_DEFAULT_COP_MAX: Final[float] = 8.0
_DEFAULT_CO2_TRANSITION_C: Final[float] = 27.0
_DEFAULT_CO2_CRITICAL_C: Final[float] = 31.0
_DEFAULT_CO2_TRANSITION_SLOPE_PER_K: Final[float] = 0.012
_DEFAULT_CO2_TRANSCRITICAL_SLOPE_PER_K: Final[float] = 0.035
_DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH: Final[float] = 0.295  # EU average
_DEFAULT_STEP_HOURS: Final[float] = 1.0
_LIFT_GUARD_K: Final[float] = 1e-9
_SETPOINT_HEADROOM_FRACTION: Final[float] = 0.15


def _tol(scale: float) -> float:
    """Return magnitude-scaled numerical tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def _require_finite_float(value: Any, name: str) -> float:
    """Validate that ``value`` is a finite real number (rejecting bool/NaN/Inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _require_bool(value: Any, name: str) -> bool:
    """Validate that ``value`` is strictly a bool."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_series(value: Any, name: str) -> list[float]:
    """Validate a non-empty sequence of finite floats."""
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    return [
        _require_finite_float(item, f"{name}[{idx}]") for idx, item in enumerate(value)
    ]


def _expand_series(
    value: Any,
    name: str,
    length: int,
    *,
    non_negative: bool = False,
) -> list[float]:
    """Validate and broadcast either a scalar or a length-matched sequence."""
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{name} must be a finite number or sequence of numbers")
    if isinstance(value, Sequence):
        if len(value) != length:
            raise ValueError(
                f"{name} length ({len(value)}) must match series length ({length})"
            )
        series = [
            _require_finite_float(item, f"{name}[{idx}]")
            for idx, item in enumerate(value)
        ]
    else:
        scalar = _require_finite_float(value, name)
        series = [scalar] * length
    if non_negative:
        for idx, item in enumerate(series):
            if item < 0.0:
                raise ValueError(f"{name}[{idx}] must be >= 0, got {item}")
    return series


# ---------------------------------------------------------------------------
# 1. Refrigeration COP Physics (R744 Transcritical & R717 Subcritical)
# ---------------------------------------------------------------------------
def calculate_refrigeration_cop(
    *,
    refrigerant: str,
    t_air_ref_c: float,
    t_ambient_c: float,
    dt_evap_k: float = _DEFAULT_DT_EVAP_K,
    dt_cond_k: float = _DEFAULT_DT_COND_K,
    eta_carnot: float | None = None,
    cop_min: float = _DEFAULT_COP_MIN,
    cop_max: float = _DEFAULT_COP_MAX,
    co2_transition_c: float = _DEFAULT_CO2_TRANSITION_C,
    co2_critical_c: float = _DEFAULT_CO2_CRITICAL_C,
    co2_transition_slope_per_k: float = _DEFAULT_CO2_TRANSITION_SLOPE_PER_K,
    co2_transcritical_slope_per_k: float = _DEFAULT_CO2_TRANSCRITICAL_SLOPE_PER_K,
) -> float:
    """Calculate refrigeration COP for transcritical CO2 (R744) or ammonia (R717).

    Args:
        refrigerant: Refrigerant identifier (``"co2_r744"`` or ``"ammonia_r717"``).
        t_air_ref_c: Reference refrigerated zone air temperature (°C).
        t_ambient_c: Outdoor ambient dry-bulb temperature (°C).
        dt_evap_k: Evaporator temperature approach (K, >= 0).
        dt_cond_k: Condenser / gas-cooler temperature approach (K, >= 0).
        eta_carnot: Carnot-Lorentz second-law efficiency in (0, 1]. Uses refrigerant
            default if None.
        cop_min: Lower COP clamp (> 0).
        cop_max: Upper COP clamp (>= cop_min).
        co2_transition_c: Ambient temperature where CO2 enters near-critical
            transition (°C).
        co2_critical_c: CO2 critical point temperature (°C, > co2_transition_c).
        co2_transition_slope_per_k: Gas-cooler derating slope in transition band (1/K).
        co2_transcritical_slope_per_k: Steeper transcritical gas-cooler derating slope
            above critical point (1/K, >= co2_transition_slope_per_k).

    Returns:
        Refrigeration COP (kW_th / kW_el) bounded in ``[cop_min, cop_max]``.
    """
    if not isinstance(refrigerant, str) or refrigerant not in _SUPPORTED_REFRIGERANTS:
        raise ValueError(
            f"refrigerant must be one of {sorted(_SUPPORTED_REFRIGERANTS)}, "
            f"got {refrigerant!r}"
        )

    t_air_val = _require_finite_float(t_air_ref_c, "t_air_ref_c")
    t_amb_val = _require_finite_float(t_ambient_c, "t_ambient_c")
    dt_evap = _require_finite_float(dt_evap_k, "dt_evap_k")
    dt_cond = _require_finite_float(dt_cond_k, "dt_cond_k")
    if dt_evap < 0.0:
        raise ValueError(f"dt_evap_k must be >= 0, got {dt_evap}")
    if dt_cond < 0.0:
        raise ValueError(f"dt_cond_k must be >= 0, got {dt_cond}")

    eta = (
        _DEFAULT_ETA_CARNOT[refrigerant]
        if eta_carnot is None
        else _require_finite_float(eta_carnot, "eta_carnot")
    )
    if eta <= 0.0 or eta > 1.0:
        raise ValueError(f"eta_carnot must be in (0, 1], got {eta}")

    c_min = _require_finite_float(cop_min, "cop_min")
    c_max = _require_finite_float(cop_max, "cop_max")
    if c_min <= 0.0:
        raise ValueError(f"cop_min must be > 0, got {c_min}")
    if c_max < c_min:
        raise ValueError(f"cop_max ({c_max}) must be >= cop_min ({c_min})")

    t_trans = _require_finite_float(co2_transition_c, "co2_transition_c")
    t_crit = _require_finite_float(co2_critical_c, "co2_critical_c")
    s_trans = _require_finite_float(
        co2_transition_slope_per_k, "co2_transition_slope_per_k"
    )
    s_super = _require_finite_float(
        co2_transcritical_slope_per_k, "co2_transcritical_slope_per_k"
    )
    if t_crit <= t_trans:
        raise ValueError(
            f"co2_critical_c ({t_crit}) must be > co2_transition_c ({t_trans})"
        )
    if s_trans < 0.0:
        raise ValueError(f"co2_transition_slope_per_k must be >= 0, got {s_trans}")
    if s_super < s_trans:
        raise ValueError(
            f"co2_transcritical_slope_per_k ({s_super}) must be >= "
            f"co2_transition_slope_per_k ({s_trans})"
        )

    t_evap_k = (t_air_val - dt_evap) + _KELVIN_OFFSET
    t_cond_k = (t_amb_val + dt_cond) + _KELVIN_OFFSET
    if t_evap_k <= 0.0:
        raise ValueError(
            f"Evaporating temperature must be above absolute zero, got {t_evap_k} K"
        )
    if t_cond_k <= 0.0:
        raise ValueError(
            f"Condensing temperature must be above absolute zero, got {t_cond_k} K"
        )

    lift_k = t_cond_k - t_evap_k
    if lift_k <= _LIFT_GUARD_K:
        cop_sub = c_max
    else:
        cop_sub = eta * (t_evap_k / lift_k)
        if cop_sub > c_max:
            cop_sub = c_max

    derate = 1.0
    if refrigerant == "co2_r744" and t_amb_val > t_trans:
        if t_amb_val <= t_crit:
            derate = 1.0 / (1.0 + s_trans * (t_amb_val - t_trans))
        else:
            delta_trans = t_crit - t_trans
            delta_super = t_amb_val - t_crit
            derate = 1.0 / (1.0 + s_trans * delta_trans + s_super * delta_super)

    cop = cop_sub * derate
    if cop < c_min:
        return c_min
    if cop > c_max:
        return c_max
    return cop


# ---------------------------------------------------------------------------
# 2. Exact Closed-Form Two-Node Implicit Backward-Euler Thermal Step
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _ThermalCoeffs:
    c_air: float
    c_prod: float
    ua_wall: float
    ua_ap: float
    dt: float
    ca_dt: float
    cp_dt: float
    a11: float
    a22: float
    det: float
    k_a: float
    k_p: float
    k_e: float
    m11: float
    m12: float
    m21: float
    m22: float
    ua_ap_over_cp_dt: float


def _build_thermal_coeffs(
    c_air: float,
    c_prod: float,
    ua_wall: float,
    ua_ap: float,
    dt: float,
) -> _ThermalCoeffs:
    ca_dt = c_air / dt
    cp_dt = c_prod / dt
    a11 = ca_dt + ua_wall + ua_ap
    a22 = cp_dt + ua_ap
    # Cancellation-free positive determinant of the 2x2 implicit matrix
    det = (ca_dt + ua_wall) * a22 + ua_ap * cp_dt
    inv_det = 1.0 / det
    k_a = a22 * inv_det
    k_p = ua_ap * inv_det
    k_e = c_air * k_a + c_prod * k_p
    m11 = (a22 * ca_dt) * inv_det
    m12 = (ua_ap * cp_dt) * inv_det
    m21 = (ua_ap * ca_dt) * inv_det
    m22 = (a11 * cp_dt) * inv_det
    ua_ap_over_cp_dt = ua_ap / cp_dt
    return _ThermalCoeffs(
        c_air=c_air,
        c_prod=c_prod,
        ua_wall=ua_wall,
        ua_ap=ua_ap,
        dt=dt,
        ca_dt=ca_dt,
        cp_dt=cp_dt,
        a11=a11,
        a22=a22,
        det=det,
        k_a=k_a,
        k_p=k_p,
        k_e=k_e,
        m11=m11,
        m12=m12,
        m21=m21,
        m22=m22,
        ua_ap_over_cp_dt=ua_ap_over_cp_dt,
    )


def _free_float_step(
    tc: _ThermalCoeffs,
    t_air: float,
    t_prod: float,
    t_amb: float,
    q_heat: float,
) -> tuple[float, float]:
    """Compute next (t_air, t_prod) with zero cooling using delta-form Cramer's rule."""
    r1 = tc.ua_wall * (t_amb - t_air) + tc.ua_ap * (t_prod - t_air) + q_heat
    r2 = tc.ua_ap * (t_air - t_prod)
    dt_air = (tc.a22 * r1 + tc.ua_ap * r2) / tc.det
    dt_prod = (tc.ua_ap * r1 + tc.a11 * r2) / tc.det
    return t_air + dt_air, t_prod + dt_prod


def step_two_node_thermal(
    *,
    t_air_c: float,
    t_product_c: float,
    t_ambient_c: float,
    q_cool_kw: float,
    q_infiltration_kw: float,
    q_defrost_kw: float,
    c_air_kwh_per_k: float,
    c_product_kwh_per_k: float,
    ua_wall_kw_per_k: float,
    ua_air_product_kw_per_k: float,
    step_hours: float,
) -> dict[str, float]:
    """Advance the two-node (zone air + product mass) implicit backward-Euler model.

    Solves analytically:
        C_air * (T_air[t+1] - T_air[t]) / dt
            = UA_wall * (T_amb - T_air[t+1])
              + UA_ap * (T_prod[t+1] - T_air[t+1])
              + Q_infil + Q_defrost - Q_cool
        C_prod * (T_prod[t+1] - T_prod[t]) / dt
            = UA_ap * (T_air[t+1] - T_prod[t+1])

    Args:
        t_air_c: Current zone air temperature (°C).
        t_product_c: Current product mass temperature (°C).
        t_ambient_c: Outdoor ambient temperature (°C).
        q_cool_kw: Applied refrigeration thermal cooling power (kW_th, >= 0).
        q_infiltration_kw: Infiltration and internal heat gain (kW_th, >= 0).
        q_defrost_kw: Electric defrost heat gain into zone (kW_th, >= 0).
        c_air_kwh_per_k: Zone air thermal capacitance (kWh/K, > 0).
        c_product_kwh_per_k: Product mass thermal capacitance (kWh/K, > 0).
        ua_wall_kw_per_k: Envelope thermal conductance to ambient (kW/K, >= 0).
        ua_air_product_kw_per_k: Air-to-product thermal conductance (kW/K, >= 0).
        step_hours: Time-step duration (h, > 0).

    Returns:
        Dictionary with next temperatures, heat fluxes, stored-energy deltas, and
        exact conservation residual (kWh_th).
    """
    t_a0 = _require_finite_float(t_air_c, "t_air_c")
    t_p0 = _require_finite_float(t_product_c, "t_product_c")
    t_amb = _require_finite_float(t_ambient_c, "t_ambient_c")
    q_cool = _require_finite_float(q_cool_kw, "q_cool_kw")
    q_inf = _require_finite_float(q_infiltration_kw, "q_infiltration_kw")
    q_def = _require_finite_float(q_defrost_kw, "q_defrost_kw")
    c_air = _require_finite_float(c_air_kwh_per_k, "c_air_kwh_per_k")
    c_prod = _require_finite_float(c_product_kwh_per_k, "c_product_kwh_per_k")
    ua_wall = _require_finite_float(ua_wall_kw_per_k, "ua_wall_kw_per_k")
    ua_ap = _require_finite_float(ua_air_product_kw_per_k, "ua_air_product_kw_per_k")
    dt = _require_finite_float(step_hours, "step_hours")

    if q_cool < 0.0:
        raise ValueError(f"q_cool_kw must be >= 0, got {q_cool}")
    if q_inf < 0.0:
        raise ValueError(f"q_infiltration_kw must be >= 0, got {q_inf}")
    if q_def < 0.0:
        raise ValueError(f"q_defrost_kw must be >= 0, got {q_def}")
    if c_air <= 0.0:
        raise ValueError(f"c_air_kwh_per_k must be > 0, got {c_air}")
    if c_prod <= 0.0:
        raise ValueError(f"c_product_kwh_per_k must be > 0, got {c_prod}")
    if ua_wall < 0.0:
        raise ValueError(f"ua_wall_kw_per_k must be >= 0, got {ua_wall}")
    if ua_ap < 0.0:
        raise ValueError(f"ua_air_product_kw_per_k must be >= 0, got {ua_ap}")
    if dt <= 0.0:
        raise ValueError(f"step_hours must be > 0, got {dt}")

    tc = _build_thermal_coeffs(c_air, c_prod, ua_wall, ua_ap, dt)
    t_a_free, t_p_free = _free_float_step(tc, t_a0, t_p0, t_amb, q_inf + q_def)
    t_a1 = t_a_free - tc.k_a * q_cool
    t_p1 = t_p_free - tc.k_p * q_cool

    q_wall = ua_wall * (t_amb - t_a1)
    q_air_to_prod = ua_ap * (t_a1 - t_p1)
    de_air = c_air * (t_a1 - t_a0)
    de_prod = c_prod * (t_p1 - t_p0)
    net_heat_kwh = (q_wall + q_inf + q_def - q_cool) * dt
    residual = (de_air + de_prod) - net_heat_kwh

    return {
        "t_air_next_c": t_a1,
        "t_product_next_c": t_p1,
        "q_wall_gain_kw": q_wall,
        "q_air_to_product_kw": q_air_to_prod,
        "delta_e_air_kwh": de_air,
        "delta_e_product_kwh": de_prod,
        "thermal_balance_residual_kwh": residual,
    }


# ---------------------------------------------------------------------------
# Internal simulation structures & helpers
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _Scenario:
    n: int
    step_hours: float
    refrigerant: str
    tc: _ThermalCoeffs
    q_cool_max: float
    t_air_min: float
    t_air_max: float
    t_prod_min: float
    t_prod_max: float
    t_setpoint: float
    t_air_init: float
    t_prod_init: float
    t_amb: list[float]
    q_inf: list[float]
    q_def: list[float]
    aux_elec: list[float]
    pv: list[float]
    imp_price: list[float]
    exp_price: list[float]
    ef: list[float]
    cop: list[float]
    peak_charge: float
    allow_export: bool
    max_export_kw: float | None
    include_timeseries: bool


@dataclass(frozen=True)
class _RunMetrics:
    total_cost_eur: float
    energy_cost_eur: float
    peak_demand_cost_eur: float
    peak_grid_import_kw: float
    haccp_violations: int
    terminal_air_c: float
    terminal_prod_c: float
    terminal_stored_cold_kwh: float
    strategy: str
    peak_cap_kw: float | None


def _electrical_dispatch_step(
    q_cool: float,
    cop_t: float,
    defrost_kw: float,
    aux_kw: float,
    pv_kw: float,
    imp_price_t: float,
    exp_price_t: float,
    allow_export: bool,
    max_export_kw: float | None,
    dt: float,
) -> tuple[float, float, float, float, float]:
    """Return (refrig_elec_kw, grid_import_kw, grid_export_kw, pv_curt_kw, energy_cost_eur)."""
    refrig_kw = q_cool / cop_t
    total_load = refrig_kw + defrost_kw + aux_kw
    net = total_load - pv_kw
    if net >= 0.0:
        grid_imp = net
        grid_exp = 0.0
        pv_curt = 0.0
    else:
        surplus = -net
        grid_imp = 0.0
        if allow_export and exp_price_t >= 0.0:
            if max_export_kw is not None and surplus > max_export_kw:
                grid_exp = max_export_kw
                pv_curt = surplus - max_export_kw
            else:
                grid_exp = surplus
                pv_curt = 0.0
        else:
            grid_exp = 0.0
            pv_curt = surplus
    cost = (grid_imp * imp_price_t - grid_exp * exp_price_t) * dt
    return refrig_kw, grid_imp, grid_exp, pv_curt, cost


def _haccp_cooling_bounds(
    tc: _ThermalCoeffs,
    t_a_free: float,
    t_p_free: float,
    t_a_min: float,
    t_a_max: float,
    t_p_min: float,
    t_p_max: float,
    q_upper: float,
) -> tuple[float, float]:
    """Compute one-step cooling range [q_min_req, q_max_allow] keeping air & product in HACCP band."""
    q_lo = (t_a_free - t_a_max) / tc.k_a
    q_hi = (t_a_free - t_a_min) / tc.k_a
    if tc.k_p > 0.0:
        q_lo_p = (t_p_free - t_p_max) / tc.k_p
        q_hi_p = (t_p_free - t_p_min) / tc.k_p
        if q_lo_p > q_lo:
            q_lo = q_lo_p
        if q_hi_p < q_hi:
            q_hi = q_hi_p
    if q_lo < 0.0:
        q_lo = 0.0
    if q_hi > q_upper:
        q_hi = q_upper
    return q_lo, q_hi


def _nudge_into_haccp(
    tc: _ThermalCoeffs,
    t_a_free: float,
    t_p_free: float,
    q_cool: float,
    q_upper: float,
    t_a_min: float,
    t_a_max: float,
    t_p_min: float,
    t_p_max: float,
) -> tuple[float, float, float]:
    """Eliminate floating-point boundary overshoot by micro-nudging q_cool inside [0, q_upper]."""
    t_a1 = t_a_free - tc.k_a * q_cool
    t_p1 = t_p_free - tc.k_p * q_cool

    # Check tiny upper-bound overshoot
    over_a = t_a1 - t_a_max
    over_p = t_p1 - t_p_max
    if (over_a > 0.0 and over_a <= 1e-8) or (over_p > 0.0 and over_p <= 1e-8):
        dq = 0.0
        if over_a > 0.0:
            dq = max(dq, (over_a / tc.k_a) * 1.001 + 1e-13)
        if over_p > 0.0 and tc.k_p > 0.0:
            dq = max(dq, (over_p / tc.k_p) * 1.001 + 1e-13)
        q_try = min(q_upper, q_cool + dq)
        ta_try = t_a_free - tc.k_a * q_try
        tp_try = t_p_free - tc.k_p * q_try
        if ta_try >= t_a_min and tp_try >= t_p_min:
            q_cool, t_a1, t_p1 = q_try, ta_try, tp_try

    # Check tiny lower-bound overshoot
    under_a = t_a_min - t_a1
    under_p = t_p_min - t_p1
    if (under_a > 0.0 and under_a <= 1e-8) or (under_p > 0.0 and under_p <= 1e-8):
        dq = 0.0
        if under_a > 0.0:
            dq = max(dq, (under_a / tc.k_a) * 1.001 + 1e-13)
        if under_p > 0.0 and tc.k_p > 0.0:
            dq = max(dq, (under_p / tc.k_p) * 1.001 + 1e-13)
        q_try = max(0.0, q_cool - dq)
        ta_try = t_a_free - tc.k_a * q_try
        tp_try = t_p_free - tc.k_p * q_try
        if ta_try <= t_a_max and tp_try <= t_p_max:
            q_cool, t_a1, t_p1 = q_try, ta_try, tp_try

    return q_cool, t_a1, t_p1


def _simulate_baseline_schedule(sc: _Scenario) -> list[float]:
    """Compute baseline thermostatic-hold cooling power schedule (kW_th)."""
    tc = sc.tc
    q_sched: list[float] = [0.0] * sc.n
    t_a = sc.t_air_init
    t_p = sc.t_prod_init
    q_max = sc.q_cool_max
    t_sp = sc.t_setpoint
    t_a_min = sc.t_air_min
    t_a_max = sc.t_air_max
    t_p_min = sc.t_prod_min
    t_p_max = sc.t_prod_max

    for t in range(sc.n):
        t_a_free, t_p_free = _free_float_step(
            tc, t_a, t_p, sc.t_amb[t], sc.q_inf[t] + sc.q_def[t]
        )
        q_lo, q_hi = _haccp_cooling_bounds(
            tc, t_a_free, t_p_free, t_a_min, t_a_max, t_p_min, t_p_max, q_max
        )
        if q_lo <= q_hi:
            q_target = (t_a_free - t_sp) / tc.k_a
            if q_target < q_lo:
                q_cool = q_lo
            elif q_target > q_hi:
                q_cool = q_hi
            else:
                q_cool = q_target
        else:
            q_cool = q_max if q_lo > q_max else 0.0

        q_cool, t_a, t_p = _nudge_into_haccp(
            tc, t_a_free, t_p_free, q_cool, q_max, t_a_min, t_a_max, t_p_min, t_p_max
        )
        q_sched[t] = q_cool

    return q_sched


def _evaluate_schedule_full(
    sc: _Scenario,
    q_sched: list[float],
    *,
    strategy: str = "baseline_thermostatic",
    peak_cap_kw: float | None = None,
) -> tuple[dict[str, Any], _RunMetrics]:
    """Replay a cooling schedule through exact physics and assemble all KPIs & series."""
    tc = sc.tc
    n = sc.n
    dt = sc.step_hours
    t_a = sc.t_air_init
    t_p = sc.t_prod_init
    t_a_min = sc.t_air_min
    t_a_max = sc.t_air_max
    t_p_min = sc.t_prod_min
    t_p_max = sc.t_prod_max
    tol_a = _tol(max(1.0, abs(t_a_min), abs(t_a_max)))
    tol_p = _tol(max(1.0, abs(t_p_min), abs(t_p_max)))

    cool_kwh_terms: list[float] = [0.0] * n
    wall_kwh_terms: list[float] = [0.0] * n
    inf_kwh_terms: list[float] = [0.0] * n
    def_kwh_terms: list[float] = [0.0] * n
    net_heat_kwh_terms: list[float] = [0.0] * n
    refrig_kwh_terms: list[float] = [0.0] * n
    aux_kwh_terms: list[float] = [0.0] * n
    pv_kwh_terms: list[float] = [0.0] * n
    pv_curt_kwh_terms: list[float] = [0.0] * n
    imp_kwh_terms: list[float] = [0.0] * n
    exp_kwh_terms: list[float] = [0.0] * n
    cost_terms: list[float] = [0.0] * n
    co2_terms: list[float] = [0.0] * n

    inc_ts = sc.include_timeseries
    ts_q_wall: list[float] = [0.0] * n if inc_ts else []
    ts_t_air: list[float] = [0.0] * n if inc_ts else []
    ts_t_prod: list[float] = [0.0] * n if inc_ts else []
    ts_refrig: list[float] = [0.0] * n if inc_ts else []
    ts_imp: list[float] = [0.0] * n if inc_ts else []
    ts_exp: list[float] = [0.0] * n if inc_ts else []
    ts_curt: list[float] = [0.0] * n if inc_ts else []
    ts_cost: list[float] = [0.0] * n if inc_ts else []
    ts_haccp: list[bool] = [True] * n if inc_ts else []

    peak_import = 0.0
    max_th_res = 0.0
    max_el_res = 0.0
    haccp_viol = 0
    prod_viol = 0
    air_viol = 0
    min_t_p = t_p
    max_t_p = t_p
    min_t_a = t_a
    max_t_a = t_a

    for t in range(n):
        q_cool = q_sched[t]
        q_inf_t = sc.q_inf[t]
        q_def_t = sc.q_def[t]
        t_amb_t = sc.t_amb[t]

        t_a_free, t_p_free = _free_float_step(tc, t_a, t_p, t_amb_t, q_inf_t + q_def_t)
        t_a1 = t_a_free - tc.k_a * q_cool
        t_p1 = t_p_free - tc.k_p * q_cool

        q_wall_t = tc.ua_wall * (t_amb_t - t_a1)
        de_air = tc.c_air * (t_a1 - t_a)
        de_prod = tc.c_prod * (t_p1 - t_p)
        net_heat_t = (q_wall_t + q_inf_t + q_def_t - q_cool) * dt
        th_res = abs((de_air + de_prod) - net_heat_t)
        if th_res > max_th_res:
            max_th_res = th_res

        t_a = t_a1
        t_p = t_p1
        if t_a < min_t_a:
            min_t_a = t_a
        if t_a > max_t_a:
            max_t_a = t_a
        if t_p < min_t_p:
            min_t_p = t_p
        if t_p > max_t_p:
            max_t_p = t_p

        a_bad = (t_a < t_a_min - tol_a) or (t_a > t_a_max + tol_a)
        p_bad = (t_p < t_p_min - tol_p) or (t_p > t_p_max + tol_p)
        if a_bad:
            air_viol += 1
        if p_bad:
            prod_viol += 1
        if a_bad or p_bad:
            haccp_viol += 1

        aux_t = sc.aux_elec[t]
        pv_t = sc.pv[t]
        refrig_kw, grid_imp, grid_exp, pv_curt, step_cost = _electrical_dispatch_step(
            q_cool,
            sc.cop[t],
            q_def_t,
            aux_t,
            pv_t,
            sc.imp_price[t],
            sc.exp_price[t],
            sc.allow_export,
            sc.max_export_kw,
            dt,
        )
        if grid_imp > peak_import:
            peak_import = grid_imp

        el_res = abs(
            (grid_imp - grid_exp + pv_t) - (refrig_kw + q_def_t + aux_t + pv_curt)
        )
        if el_res > max_el_res:
            max_el_res = el_res

        cool_kwh_terms[t] = q_cool * dt
        wall_kwh_terms[t] = q_wall_t * dt
        inf_kwh_terms[t] = q_inf_t * dt
        def_kwh_terms[t] = q_def_t * dt
        net_heat_kwh_terms[t] = net_heat_t
        refrig_kwh_terms[t] = refrig_kw * dt
        aux_kwh_terms[t] = aux_t * dt
        pv_kwh_terms[t] = pv_t * dt
        pv_curt_kwh_terms[t] = pv_curt * dt
        imp_kwh_terms[t] = grid_imp * dt
        exp_kwh_terms[t] = grid_exp * dt
        cost_terms[t] = step_cost
        co2_terms[t] = grid_imp * sc.ef[t] * dt

        if inc_ts:
            ts_q_wall[t] = q_wall_t
            ts_t_air[t] = t_a
            ts_t_prod[t] = t_p
            ts_refrig[t] = refrig_kw
            ts_imp[t] = grid_imp
            ts_exp[t] = grid_exp
            ts_curt[t] = pv_curt
            ts_cost[t] = step_cost
            ts_haccp[t] = not (a_bad or p_bad)

    total_cool_kwh = math.fsum(cool_kwh_terms)
    total_wall_kwh = math.fsum(wall_kwh_terms)
    total_inf_kwh = math.fsum(inf_kwh_terms)
    total_def_kwh = math.fsum(def_kwh_terms)
    total_refrig_kwh = math.fsum(refrig_kwh_terms)
    total_aux_kwh = math.fsum(aux_kwh_terms)
    total_elec_kwh = math.fsum([total_refrig_kwh, total_def_kwh, total_aux_kwh])
    total_pv_kwh = math.fsum(pv_kwh_terms)
    total_pv_curt_kwh = math.fsum(pv_curt_kwh_terms)
    total_imp_kwh = math.fsum(imp_kwh_terms)
    total_exp_kwh = math.fsum(exp_kwh_terms)
    energy_cost_eur = math.fsum(cost_terms)
    peak_demand_cost_eur = sc.peak_charge * peak_import
    total_cost_eur = energy_cost_eur + peak_demand_cost_eur
    total_co2_kg = math.fsum(co2_terms)

    de_total_kwh = tc.c_air * (t_a - sc.t_air_init) + tc.c_prod * (t_p - sc.t_prod_init)
    cum_th_res = de_total_kwh - math.fsum(net_heat_kwh_terms)
    cum_el_res = math.fsum(
        [
            total_imp_kwh,
            -total_exp_kwh,
            total_pv_kwh,
            -total_refrig_kwh,
            -total_def_kwh,
            -total_aux_kwh,
            -total_pv_curt_kwh,
        ]
    )

    seasonal_cop = total_cool_kwh / total_refrig_kwh if total_refrig_kwh > 0.0 else 0.0
    haccp_compliance_pct = ((n - haccp_viol) / n) * 100.0
    terminal_stored_cold = tc.c_air * (t_p_max - t_a) + tc.c_prod * (t_p_max - t_p)

    summary: dict[str, Any] = {
        "total_cooling_kwh_th": total_cool_kwh,
        "total_wall_heat_gain_kwh_th": total_wall_kwh,
        "total_infiltration_kwh_th": total_inf_kwh,
        "total_refrig_elec_kwh": total_refrig_kwh,
        "total_defrost_elec_kwh": total_def_kwh,
        "total_aux_elec_kwh": total_aux_kwh,
        "total_elec_kwh": total_elec_kwh,
        "total_pv_kwh": total_pv_kwh,
        "total_pv_curtailed_kwh": total_pv_curt_kwh,
        "total_grid_import_kwh": total_imp_kwh,
        "total_grid_export_kwh": total_exp_kwh,
        "peak_grid_import_kw": peak_import,
        "seasonal_cop": seasonal_cop,
        "energy_cost_eur": energy_cost_eur,
        "peak_demand_cost_eur": peak_demand_cost_eur,
        "total_cost_eur": total_cost_eur,
        "total_co2_kg": total_co2_kg,
        "haccp_violation_steps": haccp_viol,
        "haccp_product_violation_steps": prod_viol,
        "haccp_air_violation_steps": air_viol,
        "haccp_compliance_pct": haccp_compliance_pct,
        "min_product_temp_c": min_t_p,
        "max_product_temp_c": max_t_p,
        "min_air_temp_c": min_t_a,
        "max_air_temp_c": max_t_a,
        "terminal_air_temp_c": t_a,
        "terminal_product_temp_c": t_p,
        "terminal_stored_cold_kwh_th": terminal_stored_cold,
        "max_thermal_balance_residual_kwh": max_th_res,
        "cumulative_thermal_balance_residual_kwh": cum_th_res,
        "max_electrical_balance_residual_kw": max_el_res,
        "cumulative_electrical_balance_residual_kwh": cum_el_res,
    }
    if inc_ts:
        summary["timeseries"] = {
            "cop": list(sc.cop),
            "q_cool_kw": list(q_sched),
            "q_wall_gain_kw": ts_q_wall,
            "t_air_c": ts_t_air,
            "t_product_c": ts_t_prod,
            "refrig_elec_kw": ts_refrig,
            "defrost_elec_kw": list(sc.q_def),
            "aux_elec_kw": list(sc.aux_elec),
            "grid_import_kw": ts_imp,
            "grid_export_kw": ts_exp,
            "pv_curtailed_kw": ts_curt,
            "energy_cost_eur": ts_cost,
            "haccp_compliant": ts_haccp,
        }

    metrics = _RunMetrics(
        total_cost_eur=total_cost_eur,
        energy_cost_eur=energy_cost_eur,
        peak_demand_cost_eur=peak_demand_cost_eur,
        peak_grid_import_kw=peak_import,
        haccp_violations=haccp_viol,
        terminal_air_c=t_a,
        terminal_prod_c=t_p,
        terminal_stored_cold_kwh=terminal_stored_cold,
        strategy=strategy,
        peak_cap_kw=peak_cap_kw,
    )
    return summary, metrics


# ---------------------------------------------------------------------------
# 3. Flexible Thermal-Inertia DR Optimizer (Lookahead + Backward Reachability)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _LookaheadSignals:
    c_imp: list[float]
    c_pv: list[float]
    pv_cool_avail: list[float]
    v_sell: list[float]
    k_sell: list[int]
    v_wait_buy: list[float]
    r_step: float
    avg_load_kw: float
    ff_sa: list[float]
    ff_sp: list[float]
    ff_k_max: int
    e_floor_grid: list[float]


@dataclass(frozen=True)
class _BackwardEnvelope:
    t_p_req: list[float]
    q_avail: list[float]
    wa_p: list[float]
    wp_p: list[float]
    rhs_p: list[float]
    wa_e: list[float]
    wp_e: list[float]
    rhs_e: list[float]
    wa_a: list[float]
    wp_a: list[float]
    rhs_a: list[float]


def _precompute_free_float_sensitivities(
    tc: _ThermalCoeffs,
    k_steps: int,
) -> tuple[list[float], list[float]]:
    """Precompute multi-step free-float (q_cool=0) cooling sensitivities (sa, sp)."""
    sa: list[float] = [0.0] * (k_steps + 1)
    sp: list[float] = [0.0] * (k_steps + 1)
    sa[0] = tc.k_a
    sp[0] = tc.k_p
    m11 = tc.m11
    m12 = tc.m12
    m21 = tc.m21
    m22 = tc.m22
    for j in range(k_steps):
        sa_j = sa[j]
        sp_j = sp[j]
        sa[j + 1] = m11 * sa_j + m12 * sp_j
        sp[j + 1] = m21 * sa_j + m22 * sp_j
    return sa, sp


def _build_lookahead_signals(
    sc: _Scenario,
    base_total_cool_kwh: float,
    e_end_target: float,
) -> _LookaheadSignals:
    """Precompute O(N) discounted future discharge values and wait-to-buy benchmarks."""
    n = sc.n
    tc = sc.tc
    dt = sc.step_hours
    c_total = tc.c_air + tc.c_prod
    r_step = 1.0 / (1.0 + dt * tc.ua_wall / c_total)

    c_imp: list[float] = [0.0] * n
    c_pv: list[float] = [0.0] * n
    pv_cool_avail: list[float] = [0.0] * n

    for t in range(n):
        inv_cop = 1.0 / sc.cop[t]
        c_imp[t] = sc.imp_price[t] * inv_cop
        if sc.allow_export and sc.exp_price[t] >= 0.0:
            c_pv[t] = sc.exp_price[t] * inv_cop
        else:
            c_pv[t] = 0.0
        pv_net = sc.pv[t] - sc.q_def[t] - sc.aux_elec[t]
        pv_cool_avail[t] = pv_net * sc.cop[t] if pv_net > 0.0 else 0.0

    # Physical lookahead window (bounded so r_step^W never underflows and stays O(N))
    e_band = c_total * (sc.t_prod_max - sc.t_prod_min)
    avg_load_kw = max(base_total_cool_kwh / (n * dt), 1e-6)
    h_coast_steps = e_band / (avg_load_kw * dt)
    min_w = max(2, int(round(24.0 / dt)))
    max_w = max(min_w, int(round(72.0 / dt)))
    w_sell = min(n, max(min_w, min(max_w, int(round(2.5 * h_coast_steps)) + 1)))

    # Exact O(N) discounted rolling max over k in [t+1, min(n-1, t+w_sell)]:
    # v_sell[t] = max_k c_imp[k] * r_step^(k - t)
    v_sell: list[float] = [0.0] * n
    k_sell: list[int] = [n - 1] * n
    sell_dq: deque[tuple[int, float]] = deque()
    for t in range(n - 2, -1, -1):
        limit = t + w_sell
        while sell_dq and sell_dq[0][0] > limit:
            sell_dq.popleft()
        k_new = t + 1
        c_new = c_imp[k_new]
        while sell_dq:
            k_b, c_b = sell_dq[-1]
            if c_new >= c_b * (r_step ** (k_b - k_new)):
                sell_dq.pop()
            else:
                break
        sell_dq.append((k_new, c_new))
        k_f, c_f = sell_dq[0]
        v_sell[t] = c_f * (r_step ** (k_f - t))
        k_sell[t] = k_f

    # Exact O(N) discounted rolling min buy cost over short wait window:
    # buying at t beats waiting to j iff c_imp[t] < c_imp[j] * r_step^(j - t)
    w_wait = max(1, min(w_sell, int(round(12.0 / dt))))
    v_wait_buy: list[float] = [math.inf] * n
    buy_dq: deque[tuple[int, float]] = deque()
    for t in range(n - 2, -1, -1):
        limit = t + w_wait
        while buy_dq and buy_dq[0][0] > limit:
            buy_dq.popleft()
        k_new = t + 1
        c_new = c_imp[k_new]
        while buy_dq:
            k_b, c_b = buy_dq[-1]
            if c_new <= c_b * (r_step ** (k_b - k_new)):
                buy_dq.pop()
            else:
                break
        buy_dq.append((k_new, c_new))
        k_f, c_f = buy_dq[0]
        v_wait_buy[t] = c_f * (r_step ** (k_f - t))

    ff_k_max = max(4, int(round(6.0 / dt)))
    ff_sa, ff_sp = _precompute_free_float_sensitivities(tc, ff_k_max)

    # O(N) zero-waste grid pre-cooling floor e_floor_grid[t]:
    # prevents paying to over-cool thermal mass beyond what remaining heat before the
    # next cheap trough (or horizon end) can actually discharge.
    t_a_ref_heat = sc.t_setpoint
    heat_prefix: list[float] = [0.0] * (n + 1)
    acc_heat = 0.0
    for t in range(n):
        gain = tc.ua_wall * (sc.t_amb[t] - t_a_ref_heat) + sc.q_inf[t] + sc.q_def[t]
        if gain > 0.0:
            acc_heat += gain * dt
        heat_prefix[t + 1] = acc_heat

    # Next strictly cheaper step index next_lt[t] via O(N) backward monotonic stack
    next_lt: list[int] = [n] * n
    lt_stack: list[int] = []
    for t in range(n - 1, -1, -1):
        ct = c_imp[t]
        while lt_stack and c_imp[lt_stack[-1]] >= ct - 1e-12:
            lt_stack.pop()
        next_lt[t] = lt_stack[-1] if lt_stack else n
        lt_stack.append(t)

    e_box_max = tc.c_air * sc.t_air_max + tc.c_prod * sc.t_prod_max
    e_min_band = tc.c_air * sc.t_air_min + tc.c_prod * sc.t_prod_min
    total_heat = heat_prefix[n]
    e_floor_grid: list[float] = [e_min_band] * n
    for t in range(n):
        ct = c_imp[t]
        if ct < 0.0:
            e_floor_grid[t] = e_min_band
            continue
        rem_to_end = total_heat - heat_prefix[t + 1]
        ef_end = e_end_target - rem_to_end
        s = k_sell[t]
        hops = 0
        while s < n and c_imp[s] > ct + 1e-12 and hops < 16:
            s = next_lt[s]
            hops += 1
        if s < n and c_imp[s] <= ct + 1e-12:
            rem_to_trough = heat_prefix[s] - heat_prefix[t + 1]
            ef_cycle = e_box_max - rem_to_trough
            ef = ef_end if ef_end > ef_cycle else ef_cycle
        else:
            ef = ef_end
        if ef < e_min_band:
            ef = e_min_band
        e_floor_grid[t] = ef

    return _LookaheadSignals(
        c_imp=c_imp,
        c_pv=c_pv,
        pv_cool_avail=pv_cool_avail,
        v_sell=v_sell,
        k_sell=k_sell,
        v_wait_buy=v_wait_buy,
        r_step=r_step,
        avg_load_kw=avg_load_kw,
        ff_sa=ff_sa,
        ff_sp=ff_sp,
        ff_k_max=ff_k_max,
        e_floor_grid=e_floor_grid,
    )


def _compute_backward_envelope(
    sc: _Scenario,
    t_a_end_target: float,
    t_p_end_target: float,
    peak_cap_kw: float | None,
) -> _BackwardEnvelope:
    """Compute exact O(N) two-node backward reachability half-spaces.

    Propagates exact 2x2 implicit backward half-spaces under ``q_cool[t] <= q_avail[t]``
    plus cancellation-free product reachability under ``T_air[t+1] >= t_air_min`` so
    any feasible forward trajectory satisfies HACCP bounds and terminal anti-cheating
    targets across all step sizes and coupling stiffnesses.
    """
    n = sc.n
    tc = sc.tc
    q_max = sc.q_cool_max
    t_a_min = sc.t_air_min
    t_a_max = sc.t_air_max
    t_p_min = sc.t_prod_min
    t_p_max = sc.t_prod_max
    c_total = tc.c_air + tc.c_prod
    ea_w = tc.c_air / c_total
    ep_w = tc.c_prod / c_total
    e_box_max = ea_w * t_a_max + ep_w * t_p_max

    q_avail: list[float] = [q_max] * n
    if peak_cap_kw is not None:
        pv_arr = sc.pv
        q_def_arr = sc.q_def
        aux_arr = sc.aux_elec
        cop_arr = sc.cop
        for t in range(n):
            elec_budget = peak_cap_kw + pv_arr[t] - q_def_arr[t] - aux_arr[t]
            q_cap = elec_budget * cop_arr[t] if elec_budget > 0.0 else 0.0
            q_avail[t] = q_cap if q_cap < q_max else q_max

    inf = math.inf
    t_p_req: list[float] = [t_p_max] * (n + 1)
    wa_p: list[float] = [0.0] * (n + 1)
    wp_p: list[float] = [1.0] * (n + 1)
    rhs_p: list[float] = [inf] * (n + 1)
    wa_e: list[float] = [ea_w] * (n + 1)
    wp_e: list[float] = [ep_w] * (n + 1)
    rhs_e: list[float] = [inf] * (n + 1)
    wa_a: list[float] = [1.0] * (n + 1)
    wp_a: list[float] = [0.0] * (n + 1)
    rhs_a: list[float] = [inf] * (n + 1)

    # Slight inward nudge when strictly above lower bound eliminates 1e-15 terminal drift
    if t_p_end_target > t_p_min + 1e-9:
        t_p_target = t_p_end_target - 1e-11
    else:
        t_p_target = t_p_end_target
    t_p_req[n] = t_p_target
    rhs_p[n] = t_p_target

    e_target_norm = ea_w * t_a_end_target + ep_w * t_p_end_target
    e_min_norm = ea_w * t_a_min + ep_w * t_p_min
    if e_target_norm > e_min_norm + 1e-9:
        rhs_e[n] = e_target_norm - 1e-11
    else:
        rhs_e[n] = e_target_norm

    ua_ap_over_cp_dt = tc.ua_ap_over_cp_dt
    ua_wall = tc.ua_wall
    m11 = tc.m11
    m12 = tc.m12
    m21 = tc.m21
    m22 = tc.m22
    k_a = tc.k_a
    k_p = tc.k_p
    t_amb = sc.t_amb
    q_inf = sc.q_inf
    q_def = sc.q_def

    # Precompute default box-ceiling one-step backward weights (constant across t)
    s_p0 = m21 + m22
    inv_sp0 = 1.0 / s_p0
    wa_p0 = m21 * inv_sp0
    wp_p0 = m22 * inv_sp0
    box_p0 = wa_p0 * t_a_max + wp_p0 * t_p_max - 1e-12

    wa_e0_raw = ea_w * m11 + ep_w * m21
    wp_e0_raw = ea_w * m12 + ep_w * m22
    inv_se0 = 1.0 / (wa_e0_raw + wp_e0_raw)
    wa_e0 = wa_e0_raw * inv_se0
    wp_e0 = wp_e0_raw * inv_se0
    wk_e0 = ea_w * k_a + ep_w * k_p
    box_e0 = wa_e0 * t_a_max + wp_e0 * t_p_max - 1e-12

    inv_sa0 = 1.0 / (m11 + m12)
    wa_a0 = m11 * inv_sa0
    wp_a0 = m12 * inv_sa0
    box_a0 = wa_a0 * t_a_max + wp_a0 * t_p_max - 1e-12

    rp_next = rhs_p[n]
    re_next = rhs_e[n]
    ra_next = inf
    tp_next = t_p_target

    for t in range(n - 1, -1, -1):
        # 1. Exact cancellation-free product reachability given T_air[t+1] >= t_a_min
        tp_prev = tp_next + ua_ap_over_cp_dt * (tp_next - t_a_min)
        if tp_prev > t_p_max:
            tp_prev = t_p_max
        t_p_req[t] = tp_prev
        tp_next = tp_prev

        dq_t = q_avail[t] - (ua_wall * t_amb[t] + q_inf[t] + q_def[t])

        # 2. Exact 2-node power-limited product reachability half-space
        if rp_next < inf:
            wa = wa_p[t + 1]
            wp = wp_p[t + 1]
            w_a1 = wa * m11 + wp * m21
            w_p1 = wa * m12 + wp * m22
            inv_s = 1.0 / (w_a1 + w_p1)
            w_a1 *= inv_s
            w_p1 *= inv_s
            r1 = (rp_next + (wa * k_a + wp * k_p) * dq_t) * inv_s
            if r1 < w_a1 * t_a_max + w_p1 * t_p_max - 1e-12:
                wa_p[t] = w_a1
                wp_p[t] = w_p1
                rhs_p[t] = r1
                rp_next = r1
            elif tp_prev < t_p_max - 1e-12:
                wa_p[t] = 0.0
                wp_p[t] = 1.0
                rhs_p[t] = tp_prev
                rp_next = tp_prev
            else:
                rp_next = inf
        else:
            r1 = (t_p_max + k_p * dq_t) * inv_sp0
            if r1 < box_p0:
                wa_p[t] = wa_p0
                wp_p[t] = wp_p0
                rhs_p[t] = r1
                rp_next = r1
            elif tp_prev < t_p_max - 1e-12:
                wa_p[t] = 0.0
                wp_p[t] = 1.0
                rhs_p[t] = tp_prev
                rp_next = tp_prev

        # 3. Exact 2-node power-limited enthalpy reachability half-space
        if re_next < inf:
            wa = wa_e[t + 1]
            wp = wp_e[t + 1]
            w_a2 = wa * m11 + wp * m21
            w_p2 = wa * m12 + wp * m22
            inv_s = 1.0 / (w_a2 + w_p2)
            w_a2 *= inv_s
            w_p2 *= inv_s
            r2 = (re_next + (wa * k_a + wp * k_p) * dq_t) * inv_s
            if r2 < w_a2 * t_a_max + w_p2 * t_p_max - 1e-12:
                wa_e[t] = w_a2
                wp_e[t] = w_p2
                rhs_e[t] = r2
                re_next = r2
            else:
                re_next = inf
        else:
            r2 = (e_box_max + wk_e0 * dq_t) * inv_se0
            if r2 < box_e0:
                wa_e[t] = wa_e0
                wp_e[t] = wp_e0
                rhs_e[t] = r2
                re_next = r2

        # 4. Exact 2-node power-limited air-ceiling half-space (mid-horizon peak spikes)
        if ra_next < inf:
            wa = wa_a[t + 1]
            wp = wp_a[t + 1]
            w_a3 = wa * m11 + wp * m21
            w_p3 = wa * m12 + wp * m22
            inv_s = 1.0 / (w_a3 + w_p3)
            w_a3 *= inv_s
            w_p3 *= inv_s
            r3 = (ra_next + (wa * k_a + wp * k_p) * dq_t) * inv_s
            if r3 < w_a3 * t_a_max + w_p3 * t_p_max - 1e-12:
                wa_a[t] = w_a3
                wp_a[t] = w_p3
                rhs_a[t] = r3
                ra_next = r3
            else:
                ra_next = inf
        else:
            r3 = (t_a_max + k_a * dq_t) * inv_sa0
            if r3 < box_a0:
                wa_a[t] = wa_a0
                wp_a[t] = wp_a0
                rhs_a[t] = r3
                ra_next = r3

    return _BackwardEnvelope(
        t_p_req=t_p_req,
        q_avail=q_avail,
        wa_p=wa_p,
        wp_p=wp_p,
        rhs_p=rhs_p,
        wa_e=wa_e,
        wp_e=wp_e,
        rhs_e=rhs_e,
        wa_a=wa_a,
        wp_a=wp_a,
        rhs_a=rhs_a,
    )


def _run_flexible_candidate(
    sc: _Scenario,
    signals: _LookaheadSignals,
    env: _BackwardEnvelope,
    *,
    mode: str,
    spread_factor: float,
    peak_cap_kw: float | None,
    record_schedule: bool = False,
) -> tuple[_RunMetrics, list[float] | None]:
    """Run one flexible thermal-inertia DR policy candidate on exact 2-node physics.

    Modes:
      - ``"jit"``: Just-in-time loss-aware arbitrage (waits on flat plateaus, pre-cools
        right before expensive/low-COP peaks, always absorbs negative prices & PV).
      - ``"eager"``: Pre-cools whenever marginal thermal cost beats discounted future
        discharge value by ``spread_factor``.
      - ``"coast_pv"``: Coasts near upper HACCP bound while absorbing negative prices
        and profitable PV surplus, then pulls down cleanly for terminal invariant.
    """
    tc = sc.tc
    n = sc.n
    dt = sc.step_hours
    q_max = sc.q_cool_max
    t_a = sc.t_air_init
    t_p = sc.t_prod_init
    t_a_min = sc.t_air_min
    t_a_max = sc.t_air_max
    t_p_min = sc.t_prod_min
    t_p_max = sc.t_prod_max
    tol_a = _tol(max(1.0, abs(t_a_min), abs(t_a_max)))
    tol_p = _tol(max(1.0, abs(t_p_min), abs(t_p_max)))
    t_p_min_guard = t_p_min + (1e-11 if (t_p_max - t_p_min) > 1e-6 else 0.0)
    check_ff_overcool = t_a_min < t_p_min and tc.k_p > 0.0

    c_air = tc.c_air
    c_prod = tc.c_prod
    ua_wall = tc.ua_wall
    ua_ap = tc.ua_ap
    a11 = tc.a11
    a22 = tc.a22
    inv_det = 1.0 / tc.det
    k_a = tc.k_a
    k_p = tc.k_p
    inv_k_a = 1.0 / k_a
    inv_k_p = 1.0 / k_p if k_p > 0.0 else 0.0

    t_amb_arr = sc.t_amb
    q_inf_arr = sc.q_inf
    q_def_arr = sc.q_def
    aux_arr = sc.aux_elec
    pv_arr = sc.pv
    imp_price_arr = sc.imp_price
    exp_price_arr = sc.exp_price
    cop_arr = sc.cop
    allow_export = sc.allow_export
    max_export_kw = sc.max_export_kw

    t_p_req = env.t_p_req
    q_avail = env.q_avail
    wa_p = env.wa_p
    wp_p = env.wp_p
    rhs_p = env.rhs_p
    wa_e = env.wa_e
    wp_e = env.wp_e
    rhs_e = env.rhs_e
    wa_a = env.wa_a
    wp_a = env.wp_a
    rhs_a = env.rhs_a
    inf = math.inf

    c_imp = signals.c_imp
    c_pv = signals.c_pv
    pv_cool_avail = signals.pv_cool_avail
    v_sell = signals.v_sell
    k_sell = signals.k_sell
    v_wait_buy = signals.v_wait_buy
    avg_load_kw = signals.avg_load_kw
    ff_sa = signals.ff_sa
    ff_sp = signals.ff_sp
    ff_k_max = signals.ff_k_max
    e_floor_grid = signals.e_floor_grid
    inv_k_e = 1.0 / tc.k_e
    min_net_rate = 0.25 * q_max

    q_sched: list[float] | None = [0.0] * n if record_schedule else None
    cost_terms: list[float] = [0.0] * n
    peak_import = 0.0
    haccp_viol = 0
    is_coast_pv = mode == "coast_pv"
    is_eager = mode == "eager"
    n_minus_1 = n - 1

    for t in range(n):
        q_inf_t = q_inf_arr[t]
        q_def_t = q_def_arr[t]
        t_amb_t = t_amb_arr[t]

        # Inlined delta-form 2x2 free-floating step
        r1 = ua_wall * (t_amb_t - t_a) + ua_ap * (t_p - t_a) + q_inf_t + q_def_t
        r2 = ua_ap * (t_a - t_p)
        t_a_free = t_a + (a22 * r1 + ua_ap * r2) * inv_det
        t_p_free = t_p + (ua_ap * r1 + a11 * r2) * inv_det

        # Hard 1-step HACCP bounds within hardware limit q_max
        q_haccp_lo = (t_a_free - t_a_max) * inv_k_a
        q_haccp_hi = (t_a_free - t_a_min) * inv_k_a
        if k_p > 0.0:
            q_lo_p = (t_p_free - t_p_max) * inv_k_p
            q_hi_p = (t_p_free - t_p_min) * inv_k_p
            if q_lo_p > q_haccp_lo:
                q_haccp_lo = q_lo_p
            if q_hi_p < q_haccp_hi:
                q_haccp_hi = q_hi_p
        if q_haccp_lo < 0.0:
            q_haccp_lo = 0.0
        if q_haccp_hi > q_max:
            q_haccp_hi = q_max

        # Exact 2-node backward-reachability lower bounds (peak cap & terminal invariant)
        q_env_lo = q_haccp_lo
        t_next = t + 1
        tp_req_next = t_p_req[t_next]
        if k_p > 0.0 and tp_req_next < t_p_max:
            q_tp_req = (t_p_free - tp_req_next) * inv_k_p
            if q_tp_req > q_env_lo:
                q_env_lo = q_tp_req

        rhs_p_next = rhs_p[t_next]
        if rhs_p_next < inf:
            wa = wa_p[t_next]
            wp = wp_p[t_next]
            wk = wa * k_a + wp * k_p
            if wk > 0.0:
                q_req = (wa * t_a_free + wp * t_p_free - rhs_p_next) / wk
                if q_req > q_env_lo:
                    q_env_lo = q_req

        rhs_e_next = rhs_e[t_next]
        if rhs_e_next < inf:
            wa = wa_e[t_next]
            wp = wp_e[t_next]
            wk = wa * k_a + wp * k_p
            if wk > 0.0:
                q_req = (wa * t_a_free + wp * t_p_free - rhs_e_next) / wk
                if q_req > q_env_lo:
                    q_env_lo = q_req

        rhs_a_next = rhs_a[t_next]
        if rhs_a_next < inf:
            wa = wa_a[t_next]
            wp = wp_a[t_next]
            wk = wa * k_a + wp * k_p
            if wk > 0.0:
                q_req = (wa * t_a_free + wp * t_p_free - rhs_a_next) / wk
                if q_req > q_env_lo:
                    q_env_lo = q_req

        # Peak-cap upper limit (never override hard HACCP feasibility!)
        q_cap_t = q_avail[t]
        q_upper = q_cap_t if q_cap_t < q_haccp_hi else q_haccp_hi

        if q_haccp_lo > q_haccp_hi:
            q_cool = q_max if q_haccp_lo > q_max else 0.0
        elif q_env_lo >= q_upper:
            q_cool = q_env_lo if q_env_lo <= q_haccp_hi else q_haccp_hi
            if q_cool < q_haccp_lo:
                q_cool = q_haccp_lo
        else:
            q_lo_eff = q_env_lo if q_env_lo > q_haccp_lo else q_haccp_lo
            c_imp_t = c_imp[t]

            if c_imp_t < 0.0:
                _, _, _, _, cost_lo = _electrical_dispatch_step(
                    q_lo_eff,
                    cop_arr[t],
                    q_def_t,
                    aux_arr[t],
                    pv_arr[t],
                    imp_price_arr[t],
                    exp_price_arr[t],
                    allow_export,
                    max_export_kw,
                    dt,
                )
                _, _, _, _, cost_hi = _electrical_dispatch_step(
                    q_upper,
                    cop_arr[t],
                    q_def_t,
                    aux_arr[t],
                    pv_arr[t],
                    imp_price_arr[t],
                    exp_price_arr[t],
                    allow_export,
                    max_export_kw,
                    dt,
                )
                q_cool = q_upper if cost_hi < cost_lo else q_lo_eff
            else:
                q_cool = q_lo_eff
                threshold = v_sell[t] * spread_factor
                pv_q_t = pv_cool_avail[t]
                if pv_q_t > q_cool and c_pv[t] < threshold:
                    q_pv_target = pv_q_t if pv_q_t < q_upper else q_upper
                    if q_pv_target > q_cool:
                        q_cool = q_pv_target

                if not is_coast_pv and q_cool < q_upper and c_imp_t < threshold:
                    e_floor_t = e_floor_grid[t]
                    e_free_t = c_air * t_a_free + c_prod * t_p_free
                    q_grid_cap = (e_free_t - e_floor_t) * inv_k_e
                    if q_grid_cap > q_cool:
                        q_target_hi = q_grid_cap if q_grid_cap < q_upper else q_upper
                        if is_eager:
                            q_cool = q_target_hi
                        else:
                            rem_cap = (c_air * t_a + c_prod * t_p) - e_floor_t
                            if rem_cap < 0.0:
                                rem_cap = 0.0
                            net_rate = q_upper - avg_load_kw
                            if net_rate < min_net_rate:
                                net_rate = min_net_rate
                            steps_to_fill = rem_cap / (net_rate * dt)
                            if (
                                c_imp_t < v_wait_buy[t]
                                or (k_sell[t] - t) <= steps_to_fill + 1.0
                            ):
                                q_cool = q_target_hi

        # Multi-step free-float (q_cool=0) over-cooling guard when t_air_min < t_prod_min:
        # runs only when selected q_cool would drive zone air below t_prod_min.
        if (
            check_ff_overcool
            and q_cool > 0.0
            and t < n_minus_1
            and (t_a_free - k_a * q_cool) < t_p_min
        ):
            rem = n_minus_1 - t
            max_j = ff_k_max if rem > ff_k_max else rem
            ta_f = t_a_free
            tp_f = t_p_free
            q_ff_hi = q_cool
            for j in range(1, max_j + 1):
                s = t + j
                r1_s = (
                    ua_wall * (t_amb_arr[s] - ta_f)
                    + ua_ap * (tp_f - ta_f)
                    + q_inf_arr[s]
                    + q_def_arr[s]
                )
                r2_s = ua_ap * (ta_f - tp_f)
                ta_f = ta_f + (a22 * r1_s + ua_ap * r2_s) * inv_det
                tp_f = tp_f + (ua_ap * r1_s + a11 * r2_s) * inv_det
                sp_j = ff_sp[j]
                if sp_j > 0.0:
                    q_lim_j = (tp_f - t_p_min_guard) / sp_j
                    if q_lim_j < q_ff_hi:
                        q_ff_hi = q_lim_j if q_lim_j > 0.0 else 0.0
                ta_at_hi = ta_f - ff_sa[j] * q_ff_hi
                tp_at_hi = tp_f - sp_j * q_ff_hi
                if ta_at_hi >= tp_at_hi and ta_at_hi >= t_p_min_guard:
                    break
            if q_ff_hi < q_haccp_lo and q_haccp_lo <= q_max:
                q_ff_hi = q_haccp_lo
            q_cool = q_ff_hi

        # Advance state and only invoke micro-nudge when near a boundary overshoot
        t_a = t_a_free - k_a * q_cool
        t_p = t_p_free - k_p * q_cool
        if t_a > t_a_max or t_p > t_p_max or t_a < t_a_min or t_p < t_p_min:
            q_cool, t_a, t_p = _nudge_into_haccp(
                tc,
                t_a_free,
                t_p_free,
                q_cool,
                q_max,
                t_a_min,
                t_a_max,
                t_p_min,
                t_p_max,
            )
            if (
                t_a < t_a_min - tol_a
                or t_a > t_a_max + tol_a
                or t_p < t_p_min - tol_p
                or t_p > t_p_max + tol_p
            ):
                haccp_viol += 1

        if q_sched is not None:
            q_sched[t] = q_cool

        # Inlined electrical dispatch & cost
        net = q_cool / cop_arr[t] + q_def_t + aux_arr[t] - pv_arr[t]
        if net >= 0.0:
            grid_imp = net
            if grid_imp > peak_import:
                peak_import = grid_imp
            cost_terms[t] = grid_imp * imp_price_arr[t] * dt
        else:
            exp_p = exp_price_arr[t]
            if allow_export and exp_p >= 0.0:
                surplus = -net
                grid_exp = (
                    max_export_kw
                    if (max_export_kw is not None and surplus > max_export_kw)
                    else surplus
                )
                cost_terms[t] = -grid_exp * exp_p * dt
            else:
                cost_terms[t] = 0.0

    energy_cost = math.fsum(cost_terms)
    peak_cost = sc.peak_charge * peak_import
    total_cost = energy_cost + peak_cost
    stored_cold = c_air * (t_p_max - t_a) + c_prod * (t_p_max - t_p)

    metrics = _RunMetrics(
        total_cost_eur=total_cost,
        energy_cost_eur=energy_cost,
        peak_demand_cost_eur=peak_cost,
        peak_grid_import_kw=peak_import,
        haccp_violations=haccp_viol,
        terminal_air_c=t_a,
        terminal_prod_c=t_p,
        terminal_stored_cold_kwh=stored_cold,
        strategy=f"{mode}_sf{spread_factor:.2f}",
        peak_cap_kw=peak_cap_kw,
    )
    return metrics, q_sched


def _is_valid_flexible_candidate(
    cand: _RunMetrics,
    base: _RunMetrics,
    c_total: float,
) -> bool:
    """Verify strict HACCP and terminal thermal-state anti-cheating invariants."""
    if cand.haccp_violations > base.haccp_violations:
        return False
    tol_t = _tol(max(1.0, abs(base.terminal_prod_c)))
    if cand.terminal_prod_c > base.terminal_prod_c + tol_t:
        return False
    tol_e = _tol(max(1.0, abs(base.terminal_stored_cold_kwh), c_total))
    if cand.terminal_stored_cold_kwh < base.terminal_stored_cold_kwh - tol_e:
        return False
    return True


def _optimize_flexible_schedule(
    sc: _Scenario,
    base_sched: list[float],
    base_metrics: _RunMetrics,
    base_total_cool_kwh: float,
) -> tuple[list[float], str, float | None]:
    """Select the lowest-cost valid flexible DR schedule, guaranteed <= baseline."""
    e_end_target = (
        sc.tc.c_air * base_metrics.terminal_air_c
        + sc.tc.c_prod * base_metrics.terminal_prod_c
    )
    signals = _build_lookahead_signals(sc, base_total_cool_kwh, e_end_target)
    c_total = sc.tc.c_air + sc.tc.c_prod

    best_metrics = base_metrics
    best_cfg: tuple[str, float, float | None] | None = None

    def _try_candidate(
        mode: str,
        spread_factor: float,
        p_cap: float | None,
        env: _BackwardEnvelope,
    ) -> _RunMetrics:
        nonlocal best_metrics, best_cfg
        cand, _ = _run_flexible_candidate(
            sc,
            signals,
            env,
            mode=mode,
            spread_factor=spread_factor,
            peak_cap_kw=p_cap,
            record_schedule=False,
        )
        if _is_valid_flexible_candidate(cand, base_metrics, c_total):
            if cand.total_cost_eur < best_metrics.total_cost_eur - 1e-12 or (
                abs(cand.total_cost_eur - best_metrics.total_cost_eur) <= 1e-12
                and cand.peak_grid_import_kw < best_metrics.peak_grid_import_kw - 1e-12
            ):
                best_metrics = cand
                best_cfg = (mode, spread_factor, p_cap)
        return cand

    # Stage 1: Unconstrained-peak arbitrage candidates
    unconstrained_modes: tuple[tuple[str, float], ...] = (
        ("jit", 1.0),
        ("eager", 1.0),
        ("jit", 0.92),
        ("coast_pv", 1.0),
    )
    env_inf = _compute_backward_envelope(
        sc,
        base_metrics.terminal_air_c,
        base_metrics.terminal_prod_c,
        peak_cap_kw=None,
    )
    for mode, sf in unconstrained_modes:
        _try_candidate(mode, sf, None, env_inf)

    # Stage 2: Peak-demand-charge cap optimization (when peak tariff > 0)
    if sc.peak_charge > 0.0 and base_metrics.peak_grid_import_kw > 0.0:
        p_hi = max(base_metrics.peak_grid_import_kw, best_metrics.peak_grid_import_kw)
        lead_mode = best_cfg[0] if best_cfg is not None else "jit"
        lead_sf = best_cfg[1] if best_cfg is not None else 1.0

        # Uncontrollable net base electrical floor
        p_floor = 0.0
        for t in range(sc.n):
            unctrl = sc.q_def[t] + sc.aux_elec[t] - sc.pv[t]
            if unctrl > p_floor:
                p_floor = unctrl

        if p_hi > p_floor + 1e-9:
            # Binary search for lowest feasible peak cap (6 iterations)
            lo = p_floor
            hi = p_hi
            best_feas_cap = hi
            for _ in range(6):
                mid = 0.5 * (lo + hi)
                env_mid = _compute_backward_envelope(
                    sc,
                    base_metrics.terminal_air_c,
                    base_metrics.terminal_prod_c,
                    peak_cap_kw=mid,
                )
                cand = _try_candidate(lead_mode, lead_sf, mid, env_mid)
                if _is_valid_flexible_candidate(
                    cand, base_metrics, c_total
                ) and cand.peak_grid_import_kw <= mid + _tol(max(1.0, mid)):
                    best_feas_cap = mid
                    hi = mid
                else:
                    lo = mid

            # Probe a spread above minimum feasible cap for optimal energy+peak tradeoff
            span = p_hi - best_feas_cap
            probe_caps = (
                best_feas_cap,
                best_feas_cap + 0.20 * span,
                best_feas_cap + 0.55 * span,
            )
            for cap in probe_caps:
                env_cap = _compute_backward_envelope(
                    sc,
                    base_metrics.terminal_air_c,
                    base_metrics.terminal_prod_c,
                    peak_cap_kw=cap,
                )
                if lead_mode != "eager":
                    _try_candidate("eager", 1.0, cap, env_cap)
                if lead_mode != "coast_pv":
                    _try_candidate("coast_pv", 1.0, cap, env_cap)
                if cap > best_feas_cap:
                    _try_candidate(lead_mode, lead_sf, cap, env_cap)

    if best_cfg is None:
        return list(base_sched), "baseline_fallback", None

    win_mode, win_sf, win_cap = best_cfg
    env_win = _compute_backward_envelope(
        sc,
        base_metrics.terminal_air_c,
        base_metrics.terminal_prod_c,
        peak_cap_kw=win_cap,
    )
    _, win_sched = _run_flexible_candidate(
        sc,
        signals,
        env_win,
        mode=win_mode,
        spread_factor=win_sf,
        peak_cap_kw=win_cap,
        record_schedule=True,
    )
    assert win_sched is not None
    return win_sched, f"{win_mode}_sf{win_sf:.2f}", win_cap


# ---------------------------------------------------------------------------
# 4. Public Entry Point (Dict In / Dict Out)
# ---------------------------------------------------------------------------
def _parse_scenario(params: Mapping[str, Any]) -> _Scenario:
    """Validate input dictionary and return an immutable ``_Scenario``."""
    if not isinstance(params, Mapping):
        raise ValueError(f"params must be a mapping, got {type(params).__name__}")

    required_keys = (
        "t_ambient_c",
        "import_price_eur_per_kwh",
        "c_air_kwh_per_k",
        "c_product_kwh_per_k",
        "ua_wall_kw_per_k",
        "ua_air_product_kw_per_k",
        "q_cool_max_kw",
        "t_product_min_c",
        "t_product_max_c",
    )
    for key in required_keys:
        if key not in params:
            raise ValueError(f"Missing required parameter: {key}")

    t_amb = _require_series(params["t_ambient_c"], "t_ambient_c")
    n = len(t_amb)
    imp_price = _expand_series(
        params["import_price_eur_per_kwh"], "import_price_eur_per_kwh", n
    )
    if not isinstance(params["import_price_eur_per_kwh"], Sequence) or isinstance(
        params["import_price_eur_per_kwh"], (str, bytes, bytearray)
    ):
        raise ValueError(
            "import_price_eur_per_kwh must be a sequence matching t_ambient_c length"
        )

    q_inf = _expand_series(
        params.get("q_infiltration_kw", 0.0), "q_infiltration_kw", n, non_negative=True
    )
    q_def = _expand_series(
        params.get("defrost_heat_kw", 0.0), "defrost_heat_kw", n, non_negative=True
    )
    aux_elec = _expand_series(
        params.get("aux_elec_kw", 0.0), "aux_elec_kw", n, non_negative=True
    )
    pv = _expand_series(params.get("pv_kw", 0.0), "pv_kw", n, non_negative=True)
    exp_price = _expand_series(
        params.get("export_price_eur_per_kwh", 0.0), "export_price_eur_per_kwh", n
    )
    ef = _expand_series(
        params.get(
            "grid_emission_factor_kg_per_kwh", _DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH
        ),
        "grid_emission_factor_kg_per_kwh",
        n,
        non_negative=True,
    )

    step_hours = _require_finite_float(
        params.get("step_hours", _DEFAULT_STEP_HOURS), "step_hours"
    )
    if step_hours <= 0.0:
        raise ValueError(f"step_hours must be > 0, got {step_hours}")

    c_air = _require_finite_float(params["c_air_kwh_per_k"], "c_air_kwh_per_k")
    c_prod = _require_finite_float(params["c_product_kwh_per_k"], "c_product_kwh_per_k")
    ua_wall = _require_finite_float(params["ua_wall_kw_per_k"], "ua_wall_kw_per_k")
    ua_ap = _require_finite_float(
        params["ua_air_product_kw_per_k"], "ua_air_product_kw_per_k"
    )
    q_cool_max = _require_finite_float(params["q_cool_max_kw"], "q_cool_max_kw")

    if c_air <= 0.0:
        raise ValueError(f"c_air_kwh_per_k must be > 0, got {c_air}")
    if c_prod <= 0.0:
        raise ValueError(f"c_product_kwh_per_k must be > 0, got {c_prod}")
    if ua_wall < 0.0:
        raise ValueError(f"ua_wall_kw_per_k must be >= 0, got {ua_wall}")
    if ua_ap < 0.0:
        raise ValueError(f"ua_air_product_kw_per_k must be >= 0, got {ua_ap}")
    if q_cool_max <= 0.0:
        raise ValueError(f"q_cool_max_kw must be > 0, got {q_cool_max}")

    t_p_min = _require_finite_float(params["t_product_min_c"], "t_product_min_c")
    t_p_max = _require_finite_float(params["t_product_max_c"], "t_product_max_c")
    if t_p_min >= t_p_max:
        raise ValueError(
            f"t_product_min_c ({t_p_min}) must be < t_product_max_c ({t_p_max})"
        )

    t_a_min = (
        t_p_min
        if "t_air_min_c" not in params
        else _require_finite_float(params["t_air_min_c"], "t_air_min_c")
    )
    t_a_max = (
        t_p_max
        if "t_air_max_c" not in params
        else _require_finite_float(params["t_air_max_c"], "t_air_max_c")
    )
    if t_a_min >= t_a_max:
        raise ValueError(f"t_air_min_c ({t_a_min}) must be < t_air_max_c ({t_a_max})")

    overlap_min = t_a_min if t_a_min > t_p_min else t_p_min
    overlap_max = t_a_max if t_a_max < t_p_max else t_p_max
    if overlap_min >= overlap_max:
        raise ValueError(
            f"Air band [{t_a_min}, {t_a_max}] and product band "
            f"[{t_p_min}, {t_p_max}] must have a non-empty overlap"
        )

    if "t_setpoint_c" in params:
        t_setpoint = _require_finite_float(params["t_setpoint_c"], "t_setpoint_c")
    else:
        t_setpoint = overlap_max - _SETPOINT_HEADROOM_FRACTION * (
            overlap_max - overlap_min
        )
    if t_setpoint < overlap_min or t_setpoint > overlap_max:
        raise ValueError(
            f"t_setpoint_c ({t_setpoint}) must lie inside shared HACCP band "
            f"[{overlap_min}, {overlap_max}]"
        )

    t_air_init = (
        t_setpoint
        if "t_air_init_c" not in params
        else _require_finite_float(params["t_air_init_c"], "t_air_init_c")
    )
    if t_air_init < t_a_min or t_air_init > t_a_max:
        raise ValueError(
            f"t_air_init_c ({t_air_init}) must lie inside [{t_a_min}, {t_a_max}]"
        )

    t_prod_init = (
        t_setpoint
        if "t_product_init_c" not in params
        else _require_finite_float(params["t_product_init_c"], "t_product_init_c")
    )
    if t_prod_init < t_p_min or t_prod_init > t_p_max:
        raise ValueError(
            f"t_product_init_c ({t_prod_init}) must lie inside [{t_p_min}, {t_p_max}]"
        )

    refrigerant = params.get("refrigerant", "co2_r744")
    if not isinstance(refrigerant, str) or refrigerant not in _SUPPORTED_REFRIGERANTS:
        raise ValueError(
            f"refrigerant must be one of {sorted(_SUPPORTED_REFRIGERANTS)}, "
            f"got {refrigerant!r}"
        )

    t_air_ref = (
        t_setpoint
        if params.get("t_air_ref_c") is None
        else _require_finite_float(params["t_air_ref_c"], "t_air_ref_c")
    )
    dt_evap = _require_finite_float(
        params.get("dt_evap_k", _DEFAULT_DT_EVAP_K), "dt_evap_k"
    )
    dt_cond = _require_finite_float(
        params.get("dt_cond_k", _DEFAULT_DT_COND_K), "dt_cond_k"
    )
    eta_carnot_raw = params.get("eta_carnot")
    eta_carnot = (
        None
        if eta_carnot_raw is None
        else _require_finite_float(eta_carnot_raw, "eta_carnot")
    )
    cop_min = _require_finite_float(params.get("cop_min", _DEFAULT_COP_MIN), "cop_min")
    cop_max = _require_finite_float(params.get("cop_max", _DEFAULT_COP_MAX), "cop_max")
    co2_trans = _require_finite_float(
        params.get("co2_transition_c", _DEFAULT_CO2_TRANSITION_C), "co2_transition_c"
    )
    co2_crit = _require_finite_float(
        params.get("co2_critical_c", _DEFAULT_CO2_CRITICAL_C), "co2_critical_c"
    )
    co2_s1 = _require_finite_float(
        params.get("co2_transition_slope_per_k", _DEFAULT_CO2_TRANSITION_SLOPE_PER_K),
        "co2_transition_slope_per_k",
    )
    co2_s2 = _require_finite_float(
        params.get(
            "co2_transcritical_slope_per_k", _DEFAULT_CO2_TRANSCRITICAL_SLOPE_PER_K
        ),
        "co2_transcritical_slope_per_k",
    )

    cop_profile = [
        calculate_refrigeration_cop(
            refrigerant=refrigerant,
            t_air_ref_c=t_air_ref,
            t_ambient_c=t_amb_i,
            dt_evap_k=dt_evap,
            dt_cond_k=dt_cond,
            eta_carnot=eta_carnot,
            cop_min=cop_min,
            cop_max=cop_max,
            co2_transition_c=co2_trans,
            co2_critical_c=co2_crit,
            co2_transition_slope_per_k=co2_s1,
            co2_transcritical_slope_per_k=co2_s2,
        )
        for t_amb_i in t_amb
    ]

    peak_charge = _require_finite_float(
        params.get("peak_demand_charge_eur_per_kw", 0.0),
        "peak_demand_charge_eur_per_kw",
    )
    if peak_charge < 0.0:
        raise ValueError(
            f"peak_demand_charge_eur_per_kw must be >= 0, got {peak_charge}"
        )

    allow_export = _require_bool(
        params.get("allow_grid_export", True), "allow_grid_export"
    )
    max_export_raw = params.get("max_grid_export_kw")
    max_export_kw: float | None = None
    if max_export_raw is not None:
        max_export_kw = _require_finite_float(max_export_raw, "max_grid_export_kw")
        if max_export_kw < 0.0:
            raise ValueError(f"max_grid_export_kw must be >= 0, got {max_export_kw}")

    include_ts = _require_bool(
        params.get("include_timeseries", True), "include_timeseries"
    )

    tc = _build_thermal_coeffs(c_air, c_prod, ua_wall, ua_ap, step_hours)
    return _Scenario(
        n=n,
        step_hours=step_hours,
        refrigerant=refrigerant,
        tc=tc,
        q_cool_max=q_cool_max,
        t_air_min=t_a_min,
        t_air_max=t_a_max,
        t_prod_min=t_p_min,
        t_prod_max=t_p_max,
        t_setpoint=t_setpoint,
        t_air_init=t_air_init,
        t_prod_init=t_prod_init,
        t_amb=t_amb,
        q_inf=q_inf,
        q_def=q_def,
        aux_elec=aux_elec,
        pv=pv,
        imp_price=imp_price,
        exp_price=exp_price,
        ef=ef,
        cop=cop_profile,
        peak_charge=peak_charge,
        allow_export=allow_export,
        max_export_kw=max_export_kw,
        include_timeseries=include_ts,
    )


def calculate_cold_chain_refrigeration_dr(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run baseline vs flexible HACCP-safe cold-chain thermal-inertia DR analysis.

    Args:
        params: Input configuration dictionary containing ambient temperature profile
            (°C), electricity import prices (EUR/kWh), two-node thermal parameters
            (kWh/K, kW/K), HACCP temperature limits (°C), refrigeration plant specs
            (``"co2_r744"`` or ``"ammonia_r717"``), optional PV/defrost/infiltration/
            auxiliary profiles, and optional peak demand charges (EUR/kW).

    Returns:
        Dictionary containing ``baseline`` and ``flexible`` dispatch summaries
        (plus per-step timeseries when ``include_timeseries=True``), thermal-battery
        capacity, and baseline-delta ``kpis``.
    """
    sc = _parse_scenario(params)

    # 1. Baseline thermostatic-hold dispatch
    base_sched = _simulate_baseline_schedule(sc)
    base_summary, base_metrics = _evaluate_schedule_full(
        sc, base_sched, strategy="baseline_thermostatic", peak_cap_kw=None
    )

    # 2. Flexible thermal-inertia DR dispatch (guaranteed dominance over baseline)
    flex_sched, flex_strategy, flex_peak_cap = _optimize_flexible_schedule(
        sc, base_sched, base_metrics, base_summary["total_cooling_kwh_th"]
    )
    flex_summary, flex_metrics = _evaluate_schedule_full(
        sc, flex_sched, strategy=flex_strategy, peak_cap_kw=flex_peak_cap
    )
    flex_summary["selected_strategy"] = flex_strategy
    flex_summary["peak_cap_kw"] = flex_peak_cap

    # 3. Baseline-delta KPIs & invariants
    c_total = sc.tc.c_air + sc.tc.c_prod
    thermal_battery_kwh_th = c_total * (sc.t_prod_max - sc.t_prod_min)
    product_thermal_kwh_th = sc.tc.c_prod * (sc.t_prod_max - sc.t_prod_min)

    cost_savings_eur = base_metrics.total_cost_eur - flex_metrics.total_cost_eur
    cost_savings_pct = (
        (cost_savings_eur / abs(base_metrics.total_cost_eur)) * 100.0
        if abs(base_metrics.total_cost_eur) > 1e-12
        else 0.0
    )
    energy_cost_savings_eur = (
        base_metrics.energy_cost_eur - flex_metrics.energy_cost_eur
    )
    peak_demand_cost_savings_eur = (
        base_metrics.peak_demand_cost_eur - flex_metrics.peak_demand_cost_eur
    )
    elec_savings_kwh = base_summary["total_elec_kwh"] - flex_summary["total_elec_kwh"]
    grid_import_savings_kwh = (
        base_summary["total_grid_import_kwh"] - flex_summary["total_grid_import_kwh"]
    )
    peak_reduction_kw = (
        base_metrics.peak_grid_import_kw - flex_metrics.peak_grid_import_kw
    )
    peak_reduction_pct = (
        (peak_reduction_kw / base_metrics.peak_grid_import_kw) * 100.0
        if base_metrics.peak_grid_import_kw > 0.0
        else 0.0
    )
    co2_avoided_kg = base_summary["total_co2_kg"] - flex_summary["total_co2_kg"]

    term_prod_delta = flex_metrics.terminal_prod_c - base_metrics.terminal_prod_c
    term_cold_delta = (
        flex_metrics.terminal_stored_cold_kwh - base_metrics.terminal_stored_cold_kwh
    )

    cost_tol = _tol(
        max(1.0, abs(base_metrics.total_cost_eur), abs(flex_metrics.total_cost_eur))
    )
    cost_dominance_ok = (
        flex_metrics.total_cost_eur <= base_metrics.total_cost_eur + cost_tol
    )
    terminal_state_ok = _is_valid_flexible_candidate(
        flex_metrics, base_metrics, c_total
    )

    return {
        "refrigerant": sc.refrigerant,
        "step_count": sc.n,
        "step_hours": sc.step_hours,
        "horizon_hours": sc.n * sc.step_hours,
        "thermal_battery_capacity_kwh_th": thermal_battery_kwh_th,
        "product_thermal_capacity_kwh_th": product_thermal_kwh_th,
        "baseline": base_summary,
        "flexible": flex_summary,
        "kpis": {
            "cost_savings_eur": cost_savings_eur,
            "cost_savings_pct": cost_savings_pct,
            "energy_cost_savings_eur": energy_cost_savings_eur,
            "peak_demand_cost_savings_eur": peak_demand_cost_savings_eur,
            "elec_energy_savings_kwh": elec_savings_kwh,
            "grid_import_savings_kwh": grid_import_savings_kwh,
            "peak_demand_reduction_kw": peak_reduction_kw,
            "peak_demand_reduction_pct": peak_reduction_pct,
            "baseline_seasonal_cop": base_summary["seasonal_cop"],
            "flexible_seasonal_cop": flex_summary["seasonal_cop"],
            "seasonal_cop_gain": (
                flex_summary["seasonal_cop"] - base_summary["seasonal_cop"]
            ),
            "co2_avoided_kg": co2_avoided_kg,
            "baseline_haccp_compliance_pct": base_summary["haccp_compliance_pct"],
            "flexible_haccp_compliance_pct": flex_summary["haccp_compliance_pct"],
            "thermal_battery_capacity_kwh_th": thermal_battery_kwh_th,
            "terminal_product_temp_delta_c": term_prod_delta,
            "terminal_stored_cold_delta_kwh_th": term_cold_delta,
            "cost_dominance_verified": cost_dominance_ok,
            "terminal_state_verified": terminal_state_ok,
        },
    }
