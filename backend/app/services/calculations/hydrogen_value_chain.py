"""EU RFNBO green hydrogen value-chain, electrolyser, storage & LCOH engine.

Pure stdlib-only calculation module implementing:
1. IEC 62282-aligned part-load electrolyser physics (PEM, Alkaline, SOEC) with
   minimum turndown, hot standby, thermal waste-heat recovery, and operating-hour
   voltage degradation.
2. Multi-stage intercooled polytropic/isentropic hydrogen compression, pressurized
   storage mass balance with cushion gas and boil-off/leakage, and optional PEM
   fuel-cell re-electrification with round-trip efficiency.
3. EU Delegated Regulation (EU) 2023/1184 & (EU) 2023/1185 RFNBO compliance
   (hourly post-2030 and monthly transitional temporal correlation, additionality,
   geographical correlation, and 70% lifecycle GHG reduction threshold).
4. Discounted Levelized Cost of Hydrogen (LCOH, EUR/kg H2) with CAPEX, stack
   replacement, fixed OPEX, electricity, compression/water, and O2/heat credits.

All public functions accept ``dict[str, Any]`` and return ``dict[str, Any]`` with
no database, ORM, FastAPI, or third-party dependencies. All floating-point sums
use ``math.fsum`` and conservation checks use magnitude-scaled ``math.isclose``.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

# ---------------------------------------------------------------------------
# Physical & Regulatory Constants
# ---------------------------------------------------------------------------
H2_LHV_KWH_PER_KG: float = 33.33  # Lower heating value (kWh/kg H2; ~120.0 MJ/kg)
H2_HHV_KWH_PER_KG: float = 39.41  # Higher heating value (kWh/kg H2; ~141.88 MJ/kg)
H2_LHV_MJ_PER_KG: float = 120.0  # EU RED II / 2023/1185 reference LHV (MJ/kg H2)

# Stoichiometric O2 mass ratio: 0.5 * M(O2) / M(H2) = 15.9994 / 2.01588 kg O2/kg H2
O2_BYPRODUCT_KG_PER_KG_H2: float = 7.9367

# Hydrogen real-gas / thermodynamic constants for mechanical compression
H2_GAS_CONSTANT_KJ_PER_KG_K: float = 4.124  # Specific gas constant R_H2 (kJ/(kg*K))
H2_HEAT_CAPACITY_RATIO: float = 1.41  # Ratio of specific heats gamma = cp/cv
H2_COMPRESSIBILITY_SLOPE_PER_BAR: float = 0.00062  # Linear real-gas Z(P) slope
KJ_PER_KWH: float = 3600.0
HOURS_PER_YEAR: float = 8760.0

# EU Delegated Regulation (EU) 2023/1184 & (EU) 2023/1185 RFNBO GHG thresholds:
# Fossil comparator = 94 g CO2e/MJ * 120 MJ/kg / 1000 = 11.28 kg CO2e/kg H2.
# 70% savings requirement -> max 30% = 3.384 kg CO2e/kg H2 (commonly cited as 3.38).
EU_RFNBO_FOSSIL_COMPARATOR_G_CO2E_PER_MJ: float = 94.0
EU_RFNBO_REDUCTION_TARGET: float = 0.70
EU_RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2: float = (
    EU_RFNBO_FOSSIL_COMPARATOR_G_CO2E_PER_MJ * H2_LHV_MJ_PER_KG / 1000.0
)
EU_RFNBO_MAX_GHG_KG_CO2E_PER_KG_H2: float = (
    EU_RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2 * (1.0 - EU_RFNBO_REDUCTION_TARGET)
)

_NON_LEAP_MONTH_DAYS: tuple[int, ...] = (
    31,
    28,
    31,
    30,
    31,
    30,
    31,
    31,
    30,
    31,
    30,
    31,
)
_LEAP_MONTH_DAYS: tuple[int, ...] = (
    31,
    29,
    31,
    30,
    31,
    30,
    31,
    31,
    30,
    31,
    30,
    31,
)

# ---------------------------------------------------------------------------
# Electrolyser Technology Profiles (IEC 62282 / IEA / IRENA reference values)
# ---------------------------------------------------------------------------
ELECTROLYSER_PROFILES: dict[str, dict[str, float]] = {
    "PEM": {
        "nominal_sec_kwh_per_kg": 53.0,
        "min_load_ratio": 0.10,
        "standby_power_ratio": 0.02,
        "part_load_ohmic_coeff": 0.14,
        "bop_parasitic_ratio": 0.020,
        "waste_heat_recovery_fraction": 0.70,
        "stack_lifetime_hours": 60_000.0,
        "degradation_rate_pct_per_1000h": 0.25,
        "outlet_pressure_bar": 30.0,
        "water_consumption_l_per_kg_h2": 10.0,
        "capex_eur_per_kw": 1200.0,
        "stack_replacement_capex_fraction": 0.35,
        "fixed_opex_fraction": 0.030,
    },
    "ALKALINE": {
        "nominal_sec_kwh_per_kg": 51.0,
        "min_load_ratio": 0.20,
        "standby_power_ratio": 0.03,
        "part_load_ohmic_coeff": 0.12,
        "bop_parasitic_ratio": 0.030,
        "waste_heat_recovery_fraction": 0.65,
        "stack_lifetime_hours": 80_000.0,
        "degradation_rate_pct_per_1000h": 0.15,
        "outlet_pressure_bar": 15.0,
        "water_consumption_l_per_kg_h2": 10.5,
        "capex_eur_per_kw": 900.0,
        "stack_replacement_capex_fraction": 0.30,
        "fixed_opex_fraction": 0.025,
    },
    "SOEC": {
        "nominal_sec_kwh_per_kg": 40.5,
        "min_load_ratio": 0.25,
        "standby_power_ratio": 0.05,
        "part_load_ohmic_coeff": 0.10,
        "bop_parasitic_ratio": 0.030,
        "waste_heat_recovery_fraction": 0.45,
        "stack_lifetime_hours": 30_000.0,
        "degradation_rate_pct_per_1000h": 0.50,
        "outlet_pressure_bar": 5.0,
        "water_consumption_l_per_kg_h2": 10.0,
        "capex_eur_per_kw": 1800.0,
        "stack_replacement_capex_fraction": 0.40,
        "fixed_opex_fraction": 0.035,
    },
}

_VALID_TEMPORAL_CORRELATIONS: frozenset[str] = frozenset({"hourly", "monthly"})

_DEFAULT_STORAGE_PRESSURE_BAR: float = 350.0
_DEFAULT_INLET_TEMP_K: float = 303.15
_DEFAULT_ISENTROPIC_EFFICIENCY: float = 0.72
_DEFAULT_MECHANICAL_EFFICIENCY: float = 0.95
_DEFAULT_MIN_SOC_FRACTION: float = 0.10
_DEFAULT_INITIAL_SOC_FRACTION: float = 0.50
_DEFAULT_LEAKAGE_RATE_PER_HOUR: float = 0.0001
_DEFAULT_FC_ELECTRICAL_EFFICIENCY_LHV: float = 0.52
_DEFAULT_FC_HEAT_RECOVERY_FRACTION: float = 0.70
_DEFAULT_GRID_EMISSION_FACTOR: float = 0.35
_DEFAULT_RENEWABLE_EMISSION_FACTOR: float = 0.0
_DEFAULT_WATER_EMBODIED_GHG_KG_PER_KG: float = 0.15
_DEFAULT_PROJECT_LIFETIME_YEARS: int = 20
_DEFAULT_DISCOUNT_RATE: float = 0.07
_DEFAULT_ELECTRICITY_PRICE_EUR_PER_KWH: float = 0.06
_DEFAULT_WATER_PRICE_EUR_PER_M3: float = 2.0
_DEFAULT_STORAGE_CAPEX_EUR_PER_KG: float = 600.0
_DEFAULT_COMPRESSION_CAPEX_EUR_PER_KW_EQ: float = 150.0
_DEFAULT_FC_CAPEX_EUR_PER_KW: float = 1000.0


# ---------------------------------------------------------------------------
# Strict Boundary Validation & Reconciliation Helpers
# ---------------------------------------------------------------------------
def _require_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a dict")
    return value


def _validate_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"{name} must be > {min_value} (got {result})")
        if not strict_min and result < min_value:
            raise ValueError(f"{name} must be >= {min_value} (got {result})")
    if max_value is not None:
        if strict_max and result >= max_value:
            raise ValueError(f"{name} must be < {max_value} (got {result})")
        if not strict_max and result > max_value:
            raise ValueError(f"{name} must be <= {max_value} (got {result})")
    return result


def _validate_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive integer")
    if value <= 0:
        raise ValueError(f"{name} must be >= 1 (got {value})")
    return value


def _validate_float_series(
    value: Any,
    name: str,
    *,
    expected_length: int | None = None,
    min_value: float | None = 0.0,
) -> list[float]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a non-empty list or tuple of numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and len(value) != expected_length:
        raise ValueError(
            f"{name} length ({len(value)}) must match expected length ({expected_length})"
        )
    series: list[float] = []
    for idx, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{name}[{idx}] must be a finite real number")
        fval = float(item)
        if not math.isfinite(fval):
            raise ValueError(f"{name}[{idx}] must be finite (got {item!r})")
        if min_value is not None and fval < min_value:
            raise ValueError(f"{name}[{idx}] must be >= {min_value} (got {fval})")
        series.append(fval)
    return series


def _validate_technology(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError("technology must be a string ('PEM', 'ALKALINE', or 'SOEC')")
    key = raw.strip().upper()
    if key not in ELECTROLYSER_PROFILES:
        valid = ", ".join(sorted(ELECTROLYSER_PROFILES))
        raise ValueError(f"Unknown technology {raw!r}; expected one of: {valid}")
    return key


def _is_reconciled(lhs: float, rhs: float, scale: float | None = None) -> bool:
    """Magnitude-scaled conservation tolerance check."""
    ref_scale = max(abs(lhs), abs(rhs)) if scale is None else abs(scale)
    return math.isclose(
        lhs,
        rhs,
        rel_tol=1e-9,
        abs_tol=max(1e-12, 1e-9 * ref_scale),
    )


def _part_load_sec_multiplier(
    load_ratio: float,
    ohmic_coeff: float,
    bop_parasitic_ratio: float,
) -> float:
    """Part-load specific energy consumption multiplier relative to 100% load.

    Equals exactly 1.0 at full load (``load_ratio == 1.0``). At moderate part load
    (~30-50%), lower current density reduces ohmic/activation overpotential while
    constant Balance-of-Plant (BoP) auxiliaries remain small, yielding lower SEC.
    At very low load, BoP overhead dominates and SEC rises.
    """
    stack_factor = 1.0 - ohmic_coeff * (1.0 - load_ratio)
    bop_factor = 1.0 + bop_parasitic_ratio * ((1.0 / load_ratio) - 1.0)
    return stack_factor * bop_factor


def _compute_compression_work_kwh_per_kg(
    outlet_pressure_bar: float,
    storage_pressure_bar: float,
    inlet_temp_k: float,
    compression_stages: int | None,
    isentropic_efficiency: float,
    mechanical_efficiency: float,
    polytropic_exponent: float,
    compressibility_factor: float | None,
) -> tuple[float, int, float]:
    """Compute multi-stage intercooled H2 compression work (kWh/kg H2)."""
    if storage_pressure_bar < outlet_pressure_bar:
        raise ValueError(
            "storage_pressure_bar must be >= outlet_pressure_bar "
            f"(got {storage_pressure_bar} < {outlet_pressure_bar})"
        )

    pressure_ratio = storage_pressure_bar / outlet_pressure_bar
    if compression_stages is None:
        if pressure_ratio <= 1.0:
            stages = 1
        else:
            stages = max(1, math.ceil(math.log(pressure_ratio) / math.log(3.0)))
    else:
        stages = compression_stages

    if compressibility_factor is None:
        mean_pressure_bar = 0.5 * (outlet_pressure_bar + storage_pressure_bar)
        z_factor = 1.0 + H2_COMPRESSIBILITY_SLOPE_PER_BAR * mean_pressure_bar
    else:
        z_factor = compressibility_factor

    if pressure_ratio <= 1.0:
        return 0.0, stages, z_factor

    stage_ratio = pressure_ratio ** (1.0 / stages)
    exponent_ratio = (polytropic_exponent - 1.0) / polytropic_exponent
    ideal_kj_per_kg = (
        stages
        * z_factor
        * H2_GAS_CONSTANT_KJ_PER_KG_K
        * inlet_temp_k
        * (1.0 / exponent_ratio)
        * ((stage_ratio**exponent_ratio) - 1.0)
    )
    shaft_kwh_per_kg = ideal_kj_per_kg / (
        KJ_PER_KWH * isentropic_efficiency * mechanical_efficiency
    )
    return shaft_kwh_per_kg, stages, z_factor


def _build_month_buckets(
    steps: int,
    timestep_hours: float,
    step_months: Any,
) -> list[int]:
    """Resolve calendar or uniform month bucket index for each simulation step."""
    if step_months is not None:
        if not isinstance(step_months, (list, tuple)) or len(step_months) != steps:
            raise ValueError(
                f"step_months must be a list/tuple of length {steps} with ints in 1..12"
            )
        resolved: list[int] = []
        for idx, m in enumerate(step_months):
            if isinstance(m, bool) or not isinstance(m, int) or m < 1 or m > 12:
                raise ValueError(
                    f"step_months[{idx}] must be an integer in 1..12 (got {m!r})"
                )
            resolved.append(m)
        return resolved

    # Exact calendar mapping for standard full-year hourly and 15-minute profiles
    if steps in (8760, 35040):
        steps_per_day = steps // 365
        calendar_buckets: list[int] = []
        for month_idx, days in enumerate(_NON_LEAP_MONTH_DAYS, start=1):
            calendar_buckets.extend([month_idx] * (days * steps_per_day))
        return calendar_buckets

    if steps in (8784, 35136):
        steps_per_day = steps // 366
        leap_buckets: list[int] = []
        for month_idx, days in enumerate(_LEAP_MONTH_DAYS, start=1):
            leap_buckets.extend([month_idx] * (days * steps_per_day))
        return leap_buckets

    # Generic fallback: 30-day (720-hour) monthly buckets for arbitrary horizons
    return [int((idx * timestep_hours) // 720.0) + 1 for idx in range(steps)]


# ---------------------------------------------------------------------------
# 1. Electrolyser Stack Physics
# ---------------------------------------------------------------------------
def simulate_electrolyser_dispatch(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate PEM, Alkaline, or SOEC electrolyser dispatch over a time series.

    Args:
        params: Input dictionary containing:
            - ``available_power_kw`` (list[float]): Available electrical power (kW).
            - ``rated_capacity_kw`` (float): Electrolyser nameplate power (kW, > 0).
            - ``technology`` (str, optional): ``"PEM"``, ``"ALKALINE"``, or ``"SOEC"``
              (default ``"PEM"``).
            - ``timestep_hours`` (float, optional): Step duration in hours (default 1.0).
            - ``nominal_sec_kwh_per_kg`` (float, optional): Override nominal SEC at 100%
              load (kWh/kg H2, >= LHV 33.33).
            - ``min_load_ratio`` (float, optional): Minimum turndown ratio in [0, 1].
            - ``standby_power_ratio`` (float, optional): Hot-standby power ratio in [0, 1].
            - ``hot_standby`` (bool, optional): Maintain hot standby below min load
              (default True).
            - ``waste_heat_recovery_fraction`` (float, optional): Recoverable fraction
              of active thermal losses in [0, 1].
            - ``degradation_rate_pct_per_1000h`` (float, optional): Linear SEC increase
              rate in % per 1,000 operating hours (>= 0).
            - ``initial_operating_hours`` (float, optional): Prior stack hours (>= 0).
            - ``water_consumption_l_per_kg_h2`` (float, optional): Demineralized feedwater
              consumption (L/kg H2, > 0).

    Returns:
        Dictionary with exact energy/mass totals, efficiencies, operating hours,
        ``energy_reconciled`` flag, and per-step time-series outputs.
    """
    cfg = _require_dict(params, "params")
    tech = _validate_technology(cfg.get("technology", "PEM"))
    profile = ELECTROLYSER_PROFILES[tech]

    available_power_kw = _validate_float_series(
        cfg.get("available_power_kw"),
        "available_power_kw",
        min_value=0.0,
    )
    rated_capacity_kw = _validate_finite_float(
        cfg.get("rated_capacity_kw"),
        "rated_capacity_kw",
        min_value=0.0,
        strict_min=True,
    )
    timestep_hours = _validate_finite_float(
        cfg.get("timestep_hours", 1.0),
        "timestep_hours",
        min_value=0.0,
        strict_min=True,
    )
    nominal_sec = _validate_finite_float(
        cfg.get("nominal_sec_kwh_per_kg", profile["nominal_sec_kwh_per_kg"]),
        "nominal_sec_kwh_per_kg",
        min_value=H2_LHV_KWH_PER_KG,
    )
    min_load_ratio = _validate_finite_float(
        cfg.get("min_load_ratio", profile["min_load_ratio"]),
        "min_load_ratio",
        min_value=0.0,
        max_value=1.0,
    )
    standby_power_ratio = _validate_finite_float(
        cfg.get("standby_power_ratio", profile["standby_power_ratio"]),
        "standby_power_ratio",
        min_value=0.0,
        max_value=1.0,
    )
    hot_standby = _validate_bool(cfg.get("hot_standby", True), "hot_standby")
    ohmic_coeff = _validate_finite_float(
        cfg.get("part_load_ohmic_coeff", profile["part_load_ohmic_coeff"]),
        "part_load_ohmic_coeff",
        min_value=0.0,
        max_value=0.5,
    )
    bop_parasitic_ratio = _validate_finite_float(
        cfg.get("bop_parasitic_ratio", profile["bop_parasitic_ratio"]),
        "bop_parasitic_ratio",
        min_value=0.0,
        max_value=0.5,
    )
    waste_heat_recovery_fraction = _validate_finite_float(
        cfg.get(
            "waste_heat_recovery_fraction",
            profile["waste_heat_recovery_fraction"],
        ),
        "waste_heat_recovery_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    degradation_rate_pct_per_1000h = _validate_finite_float(
        cfg.get(
            "degradation_rate_pct_per_1000h",
            profile["degradation_rate_pct_per_1000h"],
        ),
        "degradation_rate_pct_per_1000h",
        min_value=0.0,
    )
    initial_operating_hours = _validate_finite_float(
        cfg.get("initial_operating_hours", 0.0),
        "initial_operating_hours",
        min_value=0.0,
    )
    water_l_per_kg = _validate_finite_float(
        cfg.get(
            "water_consumption_l_per_kg_h2",
            profile["water_consumption_l_per_kg_h2"],
        ),
        "water_consumption_l_per_kg_h2",
        min_value=0.0,
        strict_min=True,
    )

    min_power_kw = rated_capacity_kw * min_load_ratio
    standby_power_kw = rated_capacity_kw * standby_power_ratio
    deg_rate_per_hour = (degradation_rate_pct_per_1000h / 100.0) / 1000.0

    steps = len(available_power_kw)
    available_elec_series: list[float] = []
    input_elec_series: list[float] = []
    standby_series: list[float] = []
    standby_grid_series: list[float] = []
    curtailed_elec_series: list[float] = []
    h2_produced_series: list[float] = []
    h2_lhv_series: list[float] = []
    h2_hhv_series: list[float] = []
    waste_heat_series: list[float] = []
    unrecovered_loss_series: list[float] = []
    water_series: list[float] = []
    o2_series: list[float] = []
    effective_sec_series: list[float] = []
    op_hours_steps: list[float] = []

    cum_hours = initial_operating_hours

    for avail_kw in available_power_kw:
        avail_kwh = avail_kw * timestep_hours
        available_elec_series.append(avail_kwh)

        if avail_kw > 0.0 and avail_kw >= min_power_kw:
            active_kw = rated_capacity_kw if avail_kw > rated_capacity_kw else avail_kw
            curtailed_kw = avail_kw - active_kw
            active_kwh = active_kw * timestep_hours
            curtailed_kwh = curtailed_kw * timestep_hours

            load_ratio = active_kw / rated_capacity_kw
            part_load_mult = _part_load_sec_multiplier(
                load_ratio,
                ohmic_coeff,
                bop_parasitic_ratio,
            )
            deg_mult = 1.0 + deg_rate_per_hour * cum_hours
            effective_sec = max(
                H2_LHV_KWH_PER_KG,
                nominal_sec * part_load_mult * deg_mult,
            )

            h2_kg = active_kwh / effective_sec
            h2_lhv_kwh = h2_kg * H2_LHV_KWH_PER_KG
            h2_hhv_kwh = h2_kg * H2_HHV_KWH_PER_KG
            thermal_loss_kwh = max(0.0, active_kwh - h2_lhv_kwh)
            waste_heat_kwh = thermal_loss_kwh * waste_heat_recovery_fraction
            unrecovered_kwh = thermal_loss_kwh - waste_heat_kwh

            input_elec_series.append(active_kwh)
            standby_series.append(0.0)
            standby_grid_series.append(0.0)
            curtailed_elec_series.append(curtailed_kwh)
            h2_produced_series.append(h2_kg)
            h2_lhv_series.append(h2_lhv_kwh)
            h2_hhv_series.append(h2_hhv_kwh)
            waste_heat_series.append(waste_heat_kwh)
            unrecovered_loss_series.append(unrecovered_kwh)
            water_series.append(h2_kg * water_l_per_kg)
            o2_series.append(h2_kg * O2_BYPRODUCT_KG_PER_KG_H2)
            effective_sec_series.append(effective_sec)
            op_hours_steps.append(timestep_hours)
            cum_hours += timestep_hours
        else:
            if hot_standby:
                standby_from_avail_kw = (
                    avail_kw if avail_kw < standby_power_kw else standby_power_kw
                )
                standby_grid_kw = standby_power_kw - standby_from_avail_kw
                curtailed_kw = avail_kw - standby_from_avail_kw
                standby_kwh = standby_power_kw * timestep_hours
                standby_grid_kwh = standby_grid_kw * timestep_hours
            else:
                curtailed_kw = avail_kw
                standby_kwh = 0.0
                standby_grid_kwh = 0.0

            input_elec_series.append(0.0)
            standby_series.append(standby_kwh)
            standby_grid_series.append(standby_grid_kwh)
            curtailed_elec_series.append(curtailed_kw * timestep_hours)
            h2_produced_series.append(0.0)
            h2_lhv_series.append(0.0)
            h2_hhv_series.append(0.0)
            waste_heat_series.append(0.0)
            unrecovered_loss_series.append(0.0)
            water_series.append(0.0)
            o2_series.append(0.0)
            effective_sec_series.append(0.0)
            op_hours_steps.append(0.0)

    available_elec_kwh = math.fsum(available_elec_series)
    input_elec_kwh = math.fsum(input_elec_series)
    standby_kwh_total = math.fsum(standby_series)
    standby_grid_kwh_total = math.fsum(standby_grid_series)
    curtailed_elec_kwh = math.fsum(curtailed_elec_series)
    h2_produced_kg = math.fsum(h2_produced_series)
    h2_lhv_kwh_total = math.fsum(h2_lhv_series)
    h2_hhv_kwh_total = math.fsum(h2_hhv_series)
    waste_heat_recovered_kwh = math.fsum(waste_heat_series)
    unrecovered_thermal_loss_kwh = math.fsum(unrecovered_loss_series)
    water_consumed_l = math.fsum(water_series)
    o2_byproduct_kg = math.fsum(o2_series)
    operating_hours = math.fsum(op_hours_steps)

    total_horizon_hours = steps * timestep_hours
    capacity_factor = input_elec_kwh / (rated_capacity_kw * total_horizon_hours)
    mean_lhv_efficiency = (
        h2_lhv_kwh_total / input_elec_kwh if input_elec_kwh > 0.0 else 0.0
    )
    mean_hhv_efficiency = (
        h2_hhv_kwh_total / input_elec_kwh if input_elec_kwh > 0.0 else 0.0
    )
    mean_sec_kwh_per_kg = (
        input_elec_kwh / h2_produced_kg if h2_produced_kg > 0.0 else 0.0
    )
    total_elec_consumed_kwh = math.fsum([input_elec_kwh, standby_kwh_total])
    end_degradation_factor = 1.0 + deg_rate_per_hour * cum_hours

    supply_lhs = math.fsum([available_elec_kwh, standby_grid_kwh_total])
    supply_rhs = math.fsum([input_elec_kwh, standby_kwh_total, curtailed_elec_kwh])
    supply_reconciled = _is_reconciled(supply_lhs, supply_rhs)

    thermal_rhs = math.fsum(
        [h2_lhv_kwh_total, waste_heat_recovered_kwh, unrecovered_thermal_loss_kwh]
    )
    thermal_reconciled = _is_reconciled(input_elec_kwh, thermal_rhs)
    energy_reconciled = supply_reconciled and thermal_reconciled

    return {
        "technology": tech,
        "rated_capacity_kw": rated_capacity_kw,
        "timestep_hours": timestep_hours,
        "steps": steps,
        "outlet_pressure_bar": profile["outlet_pressure_bar"],
        "available_elec_kwh": available_elec_kwh,
        "input_elec_kwh": input_elec_kwh,
        "standby_kwh": standby_kwh_total,
        "standby_grid_kwh": standby_grid_kwh_total,
        "total_elec_consumed_kwh": total_elec_consumed_kwh,
        "curtailed_elec_kwh": curtailed_elec_kwh,
        "h2_produced_kg": h2_produced_kg,
        "h2_lhv_kwh": h2_lhv_kwh_total,
        "h2_hhv_kwh": h2_hhv_kwh_total,
        "waste_heat_recovered_kwh": waste_heat_recovered_kwh,
        "unrecovered_thermal_loss_kwh": unrecovered_thermal_loss_kwh,
        "water_consumed_l": water_consumed_l,
        "o2_byproduct_kg": o2_byproduct_kg,
        "operating_hours": operating_hours,
        "final_operating_hours": initial_operating_hours + operating_hours,
        "end_degradation_factor": end_degradation_factor,
        "capacity_factor": capacity_factor,
        "mean_lhv_efficiency": mean_lhv_efficiency,
        "mean_hhv_efficiency": mean_hhv_efficiency,
        "mean_sec_kwh_per_kg": mean_sec_kwh_per_kg,
        "energy_reconciled": energy_reconciled,
        "h2_produced_kg_series": h2_produced_series,
        "input_elec_kwh_series": input_elec_series,
        "standby_kwh_series": standby_series,
        "curtailed_elec_kwh_series": curtailed_elec_series,
        "waste_heat_recovered_kwh_series": waste_heat_series,
        "effective_sec_series": effective_sec_series,
    }


# ---------------------------------------------------------------------------
# 2. Compression, Pressurized Storage & Fuel-Cell Chain
# ---------------------------------------------------------------------------
def simulate_hydrogen_storage_chain(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate H2 compression, pressurized tank mass balance, and fuel-cell dispatch.

    Args:
        params: Input dictionary containing:
            - ``h2_production_kg`` (list[float]): Produced H2 per step (kg H2).
            - ``h2_demand_kg`` (list[float], optional): Direct H2 demand per step (kg H2).
            - ``fc_power_demand_kw`` (list[float], optional): Fuel-cell electrical power
              demand per step (kW).
            - ``timestep_hours`` (float, optional): Step duration in hours (default 1.0).
            - ``outlet_pressure_bar`` (float, optional): Electrolyser outlet pressure
              (bar, > 0, default 30.0).
            - ``storage_pressure_bar`` (float, optional): Tank pressure (bar,
              >= outlet_pressure_bar, default 350.0).
            - ``inlet_temp_k`` (float, optional): Compressor gas inlet temperature (K, > 0,
              default 303.15).
            - ``compression_stages`` (int, optional): Intercooled compression stages (>= 1).
            - ``isentropic_efficiency`` (float, optional): Compressor isentropic efficiency
              in (0, 1] (default 0.72).
            - ``mechanical_efficiency`` (float, optional): Compressor mechanical efficiency
              in (0, 1] (default 0.95).
            - ``polytropic_exponent`` (float, optional): Gas compression exponent (> 1.0,
              default 1.41).
            - ``compressibility_factor`` (float, optional): Real-gas compressibility Z (> 0).
            - ``storage_capacity_kg`` (float, optional): Maximum tank inventory (kg H2, > 0,
              default 1000.0).
            - ``min_soc_fraction`` (float, optional): Cushion-gas floor in [0, 1]
              (default 0.10).
            - ``initial_soc_fraction`` (float, optional): Initial fill fraction in
              [min_soc_fraction, 1] (default 0.50).
            - ``leakage_rate_per_hour`` (float, optional): Boil-off/permeation fraction
              per hour of usable inventory in [0, 1) (default 0.0001).
            - ``fc_rated_power_kw`` (float, optional): Fuel-cell electrical rating (kW, >= 0).
            - ``fc_electrical_efficiency_lhv`` (float, optional): PEM FC LHV electrical
              efficiency in (0, 1] (default 0.52).
            - ``fc_heat_recovery_fraction`` (float, optional): Recoverable fraction of FC
              waste heat in [0, 1] (default 0.70).
            - ``electrolyser_sec_kwh_per_kg`` (float, optional): Reference electrolyser
              SEC (kWh/kg H2, > 0) for electricity-to-electricity round-trip efficiency.

    Returns:
        Dictionary with compression work, storage mass balance, fuel-cell outputs,
        round-trip efficiency, ``mass_reconciled`` flag, and per-step series.
    """
    cfg = _require_dict(params, "params")
    h2_production_kg = _validate_float_series(
        cfg.get("h2_production_kg"),
        "h2_production_kg",
        min_value=0.0,
    )
    steps = len(h2_production_kg)

    raw_demand = cfg.get("h2_demand_kg")
    if raw_demand is None:
        h2_demand_kg = [0.0] * steps
    else:
        h2_demand_kg = _validate_float_series(
            raw_demand,
            "h2_demand_kg",
            expected_length=steps,
            min_value=0.0,
        )

    raw_fc_demand = cfg.get("fc_power_demand_kw")
    if raw_fc_demand is None:
        fc_power_demand_kw = [0.0] * steps
    else:
        fc_power_demand_kw = _validate_float_series(
            raw_fc_demand,
            "fc_power_demand_kw",
            expected_length=steps,
            min_value=0.0,
        )

    timestep_hours = _validate_finite_float(
        cfg.get("timestep_hours", 1.0),
        "timestep_hours",
        min_value=0.0,
        strict_min=True,
    )
    outlet_pressure_bar = _validate_finite_float(
        cfg.get("outlet_pressure_bar", 30.0),
        "outlet_pressure_bar",
        min_value=0.0,
        strict_min=True,
    )
    storage_pressure_bar = _validate_finite_float(
        cfg.get("storage_pressure_bar", _DEFAULT_STORAGE_PRESSURE_BAR),
        "storage_pressure_bar",
        min_value=0.0,
        strict_min=True,
    )
    inlet_temp_k = _validate_finite_float(
        cfg.get("inlet_temp_k", _DEFAULT_INLET_TEMP_K),
        "inlet_temp_k",
        min_value=0.0,
        strict_min=True,
    )
    raw_stages = cfg.get("compression_stages")
    compression_stages = (
        None
        if raw_stages is None
        else _validate_positive_int(raw_stages, "compression_stages")
    )
    isentropic_efficiency = _validate_finite_float(
        cfg.get("isentropic_efficiency", _DEFAULT_ISENTROPIC_EFFICIENCY),
        "isentropic_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    mechanical_efficiency = _validate_finite_float(
        cfg.get("mechanical_efficiency", _DEFAULT_MECHANICAL_EFFICIENCY),
        "mechanical_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    polytropic_exponent = _validate_finite_float(
        cfg.get("polytropic_exponent", H2_HEAT_CAPACITY_RATIO),
        "polytropic_exponent",
        min_value=1.0,
        strict_min=True,
    )
    raw_z = cfg.get("compressibility_factor")
    compressibility_factor = (
        None
        if raw_z is None
        else _validate_finite_float(
            raw_z,
            "compressibility_factor",
            min_value=0.0,
            strict_min=True,
        )
    )

    compression_specific_kwh_per_kg, resolved_stages, resolved_z = (
        _compute_compression_work_kwh_per_kg(
            outlet_pressure_bar=outlet_pressure_bar,
            storage_pressure_bar=storage_pressure_bar,
            inlet_temp_k=inlet_temp_k,
            compression_stages=compression_stages,
            isentropic_efficiency=isentropic_efficiency,
            mechanical_efficiency=mechanical_efficiency,
            polytropic_exponent=polytropic_exponent,
            compressibility_factor=compressibility_factor,
        )
    )

    storage_capacity_kg = _validate_finite_float(
        cfg.get("storage_capacity_kg", 1000.0),
        "storage_capacity_kg",
        min_value=0.0,
        strict_min=True,
    )
    min_soc_fraction = _validate_finite_float(
        cfg.get("min_soc_fraction", _DEFAULT_MIN_SOC_FRACTION),
        "min_soc_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    initial_soc_fraction = _validate_finite_float(
        cfg.get("initial_soc_fraction", _DEFAULT_INITIAL_SOC_FRACTION),
        "initial_soc_fraction",
        min_value=min_soc_fraction,
        max_value=1.0,
    )
    leakage_rate_per_hour = _validate_finite_float(
        cfg.get("leakage_rate_per_hour", _DEFAULT_LEAKAGE_RATE_PER_HOUR),
        "leakage_rate_per_hour",
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )

    raw_fc_rated = cfg.get("fc_rated_power_kw")
    fc_rated_power_kw: float | None = (
        None
        if raw_fc_rated is None
        else _validate_finite_float(raw_fc_rated, "fc_rated_power_kw", min_value=0.0)
    )
    fc_electrical_efficiency_lhv = _validate_finite_float(
        cfg.get("fc_electrical_efficiency_lhv", _DEFAULT_FC_ELECTRICAL_EFFICIENCY_LHV),
        "fc_electrical_efficiency_lhv",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    fc_heat_recovery_fraction = _validate_finite_float(
        cfg.get("fc_heat_recovery_fraction", _DEFAULT_FC_HEAT_RECOVERY_FRACTION),
        "fc_heat_recovery_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    electrolyser_sec_kwh_per_kg = _validate_finite_float(
        cfg.get(
            "electrolyser_sec_kwh_per_kg",
            ELECTROLYSER_PROFILES["PEM"]["nominal_sec_kwh_per_kg"],
        ),
        "electrolyser_sec_kwh_per_kg",
        min_value=0.0,
        strict_min=True,
    )

    min_soc_kg = storage_capacity_kg * min_soc_fraction
    initial_soc_kg = storage_capacity_kg * initial_soc_fraction
    usable_capacity_kg = storage_capacity_kg - min_soc_kg
    step_leak_fraction = 1.0 - ((1.0 - leakage_rate_per_hour) ** timestep_hours)
    fc_kwh_per_kg = H2_LHV_KWH_PER_KG * fc_electrical_efficiency_lhv

    soc_kg = initial_soc_kg
    soc_series: list[float] = []
    delivered_series: list[float] = []
    unserved_h2_series: list[float] = []
    fc_h2_series: list[float] = []
    fc_elec_out_series: list[float] = []
    fc_heat_out_series: list[float] = []
    fc_unrecovered_heat_series: list[float] = []
    fc_unserved_elec_series: list[float] = []
    leakage_series: list[float] = []
    curtailed_series: list[float] = []
    compression_elec_series: list[float] = []

    for prod_t, dem_t, fc_dem_kw_t in zip(
        h2_production_kg,
        h2_demand_kg,
        fc_power_demand_kw,
    ):
        usable_before = soc_kg - min_soc_kg
        leakage_t = usable_before * step_leak_fraction
        usable_after_leak = usable_before - leakage_t

        available_h2 = usable_after_leak + prod_t

        delivered_t = dem_t if dem_t <= available_h2 else available_h2
        unserved_h2_t = dem_t - delivered_t
        remaining_h2 = available_h2 - delivered_t

        fc_req_kw = (
            fc_dem_kw_t
            if fc_rated_power_kw is None
            else (fc_rated_power_kw if fc_dem_kw_t > fc_rated_power_kw else fc_dem_kw_t)
        )
        fc_req_elec_kwh = fc_req_kw * timestep_hours
        fc_req_h2_kg = fc_req_elec_kwh / fc_kwh_per_kg
        fc_h2_t = fc_req_h2_kg if fc_req_h2_kg <= remaining_h2 else remaining_h2
        fc_elec_out_t = fc_h2_t * fc_kwh_per_kg
        fc_lhv_in_t = fc_h2_t * H2_LHV_KWH_PER_KG
        fc_thermal_loss_t = max(0.0, fc_lhv_in_t - fc_elec_out_t)
        fc_heat_out_t = fc_thermal_loss_t * fc_heat_recovery_fraction
        fc_unrecovered_heat_t = fc_thermal_loss_t - fc_heat_out_t
        fc_unserved_elec_t = fc_req_elec_kwh - fc_elec_out_t
        remaining_h2 -= fc_h2_t

        new_usable = (
            usable_capacity_kg if remaining_h2 > usable_capacity_kg else remaining_h2
        )
        curtailed_t = remaining_h2 - new_usable
        soc_kg = min_soc_kg + new_usable

        compressed_h2_t = max(0.0, prod_t - curtailed_t)
        compression_elec_t = compressed_h2_t * compression_specific_kwh_per_kg

        soc_series.append(soc_kg)
        delivered_series.append(delivered_t)
        unserved_h2_series.append(unserved_h2_t)
        fc_h2_series.append(fc_h2_t)
        fc_elec_out_series.append(fc_elec_out_t)
        fc_heat_out_series.append(fc_heat_out_t)
        fc_unrecovered_heat_series.append(fc_unrecovered_heat_t)
        fc_unserved_elec_series.append(fc_unserved_elec_t)
        leakage_series.append(leakage_t)
        curtailed_series.append(curtailed_t)
        compression_elec_series.append(compression_elec_t)

    produced_kg_total = math.fsum(h2_production_kg)
    delivered_kg_total = math.fsum(delivered_series)
    unserved_h2_kg_total = math.fsum(unserved_h2_series)
    fc_h2_consumed_kg_total = math.fsum(fc_h2_series)
    fc_elec_out_kwh_total = math.fsum(fc_elec_out_series)
    fc_heat_out_kwh_total = math.fsum(fc_heat_out_series)
    fc_unrecovered_heat_kwh_total = math.fsum(fc_unrecovered_heat_series)
    fc_unserved_elec_kwh_total = math.fsum(fc_unserved_elec_series)
    leakage_kg_total = math.fsum(leakage_series)
    curtailed_kg_total = math.fsum(curtailed_series)
    compression_elec_kwh_total = math.fsum(compression_elec_series)
    final_soc_kg = soc_kg

    mass_lhs = math.fsum([initial_soc_kg, produced_kg_total])
    mass_rhs = math.fsum(
        [
            final_soc_kg,
            delivered_kg_total,
            fc_h2_consumed_kg_total,
            leakage_kg_total,
            curtailed_kg_total,
        ]
    )
    mass_reconciled = _is_reconciled(mass_lhs, mass_rhs)

    fc_energy_in_kwh = fc_h2_consumed_kg_total * H2_LHV_KWH_PER_KG
    fc_energy_out_kwh = math.fsum(
        [fc_elec_out_kwh_total, fc_heat_out_kwh_total, fc_unrecovered_heat_kwh_total]
    )
    fc_energy_reconciled = _is_reconciled(fc_energy_in_kwh, fc_energy_out_kwh)

    if fc_h2_consumed_kg_total > 0.0:
        equiv_elec_input_for_fc = fc_h2_consumed_kg_total * (
            electrolyser_sec_kwh_per_kg + compression_specific_kwh_per_kg
        )
        round_trip_efficiency = fc_elec_out_kwh_total / equiv_elec_input_for_fc
    else:
        round_trip_efficiency = 0.0

    return {
        "outlet_pressure_bar": outlet_pressure_bar,
        "storage_pressure_bar": storage_pressure_bar,
        "compression_stages": resolved_stages,
        "compressibility_factor": resolved_z,
        "compression_specific_kwh_per_kg": compression_specific_kwh_per_kg,
        "compression_elec_kwh": compression_elec_kwh_total,
        "storage_capacity_kg": storage_capacity_kg,
        "min_soc_kg": min_soc_kg,
        "initial_soc_kg": initial_soc_kg,
        "final_soc_kg": final_soc_kg,
        "produced_kg": produced_kg_total,
        "delivered_kg": delivered_kg_total,
        "unserved_h2_kg": unserved_h2_kg_total,
        "fc_h2_consumed_kg": fc_h2_consumed_kg_total,
        "fc_elec_out_kwh": fc_elec_out_kwh_total,
        "fc_heat_out_kwh": fc_heat_out_kwh_total,
        "fc_unserved_elec_kwh": fc_unserved_elec_kwh_total,
        "leakage_kg": leakage_kg_total,
        "curtailed_kg": curtailed_kg_total,
        "round_trip_efficiency": round_trip_efficiency,
        "mass_reconciled": mass_reconciled and fc_energy_reconciled,
        "soc_kg_series": soc_series,
        "delivered_kg_series": delivered_series,
        "fc_elec_out_kwh_series": fc_elec_out_series,
        "leakage_kg_series": leakage_series,
        "curtailed_kg_series": curtailed_series,
        "compression_elec_kwh_series": compression_elec_series,
    }


# ---------------------------------------------------------------------------
# 3. EU RFNBO Compliance & Carbon Intensity (EU 2023/1184 & 2023/1185)
# ---------------------------------------------------------------------------
def evaluate_rfnbo_compliance(params: dict[str, Any]) -> dict[str, Any]:
    """Evaluate EU RFNBO compliance and lifecycle GHG intensity.

    Implements EU Delegated Regulation (EU) 2023/1184 temporal correlation
    (``"hourly"`` post-2030 and ``"monthly"`` transitional), additionality, and
    bidding-zone geographical correlation, alongside EU 2023/1185 lifecycle GHG
    intensity against the 70% savings threshold (``3.384 kg CO2e/kg H2`` vs
    ``11.28 kg CO2e/kg H2`` fossil comparator at ``94 g CO2e/MJ`` and ``120 MJ/kg``).

    Args:
        params: Input dictionary containing:
            - ``electrolyser_elec_kwh`` (list[float]): Electrolyser electricity per step.
            - ``renewable_avail_kwh`` (list[float]): Renewable generation per step.
            - ``h2_produced_kg`` (list[float]): H2 produced per step (kg H2).
            - ``temporal_correlation`` (str, optional): ``"hourly"`` or ``"monthly"``
              (default ``"hourly"``).
            - ``additionality_met`` (bool, optional): Additionality criterion met
              (default True).
            - ``geographical_correlation_met`` (bool, optional): Same/interconnected
              bidding-zone criterion met (default True).
            - ``step_months`` (list[int], optional): Month index (1..12) per step.
            - ``timestep_hours`` (float, optional): Step length in hours (default 1.0).
            - ``grid_emission_factor_kg_co2e_per_kwh`` (float, optional): Grid residual
              emission factor (kg CO2e/kWh, >= 0, default 0.35).
            - ``grid_emission_factor_series`` (list[float], optional): Time-varying grid
              emission factor per step (kg CO2e/kWh, >= 0).
            - ``renewable_emission_factor_kg_co2e_per_kwh`` (float, optional): Renewable
              electricity emission factor (kg CO2e/kWh, >= 0, default 0.0).
            - ``compression_elec_kwh`` (float, optional): Auxiliary compression energy
              (kWh, >= 0, default 0.0).
            - ``compression_emission_factor_kg_co2e_per_kwh`` (float, optional): Emission
              factor for compression electricity (defaults to the mean of
              ``grid_emission_factor_series`` when provided, else scalar grid EF).
            - ``water_and_embodied_kg_co2e_per_kg_h2`` (float, optional): Water treatment
              and non-electricity lifecycle emissions (kg CO2e/kg H2, >= 0, default 0.15).
            - ``max_ghg_intensity_kg_co2e_per_kg_h2`` (float, optional): Regulatory GHG
              ceiling (kg CO2e/kg H2, > 0, default 3.384).

    Returns:
        Dictionary with renewable matching, RFNBO / non-RFNBO hydrogen split,
        lifecycle GHG intensity, GHG savings percentage, and compliance flags.
    """
    cfg = _require_dict(params, "params")
    electrolyser_elec_kwh = _validate_float_series(
        cfg.get("electrolyser_elec_kwh"),
        "electrolyser_elec_kwh",
        min_value=0.0,
    )
    steps = len(electrolyser_elec_kwh)
    renewable_avail_kwh = _validate_float_series(
        cfg.get("renewable_avail_kwh"),
        "renewable_avail_kwh",
        expected_length=steps,
        min_value=0.0,
    )
    h2_produced_kg = _validate_float_series(
        cfg.get("h2_produced_kg"),
        "h2_produced_kg",
        expected_length=steps,
        min_value=0.0,
    )

    raw_corr = cfg.get("temporal_correlation", "hourly")
    if not isinstance(raw_corr, str):
        raise ValueError("temporal_correlation must be 'hourly' or 'monthly'")
    temporal_correlation = raw_corr.strip().lower()
    if temporal_correlation not in _VALID_TEMPORAL_CORRELATIONS:
        raise ValueError(
            f"Unknown temporal_correlation {raw_corr!r}; expected 'hourly' or 'monthly'"
        )

    additionality_met = _validate_bool(
        cfg.get("additionality_met", True),
        "additionality_met",
    )
    geographical_correlation_met = _validate_bool(
        cfg.get("geographical_correlation_met", True),
        "geographical_correlation_met",
    )
    timestep_hours = _validate_finite_float(
        cfg.get("timestep_hours", 1.0),
        "timestep_hours",
        min_value=0.0,
        strict_min=True,
    )
    grid_ef_scalar = _validate_finite_float(
        cfg.get("grid_emission_factor_kg_co2e_per_kwh", _DEFAULT_GRID_EMISSION_FACTOR),
        "grid_emission_factor_kg_co2e_per_kwh",
        min_value=0.0,
    )
    raw_grid_ef_series = cfg.get("grid_emission_factor_series")
    if raw_grid_ef_series is None:
        grid_ef_series = [grid_ef_scalar] * steps
    else:
        grid_ef_series = _validate_float_series(
            raw_grid_ef_series,
            "grid_emission_factor_series",
            expected_length=steps,
            min_value=0.0,
        )

    ren_ef = _validate_finite_float(
        cfg.get(
            "renewable_emission_factor_kg_co2e_per_kwh",
            _DEFAULT_RENEWABLE_EMISSION_FACTOR,
        ),
        "renewable_emission_factor_kg_co2e_per_kwh",
        min_value=0.0,
    )
    compression_elec_kwh = _validate_finite_float(
        cfg.get("compression_elec_kwh", 0.0),
        "compression_elec_kwh",
        min_value=0.0,
    )
    default_compression_ef = (
        math.fsum(grid_ef_series) / steps
        if raw_grid_ef_series is not None
        else grid_ef_scalar
    )
    compression_ef = _validate_finite_float(
        cfg.get(
            "compression_emission_factor_kg_co2e_per_kwh",
            default_compression_ef,
        ),
        "compression_emission_factor_kg_co2e_per_kwh",
        min_value=0.0,
    )
    water_embodied_ef = _validate_finite_float(
        cfg.get(
            "water_and_embodied_kg_co2e_per_kg_h2",
            _DEFAULT_WATER_EMBODIED_GHG_KG_PER_KG,
        ),
        "water_and_embodied_kg_co2e_per_kg_h2",
        min_value=0.0,
    )
    ghg_threshold = _validate_finite_float(
        cfg.get(
            "max_ghg_intensity_kg_co2e_per_kg_h2",
            EU_RFNBO_MAX_GHG_KG_CO2E_PER_KG_H2,
        ),
        "max_ghg_intensity_kg_co2e_per_kg_h2",
        min_value=0.0,
        strict_min=True,
    )

    total_elec_kwh = math.fsum(electrolyser_elec_kwh)
    total_h2_kg = math.fsum(h2_produced_kg)

    matched_list: list[float] = []
    grid_list: list[float] = []
    matched_h2_list: list[float] = []
    elec_emissions_list: list[float] = []

    if temporal_correlation == "hourly":
        for elec_t, ren_t, h2_t, grid_ef_t in zip(
            electrolyser_elec_kwh,
            renewable_avail_kwh,
            h2_produced_kg,
            grid_ef_series,
        ):
            matched_t = elec_t if elec_t <= ren_t else ren_t
            grid_t = elec_t - matched_t
            ren_frac_t = matched_t / elec_t if elec_t > 0.0 else 0.0

            matched_list.append(matched_t)
            grid_list.append(grid_t)
            matched_h2_list.append(h2_t * ren_frac_t)
            elec_emissions_list.append(matched_t * ren_ef + grid_t * grid_ef_t)
    else:
        buckets = _build_month_buckets(steps, timestep_hours, cfg.get("step_months"))
        grouped: dict[int, list[int]] = defaultdict(list)
        for idx, bucket_id in enumerate(buckets):
            grouped[bucket_id].append(idx)

        for idxs in grouped.values():
            bucket_elec = math.fsum(electrolyser_elec_kwh[i] for i in idxs)
            bucket_ren = math.fsum(renewable_avail_kwh[i] for i in idxs)
            bucket_h2 = math.fsum(h2_produced_kg[i] for i in idxs)

            bucket_matched = bucket_elec if bucket_elec <= bucket_ren else bucket_ren
            bucket_grid = bucket_elec - bucket_matched
            bucket_ren_frac = bucket_matched / bucket_elec if bucket_elec > 0.0 else 0.0

            if bucket_elec > 0.0:
                weighted_grid_ef = (
                    math.fsum(
                        electrolyser_elec_kwh[i] * grid_ef_series[i] for i in idxs
                    )
                    / bucket_elec
                )
            else:
                weighted_grid_ef = 0.0

            matched_list.append(bucket_matched)
            grid_list.append(bucket_grid)
            matched_h2_list.append(bucket_h2 * bucket_ren_frac)
            elec_emissions_list.append(
                bucket_matched * ren_ef + bucket_grid * weighted_grid_ef
            )

    renewable_matched_kwh = math.fsum(matched_list)
    grid_residual_kwh = math.fsum(grid_list)
    temporally_matched_h2_kg = math.fsum(matched_h2_list)
    elec_emissions_kg_co2e = math.fsum(elec_emissions_list)
    compression_emissions_kg_co2e = compression_elec_kwh * compression_ef
    water_and_embodied_emissions_kg_co2e = total_h2_kg * water_embodied_ef
    total_ghg_kg_co2e = math.fsum(
        [
            elec_emissions_kg_co2e,
            compression_emissions_kg_co2e,
            water_and_embodied_emissions_kg_co2e,
        ]
    )

    if total_h2_kg > 0.0:
        ghg_intensity = total_ghg_kg_co2e / total_h2_kg
        ghg_savings_pct = (
            (EU_RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2 - ghg_intensity)
            / EU_RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2
            * 100.0
        )
        ghg_threshold_met = ghg_intensity <= ghg_threshold or math.isclose(
            ghg_intensity,
            ghg_threshold,
            rel_tol=1e-12,
            abs_tol=1e-12,
        )
    else:
        ghg_intensity = 0.0
        ghg_savings_pct = 0.0
        ghg_threshold_met = False

    rfnbo_compliant = (
        additionality_met
        and geographical_correlation_met
        and ghg_threshold_met
        and temporally_matched_h2_kg > 0.0
    )

    rfnbo_h2_kg = temporally_matched_h2_kg if rfnbo_compliant else 0.0
    non_rfnbo_h2_kg = total_h2_kg - rfnbo_h2_kg
    rfnbo_share = rfnbo_h2_kg / total_h2_kg if total_h2_kg > 0.0 else 0.0
    renewable_elec_share = (
        renewable_matched_kwh / total_elec_kwh if total_elec_kwh > 0.0 else 0.0
    )

    elec_reconciled = _is_reconciled(
        total_elec_kwh,
        math.fsum([renewable_matched_kwh, grid_residual_kwh]),
    )
    h2_reconciled = _is_reconciled(
        total_h2_kg,
        math.fsum([rfnbo_h2_kg, non_rfnbo_h2_kg]),
    )

    return {
        "temporal_correlation": temporal_correlation,
        "additionality_met": additionality_met,
        "geographical_correlation_met": geographical_correlation_met,
        "total_elec_kwh": total_elec_kwh,
        "renewable_matched_kwh": renewable_matched_kwh,
        "grid_residual_kwh": grid_residual_kwh,
        "renewable_elec_share": renewable_elec_share,
        "total_h2_kg": total_h2_kg,
        "renewable_matched_h2_kg": temporally_matched_h2_kg,
        "rfnbo_h2_kg": rfnbo_h2_kg,
        "non_rfnbo_h2_kg": non_rfnbo_h2_kg,
        "rfnbo_share": rfnbo_share,
        "elec_emissions_kg_co2e": elec_emissions_kg_co2e,
        "compression_emissions_kg_co2e": compression_emissions_kg_co2e,
        "water_and_embodied_emissions_kg_co2e": water_and_embodied_emissions_kg_co2e,
        "total_ghg_kg_co2e": total_ghg_kg_co2e,
        "ghg_intensity_kg_co2e_per_kg_h2": ghg_intensity,
        "fossil_comparator_kg_co2e_per_kg_h2": EU_RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2,
        "ghg_threshold_kg_co2e_per_kg_h2": ghg_threshold,
        "ghg_savings_pct": ghg_savings_pct,
        "ghg_threshold_met": ghg_threshold_met,
        "rfnbo_compliant": rfnbo_compliant,
        "rfnbo_reconciled": elec_reconciled and h2_reconciled,
    }


# ---------------------------------------------------------------------------
# 4. Discounted Levelized Cost of Hydrogen (LCOH)
# ---------------------------------------------------------------------------
def compute_lcoh(params: dict[str, Any]) -> dict[str, Any]:
    """Compute discounted Levelized Cost of Hydrogen (EUR/kg H2).

    Args:
        params: Input dictionary containing:
            - ``annual_h2_produced_kg`` (float): Annual H2 output (kg H2/yr, > 0).
            - ``electrolyser_capex_eur`` (float, optional): Electrolyser CAPEX (EUR, >= 0).
            - ``compression_capex_eur`` (float, optional): Compressor CAPEX (EUR, >= 0).
            - ``storage_capex_eur`` (float, optional): Storage tank CAPEX (EUR, >= 0).
            - ``fuel_cell_capex_eur`` (float, optional): Fuel-cell CAPEX (EUR, >= 0).
            - ``bop_capex_eur`` (float, optional): Balance-of-plant CAPEX (EUR, >= 0).
            - ``project_lifetime_years`` (int, optional): Analysis lifetime (years, >= 1,
              default 20).
            - ``discount_rate`` (float, optional): Real WACC/discount rate (>= 0,
              default 0.07).
            - ``fixed_opex_fraction`` (float, optional): Annual fixed OPEX as fraction of
              total CAPEX (>= 0, default 0.03).
            - ``annual_fixed_opex_eur`` (float, optional): Explicit annual fixed OPEX
              (EUR/yr, >= 0); overrides ``fixed_opex_fraction`` when supplied.
            - ``annual_operating_hours`` (float, optional): Electrolyser operating hours
              per year (>= 0, default 4000.0).
            - ``stack_lifetime_hours`` (float, optional): Stack lifetime (hours, > 0,
              default 60000.0).
            - ``stack_replacement_capex_fraction`` (float, optional): Stack replacement
              cost as fraction of ``electrolyser_capex_eur`` (>= 0, default 0.35).
            - ``annual_electrolyser_elec_kwh`` (float, optional): Annual electrolyser
              electricity (kWh/yr, >= 0, default 0.0).
            - ``electricity_price_eur_per_kwh`` (float, optional): Electricity price
              (EUR/kWh, >= 0, default 0.06).
            - ``annual_electricity_cost_eur`` (float, optional): Explicit annual
              electricity cost (EUR/yr, >= 0).
            - ``annual_compression_elec_kwh`` (float, optional): Annual compression
              electricity (kWh/yr, >= 0, default 0.0).
            - ``compression_elec_price_eur_per_kwh`` (float, optional): Price for
              compression power (defaults to ``electricity_price_eur_per_kwh``).
            - ``annual_water_consumed_l`` (float, optional): Annual water (L/yr, >= 0).
            - ``water_price_eur_per_m3`` (float, optional): Water price (EUR/m^3, >= 0,
              default 2.0).
            - ``annual_o2_byproduct_kg`` (float, optional): Annual O2 byproduct (kg/yr).
            - ``o2_credit_eur_per_kg`` (float, optional): O2 credit (EUR/kg, >= 0).
            - ``annual_waste_heat_recovered_kwh`` (float, optional): Annual recovered
              waste heat (kWh/yr, >= 0).
            - ``heat_credit_eur_per_kwh`` (float, optional): Waste-heat credit
              (EUR/kWh, >= 0).

    Returns:
        Dictionary with LCOH component breakdown (EUR/kg H2), gross/net LCOH,
        discounting factors (CRF, PVAF), NPV totals, and ``lcoh_reconciled``.
    """
    cfg = _require_dict(params, "params")
    annual_h2_kg = _validate_finite_float(
        cfg.get("annual_h2_produced_kg"),
        "annual_h2_produced_kg",
        min_value=0.0,
        strict_min=True,
    )
    project_lifetime_years = _validate_positive_int(
        cfg.get("project_lifetime_years", _DEFAULT_PROJECT_LIFETIME_YEARS),
        "project_lifetime_years",
    )
    discount_rate = _validate_finite_float(
        cfg.get("discount_rate", _DEFAULT_DISCOUNT_RATE),
        "discount_rate",
        min_value=0.0,
    )

    electrolyser_capex_eur = _validate_finite_float(
        cfg.get("electrolyser_capex_eur", 0.0),
        "electrolyser_capex_eur",
        min_value=0.0,
    )
    compression_capex_eur = _validate_finite_float(
        cfg.get("compression_capex_eur", 0.0),
        "compression_capex_eur",
        min_value=0.0,
    )
    storage_capex_eur = _validate_finite_float(
        cfg.get("storage_capex_eur", 0.0),
        "storage_capex_eur",
        min_value=0.0,
    )
    fuel_cell_capex_eur = _validate_finite_float(
        cfg.get("fuel_cell_capex_eur", 0.0),
        "fuel_cell_capex_eur",
        min_value=0.0,
    )
    bop_capex_eur = _validate_finite_float(
        cfg.get("bop_capex_eur", 0.0),
        "bop_capex_eur",
        min_value=0.0,
    )
    total_capex_eur = math.fsum(
        [
            electrolyser_capex_eur,
            compression_capex_eur,
            storage_capex_eur,
            fuel_cell_capex_eur,
            bop_capex_eur,
        ]
    )

    raw_fixed_opex = cfg.get("annual_fixed_opex_eur")
    if raw_fixed_opex is not None:
        annual_fixed_opex_eur = _validate_finite_float(
            raw_fixed_opex,
            "annual_fixed_opex_eur",
            min_value=0.0,
        )
    else:
        fixed_opex_fraction = _validate_finite_float(
            cfg.get("fixed_opex_fraction", 0.03),
            "fixed_opex_fraction",
            min_value=0.0,
        )
        annual_fixed_opex_eur = total_capex_eur * fixed_opex_fraction

    annual_operating_hours = _validate_finite_float(
        cfg.get("annual_operating_hours", 4000.0),
        "annual_operating_hours",
        min_value=0.0,
        max_value=8784.0,
    )
    stack_lifetime_hours = _validate_finite_float(
        cfg.get("stack_lifetime_hours", 60_000.0),
        "stack_lifetime_hours",
        min_value=0.0,
        strict_min=True,
    )
    stack_replacement_fraction = _validate_finite_float(
        cfg.get("stack_replacement_capex_fraction", 0.35),
        "stack_replacement_capex_fraction",
        min_value=0.0,
    )

    elec_price = _validate_finite_float(
        cfg.get(
            "electricity_price_eur_per_kwh", _DEFAULT_ELECTRICITY_PRICE_EUR_PER_KWH
        ),
        "electricity_price_eur_per_kwh",
        min_value=0.0,
    )
    raw_annual_elec_cost = cfg.get("annual_electricity_cost_eur")
    if raw_annual_elec_cost is not None:
        annual_electricity_cost_eur = _validate_finite_float(
            raw_annual_elec_cost,
            "annual_electricity_cost_eur",
            min_value=0.0,
        )
    else:
        annual_electrolyser_elec_kwh = _validate_finite_float(
            cfg.get("annual_electrolyser_elec_kwh", 0.0),
            "annual_electrolyser_elec_kwh",
            min_value=0.0,
        )
        annual_electricity_cost_eur = annual_electrolyser_elec_kwh * elec_price

    annual_compression_elec_kwh = _validate_finite_float(
        cfg.get("annual_compression_elec_kwh", 0.0),
        "annual_compression_elec_kwh",
        min_value=0.0,
    )
    compression_elec_price = _validate_finite_float(
        cfg.get("compression_elec_price_eur_per_kwh", elec_price),
        "compression_elec_price_eur_per_kwh",
        min_value=0.0,
    )
    annual_water_consumed_l = _validate_finite_float(
        cfg.get("annual_water_consumed_l", 0.0),
        "annual_water_consumed_l",
        min_value=0.0,
    )
    water_price_eur_per_m3 = _validate_finite_float(
        cfg.get("water_price_eur_per_m3", _DEFAULT_WATER_PRICE_EUR_PER_M3),
        "water_price_eur_per_m3",
        min_value=0.0,
    )
    annual_compression_and_water_eur = math.fsum(
        [
            annual_compression_elec_kwh * compression_elec_price,
            (annual_water_consumed_l / 1000.0) * water_price_eur_per_m3,
        ]
    )

    annual_o2_kg = _validate_finite_float(
        cfg.get("annual_o2_byproduct_kg", 0.0),
        "annual_o2_byproduct_kg",
        min_value=0.0,
    )
    o2_credit_eur_per_kg = _validate_finite_float(
        cfg.get("o2_credit_eur_per_kg", 0.0),
        "o2_credit_eur_per_kg",
        min_value=0.0,
    )
    annual_heat_kwh = _validate_finite_float(
        cfg.get("annual_waste_heat_recovered_kwh", 0.0),
        "annual_waste_heat_recovered_kwh",
        min_value=0.0,
    )
    heat_credit_eur_per_kwh = _validate_finite_float(
        cfg.get("heat_credit_eur_per_kwh", 0.0),
        "heat_credit_eur_per_kwh",
        min_value=0.0,
    )
    annual_byproduct_credit_eur = math.fsum(
        [
            annual_o2_kg * o2_credit_eur_per_kg,
            annual_heat_kwh * heat_credit_eur_per_kwh,
        ]
    )

    discount_factors = [
        1.0 / ((1.0 + discount_rate) ** year)
        for year in range(1, project_lifetime_years + 1)
    ]
    pvaf = math.fsum(discount_factors)
    crf = 1.0 / pvaf
    pv_h2_kg = math.fsum(annual_h2_kg * df for df in discount_factors)

    # Discounted stack replacements strictly within project lifetime
    stack_replacement_years: list[float] = []
    if annual_operating_hours > 0.0 and electrolyser_capex_eur > 0.0:
        interval_years = stack_lifetime_hours / annual_operating_hours
        k = 1
        while True:
            t_replace = k * interval_years
            if t_replace >= project_lifetime_years - 1e-9:
                break
            stack_replacement_years.append(t_replace)
            k += 1

    single_replacement_eur = electrolyser_capex_eur * stack_replacement_fraction
    pv_stack_replacement_eur = math.fsum(
        single_replacement_eur / ((1.0 + discount_rate) ** t_rep)
        for t_rep in stack_replacement_years
    )
    pv_fixed_opex_eur = math.fsum(annual_fixed_opex_eur * df for df in discount_factors)
    pv_electricity_eur = math.fsum(
        annual_electricity_cost_eur * df for df in discount_factors
    )
    pv_compression_and_water_eur = math.fsum(
        annual_compression_and_water_eur * df for df in discount_factors
    )
    pv_byproduct_credit_eur = math.fsum(
        annual_byproduct_credit_eur * df for df in discount_factors
    )

    capex_eur_per_kg = total_capex_eur / pv_h2_kg
    stack_replacement_eur_per_kg = pv_stack_replacement_eur / pv_h2_kg
    fixed_opex_eur_per_kg = pv_fixed_opex_eur / pv_h2_kg
    electricity_eur_per_kg = pv_electricity_eur / pv_h2_kg
    compression_and_water_eur_per_kg = pv_compression_and_water_eur / pv_h2_kg
    byproduct_credit_eur_per_kg = pv_byproduct_credit_eur / pv_h2_kg

    gross_lcoh_eur_per_kg = math.fsum(
        [
            capex_eur_per_kg,
            stack_replacement_eur_per_kg,
            fixed_opex_eur_per_kg,
            electricity_eur_per_kg,
            compression_and_water_eur_per_kg,
        ]
    )
    net_lcoh_eur_per_kg = gross_lcoh_eur_per_kg - byproduct_credit_eur_per_kg

    pv_total_net_cost_eur = math.fsum(
        [
            total_capex_eur,
            pv_stack_replacement_eur,
            pv_fixed_opex_eur,
            pv_electricity_eur,
            pv_compression_and_water_eur,
            -pv_byproduct_credit_eur,
        ]
    )
    direct_net_lcoh = pv_total_net_cost_eur / pv_h2_kg
    lcoh_reconciled = _is_reconciled(net_lcoh_eur_per_kg, direct_net_lcoh)

    return {
        "project_lifetime_years": project_lifetime_years,
        "discount_rate": discount_rate,
        "pvaf": pvaf,
        "crf": crf,
        "annual_h2_produced_kg": annual_h2_kg,
        "pv_h2_kg": pv_h2_kg,
        "total_capex_eur": total_capex_eur,
        "pv_total_net_cost_eur": pv_total_net_cost_eur,
        "stack_replacement_count": len(stack_replacement_years),
        "stack_replacement_years": stack_replacement_years,
        "capex_eur_per_kg": capex_eur_per_kg,
        "stack_replacement_eur_per_kg": stack_replacement_eur_per_kg,
        "fixed_opex_eur_per_kg": fixed_opex_eur_per_kg,
        "electricity_eur_per_kg": electricity_eur_per_kg,
        "compression_and_water_eur_per_kg": compression_and_water_eur_per_kg,
        "byproduct_credit_eur_per_kg": byproduct_credit_eur_per_kg,
        "gross_lcoh_eur_per_kg": gross_lcoh_eur_per_kg,
        "net_lcoh_eur_per_kg": net_lcoh_eur_per_kg,
        "lcoh_reconciled": lcoh_reconciled,
    }


# ---------------------------------------------------------------------------
# 5. Unified End-to-End Orchestrator
# ---------------------------------------------------------------------------
def evaluate_hydrogen_value_chain(params: dict[str, Any]) -> dict[str, Any]:
    """Run the full green hydrogen value-chain evaluation end to end.

    Chains ``simulate_electrolyser_dispatch`` -> ``simulate_hydrogen_storage_chain``
    -> ``evaluate_rfnbo_compliance`` -> ``compute_lcoh`` and verifies conservation
    across all subsystems.

    Args:
        params: Input dictionary containing:
            - ``electrolyser`` (dict): Parameters for ``simulate_electrolyser_dispatch``.
            - ``storage`` (dict, optional): Overrides for ``simulate_hydrogen_storage_chain``.
            - ``rfnbo`` (dict, optional): Overrides for ``evaluate_rfnbo_compliance``.
              ``renewable_avail_kwh`` defaults to electrolyser ``available_power_kw * dt``.
            - ``economics`` (dict, optional): Overrides for ``compute_lcoh``.
            - ``annualize`` (bool, optional): Scale sub-annual horizon totals to 8,760h
              for LCOH calculation (default True; factor is 1.0 for 8,760h full-year).

    Returns:
        Dictionary containing ``electrolyser``, ``storage``, ``rfnbo``, ``lcoh``,
        ``annualization_factor``, ``summary``, and ``all_reconciled``.
    """
    cfg = _require_dict(params, "params")
    elec_cfg = _require_dict(cfg.get("electrolyser"), "electrolyser")
    storage_overrides = (
        {}
        if cfg.get("storage") is None
        else _require_dict(cfg.get("storage"), "storage")
    )
    rfnbo_overrides = (
        {} if cfg.get("rfnbo") is None else _require_dict(cfg.get("rfnbo"), "rfnbo")
    )
    econ_overrides = (
        {}
        if cfg.get("economics") is None
        else _require_dict(cfg.get("economics"), "economics")
    )
    annualize = _validate_bool(cfg.get("annualize", True), "annualize")

    electrolyser_res = simulate_electrolyser_dispatch(elec_cfg)
    tech = str(electrolyser_res["technology"])
    profile = ELECTROLYSER_PROFILES[tech]
    timestep_hours = float(electrolyser_res["timestep_hours"])
    steps = int(electrolyser_res["steps"])
    rated_kw = float(electrolyser_res["rated_capacity_kw"])

    storage_input: dict[str, Any] = {
        "outlet_pressure_bar": profile["outlet_pressure_bar"],
        "timestep_hours": timestep_hours,
        "electrolyser_sec_kwh_per_kg": (
            float(electrolyser_res["mean_sec_kwh_per_kg"])
            if float(electrolyser_res["mean_sec_kwh_per_kg"]) > 0.0
            else profile["nominal_sec_kwh_per_kg"]
        ),
        **storage_overrides,
        "h2_production_kg": electrolyser_res["h2_produced_kg_series"],
    }
    storage_res = simulate_hydrogen_storage_chain(storage_input)

    total_elec_series = [
        math.fsum([active_t, standby_t])
        for active_t, standby_t in zip(
            electrolyser_res["input_elec_kwh_series"],
            electrolyser_res["standby_kwh_series"],
        )
    ]
    default_ren_avail_kwh = [
        float(p_kw) * timestep_hours for p_kw in elec_cfg["available_power_kw"]
    ]
    rfnbo_input: dict[str, Any] = {
        "timestep_hours": timestep_hours,
        "renewable_avail_kwh": default_ren_avail_kwh,
        "compression_elec_kwh": storage_res["compression_elec_kwh"],
        **rfnbo_overrides,
        "electrolyser_elec_kwh": total_elec_series,
        "h2_produced_kg": electrolyser_res["h2_produced_kg_series"],
    }
    rfnbo_res = evaluate_rfnbo_compliance(rfnbo_input)

    horizon_hours = steps * timestep_hours
    annualization_factor = (HOURS_PER_YEAR / horizon_hours) if annualize else 1.0

    default_electrolyser_capex = rated_kw * profile["capex_eur_per_kw"]
    default_storage_capex = (
        float(storage_res["storage_capacity_kg"]) * _DEFAULT_STORAGE_CAPEX_EUR_PER_KG
    )
    default_compression_capex = (
        rated_kw * _DEFAULT_COMPRESSION_CAPEX_EUR_PER_KW_EQ
        if float(storage_res["compression_specific_kwh_per_kg"]) > 0.0
        else 0.0
    )
    fc_rated_for_capex = storage_overrides.get("fc_rated_power_kw")
    default_fc_capex = (
        float(fc_rated_for_capex) * _DEFAULT_FC_CAPEX_EUR_PER_KW
        if fc_rated_for_capex is not None
        else 0.0
    )

    lcoh_input: dict[str, Any] = {
        "electrolyser_capex_eur": default_electrolyser_capex,
        "compression_capex_eur": default_compression_capex,
        "storage_capex_eur": default_storage_capex,
        "fuel_cell_capex_eur": default_fc_capex,
        "fixed_opex_fraction": profile["fixed_opex_fraction"],
        "stack_lifetime_hours": profile["stack_lifetime_hours"],
        "stack_replacement_capex_fraction": profile["stack_replacement_capex_fraction"],
        "annual_h2_produced_kg": float(electrolyser_res["h2_produced_kg"])
        * annualization_factor,
        "annual_operating_hours": float(electrolyser_res["operating_hours"])
        * annualization_factor,
        "annual_electrolyser_elec_kwh": float(
            electrolyser_res["total_elec_consumed_kwh"]
        )
        * annualization_factor,
        "annual_compression_elec_kwh": float(storage_res["compression_elec_kwh"])
        * annualization_factor,
        "annual_water_consumed_l": float(electrolyser_res["water_consumed_l"])
        * annualization_factor,
        "annual_o2_byproduct_kg": float(electrolyser_res["o2_byproduct_kg"])
        * annualization_factor,
        "annual_waste_heat_recovered_kwh": math.fsum(
            [
                float(electrolyser_res["waste_heat_recovered_kwh"]),
                float(storage_res["fc_heat_out_kwh"]),
            ]
        )
        * annualization_factor,
        **econ_overrides,
    }
    lcoh_res = compute_lcoh(lcoh_input)

    all_reconciled = bool(
        electrolyser_res["energy_reconciled"]
        and storage_res["mass_reconciled"]
        and rfnbo_res["rfnbo_reconciled"]
        and lcoh_res["lcoh_reconciled"]
    )

    return {
        "electrolyser": electrolyser_res,
        "storage": storage_res,
        "rfnbo": rfnbo_res,
        "lcoh": lcoh_res,
        "annualization_factor": annualization_factor,
        "all_reconciled": all_reconciled,
        "summary": {
            "technology": tech,
            "h2_produced_kg": electrolyser_res["h2_produced_kg"],
            "h2_delivered_kg": storage_res["delivered_kg"],
            "rfnbo_compliant": rfnbo_res["rfnbo_compliant"],
            "rfnbo_share": rfnbo_res["rfnbo_share"],
            "ghg_intensity_kg_co2e_per_kg_h2": rfnbo_res[
                "ghg_intensity_kg_co2e_per_kg_h2"
            ],
            "net_lcoh_eur_per_kg": lcoh_res["net_lcoh_eur_per_kg"],
            "round_trip_efficiency": storage_res["round_trip_efficiency"],
            "all_reconciled": all_reconciled,
        },
    }
