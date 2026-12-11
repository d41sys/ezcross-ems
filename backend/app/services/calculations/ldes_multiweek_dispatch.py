"""Long-Duration Energy Storage (LDES) Multi-Week Arbitrage & Dunkelflaute Dispatch.

Pure stdlib-only calculation module (zero DB, zero I/O, zero third-party imports).
Models three LDES physics archetypes and solves exact O(T log T) multi-week
arbitrage & Dunkelflaute resilience dispatch via a two-heap convex piecewise-linear
Bellman DP (Slope Trick):

1. Pumped-Hydro Storage (PHS):
   Nonlinear head-volume curve H(V) = H_min + (H_max - H_min) * (V / V_max)^beta,
   exact analytical potential-energy integral E(V), safeguarded Newton-bisection
   inverse V(E), pump/turbine efficiencies, natural inflow with bounded spill,
   and evaporation/seepage losses.
2. Adiabatic Compressed-Air Energy Storage (A-CAES):
   Rigid underground cavern thermodynamics with exact isothermal (n = 1) and
   polytropic (n > 1) pressure-exergy integrals, safeguarded Newton-bisection
   inverse p(E), thermal energy storage (TES) heat recovery efficiency, and
   cavern air leakage.
3. Flow / Gravity LDES:
   Decoupled power (MW) and energy duration (10..200+ h, up to 10 GWh scale),
   stack/auxiliary standby loss, variable-duration CAPEX decomposition, and
   discounted Levelized Cost of Storage (LCOS).

All functions follow the DigiRES pure calculation contract: dict-in / dict-out,
caller inputs are never mutated, and all summations use math.fsum or Neumaier
compensated summation (zero bare sum()).
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# Physical constants
DEFAULT_WATER_DENSITY_KG_PER_M3: float = 1000.0
DEFAULT_GRAVITY_M_PER_S2: float = 9.80665
AIR_GAS_CONSTANT_J_PER_KG_K: float = 287.058
DEFAULT_AMBIENT_PRESSURE_BAR: float = 1.01325
DEFAULT_CAVERN_TEMP_K: float = 310.0
DEFAULT_AMBIENT_TEMP_K: float = 293.15
PASCALS_PER_BAR: float = 100_000.0
JOULES_PER_KWH: float = 3_600_000.0
JOULES_PER_MWH: float = 3_600_000_000.0
HOURS_PER_YEAR: float = 8760.0

# Numerical tolerances
_ISOTHERMAL_EPS: float = 1e-7
_INV_REL_TOL: float = 1e-14
_INV_MAX_ITER: int = 80
_SCALE_RENORM_LOW: float = 1e-50
_SCALE_RENORM_HIGH: float = 1e50
_HULL_EPS: float = 1e-13
_KKT_REL_TOL: float = 1e-11
_FEAS_TOL: float = 1e-8

# Technology-specific economic defaults
_TECH_ECON_DEFAULTS: dict[str, dict[str, float | int]] = {
    "phs": {
        "capex_power_eur_per_kw": 1200.0,
        "capex_energy_eur_per_kwh": 40.0,
        "fixed_om_eur_per_kw_yr": 15.0,
        "discount_rate": 0.06,
        "lifetime_years": 50,
    },
    "acaes": {
        "capex_power_eur_per_kw": 1000.0,
        "capex_energy_eur_per_kwh": 60.0,
        "fixed_om_eur_per_kw_yr": 18.0,
        "discount_rate": 0.06,
        "lifetime_years": 35,
    },
    "flow": {
        "capex_power_eur_per_kw": 900.0,
        "capex_energy_eur_per_kwh": 120.0,
        "fixed_om_eur_per_kw_yr": 12.0,
        "discount_rate": 0.06,
        "lifetime_years": 25,
    },
    "gravity": {
        "capex_power_eur_per_kw": 850.0,
        "capex_energy_eur_per_kwh": 80.0,
        "fixed_om_eur_per_kw_yr": 10.0,
        "discount_rate": 0.06,
        "lifetime_years": 35,
    },
    "flow_gravity": {
        "capex_power_eur_per_kw": 875.0,
        "capex_energy_eur_per_kwh": 100.0,
        "fixed_om_eur_per_kw_yr": 11.0,
        "discount_rate": 0.06,
        "lifetime_years": 30,
    },
}

_TECH_ALIASES: dict[str, str] = {
    "phs": "phs",
    "pumped_hydro": "phs",
    "pumped-hydro": "phs",
    "acaes": "acaes",
    "a-caes": "acaes",
    "caes": "acaes",
    "flow": "flow",
    "gravity": "gravity",
    "flow_gravity": "flow_gravity",
    "flow-gravity": "flow_gravity",
}


# ---------------------------------------------------------------------------
# Compensated summation & validation helpers
# ---------------------------------------------------------------------------


def _neumaier_sum(values: Sequence[float]) -> float:
    """Neumaier compensated summation for low-drift accumulation."""
    total = 0.0
    comp = 0.0
    for x in values:
        t = total + x
        if abs(total) >= abs(x):
            comp += (total - t) + x
        else:
            comp += (x - t) + total
        total = t
    return total + comp


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    min_inclusive: bool = True,
    max_value: float | None = None,
    max_inclusive: bool = True,
) -> float:
    """Validate that value is a non-bool finite float within optional bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite (not NaN or Inf), got {val!r}")
    if min_value is not None:
        if min_inclusive and val < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {val}")
        if not min_inclusive and val <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {val}")
    if max_value is not None:
        if max_inclusive and val > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {val}")
        if not max_inclusive and val >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {val}")
    return val


def _validate_positive_int(value: Any, name: str) -> int:
    """Validate that value is a non-bool positive integer."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"{name} must be a positive integer, got {type(value).__name__}"
        )
    if value <= 0:
        raise ValueError(f"{name} must be > 0, got {value}")
    return value


def _validate_bool(value: Any, name: str) -> bool:
    """Validate that value is strictly a Python bool."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _validate_float_sequence(
    seq: Any,
    name: str,
    *,
    expected_length: int | None = None,
    min_value: float | None = None,
    min_inclusive: bool = True,
) -> tuple[float, ...]:
    """Validate a non-empty sequence of finite non-bool floats without mutating it."""
    if isinstance(seq, (str, bytes, bytearray)) or not isinstance(seq, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of numbers")
    if len(seq) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and len(seq) != expected_length:
        raise ValueError(
            f"{name} length ({len(seq)}) must match horizon length ({expected_length})"
        )
    out: list[float] = []
    for idx, item in enumerate(seq):
        out.append(
            _validate_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                min_inclusive=min_inclusive,
            )
        )
    return tuple(out)


def _normalize_technology(raw: Any) -> str:
    """Normalize and validate LDES technology archetype string."""
    if not isinstance(raw, str):
        raise ValueError(f"technology must be a string, got {type(raw).__name__}")
    key = raw.strip().lower()
    if key not in _TECH_ALIASES:
        valid = ", ".join(sorted(_TECH_ECON_DEFAULTS))
        raise ValueError(
            f"Unsupported LDES technology {raw!r}; expected one of: {valid}"
        )
    return _TECH_ALIASES[key]


# ---------------------------------------------------------------------------
# Archetype 1: Pumped-Hydro Storage (PHS) Exact Head-Volume Physics
# ---------------------------------------------------------------------------


def phs_head_m(
    volume_m3: float,
    volume_max_m3: float,
    head_min_m: float,
    head_max_m: float,
    beta: float = 1.0,
) -> float:
    """Compute hydraulic head H(V) = H_min + (H_max - H_min) * (V / V_max)^beta."""
    v_max = _validate_finite_float(
        volume_max_m3, "volume_max_m3", min_value=0.0, min_inclusive=False
    )
    v = _validate_finite_float(volume_m3, "volume_m3", min_value=0.0, max_value=v_max)
    h_min = _validate_finite_float(
        head_min_m, "head_min_m", min_value=0.0, min_inclusive=False
    )
    h_max = _validate_finite_float(head_max_m, "head_max_m", min_value=h_min)
    b = _validate_finite_float(
        beta, "head_exponent_beta", min_value=0.0, min_inclusive=False
    )
    if v == 0.0 or h_max == h_min:
        return h_min
    return h_min + (h_max - h_min) * math.pow(v / v_max, b)


def phs_potential_energy_kwh(
    volume_m3: float,
    volume_max_m3: float,
    head_min_m: float,
    head_max_m: float,
    beta: float = 1.0,
    water_density_kg_per_m3: float = DEFAULT_WATER_DENSITY_KG_PER_M3,
    gravity_m_per_s2: float = DEFAULT_GRAVITY_M_PER_S2,
) -> float:
    """Exact analytical potential energy integral E(V) in kWh.

    E(V) = (rho * g / 3.6e6) * [H_min * V + (H_max - H_min) * V_max / (beta + 1) * (V / V_max)^(beta + 1)]
    """
    v_max = _validate_finite_float(
        volume_max_m3, "volume_max_m3", min_value=0.0, min_inclusive=False
    )
    v = _validate_finite_float(volume_m3, "volume_m3", min_value=0.0, max_value=v_max)
    h_min = _validate_finite_float(
        head_min_m, "head_min_m", min_value=0.0, min_inclusive=False
    )
    h_max = _validate_finite_float(head_max_m, "head_max_m", min_value=h_min)
    b = _validate_finite_float(
        beta, "head_exponent_beta", min_value=0.0, min_inclusive=False
    )
    rho = _validate_finite_float(
        water_density_kg_per_m3,
        "water_density_kg_per_m3",
        min_value=0.0,
        min_inclusive=False,
    )
    g = _validate_finite_float(
        gravity_m_per_s2, "gravity_m_per_s2", min_value=0.0, min_inclusive=False
    )
    return _phs_energy_kwh_fast(v, v_max, h_min, h_max, b, rho, g)


def _phs_energy_kwh_fast(
    v: float,
    v_max: float,
    h_min: float,
    h_max: float,
    beta: float,
    rho: float,
    g: float,
) -> float:
    """Unchecked fast analytical PHS energy integral in kWh."""
    if v <= 0.0:
        return 0.0
    factor = (rho * g) / JOULES_PER_KWH
    if h_max == h_min:
        return factor * h_min * v
    ratio = v / v_max
    linear_term = h_min * v
    nonlinear_term = (
        (h_max - h_min) * (v_max / (beta + 1.0)) * math.pow(ratio, beta + 1.0)
    )
    return factor * (linear_term + nonlinear_term)


def phs_volume_from_energy_kwh(
    energy_kwh: float,
    volume_max_m3: float,
    head_min_m: float,
    head_max_m: float,
    beta: float = 1.0,
    water_density_kg_per_m3: float = DEFAULT_WATER_DENSITY_KG_PER_M3,
    gravity_m_per_s2: float = DEFAULT_GRAVITY_M_PER_S2,
) -> float:
    """Invert E(V) -> V (m^3) via safeguarded Newton-Raphson + bisection."""
    v_max = _validate_finite_float(
        volume_max_m3, "volume_max_m3", min_value=0.0, min_inclusive=False
    )
    h_min = _validate_finite_float(
        head_min_m, "head_min_m", min_value=0.0, min_inclusive=False
    )
    h_max = _validate_finite_float(head_max_m, "head_max_m", min_value=h_min)
    b = _validate_finite_float(
        beta, "head_exponent_beta", min_value=0.0, min_inclusive=False
    )
    rho = _validate_finite_float(
        water_density_kg_per_m3,
        "water_density_kg_per_m3",
        min_value=0.0,
        min_inclusive=False,
    )
    g = _validate_finite_float(
        gravity_m_per_s2, "gravity_m_per_s2", min_value=0.0, min_inclusive=False
    )
    e_max = _phs_energy_kwh_fast(v_max, v_max, h_min, h_max, b, rho, g)
    e_target = _validate_finite_float(energy_kwh, "energy_kwh")
    tol_bound = 1e-9 * max(1.0, e_max)
    if e_target < -tol_bound or e_target > e_max + tol_bound:
        raise ValueError(f"energy_kwh ({e_target}) out of physical range [0, {e_max}]")
    return _phs_volume_from_energy_fast(
        min(e_max, max(0.0, e_target)), v_max, h_min, h_max, b, rho, g, e_max
    )


def _phs_volume_from_energy_fast(
    e_target: float,
    v_max: float,
    h_min: float,
    h_max: float,
    beta: float,
    rho: float,
    g: float,
    e_max: float,
) -> float:
    """Safeguarded Newton-Raphson inverse for PHS E(V) = e_target."""
    if e_target <= 0.0:
        return 0.0
    if e_target >= e_max:
        return v_max
    factor = (rho * g) / JOULES_PER_KWH
    if h_max == h_min:
        return min(v_max, max(0.0, e_target / (factor * h_min)))

    lo = 0.0
    hi = v_max
    # Initial guess via mean effective head
    v = v_max * (e_target / e_max)
    abs_tol = _INV_REL_TOL * max(1.0, e_max)
    v_tol = _INV_REL_TOL * v_max

    for _ in range(_INV_MAX_ITER):
        f_val = _phs_energy_kwh_fast(v, v_max, h_min, h_max, beta, rho, g) - e_target
        if abs(f_val) <= abs_tol:
            return v
        if f_val < 0.0:
            lo = v
        else:
            hi = v
        if (hi - lo) <= v_tol:
            return 0.5 * (lo + hi)
        head_v = h_min + (h_max - h_min) * math.pow(v / v_max, beta)
        df_dv = factor * head_v
        cand = v - f_val / df_dv if df_dv > 0.0 else 0.5 * (lo + hi)
        if not (lo < cand < hi):
            cand = 0.5 * (lo + hi)
        v = cand
    return 0.5 * (lo + hi)


# ---------------------------------------------------------------------------
# Archetype 2: Adiabatic CAES (A-CAES) Cavern Pressure-Exergy Physics
# ---------------------------------------------------------------------------


def _acaes_exergy_potential_j(
    p_pa: float,
    p_amb_pa: float,
    cavern_volume_m3: float,
    n: float,
) -> float:
    """Compute rigid-cavern compression/expansion work potential B(p) in Joules.

    For n == 1 (isothermal): B_iso(p) = V * [p * ln(p / p0) - (p - p0)].
    For n > 1 (polytropic):  B_poly(p) = (n / (n - 1)) * V * [
        (n / (2n - 1)) * p0 * ((p / p0)^((2n - 1) / n) - 1) - (p - p0)
    ], whose limit as n -> 1+ equals B_iso(p) identically.
    """
    ratio = p_pa / p_amb_pa
    if abs(n - 1.0) < _ISOTHERMAL_EPS:
        return cavern_volume_m3 * (p_pa * math.log(ratio) - (p_pa - p_amb_pa))
    exp = (2.0 * n - 1.0) / n
    coeff = n / (n - 1.0)
    term = (n / (2.0 * n - 1.0)) * p_amb_pa * (math.pow(ratio, exp) - 1.0) - (
        p_pa - p_amb_pa
    )
    return coeff * cavern_volume_m3 * term


def _acaes_dexergy_dp_j_per_pa(
    p_pa: float,
    p_amb_pa: float,
    cavern_volume_m3: float,
    n: float,
) -> float:
    """Exact derivative dB/dp (J/Pa = m^3) for Newton-Raphson inversion."""
    ratio = p_pa / p_amb_pa
    if abs(n - 1.0) < _ISOTHERMAL_EPS:
        return cavern_volume_m3 * math.log(ratio)
    return cavern_volume_m3 * (n / (n - 1.0)) * (math.pow(ratio, (n - 1.0) / n) - 1.0)


def acaes_cavern_exergy_kwh(
    pressure_bar: float,
    p_min_bar: float,
    cavern_volume_m3: float,
    p_ambient_bar: float = DEFAULT_AMBIENT_PRESSURE_BAR,
    polytropic_exponent_n: float = 1.0,
) -> float:
    """Exact active stored cavern exergy between p_min_bar and pressure_bar (kWh)."""
    p0 = _validate_finite_float(
        p_ambient_bar, "p_ambient_bar", min_value=0.0, min_inclusive=False
    )
    p_min = _validate_finite_float(p_min_bar, "p_min_bar", min_value=p0)
    p = _validate_finite_float(pressure_bar, "pressure_bar", min_value=p_min)
    vol = _validate_finite_float(
        cavern_volume_m3, "cavern_volume_m3", min_value=0.0, min_inclusive=False
    )
    n = _validate_finite_float(
        polytropic_exponent_n, "polytropic_exponent_n", min_value=1.0, max_value=1.67
    )
    return _acaes_exergy_kwh_fast(p, p_min, p0, vol, n)


def _acaes_exergy_kwh_fast(
    p_bar: float,
    p_min_bar: float,
    p_amb_bar: float,
    vol: float,
    n: float,
) -> float:
    """Unchecked fast A-CAES active exergy computation in kWh."""
    if p_bar <= p_min_bar:
        return 0.0
    p_pa = p_bar * PASCALS_PER_BAR
    p_min_pa = p_min_bar * PASCALS_PER_BAR
    p_amb_pa = p_amb_bar * PASCALS_PER_BAR
    b_p = _acaes_exergy_potential_j(p_pa, p_amb_pa, vol, n)
    b_min = _acaes_exergy_potential_j(p_min_pa, p_amb_pa, vol, n)
    return (b_p - b_min) / JOULES_PER_KWH


def acaes_pressure_from_exergy_kwh(
    energy_kwh: float,
    p_min_bar: float,
    p_max_bar: float,
    cavern_volume_m3: float,
    p_ambient_bar: float = DEFAULT_AMBIENT_PRESSURE_BAR,
    polytropic_exponent_n: float = 1.0,
) -> float:
    """Invert active cavern exergy E(p) -> p (bar) via safeguarded Newton-bisection."""
    p0 = _validate_finite_float(
        p_ambient_bar, "p_ambient_bar", min_value=0.0, min_inclusive=False
    )
    p_min = _validate_finite_float(p_min_bar, "p_min_bar", min_value=p0)
    p_max = _validate_finite_float(
        p_max_bar, "p_max_bar", min_value=p_min, min_inclusive=False
    )
    vol = _validate_finite_float(
        cavern_volume_m3, "cavern_volume_m3", min_value=0.0, min_inclusive=False
    )
    n = _validate_finite_float(
        polytropic_exponent_n, "polytropic_exponent_n", min_value=1.0, max_value=1.67
    )
    e_max = _acaes_exergy_kwh_fast(p_max, p_min, p0, vol, n)
    e_target = _validate_finite_float(energy_kwh, "energy_kwh")
    tol_bound = 1e-9 * max(1.0, e_max)
    if e_target < -tol_bound or e_target > e_max + tol_bound:
        raise ValueError(f"energy_kwh ({e_target}) out of cavern range [0, {e_max}]")
    return _acaes_pressure_from_exergy_fast(
        min(e_max, max(0.0, e_target)), p_min, p_max, p0, vol, n, e_max
    )


def _acaes_pressure_from_exergy_fast(
    e_target: float,
    p_min_bar: float,
    p_max_bar: float,
    p_amb_bar: float,
    vol: float,
    n: float,
    e_max: float,
) -> float:
    """Safeguarded Newton-Raphson inverse for cavern exergy E(p) = e_target."""
    if e_target <= 0.0:
        return p_min_bar
    if e_target >= e_max:
        return p_max_bar

    lo = p_min_bar
    hi = p_max_bar
    p = p_min_bar + (p_max_bar - p_min_bar) * (e_target / e_max)
    abs_tol = _INV_REL_TOL * max(1.0, e_max)
    p_tol = _INV_REL_TOL * max(1.0, p_max_bar)
    p_amb_pa = p_amb_bar * PASCALS_PER_BAR

    for _ in range(_INV_MAX_ITER):
        f_val = _acaes_exergy_kwh_fast(p, p_min_bar, p_amb_bar, vol, n) - e_target
        if abs(f_val) <= abs_tol:
            return p
        if f_val < 0.0:
            lo = p
        else:
            hi = p
        if (hi - lo) <= p_tol:
            return 0.5 * (lo + hi)
        df_dp_bar = (
            _acaes_dexergy_dp_j_per_pa(p * PASCALS_PER_BAR, p_amb_pa, vol, n)
            * PASCALS_PER_BAR
            / JOULES_PER_KWH
        )
        cand = p - f_val / df_dp_bar if df_dp_bar > 0.0 else 0.5 * (lo + hi)
        if not (lo < cand < hi):
            cand = 0.5 * (lo + hi)
        p = cand
    return 0.5 * (lo + hi)


def acaes_air_mass_kg(
    pressure_bar: float,
    cavern_volume_m3: float,
    t_cavern_k: float = DEFAULT_CAVERN_TEMP_K,
) -> float:
    """Ideal-gas air mass m = (p * V) / (R_air * T_cavern) in kg."""
    p = _validate_finite_float(
        pressure_bar, "pressure_bar", min_value=0.0, min_inclusive=False
    )
    vol = _validate_finite_float(
        cavern_volume_m3, "cavern_volume_m3", min_value=0.0, min_inclusive=False
    )
    temp = _validate_finite_float(
        t_cavern_k, "t_cavern_k", min_value=0.0, min_inclusive=False
    )
    return (p * PASCALS_PER_BAR * vol) / (AIR_GAS_CONSTANT_J_PER_KG_K * temp)


# ---------------------------------------------------------------------------
# Economics & LCOS Decomposition
# ---------------------------------------------------------------------------


def _capital_recovery_factor(discount_rate: float, lifetime_years: int) -> float:
    """Compute annualization Capital Recovery Factor CRF(r, N)."""
    if discount_rate == 0.0:
        return 1.0 / float(lifetime_years)
    growth = (1.0 + discount_rate) ** lifetime_years
    return (discount_rate * growth) / (growth - 1.0)


def _compute_economics(
    *,
    technology: str,
    p_rated_mw: float,
    energy_capacity_mwh: float,
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute decoupled power+energy CAPEX and annual fixed cost."""
    defaults = _TECH_ECON_DEFAULTS[technology]
    capex_p_kw = _validate_finite_float(
        params.get("capex_power_eur_per_kw", defaults["capex_power_eur_per_kw"]),
        "capex_power_eur_per_kw",
        min_value=0.0,
    )
    capex_e_kwh = _validate_finite_float(
        params.get("capex_energy_eur_per_kwh", defaults["capex_energy_eur_per_kwh"]),
        "capex_energy_eur_per_kwh",
        min_value=0.0,
    )
    fixed_om_kw_yr = _validate_finite_float(
        params.get("fixed_om_eur_per_kw_yr", defaults["fixed_om_eur_per_kw_yr"]),
        "fixed_om_eur_per_kw_yr",
        min_value=0.0,
    )
    vom_kwh = _validate_finite_float(
        params.get("vom_eur_per_kwh", 0.0),
        "vom_eur_per_kwh",
        min_value=0.0,
    )
    discount_rate = _validate_finite_float(
        params.get("discount_rate", defaults["discount_rate"]),
        "discount_rate",
        min_value=0.0,
        max_value=1.0,
    )
    lifetime_years = _validate_positive_int(
        params.get("lifetime_years", defaults["lifetime_years"]),
        "lifetime_years",
    )

    p_rated_kw = p_rated_mw * 1000.0
    e_cap_kwh = energy_capacity_mwh * 1000.0
    capex_power_eur = capex_p_kw * p_rated_kw
    capex_energy_eur = capex_e_kwh * e_cap_kwh
    capex_total_eur = math.fsum((capex_power_eur, capex_energy_eur))
    crf = _capital_recovery_factor(discount_rate, lifetime_years)
    annualized_capex_eur = capex_total_eur * crf
    annual_fixed_om_eur = fixed_om_kw_yr * p_rated_kw
    annual_fixed_cost_eur = math.fsum((annualized_capex_eur, annual_fixed_om_eur))

    return {
        "capex_power_eur_per_kw": capex_p_kw,
        "capex_energy_eur_per_kwh": capex_e_kwh,
        "capex_power_eur": capex_power_eur,
        "capex_energy_eur": capex_energy_eur,
        "capex_total_eur": capex_total_eur,
        "fixed_om_eur_per_kw_yr": fixed_om_kw_yr,
        "vom_eur_per_kwh": vom_kwh,
        "discount_rate": discount_rate,
        "lifetime_years": lifetime_years,
        "capital_recovery_factor": crf,
        "annualized_capex_eur": annualized_capex_eur,
        "annual_fixed_om_eur": annual_fixed_om_eur,
        "annual_fixed_cost_eur": annual_fixed_cost_eur,
    }


# ---------------------------------------------------------------------------
# Public Entry Point 1: evaluate_ldes_physics
# ---------------------------------------------------------------------------


def evaluate_ldes_physics(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate physical capacity, efficiency, state mapping, and CAPEX/LCOS of an LDES unit.

    Supports ``technology`` in ``{"phs", "acaes", "flow", "gravity", "flow_gravity"}``
    (plus aliases ``"pumped_hydro"``, ``"caes"``). Pure dict-in / dict-out.
    """
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")
    if "technology" not in params:
        raise ValueError("params must include 'technology'")

    tech = _normalize_technology(params["technology"])
    p_chg = _validate_finite_float(
        params.get("p_charge_max_mw"),
        "p_charge_max_mw",
        min_value=0.0,
        min_inclusive=False,
    )
    p_dis = _validate_finite_float(
        params.get("p_discharge_max_mw"),
        "p_discharge_max_mw",
        min_value=0.0,
        min_inclusive=False,
    )
    p_rated_mw = max(p_chg, p_dis)

    extra: dict[str, Any] = {}
    standby_loss_kw = 0.0

    if tech == "phs":
        v_max = _validate_finite_float(
            params.get("volume_max_m3"),
            "volume_max_m3",
            min_value=0.0,
            min_inclusive=False,
        )
        h_min = _validate_finite_float(
            params.get("head_min_m"), "head_min_m", min_value=0.0, min_inclusive=False
        )
        h_max = _validate_finite_float(
            params.get("head_max_m", h_min), "head_max_m", min_value=h_min
        )
        beta = _validate_finite_float(
            params.get("head_exponent_beta", 1.0),
            "head_exponent_beta",
            min_value=0.0,
            min_inclusive=False,
        )
        rho = _validate_finite_float(
            params.get("water_density_kg_per_m3", DEFAULT_WATER_DENSITY_KG_PER_M3),
            "water_density_kg_per_m3",
            min_value=0.0,
            min_inclusive=False,
        )
        g = _validate_finite_float(
            params.get("gravity_m_per_s2", DEFAULT_GRAVITY_M_PER_S2),
            "gravity_m_per_s2",
            min_value=0.0,
            min_inclusive=False,
        )
        eta_c = _validate_finite_float(
            params.get("eta_pump", 0.88),
            "eta_pump",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        eta_d = _validate_finite_float(
            params.get("eta_turbine", 0.90),
            "eta_turbine",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        self_discharge = _validate_finite_float(
            params.get(
                "evaporation_seepage_rate_per_h",
                params.get("self_discharge_rate_per_h", 0.0),
            ),
            "evaporation_seepage_rate_per_h",
            min_value=0.0,
            max_value=1.0,
            max_inclusive=False,
        )
        standby_loss_kw = _validate_finite_float(
            params.get("standby_loss_kw", 0.0), "standby_loss_kw", min_value=0.0
        )

        e_cap_kwh = _phs_energy_kwh_fast(v_max, v_max, h_min, h_max, beta, rho, g)
        e_cap_mwh = e_cap_kwh / 1000.0
        h_eff = h_min + (h_max - h_min) / (beta + 1.0)

        if "volume_initial_m3" in params and params["volume_initial_m3"] is not None:
            v_init = _validate_finite_float(
                params["volume_initial_m3"],
                "volume_initial_m3",
                min_value=0.0,
                max_value=v_max,
            )
            e_init_mwh = (
                _phs_energy_kwh_fast(v_init, v_max, h_min, h_max, beta, rho, g) / 1000.0
            )
            init_soc_frac = e_init_mwh / e_cap_mwh
        elif (
            "initial_energy_mwh" in params and params["initial_energy_mwh"] is not None
        ):
            e_init_mwh = _validate_finite_float(
                params["initial_energy_mwh"],
                "initial_energy_mwh",
                min_value=0.0,
                max_value=e_cap_mwh,
            )
            v_init = _phs_volume_from_energy_fast(
                e_init_mwh * 1000.0, v_max, h_min, h_max, beta, rho, g, e_cap_kwh
            )
            init_soc_frac = e_init_mwh / e_cap_mwh
        else:
            init_soc_frac = _validate_finite_float(
                params.get("initial_soc_fraction", 0.5),
                "initial_soc_fraction",
                min_value=0.0,
                max_value=1.0,
            )
            e_init_mwh = init_soc_frac * e_cap_mwh
            v_init = _phs_volume_from_energy_fast(
                e_init_mwh * 1000.0, v_max, h_min, h_max, beta, rho, g, e_cap_kwh
            )
        h_init = phs_head_m(v_init, v_max, h_min, h_max, beta)

        inflow_raw = params.get("inflow_m3_per_h", 0.0)
        if isinstance(inflow_raw, Sequence) and not isinstance(
            inflow_raw, (str, bytes, bytearray)
        ):
            inflow_seq = _validate_float_sequence(
                inflow_raw, "inflow_m3_per_h", min_value=0.0
            )
            inflow_mean_m3_h = math.fsum(inflow_seq) / len(inflow_seq)
        else:
            inflow_mean_m3_h = _validate_finite_float(
                inflow_raw, "inflow_m3_per_h", min_value=0.0
            )
        inflow_energy_mwh_per_h = (rho * g * h_eff * inflow_mean_m3_h) / JOULES_PER_MWH

        extra = {
            "volume_max_m3": v_max,
            "head_min_m": h_min,
            "head_max_m": h_max,
            "head_effective_m": h_eff,
            "head_exponent_beta": beta,
            "water_density_kg_per_m3": rho,
            "gravity_m_per_s2": g,
            "eta_pump": eta_c,
            "eta_turbine": eta_d,
            "volume_initial_m3": v_init,
            "head_initial_m": h_init,
            "evaporation_seepage_rate_per_h": self_discharge,
            "inflow_m3_per_h_mean": inflow_mean_m3_h,
            "inflow_energy_mwh_per_h_mean": inflow_energy_mwh_per_h,
        }

    elif tech == "acaes":
        vol = _validate_finite_float(
            params.get("cavern_volume_m3"),
            "cavern_volume_m3",
            min_value=0.0,
            min_inclusive=False,
        )
        p_amb = _validate_finite_float(
            params.get("p_ambient_bar", DEFAULT_AMBIENT_PRESSURE_BAR),
            "p_ambient_bar",
            min_value=0.0,
            min_inclusive=False,
        )
        p_min = _validate_finite_float(
            params.get("p_min_bar"), "p_min_bar", min_value=p_amb
        )
        p_max = _validate_finite_float(
            params.get("p_max_bar"), "p_max_bar", min_value=p_min, min_inclusive=False
        )
        t_cav = _validate_finite_float(
            params.get("t_cavern_k", DEFAULT_CAVERN_TEMP_K),
            "t_cavern_k",
            min_value=0.0,
            min_inclusive=False,
        )
        t_amb = _validate_finite_float(
            params.get("t_ambient_k", DEFAULT_AMBIENT_TEMP_K),
            "t_ambient_k",
            min_value=0.0,
            min_inclusive=False,
        )
        poly_n = _validate_finite_float(
            params.get("polytropic_exponent_n", 1.0),
            "polytropic_exponent_n",
            min_value=1.0,
            max_value=1.67,
        )
        eta_comp = _validate_finite_float(
            params.get("eta_compressor", 0.85),
            "eta_compressor",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        eta_exp = _validate_finite_float(
            params.get("eta_expander", 0.85),
            "eta_expander",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        eta_tes = _validate_finite_float(
            params.get("eta_tes", 0.90),
            "eta_tes",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        self_discharge = _validate_finite_float(
            params.get(
                "cavern_leakage_rate_per_h",
                params.get("self_discharge_rate_per_h", 0.0),
            ),
            "cavern_leakage_rate_per_h",
            min_value=0.0,
            max_value=1.0,
            max_inclusive=False,
        )
        standby_loss_kw = _validate_finite_float(
            params.get("standby_loss_kw", 0.0), "standby_loss_kw", min_value=0.0
        )

        # Effective charge/discharge efficiencies incorporating TES recovery
        eta_c = eta_comp
        eta_d = eta_exp * eta_tes

        e_cap_kwh = _acaes_exergy_kwh_fast(p_max, p_min, p_amb, vol, poly_n)
        e_cap_mwh = e_cap_kwh / 1000.0

        if "p_initial_bar" in params and params["p_initial_bar"] is not None:
            p_init = _validate_finite_float(
                params["p_initial_bar"],
                "p_initial_bar",
                min_value=p_min,
                max_value=p_max,
            )
            e_init_mwh = (
                _acaes_exergy_kwh_fast(p_init, p_min, p_amb, vol, poly_n) / 1000.0
            )
            init_soc_frac = e_init_mwh / e_cap_mwh
        elif (
            "initial_energy_mwh" in params and params["initial_energy_mwh"] is not None
        ):
            e_init_mwh = _validate_finite_float(
                params["initial_energy_mwh"],
                "initial_energy_mwh",
                min_value=0.0,
                max_value=e_cap_mwh,
            )
            p_init = _acaes_pressure_from_exergy_fast(
                e_init_mwh * 1000.0, p_min, p_max, p_amb, vol, poly_n, e_cap_kwh
            )
            init_soc_frac = e_init_mwh / e_cap_mwh
        else:
            init_soc_frac = _validate_finite_float(
                params.get("initial_soc_fraction", 0.5),
                "initial_soc_fraction",
                min_value=0.0,
                max_value=1.0,
            )
            e_init_mwh = init_soc_frac * e_cap_mwh
            p_init = _acaes_pressure_from_exergy_fast(
                e_init_mwh * 1000.0, p_min, p_max, p_amb, vol, poly_n, e_cap_kwh
            )

        m_min = acaes_air_mass_kg(p_min, vol, t_cav)
        m_max = acaes_air_mass_kg(p_max, vol, t_cav)
        m_init = acaes_air_mass_kg(p_init, vol, t_cav)

        extra = {
            "cavern_volume_m3": vol,
            "p_min_bar": p_min,
            "p_max_bar": p_max,
            "p_ambient_bar": p_amb,
            "p_initial_bar": p_init,
            "t_cavern_k": t_cav,
            "t_ambient_k": t_amb,
            "polytropic_exponent_n": poly_n,
            "eta_compressor": eta_comp,
            "eta_expander": eta_exp,
            "eta_tes": eta_tes,
            "cavern_leakage_rate_per_h": self_discharge,
            "air_mass_min_kg": m_min,
            "air_mass_max_kg": m_max,
            "working_air_mass_kg": m_max - m_min,
            "air_mass_initial_kg": m_init,
            "volumetric_energy_density_kwh_per_m3": e_cap_kwh / vol,
        }

    else:
        # Flow / Gravity LDES with decoupled power and duration
        has_energy = (
            "energy_capacity_mwh" in params
            and params["energy_capacity_mwh"] is not None
        )
        has_duration = "duration_h" in params and params["duration_h"] is not None
        if not has_energy and not has_duration:
            raise ValueError(
                "Flow/gravity LDES requires either 'energy_capacity_mwh' or 'duration_h'"
            )
        if has_energy:
            e_cap_mwh = _validate_finite_float(
                params["energy_capacity_mwh"],
                "energy_capacity_mwh",
                min_value=0.0,
                min_inclusive=False,
            )
            if has_duration:
                dur_h = _validate_finite_float(
                    params["duration_h"],
                    "duration_h",
                    min_value=0.0,
                    min_inclusive=False,
                )
                expected_e = p_dis * dur_h
                if abs(e_cap_mwh - expected_e) > 1e-6 * max(1.0, expected_e):
                    raise ValueError(
                        f"Inconsistent energy_capacity_mwh ({e_cap_mwh}) and "
                        f"p_discharge_max_mw * duration_h ({expected_e})"
                    )
        else:
            dur_h = _validate_finite_float(
                params["duration_h"], "duration_h", min_value=0.0, min_inclusive=False
            )
            e_cap_mwh = p_dis * dur_h

        e_cap_kwh = e_cap_mwh * 1000.0
        eta_c = _validate_finite_float(
            params.get("eta_charge", 0.85),
            "eta_charge",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        eta_d = _validate_finite_float(
            params.get("eta_discharge", 0.85),
            "eta_discharge",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        self_discharge = _validate_finite_float(
            params.get("self_discharge_rate_per_h", 0.0),
            "self_discharge_rate_per_h",
            min_value=0.0,
            max_value=1.0,
            max_inclusive=False,
        )
        standby_loss_kw = _validate_finite_float(
            params.get("standby_loss_kw", 0.0), "standby_loss_kw", min_value=0.0
        )

        if "initial_energy_mwh" in params and params["initial_energy_mwh"] is not None:
            e_init_mwh = _validate_finite_float(
                params["initial_energy_mwh"],
                "initial_energy_mwh",
                min_value=0.0,
                max_value=e_cap_mwh,
            )
            init_soc_frac = e_init_mwh / e_cap_mwh
        else:
            init_soc_frac = _validate_finite_float(
                params.get("initial_soc_fraction", 0.5),
                "initial_soc_fraction",
                min_value=0.0,
                max_value=1.0,
            )
            e_init_mwh = init_soc_frac * e_cap_mwh

        extra = {
            "duration_h": e_cap_mwh / p_dis,
            "power_to_energy_ratio_per_h": p_dis / e_cap_mwh,
        }

    rte = eta_c * eta_d
    deliverable_mwh = e_cap_mwh * eta_d
    nominal_duration_h = deliverable_mwh / p_dis
    econ = _compute_economics(
        technology=tech,
        p_rated_mw=p_rated_mw,
        energy_capacity_mwh=e_cap_mwh,
        params=params,
    )

    # Indicative LCOS using assumed annual full cycles and charging price
    assumed_cycles = _validate_finite_float(
        params.get("assumed_annual_cycles", 100.0),
        "assumed_annual_cycles",
        min_value=0.0,
    )
    assumed_chg_price = _validate_finite_float(
        params.get("assumed_charging_price_eur_per_mwh", 40.0),
        "assumed_charging_price_eur_per_mwh",
    )
    annual_dis_mwh = assumed_cycles * deliverable_mwh
    if annual_dis_mwh > 0.0:
        annual_chg_cost = (annual_dis_mwh / rte) * assumed_chg_price
        annual_vom_cost = annual_dis_mwh * 1000.0 * float(econ["vom_eur_per_kwh"])
        annual_standby_cost = (
            (standby_loss_kw / 1000.0) * HOURS_PER_YEAR * assumed_chg_price
        )
        indicative_lcos: float | None = (
            math.fsum(
                (
                    float(econ["annual_fixed_cost_eur"]),
                    annual_chg_cost,
                    annual_vom_cost,
                    annual_standby_cost,
                )
            )
            / annual_dis_mwh
        )
        indicative_lcos_ex_chg: float | None = (
            math.fsum(
                (
                    float(econ["annual_fixed_cost_eur"]),
                    annual_vom_cost,
                    annual_standby_cost,
                )
            )
            / annual_dis_mwh
        )
    else:
        indicative_lcos = None
        indicative_lcos_ex_chg = None

    return {
        "technology": tech,
        "p_charge_max_mw": p_chg,
        "p_discharge_max_mw": p_dis,
        "energy_capacity_mwh": e_cap_mwh,
        "energy_capacity_kwh": e_cap_kwh,
        "deliverable_energy_mwh": deliverable_mwh,
        "nominal_duration_h": nominal_duration_h,
        "eta_charge": eta_c,
        "eta_discharge": eta_d,
        "round_trip_efficiency": rte,
        "self_discharge_rate_per_h": self_discharge,
        "standby_loss_kw": standby_loss_kw,
        "initial_energy_mwh": e_init_mwh,
        "initial_soc_fraction": init_soc_frac,
        **econ,
        "indicative_lcos_eur_per_mwh": indicative_lcos,
        "indicative_lcos_ex_charging_eur_per_mwh": indicative_lcos_ex_chg,
        **extra,
    }


# ---------------------------------------------------------------------------
# Exact O(T log T) Convex Piecewise-Linear Bellman DP (Slope Trick)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _HullVertex:
    """Vertex on the lower convex hull of step cost h_t(delta_s)."""

    ds: float
    cost: float
    charge_mw: float
    discharge_mw: float


@dataclass(frozen=True)
class _StepHull:
    """Exact convex piecewise-linear projection of step cost onto delta_s."""

    vertices: tuple[_HullVertex, ...]
    slopes: tuple[float, ...]
    widths: tuple[float, ...]
    ds_min: float
    ds_max: float


def _build_step_hull(
    *,
    price: float,
    dt_hours: float,
    p_chg: float,
    p_dis: float,
    eta_c: float,
    eta_d: float,
    vom_mwh: float,
    net_load: float,
    grid_import_limit: float | None,
    voll: float,
) -> _StepHull:
    """Construct the exact lower convex hull of step cost h_t(delta_s).

    Projects the 2-variable linear/piecewise-linear cost over [0, P_c] x [0, P_d]
    onto delta_s = (eta_c * c - d / eta_d) * dt. Handles positive, zero, and
    arbitrarily negative prices as well as Dunkelflaute VoLL scarcity kinks
    identically to an LP formulation.
    """
    has_cap = grid_import_limit is not None
    shortfall = (net_load - grid_import_limit) if grid_import_limit is not None else 0.0
    voll_premium = (voll - price) if has_cap else 0.0

    candidates: list[tuple[float, float]] = [
        (0.0, 0.0),
        (p_chg, 0.0),
        (0.0, p_dis),
        (p_chg, p_dis),
    ]
    if has_cap:
        # Intersections of kink line c - d = -shortfall with rectangle [0, p_chg] x [0, p_dis]
        if 0.0 < shortfall < p_dis:
            candidates.append((0.0, shortfall))
        if 0.0 < -shortfall < p_chg:
            candidates.append((-shortfall, 0.0))
        d_at_pc = p_chg + shortfall
        if 0.0 < d_at_pc < p_dis:
            candidates.append((p_chg, d_at_pc))
        c_at_pd = p_dis - shortfall
        if 0.0 < c_at_pd < p_chg:
            candidates.append((c_at_pd, p_dis))

    pts: list[_HullVertex] = []
    for c_val, d_val in candidates:
        ds_val = (eta_c * c_val - d_val / eta_d) * dt_hours
        unserved = max(0.0, shortfall + c_val - d_val) if has_cap else 0.0
        step_cost = math.fsum(
            (
                price * (net_load + c_val - d_val) * dt_hours,
                vom_mwh * d_val * dt_hours,
                voll_premium * unserved * dt_hours,
            )
        )
        pts.append(
            _HullVertex(ds=ds_val, cost=step_cost, charge_mw=c_val, discharge_mw=d_val)
        )

    pts.sort(key=lambda v: (v.ds, v.cost))
    ds_span = max(1.0, pts[-1].ds - pts[0].ds)
    ds_tol = _HULL_EPS * ds_span

    # Deduplicate points with identical ds, retaining minimum cost
    dedup: list[_HullVertex] = []
    for pt in pts:
        if dedup and abs(pt.ds - dedup[-1].ds) <= ds_tol:
            if pt.cost < dedup[-1].cost:
                dedup[-1] = pt
        else:
            dedup.append(pt)

    # Andrew's monotone chain for lower convex hull
    hull: list[_HullVertex] = []
    for pt in dedup:
        while len(hull) >= 2:
            a = hull[-2]
            b = hull[-1]
            slope_ab = (b.cost - a.cost) / (b.ds - a.ds)
            slope_bc = (pt.cost - b.cost) / (pt.ds - b.ds)
            slope_scale = max(1.0, abs(slope_ab), abs(slope_bc))
            if slope_bc <= slope_ab + _HULL_EPS * slope_scale:
                hull.pop()
            else:
                break
        hull.append(pt)

    slopes: list[float] = []
    widths: list[float] = []
    for idx in range(len(hull) - 1):
        w = hull[idx + 1].ds - hull[idx].ds
        s = (hull[idx + 1].cost - hull[idx].cost) / w
        widths.append(w)
        slopes.append(s)

    return _StepHull(
        vertices=tuple(hull),
        slopes=tuple(slopes),
        widths=tuple(widths),
        ds_min=hull[0].ds,
        ds_max=hull[-1].ds,
    )


def _hull_optimal_ds_interval(hull: _StepHull, lam: float) -> tuple[float, float]:
    """Return [ds_lo, ds_hi] maximizing lam * ds - h_t(ds) (exact KKT subdifferential)."""
    if not hull.slopes:
        return (hull.ds_min, hull.ds_max)
    lo = hull.ds_min
    hi = hull.ds_min
    for idx, slope in enumerate(hull.slopes):
        tol = _KKT_REL_TOL * max(1.0, abs(lam), abs(slope))
        if lam > slope + tol:
            lo = hull.vertices[idx + 1].ds
            hi = lo
        elif abs(lam - slope) <= tol:
            hi = hull.vertices[idx + 1].ds
        else:
            break
    return (lo, hi)


def _hull_interpolate_controls(hull: _StepHull, ds: float) -> tuple[float, float]:
    """Recover exact (charge_mw, discharge_mw) for a given delta_s on the lower hull."""
    verts = hull.vertices
    if len(verts) == 1 or ds <= verts[0].ds:
        return (verts[0].charge_mw, verts[0].discharge_mw)
    if ds >= verts[-1].ds:
        return (verts[-1].charge_mw, verts[-1].discharge_mw)
    ds_span = max(1.0, verts[-1].ds - verts[0].ds)
    snap_tol = 1e-11 * ds_span
    for v in verts:
        if abs(ds - v.ds) <= snap_tol:
            return (v.charge_mw, v.discharge_mw)
    for idx in range(len(verts) - 1):
        v0 = verts[idx]
        v1 = verts[idx + 1]
        if ds <= v1.ds or idx == len(verts) - 2:
            span = v1.ds - v0.ds
            if span <= 0.0:
                return (v0.charge_mw, v0.discharge_mw)
            t = min(1.0, max(0.0, (ds - v0.ds) / span))
            c_val = v0.charge_mw + t * (v1.charge_mw - v0.charge_mw)
            d_val = v0.discharge_mw + t * (v1.discharge_mw - v0.discharge_mw)
            return (max(0.0, c_val), max(0.0, d_val))
    return (verts[-1].charge_mw, verts[-1].discharge_mw)


class _SlopeTrickDEPQ:
    """Two-heap lazy-deletion DEPQ with O(1) lazy self-discharge scaling."""

    __slots__ = (
        "_min_heap",
        "_max_heap",
        "_live_width",
        "_stored_slope",
        "width_scale",
        "slope_scale",
    )

    def __init__(self) -> None:
        self._min_heap: list[tuple[float, int]] = []
        self._max_heap: list[tuple[float, int]] = []
        self._live_width: list[float] = []
        self._stored_slope: list[float] = []
        self.width_scale: float = 1.0
        self.slope_scale: float = 1.0

    def apply_retention(self, gamma: float) -> None:
        """Scale all segment widths by gamma and slopes by 1/gamma in O(1)."""
        if gamma == 1.0:
            return
        self.width_scale *= gamma
        self.slope_scale /= gamma
        if (
            self.width_scale < _SCALE_RENORM_LOW
            or self.slope_scale > _SCALE_RENORM_HIGH
        ):
            self._renormalize()

    def _renormalize(self) -> None:
        """Materialize lazy scales to prevent float overflow/underflow."""
        w_scale = self.width_scale
        s_scale = self.slope_scale
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        live_w = self._live_width
        stored_s = self._stored_slope
        for seg_id in range(len(live_w)):
            w = live_w[seg_id]
            if w > 0.0:
                nw = w * w_scale
                ns = stored_s[seg_id] * s_scale
                live_w[seg_id] = nw
                stored_s[seg_id] = ns
                new_min.append((ns, seg_id))
                new_max.append((-ns, seg_id))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        self._min_heap = new_min
        self._max_heap = new_max
        self.width_scale = 1.0
        self.slope_scale = 1.0

    def push(self, real_slope: float, real_width: float) -> None:
        """Insert a segment (real_slope, real_width > 0) in O(log N)."""
        if real_width <= 0.0:
            return
        seg_id = len(self._live_width)
        s_stored = real_slope / self.slope_scale
        w_stored = real_width / self.width_scale
        self._live_width.append(w_stored)
        self._stored_slope.append(s_stored)
        heapq.heappush(self._min_heap, (s_stored, seg_id))
        heapq.heappush(self._max_heap, (-s_stored, seg_id))

    def trim_left(self, real_amount: float) -> float:
        """Trim real_amount from smallest-slope segments; return last trimmed real slope."""
        need = real_amount / self.width_scale
        last_slope = -math.inf
        min_heap = self._min_heap
        live_w = self._live_width
        while need > 0.0 and min_heap:
            s_stored, seg_id = min_heap[0]
            w = live_w[seg_id]
            if w <= 0.0:
                heapq.heappop(min_heap)
                continue
            last_slope = s_stored * self.slope_scale
            if w <= need:
                need -= w
                live_w[seg_id] = 0.0
                heapq.heappop(min_heap)
            else:
                live_w[seg_id] = w - need
                need = 0.0
        return last_slope

    def trim_right(self, real_amount: float) -> float:
        """Trim real_amount from largest-slope segments; return last trimmed real slope."""
        need = real_amount / self.width_scale
        last_slope = math.inf
        max_heap = self._max_heap
        live_w = self._live_width
        while need > 0.0 and max_heap:
            neg_s_stored, seg_id = max_heap[0]
            w = live_w[seg_id]
            if w <= 0.0:
                heapq.heappop(max_heap)
                continue
            last_slope = (-neg_s_stored) * self.slope_scale
            if w <= need:
                need -= w
                live_w[seg_id] = 0.0
                heapq.heappop(max_heap)
            else:
                live_w[seg_id] = w - need
                need = 0.0
        return last_slope

    def subgradient_at(self, dom_lo: float, target_s: float) -> float:
        """Return a valid subgradient in dV(target_s) by draining min_heap in ascending slope."""
        pos = dom_lo
        last_slope: float | None = None
        min_heap = self._min_heap
        live_w = self._live_width
        w_scale = self.width_scale
        s_scale = self.slope_scale
        while min_heap:
            s_stored, seg_id = heapq.heappop(min_heap)
            w_stored = live_w[seg_id]
            if w_stored <= 0.0:
                continue
            live_w[seg_id] = 0.0
            real_slope = s_stored * s_scale
            real_width = w_stored * w_scale
            if target_s <= pos + real_width:
                return real_slope
            pos += real_width
            last_slope = real_slope
        return last_slope if last_slope is not None else 0.0


@dataclass(frozen=True)
class _DispatchSolution:
    """Internal result from exact O(T log T) storage dispatch."""

    charge_mw: list[float]
    discharge_mw: list[float]
    soc_mwh: list[float]
    spill_mwh: list[float]
    grid_import_mw: list[float]
    unserved_mw: list[float]
    dispatch_cost_eur: float
    energy_cost_eur: float
    unserved_cost_eur: float
    vom_cost_eur: float
    charged_mwh: float
    discharged_mwh: float
    self_discharge_loss_mwh: float
    inflow_total_mwh: float
    inflow_kept_mwh: float
    spill_total_mwh: float
    max_step_balance_error_mwh: float
    global_balance_error_mwh: float


def _solve_storage_dispatch_exact(
    *,
    prices: Sequence[float],
    dt_hours: float,
    energy_min_mwh: float,
    energy_max_mwh: float,
    initial_energy_mwh: float,
    p_charge_max_mw: float,
    p_discharge_max_mw: float,
    eta_charge: float,
    eta_discharge: float,
    self_discharge_rate_per_h: float,
    vom_eur_per_kwh: float,
    enforce_terminal_soc: bool,
    net_load_mw: Sequence[float] | None,
    grid_import_limit_mw: float | None,
    voll_eur_per_mwh: float,
    inflow_mwh: Sequence[float] | None,
) -> _DispatchSolution:
    """Solve multi-period storage dispatch to global LP optimality in O(T log T)."""
    n_steps = len(prices)
    gamma = (1.0 - self_discharge_rate_per_h) ** dt_hours
    vom_mwh = vom_eur_per_kwh * 1000.0
    e_min = energy_min_mwh
    e_max = energy_max_mwh
    e_init = initial_energy_mwh
    e_scale = max(1.0, e_max - e_min)

    depq = _SlopeTrickDEPQ()
    dom_lo = e_init
    dom_hi = e_init

    hulls: list[_StepHull] = []
    lam_left: list[float] = [-math.inf] * n_steps
    lam_right: list[float] = [math.inf] * n_steps

    # 1. Forward Bellman DP pass (exact infimal convolution + box clamping)
    for t in range(n_steps):
        if gamma != 1.0:
            depq.apply_retention(gamma)
            dom_lo *= gamma
            dom_hi *= gamma

        load_t = net_load_mw[t] if net_load_mw is not None else 0.0
        hull = _build_step_hull(
            price=prices[t],
            dt_hours=dt_hours,
            p_chg=p_charge_max_mw,
            p_dis=p_discharge_max_mw,
            eta_c=eta_charge,
            eta_d=eta_discharge,
            vom_mwh=vom_mwh,
            net_load=load_t,
            grid_import_limit=grid_import_limit_mw,
            voll=voll_eur_per_mwh,
        )
        hulls.append(hull)

        for slope, width in zip(hull.slopes, hull.widths, strict=True):
            depq.push(slope, width)
        dom_lo += hull.ds_min
        dom_hi += hull.ds_max

        # Natural inflow q_t >= 0 with free bounded spill (inflow_kept in [0, q_t], slope 0)
        q_t = inflow_mwh[t] if inflow_mwh is not None else 0.0
        if q_t > 0.0:
            depq.push(0.0, q_t)
            dom_hi += q_t

        if dom_lo > e_max + _FEAS_TOL * e_scale or dom_hi < e_min - _FEAS_TOL * e_scale:
            raise ValueError(
                f"Dispatch infeasible at step {t}: reachable [{dom_lo}, {dom_hi}] "
                f"outside storage bounds [{e_min}, {e_max}]"
            )

        if dom_lo < e_min:
            lam_left[t] = depq.trim_left(e_min - dom_lo)
            dom_lo = e_min
        if dom_hi > e_max:
            lam_right[t] = depq.trim_right(dom_hi - e_max)
            dom_hi = e_max
        if dom_lo > dom_hi:
            mid = min(e_max, max(e_min, 0.5 * (dom_lo + dom_hi)))
            dom_lo = mid
            dom_hi = mid

    # 2. Terminal shadow value mu_{T-1}
    if enforce_terminal_soc:
        if (
            e_init < dom_lo - _FEAS_TOL * e_scale
            or e_init > dom_hi + _FEAS_TOL * e_scale
        ):
            raise ValueError(
                f"Terminal SoC constraint (s_T == {e_init} MWh) is infeasible; "
                f"reachable terminal range is [{dom_lo}, {dom_hi}] MWh"
            )
        mu_next = depq.subgradient_at(dom_lo, min(dom_hi, max(dom_lo, e_init)))
    else:
        mu_next = 0.0

    # 3. Backward dual shadow-price pass (O(T))
    lam_opt: list[float] = [0.0] * n_steps
    mu_opt: list[float] = [0.0] * n_steps
    for t in range(n_steps - 1, -1, -1):
        mu_t = mu_next
        mu_opt[t] = mu_t
        lam_t = min(lam_right[t], max(lam_left[t], mu_t))
        lam_opt[t] = lam_t
        mu_next = gamma * lam_t

    # 4. Forward KKT reachability pass for primal recovery (O(T))
    f_bounds: list[float] = [0.0] * n_steps
    g_bounds: list[float] = [0.0] * n_steps
    d_st_lo: list[float] = [0.0] * n_steps
    d_st_hi: list[float] = [0.0] * n_steps
    q_lo: list[float] = [0.0] * n_steps
    q_hi: list[float] = [0.0] * n_steps

    prev_f = e_init
    prev_g = e_init
    for t in range(n_steps):
        lam_t = lam_opt[t]
        mu_t = mu_opt[t]
        st_lo, st_hi = _hull_optimal_ds_interval(hulls[t], lam_t)
        d_st_lo[t] = st_lo
        d_st_hi[t] = st_hi

        q_t = inflow_mwh[t] if inflow_mwh is not None else 0.0
        if q_t > 0.0:
            q_tol = _KKT_REL_TOL * max(1.0, abs(lam_t))
            if lam_t < -q_tol:
                ql, qh = 0.0, 0.0
            elif lam_t > q_tol:
                ql, qh = q_t, q_t
            else:
                ql, qh = 0.0, q_t
        else:
            ql, qh = 0.0, 0.0
        q_lo[t] = ql
        q_hi[t] = qh

        box_lo = e_min
        box_hi = e_max
        if t == n_steps - 1 and enforce_terminal_soc:
            box_lo = e_init
            box_hi = e_init
        else:
            cs_tol = _KKT_REL_TOL * max(1.0, abs(mu_t), abs(lam_t))
            if mu_t < lam_t - cs_tol:
                box_hi = e_min
            elif mu_t > lam_t + cs_tol:
                box_lo = e_max

        ft = max(box_lo, gamma * prev_f + st_lo + ql)
        gt = min(box_hi, gamma * prev_g + st_hi + qh)
        if ft > gt:
            mid = min(box_hi, max(box_lo, 0.5 * (ft + gt)))
            ft = mid
            gt = mid
        f_bounds[t] = ft
        g_bounds[t] = gt
        prev_f = ft
        prev_g = gt

    # 5. Backward primal state selection (O(T))
    soc_opt: list[float] = [0.0] * n_steps
    if enforce_terminal_soc:
        soc_opt[n_steps - 1] = e_init
    else:
        # When tied at zero terminal value, pick minimum inventory (no needless storage)
        soc_opt[n_steps - 1] = f_bounds[n_steps - 1]

    for t in range(n_steps - 1, 0, -1):
        s_curr = soc_opt[t]
        ds_tot_min = d_st_lo[t] + q_lo[t]
        ds_tot_max = d_st_hi[t] + q_hi[t]
        req_lo = (s_curr - ds_tot_max) / gamma
        req_hi = (s_curr - ds_tot_min) / gamma
        lo_p = max(f_bounds[t - 1], req_lo)
        hi_p = min(g_bounds[t - 1], req_hi)
        if lo_p > hi_p:
            soc_opt[t - 1] = min(
                g_bounds[t - 1], max(f_bounds[t - 1], 0.5 * (req_lo + req_hi))
            )
        else:
            soc_opt[t - 1] = lo_p

    # 6. Disaggregate controls (c_t, d_t, spill_t) & verify exact conservation
    charge_mw: list[float] = [0.0] * n_steps
    discharge_mw: list[float] = [0.0] * n_steps
    spill_mwh: list[float] = [0.0] * n_steps
    grid_import_mw: list[float] = [0.0] * n_steps
    unserved_mw: list[float] = [0.0] * n_steps

    energy_costs: list[float] = [0.0] * n_steps
    unserved_costs: list[float] = [0.0] * n_steps
    vom_costs: list[float] = [0.0] * n_steps
    sd_losses: list[float] = [0.0] * n_steps
    inflow_kept_list: list[float] = [0.0] * n_steps
    inflow_list: list[float] = [0.0] * n_steps

    max_step_err = 0.0
    s_prev = e_init
    for t in range(n_steps):
        s_curr = soc_opt[t]
        q_t = inflow_mwh[t] if inflow_mwh is not None else 0.0
        inflow_list[t] = q_t
        ds_tot = s_curr - gamma * s_prev

        if q_t > 0.0:
            qk_lo = max(q_lo[t], ds_tot - d_st_hi[t])
            qk_hi = min(q_hi[t], ds_tot - d_st_lo[t])
            q_kept = min(
                q_t, max(0.0, qk_hi if qk_hi >= qk_lo else 0.5 * (qk_lo + qk_hi))
            )
            sp_t = max(0.0, q_t - q_kept)
        else:
            q_kept = 0.0
            sp_t = 0.0

        ds_st = ds_tot - q_kept
        c_t, d_t = _hull_interpolate_controls(hulls[t], ds_st)
        c_t = min(p_charge_max_mw, max(0.0, c_t))
        d_t = min(p_discharge_max_mw, max(0.0, d_t))

        charge_mw[t] = c_t
        discharge_mw[t] = d_t
        spill_mwh[t] = sp_t
        inflow_kept_list[t] = q_kept
        sd_losses[t] = (1.0 - gamma) * s_prev

        reconstructed_s = math.fsum(
            (
                gamma * s_prev,
                eta_charge * c_t * dt_hours,
                -(d_t * dt_hours) / eta_discharge,
                q_kept,
            )
        )
        step_err = abs(s_curr - reconstructed_s)
        if step_err > max_step_err:
            max_step_err = step_err

        load_t = net_load_mw[t] if net_load_mw is not None else 0.0
        net_req = load_t + c_t - d_t
        if grid_import_limit_mw is not None:
            u_t = max(0.0, net_req - grid_import_limit_mw)
            g_t = net_req - u_t
        else:
            u_t = 0.0
            g_t = net_req

        grid_import_mw[t] = g_t
        unserved_mw[t] = u_t
        energy_costs[t] = prices[t] * g_t * dt_hours
        unserved_costs[t] = voll_eur_per_mwh * u_t * dt_hours
        vom_costs[t] = vom_mwh * d_t * dt_hours

        s_prev = s_curr

    charged_mwh = math.fsum(c * dt_hours for c in charge_mw)
    discharged_mwh = math.fsum(d * dt_hours for d in discharge_mw)
    sd_loss_total = math.fsum(sd_losses)
    inflow_total = math.fsum(inflow_list)
    inflow_kept_total = math.fsum(inflow_kept_list)
    spill_total = math.fsum(spill_mwh)

    # Global horizon conservation check using Neumaier & math.fsum
    expected_delta_soc = math.fsum(
        (
            eta_charge * charged_mwh,
            -discharged_mwh / eta_discharge,
            inflow_kept_total,
            -sd_loss_total,
        )
    )
    actual_delta_soc = soc_opt[n_steps - 1] - e_init
    global_err = abs(actual_delta_soc - expected_delta_soc)

    energy_cost_eur = math.fsum(energy_costs)
    unserved_cost_eur = math.fsum(unserved_costs)
    vom_cost_eur = math.fsum(vom_costs)
    dispatch_cost_eur = _neumaier_sum(
        (energy_cost_eur, unserved_cost_eur, vom_cost_eur)
    )

    return _DispatchSolution(
        charge_mw=charge_mw,
        discharge_mw=discharge_mw,
        soc_mwh=soc_opt,
        spill_mwh=spill_mwh,
        grid_import_mw=grid_import_mw,
        unserved_mw=unserved_mw,
        dispatch_cost_eur=dispatch_cost_eur,
        energy_cost_eur=energy_cost_eur,
        unserved_cost_eur=unserved_cost_eur,
        vom_cost_eur=vom_cost_eur,
        charged_mwh=charged_mwh,
        discharged_mwh=discharged_mwh,
        self_discharge_loss_mwh=sd_loss_total,
        inflow_total_mwh=inflow_total,
        inflow_kept_mwh=inflow_kept_total,
        spill_total_mwh=spill_total,
        max_step_balance_error_mwh=max_step_err,
        global_balance_error_mwh=global_err,
    )


def _compute_realized_rte(
    *,
    charged_mwh: float,
    discharged_mwh: float,
    inflow_kept_mwh: float,
    delta_inventory_mwh: float,
    eta_charge: float,
) -> float | None:
    """Compute inventory-adjusted realized round-trip efficiency."""
    if discharged_mwh <= 1e-12:
        return None
    effective_input_mwh = math.fsum(
        (charged_mwh, (inflow_kept_mwh - delta_inventory_mwh) / eta_charge)
    )
    if effective_input_mwh <= 1e-12:
        return None
    return discharged_mwh / effective_input_mwh


# ---------------------------------------------------------------------------
# Public Entry Point 2: calculate_ldes_multiweek_dispatch
# ---------------------------------------------------------------------------


def calculate_ldes_multiweek_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run exact O(T log T) multi-week LDES arbitrage & Dunkelflaute dispatch.

    Combines LDES archetype physics (PHS variable-head reservoir, A-CAES rigid
    cavern + TES, or Flow/Gravity decoupled storage) with globally optimal
    convex piecewise-linear Bellman DP dispatch, baseline comparison, and an
    equal-power 4h Li-ion BESS benchmark.
    """
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")

    # 1. Evaluate archetype physics (validates all technology & economic fields)
    physics = evaluate_ldes_physics(params)
    tech = str(physics["technology"])

    # 2. Validate horizon & dispatch parameters
    if "prices_eur_per_mwh" not in params:
        raise ValueError("params must include 'prices_eur_per_mwh'")
    prices = _validate_float_sequence(
        params["prices_eur_per_mwh"], "prices_eur_per_mwh"
    )
    n_steps = len(prices)

    dt_hours = _validate_finite_float(
        params.get("dt_hours", 1.0), "dt_hours", min_value=0.0, min_inclusive=False
    )
    enforce_terminal_soc = _validate_bool(
        params.get("enforce_terminal_soc", True), "enforce_terminal_soc"
    )
    compare_4h_bess = _validate_bool(
        params.get("compare_4h_bess", True), "compare_4h_bess"
    )
    include_timeseries = _validate_bool(
        params.get("include_timeseries", True), "include_timeseries"
    )

    min_soc_frac = _validate_finite_float(
        params.get("min_soc_fraction", 0.0),
        "min_soc_fraction",
        min_value=0.0,
        max_value=1.0,
        max_inclusive=False,
    )
    max_soc_frac = _validate_finite_float(
        params.get("max_soc_fraction", 1.0),
        "max_soc_fraction",
        min_value=min_soc_frac,
        min_inclusive=False,
        max_value=1.0,
    )

    e_cap_mwh = float(physics["energy_capacity_mwh"])
    e_min_mwh = min_soc_frac * e_cap_mwh
    e_max_mwh = max_soc_frac * e_cap_mwh
    e_init_mwh = float(physics["initial_energy_mwh"])
    if e_init_mwh < e_min_mwh - 1e-9 or e_init_mwh > e_max_mwh + 1e-9:
        raise ValueError(
            f"initial_energy_mwh ({e_init_mwh}) must lie within operating bounds "
            f"[{e_min_mwh}, {e_max_mwh}] MWh"
        )
    e_init_mwh = min(e_max_mwh, max(e_min_mwh, e_init_mwh))

    net_load_raw = params.get("net_load_mw")
    net_load: tuple[float, ...] | None = (
        _validate_float_sequence(net_load_raw, "net_load_mw", expected_length=n_steps)
        if net_load_raw is not None
        else None
    )

    grid_limit_raw = params.get("grid_import_limit_mw")
    grid_limit: float | None = (
        _validate_finite_float(grid_limit_raw, "grid_import_limit_mw", min_value=0.0)
        if grid_limit_raw is not None
        else None
    )
    if grid_limit is not None and net_load is None:
        raise ValueError("grid_import_limit_mw requires net_load_mw to be provided")

    voll = _validate_finite_float(
        params.get("voll_eur_per_mwh", 3000.0),
        "voll_eur_per_mwh",
        min_value=0.0,
        min_inclusive=False,
    )
    if grid_limit is not None:
        max_price = max(prices)
        if voll < max_price:
            raise ValueError(
                f"voll_eur_per_mwh ({voll}) must be >= max(prices_eur_per_mwh) ({max_price})"
            )

    # PHS natural inflow converted to per-step potential energy (MWh)
    inflow_mwh_seq: tuple[float, ...] | None = None
    if (
        tech == "phs"
        and "inflow_m3_per_h" in params
        and params["inflow_m3_per_h"] is not None
    ):
        inflow_raw = params["inflow_m3_per_h"]
        rho = float(physics["water_density_kg_per_m3"])
        g = float(physics["gravity_m_per_s2"])
        h_eff = float(physics["head_effective_m"])
        m3_to_mwh = (rho * g * h_eff * dt_hours) / JOULES_PER_MWH
        if isinstance(inflow_raw, Sequence) and not isinstance(
            inflow_raw, (str, bytes, bytearray)
        ):
            inflow_m3_h = _validate_float_sequence(
                inflow_raw, "inflow_m3_per_h", expected_length=n_steps, min_value=0.0
            )
            inflow_mwh_seq = tuple(q * m3_to_mwh for q in inflow_m3_h)
        else:
            q_scalar = _validate_finite_float(
                inflow_raw, "inflow_m3_per_h", min_value=0.0
            )
            if q_scalar > 0.0:
                inflow_mwh_seq = (q_scalar * m3_to_mwh,) * n_steps

    p_chg = float(physics["p_charge_max_mw"])
    p_dis = float(physics["p_discharge_max_mw"])
    eta_c = float(physics["eta_charge"])
    eta_d = float(physics["eta_discharge"])
    self_discharge = float(physics["self_discharge_rate_per_h"])
    vom_kwh = float(physics["vom_eur_per_kwh"])
    standby_loss_mw = float(physics["standby_loss_kw"]) / 1000.0

    # 3. No-storage baseline
    if net_load is not None:
        baseline_unserved: list[float] = [0.0] * n_steps
        baseline_costs: list[float] = [0.0] * n_steps
        for t in range(n_steps):
            l_t = net_load[t]
            if grid_limit is not None:
                u0 = max(0.0, l_t - grid_limit)
                g0 = l_t - u0
            else:
                u0 = 0.0
                g0 = l_t
            baseline_unserved[t] = u0 * dt_hours
            baseline_costs[t] = math.fsum(
                (prices[t] * g0 * dt_hours, voll * u0 * dt_hours)
            )
        no_storage_unserved_mwh = math.fsum(baseline_unserved)
        no_storage_cost_eur = math.fsum(baseline_costs)
    else:
        no_storage_unserved_mwh = 0.0
        no_storage_cost_eur = 0.0

    # 4. Exact O(T log T) LDES optimal dispatch
    sol = _solve_storage_dispatch_exact(
        prices=prices,
        dt_hours=dt_hours,
        energy_min_mwh=e_min_mwh,
        energy_max_mwh=e_max_mwh,
        initial_energy_mwh=e_init_mwh,
        p_charge_max_mw=p_chg,
        p_discharge_max_mw=p_dis,
        eta_charge=eta_c,
        eta_discharge=eta_d,
        self_discharge_rate_per_h=self_discharge,
        vom_eur_per_kwh=vom_kwh,
        enforce_terminal_soc=enforce_terminal_soc,
        net_load_mw=net_load,
        grid_import_limit_mw=grid_limit,
        voll_eur_per_mwh=voll,
        inflow_mwh=inflow_mwh_seq,
    )

    standby_cost_eur = (
        math.fsum(p * standby_loss_mw * dt_hours for p in prices)
        if standby_loss_mw > 0.0
        else 0.0
    )
    ldes_total_cost_eur = math.fsum((sol.dispatch_cost_eur, standby_cost_eur))
    ldes_unserved_mwh = math.fsum(u * dt_hours for u in sol.unserved_mw)
    unserved_avoided_mwh = no_storage_unserved_mwh - ldes_unserved_mwh

    # 5. Archetype physical state mapping (PHS head/volume, A-CAES pressure/mass)
    max_hv_err: float | None = None
    max_caes_err: float | None = None
    phs_vol_series: list[float] | None = None
    phs_head_series: list[float] | None = None
    caes_press_series: list[float] | None = None
    caes_mass_series: list[float] | None = None

    if tech == "phs":
        v_max = float(physics["volume_max_m3"])
        h_min = float(physics["head_min_m"])
        h_max = float(physics["head_max_m"])
        beta = float(physics["head_exponent_beta"])
        rho = float(physics["water_density_kg_per_m3"])
        g = float(physics["gravity_m_per_s2"])
        e_cap_kwh = float(physics["energy_capacity_kwh"])

        phs_vol_series = [0.0] * n_steps
        phs_head_series = [0.0] * n_steps
        hv_err = 0.0
        for t in range(n_steps):
            s_kwh = sol.soc_mwh[t] * 1000.0
            v_t = _phs_volume_from_energy_fast(
                s_kwh, v_max, h_min, h_max, beta, rho, g, e_cap_kwh
            )
            h_t = (
                h_min
                if (v_t == 0.0 or h_max == h_min)
                else h_min + (h_max - h_min) * math.pow(v_t / v_max, beta)
            )
            e_check_mwh = (
                _phs_energy_kwh_fast(v_t, v_max, h_min, h_max, beta, rho, g) / 1000.0
            )
            err_t = abs(e_check_mwh - sol.soc_mwh[t])
            if err_t > hv_err:
                hv_err = err_t
            phs_vol_series[t] = v_t
            phs_head_series[t] = h_t
        max_hv_err = hv_err

    elif tech == "acaes":
        vol = float(physics["cavern_volume_m3"])
        p_min = float(physics["p_min_bar"])
        p_max = float(physics["p_max_bar"])
        p_amb = float(physics["p_ambient_bar"])
        t_cav = float(physics["t_cavern_k"])
        poly_n = float(physics["polytropic_exponent_n"])
        e_cap_kwh = float(physics["energy_capacity_kwh"])

        caes_press_series = [0.0] * n_steps
        caes_mass_series = [0.0] * n_steps
        caes_err = 0.0
        mass_factor = (PASCALS_PER_BAR * vol) / (AIR_GAS_CONSTANT_J_PER_KG_K * t_cav)
        for t in range(n_steps):
            s_kwh = sol.soc_mwh[t] * 1000.0
            p_t = _acaes_pressure_from_exergy_fast(
                s_kwh, p_min, p_max, p_amb, vol, poly_n, e_cap_kwh
            )
            e_check_mwh = (
                _acaes_exergy_kwh_fast(p_t, p_min, p_amb, vol, poly_n) / 1000.0
            )
            err_t = abs(e_check_mwh - sol.soc_mwh[t])
            if err_t > caes_err:
                caes_err = err_t
            caes_press_series[t] = p_t
            caes_mass_series[t] = p_t * mass_factor
        max_caes_err = caes_err

    # 6. Equal-power 4h Li-ion BESS benchmark comparison
    bess_benchmark: dict[str, Any] | None = None
    cost_savings_vs_4h_bess: float | None = None
    unserved_reduction_vs_4h_bess: float | None = None

    if compare_4h_bess:
        bess_cfg_raw = params.get("bess_4h_config")
        if bess_cfg_raw is not None and not isinstance(bess_cfg_raw, Mapping):
            raise ValueError("bess_4h_config must be a mapping when provided")
        bess_cfg: Mapping[str, Any] = bess_cfg_raw if bess_cfg_raw is not None else {}

        bess_dur = _validate_finite_float(
            bess_cfg.get("duration_h", 4.0),
            "bess_4h_config.duration_h",
            min_value=0.0,
            min_inclusive=False,
        )
        bess_eta_c = _validate_finite_float(
            bess_cfg.get("eta_charge", 0.94),
            "bess_4h_config.eta_charge",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        bess_eta_d = _validate_finite_float(
            bess_cfg.get("eta_discharge", 0.94),
            "bess_4h_config.eta_discharge",
            min_value=0.0,
            min_inclusive=False,
            max_value=1.0,
        )
        bess_vom = _validate_finite_float(
            bess_cfg.get("vom_eur_per_kwh", 0.005),
            "bess_4h_config.vom_eur_per_kwh",
            min_value=0.0,
        )
        bess_sd = _validate_finite_float(
            bess_cfg.get("self_discharge_rate_per_h", 0.0),
            "bess_4h_config.self_discharge_rate_per_h",
            min_value=0.0,
            max_value=1.0,
            max_inclusive=False,
        )

        bess_e_cap = p_dis * bess_dur
        bess_e_min = min_soc_frac * bess_e_cap
        bess_e_max = max_soc_frac * bess_e_cap
        init_frac = e_init_mwh / e_cap_mwh
        bess_e_init = min(bess_e_max, max(bess_e_min, init_frac * bess_e_cap))

        bess_sol = _solve_storage_dispatch_exact(
            prices=prices,
            dt_hours=dt_hours,
            energy_min_mwh=bess_e_min,
            energy_max_mwh=bess_e_max,
            initial_energy_mwh=bess_e_init,
            p_charge_max_mw=p_chg,
            p_discharge_max_mw=p_dis,
            eta_charge=bess_eta_c,
            eta_discharge=bess_eta_d,
            self_discharge_rate_per_h=bess_sd,
            vom_eur_per_kwh=bess_vom,
            enforce_terminal_soc=enforce_terminal_soc,
            net_load_mw=net_load,
            grid_import_limit_mw=grid_limit,
            voll_eur_per_mwh=voll,
            inflow_mwh=None,
        )
        bess_unserved_mwh = math.fsum(u * dt_hours for u in bess_sol.unserved_mw)
        bess_rte = _compute_realized_rte(
            charged_mwh=bess_sol.charged_mwh,
            discharged_mwh=bess_sol.discharged_mwh,
            inflow_kept_mwh=0.0,
            delta_inventory_mwh=bess_sol.soc_mwh[-1] - bess_e_init,
            eta_charge=bess_eta_c,
        )
        bess_deliverable = bess_e_cap * bess_eta_d
        bess_benchmark = {
            "duration_h": bess_dur,
            "energy_capacity_mwh": bess_e_cap,
            "eta_charge": bess_eta_c,
            "eta_discharge": bess_eta_d,
            "total_cost_eur": bess_sol.dispatch_cost_eur,
            "unserved_mwh": bess_unserved_mwh,
            "unserved_mwh_avoided": no_storage_unserved_mwh - bess_unserved_mwh,
            "cost_savings_vs_no_storage_eur": no_storage_cost_eur
            - bess_sol.dispatch_cost_eur,
            "charged_mwh": bess_sol.charged_mwh,
            "discharged_mwh": bess_sol.discharged_mwh,
            "realized_rte": bess_rte,
            "equivalent_full_cycles": bess_sol.discharged_mwh / bess_deliverable,
            "terminal_soc_mwh": bess_sol.soc_mwh[-1],
        }
        cost_savings_vs_4h_bess = bess_sol.dispatch_cost_eur - ldes_total_cost_eur
        unserved_reduction_vs_4h_bess = bess_unserved_mwh - ldes_unserved_mwh

    # 7. Realized KPIs & discounted LCOS scaled to annual basis
    horizon_hours = n_steps * dt_hours
    annual_scale = HOURS_PER_YEAR / horizon_hours
    annualized_discharged_mwh = sol.discharged_mwh * annual_scale
    deliverable_mwh = float(physics["deliverable_energy_mwh"])
    equivalent_full_cycles = sol.discharged_mwh / deliverable_mwh

    realized_rte = _compute_realized_rte(
        charged_mwh=sol.charged_mwh,
        discharged_mwh=sol.discharged_mwh,
        inflow_kept_mwh=sol.inflow_kept_mwh,
        delta_inventory_mwh=sol.soc_mwh[-1] - e_init_mwh,
        eta_charge=eta_c,
    )

    charging_cost_horizon = math.fsum(
        prices[t] * sol.charge_mw[t] * dt_hours for t in range(n_steps)
    )
    annual_fixed_cost = float(physics["annual_fixed_cost_eur"])
    if annualized_discharged_mwh > 1e-12:
        lcos_eur_per_mwh: float | None = (
            math.fsum(
                (
                    annual_fixed_cost,
                    charging_cost_horizon * annual_scale,
                    sol.vom_cost_eur * annual_scale,
                    standby_cost_eur * annual_scale,
                )
            )
            / annualized_discharged_mwh
        )
        lcos_ex_charging_eur_per_mwh: float | None = (
            math.fsum(
                (
                    annual_fixed_cost,
                    sol.vom_cost_eur * annual_scale,
                    standby_cost_eur * annual_scale,
                )
            )
            / annualized_discharged_mwh
        )
    else:
        lcos_eur_per_mwh = None
        lcos_ex_charging_eur_per_mwh = None

    timeseries: dict[str, list[float]] | None = None
    if include_timeseries:
        timeseries = {
            "charge_mw": sol.charge_mw,
            "discharge_mw": sol.discharge_mw,
            "soc_mwh": sol.soc_mwh,
            "soc_fraction": [s / e_cap_mwh for s in sol.soc_mwh],
            "grid_import_mw": sol.grid_import_mw,
            "unserved_load_mw": sol.unserved_mw,
        }
        if tech == "phs" and phs_vol_series is not None and phs_head_series is not None:
            timeseries["reservoir_volume_m3"] = phs_vol_series
            timeseries["hydraulic_head_m"] = phs_head_series
            timeseries["spill_mwh"] = sol.spill_mwh
        elif (
            tech == "acaes"
            and caes_press_series is not None
            and caes_mass_series is not None
        ):
            timeseries["cavern_pressure_bar"] = caes_press_series
            timeseries["cavern_air_mass_kg"] = caes_mass_series

    return {
        "technology": tech,
        "physics": physics,
        "horizon_steps": n_steps,
        "dt_hours": dt_hours,
        "horizon_hours": horizon_hours,
        "enforce_terminal_soc": enforce_terminal_soc,
        "initial_soc_mwh": e_init_mwh,
        "terminal_soc_mwh": sol.soc_mwh[-1],
        "min_soc_mwh": min(sol.soc_mwh),
        "max_soc_mwh": max(sol.soc_mwh),
        "charged_mwh": sol.charged_mwh,
        "discharged_mwh": sol.discharged_mwh,
        "self_discharge_loss_mwh": sol.self_discharge_loss_mwh,
        "inflow_mwh": sol.inflow_total_mwh,
        "inflow_kept_mwh": sol.inflow_kept_mwh,
        "spill_mwh": sol.spill_total_mwh,
        "realized_rte": realized_rte,
        "equivalent_full_cycles": equivalent_full_cycles,
        "no_storage_cost_eur": no_storage_cost_eur,
        "no_storage_unserved_mwh": no_storage_unserved_mwh,
        "ldes_dispatch_cost_eur": sol.dispatch_cost_eur,
        "ldes_energy_cost_eur": sol.energy_cost_eur,
        "ldes_unserved_cost_eur": sol.unserved_cost_eur,
        "ldes_vom_cost_eur": sol.vom_cost_eur,
        "ldes_standby_cost_eur": standby_cost_eur,
        "ldes_total_cost_eur": ldes_total_cost_eur,
        "ldes_arbitrage_revenue_eur": no_storage_cost_eur - sol.dispatch_cost_eur,
        "ldes_unserved_mwh": ldes_unserved_mwh,
        "dunkelflaute_unserved_mwh_avoided": unserved_avoided_mwh,
        "cost_savings_vs_no_storage_eur": no_storage_cost_eur - ldes_total_cost_eur,
        "cost_savings_vs_4h_bess_eur": cost_savings_vs_4h_bess,
        "unserved_reduction_vs_4h_bess_mwh": unserved_reduction_vs_4h_bess,
        "bess_4h_benchmark": bess_benchmark,
        "lcos_eur_per_mwh": lcos_eur_per_mwh,
        "lcos_ex_charging_eur_per_mwh": lcos_ex_charging_eur_per_mwh,
        "annualized_discharged_mwh": annualized_discharged_mwh,
        "max_step_energy_balance_error_mwh": sol.max_step_balance_error_mwh,
        "global_energy_balance_error_mwh": sol.global_balance_error_mwh,
        "max_head_volume_energy_error_mwh": max_hv_err,
        "max_cavern_exergy_error_mwh": max_caes_err,
        "timeseries": timeseries,
    }
