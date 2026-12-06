"""Industrial compressed-air receiver & process steam header flexibility engine.

Pure stdlib calculation module (no DB, no I/O, no external dependencies) modeling:
1. Compressed-air receiver tank pressure-band arbitrage with exact isothermal
   ideal-gas mass/standard-volume inventory, VSD vs. load/unload compressor
   part-load curves, pressure-elevation power penalties, and pressure-dependent
   artificial-demand leak scaling.
2. Process steam header & Ruths sliding-pressure steam accumulator flexibility
   using analytical IAPWS-95/97 saturated-steam thermodynamics (1..40 bar_abs),
   isenthalpic flash-steam cascade recovery, standby vessel heat loss, and
   hybrid electric-boiler / natural-gas-boiler fuel switching against EPEX,
   natural gas, and EU ETS carbon prices.
3. Exact O(T log T) two-heap convex Bellman DP (piece-consumption Slope Trick)
   scheduling for both subsystems, plus a unified coupled-plant entrypoint.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Physical constants
# ---------------------------------------------------------------------------

# Standard reference conditions for Normal cubic meters (DIN 1343 / ISO 2533)
P_STD_BAR: float = 1.01325
T_STD_K: float = 273.15
R_AIR_J_PER_KG_K: float = 287.058
RHO_AIR_STD_KG_PER_NM3: float = (P_STD_BAR * 1.0e5) / (R_AIR_J_PER_KG_K * T_STD_K)

DEFAULT_P_ATM_BAR: float = 1.01325
DEFAULT_T_TANK_K: float = 293.15
DEFAULT_VSD_NO_LOAD_FRACTION: float = 0.08
DEFAULT_LOAD_UNLOAD_NO_LOAD_FRACTION: float = 0.30
DEFAULT_PRESSURE_PENALTY_PER_BAR: float = 0.08
DEFAULT_GAS_EMISSION_FACTOR_KG_PER_KWH: float = 0.202
DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH: float = 0.300

# IAPWS-97 Region 4 backward saturation temperature constants
_IAPWS97_N: tuple[float, ...] = (
    0.11670521452767e4,
    -0.72421316703206e6,
    -0.17073846940092e2,
    0.12020824702470e5,
    -0.32325550322333e7,
    0.14915108613530e2,
    -0.48232657361591e4,
    0.40511340542057e6,
    -0.23855557567849e0,
    0.65017534844798e3,
)

# IAPWS-95 critical constants & Wagner-Pruss (2002) auxiliary saturation constants
_WATER_TC_K: float = 647.096
_WATER_PC_PA: float = 22.064e6
_WATER_RHOC_KG_M3: float = 322.0
_WP_PSAT_A: tuple[float, ...] = (
    -7.85951783,
    1.84408259,
    -11.7866497,
    22.6807411,
    -15.9618719,
    1.80122502,
)
_WP_PSAT_E: tuple[float, ...] = (1.0, 1.5, 3.0, 3.5, 4.0, 7.5)

_MIN_STEAM_P_BAR: float = 0.5
_MAX_STEAM_P_BAR: float = 100.0
_RENORM_LO: float = 1.0e-3
_RENORM_HI: float = 1.0e3
_SOLVER_TOL: float = 1.0e-9


# ---------------------------------------------------------------------------
# Numerics & Validation Helpers
# ---------------------------------------------------------------------------


@dataclass
class _NeumaierAccumulator:
    """Neumaier compensated floating-point accumulator (zero-drift running sum)."""

    running_sum: float = 0.0
    compensation: float = 0.0

    def add(self, value: float) -> None:
        t = self.running_sum + value
        if abs(self.running_sum) >= abs(value):
            self.compensation += (self.running_sum - t) + value
        else:
            self.compensation += (value - t) + self.running_sum
        self.running_sum = t

    @property
    def total(self) -> float:
        return self.running_sum + self.compensation


def _neumaier_sum(values: Iterable[float]) -> float:
    """Compute Neumaier compensated sum over an iterable of floats."""
    acc = _NeumaierAccumulator()
    for val in values:
        acc.add(val)
    return acc.total


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    """Validate that value is a non-bool finite real number within bounds."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and val <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {val}")
        if not strict_min and val < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {val}")
    if max_value is not None:
        if strict_max and val >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {val}")
        if not strict_max and val > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {val}")
    return val


def _validate_bool(value: Any, name: str) -> bool:
    """Validate strict boolean flag."""
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _validate_float_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> list[float]:
    """Validate a non-empty sequence of finite non-bool floats."""
    if isinstance(value, str | bytes | bytearray | Mapping) or not isinstance(
        value, Sequence
    ):
        raise TypeError(f"{name} must be a sequence of finite numbers")
    n = len(value)
    if n == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_len is not None and n != expected_len:
        raise ValueError(
            f"{name} length ({n}) must match horizon length ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _validate_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
                strict_min=strict_min,
            )
        )
    return out


def _validate_scalar_or_series(
    value: Any,
    name: str,
    horizon: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    """Broadcast a validated scalar float or validate a length-horizon sequence."""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a finite real number or sequence, got bool")
    if isinstance(value, int | float):
        scalar = _validate_finite_float(
            value, name, min_value=min_value, max_value=max_value
        )
        return [scalar] * horizon
    return _validate_float_series(
        value,
        name,
        expected_len=horizon,
        min_value=min_value,
        max_value=max_value,
    )


def _validate_mapping(params: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(params, Mapping):
        raise TypeError(f"{name} must be a mapping, got {type(params).__name__}")
    return params


# ---------------------------------------------------------------------------
# Analytical Saturated-Steam Thermodynamics (IAPWS-95 / IAPWS-97)
# ---------------------------------------------------------------------------


def _validate_steam_pressure(p_bar: float, name: str = "p_bar") -> float:
    return _validate_finite_float(
        p_bar,
        name,
        min_value=_MIN_STEAM_P_BAR,
        max_value=_MAX_STEAM_P_BAR,
    )


def _t_sat_k_unchecked(p_bar: float) -> float:
    """IAPWS-97 Region 4 backward saturation temperature T_sat(p_bar) in Kelvin."""
    p_mpa = p_bar * 0.1
    beta = math.sqrt(math.sqrt(p_mpa))
    beta2 = beta * beta
    e_val = beta2 + _IAPWS97_N[2] * beta + _IAPWS97_N[5]
    f_val = _IAPWS97_N[0] * beta2 + _IAPWS97_N[3] * beta + _IAPWS97_N[6]
    g_val = _IAPWS97_N[1] * beta2 + _IAPWS97_N[4] * beta + _IAPWS97_N[7]
    d_val = (2.0 * g_val) / (-f_val - math.sqrt(f_val * f_val - 4.0 * e_val * g_val))
    term = _IAPWS97_N[9] + d_val
    return 0.5 * (
        term - math.sqrt(term * term - 4.0 * (_IAPWS97_N[8] + _IAPWS97_N[9] * d_val))
    )


def _psat_dpdt_pa_per_k(t_k: float) -> float:
    """Clapeyron vapor-pressure derivative dp_sat/dT [Pa/K] (Wagner & Pruss Eq. 2.5)."""
    tau = 1.0 - t_k / _WATER_TC_K
    s_terms = [a * (tau**e) for a, e in zip(_WP_PSAT_A, _WP_PSAT_E, strict=True)]
    ds_terms = [
        a * e * (tau ** (e - 1.0)) for a, e in zip(_WP_PSAT_A, _WP_PSAT_E, strict=True)
    ]
    s_val = math.fsum(s_terms)
    ds_dtau = math.fsum(ds_terms)
    p_pa = _WATER_PC_PA * math.exp((_WATER_TC_K / t_k) * s_val)
    dlnp_dt = -(_WATER_TC_K / (t_k * t_k)) * s_val - (1.0 / t_k) * ds_dtau
    return p_pa * dlnp_dt


def _rho_l_from_tk(t_k: float) -> float:
    """Saturated liquid water density [kg/m^3] (Wagner & Pruss Eq. 2.6)."""
    tau = 1.0 - t_k / _WATER_TC_K
    terms = (
        1.0,
        1.99274064 * (tau ** (1.0 / 3.0)),
        1.09965342 * (tau ** (2.0 / 3.0)),
        -0.510839303 * (tau ** (5.0 / 3.0)),
        -1.75493479 * (tau ** (16.0 / 3.0)),
        -45.5170352 * (tau ** (43.0 / 3.0)),
        -6.74694450e5 * (tau ** (110.0 / 3.0)),
    )
    return _WATER_RHOC_KG_M3 * math.fsum(terms)


def _rho_v_from_tk(t_k: float) -> float:
    """Saturated steam vapor density [kg/m^3] (Wagner & Pruss Eq. 2.7)."""
    tau = 1.0 - t_k / _WATER_TC_K
    terms = (
        -2.03150240 * (tau ** (2.0 / 6.0)),
        -2.68302940 * (tau ** (4.0 / 6.0)),
        -5.38626492 * (tau ** (8.0 / 6.0)),
        -17.2991605 * (tau ** (18.0 / 6.0)),
        -44.7586581 * (tau ** (37.0 / 6.0)),
        -63.9201063 * (tau ** (71.0 / 6.0)),
    )
    return _WATER_RHOC_KG_M3 * math.exp(math.fsum(terms))


def _alpha_aux_j_per_kg(t_k: float) -> float:
    """Auxiliary enthalpy function alpha(T) [J/kg] (Wagner & Pruss Eq. 2.10)."""
    theta = t_k / _WATER_TC_K
    terms = (
        -1135.905627715,
        -5.65134998e-8 * (theta**-19),
        2690.66631 * theta,
        127.287297 * (theta**4.5),
        -135.003439 * (theta**5.0),
        0.981825814 * (theta**54.5),
    )
    return 1000.0 * math.fsum(terms)


def t_sat_c(p_bar: float) -> float:
    """Return saturated steam temperature in degC at absolute pressure p_bar [bar_abs]."""
    p = _validate_steam_pressure(p_bar)
    return _t_sat_k_unchecked(p) - 273.15


def rho_l(p_bar: float) -> float:
    """Return saturated liquid water density in kg/m^3 at absolute pressure p_bar."""
    p = _validate_steam_pressure(p_bar)
    return _rho_l_from_tk(_t_sat_k_unchecked(p))


def h_f_kj_kg(p_bar: float) -> float:
    """Return saturated liquid water enthalpy h_f [kJ/kg] at absolute pressure p_bar."""
    p = _validate_steam_pressure(p_bar)
    t_k = _t_sat_k_unchecked(p)
    dp_dt = _psat_dpdt_pa_per_k(t_k)
    alpha = _alpha_aux_j_per_kg(t_k)
    return (alpha + (t_k / _rho_l_from_tk(t_k)) * dp_dt) * 1.0e-3


def h_g_kj_kg(p_bar: float) -> float:
    """Return saturated steam vapor enthalpy h_g [kJ/kg] at absolute pressure p_bar."""
    p = _validate_steam_pressure(p_bar)
    t_k = _t_sat_k_unchecked(p)
    dp_dt = _psat_dpdt_pa_per_k(t_k)
    alpha = _alpha_aux_j_per_kg(t_k)
    return (alpha + (t_k / _rho_v_from_tk(t_k)) * dp_dt) * 1.0e-3


def h_fg_kj_kg(p_bar: float) -> float:
    """Return latent heat of vaporization h_fg = h_g - h_f [kJ/kg] at p_bar."""
    p = _validate_steam_pressure(p_bar)
    t_k = _t_sat_k_unchecked(p)
    dp_dt = _psat_dpdt_pa_per_k(t_k)
    rl = _rho_l_from_tk(t_k)
    rv = _rho_v_from_tk(t_k)
    return t_k * (1.0 / rv - 1.0 / rl) * dp_dt * 1.0e-3


def saturated_steam_properties(p_bar: float) -> dict[str, float]:
    """Return full saturated water/steam thermodynamic properties at p_bar [bar_abs]."""
    p = _validate_steam_pressure(p_bar)
    t_k = _t_sat_k_unchecked(p)
    dp_dt = _psat_dpdt_pa_per_k(t_k)
    alpha = _alpha_aux_j_per_kg(t_k)
    rl = _rho_l_from_tk(t_k)
    rv = _rho_v_from_tk(t_k)
    hf = (alpha + (t_k / rl) * dp_dt) * 1.0e-3
    hg = (alpha + (t_k / rv) * dp_dt) * 1.0e-3
    return {
        "p_bar": p,
        "t_sat_k": t_k,
        "t_sat_c": t_k - 273.15,
        "h_f_kj_kg": hf,
        "h_g_kj_kg": hg,
        "h_fg_kj_kg": hg - hf,
        "rho_l_kg_m3": rl,
        "rho_v_kg_m3": rv,
    }


def flash_steam_fraction(p_high_bar: float, p_low_bar: float) -> float:
    """Isenthalpic flash steam mass fraction when saturated liquid drops p_high -> p_low."""
    p_hi = _validate_steam_pressure(p_high_bar, "p_high_bar")
    p_lo = _validate_steam_pressure(p_low_bar, "p_low_bar")
    if p_hi < p_lo:
        raise ValueError(f"p_high_bar ({p_hi}) must be >= p_low_bar ({p_lo})")
    if p_hi == p_lo:
        return 0.0
    hf_hi = h_f_kj_kg(p_hi)
    props_lo = saturated_steam_properties(p_lo)
    frac = (hf_hi - props_lo["h_f_kj_kg"]) / props_lo["h_fg_kj_kg"]
    return min(max(frac, 0.0), 1.0)


def ruths_accumulator_capacity(
    volume_m3: float,
    p_min_bar: float,
    p_max_bar: float,
    fill_frac: float = 0.85,
) -> dict[str, float]:
    """Compute exact Ruths sliding-pressure steam accumulator storage capacity.

    First-law saturated-liquid flashing balance between [p_min_bar, p_max_bar]:
      m_water = volume_m3 * fill_frac * rho_l(p_max_bar)
      E_th_kj = m_water * (h_f(p_max_bar) - h_f(p_min_bar))
      m_steam = E_th_kj / (0.5 * (h_g(p_max_bar) + h_g(p_min_bar)) - h_f(p_min_bar))
    """
    vol = _validate_finite_float(volume_m3, "volume_m3", min_value=0.0)
    p_lo = _validate_steam_pressure(p_min_bar, "p_min_bar")
    p_hi = _validate_steam_pressure(p_max_bar, "p_max_bar")
    fill = _validate_finite_float(
        fill_frac,
        "fill_frac",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    if vol > 0.0 and p_hi <= p_lo:
        raise ValueError(
            f"p_max_bar ({p_hi}) must be > p_min_bar ({p_lo}) when volume_m3 > 0"
        )
    if p_hi < p_lo:
        raise ValueError(f"p_max_bar ({p_hi}) must be >= p_min_bar ({p_lo})")

    props_lo = saturated_steam_properties(p_lo)
    props_hi = saturated_steam_properties(p_hi)

    water_mass_kg = vol * fill * props_hi["rho_l_kg_m3"]
    delta_hf_kj_kg = max(0.0, props_hi["h_f_kj_kg"] - props_lo["h_f_kj_kg"])
    h_g_mean_kj_kg = 0.5 * (props_hi["h_g_kj_kg"] + props_lo["h_g_kj_kg"])
    effective_steam_enthalpy_kj_kg = h_g_mean_kj_kg - props_lo["h_f_kj_kg"]
    energy_kj = water_mass_kg * delta_hf_kj_kg
    capacity_kwh_th = energy_kj / 3600.0
    capacity_mwh_th = capacity_kwh_th / 1000.0
    steam_mass_kg = (
        energy_kj / effective_steam_enthalpy_kj_kg
        if effective_steam_enthalpy_kj_kg > 0.0 and energy_kj > 0.0
        else 0.0
    )
    volumetric_kwh_per_m3 = capacity_kwh_th / vol if vol > 0.0 else 0.0

    return {
        "volume_m3": vol,
        "fill_frac": fill,
        "p_min_bar": p_lo,
        "p_max_bar": p_hi,
        "t_sat_min_c": props_lo["t_sat_c"],
        "t_sat_max_c": props_hi["t_sat_c"],
        "rho_l_max_kg_m3": props_hi["rho_l_kg_m3"],
        "h_f_min_kj_kg": props_lo["h_f_kj_kg"],
        "h_f_max_kj_kg": props_hi["h_f_kj_kg"],
        "h_g_mean_kj_kg": h_g_mean_kj_kg,
        "effective_steam_enthalpy_kj_kg": effective_steam_enthalpy_kj_kg,
        "water_mass_kg": water_mass_kg,
        "steam_mass_capacity_kg": steam_mass_kg,
        "capacity_kwh_th": capacity_kwh_th,
        "capacity_mwh_th": capacity_mwh_th,
        "volumetric_kwh_th_per_m3": volumetric_kwh_per_m3,
    }


def receiver_air_inventory(
    volume_m3: float,
    p_bar_g: float,
    t_tank_k: float = DEFAULT_T_TANK_K,
    p_atm_bar: float = DEFAULT_P_ATM_BAR,
) -> dict[str, float]:
    """Compute exact isothermal ideal-gas compressed-air receiver inventory."""
    vol = _validate_finite_float(volume_m3, "volume_m3", min_value=0.0, strict_min=True)
    p_g = _validate_finite_float(p_bar_g, "p_bar_g", min_value=0.0)
    t_k = _validate_finite_float(t_tank_k, "t_tank_k", min_value=0.0, strict_min=True)
    p_atm = _validate_finite_float(
        p_atm_bar, "p_atm_bar", min_value=0.0, strict_min=True
    )

    p_abs_bar = p_g + p_atm
    kappa_nm3_per_bar = vol * (T_STD_K / (P_STD_BAR * t_k))
    v_std_nm3 = kappa_nm3_per_bar * p_abs_bar
    mass_kg = (p_abs_bar * 1.0e5 * vol) / (R_AIR_J_PER_KG_K * t_k)
    return {
        "volume_m3": vol,
        "p_bar_g": p_g,
        "p_abs_bar": p_abs_bar,
        "t_tank_k": t_k,
        "kappa_nm3_per_bar": kappa_nm3_per_bar,
        "v_std_nm3": v_std_nm3,
        "mass_kg": mass_kg,
    }


# ---------------------------------------------------------------------------
# Exact O(T log T) Two-Heap Convex Bellman DP (Piece-Consumption Slope Trick)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _StepConvexSpec:
    """Convex piecewise-linear stage cost F_t(delta) on [delta_min, delta_max].

    segments is a tuple of (width > 0, slope) pairs ordered by non-decreasing slope,
    whose widths sum to (delta_max - delta_min).
    """

    delta_min: float
    delta_max: float
    segments: tuple[tuple[float, float], ...]
    gamma: float
    holding_cost: float
    state_min: float
    state_max: float


def _solve_convex_storage_dp(
    x_init: float,
    steps: Sequence[_StepConvexSpec],
) -> tuple[list[float], list[float]]:
    """Solve single-storage convex piecewise-linear LP in exact O(T log T) time.

    Problem:
      minimize   sum_{t=0}^{T-1} [ F_t(delta_t) + h_t * x_{t+1} ]
      subject to x_0 = x_init
                 x_{t+1} = gamma_t * x_t + delta_t   (gamma_t in (0, 1])
                 delta_min_t <= delta_t <= delta_max_t
                 state_min_t <= x_{t+1} <= state_max_t

    Uses a two-heap double-ended priority queue (min-heap + max-heap with lazy
    deletion) maintaining the exact derivative pieces of the Bellman cost-to-go
    V_t(x), tracking each segment's consumed fraction directly during left-trims
    and terminal minimization. Returns (states[0..T], deltas[0..T-1]).
    """
    horizon = len(steps)
    if horizon == 0:
        return [x_init], []

    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []
    active_w: dict[int, float] = {}
    active_s: dict[int, float] = {}
    remaining_frac: dict[int, float] = {}
    used_frac: list[float] = []
    step_pieces: list[list[tuple[int, float]]] = []

    next_pid = 0
    w_scale = 1.0
    s_scale = 1.0
    s_offset = 0.0
    dom_l = x_init
    dom_r = x_init

    def _rebuild_heaps() -> None:
        min_heap.clear()
        max_heap.clear()
        for pid, raw_s in active_s.items():
            min_heap.append((raw_s, pid))
            max_heap.append((-raw_s, pid))
        heapq.heapify(min_heap)
        heapq.heapify(max_heap)

    def _renormalize() -> None:
        nonlocal w_scale, s_scale, s_offset
        for pid in list(active_w):
            active_w[pid] *= w_scale
            active_s[pid] = s_scale * active_s[pid] + s_offset
        w_scale = 1.0
        s_scale = 1.0
        s_offset = 0.0
        _rebuild_heaps()

    def _maybe_compact_heaps() -> None:
        if (
            len(min_heap) > 4 * len(active_w) + 128
            or len(max_heap) > 4 * len(active_w) + 128
        ):
            _rebuild_heaps()

    def _trim_from_heap(need: float, *, from_left: bool) -> None:
        heap = min_heap if from_left else max_heap
        rem = need
        while rem > 0.0 and heap:
            _, pid = heap[0]
            raw_avail = active_w.get(pid)
            if raw_avail is None:
                heapq.heappop(heap)
                continue
            avail = raw_avail * w_scale
            if avail <= rem + 1.0e-15 * max(1.0, avail, rem):
                heapq.heappop(heap)
                if from_left:
                    used_frac[pid] += remaining_frac[pid]
                rem = max(0.0, rem - avail)
                del active_w[pid]
                del active_s[pid]
                del remaining_frac[pid]
            else:
                raw_take = rem / w_scale
                take_frac = remaining_frac[pid] * (raw_take / raw_avail)
                if from_left:
                    used_frac[pid] += take_frac
                remaining_frac[pid] -= take_frac
                active_w[pid] = raw_avail - raw_take
                rem = 0.0
        _maybe_compact_heaps()

    for t, spec in enumerate(steps):
        gamma = spec.gamma
        # 1. Scale existing Bellman derivative by decay factor gamma in (0, 1]
        if not active_w:
            w_scale = 1.0
            s_scale = 1.0
            s_offset = 0.0
        if gamma != 1.0:
            dom_l *= gamma
            dom_r *= gamma
            if active_w:
                w_scale *= gamma
                s_scale /= gamma
                s_offset /= gamma
                if (
                    w_scale < _RENORM_LO
                    or s_scale > _RENORM_HI
                    or abs(s_offset) > _RENORM_HI
                ):
                    _renormalize()

        # 2. Infimal convolution with stage cost F_t(delta_t)
        dom_l += spec.delta_min
        dom_r += spec.delta_max
        pieces_t: list[tuple[int, float]] = []
        for seg_w, seg_s in spec.segments:
            if seg_w <= 0.0:
                continue
            if active_w and abs(s_offset) > _RENORM_HI * max(1.0e-9, abs(seg_s)):
                _renormalize()
            raw_s = (seg_s - s_offset) / s_scale
            raw_w = seg_w / w_scale
            pid = next_pid
            next_pid += 1
            active_w[pid] = raw_w
            active_s[pid] = raw_s
            remaining_frac[pid] = 1.0
            used_frac.append(0.0)
            heapq.heappush(min_heap, (raw_s, pid))
            heapq.heappush(max_heap, (-raw_s, pid))
            pieces_t.append((pid, seg_w))
        step_pieces.append(pieces_t)

        # 3. Add linear post-transition state holding cost h_t * x_{t+1}
        if spec.holding_cost != 0.0:
            s_offset += spec.holding_cost
            if abs(s_offset) > _RENORM_HI:
                _renormalize()

        # 4. Clamp feasible domain [dom_l, dom_r] to state box [state_min, state_max]
        box_lo = spec.state_min
        box_hi = spec.state_max
        tol = _SOLVER_TOL * max(1.0, abs(box_lo), abs(box_hi), dom_r - dom_l)
        if dom_r < box_lo - tol or dom_l > box_hi + tol:
            raise ValueError(
                f"Infeasible storage schedule at step {t}: reachable "
                f"[{dom_l:.6g}, {dom_r:.6g}] outside bounds [{box_lo:.6g}, {box_hi:.6g}]"
            )
        if dom_l < box_lo:
            trim_w = min(box_lo - dom_l, max(0.0, dom_r - dom_l))
            _trim_from_heap(trim_w, from_left=True)
            dom_l = box_lo
            if dom_r < dom_l:
                dom_r = dom_l
        if dom_r > box_hi:
            trim_w = min(dom_r - box_hi, max(0.0, dom_r - dom_l))
            _trim_from_heap(trim_w, from_left=False)
            dom_r = box_hi
            if dom_l > dom_r:
                dom_l = dom_r

    # 5. Terminal minimization: select all surviving pieces with true slope < 0
    while min_heap:
        raw_s, pid = heapq.heappop(min_heap)
        if pid not in active_w:
            continue
        true_s = s_scale * raw_s + s_offset
        if true_s < 0.0:
            used_frac[pid] += remaining_frac[pid]
            del active_w[pid]
            del active_s[pid]
            del remaining_frac[pid]
        else:
            break

    # 6. Exact primal trajectory reconstruction with sub-epsilon box clamping
    states: list[float] = [x_init]
    deltas: list[float] = []
    x_curr = x_init
    for t, spec in enumerate(steps):
        added = math.fsum(
            seg_w * min(max(used_frac[pid], 0.0), 1.0) for pid, seg_w in step_pieces[t]
        )
        delta = min(max(spec.delta_min + added, spec.delta_min), spec.delta_max)
        x_next = spec.gamma * x_curr + delta
        if x_next < spec.state_min:
            delta = min(
                max(spec.state_min - spec.gamma * x_curr, spec.delta_min),
                spec.delta_max,
            )
            x_next = spec.gamma * x_curr + delta
        elif x_next > spec.state_max:
            delta = min(
                max(spec.state_max - spec.gamma * x_curr, spec.delta_min),
                spec.delta_max,
            )
            x_next = spec.gamma * x_curr + delta
        deltas.append(delta)
        states.append(x_next)
        x_curr = x_next

    return states, deltas


# ---------------------------------------------------------------------------
# Compressed-Air Receiver Tank Flexibility
# ---------------------------------------------------------------------------


def _build_air_step_segments(
    delta_min: float,
    delta_max: float,
    base_slope: float,
    *,
    surcharge_delta_threshold: float | None,
    surcharge_slope_add: float,
) -> tuple[tuple[float, float], ...]:
    """Build 1- or 2-segment convex piecewise-linear cost segments in delta_t."""
    width = delta_max - delta_min
    if width <= 0.0:
        return ()
    if (
        surcharge_delta_threshold is None
        or surcharge_slope_add <= 0.0
        or surcharge_delta_threshold >= delta_max
    ):
        return ((width, base_slope),)
    if surcharge_delta_threshold <= delta_min:
        return ((width, base_slope + surcharge_slope_add),)
    return (
        (surcharge_delta_threshold - delta_min, base_slope),
        (delta_max - surcharge_delta_threshold, base_slope + surcharge_slope_add),
    )


def evaluate_compressed_air_flexibility(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate compressed-air receiver-tank pressure-band arbitrage flexibility.

    Models exact isothermal receiver mass/volume inventory, VSD or load/unload
    compressor part-load curves, linearized pressure-elevation power penalty,
    and linear artificial-demand leak scaling, comparing a constant-pressure
    baseline against the exact O(T log T) optimal flexible schedule.
    """
    cfg = _validate_mapping(params, "params")

    demand_nm3_min = _validate_float_series(
        cfg.get("demand_nm3_per_min"),
        "demand_nm3_per_min",
        min_value=0.0,
    )
    horizon = len(demand_nm3_min)
    prices_mwh = _validate_float_series(
        cfg.get("electricity_prices_eur_per_mwh"),
        "electricity_prices_eur_per_mwh",
        expected_len=horizon,
    )

    tank_vol = _validate_finite_float(
        cfg.get("tank_volume_m3"), "tank_volume_m3", min_value=0.0, strict_min=True
    )
    p_min = _validate_finite_float(cfg.get("p_min_bar_g"), "p_min_bar_g", min_value=0.0)
    p_max = _validate_finite_float(
        cfg.get("p_max_bar_g"), "p_max_bar_g", min_value=p_min, strict_min=True
    )
    t_tank_k = _validate_finite_float(
        cfg.get("t_tank_k", DEFAULT_T_TANK_K),
        "t_tank_k",
        min_value=0.0,
        strict_min=True,
    )
    p_atm = _validate_finite_float(
        cfg.get("p_atm_bar", DEFAULT_P_ATM_BAR),
        "p_atm_bar",
        min_value=0.0,
        strict_min=True,
    )

    raw_p_init = cfg.get("p_init_bar_g")
    raw_p_base = cfg.get("p_base_bar_g")
    if raw_p_init is None and raw_p_base is None:
        p_init = p_min
        p_base = p_min
    elif raw_p_init is None:
        p_base = _validate_finite_float(
            raw_p_base, "p_base_bar_g", min_value=p_min, max_value=p_max
        )
        p_init = p_base
    elif raw_p_base is None:
        p_init = _validate_finite_float(
            raw_p_init, "p_init_bar_g", min_value=p_min, max_value=p_max
        )
        p_base = p_init
    else:
        p_init = _validate_finite_float(
            raw_p_init, "p_init_bar_g", min_value=p_min, max_value=p_max
        )
        p_base = _validate_finite_float(
            raw_p_base, "p_base_bar_g", min_value=p_min, max_value=p_max
        )

    raw_p_ref = cfg.get("p_ref_bar_g")
    p_ref = (
        p_min
        if raw_p_ref is None
        else _validate_finite_float(raw_p_ref, "p_ref_bar_g", min_value=0.0)
    )

    comp_type = cfg.get("compressor_type", "vsd")
    if not isinstance(comp_type, str) or comp_type not in ("vsd", "load_unload"):
        raise ValueError("compressor_type must be 'vsd' or 'load_unload'")

    rated_power_kw = _validate_finite_float(
        cfg.get("rated_power_kw"), "rated_power_kw", min_value=0.0, strict_min=True
    )
    rated_flow = _validate_finite_float(
        cfg.get("rated_flow_nm3_per_min"),
        "rated_flow_nm3_per_min",
        min_value=0.0,
        strict_min=True,
    )

    raw_c0 = cfg.get("no_load_power_fraction")
    if raw_c0 is None:
        c0 = (
            DEFAULT_VSD_NO_LOAD_FRACTION
            if comp_type == "vsd"
            else DEFAULT_LOAD_UNLOAD_NO_LOAD_FRACTION
        )
    else:
        c0 = _validate_finite_float(
            raw_c0, "no_load_power_fraction", min_value=0.0, max_value=0.95
        )

    min_flow = _validate_finite_float(
        cfg.get("min_flow_nm3_per_min", 0.0),
        "min_flow_nm3_per_min",
        min_value=0.0,
        max_value=rated_flow,
    )
    k_p = _validate_finite_float(
        cfg.get("pressure_power_penalty_per_bar", DEFAULT_PRESSURE_PENALTY_PER_BAR),
        "pressure_power_penalty_per_bar",
        min_value=0.0,
    )
    q_leak_ref = _validate_finite_float(
        cfg.get("leak_rate_ref_nm3_per_min", 0.0),
        "leak_rate_ref_nm3_per_min",
        min_value=0.0,
    )
    dt_h = _validate_finite_float(
        cfg.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    enforce_terminal = _validate_bool(
        cfg.get("enforce_terminal_pressure", True), "enforce_terminal_pressure"
    )
    grid_ef_series = _validate_scalar_or_series(
        cfg.get("grid_emission_factor_kg_per_kwh", 0.0),
        "grid_emission_factor_kg_per_kwh",
        horizon,
        min_value=0.0,
    )
    carbon_price = _validate_finite_float(
        cfg.get("carbon_price_eur_per_tco2", 0.0),
        "carbon_price_eur_per_tco2",
        min_value=0.0,
    )
    raw_peak_thresh = cfg.get("peak_threshold_kw")
    peak_thresh_kw: float | None = (
        None
        if raw_peak_thresh is None
        else _validate_finite_float(raw_peak_thresh, "peak_threshold_kw", min_value=0.0)
    )
    peak_surcharge = _validate_finite_float(
        cfg.get("peak_surcharge_eur_per_kwh", 0.0),
        "peak_surcharge_eur_per_kwh",
        min_value=0.0,
    )

    # Receiver thermodynamics & linear leak dynamics
    inv_min = receiver_air_inventory(
        tank_vol, p_min, t_tank_k=t_tank_k, p_atm_bar=p_atm
    )
    kappa = inv_min["kappa_nm3_per_bar"]
    v_min = inv_min["v_std_nm3"]
    u_max = kappa * (p_max - p_min)
    u_init = kappa * (p_init - p_min)
    u_base = kappa * (p_base - p_min)

    p_ref_abs = p_ref + p_atm
    q_leak_min = q_leak_ref * ((p_min + p_atm) / p_ref_abs)
    q_leak_base = q_leak_ref * ((p_base + p_atm) / p_ref_abs)
    leak_slope_per_nm3 = q_leak_ref / (kappa * p_ref_abs)
    alpha_leak = 60.0 * dt_h * leak_slope_per_nm3
    gamma_air = 1.0 / (1.0 + alpha_leak)

    # Compressor specific-power curve at p_ref
    p_no_load_kw = c0 * rated_power_kw
    e_spec = (1.0 - c0) * (rated_power_kw / rated_flow)
    rated_spec = rated_power_kw / rated_flow

    # Per-step effective electricity price [EUR/kWh] and pressure-penalty coefficient
    eff_prices_kwh: list[float] = [
        (prices_mwh[t] * 1.0e-3) + (grid_ef_series[t] * 1.0e-3 * carbon_price)
        for t in range(horizon)
    ]
    c_p_per_nm3: list[float] = []
    for t in range(horizon):
        q_nom = min(max(demand_nm3_min[t] + q_leak_base, min_flow), rated_flow)
        p0_nom = p_no_load_kw + e_spec * q_nom
        c_p_per_nm3.append(p0_nom * (k_p / kappa))

    def _eval_trajectory(u_traj: list[float], q_traj: list[float]) -> dict[str, Any]:
        p_traj = [p_min + u / kappa for u in u_traj]
        v_traj = [v_min + u for u in u_traj]
        m_traj = [v * RHO_AIR_STD_KG_PER_NM3 for v in v_traj]
        leaks: list[float] = []
        powers_lin: list[float] = []
        powers_exact: list[float] = []
        costs_lin: list[float] = []
        costs_exact: list[float] = []
        co2_steps: list[float] = []
        step_bal_errs: list[float] = []

        neumaier_kwh = _NeumaierAccumulator()
        neumaier_vol_net = _NeumaierAccumulator()

        for t in range(horizon):
            u_next = u_traj[t + 1]
            p_next = p_traj[t + 1]
            q_t = q_traj[t]
            q_lk = q_leak_min + leak_slope_per_nm3 * u_next
            leaks.append(q_lk)

            p0_q = p_no_load_kw + e_spec * q_t
            p_lin = p0_q + c_p_per_nm3[t] * (u_next + kappa * (p_min - p_ref))
            p_ex = p0_q * (1.0 + k_p * (p_next - p_ref))
            powers_lin.append(p_lin)
            powers_exact.append(p_ex)

            surcharge_kw = (
                max(0.0, p0_q - peak_thresh_kw)
                if peak_thresh_kw is not None and peak_surcharge > 0.0
                else 0.0
            )
            step_kwh_lin = p_lin * dt_h
            step_kwh_ex = p_ex * dt_h
            neumaier_kwh.add(step_kwh_lin)

            c_lin = (
                eff_prices_kwh[t] * step_kwh_lin + peak_surcharge * surcharge_kw * dt_h
            )
            c_ex = (
                eff_prices_kwh[t] * step_kwh_ex + peak_surcharge * surcharge_kw * dt_h
            )
            costs_lin.append(c_lin)
            costs_exact.append(c_ex)
            co2_steps.append(step_kwh_lin * grid_ef_series[t] * 1.0e-3)

            dv_flow = 60.0 * dt_h * (q_t - demand_nm3_min[t] - q_lk)
            neumaier_vol_net.add(dv_flow)
            step_bal_errs.append(abs((v_traj[t + 1] - v_traj[t]) - dv_flow))

        total_kwh_lin = math.fsum(p * dt_h for p in powers_lin)
        total_kwh_ex = math.fsum(p * dt_h for p in powers_exact)
        total_cost_lin = math.fsum(costs_lin)
        total_cost_ex = math.fsum(costs_exact)
        total_co2 = math.fsum(co2_steps)
        total_comp_nm3 = math.fsum(60.0 * dt_h * q for q in q_traj)
        total_dem_nm3 = math.fsum(60.0 * dt_h * d for d in demand_nm3_min)
        total_leak_nm3 = math.fsum(60.0 * dt_h * lk for lk in leaks)
        vol_bal_err = abs(
            (v_traj[-1] - v_traj[0]) - (total_comp_nm3 - total_dem_nm3 - total_leak_nm3)
        )
        mass_bal_err = vol_bal_err * RHO_AIR_STD_KG_PER_NM3

        return {
            "total_cost_eur": total_cost_lin,
            "exact_nonlinear_total_cost_eur": total_cost_ex,
            "total_electricity_kwh": total_kwh_lin,
            "exact_nonlinear_electricity_kwh": total_kwh_ex,
            "total_co2_tonnes": total_co2,
            "peak_power_kw": max(powers_lin),
            "total_compressor_air_nm3": total_comp_nm3,
            "total_demand_air_nm3": total_dem_nm3,
            "total_leak_air_nm3": total_leak_nm3,
            "mean_pressure_bar_g": math.fsum(p_traj[1:]) / horizon,
            "min_pressure_bar_g": min(p_traj),
            "max_pressure_bar_g": max(p_traj),
            "terminal_pressure_bar_g": p_traj[-1],
            "pressure_bar_g": p_traj,
            "inventory_nm3": v_traj,
            "inventory_kg": m_traj,
            "compressor_flow_nm3_per_min": q_traj,
            "leak_flow_nm3_per_min": leaks,
            "power_kw": powers_lin,
            "exact_nonlinear_power_kw": powers_exact,
            "step_cost_eur": costs_lin,
            "_vol_bal_err": vol_bal_err,
            "_mass_bal_err": mass_bal_err,
            "_max_step_bal_err": max(step_bal_errs),
            "_energy_sum_err": abs(total_kwh_lin - neumaier_kwh.total),
            "_vol_neumaier_err": abs((v_traj[-1] - v_traj[0]) - neumaier_vol_net.total),
        }

    # Build and solve exact O(T log T) convex Bellman DP for flexible schedule
    dp_steps: list[_StepConvexSpec] = []
    q_surcharge_thresh: float | None = None
    if peak_thresh_kw is not None and peak_surcharge > 0.0 and e_spec > 0.0:
        q_surcharge_thresh = (peak_thresh_kw - p_no_load_kw) / e_spec

    for t in range(horizon):
        base_load = demand_nm3_min[t] + q_leak_min
        delta_min = gamma_air * 60.0 * dt_h * (min_flow - base_load)
        delta_max = gamma_air * 60.0 * dt_h * (rated_flow - base_load)
        slope_base = (eff_prices_kwh[t] * e_spec) / (60.0 * gamma_air)
        if q_surcharge_thresh is not None:
            surcharge_delta_th: float | None = (
                gamma_air * 60.0 * dt_h * (q_surcharge_thresh - base_load)
            )
            surcharge_slope_add = (peak_surcharge * e_spec) / (60.0 * gamma_air)
        else:
            surcharge_delta_th = None
            surcharge_slope_add = 0.0

        segs = _build_air_step_segments(
            delta_min,
            delta_max,
            slope_base,
            surcharge_delta_threshold=surcharge_delta_th,
            surcharge_slope_add=surcharge_slope_add,
        )
        is_last = t == horizon - 1
        s_lo = u_init if (is_last and enforce_terminal) else 0.0
        s_hi = u_init if (is_last and enforce_terminal) else u_max
        dp_steps.append(
            _StepConvexSpec(
                delta_min=delta_min,
                delta_max=delta_max,
                segments=segs,
                gamma=gamma_air,
                holding_cost=eff_prices_kwh[t] * dt_h * c_p_per_nm3[t],
                state_min=s_lo,
                state_max=s_hi,
            )
        )

    flex_u, flex_deltas = _solve_convex_storage_dp(u_init, dp_steps)
    flex_q: list[float] = [
        min(
            max(
                demand_nm3_min[t]
                + q_leak_min
                + flex_deltas[t] / (60.0 * dt_h * gamma_air),
                min_flow,
            ),
            rated_flow,
        )
        for t in range(horizon)
    ]

    # Build physically valid constant-pressure baseline trajectory.
    # Backward feasible envelope [u_floor, u_ceil] ensures that if peak demand or
    # p_init != p_base constrains step t, baseline pre-pressurizes minimally to
    # respect [0, u_max] and enforce_terminal_pressure without violating LP bounds.
    tol_u = _SOLVER_TOL * max(1.0, u_max)
    u_floor: list[float] = [0.0] * (horizon + 1)
    u_ceil: list[float] = [u_max] * (horizon + 1)
    if enforce_terminal:
        u_floor[horizon] = u_init
        u_ceil[horizon] = u_init
    base_feasible = True
    for t in range(horizon - 1, -1, -1):
        spec_t = dp_steps[t]
        lo_t = max(0.0, (u_floor[t + 1] - spec_t.delta_max) / gamma_air)
        hi_t = min(u_max, (u_ceil[t + 1] - spec_t.delta_min) / gamma_air)
        if lo_t > hi_t + tol_u:
            base_feasible = False
            break
        u_floor[t] = min(lo_t, hi_t)
        u_ceil[t] = max(lo_t, hi_t)
    if u_init < u_floor[0] - tol_u or u_init > u_ceil[0] + tol_u:
        base_feasible = False

    base_u: list[float] = [u_init]
    base_q: list[float] = []
    if base_feasible:
        u_curr = u_init
        for t in range(horizon):
            raw_target_u = u_init if (t == horizon - 1 and enforce_terminal) else u_base
            target_u = min(max(raw_target_u, u_floor[t + 1]), u_ceil[t + 1])
            req_q = (
                demand_nm3_min[t]
                + q_leak_min
                + ((1.0 + alpha_leak) * target_u - u_curr) / (60.0 * dt_h)
            )
            q_clamped = min(max(req_q, min_flow), rated_flow)
            u_next = gamma_air * (
                u_curr + 60.0 * dt_h * (q_clamped - demand_nm3_min[t] - q_leak_min)
            )
            if u_next < -tol_u or u_next > u_max + tol_u:
                base_feasible = False
            u_next = min(max(u_next, 0.0), u_max)
            base_q.append(q_clamped)
            base_u.append(u_next)
            u_curr = u_next
        if enforce_terminal and abs(base_u[-1] - u_init) > tol_u:
            base_feasible = False

    if not base_feasible:
        raise ValueError(
            "Baseline constant-pressure schedule is infeasible for given compressor "
            "capacity and demand/leak profile"
        )

    base_res = _eval_trajectory(base_u, base_q)
    flex_res = _eval_trajectory(flex_u, flex_q)

    savings_eur = base_res["total_cost_eur"] - flex_res["total_cost_eur"]
    base_cost_abs = abs(base_res["total_cost_eur"])
    savings_pct = (
        (100.0 * savings_eur / base_cost_abs) if base_cost_abs > 1.0e-12 else 0.0
    )
    peak_shaved = base_res["peak_power_kw"] - flex_res["peak_power_kw"]
    peak_shaved_pct = (
        100.0 * peak_shaved / base_res["peak_power_kw"]
        if base_res["peak_power_kw"] > 1.0e-12
        else 0.0
    )

    conservation = {
        "baseline_air_volume_balance_error_nm3": base_res["_vol_bal_err"],
        "flexible_air_volume_balance_error_nm3": flex_res["_vol_bal_err"],
        "flexible_air_mass_balance_error_kg": flex_res["_mass_bal_err"],
        "flexible_energy_sum_error_kwh": flex_res["_energy_sum_err"],
        "flexible_volume_neumaier_error_nm3": flex_res["_vol_neumaier_err"],
        "max_step_balance_error_nm3": flex_res["_max_step_bal_err"],
    }

    for k in (
        "_vol_bal_err",
        "_mass_bal_err",
        "_max_step_bal_err",
        "_energy_sum_err",
        "_vol_neumaier_err",
    ):
        del base_res[k]
        del flex_res[k]

    return {
        "status": "optimal",
        "compressor_type": comp_type,
        "parameters": {
            "tank_volume_m3": tank_vol,
            "p_min_bar_g": p_min,
            "p_max_bar_g": p_max,
            "p_init_bar_g": p_init,
            "p_base_bar_g": p_base,
            "p_ref_bar_g": p_ref,
            "t_tank_k": t_tank_k,
            "p_atm_bar": p_atm,
            "kappa_nm3_per_bar": kappa,
            "usable_storage_nm3": u_max,
            "usable_storage_kg": u_max * RHO_AIR_STD_KG_PER_NM3,
            "rated_power_kw": rated_power_kw,
            "rated_flow_nm3_per_min": rated_flow,
            "no_load_power_fraction": c0,
            "marginal_specific_power_kw_per_nm3_min": e_spec,
            "rated_specific_power_kw_per_nm3_min": rated_spec,
            "pressure_power_penalty_per_bar": k_p,
            "leak_rate_ref_nm3_per_min": q_leak_ref,
            "leak_decay_factor": gamma_air,
            "dt_hours": dt_h,
            "enforce_terminal_pressure": enforce_terminal,
        },
        "baseline": base_res,
        "flexible": flex_res,
        "savings": {
            "cost_savings_eur": savings_eur,
            "cost_savings_pct": savings_pct,
            "electricity_delta_kwh": (
                base_res["total_electricity_kwh"] - flex_res["total_electricity_kwh"]
            ),
            "co2_avoided_tonnes": (
                base_res["total_co2_tonnes"] - flex_res["total_co2_tonnes"]
            ),
            "peak_kw_shaved": peak_shaved,
            "peak_kw_shaved_pct": peak_shaved_pct,
        },
        "conservation": conservation,
    }


# ---------------------------------------------------------------------------
# Process Steam Header & Ruths Steam Accumulator Flexibility
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _SteamStepModel:
    """Exact per-step convex boiler + accumulator cost mapping."""

    net_demand_kwh: float
    c1: float
    m1: float
    c2: float
    m2: float
    eb_is_first: bool
    c_max: float
    d_max: float
    eta_c: float
    eta_d: float
    delta_min: float
    delta_max: float
    segments: tuple[tuple[float, float], ...]


def _boiler_cost(s: float, c1: float, m1: float, c2: float) -> float:
    if s <= m1:
        return c1 * s
    return c1 * m1 + c2 * (s - m1)


def _s_lo(delta: float, net_demand: float, eta_c: float, eta_d: float) -> float:
    if delta <= 0.0:
        return net_demand + eta_d * delta
    return net_demand + delta / eta_c


def _s_hi(
    delta: float,
    net_demand: float,
    c_max: float,
    d_max: float,
    eta_c: float,
    eta_d: float,
) -> float:
    c_hi = min(c_max, (delta + d_max / eta_d) / eta_c)
    return net_demand + (1.0 - eta_c * eta_d) * c_hi + eta_d * delta


def _invert_s_lo(
    target_s: float, net_demand: float, eta_c: float, eta_d: float
) -> float:
    diff = target_s - net_demand
    if diff <= 0.0:
        return diff / eta_d
    return diff * eta_c


def _invert_s_hi(
    target_s: float,
    net_demand: float,
    c_max: float,
    d_max: float,
    eta_c: float,
    eta_d: float,
) -> float:
    kink_delta = eta_c * c_max - d_max / eta_d
    s_at_kink = _s_hi(kink_delta, net_demand, c_max, d_max, eta_c, eta_d)
    if target_s <= s_at_kink:
        # s_hi(delta) = net_demand + (1 - eta_c*eta_d)*(delta + d_max/eta_d)/eta_c + eta_d*delta
        #             = net_demand + delta/eta_c + (1 - eta_c*eta_d)*d_max/(eta_c*eta_d)
        const_term = net_demand + (1.0 - eta_c * eta_d) * (d_max / (eta_c * eta_d))
        return (target_s - const_term) * eta_c
    # s_hi(delta) = net_demand + (1 - eta_c*eta_d)*c_max + eta_d*delta
    const_term = net_demand + (1.0 - eta_c * eta_d) * c_max
    return (target_s - const_term) / eta_d


def _optimal_steam_supply(
    delta: float,
    net_demand: float,
    c1: float,
    m1: float,
    c2: float,
    m_tot: float,
    c_max: float,
    d_max: float,
    eta_c: float,
    eta_d: float,
) -> float:
    lo = max(0.0, _s_lo(delta, net_demand, eta_c, eta_d))
    hi = min(m_tot, _s_hi(delta, net_demand, c_max, d_max, eta_c, eta_d))
    if lo > hi:
        return 0.5 * (lo + hi)
    if c1 >= 0.0:
        return lo
    if c2 >= 0.0:
        return min(max(m1, lo), hi)
    return hi


def _build_steam_step_model(
    net_demand_kwh: float,
    c_eb: float,
    m_eb: float,
    c_gb: float,
    m_gb: float,
    c_max: float,
    d_max: float,
    eta_c: float,
    eta_d: float,
) -> _SteamStepModel:
    """Construct exact convex piecewise-linear F_t(delta) for hybrid boilers + accumulator."""
    if c_eb <= c_gb:
        c1, m1, c2, m2, eb_first = c_eb, m_eb, c_gb, m_gb, True
    else:
        c1, m1, c2, m2, eb_first = c_gb, m_gb, c_eb, m_eb, False
    m_tot = m1 + m2

    # Feasible delta interval from rate limits AND 0 <= s <= m_tot
    d_rate_min = -d_max / eta_d
    d_rate_max = eta_c * c_max
    d_supply_min = _invert_s_hi(0.0, net_demand_kwh, c_max, d_max, eta_c, eta_d)
    d_supply_max = _invert_s_lo(m_tot, net_demand_kwh, eta_c, eta_d)

    delta_min = max(d_rate_min, d_supply_min)
    delta_max = min(d_rate_max, d_supply_max)
    tol = _SOLVER_TOL * max(1.0, abs(net_demand_kwh), m_tot, c_max, d_max)
    if delta_min > delta_max + tol:
        raise ValueError(
            "Infeasible steam dispatch: net steam demand cannot be met within boiler "
            "and accumulator discharge limits"
        )
    if delta_min > delta_max:
        mid = 0.5 * (delta_min + delta_max)
        delta_min = mid
        delta_max = mid

    # Exact candidate breakpoints of F_t(delta) = B_t(s*(delta))
    raw_pts: list[float] = [
        delta_min,
        delta_max,
        0.0,
        eta_c * c_max - d_max / eta_d,
        _invert_s_lo(0.0, net_demand_kwh, eta_c, eta_d),
        _invert_s_lo(m1, net_demand_kwh, eta_c, eta_d),
        _invert_s_lo(m_tot, net_demand_kwh, eta_c, eta_d),
        _invert_s_hi(0.0, net_demand_kwh, c_max, d_max, eta_c, eta_d),
        _invert_s_hi(m1, net_demand_kwh, c_max, d_max, eta_c, eta_d),
        _invert_s_hi(m_tot, net_demand_kwh, c_max, d_max, eta_c, eta_d),
    ]
    clipped = sorted(
        p for p in raw_pts if delta_min - 1.0e-12 <= p <= delta_max + 1.0e-12
    )
    pts: list[float] = []
    for p in clipped:
        p_c = min(max(p, delta_min), delta_max)
        if not pts or (p_c - pts[-1]) > 1.0e-11 * max(1.0, delta_max - delta_min):
            pts.append(p_c)
    if pts and pts[-1] < delta_max:
        pts[-1] = delta_max

    vals = [
        _boiler_cost(
            _optimal_steam_supply(
                p, net_demand_kwh, c1, m1, c2, m_tot, c_max, d_max, eta_c, eta_d
            ),
            c1,
            m1,
            c2,
        )
        for p in pts
    ]

    merged: list[tuple[float, float]] = []
    for idx in range(len(pts) - 1):
        w = pts[idx + 1] - pts[idx]
        if w <= 0.0:
            continue
        slope = (vals[idx + 1] - vals[idx]) / w
        if merged and abs(slope - merged[-1][1]) <= 1.0e-12 * max(1.0, abs(slope)):
            prev_w, prev_s = merged[-1]
            merged[-1] = (prev_w + w, prev_s)
        else:
            # Guard against sub-1e-13 numerical non-monotonicity
            if merged and slope < merged[-1][1]:
                slope = merged[-1][1]
            merged.append((w, slope))

    return _SteamStepModel(
        net_demand_kwh=net_demand_kwh,
        c1=c1,
        m1=m1,
        c2=c2,
        m2=m2,
        eb_is_first=eb_first,
        c_max=c_max,
        d_max=d_max,
        eta_c=eta_c,
        eta_d=eta_d,
        delta_min=delta_min,
        delta_max=delta_max,
        segments=tuple(merged),
    )


def _recover_steam_step_dispatch(
    model: _SteamStepModel,
    delta: float,
) -> tuple[float, float, float, float]:
    """Recover exact (charge_kwh, discharge_kwh, eb_th_kwh, gb_th_kwh) from delta."""
    m_tot = model.m1 + model.m2
    s_opt = _optimal_steam_supply(
        delta,
        model.net_demand_kwh,
        model.c1,
        model.m1,
        model.c2,
        m_tot,
        model.c_max,
        model.d_max,
        model.eta_c,
        model.eta_d,
    )
    loss_coeff = 1.0 - model.eta_c * model.eta_d
    if loss_coeff > 1.0e-12:
        c_lo = max(0.0, delta / model.eta_c)
        c_hi = min(model.c_max, (delta + model.d_max / model.eta_d) / model.eta_c)
        c_raw = (s_opt - model.net_demand_kwh - model.eta_d * delta) / loss_coeff
        c_kwh = min(max(c_raw, c_lo), c_hi)
        d_kwh = min(max(model.eta_d * (model.eta_c * c_kwh - delta), 0.0), model.d_max)
    else:
        c_kwh = min(max(delta / model.eta_c, 0.0), model.c_max)
        d_kwh = min(max(-model.eta_d * delta, 0.0), model.d_max)

    s_actual = min(max(model.net_demand_kwh + c_kwh - d_kwh, 0.0), m_tot)
    first_kwh = min(s_actual, model.m1)
    second_kwh = max(0.0, s_actual - model.m1)
    if model.eb_is_first:
        eb_kwh, gb_kwh = first_kwh, second_kwh
    else:
        gb_kwh, eb_kwh = first_kwh, second_kwh
    return c_kwh, d_kwh, eb_kwh, gb_kwh


def evaluate_steam_header_flexibility(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate process steam header & Ruths steam accumulator flexibility.

    Models analytical IAPWS-95/97 saturated-steam accumulator capacity,
    optional flash-steam cascade recovery, standby thermal vessel heat loss,
    and exact O(T log T) convex Bellman DP scheduling across electric boiler,
    natural gas boiler, and Ruths accumulator.
    """
    cfg = _validate_mapping(params, "params")

    demand_kw = _validate_float_series(
        cfg.get("steam_demand_kw_th"),
        "steam_demand_kw_th",
        min_value=0.0,
    )
    horizon = len(demand_kw)
    elec_prices_mwh = _validate_float_series(
        cfg.get("electricity_prices_eur_per_mwh"),
        "electricity_prices_eur_per_mwh",
        expected_len=horizon,
    )
    gas_prices_mwh = _validate_scalar_or_series(
        cfg.get("gas_price_eur_per_mwh"),
        "gas_price_eur_per_mwh",
        horizon,
        min_value=0.0,
    )

    p_eb_max = _validate_finite_float(
        cfg.get("p_eb_max_kw_th", 0.0), "p_eb_max_kw_th", min_value=0.0
    )
    eta_eb = _validate_finite_float(
        cfg.get("eta_eb", 0.99), "eta_eb", min_value=0.0, max_value=1.0, strict_min=True
    )
    p_gb_max = _validate_finite_float(
        cfg.get("p_gb_max_kw_th", 0.0), "p_gb_max_kw_th", min_value=0.0
    )
    eta_gb = _validate_finite_float(
        cfg.get("eta_gb", 0.90), "eta_gb", min_value=0.0, max_value=1.0, strict_min=True
    )
    if p_eb_max + p_gb_max <= 0.0 and max(demand_kw) > 0.0:
        raise ValueError("At least one of p_eb_max_kw_th or p_gb_max_kw_th must be > 0")

    ets_prices = _validate_scalar_or_series(
        cfg.get("ets_carbon_price_eur_per_tco2", 0.0),
        "ets_carbon_price_eur_per_tco2",
        horizon,
        min_value=0.0,
    )
    gas_ef = _validate_finite_float(
        cfg.get(
            "gas_emission_factor_kg_per_kwh", DEFAULT_GAS_EMISSION_FACTOR_KG_PER_KWH
        ),
        "gas_emission_factor_kg_per_kwh",
        min_value=0.0,
    )
    grid_ef = _validate_scalar_or_series(
        cfg.get(
            "grid_emission_factor_kg_per_kwh", DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH
        ),
        "grid_emission_factor_kg_per_kwh",
        horizon,
        min_value=0.0,
    )
    grid_carbon_price = _validate_finite_float(
        cfg.get("grid_carbon_price_eur_per_tco2", 0.0),
        "grid_carbon_price_eur_per_tco2",
        min_value=0.0,
    )

    acc_vol = _validate_finite_float(
        cfg.get("accumulator_volume_m3", 0.0), "accumulator_volume_m3", min_value=0.0
    )
    p_steam_min = _validate_steam_pressure(
        cfg.get("p_steam_min_bar", 5.0), "p_steam_min_bar"
    )
    p_steam_max = _validate_steam_pressure(
        cfg.get("p_steam_max_bar", 15.0), "p_steam_max_bar"
    )
    fill_frac = _validate_finite_float(
        cfg.get("fill_frac", 0.85),
        "fill_frac",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    initial_soc = _validate_finite_float(
        cfg.get("initial_soc", 0.5), "initial_soc", min_value=0.0, max_value=1.0
    )
    dt_h = _validate_finite_float(
        cfg.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    eta_c = _validate_finite_float(
        cfg.get("eta_charge", 1.0),
        "eta_charge",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_d = _validate_finite_float(
        cfg.get("eta_discharge", 1.0),
        "eta_discharge",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    standby_loss_h = _validate_finite_float(
        cfg.get("standby_loss_per_h", 0.005), "standby_loss_per_h", min_value=0.0
    )
    enforce_terminal = _validate_bool(
        cfg.get("enforce_terminal_state", True), "enforce_terminal_state"
    )
    baseline_mode = cfg.get("baseline_mode", "gas_only")
    if not isinstance(baseline_mode, str) or baseline_mode not in (
        "gas_only",
        "no_accumulator",
    ):
        raise ValueError("baseline_mode must be 'gas_only' or 'no_accumulator'")

    # Ruths steam accumulator thermodynamics
    acc_spec = ruths_accumulator_capacity(
        acc_vol, p_steam_min, p_steam_max, fill_frac=fill_frac
    )
    e_max_kwh = acc_spec["capacity_kwh_th"]
    e_init_kwh = initial_soc * e_max_kwh
    gamma_th = math.exp(-standby_loss_h * dt_h)

    raw_p_chg = cfg.get("max_charge_kw_th")
    raw_p_dis = cfg.get("max_discharge_kw_th")
    p_chg_max = (
        (p_eb_max + p_gb_max)
        if raw_p_chg is None
        else _validate_finite_float(raw_p_chg, "max_charge_kw_th", min_value=0.0)
    )
    p_dis_max = (
        max(max(demand_kw), e_max_kwh / dt_h)
        if raw_p_dis is None
        else _validate_finite_float(raw_p_dis, "max_discharge_kw_th", min_value=0.0)
    )
    if e_max_kwh == 0.0:
        p_chg_max = 0.0
        p_dis_max = 0.0

    # Optional flash-steam cascade recovery
    flash_flow_kg_h = _validate_scalar_or_series(
        cfg.get("flash_condensate_flow_kg_per_h", 0.0),
        "flash_condensate_flow_kg_per_h",
        horizon,
        min_value=0.0,
    )
    raw_flash_hi = cfg.get("flash_p_high_bar")
    raw_flash_lo = cfg.get("flash_p_low_bar")
    flash_p_hi = (
        p_steam_max
        if raw_flash_hi is None
        else _validate_steam_pressure(raw_flash_hi, "flash_p_high_bar")
    )
    flash_p_lo = (
        p_steam_min
        if raw_flash_lo is None
        else _validate_steam_pressure(raw_flash_lo, "flash_p_low_bar")
    )
    f_flash = flash_steam_fraction(flash_p_hi, flash_p_lo)
    h_fg_flash_lo = h_fg_kj_kg(flash_p_lo)
    flash_recovery_kw: list[float] = [
        min(demand_kw[t], (flash_flow_kg_h[t] * f_flash * h_fg_flash_lo) / 3600.0)
        for t in range(horizon)
    ]
    net_demand_kw: list[float] = [
        demand_kw[t] - flash_recovery_kw[t] for t in range(horizon)
    ]

    # Per-step marginal thermal costs [EUR/kWh_th]
    c_eb_series: list[float] = [
        (elec_prices_mwh[t] * 1.0e-3 + grid_ef[t] * 1.0e-3 * grid_carbon_price) / eta_eb
        for t in range(horizon)
    ]
    c_gb_series: list[float] = [
        (gas_prices_mwh[t] * 1.0e-3 + gas_ef * 1.0e-3 * ets_prices[t]) / eta_gb
        for t in range(horizon)
    ]

    m_eb_kwh = p_eb_max * dt_h
    m_gb_kwh = p_gb_max * dt_h
    c_max_kwh = p_chg_max * dt_h
    d_max_kwh = p_dis_max * dt_h

    # Build step models and solve exact O(T log T) convex Bellman DP
    step_models: list[_SteamStepModel] = []
    dp_steps: list[_StepConvexSpec] = []
    for t in range(horizon):
        model = _build_steam_step_model(
            net_demand_kw[t] * dt_h,
            c_eb_series[t],
            m_eb_kwh,
            c_gb_series[t],
            m_gb_kwh,
            c_max_kwh,
            d_max_kwh,
            eta_c,
            eta_d,
        )
        step_models.append(model)
        is_last = t == horizon - 1
        s_lo = e_init_kwh if (is_last and enforce_terminal) else 0.0
        s_hi = e_init_kwh if (is_last and enforce_terminal) else e_max_kwh
        dp_steps.append(
            _StepConvexSpec(
                delta_min=model.delta_min,
                delta_max=model.delta_max,
                segments=model.segments,
                gamma=gamma_th,
                holding_cost=0.0,
                state_min=s_lo,
                state_max=s_hi,
            )
        )

    flex_e, flex_deltas = _solve_convex_storage_dp(e_init_kwh, dp_steps)
    flex_c: list[float] = []
    flex_d: list[float] = []
    flex_eb: list[float] = []
    flex_gb: list[float] = []
    for t in range(horizon):
        c_k, d_k, eb_k, gb_k = _recover_steam_step_dispatch(
            step_models[t], flex_deltas[t]
        )
        flex_c.append(c_k)
        flex_d.append(d_k)
        flex_eb.append(eb_k)
        flex_gb.append(gb_k)

    def _simulate_hold_baseline(*, prefer_merit_order: bool) -> dict[str, Any]:
        """Hold accumulator idle at e_init_kwh, respecting terminal state & LP bounds.

        Uses a backward feasible floor e_floor[t] when enforce_terminal=True so that
        if peak demand leaves insufficient boiler headroom for standby replenishment
        on step t, the baseline pre-charges minimally on earlier steps (or recovers
        on later steps) while keeping discharge = 0 and ending strictly at e_init_kwh.
        """
        m_tot_kwh = m_eb_kwh + m_gb_kwh
        tol_e = _SOLVER_TOL * max(1.0, e_max_kwh, m_tot_kwh)

        c_avail: list[float] = []
        for t in range(horizon):
            dem_t = net_demand_kw[t] * dt_h
            tol_s = _SOLVER_TOL * max(1.0, dem_t, m_tot_kwh)
            if dem_t > m_tot_kwh + tol_s:
                raise ValueError(
                    "Baseline steam schedule infeasible: demand exceeds combined boiler capacity"
                )
            headroom = max(0.0, m_tot_kwh - dem_t)
            c_avail.append(min(c_max_kwh, headroom) if e_max_kwh > 0.0 else 0.0)

        e_floor: list[float] = [0.0] * (horizon + 1)
        if enforce_terminal and e_max_kwh > 0.0:
            e_floor[horizon] = e_init_kwh
            for t in range(horizon - 1, -1, -1):
                req_prev = max(0.0, (e_floor[t + 1] - eta_c * c_avail[t]) / gamma_th)
                if req_prev > e_max_kwh + tol_e:
                    raise ValueError(
                        "Baseline steam schedule infeasible: cannot maintain terminal "
                        "accumulator state within boiler and charge limits"
                    )
                e_floor[t] = min(req_prev, e_max_kwh)
            if e_init_kwh < e_floor[0] - tol_e:
                raise ValueError(
                    "Baseline steam schedule infeasible: initial accumulator state "
                    "cannot reach terminal state without discharge"
                )

        e_traj = [e_init_kwh]
        c_traj: list[float] = []
        d_traj: list[float] = []
        eb_traj: list[float] = []
        gb_traj: list[float] = []
        e_curr = e_init_kwh
        for t in range(horizon):
            e_target_next = max(e_init_kwh, e_floor[t + 1]) if e_max_kwh > 0.0 else 0.0
            delta_req = max(0.0, e_target_next - gamma_th * e_curr)
            c_req = min(c_avail[t], delta_req / eta_c) if e_max_kwh > 0.0 else 0.0
            s_req = min(max(net_demand_kw[t] * dt_h + c_req, 0.0), m_tot_kwh)
            if prefer_merit_order and c_eb_series[t] <= c_gb_series[t]:
                eb_k = min(s_req, m_eb_kwh)
                gb_k = max(0.0, s_req - eb_k)
            else:
                gb_k = min(s_req, m_gb_kwh)
                eb_k = max(0.0, s_req - gb_k)
            e_next = min(max(gamma_th * e_curr + eta_c * c_req, 0.0), e_max_kwh)
            c_traj.append(c_req)
            d_traj.append(0.0)
            eb_traj.append(eb_k)
            gb_traj.append(gb_k)
            e_traj.append(e_next)
            e_curr = e_next

        if enforce_terminal and abs(e_traj[-1] - e_init_kwh) > tol_e:
            raise ValueError(
                "Baseline steam schedule infeasible: cannot reach terminal "
                "accumulator state within boiler and charge limits"
            )
        return _eval_steam_trajectory(e_traj, c_traj, d_traj, eb_traj, gb_traj)

    def _eval_steam_trajectory(
        e_traj: list[float],
        c_traj: list[float],
        d_traj: list[float],
        eb_th_kwh: list[float],
        gb_th_kwh: list[float],
    ) -> dict[str, Any]:
        eb_kw_th = [x / dt_h for x in eb_th_kwh]
        gb_kw_th = [x / dt_h for x in gb_th_kwh]
        elec_kw = [x / (dt_h * eta_eb) for x in eb_th_kwh]
        gas_kw = [x / (dt_h * eta_gb) for x in gb_th_kwh]
        chg_kw = [x / dt_h for x in c_traj]
        dis_kw = [x / dt_h for x in d_traj]
        standby_loss_kwh = [(1.0 - gamma_th) * e_traj[t] for t in range(horizon)]

        elec_cost_steps: list[float] = []
        gas_cost_steps: list[float] = []
        ets_cost_steps: list[float] = []
        total_cost_steps: list[float] = []
        elec_co2_steps: list[float] = []
        gas_co2_steps: list[float] = []
        header_errs: list[float] = []
        acc_errs: list[float] = []

        neumaier_th = _NeumaierAccumulator()

        for t in range(horizon):
            e_in_kwh = eb_th_kwh[t] / eta_eb
            g_in_kwh = gb_th_kwh[t] / eta_gb
            e_co2 = e_in_kwh * grid_ef[t] * 1.0e-3
            g_co2 = g_in_kwh * gas_ef * 1.0e-3
            e_cost = e_in_kwh * elec_prices_mwh[t] * 1.0e-3 + e_co2 * grid_carbon_price
            g_cost = g_in_kwh * gas_prices_mwh[t] * 1.0e-3
            ets_cost = g_co2 * ets_prices[t]

            elec_cost_steps.append(e_cost)
            gas_cost_steps.append(g_cost)
            ets_cost_steps.append(ets_cost)
            total_cost_steps.append(e_cost + g_cost + ets_cost)
            elec_co2_steps.append(e_co2)
            gas_co2_steps.append(g_co2)

            neumaier_th.add(eb_th_kwh[t] + gb_th_kwh[t])

            hdr_lhs = (
                eb_th_kwh[t]
                + gb_th_kwh[t]
                + flash_recovery_kw[t] * dt_h
                + d_traj[t]
                - c_traj[t]
            )
            header_errs.append(abs(hdr_lhs - demand_kw[t] * dt_h))
            acc_rhs = gamma_th * e_traj[t] + eta_c * c_traj[t] - d_traj[t] / eta_d
            acc_errs.append(abs(e_traj[t + 1] - acc_rhs))

        total_eb_th = math.fsum(eb_th_kwh)
        total_gb_th = math.fsum(gb_th_kwh)
        total_elec_kwh = total_eb_th / eta_eb
        total_gas_kwh = total_gb_th / eta_gb
        total_flash_kwh = math.fsum(q * dt_h for q in flash_recovery_kw)
        total_demand_kwh = math.fsum(q * dt_h for q in demand_kw)
        total_chg_kwh = math.fsum(c_traj)
        total_dis_kwh = math.fsum(d_traj)
        total_standby_kwh = math.fsum(standby_loss_kwh)
        total_chg_loss_kwh = math.fsum((1.0 - eta_c) * x for x in c_traj)
        total_dis_loss_kwh = math.fsum((1.0 / eta_d - 1.0) * x for x in d_traj)

        acc_bal_err = abs(
            (e_traj[-1] - e_traj[0])
            - (
                total_chg_kwh
                - total_dis_kwh
                - total_standby_kwh
                - total_chg_loss_kwh
                - total_dis_loss_kwh
            )
        )
        hdr_bal_err = abs(
            (
                total_eb_th
                + total_gb_th
                + total_flash_kwh
                + total_dis_kwh
                - total_chg_kwh
            )
            - total_demand_kwh
        )

        total_elec_co2 = math.fsum(elec_co2_steps)
        total_gas_co2 = math.fsum(gas_co2_steps)

        return {
            "total_cost_eur": math.fsum(total_cost_steps),
            "electricity_cost_eur": math.fsum(elec_cost_steps),
            "gas_cost_eur": math.fsum(gas_cost_steps),
            "ets_carbon_cost_eur": math.fsum(ets_cost_steps),
            "total_electric_boiler_kwh_th": total_eb_th,
            "total_gas_boiler_kwh_th": total_gb_th,
            "total_electricity_kwh": total_elec_kwh,
            "total_gas_fuel_kwh": total_gas_kwh,
            "total_flash_recovery_kwh_th": total_flash_kwh,
            "total_steam_demand_kwh_th": total_demand_kwh,
            "total_charge_kwh_th": total_chg_kwh,
            "total_discharge_kwh_th": total_dis_kwh,
            "total_standby_loss_kwh_th": total_standby_kwh,
            "total_co2_tonnes": total_elec_co2 + total_gas_co2,
            "electricity_co2_tonnes": total_elec_co2,
            "gas_co2_tonnes": total_gas_co2,
            "peak_electric_kw": max(elec_kw),
            "peak_gas_fuel_kw": max(gas_kw),
            "terminal_energy_kwh_th": e_traj[-1],
            "accumulator_energy_kwh_th": e_traj,
            "charge_kw_th": chg_kw,
            "discharge_kw_th": dis_kw,
            "electric_boiler_kw_th": eb_kw_th,
            "gas_boiler_kw_th": gb_kw_th,
            "electric_power_kw": elec_kw,
            "gas_fuel_kw": gas_kw,
            "flash_recovery_kw_th": list(flash_recovery_kw),
            "step_cost_eur": total_cost_steps,
            "_acc_bal_err": acc_bal_err,
            "_hdr_bal_err": hdr_bal_err,
            "_max_step_hdr_err": max(header_errs),
            "_max_step_acc_err": max(acc_errs),
            "_th_neumaier_err": abs((total_eb_th + total_gb_th) - neumaier_th.total),
        }

    flex_res = _eval_steam_trajectory(flex_e, flex_c, flex_d, flex_eb, flex_gb)
    hybrid_hold_res = _simulate_hold_baseline(prefer_merit_order=True)
    if baseline_mode == "gas_only":
        base_res = _simulate_hold_baseline(prefer_merit_order=False)
    else:
        base_res = dict(hybrid_hold_res)

    savings_eur = base_res["total_cost_eur"] - flex_res["total_cost_eur"]
    base_cost_abs = abs(base_res["total_cost_eur"])
    savings_pct = (
        (100.0 * savings_eur / base_cost_abs) if base_cost_abs > 1.0e-12 else 0.0
    )
    acc_arb_savings = hybrid_hold_res["total_cost_eur"] - flex_res["total_cost_eur"]

    conservation = {
        "flexible_header_energy_balance_error_kwh_th": flex_res["_hdr_bal_err"],
        "flexible_accumulator_balance_error_kwh_th": flex_res["_acc_bal_err"],
        "max_step_header_balance_error_kwh_th": flex_res["_max_step_hdr_err"],
        "max_step_accumulator_balance_error_kwh_th": flex_res["_max_step_acc_err"],
        "flexible_thermal_neumaier_error_kwh_th": flex_res["_th_neumaier_err"],
        "baseline_header_energy_balance_error_kwh_th": base_res["_hdr_bal_err"],
        "baseline_accumulator_balance_error_kwh_th": base_res["_acc_bal_err"],
    }

    for res_dict in (flex_res, base_res, hybrid_hold_res):
        for k in (
            "_acc_bal_err",
            "_hdr_bal_err",
            "_max_step_hdr_err",
            "_max_step_acc_err",
            "_th_neumaier_err",
        ):
            res_dict.pop(k, None)

    return {
        "status": "optimal",
        "baseline_mode": baseline_mode,
        "accumulator": acc_spec,
        "parameters": {
            "p_eb_max_kw_th": p_eb_max,
            "eta_eb": eta_eb,
            "p_gb_max_kw_th": p_gb_max,
            "eta_gb": eta_gb,
            "max_charge_kw_th": p_chg_max,
            "max_discharge_kw_th": p_dis_max,
            "eta_charge": eta_c,
            "eta_discharge": eta_d,
            "standby_loss_per_h": standby_loss_h,
            "step_retention_factor": gamma_th,
            "initial_soc": initial_soc,
            "initial_energy_kwh_th": e_init_kwh,
            "flash_p_high_bar": flash_p_hi,
            "flash_p_low_bar": flash_p_lo,
            "flash_steam_fraction": f_flash,
            "dt_hours": dt_h,
            "enforce_terminal_state": enforce_terminal,
        },
        "baseline": base_res,
        "no_accumulator_hybrid": {
            "total_cost_eur": hybrid_hold_res["total_cost_eur"],
            "total_co2_tonnes": hybrid_hold_res["total_co2_tonnes"],
            "peak_electric_kw": hybrid_hold_res["peak_electric_kw"],
            "total_electricity_kwh": hybrid_hold_res["total_electricity_kwh"],
            "total_gas_fuel_kwh": hybrid_hold_res["total_gas_fuel_kwh"],
        },
        "flexible": flex_res,
        "savings": {
            "cost_savings_eur": savings_eur,
            "cost_savings_pct": savings_pct,
            "accumulator_arbitrage_savings_eur": acc_arb_savings,
            "co2_avoided_tonnes": (
                base_res["total_co2_tonnes"] - flex_res["total_co2_tonnes"]
            ),
            "gas_fuel_displaced_kwh": (
                base_res["total_gas_fuel_kwh"] - flex_res["total_gas_fuel_kwh"]
            ),
            "peak_electric_kw_shaved": (
                base_res["peak_electric_kw"] - flex_res["peak_electric_kw"]
            ),
            "peak_electric_kw_shaved_vs_hybrid": (
                hybrid_hold_res["peak_electric_kw"] - flex_res["peak_electric_kw"]
            ),
        },
        "conservation": conservation,
    }


# ---------------------------------------------------------------------------
# Unified Coupled-Plant Entrypoint
# ---------------------------------------------------------------------------


def calculate_industrial_steam_air_flex(params: Mapping[str, Any]) -> dict[str, Any]:
    """Unified entrypoint for compressed-air, steam-header, or coupled industrial plant.

    Accepts a dict containing `compressed_air`, `steam_header`, or both, plus
    optional shared defaults (`electricity_prices_eur_per_mwh`, `dt_hours`,
    `grid_emission_factor_kg_per_kwh`). Never mutates caller inputs.
    """
    cfg = _validate_mapping(params, "params")
    raw_air = cfg.get("compressed_air")
    raw_steam = cfg.get("steam_header")
    if raw_air is None and raw_steam is None:
        raise ValueError(
            "At least one of 'compressed_air' or 'steam_header' must be provided"
        )

    shared_keys = (
        "electricity_prices_eur_per_mwh",
        "dt_hours",
        "grid_emission_factor_kg_per_kwh",
    )

    def _merge_shared(sub: Any, name: str) -> dict[str, Any]:
        sub_map = _validate_mapping(sub, name)
        merged: dict[str, Any] = dict(sub_map)
        for key in shared_keys:
            if key not in merged and key in cfg:
                merged[key] = cfg[key]
        return merged

    air_result: dict[str, Any] | None = None
    steam_result: dict[str, Any] | None = None

    if raw_air is not None:
        air_result = evaluate_compressed_air_flexibility(
            _merge_shared(raw_air, "compressed_air")
        )
    if raw_steam is not None:
        steam_result = evaluate_steam_header_flexibility(
            _merge_shared(raw_steam, "steam_header")
        )

    if air_result is not None and steam_result is not None:
        air_n = len(air_result["flexible"]["power_kw"])
        steam_n = len(steam_result["flexible"]["electric_power_kw"])
        if air_n != steam_n:
            raise ValueError(
                f"Coupled plant horizon mismatch: compressed_air has {air_n} steps, "
                f"steam_header has {steam_n} steps"
            )
        air_dt = float(air_result["parameters"]["dt_hours"])
        steam_dt = float(steam_result["parameters"]["dt_hours"])
        if abs(air_dt - steam_dt) > 1.0e-12:
            raise ValueError(
                f"Coupled plant dt_hours mismatch: compressed_air={air_dt}, "
                f"steam_header={steam_dt}"
            )
        mode = "coupled"
        base_elec_profile = [
            air_result["baseline"]["power_kw"][t]
            + steam_result["baseline"]["electric_power_kw"][t]
            for t in range(air_n)
        ]
        flex_elec_profile = [
            air_result["flexible"]["power_kw"][t]
            + steam_result["flexible"]["electric_power_kw"][t]
            for t in range(air_n)
        ]
        base_cost = (
            air_result["baseline"]["total_cost_eur"]
            + steam_result["baseline"]["total_cost_eur"]
        )
        flex_cost = (
            air_result["flexible"]["total_cost_eur"]
            + steam_result["flexible"]["total_cost_eur"]
        )
        base_elec_kwh = (
            air_result["baseline"]["total_electricity_kwh"]
            + steam_result["baseline"]["total_electricity_kwh"]
        )
        flex_elec_kwh = (
            air_result["flexible"]["total_electricity_kwh"]
            + steam_result["flexible"]["total_electricity_kwh"]
        )
        base_gas_kwh = float(steam_result["baseline"]["total_gas_fuel_kwh"])
        flex_gas_kwh = float(steam_result["flexible"]["total_gas_fuel_kwh"])
        base_co2 = (
            air_result["baseline"]["total_co2_tonnes"]
            + steam_result["baseline"]["total_co2_tonnes"]
        )
        flex_co2 = (
            air_result["flexible"]["total_co2_tonnes"]
            + steam_result["flexible"]["total_co2_tonnes"]
        )
    elif air_result is not None:
        mode = "compressed_air_only"
        base_elec_profile = list(air_result["baseline"]["power_kw"])
        flex_elec_profile = list(air_result["flexible"]["power_kw"])
        base_cost = float(air_result["baseline"]["total_cost_eur"])
        flex_cost = float(air_result["flexible"]["total_cost_eur"])
        base_elec_kwh = float(air_result["baseline"]["total_electricity_kwh"])
        flex_elec_kwh = float(air_result["flexible"]["total_electricity_kwh"])
        base_gas_kwh = 0.0
        flex_gas_kwh = 0.0
        base_co2 = float(air_result["baseline"]["total_co2_tonnes"])
        flex_co2 = float(air_result["flexible"]["total_co2_tonnes"])
    else:
        assert steam_result is not None
        mode = "steam_header_only"
        base_elec_profile = list(steam_result["baseline"]["electric_power_kw"])
        flex_elec_profile = list(steam_result["flexible"]["electric_power_kw"])
        base_cost = float(steam_result["baseline"]["total_cost_eur"])
        flex_cost = float(steam_result["flexible"]["total_cost_eur"])
        base_elec_kwh = float(steam_result["baseline"]["total_electricity_kwh"])
        flex_elec_kwh = float(steam_result["flexible"]["total_electricity_kwh"])
        base_gas_kwh = float(steam_result["baseline"]["total_gas_fuel_kwh"])
        flex_gas_kwh = float(steam_result["flexible"]["total_gas_fuel_kwh"])
        base_co2 = float(steam_result["baseline"]["total_co2_tonnes"])
        flex_co2 = float(steam_result["flexible"]["total_co2_tonnes"])

    cost_savings_eur = base_cost - flex_cost
    cost_savings_pct = (
        100.0 * cost_savings_eur / abs(base_cost) if abs(base_cost) > 1.0e-12 else 0.0
    )
    peak_base_kw = max(base_elec_profile)
    peak_flex_kw = max(flex_elec_profile)
    peak_shaved_kw = peak_base_kw - peak_flex_kw

    return {
        "status": "optimal",
        "mode": mode,
        "compressed_air": air_result,
        "steam_header": steam_result,
        "plant_summary": {
            "baseline_total_cost_eur": base_cost,
            "flexible_total_cost_eur": flex_cost,
            "cost_savings_eur": cost_savings_eur,
            "cost_savings_pct": cost_savings_pct,
            "baseline_electricity_kwh": base_elec_kwh,
            "flexible_electricity_kwh": flex_elec_kwh,
            "baseline_gas_fuel_kwh": base_gas_kwh,
            "flexible_gas_fuel_kwh": flex_gas_kwh,
            "baseline_co2_tonnes": base_co2,
            "flexible_co2_tonnes": flex_co2,
            "co2_avoided_tonnes": base_co2 - flex_co2,
            "baseline_peak_electric_kw": peak_base_kw,
            "flexible_peak_electric_kw": peak_flex_kw,
            "peak_electric_kw_shaved": peak_shaved_kw,
            "baseline_electric_power_kw": base_elec_profile,
            "flexible_electric_power_kw": flex_elec_profile,
        },
    }
