"""European DER grid-code compliance and hosting capacity calculation engine.

Pure, deterministic Python stdlib implementation grounded in primary
European and IEC distribution grid standards:

1. EU 2016/631 (RfG) & EN 50549-1 LFSM-O / LFSM-U frequency-watt droop.
2. EN 50549-1 Volt-Var Q(U) & Volt-Watt P(U) inverter curves with strict
   apparent-power capability circle enforcement (P^2 + Q^2 <= S_rated^2).
3. EN 50160 voltage quality compliance and linearized DistFlow radial feeder
   hosting capacity (thermal + voltage limits, dynamic/zero-export checks).
4. IEC 60076-7 mineral-oil-immersed transformer thermal loading and
   insulation relative aging rate (non-upgraded Kraft and thermally upgraded).
5. Unified multi-step grid-code compliance evaluator coupling feeder voltage,
   inverter control equilibrium, and transformer thermal aging.

All public functions are side-effect free (no DB, ORM, FastAPI, Pydantic,
numpy, or I/O imports) and accept/return plain Python dictionaries.
"""

from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------
# Module-level standard default constants
# ---------------------------------------------------------------------------

# EU 2016/631 (RfG) & EN 50549-1 frequency-watt droop defaults
_DEFAULT_F_NOM_HZ = 50.0
_DEFAULT_F_OVER_HZ = 50.2
_DEFAULT_F_UNDER_HZ = 49.8
_DEFAULT_DROOP_PCT = 5.0
_MIN_DROOP_PCT = 2.0
_MAX_DROOP_PCT = 12.0

# EN 50549-1 Volt-Var Q(U) & Volt-Watt P(U) defaults
_DEFAULT_PF_MIN = 0.90
_DEFAULT_Q_U_POINTS: tuple[float, float, float, float] = (0.92, 0.97, 1.03, 1.08)
_DEFAULT_P_U_POINTS: tuple[float, float] = (1.06, 1.10)
_DEFAULT_P_MIN_PU = 0.0
_DEFAULT_PRIORITY = "var"

# EN 50160 voltage quality & LV feeder defaults
_DEFAULT_U_NOMINAL_V = 400.0
_DEFAULT_U_SOURCE_PU = 1.0
_DEFAULT_EN50160_U_MIN_PU = 0.90
_DEFAULT_EN50160_U_MAX_PU = 1.10
_DEFAULT_EN50160_U_HARD_MIN_PU = 0.85
_DEFAULT_EN50160_U_HARD_MAX_PU = 1.10
_DEFAULT_EN50160_THRESHOLD_PCT = 95.0

# IEC 60076-7 ONAN oil-immersed transformer defaults
_DEFAULT_LOSS_RATIO_R = 6.0
_DEFAULT_DELTA_THETA_OR_K = 55.0
_DEFAULT_DELTA_THETA_HR_K = 23.0
_DEFAULT_OIL_EXPONENT_X = 0.8
_DEFAULT_WINDING_EXPONENT_Y = 1.3
_DEFAULT_TAU_OIL_MIN = 180.0
_DEFAULT_TAU_WINDING_MIN = 10.0
_DEFAULT_HOT_SPOT_LIMIT_KRAFT_C = 110.0
_DEFAULT_HOT_SPOT_LIMIT_UPGRADED_C = 120.0
_DEFAULT_TOP_OIL_LIMIT_C = 105.0
_DEFAULT_DT_HOURS = 0.25

# Numerical tolerances
_BOUND_EPS = 1e-12
_EXPORT_EPS = 1e-9
_SQRT3 = math.sqrt(3.0)


# ---------------------------------------------------------------------------
# Strict input validation helpers (zero NaN/Inf leakage)
# ---------------------------------------------------------------------------


def _require_mapping(payload: Any, name: str = "payload") -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError(f"{name} must be a dict")
    return payload


def _require_key(payload: dict[str, Any], key: str) -> Any:
    if key not in payload:
        raise ValueError(f"Missing required field '{key}'")
    return payload[key]


def _as_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{name}' must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite (got {result})")
    return result


def _as_positive_float(value: Any, name: str) -> float:
    result = _as_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"'{name}' must be > 0 (got {result})")
    return result


def _as_non_negative_float(value: Any, name: str) -> float:
    result = _as_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"'{name}' must be >= 0 (got {result})")
    return result


def _as_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a bool")
    return value


def _as_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"'{name}' must be a str")
    return value


def _as_finite_float_series(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> list[float]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"'{name}' must be a list or tuple of finite numbers")
    if len(value) == 0:
        raise ValueError(f"'{name}' must not be empty")
    result: list[float] = []
    for idx, item in enumerate(value):
        val = _as_finite_float(item, f"{name}[{idx}]")
        if strictly_positive and val <= 0.0:
            raise ValueError(f"'{name}[{idx}]' must be > 0 (got {val})")
        if min_value is not None and val < min_value:
            raise ValueError(f"'{name}[{idx}]' must be >= {min_value} (got {val})")
        result.append(val)
    return result


def _broadcast_series(
    value: Any,
    length: int,
    name: str,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> list[float]:
    if isinstance(value, (list, tuple)):
        series = _as_finite_float_series(
            value,
            name,
            min_value=min_value,
            strictly_positive=strictly_positive,
        )
        if len(series) != length:
            raise ValueError(
                f"'{name}' length ({len(series)}) must match series length ({length})"
            )
        return series
    scalar = _as_finite_float(value, name)
    if strictly_positive and scalar <= 0.0:
        raise ValueError(f"'{name}' must be > 0 (got {scalar})")
    if min_value is not None and scalar < min_value:
        raise ValueError(f"'{name}' must be >= {min_value} (got {scalar})")
    return [scalar] * length


# ---------------------------------------------------------------------------
# 1. EU 2016/631 (RfG) & EN 50549-1 Frequency-Watt Droop (LFSM-O / LFSM-U)
# ---------------------------------------------------------------------------


def compute_frequency_watt_droop(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute EU 2016/631 RfG / EN 50549-1 LFSM-O and LFSM-U active-power droop.

    Above ``f_over_hz`` (LFSM-O):
        delta_P / P_ref = -(100 / s_pct) * (f - f_over_hz) / f_nom_hz
    Below ``f_under_hz`` (LFSM-U):
        delta_P / P_ref = +(100 / s_pct) * (f_under_hz - f) / f_nom_hz

    Args:
        payload: Dictionary with:
            - ``frequency_hz`` (float, required): Measured grid frequency (Hz, > 0).
            - ``p_avail_kw`` (float, required): Available/current active power (kW).
            - ``f_nom_hz`` (float, optional): Nominal frequency (Hz, default 50.0).
            - ``f_over_hz`` (float, optional): LFSM-O threshold (Hz, default 50.2).
            - ``f_under_hz`` (float, optional): LFSM-U threshold (Hz, default 49.8).
            - ``s_pct`` (float, optional): Droop percentage in [2.0, 12.0] (default 5.0).
            - ``p_min_kw`` (float, optional): Lower active-power clamp (kW, default 0.0;
              set negative for BESS charging absorption).
            - ``p_max_kw`` (float, optional): Upper active-power clamp / headroom (kW,
              default ``max(p_avail_kw, p_min_kw)``).
            - ``p_ref_kw`` (float, optional): Explicit reference power P_ref (kW, >= 0).

    Returns:
        Dictionary with ``p_target_kw``, ``p_curtailed_kw``, ``p_support_kw``,
        ``mode`` (``"normal" | "lfsm_o" | "lfsm_u"``), ``delta_p_pct``,
        ``p_ref_kw``, ``delta_f_hz``, ``s_pct``, and ``frequency_hz``.
    """
    data = _require_mapping(payload)

    frequency_hz = _as_positive_float(
        _require_key(data, "frequency_hz"), "frequency_hz"
    )
    p_avail_kw = _as_finite_float(_require_key(data, "p_avail_kw"), "p_avail_kw")

    f_nom_hz = _as_positive_float(data.get("f_nom_hz", _DEFAULT_F_NOM_HZ), "f_nom_hz")
    f_over_hz = _as_positive_float(
        data.get("f_over_hz", _DEFAULT_F_OVER_HZ), "f_over_hz"
    )
    f_under_hz = _as_positive_float(
        data.get("f_under_hz", _DEFAULT_F_UNDER_HZ), "f_under_hz"
    )
    if f_under_hz > f_nom_hz or f_over_hz < f_nom_hz or f_under_hz > f_over_hz:
        raise ValueError(
            "Frequency thresholds must satisfy 0 < f_under_hz <= f_nom_hz <= f_over_hz"
        )

    s_pct = _as_finite_float(data.get("s_pct", _DEFAULT_DROOP_PCT), "s_pct")
    if not (_MIN_DROOP_PCT <= s_pct <= _MAX_DROOP_PCT):
        raise ValueError(
            f"'s_pct' must be within [{_MIN_DROOP_PCT}, {_MAX_DROOP_PCT}] (got {s_pct})"
        )

    p_min_explicit = "p_min_kw" in data and data["p_min_kw"] is not None
    p_min_kw = _as_finite_float(data["p_min_kw"], "p_min_kw") if p_min_explicit else 0.0
    if not p_min_explicit and p_avail_kw < 0.0:
        raise ValueError(
            "'p_avail_kw' must be >= 0 unless negative 'p_min_kw' is provided"
        )

    p_max_explicit = "p_max_kw" in data and data["p_max_kw"] is not None
    p_max_kw = (
        _as_finite_float(data["p_max_kw"], "p_max_kw")
        if p_max_explicit
        else max(p_avail_kw, p_min_kw)
    )
    if p_min_kw > p_max_kw:
        raise ValueError(f"'p_min_kw' ({p_min_kw}) must be <= 'p_max_kw' ({p_max_kw})")

    p_ref_explicit = "p_ref_kw" in data and data["p_ref_kw"] is not None
    if p_ref_explicit:
        p_ref_kw = _as_non_negative_float(data["p_ref_kw"], "p_ref_kw")
    elif frequency_hz < f_under_hz:
        p_ref_kw = p_max_kw if p_max_kw > 0.0 else max(abs(p_avail_kw), 0.0)
    elif p_avail_kw > 0.0:
        p_ref_kw = p_avail_kw
    else:
        p_ref_kw = max(abs(p_max_kw), abs(p_min_kw))

    base_p_kw = min(max(p_avail_kw, p_min_kw), p_max_kw)

    if frequency_hz > f_over_hz:
        mode = "lfsm_o"
        delta_f_hz = frequency_hz - f_over_hz
        raw_delta_p_kw = -p_ref_kw * (100.0 / s_pct) * (delta_f_hz / f_nom_hz)
        p_target_kw = min(max(base_p_kw + raw_delta_p_kw, p_min_kw), p_max_kw)
    elif frequency_hz < f_under_hz:
        mode = "lfsm_u"
        delta_f_hz = frequency_hz - f_under_hz  # negative
        raw_delta_p_kw = p_ref_kw * (100.0 / s_pct) * ((-delta_f_hz) / f_nom_hz)
        p_target_kw = min(max(base_p_kw + raw_delta_p_kw, p_min_kw), p_max_kw)
    else:
        mode = "normal"
        delta_f_hz = 0.0
        p_target_kw = base_p_kw

    actual_delta_p_kw = p_target_kw - base_p_kw
    delta_p_pct = (actual_delta_p_kw / p_ref_kw * 100.0) if p_ref_kw > 0.0 else 0.0
    p_curtailed_kw = max(0.0, p_avail_kw - p_target_kw)
    p_support_kw = max(0.0, p_target_kw - p_avail_kw)

    return {
        "p_target_kw": p_target_kw,
        "p_curtailed_kw": p_curtailed_kw,
        "p_support_kw": p_support_kw,
        "mode": mode,
        "delta_p_pct": delta_p_pct,
        "p_ref_kw": p_ref_kw,
        "delta_f_hz": delta_f_hz,
        "s_pct": s_pct,
        "frequency_hz": frequency_hz,
    }


# ---------------------------------------------------------------------------
# 2. EN 50549-1 Volt-Var Q(U) & Volt-Watt P(U) with Capability Circle Clamping
# ---------------------------------------------------------------------------


def compute_inverter_volt_var_watt(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute EN 50549-1 Volt-Var Q(U) and Volt-Watt P(U) inverter setpoints.

    Enforces piecewise-linear Q(U) reactive support, piecewise-linear P(U)
    overvoltage curtailment, and the apparent-power capability circle
    ``P^2 + Q^2 <= S_rated^2`` under either ``"var"`` or ``"watt"`` priority.

    Args:
        payload: Dictionary with:
            - ``voltage_pu`` (float, required): Point-of-connection voltage (pu, > 0).
            - ``p_avail_kw`` (float, required): Available DER active power (kW, >= 0).
            - ``s_rated_kva`` (float, required): Inverter rated apparent power (kVA, > 0).
            - ``pf_min`` (float, optional): Minimum power factor in (0, 1] (default 0.90).
            - ``q_u_points`` (list[float], optional): ``[u1, u2, u3, u4]`` pu with
              ``0 < u1 < u2 <= u3 < u4`` (default ``[0.92, 0.97, 1.03, 1.08]``).
            - ``p_u_points`` (list[float], optional): ``[u_start, u_stop]`` pu with
              ``0 < u_start < u_stop`` (default ``[1.06, 1.10]``).
            - ``p_min_pu`` (float, optional): Minimum Volt-Watt ceiling in [0, 1]
              (default 0.0).
            - ``priority`` (str, optional): ``"var"`` or ``"watt"`` (default ``"var"``).
            - ``volt_var_enabled`` (bool, optional): Enable Q(U) (default True).
            - ``volt_watt_enabled`` (bool, optional): Enable P(U) (default True).

    Returns:
        Dictionary with ``p_out_kw``, ``q_out_kvar``, ``s_out_kva``,
        ``p_curtailed_kw``, ``p_requested_kw``, ``q_requested_kvar``,
        ``q_max_kvar``, ``pf_actual``, ``priority``, ``clamped_by_apparent_power``,
        ``volt_var_region``, and ``volt_watt_active``.
    """
    data = _require_mapping(payload)

    voltage_pu = _as_positive_float(_require_key(data, "voltage_pu"), "voltage_pu")
    p_avail_kw = _as_non_negative_float(_require_key(data, "p_avail_kw"), "p_avail_kw")
    s_rated_kva = _as_positive_float(_require_key(data, "s_rated_kva"), "s_rated_kva")

    pf_min = _as_positive_float(data.get("pf_min", _DEFAULT_PF_MIN), "pf_min")
    if pf_min > 1.0:
        raise ValueError(f"'pf_min' must be in (0, 1] (got {pf_min})")

    q_u_raw = data.get("q_u_points", _DEFAULT_Q_U_POINTS)
    q_u = _as_finite_float_series(q_u_raw, "q_u_points", strictly_positive=True)
    if len(q_u) != 4:
        raise ValueError(f"'q_u_points' must have 4 elements (got {len(q_u)})")
    u1, u2, u3, u4 = q_u
    if not (u1 < u2 <= u3 < u4):
        raise ValueError(f"'q_u_points' must satisfy u1 < u2 <= u3 < u4 (got {q_u})")

    p_u_raw = data.get("p_u_points", _DEFAULT_P_U_POINTS)
    p_u = _as_finite_float_series(p_u_raw, "p_u_points", strictly_positive=True)
    if len(p_u) != 2:
        raise ValueError(f"'p_u_points' must have 2 elements (got {len(p_u)})")
    u_start, u_stop = p_u
    if not (u_start < u_stop):
        raise ValueError(f"'p_u_points' must satisfy u_start < u_stop (got {p_u})")

    p_min_pu = _as_non_negative_float(
        data.get("p_min_pu", _DEFAULT_P_MIN_PU), "p_min_pu"
    )
    if p_min_pu > 1.0:
        raise ValueError(f"'p_min_pu' must be within [0, 1] (got {p_min_pu})")

    priority = _as_str(data.get("priority", _DEFAULT_PRIORITY), "priority").lower()
    if priority not in ("watt", "var"):
        raise ValueError(f"'priority' must be 'watt' or 'var' (got {priority!r})")

    volt_var_enabled = _as_bool(data.get("volt_var_enabled", True), "volt_var_enabled")
    volt_watt_enabled = _as_bool(
        data.get("volt_watt_enabled", True), "volt_watt_enabled"
    )

    q_max_kvar = s_rated_kva * math.sin(math.acos(pf_min))

    # Volt-Var Q(U)
    if not volt_var_enabled:
        q_req_kvar = 0.0
        volt_var_region = "disabled"
    elif voltage_pu <= u1:
        q_req_kvar = q_max_kvar
        volt_var_region = "undervoltage_sat"
    elif voltage_pu < u2:
        q_req_kvar = q_max_kvar * ((u2 - voltage_pu) / (u2 - u1))
        volt_var_region = "undervoltage_ramp"
    elif voltage_pu <= u3:
        q_req_kvar = 0.0
        volt_var_region = "deadband"
    elif voltage_pu < u4:
        q_req_kvar = -q_max_kvar * ((voltage_pu - u3) / (u4 - u3))
        volt_var_region = "overvoltage_ramp"
    else:
        q_req_kvar = -q_max_kvar
        volt_var_region = "overvoltage_sat"

    # Volt-Watt P(U)
    if not volt_watt_enabled or voltage_pu <= u_start:
        p_ceiling_kw = s_rated_kva
    elif voltage_pu < u_stop:
        frac = (voltage_pu - u_start) / (u_stop - u_start)
        p_ceiling_pu = 1.0 - (1.0 - p_min_pu) * frac
        p_ceiling_kw = p_ceiling_pu * s_rated_kva
    else:
        p_ceiling_kw = p_min_pu * s_rated_kva

    p_req_kw = min(p_avail_kw, p_ceiling_kw, s_rated_kva)
    volt_watt_active = (
        volt_watt_enabled and voltage_pu > u_start and p_avail_kw > p_ceiling_kw
    )

    # Apparent-power capability circle enforcement: P^2 + Q^2 <= S_rated^2
    s_req_kva = math.hypot(p_req_kw, q_req_kvar)
    if s_req_kva <= s_rated_kva:
        p_out_kw = p_req_kw
        q_out_kvar = q_req_kvar
        clamped = False
    else:
        clamped = True
        if priority == "watt":
            p_out_kw = min(p_req_kw, s_rated_kva)
            q_avail_kvar = math.sqrt(
                max(0.0, s_rated_kva * s_rated_kva - p_out_kw * p_out_kw)
            )
            q_out_kvar = (
                math.copysign(min(abs(q_req_kvar), q_avail_kvar), q_req_kvar)
                if q_req_kvar != 0.0
                else 0.0
            )
        else:  # priority == "var"
            q_out_kvar = (
                math.copysign(min(abs(q_req_kvar), s_rated_kva), q_req_kvar)
                if q_req_kvar != 0.0
                else 0.0
            )
            p_avail_cap_kw = math.sqrt(
                max(0.0, s_rated_kva * s_rated_kva - q_out_kvar * q_out_kvar)
            )
            p_out_kw = min(p_req_kw, p_avail_cap_kw)

    s_out_kva = math.hypot(p_out_kw, q_out_kvar)
    pf_actual = (p_out_kw / s_out_kva) if s_out_kva > 0.0 else 1.0
    p_curtailed_kw = max(0.0, p_avail_kw - p_out_kw)

    return {
        "p_out_kw": p_out_kw,
        "q_out_kvar": q_out_kvar,
        "s_out_kva": s_out_kva,
        "p_curtailed_kw": p_curtailed_kw,
        "p_requested_kw": p_req_kw,
        "q_requested_kvar": q_req_kvar,
        "q_max_kvar": q_max_kvar,
        "pf_actual": pf_actual,
        "priority": priority,
        "clamped_by_apparent_power": clamped,
        "volt_var_region": volt_var_region,
        "volt_watt_active": volt_watt_active,
    }


# ---------------------------------------------------------------------------
# 3. EN 50160 Voltage Quality & Linearized DistFlow Hosting Capacity
# ---------------------------------------------------------------------------


def evaluate_feeder_en50160(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate radial feeder voltage quality (EN 50160) and static hosting capacity.

    Uses linearized 3-phase DistFlow voltage sensitivity:
        delta_u_pu = (p_net_kw * r_ohm + q_net_kvar * x_ohm) * 1000 / u_nominal_v^2
    with sign convention ``p_net_kw > 0`` = export/injection (voltage rise) and
    ``p_net_kw < 0`` = import/load (voltage drop).

    Args:
        payload: Dictionary with:
            - ``p_net_kw`` (list[float], required): Net active power injection (kW).
            - ``q_net_kvar`` (list[float], optional): Net reactive injection (kvar,
              default all 0.0).
            - ``r_ohm`` (float, required): Feeder resistance per phase (ohm, >= 0).
            - ``x_ohm`` (float, required): Feeder reactance per phase (ohm, >= 0).
            - ``u_nominal_v`` (float, optional): Nominal 3-phase L-L voltage (V,
              default 400.0).
            - ``u_source_pu`` (float | list[float], optional): Substation voltage
              (pu, > 0, default 1.0).
            - ``i_max_a`` (float, optional): Feeder thermal current rating (A, > 0).
            - ``export_limit_kw`` (float | list[float], optional): Static or dynamic
              export limit (kW, >= 0; 0.0 = zero-export).
            - ``u_min_pu`` / ``u_max_pu`` (float, optional): EN 50160 normal band
              (default 0.90 / 1.10 pu).
            - ``u_hard_min_pu`` / ``u_hard_max_pu`` (float, optional): EN 50160
              absolute limits (default 0.85 / 1.10 pu).
            - ``compliance_threshold_pct`` (float, optional): Minimum % of intervals
              in normal band (default 95.0).

    Returns:
        Dictionary with per-step voltages/currents, EN 50160 compliance metrics,
        export-limit tracking, and static thermal + voltage hosting capacity.
    """
    data = _require_mapping(payload)

    p_net_kw = _as_finite_float_series(_require_key(data, "p_net_kw"), "p_net_kw")
    n = len(p_net_kw)

    if "q_net_kvar" in data and data["q_net_kvar"] is not None:
        q_net_kvar = _broadcast_series(data["q_net_kvar"], n, "q_net_kvar")
    else:
        q_net_kvar = [0.0] * n

    r_ohm = _as_non_negative_float(_require_key(data, "r_ohm"), "r_ohm")
    x_ohm = _as_non_negative_float(_require_key(data, "x_ohm"), "x_ohm")
    u_nominal_v = _as_positive_float(
        data.get("u_nominal_v", _DEFAULT_U_NOMINAL_V), "u_nominal_v"
    )
    u_source_series = _broadcast_series(
        data.get("u_source_pu", _DEFAULT_U_SOURCE_PU),
        n,
        "u_source_pu",
        strictly_positive=True,
    )

    i_max_a: float | None = None
    if "i_max_a" in data and data["i_max_a"] is not None:
        i_max_a = _as_positive_float(data["i_max_a"], "i_max_a")

    export_limits: list[float] | None = None
    if "export_limit_kw" in data and data["export_limit_kw"] is not None:
        export_limits = _broadcast_series(
            data["export_limit_kw"], n, "export_limit_kw", min_value=0.0
        )

    u_min_pu = _as_positive_float(
        data.get("u_min_pu", _DEFAULT_EN50160_U_MIN_PU), "u_min_pu"
    )
    u_max_pu = _as_positive_float(
        data.get("u_max_pu", _DEFAULT_EN50160_U_MAX_PU), "u_max_pu"
    )
    u_hard_min_pu = _as_positive_float(
        data.get("u_hard_min_pu", _DEFAULT_EN50160_U_HARD_MIN_PU), "u_hard_min_pu"
    )
    u_hard_max_pu = _as_positive_float(
        data.get("u_hard_max_pu", _DEFAULT_EN50160_U_HARD_MAX_PU), "u_hard_max_pu"
    )
    if not (u_hard_min_pu <= u_min_pu < u_max_pu <= u_hard_max_pu):
        raise ValueError(
            "Voltage limits must satisfy "
            "0 < u_hard_min_pu <= u_min_pu < u_max_pu <= u_hard_max_pu"
        )

    threshold_pct = _as_finite_float(
        data.get("compliance_threshold_pct", _DEFAULT_EN50160_THRESHOLD_PCT),
        "compliance_threshold_pct",
    )
    if not (0.0 < threshold_pct <= 100.0):
        raise ValueError(
            f"'compliance_threshold_pct' must be in (0, 100] (got {threshold_pct})"
        )

    u_nom_sq = u_nominal_v * u_nominal_v
    delta_u_pu: list[float] = []
    voltages_pu: list[float] = []
    currents_a: list[float] = []

    in_normal_band_count = 0
    hard_violation_count = 0
    overvoltage_count = 0
    undervoltage_count = 0
    thermal_violation_count = 0
    export_limit_violation_count = 0
    max_export_excess_kw = 0.0

    for idx in range(n):
        p_val = p_net_kw[idx]
        q_val = q_net_kvar[idx]
        du = (p_val * r_ohm + q_val * x_ohm) * 1000.0 / u_nom_sq
        u_val = u_source_series[idx] + du
        delta_u_pu.append(du)
        voltages_pu.append(u_val)

        s_kva = math.hypot(p_val, q_val)
        v_eff = max(u_val, 0.1) * u_nominal_v
        i_val = (s_kva * 1000.0) / (_SQRT3 * v_eff)
        currents_a.append(i_val)

        if (u_min_pu - _BOUND_EPS) <= u_val <= (u_max_pu + _BOUND_EPS):
            in_normal_band_count += 1
        if u_val > (u_max_pu + _BOUND_EPS):
            overvoltage_count += 1
        elif u_val < (u_min_pu - _BOUND_EPS):
            undervoltage_count += 1

        if u_val < (u_hard_min_pu - _BOUND_EPS) or u_val > (u_hard_max_pu + _BOUND_EPS):
            hard_violation_count += 1

        if i_max_a is not None and i_val > (i_max_a + _EXPORT_EPS):
            thermal_violation_count += 1

        if export_limits is not None:
            excess = p_val - export_limits[idx]
            if excess > _EXPORT_EPS:
                export_limit_violation_count += 1
                if excess > max_export_excess_kw:
                    max_export_excess_kw = excess

    within_normal_band_pct = (in_normal_band_count / n) * 100.0
    out_of_normal_band_count = n - in_normal_band_count
    en50160_compliant = (
        within_normal_band_pct + _BOUND_EPS >= threshold_pct
        and hard_violation_count == 0
    )

    # Static thermal + voltage hosting capacity at unity PF
    u_source_max = max(u_source_series)
    voltage_headroom_pu = max(0.0, u_max_pu - u_source_max)

    hosting_capacity_voltage_kw: float | None = None
    if r_ohm > 0.0:
        hosting_capacity_voltage_kw = (voltage_headroom_pu * u_nom_sq) / (
            1000.0 * r_ohm
        )

    hosting_capacity_thermal_kw: float | None = None
    if i_max_a is not None:
        hosting_capacity_thermal_kw = (_SQRT3 * u_nominal_v * i_max_a) / 1000.0

    hosting_capacity_kw: float | None
    if (
        hosting_capacity_voltage_kw is not None
        and hosting_capacity_thermal_kw is not None
    ):
        if hosting_capacity_voltage_kw <= hosting_capacity_thermal_kw:
            hosting_capacity_kw = hosting_capacity_voltage_kw
            hosting_capacity_binding = "voltage"
        else:
            hosting_capacity_kw = hosting_capacity_thermal_kw
            hosting_capacity_binding = "thermal"
    elif hosting_capacity_voltage_kw is not None:
        hosting_capacity_kw = hosting_capacity_voltage_kw
        hosting_capacity_binding = "voltage"
    elif hosting_capacity_thermal_kw is not None:
        hosting_capacity_kw = hosting_capacity_thermal_kw
        hosting_capacity_binding = "thermal"
    else:
        hosting_capacity_kw = None
        hosting_capacity_binding = "unconstrained"

    return {
        "voltages_pu": voltages_pu,
        "delta_u_pu": delta_u_pu,
        "currents_a": currents_a,
        "min_voltage_pu": min(voltages_pu),
        "max_voltage_pu": max(voltages_pu),
        "max_current_a": max(currents_a),
        "in_normal_band_count": in_normal_band_count,
        "out_of_normal_band_count": out_of_normal_band_count,
        "within_normal_band_pct": within_normal_band_pct,
        "hard_violation_count": hard_violation_count,
        "overvoltage_count": overvoltage_count,
        "undervoltage_count": undervoltage_count,
        "thermal_violation_count": thermal_violation_count,
        "en50160_compliant": en50160_compliant,
        "export_limit_violation_count": export_limit_violation_count,
        "max_export_excess_kw": max_export_excess_kw,
        "export_limit_compliant": export_limit_violation_count == 0,
        "hosting_capacity_voltage_kw": hosting_capacity_voltage_kw,
        "hosting_capacity_thermal_kw": hosting_capacity_thermal_kw,
        "hosting_capacity_kw": hosting_capacity_kw,
        "hosting_capacity_binding": hosting_capacity_binding,
    }


# ---------------------------------------------------------------------------
# 4. IEC 60076-7 Oil-Immersed Transformer Thermal Loading & Insulation Aging
# ---------------------------------------------------------------------------


def _ultimate_oil_rise_k(
    k_load: float,
    loss_ratio_r: float,
    delta_theta_or_k: float,
    oil_exponent_x: float,
) -> float:
    ratio = (1.0 + loss_ratio_r * k_load * k_load) / (1.0 + loss_ratio_r)
    return delta_theta_or_k * math.pow(ratio, oil_exponent_x)


def _ultimate_hotspot_gradient_k(
    k_load: float,
    delta_theta_hr_k: float,
    winding_exponent_y: float,
) -> float:
    return delta_theta_hr_k * math.pow(k_load, winding_exponent_y)


def _solve_safe_load_factor(
    ambient_c: float,
    hot_spot_limit_c: float,
    top_oil_limit_c: float,
    loss_ratio_r: float,
    delta_theta_or_k: float,
    delta_theta_hr_k: float,
    oil_exponent_x: float,
    winding_exponent_y: float,
) -> float:
    """Solve maximum steady-state load factor K respecting top-oil and hot-spot limits."""

    def steady_top_oil(k_val: float) -> float:
        return ambient_c + _ultimate_oil_rise_k(
            k_val, loss_ratio_r, delta_theta_or_k, oil_exponent_x
        )

    def steady_hotspot(k_val: float) -> float:
        return steady_top_oil(k_val) + _ultimate_hotspot_gradient_k(
            k_val, delta_theta_hr_k, winding_exponent_y
        )

    if (
        steady_top_oil(0.0) >= top_oil_limit_c
        or steady_hotspot(0.0) >= hot_spot_limit_c
    ):
        return 0.0

    lo = 0.0
    hi = 1.0
    while (
        steady_top_oil(hi) < top_oil_limit_c
        and steady_hotspot(hi) < hot_spot_limit_c
        and hi < 10.0
    ):
        hi *= 2.0

    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if (
            steady_top_oil(mid) <= top_oil_limit_c
            and steady_hotspot(mid) <= hot_spot_limit_c
        ):
            lo = mid
        else:
            hi = mid
    return lo


def simulate_transformer_iec60076_7(payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate IEC 60076-7 mineral-oil-immersed transformer thermal loading & aging.

    Integrates top-oil temperature and winding hot-spot gradient with discrete
    exponential step updates and computes relative thermal aging rate:
      - Non-upgraded Kraft paper: ``V = 2 ** ((theta_h - 98) / 6)``
      - Thermally upgraded paper: ``V = exp(15000 / 383 - 15000 / (theta_h + 273))``

    Args:
        payload: Dictionary with:
            - ``s_load_kva`` (list[float], required): Apparent load series (kVA, >= 0).
            - ``s_rated_kva`` (float, required): Transformer rated power (kVA, > 0).
            - ``ambient_temp_c`` (float | list[float], required): Ambient temperature
              (degC, > -273).
            - ``dt_hours`` (float, optional): Timestep duration (h, > 0, default 0.25).
            - ``loss_ratio_r`` (float, optional): Load-to-no-load loss ratio R
              (default 6.0, ONAN).
            - ``delta_theta_or_k`` (float, optional): Rated top-oil rise (K, default 55.0).
            - ``delta_theta_hr_k`` (float, optional): Rated hot-spot gradient (K,
              default 23.0).
            - ``oil_exponent_x`` (float, optional): Oil exponent x (default 0.8).
            - ``winding_exponent_y`` (float, optional): Winding exponent y (default 1.3).
            - ``tau_oil_min`` (float, optional): Oil time constant (min, default 180.0).
            - ``tau_winding_min`` (float, optional): Winding time constant (min,
              default 10.0).
            - ``thermally_upgraded`` (bool, optional): Thermally upgraded paper
              (default False).
            - ``hot_spot_limit_c`` (float, optional): Cyclic hot-spot limit (degC,
              default 120.0 if thermally upgraded else 110.0).
            - ``top_oil_limit_c`` (float, optional): Cyclic top-oil limit (degC,
              default 105.0).
            - ``initial_top_oil_temp_c`` (float, optional): Initial top-oil temp (degC);
              defaults to steady state at step 0.
            - ``initial_hot_spot_gradient_k`` (float, optional): Initial hot-spot
              gradient (K); defaults to steady state at step 0.

    Returns:
        Dictionary with per-step thermal series, ``loss_of_life_hours``,
        ``equivalent_aging_factor``, peak thermal/aging metrics, overload status,
        and per-step overload curtailment recommendations.
    """
    data = _require_mapping(payload)

    s_load_kva = _as_finite_float_series(
        _require_key(data, "s_load_kva"), "s_load_kva", min_value=0.0
    )
    n = len(s_load_kva)
    s_rated_kva = _as_positive_float(_require_key(data, "s_rated_kva"), "s_rated_kva")
    ambient_series = _broadcast_series(
        _require_key(data, "ambient_temp_c"), n, "ambient_temp_c", min_value=-272.9
    )

    dt_hours = _as_positive_float(data.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours")
    loss_ratio_r = _as_non_negative_float(
        data.get("loss_ratio_r", _DEFAULT_LOSS_RATIO_R), "loss_ratio_r"
    )
    delta_theta_or_k = _as_positive_float(
        data.get("delta_theta_or_k", _DEFAULT_DELTA_THETA_OR_K), "delta_theta_or_k"
    )
    delta_theta_hr_k = _as_positive_float(
        data.get("delta_theta_hr_k", _DEFAULT_DELTA_THETA_HR_K), "delta_theta_hr_k"
    )
    oil_exponent_x = _as_positive_float(
        data.get("oil_exponent_x", _DEFAULT_OIL_EXPONENT_X), "oil_exponent_x"
    )
    winding_exponent_y = _as_positive_float(
        data.get("winding_exponent_y", _DEFAULT_WINDING_EXPONENT_Y),
        "winding_exponent_y",
    )
    tau_oil_min = _as_positive_float(
        data.get("tau_oil_min", _DEFAULT_TAU_OIL_MIN), "tau_oil_min"
    )
    tau_winding_min = _as_positive_float(
        data.get("tau_winding_min", _DEFAULT_TAU_WINDING_MIN), "tau_winding_min"
    )
    thermally_upgraded = _as_bool(
        data.get("thermally_upgraded", False), "thermally_upgraded"
    )

    default_hs_limit = (
        _DEFAULT_HOT_SPOT_LIMIT_UPGRADED_C
        if thermally_upgraded
        else _DEFAULT_HOT_SPOT_LIMIT_KRAFT_C
    )
    hot_spot_limit_c = _as_positive_float(
        data.get("hot_spot_limit_c", default_hs_limit), "hot_spot_limit_c"
    )
    top_oil_limit_c = _as_positive_float(
        data.get("top_oil_limit_c", _DEFAULT_TOP_OIL_LIMIT_C), "top_oil_limit_c"
    )

    k0 = s_load_kva[0] / s_rated_kva
    if "initial_top_oil_temp_c" in data and data["initial_top_oil_temp_c"] is not None:
        theta_o_prev = _as_finite_float(
            data["initial_top_oil_temp_c"], "initial_top_oil_temp_c"
        )
    else:
        theta_o_prev = ambient_series[0] + _ultimate_oil_rise_k(
            k0, loss_ratio_r, delta_theta_or_k, oil_exponent_x
        )

    if (
        "initial_hot_spot_gradient_k" in data
        and data["initial_hot_spot_gradient_k"] is not None
    ):
        delta_h_prev = _as_non_negative_float(
            data["initial_hot_spot_gradient_k"], "initial_hot_spot_gradient_k"
        )
    else:
        delta_h_prev = _ultimate_hotspot_gradient_k(
            k0, delta_theta_hr_k, winding_exponent_y
        )

    dt_min = dt_hours * 60.0
    alpha_oil = 1.0 - math.exp(-dt_min / tau_oil_min)
    alpha_winding = 1.0 - math.exp(-dt_min / tau_winding_min)

    load_factor_k: list[float] = []
    top_oil_temp_c: list[float] = []
    hot_spot_temp_c: list[float] = []
    relative_aging_rate: list[float] = []
    recommended_curtailment_kva: list[float] = []
    overload_count = 0

    for idx in range(n):
        k_val = s_load_kva[idx] / s_rated_kva
        amb_c = ambient_series[idx]

        theta_o_target = amb_c + _ultimate_oil_rise_k(
            k_val, loss_ratio_r, delta_theta_or_k, oil_exponent_x
        )
        delta_h_target = _ultimate_hotspot_gradient_k(
            k_val, delta_theta_hr_k, winding_exponent_y
        )

        theta_o = theta_o_prev + alpha_oil * (theta_o_target - theta_o_prev)
        delta_h = delta_h_prev + alpha_winding * (delta_h_target - delta_h_prev)
        theta_h = theta_o + delta_h

        theta_o_prev = theta_o
        delta_h_prev = delta_h

        if theta_h <= -273.0:
            raise ValueError(
                f"Computed hot-spot temperature ({theta_h} C) is at or below absolute zero"
            )

        try:
            if thermally_upgraded:
                v_aging = math.exp(
                    (15000.0 / (110.0 + 273.0)) - (15000.0 / (theta_h + 273.0))
                )
            else:
                v_aging = 2.0 ** ((theta_h - 98.0) / 6.0)
        except OverflowError as exc:
            raise ValueError(
                f"Computed thermal aging rate overflowed at theta_h={theta_h:.2f} C"
            ) from exc

        if not math.isfinite(v_aging):
            raise ValueError(
                f"Computed thermal aging rate is non-finite at theta_h={theta_h:.2f} C"
            )

        load_factor_k.append(k_val)
        top_oil_temp_c.append(theta_o)
        hot_spot_temp_c.append(theta_h)
        relative_aging_rate.append(v_aging)

        is_overloaded = (
            theta_h > hot_spot_limit_c + _BOUND_EPS
            or theta_o > top_oil_limit_c + _BOUND_EPS
        )
        if is_overloaded:
            overload_count += 1
            k_safe = _solve_safe_load_factor(
                ambient_c=amb_c,
                hot_spot_limit_c=hot_spot_limit_c,
                top_oil_limit_c=top_oil_limit_c,
                loss_ratio_r=loss_ratio_r,
                delta_theta_or_k=delta_theta_or_k,
                delta_theta_hr_k=delta_theta_hr_k,
                oil_exponent_x=oil_exponent_x,
                winding_exponent_y=winding_exponent_y,
            )
            curtail_kva = max(0.0, s_load_kva[idx] - k_safe * s_rated_kva)
            recommended_curtailment_kva.append(curtail_kva)
        else:
            recommended_curtailment_kva.append(0.0)

    loss_of_life_hours = sum(v * dt_hours for v in relative_aging_rate)
    equivalent_aging_factor = loss_of_life_hours / (n * dt_hours)

    return {
        "load_factor_k": load_factor_k,
        "top_oil_temp_c": top_oil_temp_c,
        "hot_spot_temp_c": hot_spot_temp_c,
        "relative_aging_rate": relative_aging_rate,
        "loss_of_life_hours": loss_of_life_hours,
        "equivalent_aging_factor": equivalent_aging_factor,
        "peak_load_factor_k": max(load_factor_k),
        "peak_top_oil_temp_c": max(top_oil_temp_c),
        "peak_hot_spot_temp_c": max(hot_spot_temp_c),
        "peak_aging_rate": max(relative_aging_rate),
        "hot_spot_limit_c": hot_spot_limit_c,
        "top_oil_limit_c": top_oil_limit_c,
        "overload_count": overload_count,
        "overload_detected": overload_count > 0,
        "thermally_upgraded": thermally_upgraded,
        "recommended_curtailment_kva": recommended_curtailment_kva,
        "max_recommended_curtailment_kva": max(recommended_curtailment_kva),
    }


# ---------------------------------------------------------------------------
# 5. Unified Multi-Step Grid-Code Compliance Orchestrator
# ---------------------------------------------------------------------------


def _solve_step_inverter_feeder_equilibrium(
    *,
    p_after_droop_kw: float,
    p_load_kw: float,
    q_load_kvar: float,
    u_source_pu: float,
    r_ohm: float,
    x_ohm: float,
    u_nominal_v: float,
    inverter_cfg: dict[str, Any],
    voltage_tolerance_pu: float,
    max_iterations: int,
) -> tuple[dict[str, Any], float]:
    """Solve coupled inverter Q(U)/P(U) and linearized DistFlow voltage equilibrium."""
    u_nom_sq = u_nominal_v * u_nominal_v

    def eval_at(u_probe: float) -> tuple[dict[str, Any], float]:
        inv_payload = {
            **inverter_cfg,
            "voltage_pu": max(u_probe, 1e-6),
            "p_avail_kw": p_after_droop_kw,
        }
        inv_res = compute_inverter_volt_var_watt(inv_payload)
        p_net = float(inv_res["p_out_kw"]) - p_load_kw
        q_net = float(inv_res["q_out_kvar"]) - q_load_kvar
        u_res = u_source_pu + (p_net * r_ohm + q_net * x_ohm) * 1000.0 / u_nom_sq
        return inv_res, u_res

    u0 = (
        u_source_pu
        + ((p_after_droop_kw - p_load_kw) * r_ohm + (-q_load_kvar) * x_ohm)
        * 1000.0
        / u_nom_sq
    )
    inv0, g0 = eval_at(u0)
    if abs(g0 - u0) <= voltage_tolerance_pu:
        return inv0, g0

    lo = min(u0, g0)
    hi = max(u0, g0)

    # Ensure root of h(u) = u - g(u) is bracketed (h(lo) <= 0 <= h(hi))
    _, g_lo = eval_at(lo)
    _, g_hi = eval_at(hi)
    if lo - g_lo > 0.0:
        lo = min(lo, g_lo)
    if hi - g_hi < 0.0:
        hi = max(hi, g_hi)

    best_inv = inv0
    best_u = g0
    for _ in range(max_iterations):
        mid = 0.5 * (lo + hi)
        inv_mid, g_mid = eval_at(mid)
        best_inv = inv_mid
        best_u = g_mid
        diff = mid - g_mid
        if abs(diff) <= voltage_tolerance_pu or (hi - lo) <= voltage_tolerance_pu:
            break
        if diff > 0.0:
            hi = mid
        else:
            lo = mid

    return best_inv, best_u


def evaluate_grid_code_compliance(payload: dict[str, Any]) -> dict[str, Any]:
    """Run end-to-end DER grid-code compliance assessment across a time series.

    Orchestrates:
    1. Uncontrolled baseline feeder evaluation (EN 50160).
    2. Per-step EU 2016/631 LFSM-O/U droop + EN 50549-1 Volt-Var/Volt-Watt
       coupled with radial feeder voltage equilibrium.
    3. Post-control feeder voltage quality & dynamic/zero-export compliance.
    4. IEC 60076-7 transformer thermal loading and insulation aging.
    5. Overall compliance verdict (``"PASS" | "WARN" | "FAIL"``).

    Args:
        payload: Dictionary with:
            - ``p_der_avail_kw`` (list[float], required): Available DER active
              power generation per step (kW, >= 0).
            - ``p_load_kw`` (list[float], optional): Local active load (kW, >= 0,
              default all 0.0).
            - ``q_load_kvar`` (list[float], optional): Local inductive reactive
              load (kvar, default all 0.0).
            - ``frequency_hz`` (float | list[float], optional): Grid frequency
              series (Hz, > 0, default 50.0).
            - ``dt_hours`` (float, optional): Timestep length (h, > 0, default 0.25).
            - ``inverter`` (dict, required): Inverter parameters for
              ``compute_inverter_volt_var_watt`` (must include ``s_rated_kva``).
            - ``droop`` (dict, optional): Frequency-watt droop parameters for
              ``compute_frequency_watt_droop``.
            - ``feeder`` (dict, required): Feeder parameters for
              ``evaluate_feeder_en50160`` (must include ``r_ohm``, ``x_ohm``).
            - ``transformer`` (dict, required): Transformer parameters for
              ``simulate_transformer_iec60076_7`` (must include ``s_rated_kva``
              and ``ambient_temp_c``).
            - ``voltage_tolerance_pu`` (float, optional): Equilibrium solver
              tolerance (pu, > 0, default 1e-5).
            - ``max_control_iterations`` (int, optional): Max bisection iterations
              per step (>= 1, default 30).

    Returns:
        Dictionary with ``verdict`` (``"PASS" | "WARN" | "FAIL"``), ``reasons``,
        ``total_curtailed_energy_kwh``, ``droop_curtailed_energy_kwh``,
        ``volt_watt_curtailed_energy_kwh``, ``en50160_compliance_pct``,
        ``uncontrolled_peak_voltage_pu``, ``controlled_peak_voltage_pu``,
        ``peak_voltage_reduction_pu``, ``peak_hot_spot_temp_c``,
        ``export_limit_violations``, per-step control traces, and full sub-reports
        (``uncontrolled_feeder``, ``controlled_feeder``, ``transformer``).
    """
    data = _require_mapping(payload)

    p_der_avail_kw = _as_finite_float_series(
        _require_key(data, "p_der_avail_kw"), "p_der_avail_kw", min_value=0.0
    )
    n = len(p_der_avail_kw)

    if "p_load_kw" in data and data["p_load_kw"] is not None:
        p_load_kw = _broadcast_series(data["p_load_kw"], n, "p_load_kw", min_value=0.0)
    else:
        p_load_kw = [0.0] * n

    if "q_load_kvar" in data and data["q_load_kvar"] is not None:
        q_load_kvar = _broadcast_series(data["q_load_kvar"], n, "q_load_kvar")
    else:
        q_load_kvar = [0.0] * n

    freq_series = _broadcast_series(
        data.get("frequency_hz", _DEFAULT_F_NOM_HZ),
        n,
        "frequency_hz",
        strictly_positive=True,
    )
    dt_hours = _as_positive_float(data.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours")

    inverter_cfg = _require_mapping(_require_key(data, "inverter"), "inverter")
    droop_cfg = _require_mapping(data.get("droop", {}), "droop")
    feeder_cfg = _require_mapping(_require_key(data, "feeder"), "feeder")
    transformer_cfg = _require_mapping(_require_key(data, "transformer"), "transformer")

    voltage_tolerance_pu = _as_positive_float(
        data.get("voltage_tolerance_pu", 1e-5), "voltage_tolerance_pu"
    )
    max_iter_raw = data.get("max_control_iterations", 30)
    if (
        isinstance(max_iter_raw, bool)
        or not isinstance(max_iter_raw, int)
        or max_iter_raw < 1
    ):
        raise ValueError("'max_control_iterations' must be an int >= 1")
    max_control_iterations = max_iter_raw

    # 1. Uncontrolled baseline feeder evaluation
    p_net_uncontrolled = [p_der_avail_kw[i] - p_load_kw[i] for i in range(n)]
    q_net_uncontrolled = [-q_load_kvar[i] for i in range(n)]
    uncontrolled_feeder = evaluate_feeder_en50160(
        {
            **feeder_cfg,
            "p_net_kw": p_net_uncontrolled,
            "q_net_kvar": q_net_uncontrolled,
        }
    )

    # Extract validated feeder geometry for step equilibrium solver
    r_ohm = _as_non_negative_float(_require_key(feeder_cfg, "r_ohm"), "feeder.r_ohm")
    x_ohm = _as_non_negative_float(_require_key(feeder_cfg, "x_ohm"), "feeder.x_ohm")
    u_nominal_v = _as_positive_float(
        feeder_cfg.get("u_nominal_v", _DEFAULT_U_NOMINAL_V), "feeder.u_nominal_v"
    )
    u_source_series = _broadcast_series(
        feeder_cfg.get("u_source_pu", _DEFAULT_U_SOURCE_PU),
        n,
        "feeder.u_source_pu",
        strictly_positive=True,
    )

    # 2. Per-step LFSM-O/U droop + Volt-Var / Volt-Watt control equilibrium
    inverter_p_kw: list[float] = []
    inverter_q_kvar: list[float] = []
    droop_curtailed_kw: list[float] = []
    total_curtailed_kw: list[float] = []
    droop_modes: list[str] = []
    p_net_controlled: list[float] = []
    q_net_controlled: list[float] = []

    for idx in range(n):
        droop_res = compute_frequency_watt_droop(
            {
                **droop_cfg,
                "frequency_hz": freq_series[idx],
                "p_avail_kw": p_der_avail_kw[idx],
            }
        )
        p_after_droop = max(0.0, float(droop_res["p_target_kw"]))
        droop_modes.append(str(droop_res["mode"]))
        droop_curtailed_kw.append(float(droop_res["p_curtailed_kw"]))

        inv_res, _ = _solve_step_inverter_feeder_equilibrium(
            p_after_droop_kw=p_after_droop,
            p_load_kw=p_load_kw[idx],
            q_load_kvar=q_load_kvar[idx],
            u_source_pu=u_source_series[idx],
            r_ohm=r_ohm,
            x_ohm=x_ohm,
            u_nominal_v=u_nominal_v,
            inverter_cfg=inverter_cfg,
            voltage_tolerance_pu=voltage_tolerance_pu,
            max_iterations=max_control_iterations,
        )
        p_inv = float(inv_res["p_out_kw"])
        q_inv = float(inv_res["q_out_kvar"])
        inverter_p_kw.append(p_inv)
        inverter_q_kvar.append(q_inv)
        total_curtailed_kw.append(max(0.0, p_der_avail_kw[idx] - p_inv))
        p_net_controlled.append(p_inv - p_load_kw[idx])
        q_net_controlled.append(q_inv - q_load_kvar[idx])

    # 3. Post-control feeder voltage quality & export-limit evaluation
    controlled_feeder = evaluate_feeder_en50160(
        {
            **feeder_cfg,
            "p_net_kw": p_net_controlled,
            "q_net_kvar": q_net_controlled,
        }
    )

    # 4. IEC 60076-7 transformer thermal loading & insulation aging
    s_transformer_kva = [
        math.hypot(p_net_controlled[i], q_net_controlled[i]) for i in range(n)
    ]
    transformer_result = simulate_transformer_iec60076_7(
        {
            **transformer_cfg,
            "s_load_kva": s_transformer_kva,
            "dt_hours": dt_hours,
        }
    )

    # 5. Aggregate KPIs & PASS / WARN / FAIL compliance verdict
    total_curtailed_energy_kwh = sum(c * dt_hours for c in total_curtailed_kw)
    droop_curtailed_energy_kwh = sum(c * dt_hours for c in droop_curtailed_kw)
    volt_watt_curtailed_energy_kwh = max(
        0.0, total_curtailed_energy_kwh - droop_curtailed_energy_kwh
    )

    en50160_compliance_pct = float(controlled_feeder["within_normal_band_pct"])
    uncontrolled_peak_voltage_pu = float(uncontrolled_feeder["max_voltage_pu"])
    controlled_peak_voltage_pu = float(controlled_feeder["max_voltage_pu"])
    peak_voltage_reduction_pu = (
        uncontrolled_peak_voltage_pu - controlled_peak_voltage_pu
    )
    peak_top_oil_temp_c = float(transformer_result["peak_top_oil_temp_c"])
    top_oil_limit_c = float(transformer_result["top_oil_limit_c"])
    peak_hot_spot_temp_c = float(transformer_result["peak_hot_spot_temp_c"])
    hot_spot_limit_c = float(transformer_result["hot_spot_limit_c"])
    export_limit_violations = int(controlled_feeder["export_limit_violation_count"])

    fail_reasons: list[str] = []
    warn_reasons: list[str] = []

    if not bool(controlled_feeder["en50160_compliant"]):
        fail_reasons.append(
            f"EN 50160 non-compliant ({en50160_compliance_pct:.2f}% in band, "
            f"{int(controlled_feeder['hard_violation_count'])} hard violations)"
        )
    if int(controlled_feeder["thermal_violation_count"]) > 0:
        fail_reasons.append(
            f"Feeder thermal current limit exceeded in "
            f"{int(controlled_feeder['thermal_violation_count'])} intervals"
        )
    if not bool(controlled_feeder["export_limit_compliant"]):
        fail_reasons.append(
            f"Export limit exceeded in {export_limit_violations} intervals "
            f"(max excess {float(controlled_feeder['max_export_excess_kw']):.2f} kW)"
        )
    if bool(transformer_result["overload_detected"]):
        overload_details: list[str] = []
        if peak_hot_spot_temp_c > hot_spot_limit_c + _BOUND_EPS:
            overload_details.append(
                f"peak hot-spot {peak_hot_spot_temp_c:.2f} C > "
                f"limit {hot_spot_limit_c:.2f} C"
            )
        if peak_top_oil_temp_c > top_oil_limit_c + _BOUND_EPS:
            overload_details.append(
                f"peak top-oil {peak_top_oil_temp_c:.2f} C > "
                f"limit {top_oil_limit_c:.2f} C"
            )
        fail_reasons.append(
            f"Transformer thermal overload detected ({', '.join(overload_details)})"
        )

    if total_curtailed_energy_kwh > _EXPORT_EPS:
        warn_reasons.append(
            f"Active-power curtailment applied ({total_curtailed_energy_kwh:.2f} kWh)"
        )
    if (
        not bool(transformer_result["overload_detected"])
        and peak_hot_spot_temp_c >= hot_spot_limit_c - 10.0
    ):
        warn_reasons.append(
            f"Transformer hot-spot within 10 K of limit ({peak_hot_spot_temp_c:.2f} C)"
        )
    if float(transformer_result["equivalent_aging_factor"]) > 1.0 + _BOUND_EPS:
        warn_reasons.append(
            f"Accelerated transformer aging factor "
            f"({float(transformer_result['equivalent_aging_factor']):.2f}x)"
        )
    if int(controlled_feeder["out_of_normal_band_count"]) > 0:
        warn_reasons.append(
            f"{int(controlled_feeder['out_of_normal_band_count'])} intervals "
            "outside EN 50160 normal +/-10% band"
        )

    if fail_reasons:
        verdict = "FAIL"
        reasons = fail_reasons + warn_reasons
    elif warn_reasons:
        verdict = "WARN"
        reasons = warn_reasons
    else:
        verdict = "PASS"
        reasons = []

    return {
        "verdict": verdict,
        "reasons": reasons,
        "total_curtailed_energy_kwh": total_curtailed_energy_kwh,
        "droop_curtailed_energy_kwh": droop_curtailed_energy_kwh,
        "volt_watt_curtailed_energy_kwh": volt_watt_curtailed_energy_kwh,
        "en50160_compliance_pct": en50160_compliance_pct,
        "uncontrolled_peak_voltage_pu": uncontrolled_peak_voltage_pu,
        "controlled_peak_voltage_pu": controlled_peak_voltage_pu,
        "peak_voltage_reduction_pu": peak_voltage_reduction_pu,
        "peak_hot_spot_temp_c": peak_hot_spot_temp_c,
        "export_limit_violations": export_limit_violations,
        "inverter_p_kw": inverter_p_kw,
        "inverter_q_kvar": inverter_q_kvar,
        "curtailed_kw": total_curtailed_kw,
        "droop_modes": droop_modes,
        "uncontrolled_feeder": uncontrolled_feeder,
        "controlled_feeder": controlled_feeder,
        "transformer": transformer_result,
    }
