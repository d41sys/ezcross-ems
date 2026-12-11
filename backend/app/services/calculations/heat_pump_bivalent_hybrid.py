"""EN 14825 / NEN 7120 hybrid bivalent heat pump & condensing boiler engine.

Pure calculation module (stdlib-only, zero DB/IO, deterministic dict in / dict out).

Physical & economic model summary
---------------------------------
1. **Weather-compensated heating curve** (EN 14825 / NEN 7120):
   Supply temperature ``t_supply_c(t_amb)`` interpolates linearly between
   ``(t_design_outdoor_c -> t_supply_max_c)`` and
   ``(t_heating_cutoff_c -> t_supply_min_c)``, clamped to
   ``[t_supply_min_c, t_supply_max_c]``. Return temperature is
   ``t_return_c = t_supply_c - delta_t_emitter_k``.
2. **Air-source heat pump capacity & COP**:
   - Maximum thermal output ``q_hp_max(t_amb)`` is ``0.0`` below ``t_hp_cutoff_c``
     (EN 14825 TOL) and linearly derates relative to the rating point
     ``t_rating_c`` (default ``7.0 °C``), clamped to
     ``[0.0, hp_rated_thermal_kw * hp_max_capacity_multiplier]``.
   - Carnot-Lorentz COP from ``t_amb`` to ``t_supply_c`` (guarding tiny, zero, or
     negative temperature lifts via ``hp_min_temp_lift_k``) multiplied by a smooth
     Gaussian frosting/defrost penalty centered around ``defrost_center_c``
     (default ``0.5 °C``, ``sigma = 3.0 K`` spanning ``[-5 °C, +5 °C]``), clamped
     to ``[hp_cop_min, hp_cop_max]``.
3. **Condensing gas boiler efficiency (HHV basis)**:
   Explicitly defined on Higher Heating Value (HHV / gross calorific value,
   NL NEN 7120 *bovenwaarde*), strictly bounded in ``(0, 1.0]``. Efficiency ramps
   smoothly via a C1 cosine curve from ``boiler_eta_non_condensing`` at or above
   the flue-gas dew point (``55.0 °C``) up to ``boiler_eta_condensing_max`` at or
   below ``boiler_condensing_full_return_c`` (``30.0 °C``).
4. **Operating strategies compared on the identical horizon**:
   - ``boiler_only``: condensing gas boiler baseline (HP off).
   - ``bivalent_alternative``: EN 14825 alternating mode — HP operates alone when
     ``t_amb >= t_bivalent_c`` and ``q_hp_max(t_amb) >= heat_demand_kw``;
     otherwise the condensing boiler operates alone (zero simultaneous runtime).
   - ``bivalent_parallel``: HP supplies base load up to ``q_hp_max(t_amb)`` and
     the condensing boiler tops up any remaining peak thermal demand.
   - ``price_optimal_hybrid``: exact global minimum-cost dispatch across
     sequential behind-the-meter PV tranches
     (``curtailed_pv (0.0) -> exportable_pv (p_exp) -> grid_import (p_imp_eff)``),
     correctly handling non-convex negative electricity prices without ever
     skipping physical PV self-consumption, plus exact O(N log N) parametric
     peak-cap optimization when ``demand_charge_eur_per_kw > 0``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level EN 14825 / NEN 7120 default constants (with physical units)
# ---------------------------------------------------------------------------
_KELVIN_OFFSET: float = 273.15
_EFFICIENCY_BASIS: str = "HHV"
_BIVALENT_ALTERNATIVE_DEFINITION: str = (
    "EN 14825 alternating mode: HP alone when t_amb >= t_bivalent_c and "
    "q_hp_max >= heat_demand_kw; otherwise condensing boiler alone."
)

_DEFAULT_STEP_HOURS: float = 1.0  # h
_DEFAULT_T_DESIGN_OUTDOOR_C: float = -10.0  # °C (NL design winter day)
_DEFAULT_T_HEATING_CUTOFF_C: float = 16.0  # °C (heating curve balance point)
_DEFAULT_T_SUPPLY_MAX_C: float = 55.0  # °C (design supply water temp)
_DEFAULT_T_SUPPLY_MIN_C: float = 30.0  # °C (mild-weather supply water temp)
_DEFAULT_DELTA_T_EMITTER_K: float = 7.0  # K (supply-to-return emitter ΔT)

_DEFAULT_T_RATING_C: float = 7.0  # °C (EN 14511 / EN 14825 A7 rating point)
_DEFAULT_HP_CAPACITY_SLOPE_PER_K: float = 0.025  # 1/K thermal capacity derating
_DEFAULT_HP_MAX_CAPACITY_MULTIPLIER: float = 1.15  # upper cap ratio vs rated
_DEFAULT_T_HP_CUTOFF_C: float = -15.0  # °C (EN 14825 TOL operating limit)

_DEFAULT_HP_CARNOT_EFFICIENCY: float = 0.45  # Lorentz / Carnot quality factor
_DEFAULT_HP_COP_MIN: float = 1.0  # dimensionless
_DEFAULT_HP_COP_MAX: float = 7.0  # dimensionless
_DEFAULT_HP_MIN_TEMP_LIFT_K: float = 5.0  # K (guards zero/negative lift)
_DEFAULT_DEFROST_PENALTY_MAX: float = 0.12  # fractional COP dip at peak frost
_DEFAULT_DEFROST_CENTER_C: float = 0.5  # °C (frosting peak outdoor temp)
_DEFAULT_DEFROST_SIGMA_C: float = 3.0  # K (Gaussian half-width across [-5, +5])

_DEFAULT_BOILER_ETA_NON_CONDENSING: float = 0.86  # HHV efficiency (T_ret >= 55°C)
_DEFAULT_BOILER_ETA_CONDENSING_MAX: float = 0.96  # HHV efficiency (T_ret <= 30°C)
_DEFAULT_BOILER_DEW_POINT_C: float = 55.0  # °C (natural gas flue dew point)
_DEFAULT_BOILER_CONDENSING_FULL_RETURN_C: float = 30.0  # °C (full condensation)

_DEFAULT_GAS_EMISSION_FACTOR_KG_PER_KWH: float = 0.182  # kgCO2/kWh_HHV (NL gas)
_DEFAULT_ELEC_EMISSION_FACTOR_KG_PER_KWH: float = 0.30  # kgCO2/kWh_e (NL grid)
_DEFAULT_CARBON_PRICE_EUR_PER_TON: float = 0.0  # EUR/tCO2
_DEFAULT_DEMAND_CHARGE_EUR_PER_KW: float = 0.0  # EUR/kW peak grid import

_STRATEGY_NAMES: tuple[str, ...] = (
    "boiler_only",
    "bivalent_alternative",
    "bivalent_parallel",
    "price_optimal_hybrid",
)


# ---------------------------------------------------------------------------
# Internal typed config & validated series container
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _HybridConfig:
    step_hours: float
    hp_rated_thermal_kw: float
    boiler_rated_thermal_kw: float
    t_design_outdoor_c: float
    t_heating_cutoff_c: float
    t_supply_max_c: float
    t_supply_min_c: float
    delta_t_emitter_k: float
    t_rating_c: float
    hp_capacity_slope_per_k: float
    hp_max_capacity_multiplier: float
    t_hp_cutoff_c: float
    hp_carnot_efficiency: float
    hp_cop_min: float
    hp_cop_max: float
    hp_min_temp_lift_k: float
    defrost_penalty_max: float
    defrost_center_c: float
    defrost_sigma_c: float
    boiler_eta_non_condensing: float
    boiler_eta_condensing_max: float
    boiler_dew_point_c: float
    boiler_condensing_full_return_c: float
    gas_emission_factor_kg_per_kwh: float
    include_elec_carbon_cost: bool
    pv_curtailment_allowed: bool
    max_grid_export_kw: float | None
    demand_charge_eur_per_kw: float
    design_heat_load_kw: float
    t_bivalent_override_c: float | None
    include_timeseries: bool


@dataclass(frozen=True)
class _StepPhysics:
    t_supply_c: list[float]
    t_return_c: list[float]
    q_hp_max_kw: list[float]
    hp_cop: list[float]
    eta_boiler: list[float]
    p_elec_eff: list[float]
    p_gas_eff: list[float]
    cop_econ: list[float | None]
    cop_co2: list[float | None]


# ---------------------------------------------------------------------------
# Validation & numerical helpers
# ---------------------------------------------------------------------------
def _tol(scale: float) -> float:
    """Magnitude-scaled numerical tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


def _validate_finite_float(value: Any, name: str) -> float:
    """Validate that ``value`` is a finite real number (rejecting bool/NaN/Inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"'{name}' must be a finite real number, got {type(value).__name__}"
        )
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"'{name}' must be finite, got {value!r}")
    return val


def _validate_bool(value: Any, name: str) -> bool:
    """Validate strict boolean parameter."""
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a bool, got {type(value).__name__}")
    return value


def _validate_sequence(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    strictly_greater_than: float | None = None,
) -> list[float]:
    """Validate a non-empty sequence of finite floats."""
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Sequence
    ):
        raise ValueError(f"'{name}' must be a non-empty sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"'{name}' must not be empty")
    out: list[float] = []
    for idx, item in enumerate(value):
        v = _validate_finite_float(item, f"{name}[{idx}]")
        if min_value is not None and v < min_value:
            raise ValueError(f"'{name}[{idx}]' must be >= {min_value}, got {v}")
        if strictly_greater_than is not None and v <= strictly_greater_than:
            raise ValueError(
                f"'{name}[{idx}]' must be > {strictly_greater_than}, got {v}"
            )
        out.append(v)
    return out


def _validate_series_or_scalar(
    value: Any,
    name: str,
    n_steps: int,
    *,
    min_value: float | None = None,
) -> list[float]:
    """Validate a scalar (broadcast to ``n_steps``) or sequence of length ``n_steps``."""
    if isinstance(value, bool):
        raise ValueError(f"'{name}' must be a finite number or sequence, got bool")
    if isinstance(value, (int, float)):
        v = _validate_finite_float(value, name)
        if min_value is not None and v < min_value:
            raise ValueError(f"'{name}' must be >= {min_value}, got {v}")
        return [v] * n_steps
    seq = _validate_sequence(value, name, min_value=min_value)
    if len(seq) != n_steps:
        raise ValueError(
            f"'{name}' length ({len(seq)}) must match horizon length ({n_steps})"
        )
    return seq


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


# ---------------------------------------------------------------------------
# Public physics & analytical switchover functions
# ---------------------------------------------------------------------------
def calculate_weather_compensated_temperatures(
    t_amb_c: float,
    *,
    t_design_outdoor_c: float = _DEFAULT_T_DESIGN_OUTDOOR_C,
    t_heating_cutoff_c: float = _DEFAULT_T_HEATING_CUTOFF_C,
    t_supply_max_c: float = _DEFAULT_T_SUPPLY_MAX_C,
    t_supply_min_c: float = _DEFAULT_T_SUPPLY_MIN_C,
    delta_t_emitter_k: float = _DEFAULT_DELTA_T_EMITTER_K,
) -> dict[str, float]:
    """Compute weather-compensated supply and return water temperatures (°C).

    Interpolates supply water temperature linearly between
    ``(t_design_outdoor_c -> t_supply_max_c)`` and
    ``(t_heating_cutoff_c -> t_supply_min_c)``, clamped to
    ``[t_supply_min_c, t_supply_max_c]``, with
    ``t_return_c = t_supply_c - delta_t_emitter_k``.
    """
    t_amb = _validate_finite_float(t_amb_c, "t_amb_c")
    if t_amb <= -_KELVIN_OFFSET:
        raise ValueError("'t_amb_c' must be > -273.15 °C")
    t_design = _validate_finite_float(t_design_outdoor_c, "t_design_outdoor_c")
    t_cutoff = _validate_finite_float(t_heating_cutoff_c, "t_heating_cutoff_c")
    t_sup_max = _validate_finite_float(t_supply_max_c, "t_supply_max_c")
    t_sup_min = _validate_finite_float(t_supply_min_c, "t_supply_min_c")
    dt_emit = _validate_finite_float(delta_t_emitter_k, "delta_t_emitter_k")

    if t_design <= -_KELVIN_OFFSET or t_cutoff <= -_KELVIN_OFFSET:
        raise ValueError("Outdoor design/cutoff temperatures must be > -273.15 °C")
    if t_design >= t_cutoff:
        raise ValueError(
            "'t_design_outdoor_c' must be strictly less than 't_heating_cutoff_c'"
        )
    if t_sup_min <= 0.0 or t_sup_max > 95.0 or t_sup_min > t_sup_max:
        raise ValueError(
            "Supply temperatures must satisfy 0.0 < t_supply_min_c <= t_supply_max_c <= 95.0"
        )
    if dt_emit < 0.0 or dt_emit >= t_sup_min:
        raise ValueError(
            "'delta_t_emitter_k' must satisfy 0.0 <= delta_t_emitter_k < t_supply_min_c"
        )

    u = _clamp((t_cutoff - t_amb) / (t_cutoff - t_design), 0.0, 1.0)
    t_supply = t_sup_min + u * (t_sup_max - t_sup_min)
    t_return = t_supply - dt_emit
    return {"t_supply_c": t_supply, "t_return_c": t_return}


def calculate_hp_max_thermal_kw(
    t_amb_c: float,
    *,
    hp_rated_thermal_kw: float,
    t_rating_c: float = _DEFAULT_T_RATING_C,
    hp_capacity_slope_per_k: float = _DEFAULT_HP_CAPACITY_SLOPE_PER_K,
    hp_max_capacity_multiplier: float = _DEFAULT_HP_MAX_CAPACITY_MULTIPLIER,
    t_hp_cutoff_c: float = _DEFAULT_T_HP_CUTOFF_C,
) -> float:
    """Compute air-source HP maximum thermal output (kW_th) at outdoor temp ``t_amb_c`` (°C).

    Returns ``0.0`` below ``t_hp_cutoff_c`` (EN 14825 TOL); otherwise linearly
    derates from ``hp_rated_thermal_kw`` at ``t_rating_c`` clamped to
    ``[0.0, hp_rated_thermal_kw * hp_max_capacity_multiplier]``.
    """
    t_amb = _validate_finite_float(t_amb_c, "t_amb_c")
    if t_amb <= -_KELVIN_OFFSET:
        raise ValueError("'t_amb_c' must be > -273.15 °C")
    q_rated = _validate_finite_float(hp_rated_thermal_kw, "hp_rated_thermal_kw")
    t_rat = _validate_finite_float(t_rating_c, "t_rating_c")
    slope = _validate_finite_float(hp_capacity_slope_per_k, "hp_capacity_slope_per_k")
    max_mult = _validate_finite_float(
        hp_max_capacity_multiplier, "hp_max_capacity_multiplier"
    )
    t_cut = _validate_finite_float(t_hp_cutoff_c, "t_hp_cutoff_c")

    if q_rated < 0.0:
        raise ValueError("'hp_rated_thermal_kw' must be >= 0.0")
    if slope < 0.0:
        raise ValueError("'hp_capacity_slope_per_k' must be >= 0.0")
    if max_mult < 1.0:
        raise ValueError("'hp_max_capacity_multiplier' must be >= 1.0")
    if t_cut <= -_KELVIN_OFFSET or t_rat <= -_KELVIN_OFFSET:
        raise ValueError("'t_hp_cutoff_c' and 't_rating_c' must be > -273.15 °C")

    if q_rated == 0.0 or t_amb < t_cut:
        return 0.0
    factor = _clamp(1.0 + slope * (t_amb - t_rat), 0.0, max_mult)
    return q_rated * factor


def calculate_hp_cop(
    t_amb_c: float,
    t_supply_c: float,
    *,
    hp_carnot_efficiency: float = _DEFAULT_HP_CARNOT_EFFICIENCY,
    hp_cop_min: float = _DEFAULT_HP_COP_MIN,
    hp_cop_max: float = _DEFAULT_HP_COP_MAX,
    hp_min_temp_lift_k: float = _DEFAULT_HP_MIN_TEMP_LIFT_K,
    defrost_penalty_max: float = _DEFAULT_DEFROST_PENALTY_MAX,
    defrost_center_c: float = _DEFAULT_DEFROST_CENTER_C,
    defrost_sigma_c: float = _DEFAULT_DEFROST_SIGMA_C,
) -> float:
    """Compute EN 14825 Carnot-Lorentz HP COP with smooth frosting/defrost derating.

    Args:
        t_amb_c: Outdoor air source temperature (°C).
        t_supply_c: Heating water supply sink temperature (°C).
        hp_carnot_efficiency: Lorentz / Carnot quality factor in ``(0, 1]``.
        hp_cop_min: Minimum COP floor (``>= 1.0``).
        hp_cop_max: Maximum COP ceiling (``>= hp_cop_min``).
        hp_min_temp_lift_k: Minimum guarded lift (K, ``> 0.0``) preventing
            singularities when ``t_supply_c <= t_amb_c``.
        defrost_penalty_max: Peak fractional frosting/defrost COP loss in ``[0, 1)``.
        defrost_center_c: Ambient temperature of peak frosting penalty (°C).
        defrost_sigma_c: Gaussian width of frosting zone (K, ``> 0.0``).

    Returns:
        Effective COP clamped to ``[hp_cop_min, hp_cop_max]``.
    """
    t_amb = _validate_finite_float(t_amb_c, "t_amb_c")
    t_sup = _validate_finite_float(t_supply_c, "t_supply_c")
    if t_amb <= -_KELVIN_OFFSET or t_sup <= -_KELVIN_OFFSET:
        raise ValueError("'t_amb_c' and 't_supply_c' must be > -273.15 °C")
    eta_carnot = _validate_finite_float(hp_carnot_efficiency, "hp_carnot_efficiency")
    cop_min = _validate_finite_float(hp_cop_min, "hp_cop_min")
    cop_max = _validate_finite_float(hp_cop_max, "hp_cop_max")
    min_lift = _validate_finite_float(hp_min_temp_lift_k, "hp_min_temp_lift_k")
    defrost_max = _validate_finite_float(defrost_penalty_max, "defrost_penalty_max")
    defrost_ctr = _validate_finite_float(defrost_center_c, "defrost_center_c")
    defrost_sig = _validate_finite_float(defrost_sigma_c, "defrost_sigma_c")

    if not (0.0 < eta_carnot <= 1.0):
        raise ValueError("'hp_carnot_efficiency' must be in (0.0, 1.0]")
    if cop_min < 1.0 or cop_max < cop_min:
        raise ValueError("COP bounds must satisfy 1.0 <= hp_cop_min <= hp_cop_max")
    if min_lift <= 0.0:
        raise ValueError("'hp_min_temp_lift_k' must be > 0.0")
    if not (0.0 <= defrost_max < 1.0):
        raise ValueError("'defrost_penalty_max' must be in [0.0, 1.0)")
    if defrost_sig <= 0.0:
        raise ValueError("'defrost_sigma_c' must be > 0.0")

    t_sink_k = t_sup + _KELVIN_OFFSET
    lift_k = max(t_sup - t_amb, min_lift)
    cop_base = eta_carnot * (t_sink_k / lift_k)
    z = (t_amb - defrost_ctr) / defrost_sig
    defrost_factor = 1.0 - defrost_max * math.exp(-(z * z))
    return _clamp(cop_base * defrost_factor, cop_min, cop_max)


def calculate_condensing_boiler_efficiency(
    t_return_c: float,
    *,
    boiler_eta_non_condensing: float = _DEFAULT_BOILER_ETA_NON_CONDENSING,
    boiler_eta_condensing_max: float = _DEFAULT_BOILER_ETA_CONDENSING_MAX,
    boiler_dew_point_c: float = _DEFAULT_BOILER_DEW_POINT_C,
    boiler_condensing_full_return_c: float = _DEFAULT_BOILER_CONDENSING_FULL_RETURN_C,
) -> float:
    """Compute condensing gas boiler efficiency on HHV basis, bounded in ``(0, 1.0]``.

    Uses a C1 smooth cosine ramp from ``boiler_eta_non_condensing`` at
    ``t_return_c >= boiler_dew_point_c`` (55 °C) up to
    ``boiler_eta_condensing_max`` at ``t_return_c <= boiler_condensing_full_return_c``
    (30 °C).
    """
    t_ret = _validate_finite_float(t_return_c, "t_return_c")
    if t_ret <= -_KELVIN_OFFSET:
        raise ValueError("'t_return_c' must be > -273.15 °C")
    eta_nc = _validate_finite_float(
        boiler_eta_non_condensing, "boiler_eta_non_condensing"
    )
    eta_max = _validate_finite_float(
        boiler_eta_condensing_max, "boiler_eta_condensing_max"
    )
    t_dew = _validate_finite_float(boiler_dew_point_c, "boiler_dew_point_c")
    t_full = _validate_finite_float(
        boiler_condensing_full_return_c, "boiler_condensing_full_return_c"
    )

    if not (0.0 < eta_nc <= 1.0):
        raise ValueError("'boiler_eta_non_condensing' (HHV) must be in (0.0, 1.0]")
    if not (eta_nc <= eta_max <= 1.0):
        raise ValueError(
            "'boiler_eta_condensing_max' (HHV) must satisfy "
            "boiler_eta_non_condensing <= boiler_eta_condensing_max <= 1.0"
        )
    if t_full >= t_dew:
        raise ValueError(
            "'boiler_condensing_full_return_c' must be strictly less than 'boiler_dew_point_c'"
        )

    s = _clamp((t_dew - t_ret) / (t_dew - t_full), 0.0, 1.0)
    w = 0.5 * (1.0 - math.cos(math.pi * s))
    return eta_nc + w * (eta_max - eta_nc)


def calculate_thermal_bivalence_point(
    *,
    design_heat_load_kw: float,
    hp_rated_thermal_kw: float,
    t_design_outdoor_c: float = _DEFAULT_T_DESIGN_OUTDOOR_C,
    t_heating_cutoff_c: float = _DEFAULT_T_HEATING_CUTOFF_C,
    t_rating_c: float = _DEFAULT_T_RATING_C,
    hp_capacity_slope_per_k: float = _DEFAULT_HP_CAPACITY_SLOPE_PER_K,
    hp_max_capacity_multiplier: float = _DEFAULT_HP_MAX_CAPACITY_MULTIPLIER,
    t_hp_cutoff_c: float = _DEFAULT_T_HP_CUTOFF_C,
) -> dict[str, float | bool]:
    """Compute exact analytical EN 14825 thermal bivalence temperature ``t_biv_thermal_c``.

    Solves ``q_hp_max(T) == q_load(T)`` on ``[t_design_outdoor_c, t_heating_cutoff_c]``
    where ``q_load(T)`` ramps linearly from ``design_heat_load_kw`` at
    ``t_design_outdoor_c`` to ``0.0`` at ``t_heating_cutoff_c``.

    Returns:
        Dict with ``t_biv_thermal_c`` (°C), ``q_hp_at_biv_kw`` (kW_th),
        ``q_load_at_biv_kw`` (kW_th), and ``is_monovalent_at_design`` (bool).
    """
    q_design = _validate_finite_float(design_heat_load_kw, "design_heat_load_kw")
    if q_design < 0.0:
        raise ValueError("'design_heat_load_kw' must be >= 0.0")
    q_rated = _validate_finite_float(hp_rated_thermal_kw, "hp_rated_thermal_kw")
    if q_rated < 0.0:
        raise ValueError("'hp_rated_thermal_kw' must be >= 0.0")
    t_design = _validate_finite_float(t_design_outdoor_c, "t_design_outdoor_c")
    t_cutoff = _validate_finite_float(t_heating_cutoff_c, "t_heating_cutoff_c")
    if t_design >= t_cutoff:
        raise ValueError(
            "'t_design_outdoor_c' must be strictly less than 't_heating_cutoff_c'"
        )
    if t_design <= -_KELVIN_OFFSET:
        raise ValueError("'t_design_outdoor_c' must be > -273.15 °C")
    t_rat = _validate_finite_float(t_rating_c, "t_rating_c")
    slope = _validate_finite_float(hp_capacity_slope_per_k, "hp_capacity_slope_per_k")
    max_mult = _validate_finite_float(
        hp_max_capacity_multiplier, "hp_max_capacity_multiplier"
    )
    t_hp_cut = _validate_finite_float(t_hp_cutoff_c, "t_hp_cutoff_c")

    # Validate HP parameters via capacity call at design temperature
    q_hp_at_design = calculate_hp_max_thermal_kw(
        t_design,
        hp_rated_thermal_kw=q_rated,
        t_rating_c=t_rat,
        hp_capacity_slope_per_k=slope,
        hp_max_capacity_multiplier=max_mult,
        t_hp_cutoff_c=t_hp_cut,
    )

    def _q_load(t_c: float) -> float:
        u = _clamp((t_cutoff - t_c) / (t_cutoff - t_design), 0.0, 1.0)
        return q_design * u

    def _q_hp(t_c: float) -> float:
        if q_rated == 0.0 or t_c < t_hp_cut:
            return 0.0
        return q_rated * _clamp(1.0 + slope * (t_c - t_rat), 0.0, max_mult)

    if q_design == 0.0 or q_hp_at_design >= q_design:
        return {
            "t_biv_thermal_c": t_design,
            "q_hp_at_biv_kw": q_hp_at_design,
            "q_load_at_biv_kw": q_design,
            "is_monovalent_at_design": True,
        }

    if q_rated == 0.0 or t_hp_cut >= t_cutoff:
        q_hp_end = _q_hp(t_cutoff)
        return {
            "t_biv_thermal_c": t_cutoff,
            "q_hp_at_biv_kw": q_hp_end,
            "q_load_at_biv_kw": 0.0,
            "is_monovalent_at_design": False,
        }

    # Check if HP jumps from 0 to >= load right at its operating limit t_hp_cut
    t_lo = max(t_design, t_hp_cut)
    q_hp_lo = _q_hp(t_lo)
    q_load_lo = _q_load(t_lo)
    if q_hp_lo >= q_load_lo:
        return {
            "t_biv_thermal_c": t_lo,
            "q_hp_at_biv_kw": q_hp_lo,
            "q_load_at_biv_kw": q_load_lo,
            "is_monovalent_at_design": False,
        }

    # Load line on [t_design, t_cutoff]: q_load(T) = a_l - b_l * T
    b_l = q_design / (t_cutoff - t_design)
    a_l = b_l * t_cutoff
    q_hp_cap = q_rated * max_mult

    # Piece 1: constant capacity (slope == 0) or capped region T >= t_cap
    if slope == 0.0:
        t_cap = -math.inf
        t_zero = -math.inf
        q_const = q_rated
        t_biv = _clamp(t_cutoff - q_const / b_l, t_lo, t_cutoff)
    else:
        t_zero = t_rat - 1.0 / slope
        t_cap = t_rat + (max_mult - 1.0) / slope
        # Check linear ramp piece [max(t_lo, t_zero), min(t_cap, t_cutoff)]
        b_h = q_rated * slope
        a_h = q_rated * (1.0 - slope * t_rat)
        t_lin = (a_l - a_h) / (b_l + b_h)
        seg_lo = max(t_lo, t_zero)
        seg_hi = min(t_cap, t_cutoff)
        if seg_lo <= seg_hi and (seg_lo - 1e-12) <= t_lin <= (seg_hi + 1e-12):
            t_biv = _clamp(t_lin, seg_lo, seg_hi)
        elif t_cap < t_cutoff:
            # Intersection occurs in capped flat region T >= max(t_lo, t_cap)
            t_flat = t_cutoff - q_hp_cap / b_l
            t_biv = _clamp(t_flat, max(t_lo, t_cap), t_cutoff)
        else:
            # HP capacity remains zero across [t_lo, t_cutoff]
            t_biv = t_cutoff

    return {
        "t_biv_thermal_c": t_biv,
        "q_hp_at_biv_kw": _q_hp(t_biv),
        "q_load_at_biv_kw": _q_load(t_biv),
        "is_monovalent_at_design": False,
    }


def calculate_switchover_cops(
    *,
    elec_import_price_eur_per_kwh: float,
    gas_price_eur_per_kwh: float,
    eta_boiler: float,
    elec_emission_factor_kg_per_kwh: float = _DEFAULT_ELEC_EMISSION_FACTOR_KG_PER_KWH,
    gas_emission_factor_kg_per_kwh: float = _DEFAULT_GAS_EMISSION_FACTOR_KG_PER_KWH,
    carbon_price_eur_per_ton: float = _DEFAULT_CARBON_PRICE_EUR_PER_TON,
    include_elec_carbon_cost: bool = False,
) -> dict[str, float | None]:
    """Compute exact analytical economic and CO2 switchover COP thresholds.

    - ``p_gas_eff = gas_price + gas_ef * carbon_price / 1000`` (EUR/kWh_HHV)
    - ``p_elec_eff = elec_price + (elec_ef * carbon_price / 1000 if include_elec_carbon_cost else 0)``
    - ``cop_econ = (p_elec_eff / p_gas_eff) * eta_boiler`` (``None`` if ``p_gas_eff == 0``)
    - ``cop_co2 = (elec_ef / gas_ef) * eta_boiler`` (``None`` if ``gas_ef == 0``)
    """
    p_elec = _validate_finite_float(
        elec_import_price_eur_per_kwh, "elec_import_price_eur_per_kwh"
    )
    p_gas = _validate_finite_float(gas_price_eur_per_kwh, "gas_price_eur_per_kwh")
    eta = _validate_finite_float(eta_boiler, "eta_boiler")
    ef_elec = _validate_finite_float(
        elec_emission_factor_kg_per_kwh, "elec_emission_factor_kg_per_kwh"
    )
    ef_gas = _validate_finite_float(
        gas_emission_factor_kg_per_kwh, "gas_emission_factor_kg_per_kwh"
    )
    p_co2 = _validate_finite_float(carbon_price_eur_per_ton, "carbon_price_eur_per_ton")
    inc_elec_co2 = _validate_bool(include_elec_carbon_cost, "include_elec_carbon_cost")

    if p_gas < 0.0:
        raise ValueError("'gas_price_eur_per_kwh' must be >= 0.0")
    if not (0.0 < eta <= 1.0):
        raise ValueError("'eta_boiler' (HHV) must be in (0.0, 1.0]")
    if ef_elec < 0.0 or ef_gas < 0.0:
        raise ValueError("Emission factors must be >= 0.0")
    if p_co2 < 0.0:
        raise ValueError("'carbon_price_eur_per_ton' must be >= 0.0")

    p_gas_eff = p_gas + (ef_gas * p_co2) / 1000.0
    p_elec_eff = p_elec + ((ef_elec * p_co2) / 1000.0 if inc_elec_co2 else 0.0)

    cop_econ: float | None = (p_elec_eff / p_gas_eff) * eta if p_gas_eff > 0.0 else None
    cop_co2: float | None = (ef_elec / ef_gas) * eta if ef_gas > 0.0 else None
    return {
        "cop_econ": cop_econ,
        "cop_co2": cop_co2,
        "p_elec_eff_eur_per_kwh": p_elec_eff,
        "p_gas_eff_eur_per_kwh": p_gas_eff,
    }


# ---------------------------------------------------------------------------
# Internal per-step electrical & cost evaluator (shared identically across all
# 4 strategies so accounting and optimization match bit-for-bit)
# ---------------------------------------------------------------------------
def _step_electrical_split(
    hp_elec_kw: float,
    aux_elec_kw: float,
    pv_kw: float,
    p_exp: float,
    pv_curtailment_allowed: bool,
    max_grid_export_kw: float | None,
) -> tuple[float, float, float, float]:
    """Return ``(grid_import_kw, grid_export_kw, pv_curtailed_kw, pv_self_consumed_kw)``."""
    e_load = hp_elec_kw + aux_elec_kw
    if e_load >= pv_kw:
        return e_load - pv_kw, 0.0, 0.0, pv_kw

    surplus = pv_kw - e_load
    if pv_curtailment_allowed and p_exp < 0.0:
        return 0.0, 0.0, surplus, e_load

    if max_grid_export_kw is not None and surplus > max_grid_export_kw:
        return 0.0, max_grid_export_kw, surplus - max_grid_export_kw, e_load

    return 0.0, surplus, 0.0, e_load


def _step_variable_cost(
    e_hp_kw: float,
    q_delivered_kw: float,
    cop: float,
    eta_boiler: float,
    aux_elec_kw: float,
    pv_kw: float,
    p_imp_eff: float,
    p_exp: float,
    p_gas_eff: float,
    dt: float,
    pv_curtailment_allowed: bool,
    max_grid_export_kw: float | None,
) -> float:
    """Exact per-step variable cost (EUR) for a feasible HP electrical load ``e_hp_kw``."""
    g_imp, g_exp, _, _ = _step_electrical_split(
        e_hp_kw, aux_elec_kw, pv_kw, p_exp, pv_curtailment_allowed, max_grid_export_kw
    )
    q_hp = e_hp_kw * cop
    q_boiler = q_delivered_kw - q_hp
    if q_boiler < 0.0:
        q_boiler = 0.0
    elec_cost = dt * (g_imp * p_imp_eff - g_exp * p_exp)
    boiler_cost = dt * (q_boiler / eta_boiler) * p_gas_eff
    return elec_cost + boiler_cost


def _optimal_step_hp_elec(
    e_min: float,
    e_max: float,
    q_delivered_kw: float,
    cop: float,
    eta_boiler: float,
    aux_elec_kw: float,
    pv_kw: float,
    p_imp_eff: float,
    p_exp: float,
    p_gas_eff: float,
    dt: float,
    pv_curtailment_allowed: bool,
    max_grid_export_kw: float | None,
) -> tuple[float, float]:
    """Exact global minimum of piecewise-linear step cost on ``[e_min, e_max]``.

    Evaluates all sequential behind-the-meter PV tranche breakpoints
    (``curtailed_pv -> exportable_pv -> grid_import``) inside ``[e_min, e_max]``,
    guaranteeing exact optimality even when ``p_imp_eff <= 0`` or ``p_exp < 0``
    creates a non-convex piecewise-linear cost profile.

    Returns ``(best_e_hp_kw, best_cost_eur)``. On exact cost ties, prefers the
    smaller ``e_hp_kw`` (lower grid import).
    """
    if e_max <= e_min:
        c = _step_variable_cost(
            e_min,
            q_delivered_kw,
            cop,
            eta_boiler,
            aux_elec_kw,
            pv_kw,
            p_imp_eff,
            p_exp,
            p_gas_eff,
            dt,
            pv_curtailment_allowed,
            max_grid_export_kw,
        )
        return e_min, c

    # Build ordered unique candidate breakpoints inside [e_min, e_max]
    candidates: list[float] = [e_min]
    e_bp_zero_imp = pv_kw - aux_elec_kw

    # Tranche 1 -> 2 boundary: curtailed PV ends, exportable PV begins
    if max_grid_export_kw is not None and not (pv_curtailment_allowed and p_exp < 0.0):
        e_bp_curt = e_bp_zero_imp - max_grid_export_kw
        if e_min < e_bp_curt < e_max:
            candidates.append(e_bp_curt)

    # Tranche 2 -> 3 boundary: PV surplus exhausted, grid import begins
    if e_min < e_bp_zero_imp < e_max:
        candidates.append(e_bp_zero_imp)

    candidates.append(e_max)
    if len(candidates) > 2:
        candidates.sort()

    best_e = candidates[0]
    best_cost = _step_variable_cost(
        best_e,
        q_delivered_kw,
        cop,
        eta_boiler,
        aux_elec_kw,
        pv_kw,
        p_imp_eff,
        p_exp,
        p_gas_eff,
        dt,
        pv_curtailment_allowed,
        max_grid_export_kw,
    )
    for cand in candidates[1:]:
        cost = _step_variable_cost(
            cand,
            q_delivered_kw,
            cop,
            eta_boiler,
            aux_elec_kw,
            pv_kw,
            p_imp_eff,
            p_exp,
            p_gas_eff,
            dt,
            pv_curtailment_allowed,
            max_grid_export_kw,
        )
        # Strictly better (outside 1e-15 noise) wins; ties keep smaller e_hp_kw
        if cost < best_cost - 1e-15 * max(1.0, abs(best_cost)):
            best_cost = cost
            best_e = cand

    return best_e, best_cost


# ---------------------------------------------------------------------------
# Strategy dispatch generators
# ---------------------------------------------------------------------------
def _dispatch_boiler_only(
    heat_demand_kw: list[float],
    boiler_rated_kw: float,
) -> tuple[list[float], list[float]]:
    n = len(heat_demand_kw)
    q_hp = [0.0] * n
    q_boiler = [d if d <= boiler_rated_kw else boiler_rated_kw for d in heat_demand_kw]
    return q_hp, q_boiler


def _dispatch_bivalent_alternative(
    outdoor_temp_c: list[float],
    heat_demand_kw: list[float],
    q_hp_max_kw: list[float],
    boiler_rated_kw: float,
    t_bivalent_c: float,
) -> tuple[list[float], list[float]]:
    """EN 14825 alternating mode: HP alone if t_amb >= t_biv and q_hp_max >= demand."""
    n = len(heat_demand_kw)
    q_hp: list[float] = [0.0] * n
    q_boiler: list[float] = [0.0] * n
    for t in range(n):
        d = heat_demand_kw[t]
        if d <= 0.0:
            continue
        if outdoor_temp_c[t] >= t_bivalent_c and q_hp_max_kw[t] >= d:
            q_hp[t] = d
        else:
            q_boiler[t] = d if d <= boiler_rated_kw else boiler_rated_kw
    return q_hp, q_boiler


def _dispatch_bivalent_parallel(
    heat_demand_kw: list[float],
    q_hp_max_kw: list[float],
    boiler_rated_kw: float,
) -> tuple[list[float], list[float]]:
    """EN 14825 parallel mode: HP first up to q_hp_max, boiler covers deficit."""
    n = len(heat_demand_kw)
    q_hp: list[float] = [0.0] * n
    q_boiler: list[float] = [0.0] * n
    for t in range(n):
        d = heat_demand_kw[t]
        if d <= 0.0:
            continue
        qh = d if d <= q_hp_max_kw[t] else q_hp_max_kw[t]
        rem = d - qh
        qb = rem if rem <= boiler_rated_kw else boiler_rated_kw
        q_hp[t] = qh
        q_boiler[t] = qb
    return q_hp, q_boiler


def _dispatch_price_optimal_hybrid(
    heat_demand_kw: list[float],
    pv_kw: list[float],
    aux_elec_kw: list[float],
    elec_export_price: list[float],
    physics: _StepPhysics,
    cfg: _HybridConfig,
) -> tuple[list[float], list[float]]:
    """Exact global minimum-cost hybrid dispatch with PV tranches & demand charge.

    When ``demand_charge_eur_per_kw == 0.0``, steps decouple and each step is
    solved exactly by evaluating all sequential behind-the-meter PV tranche
    breakpoints.

    When ``demand_charge_eur_per_kw > 0.0``, the horizon objective as a function
    of the peak grid-import cap ``M >= M_min`` is:

        J(M) = D * M + sum_t h_t(M)

    where each ``h_t(M)`` is continuous and piecewise-linear with at most two
    breakpoints (``g_break`` and ``g_hi``) even under non-convex negative EPEX
    tariffs. Sweeping all <= 2N sorted slope-change events finds the exact global
    optimum ``M*`` in O(N log N) time.
    """
    n = len(heat_demand_kw)
    dt = cfg.step_hours
    boiler_cap = cfg.boiler_rated_thermal_kw
    q_hp_max_arr = physics.q_hp_max_kw
    cop_arr = physics.hp_cop
    eta_arr = physics.eta_boiler
    p_imp_arr = physics.p_elec_eff
    p_gas_arr = physics.p_gas_eff
    curt_ok = cfg.pv_curtailment_allowed
    max_exp = cfg.max_grid_export_kw
    demand_charge = cfg.demand_charge_eur_per_kw

    # Precompute per-step thermal bounds and electrical bounds [e_min, e_max]
    q_deliv_arr: list[float] = [0.0] * n
    q_hp_min_arr: list[float] = [0.0] * n
    q_hp_cap_arr: list[float] = [0.0] * n
    e_min_arr: list[float] = [0.0] * n
    e_max_arr: list[float] = [0.0] * n

    for t in range(n):
        d = heat_demand_kw[t]
        if d <= 0.0:
            continue
        qh_cap = d if d <= q_hp_max_arr[t] else q_hp_max_arr[t]
        max_total = qh_cap + boiler_cap
        q_del = d if d <= max_total else max_total
        qh_min = q_del - boiler_cap
        if qh_min < 0.0:
            qh_min = 0.0
        cop = cop_arr[t]
        q_deliv_arr[t] = q_del
        q_hp_min_arr[t] = qh_min
        q_hp_cap_arr[t] = qh_cap
        e_min_arr[t] = qh_min / cop if qh_min > 0.0 else 0.0
        e_max_arr[t] = qh_cap / cop if qh_cap > 0.0 else 0.0

    def _reconstruct_at_cap(peak_cap: float | None) -> tuple[list[float], list[float]]:
        q_hp_out: list[float] = [0.0] * n
        q_boiler_out: list[float] = [0.0] * n
        for t in range(n):
            q_del = q_deliv_arr[t]
            if q_del <= 0.0:
                continue
            qh_min = q_hp_min_arr[t]
            qh_cap = q_hp_cap_arr[t]
            if qh_cap <= qh_min:
                q_hp_out[t] = qh_min
                q_boiler_out[t] = q_del - qh_min
                continue
            e_lo = e_min_arr[t]
            e_hi = e_max_arr[t]
            if peak_cap is not None:
                e_cap_m = peak_cap + pv_kw[t] - aux_elec_kw[t]
                if e_cap_m < e_hi:
                    e_hi = e_cap_m if e_cap_m > e_lo else e_lo
            cop = cop_arr[t]
            best_e, _ = _optimal_step_hp_elec(
                e_lo,
                e_hi,
                q_del,
                cop,
                eta_arr[t],
                aux_elec_kw[t],
                pv_kw[t],
                p_imp_arr[t],
                elec_export_price[t],
                p_gas_arr[t],
                dt,
                curt_ok,
                max_exp,
            )
            if best_e <= e_lo:
                qh = qh_min
            elif best_e >= e_max_arr[t]:
                qh = qh_cap
            else:
                qh = _clamp(best_e * cop, qh_min, qh_cap)
            qb = q_del - qh
            if qb < 0.0:
                qb = 0.0
            elif qb > boiler_cap:
                qb = boiler_cap
            q_hp_out[t] = qh
            q_boiler_out[t] = qb
        return q_hp_out, q_boiler_out

    if demand_charge <= 0.0:
        return _reconstruct_at_cap(None)

    # Exact O(N log N) parametric peak-cap sweep over M in [M_min, M_max]
    m_min = 0.0
    for t in range(n):
        g_lo = e_min_arr[t] + aux_elec_kw[t] - pv_kw[t]
        if g_lo > m_min:
            m_min = g_lo

    # Collect slope-change events (m_value, delta_slope) for M > m_min
    events: list[tuple[float, float]] = []
    init_slopes: list[float] = [demand_charge]
    m_max = m_min

    for t in range(n):
        q_del = q_deliv_arr[t]
        if q_del <= 0.0:
            continue
        e_lo = e_min_arr[t]
        e_hi = e_max_arr[t]
        if e_hi <= e_lo:
            continue

        e_bp_zero = pv_kw[t] - aux_elec_kw[t]
        g_hi = e_hi - e_bp_zero
        if g_hi <= m_min:
            # Even max HP import does not exceed m_min; constant for M >= m_min
            continue

        cop = cop_arr[t]
        eta = eta_arr[t]
        slope_g = dt * (p_imp_arr[t] - cop * (p_gas_arr[t] / eta))
        if slope_g >= 0.0:
            # Importing extra grid power never reduces variable cost
            continue

        if e_lo <= e_bp_zero:
            # Zero-import region [e_lo, e_bp_zero] is feasible for all M >= 0
            _, c_no_imp = _optimal_step_hp_elec(
                e_lo,
                e_bp_zero,
                q_del,
                cop,
                eta,
                aux_elec_kw[t],
                pv_kw[t],
                p_imp_arr[t],
                elec_export_price[t],
                p_gas_arr[t],
                dt,
                curt_ok,
                max_exp,
            )
            c_entry = _step_variable_cost(
                e_bp_zero,
                q_del,
                cop,
                eta,
                aux_elec_kw[t],
                pv_kw[t],
                p_imp_arr[t],
                elec_export_price[t],
                p_gas_arr[t],
                dt,
                curt_ok,
                max_exp,
            )
            gap = c_entry - c_no_imp
            g_break = (gap / (-slope_g)) if gap > 0.0 else 0.0
        else:
            # Minimum import is already positive (<= m_min)
            g_break = e_lo - e_bp_zero

        if g_break >= g_hi:
            continue

        if g_hi > m_max:
            m_max = g_hi

        if g_break <= m_min:
            init_slopes.append(slope_g)
            events.append((g_hi, -slope_g))
        else:
            events.append((g_break, slope_g))
            events.append((g_hi, -slope_g))

    if not events:
        return _reconstruct_at_cap(m_min)

    events.sort(key=lambda pair: pair[0])

    # Sweep relative objective delta_J(M) = J(M) - J(m_min) with Neumaier summation
    slope = math.fsum(init_slopes)
    j_sum = 0.0
    j_comp = 0.0
    best_j = 0.0
    best_m = m_min
    prev_m = m_min

    idx = 0
    n_events = len(events)
    while idx < n_events:
        m_curr = events[idx][0]
        dm = m_curr - prev_m
        if dm > 0.0:
            term = slope * dm
            t_sum = j_sum + term
            if abs(j_sum) >= abs(term):
                j_comp += (j_sum - t_sum) + term
            else:
                j_comp += (term - t_sum) + j_sum
            j_sum = t_sum
            j_val = j_sum + j_comp
            if j_val < best_j - 1e-15 * max(1.0, abs(best_j)):
                best_j = j_val
                best_m = m_curr
            prev_m = m_curr

        # Merge all slope changes occurring at m_curr
        delta_slopes: list[float] = []
        while idx < n_events and events[idx][0] == m_curr:
            delta_slopes.append(events[idx][1])
            idx += 1
        slope += math.fsum(delta_slopes)

    # Exact verification among top candidates (best_m, m_min, m_max) eliminates
    # any possible floating-point boundary artifact.
    candidate_caps: list[float] = [best_m]
    if abs(m_min - best_m) > 1e-12:
        candidate_caps.append(m_min)
    if abs(m_max - best_m) > 1e-12 and abs(m_max - m_min) > 1e-12:
        candidate_caps.append(m_max)

    best_dispatch: tuple[list[float], list[float]] | None = None
    best_exact_total: float = math.inf
    for cap in candidate_caps:
        qh_cand, qb_cand = _reconstruct_at_cap(cap)
        exact_total = _exact_total_cost(
            qh_cand,
            qb_cand,
            pv_kw,
            aux_elec_kw,
            elec_export_price,
            physics,
            cfg,
        )
        if best_dispatch is None or exact_total < best_exact_total - 1e-15 * max(
            1.0, abs(best_exact_total)
        ):
            best_exact_total = exact_total
            best_dispatch = (qh_cand, qb_cand)

    assert best_dispatch is not None
    return best_dispatch


def _exact_total_cost(
    q_hp_th: list[float],
    q_boiler_th: list[float],
    pv_kw: list[float],
    aux_elec_kw: list[float],
    elec_export_price: list[float],
    physics: _StepPhysics,
    cfg: _HybridConfig,
) -> float:
    """Compute exact horizon total cost (EUR) via ``math.fsum``."""
    n = len(q_hp_th)
    dt = cfg.step_hours
    cop_arr = physics.hp_cop
    eta_arr = physics.eta_boiler
    p_imp_eff_arr = physics.p_elec_eff
    p_gas_eff_arr = physics.p_gas_eff
    curt_ok = cfg.pv_curtailment_allowed
    max_exp = cfg.max_grid_export_kw

    step_costs: list[float] = [0.0] * n
    peak_imp = 0.0
    for t in range(n):
        qh = q_hp_th[t]
        qb = q_boiler_th[t]
        hp_e = (qh / cop_arr[t]) if qh > 0.0 else 0.0
        g_imp, g_exp, _, _ = _step_electrical_split(
            hp_e, aux_elec_kw[t], pv_kw[t], elec_export_price[t], curt_ok, max_exp
        )
        if g_imp > peak_imp:
            peak_imp = g_imp
        gas_kwh = (qb * dt) / eta_arr[t] if qb > 0.0 else 0.0
        step_costs[t] = (
            (g_imp * dt) * p_imp_eff_arr[t]
            - (g_exp * dt) * elec_export_price[t]
            + gas_kwh * p_gas_eff_arr[t]
        )

    return math.fsum(step_costs) + cfg.demand_charge_eur_per_kw * peak_imp


# ---------------------------------------------------------------------------
# Strategy evaluator (conservation checks, EN 14825 KPIs, timeseries)
# ---------------------------------------------------------------------------
def _evaluate_strategy(
    q_hp_th: list[float],
    q_boiler_th: list[float],
    heat_demand_kw: list[float],
    pv_kw: list[float],
    aux_elec_kw: list[float],
    elec_import_price: list[float],
    elec_export_price: list[float],
    gas_price: list[float],
    carbon_price: list[float],
    elec_ef: list[float],
    physics: _StepPhysics,
    cfg: _HybridConfig,
) -> dict[str, Any]:
    """Evaluate exact per-step conservation, costs, CO2, and EN 14825 KPIs."""
    n = len(heat_demand_kw)
    dt = cfg.step_hours
    cop_arr = physics.hp_cop
    eta_arr = physics.eta_boiler
    ef_gas = cfg.gas_emission_factor_kg_per_kwh
    inc_elec_co2 = cfg.include_elec_carbon_cost
    curt_ok = cfg.pv_curtailment_allowed
    max_exp = cfg.max_grid_export_kw

    q_unmet: list[float] = [0.0] * n
    hp_elec: list[float] = [0.0] * n
    grid_imp: list[float] = [0.0] * n
    grid_exp: list[float] = [0.0] * n
    pv_curt: list[float] = [0.0] * n
    pv_sc: list[float] = [0.0] * n
    gas_fuel_kwh_arr: list[float] = [0.0] * n
    co2_elec_arr: list[float] = [0.0] * n
    co2_gas_arr: list[float] = [0.0] * n
    elec_imp_cost_arr: list[float] = [0.0] * n
    elec_exp_rev_arr: list[float] = [0.0] * n
    gas_cost_arr: list[float] = [0.0] * n
    gas_co2_cost_arr: list[float] = [0.0] * n
    elec_co2_cost_arr: list[float] = [0.0] * n

    demand_kwh_arr: list[float] = [0.0] * n
    hp_th_kwh_arr: list[float] = [0.0] * n
    boiler_th_kwh_arr: list[float] = [0.0] * n
    unmet_kwh_arr: list[float] = [0.0] * n
    hp_elec_kwh_arr: list[float] = [0.0] * n
    aux_elec_kwh_arr: list[float] = [0.0] * n
    pv_kwh_arr: list[float] = [0.0] * n
    pv_sc_kwh_arr: list[float] = [0.0] * n
    pv_curt_kwh_arr: list[float] = [0.0] * n
    grid_imp_kwh_arr: list[float] = [0.0] * n
    grid_exp_kwh_arr: list[float] = [0.0] * n

    max_step_th_err = 0.0
    max_step_el_err = 0.0
    peak_grid_imp = 0.0
    peak_hp_elec = 0.0
    hp_active_steps = 0
    boiler_active_steps = 0
    simul_active_steps = 0

    for t in range(n):
        d = heat_demand_kw[t]
        qh = q_hp_th[t]
        qb = q_boiler_th[t]
        qu = d - qh - qb
        if abs(qu) <= 1e-12 * max(1.0, d):
            qu = 0.0
        q_unmet[t] = qu

        th_err = abs((qh + qb + qu) - d)
        if th_err > max_step_th_err:
            max_step_th_err = th_err

        he = (qh / cop_arr[t]) if qh > 0.0 else 0.0
        hp_elec[t] = he
        if he > peak_hp_elec:
            peak_hp_elec = he
        if qh > 0.0:
            hp_active_steps += 1
        if qb > 0.0:
            boiler_active_steps += 1
        if qh > 0.0 and qb > 0.0:
            simul_active_steps += 1

        aux = aux_elec_kw[t]
        pv = pv_kw[t]
        p_exp = elec_export_price[t]
        gi, ge, pc, psc = _step_electrical_split(he, aux, pv, p_exp, curt_ok, max_exp)
        grid_imp[t] = gi
        grid_exp[t] = ge
        pv_curt[t] = pc
        pv_sc[t] = psc
        if gi > peak_grid_imp:
            peak_grid_imp = gi

        el_err = abs((gi - ge + pv) - (he + aux + pc))
        if el_err > max_step_el_err:
            max_step_el_err = el_err

        demand_kwh_arr[t] = d * dt
        hp_th_kwh_arr[t] = qh * dt
        boiler_th_kwh_arr[t] = qb * dt
        unmet_kwh_arr[t] = qu * dt
        hp_elec_kwh_arr[t] = he * dt
        aux_elec_kwh_arr[t] = aux * dt
        pv_kwh_arr[t] = pv * dt
        pv_sc_kwh_arr[t] = psc * dt
        pv_curt_kwh_arr[t] = pc * dt
        gi_kwh = gi * dt
        ge_kwh = ge * dt
        grid_imp_kwh_arr[t] = gi_kwh
        grid_exp_kwh_arr[t] = ge_kwh

        gas_kwh = (qb * dt) / eta_arr[t] if qb > 0.0 else 0.0
        gas_fuel_kwh_arr[t] = gas_kwh

        co2_e = gi_kwh * elec_ef[t]
        co2_g = gas_kwh * ef_gas
        co2_elec_arr[t] = co2_e
        co2_gas_arr[t] = co2_g

        elec_imp_cost_arr[t] = gi_kwh * elec_import_price[t]
        elec_exp_rev_arr[t] = ge_kwh * p_exp
        gas_cost_arr[t] = gas_kwh * gas_price[t]
        p_c = carbon_price[t]
        gas_co2_cost_arr[t] = (co2_g / 1000.0) * p_c
        elec_co2_cost_arr[t] = ((co2_e / 1000.0) * p_c) if inc_elec_co2 else 0.0

    # Exact horizon totals via math.fsum (zero bare sum())
    tot_demand = math.fsum(demand_kwh_arr)
    tot_hp_th = math.fsum(hp_th_kwh_arr)
    tot_boiler_th = math.fsum(boiler_th_kwh_arr)
    tot_unmet = math.fsum(unmet_kwh_arr)
    tot_delivered = math.fsum([tot_hp_th, tot_boiler_th])

    tot_hp_elec = math.fsum(hp_elec_kwh_arr)
    tot_aux_elec = math.fsum(aux_elec_kwh_arr)
    tot_pv = math.fsum(pv_kwh_arr)
    tot_pv_sc = math.fsum(pv_sc_kwh_arr)
    tot_pv_curt = math.fsum(pv_curt_kwh_arr)
    tot_grid_imp = math.fsum(grid_imp_kwh_arr)
    tot_grid_exp = math.fsum(grid_exp_kwh_arr)
    tot_gas_fuel = math.fsum(gas_fuel_kwh_arr)

    co2_elec_kg = math.fsum(co2_elec_arr)
    co2_gas_kg = math.fsum(co2_gas_arr)
    co2_total_kg = math.fsum([co2_elec_kg, co2_gas_kg])

    elec_imp_cost = math.fsum(elec_imp_cost_arr)
    elec_exp_rev = math.fsum(elec_exp_rev_arr)
    gas_fuel_cost = math.fsum(gas_cost_arr)
    gas_co2_cost = math.fsum(gas_co2_cost_arr)
    elec_co2_cost = math.fsum(elec_co2_cost_arr)
    demand_charge_cost = cfg.demand_charge_eur_per_kw * peak_grid_imp
    total_cost = math.fsum(
        [
            elec_imp_cost,
            -elec_exp_rev,
            gas_fuel_cost,
            gas_co2_cost,
            elec_co2_cost,
            demand_charge_cost,
        ]
    )

    scop: float | None = (tot_hp_th / tot_hp_elec) if tot_hp_elec > 0.0 else None
    total_energy_in = math.fsum([tot_hp_elec, tot_gas_fuel])
    sys_eff: float | None = (
        (tot_delivered / total_energy_in) if total_energy_in > 0.0 else None
    )
    beta = (tot_hp_th / tot_delivered) if tot_delivered > 0.0 else 0.0

    # Conservation residuals (magnitude-scaled tolerances)
    tot_th_err = abs(math.fsum([tot_hp_th, tot_boiler_th, tot_unmet]) - tot_demand)
    el_lhs = math.fsum([tot_grid_imp, -tot_grid_exp, tot_pv])
    el_rhs = math.fsum([tot_hp_elec, tot_aux_elec, tot_pv_curt])
    tot_el_err = abs(el_lhs - el_rhs)
    el_scale = max(
        tot_grid_imp, tot_grid_exp, tot_pv, tot_hp_elec, tot_aux_elec, tot_pv_curt
    )
    tot_co2_err = abs(math.fsum([co2_elec_kg, co2_gas_kg]) - co2_total_kg)

    th_ok = (max_step_th_err <= _tol(max(heat_demand_kw))) and (
        tot_th_err <= _tol(tot_demand)
    )
    el_step_scale = max(
        peak_grid_imp,
        peak_hp_elec,
        max(pv_kw),
        max(aux_elec_kw),
    )
    el_ok = (max_step_el_err <= _tol(el_step_scale)) and (tot_el_err <= _tol(el_scale))
    co2_ok = tot_co2_err <= _tol(co2_total_kg)

    result: dict[str, Any] = {
        "kpis": {
            "scop": scop,
            "system_thermal_efficiency": sys_eff,
            "electrification_share_beta": beta,
            "total_heat_demand_kwh": tot_demand,
            "total_delivered_thermal_kwh": tot_delivered,
            "total_hp_thermal_kwh": tot_hp_th,
            "total_boiler_thermal_kwh": tot_boiler_th,
            "total_unmet_thermal_kwh": tot_unmet,
            "total_hp_elec_kwh": tot_hp_elec,
            "total_aux_elec_kwh": tot_aux_elec,
            "total_pv_kwh": tot_pv,
            "total_pv_self_consumed_kwh": tot_pv_sc,
            "total_pv_exported_kwh": tot_grid_exp,
            "total_pv_curtailed_kwh": tot_pv_curt,
            "total_grid_import_kwh": tot_grid_imp,
            "total_grid_export_kwh": tot_grid_exp,
            "total_gas_fuel_kwh": tot_gas_fuel,
            "peak_grid_import_kw": peak_grid_imp,
            "peak_hp_elec_kw": peak_hp_elec,
            "co2_elec_kg": co2_elec_kg,
            "co2_gas_kg": co2_gas_kg,
            "co2_total_kg": co2_total_kg,
            "elec_import_cost_eur": elec_imp_cost,
            "elec_export_revenue_eur": elec_exp_rev,
            "gas_fuel_cost_eur": gas_fuel_cost,
            "gas_carbon_cost_eur": gas_co2_cost,
            "elec_carbon_cost_eur": elec_co2_cost,
            "demand_charge_cost_eur": demand_charge_cost,
            "total_cost_eur": total_cost,
            "hp_operating_hours": hp_active_steps * dt,
            "boiler_operating_hours": boiler_active_steps * dt,
            "simultaneous_operating_hours": simul_active_steps * dt,
        },
        "conservation": {
            "max_step_thermal_balance_error_kw": max_step_th_err,
            "max_step_electrical_balance_error_kw": max_step_el_err,
            "total_thermal_balance_error_kwh": tot_th_err,
            "total_electrical_balance_error_kwh": tot_el_err,
            "total_co2_balance_error_kg": tot_co2_err,
            "thermal_balance_ok": th_ok,
            "electrical_balance_ok": el_ok,
            "co2_balance_ok": co2_ok,
        },
    }

    if cfg.include_timeseries:
        result["timeseries"] = {
            "q_hp_th_kw": q_hp_th,
            "q_boiler_th_kw": q_boiler_th,
            "q_unmet_kw": q_unmet,
            "hp_elec_kw": hp_elec,
            "aux_elec_kw": list(aux_elec_kw),
            "pv_kw": list(pv_kw),
            "pv_self_consumed_kw": pv_sc,
            "pv_curtailed_kw": pv_curt,
            "grid_import_kw": grid_imp,
            "grid_export_kw": grid_exp,
            "gas_fuel_kwh": gas_fuel_kwh_arr,
            "co2_elec_kg": co2_elec_arr,
            "co2_gas_kg": co2_gas_arr,
        }

    return result


def _compare_pair(
    candidate_kpis: Mapping[str, Any],
    baseline_kpis: Mapping[str, Any],
) -> dict[str, float]:
    """Compute savings of ``candidate`` relative to ``baseline``."""
    base_cost = float(baseline_kpis["total_cost_eur"])
    cand_cost = float(candidate_kpis["total_cost_eur"])
    cost_savings = base_cost - cand_cost
    cost_savings_pct = (
        (100.0 * cost_savings / abs(base_cost)) if abs(base_cost) > 1e-12 else 0.0
    )

    base_gas = float(baseline_kpis["total_gas_fuel_kwh"])
    cand_gas = float(candidate_kpis["total_gas_fuel_kwh"])
    gas_savings = base_gas - cand_gas
    gas_savings_pct = (100.0 * gas_savings / base_gas) if base_gas > 1e-12 else 0.0

    base_co2 = float(baseline_kpis["co2_total_kg"])
    cand_co2 = float(candidate_kpis["co2_total_kg"])
    co2_red = base_co2 - cand_co2
    co2_red_pct = (100.0 * co2_red / base_co2) if base_co2 > 1e-12 else 0.0

    peak_delta = float(baseline_kpis["peak_grid_import_kw"]) - float(
        candidate_kpis["peak_grid_import_kw"]
    )
    return {
        "cost_savings_eur": cost_savings,
        "cost_savings_pct": cost_savings_pct,
        "gas_savings_kwh": gas_savings,
        "gas_savings_pct": gas_savings_pct,
        "co2_reduction_kg": co2_red,
        "co2_reduction_pct": co2_red_pct,
        "peak_grid_import_delta_kw": peak_delta,
    }


# ---------------------------------------------------------------------------
# Main dict-in / dict-out entrypoint
# ---------------------------------------------------------------------------
def _parse_and_validate_inputs(
    params: Mapping[str, Any],
) -> tuple[
    _HybridConfig,
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
]:
    if not isinstance(params, Mapping):
        raise ValueError("'params' must be a mapping (dict)")

    required = (
        "outdoor_temp_c",
        "heat_demand_kw",
        "hp_rated_thermal_kw",
        "boiler_rated_thermal_kw",
        "elec_import_price_eur_per_kwh",
        "gas_price_eur_per_kwh",
    )
    for key in required:
        if key not in params:
            raise ValueError(f"Missing required parameter: '{key}'")

    outdoor_temp = _validate_sequence(
        params["outdoor_temp_c"],
        "outdoor_temp_c",
        strictly_greater_than=-_KELVIN_OFFSET,
    )
    heat_demand = _validate_sequence(
        params["heat_demand_kw"], "heat_demand_kw", min_value=0.0
    )
    n_steps = len(outdoor_temp)
    if len(heat_demand) != n_steps:
        raise ValueError(
            f"'heat_demand_kw' length ({len(heat_demand)}) must match "
            f"'outdoor_temp_c' length ({n_steps})"
        )

    step_hours = _validate_finite_float(
        params.get("step_hours", _DEFAULT_STEP_HOURS), "step_hours"
    )
    if step_hours <= 0.0:
        raise ValueError("'step_hours' must be > 0.0")

    hp_rated = _validate_finite_float(
        params["hp_rated_thermal_kw"], "hp_rated_thermal_kw"
    )
    boiler_rated = _validate_finite_float(
        params["boiler_rated_thermal_kw"], "boiler_rated_thermal_kw"
    )
    if hp_rated < 0.0:
        raise ValueError("'hp_rated_thermal_kw' must be >= 0.0")
    if boiler_rated < 0.0:
        raise ValueError("'boiler_rated_thermal_kw' must be >= 0.0")

    elec_imp_price = _validate_series_or_scalar(
        params["elec_import_price_eur_per_kwh"],
        "elec_import_price_eur_per_kwh",
        n_steps,
    )
    elec_exp_price = _validate_series_or_scalar(
        params.get("elec_export_price_eur_per_kwh", 0.0),
        "elec_export_price_eur_per_kwh",
        n_steps,
    )
    gas_price = _validate_series_or_scalar(
        params["gas_price_eur_per_kwh"],
        "gas_price_eur_per_kwh",
        n_steps,
        min_value=0.0,
    )
    pv_kw = _validate_series_or_scalar(
        params.get("pv_kw", 0.0), "pv_kw", n_steps, min_value=0.0
    )
    aux_elec_kw = _validate_series_or_scalar(
        params.get("aux_elec_kw", 0.0), "aux_elec_kw", n_steps, min_value=0.0
    )
    carbon_price = _validate_series_or_scalar(
        params.get("carbon_price_eur_per_ton", _DEFAULT_CARBON_PRICE_EUR_PER_TON),
        "carbon_price_eur_per_ton",
        n_steps,
        min_value=0.0,
    )
    elec_ef = _validate_series_or_scalar(
        params.get(
            "elec_emission_factor_kg_per_kwh", _DEFAULT_ELEC_EMISSION_FACTOR_KG_PER_KWH
        ),
        "elec_emission_factor_kg_per_kwh",
        n_steps,
        min_value=0.0,
    )

    gas_ef = _validate_finite_float(
        params.get(
            "gas_emission_factor_kg_per_kwh", _DEFAULT_GAS_EMISSION_FACTOR_KG_PER_KWH
        ),
        "gas_emission_factor_kg_per_kwh",
    )
    if gas_ef < 0.0:
        raise ValueError("'gas_emission_factor_kg_per_kwh' must be >= 0.0")

    demand_charge = _validate_finite_float(
        params.get("demand_charge_eur_per_kw", _DEFAULT_DEMAND_CHARGE_EUR_PER_KW),
        "demand_charge_eur_per_kw",
    )
    if demand_charge < 0.0:
        raise ValueError("'demand_charge_eur_per_kw' must be >= 0.0")

    raw_max_exp = params.get("max_grid_export_kw")
    max_grid_export_kw: float | None = None
    if raw_max_exp is not None:
        max_grid_export_kw = _validate_finite_float(raw_max_exp, "max_grid_export_kw")
        if max_grid_export_kw < 0.0:
            raise ValueError("'max_grid_export_kw' must be >= 0.0")

    raw_design_load = params.get("design_heat_load_kw")
    if raw_design_load is not None:
        design_heat_load_kw = _validate_finite_float(
            raw_design_load, "design_heat_load_kw"
        )
        if design_heat_load_kw < 0.0:
            raise ValueError("'design_heat_load_kw' must be >= 0.0")
    else:
        design_heat_load_kw = max(heat_demand)

    raw_t_biv = params.get("t_bivalent_c")
    t_biv_override: float | None = None
    if raw_t_biv is not None:
        t_biv_override = _validate_finite_float(raw_t_biv, "t_bivalent_c")
        if t_biv_override <= -_KELVIN_OFFSET:
            raise ValueError("'t_bivalent_c' must be > -273.15 °C")

    t_design = _validate_finite_float(
        params.get("t_design_outdoor_c", _DEFAULT_T_DESIGN_OUTDOOR_C),
        "t_design_outdoor_c",
    )
    t_heat_cut = _validate_finite_float(
        params.get("t_heating_cutoff_c", _DEFAULT_T_HEATING_CUTOFF_C),
        "t_heating_cutoff_c",
    )
    t_sup_max = _validate_finite_float(
        params.get("t_supply_max_c", _DEFAULT_T_SUPPLY_MAX_C), "t_supply_max_c"
    )
    t_sup_min = _validate_finite_float(
        params.get("t_supply_min_c", _DEFAULT_T_SUPPLY_MIN_C), "t_supply_min_c"
    )
    dt_emit = _validate_finite_float(
        params.get("delta_t_emitter_k", _DEFAULT_DELTA_T_EMITTER_K),
        "delta_t_emitter_k",
    )

    t_rating = _validate_finite_float(
        params.get("t_rating_c", _DEFAULT_T_RATING_C), "t_rating_c"
    )
    hp_slope = _validate_finite_float(
        params.get("hp_capacity_slope_per_k", _DEFAULT_HP_CAPACITY_SLOPE_PER_K),
        "hp_capacity_slope_per_k",
    )
    hp_max_mult = _validate_finite_float(
        params.get("hp_max_capacity_multiplier", _DEFAULT_HP_MAX_CAPACITY_MULTIPLIER),
        "hp_max_capacity_multiplier",
    )
    t_hp_cut = _validate_finite_float(
        params.get("t_hp_cutoff_c", _DEFAULT_T_HP_CUTOFF_C), "t_hp_cutoff_c"
    )

    hp_carnot = _validate_finite_float(
        params.get("hp_carnot_efficiency", _DEFAULT_HP_CARNOT_EFFICIENCY),
        "hp_carnot_efficiency",
    )
    hp_cop_min = _validate_finite_float(
        params.get("hp_cop_min", _DEFAULT_HP_COP_MIN), "hp_cop_min"
    )
    hp_cop_max = _validate_finite_float(
        params.get("hp_cop_max", _DEFAULT_HP_COP_MAX), "hp_cop_max"
    )
    hp_min_lift = _validate_finite_float(
        params.get("hp_min_temp_lift_k", _DEFAULT_HP_MIN_TEMP_LIFT_K),
        "hp_min_temp_lift_k",
    )
    defrost_max = _validate_finite_float(
        params.get("defrost_penalty_max", _DEFAULT_DEFROST_PENALTY_MAX),
        "defrost_penalty_max",
    )
    defrost_ctr = _validate_finite_float(
        params.get("defrost_center_c", _DEFAULT_DEFROST_CENTER_C), "defrost_center_c"
    )
    defrost_sig = _validate_finite_float(
        params.get("defrost_sigma_c", _DEFAULT_DEFROST_SIGMA_C), "defrost_sigma_c"
    )

    eta_nc = _validate_finite_float(
        params.get("boiler_eta_non_condensing", _DEFAULT_BOILER_ETA_NON_CONDENSING),
        "boiler_eta_non_condensing",
    )
    eta_max = _validate_finite_float(
        params.get("boiler_eta_condensing_max", _DEFAULT_BOILER_ETA_CONDENSING_MAX),
        "boiler_eta_condensing_max",
    )
    t_dew = _validate_finite_float(
        params.get("boiler_dew_point_c", _DEFAULT_BOILER_DEW_POINT_C),
        "boiler_dew_point_c",
    )
    t_full = _validate_finite_float(
        params.get(
            "boiler_condensing_full_return_c",
            _DEFAULT_BOILER_CONDENSING_FULL_RETURN_C,
        ),
        "boiler_condensing_full_return_c",
    )

    inc_elec_co2 = _validate_bool(
        params.get("include_elec_carbon_cost", False), "include_elec_carbon_cost"
    )
    curt_ok = _validate_bool(
        params.get("pv_curtailment_allowed", True), "pv_curtailment_allowed"
    )
    inc_ts = _validate_bool(
        params.get("include_timeseries", True), "include_timeseries"
    )

    # Validate curve parameter relationships via single probe calls
    probe_temps = calculate_weather_compensated_temperatures(
        outdoor_temp[0],
        t_design_outdoor_c=t_design,
        t_heating_cutoff_c=t_heat_cut,
        t_supply_max_c=t_sup_max,
        t_supply_min_c=t_sup_min,
        delta_t_emitter_k=dt_emit,
    )
    calculate_hp_max_thermal_kw(
        outdoor_temp[0],
        hp_rated_thermal_kw=hp_rated,
        t_rating_c=t_rating,
        hp_capacity_slope_per_k=hp_slope,
        hp_max_capacity_multiplier=hp_max_mult,
        t_hp_cutoff_c=t_hp_cut,
    )
    calculate_hp_cop(
        outdoor_temp[0],
        probe_temps["t_supply_c"],
        hp_carnot_efficiency=hp_carnot,
        hp_cop_min=hp_cop_min,
        hp_cop_max=hp_cop_max,
        hp_min_temp_lift_k=hp_min_lift,
        defrost_penalty_max=defrost_max,
        defrost_center_c=defrost_ctr,
        defrost_sigma_c=defrost_sig,
    )
    calculate_condensing_boiler_efficiency(
        probe_temps["t_return_c"],
        boiler_eta_non_condensing=eta_nc,
        boiler_eta_condensing_max=eta_max,
        boiler_dew_point_c=t_dew,
        boiler_condensing_full_return_c=t_full,
    )

    cfg = _HybridConfig(
        step_hours=step_hours,
        hp_rated_thermal_kw=hp_rated,
        boiler_rated_thermal_kw=boiler_rated,
        t_design_outdoor_c=t_design,
        t_heating_cutoff_c=t_heat_cut,
        t_supply_max_c=t_sup_max,
        t_supply_min_c=t_sup_min,
        delta_t_emitter_k=dt_emit,
        t_rating_c=t_rating,
        hp_capacity_slope_per_k=hp_slope,
        hp_max_capacity_multiplier=hp_max_mult,
        t_hp_cutoff_c=t_hp_cut,
        hp_carnot_efficiency=hp_carnot,
        hp_cop_min=hp_cop_min,
        hp_cop_max=hp_cop_max,
        hp_min_temp_lift_k=hp_min_lift,
        defrost_penalty_max=defrost_max,
        defrost_center_c=defrost_ctr,
        defrost_sigma_c=defrost_sig,
        boiler_eta_non_condensing=eta_nc,
        boiler_eta_condensing_max=eta_max,
        boiler_dew_point_c=t_dew,
        boiler_condensing_full_return_c=t_full,
        gas_emission_factor_kg_per_kwh=gas_ef,
        include_elec_carbon_cost=inc_elec_co2,
        pv_curtailment_allowed=curt_ok,
        max_grid_export_kw=max_grid_export_kw,
        demand_charge_eur_per_kw=demand_charge,
        design_heat_load_kw=design_heat_load_kw,
        t_bivalent_override_c=t_biv_override,
        include_timeseries=inc_ts,
    )
    return (
        cfg,
        outdoor_temp,
        heat_demand,
        pv_kw,
        aux_elec_kw,
        elec_imp_price,
        elec_exp_price,
        gas_price,
        carbon_price,
        elec_ef,
    )


def _compute_horizon_physics(
    outdoor_temp: list[float],
    elec_imp_price: list[float],
    gas_price: list[float],
    carbon_price: list[float],
    elec_ef: list[float],
    cfg: _HybridConfig,
) -> _StepPhysics:
    """Fast vectorized-style pure-Python per-step physics pass (35,040 steps < 0.1s)."""
    n = len(outdoor_temp)
    t_supply_arr: list[float] = [0.0] * n
    t_return_arr: list[float] = [0.0] * n
    q_hp_max_arr: list[float] = [0.0] * n
    hp_cop_arr: list[float] = [0.0] * n
    eta_boiler_arr: list[float] = [0.0] * n
    p_elec_eff_arr: list[float] = [0.0] * n
    p_gas_eff_arr: list[float] = [0.0] * n
    cop_econ_arr: list[float | None] = [None] * n
    cop_co2_arr: list[float | None] = [None] * n

    t_design = cfg.t_design_outdoor_c
    t_heat_cut = cfg.t_heating_cutoff_c
    inv_heat_span = 1.0 / (t_heat_cut - t_design)
    t_sup_min = cfg.t_supply_min_c
    t_sup_span = cfg.t_supply_max_c - t_sup_min
    dt_emit = cfg.delta_t_emitter_k

    q_rated = cfg.hp_rated_thermal_kw
    t_rat = cfg.t_rating_c
    hp_slope = cfg.hp_capacity_slope_per_k
    hp_max_mult = cfg.hp_max_capacity_multiplier
    t_hp_cut = cfg.t_hp_cutoff_c

    eta_carnot = cfg.hp_carnot_efficiency
    cop_min = cfg.hp_cop_min
    cop_max = cfg.hp_cop_max
    min_lift = cfg.hp_min_temp_lift_k
    defrost_max = cfg.defrost_penalty_max
    defrost_ctr = cfg.defrost_center_c
    inv_defrost_sig = 1.0 / cfg.defrost_sigma_c

    eta_nc = cfg.boiler_eta_non_condensing
    eta_span = cfg.boiler_eta_condensing_max - eta_nc
    t_dew = cfg.boiler_dew_point_c
    inv_cond_span = 1.0 / (t_dew - cfg.boiler_condensing_full_return_c)

    ef_gas = cfg.gas_emission_factor_kg_per_kwh
    inc_elec_co2 = cfg.include_elec_carbon_cost
    exp_fn = math.exp
    cos_fn = math.cos
    pi = math.pi

    for t in range(n):
        t_amb = outdoor_temp[t]

        # 1. Weather-compensated supply & return temperature
        u = (t_heat_cut - t_amb) * inv_heat_span
        if u < 0.0:
            u = 0.0
        elif u > 1.0:
            u = 1.0
        t_sup = t_sup_min + u * t_sup_span
        t_ret = t_sup - dt_emit
        t_supply_arr[t] = t_sup
        t_return_arr[t] = t_ret

        # 2. HP max thermal capacity
        if q_rated == 0.0 or t_amb < t_hp_cut:
            q_hp_max_arr[t] = 0.0
        else:
            f_cap = 1.0 + hp_slope * (t_amb - t_rat)
            if f_cap < 0.0:
                f_cap = 0.0
            elif f_cap > hp_max_mult:
                f_cap = hp_max_mult
            q_hp_max_arr[t] = q_rated * f_cap

        # 3. Carnot-Lorentz COP with smooth Gaussian frosting/defrost penalty
        lift = t_sup - t_amb
        if lift < min_lift:
            lift = min_lift
        cop_base = eta_carnot * ((t_sup + _KELVIN_OFFSET) / lift)
        z = (t_amb - defrost_ctr) * inv_defrost_sig
        cop_val = cop_base * (1.0 - defrost_max * exp_fn(-(z * z)))
        if cop_val < cop_min:
            cop_val = cop_min
        elif cop_val > cop_max:
            cop_val = cop_max
        hp_cop_arr[t] = cop_val

        # 4. Condensing boiler HHV efficiency
        s_cond = (t_dew - t_ret) * inv_cond_span
        if s_cond <= 0.0:
            eta_b = eta_nc
        elif s_cond >= 1.0:
            eta_b = eta_nc + eta_span
        else:
            eta_b = eta_nc + 0.5 * (1.0 - cos_fn(pi * s_cond)) * eta_span
        eta_boiler_arr[t] = eta_b

        # 5. Effective prices & switchover COPs
        p_co2 = carbon_price[t]
        ef_e = elec_ef[t]
        p_g_eff = gas_price[t] + (ef_gas * p_co2) * 1e-3
        p_e_eff = elec_imp_price[t] + ((ef_e * p_co2) * 1e-3 if inc_elec_co2 else 0.0)
        p_gas_eff_arr[t] = p_g_eff
        p_elec_eff_arr[t] = p_e_eff

        cop_econ_arr[t] = (p_e_eff / p_g_eff) * eta_b if p_g_eff > 0.0 else None
        cop_co2_arr[t] = (ef_e / ef_gas) * eta_b if ef_gas > 0.0 else None

    return _StepPhysics(
        t_supply_c=t_supply_arr,
        t_return_c=t_return_arr,
        q_hp_max_kw=q_hp_max_arr,
        hp_cop=hp_cop_arr,
        eta_boiler=eta_boiler_arr,
        p_elec_eff=p_elec_eff_arr,
        p_gas_eff=p_gas_eff_arr,
        cop_econ=cop_econ_arr,
        cop_co2=cop_co2_arr,
    )


def calculate_bivalent_hybrid_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run EN 14825 / NEN 7120 hybrid bivalent HP + condensing boiler comparison.

    Simulates and compares four strategies on the identical horizon:
      1. ``boiler_only``
      2. ``bivalent_alternative``
      3. ``bivalent_parallel``
      4. ``price_optimal_hybrid``

    Args:
        params: Input configuration dict. Required keys:
            - ``outdoor_temp_c``: Sequence of outdoor air temperatures (°C).
            - ``heat_demand_kw``: Sequence of thermal heating loads (kW_th, >= 0).
            - ``hp_rated_thermal_kw``: Rated HP thermal capacity at ``t_rating_c`` (kW_th).
            - ``boiler_rated_thermal_kw``: Rated condensing boiler output (kW_th).
            - ``elec_import_price_eur_per_kwh``: Scalar or sequence (EUR/kWh_e; may be <= 0).
            - ``gas_price_eur_per_kwh``: Scalar or sequence (EUR/kWh_HHV, >= 0).
            Optional keys include ``step_hours`` (h), ``elec_export_price_eur_per_kwh``,
            ``pv_kw``, ``aux_elec_kw``, ``pv_curtailment_allowed``, ``max_grid_export_kw``,
            ``carbon_price_eur_per_ton``, ``gas_emission_factor_kg_per_kwh``,
            ``elec_emission_factor_kg_per_kwh``, ``include_elec_carbon_cost``,
            ``demand_charge_eur_per_kw``, ``design_heat_load_kw``, ``t_bivalent_c``,
            curve overrides, and ``include_timeseries``.

    Returns:
        Deterministic dict with ``metadata``, ``analytical``, ``strategies``,
        and ``comparison`` sections.
    """
    (
        cfg,
        outdoor_temp,
        heat_demand,
        pv_kw,
        aux_elec_kw,
        elec_imp_price,
        elec_exp_price,
        gas_price,
        carbon_price,
        elec_ef,
    ) = _parse_and_validate_inputs(params)

    n_steps = len(outdoor_temp)
    physics = _compute_horizon_physics(
        outdoor_temp, elec_imp_price, gas_price, carbon_price, elec_ef, cfg
    )

    biv_info = calculate_thermal_bivalence_point(
        design_heat_load_kw=cfg.design_heat_load_kw,
        hp_rated_thermal_kw=cfg.hp_rated_thermal_kw,
        t_design_outdoor_c=cfg.t_design_outdoor_c,
        t_heating_cutoff_c=cfg.t_heating_cutoff_c,
        t_rating_c=cfg.t_rating_c,
        hp_capacity_slope_per_k=cfg.hp_capacity_slope_per_k,
        hp_max_capacity_multiplier=cfg.hp_max_capacity_multiplier,
        t_hp_cutoff_c=cfg.t_hp_cutoff_c,
    )
    t_biv_thermal = float(biv_info["t_biv_thermal_c"])
    t_biv_used = (
        cfg.t_bivalent_override_c
        if cfg.t_bivalent_override_c is not None
        else t_biv_thermal
    )

    # Dispatch all 4 strategies
    dispatches: dict[str, tuple[list[float], list[float]]] = {
        "boiler_only": _dispatch_boiler_only(heat_demand, cfg.boiler_rated_thermal_kw),
        "bivalent_alternative": _dispatch_bivalent_alternative(
            outdoor_temp,
            heat_demand,
            physics.q_hp_max_kw,
            cfg.boiler_rated_thermal_kw,
            t_biv_used,
        ),
        "bivalent_parallel": _dispatch_bivalent_parallel(
            heat_demand, physics.q_hp_max_kw, cfg.boiler_rated_thermal_kw
        ),
        "price_optimal_hybrid": _dispatch_price_optimal_hybrid(
            heat_demand, pv_kw, aux_elec_kw, elec_exp_price, physics, cfg
        ),
    }

    strategies: dict[str, dict[str, Any]] = {}
    for name in _STRATEGY_NAMES:
        qh, qb = dispatches[name]
        strategies[name] = _evaluate_strategy(
            qh,
            qb,
            heat_demand,
            pv_kw,
            aux_elec_kw,
            elec_imp_price,
            elec_exp_price,
            gas_price,
            carbon_price,
            elec_ef,
            physics,
            cfg,
        )

    # Analytical switchover summary statistics
    valid_cop_econ = [c for c in physics.cop_econ if c is not None]
    valid_cop_co2 = [c for c in physics.cop_co2 if c is not None]
    mean_cop_econ = (
        math.fsum(valid_cop_econ) / len(valid_cop_econ) if valid_cop_econ else None
    )
    mean_cop_co2 = (
        math.fsum(valid_cop_co2) / len(valid_cop_co2) if valid_cop_co2 else None
    )
    econ_fav_steps = 0
    co2_fav_steps = 0
    for t in range(n_steps):
        ce = physics.cop_econ[t]
        if ce is not None and physics.hp_cop[t] >= ce:
            econ_fav_steps += 1
        elif ce is None and physics.p_elec_eff[t] <= 0.0:
            econ_fav_steps += 1
        cc = physics.cop_co2[t]
        if cc is not None and physics.hp_cop[t] >= cc:
            co2_fav_steps += 1
        elif cc is None and elec_ef[t] == 0.0:
            co2_fav_steps += 1

    analytical: dict[str, Any] = {
        "t_biv_thermal_c": t_biv_thermal,
        "q_hp_at_biv_kw": float(biv_info["q_hp_at_biv_kw"]),
        "q_load_at_biv_kw": float(biv_info["q_load_at_biv_kw"]),
        "is_monovalent_at_design": bool(biv_info["is_monovalent_at_design"]),
        "design_heat_load_kw": cfg.design_heat_load_kw,
        "mean_cop_econ": mean_cop_econ,
        "mean_cop_co2": mean_cop_co2,
        "hours_hp_economically_favorable_grid": econ_fav_steps * cfg.step_hours,
        "hours_hp_co2_favorable_grid": co2_fav_steps * cfg.step_hours,
    }
    if cfg.include_timeseries:
        analytical["timeseries"] = {
            "t_supply_c": physics.t_supply_c,
            "t_return_c": physics.t_return_c,
            "q_hp_max_kw": physics.q_hp_max_kw,
            "hp_cop": physics.hp_cop,
            "eta_boiler": physics.eta_boiler,
            "cop_econ": physics.cop_econ,
            "cop_co2": physics.cop_co2,
        }

    # Cross-strategy comparison & exact dominance verification
    kpis_bo = strategies["boiler_only"]["kpis"]
    kpis_ba = strategies["bivalent_alternative"]["kpis"]
    kpis_bp = strategies["bivalent_parallel"]["kpis"]
    kpis_po = strategies["price_optimal_hybrid"]["kpis"]

    tot_dem = float(kpis_po["total_heat_demand_kwh"])
    unmet_tol = _tol(tot_dem)
    po_unmet = float(kpis_po["total_unmet_thermal_kwh"])
    all_same_delivery = all(
        abs(float(strategies[s]["kpis"]["total_unmet_thermal_kwh"]) - po_unmet)
        <= unmet_tol
        for s in _STRATEGY_NAMES
    )

    comparable_costs = [
        float(strategies[s]["kpis"]["total_cost_eur"])
        for s in _STRATEGY_NAMES
        if abs(float(strategies[s]["kpis"]["total_unmet_thermal_kwh"]) - po_unmet)
        <= unmet_tol
    ]
    min_comp_cost = min(comparable_costs)
    po_cost = float(kpis_po["total_cost_eur"])
    cost_scale = max(abs(c) for c in comparable_costs) if comparable_costs else 1.0
    price_optimal_dominates = po_cost <= min_comp_cost + _tol(cost_scale)

    best_cost_strategy = min(
        _STRATEGY_NAMES,
        key=lambda s: float(strategies[s]["kpis"]["total_cost_eur"]),
    )

    return {
        "metadata": {
            "efficiency_basis": _EFFICIENCY_BASIS,
            "n_steps": n_steps,
            "step_hours": cfg.step_hours,
            "horizon_hours": n_steps * cfg.step_hours,
            "t_bivalent_used_c": t_biv_used,
            "bivalent_alternative_definition": _BIVALENT_ALTERNATIVE_DEFINITION,
            "include_elec_carbon_cost": cfg.include_elec_carbon_cost,
            "pv_curtailment_allowed": cfg.pv_curtailment_allowed,
            "demand_charge_eur_per_kw": cfg.demand_charge_eur_per_kw,
        },
        "analytical": analytical,
        "strategies": strategies,
        "comparison": {
            "best_cost_strategy": best_cost_strategy,
            "all_strategies_identical_thermal_delivery": all_same_delivery,
            "price_optimal_dominates_all": price_optimal_dominates,
            "price_optimal_vs_boiler_only": _compare_pair(kpis_po, kpis_bo),
            "price_optimal_vs_bivalent_parallel": _compare_pair(kpis_po, kpis_bp),
            "price_optimal_vs_bivalent_alternative": _compare_pair(kpis_po, kpis_ba),
            "bivalent_parallel_vs_boiler_only": _compare_pair(kpis_bp, kpis_bo),
            "bivalent_alternative_vs_boiler_only": _compare_pair(kpis_ba, kpis_bo),
        },
    }
