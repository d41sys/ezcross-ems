"""Municipal WtE / Biomass CHP & Flue-Gas Condensation Heat-Pump Recovery Hub Engine.

Pure stdlib-only calculation module (zero DB, I/O, network, env, or wall-clock
side effects; dict-in / dict-out; ``math.fsum`` exclusively; full ``mypy --strict``
type annotations).

Models:
1. Moisture-dependent fuel Lower Heating Value (LHV_ar), stoichiometric flue-gas
   water-vapor mass/molar balance, Antoine dew-point correlation, direct flue-gas
   condenser sensible + latent recovery sensitive to district heating return
   temperature T_ret, and flue-gas condensation heat-pump (HP) COP boost when
   T_ret exceeds the flue-gas dew point.
2. Extraction-condensing CHP steam-turbine PQ operating polygon (back-pressure
   slope c_m, power-loss coefficient c_v, optional live-steam turbine bypass for
   negative electricity prices, firing-diagram fuel throughput bounds, waste
   bunker inventory tracking, gate-fee revenue / biomass fuel cost, and biogenic
   vs fossil MSW EU ETS CO2 accounting).
3. Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick with
   scale renormalization and exact gamma == 0 handling) co-optimizing TES
   charging/discharging, CHP extraction/condensing/bypass, direct condensation,
   flue-gas heat pump, auxiliary peak boiler, heat rejection, and spot/negative
   electricity prices.
4. Fixed-heat-following CHP baseline with exact backward terminal feasibility
   envelope so optimized_cost <= baseline_cost holds unconditionally.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Physical constants & module-level defaults
# ---------------------------------------------------------------------------
_H_FG_H2O_MJ_PER_KG = 2.442  # Latent heat of vaporization of water at 25 C [MJ/kg]
_MJ_PER_MWH = 3600.0  # 1 MWh = 3600 MJ (exact)
_MOLAR_MASS_H2O = 18.01528  # kg/kmol
_MOLAR_MASS_H2 = 2.01588  # kg/kmol
_H2O_PER_H_MASS = _MOLAR_MASS_H2O / _MOLAR_MASS_H2  # ~8.93668 kg H2O / kg H
_MOLAR_MASS_DRY_FLUE_GAS = 29.8  # kg/kmol (typical N2/CO2/O2 grate flue gas)
_CP_DRY_FLUE_GAS_MJ_PER_KG_K = 0.00105  # MJ/(kg*K)
_CP_WATER_VAPOR_MJ_PER_KG_K = 0.00190  # MJ/(kg*K)
_KELVIN_OFFSET = 273.15

# Stull / NIST Antoine correlation for liquid water in kPa (valid ~1..100 C):
# log10(p_sat[kPa]) = _ANTOINE_A_KPA - _ANTOINE_B / (_ANTOINE_C + T[C])
_ANTOINE_A_KPA = 7.19621
_ANTOINE_B = 1730.63
_ANTOINE_C = 233.426

# Numerical tolerances
_EPS_HULL = 1e-12
_EPS_FEAS = 1e-9
_MIN_TES_RETENTION = 1e-12
_RENORM_LOW = 1e-3
_RENORM_HIGH = 1e3

# Default fuel & flue-gas parameters (typical European municipal WtE plant)
_DEFAULT_LHV_DRY_MJ_PER_KG = 14.5
_DEFAULT_MOISTURE_FRACTION = 0.30
_DEFAULT_HYDROGEN_DRY_FRACTION = 0.055
_DEFAULT_ASH_DRY_FRACTION = 0.15
_DEFAULT_STOICH_DRY_AIR_RATIO = 5.8
_DEFAULT_EXCESS_AIR_RATIO = 1.5
_DEFAULT_FLUE_GAS_PRESSURE_KPA = 101.325
_DEFAULT_FLUE_GAS_INLET_TEMP_C = 140.0
_DEFAULT_DIRECT_COND_PINCH_K = 5.0
_DEFAULT_DIRECT_COND_MIN_OUTLET_C = 35.0
_DEFAULT_DIRECT_COND_HX_EFF = 0.92
_DEFAULT_HP_FLUE_GAS_OUTLET_C = 30.0
_DEFAULT_HP_HX_EFF = 0.92
_DEFAULT_HP_EVAP_APPROACH_K = 4.0
_DEFAULT_HP_COND_APPROACH_K = 4.0
_DEFAULT_HP_CARNOT_EFF = 0.52
_DEFAULT_HP_COP_MIN = 1.5
_DEFAULT_HP_COP_MAX = 8.0
_DEFAULT_HP_MIN_LIFT_K = 10.0
_DEFAULT_DH_RETURN_TEMP_C = 50.0
_DEFAULT_DH_SUPPLY_TEMP_C = 85.0
_DEFAULT_AMBIENT_TEMP_C = 5.0

# Default CHP extraction-condensing polygon parameters
_DEFAULT_BOILER_EFFICIENCY = 0.88
_DEFAULT_CONDENSING_ELECTRIC_EFF = 0.28
_DEFAULT_BACK_PRESSURE_CM = 0.35
_DEFAULT_POWER_LOSS_CV = 0.15
_DEFAULT_TURBINE_BYPASS_EFF = 0.85
_DEFAULT_MAX_BYPASS_FRACTION = 1.0
_DEFAULT_FUEL_MIN_MW = 10.0
_DEFAULT_FUEL_MAX_MW = 50.0
_DEFAULT_FUEL_CO2_T_PER_MWH_LHV = 0.33
_DEFAULT_FOSSIL_FRACTION = 0.45

# Default economics & equipment capacities
_DEFAULT_FUEL_COST_EUR_PER_TONNE = 0.0
_DEFAULT_GATE_FEE_EUR_PER_TONNE = 65.0
_DEFAULT_CHP_VAR_OM_EUR_PER_MWH_FUEL = 2.0
_DEFAULT_DIRECT_COND_OM_EUR_PER_MWH = 0.2
_DEFAULT_HP_MAX_THERMAL_MW = 15.0
_DEFAULT_HP_VAR_OM_EUR_PER_MWH = 0.5
_DEFAULT_AUX_BOILER_MAX_MW = 40.0
_DEFAULT_AUX_BOILER_EFFICIENCY = 0.92
_DEFAULT_AUX_FUEL_COST_EUR_PER_MWH = 55.0
_DEFAULT_AUX_CO2_T_PER_MWH_FUEL = 0.202
_DEFAULT_AUX_VAR_OM_EUR_PER_MWH = 1.0
_DEFAULT_HEAT_DUMP_COST_EUR_PER_MWH = 0.0
_DEFAULT_ETS_PRICE_EUR_PER_TONNE = 75.0
_DEFAULT_ELEC_EXPORT_FEE_EUR_PER_MWH = 0.0
_DEFAULT_HP_ELEC_GRID_ADDER_EUR_PER_MWH = 0.0

# Default TES parameters
_DEFAULT_TES_CAPACITY_MWH = 120.0
_DEFAULT_TES_MIN_SOC_MWH = 0.0
_DEFAULT_TES_INITIAL_SOC_MWH = 40.0
_DEFAULT_TES_MAX_CHARGE_MW = 30.0
_DEFAULT_TES_MAX_DISCHARGE_MW = 30.0
_DEFAULT_TES_CHARGE_EFFICIENCY = 0.98
_DEFAULT_TES_DISCHARGE_EFFICIENCY = 0.98
_DEFAULT_TES_STANDBY_LOSS_PER_HOUR = 0.002
_DEFAULT_TES_CHARGE_COST_EUR_PER_MWH = 0.0
_DEFAULT_TES_DISCHARGE_COST_EUR_PER_MWH = 0.0

# Default bunker parameters
_DEFAULT_BUNKER_CAPACITY_TONNES = 6000.0
_DEFAULT_BUNKER_MIN_TONNES = 300.0
_DEFAULT_BUNKER_INITIAL_TONNES = 3000.0


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    """Validate a scalar numeric value, rejecting bool, NaN, +/-Inf, and out-of-range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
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


def _require_bool(value: Any, name: str) -> bool:
    """Validate a strict boolean option."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_series(
    value: Any,
    name: str,
    length: int | None = None,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> list[float]:
    """Validate a non-empty sequence of finite floats without mutating the input."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    n = len(value)
    if n == 0:
        raise ValueError(f"{name} must be non-empty")
    if length is not None and n != length:
        raise ValueError(
            f"{name} length {n} does not match expected horizon length {length}"
        )
    return [
        _require_finite_float(
            item,
            f"{name}[{idx}]",
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            strict_max=strict_max,
        )
        for idx, item in enumerate(value)
    ]


def _broadcast_param(
    params: Mapping[str, Any],
    key: str,
    default: float,
    horizon: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> list[float]:
    """Read either a scalar or length-T sequence from params, returning a fresh list."""
    raw = params.get(key, default)
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        return _require_series(
            raw,
            key,
            horizon,
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            strict_max=strict_max,
        )
    scalar = _require_finite_float(
        raw,
        key,
        min_value=min_value,
        max_value=max_value,
        strict_min=strict_min,
        strict_max=strict_max,
    )
    return [scalar] * horizon


# ---------------------------------------------------------------------------
# Pure thermodynamic functions
# ---------------------------------------------------------------------------
def saturation_vapor_pressure_kpa(temp_c: float) -> float:
    """Compute liquid-water saturation vapor pressure [kPa] via Antoine correlation."""
    t_c = _require_finite_float(temp_c, "temp_c", min_value=-50.0, max_value=200.0)
    exponent = _ANTOINE_A_KPA - _ANTOINE_B / (_ANTOINE_C + t_c)
    return float(10.0**exponent)


def flue_gas_dew_point_c(
    water_vapor_mole_fraction: float,
    flue_gas_pressure_kpa: float = _DEFAULT_FLUE_GAS_PRESSURE_KPA,
) -> float:
    """Compute flue-gas water-vapor dew-point temperature [C] from mole fraction."""
    y_h2o = _require_finite_float(
        water_vapor_mole_fraction,
        "water_vapor_mole_fraction",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    p_fg = _require_finite_float(
        flue_gas_pressure_kpa,
        "flue_gas_pressure_kpa",
        min_value=10.0,
        max_value=500.0,
    )
    p_h2o = y_h2o * p_fg
    log_p = math.log10(p_h2o)
    denom = _ANTOINE_A_KPA - log_p
    if denom <= 1e-9:
        raise ValueError(
            "Flue-gas partial pressure exceeds Antoine correlation validity range"
        )
    return (_ANTOINE_B / denom) - _ANTOINE_C


@dataclass(frozen=True)
class _StepThermo:
    lhv_ar_mj_per_kg: float
    lhv_ar_mwh_per_tonne: float
    water_vapor_mole_fraction: float
    water_partial_pressure_kpa: float
    dew_point_c: float | None
    direct_cond_outlet_c: float
    direct_sensible_mj_per_kg: float
    direct_latent_mj_per_kg: float
    direct_yield_per_lhv: float
    direct_latent_share: float
    hp_evap_sensible_mj_per_kg: float
    hp_evap_latent_mj_per_kg: float
    hp_evap_yield_per_lhv: float
    hp_evap_latent_share: float
    hp_source_temp_c: float
    hp_sink_temp_c: float
    hp_cop: float
    hp_ambient_ref_cop: float
    hp_cop_boost_ratio: float
    hp_thermal_yield_per_lhv: float
    ret_exceeds_dew_point: bool


def _compute_step_thermo(
    *,
    lhv_dry_mj_per_kg: float,
    moisture_fraction: float,
    hydrogen_dry_fraction: float,
    ash_dry_fraction: float,
    stoich_dry_air_ratio: float,
    excess_air_ratio: float,
    flue_gas_pressure_kpa: float,
    flue_gas_inlet_temp_c: float,
    dh_return_temp_c: float,
    dh_supply_temp_c: float,
    ambient_temp_c: float,
    direct_cond_pinch_k: float,
    direct_cond_min_outlet_c: float,
    direct_cond_hx_eff: float,
    hp_flue_gas_outlet_c: float,
    hp_hx_eff: float,
    hp_evap_approach_k: float,
    hp_cond_approach_k: float,
    hp_carnot_eff: float,
    hp_cop_min: float,
    hp_cop_max: float,
    hp_min_lift_k: float,
) -> _StepThermo:
    """Evaluate moisture-dependent LHV, flue-gas dew point, direct condensation, and HP COP."""
    dry_mass = 1.0 - moisture_fraction
    lhv_ar = lhv_dry_mj_per_kg * dry_mass - _H_FG_H2O_MJ_PER_KG * moisture_fraction
    if lhv_ar <= 0.0:
        raise ValueError(
            f"As-received LHV must be positive; got {lhv_ar:.4f} MJ/kg for "
            f"lhv_dry={lhv_dry_mj_per_kg}, moisture={moisture_fraction}"
        )
    lhv_ar_mwh_per_tonne = lhv_ar / 3.6

    # Stoichiometric flue-gas water & dry gas mass per kg as-received fuel
    m_h2o_comb = _H2O_PER_H_MASS * hydrogen_dry_fraction * dry_mass
    m_h2o_total = moisture_fraction + m_h2o_comb
    m_fg_wet = (
        dry_mass * (1.0 - ash_dry_fraction)
        + excess_air_ratio * stoich_dry_air_ratio * dry_mass
        + moisture_fraction
    )
    m_fg_dry = m_fg_wet - m_h2o_total
    if m_fg_dry <= 0.0:
        raise ValueError("Dry flue-gas mass per kg fuel must be positive")

    n_h2o = m_h2o_total / _MOLAR_MASS_H2O
    n_fg_dry = m_fg_dry / _MOLAR_MASS_DRY_FLUE_GAS
    y_h2o = n_h2o / (n_h2o + n_fg_dry)
    p_h2o = y_h2o * flue_gas_pressure_kpa
    t_dew = flue_gas_dew_point_c(y_h2o, flue_gas_pressure_kpa) if y_h2o > 0 else None

    def _condensed_water_mass(t_out_c: float) -> float:
        if t_dew is None or t_out_c >= t_dew:
            return 0.0
        p_sat = saturation_vapor_pressure_kpa(t_out_c)
        y_sat = min(y_h2o, p_sat / flue_gas_pressure_kpa)
        if y_sat >= 1.0 - 1e-12:
            return 0.0
        n_h2o_out = n_fg_dry * (y_sat / (1.0 - y_sat))
        return max(0.0, (n_h2o - n_h2o_out) * _MOLAR_MASS_H2O)

    # Direct flue-gas condenser (heat exchange directly to DH return water)
    t_dir_target = max(direct_cond_min_outlet_c, dh_return_temp_c + direct_cond_pinch_k)
    t_dir_out = min(flue_gas_inlet_temp_c, t_dir_target)
    dt_dir = max(0.0, flue_gas_inlet_temp_c - t_dir_out)
    # Water already condensed upstream cannot supply latent or vapor sensible heat.
    m_cond_in = _condensed_water_mass(flue_gas_inlet_temp_c)
    m_cond_at_dir = _condensed_water_mass(t_dir_out) if dt_dir > 0.0 else m_cond_in
    cp_fg_in = (
        m_fg_dry * _CP_DRY_FLUE_GAS_MJ_PER_KG_K
        + (m_h2o_total - m_cond_in) * _CP_WATER_VAPOR_MJ_PER_KG_K
    )
    q_sens_dir = cp_fg_in * dt_dir
    q_lat_dir = (m_cond_at_dir - m_cond_in) * _H_FG_H2O_MJ_PER_KG
    q_dir_total = q_sens_dir + q_lat_dir
    direct_yield = direct_cond_hx_eff * q_dir_total / lhv_ar
    direct_latent_share = (q_lat_dir / q_dir_total) if q_dir_total > 0.0 else 0.0

    # Flue-gas condensation heat pump (sub-cooling flue gas from t_dir_out down to hp_flue_gas_outlet_c)
    t_hp_out = min(t_dir_out, hp_flue_gas_outlet_c)
    dt_hp = max(0.0, t_dir_out - t_hp_out)
    m_h2o_after_dir = m_h2o_total - m_cond_at_dir
    cp_fg_after_dir = (
        m_fg_dry * _CP_DRY_FLUE_GAS_MJ_PER_KG_K
        + m_h2o_after_dir * _CP_WATER_VAPOR_MJ_PER_KG_K
    )
    q_sens_hp = cp_fg_after_dir * dt_hp
    m_cond_at_hp = _condensed_water_mass(t_hp_out) if dt_hp > 0.0 else m_cond_at_dir
    q_lat_hp = (m_cond_at_hp - m_cond_at_dir) * _H_FG_H2O_MJ_PER_KG
    q_evap_total = q_sens_hp + q_lat_hp
    hp_evap_yield = hp_hx_eff * q_evap_total / lhv_ar
    hp_evap_latent_share = (q_lat_hp / q_evap_total) if q_evap_total > 0.0 else 0.0

    # Flue-gas HP source & sink temperatures and Lorenz/Carnot COP
    # When T_ret exceeds T_dew, direct condensation stops above T_dew so the HP
    # evaporator receives high-temperature latent condensation starting at T_dew,
    # yielding a strong COP boost over ambient-source heat pumps.
    t_src_in = (
        min(t_dir_out, t_dew) if q_lat_hp > 0.0 and t_dew is not None else t_dir_out
    )
    t_src_c = 0.5 * (t_src_in + t_hp_out) - hp_evap_approach_k
    t_sink_c = 0.5 * (dh_return_temp_c + dh_supply_temp_c) + hp_cond_approach_k

    t_sink_k = t_sink_c + _KELVIN_OFFSET
    t_src_k = t_src_c + _KELVIN_OFFSET
    lift_k = max(hp_min_lift_k, t_sink_k - t_src_k)
    cop_raw = hp_carnot_eff * (t_sink_k / lift_k)
    hp_cop = max(hp_cop_min, min(hp_cop_max, cop_raw))

    t_amb_src_k = (ambient_temp_c - hp_evap_approach_k) + _KELVIN_OFFSET
    amb_lift_k = max(hp_min_lift_k, t_sink_k - t_amb_src_k)
    cop_amb_raw = hp_carnot_eff * (t_sink_k / amb_lift_k)
    hp_ambient_ref_cop = max(hp_cop_min, min(hp_cop_max, cop_amb_raw))
    hp_cop_boost_ratio = hp_cop / hp_ambient_ref_cop

    hp_thermal_yield = (
        hp_evap_yield * (hp_cop / (hp_cop - 1.0)) if hp_evap_yield > 0.0 else 0.0
    )
    return _StepThermo(
        lhv_ar_mj_per_kg=lhv_ar,
        lhv_ar_mwh_per_tonne=lhv_ar_mwh_per_tonne,
        water_vapor_mole_fraction=y_h2o,
        water_partial_pressure_kpa=p_h2o,
        dew_point_c=t_dew,
        direct_cond_outlet_c=t_dir_out,
        direct_sensible_mj_per_kg=q_sens_dir,
        direct_latent_mj_per_kg=q_lat_dir,
        direct_yield_per_lhv=direct_yield,
        direct_latent_share=direct_latent_share,
        hp_evap_sensible_mj_per_kg=q_sens_hp,
        hp_evap_latent_mj_per_kg=q_lat_hp,
        hp_evap_yield_per_lhv=hp_evap_yield,
        hp_evap_latent_share=hp_evap_latent_share,
        hp_source_temp_c=t_src_c,
        hp_sink_temp_c=t_sink_c,
        hp_cop=hp_cop,
        hp_ambient_ref_cop=hp_ambient_ref_cop,
        hp_cop_boost_ratio=hp_cop_boost_ratio,
        hp_thermal_yield_per_lhv=hp_thermal_yield,
        ret_exceeds_dew_point=(
            t_dew is not None and dh_return_temp_c + direct_cond_pinch_k >= t_dew
        ),
    )


def calculate_fuel_lhv_and_flue_gas(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute moisture-dependent fuel LHV, flue-gas dew point, direct condensation, and HP COP.

    Args:
        params: Mapping of fuel, flue-gas, district heating, and heat-pump thermodynamic
            parameters (SI units: MJ/kg, mass fractions in [0, 1), kPa, deg C, K).

    Returns:
        Dictionary with ``lhv_ar_mj_per_kg``, ``lhv_ar_mwh_per_tonne``,
        ``flue_gas_dew_point_c``, ``water_vapor_mole_fraction``, direct and HP
        recovery yields (per unit fuel LHV), ``hp_cop``, and ``hp_cop_boost_ratio``.
        The dew point is based on the combustion water balance before cooling and
        is ``None`` for flue gas without water.
    """
    lhv_dry = _require_finite_float(
        params.get("lhv_dry_mj_per_kg", _DEFAULT_LHV_DRY_MJ_PER_KG),
        "lhv_dry_mj_per_kg",
        min_value=0.0,
        strict_min=True,
    )
    moisture = _require_finite_float(
        params.get("moisture_fraction", _DEFAULT_MOISTURE_FRACTION),
        "moisture_fraction",
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )
    hydrogen_dry = _require_finite_float(
        params.get("hydrogen_dry_fraction", _DEFAULT_HYDROGEN_DRY_FRACTION),
        "hydrogen_dry_fraction",
        min_value=0.0,
        max_value=0.25,
    )
    ash_dry = _require_finite_float(
        params.get("ash_dry_fraction", _DEFAULT_ASH_DRY_FRACTION),
        "ash_dry_fraction",
        min_value=0.0,
        max_value=0.6,
    )
    stoich_air = _require_finite_float(
        params.get("stoich_dry_air_ratio", _DEFAULT_STOICH_DRY_AIR_RATIO),
        "stoich_dry_air_ratio",
        min_value=1.0,
        max_value=20.0,
    )
    excess_air = _require_finite_float(
        params.get("excess_air_ratio", _DEFAULT_EXCESS_AIR_RATIO),
        "excess_air_ratio",
        min_value=1.0,
        max_value=5.0,
    )
    p_fg = _require_finite_float(
        params.get("flue_gas_pressure_kpa", _DEFAULT_FLUE_GAS_PRESSURE_KPA),
        "flue_gas_pressure_kpa",
        min_value=50.0,
        max_value=250.0,
    )
    t_fg_in = _require_finite_float(
        params.get("flue_gas_inlet_temp_c", _DEFAULT_FLUE_GAS_INLET_TEMP_C),
        "flue_gas_inlet_temp_c",
        min_value=40.0,
        max_value=350.0,
    )
    t_ret = _require_finite_float(
        params.get("dh_return_temp_c", _DEFAULT_DH_RETURN_TEMP_C),
        "dh_return_temp_c",
        min_value=15.0,
        max_value=120.0,
    )
    t_sup = _require_finite_float(
        params.get("dh_supply_temp_c", _DEFAULT_DH_SUPPLY_TEMP_C),
        "dh_supply_temp_c",
        min_value=t_ret,
        max_value=150.0,
    )
    t_amb = _require_finite_float(
        params.get("ambient_temp_c", _DEFAULT_AMBIENT_TEMP_C),
        "ambient_temp_c",
        min_value=-40.0,
        max_value=50.0,
    )
    dir_pinch = _require_finite_float(
        params.get("direct_cond_pinch_k", _DEFAULT_DIRECT_COND_PINCH_K),
        "direct_cond_pinch_k",
        min_value=0.0,
        max_value=30.0,
    )
    dir_min_out = _require_finite_float(
        params.get("direct_cond_min_outlet_c", _DEFAULT_DIRECT_COND_MIN_OUTLET_C),
        "direct_cond_min_outlet_c",
        min_value=10.0,
        max_value=120.0,
    )
    dir_eff = _require_finite_float(
        params.get("direct_cond_hx_eff", _DEFAULT_DIRECT_COND_HX_EFF),
        "direct_cond_hx_eff",
        min_value=0.0,
        max_value=1.0,
    )
    hp_fg_out = _require_finite_float(
        params.get("hp_flue_gas_outlet_c", _DEFAULT_HP_FLUE_GAS_OUTLET_C),
        "hp_flue_gas_outlet_c",
        min_value=5.0,
        max_value=100.0,
    )
    hp_hx_eff = _require_finite_float(
        params.get("hp_hx_eff", _DEFAULT_HP_HX_EFF),
        "hp_hx_eff",
        min_value=0.0,
        max_value=1.0,
    )
    hp_evap_app = _require_finite_float(
        params.get("hp_evap_approach_k", _DEFAULT_HP_EVAP_APPROACH_K),
        "hp_evap_approach_k",
        min_value=0.0,
        max_value=25.0,
    )
    hp_cond_app = _require_finite_float(
        params.get("hp_cond_approach_k", _DEFAULT_HP_COND_APPROACH_K),
        "hp_cond_approach_k",
        min_value=0.0,
        max_value=25.0,
    )
    hp_carnot = _require_finite_float(
        params.get("hp_carnot_eff", _DEFAULT_HP_CARNOT_EFF),
        "hp_carnot_eff",
        min_value=0.1,
        max_value=0.85,
    )
    hp_cop_min = _require_finite_float(
        params.get("hp_cop_min", _DEFAULT_HP_COP_MIN),
        "hp_cop_min",
        min_value=1.05,
        max_value=10.0,
    )
    hp_cop_max = _require_finite_float(
        params.get("hp_cop_max", _DEFAULT_HP_COP_MAX),
        "hp_cop_max",
        min_value=hp_cop_min,
        max_value=15.0,
    )
    hp_min_lift = _require_finite_float(
        params.get("hp_min_lift_k", _DEFAULT_HP_MIN_LIFT_K),
        "hp_min_lift_k",
        min_value=1.0,
        max_value=60.0,
    )
    res = _compute_step_thermo(
        lhv_dry_mj_per_kg=lhv_dry,
        moisture_fraction=moisture,
        hydrogen_dry_fraction=hydrogen_dry,
        ash_dry_fraction=ash_dry,
        stoich_dry_air_ratio=stoich_air,
        excess_air_ratio=excess_air,
        flue_gas_pressure_kpa=p_fg,
        flue_gas_inlet_temp_c=t_fg_in,
        dh_return_temp_c=t_ret,
        dh_supply_temp_c=t_sup,
        ambient_temp_c=t_amb,
        direct_cond_pinch_k=dir_pinch,
        direct_cond_min_outlet_c=dir_min_out,
        direct_cond_hx_eff=dir_eff,
        hp_flue_gas_outlet_c=hp_fg_out,
        hp_hx_eff=hp_hx_eff,
        hp_evap_approach_k=hp_evap_app,
        hp_cond_approach_k=hp_cond_app,
        hp_carnot_eff=hp_carnot,
        hp_cop_min=hp_cop_min,
        hp_cop_max=hp_cop_max,
        hp_min_lift_k=hp_min_lift,
    )
    return {
        "lhv_ar_mj_per_kg": res.lhv_ar_mj_per_kg,
        "lhv_ar_mwh_per_tonne": res.lhv_ar_mwh_per_tonne,
        "water_vapor_mole_fraction": res.water_vapor_mole_fraction,
        "water_partial_pressure_kpa": res.water_partial_pressure_kpa,
        "flue_gas_dew_point_c": res.dew_point_c,
        "direct_cond_outlet_c": res.direct_cond_outlet_c,
        "direct_sensible_mj_per_kg": res.direct_sensible_mj_per_kg,
        "direct_latent_mj_per_kg": res.direct_latent_mj_per_kg,
        "direct_yield_per_lhv": res.direct_yield_per_lhv,
        "direct_latent_share": res.direct_latent_share,
        "hp_evap_sensible_mj_per_kg": res.hp_evap_sensible_mj_per_kg,
        "hp_evap_latent_mj_per_kg": res.hp_evap_latent_mj_per_kg,
        "hp_evap_yield_per_lhv": res.hp_evap_yield_per_lhv,
        "hp_evap_latent_share": res.hp_evap_latent_share,
        "hp_source_temp_c": res.hp_source_temp_c,
        "hp_sink_temp_c": res.hp_sink_temp_c,
        "hp_cop": res.hp_cop,
        "hp_ambient_ref_cop": res.hp_ambient_ref_cop,
        "hp_cop_boost_ratio": res.hp_cop_boost_ratio,
        "hp_thermal_yield_per_lhv": res.hp_thermal_yield_per_lhv,
        "ret_exceeds_dew_point": res.ret_exceeds_dew_point,
    }


def calculate_chp_operating_polygon(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute the extraction-condensing CHP PQ operating polygon and emission factors.

    Args:
        params: Mapping with CHP efficiencies, back-pressure slope ``back_pressure_cm``,
            power-loss coefficient ``power_loss_cv``, fuel bounds, bypass settings,
            gate fee / fuel cost, and fossil vs biogenic CO2 parameters.

    Returns:
        Dictionary describing the feasible PQ vertices, efficiencies, and CO2 intensities.
    """
    boiler_eff = _require_finite_float(
        params.get("boiler_efficiency", _DEFAULT_BOILER_EFFICIENCY),
        "boiler_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_e_cond = _require_finite_float(
        params.get("condensing_electric_efficiency", _DEFAULT_CONDENSING_ELECTRIC_EFF),
        "condensing_electric_efficiency",
        min_value=0.0,
        max_value=boiler_eff,
        strict_min=True,
    )
    cm = _require_finite_float(
        params.get("back_pressure_cm", _DEFAULT_BACK_PRESSURE_CM),
        "back_pressure_cm",
        min_value=0.0,
        strict_min=True,
    )
    cv = _require_finite_float(
        params.get("power_loss_cv", _DEFAULT_POWER_LOSS_CV),
        "power_loss_cv",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    total_bp_eff = (1.0 + cm) * eta_e_cond / (cm + cv)
    if total_bp_eff > boiler_eff + 1e-12:
        raise ValueError(
            f"Inconsistent CHP polygon: back-pressure total efficiency {total_bp_eff:.4f} "
            f"exceeds boiler_efficiency {boiler_eff:.4f}"
        )
    allow_bypass = _require_bool(
        params.get("allow_turbine_bypass", True),
        "allow_turbine_bypass",
    )
    default_byp_eff = min(boiler_eff, _DEFAULT_TURBINE_BYPASS_EFF)
    byp_eff = _require_finite_float(
        params.get("turbine_bypass_efficiency", default_byp_eff),
        "turbine_bypass_efficiency",
        min_value=0.0,
        max_value=boiler_eff,
        strict_min=True,
    )
    max_byp_frac = (
        _require_finite_float(
            params.get("max_bypass_fraction", _DEFAULT_MAX_BYPASS_FRACTION),
            "max_bypass_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        if allow_bypass
        else 0.0
    )
    f_min = _require_finite_float(
        params.get("fuel_min_mw", _DEFAULT_FUEL_MIN_MW),
        "fuel_min_mw",
        min_value=0.0,
    )
    f_max = _require_finite_float(
        params.get("fuel_max_mw", _DEFAULT_FUEL_MAX_MW),
        "fuel_max_mw",
        min_value=f_min,
    )
    fuel_co2 = _require_finite_float(
        params.get("fuel_co2_t_per_mwh_lhv", _DEFAULT_FUEL_CO2_T_PER_MWH_LHV),
        "fuel_co2_t_per_mwh_lhv",
        min_value=0.0,
    )
    fossil_frac = _require_finite_float(
        params.get("fossil_fraction", _DEFAULT_FOSSIL_FRACTION),
        "fossil_fraction",
        min_value=0.0,
        max_value=1.0,
    )

    r_ext = eta_e_cond / (cm + cv)
    p_bp_per_f = cm * r_ext
    q_max_byp_per_f = (1.0 - max_byp_frac) * r_ext + max_byp_frac * byp_eff
    p_max_byp_per_f = (1.0 - max_byp_frac) * p_bp_per_f

    vertices = [
        {"mode": "min_fuel_condensing", "q_mw": 0.0, "p_mw": eta_e_cond * f_min},
        {"mode": "max_fuel_condensing", "q_mw": 0.0, "p_mw": eta_e_cond * f_max},
        {
            "mode": "max_fuel_back_pressure",
            "q_mw": r_ext * f_max,
            "p_mw": p_bp_per_f * f_max,
        },
        {
            "mode": "min_fuel_back_pressure",
            "q_mw": r_ext * f_min,
            "p_mw": p_bp_per_f * f_min,
        },
    ]
    if max_byp_frac > 0.0:
        vertices.append(
            {
                "mode": "max_fuel_turbine_bypass",
                "q_mw": q_max_byp_per_f * f_max,
                "p_mw": p_max_byp_per_f * f_max,
            }
        )
        vertices.append(
            {
                "mode": "min_fuel_turbine_bypass",
                "q_mw": q_max_byp_per_f * f_min,
                "p_mw": p_max_byp_per_f * f_min,
            }
        )
        if max_byp_frac < 1.0:
            for label, fuel_mw in (("max", f_max), ("min", f_min)):
                vertices.append(
                    {
                        "mode": f"{label}_fuel_bypass_condensing",
                        "q_mw": max_byp_frac * byp_eff * fuel_mw,
                        "p_mw": (1.0 - max_byp_frac) * eta_e_cond * fuel_mw,
                    }
                )

    return {
        "boiler_efficiency": boiler_eff,
        "condensing_electric_efficiency": eta_e_cond,
        "back_pressure_cm": cm,
        "power_loss_cv": cv,
        "back_pressure_heat_yield": r_ext,
        "back_pressure_electric_yield": p_bp_per_f,
        "back_pressure_total_efficiency": total_bp_eff,
        "turbine_bypass_efficiency": byp_eff,
        "max_bypass_fraction": max_byp_frac,
        "fuel_min_mw": f_min,
        "fuel_max_mw": f_max,
        "fossil_co2_t_per_mwh_lhv": fuel_co2 * fossil_frac,
        "biogenic_co2_t_per_mwh_lhv": fuel_co2 * (1.0 - fossil_frac),
        "vertices": vertices,
    }


# ---------------------------------------------------------------------------
# Exact per-step convex piecewise-linear stage cost builder
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _PlantState:
    w_cond: float  # fuel share in pure condensing mode [MW_fuel]
    w_bp: float  # fuel share in back-pressure mode [MW_fuel]
    w_byp: float  # fuel share in turbine-bypass mode [MW_fuel]
    q_dir: float  # direct flue-gas condenser heat [MW_th]
    q_hp: float  # flue-gas HP thermal output [MW_th]
    q_aux: float  # auxiliary boiler thermal output [MW_th]
    q_dump: float  # rejected excess heat [MW_th]


def _lerp_plant(a: _PlantState, b: _PlantState, theta: float) -> _PlantState:
    omt = 1.0 - theta
    return _PlantState(
        w_cond=omt * a.w_cond + theta * b.w_cond,
        w_bp=omt * a.w_bp + theta * b.w_bp,
        w_byp=omt * a.w_byp + theta * b.w_byp,
        q_dir=omt * a.q_dir + theta * b.q_dir,
        q_hp=omt * a.q_hp + theta * b.q_hp,
        q_aux=omt * a.q_aux + theta * b.q_aux,
        q_dump=omt * a.q_dump + theta * b.q_dump,
    )


@dataclass(frozen=True)
class _HullPoint2D:
    x: float
    y: float
    payload: Any


def _lower_convex_hull_2d(points: Sequence[_HullPoint2D]) -> list[_HullPoint2D]:
    """Compute exact 2D lower convex hull of points (x, y) via Andrew's monotone chain."""
    if not points:
        return []
    ordered = sorted(points, key=lambda p: (p.x, p.y))
    # Deduplicate near-identical x, retaining minimum y
    dedup: list[_HullPoint2D] = [ordered[0]]
    for pt in ordered[1:]:
        prev = dedup[-1]
        if abs(pt.x - prev.x) <= _EPS_HULL * max(1.0, abs(pt.x), abs(prev.x)):
            if pt.y < prev.y:
                dedup[-1] = pt
        else:
            dedup.append(pt)

    hull: list[_HullPoint2D] = []
    for pt in dedup:
        while len(hull) >= 2:
            p1 = hull[-2]
            p2 = hull[-1]
            dx1 = p2.x - p1.x
            dx2 = pt.x - p2.x
            s1 = (p2.y - p1.y) / dx1
            s2 = (pt.y - p2.y) / dx2
            if s1 >= s2 - _EPS_HULL * max(1.0, abs(s1), abs(s2)):
                hull.pop()
            else:
                break
        hull.append(pt)
    return hull


@dataclass(frozen=True)
class _PwlCurve:
    """Convex piecewise-linear function defined by sorted knots and exact primal payloads."""

    xs: tuple[float, ...]
    ys: tuple[float, ...]
    payloads: tuple[Any, ...]
    slopes: tuple[float, ...]
    widths: tuple[float, ...]


def _hull_to_pwl(hull: Sequence[_HullPoint2D]) -> _PwlCurve:
    xs = tuple(p.x for p in hull)
    ys = tuple(p.y for p in hull)
    payloads = tuple(p.payload for p in hull)
    widths: list[float] = []
    slopes: list[float] = []
    for i in range(len(hull) - 1):
        w = xs[i + 1] - xs[i]
        s = (ys[i + 1] - ys[i]) / w
        widths.append(w)
        slopes.append(s)
    return _PwlCurve(
        xs=xs,
        ys=ys,
        payloads=payloads,
        slopes=tuple(slopes),
        widths=tuple(widths),
    )


def _eval_pwl_plant(curve: _PwlCurve, x: float) -> tuple[float, _PlantState]:
    """Evaluate convex PWL plant curve and reconstruct exact primal _PlantState."""
    xs = curve.xs
    ys = curve.ys
    payloads = curve.payloads
    n = len(xs)
    if n == 1 or x <= xs[0]:
        st0: _PlantState = payloads[0]
        return ys[0], st0
    if x >= xs[-1]:
        st_last: _PlantState = payloads[-1]
        return ys[-1], st_last
    lo = 0
    hi = n - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    dx = xs[hi] - xs[lo]
    theta = (x - xs[lo]) / dx if dx > 0.0 else 0.0
    theta = max(0.0, min(1.0, theta))
    val = (1.0 - theta) * ys[lo] + theta * ys[hi]
    st_a: _PlantState = payloads[lo]
    st_b: _PlantState = payloads[hi]
    return val, _lerp_plant(st_a, st_b, theta)


@dataclass(frozen=True)
class _StepEconomics:
    f_min: float
    f_max: float
    eta_e_cond: float
    r_ext: float
    p_bp_per_f: float
    byp_eff: float
    max_byp_frac: float
    alpha_dir: float
    beta_hp: float
    q_hp_max: float
    q_aux_max: float
    c_fuel_net_per_mwh: float
    elec_exp_price: float
    c_dir_om: float
    c_hp_per_mwh: float
    c_aux_per_mwh: float
    c_dump_per_mwh: float
    allow_heat_dump: bool


def _build_plant_heat_curve(
    se: _StepEconomics, demand_mw: float, max_dis_mw: float
) -> _PwlCurve:
    """Build exact convex PWL hub heat-supply cost curve g_t(h) [EUR/h vs MW_th].

    Projects the exact 5D plant polytope (CHP condensing/back-pressure/bypass +
    direct flue-gas condenser + flue-gas HP), convolves with auxiliary peak boiler
    and optional heat rejection, returning exact knots and primal states.
    """
    # 1. Exact candidate fuel levels {F_min, F_max, f_knee}
    f_candidates: list[float] = [se.f_min]
    if se.f_max > se.f_min + _EPS_HULL:
        f_candidates.append(se.f_max)
    if se.beta_hp > 0.0 and se.q_hp_max > 0.0:
        f_knee = se.q_hp_max / se.beta_hp
        if se.f_min + _EPS_HULL < f_knee < se.f_max - _EPS_HULL:
            f_candidates.append(f_knee)

    a_cond = se.c_fuel_net_per_mwh - se.elec_exp_price * se.eta_e_cond
    a_bp = se.c_fuel_net_per_mwh - se.elec_exp_price * se.p_bp_per_f
    a_byp = se.c_fuel_net_per_mwh

    phi = se.max_byp_frac
    mode_templates: list[tuple[float, float, float]] = [
        (1.0, 0.0, 0.0),  # pure condensing
        (0.0, 1.0, 0.0),  # pure back-pressure
    ]
    if phi > 0.0:
        mode_templates.append((1.0 - phi, 0.0, phi))  # max bypass + condensing
        if phi < 1.0:
            mode_templates.append((0.0, 1.0 - phi, phi))  # max bypass + back-pressure

    cand_pts: list[_HullPoint2D] = []
    for f_val in f_candidates:
        q_dir_hi = se.alpha_dir * f_val
        q_hp_hi = min(se.q_hp_max, se.beta_hp * f_val)
        dir_choices = (0.0, q_dir_hi) if q_dir_hi > _EPS_HULL else (0.0,)
        hp_choices = (0.0, q_hp_hi) if q_hp_hi > _EPS_HULL else (0.0,)
        for s_cond, s_bp, s_byp in mode_templates:
            w_cond = s_cond * f_val
            w_bp = s_bp * f_val
            w_byp = s_byp * f_val
            q_chp = se.r_ext * w_bp + se.byp_eff * w_byp
            cost_chp = math.fsum([a_cond * w_cond, a_bp * w_bp, a_byp * w_byp])
            for q_dir in dir_choices:
                for q_hp in hp_choices:
                    h_val = math.fsum([q_chp, q_dir, q_hp])
                    c_val = math.fsum(
                        [cost_chp, se.c_dir_om * q_dir, se.c_hp_per_mwh * q_hp]
                    )
                    cand_pts.append(
                        _HullPoint2D(
                            x=h_val,
                            y=c_val,
                            payload=_PlantState(
                                w_cond=w_cond,
                                w_bp=w_bp,
                                w_byp=w_byp,
                                q_dir=q_dir,
                                q_hp=q_hp,
                                q_aux=0.0,
                                q_dump=0.0,
                            ),
                        )
                    )

    plant_hull = _lower_convex_hull_2d(cand_pts)
    plant_curve = _hull_to_pwl(plant_hull)

    # 2. Exact infimal convolution with auxiliary peak boiler q_aux in [0, q_aux_max]
    # Build merged segments sorted by ascending slope.
    # Each segment is (slope, delta_h, kind, plant_idx_or_none)
    merged_segs: list[tuple[float, float, int]] = [
        (plant_curve.slopes[i], plant_curve.widths[i], i)
        for i in range(len(plant_curve.slopes))
    ]
    if se.q_aux_max > 0.0:
        merged_segs.append((se.c_aux_per_mwh, se.q_aux_max, -1))
    merged_segs.sort(key=lambda item: item[0])

    # Walk merged segments to build knots of G = plant (+) aux
    cur_h = plant_curve.xs[0]
    cur_y = plant_curve.ys[0]
    cur_plant: _PlantState = plant_curve.payloads[0]
    cur_aux = 0.0
    g_pts: list[_HullPoint2D] = [
        _HullPoint2D(
            x=cur_h,
            y=cur_y,
            payload=_PlantState(
                w_cond=cur_plant.w_cond,
                w_bp=cur_plant.w_bp,
                w_byp=cur_plant.w_byp,
                q_dir=cur_plant.q_dir,
                q_hp=cur_plant.q_hp,
                q_aux=0.0,
                q_dump=0.0,
            ),
        )
    ]
    for seg_slope, seg_dh, seg_idx in merged_segs:
        cur_h += seg_dh
        cur_y += seg_slope * seg_dh
        if seg_idx == -1:
            cur_aux += seg_dh
        else:
            cur_plant = plant_curve.payloads[seg_idx + 1]
        g_pts.append(
            _HullPoint2D(
                x=cur_h,
                y=cur_y,
                payload=_PlantState(
                    w_cond=cur_plant.w_cond,
                    w_bp=cur_plant.w_bp,
                    w_byp=cur_plant.w_byp,
                    q_dir=cur_plant.q_dir,
                    q_hp=cur_plant.q_hp,
                    q_aux=cur_aux,
                    q_dump=0.0,
                ),
            )
        )

    g_hull = _lower_convex_hull_2d(g_pts)
    g_curve = _hull_to_pwl(g_hull)

    # 3. Exact infimal convolution with heat rejection q_dump >= 0 (cost c_dump * q_dump)
    if not se.allow_heat_dump:
        return g_curve

    # Advance left endpoint past any segment with slope < -c_dump (where producing
    # more heat and dumping it strictly lowers cost, e.g. deeply negative elec price).
    start_idx = 0
    neg_c_dump = -se.c_dump_per_mwh
    while (
        start_idx < len(g_curve.slopes)
        and g_curve.slopes[start_idx] < neg_c_dump - _EPS_HULL
    ):
        start_idx += 1

    kept_pts: list[_HullPoint2D] = [
        _HullPoint2D(x=g_curve.xs[i], y=g_curve.ys[i], payload=g_curve.payloads[i])
        for i in range(start_idx, len(g_curve.xs))
    ]
    # Prepend left endpoint extending down to min possible h = demand_mw - max_dis_mw
    h_floor = min(kept_pts[0].x, demand_mw - max_dis_mw)
    if h_floor < kept_pts[0].x - _EPS_HULL:
        anchor = kept_pts[0]
        dump_amt = anchor.x - h_floor
        st_a: _PlantState = anchor.payload
        dump_pt = _HullPoint2D(
            x=h_floor,
            y=anchor.y + se.c_dump_per_mwh * dump_amt,
            payload=_PlantState(
                w_cond=st_a.w_cond,
                w_bp=st_a.w_bp,
                w_byp=st_a.w_byp,
                q_dir=st_a.q_dir,
                q_hp=st_a.q_hp,
                q_aux=st_a.q_aux,
                q_dump=st_a.q_dump + dump_amt,
            ),
        )
        kept_pts = [dump_pt, *kept_pts]
    return _hull_to_pwl(_lower_convex_hull_2d(kept_pts))


@dataclass(frozen=True)
class _TesStageState:
    q_ch_mw: float
    q_dis_mw: float
    plant: _PlantState


def _lerp_tes_stage(
    a: _TesStageState, b: _TesStageState, theta: float
) -> _TesStageState:
    omt = 1.0 - theta
    return _TesStageState(
        q_ch_mw=omt * a.q_ch_mw + theta * b.q_ch_mw,
        q_dis_mw=omt * a.q_dis_mw + theta * b.q_dis_mw,
        plant=_lerp_plant(a.plant, b.plant, theta),
    )


def _build_tes_stage_curve(
    g_curve: _PwlCurve,
    *,
    dt_h: float,
    demand_mw: float,
    q_ch_max_mw: float,
    q_dis_max_mw: float,
    eta_ch: float,
    eta_dis: float,
    c_ch_eur_per_mwh: float,
    c_dis_eur_per_mwh: float,
) -> _PwlCurve:
    """Project (q_ch, q_dis, H) onto scalar TES state change DeltaE = E_{t+1} - gamma_t E_t.

    Exact 2D lower convex hull over the rectangle [0, q_ch_max] x [0, q_dis_max]
    intersected with every breakpoint slab of g_curve(h). Matches the dense LP
    stage cost identically for all price signs, dump costs, and asymmetric efficiencies.
    """
    h_min = g_curve.xs[0]
    h_max = g_curve.xs[-1]

    cand_pts: list[_HullPoint2D] = []

    def _add_candidate(q_ch: float, q_dis: float) -> None:
        h_mw = demand_mw + q_ch - q_dis
        if h_mw < h_min - _EPS_FEAS or h_mw > h_max + _EPS_FEAS:
            return
        h_clamped = max(h_min, min(h_max, h_mw))
        g_eur_per_h, st = _eval_pwl_plant(g_curve, h_clamped)
        cost_eur = math.fsum(
            [
                g_eur_per_h * dt_h,
                c_ch_eur_per_mwh * q_ch * dt_h,
                c_dis_eur_per_mwh * q_dis * dt_h,
            ]
        )
        delta_e_mwh = (eta_ch * q_ch - q_dis / eta_dis) * dt_h
        cand_pts.append(
            _HullPoint2D(
                x=delta_e_mwh,
                y=cost_eur,
                payload=_TesStageState(q_ch_mw=q_ch, q_dis_mw=q_dis, plant=st),
            )
        )

    # 1. Four corners of [0, q_ch_max] x [0, q_dis_max]
    _add_candidate(0.0, 0.0)
    if q_ch_max_mw > 0.0:
        _add_candidate(q_ch_max_mw, 0.0)
    if q_dis_max_mw > 0.0:
        _add_candidate(0.0, q_dis_max_mw)
    if q_ch_max_mw > 0.0 and q_dis_max_mw > 0.0:
        _add_candidate(q_ch_max_mw, q_dis_max_mw)

    # 2. Intersections of every knot diagonal q_ch - q_dis = h_k - demand_mw with the box
    for h_k in g_curve.xs:
        u = h_k - demand_mw
        q_dis_lo = max(0.0, -u)
        q_dis_hi = min(q_dis_max_mw, q_ch_max_mw - u)
        if q_dis_lo <= q_dis_hi + _EPS_HULL:
            q_dis_lo_c = max(0.0, min(q_dis_max_mw, q_dis_lo))
            q_dis_hi_c = max(0.0, min(q_dis_max_mw, q_dis_hi))
            _add_candidate(max(0.0, min(q_ch_max_mw, q_dis_lo_c + u)), q_dis_lo_c)
            if q_dis_hi_c > q_dis_lo_c + _EPS_HULL:
                _add_candidate(max(0.0, min(q_ch_max_mw, q_dis_hi_c + u)), q_dis_hi_c)

    if not cand_pts:
        raise ValueError(
            f"Infeasible thermal balance at demand={demand_mw:.3f} MW: "
            f"hub supply range [{h_min:.3f}, {h_max:.3f}] MW cannot cover demand even with TES"
        )
    hull = _lower_convex_hull_2d(cand_pts)
    return _hull_to_pwl(hull)


def _eval_tes_stage(curve: _PwlCurve, delta_e: float) -> tuple[float, _TesStageState]:
    """Evaluate J_t(delta_e) and recover exact primal (q_ch, q_dis, _PlantState)."""
    xs = curve.xs
    ys = curve.ys
    payloads = curve.payloads
    n = len(xs)
    if n == 1 or delta_e <= xs[0]:
        st0: _TesStageState = payloads[0]
        return ys[0], st0
    if delta_e >= xs[-1]:
        st_last: _TesStageState = payloads[-1]
        return ys[-1], st_last
    lo = 0
    hi = n - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= delta_e:
            lo = mid
        else:
            hi = mid
    dx = xs[hi] - xs[lo]
    theta = (delta_e - xs[lo]) / dx if dx > 0.0 else 0.0
    theta = max(0.0, min(1.0, theta))
    val = (1.0 - theta) * ys[lo] + theta * ys[hi]
    st_a: _TesStageState = payloads[lo]
    st_b: _TesStageState = payloads[hi]
    return val, _lerp_tes_stage(st_a, st_b, theta)


@dataclass(frozen=True)
class _TesStageSpec:
    g_curve: _PwlCurve
    dt_h: float
    demand_mw: float
    q_ch_max_mw: float
    q_dis_max_mw: float
    eta_ch: float
    eta_dis: float
    c_ch_eur_per_mwh: float
    c_dis_eur_per_mwh: float


def _eval_one_way_tes_flow(
    spec: _TesStageSpec, delta_e: float
) -> tuple[float, _TesStageState] | None:
    """Cost and primal of the flow that reaches delta_e by charging or discharging only.

    Returns ``None`` when that flow breaks the power or hub heat limits.
    """
    if delta_e >= 0.0:
        q_ch = delta_e / (spec.eta_ch * spec.dt_h)
        q_dis = 0.0
    else:
        q_ch = 0.0
        q_dis = -delta_e * spec.eta_dis / spec.dt_h
    if q_ch > spec.q_ch_max_mw + _EPS_FEAS or q_dis > spec.q_dis_max_mw + _EPS_FEAS:
        return None
    g_curve = spec.g_curve
    h_mw = spec.demand_mw + q_ch - q_dis
    if h_mw < g_curve.xs[0] - _EPS_FEAS or h_mw > g_curve.xs[-1] + _EPS_FEAS:
        return None
    g_eur_per_h, plant = _eval_pwl_plant(
        g_curve, max(g_curve.xs[0], min(g_curve.xs[-1], h_mw))
    )
    cost_eur = math.fsum(
        [
            g_eur_per_h * spec.dt_h,
            spec.c_ch_eur_per_mwh * q_ch * spec.dt_h,
            spec.c_dis_eur_per_mwh * q_dis * spec.dt_h,
        ]
    )
    return cost_eur, _TesStageState(q_ch_mw=q_ch, q_dis_mw=q_dis, plant=plant)


def _cycling_tie_tol(cost_eur: float) -> float:
    return _EPS_FEAS * max(1.0, abs(cost_eur))


def _pick_least_cycling_delta_e(
    j_curve: _PwlCurve, spec: _TesStageSpec, de_lo: float, de_hi: float
) -> float:
    """Pick delta_e in [de_lo, de_hi], where J_t is affine, that needs no cycling.

    Every point of the interval is optimal for the DP. One-way flow costs D(delta_e)
    >= J_t(delta_e), and D - J_t is convex and piecewise linear with kinks at
    delta_e = 0 and where the hub heat crosses a breakpoint of g_t, so its minimum
    lies on one of those candidates. Returns the midpoint when no candidate ties J_t.
    """
    cands = [de_lo, de_hi, 0.0]
    for h_k in spec.g_curve.xs:
        u = h_k - spec.demand_mw
        cands.append(
            u * spec.eta_ch * spec.dt_h if u >= 0.0 else u / spec.eta_dis * spec.dt_h
        )
    best = 0.5 * (de_lo + de_hi)
    best_excess = math.inf
    for de in cands:
        if de < de_lo or de > de_hi:
            continue
        one_way = _eval_one_way_tes_flow(spec, de)
        if one_way is None:
            continue
        j_cost = _eval_tes_stage(j_curve, de)[0]
        excess = one_way[0] - j_cost
        if excess <= _cycling_tie_tol(j_cost) and excess < best_excess:
            best, best_excess = de, excess
    return best


def _net_out_tes_cycling(
    j_curve: _PwlCurve, spec: _TesStageSpec, delta_e: float
) -> _TesStageState:
    """Recover the stage primal at delta_e, without cycling when that costs no more.

    The hull of J_t can return simultaneous charge and discharge on cost ties.
    The one-way flow with the same delta_e keeps SoC and the heat balance; the
    plant curve g_t moves the netted heat to dump or to lower production.
    """
    cost_eur, st = _eval_tes_stage(j_curve, delta_e)
    if min(st.q_ch_mw, st.q_dis_mw) <= 0.0:
        return st
    one_way = _eval_one_way_tes_flow(spec, delta_e)
    if one_way is None or one_way[0] > cost_eur + _cycling_tie_tol(cost_eur):
        return st
    return one_way[1]


def _one_way_stage_curve(j_curve: _PwlCurve, spec: _TesStageSpec) -> _PwlCurve | None:
    """Restrict J_t to the delta_e set that one-way TES flow reaches at equal cost.

    One-way cost D(delta_e) >= J_t(delta_e), and D - J_t is convex and piecewise
    linear between the knots of J_t, delta_e = 0, the one-way flow limits and the
    knots of g_t mapped to delta_e. The returned curve equals J_t on the interval
    where D - J_t <= 0 within tolerance and carries one-way payloads. Returns
    ``None`` when no delta_e qualifies.
    """
    g_curve = spec.g_curve

    def _de_of_u(u: float) -> float:
        return u * spec.eta_ch * spec.dt_h if u >= 0.0 else u / spec.eta_dis * spec.dt_h

    u_lo = max(-spec.q_dis_max_mw, g_curve.xs[0] - spec.demand_mw)
    u_hi = min(spec.q_ch_max_mw, g_curve.xs[-1] - spec.demand_mw)
    if u_lo > u_hi:
        return None
    de_lo = max(j_curve.xs[0], _de_of_u(u_lo))
    de_hi = min(j_curve.xs[-1], _de_of_u(u_hi))
    raw = [de_lo, de_hi, 0.0, *j_curve.xs]
    raw.extend(_de_of_u(h_k - spec.demand_mw) for h_k in g_curve.xs)
    xs = sorted({x for x in raw if de_lo <= x <= de_hi})

    pts: list[_HullPoint2D] = []
    for x in xs:
        one_way = _eval_one_way_tes_flow(spec, x)
        if one_way is None:
            continue
        j_cost = _eval_tes_stage(j_curve, x)[0]
        if one_way[0] - j_cost <= _cycling_tie_tol(j_cost):
            pts.append(_HullPoint2D(x=x, y=j_cost, payload=one_way[1]))
    if not pts:
        return None
    return _hull_to_pwl(_lower_convex_hull_2d(pts))


def _stage_subdiff_inverse(curve: _PwlCurve, mu: float) -> tuple[float, float]:
    """Return [a_J(mu), b_J(mu)] = {delta_e : mu in dJ(delta_e)}."""
    eps = 1e-10 * max(1.0, abs(mu))
    a = curve.xs[0]
    b = curve.xs[0]
    for s, w in zip(curve.slopes, curve.widths):
        if s < mu - eps:
            a += w
            b += w
        elif s <= mu + eps:
            b += w
        else:
            break
    return a, b


# ---------------------------------------------------------------------------
# Exact O(T log T) Two-Heap Convex PWL Bellman DP (Slope Trick)
# ---------------------------------------------------------------------------
class _CompensatedSum:
    """Neumaier running sum whose error is bounded by the rounding of its result.

    The cursor split adds raw widths of normal size and removes them again
    around widths of size gamma; a plain float sum keeps residue of the larger
    terms, which the division by gamma then amplifies.
    """

    __slots__ = ("_comp", "_total")

    def __init__(self) -> None:
        self._total = 0.0
        self._comp = 0.0

    def reset(self, values: Sequence[float]) -> None:
        self._total = math.fsum(values)
        self._comp = math.fsum([*values, -self._total])

    def add(self, x: float) -> None:
        t = self._total + x
        if abs(self._total) >= abs(x):
            self._comp += (self._total - t) + x
        else:
            self._comp += (x - t) + self._total
        self._total = t

    @property
    def value(self) -> float:
        return self._total + self._comp


@dataclass
class _StepUndoRecord:
    gamma: float
    s_scale_after: float
    w_scale_after: float
    s_scale_before: float
    w_scale_before: float
    l_pre: float
    r_pre: float
    l_unclipped: float
    r_unclipped: float
    l_clipped: float
    r_clipped: float
    left_pop_slope: float
    left_rem_slope: float
    right_rem_slope: float
    right_pop_slope: float
    j_inserted_ids: list[int]
    left_popped: list[
        tuple[int, float, float]
    ]  # (seg_id, raw_s, raw_w) in epoch AFTER renorm
    left_split_new_id: int | None
    right_popped: list[tuple[int, float, float]]
    right_split_new_id: int | None
    renorm_occurred: bool
    renorm_prev_snapshot: list[tuple[int, float, float]] | None
    gamma_zero_snapshot: list[tuple[int, float, float]] | None
    gamma_zero_opt_e: float
    gamma_zero_opt_lam: float


def _solve_slope_trick_dp(
    stage_curves: Sequence[_PwlCurve],
    gammas: Sequence[float],
    *,
    e_min: float,
    e_max: float,
    e_init: float,
    e_term_min: float,
    e_term_max: float,
    pick_delta_e: Callable[[int, float, float], float],
) -> tuple[float, list[float], list[float], int]:
    """Solve exact 1D convex PWL Bellman DP via two-heap Slope Trick with renormalization.

    Returns:
        Tuple of ``(optimal_total_cost_eur, e_trajectory, delta_e_list, renorm_count)``
        where ``len(e_trajectory) == T + 1`` and ``len(delta_e_list) == T``.
    """
    horizon = len(stage_curves)
    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []
    live_s: dict[int, float] = {}
    live_w: dict[int, float] = {}
    next_id = 0

    s_scale = 1.0
    w_scale = 1.0
    l_dom = e_init
    r_dom = e_init
    v0_terms: list[float] = []
    renorm_count = 0

    def _push_seg(actual_s: float, actual_w: float) -> int:
        nonlocal next_id
        seg_id = next_id
        next_id += 1
        rs = actual_s / s_scale
        rw = actual_w / w_scale
        live_s[seg_id] = rs
        live_w[seg_id] = rw
        heapq.heappush(min_heap, (rs, seg_id))
        heapq.heappush(max_heap, (-rs, seg_id))
        return seg_id

    def _pop_min() -> tuple[int, float, float] | None:
        while min_heap:
            rs, sid = heapq.heappop(min_heap)
            if sid in live_w:
                rw = live_w.pop(sid)
                live_s.pop(sid)
                return sid, rs, rw
        return None

    def _pop_max() -> tuple[int, float, float] | None:
        while max_heap:
            neg_rs, sid = heapq.heappop(max_heap)
            if sid in live_w:
                rw = live_w.pop(sid)
                live_s.pop(sid)
                return sid, -neg_rs, rw
        return None

    def _peek_min_slope() -> float:
        while min_heap:
            rs, sid = min_heap[0]
            if sid in live_w:
                return rs * s_scale
            heapq.heappop(min_heap)
        return math.inf

    def _peek_max_slope() -> float:
        while max_heap:
            neg_rs, sid = max_heap[0]
            if sid in live_w:
                return -neg_rs * s_scale
            heapq.heappop(max_heap)
        return -math.inf

    def _renormalize() -> list[tuple[int, float, float]]:
        nonlocal s_scale, w_scale, renorm_count
        prev_snap = [(sid, live_s[sid], live_w[sid]) for sid in live_w]
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        for sid in list(live_w.keys()):
            act_s = live_s[sid] * s_scale
            act_w = live_w[sid] * w_scale
            live_s[sid] = act_s
            live_w[sid] = act_w
            new_min.append((act_s, sid))
            new_max.append((-act_s, sid))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        min_heap.clear()
        min_heap.extend(new_min)
        max_heap.clear()
        max_heap.extend(new_max)
        s_scale = 1.0
        w_scale = 1.0
        renorm_count += 1
        return prev_snap

    def _find_unconstrained_min() -> tuple[float, list[float], float]:
        """Minimize current V on [l_dom, r_dom]; return (e_opt, added_cost_terms, opt_lam)."""
        ordered = sorted(
            ((live_s[sid] * s_scale, live_w[sid] * w_scale) for sid in live_w),
            key=lambda item: item[0],
        )
        e_cur = l_dom
        added_terms: list[float] = []
        prev_s = -math.inf
        for act_s, act_w in ordered:
            if act_s < 0.0:
                e_cur += act_w
                added_terms.append(act_s * act_w)
                prev_s = act_s
            else:
                lam = max(prev_s, min(0.0, act_s))
                return min(r_dom, e_cur), added_terms, lam
        # All segments had negative slope -> minimum is at r_dom
        lam = prev_s if prev_s > -math.inf else 0.0
        return r_dom, added_terms, min(0.0, lam)

    undo_records: list[_StepUndoRecord] = []

    for t in range(horizon):
        gamma = gammas[t]
        j_curve = stage_curves[t]
        s_before = s_scale
        w_before = w_scale
        renorm_occurred = False
        renorm_prev_snap: list[tuple[int, float, float]] | None = None
        gamma_zero_snap: list[tuple[int, float, float]] | None = None
        gz_opt_e = l_dom
        gz_opt_lam = 0.0

        # 1. Standby loss scaling E_pre = gamma * E_t
        if gamma == 0.0:
            gamma_zero_snap = [(sid, live_s[sid], live_w[sid]) for sid in live_w]
            gz_opt_e, added_terms, gz_opt_lam = _find_unconstrained_min()
            v0_terms.extend(added_terms)
            min_heap.clear()
            max_heap.clear()
            live_s.clear()
            live_w.clear()
            s_scale = 1.0
            w_scale = 1.0
            l_dom = 0.0
            r_dom = 0.0
        else:
            s_scale /= gamma
            w_scale *= gamma
            l_dom *= gamma
            r_dom *= gamma
            if (
                w_scale < _RENORM_LOW
                or w_scale > _RENORM_HIGH
                or s_scale < _RENORM_LOW
                or s_scale > _RENORM_HIGH
            ):
                renorm_prev_snap = _renormalize()
                renorm_occurred = True

        l_pre = l_dom
        r_pre = r_dom

        # 2. Infimal convolution with J_t(delta_e)
        l_dom = l_pre + j_curve.xs[0]
        r_dom = r_pre + j_curve.xs[-1]
        v0_terms.append(j_curve.ys[0])
        j_inserted_ids: list[int] = []
        for seg_s, seg_w in zip(j_curve.slopes, j_curve.widths):
            if seg_w > 0.0:
                j_inserted_ids.append(_push_seg(seg_s, seg_w))

        l_unclipped = l_dom
        r_unclipped = r_dom

        if r_dom < e_min - _EPS_FEAS or l_dom > e_max + _EPS_FEAS:
            raise ValueError(
                f"Infeasible TES state trajectory at step {t}: reachable "
                f"[{l_dom:.4f}, {r_dom:.4f}] does not intersect [{e_min:.4f}, {e_max:.4f}]"
            )

        # 3. Left clip to e_min (pop minimum slopes)
        left_popped: list[tuple[int, float, float]] = []
        left_split_new_id: int | None = None
        left_pop_slope = -math.inf
        if l_dom < e_min:
            need = e_min - l_dom
            while need > 1e-15:
                popped = _pop_min()
                if popped is None:
                    break
                sid, rs, rw = popped
                act_s = rs * s_scale
                act_w = rw * w_scale
                left_popped.append((sid, rs, rw))
                left_pop_slope = act_s
                if act_w <= need + 1e-15:
                    v0_terms.append(act_s * act_w)
                    need -= act_w
                else:
                    v0_terms.append(act_s * need)
                    rem_w = act_w - need
                    left_split_new_id = _push_seg(act_s, rem_w)
                    need = 0.0
            l_dom = e_min
        left_rem_slope = _peek_min_slope()

        # 4. Right clip to e_max (pop maximum slopes)
        right_popped: list[tuple[int, float, float]] = []
        right_split_new_id: int | None = None
        right_pop_slope = math.inf
        if r_dom > e_max:
            excess = r_dom - e_max
            while excess > 1e-15:
                popped = _pop_max()
                if popped is None:
                    break
                sid, rs, rw = popped
                act_s = rs * s_scale
                act_w = rw * w_scale
                right_popped.append((sid, rs, rw))
                right_pop_slope = act_s
                if act_w <= excess + 1e-15:
                    excess -= act_w
                else:
                    rem_w = act_w - excess
                    right_split_new_id = _push_seg(act_s, rem_w)
                    excess = 0.0
            r_dom = e_max
        right_rem_slope = _peek_max_slope()

        if l_dom > r_dom:
            # Tiny float rounding when domain collapses to a single point
            mid_e = 0.5 * (l_dom + r_dom)
            l_dom = max(e_min, min(e_max, mid_e))
            r_dom = l_dom

        undo_records.append(
            _StepUndoRecord(
                gamma=gamma,
                s_scale_after=s_scale,
                w_scale_after=w_scale,
                s_scale_before=s_before,
                w_scale_before=w_before,
                l_pre=l_pre,
                r_pre=r_pre,
                l_unclipped=l_unclipped,
                r_unclipped=r_unclipped,
                l_clipped=l_dom,
                r_clipped=r_dom,
                left_pop_slope=left_pop_slope,
                left_rem_slope=left_rem_slope,
                right_rem_slope=right_rem_slope,
                right_pop_slope=right_pop_slope,
                j_inserted_ids=j_inserted_ids,
                left_popped=left_popped,
                left_split_new_id=left_split_new_id,
                right_popped=right_popped,
                right_split_new_id=right_split_new_id,
                renorm_occurred=renorm_occurred,
                renorm_prev_snapshot=renorm_prev_snap,
                gamma_zero_snapshot=gamma_zero_snap,
                gamma_zero_opt_e=gz_opt_e,
                gamma_zero_opt_lam=gz_opt_lam,
            )
        )

    # ------------------------------------------------------------------
    # Terminal minimization on [e_term_min, e_term_max]
    # ------------------------------------------------------------------
    term_lo = max(l_dom, e_term_min)
    term_hi = min(r_dom, e_term_max)
    if term_lo > term_hi + _EPS_FEAS:
        raise ValueError(
            f"Infeasible terminal TES constraint: reachable [{l_dom:.4f}, {r_dom:.4f}] "
            f"does not intersect terminal window [{e_term_min:.4f}, {e_term_max:.4f}]"
        )
    if term_lo > term_hi:
        term_lo = term_hi = 0.5 * (term_lo + term_hi)

    ordered_final = sorted(
        ((live_s[sid] * s_scale, live_w[sid] * w_scale) for sid in live_w),
        key=lambda item: item[0],
    )
    e_cur = l_dom
    # Advance to term_lo
    idx_seg = 0
    left_s_at_lo = -math.inf
    while idx_seg < len(ordered_final) and e_cur < term_lo - 1e-15:
        seg_s, seg_w = ordered_final[idx_seg]
        take = min(seg_w, term_lo - e_cur)
        v0_terms.append(seg_s * take)
        e_cur += take
        left_s_at_lo = seg_s
        if take < seg_w - 1e-15:
            ordered_final[idx_seg] = (seg_s, seg_w - take)
            break
        idx_seg += 1

    # Continue advancing while slope < 0 and e_cur < term_hi
    e_opt_t = e_cur
    lam_left = left_s_at_lo
    lam_right = math.inf
    while idx_seg < len(ordered_final):
        seg_s, seg_w = ordered_final[idx_seg]
        if seg_s < 0.0 and e_opt_t < term_hi - 1e-15:
            take = min(seg_w, term_hi - e_opt_t)
            v0_terms.append(seg_s * take)
            e_opt_t += take
            lam_left = seg_s
            if take < seg_w - 1e-15:
                lam_right = seg_s
                break
            idx_seg += 1
        else:
            lam_right = seg_s
            break
    v_opt_t = math.fsum(v0_terms)

    # Project 0 onto partial V_T(e_opt_t) = [lam_left, lam_right]
    if lam_left > -math.inf and lam_left > 0.0:
        lam_t = lam_left
    elif lam_right < math.inf and lam_right < 0.0:
        lam_t = lam_right
    else:
        lam_t = 0.0

    # ------------------------------------------------------------------
    # Backward cursor-split two-heap primal reconstruction (O(T log T))
    # ------------------------------------------------------------------
    # Maintains all active segments of the current value function partitioned
    # around raw_mu = lam / s_cur into:
    #   below_heap (max-heap of (-raw_s, sid)) with exact width sum below_raw_w
    #   equal_ids  (set of sid) with exact width sum equal_raw_w
    #   above_heap (min-heap of (raw_s, sid))
    b_live_s: dict[int, float] = dict(live_s)
    b_live_w: dict[int, float] = dict(live_w)
    b_region: dict[int, int] = {}  # -1 = below, 0 = equal, +1 = above
    below_heap: list[tuple[float, int]] = []
    above_heap: list[tuple[float, int]] = []
    equal_ids: set[int] = set()
    below_raw_w = _CompensatedSum()
    equal_raw_w = _CompensatedSum()

    cur_s_scale = s_scale
    cur_w_scale = w_scale
    cur_raw_mu = lam_t / cur_s_scale

    def _raw_eps(rm: float) -> float:
        return (1e-11 * max(1.0, abs(rm * cur_s_scale))) / cur_s_scale

    def _rebuild_cursor_split(rm: float) -> None:
        nonlocal cur_raw_mu
        cur_raw_mu = rm
        eps = _raw_eps(rm)
        below_heap.clear()
        above_heap.clear()
        equal_ids.clear()
        b_region.clear()
        bw_list: list[float] = []
        ew_list: list[float] = []
        for sid, rw in b_live_w.items():
            rs = b_live_s[sid]
            if rs < rm - eps:
                b_region[sid] = -1
                below_heap.append((-rs, sid))
                bw_list.append(rw)
            elif rs <= rm + eps:
                b_region[sid] = 0
                equal_ids.add(sid)
                ew_list.append(rw)
            else:
                b_region[sid] = 1
                above_heap.append((rs, sid))
        heapq.heapify(below_heap)
        heapq.heapify(above_heap)
        below_raw_w.reset(bw_list)
        equal_raw_w.reset(ew_list)

    def _insert_back_seg(sid: int, rs: float, rw: float) -> None:
        b_live_s[sid] = rs
        b_live_w[sid] = rw
        eps = _raw_eps(cur_raw_mu)
        if rs < cur_raw_mu - eps:
            b_region[sid] = -1
            heapq.heappush(below_heap, (-rs, sid))
            below_raw_w.add(rw)
        elif rs <= cur_raw_mu + eps:
            b_region[sid] = 0
            equal_ids.add(sid)
            equal_raw_w.add(rw)
        else:
            b_region[sid] = 1
            heapq.heappush(above_heap, (rs, sid))

    def _delete_back_seg(sid: int) -> None:
        if sid not in b_live_w:
            return
        rw = b_live_w.pop(sid)
        b_live_s.pop(sid)
        reg = b_region.pop(sid)
        if reg == -1:
            below_raw_w.add(-rw)
        elif reg == 0:
            equal_ids.discard(sid)
            equal_raw_w.add(-rw)

    def _move_cursor(new_rm: float) -> None:
        nonlocal cur_raw_mu
        cur_raw_mu = new_rm
        eps = _raw_eps(new_rm)
        # Re-classify current equal_ids
        for sid in list(equal_ids):
            if sid not in b_live_w:
                equal_ids.discard(sid)
                continue
            rs = b_live_s[sid]
            rw = b_live_w[sid]
            if rs < new_rm - eps:
                equal_ids.discard(sid)
                equal_raw_w.add(-rw)
                b_region[sid] = -1
                heapq.heappush(below_heap, (-rs, sid))
                below_raw_w.add(rw)
            elif rs > new_rm + eps:
                equal_ids.discard(sid)
                equal_raw_w.add(-rw)
                b_region[sid] = 1
                heapq.heappush(above_heap, (rs, sid))
        # Pull from below_heap if max raw_s >= new_rm - eps
        while below_heap:
            neg_rs, sid = below_heap[0]
            if sid not in b_live_w or b_region.get(sid) != -1:
                heapq.heappop(below_heap)
                continue
            rs = -neg_rs
            if rs >= new_rm - eps:
                heapq.heappop(below_heap)
                rw = b_live_w[sid]
                below_raw_w.add(-rw)
                if rs <= new_rm + eps:
                    b_region[sid] = 0
                    equal_ids.add(sid)
                    equal_raw_w.add(rw)
                else:
                    b_region[sid] = 1
                    heapq.heappush(above_heap, (rs, sid))
            else:
                break
        # Pull from above_heap if min raw_s <= new_rm + eps
        while above_heap:
            rs, sid = above_heap[0]
            if sid not in b_live_w or b_region.get(sid) != 1:
                heapq.heappop(above_heap)
                continue
            if rs <= new_rm + eps:
                heapq.heappop(above_heap)
                rw = b_live_w[sid]
                if rs >= new_rm - eps:
                    b_region[sid] = 0
                    equal_ids.add(sid)
                    equal_raw_w.add(rw)
                else:
                    b_region[sid] = -1
                    heapq.heappush(below_heap, (-rs, sid))
                    below_raw_w.add(rw)
            else:
                break

    def _align_cursor_to_point(target_e: float, l_u: float) -> None:
        """Self-healing guard: adjust cur_raw_mu if float rounding nudged target_e."""
        tol = 1e-9 * max(1.0, abs(target_e), abs(l_u))
        while l_u + below_raw_w.value * cur_w_scale > target_e + tol:
            # Pull highest slope from below_heap
            while below_heap:
                neg_rs, sid = below_heap[0]
                if sid not in b_live_w or b_region.get(sid) != -1:
                    heapq.heappop(below_heap)
                    continue
                _move_cursor(-neg_rs)
                break
            else:
                break
        while (
            l_u + (below_raw_w.value + equal_raw_w.value) * cur_w_scale < target_e - tol
        ):
            # Pull lowest slope from above_heap
            while above_heap:
                rs, sid = above_heap[0]
                if sid not in b_live_w or b_region.get(sid) != 1:
                    heapq.heappop(above_heap)
                    continue
                _move_cursor(rs)
                break
            else:
                break

    _rebuild_cursor_split(cur_raw_mu)

    e_traj = [0.0] * (horizon + 1)
    delta_e_list = [0.0] * horizon
    e_traj[horizon] = e_opt_t
    lam_cur = lam_t

    for t in range(horizon - 1, -1, -1):
        rec = undo_records[t]
        j_curve = stage_curves[t]
        e_next = e_traj[t + 1]
        cur_s_scale = rec.s_scale_after
        cur_w_scale = rec.w_scale_after

        # Compute exact subgradient mu_t in d(U_{t+1})(e_next) before undoing clips
        mu_t = lam_cur
        if e_next <= rec.l_clipped + 1e-11 and rec.left_pop_slope > -math.inf:
            mu_t = max(mu_t, rec.left_pop_slope)
            if rec.left_rem_slope < math.inf:
                mu_t = min(mu_t, rec.left_rem_slope)
        if e_next >= rec.r_clipped - 1e-11 and rec.right_pop_slope < math.inf:
            mu_t = min(mu_t, rec.right_pop_slope)
            if rec.right_rem_slope > -math.inf:
                mu_t = max(mu_t, rec.right_rem_slope)

        # Undo right clip & left clip -> heap now holds U_{t+1} = V_pre (+) J_t
        if rec.right_split_new_id is not None:
            _delete_back_seg(rec.right_split_new_id)
        for sid, rs, rw in rec.right_popped:
            _insert_back_seg(sid, rs, rw)
        if rec.left_split_new_id is not None:
            _delete_back_seg(rec.left_split_new_id)
        for sid, rs, rw in rec.left_popped:
            _insert_back_seg(sid, rs, rw)

        _move_cursor(mu_t / cur_s_scale)
        _align_cursor_to_point(e_next, rec.l_unclipped)
        mu_t = cur_raw_mu * cur_s_scale

        # Undo insertion of J_t's segments -> heap now holds V_pre split at mu_t!
        for sid in rec.j_inserted_ids:
            _delete_back_seg(sid)

        if rec.gamma == 0.0:
            delta_e = max(j_curve.xs[0], min(j_curve.xs[-1], e_next))
            delta_e_list[t] = delta_e
            e_traj[t] = rec.gamma_zero_opt_e
            lam_cur = rec.gamma_zero_opt_lam
            # Restore pre-reset V_t snapshot
            b_live_s.clear()
            b_live_w.clear()
            assert rec.gamma_zero_snapshot is not None
            for sid, rs, rw in rec.gamma_zero_snapshot:
                b_live_s[sid] = rs
                b_live_w[sid] = rw
            cur_s_scale = rec.s_scale_before
            cur_w_scale = rec.w_scale_before
            _rebuild_cursor_split(lam_cur / cur_s_scale)
            continue

        # Clamp below/equal widths to avoid tiny negative float drift from subtractions
        bw_act = max(0.0, below_raw_w.value * cur_w_scale)
        ew_act = max(0.0, equal_raw_w.value * cur_w_scale)
        a_v = max(rec.l_pre, min(rec.r_pre, rec.l_pre + bw_act))
        b_v = max(a_v, min(rec.r_pre, rec.l_pre + bw_act + ew_act))

        a_j, b_j = _stage_subdiff_inverse(j_curve, mu_t)
        # Intersection: delta_e in [a_j, b_j] and e_next - delta_e in [a_v, b_v]
        de_lo = max(a_j, e_next - b_v, j_curve.xs[0], e_next - rec.r_pre)
        de_hi = min(b_j, e_next - a_v, j_curve.xs[-1], e_next - rec.l_pre)
        if de_lo <= de_hi:
            delta_e = pick_delta_e(t, de_lo, de_hi)
        else:
            # Clamp smoothly within strict feasibility bounds
            feas_lo = max(j_curve.xs[0], e_next - rec.r_pre)
            feas_hi = min(j_curve.xs[-1], e_next - rec.l_pre)
            delta_e = max(feas_lo, min(feas_hi, 0.5 * (de_lo + de_hi)))

        e_pre = max(rec.l_pre, min(rec.r_pre, e_next - delta_e))
        # e_pre / gamma amplifies the rounding error of e_pre by 1 / gamma, so keep
        # E_t in the region of V_t that has subgradient mu_t, located from the
        # raw widths with relative precision. The region exists for the exact
        # dual mu_t even when rounding left the intersection above empty.
        l_t = undo_records[t - 1].l_clipped if t > 0 else e_init
        r_t = undo_records[t - 1].r_clipped if t > 0 else e_init
        a_t = max(l_t, min(r_t, l_t + bw_act / rec.gamma))
        b_t = max(a_t, min(r_t, l_t + (bw_act + ew_act) / rec.gamma))
        e_t = max(a_t, min(b_t, e_pre / rec.gamma))
        e_pre = rec.gamma * e_t
        delta_e_list[t] = e_next - e_pre
        e_traj[t] = e_t
        lam_cur = rec.gamma * mu_t

        # If a forward renormalization happened at step t, restore previous epoch scales
        if rec.renorm_occurred:
            assert rec.renorm_prev_snapshot is not None
            b_live_s.clear()
            b_live_w.clear()
            for sid, rs, rw in rec.renorm_prev_snapshot:
                b_live_s[sid] = rs
                b_live_w[sid] = rw
            cur_s_scale = rec.s_scale_before
            cur_w_scale = rec.w_scale_before
            _rebuild_cursor_split(lam_cur / cur_s_scale)
        else:
            # In raw coordinates, lam_cur / s_scale_before == (gamma * mu_t) / (gamma * s_scale_after) == cur_raw_mu!
            cur_s_scale = rec.s_scale_before
            cur_w_scale = rec.w_scale_before

    e_traj[0] = e_init
    # Recompute delta_e[0] cleanly against exact e_init
    delta_e_list[0] = e_traj[1] - gammas[0] * e_init
    return v_opt_t, e_traj, delta_e_list, renorm_count


# ---------------------------------------------------------------------------
# Baseline fixed-heat-following CHP with exact backward feasibility envelope
# ---------------------------------------------------------------------------
def _baseline_step_bounds(
    se: _StepEconomics,
    *,
    allow_direct: bool,
    allow_bypass: bool,
    allow_hp: bool,
) -> tuple[float, float]:
    """Return (h_min_mw, h_max_mw) achievable by the baseline tier at step t."""
    h_min = -math.inf if se.allow_heat_dump else 0.0
    max_chp_per_f = se.r_ext
    if allow_bypass and se.max_byp_frac > 0.0:
        max_chp_per_f = max(
            se.r_ext,
            (1.0 - se.max_byp_frac) * se.r_ext + se.max_byp_frac * se.byp_eff,
        )
    h_max = max_chp_per_f * se.f_max + se.q_aux_max
    if allow_direct:
        h_max += se.alpha_dir * se.f_max
    if allow_hp:
        h_max += min(se.q_hp_max, se.beta_hp * se.f_max)
    return h_min, h_max


def _compute_backward_feasibility_envelope(
    step_econs: Sequence[_StepEconomics],
    heat_demand_mw: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    *,
    e_min: float,
    e_max: float,
    e_term_min: float,
    e_term_max: float,
    q_ch_max_mw: float,
    q_dis_max_mw: float,
    eta_ch: float,
    eta_dis: float,
    allow_direct: bool,
    allow_bypass: bool,
    allow_hp: bool,
) -> tuple[list[float], list[float], list[float], list[float]] | None:
    """Compute exact backward TES feasibility envelope [L_t, U_t] and per-step [de_min, de_max]."""
    horizon = len(step_econs)
    l_env = [0.0] * (horizon + 1)
    u_env = [0.0] * (horizon + 1)
    de_min_arr = [0.0] * horizon
    de_max_arr = [0.0] * horizon

    l_env[horizon] = e_term_min
    u_env[horizon] = e_term_max

    for t in range(horizon - 1, -1, -1):
        se = step_econs[t]
        dt = dt_hours[t]
        dem = heat_demand_mw[t]
        h_min, h_max = _baseline_step_bounds(
            se,
            allow_direct=allow_direct,
            allow_bypass=allow_bypass,
            allow_hp=allow_hp,
        )
        # At fixed net charging u = q_ch - q_dis, ΔE decreases with q_dis.
        # Both endpoint values increase with u, so evaluate only the extreme u.
        u_lo = max(-q_dis_max_mw, h_min - dem)
        u_hi = min(q_ch_max_mw, h_max - dem)
        if u_lo > u_hi + _EPS_FEAS:
            return None
        dis_hi = min(q_dis_max_mw, q_ch_max_mw - u_lo)
        dis_lo = max(0.0, -u_hi)
        de_lo = (eta_ch * (u_lo + dis_hi) - dis_hi / eta_dis) * dt
        de_hi = (eta_ch * (u_hi + dis_lo) - dis_lo / eta_dis) * dt
        de_min_arr[t] = de_lo
        de_max_arr[t] = de_hi

        g = gammas[t]
        if g == 0.0:
            # Need [de_lo, de_hi] intersect [l_env[t+1], u_env[t+1]]
            if de_hi < l_env[t + 1] - _EPS_FEAS or de_lo > u_env[t + 1] + _EPS_FEAS:
                return None
            l_env[t] = e_min
            u_env[t] = e_max
        else:
            lt = max(e_min, (l_env[t + 1] - de_hi) / g)
            ut = min(e_max, (u_env[t + 1] - de_lo) / g)
            if lt > ut + _EPS_FEAS:
                return None
            if lt > ut:
                mid = max(e_min, min(e_max, 0.5 * (lt + ut)))
                lt = ut = mid
            l_env[t] = lt
            u_env[t] = ut

    return l_env, u_env, de_min_arr, de_max_arr


def _dispatch_baseline_step(
    se: _StepEconomics,
    h_target_mw: float,
    *,
    allow_direct: bool,
    allow_bypass: bool,
    allow_hp: bool,
) -> _PlantState:
    """Fixed-heat-following CHP dispatch for target thermal output h_target_mw.

    Strictly feasible inside the optimized hub polytope:
    1. Meets h_target_mw via CHP back-pressure extraction (minimum fuel above F_min).
    2. If h_target_mw > r_ext * F_max: uses auxiliary boiler first (conventional plant),
       falling back to direct condenser / turbine bypass / HP only if enabled by the
       feasibility tier and still needed to cover heat deficit.
    3. If h_target_mw < 0 (heat dump needed): runs at F_min pure condensing and rejects
       excess heat.
    """
    if h_target_mw <= 0.0:
        return _PlantState(
            w_cond=se.f_min,
            w_bp=0.0,
            w_byp=0.0,
            q_dir=0.0,
            q_hp=0.0,
            q_aux=0.0,
            q_dump=-h_target_mw,
        )

    # 1. Heat-following back-pressure extraction
    f_needed = h_target_mw / se.r_ext if se.r_ext > 0.0 else se.f_max
    if f_needed <= se.f_max:
        w_bp = f_needed
        f_tot = max(se.f_min, w_bp)
        w_cond = max(0.0, f_tot - w_bp)
        return _PlantState(
            w_cond=w_cond,
            w_bp=w_bp,
            w_byp=0.0,
            q_dir=0.0,
            q_hp=0.0,
            q_aux=0.0,
            q_dump=0.0,
        )

    # Full fuel in back-pressure mode first
    f_tot = se.f_max
    w_bp = f_tot
    w_byp = 0.0
    rem = h_target_mw - se.r_ext * f_tot

    # 2. Auxiliary peak boiler
    q_aux = min(se.q_aux_max, max(0.0, rem))
    rem = max(0.0, rem - q_aux)

    # 3. Tier fallback: direct condenser -> turbine bypass -> HP (only if still in deficit)
    q_dir = 0.0
    if rem > _EPS_HULL and allow_direct:
        q_dir = min(se.alpha_dir * f_tot, rem)
        rem = max(0.0, rem - q_dir)

    if (
        rem > _EPS_HULL
        and allow_bypass
        and se.max_byp_frac > 0.0
        and se.byp_eff > se.r_ext
    ):
        max_w_byp = se.max_byp_frac * f_tot
        extra_per_f = se.byp_eff - se.r_ext
        w_byp = min(max_w_byp, rem / extra_per_f)
        w_bp = f_tot - w_byp
        rem = max(0.0, rem - extra_per_f * w_byp)

    q_hp = 0.0
    if rem > _EPS_HULL and allow_hp:
        q_hp = min(min(se.q_hp_max, se.beta_hp * f_tot), rem)
        rem = max(0.0, rem - q_hp)

    return _PlantState(
        w_cond=0.0,
        w_bp=w_bp,
        w_byp=w_byp,
        q_dir=q_dir,
        q_hp=q_hp,
        q_aux=q_aux,
        q_dump=0.0,
    )


def _solve_baseline(
    step_econs: Sequence[_StepEconomics],
    heat_demand_mw: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    *,
    e_min: float,
    e_max: float,
    e_init: float,
    e_term_min: float,
    e_term_max: float,
    q_ch_max_mw: float,
    q_dis_max_mw: float,
    eta_ch: float,
    eta_dis: float,
) -> tuple[str, list[float], list[_TesStageState]]:
    """Run fixed-heat-following CHP baseline inside exact backward terminal feasibility envelope."""
    tiers: list[tuple[str, bool, bool, bool]] = [
        ("heat_following_no_condensation", False, False, False),
        ("heat_following_with_direct_condensation", True, True, False),
        ("heat_following_capacity_assisted", True, True, True),
    ]
    chosen_mode = ""
    chosen_flags = (False, False, False)
    env_result: tuple[list[float], list[float], list[float], list[float]] | None = None

    for mode_name, a_dir, a_byp, a_hp in tiers:
        env = _compute_backward_feasibility_envelope(
            step_econs,
            heat_demand_mw,
            dt_hours,
            gammas,
            e_min=e_min,
            e_max=e_max,
            e_term_min=e_term_min,
            e_term_max=e_term_max,
            q_ch_max_mw=q_ch_max_mw,
            q_dis_max_mw=q_dis_max_mw,
            eta_ch=eta_ch,
            eta_dis=eta_dis,
            allow_direct=a_dir,
            allow_bypass=a_byp,
            allow_hp=a_hp,
        )
        if env is not None and env[0][0] - _EPS_FEAS <= e_init <= env[1][0] + _EPS_FEAS:
            chosen_mode = mode_name
            chosen_flags = (a_dir, a_byp, a_hp)
            env_result = env
            break

    if env_result is None:
        raise ValueError(
            "Baseline heat-following schedule is infeasible under given demand and TES bounds"
        )

    l_env, u_env, de_min_arr, de_max_arr = env_result
    a_dir, a_byp, a_hp = chosen_flags
    horizon = len(step_econs)
    e_traj = [0.0] * (horizon + 1)
    e_traj[0] = e_init
    stage_states: list[_TesStageState] = []
    round_trip_eff = eta_ch * eta_dis

    for t in range(horizon):
        dt = dt_hours[t]
        se = step_econs[t]
        demand = heat_demand_mw[t]
        g = gammas[t]
        e_pre = g * e_traj[t]
        # Minimal-intervention TES action: prefer delta_e = 0 (no active TES cycling),
        # clamped into the exact backward terminal feasibility window [l_env[t+1], u_env[t+1]].
        de_lo = max(de_min_arr[t], l_env[t + 1] - e_pre)
        de_hi = min(de_max_arr[t], u_env[t + 1] - e_pre)
        if de_lo > de_hi:
            de_t = 0.5 * (de_lo + de_hi)
        else:
            de_t = max(de_lo, min(de_hi, 0.0))

        e_next = max(e_min, min(e_max, e_pre + de_t))
        de_t = e_next - e_pre
        e_traj[t + 1] = e_next

        if de_t >= 0.0:
            q_ch = min(q_ch_max_mw, de_t / (eta_ch * dt)) if dt > 0.0 else 0.0
            q_dis = 0.0
        else:
            q_ch = 0.0
            q_dis = min(q_dis_max_mw, (-de_t * eta_dis) / dt) if dt > 0.0 else 0.0
            if not se.allow_heat_dump and q_dis > demand and round_trip_eff < 1.0:
                # Add the least circulation that keeps net heat supply nonnegative
                # without changing ΔE: each extra MW charged adds η_ch η_dis MW discharged.
                q_ch = min(q_ch_max_mw, (q_dis - demand) / (1.0 - round_trip_eff))
                q_dis = min(q_dis_max_mw, demand + q_ch)

        h_target = demand + q_ch - q_dis
        plant = _dispatch_baseline_step(
            se,
            h_target if se.allow_heat_dump else max(0.0, h_target),
            allow_direct=a_dir,
            allow_bypass=a_byp,
            allow_hp=a_hp,
        )
        stage_states.append(_TesStageState(q_ch_mw=q_ch, q_dis_mw=q_dis, plant=plant))

    return chosen_mode, e_traj, stage_states


# ---------------------------------------------------------------------------
# Unified Dispatch & Economics Accounting (exact < 1e-9 EUR parity)
# ---------------------------------------------------------------------------
def _compile_dispatch_and_economics(
    stage_states: Sequence[_TesStageState],
    e_traj: Sequence[float],
    step_thermos: Sequence[_StepThermo],
    step_econs: Sequence[_StepEconomics],
    *,
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    heat_demand_mw: Sequence[float],
    elec_price_eur_per_mwh: Sequence[float],
    elec_export_fee: float,
    hp_elec_grid_adder: float,
    fuel_cost_eur_per_tonne: Sequence[float],
    gate_fee_eur_per_tonne: Sequence[float],
    chp_var_om_eur_per_mwh_fuel: float,
    direct_cond_om_eur_per_mwh: float,
    hp_var_om_eur_per_mwh: float,
    aux_boiler_efficiency: float,
    aux_fuel_cost_eur_per_mwh: Sequence[float],
    aux_co2_t_per_mwh_fuel: float,
    aux_var_om_eur_per_mwh: float,
    heat_dump_cost_eur_per_mwh: float,
    ets_price_eur_per_tonne: Sequence[float],
    fuel_co2_t_per_mwh_lhv: float,
    fossil_fraction: float,
    tes_charge_cost_eur_per_mwh: float,
    tes_discharge_cost_eur_per_mwh: float,
    eta_ch: float,
    eta_dis: float,
    bunker_initial_tonnes: float,
    bunker_min_tonnes: float,
    bunker_capacity_tonnes: float,
    waste_delivery_tph: Sequence[float],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Compute exact per-step dispatch series, economics totals, and bunker trajectory."""
    horizon = len(stage_states)

    fuel_input_mw: list[float] = []
    fuel_mass_tph: list[float] = []
    chp_ext_heat_mw: list[float] = []
    chp_bypass_heat_mw: list[float] = []
    chp_elec_mw: list[float] = []
    direct_cond_heat_mw: list[float] = []
    direct_latent_heat_mw: list[float] = []
    hp_heat_mw: list[float] = []
    hp_elec_mw: list[float] = []
    hp_latent_heat_mw: list[float] = []
    aux_heat_mw: list[float] = []
    heat_dump_mw: list[float] = []
    tes_charge_mw: list[float] = []
    tes_discharge_mw: list[float] = []
    tes_simultaneous_cycle: list[bool] = []
    tes_simultaneous_cycle_mwh: list[float] = []
    tes_simultaneous_cycle_loss_mwh: list[float] = []
    step_net_cost_eur: list[float] = []

    fuel_purchase_list: list[float] = []
    gate_fee_rev_list: list[float] = []
    chp_om_list: list[float] = []
    chp_ets_list: list[float] = []
    elec_exp_rev_list: list[float] = []
    dir_om_list: list[float] = []
    hp_elec_cost_list: list[float] = []
    hp_om_list: list[float] = []
    aux_fuel_cost_list: list[float] = []
    aux_ets_list: list[float] = []
    aux_om_list: list[float] = []
    dump_cost_list: list[float] = []
    tes_cycle_cost_list: list[float] = []

    chp_fossil_co2_list: list[float] = []
    chp_biogenic_co2_list: list[float] = []
    aux_fossil_co2_list: list[float] = []

    fuel_mwh_list: list[float] = []
    useful_heat_mwh_list: list[float] = []
    net_elec_mwh_list: list[float] = []
    dir_heat_mwh_list: list[float] = []
    dir_lat_mwh_list: list[float] = []
    hp_heat_mwh_list: list[float] = []
    hp_elec_mwh_list: list[float] = []
    hp_lat_mwh_list: list[float] = []
    byp_heat_mwh_list: list[float] = []
    byp_neg_price_mwh_list: list[float] = []
    aux_heat_mwh_list: list[float] = []
    tes_ch_mwh_list: list[float] = []
    tes_dis_mwh_list: list[float] = []
    tes_loss_mwh_list: list[float] = []

    bunker_traj = [0.0] * (horizon + 1)
    bunker_traj[0] = bunker_initial_tonnes

    max_heat_balance_err = 0.0
    max_tes_balance_err = 0.0
    tes_simultaneous_cycle_steps = 0
    round_trip_eff = eta_ch * eta_dis

    for t in range(horizon):
        st = stage_states[t]
        pl = st.plant
        th = step_thermos[t]
        se = step_econs[t]
        dt = dt_hours[t]

        f_mw = math.fsum([pl.w_cond, pl.w_bp, pl.w_byp])
        f_mwh = f_mw * dt
        mass_t = f_mwh / th.lhv_ar_mwh_per_tonne
        mass_tph = f_mw / th.lhv_ar_mwh_per_tonne

        q_ext = se.r_ext * pl.w_bp
        q_byp = se.byp_eff * pl.w_byp
        p_chp = math.fsum([se.eta_e_cond * pl.w_cond, se.p_bp_per_f * pl.w_bp])
        q_dir = pl.q_dir
        q_dir_lat = q_dir * th.direct_latent_share
        q_hp = pl.q_hp
        p_hp = q_hp / th.hp_cop if th.hp_cop > 0.0 else 0.0
        q_evap_hp = q_hp * ((th.hp_cop - 1.0) / th.hp_cop) if th.hp_cop > 1.0 else 0.0
        q_hp_lat = q_evap_hp * th.hp_evap_latent_share
        q_aux = pl.q_aux
        q_dump = pl.q_dump
        q_ch = st.q_ch_mw
        q_dis = st.q_dis_mw

        # Energy balance checks
        supply_mw = math.fsum([q_ext, q_byp, q_dir, q_hp, q_aux, -q_dump])
        demand_plus_tes = math.fsum([heat_demand_mw[t], q_ch, -q_dis])
        max_heat_balance_err = max(
            max_heat_balance_err, abs(supply_mw - demand_plus_tes)
        )

        e_next_calc = math.fsum(
            [gammas[t] * e_traj[t], eta_ch * q_ch * dt, -(q_dis * dt) / eta_dis]
        )
        max_tes_balance_err = max(max_tes_balance_err, abs(e_traj[t + 1] - e_next_calc))
        tes_loss_mwh_list.append((1.0 - gammas[t]) * e_traj[t])

        # Bunker mass balance
        bunker_traj[t + 1] = bunker_traj[t] + (waste_delivery_tph[t] - mass_tph) * dt

        # Per-step economics
        fuel_purch = mass_t * fuel_cost_eur_per_tonne[t]
        gate_rev = mass_t * gate_fee_eur_per_tonne[t]
        chp_om = f_mwh * chp_var_om_eur_per_mwh_fuel
        chp_fos_co2 = f_mwh * fuel_co2_t_per_mwh_lhv * fossil_fraction
        chp_bio_co2 = f_mwh * fuel_co2_t_per_mwh_lhv * (1.0 - fossil_fraction)
        chp_ets = chp_fos_co2 * ets_price_eur_per_tonne[t]
        elec_rev = p_chp * dt * (elec_price_eur_per_mwh[t] - elec_export_fee)
        dir_om = q_dir * dt * direct_cond_om_eur_per_mwh
        hp_elec_cost = p_hp * dt * (elec_price_eur_per_mwh[t] + hp_elec_grid_adder)
        hp_om = q_hp * dt * hp_var_om_eur_per_mwh
        aux_h_mwh = q_aux * dt
        aux_f_mwh = aux_h_mwh / aux_boiler_efficiency
        aux_f_cost = aux_f_mwh * aux_fuel_cost_eur_per_mwh[t]
        aux_fos_co2 = aux_f_mwh * aux_co2_t_per_mwh_fuel
        aux_ets = aux_fos_co2 * ets_price_eur_per_tonne[t]
        aux_om = aux_h_mwh * aux_var_om_eur_per_mwh
        dump_cost = q_dump * dt * heat_dump_cost_eur_per_mwh
        tes_cyc = math.fsum(
            [
                q_ch * dt * tes_charge_cost_eur_per_mwh,
                q_dis * dt * tes_discharge_cost_eur_per_mwh,
            ]
        )

        step_cost = math.fsum(
            [
                fuel_purch,
                -gate_rev,
                chp_om,
                chp_ets,
                -elec_rev,
                dir_om,
                hp_elec_cost,
                hp_om,
                aux_f_cost,
                aux_ets,
                aux_om,
                dump_cost,
                tes_cyc,
            ]
        )

        fuel_input_mw.append(f_mw)
        fuel_mass_tph.append(mass_tph)
        chp_ext_heat_mw.append(q_ext)
        chp_bypass_heat_mw.append(q_byp)
        chp_elec_mw.append(p_chp)
        direct_cond_heat_mw.append(q_dir)
        direct_latent_heat_mw.append(q_dir_lat)
        hp_heat_mw.append(q_hp)
        hp_elec_mw.append(p_hp)
        hp_latent_heat_mw.append(q_hp_lat)
        aux_heat_mw.append(q_aux)
        heat_dump_mw.append(q_dump)
        tes_charge_mw.append(q_ch)
        tes_discharge_mw.append(q_dis)
        cycling = min(q_ch, q_dis) * dt > _EPS_FEAS
        cycled_mwh = 0.0
        if cycling:
            tes_simultaneous_cycle_steps += 1
            # Match charging with discharge that offsets its SoC change.
            cycled_mw = (
                q_ch if q_dis >= q_ch * round_trip_eff else q_dis / round_trip_eff
            )
            cycled_mwh = cycled_mw * dt
        tes_simultaneous_cycle.append(cycling)
        tes_simultaneous_cycle_mwh.append(cycled_mwh)
        tes_simultaneous_cycle_loss_mwh.append(cycled_mwh * (1.0 - round_trip_eff))
        step_net_cost_eur.append(step_cost)

        fuel_purchase_list.append(fuel_purch)
        gate_fee_rev_list.append(gate_rev)
        chp_om_list.append(chp_om)
        chp_ets_list.append(chp_ets)
        elec_exp_rev_list.append(elec_rev)
        dir_om_list.append(dir_om)
        hp_elec_cost_list.append(hp_elec_cost)
        hp_om_list.append(hp_om)
        aux_fuel_cost_list.append(aux_f_cost)
        aux_ets_list.append(aux_ets)
        aux_om_list.append(aux_om)
        dump_cost_list.append(dump_cost)
        tes_cycle_cost_list.append(tes_cyc)

        chp_fossil_co2_list.append(chp_fos_co2)
        chp_biogenic_co2_list.append(chp_bio_co2)
        aux_fossil_co2_list.append(aux_fos_co2)

        fuel_mwh_list.append(f_mwh)
        useful_heat_mwh_list.append(
            math.fsum([q_ext, q_byp, q_dir, q_hp, -q_dump]) * dt
        )
        net_elec_mwh_list.append((p_chp - p_hp) * dt)
        dir_heat_mwh_list.append(q_dir * dt)
        dir_lat_mwh_list.append(q_dir_lat * dt)
        hp_heat_mwh_list.append(q_hp * dt)
        hp_elec_mwh_list.append(p_hp * dt)
        hp_lat_mwh_list.append(q_hp_lat * dt)
        byp_heat_mwh_list.append(q_byp * dt)
        if elec_price_eur_per_mwh[t] < 0.0:
            byp_neg_price_mwh_list.append(q_byp * dt)
        aux_heat_mwh_list.append(aux_h_mwh)
        tes_ch_mwh_list.append(q_ch * dt)
        tes_dis_mwh_list.append(q_dis * dt)

    tot_fuel_purch = math.fsum(fuel_purchase_list)
    tot_gate_rev = math.fsum(gate_fee_rev_list)
    tot_chp_om = math.fsum(chp_om_list)
    tot_chp_ets = math.fsum(chp_ets_list)
    tot_elec_rev = math.fsum(elec_exp_rev_list)
    tot_dir_om = math.fsum(dir_om_list)
    tot_hp_elec_cost = math.fsum(hp_elec_cost_list)
    tot_hp_om = math.fsum(hp_om_list)
    tot_aux_fuel = math.fsum(aux_fuel_cost_list)
    tot_aux_ets = math.fsum(aux_ets_list)
    tot_aux_om = math.fsum(aux_om_list)
    tot_dump_cost = math.fsum(dump_cost_list)
    tot_tes_cycle = math.fsum(tes_cycle_cost_list)

    net_op_cost = math.fsum(
        [
            tot_fuel_purch,
            -tot_gate_rev,
            tot_chp_om,
            tot_chp_ets,
            -tot_elec_rev,
            tot_dir_om,
            tot_hp_elec_cost,
            tot_hp_om,
            tot_aux_fuel,
            tot_aux_ets,
            tot_aux_om,
            tot_dump_cost,
            tot_tes_cycle,
        ]
    )

    tot_fuel_mwh = math.fsum(fuel_mwh_list)
    tot_useful_heat = math.fsum(useful_heat_mwh_list)
    tot_net_elec = math.fsum(net_elec_mwh_list)
    util_lhv_pct = (
        100.0 * (tot_useful_heat + tot_net_elec) / tot_fuel_mwh
        if tot_fuel_mwh > 0.0
        else 0.0
    )

    dispatch = {
        "fuel_input_mw": fuel_input_mw,
        "fuel_mass_tph": fuel_mass_tph,
        "chp_extraction_heat_mw": chp_ext_heat_mw,
        "chp_bypass_heat_mw": chp_bypass_heat_mw,
        "chp_electric_mw": chp_elec_mw,
        "direct_condensation_heat_mw": direct_cond_heat_mw,
        "direct_latent_heat_mw": direct_latent_heat_mw,
        "hp_heat_mw": hp_heat_mw,
        "hp_electric_mw": hp_elec_mw,
        "hp_latent_heat_mw": hp_latent_heat_mw,
        "aux_boiler_heat_mw": aux_heat_mw,
        "heat_dump_mw": heat_dump_mw,
        "tes_charge_mw": tes_charge_mw,
        "tes_discharge_mw": tes_discharge_mw,
        "tes_simultaneous_cycle": tes_simultaneous_cycle,
        "tes_simultaneous_cycle_mwh": tes_simultaneous_cycle_mwh,
        "tes_simultaneous_cycle_loss_mwh": tes_simultaneous_cycle_loss_mwh,
        "tes_soc_mwh": list(e_traj),
        "step_net_cost_eur": step_net_cost_eur,
        "max_heat_balance_error_mw": max_heat_balance_err,
        "max_tes_balance_error_mwh": max_tes_balance_err,
    }

    economics = {
        "fuel_purchase_cost_eur": tot_fuel_purch,
        "gate_fee_revenue_eur": tot_gate_rev,
        "chp_var_om_cost_eur": tot_chp_om,
        "chp_ets_cost_eur": tot_chp_ets,
        "electricity_export_revenue_eur": tot_elec_rev,
        "direct_condensation_om_cost_eur": tot_dir_om,
        "hp_electricity_cost_eur": tot_hp_elec_cost,
        "hp_var_om_cost_eur": tot_hp_om,
        "aux_fuel_cost_eur": tot_aux_fuel,
        "aux_ets_cost_eur": tot_aux_ets,
        "aux_var_om_cost_eur": tot_aux_om,
        "heat_dump_cost_eur": tot_dump_cost,
        "tes_cycle_cost_eur": tot_tes_cycle,
        "net_operating_cost_eur": net_op_cost,
        "net_margin_eur": -net_op_cost,
        "elec_and_gate_fee_net_margin_eur": math.fsum(
            [tot_elec_rev, tot_gate_rev, -tot_fuel_purch, -tot_hp_elec_cost]
        ),
        "total_fuel_input_mwh": tot_fuel_mwh,
        "total_chp_fossil_co2_tonnes": math.fsum(chp_fossil_co2_list),
        "total_chp_biogenic_co2_tonnes": math.fsum(chp_biogenic_co2_list),
        "total_aux_fossil_co2_tonnes": math.fsum(aux_fossil_co2_list),
        "total_fossil_ets_co2_tonnes": math.fsum(
            [math.fsum(chp_fossil_co2_list), math.fsum(aux_fossil_co2_list)]
        ),
        "recovered_direct_condensation_heat_mwh": math.fsum(dir_heat_mwh_list),
        "recovered_direct_latent_heat_mwh": math.fsum(dir_lat_mwh_list),
        "recovered_hp_heat_mwh": math.fsum(hp_heat_mwh_list),
        "recovered_hp_electric_mwh": math.fsum(hp_elec_mwh_list),
        "recovered_hp_latent_heat_mwh": math.fsum(hp_lat_mwh_list),
        "turbine_bypass_heat_mwh": math.fsum(byp_heat_mwh_list),
        "turbine_bypass_during_negative_price_mwh": math.fsum(byp_neg_price_mwh_list),
        "aux_boiler_heat_mwh": math.fsum(aux_heat_mwh_list),
        "tes_charged_mwh": math.fsum(tes_ch_mwh_list),
        "tes_discharged_mwh": math.fsum(tes_dis_mwh_list),
        "tes_simultaneous_cycle_steps": tes_simultaneous_cycle_steps,
        "tes_simultaneous_cycle_mwh": math.fsum(tes_simultaneous_cycle_mwh),
        "tes_simultaneous_cycle_loss_mwh": math.fsum(tes_simultaneous_cycle_loss_mwh),
        "tes_standby_loss_mwh": math.fsum(tes_loss_mwh_list),
        "primary_fuel_utilization_lhv_pct": util_lhv_pct,
    }

    b_min_obs = min(bunker_traj)
    b_max_obs = max(bunker_traj)
    bunker = {
        "inventory_tonnes": bunker_traj,
        "min_observed_tonnes": b_min_obs,
        "max_observed_tonnes": b_max_obs,
        "terminal_tonnes": bunker_traj[-1],
        "total_fuel_consumed_tonnes": math.fsum(
            fuel_mass_tph[t] * dt_hours[t] for t in range(horizon)
        ),
        "total_waste_delivered_tonnes": math.fsum(
            waste_delivery_tph[t] * dt_hours[t] for t in range(horizon)
        ),
        "within_bounds": (
            b_min_obs >= bunker_min_tonnes - _EPS_FEAS
            and b_max_obs <= bunker_capacity_tonnes + _EPS_FEAS
        ),
    }
    return dispatch, economics, bunker


# ---------------------------------------------------------------------------
# Public Main Hub Entrypoint
# ---------------------------------------------------------------------------
def calculate_wte_biomass_chp_hub(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run thermodynamic, CHP polygon, exact Slope Trick DP, and baseline-delta hub analysis.

    The convex TES model permits simultaneous charge and discharge, even when
    ``allow_heat_dump`` disables explicit heat rejection. The optimizer keeps it
    only when every schedule without it costs more. Both schedules report
    ``tes_simultaneous_cycle`` flags, the input energy cycled at unchanged SoC,
    and the round-trip heat loss from that energy, excluding standby loss.
    The energy limit disables all TES flows at zero capacity. Standby retention
    at or below 1e-12 is treated as complete loss.

    Args:
        params: Input configuration mapping (never mutated). Required key:
            ``heat_demand_mw`` (non-empty sequence of non-negative MW_th values).
            Optional scalar or length-T series keys configure fuel LHV/moisture,
            flue-gas condensation & heat pump, extraction-condensing CHP polygon,
            electricity & EU ETS prices, auxiliary boiler, TES tank, and waste bunker.

    Returns:
        Dictionary containing ``thermodynamics``, ``chp_polygon``, ``dispatch``,
        ``baseline_dispatch``, ``economics``, ``baseline_economics``, ``kpis``,
        ``emissions``, ``bunker``, and ``solver_diagnostics``.
    """
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")
    if "heat_demand_mw" not in params:
        raise ValueError("params must include 'heat_demand_mw'")

    heat_demand_mw = _require_series(
        params["heat_demand_mw"], "heat_demand_mw", min_value=0.0
    )
    horizon = len(heat_demand_mw)

    dt_hours = _broadcast_param(
        params,
        "dt_hours",
        1.0,
        horizon,
        min_value=0.0,
        strict_min=True,
    )
    elec_price = _broadcast_param(params, "elec_price_eur_per_mwh", 65.0, horizon)
    ets_price = _broadcast_param(
        params,
        "ets_price_eur_per_tonne",
        _DEFAULT_ETS_PRICE_EUR_PER_TONNE,
        horizon,
        min_value=0.0,
    )

    # Fuel & flue-gas series/scalars
    lhv_dry = _broadcast_param(
        params,
        "lhv_dry_mj_per_kg",
        _DEFAULT_LHV_DRY_MJ_PER_KG,
        horizon,
        min_value=0.0,
        strict_min=True,
    )
    moisture = _broadcast_param(
        params,
        "moisture_fraction",
        _DEFAULT_MOISTURE_FRACTION,
        horizon,
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )
    hydrogen_dry = _require_finite_float(
        params.get("hydrogen_dry_fraction", _DEFAULT_HYDROGEN_DRY_FRACTION),
        "hydrogen_dry_fraction",
        min_value=0.0,
        max_value=0.25,
    )
    ash_dry = _require_finite_float(
        params.get("ash_dry_fraction", _DEFAULT_ASH_DRY_FRACTION),
        "ash_dry_fraction",
        min_value=0.0,
        max_value=0.6,
    )
    stoich_air = _require_finite_float(
        params.get("stoich_dry_air_ratio", _DEFAULT_STOICH_DRY_AIR_RATIO),
        "stoich_dry_air_ratio",
        min_value=1.0,
        max_value=20.0,
    )
    excess_air = _require_finite_float(
        params.get("excess_air_ratio", _DEFAULT_EXCESS_AIR_RATIO),
        "excess_air_ratio",
        min_value=1.0,
        max_value=5.0,
    )
    p_fg = _require_finite_float(
        params.get("flue_gas_pressure_kpa", _DEFAULT_FLUE_GAS_PRESSURE_KPA),
        "flue_gas_pressure_kpa",
        min_value=50.0,
        max_value=250.0,
    )
    t_fg_in = _broadcast_param(
        params,
        "flue_gas_inlet_temp_c",
        _DEFAULT_FLUE_GAS_INLET_TEMP_C,
        horizon,
        min_value=40.0,
        max_value=350.0,
    )
    t_ret = _broadcast_param(
        params,
        "dh_return_temp_c",
        _DEFAULT_DH_RETURN_TEMP_C,
        horizon,
        min_value=15.0,
        max_value=120.0,
    )
    t_sup = _broadcast_param(
        params,
        "dh_supply_temp_c",
        _DEFAULT_DH_SUPPLY_TEMP_C,
        horizon,
        min_value=15.0,
        max_value=150.0,
    )
    for idx in range(horizon):
        if t_sup[idx] < t_ret[idx]:
            raise ValueError(
                f"dh_supply_temp_c[{idx}]={t_sup[idx]} must be >= dh_return_temp_c[{idx}]={t_ret[idx]}"
            )
    t_amb = _broadcast_param(
        params,
        "ambient_temp_c",
        _DEFAULT_AMBIENT_TEMP_C,
        horizon,
        min_value=-40.0,
        max_value=50.0,
    )

    dir_pinch = _require_finite_float(
        params.get("direct_cond_pinch_k", _DEFAULT_DIRECT_COND_PINCH_K),
        "direct_cond_pinch_k",
        min_value=0.0,
        max_value=30.0,
    )
    dir_min_out = _require_finite_float(
        params.get("direct_cond_min_outlet_c", _DEFAULT_DIRECT_COND_MIN_OUTLET_C),
        "direct_cond_min_outlet_c",
        min_value=10.0,
        max_value=120.0,
    )
    dir_eff = _require_finite_float(
        params.get("direct_cond_hx_eff", _DEFAULT_DIRECT_COND_HX_EFF),
        "direct_cond_hx_eff",
        min_value=0.0,
        max_value=1.0,
    )
    hp_fg_out = _require_finite_float(
        params.get("hp_flue_gas_outlet_c", _DEFAULT_HP_FLUE_GAS_OUTLET_C),
        "hp_flue_gas_outlet_c",
        min_value=5.0,
        max_value=100.0,
    )
    hp_hx_eff = _require_finite_float(
        params.get("hp_hx_eff", _DEFAULT_HP_HX_EFF),
        "hp_hx_eff",
        min_value=0.0,
        max_value=1.0,
    )
    hp_evap_app = _require_finite_float(
        params.get("hp_evap_approach_k", _DEFAULT_HP_EVAP_APPROACH_K),
        "hp_evap_approach_k",
        min_value=0.0,
        max_value=25.0,
    )
    hp_cond_app = _require_finite_float(
        params.get("hp_cond_approach_k", _DEFAULT_HP_COND_APPROACH_K),
        "hp_cond_approach_k",
        min_value=0.0,
        max_value=25.0,
    )
    hp_carnot = _require_finite_float(
        params.get("hp_carnot_eff", _DEFAULT_HP_CARNOT_EFF),
        "hp_carnot_eff",
        min_value=0.1,
        max_value=0.85,
    )
    hp_cop_min = _require_finite_float(
        params.get("hp_cop_min", _DEFAULT_HP_COP_MIN),
        "hp_cop_min",
        min_value=1.05,
        max_value=10.0,
    )
    hp_cop_max = _require_finite_float(
        params.get("hp_cop_max", _DEFAULT_HP_COP_MAX),
        "hp_cop_max",
        min_value=hp_cop_min,
        max_value=15.0,
    )
    hp_min_lift = _require_finite_float(
        params.get("hp_min_lift_k", _DEFAULT_HP_MIN_LIFT_K),
        "hp_min_lift_k",
        min_value=1.0,
        max_value=60.0,
    )

    # CHP polygon validation & parameters
    chp_polygon = calculate_chp_operating_polygon(params)
    eta_e_cond: float = chp_polygon["condensing_electric_efficiency"]
    r_ext: float = chp_polygon["back_pressure_heat_yield"]
    p_bp_per_f: float = chp_polygon["back_pressure_electric_yield"]
    byp_eff: float = chp_polygon["turbine_bypass_efficiency"]
    max_byp_frac: float = chp_polygon["max_bypass_fraction"]
    f_min_nom: float = chp_polygon["fuel_min_mw"]
    f_max_nom: float = chp_polygon["fuel_max_mw"]
    fuel_co2 = _require_finite_float(
        params.get("fuel_co2_t_per_mwh_lhv", _DEFAULT_FUEL_CO2_T_PER_MWH_LHV),
        "fuel_co2_t_per_mwh_lhv",
        min_value=0.0,
    )
    fossil_frac = _require_finite_float(
        params.get("fossil_fraction", _DEFAULT_FOSSIL_FRACTION),
        "fossil_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    fossil_co2_per_mwh_fuel = fuel_co2 * fossil_frac

    # Optional grate mass throughput limit (tonnes/h -> firing diagram cap on wet waste)
    fuel_max_tph_raw = params.get("fuel_max_tph", None)
    fuel_max_tph: float | None = (
        _require_finite_float(
            fuel_max_tph_raw, "fuel_max_tph", min_value=0.0, strict_min=True
        )
        if fuel_max_tph_raw is not None
        else None
    )

    # Costs & equipment capacities
    fuel_cost = _broadcast_param(
        params,
        "fuel_cost_eur_per_tonne",
        _DEFAULT_FUEL_COST_EUR_PER_TONNE,
        horizon,
        min_value=0.0,
    )
    gate_fee = _broadcast_param(
        params,
        "gate_fee_eur_per_tonne",
        _DEFAULT_GATE_FEE_EUR_PER_TONNE,
        horizon,
        min_value=0.0,
    )
    chp_var_om = _require_finite_float(
        params.get("chp_var_om_eur_per_mwh_fuel", _DEFAULT_CHP_VAR_OM_EUR_PER_MWH_FUEL),
        "chp_var_om_eur_per_mwh_fuel",
        min_value=0.0,
    )
    dir_om = _require_finite_float(
        params.get("direct_cond_om_eur_per_mwh", _DEFAULT_DIRECT_COND_OM_EUR_PER_MWH),
        "direct_cond_om_eur_per_mwh",
        min_value=0.0,
    )
    hp_max_mw = _require_finite_float(
        params.get("hp_max_thermal_mw", _DEFAULT_HP_MAX_THERMAL_MW),
        "hp_max_thermal_mw",
        min_value=0.0,
    )
    hp_var_om = _require_finite_float(
        params.get("hp_var_om_eur_per_mwh", _DEFAULT_HP_VAR_OM_EUR_PER_MWH),
        "hp_var_om_eur_per_mwh",
        min_value=0.0,
    )
    aux_max_mw = _require_finite_float(
        params.get("aux_boiler_max_mw", _DEFAULT_AUX_BOILER_MAX_MW),
        "aux_boiler_max_mw",
        min_value=0.0,
    )
    aux_eff = _require_finite_float(
        params.get("aux_boiler_efficiency", _DEFAULT_AUX_BOILER_EFFICIENCY),
        "aux_boiler_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    aux_fuel_cost = _broadcast_param(
        params,
        "aux_fuel_cost_eur_per_mwh",
        _DEFAULT_AUX_FUEL_COST_EUR_PER_MWH,
        horizon,
        min_value=0.0,
    )
    aux_co2 = _require_finite_float(
        params.get("aux_co2_t_per_mwh_fuel", _DEFAULT_AUX_CO2_T_PER_MWH_FUEL),
        "aux_co2_t_per_mwh_fuel",
        min_value=0.0,
    )
    aux_var_om = _require_finite_float(
        params.get("aux_var_om_eur_per_mwh", _DEFAULT_AUX_VAR_OM_EUR_PER_MWH),
        "aux_var_om_eur_per_mwh",
        min_value=0.0,
    )
    dump_cost = _require_finite_float(
        params.get("heat_dump_cost_eur_per_mwh", _DEFAULT_HEAT_DUMP_COST_EUR_PER_MWH),
        "heat_dump_cost_eur_per_mwh",
        min_value=0.0,
    )
    allow_dump = _require_bool(params.get("allow_heat_dump", True), "allow_heat_dump")
    elec_exp_fee = _require_finite_float(
        params.get("elec_export_fee_eur_per_mwh", _DEFAULT_ELEC_EXPORT_FEE_EUR_PER_MWH),
        "elec_export_fee_eur_per_mwh",
        min_value=0.0,
    )
    hp_grid_adder = _require_finite_float(
        params.get(
            "hp_elec_grid_adder_eur_per_mwh", _DEFAULT_HP_ELEC_GRID_ADDER_EUR_PER_MWH
        ),
        "hp_elec_grid_adder_eur_per_mwh",
        min_value=0.0,
    )

    # TES parameters
    tes_cap = _require_finite_float(
        params.get("tes_capacity_mwh", _DEFAULT_TES_CAPACITY_MWH),
        "tes_capacity_mwh",
        min_value=0.0,
    )
    tes_min = _require_finite_float(
        params.get("tes_min_soc_mwh", _DEFAULT_TES_MIN_SOC_MWH),
        "tes_min_soc_mwh",
        min_value=0.0,
        max_value=tes_cap,
    )
    default_init = min(tes_cap, max(tes_min, _DEFAULT_TES_INITIAL_SOC_MWH))
    tes_init = _require_finite_float(
        params.get("tes_initial_soc_mwh", default_init),
        "tes_initial_soc_mwh",
        min_value=tes_min,
        max_value=tes_cap,
    )
    if "tes_terminal_soc_mwh" in params and params["tes_terminal_soc_mwh"] is not None:
        term_exact = _require_finite_float(
            params["tes_terminal_soc_mwh"],
            "tes_terminal_soc_mwh",
            min_value=tes_min,
            max_value=tes_cap,
        )
        tes_term_min = term_exact
        tes_term_max = term_exact
    else:
        tes_term_min = _require_finite_float(
            params.get("tes_terminal_min_soc_mwh", tes_init),
            "tes_terminal_min_soc_mwh",
            min_value=tes_min,
            max_value=tes_cap,
        )
        tes_term_max = _require_finite_float(
            params.get("tes_terminal_max_soc_mwh", tes_cap),
            "tes_terminal_max_soc_mwh",
            min_value=tes_term_min,
            max_value=tes_cap,
        )
    tes_ch_max = _require_finite_float(
        params.get("tes_max_charge_mw", _DEFAULT_TES_MAX_CHARGE_MW),
        "tes_max_charge_mw",
        min_value=0.0,
    )
    tes_dis_max = _require_finite_float(
        params.get("tes_max_discharge_mw", _DEFAULT_TES_MAX_DISCHARGE_MW),
        "tes_max_discharge_mw",
        min_value=0.0,
    )
    if tes_cap == 0.0:
        tes_ch_max = tes_dis_max = 0.0
    eta_ch = _require_finite_float(
        params.get("tes_charge_efficiency", _DEFAULT_TES_CHARGE_EFFICIENCY),
        "tes_charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_dis = _require_finite_float(
        params.get("tes_discharge_efficiency", _DEFAULT_TES_DISCHARGE_EFFICIENCY),
        "tes_discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    loss_per_h = _broadcast_param(
        params,
        "tes_standby_loss_per_hour",
        _DEFAULT_TES_STANDBY_LOSS_PER_HOUR,
        horizon,
        min_value=0.0,
        max_value=1.0,
    )
    gammas = [(1.0 - loss) ** dt for loss, dt in zip(loss_per_h, dt_hours)]
    # Use the same reset in dispatch, baseline feasibility, and energy accounting.
    for t, gamma in enumerate(gammas):
        if gamma <= _MIN_TES_RETENTION:
            gammas[t] = 0.0
    tes_ch_cost = _require_finite_float(
        params.get("tes_charge_cost_eur_per_mwh", _DEFAULT_TES_CHARGE_COST_EUR_PER_MWH),
        "tes_charge_cost_eur_per_mwh",
        min_value=0.0,
    )
    tes_dis_cost = _require_finite_float(
        params.get(
            "tes_discharge_cost_eur_per_mwh", _DEFAULT_TES_DISCHARGE_COST_EUR_PER_MWH
        ),
        "tes_discharge_cost_eur_per_mwh",
        min_value=0.0,
    )

    # Bunker parameters
    bunker_cap = _require_finite_float(
        params.get("bunker_capacity_tonnes", _DEFAULT_BUNKER_CAPACITY_TONNES),
        "bunker_capacity_tonnes",
        min_value=0.0,
        strict_min=True,
    )
    bunker_min = _require_finite_float(
        params.get("bunker_min_tonnes", min(bunker_cap, _DEFAULT_BUNKER_MIN_TONNES)),
        "bunker_min_tonnes",
        min_value=0.0,
        max_value=bunker_cap,
    )
    bunker_init = _require_finite_float(
        params.get(
            "bunker_initial_tonnes",
            min(bunker_cap, max(bunker_min, _DEFAULT_BUNKER_INITIAL_TONNES)),
        ),
        "bunker_initial_tonnes",
        min_value=bunker_min,
        max_value=bunker_cap,
    )

    # 1. Per-step thermodynamics & stage cost curves
    step_thermos: list[_StepThermo] = []
    step_econs: list[_StepEconomics] = []
    stage_curves: list[_PwlCurve] = []
    stage_specs: list[_TesStageSpec] = []

    for t in range(horizon):
        th = _compute_step_thermo(
            lhv_dry_mj_per_kg=lhv_dry[t],
            moisture_fraction=moisture[t],
            hydrogen_dry_fraction=hydrogen_dry,
            ash_dry_fraction=ash_dry,
            stoich_dry_air_ratio=stoich_air,
            excess_air_ratio=excess_air,
            flue_gas_pressure_kpa=p_fg,
            flue_gas_inlet_temp_c=t_fg_in[t],
            dh_return_temp_c=t_ret[t],
            dh_supply_temp_c=t_sup[t],
            ambient_temp_c=t_amb[t],
            direct_cond_pinch_k=dir_pinch,
            direct_cond_min_outlet_c=dir_min_out,
            direct_cond_hx_eff=dir_eff,
            hp_flue_gas_outlet_c=hp_fg_out,
            hp_hx_eff=hp_hx_eff,
            hp_evap_approach_k=hp_evap_app,
            hp_cond_approach_k=hp_cond_app,
            hp_carnot_eff=hp_carnot,
            hp_cop_min=hp_cop_min,
            hp_cop_max=hp_cop_max,
            hp_min_lift_k=hp_min_lift,
        )
        step_thermos.append(th)

        f_max_t = f_max_nom
        if fuel_max_tph is not None:
            f_max_t = min(f_max_nom, fuel_max_tph * th.lhv_ar_mwh_per_tonne)
        if f_max_t < f_min_nom - _EPS_FEAS:
            raise ValueError(
                f"At step {t}, grate-limited fuel_max_mw={f_max_t:.3f} < fuel_min_mw={f_min_nom:.3f}"
            )
        f_min_t = min(f_min_nom, f_max_t)

        c_fuel_net = math.fsum(
            [
                (fuel_cost[t] - gate_fee[t]) / th.lhv_ar_mwh_per_tonne,
                chp_var_om,
                ets_price[t] * fossil_co2_per_mwh_fuel,
            ]
        )
        c_hp = (elec_price[t] + hp_grid_adder) / th.hp_cop + hp_var_om
        c_aux = (aux_fuel_cost[t] + ets_price[t] * aux_co2) / aux_eff + aux_var_om

        se = _StepEconomics(
            f_min=f_min_t,
            f_max=f_max_t,
            eta_e_cond=eta_e_cond,
            r_ext=r_ext,
            p_bp_per_f=p_bp_per_f,
            byp_eff=byp_eff,
            max_byp_frac=max_byp_frac,
            alpha_dir=th.direct_yield_per_lhv,
            beta_hp=th.hp_thermal_yield_per_lhv,
            q_hp_max=hp_max_mw,
            q_aux_max=aux_max_mw,
            c_fuel_net_per_mwh=c_fuel_net,
            elec_exp_price=elec_price[t] - elec_exp_fee,
            c_dir_om=dir_om,
            c_hp_per_mwh=c_hp,
            c_aux_per_mwh=c_aux,
            c_dump_per_mwh=dump_cost,
            allow_heat_dump=allow_dump,
        )
        step_econs.append(se)

        spec = _TesStageSpec(
            g_curve=_build_plant_heat_curve(se, heat_demand_mw[t], tes_dis_max),
            dt_h=dt_hours[t],
            demand_mw=heat_demand_mw[t],
            q_ch_max_mw=tes_ch_max,
            q_dis_max_mw=tes_dis_max,
            eta_ch=eta_ch,
            eta_dis=eta_dis,
            c_ch_eur_per_mwh=tes_ch_cost,
            c_dis_eur_per_mwh=tes_dis_cost,
        )
        stage_specs.append(spec)
        stage_curves.append(
            _build_tes_stage_curve(
                spec.g_curve,
                dt_h=spec.dt_h,
                demand_mw=spec.demand_mw,
                q_ch_max_mw=spec.q_ch_max_mw,
                q_dis_max_mw=spec.q_dis_max_mw,
                eta_ch=spec.eta_ch,
                eta_dis=spec.eta_dis,
                c_ch_eur_per_mwh=spec.c_ch_eur_per_mwh,
                c_dis_eur_per_mwh=spec.c_dis_eur_per_mwh,
            )
        )

    # Default waste delivery matches nominal mid-load fuel mass flow if unspecified
    default_delivery_tph = (
        0.5 * (f_min_nom + f_max_nom) / step_thermos[0].lhv_ar_mwh_per_tonne
    )
    waste_delivery = _broadcast_param(
        params,
        "waste_delivery_tph",
        default_delivery_tph,
        horizon,
        min_value=0.0,
    )

    # 2. Exact O(T log T) Two-Heap Slope Trick DP
    dp_obj_eur, opt_e_traj, opt_delta_e, renorm_count = _solve_slope_trick_dp(
        stage_curves,
        gammas,
        e_min=tes_min,
        e_max=tes_cap,
        e_init=tes_init,
        e_term_min=tes_term_min,
        e_term_max=tes_term_max,
        pick_delta_e=lambda t, lo, hi: _pick_least_cycling_delta_e(
            stage_curves[t], stage_specs[t], lo, hi
        ),
    )
    opt_stage_states = [
        _net_out_tes_cycling(stage_curves[t], stage_specs[t], opt_delta_e[t])
        for t in range(horizon)
    ]
    # The relaxation may cycle where a one-way schedule costs the same overall.
    # Re-solve on the one-way part of every J_t and keep it if it ties the optimum.
    if any(
        min(st.q_ch_mw, st.q_dis_mw) * dt > _EPS_FEAS
        for st, dt in zip(opt_stage_states, dt_hours)
    ):
        one_way_curves = [
            _one_way_stage_curve(j_curve, spec)
            for j_curve, spec in zip(stage_curves, stage_specs)
        ]
        if all(curve is not None for curve in one_way_curves):
            ow_curves = [curve for curve in one_way_curves if curve is not None]
            try:
                ow_solution = _solve_slope_trick_dp(
                    ow_curves,
                    gammas,
                    e_min=tes_min,
                    e_max=tes_cap,
                    e_init=tes_init,
                    e_term_min=tes_term_min,
                    e_term_max=tes_term_max,
                    pick_delta_e=lambda t, lo, hi: 0.5 * (lo + hi),
                )
            except ValueError:
                ow_solution = None
            if ow_solution is not None and ow_solution[0] <= dp_obj_eur + (
                _cycling_tie_tol(dp_obj_eur)
            ):
                dp_obj_eur, opt_e_traj, opt_delta_e, renorm_count = ow_solution
                opt_stage_states = [
                    _eval_tes_stage(ow_curves[t], opt_delta_e[t])[1]
                    for t in range(horizon)
                ]

    # 3. Fixed-heat-following CHP baseline with exact backward feasibility envelope
    baseline_mode, base_e_traj, base_stage_states = _solve_baseline(
        step_econs,
        heat_demand_mw,
        dt_hours,
        gammas,
        e_min=tes_min,
        e_max=tes_cap,
        e_init=tes_init,
        e_term_min=tes_term_min,
        e_term_max=tes_term_max,
        q_ch_max_mw=tes_ch_max,
        q_dis_max_mw=tes_dis_max,
        eta_ch=eta_ch,
        eta_dis=eta_dis,
    )

    # 4. Unified accounting for both optimized & baseline trajectories
    opt_dispatch, opt_econ, opt_bunker = _compile_dispatch_and_economics(
        opt_stage_states,
        opt_e_traj,
        step_thermos,
        step_econs,
        dt_hours=dt_hours,
        gammas=gammas,
        heat_demand_mw=heat_demand_mw,
        elec_price_eur_per_mwh=elec_price,
        elec_export_fee=elec_exp_fee,
        hp_elec_grid_adder=hp_grid_adder,
        fuel_cost_eur_per_tonne=fuel_cost,
        gate_fee_eur_per_tonne=gate_fee,
        chp_var_om_eur_per_mwh_fuel=chp_var_om,
        direct_cond_om_eur_per_mwh=dir_om,
        hp_var_om_eur_per_mwh=hp_var_om,
        aux_boiler_efficiency=aux_eff,
        aux_fuel_cost_eur_per_mwh=aux_fuel_cost,
        aux_co2_t_per_mwh_fuel=aux_co2,
        aux_var_om_eur_per_mwh=aux_var_om,
        heat_dump_cost_eur_per_mwh=dump_cost,
        ets_price_eur_per_tonne=ets_price,
        fuel_co2_t_per_mwh_lhv=fuel_co2,
        fossil_fraction=fossil_frac,
        tes_charge_cost_eur_per_mwh=tes_ch_cost,
        tes_discharge_cost_eur_per_mwh=tes_dis_cost,
        eta_ch=eta_ch,
        eta_dis=eta_dis,
        bunker_initial_tonnes=bunker_init,
        bunker_min_tonnes=bunker_min,
        bunker_capacity_tonnes=bunker_cap,
        waste_delivery_tph=waste_delivery,
    )

    base_dispatch, base_econ, _ = _compile_dispatch_and_economics(
        base_stage_states,
        base_e_traj,
        step_thermos,
        step_econs,
        dt_hours=dt_hours,
        gammas=gammas,
        heat_demand_mw=heat_demand_mw,
        elec_price_eur_per_mwh=elec_price,
        elec_export_fee=elec_exp_fee,
        hp_elec_grid_adder=hp_grid_adder,
        fuel_cost_eur_per_tonne=fuel_cost,
        gate_fee_eur_per_tonne=gate_fee,
        chp_var_om_eur_per_mwh_fuel=chp_var_om,
        direct_cond_om_eur_per_mwh=dir_om,
        hp_var_om_eur_per_mwh=hp_var_om,
        aux_boiler_efficiency=aux_eff,
        aux_fuel_cost_eur_per_mwh=aux_fuel_cost,
        aux_co2_t_per_mwh_fuel=aux_co2,
        aux_var_om_eur_per_mwh=aux_var_om,
        heat_dump_cost_eur_per_mwh=dump_cost,
        ets_price_eur_per_tonne=ets_price,
        fuel_co2_t_per_mwh_lhv=fuel_co2,
        fossil_fraction=fossil_frac,
        tes_charge_cost_eur_per_mwh=tes_ch_cost,
        tes_discharge_cost_eur_per_mwh=tes_dis_cost,
        eta_ch=eta_ch,
        eta_dis=eta_dis,
        bunker_initial_tonnes=bunker_init,
        bunker_min_tonnes=bunker_min,
        bunker_capacity_tonnes=bunker_cap,
        waste_delivery_tph=waste_delivery,
    )

    # 5. Summary thermodynamics, emissions, and baseline-delta KPIs
    total_hours = math.fsum(dt_hours)
    mean_lhv_ar = (
        math.fsum(
            step_thermos[t].lhv_ar_mj_per_kg * dt_hours[t] for t in range(horizon)
        )
        / total_hours
    )
    wet_hours = math.fsum(
        dt for th, dt in zip(step_thermos, dt_hours) if th.dew_point_c is not None
    )
    mean_dew_pt: float | None = None
    if wet_hours > 0.0:
        mean_dew_pt = (
            math.fsum(
                dew_point * dt
                for th, dt in zip(step_thermos, dt_hours)
                if (dew_point := th.dew_point_c) is not None
            )
            / wet_hours
        )

    hours_ret_above_dew = math.fsum(
        dt_hours[t] for t in range(horizon) if step_thermos[t].ret_exceeds_dew_point
    )
    neg_price_hours = math.fsum(
        dt_hours[t] for t in range(horizon) if elec_price[t] < 0.0
    )

    hp_heat_tot: float = opt_econ["recovered_hp_heat_mwh"]
    hp_elec_tot: float = opt_econ["recovered_hp_electric_mwh"]
    mean_hp_cop = (
        hp_heat_tot / hp_elec_tot
        if hp_elec_tot > 1e-12
        else math.fsum(step_thermos[t].hp_cop * dt_hours[t] for t in range(horizon))
        / total_hours
    )
    mean_cop_boost = (
        math.fsum(
            step_thermos[t].hp_cop_boost_ratio * dt_hours[t] for t in range(horizon)
        )
        / total_hours
    )

    opt_cost: float = opt_econ["net_operating_cost_eur"]
    base_cost: float = base_econ["net_operating_cost_eur"]
    savings_eur = base_cost - opt_cost
    savings_pct = (
        (100.0 * savings_eur / abs(base_cost)) if abs(base_cost) > 1e-9 else 0.0
    )

    opt_fos_co2: float = opt_econ["total_fossil_ets_co2_tonnes"]
    base_fos_co2: float = base_econ["total_fossil_ets_co2_tonnes"]
    co2_savings_t = base_fos_co2 - opt_fos_co2

    tes_usable = tes_cap - tes_min
    tes_cycles = (
        (opt_econ["tes_charged_mwh"] + opt_econ["tes_discharged_mwh"])
        / (2.0 * tes_usable)
        if tes_usable > 0.0
        else 0.0
    )

    recovered_total_latent = math.fsum(
        [
            opt_econ["recovered_direct_latent_heat_mwh"],
            opt_econ["recovered_hp_latent_heat_mwh"],
        ]
    )
    recovered_total_cond = math.fsum(
        [
            opt_econ["recovered_direct_condensation_heat_mwh"],
            opt_econ["recovered_hp_heat_mwh"],
        ]
    )

    dispatch_cost_sum = math.fsum(opt_dispatch["step_net_cost_eur"])
    base_dispatch_cost_sum = math.fsum(base_dispatch["step_net_cost_eur"])

    thermodynamics = {
        "mean_lhv_ar_mj_per_kg": mean_lhv_ar,
        "mean_flue_gas_dew_point_c": mean_dew_pt,
        "hours_ret_above_dew_point": hours_ret_above_dew,
        "lhv_ar_mj_per_kg": [th.lhv_ar_mj_per_kg for th in step_thermos],
        "flue_gas_dew_point_c": [th.dew_point_c for th in step_thermos],
        "direct_yield_per_lhv": [th.direct_yield_per_lhv for th in step_thermos],
        "hp_thermal_yield_per_lhv": [
            th.hp_thermal_yield_per_lhv for th in step_thermos
        ],
        "hp_cop": [th.hp_cop for th in step_thermos],
        "hp_ambient_ref_cop": [th.hp_ambient_ref_cop for th in step_thermos],
        "hp_cop_boost_ratio": [th.hp_cop_boost_ratio for th in step_thermos],
    }

    emissions = {
        "optimized_chp_fossil_co2_tonnes": opt_econ["total_chp_fossil_co2_tonnes"],
        "optimized_chp_biogenic_co2_tonnes": opt_econ["total_chp_biogenic_co2_tonnes"],
        "optimized_aux_fossil_co2_tonnes": opt_econ["total_aux_fossil_co2_tonnes"],
        "optimized_total_fossil_ets_co2_tonnes": opt_fos_co2,
        "baseline_chp_fossil_co2_tonnes": base_econ["total_chp_fossil_co2_tonnes"],
        "baseline_chp_biogenic_co2_tonnes": base_econ["total_chp_biogenic_co2_tonnes"],
        "baseline_aux_fossil_co2_tonnes": base_econ["total_aux_fossil_co2_tonnes"],
        "baseline_total_fossil_ets_co2_tonnes": base_fos_co2,
        "fossil_ets_co2_savings_tonnes": co2_savings_t,
    }

    kpis = {
        "horizon_steps": horizon,
        "horizon_hours": total_hours,
        "baseline_mode": baseline_mode,
        "optimized_net_cost_eur": opt_cost,
        "baseline_net_cost_eur": base_cost,
        "cost_savings_eur": savings_eur,
        "cost_savings_pct": savings_pct,
        "optimized_net_margin_eur": opt_econ["net_margin_eur"],
        "baseline_net_margin_eur": base_econ["net_margin_eur"],
        "elec_and_gate_fee_net_margin_eur": opt_econ[
            "elec_and_gate_fee_net_margin_eur"
        ],
        "baseline_elec_and_gate_fee_net_margin_eur": base_econ[
            "elec_and_gate_fee_net_margin_eur"
        ],
        "recovered_direct_condensation_heat_mwh": opt_econ[
            "recovered_direct_condensation_heat_mwh"
        ],
        "recovered_direct_latent_heat_mwh": opt_econ[
            "recovered_direct_latent_heat_mwh"
        ],
        "recovered_hp_heat_mwh": hp_heat_tot,
        "recovered_hp_latent_heat_mwh": opt_econ["recovered_hp_latent_heat_mwh"],
        "recovered_total_latent_heat_mwh": recovered_total_latent,
        "recovered_total_condensation_heat_mwh": recovered_total_cond,
        "mean_hp_cop": mean_hp_cop,
        "mean_hp_cop_boost_vs_ambient": mean_cop_boost,
        "mean_flue_gas_dew_point_c": mean_dew_pt,
        "hours_ret_above_dew_point": hours_ret_above_dew,
        "optimized_primary_fuel_utilization_lhv_pct": opt_econ[
            "primary_fuel_utilization_lhv_pct"
        ],
        "baseline_primary_fuel_utilization_lhv_pct": base_econ[
            "primary_fuel_utilization_lhv_pct"
        ],
        "fuel_utilization_gain_pp": (
            opt_econ["primary_fuel_utilization_lhv_pct"]
            - base_econ["primary_fuel_utilization_lhv_pct"]
        ),
        "optimized_fossil_ets_co2_tonnes": opt_fos_co2,
        "baseline_fossil_ets_co2_tonnes": base_fos_co2,
        "fossil_ets_co2_savings_tonnes": co2_savings_t,
        "optimized_biogenic_co2_tonnes": opt_econ["total_chp_biogenic_co2_tonnes"],
        "baseline_biogenic_co2_tonnes": base_econ["total_chp_biogenic_co2_tonnes"],
        "negative_price_hours": neg_price_hours,
        "turbine_bypass_heat_mwh": opt_econ["turbine_bypass_heat_mwh"],
        "turbine_bypass_during_negative_price_mwh": opt_econ[
            "turbine_bypass_during_negative_price_mwh"
        ],
        "tes_charged_mwh": opt_econ["tes_charged_mwh"],
        "tes_discharged_mwh": opt_econ["tes_discharged_mwh"],
        "tes_standby_loss_mwh": opt_econ["tes_standby_loss_mwh"],
        "tes_cycles": tes_cycles,
        "aux_boiler_heat_mwh": opt_econ["aux_boiler_heat_mwh"],
        "baseline_aux_boiler_heat_mwh": base_econ["aux_boiler_heat_mwh"],
        "aux_boiler_displaced_mwh": base_econ["aux_boiler_heat_mwh"]
        - opt_econ["aux_boiler_heat_mwh"],
    }

    solver_diagnostics = {
        "dp_objective_eur": dp_obj_eur,
        "economics_cost_eur": opt_cost,
        "dp_vs_economics_gap_eur": abs(dp_obj_eur - opt_cost),
        "dispatch_vs_economics_gap_eur": abs(dispatch_cost_sum - opt_cost),
        "baseline_dispatch_vs_economics_gap_eur": abs(
            base_dispatch_cost_sum - base_cost
        ),
        "renormalization_count": renorm_count,
        "max_heat_balance_error_mw": opt_dispatch["max_heat_balance_error_mw"],
        "max_tes_balance_error_mwh": opt_dispatch["max_tes_balance_error_mwh"],
        "baseline_max_heat_balance_error_mw": base_dispatch[
            "max_heat_balance_error_mw"
        ],
        "baseline_max_tes_balance_error_mwh": base_dispatch[
            "max_tes_balance_error_mwh"
        ],
    }

    return {
        "thermodynamics": thermodynamics,
        "chp_polygon": chp_polygon,
        "dispatch": opt_dispatch,
        "baseline_dispatch": base_dispatch,
        "economics": opt_econ,
        "baseline_economics": base_econ,
        "kpis": kpis,
        "emissions": emissions,
        "bunker": opt_bunker,
        "solver_diagnostics": solver_diagnostics,
    }
