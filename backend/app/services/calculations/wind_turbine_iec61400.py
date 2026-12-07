"""Pure IEC 61400-12-1 wind turbine power curve, air-density normalization, and Jensen wake engine.

Implements standard-grounded, deterministic wind energy calculations using
Python's standard library only:
1. Vertical wind shear extrapolation (logarithmic profile and Hellmann power law).
2. IEC 61400-12-1 dry-air density calculation (ideal gas law + ISA barometric
   altitude pressure) and pitch-/stall-regulated normalization.
3. Jensen / Katic-Park wake velocity deficit model with exact circle-circle
   rotor overlap and quadratic root-sum-square (RSS) wake superposition.
4. Multi-step wind farm yield simulation with piecewise-linear power curve,
   cut-in/cut-out clamping, Betz physical ceiling validation (Cp <= 16/27),
   grid curtailment, and exact energy conservation reconciliation via
   ``math.fsum`` and scaled ``math.isclose``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

STANDARD_AIR_DENSITY_KG_M3: float = 1.225
DRY_AIR_GAS_CONSTANT_J_KG_K: float = 287.058
STANDARD_PRESSURE_PA: float = 101_325.0
STANDARD_TEMPERATURE_K: float = 288.15
KELVIN_OFFSET: float = 273.15
ISA_LAPSE_RATE_K_M: float = 0.0065
STANDARD_GRAVITY_M_S2: float = 9.80665
ISA_BAROMETRIC_EXPONENT: float = STANDARD_GRAVITY_M_S2 / (
    DRY_AIR_GAS_CONSTANT_J_KG_K * ISA_LAPSE_RATE_K_M
)
MIN_ISA_ALTITUDE_M: float = -500.0
MAX_ISA_ALTITUDE_M: float = 11_000.0

BETZ_LIMIT: float = 16.0 / 27.0
DEFAULT_WAKE_DECAY_ONSHORE: float = 0.075
DEFAULT_WAKE_DECAY_OFFSHORE: float = 0.04
DEFAULT_ROUGHNESS_LENGTH_M: float = 0.03
DEFAULT_SHEAR_EXPONENT: float = 1.0 / 7.0

_VALID_SHEAR_METHODS: frozenset[str] = frozenset({"log_law", "power_law"})
_VALID_REGULATION_TYPES: frozenset[str] = frozenset(
    {"pitch_regulated", "stall_regulated"}
)
_VALID_TERRAINS: frozenset[str] = frozenset({"onshore", "offshore"})


def _require_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a dict")
    return value


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite real number")
    return result


def _require_positive_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be > 0")
    return result


def _require_non_negative_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0")
    return result


def _require_unit_interval_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result < 0.0 or result > 1.0:
        raise ValueError(f"{name} must be in [0, 1]")
    return result


def _require_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive integer")
    if value <= 0:
        raise ValueError(f"{name} must be > 0")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    allow_empty: bool = False,
    non_negative: bool = False,
    positive: bool = False,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of numbers")
    if not allow_empty and len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    parsed: list[float] = []
    for idx, item in enumerate(value):
        item_name = f"{name}[{idx}]"
        if positive:
            parsed.append(_require_positive_float(item, item_name))
        elif non_negative:
            parsed.append(_require_non_negative_float(item, item_name))
        else:
            parsed.append(_require_finite_float(item, item_name))
    return parsed


def _scaled_isclose(
    lhs: float,
    rhs: float,
    *,
    scale: float,
    rel_tol: float = 1e-9,
    abs_tol: float = 1e-9,
) -> bool:
    effective_scale = max(1.0, abs(scale), abs(lhs), abs(rhs))
    return math.isclose(lhs, rhs, rel_tol=rel_tol, abs_tol=abs_tol * effective_scale)


def _isa_pressure_from_altitude(altitude_m: float) -> float:
    if altitude_m < MIN_ISA_ALTITUDE_M or altitude_m > MAX_ISA_ALTITUDE_M:
        raise ValueError(
            f"altitude_m must be in [{MIN_ISA_ALTITUDE_M}, {MAX_ISA_ALTITUDE_M}]"
        )
    base = 1.0 - (ISA_LAPSE_RATE_K_M * altitude_m) / STANDARD_TEMPERATURE_K
    return STANDARD_PRESSURE_PA * math.pow(base, ISA_BAROMETRIC_EXPONENT)


def _circular_segment_area(radius: float, half_angle: float) -> float:
    """Area of a circular segment with radius ``r`` and central angle ``2 * alpha``.

    Uses a 4-term Maclaurin expansion of ``alpha - 0.5 * sin(2 * alpha)`` for
    small ``alpha`` to avoid catastrophic cancellation near grazing contact.
    """
    if half_angle < 0.05:
        a2 = half_angle * half_angle
        return (
            radius
            * radius
            * (half_angle * a2)
            * (
                (2.0 / 3.0)
                - a2 * ((2.0 / 15.0) - a2 * ((4.0 / 315.0) - a2 * (2.0 / 2835.0)))
            )
        )
    return radius * radius * (half_angle - 0.5 * math.sin(2.0 * half_angle))


def _circle_overlap_area(r1: float, r2: float, distance: float) -> float:
    """Exact intersection area of two circles with radii r1, r2 at center distance d."""
    d = abs(distance)
    if d >= r1 + r2:
        return 0.0
    if d <= abs(r1 - r2):
        r_min = min(r1, r2)
        return math.pi * r_min * r_min

    # Kahan's numerically stable Heron formula:
    # four_tri = 4 * Area(triangle(d, r1, r2)) = 2 * d * r1 * sin(alpha_1)
    #          = 2 * d * r2 * sin(alpha_2)
    a, b, c = sorted((d, r1, r2), reverse=True)
    radicand = (a + (b + c)) * (c - (a - b)) * (c + (a - b)) * (a + (b - c))
    four_tri = math.sqrt(max(0.0, radicand))

    alpha_1 = math.atan2(four_tri, (d - r2) * (d + r2) + r1 * r1)
    alpha_2 = math.atan2(four_tri, (d - r1) * (d + r1) + r2 * r2)
    return _circular_segment_area(r1, alpha_1) + _circular_segment_area(r2, alpha_2)


def _parse_power_curve(raw_curve: Any) -> list[tuple[float, float]]:
    if isinstance(raw_curve, (str, bytes, bytearray)) or not isinstance(
        raw_curve, Sequence
    ):
        raise ValueError("power_curve must be a sequence of (wind_speed_m_s, power_kw)")
    if len(raw_curve) < 2:
        raise ValueError("power_curve must contain at least 2 points")

    points: list[tuple[float, float]] = []
    prev_speed: float | None = None
    for idx, entry in enumerate(raw_curve):
        if isinstance(entry, dict):
            if "wind_speed_m_s" not in entry or "power_kw" not in entry:
                raise ValueError(
                    f"power_curve[{idx}] dict must contain 'wind_speed_m_s' and 'power_kw'"
                )
            speed = _require_non_negative_float(
                entry["wind_speed_m_s"], f"power_curve[{idx}].wind_speed_m_s"
            )
            power = _require_non_negative_float(
                entry["power_kw"], f"power_curve[{idx}].power_kw"
            )
        elif (
            not isinstance(entry, (str, bytes, bytearray))
            and isinstance(entry, Sequence)
            and len(entry) == 2
        ):
            speed = _require_non_negative_float(entry[0], f"power_curve[{idx}][0]")
            power = _require_non_negative_float(entry[1], f"power_curve[{idx}][1]")
        else:
            raise ValueError(
                f"power_curve[{idx}] must be a (wind_speed_m_s, power_kw) pair or dict"
            )

        if speed == 0.0 and power > 0.0:
            raise ValueError("power_curve cannot have positive power at 0 m/s")
        if prev_speed is not None and speed <= prev_speed:
            raise ValueError("power_curve wind speeds must be strictly increasing")
        prev_speed = speed
        points.append((speed, power))

    return points


def _evaluate_power_curve(
    speed_m_s: float,
    curve: list[tuple[float, float]],
    *,
    cut_in_speed_m_s: float | None,
    cut_out_speed_m_s: float | None,
) -> float:
    if cut_in_speed_m_s is not None and speed_m_s < cut_in_speed_m_s:
        return 0.0
    if cut_out_speed_m_s is not None and speed_m_s > cut_out_speed_m_s:
        return 0.0

    min_speed, min_power = curve[0]
    max_speed, max_power = curve[-1]

    if speed_m_s < min_speed:
        return 0.0
    if speed_m_s == min_speed:
        return min_power
    if speed_m_s > max_speed:
        if cut_out_speed_m_s is not None and speed_m_s <= cut_out_speed_m_s:
            return max_power
        return 0.0
    if speed_m_s == max_speed:
        return max_power

    # Binary search for bracket curve[lo][0] <= speed_m_s <= curve[lo + 1][0]
    lo = 0
    hi = len(curve) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if curve[mid][0] <= speed_m_s:
            lo = mid
        else:
            hi = mid

    v0, p0 = curve[lo]
    v1, p1 = curve[lo + 1]
    frac = (speed_m_s - v0) / (v1 - v0)
    return p0 + frac * (p1 - p0)


def extrapolate_hub_wind_speed(payload: dict[str, Any]) -> dict[str, Any]:
    """Extrapolate wind speed(s) from reference height to turbine hub height.

    Supports:
    - ``"log_law"``: ``v2 = v1 * ln(z2 / z0) / ln(z1 / z0)`` with ``z1 > z0 > 0``
      and ``z2 > z0``.
    - ``"power_law"``: ``v2 = v1 * (z2 / z1) ** alpha`` with ``z1 > 0``,
      ``z2 > 0``, and ``alpha >= 0``.

    Accepts either scalar ``wind_speed_m_s`` or sequence ``wind_speeds_m_s``.
    """
    data = _require_dict(payload, "payload")

    if "method" in data:
        raw_method = data["method"]
        if not isinstance(raw_method, str) or raw_method not in _VALID_SHEAR_METHODS:
            raise ValueError("method must be 'log_law' or 'power_law'")
        method = raw_method
    elif "roughness_length_m" in data and "shear_exponent" not in data:
        method = "log_law"
    else:
        method = "power_law"

    has_scalar = "wind_speed_m_s" in data
    has_series = "wind_speeds_m_s" in data
    if has_scalar == has_series:
        raise ValueError("Provide exactly one of 'wind_speed_m_s' or 'wind_speeds_m_s'")

    if "reference_height_m" not in data or "hub_height_m" not in data:
        raise ValueError("'reference_height_m' and 'hub_height_m' are required")

    z1 = _require_positive_float(data["reference_height_m"], "reference_height_m")
    z2 = _require_positive_float(data["hub_height_m"], "hub_height_m")

    result: dict[str, Any] = {
        "method": method,
        "reference_height_m": z1,
        "hub_height_m": z2,
    }

    if method == "log_law":
        z0 = _require_positive_float(
            data.get("roughness_length_m", DEFAULT_ROUGHNESS_LENGTH_M),
            "roughness_length_m",
        )
        if z1 <= z0:
            raise ValueError("reference_height_m must be > roughness_length_m")
        if z2 <= z0:
            raise ValueError("hub_height_m must be > roughness_length_m")
        scale_factor = 1.0 if z2 == z1 else math.log(z2 / z0) / math.log(z1 / z0)
        result["roughness_length_m"] = z0
    else:
        alpha = _require_non_negative_float(
            data.get("shear_exponent", DEFAULT_SHEAR_EXPONENT),
            "shear_exponent",
        )
        scale_factor = 1.0 if z2 == z1 else (z2 / z1) ** alpha
        result["shear_exponent"] = alpha

    result["scale_factor"] = scale_factor

    if has_scalar:
        v1 = _require_non_negative_float(data["wind_speed_m_s"], "wind_speed_m_s")
        result["reference_wind_speed_m_s"] = v1
        result["hub_wind_speed_m_s"] = v1 * scale_factor
    else:
        speeds = _require_float_sequence(
            data["wind_speeds_m_s"], "wind_speeds_m_s", non_negative=True
        )
        result["hub_wind_speeds_m_s"] = [v * scale_factor for v in speeds]
        result["step_count"] = len(speeds)

    return result


def normalize_wind_air_density(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute dry-air density and apply IEC 61400-12-1 air-density normalization.

    Computes ``rho = P_Pa / (R_d * T_K)`` with ``R_d = 287.058 J/(kg*K)`` and
    reference sea-level density ``rho_0 = 1.225 kg/m^3``. Pressure defaults to
    ``101325 Pa`` or is derived from ``altitude_m`` via the ISA barometric
    formula.

    Supports:
    - ``"pitch_regulated"``: ``v_n = v * (rho / rho_0) ** (1/3)``
    - ``"stall_regulated"``: ``P_corr = P * (rho / rho_0)``
    """
    data = _require_dict(payload, "payload")

    raw_reg = data.get("regulation_type", "pitch_regulated")
    if not isinstance(raw_reg, str) or raw_reg not in _VALID_REGULATION_TYPES:
        raise ValueError(
            "regulation_type must be 'pitch_regulated' or 'stall_regulated'"
        )
    regulation_type = raw_reg

    rho_0 = _require_positive_float(
        data.get("reference_density_kg_m3", STANDARD_AIR_DENSITY_KG_M3),
        "reference_density_kg_m3",
    )

    state_keys = {"temperature_c", "temperature_k", "pressure_pa", "altitude_m"}
    if "air_density_kg_m3" in data:
        if any(k in data for k in state_keys):
            raise ValueError(
                "Provide either 'air_density_kg_m3' or thermodynamic state fields, not both"
            )
        rho = _require_positive_float(data["air_density_kg_m3"], "air_density_kg_m3")
        pressure_pa: float | None = None
        temperature_k: float | None = None
    else:
        if "temperature_c" in data and "temperature_k" in data:
            raise ValueError(
                "Provide at most one of 'temperature_c' or 'temperature_k'"
            )
        if "temperature_k" in data:
            temperature_k = _require_positive_float(
                data["temperature_k"], "temperature_k"
            )
        else:
            temperature_c = _require_finite_float(
                data.get("temperature_c", 15.0), "temperature_c"
            )
            temperature_k = temperature_c + KELVIN_OFFSET
            if temperature_k <= 0.0:
                raise ValueError("temperature must be above absolute zero (-273.15 C)")

        if "pressure_pa" in data and "altitude_m" in data:
            raise ValueError("Provide at most one of 'pressure_pa' or 'altitude_m'")
        if "pressure_pa" in data:
            pressure_pa = _require_positive_float(data["pressure_pa"], "pressure_pa")
        elif "altitude_m" in data:
            altitude_m = _require_finite_float(data["altitude_m"], "altitude_m")
            pressure_pa = _isa_pressure_from_altitude(altitude_m)
        else:
            pressure_pa = STANDARD_PRESSURE_PA

        rho = pressure_pa / (DRY_AIR_GAS_CONSTANT_J_KG_K * temperature_k)

    density_ratio = rho / rho_0
    wind_speed_factor = (
        density_ratio ** (1.0 / 3.0) if regulation_type == "pitch_regulated" else 1.0
    )
    power_factor = density_ratio if regulation_type == "stall_regulated" else 1.0

    result: dict[str, Any] = {
        "regulation_type": regulation_type,
        "air_density_kg_m3": rho,
        "reference_density_kg_m3": rho_0,
        "density_ratio": density_ratio,
        "wind_speed_factor": wind_speed_factor,
        "power_factor": power_factor,
        "pressure_pa": pressure_pa,
        "temperature_k": temperature_k,
    }

    if "wind_speed_m_s" in data and "wind_speeds_m_s" in data:
        raise ValueError("Provide at most one of 'wind_speed_m_s' or 'wind_speeds_m_s'")
    if "wind_speed_m_s" in data:
        speed = _require_non_negative_float(data["wind_speed_m_s"], "wind_speed_m_s")
        result["normalized_wind_speed_m_s"] = speed * wind_speed_factor
    elif "wind_speeds_m_s" in data:
        speeds = _require_float_sequence(
            data["wind_speeds_m_s"], "wind_speeds_m_s", non_negative=True
        )
        result["normalized_wind_speeds_m_s"] = [v * wind_speed_factor for v in speeds]

    if "power_kw" in data and "powers_kw" in data:
        raise ValueError("Provide at most one of 'power_kw' or 'powers_kw'")
    if "power_kw" in data:
        power = _require_non_negative_float(data["power_kw"], "power_kw")
        result["normalized_power_kw"] = power * power_factor
    elif "powers_kw" in data:
        powers = _require_float_sequence(
            data["powers_kw"], "powers_kw", non_negative=True
        )
        result["normalized_powers_kw"] = [p * power_factor for p in powers]

    return result


def compute_jensen_wake_velocity(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute effective downwind speed under the Jensen / Katic-Park wake model.

    For each upstream turbine ``i`` at downwind spacing ``x_i > 0`` and lateral
    offset ``y_i``:
        ``delta_i = (1 - sqrt(1 - Ct)) * (D_u / (D_u + 2 * k * x_i))^2 * (A_overlap / A_rotor)``

    Multiple wakes combine via quadratic RSS superposition:
        ``delta_tot = min(1.0, sqrt(fsum(delta_i^2)))``
        ``v_eff = v_0 * (1 - delta_tot)``
    """
    data = _require_dict(payload, "payload")

    for req in (
        "freestream_speed_m_s",
        "rotor_diameter_m",
        "thrust_coefficient_ct",
        "downwind_distances_m",
    ):
        if req not in data:
            raise ValueError(f"'{req}' is required")

    v0 = _require_non_negative_float(
        data["freestream_speed_m_s"], "freestream_speed_m_s"
    )
    rotor_d = _require_positive_float(data["rotor_diameter_m"], "rotor_diameter_m")
    ct_default = _require_unit_interval_float(
        data["thrust_coefficient_ct"], "thrust_coefficient_ct"
    )

    terrain = data.get("terrain", "onshore")
    if not isinstance(terrain, str) or terrain not in _VALID_TERRAINS:
        raise ValueError("terrain must be 'onshore' or 'offshore'")

    if "wake_decay_k" in data:
        wake_decay_k = _require_positive_float(data["wake_decay_k"], "wake_decay_k")
    else:
        wake_decay_k = (
            DEFAULT_WAKE_DECAY_ONSHORE
            if terrain == "onshore"
            else DEFAULT_WAKE_DECAY_OFFSHORE
        )

    raw_distances = data["downwind_distances_m"]
    if isinstance(raw_distances, (str, bytes, bytearray)) or not isinstance(
        raw_distances, Sequence
    ):
        raise ValueError("downwind_distances_m must be a sequence")

    downwind_radius = 0.5 * rotor_d
    rotor_area = math.pi * downwind_radius * downwind_radius

    deficits_sq: list[float] = []
    contributions: list[dict[str, float]] = []

    for idx, entry in enumerate(raw_distances):
        if isinstance(entry, dict):
            if "distance_m" not in entry:
                raise ValueError(
                    f"downwind_distances_m[{idx}] dict must contain 'distance_m'"
                )
            x_i = _require_positive_float(
                entry["distance_m"], f"downwind_distances_m[{idx}].distance_m"
            )
            y_i = _require_finite_float(
                entry.get("lateral_offset_m", 0.0),
                f"downwind_distances_m[{idx}].lateral_offset_m",
            )
            d_u = _require_positive_float(
                entry.get("upstream_rotor_diameter_m", rotor_d),
                f"downwind_distances_m[{idx}].upstream_rotor_diameter_m",
            )
            ct_i = _require_unit_interval_float(
                entry.get("thrust_coefficient_ct", ct_default),
                f"downwind_distances_m[{idx}].thrust_coefficient_ct",
            )
        else:
            x_i = _require_positive_float(entry, f"downwind_distances_m[{idx}]")
            y_i = 0.0
            d_u = rotor_d
            ct_i = ct_default

        wake_diameter = d_u + 2.0 * wake_decay_k * x_i
        wake_radius = 0.5 * wake_diameter
        overlap_area = _circle_overlap_area(wake_radius, downwind_radius, y_i)
        overlap_fraction = max(0.0, min(1.0, overlap_area / rotor_area))

        expansion_ratio = d_u / wake_diameter
        delta_i = (
            (1.0 - math.sqrt(1.0 - ct_i))
            * (expansion_ratio * expansion_ratio)
            * overlap_fraction
        )
        deficits_sq.append(delta_i * delta_i)
        contributions.append(
            {
                "distance_m": x_i,
                "lateral_offset_m": y_i,
                "wake_diameter_m": wake_diameter,
                "overlap_fraction": overlap_fraction,
                "velocity_deficit": delta_i,
            }
        )

    combined_deficit = min(1.0, math.sqrt(math.fsum(deficits_sq)))
    velocity_ratio = 1.0 - combined_deficit
    effective_speed = v0 * velocity_ratio

    return {
        "freestream_speed_m_s": v0,
        "effective_speed_m_s": effective_speed,
        "combined_deficit": combined_deficit,
        "velocity_ratio": velocity_ratio,
        "wake_decay_k": wake_decay_k,
        "rotor_diameter_m": rotor_d,
        "thrust_coefficient_ct": ct_default,
        "wake_contributions": contributions,
    }


def _resolve_air_density_step_factors(
    air_cfg: dict[str, Any],
    step_count: int,
) -> tuple[list[float], list[float], float, str]:
    """Return per-step (wind_speed_factors, power_factors, mean_rho, regulation_type)."""
    has_temp_series = "temperatures_c" in air_cfg
    has_press_series = "pressures_pa" in air_cfg

    if not has_temp_series and not has_press_series:
        norm = normalize_wind_air_density(air_cfg)
        ws_factor = float(norm["wind_speed_factor"])
        p_factor = float(norm["power_factor"])
        rho = float(norm["air_density_kg_m3"])
        reg = str(norm["regulation_type"])
        return ([ws_factor] * step_count, [p_factor] * step_count, rho, reg)

    if "air_density_kg_m3" in air_cfg:
        raise ValueError(
            "air_density cannot combine 'air_density_kg_m3' with time-series fields"
        )
    if has_temp_series and ("temperature_c" in air_cfg or "temperature_k" in air_cfg):
        raise ValueError(
            "air_density cannot combine 'temperatures_c' with scalar temperature"
        )
    if has_press_series and ("pressure_pa" in air_cfg or "altitude_m" in air_cfg):
        raise ValueError(
            "air_density cannot combine 'pressures_pa' with scalar pressure or altitude"
        )
    if "pressure_pa" in air_cfg and "altitude_m" in air_cfg:
        raise ValueError("air_density cannot combine 'pressure_pa' and 'altitude_m'")

    raw_reg = air_cfg.get("regulation_type", "pitch_regulated")
    if not isinstance(raw_reg, str) or raw_reg not in _VALID_REGULATION_TYPES:
        raise ValueError(
            "air_density.regulation_type must be 'pitch_regulated' or 'stall_regulated'"
        )
    rho_0 = _require_positive_float(
        air_cfg.get("reference_density_kg_m3", STANDARD_AIR_DENSITY_KG_M3),
        "air_density.reference_density_kg_m3",
    )

    if has_temp_series:
        temps_c = _require_float_sequence(
            air_cfg["temperatures_c"], "air_density.temperatures_c"
        )
        if len(temps_c) != step_count:
            raise ValueError(
                "air_density.temperatures_c length must match wind_speeds_m_s"
            )
        temps_k: list[float] = []
        for idx, t_c in enumerate(temps_c):
            t_k = t_c + KELVIN_OFFSET
            if t_k <= 0.0:
                raise ValueError(
                    f"air_density.temperatures_c[{idx}] must be above absolute zero"
                )
            temps_k.append(t_k)
    else:
        if "temperature_c" in air_cfg and "temperature_k" in air_cfg:
            raise ValueError(
                "air_density cannot combine 'temperature_c' and 'temperature_k'"
            )
        if "temperature_k" in air_cfg:
            scalar_t_k = _require_positive_float(
                air_cfg["temperature_k"], "air_density.temperature_k"
            )
        else:
            scalar_temp_c = _require_finite_float(
                air_cfg.get("temperature_c", 15.0), "air_density.temperature_c"
            )
            scalar_t_k = scalar_temp_c + KELVIN_OFFSET
            if scalar_t_k <= 0.0:
                raise ValueError(
                    "air_density.temperature_c must be above absolute zero (-273.15 C)"
                )
        temps_k = [scalar_t_k] * step_count

    if has_press_series:
        pressures_pa = _require_float_sequence(
            air_cfg["pressures_pa"], "air_density.pressures_pa", positive=True
        )
        if len(pressures_pa) != step_count:
            raise ValueError(
                "air_density.pressures_pa length must match wind_speeds_m_s"
            )
    elif "altitude_m" in air_cfg:
        alt = _require_finite_float(air_cfg["altitude_m"], "air_density.altitude_m")
        pressures_pa = [_isa_pressure_from_altitude(alt)] * step_count
    else:
        scalar_p = _require_positive_float(
            air_cfg.get("pressure_pa", STANDARD_PRESSURE_PA), "air_density.pressure_pa"
        )
        pressures_pa = [scalar_p] * step_count

    ws_factors: list[float] = []
    p_factors: list[float] = []
    densities: list[float] = []
    for idx in range(step_count):
        rho_t = pressures_pa[idx] / (DRY_AIR_GAS_CONSTANT_J_KG_K * temps_k[idx])
        ratio = rho_t / rho_0
        densities.append(rho_t)
        if raw_reg == "pitch_regulated":
            ws_factors.append(ratio ** (1.0 / 3.0))
            p_factors.append(1.0)
        else:
            ws_factors.append(1.0)
            p_factors.append(ratio)

    mean_rho = math.fsum(densities) / step_count
    return (ws_factors, p_factors, mean_rho, raw_reg)


def simulate_wind_farm_yield(payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate wind farm energy yield across an arbitrary horizon (e.g. 8,760 or 35,040 steps).

    Pipeline:
        1. Optional vertical shear extrapolation (``shear``).
        2. Optional IEC 61400-12-1 air-density normalization (``air_density``).
        3. Optional wake loss (``jensen_wake`` velocity deficit OR ``wake_loss_factor``).
        4. Piecewise-linear power curve evaluation with cut-in/cut-out clamping
           and optional Betz physical ceiling validation (``rotor_diameter_m``).
        5. Optional grid export / curtailment limit (``curtailment_limit_kw`` or
           ``curtailment_limits_kw``).
        6. Exact energy reconciliation (``gross - wake - curtailed == net``) using
           ``math.fsum`` and scaled ``math.isclose``.
    """
    data = _require_dict(payload, "payload")

    if "wind_speeds_m_s" not in data:
        raise ValueError("'wind_speeds_m_s' is required")
    if "power_curve" not in data:
        raise ValueError("'power_curve' is required")

    raw_speeds = _require_float_sequence(
        data["wind_speeds_m_s"], "wind_speeds_m_s", non_negative=True
    )
    step_count = len(raw_speeds)
    timestep_hours = _require_positive_float(
        data.get("timestep_hours", 1.0), "timestep_hours"
    )
    turbine_count = _require_positive_int(data.get("turbine_count", 1), "turbine_count")
    include_timeseries = _require_bool(
        data.get("include_timeseries", False), "include_timeseries"
    )

    curve = _parse_power_curve(data["power_curve"])
    max_curve_power = max(p for _, p in curve)
    if "rated_power_kw" in data:
        rated_power_kw = _require_positive_float(
            data["rated_power_kw"], "rated_power_kw"
        )
    else:
        if max_curve_power <= 0.0:
            raise ValueError(
                "power_curve must contain at least one positive power value"
            )
        rated_power_kw = max_curve_power

    cut_in_speed_m_s = (
        _require_non_negative_float(data["cut_in_speed_m_s"], "cut_in_speed_m_s")
        if "cut_in_speed_m_s" in data and data["cut_in_speed_m_s"] is not None
        else None
    )
    cut_out_speed_m_s = (
        _require_positive_float(data["cut_out_speed_m_s"], "cut_out_speed_m_s")
        if "cut_out_speed_m_s" in data and data["cut_out_speed_m_s"] is not None
        else None
    )
    if (
        cut_in_speed_m_s is not None
        and cut_out_speed_m_s is not None
        and cut_out_speed_m_s <= cut_in_speed_m_s
    ):
        raise ValueError("cut_out_speed_m_s must be > cut_in_speed_m_s")

    # 1. Optional vertical shear extrapolation
    if "shear" in data and data["shear"] is not None:
        shear_cfg = _require_dict(data["shear"], "shear")
        shear_payload = dict(shear_cfg)
        shear_payload["wind_speeds_m_s"] = raw_speeds
        shear_result = extrapolate_hub_wind_speed(shear_payload)
        hub_speeds: list[float] = list(shear_result["hub_wind_speeds_m_s"])
    else:
        hub_speeds = list(raw_speeds)

    # 2. Optional IEC 61400-12-1 air-density normalization
    if "air_density" in data and data["air_density"] is not None:
        air_cfg = _require_dict(data["air_density"], "air_density")
        ws_factors, power_factors, mean_air_density, regulation_type = (
            _resolve_air_density_step_factors(air_cfg, step_count)
        )
        rho_0 = _require_positive_float(
            air_cfg.get("reference_density_kg_m3", STANDARD_AIR_DENSITY_KG_M3),
            "air_density.reference_density_kg_m3",
        )
    else:
        ws_factors = [1.0] * step_count
        power_factors = [1.0] * step_count
        mean_air_density = STANDARD_AIR_DENSITY_KG_M3
        regulation_type = "pitch_regulated"
        rho_0 = STANDARD_AIR_DENSITY_KG_M3

    # 3. Optional wake configuration + rotor diameter consistency
    top_rotor_d: float | None = (
        _require_positive_float(data["rotor_diameter_m"], "rotor_diameter_m")
        if "rotor_diameter_m" in data and data["rotor_diameter_m"] is not None
        else None
    )

    has_wake_factor = (
        "wake_loss_factor" in data and data["wake_loss_factor"] is not None
    )
    has_jensen_wake = "jensen_wake" in data and data["jensen_wake"] is not None
    if has_wake_factor and has_jensen_wake:
        raise ValueError("Provide at most one of 'wake_loss_factor' or 'jensen_wake'")

    wake_loss_factor: float = 0.0
    jensen_velocity_deficit: float = 0.0
    effective_rotor_d: float | None = top_rotor_d

    if has_wake_factor:
        wake_loss_factor = _require_unit_interval_float(
            data["wake_loss_factor"], "wake_loss_factor"
        )
    elif has_jensen_wake:
        jensen_cfg = _require_dict(data["jensen_wake"], "jensen_wake")
        jensen_payload = dict(jensen_cfg)
        if "rotor_diameter_m" in jensen_payload:
            jensen_d = _require_positive_float(
                jensen_payload["rotor_diameter_m"], "jensen_wake.rotor_diameter_m"
            )
            if top_rotor_d is not None and not math.isclose(
                top_rotor_d, jensen_d, rel_tol=1e-9, abs_tol=1e-9
            ):
                raise ValueError(
                    "rotor_diameter_m and jensen_wake.rotor_diameter_m must match"
                )
            effective_rotor_d = jensen_d
        elif top_rotor_d is not None:
            jensen_payload["rotor_diameter_m"] = top_rotor_d
        jensen_payload["freestream_speed_m_s"] = 1.0
        jensen_result = compute_jensen_wake_velocity(jensen_payload)
        jensen_velocity_deficit = float(jensen_result["combined_deficit"])

    # 4. Betz physical ceiling validation against power curve points
    betz_compliant: bool | None = None
    max_cp_observed: float | None = None
    rotor_swept_area_m2: float | None = None
    betz_violations: list[dict[str, float]] = []

    if effective_rotor_d is not None:
        radius = 0.5 * effective_rotor_d
        rotor_swept_area_m2 = math.pi * radius * radius
        observed_cps: list[float] = []
        for v_pt, p_kw_pt in curve:
            if v_pt > 0.0:
                wind_power_w = 0.5 * rho_0 * rotor_swept_area_m2 * (v_pt**3)
                cp = (p_kw_pt * 1000.0) / wind_power_w
                observed_cps.append(cp)
                if cp > BETZ_LIMIT + 1e-12:
                    betz_violations.append(
                        {
                            "wind_speed_m_s": v_pt,
                            "power_kw": p_kw_pt,
                            "cp": cp,
                        }
                    )
        max_cp_observed = max(observed_cps) if observed_cps else 0.0
        betz_compliant = len(betz_violations) == 0

    # 5. Optional curtailment limits
    has_scalar_curt = (
        "curtailment_limit_kw" in data and data["curtailment_limit_kw"] is not None
    )
    has_series_curt = (
        "curtailment_limits_kw" in data and data["curtailment_limits_kw"] is not None
    )
    if has_scalar_curt and has_series_curt:
        raise ValueError(
            "Provide at most one of 'curtailment_limit_kw' or 'curtailment_limits_kw'"
        )
    curtailment_limits: list[float] | None = None
    if has_scalar_curt:
        limit_val = _require_non_negative_float(
            data["curtailment_limit_kw"], "curtailment_limit_kw"
        )
        curtailment_limits = [limit_val] * step_count
    elif has_series_curt:
        curtailment_limits = _require_float_sequence(
            data["curtailment_limits_kw"],
            "curtailment_limits_kw",
            non_negative=True,
        )
        if len(curtailment_limits) != step_count:
            raise ValueError("curtailment_limits_kw length must match wind_speeds_m_s")

    # 6. Step-by-step yield, wake loss, curtailment, and conservation reconciliation
    gross_kwh_steps: list[float] = []
    wake_kwh_steps: list[float] = []
    curtailed_kwh_steps: list[float] = []
    net_kwh_steps: list[float] = []

    gross_power_series: list[float] = []
    net_power_series: list[float] = []
    curtailed_power_series: list[float] = []
    effective_wind_series: list[float] = []

    steps_reconciled = True
    max_net_power_kw = 0.0
    wake_vel_ratio = 1.0 - jensen_velocity_deficit
    wake_power_ratio = 1.0 - wake_loss_factor
    effective_cut_out = (
        cut_out_speed_m_s if cut_out_speed_m_s is not None else curve[-1][0]
    )

    for idx in range(step_count):
        v_norm = hub_speeds[idx] * ws_factors[idx]
        p_factor = power_factors[idx]

        gross_single_kw = (
            _evaluate_power_curve(
                v_norm,
                curve,
                cut_in_speed_m_s=cut_in_speed_m_s,
                cut_out_speed_m_s=cut_out_speed_m_s,
            )
            * p_factor
        )
        gross_kw = gross_single_kw * turbine_count

        if has_jensen_wake:
            if v_norm > effective_cut_out or gross_single_kw == 0.0:
                # Upstream turbines are feathered/idling (Ct ~= 0) and produce no wake;
                # never let wake deceleration pull a storm wind back below cut-out.
                v_eff = v_norm
                after_wake_kw = 0.0
            else:
                v_eff = v_norm * wake_vel_ratio
                after_wake_single_kw = (
                    _evaluate_power_curve(
                        v_eff,
                        curve,
                        cut_in_speed_m_s=cut_in_speed_m_s,
                        cut_out_speed_m_s=cut_out_speed_m_s,
                    )
                    * p_factor
                )
                after_wake_kw = after_wake_single_kw * turbine_count
        else:
            v_eff = v_norm
            after_wake_kw = gross_kw * wake_power_ratio

        wake_kw = gross_kw - after_wake_kw

        if curtailment_limits is not None:
            net_kw = min(after_wake_kw, curtailment_limits[idx])
            curtailed_kw = after_wake_kw - net_kw
        else:
            net_kw = after_wake_kw
            curtailed_kw = 0.0

        if net_kw > max_net_power_kw:
            max_net_power_kw = net_kw

        g_kwh = gross_kw * timestep_hours
        w_kwh = wake_kw * timestep_hours
        c_kwh = curtailed_kw * timestep_hours
        n_kwh = net_kw * timestep_hours

        step_lhs = math.fsum([g_kwh, -w_kwh, -c_kwh])
        step_scale = max(1.0, abs(g_kwh), abs(w_kwh), abs(c_kwh), abs(n_kwh))
        if not _scaled_isclose(step_lhs, n_kwh, scale=step_scale):
            steps_reconciled = False

        gross_kwh_steps.append(g_kwh)
        wake_kwh_steps.append(w_kwh)
        curtailed_kwh_steps.append(c_kwh)
        net_kwh_steps.append(n_kwh)

        if include_timeseries:
            gross_power_series.append(gross_kw)
            net_power_series.append(net_kw)
            curtailed_power_series.append(curtailed_kw)
            effective_wind_series.append(v_eff)

    gross_energy_kwh = math.fsum(gross_kwh_steps)
    wake_loss_kwh = math.fsum(wake_kwh_steps)
    curtailed_energy_kwh = math.fsum(curtailed_kwh_steps)
    net_energy_kwh = math.fsum(net_kwh_steps)

    total_lhs = math.fsum([gross_energy_kwh, -wake_loss_kwh, -curtailed_energy_kwh])
    total_scale = max(
        1.0,
        abs(gross_energy_kwh),
        abs(wake_loss_kwh),
        abs(curtailed_energy_kwh),
        abs(net_energy_kwh),
    )
    total_reconciled = _scaled_isclose(total_lhs, net_energy_kwh, scale=total_scale)
    reconciliation_error_kwh = total_lhs - net_energy_kwh
    all_reconciled = steps_reconciled and total_reconciled

    farm_rated_power_kw = rated_power_kw * turbine_count
    total_hours = step_count * timestep_hours
    capacity_factor_pct = (net_energy_kwh / (farm_rated_power_kw * total_hours)) * 100.0
    gross_capacity_factor_pct = (
        gross_energy_kwh / (farm_rated_power_kw * total_hours)
    ) * 100.0
    full_load_hours = net_energy_kwh / farm_rated_power_kw
    mean_wind_speed_m_s = math.fsum(hub_speeds) / step_count

    output: dict[str, Any] = {
        "step_count": step_count,
        "timestep_hours": timestep_hours,
        "total_hours": total_hours,
        "turbine_count": turbine_count,
        "rated_power_kw": rated_power_kw,
        "farm_rated_power_kw": farm_rated_power_kw,
        "mean_wind_speed_m_s": mean_wind_speed_m_s,
        "air_density_kg_m3": mean_air_density,
        "regulation_type": regulation_type,
        "jensen_velocity_deficit": jensen_velocity_deficit,
        "wake_loss_factor": wake_loss_factor,
        "gross_energy_kwh": gross_energy_kwh,
        "wake_loss_kwh": wake_loss_kwh,
        "curtailed_energy_kwh": curtailed_energy_kwh,
        "net_energy_kwh": net_energy_kwh,
        "max_net_power_kw": max_net_power_kw,
        "capacity_factor_pct": capacity_factor_pct,
        "gross_capacity_factor_pct": gross_capacity_factor_pct,
        "full_load_hours": full_load_hours,
        "betz_limit": BETZ_LIMIT,
        "rotor_swept_area_m2": rotor_swept_area_m2,
        "betz_compliant": betz_compliant,
        "max_cp_observed": max_cp_observed,
        "betz_violations": betz_violations,
        "reconciliation_error_kwh": reconciliation_error_kwh,
        "all_reconciled": all_reconciled,
    }

    if include_timeseries:
        output["gross_power_kw_series"] = gross_power_series
        output["net_power_kw_series"] = net_power_series
        output["curtailed_power_kw_series"] = curtailed_power_series
        output["effective_wind_speeds_m_s"] = effective_wind_series

    return output
