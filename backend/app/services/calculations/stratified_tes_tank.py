"""
EN 12977-3 / ISO 9488 Multi-Node Stratified Thermal Energy Storage (TES) Tank Engine.

Provides pure, stdlib-only calculation functions for:
1. 1D multi-node stratified cylindrical water tank simulation
   (`simulate_stratified_tes_tank`): equal-volume horizontal layers from top
   (node 0, hottest) to bottom (node N-1, coldest), with exact enthalpy-conserving
   advection charging/discharging, Strang-split analytical ambient jacket losses
   and unconditionally stable implicit tridiagonal inter-node conduction, and
   exact enthalpy-conserving convective buoyancy mixing (Pool-Adjacent-Violators).
2. Heat-pump return-temperature Lorentz COP coupling and EN 806 / ISSO 55.1
   Legionella pasteurization cycle evaluation (`evaluate_stratified_tes_hp_system`),
   directly benchmarked against an identical 1-node fully-mixed baseline tank.

All functions are side-effect free: no DB access, no I/O, no third-party imports.
Inputs and outputs are plain Python dicts (`dict[str, Any]`).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physical & engineering defaults
# ---------------------------------------------------------------------------
_KELVIN_OFFSET = 273.15
_SECONDS_PER_HOUR = 3600.0
_EPS = 1e-12

_DEFAULT_NUM_NODES = 6
_DEFAULT_VOLUME_L = 500.0
_DEFAULT_HEIGHT_TO_DIAMETER_RATIO = 2.5
_DEFAULT_RHO_KG_M3 = 988.0  # Water density at ~50 C [kg/m^3]
_DEFAULT_CP_KJ_KG_K = 4.184  # Specific heat capacity of water [kJ/(kg*K)]
_DEFAULT_LAMBDA_EFF_W_M_K = 0.64  # Effective vertical thermal conductivity [W/(m*K)]
_DEFAULT_U_LOSS_W_M2_K = 0.45  # Insulated tank jacket U-value [W/(m^2*K)]
_DEFAULT_AMBIENT_TEMP_C = 20.0
_DEFAULT_T_MIN_C = 10.0
_DEFAULT_T_MAX_C = 85.0
_DEFAULT_INITIAL_TEMP_C = 45.0
_DEFAULT_DT_HOURS = 1.0

# Heat-pump & Legionella pasteurization defaults (EN 806 / ISSO 55.1)
_DEFAULT_ETA_LORENTZ = 0.48
_DEFAULT_T_SOURCE_C = 7.0
_DEFAULT_P_HP_ELEC_MAX_KW = 5.0
_DEFAULT_T_CHARGE_TARGET_C = 55.0
_DEFAULT_T_CHARGE_TRIGGER_C = 48.0
_DEFAULT_COP_MIN = 1.0
_DEFAULT_COP_MAX = 8.0
_DEFAULT_P_AUX_MAX_KW = 6.0
_DEFAULT_ETA_AUX = 0.98
_DEFAULT_PASTEURIZATION_INTERVAL_HOURS = 168.0
_DEFAULT_PASTEURIZATION_TEMP_C = 60.0
_DEFAULT_PASTEURIZATION_HOLD_HOURS = 1.0
_MIN_LEGIONELLA_TEMP_C = 60.0


# ---------------------------------------------------------------------------
# Strict boundary validation & numerical helpers
# ---------------------------------------------------------------------------
def _isclose_scaled(a: float, b: float, scale: float | None = None) -> bool:
    """Magnitude-scaled floating-point closeness check."""
    ref = max(abs(a), abs(b)) if scale is None else abs(scale)
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=max(1e-12, 1e-9 * ref))


def _require_mapping(params: Any, name: str = "params") -> dict[str, Any]:
    if not isinstance(params, dict):
        raise ValueError(f"{name} must be a dict, got {type(params).__name__}")
    return params


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number (not bool), got {type(value).__name__}"
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and fval <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {fval}")
        if not strict_min and fval < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {fval}")
    if max_value is not None:
        if strict_max and fval >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {fval}")
        if not strict_max and fval > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {fval}")
    return fval


def _validate_positive_int(value: Any, name: str, *, min_value: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"{name} must be an int (not bool), got {type(value).__name__}"
        )
    if value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    return value


def _validate_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _is_sequence_value(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(
        value, (str, bytes, bytearray)
    )


def _validate_float_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> list[float]:
    if not _is_sequence_value(value):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    result: list[float] = []
    for idx, item in enumerate(value):
        result.append(
            _validate_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
                strict_min=strict_min,
                strict_max=strict_max,
            )
        )
    if len(result) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(result) != expected_len:
        raise ValueError(
            f"{name} length ({len(result)}) does not match expected length ({expected_len})"
        )
    return result


def _validate_scalar_or_series(
    value: Any,
    name: str,
    num_steps: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> list[float]:
    if _is_sequence_value(value):
        return _validate_float_series(
            value,
            name,
            expected_len=num_steps,
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            strict_max=strict_max,
        )
    scalar = _validate_finite_float(
        value,
        name,
        min_value=min_value,
        max_value=max_value,
        strict_min=strict_min,
        strict_max=strict_max,
    )
    return [scalar] * num_steps


# ---------------------------------------------------------------------------
# Tank geometry & core thermodynamic operators
# ---------------------------------------------------------------------------
def _resolve_tank_config(
    params: dict[str, Any],
    num_steps: int,
) -> dict[str, Any]:
    """Validate and resolve shared tank geometry, material, and temperature config."""
    num_nodes = _validate_positive_int(
        params.get("num_nodes", _DEFAULT_NUM_NODES),
        "num_nodes",
        min_value=1,
    )

    has_m3 = "volume_m3" in params and params["volume_m3"] is not None
    has_l = "volume_l" in params and params["volume_l"] is not None
    if has_m3 and has_l:
        vol_m3 = _validate_finite_float(
            params["volume_m3"], "volume_m3", min_value=0.0, strict_min=True
        )
        vol_l = _validate_finite_float(
            params["volume_l"], "volume_l", min_value=0.0, strict_min=True
        )
        if not _isclose_scaled(vol_m3, vol_l / 1000.0, scale=vol_m3):
            raise ValueError(
                f"volume_m3 ({vol_m3}) and volume_l ({vol_l}) are inconsistent"
            )
        volume_m3 = vol_m3
    elif has_m3:
        volume_m3 = _validate_finite_float(
            params["volume_m3"], "volume_m3", min_value=0.0, strict_min=True
        )
    elif has_l:
        volume_l = _validate_finite_float(
            params["volume_l"], "volume_l", min_value=0.0, strict_min=True
        )
        volume_m3 = volume_l / 1000.0
    else:
        volume_m3 = _DEFAULT_VOLUME_L / 1000.0

    has_height = "height_m" in params and params["height_m"] is not None
    has_hdr = (
        "height_to_diameter_ratio" in params
        and params["height_to_diameter_ratio"] is not None
    )
    if has_height and has_hdr:
        height_m = _validate_finite_float(
            params["height_m"], "height_m", min_value=0.0, strict_min=True
        )
        hdr = _validate_finite_float(
            params["height_to_diameter_ratio"],
            "height_to_diameter_ratio",
            min_value=0.0,
            strict_min=True,
        )
        cross_area_m2 = volume_m3 / height_m
        diameter_m = math.sqrt(4.0 * cross_area_m2 / math.pi)
        if not _isclose_scaled(height_m / diameter_m, hdr, scale=hdr):
            raise ValueError(
                "height_m and height_to_diameter_ratio are inconsistent for the given volume"
            )
    elif has_height:
        height_m = _validate_finite_float(
            params["height_m"], "height_m", min_value=0.0, strict_min=True
        )
        cross_area_m2 = volume_m3 / height_m
        diameter_m = math.sqrt(4.0 * cross_area_m2 / math.pi)
    else:
        hdr = _validate_finite_float(
            params.get("height_to_diameter_ratio", _DEFAULT_HEIGHT_TO_DIAMETER_RATIO),
            "height_to_diameter_ratio",
            min_value=0.0,
            strict_min=True,
        )
        diameter_m = ((4.0 * volume_m3) / (math.pi * hdr)) ** (1.0 / 3.0)
        height_m = hdr * diameter_m
        cross_area_m2 = 0.25 * math.pi * diameter_m * diameter_m

    rho_kg_m3 = _validate_finite_float(
        params.get("rho_kg_m3", _DEFAULT_RHO_KG_M3),
        "rho_kg_m3",
        min_value=0.0,
        strict_min=True,
    )
    cp_kj_kg_k = _validate_finite_float(
        params.get("cp_kj_kg_k", _DEFAULT_CP_KJ_KG_K),
        "cp_kj_kg_k",
        min_value=0.0,
        strict_min=True,
    )
    lambda_eff_w_m_k = _validate_finite_float(
        params.get("lambda_eff_w_m_k", _DEFAULT_LAMBDA_EFF_W_M_K),
        "lambda_eff_w_m_k",
        min_value=0.0,
    )
    u_loss_w_m2_k = _validate_finite_float(
        params.get("u_loss_w_m2_k", _DEFAULT_U_LOSS_W_M2_K),
        "u_loss_w_m2_k",
        min_value=0.0,
    )
    dt_hours = _validate_finite_float(
        params.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )

    t_min_c = _validate_finite_float(
        params.get("t_min_c", _DEFAULT_T_MIN_C),
        "t_min_c",
        min_value=-_KELVIN_OFFSET,
        strict_min=True,
    )
    t_max_c = _validate_finite_float(
        params.get("t_max_c", _DEFAULT_T_MAX_C),
        "t_max_c",
        min_value=-_KELVIN_OFFSET,
        strict_min=True,
    )
    if t_max_c <= t_min_c:
        raise ValueError(f"t_max_c ({t_max_c}) must be strictly > t_min_c ({t_min_c})")

    t_ref_raw = params.get("t_ref_c", t_min_c)
    t_ref_c = _validate_finite_float(
        t_min_c if t_ref_raw is None else t_ref_raw,
        "t_ref_c",
        min_value=-_KELVIN_OFFSET,
        strict_min=True,
    )

    ambient_series = _validate_scalar_or_series(
        params.get("ambient_temp_c", _DEFAULT_AMBIENT_TEMP_C),
        "ambient_temp_c",
        num_steps,
        min_value=-_KELVIN_OFFSET,
        strict_min=True,
    )

    t_dead_raw = params.get("t_dead_c")
    if t_dead_raw is None:
        t_dead_c = math.fsum(ambient_series) / len(ambient_series)
    else:
        t_dead_c = _validate_finite_float(
            t_dead_raw,
            "t_dead_c",
            min_value=-_KELVIN_OFFSET,
            strict_min=True,
        )

    has_init_scalar = (
        "initial_temp_c" in params and params["initial_temp_c"] is not None
    )
    has_init_nodes = (
        "initial_node_temps_c" in params and params["initial_node_temps_c"] is not None
    )
    if has_init_scalar and has_init_nodes:
        raise ValueError(
            "Provide either initial_temp_c or initial_node_temps_c, not both"
        )
    if has_init_nodes:
        initial_node_temps_c = _validate_float_series(
            params["initial_node_temps_c"],
            "initial_node_temps_c",
            expected_len=num_nodes,
            min_value=-_KELVIN_OFFSET,
            strict_min=True,
        )
    elif has_init_scalar:
        init_val = params["initial_temp_c"]
        if _is_sequence_value(init_val):
            initial_node_temps_c = _validate_float_series(
                init_val,
                "initial_temp_c",
                expected_len=num_nodes,
                min_value=-_KELVIN_OFFSET,
                strict_min=True,
            )
        else:
            t0 = _validate_finite_float(
                init_val,
                "initial_temp_c",
                min_value=-_KELVIN_OFFSET,
                strict_min=True,
            )
            initial_node_temps_c = [t0] * num_nodes
    else:
        default_init = min(max(_DEFAULT_INITIAL_TEMP_C, t_min_c), t_max_c)
        initial_node_temps_c = [default_init] * num_nodes

    dz_m = height_m / num_nodes
    wall_area_per_node_m2 = math.pi * diameter_m * dz_m
    if num_nodes == 1:
        node_areas_m2 = [wall_area_per_node_m2 + 2.0 * cross_area_m2]
    else:
        node_areas_m2 = [wall_area_per_node_m2] * num_nodes
        node_areas_m2[0] += cross_area_m2
        node_areas_m2[-1] += cross_area_m2

    total_surface_area_m2 = math.fsum(node_areas_m2)
    node_mass_kg = (rho_kg_m3 * volume_m3) / num_nodes
    node_c_j_k = node_mass_kg * cp_kj_kg_k * 1000.0
    node_c_kwh_k = (node_mass_kg * cp_kj_kg_k) / _SECONDS_PER_HOUR

    g_cond_w_k = (lambda_eff_w_m_k * cross_area_m2) / dz_m if num_nodes > 1 else 0.0
    node_ua_w_k = [u_loss_w_m2_k * area for area in node_areas_m2]

    return {
        "num_nodes": num_nodes,
        "volume_m3": volume_m3,
        "height_m": height_m,
        "diameter_m": diameter_m,
        "cross_area_m2": cross_area_m2,
        "dz_m": dz_m,
        "node_areas_m2": node_areas_m2,
        "total_surface_area_m2": total_surface_area_m2,
        "node_mass_kg": node_mass_kg,
        "node_c_j_k": node_c_j_k,
        "node_c_kwh_k": node_c_kwh_k,
        "g_cond_w_k": g_cond_w_k,
        "node_ua_w_k": node_ua_w_k,
        "dt_hours": dt_hours,
        "t_min_c": t_min_c,
        "t_max_c": t_max_c,
        "t_ref_c": t_ref_c,
        "t_dead_c": t_dead_c,
        "ambient_series": ambient_series,
        "initial_node_temps_c": initial_node_temps_c,
    }


def _apply_buoyancy_mixing(temps: list[float]) -> list[float]:
    """Enforce T[0] >= T[1] >= ... >= T[N-1] via exact enthalpy-conserving PAVA.

    Pool-Adjacent-Violators (isotonic regression for non-increasing order)
    merges thermally inverted layers to their exact equal-mass mean temperature,
    conserving ``math.fsum(temps)`` to machine precision (< 1e-12).
    """
    n = len(temps)
    if n <= 1:
        return list(temps)

    # Stack of (start_idx, end_idx, block_mean)
    blocks: list[tuple[int, int, float]] = []
    for idx in range(n):
        start = idx
        end = idx + 1
        mean = temps[idx]
        while blocks and blocks[-1][2] < mean:
            prev_start, _, _ = blocks.pop()
            start = prev_start
            mean = math.fsum(temps[start:end]) / (end - start)
        blocks.append((start, end, mean))

    mixed: list[float] = [0.0] * n
    for start, end, mean in blocks:
        for i in range(start, end):
            mixed[i] = mean
    return mixed


def _compute_stored_energy_kwh(
    temps: list[float],
    node_c_kwh_k: float,
    t_ref_c: float,
) -> float:
    return node_c_kwh_k * math.fsum(t - t_ref_c for t in temps)


def _compute_exergy_kwh(
    temps: list[float],
    node_c_kwh_k: float,
    t_dead_c: float,
) -> float:
    """Compute thermodynamic exergy [kWh] relative to dead-state temperature."""
    t_dead_k = t_dead_c + _KELVIN_OFFSET
    terms: list[float] = []
    for t_c in temps:
        t_k = t_c + _KELVIN_OFFSET
        term = (t_c - t_dead_c) - t_dead_k * math.log(t_k / t_dead_k)
        terms.append(0.0 if term < 0.0 and abs(term) <= 1e-12 else max(0.0, term))
    return node_c_kwh_k * math.fsum(terms)


def _compute_mix_number(
    temps: list[float],
    t_low_ref: float,
    t_high_ref: float,
) -> float:
    """Compute Davidson/ISO 9488 MIX stratification index bounded in [0, 1].

    0.0 = perfectly stratified step thermocline between operational bounds.
    1.0 = fully mixed isothermal tank (or single-node tank).
    """
    n = len(temps)
    if n <= 1:
        return 1.0

    t_low = min(t_low_ref, temps[-1])
    t_high = max(t_high_ref, temps[0])
    span = t_high - t_low
    if span <= _EPS or (temps[0] - temps[-1]) <= _EPS:
        return 1.0

    t_mean = math.fsum(temps) / n
    frac = (t_mean - t_low) / span
    if frac <= _EPS or frac >= 1.0 - _EPS:
        return 1.0

    # Construct the ideal step-stratified profile with identical mean temperature
    # bounded within [t_low, t_high].
    hot_count = int(math.floor(frac * n))
    remainder = frac * n - hot_count
    ideal: list[float] = [t_low] * n
    for i in range(hot_count):
        ideal[i] = t_high
    if hot_count < n:
        ideal[hot_count] = t_low + remainder * span

    # Centered height weights y_i - y_bar proportional to ((n - 1) / 2 - i)
    half = 0.5 * (n - 1)
    m_actual = math.fsum((half - i) * (temps[i] - t_mean) for i in range(n))
    m_strat = math.fsum((half - i) * (ideal[i] - t_mean) for i in range(n))

    if m_strat <= _EPS:
        return 1.0

    mix = 1.0 - (m_actual / m_strat)
    return min(1.0, max(0.0, mix))


def _solve_tridiagonal_conduction(temps: list[float], r_fourier: float) -> list[float]:
    """Solve (I + r * L) T_new = T_old via O(N) Thomas algorithm (Neumann BCs).

    Unconditionally stable, strictly monotone (M-matrix), and exactly
    enthalpy-conserving: math.fsum(T_new) == math.fsum(T_old).
    """
    n = len(temps)
    if n <= 1 or r_fourier <= 0.0:
        return list(temps)

    # Sub-step only when r is large so temporal accuracy stays tight without
    # sacrificing unconditional stability.
    n_sub = min(64, max(1, int(math.ceil(r_fourier / 0.5))))
    r = r_fourier / n_sub
    curr = list(temps)

    for _ in range(n_sub):
        c_prime: list[float] = [0.0] * (n - 1)
        b_prime: list[float] = [0.0] * n

        d0 = 1.0 + r
        c_prime[0] = -r / d0
        b_prime[0] = curr[0] / d0

        for i in range(1, n):
            diag = (1.0 + r) if i == n - 1 else (1.0 + 2.0 * r)
            denom = diag + r * c_prime[i - 1]
            if i < n - 1:
                c_prime[i] = -r / denom
            b_prime[i] = (curr[i] + r * b_prime[i - 1]) / denom

        nxt: list[float] = [0.0] * n
        nxt[n - 1] = b_prime[n - 1]
        for i in range(n - 2, -1, -1):
            nxt[i] = b_prime[i] - c_prime[i] * nxt[i + 1]
        curr = nxt

    return curr


def _apply_conduction_and_ambient_loss(
    temps: list[float],
    ambient_temp_c: float,
    node_ua_w_k: list[float],
    g_cond_w_k: float,
    node_c_j_k: float,
    node_c_kwh_k: float,
    dt_hours: float,
) -> tuple[list[float], float]:
    """Strang-split exact exponential ambient loss + implicit inter-node conduction.

    For N == 1, reduces identically to the exact analytical exponential decay:
        T(t) = T_amb + (T_0 - T_amb) * exp(-U*A*dt / C).
    Returns (new_temps, ambient_loss_kwh).
    """
    n = len(temps)
    dt_s = dt_hours * _SECONDS_PER_HOUR

    if n == 1:
        decay = math.exp(-(node_ua_w_k[0] * dt_s) / node_c_j_k)
        t_new = ambient_temp_c + (temps[0] - ambient_temp_c) * decay
        loss_kwh = node_c_kwh_k * (temps[0] - t_new)
        return [t_new], loss_kwh

    half_dt_s = 0.5 * dt_s
    half_decays = [math.exp(-(ua * half_dt_s) / node_c_j_k) for ua in node_ua_w_k]

    # First half-step analytical ambient decay
    t_mid1 = [
        ambient_temp_c + (temps[i] - ambient_temp_c) * half_decays[i] for i in range(n)
    ]
    loss1_kwh = node_c_kwh_k * math.fsum(temps[i] - t_mid1[i] for i in range(n))

    # Full-step conservative implicit inter-node conduction
    r_fourier = (g_cond_w_k * dt_s) / node_c_j_k
    t_mid2 = _solve_tridiagonal_conduction(t_mid1, r_fourier)

    # Second half-step analytical ambient decay
    t_final = [
        ambient_temp_c + (t_mid2[i] - ambient_temp_c) * half_decays[i] for i in range(n)
    ]
    loss2_kwh = node_c_kwh_k * math.fsum(t_mid2[i] - t_final[i] for i in range(n))

    return t_final, loss1_kwh + loss2_kwh


def _shift_downward_advection(
    temps: list[float],
    t_inlet_top: float,
    alpha: float,
) -> list[float]:
    """Shift fluid downward by Courant fraction alpha in (0, 1] with top inlet."""
    n = len(temps)
    one_minus = 1.0 - alpha
    out = [0.0] * n
    out[0] = one_minus * temps[0] + alpha * t_inlet_top
    for i in range(1, n):
        out[i] = one_minus * temps[i] + alpha * temps[i - 1]
    return out


def _shift_upward_advection(
    temps: list[float],
    t_return_bottom: float,
    beta: float,
) -> list[float]:
    """Shift fluid upward by Courant fraction beta in (0, 1] with bottom return."""
    n = len(temps)
    one_minus = 1.0 - beta
    out = [0.0] * n
    for i in range(n - 1):
        out[i] = one_minus * temps[i] + beta * temps[i + 1]
    out[n - 1] = one_minus * temps[n - 1] + beta * t_return_bottom
    return out


def _charge_tank_advection(
    temps: list[float],
    q_req_kwh: float,
    t_charge_c: float,
    t_max_c: float,
    node_c_kwh_k: float,
) -> tuple[list[float], float, float]:
    """Charge tank by circulating bottom water through source to top at t_supply.

    Uses exact Courant-bounded plug-flow sub-steps (alpha <= 1) so every node
    remains strictly bounded and enthalpy change equals absorbed heat identically.
    Returns (new_temps, charged_kwh, rejected_kwh).
    """
    if q_req_kwh <= 0.0:
        return list(temps), 0.0, 0.0

    t_sup = min(t_charge_c, t_max_c)
    curr = list(temps)
    q_rem = q_req_kwh
    charged_parts: list[float] = []
    max_substeps = len(curr) + 1

    for _ in range(max_substeps):
        if q_rem <= _EPS:
            break
        delta_t = t_sup - curr[-1]
        if delta_t <= _EPS:
            break
        q_node = node_c_kwh_k * delta_t
        if q_rem >= q_node:
            curr = _shift_downward_advection(curr, t_sup, 1.0)
            charged_parts.append(q_node)
            q_rem -= q_node
        else:
            alpha = q_rem / q_node
            curr = _shift_downward_advection(curr, t_sup, alpha)
            charged_parts.append(q_rem)
            q_rem = 0.0
            break

    charged_kwh = math.fsum(charged_parts)
    rejected_kwh = max(0.0, q_req_kwh - charged_kwh)
    return curr, charged_kwh, rejected_kwh


def _charge_tank_direct(
    temps: list[float],
    q_req_kwh: float,
    t_max_c: float,
    node_c_kwh_k: float,
) -> tuple[list[float], float, float]:
    """Direct top-down heat injection into tank layers capped at t_max_c.

    Returns (new_temps, charged_kwh, rejected_kwh).
    """
    if q_req_kwh <= 0.0:
        return list(temps), 0.0, 0.0

    curr = list(temps)
    q_rem = q_req_kwh
    charged_parts: list[float] = []

    for i in range(len(curr)):
        if q_rem <= _EPS:
            break
        headroom_k = t_max_c - curr[i]
        if headroom_k <= 0.0:
            continue
        q_cap = node_c_kwh_k * headroom_k
        q_add = min(q_rem, q_cap)
        curr[i] += q_add / node_c_kwh_k
        charged_parts.append(q_add)
        q_rem -= q_add

    charged_kwh = math.fsum(charged_parts)
    rejected_kwh = max(0.0, q_req_kwh - charged_kwh)
    return curr, charged_kwh, rejected_kwh


def _charge_tank_bottom_up_direct(
    temps: list[float],
    q_req_kwh: float,
    t_target_c: float,
    node_c_kwh_k: float,
) -> tuple[list[float], float]:
    """Direct bottom-up immersion heating raising nodes up to t_target_c.

    Returns (new_temps, charged_kwh).
    """
    if q_req_kwh <= 0.0:
        return list(temps), 0.0

    curr = list(temps)
    q_rem = q_req_kwh
    charged_parts: list[float] = []

    for i in range(len(curr) - 1, -1, -1):
        if q_rem <= _EPS:
            break
        headroom_k = t_target_c - curr[i]
        if headroom_k <= 0.0:
            continue
        q_cap = node_c_kwh_k * headroom_k
        q_add = min(q_rem, q_cap)
        curr[i] += q_add / node_c_kwh_k
        charged_parts.append(q_add)
        q_rem -= q_add

    return curr, math.fsum(charged_parts)


def _discharge_tank_advection(
    temps: list[float],
    q_req_kwh: float,
    t_return_c: float,
    node_c_kwh_k: float,
) -> tuple[list[float], float, float]:
    """Extract hot water from top node 0 while cold return enters bottom node N-1.

    Uses exact Courant-bounded plug-flow sub-steps (beta <= 1) conserving
    enthalpy identically. Returns (new_temps, discharged_kwh, unserved_kwh).
    """
    if q_req_kwh <= 0.0:
        return list(temps), 0.0, 0.0

    curr = list(temps)
    q_rem = q_req_kwh
    discharged_parts: list[float] = []
    max_substeps = len(curr) + 1

    for _ in range(max_substeps):
        if q_rem <= _EPS:
            break
        delta_t = curr[0] - t_return_c
        if delta_t <= _EPS:
            break
        q_node = node_c_kwh_k * delta_t
        if q_rem >= q_node:
            curr = _shift_upward_advection(curr, t_return_c, 1.0)
            discharged_parts.append(q_node)
            q_rem -= q_node
        else:
            beta = q_rem / q_node
            curr = _shift_upward_advection(curr, t_return_c, beta)
            discharged_parts.append(q_rem)
            q_rem = 0.0
            break

    discharged_kwh = math.fsum(discharged_parts)
    unserved_kwh = max(0.0, q_req_kwh - discharged_kwh)
    return curr, discharged_kwh, unserved_kwh


def _compute_thermal_storage_efficiency(
    initial_energy_kwh: float,
    final_energy_kwh: float,
    total_charged_kwh: float,
    total_discharged_kwh: float,
    total_ambient_loss_kwh: float,
) -> float:
    """First-law thermal storage efficiency over the simulated horizon in [0, 1]."""
    delta_e = final_energy_kwh - initial_energy_kwh
    useful_out = total_discharged_kwh + max(0.0, delta_e)
    total_in = total_charged_kwh + max(0.0, -delta_e)
    if total_in <= _EPS:
        return 1.0 if total_ambient_loss_kwh <= _EPS else 0.0
    return min(1.0, max(0.0, useful_out / total_in))


def _lorentz_hp_cop(
    t_source_c: float,
    t_return_water_c: float,
    t_supply_water_c: float,
    eta_lorentz: float,
    cop_min: float,
    cop_max: float,
) -> float:
    """Compute Lorentz/Carnot heat-pump COP from log-mean sink temperature."""
    t_src_k = t_source_c + _KELVIN_OFFSET
    t_ret_k = t_return_water_c + _KELVIN_OFFSET
    t_sup_k = t_supply_water_c + _KELVIN_OFFSET

    if abs(t_sup_k - t_ret_k) > 1e-6:
        t_sink_lm_k = (t_sup_k - t_ret_k) / math.log(t_sup_k / t_ret_k)
    else:
        t_sink_lm_k = 0.5 * (t_sup_k + t_ret_k)

    delta_t_lift = t_sink_lm_k - t_src_k
    if delta_t_lift <= 1e-6:
        return cop_max

    raw_cop = eta_lorentz * (t_sink_lm_k / delta_t_lift)
    return min(cop_max, max(cop_min, raw_cop))


# ---------------------------------------------------------------------------
# Public API 1: Multi-Node Stratified TES Tank Simulation
# ---------------------------------------------------------------------------
def simulate_stratified_tes_tank(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate a 1D multi-node stratified cylindrical water TES tank.

    Args:
        params: Configuration dict containing:
            - num_nodes (int, default 6): Equal-volume horizontal layers (>= 1).
            - volume_l (float, default 500.0) or volume_m3 (float): Tank volume.
            - height_to_diameter_ratio (float, default 2.5) or height_m (float).
            - rho_kg_m3 (float, default 988.0): Water density [kg/m^3].
            - cp_kj_kg_k (float, default 4.184): Water specific heat [kJ/(kg*K)].
            - lambda_eff_w_m_k (float, default 0.64): Vertical conductivity [W/(m*K)].
            - u_loss_w_m2_k (float, default 0.45): Jacket U-value [W/(m^2*K)].
            - ambient_temp_c (float | Sequence[float], default 20.0): Ambient temp [C].
            - t_min_c (float, default 10.0): Cold return/reference floor [C].
            - t_max_c (float, default 85.0): Tank safety ceiling [C].
            - t_ref_c (float, optional): Energy reference temp [C] (default t_min_c).
            - t_dead_c (float, optional): Exergy dead-state temp [C] (default ambient).
            - initial_temp_c (float | Sequence[float], default 45.0) or
              initial_node_temps_c (Sequence[float]): Initial layer temperatures [C].
            - dt_hours (float, default 1.0): Timestep duration [hours].
            - q_charge_kw (Sequence[float], optional): Thermal charging power [kW].
            - q_discharge_kw (Sequence[float], optional): Thermal load power [kW].
            - num_steps (int, optional): Step count when both power series omitted.
            - t_charge_c (float | Sequence[float], optional): Charge supply temp [C].
              When omitted, charging uses direct top-down heat injection up to t_max_c.
            - t_return_c (float | Sequence[float], optional): Cold return temp [C]
              (default t_min_c).

    Returns:
        Dict with node temperature trajectories, stored energy, exergy, MIX index,
        heat totals, thermal storage efficiency, and exact First-Law reconciliation.
    """
    cfg_in = _require_mapping(params)

    has_charge = "q_charge_kw" in cfg_in and cfg_in["q_charge_kw"] is not None
    has_discharge = "q_discharge_kw" in cfg_in and cfg_in["q_discharge_kw"] is not None

    q_charge_kw: list[float]
    q_discharge_kw: list[float]

    if has_charge and has_discharge:
        q_charge_kw = _validate_float_series(
            cfg_in["q_charge_kw"], "q_charge_kw", min_value=0.0
        )
        q_discharge_kw = _validate_float_series(
            cfg_in["q_discharge_kw"],
            "q_discharge_kw",
            expected_len=len(q_charge_kw),
            min_value=0.0,
        )
        num_steps = len(q_charge_kw)
    elif has_charge:
        q_charge_kw = _validate_float_series(
            cfg_in["q_charge_kw"], "q_charge_kw", min_value=0.0
        )
        num_steps = len(q_charge_kw)
        q_discharge_kw = [0.0] * num_steps
    elif has_discharge:
        q_discharge_kw = _validate_float_series(
            cfg_in["q_discharge_kw"], "q_discharge_kw", min_value=0.0
        )
        num_steps = len(q_discharge_kw)
        q_charge_kw = [0.0] * num_steps
    elif "num_steps" in cfg_in and cfg_in["num_steps"] is not None:
        num_steps = _validate_positive_int(
            cfg_in["num_steps"], "num_steps", min_value=1
        )
        q_charge_kw = [0.0] * num_steps
        q_discharge_kw = [0.0] * num_steps
    else:
        raise ValueError(
            "Provide at least one of q_charge_kw, q_discharge_kw, or num_steps"
        )

    if "num_steps" in cfg_in and cfg_in["num_steps"] is not None:
        explicit_steps = _validate_positive_int(
            cfg_in["num_steps"], "num_steps", min_value=1
        )
        if explicit_steps != num_steps:
            raise ValueError(
                f"num_steps ({explicit_steps}) does not match power series length ({num_steps})"
            )

    tank = _resolve_tank_config(cfg_in, num_steps)
    dt_hours: float = tank["dt_hours"]
    t_min_c: float = tank["t_min_c"]
    t_max_c: float = tank["t_max_c"]
    t_ref_c: float = tank["t_ref_c"]
    t_dead_c: float = tank["t_dead_c"]
    node_c_j_k: float = tank["node_c_j_k"]
    node_c_kwh_k: float = tank["node_c_kwh_k"]
    g_cond_w_k: float = tank["g_cond_w_k"]
    node_ua_w_k: list[float] = tank["node_ua_w_k"]
    ambient_series: list[float] = tank["ambient_series"]

    t_return_series = _validate_scalar_or_series(
        cfg_in.get("t_return_c", t_min_c)
        if cfg_in.get("t_return_c") is not None
        else t_min_c,
        "t_return_c",
        num_steps,
        min_value=-_KELVIN_OFFSET,
        strict_min=True,
    )

    t_charge_series: list[float] | None
    if "t_charge_c" in cfg_in and cfg_in["t_charge_c"] is not None:
        t_charge_series = _validate_scalar_or_series(
            cfg_in["t_charge_c"],
            "t_charge_c",
            num_steps,
            min_value=-_KELVIN_OFFSET,
            strict_min=True,
        )
    else:
        t_charge_series = None

    temps: list[float] = list(tank["initial_node_temps_c"])
    initial_stored_energy_kwh = _compute_stored_energy_kwh(temps, node_c_kwh_k, t_ref_c)
    initial_exergy_kwh = _compute_exergy_kwh(temps, node_c_kwh_k, t_dead_c)

    # Track operating thermal span for consistent Davidson MIX reference bounds.
    t_low_ref = min(temps)
    t_high_ref = max(temps)
    if any(q > 0.0 for q in q_discharge_kw):
        t_low_ref = min(t_low_ref, min(t_return_series))
    if t_charge_series is not None and any(q > 0.0 for q in q_charge_kw):
        t_high_ref = max(t_high_ref, min(t_max_c, max(t_charge_series)))

    # Normalize any initial buoyancy inversion before advection (conserves enthalpy).
    temps = _apply_buoyancy_mixing(temps)

    top_temp_c_series: list[float] = []
    bottom_temp_c_series: list[float] = []
    mean_temp_c_series: list[float] = []
    stored_energy_kwh_series: list[float] = []
    exergy_kwh_series: list[float] = []
    stratification_delta_t_c_series: list[float] = []
    mix_number_series: list[float] = []

    charged_steps: list[float] = []
    discharged_steps: list[float] = []
    loss_steps: list[float] = []
    rejected_steps: list[float] = []
    unserved_steps: list[float] = []

    n = len(temps)
    for t in range(num_steps):
        q_chg_req = q_charge_kw[t] * dt_hours
        q_dis_req = q_discharge_kw[t] * dt_hours

        # 1. Charging at top port
        if q_chg_req > 0.0:
            if t_charge_series is not None:
                temps, q_chg, q_rej = _charge_tank_advection(
                    temps, q_chg_req, t_charge_series[t], t_max_c, node_c_kwh_k
                )
            else:
                temps, q_chg, q_rej = _charge_tank_direct(
                    temps, q_chg_req, t_max_c, node_c_kwh_k
                )
        else:
            q_chg = 0.0
            q_rej = 0.0

        # 2. Discharging from top port / cold return at bottom port
        if q_dis_req > 0.0:
            temps, q_dis, q_uns = _discharge_tank_advection(
                temps, q_dis_req, t_return_series[t], node_c_kwh_k
            )
        else:
            q_dis = 0.0
            q_uns = 0.0

        # 3. Ambient jacket losses & implicit inter-node conduction
        temps, q_loss = _apply_conduction_and_ambient_loss(
            temps,
            ambient_series[t],
            node_ua_w_k,
            g_cond_w_k,
            node_c_j_k,
            node_c_kwh_k,
            dt_hours,
        )

        # 4. Exact enthalpy-conserving convective buoyancy mixing
        temps = _apply_buoyancy_mixing(temps)

        t_low_ref = min(t_low_ref, temps[-1])
        t_high_ref = max(t_high_ref, temps[0])

        charged_steps.append(q_chg)
        discharged_steps.append(q_dis)
        loss_steps.append(q_loss)
        rejected_steps.append(q_rej)
        unserved_steps.append(q_uns)

        top_t = temps[0]
        bot_t = temps[-1]
        mean_t = math.fsum(temps) / n
        e_now = _compute_stored_energy_kwh(temps, node_c_kwh_k, t_ref_c)
        b_now = _compute_exergy_kwh(temps, node_c_kwh_k, t_dead_c)
        dt_strat = top_t - bot_t
        mix_now = _compute_mix_number(temps, t_low_ref, t_high_ref)

        top_temp_c_series.append(top_t)
        bottom_temp_c_series.append(bot_t)
        mean_temp_c_series.append(mean_t)
        stored_energy_kwh_series.append(e_now)
        exergy_kwh_series.append(b_now)
        stratification_delta_t_c_series.append(dt_strat)
        mix_number_series.append(mix_now)

    total_charged_kwh = math.fsum(charged_steps)
    total_discharged_kwh = math.fsum(discharged_steps)
    total_ambient_loss_kwh = math.fsum(loss_steps)
    total_rejected_charge_kwh = math.fsum(rejected_steps)
    total_unserved_heat_kwh = math.fsum(unserved_steps)

    final_stored_energy_kwh = stored_energy_kwh_series[-1]
    final_exergy_kwh = exergy_kwh_series[-1]
    mean_exergy_kwh = math.fsum(exergy_kwh_series) / num_steps
    final_strat_dt = stratification_delta_t_c_series[-1]
    mean_strat_dt = math.fsum(stratification_delta_t_c_series) / num_steps
    max_strat_dt = max(stratification_delta_t_c_series)
    final_mix = mix_number_series[-1]
    mean_mix = math.fsum(mix_number_series) / num_steps

    thermal_storage_efficiency = _compute_thermal_storage_efficiency(
        initial_stored_energy_kwh,
        final_stored_energy_kwh,
        total_charged_kwh,
        total_discharged_kwh,
        total_ambient_loss_kwh,
    )

    delta_e = final_stored_energy_kwh - initial_stored_energy_kwh
    expected_delta_e = total_charged_kwh - total_discharged_kwh - total_ambient_loss_kwh
    energy_balance_error_kwh = abs(delta_e - expected_delta_e)
    energy_scale = max(
        abs(initial_stored_energy_kwh),
        abs(final_stored_energy_kwh),
        total_charged_kwh,
        total_discharged_kwh,
        abs(total_ambient_loss_kwh),
        1.0,
    )
    energy_reconciled = _isclose_scaled(delta_e, expected_delta_e, scale=energy_scale)

    return {
        "num_nodes": tank["num_nodes"],
        "num_steps": num_steps,
        "dt_hours": dt_hours,
        "volume_m3": tank["volume_m3"],
        "height_m": tank["height_m"],
        "diameter_m": tank["diameter_m"],
        "node_mass_kg": tank["node_mass_kg"],
        "node_heat_capacity_kwh_k": node_c_kwh_k,
        "total_surface_area_m2": tank["total_surface_area_m2"],
        "final_node_temps_c": temps,
        "top_temp_c_series": top_temp_c_series,
        "bottom_temp_c_series": bottom_temp_c_series,
        "mean_temp_c_series": mean_temp_c_series,
        "stored_energy_kwh_series": stored_energy_kwh_series,
        "exergy_kwh_series": exergy_kwh_series,
        "stratification_delta_t_c_series": stratification_delta_t_c_series,
        "mix_number_series": mix_number_series,
        "initial_stored_energy_kwh": initial_stored_energy_kwh,
        "stored_energy_kwh": final_stored_energy_kwh,
        "initial_exergy_kwh": initial_exergy_kwh,
        "exergy_kwh": final_exergy_kwh,
        "mean_exergy_kwh": mean_exergy_kwh,
        "stratification_delta_t_c": final_strat_dt,
        "mean_stratification_delta_t_c": mean_strat_dt,
        "max_stratification_delta_t_c": max_strat_dt,
        "mix_number": final_mix,
        "mean_mix_number": mean_mix,
        "total_charged_kwh": total_charged_kwh,
        "total_discharged_kwh": total_discharged_kwh,
        "total_ambient_loss_kwh": total_ambient_loss_kwh,
        "total_rejected_charge_kwh": total_rejected_charge_kwh,
        "total_unserved_heat_kwh": total_unserved_heat_kwh,
        "thermal_storage_efficiency": thermal_storage_efficiency,
        "energy_balance_error_kwh": energy_balance_error_kwh,
        "energy_reconciled": energy_reconciled,
    }


# ---------------------------------------------------------------------------
# Internal runner for HP-coupled TES + EN 806 / ISSO 55.1 Legionella engine
# ---------------------------------------------------------------------------
def _charge_hp_lorentz_step(
    temps: list[float],
    t_supply_c: float,
    t_source_c: float,
    e_elec_budget_kwh: float,
    node_c_kwh_k: float,
    eta_lorentz: float,
    cop_min: float,
    cop_max: float,
    *,
    stop_node_idx: int,
    stop_temp_c: float,
) -> tuple[list[float], float, float]:
    """Charge tank via Lorentz/Carnot HP drawing from bottom node N-1.

    Evaluates COP per advection substep against the live bottom-node return
    temperature so stratified tanks capture cooler condenser return water.
    Returns (new_temps, heat_added_kwh, elec_used_kwh).
    """
    if e_elec_budget_kwh <= _EPS:
        return list(temps), 0.0, 0.0

    curr = list(temps)
    elec_rem = e_elec_budget_kwh
    heat_parts: list[float] = []
    elec_parts: list[float] = []
    max_substeps = len(curr) + 1

    for _ in range(max_substeps):
        if elec_rem <= _EPS:
            break
        if curr[stop_node_idx] >= stop_temp_c - 1e-9 and curr[0] >= stop_temp_c - 1e-9:
            break

        t_bot = curr[-1]
        delta_t = t_supply_c - t_bot
        if delta_t <= _EPS:
            break

        cop = _lorentz_hp_cop(
            t_source_c, t_bot, t_supply_c, eta_lorentz, cop_min, cop_max
        )
        q_max_budget = elec_rem * cop
        q_node = node_c_kwh_k * delta_t

        # If a single full shift would overshoot the stop node target, check
        # exact fraction needed when stop_node_idx == 0 and N == 1.
        if len(curr) == 1:
            q_need = node_c_kwh_k * max(0.0, stop_temp_c - curr[0])
            q_take = min(q_max_budget, q_need, q_node)
            if q_take <= _EPS:
                break
            alpha = q_take / q_node
            curr = _shift_downward_advection(curr, t_supply_c, alpha)
            e_used = q_take / cop
            heat_parts.append(q_take)
            elec_parts.append(e_used)
            elec_rem = max(0.0, elec_rem - e_used)
            break

        if q_max_budget >= q_node:
            curr = _shift_downward_advection(curr, t_supply_c, 1.0)
            e_used = q_node / cop
            heat_parts.append(q_node)
            elec_parts.append(e_used)
            elec_rem = max(0.0, elec_rem - e_used)
        else:
            alpha = q_max_budget / q_node
            curr = _shift_downward_advection(curr, t_supply_c, alpha)
            heat_parts.append(q_max_budget)
            elec_parts.append(elec_rem)
            elec_rem = 0.0
            break

    return curr, math.fsum(heat_parts), math.fsum(elec_parts)


def _solve_top_pasteurization_aux_heat(
    temps: list[float],
    q_aux_budget_kwh: float,
    pasteurization_temp_c: float,
    top_aux_cap_c: float,
    ambient_temp_c: float,
    node_ua_w_k: list[float],
    g_cond_w_k: float,
    node_c_j_k: float,
    node_c_kwh_k: float,
    dt_hours: float,
) -> tuple[list[float], float]:
    """Compute minimal top-down aux heat so post-loss/conduction T[0] >= target.

    Accounts for BOTH node-0 ambient jacket loss (including top end-cap area)
    and vertical inter-node conduction attenuation into lower nodes. If heating
    node 0 up to ``top_aux_cap_c`` is insufficient due to high Fourier number
    conduction at large N, ``_charge_tank_direct`` naturally spills heat into
    node 1 (and below if needed) up to ``top_aux_cap_c <= t_max_c``.
    """
    if q_aux_budget_kwh <= _EPS:
        return list(temps), 0.0

    # Target a small post-step safety cushion (0.05 C) above pasteurization_temp_c
    # without exceeding what top_aux_cap_c can sustain.
    target_post_c = pasteurization_temp_c + 0.05

    def _post_top_temp(q_kwh: float) -> float:
        t_heated, _, _ = _charge_tank_direct(temps, q_kwh, top_aux_cap_c, node_c_kwh_k)
        t_pre = _apply_buoyancy_mixing(t_heated)
        t_post, _ = _apply_conduction_and_ambient_loss(
            t_pre,
            ambient_temp_c,
            node_ua_w_k,
            g_cond_w_k,
            node_c_j_k,
            node_c_kwh_k,
            dt_hours,
        )
        t_final = _apply_buoyancy_mixing(t_post)
        return t_final[0]

    # Already compliant without additional aux heat
    if _post_top_temp(0.0) >= pasteurization_temp_c:
        return list(temps), 0.0

    # Cap search upper bound to total available thermal headroom up to top_aux_cap_c
    max_headroom_kwh = node_c_kwh_k * math.fsum(
        max(0.0, top_aux_cap_c - t_i) for t_i in temps
    )
    q_hi = min(q_aux_budget_kwh, max_headroom_kwh)
    if q_hi <= _EPS:
        return list(temps), 0.0

    if _post_top_temp(q_hi) < pasteurization_temp_c:
        t_out, q_used, _ = _charge_tank_direct(temps, q_hi, top_aux_cap_c, node_c_kwh_k)
        return t_out, q_used

    # Monotone bisection for minimal aux heat achieving target_post_c (or pasteurization_temp_c)
    goal_c = (
        target_post_c
        if _post_top_temp(q_hi) >= target_post_c
        else pasteurization_temp_c + 1e-4
    )
    lo = 0.0
    hi = q_hi
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        if _post_top_temp(mid) >= goal_c:
            hi = mid
        else:
            lo = mid
        if hi - lo <= max(1e-9, 1e-6 * hi):
            break

    t_out, q_used, _ = _charge_tank_direct(temps, hi, top_aux_cap_c, node_c_kwh_k)
    return t_out, q_used


def _run_hp_tank_simulation(
    tank: dict[str, Any],
    q_discharge_kw: list[float],
    t_return_series: list[float],
    t_source_series: list[float],
    *,
    eta_lorentz: float,
    p_hp_elec_max_kw: float,
    t_charge_target_c: float,
    t_charge_trigger_c: float,
    t_hp_max_supply_c: float,
    cop_min: float,
    cop_max: float,
    p_aux_max_kw: float,
    eta_aux: float,
    pasteurization_enabled: bool,
    pasteurization_interval_hours: float,
    pasteurization_temp_c: float,
    pasteurization_hold_hours: float,
    pasteurization_scope: str,
) -> dict[str, Any]:
    """Run one coupled HP + TES + Legionella simulation for a resolved tank."""
    num_steps = len(q_discharge_kw)
    dt_hours: float = tank["dt_hours"]
    t_max_c: float = tank["t_max_c"]
    t_ref_c: float = tank["t_ref_c"]
    t_dead_c: float = tank["t_dead_c"]
    node_c_j_k: float = tank["node_c_j_k"]
    node_c_kwh_k: float = tank["node_c_kwh_k"]
    g_cond_w_k: float = tank["g_cond_w_k"]
    node_ua_w_k: list[float] = tank["node_ua_w_k"]
    ambient_series: list[float] = tank["ambient_series"]

    temps = list(tank["initial_node_temps_c"])
    n = len(temps)
    sensor_idx = min(n - 1, n // 2)

    initial_stored_energy_kwh = _compute_stored_energy_kwh(temps, node_c_kwh_k, t_ref_c)
    initial_exergy_kwh = _compute_exergy_kwh(temps, node_c_kwh_k, t_dead_c)

    t_low_ref = min(min(temps), min(t_return_series))
    t_high_ref = max(max(temps), t_charge_target_c)
    if pasteurization_enabled:
        t_high_ref = max(t_high_ref, pasteurization_temp_c)

    temps = _apply_buoyancy_mixing(temps)

    # Pasteurization schedule setup
    total_hours = num_steps * dt_hours
    if pasteurization_enabled:
        pasteurization_cycles_scheduled = int(
            math.floor((total_hours + 1e-9) / pasteurization_interval_hours)
        )
        lead_hours = min(
            0.25 * pasteurization_interval_hours,
            max(pasteurization_hold_hours + 2.0 * dt_hours, 4.0),
        )
        next_due_hour = pasteurization_interval_hours
    else:
        pasteurization_cycles_scheduled = 0
        lead_hours = 0.0
        next_due_hour = math.inf

    in_pasteurization = False
    hold_accumulated_hours = 0.0
    pasteurization_cycles_completed = 0
    charging_active = False

    # Estimate worst-case per-node ambient drop (including end-cap nodes 0 & N-1)
    # and node-0 vertical conduction drop so post-step temps stay >= pasteurization_temp_c.
    min_amb = min(ambient_series)
    dt_s = dt_hours * _SECONDS_PER_HOUR
    max_node_ua_w_k = max(node_ua_w_k)
    max_node_amb_drop_c = max(0.0, pasteurization_temp_c - min_amb) * (
        1.0 - math.exp(-(max_node_ua_w_k * dt_s) / node_c_j_k)
    )
    r_fourier = (g_cond_w_k * dt_s) / node_c_j_k if n > 1 else 0.0
    node0_cond_drop_c = (
        (r_fourier / (1.0 + r_fourier))
        * max(0.0, pasteurization_temp_c - t_charge_target_c)
        if n > 1
        else 0.0
    )
    past_boost_target_c = min(
        t_max_c,
        pasteurization_temp_c + max(0.5, 1.5 * max_node_amb_drop_c),
    )
    top_aux_cap_c = min(
        t_max_c,
        pasteurization_temp_c
        + max(2.0, 2.0 * max_node_amb_drop_c + 1.5 * node0_cond_drop_c),
    )
    top_diffusion_zone_idx = (
        min(n - 1, max(0, int(math.ceil(math.sqrt(2.0 * r_fourier))) - 1))
        if n > 1
        else 0
    )

    hp_heat_steps: list[float] = []
    hp_elec_steps: list[float] = []
    aux_heat_steps: list[float] = []
    aux_elec_steps: list[float] = []
    past_overhead_elec_steps: list[float] = []
    discharged_steps: list[float] = []
    unserved_steps: list[float] = []
    loss_steps: list[float] = []

    top_temp_c_series: list[float] = []
    bottom_temp_c_series: list[float] = []
    cop_series: list[float] = []
    exergy_kwh_series: list[float] = []
    mixed_equiv_exergy_kwh_series: list[float] = []
    stratification_delta_t_c_series: list[float] = []
    mix_number_series: list[float] = []

    e_hp_step_max = p_hp_elec_max_kw * dt_hours
    e_aux_step_max = p_aux_max_kw * dt_hours

    for t in range(num_steps):
        elapsed_hours = (t + 1) * dt_hours

        # Trigger scheduled Legionella pasteurization window
        if (
            pasteurization_enabled
            and not in_pasteurization
            and pasteurization_cycles_completed < pasteurization_cycles_scheduled
            and elapsed_hours >= next_due_hour - lead_hours - 1e-9
        ):
            in_pasteurization = True
            hold_accumulated_hours = 0.0

        # 1. Serve thermal load from top port with cold return at bottom port
        q_dis_req = q_discharge_kw[t] * dt_hours
        if q_dis_req > 0.0:
            temps, q_dis, q_uns = _discharge_tank_advection(
                temps, q_dis_req, t_return_series[t], node_c_kwh_k
            )
        else:
            q_dis = 0.0
            q_uns = 0.0

        # 2. Heat-pump & auxiliary charging control
        q_hp = 0.0
        e_hp = 0.0
        q_aux = 0.0
        e_aux = 0.0
        e_past_overhead = 0.0

        if in_pasteurization:
            # Stage A: HP preheats up to the pasteurization target, always capped
            # by t_hp_max_supply_c (even when no aux heater is installed).
            hp_target_c = (
                top_aux_cap_c
                if (p_aux_max_kw == 0.0 and pasteurization_scope == "top")
                else past_boost_target_c
            )
            hp_cap_temp = min(hp_target_c, t_hp_max_supply_c)
            if pasteurization_scope == "all":
                stop_idx = n - 1
            elif p_aux_max_kw > 0.0:
                stop_idx = 0
            else:
                stop_idx = max(
                    1
                    if n > 1
                    and (t_max_c - pasteurization_temp_c) < 1.5 * node0_cond_drop_c
                    else 0,
                    top_diffusion_zone_idx,
                )
            if temps[stop_idx] < hp_cap_temp - 1e-9 or temps[0] < hp_cap_temp - 1e-9:
                t_bot_before = temps[-1]
                temps, q_hp, e_hp = _charge_hp_lorentz_step(
                    temps,
                    hp_cap_temp,
                    t_source_series[t],
                    e_hp_step_max,
                    node_c_kwh_k,
                    eta_lorentz,
                    cop_min,
                    cop_max,
                    stop_node_idx=stop_idx,
                    stop_temp_c=hp_cap_temp,
                )
                if e_hp > 0.0 and hp_cap_temp > t_charge_target_c + 1e-9:
                    if t_bot_before >= t_charge_target_c:
                        e_past_overhead += e_hp
                    else:
                        frac_above = (hp_cap_temp - t_charge_target_c) / max(
                            _EPS, hp_cap_temp - t_bot_before
                        )
                        e_past_overhead += e_hp * min(1.0, max(0.0, frac_above))

            # Stage B: Auxiliary immersion heater boosts to pasteurization target
            if e_aux_step_max > 0.0:
                q_aux_budget = e_aux_step_max * eta_aux
                if pasteurization_scope == "all":
                    temps, q_aux = _charge_tank_bottom_up_direct(
                        temps, q_aux_budget, past_boost_target_c, node_c_kwh_k
                    )
                else:
                    temps, q_aux = _solve_top_pasteurization_aux_heat(
                        temps,
                        q_aux_budget,
                        pasteurization_temp_c,
                        top_aux_cap_c,
                        ambient_series[t],
                        node_ua_w_k,
                        g_cond_w_k,
                        node_c_j_k,
                        node_c_kwh_k,
                        dt_hours,
                    )
                if q_aux > 0.0:
                    e_aux = q_aux / eta_aux
                    e_past_overhead += e_aux
        else:
            # Hysteresis thermostat control for normal space/DHW heating
            if temps[sensor_idx] < t_charge_trigger_c or temps[0] < t_charge_trigger_c:
                charging_active = True

            if charging_active:
                temps, q_hp, e_hp = _charge_hp_lorentz_step(
                    temps,
                    t_charge_target_c,
                    t_source_series[t],
                    e_hp_step_max,
                    node_c_kwh_k,
                    eta_lorentz,
                    cop_min,
                    cop_max,
                    stop_node_idx=sensor_idx,
                    stop_temp_c=t_charge_target_c,
                )
                if (
                    temps[sensor_idx] >= t_charge_target_c - 1e-6
                    and temps[0] >= t_charge_target_c - 1e-6
                ):
                    charging_active = False

        # Mix before checking tight-ceiling pasteurization if t_max_c == past_temp
        temps_pre_loss = _apply_buoyancy_mixing(temps)

        # 3. Ambient jacket loss & implicit inter-node conduction
        temps, q_loss = _apply_conduction_and_ambient_loss(
            temps_pre_loss,
            ambient_series[t],
            node_ua_w_k,
            g_cond_w_k,
            node_c_j_k,
            node_c_kwh_k,
            dt_hours,
        )

        # 4. Exact enthalpy-conserving convective buoyancy mixing
        temps = _apply_buoyancy_mixing(temps)

        # 5. Evaluate Legionella hold progress
        if in_pasteurization:
            check_temps = (
                temps_pre_loss if (t_max_c - pasteurization_temp_c) <= 1e-6 else temps
            )
            reached = (
                min(check_temps) >= pasteurization_temp_c - 1e-6
                if pasteurization_scope == "all"
                else check_temps[0] >= pasteurization_temp_c - 1e-6
            )
            if reached:
                hold_accumulated_hours += dt_hours
                if hold_accumulated_hours >= pasteurization_hold_hours - 1e-9:
                    pasteurization_cycles_completed += 1
                    in_pasteurization = False
                    hold_accumulated_hours = 0.0
                    next_due_hour += pasteurization_interval_hours
            else:
                # EN 806 / ISSO 55.1 requires a contiguous hold above target;
                # any step below pasteurization_temp_c resets hold progress.
                hold_accumulated_hours = 0.0
                if elapsed_hours >= next_due_hour - 1e-9:
                    # Cycle deadline elapsed without completing hold: close window
                    # so underpowered heaters cannot lock into runaway resistance heat.
                    in_pasteurization = False
                    next_due_hour += pasteurization_interval_hours

        t_low_ref = min(t_low_ref, temps[-1])
        t_high_ref = max(t_high_ref, temps[0])

        hp_heat_steps.append(q_hp)
        hp_elec_steps.append(e_hp)
        aux_heat_steps.append(q_aux)
        aux_elec_steps.append(e_aux)
        past_overhead_elec_steps.append(e_past_overhead)
        discharged_steps.append(q_dis)
        unserved_steps.append(q_uns)
        loss_steps.append(q_loss)

        top_temp_c_series.append(temps[0])
        bottom_temp_c_series.append(temps[-1])
        cop_series.append((q_hp / e_hp) if e_hp > _EPS else 0.0)
        exergy_kwh_series.append(_compute_exergy_kwh(temps, node_c_kwh_k, t_dead_c))
        mean_t = math.fsum(temps) / n
        mixed_equiv_exergy_kwh_series.append(
            _compute_exergy_kwh([mean_t], n * node_c_kwh_k, t_dead_c)
        )
        stratification_delta_t_c_series.append(temps[0] - temps[-1])
        mix_number_series.append(_compute_mix_number(temps, t_low_ref, t_high_ref))

    total_hp_heat_kwh = math.fsum(hp_heat_steps)
    total_hp_elec_kwh = math.fsum(hp_elec_steps)
    total_aux_heat_kwh = math.fsum(aux_heat_steps)
    total_aux_elec_kwh = math.fsum(aux_elec_steps)
    total_charged_kwh = total_hp_heat_kwh + total_aux_heat_kwh
    total_elec_kwh = total_hp_elec_kwh + total_aux_elec_kwh
    total_discharged_kwh = math.fsum(discharged_steps)
    total_unserved_heat_kwh = math.fsum(unserved_steps)
    total_ambient_loss_kwh = math.fsum(loss_steps)
    pasteurization_elec_overhead_kwh = math.fsum(past_overhead_elec_steps)

    scop = (total_hp_heat_kwh / total_hp_elec_kwh) if total_hp_elec_kwh > _EPS else 0.0
    system_spf = (total_charged_kwh / total_elec_kwh) if total_elec_kwh > _EPS else 0.0

    final_stored_energy_kwh = _compute_stored_energy_kwh(temps, node_c_kwh_k, t_ref_c)
    final_exergy_kwh = exergy_kwh_series[-1]
    mean_exergy_kwh = math.fsum(exergy_kwh_series) / num_steps
    mean_mixed_equiv_exergy_kwh = math.fsum(mixed_equiv_exergy_kwh_series) / num_steps
    final_strat_dt = stratification_delta_t_c_series[-1]
    mean_strat_dt = math.fsum(stratification_delta_t_c_series) / num_steps
    final_mix = mix_number_series[-1]
    mean_mix = math.fsum(mix_number_series) / num_steps

    if not pasteurization_enabled:
        pasteurization_compliance_rate = 0.0
        pasteurization_compliant = False
    elif pasteurization_cycles_scheduled == 0:
        pasteurization_compliance_rate = 1.0
        pasteurization_compliant = True
    else:
        pasteurization_compliance_rate = (
            pasteurization_cycles_completed / pasteurization_cycles_scheduled
        )
        pasteurization_compliant = (
            pasteurization_cycles_completed >= pasteurization_cycles_scheduled
        )

    delta_e = final_stored_energy_kwh - initial_stored_energy_kwh
    expected_delta_e = total_charged_kwh - total_discharged_kwh - total_ambient_loss_kwh
    energy_balance_error_kwh = abs(delta_e - expected_delta_e)
    energy_scale = max(
        abs(initial_stored_energy_kwh),
        abs(final_stored_energy_kwh),
        total_charged_kwh,
        total_discharged_kwh,
        abs(total_ambient_loss_kwh),
        1.0,
    )
    energy_reconciled = _isclose_scaled(delta_e, expected_delta_e, scale=energy_scale)

    return {
        "num_nodes": n,
        "scop": scop,
        "system_spf": system_spf,
        "total_hp_heat_kwh": total_hp_heat_kwh,
        "total_hp_elec_kwh": total_hp_elec_kwh,
        "total_aux_heat_kwh": total_aux_heat_kwh,
        "total_aux_elec_kwh": total_aux_elec_kwh,
        "total_charged_kwh": total_charged_kwh,
        "total_elec_kwh": total_elec_kwh,
        "total_discharged_kwh": total_discharged_kwh,
        "total_unserved_heat_kwh": total_unserved_heat_kwh,
        "total_ambient_loss_kwh": total_ambient_loss_kwh,
        "final_node_temps_c": temps,
        "top_temp_c_series": top_temp_c_series,
        "bottom_temp_c_series": bottom_temp_c_series,
        "cop_series": cop_series,
        "initial_stored_energy_kwh": initial_stored_energy_kwh,
        "stored_energy_kwh": final_stored_energy_kwh,
        "initial_exergy_kwh": initial_exergy_kwh,
        "exergy_kwh": final_exergy_kwh,
        "mean_exergy_kwh": mean_exergy_kwh,
        "mean_mixed_equiv_exergy_kwh": mean_mixed_equiv_exergy_kwh,
        "stratification_delta_t_c": final_strat_dt,
        "mean_stratification_delta_t_c": mean_strat_dt,
        "mix_number": final_mix,
        "mean_mix_number": mean_mix,
        "pasteurization_cycles_scheduled": pasteurization_cycles_scheduled,
        "pasteurization_cycles_completed": pasteurization_cycles_completed,
        "pasteurization_compliance_rate": pasteurization_compliance_rate,
        "pasteurization_compliant": pasteurization_compliant,
        "pasteurization_elec_overhead_kwh": pasteurization_elec_overhead_kwh,
        "energy_balance_error_kwh": energy_balance_error_kwh,
        "energy_reconciled": energy_reconciled,
    }


# ---------------------------------------------------------------------------
# Public API 2: HP-Coupled Stratified TES & Legionella Pasteurization Engine
# ---------------------------------------------------------------------------
def evaluate_stratified_tes_hp_system(params: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a heat-pump-coupled stratified TES tank with Legionella cycles.

    Couples a Lorentz/Carnot heat pump whose condensing log-mean temperature
    benefits from cooler bottom-node return water, executes scheduled EN 806 /
    ISSO 55.1 Legionella pasteurization cycles, and benchmarks the N-node
    stratified tank directly against an identical 1-node fully-mixed baseline.

    Args:
        params: Configuration dict containing tank parameters (see
            ``simulate_stratified_tes_tank``) plus:
            - q_discharge_kw (Sequence[float], or alias load_kw): Thermal load [kW].
            - eta_lorentz (float, default 0.48): HP Lorentz efficiency in (0, 1].
            - t_source_c (float | Sequence[float], default 7.0): Source temp [C].
            - p_hp_elec_max_kw (float, default 5.0): Max HP electrical input [kW].
            - t_charge_target_c (float, default 55.0): HP supply target temp [C].
            - t_charge_trigger_c (float, default 48.0): Recharge trigger temp [C].
            - t_hp_max_supply_c (float, optional): Max HP-only supply temp [C].
            - cop_min (float, default 1.0): Lower COP bound (>= 1.0).
            - cop_max (float, default 8.0): Upper COP bound (>= cop_min).
            - p_aux_max_kw (float, default 6.0): Aux immersion heater power [kW].
            - eta_aux (float, default 0.98): Aux heater efficiency in (0, 1].
            - pasteurization_enabled (bool, default True): Enable Legionella cycles.
            - pasteurization_interval_hours (float, default 168.0): Cycle period [h].
            - pasteurization_temp_c (float, default 60.0): Target temp [C] (>= 60.0).
            - pasteurization_hold_hours (float, default 1.0): Hold duration [h].
            - pasteurization_scope (str, default "all"): "all" or "top".

    Returns:
        Dict comparing the stratified tank against the 1-node mixed baseline
        (`stratified_scop`, `mixed_scop`, `cop_uplift_pct`,
        `electricity_savings_kwh`, `exergy_retained_ratio`, Legionella compliance
        metrics, nested `stratified` and `mixed_baseline` results, and
        `energy_reconciled`).
    """
    cfg_in = _require_mapping(params)

    has_q_dis = "q_discharge_kw" in cfg_in and cfg_in["q_discharge_kw"] is not None
    has_load = "load_kw" in cfg_in and cfg_in["load_kw"] is not None
    if has_q_dis and has_load:
        raise ValueError("Provide either q_discharge_kw or load_kw, not both")
    if has_q_dis:
        q_discharge_kw = _validate_float_series(
            cfg_in["q_discharge_kw"], "q_discharge_kw", min_value=0.0
        )
    elif has_load:
        q_discharge_kw = _validate_float_series(
            cfg_in["load_kw"], "load_kw", min_value=0.0
        )
    else:
        raise ValueError("q_discharge_kw (or load_kw) is required")

    num_steps = len(q_discharge_kw)
    tank = _resolve_tank_config(cfg_in, num_steps)

    t_min_c: float = tank["t_min_c"]
    t_max_c: float = tank["t_max_c"]
    dt_hours: float = tank["dt_hours"]

    t_return_series = _validate_scalar_or_series(
        cfg_in.get("t_return_c", t_min_c)
        if cfg_in.get("t_return_c") is not None
        else t_min_c,
        "t_return_c",
        num_steps,
        min_value=-_KELVIN_OFFSET,
        strict_min=True,
    )
    t_source_series = _validate_scalar_or_series(
        cfg_in.get("t_source_c", _DEFAULT_T_SOURCE_C),
        "t_source_c",
        num_steps,
        min_value=-_KELVIN_OFFSET,
        strict_min=True,
    )

    eta_lorentz = _validate_finite_float(
        cfg_in.get("eta_lorentz", _DEFAULT_ETA_LORENTZ),
        "eta_lorentz",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    p_hp_elec_max_kw = _validate_finite_float(
        cfg_in.get("p_hp_elec_max_kw", _DEFAULT_P_HP_ELEC_MAX_KW),
        "p_hp_elec_max_kw",
        min_value=0.0,
        strict_min=True,
    )
    t_charge_target_c = _validate_finite_float(
        cfg_in.get("t_charge_target_c", _DEFAULT_T_CHARGE_TARGET_C),
        "t_charge_target_c",
        min_value=t_min_c,
        max_value=t_max_c,
        strict_min=True,
    )
    t_charge_trigger_c = _validate_finite_float(
        cfg_in.get("t_charge_trigger_c", _DEFAULT_T_CHARGE_TRIGGER_C),
        "t_charge_trigger_c",
        min_value=t_min_c,
        max_value=t_charge_target_c,
    )
    if max(t_return_series) >= t_charge_target_c:
        raise ValueError("t_return_c must be strictly less than t_charge_target_c")

    cop_min = _validate_finite_float(
        cfg_in.get("cop_min", _DEFAULT_COP_MIN),
        "cop_min",
        min_value=1.0,
    )
    cop_max = _validate_finite_float(
        cfg_in.get("cop_max", _DEFAULT_COP_MAX),
        "cop_max",
        min_value=cop_min,
    )

    p_aux_max_kw = _validate_finite_float(
        cfg_in.get("p_aux_max_kw", _DEFAULT_P_AUX_MAX_KW),
        "p_aux_max_kw",
        min_value=0.0,
    )
    eta_aux = _validate_finite_float(
        cfg_in.get("eta_aux", _DEFAULT_ETA_AUX),
        "eta_aux",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )

    t_hp_max_raw = cfg_in.get("t_hp_max_supply_c")
    if t_hp_max_raw is None:
        t_hp_max_supply_c = t_max_c if p_aux_max_kw == 0.0 else t_charge_target_c
    else:
        t_hp_max_supply_c = _validate_finite_float(
            t_hp_max_raw,
            "t_hp_max_supply_c",
            min_value=t_charge_target_c,
            max_value=t_max_c,
        )

    pasteurization_enabled = _validate_bool(
        cfg_in.get("pasteurization_enabled", True),
        "pasteurization_enabled",
    )
    pasteurization_interval_hours = _validate_finite_float(
        cfg_in.get(
            "pasteurization_interval_hours", _DEFAULT_PASTEURIZATION_INTERVAL_HOURS
        ),
        "pasteurization_interval_hours",
        min_value=0.0,
        strict_min=True,
    )
    pasteurization_temp_c = _validate_finite_float(
        cfg_in.get("pasteurization_temp_c", _DEFAULT_PASTEURIZATION_TEMP_C),
        "pasteurization_temp_c",
        min_value=-_KELVIN_OFFSET,
        strict_min=True,
    )
    pasteurization_hold_hours = _validate_finite_float(
        cfg_in.get("pasteurization_hold_hours", _DEFAULT_PASTEURIZATION_HOLD_HOURS),
        "pasteurization_hold_hours",
        min_value=0.0,
        strict_min=True,
    )
    pasteurization_scope = cfg_in.get("pasteurization_scope", "all")
    if not isinstance(pasteurization_scope, str) or pasteurization_scope not in (
        "all",
        "top",
    ):
        raise ValueError(
            f"pasteurization_scope must be 'all' or 'top', got {pasteurization_scope!r}"
        )

    if pasteurization_enabled:
        if pasteurization_temp_c < _MIN_LEGIONELLA_TEMP_C:
            raise ValueError(
                f"pasteurization_temp_c ({pasteurization_temp_c}) must be >= "
                f"{_MIN_LEGIONELLA_TEMP_C} C per EN 806 / ISSO 55.1"
            )
        if pasteurization_temp_c > t_max_c:
            raise ValueError(
                f"pasteurization_temp_c ({pasteurization_temp_c}) exceeds t_max_c ({t_max_c})"
            )
        if pasteurization_hold_hours > pasteurization_interval_hours:
            raise ValueError(
                "pasteurization_hold_hours cannot exceed pasteurization_interval_hours"
            )

    # Build identical 1-node fully-mixed baseline tank with exact same geometry,
    # total heat capacity, total surface area, and initial enthalpy.
    mean_init_temp = math.fsum(tank["initial_node_temps_c"]) / tank["num_nodes"]
    mixed_params: dict[str, Any] = {
        "num_nodes": 1,
        "volume_m3": tank["volume_m3"],
        "height_m": tank["height_m"],
        "rho_kg_m3": cfg_in.get("rho_kg_m3", _DEFAULT_RHO_KG_M3),
        "cp_kj_kg_k": cfg_in.get("cp_kj_kg_k", _DEFAULT_CP_KJ_KG_K),
        "lambda_eff_w_m_k": cfg_in.get("lambda_eff_w_m_k", _DEFAULT_LAMBDA_EFF_W_M_K),
        "u_loss_w_m2_k": cfg_in.get("u_loss_w_m2_k", _DEFAULT_U_LOSS_W_M2_K),
        "dt_hours": dt_hours,
        "t_min_c": t_min_c,
        "t_max_c": t_max_c,
        "t_ref_c": tank["t_ref_c"],
        "t_dead_c": tank["t_dead_c"],
        "ambient_temp_c": tank["ambient_series"],
        "initial_temp_c": mean_init_temp,
    }
    mixed_tank = _resolve_tank_config(mixed_params, num_steps)

    shared_hp_kwargs: dict[str, Any] = {
        "eta_lorentz": eta_lorentz,
        "p_hp_elec_max_kw": p_hp_elec_max_kw,
        "t_charge_target_c": t_charge_target_c,
        "t_charge_trigger_c": t_charge_trigger_c,
        "t_hp_max_supply_c": t_hp_max_supply_c,
        "cop_min": cop_min,
        "cop_max": cop_max,
        "p_aux_max_kw": p_aux_max_kw,
        "eta_aux": eta_aux,
        "pasteurization_enabled": pasteurization_enabled,
        "pasteurization_interval_hours": pasteurization_interval_hours,
        "pasteurization_temp_c": pasteurization_temp_c,
        "pasteurization_hold_hours": pasteurization_hold_hours,
        "pasteurization_scope": pasteurization_scope,
    }

    strat_res = _run_hp_tank_simulation(
        tank, q_discharge_kw, t_return_series, t_source_series, **shared_hp_kwargs
    )
    mixed_res = _run_hp_tank_simulation(
        mixed_tank, q_discharge_kw, t_return_series, t_source_series, **shared_hp_kwargs
    )

    strat_scop: float = strat_res["scop"]
    mixed_scop: float = mixed_res["scop"]
    cop_uplift_pct = (
        ((strat_scop - mixed_scop) / mixed_scop) * 100.0 if mixed_scop > _EPS else 0.0
    )

    strat_elec: float = strat_res["total_elec_kwh"]
    mixed_elec: float = mixed_res["total_elec_kwh"]
    electricity_savings_kwh = mixed_elec - strat_elec
    electricity_savings_pct = (
        (electricity_savings_kwh / mixed_elec) * 100.0 if mixed_elec > _EPS else 0.0
    )

    strat_mean_exergy: float = strat_res["mean_exergy_kwh"]
    strat_mixed_equiv_exergy: float = strat_res["mean_mixed_equiv_exergy_kwh"]
    exergy_retained_ratio = (
        strat_mean_exergy / strat_mixed_equiv_exergy
        if strat_mixed_equiv_exergy > _EPS
        else 1.0
    )

    return {
        "num_nodes": tank["num_nodes"],
        "num_steps": num_steps,
        "dt_hours": dt_hours,
        "stratified": strat_res,
        "mixed_baseline": mixed_res,
        "stratified_scop": strat_scop,
        "mixed_scop": mixed_scop,
        "stratified_system_spf": strat_res["system_spf"],
        "mixed_system_spf": mixed_res["system_spf"],
        "cop_uplift_pct": cop_uplift_pct,
        "stratified_total_elec_kwh": strat_elec,
        "mixed_total_elec_kwh": mixed_elec,
        "electricity_savings_kwh": electricity_savings_kwh,
        "electricity_savings_pct": electricity_savings_pct,
        "exergy_retained_ratio": exergy_retained_ratio,
        "pasteurization_enabled": pasteurization_enabled,
        "pasteurization_cycles_scheduled": strat_res["pasteurization_cycles_scheduled"],
        "pasteurization_cycles_completed": strat_res["pasteurization_cycles_completed"],
        "pasteurization_compliance_rate": strat_res["pasteurization_compliance_rate"],
        "pasteurization_compliant": strat_res["pasteurization_compliant"],
        "pasteurization_elec_overhead_kwh": strat_res[
            "pasteurization_elec_overhead_kwh"
        ],
        "energy_reconciled": bool(
            strat_res["energy_reconciled"] and mixed_res["energy_reconciled"]
        ),
    }
