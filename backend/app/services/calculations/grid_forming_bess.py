"""ENTSO-E RfG 2.0 Grid-Forming (GFM) BESS Inverters, VSM Synthetic Inertia & Weak-Grid SCR Engine.

Pure stdlib-only calculation module (zero DB access, zero I/O, zero external dependencies).
All public entry points are deterministic dict-in / dict-out functions using ``math.fsum``
exclusively for floating-point summation and full ``mypy --strict`` typing.

Capabilities:
    1. ``analytical_swing_response``: Exact closed-form 1st-order and 2nd-order linear
       coupled swing + governor response across underdamped, critically damped, and
       overdamped regimes (verification hook for numerical time-stepping).
    2. ``simulate_gfm_frequency_event``: Fixed-step RK4 coupled synchronous-grid +
       Virtual Synchronous Machine (VSM) / Grid-Following (GFL-FFR) transient frequency
       simulator with strict inverter current-ceiling and SoC energy-reserve clamping,
       ENTSO-E 500 ms sliding-window RoCoF, and RfG 2.0 compliance checks.
    3. ``compare_gfm_vs_gfl``: Side-by-side GFM vs GFL-FFR vs no-BESS contingency
       comparison quantifying RoCoF reduction, nadir/zenith improvement, and UFLS/RfG
       compliance rescue.
    4. ``evaluate_weak_grid_scr``: Weak-grid Short-Circuit Ratio (SCR), co-located
       IBR Effective SCR (ESCR), Thevenin impedance, fault-current injection headroom,
       and minimum GFM capacity / virtual inertia screening.
    5. ``calculate_grid_forming_bess``: Exact continuous-state DP arbitrage co-valuation
       (fast concave Slope-Trick DP when ``eta_d * (p - deg) <= p / eta_c`` everywhere,
       with automatic exact piecewise-linear upper-envelope DP in non-convex negative-price
       regimes under the single-mode inverter constraint ``c_t * d_t == 0``) comparing
       full-band GFL arbitrage against headroom-reserved GFM arbitrage plus stability-service
       tariffs over 8,760h / 35,040-step horizons with zero-drift ``math.fsum`` energy
       conservation.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level fallback constants
# ---------------------------------------------------------------------------

_DEFAULT_F_NOM_HZ: float = 50.0
_DEFAULT_S_SYS_MVA: float = 2000.0
_DEFAULT_H_SYS_S: float = 4.0
_DEFAULT_D_SYS_PU: float = 1.0
_DEFAULT_K_GOV_PU: float = 10.0
_DEFAULT_T_GOV_S: float = 2.0

_DEFAULT_P_RATED_MW: float = 100.0
_DEFAULT_H_VSM_S: float = 6.0
_DEFAULT_D_VSM_PU: float = 20.0
_DEFAULT_I_MAX_PU: float = 1.2
_DEFAULT_P_PRE_MW: float = 0.0
_DEFAULT_Q_PRE_MVAR: float = 0.0
_DEFAULT_E_RESERVE_MWH: float = 10.0

_DEFAULT_T_DELAY_GFL_S: float = 0.20
_DEFAULT_T_RAMP_GFL_S: float = 0.40

_DEFAULT_DT_S: float = 0.01
_DEFAULT_DURATION_S: float = 20.0
_DEFAULT_ROCOF_WINDOW_S: float = 0.50
_DEFAULT_ROCOF_LIMIT_HZ_PER_S: float = 1.0
_DEFAULT_F_NADIR_MIN_HZ: float = 49.2
_DEFAULT_F_ZENITH_MAX_HZ: float = 50.8

_DEFAULT_V_POC_KV: float = 110.0
_DEFAULT_X_OVER_R: float = 10.0
_DEFAULT_SCR_WEAK_THRESHOLD: float = 2.0
_DEFAULT_ESCR_CRITICAL_THRESHOLD: float = 1.5
_DEFAULT_ESCR_TARGET: float = 2.0
_DEFAULT_H_VSM_TARGET_S: float = 4.0

_DEFAULT_E_CAPACITY_MWH: float = 400.0
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_ETA_CHARGE: float = 0.95
_DEFAULT_ETA_DISCHARGE: float = 0.95
_DEFAULT_DEGRADATION_EUR_PER_MWH: float = 0.0
_DEFAULT_SOC_MIN: float = 0.10
_DEFAULT_SOC_MAX: float = 0.90
_DEFAULT_SOC_INIT: float = 0.50
_DEFAULT_P_HEADROOM_MW: float = 20.0
_DEFAULT_SOC_RESERVE_LO: float = 0.05
_DEFAULT_SOC_RESERVE_HI: float = 0.05
_DEFAULT_GFM_TARIFF_EUR_PER_MW_H: float = 0.0
_DEFAULT_GFM_TARIFF_EUR_PER_MVAS_H: float = 0.0

_SECONDS_PER_HOUR: float = 3600.0
_SQRT_3: float = math.sqrt(3.0)
_VALID_CONTROL_MODES: frozenset[str] = frozenset({"gfm", "gfl", "none"})
_MISSING: object = object()
_MAX_PWL_POINTS: int = 256


# ---------------------------------------------------------------------------
# Strict input validation helpers
# ---------------------------------------------------------------------------


def _require_mapping(obj: Any, name: str = "params") -> Mapping[str, Any]:
    if not isinstance(obj, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(obj).__name__}")
    return obj


def _validate_finite_number(
    raw: Any,
    name: str,
    *,
    gt: float | None = None,
    ge: float | None = None,
    lt: float | None = None,
    le: float | None = None,
) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {raw!r}")
    val = float(raw)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {raw!r}")
    if gt is not None and not (val > gt):
        raise ValueError(f"{name} must be > {gt}, got {val}")
    if ge is not None and not (val >= ge):
        raise ValueError(f"{name} must be >= {ge}, got {val}")
    if lt is not None and not (val < lt):
        raise ValueError(f"{name} must be < {lt}, got {val}")
    if le is not None and not (val <= le):
        raise ValueError(f"{name} must be <= {le}, got {val}")
    return val


def _get_float(
    params: Mapping[str, Any],
    key: str,
    default: Any = _MISSING,
    *,
    gt: float | None = None,
    ge: float | None = None,
    lt: float | None = None,
    le: float | None = None,
) -> float:
    if key not in params or params[key] is None:
        if default is _MISSING:
            raise ValueError(f"Missing required parameter: {key}")
        raw: Any = default
    else:
        raw = params[key]
    return _validate_finite_number(raw, key, gt=gt, ge=ge, lt=lt, le=le)


def _get_optional_float(
    params: Mapping[str, Any],
    key: str,
    *,
    gt: float | None = None,
    ge: float | None = None,
    lt: float | None = None,
    le: float | None = None,
) -> float | None:
    if key not in params or params[key] is None:
        return None
    return _validate_finite_number(params[key], key, gt=gt, ge=ge, lt=lt, le=le)


def _get_bool(params: Mapping[str, Any], key: str, default: bool) -> bool:
    if key not in params or params[key] is None:
        return default
    raw = params[key]
    if not isinstance(raw, bool):
        raise ValueError(f"{key} must be a bool, got {raw!r}")
    return raw


def _get_float_sequence(
    params: Mapping[str, Any],
    key: str,
    *,
    non_empty: bool = True,
    ge: float | None = None,
) -> list[float]:
    if key not in params or params[key] is None:
        raise ValueError(f"Missing required sequence parameter: {key}")
    raw = params[key]
    if isinstance(raw, (str, bytes, bytearray)) or not isinstance(raw, Sequence):
        raise ValueError(f"{key} must be a sequence of finite numbers")
    if non_empty and len(raw) == 0:
        raise ValueError(f"{key} must be non-empty")
    out: list[float] = []
    for idx, item in enumerate(raw):
        out.append(_validate_finite_number(item, f"{key}[{idx}]", ge=ge))
    return out


# ---------------------------------------------------------------------------
# Internal typed containers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _SwingEventConfig:
    control_mode: str
    f_nom_hz: float
    s_sys_mva: float
    h_sys_s: float
    d_sys_pu: float
    k_gov_pu: float
    t_gov_s: float
    p_rated_mw: float
    s_inv_mva: float
    h_vsm_s: float
    d_vsm_pu: float
    d_gfl_pu: float
    i_max_pu: float
    p_pre_mw: float
    q_pre_mvar: float
    e_reserve_mwh: float
    e_reserve_down_mwh: float
    t_delay_gfl_s: float
    t_ramp_gfl_s: float
    delta_p_mw: float
    dt_s: float
    duration_s: float
    rocof_window_s: float
    rocof_limit_hz_per_s: float
    f_nadir_min_hz: float
    f_zenith_max_hz: float
    include_timeseries: bool


@dataclass(frozen=True)
class _ArbitrageResult:
    revenue_eur: float
    gross_energy_revenue_eur: float
    degradation_cost_eur: float
    charged_grid_mwh: float
    discharged_grid_mwh: float
    conversion_losses_mwh: float
    equivalent_full_cycles: float
    soc_init: float
    soc_final: float
    soc_min_observed: float
    soc_max_observed: float
    peak_charge_mw: float
    peak_discharge_mw: float
    energy_balance_residual_mwh: float
    dispatch_mw: list[float] | None
    soc_series: list[float] | None


def _parse_swing_config(params: Mapping[str, Any]) -> _SwingEventConfig:
    p = _require_mapping(params, "params")

    raw_mode = p.get("control_mode", "gfm")
    if not isinstance(raw_mode, str) or raw_mode not in _VALID_CONTROL_MODES:
        raise ValueError(
            f"control_mode must be one of {sorted(_VALID_CONTROL_MODES)}, got {raw_mode!r}"
        )

    f_nom_hz = _get_float(p, "f_nom_hz", _DEFAULT_F_NOM_HZ, gt=0.0)
    s_sys_mva = _get_float(p, "s_sys_mva", _DEFAULT_S_SYS_MVA, gt=0.0)
    h_sys_s = _get_float(p, "h_sys_s", _DEFAULT_H_SYS_S, gt=0.0)
    d_sys_pu = _get_float(p, "d_sys_pu", _DEFAULT_D_SYS_PU, ge=0.0)
    k_gov_pu = _get_float(p, "k_gov_pu", _DEFAULT_K_GOV_PU, ge=0.0)
    t_gov_s = _get_float(p, "t_gov_s", _DEFAULT_T_GOV_S, ge=0.0)

    p_rated_mw = _get_float(p, "p_rated_mw", _DEFAULT_P_RATED_MW, ge=0.0)
    s_inv_opt = _get_optional_float(p, "s_inv_mva", ge=0.0)
    s_inv_mva = p_rated_mw if s_inv_opt is None else s_inv_opt
    if s_inv_mva < p_rated_mw:
        raise ValueError(
            f"s_inv_mva ({s_inv_mva}) must be >= p_rated_mw ({p_rated_mw})"
        )

    h_vsm_s = _get_float(p, "h_vsm_s", _DEFAULT_H_VSM_S, ge=0.0)
    d_vsm_pu = _get_float(p, "d_vsm_pu", _DEFAULT_D_VSM_PU, ge=0.0)
    d_gfl_opt = _get_optional_float(p, "d_gfl_pu", ge=0.0)
    d_gfl_pu = d_vsm_pu if d_gfl_opt is None else d_gfl_opt

    i_max_pu = _get_float(p, "i_max_pu", _DEFAULT_I_MAX_PU, gt=0.0)
    p_pre_mw = _get_float(p, "p_pre_mw", _DEFAULT_P_PRE_MW)
    q_pre_mvar = _get_float(p, "q_pre_mvar", _DEFAULT_Q_PRE_MVAR)

    s_max_mva = i_max_pu * s_inv_mva
    if abs(q_pre_mvar) > s_max_mva + 1e-12:
        raise ValueError(
            f"|q_pre_mvar| ({abs(q_pre_mvar)}) exceeds inverter transient apparent power ceiling ({s_max_mva})"
        )
    p_ceiling_mw = math.sqrt(max(0.0, s_max_mva * s_max_mva - q_pre_mvar * q_pre_mvar))
    if abs(p_pre_mw) > p_ceiling_mw + 1e-12:
        raise ValueError(
            f"|p_pre_mw| ({abs(p_pre_mw)}) exceeds inverter active power ceiling ({p_ceiling_mw})"
        )

    e_reserve_mwh = _get_float(p, "e_reserve_mwh", _DEFAULT_E_RESERVE_MWH, ge=0.0)
    e_reserve_dn_opt = _get_optional_float(p, "e_reserve_down_mwh", ge=0.0)
    e_reserve_down_mwh = e_reserve_mwh if e_reserve_dn_opt is None else e_reserve_dn_opt

    t_delay_gfl_s = _get_float(p, "t_delay_gfl_s", _DEFAULT_T_DELAY_GFL_S, ge=0.0)
    t_ramp_gfl_s = _get_float(p, "t_ramp_gfl_s", _DEFAULT_T_RAMP_GFL_S, ge=0.0)

    delta_p_mw = _get_float(p, "delta_p_mw")
    dt_s = _get_float(p, "dt_s", _DEFAULT_DT_S, gt=0.0)
    duration_s = _get_float(p, "duration_s", _DEFAULT_DURATION_S, gt=0.0)
    if dt_s > duration_s:
        raise ValueError(f"dt_s ({dt_s}) must be <= duration_s ({duration_s})")

    rocof_window_s = _get_float(p, "rocof_window_s", _DEFAULT_ROCOF_WINDOW_S, gt=0.0)
    rocof_limit_hz_per_s = _get_float(
        p, "rocof_limit_hz_per_s", _DEFAULT_ROCOF_LIMIT_HZ_PER_S, gt=0.0
    )
    f_nadir_min_hz = _get_float(p, "f_nadir_min_hz", _DEFAULT_F_NADIR_MIN_HZ, gt=0.0)
    f_zenith_max_hz = _get_float(p, "f_zenith_max_hz", _DEFAULT_F_ZENITH_MAX_HZ, gt=0.0)
    if f_nadir_min_hz >= f_zenith_max_hz:
        raise ValueError(
            f"f_nadir_min_hz ({f_nadir_min_hz}) must be < f_zenith_max_hz ({f_zenith_max_hz})"
        )

    include_timeseries = _get_bool(p, "include_timeseries", False)

    return _SwingEventConfig(
        control_mode=raw_mode,
        f_nom_hz=f_nom_hz,
        s_sys_mva=s_sys_mva,
        h_sys_s=h_sys_s,
        d_sys_pu=d_sys_pu,
        k_gov_pu=k_gov_pu,
        t_gov_s=t_gov_s,
        p_rated_mw=p_rated_mw,
        s_inv_mva=s_inv_mva,
        h_vsm_s=h_vsm_s,
        d_vsm_pu=d_vsm_pu,
        d_gfl_pu=d_gfl_pu,
        i_max_pu=i_max_pu,
        p_pre_mw=p_pre_mw,
        q_pre_mvar=q_pre_mvar,
        e_reserve_mwh=e_reserve_mwh,
        e_reserve_down_mwh=e_reserve_down_mwh,
        t_delay_gfl_s=t_delay_gfl_s,
        t_ramp_gfl_s=t_ramp_gfl_s,
        delta_p_mw=delta_p_mw,
        dt_s=dt_s,
        duration_s=duration_s,
        rocof_window_s=rocof_window_s,
        rocof_limit_hz_per_s=rocof_limit_hz_per_s,
        f_nadir_min_hz=f_nadir_min_hz,
        f_zenith_max_hz=f_zenith_max_hz,
        include_timeseries=include_timeseries,
    )


def _neumaier_add(running_sum: float, comp: float, value: float) -> tuple[float, float]:
    """Perform one O(1) Neumaier compensated-summation step."""
    t_val = running_sum + value
    if abs(running_sum) >= abs(value):
        comp += (running_sum - t_val) + value
    else:
        comp += (value - t_val) + running_sum
    return t_val, comp


def _clamp(val: float, lo: float, hi: float) -> float:
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


# ---------------------------------------------------------------------------
# 1. Exact Analytical Closed-Form Swing Equation (Verification Hook)
# ---------------------------------------------------------------------------


def analytical_swing_response(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute exact closed-form 1st-order and 2nd-order linear swing-equation response.

    Solves the unsaturated linear coupled system + VSM + first-order governor ODE:
        ``M * d(df)/dt + D * df = delta_p + p_gov``,   ``df(0) = 0``
        ``T_gov * d(p_gov)/dt + p_gov = -K_gov * df``, ``p_gov(0) = 0``

    where ``M = 2 * (H_sys * S_sys + H_vsm * S_inv) / f_nom`` (MW*s/Hz) and
    ``D = (D_sys * S_sys + D_vsm * S_inv) / f_nom`` (MW/Hz).

    Args:
        params: Input dict supporting ``f_nom_hz``, ``s_sys_mva``, ``h_sys_s``,
            ``d_sys_pu``, ``k_gov_pu``, ``t_gov_s``, ``s_inv_mva`` (or ``p_rated_mw``),
            ``h_vsm_s``, ``d_vsm_pu``, ``delta_p_mw``, optional ``duration_s``,
            optional ``times_s`` sequence to evaluate exact ``delta_f(t)``.

    Returns:
        Dict containing ``rocof_initial_hz_per_s``, ``f_steady_state_hz``,
        ``f_extremum_hz``, ``t_extremum_s``, ``damping_regime``, ``zeta``,
        ``omega_n_rad_per_s``, and optional ``delta_f_hz`` / ``frequency_hz`` lists.
    """
    p = _require_mapping(params, "params")
    f_nom_hz = _get_float(p, "f_nom_hz", _DEFAULT_F_NOM_HZ, gt=0.0)
    s_sys_mva = _get_float(p, "s_sys_mva", _DEFAULT_S_SYS_MVA, gt=0.0)
    h_sys_s = _get_float(p, "h_sys_s", _DEFAULT_H_SYS_S, gt=0.0)
    d_sys_pu = _get_float(p, "d_sys_pu", _DEFAULT_D_SYS_PU, ge=0.0)
    k_gov_pu = _get_float(p, "k_gov_pu", _DEFAULT_K_GOV_PU, ge=0.0)
    t_gov_s = _get_float(p, "t_gov_s", _DEFAULT_T_GOV_S, ge=0.0)

    p_rated_mw = _get_float(p, "p_rated_mw", _DEFAULT_P_RATED_MW, ge=0.0)
    s_inv_opt = _get_optional_float(p, "s_inv_mva", ge=0.0)
    s_inv_mva = p_rated_mw if s_inv_opt is None else s_inv_opt
    h_vsm_s = _get_float(p, "h_vsm_s", _DEFAULT_H_VSM_S, ge=0.0)
    d_vsm_pu = _get_float(p, "d_vsm_pu", _DEFAULT_D_VSM_PU, ge=0.0)

    delta_p_mw = _get_float(p, "delta_p_mw")
    duration_s = _get_float(p, "duration_s", _DEFAULT_DURATION_S, gt=0.0)
    times_s: list[float] | None = None
    if "times_s" in p and p["times_s"] is not None:
        times_s = _get_float_sequence(p, "times_s", non_empty=True, ge=0.0)

    m_eff = 2.0 * (h_sys_s * s_sys_mva + h_vsm_s * s_inv_mva) / f_nom_hz
    d_inst = (d_sys_pu * s_sys_mva + d_vsm_pu * s_inv_mva) / f_nom_hz
    k_gov = (k_gov_pu * s_sys_mva) / f_nom_hz
    d_total = d_inst + k_gov

    rocof_initial = delta_p_mw / m_eff

    def _eval_first_order(t_val: float, damping: float) -> float:
        if damping == 0.0:
            return (delta_p_mw / m_eff) * t_val
        return (delta_p_mw / damping) * (1.0 - math.exp(-(damping / m_eff) * t_val))

    if t_gov_s == 0.0 or k_gov == 0.0:
        d_eff = d_total if t_gov_s == 0.0 else d_inst
        regime = "first_order"
        zeta: float | None = None
        omega_n: float | None = None
        df_ss: float | None = (
            (delta_p_mw / d_eff)
            if d_eff > 0.0
            else (0.0 if delta_p_mw == 0.0 else None)
        )
        t_ext = duration_s if delta_p_mw != 0.0 else 0.0
        df_ext = _eval_first_order(t_ext, d_eff)

        def _eval_df(t_val: float) -> float:
            return _eval_first_order(t_val, d_eff)

    else:
        # 2nd-order ODE: M*T*x'' + (M + D*T)*x' + (D + K)*x = delta_p
        omega_n_val = math.sqrt(d_total / (m_eff * t_gov_s))
        alpha = 0.5 * (1.0 / t_gov_s + d_inst / m_eff)
        zeta_val = alpha / omega_n_val
        beta = 0.5 * (d_inst / m_eff - 1.0 / t_gov_s)
        df_ss_val = delta_p_mw / d_total
        df_ss = df_ss_val
        zeta = zeta_val
        omega_n = omega_n_val

        tol_crit = 1e-9
        if zeta_val < 1.0 - tol_crit:
            regime = "underdamped"
            omega_d = math.sqrt(max(0.0, omega_n_val * omega_n_val - alpha * alpha))
            coef_a = -df_ss_val
            coef_b = (delta_p_mw / m_eff - alpha * df_ss_val) / omega_d

            def _eval_df(t_val: float) -> float:
                decay = math.exp(-alpha * t_val)
                return df_ss_val + decay * (
                    coef_a * math.cos(omega_d * t_val)
                    + coef_b * math.sin(omega_d * t_val)
                )

            if delta_p_mw == 0.0:
                t_ext = 0.0
            else:
                t_cand = math.atan2(omega_d, beta) / omega_d
                t_ext = t_cand if t_cand <= duration_s else duration_s
            df_ext = _eval_df(t_ext)

        elif abs(zeta_val - 1.0) <= tol_crit:
            regime = "critically_damped"
            coef_a = -df_ss_val
            coef_b = delta_p_mw / m_eff - alpha * df_ss_val

            def _eval_df(t_val: float) -> float:
                return df_ss_val + math.exp(-alpha * t_val) * (coef_a + coef_b * t_val)

            if delta_p_mw == 0.0:
                t_ext = 0.0
            elif beta > 0.0:
                t_cand = 1.0 / beta
                t_ext = t_cand if t_cand <= duration_s else duration_s
            else:
                t_ext = duration_s
            df_ext = _eval_df(t_ext)

        else:
            regime = "overdamped"
            gamma = math.sqrt(max(0.0, alpha * alpha - omega_n_val * omega_n_val))
            r1 = -alpha + gamma
            r2 = -alpha - gamma
            c1 = (delta_p_mw / m_eff + r2 * df_ss_val) / (2.0 * gamma)
            c2 = -df_ss_val - c1

            def _eval_df(t_val: float) -> float:
                return df_ss_val + c1 * math.exp(r1 * t_val) + c2 * math.exp(r2 * t_val)

            if delta_p_mw == 0.0:
                t_ext = 0.0
            else:
                denom = r1 * c1
                ratio = -(r2 * c2) / denom if denom != 0.0 else 0.0
                if ratio > 1.0:
                    t_cand = math.log(ratio) / (2.0 * gamma)
                    t_ext = t_cand if t_cand <= duration_s else duration_s
                else:
                    t_ext = duration_s
            df_ext = _eval_df(t_ext)

    result: dict[str, Any] = {
        "f_nom_hz": f_nom_hz,
        "m_eff_mw_s_per_hz": m_eff,
        "d_inst_mw_per_hz": d_inst,
        "k_gov_mw_per_hz": k_gov,
        "rocof_initial_hz_per_s": rocof_initial,
        "damping_regime": regime,
        "zeta": zeta,
        "omega_n_rad_per_s": omega_n,
        "delta_f_steady_state_hz": df_ss,
        "f_steady_state_hz": (f_nom_hz + df_ss) if df_ss is not None else None,
        "delta_f_extremum_hz": df_ext,
        "f_extremum_hz": f_nom_hz + df_ext,
        "t_extremum_s": t_ext,
        "delta_f_end_hz": _eval_df(duration_s),
        "f_end_hz": f_nom_hz + _eval_df(duration_s),
    }
    if times_s is not None:
        df_vals = [_eval_df(t_val) for t_val in times_s]
        result["times_s"] = times_s
        result["delta_f_hz"] = df_vals
        result["frequency_hz"] = [f_nom_hz + val for val in df_vals]
    return result


# ---------------------------------------------------------------------------
# 2. Coupled System + VSM / GFL-FFR Swing-Equation Transient Simulator
# ---------------------------------------------------------------------------


def simulate_gfm_frequency_event(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate a frequency contingency with a synchronous grid and GFM/GFL BESS.

    Uses fixed-step 4th-order Runge-Kutta (RK4) integration of the coupled swing
    and first-order governor ODEs. In ``gfm`` mode, the VSM supplies instantaneous
    synthetic inertia and droop power clamped strictly by both the inverter transient
    current/apparent-power ceiling and the available SoC energy reserve. In ``gfl``
    mode, the inverter responds via delayed, ramped frequency-watt droop with zero
    instantaneous inertia.

    Args:
        params: Input configuration dict (all units explicit in parameter names).

    Returns:
        Dict with RoCoF metrics (initial, max instantaneous, 500 ms sliding window),
        frequency nadir/zenith/settling metrics, peak BESS power, clamping flags,
        trapezoidal ``math.fsum`` energy delivered, and ENTSO-E RfG 2.0 compliance flags.
    """
    cfg = _parse_swing_config(params)

    m_sys = 2.0 * cfg.h_sys_s * cfg.s_sys_mva / cfg.f_nom_hz
    d_sys = cfg.d_sys_pu * cfg.s_sys_mva / cfg.f_nom_hz
    k_gov = cfg.k_gov_pu * cfg.s_sys_mva / cfg.f_nom_hz

    bess_enabled = cfg.control_mode != "none" and cfg.s_inv_mva > 0.0
    m_vsm = (
        (2.0 * cfg.h_vsm_s * cfg.s_inv_mva / cfg.f_nom_hz)
        if (cfg.control_mode == "gfm" and bess_enabled)
        else 0.0
    )
    d_vsm = (
        (cfg.d_vsm_pu * cfg.s_inv_mva / cfg.f_nom_hz)
        if (cfg.control_mode == "gfm" and bess_enabled)
        else 0.0
    )
    d_gfl = (
        (cfg.d_gfl_pu * cfg.s_inv_mva / cfg.f_nom_hz)
        if (cfg.control_mode == "gfl" and bess_enabled)
        else 0.0
    )

    m_eff = m_sys + m_vsm
    h_eff_s = (m_eff * cfg.f_nom_hz) / (2.0 * cfg.s_sys_mva)

    s_max_mva = cfg.i_max_pu * cfg.s_inv_mva
    p_ceiling_mw = (
        math.sqrt(max(0.0, s_max_mva * s_max_mva - cfg.q_pre_mvar * cfg.q_pre_mvar))
        if bess_enabled
        else 0.0
    )
    dp_hi_cap = max(0.0, p_ceiling_mw - cfg.p_pre_mw) if bess_enabled else 0.0
    dp_lo_cap = -max(0.0, p_ceiling_mw + cfg.p_pre_mw) if bess_enabled else 0.0

    n_steps = max(1, round(cfg.duration_s / cfg.dt_s))
    dt = cfg.duration_s / n_steps
    window_steps = max(1, round(cfg.rocof_window_s / dt))
    delay_steps = round(cfg.t_delay_gfl_s / dt) if cfg.control_mode == "gfl" else 0
    inv_dt_hours = _SECONDS_PER_HOUR / dt
    half_dt_hours = 0.5 * dt / _SECONDS_PER_HOUR

    def _eval_gfm_stage(
        df_val: float, p_gov_val: float, dp_lo: float, dp_hi: float
    ) -> tuple[float, float, float, float]:
        p_gov_eff = -k_gov * df_val if cfg.t_gov_s == 0.0 else p_gov_val
        df_dot_unsat = (cfg.delta_p_mw + p_gov_eff - (d_sys + d_vsm) * df_val) / m_eff
        p_vsm_raw = -m_vsm * df_dot_unsat - d_vsm * df_val
        if p_vsm_raw > dp_hi:
            p_bess = dp_hi
            df_dot = (cfg.delta_p_mw + p_gov_eff + p_bess - d_sys * df_val) / m_sys
        elif p_vsm_raw < dp_lo:
            p_bess = dp_lo
            df_dot = (cfg.delta_p_mw + p_gov_eff + p_bess - d_sys * df_val) / m_sys
        else:
            p_bess = p_vsm_raw
            df_dot = df_dot_unsat
        p_gov_dot = (
            (-k_gov * df_val - p_gov_val) / cfg.t_gov_s if cfg.t_gov_s > 0.0 else 0.0
        )
        return df_dot, p_gov_dot, p_bess, p_vsm_raw

    def _eval_gfl_stage(
        df_val: float,
        p_gov_val: float,
        p_gfl_val: float,
        df_delayed: float,
        dp_lo: float,
        dp_hi: float,
    ) -> tuple[float, float, float, float, float]:
        p_gov_eff = -k_gov * df_val if cfg.t_gov_s == 0.0 else p_gov_val
        p_target_raw = -d_gfl * df_delayed
        p_target = _clamp(p_target_raw, dp_lo, dp_hi)
        if cfg.t_ramp_gfl_s == 0.0:
            p_bess = p_target
            p_gfl_dot = 0.0
        else:
            p_bess = _clamp(p_gfl_val, dp_lo, dp_hi)
            p_gfl_dot = (p_target - p_bess) / cfg.t_ramp_gfl_s
        df_dot = (cfg.delta_p_mw + p_gov_eff + p_bess - d_sys * df_val) / m_sys
        p_gov_dot = (
            (-k_gov * df_val - p_gov_val) / cfg.t_gov_s if cfg.t_gov_s > 0.0 else 0.0
        )
        return df_dot, p_gov_dot, p_gfl_dot, p_bess, p_target_raw

    # State initialization at t = 0
    df = 0.0
    p_gov = 0.0
    p_gfl = 0.0
    e_net_sum = 0.0
    e_net_comp = 0.0

    current_limit_hit = False
    energy_reserve_exhausted = False

    # Initial bounds at t = 0 (inductive invariant: R_0 >= 0.5 * p_0 * dt / 3600)
    dp_hi_energy_0 = cfg.e_reserve_mwh * inv_dt_hours
    dp_lo_energy_0 = -cfg.e_reserve_down_mwh * inv_dt_hours
    dp_hi_0 = min(dp_hi_cap, dp_hi_energy_0)
    dp_lo_0 = max(dp_lo_cap, dp_lo_energy_0)

    if cfg.control_mode == "gfm":
        df_dot_0, _, p_bess_0, p_raw_0 = _eval_gfm_stage(df, p_gov, dp_lo_0, dp_hi_0)
    elif cfg.control_mode == "gfl":
        df_dot_0, _, _, p_bess_0, p_raw_0 = _eval_gfl_stage(
            df, p_gov, p_gfl, 0.0, dp_lo_0, dp_hi_0
        )
    else:
        df_dot_0 = cfg.delta_p_mw / m_sys
        p_bess_0 = 0.0
        p_raw_0 = 0.0

    if bess_enabled:
        if p_raw_0 > dp_hi_cap + 1e-12 or p_raw_0 < dp_lo_cap - 1e-12:
            current_limit_hit = True
        if (dp_hi_energy_0 < dp_hi_cap and p_raw_0 > dp_hi_energy_0 + 1e-12) or (
            dp_lo_energy_0 > dp_lo_cap and p_raw_0 < dp_lo_energy_0 - 1e-12
        ):
            energy_reserve_exhausted = True

    rocof_initial = df_dot_0
    rocof_max_abs = abs(df_dot_0)
    f_nadir = cfg.f_nom_hz
    t_nadir = 0.0
    f_zenith = cfg.f_nom_hz
    t_zenith = 0.0
    peak_delta_p = p_bess_0
    peak_total_p = cfg.p_pre_mw + p_bess_0 if bess_enabled else 0.0

    # History buffers needed for sliding-window RoCoF and GFL delay
    df_hist: list[float] = [0.0]
    e_net_steps: list[float] = []
    e_dis_steps: list[float] = []
    e_abs_steps: list[float] = []

    ts_time: list[float] | None = [0.0] if cfg.include_timeseries else None
    ts_freq: list[float] | None = [cfg.f_nom_hz] if cfg.include_timeseries else None
    ts_rocof: list[float] | None = [df_dot_0] if cfg.include_timeseries else None
    ts_bess_dp: list[float] | None = [p_bess_0] if cfg.include_timeseries else None
    ts_bess_tot: list[float] | None = (
        [cfg.p_pre_mw + p_bess_0 if bess_enabled else 0.0]
        if cfg.include_timeseries
        else None
    )
    ts_gov_p: list[float] | None = [0.0] if cfg.include_timeseries else None

    p_bess_prev = p_bess_0

    for step in range(n_steps):
        e_net_cur = e_net_sum + e_net_comp
        e_rem_up = max(0.0, cfg.e_reserve_mwh - e_net_cur)
        e_rem_dn = max(0.0, cfg.e_reserve_down_mwh + e_net_cur)

        # Inductive trapezoidal energy-reserve power cap guarantees exact non-overshoot
        dp_hi_energy = max(0.0, e_rem_up * inv_dt_hours - 0.5 * max(0.0, p_bess_prev))
        dp_lo_energy = -max(0.0, e_rem_dn * inv_dt_hours - 0.5 * max(0.0, -p_bess_prev))
        dp_hi = min(dp_hi_cap, dp_hi_energy)
        dp_lo = max(dp_lo_cap, dp_lo_energy)

        if cfg.control_mode == "gfm":
            k1_f, k1_g, _, _ = _eval_gfm_stage(df, p_gov, dp_lo, dp_hi)
            k2_f, k2_g, _, _ = _eval_gfm_stage(
                df + 0.5 * dt * k1_f, p_gov + 0.5 * dt * k1_g, dp_lo, dp_hi
            )
            k3_f, k3_g, _, _ = _eval_gfm_stage(
                df + 0.5 * dt * k2_f, p_gov + 0.5 * dt * k2_g, dp_lo, dp_hi
            )
            k4_f, k4_g, _, _ = _eval_gfm_stage(
                df + dt * k3_f, p_gov + dt * k3_g, dp_lo, dp_hi
            )
            df += (dt / 6.0) * (k1_f + 2.0 * k2_f + 2.0 * k3_f + k4_f)
            if cfg.t_gov_s > 0.0:
                p_gov += (dt / 6.0) * (k1_g + 2.0 * k2_g + 2.0 * k3_g + k4_g)
            df_dot_next, _, p_bess_next, p_raw_next = _eval_gfm_stage(
                df, p_gov, dp_lo, dp_hi
            )

        elif cfg.control_mode == "gfl":
            if delay_steps == 0:
                k1_f, k1_g, k1_b, _, _ = _eval_gfl_stage(
                    df, p_gov, p_gfl, df, dp_lo, dp_hi
                )
                df2 = df + 0.5 * dt * k1_f
                k2_f, k2_g, k2_b, _, _ = _eval_gfl_stage(
                    df2,
                    p_gov + 0.5 * dt * k1_g,
                    p_gfl + 0.5 * dt * k1_b,
                    df2,
                    dp_lo,
                    dp_hi,
                )
                df3 = df + 0.5 * dt * k2_f
                k3_f, k3_g, k3_b, _, _ = _eval_gfl_stage(
                    df3,
                    p_gov + 0.5 * dt * k2_g,
                    p_gfl + 0.5 * dt * k2_b,
                    df3,
                    dp_lo,
                    dp_hi,
                )
                df4 = df + dt * k3_f
                k4_f, k4_g, k4_b, _, _ = _eval_gfl_stage(
                    df4,
                    p_gov + dt * k3_g,
                    p_gfl + dt * k3_b,
                    df4,
                    dp_lo,
                    dp_hi,
                )
                df += (dt / 6.0) * (k1_f + 2.0 * k2_f + 2.0 * k3_f + k4_f)
                if cfg.t_gov_s > 0.0:
                    p_gov += (dt / 6.0) * (k1_g + 2.0 * k2_g + 2.0 * k3_g + k4_g)
                if cfg.t_ramp_gfl_s > 0.0:
                    p_gfl = _clamp(
                        p_gfl + (dt / 6.0) * (k1_b + 2.0 * k2_b + 2.0 * k3_b + k4_b),
                        dp_lo,
                        dp_hi,
                    )
                else:
                    p_gfl = _clamp(-d_gfl * df, dp_lo, dp_hi)
                df_dot_next, _, _, p_bess_next, p_raw_next = _eval_gfl_stage(
                    df, p_gov, p_gfl, df, dp_lo, dp_hi
                )
            else:
                df_del_0 = df_hist[step - delay_steps] if step >= delay_steps else 0.0
                df_del_1 = (
                    df_hist[step + 1 - delay_steps]
                    if (step + 1) >= delay_steps
                    else 0.0
                )
                df_del_mid = 0.5 * (df_del_0 + df_del_1)

                k1_f, k1_g, k1_b, _, _ = _eval_gfl_stage(
                    df, p_gov, p_gfl, df_del_0, dp_lo, dp_hi
                )
                k2_f, k2_g, k2_b, _, _ = _eval_gfl_stage(
                    df + 0.5 * dt * k1_f,
                    p_gov + 0.5 * dt * k1_g,
                    p_gfl + 0.5 * dt * k1_b,
                    df_del_mid,
                    dp_lo,
                    dp_hi,
                )
                k3_f, k3_g, k3_b, _, _ = _eval_gfl_stage(
                    df + 0.5 * dt * k2_f,
                    p_gov + 0.5 * dt * k2_g,
                    p_gfl + 0.5 * dt * k2_b,
                    df_del_mid,
                    dp_lo,
                    dp_hi,
                )
                k4_f, k4_g, k4_b, _, _ = _eval_gfl_stage(
                    df + dt * k3_f,
                    p_gov + dt * k3_g,
                    p_gfl + dt * k3_b,
                    df_del_1,
                    dp_lo,
                    dp_hi,
                )
                df += (dt / 6.0) * (k1_f + 2.0 * k2_f + 2.0 * k3_f + k4_f)
                if cfg.t_gov_s > 0.0:
                    p_gov += (dt / 6.0) * (k1_g + 2.0 * k2_g + 2.0 * k3_g + k4_g)
                if cfg.t_ramp_gfl_s > 0.0:
                    p_gfl = _clamp(
                        p_gfl + (dt / 6.0) * (k1_b + 2.0 * k2_b + 2.0 * k3_b + k4_b),
                        dp_lo,
                        dp_hi,
                    )
                else:
                    p_gfl = _clamp(-d_gfl * df_del_1, dp_lo, dp_hi)
                df_dot_next, _, _, p_bess_next, p_raw_next = _eval_gfl_stage(
                    df, p_gov, p_gfl, df_del_1, dp_lo, dp_hi
                )

        else:
            # control_mode == "none"
            def _eval_none(df_val: float, p_gov_val: float) -> tuple[float, float]:
                p_gov_eff = -k_gov * df_val if cfg.t_gov_s == 0.0 else p_gov_val
                df_d = (cfg.delta_p_mw + p_gov_eff - d_sys * df_val) / m_sys
                pg_d = (
                    (-k_gov * df_val - p_gov_val) / cfg.t_gov_s
                    if cfg.t_gov_s > 0.0
                    else 0.0
                )
                return df_d, pg_d

            k1_f, k1_g = _eval_none(df, p_gov)
            k2_f, k2_g = _eval_none(df + 0.5 * dt * k1_f, p_gov + 0.5 * dt * k1_g)
            k3_f, k3_g = _eval_none(df + 0.5 * dt * k2_f, p_gov + 0.5 * dt * k2_g)
            k4_f, k4_g = _eval_none(df + dt * k3_f, p_gov + dt * k3_g)
            df += (dt / 6.0) * (k1_f + 2.0 * k2_f + 2.0 * k3_f + k4_f)
            if cfg.t_gov_s > 0.0:
                p_gov += (dt / 6.0) * (k1_g + 2.0 * k2_g + 2.0 * k3_g + k4_g)
            df_dot_next, _ = _eval_none(df, p_gov)
            p_bess_next = 0.0
            p_raw_next = 0.0

        if bess_enabled:
            if p_raw_next > dp_hi_cap + 1e-12 or p_raw_next < dp_lo_cap - 1e-12:
                current_limit_hit = True
            if (dp_hi_energy < dp_hi_cap and p_raw_next > dp_hi_energy + 1e-12) or (
                dp_lo_energy > dp_lo_cap and p_raw_next < dp_lo_energy - 1e-12
            ):
                energy_reserve_exhausted = True

        # Exact trapezoidal energy increment
        e_step_net = (p_bess_prev + p_bess_next) * half_dt_hours
        e_step_dis = (max(0.0, p_bess_prev) + max(0.0, p_bess_next)) * half_dt_hours
        e_step_abs = (max(0.0, -p_bess_prev) + max(0.0, -p_bess_next)) * half_dt_hours
        e_net_sum, e_net_comp = _neumaier_add(e_net_sum, e_net_comp, e_step_net)
        e_net_steps.append(e_step_net)
        e_dis_steps.append(e_step_dis)
        e_abs_steps.append(e_step_abs)

        t_now = (step + 1) * dt
        f_now = cfg.f_nom_hz + df
        df_hist.append(df)

        if abs(df_dot_next) > rocof_max_abs:
            rocof_max_abs = abs(df_dot_next)
        if f_now < f_nadir:
            f_nadir = f_now
            t_nadir = t_now
        if f_now > f_zenith:
            f_zenith = f_now
            t_zenith = t_now
        if abs(p_bess_next) > abs(peak_delta_p):
            peak_delta_p = p_bess_next
        if bess_enabled:
            tot_p_now = cfg.p_pre_mw + p_bess_next
            if abs(tot_p_now) > abs(peak_total_p):
                peak_total_p = tot_p_now

        if (
            ts_time is not None
            and ts_freq is not None
            and ts_rocof is not None
            and ts_bess_dp is not None
            and ts_bess_tot is not None
            and ts_gov_p is not None
        ):
            ts_time.append(t_now)
            ts_freq.append(f_now)
            ts_rocof.append(df_dot_next)
            ts_bess_dp.append(p_bess_next)
            ts_bess_tot.append(cfg.p_pre_mw + p_bess_next if bess_enabled else 0.0)
            ts_gov_p.append(-k_gov * df if cfg.t_gov_s == 0.0 else p_gov)

        p_bess_prev = p_bess_next

    # ENTSO-E sliding-window RoCoF (default 500 ms)
    rocof_win_signed = 0.0
    if len(df_hist) > window_steps:
        win_dt = window_steps * dt
        for idx in range(window_steps, len(df_hist)):
            slope = (df_hist[idx] - df_hist[idx - window_steps]) / win_dt
            if abs(slope) > abs(rocof_win_signed):
                rocof_win_signed = slope
    else:
        rocof_win_signed = (df_hist[-1] - df_hist[0]) / cfg.duration_s

    e_delivered_mwh = math.fsum(e_net_steps)
    e_discharged_mwh = math.fsum(e_dis_steps)
    e_absorbed_mwh = math.fsum(e_abs_steps)

    if cfg.delta_p_mw < 0.0:
        event_type = "under_frequency"
        f_extremum = f_nadir
        t_extremum = t_nadir
    elif cfg.delta_p_mw > 0.0:
        event_type = "over_frequency"
        f_extremum = f_zenith
        t_extremum = t_zenith
    else:
        event_type = "zero_step"
        f_extremum = cfg.f_nom_hz
        t_extremum = 0.0

    f_settling = cfg.f_nom_hz + df
    d_steady_unsat = d_sys + k_gov + (d_vsm if cfg.control_mode == "gfm" else d_gfl)
    f_steady_analytical: float | None = (
        cfg.f_nom_hz + cfg.delta_p_mw / d_steady_unsat
        if d_steady_unsat > 0.0
        else (cfg.f_nom_hz if cfg.delta_p_mw == 0.0 else None)
    )

    rocof_500ms_abs = abs(rocof_win_signed)
    rocof_compliant = rocof_500ms_abs <= cfg.rocof_limit_hz_per_s + 1e-12
    nadir_compliant = f_nadir >= cfg.f_nadir_min_hz - 1e-12
    zenith_compliant = f_zenith <= cfg.f_zenith_max_hz + 1e-12
    rfg_compliant = rocof_compliant and nadir_compliant and zenith_compliant

    result: dict[str, Any] = {
        "control_mode": cfg.control_mode,
        "event_type": event_type,
        "f_nom_hz": cfg.f_nom_hz,
        "delta_p_mw": cfg.delta_p_mw,
        "duration_s": cfg.duration_s,
        "dt_s": dt,
        "n_steps": n_steps,
        "h_sys_s": cfg.h_sys_s,
        "h_vsm_s": cfg.h_vsm_s if cfg.control_mode == "gfm" else 0.0,
        "h_eff_s": h_eff_s,
        "m_sys_mw_s_per_hz": m_sys,
        "m_vsm_mw_s_per_hz": m_vsm,
        "m_eff_mw_s_per_hz": m_eff,
        "rocof_initial_hz_per_s": rocof_initial,
        "rocof_max_abs_hz_per_s": rocof_max_abs,
        "rocof_500ms_hz_per_s": rocof_win_signed,
        "rocof_500ms_abs_hz_per_s": rocof_500ms_abs,
        "f_nadir_hz": f_nadir,
        "t_nadir_s": t_nadir,
        "f_zenith_hz": f_zenith,
        "t_zenith_s": t_zenith,
        "f_extremum_hz": f_extremum,
        "t_extremum_s": t_extremum,
        "f_settling_hz": f_settling,
        "f_steady_state_analytical_hz": f_steady_analytical,
        "bess_p_ceiling_mw": p_ceiling_mw,
        "bess_headroom_up_mw": dp_hi_cap,
        "bess_headroom_down_mw": -dp_lo_cap,
        "bess_peak_delta_p_mw": peak_delta_p,
        "bess_peak_abs_delta_p_mw": abs(peak_delta_p),
        "bess_peak_total_p_mw": peak_total_p,
        "current_limit_hit": current_limit_hit,
        "energy_reserve_exhausted": energy_reserve_exhausted,
        "e_delivered_mwh": e_delivered_mwh,
        "e_discharged_mwh": e_discharged_mwh,
        "e_absorbed_mwh": e_absorbed_mwh,
        "rocof_compliant": rocof_compliant,
        "nadir_compliant": nadir_compliant,
        "zenith_compliant": zenith_compliant,
        "rfg_compliant": rfg_compliant,
    }
    if cfg.include_timeseries:
        result["timeseries"] = {
            "time_s": ts_time,
            "frequency_hz": ts_freq,
            "rocof_hz_per_s": ts_rocof,
            "bess_delta_p_mw": ts_bess_dp,
            "bess_total_p_mw": ts_bess_tot,
            "governor_p_mw": ts_gov_p,
        }
    return result


# ---------------------------------------------------------------------------
# 3. GFM vs GFL Dominance Comparison
# ---------------------------------------------------------------------------


def compare_gfm_vs_gfl(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compare Grid-Forming (GFM) BESS against Grid-Following (GFL-FFR) and no-BESS.

    Runs identical contingency conditions under ``gfm``, ``gfl``, and ``none``
    modes and quantifies RoCoF reduction, frequency nadir/zenith improvement,
    and ENTSO-E RfG 2.0 compliance rescue.

    Args:
        params: Contingency, grid, and BESS parameters (same schema as
            ``simulate_gfm_frequency_event``; ``control_mode`` is ignored).

    Returns:
        Dict containing ``gfm``, ``gfl``, ``no_bess`` sub-results and dominance KPIs.
    """
    p = dict(_require_mapping(params, "params"))

    gfm_params = dict(p)
    gfm_params["control_mode"] = "gfm"
    gfm_res = simulate_gfm_frequency_event(gfm_params)

    gfl_params = dict(p)
    gfl_params["control_mode"] = "gfl"
    gfl_res = simulate_gfm_frequency_event(gfl_params)

    none_params = dict(p)
    none_params["control_mode"] = "none"
    none_res = simulate_gfm_frequency_event(none_params)

    gfl_init_abs = abs(float(gfl_res["rocof_initial_hz_per_s"]))
    gfm_init_abs = abs(float(gfm_res["rocof_initial_hz_per_s"]))
    rocof_init_red = gfl_init_abs - gfm_init_abs
    rocof_init_red_pct = (
        (rocof_init_red / gfl_init_abs) * 100.0 if gfl_init_abs > 0.0 else 0.0
    )

    gfl_500_abs = float(gfl_res["rocof_500ms_abs_hz_per_s"])
    gfm_500_abs = float(gfm_res["rocof_500ms_abs_hz_per_s"])
    rocof_500_red = gfl_500_abs - gfm_500_abs
    rocof_500_red_pct = (
        (rocof_500_red / gfl_500_abs) * 100.0 if gfl_500_abs > 0.0 else 0.0
    )

    nadir_imp_mhz = (
        float(gfm_res["f_nadir_hz"]) - float(gfl_res["f_nadir_hz"])
    ) * 1000.0
    zenith_imp_mhz = (
        float(gfl_res["f_zenith_hz"]) - float(gfm_res["f_zenith_hz"])
    ) * 1000.0

    event_type = str(gfm_res["event_type"])
    if event_type == "under_frequency":
        extremum_imp_mhz = nadir_imp_mhz
    elif event_type == "over_frequency":
        extremum_imp_mhz = zenith_imp_mhz
    else:
        extremum_imp_mhz = 0.0

    gfm_compliant = bool(gfm_res["rfg_compliant"])
    gfl_compliant = bool(gfl_res["rfg_compliant"])

    return {
        "event_type": event_type,
        "gfm": gfm_res,
        "gfl": gfl_res,
        "no_bess": none_res,
        "rocof_initial_reduction_hz_per_s": rocof_init_red,
        "rocof_initial_reduction_pct": rocof_init_red_pct,
        "rocof_500ms_reduction_hz_per_s": rocof_500_red,
        "rocof_500ms_reduction_pct": rocof_500_red_pct,
        "nadir_improvement_mhz": nadir_imp_mhz,
        "zenith_improvement_mhz": zenith_imp_mhz,
        "extremum_improvement_mhz": extremum_imp_mhz,
        "compliance_rescued": gfm_compliant and not gfl_compliant,
        "gfm_dominates_rocof": (
            gfm_init_abs <= gfl_init_abs + 1e-12 and gfm_500_abs <= gfl_500_abs + 1e-12
        ),
        "gfm_dominates_extremum": extremum_imp_mhz >= -1e-9,
    }


# ---------------------------------------------------------------------------
# 4. Weak-Grid SCR / ESCR & Fault-Current Stability Screening
# ---------------------------------------------------------------------------


def evaluate_weak_grid_scr(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate weak-grid Short-Circuit Ratio (SCR), Effective SCR (ESCR), and GFM sizing.

    Computes POI SCR, co-located IBR interaction-weighted ESCR (CIGRE TB 671 / NERC),
    Thevenin grid impedance, GFM inverter fault-current contribution and headroom,
    and minimum GFM capacity / virtual inertia required to stabilize weak grids
    (``SCR < 2.0`` / ``ESCR < 1.5``).

    Args:
        params: Input dict containing ``s_sc_mva`` (> 0), ``p_der_mw`` (> 0),
            and optional ``s_inv_mva``, ``v_poc_kv``, ``i_max_pu``, ``x_over_r_ratio``,
            ``colocated_ibrs`` (list of ``{"p_mw": float, "interaction_factor": float}``),
            ``scr_weak_threshold``, ``escr_critical_threshold``, ``escr_target``,
            ``h_vsm_target_s``, ``delta_p_ref_mw``, ``f_nom_hz``, ``rocof_limit_hz_per_s``.

    Returns:
        Dict with SCR/ESCR metrics, grid strength classification, stability flags,
        minimum required GFM capacity/inertia, Thevenin impedance, and fault-current metrics.
    """
    p = _require_mapping(params, "params")

    s_sc_mva = _get_float(p, "s_sc_mva", gt=0.0)
    p_der_mw = _get_float(p, "p_der_mw", gt=0.0)
    s_inv_opt = _get_optional_float(p, "s_inv_mva", gt=0.0)
    s_inv_mva = p_der_mw if s_inv_opt is None else s_inv_opt
    if s_inv_mva < p_der_mw:
        raise ValueError(f"s_inv_mva ({s_inv_mva}) must be >= p_der_mw ({p_der_mw})")

    v_poc_kv = _get_float(p, "v_poc_kv", _DEFAULT_V_POC_KV, gt=0.0)
    i_max_pu = _get_float(p, "i_max_pu", _DEFAULT_I_MAX_PU, gt=0.0)
    x_over_r = _get_float(p, "x_over_r_ratio", _DEFAULT_X_OVER_R, gt=0.0)

    scr_weak_thr = _get_float(
        p, "scr_weak_threshold", _DEFAULT_SCR_WEAK_THRESHOLD, gt=0.0
    )
    escr_crit_thr = _get_float(
        p, "escr_critical_threshold", _DEFAULT_ESCR_CRITICAL_THRESHOLD, gt=0.0
    )
    escr_target = _get_float(p, "escr_target", _DEFAULT_ESCR_TARGET, gt=0.0)
    h_vsm_target_s = _get_float(p, "h_vsm_target_s", _DEFAULT_H_VSM_TARGET_S, ge=0.0)
    f_nom_hz = _get_float(p, "f_nom_hz", _DEFAULT_F_NOM_HZ, gt=0.0)
    rocof_limit = _get_float(
        p, "rocof_limit_hz_per_s", _DEFAULT_ROCOF_LIMIT_HZ_PER_S, gt=0.0
    )
    delta_p_ref_opt = _get_optional_float(p, "delta_p_ref_mw", ge=0.0)

    raw_colocated = p.get("colocated_ibrs", [])
    if raw_colocated is None:
        raw_colocated = []
    if isinstance(raw_colocated, (str, bytes, bytearray)) or not isinstance(
        raw_colocated, Sequence
    ):
        raise ValueError("colocated_ibrs must be a sequence of mappings")

    coupled_terms: list[float] = [p_der_mw]
    colocated_raw_mw: list[float] = []
    for idx, entry in enumerate(raw_colocated):
        item = _require_mapping(entry, f"colocated_ibrs[{idx}]")
        p_j = _get_float(item, "p_mw", ge=0.0)
        miif = _get_float(item, "interaction_factor", 1.0, ge=0.0, le=1.0)
        colocated_raw_mw.append(p_j)
        coupled_terms.append(miif * p_j)

    p_coupled_mw = math.fsum(coupled_terms)
    colocated_total_mw = math.fsum(colocated_raw_mw)

    scr = s_sc_mva / p_der_mw
    escr = s_sc_mva / p_coupled_mw

    if escr >= 3.0:
        grid_strength = "strong"
    elif escr >= scr_weak_thr:
        grid_strength = "moderate"
    elif escr >= escr_crit_thr:
        grid_strength = "weak"
    else:
        grid_strength = "very_weak"

    is_weak_grid = (scr < scr_weak_thr) or (escr < escr_crit_thr)
    gfl_pll_instability_risk = escr < escr_crit_thr
    gfm_required = is_weak_grid

    # Short-circuit strength and minimum GFM sizing to restore target ESCR
    delta_s_sc_required_mva = max(0.0, escr_target * p_coupled_mw - s_sc_mva)
    min_gfm_capacity_mva = delta_s_sc_required_mva / i_max_pu
    gfm_sc_contribution_mva = i_max_pu * s_inv_mva
    escr_post_gfm = (s_sc_mva + gfm_sc_contribution_mva) / p_coupled_mw
    bess_restores_target_escr = escr_post_gfm >= escr_target - 1e-12

    min_inertia_from_escr = min_gfm_capacity_mva * h_vsm_target_s
    if delta_p_ref_opt is not None and delta_p_ref_opt > 0.0:
        min_inertia_from_rocof = (delta_p_ref_opt * f_nom_hz) / (2.0 * rocof_limit)
    else:
        min_inertia_from_rocof = 0.0
    min_gfm_inertia_mvas = max(min_inertia_from_escr, min_inertia_from_rocof)

    # Fault current & Thevenin impedance at POI
    i_rated_ka = s_inv_mva / (_SQRT_3 * v_poc_kv)
    i_fault_max_ka = i_max_pu * i_rated_ka
    i_fault_headroom_ka = max(0.0, i_fault_max_ka - i_rated_ka)

    z_th_ohm = (v_poc_kv * v_poc_kv) / s_sc_mva
    z_factor = math.hypot(1.0, x_over_r)
    r_th_ohm = z_th_ohm / z_factor
    x_th_ohm = z_th_ohm * (x_over_r / z_factor)
    z_th_pu = s_inv_mva / s_sc_mva

    return {
        "s_sc_mva": s_sc_mva,
        "p_der_mw": p_der_mw,
        "s_inv_mva": s_inv_mva,
        "v_poc_kv": v_poc_kv,
        "colocated_ibr_total_mw": colocated_total_mw,
        "p_coupled_mw": p_coupled_mw,
        "scr": scr,
        "escr": escr,
        "grid_strength": grid_strength,
        "is_weak_grid": is_weak_grid,
        "gfl_pll_instability_risk": gfl_pll_instability_risk,
        "gfm_required": gfm_required,
        "escr_target": escr_target,
        "delta_s_sc_required_mva": delta_s_sc_required_mva,
        "min_gfm_capacity_mva": min_gfm_capacity_mva,
        "min_gfm_inertia_mvas": min_gfm_inertia_mvas,
        "gfm_sc_contribution_mva": gfm_sc_contribution_mva,
        "escr_post_gfm": escr_post_gfm,
        "bess_restores_target_escr": bess_restores_target_escr,
        "i_rated_ka": i_rated_ka,
        "i_fault_max_ka": i_fault_max_ka,
        "i_fault_headroom_ka": i_fault_headroom_ka,
        "z_th_ohm": z_th_ohm,
        "r_th_ohm": r_th_ohm,
        "x_th_ohm": x_th_ohm,
        "z_th_pu": z_th_pu,
    }


# ---------------------------------------------------------------------------
# 5. Exact Continuous-State DP Arbitrage Solver & Headroom Co-Valuation
# ---------------------------------------------------------------------------

_PwlPoints = list[tuple[float, float]]


def _eval_pwl(pts: _PwlPoints, x: float) -> float:
    """Evaluate a continuous piecewise-linear function represented by sorted (x, y) vertices."""
    lo = 0
    hi = len(pts) - 1
    if x <= pts[0][0]:
        return pts[0][1]
    if x >= pts[hi][0]:
        return pts[hi][1]
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if pts[mid][0] <= x:
            lo = mid
        else:
            hi = mid
    x0, y0 = pts[lo]
    x1, y1 = pts[hi]
    dx = x1 - x0
    if dx <= 0.0:
        return y0 if y0 >= y1 else y1
    return y0 + (y1 - y0) * ((x - x0) / dx)


def _eval_pwl_sorted(pts: _PwlPoints, xs: Sequence[float]) -> list[float]:
    """Evaluate continuous PWL function at sorted ascending coordinates in O(|pts| + |xs|)."""
    m = len(pts)
    out: list[float] = []
    out_append = out.append
    idx = 0
    last_seg = m - 2
    x_first, y_first = pts[0]
    x_last, y_last = pts[-1]
    for x in xs:
        if x <= x_first:
            out_append(y_first)
            continue
        if x >= x_last:
            out_append(y_last)
            continue
        while idx < last_seg and pts[idx + 1][0] < x:
            idx += 1
        x0, y0 = pts[idx]
        x1, y1 = pts[idx + 1]
        dx = x1 - x0
        if dx <= 0.0:
            out_append(y0 if y0 >= y1 else y1)
        else:
            out_append(y0 + (y1 - y0) * ((x - x0) / dx))
    return out


def _simplify_pwl(pts: _PwlPoints, cap: float) -> _PwlPoints:
    """Deduplicate near-coincident vertices and prune collinear interior breakpoints."""
    if not pts:
        return [(0.0, 0.0), (cap, 0.0)]
    if len(pts) == 1:
        y_only = pts[0][1]
        return [(0.0, y_only), (cap, y_only)]

    x_tol = 1e-12 * cap
    y_first = pts[0][1]
    y_last = pts[-1][1]

    dedup: _PwlPoints = []
    dedup_append = dedup.append
    last_x = 0.0
    last_y = 0.0
    has_last = False
    y_min = y_first
    y_max = y_first
    for x, y in pts:
        if y < y_min:
            y_min = y
        if y > y_max:
            y_max = y
        if has_last and (x - last_x if x >= last_x else last_x - x) <= x_tol:
            if y > last_y:
                last_y = y
                dedup[-1] = (last_x, y)
        else:
            dedup_append((x, y))
            last_x = x
            last_y = y
            has_last = True

    n = len(dedup)
    if n <= 2:
        return [(0.0, y_first), (cap, y_last)]

    dedup[0] = (0.0, y_first)
    dedup[-1] = (cap, y_last)

    y_span = y_max - y_min
    y_abs = max(abs(y_min), abs(y_max))
    y_tol = 1e-12 * (y_span if y_span > 1e-12 * y_abs else y_abs)

    out: _PwlPoints = [dedup[0]]
    out_append = out.append
    x0, y0 = dedup[0]
    for i in range(1, n - 1):
        x1, y1 = dedup[i]
        x2, y2 = dedup[i + 1]
        dx01 = x1 - x0
        dx12 = x2 - x1
        dx02 = x2 - x0
        if dx01 <= x_tol or dx12 <= x_tol or dx02 <= x_tol:
            continue
        dy = y1 - (y0 + (y2 - y0) * (dx01 / dx02))
        if dy < 0.0:
            dy = -dy
        if dy <= y_tol:
            continue
        out_append((x1, y1))
        x0 = x1
        y0 = y1
    out_append(dedup[-1])
    return out


def _compress_pwl(
    pts: _PwlPoints, cap: float, max_points: int = _MAX_PWL_POINTS
) -> _PwlPoints:
    """Deterministically reduce PWL vertices to at most ``max_points`` via min vertical error.

    Triggered only when ``len(pts) > max_points``. Uses a lazy-deletion min-heap over
    interior vertices ordered by vertical chord deviation (preserving endpoints at
    ``0.0`` and ``cap``) so short/normal horizons remain untouched and exact while
    sustained multi-day negative-price horizons stay strictly bounded in time and memory.
    """
    n = len(pts)
    if n <= max_points or max_points < 2:
        return pts

    prev_idx = list(range(-1, n - 1))
    next_idx = list(range(1, n + 1))
    alive = [True] * n
    version = [0] * n
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]

    heap: list[tuple[float, int, int]] = []
    heap_append = heap.append
    for i in range(1, n - 1):
        dx = xs[i + 1] - xs[i - 1]
        if dx > 0.0:
            err = ys[i] - (
                ys[i - 1] + (ys[i + 1] - ys[i - 1]) * ((xs[i] - xs[i - 1]) / dx)
            )
            if err < 0.0:
                err = -err
        else:
            err = 0.0
        heap_append((err, i, 0))

    heapq.heapify(heap)
    heappop = heapq.heappop
    heappush = heapq.heappush
    remaining = n

    while remaining > max_points and heap:
        _, idx, ver = heappop(heap)
        if not alive[idx] or ver != version[idx]:
            continue
        alive[idx] = False
        remaining -= 1
        li = prev_idx[idx]
        ri = next_idx[idx]
        next_idx[li] = ri
        prev_idx[ri] = li

        if li > 0:
            next_ver = version[li] + 1
            version[li] = next_ver
            pl = prev_idx[li]
            dx = xs[ri] - xs[pl]
            if dx > 0.0:
                err = ys[li] - (ys[pl] + (ys[ri] - ys[pl]) * ((xs[li] - xs[pl]) / dx))
                if err < 0.0:
                    err = -err
            else:
                err = 0.0
            heappush(heap, (err, li, next_ver))

        if ri < n - 1:
            next_ver = version[ri] + 1
            version[ri] = next_ver
            nr = next_idx[ri]
            dx = xs[nr] - xs[li]
            if dx > 0.0:
                err = ys[ri] - (ys[li] + (ys[nr] - ys[li]) * ((xs[ri] - xs[li]) / dx))
                if err < 0.0:
                    err = -err
            else:
                err = 0.0
            heappush(heap, (err, ri, next_ver))

    reduced = [pts[i] for i in range(n) if alive[i]]
    reduced[0] = (0.0, pts[0][1])
    reduced[-1] = (cap, pts[-1][1])
    return reduced


def _sliding_max_right(g_pts: _PwlPoints, delta: float, cap: float) -> _PwlPoints:
    """Compute exact PWL function M(e) = max_{x in [e, min(cap, e + delta)]} g(x) on [0, cap]."""
    m = len(g_pts)
    if delta <= 0.0 or cap <= 0.0 or m <= 1:
        return list(g_pts)

    x_tol = 1e-12 * cap
    u_tol = x_tol if x_tol <= 0.1 * delta else 0.1 * delta
    dq_tol = x_tol if x_tol <= 0.25 * delta else 0.25 * delta
    hi_cut = cap - u_tol

    u_raw: list[float] = [p[0] for p in g_pts]
    u_raw_append = u_raw.append
    for x, _ in g_pts:
        xs = x - delta
        if u_tol < xs < hi_cut:
            u_raw_append(xs)
    u_raw.sort()

    u_grid: list[float] = []
    u_grid_append = u_grid.append
    prev_u = 0.0
    has_u = False
    for x in u_raw:
        if not has_u or x - prev_u > u_tol:
            u_grid_append(x)
            prev_u = x
            has_u = True
    if len(u_grid) < 2:
        u_grid = [0.0, cap]
    else:
        u_grid[0] = 0.0
        u_grid[-1] = cap

    a_vals = _eval_pwl_sorted(g_pts, u_grid)
    r_coords = [cap if u + delta >= cap else u + delta for u in u_grid]
    b_vals = _eval_pwl_sorted(g_pts, r_coords)

    # Monotonic deque tracking max g(x_i) over active interior breakpoints x_i in [u_{k+1}, u_k + delta]
    dq: list[int] = []
    dq_append = dq.append
    dq_pop = dq.pop
    dq_head = 0
    next_enter = 0
    res: _PwlPoints = []
    res_append = res.append
    neg_inf = -math.inf

    for k in range(len(u_grid) - 1):
        uk = u_grid[k]
        uk1 = u_grid[k + 1]
        right_lim = uk + delta + dq_tol
        while next_enter < m and g_pts[next_enter][0] <= right_lim:
            val = g_pts[next_enter][1]
            while len(dq) > dq_head and g_pts[dq[-1]][1] <= val:
                dq_pop()
            dq_append(next_enter)
            next_enter += 1
        left_lim = uk1 - dq_tol
        while dq_head < len(dq) and g_pts[dq[dq_head]][0] < left_lim:
            dq_head += 1
        h = g_pts[dq[dq_head]][1] if dq_head < len(dq) else neg_inf

        a0 = a_vals[k]
        a1 = a_vals[k + 1]
        b0 = b_vals[k]
        b1 = b_vals[k + 1]
        dx = uk1 - uk

        if k == 0:
            v0 = a0 if a0 >= b0 else b0
            if h > v0:
                v0 = h
            res_append((uk, v0))

        if dx > 0.0:
            t1 = -1.0
            t2 = -1.0
            t3 = -1.0
            cnt = 0
            da_ab = a0 - b0
            db_ab = a1 - b1
            if (da_ab > 0.0 and db_ab < 0.0) or (da_ab < 0.0 and db_ab > 0.0):
                t1 = da_ab / (da_ab - db_ab)
                cnt = 1
            if h > neg_inf:
                da_ah = a0 - h
                db_ah = a1 - h
                if (da_ah > 0.0 and db_ah < 0.0) or (da_ah < 0.0 and db_ah > 0.0):
                    tc = da_ah / (da_ah - db_ah)
                    if cnt == 0:
                        t1 = tc
                    else:
                        t2 = tc
                    cnt += 1
                da_bh = b0 - h
                db_bh = b1 - h
                if (da_bh > 0.0 and db_bh < 0.0) or (da_bh < 0.0 and db_bh > 0.0):
                    tc = da_bh / (da_bh - db_bh)
                    if cnt == 0:
                        t1 = tc
                    elif cnt == 1:
                        t2 = tc
                    else:
                        t3 = tc
                    cnt += 1
            if cnt > 0:
                if cnt == 1:
                    ts_iter: tuple[float, ...] = (t1,)
                elif cnt == 2:
                    ts_iter = (t1, t2) if t1 <= t2 else (t2, t1)
                else:
                    if t1 > t2:
                        t1, t2 = t2, t1
                    if t2 > t3:
                        t2, t3 = t3, t2
                    if t1 > t2:
                        t1, t2 = t2, t1
                    ts_iter = (t1, t2, t3)
                for tc in ts_iter:
                    va = a0 + (a1 - a0) * tc
                    vb = b0 + (b1 - b0) * tc
                    v = va if va >= vb else vb
                    if h > v:
                        v = h
                    res_append((uk + tc * dx, v))

            v1 = a1 if a1 >= b1 else b1
            if h > v1:
                v1 = h
            res_append((uk1, v1))

    return _simplify_pwl(res, cap)


def _max_pwl(f_pts: _PwlPoints, g_pts: _PwlPoints, cap: float) -> _PwlPoints:
    """Compute exact pointwise upper envelope max(f(e), g(e)) of two continuous PWL functions."""
    x_tol = 1e-12 * cap
    xs: list[float] = []
    xs_append = xs.append
    i = 0
    j = 0
    nf = len(f_pts)
    ng = len(g_pts)
    prev_x = 0.0
    has_x = False
    while i < nf or j < ng:
        if j >= ng or (i < nf and f_pts[i][0] <= g_pts[j][0]):
            x = f_pts[i][0]
            i += 1
        else:
            x = g_pts[j][0]
            j += 1
        if not has_x or x - prev_x > x_tol:
            xs_append(x)
            prev_x = x
            has_x = True
    if len(xs) < 2:
        xs = [0.0, cap]
    else:
        xs[0] = 0.0
        xs[-1] = cap

    f_vals = _eval_pwl_sorted(f_pts, xs)
    g_vals = _eval_pwl_sorted(g_pts, xs)

    out: _PwlPoints = [(xs[0], f_vals[0] if f_vals[0] >= g_vals[0] else g_vals[0])]
    out_append = out.append
    for k in range(len(xs) - 1):
        a = xs[k]
        b = xs[k + 1]
        fa = f_vals[k]
        fb = f_vals[k + 1]
        ga = g_vals[k]
        gb = g_vals[k + 1]
        da = fa - ga
        db = fb - gb
        if (da > 0.0 and db < 0.0) or (da < 0.0 and db > 0.0):
            t = da / (da - db)
            out_append((a + t * (b - a), fa + t * (fb - fa)))
        out_append((b, fb if fb >= gb else gb))
    return _simplify_pwl(out, cap)


def _solve_exact_arbitrage_pwl(
    prices: Sequence[float],
    *,
    dt_hours: float,
    p_limit_mw: float,
    e_capacity_mwh: float,
    eta_charge: float,
    eta_discharge: float,
    degradation_eur_per_mwh: float,
    soc_lo: float,
    soc_hi: float,
    soc_init: float,
    include_timeseries: bool,
) -> _ArbitrageResult:
    """Solve exact non-convex single-mode (c_t * d_t == 0) continuous-state BESS arbitrage.

    Maintains the exact continuous piecewise-linear value function ``V_t(e)`` on
    ``[0, usable_cap]`` via sliding-window maximization and pointwise upper envelope
    ``V_t(e) = max(V_t^{chg}(e), V_t^{dis}(e))``. Handles arbitrary negative prices
    where ``eta_d * (p - deg) > p / eta_c`` without losing global optimality.
    """
    n_steps = len(prices)
    e_lo = soc_lo * e_capacity_mwh
    e_hi = soc_hi * e_capacity_mwh
    usable_cap = max(0.0, e_hi - e_lo)
    e_init = soc_init * e_capacity_mwh

    delta_c = eta_charge * p_limit_mw * dt_hours
    delta_d = (p_limit_mw * dt_hours) / eta_discharge
    inv_eta_c = 1.0 / eta_charge
    inv_eta_d = 1.0 / eta_discharge

    # Backward pass: store normalized V_{t+1} (shifted so V(0) == 0 to avoid drift over long horizons)
    v_curr: _PwlPoints = [(0.0, 0.0), (usable_cap, 0.0)]
    v_next_by_step: list[_PwlPoints] = [v_curr] * n_steps

    for t in range(n_steps - 1, -1, -1):
        v_next_by_step[t] = v_curr
        price = prices[t]
        p_buy = price * inv_eta_c
        p_sell = eta_discharge * (price - degradation_eur_per_mwh)

        # Charge branch: V_chg(e) = p_buy * e + max_{x in [e, min(C, e + delta_c)]} (V(x) - p_buy * x)
        g_buy: _PwlPoints = [(x, y - p_buy * x) for x, y in v_curr]
        m_buy = _sliding_max_right(g_buy, delta_c, usable_cap)
        v_chg: _PwlPoints = [(x, y + p_buy * x) for x, y in m_buy]

        # Discharge branch via coordinate flip u = C - x:
        # V_dis(e) = p_sell * e + max_{x in [max(0, e - delta_d), e]} (V(x) - p_sell * x)
        g_sell_flip: _PwlPoints = [
            (usable_cap - x, y - p_sell * x) for x, y in reversed(v_curr)
        ]
        m_sell_flip = _sliding_max_right(g_sell_flip, delta_d, usable_cap)
        v_dis: _PwlPoints = [
            (usable_cap - u, y + p_sell * (usable_cap - u))
            for u, y in reversed(m_sell_flip)
        ]

        v_raw = _max_pwl(v_chg, v_dis, usable_cap)
        if len(v_raw) > _MAX_PWL_POINTS:
            v_raw = _compress_pwl(v_raw, usable_cap, _MAX_PWL_POINTS)
        v0 = v_raw[0][1]
        v_curr = [(x, y - v0) for x, y in v_raw]

    # Forward pass: exact single-mode policy reconstruction with Neumaier-compensated SoC tracking
    e_rel_init = _clamp(e_init - e_lo, 0.0, usable_cap)
    e_sum = e_rel_init
    e_comp = 0.0

    rev_steps: list[float] = []
    gross_rev_steps: list[float] = []
    deg_cost_steps: list[float] = []
    chg_mwh_steps: list[float] = []
    dis_mwh_steps: list[float] = []

    dispatch_mw: list[float] | None = [] if include_timeseries else None
    soc_series: list[float] | None = [] if include_timeseries else None

    soc_min_obs = soc_init
    soc_max_obs = soc_init
    peak_charge_mw = 0.0
    peak_discharge_mw = 0.0
    eps_e = 1e-12 * usable_cap

    for t in range(n_steps):
        price = prices[t]
        p_buy = price * inv_eta_c
        p_sell = eta_discharge * (price - degradation_eur_per_mwh)
        v_next = v_next_by_step[t]
        e_rel = _clamp(e_sum + e_comp, 0.0, usable_cap)

        v_idle = _eval_pwl(v_next, e_rel)
        best_val = -math.inf
        best_mode = 0  # 0 = idle, 1 = charge, -1 = discharge
        best_target = e_rel

        # Evaluate exact charge optimum over [e_rel, min(usable_cap, e_rel + delta_c)]
        hi_c = usable_cap if e_rel + delta_c >= usable_cap else e_rel + delta_c
        if hi_c > e_rel + eps_e:
            val_hi = _eval_pwl(v_next, hi_c) - p_buy * (hi_c - e_rel)
            if val_hi > best_val:
                best_val = val_hi
                best_mode = 1
                best_target = hi_c
            for xk, yk in v_next:
                if xk <= e_rel + eps_e:
                    continue
                if xk >= hi_c - eps_e:
                    break
                val_k = yk - p_buy * (xk - e_rel)
                if val_k > best_val:
                    best_val = val_k
                    best_mode = 1
                    best_target = xk

        # Evaluate exact discharge optimum over [max(0, e_rel - delta_d), e_rel]
        lo_d = 0.0 if e_rel - delta_d <= 0.0 else e_rel - delta_d
        if e_rel > lo_d + eps_e:
            val_lo = _eval_pwl(v_next, lo_d) + p_sell * (e_rel - lo_d)
            if val_lo > best_val:
                best_val = val_lo
                best_mode = -1
                best_target = lo_d
            for xk, yk in v_next:
                if xk <= lo_d + eps_e:
                    continue
                if xk >= e_rel - eps_e:
                    break
                val_k = yk + p_sell * (e_rel - xk)
                if val_k > best_val:
                    best_val = val_k
                    best_mode = -1
                    best_target = xk

        tie_scale = max(
            abs(v_idle),
            abs(best_val) if math.isfinite(best_val) else 0.0,
            abs(p_buy) * usable_cap,
            abs(p_sell) * usable_cap,
        )
        if best_val <= v_idle + 1e-12 * tie_scale:
            best_mode = 0
            best_target = e_rel

        if best_mode == 1:
            de_stored = _clamp(
                best_target - e_rel, 0.0, min(delta_c, usable_cap - e_rel)
            )
            e_grid_chg = de_stored * inv_eta_c
            p_chg = e_grid_chg / dt_hours
            p_dis = 0.0
            e_grid_dis = 0.0
            gross_rev = -price * e_grid_chg
            deg_cost = 0.0
        elif best_mode == -1:
            de_removed = _clamp(e_rel - best_target, 0.0, min(delta_d, e_rel))
            de_stored = -de_removed
            e_grid_dis = de_removed * eta_discharge
            p_dis = e_grid_dis / dt_hours
            p_chg = 0.0
            e_grid_chg = 0.0
            gross_rev = price * e_grid_dis
            deg_cost = degradation_eur_per_mwh * e_grid_dis
        else:
            de_stored = 0.0
            e_grid_chg = 0.0
            e_grid_dis = 0.0
            p_chg = 0.0
            p_dis = 0.0
            gross_rev = 0.0
            deg_cost = 0.0

        e_sum, e_comp = _neumaier_add(e_sum, e_comp, de_stored)
        e_rel_next = _clamp(e_sum + e_comp, 0.0, usable_cap)
        soc_now = (e_lo + e_rel_next) / e_capacity_mwh

        if soc_now < soc_min_obs:
            soc_min_obs = soc_now
        if soc_now > soc_max_obs:
            soc_max_obs = soc_now
        if p_chg > peak_charge_mw:
            peak_charge_mw = p_chg
        if p_dis > peak_discharge_mw:
            peak_discharge_mw = p_dis

        gross_rev_steps.append(gross_rev)
        deg_cost_steps.append(deg_cost)
        rev_steps.append(gross_rev - deg_cost)
        chg_mwh_steps.append(e_grid_chg)
        dis_mwh_steps.append(e_grid_dis)

        if dispatch_mw is not None and soc_series is not None:
            dispatch_mw.append(p_dis - p_chg)
            soc_series.append(soc_now)

    total_rev = math.fsum(rev_steps)
    total_gross_rev = math.fsum(gross_rev_steps)
    total_deg_cost = math.fsum(deg_cost_steps)
    total_chg_mwh = math.fsum(chg_mwh_steps)
    total_dis_mwh = math.fsum(dis_mwh_steps)

    e_final_mwh = e_lo + _clamp(e_sum + e_comp, 0.0, usable_cap)
    soc_final = e_final_mwh / e_capacity_mwh
    stored_net_mwh = eta_charge * total_chg_mwh - total_dis_mwh * inv_eta_d
    residual_mwh = (e_final_mwh - e_init) - stored_net_mwh
    losses_mwh = (1.0 - eta_charge) * total_chg_mwh + (inv_eta_d - 1.0) * total_dis_mwh
    efc = (total_dis_mwh * inv_eta_d) / e_capacity_mwh

    return _ArbitrageResult(
        revenue_eur=total_rev,
        gross_energy_revenue_eur=total_gross_rev,
        degradation_cost_eur=total_deg_cost,
        charged_grid_mwh=total_chg_mwh,
        discharged_grid_mwh=total_dis_mwh,
        conversion_losses_mwh=losses_mwh,
        equivalent_full_cycles=efc,
        soc_init=soc_init,
        soc_final=soc_final,
        soc_min_observed=soc_min_obs,
        soc_max_observed=soc_max_obs,
        peak_charge_mw=peak_charge_mw,
        peak_discharge_mw=peak_discharge_mw,
        energy_balance_residual_mwh=residual_mwh,
        dispatch_mw=dispatch_mw,
        soc_series=soc_series,
    )


def _solve_exact_arbitrage(
    prices: Sequence[float],
    *,
    dt_hours: float,
    p_limit_mw: float,
    e_capacity_mwh: float,
    eta_charge: float,
    eta_discharge: float,
    degradation_eur_per_mwh: float,
    soc_lo: float,
    soc_hi: float,
    soc_init: float,
    include_timeseries: bool,
) -> _ArbitrageResult:
    """Solve exact optimal continuous-state BESS arbitrage with single-mode constraint.

    Uses the fast concave Slope-Trick DP whenever ``eta_d * (p - deg) <= p / eta_c``
    holds at every step, and dispatches automatically to the exact piecewise-linear
    upper-envelope DP (``_solve_exact_arbitrage_pwl``) when negative prices enter the
    non-convex regime ``eta_d * (p - deg) > p / eta_c``. Because the exact global
    optimum is computed on the continuous feasible box
    ``[soc_lo, soc_hi] x [-p_limit_mw, +p_limit_mw]`` with ``c_t * d_t == 0``, nested
    GFM headroom bands are mathematically guaranteed to satisfy
    ``rev_gfm_arb <= rev_gfl_arb``.
    """
    n_steps = len(prices)
    e_lo = soc_lo * e_capacity_mwh
    e_hi = soc_hi * e_capacity_mwh
    usable_cap = max(0.0, e_hi - e_lo)
    e_init = soc_init * e_capacity_mwh

    if p_limit_mw == 0.0 or usable_cap <= 1e-12 * max(1.0, e_capacity_mwh):
        return _ArbitrageResult(
            revenue_eur=0.0,
            gross_energy_revenue_eur=0.0,
            degradation_cost_eur=0.0,
            charged_grid_mwh=0.0,
            discharged_grid_mwh=0.0,
            conversion_losses_mwh=0.0,
            equivalent_full_cycles=0.0,
            soc_init=soc_init,
            soc_final=soc_init,
            soc_min_observed=soc_init,
            soc_max_observed=soc_init,
            peak_charge_mw=0.0,
            peak_discharge_mw=0.0,
            energy_balance_residual_mwh=0.0,
            dispatch_mw=[0.0] * n_steps if include_timeseries else None,
            soc_series=[soc_init] * n_steps if include_timeseries else None,
        )

    inv_eta_c = 1.0 / eta_charge
    if degradation_eur_per_mwh < 0.0 or not all(
        eta_discharge * (p - degradation_eur_per_mwh) <= p * inv_eta_c for p in prices
    ):
        return _solve_exact_arbitrage_pwl(
            prices,
            dt_hours=dt_hours,
            p_limit_mw=p_limit_mw,
            e_capacity_mwh=e_capacity_mwh,
            eta_charge=eta_charge,
            eta_discharge=eta_discharge,
            degradation_eur_per_mwh=degradation_eur_per_mwh,
            soc_lo=soc_lo,
            soc_hi=soc_hi,
            soc_init=soc_init,
            include_timeseries=include_timeseries,
        )

    delta_c = eta_charge * p_limit_mw * dt_hours
    delta_d = (p_limit_mw * dt_hours) / eta_discharge
    inv_eta_d = 1.0 / eta_discharge
    width_tol = 1e-13 * usable_cap

    # Backward pass: maintain non-increasing marginal value segments [width, slope]
    # on [0, usable_cap], recording optimal charge/discharge thresholds per step.
    segments: list[list[float]] = [[usable_cap, 0.0]]
    e_buy_targets: list[float] = [0.0] * n_steps
    e_sell_targets: list[float] = [0.0] * n_steps

    for t in range(n_steps - 1, -1, -1):
        price = prices[t]
        p_buy = price * inv_eta_c
        p_sell = eta_discharge * (price - degradation_eur_per_mwh)

        # Build expanded list of segments with (delta_c, p_buy) and (delta_d, p_sell) inserted
        # in decreasing slope order while computing e_buy and e_sell thresholds.
        e_buy = 0.0
        e_sell = 0.0
        inserted_buy = False
        inserted_sell = False
        expanded: list[list[float]] = []

        for seg in segments:
            w = seg[0]
            s = seg[1]
            if not inserted_buy and s <= p_buy:
                expanded.append([delta_c, p_buy])
                inserted_buy = True
            if not inserted_sell and s < p_sell:
                expanded.append([delta_d, p_sell])
                inserted_sell = True
            if s > p_buy:
                e_buy += w
            if s >= p_sell:
                e_sell += w
            expanded.append([w, s])

        if not inserted_buy:
            expanded.append([delta_c, p_buy])
        if not inserted_sell:
            expanded.append([delta_d, p_sell])

        e_buy_targets[t] = _clamp(e_buy, 0.0, usable_cap)
        e_sell_targets[t] = _clamp(e_sell, e_buy_targets[t], usable_cap)

        # Trim delta_c from the left (domain shift from [-delta_c, usable_cap + delta_d])
        rem_left = delta_c
        left_idx = 0
        n_exp = len(expanded)
        while left_idx < n_exp and rem_left > 0.0:
            seg_w = expanded[left_idx][0]
            if seg_w <= rem_left:
                rem_left -= seg_w
                left_idx += 1
            else:
                expanded[left_idx][0] = seg_w - rem_left
                rem_left = 0.0
        trimmed = expanded[left_idx:]

        # Trim delta_d from the right
        rem_right = delta_d
        while trimmed and rem_right > 0.0:
            seg_w = trimmed[-1][0]
            if seg_w <= rem_right:
                rem_right -= seg_w
                trimmed.pop()
            else:
                trimmed[-1][0] = seg_w - rem_right
                rem_right = 0.0

        # Merge adjacent equal-slope segments and eliminate floating-point width drift
        merged: list[list[float]] = []
        for seg in trimmed:
            w = seg[0]
            s = seg[1]
            if w <= width_tol:
                continue
            if merged and abs(merged[-1][1] - s) <= 1e-12:
                merged[-1][0] += w
            else:
                merged.append([w, s])

        if not merged:
            merged = [[usable_cap, p_sell]]
        else:
            tot_w = math.fsum(seg[0] for seg in merged)
            drift = usable_cap - tot_w
            if abs(drift) > 0.0:
                adjusted = merged[-1][0] + drift
                if adjusted > 0.0:
                    merged[-1][0] = adjusted
                else:
                    merged = [[usable_cap, merged[0][1]]]

        segments = merged

    # Forward pass: apply optimal policy with Neumaier-compensated SoC tracking
    e_rel_init = _clamp(e_init - e_lo, 0.0, usable_cap)
    e_sum = e_rel_init
    e_comp = 0.0

    rev_steps: list[float] = []
    gross_rev_steps: list[float] = []
    deg_cost_steps: list[float] = []
    chg_mwh_steps: list[float] = []
    dis_mwh_steps: list[float] = []

    dispatch_mw: list[float] | None = [] if include_timeseries else None
    soc_series: list[float] | None = [] if include_timeseries else None

    soc_min_obs = soc_init
    soc_max_obs = soc_init
    peak_charge_mw = 0.0
    peak_discharge_mw = 0.0
    eps_e = 1e-12 * usable_cap

    for t in range(n_steps):
        price = prices[t]
        e_rel = _clamp(e_sum + e_comp, 0.0, usable_cap)
        eb = e_buy_targets[t]
        es = e_sell_targets[t]

        if e_rel < eb - eps_e:
            de_stored = min(delta_c, eb - e_rel, usable_cap - e_rel)
            if de_stored < 0.0:
                de_stored = 0.0
            e_grid_chg = de_stored * inv_eta_c
            p_chg = e_grid_chg / dt_hours
            p_dis = 0.0
            e_grid_dis = 0.0
            gross_rev = -price * e_grid_chg
            deg_cost = 0.0
        elif e_rel > es + eps_e:
            de_removed = min(delta_d, e_rel - es, e_rel)
            if de_removed < 0.0:
                de_removed = 0.0
            de_stored = -de_removed
            e_grid_dis = de_removed * eta_discharge
            p_dis = e_grid_dis / dt_hours
            p_chg = 0.0
            e_grid_chg = 0.0
            gross_rev = price * e_grid_dis
            deg_cost = degradation_eur_per_mwh * e_grid_dis
        else:
            de_stored = 0.0
            e_grid_chg = 0.0
            e_grid_dis = 0.0
            p_chg = 0.0
            p_dis = 0.0
            gross_rev = 0.0
            deg_cost = 0.0

        e_sum, e_comp = _neumaier_add(e_sum, e_comp, de_stored)
        e_rel_next = _clamp(e_sum + e_comp, 0.0, usable_cap)
        soc_now = (e_lo + e_rel_next) / e_capacity_mwh

        if soc_now < soc_min_obs:
            soc_min_obs = soc_now
        if soc_now > soc_max_obs:
            soc_max_obs = soc_now
        if p_chg > peak_charge_mw:
            peak_charge_mw = p_chg
        if p_dis > peak_discharge_mw:
            peak_discharge_mw = p_dis

        gross_rev_steps.append(gross_rev)
        deg_cost_steps.append(deg_cost)
        rev_steps.append(gross_rev - deg_cost)
        chg_mwh_steps.append(e_grid_chg)
        dis_mwh_steps.append(e_grid_dis)

        if dispatch_mw is not None and soc_series is not None:
            dispatch_mw.append(p_dis - p_chg)
            soc_series.append(soc_now)

    total_rev = math.fsum(rev_steps)
    total_gross_rev = math.fsum(gross_rev_steps)
    total_deg_cost = math.fsum(deg_cost_steps)
    total_chg_mwh = math.fsum(chg_mwh_steps)
    total_dis_mwh = math.fsum(dis_mwh_steps)

    e_final_mwh = e_lo + _clamp(e_sum + e_comp, 0.0, usable_cap)
    soc_final = e_final_mwh / e_capacity_mwh
    stored_net_mwh = eta_charge * total_chg_mwh - total_dis_mwh * inv_eta_d
    residual_mwh = (e_final_mwh - e_init) - stored_net_mwh
    losses_mwh = (1.0 - eta_charge) * total_chg_mwh + (inv_eta_d - 1.0) * total_dis_mwh
    efc = (total_dis_mwh * inv_eta_d) / e_capacity_mwh

    return _ArbitrageResult(
        revenue_eur=total_rev,
        gross_energy_revenue_eur=total_gross_rev,
        degradation_cost_eur=total_deg_cost,
        charged_grid_mwh=total_chg_mwh,
        discharged_grid_mwh=total_dis_mwh,
        conversion_losses_mwh=losses_mwh,
        equivalent_full_cycles=efc,
        soc_init=soc_init,
        soc_final=soc_final,
        soc_min_observed=soc_min_obs,
        soc_max_observed=soc_max_obs,
        peak_charge_mw=peak_charge_mw,
        peak_discharge_mw=peak_discharge_mw,
        energy_balance_residual_mwh=residual_mwh,
        dispatch_mw=dispatch_mw,
        soc_series=soc_series,
    )


def calculate_grid_forming_bess(params: Mapping[str, Any]) -> dict[str, Any]:
    """Co-valuate GFM headroom reservation vs GFL pure arbitrage over 8,760h / 35,040 steps.

    Compares baseline GFL pure-arbitrage operation (full ``[soc_min, soc_max]`` and
    ``[-p_rated_mw, +p_rated_mw]``) against GFM-reserved arbitrage (strictly inside
    ``[soc_min + soc_reserve_lo, soc_max - soc_reserve_hi]`` and
    ``[-(p_rated_mw - p_headroom_mw), +(p_rated_mw - p_headroom_mw)]``) plus GFM
    stability-service availability tariffs (``eur_per_mw_h`` and/or ``eur_per_mvas_h``).

    Optionally runs integrated ``compare_gfm_vs_gfl`` and ``evaluate_weak_grid_scr``
    assessments if ``frequency_event`` and/or ``weak_grid`` sub-dicts are supplied.

    Args:
        params: Input configuration dict with ``prices_eur_per_mwh`` and BESS/headroom/tariff
            parameters.

    Returns:
        Dict with GFL baseline metrics, GFM arbitrage & stability-service metrics,
        opportunity cost, net GFM value delta, break-even GFM tariffs, guaranteed
        headroom verification, and ``math.fsum`` energy-conservation residuals.
    """
    p = _require_mapping(params, "params")

    prices = _get_float_sequence(p, "prices_eur_per_mwh", non_empty=True)
    dt_hours = _get_float(p, "dt_hours", _DEFAULT_DT_HOURS, gt=0.0)
    p_rated_mw = _get_float(p, "p_rated_mw", _DEFAULT_P_RATED_MW, gt=0.0)
    e_capacity_mwh = _get_float(p, "e_capacity_mwh", _DEFAULT_E_CAPACITY_MWH, gt=0.0)

    s_inv_opt = _get_optional_float(p, "s_inv_mva", gt=0.0)
    s_inv_mva = p_rated_mw if s_inv_opt is None else s_inv_opt
    if s_inv_mva < p_rated_mw:
        raise ValueError(
            f"s_inv_mva ({s_inv_mva}) must be >= p_rated_mw ({p_rated_mw})"
        )
    h_vsm_s = _get_float(p, "h_vsm_s", _DEFAULT_H_VSM_S, ge=0.0)

    eta_charge = _get_float(p, "eta_charge", _DEFAULT_ETA_CHARGE, gt=0.0, le=1.0)
    eta_discharge = _get_float(
        p, "eta_discharge", _DEFAULT_ETA_DISCHARGE, gt=0.0, le=1.0
    )
    degradation = _get_float(
        p, "degradation_eur_per_mwh", _DEFAULT_DEGRADATION_EUR_PER_MWH, ge=0.0
    )

    soc_min = _get_float(p, "soc_min", _DEFAULT_SOC_MIN, ge=0.0, le=1.0)
    soc_max = _get_float(p, "soc_max", _DEFAULT_SOC_MAX, ge=0.0, le=1.0)
    if soc_min >= soc_max:
        raise ValueError(f"soc_min ({soc_min}) must be < soc_max ({soc_max})")

    p_headroom_mw = _get_float(
        p, "p_headroom_mw", _DEFAULT_P_HEADROOM_MW, ge=0.0, le=p_rated_mw
    )
    soc_reserve_lo = _get_float(
        p, "soc_reserve_lo", _DEFAULT_SOC_RESERVE_LO, ge=0.0, le=1.0
    )
    soc_reserve_hi = _get_float(
        p, "soc_reserve_hi", _DEFAULT_SOC_RESERVE_HI, ge=0.0, le=1.0
    )

    soc_lo_gfm = soc_min + soc_reserve_lo
    soc_hi_gfm = soc_max - soc_reserve_hi
    if soc_lo_gfm > soc_hi_gfm + 1e-12:
        raise ValueError(
            f"Reserved SoC band is invalid: soc_min + soc_reserve_lo ({soc_lo_gfm}) "
            f"> soc_max - soc_reserve_hi ({soc_hi_gfm})"
        )
    if soc_lo_gfm > soc_hi_gfm:
        soc_lo_gfm = soc_hi_gfm

    soc_init = _get_float(p, "soc_init", _DEFAULT_SOC_INIT, ge=0.0, le=1.0)
    if soc_init < soc_lo_gfm - 1e-12 or soc_init > soc_hi_gfm + 1e-12:
        raise ValueError(
            f"soc_init ({soc_init}) must lie within GFM reserved SoC band "
            f"[{soc_lo_gfm}, {soc_hi_gfm}]"
        )
    soc_init_clamped = _clamp(soc_init, soc_lo_gfm, soc_hi_gfm)

    tariff_mw_h = _get_float(
        p, "gfm_tariff_eur_per_mw_h", _DEFAULT_GFM_TARIFF_EUR_PER_MW_H, ge=0.0
    )
    tariff_mvas_h = _get_float(
        p, "gfm_tariff_eur_per_mvas_h", _DEFAULT_GFM_TARIFF_EUR_PER_MVAS_H, ge=0.0
    )
    include_timeseries = _get_bool(p, "include_timeseries", False)

    n_steps = len(prices)
    total_hours = n_steps * dt_hours
    p_avail_gfm = p_rated_mw - p_headroom_mw
    virtual_inertia_mvas = h_vsm_s * s_inv_mva

    gfl_arb = _solve_exact_arbitrage(
        prices,
        dt_hours=dt_hours,
        p_limit_mw=p_rated_mw,
        e_capacity_mwh=e_capacity_mwh,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        degradation_eur_per_mwh=degradation,
        soc_lo=soc_min,
        soc_hi=soc_max,
        soc_init=soc_init_clamped,
        include_timeseries=include_timeseries,
    )
    gfm_arb = _solve_exact_arbitrage(
        prices,
        dt_hours=dt_hours,
        p_limit_mw=p_avail_gfm,
        e_capacity_mwh=e_capacity_mwh,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        degradation_eur_per_mwh=degradation,
        soc_lo=soc_lo_gfm,
        soc_hi=soc_hi_gfm,
        soc_init=soc_init_clamped,
        include_timeseries=include_timeseries,
    )

    gfm_power_service_rev = p_headroom_mw * tariff_mw_h * total_hours
    gfm_inertia_service_rev = virtual_inertia_mvas * tariff_mvas_h * total_hours
    gfm_service_rev = math.fsum([gfm_power_service_rev, gfm_inertia_service_rev])

    opportunity_cost_eur = gfl_arb.revenue_eur - gfm_arb.revenue_eur
    # Numerical guard against -1e-12 floating-point noise when bands are identical
    if -1e-9 < opportunity_cost_eur < 0.0:
        opportunity_cost_eur = 0.0

    gfm_total_rev = math.fsum([gfm_arb.revenue_eur, gfm_service_rev])
    net_gfm_value_delta = gfm_total_rev - gfl_arb.revenue_eur

    breakeven_eur_per_mw_h: float | None
    if p_headroom_mw > 0.0:
        breakeven_eur_per_mw_h = opportunity_cost_eur / (p_headroom_mw * total_hours)
    elif opportunity_cost_eur == 0.0:
        breakeven_eur_per_mw_h = 0.0
    else:
        breakeven_eur_per_mw_h = None

    breakeven_eur_per_mvas_h: float | None
    if virtual_inertia_mvas > 0.0:
        breakeven_eur_per_mvas_h = opportunity_cost_eur / (
            virtual_inertia_mvas * total_hours
        )
    elif opportunity_cost_eur == 0.0:
        breakeven_eur_per_mvas_h = 0.0
    else:
        breakeven_eur_per_mvas_h = None

    max_gfm_abs_power = max(gfm_arb.peak_charge_mw, gfm_arb.peak_discharge_mw)
    min_guaranteed_power_headroom_mw = max(0.0, p_rated_mw - max_gfm_abs_power)
    min_guaranteed_soc_reserve_lo = max(0.0, gfm_arb.soc_min_observed - soc_min)
    min_guaranteed_soc_reserve_hi = max(0.0, soc_max - gfm_arb.soc_max_observed)

    result: dict[str, Any] = {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "total_hours": total_hours,
        "p_rated_mw": p_rated_mw,
        "e_capacity_mwh": e_capacity_mwh,
        "s_inv_mva": s_inv_mva,
        "h_vsm_s": h_vsm_s,
        "virtual_inertia_mvas": virtual_inertia_mvas,
        "p_headroom_mw": p_headroom_mw,
        "p_available_arbitrage_mw": p_avail_gfm,
        "soc_band_gfl": [soc_min, soc_max],
        "soc_band_gfm": [soc_lo_gfm, soc_hi_gfm],
        "e_reserve_lo_mwh": soc_reserve_lo * e_capacity_mwh,
        "e_reserve_hi_mwh": soc_reserve_hi * e_capacity_mwh,
        "gfl_arbitrage_revenue_eur": gfl_arb.revenue_eur,
        "gfm_arbitrage_revenue_eur": gfm_arb.revenue_eur,
        "gfm_power_service_revenue_eur": gfm_power_service_rev,
        "gfm_inertia_service_revenue_eur": gfm_inertia_service_rev,
        "gfm_stability_service_revenue_eur": gfm_service_rev,
        "gfm_total_revenue_eur": gfm_total_rev,
        "headroom_opportunity_cost_eur": opportunity_cost_eur,
        "net_gfm_value_delta_eur": net_gfm_value_delta,
        "breakeven_tariff_eur_per_mw_h": breakeven_eur_per_mw_h,
        "breakeven_tariff_eur_per_mvas_h": breakeven_eur_per_mvas_h,
        "min_guaranteed_power_headroom_mw": min_guaranteed_power_headroom_mw,
        "min_guaranteed_soc_reserve_lo": min_guaranteed_soc_reserve_lo,
        "min_guaranteed_soc_reserve_hi": min_guaranteed_soc_reserve_hi,
        "gfl_dispatch_summary": {
            "gross_energy_revenue_eur": gfl_arb.gross_energy_revenue_eur,
            "degradation_cost_eur": gfl_arb.degradation_cost_eur,
            "charged_grid_mwh": gfl_arb.charged_grid_mwh,
            "discharged_grid_mwh": gfl_arb.discharged_grid_mwh,
            "conversion_losses_mwh": gfl_arb.conversion_losses_mwh,
            "equivalent_full_cycles": gfl_arb.equivalent_full_cycles,
            "soc_init": gfl_arb.soc_init,
            "soc_final": gfl_arb.soc_final,
            "soc_min_observed": gfl_arb.soc_min_observed,
            "soc_max_observed": gfl_arb.soc_max_observed,
            "peak_charge_mw": gfl_arb.peak_charge_mw,
            "peak_discharge_mw": gfl_arb.peak_discharge_mw,
            "energy_balance_residual_mwh": gfl_arb.energy_balance_residual_mwh,
        },
        "gfm_dispatch_summary": {
            "gross_energy_revenue_eur": gfm_arb.gross_energy_revenue_eur,
            "degradation_cost_eur": gfm_arb.degradation_cost_eur,
            "charged_grid_mwh": gfm_arb.charged_grid_mwh,
            "discharged_grid_mwh": gfm_arb.discharged_grid_mwh,
            "conversion_losses_mwh": gfm_arb.conversion_losses_mwh,
            "equivalent_full_cycles": gfm_arb.equivalent_full_cycles,
            "soc_init": gfm_arb.soc_init,
            "soc_final": gfm_arb.soc_final,
            "soc_min_observed": gfm_arb.soc_min_observed,
            "soc_max_observed": gfm_arb.soc_max_observed,
            "peak_charge_mw": gfm_arb.peak_charge_mw,
            "peak_discharge_mw": gfm_arb.peak_discharge_mw,
            "energy_balance_residual_mwh": gfm_arb.energy_balance_residual_mwh,
        },
    }

    if include_timeseries:
        result["timeseries"] = {
            "gfl_dispatch_mw": gfl_arb.dispatch_mw,
            "gfl_soc": gfl_arb.soc_series,
            "gfm_dispatch_mw": gfm_arb.dispatch_mw,
            "gfm_soc": gfm_arb.soc_series,
        }

    if "frequency_event" in p and p["frequency_event"] is not None:
        ev_raw = _require_mapping(p["frequency_event"], "frequency_event")
        ev_merged: dict[str, Any] = {
            "p_rated_mw": p_rated_mw,
            "s_inv_mva": s_inv_mva,
            "h_vsm_s": h_vsm_s,
            "e_reserve_mwh": soc_reserve_lo * e_capacity_mwh,
            "e_reserve_down_mwh": soc_reserve_hi * e_capacity_mwh,
        }
        ev_merged.update(ev_raw)
        result["frequency_event_comparison"] = compare_gfm_vs_gfl(ev_merged)

    if "weak_grid" in p and p["weak_grid"] is not None:
        wg_raw = _require_mapping(p["weak_grid"], "weak_grid")
        wg_merged: dict[str, Any] = {
            "p_der_mw": p_rated_mw,
            "s_inv_mva": s_inv_mva,
        }
        wg_merged.update(wg_raw)
        result["weak_grid_screening"] = evaluate_weak_grid_scr(wg_merged)

    return result
