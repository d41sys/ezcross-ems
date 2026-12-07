"""Multi-energy sector-coupling physics and ISO 15118-20 / EN 14511-14825 flexibility engine.

Pure, deterministic, stdlib-only calculation module implementing five standard-grounded
physical models for coupled electricity, thermal, and hydrogen districts:

1. **EN 14511 / EN 14825 Heat Pump Thermodynamics** (``compute_heat_pump_cop``,
   ``compute_seasonal_cop``): Carnot and Lorentz (logarithmic-mean temperature glide)
   COP bounds, quality grade scaling, EN 14825 cycling part-load degradation, and
   bin-weighted SCOP with bivalent electric backup.
2. **Sensible Thermal Storage Tank** (``simulate_thermal_storage``): Water/fluid
   sensible heat capacity, ambient standby heat loss (``UA * dT``), power & temperature
   bounds, exact discrete-time energy balance closure, and thermal flexibility headroom.
3. **CHP Cogeneration & P2X Electrolyser + H2 Buffer** (``simulate_chp_unit``,
   ``simulate_p2x_electrolyser``): Coupled electrical/thermal efficiencies with
   ``eta_el + eta_th <= 1.0``, turndown enforcement, power-to-heat ratio, P2X hydrogen
   conversion at ``LHV_H2 = 33.33 kWh/kg``, and exact H2 tank mass conservation.
4. **ISO 15118-20 & OCPP 2.0.1 EV Smart Charging / V2G**
   (``evaluate_ev_charging_sessions``): Per-session temporal laxity and deadline
   infeasibility detection, ISO 15118-20 ramp-rate limiting, OCPP 2.0.1
   ``ChargingSchedule`` power-limit clipping, ``WARNING_EVPowerProfileViolation``
   detection, and ADR 0001 V1G/V2G flexibility envelopes.
5. **Unified Multi-Energy Cross-Carrier Coordinator**
   (``evaluate_sector_coupling_flexibility``): Coupled PV, BESS, heat pump, sensible
   thermal storage, CHP, P2X, and EV simulation with carrier balances, conservation
   receipts, and grid-centric ADR 0001 ``flex_up_kw`` / ``flex_down_kw`` envelopes.

Sign conventions (ADR 0001 — Grid-Centric Flexibility Directionality):
    - ``flex_up_kw >= 0``: Increase net electricity injection into the grid or decrease
      net withdrawal (BESS discharge, CHP ramp-up, HP/P2X load reduction, EV charging
      throttling or V2G discharge).
    - ``flex_down_kw >= 0``: Decrease net electricity injection or increase net
      withdrawal (BESS charge, PV curtailment, CHP ramp-down, HP/P2X load increase,
      EV charging acceleration).

All public functions are side-effect free (no DB, network, or filesystem I/O) and
validate all numeric inputs strictly to guarantee zero ``NaN`` / ``Inf`` leakage.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Physical & standard default constants
# ---------------------------------------------------------------------------
_KELVIN_OFFSET: float = 273.15
_ABSOLUTE_ZERO_C: float = -273.15
_DEFAULT_QUALITY_GRADE: float = 0.45
_DEFAULT_DEGRADATION_COEFF: float = 0.25  # EN 14825 default C_d
_DEFAULT_COP_MIN: float = 1.0
_DEFAULT_COP_MAX: float = 8.0
_DEFAULT_WATER_CP_KJ_PER_KG_K: float = 4.186
_DEFAULT_WATER_DENSITY_KG_PER_L: float = 1.0
_H2_LHV_KWH_PER_KG: float = 33.33
_CONSERVATION_TOL: float = 1e-9
_EPS: float = 1e-12


# ---------------------------------------------------------------------------
# Strict input validation helpers (stdlib-only, zero NaN/Inf)
# ---------------------------------------------------------------------------
def _require_finite_float(value: Any, name: str) -> float:
    """Validate that ``value`` is a finite real number (rejecting bool, NaN, Inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _get_float(
    params: Mapping[str, Any],
    key: str,
    *,
    default: float | None = None,
) -> float:
    """Extract and validate a finite float from ``params``."""
    if key not in params or params[key] is None:
        if default is None:
            raise ValueError(f"Missing required parameter: '{key}'")
        return _require_finite_float(default, key)
    return _require_finite_float(params[key], key)


def _get_optional_float(params: Mapping[str, Any], key: str) -> float | None:
    """Extract an optional finite float from ``params``."""
    if key not in params or params[key] is None:
        return None
    return _require_finite_float(params[key], key)


def _get_int(
    params: Mapping[str, Any],
    key: str,
    *,
    default: int | None = None,
) -> int:
    """Extract and validate an integer (rejecting bool and non-integral floats)."""
    if key not in params or params[key] is None:
        if default is None:
            raise ValueError(f"Missing required parameter: '{key}'")
        val: Any = default
    else:
        val = params[key]
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{key} must be an integer, got {type(val).__name__}")
    return val


def _get_bool(params: Mapping[str, Any], key: str, *, default: bool) -> bool:
    """Extract and validate a boolean from ``params``."""
    if key not in params or params[key] is None:
        return default
    val = params[key]
    if not isinstance(val, bool):
        raise ValueError(f"{key} must be a bool, got {type(val).__name__}")
    return val


def _require_positive(value: float, name: str) -> float:
    """Require ``value > 0``."""
    if value <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value}")
    return value


def _require_non_negative(value: float, name: str) -> float:
    """Require ``value >= 0``."""
    if value < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value}")
    return value


def _require_unit_interval(
    value: float,
    name: str,
    *,
    allow_zero: bool = True,
    allow_one: bool = True,
) -> float:
    """Require ``value`` within ``[0, 1]`` (with optional open bounds)."""
    low_ok = value >= 0.0 if allow_zero else value > 0.0
    high_ok = value <= 1.0 if allow_one else value < 1.0
    if not (low_ok and high_ok):
        lb = "[" if allow_zero else "("
        rb = "]" if allow_one else ")"
        raise ValueError(f"{name} must be in {lb}0, 1{rb}, got {value}")
    return value


def _require_temp_c(value: float, name: str) -> float:
    """Require temperature strictly above absolute zero (-273.15 °C)."""
    if value <= _ABSOLUTE_ZERO_C:
        raise ValueError(
            f"{name} must be strictly above absolute zero ({_ABSOLUTE_ZERO_C} °C), got {value}"
        )
    return value


def _get_float_series(
    params: Mapping[str, Any],
    key: str,
    *,
    expected_length: int | None = None,
    non_negative: bool = False,
    allow_scalar: bool = False,
    default_scalar: float | None = None,
) -> list[float]:
    """Extract and validate a sequence of finite floats (optionally broadcasting a scalar)."""
    if key not in params or params[key] is None:
        if default_scalar is not None and expected_length is not None:
            val = _require_finite_float(default_scalar, key)
            if non_negative:
                _require_non_negative(val, key)
            return [val] * expected_length
        raise ValueError(f"Missing required series parameter: '{key}'")

    raw = params[key]
    if allow_scalar and not isinstance(raw, (list, tuple)):
        if expected_length is None:
            raise ValueError(f"{key} scalar broadcast requires expected_length")
        val = _require_finite_float(raw, key)
        if non_negative:
            _require_non_negative(val, key)
        return [val] * expected_length

    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ValueError(
            f"{key} must be a sequence of numbers, got {type(raw).__name__}"
        )

    series: list[float] = []
    for idx, item in enumerate(raw):
        val = _require_finite_float(item, f"{key}[{idx}]")
        if non_negative:
            _require_non_negative(val, f"{key}[{idx}]")
        series.append(val)

    if expected_length is not None and len(series) != expected_length:
        raise ValueError(
            f"{key} length must equal {expected_length}, got {len(series)}"
        )
    return series


def _log_mean_temp_k(temp_a_k: float, temp_b_k: float) -> float:
    """Compute logarithmic mean temperature ``(T_a - T_b) / ln(T_a / T_b)`` in Kelvin."""
    if abs(temp_a_k - temp_b_k) < 1e-9:
        return 0.5 * (temp_a_k + temp_b_k)
    return (temp_a_k - temp_b_k) / math.log(temp_a_k / temp_b_k)


def _clamp(value: float, low: float, high: float) -> float:
    """Clamp ``value`` to ``[low, high]``."""
    return max(low, min(high, value))


# ---------------------------------------------------------------------------
# 1. EN 14511 / EN 14825 Heat Pump Thermodynamics
# ---------------------------------------------------------------------------
def compute_heat_pump_cop(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute heat pump COP under EN 14511 / EN 14825 with Carnot & Lorentz bounds.

    Thermodynamic upper bounds:
        - Carnot COP: ``COP_Carnot = T_sink_K / (T_sink_K - T_source_K)``
        - Lorentz COP (gliding source/sink streams using logarithmic mean temperatures
          ``T_lm = (T_in - T_out) / ln(T_in / T_out)``):
          ``COP_Lorentz = T_lm_sink / (T_lm_sink - T_lm_source)``

    Part-load degradation (EN 14825:2018 cycling model):
        With capacity ratio ``CR in (0, 1]`` and degradation coefficient
        ``C_d in [0, 1]`` (EN 14825 default ``0.25``), average electrical input is
        ``P_el,pl = P_el,fl * (CR + C_d * (1 - CR))``, giving the part-load factor:
        ``f_pl = CR / (C_d * (1 - CR) + CR)`` in ``(0, 1]``.
        At full load (``CR = 1``) or zero degradation (``C_d = 0``), ``f_pl = 1.0``.

    The resulting COP is clamped to ``[cop_min, cop_max]`` and strictly capped so that
    ``cop <= cop_thermodynamic_ceiling`` whenever temperature lift is positive.

    Args:
        params: Input dictionary with keys:
            - ``source_temp_c`` (float, required): Evaporator source inlet temp (°C).
            - ``sink_temp_c`` (float, required): Condenser sink supply temp (°C).
            - ``source_out_temp_c`` (float | None): Evaporator outlet temp (°C) for Lorentz glide.
            - ``sink_in_temp_c`` (float | None): Condenser return temp (°C) for Lorentz glide.
            - ``quality_grade`` (float, default 0.45): Carnot/Lorentz quality factor in ``(0, 1]``.
            - ``part_load_ratio`` (float, default 1.0): Capacity ratio ``CR`` in ``(0, 1]``.
            - ``degradation_coeff`` (float, default 0.25): EN 14825 ``C_d`` in ``[0, 1]``.
            - ``cop_min`` (float, default 1.0): Lower COP clamp (> 0).
            - ``cop_max`` (float, default 8.0): Upper COP clamp (>= cop_min).

    Returns:
        Dictionary with ``cop``, ``cop_full_load``, ``cop_carnot``, ``cop_lorentz``,
        ``thermodynamic_ceiling``, ``part_load_factor``, ``lift_k``, ``lorentz_lift_k``,
        ``uses_lorentz``, and ``zero_or_negative_lift``.
    """
    source_temp_c = _require_temp_c(
        _get_float(params, "source_temp_c"), "source_temp_c"
    )
    sink_temp_c = _require_temp_c(_get_float(params, "sink_temp_c"), "sink_temp_c")
    source_out_temp_c = _get_optional_float(params, "source_out_temp_c")
    sink_in_temp_c = _get_optional_float(params, "sink_in_temp_c")

    if source_out_temp_c is not None:
        _require_temp_c(source_out_temp_c, "source_out_temp_c")
    if sink_in_temp_c is not None:
        _require_temp_c(sink_in_temp_c, "sink_in_temp_c")

    quality_grade = _require_unit_interval(
        _get_float(params, "quality_grade", default=_DEFAULT_QUALITY_GRADE),
        "quality_grade",
        allow_zero=False,
        allow_one=True,
    )
    part_load_ratio = _require_unit_interval(
        _get_float(params, "part_load_ratio", default=1.0),
        "part_load_ratio",
        allow_zero=False,
        allow_one=True,
    )
    degradation_coeff = _require_unit_interval(
        _get_float(params, "degradation_coeff", default=_DEFAULT_DEGRADATION_COEFF),
        "degradation_coeff",
        allow_zero=True,
        allow_one=True,
    )
    cop_min = _require_positive(
        _get_float(params, "cop_min", default=_DEFAULT_COP_MIN),
        "cop_min",
    )
    cop_max = _require_positive(
        _get_float(params, "cop_max", default=_DEFAULT_COP_MAX),
        "cop_max",
    )
    if cop_max < cop_min:
        raise ValueError(f"cop_max ({cop_max}) must be >= cop_min ({cop_min})")

    t_source_k = source_temp_c + _KELVIN_OFFSET
    t_sink_k = sink_temp_c + _KELVIN_OFFSET
    carnot_lift_k = t_sink_k - t_source_k
    cop_carnot: float | None = t_sink_k / carnot_lift_k if carnot_lift_k > 0.0 else None

    uses_lorentz = source_out_temp_c is not None or sink_in_temp_c is not None
    t_source_out_k = (
        source_out_temp_c + _KELVIN_OFFSET
        if source_out_temp_c is not None
        else t_source_k
    )
    t_sink_in_k = (
        sink_in_temp_c + _KELVIN_OFFSET if sink_in_temp_c is not None else t_sink_k
    )
    t_lm_source_k = _log_mean_temp_k(t_source_k, t_source_out_k)
    t_lm_sink_k = _log_mean_temp_k(t_sink_k, t_sink_in_k)
    lorentz_lift_k = t_lm_sink_k - t_lm_source_k
    cop_lorentz: float | None = (
        t_lm_sink_k / lorentz_lift_k if lorentz_lift_k > 0.0 else None
    )

    # EN 14825 cycling part-load factor: f_pl = CR / (C_d * (1 - CR) + CR)
    part_load_factor = part_load_ratio / (
        degradation_coeff * (1.0 - part_load_ratio) + part_load_ratio
    )

    active_ceiling = cop_lorentz if uses_lorentz else cop_carnot
    zero_or_negative_lift = active_ceiling is None

    if active_ceiling is None:
        cop_full_load = cop_max
        cop_unclamped = cop_max * part_load_factor
        cop = _clamp(cop_unclamped, cop_min, cop_max)
    else:
        cop_full_load_raw = quality_grade * active_ceiling
        cop_full_load = min(_clamp(cop_full_load_raw, cop_min, cop_max), active_ceiling)
        cop_pl_raw = cop_full_load_raw * part_load_factor
        # Clamp to [cop_min, cop_max], then strictly enforce thermodynamic ceiling
        cop = min(_clamp(cop_pl_raw, cop_min, cop_max), active_ceiling)

    return {
        "cop": cop,
        "cop_full_load": cop_full_load,
        "cop_carnot": cop_carnot,
        "cop_lorentz": cop_lorentz,
        "thermodynamic_ceiling": active_ceiling,
        "part_load_factor": part_load_factor,
        "lift_k": carnot_lift_k,
        "lorentz_lift_k": lorentz_lift_k,
        "uses_lorentz": uses_lorentz,
        "zero_or_negative_lift": zero_or_negative_lift,
    }


def compute_seasonal_cop(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute EN 14825 bin-weighted Seasonal COP (SCOP) with bivalent backup heater.

    Evaluates each ambient temperature bin ``(ambient_temp_c, hours, heating_load_kw)``:
    - Below ``operation_limit_temp_c`` (or below ``bivalent_temp_c`` in ``alternative``
      mode), the heat pump switches off and the backup electric heater (COP = 1.0)
      supplies 100% of the heating load.
    - Between ``operation_limit_temp_c`` and ``bivalent_temp_c`` in ``parallel`` mode
      (default), available HP thermal capacity derates linearly toward zero at
      ``operation_limit_temp_c`` (unless ``declared_capacity_kw`` is provided on the
      bin), and the backup electric heater covers any shortfall.
    - Whenever ``heating_load_kw`` exceeds available HP capacity, the electric backup
      heater (COP = 1.0) covers the deficit.

    Args:
        params: Input dictionary with keys:
            - ``bins`` (Sequence[Mapping], required, non-empty): Bin definitions with
              ``ambient_temp_c`` (°C), ``hours`` (>= 0), ``heating_load_kw`` (>= 0),
              and optional ``sink_temp_c`` (°C) and ``declared_capacity_kw`` (kW).
            - ``rated_thermal_kw`` (float, required, > 0): Declared HP thermal rating (kW).
            - ``sink_temp_c`` (float, default 45.0): Default condenser supply temp (°C).
            - ``source_out_temp_delta_c`` (float, default 0.0): Evaporator glide (°C >= 0).
            - ``sink_in_temp_delta_c`` (float, default 0.0): Condenser glide (°C >= 0).
            - ``quality_grade`` (float, default 0.45): Carnot/Lorentz quality grade.
            - ``degradation_coeff`` (float, default 0.25): EN 14825 ``C_d``.
            - ``cop_min`` (float, default 1.0): Minimum COP clamp.
            - ``cop_max`` (float, default 8.0): Maximum COP clamp.
            - ``bivalent_temp_c`` (float, default -7.0): Bivalent temperature (°C).
            - ``operation_limit_temp_c`` (float, default -15.0): Operation limit (°C).
            - ``bivalent_mode`` (str, default "parallel"): ``"parallel"`` or ``"alternative"``.

    Returns:
        Dictionary with ``scop``, ``scop_on``, ``total_thermal_kwh``,
        ``total_hp_thermal_kwh``, ``total_backup_thermal_kwh``, ``total_electric_kwh``,
        ``total_hp_electric_kwh``, ``total_backup_electric_kwh``, ``backup_share``,
        ``total_hours``, and per-bin ``bin_results``.
    """
    raw_bins = params.get("bins")
    if (
        not isinstance(raw_bins, Sequence)
        or isinstance(raw_bins, (str, bytes))
        or len(raw_bins) == 0
    ):
        raise ValueError("bins must be a non-empty sequence of bin mappings")

    rated_thermal_kw = _require_positive(
        _get_float(params, "rated_thermal_kw"), "rated_thermal_kw"
    )
    default_sink_temp_c = _require_temp_c(
        _get_float(params, "sink_temp_c", default=45.0), "sink_temp_c"
    )
    source_glide_c = _require_non_negative(
        _get_float(params, "source_out_temp_delta_c", default=0.0),
        "source_out_temp_delta_c",
    )
    sink_glide_c = _require_non_negative(
        _get_float(params, "sink_in_temp_delta_c", default=0.0),
        "sink_in_temp_delta_c",
    )
    quality_grade = _require_unit_interval(
        _get_float(params, "quality_grade", default=_DEFAULT_QUALITY_GRADE),
        "quality_grade",
        allow_zero=False,
        allow_one=True,
    )
    degradation_coeff = _require_unit_interval(
        _get_float(params, "degradation_coeff", default=_DEFAULT_DEGRADATION_COEFF),
        "degradation_coeff",
        allow_zero=True,
        allow_one=True,
    )
    cop_min = _require_positive(
        _get_float(params, "cop_min", default=_DEFAULT_COP_MIN), "cop_min"
    )
    cop_max = _require_positive(
        _get_float(params, "cop_max", default=_DEFAULT_COP_MAX), "cop_max"
    )
    if cop_max < cop_min:
        raise ValueError(f"cop_max ({cop_max}) must be >= cop_min ({cop_min})")

    bivalent_temp_c = _require_temp_c(
        _get_float(params, "bivalent_temp_c", default=-7.0), "bivalent_temp_c"
    )
    operation_limit_temp_c = _require_temp_c(
        _get_float(params, "operation_limit_temp_c", default=-15.0),
        "operation_limit_temp_c",
    )
    if operation_limit_temp_c > bivalent_temp_c:
        raise ValueError(
            f"operation_limit_temp_c ({operation_limit_temp_c}) must be <= "
            f"bivalent_temp_c ({bivalent_temp_c})"
        )
    bivalent_mode = params.get("bivalent_mode", "parallel")
    if bivalent_mode not in ("parallel", "alternative"):
        raise ValueError(
            f"bivalent_mode must be 'parallel' or 'alternative', got {bivalent_mode!r}"
        )

    total_thermal_kwh = 0.0
    total_hp_thermal_kwh = 0.0
    total_backup_thermal_kwh = 0.0
    total_hp_electric_kwh = 0.0
    total_backup_electric_kwh = 0.0
    total_hours = 0.0
    bin_results: list[dict[str, Any]] = []

    for idx, bin_item in enumerate(raw_bins):
        if not isinstance(bin_item, Mapping):
            raise ValueError(f"bins[{idx}] must be a mapping")
        ambient_temp_c = _require_temp_c(
            _get_float(bin_item, "ambient_temp_c"), f"bins[{idx}].ambient_temp_c"
        )
        hours = _require_non_negative(
            _get_float(bin_item, "hours"), f"bins[{idx}].hours"
        )
        heating_load_kw = _require_non_negative(
            _get_float(bin_item, "heating_load_kw"), f"bins[{idx}].heating_load_kw"
        )
        sink_temp_c = _require_temp_c(
            _get_float(bin_item, "sink_temp_c", default=default_sink_temp_c),
            f"bins[{idx}].sink_temp_c",
        )
        declared_cap_override = _get_optional_float(bin_item, "declared_capacity_kw")
        if declared_cap_override is not None:
            _require_non_negative(
                declared_cap_override, f"bins[{idx}].declared_capacity_kw"
            )

        # Determine available heat pump capacity for this ambient bin
        if ambient_temp_c < operation_limit_temp_c:
            hp_cap_kw = 0.0
        elif bivalent_mode == "alternative" and ambient_temp_c < bivalent_temp_c:
            hp_cap_kw = 0.0
        elif declared_cap_override is not None:
            hp_cap_kw = declared_cap_override
        elif ambient_temp_c < bivalent_temp_c:
            span = bivalent_temp_c - operation_limit_temp_c
            if span <= 0.0:
                hp_cap_kw = 0.0
            else:
                derate_frac = (ambient_temp_c - operation_limit_temp_c) / span
                hp_cap_kw = rated_thermal_kw * _clamp(derate_frac, 0.0, 1.0)
        else:
            hp_cap_kw = rated_thermal_kw

        hp_thermal_kw = min(heating_load_kw, hp_cap_kw)
        backup_thermal_kw = max(0.0, heating_load_kw - hp_thermal_kw)

        if hp_thermal_kw > 0.0 and hp_cap_kw > 0.0:
            part_load_ratio = _clamp(hp_thermal_kw / hp_cap_kw, _EPS, 1.0)
            cop_params: dict[str, Any] = {
                "source_temp_c": ambient_temp_c,
                "sink_temp_c": sink_temp_c,
                "quality_grade": quality_grade,
                "part_load_ratio": part_load_ratio,
                "degradation_coeff": degradation_coeff,
                "cop_min": cop_min,
                "cop_max": cop_max,
            }
            if source_glide_c > 0.0:
                cop_params["source_out_temp_c"] = ambient_temp_c - source_glide_c
            if sink_glide_c > 0.0:
                cop_params["sink_in_temp_c"] = sink_temp_c - sink_glide_c
            cop_info = compute_heat_pump_cop(cop_params)
            bin_cop = float(cop_info["cop"])
            hp_electric_kw = hp_thermal_kw / bin_cop
        else:
            part_load_ratio = 0.0
            bin_cop = 0.0
            hp_electric_kw = 0.0

        # Backup electric resistance heater operates at COP = 1.0
        backup_electric_kw = backup_thermal_kw

        bin_hp_th_kwh = hp_thermal_kw * hours
        bin_backup_th_kwh = backup_thermal_kw * hours
        bin_hp_el_kwh = hp_electric_kw * hours
        bin_backup_el_kwh = backup_electric_kw * hours
        bin_total_th_kwh = bin_hp_th_kwh + bin_backup_th_kwh
        bin_total_el_kwh = bin_hp_el_kwh + bin_backup_el_kwh
        bin_effective_cop = (
            bin_total_th_kwh / bin_total_el_kwh if bin_total_el_kwh > 0.0 else 0.0
        )

        total_hours += hours
        total_thermal_kwh += bin_total_th_kwh
        total_hp_thermal_kwh += bin_hp_th_kwh
        total_backup_thermal_kwh += bin_backup_th_kwh
        total_hp_electric_kwh += bin_hp_el_kwh
        total_backup_electric_kwh += bin_backup_el_kwh

        bin_results.append(
            {
                "ambient_temp_c": ambient_temp_c,
                "hours": hours,
                "heating_load_kw": heating_load_kw,
                "hp_capacity_kw": hp_cap_kw,
                "hp_thermal_kw": hp_thermal_kw,
                "backup_thermal_kw": backup_thermal_kw,
                "hp_electric_kw": hp_electric_kw,
                "backup_electric_kw": backup_electric_kw,
                "part_load_ratio": part_load_ratio,
                "hp_cop": bin_cop,
                "effective_cop": bin_effective_cop,
                "backup_active": backup_thermal_kw > 0.0,
            }
        )

    total_electric_kwh = total_hp_electric_kwh + total_backup_electric_kwh
    scop = total_thermal_kwh / total_electric_kwh if total_electric_kwh > 0.0 else 0.0
    scop_on = (
        total_hp_thermal_kwh / total_hp_electric_kwh
        if total_hp_electric_kwh > 0.0
        else 0.0
    )
    backup_share = (
        total_backup_thermal_kwh / total_thermal_kwh if total_thermal_kwh > 0.0 else 0.0
    )

    return {
        "scop": scop,
        "scop_on": scop_on,
        "total_thermal_kwh": total_thermal_kwh,
        "total_hp_thermal_kwh": total_hp_thermal_kwh,
        "total_backup_thermal_kwh": total_backup_thermal_kwh,
        "total_electric_kwh": total_electric_kwh,
        "total_hp_electric_kwh": total_hp_electric_kwh,
        "total_backup_electric_kwh": total_backup_electric_kwh,
        "backup_share": backup_share,
        "total_hours": total_hours,
        "bin_results": bin_results,
    }


# ---------------------------------------------------------------------------
# 2. Sensible Thermal Storage Tank
# ---------------------------------------------------------------------------
def simulate_thermal_storage(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate a sensible thermal energy storage tank with exact energy balance closure.

    Physical equations:
        - Capacity: ``E_cap = m * c_p * (T_max - T_min) / 3600`` (kWh)
        - Standby loss: ``Q_loss = UA * max(0, T_tank - T_amb) / 1000`` (kW),
          capped by stored thermal energy above ``T_min`` so temperature stays
          within ``[T_min, T_max]``.
        - Discrete-time energy conservation:
          ``delta_E = E_in * eta_ch - E_out / eta_dis - E_loss`` (kWh),
          verified to ``abs(balance_residual_kwh) < 1e-9``.

    Args:
        params: Input dictionary with keys:
            - ``volume_liters`` (float, > 0) or ``mass_kg`` (float, > 0).
            - ``density_kg_per_l`` (float, default 1.0, > 0).
            - ``specific_heat_kj_per_kg_k`` (float, default 4.186, > 0).
            - ``temp_min_c`` (float, required): Minimum usable tank temp (°C).
            - ``temp_max_c`` (float, required): Maximum tank temp (°C > temp_min_c).
            - ``initial_temp_c`` (float, required): Initial tank temp in ``[T_min, T_max]``.
            - ``ambient_temp_c`` (float | Sequence[float], default 20.0): Ambient temp (°C).
            - ``ua_w_per_k`` (float, default 2.0, >= 0): Overall heat-loss coeff (W/K).
            - ``max_charge_kw`` (float, required, >= 0): Max thermal charge power (kW).
            - ``max_discharge_kw`` (float, required, >= 0): Max thermal discharge power (kW).
            - ``charge_efficiency`` (float, default 0.98): In ``(0, 1]``.
            - ``discharge_efficiency`` (float, default 0.98): In ``(0, 1]``.
            - ``dt_hours`` (float, default 1.0, > 0): Step duration (hours).
            - ``charge_request_kw`` (Sequence[float], required, >= 0): Charge requests (kW).
            - ``discharge_request_kw`` (Sequence[float], required, >= 0): Discharge requests (kW).

    Returns:
        Dictionary with tank capacity, per-step temperatures, SoC, actual charge/discharge
        and standby loss series, per-step charge/discharge thermal flexibility headroom,
        totals, and ``balance_residual_kwh``.
    """
    mass_override = _get_optional_float(params, "mass_kg")
    volume_liters = _get_optional_float(params, "volume_liters")
    density = _require_positive(
        _get_float(params, "density_kg_per_l", default=_DEFAULT_WATER_DENSITY_KG_PER_L),
        "density_kg_per_l",
    )
    if mass_override is not None:
        mass_kg = _require_positive(mass_override, "mass_kg")
    elif volume_liters is not None:
        mass_kg = _require_positive(volume_liters, "volume_liters") * density
    else:
        raise ValueError("Either 'volume_liters' or 'mass_kg' must be provided")

    specific_heat = _require_positive(
        _get_float(
            params,
            "specific_heat_kj_per_kg_k",
            default=_DEFAULT_WATER_CP_KJ_PER_KG_K,
        ),
        "specific_heat_kj_per_kg_k",
    )
    temp_min_c = _require_temp_c(_get_float(params, "temp_min_c"), "temp_min_c")
    temp_max_c = _require_temp_c(_get_float(params, "temp_max_c"), "temp_max_c")
    if temp_max_c <= temp_min_c:
        raise ValueError(
            f"temp_max_c ({temp_max_c}) must be strictly > temp_min_c ({temp_min_c})"
        )
    initial_temp_c = _require_temp_c(
        _get_float(params, "initial_temp_c"), "initial_temp_c"
    )
    if initial_temp_c < temp_min_c or initial_temp_c > temp_max_c:
        raise ValueError(
            f"initial_temp_c ({initial_temp_c}) must lie in "
            f"[{temp_min_c}, {temp_max_c}]"
        )

    ua_w_per_k = _require_non_negative(
        _get_float(params, "ua_w_per_k", default=2.0), "ua_w_per_k"
    )
    max_charge_kw = _require_non_negative(
        _get_float(params, "max_charge_kw"), "max_charge_kw"
    )
    max_discharge_kw = _require_non_negative(
        _get_float(params, "max_discharge_kw"), "max_discharge_kw"
    )
    eta_ch = _require_unit_interval(
        _get_float(params, "charge_efficiency", default=0.98),
        "charge_efficiency",
        allow_zero=False,
        allow_one=True,
    )
    eta_dis = _require_unit_interval(
        _get_float(params, "discharge_efficiency", default=0.98),
        "discharge_efficiency",
        allow_zero=False,
        allow_one=True,
    )
    dt_hours = _require_positive(
        _get_float(params, "dt_hours", default=1.0), "dt_hours"
    )

    charge_req = _get_float_series(params, "charge_request_kw", non_negative=True)
    steps = len(charge_req)
    discharge_req = _get_float_series(
        params,
        "discharge_request_kw",
        expected_length=steps,
        non_negative=True,
    )
    ambient_series = _get_float_series(
        params,
        "ambient_temp_c",
        expected_length=steps,
        allow_scalar=True,
        default_scalar=20.0,
    )
    for idx, t_amb in enumerate(ambient_series):
        _require_temp_c(t_amb, f"ambient_temp_c[{idx}]")

    kwh_per_k = (mass_kg * specific_heat) / 3600.0
    capacity_kwh = kwh_per_k * (temp_max_c - temp_min_c)
    initial_energy_kwh = kwh_per_k * (initial_temp_c - temp_min_c)
    energy_kwh = initial_energy_kwh

    temp_c_series: list[float] = []
    soc_series: list[float] = []
    stored_energy_kwh_series: list[float] = []
    charge_actual_kw: list[float] = []
    discharge_actual_kw: list[float] = []
    standby_loss_kw: list[float] = []
    charge_flex_headroom_kw: list[float] = []
    discharge_flex_headroom_kw: list[float] = []

    total_charge_in_kwh = 0.0
    total_discharge_out_kwh = 0.0
    total_loss_kwh = 0.0
    max_step_residual_kwh = 0.0

    for t in range(steps):
        temp_t = temp_min_c + energy_kwh / kwh_per_k
        loss_kw_raw = ua_w_per_k * max(0.0, temp_t - ambient_series[t]) / 1000.0
        loss_potential_kwh = loss_kw_raw * dt_hours

        e_loss_kwh = min(energy_kwh, loss_potential_kwh)
        e_after_loss = energy_kwh - e_loss_kwh

        p_ch_cmd = min(charge_req[t], max_charge_kw)
        p_dis_cmd = min(discharge_req[t], max_discharge_kw)

        req_in_stored = p_ch_cmd * dt_hours * eta_ch
        req_out_stored = (p_dis_cmd * dt_hours) / eta_dis
        tentative_next = e_after_loss + req_in_stored - req_out_stored

        if tentative_next > capacity_kwh:
            # Tank saturates at T_max: serve discharge, curtail charge
            e_out_stored = req_out_stored
            e_in_stored = max(0.0, capacity_kwh - (e_after_loss - e_out_stored))
            e_in_kwh = e_in_stored / eta_ch
            e_out_kwh = e_out_stored * eta_dis
        elif tentative_next < 0.0:
            # Tank depletes at T_min: accept charge, curtail discharge
            e_in_stored = req_in_stored
            e_out_stored = max(0.0, e_after_loss + e_in_stored)
            e_in_kwh = e_in_stored / eta_ch
            e_out_kwh = e_out_stored * eta_dis
        else:
            e_in_kwh = p_ch_cmd * dt_hours
            e_out_kwh = p_dis_cmd * dt_hours

        energy_next = e_after_loss + e_in_kwh * eta_ch - e_out_kwh / eta_dis
        # Guard against floating-point overshoot at exact boundaries while tracking residual
        energy_next_clamped = _clamp(energy_next, 0.0, capacity_kwh)
        step_residual = abs(
            (energy_next_clamped - energy_kwh)
            - (e_in_kwh * eta_ch - e_out_kwh / eta_dis - e_loss_kwh)
        )
        max_step_residual_kwh = max(max_step_residual_kwh, step_residual)

        p_ch_actual = e_in_kwh / dt_hours
        p_dis_actual = e_out_kwh / dt_hours
        p_loss_actual = e_loss_kwh / dt_hours

        # Available additional charge/discharge thermal power headroom for this step
        max_ch_by_energy = max(
            0.0, capacity_kwh - (e_after_loss - e_out_kwh / eta_dis)
        ) / (dt_hours * eta_ch)
        p_ch_avail = min(max_charge_kw, max_ch_by_energy)
        ch_headroom = max(0.0, p_ch_avail - p_ch_actual)

        max_dis_by_energy = (
            max(0.0, e_after_loss + e_in_kwh * eta_ch) * eta_dis / dt_hours
        )
        p_dis_avail = min(max_discharge_kw, max_dis_by_energy)
        dis_headroom = max(0.0, p_dis_avail - p_dis_actual)

        energy_kwh = energy_next_clamped
        temp_next_c = temp_min_c + energy_kwh / kwh_per_k
        soc_next = energy_kwh / capacity_kwh

        temp_c_series.append(temp_next_c)
        soc_series.append(soc_next)
        stored_energy_kwh_series.append(energy_kwh)
        charge_actual_kw.append(p_ch_actual)
        discharge_actual_kw.append(p_dis_actual)
        standby_loss_kw.append(p_loss_actual)
        charge_flex_headroom_kw.append(ch_headroom)
        discharge_flex_headroom_kw.append(dis_headroom)

        total_charge_in_kwh += e_in_kwh
        total_discharge_out_kwh += e_out_kwh
        total_loss_kwh += e_loss_kwh

    delta_energy_kwh = energy_kwh - initial_energy_kwh
    expected_delta_kwh = (
        total_charge_in_kwh * eta_ch
        - total_discharge_out_kwh / eta_dis
        - total_loss_kwh
    )
    balance_residual_kwh = delta_energy_kwh - expected_delta_kwh

    return {
        "capacity_kwh": capacity_kwh,
        "mass_kg": mass_kg,
        "initial_energy_kwh": initial_energy_kwh,
        "final_energy_kwh": energy_kwh,
        "final_temp_c": temp_c_series[-1] if temp_c_series else initial_temp_c,
        "temp_c": temp_c_series,
        "soc": soc_series,
        "stored_energy_kwh": stored_energy_kwh_series,
        "charge_kw": charge_actual_kw,
        "discharge_kw": discharge_actual_kw,
        "standby_loss_kw": standby_loss_kw,
        "charge_flex_headroom_kw": charge_flex_headroom_kw,
        "discharge_flex_headroom_kw": discharge_flex_headroom_kw,
        "total_charge_in_kwh": total_charge_in_kwh,
        "total_discharge_out_kwh": total_discharge_out_kwh,
        "total_loss_kwh": total_loss_kwh,
        "delta_energy_kwh": delta_energy_kwh,
        "balance_residual_kwh": balance_residual_kwh,
        "max_step_residual_kwh": max_step_residual_kwh,
        "energy_conserved": abs(balance_residual_kwh) < _CONSERVATION_TOL,
    }


# ---------------------------------------------------------------------------
# 3a. CHP Cogeneration Unit
# ---------------------------------------------------------------------------
def simulate_chp_unit(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate a Combined Heat and Power (CHP) cogeneration unit.

    Validates thermodynamic efficiency bounds (``eta_el > 0``, ``eta_th > 0``,
    ``eta_el + eta_th <= 1.0``), enforces minimum part-load turndown, tracks coupled
    thermal output via the power-to-heat ratio ``sigma = eta_el / eta_th``, verifies
    fuel energy conservation, and computes ADR 0001 electrical flexibility bounds.

    Args:
        params: Input dictionary with keys:
            - ``rated_electric_kw`` (float, required, > 0): Rated electrical output (kW).
            - ``eta_el`` (float, required, > 0): Electrical efficiency.
            - ``eta_th`` (float, required, > 0): Thermal efficiency (``eta_el + eta_th <= 1``).
            - ``min_load_ratio`` (float, default 0.4): Turndown ratio in ``[0, 1]``.
            - ``dt_hours`` (float, default 1.0, > 0): Step duration (hours).
            - ``dispatch_electric_kw`` (Sequence[float], required, >= 0): Dispatch setpoints (kW).
            - ``allow_shutdown`` (bool, default True): Whether zero setpoint shuts unit off.

    Returns:
        Dictionary with power-to-heat ratio, per-step electrical/thermal/fuel/loss
        profiles, ADR 0001 ``flex_up_kw`` and ``flex_down_kw``, totals, and fuel balance
        conservation residual.
    """
    rated_el_kw = _require_positive(
        _get_float(params, "rated_electric_kw"), "rated_electric_kw"
    )
    eta_el = _require_unit_interval(
        _get_float(params, "eta_el"), "eta_el", allow_zero=False, allow_one=True
    )
    eta_th = _require_unit_interval(
        _get_float(params, "eta_th"), "eta_th", allow_zero=False, allow_one=True
    )
    eta_total = eta_el + eta_th
    if eta_total > 1.0 + _EPS:
        raise ValueError(
            f"Combined CHP efficiency eta_el + eta_th must be <= 1.0, "
            f"got {eta_el} + {eta_th} = {eta_total}"
        )
    eta_loss = max(0.0, 1.0 - eta_total)
    min_load_ratio = _require_unit_interval(
        _get_float(params, "min_load_ratio", default=0.4),
        "min_load_ratio",
        allow_zero=True,
        allow_one=True,
    )
    dt_hours = _require_positive(
        _get_float(params, "dt_hours", default=1.0), "dt_hours"
    )
    allow_shutdown = _get_bool(params, "allow_shutdown", default=True)
    dispatch_req = _get_float_series(params, "dispatch_electric_kw", non_negative=True)

    p_el_min = rated_el_kw * min_load_ratio
    power_to_heat_ratio = eta_el / eta_th

    electric_kw: list[float] = []
    thermal_kw: list[float] = []
    fuel_input_kw: list[float] = []
    losses_kw: list[float] = []
    is_on_series: list[bool] = []
    turndown_clamped: list[bool] = []
    flex_up_kw: list[float] = []
    flex_down_kw: list[float] = []

    for req in dispatch_req:
        if req == 0.0 and allow_shutdown:
            p_el = 0.0
            is_on = False
            clamped = False
        else:
            is_on = True
            if req < p_el_min:
                p_el = p_el_min
                clamped = True
            elif req > rated_el_kw:
                p_el = rated_el_kw
                clamped = False
            else:
                p_el = req
                clamped = False

        p_fuel = p_el / eta_el if is_on else 0.0
        p_th = p_fuel * eta_th
        p_loss = p_fuel * eta_loss

        # ADR 0001: CHP is a generator -> increasing output is flex_up, decreasing is flex_down
        f_up = max(0.0, rated_el_kw - p_el) if is_on else 0.0
        f_down = max(0.0, p_el - p_el_min) if is_on else 0.0

        electric_kw.append(p_el)
        thermal_kw.append(p_th)
        fuel_input_kw.append(p_fuel)
        losses_kw.append(p_loss)
        is_on_series.append(is_on)
        turndown_clamped.append(clamped)
        flex_up_kw.append(f_up)
        flex_down_kw.append(f_down)

    total_electric_kwh = sum(electric_kw) * dt_hours
    total_thermal_kwh = sum(thermal_kw) * dt_hours
    total_fuel_kwh = sum(fuel_input_kw) * dt_hours
    total_losses_kwh = sum(losses_kw) * dt_hours
    fuel_balance_residual_kwh = total_fuel_kwh - (
        total_electric_kwh + total_thermal_kwh + total_losses_kwh
    )

    return {
        "rated_electric_kw": rated_el_kw,
        "min_electric_kw": p_el_min,
        "rated_thermal_kw": rated_el_kw / power_to_heat_ratio,
        "eta_el": eta_el,
        "eta_th": eta_th,
        "eta_total": min(1.0, eta_total),
        "power_to_heat_ratio": power_to_heat_ratio,
        "electric_kw": electric_kw,
        "thermal_kw": thermal_kw,
        "fuel_input_kw": fuel_input_kw,
        "losses_kw": losses_kw,
        "is_on": is_on_series,
        "turndown_clamped": turndown_clamped,
        "flex_up_kw": flex_up_kw,
        "flex_down_kw": flex_down_kw,
        "total_electric_kwh": total_electric_kwh,
        "total_thermal_kwh": total_thermal_kwh,
        "total_fuel_kwh": total_fuel_kwh,
        "total_losses_kwh": total_losses_kwh,
        "fuel_balance_residual_kwh": fuel_balance_residual_kwh,
        "energy_conserved": abs(fuel_balance_residual_kwh) < _CONSERVATION_TOL,
    }


# ---------------------------------------------------------------------------
# 3b. P2X Electrolyser & Hydrogen Buffer Storage
# ---------------------------------------------------------------------------
def simulate_p2x_electrolyser(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate a Power-to-Hydrogen (P2X) electrolyser coupled to an H2 buffer tank.

    Conversion uses standard hydrogen lower heating value ``LHV_H2 = 33.33 kWh/kg``:
    ``m_H2_prod = (P_stack * dt_hours * eta_el_to_h2) / 33.33`` (kg).
    Enforces stack minimum turndown, standby auxiliary power, H2 storage bounds, exact
    H2 mass conservation, and ADR 0001 electrical load-modulation flexibility bounds.

    Args:
        params: Input dictionary with keys:
            - ``rated_electric_kw`` (float, required, > 0): Electrolyser rating (kW).
            - ``eta_el_to_h2`` (float, required, in (0, 1]): LHV conversion efficiency.
            - ``min_load_ratio`` (float, default 0.15): Minimum stack turndown in ``[0, 1]``.
            - ``standby_kw`` (float, default 0.0, >= 0): Auxiliary power in standby (kW).
            - ``h2_storage_capacity_kg`` (float, required, > 0): Buffer tank capacity (kg).
            - ``initial_h2_kg`` (float, default 0.0): Initial H2 inventory (kg).
            - ``min_h2_kg`` (float, default 0.0): Minimum H2 reserve (kg).
            - ``dt_hours`` (float, default 1.0, > 0): Step duration (hours).
            - ``electric_input_request_kw`` (Sequence[float], required, >= 0): Power setpoints (kW).
            - ``h2_demand_kg`` (Sequence[float], required, >= 0): H2 withdrawal per step (kg).

    Returns:
        Dictionary with per-step stack/total electric load, H2 production/delivery/shortfall,
        tank mass & SoC, ADR 0001 ``flex_up_kw`` and ``flex_down_kw``, totals, and
        ``mass_balance_residual_kg``.
    """
    rated_el_kw = _require_positive(
        _get_float(params, "rated_electric_kw"), "rated_electric_kw"
    )
    eta_h2 = _require_unit_interval(
        _get_float(params, "eta_el_to_h2"),
        "eta_el_to_h2",
        allow_zero=False,
        allow_one=True,
    )
    min_load_ratio = _require_unit_interval(
        _get_float(params, "min_load_ratio", default=0.15),
        "min_load_ratio",
        allow_zero=True,
        allow_one=True,
    )
    standby_kw = _require_non_negative(
        _get_float(params, "standby_kw", default=0.0), "standby_kw"
    )
    if standby_kw > rated_el_kw:
        raise ValueError(
            f"standby_kw ({standby_kw}) must be <= rated_electric_kw ({rated_el_kw})"
        )
    h2_cap_kg = _require_positive(
        _get_float(params, "h2_storage_capacity_kg"), "h2_storage_capacity_kg"
    )
    min_h2_kg = _require_non_negative(
        _get_float(params, "min_h2_kg", default=0.0), "min_h2_kg"
    )
    if min_h2_kg > h2_cap_kg:
        raise ValueError(
            f"min_h2_kg ({min_h2_kg}) must be <= h2_storage_capacity_kg ({h2_cap_kg})"
        )
    initial_h2_kg = _require_non_negative(
        _get_float(params, "initial_h2_kg", default=min_h2_kg), "initial_h2_kg"
    )
    if initial_h2_kg < min_h2_kg or initial_h2_kg > h2_cap_kg:
        raise ValueError(
            f"initial_h2_kg ({initial_h2_kg}) must lie in [{min_h2_kg}, {h2_cap_kg}]"
        )
    dt_hours = _require_positive(
        _get_float(params, "dt_hours", default=1.0), "dt_hours"
    )

    el_req = _get_float_series(params, "electric_input_request_kw", non_negative=True)
    steps = len(el_req)
    h2_demand = _get_float_series(
        params, "h2_demand_kg", expected_length=steps, non_negative=True
    )

    p_min_kw = rated_el_kw * min_load_ratio
    kg_per_kwh_el = eta_h2 / _H2_LHV_KWH_PER_KG

    stack_kw_series: list[float] = []
    electric_total_kw_series: list[float] = []
    h2_produced_series: list[float] = []
    h2_delivered_series: list[float] = []
    h2_shortfall_series: list[float] = []
    h2_inventory_series: list[float] = []
    h2_soc_series: list[float] = []
    is_active_series: list[bool] = []
    flex_up_kw: list[float] = []
    flex_down_kw: list[float] = []

    h2_kg = initial_h2_kg

    for t in range(steps):
        req_kw = min(el_req[t], rated_el_kw)
        demand_kg = h2_demand[t]

        # Max H2 that can be produced without overflowing tank after serving demand
        max_h2_room_kg = max(0.0, (h2_cap_kg - h2_kg) + demand_kg)
        p_cap_by_tank = max_h2_room_kg / (dt_hours * kg_per_kwh_el)

        if req_kw == 0.0 or p_cap_by_tank < p_min_kw - _EPS:
            is_active = False
            p_stack = 0.0
            p_total = standby_kw
            h2_prod = 0.0
        else:
            is_active = True
            p_target = max(req_kw, p_min_kw)
            p_stack = min(p_target, p_cap_by_tank, rated_el_kw)
            p_total = p_stack
            h2_prod = p_stack * dt_hours * kg_per_kwh_el

        avail_for_demand = max(0.0, h2_kg + h2_prod - min_h2_kg)
        h2_deliv = min(demand_kg, avail_for_demand)
        h2_short = max(0.0, demand_kg - h2_deliv)

        h2_next = _clamp(h2_kg + h2_prod - h2_deliv, min_h2_kg, h2_cap_kg)

        # ADR 0001: Electrolyser is a load -> reducing load is flex_up, increasing is flex_down
        if is_active:
            min_h2_needed = max(0.0, min_h2_kg + h2_deliv - h2_kg)
            p_floor_h2 = min_h2_needed / (dt_hours * kg_per_kwh_el)
            p_floor = min(p_stack, max(p_min_kw, p_floor_h2))
            f_up = max(0.0, p_stack - p_floor)

            room_after_kg = max(0.0, h2_cap_kg - h2_next)
            p_extra_room = room_after_kg / (dt_hours * kg_per_kwh_el)
            f_down = max(0.0, min(rated_el_kw - p_stack, p_extra_room))
        else:
            f_up = 0.0
            room_after_kg = max(0.0, h2_cap_kg - h2_next)
            p_extra_room = room_after_kg / (dt_hours * kg_per_kwh_el)
            if p_extra_room >= p_min_kw - _EPS and rated_el_kw >= p_min_kw:
                p_max_start = min(rated_el_kw, p_extra_room)
                f_down = max(0.0, p_max_start - standby_kw)
            else:
                f_down = 0.0

        h2_kg = h2_next

        stack_kw_series.append(p_stack)
        electric_total_kw_series.append(p_total)
        h2_produced_series.append(h2_prod)
        h2_delivered_series.append(h2_deliv)
        h2_shortfall_series.append(h2_short)
        h2_inventory_series.append(h2_kg)
        h2_soc_series.append(h2_kg / h2_cap_kg)
        is_active_series.append(is_active)
        flex_up_kw.append(f_up)
        flex_down_kw.append(f_down)

    total_h2_produced_kg = sum(h2_produced_series)
    total_h2_delivered_kg = sum(h2_delivered_series)
    total_h2_shortfall_kg = sum(h2_shortfall_series)
    total_electric_kwh = sum(electric_total_kw_series) * dt_hours
    total_stack_electric_kwh = sum(stack_kw_series) * dt_hours
    mass_balance_residual_kg = (h2_kg - initial_h2_kg) - (
        total_h2_produced_kg - total_h2_delivered_kg
    )

    return {
        "lhv_h2_kwh_per_kg": _H2_LHV_KWH_PER_KG,
        "rated_electric_kw": rated_el_kw,
        "min_stack_kw": p_min_kw,
        "eta_el_to_h2": eta_h2,
        "h2_storage_capacity_kg": h2_cap_kg,
        "initial_h2_kg": initial_h2_kg,
        "final_h2_kg": h2_kg,
        "stack_electric_kw": stack_kw_series,
        "electric_input_kw": electric_total_kw_series,
        "h2_produced_kg": h2_produced_series,
        "h2_delivered_kg": h2_delivered_series,
        "h2_shortfall_kg": h2_shortfall_series,
        "h2_inventory_kg": h2_inventory_series,
        "h2_soc": h2_soc_series,
        "is_active": is_active_series,
        "flex_up_kw": flex_up_kw,
        "flex_down_kw": flex_down_kw,
        "total_electric_kwh": total_electric_kwh,
        "total_stack_electric_kwh": total_stack_electric_kwh,
        "total_h2_produced_kg": total_h2_produced_kg,
        "total_h2_delivered_kg": total_h2_delivered_kg,
        "total_h2_shortfall_kg": total_h2_shortfall_kg,
        "mass_balance_residual_kg": mass_balance_residual_kg,
        "mass_conserved": abs(mass_balance_residual_kg) < _CONSERVATION_TOL,
    }


# ---------------------------------------------------------------------------
# 4. ISO 15118-20 & OCPP 2.0.1 EV Smart Charging & V2G Flexibility
# ---------------------------------------------------------------------------
def evaluate_ev_charging_sessions(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate ISO 15118-20 & OCPP 2.0.1 EV smart charging and V2G flexibility.

    Performs per-session temporal laxity analysis, detects infeasible departure
    deadlines, validates proposed ``EVPowerProfile`` schedules against charger limits,
    OCPP 2.0.1 ``ChargingSchedule`` envelopes, and ISO 15118-20 ramp-rate limits
    (emitting ``WARNING_EVPowerProfileViolation`` entries), simulates constrained
    execution, and computes aggregate ADR 0001 ``flex_up_kw`` and ``flex_down_kw``.

    EV power sign convention at the EVSE meter:
        - ``power_kw > 0``: EV charging (grid withdrawal).
        - ``power_kw < 0``: V2G discharging (grid injection).

    Args:
        params: Input dictionary with keys:
            - ``horizon_steps`` (int, required, > 0): Number of discrete time steps.
            - ``dt_hours`` (float, default 0.25, > 0): Step duration (hours).
            - ``sessions`` (Sequence[Mapping], required): EV session dictionaries:
                - ``session_id`` (str, optional)
                - ``arrival_step`` (int, ``0 <= arr < dep <= horizon_steps``)
                - ``departure_step`` (int)
                - ``battery_capacity_kwh`` (float, > 0)
                - ``initial_soc`` (float, in ``[0, 1]``)
                - ``target_soc`` (float, in ``[0, 1]``)
                - ``min_soc`` (float, default 0.1, in ``[0, 1]``)
                - ``max_soc`` (float, default 1.0, in ``(0, 1]``)
                - ``max_charge_kw`` (float, > 0)
                - ``max_discharge_kw`` (float, default 0.0, >= 0; 0=V1G, >0=V2G)
                - ``charge_efficiency`` (float, default 0.92, in ``(0, 1]``)
                - ``discharge_efficiency`` (float, default 0.92, in ``(0, 1]``)
                - ``ramp_rate_kw_per_step`` (float | None, > 0 if set)
                - ``proposed_profile_kw`` (Sequence[float] | None): Full-horizon or
                  dwell-window proposed power profile (kW).
            - ``schedule_limit_kw`` (float | Sequence[float] | None): OCPP 2.0.1
              ``ChargingSchedule`` station import power limit envelope (kW >= 0).
            - ``v2g_export_limit_kw`` (float | Sequence[float] | None): Optional
              station V2G export power limit envelope (kW >= 0).

    Returns:
        Dictionary with per-session results (laxity, infeasibility, shortfall, executed
        profile, final SoC), ``violations`` list (``WARNING_EVPowerProfileViolation``),
        aggregate charging/V2G/net power profiles, and ADR 0001 ``flex_up_kw`` /
        ``flex_down_kw``.
    """
    horizon_steps = _get_int(params, "horizon_steps")
    if horizon_steps <= 0:
        raise ValueError(f"horizon_steps must be > 0, got {horizon_steps}")
    dt_hours = _require_positive(
        _get_float(params, "dt_hours", default=0.25), "dt_hours"
    )

    raw_sessions = params.get("sessions")
    if not isinstance(raw_sessions, Sequence) or isinstance(raw_sessions, (str, bytes)):
        raise ValueError("sessions must be a sequence of session mappings")

    schedule_limit: list[float] | None = None
    if params.get("schedule_limit_kw") is not None:
        schedule_limit = _get_float_series(
            params,
            "schedule_limit_kw",
            expected_length=horizon_steps,
            non_negative=True,
            allow_scalar=True,
        )

    v2g_export_limit: list[float] | None = None
    if params.get("v2g_export_limit_kw") is not None:
        v2g_export_limit = _get_float_series(
            params,
            "v2g_export_limit_kw",
            expected_length=horizon_steps,
            non_negative=True,
            allow_scalar=True,
        )

    parsed_sessions: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []

    for idx, sess in enumerate(raw_sessions):
        if not isinstance(sess, Mapping):
            raise ValueError(f"sessions[{idx}] must be a mapping")
        session_id = str(sess.get("session_id", f"ev_{idx}"))
        arrival = _get_int(sess, "arrival_step")
        departure = _get_int(sess, "departure_step")
        if arrival < 0 or departure > horizon_steps or departure <= arrival:
            raise ValueError(
                f"Session '{session_id}' requires 0 <= arrival_step ({arrival}) "
                f"< departure_step ({departure}) <= horizon_steps ({horizon_steps})"
            )

        cap_kwh = _require_positive(
            _get_float(sess, "battery_capacity_kwh"),
            f"sessions[{idx}].battery_capacity_kwh",
        )
        initial_soc = _require_unit_interval(
            _get_float(sess, "initial_soc"), f"sessions[{idx}].initial_soc"
        )
        target_soc = _require_unit_interval(
            _get_float(sess, "target_soc"), f"sessions[{idx}].target_soc"
        )
        min_soc = _require_unit_interval(
            _get_float(sess, "min_soc", default=0.1), f"sessions[{idx}].min_soc"
        )
        max_soc = _require_unit_interval(
            _get_float(sess, "max_soc", default=1.0),
            f"sessions[{idx}].max_soc",
            allow_zero=False,
        )
        if min_soc > max_soc:
            raise ValueError(
                f"Session '{session_id}' min_soc ({min_soc}) must be <= max_soc ({max_soc})"
            )
        if target_soc > max_soc:
            raise ValueError(
                f"Session '{session_id}' target_soc ({target_soc}) must be <= max_soc ({max_soc})"
            )
        if initial_soc > max_soc:
            raise ValueError(
                f"Session '{session_id}' initial_soc ({initial_soc}) must be <= max_soc ({max_soc})"
            )

        max_ch_kw = _require_positive(
            _get_float(sess, "max_charge_kw"), f"sessions[{idx}].max_charge_kw"
        )
        max_dis_kw = _require_non_negative(
            _get_float(sess, "max_discharge_kw", default=0.0),
            f"sessions[{idx}].max_discharge_kw",
        )
        eta_ch = _require_unit_interval(
            _get_float(sess, "charge_efficiency", default=0.92),
            f"sessions[{idx}].charge_efficiency",
            allow_zero=False,
        )
        eta_dis = _require_unit_interval(
            _get_float(sess, "discharge_efficiency", default=0.92),
            f"sessions[{idx}].discharge_efficiency",
            allow_zero=False,
        )
        ramp_rate = _get_optional_float(sess, "ramp_rate_kw_per_step")
        if ramp_rate is not None:
            _require_positive(ramp_rate, f"sessions[{idx}].ramp_rate_kw_per_step")

        dwell_steps = departure - arrival
        dwell_hours = dwell_steps * dt_hours
        required_energy_kwh = max(0.0, (target_soc - initial_soc) * cap_kwh)
        min_charge_hours = required_energy_kwh / (max_ch_kw * eta_ch)
        laxity_hours = dwell_hours - min_charge_hours
        infeasible = laxity_hours < -_EPS
        max_deliverable_kwh = dwell_hours * max_ch_kw * eta_ch
        shortfall_kwh = (
            max(0.0, required_energy_kwh - max_deliverable_kwh) if infeasible else 0.0
        )

        # Normalize optional proposed EVPowerProfile to full horizon
        raw_profile = sess.get("proposed_profile_kw")
        has_proposed = raw_profile is not None
        proposed_full: list[float]
        if raw_profile is None:
            avg_kw = (
                min(max_ch_kw, required_energy_kwh / (dwell_hours * eta_ch))
                if required_energy_kwh > 0.0
                else 0.0
            )
            proposed_full = [
                avg_kw if arrival <= t < departure else 0.0
                for t in range(horizon_steps)
            ]
        else:
            if isinstance(raw_profile, (str, bytes)) or not isinstance(
                raw_profile, Sequence
            ):
                raise ValueError(
                    f"Session '{session_id}' proposed_profile_kw must be a sequence"
                )
            vals = [
                _require_finite_float(v, f"sessions[{idx}].proposed_profile_kw[{k}]")
                for k, v in enumerate(raw_profile)
            ]
            if len(vals) == horizon_steps:
                proposed_full = vals
            elif len(vals) == dwell_steps:
                proposed_full = [0.0] * horizon_steps
                for k, v in enumerate(vals):
                    proposed_full[arrival + k] = v
            else:
                raise ValueError(
                    f"Session '{session_id}' proposed_profile_kw length ({len(vals)}) "
                    f"must equal horizon_steps ({horizon_steps}) or dwell_steps ({dwell_steps})"
                )

        # Validate proposed EVPowerProfile against ISO 15118-20 & OCPP 2.0.1 limits
        if has_proposed:
            prev_prop = 0.0
            for t in range(horizon_steps):
                p_prop = proposed_full[t]
                in_window = arrival <= t < departure
                if not in_window:
                    if abs(p_prop) > _CONSERVATION_TOL:
                        violations.append(
                            {
                                "code": "WARNING_EVPowerProfileViolation",
                                "session_id": session_id,
                                "step": t,
                                "reason": "outside_session_window",
                                "proposed_kw": p_prop,
                                "limit_kw": 0.0,
                            }
                        )
                    prev_prop = 0.0
                    continue

                if p_prop > max_ch_kw + _CONSERVATION_TOL:
                    violations.append(
                        {
                            "code": "WARNING_EVPowerProfileViolation",
                            "session_id": session_id,
                            "step": t,
                            "reason": "exceeds_max_charge_kw",
                            "proposed_kw": p_prop,
                            "limit_kw": max_ch_kw,
                        }
                    )
                if p_prop < -max_dis_kw - _CONSERVATION_TOL:
                    violations.append(
                        {
                            "code": "WARNING_EVPowerProfileViolation",
                            "session_id": session_id,
                            "step": t,
                            "reason": "exceeds_max_discharge_kw",
                            "proposed_kw": p_prop,
                            "limit_kw": -max_dis_kw,
                        }
                    )
                if (
                    schedule_limit is not None
                    and p_prop > schedule_limit[t] + _CONSERVATION_TOL
                ):
                    violations.append(
                        {
                            "code": "WARNING_EVPowerProfileViolation",
                            "session_id": session_id,
                            "step": t,
                            "reason": "exceeds_ocpp_schedule_limit",
                            "proposed_kw": p_prop,
                            "limit_kw": schedule_limit[t],
                        }
                    )
                if (
                    v2g_export_limit is not None
                    and -p_prop > v2g_export_limit[t] + _CONSERVATION_TOL
                ):
                    violations.append(
                        {
                            "code": "WARNING_EVPowerProfileViolation",
                            "session_id": session_id,
                            "step": t,
                            "reason": "exceeds_v2g_export_limit",
                            "proposed_kw": p_prop,
                            "limit_kw": -v2g_export_limit[t],
                        }
                    )
                if (
                    ramp_rate is not None
                    and abs(p_prop - prev_prop) > ramp_rate + _CONSERVATION_TOL
                ):
                    violations.append(
                        {
                            "code": "WARNING_EVPowerProfileViolation",
                            "session_id": session_id,
                            "step": t,
                            "reason": "exceeds_ramp_rate",
                            "proposed_kw": p_prop,
                            "previous_kw": prev_prop,
                            "limit_kw": ramp_rate,
                        }
                    )
                prev_prop = p_prop

        parsed_sessions.append(
            {
                "session_id": session_id,
                "arrival_step": arrival,
                "departure_step": departure,
                "battery_capacity_kwh": cap_kwh,
                "initial_soc": initial_soc,
                "target_soc": target_soc,
                "min_soc": min_soc,
                "max_soc": max_soc,
                "max_charge_kw": max_ch_kw,
                "max_discharge_kw": max_dis_kw,
                "charge_efficiency": eta_ch,
                "discharge_efficiency": eta_dis,
                "ramp_rate_kw_per_step": ramp_rate,
                "is_v2g": max_dis_kw > 0.0,
                "required_energy_kwh": required_energy_kwh,
                "dwell_hours": dwell_hours,
                "laxity_hours": laxity_hours,
                "infeasible": infeasible,
                "shortfall_kwh": shortfall_kwh,
                "proposed_full": proposed_full,
                "has_proposed": has_proposed,
                "soc": initial_soc,
                "prev_exec_kw": 0.0,
                "executed_kw": [0.0] * horizon_steps,
                "soc_trace": [initial_soc] * horizon_steps,
                "flex_up_kw": [0.0] * horizon_steps,
                "flex_down_kw": [0.0] * horizon_steps,
            }
        )

    # Check aggregate proposed profile violations against station OCPP schedule limit
    if schedule_limit is not None:
        for t in range(horizon_steps):
            agg_proposed_ch = sum(
                max(0.0, float(s["proposed_full"][t]))
                for s in parsed_sessions
                if s["has_proposed"] and s["arrival_step"] <= t < s["departure_step"]
            )
            if agg_proposed_ch > schedule_limit[t] + _CONSERVATION_TOL:
                violations.append(
                    {
                        "code": "WARNING_EVPowerProfileViolation",
                        "session_id": "__aggregate__",
                        "step": t,
                        "reason": "aggregate_exceeds_ocpp_schedule_limit",
                        "proposed_kw": agg_proposed_ch,
                        "limit_kw": schedule_limit[t],
                    }
                )

    # Step-by-step constrained simulation + ADR 0001 flexibility envelope calculation
    agg_charge_kw: list[float] = [0.0] * horizon_steps
    agg_v2g_discharge_kw: list[float] = [0.0] * horizon_steps
    agg_net_power_kw: list[float] = [0.0] * horizon_steps
    agg_flex_up_kw: list[float] = [0.0] * horizon_steps
    agg_flex_down_kw: list[float] = [0.0] * horizon_steps

    for t in range(horizon_steps):
        step_candidates: list[tuple[dict[str, Any], float, float, float]] = []

        for s in parsed_sessions:
            arr = int(s["arrival_step"])
            dep = int(s["departure_step"])
            if not (arr <= t < dep):
                s["prev_exec_kw"] = 0.0
                s["executed_kw"][t] = 0.0
                s["soc_trace"][t] = float(s["soc"])
                s["flex_up_kw"][t] = 0.0
                s["flex_down_kw"][t] = 0.0
                continue

            soc_t = float(s["soc"])
            cap_kwh = float(s["battery_capacity_kwh"])
            min_soc = float(s["min_soc"])
            max_soc = float(s["max_soc"])
            target_soc = float(s["target_soc"])
            max_ch = float(s["max_charge_kw"])
            max_dis = float(s["max_discharge_kw"])
            eta_ch = float(s["charge_efficiency"])
            eta_dis = float(s["discharge_efficiency"])
            ramp = s["ramp_rate_kw_per_step"]
            prev_p = float(s["prev_exec_kw"])

            # Instantaneous battery SoC bounds for this step
            max_ch_soc = max(0.0, (max_soc - soc_t) * cap_kwh) / (dt_hours * eta_ch)
            max_dis_soc = max(0.0, (soc_t - min_soc) * cap_kwh) * eta_dis / dt_hours

            p_upper = min(max_ch, max_ch_soc)
            p_lower = -min(max_dis, max_dis_soc)

            if schedule_limit is not None:
                p_upper = min(p_upper, schedule_limit[t])
            if v2g_export_limit is not None:
                p_lower = max(p_lower, -v2g_export_limit[t])

            # Apply ISO 15118-20 ramp bounds relative to previous executed power
            if ramp is not None:
                ramp_f = float(ramp)
                p_upper_ramp = min(p_upper, prev_p + ramp_f)
                p_lower_ramp = max(p_lower, prev_p - ramp_f)
                if p_lower_ramp > p_upper_ramp:
                    # Hard physical SoC/schedule ceiling takes precedence
                    p_exec = _clamp(prev_p, p_lower, p_upper)
                    p_upper_eff = p_exec
                    p_lower_eff = p_exec
                else:
                    p_exec = _clamp(
                        float(s["proposed_full"][t]), p_lower_ramp, p_upper_ramp
                    )
                    p_upper_eff = p_upper_ramp
                    p_lower_eff = p_lower_ramp
            else:
                p_exec = _clamp(float(s["proposed_full"][t]), p_lower, p_upper)
                p_upper_eff = p_upper
                p_lower_eff = p_lower

            # Deadline-preserving lower bound for upward flexibility (laxity guard)
            rem_steps = dep - (t + 1)
            max_rem_charge_kwh = rem_steps * dt_hours * max_ch * eta_ch
            e_end_min_kwh = max(
                min_soc * cap_kwh,
                target_soc * cap_kwh - max_rem_charge_kwh,
            )
            de_min_kwh = e_end_min_kwh - soc_t * cap_kwh
            if de_min_kwh > 0.0:
                p_deadline_low = min(max_ch, de_min_kwh / (dt_hours * eta_ch))
            else:
                p_deadline_low = -((-de_min_kwh) * eta_dis / dt_hours)

            p_flex_low = max(p_lower_eff, p_deadline_low)
            step_candidates.append((s, p_exec, p_flex_low, p_upper_eff))

        # Enforce station-wide OCPP 2.0.1 ChargingSchedule aggregate cap
        if schedule_limit is not None:
            total_pos = sum(max(0.0, p_exec) for _, p_exec, _, _ in step_candidates)
            if total_pos > schedule_limit[t] + _EPS and total_pos > 0.0:
                scale = schedule_limit[t] / total_pos
                step_candidates = [
                    (s, p_exec * scale if p_exec > 0.0 else p_exec, p_low, p_high)
                    for s, p_exec, p_low, p_high in step_candidates
                ]

        # Enforce station-wide V2G export cap
        if v2g_export_limit is not None:
            total_neg = sum(max(0.0, -p_exec) for _, p_exec, _, _ in step_candidates)
            if total_neg > v2g_export_limit[t] + _EPS and total_neg > 0.0:
                scale = v2g_export_limit[t] / total_neg
                step_candidates = [
                    (s, p_exec * scale if p_exec < 0.0 else p_exec, p_low, p_high)
                    for s, p_exec, p_low, p_high in step_candidates
                ]

        step_net = 0.0
        step_ch = 0.0
        step_dis = 0.0
        sum_p_low = 0.0
        sum_p_high = 0.0

        for s, p_exec, p_low, p_high in step_candidates:
            cap_kwh = float(s["battery_capacity_kwh"])
            eta_ch = float(s["charge_efficiency"])
            eta_dis = float(s["discharge_efficiency"])
            soc_t = float(s["soc"])

            if p_exec >= 0.0:
                soc_next = soc_t + (p_exec * dt_hours * eta_ch) / cap_kwh
                step_ch += p_exec
            else:
                soc_next = soc_t + (p_exec * dt_hours / eta_dis) / cap_kwh
                step_dis += -p_exec

            soc_next = _clamp(soc_next, 0.0, 1.0)
            s["soc"] = soc_next
            s["prev_exec_kw"] = p_exec
            s["executed_kw"][t] = p_exec
            s["soc_trace"][t] = soc_next

            # Ensure flex bounds bracket p_exec
            p_low_eff = min(p_exec, p_low)
            p_high_eff = max(p_exec, p_high)

            # ADR 0001: reducing EV draw / increasing V2G injection = flex_up
            s["flex_up_kw"][t] = max(0.0, p_exec - p_low_eff)
            # ADR 0001: increasing EV draw / reducing V2G injection = flex_down
            s["flex_down_kw"][t] = max(0.0, p_high_eff - p_exec)

            step_net += p_exec
            sum_p_low += p_low_eff
            sum_p_high += p_high_eff

        # Apply aggregate OCPP / V2G station envelope to aggregate flexibility
        agg_p_high = (
            min(sum_p_high, schedule_limit[t])
            if schedule_limit is not None
            else sum_p_high
        )
        agg_p_low = (
            max(sum_p_low, -v2g_export_limit[t])
            if v2g_export_limit is not None
            else sum_p_low
        )

        agg_charge_kw[t] = step_ch
        agg_v2g_discharge_kw[t] = step_dis
        agg_net_power_kw[t] = step_net
        agg_flex_up_kw[t] = max(0.0, step_net - agg_p_low)
        agg_flex_down_kw[t] = max(0.0, agg_p_high - step_net)

    session_outputs: list[dict[str, Any]] = []
    for s in parsed_sessions:
        cap_kwh = float(s["battery_capacity_kwh"])
        target_soc = float(s["target_soc"])
        final_soc = float(s["soc"])
        delivered_shortfall = max(0.0, (target_soc - final_soc) * cap_kwh)
        session_outputs.append(
            {
                "session_id": s["session_id"],
                "arrival_step": s["arrival_step"],
                "departure_step": s["departure_step"],
                "is_v2g": s["is_v2g"],
                "required_energy_kwh": s["required_energy_kwh"],
                "dwell_hours": s["dwell_hours"],
                "laxity_hours": s["laxity_hours"],
                "infeasible": s["infeasible"],
                "shortfall_kwh": s["shortfall_kwh"],
                "delivered_shortfall_kwh": delivered_shortfall,
                "initial_soc": s["initial_soc"],
                "target_soc": target_soc,
                "final_soc": final_soc,
                "executed_profile_kw": s["executed_kw"],
                "soc_trace": s["soc_trace"],
                "flex_up_kw": s["flex_up_kw"],
                "flex_down_kw": s["flex_down_kw"],
            }
        )

    return {
        "horizon_steps": horizon_steps,
        "dt_hours": dt_hours,
        "sessions": session_outputs,
        "infeasible_session_ids": [
            s["session_id"] for s in session_outputs if s["infeasible"]
        ],
        "violations": violations,
        "has_violations": len(violations) > 0,
        "aggregate_charge_kw": agg_charge_kw,
        "aggregate_v2g_discharge_kw": agg_v2g_discharge_kw,
        "aggregate_net_power_kw": agg_net_power_kw,
        "flex_up_kw": agg_flex_up_kw,
        "flex_down_kw": agg_flex_down_kw,
        "total_charge_kwh": sum(agg_charge_kw) * dt_hours,
        "total_v2g_discharge_kwh": sum(agg_v2g_discharge_kw) * dt_hours,
        "total_net_kwh": sum(agg_net_power_kw) * dt_hours,
    }


# ---------------------------------------------------------------------------
# Internal BESS simulation helper for cross-carrier coordinator
# ---------------------------------------------------------------------------
def _simulate_bess_for_coordinator(
    bess_params: Mapping[str, Any],
    horizon_steps: int,
    dt_hours: float,
) -> dict[str, Any]:
    """Simulate BESS charge/discharge trajectory and ADR 0001 flexibility bounds."""
    cap_kwh = _require_positive(
        _get_float(bess_params, "capacity_kwh"), "bess.capacity_kwh"
    )
    min_soc = _require_unit_interval(
        _get_float(bess_params, "min_soc", default=0.1), "bess.min_soc"
    )
    max_soc = _require_unit_interval(
        _get_float(bess_params, "max_soc", default=0.9),
        "bess.max_soc",
        allow_zero=False,
    )
    if min_soc > max_soc:
        raise ValueError(
            f"bess.min_soc ({min_soc}) must be <= bess.max_soc ({max_soc})"
        )
    initial_soc = _require_unit_interval(
        _get_float(bess_params, "initial_soc", default=0.5), "bess.initial_soc"
    )
    if initial_soc < min_soc or initial_soc > max_soc:
        raise ValueError(
            f"bess.initial_soc ({initial_soc}) must lie in [{min_soc}, {max_soc}]"
        )
    max_ch_kw = _require_non_negative(
        _get_float(bess_params, "max_charge_kw"), "bess.max_charge_kw"
    )
    max_dis_kw = _require_non_negative(
        _get_float(bess_params, "max_discharge_kw"), "bess.max_discharge_kw"
    )
    eta_ch = _require_unit_interval(
        _get_float(bess_params, "charge_efficiency", default=0.95),
        "bess.charge_efficiency",
        allow_zero=False,
    )
    eta_dis = _require_unit_interval(
        _get_float(bess_params, "discharge_efficiency", default=0.95),
        "bess.discharge_efficiency",
        allow_zero=False,
    )

    # Positive dispatch_kw = discharging to site/grid; negative = charging
    dispatch_req = _get_float_series(
        bess_params,
        "dispatch_kw",
        expected_length=horizon_steps,
        allow_scalar=True,
        default_scalar=0.0,
    )

    e_min = min_soc * cap_kwh
    e_max = max_soc * cap_kwh
    e_init = initial_soc * cap_kwh
    energy = e_init

    charge_kw: list[float] = []
    discharge_kw: list[float] = []
    soc_series: list[float] = []
    flex_up_kw: list[float] = []
    flex_down_kw: list[float] = []

    for p_req in dispatch_req:
        max_dis_step = min(max_dis_kw, max(0.0, energy - e_min) * eta_dis / dt_hours)
        max_ch_step = min(max_ch_kw, max(0.0, e_max - energy) / (dt_hours * eta_ch))

        if p_req >= 0.0:
            p_dis = min(p_req, max_dis_step)
            p_ch = 0.0
        else:
            p_ch = min(-p_req, max_ch_step)
            p_dis = 0.0

        p_net = p_dis - p_ch
        energy = _clamp(
            energy + p_ch * dt_hours * eta_ch - (p_dis * dt_hours) / eta_dis,
            e_min,
            e_max,
        )

        # ADR 0001: increasing discharge / decreasing charge = flex_up; opposite = flex_down
        f_up = max(0.0, max_dis_step - p_net)
        f_down = max(0.0, max_ch_step + p_net)

        charge_kw.append(p_ch)
        discharge_kw.append(p_dis)
        soc_series.append(energy / cap_kwh)
        flex_up_kw.append(f_up)
        flex_down_kw.append(f_down)

    total_ch_kwh = sum(charge_kw) * dt_hours
    total_dis_kwh = sum(discharge_kw) * dt_hours
    balance_residual_kwh = (energy - e_init) - (
        total_ch_kwh * eta_ch - total_dis_kwh / eta_dis
    )

    return {
        "charge_kw": charge_kw,
        "discharge_kw": discharge_kw,
        "soc": soc_series,
        "flex_up_kw": flex_up_kw,
        "flex_down_kw": flex_down_kw,
        "total_charge_kwh": total_ch_kwh,
        "total_discharge_kwh": total_dis_kwh,
        "balance_residual_kwh": balance_residual_kwh,
        "energy_conserved": abs(balance_residual_kwh) < _CONSERVATION_TOL,
    }


# ---------------------------------------------------------------------------
# 5. Unified Multi-Energy Cross-Carrier Coordinator
# ---------------------------------------------------------------------------
def evaluate_sector_coupling_flexibility(params: Mapping[str, Any]) -> dict[str, Any]:
    """Coordinate multi-energy sector-coupling physics and aggregate ADR 0001 flexibility.

    Combines PV generation, BESS, EN 14511/14825 heat pump (with bivalent backup),
    sensible thermal storage, CHP cogeneration, P2X electrolyser + H2 buffer, and
    ISO 15118-20 / OCPP 2.0.1 EV smart charging / V2G sessions across a discrete
    multi-step horizon (e.g., 96 steps at ``dt_hours=0.25`` for 24h 15-min MTU).

    Computes per-step electricity, thermal, and hydrogen carrier balances, verifies
    all energy and mass conservation equations, and aggregates grid-centric ADR 0001
    ``flex_up_kw`` and ``flex_down_kw`` envelopes.

    Args:
        params: Input dictionary with keys:
            - ``horizon_steps`` (int, required, > 0): Number of steps.
            - ``dt_hours`` (float, default 0.25, > 0): Step duration (hours).
            - ``base_electric_load_kw`` (Sequence[float] | float, default 0.0): Base load (kW).
            - ``thermal_demand_kw`` (Sequence[float] | float, default 0.0): Thermal demand (kW).
            - ``pv_generation_kw`` (Sequence[float] | float, default 0.0): PV generation (kW).
            - ``bess`` (Mapping | None): Optional BESS parameters.
            - ``heat_pump`` (Mapping | None): Optional EN 14511/14825 heat pump parameters.
            - ``thermal_storage`` (Mapping | None): Optional sensible TES parameters.
            - ``chp`` (Mapping | None): Optional CHP cogeneration parameters.
            - ``p2x`` (Mapping | None): Optional P2X electrolyser + H2 storage parameters.
            - ``ev`` (Mapping | None): Optional ISO 15118-20 / OCPP 2.0.1 EV parameters.

    Returns:
        Dictionary containing ``horizon_steps``, ``dt_hours``, ``carriers`` (electricity,
        thermal, hydrogen balances), ``flex_up_kw``, ``flex_down_kw``, ``flex_by_asset``,
        ``subsystems``, ``energy_conservation``, and ``summary_kpis``.
    """
    horizon_steps = _get_int(params, "horizon_steps")
    if horizon_steps <= 0:
        raise ValueError(f"horizon_steps must be > 0, got {horizon_steps}")
    dt_hours = _require_positive(
        _get_float(params, "dt_hours", default=0.25), "dt_hours"
    )

    base_el_load = _get_float_series(
        params,
        "base_electric_load_kw",
        expected_length=horizon_steps,
        non_negative=True,
        allow_scalar=True,
        default_scalar=0.0,
    )
    thermal_demand = _get_float_series(
        params,
        "thermal_demand_kw",
        expected_length=horizon_steps,
        non_negative=True,
        allow_scalar=True,
        default_scalar=0.0,
    )
    pv_gen = _get_float_series(
        params,
        "pv_generation_kw",
        expected_length=horizon_steps,
        non_negative=True,
        allow_scalar=True,
        default_scalar=0.0,
    )

    zeros = [0.0] * horizon_steps
    subsystems: dict[str, Any] = {}

    # 1. BESS
    bess_cfg = params.get("bess")
    if bess_cfg is not None:
        if not isinstance(bess_cfg, Mapping):
            raise ValueError("bess must be a mapping")
        bess_res = _simulate_bess_for_coordinator(bess_cfg, horizon_steps, dt_hours)
        subsystems["bess"] = bess_res
        bess_ch_kw: list[float] = bess_res["charge_kw"]
        bess_dis_kw: list[float] = bess_res["discharge_kw"]
        bess_flex_up: list[float] = bess_res["flex_up_kw"]
        bess_flex_down: list[float] = bess_res["flex_down_kw"]
        bess_residual_kwh = float(bess_res["balance_residual_kwh"])
    else:
        bess_ch_kw = list(zeros)
        bess_dis_kw = list(zeros)
        bess_flex_up = list(zeros)
        bess_flex_down = list(zeros)
        bess_residual_kwh = 0.0

    # 2. CHP
    chp_cfg = params.get("chp")
    if chp_cfg is not None:
        if not isinstance(chp_cfg, Mapping):
            raise ValueError("chp must be a mapping")
        chp_in = dict(chp_cfg)
        chp_in["dt_hours"] = dt_hours
        if (
            len(_get_float_series(chp_in, "dispatch_electric_kw", non_negative=True))
            != horizon_steps
        ):
            raise ValueError(
                f"chp.dispatch_electric_kw length must equal horizon_steps ({horizon_steps})"
            )
        chp_res = simulate_chp_unit(chp_in)
        subsystems["chp"] = chp_res
        chp_el_kw: list[float] = chp_res["electric_kw"]
        chp_th_kw: list[float] = chp_res["thermal_kw"]
        chp_flex_up: list[float] = chp_res["flex_up_kw"]
        chp_flex_down: list[float] = chp_res["flex_down_kw"]
        chp_residual_kwh = float(chp_res["fuel_balance_residual_kwh"])
    else:
        chp_el_kw = list(zeros)
        chp_th_kw = list(zeros)
        chp_flex_up = list(zeros)
        chp_flex_down = list(zeros)
        chp_residual_kwh = 0.0

    # 3. Heat Pump (EN 14511 / EN 14825)
    hp_cfg = params.get("heat_pump")
    hp_el_kw = list(zeros)
    hp_backup_el_kw = list(zeros)
    hp_th_kw = list(zeros)
    hp_backup_th_kw = list(zeros)
    hp_cop_series = list(zeros)
    hp_cap_series = list(zeros)
    hp_cop_base_params: list[dict[str, Any]] = []

    if hp_cfg is not None:
        if not isinstance(hp_cfg, Mapping):
            raise ValueError("heat_pump must be a mapping")
        rated_hp_th = _require_positive(
            _get_float(hp_cfg, "rated_thermal_kw"), "heat_pump.rated_thermal_kw"
        )
        hp_source_series = _get_float_series(
            hp_cfg,
            "source_temp_c",
            expected_length=horizon_steps,
            allow_scalar=True,
        )
        hp_sink_series = _get_float_series(
            hp_cfg,
            "sink_temp_c",
            expected_length=horizon_steps,
            allow_scalar=True,
            default_scalar=45.0,
        )
        source_glide = _require_non_negative(
            _get_float(hp_cfg, "source_out_temp_delta_c", default=0.0),
            "heat_pump.source_out_temp_delta_c",
        )
        sink_glide = _require_non_negative(
            _get_float(hp_cfg, "sink_in_temp_delta_c", default=0.0),
            "heat_pump.sink_in_temp_delta_c",
        )
        hp_quality = _require_unit_interval(
            _get_float(hp_cfg, "quality_grade", default=_DEFAULT_QUALITY_GRADE),
            "heat_pump.quality_grade",
            allow_zero=False,
        )
        hp_cd = _require_unit_interval(
            _get_float(hp_cfg, "degradation_coeff", default=_DEFAULT_DEGRADATION_COEFF),
            "heat_pump.degradation_coeff",
        )
        hp_cop_min = _require_positive(
            _get_float(hp_cfg, "cop_min", default=_DEFAULT_COP_MIN),
            "heat_pump.cop_min",
        )
        hp_cop_max = _require_positive(
            _get_float(hp_cfg, "cop_max", default=_DEFAULT_COP_MAX),
            "heat_pump.cop_max",
        )
        biv_temp = _require_temp_c(
            _get_float(hp_cfg, "bivalent_temp_c", default=-7.0),
            "heat_pump.bivalent_temp_c",
        )
        ol_temp = _require_temp_c(
            _get_float(hp_cfg, "operation_limit_temp_c", default=-15.0),
            "heat_pump.operation_limit_temp_c",
        )
        if ol_temp > biv_temp:
            raise ValueError(
                f"heat_pump.operation_limit_temp_c ({ol_temp}) must be <= "
                f"bivalent_temp_c ({biv_temp})"
            )
        use_backup = _get_bool(hp_cfg, "enable_backup_heater", default=True)
        explicit_hp_th = (
            _get_float_series(
                hp_cfg,
                "thermal_dispatch_kw",
                expected_length=horizon_steps,
                non_negative=True,
                allow_scalar=True,
            )
            if hp_cfg.get("thermal_dispatch_kw") is not None
            else None
        )

        for t in range(horizon_steps):
            t_src = hp_source_series[t]
            t_snk = hp_sink_series[t]
            if t_src < ol_temp:
                cap_t = 0.0
            elif t_src < biv_temp:
                span = biv_temp - ol_temp
                cap_t = (
                    rated_hp_th * _clamp((t_src - ol_temp) / span, 0.0, 1.0)
                    if span > 0.0
                    else 0.0
                )
            else:
                cap_t = rated_hp_th

            hp_cap_series[t] = cap_t
            target_th = (
                explicit_hp_th[t]
                if explicit_hp_th is not None
                else max(0.0, thermal_demand[t] - chp_th_kw[t])
            )
            q_hp = min(target_th, cap_t)
            q_bak = max(0.0, target_th - q_hp) if use_backup else 0.0

            # Base COP parameters (full-load at CR=1.0) reused for part-load flex deltas
            base_cop_params: dict[str, Any] = {
                "source_temp_c": t_src,
                "sink_temp_c": t_snk,
                "quality_grade": hp_quality,
                "part_load_ratio": 1.0,
                "degradation_coeff": hp_cd,
                "cop_min": hp_cop_min,
                "cop_max": hp_cop_max,
            }
            if source_glide > 0.0:
                base_cop_params["source_out_temp_c"] = t_src - source_glide
            if sink_glide > 0.0:
                base_cop_params["sink_in_temp_c"] = t_snk - sink_glide
            hp_cop_base_params.append(base_cop_params)
            fl_cop = float(compute_heat_pump_cop(base_cop_params)["cop"])

            if q_hp > 0.0 and cap_t > 0.0:
                cr = _clamp(q_hp / cap_t, _EPS, 1.0)
                pl_params = dict(base_cop_params)
                pl_params["part_load_ratio"] = cr
                cop_t = float(compute_heat_pump_cop(pl_params)["cop"])
                hp_cop_series[t] = cop_t
                hp_el_kw[t] = q_hp / cop_t
            else:
                hp_cop_series[t] = fl_cop
                hp_el_kw[t] = 0.0

            hp_th_kw[t] = q_hp
            hp_backup_th_kw[t] = q_bak
            hp_backup_el_kw[t] = q_bak  # COP = 1.0

        subsystems["heat_pump"] = {
            "thermal_kw": hp_th_kw,
            "backup_thermal_kw": hp_backup_th_kw,
            "electric_kw": hp_el_kw,
            "backup_electric_kw": hp_backup_el_kw,
            "cop": hp_cop_series,
            "available_capacity_kw": hp_cap_series,
            "total_thermal_kwh": sum(hp_th_kw) * dt_hours,
            "total_backup_thermal_kwh": sum(hp_backup_th_kw) * dt_hours,
            "total_electric_kwh": sum(hp_el_kw) * dt_hours,
            "total_backup_electric_kwh": sum(hp_backup_el_kw) * dt_hours,
        }

    # 4. Sensible Thermal Storage
    tes_cfg = params.get("thermal_storage")
    if tes_cfg is not None:
        if not isinstance(tes_cfg, Mapping):
            raise ValueError("thermal_storage must be a mapping")
        tes_in = dict(tes_cfg)
        tes_in["dt_hours"] = dt_hours
        if tes_in.get("charge_request_kw") is None:
            tes_in["charge_request_kw"] = [
                max(
                    0.0,
                    hp_th_kw[t] + hp_backup_th_kw[t] + chp_th_kw[t] - thermal_demand[t],
                )
                for t in range(horizon_steps)
            ]
        if tes_in.get("discharge_request_kw") is None:
            tes_in["discharge_request_kw"] = [
                max(
                    0.0,
                    thermal_demand[t]
                    - (hp_th_kw[t] + hp_backup_th_kw[t] + chp_th_kw[t]),
                )
                for t in range(horizon_steps)
            ]
        if (
            len(_get_float_series(tes_in, "charge_request_kw", non_negative=True))
            != horizon_steps
        ):
            raise ValueError(
                f"thermal_storage.charge_request_kw length must equal horizon_steps ({horizon_steps})"
            )
        tes_res = simulate_thermal_storage(tes_in)
        subsystems["thermal_storage"] = tes_res
        tes_ch_kw: list[float] = tes_res["charge_kw"]
        tes_dis_kw: list[float] = tes_res["discharge_kw"]
        tes_ch_headroom: list[float] = tes_res["charge_flex_headroom_kw"]
        tes_dis_headroom: list[float] = tes_res["discharge_flex_headroom_kw"]
        tes_residual_kwh = float(tes_res["balance_residual_kwh"])
    else:
        tes_ch_kw = list(zeros)
        tes_dis_kw = list(zeros)
        tes_ch_headroom = list(zeros)
        tes_dis_headroom = list(zeros)
        tes_residual_kwh = 0.0

    # Compute heat pump ADR 0001 flexibility (coupled with TES headroom when TES is present)
    hp_flex_up = list(zeros)
    hp_flex_down = list(zeros)
    if hp_cfg is not None:
        require_tes_backing = (
            _get_bool(hp_cfg, "require_tes_backing", default=True)
            if tes_cfg is not None
            else False
        )

        def _hp_electric_at(step: int, q_target: float, cap_kw: float) -> float:
            if q_target <= 0.0 or cap_kw <= 0.0:
                return 0.0
            cr_new = _clamp(q_target / cap_kw, _EPS, 1.0)
            target_params = dict(hp_cop_base_params[step])
            target_params["part_load_ratio"] = cr_new
            cop_target = float(compute_heat_pump_cop(target_params)["cop"])
            return q_target / cop_target if cop_target > 0.0 else 0.0

        for t in range(horizon_steps):
            cap_t = hp_cap_series[t]

            if require_tes_backing:
                # Upward flex: TES discharge headroom replaces HP/backup heat without comfort loss
                avail_dis = tes_dis_headroom[t]
                q_bak_off = min(hp_backup_th_kw[t], avail_dis)
                rem_dis = max(0.0, avail_dis - q_bak_off)
                q_hp_off = min(hp_th_kw[t], rem_dis)
                q_down_target = max(0.0, hp_th_kw[t] - q_hp_off)
                p_el_low = _hp_electric_at(t, q_down_target, cap_t)
                hp_up = q_bak_off + max(0.0, hp_el_kw[t] - p_el_low)

                # Downward flex: HP ramps up to store extra heat into TES charge headroom
                q_hp_extra = min(max(0.0, cap_t - hp_th_kw[t]), tes_ch_headroom[t])
                q_up_target = hp_th_kw[t] + q_hp_extra
                p_el_high = _hp_electric_at(t, q_up_target, cap_t)
                hp_down = max(0.0, p_el_high - hp_el_kw[t])
            else:
                hp_up = hp_el_kw[t] + hp_backup_el_kw[t]
                q_hp_extra = max(0.0, cap_t - hp_th_kw[t])
                q_up_target = hp_th_kw[t] + q_hp_extra
                p_el_high = _hp_electric_at(t, q_up_target, cap_t)
                hp_down = max(0.0, p_el_high - hp_el_kw[t])

            hp_flex_up[t] = max(0.0, hp_up)
            hp_flex_down[t] = max(0.0, hp_down)

    # 5. P2X Electrolyser & H2 Buffer
    p2x_cfg = params.get("p2x")
    if p2x_cfg is not None:
        if not isinstance(p2x_cfg, Mapping):
            raise ValueError("p2x must be a mapping")
        p2x_in = dict(p2x_cfg)
        p2x_in["dt_hours"] = dt_hours
        if (
            len(
                _get_float_series(
                    p2x_in, "electric_input_request_kw", non_negative=True
                )
            )
            != horizon_steps
        ):
            raise ValueError(
                f"p2x.electric_input_request_kw length must equal horizon_steps ({horizon_steps})"
            )
        p2x_res = simulate_p2x_electrolyser(p2x_in)
        subsystems["p2x"] = p2x_res
        p2x_el_kw: list[float] = p2x_res["electric_input_kw"]
        p2x_flex_up: list[float] = p2x_res["flex_up_kw"]
        p2x_flex_down: list[float] = p2x_res["flex_down_kw"]
        h2_produced_kg: list[float] = p2x_res["h2_produced_kg"]
        h2_delivered_kg: list[float] = p2x_res["h2_delivered_kg"]
        h2_shortfall_kg: list[float] = p2x_res["h2_shortfall_kg"]
        h2_inventory_kg: list[float] = p2x_res["h2_inventory_kg"]
        h2_mass_residual_kg = float(p2x_res["mass_balance_residual_kg"])
    else:
        p2x_el_kw = list(zeros)
        p2x_flex_up = list(zeros)
        p2x_flex_down = list(zeros)
        h2_produced_kg = list(zeros)
        h2_delivered_kg = list(zeros)
        h2_shortfall_kg = list(zeros)
        h2_inventory_kg = list(zeros)
        h2_mass_residual_kg = 0.0

    # 6. EV Smart Charging / V2G
    ev_cfg = params.get("ev")
    if ev_cfg is not None:
        if not isinstance(ev_cfg, Mapping):
            raise ValueError("ev must be a mapping")
        ev_in = dict(ev_cfg)
        ev_in["horizon_steps"] = horizon_steps
        ev_in["dt_hours"] = dt_hours
        ev_res = evaluate_ev_charging_sessions(ev_in)
        subsystems["ev"] = ev_res
        ev_ch_kw: list[float] = ev_res["aggregate_charge_kw"]
        ev_v2g_kw: list[float] = ev_res["aggregate_v2g_discharge_kw"]
        ev_flex_up: list[float] = ev_res["flex_up_kw"]
        ev_flex_down: list[float] = ev_res["flex_down_kw"]
    else:
        ev_ch_kw = list(zeros)
        ev_v2g_kw = list(zeros)
        ev_flex_up = list(zeros)
        ev_flex_down = list(zeros)

    # 7. Cross-Carrier Balances & Aggregate ADR 0001 Flexibility Envelopes
    el_gen_kw: list[float] = []
    el_load_kw: list[float] = []
    net_grid_kw: list[float] = []
    grid_import_kw: list[float] = []
    grid_export_kw: list[float] = []

    th_supply_kw: list[float] = []
    th_use_kw: list[float] = []
    th_deficit_kw: list[float] = []
    th_surplus_kw: list[float] = []

    pv_flex_up = list(zeros)
    pv_flex_down = list(pv_gen)

    total_flex_up_kw: list[float] = []
    total_flex_down_kw: list[float] = []

    el_residual_kwh = 0.0
    th_residual_kwh = 0.0

    for t in range(horizon_steps):
        p_gen = pv_gen[t] + chp_el_kw[t] + bess_dis_kw[t] + ev_v2g_kw[t]
        p_load = (
            base_el_load[t]
            + hp_el_kw[t]
            + hp_backup_el_kw[t]
            + p2x_el_kw[t]
            + bess_ch_kw[t]
            + ev_ch_kw[t]
        )
        p_net = p_load - p_gen
        p_imp = max(0.0, p_net)
        p_exp = max(0.0, -p_net)
        el_residual_kwh += ((p_gen + p_imp - p_exp) - p_load) * dt_hours

        el_gen_kw.append(p_gen)
        el_load_kw.append(p_load)
        net_grid_kw.append(p_net)
        grid_import_kw.append(p_imp)
        grid_export_kw.append(p_exp)

        q_sup = hp_th_kw[t] + hp_backup_th_kw[t] + chp_th_kw[t] + tes_dis_kw[t]
        q_use = thermal_demand[t] + tes_ch_kw[t]
        q_def = max(0.0, q_use - q_sup)
        q_sur = max(0.0, q_sup - q_use)
        th_residual_kwh += ((q_sup + q_def - q_sur) - q_use) * dt_hours

        th_supply_kw.append(q_sup)
        th_use_kw.append(q_use)
        th_deficit_kw.append(q_def)
        th_surplus_kw.append(q_sur)

        total_flex_up_kw.append(
            pv_flex_up[t]
            + bess_flex_up[t]
            + hp_flex_up[t]
            + chp_flex_up[t]
            + p2x_flex_up[t]
            + ev_flex_up[t]
        )
        total_flex_down_kw.append(
            pv_flex_down[t]
            + bess_flex_down[t]
            + hp_flex_down[t]
            + chp_flex_down[t]
            + p2x_flex_down[t]
            + ev_flex_down[t]
        )

    total_pv_kwh = sum(pv_gen) * dt_hours
    total_grid_import_kwh = sum(grid_import_kw) * dt_hours
    total_grid_export_kwh = sum(grid_export_kw) * dt_hours
    total_el_load_kwh = sum(el_load_kw) * dt_hours
    total_el_gen_kwh = sum(el_gen_kw) * dt_hours
    self_consumed_kwh = max(0.0, total_el_gen_kwh - total_grid_export_kwh)
    self_consumption_ratio = (
        _clamp(self_consumed_kwh / total_el_gen_kwh, 0.0, 1.0)
        if total_el_gen_kwh > 0.0
        else 0.0
    )

    energy_conservation = {
        "electric_residual_kwh": el_residual_kwh,
        "thermal_residual_kwh": th_residual_kwh,
        "tes_residual_kwh": tes_residual_kwh,
        "bess_residual_kwh": bess_residual_kwh,
        "chp_fuel_residual_kwh": chp_residual_kwh,
        "h2_mass_residual_kg": h2_mass_residual_kg,
        "all_conserved": all(
            abs(v) < _CONSERVATION_TOL
            for v in (
                el_residual_kwh,
                th_residual_kwh,
                tes_residual_kwh,
                bess_residual_kwh,
                chp_residual_kwh,
                h2_mass_residual_kg,
            )
        ),
    }

    summary_kpis = {
        "total_pv_kwh": total_pv_kwh,
        "total_electric_generation_kwh": total_el_gen_kwh,
        "total_electric_load_kwh": total_el_load_kwh,
        "total_grid_import_kwh": total_grid_import_kwh,
        "total_grid_export_kwh": total_grid_export_kwh,
        "self_consumption_ratio": self_consumption_ratio,
        "total_thermal_demand_kwh": sum(thermal_demand) * dt_hours,
        "total_thermal_supply_kwh": sum(th_supply_kw) * dt_hours,
        "total_thermal_deficit_kwh": sum(th_deficit_kw) * dt_hours,
        "total_thermal_surplus_kwh": sum(th_surplus_kw) * dt_hours,
        "total_h2_produced_kg": sum(h2_produced_kg),
        "total_h2_delivered_kg": sum(h2_delivered_kg),
        "total_h2_shortfall_kg": sum(h2_shortfall_kg),
        "peak_flex_up_kw": max(total_flex_up_kw),
        "peak_flex_down_kw": max(total_flex_down_kw),
        "mean_flex_up_kw": sum(total_flex_up_kw) / horizon_steps,
        "mean_flex_down_kw": sum(total_flex_down_kw) / horizon_steps,
        "total_flex_up_kwh": sum(total_flex_up_kw) * dt_hours,
        "total_flex_down_kwh": sum(total_flex_down_kw) * dt_hours,
    }

    return {
        "horizon_steps": horizon_steps,
        "dt_hours": dt_hours,
        "carriers": {
            "electricity": {
                "generation_kw": el_gen_kw,
                "load_kw": el_load_kw,
                "net_grid_kw": net_grid_kw,
                "grid_import_kw": grid_import_kw,
                "grid_export_kw": grid_export_kw,
            },
            "thermal": {
                "demand_kw": thermal_demand,
                "supply_kw": th_supply_kw,
                "use_kw": th_use_kw,
                "deficit_kw": th_deficit_kw,
                "surplus_kw": th_surplus_kw,
            },
            "hydrogen": {
                "produced_kg": h2_produced_kg,
                "delivered_kg": h2_delivered_kg,
                "shortfall_kg": h2_shortfall_kg,
                "inventory_kg": h2_inventory_kg,
            },
        },
        "flex_up_kw": total_flex_up_kw,
        "flex_down_kw": total_flex_down_kw,
        "flex_by_asset": {
            "pv": {"flex_up_kw": pv_flex_up, "flex_down_kw": pv_flex_down},
            "bess": {"flex_up_kw": bess_flex_up, "flex_down_kw": bess_flex_down},
            "heat_pump": {"flex_up_kw": hp_flex_up, "flex_down_kw": hp_flex_down},
            "chp": {"flex_up_kw": chp_flex_up, "flex_down_kw": chp_flex_down},
            "p2x": {"flex_up_kw": p2x_flex_up, "flex_down_kw": p2x_flex_down},
            "ev": {"flex_up_kw": ev_flex_up, "flex_down_kw": ev_flex_down},
        },
        "subsystems": subsystems,
        "energy_conservation": energy_conservation,
        "summary_kpis": summary_kpis,
    }
