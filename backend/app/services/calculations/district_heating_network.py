"""4GDH / 5GDHC district heating network hydraulics & EN 13941 pipe thermal loss engine.

Pure standard-library calculation module (no DB, ORM, FastAPI, or third-party imports).
All public entry points accept and return plain ``dict[str, Any]`` payloads with strict
boundary validation, ``math.fsum`` accumulation, and magnitude-scaled ``math.isclose``
conservation reconciliation.

References:
    - EN 13941-1 / ISO 12241: Thermal resistance of buried pre-insulated pipe systems.
    - Wallentén, P. (1991): Steady-state heat loss from insulated pipes (symmetric /
      antisymmetric mutual resistance decomposition for twin & paired pipes).
    - Swamee, P. K., & Jain, A. K. (1976): Explicit equations for pipe-flow problems.
    - Kell, G. S. (1975): Density, thermal expansivity, and compressibility of liquid water.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physical & engineering defaults
# ---------------------------------------------------------------------------
_DEFAULT_SUPPLY_TEMP_C: float = 55.0
_DEFAULT_RETURN_TEMP_C: float = 30.0
_DEFAULT_GROUND_TEMP_C: float = 10.0
_DEFAULT_ROUGHNESS_M: float = 0.000045  # Commercial steel pipe [m]
_DEFAULT_MINOR_LOSS_ZETA: float = 0.0
_DEFAULT_PUMP_EFFICIENCY: float = 0.70
_DEFAULT_MAX_VELOCITY_M_S: float = 2.5
_DEFAULT_MAX_DP_PA_PER_M: float = 250.0
_DEFAULT_INSULATION_CONDUCTIVITY_W_M_K: float = 0.026  # EN 253 PUR foam [W/(m*K)]
_DEFAULT_SOIL_CONDUCTIVITY_W_M_K: float = 1.5  # Typical moist soil [W/(m*K)]
_DEFAULT_BURIAL_DEPTH_M: float = 1.0  # Ground surface to pipe centerline [m]
_DEFAULT_TWIN_MUTUAL_FACTOR: float = 0.25  # Shared PUR casing mutual resistance ratio
_DEFAULT_TIMESTEP_HOURS: float = 1.0

_DEFAULT_CURVE_OUTDOOR_DESIGN_C: float = -10.0
_DEFAULT_CURVE_OUTDOOR_CUTOFF_C: float = 15.0
_DEFAULT_CURVE_SUPPLY_MAX_C: float = 70.0
_DEFAULT_CURVE_SUPPLY_MIN_C: float = 50.0

_REYNOLDS_LAMINAR_MAX: float = 2300.0
_REYNOLDS_TURBULENT_MIN: float = 4000.0

_VALID_PIPE_CONFIGURATIONS: frozenset[str] = frozenset({"single_pair", "twin"})
_VALID_NODE_TYPES: frozenset[str] = frozenset({"source", "junction", "substation"})


# ---------------------------------------------------------------------------
# Strict boundary validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"'{name}' must be a dict")
    return value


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


def _require_efficiency(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result <= 0.0 or result > 1.0:
        raise ValueError(f"'{name}' must be in (0, 1], got {result}")
    return result


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a bool, got {type(value).__name__}")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{name}' must be a non-empty string")
    return value


def _require_configuration(value: Any, name: str = "configuration") -> str:
    if not isinstance(value, str) or value not in _VALID_PIPE_CONFIGURATIONS:
        raise ValueError(
            f"'{name}' must be one of {sorted(_VALID_PIPE_CONFIGURATIONS)}, got {value!r}"
        )
    return value


def _require_twin_mutual_factor(value: Any, name: str = "twin_mutual_factor") -> float:
    result = _require_finite_float(value, name)
    if result < 0.0 or result >= 0.5:
        raise ValueError(f"'{name}' must be in [0.0, 0.5), got {result}")
    return result


def _require_float_series(
    value: Any,
    name: str,
    *,
    non_negative: bool = False,
) -> list[float]:
    if not isinstance(value, list) or len(value) == 0:
        raise ValueError(f"'{name}' must be a non-empty list of finite numbers")
    series: list[float] = []
    for idx, item in enumerate(value):
        val = (
            _require_non_negative_float(item, f"{name}[{idx}]")
            if non_negative
            else _require_finite_float(item, f"{name}[{idx}]")
        )
        series.append(val)
    return series


def _expand_scalar_or_series(value: Any, length: int, name: str) -> list[float]:
    if isinstance(value, list):
        series = _require_float_series(value, name)
        if len(series) != length:
            raise ValueError(
                f"'{name}' length ({len(series)}) must match horizon ({length})"
            )
        return series
    scalar = _require_finite_float(value, name)
    return [scalar] * length


def _validate_pipe_geometry(
    *,
    inner_diameter_m: float,
    outer_diameter_m: float,
    jacket_diameter_m: float,
    burial_depth_m: float,
    pipe_spacing_m: float | None,
    prefix: str = "",
) -> None:
    if outer_diameter_m <= inner_diameter_m:
        raise ValueError(
            f"{prefix}outer_diameter_m ({outer_diameter_m}) must exceed "
            f"inner_diameter_m ({inner_diameter_m})"
        )
    if jacket_diameter_m <= outer_diameter_m:
        raise ValueError(
            f"{prefix}jacket_diameter_m ({jacket_diameter_m}) must exceed "
            f"outer_diameter_m ({outer_diameter_m})"
        )
    if (
        burial_depth_m <= 0.5 * jacket_diameter_m
        or 4.0 * burial_depth_m <= jacket_diameter_m
    ):
        raise ValueError(
            f"{prefix}burial_depth_m ({burial_depth_m}) must satisfy "
            f"burial_depth_m > 0.5 * jacket_diameter_m ({0.5 * jacket_diameter_m})"
        )
    if pipe_spacing_m is not None and pipe_spacing_m <= jacket_diameter_m:
        raise ValueError(
            f"{prefix}pipe_spacing_m ({pipe_spacing_m}) must exceed "
            f"jacket_diameter_m ({jacket_diameter_m})"
        )


def _is_reconciled(lhs: float, rhs: float) -> bool:
    scale = max(abs(lhs), abs(rhs), 1.0)
    return math.isclose(
        lhs,
        rhs,
        rel_tol=1e-9,
        abs_tol=max(1e-12, 1e-9 * abs(scale)),
    )


# ---------------------------------------------------------------------------
# Thermophysical & hydraulic core helpers
# ---------------------------------------------------------------------------
def _water_properties(
    mean_temp_c: float,
    *,
    density_override: float | None = None,
    cp_override: float | None = None,
    viscosity_override: float | None = None,
) -> tuple[float, float, float]:
    """Return liquid water ``(rho [kg/m^3], cp [J/(kg*K)], mu [Pa*s])``."""
    tc = max(0.0, min(140.0, mean_temp_c))
    if density_override is not None:
        rho = density_override
    else:
        # Kell (1975) rational correlation for liquid water density
        rho = (
            999.83952
            + 16.945176 * tc
            - 7.9870401e-3 * tc * tc
            - 46.170461e-6 * tc * tc * tc
            + 105.56302e-9 * (tc**4)
            - 280.54253e-12 * (tc**5)
        ) / (1.0 + 16.879850e-3 * tc)

    if cp_override is not None:
        cp = cp_override
    else:
        # Smooth cubic fit to IAPWS-95 saturated liquid water cp over [0, 140] C
        cp = 4217.4 - 2.18 * tc + 0.0345 * tc * tc - 1.15e-4 * tc * tc * tc

    if viscosity_override is not None:
        mu = viscosity_override
    else:
        # Vogel-Fulcher-Tammann dynamic viscosity correlation for liquid water
        mu = 2.414e-5 * (10.0 ** (247.8 / (tc + 273.15 - 140.0)))

    return rho, cp, mu


def _extract_water_overrides(
    params: dict[str, Any],
) -> tuple[float | None, float | None, float | None]:
    density_override = (
        _require_positive_float(params["water_density_kg_m3"], "water_density_kg_m3")
        if params.get("water_density_kg_m3") is not None
        else None
    )
    cp_override = (
        _require_positive_float(params["water_cp_j_kg_k"], "water_cp_j_kg_k")
        if params.get("water_cp_j_kg_k") is not None
        else None
    )
    viscosity_override = (
        _require_positive_float(params["water_viscosity_pa_s"], "water_viscosity_pa_s")
        if params.get("water_viscosity_pa_s") is not None
        else None
    )
    return density_override, cp_override, viscosity_override


def _swamee_jain_friction_factor(reynolds: float, relative_roughness: float) -> float:
    """Explicit Swamee-Jain (1976) Darcy-Weisbach turbulent friction factor."""
    term = (relative_roughness / 3.7) + (5.74 / (reynolds**0.9))
    log_term = math.log10(term)
    return 0.25 / (log_term * log_term)


def _darcy_friction_factor(
    reynolds: float, relative_roughness: float
) -> tuple[float, str]:
    """Compute Darcy friction factor and flow regime across all Reynolds regimes."""
    if reynolds <= 0.0:
        return 0.0, "zero"
    if reynolds < _REYNOLDS_LAMINAR_MAX:
        return 64.0 / reynolds, "laminar"
    if reynolds >= _REYNOLDS_TURBULENT_MIN:
        return _swamee_jain_friction_factor(reynolds, relative_roughness), "turbulent"

    # C^1 smoothstep blend across transitional regime [2300, 4000)
    u = (reynolds - _REYNOLDS_LAMINAR_MAX) / (
        _REYNOLDS_TURBULENT_MIN - _REYNOLDS_LAMINAR_MAX
    )
    weight = u * u * (3.0 - 2.0 * u)
    f_laminar_edge = 64.0 / _REYNOLDS_LAMINAR_MAX
    f_turbulent_edge = _swamee_jain_friction_factor(
        _REYNOLDS_TURBULENT_MIN, relative_roughness
    )
    return (1.0 - weight) * f_laminar_edge + weight * f_turbulent_edge, "transitional"


def _compute_thermal_resistances(
    *,
    outer_diameter_m: float,
    jacket_diameter_m: float,
    burial_depth_m: float,
    insulation_conductivity_w_m_k: float,
    soil_conductivity_w_m_k: float,
    configuration: str,
    pipe_spacing_m: float | None,
    twin_mutual_factor: float,
) -> tuple[float, float, float, float, float]:
    """Return ``(r_ins, r_soil, r_mutual, r_sym, r_anti)`` in ``(m*K)/W``."""
    two_pi = 2.0 * math.pi
    r_ins = math.log(jacket_diameter_m / outer_diameter_m) / (
        two_pi * insulation_conductivity_w_m_k
    )
    r_soil = math.log((4.0 * burial_depth_m) / jacket_diameter_m) / (
        two_pi * soil_conductivity_w_m_k
    )
    r_pipe = r_ins + r_soil

    if configuration == "twin":
        # Shared outer jacket sees common soil resistance plus internal PUR coupling.
        r_mutual = r_soil + twin_mutual_factor * r_ins
    elif pipe_spacing_m is not None:
        # EN 13941 / Wallentén soil mutual resistance for two buried pipes at spacing s.
        ratio = (2.0 * burial_depth_m) / pipe_spacing_m
        r_mutual = math.log(1.0 + ratio * ratio) / (
            4.0 * math.pi * soil_conductivity_w_m_k
        )
    else:
        r_mutual = 0.0

    r_sym = r_pipe + r_mutual
    r_anti = r_pipe - r_mutual
    return r_ins, r_soil, r_mutual, r_sym, r_anti


def _clamp_outlet_temperature(
    raw_outlet_temp_c: float,
    lower_bound_c: float,
    upper_bound_c: float,
) -> tuple[float, bool]:
    """Clamp pipe outlet temperature to the physical temperature envelope."""
    clamped = raw_outlet_temp_c
    if clamped < lower_bound_c:
        clamped = lower_bound_c
    elif clamped > upper_bound_c:
        clamped = upper_bound_c
    return clamped, clamped != raw_outlet_temp_c


def _weather_compensated_supply_temp(
    outdoor_temp_c: float,
    *,
    t_outdoor_design_c: float,
    t_outdoor_cutoff_c: float,
    t_supply_max_c: float,
    t_supply_min_c: float,
) -> float:
    if outdoor_temp_c <= t_outdoor_design_c:
        return t_supply_max_c
    if outdoor_temp_c >= t_outdoor_cutoff_c:
        return t_supply_min_c
    fraction = (t_outdoor_cutoff_c - outdoor_temp_c) / (
        t_outdoor_cutoff_c - t_outdoor_design_c
    )
    return t_supply_min_c + fraction * (t_supply_max_c - t_supply_min_c)


# ---------------------------------------------------------------------------
# Public API 1: Pipe Hydraulics & Pumping
# ---------------------------------------------------------------------------
def compute_pipe_hydraulics(params: dict[str, Any]) -> dict[str, Any]:
    """Compute pipe flow regime, Darcy-Weisbach pressure drop, and circulation pump power.

    Args:
        params: Input dictionary containing:
            - ``thermal_power_kw`` (float >= 0) OR ``mass_flow_kg_s`` (float >= 0)
            - ``length_m`` (float > 0): One-way trench pipe length [m]
            - ``inner_diameter_m`` (float > 0): Carrier pipe inner diameter [m]
            - ``supply_temp_c`` (float, default 55.0): Supply water temperature [C]
            - ``return_temp_c`` (float, default 30.0): Return water temperature [C]
            - ``roughness_m`` (float >= 0, default 4.5e-5): Pipe wall roughness [m]
            - ``minor_loss_zeta`` (float >= 0, default 0.0): Local fitting loss factor [-]
            - ``pump_efficiency`` (float in (0, 1], default 0.70): Combined pump efficiency [-]
            - ``round_trip`` (bool, default True): Include both supply and return legs
            - ``max_velocity_m_s`` (float > 0, default 2.5): Velocity design limit [m/s]
            - ``max_dp_pa_per_m`` (float > 0, default 250.0): Specific pressure drop limit [Pa/m]
            - ``timestep_hours`` (float > 0, default 1.0): Duration for pump energy [h]
            - Optional overrides: ``water_density_kg_m3``, ``water_cp_j_kg_k``,
              ``water_viscosity_pa_s``.

    Returns:
        Dictionary of hydraulic metrics, pump power/energy, and violation flags.
    """
    data = _require_mapping(params, "params")

    has_thermal = data.get("thermal_power_kw") is not None
    has_mass = data.get("mass_flow_kg_s") is not None
    if has_thermal == has_mass:
        raise ValueError(
            "Specify exactly one of 'thermal_power_kw' or 'mass_flow_kg_s'"
        )

    supply_temp_c = _require_finite_float(
        data.get("supply_temp_c", _DEFAULT_SUPPLY_TEMP_C), "supply_temp_c"
    )
    return_temp_c = _require_finite_float(
        data.get("return_temp_c", _DEFAULT_RETURN_TEMP_C), "return_temp_c"
    )
    if supply_temp_c <= return_temp_c:
        raise ValueError(
            f"'supply_temp_c' ({supply_temp_c}) must be strictly greater than "
            f"'return_temp_c' ({return_temp_c})"
        )

    length_m = _require_positive_float(data.get("length_m"), "length_m")
    inner_diameter_m = _require_positive_float(
        data.get("inner_diameter_m"), "inner_diameter_m"
    )
    roughness_m = _require_non_negative_float(
        data.get("roughness_m", _DEFAULT_ROUGHNESS_M), "roughness_m"
    )
    minor_loss_zeta = _require_non_negative_float(
        data.get("minor_loss_zeta", _DEFAULT_MINOR_LOSS_ZETA), "minor_loss_zeta"
    )
    pump_efficiency = _require_efficiency(
        data.get("pump_efficiency", _DEFAULT_PUMP_EFFICIENCY), "pump_efficiency"
    )
    round_trip = _require_bool(data.get("round_trip", True), "round_trip")
    max_velocity_m_s = _require_positive_float(
        data.get("max_velocity_m_s", _DEFAULT_MAX_VELOCITY_M_S), "max_velocity_m_s"
    )
    max_dp_pa_per_m = _require_positive_float(
        data.get("max_dp_pa_per_m", _DEFAULT_MAX_DP_PA_PER_M), "max_dp_pa_per_m"
    )
    timestep_hours = _require_positive_float(
        data.get("timestep_hours", _DEFAULT_TIMESTEP_HOURS), "timestep_hours"
    )

    density_override, cp_override, viscosity_override = _extract_water_overrides(data)
    rho, cp, mu = _water_properties(
        0.5 * (supply_temp_c + return_temp_c),
        density_override=density_override,
        cp_override=cp_override,
        viscosity_override=viscosity_override,
    )

    delta_t_k = supply_temp_c - return_temp_c
    if has_mass:
        mass_flow_kg_s = _require_non_negative_float(
            data["mass_flow_kg_s"], "mass_flow_kg_s"
        )
        thermal_power_kw = (mass_flow_kg_s * cp * delta_t_k) / 1000.0
    else:
        thermal_power_kw = _require_non_negative_float(
            data["thermal_power_kw"], "thermal_power_kw"
        )
        mass_flow_kg_s = (thermal_power_kw * 1000.0) / (cp * delta_t_k)

    area_m2 = 0.25 * math.pi * inner_diameter_m * inner_diameter_m
    volumetric_flow_m3_s = mass_flow_kg_s / rho
    velocity_m_s = volumetric_flow_m3_s / area_m2
    reynolds_number = (rho * velocity_m_s * inner_diameter_m) / mu

    relative_roughness = roughness_m / inner_diameter_m
    friction_factor, flow_regime = _darcy_friction_factor(
        reynolds_number, relative_roughness
    )

    effective_length_m = 2.0 * length_m if round_trip else length_m
    dynamic_pressure_pa = 0.5 * rho * velocity_m_s * velocity_m_s
    dp_friction_pa = (
        friction_factor * (effective_length_m / inner_diameter_m) * dynamic_pressure_pa
    )
    dp_minor_pa = minor_loss_zeta * dynamic_pressure_pa
    dp_total_pa = dp_friction_pa + dp_minor_pa

    dp_friction_pa_per_m = dp_friction_pa / effective_length_m
    dp_pa_per_m = dp_total_pa / effective_length_m

    pump_power_kw = (dp_total_pa * volumetric_flow_m3_s) / (pump_efficiency * 1000.0)
    pump_energy_kwh = pump_power_kw * timestep_hours

    return {
        "thermal_power_kw": thermal_power_kw,
        "mass_flow_kg_s": mass_flow_kg_s,
        "volumetric_flow_m3_s": volumetric_flow_m3_s,
        "velocity_m_s": velocity_m_s,
        "reynolds_number": reynolds_number,
        "flow_regime": flow_regime,
        "friction_factor": friction_factor,
        "effective_length_m": effective_length_m,
        "dp_friction_pa": dp_friction_pa,
        "dp_minor_pa": dp_minor_pa,
        "dp_total_pa": dp_total_pa,
        "dp_friction_pa_per_m": dp_friction_pa_per_m,
        "dp_pa_per_m": dp_pa_per_m,
        "pump_power_kw": pump_power_kw,
        "pump_energy_kwh": pump_energy_kwh,
        "velocity_violation": velocity_m_s > max_velocity_m_s,
        "pressure_gradient_violation": dp_pa_per_m > max_dp_pa_per_m,
        "water_density_kg_m3": rho,
        "water_cp_j_kg_k": cp,
        "water_viscosity_pa_s": mu,
    }


# ---------------------------------------------------------------------------
# Public API 2: Buried Pre-Insulated Pipe Thermal Loss (EN 13941 / ISO 12241)
# ---------------------------------------------------------------------------
def compute_buried_pipe_heat_loss(params: dict[str, Any]) -> dict[str, Any]:
    """Compute EN 13941 / ISO 12241 cylindrical thermal loss for buried DHN pipes.

    Supports both independent / spaced ``"single_pair"`` trenches and shared-casing
    ``"twin"`` pipes via Wallentén symmetric / antisymmetric mutual resistance
    decomposition, with physical outlet temperature clamping against ground temperature.

    Args:
        params: Input dictionary containing:
            - ``length_m`` (float > 0): One-way trench length [m]
            - ``supply_temp_c`` (float): Supply inlet temperature [C]
            - ``return_temp_c`` (float): Return inlet temperature [C] (< supply_temp_c)
            - ``ground_temp_c`` (float, default 10.0): Undisturbed ground temperature [C]
            - ``inner_diameter_m`` (float > 0): Carrier pipe inner diameter [m]
            - ``outer_diameter_m`` (float > inner_diameter_m): Carrier pipe outer diameter [m]
            - ``jacket_diameter_m`` (float > outer_diameter_m): Insulation casing outer diameter [m]
            - ``insulation_conductivity_w_m_k`` (float > 0, default 0.026): PUR lambda [W/(m*K)]
            - ``soil_conductivity_w_m_k`` (float > 0, default 1.5): Soil lambda [W/(m*K)]
            - ``burial_depth_m`` (float > 0.5 * jacket_diameter_m, default 1.0): Burial depth [m]
            - ``configuration`` (``"single_pair"`` | ``"twin"``, default ``"single_pair"``)
            - ``pipe_spacing_m`` (optional float > jacket_diameter_m): Center spacing [m]
            - ``twin_mutual_factor`` (float in [0, 0.5), default 0.25)
            - ``mass_flow_kg_s`` (float >= 0, default 0.0) OR ``thermal_power_kw`` (float >= 0)
            - ``timestep_hours`` (float > 0, default 1.0)
            - Optional override: ``water_cp_j_kg_k``.

    Returns:
        Dictionary of thermal resistances, linear & total losses, and clamped outlet temperatures.
    """
    data = _require_mapping(params, "params")

    length_m = _require_positive_float(data.get("length_m"), "length_m")
    supply_temp_c = _require_finite_float(data.get("supply_temp_c"), "supply_temp_c")
    return_temp_c = _require_finite_float(data.get("return_temp_c"), "return_temp_c")
    if supply_temp_c <= return_temp_c:
        raise ValueError(
            f"'supply_temp_c' ({supply_temp_c}) must be strictly greater than "
            f"'return_temp_c' ({return_temp_c})"
        )

    ground_temp_c = _require_finite_float(
        data.get("ground_temp_c", _DEFAULT_GROUND_TEMP_C), "ground_temp_c"
    )
    inner_diameter_m = _require_positive_float(
        data.get("inner_diameter_m"), "inner_diameter_m"
    )
    outer_diameter_m = _require_positive_float(
        data.get("outer_diameter_m"), "outer_diameter_m"
    )
    jacket_diameter_m = _require_positive_float(
        data.get("jacket_diameter_m"), "jacket_diameter_m"
    )
    insulation_conductivity = _require_positive_float(
        data.get(
            "insulation_conductivity_w_m_k", _DEFAULT_INSULATION_CONDUCTIVITY_W_M_K
        ),
        "insulation_conductivity_w_m_k",
    )
    soil_conductivity = _require_positive_float(
        data.get("soil_conductivity_w_m_k", _DEFAULT_SOIL_CONDUCTIVITY_W_M_K),
        "soil_conductivity_w_m_k",
    )
    burial_depth_m = _require_positive_float(
        data.get("burial_depth_m", _DEFAULT_BURIAL_DEPTH_M), "burial_depth_m"
    )
    configuration = _require_configuration(data.get("configuration", "single_pair"))
    pipe_spacing_m = (
        _require_positive_float(data["pipe_spacing_m"], "pipe_spacing_m")
        if data.get("pipe_spacing_m") is not None
        else None
    )
    twin_mutual_factor = _require_twin_mutual_factor(
        data.get("twin_mutual_factor", _DEFAULT_TWIN_MUTUAL_FACTOR)
    )
    timestep_hours = _require_positive_float(
        data.get("timestep_hours", _DEFAULT_TIMESTEP_HOURS), "timestep_hours"
    )

    _validate_pipe_geometry(
        inner_diameter_m=inner_diameter_m,
        outer_diameter_m=outer_diameter_m,
        jacket_diameter_m=jacket_diameter_m,
        burial_depth_m=burial_depth_m,
        pipe_spacing_m=pipe_spacing_m,
    )

    cp_override = (
        _require_positive_float(data["water_cp_j_kg_k"], "water_cp_j_kg_k")
        if data.get("water_cp_j_kg_k") is not None
        else None
    )
    _, cp, _ = _water_properties(
        0.5 * (supply_temp_c + return_temp_c),
        cp_override=cp_override,
    )

    has_thermal = data.get("thermal_power_kw") is not None
    has_mass = data.get("mass_flow_kg_s") is not None
    if has_thermal and has_mass:
        raise ValueError(
            "Specify at most one of 'thermal_power_kw' or 'mass_flow_kg_s'"
        )
    if has_thermal:
        thermal_power_kw = _require_non_negative_float(
            data["thermal_power_kw"], "thermal_power_kw"
        )
        mass_flow_kg_s = (thermal_power_kw * 1000.0) / (
            cp * (supply_temp_c - return_temp_c)
        )
    elif has_mass:
        mass_flow_kg_s = _require_non_negative_float(
            data["mass_flow_kg_s"], "mass_flow_kg_s"
        )
    else:
        mass_flow_kg_s = 0.0

    r_ins, r_soil, r_mutual, r_sym, r_anti = _compute_thermal_resistances(
        outer_diameter_m=outer_diameter_m,
        jacket_diameter_m=jacket_diameter_m,
        burial_depth_m=burial_depth_m,
        insulation_conductivity_w_m_k=insulation_conductivity,
        soil_conductivity_w_m_k=soil_conductivity,
        configuration=configuration,
        pipe_spacing_m=pipe_spacing_m,
        twin_mutual_factor=twin_mutual_factor,
    )

    t_mean_excess = 0.5 * (supply_temp_c + return_temp_c) - ground_temp_c
    t_half_diff = 0.5 * (supply_temp_c - return_temp_c)

    q_sym_w_per_m = t_mean_excess / r_sym
    q_anti_w_per_m = t_half_diff / r_anti
    linear_loss_supply_w_per_m = q_sym_w_per_m + q_anti_w_per_m
    linear_loss_return_w_per_m = q_sym_w_per_m - q_anti_w_per_m
    total_loss_w_per_m = linear_loss_supply_w_per_m + linear_loss_return_w_per_m
    total_loss_kw = (total_loss_w_per_m * length_m) / 1000.0
    total_loss_kwh = total_loss_kw * timestep_hours

    if mass_flow_kg_s == 0.0:
        # Stagnant pipe equilibrates to undisturbed ground temperature without division by zero.
        supply_outlet_temp_c = ground_temp_c
        return_outlet_temp_c = ground_temp_c
        outlet_clamped = True
    else:
        heat_capacity_rate_w_k = mass_flow_kg_s * cp
        raw_supply_out = supply_temp_c - (linear_loss_supply_w_per_m * length_m) / (
            heat_capacity_rate_w_k
        )
        raw_return_out = return_temp_c - (linear_loss_return_w_per_m * length_m) / (
            heat_capacity_rate_w_k
        )
        if r_mutual > 0.0:
            # Coupled pipes (twin or spaced) exchange heat with both ground and each
            # other, so physical outlets stay within the {supply, return, ground} envelope.
            coupled_low = min(return_temp_c, ground_temp_c)
            coupled_high = max(supply_temp_c, ground_temp_c)
            supply_outlet_temp_c, sup_clamped = _clamp_outlet_temperature(
                raw_supply_out,
                coupled_low,
                coupled_high,
            )
            return_outlet_temp_c, ret_clamped = _clamp_outlet_temperature(
                raw_return_out,
                coupled_low,
                coupled_high,
            )
        else:
            supply_outlet_temp_c, sup_clamped = _clamp_outlet_temperature(
                raw_supply_out,
                min(supply_temp_c, ground_temp_c),
                max(supply_temp_c, ground_temp_c),
            )
            return_outlet_temp_c, ret_clamped = _clamp_outlet_temperature(
                raw_return_out,
                min(return_temp_c, ground_temp_c),
                max(return_temp_c, ground_temp_c),
            )
        outlet_clamped = sup_clamped or ret_clamped

    return {
        "configuration": configuration,
        "r_insulation_m_k_w": r_ins,
        "r_soil_m_k_w": r_soil,
        "r_mutual_m_k_w": r_mutual,
        "r_symmetric_m_k_w": r_sym,
        "r_antisymmetric_m_k_w": r_anti,
        "linear_loss_supply_w_per_m": linear_loss_supply_w_per_m,
        "linear_loss_return_w_per_m": linear_loss_return_w_per_m,
        "total_loss_w_per_m": total_loss_w_per_m,
        "total_loss_kw": total_loss_kw,
        "total_loss_kwh": total_loss_kwh,
        "supply_outlet_temp_c": supply_outlet_temp_c,
        "return_outlet_temp_c": return_outlet_temp_c,
        "supply_temp_drop_c": supply_temp_c - supply_outlet_temp_c,
        "return_temp_drop_c": return_temp_c - return_outlet_temp_c,
        "outlet_clamped": outlet_clamped,
        "mass_flow_kg_s": mass_flow_kg_s,
    }


# ---------------------------------------------------------------------------
# Internal topology validation & preprocessing for tree networks
# ---------------------------------------------------------------------------
def _validate_and_index_topology(
    nodes_raw: Any,
    segments_raw: Any,
) -> tuple[
    str,
    dict[str, str],
    list[dict[str, Any]],
    list[str],
    dict[str, list[int]],
    dict[str, int],
]:
    if not isinstance(nodes_raw, list) or len(nodes_raw) < 2:
        raise ValueError("'nodes' must be a list containing at least 2 nodes")
    if not isinstance(segments_raw, list) or len(segments_raw) == 0:
        raise ValueError("'segments' must be a non-empty list of pipe segments")

    node_types: dict[str, str] = {}
    sources: list[str] = []
    for idx, raw_node in enumerate(nodes_raw):
        node = _require_mapping(raw_node, f"nodes[{idx}]")
        node_id = _require_non_empty_str(node.get("id"), f"nodes[{idx}].id")
        if node_id in node_types:
            raise ValueError(f"Duplicate node id '{node_id}'")
        node_type = node.get("type")
        if not isinstance(node_type, str) or node_type not in _VALID_NODE_TYPES:
            raise ValueError(
                f"nodes[{idx}].type must be one of {sorted(_VALID_NODE_TYPES)}, got {node_type!r}"
            )
        node_types[node_id] = node_type
        if node_type == "source":
            sources.append(node_id)

    if len(sources) != 1:
        raise ValueError(
            f"Network must have exactly 1 'source' node, found {len(sources)}"
        )
    root_node = sources[0]

    seen_seg_ids: set[str] = set()
    segments_checked: list[dict[str, Any]] = []
    children_by_node: dict[str, list[int]] = {nid: [] for nid in node_types}
    parent_seg_by_node: dict[str, int] = {}

    for idx, raw_seg in enumerate(segments_raw):
        seg = _require_mapping(raw_seg, f"segments[{idx}]")
        seg_id = _require_non_empty_str(seg.get("id"), f"segments[{idx}].id")
        if seg_id in seen_seg_ids:
            raise ValueError(f"Duplicate segment id '{seg_id}'")
        seen_seg_ids.add(seg_id)

        from_node = _require_non_empty_str(
            seg.get("from_node"), f"segments[{idx}].from_node"
        )
        to_node = _require_non_empty_str(seg.get("to_node"), f"segments[{idx}].to_node")
        if from_node not in node_types:
            raise ValueError(
                f"segments[{idx}].from_node '{from_node}' not found in nodes"
            )
        if to_node not in node_types:
            raise ValueError(f"segments[{idx}].to_node '{to_node}' not found in nodes")
        if from_node == to_node:
            raise ValueError(
                f"Segment '{seg_id}' forms a self-loop on node '{from_node}'"
            )
        if to_node == root_node:
            raise ValueError(
                f"Segment '{seg_id}' enters source root '{root_node}' (cycle)"
            )
        if to_node in parent_seg_by_node:
            raise ValueError(
                f"Node '{to_node}' has multiple incoming segments (cycle or non-tree topology)"
            )

        seg_index = len(segments_checked)
        segments_checked.append(seg)
        children_by_node[from_node].append(seg_index)
        parent_seg_by_node[to_node] = seg_index

    # BFS from source root to verify directed reachability of all nodes.
    # Because root has in-degree 0 and every other node has in-degree <= 1,
    # reaching all N nodes guarantees an acyclic rooted tree with N-1 segments.
    bfs_order: list[str] = []
    visited: set[str] = {root_node}
    queue: deque[str] = deque([root_node])
    while queue:
        current = queue.popleft()
        bfs_order.append(current)
        for seg_idx in children_by_node[current]:
            nxt = str(segments_checked[seg_idx]["to_node"])
            visited.add(nxt)
            queue.append(nxt)

    if len(visited) != len(node_types):
        unreachable = sorted(set(node_types) - visited)
        raise ValueError(
            f"Disconnected network or cycle: nodes {unreachable} are not reachable "
            f"from source '{root_node}'"
        )

    return (
        root_node,
        node_types,
        segments_checked,
        bfs_order,
        children_by_node,
        parent_seg_by_node,
    )


def _resolve_temperature_profiles(
    data: dict[str, Any],
    horizon: int,
) -> tuple[list[float], list[float], list[float]]:
    has_supply = data.get("supply_temp_c") is not None
    has_outdoor = data.get("outdoor_temp_c") is not None
    has_curve = data.get("supply_curve") is not None

    if has_supply:
        supply_series = _expand_scalar_or_series(
            data["supply_temp_c"], horizon, "supply_temp_c"
        )
    elif has_outdoor:
        outdoor_series = _expand_scalar_or_series(
            data["outdoor_temp_c"], horizon, "outdoor_temp_c"
        )
        curve_raw = data.get("supply_curve")
        curve = _require_mapping(curve_raw, "supply_curve") if has_curve else {}
        t_out_design = _require_finite_float(
            curve.get("t_outdoor_design_c", _DEFAULT_CURVE_OUTDOOR_DESIGN_C),
            "supply_curve.t_outdoor_design_c",
        )
        t_out_cutoff = _require_finite_float(
            curve.get("t_outdoor_cutoff_c", _DEFAULT_CURVE_OUTDOOR_CUTOFF_C),
            "supply_curve.t_outdoor_cutoff_c",
        )
        if t_out_cutoff <= t_out_design:
            raise ValueError(
                f"'supply_curve.t_outdoor_cutoff_c' ({t_out_cutoff}) must exceed "
                f"'supply_curve.t_outdoor_design_c' ({t_out_design})"
            )
        t_sup_max = _require_finite_float(
            curve.get("t_supply_max_c", _DEFAULT_CURVE_SUPPLY_MAX_C),
            "supply_curve.t_supply_max_c",
        )
        t_sup_min = _require_finite_float(
            curve.get("t_supply_min_c", _DEFAULT_CURVE_SUPPLY_MIN_C),
            "supply_curve.t_supply_min_c",
        )
        if t_sup_max < t_sup_min:
            raise ValueError(
                f"'supply_curve.t_supply_max_c' ({t_sup_max}) must be >= "
                f"'supply_curve.t_supply_min_c' ({t_sup_min})"
            )
        supply_series = [
            _weather_compensated_supply_temp(
                t_out,
                t_outdoor_design_c=t_out_design,
                t_outdoor_cutoff_c=t_out_cutoff,
                t_supply_max_c=t_sup_max,
                t_supply_min_c=t_sup_min,
            )
            for t_out in outdoor_series
        ]
    else:
        supply_series = [_DEFAULT_SUPPLY_TEMP_C] * horizon

    has_return = data.get("return_temp_c") is not None
    has_delta_t = data.get("delta_t_c") is not None
    if has_return and has_delta_t:
        raise ValueError("Specify at most one of 'return_temp_c' or 'delta_t_c'")
    if has_return:
        return_series = _expand_scalar_or_series(
            data["return_temp_c"], horizon, "return_temp_c"
        )
    elif has_delta_t:
        delta_t_c = _require_positive_float(data["delta_t_c"], "delta_t_c")
        return_series = [t_s - delta_t_c for t_s in supply_series]
    else:
        return_series = [_DEFAULT_RETURN_TEMP_C] * horizon

    ground_series = _expand_scalar_or_series(
        data.get("ground_temp_c", _DEFAULT_GROUND_TEMP_C), horizon, "ground_temp_c"
    )

    for idx in range(horizon):
        if supply_series[idx] <= return_series[idx]:
            raise ValueError(
                f"At timestep {idx}: supply_temp_c ({supply_series[idx]}) must be strictly "
                f"greater than return_temp_c ({return_series[idx]})"
            )

    return supply_series, return_series, ground_series


# ---------------------------------------------------------------------------
# Public API 3: Multi-Segment Radial/Tree Network Time-Series Simulation
# ---------------------------------------------------------------------------
def simulate_district_heating_network(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate hydraulics, EN 13941 pipe thermal losses, and energy balance on a tree DHN.

    Aggregates substation heat demands and pipe thermal losses bottom-up along the verified
    rooted tree at every timestep (supporting arbitrary horizons such as 8,760h hourly or
    35,040 15-min MTU steps), checking velocity and pressure-gradient limits per segment
    and enforcing exact ``math.fsum`` energy conservation reconciliation.

    Args:
        params: Input dictionary with ``nodes``, ``segments``, ``substation_demands_kw``,
            supply/return/ground temperatures (or weather-compensated ``outdoor_temp_c`` +
            ``supply_curve``), and hydraulic/thermal defaults.

    Returns:
        Dictionary containing ``topology``, ``summary``, ``energy_balance``, ``segments``,
        ``energy_reconciled``, and (when ``include_timeseries`` is True) ``timeseries``.
    """
    data = _require_mapping(params, "params")

    (
        root_node,
        node_types,
        segments_checked,
        bfs_order,
        children_by_node,
        parent_seg_by_node,
    ) = _validate_and_index_topology(data.get("nodes"), data.get("segments"))

    demands_raw = _require_mapping(
        data.get("substation_demands_kw"), "substation_demands_kw"
    )
    if len(demands_raw) == 0:
        raise ValueError(
            "'substation_demands_kw' must contain at least one substation series"
        )

    horizon: int | None = None
    demands_by_node: dict[str, list[float]] = {}
    for node_id, raw_series in demands_raw.items():
        if not isinstance(node_id, str) or node_id not in node_types:
            raise ValueError(
                f"Unknown substation node '{node_id}' in 'substation_demands_kw'"
            )
        if node_types[node_id] != "substation":
            raise ValueError(
                f"Node '{node_id}' has type '{node_types[node_id]}'; demands may only be "
                "attached to 'substation' nodes"
            )
        series = _require_float_series(
            raw_series, f"substation_demands_kw[{node_id!r}]", non_negative=True
        )
        if horizon is None:
            horizon = len(series)
        elif len(series) != horizon:
            raise ValueError(
                f"Demand series for '{node_id}' has length {len(series)}, expected {horizon}"
            )
        demands_by_node[node_id] = series

    assert horizon is not None

    timestep_hours = _require_positive_float(
        data.get("timestep_hours", _DEFAULT_TIMESTEP_HOURS), "timestep_hours"
    )
    pump_efficiency = _require_efficiency(
        data.get("pump_efficiency", _DEFAULT_PUMP_EFFICIENCY), "pump_efficiency"
    )
    default_max_vel = _require_positive_float(
        data.get("max_velocity_m_s", _DEFAULT_MAX_VELOCITY_M_S), "max_velocity_m_s"
    )
    default_max_dp = _require_positive_float(
        data.get("max_dp_pa_per_m", _DEFAULT_MAX_DP_PA_PER_M), "max_dp_pa_per_m"
    )
    default_config = _require_configuration(data.get("configuration", "single_pair"))
    default_ins_k = _require_positive_float(
        data.get(
            "insulation_conductivity_w_m_k", _DEFAULT_INSULATION_CONDUCTIVITY_W_M_K
        ),
        "insulation_conductivity_w_m_k",
    )
    default_soil_k = _require_positive_float(
        data.get("soil_conductivity_w_m_k", _DEFAULT_SOIL_CONDUCTIVITY_W_M_K),
        "soil_conductivity_w_m_k",
    )
    default_depth = _require_positive_float(
        data.get("burial_depth_m", _DEFAULT_BURIAL_DEPTH_M), "burial_depth_m"
    )
    default_roughness = _require_non_negative_float(
        data.get("roughness_m", _DEFAULT_ROUGHNESS_M), "roughness_m"
    )
    default_zeta = _require_non_negative_float(
        data.get("minor_loss_zeta", _DEFAULT_MINOR_LOSS_ZETA), "minor_loss_zeta"
    )
    default_twin_factor = _require_twin_mutual_factor(
        data.get("twin_mutual_factor", _DEFAULT_TWIN_MUTUAL_FACTOR)
    )
    default_round_trip = _require_bool(data.get("round_trip", True), "round_trip")
    include_timeseries = _require_bool(
        data.get("include_timeseries", True), "include_timeseries"
    )
    max_source_capacity_kw = (
        _require_positive_float(
            data["max_source_capacity_kw"], "max_source_capacity_kw"
        )
        if data.get("max_source_capacity_kw") is not None
        else None
    )

    density_override, cp_override, viscosity_override = _extract_water_overrides(data)
    supply_series, return_series, ground_series = _resolve_temperature_profiles(
        data, horizon
    )

    # Precompute static segment properties once outside the time loop.
    n_seg = len(segments_checked)
    seg_ids: list[str] = []
    seg_from: list[str] = []
    seg_to: list[str] = []
    seg_length: list[float] = []
    seg_eff_length: list[float] = []
    seg_inner_d: list[float] = []
    seg_area: list[float] = []
    seg_rel_roughness: list[float] = []
    seg_zeta: list[float] = []
    seg_max_vel: list[float] = []
    seg_max_dp: list[float] = []
    seg_r_sym: list[float] = []
    seg_config: list[str] = []

    for idx, seg in enumerate(segments_checked):
        prefix = f"segments[{idx}]."
        seg_id = str(seg["id"])
        length_m = _require_positive_float(seg.get("length_m"), f"{prefix}length_m")
        inner_d = _require_positive_float(
            seg.get("inner_diameter_m"), f"{prefix}inner_diameter_m"
        )
        outer_d = _require_positive_float(
            seg.get("outer_diameter_m"), f"{prefix}outer_diameter_m"
        )
        jacket_d = _require_positive_float(
            seg.get("jacket_diameter_m"), f"{prefix}jacket_diameter_m"
        )
        ins_k = _require_positive_float(
            seg.get("insulation_conductivity_w_m_k", default_ins_k),
            f"{prefix}insulation_conductivity_w_m_k",
        )
        soil_k = _require_positive_float(
            seg.get("soil_conductivity_w_m_k", default_soil_k),
            f"{prefix}soil_conductivity_w_m_k",
        )
        depth_m = _require_positive_float(
            seg.get("burial_depth_m", default_depth), f"{prefix}burial_depth_m"
        )
        config = _require_configuration(
            seg.get("configuration", default_config), f"{prefix}configuration"
        )
        spacing_m = (
            _require_positive_float(seg["pipe_spacing_m"], f"{prefix}pipe_spacing_m")
            if seg.get("pipe_spacing_m") is not None
            else None
        )
        twin_factor = _require_twin_mutual_factor(
            seg.get("twin_mutual_factor", default_twin_factor),
            f"{prefix}twin_mutual_factor",
        )
        roughness = _require_non_negative_float(
            seg.get("roughness_m", default_roughness), f"{prefix}roughness_m"
        )
        zeta = _require_non_negative_float(
            seg.get("minor_loss_zeta", default_zeta), f"{prefix}minor_loss_zeta"
        )
        max_vel = _require_positive_float(
            seg.get("max_velocity_m_s", default_max_vel), f"{prefix}max_velocity_m_s"
        )
        max_dp = _require_positive_float(
            seg.get("max_dp_pa_per_m", default_max_dp), f"{prefix}max_dp_pa_per_m"
        )
        round_trip = _require_bool(
            seg.get("round_trip", default_round_trip), f"{prefix}round_trip"
        )

        _validate_pipe_geometry(
            inner_diameter_m=inner_d,
            outer_diameter_m=outer_d,
            jacket_diameter_m=jacket_d,
            burial_depth_m=depth_m,
            pipe_spacing_m=spacing_m,
            prefix=prefix,
        )

        _, _, _, r_sym, _ = _compute_thermal_resistances(
            outer_diameter_m=outer_d,
            jacket_diameter_m=jacket_d,
            burial_depth_m=depth_m,
            insulation_conductivity_w_m_k=ins_k,
            soil_conductivity_w_m_k=soil_k,
            configuration=config,
            pipe_spacing_m=spacing_m,
            twin_mutual_factor=twin_factor,
        )

        seg_ids.append(seg_id)
        seg_from.append(str(seg["from_node"]))
        seg_to.append(str(seg["to_node"]))
        seg_length.append(length_m)
        seg_eff_length.append(2.0 * length_m if round_trip else length_m)
        seg_inner_d.append(inner_d)
        seg_area.append(0.25 * math.pi * inner_d * inner_d)
        seg_rel_roughness.append(roughness / inner_d)
        seg_zeta.append(zeta)
        seg_max_vel.append(max_vel)
        seg_max_dp.append(max_dp)
        seg_r_sym.append(r_sym)
        seg_config.append(config)

    # Index nodes to integers for fast inner-loop array access over 35,040+ steps.
    node_to_idx: dict[str, int] = {nid: i for i, nid in enumerate(bfs_order)}
    n_nodes = len(bfs_order)
    child_edges: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
    parent_seg_idx: list[int] = [-1] * n_nodes
    for nid, n_idx in node_to_idx.items():
        if nid in parent_seg_by_node:
            parent_seg_idx[n_idx] = parent_seg_by_node[nid]
        for s_idx in children_by_node[nid]:
            child_edges[n_idx].append((s_idx, node_to_idx[seg_to[s_idx]]))

    zero_series = [0.0] * horizon
    node_demand_series: list[list[float]] = [
        demands_by_node.get(nid, zero_series) for nid in bfs_order
    ]

    # Per-segment energy accumulators (lists summed via math.fsum at end for exactness)
    seg_loss_kwh_series: list[list[float]] = [[] for _ in range(n_seg)]
    seg_pump_kwh_series: list[list[float]] = [[] for _ in range(n_seg)]
    seg_peak_flow_kw: list[float] = [0.0] * n_seg
    seg_peak_mass_kg_s: list[float] = [0.0] * n_seg
    seg_max_vel_obs: list[float] = [0.0] * n_seg
    seg_max_dp_pm_obs: list[float] = [0.0] * n_seg
    seg_max_dp_pa_obs: list[float] = [0.0] * n_seg
    seg_vel_viol_steps: list[int] = [0] * n_seg
    seg_dp_viol_steps: list[int] = [0] * n_seg

    # Network-level series
    requested_kw_ts: list[float] = []
    delivered_kw_ts: list[float] = []
    unserved_kw_ts: list[float] = []
    loss_kw_ts: list[float] = []
    unserved_loss_kw_ts: list[float] = []
    source_kw_ts: list[float] = []
    pump_kw_ts: list[float] = []
    central_pump_kw_ts: list[float] = []
    crit_dp_pa_ts: list[float] = []

    requested_kwh_list: list[float] = []
    delivered_kwh_list: list[float] = []
    unserved_kwh_list: list[float] = []
    loss_kwh_list: list[float] = []
    unserved_loss_kwh_list: list[float] = []
    source_kwh_list: list[float] = []
    pump_kwh_list: list[float] = []
    central_pump_kwh_list: list[float] = []

    # Reusable scratch buffers across timesteps
    seg_loss_t = [0.0] * n_seg
    seg_inlet_kw_t = [0.0] * n_seg
    node_downstream_kw_t = [0.0] * n_nodes
    node_crit_dp_t = [0.0] * n_nodes
    peak_crit_dp_pa = 0.0

    post_order_indices = list(range(n_nodes - 1, -1, -1))
    pump_denom = pump_efficiency * 1000.0

    for t in range(horizon):
        t_sup = supply_series[t]
        t_ret = return_series[t]
        t_g = ground_series[t]
        t_mean_excess = 0.5 * (t_sup + t_ret) - t_g

        rho, cp, mu = _water_properties(
            0.5 * (t_sup + t_ret),
            density_override=density_override,
            cp_override=cp_override,
            viscosity_override=viscosity_override,
        )
        cp_dt = cp * (t_sup - t_ret)

        # Compute segment thermal losses (depend on temperatures & pipe thermal resistance)
        for s_idx in range(n_seg):
            q_total_w_m = (2.0 * t_mean_excess) / seg_r_sym[s_idx]
            seg_loss_t[s_idx] = (q_total_w_m * seg_length[s_idx]) / 1000.0

        total_loss_t = math.fsum(seg_loss_t)
        total_requested_t = math.fsum(
            node_demand_series[n_idx][t] for n_idx in range(n_nodes)
        )

        # Apply optional source thermal capacity cap cleanly
        loss_scale = (
            max_source_capacity_kw / total_loss_t
            if (
                max_source_capacity_kw is not None
                and total_loss_t > max_source_capacity_kw
                and total_loss_t > 0.0
            )
            else 1.0
        )
        if max_source_capacity_kw is None or (
            total_requested_t + total_loss_t <= max_source_capacity_kw
        ):
            demand_scale = 1.0
            total_delivered_t = total_requested_t
            total_unserved_t = 0.0
            unserved_loss_t = 0.0
            total_source_t = total_delivered_t + total_loss_t
        elif max_source_capacity_kw >= total_loss_t:
            available_for_demand = max_source_capacity_kw - total_loss_t
            demand_scale = (
                available_for_demand / total_requested_t
                if total_requested_t > 0.0
                else 0.0
            )
            total_delivered_t = available_for_demand
            total_unserved_t = total_requested_t - total_delivered_t
            unserved_loss_t = 0.0
            total_source_t = max_source_capacity_kw
        else:
            demand_scale = 0.0
            total_delivered_t = 0.0
            total_unserved_t = total_requested_t
            unserved_loss_t = total_loss_t - max_source_capacity_kw
            total_source_t = max_source_capacity_kw

        # Bottom-up thermal aggregation and hydraulics per segment
        step_seg_pump_kw: list[float] = []
        for n_idx in post_order_indices:
            local_demand = node_demand_series[n_idx][t] * demand_scale
            child_list = child_edges[n_idx]
            if child_list:
                downstream_sum = math.fsum(
                    seg_inlet_kw_t[s_idx] for s_idx, _ in child_list
                )
                node_downstream_kw_t[n_idx] = local_demand + downstream_sum
                max_child_dp = 0.0
                for _, c_idx in child_list:
                    if node_crit_dp_t[c_idx] > max_child_dp:
                        max_child_dp = node_crit_dp_t[c_idx]
                node_crit_dp_t[n_idx] = max_child_dp
            else:
                node_downstream_kw_t[n_idx] = local_demand
                node_crit_dp_t[n_idx] = 0.0

            p_seg = parent_seg_idx[n_idx]
            if p_seg != -1:
                loss_s = seg_loss_t[p_seg]
                served_loss_s = loss_s * loss_scale
                inlet_kw = node_downstream_kw_t[n_idx] + served_loss_s
                seg_inlet_kw_t[p_seg] = inlet_kw
                seg_loss_kwh_series[p_seg].append(loss_s * timestep_hours)

                flow_kw = inlet_kw if inlet_kw > 0.0 else 0.0
                if flow_kw > 0.0:
                    m_dot = (flow_kw * 1000.0) / cp_dt
                    v_dot = m_dot / rho
                    vel = v_dot / seg_area[p_seg]
                    re = (rho * vel * seg_inner_d[p_seg]) / mu
                    f_darcy, _ = _darcy_friction_factor(re, seg_rel_roughness[p_seg])
                    dyn_p = 0.5 * rho * vel * vel
                    eff_len = seg_eff_length[p_seg]
                    dp_fric = f_darcy * (eff_len / seg_inner_d[p_seg]) * dyn_p
                    dp_minor = seg_zeta[p_seg] * dyn_p
                    dp_tot = dp_fric + dp_minor
                    dp_pm = dp_tot / eff_len
                    p_kw = (dp_tot * v_dot) / pump_denom
                else:
                    m_dot = 0.0
                    vel = 0.0
                    dp_tot = 0.0
                    dp_pm = 0.0
                    p_kw = 0.0

                node_crit_dp_t[n_idx] += dp_tot
                step_seg_pump_kw.append(p_kw)
                seg_pump_kwh_series[p_seg].append(p_kw * timestep_hours)

                if flow_kw > seg_peak_flow_kw[p_seg]:
                    seg_peak_flow_kw[p_seg] = flow_kw
                if m_dot > seg_peak_mass_kg_s[p_seg]:
                    seg_peak_mass_kg_s[p_seg] = m_dot
                if vel > seg_max_vel_obs[p_seg]:
                    seg_max_vel_obs[p_seg] = vel
                if dp_pm > seg_max_dp_pm_obs[p_seg]:
                    seg_max_dp_pm_obs[p_seg] = dp_pm
                if dp_tot > seg_max_dp_pa_obs[p_seg]:
                    seg_max_dp_pa_obs[p_seg] = dp_tot
                if vel > seg_max_vel[p_seg]:
                    seg_vel_viol_steps[p_seg] += 1
                if dp_pm > seg_max_dp[p_seg]:
                    seg_dp_viol_steps[p_seg] += 1

        total_pump_kw_t = math.fsum(step_seg_pump_kw)
        crit_dp_t = node_crit_dp_t[0]
        if crit_dp_t > peak_crit_dp_pa:
            peak_crit_dp_pa = crit_dp_t
        source_flow_kw_t = total_source_t if total_source_t > 0.0 else 0.0
        source_v_dot_t = (
            ((source_flow_kw_t * 1000.0) / cp_dt) / rho
            if source_flow_kw_t > 0.0
            else 0.0
        )
        central_pump_kw_t = (crit_dp_t * source_v_dot_t) / pump_denom

        requested_kwh_list.append(total_requested_t * timestep_hours)
        delivered_kwh_list.append(total_delivered_t * timestep_hours)
        unserved_kwh_list.append(total_unserved_t * timestep_hours)
        loss_kwh_list.append(total_loss_t * timestep_hours)
        unserved_loss_kwh_list.append(unserved_loss_t * timestep_hours)
        source_kwh_list.append(total_source_t * timestep_hours)
        pump_kwh_list.append(total_pump_kw_t * timestep_hours)
        central_pump_kwh_list.append(central_pump_kw_t * timestep_hours)

        if include_timeseries:
            requested_kw_ts.append(total_requested_t)
            delivered_kw_ts.append(total_delivered_t)
            unserved_kw_ts.append(total_unserved_t)
            loss_kw_ts.append(total_loss_t)
            unserved_loss_kw_ts.append(unserved_loss_t)
            source_kw_ts.append(total_source_t)
            pump_kw_ts.append(total_pump_kw_t)
            central_pump_kw_ts.append(central_pump_kw_t)
            crit_dp_pa_ts.append(crit_dp_t)

    # Exact Shewchuk fsum energy aggregation & conservation reconciliation
    total_requested_kwh = math.fsum(requested_kwh_list)
    total_delivered_kwh = math.fsum(delivered_kwh_list)
    total_unserved_kwh = math.fsum(unserved_kwh_list)
    total_loss_kwh = math.fsum(loss_kwh_list)
    total_unserved_loss_kwh = math.fsum(unserved_loss_kwh_list)
    total_source_kwh = math.fsum(source_kwh_list)
    total_pump_kwh = math.fsum(pump_kwh_list)
    total_central_pump_kwh = math.fsum(central_pump_kwh_list)

    lhs_energy = total_source_kwh + total_unserved_loss_kwh
    rhs_energy = total_delivered_kwh + total_loss_kwh
    energy_residual_kwh = lhs_energy - rhs_energy
    energy_reconciled = _is_reconciled(lhs_energy, rhs_energy) and _is_reconciled(
        total_requested_kwh, total_delivered_kwh + total_unserved_kwh
    )

    network_thermal_efficiency = (
        total_delivered_kwh / total_source_kwh if total_source_kwh > 0.0 else 0.0
    )
    pump_to_heat_ratio = (
        total_pump_kwh / total_delivered_kwh if total_delivered_kwh > 0.0 else 0.0
    )

    segment_reports: list[dict[str, Any]] = []
    total_vel_violations = 0
    total_dp_violations = 0
    for s_idx in range(n_seg):
        v_steps = seg_vel_viol_steps[s_idx]
        dp_steps = seg_dp_viol_steps[s_idx]
        total_vel_violations += v_steps
        total_dp_violations += dp_steps
        segment_reports.append(
            {
                "id": seg_ids[s_idx],
                "from_node": seg_from[s_idx],
                "to_node": seg_to[s_idx],
                "length_m": seg_length[s_idx],
                "inner_diameter_m": seg_inner_d[s_idx],
                "configuration": seg_config[s_idx],
                "total_heat_loss_kwh": math.fsum(seg_loss_kwh_series[s_idx]),
                "pump_energy_kwh": math.fsum(seg_pump_kwh_series[s_idx]),
                "peak_thermal_flow_kw": seg_peak_flow_kw[s_idx],
                "peak_mass_flow_kg_s": seg_peak_mass_kg_s[s_idx],
                "max_velocity_m_s": seg_max_vel_obs[s_idx],
                "max_velocity_limit_m_s": seg_max_vel[s_idx],
                "max_dp_pa_per_m": seg_max_dp_pm_obs[s_idx],
                "max_dp_limit_pa_per_m": seg_max_dp[s_idx],
                "max_dp_total_pa": seg_max_dp_pa_obs[s_idx],
                "velocity_violation_steps": v_steps,
                "pressure_gradient_violation_steps": dp_steps,
                "velocity_violation": v_steps > 0,
                "pressure_gradient_violation": dp_steps > 0,
            }
        )

    peak_source_kw = max(source_kwh_list) / timestep_hours
    peak_delivered_kw = max(delivered_kwh_list) / timestep_hours
    peak_pump_kw = max(pump_kwh_list) / timestep_hours
    mean_supply_temp_c = math.fsum(supply_series) / horizon
    mean_return_temp_c = math.fsum(return_series) / horizon
    hydraulic_compliant = total_vel_violations == 0 and total_dp_violations == 0

    substation_count = 0
    for ntype in node_types.values():
        if ntype == "substation":
            substation_count += 1

    result: dict[str, Any] = {
        "topology": {
            "root_node": root_node,
            "node_count": n_nodes,
            "substation_count": substation_count,
            "segment_count": n_seg,
            "total_trench_length_m": math.fsum(seg_length),
        },
        "summary": {
            "timesteps": horizon,
            "timestep_hours": timestep_hours,
            "total_requested_heat_kwh": total_requested_kwh,
            "total_delivered_heat_kwh": total_delivered_kwh,
            "total_unserved_heat_kwh": total_unserved_kwh,
            "total_heat_loss_kwh": total_loss_kwh,
            "total_source_heat_kwh": total_source_kwh,
            "total_pump_electricity_kwh": total_pump_kwh,
            "central_pump_electricity_kwh": total_central_pump_kwh,
            "peak_source_heat_kw": peak_source_kw,
            "peak_delivered_heat_kw": peak_delivered_kw,
            "peak_pump_power_kw": peak_pump_kw,
            "peak_critical_path_dp_pa": peak_crit_dp_pa,
            "mean_supply_temp_c": mean_supply_temp_c,
            "mean_return_temp_c": mean_return_temp_c,
            "network_thermal_efficiency": network_thermal_efficiency,
            "pump_to_heat_ratio": pump_to_heat_ratio,
            "velocity_violation_count": total_vel_violations,
            "pressure_gradient_violation_count": total_dp_violations,
            "hydraulic_compliant": hydraulic_compliant,
            "energy_balance_residual_kwh": energy_residual_kwh,
            "energy_reconciled": energy_reconciled,
        },
        "energy_balance": {
            "requested_heat_kwh": total_requested_kwh,
            "delivered_heat_kwh": total_delivered_kwh,
            "unserved_heat_kwh": total_unserved_kwh,
            "heat_loss_kwh": total_loss_kwh,
            "unserved_loss_kwh": total_unserved_loss_kwh,
            "source_heat_kwh": total_source_kwh,
            "residual_kwh": energy_residual_kwh,
            "reconciled": energy_reconciled,
        },
        "segments": segment_reports,
        "energy_reconciled": energy_reconciled,
    }

    if include_timeseries:
        result["timeseries"] = {
            "supply_temp_c": supply_series,
            "return_temp_c": return_series,
            "ground_temp_c": ground_series,
            "requested_heat_kw": requested_kw_ts,
            "delivered_heat_kw": delivered_kw_ts,
            "unserved_heat_kw": unserved_kw_ts,
            "heat_loss_kw": loss_kw_ts,
            "unserved_loss_kw": unserved_loss_kw_ts,
            "source_heat_kw": source_kw_ts,
            "pump_power_kw": pump_kw_ts,
            "central_pump_power_kw": central_pump_kw_ts,
            "critical_path_dp_pa": crit_dp_pa_ts,
        }

    return result


# ---------------------------------------------------------------------------
# Public API 4: High-Level Planning Evaluation Wrapper
# ---------------------------------------------------------------------------
def _classify_network_generation(mean_supply_temp_c: float) -> str:
    if mean_supply_temp_c <= 35.0:
        return "5GDHC"
    if mean_supply_temp_c <= 70.0:
        return "4GDH"
    if mean_supply_temp_c <= 100.0:
        return "3GDH"
    return "2GDH"


def evaluate_district_heating_network(params: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a district heating network and return planning KPIs & bottleneck diagnostics.

    Runs :func:`simulate_district_heating_network` (omitting raw timeseries by default unless
    ``include_timeseries=True`` is explicitly set) and computes generation classification
    (5GDHC/4GDH/3GDH/2GDH), linear heat density, relative heat loss, and ranked hydraulic
    bottlenecks.

    Args:
        params: Same input schema as :func:`simulate_district_heating_network`.

    Returns:
        Evaluation dictionary containing ``kpis``, ``bottleneck_segments``, ``hydraulic_compliant``,
        ``energy_reconciled``, ``topology``, ``summary``, ``energy_balance``, and ``segments``.
    """
    data = _require_mapping(params, "params")
    sim_params = dict(data)
    if "include_timeseries" not in sim_params:
        sim_params["include_timeseries"] = False

    sim = simulate_district_heating_network(sim_params)
    summary: dict[str, Any] = sim["summary"]
    topology: dict[str, Any] = sim["topology"]
    segments: list[dict[str, Any]] = sim["segments"]

    total_length_m = float(topology["total_trench_length_m"])
    total_delivered_kwh = float(summary["total_delivered_heat_kwh"])
    total_loss_kwh = float(summary["total_heat_loss_kwh"])
    total_source_kwh = float(summary["total_source_heat_kwh"])
    thermal_eff = float(summary["network_thermal_efficiency"])
    mean_supply_c = float(summary["mean_supply_temp_c"])

    linear_heat_density_mwh_per_m = (total_delivered_kwh / 1000.0) / total_length_m
    specific_heat_loss_pct = (
        (100.0 * total_loss_kwh) / total_source_kwh if total_source_kwh > 0.0 else 0.0
    )

    bottlenecks: list[dict[str, Any]] = []
    for seg in segments:
        if seg["velocity_violation"] or seg["pressure_gradient_violation"]:
            vel_ratio = float(seg["max_velocity_m_s"]) / float(
                seg["max_velocity_limit_m_s"]
            )
            dp_ratio = float(seg["max_dp_pa_per_m"]) / float(
                seg["max_dp_limit_pa_per_m"]
            )
            bottlenecks.append(
                {
                    "segment_id": seg["id"],
                    "max_velocity_m_s": seg["max_velocity_m_s"],
                    "max_velocity_limit_m_s": seg["max_velocity_limit_m_s"],
                    "velocity_utilization": vel_ratio,
                    "max_dp_pa_per_m": seg["max_dp_pa_per_m"],
                    "max_dp_limit_pa_per_m": seg["max_dp_limit_pa_per_m"],
                    "dp_utilization": dp_ratio,
                    "severity": max(vel_ratio, dp_ratio),
                    "velocity_violation_steps": seg["velocity_violation_steps"],
                    "pressure_gradient_violation_steps": seg[
                        "pressure_gradient_violation_steps"
                    ],
                }
            )
    bottlenecks.sort(key=lambda item: float(item["severity"]), reverse=True)

    evaluation: dict[str, Any] = {
        "topology": topology,
        "summary": summary,
        "energy_balance": sim["energy_balance"],
        "segments": segments,
        "kpis": {
            "network_generation": _classify_network_generation(mean_supply_c),
            "linear_heat_density_mwh_per_m": linear_heat_density_mwh_per_m,
            "specific_heat_loss_pct": specific_heat_loss_pct,
            "thermal_efficiency_pct": 100.0 * thermal_eff,
            "pump_to_heat_ratio": summary["pump_to_heat_ratio"],
        },
        "hydraulic_compliant": summary["hydraulic_compliant"],
        "bottleneck_segments": bottlenecks,
        "energy_reconciled": sim["energy_reconciled"],
    }
    if "timeseries" in sim:
        evaluation["timeseries"] = sim["timeseries"]
    return evaluation
