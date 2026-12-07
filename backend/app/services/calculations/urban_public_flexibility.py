"""EN 13201 smart street-lighting dimming and urban micro-mobility battery-swap cabinet flexibility engine.

Pure stdlib calculation module (dict in / dict out, zero DB/network/I/O side effects,
``math.fsum`` for all floating-point summations).

Provides three composable calculation engines:
1. ``calculate_street_lighting_flexibility``: EN 13201-2 adaptive lighting classes
   (M1-M6 / P1-P6), astronomical twilight gating, non-linear LED driver power &
   power-factor curves, and safety-floor-bounded demand-response dimming overrides.
2. ``calculate_swap_cabinet_flexibility``: Micro-mobility battery-swap cabinet
   inventory dynamics with exact piecewise-linear convex Slope Trick DP dispatch
   (supporting ``gamma == 0`` and ``gamma > 0``, negative/ToU prices, reserve SLA,
   shortage penalties, and free/min/fixed terminal bounds) compared against a
   terminal-feasible greedy immediate-charge baseline.
3. ``calculate_urban_public_flexibility``: Co-optimized municipal feeder envelope
   coupling adaptive/DR street lighting, battery-swap cabinets, and optional local PV
   under a shared municipal feeder import/export cap via exact multi-segment Slope
   Trick DP.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# EN 13201-2 standard reference tables & module-level fallback defaults
# ---------------------------------------------------------------------------

# Roadway luminance classes (average maintained road luminance, cd/m^2)
EN13201_M_CLASSES: dict[str, float] = {
    "M1": 2.00,
    "M2": 1.50,
    "M3": 1.00,
    "M4": 0.75,
    "M5": 0.50,
    "M6": 0.30,
}

# Pedestrian & low-speed area classes (average horizontal illuminance, lx)
EN13201_P_CLASSES: dict[str, float] = {
    "P1": 15.0,
    "P2": 10.0,
    "P3": 7.5,
    "P4": 5.0,
    "P5": 3.0,
    "P6": 2.0,
}

_M_CLASS_ORDER: tuple[str, ...] = ("M1", "M2", "M3", "M4", "M5", "M6")
_P_CLASS_ORDER: tuple[str, ...] = ("P1", "P2", "P3", "P4", "P5", "P6")

_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_EMISSION_FACTOR_KG_KWH: float = 0.389  # kgCO2/kWh NL grid fallback
_DEFAULT_TWILIGHT_THRESHOLD_DEG: float = -6.0  # Civil twilight (EN 13201 / CIE 115)
_DEFAULT_NOMINAL_CLASS: str = "M3"
_DEFAULT_MAX_CLASS_STEP_DOWN: int = 2
_DEFAULT_TRAFFIC_THRESHOLDS: tuple[float, ...] = (0.65, 0.25)
_DEFAULT_MAX_DR_DIM_STEP: float = 0.30

_DEFAULT_STANDBY_POWER_W: float = 0.5
_DEFAULT_CORE_LOSS_FRACTION: float = 0.06
_DEFAULT_DROOP_QUADRATIC_COEFF: float = 0.12
_DEFAULT_NOMINAL_POWER_FACTOR: float = 0.95
_DEFAULT_PF_LOSS_COEFF: float = 0.08

_DEFAULT_CHARGING_EFFICIENCY: float = 0.92
_DEFAULT_SELF_DISCHARGE_PER_HOUR: float = 0.0
_DEFAULT_RETURNED_PACK_SOC_FRACTION: float = 0.15
_DEFAULT_SHORTAGE_PENALTY_EUR_PER_PACK: float = 5.0

_EPS_WIDTH: float = 1e-12
_EPS_FEAS: float = 1e-8
_RENORM_THRESHOLD: float = 1e-100
_MIN_ACTIVE_WIDTH: float = 1e-250
_MAX_ACTIVE_SLOPE: float = 1e250


# ---------------------------------------------------------------------------
# Input coercion & validation helpers
# ---------------------------------------------------------------------------


def _as_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{name}' must be a finite number.")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"'{name}' must be finite, got {value!r}.")
    return out


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be an integer.")
    return int(value)


def _to_float_series(
    value: Any,
    n_steps: int,
    name: str,
    *,
    default: float | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    if value is None:
        if default is None:
            raise ValueError(f"Missing required parameter '{name}'.")
        series = [default] * n_steps
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _as_float(value, name)
        series = [scalar] * n_steps
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if len(value) != n_steps:
            raise ValueError(
                f"'{name}' length ({len(value)}) must match n_steps ({n_steps})."
            )
        series = [_as_float(v, f"{name}[{i}]") for i, v in enumerate(value)]
    else:
        raise ValueError(f"'{name}' must be a number or sequence of numbers.")

    if min_value is not None or max_value is not None:
        for i, v in enumerate(series):
            if min_value is not None and v < min_value:
                raise ValueError(f"'{name}[{i}]' must be >= {min_value}, got {v}.")
            if max_value is not None and v > max_value:
                raise ValueError(f"'{name}[{i}]' must be <= {max_value}, got {v}.")
    return series


def _to_bool_series(
    value: Any,
    n_steps: int,
    name: str,
    *,
    default: bool,
) -> list[bool]:
    if value is None:
        return [default] * n_steps
    if isinstance(value, bool):
        return [value] * n_steps
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if len(value) != n_steps:
            raise ValueError(
                f"'{name}' length ({len(value)}) must match n_steps ({n_steps})."
            )
        return [bool(v) for v in value]
    raise ValueError(f"'{name}' must be a bool or sequence of bools.")


def _lookup_en13201_class(class_name: str) -> tuple[str, int, float]:
    """Return ``(family, index, metric_value)`` for an EN 13201 M1-M6 or P1-P6 class."""
    key = class_name.strip().upper()
    if key in EN13201_M_CLASSES:
        return "M", _M_CLASS_ORDER.index(key), EN13201_M_CLASSES[key]
    if key in EN13201_P_CLASSES:
        return "P", _P_CLASS_ORDER.index(key), EN13201_P_CLASSES[key]
    raise ValueError(
        f"Unsupported EN 13201 class '{class_name}'. Expected M1-M6 or P1-P6."
    )


def _class_at_index(family: str, idx: int) -> tuple[str, float]:
    order = _M_CLASS_ORDER if family == "M" else _P_CLASS_ORDER
    table = EN13201_M_CLASSES if family == "M" else EN13201_P_CLASSES
    clamped = max(0, min(len(order) - 1, idx))
    name = order[clamped]
    return name, table[name]


# ---------------------------------------------------------------------------
# Astronomical twilight & solar elevation model (pure stdlib)
# ---------------------------------------------------------------------------


def compute_solar_elevation_series(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute solar elevation angle [deg] and twilight darkness mask over a horizon.

    Uses standard Spencer solar declination and equation-of-time geometry.

    Args:
        params: Dict with keys:
            - ``n_steps`` (int): Number of simulation timesteps.
            - ``dt_hours`` (float, optional): Timestep length [h], default 1.0.
            - ``latitude_deg`` (float): Site latitude [deg], in ``[-90, 90]``.
            - ``longitude_deg`` (float, optional): Site longitude [deg], default 0.0.
            - ``day_of_year`` (int, optional): Starting day of year (1-366), default 1.
            - ``start_hour_utc`` (float, optional): Starting UTC hour [h], default 0.0.
            - ``twilight_threshold_deg`` (float, optional): Solar elevation cutoff [deg]
              below which street lighting operates, default -6.0 (civil twilight).

    Returns:
        Dict containing ``solar_elevation_deg`` (list[float]), ``is_dark`` (list[bool]),
        and ``dark_hours`` (float).
    """
    n_steps = _as_int(params.get("n_steps"), "n_steps")
    if n_steps <= 0:
        raise ValueError("'n_steps' must be >= 1.")
    dt_hours = _as_float(params.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("'dt_hours' must be > 0.")
    lat_deg = _as_float(params.get("latitude_deg", 51.4416), "latitude_deg")
    if not -90.0 <= lat_deg <= 90.0:
        raise ValueError("'latitude_deg' must be in [-90, 90].")
    lon_deg = _as_float(params.get("longitude_deg", 5.4697), "longitude_deg")
    if not -180.0 <= lon_deg <= 180.0:
        raise ValueError("'longitude_deg' must be in [-180, 180].")
    day_of_year = _as_int(params.get("day_of_year", 1), "day_of_year")
    if not 1 <= day_of_year <= 366:
        raise ValueError("'day_of_year' must be in [1, 366].")
    start_hour_utc = _as_float(params.get("start_hour_utc", 0.0), "start_hour_utc")
    twilight_threshold_deg = _as_float(
        params.get("twilight_threshold_deg", _DEFAULT_TWILIGHT_THRESHOLD_DEG),
        "twilight_threshold_deg",
    )

    lat_rad = math.radians(lat_deg)
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    two_pi = 2.0 * math.pi

    elevations: list[float] = []
    is_dark: list[bool] = []
    dark_count = 0

    for step in range(n_steps):
        # Evaluate solar elevation at midpoint of timestep for accurate twilight gating
        total_hours = start_hour_utc + (step + 0.5) * dt_hours
        day_offset = math.floor(total_hours / 24.0)
        hour_utc = total_hours - 24.0 * day_offset
        doy = ((day_of_year - 1 + day_offset) % 365) + 1

        gamma_year = two_pi * (doy - 1 + (hour_utc - 12.0) / 24.0) / 365.0
        # Spencer (1971) equation of time [minutes] and solar declination [rad]
        eq_time_min = 229.18 * (
            0.000075
            + 0.001868 * math.cos(gamma_year)
            - 0.032077 * math.sin(gamma_year)
            - 0.014615 * math.cos(2.0 * gamma_year)
            - 0.040849 * math.sin(2.0 * gamma_year)
        )
        decl = (
            0.006918
            - 0.399912 * math.cos(gamma_year)
            + 0.070257 * math.sin(gamma_year)
            - 0.006758 * math.cos(2.0 * gamma_year)
            + 0.000907 * math.sin(2.0 * gamma_year)
            - 0.002697 * math.cos(3.0 * gamma_year)
            + 0.001480 * math.sin(3.0 * gamma_year)
        )

        true_solar_min = (hour_utc * 60.0 + eq_time_min + 4.0 * lon_deg) % 1440.0
        hour_angle_rad = math.radians(true_solar_min / 4.0 - 180.0)

        sin_elev = sin_lat * math.sin(decl) + cos_lat * math.cos(decl) * math.cos(
            hour_angle_rad
        )
        sin_elev = max(-1.0, min(1.0, sin_elev))
        elev_deg = math.degrees(math.asin(sin_elev))
        elevations.append(elev_deg)
        dark = elev_deg <= twilight_threshold_deg
        is_dark.append(dark)
        if dark:
            dark_count += 1

    return {
        "solar_elevation_deg": elevations,
        "is_dark": is_dark,
        "dark_hours": dark_count * dt_hours,
    }


# ---------------------------------------------------------------------------
# Non-linear LED driver power-vs-dimming model
# ---------------------------------------------------------------------------


def calculate_led_driver_power_w(
    dim_fraction: float,
    rated_power_w: float,
    *,
    is_on: bool = True,
    standby_power_w: float = _DEFAULT_STANDBY_POWER_W,
    core_loss_fraction: float = _DEFAULT_CORE_LOSS_FRACTION,
    droop_quadratic_coeff: float = _DEFAULT_DROOP_QUADRATIC_COEFF,
    nominal_power_factor: float = _DEFAULT_NOMINAL_POWER_FACTOR,
    pf_loss_coeff: float = _DEFAULT_PF_LOSS_COEFF,
    daytime_standby_enabled: bool = True,
) -> dict[str, float]:
    """Evaluate non-linear LED street-luminaire input power and power factor.

    Models DALI-2 / Zhaga LED driver electrical behavior:
    - Quiescent controller/driver standby power ``standby_power_w`` [W].
    - Driver core/switching fixed loss ``core_loss_fraction`` of active rated power.
    - LED thermal/droop efficacy improvement at partial load via strictly convex
      quadratic flux-to-power curve ``(1 - c) * d + c * d**2``.
    - Partial-load power-factor degradation ``PF(d)``.

    Args:
        dim_fraction: Relative luminous flux fraction in ``[0, 1]``.
        rated_power_w: Luminaire total input power at 100% light output [W].
        is_on: Whether the luminaire is energized (darkness period).
        standby_power_w: Standby/control power [W], must satisfy ``0 <= standby <= rated``.
        core_loss_fraction: Fixed driver loss fraction in ``[0, 1)``.
        droop_quadratic_coeff: Quadratic LED droop coefficient in ``[0, 1)``.
        nominal_power_factor: Power factor at 100% output in ``(0, 1]``.
        pf_loss_coeff: Partial-load reactive degradation coefficient ``>= 0``.
        daytime_standby_enabled: Whether standby power is drawn when ``is_on=False``.

    Returns:
        Dict with ``active_power_w``, ``apparent_power_va``, ``power_factor``, and
        ``relative_efficacy``.
    """
    d = _as_float(dim_fraction, "dim_fraction")
    p_rated = _as_float(rated_power_w, "rated_power_w")
    p_stby = _as_float(standby_power_w, "standby_power_w")
    k_core = _as_float(core_loss_fraction, "core_loss_fraction")
    c_droop = _as_float(droop_quadratic_coeff, "droop_quadratic_coeff")
    pf_nom = _as_float(nominal_power_factor, "nominal_power_factor")
    k_pf = _as_float(pf_loss_coeff, "pf_loss_coeff")

    if not 0.0 <= d <= 1.0:
        raise ValueError(f"'dim_fraction' must be in [0, 1], got {d}.")
    if p_rated <= 0.0:
        raise ValueError(f"'rated_power_w' must be > 0, got {p_rated}.")
    if not 0.0 <= p_stby <= p_rated:
        raise ValueError(
            f"'standby_power_w' must be in [0, rated_power_w], got {p_stby}."
        )
    if not 0.0 <= k_core < 1.0:
        raise ValueError(f"'core_loss_fraction' must be in [0, 1), got {k_core}.")
    if not 0.0 <= c_droop < 1.0:
        raise ValueError(f"'droop_quadratic_coeff' must be in [0, 1), got {c_droop}.")
    if not 0.0 < pf_nom <= 1.0:
        raise ValueError(f"'nominal_power_factor' must be in (0, 1], got {pf_nom}.")
    if k_pf < 0.0:
        raise ValueError(f"'pf_loss_coeff' must be >= 0, got {k_pf}.")

    if not is_on or d == 0.0:
        p_in = p_stby if daytime_standby_enabled else 0.0
        pf = 0.5 if p_in > 0.0 else 1.0
        return {
            "active_power_w": p_in,
            "apparent_power_va": p_in / pf if p_in > 0.0 else 0.0,
            "power_factor": pf,
            "relative_efficacy": 0.0,
        }

    p_active_nom = p_rated - p_stby
    p_core = k_core * p_active_nom
    p_led_nom = p_active_nom - p_core
    p_in = p_stby + p_core + p_led_nom * ((1.0 - c_droop) * d + c_droop * d * d)

    pf = pf_nom * d / (d + k_pf * (1.0 - d))
    pf = max(0.5, min(1.0, pf))
    apparent_va = p_in / pf
    rel_eff = (d * p_rated) / p_in if p_in > 0.0 else 0.0
    return {
        "active_power_w": p_in,
        "apparent_power_va": apparent_va,
        "power_factor": pf,
        "relative_efficacy": rel_eff,
    }


def _invert_led_driver_power_w(
    power_w: float,
    rated_power_w: float,
    standby_power_w: float,
    core_loss_fraction: float,
    droop_quadratic_coeff: float,
) -> float:
    """Closed-form exact inverse of ``calculate_led_driver_power_w`` for ``is_on=True``."""
    p_active_nom = rated_power_w - standby_power_w
    p_core = core_loss_fraction * p_active_nom
    p_led_nom = p_active_nom - p_core
    if p_led_nom <= 0.0:
        return 1.0
    y = (power_w - standby_power_w - p_core) / p_led_nom
    if y <= 0.0:
        return 0.0
    if y >= 1.0:
        return 1.0
    if droop_quadratic_coeff == 0.0:
        return y
    b = 1.0 - droop_quadratic_coeff
    disc = b * b + 4.0 * droop_quadratic_coeff * y
    d = (-b + math.sqrt(max(0.0, disc))) / (2.0 * droop_quadratic_coeff)
    return max(0.0, min(1.0, d))


# ---------------------------------------------------------------------------
# Pillar 1: EN 13201 Adaptive Street-Lighting Dimming & Demand-Response Engine
# ---------------------------------------------------------------------------


def _resolve_darkness_mask(
    inputs: Mapping[str, Any],
    n_steps: int,
    dt_hours: float,
) -> list[bool]:
    if "is_dark" in inputs and inputs["is_dark"] is not None:
        return _to_bool_series(inputs["is_dark"], n_steps, "is_dark", default=True)
    if "solar_elevation_deg" in inputs and inputs["solar_elevation_deg"] is not None:
        elev = _to_float_series(
            inputs["solar_elevation_deg"], n_steps, "solar_elevation_deg"
        )
        thresh = _as_float(
            inputs.get("twilight_threshold_deg", _DEFAULT_TWILIGHT_THRESHOLD_DEG),
            "twilight_threshold_deg",
        )
        return [e <= thresh for e in elev]
    solar = compute_solar_elevation_series(
        {
            "n_steps": n_steps,
            "dt_hours": dt_hours,
            "latitude_deg": inputs.get("latitude_deg", 51.4416),
            "longitude_deg": inputs.get("longitude_deg", 5.4697),
            "day_of_year": inputs.get("day_of_year", 1),
            "start_hour_utc": inputs.get("start_hour_utc", 0.0),
            "twilight_threshold_deg": inputs.get(
                "twilight_threshold_deg", _DEFAULT_TWILIGHT_THRESHOLD_DEG
            ),
        }
    )
    mask: list[bool] = solar["is_dark"]
    return mask


def _infer_lighting_n_steps(inputs: Mapping[str, Any]) -> int:
    if "n_steps" in inputs and inputs["n_steps"] is not None:
        n_steps = _as_int(inputs["n_steps"], "n_steps")
        if n_steps <= 0:
            raise ValueError("'n_steps' must be >= 1.")
        return n_steps
    for key in (
        "import_price_eur_kwh",
        "is_dark",
        "solar_elevation_deg",
        "traffic_index",
        "active_classes",
        "dr_event_mask",
    ):
        val = inputs.get(key)
        if isinstance(val, Sequence) and not isinstance(val, (str, bytes)):
            if len(val) == 0:
                raise ValueError(f"'{key}' must not be empty.")
            return len(val)
    raise ValueError(
        "Unable to infer 'n_steps': provide 'n_steps' or at least one time series."
    )


def _prepare_lighting_envelope(
    inputs: Mapping[str, Any],
    n_steps: int,
    dt_hours: float,
    import_prices: list[float],
    co2_intensity: list[float],
) -> dict[str, Any]:
    """Compute EN 13201 adaptive, safety-floor, and baseline lighting profiles."""
    num_luminaires = _as_int(inputs.get("num_luminaires", 0), "num_luminaires")
    if num_luminaires < 0:
        raise ValueError("'num_luminaires' must be >= 0.")

    is_dark = _resolve_darkness_mask(inputs, n_steps, dt_hours)

    if num_luminaires == 0:
        zeros = [0.0] * n_steps
        return {
            "num_luminaires": 0,
            "rated_power_w": 0.0,
            "standby_power_w": 0.0,
            "core_loss_fraction": _DEFAULT_CORE_LOSS_FRACTION,
            "droop_quadratic_coeff": _DEFAULT_DROOP_QUADRATIC_COEFF,
            "nominal_power_factor": _DEFAULT_NOMINAL_POWER_FACTOR,
            "pf_loss_coeff": _DEFAULT_PF_LOSS_COEFF,
            "daytime_standby_enabled": True,
            "is_dark": is_dark,
            "active_class": ["OFF"] * n_steps,
            "safety_floor_dim": zeros,
            "baseline_dim": zeros,
            "adaptive_dim": zeros,
            "min_dr_dim": zeros,
            "baseline_power_kw": zeros,
            "adaptive_power_kw": zeros,
            "min_safe_power_kw": zeros,
            "dr_headroom_kw": zeros,
            "dr_disutility_eur_kwh": zeros,
            "dr_standalone_active": [False] * n_steps,
            "dr_standalone_dim": zeros,
            "dr_standalone_power_kw": zeros,
            "power_factor_adaptive": [1.0] * n_steps,
            "power_factor_standalone": [1.0] * n_steps,
        }

    rated_power_w = _as_float(inputs.get("rated_power_w", 80.0), "rated_power_w")
    standby_power_w = _as_float(
        inputs.get("standby_power_w", _DEFAULT_STANDBY_POWER_W), "standby_power_w"
    )
    core_loss_fraction = _as_float(
        inputs.get("core_loss_fraction", _DEFAULT_CORE_LOSS_FRACTION),
        "core_loss_fraction",
    )
    droop_quadratic_coeff = _as_float(
        inputs.get("droop_quadratic_coeff", _DEFAULT_DROOP_QUADRATIC_COEFF),
        "droop_quadratic_coeff",
    )
    nominal_power_factor = _as_float(
        inputs.get("nominal_power_factor", _DEFAULT_NOMINAL_POWER_FACTOR),
        "nominal_power_factor",
    )
    pf_loss_coeff = _as_float(
        inputs.get("pf_loss_coeff", _DEFAULT_PF_LOSS_COEFF), "pf_loss_coeff"
    )
    daytime_standby_enabled = bool(inputs.get("daytime_standby_enabled", True))

    # Validate driver parameters once via the luminaire function
    calculate_led_driver_power_w(
        1.0,
        rated_power_w,
        is_on=True,
        standby_power_w=standby_power_w,
        core_loss_fraction=core_loss_fraction,
        droop_quadratic_coeff=droop_quadratic_coeff,
        nominal_power_factor=nominal_power_factor,
        pf_loss_coeff=pf_loss_coeff,
        daytime_standby_enabled=daytime_standby_enabled,
    )

    nominal_class_raw = str(inputs.get("nominal_class", _DEFAULT_NOMINAL_CLASS))
    family, nom_idx, nom_metric = _lookup_en13201_class(nominal_class_raw)

    max_step_down = _as_int(
        inputs.get("max_class_step_down", _DEFAULT_MAX_CLASS_STEP_DOWN),
        "max_class_step_down",
    )
    if max_step_down < 0:
        raise ValueError("'max_class_step_down' must be >= 0.")

    if inputs.get("min_safety_class") is not None:
        s_fam, s_idx, s_metric = _lookup_en13201_class(str(inputs["min_safety_class"]))
        if s_fam != family:
            raise ValueError(
                f"'min_safety_class' family ({s_fam}) must match "
                f"'nominal_class' family ({family})."
            )
        if s_idx < nom_idx:
            raise ValueError(
                "'min_safety_class' cannot be brighter than 'nominal_class'."
            )
        class_floor_dim = s_metric / nom_metric
    else:
        _, default_floor_metric = _class_at_index(family, nom_idx + max_step_down)
        class_floor_dim = default_floor_metric / nom_metric

    explicit_floor = inputs.get("min_safety_dim_fraction")
    if explicit_floor is not None:
        explicit_floor_f = _as_float(explicit_floor, "min_safety_dim_fraction")
        if not 0.0 < explicit_floor_f <= 1.0:
            raise ValueError("'min_safety_dim_fraction' must be in (0, 1].")
        safety_floor = max(class_floor_dim, explicit_floor_f)
    else:
        safety_floor = class_floor_dim
    safety_floor = max(0.0, min(1.0, safety_floor))

    baseline_dim_val = _as_float(
        inputs.get("baseline_dim_fraction", 1.0), "baseline_dim_fraction"
    )
    if not 0.0 < baseline_dim_val <= 1.0:
        raise ValueError("'baseline_dim_fraction' must be in (0, 1].")
    baseline_dim_val = max(baseline_dim_val, safety_floor)

    max_dr_dim_step = _as_float(
        inputs.get("max_dr_dim_step", _DEFAULT_MAX_DR_DIM_STEP), "max_dr_dim_step"
    )
    if not 0.0 <= max_dr_dim_step <= 1.0:
        raise ValueError("'max_dr_dim_step' must be in [0, 1].")

    dr_enabled = bool(inputs.get("dr_enabled", True))
    raw_dr_mask = inputs.get("dr_event_mask")
    has_explicit_dr_mask = raw_dr_mask is not None
    dr_event_mask = _to_bool_series(
        raw_dr_mask, n_steps, "dr_event_mask", default=False
    )

    dr_price_thresh_raw = inputs.get("dr_price_threshold_eur_kwh")
    dr_price_thresh: float | None = (
        _as_float(dr_price_thresh_raw, "dr_price_threshold_eur_kwh")
        if dr_price_thresh_raw is not None
        else None
    )

    if inputs.get("dr_disutility_eur_kwh") is not None:
        dr_disutility = _to_float_series(
            inputs["dr_disutility_eur_kwh"],
            n_steps,
            "dr_disutility_eur_kwh",
            min_value=0.0,
        )
    elif has_explicit_dr_mask:
        dr_disutility = [0.0] * n_steps
    elif dr_price_thresh is not None and dr_price_thresh >= 0.0:
        dr_disutility = [dr_price_thresh] * n_steps
    else:
        dr_disutility = [0.0] * n_steps

    # Determine per-step active EN 13201 class & adaptive dimming fraction
    raw_active_classes = inputs.get("active_classes")
    raw_traffic = inputs.get("traffic_index")
    thresholds_raw = inputs.get("traffic_step_thresholds", _DEFAULT_TRAFFIC_THRESHOLDS)
    if not isinstance(thresholds_raw, Sequence) or isinstance(
        thresholds_raw, (str, bytes)
    ):
        raise ValueError("'traffic_step_thresholds' must be a sequence of floats.")
    thresholds = [
        _as_float(v, f"traffic_step_thresholds[{i}]")
        for i, v in enumerate(thresholds_raw)
    ]
    for i in range(1, len(thresholds)):
        if thresholds[i] > thresholds[i - 1]:
            raise ValueError(
                "'traffic_step_thresholds' must be sorted in non-increasing order."
            )

    traffic_series: list[float] | None = (
        _to_float_series(
            raw_traffic, n_steps, "traffic_index", min_value=0.0, max_value=1.0
        )
        if raw_traffic is not None
        else None
    )

    explicit_classes: list[str] | None = None
    if raw_active_classes is not None:
        if not isinstance(raw_active_classes, Sequence) or isinstance(
            raw_active_classes, (str, bytes)
        ):
            raise ValueError("'active_classes' must be a sequence of class names.")
        if len(raw_active_classes) != n_steps:
            raise ValueError(
                f"'active_classes' length ({len(raw_active_classes)}) "
                f"must match n_steps ({n_steps})."
            )
        explicit_classes = [str(c) for c in raw_active_classes]

    active_class_out: list[str] = []
    safety_floor_out: list[float] = []
    baseline_dim_out: list[float] = []
    adaptive_dim_out: list[float] = []
    min_dr_dim_out: list[float] = []
    baseline_kw_out: list[float] = []
    adaptive_kw_out: list[float] = []
    min_safe_kw_out: list[float] = []
    dr_headroom_kw_out: list[float] = []
    dr_standalone_active: list[bool] = []
    dr_standalone_dim: list[float] = []
    dr_standalone_kw: list[float] = []
    pf_adaptive: list[float] = []
    pf_standalone: list[float] = []

    lum_scale_kw = num_luminaires / 1000.0
    day_info = calculate_led_driver_power_w(
        0.0,
        rated_power_w,
        is_on=False,
        standby_power_w=standby_power_w,
        core_loss_fraction=core_loss_fraction,
        droop_quadratic_coeff=droop_quadratic_coeff,
        nominal_power_factor=nominal_power_factor,
        pf_loss_coeff=pf_loss_coeff,
        daytime_standby_enabled=daytime_standby_enabled,
    )
    day_kw = day_info["active_power_w"] * lum_scale_kw
    day_pf = day_info["power_factor"]

    base_dark_info = calculate_led_driver_power_w(
        baseline_dim_val,
        rated_power_w,
        is_on=True,
        standby_power_w=standby_power_w,
        core_loss_fraction=core_loss_fraction,
        droop_quadratic_coeff=droop_quadratic_coeff,
        nominal_power_factor=nominal_power_factor,
        pf_loss_coeff=pf_loss_coeff,
        daytime_standby_enabled=daytime_standby_enabled,
    )
    base_dark_kw = base_dark_info["active_power_w"] * lum_scale_kw

    for t in range(n_steps):
        if not is_dark[t]:
            active_class_out.append("OFF")
            safety_floor_out.append(0.0)
            baseline_dim_out.append(0.0)
            adaptive_dim_out.append(0.0)
            min_dr_dim_out.append(0.0)
            baseline_kw_out.append(day_kw)
            adaptive_kw_out.append(day_kw)
            min_safe_kw_out.append(day_kw)
            dr_headroom_kw_out.append(0.0)
            dr_standalone_active.append(False)
            dr_standalone_dim.append(0.0)
            dr_standalone_kw.append(day_kw)
            pf_adaptive.append(day_pf)
            pf_standalone.append(day_pf)
            continue

        if explicit_classes is not None:
            c_fam, c_idx, c_metric = _lookup_en13201_class(explicit_classes[t])
            if c_fam != family:
                raise ValueError(
                    f"'active_classes[{t}]' family ({c_fam}) must match "
                    f"'nominal_class' family ({family})."
                )
            cls_name, _ = _class_at_index(family, c_idx)
            raw_dim = min(1.0, c_metric / nom_metric)
        elif traffic_series is not None:
            tr = traffic_series[t]
            steps_down = 0
            for th in thresholds:
                if tr < th:
                    steps_down += 1
            steps_down = min(steps_down, max_step_down)
            cls_name, c_metric = _class_at_index(family, nom_idx + steps_down)
            raw_dim = min(1.0, c_metric / nom_metric)
        else:
            cls_name, _ = _class_at_index(family, nom_idx)
            raw_dim = 1.0

        adapt_d = max(safety_floor, min(1.0, raw_dim))
        adapt_info = calculate_led_driver_power_w(
            adapt_d,
            rated_power_w,
            is_on=True,
            standby_power_w=standby_power_w,
            core_loss_fraction=core_loss_fraction,
            droop_quadratic_coeff=droop_quadratic_coeff,
            nominal_power_factor=nominal_power_factor,
            pf_loss_coeff=pf_loss_coeff,
            daytime_standby_enabled=daytime_standby_enabled,
        )
        adapt_kw = adapt_info["active_power_w"] * lum_scale_kw

        dr_allowed = dr_enabled and (not has_explicit_dr_mask or dr_event_mask[t])
        if dr_allowed:
            min_dr_d = max(safety_floor, adapt_d - max_dr_dim_step)
        else:
            min_dr_d = adapt_d

        min_dr_info = calculate_led_driver_power_w(
            min_dr_d,
            rated_power_w,
            is_on=True,
            standby_power_w=standby_power_w,
            core_loss_fraction=core_loss_fraction,
            droop_quadratic_coeff=droop_quadratic_coeff,
            nominal_power_factor=nominal_power_factor,
            pf_loss_coeff=pf_loss_coeff,
            daytime_standby_enabled=daytime_standby_enabled,
        )
        min_safe_kw = min_dr_info["active_power_w"] * lum_scale_kw
        headroom_kw = max(0.0, adapt_kw - min_safe_kw)

        # Standalone DR trigger: explicit DR event OR price threshold breach
        price_triggered = (
            dr_price_thresh is not None and import_prices[t] >= dr_price_thresh
        )
        standalone_trigger = (
            dr_enabled
            and headroom_kw > 0.0
            and (
                dr_event_mask[t]
                or price_triggered
                or (
                    not has_explicit_dr_mask
                    and dr_price_thresh is None
                    and import_prices[t] > dr_disutility[t]
                )
            )
        )
        if standalone_trigger:
            s_dim = min_dr_d
            s_kw = min_safe_kw
            s_pf = min_dr_info["power_factor"]
        else:
            s_dim = adapt_d
            s_kw = adapt_kw
            s_pf = adapt_info["power_factor"]

        active_class_out.append(cls_name)
        safety_floor_out.append(safety_floor)
        baseline_dim_out.append(baseline_dim_val)
        adaptive_dim_out.append(adapt_d)
        min_dr_dim_out.append(min_dr_d)
        baseline_kw_out.append(base_dark_kw)
        adaptive_kw_out.append(adapt_kw)
        min_safe_kw_out.append(min_safe_kw)
        dr_headroom_kw_out.append(headroom_kw)
        dr_standalone_active.append(standalone_trigger)
        dr_standalone_dim.append(s_dim)
        dr_standalone_kw.append(s_kw)
        pf_adaptive.append(adapt_info["power_factor"])
        pf_standalone.append(s_pf)

    return {
        "num_luminaires": num_luminaires,
        "rated_power_w": rated_power_w,
        "standby_power_w": standby_power_w,
        "core_loss_fraction": core_loss_fraction,
        "droop_quadratic_coeff": droop_quadratic_coeff,
        "nominal_power_factor": nominal_power_factor,
        "pf_loss_coeff": pf_loss_coeff,
        "daytime_standby_enabled": daytime_standby_enabled,
        "is_dark": is_dark,
        "active_class": active_class_out,
        "safety_floor_dim": safety_floor_out,
        "baseline_dim": baseline_dim_out,
        "adaptive_dim": adaptive_dim_out,
        "min_dr_dim": min_dr_dim_out,
        "baseline_power_kw": baseline_kw_out,
        "adaptive_power_kw": adaptive_kw_out,
        "min_safe_power_kw": min_safe_kw_out,
        "dr_headroom_kw": dr_headroom_kw_out,
        "dr_disutility_eur_kwh": dr_disutility,
        "dr_standalone_active": dr_standalone_active,
        "dr_standalone_dim": dr_standalone_dim,
        "dr_standalone_power_kw": dr_standalone_kw,
        "power_factor_adaptive": pf_adaptive,
        "power_factor_standalone": pf_standalone,
        "co2_intensity": co2_intensity,
    }


def _summarize_lighting_kpis(
    is_dark: list[bool],
    safety_floor_dim: list[float],
    baseline_kw: list[float],
    adaptive_kw: list[float],
    flexible_kw: list[float],
    flexible_dim: list[float],
    import_prices: list[float],
    co2_intensity: list[float],
    dt_hours: float,
) -> dict[str, float]:
    n_steps = len(baseline_kw)
    base_kwh = math.fsum(p * dt_hours for p in baseline_kw)
    adapt_kwh = math.fsum(p * dt_hours for p in adaptive_kw)
    flex_kwh = math.fsum(p * dt_hours for p in flexible_kw)

    base_peak = max(baseline_kw) if n_steps else 0.0
    adapt_peak = max(adaptive_kw) if n_steps else 0.0
    flex_peak = max(flexible_kw) if n_steps else 0.0

    base_cost = math.fsum(
        baseline_kw[t] * dt_hours * import_prices[t] for t in range(n_steps)
    )
    adapt_cost = math.fsum(
        adaptive_kw[t] * dt_hours * import_prices[t] for t in range(n_steps)
    )
    flex_cost = math.fsum(
        flexible_kw[t] * dt_hours * import_prices[t] for t in range(n_steps)
    )

    base_co2 = math.fsum(
        baseline_kw[t] * dt_hours * co2_intensity[t] for t in range(n_steps)
    )
    adapt_co2 = math.fsum(
        adaptive_kw[t] * dt_hours * co2_intensity[t] for t in range(n_steps)
    )
    flex_co2 = math.fsum(
        flexible_kw[t] * dt_hours * co2_intensity[t] for t in range(n_steps)
    )

    dark_steps = 0
    compliant_steps = 0
    dr_steps = 0
    for t in range(n_steps):
        if is_dark[t]:
            dark_steps += 1
            if flexible_dim[t] >= safety_floor_dim[t] - 1e-12:
                compliant_steps += 1
            if adaptive_kw[t] - flexible_kw[t] > 1e-12:
                dr_steps += 1

    compliance_rate = (compliant_steps / dark_steps) if dark_steps > 0 else 1.0

    return {
        "baseline_energy_kwh": base_kwh,
        "adaptive_energy_kwh": adapt_kwh,
        "flexible_energy_kwh": flex_kwh,
        "adaptive_energy_savings_kwh": base_kwh - adapt_kwh,
        "dr_energy_savings_kwh": adapt_kwh - flex_kwh,
        "total_energy_savings_kwh": base_kwh - flex_kwh,
        "baseline_peak_kw": base_peak,
        "adaptive_peak_kw": adapt_peak,
        "flexible_peak_kw": flex_peak,
        "peak_reduction_kw": base_peak - flex_peak,
        "baseline_cost_eur": base_cost,
        "adaptive_cost_eur": adapt_cost,
        "flexible_cost_eur": flex_cost,
        "cost_savings_eur": base_cost - flex_cost,
        "baseline_co2_kg": base_co2,
        "adaptive_co2_kg": adapt_co2,
        "flexible_co2_kg": flex_co2,
        "co2_savings_kg": base_co2 - flex_co2,
        "dark_hours": dark_steps * dt_hours,
        "dr_active_steps": float(dr_steps),
        "en13201_safety_compliance_rate": compliance_rate,
    }


def calculate_street_lighting_flexibility(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Calculate EN 13201 adaptive street-lighting dimming and DR flexibility.

    Models twilight/darkness operating hours, EN 13201-2 class step-down schedules
    (M1-M6 / P1-P6), non-linear LED driver power curves, and safety-floor-bounded
    demand-response dimming overrides versus a fixed dusk-to-dawn baseline.

    Args:
        inputs: Dict of street-lighting configuration and time series (units: kW, kWh,
            W, EUR/kWh, kgCO2/kWh, hours).

    Returns:
        Dict with ``series`` (per-step dimming, power, and power factor profiles) and
        ``kpis`` (energy, peak, cost, CO2 savings, and EN 13201 compliance rate).
    """
    n_steps = _infer_lighting_n_steps(inputs)
    dt_hours = _as_float(inputs.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("'dt_hours' must be > 0.")

    import_prices = _to_float_series(
        inputs.get("import_price_eur_kwh"),
        n_steps,
        "import_price_eur_kwh",
        default=0.0,
    )
    co2_intensity = _to_float_series(
        inputs.get("co2_intensity_kg_per_kwh"),
        n_steps,
        "co2_intensity_kg_per_kwh",
        default=_DEFAULT_EMISSION_FACTOR_KG_KWH,
        min_value=0.0,
    )

    env = _prepare_lighting_envelope(
        inputs, n_steps, dt_hours, import_prices, co2_intensity
    )
    dr_curtail_kw = [
        env["adaptive_power_kw"][t] - env["dr_standalone_power_kw"][t]
        for t in range(n_steps)
    ]

    kpis = _summarize_lighting_kpis(
        is_dark=env["is_dark"],
        safety_floor_dim=env["safety_floor_dim"],
        baseline_kw=env["baseline_power_kw"],
        adaptive_kw=env["adaptive_power_kw"],
        flexible_kw=env["dr_standalone_power_kw"],
        flexible_dim=env["dr_standalone_dim"],
        import_prices=import_prices,
        co2_intensity=co2_intensity,
        dt_hours=dt_hours,
    )

    return {
        "series": {
            "is_dark": env["is_dark"],
            "active_class": env["active_class"],
            "safety_floor_dim": env["safety_floor_dim"],
            "baseline_dim": env["baseline_dim"],
            "adaptive_dim": env["adaptive_dim"],
            "flexible_dim": env["dr_standalone_dim"],
            "baseline_power_kw": env["baseline_power_kw"],
            "adaptive_power_kw": env["adaptive_power_kw"],
            "flexible_power_kw": env["dr_standalone_power_kw"],
            "min_safe_power_kw": env["min_safe_power_kw"],
            "dr_headroom_kw": env["dr_headroom_kw"],
            "dr_curtailment_kw": dr_curtail_kw,
            "power_factor": env["power_factor_standalone"],
        },
        "kpis": kpis,
    }


# ---------------------------------------------------------------------------
# Exact per-step municipal feeder projection & Slope Trick DP solver
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _FeederStepSpec:
    """Exact projected per-step convex stage model for cabinet + municipal feeder."""

    p_l_max_kw: float
    r_l_max_kw: float
    c_dr_eur_kwh: float
    pv_kw: float
    p_curt_max_kw: float
    p_imp_cap_kw: float
    p_exp_cap_kw: float
    pi_imp_eur_kwh: float
    pi_exp_eur_kwh: float
    p_c_lo_kw: float
    p_c_hi_kw: float
    u_lo_kwh: float
    u_hi_kwh: float
    q_max_kwh: float
    c_short_eur_kwh: float
    v_lo_kwh: float
    v_hi_kwh: float
    base_cost_eur: float
    # Sorted (width_kwh, slope_eur_per_kwh_stored, is_shortage) segments for delta_v
    segments: tuple[tuple[float, float, bool], ...]
    # Sorted local feeder supply items: (name, capacity_kw, marginal_cost_eur_kwh)
    feeder_items: tuple[tuple[str, float, float], ...]
    s0_kw: float


def _build_feeder_step_spec(
    *,
    p_l_max_kw: float,
    r_l_max_kw: float,
    c_dr_eur_kwh: float,
    pv_kw: float,
    allow_pv_curtailment: bool,
    p_imp_cap_kw: float,
    p_exp_cap_kw: float,
    pi_imp_eur_kwh: float,
    pi_exp_eur_kwh: float,
    p_c_cap_kw: float,
    eta_c: float,
    dt_hours: float,
    q_max_kwh: float,
    c_short_eur_kwh: float,
    step_idx: int,
) -> _FeederStepSpec:
    p_curt_max = pv_kw if allow_pv_curtailment else 0.0
    # Power balance rewritten in 4 bounded nonnegative items summing to S0 + p_c:
    #   p_imp + r_L + y_exp + y_curt = p_L_max + p_exp_cap - (pv - p_curt_max) + p_c
    # where y_exp = p_exp_cap - p_exp, y_curt = p_curt_max - p_curt.
    s0_kw = p_l_max_kw + p_exp_cap_kw - (pv_kw - p_curt_max)
    u_tot_kw = p_exp_cap_kw + p_imp_cap_kw + r_l_max_kw + p_curt_max

    p_c_lo = max(0.0, -s0_kw)
    p_c_hi = min(p_c_cap_kw, u_tot_kw - s0_kw)
    if p_c_lo > p_c_hi + _EPS_FEAS:
        raise ValueError(
            f"Infeasible municipal feeder power balance at step {step_idx}: "
            f"minimum required cabinet charge ({p_c_lo:.4f} kW) exceeds "
            f"available headroom ({p_c_hi:.4f} kW)."
        )
    if p_c_lo > p_c_hi:
        mid = 0.5 * (p_c_lo + p_c_hi)
        p_c_lo = max(0.0, mid)
        p_c_hi = p_c_lo

    if pi_exp_eur_kwh > pi_imp_eur_kwh + _EPS_FEAS:
        raise ValueError(
            f"Export price ({pi_exp_eur_kwh:.6f} EUR/kWh) exceeds import price "
            f"({pi_imp_eur_kwh:.6f} EUR/kWh) at step {step_idx}: "
            "export_price_eur_kwh must be <= import_price_eur_kwh to prevent "
            "unbounded import-export arbitrage."
        )
    if pi_exp_eur_kwh > pi_imp_eur_kwh:
        pi_exp_eur_kwh = pi_imp_eur_kwh

    # Deterministic tie-break order: y_curt (0), y_exp (1), p_imp (2), r_L (3)
    raw_items: list[tuple[float, int, str, float]] = [
        (0.0, 0, "y_curt", p_curt_max),
        (pi_exp_eur_kwh, 1, "y_exp", p_exp_cap_kw),
        (pi_imp_eur_kwh, 2, "p_imp", p_imp_cap_kw),
        (c_dr_eur_kwh, 3, "r_L", r_l_max_kw),
    ]
    raw_items.sort(key=lambda item: (item[0], item[1]))
    feeder_items = tuple((name, cap, cost) for cost, _, name, cap in raw_items)

    # Evaluate exact cost at p_c = p_c_lo and slice segments across [s_lo, s_hi]
    s_lo = s0_kw + p_c_lo
    s_hi = s0_kw + p_c_hi

    base_cost_terms: list[float] = [-pi_exp_eur_kwh * p_exp_cap_kw * dt_hours]
    chg_segments: list[tuple[float, int, float, bool]] = []  # (slope, tie, width, is_q)

    cursor = 0.0
    energy_per_kw = eta_c * dt_hours
    for _, cap, m_cost in feeder_items:
        if cap <= 0.0:
            continue
        seg_start = cursor
        seg_end = cursor + cap
        cursor = seg_end

        # Portion filled before s_lo contributes to base_cost_eur
        if seg_start < s_lo:
            fill_lo = min(seg_end, s_lo) - seg_start
            if fill_lo > 0.0:
                base_cost_terms.append(m_cost * fill_lo * dt_hours)

        # Overlap with [s_lo, s_hi] yields a charging segment for p_c - p_c_lo
        ov_start = max(seg_start, s_lo)
        ov_end = min(seg_end, s_hi)
        if ov_end > ov_start:
            width_kwh = (ov_end - ov_start) * energy_per_kw
            if width_kwh > 0.0:
                chg_segments.append((m_cost / eta_c, 0, width_kwh, False))

    if q_max_kwh > 0.0:
        # Tie-break 1 puts shortage after equal-cost charging so SLA is preferred
        chg_segments.append((c_short_eur_kwh, 1, q_max_kwh, True))

    chg_segments.sort(key=lambda seg: (seg[0], seg[1]))
    segments = tuple((w, s, is_q) for s, _, w, is_q in chg_segments)

    u_lo = p_c_lo * energy_per_kw
    u_hi = p_c_hi * energy_per_kw
    v_lo = u_lo
    v_hi = u_hi + q_max_kwh

    return _FeederStepSpec(
        p_l_max_kw=p_l_max_kw,
        r_l_max_kw=r_l_max_kw,
        c_dr_eur_kwh=c_dr_eur_kwh,
        pv_kw=pv_kw,
        p_curt_max_kw=p_curt_max,
        p_imp_cap_kw=p_imp_cap_kw,
        p_exp_cap_kw=p_exp_cap_kw,
        pi_imp_eur_kwh=pi_imp_eur_kwh,
        pi_exp_eur_kwh=pi_exp_eur_kwh,
        p_c_lo_kw=p_c_lo,
        p_c_hi_kw=p_c_hi,
        u_lo_kwh=u_lo,
        u_hi_kwh=u_hi,
        q_max_kwh=q_max_kwh,
        c_short_eur_kwh=c_short_eur_kwh,
        v_lo_kwh=v_lo,
        v_hi_kwh=v_hi,
        base_cost_eur=math.fsum(base_cost_terms),
        segments=segments,
        feeder_items=feeder_items,
        s0_kw=s0_kw,
    )


def _recover_feeder_dispatch(
    spec: _FeederStepSpec,
    p_c_kw: float,
) -> tuple[float, float, float, float]:
    """Recover exact ``(p_imp_kw, p_exp_kw, r_l_kw, p_curt_kw)`` for a given ``p_c_kw``."""
    remaining = max(0.0, spec.s0_kw + p_c_kw)
    filled: dict[str, float] = {
        "y_curt": 0.0,
        "y_exp": 0.0,
        "p_imp": 0.0,
        "r_L": 0.0,
    }
    for name, cap, _ in spec.feeder_items:
        if remaining <= 0.0:
            break
        take = cap if cap < remaining else remaining
        filled[name] = take
        remaining -= take

    p_imp_kw = filled["p_imp"]
    p_exp_kw = max(0.0, spec.p_exp_cap_kw - filled["y_exp"])
    r_l_kw = filled["r_L"]
    p_curt_kw = max(0.0, spec.p_curt_max_kw - filled["y_curt"])
    return p_imp_kw, p_exp_kw, r_l_kw, p_curt_kw


def _compute_feasibility_envelope(
    specs: list[_FeederStepSpec],
    demands_kwh: list[float],
    s_min: list[float],
    s_max: list[float],
    s_init: float,
    alpha: float,
) -> tuple[list[float], list[float]]:
    """Compute forward-backward terminal-feasibility state envelope ``[E_lo, E_hi]``.

    Pass 1 propagates the unconditionally contractive forward reachable tube
    ``[f_lo, f_hi]`` to verify global feasibility without ``1 / alpha`` ULP blowup.
    Pass 2 propagates backward reachability while checking step-(t+1) reachability
    before dividing by ``alpha`` and clamping strictly within ``[f_lo, f_hi]``.
    """
    n_steps = len(specs)
    if s_min[n_steps] > s_max[n_steps] + _EPS_FEAS:
        raise ValueError("Terminal inventory lower bound exceeds upper bound.")

    f_lo = [0.0] * (n_steps + 1)
    f_hi = [0.0] * (n_steps + 1)
    f_lo[0] = s_init
    f_hi[0] = s_init

    for t in range(n_steps):
        next_lo = alpha * f_lo[t] + specs[t].v_lo_kwh - demands_kwh[t]
        next_hi = alpha * f_hi[t] + specs[t].v_hi_kwh - demands_kwh[t]
        lo_val = max(s_min[t + 1], next_lo)
        hi_val = min(s_max[t + 1], next_hi)
        if lo_val > hi_val + _EPS_FEAS:
            raise ValueError(
                f"Infeasible swap-cabinet inventory trajectory at step {t + 1}: "
                f"reachable state [{next_lo:.6f}, {next_hi:.6f}] kWh does not "
                f"intersect bounds [{s_min[t + 1]:.6f}, {s_max[t + 1]:.6f}] kWh."
            )
        if lo_val > hi_val:
            snap = min(next_hi, max(next_lo, 0.5 * (lo_val + hi_val)))
            lo_val = snap
            hi_val = snap
        f_lo[t + 1] = lo_val
        f_hi[t + 1] = hi_val

    e_lo = [0.0] * (n_steps + 1)
    e_hi = [0.0] * (n_steps + 1)
    e_lo[n_steps] = f_lo[n_steps]
    e_hi[n_steps] = f_hi[n_steps]

    for t in range(n_steps - 1, -1, -1):
        max_reach = alpha * f_hi[t] + specs[t].v_hi_kwh - demands_kwh[t]
        min_reach = alpha * f_lo[t] + specs[t].v_lo_kwh - demands_kwh[t]
        if e_lo[t + 1] >= max_reach:
            req_lo = f_hi[t]
        else:
            req_lo = (e_lo[t + 1] + demands_kwh[t] - specs[t].v_hi_kwh) / alpha
        if e_hi[t + 1] <= min_reach:
            req_hi = f_lo[t]
        else:
            req_hi = (e_hi[t + 1] + demands_kwh[t] - specs[t].v_lo_kwh) / alpha

        lo_val = max(f_lo[t], min(f_hi[t], req_lo))
        hi_val = min(f_hi[t], max(f_lo[t], req_hi))
        if lo_val > hi_val:
            mid = 0.5 * (lo_val + hi_val)
            lo_val = mid
            hi_val = mid
        e_lo[t] = lo_val
        e_hi[t] = hi_val

    return e_lo, e_hi


@dataclass(frozen=True)
class _DispatchTrajectory:
    soc_kwh: list[float]
    p_c_kw: list[float]
    q_kwh: list[float]
    p_imp_kw: list[float]
    p_exp_kw: list[float]
    r_l_kw: list[float]
    p_curt_kw: list[float]
    shadow_prices_eur_kwh: list[float]
    total_cost_eur: float
    dp_optimal_cost_eur: float


def _safe_real_slope(norm_s: float, scale: float, inv_scale: float) -> float:
    """Convert normalized slope ``norm_s`` to real slope without float64 overflow."""
    if abs(norm_s) >= _MAX_ACTIVE_SLOPE * scale:
        return -_MAX_ACTIVE_SLOPE if norm_s < 0.0 else _MAX_ACTIVE_SLOPE
    return norm_s * inv_scale


def _solve_joint_slope_trick_dp(
    specs: list[_FeederStepSpec],
    demands_kwh: list[float],
    s_min: list[float],
    s_max: list[float],
    s_init: float,
    alpha: float,
    eta_c: float,
    dt_hours: float,
) -> _DispatchTrajectory:
    """Solve exact joint municipal feeder + swap-cabinet LP via $O(T \\log T)$ Slope Trick DP."""
    n_steps = len(specs)
    # Verify global feasibility upfront via contractive forward-backward envelope
    _compute_feasibility_envelope(specs, demands_kwh, s_min, s_max, s_init, alpha)

    # Dual-heap Slope Trick state with lazy self-discharge scaling:
    # Real slope = norm_slope / scale; real width = norm_width * scale.
    # Notice norm_slope * norm_width == real_slope * real_width is scale-invariant!
    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []
    widths: dict[int, float] = {}
    orig_widths: dict[int, float] = {}
    slopes: dict[int, float] = {}
    # Metadata per segment: (step_idx, original_width_kwh, is_shortage)
    seg_meta: dict[int, tuple[int, float, bool]] = {}
    next_seg_id = 0
    scale = 1.0

    dom_l = s_init
    dom_r = s_init
    base_cost_terms: list[float] = []
    u_used_terms: list[list[float]] = [[] for _ in range(n_steps)]
    q_used_terms: list[list[float]] = [[] for _ in range(n_steps)]

    m_l_minus: list[float] = [-math.inf] * n_steps
    m_r_plus: list[float] = [math.inf] * n_steps

    def _credit_segment(seg_id: int, take_norm: float) -> None:
        step_idx, orig_kwh, is_q = seg_meta[seg_id]
        orig_n = orig_widths[seg_id]
        used_kwh = (take_norm / orig_n) * orig_kwh if orig_n > 0.0 else 0.0
        if is_q:
            q_used_terms[step_idx].append(used_kwh)
        else:
            u_used_terms[step_idx].append(used_kwh)

    def _renormalize() -> None:
        nonlocal scale, min_heap, max_heap, widths, orig_widths, slopes, seg_meta
        nonlocal dom_l, dom_r
        inv_scale = 1.0 / scale
        new_widths: dict[int, float] = {}
        new_orig_widths: dict[int, float] = {}
        new_slopes: dict[int, float] = {}
        new_meta: dict[int, tuple[int, float, bool]] = {}
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        for seg_id, w_norm in widths.items():
            if w_norm <= 0.0:
                continue
            norm_s = slopes[seg_id]
            real_w = w_norm * scale
            slope_overflows = abs(norm_s) >= _MAX_ACTIVE_SLOPE * scale
            if real_w <= _MIN_ACTIVE_WIDTH or slope_overflows:
                # Preserve exact scale-invariant cost integral (norm_s * w_norm)
                # for decoupled negative-slope segments so dp == flexible always.
                if norm_s < 0.0:
                    base_cost_terms.append(norm_s * w_norm)
                    _credit_segment(seg_id, w_norm)
                    dom_l += real_w
                else:
                    dom_r = max(dom_l, dom_r - real_w)
                continue
            real_s = norm_s * inv_scale
            new_widths[seg_id] = real_w
            new_orig_widths[seg_id] = orig_widths[seg_id] * scale
            new_slopes[seg_id] = real_s
            new_meta[seg_id] = seg_meta[seg_id]
            new_min.append((real_s, seg_id))
            new_max.append((-real_s, seg_id))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        widths = new_widths
        orig_widths = new_orig_widths
        slopes = new_slopes
        seg_meta = new_meta
        min_heap = new_min
        max_heap = new_max
        scale = 1.0

    for t in range(n_steps):
        spec = specs[t]
        # 1. Self-discharge scaling by alpha = 1 - gamma
        if alpha != 1.0:
            scale *= alpha
            dom_l *= alpha
            dom_r *= alpha
            if scale < _RENORM_THRESHOLD:
                _renormalize()

        # 2. Shift by v_lo - D_t and add base stage cost at v_lo
        shift = spec.v_lo_kwh - demands_kwh[t]
        dom_l += shift
        dom_r += shift
        base_cost_terms.append(spec.base_cost_eur)

        # 3. Infimal convolution with PWL convex segments of G_t
        inv_scale = 1.0 / scale
        added_width_terms: list[float] = []
        for seg_w, seg_slope, is_q in spec.segments:
            if seg_w <= 0.0:
                continue
            seg_id = next_seg_id
            next_seg_id += 1
            norm_s = seg_slope * scale
            norm_w = seg_w * inv_scale
            slopes[seg_id] = norm_s
            widths[seg_id] = norm_w
            orig_widths[seg_id] = norm_w
            seg_meta[seg_id] = (t, seg_w, is_q)
            heapq.heappush(min_heap, (norm_s, seg_id))
            heapq.heappush(max_heap, (-norm_s, seg_id))
            added_width_terms.append(seg_w)
        dom_r += math.fsum(added_width_terms)

        # 4. Clamp to state bounds [s_min[t+1], s_max[t+1]]
        # Snap within _EPS_FEAS when float64 contractive fixed-point rounding places
        # dom_r slightly below s_min[t+1] (already validated feasible above).
        lo_t = s_min[t + 1]
        hi_t = s_max[t + 1]
        if lo_t > dom_r and lo_t - dom_r <= _EPS_FEAS:
            lo_t = dom_r
        if hi_t < dom_l and dom_l - hi_t <= _EPS_FEAS:
            hi_t = dom_l
        if hi_t < lo_t:
            hi_t = lo_t

        trim_left = lo_t - dom_l
        if trim_left > 0.0:
            rem = trim_left
            last_l_slope = -math.inf
            while rem > 0.0 and min_heap:
                norm_s, seg_id = min_heap[0]
                w_norm = widths.get(seg_id, 0.0)
                if w_norm <= 0.0:
                    heapq.heappop(min_heap)
                    continue
                real_w = w_norm * scale
                real_s = _safe_real_slope(norm_s, scale, inv_scale)
                if real_w <= rem:
                    base_cost_terms.append(norm_s * w_norm)
                    _credit_segment(seg_id, w_norm)
                    rem -= real_w
                    last_l_slope = real_s
                    widths[seg_id] = 0.0
                    heapq.heappop(min_heap)
                else:
                    take_norm = min(w_norm, rem * inv_scale)
                    base_cost_terms.append(norm_s * take_norm)
                    _credit_segment(seg_id, take_norm)
                    last_l_slope = real_s
                    widths[seg_id] = w_norm - take_norm
                    rem = 0.0
            m_l_minus[t] = last_l_slope
            dom_l = lo_t
        else:
            m_l_minus[t] = -math.inf

        if hi_t <= lo_t:
            # Point domain (remaining width == 0): drain every active segment so
            # no tiny decayed segment survives into the terminal negative-slope drain.
            last_r_slope = math.inf
            while max_heap:
                neg_norm_s, seg_id = heapq.heappop(max_heap)
                w_norm = widths.get(seg_id, 0.0)
                if w_norm <= 0.0:
                    continue
                last_r_slope = _safe_real_slope(-neg_norm_s, scale, inv_scale)
                widths[seg_id] = 0.0
            m_r_plus[t] = last_r_slope
            dom_r = hi_t
        else:
            trim_right = dom_r - hi_t
            if trim_right > 0.0:
                rem = trim_right
                last_r_slope = math.inf
                while rem > 0.0 and max_heap:
                    neg_norm_s, seg_id = max_heap[0]
                    w_norm = widths.get(seg_id, 0.0)
                    if w_norm <= 0.0:
                        heapq.heappop(max_heap)
                        continue
                    real_w = w_norm * scale
                    real_s = _safe_real_slope(-neg_norm_s, scale, inv_scale)
                    if real_w <= rem:
                        rem -= real_w
                        last_r_slope = real_s
                        widths[seg_id] = 0.0
                        heapq.heappop(max_heap)
                    else:
                        take_norm = min(w_norm, rem * inv_scale)
                        last_r_slope = real_s
                        widths[seg_id] = w_norm - take_norm
                        rem = 0.0
                m_r_plus[t] = last_r_slope
                dom_r = hi_t
            else:
                m_r_plus[t] = math.inf

    # Integrate all remaining negative-slope segments at terminal step T
    while min_heap:
        norm_s, seg_id = heapq.heappop(min_heap)
        w_norm = widths.get(seg_id, 0.0)
        if w_norm <= 0.0:
            continue
        if norm_s >= 0.0:
            break
        base_cost_terms.append(norm_s * w_norm)
        _credit_segment(seg_id, w_norm)
        widths[seg_id] = 0.0
    dp_optimal_cost = math.fsum(base_cost_terms)

    # Exact O(T) backward co-state pass for shadow prices:
    # mu_T = 0; lam_{t+1} = clip(mu_{t+1}, m_l_minus[t], m_r_plus[t]); mu_t = alpha * lam_{t+1}
    lam = [0.0] * n_steps
    mu_next = 0.0
    for t in range(n_steps - 1, -1, -1):
        lam_t = mu_next
        if lam_t < m_l_minus[t]:
            lam_t = m_l_minus[t]
        if lam_t > m_r_plus[t]:
            lam_t = m_r_plus[t]
        lam[t] = lam_t
        mu_next = alpha * lam_t

    # Exact O(T) forward primal rollout directly from segment usage (zero / alpha division!)
    soc_kwh = [0.0] * (n_steps + 1)
    soc_kwh[0] = s_init
    p_c_kw = [0.0] * n_steps
    q_kwh = [0.0] * n_steps
    p_imp_kw = [0.0] * n_steps
    p_exp_kw = [0.0] * n_steps
    r_l_kw = [0.0] * n_steps
    p_curt_kw = [0.0] * n_steps
    cost_terms: list[float] = []

    inv_energy_per_kw = 1.0 / (eta_c * dt_hours)
    for t in range(n_steps):
        spec = specs[t]
        u_star = max(
            spec.u_lo_kwh,
            min(spec.u_hi_kwh, spec.u_lo_kwh + math.fsum(u_used_terms[t])),
        )
        q_star = max(0.0, min(spec.q_max_kwh, math.fsum(q_used_terms[t])))
        pc = max(spec.p_c_lo_kw, min(spec.p_c_hi_kw, u_star * inv_energy_per_kw))
        p_imp, p_exp, r_l, p_curt = _recover_feeder_dispatch(spec, pc)

        s_next = alpha * soc_kwh[t] + (pc * eta_c * dt_hours) + q_star - demands_kwh[t]
        if s_next < s_min[t + 1] and s_min[t + 1] - s_next <= _EPS_FEAS:
            s_next = s_min[t + 1]
        elif s_next > s_max[t + 1] and s_next - s_max[t + 1] <= _EPS_FEAS:
            s_next = s_max[t + 1]

        soc_kwh[t + 1] = s_next
        p_c_kw[t] = pc
        q_kwh[t] = q_star
        p_imp_kw[t] = p_imp
        p_exp_kw[t] = p_exp
        r_l_kw[t] = r_l
        p_curt_kw[t] = p_curt

        cost_terms.append(
            dt_hours
            * (
                spec.pi_imp_eur_kwh * p_imp
                - spec.pi_exp_eur_kwh * p_exp
                + spec.c_dr_eur_kwh * r_l
            )
            + spec.c_short_eur_kwh * q_star
        )

    return _DispatchTrajectory(
        soc_kwh=soc_kwh,
        p_c_kw=p_c_kw,
        q_kwh=q_kwh,
        p_imp_kw=p_imp_kw,
        p_exp_kw=p_exp_kw,
        r_l_kw=r_l_kw,
        p_curt_kw=p_curt_kw,
        shadow_prices_eur_kwh=lam,
        total_cost_eur=math.fsum(cost_terms),
        dp_optimal_cost_eur=dp_optimal_cost,
    )


def _solve_greedy_baseline(
    specs: list[_FeederStepSpec],
    demands_kwh: list[float],
    s_min: list[float],
    s_max: list[float],
    s_init: float,
    alpha: float,
    eta_c: float,
    dt_hours: float,
) -> _DispatchTrajectory:
    """Immediate-charge greedy baseline under identical terminal & feeder feasibility.

    Guaranteed to be a feasible point of the exact same LP solved by
    ``_solve_joint_slope_trick_dp``, guaranteeing ``flexible_cost <= baseline_cost``.
    """
    n_steps = len(specs)
    e_lo, e_hi = _compute_feasibility_envelope(
        specs, demands_kwh, s_min, s_max, s_init, alpha
    )

    soc_kwh = [0.0] * (n_steps + 1)
    soc_kwh[0] = s_init
    p_c_kw = [0.0] * n_steps
    q_kwh = [0.0] * n_steps
    p_imp_kw = [0.0] * n_steps
    p_exp_kw = [0.0] * n_steps
    r_l_kw = [0.0] * n_steps
    p_curt_kw = [0.0] * n_steps
    cost_terms: list[float] = []

    energy_per_kw = eta_c * dt_hours
    inv_energy_per_kw = 1.0 / energy_per_kw

    for t in range(n_steps):
        spec = specs[t]
        s_curr = soc_kwh[t]
        v_req_lo = max(spec.v_lo_kwh, e_lo[t + 1] + demands_kwh[t] - alpha * s_curr)
        v_req_hi = min(spec.v_hi_kwh, e_hi[t + 1] + demands_kwh[t] - alpha * s_curr)
        if v_req_lo > v_req_hi:
            v_req_lo = 0.5 * (v_req_lo + v_req_hi)
            v_req_hi = v_req_lo

        # Max cabinet charging power without triggering voluntary lighting DR
        no_dr_headroom_kw = spec.p_imp_cap_kw + spec.pv_kw - spec.p_l_max_kw
        p_c_nodr = max(spec.p_c_lo_kw, min(spec.p_c_hi_kw, no_dr_headroom_kw))
        u_nodr = p_c_nodr * energy_per_kw

        if v_req_hi <= u_nodr:
            u_base = v_req_hi
            q_base = 0.0
        elif v_req_lo <= u_nodr:
            u_base = u_nodr
            q_base = 0.0
        elif v_req_lo <= spec.u_hi_kwh:
            u_base = v_req_lo
            q_base = 0.0
        else:
            u_base = spec.u_hi_kwh
            q_base = max(0.0, min(spec.q_max_kwh, v_req_lo - u_base))

        pc = max(spec.p_c_lo_kw, min(spec.p_c_hi_kw, u_base * inv_energy_per_kw))
        # Non-optimizing feeder balance: zero voluntary lighting DR; only curtail lights
        # if strictly required to satisfy feeder import cap.
        net_before_dr = spec.p_l_max_kw + pc - spec.pv_kw
        if net_before_dr > spec.p_imp_cap_kw:
            r_l = min(spec.r_l_max_kw, net_before_dr - spec.p_imp_cap_kw)
            p_imp = min(spec.p_imp_cap_kw, net_before_dr - r_l)
            p_exp = 0.0
            p_curt = 0.0
        elif net_before_dr >= 0.0:
            r_l = 0.0
            p_imp = net_before_dr
            p_exp = 0.0
            p_curt = 0.0
        else:
            r_l = 0.0
            p_imp = 0.0
            surplus = -net_before_dr
            p_exp = min(spec.p_exp_cap_kw, surplus)
            p_curt = min(spec.p_curt_max_kw, max(0.0, surplus - p_exp))

        s_next = alpha * s_curr + (pc * energy_per_kw) + q_base - demands_kwh[t]
        if s_next < s_min[t + 1] and s_min[t + 1] - s_next <= _EPS_FEAS:
            s_next = s_min[t + 1]
        elif s_next > s_max[t + 1] and s_next - s_max[t + 1] <= _EPS_FEAS:
            s_next = s_max[t + 1]

        soc_kwh[t + 1] = s_next
        p_c_kw[t] = pc
        q_kwh[t] = q_base
        p_imp_kw[t] = p_imp
        p_exp_kw[t] = p_exp
        r_l_kw[t] = r_l
        p_curt_kw[t] = p_curt

        cost_terms.append(
            dt_hours
            * (
                spec.pi_imp_eur_kwh * p_imp
                - spec.pi_exp_eur_kwh * p_exp
                + spec.c_dr_eur_kwh * r_l
            )
            + spec.c_short_eur_kwh * q_base
        )

    total_cost = math.fsum(cost_terms)
    return _DispatchTrajectory(
        soc_kwh=soc_kwh,
        p_c_kw=p_c_kw,
        q_kwh=q_kwh,
        p_imp_kw=p_imp_kw,
        p_exp_kw=p_exp_kw,
        r_l_kw=r_l_kw,
        p_curt_kw=p_curt_kw,
        shadow_prices_eur_kwh=[0.0] * n_steps,
        total_cost_eur=total_cost,
        dp_optimal_cost_eur=total_cost,
    )


# ---------------------------------------------------------------------------
# Cabinet parameter parser (shared by standalone & joint engines)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _CabinetConfig:
    num_bays: int
    pack_capacity_kwh: float
    max_energy_kwh: float
    energy_per_swap_kwh: float
    eta_c: float
    gamma_step: float
    alpha: float
    s_init: float
    s_min: list[float]
    s_max: list[float]
    p_c_cap_kw: list[float]
    demands_packs: list[float]
    demands_kwh: list[float]
    q_max_kwh: list[float]
    c_short_eur_kwh: float


def _parse_cabinet_config(
    cab: Mapping[str, Any],
    n_steps: int,
    dt_hours: float,
) -> _CabinetConfig:
    num_bays = _as_int(cab.get("num_bays", 24), "num_bays")
    if num_bays <= 0:
        raise ValueError("'num_bays' must be >= 1.")

    pack_cap = _as_float(cab.get("pack_capacity_kwh", 1.5), "pack_capacity_kwh")
    if pack_cap <= 0.0:
        raise ValueError("'pack_capacity_kwh' must be > 0.")

    slot_rate = _as_float(cab.get("slot_charge_rate_kw", 0.75), "slot_charge_rate_kw")
    if slot_rate < 0.0:
        raise ValueError("'slot_charge_rate_kw' must be >= 0.")

    max_slot_total = num_bays * slot_rate
    cab_feeder_series = _to_float_series(
        cab.get("cabinet_feeder_cap_kw"),
        n_steps,
        "cabinet_feeder_cap_kw",
        default=max_slot_total,
        min_value=0.0,
    )
    p_c_cap_kw = [min(c, max_slot_total) for c in cab_feeder_series]

    eta_c = _as_float(
        cab.get("charging_efficiency", _DEFAULT_CHARGING_EFFICIENCY),
        "charging_efficiency",
    )
    if not 0.0 < eta_c <= 1.0:
        raise ValueError("'charging_efficiency' must be in (0, 1].")

    gamma_hr = _as_float(
        cab.get("self_discharge_rate_per_hour", _DEFAULT_SELF_DISCHARGE_PER_HOUR),
        "self_discharge_rate_per_hour",
    )
    if gamma_hr < 0.0:
        raise ValueError("'self_discharge_rate_per_hour' must be >= 0.")
    gamma_step = gamma_hr * dt_hours
    if gamma_step >= 1.0:
        raise ValueError(
            f"Per-step self-discharge ({gamma_step}) must be < 1.0; reduce dt_hours or rate."
        )
    alpha = 1.0 - gamma_step

    ret_soc = _as_float(
        cab.get("returned_pack_soc_fraction", _DEFAULT_RETURNED_PACK_SOC_FRACTION),
        "returned_pack_soc_fraction",
    )
    if not 0.0 <= ret_soc < 1.0:
        raise ValueError("'returned_pack_soc_fraction' must be in [0, 1).")

    e_max = num_bays * pack_cap
    e_swap = pack_cap * (1.0 - ret_soc)

    demands_packs = _to_float_series(
        cab.get("swap_demand_packs"),
        n_steps,
        "swap_demand_packs",
        default=0.0,
        min_value=0.0,
    )
    demands_kwh = [d * e_swap for d in demands_packs]

    # Minimum ready-pack reserve SLA (converted to kWh state floor)
    if cab.get("min_reserve_packs_series") is not None:
        reserve_packs = _to_float_series(
            cab["min_reserve_packs_series"],
            n_steps,
            "min_reserve_packs_series",
            min_value=0.0,
        )
    else:
        reserve_packs = _to_float_series(
            cab.get("min_reserve_packs"),
            n_steps,
            "min_reserve_packs",
            default=0.0,
            min_value=0.0,
        )

    s_min = [0.0] * (n_steps + 1)
    s_max = [e_max] * (n_steps + 1)
    for t in range(n_steps):
        res_kwh = reserve_packs[t] * pack_cap
        if res_kwh > e_max + _EPS_FEAS:
            raise ValueError(
                f"Reserve SLA ({res_kwh:.4f} kWh) at step {t} exceeds "
                f"cabinet capacity ({e_max:.4f} kWh)."
            )
        s_min[t + 1] = min(e_max, res_kwh)

    # Initial inventory
    if cab.get("initial_soc_kwh") is not None:
        s_init = _as_float(cab["initial_soc_kwh"], "initial_soc_kwh")
    elif cab.get("initial_ready_packs") is not None:
        s_init = _as_float(cab["initial_ready_packs"], "initial_ready_packs") * pack_cap
    else:
        s_init = 0.5 * e_max
    if s_init < -_EPS_FEAS or s_init > e_max + _EPS_FEAS:
        raise ValueError(
            f"Initial cabinet energy ({s_init:.4f} kWh) must be in [0, {e_max:.4f}]."
        )
    s_init = max(0.0, min(e_max, s_init))
    s_min[0] = s_init
    s_max[0] = s_init

    # Terminal inventory bounds (optional: free, lower-bounded, or fixed)
    if cab.get("terminal_soc_min_kwh") is not None:
        term_min = _as_float(cab["terminal_soc_min_kwh"], "terminal_soc_min_kwh")
    elif cab.get("terminal_ready_packs_min") is not None:
        term_min = (
            _as_float(cab["terminal_ready_packs_min"], "terminal_ready_packs_min")
            * pack_cap
        )
    else:
        term_min = s_min[n_steps]

    if cab.get("terminal_soc_max_kwh") is not None:
        term_max = _as_float(cab["terminal_soc_max_kwh"], "terminal_soc_max_kwh")
    elif cab.get("terminal_ready_packs_max") is not None:
        term_max = (
            _as_float(cab["terminal_ready_packs_max"], "terminal_ready_packs_max")
            * pack_cap
        )
    else:
        term_max = e_max

    if term_min < -_EPS_FEAS or term_max > e_max + _EPS_FEAS:
        raise ValueError(
            f"Terminal bounds [{term_min:.4f}, {term_max:.4f}] kWh must lie "
            f"within [0, {e_max:.4f}]."
        )
    term_min = max(0.0, term_min)
    term_max = min(e_max, term_max)
    if term_min > term_max + _EPS_FEAS:
        raise ValueError(
            f"Terminal lower bound ({term_min:.4f}) exceeds upper bound ({term_max:.4f})."
        )
    if term_min > term_max:
        term_min = term_max
    s_min[n_steps] = term_min
    s_max[n_steps] = term_max

    allow_shortage = bool(cab.get("allow_shortage", True))
    if cab.get("shortage_penalty_eur_kwh") is not None:
        c_short_eur_kwh = _as_float(
            cab["shortage_penalty_eur_kwh"], "shortage_penalty_eur_kwh"
        )
    else:
        pen_per_pack = _as_float(
            cab.get(
                "shortage_penalty_eur_per_pack", _DEFAULT_SHORTAGE_PENALTY_EUR_PER_PACK
            ),
            "shortage_penalty_eur_per_pack",
        )
        c_short_eur_kwh = pen_per_pack / e_swap
    if c_short_eur_kwh < 0.0:
        raise ValueError("Shortage penalty must be >= 0.")

    q_max_kwh = list(demands_kwh) if allow_shortage else [0.0] * n_steps

    return _CabinetConfig(
        num_bays=num_bays,
        pack_capacity_kwh=pack_cap,
        max_energy_kwh=e_max,
        energy_per_swap_kwh=e_swap,
        eta_c=eta_c,
        gamma_step=gamma_step,
        alpha=alpha,
        s_init=s_init,
        s_min=s_min,
        s_max=s_max,
        p_c_cap_kw=p_c_cap_kw,
        demands_packs=demands_packs,
        demands_kwh=demands_kwh,
        q_max_kwh=q_max_kwh,
        c_short_eur_kwh=c_short_eur_kwh,
    )


def _infer_horizon_n_steps(
    inputs: Mapping[str, Any],
    sub_dicts: Sequence[Mapping[str, Any]],
) -> int:
    if inputs.get("n_steps") is not None:
        n_steps = _as_int(inputs["n_steps"], "n_steps")
        if n_steps <= 0:
            raise ValueError("'n_steps' must be >= 1.")
        return n_steps
    candidate_keys = (
        "import_price_eur_kwh",
        "swap_demand_packs",
        "pv_generation_kw",
        "is_dark",
        "solar_elevation_deg",
        "traffic_index",
        "imbalance_price_eur_kwh",
    )
    for container in (inputs, *sub_dicts):
        for key in candidate_keys:
            val = container.get(key)
            if isinstance(val, Sequence) and not isinstance(val, (str, bytes)):
                if len(val) == 0:
                    raise ValueError(f"'{key}' must not be empty.")
                return len(val)
    raise ValueError(
        "Unable to infer 'n_steps': provide 'n_steps' or at least one time series."
    )


# ---------------------------------------------------------------------------
# Pillar 2: Standalone Micro-Mobility Battery-Swap Cabinet Engine
# ---------------------------------------------------------------------------


def calculate_swap_cabinet_flexibility(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Optimize micro-mobility battery-swap cabinet charging via exact Slope Trick DP.

    Models charging bays, per-slot charge rate, cabinet feeder cap, rider swap demand
    (depleted packs returned at residual SoC), minimum ready-pack reserve SLA,
    optional shortage penalty, self-discharge (``gamma == 0`` and ``gamma > 0``), and
    negative/ToU wholesale prices. Compares the exact Slope Trick DP dispatch against
    an immediate-charge greedy baseline under identical terminal inventory feasibility
    bounds, guaranteeing ``flexible_cost_eur <= baseline_cost_eur``.

    Args:
        inputs: Dict of swap-cabinet configuration and market time series (units: kW,
            kWh, packs, EUR/kWh, kgCO2/kWh, hours).

    Returns:
        Dict with ``series`` (charging power, SoC, ready packs, shortage, shadow price)
        and ``kpis`` (baseline vs flexible costs, savings, peak shaving, CO2, SLA).
    """
    n_steps = _infer_horizon_n_steps(inputs, ())
    dt_hours = _as_float(inputs.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("'dt_hours' must be > 0.")

    import_prices = _to_float_series(
        inputs.get("import_price_eur_kwh"),
        n_steps,
        "import_price_eur_kwh",
        default=0.0,
    )
    co2_intensity = _to_float_series(
        inputs.get("co2_intensity_kg_per_kwh"),
        n_steps,
        "co2_intensity_kg_per_kwh",
        default=_DEFAULT_EMISSION_FACTOR_KG_KWH,
        min_value=0.0,
    )
    imbalance_prices = _to_float_series(
        inputs.get("imbalance_price_eur_kwh"),
        n_steps,
        "imbalance_price_eur_kwh",
        default=0.0,
    )
    include_imbalance = bool(inputs.get("include_imbalance_in_objective", False))
    eff_prices = (
        [import_prices[t] + imbalance_prices[t] for t in range(n_steps)]
        if include_imbalance
        else import_prices
    )

    cab = _parse_cabinet_config(inputs, n_steps, dt_hours)

    specs = [
        _build_feeder_step_spec(
            p_l_max_kw=0.0,
            r_l_max_kw=0.0,
            c_dr_eur_kwh=0.0,
            pv_kw=0.0,
            allow_pv_curtailment=True,
            p_imp_cap_kw=cab.p_c_cap_kw[t],
            p_exp_cap_kw=0.0,
            pi_imp_eur_kwh=eff_prices[t],
            pi_exp_eur_kwh=min(0.0, eff_prices[t]),
            p_c_cap_kw=cab.p_c_cap_kw[t],
            eta_c=cab.eta_c,
            dt_hours=dt_hours,
            q_max_kwh=cab.q_max_kwh[t],
            c_short_eur_kwh=cab.c_short_eur_kwh,
            step_idx=t,
        )
        for t in range(n_steps)
    ]

    flex = _solve_joint_slope_trick_dp(
        specs,
        cab.demands_kwh,
        cab.s_min,
        cab.s_max,
        cab.s_init,
        cab.alpha,
        cab.eta_c,
        dt_hours,
    )
    base = _solve_greedy_baseline(
        specs,
        cab.demands_kwh,
        cab.s_min,
        cab.s_max,
        cab.s_init,
        cab.alpha,
        cab.eta_c,
        dt_hours,
    )

    inv_pack = 1.0 / cab.pack_capacity_kwh
    inv_swap = 1.0 / cab.energy_per_swap_kwh
    base_ready = [s * inv_pack for s in base.soc_kwh]
    flex_ready = [s * inv_pack for s in flex.soc_kwh]
    base_short_packs = [q * inv_swap for q in base.q_kwh]
    flex_short_packs = [q * inv_swap for q in flex.q_kwh]

    total_demand_packs = math.fsum(cab.demands_packs)
    base_short_total = math.fsum(base_short_packs)
    flex_short_total = math.fsum(flex_short_packs)
    base_sla = (
        max(0.0, min(1.0, 1.0 - base_short_total / total_demand_packs))
        if total_demand_packs > 0.0
        else 1.0
    )
    flex_sla = (
        max(0.0, min(1.0, 1.0 - flex_short_total / total_demand_packs))
        if total_demand_packs > 0.0
        else 1.0
    )

    base_energy_kwh = math.fsum(p * dt_hours for p in base.p_c_kw)
    flex_energy_kwh = math.fsum(p * dt_hours for p in flex.p_c_kw)
    base_peak_kw = max(base.p_c_kw) if n_steps else 0.0
    flex_peak_kw = max(flex.p_c_kw) if n_steps else 0.0

    base_co2 = math.fsum(
        base.p_c_kw[t] * dt_hours * co2_intensity[t] for t in range(n_steps)
    )
    flex_co2 = math.fsum(
        flex.p_c_kw[t] * dt_hours * co2_intensity[t] for t in range(n_steps)
    )

    base_imb = math.fsum(
        base.p_c_kw[t] * dt_hours * imbalance_prices[t] for t in range(n_steps)
    )
    flex_imb = math.fsum(
        flex.p_c_kw[t] * dt_hours * imbalance_prices[t] for t in range(n_steps)
    )

    return {
        "series": {
            "baseline_charge_kw": base.p_c_kw,
            "flexible_charge_kw": flex.p_c_kw,
            "baseline_soc_kwh": base.soc_kwh,
            "flexible_soc_kwh": flex.soc_kwh,
            "baseline_ready_packs": base_ready,
            "flexible_ready_packs": flex_ready,
            "baseline_shortage_packs": base_short_packs,
            "flexible_shortage_packs": flex_short_packs,
            "shadow_price_eur_kwh": flex.shadow_prices_eur_kwh,
        },
        "kpis": {
            "baseline_cost_eur": base.total_cost_eur,
            "flexible_cost_eur": flex.total_cost_eur,
            "dp_optimal_cost_eur": flex.dp_optimal_cost_eur,
            "cost_savings_eur": base.total_cost_eur - flex.total_cost_eur,
            "baseline_energy_kwh": base_energy_kwh,
            "flexible_energy_kwh": flex_energy_kwh,
            "baseline_peak_kw": base_peak_kw,
            "flexible_peak_kw": flex_peak_kw,
            "peak_shaving_kw": base_peak_kw - flex_peak_kw,
            "baseline_co2_kg": base_co2,
            "flexible_co2_kg": flex_co2,
            "co2_savings_kg": base_co2 - flex_co2,
            "baseline_imbalance_cost_eur": base_imb,
            "flexible_imbalance_cost_eur": flex_imb,
            "imbalance_savings_eur": base_imb - flex_imb,
            "total_swap_demand_packs": total_demand_packs,
            "baseline_shortage_packs_total": base_short_total,
            "flexible_shortage_packs_total": flex_short_total,
            "baseline_sla_fulfillment_rate": base_sla,
            "flexible_sla_fulfillment_rate": flex_sla,
            "baseline_terminal_soc_kwh": base.soc_kwh[-1],
            "terminal_soc_kwh": flex.soc_kwh[-1],
        },
    }


# ---------------------------------------------------------------------------
# Pillar 3: Co-Optimized Municipal Feeder Envelope & Baseline-Delta Engine
# ---------------------------------------------------------------------------


def calculate_urban_public_flexibility(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Co-optimize EN 13201 street lighting and battery-swap cabinets on a shared feeder.

    Couples adaptive/DR street-lighting feeders, micro-mobility battery-swap cabinets,
    and optional local PV/street-pole solar under a shared municipal feeder import and
    export cap, solving the exact joint dispatch via multi-segment Slope Trick DP.

    Args:
        inputs: Dict containing:
            - ``dt_hours`` (float, optional): Timestep duration [h], default 1.0.
            - ``import_price_eur_kwh`` (float or sequence): Grid import price [EUR/kWh].
            - ``co2_intensity_kg_per_kwh`` (float or sequence, optional): Grid carbon
              intensity [kgCO2/kWh], default 0.389.
            - ``imbalance_price_eur_kwh`` (float or sequence, optional): System
              imbalance settlement tariff [EUR/kWh], default 0.0.
            - ``include_imbalance_in_objective`` (bool, optional): Include imbalance
              price directly in LP/DP dispatch objective, default False.
            - ``street_lighting`` (dict, optional): Parameters for EN 13201 lighting.
            - ``swap_cabinet`` (dict): Parameters for battery-swap cabinet fleet.
            - ``feeder`` (dict, optional): Shared municipal feeder limits & local PV
              (``import_cap_kw``, ``export_cap_kw``, ``pv_generation_kw``,
              ``export_price_eur_kwh``, ``allow_pv_curtailment``).

    Returns:
        Dict with ``series``, ``kpis``, ``lighting_summary``, and ``cabinet_summary``.
    """
    lighting_in = inputs.get("street_lighting")
    if lighting_in is not None and not isinstance(lighting_in, Mapping):
        raise ValueError("'street_lighting' must be a dict if provided.")
    lighting_cfg: Mapping[str, Any] = lighting_in if lighting_in is not None else {}

    cabinet_in = inputs.get("swap_cabinet")
    if not isinstance(cabinet_in, Mapping):
        raise ValueError("'swap_cabinet' dict is required.")

    feeder_in = inputs.get("feeder")
    if feeder_in is not None and not isinstance(feeder_in, Mapping):
        raise ValueError("'feeder' must be a dict if provided.")
    feeder_cfg: Mapping[str, Any] = feeder_in if feeder_in is not None else {}

    n_steps = _infer_horizon_n_steps(inputs, (lighting_cfg, cabinet_in, feeder_cfg))
    dt_hours = _as_float(inputs.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("'dt_hours' must be > 0.")

    import_prices = _to_float_series(
        inputs.get("import_price_eur_kwh"),
        n_steps,
        "import_price_eur_kwh",
        default=0.0,
    )
    co2_intensity = _to_float_series(
        inputs.get("co2_intensity_kg_per_kwh"),
        n_steps,
        "co2_intensity_kg_per_kwh",
        default=_DEFAULT_EMISSION_FACTOR_KG_KWH,
        min_value=0.0,
    )
    imbalance_prices = _to_float_series(
        inputs.get("imbalance_price_eur_kwh"),
        n_steps,
        "imbalance_price_eur_kwh",
        default=0.0,
    )
    include_imbalance = bool(inputs.get("include_imbalance_in_objective", False))

    # Prepare street-lighting envelope
    light_env = _prepare_lighting_envelope(
        lighting_cfg, n_steps, dt_hours, import_prices, co2_intensity
    )
    # Prepare battery-swap cabinet config
    cab = _parse_cabinet_config(cabinet_in, n_steps, dt_hours)

    # Prepare shared municipal feeder & local PV
    pv_kw = _to_float_series(
        feeder_cfg.get("pv_generation_kw"),
        n_steps,
        "pv_generation_kw",
        default=0.0,
        min_value=0.0,
    )
    allow_pv_curt = bool(feeder_cfg.get("allow_pv_curtailment", True))

    default_imp_cap = max(
        (light_env["baseline_power_kw"][t] + cab.p_c_cap_kw[t] for t in range(n_steps)),
        default=0.0,
    )
    imp_cap_kw = _to_float_series(
        feeder_cfg.get("import_cap_kw"),
        n_steps,
        "import_cap_kw",
        default=default_imp_cap,
        min_value=0.0,
    )
    if feeder_cfg.get("export_cap_kw") is not None:
        exp_cap_kw = _to_float_series(
            feeder_cfg["export_cap_kw"],
            n_steps,
            "export_cap_kw",
            min_value=0.0,
        )
    else:
        exp_cap_kw = list(imp_cap_kw)

    if feeder_cfg.get("export_price_eur_kwh") is not None:
        export_prices = _to_float_series(
            feeder_cfg["export_price_eur_kwh"],
            n_steps,
            "export_price_eur_kwh",
        )
    else:
        export_prices = [min(0.0, import_prices[t]) for t in range(n_steps)]

    eff_imp_prices = (
        [import_prices[t] + imbalance_prices[t] for t in range(n_steps)]
        if include_imbalance
        else import_prices
    )
    eff_exp_prices = (
        [export_prices[t] + imbalance_prices[t] for t in range(n_steps)]
        if include_imbalance
        else export_prices
    )

    # Build exact per-step projected municipal feeder specifications
    specs = [
        _build_feeder_step_spec(
            p_l_max_kw=light_env["adaptive_power_kw"][t],
            r_l_max_kw=light_env["dr_headroom_kw"][t],
            c_dr_eur_kwh=light_env["dr_disutility_eur_kwh"][t],
            pv_kw=pv_kw[t],
            allow_pv_curtailment=allow_pv_curt,
            p_imp_cap_kw=imp_cap_kw[t],
            p_exp_cap_kw=exp_cap_kw[t],
            pi_imp_eur_kwh=eff_imp_prices[t],
            pi_exp_eur_kwh=eff_exp_prices[t],
            p_c_cap_kw=cab.p_c_cap_kw[t],
            eta_c=cab.eta_c,
            dt_hours=dt_hours,
            q_max_kwh=cab.q_max_kwh[t],
            c_short_eur_kwh=cab.c_short_eur_kwh,
            step_idx=t,
        )
        for t in range(n_steps)
    ]

    flex = _solve_joint_slope_trick_dp(
        specs,
        cab.demands_kwh,
        cab.s_min,
        cab.s_max,
        cab.s_init,
        cab.alpha,
        cab.eta_c,
        dt_hours,
    )
    base = _solve_greedy_baseline(
        specs,
        cab.demands_kwh,
        cab.s_min,
        cab.s_max,
        cab.s_init,
        cab.alpha,
        cab.eta_c,
        dt_hours,
    )

    # Reconstruct co-optimized lighting power & dimming levels (strictly EN 13201 safe)
    lighting_flex_kw = [
        light_env["adaptive_power_kw"][t] - flex.r_l_kw[t] for t in range(n_steps)
    ]
    lighting_flex_dim: list[float] = []
    n_lum: int = light_env["num_luminaires"]
    for t in range(n_steps):
        if not light_env["is_dark"][t] or n_lum == 0:
            lighting_flex_dim.append(0.0)
        elif flex.r_l_kw[t] <= _EPS_WIDTH:
            lighting_flex_dim.append(light_env["adaptive_dim"][t])
        else:
            p_lum_w = lighting_flex_kw[t] * 1000.0 / n_lum
            inv_d = _invert_led_driver_power_w(
                p_lum_w,
                light_env["rated_power_w"],
                light_env["standby_power_w"],
                light_env["core_loss_fraction"],
                light_env["droop_quadratic_coeff"],
            )
            clamped_d = max(
                light_env["min_dr_dim"][t],
                min(light_env["adaptive_dim"][t], inv_d),
            )
            lighting_flex_dim.append(clamped_d)

    lighting_summary = _summarize_lighting_kpis(
        is_dark=light_env["is_dark"],
        safety_floor_dim=light_env["safety_floor_dim"],
        baseline_kw=light_env["baseline_power_kw"],
        adaptive_kw=light_env["adaptive_power_kw"],
        flexible_kw=lighting_flex_kw,
        flexible_dim=lighting_flex_dim,
        import_prices=eff_imp_prices,
        co2_intensity=co2_intensity,
        dt_hours=dt_hours,
    )

    # Evaluate uncontrolled municipal baseline (fixed 100% dusk-to-dawn lighting +
    # greedy immediate-charge cabinet) for full municipal delta reporting
    uncontrolled_imp_kw: list[float] = []
    uncontrolled_exp_kw: list[float] = []
    uncontrolled_cost_terms: list[float] = []
    for t in range(n_steps):
        net_unc = light_env["baseline_power_kw"][t] + base.p_c_kw[t] - pv_kw[t]
        if net_unc >= 0.0:
            u_imp = net_unc
            u_exp = 0.0
        else:
            u_imp = 0.0
            u_exp = min(exp_cap_kw[t], -net_unc)
        uncontrolled_imp_kw.append(u_imp)
        uncontrolled_exp_kw.append(u_exp)
        uncontrolled_cost_terms.append(
            dt_hours * (eff_imp_prices[t] * u_imp - eff_exp_prices[t] * u_exp)
            + cab.c_short_eur_kwh * base.q_kwh[t]
        )
    uncontrolled_cost_eur = math.fsum(uncontrolled_cost_terms)

    # Cabinet & municipal KPIs
    inv_pack = 1.0 / cab.pack_capacity_kwh
    inv_swap = 1.0 / cab.energy_per_swap_kwh
    base_short_packs = [q * inv_swap for q in base.q_kwh]
    flex_short_packs = [q * inv_swap for q in flex.q_kwh]
    total_demand_packs = math.fsum(cab.demands_packs)
    base_short_total = math.fsum(base_short_packs)
    flex_short_total = math.fsum(flex_short_packs)
    base_sla = (
        max(0.0, min(1.0, 1.0 - base_short_total / total_demand_packs))
        if total_demand_packs > 0.0
        else 1.0
    )
    flex_sla = (
        max(0.0, min(1.0, 1.0 - flex_short_total / total_demand_packs))
        if total_demand_packs > 0.0
        else 1.0
    )

    base_peak_imp = max(base.p_imp_kw) if n_steps else 0.0
    flex_peak_imp = max(flex.p_imp_kw) if n_steps else 0.0
    unc_peak_imp = max(uncontrolled_imp_kw) if n_steps else 0.0

    base_co2 = math.fsum(
        base.p_imp_kw[t] * dt_hours * co2_intensity[t] for t in range(n_steps)
    )
    flex_co2 = math.fsum(
        flex.p_imp_kw[t] * dt_hours * co2_intensity[t] for t in range(n_steps)
    )
    unc_co2 = math.fsum(
        uncontrolled_imp_kw[t] * dt_hours * co2_intensity[t] for t in range(n_steps)
    )

    base_imb = math.fsum(
        (base.p_imp_kw[t] - base.p_exp_kw[t]) * dt_hours * imbalance_prices[t]
        for t in range(n_steps)
    )
    flex_imb = math.fsum(
        (flex.p_imp_kw[t] - flex.p_exp_kw[t]) * dt_hours * imbalance_prices[t]
        for t in range(n_steps)
    )

    cap_compliant_steps = 0
    for t in range(n_steps):
        if flex.p_imp_kw[t] <= imp_cap_kw[t] + _EPS_FEAS:
            cap_compliant_steps += 1
    feeder_cap_compliance = (cap_compliant_steps / n_steps) if n_steps > 0 else 1.0

    total_pv_kwh = math.fsum(p * dt_hours for p in pv_kw)
    pv_curt_kwh = math.fsum(p * dt_hours for p in flex.p_curt_kw)
    pv_exp_kwh = math.fsum(p * dt_hours for p in flex.p_exp_kw)
    if total_pv_kwh > 0.0:
        pv_self_consumed = max(0.0, total_pv_kwh - pv_curt_kwh - pv_exp_kwh)
        pv_self_consumption_rate = min(1.0, pv_self_consumed / total_pv_kwh)
    else:
        pv_self_consumption_rate = 1.0

    cabinet_summary = {
        "baseline_charge_energy_kwh": math.fsum(p * dt_hours for p in base.p_c_kw),
        "flexible_charge_energy_kwh": math.fsum(p * dt_hours for p in flex.p_c_kw),
        "baseline_peak_charge_kw": max(base.p_c_kw) if n_steps else 0.0,
        "flexible_peak_charge_kw": max(flex.p_c_kw) if n_steps else 0.0,
        "total_swap_demand_packs": total_demand_packs,
        "baseline_shortage_packs_total": base_short_total,
        "flexible_shortage_packs_total": flex_short_total,
        "baseline_sla_fulfillment_rate": base_sla,
        "flexible_sla_fulfillment_rate": flex_sla,
        "baseline_terminal_soc_kwh": base.soc_kwh[-1],
        "terminal_soc_kwh": flex.soc_kwh[-1],
    }

    return {
        "series": {
            "is_dark": light_env["is_dark"],
            "lighting_active_class": light_env["active_class"],
            "lighting_baseline_kw": light_env["baseline_power_kw"],
            "lighting_adaptive_kw": light_env["adaptive_power_kw"],
            "lighting_flexible_kw": lighting_flex_kw,
            "lighting_safety_floor_dim": light_env["safety_floor_dim"],
            "lighting_flexible_dim": lighting_flex_dim,
            "lighting_dr_curtailment_kw": flex.r_l_kw,
            "cabinet_baseline_charge_kw": base.p_c_kw,
            "cabinet_flexible_charge_kw": flex.p_c_kw,
            "cabinet_baseline_soc_kwh": base.soc_kwh,
            "cabinet_flexible_soc_kwh": flex.soc_kwh,
            "cabinet_baseline_ready_packs": [s * inv_pack for s in base.soc_kwh],
            "cabinet_flexible_ready_packs": [s * inv_pack for s in flex.soc_kwh],
            "cabinet_baseline_shortage_packs": base_short_packs,
            "cabinet_flexible_shortage_packs": flex_short_packs,
            "pv_generation_kw": pv_kw,
            "pv_curtailment_kw": flex.p_curt_kw,
            "feeder_baseline_import_kw": base.p_imp_kw,
            "feeder_flexible_import_kw": flex.p_imp_kw,
            "feeder_baseline_export_kw": base.p_exp_kw,
            "feeder_flexible_export_kw": flex.p_exp_kw,
            "feeder_uncontrolled_import_kw": uncontrolled_imp_kw,
            "shadow_price_eur_kwh": flex.shadow_prices_eur_kwh,
        },
        "kpis": {
            "baseline_cost_eur": base.total_cost_eur,
            "flexible_cost_eur": flex.total_cost_eur,
            "dp_optimal_cost_eur": flex.dp_optimal_cost_eur,
            "cost_savings_eur": base.total_cost_eur - flex.total_cost_eur,
            "uncontrolled_baseline_cost_eur": uncontrolled_cost_eur,
            "total_municipal_cost_savings_eur": (
                uncontrolled_cost_eur - flex.total_cost_eur
            ),
            "lighting_energy_savings_kwh": lighting_summary["total_energy_savings_kwh"],
            "lighting_peak_reduction_kw": lighting_summary["peak_reduction_kw"],
            "lighting_cost_savings_eur": lighting_summary["cost_savings_eur"],
            "lighting_co2_savings_kg": lighting_summary["co2_savings_kg"],
            "baseline_peak_import_kw": base_peak_imp,
            "flexible_peak_import_kw": flex_peak_imp,
            "peak_demand_shaving_kw": base_peak_imp - flex_peak_imp,
            "uncontrolled_peak_import_kw": unc_peak_imp,
            "total_municipal_peak_shaving_kw": unc_peak_imp - flex_peak_imp,
            "baseline_co2_kg": base_co2,
            "flexible_co2_kg": flex_co2,
            "co2_savings_kg": base_co2 - flex_co2,
            "uncontrolled_co2_kg": unc_co2,
            "total_municipal_co2_savings_kg": unc_co2 - flex_co2,
            "baseline_imbalance_cost_eur": base_imb,
            "flexible_imbalance_cost_eur": flex_imb,
            "imbalance_savings_eur": base_imb - flex_imb,
            "total_swap_demand_packs": total_demand_packs,
            "baseline_sla_fulfillment_rate": base_sla,
            "flexible_sla_fulfillment_rate": flex_sla,
            "en13201_safety_compliance_rate": lighting_summary[
                "en13201_safety_compliance_rate"
            ],
            "feeder_import_cap_compliance_rate": feeder_cap_compliance,
            "pv_generation_kwh": total_pv_kwh,
            "pv_curtailment_kwh": pv_curt_kwh,
            "pv_self_consumption_rate": pv_self_consumption_rate,
        },
        "lighting_summary": lighting_summary,
        "cabinet_summary": cabinet_summary,
    }
