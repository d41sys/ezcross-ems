"""IEEE Std 738-2012 / CIGRE TB 601 Dynamic Line Rating (DLR) & Congestion Relief.

Pure standard-library calculation engine for bare overhead transmission conductors:

1. **Steady-State Heat Balance & Ampacity** (IEEE Std 738-2012 §4.4–§4.5):
   - Air film properties (dynamic viscosity, elevation-corrected density, thermal
     conductivity), natural convection, low-/high-Reynolds forced convection with
     wind-direction factor ``K_angle``, Stefan-Boltzmann radiative cooling, solar
     heat gain (direct irradiance, direct heat gain, or IEEE 738 §4.4.5 solar
     geometry), linear temperature-dependent AC resistance, closed-form steady-state
     ampacity, and bracketed inverse steady-state temperature solver.
2. **Transient Conductor Thermal ODE & Short-Term Emergency Rating (STER)**
   (IEEE Std 738-2012 §4.6):
   - Fourth-order Runge-Kutta (RK4) integration of
     ``m * C_p * dT_c/dt = I^2 * R(T_c) + q_s - q_c(T_c) - q_r(T_c)``
     with sub-stepped ``dt_s <= 1.0 s`` and safeguarded bracketed root-finding for
     exact short-term emergency overload ratings (e.g. 15-min / 30-min contingencies).
3. **Probabilistic Conservative DLR & Multi-Step Corridor Congestion Relief**:
   - Weather-forecast uncertainty margins (wind derating, ambient temperature margin,
     solar margin, confidence derating) and substation terminal equipment limits
     (CT / breaker / wave-trap cap) across hourly (8,760h) or 15-min (35,040-step)
     renewable corridors comparing Static Line Rating (SLR) vs Dynamic Line Rating
     (DLR) curtailment avoided (MWh, %), redispatch cost savings (EUR), CO2 avoided
     (tCO2), uplift quantiles, and safety warnings when ``I_dlr < I_slr``.

All functions are strictly pure: stdlib-only, side-effect free, zero DB/IO,
dict-in / dict-out, caller-immutable, and use ``math.fsum`` exclusively for
floating-point summation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Physical & IEEE Std 738-2012 Constants (SI units)
# ---------------------------------------------------------------------------
_SQRT_3: float = math.sqrt(3.0)

# IEEE Std 738-2012 §4.5 Air Property Polynomials
_MU_COEFF: float = 1.458e-6
_MU_KELVIN_OFFSET: float = 273.0
_MU_DENOM_OFFSET: float = 383.4

_RHO_C0: float = 1.293
_RHO_C1: float = -1.525e-4
_RHO_C2: float = 6.379e-9
_RHO_TEMP_COEFF: float = 0.00367

_KF_C0: float = 2.424e-2
_KF_C1: float = 7.477e-5
_KF_C2: float = -4.407e-9

# IEEE Std 738-2012 §4.4.3 Convective Cooling Coefficients
_QCN_COEFF: float = 3.645
_QC1_BASE: float = 1.01
_QC1_RE_COEFF: float = 1.35
_QC1_RE_EXP: float = 0.52
_QC2_RE_COEFF: float = 0.754
_QC2_RE_EXP: float = 0.6

# IEEE Std 738-2012 §4.4.4 Radiative Cooling Coefficient (W/(m * (100 K)^4))
_QR_COEFF: float = 17.8
_KELVIN_OFFSET: float = 273.0

# IEEE Std 738-2012 Table 3 Solar Irradiance Polynomials (SI, W/m^2)
_SOLAR_POLY_CLEAR: tuple[float, ...] = (
    -42.2391,
    63.8044,
    -1.9220,
    3.46921e-2,
    -3.61118e-4,
    1.94318e-6,
    -4.07608e-9,
)
_SOLAR_POLY_INDUSTRIAL: tuple[float, ...] = (
    53.1821,
    14.2110,
    6.6138e-1,
    -3.1658e-2,
    5.4654e-4,
    -4.3446e-6,
    1.3236e-8,
)
# IEEE Std 738-2012 Table 4 Solar Elevation Factor K_solar
_K_SOLAR_C0: float = 1.0
_K_SOLAR_C1: float = 1.148e-4
_K_SOLAR_C2: float = -1.108e-8

# Validation bounds
_MIN_AMBIENT_TEMP_C: float = -80.0
_MAX_AMBIENT_TEMP_C: float = 100.0
_MIN_CONDUCTOR_TEMP_C: float = -80.0
_MAX_CONDUCTOR_TEMP_C: float = 350.0
_MIN_ELEVATION_M: float = -500.0
_MAX_ELEVATION_M: float = 6000.0
_MAX_WIND_SPEED_M_PER_S: float = 150.0
_MAX_TRANSIENT_DURATION_S: float = 86400.0
_MAX_DT_S: float = 1.0
_TEMP_SOLVER_TOL_C: float = 1e-10
_TEMP_SOLVER_MAX_TEMP_C: float = 5000.0
_STER_TEMP_TOL_C: float = 1e-8
_STER_CURRENT_TOL_A: float = 1e-9

# Default IEEE Static Line Rating (SLR) worst-case summer conditions
_DEFAULT_SLR_AMBIENT_TEMP_C: float = 40.0
_DEFAULT_SLR_WIND_SPEED_M_PER_S: float = 0.61
_DEFAULT_SLR_WIND_ANGLE_DEG: float = 90.0
_DEFAULT_SLR_SOLAR_W_PER_M2: float = 1000.0

# ---------------------------------------------------------------------------
# Published Bare Overhead Conductor Presets (IEEE Std 738-2012)
# ---------------------------------------------------------------------------
# Drake 795 kcmil 26/7 ACSR (IEEE Std 738-2012 §4.6 weathered benchmark:
# D = 28.14 mm, R(25°C) = 7.283e-5 Ohm/m, R(75°C) = 8.688e-5 Ohm/m,
# m*Cp = 1310 J/(m*K), emissivity = absorptivity = 0.8 -> ~1025.4 A at 100°C).
_CONDUCTOR_PRESETS_DATA: dict[str, dict[str, float | int]] = {
    "drake_795_acsr": {
        "diameter_m": 0.02814,
        "r_low_ohm_per_m": 7.283e-5,
        "r_high_ohm_per_m": 8.688e-5,
        "t_low_c": 25.0,
        "t_high_c": 75.0,
        "emissivity": 0.8,
        "absorptivity": 0.8,
        "m_cp_j_per_m_k": 1310.0,
        "t_max_c": 100.0,
        "elevation_m": 0.0,
        "voltage_ll_kv": 110.0,
        "n_conductors_per_phase": 1,
    },
    "drake_795_acsr_new": {
        "diameter_m": 0.02814,
        "r_low_ohm_per_m": 7.283e-5,
        "r_high_ohm_per_m": 8.688e-5,
        "t_low_c": 25.0,
        "t_high_c": 75.0,
        "emissivity": 0.5,
        "absorptivity": 0.5,
        "m_cp_j_per_m_k": 1310.0,
        "t_max_c": 100.0,
        "elevation_m": 0.0,
        "voltage_ll_kv": 110.0,
        "n_conductors_per_phase": 1,
    },
    "cardinal_954_acsr": {
        "diameter_m": 0.03038,
        "r_low_ohm_per_m": 5.984e-5,
        "r_high_ohm_per_m": 7.152e-5,
        "t_low_c": 25.0,
        "t_high_c": 75.0,
        "emissivity": 0.8,
        "absorptivity": 0.8,
        "m_cp_j_per_m_k": 1568.0,
        "t_max_c": 100.0,
        "elevation_m": 0.0,
        "voltage_ll_kv": 220.0,
        "n_conductors_per_phase": 1,
    },
    "hawk_477_acsr": {
        "diameter_m": 0.02179,
        "r_low_ohm_per_m": 1.209e-4,
        "r_high_ohm_per_m": 1.445e-4,
        "t_low_c": 25.0,
        "t_high_c": 75.0,
        "emissivity": 0.8,
        "absorptivity": 0.8,
        "m_cp_j_per_m_k": 785.0,
        "t_max_c": 100.0,
        "elevation_m": 0.0,
        "voltage_ll_kv": 110.0,
        "n_conductors_per_phase": 1,
    },
}

DEFAULT_CONDUCTOR_PRESET: str = "drake_795_acsr"

__all__ = [
    "DEFAULT_CONDUCTOR_PRESET",
    "get_conductor_preset",
    "list_conductor_presets",
    "calculate_solar_heat_gain",
    "calculate_steady_state_ampacity",
    "calculate_steady_state_temperature",
    "simulate_transient_conductor_temperature",
    "calculate_emergency_rating",
    "calculate_dynamic_line_rating",
]


# ---------------------------------------------------------------------------
# Internal Typed Dataclasses
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _ConductorSpec:
    """Validated bare overhead conductor thermal and electrical parameters."""

    diameter_m: float
    r_low_ohm_per_m: float
    r_high_ohm_per_m: float
    t_low_c: float
    t_high_c: float
    emissivity: float
    absorptivity: float
    m_cp_j_per_m_k: float
    t_max_c: float
    elevation_m: float
    voltage_ll_kv: float
    n_conductors_per_phase: int

    @property
    def r_slope_ohm_per_m_c(self) -> float:
        return (self.r_high_ohm_per_m - self.r_low_ohm_per_m) / (
            self.t_high_c - self.t_low_c
        )

    @property
    def rho_elevation_num(self) -> float:
        he = self.elevation_m
        return math.fsum((_RHO_C0, _RHO_C1 * he, _RHO_C2 * he * he))


@dataclass(frozen=True)
class _AirProperties:
    """IEEE Std 738-2012 §4.5 film air transport properties."""

    t_film_c: float
    mu_f_kg_per_m_s: float
    rho_f_kg_per_m3: float
    k_f_w_per_m_c: float


@dataclass(frozen=True)
class _HeatBalancePoint:
    """Steady-state heat balance evaluation at a single conductor temperature."""

    t_conductor_c: float
    ambient_temp_c: float
    air: _AirProperties
    reynolds_number: float
    k_angle: float
    q_cn_w_per_m: float
    q_c1_w_per_m: float
    q_c2_w_per_m: float
    q_c_w_per_m: float
    convection_regime: str
    q_r_w_per_m: float
    q_s_w_per_m: float
    r_tc_ohm_per_m: float


# ---------------------------------------------------------------------------
# Input Validation Helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
    allow_min_equal: bool = True,
    allow_max_equal: bool = True,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite (no NaN or Inf), got {value!r}")
    if strictly_positive and num <= 0.0:
        raise ValueError(f"{name} must be strictly positive, got {num}")
    if min_value is not None:
        if allow_min_equal and num < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {num}")
        if not allow_min_equal and num <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {num}")
    if max_value is not None:
        if allow_max_equal and num > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {num}")
        if not allow_max_equal and num >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {num}")
    return num


def _validate_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _validate_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {value!r}")
    return value


def _validate_float_sequence(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    expected_length: int | None = None,
) -> list[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and len(value) != expected_length:
        raise ValueError(
            f"{name} length ({len(value)}) must match expected length ({expected_length})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _validate_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
            )
        )
    return out


def _expand_scalar_or_sequence(
    value: Any,
    name: str,
    length: int,
    *,
    default: float,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    if value is None:
        return [default] * length
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _validate_finite_float(
            value,
            name,
            min_value=min_value,
            max_value=max_value,
        )
        return [scalar] * length
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number or sequence, got bool {value!r}")
    return _validate_float_sequence(
        value,
        name,
        min_value=min_value,
        max_value=max_value,
        expected_length=length,
    )


def _parse_conductor_spec(params: Mapping[str, Any]) -> _ConductorSpec:
    """Resolve conductor preset + custom overrides into a validated _ConductorSpec."""
    raw_conductor = params.get("conductor")
    if raw_conductor is None:
        merged: dict[str, Any] = dict(_CONDUCTOR_PRESETS_DATA[DEFAULT_CONDUCTOR_PRESET])
    elif isinstance(raw_conductor, str):
        merged = get_conductor_preset(raw_conductor)
    elif isinstance(raw_conductor, Mapping):
        preset_name = raw_conductor.get("preset", DEFAULT_CONDUCTOR_PRESET)
        if not isinstance(preset_name, str):
            raise ValueError("conductor.preset must be a string")
        merged = get_conductor_preset(preset_name)
        for key, val in raw_conductor.items():
            if key != "preset":
                merged[key] = val
    else:
        raise ValueError(
            "conductor must be a preset name string or a parameter mapping"
        )

    # Allow convenient top-level overrides for line-level parameters.
    for top_key in (
        "t_max_c",
        "elevation_m",
        "voltage_ll_kv",
        "n_conductors_per_phase",
    ):
        if top_key in params and params[top_key] is not None:
            merged[top_key] = params[top_key]

    diameter_m = _validate_finite_float(
        merged.get("diameter_m"),
        "diameter_m",
        strictly_positive=True,
        max_value=1.0,
    )
    r_low = _validate_finite_float(
        merged.get("r_low_ohm_per_m"),
        "r_low_ohm_per_m",
        strictly_positive=True,
    )
    r_high = _validate_finite_float(
        merged.get("r_high_ohm_per_m"),
        "r_high_ohm_per_m",
        strictly_positive=True,
    )
    t_low = _validate_finite_float(
        merged.get("t_low_c"),
        "t_low_c",
        min_value=-100.0,
        max_value=300.0,
    )
    t_high = _validate_finite_float(
        merged.get("t_high_c"),
        "t_high_c",
        min_value=-100.0,
        max_value=400.0,
    )
    if t_high <= t_low:
        raise ValueError(f"t_high_c ({t_high}) must be strictly > t_low_c ({t_low})")
    if r_high < r_low:
        raise ValueError(
            f"r_high_ohm_per_m ({r_high}) must be >= r_low_ohm_per_m ({r_low})"
        )

    emissivity = _validate_finite_float(
        merged.get("emissivity"),
        "emissivity",
        min_value=0.0,
        max_value=1.0,
    )
    absorptivity = _validate_finite_float(
        merged.get("absorptivity"),
        "absorptivity",
        min_value=0.0,
        max_value=1.0,
    )
    m_cp = _validate_finite_float(
        merged.get("m_cp_j_per_m_k"),
        "m_cp_j_per_m_k",
        strictly_positive=True,
    )
    t_max_c = _validate_finite_float(
        merged.get("t_max_c"),
        "t_max_c",
        min_value=_MIN_CONDUCTOR_TEMP_C,
        max_value=_MAX_CONDUCTOR_TEMP_C,
    )
    elevation_m = _validate_finite_float(
        merged.get("elevation_m"),
        "elevation_m",
        min_value=_MIN_ELEVATION_M,
        max_value=_MAX_ELEVATION_M,
    )
    voltage_ll_kv = _validate_finite_float(
        merged.get("voltage_ll_kv"),
        "voltage_ll_kv",
        strictly_positive=True,
    )
    n_conductors = _validate_int(
        merged.get("n_conductors_per_phase", 1),
        "n_conductors_per_phase",
        min_value=1,
        max_value=16,
    )

    spec = _ConductorSpec(
        diameter_m=diameter_m,
        r_low_ohm_per_m=r_low,
        r_high_ohm_per_m=r_high,
        t_low_c=t_low,
        t_high_c=t_high,
        emissivity=emissivity,
        absorptivity=absorptivity,
        m_cp_j_per_m_k=m_cp,
        t_max_c=t_max_c,
        elevation_m=elevation_m,
        voltage_ll_kv=voltage_ll_kv,
        n_conductors_per_phase=n_conductors,
    )
    # Guard that resistance at t_max_c is strictly positive.
    _resistance_at_temp(spec, spec.t_max_c)
    return spec


# ---------------------------------------------------------------------------
# Pure IEEE Std 738-2012 Core Physics Primitives
# ---------------------------------------------------------------------------
def _resistance_at_temp(spec: _ConductorSpec, t_c: float) -> float:
    """IEEE Std 738-2012 Eq. (10): linear conductor AC resistance R(T_c) [Ohm/m]."""
    r_tc = spec.r_low_ohm_per_m + spec.r_slope_ohm_per_m_c * (t_c - spec.t_low_c)
    if r_tc <= 0.0:
        raise ValueError(
            f"Conductor resistance R({t_c:.2f} °C) = {r_tc:.6e} Ohm/m must be > 0"
        )
    return r_tc


def _k_angle_factor(wind_angle_deg: float) -> float:
    """IEEE Std 738-2012 Eq. (4a): wind direction factor K_angle."""
    phi = math.radians(wind_angle_deg)
    return math.fsum(
        (
            1.194,
            -math.cos(phi),
            0.194 * math.cos(2.0 * phi),
            0.368 * math.sin(2.0 * phi),
        )
    )


def _air_properties(t_c: float, t_a: float, rho_elev_num: float) -> _AirProperties:
    """IEEE Std 738-2012 §4.5 Eqs. (13a), (14a), (15a) at film temperature."""
    t_film = 0.5 * (t_c + t_a)
    mu_f = (
        _MU_COEFF * ((t_film + _MU_KELVIN_OFFSET) ** 1.5) / (t_film + _MU_DENOM_OFFSET)
    )
    rho_f = rho_elev_num / (1.0 + _RHO_TEMP_COEFF * t_film)
    k_f = math.fsum((_KF_C0, _KF_C1 * t_film, _KF_C2 * t_film * t_film))
    return _AirProperties(
        t_film_c=t_film,
        mu_f_kg_per_m_s=mu_f,
        rho_f_kg_per_m3=rho_f,
        k_f_w_per_m_c=k_f,
    )


def _radiative_cooling(
    diameter_m: float, emissivity: float, t_c: float, t_a: float
) -> float:
    """IEEE Std 738-2012 Eq. (7a): Stefan-Boltzmann radiative cooling q_r [W/m]."""
    tc_term = ((t_c + _KELVIN_OFFSET) / 100.0) ** 4
    ta_term = ((t_a + _KELVIN_OFFSET) / 100.0) ** 4
    return _QR_COEFF * diameter_m * emissivity * (tc_term - ta_term)


def _evaluate_heat_balance(
    spec: _ConductorSpec,
    t_c: float,
    t_a: float,
    wind_speed_m_per_s: float,
    wind_angle_deg: float,
    q_s_w_per_m: float,
) -> _HeatBalancePoint:
    """Evaluate all IEEE Std 738-2012 steady-state heat transfer terms at T_c."""
    air = _air_properties(t_c, t_a, spec.rho_elevation_num)
    k_angle = _k_angle_factor(wind_angle_deg)
    reynolds = (
        spec.diameter_m * air.rho_f_kg_per_m3 * wind_speed_m_per_s / air.mu_f_kg_per_m_s
    )
    delta_t = t_c - t_a

    if delta_t <= 0.0:
        q_cn = 0.0
        q_c1 = 0.0
        q_c2 = 0.0
        q_c = 0.0
        regime = "none"
    else:
        q_cn = (
            _QCN_COEFF
            * math.sqrt(air.rho_f_kg_per_m3)
            * (spec.diameter_m**0.75)
            * (delta_t**1.25)
        )
        if wind_speed_m_per_s == 0.0:
            q_c1 = 0.0
            q_c2 = 0.0
        else:
            q_c1 = (
                k_angle
                * (_QC1_BASE + _QC1_RE_COEFF * (reynolds**_QC1_RE_EXP))
                * air.k_f_w_per_m_c
                * delta_t
            )
            q_c2 = (
                k_angle
                * _QC2_RE_COEFF
                * (reynolds**_QC2_RE_EXP)
                * air.k_f_w_per_m_c
                * delta_t
            )

        if q_c2 >= q_c1 and q_c2 >= q_cn:
            q_c = q_c2
            regime = "forced_high_re"
        elif q_c1 >= q_cn:
            q_c = q_c1
            regime = "forced_low_re"
        else:
            q_c = q_cn
            regime = "natural"

    q_r = _radiative_cooling(spec.diameter_m, spec.emissivity, t_c, t_a)
    r_tc = _resistance_at_temp(spec, t_c)

    return _HeatBalancePoint(
        t_conductor_c=t_c,
        ambient_temp_c=t_a,
        air=air,
        reynolds_number=reynolds,
        k_angle=k_angle,
        q_cn_w_per_m=q_cn,
        q_c1_w_per_m=q_c1,
        q_c2_w_per_m=q_c2,
        q_c_w_per_m=q_c,
        convection_regime=regime,
        q_r_w_per_m=q_r,
        q_s_w_per_m=q_s_w_per_m,
        r_tc_ohm_per_m=r_tc,
    )


def _net_heat_rate_w_per_m(
    spec: _ConductorSpec,
    t_c: float,
    current_a: float,
    t_a: float,
    wind_speed_m_per_s: float,
    k_angle: float,
    q_s_w_per_m: float,
) -> float:
    """Compute net heat input ``I^2 * R(T_c) + q_s - q_c(T_c) - q_r(T_c)`` [W/m].

    Used by both the inverse steady-state temperature solver and the RK4 transient
    ODE integrator. Handles ``T_c < T_a`` with continuous signed convection so
    sub-ambient initial transients warm smoothly toward ambient equilibrium.
    """
    t_film = 0.5 * (t_c + t_a)
    mu_f = (
        _MU_COEFF * ((t_film + _MU_KELVIN_OFFSET) ** 1.5) / (t_film + _MU_DENOM_OFFSET)
    )
    rho_f = spec.rho_elevation_num / (1.0 + _RHO_TEMP_COEFF * t_film)
    k_f = math.fsum((_KF_C0, _KF_C1 * t_film, _KF_C2 * t_film * t_film))
    delta_t = t_c - t_a
    abs_dt = abs(delta_t)

    if abs_dt == 0.0:
        q_c = 0.0
    else:
        q_cn_mag = (
            _QCN_COEFF * math.sqrt(rho_f) * (spec.diameter_m**0.75) * (abs_dt**1.25)
        )
        if wind_speed_m_per_s == 0.0:
            q_c_mag = q_cn_mag
        else:
            reynolds = spec.diameter_m * rho_f * wind_speed_m_per_s / mu_f
            q_c1_mag = (
                k_angle
                * (_QC1_BASE + _QC1_RE_COEFF * (reynolds**_QC1_RE_EXP))
                * k_f
                * abs_dt
            )
            q_c2_mag = k_angle * _QC2_RE_COEFF * (reynolds**_QC2_RE_EXP) * k_f * abs_dt
            q_c_mag = max(q_cn_mag, q_c1_mag, q_c2_mag)
        q_c = q_c_mag if delta_t > 0.0 else -q_c_mag

    q_r = _radiative_cooling(spec.diameter_m, spec.emissivity, t_c, t_a)
    r_tc = _resistance_at_temp(spec, t_c)
    q_joule = current_a * current_a * r_tc
    return math.fsum((q_joule, q_s_w_per_m, -q_c, -q_r))


def _steady_state_ampacity_fast(
    spec: _ConductorSpec,
    t_max_c: float,
    t_a: float,
    wind_speed_m_per_s: float,
    k_angle: float,
    q_s_w_per_m: float,
) -> tuple[float, bool]:
    """Fast-path per-conductor steady-state ampacity [A] and solar-exceeds flag."""
    delta_t = t_max_c - t_a
    if delta_t <= 0.0:
        return 0.0, True

    t_film = 0.5 * (t_max_c + t_a)
    mu_f = (
        _MU_COEFF * ((t_film + _MU_KELVIN_OFFSET) ** 1.5) / (t_film + _MU_DENOM_OFFSET)
    )
    rho_f = spec.rho_elevation_num / (1.0 + _RHO_TEMP_COEFF * t_film)
    k_f = math.fsum((_KF_C0, _KF_C1 * t_film, _KF_C2 * t_film * t_film))

    q_cn = _QCN_COEFF * math.sqrt(rho_f) * (spec.diameter_m**0.75) * (delta_t**1.25)
    if wind_speed_m_per_s == 0.0:
        q_c = q_cn
    else:
        reynolds = spec.diameter_m * rho_f * wind_speed_m_per_s / mu_f
        q_c1 = (
            k_angle
            * (_QC1_BASE + _QC1_RE_COEFF * (reynolds**_QC1_RE_EXP))
            * k_f
            * delta_t
        )
        q_c2 = k_angle * _QC2_RE_COEFF * (reynolds**_QC2_RE_EXP) * k_f * delta_t
        q_c = max(q_cn, q_c1, q_c2)

    q_r = _radiative_cooling(spec.diameter_m, spec.emissivity, t_max_c, t_a)
    net_cooling = math.fsum((q_c, q_r, -q_s_w_per_m))
    if net_cooling <= 0.0:
        return 0.0, True

    r_tc = _resistance_at_temp(spec, t_max_c)
    return math.sqrt(net_cooling / r_tc), False


def _resolve_solar_heat_gain(
    params: Mapping[str, Any],
    spec: _ConductorSpec,
    *,
    default_irradiance_w_per_m2: float = _DEFAULT_SLR_SOLAR_W_PER_M2,
) -> tuple[float, dict[str, Any] | None]:
    """Resolve solar heat gain q_s [W/m] from irradiance, direct q_s, or geometry."""
    has_irradiance = (
        "q_solar_w_per_m2" in params and params["q_solar_w_per_m2"] is not None
    )
    has_direct_qs = "q_s_w_per_m" in params and params["q_s_w_per_m"] is not None
    has_geometry = "solar_geometry" in params and params["solar_geometry"] is not None

    provided_count = int(has_irradiance) + int(has_direct_qs) + int(has_geometry)
    if provided_count > 1:
        raise ValueError(
            "Provide at most one of q_solar_w_per_m2, q_s_w_per_m, or solar_geometry"
        )

    if has_direct_qs:
        q_s = _validate_finite_float(
            params["q_s_w_per_m"], "q_s_w_per_m", min_value=0.0
        )
        return q_s, None

    if has_geometry:
        geom = _require_mapping(params["solar_geometry"], "solar_geometry")
        geom_params: dict[str, Any] = dict(geom)
        geom_params.setdefault("diameter_m", spec.diameter_m)
        geom_params.setdefault("absorptivity", spec.absorptivity)
        geom_params.setdefault("elevation_m", spec.elevation_m)
        solar_res = calculate_solar_heat_gain(geom_params)
        return float(solar_res["q_s_w_per_m"]), solar_res

    irradiance = (
        _validate_finite_float(
            params["q_solar_w_per_m2"], "q_solar_w_per_m2", min_value=0.0
        )
        if has_irradiance
        else default_irradiance_w_per_m2
    )
    return spec.absorptivity * irradiance * spec.diameter_m, None


def _parse_weather(
    params: Mapping[str, Any],
    spec: _ConductorSpec,
) -> tuple[float, float, float, float, dict[str, Any] | None]:
    """Validate and unpack weather parameters (T_a, v_w, phi, q_s, solar_details)."""
    ambient_temp_c = _validate_finite_float(
        params.get("ambient_temp_c", _DEFAULT_SLR_AMBIENT_TEMP_C),
        "ambient_temp_c",
        min_value=_MIN_AMBIENT_TEMP_C,
        max_value=_MAX_AMBIENT_TEMP_C,
    )
    wind_speed = _validate_finite_float(
        params.get("wind_speed_m_per_s", _DEFAULT_SLR_WIND_SPEED_M_PER_S),
        "wind_speed_m_per_s",
        min_value=0.0,
        max_value=_MAX_WIND_SPEED_M_PER_S,
    )
    wind_angle_deg = _validate_finite_float(
        params.get("wind_angle_deg", _DEFAULT_SLR_WIND_ANGLE_DEG),
        "wind_angle_deg",
        min_value=0.0,
        max_value=90.0,
    )
    q_s, solar_details = _resolve_solar_heat_gain(params, spec)
    return ambient_temp_c, wind_speed, wind_angle_deg, q_s, solar_details


def _solve_steady_state_temp_scalar(
    spec: _ConductorSpec,
    current_a: float,
    t_a: float,
    wind_speed_m_per_s: float,
    k_angle: float,
    q_s_w_per_m: float,
) -> float:
    """Bracketed bisection solver for steady-state T_c given current I [A]."""
    if current_a == 0.0 and q_s_w_per_m == 0.0:
        return t_a

    lo = t_a
    f_lo = _net_heat_rate_w_per_m(
        spec, lo, current_a, t_a, wind_speed_m_per_s, k_angle, q_s_w_per_m
    )
    if f_lo <= 0.0:
        return lo

    span = 20.0
    hi = lo + span
    while True:
        f_hi = _net_heat_rate_w_per_m(
            spec, hi, current_a, t_a, wind_speed_m_per_s, k_angle, q_s_w_per_m
        )
        if f_hi <= 0.0:
            break
        span *= 2.0
        hi = lo + span
        if hi > _TEMP_SOLVER_MAX_TEMP_C:
            hi = _TEMP_SOLVER_MAX_TEMP_C
            f_hi = _net_heat_rate_w_per_m(
                spec, hi, current_a, t_a, wind_speed_m_per_s, k_angle, q_s_w_per_m
            )
            if f_hi > 0.0:
                raise ValueError(
                    f"Conductor thermal equilibrium exceeds {_TEMP_SOLVER_MAX_TEMP_C:.0f} °C "
                    f"at current {current_a:.2f} A"
                )
            break

    for _ in range(120):
        mid = 0.5 * (lo + hi)
        if (hi - lo) <= _TEMP_SOLVER_TOL_C:
            return mid
        f_mid = _net_heat_rate_w_per_m(
            spec, mid, current_a, t_a, wind_speed_m_per_s, k_angle, q_s_w_per_m
        )
        if f_mid > 0.0:
            lo = mid
        else:
            hi = mid

    return 0.5 * (lo + hi)


def _rk4_step(
    spec: _ConductorSpec,
    t_c: float,
    current_a: float,
    t_a: float,
    wind_speed_m_per_s: float,
    k_angle: float,
    q_s_w_per_m: float,
    h: float,
) -> float:
    """Single classical 4th-order Runge-Kutta step for conductor temperature ODE."""
    inv_mcp = 1.0 / spec.m_cp_j_per_m_k
    k1 = (
        _net_heat_rate_w_per_m(
            spec, t_c, current_a, t_a, wind_speed_m_per_s, k_angle, q_s_w_per_m
        )
        * inv_mcp
    )
    k2 = (
        _net_heat_rate_w_per_m(
            spec,
            t_c + 0.5 * h * k1,
            current_a,
            t_a,
            wind_speed_m_per_s,
            k_angle,
            q_s_w_per_m,
        )
        * inv_mcp
    )
    k3 = (
        _net_heat_rate_w_per_m(
            spec,
            t_c + 0.5 * h * k2,
            current_a,
            t_a,
            wind_speed_m_per_s,
            k_angle,
            q_s_w_per_m,
        )
        * inv_mcp
    )
    k4 = (
        _net_heat_rate_w_per_m(
            spec,
            t_c + h * k3,
            current_a,
            t_a,
            wind_speed_m_per_s,
            k_angle,
            q_s_w_per_m,
        )
        * inv_mcp
    )
    return t_c + (h / 6.0) * math.fsum((k1, 2.0 * k2, 2.0 * k3, k4))


def _integrate_transient_endpoint(
    spec: _ConductorSpec,
    initial_temp_c: float,
    current_a: float,
    t_a: float,
    wind_speed_m_per_s: float,
    k_angle: float,
    q_s_w_per_m: float,
    duration_s: float,
    dt_s: float,
) -> tuple[float, float]:
    """Integrate transient ODE via RK4 and return ``(final_temp_c, peak_temp_c)``."""
    n_full = int(duration_s // dt_s)
    rem = duration_s - n_full * dt_s
    if rem < 1e-12:
        rem = 0.0

    t_c = initial_temp_c
    t_peak = initial_temp_c
    for _ in range(n_full):
        t_c = _rk4_step(
            spec, t_c, current_a, t_a, wind_speed_m_per_s, k_angle, q_s_w_per_m, dt_s
        )
        if t_c > t_peak:
            t_peak = t_c
    if rem > 0.0:
        t_c = _rk4_step(
            spec, t_c, current_a, t_a, wind_speed_m_per_s, k_angle, q_s_w_per_m, rem
        )
        if t_c > t_peak:
            t_peak = t_c
    return t_c, t_peak


def _quantile_linear(sorted_values: Sequence[float], q: float) -> float:
    """Compute linear-interpolated quantile ``q`` in ``[0, 1]`` on sorted values."""
    n = len(sorted_values)
    if n == 1:
        return float(sorted_values[0])
    pos = q * (n - 1)
    idx_lo = int(math.floor(pos))
    idx_hi = min(idx_lo + 1, n - 1)
    frac = pos - idx_lo
    return (
        float(sorted_values[idx_lo]) * (1.0 - frac)
        + float(sorted_values[idx_hi]) * frac
    )


def _resolve_initial_temperature(
    params: Mapping[str, Any],
    spec: _ConductorSpec,
    post_t_a: float,
    post_v_w: float,
    post_k_angle: float,
    post_q_s: float,
) -> float:
    """Resolve transient initial temperature from ``initial_temp_c`` or pre-fault current."""
    has_t0 = "initial_temp_c" in params and params["initial_temp_c"] is not None
    has_ipre = (
        "pre_contingency_current_a" in params
        and params["pre_contingency_current_a"] is not None
    )
    if has_t0 and has_ipre:
        raise ValueError(
            "Provide either initial_temp_c or pre_contingency_current_a, not both"
        )
    if not has_t0 and not has_ipre:
        raise ValueError(
            "Must provide either initial_temp_c or pre_contingency_current_a"
        )

    if has_t0:
        return _validate_finite_float(
            params["initial_temp_c"],
            "initial_temp_c",
            min_value=_MIN_CONDUCTOR_TEMP_C,
            max_value=_MAX_CONDUCTOR_TEMP_C,
        )

    i_pre = _validate_finite_float(
        params["pre_contingency_current_a"],
        "pre_contingency_current_a",
        min_value=0.0,
    )
    raw_pre_weather = params.get("pre_contingency_weather")
    if raw_pre_weather is not None:
        pre_weather = _require_mapping(raw_pre_weather, "pre_contingency_weather")
        pre_t_a, pre_v_w, pre_phi, pre_q_s, _ = _parse_weather(pre_weather, spec)
        pre_k_angle = _k_angle_factor(pre_phi)
    else:
        pre_t_a = post_t_a
        pre_v_w = post_v_w
        pre_k_angle = post_k_angle
        pre_q_s = post_q_s

    return _solve_steady_state_temp_scalar(
        spec, i_pre, pre_t_a, pre_v_w, pre_k_angle, pre_q_s
    )


# ---------------------------------------------------------------------------
# Public API Functions (dict-in / dict-out)
# ---------------------------------------------------------------------------
def list_conductor_presets() -> list[str]:
    """Return sorted names of built-in overhead conductor presets."""
    return sorted(_CONDUCTOR_PRESETS_DATA.keys())


def get_conductor_preset(name: str = DEFAULT_CONDUCTOR_PRESET) -> dict[str, Any]:
    """Return a fresh copy of a built-in IEEE Std 738 conductor specification dict.

    Args:
        name: Preset identifier (e.g., ``"drake_795_acsr"``).

    Returns:
        Fresh mutable dict with SI conductor parameters.
    """
    if not isinstance(name, str) or name not in _CONDUCTOR_PRESETS_DATA:
        valid = ", ".join(sorted(_CONDUCTOR_PRESETS_DATA.keys()))
        raise ValueError(f"Unknown conductor preset {name!r}; expected one of: {valid}")
    return dict(_CONDUCTOR_PRESETS_DATA[name])


def calculate_solar_heat_gain(params: Mapping[str, Any]) -> dict[str, Any]:
    """Calculate IEEE Std 738-2012 §4.4.5 solar geometry and conductor heat gain.

    Args:
        params: Mapping with keys:
            - ``diameter_m`` (float, m): Conductor outer diameter (default Drake 0.02814).
            - ``absorptivity`` (float, 0..1): Solar absorptivity ``alpha_s`` (default 0.8).
            - ``elevation_m`` (float, m): Conductor elevation ``H_e`` (default 0.0).
            - ``latitude_deg`` (float, deg): Site latitude in ``[-90, 90]``.
            - ``day_of_year`` (int): Day of year in ``[1, 366]``.
            - ``local_solar_time_h`` (float, h): Local solar time in ``[0, 24]``.
            - ``line_azimuth_deg`` (float, deg): Line azimuth from North ``[0, 360]``
              (default ``90.0`` for East-West).
            - ``atmosphere`` (str): ``"clear"`` (default) or ``"industrial"``.

    Returns:
        Dict with ``solar_altitude_deg``, ``solar_azimuth_deg``,
        ``effective_incidence_angle_deg``, ``q_s_irradiance_w_per_m2``,
        ``k_solar``, ``q_se_w_per_m2``, and ``q_s_w_per_m``.
    """
    cfg = _require_mapping(params, "params")
    diameter_m = _validate_finite_float(
        cfg.get("diameter_m", 0.02814),
        "diameter_m",
        strictly_positive=True,
        max_value=1.0,
    )
    absorptivity = _validate_finite_float(
        cfg.get("absorptivity", 0.8),
        "absorptivity",
        min_value=0.0,
        max_value=1.0,
    )
    elevation_m = _validate_finite_float(
        cfg.get("elevation_m", 0.0),
        "elevation_m",
        min_value=_MIN_ELEVATION_M,
        max_value=_MAX_ELEVATION_M,
    )
    latitude_deg = _validate_finite_float(
        cfg.get("latitude_deg"),
        "latitude_deg",
        min_value=-90.0,
        max_value=90.0,
    )
    day_of_year = _validate_int(
        cfg.get("day_of_year"),
        "day_of_year",
        min_value=1,
        max_value=366,
    )
    local_solar_time_h = _validate_finite_float(
        cfg.get("local_solar_time_h"),
        "local_solar_time_h",
        min_value=0.0,
        max_value=24.0,
    )
    line_azimuth_deg = _validate_finite_float(
        cfg.get("line_azimuth_deg", 90.0),
        "line_azimuth_deg",
        min_value=0.0,
        max_value=360.0,
    )
    atmosphere = cfg.get("atmosphere", "clear")
    if atmosphere == "clear":
        poly = _SOLAR_POLY_CLEAR
    elif atmosphere == "industrial":
        poly = _SOLAR_POLY_INDUSTRIAL
    else:
        raise ValueError(
            f"atmosphere must be 'clear' or 'industrial', got {atmosphere!r}"
        )

    lat_rad = math.radians(latitude_deg)
    omega_rad = math.radians((local_solar_time_h - 12.0) * 15.0)
    delta_rad = math.radians(
        23.4583 * math.sin(math.radians((284.0 + day_of_year) / 365.0 * 360.0))
    )

    sin_hc = math.cos(lat_rad) * math.cos(delta_rad) * math.cos(omega_rad) + math.sin(
        lat_rad
    ) * math.sin(delta_rad)
    hc_rad = math.asin(max(-1.0, min(1.0, sin_hc)))
    hc_deg = math.degrees(hc_rad)

    az_num = math.sin(omega_rad)
    az_den = math.sin(lat_rad) * math.cos(omega_rad) - math.cos(lat_rad) * math.tan(
        delta_rad
    )
    zc_deg = (math.degrees(math.atan2(az_num, az_den)) + 180.0) % 360.0
    zc_rad = math.radians(zc_deg)
    zl_rad = math.radians(line_azimuth_deg)

    cos_theta = max(-1.0, min(1.0, math.cos(hc_rad) * math.cos(zc_rad - zl_rad)))
    theta_rad = math.acos(cos_theta)
    sin_theta = math.sin(theta_rad)

    k_solar = math.fsum(
        (
            _K_SOLAR_C0,
            _K_SOLAR_C1 * elevation_m,
            _K_SOLAR_C2 * elevation_m * elevation_m,
        )
    )

    if hc_deg <= 0.0:
        q_s_irrad = 0.0
        q_se = 0.0
        q_s_w_per_m = 0.0
    else:
        q_s_irrad = max(
            0.0,
            math.fsum(coeff * (hc_deg**power) for power, coeff in enumerate(poly)),
        )
        q_se = k_solar * q_s_irrad
        q_s_w_per_m = absorptivity * q_se * sin_theta * diameter_m

    return {
        "solar_altitude_deg": hc_deg,
        "solar_azimuth_deg": zc_deg,
        "effective_incidence_angle_deg": math.degrees(theta_rad),
        "q_s_irradiance_w_per_m2": q_s_irrad,
        "k_solar": k_solar,
        "q_se_w_per_m2": q_se,
        "q_s_w_per_m": q_s_w_per_m,
    }


def calculate_steady_state_ampacity(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute exact IEEE Std 738-2012 steady-state thermal ampacity and heat balance.

    Args:
        params: Mapping with optional keys:
            - ``conductor`` (str | Mapping): Preset name or conductor parameter dict
              (default ``"drake_795_acsr"``).
            - ``ambient_temp_c`` (float, °C): Ambient air temperature (default 40.0).
            - ``wind_speed_m_per_s`` (float, m/s): Wind speed >= 0 (default 0.61).
            - ``wind_angle_deg`` (float, deg): Acute wind-to-line angle in [0, 90]
              (default 90.0).
            - ``q_solar_w_per_m2`` (float, W/m²): Effective solar irradiance ``Q_se``
              (default 1000.0 if no other solar field is supplied).
            - ``q_s_w_per_m`` (float, W/m): Direct solar heat gain per meter.
            - ``solar_geometry`` (Mapping): IEEE 738 §4.4.5 solar geometry dict.
            - ``t_max_c`` (float, °C): Override conductor max operating temperature.
            - ``elevation_m`` (float, m): Override elevation above sea level.
            - ``voltage_ll_kv`` (float, kV): Nominal line-to-line voltage.
            - ``n_conductors_per_phase`` (int): Sub-conductors per phase bundle.
            - ``i_terminal_limit_a`` (float, A): Optional substation terminal limit.

    Returns:
        Dict containing steady-state ampacity ``i_max_a`` (per conductor, A),
        circuit ampacities ``i_thermal_circuit_a`` / ``i_circuit_a`` (A),
        3-phase rating ``s_max_mva`` (MVA), full heat-balance terms (W/m),
        film air properties, Reynolds number, ``k_angle``, and limit flags.
    """
    cfg = _require_mapping(params, "params")
    spec = _parse_conductor_spec(cfg)
    ambient_temp_c, wind_speed, wind_angle_deg, q_s, solar_details = _parse_weather(
        cfg, spec
    )

    raw_term = cfg.get("i_terminal_limit_a")
    i_terminal_limit: float | None = (
        _validate_finite_float(raw_term, "i_terminal_limit_a", strictly_positive=True)
        if raw_term is not None
        else None
    )

    hb = _evaluate_heat_balance(
        spec=spec,
        t_c=spec.t_max_c,
        t_a=ambient_temp_c,
        wind_speed_m_per_s=wind_speed,
        wind_angle_deg=wind_angle_deg,
        q_s_w_per_m=q_s,
    )

    net_cooling = math.fsum((hb.q_c_w_per_m, hb.q_r_w_per_m, -hb.q_s_w_per_m))
    if spec.t_max_c <= ambient_temp_c or net_cooling <= 0.0:
        i_max_a = 0.0
        solar_exceeds_cooling = True
    else:
        i_max_a = math.sqrt(net_cooling / hb.r_tc_ohm_per_m)
        solar_exceeds_cooling = False

    i_thermal_circuit_a = i_max_a * spec.n_conductors_per_phase
    if i_terminal_limit is not None and i_thermal_circuit_a > i_terminal_limit:
        i_circuit_a = i_terminal_limit
        terminal_limited = True
    else:
        i_circuit_a = i_thermal_circuit_a
        terminal_limited = False

    s_max_mva = _SQRT_3 * spec.voltage_ll_kv * i_circuit_a / 1000.0

    result: dict[str, Any] = {
        "i_max_a": i_max_a,
        "i_thermal_circuit_a": i_thermal_circuit_a,
        "i_circuit_a": i_circuit_a,
        "s_max_mva": s_max_mva,
        "t_max_c": spec.t_max_c,
        "ambient_temp_c": ambient_temp_c,
        "t_film_c": hb.air.t_film_c,
        "mu_f_kg_per_m_s": hb.air.mu_f_kg_per_m_s,
        "rho_f_kg_per_m3": hb.air.rho_f_kg_per_m3,
        "k_f_w_per_m_c": hb.air.k_f_w_per_m_c,
        "reynolds_number": hb.reynolds_number,
        "k_angle": hb.k_angle,
        "q_cn_w_per_m": hb.q_cn_w_per_m,
        "q_c1_w_per_m": hb.q_c1_w_per_m,
        "q_c2_w_per_m": hb.q_c2_w_per_m,
        "q_c_w_per_m": hb.q_c_w_per_m,
        "convection_regime": hb.convection_regime,
        "q_r_w_per_m": hb.q_r_w_per_m,
        "q_s_w_per_m": hb.q_s_w_per_m,
        "net_cooling_w_per_m": net_cooling,
        "r_tc_ohm_per_m": hb.r_tc_ohm_per_m,
        "solar_exceeds_cooling": solar_exceeds_cooling,
        "terminal_limited": terminal_limited,
    }
    if solar_details is not None:
        result["solar_geometry_result"] = solar_details
    return result


def calculate_steady_state_temperature(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact inverse IEEE Std 738-2012 steady-state conductor temperature.

    Finds ``T_c`` via bracketed bisection (< 1e-9 °C) satisfying
    ``I^2 * R(T_c) + q_s = q_c(T_c) + q_r(T_c)``.

    Args:
        params: Mapping with required ``current_a`` (float >= 0, per conductor, A),
            optional ``conductor``, weather fields, and solar fields.

    Returns:
        Dict with ``t_conductor_c``, ``heat_balance_residual_w_per_m``,
        ``exceeds_t_max``, ``margin_to_t_max_c``, and full heat-balance terms.
    """
    cfg = _require_mapping(params, "params")
    spec = _parse_conductor_spec(cfg)
    current_a = _validate_finite_float(cfg.get("current_a"), "current_a", min_value=0.0)
    ambient_temp_c, wind_speed, wind_angle_deg, q_s, solar_details = _parse_weather(
        cfg, spec
    )
    k_angle = _k_angle_factor(wind_angle_deg)

    t_c = _solve_steady_state_temp_scalar(
        spec=spec,
        current_a=current_a,
        t_a=ambient_temp_c,
        wind_speed_m_per_s=wind_speed,
        k_angle=k_angle,
        q_s_w_per_m=q_s,
    )
    hb = _evaluate_heat_balance(
        spec=spec,
        t_c=t_c,
        t_a=ambient_temp_c,
        wind_speed_m_per_s=wind_speed,
        wind_angle_deg=wind_angle_deg,
        q_s_w_per_m=q_s,
    )
    q_joule = current_a * current_a * hb.r_tc_ohm_per_m
    residual = math.fsum((q_joule, hb.q_s_w_per_m, -hb.q_c_w_per_m, -hb.q_r_w_per_m))

    result: dict[str, Any] = {
        "current_a": current_a,
        "t_conductor_c": t_c,
        "t_max_c": spec.t_max_c,
        "exceeds_t_max": t_c > spec.t_max_c,
        "margin_to_t_max_c": spec.t_max_c - t_c,
        "heat_balance_residual_w_per_m": residual,
        "q_joule_w_per_m": q_joule,
        "q_s_w_per_m": hb.q_s_w_per_m,
        "q_c_w_per_m": hb.q_c_w_per_m,
        "q_r_w_per_m": hb.q_r_w_per_m,
        "r_tc_ohm_per_m": hb.r_tc_ohm_per_m,
        "convection_regime": hb.convection_regime,
    }
    if solar_details is not None:
        result["solar_geometry_result"] = solar_details
    return result


def simulate_transient_conductor_temperature(
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """Integrate IEEE Std 738-2012 §4.6 transient conductor thermal ODE via RK4.

    Solves ``m * C_p * dT_c/dt = I^2 * R(T_c) + q_s - q_c(T_c) - q_r(T_c)`` with
    sub-stepped 4th-order Runge-Kutta (``dt_s <= 1.0 s``).

    Args:
        params: Mapping with:
            - ``current_a`` (float >= 0, A): Step/contingency per-conductor current.
            - ``duration_s`` (float > 0, s): Simulation duration (<= 86,400 s).
            - ``initial_temp_c`` (float, °C) OR ``pre_contingency_current_a`` (float, A).
            - ``pre_contingency_weather`` (Mapping, optional): Weather before step.
            - ``dt_s`` (float, s): RK4 step size in ``(0, 1.0]`` (default 1.0).
            - ``record_interval_s`` (float, s, optional): Trajectory sampling interval.
            - ``t_limit_c`` (float, °C, optional): Compliance ceiling (default ``t_max_c``).
            - ``conductor``, weather, and solar fields.

    Returns:
        Dict with ``initial_temp_c``, ``final_temp_c``, ``peak_temp_c``,
        ``min_temp_c``, ``steady_state_temp_c``, ``t_limit_c``, ``compliant``,
        ``time_to_limit_s``, ``duration_s``, ``dt_s``, ``n_steps``, ``time_s``,
        and ``temperature_c``.
    """
    cfg = _require_mapping(params, "params")
    spec = _parse_conductor_spec(cfg)
    current_a = _validate_finite_float(cfg.get("current_a"), "current_a", min_value=0.0)
    duration_s = _validate_finite_float(
        cfg.get("duration_s"),
        "duration_s",
        strictly_positive=True,
        max_value=_MAX_TRANSIENT_DURATION_S,
    )
    dt_s = _validate_finite_float(
        cfg.get("dt_s", 1.0),
        "dt_s",
        strictly_positive=True,
        max_value=_MAX_DT_S,
    )

    ambient_temp_c, wind_speed, wind_angle_deg, q_s, _ = _parse_weather(cfg, spec)
    k_angle = _k_angle_factor(wind_angle_deg)
    initial_temp_c = _resolve_initial_temperature(
        cfg, spec, ambient_temp_c, wind_speed, k_angle, q_s
    )

    t_limit_c = (
        _validate_finite_float(
            cfg["t_limit_c"],
            "t_limit_c",
            min_value=_MIN_CONDUCTOR_TEMP_C,
            max_value=_MAX_CONDUCTOR_TEMP_C,
        )
        if cfg.get("t_limit_c") is not None
        else spec.t_max_c
    )

    raw_rec = cfg.get("record_interval_s")
    if raw_rec is not None:
        record_interval_s = _validate_finite_float(
            raw_rec, "record_interval_s", min_value=dt_s
        )
    else:
        record_interval_s = dt_s if duration_s <= 120.0 else 60.0

    n_full = int(duration_s // dt_s)
    rem = duration_s - n_full * dt_s
    if rem < 1e-12:
        rem = 0.0
    n_steps = n_full + (1 if rem > 0.0 else 0)

    t_c = initial_temp_c
    t_peak = initial_temp_c
    t_min = initial_temp_c
    time_to_limit_s: float | None = 0.0 if initial_temp_c > t_limit_c else None

    times: list[float] = [0.0]
    temps: list[float] = [initial_temp_c]
    next_record_t = record_interval_s
    elapsed = 0.0

    for step_idx in range(n_steps):
        h = rem if (rem > 0.0 and step_idx == n_steps - 1) else dt_s
        prev_t = t_c
        prev_elapsed = elapsed
        t_c = _rk4_step(
            spec, t_c, current_a, ambient_temp_c, wind_speed, k_angle, q_s, h
        )
        elapsed = duration_s if step_idx == n_steps - 1 else (step_idx + 1) * dt_s

        if t_c > t_peak:
            t_peak = t_c
        if t_c < t_min:
            t_min = t_c

        if time_to_limit_s is None and t_c > t_limit_c:
            denom = t_c - prev_t
            frac = (t_limit_c - prev_t) / denom if denom > 0.0 else 1.0
            time_to_limit_s = prev_elapsed + h * max(0.0, min(1.0, frac))

        if step_idx == n_steps - 1 or elapsed + 1e-9 >= next_record_t:
            times.append(elapsed)
            temps.append(t_c)
            while next_record_t <= elapsed + 1e-9:
                next_record_t += record_interval_s

    steady_state_temp_c = _solve_steady_state_temp_scalar(
        spec, current_a, ambient_temp_c, wind_speed, k_angle, q_s
    )

    return {
        "current_a": current_a,
        "initial_temp_c": initial_temp_c,
        "final_temp_c": t_c,
        "peak_temp_c": t_peak,
        "min_temp_c": t_min,
        "steady_state_temp_c": steady_state_temp_c,
        "t_limit_c": t_limit_c,
        "compliant": t_peak <= t_limit_c + 1e-9,
        "time_to_limit_s": time_to_limit_s,
        "duration_s": duration_s,
        "dt_s": dt_s,
        "n_steps": n_steps,
        "time_s": times,
        "temperature_c": temps,
    }


def calculate_emergency_rating(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute exact IEEE Std 738-2012 Short-Term Emergency Rating (STER).

    Finds the constant emergency current ``I_emerg`` via safeguarded bracketed
    root-finding such that ``T_c(duration_s) == t_emerg_max_c`` within ``< 1e-6 °C``.

    Args:
        params: Mapping with:
            - ``duration_s`` (float > 0, s): Emergency duration (e.g., 900 or 1800 s).
            - ``initial_temp_c`` (float, °C) OR ``pre_contingency_current_a`` (float, A).
            - ``pre_contingency_weather`` (Mapping, optional): Pre-fault weather.
            - ``t_emerg_max_c`` (float, °C): Emergency conductor limit (default ``t_max_c``).
            - ``dt_s`` (float, s): RK4 step size in ``(0, 1.0]`` (default 1.0).
            - ``i_terminal_limit_a`` (float, A, optional): Terminal equipment limit.
            - ``conductor``, weather, and solar fields.

    Returns:
        Dict with ``i_emerg_a``, ``i_emerg_thermal_circuit_a``, ``i_emerg_circuit_a``,
        ``s_emerg_mva``, steady-state benchmarks, ``emergency_uplift_ratio``,
        ``initial_temp_c``, ``t_emerg_max_c``, ``final_temp_c``, ``peak_temp_c``,
        ``temp_error_c``, ``already_exceeds_limit``, ``solar_exceeds_limit``,
        and ``terminal_limited``.
    """
    cfg = _require_mapping(params, "params")
    spec = _parse_conductor_spec(cfg)
    duration_s = _validate_finite_float(
        cfg.get("duration_s"),
        "duration_s",
        strictly_positive=True,
        max_value=_MAX_TRANSIENT_DURATION_S,
    )
    dt_s = _validate_finite_float(
        cfg.get("dt_s", 1.0),
        "dt_s",
        strictly_positive=True,
        max_value=_MAX_DT_S,
    )
    t_emerg_max_c = (
        _validate_finite_float(
            cfg["t_emerg_max_c"],
            "t_emerg_max_c",
            min_value=_MIN_CONDUCTOR_TEMP_C,
            max_value=_MAX_CONDUCTOR_TEMP_C,
        )
        if cfg.get("t_emerg_max_c") is not None
        else spec.t_max_c
    )
    # Guard that resistance is strictly positive at emergency ceiling.
    _resistance_at_temp(spec, t_emerg_max_c)

    raw_term = cfg.get("i_terminal_limit_a")
    i_terminal_limit: float | None = (
        _validate_finite_float(raw_term, "i_terminal_limit_a", strictly_positive=True)
        if raw_term is not None
        else None
    )

    ambient_temp_c, wind_speed, wind_angle_deg, q_s, _ = _parse_weather(cfg, spec)
    k_angle = _k_angle_factor(wind_angle_deg)
    initial_temp_c = _resolve_initial_temperature(
        cfg, spec, ambient_temp_c, wind_speed, k_angle, q_s
    )

    i_ss_normal, _ = _steady_state_ampacity_fast(
        spec, spec.t_max_c, ambient_temp_c, wind_speed, k_angle, q_s
    )
    i_ss_emerg, _ = _steady_state_ampacity_fast(
        spec, t_emerg_max_c, ambient_temp_c, wind_speed, k_angle, q_s
    )

    already_exceeds_limit = initial_temp_c > t_emerg_max_c
    solar_exceeds_limit = False

    if already_exceeds_limit:
        i_emerg_a = 0.0
        final_temp_c, peak_temp_c = _integrate_transient_endpoint(
            spec,
            initial_temp_c,
            0.0,
            ambient_temp_c,
            wind_speed,
            k_angle,
            q_s,
            duration_s,
            dt_s,
        )
    elif abs(initial_temp_c - t_emerg_max_c) <= 1e-12:
        i_emerg_a = i_ss_emerg
        final_temp_c, peak_temp_c = _integrate_transient_endpoint(
            spec,
            initial_temp_c,
            i_emerg_a,
            ambient_temp_c,
            wind_speed,
            k_angle,
            q_s,
            duration_s,
            dt_s,
        )
        solar_exceeds_limit = i_emerg_a == 0.0
    else:
        t_zero_end, t_zero_peak = _integrate_transient_endpoint(
            spec,
            initial_temp_c,
            0.0,
            ambient_temp_c,
            wind_speed,
            k_angle,
            q_s,
            duration_s,
            dt_s,
        )
        if t_zero_end >= t_emerg_max_c:
            i_emerg_a = 0.0
            final_temp_c = t_zero_end
            peak_temp_c = t_zero_peak
            solar_exceeds_limit = True
        else:
            lo = 0.0
            f_lo = t_zero_end - t_emerg_max_c  # strictly < 0
            hi = max(i_ss_emerg * 1.25, 250.0)
            while True:
                t_hi_end, _ = _integrate_transient_endpoint(
                    spec,
                    initial_temp_c,
                    hi,
                    ambient_temp_c,
                    wind_speed,
                    k_angle,
                    q_s,
                    duration_s,
                    dt_s,
                )
                f_hi = t_hi_end - t_emerg_max_c
                if f_hi >= 0.0:
                    break
                lo = hi
                f_lo = f_hi
                hi *= 2.0
                if hi > 1e7:
                    raise ValueError("Failed to bracket emergency rating within 10 MA")

            # Safeguarded secant-bisection for fast, strictly bracketed convergence.
            best_i = 0.5 * (lo + hi)
            for iter_idx in range(80):
                if (hi - lo) <= _STER_CURRENT_TOL_A:
                    best_i = 0.5 * (lo + hi)
                    break
                # Attempt secant interpolation on even iterations if well-conditioned;
                # fall back to midpoint if outside safe interior band [10%, 90%].
                denom = f_hi - f_lo
                if iter_idx % 3 != 2 and denom > 1e-15:
                    cand = lo - f_lo * (hi - lo) / denom
                    margin = 0.05 * (hi - lo)
                    if not (lo + margin < cand < hi - margin):
                        cand = 0.5 * (lo + hi)
                else:
                    cand = 0.5 * (lo + hi)

                t_cand_end, _ = _integrate_transient_endpoint(
                    spec,
                    initial_temp_c,
                    cand,
                    ambient_temp_c,
                    wind_speed,
                    k_angle,
                    q_s,
                    duration_s,
                    dt_s,
                )
                f_cand = t_cand_end - t_emerg_max_c
                best_i = cand
                if abs(f_cand) <= _STER_TEMP_TOL_C:
                    break
                if f_cand < 0.0:
                    lo = cand
                    f_lo = f_cand
                else:
                    hi = cand
                    f_hi = f_cand

            i_emerg_a = best_i
            final_temp_c, peak_temp_c = _integrate_transient_endpoint(
                spec,
                initial_temp_c,
                i_emerg_a,
                ambient_temp_c,
                wind_speed,
                k_angle,
                q_s,
                duration_s,
                dt_s,
            )

    i_emerg_thermal_circuit_a = i_emerg_a * spec.n_conductors_per_phase
    if i_terminal_limit is not None and i_emerg_thermal_circuit_a > i_terminal_limit:
        i_emerg_circuit_a = i_terminal_limit
        terminal_limited = True
    else:
        i_emerg_circuit_a = i_emerg_thermal_circuit_a
        terminal_limited = False

    s_emerg_mva = _SQRT_3 * spec.voltage_ll_kv * i_emerg_circuit_a / 1000.0
    uplift_ratio = i_emerg_a / i_ss_normal if i_ss_normal > 0.0 else 0.0

    return {
        "i_emerg_a": i_emerg_a,
        "i_emerg_thermal_circuit_a": i_emerg_thermal_circuit_a,
        "i_emerg_circuit_a": i_emerg_circuit_a,
        "s_emerg_mva": s_emerg_mva,
        "i_steady_state_normal_a": i_ss_normal,
        "i_steady_state_at_emerg_temp_a": i_ss_emerg,
        "emergency_uplift_ratio": uplift_ratio,
        "initial_temp_c": initial_temp_c,
        "t_emerg_max_c": t_emerg_max_c,
        "final_temp_c": final_temp_c,
        "peak_temp_c": peak_temp_c,
        "temp_error_c": abs(final_temp_c - t_emerg_max_c),
        "duration_s": duration_s,
        "dt_s": dt_s,
        "already_exceeds_limit": already_exceeds_limit,
        "solar_exceeds_limit": solar_exceeds_limit,
        "terminal_limited": terminal_limited,
    }


def calculate_dynamic_line_rating(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run conservative probabilistic DLR vs SLR corridor congestion-relief analysis.

    Supports hourly (8,760h) or 15-min (35,040-step) weather and renewable
    generation series, applying weather-forecast uncertainty margins and optional
    substation terminal equipment caps.

    Args:
        params: Mapping with:
            - ``ambient_temp_c`` (Sequence[float], °C): Ambient temperature series.
            - ``wind_speed_m_per_s`` (Sequence[float], m/s): Wind speed series >= 0.
            - ``generation_mw`` (Sequence[float], MW): Renewable corridor generation >= 0.
            - ``wind_angle_deg`` (Sequence[float] | float, deg): Wind angle in [0, 90]
              (default 90.0).
            - ``q_solar_w_per_m2`` (Sequence[float] | float, W/m²): Effective solar
              irradiance >= 0 (default 0.0).
            - ``electricity_price_eur_per_mwh`` (Sequence[float] | float, EUR/MWh):
              Value of avoided curtailment/redispatch (default 0.0).
            - ``co2_intensity_kg_per_mwh`` (Sequence[float] | float, kgCO2/MWh):
              Marginal displaced grid emissions >= 0 (default 0.0).
            - ``timestep_hours`` (float > 0, h): Step duration (1.0 hourly, 0.25 15-min).
            - ``power_factor`` (float in (0, 1]): Corridor power factor (default 1.0).
            - ``wind_speed_derate_factor`` (float in (0, 1]): Conservative wind
              forecast multiplier (default 1.0).
            - ``ambient_temp_margin_c`` (float >= 0, °C): Conservative upward ambient
              temperature buffer (default 0.0).
            - ``solar_margin_factor`` (float >= 1.0): Conservative upward solar
              irradiance multiplier (default 1.0).
            - ``rating_confidence_factor`` (float in (0, 1]): Probabilistic ampacity
              confidence multiplier (default 1.0).
            - ``i_terminal_limit_a`` (float > 0, A, optional): Substation terminal
              equipment ceiling (CT / breaker / wave-trap) per circuit.
            - ``slr_weather`` (Mapping, optional): Custom SLR design weather
              (defaults to IEEE 40 °C, 0.61 m/s, 90°, 1000 W/m²).
            - ``i_slr_a`` (float > 0, A, optional): Explicit per-conductor SLR override.
            - ``include_timeseries`` (bool): Include step-by-step lists (default True).
            - ``conductor`` (str | Mapping, optional): Conductor preset or spec dict.

    Returns:
        Dict with SLR & DLR baseline metrics, exact ``math.fsum`` energy conservation
        totals (MWh), curtailment avoided (MWh, %), redispatch cost saved (EUR),
        CO2 avoided (tCO2), uplift ratio statistics (min/p10/mean/p50/p90/max),
        hours where ``I_dlr < I_slr``, safety warnings, and optional timeseries.
    """
    cfg = _require_mapping(params, "params")
    spec = _parse_conductor_spec(cfg)

    ambient_series = _validate_float_sequence(
        cfg.get("ambient_temp_c"),
        "ambient_temp_c",
        min_value=_MIN_AMBIENT_TEMP_C,
        max_value=_MAX_AMBIENT_TEMP_C,
    )
    n_steps = len(ambient_series)

    wind_series = _validate_float_sequence(
        cfg.get("wind_speed_m_per_s"),
        "wind_speed_m_per_s",
        min_value=0.0,
        max_value=_MAX_WIND_SPEED_M_PER_S,
        expected_length=n_steps,
    )
    generation_series = _validate_float_sequence(
        cfg.get("generation_mw"),
        "generation_mw",
        min_value=0.0,
        expected_length=n_steps,
    )
    angle_series = _expand_scalar_or_sequence(
        cfg.get("wind_angle_deg"),
        "wind_angle_deg",
        n_steps,
        default=_DEFAULT_SLR_WIND_ANGLE_DEG,
        min_value=0.0,
        max_value=90.0,
    )
    solar_series = _expand_scalar_or_sequence(
        cfg.get("q_solar_w_per_m2"),
        "q_solar_w_per_m2",
        n_steps,
        default=0.0,
        min_value=0.0,
    )
    price_series = _expand_scalar_or_sequence(
        cfg.get("electricity_price_eur_per_mwh"),
        "electricity_price_eur_per_mwh",
        n_steps,
        default=0.0,
    )
    co2_series = _expand_scalar_or_sequence(
        cfg.get("co2_intensity_kg_per_mwh"),
        "co2_intensity_kg_per_mwh",
        n_steps,
        default=0.0,
        min_value=0.0,
    )

    timestep_hours = _validate_finite_float(
        cfg.get("timestep_hours", 1.0),
        "timestep_hours",
        strictly_positive=True,
        max_value=24.0,
    )
    power_factor = _validate_finite_float(
        cfg.get("power_factor", 1.0),
        "power_factor",
        min_value=0.0,
        max_value=1.0,
        allow_min_equal=False,
    )
    wind_derate = _validate_finite_float(
        cfg.get("wind_speed_derate_factor", 1.0),
        "wind_speed_derate_factor",
        min_value=0.0,
        max_value=1.0,
        allow_min_equal=False,
    )
    temp_margin_c = _validate_finite_float(
        cfg.get("ambient_temp_margin_c", 0.0),
        "ambient_temp_margin_c",
        min_value=0.0,
        max_value=50.0,
    )
    solar_margin = _validate_finite_float(
        cfg.get("solar_margin_factor", 1.0),
        "solar_margin_factor",
        min_value=1.0,
        max_value=3.0,
    )
    confidence_factor = _validate_finite_float(
        cfg.get("rating_confidence_factor", 1.0),
        "rating_confidence_factor",
        min_value=0.0,
        max_value=1.0,
        allow_min_equal=False,
    )
    raw_term = cfg.get("i_terminal_limit_a")
    i_terminal_limit: float | None = (
        _validate_finite_float(raw_term, "i_terminal_limit_a", strictly_positive=True)
        if raw_term is not None
        else None
    )
    include_timeseries = _validate_bool(
        cfg.get("include_timeseries", True), "include_timeseries"
    )

    # Resolve Static Line Rating (SLR) baseline.
    has_slr_override = "i_slr_a" in cfg and cfg["i_slr_a"] is not None
    has_slr_weather = "slr_weather" in cfg and cfg["slr_weather"] is not None
    if has_slr_override and has_slr_weather:
        raise ValueError("Provide either i_slr_a or slr_weather, not both")

    if has_slr_override:
        i_slr_cond_a = _validate_finite_float(
            cfg["i_slr_a"], "i_slr_a", strictly_positive=True
        )
    else:
        slr_weather_map = (
            _require_mapping(cfg["slr_weather"], "slr_weather")
            if has_slr_weather
            else {}
        )
        slr_ta, slr_vw, slr_phi, slr_qs, _ = _parse_weather(slr_weather_map, spec)
        i_slr_cond_a, _ = _steady_state_ampacity_fast(
            spec, spec.t_max_c, slr_ta, slr_vw, _k_angle_factor(slr_phi), slr_qs
        )

    i_slr_thermal_circuit_a = i_slr_cond_a * spec.n_conductors_per_phase
    i_slr_circuit_a = (
        min(i_slr_thermal_circuit_a, i_terminal_limit)
        if i_terminal_limit is not None
        else i_slr_thermal_circuit_a
    )
    mw_per_amp = _SQRT_3 * spec.voltage_ll_kv * power_factor / 1000.0
    p_slr_mw = i_slr_circuit_a * mw_per_amp

    # Step-by-step DLR evaluation and corridor dispatch.
    i_dlr_circuit_list: list[float] = []
    p_dlr_mw_list: list[float] = []
    exp_slr_mw_list: list[float] = []
    curt_slr_mw_list: list[float] = []
    exp_dlr_mw_list: list[float] = []
    curt_dlr_mw_list: list[float] = []
    dlr_below_slr_mask: list[bool] = []
    uplift_ratios: list[float] = []

    gen_mwh_steps: list[float] = []
    exp_slr_mwh_steps: list[float] = []
    curt_slr_mwh_steps: list[float] = []
    exp_dlr_mwh_steps: list[float] = []
    curt_dlr_mwh_steps: list[float] = []
    delta_curt_mwh_steps: list[float] = []
    cost_saved_eur_steps: list[float] = []
    co2_avoided_tco2_steps: list[float] = []

    steps_dlr_below_slr = 0
    steps_terminal_limited = 0
    steps_solar_exceeds_cooling = 0
    slr_congested_steps = 0
    dlr_congested_steps = 0

    alpha_d = spec.absorptivity * spec.diameter_m
    n_bundle = spec.n_conductors_per_phase

    # Cache K_angle when wind angle is constant across timesteps (common case).
    last_angle: float | None = None
    cached_k_angle = 1.0

    for idx in range(n_steps):
        t_a_eff = ambient_series[idx] + temp_margin_c
        v_w_eff = wind_series[idx] * wind_derate
        angle = angle_series[idx]
        if angle != last_angle:
            cached_k_angle = _k_angle_factor(angle)
            last_angle = angle
        q_s_eff = alpha_d * solar_series[idx] * solar_margin

        i_raw_cond, solar_exceeds = _steady_state_ampacity_fast(
            spec, spec.t_max_c, t_a_eff, v_w_eff, cached_k_angle, q_s_eff
        )
        if solar_exceeds:
            steps_solar_exceeds_cooling += 1

        i_dlr_thermal_circuit = i_raw_cond * confidence_factor * n_bundle
        if i_terminal_limit is not None and i_dlr_thermal_circuit > i_terminal_limit:
            i_dlr_circuit = i_terminal_limit
            steps_terminal_limited += 1
        else:
            i_dlr_circuit = i_dlr_thermal_circuit

        p_dlr_mw = i_dlr_circuit * mw_per_amp
        below_slr = i_dlr_circuit < i_slr_circuit_a - 1e-9
        if below_slr:
            steps_dlr_below_slr += 1

        ratio = i_dlr_circuit / i_slr_circuit_a if i_slr_circuit_a > 0.0 else 0.0
        uplift_ratios.append(ratio)

        gen_mw = generation_series[idx]
        if gen_mw > p_slr_mw:
            exp_slr_mw = p_slr_mw
            curt_slr_mw = gen_mw - p_slr_mw
            slr_congested_steps += 1
        else:
            exp_slr_mw = gen_mw
            curt_slr_mw = 0.0

        if gen_mw > p_dlr_mw:
            exp_dlr_mw = p_dlr_mw
            curt_dlr_mw = gen_mw - p_dlr_mw
            dlr_congested_steps += 1
        else:
            exp_dlr_mw = gen_mw
            curt_dlr_mw = 0.0

        gen_mwh = gen_mw * timestep_hours
        exp_slr_mwh = exp_slr_mw * timestep_hours
        curt_slr_mwh = curt_slr_mw * timestep_hours
        exp_dlr_mwh = exp_dlr_mw * timestep_hours
        curt_dlr_mwh = curt_dlr_mw * timestep_hours
        delta_curt_mwh = (curt_slr_mw - curt_dlr_mw) * timestep_hours

        gen_mwh_steps.append(gen_mwh)
        exp_slr_mwh_steps.append(exp_slr_mwh)
        curt_slr_mwh_steps.append(curt_slr_mwh)
        exp_dlr_mwh_steps.append(exp_dlr_mwh)
        curt_dlr_mwh_steps.append(curt_dlr_mwh)
        delta_curt_mwh_steps.append(delta_curt_mwh)
        cost_saved_eur_steps.append(delta_curt_mwh * price_series[idx])
        co2_avoided_tco2_steps.append(delta_curt_mwh * co2_series[idx] / 1000.0)

        if include_timeseries:
            i_dlr_circuit_list.append(i_dlr_circuit)
            p_dlr_mw_list.append(p_dlr_mw)
            exp_slr_mw_list.append(exp_slr_mw)
            curt_slr_mw_list.append(curt_slr_mw)
            exp_dlr_mw_list.append(exp_dlr_mw)
            curt_dlr_mw_list.append(curt_dlr_mw)
            dlr_below_slr_mask.append(below_slr)

    total_generation_mwh = math.fsum(gen_mwh_steps)
    slr_exported_mwh = math.fsum(exp_slr_mwh_steps)
    slr_curtailed_mwh = math.fsum(curt_slr_mwh_steps)
    dlr_exported_mwh = math.fsum(exp_dlr_mwh_steps)
    dlr_curtailed_mwh = math.fsum(curt_dlr_mwh_steps)
    curtailment_avoided_mwh = math.fsum(delta_curt_mwh_steps)
    curtailment_avoided_pct = (
        (curtailment_avoided_mwh / slr_curtailed_mwh) * 100.0
        if slr_curtailed_mwh > 0.0
        else 0.0
    )
    redispatch_cost_saved_eur = math.fsum(cost_saved_eur_steps)
    co2_avoided_tco2 = math.fsum(co2_avoided_tco2_steps)

    slr_conservation_error_mwh = abs(
        math.fsum((total_generation_mwh, -slr_exported_mwh, -slr_curtailed_mwh))
    )
    dlr_conservation_error_mwh = abs(
        math.fsum((total_generation_mwh, -dlr_exported_mwh, -dlr_curtailed_mwh))
    )

    sorted_ratios = sorted(uplift_ratios)
    uplift_stats = {
        "min": sorted_ratios[0],
        "p10": _quantile_linear(sorted_ratios, 0.10),
        "mean": math.fsum(uplift_ratios) / n_steps,
        "median": _quantile_linear(sorted_ratios, 0.50),
        "p90": _quantile_linear(sorted_ratios, 0.90),
        "max": sorted_ratios[-1],
    }

    hours_dlr_below_slr = steps_dlr_below_slr * timestep_hours
    hours_terminal_limited = steps_terminal_limited * timestep_hours
    congestion_hours_relieved = (
        slr_congested_steps - dlr_congested_steps
    ) * timestep_hours

    safety_warnings: list[str] = []
    if steps_dlr_below_slr > 0:
        safety_warnings.append(
            f"CRITICAL_SLR_THERMAL_RISK: Dynamic line rating fell below static line "
            f"rating in {steps_dlr_below_slr} steps ({hours_dlr_below_slr:.2f} h, "
            f"min uplift ratio {uplift_stats['min']:.3f}); operating at SLR would "
            f"exceed conductor T_max ({spec.t_max_c:.1f} °C)."
        )
    if steps_solar_exceeds_cooling > 0:
        safety_warnings.append(
            f"ZERO_THERMAL_AMPACITY: Solar/ambient heating equaled or exceeded "
            f"conductor cooling at T_max ({spec.t_max_c:.1f} °C) in "
            f"{steps_solar_exceeds_cooling} steps."
        )

    result: dict[str, Any] = {
        "n_steps": n_steps,
        "timestep_hours": timestep_hours,
        "total_hours": n_steps * timestep_hours,
        "i_slr_per_conductor_a": i_slr_cond_a,
        "i_slr_circuit_a": i_slr_circuit_a,
        "p_slr_mw": p_slr_mw,
        "i_terminal_limit_a": i_terminal_limit,
        "total_generation_mwh": total_generation_mwh,
        "slr_exported_mwh": slr_exported_mwh,
        "slr_curtailed_mwh": slr_curtailed_mwh,
        "dlr_exported_mwh": dlr_exported_mwh,
        "dlr_curtailed_mwh": dlr_curtailed_mwh,
        "slr_conservation_error_mwh": slr_conservation_error_mwh,
        "dlr_conservation_error_mwh": dlr_conservation_error_mwh,
        "curtailment_avoided_mwh": curtailment_avoided_mwh,
        "curtailment_avoided_pct": curtailment_avoided_pct,
        "redispatch_cost_saved_eur": redispatch_cost_saved_eur,
        "co2_avoided_tco2": co2_avoided_tco2,
        "dlr_uplift_ratio": uplift_stats,
        "steps_dlr_below_slr": steps_dlr_below_slr,
        "hours_dlr_below_slr": hours_dlr_below_slr,
        "fraction_dlr_below_slr": steps_dlr_below_slr / n_steps,
        "steps_terminal_limited": steps_terminal_limited,
        "hours_terminal_limited": hours_terminal_limited,
        "steps_solar_exceeds_cooling": steps_solar_exceeds_cooling,
        "slr_congested_steps": slr_congested_steps,
        "dlr_congested_steps": dlr_congested_steps,
        "congestion_hours_relieved": congestion_hours_relieved,
        "safety_warnings": safety_warnings,
    }

    if include_timeseries:
        result["timeseries"] = {
            "i_dlr_circuit_a": i_dlr_circuit_list,
            "p_dlr_mw": p_dlr_mw_list,
            "exported_slr_mw": exp_slr_mw_list,
            "curtailed_slr_mw": curt_slr_mw_list,
            "exported_dlr_mw": exp_dlr_mw_list,
            "curtailed_dlr_mw": curt_dlr_mw_list,
            "dlr_below_slr_mask": dlr_below_slr_mask,
        }

    return result
