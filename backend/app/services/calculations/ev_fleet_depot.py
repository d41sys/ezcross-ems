"""ISO 15118-20 / OCPP 2.0.1 smart EV fleet depot charging, CC-CV taper & V2G engine.

Pure standard-library calculation module (no DB, ORM, FastAPI, or third-party imports).
All public entry points accept and return plain ``dict[str, Any]`` payloads with strict
boundary validation, ``math.fsum`` accumulation, and magnitude-scaled ``math.isclose``
conservation reconciliation.

References:
    - ISO 15118-20:2022: Road vehicles — Vehicle to grid communication interface
      (bidirectional power transfer / BPT dynamic and scheduled control modes).
    - OCPP 2.0.1 Part 2 (Open Charge Alliance): Smart Charging ``ChargingProfile``
      and ``ChargingSchedulePeriod`` limit schedules.
    - Lee, Z. J., et al. (2021): Adaptive Charging Networks & EDF/LLF deadline-aware
      EV depot scheduling under transformer capacity constraints.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physical & engineering defaults
# ---------------------------------------------------------------------------
_DEFAULT_MIN_SOC: float = 0.0
_DEFAULT_V2G_MIN_SOC: float = 0.20
_DEFAULT_ETA_CHARGE: float = 0.92
_DEFAULT_ETA_DISCHARGE: float = 0.92
_DEFAULT_CC_CV_KNEE_SOC: float = 0.80
_DEFAULT_CV_END_POWER_FRACTION: float = 0.15
_DEFAULT_TIMESTEP_HOURS: float = 1.0
_DEFAULT_BASE_LOAD_KW: float = 0.0
_DEFAULT_PRICE_EUR_PER_KWH: float = 0.25
_DEFAULT_V2G_DEGRADATION_EUR_PER_KWH: float = 0.0

_VALID_SIMULATION_STRATEGIES: frozenset[str] = frozenset(
    {"uncontrolled", "edf", "llf", "price_v2g"}
)
_VALID_SMART_STRATEGIES: frozenset[str] = frozenset({"edf", "llf", "price_v2g"})

_MAX_V2G_LOOKAHEAD_HOURS: float = 48.0


# ---------------------------------------------------------------------------
# Numeric tolerance & strict boundary validation helpers
# ---------------------------------------------------------------------------
def _scaled_abs_tol(scale: float) -> float:
    return max(1e-12, 1e-9 * abs(scale))


def _is_close_scaled(a: float, b: float, scale: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=_scaled_abs_tol(scale))


def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"'{name}' must be a dict, got {type(value).__name__}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a bool, got {type(value).__name__}")
    return value


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be an int, got {type(value).__name__}")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{name}' must be a non-empty string")
    return value.strip()


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"'{name}' must be a finite real number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite, got {value!r}")
    return result


def _require_positive_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"'{name}' must be strictly positive, got {result}")
    return result


def _require_non_negative_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"'{name}' must be non-negative, got {result}")
    return result


def _require_unit_interval(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result < 0.0 or result > 1.0:
        raise ValueError(f"'{name}' must be in [0, 1], got {result}")
    return result


def _require_open_zero_unit_interval(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result <= 0.0 or result > 1.0:
        raise ValueError(f"'{name}' must be in (0, 1], got {result}")
    return result


def _expand_series(
    value: Any,
    name: str,
    horizon_steps: int,
    *,
    allow_negative: bool,
) -> list[float]:
    if isinstance(value, list):
        if len(value) != horizon_steps:
            raise ValueError(
                f"'{name}' length ({len(value)}) must match "
                f"horizon_steps ({horizon_steps})"
            )
        series: list[float] = []
        for idx, item in enumerate(value):
            num = (
                _require_finite_float(item, f"{name}[{idx}]")
                if allow_negative
                else _require_non_negative_float(item, f"{name}[{idx}]")
            )
            series.append(num)
        return series

    scalar = (
        _require_finite_float(value, name)
        if allow_negative
        else _require_non_negative_float(value, name)
    )
    return [scalar] * horizon_steps


def _infer_horizon_steps(params: dict[str, Any]) -> int:
    if "horizon_steps" in params and params["horizon_steps"] is not None:
        horizon = _require_int(params["horizon_steps"], "horizon_steps")
        if horizon <= 0:
            raise ValueError(
                f"'horizon_steps' must be strictly positive, got {horizon}"
            )
        return horizon

    for key in (
        "p_site_max_kw",
        "base_load_kw",
        "price_eur_per_kwh",
        "export_price_eur_per_kwh",
    ):
        val = params.get(key)
        if isinstance(val, list):
            if len(val) == 0:
                raise ValueError(f"'{key}' must not be empty")
            return len(val)

    raise ValueError(
        "'horizon_steps' is required when all time-series inputs are scalar"
    )


# ---------------------------------------------------------------------------
# CC-CV battery taper & exact discrete trajectory physics
# ---------------------------------------------------------------------------
def _cc_cv_max_charge_power_kw(
    soc: float,
    p_charge_max_kw: float,
    cc_cv_knee_soc: float,
    cv_end_power_fraction: float,
) -> float:
    """Compute exact CC-CV maximum charging power at a given SoC [kW].

    - For ``soc <= cc_cv_knee_soc``: full rated power ``p_charge_max_kw``.
    - For ``soc in (cc_cv_knee_soc, 1.0)``: linear taper from ``p_charge_max_kw``
      down to ``cv_end_power_fraction * p_charge_max_kw``.
    - For ``soc >= 1.0``: ``0.0``.
    """
    if soc >= 1.0:
        return 0.0
    if soc <= cc_cv_knee_soc or cc_cv_knee_soc >= 1.0:
        return p_charge_max_kw
    taper_progress = (soc - cc_cv_knee_soc) / (1.0 - cc_cv_knee_soc)
    fraction = 1.0 - (1.0 - cv_end_power_fraction) * taper_progress
    return p_charge_max_kw * max(0.0, min(1.0, fraction))


def _step_charge_soc_delta(
    soc: float,
    p_charge_kw: float,
    battery_capacity_kwh: float,
    eta_charge: float,
    timestep_hours: float,
) -> float:
    return (p_charge_kw * timestep_hours * eta_charge) / battery_capacity_kwh


def _min_steps_to_target_exact(
    soc: float,
    target_soc: float,
    battery_capacity_kwh: float,
    p_charge_max_kw: float,
    eta_charge: float,
    cc_cv_knee_soc: float,
    cv_end_power_fraction: float,
    timestep_hours: float,
) -> float:
    """Compute exact fractional discrete steps required to reach ``target_soc``.

    Runs in O(1) time via the closed-form geometric progression in the linear CV
    taper region, verified against exact discrete forward stepping at the boundary.
    """
    tol = _scaled_abs_tol(max(1.0, target_soc))
    if soc >= target_soc - tol:
        return 0.0

    alpha = (p_charge_max_kw * timestep_hours * eta_charge) / battery_capacity_kwh
    if alpha <= 0.0:
        return math.inf

    # Constant-current portion (starts at s <= cc_cv_knee_soc).
    n_cc = 0
    s_curr = soc
    if s_curr <= cc_cv_knee_soc:
        if target_soc <= cc_cv_knee_soc or cc_cv_knee_soc >= 1.0:
            return (target_soc - s_curr) / alpha

        steps_to_cross = int(math.floor((cc_cv_knee_soc - s_curr) / alpha)) + 1
        s_after_cc = s_curr + steps_to_cross * alpha
        if s_after_cc >= target_soc - tol:
            return (target_soc - s_curr) / alpha
        n_cc = steps_to_cross
        s_curr = s_after_cc

    # Constant-voltage linear taper portion (s_curr > cc_cv_knee_soc).
    beta = (1.0 - cv_end_power_fraction) / (1.0 - cc_cv_knee_soc)
    if beta <= 0.0:
        return float(n_cc) + (target_soc - s_curr) / alpha

    ratio = 1.0 - alpha * beta
    steps_cv = 0
    if ratio > 0.0:
        d0 = 1.0 - beta * (s_curr - cc_cv_knee_soc)
        d_target = 1.0 - beta * (target_soc - cc_cv_knee_soc)
        if d0 > d_target > 0.0:
            k_est = max(0, int(math.floor(math.log(d_target / d0) / math.log(ratio))))
            s_est = cc_cv_knee_soc + (1.0 - d0 * (ratio**k_est)) / beta
            while k_est > 0 and s_est >= target_soc - tol:
                k_est -= 1
                s_est = cc_cv_knee_soc + (1.0 - d0 * (ratio**k_est)) / beta
            steps_cv = k_est
            s_curr = s_est

    # Exact boundary step completion (at most a few iterations when ratio <= 0).
    while s_curr < target_soc - tol:
        p_taper = _cc_cv_max_charge_power_kw(
            s_curr, p_charge_max_kw, cc_cv_knee_soc, cv_end_power_fraction
        )
        ds_full = _step_charge_soc_delta(
            s_curr, p_taper, battery_capacity_kwh, eta_charge, timestep_hours
        )
        if ds_full <= 0.0:
            return math.inf
        if s_curr + ds_full >= target_soc - tol:
            frac = max(0.0, min(1.0, (target_soc - s_curr) / ds_full))
            return float(n_cc + steps_cv) + frac
        s_curr += ds_full
        steps_cv += 1

    return float(n_cc + steps_cv)


def _backward_required_soc_step(
    next_soc: float,
    battery_capacity_kwh: float,
    p_charge_max_kw: float,
    eta_charge: float,
    cc_cv_knee_soc: float,
    cv_end_power_fraction: float,
    timestep_hours: float,
) -> float:
    """Exact inverse of one discrete CC-CV forward step: min ``soc_t`` reaching ``next_soc``."""
    alpha = (p_charge_max_kw * timestep_hours * eta_charge) / battery_capacity_kwh
    cc_candidate = next_soc - alpha
    if cc_candidate <= cc_cv_knee_soc or cc_cv_knee_soc >= 1.0:
        return max(0.0, cc_candidate)

    beta = (1.0 - cv_end_power_fraction) / (1.0 - cc_cv_knee_soc)
    if beta <= 0.0:
        return max(0.0, cc_candidate)

    denom = 1.0 - alpha * beta
    if denom <= 0.0:
        return max(0.0, cc_cv_knee_soc)

    cv_candidate = (next_soc - alpha * (1.0 + beta * cc_cv_knee_soc)) / denom
    return max(0.0, min(next_soc, cv_candidate))


def _compute_backward_required_trajectory(
    connection_steps: int,
    target_soc: float,
    battery_capacity_kwh: float,
    p_charge_max_kw: float,
    eta_charge: float,
    cc_cv_knee_soc: float,
    cv_end_power_fraction: float,
    timestep_hours: float,
) -> list[float]:
    """Compute minimum required SoC at each step offset ``0..connection_steps``."""
    req = [0.0] * (connection_steps + 1)
    req[connection_steps] = target_soc
    for k in range(connection_steps - 1, -1, -1):
        req[k] = _backward_required_soc_step(
            req[k + 1],
            battery_capacity_kwh,
            p_charge_max_kw,
            eta_charge,
            cc_cv_knee_soc,
            cv_end_power_fraction,
            timestep_hours,
        )
    return req


def _parse_session_physics(
    raw: dict[str, Any],
    *,
    prefix: str = "",
    horizon_steps: int | None = None,
    require_session_id: bool = False,
) -> dict[str, Any]:
    """Validate and normalize EV session battery, charger, and window parameters."""
    p = f"{prefix}." if prefix else ""

    session_id = ""
    if require_session_id:
        session_id = _require_non_empty_str(raw.get("session_id"), f"{p}session_id")
    elif "session_id" in raw and raw["session_id"] is not None:
        session_id = _require_non_empty_str(raw["session_id"], f"{p}session_id")

    vehicle_id_raw = raw.get("vehicle_id")
    if vehicle_id_raw is not None:
        vehicle_id = _require_non_empty_str(vehicle_id_raw, f"{p}vehicle_id")
    else:
        vehicle_id = session_id

    battery_capacity_kwh = _require_positive_float(
        raw.get("battery_capacity_kwh"), f"{p}battery_capacity_kwh"
    )
    arrival_soc = _require_unit_interval(raw.get("arrival_soc"), f"{p}arrival_soc")
    target_soc = _require_unit_interval(raw.get("target_soc"), f"{p}target_soc")

    min_soc_raw = raw.get("min_soc", _DEFAULT_MIN_SOC)
    min_soc = _require_unit_interval(min_soc_raw, f"{p}min_soc")

    if "v2g_min_soc" in raw and raw["v2g_min_soc"] is not None:
        v2g_min_soc = _require_unit_interval(raw["v2g_min_soc"], f"{p}v2g_min_soc")
        if v2g_min_soc < min_soc:
            raise ValueError(
                f"'{p}v2g_min_soc' ({v2g_min_soc}) must be >= '{p}min_soc' ({min_soc})"
            )
    else:
        v2g_min_soc = max(min_soc, _DEFAULT_V2G_MIN_SOC)

    p_charge_max_kw = _require_positive_float(
        raw.get("p_charge_max_kw"), f"{p}p_charge_max_kw"
    )
    p_v2g_max_kw = _require_non_negative_float(
        raw.get("p_v2g_max_kw", 0.0), f"{p}p_v2g_max_kw"
    )
    eta_charge = _require_open_zero_unit_interval(
        raw.get("eta_charge", _DEFAULT_ETA_CHARGE), f"{p}eta_charge"
    )
    eta_discharge = _require_open_zero_unit_interval(
        raw.get("eta_discharge", _DEFAULT_ETA_DISCHARGE), f"{p}eta_discharge"
    )
    cc_cv_knee_soc = _require_open_zero_unit_interval(
        raw.get("cc_cv_knee_soc", _DEFAULT_CC_CV_KNEE_SOC), f"{p}cc_cv_knee_soc"
    )
    cv_end_power_fraction = _require_open_zero_unit_interval(
        raw.get("cv_end_power_fraction", _DEFAULT_CV_END_POWER_FRACTION),
        f"{p}cv_end_power_fraction",
    )

    arrival_step = _require_int(raw.get("arrival_step"), f"{p}arrival_step")
    departure_step = _require_int(raw.get("departure_step"), f"{p}departure_step")
    if arrival_step < 0:
        raise ValueError(f"'{p}arrival_step' must be >= 0, got {arrival_step}")
    if departure_step <= arrival_step:
        raise ValueError(
            f"'{p}departure_step' ({departure_step}) must be > "
            f"'{p}arrival_step' ({arrival_step})"
        )
    if horizon_steps is not None and departure_step > horizon_steps:
        raise ValueError(
            f"'{p}departure_step' ({departure_step}) must be <= "
            f"horizon_steps ({horizon_steps})"
        )

    return {
        "session_id": session_id,
        "vehicle_id": vehicle_id,
        "battery_capacity_kwh": battery_capacity_kwh,
        "arrival_soc": arrival_soc,
        "target_soc": target_soc,
        "min_soc": min_soc,
        "v2g_min_soc": v2g_min_soc,
        "p_charge_max_kw": p_charge_max_kw,
        "p_v2g_max_kw": p_v2g_max_kw,
        "eta_charge": eta_charge,
        "eta_discharge": eta_discharge,
        "cc_cv_knee_soc": cc_cv_knee_soc,
        "cv_end_power_fraction": cv_end_power_fraction,
        "arrival_step": arrival_step,
        "departure_step": departure_step,
    }


def _encode_ocpp_schedule_periods(
    power_series_kw: list[float],
    start_step_offset: int,
    timestep_hours: float,
) -> list[dict[str, Any]]:
    """Run-length encode a step-wise power schedule into OCPP 2.0.1 periods."""
    if not power_series_kw:
        return []

    step_seconds = int(round(timestep_hours * 3600.0))
    periods: list[dict[str, Any]] = []
    prev_val: float | None = None

    for idx, raw_kw in enumerate(power_series_kw):
        kw = 0.0 if abs(raw_kw) <= 1e-12 else raw_kw
        if prev_val is None or not _is_close_scaled(
            kw, prev_val, max(1.0, abs(kw), abs(prev_val))
        ):
            periods.append(
                {
                    "start_step": start_step_offset + idx,
                    "start_period_seconds": idx * step_seconds,
                    "limit_kw": kw,
                }
            )
            prev_val = kw

    return periods


# ---------------------------------------------------------------------------
# Public API 1: Per-Vehicle CC-CV Taper & Connection Physics
# ---------------------------------------------------------------------------
def compute_ev_charging_envelope(params: dict[str, Any]) -> dict[str, Any]:
    """Compute per-vehicle CC-CV charging taper, feasible SoC envelope, and laxity.

    Args:
        params: Vehicle battery, charger, taper, and connection window parameters:
            - ``battery_capacity_kwh`` (float, > 0): Usable battery energy [kWh].
            - ``arrival_soc`` (float, [0, 1]): Initial state of charge [-].
            - ``target_soc`` (float, [0, 1]): Desired departure state of charge [-].
            - ``min_soc`` (float, [0, 1], default 0.0): Hard battery floor [-].
            - ``v2g_min_soc`` (float, [min_soc, 1], default max(min_soc, 0.20)):
              Minimum mobility reserve SoC floor for V2G discharging [-].
            - ``p_charge_max_kw`` (float, > 0): Rated charger AC/DC input power [kW].
            - ``p_v2g_max_kw`` (float, >= 0, default 0.0): Max V2G export power [kW].
            - ``eta_charge`` (float, (0, 1], default 0.92): Charging efficiency [-].
            - ``eta_discharge`` (float, (0, 1], default 0.92): Discharging efficiency [-].
            - ``cc_cv_knee_soc`` (float, (0, 1], default 0.80): CC-to-CV transition SoC [-].
            - ``cv_end_power_fraction`` (float, (0, 1], default 0.15): Power ratio at SoC->1 [-].
            - ``arrival_step`` (int, >= 0): Connection start step index.
            - ``departure_step`` (int, > arrival_step): Connection end step index.
            - ``timestep_hours`` (float, > 0, default 1.0): Step duration [h].

    Returns:
        Dict with CC-CV power points, earliest/latest feasible SoC and power trajectories,
        laxity (steps and hours), minimum required grid energy [kWh], and reachability.
    """
    cfg = _require_mapping(params, "params")
    timestep_hours = _require_positive_float(
        cfg.get("timestep_hours", _DEFAULT_TIMESTEP_HOURS), "timestep_hours"
    )
    session = _parse_session_physics(cfg)

    cap: float = session["battery_capacity_kwh"]
    arrival_soc: float = session["arrival_soc"]
    target_soc: float = session["target_soc"]
    min_soc: float = session["min_soc"]
    v2g_min_soc: float = session["v2g_min_soc"]
    p_charge_max_kw: float = session["p_charge_max_kw"]
    p_v2g_max_kw: float = session["p_v2g_max_kw"]
    eta_charge: float = session["eta_charge"]
    eta_discharge: float = session["eta_discharge"]
    cc_cv_knee_soc: float = session["cc_cv_knee_soc"]
    cv_end_power_fraction: float = session["cv_end_power_fraction"]
    arrival_step: int = session["arrival_step"]
    departure_step: int = session["departure_step"]

    connection_steps = departure_step - arrival_step
    connection_hours = connection_steps * timestep_hours
    soc_tol = _scaled_abs_tol(max(1.0, target_soc))

    # Earliest-feasible trajectory (charge ASAP at max CC-CV power up to target_soc).
    earliest_soc: list[float] = [arrival_soc]
    earliest_power: list[float] = []
    chg_kwh_terms: list[float] = []
    soc_curr = arrival_soc

    for _ in range(connection_steps):
        if soc_curr >= target_soc - soc_tol:
            p_step = 0.0
        else:
            p_taper = _cc_cv_max_charge_power_kw(
                soc_curr, p_charge_max_kw, cc_cv_knee_soc, cv_end_power_fraction
            )
            p_need = ((target_soc - soc_curr) * cap) / (eta_charge * timestep_hours)
            p_step = min(p_taper, p_need)
        earliest_power.append(p_step)
        chg_kwh_terms.append(p_step * timestep_hours)
        soc_curr = arrival_soc + (math.fsum(chg_kwh_terms) * eta_charge) / cap
        earliest_soc.append(soc_curr)

    max_achievable_soc = earliest_soc[-1]
    target_reachable = max_achievable_soc >= target_soc - soc_tol

    min_steps_exact = _min_steps_to_target_exact(
        arrival_soc,
        target_soc,
        cap,
        p_charge_max_kw,
        eta_charge,
        cc_cv_knee_soc,
        cv_end_power_fraction,
        timestep_hours,
    )
    min_steps_int = (
        int(math.ceil(min_steps_exact - 1e-12)) if min_steps_exact > 0.0 else 0
    )
    laxity_steps = connection_steps - min_steps_int
    laxity_hours = (connection_steps - min_steps_exact) * timestep_hours

    # Latest-feasible trajectory (delay charging as late as possible while hitting target_soc).
    if not target_reachable:
        latest_soc = list(earliest_soc)
        latest_power = list(earliest_power)
    else:
        req_back = _compute_backward_required_trajectory(
            connection_steps,
            target_soc,
            cap,
            p_charge_max_kw,
            eta_charge,
            cc_cv_knee_soc,
            cv_end_power_fraction,
            timestep_hours,
        )
        latest_soc = [arrival_soc]
        latest_power = []
        late_chg_terms: list[float] = []
        soc_late = arrival_soc
        for k in range(connection_steps):
            req_next = max(arrival_soc, req_back[k + 1])
            if soc_late >= req_next - soc_tol:
                p_late = 0.0
            else:
                p_taper = _cc_cv_max_charge_power_kw(
                    soc_late, p_charge_max_kw, cc_cv_knee_soc, cv_end_power_fraction
                )
                p_need = ((req_next - soc_late) * cap) / (eta_charge * timestep_hours)
                p_late = min(p_taper, p_need)
            latest_power.append(p_late)
            late_chg_terms.append(p_late * timestep_hours)
            soc_late = arrival_soc + (math.fsum(late_chg_terms) * eta_charge) / cap
            latest_soc.append(soc_late)

    min_required_grid_energy_kwh = max(
        0.0, (target_soc - arrival_soc) * cap / eta_charge
    )
    v2g_available_energy_kwh = (
        max(0.0, (arrival_soc - v2g_min_soc) * cap * eta_discharge)
        if p_v2g_max_kw > 0.0
        else 0.0
    )

    cv_midpoint_soc = 0.5 * (cc_cv_knee_soc + 1.0)
    return {
        "battery_capacity_kwh": cap,
        "arrival_soc": arrival_soc,
        "target_soc": target_soc,
        "min_soc": min_soc,
        "v2g_min_soc": v2g_min_soc,
        "p_charge_max_kw": p_charge_max_kw,
        "p_v2g_max_kw": p_v2g_max_kw,
        "eta_charge": eta_charge,
        "eta_discharge": eta_discharge,
        "cc_cv_knee_soc": cc_cv_knee_soc,
        "cv_end_power_fraction": cv_end_power_fraction,
        "arrival_step": arrival_step,
        "departure_step": departure_step,
        "connection_steps": connection_steps,
        "connection_hours": connection_hours,
        "timestep_hours": timestep_hours,
        "p_max_at_arrival_kw": _cc_cv_max_charge_power_kw(
            arrival_soc, p_charge_max_kw, cc_cv_knee_soc, cv_end_power_fraction
        ),
        "p_max_at_knee_kw": _cc_cv_max_charge_power_kw(
            cc_cv_knee_soc, p_charge_max_kw, cc_cv_knee_soc, cv_end_power_fraction
        ),
        "p_max_at_cv_midpoint_kw": _cc_cv_max_charge_power_kw(
            cv_midpoint_soc, p_charge_max_kw, cc_cv_knee_soc, cv_end_power_fraction
        ),
        "p_max_at_full_kw": _cc_cv_max_charge_power_kw(
            1.0, p_charge_max_kw, cc_cv_knee_soc, cv_end_power_fraction
        ),
        "earliest_soc_trajectory": earliest_soc,
        "latest_soc_trajectory": latest_soc,
        "earliest_charge_power_kw": earliest_power,
        "latest_charge_power_kw": latest_power,
        "min_steps_to_target": min_steps_int,
        "min_steps_to_target_exact": min_steps_exact,
        "min_hours_to_target": min_steps_exact * timestep_hours,
        "laxity_steps": laxity_steps,
        "laxity_hours": laxity_hours,
        "min_required_grid_energy_kwh": min_required_grid_energy_kwh,
        "max_achievable_soc": max_achievable_soc,
        "target_reachable": target_reachable,
        "v2g_available_energy_kwh": v2g_available_energy_kwh,
    }


# ---------------------------------------------------------------------------
# Internal price-aware valley-filling & V2G planner
# ---------------------------------------------------------------------------
def _plan_price_v2g_schedules(
    sessions: list[dict[str, Any]],
    required_trajectories: list[list[float]],
    p_site_max_kw: list[float],
    base_load_kw: list[float],
    price_eur_per_kwh: list[float],
    export_price_eur_per_kwh: list[float],
    timestep_hours: float,
    v2g_enabled: bool,
    v2g_degradation_eur_per_kwh: float,
    peak_shaving_target_kw: float | None,
) -> tuple[list[dict[int, float]], list[dict[int, float]]]:
    """Build fleet-coordinated price-optimal charge and V2G discharge plans.

    Pass 1 reserves mandatory charging in EDF order across each session's cheapest
    available steps, breaking price ties by total planned site load (valley-filling).
    Pass 2 (when ``v2g_enabled=True``) schedules V2G discharging on high-price or
    peak-shaving steps paired with future low-price recharge slots while preserving
    ``v2g_min_soc`` and departure ``target_soc``.
    """
    n_sessions = len(sessions)
    horizon_steps = len(p_site_max_kw)
    residual_headroom = [
        max(0.0, p_site_max_kw[t] - base_load_kw[t]) for t in range(horizon_steps)
    ]
    planned_fleet_net = [0.0] * horizon_steps

    planned_chg: list[dict[int, float]] = [{} for _ in range(n_sessions)]
    planned_dis: list[dict[int, float]] = [{} for _ in range(n_sessions)]

    # EDF ordering ensures tight-deadline sessions reserve cheap headroom first.
    edf_order = sorted(
        range(n_sessions),
        key=lambda i: (sessions[i]["departure_step"], sessions[i]["session_id"]),
    )

    # Pass 1: Valley-filling base charging reservations.
    for idx in edf_order:
        s = sessions[idx]
        a_step: int = s["arrival_step"]
        d_step: int = s["departure_step"]
        cap: float = s["battery_capacity_kwh"]
        arrival_soc: float = s["arrival_soc"]
        target_soc: float = s["target_soc"]
        p_max: float = s["p_charge_max_kw"]
        eta_c: float = s["eta_charge"]
        knee: float = s["cc_cv_knee_soc"]
        end_frac: float = s["cv_end_power_fraction"]

        soc_tol = _scaled_abs_tol(max(1.0, target_soc))
        if arrival_soc >= target_soc - soc_tol:
            continue

        # Rank steps by price ascending, then current total site load ascending (valley-fill).
        candidate_steps = sorted(
            range(a_step, d_step),
            key=lambda t: (
                price_eur_per_kwh[t],
                base_load_kw[t] + planned_fleet_net[t],
                t,
            ),
        )

        soc_est = arrival_soc
        for t in candidate_steps:
            if soc_est >= target_soc - soc_tol:
                break
            headroom = residual_headroom[t]
            if headroom <= 1e-12:
                continue
            p_taper = _cc_cv_max_charge_power_kw(soc_est, p_max, knee, end_frac)
            p_need = ((target_soc - soc_est) * cap) / (eta_c * timestep_hours)
            p_alloc = min(headroom, p_taper, p_need)
            if p_alloc <= 1e-12:
                continue
            planned_chg[idx][t] = p_alloc
            residual_headroom[t] = max(0.0, headroom - p_alloc)
            planned_fleet_net[t] += p_alloc
            soc_est += (p_alloc * timestep_hours * eta_c) / cap

    if not v2g_enabled:
        return planned_chg, planned_dis

    # Pass 2: Coordinated V2G peak shaving & price arbitrage.
    lookahead_steps = max(1, int(round(_MAX_V2G_LOOKAHEAD_HOURS / timestep_hours)))

    for idx in edf_order:
        s = sessions[idx]
        p_v2g_max: float = s["p_v2g_max_kw"]
        if p_v2g_max <= 0.0:
            continue

        a_step = s["arrival_step"]
        d_step = s["departure_step"]
        conn_steps = d_step - a_step
        cap = s["battery_capacity_kwh"]
        arrival_soc = s["arrival_soc"]
        target_soc = s["target_soc"]
        v2g_min_soc: float = s["v2g_min_soc"]
        p_chg_max: float = s["p_charge_max_kw"]
        eta_c = s["eta_charge"]
        eta_d: float = s["eta_discharge"]
        knee = s["cc_cv_knee_soc"]
        end_frac = s["cv_end_power_fraction"]
        req_traj = required_trajectories[idx]

        # Build chronological planned SoC profile for this session.
        soc_plan = [0.0] * (conn_steps + 1)
        soc_plan[0] = arrival_soc
        chg_map = planned_chg[idx]
        for k in range(conn_steps):
            p_c = chg_map.get(a_step + k, 0.0)
            soc_plan[k + 1] = soc_plan[k] + (p_c * timestep_hours * eta_c) / cap

        # Prioritize overload/peak-shaving steps first, then highest export price & load.
        def _dis_sort_key(t: int) -> tuple[int, float, float, int]:
            site_load = base_load_kw[t] + planned_fleet_net[t]
            overload_flag = 0 if site_load > p_site_max_kw[t] + 1e-9 else 1
            peak_flag = (
                0
                if (
                    peak_shaving_target_kw is not None
                    and site_load > peak_shaving_target_kw + 1e-9
                )
                else 1
            )
            return (
                overload_flag * 2 + peak_flag,
                -export_price_eur_per_kwh[t],
                -site_load,
                t,
            )

        discharge_candidates = sorted(range(a_step, d_step), key=_dis_sort_key)

        for t_dis in discharge_candidates:
            if chg_map.get(t_dis, 0.0) > 1e-12:
                continue
            k_dis = t_dis - a_step
            soc_here = soc_plan[k_dis]
            soc_floor_next = max(v2g_min_soc, req_traj[k_dis + 1])
            avail_soc = soc_here - soc_floor_next
            if avail_soc <= 1e-12:
                continue

            p_dis_max_here = min(
                p_v2g_max,
                (avail_soc * cap * eta_d) / timestep_hours,
            )
            if p_dis_max_here <= 1e-12:
                continue

            site_load_now = base_load_kw[t_dis] + planned_fleet_net[t_dis]
            overload_excess = max(0.0, site_load_now - p_site_max_kw[t_dis])
            peak_excess = (
                max(0.0, site_load_now - peak_shaving_target_kw)
                if peak_shaving_target_kw is not None
                else 0.0
            )
            forced_shave_kw = max(overload_excess, peak_excess)
            export_px = export_price_eur_per_kwh[t_dis]
            deg_hurdle = v2g_degradation_eur_per_kwh / eta_d

            # 1) Surplus SoC above target_soc (no recharge required).
            surplus_soc = max(0.0, soc_plan[conn_steps] - target_soc)
            used_dis_kw = 0.0
            if surplus_soc > 1e-12 and (
                export_px > deg_hurdle + 1e-9 or forced_shave_kw > 1e-9
            ):
                # Ensure intermediate trajectory stays >= v2g_min_soc and req_traj.
                min_margin = surplus_soc
                for k_chk in range(k_dis + 1, conn_steps + 1):
                    margin = soc_plan[k_chk] - max(v2g_min_soc, req_traj[k_chk])
                    if margin < min_margin:
                        min_margin = margin
                    if min_margin <= 1e-12:
                        break
                if min_margin > 1e-12:
                    p_surplus_cap = min(
                        p_dis_max_here,
                        (min_margin * cap * eta_d) / timestep_hours,
                    )
                    if export_px <= deg_hurdle + 1e-9:
                        p_surplus_cap = min(p_surplus_cap, forced_shave_kw)
                    if p_surplus_cap > 1e-12:
                        used_dis_kw = p_surplus_cap
                        ds = (p_surplus_cap * timestep_hours) / (eta_d * cap)
                        for k_upd in range(k_dis + 1, conn_steps + 1):
                            soc_plan[k_upd] -= ds

            # 2) Round-trip arbitrage or peak-shaving paired with future recharge.
            rem_dis_kw = p_dis_max_here - used_dis_kw
            if rem_dis_kw > 1e-12 and t_dis + 1 < d_step:
                search_end = min(d_step, t_dis + 1 + lookahead_steps)
                # Build cheapest recharge candidates strictly after t_dis.
                recharge_cands: list[int] = []
                for t_c in range(t_dis + 1, search_end):
                    if residual_headroom[t_c] <= 1e-12:
                        continue
                    if planned_dis[idx].get(t_c, 0.0) > 1e-12:
                        continue
                    existing_c = chg_map.get(t_c, 0.0)
                    if existing_c >= p_chg_max - 1e-12:
                        continue
                    rt_cost = price_eur_per_kwh[t_c] / (eta_c * eta_d) + deg_hurdle
                    if (
                        export_px > rt_cost + 1e-9
                        or forced_shave_kw > used_dis_kw + 1e-9
                    ):
                        recharge_cands.append(t_c)

                if recharge_cands:
                    recharge_cands.sort(
                        key=lambda t_c: (
                            price_eur_per_kwh[t_c],
                            base_load_kw[t_c] + planned_fleet_net[t_c],
                            t_c,
                        )
                    )

                    for t_c in recharge_cands:
                        if rem_dis_kw <= 1e-12:
                            break
                        rt_cost = price_eur_per_kwh[t_c] / (eta_c * eta_d) + deg_hurdle
                        is_arb = export_px > rt_cost + 1e-9
                        shave_rem = max(0.0, forced_shave_kw - used_dis_kw)
                        if not is_arb and shave_rem <= 1e-12:
                            continue

                        k_c = t_c - a_step
                        # Check safe SoC margin across [k_dis + 1 .. k_c].
                        min_margin = (rem_dis_kw * timestep_hours) / (eta_d * cap)
                        for k_chk in range(k_dis + 1, k_c + 1):
                            floor_k = max(v2g_min_soc, req_traj[k_chk])
                            margin = soc_plan[k_chk] - floor_k
                            if margin < min_margin:
                                min_margin = margin
                            if min_margin <= 1e-12:
                                break
                        if min_margin <= 1e-12:
                            continue

                        # Conservative CC-CV charge ceiling at step t_c.
                        if soc_plan[k_c] >= 1.0:
                            p_taper_c = p_chg_max * end_frac
                        else:
                            p_taper_c = _cc_cv_max_charge_power_kw(
                                soc_plan[k_c],
                                p_chg_max,
                                knee,
                                end_frac,
                            )
                        existing_c = chg_map.get(t_c, 0.0)
                        p_chg_room = min(
                            residual_headroom[t_c],
                            max(0.0, p_taper_c - existing_c),
                        )
                        if p_chg_room <= 1e-12:
                            continue

                        # Match battery energy: p_dis / eta_d == p_chg_add * eta_c.
                        p_dis_limit_by_chg = p_chg_room * eta_c * eta_d
                        p_dis_limit_by_soc = (min_margin * cap * eta_d) / timestep_hours
                        p_dis_add = min(
                            rem_dis_kw, p_dis_limit_by_chg, p_dis_limit_by_soc
                        )
                        if not is_arb:
                            p_dis_add = min(p_dis_add, shave_rem)
                        if p_dis_add <= 1e-12:
                            continue

                        p_chg_add = p_dis_add / (eta_c * eta_d)
                        chg_map[t_c] = existing_c + p_chg_add
                        residual_headroom[t_c] = max(
                            0.0, residual_headroom[t_c] - p_chg_add
                        )
                        planned_fleet_net[t_c] += p_chg_add

                        ds = (p_dis_add * timestep_hours) / (eta_d * cap)
                        for k_upd in range(k_dis + 1, k_c + 1):
                            soc_plan[k_upd] -= ds

                        used_dis_kw += p_dis_add
                        rem_dis_kw -= p_dis_add

            if used_dis_kw > 1e-12:
                planned_dis[idx][t_dis] = used_dis_kw
                planned_fleet_net[t_dis] -= used_dis_kw

    return planned_chg, planned_dis


# ---------------------------------------------------------------------------
# Public API 2: Depot Transformer-Constrained Smart Scheduling
# ---------------------------------------------------------------------------
def simulate_ev_fleet_depot(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate multi-vehicle EV depot charging & V2G under transformer limits.

    Supports four deterministic scheduling strategies:
        - ``"uncontrolled"``: Immediate max CC-CV charging; proportional curtailment
          if aggregate demand exceeds available transformer headroom.
        - ``"edf"``: Earliest Deadline First (ascending ``departure_step``, tie-break
          ``session_id``).
        - ``"llf"``: Least Laxity First (ascending ``remaining_steps - min_steps``,
          prioritizing zero/negative-laxity sessions).
        - ``"price_v2g"``: Fleet-coordinated price-aware valley-filling with optional
          bidirectional V2G peak shaving and arbitrage while protecting departure SoC.

    Args:
        params: Depot configuration, site cap, base load, tariffs, strategy, and
            list of EV ``sessions``.

    Returns:
        Dict with fleet-level KPIs, exact energy balance reconciliation, site-cap
        compliance flags, step-wise power time series, OCPP 2.0.1 ``ChargingProfile``
        schedule periods, and per-session results.
    """
    cfg = _require_mapping(params, "params")
    horizon_steps = _infer_horizon_steps(cfg)
    timestep_hours = _require_positive_float(
        cfg.get("timestep_hours", _DEFAULT_TIMESTEP_HOURS), "timestep_hours"
    )

    strategy_raw = cfg.get("strategy", "uncontrolled")
    if (
        not isinstance(strategy_raw, str)
        or strategy_raw not in _VALID_SIMULATION_STRATEGIES
    ):
        raise ValueError(
            f"'strategy' must be one of {sorted(_VALID_SIMULATION_STRATEGIES)}, "
            f"got {strategy_raw!r}"
        )
    strategy: str = strategy_raw

    if "v2g_enabled" in cfg and cfg["v2g_enabled"] is not None:
        v2g_enabled = _require_bool(cfg["v2g_enabled"], "v2g_enabled")
    else:
        v2g_enabled = strategy == "price_v2g"

    if "p_site_max_kw" not in cfg:
        raise ValueError("'p_site_max_kw' is required")
    p_site_max_kw = _expand_series(
        cfg["p_site_max_kw"], "p_site_max_kw", horizon_steps, allow_negative=False
    )
    base_load_kw = _expand_series(
        cfg.get("base_load_kw", _DEFAULT_BASE_LOAD_KW),
        "base_load_kw",
        horizon_steps,
        allow_negative=False,
    )
    price_eur_per_kwh = _expand_series(
        cfg.get("price_eur_per_kwh", _DEFAULT_PRICE_EUR_PER_KWH),
        "price_eur_per_kwh",
        horizon_steps,
        allow_negative=True,
    )
    if (
        "export_price_eur_per_kwh" in cfg
        and cfg["export_price_eur_per_kwh"] is not None
    ):
        export_price_eur_per_kwh = _expand_series(
            cfg["export_price_eur_per_kwh"],
            "export_price_eur_per_kwh",
            horizon_steps,
            allow_negative=True,
        )
    else:
        export_price_eur_per_kwh = list(price_eur_per_kwh)

    v2g_degradation_eur_per_kwh = _require_non_negative_float(
        cfg.get(
            "v2g_degradation_cost_eur_per_kwh", _DEFAULT_V2G_DEGRADATION_EUR_PER_KWH
        ),
        "v2g_degradation_cost_eur_per_kwh",
    )
    peak_shaving_target_kw: float | None = None
    if "peak_shaving_target_kw" in cfg and cfg["peak_shaving_target_kw"] is not None:
        peak_shaving_target_kw = _require_non_negative_float(
            cfg["peak_shaving_target_kw"], "peak_shaving_target_kw"
        )

    sessions_raw = cfg.get("sessions")
    if not isinstance(sessions_raw, list):
        raise ValueError("'sessions' must be a list of session dicts")

    sessions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(sessions_raw):
        item_map = _require_mapping(item, f"sessions[{idx}]")
        parsed = _parse_session_physics(
            item_map,
            prefix=f"sessions[{idx}]",
            horizon_steps=horizon_steps,
            require_session_id=True,
        )
        sid: str = parsed["session_id"]
        if sid in seen_ids:
            raise ValueError(f"Duplicate session_id '{sid}' in 'sessions'")
        seen_ids.add(sid)
        sessions.append(parsed)

    n_sessions = len(sessions)

    # Pre-index arrivals & departures for O(T + sum(connection_steps)) stepping.
    arrivals_by_step: defaultdict[int, list[int]] = defaultdict(list)
    departures_by_step: defaultdict[int, list[int]] = defaultdict(list)
    required_trajectories: list[list[float]] = []
    single_vehicle_reachable: list[bool] = []

    for idx, s in enumerate(sessions):
        a_step: int = s["arrival_step"]
        d_step: int = s["departure_step"]
        arrivals_by_step[a_step].append(idx)
        departures_by_step[d_step].append(idx)

        conn_steps = d_step - a_step
        min_steps_req = _min_steps_to_target_exact(
            s["arrival_soc"],
            s["target_soc"],
            s["battery_capacity_kwh"],
            s["p_charge_max_kw"],
            s["eta_charge"],
            s["cc_cv_knee_soc"],
            s["cv_end_power_fraction"],
            timestep_hours,
        )
        single_vehicle_reachable.append(min_steps_req <= conn_steps + 1e-9)

        if strategy == "price_v2g":
            required_trajectories.append(
                _compute_backward_required_trajectory(
                    conn_steps,
                    s["target_soc"],
                    s["battery_capacity_kwh"],
                    s["p_charge_max_kw"],
                    s["eta_charge"],
                    s["cc_cv_knee_soc"],
                    s["cv_end_power_fraction"],
                    timestep_hours,
                )
            )
        else:
            required_trajectories.append([])

    # Build coordinated price_v2g plans if requested.
    planned_chg: list[dict[int, float]] = []
    planned_dis: list[dict[int, float]] = []
    if strategy == "price_v2g":
        planned_chg, planned_dis = _plan_price_v2g_schedules(
            sessions,
            required_trajectories,
            p_site_max_kw,
            base_load_kw,
            price_eur_per_kwh,
            export_price_eur_per_kwh,
            timestep_hours,
            v2g_enabled,
            v2g_degradation_eur_per_kwh,
            peak_shaving_target_kw,
        )

    # Per-session live state with Kahan-compensated accumulators for exact conservation.
    socs: list[float] = [s["arrival_soc"] for s in sessions]
    min_socs: list[float] = [s["arrival_soc"] for s in sessions]
    max_socs: list[float] = [s["arrival_soc"] for s in sessions]
    chg_kahan_sum: list[float] = [0.0] * n_sessions
    chg_kahan_comp: list[float] = [0.0] * n_sessions
    dis_kahan_sum: list[float] = [0.0] * n_sessions
    dis_kahan_comp: list[float] = [0.0] * n_sessions
    session_chg_kwh_terms: list[list[float]] = [[] for _ in range(n_sessions)]
    session_dis_kwh_terms: list[list[float]] = [[] for _ in range(n_sessions)]
    session_cost_terms: list[list[float]] = [[] for _ in range(n_sessions)]
    session_rev_terms: list[list[float]] = [[] for _ in range(n_sessions)]
    session_net_power_series: list[list[float]] = [[] for _ in range(n_sessions)]
    session_v2g_floor_ok: list[bool] = [True] * n_sessions

    # Fleet time series.
    p_site_available_kw: list[float] = [
        max(0.0, p_site_max_kw[t] - base_load_kw[t]) for t in range(horizon_steps)
    ]
    p_fleet_charge_kw: list[float] = [0.0] * horizon_steps
    p_fleet_discharge_kw: list[float] = [0.0] * horizon_steps
    p_fleet_net_kw: list[float] = [0.0] * horizon_steps
    p_total_site_kw: list[float] = [0.0] * horizon_steps
    step_charge_cost_terms: list[float] = []
    step_v2g_rev_terms: list[float] = []

    active: set[int] = set()

    for t in range(horizon_steps):
        for dep_idx in departures_by_step.get(t, ()):
            active.discard(dep_idx)
        for arr_idx in arrivals_by_step.get(t, ()):
            active.add(arr_idx)

        avail_kw = p_site_available_kw[t]
        step_chg: dict[int, float] = {}
        step_dis: dict[int, float] = {}

        if active:
            if strategy == "uncontrolled":
                reqs: list[tuple[int, float]] = []
                for idx in sorted(active):
                    s = sessions[idx]
                    soc_i = socs[idx]
                    target_i: float = s["target_soc"]
                    if soc_i >= target_i - _scaled_abs_tol(max(1.0, target_i)):
                        continue
                    p_taper = _cc_cv_max_charge_power_kw(
                        soc_i,
                        s["p_charge_max_kw"],
                        s["cc_cv_knee_soc"],
                        s["cv_end_power_fraction"],
                    )
                    p_need = ((target_i - soc_i) * s["battery_capacity_kwh"]) / (
                        s["eta_charge"] * timestep_hours
                    )
                    p_req = min(p_taper, p_need)
                    if p_req > 1e-12:
                        reqs.append((idx, p_req))

                total_req = math.fsum(p for _, p in reqs)
                if total_req > 0.0 and avail_kw > 0.0:
                    if total_req <= avail_kw:
                        for idx, p_req in reqs:
                            step_chg[idx] = p_req
                    else:
                        scale = avail_kw / total_req
                        allocated: list[tuple[int, float]] = [
                            (idx, p_req * scale) for idx, p_req in reqs
                        ]
                        alloc_total = math.fsum(p for _, p in allocated)
                        if alloc_total > avail_kw and alloc_total > 0.0:
                            fix = avail_kw / alloc_total
                            allocated = [(idx, p * fix) for idx, p in allocated]
                        for idx, p_val in allocated:
                            step_chg[idx] = p_val

            elif strategy == "edf":
                needy = [
                    idx
                    for idx in active
                    if socs[idx]
                    < sessions[idx]["target_soc"]
                    - _scaled_abs_tol(max(1.0, sessions[idx]["target_soc"]))
                ]
                needy.sort(
                    key=lambda idx: (
                        sessions[idx]["departure_step"],
                        sessions[idx]["session_id"],
                    )
                )
                rem_kw = avail_kw
                for idx in needy:
                    if rem_kw <= 1e-12:
                        break
                    s = sessions[idx]
                    p_taper = _cc_cv_max_charge_power_kw(
                        socs[idx],
                        s["p_charge_max_kw"],
                        s["cc_cv_knee_soc"],
                        s["cv_end_power_fraction"],
                    )
                    p_need = (
                        (s["target_soc"] - socs[idx]) * s["battery_capacity_kwh"]
                    ) / (s["eta_charge"] * timestep_hours)
                    p_alloc = min(p_taper, p_need, rem_kw)
                    if p_alloc > 1e-12:
                        step_chg[idx] = p_alloc
                        rem_kw = max(0.0, rem_kw - p_alloc)

            elif strategy == "llf":
                needy_lax: list[tuple[float, int, str, int]] = []
                for idx in active:
                    s = sessions[idx]
                    soc_i = socs[idx]
                    target_i = s["target_soc"]
                    if soc_i >= target_i - _scaled_abs_tol(max(1.0, target_i)):
                        continue
                    rem_steps = s["departure_step"] - t
                    min_steps = _min_steps_to_target_exact(
                        soc_i,
                        target_i,
                        s["battery_capacity_kwh"],
                        s["p_charge_max_kw"],
                        s["eta_charge"],
                        s["cc_cv_knee_soc"],
                        s["cv_end_power_fraction"],
                        timestep_hours,
                    )
                    laxity = round(rem_steps - min_steps, 9)
                    needy_lax.append(
                        (laxity, s["departure_step"], s["session_id"], idx)
                    )
                needy_lax.sort()
                rem_kw = avail_kw
                for _, _, _, idx in needy_lax:
                    if rem_kw <= 1e-12:
                        break
                    s = sessions[idx]
                    p_taper = _cc_cv_max_charge_power_kw(
                        socs[idx],
                        s["p_charge_max_kw"],
                        s["cc_cv_knee_soc"],
                        s["cv_end_power_fraction"],
                    )
                    p_need = (
                        (s["target_soc"] - socs[idx]) * s["battery_capacity_kwh"]
                    ) / (s["eta_charge"] * timestep_hours)
                    p_alloc = min(p_taper, p_need, rem_kw)
                    if p_alloc > 1e-12:
                        step_chg[idx] = p_alloc
                        rem_kw = max(0.0, rem_kw - p_alloc)

            else:  # strategy == "price_v2g"
                rem_kw = avail_kw

                # Phase A: Execute planned V2G discharges (protecting v2g_min_soc & departure).
                if v2g_enabled:
                    for idx in sorted(active):
                        p_plan_dis = planned_dis[idx].get(t, 0.0)
                        if p_plan_dis <= 1e-12:
                            continue
                        s = sessions[idx]
                        k_offset = t - s["arrival_step"]
                        soc_floor = max(
                            s["v2g_min_soc"],
                            required_trajectories[idx][k_offset + 1],
                        )
                        avail_soc = socs[idx] - soc_floor
                        if avail_soc <= 1e-12:
                            continue
                        p_dis_cap = min(
                            s["p_v2g_max_kw"],
                            (avail_soc * s["battery_capacity_kwh"] * s["eta_discharge"])
                            / timestep_hours,
                        )
                        p_dis = min(p_plan_dis, p_dis_cap)
                        if p_dis > 1e-12:
                            step_dis[idx] = p_dis

                # Phase B: Mandatory charging for any session at/below required SoC trajectory.
                mandatory: list[tuple[float, int, str, int, float]] = []
                for idx in active:
                    if idx in step_dis:
                        continue
                    s = sessions[idx]
                    k_offset = t - s["arrival_step"]
                    req_next = required_trajectories[idx][k_offset + 1]
                    soc_tol = _scaled_abs_tol(max(1.0, s["target_soc"]))
                    if socs[idx] < req_next - soc_tol:
                        p_taper = _cc_cv_max_charge_power_kw(
                            socs[idx],
                            s["p_charge_max_kw"],
                            s["cc_cv_knee_soc"],
                            s["cv_end_power_fraction"],
                        )
                        p_mand = (
                            (req_next - socs[idx]) * s["battery_capacity_kwh"]
                        ) / (s["eta_charge"] * timestep_hours)
                        p_req_m = min(p_taper, p_mand)
                        if p_req_m > 1e-12:
                            rem_steps = s["departure_step"] - t
                            min_steps = _min_steps_to_target_exact(
                                socs[idx],
                                s["target_soc"],
                                s["battery_capacity_kwh"],
                                s["p_charge_max_kw"],
                                s["eta_charge"],
                                s["cc_cv_knee_soc"],
                                s["cv_end_power_fraction"],
                                timestep_hours,
                            )
                            mandatory.append(
                                (
                                    round(rem_steps - min_steps, 9),
                                    s["departure_step"],
                                    s["session_id"],
                                    idx,
                                    p_req_m,
                                )
                            )

                mandatory.sort()
                # Mandatory charging may also use behind-the-meter bus power from V2G if needed.
                bus_headroom_mand = rem_kw + math.fsum(step_dis.values())
                for _, _, _, idx, p_req_m in mandatory:
                    if bus_headroom_mand <= 1e-12:
                        break
                    p_alloc = min(p_req_m, bus_headroom_mand)
                    if p_alloc > 1e-12:
                        step_chg[idx] = p_alloc
                        bus_headroom_mand = max(0.0, bus_headroom_mand - p_alloc)
                        rem_kw = max(0.0, rem_kw - p_alloc)

                # Phase C: Planned price-optimal charging.
                planned_order = sorted(
                    (
                        idx
                        for idx in active
                        if idx not in step_dis and planned_chg[idx].get(t, 0.0) > 1e-12
                    ),
                    key=lambda idx: (
                        sessions[idx]["departure_step"],
                        sessions[idx]["session_id"],
                    ),
                )
                for idx in planned_order:
                    if rem_kw <= 1e-12:
                        break
                    s = sessions[idx]
                    soc_i = socs[idx]
                    target_i = s["target_soc"]
                    if soc_i >= target_i - _scaled_abs_tol(max(1.0, target_i)):
                        continue
                    p_taper = _cc_cv_max_charge_power_kw(
                        soc_i,
                        s["p_charge_max_kw"],
                        s["cc_cv_knee_soc"],
                        s["cv_end_power_fraction"],
                    )
                    p_need = ((target_i - soc_i) * s["battery_capacity_kwh"]) / (
                        s["eta_charge"] * timestep_hours
                    )
                    already = step_chg.get(idx, 0.0)
                    p_goal = min(p_taper, p_need, max(already, planned_chg[idx][t]))
                    p_add = min(max(0.0, p_goal - already), rem_kw)
                    if p_add > 1e-12:
                        step_chg[idx] = already + p_add
                        rem_kw = max(0.0, rem_kw - p_add)

                # Phase D: Catch-up charging ONLY when an actual energy shortfall
                # remains relative to future planned net energy (never displace
                # cheaper or lower-load future planned steps).
                if rem_kw > 1e-12:
                    catchup: list[tuple[float, int, str, int, float]] = []
                    for idx in active:
                        if idx in step_dis:
                            continue
                        s = sessions[idx]
                        soc_i = socs[idx]
                        target_i = s["target_soc"]
                        if soc_i >= target_i - _scaled_abs_tol(max(1.0, target_i)):
                            continue
                        already = step_chg.get(idx, 0.0)
                        p_taper = _cc_cv_max_charge_power_kw(
                            soc_i,
                            s["p_charge_max_kw"],
                            s["cc_cv_knee_soc"],
                            s["cv_end_power_fraction"],
                        )
                        if already >= p_taper - 1e-12:
                            continue
                        eta_c = s["eta_charge"]
                        eta_d = s["eta_discharge"]
                        rem_batt_needed = (target_i - soc_i) * s[
                            "battery_capacity_kwh"
                        ] - already * timestep_hours * eta_c
                        if rem_batt_needed <= 1e-12:
                            continue
                        future_planned_chg_kwh = (
                            math.fsum(
                                p_val
                                for t_f, p_val in planned_chg[idx].items()
                                if t_f > t
                            )
                            * timestep_hours
                        )
                        future_planned_dis_kwh = (
                            math.fsum(
                                p_val
                                for t_f, p_val in planned_dis[idx].items()
                                if t_f > t
                            )
                            * timestep_hours
                        )
                        future_net_batt_kwh = (
                            future_planned_chg_kwh * eta_c
                            - future_planned_dis_kwh / eta_d
                        )
                        shortfall_grid_kwh = (
                            rem_batt_needed - future_net_batt_kwh
                        ) / eta_c
                        if shortfall_grid_kwh > 1e-9:
                            rem_steps = s["departure_step"] - t
                            min_steps = _min_steps_to_target_exact(
                                soc_i,
                                target_i,
                                s["battery_capacity_kwh"],
                                s["p_charge_max_kw"],
                                eta_c,
                                s["cc_cv_knee_soc"],
                                s["cv_end_power_fraction"],
                                timestep_hours,
                            )
                            catchup.append(
                                (
                                    round(rem_steps - min_steps, 9),
                                    s["departure_step"],
                                    s["session_id"],
                                    idx,
                                    shortfall_grid_kwh / timestep_hours,
                                )
                            )

                    catchup.sort()
                    for _, _, _, idx, shortfall_kw in catchup:
                        if rem_kw <= 1e-12:
                            break
                        s = sessions[idx]
                        already = step_chg.get(idx, 0.0)
                        p_taper = _cc_cv_max_charge_power_kw(
                            socs[idx],
                            s["p_charge_max_kw"],
                            s["cc_cv_knee_soc"],
                            s["cv_end_power_fraction"],
                        )
                        p_need = (
                            (s["target_soc"] - socs[idx]) * s["battery_capacity_kwh"]
                        ) / (s["eta_charge"] * timestep_hours)
                        p_add = min(
                            max(0.0, min(p_taper, p_need) - already),
                            shortfall_kw,
                            rem_kw,
                        )
                        if p_add > 1e-12:
                            step_chg[idx] = already + p_add
                            rem_kw = max(0.0, rem_kw - p_add)

        # Final hard safety clamp on site net cap: base_load + sum(chg) - sum(dis) <= p_site_max.
        total_chg_step = math.fsum(step_chg.values())
        total_dis_step = math.fsum(step_dis.values())
        max_allowed_chg = max(0.0, p_site_max_kw[t] - base_load_kw[t] + total_dis_step)
        if total_chg_step > max_allowed_chg and total_chg_step > 0.0:
            ratio = max_allowed_chg / total_chg_step
            for idx in list(step_chg.keys()):
                step_chg[idx] *= ratio
            total_chg_step = math.fsum(step_chg.values())

        # Apply state transitions and accumulate energy/costs for active sessions.
        px_in = price_eur_per_kwh[t]
        px_out = export_price_eur_per_kwh[t]

        for idx in sorted(active):
            s = sessions[idx]
            p_c = step_chg.get(idx, 0.0)
            p_d = step_dis.get(idx, 0.0)
            e_c = p_c * timestep_hours
            e_d = p_d * timestep_hours

            if e_c > 0.0:
                y_c = e_c - chg_kahan_comp[idx]
                t_c_sum = chg_kahan_sum[idx] + y_c
                chg_kahan_comp[idx] = (t_c_sum - chg_kahan_sum[idx]) - y_c
                chg_kahan_sum[idx] = t_c_sum
                session_chg_kwh_terms[idx].append(e_c)
                session_cost_terms[idx].append(e_c * px_in)

            if e_d > 0.0:
                y_d = e_d - dis_kahan_comp[idx]
                t_d_sum = dis_kahan_sum[idx] + y_d
                dis_kahan_comp[idx] = (t_d_sum - dis_kahan_sum[idx]) - y_d
                dis_kahan_sum[idx] = t_d_sum
                session_dis_kwh_terms[idx].append(e_d)
                session_rev_terms[idx].append(e_d * px_out)

            soc_new = (
                s["arrival_soc"]
                + (
                    chg_kahan_sum[idx] * s["eta_charge"]
                    - dis_kahan_sum[idx] / s["eta_discharge"]
                )
                / s["battery_capacity_kwh"]
            )
            socs[idx] = soc_new
            if soc_new < min_socs[idx]:
                min_socs[idx] = soc_new
            if soc_new > max_socs[idx]:
                max_socs[idx] = soc_new
            if e_d > 0.0 and soc_new < s["v2g_min_soc"] - _scaled_abs_tol(1.0):
                session_v2g_floor_ok[idx] = False

            session_net_power_series[idx].append(p_c - p_d)

        net_fleet_kw = total_chg_step - total_dis_step
        p_fleet_charge_kw[t] = total_chg_step
        p_fleet_discharge_kw[t] = total_dis_step
        p_fleet_net_kw[t] = net_fleet_kw
        p_total_site_kw[t] = base_load_kw[t] + net_fleet_kw

        if total_chg_step > 0.0:
            step_charge_cost_terms.append(total_chg_step * timestep_hours * px_in)
        if total_dis_step > 0.0:
            step_v2g_rev_terms.append(total_dis_step * timestep_hours * px_out)

    # Assemble per-session results & check exact energy balance.
    session_results: list[dict[str, Any]] = []
    fully_charged_sessions = 0
    all_sessions_reconciled = True

    delta_soc_kwh_list: list[float] = []
    expected_delta_soc_kwh_list: list[float] = []
    unserved_kwh_list: list[float] = []
    unserved_grid_kwh_list: list[float] = []
    grid_chg_kwh_list: list[float] = []
    v2g_dis_kwh_list: list[float] = []

    for idx, s in enumerate(sessions):
        cap = s["battery_capacity_kwh"]
        arrival_soc = s["arrival_soc"]
        target_soc = s["target_soc"]
        dep_soc = socs[idx]
        eta_c = s["eta_charge"]
        eta_d = s["eta_discharge"]

        grid_chg_kwh = math.fsum(session_chg_kwh_terms[idx])
        v2g_dis_kwh = math.fsum(session_dis_kwh_terms[idx])
        delta_soc_kwh = (dep_soc - arrival_soc) * cap
        expected_delta_soc_kwh = grid_chg_kwh * eta_c - v2g_dis_kwh / eta_d
        err_kwh = abs(delta_soc_kwh - expected_delta_soc_kwh)
        scale_kwh = max(
            abs(delta_soc_kwh),
            abs(expected_delta_soc_kwh),
            grid_chg_kwh,
            v2g_dis_kwh,
            cap,
        )
        reconciled = _is_close_scaled(delta_soc_kwh, expected_delta_soc_kwh, scale_kwh)
        if not reconciled:
            all_sessions_reconciled = False

        soc_tol = _scaled_abs_tol(max(1.0, target_soc))
        target_met = dep_soc >= target_soc - soc_tol
        if target_met:
            fully_charged_sessions += 1

        unserved_kwh = 0.0 if target_met else max(0.0, (target_soc - dep_soc) * cap)
        unserved_grid_kwh = unserved_kwh / eta_c

        energy_cost = math.fsum(session_cost_terms[idx])
        v2g_rev = math.fsum(session_rev_terms[idx])

        delta_soc_kwh_list.append(delta_soc_kwh)
        expected_delta_soc_kwh_list.append(expected_delta_soc_kwh)
        unserved_kwh_list.append(unserved_kwh)
        unserved_grid_kwh_list.append(unserved_grid_kwh)
        grid_chg_kwh_list.append(grid_chg_kwh)
        v2g_dis_kwh_list.append(v2g_dis_kwh)

        session_results.append(
            {
                "session_id": s["session_id"],
                "vehicle_id": s["vehicle_id"],
                "arrival_step": s["arrival_step"],
                "departure_step": s["departure_step"],
                "battery_capacity_kwh": cap,
                "arrival_soc": arrival_soc,
                "target_soc": target_soc,
                "departure_soc": dep_soc,
                "min_observed_soc": min_socs[idx],
                "max_observed_soc": max_socs[idx],
                "target_reachable": single_vehicle_reachable[idx],
                "target_met": target_met,
                "unserved_energy_kwh": unserved_kwh,
                "unserved_grid_energy_kwh": unserved_grid_kwh,
                "grid_charge_kwh": grid_chg_kwh,
                "v2g_discharge_kwh": v2g_dis_kwh,
                "delta_soc_kwh": delta_soc_kwh,
                "expected_delta_soc_kwh": expected_delta_soc_kwh,
                "energy_balance_error_kwh": err_kwh,
                "energy_reconciled": reconciled,
                "energy_cost_eur": energy_cost,
                "v2g_revenue_eur": v2g_rev,
                "net_cost_eur": energy_cost - v2g_rev,
                "v2g_floor_respected": session_v2g_floor_ok[idx],
                "charging_schedule_periods": _encode_ocpp_schedule_periods(
                    session_net_power_series[idx],
                    s["arrival_step"],
                    timestep_hours,
                ),
            }
        )

    total_delta_soc_kwh = math.fsum(delta_soc_kwh_list)
    total_expected_delta_soc_kwh = math.fsum(expected_delta_soc_kwh_list)
    total_grid_charge_kwh = math.fsum(grid_chg_kwh_list)
    total_v2g_discharge_kwh = math.fsum(v2g_dis_kwh_list)
    fleet_err_kwh = abs(total_delta_soc_kwh - total_expected_delta_soc_kwh)
    fleet_scale_kwh = max(
        abs(total_delta_soc_kwh),
        abs(total_expected_delta_soc_kwh),
        total_grid_charge_kwh,
        total_v2g_discharge_kwh,
        1.0,
    )
    fleet_reconciled = all_sessions_reconciled and _is_close_scaled(
        total_delta_soc_kwh, total_expected_delta_soc_kwh, fleet_scale_kwh
    )

    peak_fleet_load_kw = max((max(0.0, p) for p in p_fleet_net_kw), default=0.0)
    peak_v2g_discharge_kw = max(p_fleet_discharge_kw, default=0.0)
    peak_total_site_load_kw = max(p_total_site_kw, default=0.0)

    max_excess_kw = 0.0
    site_cap_respected = True
    for t in range(horizon_steps):
        excess = p_total_site_kw[t] - p_site_max_kw[t]
        if excess > max_excess_kw:
            max_excess_kw = excess
        if excess > _scaled_abs_tol(max(1.0, p_site_max_kw[t], p_total_site_kw[t])):
            site_cap_respected = False

    total_energy_cost_eur = math.fsum(step_charge_cost_terms)
    v2g_revenue_eur = math.fsum(step_v2g_rev_terms)
    net_charging_cost_eur = total_energy_cost_eur - v2g_revenue_eur

    depot_schedule_periods = _encode_ocpp_schedule_periods(
        p_fleet_net_kw, 0, timestep_hours
    )
    ocpp_charging_profile: dict[str, Any] = {
        "profile_purpose": "ChargingStationMaxProfile",
        "stack_level": 0,
        "charging_rate_unit": "kW",
        "timestep_seconds": int(round(timestep_hours * 3600.0)),
        "charging_schedule_periods": depot_schedule_periods,
    }

    departure_fulfillment_rate = (
        fully_charged_sessions / n_sessions if n_sessions > 0 else 1.0
    )

    return {
        "strategy": strategy,
        "v2g_enabled": v2g_enabled,
        "horizon_steps": horizon_steps,
        "timestep_hours": timestep_hours,
        "total_sessions": n_sessions,
        "fully_charged_sessions": fully_charged_sessions,
        "departure_fulfillment_rate": departure_fulfillment_rate,
        "total_unserved_kwh": math.fsum(unserved_kwh_list),
        "total_unserved_grid_kwh": math.fsum(unserved_grid_kwh_list),
        "total_grid_charge_kwh": total_grid_charge_kwh,
        "total_v2g_discharge_kwh": total_v2g_discharge_kwh,
        "total_net_grid_energy_kwh": total_grid_charge_kwh - total_v2g_discharge_kwh,
        "total_delta_soc_kwh": total_delta_soc_kwh,
        "total_expected_delta_soc_kwh": total_expected_delta_soc_kwh,
        "fleet_energy_balance_error_kwh": fleet_err_kwh,
        "energy_reconciled": fleet_reconciled,
        "peak_fleet_load_kw": peak_fleet_load_kw,
        "peak_v2g_discharge_kw": peak_v2g_discharge_kw,
        "peak_total_site_load_kw": peak_total_site_load_kw,
        "max_site_cap_excess_kw": max_excess_kw,
        "site_cap_respected": site_cap_respected,
        "v2g_floor_respected": all(session_v2g_floor_ok),
        "total_energy_cost_eur": total_energy_cost_eur,
        "v2g_revenue_eur": v2g_revenue_eur,
        "net_charging_cost_eur": net_charging_cost_eur,
        "p_fleet_charge_kw": p_fleet_charge_kw,
        "p_fleet_discharge_kw": p_fleet_discharge_kw,
        "p_fleet_net_kw": p_fleet_net_kw,
        "p_total_site_kw": p_total_site_kw,
        "p_site_available_kw": p_site_available_kw,
        "charging_schedule_periods": depot_schedule_periods,
        "ocpp_charging_profile": ocpp_charging_profile,
        "session_results": session_results,
    }


# ---------------------------------------------------------------------------
# Public API 3: Baseline Comparison & Unified Study
# ---------------------------------------------------------------------------
def evaluate_ev_fleet_depot(params: dict[str, Any]) -> dict[str, Any]:
    """Compare a smart EV depot scheduling strategy against an uncontrolled baseline.

    Runs both ``"uncontrolled"`` (with V2G disabled) and the chosen smart strategy
    (``"edf"``, ``"llf"``, or ``"price_v2g"``) on the same depot inputs and returns
    full results alongside peak-load, cost, unserved-energy, and fulfillment deltas.

    Args:
        params: Same depot payload accepted by :func:`simulate_ev_fleet_depot`, with
            ``strategy`` defaulting to ``"price_v2g"`` and restricted to
            ``{"edf", "llf", "price_v2g"}``.

    Returns:
        Dict containing ``baseline``, ``smart``, ``comparison`` deltas, and top-level
        headline KPI deltas (``peak_reduction_kw``, ``peak_reduction_pct``,
        ``cost_savings_eur``, ``cost_savings_pct``, ``unserved_energy_reduction_kwh``,
        ``fulfillment_gain_pct``).
    """
    cfg = _require_mapping(params, "params")
    smart_strategy_raw = cfg.get("strategy", "price_v2g")
    if (
        not isinstance(smart_strategy_raw, str)
        or smart_strategy_raw not in _VALID_SMART_STRATEGIES
    ):
        raise ValueError(
            f"'strategy' for evaluate_ev_fleet_depot must be one of "
            f"{sorted(_VALID_SMART_STRATEGIES)}, got {smart_strategy_raw!r}"
        )
    smart_strategy: str = smart_strategy_raw

    baseline_params = dict(cfg)
    baseline_params["strategy"] = "uncontrolled"
    baseline_params["v2g_enabled"] = False

    smart_params = dict(cfg)
    smart_params["strategy"] = smart_strategy

    baseline = simulate_ev_fleet_depot(baseline_params)
    smart = simulate_ev_fleet_depot(smart_params)

    base_peak_site: float = baseline["peak_total_site_load_kw"]
    smart_peak_site: float = smart["peak_total_site_load_kw"]
    peak_reduction_kw = base_peak_site - smart_peak_site
    peak_reduction_pct = (
        (peak_reduction_kw / base_peak_site) * 100.0 if base_peak_site > 1e-12 else 0.0
    )

    base_peak_fleet: float = baseline["peak_fleet_load_kw"]
    smart_peak_fleet: float = smart["peak_fleet_load_kw"]
    peak_fleet_reduction_kw = base_peak_fleet - smart_peak_fleet
    peak_fleet_reduction_pct = (
        (peak_fleet_reduction_kw / base_peak_fleet) * 100.0
        if base_peak_fleet > 1e-12
        else 0.0
    )

    base_cost: float = baseline["net_charging_cost_eur"]
    smart_cost: float = smart["net_charging_cost_eur"]
    cost_savings_eur = base_cost - smart_cost
    cost_savings_pct = (
        (cost_savings_eur / abs(base_cost)) * 100.0 if abs(base_cost) > 1e-12 else 0.0
    )

    unserved_energy_reduction_kwh = (
        baseline["total_unserved_kwh"] - smart["total_unserved_kwh"]
    )
    fulfillment_gain_pct = (
        smart["departure_fulfillment_rate"] - baseline["departure_fulfillment_rate"]
    ) * 100.0

    comparison: dict[str, Any] = {
        "peak_reduction_kw": peak_reduction_kw,
        "peak_reduction_pct": peak_reduction_pct,
        "peak_fleet_reduction_kw": peak_fleet_reduction_kw,
        "peak_fleet_reduction_pct": peak_fleet_reduction_pct,
        "cost_savings_eur": cost_savings_eur,
        "cost_savings_pct": cost_savings_pct,
        "unserved_energy_reduction_kwh": unserved_energy_reduction_kwh,
        "fulfillment_gain_pct": fulfillment_gain_pct,
        "baseline_site_cap_respected": baseline["site_cap_respected"],
        "smart_site_cap_respected": smart["site_cap_respected"],
        "both_energy_reconciled": (
            baseline["energy_reconciled"] and smart["energy_reconciled"]
        ),
    }

    return {
        "baseline_strategy": "uncontrolled",
        "smart_strategy": smart_strategy,
        "horizon_steps": baseline["horizon_steps"],
        "timestep_hours": baseline["timestep_hours"],
        "baseline": baseline,
        "smart": smart,
        "comparison": comparison,
        "peak_reduction_kw": peak_reduction_kw,
        "peak_reduction_pct": peak_reduction_pct,
        "cost_savings_eur": cost_savings_eur,
        "cost_savings_pct": cost_savings_pct,
        "unserved_energy_reduction_kwh": unserved_energy_reduction_kwh,
        "fulfillment_gain_pct": fulfillment_gain_pct,
        "energy_reconciled": comparison["both_energy_reconciled"],
        "site_cap_respected": (
            baseline["site_cap_respected"] and smart["site_cap_respected"]
        ),
    }
