"""BIPV Vertical-Facade Perez Irradiance & Electrochromic Smart-Glazing Co-Simulation Engine.

Pure stdlib-only calculation module (zero DB, zero I/O, zero third-party imports,
deterministic, dict-in / dict-out, ``math.fsum`` exclusively, full ``mypy --strict``).

Models commercial high-rise and EU EPBD 2024/1275 Zero-Emission Buildings (ZEB)
combining vertical/tilted Building-Integrated Photovoltaics (BIPV) facades with
dynamic Electrochromic (EC) smart glazing and coupled zone thermal-mass HVAC:

1. Anisotropic Perez (1990) Sky-Diffuse Facade Irradiance & BIPV Physics:
   - Full Perez (1990) Table 6 (all-sites composite) 8-bin sky clearness
     (``epsilon``) and sky brightness (``delta``) coefficients (``F1``, ``F2``)
     yielding exact Plane-of-Array (POA) beam, circumsolar, isotropic diffuse,
     horizon-brightening, and ground-reflected irradiance across arbitrary facade
     azimuths (0..360 deg) and tilts (0..90 deg, including vertical 90 deg facades).
   - Kasten-Young (1989) relative optical air mass, Brandemuehl-Beckman (1980)
     effective diffuse/ground incidence angles, Martin-Ruiz (2001) and ASHRAE
     Incidence-Angle Modifiers (IAM), exact 2D Hottel crossed-string overhang sky
     view factor, profile-angle horizontal overhang shading, and horizon elevation
     occlusion.
   - Insulated-back BIPV cell temperature via Faiman (IEC 61853-2) or installed
     NOCT (INOCT) models, temperature-derated DC/AC power with soiling and optional
     inverter clipping, and multi-orientation N/E/S/W BIPV facade aggregation.

2. Electrochromic Smart-Glazing Daylight, SHGC & Coupled Building HVAC Optimization:
   - Multi-state electrochromic glazing (``clear`` / ``low_tint`` / ``mid_tint`` /
     ``dark_tint`` with exact ``(SHGC, T_vis, U_value)`` tuples, plus continuous
     convex-hull tint interpolation or optional pure discrete tint snapping):
     computes interior workplane illuminance (lux), simplified Wienold-Christoffersen
     Daylight Glare Probability (DGP) proxy, glare compliance / soft penalties,
     continuous daylight-responsive artificial lighting dimming + waste-heat coupling,
     and glazing solar heat gain.
   - Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick
     double-ended priority queue with lazy exponential-decay scaling, automatic
     renormalization, exact ``gamma == 0`` decoupling, and Fenchel-Rockafellar
     dual-primal recovery) co-optimizing zone 1R1C thermal-mass HVAC cooling/heating,
     per-timestep optimal electrochromic tint state, and BIPV self-consumption /
     export / curtailment against time-varying (including negative) electricity
     tariffs and comfort bounds ``[T_min, T_max]``.

3. Baseline-Delta KPIs & Numerical Integrity:
   - Static clear-glazing + no-BIPV baseline enforcing an exact backward terminal
     thermal feasibility envelope so ``optimized_total_cost_eur <= baseline_total_cost_eur``
     unconditionally whenever static clear glazing is thermally feasible.
   - Reports BIPV generation, self-consumption / self-sufficiency ratios, cooling /
     heating / lighting energy breakdowns, glare hours eliminated, net electricity
     bill savings (EUR and %), CO2 reduction (kg CO2e), thermal balance residual,
     and primal-dual dispatch-vs-economics parity (< 1e-9 EUR).
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

# ---------------------------------------------------------------------------
# Physical constants & numerical tolerances
# ---------------------------------------------------------------------------
_HOURS_PER_YEAR: Final[float] = 8760.0
_SOLAR_CONSTANT_W_M2: Final[float] = 1367.0
_PEREZ_KAPPA: Final[float] = 1.041
_COS_85_DEG: Final[float] = math.cos(math.radians(85.0))
_STC_IRRADIANCE_W_M2: Final[float] = 1000.0
_STC_CELL_TEMP_C: Final[float] = 25.0

_PHI_TAYLOR_THRESHOLD: Final[float] = 1e-3
_SCALE_RENORM_LOW: Final[float] = 1e-15
_SCALE_RENORM_HIGH: Final[float] = 1e15
_COLLAPSE_WIDTH_TOL: Final[float] = 1e-30
_COLLAPSE_SLOPE_MAX: Final[float] = 1e30
_GAMMA_DECOUPLE_TOL: Final[float] = 1e-12
_GAMMA_EXP_CUTOFF: Final[float] = math.log(_GAMMA_DECOUPLE_TOL)
_HULL_X_TOL: Final[float] = 1e-12
_HULL_SLOPE_TOL: Final[float] = 1e-12
_KKT_REL_TOL: Final[float] = 1e-11
_FEAS_TOL: Final[float] = 1e-8
_MIN_TEMP_C: Final[float] = -80.0
_MAX_TEMP_C: Final[float] = 100.0

# ---------------------------------------------------------------------------
# Perez (1990) Table 6 — All-sites composite 8 clearness bins & coefficients
# Reference: Perez et al., Solar Energy 44(5), 271-289 (1990)
# ---------------------------------------------------------------------------
PEREZ_1990_CLEARNESS_BINS: Final[tuple[float, ...]] = (
    1.065,
    1.230,
    1.500,
    1.950,
    2.800,
    4.500,
    6.200,
)

# Each row: (f11, f12, f13, f21, f22, f23) for clearness bins 1..8
PEREZ_1990_COEFFICIENTS: Final[
    tuple[tuple[float, float, float, float, float, float], ...]
] = (
    (-0.008, 0.588, -0.062, -0.060, 0.072, -0.022),
    (0.130, 0.683, -0.151, -0.019, 0.066, -0.029),
    (0.330, 0.487, -0.221, 0.055, -0.064, -0.026),
    (0.568, 0.187, -0.295, 0.109, -0.152, -0.014),
    (0.873, -0.392, -0.362, 0.226, -0.462, 0.001),
    (1.132, -1.237, -0.412, 0.288, -0.823, 0.056),
    (1.060, -1.600, -0.359, 0.264, -1.127, 0.131),
    (0.678, -0.327, -0.250, 0.156, -1.377, 0.251),
)

# ---------------------------------------------------------------------------
# Default 4-state commercial electrochromic glazing (SageGlass / IGDB IGU)
# ---------------------------------------------------------------------------
DEFAULT_ELECTROCHROMIC_STATES: Final[tuple[dict[str, Any], ...]] = (
    {"name": "clear", "shgc": 0.41, "t_vis": 0.60, "u_value_w_m2k": 1.10},
    {"name": "low_tint", "shgc": 0.19, "t_vis": 0.18, "u_value_w_m2k": 1.10},
    {"name": "mid_tint", "shgc": 0.12, "t_vis": 0.06, "u_value_w_m2k": 1.10},
    {"name": "dark_tint", "shgc": 0.09, "t_vis": 0.01, "u_value_w_m2k": 1.10},
)

# Default physical / economic parameters
_DEFAULT_FACADE_AZIMUTH_DEG: Final[float] = 180.0
_DEFAULT_FACADE_TILT_DEG: Final[float] = 90.0
_DEFAULT_GROUND_ALBEDO: Final[float] = 0.20
_DEFAULT_IAM_AR: Final[float] = 0.16
_DEFAULT_IAM_B0: Final[float] = 0.05
_DEFAULT_FACADE_HEIGHT_M: Final[float] = 3.0
_DEFAULT_BIPV_AREA_M2: Final[float] = 100.0
_DEFAULT_BIPV_EFFICIENCY_STC: Final[float] = 0.18
_DEFAULT_BIPV_TEMP_COEFF_PER_C: Final[float] = -0.0038
_DEFAULT_FAIMAN_U0: Final[float] = 15.0  # Insulated-back BIPV W/(m^2*K)
_DEFAULT_FAIMAN_U1: Final[float] = 3.5  # Insulated-back BIPV W/(m^2*K*(m/s))
_DEFAULT_BIPV_INOCT_C: Final[float] = 55.0  # Insulated-back installed NOCT
_DEFAULT_SOILING_LOSS: Final[float] = 0.02
_DEFAULT_INVERTER_EFFICIENCY: Final[float] = 0.96
_DEFAULT_WINDOW_AREA_M2: Final[float] = 60.0
_DEFAULT_WINDOW_FRAME_FRACTION: Final[float] = 0.10
_DEFAULT_LUMINOUS_EFFICACY_LM_W: Final[float] = 105.0
_DEFAULT_DAYLIGHT_TRANSFER_FACTOR: Final[float] = 0.15
_DEFAULT_TARGET_ILLUMINANCE_LUX: Final[float] = 500.0
_DEFAULT_GLARE_THRESHOLD_LUX: Final[float] = 2500.0
_DEFAULT_EYE_ILLUMINANCE_FACTOR: Final[float] = 0.35
_DEFAULT_FLOOR_AREA_M2: Final[float] = 300.0
_DEFAULT_LPD_W_M2: Final[float] = 8.0
_DEFAULT_LIGHTING_MIN_FRACTION: Final[float] = 0.0
_DEFAULT_LIGHTING_HEAT_GAIN_FRACTION: Final[float] = 1.0
_DEFAULT_C_THERMAL_KWH_K: Final[float] = 25.0
_DEFAULT_UA_OPAQUE_KW_K: Final[float] = 0.35
_DEFAULT_T_INIT_C: Final[float] = 22.0
_DEFAULT_T_MIN_C: Final[float] = 20.0
_DEFAULT_T_MAX_C: Final[float] = 25.0
_DEFAULT_Q_COOL_MAX_KW: Final[float] = 25.0
_DEFAULT_Q_HEAT_MAX_KW: Final[float] = 25.0
_DEFAULT_COP_COOL: Final[float] = 3.5
_DEFAULT_COP_HEAT: Final[float] = 3.0
_DEFAULT_WIND_SPEED_M_S: Final[float] = 2.0
_DEFAULT_DT_HOURS: Final[float] = 1.0
_DEFAULT_GRID_CARBON_KG_KWH: Final[float] = 0.25
_DEFAULT_EXPORT_CARBON_CREDIT: Final[float] = 1.0

_VALID_IAM_MODELS: Final[frozenset[str]] = frozenset({"martin_ruiz", "ashrae"})
_VALID_BIPV_THERMAL_MODELS: Final[frozenset[str]] = frozenset({"faiman", "noct"})
_VALID_TERMINAL_MODES: Final[frozenset[str]] = frozenset(
    {"free", "equal_initial", "at_most_initial", "at_least_initial"}
)
_VALID_GLAZING_CONTROL_MODES: Final[frozenset[str]] = frozenset(
    {"continuous", "discrete"}
)


# ---------------------------------------------------------------------------
# Strict validation helpers (reject bool, NaN, +/-Inf, bad ranges)
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_str_choice(value: Any, name: str, valid: frozenset[str]) -> str:
    if not isinstance(value, str) or value not in valid:
        allowed = ", ".join(sorted(valid))
        raise ValueError(f"{name} must be one of {{{allowed}}}, got {value!r}")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    min_exclusive: bool = False,
    max_exclusive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_val is not None:
        if min_exclusive and not (fval > min_val):
            raise ValueError(f"{name} must be > {min_val}, got {fval}")
        if not min_exclusive and fval < min_val:
            raise ValueError(f"{name} must be >= {min_val}, got {fval}")
    if max_val is not None:
        if max_exclusive and not (fval < max_val):
            raise ValueError(f"{name} must be < {max_val}, got {fval}")
        if not max_exclusive and fval > max_val:
            raise ValueError(f"{name} must be <= {max_val}, got {fval}")
    return fval


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_val: float | None = None,
    max_val: float | None = None,
    min_exclusive: bool = False,
    max_exclusive: bool = False,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) must match expected length ({expected_len})"
        )
    result: list[float] = []
    for idx, item in enumerate(value):
        result.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_val=min_val,
                max_val=max_val,
                min_exclusive=min_exclusive,
                max_exclusive=max_exclusive,
            )
        )
    return result


def _require_scalar_or_sequence(
    value: Any,
    name: str,
    n_steps: int,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    min_exclusive: bool = False,
    max_exclusive: bool = False,
) -> list[float]:
    if isinstance(value, bool):
        raise ValueError(
            f"{name} must be a finite number or sequence of numbers, got bool"
        )
    if isinstance(value, (int, float)):
        scalar = _require_finite_float(
            value,
            name,
            min_val=min_val,
            max_val=max_val,
            min_exclusive=min_exclusive,
            max_exclusive=max_exclusive,
        )
        return [scalar] * n_steps
    return _require_float_sequence(
        value,
        name,
        expected_len=n_steps,
        min_val=min_val,
        max_val=max_val,
        min_exclusive=min_exclusive,
        max_exclusive=max_exclusive,
    )


# ---------------------------------------------------------------------------
# Internal immutable dataclasses
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _ElectrochromicState:
    name: str
    shgc: float
    t_vis: float
    u_value_w_m2k: float


@dataclass(frozen=True, slots=True)
class _HullVertex:
    du: float
    cost: float
    state_weights: tuple[float, ...]
    q_heat_kw: float
    q_cool_kw: float


@dataclass(frozen=True, slots=True)
class _ZoneStepHull:
    vertices: tuple[_HullVertex, ...]
    slopes: tuple[float, ...]
    widths: tuple[float, ...]
    du_min: float
    du_max: float
    cost_at_min: float


# ---------------------------------------------------------------------------
# Internal math & solar-geometry helpers
# ---------------------------------------------------------------------------
def _phi1(z: float) -> float:
    """Compute phi_1(z) = (exp(z) - 1) / z accurately for all finite z."""
    if abs(z) < _PHI_TAYLOR_THRESHOLD:
        return 1.0 + z * (0.5 + z * ((1.0 / 6.0) + z * (1.0 / 24.0)))
    return math.expm1(z) / z


def _kasten_young_airmass(zenith_deg: float) -> float:
    """Kasten & Young (1989) relative optical air mass for zenith_deg < 90."""
    if zenith_deg >= 90.0:
        return 0.0
    z_clamped = max(0.0, zenith_deg)
    cos_z = math.cos(math.radians(z_clamped))
    denom = cos_z + 0.50572 * math.pow(96.07995 - z_clamped, -1.6364)
    return 1.0 / denom


def _perez_bin_index(epsilon: float) -> int:
    """Return 0-based Perez (1990) clearness bin index in 0..7."""
    for idx, upper in enumerate(PEREZ_1990_CLEARNESS_BINS):
        if epsilon < upper:
            return idx
    return 7


def _iam_factor(
    cos_theta: float,
    iam_model: str,
    iam_ar: float,
    iam_b0: float,
) -> float:
    """Compute Incidence-Angle Modifier (Martin-Ruiz or ASHRAE) in [0, 1]."""
    if cos_theta <= 0.0:
        return 0.0
    c = min(1.0, cos_theta)
    if iam_model == "martin_ruiz":
        denom = -math.expm1(-1.0 / iam_ar)
        numer = -math.expm1(-c / iam_ar)
        return min(1.0, max(0.0, numer / denom))
    # ASHRAE model: 1 - b0 * (1 / cos(theta) - 1)
    return min(1.0, max(0.0, 1.0 - iam_b0 * (1.0 / c - 1.0)))


def _brandemuehl_beckman_diffuse_angles(tilt_deg: float) -> tuple[float, float]:
    """Effective incidence angles (deg) for sky diffuse and ground reflection."""
    theta_e_diff = 59.7 - 0.1388 * tilt_deg + 0.001497 * (tilt_deg * tilt_deg)
    theta_e_gnd = 90.0 - 0.5788 * tilt_deg + 0.002693 * (tilt_deg * tilt_deg)
    return (
        min(89.9, max(0.0, theta_e_diff)),
        min(89.9, max(0.0, theta_e_gnd)),
    )


def _overhang_sky_view_factor(
    overhang_depth_m: float,
    overhang_gap_m: float,
    facade_height_m: float,
    tilt_deg: float,
) -> float:
    """Exact 2D Hottel crossed-string unobstructed sky view factor fraction in (0, 1]."""
    if overhang_depth_m <= 0.0 or tilt_deg <= 0.0:
        return 1.0
    # Project horizontal overhang onto normal-parallel 2D plane of vertical facade;
    # for tilted facades scale conservatively by sin(tilt) so tilt=0 -> 1.0.
    d_eff = overhang_depth_m * math.sin(math.radians(tilt_deg))
    h = facade_height_m
    g = overhang_gap_m
    # Hottel crossed-string view factor from vertical wall segment [g, g+h] to
    # horizontal overhang [0, d_eff] at y = 0:
    # F_{w->o} = (h + sqrt(g^2 + d^2) - sqrt((g+h)^2 + d^2)) / (2 * h)
    diag_top = math.hypot(g, d_eff)
    diag_bot = math.hypot(g + h, d_eff)
    f_wall_to_overhang = (h + diag_top - diag_bot) / (2.0 * h)
    # Unobstructed vertical sky view factor is 0.5; remaining sky fraction = 1 - 2*F
    return min(1.0, max(0.0, 1.0 - 2.0 * f_wall_to_overhang))


def _overhang_beam_transmittance(
    *,
    solar_zenith_deg: float,
    solar_azimuth_deg: float,
    facade_azimuth_deg: float,
    facade_tilt_deg: float,
    cos_aoi: float,
    horizon_elevation_deg: float,
    overhang_depth_m: float,
    overhang_gap_m: float,
    facade_height_m: float,
) -> float:
    """Compute unshaded direct-beam fraction in [0, 1] from horizon & overhang."""
    solar_alt_deg = 90.0 - solar_zenith_deg
    if solar_alt_deg <= 0.0 or cos_aoi <= 0.0:
        return 0.0
    if horizon_elevation_deg > 0.0 and solar_alt_deg <= horizon_elevation_deg:
        return 0.0
    if overhang_depth_m <= 0.0 or facade_tilt_deg <= 0.0:
        return 1.0

    delta_az_rad = math.radians(solar_azimuth_deg - facade_azimuth_deg)
    cos_daz = math.cos(delta_az_rad)
    if cos_daz <= 0.0:
        # Sun is behind vertical normal plane; overhang above tilted facade does not shade
        return 1.0

    # Solar profile angle Omega in vertical plane perpendicular to facade
    tan_alt = math.tan(math.radians(min(89.999, solar_alt_deg)))
    tan_profile = tan_alt / cos_daz
    tilt_rad = math.radians(facade_tilt_deg)
    sin_beta = math.sin(tilt_rad)
    cos_beta = math.cos(tilt_rad)
    # Shadow distance along the sloped facade from overhang attachment line
    denom = sin_beta + cos_beta * tan_profile
    if denom <= 0.0:
        return 1.0
    shadow_drop = overhang_depth_m * tan_profile / denom
    shaded_height = min(facade_height_m, max(0.0, shadow_drop - overhang_gap_m))
    return min(1.0, max(0.0, 1.0 - shaded_height / facade_height_m))


def _parse_ec_states(raw_states: Any) -> tuple[_ElectrochromicState, ...]:
    """Validate and parse electrochromic glazing state definitions."""
    source: Sequence[Any]
    if raw_states is None:
        source = DEFAULT_ELECTROCHROMIC_STATES
    else:
        if isinstance(raw_states, (str, bytes, bytearray)) or not isinstance(
            raw_states, Sequence
        ):
            raise ValueError("ec_states must be a non-empty sequence of mappings")
        if len(raw_states) == 0:
            raise ValueError("ec_states must contain at least one state")
        source = raw_states

    parsed: list[_ElectrochromicState] = []
    seen_names: set[str] = set()
    for idx, item in enumerate(source):
        m = _require_mapping(item, f"ec_states[{idx}]")
        raw_name = m.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError(f"ec_states[{idx}].name must be a non-empty string")
        name = raw_name.strip()
        if name in seen_names:
            raise ValueError(f"Duplicate electrochromic state name: {name!r}")
        seen_names.add(name)
        shgc = _require_finite_float(
            m.get("shgc"), f"ec_states[{idx}].shgc", min_val=0.0, max_val=1.0
        )
        t_vis = _require_finite_float(
            m.get("t_vis"), f"ec_states[{idx}].t_vis", min_val=0.0, max_val=1.0
        )
        u_val = _require_finite_float(
            m.get("u_value_w_m2k"),
            f"ec_states[{idx}].u_value_w_m2k",
            min_val=0.0,
            min_exclusive=True,
            max_val=15.0,
        )
        parsed.append(
            _ElectrochromicState(
                name=name,
                shgc=shgc,
                t_vis=t_vis,
                u_value_w_m2k=u_val,
            )
        )
    return tuple(parsed)


# ---------------------------------------------------------------------------
# Public API 1: Deterministic Solar Position Helper (Spencer 1971 / Duffie-Beckman)
# ---------------------------------------------------------------------------
def compute_solar_position(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute solar zenith, altitude, azimuth (N=0, E=90, S=180, W=270), and ETR.

    Parameters
    ----------
    params : Mapping[str, Any]
        - ``latitude_deg``: site latitude in [-90, 90] deg.
        - ``day_of_year``: scalar or sequence of day numbers in [1, 366].
        - ``solar_hour``: scalar or sequence of local solar time hours in [0, 24].

    Returns
    -------
    dict[str, Any]
        Sequences of ``solar_zenith_deg``, ``solar_altitude_deg``,
        ``solar_azimuth_deg``, ``dni_extra_w_m2``, and ``airmass_relative``.
    """
    p = _require_mapping(params, "params")
    lat_deg = _require_finite_float(
        p.get("latitude_deg"), "latitude_deg", min_val=-90.0, max_val=90.0
    )
    raw_doy = p.get("day_of_year")
    raw_hour = p.get("solar_hour")

    if isinstance(raw_doy, Sequence) and not isinstance(
        raw_doy, (str, bytes, bytearray)
    ):
        n_steps = len(raw_doy)
    elif isinstance(raw_hour, Sequence) and not isinstance(
        raw_hour, (str, bytes, bytearray)
    ):
        n_steps = len(raw_hour)
    else:
        n_steps = 1

    if n_steps == 0:
        raise ValueError("day_of_year / solar_hour sequences must be non-empty")

    doy_seq = _require_scalar_or_sequence(
        raw_doy, "day_of_year", n_steps, min_val=1.0, max_val=366.0
    )
    hour_seq = _require_scalar_or_sequence(
        raw_hour, "solar_hour", n_steps, min_val=0.0, max_val=24.0
    )

    lat_rad = math.radians(lat_deg)
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)

    zenith_out: list[float] = []
    alt_out: list[float] = []
    azimuth_out: list[float] = []
    dni_extra_out: list[float] = []
    airmass_out: list[float] = []

    for t in range(n_steps):
        doy = doy_seq[t]
        hour = hour_seq[t]
        # Spencer (1971) day angle B (rad)
        b_rad = 2.0 * math.pi * (doy - 1.0) / 365.0
        cos_b = math.cos(b_rad)
        sin_b = math.sin(b_rad)
        cos_2b = math.cos(2.0 * b_rad)
        sin_2b = math.sin(2.0 * b_rad)
        cos_3b = math.cos(3.0 * b_rad)
        sin_3b = math.sin(3.0 * b_rad)

        # Solar declination (Spencer 1971, radians)
        decl_rad = (
            0.006918
            - 0.399912 * cos_b
            + 0.070257 * sin_b
            - 0.006758 * cos_2b
            + 0.000907 * sin_2b
            - 0.002697 * cos_3b
            + 0.00148 * sin_3b
        )
        # Extraterrestrial normal irradiance (Spencer 1971 eccentricity factor)
        e0 = (
            1.000110
            + 0.034221 * cos_b
            + 0.001280 * sin_b
            + 0.000719 * cos_2b
            + 0.000077 * sin_2b
        )
        dni_extra = _SOLAR_CONSTANT_W_M2 * e0

        # Hour angle (deg -> rad): negative in morning, 0 at solar noon, positive afternoon
        ha_rad = math.radians(15.0 * (hour - 12.0))
        sin_decl = math.sin(decl_rad)
        cos_decl = math.cos(decl_rad)

        cos_z = min(
            1.0, max(-1.0, sin_lat * sin_decl + cos_lat * cos_decl * math.cos(ha_rad))
        )
        z_rad = math.acos(cos_z)
        z_deg = math.degrees(z_rad)
        alt_deg = 90.0 - z_deg

        # Solar azimuth (0=N, 90=E, 180=S, 270=W)
        sin_z = math.sin(z_rad)
        if sin_z < 1e-12:
            az_deg = 180.0 if lat_deg >= 0.0 else 0.0
        else:
            # cos(az) = (sin(decl)*cos(lat) - cos(decl)*sin(lat)*cos(ha)) / sin(z)
            # sin(az) = (-cos(decl)*sin(ha)) / sin(z)
            az_north = (
                sin_decl * cos_lat - cos_decl * sin_lat * math.cos(ha_rad)
            ) / sin_z
            az_east = (-cos_decl * math.sin(ha_rad)) / sin_z
            az_deg = math.degrees(math.atan2(az_east, az_north)) % 360.0

        zenith_out.append(z_deg)
        alt_out.append(alt_deg)
        azimuth_out.append(az_deg)
        dni_extra_out.append(dni_extra)
        airmass_out.append(_kasten_young_airmass(z_deg))

    return {
        "solar_zenith_deg": zenith_out,
        "solar_altitude_deg": alt_out,
        "solar_azimuth_deg": azimuth_out,
        "dni_extra_w_m2": dni_extra_out,
        "airmass_relative": airmass_out,
    }


# ---------------------------------------------------------------------------
# Public API 2: Anisotropic Perez (1990) Facade POA Irradiance, Shading & IAM
# ---------------------------------------------------------------------------
def compute_perez_facade_irradiance(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute anisotropic Perez (1990) POA irradiance components on a facade.

    Supports arbitrary facade azimuths (0..360 deg, N=0/E=90/S=180/W=270) and
    tilts (0..90 deg, 90 deg = vertical facade), with Martin-Ruiz / ASHRAE IAM,
    horizon elevation occlusion, and exact horizontal overhang shading.
    """
    p = _require_mapping(params, "params")

    dni = _require_float_sequence(p.get("dni_w_m2"), "dni_w_m2", min_val=0.0)
    n_steps = len(dni)
    dhi = _require_float_sequence(
        p.get("dhi_w_m2"), "dhi_w_m2", expected_len=n_steps, min_val=0.0
    )
    solar_zenith = _require_float_sequence(
        p.get("solar_zenith_deg"),
        "solar_zenith_deg",
        expected_len=n_steps,
        min_val=0.0,
        max_val=180.0,
    )
    solar_azimuth = _require_float_sequence(
        p.get("solar_azimuth_deg"),
        "solar_azimuth_deg",
        expected_len=n_steps,
        min_val=0.0,
        max_val=360.0,
    )

    raw_ghi = p.get("ghi_w_m2")
    ghi: list[float] | None
    if raw_ghi is None:
        ghi = None
    else:
        ghi = _require_float_sequence(
            raw_ghi, "ghi_w_m2", expected_len=n_steps, min_val=0.0
        )

    dni_extra = _require_scalar_or_sequence(
        p.get("dni_extra_w_m2", _SOLAR_CONSTANT_W_M2),
        "dni_extra_w_m2",
        n_steps,
        min_val=0.0,
        min_exclusive=True,
    )
    dt_hours = _require_scalar_or_sequence(
        p.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        n_steps,
        min_val=0.0,
        min_exclusive=True,
    )
    ext_shading = _require_scalar_or_sequence(
        p.get("external_shading_factor", 1.0),
        "external_shading_factor",
        n_steps,
        min_val=0.0,
        max_val=1.0,
    )

    facade_azimuth_deg = _require_finite_float(
        p.get("facade_azimuth_deg", _DEFAULT_FACADE_AZIMUTH_DEG),
        "facade_azimuth_deg",
        min_val=0.0,
        max_val=360.0,
    )
    facade_tilt_deg = _require_finite_float(
        p.get("facade_tilt_deg", _DEFAULT_FACADE_TILT_DEG),
        "facade_tilt_deg",
        min_val=0.0,
        max_val=90.0,
    )
    ground_albedo = _require_finite_float(
        p.get("ground_albedo", _DEFAULT_GROUND_ALBEDO),
        "ground_albedo",
        min_val=0.0,
        max_val=1.0,
    )
    iam_model = _require_str_choice(
        p.get("iam_model", "martin_ruiz"), "iam_model", _VALID_IAM_MODELS
    )
    iam_ar = _require_finite_float(
        p.get("iam_ar", _DEFAULT_IAM_AR),
        "iam_ar",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    iam_b0 = _require_finite_float(
        p.get("iam_b0", _DEFAULT_IAM_B0),
        "iam_b0",
        min_val=0.0,
        max_val=0.5,
    )
    horizon_elev_deg = _require_finite_float(
        p.get("horizon_elevation_deg", 0.0),
        "horizon_elevation_deg",
        min_val=0.0,
        max_val=89.0,
    )
    overhang_depth_m = _require_finite_float(
        p.get("overhang_depth_m", 0.0), "overhang_depth_m", min_val=0.0
    )
    overhang_gap_m = _require_finite_float(
        p.get("overhang_gap_m", 0.0), "overhang_gap_m", min_val=0.0
    )
    facade_height_m = _require_finite_float(
        p.get("facade_height_m", _DEFAULT_FACADE_HEIGHT_M),
        "facade_height_m",
        min_val=0.0,
        min_exclusive=True,
    )

    beta_rad = math.radians(facade_tilt_deg)
    cos_beta = math.cos(beta_rad)
    sin_beta = math.sin(beta_rad)
    half_one_plus_cos_beta = 0.5 * (1.0 + cos_beta)
    half_one_minus_cos_beta = 0.5 * (1.0 - cos_beta)

    sky_view_factor = _overhang_sky_view_factor(
        overhang_depth_m, overhang_gap_m, facade_height_m, facade_tilt_deg
    )
    theta_e_diff_deg, theta_e_gnd_deg = _brandemuehl_beckman_diffuse_angles(
        facade_tilt_deg
    )
    iam_diffuse = _iam_factor(
        math.cos(math.radians(theta_e_diff_deg)), iam_model, iam_ar, iam_b0
    )
    iam_ground = _iam_factor(
        math.cos(math.radians(theta_e_gnd_deg)), iam_model, iam_ar, iam_b0
    )

    poa_total_out: list[float] = [0.0] * n_steps
    poa_eff_out: list[float] = [0.0] * n_steps
    poa_beam_out: list[float] = [0.0] * n_steps
    poa_sky_diff_out: list[float] = [0.0] * n_steps
    poa_iso_out: list[float] = [0.0] * n_steps
    poa_circ_out: list[float] = [0.0] * n_steps
    poa_hor_out: list[float] = [0.0] * n_steps
    poa_gnd_out: list[float] = [0.0] * n_steps
    aoi_deg_out: list[float] = [90.0] * n_steps
    iam_beam_out: list[float] = [0.0] * n_steps
    beam_shade_out: list[float] = [0.0] * n_steps
    eps_out: list[float] = [0.0] * n_steps
    delta_out: list[float] = [0.0] * n_steps
    f1_out: list[float] = [0.0] * n_steps
    f2_out: list[float] = [0.0] * n_steps
    bin_out: list[int] = [0] * n_steps

    poa_kwh_terms: list[float] = [0.0] * n_steps
    poa_eff_kwh_terms: list[float] = [0.0] * n_steps
    poa_beam_kwh_terms: list[float] = [0.0] * n_steps
    poa_sky_kwh_terms: list[float] = [0.0] * n_steps
    poa_gnd_kwh_terms: list[float] = [0.0] * n_steps

    for t in range(n_steps):
        z_deg = solar_zenith[t]
        if z_deg >= 90.0:
            aoi_deg_out[t] = 90.0
            continue

        z_rad = math.radians(z_deg)
        cos_z = math.cos(z_rad)
        sin_z = math.sin(z_rad)
        az_deg = solar_azimuth[t]
        cos_daz = math.cos(math.radians(az_deg - facade_azimuth_deg))

        cos_aoi = min(1.0, max(-1.0, cos_z * cos_beta + sin_z * sin_beta * cos_daz))
        aoi_deg = math.degrees(math.acos(cos_aoi))
        aoi_deg_out[t] = aoi_deg
        a_term = max(0.0, cos_aoi)

        s_beam_geom = _overhang_beam_transmittance(
            solar_zenith_deg=z_deg,
            solar_azimuth_deg=az_deg,
            facade_azimuth_deg=facade_azimuth_deg,
            facade_tilt_deg=facade_tilt_deg,
            cos_aoi=cos_aoi,
            horizon_elevation_deg=horizon_elev_deg,
            overhang_depth_m=overhang_depth_m,
            overhang_gap_m=overhang_gap_m,
            facade_height_m=facade_height_m,
        )
        s_beam = s_beam_geom * ext_shading[t]
        beam_shade_out[t] = s_beam

        dni_t = dni[t]
        dhi_t = dhi[t]
        ghi_t = ghi[t] if ghi is not None else (dni_t * max(0.0, cos_z) + dhi_t)

        # Beam irradiance on facade
        i_beam = dni_t * a_term * s_beam

        # Perez (1990) 8-bin anisotropic sky diffuse
        i_iso = 0.0
        i_circ = 0.0
        i_hor = 0.0
        i_sky = 0.0
        if dhi_t > 0.0:
            am = _kasten_young_airmass(z_deg)
            delta = dhi_t * am / dni_extra[t]
            kz3 = _PEREZ_KAPPA * (z_rad * z_rad * z_rad)
            eps = ((dhi_t + dni_t) / dhi_t + kz3) / (1.0 + kz3)
            b_idx = _perez_bin_index(eps)
            f11, f12, f13, f21, f22, f23 = PEREZ_1990_COEFFICIENTS[b_idx]
            f1 = max(0.0, f11 + f12 * delta + f13 * z_rad)
            f2 = f21 + f22 * delta + f23 * z_rad

            b_term = max(_COS_85_DEG, cos_z)
            # Apply overhang sky-view factor to isotropic & horizon diffuse, and
            # beam shading to circumsolar diffuse around the solar disk.
            raw_iso = dhi_t * (1.0 - f1) * half_one_plus_cos_beta * sky_view_factor
            raw_circ = dhi_t * f1 * (a_term / b_term) * s_beam
            raw_hor = dhi_t * f2 * sin_beta * sky_view_factor
            raw_sky = raw_iso + raw_circ + raw_hor
            if raw_sky > 0.0:
                i_iso = raw_iso
                i_circ = raw_circ
                i_hor = raw_hor
                i_sky = raw_sky

            eps_out[t] = eps
            delta_out[t] = delta
            f1_out[t] = f1
            f2_out[t] = f2
            bin_out[t] = b_idx + 1
        elif dni_t > 0.0:
            bin_out[t] = 8

        # Ground-reflected irradiance
        i_gnd = ghi_t * ground_albedo * half_one_minus_cos_beta

        i_total = i_beam + i_sky + i_gnd
        iam_b = _iam_factor(a_term, iam_model, iam_ar, iam_b0)
        iam_beam_out[t] = iam_b

        i_eff = max(
            0.0,
            (i_beam + i_circ) * iam_b
            + (i_iso + i_hor) * iam_diffuse
            + i_gnd * iam_ground,
        )

        poa_beam_out[t] = i_beam
        poa_iso_out[t] = i_iso
        poa_circ_out[t] = i_circ
        poa_hor_out[t] = i_hor
        poa_sky_diff_out[t] = i_sky
        poa_gnd_out[t] = i_gnd
        poa_total_out[t] = i_total
        poa_eff_out[t] = i_eff

        dt_t = dt_hours[t]
        poa_kwh_terms[t] = (i_total * dt_t) / 1000.0
        poa_eff_kwh_terms[t] = (i_eff * dt_t) / 1000.0
        poa_beam_kwh_terms[t] = (i_beam * dt_t) / 1000.0
        poa_sky_kwh_terms[t] = (i_sky * dt_t) / 1000.0
        poa_gnd_kwh_terms[t] = (i_gnd * dt_t) / 1000.0

    return {
        "facade_azimuth_deg": facade_azimuth_deg,
        "facade_tilt_deg": facade_tilt_deg,
        "iam_model": iam_model,
        "sky_view_factor": sky_view_factor,
        "iam_diffuse": iam_diffuse,
        "iam_ground": iam_ground,
        "poa_total_w_m2": poa_total_out,
        "poa_effective_w_m2": poa_eff_out,
        "poa_beam_w_m2": poa_beam_out,
        "poa_sky_diffuse_w_m2": poa_sky_diff_out,
        "poa_diffuse_iso_w_m2": poa_iso_out,
        "poa_diffuse_circ_w_m2": poa_circ_out,
        "poa_diffuse_horizon_w_m2": poa_hor_out,
        "poa_ground_w_m2": poa_gnd_out,
        "aoi_deg": aoi_deg_out,
        "iam_beam": iam_beam_out,
        "beam_shading_factor": beam_shade_out,
        "perez_epsilon": eps_out,
        "perez_delta": delta_out,
        "perez_f1": f1_out,
        "perez_f2": f2_out,
        "perez_bin": bin_out,
        "total_poa_kwh_m2": math.fsum(poa_kwh_terms),
        "total_effective_poa_kwh_m2": math.fsum(poa_eff_kwh_terms),
        "total_beam_kwh_m2": math.fsum(poa_beam_kwh_terms),
        "total_sky_diffuse_kwh_m2": math.fsum(poa_sky_kwh_terms),
        "total_ground_kwh_m2": math.fsum(poa_gnd_kwh_terms),
    }


# ---------------------------------------------------------------------------
# Public API 3: Insulated-Back BIPV Facade Thermal & Power Simulator
# ---------------------------------------------------------------------------
def _simulate_single_bipv_facade(
    *,
    perez: Mapping[str, Any],
    outdoor_temp_c: Sequence[float],
    wind_speed_m_s: Sequence[float],
    dt_hours: Sequence[float],
    bipv_area_m2: float,
    bipv_efficiency_stc: float,
    bipv_rated_kwp: float | None,
    bipv_temp_coeff_per_c: float,
    bipv_thermal_model: str,
    faiman_u0: float,
    faiman_u1: float,
    bipv_inoct_c: float,
    soiling_loss_fraction: float,
    inverter_efficiency: float,
    inverter_ac_limit_kw: float | None,
) -> dict[str, Any]:
    """Compute insulated-back BIPV cell temperature and DC/AC power from POA."""
    poa_eff: Sequence[float] = perez["poa_effective_w_m2"]
    poa_tot: Sequence[float] = perez["poa_total_w_m2"]
    n_steps = len(poa_eff)

    rated_kwp = (
        bipv_rated_kwp
        if bipv_rated_kwp is not None
        else (bipv_area_m2 * bipv_efficiency_stc)
    )
    soiling_mult = 1.0 - soiling_loss_fraction

    cell_temp_out: list[float] = [0.0] * n_steps
    dc_kw_out: list[float] = [0.0] * n_steps
    ac_kw_out: list[float] = [0.0] * n_steps
    ac_kwh_terms: list[float] = [0.0] * n_steps
    ref_kwh_terms: list[float] = [0.0] * n_steps

    noct_coeff = (bipv_inoct_c - 20.0) / 800.0

    for t in range(n_steps):
        g_eff = poa_eff[t]
        t_amb = outdoor_temp_c[t]
        if bipv_thermal_model == "faiman":
            t_cell = t_amb + g_eff / (faiman_u0 + faiman_u1 * wind_speed_m_s[t])
        else:
            t_cell = t_amb + noct_coeff * g_eff

        temp_factor = max(
            0.0, 1.0 + bipv_temp_coeff_per_c * (t_cell - _STC_CELL_TEMP_C)
        )
        p_dc = rated_kwp * (g_eff / _STC_IRRADIANCE_W_M2) * temp_factor * soiling_mult
        p_ac = p_dc * inverter_efficiency
        if inverter_ac_limit_kw is not None:
            p_ac = min(inverter_ac_limit_kw, p_ac)

        cell_temp_out[t] = t_cell
        dc_kw_out[t] = p_dc
        ac_kw_out[t] = p_ac
        dt_t = dt_hours[t]
        ac_kwh_terms[t] = p_ac * dt_t
        ref_kwh_terms[t] = rated_kwp * (poa_tot[t] / _STC_IRRADIANCE_W_M2) * dt_t

    total_gen_kwh = math.fsum(ac_kwh_terms)
    total_ref_kwh = math.fsum(ref_kwh_terms)
    total_hours = math.fsum(dt_hours)
    specific_yield = total_gen_kwh / rated_kwp if rated_kwp > 0.0 else 0.0
    pr = total_gen_kwh / total_ref_kwh if total_ref_kwh > 1e-12 else 0.0
    mean_cell_temp = (
        math.fsum(cell_temp_out[t] * dt_hours[t] for t in range(n_steps)) / total_hours
    )

    return {
        "bipv_rated_kwp": rated_kwp,
        "bipv_thermal_model": bipv_thermal_model,
        "cell_temp_c": cell_temp_out,
        "dc_power_kw": dc_kw_out,
        "ac_power_kw": ac_kw_out,
        "poa_total_w_m2": list(poa_tot),
        "poa_effective_w_m2": list(poa_eff),
        "total_generation_kwh": total_gen_kwh,
        "peak_ac_kw": max(ac_kw_out),
        "max_cell_temp_c": max(cell_temp_out),
        "mean_cell_temp_c": mean_cell_temp,
        "specific_yield_kwh_per_kwp": specific_yield,
        "performance_ratio": pr,
    }


def simulate_bipv_facade(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate BIPV facade irradiance, insulated-back cell temperature, and AC power."""
    p = _require_mapping(params, "params")
    perez = compute_perez_facade_irradiance(p)
    n_steps = len(perez["poa_total_w_m2"])

    outdoor_temp_c = _require_float_sequence(
        p.get("outdoor_temp_c"),
        "outdoor_temp_c",
        expected_len=n_steps,
        min_val=_MIN_TEMP_C,
        max_val=_MAX_TEMP_C,
    )
    wind_speed_m_s = _require_scalar_or_sequence(
        p.get("wind_speed_m_s", _DEFAULT_WIND_SPEED_M_S),
        "wind_speed_m_s",
        n_steps,
        min_val=0.0,
    )
    dt_hours = _require_scalar_or_sequence(
        p.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        n_steps,
        min_val=0.0,
        min_exclusive=True,
    )

    bipv_area_m2 = _require_finite_float(
        p.get("bipv_area_m2", _DEFAULT_BIPV_AREA_M2), "bipv_area_m2", min_val=0.0
    )
    bipv_efficiency_stc = _require_finite_float(
        p.get("bipv_efficiency_stc", _DEFAULT_BIPV_EFFICIENCY_STC),
        "bipv_efficiency_stc",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    raw_rated = p.get("bipv_rated_kwp")
    bipv_rated_kwp = (
        None
        if raw_rated is None
        else _require_finite_float(raw_rated, "bipv_rated_kwp", min_val=0.0)
    )
    bipv_temp_coeff_per_c = _require_finite_float(
        p.get("bipv_temp_coeff_per_c", _DEFAULT_BIPV_TEMP_COEFF_PER_C),
        "bipv_temp_coeff_per_c",
        min_val=-0.02,
        max_val=0.0,
    )
    bipv_thermal_model = _require_str_choice(
        p.get("bipv_thermal_model", "faiman"),
        "bipv_thermal_model",
        _VALID_BIPV_THERMAL_MODELS,
    )
    faiman_u0 = _require_finite_float(
        p.get("faiman_u0", _DEFAULT_FAIMAN_U0),
        "faiman_u0",
        min_val=0.0,
        min_exclusive=True,
    )
    faiman_u1 = _require_finite_float(
        p.get("faiman_u1", _DEFAULT_FAIMAN_U1), "faiman_u1", min_val=0.0
    )
    bipv_inoct_c = _require_finite_float(
        p.get("bipv_inoct_c", _DEFAULT_BIPV_INOCT_C),
        "bipv_inoct_c",
        min_val=20.0,
        min_exclusive=True,
        max_val=100.0,
    )
    soiling_loss_fraction = _require_finite_float(
        p.get("soiling_loss_fraction", _DEFAULT_SOILING_LOSS),
        "soiling_loss_fraction",
        min_val=0.0,
        max_val=1.0,
        max_exclusive=True,
    )
    inverter_efficiency = _require_finite_float(
        p.get("inverter_efficiency", _DEFAULT_INVERTER_EFFICIENCY),
        "inverter_efficiency",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    raw_inv_cap = p.get("inverter_ac_limit_kw")
    inverter_ac_limit_kw = (
        None
        if raw_inv_cap is None
        else _require_finite_float(
            raw_inv_cap, "inverter_ac_limit_kw", min_val=0.0, min_exclusive=True
        )
    )

    result = _simulate_single_bipv_facade(
        perez=perez,
        outdoor_temp_c=outdoor_temp_c,
        wind_speed_m_s=wind_speed_m_s,
        dt_hours=dt_hours,
        bipv_area_m2=bipv_area_m2,
        bipv_efficiency_stc=bipv_efficiency_stc,
        bipv_rated_kwp=bipv_rated_kwp,
        bipv_temp_coeff_per_c=bipv_temp_coeff_per_c,
        bipv_thermal_model=bipv_thermal_model,
        faiman_u0=faiman_u0,
        faiman_u1=faiman_u1,
        bipv_inoct_c=bipv_inoct_c,
        soiling_loss_fraction=soiling_loss_fraction,
        inverter_efficiency=inverter_efficiency,
        inverter_ac_limit_kw=inverter_ac_limit_kw,
    )
    result["perez"] = perez
    return result


# ---------------------------------------------------------------------------
# Public API 4: Electrochromic Smart-Glazing Optical/Daylight/SHGC Evaluator
# ---------------------------------------------------------------------------
def evaluate_electrochromic_glazing(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate all electrochromic glazing tint states across a time series.

    Computes interior workplane illuminance (lux), simplified DGP glare index,
    glare exceedance flag, dimmable artificial lighting power (kW), daylight
    lighting savings (kW), and solar heat gain (kW) for every tint state.
    """
    p = _require_mapping(params, "params")
    poa_eff = _require_float_sequence(
        p.get("poa_effective_w_m2"), "poa_effective_w_m2", min_val=0.0
    )
    n_steps = len(poa_eff)
    occupancy = _require_scalar_or_sequence(
        p.get("occupancy", 1.0), "occupancy", n_steps, min_val=0.0, max_val=1.0
    )
    ec_states = _parse_ec_states(p.get("ec_states"))
    window_area_m2 = _require_finite_float(
        p.get("window_area_m2", _DEFAULT_WINDOW_AREA_M2),
        "window_area_m2",
        min_val=0.0,
    )
    window_frame_fraction = _require_finite_float(
        p.get("window_frame_fraction", _DEFAULT_WINDOW_FRAME_FRACTION),
        "window_frame_fraction",
        min_val=0.0,
        max_val=0.5,
    )
    luminous_efficacy = _require_finite_float(
        p.get("luminous_efficacy_lm_per_w", _DEFAULT_LUMINOUS_EFFICACY_LM_W),
        "luminous_efficacy_lm_per_w",
        min_val=0.0,
        min_exclusive=True,
    )
    daylight_transfer_factor = _require_finite_float(
        p.get("daylight_transfer_factor", _DEFAULT_DAYLIGHT_TRANSFER_FACTOR),
        "daylight_transfer_factor",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    target_lux = _require_finite_float(
        p.get("target_illuminance_lux", _DEFAULT_TARGET_ILLUMINANCE_LUX),
        "target_illuminance_lux",
        min_val=0.0,
        min_exclusive=True,
    )
    glare_lux = _require_finite_float(
        p.get("glare_illuminance_threshold_lux", _DEFAULT_GLARE_THRESHOLD_LUX),
        "glare_illuminance_threshold_lux",
        min_val=0.0,
        min_exclusive=True,
    )
    eye_factor = _require_finite_float(
        p.get("eye_illuminance_factor", _DEFAULT_EYE_ILLUMINANCE_FACTOR),
        "eye_illuminance_factor",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    floor_area_m2 = _require_finite_float(
        p.get("floor_area_m2", _DEFAULT_FLOOR_AREA_M2),
        "floor_area_m2",
        min_val=0.0,
        min_exclusive=True,
    )
    lpd_w_m2 = _require_finite_float(
        p.get("lighting_power_density_w_m2", _DEFAULT_LPD_W_M2),
        "lighting_power_density_w_m2",
        min_val=0.0,
    )
    lighting_min_frac = _require_finite_float(
        p.get("lighting_min_power_fraction", _DEFAULT_LIGHTING_MIN_FRACTION),
        "lighting_min_power_fraction",
        min_val=0.0,
        max_val=1.0,
    )

    glazed_aperture_m2 = window_area_m2 * (1.0 - window_frame_fraction)
    max_lighting_kw_base = (lpd_w_m2 * floor_area_m2) / 1000.0

    states_out: dict[str, dict[str, Any]] = {}
    for st in ec_states:
        illum_list: list[float] = [0.0] * n_steps
        dgp_list: list[float] = [0.16] * n_steps
        glare_list: list[bool] = [False] * n_steps
        light_kw_list: list[float] = [0.0] * n_steps
        light_sav_list: list[float] = [0.0] * n_steps
        shg_kw_list: list[float] = [0.0] * n_steps

        for t in range(n_steps):
            g_eff = poa_eff[t]
            occ = occupancy[t]
            ext_lux = g_eff * luminous_efficacy
            e_int = ext_lux * st.t_vis * daylight_transfer_factor
            e_eye = ext_lux * st.t_vis * eye_factor
            dgp = min(1.0, 5.87e-5 * e_eye + 0.16)
            is_glare = (occ > 0.0) and (e_int > glare_lux)

            p_light_full = max_lighting_kw_base * occ
            if occ > 0.0 and p_light_full > 0.0:
                df_ratio = min(1.0, e_int / target_lux)
                p_light = p_light_full * (
                    lighting_min_frac + (1.0 - lighting_min_frac) * (1.0 - df_ratio)
                )
            else:
                p_light = 0.0

            q_shg = (glazed_aperture_m2 * st.shgc * g_eff) / 1000.0

            illum_list[t] = e_int
            dgp_list[t] = dgp
            glare_list[t] = is_glare
            light_kw_list[t] = p_light
            light_sav_list[t] = p_light_full - p_light
            shg_kw_list[t] = q_shg

        states_out[st.name] = {
            "shgc": st.shgc,
            "t_vis": st.t_vis,
            "u_value_w_m2k": st.u_value_w_m2k,
            "interior_illuminance_lux": illum_list,
            "dgp_proxy": dgp_list,
            "glare_exceeded": glare_list,
            "lighting_power_kw": light_kw_list,
            "lighting_savings_kw": light_sav_list,
            "solar_heat_gain_kw": shg_kw_list,
        }

    return {
        "glazed_aperture_m2": glazed_aperture_m2,
        "states": states_out,
    }


# ---------------------------------------------------------------------------
# Exact 2D Lower Convex Hull & O(T log T) Two-Heap Slope Trick Bellman DP
# ---------------------------------------------------------------------------
def _electric_grid_cost_piecewise(
    p_load_kw: float,
    bipv_kw: float,
    p_imp: float,
    p_exp: float,
    allow_curtailment: bool,
) -> tuple[float, float, float, float, float, float]:
    """Compute optimal grid dispatch and EUR/h cost for given electrical load.

    Returns
    -------
    tuple[float, float, float, float, float, float]
        ``(cost_eur_per_h, grid_import_kw, grid_export_kw,
           bipv_self_consumed_kw, bipv_exported_kw, bipv_curtailed_kw)``.
    """
    if allow_curtailment:
        if p_imp < 0.0:
            # Negative import price (and p_exp <= p_imp < 0): curtail all BIPV so
            # full load is imported at negative price.
            return (p_imp * p_load_kw, p_load_kw, 0.0, 0.0, 0.0, bipv_kw)
        p_sc = min(p_load_kw, bipv_kw)
        rem_bipv = bipv_kw - p_sc
        p_imp_kw = p_load_kw - p_sc
        if p_exp > 0.0:
            p_exp_kw = rem_bipv
            p_curt_kw = 0.0
        else:
            p_exp_kw = 0.0
            p_curt_kw = rem_bipv
        cost_h = p_imp * p_imp_kw - p_exp * p_exp_kw
        return (cost_h, p_imp_kw, p_exp_kw, p_sc, p_exp_kw, p_curt_kw)

    # Must-take BIPV (no curtailment)
    p_sc = min(p_load_kw, bipv_kw)
    p_imp_kw = max(0.0, p_load_kw - bipv_kw)
    p_exp_kw = max(0.0, bipv_kw - p_load_kw)
    cost_h = p_imp * p_imp_kw - p_exp * p_exp_kw
    return (cost_h, p_imp_kw, p_exp_kw, p_sc, p_exp_kw, 0.0)


def _effective_tariff_regime(
    bipv_kw: float,
    p_imp: float,
    p_exp: float,
    allow_curtailment: bool,
) -> tuple[float, float, bool]:
    """Return ``(m_lo, m_hi, has_bipv_kink)`` for the convex piecewise-linear grid cost."""
    if allow_curtailment:
        if p_imp < 0.0:
            return (p_imp, p_imp, False)
        m_lo = max(0.0, p_exp)
        m_hi = p_imp
        return (m_lo, m_hi, (bipv_kw > 0.0) and (m_hi > m_lo + 1e-15))
    return (p_exp, p_imp, (bipv_kw > 0.0) and (p_imp > p_exp + 1e-15))


def _build_zone_step_hull(
    *,
    n_total_states: int,
    feasible_indices: Sequence[int],
    glazing_thermal_kw: Sequence[float],
    lighting_el_kw: Sequence[float],
    glare_cost_eur_per_h: Sequence[float],
    base_el_kw: float,
    bipv_kw: float,
    p_imp: float,
    p_exp: float,
    allow_curtailment: bool,
    q_cool_max_kw: float,
    q_heat_max_kw: float,
    cop_cool: float,
    cop_heat: float,
    beta_k_per_kw: float,
    dt_hours: float,
) -> _ZoneStepHull:
    """Build exact 1D convex piecewise-linear stage cost phi_t(du) via polyhedral projection.

    Enumerates all vertices of ``Delta_{K_t - 1} x [0, Q_h_max] x [0, Q_c_max]``
    plus every edge intersection with the BIPV self-consumption hyperplane
    ``P_load(x) = P_BIPV``, then extracts the exact 2D lower convex hull in
    ``(du, cost)`` space together with primal certificates.
    """
    m_lo, m_hi, has_kink = _effective_tariff_regime(
        bipv_kw, p_imp, p_exp, allow_curtailment
    )

    # Box corners of [0, q_heat_max] x [0, q_cool_max] (deduplicated when 0)
    qh_vals: tuple[float, ...] = (0.0, q_heat_max_kw) if q_heat_max_kw > 0.0 else (0.0,)
    qc_vals: tuple[float, ...] = (0.0, q_cool_max_kw) if q_cool_max_kw > 0.0 else (0.0,)
    box_corners: list[tuple[float, float]] = [
        (qh, qc) for qh in qh_vals for qc in qc_vals
    ]

    # Collect raw polytope vertices: (k_pos, box_idx, p_load, du, cost, weights, qh, qc)
    raw_verts: list[
        tuple[int, int, float, float, float, tuple[float, ...], float, float]
    ] = []
    candidates: list[_HullVertex] = []

    inv_cop_h = 1.0 / cop_heat
    inv_cop_c = 1.0 / cop_cool

    for k_pos, st_idx in enumerate(feasible_indices):
        w_vec = [0.0] * n_total_states
        w_vec[st_idx] = 1.0
        w_tuple = tuple(w_vec)
        g_k = glazing_thermal_kw[st_idx]
        l_k = lighting_el_kw[st_idx]
        glare_k = glare_cost_eur_per_h[st_idx]

        for b_idx, (qh, qc) in enumerate(box_corners):
            p_load = base_el_kw + l_k + qh * inv_cop_h + qc * inv_cop_c
            du = beta_k_per_kw * (g_k + qh - qc)
            elec_h, _, _, _, _, _ = _electric_grid_cost_piecewise(
                p_load, bipv_kw, p_imp, p_exp, allow_curtailment
            )
            cost = (elec_h + glare_k) * dt_hours
            hv = _HullVertex(
                du=du,
                cost=cost,
                state_weights=w_tuple,
                q_heat_kw=qh,
                q_cool_kw=qc,
            )
            candidates.append(hv)
            raw_verts.append((k_pos, b_idx, p_load, du, cost, w_tuple, qh, qc))

    # Add exact edge intersections with hyperplane P_load(x) = bipv_kw
    if has_kink:
        n_k = len(feasible_indices)
        n_b = len(box_corners)

        def _add_crossing(idx_a: int, idx_b: int) -> None:
            _, _, pa, du_a, _, wa, qha, qca = raw_verts[idx_a]
            _, _, pb, du_b, _, wb, qhb, qcb = raw_verts[idx_b]
            if (pa < bipv_kw < pb) or (pb < bipv_kw < pa):
                theta = (bipv_kw - pa) / (pb - pa)
                one_minus = 1.0 - theta
                w_mix = tuple(
                    one_minus * wa[j] + theta * wb[j] for j in range(n_total_states)
                )
                qh_mix = one_minus * qha + theta * qhb
                qc_mix = one_minus * qca + theta * qcb
                du_mix = one_minus * du_a + theta * du_b
                # On P_load == bipv_kw, grid import = grid export = 0, elec cost = 0
                glare_mix = math.fsum(
                    w_mix[j] * glare_cost_eur_per_h[j] for j in range(n_total_states)
                )
                # Verify exact electric cost on hyperplane (0 when p_imp >= 0)
                elec_h, _, _, _, _, _ = _electric_grid_cost_piecewise(
                    bipv_kw, bipv_kw, p_imp, p_exp, allow_curtailment
                )
                candidates.append(
                    _HullVertex(
                        du=du_mix,
                        cost=(elec_h + glare_mix) * dt_hours,
                        state_weights=w_mix,
                        q_heat_kw=qh_mix,
                        q_cool_kw=qc_mix,
                    )
                )

        # Edges along simplex (same box corner, different EC states)
        for b_idx in range(n_b):
            for k1 in range(n_k):
                for k2 in range(k1 + 1, n_k):
                    _add_crossing(k1 * n_b + b_idx, k2 * n_b + b_idx)

        # Edges along box (same EC state, adjacent box corners differing in 1 coord)
        for k_pos in range(n_k):
            base_idx = k_pos * n_b
            for b1 in range(n_b):
                qh1, qc1 = box_corners[b1]
                for b2 in range(b1 + 1, n_b):
                    qh2, qc2 = box_corners[b2]
                    if (qh1 == qh2) or (qc1 == qc2):
                        _add_crossing(base_idx + b1, base_idx + b2)

    # Sort by (du, cost) and deduplicate near-identical du values keeping min cost
    candidates.sort(key=lambda v: (v.du, v.cost))
    du_scale = max(1.0, candidates[-1].du - candidates[0].du)
    x_eps = _HULL_X_TOL * du_scale

    dedup: list[_HullVertex] = []
    for cand in candidates:
        if not dedup:
            dedup.append(cand)
        elif cand.du - dedup[-1].du <= x_eps:
            if cand.cost < dedup[-1].cost:
                dedup[-1] = cand
        else:
            dedup.append(cand)

    # Andrew's monotone chain for exact 2D lower convex hull
    hull: list[_HullVertex] = []
    for pt in dedup:
        while len(hull) >= 2:
            a = hull[-2]
            b = hull[-1]
            dx1 = b.du - a.du
            dx2 = pt.du - b.du
            s1 = (b.cost - a.cost) / dx1
            s2 = (pt.cost - b.cost) / dx2
            # Pop b if b is on or above the chord (a, pt)
            slope_tol = _HULL_SLOPE_TOL * max(1.0, abs(s1), abs(s2))
            if s1 >= s2 - slope_tol:
                # Extra guard: never pop b if b lies noticeably below chord a->pt
                chord_b = a.cost + ((pt.cost - a.cost) / (pt.du - a.du)) * dx1
                if b.cost >= chord_b - 1e-13 * max(1.0, abs(b.cost), abs(chord_b)):
                    hull.pop()
                    continue
            break
        hull.append(pt)

    # Guard against numerical edge where duplicate slopes remain
    slopes: list[float] = []
    widths: list[float] = []
    for idx in range(len(hull) - 1):
        w = hull[idx + 1].du - hull[idx].du
        s = (hull[idx + 1].cost - hull[idx].cost) / w
        # Enforce non-decreasing slope monotonicity against 1e-15 rounding noise
        if slopes and s < slopes[-1]:
            s = slopes[-1]
        slopes.append(s)
        widths.append(w)

    # Unused local m_lo/m_hi check kept pure
    _ = (m_lo, m_hi)

    return _ZoneStepHull(
        vertices=tuple(hull),
        slopes=tuple(slopes),
        widths=tuple(widths),
        du_min=hull[0].du,
        du_max=hull[-1].du,
        cost_at_min=hull[0].cost,
    )


def _hull_optimal_du_interval(hull: _ZoneStepHull, lam: float) -> tuple[float, float]:
    """Return closed interval [du_lo, du_hi] where ``lam in partial phi_t(du)``."""
    verts = hull.vertices
    n_seg = len(hull.slopes)
    if n_seg == 0:
        return (hull.du_min, hull.du_max)

    lo_idx = 0
    hi_idx = n_seg
    for i, slope in enumerate(hull.slopes):
        tol = _KKT_REL_TOL * max(1.0, abs(lam), abs(slope))
        if slope < lam - tol:
            lo_idx = i + 1
        if slope > lam + tol:
            hi_idx = i
            break
    if lo_idx > hi_idx:
        lo_idx = hi_idx
    return (verts[lo_idx].du, verts[hi_idx].du)


def _hull_interpolate_controls(
    hull: _ZoneStepHull,
    du: float,
) -> tuple[tuple[float, ...], float, float, float]:
    """Recover exact primal ``(state_weights, q_heat_kw, q_cool_kw, hull_cost)`` at ``du``."""
    verts = hull.vertices
    if len(verts) == 1 or du <= verts[0].du:
        v0 = verts[0]
        return (v0.state_weights, v0.q_heat_kw, v0.q_cool_kw, v0.cost)
    if du >= verts[-1].du:
        vn = verts[-1]
        return (vn.state_weights, vn.q_heat_kw, vn.q_cool_kw, vn.cost)

    # Linear scan (len(verts) <= ~10)
    for i in range(len(verts) - 1):
        va = verts[i]
        vb = verts[i + 1]
        if du <= vb.du:
            span = vb.du - va.du
            theta = 0.0 if span <= 0.0 else min(1.0, max(0.0, (du - va.du) / span))
            one_minus = 1.0 - theta
            w_mix = tuple(
                one_minus * wa + theta * wb
                for wa, wb in zip(va.state_weights, vb.state_weights, strict=True)
            )
            qh = one_minus * va.q_heat_kw + theta * vb.q_heat_kw
            qc = one_minus * va.q_cool_kw + theta * vb.q_cool_kw
            cost = one_minus * va.cost + theta * vb.cost
            return (w_mix, qh, qc, cost)

    vn = verts[-1]
    return (vn.state_weights, vn.q_heat_kw, vn.q_cool_kw, vn.cost)


class _SlopeTrickDEPQ:
    """Two-heap double-ended priority queue for O(T log T) convex piecewise-linear DP.

    Stores active segments ``(slope, width)`` with lazy multiplicative scaling
    ``(scale_s, scale_w)`` and automatic renormalization to prevent overflow or
    underflow across arbitrary horizon lengths (8,760h / 35,040+ steps).
    """

    __slots__ = (
        "_min_heap",
        "_max_heap",
        "_raw_slopes",
        "_raw_widths",
        "_scale_s",
        "_scale_w",
        "_renorm_count",
    )

    def __init__(self) -> None:
        self._min_heap: list[tuple[float, int]] = []
        self._max_heap: list[tuple[float, int]] = []
        self._raw_slopes: list[float] = []
        self._raw_widths: list[float] = []
        self._scale_s: float = 1.0
        self._scale_w: float = 1.0
        self._renorm_count: int = 0

    @property
    def renorm_count(self) -> int:
        return self._renorm_count

    def push(self, slope: float, width: float) -> None:
        if width <= 0.0:
            return
        sid = len(self._raw_slopes)
        rs = slope / self._scale_s
        rw = width / self._scale_w
        self._raw_slopes.append(rs)
        self._raw_widths.append(rw)
        heapq.heappush(self._min_heap, (rs, sid))
        heapq.heappush(self._max_heap, (-rs, sid))

    def apply_retention(self, gamma: float) -> tuple[float, float, float]:
        self._scale_w *= gamma
        self._scale_s /= gamma
        if (
            self._scale_w < _SCALE_RENORM_LOW
            or self._scale_w > _SCALE_RENORM_HIGH
            or self._scale_s < _SCALE_RENORM_LOW
            or self._scale_s > _SCALE_RENORM_HIGH
        ):
            return self._renormalize()
        return (0.0, 0.0, 0.0)

    def _renormalize(self) -> tuple[float, float, float]:
        """Materialize live segments and collapse sub-ULP decayed segments.

        Returns ``(collapsed_neg_cost, collapsed_neg_width, collapsed_pos_width)``.
        Because ``scale_s * scale_w == 1.0`` is an invariant, ``rs * rw`` equals
        the exact finite EUR cost integral even when ``rs * scale_s`` would
        overflow or ``rw * scale_w`` would become subnormal.
        """
        new_slopes: list[float] = []
        new_widths: list[float] = []
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        collapsed_neg_cost_terms: list[float] = []
        collapsed_neg_w_terms: list[float] = []
        collapsed_pos_w_terms: list[float] = []
        ss = self._scale_s
        sw = self._scale_w
        for rs, rw in zip(self._raw_slopes, self._raw_widths, strict=True):
            if rw <= 0.0:
                continue
            real_s = rs * ss
            real_w = rw * sw
            if (
                real_w <= _COLLAPSE_WIDTH_TOL
                or not math.isfinite(real_s)
                or abs(real_s) >= _COLLAPSE_SLOPE_MAX
            ):
                if rs < 0.0:
                    collapsed_neg_cost_terms.append(rs * rw)
                    collapsed_neg_w_terms.append(real_w)
                elif rs > 0.0:
                    collapsed_pos_w_terms.append(real_w)
                continue
            sid = len(new_slopes)
            new_slopes.append(real_s)
            new_widths.append(real_w)
            new_min.append((real_s, sid))
            new_max.append((-real_s, sid))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        self._raw_slopes = new_slopes
        self._raw_widths = new_widths
        self._min_heap = new_min
        self._max_heap = new_max
        self._scale_s = 1.0
        self._scale_w = 1.0
        self._renorm_count += 1
        return (
            math.fsum(collapsed_neg_cost_terms),
            math.fsum(collapsed_neg_w_terms),
            math.fsum(collapsed_pos_w_terms),
        )

    def trim_left(self, amount: float) -> tuple[float, float]:
        """Trim ``amount`` width from smallest slopes.

        Returns ``(boundary_slope, cost_integral_trimmed)``.
        """
        if amount <= 0.0:
            return (-math.inf, 0.0)
        rem = amount
        last_slope = -math.inf
        cost_terms: list[float] = []
        ss = self._scale_s
        sw = self._scale_w
        while rem > 0.0 and self._min_heap:
            rs, sid = heapq.heappop(self._min_heap)
            rw = self._raw_widths[sid]
            if rw <= 0.0:
                continue
            w = rw * sw
            s = rs * ss
            if w <= rem:
                self._raw_widths[sid] = 0.0
                # Exact non-overflowing cost integral (ss * sw == 1.0)
                cost_terms.append(rs * rw)
                if math.isfinite(s):
                    last_slope = s
                rem -= w
            else:
                self._raw_widths[sid] = (w - rem) / sw
                cost_terms.append(s * rem)
                if math.isfinite(s):
                    last_slope = s
                heapq.heappush(self._min_heap, (rs, sid))
                rem = 0.0
        return (last_slope, math.fsum(cost_terms))

    def trim_right(self, amount: float) -> float:
        """Trim ``amount`` width from largest slopes; return boundary slope."""
        if amount <= 0.0:
            return math.inf
        rem = amount
        last_slope = math.inf
        ss = self._scale_s
        sw = self._scale_w
        while rem > 0.0 and self._max_heap:
            neg_rs, sid = heapq.heappop(self._max_heap)
            rw = self._raw_widths[sid]
            if rw <= 0.0:
                continue
            w = rw * sw
            s = (-neg_rs) * ss
            if math.isfinite(s):
                last_slope = s
            if w <= rem:
                self._raw_widths[sid] = 0.0
                rem -= w
            else:
                self._raw_widths[sid] = (w - rem) / sw
                heapq.heappush(self._max_heap, (neg_rs, sid))
                rem = 0.0
        return last_slope

    def min_cost_offset(self) -> float:
        """Return exact ``min_{x in [L, R]} (F(x) - F(L))`` (integral of negative slopes)."""
        neg_terms: list[float] = []
        for rs, rw in zip(self._raw_slopes, self._raw_widths, strict=True):
            if rw > 0.0 and rs < 0.0:
                # Exact non-overflowing cost integral (scale_s * scale_w == 1.0)
                neg_terms.append(rs * rw)
        return math.fsum(neg_terms)

    def evaluate_and_subgradient_at(
        self,
        dom_lo: float,
        x_target: float,
    ) -> tuple[float, float]:
        """Return finite ``(F(x_target) - F(dom_lo), subgradient_at_x_target)``."""
        ss = self._scale_s
        sw = self._scale_w
        live: list[tuple[float, float, float]] = []
        collapsed_neg_terms: list[float] = []
        for rs, rw in zip(self._raw_slopes, self._raw_widths, strict=True):
            if rw <= 0.0:
                continue
            real_s = rs * ss
            real_w = rw * sw
            if (
                real_w <= _COLLAPSE_WIDTH_TOL
                or not math.isfinite(real_s)
                or abs(real_s) >= _COLLAPSE_SLOPE_MAX
            ):
                if rs < 0.0:
                    collapsed_neg_terms.append(rs * rw)
                continue
            live.append((real_s, real_w, rs * rw))
        live.sort(key=lambda item: item[0])

        if not live:
            return (math.fsum(collapsed_neg_terms), 0.0)

        need = max(0.0, x_target - dom_lo)
        integral_terms: list[float] = list(collapsed_neg_terms)
        if need <= 1e-13:
            return (math.fsum(integral_terms), live[0][0])

        rem = need
        last_slope = live[0][0]
        for s, w, seg_cost in live:
            last_slope = s
            if rem <= w:
                integral_terms.append(s * rem)
                return (math.fsum(integral_terms), s)
            integral_terms.append(seg_cost)
            rem -= w
        return (math.fsum(integral_terms), last_slope)


def _solve_coupled_glazing_hvac_dp(
    *,
    n_total_states: int,
    feasible_states_per_step: Sequence[Sequence[int]],
    glazing_thermal_kw_matrix: Sequence[Sequence[float]],
    lighting_el_kw_matrix: Sequence[Sequence[float]],
    glare_cost_eur_per_h_matrix: Sequence[Sequence[float]],
    outdoor_temp_c: Sequence[float],
    internal_heat_gain_kw: Sequence[float],
    base_electric_load_kw: Sequence[float],
    bipv_ac_kw: Sequence[float],
    import_price: Sequence[float],
    export_price: Sequence[float],
    allow_bipv_curtailment: bool,
    dt_hours: Sequence[float],
    c_thermal_kwh_per_k: float,
    ua_total_kw_per_k: float,
    t_init_c: float,
    t_min_c: Sequence[float],
    t_max_c: Sequence[float],
    q_cool_max_kw: float,
    q_heat_max_kw: float,
    cop_cool: Sequence[float],
    cop_heat: Sequence[float],
    terminal_mode: str,
) -> dict[str, Any]:
    """Solve coupled EC smart-glazing + zone thermal-mass HVAC + BIPV LP in O(T log T)."""
    n_steps = len(dt_hours)
    decay_rate = ua_total_kw_per_k / c_thermal_kwh_per_k

    lo_bounds = list(t_min_c)
    hi_bounds = list(t_max_c)
    for t in range(n_steps):
        if lo_bounds[t] > hi_bounds[t]:
            raise ValueError(
                f"t_min_c[{t}] ({lo_bounds[t]}) must be <= t_max_c[{t}] ({hi_bounds[t]})"
            )

    if terminal_mode == "at_most_initial":
        hi_bounds[n_steps - 1] = min(hi_bounds[n_steps - 1], t_init_c)
        if lo_bounds[n_steps - 1] > hi_bounds[n_steps - 1]:
            raise ValueError(
                f"Terminal constraint T_end <= {t_init_c} C conflicts with "
                f"t_min_c[{n_steps - 1}] = {lo_bounds[n_steps - 1]} C"
            )
    elif terminal_mode == "at_least_initial":
        lo_bounds[n_steps - 1] = max(lo_bounds[n_steps - 1], t_init_c)
        if lo_bounds[n_steps - 1] > hi_bounds[n_steps - 1]:
            raise ValueError(
                f"Terminal constraint T_end >= {t_init_c} C conflicts with "
                f"t_max_c[{n_steps - 1}] = {hi_bounds[n_steps - 1]} C"
            )

    gammas: list[float] = [0.0] * n_steps
    decoupled: list[bool] = [False] * n_steps
    betas: list[float] = [0.0] * n_steps
    drifts: list[float] = [0.0] * n_steps
    hulls: list[_ZoneStepHull] = []
    lam_left: list[float] = [-math.inf] * n_steps
    lam_right: list[float] = [math.inf] * n_steps

    depq = _SlopeTrickDEPQ()
    dom_lo = t_init_c
    dom_hi = t_init_c
    v_left_terms: list[float] = []
    total_renorms = 0
    decoupled_count = 0

    # 1. Forward Bellman DP pass
    for t in range(n_steps):
        dt_t = dt_hours[t]
        z = -decay_rate * dt_t
        if z <= _GAMMA_EXP_CUTOFF:
            gamma_t = 0.0
            one_minus_gamma = 1.0
            beta_t = 1.0 / ua_total_kw_per_k
            is_decoupled = True
        else:
            gamma_t = math.exp(z)
            if gamma_t <= _GAMMA_DECOUPLE_TOL:
                gamma_t = 0.0
                one_minus_gamma = 1.0
                beta_t = 1.0 / ua_total_kw_per_k
                is_decoupled = True
            else:
                one_minus_gamma = -math.expm1(z)
                beta_t = (dt_t / c_thermal_kwh_per_k) * _phi1(z)
                is_decoupled = False

        drift_t = (
            one_minus_gamma * outdoor_temp_c[t] + beta_t * internal_heat_gain_kw[t]
        )
        gammas[t] = gamma_t
        decoupled[t] = is_decoupled
        betas[t] = beta_t
        drifts[t] = drift_t

        if is_decoupled:
            decoupled_count += 1
            # Minimize F_{t-1} over [dom_lo, dom_hi] and decouple T_t from T_{t-1}
            v_left_terms.append(depq.min_cost_offset())
            total_renorms += depq.renorm_count
            depq = _SlopeTrickDEPQ()
            dom_lo = drift_t
            dom_hi = drift_t
        else:
            collapsed_neg_cost, collapsed_neg_w, collapsed_pos_w = depq.apply_retention(
                gamma_t
            )
            if collapsed_neg_cost != 0.0:
                v_left_terms.append(collapsed_neg_cost)
            dom_lo = gamma_t * dom_lo + drift_t + collapsed_neg_w
            dom_hi = gamma_t * dom_hi + drift_t - collapsed_pos_w
            if dom_lo > dom_hi:
                mid_dom = 0.5 * (dom_lo + dom_hi)
                dom_lo = mid_dom
                dom_hi = mid_dom

        hull = _build_zone_step_hull(
            n_total_states=n_total_states,
            feasible_indices=feasible_states_per_step[t],
            glazing_thermal_kw=glazing_thermal_kw_matrix[t],
            lighting_el_kw=lighting_el_kw_matrix[t],
            glare_cost_eur_per_h=glare_cost_eur_per_h_matrix[t],
            base_el_kw=base_electric_load_kw[t],
            bipv_kw=bipv_ac_kw[t],
            p_imp=import_price[t],
            p_exp=export_price[t],
            allow_curtailment=allow_bipv_curtailment,
            q_cool_max_kw=q_cool_max_kw,
            q_heat_max_kw=q_heat_max_kw,
            cop_cool=cop_cool[t],
            cop_heat=cop_heat[t],
            beta_k_per_kw=beta_t,
            dt_hours=dt_t,
        )
        hulls.append(hull)

        v_left_terms.append(hull.cost_at_min)
        for slope, width in zip(hull.slopes, hull.widths, strict=True):
            depq.push(slope, width)
        dom_lo += hull.du_min
        dom_hi += hull.du_max

        lo_t = lo_bounds[t]
        hi_t = hi_bounds[t]
        t_scale = max(1.0, hi_t - lo_t, abs(lo_t), abs(hi_t))
        if dom_lo > hi_t + _FEAS_TOL * t_scale or dom_hi < lo_t - _FEAS_TOL * t_scale:
            raise ValueError(
                f"Coupled glazing/HVAC thermal schedule infeasible at step {t}: "
                f"reachable [{dom_lo:.4f}, {dom_hi:.4f}] C outside "
                f"[{lo_t:.4f}, {hi_t:.4f}] C"
            )

        if dom_lo < lo_t:
            slope_l, trimmed_cost = depq.trim_left(lo_t - dom_lo)
            lam_left[t] = slope_l
            v_left_terms.append(trimmed_cost)
            dom_lo = lo_t
        if dom_hi > hi_t:
            lam_right[t] = depq.trim_right(dom_hi - hi_t)
            dom_hi = hi_t
        if dom_lo > dom_hi:
            mid = min(hi_t, max(lo_t, 0.5 * (dom_lo + dom_hi)))
            dom_lo = mid
            dom_hi = mid

    total_renorms += depq.renorm_count

    # 2. Terminal shadow value mu_{T-1} & exact forward Bellman objective
    if terminal_mode == "equal_initial":
        t_scale = max(
            1.0, abs(t_init_c), hi_bounds[n_steps - 1] - lo_bounds[n_steps - 1]
        )
        if (
            t_init_c < dom_lo - _FEAS_TOL * t_scale
            or t_init_c > dom_hi + _FEAS_TOL * t_scale
        ):
            raise ValueError(
                f"Terminal constraint T_end == {t_init_c} C infeasible; "
                f"reachable terminal range is [{dom_lo:.4f}, {dom_hi:.4f}] C"
            )
        t_end_clamped = min(dom_hi, max(dom_lo, t_init_c))
        term_offset, mu_next = depq.evaluate_and_subgradient_at(dom_lo, t_end_clamped)
        v_left_terms.append(term_offset)
    else:
        v_left_terms.append(depq.min_cost_offset())
        mu_next = 0.0

    dp_bellman_value_eur = math.fsum(v_left_terms)

    # 3. Backward dual shadow-price pass (O(T))
    mu_opt: list[float] = [0.0] * n_steps
    lam_opt: list[float] = [0.0] * n_steps
    for t in range(n_steps - 1, -1, -1):
        mu_t = mu_next
        mu_opt[t] = mu_t
        lam_t = min(lam_right[t], max(lam_left[t], mu_t))
        lam_opt[t] = lam_t
        mu_next = 0.0 if decoupled[t] else gammas[t] * lam_t

    # 4. Forward KKT reachability pass (O(T))
    f_bounds: list[float] = [0.0] * n_steps
    g_bounds: list[float] = [0.0] * n_steps
    du_lo_list: list[float] = [0.0] * n_steps
    du_hi_list: list[float] = [0.0] * n_steps

    prev_f = t_init_c
    prev_g = t_init_c
    for t in range(n_steps):
        du_lo, du_hi = _hull_optimal_du_interval(hulls[t], lam_opt[t])
        du_lo_list[t] = du_lo
        du_hi_list[t] = du_hi

        box_lo = lo_bounds[t]
        box_hi = hi_bounds[t]
        if t == n_steps - 1 and terminal_mode == "equal_initial":
            box_lo = t_init_c
            box_hi = t_init_c
        else:
            cs_tol = _KKT_REL_TOL * max(1.0, abs(mu_opt[t]), abs(lam_opt[t]))
            if mu_opt[t] < lam_opt[t] - cs_tol:
                box_hi = lo_bounds[t]
            elif mu_opt[t] > lam_opt[t] + cs_tol:
                box_lo = hi_bounds[t]

        if decoupled[t]:
            ft = max(box_lo, drifts[t] + du_lo)
            gt = min(box_hi, drifts[t] + du_hi)
        else:
            ft = max(box_lo, gammas[t] * prev_f + drifts[t] + du_lo)
            gt = min(box_hi, gammas[t] * prev_g + drifts[t] + du_hi)
        if ft > gt:
            mid = min(box_hi, max(box_lo, 0.5 * (ft + gt)))
            ft = mid
            gt = mid
        f_bounds[t] = ft
        g_bounds[t] = gt
        prev_f = ft
        prev_g = gt

    # 5. Backward primal temperature recovery (O(T))
    t_opt: list[float] = [0.0] * n_steps
    if terminal_mode == "equal_initial":
        t_opt[n_steps - 1] = t_init_c
    else:
        t_opt[n_steps - 1] = f_bounds[n_steps - 1]

    for t in range(n_steps - 1, 0, -1):
        if decoupled[t]:
            t_opt[t - 1] = f_bounds[t - 1]
            continue
        t_curr = t_opt[t]
        req_lo = (t_curr - drifts[t] - du_hi_list[t]) / gammas[t]
        req_hi = (t_curr - drifts[t] - du_lo_list[t]) / gammas[t]
        lo_p = max(f_bounds[t - 1], req_lo)
        hi_p = min(g_bounds[t - 1], req_hi)
        if lo_p > hi_p:
            t_opt[t - 1] = min(
                g_bounds[t - 1], max(f_bounds[t - 1], 0.5 * (req_lo + req_hi))
            )
        else:
            t_opt[t - 1] = lo_p

    # 6. Primal control extraction & exact forward thermal simulation parity check
    state_weights_out: list[tuple[float, ...]] = []
    q_heat_out: list[float] = [0.0] * n_steps
    q_cool_out: list[float] = [0.0] * n_steps
    hull_cost_terms: list[float] = [0.0] * n_steps

    max_bal_err = 0.0
    t_prev_opt = t_init_c
    t_prev_sim = t_init_c
    t_sim_out: list[float] = [0.0] * n_steps

    for t in range(n_steps):
        t_curr = t_opt[t]
        du_real = t_curr - gammas[t] * t_prev_opt - drifts[t]
        w_mix, qh, qc, h_cost = _hull_interpolate_controls(hulls[t], du_real)
        qh = min(q_heat_max_kw, max(0.0, qh))
        qc = min(q_cool_max_kw, max(0.0, qc))

        # Re-normalize convex weights strictly to sum to 1.0
        w_clamped = [max(0.0, w) for w in w_mix]
        w_total = math.fsum(w_clamped)
        if w_total > 0.0:
            w_norm = tuple(w / w_total for w in w_clamped)
        else:
            w_fallback = [0.0] * n_total_states
            w_fallback[feasible_states_per_step[t][0]] = 1.0
            w_norm = tuple(w_fallback)

        g_eff = math.fsum(
            w_norm[k] * glazing_thermal_kw_matrix[t][k] for k in range(n_total_states)
        )
        t_sim = gammas[t] * t_prev_sim + drifts[t] + betas[t] * (g_eff + qh - qc)
        bal_err = abs(t_sim - t_curr)
        if bal_err > max_bal_err:
            max_bal_err = bal_err

        state_weights_out.append(w_norm)
        q_heat_out[t] = qh
        q_cool_out[t] = qc
        hull_cost_terms[t] = h_cost
        t_sim_out[t] = t_sim
        t_prev_opt = t_curr
        t_prev_sim = t_sim

    return {
        "dp_bellman_value_eur": dp_bellman_value_eur,
        "hull_cost_sum_eur": math.fsum(hull_cost_terms),
        "indoor_temp_c": t_sim_out,
        "state_weights": state_weights_out,
        "q_heat_kw": q_heat_out,
        "q_cool_kw": q_cool_out,
        "shadow_price_eur_per_k": lam_opt,
        "gammas": gammas,
        "decoupled": decoupled,
        "betas": betas,
        "drifts": drifts,
        "max_thermal_balance_error_c": max_bal_err,
        "solver_renormalizations": total_renorms,
        "decoupled_steps": decoupled_count,
    }


# ---------------------------------------------------------------------------
# Baseline: Static Clear-Glazing + No-BIPV with Exact Backward Thermal Envelope
# ---------------------------------------------------------------------------
def _simulate_static_clear_baseline(
    *,
    clear_glazing_thermal_kw: Sequence[float],
    gammas: Sequence[float],
    decoupled: Sequence[bool],
    betas: Sequence[float],
    drifts: Sequence[float],
    t_init_c: float,
    t_min_c: Sequence[float],
    t_max_c: Sequence[float],
    q_cool_max_kw: float,
    q_heat_max_kw: float,
    baseline_heat_setpoint_c: float | None,
    baseline_cool_setpoint_c: float | None,
    terminal_mode: str,
) -> dict[str, Any]:
    """Simulate static clear-glazing baseline with exact backward feasibility envelope.

    Guarantees thermal & terminal feasibility whenever static clear glazing has
    any feasible trajectory, so ``optimized_total_cost_eur <= baseline_total_cost_eur``
    holds unconditionally.
    """
    n_steps = len(gammas)
    base_drifts = [
        drifts[t] + betas[t] * clear_glazing_thermal_kw[t] for t in range(n_steps)
    ]

    lo_eff = list(t_min_c)
    hi_eff = list(t_max_c)
    if terminal_mode == "equal_initial":
        lo_eff[n_steps - 1] = t_init_c
        hi_eff[n_steps - 1] = t_init_c
    elif terminal_mode == "at_most_initial":
        hi_eff[n_steps - 1] = min(hi_eff[n_steps - 1], t_init_c)
    elif terminal_mode == "at_least_initial":
        lo_eff[n_steps - 1] = max(lo_eff[n_steps - 1], t_init_c)

    # 1. Exact backward feasibility envelope [env_lo[t], env_hi[t]] for T_t (after step t)
    env_lo: list[float] = [0.0] * n_steps
    env_hi: list[float] = [0.0] * n_steps
    env_lo[n_steps - 1] = lo_eff[n_steps - 1]
    env_hi[n_steps - 1] = hi_eff[n_steps - 1]

    feasible = env_lo[n_steps - 1] <= env_hi[n_steps - 1] + _FEAS_TOL

    for t in range(n_steps - 2, -1, -1):
        g_next = gammas[t + 1]
        d_next = base_drifts[t + 1]
        b_next = betas[t + 1]
        if decoupled[t + 1]:
            max_reach = d_next + b_next * q_heat_max_kw
            min_reach = d_next - b_next * q_cool_max_kw
            if (
                max_reach < env_lo[t + 1] - _FEAS_TOL
                or min_reach > env_hi[t + 1] + _FEAS_TOL
            ):
                feasible = False
            env_lo[t] = lo_eff[t]
            env_hi[t] = hi_eff[t]
        else:
            req_lo = (env_lo[t + 1] - d_next - b_next * q_heat_max_kw) / g_next
            req_hi = (env_hi[t + 1] - d_next + b_next * q_cool_max_kw) / g_next
            e_lo = max(lo_eff[t], req_lo)
            e_hi = min(hi_eff[t], req_hi)
            if e_lo > e_hi + _FEAS_TOL:
                feasible = False
                mid = min(hi_eff[t], max(lo_eff[t], 0.5 * (e_lo + e_hi)))
                e_lo = mid
                e_hi = mid
            elif e_lo > e_hi:
                mid = 0.5 * (e_lo + e_hi)
                e_lo = mid
                e_hi = mid
            env_lo[t] = e_lo
            env_hi[t] = e_hi

    # Check initial state t_init_c feasibility for step 0
    if decoupled[0]:
        init_min_reach = base_drifts[0] - betas[0] * q_cool_max_kw
        init_max_reach = base_drifts[0] + betas[0] * q_heat_max_kw
    else:
        init_min_reach = (
            gammas[0] * t_init_c + base_drifts[0] - betas[0] * q_cool_max_kw
        )
        init_max_reach = (
            gammas[0] * t_init_c + base_drifts[0] + betas[0] * q_heat_max_kw
        )
    if init_max_reach < env_lo[0] - _FEAS_TOL or init_min_reach > env_hi[0] + _FEAS_TOL:
        feasible = False

    # 2. Forward deadband thermostat rollout clipped to backward feasibility envelope
    t_base: list[float] = [0.0] * n_steps
    q_heat_base: list[float] = [0.0] * n_steps
    q_cool_base: list[float] = [0.0] * n_steps
    max_violation = 0.0

    t_prev = t_init_c
    for t in range(n_steps):
        t_free = (
            base_drifts[t] if decoupled[t] else (gammas[t] * t_prev + base_drifts[t])
        )
        e_lo = env_lo[t]
        e_hi = env_hi[t]

        sp_lo = (
            lo_eff[t] if baseline_heat_setpoint_c is None else baseline_heat_setpoint_c
        )
        sp_hi = (
            hi_eff[t] if baseline_cool_setpoint_c is None else baseline_cool_setpoint_c
        )
        db_lo = min(e_hi, max(e_lo, sp_lo))
        db_hi = max(e_lo, min(e_hi, sp_hi))
        if db_lo > db_hi:
            mid = 0.5 * (e_lo + e_hi)
            db_lo = mid
            db_hi = mid

        t_target = min(db_hi, max(db_lo, t_free))
        q_req = (t_target - t_free) / betas[t]
        if q_req > 0.0:
            qh = min(q_heat_max_kw, q_req)
            qc = 0.0
        elif q_req < 0.0:
            qh = 0.0
            qc = min(q_cool_max_kw, -q_req)
        else:
            qh = 0.0
            qc = 0.0

        t_curr = t_free + betas[t] * (qh - qc)
        viol = max(0.0, lo_eff[t] - t_curr, t_curr - hi_eff[t])
        if viol > max_violation:
            max_violation = viol

        t_base[t] = t_curr
        q_heat_base[t] = qh
        q_cool_base[t] = qc
        t_prev = t_curr

    if max_violation > 1e-6:
        feasible = False

    return {
        "feasible": feasible,
        "max_comfort_violation_c": max_violation,
        "indoor_temp_c": t_base,
        "q_heat_kw": q_heat_base,
        "q_cool_kw": q_cool_base,
    }


# ---------------------------------------------------------------------------
# Public API 5: End-to-End BIPV + Electrochromic Smart-Glazing Co-Simulation
# ---------------------------------------------------------------------------
def simulate_bipv_smart_glazing(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run full BIPV vertical-facade Perez + EC smart-glazing + HVAC co-simulation.

    Returns baseline vs optimized energy, glare, BIPV self-consumption, CO2,
    economic KPIs, numerical parity diagnostics, and optional per-timestep traces.
    Does not mutate ``params`` or any nested caller container.
    """
    p = _require_mapping(params, "params")

    # 1. Primary facade Perez irradiance & primary BIPV array
    primary_perez = compute_perez_facade_irradiance(p)
    n_steps = len(primary_perez["poa_total_w_m2"])

    outdoor_temp_c = _require_float_sequence(
        p.get("outdoor_temp_c"),
        "outdoor_temp_c",
        expected_len=n_steps,
        min_val=_MIN_TEMP_C,
        max_val=_MAX_TEMP_C,
    )
    wind_speed_m_s = _require_scalar_or_sequence(
        p.get("wind_speed_m_s", _DEFAULT_WIND_SPEED_M_S),
        "wind_speed_m_s",
        n_steps,
        min_val=0.0,
    )
    dt_hours = _require_scalar_or_sequence(
        p.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        n_steps,
        min_val=0.0,
        min_exclusive=True,
    )
    import_price = _require_scalar_or_sequence(
        p.get("import_price_eur_per_kwh"),
        "import_price_eur_per_kwh",
        n_steps,
    )
    raw_export = p.get("export_price_eur_per_kwh")
    if raw_export is None:
        export_price = [min(0.0, imp) for imp in import_price]
    else:
        export_price = _require_scalar_or_sequence(
            raw_export, "export_price_eur_per_kwh", n_steps
        )
    for t in range(n_steps):
        if export_price[t] > import_price[t] + 1e-12:
            raise ValueError(
                f"export_price_eur_per_kwh[{t}] ({export_price[t]}) must be <= "
                f"import_price_eur_per_kwh[{t}] ({import_price[t]}) to prevent arbitrage"
            )

    occupancy = _require_scalar_or_sequence(
        p.get("occupancy", 1.0), "occupancy", n_steps, min_val=0.0, max_val=1.0
    )
    internal_heat_gain_kw = _require_scalar_or_sequence(
        p.get("internal_heat_gain_kw", 0.0),
        "internal_heat_gain_kw",
        n_steps,
        min_val=0.0,
    )
    base_electric_load_kw = _require_scalar_or_sequence(
        p.get("base_electric_load_kw", 0.0),
        "base_electric_load_kw",
        n_steps,
        min_val=0.0,
    )
    t_min_c = _require_scalar_or_sequence(
        p.get("t_min_c", _DEFAULT_T_MIN_C),
        "t_min_c",
        n_steps,
        min_val=_MIN_TEMP_C,
        max_val=_MAX_TEMP_C,
    )
    t_max_c = _require_scalar_or_sequence(
        p.get("t_max_c", _DEFAULT_T_MAX_C),
        "t_max_c",
        n_steps,
        min_val=_MIN_TEMP_C,
        max_val=_MAX_TEMP_C,
    )
    cop_cool = _require_scalar_or_sequence(
        p.get("cop_cool", _DEFAULT_COP_COOL),
        "cop_cool",
        n_steps,
        min_val=0.0,
        min_exclusive=True,
    )
    cop_heat = _require_scalar_or_sequence(
        p.get("cop_heat", _DEFAULT_COP_HEAT),
        "cop_heat",
        n_steps,
        min_val=0.0,
        min_exclusive=True,
    )
    grid_carbon = _require_scalar_or_sequence(
        p.get("grid_carbon_intensity_kg_per_kwh", _DEFAULT_GRID_CARBON_KG_KWH),
        "grid_carbon_intensity_kg_per_kwh",
        n_steps,
        min_val=0.0,
    )

    # Primary BIPV parameters
    bipv_area_m2 = _require_finite_float(
        p.get("bipv_area_m2", _DEFAULT_BIPV_AREA_M2), "bipv_area_m2", min_val=0.0
    )
    bipv_efficiency_stc = _require_finite_float(
        p.get("bipv_efficiency_stc", _DEFAULT_BIPV_EFFICIENCY_STC),
        "bipv_efficiency_stc",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    raw_bipv_rated = p.get("bipv_rated_kwp")
    bipv_rated_kwp = (
        None
        if raw_bipv_rated is None
        else _require_finite_float(raw_bipv_rated, "bipv_rated_kwp", min_val=0.0)
    )
    bipv_temp_coeff_per_c = _require_finite_float(
        p.get("bipv_temp_coeff_per_c", _DEFAULT_BIPV_TEMP_COEFF_PER_C),
        "bipv_temp_coeff_per_c",
        min_val=-0.02,
        max_val=0.0,
    )
    bipv_thermal_model = _require_str_choice(
        p.get("bipv_thermal_model", "faiman"),
        "bipv_thermal_model",
        _VALID_BIPV_THERMAL_MODELS,
    )
    faiman_u0 = _require_finite_float(
        p.get("faiman_u0", _DEFAULT_FAIMAN_U0),
        "faiman_u0",
        min_val=0.0,
        min_exclusive=True,
    )
    faiman_u1 = _require_finite_float(
        p.get("faiman_u1", _DEFAULT_FAIMAN_U1), "faiman_u1", min_val=0.0
    )
    bipv_inoct_c = _require_finite_float(
        p.get("bipv_inoct_c", _DEFAULT_BIPV_INOCT_C),
        "bipv_inoct_c",
        min_val=20.0,
        min_exclusive=True,
        max_val=100.0,
    )
    soiling_loss = _require_finite_float(
        p.get("soiling_loss_fraction", _DEFAULT_SOILING_LOSS),
        "soiling_loss_fraction",
        min_val=0.0,
        max_val=1.0,
        max_exclusive=True,
    )
    inverter_efficiency = _require_finite_float(
        p.get("inverter_efficiency", _DEFAULT_INVERTER_EFFICIENCY),
        "inverter_efficiency",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    raw_inv_cap = p.get("inverter_ac_limit_kw")
    inverter_ac_limit_kw = (
        None
        if raw_inv_cap is None
        else _require_finite_float(
            raw_inv_cap, "inverter_ac_limit_kw", min_val=0.0, min_exclusive=True
        )
    )

    primary_bipv = _simulate_single_bipv_facade(
        perez=primary_perez,
        outdoor_temp_c=outdoor_temp_c,
        wind_speed_m_s=wind_speed_m_s,
        dt_hours=dt_hours,
        bipv_area_m2=bipv_area_m2,
        bipv_efficiency_stc=bipv_efficiency_stc,
        bipv_rated_kwp=bipv_rated_kwp,
        bipv_temp_coeff_per_c=bipv_temp_coeff_per_c,
        bipv_thermal_model=bipv_thermal_model,
        faiman_u0=faiman_u0,
        faiman_u1=faiman_u1,
        bipv_inoct_c=bipv_inoct_c,
        soiling_loss_fraction=soiling_loss,
        inverter_efficiency=inverter_efficiency,
        inverter_ac_limit_kw=inverter_ac_limit_kw,
    )

    total_bipv_ac_kw = list(primary_bipv["ac_power_kw"])
    total_bipv_rated_kwp = float(primary_bipv["bipv_rated_kwp"])

    # Optional additional BIPV facades (e.g., East/West/North orientations)
    raw_extra = p.get("additional_bipv_facades")
    extra_facade_summaries: list[dict[str, Any]] = []
    if raw_extra is not None:
        if isinstance(raw_extra, (str, bytes, bytearray)) or not isinstance(
            raw_extra, Sequence
        ):
            raise ValueError("additional_bipv_facades must be a sequence of mappings")
        for idx, raw_f in enumerate(raw_extra):
            fm = _require_mapping(raw_f, f"additional_bipv_facades[{idx}]")
            sub_params: dict[str, Any] = {
                "dni_w_m2": p["dni_w_m2"],
                "dhi_w_m2": p["dhi_w_m2"],
                "solar_zenith_deg": p["solar_zenith_deg"],
                "solar_azimuth_deg": p["solar_azimuth_deg"],
                "outdoor_temp_c": outdoor_temp_c,
                "wind_speed_m_s": wind_speed_m_s,
                "dt_hours": dt_hours,
                "facade_azimuth_deg": fm.get(
                    "facade_azimuth_deg", _DEFAULT_FACADE_AZIMUTH_DEG
                ),
                "facade_tilt_deg": fm.get("facade_tilt_deg", _DEFAULT_FACADE_TILT_DEG),
                "ground_albedo": fm.get(
                    "ground_albedo", p.get("ground_albedo", _DEFAULT_GROUND_ALBEDO)
                ),
                "iam_model": fm.get("iam_model", p.get("iam_model", "martin_ruiz")),
                "iam_ar": fm.get("iam_ar", p.get("iam_ar", _DEFAULT_IAM_AR)),
                "iam_b0": fm.get("iam_b0", p.get("iam_b0", _DEFAULT_IAM_B0)),
                "horizon_elevation_deg": fm.get("horizon_elevation_deg", 0.0),
                "overhang_depth_m": fm.get("overhang_depth_m", 0.0),
                "overhang_gap_m": fm.get("overhang_gap_m", 0.0),
                "facade_height_m": fm.get("facade_height_m", _DEFAULT_FACADE_HEIGHT_M),
                "bipv_area_m2": fm.get("bipv_area_m2", _DEFAULT_BIPV_AREA_M2),
                "bipv_efficiency_stc": fm.get(
                    "bipv_efficiency_stc", bipv_efficiency_stc
                ),
                "bipv_rated_kwp": fm.get("bipv_rated_kwp"),
                "bipv_temp_coeff_per_c": fm.get(
                    "bipv_temp_coeff_per_c", bipv_temp_coeff_per_c
                ),
                "bipv_thermal_model": fm.get("bipv_thermal_model", bipv_thermal_model),
                "faiman_u0": fm.get("faiman_u0", faiman_u0),
                "faiman_u1": fm.get("faiman_u1", faiman_u1),
                "bipv_inoct_c": fm.get("bipv_inoct_c", bipv_inoct_c),
                "soiling_loss_fraction": fm.get("soiling_loss_fraction", soiling_loss),
                "inverter_efficiency": fm.get(
                    "inverter_efficiency", inverter_efficiency
                ),
                "inverter_ac_limit_kw": fm.get("inverter_ac_limit_kw"),
            }
            if "ghi_w_m2" in p and p["ghi_w_m2"] is not None:
                sub_params["ghi_w_m2"] = p["ghi_w_m2"]
            if "dni_extra_w_m2" in p:
                sub_params["dni_extra_w_m2"] = p["dni_extra_w_m2"]
            if "external_shading_factor" in fm:
                sub_params["external_shading_factor"] = fm["external_shading_factor"]
            sub_res = simulate_bipv_facade(sub_params)
            sub_ac: Sequence[float] = sub_res["ac_power_kw"]
            for t in range(n_steps):
                total_bipv_ac_kw[t] += sub_ac[t]
            total_bipv_rated_kwp += float(sub_res["bipv_rated_kwp"])
            extra_facade_summaries.append(
                {
                    "facade_azimuth_deg": sub_res["perez"]["facade_azimuth_deg"],
                    "facade_tilt_deg": sub_res["perez"]["facade_tilt_deg"],
                    "bipv_rated_kwp": sub_res["bipv_rated_kwp"],
                    "total_generation_kwh": sub_res["total_generation_kwh"],
                    "specific_yield_kwh_per_kwp": sub_res["specific_yield_kwh_per_kwp"],
                }
            )

    # 2. Electrochromic glazing optical / daylight / solar evaluation
    ec_states = _parse_ec_states(p.get("ec_states"))
    n_states = len(ec_states)

    window_area_m2 = _require_finite_float(
        p.get("window_area_m2", _DEFAULT_WINDOW_AREA_M2),
        "window_area_m2",
        min_val=0.0,
    )
    window_frame_fraction = _require_finite_float(
        p.get("window_frame_fraction", _DEFAULT_WINDOW_FRAME_FRACTION),
        "window_frame_fraction",
        min_val=0.0,
        max_val=0.5,
    )
    luminous_efficacy = _require_finite_float(
        p.get("luminous_efficacy_lm_per_w", _DEFAULT_LUMINOUS_EFFICACY_LM_W),
        "luminous_efficacy_lm_per_w",
        min_val=0.0,
        min_exclusive=True,
    )
    daylight_transfer_factor = _require_finite_float(
        p.get("daylight_transfer_factor", _DEFAULT_DAYLIGHT_TRANSFER_FACTOR),
        "daylight_transfer_factor",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    target_lux = _require_finite_float(
        p.get("target_illuminance_lux", _DEFAULT_TARGET_ILLUMINANCE_LUX),
        "target_illuminance_lux",
        min_val=0.0,
        min_exclusive=True,
    )
    glare_lux = _require_finite_float(
        p.get("glare_illuminance_threshold_lux", _DEFAULT_GLARE_THRESHOLD_LUX),
        "glare_illuminance_threshold_lux",
        min_val=0.0,
        min_exclusive=True,
    )
    eye_factor = _require_finite_float(
        p.get("eye_illuminance_factor", _DEFAULT_EYE_ILLUMINANCE_FACTOR),
        "eye_illuminance_factor",
        min_val=0.0,
        min_exclusive=True,
        max_val=1.0,
    )
    floor_area_m2 = _require_finite_float(
        p.get("floor_area_m2", _DEFAULT_FLOOR_AREA_M2),
        "floor_area_m2",
        min_val=0.0,
        min_exclusive=True,
    )
    lpd_w_m2 = _require_finite_float(
        p.get("lighting_power_density_w_m2", _DEFAULT_LPD_W_M2),
        "lighting_power_density_w_m2",
        min_val=0.0,
    )
    lighting_min_frac = _require_finite_float(
        p.get("lighting_min_power_fraction", _DEFAULT_LIGHTING_MIN_FRACTION),
        "lighting_min_power_fraction",
        min_val=0.0,
        max_val=1.0,
    )
    lighting_heat_gain_frac = _require_finite_float(
        p.get("lighting_heat_gain_fraction", _DEFAULT_LIGHTING_HEAT_GAIN_FRACTION),
        "lighting_heat_gain_fraction",
        min_val=0.0,
        max_val=1.0,
    )
    enforce_glare_limit = _require_bool(
        p.get("enforce_glare_limit", False), "enforce_glare_limit"
    )
    glare_penalty_eur_per_klux_h = _require_finite_float(
        p.get("glare_penalty_eur_per_klux_h", 0.0),
        "glare_penalty_eur_per_klux_h",
        min_val=0.0,
    )
    glazing_control_mode = _require_str_choice(
        p.get("glazing_control_mode", "continuous"),
        "glazing_control_mode",
        _VALID_GLAZING_CONTROL_MODES,
    )

    # 3. Zone thermal mass & HVAC parameters
    c_thermal = _require_finite_float(
        p.get("c_thermal_kwh_per_k", _DEFAULT_C_THERMAL_KWH_K),
        "c_thermal_kwh_per_k",
        min_val=0.0,
        min_exclusive=True,
    )
    ua_opaque = _require_finite_float(
        p.get("ua_opaque_kw_per_k", _DEFAULT_UA_OPAQUE_KW_K),
        "ua_opaque_kw_per_k",
        min_val=0.0,
    )
    t_init_c = _require_finite_float(
        p.get("t_init_c", _DEFAULT_T_INIT_C),
        "t_init_c",
        min_val=_MIN_TEMP_C,
        max_val=_MAX_TEMP_C,
    )
    q_cool_max_kw = _require_finite_float(
        p.get("q_cool_max_kw", _DEFAULT_Q_COOL_MAX_KW), "q_cool_max_kw", min_val=0.0
    )
    q_heat_max_kw = _require_finite_float(
        p.get("q_heat_max_kw", _DEFAULT_Q_HEAT_MAX_KW), "q_heat_max_kw", min_val=0.0
    )
    raw_base_heat_sp = p.get("baseline_heat_setpoint_c")
    baseline_heat_sp = (
        None
        if raw_base_heat_sp is None
        else _require_finite_float(
            raw_base_heat_sp,
            "baseline_heat_setpoint_c",
            min_val=_MIN_TEMP_C,
            max_val=_MAX_TEMP_C,
        )
    )
    raw_base_cool_sp = p.get("baseline_cool_setpoint_c")
    baseline_cool_sp = (
        None
        if raw_base_cool_sp is None
        else _require_finite_float(
            raw_base_cool_sp,
            "baseline_cool_setpoint_c",
            min_val=_MIN_TEMP_C,
            max_val=_MAX_TEMP_C,
        )
    )
    if (
        baseline_heat_sp is not None
        and baseline_cool_sp is not None
        and baseline_heat_sp > baseline_cool_sp
    ):
        raise ValueError(
            f"baseline_heat_setpoint_c ({baseline_heat_sp}) must be <= "
            f"baseline_cool_setpoint_c ({baseline_cool_sp})"
        )

    terminal_mode = _require_str_choice(
        p.get("terminal_mode", "free"), "terminal_mode", _VALID_TERMINAL_MODES
    )
    allow_bipv_curtailment = _require_bool(
        p.get("allow_bipv_curtailment", True), "allow_bipv_curtailment"
    )
    export_carbon_credit = _require_finite_float(
        p.get("export_carbon_credit_fraction", _DEFAULT_EXPORT_CARBON_CREDIT),
        "export_carbon_credit_fraction",
        min_val=0.0,
        max_val=1.0,
    )
    include_timeseries = _require_bool(
        p.get("include_timeseries", True), "include_timeseries"
    )

    # Overall zone thermal conductance UA_tot (kW/K) using clear-state baseline U_win
    u_base = ec_states[0].u_value_w_m2k
    ua_total = ua_opaque + (window_area_m2 * u_base) / 1000.0

    # Precompute per-step, per-state thermal gains, lighting power, illuminance, glare
    poa_win_eff: Sequence[float] = primary_perez["poa_effective_w_m2"]
    glazed_aperture_m2 = window_area_m2 * (1.0 - window_frame_fraction)
    max_lighting_kw_base = (lpd_w_m2 * floor_area_m2) / 1000.0

    glazing_thermal_matrix: list[list[float]] = []
    shg_matrix: list[list[float]] = []
    lighting_matrix: list[list[float]] = []
    illum_matrix: list[list[float]] = []
    dgp_matrix: list[list[float]] = []
    glare_cost_matrix: list[list[float]] = []
    feasible_states_per_step: list[list[int]] = []

    for t in range(n_steps):
        g_eff = poa_win_eff[t]
        occ = occupancy[t]
        ext_lux = g_eff * luminous_efficacy
        p_light_full = max_lighting_kw_base * occ
        t_mid = 0.5 * (t_min_c[t] + t_max_c[t])
        dt_out_mid = outdoor_temp_c[t] - t_mid

        row_th: list[float] = []
        row_shg: list[float] = []
        row_lt: list[float] = []
        row_il: list[float] = []
        row_dgp: list[float] = []
        row_gc: list[float] = []

        for st in ec_states:
            e_int = ext_lux * st.t_vis * daylight_transfer_factor
            e_eye = ext_lux * st.t_vis * eye_factor
            dgp = min(1.0, 5.87e-5 * e_eye + 0.16)
            if occ > 0.0 and p_light_full > 0.0:
                df_ratio = min(1.0, e_int / target_lux)
                p_lt = p_light_full * (
                    lighting_min_frac + (1.0 - lighting_min_frac) * (1.0 - df_ratio)
                )
            else:
                p_lt = 0.0

            q_shg = (glazed_aperture_m2 * st.shgc * g_eff) / 1000.0
            dq_cond = (
                window_area_m2 * (st.u_value_w_m2k - u_base) * dt_out_mid
            ) / 1000.0
            q_th = q_shg + lighting_heat_gain_frac * p_lt + dq_cond

            excess_lux = max(0.0, e_int - glare_lux) if occ > 0.0 else 0.0
            gc_h = glare_penalty_eur_per_klux_h * (excess_lux / 1000.0)

            row_th.append(q_th)
            row_shg.append(q_shg)
            row_lt.append(p_lt)
            row_il.append(e_int)
            row_dgp.append(dgp)
            row_gc.append(gc_h)

        glazing_thermal_matrix.append(row_th)
        shg_matrix.append(row_shg)
        lighting_matrix.append(row_lt)
        illum_matrix.append(row_il)
        dgp_matrix.append(row_dgp)
        glare_cost_matrix.append(row_gc)

        if enforce_glare_limit and occ > 0.0:
            compliant = [k for k in range(n_states) if row_il[k] <= glare_lux + 1e-9]
            if compliant:
                feasible_states_per_step.append(compliant)
            else:
                # All states exceed glare threshold: pick minimum-illuminance state
                min_k = min(range(n_states), key=lambda k: row_il[k])
                feasible_states_per_step.append([min_k])
        else:
            feasible_states_per_step.append(list(range(n_states)))

    # 4. Solve exact O(T log T) Slope Trick Bellman DP
    dp_res = _solve_coupled_glazing_hvac_dp(
        n_total_states=n_states,
        feasible_states_per_step=feasible_states_per_step,
        glazing_thermal_kw_matrix=glazing_thermal_matrix,
        lighting_el_kw_matrix=lighting_matrix,
        glare_cost_eur_per_h_matrix=glare_cost_matrix,
        outdoor_temp_c=outdoor_temp_c,
        internal_heat_gain_kw=internal_heat_gain_kw,
        base_electric_load_kw=base_electric_load_kw,
        bipv_ac_kw=total_bipv_ac_kw,
        import_price=import_price,
        export_price=export_price,
        allow_bipv_curtailment=allow_bipv_curtailment,
        dt_hours=dt_hours,
        c_thermal_kwh_per_k=c_thermal,
        ua_total_kw_per_k=ua_total,
        t_init_c=t_init_c,
        t_min_c=t_min_c,
        t_max_c=t_max_c,
        q_cool_max_kw=q_cool_max_kw,
        q_heat_max_kw=q_heat_max_kw,
        cop_cool=cop_cool,
        cop_heat=cop_heat,
        terminal_mode=terminal_mode,
    )

    # Optional discrete pure-state mode: snap fractional states via highest weight
    # (tie-breaking on dual reduced cost) and re-solve exact HVAC Slope Trick DP.
    if glazing_control_mode == "discrete":
        snapped_feasible: list[list[int]] = []
        opt_weights_cont: Sequence[tuple[float, ...]] = dp_res["state_weights"]
        for t in range(n_steps):
            wt = opt_weights_cont[t]
            best_k = max(feasible_states_per_step[t], key=lambda k: wt[k])
            snapped_feasible.append([best_k])
        try:
            dp_res = _solve_coupled_glazing_hvac_dp(
                n_total_states=n_states,
                feasible_states_per_step=snapped_feasible,
                glazing_thermal_kw_matrix=glazing_thermal_matrix,
                lighting_el_kw_matrix=lighting_matrix,
                glare_cost_eur_per_h_matrix=glare_cost_matrix,
                outdoor_temp_c=outdoor_temp_c,
                internal_heat_gain_kw=internal_heat_gain_kw,
                base_electric_load_kw=base_electric_load_kw,
                bipv_ac_kw=total_bipv_ac_kw,
                import_price=import_price,
                export_price=export_price,
                allow_bipv_curtailment=allow_bipv_curtailment,
                dt_hours=dt_hours,
                c_thermal_kwh_per_k=c_thermal,
                ua_total_kw_per_k=ua_total,
                t_init_c=t_init_c,
                t_min_c=t_min_c,
                t_max_c=t_max_c,
                q_cool_max_kw=q_cool_max_kw,
                q_heat_max_kw=q_heat_max_kw,
                cop_cool=cop_cool,
                cop_heat=cop_heat,
                terminal_mode=terminal_mode,
            )
        except ValueError:
            # If snapped discrete tinting is infeasible at a tight thermal bound,
            # fall back to the continuous feasible optimal schedule.
            pass

    # 5. Simulate static clear-glazing + no-BIPV baseline with exact backward envelope
    clear_thermal_kw = [glazing_thermal_matrix[t][0] for t in range(n_steps)]
    base_res = _simulate_static_clear_baseline(
        clear_glazing_thermal_kw=clear_thermal_kw,
        gammas=dp_res["gammas"],
        decoupled=dp_res["decoupled"],
        betas=dp_res["betas"],
        drifts=dp_res["drifts"],
        t_init_c=t_init_c,
        t_min_c=t_min_c,
        t_max_c=t_max_c,
        q_cool_max_kw=q_cool_max_kw,
        q_heat_max_kw=q_heat_max_kw,
        baseline_heat_setpoint_c=baseline_heat_sp,
        baseline_cool_setpoint_c=baseline_cool_sp,
        terminal_mode=terminal_mode,
    )

    # 6. Exact per-step dispatch accounting & baseline-delta KPI aggregation (math.fsum)
    opt_weights: Sequence[tuple[float, ...]] = dp_res["state_weights"]
    opt_t_in: Sequence[float] = dp_res["indoor_temp_c"]
    opt_qh: Sequence[float] = dp_res["q_heat_kw"]
    opt_qc: Sequence[float] = dp_res["q_cool_kw"]

    base_t_in: Sequence[float] = base_res["indoor_temp_c"]
    base_qh: Sequence[float] = base_res["q_heat_kw"]
    base_qc: Sequence[float] = base_res["q_cool_kw"]

    # Accumulator lists for zero-drift math.fsum
    bipv_gen_kwh_t: list[float] = [0.0] * n_steps
    bipv_sc_kwh_t: list[float] = [0.0] * n_steps
    bipv_exp_kwh_t: list[float] = [0.0] * n_steps
    bipv_curt_kwh_t: list[float] = [0.0] * n_steps

    opt_cool_el_kwh_t: list[float] = [0.0] * n_steps
    opt_heat_el_kwh_t: list[float] = [0.0] * n_steps
    opt_light_el_kwh_t: list[float] = [0.0] * n_steps
    opt_cool_th_kwh_t: list[float] = [0.0] * n_steps
    opt_heat_th_kwh_t: list[float] = [0.0] * n_steps
    opt_shg_kwh_t: list[float] = [0.0] * n_steps
    opt_load_kwh_t: list[float] = [0.0] * n_steps
    opt_imp_kwh_t: list[float] = [0.0] * n_steps
    opt_exp_kwh_t: list[float] = [0.0] * n_steps
    opt_elec_cost_t: list[float] = [0.0] * n_steps
    opt_glare_cost_t: list[float] = [0.0] * n_steps
    opt_co2_t: list[float] = [0.0] * n_steps
    opt_glare_h_t: list[float] = [0.0] * n_steps
    opt_occ_lux_h_t: list[float] = [0.0] * n_steps

    base_cool_el_kwh_t: list[float] = [0.0] * n_steps
    base_heat_el_kwh_t: list[float] = [0.0] * n_steps
    base_light_el_kwh_t: list[float] = [0.0] * n_steps
    base_cool_th_kwh_t: list[float] = [0.0] * n_steps
    base_heat_th_kwh_t: list[float] = [0.0] * n_steps
    base_shg_kwh_t: list[float] = [0.0] * n_steps
    base_load_kwh_t: list[float] = [0.0] * n_steps
    base_elec_cost_t: list[float] = [0.0] * n_steps
    base_glare_cost_t: list[float] = [0.0] * n_steps
    base_co2_t: list[float] = [0.0] * n_steps
    base_glare_h_t: list[float] = [0.0] * n_steps
    base_occ_lux_h_t: list[float] = [0.0] * n_steps

    base_el_kwh_t: list[float] = [0.0] * n_steps
    occ_hours_t: list[float] = [0.0] * n_steps
    state_hours_terms: list[list[float]] = [[0.0] * n_steps for _ in range(n_states)]

    # Optional timeseries arrays
    ts_opt_shgc: list[float] = [0.0] * n_steps
    ts_opt_t_vis: list[float] = [0.0] * n_steps
    ts_opt_dom_state: list[str] = [""] * n_steps
    ts_opt_lux: list[float] = [0.0] * n_steps
    ts_opt_dgp: list[float] = [0.0] * n_steps
    ts_opt_light_kw: list[float] = [0.0] * n_steps
    ts_opt_shg_kw: list[float] = [0.0] * n_steps
    ts_opt_imp_kw: list[float] = [0.0] * n_steps
    ts_opt_exp_kw: list[float] = [0.0] * n_steps
    ts_opt_curt_kw: list[float] = [0.0] * n_steps
    ts_opt_sc_kw: list[float] = [0.0] * n_steps

    opt_max_comfort_viol = 0.0

    for t in range(n_steps):
        dt_t = dt_hours[t]
        wt = opt_weights[t]
        occ = occupancy[t]
        bipv_t = total_bipv_ac_kw[t]
        p_imp_t = import_price[t]
        p_exp_t = export_price[t]
        ci_t = grid_carbon[t]
        base_el_t = base_electric_load_kw[t]

        # Optimized glazing effective optical/daylight quantities
        shgc_eff = math.fsum(wt[k] * ec_states[k].shgc for k in range(n_states))
        t_vis_eff = math.fsum(wt[k] * ec_states[k].t_vis for k in range(n_states))
        opt_lux = math.fsum(wt[k] * illum_matrix[t][k] for k in range(n_states))
        opt_dgp = math.fsum(wt[k] * dgp_matrix[t][k] for k in range(n_states))
        opt_lt_kw = math.fsum(wt[k] * lighting_matrix[t][k] for k in range(n_states))
        opt_shg_kw = math.fsum(wt[k] * shg_matrix[t][k] for k in range(n_states))
        opt_gc_h = math.fsum(wt[k] * glare_cost_matrix[t][k] for k in range(n_states))

        dom_idx = max(range(n_states), key=lambda k: wt[k])
        for k in range(n_states):
            state_hours_terms[k][t] = wt[k] * dt_t

        opt_cool_el_kw = opt_qc[t] / cop_cool[t]
        opt_heat_el_kw = opt_qh[t] / cop_heat[t]
        opt_total_el_kw = base_el_t + opt_lt_kw + opt_cool_el_kw + opt_heat_el_kw

        elec_h, imp_kw, exp_kw, sc_kw, bipv_exp_kw, curt_kw = (
            _electric_grid_cost_piecewise(
                opt_total_el_kw, bipv_t, p_imp_t, p_exp_t, allow_bipv_curtailment
            )
        )

        # Comfort violation check (optimized)
        viol_opt = max(0.0, t_min_c[t] - opt_t_in[t], opt_t_in[t] - t_max_c[t])
        if viol_opt > opt_max_comfort_viol:
            opt_max_comfort_viol = viol_opt

        bipv_gen_kwh_t[t] = bipv_t * dt_t
        bipv_sc_kwh_t[t] = sc_kw * dt_t
        bipv_exp_kwh_t[t] = bipv_exp_kw * dt_t
        bipv_curt_kwh_t[t] = curt_kw * dt_t

        opt_cool_el_kwh_t[t] = opt_cool_el_kw * dt_t
        opt_heat_el_kwh_t[t] = opt_heat_el_kw * dt_t
        opt_light_el_kwh_t[t] = opt_lt_kw * dt_t
        opt_cool_th_kwh_t[t] = opt_qc[t] * dt_t
        opt_heat_th_kwh_t[t] = opt_qh[t] * dt_t
        opt_shg_kwh_t[t] = opt_shg_kw * dt_t
        opt_load_kwh_t[t] = opt_total_el_kw * dt_t
        opt_imp_kwh_t[t] = imp_kw * dt_t
        opt_exp_kwh_t[t] = exp_kw * dt_t
        opt_elec_cost_t[t] = elec_h * dt_t
        opt_glare_cost_t[t] = opt_gc_h * dt_t
        opt_co2_t[t] = ci_t * (imp_kw - export_carbon_credit * exp_kw) * dt_t

        if occ > 0.0:
            occ_hours_t[t] = dt_t
            opt_occ_lux_h_t[t] = opt_lux * dt_t
            if opt_lux > glare_lux + 1e-9:
                opt_glare_h_t[t] = dt_t

        # Baseline (static clear state 0, zero BIPV)
        base_lux = illum_matrix[t][0]
        base_lt_kw = lighting_matrix[t][0]
        base_shg_kw = shg_matrix[t][0]
        base_gc_h = glare_cost_matrix[t][0]
        base_cool_el_kw = base_qc[t] / cop_cool[t]
        base_heat_el_kw = base_qh[t] / cop_heat[t]
        base_total_el_kw = base_el_t + base_lt_kw + base_cool_el_kw + base_heat_el_kw

        base_cool_el_kwh_t[t] = base_cool_el_kw * dt_t
        base_heat_el_kwh_t[t] = base_heat_el_kw * dt_t
        base_light_el_kwh_t[t] = base_lt_kw * dt_t
        base_cool_th_kwh_t[t] = base_qc[t] * dt_t
        base_heat_th_kwh_t[t] = base_qh[t] * dt_t
        base_shg_kwh_t[t] = base_shg_kw * dt_t
        base_load_kwh_t[t] = base_total_el_kw * dt_t
        base_elec_cost_t[t] = p_imp_t * base_total_el_kw * dt_t
        base_glare_cost_t[t] = base_gc_h * dt_t
        base_co2_t[t] = ci_t * base_total_el_kw * dt_t
        base_el_kwh_t[t] = base_el_t * dt_t

        if occ > 0.0:
            base_occ_lux_h_t[t] = base_lux * dt_t
            if base_lux > glare_lux + 1e-9:
                base_glare_h_t[t] = dt_t

        ts_opt_shgc[t] = shgc_eff
        ts_opt_t_vis[t] = t_vis_eff
        ts_opt_dom_state[t] = ec_states[dom_idx].name
        ts_opt_lux[t] = opt_lux
        ts_opt_dgp[t] = opt_dgp
        ts_opt_light_kw[t] = opt_lt_kw
        ts_opt_shg_kw[t] = opt_shg_kw
        ts_opt_imp_kw[t] = imp_kw
        ts_opt_exp_kw[t] = exp_kw
        ts_opt_curt_kw[t] = curt_kw
        ts_opt_sc_kw[t] = sc_kw

    # Aggregate totals with math.fsum
    total_hours = math.fsum(dt_hours)
    occ_hours = math.fsum(occ_hours_t)
    annual_scale = _HOURS_PER_YEAR / total_hours

    bipv_gen_kwh = math.fsum(bipv_gen_kwh_t)
    bipv_sc_kwh = math.fsum(bipv_sc_kwh_t)
    bipv_exp_kwh = math.fsum(bipv_exp_kwh_t)
    bipv_curt_kwh = math.fsum(bipv_curt_kwh_t)
    bipv_bal_err = abs(bipv_gen_kwh - (bipv_sc_kwh + bipv_exp_kwh + bipv_curt_kwh))

    bipv_sc_ratio = bipv_sc_kwh / bipv_gen_kwh if bipv_gen_kwh > 1e-12 else 0.0
    opt_load_kwh = math.fsum(opt_load_kwh_t)
    bipv_ss_ratio = bipv_sc_kwh / opt_load_kwh if opt_load_kwh > 1e-12 else 0.0
    bipv_spec_yield = (
        bipv_gen_kwh / total_bipv_rated_kwp if total_bipv_rated_kwp > 1e-12 else 0.0
    )

    opt_cool_el_kwh = math.fsum(opt_cool_el_kwh_t)
    opt_heat_el_kwh = math.fsum(opt_heat_el_kwh_t)
    opt_light_el_kwh = math.fsum(opt_light_el_kwh_t)
    opt_imp_kwh = math.fsum(opt_imp_kwh_t)
    opt_exp_kwh = math.fsum(opt_exp_kwh_t)
    opt_elec_cost_eur = math.fsum(opt_elec_cost_t)
    opt_glare_cost_eur = math.fsum(opt_glare_cost_t)
    opt_total_cost_eur = opt_elec_cost_eur + opt_glare_cost_eur
    opt_co2_kg = math.fsum(opt_co2_t)
    opt_glare_hours = math.fsum(opt_glare_h_t)

    base_cool_el_kwh = math.fsum(base_cool_el_kwh_t)
    base_heat_el_kwh = math.fsum(base_heat_el_kwh_t)
    base_light_el_kwh = math.fsum(base_light_el_kwh_t)
    base_load_kwh = math.fsum(base_load_kwh_t)
    base_elec_cost_eur = math.fsum(base_elec_cost_t)
    base_glare_cost_eur = math.fsum(base_glare_cost_t)
    base_total_cost_eur = base_elec_cost_eur + base_glare_cost_eur
    base_co2_kg = math.fsum(base_co2_t)
    base_glare_hours = math.fsum(base_glare_h_t)

    elec_bill_savings_eur = base_elec_cost_eur - opt_elec_cost_eur
    total_cost_savings_eur = base_total_cost_eur - opt_total_cost_eur
    elec_bill_savings_pct = (
        100.0 * elec_bill_savings_eur / abs(base_elec_cost_eur)
        if abs(base_elec_cost_eur) > 1e-12
        else 0.0
    )
    co2_reduction_kg = base_co2_kg - opt_co2_kg
    co2_reduction_pct = (
        100.0 * co2_reduction_kg / base_co2_kg if base_co2_kg > 1e-12 else 0.0
    )
    glare_hours_eliminated = base_glare_hours - opt_glare_hours
    glare_reduction_pct = (
        100.0 * glare_hours_eliminated / base_glare_hours
        if base_glare_hours > 1e-12
        else 0.0
    )

    dp_obj_eur = float(dp_res["dp_bellman_value_eur"])
    parity_err_eur = abs(dp_obj_eur - opt_total_cost_eur)

    glazing_state_hours = {
        ec_states[k].name: math.fsum(state_hours_terms[k]) for k in range(n_states)
    }

    result: dict[str, Any] = {
        "n_steps": n_steps,
        "total_hours": total_hours,
        "occupied_hours": occ_hours,
        "glazing_control_mode": glazing_control_mode,
        "terminal_mode": terminal_mode,
        "bipv": {
            "total_rated_kwp": total_bipv_rated_kwp,
            "generation_kwh": bipv_gen_kwh,
            "annualized_generation_kwh": bipv_gen_kwh * annual_scale,
            "specific_yield_kwh_per_kwp": bipv_spec_yield,
            "self_consumed_kwh": bipv_sc_kwh,
            "exported_kwh": bipv_exp_kwh,
            "curtailed_kwh": bipv_curt_kwh,
            "self_consumption_ratio": bipv_sc_ratio,
            "self_sufficiency_ratio": bipv_ss_ratio,
            "energy_balance_error_kwh": bipv_bal_err,
            "primary_max_cell_temp_c": primary_bipv["max_cell_temp_c"],
            "primary_mean_cell_temp_c": primary_bipv["mean_cell_temp_c"],
            "primary_poa_kwh_m2": primary_perez["total_poa_kwh_m2"],
            "primary_effective_poa_kwh_m2": primary_perez["total_effective_poa_kwh_m2"],
            "additional_facades": extra_facade_summaries,
        },
        "baseline": {
            "thermal_feasible": bool(base_res["feasible"]),
            "max_comfort_violation_c": float(base_res["max_comfort_violation_c"]),
            "cooling_electric_kwh": base_cool_el_kwh,
            "heating_electric_kwh": base_heat_el_kwh,
            "lighting_electric_kwh": base_light_el_kwh,
            "base_electric_kwh": math.fsum(base_el_kwh_t),
            "total_electric_load_kwh": base_load_kwh,
            "grid_import_kwh": base_load_kwh,
            "cooling_thermal_kwh": math.fsum(base_cool_th_kwh_t),
            "heating_thermal_kwh": math.fsum(base_heat_th_kwh_t),
            "solar_heat_gain_kwh": math.fsum(base_shg_kwh_t),
            "glare_hours": base_glare_hours,
            "mean_occupied_illuminance_lux": (
                math.fsum(base_occ_lux_h_t) / occ_hours if occ_hours > 0.0 else 0.0
            ),
            "electricity_cost_eur": base_elec_cost_eur,
            "glare_penalty_eur": base_glare_cost_eur,
            "total_cost_eur": base_total_cost_eur,
            "co2_emissions_kg": base_co2_kg,
        },
        "optimized": {
            "max_comfort_violation_c": opt_max_comfort_viol,
            "cooling_electric_kwh": opt_cool_el_kwh,
            "heating_electric_kwh": opt_heat_el_kwh,
            "lighting_electric_kwh": opt_light_el_kwh,
            "base_electric_kwh": math.fsum(base_el_kwh_t),
            "total_electric_load_kwh": opt_load_kwh,
            "grid_import_kwh": opt_imp_kwh,
            "grid_export_kwh": opt_exp_kwh,
            "cooling_thermal_kwh": math.fsum(opt_cool_th_kwh_t),
            "heating_thermal_kwh": math.fsum(opt_heat_th_kwh_t),
            "solar_heat_gain_kwh": math.fsum(opt_shg_kwh_t),
            "glare_hours": opt_glare_hours,
            "mean_occupied_illuminance_lux": (
                math.fsum(opt_occ_lux_h_t) / occ_hours if occ_hours > 0.0 else 0.0
            ),
            "glazing_state_hours": glazing_state_hours,
            "electricity_cost_eur": opt_elec_cost_eur,
            "glare_penalty_eur": opt_glare_cost_eur,
            "total_cost_eur": opt_total_cost_eur,
            "co2_emissions_kg": opt_co2_kg,
        },
        "kpis": {
            "bipv_generation_kwh": bipv_gen_kwh,
            "cooling_electric_savings_kwh": base_cool_el_kwh - opt_cool_el_kwh,
            "heating_electric_savings_kwh": base_heat_el_kwh - opt_heat_el_kwh,
            "lighting_electric_savings_kwh": base_light_el_kwh - opt_light_el_kwh,
            "grid_import_reduction_kwh": base_load_kwh - opt_imp_kwh,
            "glare_hours_eliminated": glare_hours_eliminated,
            "glare_reduction_pct": glare_reduction_pct,
            "net_electricity_bill_savings_eur": elec_bill_savings_eur,
            "net_electricity_bill_savings_pct": elec_bill_savings_pct,
            "net_total_cost_savings_eur": total_cost_savings_eur,
            "self_consumption_ratio": bipv_sc_ratio,
            "self_sufficiency_ratio": bipv_ss_ratio,
            "co2_reduction_kg": co2_reduction_kg,
            "co2_reduction_pct": co2_reduction_pct,
        },
        "diagnostics": {
            "dp_objective_eur": dp_obj_eur,
            "hull_cost_sum_eur": float(dp_res["hull_cost_sum_eur"]),
            "dispatch_economics_parity_error_eur": parity_err_eur,
            "max_thermal_balance_error_c": float(dp_res["max_thermal_balance_error_c"]),
            "bipv_energy_balance_error_kwh": bipv_bal_err,
            "solver_renormalizations": int(dp_res["solver_renormalizations"]),
            "decoupled_steps": int(dp_res["decoupled_steps"]),
        },
    }

    if include_timeseries:
        result["timeseries"] = {
            "poa_total_w_m2": primary_perez["poa_total_w_m2"],
            "poa_effective_w_m2": primary_perez["poa_effective_w_m2"],
            "bipv_ac_kw": total_bipv_ac_kw,
            "bipv_cell_temp_c": primary_bipv["cell_temp_c"],
            "baseline_indoor_temp_c": list(base_t_in),
            "baseline_q_cool_kw": list(base_qc),
            "baseline_q_heat_kw": list(base_qh),
            "optimized_indoor_temp_c": list(opt_t_in),
            "optimized_q_cool_kw": list(opt_qc),
            "optimized_q_heat_kw": list(opt_qh),
            "optimized_shgc": ts_opt_shgc,
            "optimized_t_vis": ts_opt_t_vis,
            "optimized_dominant_state": ts_opt_dom_state,
            "optimized_state_weights": [list(w) for w in opt_weights],
            "optimized_illuminance_lux": ts_opt_lux,
            "optimized_dgp_proxy": ts_opt_dgp,
            "optimized_lighting_kw": ts_opt_light_kw,
            "optimized_solar_heat_gain_kw": ts_opt_shg_kw,
            "optimized_grid_import_kw": ts_opt_imp_kw,
            "optimized_grid_export_kw": ts_opt_exp_kw,
            "optimized_bipv_self_consumed_kw": ts_opt_sc_kw,
            "optimized_bipv_curtailed_kw": ts_opt_curt_kw,
            "shadow_price_eur_per_k": list(dp_res["shadow_price_eur_per_k"]),
        }

    return result
