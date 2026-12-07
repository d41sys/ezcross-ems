"""SAE J2601 Hydrogen Refueling Station Cascade Storage & Electrolyser Dispatch Engine.

Pure stdlib-only physics and exact convex optimization module for European AFIR Art. 6
(Regulation 2023/1804) hydrogen refueling stations (HRS) serving mixed 350-bar (H35)
and 700-bar (H70) heavy-duty truck, transit bus, and light-duty FCEV fleets.

Core capabilities:
1. Real-gas hydrogen thermodynamics (Abel-Noble EOS across 1-1000 bar, 220-360 K),
   multi-stage intercooled polytropic compression work, Joule-Thomson inversion heating,
   and SAE J2601 pre-cooling chiller demand with ambient-dependent Carnot-fraction COP.
2. Exact sequential LP -> MP -> HP pressure-equalization cascade dispensing with minimum
   pressure differential margins, per-bank mass conservation, dispenser throughput caps,
   priority bank refilling, and back-to-back queue adequacy metrics.
3. Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick with affine
   scale/shift renormalization and KKT dual-to-primal backtracking) scheduling on-site
   electrolyser production + cascade buffer charging across time-varying (including
   negative) spot prices, PV self-consumption, part-load efficiency bands, grid import
   caps, asymmetric charge/discharge efficiencies, and storage retention.
4. EU AFIR Art. 6 daily capacity adequacy, EU RFNBO carbon intensity compliance
   (3.38 kg CO2e/kg H2 threshold), detailed LCOH breakdown, and grid-only baseline delta.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Physical & Regulatory Constants
# ---------------------------------------------------------------------------

H2_MOLAR_MASS_KG_PER_MOL: float = 0.00201588
UNIVERSAL_GAS_CONSTANT_J_PER_MOL_K: float = 8.314462618
H2_GAS_CONSTANT_J_PER_KG_K: float = (
    UNIVERSAL_GAS_CONSTANT_J_PER_MOL_K / H2_MOLAR_MASS_KG_PER_MOL
)
# Abel-Noble co-volume parameter b for normal H2 (Chenoweth / Sandia).
# Gives Z(1 bar, 298.15 K) = 1.000625 and Z(700 bar, 298.15 K) = 1.4378.
H2_ABEL_NOBLE_COVOLUME_M3_PER_KG: float = 0.007691
H2_CP_J_PER_KG_K: float = 14_304.0
H2_CV_J_PER_KG_K: float = H2_CP_J_PER_KG_K - H2_GAS_CONSTANT_J_PER_KG_K
H2_GAMMA: float = H2_CP_J_PER_KG_K / H2_CV_J_PER_KG_K
H2_LHV_KWH_PER_KG: float = 33.33
H2_HHV_KWH_PER_KG: float = 39.41

PASCALS_PER_BAR: float = 100_000.0
JOULES_PER_KWH: float = 3_600_000.0
KELVIN_OFFSET: float = 273.15
HOURS_PER_YEAR: float = 8_760.0
HOURS_PER_DAY: float = 24.0

# Regulatory & SAE J2601 thresholds
AFIR_ART6_MIN_DAILY_CAPACITY_KG: float = 1_000.0
AFIR_ART6_REQUIRED_PRESSURE_BAR: float = 700.0
RFNBO_MAX_CARBON_INTENSITY_KG_CO2E_PER_KG_H2: float = 3.38
# 94 g CO2e/MJ fossil comparator * 120 MJ/kg H2 LHV = 11.28 kg CO2e/kg H2
RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2: float = 11.28
SAE_J2601_T40_PRECOOL_TEMP_C: float = -40.0
SAE_J2601_T20_PRECOOL_TEMP_C: float = -20.0

_VALID_PRESSURE_MIN_BAR: float = 0.0
_VALID_PRESSURE_MAX_BAR: float = 1_500.0
_VALID_TEMP_MIN_K: float = 150.0
_VALID_TEMP_MAX_K: float = 600.0
_RENORM_SCALE_MIN: float = 1e-6
_RENORM_SCALE_MAX: float = 1e6
_EPS_MASS: float = 1e-12
_EPS_WIDTH: float = 1e-12
_MIN_STEP_RETENTION: float = 1e-12


# ---------------------------------------------------------------------------
# Strict Input Validation Helpers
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
    """Validate that value is a finite real number (rejecting bool, NaN, ±Inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min:
            if val <= min_value:
                raise ValueError(f"{name} must be > {min_value}, got {val}")
        elif val < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {val}")
    if max_value is not None:
        if strict_max:
            if val >= max_value:
                raise ValueError(f"{name} must be < {max_value}, got {val}")
        elif val > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {val}")
    return val


def _require_positive_int(value: Any, name: str, *, min_value: int = 1) -> int:
    """Validate that value is an integer >= min_value (rejecting bool and float)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    return value


def _require_sequence_floats(
    value: Any,
    name: str,
    *,
    expected_length: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    allow_empty: bool = False,
) -> list[float]:
    """Validate and copy a sequence of finite floats without mutating caller input."""
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    result: list[float] = []
    for idx, item in enumerate(value):
        result.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
                strict_min=strict_min,
            )
        )
    if not allow_empty and len(result) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and len(result) != expected_length:
        raise ValueError(
            f"{name} length ({len(result)}) does not match expected length ({expected_length})"
        )
    return result


def _expand_scalar_or_series(
    value: Any,
    name: str,
    length: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> list[float]:
    """Accept either a scalar float or a length-matched sequence of floats."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _require_finite_float(
            value,
            name,
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
        )
        return [scalar] * length
    return _require_sequence_floats(
        value,
        name,
        expected_length=length,
        min_value=min_value,
        max_value=max_value,
        strict_min=strict_min,
    )


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    """Validate that value is a Mapping."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


# ---------------------------------------------------------------------------
# 1. Real-Gas Hydrogen Thermodynamics, Compression & SAE J2601 Pre-Cooling
# ---------------------------------------------------------------------------


def hydrogen_compressibility_z(pressure_bar: float, temperature_k: float) -> float:
    """Compute real-gas compressibility factor Z(P, T) for hydrogen via Abel-Noble EOS.

    Under the Abel-Noble equation of state ``P (v - b) = R_H2 * T``:
    ``Z(P, T) = 1 + (b * P) / (R_H2 * T)``.
    Accurate across 1-1000 bar and 220-360 K (e.g., Z(1 bar, 298.15 K) ~= 1.0006,
    Z(700 bar, 298.15 K) ~= 1.438), strictly positive and monotonic in P and T.
    """
    p_bar = _require_finite_float(
        pressure_bar,
        "pressure_bar",
        min_value=_VALID_PRESSURE_MIN_BAR,
        max_value=_VALID_PRESSURE_MAX_BAR,
    )
    t_k = _require_finite_float(
        temperature_k,
        "temperature_k",
        min_value=_VALID_TEMP_MIN_K,
        max_value=_VALID_TEMP_MAX_K,
    )
    p_pa = p_bar * PASCALS_PER_BAR
    return 1.0 + (H2_ABEL_NOBLE_COVOLUME_M3_PER_KG * p_pa) / (
        H2_GAS_CONSTANT_J_PER_KG_K * t_k
    )


def hydrogen_density_kg_per_m3(pressure_bar: float, temperature_k: float) -> float:
    """Compute real-gas hydrogen density rho(P, T) in kg/m^3 via Abel-Noble EOS.

    ``rho = P / (Z(P, T) * R_H2 * T) = P / (R_H2 * T + b * P)``.
    """
    p_bar = _require_finite_float(
        pressure_bar,
        "pressure_bar",
        min_value=_VALID_PRESSURE_MIN_BAR,
        max_value=_VALID_PRESSURE_MAX_BAR,
    )
    t_k = _require_finite_float(
        temperature_k,
        "temperature_k",
        min_value=_VALID_TEMP_MIN_K,
        max_value=_VALID_TEMP_MAX_K,
    )
    if p_bar == 0.0:
        return 0.0
    p_pa = p_bar * PASCALS_PER_BAR
    z = hydrogen_compressibility_z(p_bar, t_k)
    return p_pa / (z * H2_GAS_CONSTANT_J_PER_KG_K * t_k)


def hydrogen_pressure_bar(
    mass_kg: float,
    volume_m3: float,
    temperature_k: float,
) -> float:
    """Exact inverse of Abel-Noble EOS: vessel pressure (bar) from mass, volume, temp.

    ``P = (m * R_H2 * T) / (V - b * m)`` converted to bar.
    """
    m_kg = _require_finite_float(mass_kg, "mass_kg", min_value=0.0)
    v_m3 = _require_finite_float(volume_m3, "volume_m3", min_value=0.0, strict_min=True)
    t_k = _require_finite_float(
        temperature_k,
        "temperature_k",
        min_value=_VALID_TEMP_MIN_K,
        max_value=_VALID_TEMP_MAX_K,
    )
    free_volume = v_m3 - H2_ABEL_NOBLE_COVOLUME_M3_PER_KG * m_kg
    if free_volume <= 0.0:
        raise ValueError(
            "mass_kg exceeds physical excluded-volume packing limit V / b for vessel"
        )
    p_pa = (m_kg * H2_GAS_CONSTANT_J_PER_KG_K * t_k) / free_volume
    return p_pa / PASCALS_PER_BAR


def hydrogen_joule_thomson_delta_t_k(p_in_bar: float, p_out_bar: float) -> float:
    """Compute isenthalpic Joule-Thomson temperature rise (K) during H2 throttling.

    Because hydrogen's inversion temperature (~202 K) lies below ambient refueling
    temperatures, throttling from higher pressure ``p_in_bar`` to lower ``p_out_bar``
    produces positive heating: ``delta_T = (b / c_p) * (P_in - P_out)``.
    """
    p_in = _require_finite_float(
        p_in_bar,
        "p_in_bar",
        min_value=_VALID_PRESSURE_MIN_BAR,
        max_value=_VALID_PRESSURE_MAX_BAR,
    )
    p_out = _require_finite_float(
        p_out_bar,
        "p_out_bar",
        min_value=_VALID_PRESSURE_MIN_BAR,
        max_value=_VALID_PRESSURE_MAX_BAR,
    )
    if p_out > p_in:
        raise ValueError(
            f"p_out_bar ({p_out}) must be <= p_in_bar ({p_in}) for throttling expansion"
        )
    delta_p_pa = (p_in - p_out) * PASCALS_PER_BAR
    return (H2_ABEL_NOBLE_COVOLUME_M3_PER_KG * delta_p_pa) / H2_CP_J_PER_KG_K


def compute_compression_work_kwh_per_kg(
    p_in_bar: float,
    p_out_bar: float,
    *,
    inlet_temp_k: float = 298.15,
    stages: int = 3,
    isentropic_efficiency: float = 0.75,
    mechanical_efficiency: float = 0.92,
    intercooler_outlet_temp_k: float | None = None,
) -> dict[str, float]:
    """Compute multi-stage intercooled real-gas hydrogen compression specific work.

    Uses equal pressure ratio per stage ``r = (P_out / P_in)^(1 / N)``, real-gas
    stage-average compressibility ``Z_avg = 0.5 * (Z(P_{s-1}, T_in) + Z(P_s, T_out))``,
    isentropic efficiency ``eta_is``, interstage cooling back to
    ``intercooler_outlet_temp_k`` (defaulting to ``inlet_temp_k``), and combined
    mechanical/motor efficiency ``eta_mech``.
    """
    p_in = _require_finite_float(
        p_in_bar,
        "p_in_bar",
        min_value=0.0,
        max_value=_VALID_PRESSURE_MAX_BAR,
        strict_min=True,
    )
    p_out = _require_finite_float(
        p_out_bar,
        "p_out_bar",
        min_value=0.0,
        max_value=_VALID_PRESSURE_MAX_BAR,
        strict_min=True,
    )
    if p_out < p_in:
        raise ValueError(f"p_out_bar ({p_out}) must be >= p_in_bar ({p_in})")
    t_in = _require_finite_float(
        inlet_temp_k,
        "inlet_temp_k",
        min_value=_VALID_TEMP_MIN_K,
        max_value=_VALID_TEMP_MAX_K,
    )
    n_stages = _require_positive_int(stages, "stages", min_value=1)
    eta_is = _require_finite_float(
        isentropic_efficiency,
        "isentropic_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_mech = _require_finite_float(
        mechanical_efficiency,
        "mechanical_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    t_inter = (
        t_in
        if intercooler_outlet_temp_k is None
        else _require_finite_float(
            intercooler_outlet_temp_k,
            "intercooler_outlet_temp_k",
            min_value=_VALID_TEMP_MIN_K,
            max_value=_VALID_TEMP_MAX_K,
        )
    )

    if p_out == p_in:
        z0 = hydrogen_compressibility_z(p_in, t_in)
        return {
            "specific_electrical_work_kwh_per_kg": 0.0,
            "specific_shaft_work_kwh_per_kg": 0.0,
            "pressure_ratio_per_stage": 1.0,
            "average_compressibility_z": z0,
            "max_stage_discharge_temp_k": t_in,
            "intercooling_heat_rejected_kwh_per_kg": 0.0,
        }

    stage_ratio = (p_out / p_in) ** (1.0 / n_stages)
    gamma_exp = (H2_GAMMA - 1.0) / H2_GAMMA
    gamma_factor = H2_GAMMA / (H2_GAMMA - 1.0)
    ratio_term = (stage_ratio**gamma_exp) - 1.0

    stage_shaft_j: list[float] = []
    stage_z_avg: list[float] = []
    intercool_j: list[float] = []
    max_discharge_t_k = t_in

    p_curr = p_in
    for stage_idx in range(n_stages):
        t_stage_in = t_in if stage_idx == 0 else t_inter
        p_next = p_out if stage_idx == n_stages - 1 else p_curr * stage_ratio
        t_is_out = t_stage_in * (stage_ratio**gamma_exp)
        t_act_out = t_stage_in + (t_is_out - t_stage_in) / eta_is
        if t_act_out > max_discharge_t_k:
            max_discharge_t_k = t_act_out

        z_in = hydrogen_compressibility_z(p_curr, t_stage_in)
        # Clamp temperature passed into EOS correlation for extreme single-stage jumps
        t_eos_out = min(t_act_out, _VALID_TEMP_MAX_K)
        z_out = hydrogen_compressibility_z(p_next, t_eos_out)
        z_avg = 0.5 * (z_in + z_out)
        stage_z_avg.append(z_avg)

        w_shaft_j = (
            z_avg * H2_GAS_CONSTANT_J_PER_KG_K * t_stage_in * gamma_factor * ratio_term
        ) / eta_is
        stage_shaft_j.append(w_shaft_j)

        if stage_idx < n_stages - 1 and t_act_out > t_inter:
            intercool_j.append(H2_CP_J_PER_KG_K * (t_act_out - t_inter))

        p_curr = p_next

    total_shaft_j = math.fsum(stage_shaft_j)
    shaft_kwh_per_kg = total_shaft_j / JOULES_PER_KWH
    electrical_kwh_per_kg = shaft_kwh_per_kg / eta_mech
    intercool_kwh_per_kg = math.fsum(intercool_j) / JOULES_PER_KWH

    return {
        "specific_electrical_work_kwh_per_kg": electrical_kwh_per_kg,
        "specific_shaft_work_kwh_per_kg": shaft_kwh_per_kg,
        "pressure_ratio_per_stage": stage_ratio,
        "average_compressibility_z": math.fsum(stage_z_avg) / n_stages,
        "max_stage_discharge_temp_k": max_discharge_t_k,
        "intercooling_heat_rejected_kwh_per_kg": intercool_kwh_per_kg,
    }


def compute_precooling_energy_kwh_per_kg(
    p_bank_bar: float,
    p_nozzle_bar: float,
    *,
    ambient_temp_c: float = 20.0,
    precool_temp_c: float | None = SAE_J2601_T40_PRECOOL_TEMP_C,
    carnot_efficiency_fraction: float = 0.35,
    evaporator_approach_k: float = 5.0,
    condenser_approach_k: float = 10.0,
    min_cop: float = 0.4,
    max_cop: float = 6.0,
) -> dict[str, float]:
    """Compute SAE J2601 pre-cooling chiller thermal and electrical demand per kg H2.

    Steady-flow enthalpy change under Abel-Noble EOS from cascade bank state
    ``(P_bank, T_amb)`` to dispenser nozzle state ``(P_nozzle, T_precool)``:
        ``q_total = c_p * (T_amb - T_precool) + b * max(0, P_bank - P_nozzle)``
    capturing both sensible cooling and Joule-Thomson inversion heating.
    When ``precool_temp_c`` is ``None`` (uncooled ambient dispensing), returns zero
    electrical chiller demand while still reporting JT heating delta-T.
    """
    p_bank = _require_finite_float(
        p_bank_bar,
        "p_bank_bar",
        min_value=_VALID_PRESSURE_MIN_BAR,
        max_value=_VALID_PRESSURE_MAX_BAR,
    )
    p_nozzle = _require_finite_float(
        p_nozzle_bar,
        "p_nozzle_bar",
        min_value=_VALID_PRESSURE_MIN_BAR,
        max_value=_VALID_PRESSURE_MAX_BAR,
    )
    t_amb_c = _require_finite_float(
        ambient_temp_c, "ambient_temp_c", min_value=-60.0, max_value=65.0
    )
    eta_carnot = _require_finite_float(
        carnot_efficiency_fraction,
        "carnot_efficiency_fraction",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    dt_evap = _require_finite_float(
        evaporator_approach_k, "evaporator_approach_k", min_value=0.0, max_value=30.0
    )
    dt_cond = _require_finite_float(
        condenser_approach_k, "condenser_approach_k", min_value=0.0, max_value=40.0
    )
    cop_lo = _require_finite_float(min_cop, "min_cop", min_value=0.0, strict_min=True)
    cop_hi = _require_finite_float(max_cop, "max_cop", min_value=cop_lo)

    p_drop_bar = max(0.0, p_bank - p_nozzle)
    jt_delta_t_k = hydrogen_joule_thomson_delta_t_k(p_nozzle + p_drop_bar, p_nozzle)
    jt_enthalpy_j_per_kg = H2_CP_J_PER_KG_K * jt_delta_t_k

    if precool_temp_c is None:
        return {
            "sensible_cooling_kwh_th_per_kg": 0.0,
            "jt_heating_kwh_th_per_kg": jt_enthalpy_j_per_kg / JOULES_PER_KWH,
            "total_cooling_kwh_th_per_kg": 0.0,
            "chiller_cop": 0.0,
            "electrical_energy_kwh_per_kg": 0.0,
            "jt_temperature_rise_k": jt_delta_t_k,
        }

    t_precool_c = _require_finite_float(
        precool_temp_c, "precool_temp_c", min_value=-50.0, max_value=40.0
    )
    t_amb_k = t_amb_c + KELVIN_OFFSET
    t_precool_k = t_precool_c + KELVIN_OFFSET

    sensible_j_per_kg = H2_CP_J_PER_KG_K * (t_amb_k - t_precool_k)
    total_j_per_kg = max(0.0, sensible_j_per_kg + jt_enthalpy_j_per_kg)

    t_evap_k = max(150.0, t_precool_k - dt_evap)
    t_cond_k = t_amb_k + dt_cond
    lift_k = t_cond_k - t_evap_k
    if lift_k <= 1.0:
        cop = cop_hi
    else:
        raw_cop = eta_carnot * (t_evap_k / lift_k)
        cop = min(cop_hi, max(cop_lo, raw_cop))

    total_kwh_th = total_j_per_kg / JOULES_PER_KWH
    electrical_kwh = total_kwh_th / cop if total_kwh_th > 0.0 else 0.0

    return {
        "sensible_cooling_kwh_th_per_kg": max(0.0, sensible_j_per_kg) / JOULES_PER_KWH,
        "jt_heating_kwh_th_per_kg": jt_enthalpy_j_per_kg / JOULES_PER_KWH,
        "total_cooling_kwh_th_per_kg": total_kwh_th,
        "chiller_cop": cop,
        "electrical_energy_kwh_per_kg": electrical_kwh,
        "jt_temperature_rise_k": jt_delta_t_k,
    }


# ---------------------------------------------------------------------------
# 2. Multi-Bank Cascade Storage & Sequential Dispensing (LP -> MP -> HP)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _CascadeBankSpec:
    name: str
    min_pressure_bar: float
    max_pressure_bar: float
    volume_m3: float
    min_mass_kg: float
    max_mass_kg: float
    usable_mass_kg: float
    initial_mass_kg: float
    compression_stages: int


def _parse_cascade_banks(
    raw_banks: Any,
    tank_temp_k: float,
    electrolyser_outlet_pressure_bar: float,
) -> list[_CascadeBankSpec]:
    """Validate and parse ordered cascade banks (LP -> MP -> HP)."""
    if raw_banks is None:
        raw_list: Sequence[Mapping[str, Any]] = [
            {
                "name": "lp",
                "min_pressure_bar": 50.0,
                "max_pressure_bar": 300.0,
                "volume_m3": 20.0,
                "initial_fill_fraction": 0.6,
                "compression_stages": 2,
            },
            {
                "name": "mp",
                "min_pressure_bar": 100.0,
                "max_pressure_bar": 500.0,
                "volume_m3": 14.0,
                "initial_fill_fraction": 0.6,
                "compression_stages": 3,
            },
            {
                "name": "hp",
                "min_pressure_bar": 200.0,
                "max_pressure_bar": 900.0,
                "volume_m3": 10.0,
                "initial_fill_fraction": 0.7,
                "compression_stages": 4,
            },
        ]
    else:
        if isinstance(raw_banks, (str, bytes, Mapping)) or not isinstance(
            raw_banks, Sequence
        ):
            raise ValueError("cascade_banks must be a non-empty sequence of mappings")
        if len(raw_banks) == 0:
            raise ValueError("cascade_banks must contain at least one bank")
        raw_list = [
            _require_mapping(b, f"cascade_banks[{i}]") for i, b in enumerate(raw_banks)
        ]

    banks: list[_CascadeBankSpec] = []
    seen_names: set[str] = set()
    prev_max_p = -1.0

    for idx, b in enumerate(raw_list):
        name_raw = b.get("name", f"bank_{idx}")
        if not isinstance(name_raw, str) or not name_raw.strip():
            raise ValueError(f"cascade_banks[{idx}].name must be a non-empty string")
        name = name_raw.strip()
        if name in seen_names:
            raise ValueError(f"Duplicate cascade bank name: {name!r}")
        seen_names.add(name)

        p_min = _require_finite_float(
            b.get("min_pressure_bar"),
            f"cascade_banks[{idx}].min_pressure_bar",
            min_value=0.0,
            max_value=_VALID_PRESSURE_MAX_BAR,
            strict_min=True,
        )
        p_max = _require_finite_float(
            b.get("max_pressure_bar"),
            f"cascade_banks[{idx}].max_pressure_bar",
            min_value=p_min,
            max_value=_VALID_PRESSURE_MAX_BAR,
            strict_min=True,
        )
        if p_max <= prev_max_p:
            raise ValueError(
                f"cascade_banks must be strictly ordered by ascending max_pressure_bar "
                f"(bank {name!r} has {p_max} bar <= previous {prev_max_p} bar)"
            )
        if p_max < electrolyser_outlet_pressure_bar:
            raise ValueError(
                f"cascade_banks[{idx}].max_pressure_bar ({p_max}) must be >= "
                f"electrolyser_outlet_pressure_bar ({electrolyser_outlet_pressure_bar})"
            )
        prev_max_p = p_max

        rho_min = hydrogen_density_kg_per_m3(p_min, tank_temp_k)
        rho_max = hydrogen_density_kg_per_m3(p_max, tank_temp_k)

        if "volume_m3" in b and b["volume_m3"] is not None:
            volume_m3 = _require_finite_float(
                b["volume_m3"],
                f"cascade_banks[{idx}].volume_m3",
                min_value=0.0,
                strict_min=True,
            )
        elif "usable_capacity_kg" in b and b["usable_capacity_kg"] is not None:
            usable_cap = _require_finite_float(
                b["usable_capacity_kg"],
                f"cascade_banks[{idx}].usable_capacity_kg",
                min_value=0.0,
                strict_min=True,
            )
            volume_m3 = usable_cap / (rho_max - rho_min)
        else:
            raise ValueError(
                f"cascade_banks[{idx}] must specify either volume_m3 or usable_capacity_kg"
            )

        min_mass = volume_m3 * rho_min
        max_mass = volume_m3 * rho_max
        usable_mass = max_mass - min_mass

        if "initial_pressure_bar" in b and b["initial_pressure_bar"] is not None:
            p_init = _require_finite_float(
                b["initial_pressure_bar"],
                f"cascade_banks[{idx}].initial_pressure_bar",
                min_value=p_min,
                max_value=p_max,
            )
            init_mass = volume_m3 * hydrogen_density_kg_per_m3(p_init, tank_temp_k)
        else:
            fill_frac = _require_finite_float(
                b.get("initial_fill_fraction", 0.5),
                f"cascade_banks[{idx}].initial_fill_fraction",
                min_value=0.0,
                max_value=1.0,
            )
            init_mass = min_mass + fill_frac * usable_mass

        default_stages = 2 if p_max <= 350.0 else (3 if p_max <= 600.0 else 4)
        stages = _require_positive_int(
            b.get("compression_stages", default_stages),
            f"cascade_banks[{idx}].compression_stages",
            min_value=1,
        )

        banks.append(
            _CascadeBankSpec(
                name=name,
                min_pressure_bar=p_min,
                max_pressure_bar=p_max,
                volume_m3=volume_m3,
                min_mass_kg=min_mass,
                max_mass_kg=max_mass,
                usable_mass_kg=usable_mass,
                initial_mass_kg=init_mass,
                compression_stages=stages,
            )
        )

    return banks


def _equalization_transfer_kg(
    *,
    bank_mass_kg: float,
    bank_min_mass_kg: float,
    bank_volume_m3: float,
    bank_temp_k: float,
    veh_mass_kg: float,
    veh_target_mass_kg: float,
    veh_volume_m3: float,
    veh_temp_k: float,
    delta_p_min_bar: float,
    discharge_efficiency: float,
) -> float:
    """Compute exact vehicle-delivered H2 mass (kg) from one bank via Abel-Noble equalization.

    Transferring ``x`` kg into the vehicle consumes ``x / eta_dis`` kg from the bank.
    Stops at the earliest of:
    1. Vehicle reaches ``veh_target_mass_kg``,
    2. Bank reaches ``bank_min_mass_kg``,
    3. ``P_bank(m_bank - x / eta_dis) - P_veh(m_veh + x) == delta_p_min_bar``.
    """
    max_veh_need = veh_target_mass_kg - veh_mass_kg
    max_bank_avail = (bank_mass_kg - bank_min_mass_kg) * discharge_efficiency
    x_hi = min(max_veh_need, max_bank_avail)
    if x_hi <= _EPS_MASS:
        return 0.0

    b_cov = H2_ABEL_NOBLE_COVOLUME_M3_PER_KG
    rt_bank = H2_GAS_CONSTANT_J_PER_KG_K * bank_temp_k
    rt_veh = H2_GAS_CONSTANT_J_PER_KG_K * veh_temp_k
    inv_eta = 1.0 / discharge_efficiency
    inv_pa_per_bar = 1.0 / PASCALS_PER_BAR

    def _pressure_margin(x: float) -> float:
        m_b = bank_mass_kg - x * inv_eta
        m_v = veh_mass_kg + x
        p_b = (m_b * rt_bank) / (bank_volume_m3 - b_cov * m_b) * inv_pa_per_bar
        p_v = (m_v * rt_veh) / (veh_volume_m3 - b_cov * m_v) * inv_pa_per_bar
        return p_b - p_v - delta_p_min_bar

    if _pressure_margin(0.0) <= 0.0:
        return 0.0
    if _pressure_margin(x_hi) >= 0.0:
        return x_hi

    # Strictly monotonically decreasing on [0, x_hi]: bracketed Newton-bisection.
    lo = 0.0
    hi = x_hi
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        val = _pressure_margin(mid)
        if abs(val) <= 1e-10 or (hi - lo) <= 1e-13 * max(1.0, x_hi):
            return mid
        if val > 0.0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def simulate_cascade_dispensing(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate sequential LP -> MP -> HP cascade dispensing and priority bank refilling.

    Inputs (all validated, caller dict never mutated):
    - ``h35_demand_kg``: sequence of 350-bar fleet demand (kg) per step
    - ``h70_demand_kg``: sequence of 700-bar fleet demand (kg) per step
    - ``h2_supply_kg``: sequence of electrolyser H2 production (kg) per step
    - ``dt_hours``: scalar or sequence of step durations in hours (default 1.0)
    - ``cascade_banks``: optional ordered list of LP/MP/HP bank specs
    - ``ambient_temp_c``: scalar or sequence of ambient temperatures (default 20.0 C)
    - ``tank_temp_c``: storage vessel temperature (default 25.0 C)
    - ``delta_p_min_bar``: minimum bank-to-vehicle pressure differential (default 20.0 bar)
    - ``h35_initial_pressure_bar`` / ``h35_target_pressure_bar`` (default 50 / 350 bar)
    - ``h70_initial_pressure_bar`` / ``h70_target_pressure_bar`` (default 100 / 700 bar)
    - ``h35_precool_temp_c`` (default -20.0 C, or None for ambient dispensing)
    - ``h70_precool_temp_c`` (default -40.0 C per SAE J2601 T40)
    - ``h35_dispenser_capacity_kg_per_h`` / ``h70_dispenser_capacity_kg_per_h``
    - ``precooler_standby_power_kw``: continuous pre-cooler standby parasitic (default 4.0 kW)
    - ``electrolyser_outlet_pressure_bar`` (default 30.0 bar)
    - ``compressor_isentropic_efficiency`` (default 0.75)
    - ``compressor_mechanical_efficiency`` (default 0.92)
    - ``charge_efficiency`` / ``discharge_efficiency`` (defaults 1.0 / 1.0)
    - ``storage_retention_per_hour`` (default 1.0)
    - ``refill_priority``: ``"hp_first"`` (default, protects H70 back-to-back readiness)
      or ``"lp_first"``
    """
    cfg = _require_mapping(params, "params")

    h35_raw = cfg.get("h35_demand_kg")
    h70_raw = cfg.get("h70_demand_kg")
    if h35_raw is None and h70_raw is None:
        raise ValueError(
            "At least one of h35_demand_kg or h70_demand_kg must be provided"
        )

    if h70_raw is not None:
        h70_demand = _require_sequence_floats(h70_raw, "h70_demand_kg", min_value=0.0)
        n_steps = len(h70_demand)
        h35_demand = (
            [0.0] * n_steps
            if h35_raw is None
            else _require_sequence_floats(
                h35_raw, "h35_demand_kg", expected_length=n_steps, min_value=0.0
            )
        )
    else:
        h35_demand = _require_sequence_floats(h35_raw, "h35_demand_kg", min_value=0.0)
        n_steps = len(h35_demand)
        h70_demand = [0.0] * n_steps

    h2_supply = _require_sequence_floats(
        cfg.get("h2_supply_kg", [0.0] * n_steps),
        "h2_supply_kg",
        expected_length=n_steps,
        min_value=0.0,
    )
    dt_series = _expand_scalar_or_series(
        cfg.get("dt_hours", 1.0), "dt_hours", n_steps, min_value=0.0, strict_min=True
    )
    amb_series = _expand_scalar_or_series(
        cfg.get("ambient_temp_c", 20.0),
        "ambient_temp_c",
        n_steps,
        min_value=-60.0,
        max_value=65.0,
    )

    tank_temp_c = _require_finite_float(
        cfg.get("tank_temp_c", 25.0), "tank_temp_c", min_value=-40.0, max_value=65.0
    )
    tank_temp_k = tank_temp_c + KELVIN_OFFSET
    delta_p_min = _require_finite_float(
        cfg.get("delta_p_min_bar", 20.0),
        "delta_p_min_bar",
        min_value=0.0,
        max_value=200.0,
    )
    el_out_p = _require_finite_float(
        cfg.get("electrolyser_outlet_pressure_bar", 30.0),
        "electrolyser_outlet_pressure_bar",
        min_value=1.0,
        max_value=200.0,
    )
    eta_is = _require_finite_float(
        cfg.get("compressor_isentropic_efficiency", 0.75),
        "compressor_isentropic_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_mech = _require_finite_float(
        cfg.get("compressor_mechanical_efficiency", 0.92),
        "compressor_mechanical_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_chg = _require_finite_float(
        cfg.get("charge_efficiency", 1.0),
        "charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_dis = _require_finite_float(
        cfg.get("discharge_efficiency", 1.0),
        "discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    retention_per_h = _require_finite_float(
        cfg.get("storage_retention_per_hour", 1.0),
        "storage_retention_per_hour",
        min_value=0.9,
        max_value=1.0,
    )

    h35_p_init = _require_finite_float(
        cfg.get("h35_initial_pressure_bar", 50.0),
        "h35_initial_pressure_bar",
        min_value=1.0,
        max_value=340.0,
    )
    h35_p_target = _require_finite_float(
        cfg.get("h35_target_pressure_bar", 350.0),
        "h35_target_pressure_bar",
        min_value=h35_p_init,
        max_value=700.0,
        strict_min=True,
    )
    h70_p_init = _require_finite_float(
        cfg.get("h70_initial_pressure_bar", 100.0),
        "h70_initial_pressure_bar",
        min_value=1.0,
        max_value=690.0,
    )
    h70_p_target = _require_finite_float(
        cfg.get("h70_target_pressure_bar", 700.0),
        "h70_target_pressure_bar",
        min_value=h70_p_init,
        max_value=1000.0,
        strict_min=True,
    )

    h35_precool_raw = cfg.get("h35_precool_temp_c", SAE_J2601_T20_PRECOOL_TEMP_C)
    h35_precool_c: float | None = (
        None
        if h35_precool_raw is None
        else _require_finite_float(
            h35_precool_raw, "h35_precool_temp_c", min_value=-50.0, max_value=40.0
        )
    )
    h70_precool_raw = cfg.get("h70_precool_temp_c", SAE_J2601_T40_PRECOOL_TEMP_C)
    h70_precool_c: float | None = (
        None
        if h70_precool_raw is None
        else _require_finite_float(
            h70_precool_raw, "h70_precool_temp_c", min_value=-50.0, max_value=40.0
        )
    )
    carnot_frac = _require_finite_float(
        cfg.get("chiller_carnot_efficiency", 0.35),
        "chiller_carnot_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    standby_kw = _require_finite_float(
        cfg.get("precooler_standby_power_kw", 4.0),
        "precooler_standby_power_kw",
        min_value=0.0,
    )

    h35_cap_kg_h = _require_finite_float(
        cfg.get("h35_dispenser_capacity_kg_per_h", 120.0),
        "h35_dispenser_capacity_kg_per_h",
        min_value=0.0,
    )
    h70_cap_kg_h = _require_finite_float(
        cfg.get("h70_dispenser_capacity_kg_per_h", 120.0),
        "h70_dispenser_capacity_kg_per_h",
        min_value=0.0,
    )

    refill_priority = cfg.get("refill_priority", "hp_first")
    if refill_priority not in ("hp_first", "lp_first"):
        raise ValueError("refill_priority must be 'hp_first' or 'lp_first'")

    banks = _parse_cascade_banks(cfg.get("cascade_banks"), tank_temp_k, el_out_p)
    n_banks = len(banks)

    # Precompute bank-level compression specific work (electrolyser outlet -> bank max P)
    bank_comp_sec: list[float] = []
    for bank in banks:
        comp_info = compute_compression_work_kwh_per_kg(
            el_out_p,
            bank.max_pressure_bar,
            inlet_temp_k=tank_temp_k,
            stages=bank.compression_stages,
            isentropic_efficiency=eta_is,
            mechanical_efficiency=eta_mech,
        )
        bank_comp_sec.append(comp_info["specific_electrical_work_kwh_per_kg"])

    bank_masses: list[float] = [b.initial_mass_kg for b in banks]
    initial_total_mass_kg = math.fsum(bank_masses)
    bank_mass_series: dict[str, list[float]] = {
        b.name: [b.initial_mass_kg] for b in banks
    }
    bank_pressure_series: dict[str, list[float]] = {
        b.name: [hydrogen_pressure_bar(b.initial_mass_kg, b.volume_m3, tank_temp_k)]
        for b in banks
    }
    bank_dispensed_totals: dict[str, list[float]] = {b.name: [] for b in banks}
    bank_refilled_totals: dict[str, list[float]] = {b.name: [] for b in banks}

    dispensed_h35: list[float] = []
    dispensed_h70: list[float] = []
    unserved_h35: list[float] = []
    unserved_h70: list[float] = []
    curtailed_supply: list[float] = []
    retention_loss_series: list[float] = []
    compression_kwh_series: list[float] = []
    precooling_kwh_series: list[float] = []
    precooler_standby_kwh_series: list[float] = []
    h35_util_series: list[float] = []
    h70_util_series: list[float] = []

    rho_h35_init = hydrogen_density_kg_per_m3(h35_p_init, tank_temp_k)
    rho_h35_target = hydrogen_density_kg_per_m3(h35_p_target, tank_temp_k)
    rho_h70_init = hydrogen_density_kg_per_m3(h70_p_init, tank_temp_k)
    rho_h70_target = hydrogen_density_kg_per_m3(h70_p_target, tank_temp_k)

    active_demand_steps = 0
    fully_served_steps = 0
    hp_ready_steps = 0
    refill_order = (
        list(range(n_banks - 1, -1, -1))
        if refill_priority == "hp_first"
        else list(range(n_banks))
    )

    def _dispense_class(
        demand_kg: float,
        cap_kg: float,
        rho_init: float,
        rho_target: float,
        p_target: float,
        precool_c: float | None,
        amb_c: float,
    ) -> tuple[float, float, float]:
        """Execute sequential LP -> MP -> HP cascade dispensing for one pressure class."""
        if demand_kg <= _EPS_MASS:
            return 0.0, 0.0, 0.0
        req_kg = min(demand_kg, cap_kg)
        if req_kg <= _EPS_MASS:
            return 0.0, demand_kg, 0.0

        veh_vol = req_kg / (rho_target - rho_init)
        veh_mass = veh_vol * rho_init
        veh_target_mass = veh_mass + req_kg
        delivered_parts: list[float] = []
        precool_kwh_parts: list[float] = []

        for b_idx, bank in enumerate(banks):
            if veh_target_mass - veh_mass <= _EPS_MASS:
                break
            p_b_before = hydrogen_pressure_bar(
                bank_masses[b_idx], bank.volume_m3, tank_temp_k
            )
            delta_m = _equalization_transfer_kg(
                bank_mass_kg=bank_masses[b_idx],
                bank_min_mass_kg=bank.min_mass_kg,
                bank_volume_m3=bank.volume_m3,
                bank_temp_k=tank_temp_k,
                veh_mass_kg=veh_mass,
                veh_target_mass_kg=veh_target_mass,
                veh_volume_m3=veh_vol,
                veh_temp_k=tank_temp_k,
                delta_p_min_bar=delta_p_min,
                discharge_efficiency=eta_dis,
            )
            if delta_m <= _EPS_MASS:
                continue
            p_v_before = hydrogen_pressure_bar(veh_mass, veh_vol, tank_temp_k)
            bank_masses[b_idx] -= delta_m / eta_dis
            veh_mass += delta_m
            p_b_after = hydrogen_pressure_bar(
                bank_masses[b_idx], bank.volume_m3, tank_temp_k
            )
            p_v_after = hydrogen_pressure_bar(veh_mass, veh_vol, tank_temp_k)
            delivered_parts.append(delta_m)
            bank_dispensed_totals[bank.name].append(delta_m)

            p_b_avg = 0.5 * (p_b_before + p_b_after)
            p_nozzle_avg = 0.5 * (p_v_before + p_v_after)
            pc = compute_precooling_energy_kwh_per_kg(
                p_b_avg,
                p_nozzle_avg,
                ambient_temp_c=amb_c,
                precool_temp_c=precool_c,
                carnot_efficiency_fraction=carnot_frac,
            )
            precool_kwh_parts.append(delta_m * pc["electrical_energy_kwh_per_kg"])

        delivered = math.fsum(delivered_parts)
        unserved = max(0.0, demand_kg - delivered)
        return delivered, unserved, math.fsum(precool_kwh_parts)

    for t in range(n_steps):
        dt = dt_series[t]
        amb_c = amb_series[t]

        # 1. Per-step storage retention (bleed/permeation above cushion floor)
        step_ret_loss_parts: list[float] = []
        if retention_per_h < 1.0:
            gamma_t = retention_per_h**dt
            for b_idx, bank in enumerate(banks):
                usable_now = max(0.0, bank_masses[b_idx] - bank.min_mass_kg)
                loss = usable_now * (1.0 - gamma_t)
                bank_masses[b_idx] -= loss
                step_ret_loss_parts.append(loss)
        retention_loss_series.append(math.fsum(step_ret_loss_parts))

        # 2. Priority refill into cascade banks (available for this step's fills)
        incoming_usable = h2_supply[t] * eta_chg
        rem_supply = incoming_usable
        step_comp_parts: list[float] = []
        for b_idx in refill_order:
            if rem_supply <= _EPS_MASS:
                break
            bank = banks[b_idx]
            headroom = max(0.0, bank.max_mass_kg - bank_masses[b_idx])
            added = min(rem_supply, headroom)
            if added > _EPS_MASS:
                bank_masses[b_idx] += added
                rem_supply -= added
                bank_refilled_totals[bank.name].append(added)
                # Compression energy billed on gross gas entering compressor (added / eta_chg)
                step_comp_parts.append((added / eta_chg) * bank_comp_sec[b_idx])
        curtailed_supply.append(rem_supply)
        compression_kwh_series.append(math.fsum(step_comp_parts))

        # 3. Sequential cascade dispensing: H35 first (draws LP/MP), then H70 (LP/MP/HP)
        h35_cap = h35_cap_kg_h * dt
        h70_cap = h70_cap_kg_h * dt
        d35, u35, pc35 = _dispense_class(
            h35_demand[t],
            h35_cap,
            rho_h35_init,
            rho_h35_target,
            h35_p_target,
            h35_precool_c,
            amb_c,
        )
        d70, u70, pc70 = _dispense_class(
            h70_demand[t],
            h70_cap,
            rho_h70_init,
            rho_h70_target,
            h70_p_target,
            h70_precool_c,
            amb_c,
        )

        dispensed_h35.append(d35)
        dispensed_h70.append(d70)
        unserved_h35.append(u35)
        unserved_h70.append(u70)

        standby_kwh = standby_kw * dt
        precooler_standby_kwh_series.append(standby_kwh)
        precooling_kwh_series.append(pc35 + pc70 + standby_kwh)

        h35_util_series.append(d35 / h35_cap if h35_cap > 0.0 else 0.0)
        h70_util_series.append(d70 / h70_cap if h70_cap > 0.0 else 0.0)

        step_demand = h35_demand[t] + h70_demand[t]
        if step_demand > _EPS_MASS:
            active_demand_steps += 1
            if (u35 + u70) <= 1e-6 * max(1.0, step_demand):
                fully_served_steps += 1

        top_bank = banks[-1]
        top_p = hydrogen_pressure_bar(bank_masses[-1], top_bank.volume_m3, tank_temp_k)
        if top_p >= h70_p_target + delta_p_min:
            hp_ready_steps += 1

        for b_idx, bank in enumerate(banks):
            bank_mass_series[bank.name].append(bank_masses[b_idx])
            bank_pressure_series[bank.name].append(
                hydrogen_pressure_bar(bank_masses[b_idx], bank.volume_m3, tank_temp_k)
            )

    final_total_mass_kg = math.fsum(bank_masses)
    total_disp_h35 = math.fsum(dispensed_h35)
    total_disp_h70 = math.fsum(dispensed_h70)
    total_dispensed = total_disp_h35 + total_disp_h70
    total_unserved_h35 = math.fsum(unserved_h35)
    total_unserved_h70 = math.fsum(unserved_h70)
    total_unserved = total_unserved_h35 + total_unserved_h70
    total_demand = math.fsum(h35_demand) + math.fsum(h70_demand)
    total_supply_usable = math.fsum(h2_supply) * eta_chg
    total_curtailed = math.fsum(curtailed_supply)
    total_ret_loss = math.fsum(retention_loss_series)

    mass_balance_residual_kg = (
        initial_total_mass_kg
        + total_supply_usable
        - total_curtailed
        - total_ret_loss
        - (total_dispensed / eta_dis)
        - final_total_mass_kg
    )

    bank_dispensed_summary: dict[str, float] = {
        b.name: math.fsum(bank_dispensed_totals[b.name]) for b in banks
    }
    bank_refilled_summary: dict[str, float] = {
        b.name: math.fsum(bank_refilled_totals[b.name]) for b in banks
    }
    bank_dispensed_share: dict[str, float] = {
        b.name: (
            bank_dispensed_summary[b.name] / total_dispensed
            if total_dispensed > 0.0
            else 0.0
        )
        for b in banks
    }

    total_comp_kwh = math.fsum(compression_kwh_series)
    total_precool_kwh = math.fsum(precooling_kwh_series)
    total_standby_kwh = math.fsum(precooler_standby_kwh_series)

    return {
        "dispensed_h35_kg": dispensed_h35,
        "dispensed_h70_kg": dispensed_h70,
        "unserved_h35_kg": unserved_h35,
        "unserved_h70_kg": unserved_h70,
        "curtailed_supply_kg": curtailed_supply,
        "compression_kwh": compression_kwh_series,
        "precooling_kwh": precooling_kwh_series,
        "precooler_standby_kwh": precooler_standby_kwh_series,
        "h35_dispenser_utilization": h35_util_series,
        "h70_dispenser_utilization": h70_util_series,
        "bank_mass_kg": bank_mass_series,
        "bank_pressure_bar": bank_pressure_series,
        "bank_dispensed_kg": bank_dispensed_summary,
        "bank_dispensed_share": bank_dispensed_share,
        "bank_refilled_kg": bank_refilled_summary,
        "bank_compression_sec_kwh_per_kg": {
            b.name: bank_comp_sec[i] for i, b in enumerate(banks)
        },
        "summary": {
            "total_demand_kg": total_demand,
            "total_dispensed_kg": total_dispensed,
            "total_dispensed_h35_kg": total_disp_h35,
            "total_dispensed_h70_kg": total_disp_h70,
            "total_unserved_kg": total_unserved,
            "total_unserved_h35_kg": total_unserved_h35,
            "total_unserved_h70_kg": total_unserved_h70,
            "fulfillment_rate": (
                total_dispensed / total_demand if total_demand > 0.0 else 1.0
            ),
            "back_to_back_queue_adequacy": (
                fully_served_steps / active_demand_steps
                if active_demand_steps > 0
                else 1.0
            ),
            "hp_readiness_fraction": hp_ready_steps / n_steps,
            "average_h35_dispenser_utilization": math.fsum(h35_util_series) / n_steps,
            "average_h70_dispenser_utilization": math.fsum(h70_util_series) / n_steps,
            "peak_h35_dispenser_utilization": max(h35_util_series),
            "peak_h70_dispenser_utilization": max(h70_util_series),
            "total_compression_kwh": total_comp_kwh,
            "average_compression_kwh_per_kg_refilled": (
                total_comp_kwh / (math.fsum(bank_refilled_summary.values()) / eta_chg)
                if math.fsum(bank_refilled_summary.values()) > 0.0
                else 0.0
            ),
            "total_precooling_kwh": total_precool_kwh,
            "total_precooler_standby_kwh": total_standby_kwh,
            "average_precooling_kwh_per_kg_dispensed": (
                total_precool_kwh / total_dispensed if total_dispensed > 0.0 else 0.0
            ),
            "total_curtailed_supply_kg": total_curtailed,
            "total_retention_loss_kg": total_ret_loss,
            "mass_balance_residual_kg": mass_balance_residual_kg,
        },
    }


# ---------------------------------------------------------------------------
# 3. Exact O(T log T) Two-Heap Slope Trick Bellman DP for Electrolyser Dispatch
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _SlopeSegment:
    """Mutable segment shared between min-heap and max-heap for lazy deletion."""

    scaled_slope: float
    scaled_width: float


@dataclass(slots=True)
class _StepCostSegment:
    """One linear segment of the per-step convex injection cost Phi_t(z)."""

    slope: float
    width: float
    kind: (
        str  # "prod_nom_pv", "prod_nom_grid", "prod_ov_pv", "prod_ov_grid", "shortage"
    )
    sec_kwh_per_kg_h2: float  # electrical energy per kg H2 produced (0 for shortage)


def _build_step_cost_segments(
    *,
    demand_kg: float,
    dt_hours: float,
    grid_price: float,
    pv_price: float,
    pv_energy_kwh: float,
    grid_cap_kwh: float,
    m_min_kg: float,
    m_nom_cap_kg: float,
    m_ov_cap_kg: float,
    sec_nom: float,
    sec_ov: float,
    var_cost_eur_per_kg: float,
    ov_deg_eur_per_kg: float,
    eta_chg: float,
    eta_dis: float,
    shortage_penalty_eur_per_kg: float,
) -> tuple[float, float, list[_StepCostSegment], float, float, float]:
    """Construct the exact convex piecewise-linear cost Phi_t(z) for step t.

    Returns:
        ``(z_min, fixed_cost_eur, sorted_segments, base_pv_kwh, base_grid_kwh, m_max_kg)``
    where ``z = eta_chg * m_prod + u / eta_dis`` is net storage mass injection (kg).

    Exact LP equivalence:
    - Decision variables: ``m_1 in [0, m_nom_cap]``, ``m_2 in [0, m_ov_cap]`` with
      ``m_1 + m_2 >= m_min``, ``e_pv in [0, pv_energy_kwh]``,
      ``e_grid in [0, grid_cap_kwh]``, ``u in [0, demand_kg]``.
    - Energy balance uses per-source overload SEC:
      ``sec_ov_a = sec_ov if src_a_price >= 0.0 else sec_nom`` and
      ``sec_ov_b = sec_ov if src_b_price >= 0.0 else sec_nom``.
      Only a negatively priced electricity source clamps its overload SEC to
      ``sec_nom`` (preventing unphysical negative-price windfall from resistive
      stack heat loss), while any non-negatively priced source retains the true
      ``sec_ov`` while preserving exact convexity and segment ordering.
    """
    # Sort electricity sources by ascending marginal price
    if pv_price <= grid_price:
        src_a_kind, src_a_price, src_a_cap = "pv", pv_price, pv_energy_kwh
        src_b_kind, src_b_price, src_b_cap = "grid", grid_price, grid_cap_kwh
    else:
        src_a_kind, src_a_price, src_a_cap = "grid", grid_price, grid_cap_kwh
        src_b_kind, src_b_price, src_b_cap = "pv", pv_price, pv_energy_kwh

    sec_ov_a = sec_ov if src_a_price >= 0.0 else sec_nom
    sec_ov_b = sec_ov if src_b_price >= 0.0 else sec_nom
    total_elec_cap = src_a_cap + src_b_cap

    # Minimum required electrical energy for m_min_kg (filled from nominal band first,
    # drawing from cheapest electricity source first within each band)
    m_min_1 = min(m_min_kg, m_nom_cap_kg)
    m_min_2 = max(0.0, m_min_kg - m_min_1)
    if m_min_2 > m_ov_cap_kg + _EPS_MASS:
        raise ValueError(
            f"Minimum electrolyser production ({m_min_kg} kg) exceeds capacity "
            f"({m_nom_cap_kg + m_ov_cap_kg} kg)"
        )
    e_min_1_req = sec_nom * m_min_1
    e_a_min_1 = min(e_min_1_req, src_a_cap)
    e_b_min_1 = max(0.0, e_min_1_req - e_a_min_1)
    if e_b_min_1 > src_b_cap + 1e-9:
        e_min_req = e_min_1_req + sec_ov_b * m_min_2
        raise ValueError(
            f"Available electricity ({total_elec_cap} kWh) is insufficient for minimum "
            f"electrolyser load ({e_min_req} kWh)"
        )
    rem_a_after_1 = max(0.0, src_a_cap - e_a_min_1)
    rem_b_after_1 = max(0.0, src_b_cap - e_b_min_1)

    m_min_2_a = min(m_min_2, rem_a_after_1 / sec_ov_a)
    e_a_min_2 = m_min_2_a * sec_ov_a
    m_min_2_b = max(0.0, m_min_2 - m_min_2_a)
    e_b_min_2 = m_min_2_b * sec_ov_b
    if e_b_min_2 > rem_b_after_1 + 1e-9:
        e_min_req = e_min_1_req + e_a_min_2 + e_b_min_2
        raise ValueError(
            f"Available electricity ({total_elec_cap} kWh) is insufficient for minimum "
            f"electrolyser load ({e_min_req} kWh)"
        )

    e_a_used_min = e_a_min_1 + e_a_min_2
    e_b_used_min = e_b_min_1 + e_b_min_2
    rem_a_kwh = max(0.0, src_a_cap - e_a_used_min)
    rem_b_kwh = max(0.0, src_b_cap - e_b_used_min)

    base_pv_kwh = e_a_used_min if src_a_kind == "pv" else e_b_used_min
    base_grid_kwh = e_a_used_min if src_a_kind == "grid" else e_b_used_min
    fixed_cost = math.fsum(
        [
            e_a_used_min * src_a_price,
            e_b_used_min * src_b_price,
            m_min_kg * var_cost_eur_per_kg,
            m_min_2 * ov_deg_eur_per_kg,
        ]
    )

    # Remaining production bands in ascending cost order: band 1 (nominal), then band 2 (overload)
    bands: list[tuple[str, float, float, float, float]] = [
        ("nom", max(0.0, m_nom_cap_kg - m_min_1), sec_nom, sec_nom, 0.0),
        (
            "ov",
            max(0.0, m_ov_cap_kg - m_min_2),
            sec_ov_a,
            sec_ov_b,
            ov_deg_eur_per_kg,
        ),
    ]

    segments: list[_StepCostSegment] = []
    extra_m_parts: list[float] = []

    for band_tag, band_rem_kg, band_sec_a, band_sec_b, band_deg in bands:
        rem_band = band_rem_kg
        if rem_band <= _EPS_MASS:
            continue
        # First draw from remaining Source A
        if rem_a_kwh > _EPS_MASS:
            take_a_kg = min(rem_band, rem_a_kwh / band_sec_a)
            if take_a_kg > _EPS_MASS:
                slope_per_kg_h2 = (
                    src_a_price * band_sec_a + var_cost_eur_per_kg + band_deg
                )
                segments.append(
                    _StepCostSegment(
                        slope=slope_per_kg_h2 / eta_chg,
                        width=take_a_kg * eta_chg,
                        kind=f"prod_{band_tag}_{src_a_kind}",
                        sec_kwh_per_kg_h2=band_sec_a,
                    )
                )
                rem_band -= take_a_kg
                rem_a_kwh = max(0.0, rem_a_kwh - take_a_kg * band_sec_a)
                extra_m_parts.append(take_a_kg)
        # Then draw from remaining Source B
        if rem_band > _EPS_MASS and rem_b_kwh > _EPS_MASS:
            take_b_kg = min(rem_band, rem_b_kwh / band_sec_b)
            if take_b_kg > _EPS_MASS:
                slope_per_kg_h2 = (
                    src_b_price * band_sec_b + var_cost_eur_per_kg + band_deg
                )
                segments.append(
                    _StepCostSegment(
                        slope=slope_per_kg_h2 / eta_chg,
                        width=take_b_kg * eta_chg,
                        kind=f"prod_{band_tag}_{src_b_kind}",
                        sec_kwh_per_kg_h2=band_sec_b,
                    )
                )
                rem_band -= take_b_kg
                rem_b_kwh = max(0.0, rem_b_kwh - take_b_kg * band_sec_b)
                extra_m_parts.append(take_b_kg)

    # Add unserved-demand shortage slack segment (width = demand_kg / eta_dis)
    if demand_kg > _EPS_MASS:
        segments.append(
            _StepCostSegment(
                slope=shortage_penalty_eur_per_kg * eta_dis,
                width=demand_kg / eta_dis,
                kind="shortage",
                sec_kwh_per_kg_h2=0.0,
            )
        )

    # Sort segments by ascending slope (guarantees convexity of infimal convolution)
    segments.sort(key=lambda s: s.slope)
    z_min = m_min_kg * eta_chg
    m_max_kg = m_min_kg + math.fsum(extra_m_parts)
    _ = dt_hours  # already incorporated into kWh/kg capacities by caller
    return z_min, fixed_cost, segments, base_pv_kwh, base_grid_kwh, m_max_kg


def optimize_electrolyser_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact optimal electrolyser + cascade buffer dispatch in O(T log T) time.

    Uses a two-heap convex piecewise-linear Bellman DP (Slope Trick) with affine
    scale/shift renormalization and exact KKT dual-to-primal backtracking.
    Matches dense ``scipy.optimize.linprog`` (HiGHS) to ``< 1e-9 EUR`` across
    time-varying (including negative) electricity prices, PV self-consumption,
    two-band electrolyser efficiency, grid caps, asymmetric charge/discharge
    efficiencies, storage retention, variable ``dt_hours``, and terminal bounds.
    """
    cfg = _require_mapping(params, "params")

    demand = _require_sequence_floats(cfg.get("demand_kg"), "demand_kg", min_value=0.0)
    n_steps = len(demand)
    grid_prices = _require_sequence_floats(
        cfg.get("electricity_price_eur_per_kwh"),
        "electricity_price_eur_per_kwh",
        expected_length=n_steps,
    )
    pv_kw = (
        [0.0] * n_steps
        if cfg.get("pv_generation_kw") is None
        else _require_sequence_floats(
            cfg.get("pv_generation_kw"),
            "pv_generation_kw",
            expected_length=n_steps,
            min_value=0.0,
        )
    )
    pv_prices = _expand_scalar_or_series(
        cfg.get("pv_opportunity_price_eur_per_kwh", 0.0),
        "pv_opportunity_price_eur_per_kwh",
        n_steps,
    )
    dt_series = _expand_scalar_or_series(
        cfg.get("dt_hours", 1.0), "dt_hours", n_steps, min_value=0.0, strict_min=True
    )

    el_max_kw = _require_finite_float(
        cfg.get("electrolyser_max_power_kw"),
        "electrolyser_max_power_kw",
        min_value=0.0,
        strict_min=True,
    )
    el_min_frac = _require_finite_float(
        cfg.get("electrolyser_min_load_fraction", 0.0),
        "electrolyser_min_load_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    el_sec_nom = _require_finite_float(
        cfg.get("electrolyser_sec_nominal_kwh_per_kg", 52.0),
        "electrolyser_sec_nominal_kwh_per_kg",
        min_value=1.0,
    )
    el_sec_ov = _require_finite_float(
        cfg.get("electrolyser_sec_overload_kwh_per_kg", el_sec_nom),
        "electrolyser_sec_overload_kwh_per_kg",
        min_value=el_sec_nom,
    )
    ov_thresh = _require_finite_float(
        cfg.get("overload_threshold_fraction", 0.75),
        "overload_threshold_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    ov_deg_cost = _require_finite_float(
        cfg.get("overload_degradation_eur_per_kg", 0.0),
        "overload_degradation_eur_per_kg",
        min_value=0.0,
    )
    comp_sec = _require_finite_float(
        cfg.get("compression_sec_kwh_per_kg", 0.0),
        "compression_sec_kwh_per_kg",
        min_value=0.0,
    )
    var_cost = _require_finite_float(
        cfg.get("variable_om_and_water_eur_per_kg", 0.0),
        "variable_om_and_water_eur_per_kg",
        min_value=0.0,
    )

    grid_cap_raw = cfg.get("grid_import_cap_kw")
    grid_cap_kw: float | None = (
        None
        if grid_cap_raw is None
        else _require_finite_float(grid_cap_raw, "grid_import_cap_kw", min_value=0.0)
    )

    s_min = _require_finite_float(
        cfg.get("storage_min_kg", 0.0), "storage_min_kg", min_value=0.0
    )
    s_max = _require_finite_float(
        cfg.get("storage_max_kg"), "storage_max_kg", min_value=s_min
    )
    s_init = _require_finite_float(
        cfg.get("storage_initial_kg", s_min),
        "storage_initial_kg",
        min_value=s_min,
        max_value=s_max,
    )
    s_term_min = (
        s_min
        if cfg.get("storage_terminal_min_kg") is None
        else _require_finite_float(
            cfg.get("storage_terminal_min_kg"),
            "storage_terminal_min_kg",
            min_value=s_min,
            max_value=s_max,
        )
    )
    s_term_max = (
        s_max
        if cfg.get("storage_terminal_max_kg") is None
        else _require_finite_float(
            cfg.get("storage_terminal_max_kg"),
            "storage_terminal_max_kg",
            min_value=s_term_min,
            max_value=s_max,
        )
    )

    eta_chg = _require_finite_float(
        cfg.get("charge_efficiency", 1.0),
        "charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_dis = _require_finite_float(
        cfg.get("discharge_efficiency", 1.0),
        "discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    retention_per_h = _require_finite_float(
        cfg.get("storage_retention_per_hour", 1.0),
        "storage_retention_per_hour",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    shortage_penalty = _require_finite_float(
        cfg.get("shortage_penalty_eur_per_kg", 100.0),
        "shortage_penalty_eur_per_kg",
        min_value=0.0,
        strict_min=True,
    )

    sec_nom = el_sec_nom + comp_sec
    sec_ov = el_sec_ov + comp_sec

    # Precompute per-step convex cost segments
    step_z_min: list[float] = []
    step_fixed_cost: list[float] = []
    step_segments: list[list[_StepCostSegment]] = []
    step_base_pv: list[float] = []
    step_base_grid: list[float] = []
    step_m_min: list[float] = []
    step_m_nom_cap: list[float] = []
    step_d_tilde: list[float] = []
    step_gamma: list[float] = []

    for t in range(n_steps):
        dt = dt_series[t]
        # Electrolyser power rating determines H2 output band capacities
        max_el_kwh = el_max_kw * dt
        nom_el_kwh = max_el_kwh * ov_thresh
        ov_el_kwh = max_el_kwh - nom_el_kwh
        m_nom_cap = nom_el_kwh / el_sec_nom
        m_ov_cap = ov_el_kwh / el_sec_ov
        m_total_cap = m_nom_cap + m_ov_cap
        m_min = m_total_cap * el_min_frac

        pv_kwh = pv_kw[t] * dt
        # Effective grid cap (if None, set above max possible electrical consumption)
        max_needed_kwh = m_nom_cap * sec_nom + m_ov_cap * sec_ov
        g_cap_kwh = max_needed_kwh + 1.0 if grid_cap_kw is None else grid_cap_kw * dt

        z_min_t, fixed_t, segs_t, base_pv_t, base_grid_t, _ = _build_step_cost_segments(
            demand_kg=demand[t],
            dt_hours=dt,
            grid_price=grid_prices[t],
            pv_price=pv_prices[t],
            pv_energy_kwh=pv_kwh,
            grid_cap_kwh=g_cap_kwh,
            m_min_kg=m_min,
            m_nom_cap_kg=m_nom_cap,
            m_ov_cap_kg=m_ov_cap,
            sec_nom=sec_nom,
            sec_ov=sec_ov,
            var_cost_eur_per_kg=var_cost,
            ov_deg_eur_per_kg=ov_deg_cost,
            eta_chg=eta_chg,
            eta_dis=eta_dis,
            shortage_penalty_eur_per_kg=shortage_penalty,
        )
        step_z_min.append(z_min_t)
        step_fixed_cost.append(fixed_t)
        step_segments.append(segs_t)
        step_base_pv.append(base_pv_t)
        step_base_grid.append(base_grid_t)
        step_m_min.append(m_min)
        step_m_nom_cap.append(m_nom_cap)
        step_d_tilde.append(demand[t] / eta_dis)
        gamma_t = retention_per_h**dt
        if gamma_t < _MIN_STEP_RETENTION:
            raise ValueError(
                f"Per-step storage retention factor storage_retention_per_hour**dt_hours "
                f"({gamma_t:.3e}) at step {t} must be >= {_MIN_STEP_RETENTION:.0e}"
            )
        step_gamma.append(gamma_t)

    # -----------------------------------------------------------------------
    # Forward pass: Two-heap Slope Trick maintaining V_t'(s) on [dom_lo, dom_hi]
    # -----------------------------------------------------------------------
    min_heap: list[tuple[float, int, _SlopeSegment]] = []
    max_heap: list[tuple[float, int, _SlopeSegment]] = []
    seg_counter = 0

    dom_lo: float = s_init
    dom_hi: float = s_init
    x_scale: float = 1.0
    y_scale: float = 1.0

    # Per-step recorded reachability bounds and clipped boundary slopes
    rec_lo: list[float] = [s_init]
    rec_hi: list[float] = [s_init]
    lam_pop_lo: list[float] = [-math.inf]
    lam_pop_hi: list[float] = [math.inf]

    def _renormalize() -> None:
        nonlocal min_heap, max_heap, x_scale, y_scale, dom_hi
        live: list[tuple[float, int, _SlopeSegment]] = []
        seen: set[int] = set()
        for _, sid, seg in min_heap:
            if sid in seen or seg.scaled_width <= 0.0:
                continue
            seen.add(sid)
            new_seg = _SlopeSegment(
                scaled_slope=seg.scaled_slope * y_scale,
                scaled_width=seg.scaled_width * x_scale,
            )
            live.append((new_seg.scaled_slope, sid, new_seg))
        min_heap = live
        max_heap = [(-s, sid, seg) for s, sid, seg in live]
        heapq.heapify(min_heap)
        heapq.heapify(max_heap)
        x_scale = 1.0
        y_scale = 1.0
        dom_hi = dom_lo + math.fsum(seg.scaled_width for _, _, seg in live)

    def _push_segment(slope: float, width: float) -> None:
        nonlocal seg_counter, dom_hi
        if width <= 0.0:
            return
        seg = _SlopeSegment(
            scaled_slope=slope / y_scale,
            scaled_width=width / x_scale,
        )
        sid = seg_counter
        seg_counter += 1
        heapq.heappush(min_heap, (seg.scaled_slope, sid, seg))
        heapq.heappush(max_heap, (-seg.scaled_slope, sid, seg))
        dom_hi += width

    def _trim_left(cut_width: float) -> float:
        """Remove cut_width from the minimum-slope end; return largest popped slope."""
        rem_scaled = cut_width / x_scale
        last_slope = -math.inf
        while rem_scaled > _EPS_WIDTH and min_heap:
            s_val, _, seg = min_heap[0]
            if seg.scaled_width <= 0.0:
                heapq.heappop(min_heap)
                continue
            last_slope = s_val * y_scale
            if seg.scaled_width <= rem_scaled:
                rem_scaled -= seg.scaled_width
                seg.scaled_width = 0.0
                heapq.heappop(min_heap)
            else:
                seg.scaled_width -= rem_scaled
                rem_scaled = 0.0
        return last_slope

    def _trim_right(cut_width: float) -> float:
        """Remove cut_width from the maximum-slope end; return smallest popped slope."""
        rem_scaled = cut_width / x_scale
        last_slope = math.inf
        while rem_scaled > _EPS_WIDTH and max_heap:
            neg_s, _, seg = max_heap[0]
            if seg.scaled_width <= 0.0:
                heapq.heappop(max_heap)
                continue
            last_slope = (-neg_s) * y_scale
            if seg.scaled_width <= rem_scaled:
                rem_scaled -= seg.scaled_width
                seg.scaled_width = 0.0
                heapq.heappop(max_heap)
            else:
                seg.scaled_width -= rem_scaled
                rem_scaled = 0.0
        return last_slope

    for t in range(n_steps):
        gamma_t = step_gamma[t]
        d_tilde_t = step_d_tilde[t]
        z_min_t = step_z_min[t]

        # 1. State transition y = gamma_t * s_t - d_tilde_t + z_min_t
        dom_lo = gamma_t * dom_lo - d_tilde_t + z_min_t
        dom_hi = gamma_t * dom_hi - d_tilde_t + z_min_t
        x_scale *= gamma_t
        y_scale /= gamma_t

        if x_scale < _RENORM_SCALE_MIN or x_scale > _RENORM_SCALE_MAX:
            _renormalize()

        # 2. Infimal convolution with Phi_t segments
        for seg in step_segments[t]:
            _push_segment(seg.slope, seg.width)

        # Check feasibility against state bounds [s_min, s_max]
        if dom_hi < s_min - 1e-7 or dom_lo > s_max + 1e-7:
            raise ValueError(
                f"Infeasible storage dispatch at step {t}: reachable [{dom_lo:.6f}, "
                f"{dom_hi:.6f}] kg does not intersect [{s_min:.6f}, {s_max:.6f}] kg"
            )

        # 3. Clip left to s_min and right to s_max
        pop_lo = -math.inf
        if dom_lo < s_min:
            cut_l = min(s_min - dom_lo, max(0.0, dom_hi - dom_lo))
            if cut_l > _EPS_WIDTH:
                pop_lo = _trim_left(cut_l)
            dom_lo = s_min

        pop_hi = math.inf
        if dom_hi > s_max:
            cut_r = min(dom_hi - s_max, max(0.0, dom_hi - dom_lo))
            if cut_r > _EPS_WIDTH:
                pop_hi = _trim_right(cut_r)
            dom_hi = s_max

        if dom_hi < dom_lo:
            dom_hi = dom_lo

        rec_lo.append(dom_lo)
        rec_hi.append(dom_hi)
        lam_pop_lo.append(pop_lo)
        lam_pop_hi.append(pop_hi)

    # -----------------------------------------------------------------------
    # Terminal optimality at t = T on [s_term_min, s_term_max]
    # -----------------------------------------------------------------------
    _renormalize()
    term_lo = max(dom_lo, s_term_min)
    term_hi = min(dom_hi, s_term_max)
    if term_lo > term_hi + 1e-7:
        raise ValueError(
            f"Infeasible terminal storage constraint: reachable [{dom_lo:.6f}, "
            f"{dom_hi:.6f}] kg does not intersect [{s_term_min:.6f}, {s_term_max:.6f}] kg"
        )
    if term_lo > term_hi:
        mid_term = 0.5 * (term_lo + term_hi)
        term_lo = mid_term
        term_hi = mid_term

    # Extract sorted live segments of V_T'(s) on [dom_lo, dom_hi]
    live_final: list[tuple[float, float]] = []
    for s_val, _, slope_seg in sorted(min_heap, key=lambda item: item[0]):
        if slope_seg.scaled_width > _EPS_WIDTH:
            live_final.append((s_val * y_scale, slope_seg.scaled_width * x_scale))

    # Locate unconstrained minimizer interval [x_zero_lo, x_zero_hi] where V_T'(s) crosses 0
    neg_widths: list[float] = []
    zero_widths: list[float] = []
    for slp, wd in live_final:
        if slp < -1e-12:
            neg_widths.append(wd)
        elif slp <= 1e-12:
            zero_widths.append(wd)
    x_zero_lo = dom_lo + math.fsum(neg_widths)
    x_zero_hi = x_zero_lo + math.fsum(zero_widths)

    def _terminal_subdiff_at(x_target: float) -> tuple[float, float]:
        """Return (left_slope, right_slope) of tilde_V_T at x_target."""
        pos = dom_lo
        left_s = -math.inf
        right_s = math.inf
        for slp, wd in live_final:
            nxt = pos + wd
            if nxt < x_target - 1e-10:
                left_s = slp
            elif pos > x_target + 1e-10:
                right_s = slp
                break
            else:
                if pos < x_target - 1e-10:
                    left_s = slp
                if nxt > x_target + 1e-10:
                    right_s = slp
                    break
            pos = nxt
        return left_s, right_s

    if x_zero_hi < term_lo:
        s_term_opt = term_lo
        sl_l, sl_r = _terminal_subdiff_at(s_term_opt)
        if math.isfinite(sl_l) and math.isfinite(sl_r):
            mu_term = 0.5 * (sl_l + sl_r)
        elif math.isfinite(sl_l):
            mu_term = sl_l
        elif math.isfinite(sl_r):
            mu_term = max(0.0, sl_r) if s_term_opt > dom_lo + 1e-10 else 0.0
        else:
            mu_term = 0.0
    elif x_zero_lo > term_hi:
        s_term_opt = term_hi
        sl_l, sl_r = _terminal_subdiff_at(s_term_opt)
        if math.isfinite(sl_l) and math.isfinite(sl_r):
            mu_term = 0.5 * (sl_l + sl_r)
        elif math.isfinite(sl_r):
            mu_term = sl_r
        elif math.isfinite(sl_l):
            mu_term = min(0.0, sl_l) if s_term_opt < dom_hi - 1e-10 else 0.0
        else:
            mu_term = 0.0
    else:
        s_term_opt = min(max(x_zero_lo, term_lo), term_hi)
        mu_term = 0.0

    # -----------------------------------------------------------------------
    # Backward dual pass: exact shadow prices lambda_1*, ..., lambda_T*
    # -----------------------------------------------------------------------
    shadow_prices: list[float] = [0.0] * n_steps
    forced_lo: list[bool] = [False] * (n_steps + 1)
    forced_hi: list[bool] = [False] * (n_steps + 1)

    mu_curr = mu_term
    for t in range(n_steps - 1, -1, -1):
        p_lo = lam_pop_lo[t + 1]
        p_hi = lam_pop_hi[t + 1]
        tol_lo = 1e-11 * max(
            1.0, abs(mu_curr), abs(p_lo) if math.isfinite(p_lo) else 1.0
        )
        tol_hi = 1e-11 * max(
            1.0, abs(mu_curr), abs(p_hi) if math.isfinite(p_hi) else 1.0
        )

        if mu_curr < p_lo - tol_lo:
            lam_t = p_lo
            forced_lo[t + 1] = True
        elif mu_curr > p_hi + tol_hi:
            lam_t = p_hi
            forced_hi[t + 1] = True
        else:
            lam_t = min(max(mu_curr, p_lo), p_hi)

        shadow_prices[t] = lam_t
        mu_curr = step_gamma[t] * lam_t

    # -----------------------------------------------------------------------
    # Backward optimal-control tube [tube_a[t], tube_b[t]] handling slope ties
    # -----------------------------------------------------------------------
    z_lo_list: list[float] = [0.0] * n_steps
    z_hi_list: list[float] = [0.0] * n_steps
    tube_a: list[float] = [0.0] * (n_steps + 1)
    tube_b: list[float] = [0.0] * (n_steps + 1)
    tube_a[n_steps] = s_term_opt
    tube_b[n_steps] = s_term_opt

    for t in range(n_steps - 1, -1, -1):
        lam_t = shadow_prices[t]
        segs = step_segments[t]
        w_strict_parts: list[float] = []
        w_weak_parts: list[float] = []
        for seg in segs:
            tol_s = 1e-10 * max(1.0, abs(lam_t), abs(seg.slope))
            if seg.slope < lam_t - tol_s:
                w_strict_parts.append(seg.width)
                w_weak_parts.append(seg.width)
            elif seg.slope <= lam_t + tol_s:
                w_weak_parts.append(seg.width)

        z_lo_t = step_z_min[t] + math.fsum(w_strict_parts)
        z_hi_t = step_z_min[t] + math.fsum(w_weak_parts)
        z_lo_list[t] = z_lo_t
        z_hi_list[t] = z_hi_t

        a_next = tube_a[t + 1]
        b_next = tube_b[t + 1]
        if forced_lo[t + 1]:
            a_next = max(a_next, rec_lo[t + 1])
            b_next = min(b_next, rec_lo[t + 1])
        if forced_hi[t + 1]:
            a_next = max(a_next, rec_hi[t + 1])
            b_next = min(b_next, rec_hi[t + 1])
        a_next = max(a_next, rec_lo[t + 1])
        b_next = min(b_next, rec_hi[t + 1])
        if a_next > b_next:
            mid = 0.5 * (a_next + b_next)
            a_next = mid
            b_next = mid
        tube_a[t + 1] = a_next
        tube_b[t + 1] = b_next

        gamma_t = step_gamma[t]
        d_tilde_t = step_d_tilde[t]
        a_prev = (a_next + d_tilde_t - z_hi_t) / gamma_t
        b_prev = (b_next + d_tilde_t - z_lo_t) / gamma_t

        a_prev = max(a_prev, rec_lo[t])
        b_prev = min(b_prev, rec_hi[t])
        if a_prev > b_prev:
            mid = 0.5 * (a_prev + b_prev)
            a_prev = mid
            b_prev = mid
        tube_a[t] = a_prev
        tube_b[t] = b_prev

    # -----------------------------------------------------------------------
    # Forward primal reconstruction of exact optimal schedule
    # -----------------------------------------------------------------------
    soc_series: list[float] = [s_init]
    h2_prod_series: list[float] = []
    h2_nom_series: list[float] = []
    h2_ov_series: list[float] = []
    unserved_series: list[float] = []
    pv_used_series: list[float] = []
    grid_import_series: list[float] = []

    elec_cost_parts: list[float] = []
    var_cost_parts: list[float] = []
    deg_cost_parts: list[float] = []
    short_cost_parts: list[float] = []

    s_curr = s_init
    for t in range(n_steps):
        gamma_t = step_gamma[t]
        d_tilde_t = step_d_tilde[t]
        base_next = gamma_t * s_curr - d_tilde_t

        cand_lo = base_next + z_lo_list[t]
        cand_hi = base_next + z_hi_list[t]
        # Intersect reachable optimal control interval with feasible tube [tube_a, tube_b]
        lo_bound = max(cand_lo, tube_a[t + 1])
        hi_bound = min(cand_hi, tube_b[t + 1])
        if lo_bound <= hi_bound:
            s_next = hi_bound if grid_prices[t] < 0.0 else lo_bound
        else:
            s_next = min(max(0.5 * (lo_bound + hi_bound), rec_lo[t + 1]), rec_hi[t + 1])

        z_t = s_next - base_next
        z_t = max(step_z_min[t], z_t)
        rem_z = max(0.0, z_t - step_z_min[t])

        m_min_t = step_m_min[t]
        m_nom_cap_t = step_m_nom_cap[t]
        m_nom_t = min(m_min_t, m_nom_cap_t)
        m_ov_t = max(0.0, m_min_t - m_nom_t)
        u_t = 0.0
        pv_e_t = step_base_pv[t]
        grid_e_t = step_base_grid[t]

        for seg in step_segments[t]:
            if rem_z <= 0.0:
                break
            take_z = min(rem_z, seg.width)
            rem_z -= take_z
            if seg.kind == "shortage":
                u_t += take_z * eta_dis
            else:
                dm_h2 = take_z / eta_chg
                de_kwh = dm_h2 * seg.sec_kwh_per_kg_h2
                if seg.kind.startswith("prod_nom_"):
                    m_nom_t += dm_h2
                else:
                    m_ov_t += dm_h2
                if seg.kind.endswith("_pv"):
                    pv_e_t += de_kwh
                else:
                    grid_e_t += de_kwh

        # Clamp numerical dust on demand slack
        u_t = min(max(0.0, u_t), demand[t])
        m_prod_t = m_nom_t + m_ov_t

        # Exact step state update from reconstructed controls (eliminates drift)
        s_next_exact = (
            gamma_t * s_curr + eta_chg * m_prod_t - (demand[t] - u_t) / eta_dis
        )
        s_next_exact = min(max(s_next_exact, s_min), s_max)
        s_curr = s_next_exact
        soc_series.append(s_curr)

        h2_prod_series.append(m_prod_t)
        h2_nom_series.append(m_nom_t)
        h2_ov_series.append(m_ov_t)
        unserved_series.append(u_t)
        pv_used_series.append(pv_e_t)
        grid_import_series.append(grid_e_t)

        elec_cost_parts.append(pv_e_t * pv_prices[t] + grid_e_t * grid_prices[t])
        var_cost_parts.append(m_prod_t * var_cost)
        deg_cost_parts.append(m_ov_t * ov_deg_cost)
        short_cost_parts.append(u_t * shortage_penalty)

    electricity_cost_eur = math.fsum(elec_cost_parts)
    variable_cost_eur = math.fsum(var_cost_parts)
    overload_deg_cost_eur = math.fsum(deg_cost_parts)
    shortage_cost_eur = math.fsum(short_cost_parts)
    total_cost_eur = math.fsum(
        [
            electricity_cost_eur,
            variable_cost_eur,
            overload_deg_cost_eur,
            shortage_cost_eur,
        ]
    )

    return {
        "total_cost_eur": total_cost_eur,
        "electricity_cost_eur": electricity_cost_eur,
        "variable_cost_eur": variable_cost_eur,
        "overload_degradation_cost_eur": overload_deg_cost_eur,
        "shortage_cost_eur": shortage_cost_eur,
        "h2_produced_kg": h2_prod_series,
        "h2_produced_nominal_kg": h2_nom_series,
        "h2_produced_overload_kg": h2_ov_series,
        "unserved_h2_kg": unserved_series,
        "storage_soc_kg": soc_series,
        "pv_used_kwh": pv_used_series,
        "grid_import_kwh": grid_import_series,
        "shadow_prices_eur_per_kg": shadow_prices,
        "summary": {
            "total_demand_kg": math.fsum(demand),
            "total_h2_produced_kg": math.fsum(h2_prod_series),
            "total_h2_nominal_kg": math.fsum(h2_nom_series),
            "total_h2_overload_kg": math.fsum(h2_ov_series),
            "total_unserved_h2_kg": math.fsum(unserved_series),
            "total_pv_used_kwh": math.fsum(pv_used_series),
            "total_grid_import_kwh": math.fsum(grid_import_series),
            "initial_storage_kg": s_init,
            "final_storage_kg": soc_series[-1],
            "min_storage_kg": min(soc_series),
            "max_storage_kg": max(soc_series),
        },
    }


# ---------------------------------------------------------------------------
# 4. Integrated HRS Station Engine: AFIR Art. 6, RFNBO, LCOH & Baseline Delta
# ---------------------------------------------------------------------------


def _capital_recovery_factor(discount_rate: float, lifetime_years: float) -> float:
    """Compute Capital Recovery Factor CRF(r, N) = r(1+r)^N / ((1+r)^N - 1)."""
    if discount_rate == 0.0:
        return 1.0 / lifetime_years
    denom = math.expm1(lifetime_years * math.log1p(discount_rate))
    if denom == 0.0:
        return 1.0 / lifetime_years
    return (discount_rate * (1.0 + denom)) / denom


def _compute_naive_grid_only_schedule(
    *,
    demand_kg: list[float],
    dt_series: list[float],
    el_max_kw: float,
    el_min_frac: float,
    el_sec_nom: float,
    el_sec_ov: float,
    ov_thresh: float,
    comp_sec: float,
    grid_cap_kw: float | None,
    eta_chg: float,
    eta_dis: float,
    retention_per_h: float,
    s_min: float,
    s_max: float,
    s_init: float,
    s_term_min: float,
    s_term_max: float,
    grid_prices: list[float],
    var_cost: float,
    ov_deg_cost: float,
) -> dict[str, Any]:
    """Compute naive grid-only immediate-refill baseline (no PV, no tariff arbitrage).

    Enforces ``[s_term_min, s_term_max]`` via an exact backward reachable envelope
    ``[s_floor[t], s_ceil[t]]``, respects ``grid_cap_kw`` and ``el_min_frac``, and
    tracks exact per-step unserved demand so baseline comparisons remain physically
    feasible and apples-to-apples against the optimal dispatch engine.
    """
    n_steps = len(demand_kg)
    sec_nom = el_sec_nom + comp_sec
    sec_ov = el_sec_ov + comp_sec

    # Precompute per-step grid-only production limits consistent with dispatch rules
    m_lo_list: list[float] = []
    m_hi_list: list[float] = []
    max_nom_list: list[float] = []
    sec_ov_eff_list: list[float] = []
    gamma_list: list[float] = []
    d_tilde_list: list[float] = []

    for t in range(n_steps):
        dt = dt_series[t]
        gamma_t = retention_per_h**dt
        if gamma_t < _MIN_STEP_RETENTION:
            raise ValueError(
                f"Per-step storage retention factor storage_retention_per_hour**dt_hours "
                f"({gamma_t:.3e}) at step {t} must be >= {_MIN_STEP_RETENTION:.0e}"
            )
        gamma_list.append(gamma_t)
        d_tilde_list.append(demand_kg[t] / eta_dis)

        max_el_kwh = el_max_kw * dt
        m_nom_cap = (max_el_kwh * ov_thresh) / el_sec_nom
        m_ov_cap = (max_el_kwh * (1.0 - ov_thresh)) / el_sec_ov
        m_total_cap = m_nom_cap + m_ov_cap
        m_min = m_total_cap * el_min_frac

        sec_ov_eff = sec_ov if grid_prices[t] >= 0.0 else sec_nom
        g_cap_kwh = math.inf if grid_cap_kw is None else grid_cap_kw * dt
        max_by_grid_nom = min(m_nom_cap, g_cap_kwh / sec_nom)
        rem_g = max(0.0, g_cap_kwh - max_by_grid_nom * sec_nom)
        max_by_grid_ov = min(m_ov_cap, rem_g / sec_ov_eff)
        m_cap_eff = max_by_grid_nom + max_by_grid_ov

        m_lo_list.append(m_min)
        m_hi_list.append(max(m_cap_eff, m_min))
        max_nom_list.append(min(m_nom_cap, max(max_by_grid_nom, min(m_min, m_nom_cap))))
        sec_ov_eff_list.append(sec_ov_eff)

    # Exact backward reachable envelope [s_floor[t], s_ceil[t]] for [s_term_min, s_term_max]
    s_floor: list[float] = [s_min] * (n_steps + 1)
    s_ceil: list[float] = [s_max] * (n_steps + 1)
    s_floor[n_steps] = s_term_min
    s_ceil[n_steps] = s_term_max

    for t in range(n_steps - 1, -1, -1):
        gamma_t = gamma_list[t]
        d_tilde_t = d_tilde_list[t]
        req_lo = (s_floor[t + 1] - eta_chg * m_hi_list[t]) / gamma_t
        req_hi = (s_ceil[t + 1] + d_tilde_t - eta_chg * m_lo_list[t]) / gamma_t
        fl = min(s_max, max(s_min, req_lo))
        cl = min(s_max, max(s_min, req_hi))
        if fl > cl:
            fl = cl
        s_floor[t] = fl
        s_ceil[t] = cl

    h2_prod: list[float] = []
    h2_nom: list[float] = []
    h2_ov: list[float] = []
    unserved_kg: list[float] = []
    grid_kwh: list[float] = []
    elec_cost_parts: list[float] = []
    var_cost_parts: list[float] = []
    deg_cost_parts: list[float] = []

    s_curr = s_init
    # Maintain initial buffer (or raise to s_term_min / clamp to s_term_max when requested)
    target_soc = min(s_term_max, max(s_init, s_term_min))

    for t in range(n_steps):
        gamma_t = gamma_list[t]
        d_tilde = d_tilde_list[t]
        m_lo = m_lo_list[t]
        m_hi = m_hi_list[t]
        max_by_grid_nom = max_nom_list[t]
        sec_ov_eff = sec_ov_eff_list[t]

        fl_next = s_floor[t + 1]
        cl_next = s_ceil[t + 1]
        step_target = min(max(target_soc, fl_next), cl_next)

        s_after_disp = gamma_t * s_curr - d_tilde
        # Desired production to cover immediate demand and maintain step_target
        m_desired = max(0.0, step_target - s_after_disp) / eta_chg
        # Upper limit on production so s_{t+1} stays <= cl_next (serving full demand)
        m_max_for_ceil = max(0.0, (cl_next - s_after_disp) / eta_chg)
        # Lower limit on production so s_{t+1} stays >= fl_next (even before shedding demand)
        m_min_for_floor = max(0.0, (fl_next - gamma_t * s_curr) / eta_chg)

        m_upper = min(m_hi, max(m_lo, m_max_for_ceil))
        m_lower = min(m_upper, max(m_lo, m_min_for_floor))
        m_prod_t = min(max(m_desired, m_lower), m_upper)

        # Compute actual withdrawal respecting fl_next (and s_min)
        s_after_prod = gamma_t * s_curr + eta_chg * m_prod_t
        max_withdraw = max(0.0, s_after_prod - fl_next)
        actual_withdraw = min(d_tilde, max_withdraw)
        u_t = max(0.0, demand_kg[t] - actual_withdraw * eta_dis)
        s_curr = min(max(s_after_prod - actual_withdraw, s_min), s_max)

        m_nom_t = min(m_prod_t, max_by_grid_nom)
        m_ov_t = max(0.0, m_prod_t - m_nom_t)
        e_grid_t = m_nom_t * sec_nom + m_ov_t * sec_ov_eff

        h2_prod.append(m_prod_t)
        h2_nom.append(m_nom_t)
        h2_ov.append(m_ov_t)
        unserved_kg.append(u_t)
        grid_kwh.append(e_grid_t)
        elec_cost_parts.append(e_grid_t * grid_prices[t])
        var_cost_parts.append(m_prod_t * var_cost)
        deg_cost_parts.append(m_ov_t * ov_deg_cost)

    return {
        "h2_produced_kg": h2_prod,
        "h2_produced_nominal_kg": h2_nom,
        "h2_produced_overload_kg": h2_ov,
        "unserved_h2_kg": unserved_kg,
        "grid_import_kwh": grid_kwh,
        "electricity_cost_eur": math.fsum(elec_cost_parts),
        "variable_cost_eur": math.fsum(var_cost_parts),
        "overload_degradation_cost_eur": math.fsum(deg_cost_parts),
        "final_storage_kg": s_curr,
    }


def _evaluate_lcoh_and_emissions(
    *,
    dispensed_h2_kg: float,
    unserved_h2_kg: float,
    shortage_penalty_eur_per_kg: float,
    h2_produced_kg: float,
    electrolyser_elec_kwh: list[float],
    compression_kwh: list[float],
    precooling_kwh: list[float],
    pv_available_kwh: list[float],
    grid_import_cap_kwh: list[float] | None,
    pv_prices: list[float],
    grid_prices: list[float],
    grid_ef_series: list[float],
    pv_ef: float,
    water_liters_per_kg: float,
    water_cost_eur_per_m3: float,
    variable_om_eur_per_kg: float,
    overload_deg_cost_eur: float,
    horizon_capex_eur: float,
    horizon_fixed_om_eur: float,
    station_has_pv: Sequence[bool] | None = None,
    terminal_deficit_kg: float = 0.0,
    terminal_deficit_penalty_eur_per_kg: float | None = None,
) -> dict[str, Any]:
    """Compute exact LCOH component breakdown, shortage penalty, and RFNBO intensity.

    Allocates production electricity (electrolyser + compression) first using the
    exact same PV/Grid merit order and ``grid_import_cap_kwh`` as the dispatch LP,
    ensuring exact parity with ``optimize_electrolyser_dispatch``, then allocates
    pre-cooling chiller demand against remaining PV/Grid headroom.
    """
    n_steps = len(electrolyser_elec_kwh)
    el_cost_parts: list[float] = []
    comp_cost_parts: list[float] = []
    precool_cost_parts: list[float] = []
    prod_grid_kwh_parts: list[float] = []
    prod_pv_kwh_parts: list[float] = []
    grid_total_kwh_parts: list[float] = []
    pv_total_kwh_parts: list[float] = []
    co2_kg_parts: list[float] = []

    for t in range(n_steps):
        e_el = electrolyser_elec_kwh[t]
        e_comp = compression_kwh[t]
        e_prod = e_el + e_comp
        e_pc = precooling_kwh[t]
        if e_prod <= 0.0 and e_pc <= 0.0:
            continue

        pv_cap = pv_available_kwh[t]
        g_cap = math.inf if grid_import_cap_kwh is None else grid_import_cap_kwh[t]
        p_pv = pv_prices[t]
        p_grid = grid_prices[t]
        has_pv_t = pv_cap > 0.0 if station_has_pv is None else station_has_pv[t]
        overflow_price = max(p_grid, p_pv, 0.0) if has_pv_t else max(p_grid, 0.0)

        # Layer 1: Production electricity (electrolyser + compression) matching dispatch LP
        if e_prod > 0.0:
            if p_pv <= p_grid:
                pv_prod = min(e_prod, pv_cap)
                rem_prod = max(0.0, e_prod - pv_prod)
                grid_prod_capped = min(rem_prod, g_cap)
                grid_prod_overflow = max(0.0, rem_prod - grid_prod_capped)
                grid_prod = grid_prod_capped + grid_prod_overflow
                prod_cost = (
                    pv_prod * p_pv
                    + grid_prod_capped * p_grid
                    + grid_prod_overflow * overflow_price
                )
            else:
                grid_prod_capped = min(e_prod, g_cap)
                rem_prod = max(0.0, e_prod - grid_prod_capped)
                pv_prod = min(rem_prod, pv_cap)
                grid_prod_overflow = max(0.0, rem_prod - pv_prod)
                grid_prod = grid_prod_capped + grid_prod_overflow
                prod_cost = (
                    pv_prod * p_pv
                    + grid_prod_capped * p_grid
                    + grid_prod_overflow * overflow_price
                )
            el_cost_parts.append(prod_cost * (e_el / e_prod))
            comp_cost_parts.append(prod_cost * (e_comp / e_prod))
        else:
            pv_prod = 0.0
            grid_prod = 0.0

        # Layer 2: Pre-cooling electricity on remaining PV / grid headroom
        rem_pv = max(0.0, pv_cap - pv_prod)
        rem_grid = max(0.0, g_cap - grid_prod)
        if e_pc > 0.0:
            if p_pv <= p_grid:
                pv_pc = min(e_pc, rem_pv)
                rem_pc = max(0.0, e_pc - pv_pc)
                grid_pc_capped = min(rem_pc, rem_grid)
                grid_pc_overflow = max(0.0, rem_pc - grid_pc_capped)
                grid_pc = grid_pc_capped + grid_pc_overflow
                precool_cost_parts.append(
                    pv_pc * p_pv
                    + grid_pc_capped * p_grid
                    + grid_pc_overflow * overflow_price
                )
            else:
                grid_pc_capped = min(e_pc, rem_grid)
                rem_pc = max(0.0, e_pc - grid_pc_capped)
                pv_pc = min(rem_pc, rem_pv)
                grid_pc_overflow = max(0.0, rem_pc - pv_pc)
                grid_pc = grid_pc_capped + grid_pc_overflow
                precool_cost_parts.append(
                    pv_pc * p_pv
                    + grid_pc_capped * p_grid
                    + grid_pc_overflow * overflow_price
                )
        else:
            pv_pc = 0.0
            grid_pc = 0.0

        pv_used = pv_prod + pv_pc
        grid_used = grid_prod + grid_pc
        prod_pv_kwh_parts.append(pv_prod)
        prod_grid_kwh_parts.append(grid_prod)
        pv_total_kwh_parts.append(pv_used)
        grid_total_kwh_parts.append(grid_used)
        co2_kg_parts.append(grid_used * grid_ef_series[t] + pv_used * pv_ef)

    el_elec_cost = math.fsum(el_cost_parts)
    comp_elec_cost = math.fsum(comp_cost_parts)
    precool_elec_cost = math.fsum(precool_cost_parts)
    water_cost = (
        h2_produced_kg * (water_liters_per_kg / 1_000.0) * water_cost_eur_per_m3
    )
    var_om_cost = h2_produced_kg * variable_om_eur_per_kg + overload_deg_cost_eur
    shortage_cost = unserved_h2_kg * shortage_penalty_eur_per_kg
    term_pen_rate = (
        shortage_penalty_eur_per_kg
        if terminal_deficit_penalty_eur_per_kg is None
        else terminal_deficit_penalty_eur_per_kg
    )
    terminal_deficit_cost = terminal_deficit_kg * term_pen_rate

    total_station_cost = math.fsum(
        [
            el_elec_cost,
            comp_elec_cost,
            precool_elec_cost,
            water_cost,
            horizon_capex_eur,
            horizon_fixed_om_eur,
            var_om_cost,
        ]
    )
    total_system_cost = total_station_cost + shortage_cost + terminal_deficit_cost
    total_co2_kg = math.fsum(co2_kg_parts)
    total_grid_kwh = math.fsum(grid_total_kwh_parts)
    total_pv_kwh = math.fsum(pv_total_kwh_parts)
    prod_grid_kwh = math.fsum(prod_grid_kwh_parts)
    prod_pv_kwh = math.fsum(prod_pv_kwh_parts)

    if dispensed_h2_kg > 0.0:
        lcoh_el = el_elec_cost / dispensed_h2_kg
        lcoh_comp = comp_elec_cost / dispensed_h2_kg
        lcoh_pc = precool_elec_cost / dispensed_h2_kg
        lcoh_water = water_cost / dispensed_h2_kg
        lcoh_capex = horizon_capex_eur / dispensed_h2_kg
        lcoh_fom = horizon_fixed_om_eur / dispensed_h2_kg
        lcoh_vom = var_om_cost / dispensed_h2_kg
        lcoh_total = math.fsum(
            [lcoh_el, lcoh_comp, lcoh_pc, lcoh_water, lcoh_capex, lcoh_fom, lcoh_vom]
        )
        ci = total_co2_kg / dispensed_h2_kg
        rfnbo_compliant = ci <= RFNBO_MAX_CARBON_INTENSITY_KG_CO2E_PER_KG_H2
        ghg_savings_pct = (1.0 - ci / RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2) * 100.0
    else:
        lcoh_el = 0.0
        lcoh_comp = 0.0
        lcoh_pc = 0.0
        lcoh_water = 0.0
        lcoh_capex = 0.0
        lcoh_fom = 0.0
        lcoh_vom = 0.0
        lcoh_total = 0.0
        ci = 0.0
        rfnbo_compliant = False
        ghg_savings_pct = 0.0

    return {
        "total_cost_eur": total_system_cost,
        "total_station_cost_eur": total_station_cost,
        "shortage_cost_eur": shortage_cost,
        "terminal_deficit_cost_eur": terminal_deficit_cost,
        "electrolyser_electricity_cost_eur": el_elec_cost,
        "compression_electricity_cost_eur": comp_elec_cost,
        "precooling_electricity_cost_eur": precool_elec_cost,
        "water_cost_eur": water_cost,
        "capex_horizon_eur": horizon_capex_eur,
        "fixed_om_horizon_eur": horizon_fixed_om_eur,
        "variable_om_cost_eur": var_om_cost,
        "lcoh_electrolyser_electricity_eur_per_kg": lcoh_el,
        "lcoh_compression_electricity_eur_per_kg": lcoh_comp,
        "lcoh_precooling_electricity_eur_per_kg": lcoh_pc,
        "lcoh_water_eur_per_kg": lcoh_water,
        "lcoh_capex_eur_per_kg": lcoh_capex,
        "lcoh_fixed_om_eur_per_kg": lcoh_fom,
        "lcoh_variable_om_eur_per_kg": lcoh_vom,
        "lcoh_total_eur_per_kg": lcoh_total,
        "production_grid_import_kwh": prod_grid_kwh,
        "production_pv_self_consumed_kwh": prod_pv_kwh,
        "total_grid_import_kwh": total_grid_kwh,
        "total_pv_self_consumed_kwh": total_pv_kwh,
        "total_co2e_kg": total_co2_kg,
        "carbon_intensity_kg_co2e_per_kg_h2": ci,
        "rfnbo_threshold_kg_co2e_per_kg_h2": RFNBO_MAX_CARBON_INTENSITY_KG_CO2E_PER_KG_H2,
        "rfnbo_compliant": rfnbo_compliant,
        "rfnbo_ghg_savings_pct": ghg_savings_pct,
    }


def calculate_hydrogen_refueling_station(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run full SAE J2601 HRS thermodynamics, optimal dispatch, cascade, AFIR & LCOH model.

    Pure dict-in / dict-out entry point with strict validation and zero caller mutation.

    Key input fields:
    - ``h35_demand_kg`` / ``h70_demand_kg``: fleet refueling demand sequences (kg/step)
    - ``electricity_price_eur_per_kwh``: time-varying spot electricity prices (EUR/kWh)
    - ``pv_generation_kw``: optional on-site PV generation profile (kW)
    - ``dt_hours``: scalar or per-step timestep duration in hours (default 1.0)
    - ``electrolyser_max_power_kw``: rated electrolyser electrical power (default 3000 kW)
    - ``cascade_banks``: optional ordered LP/MP/HP bank specifications
    - ``grid_emission_factor_kg_co2e_per_kwh``: scalar or series (default 0.25)
    - Economic parameters: ``total_capex_eur``, ``discount_rate``, ``lifetime_years``,
      ``fixed_om_fraction_of_capex``, ``variable_om_eur_per_kg``,
      ``water_liters_per_kg``, ``water_cost_eur_per_m3``.
    """
    cfg = _require_mapping(params, "params")

    h35_raw = cfg.get("h35_demand_kg")
    h70_raw = cfg.get("h70_demand_kg")
    if h35_raw is None and h70_raw is None:
        raise ValueError(
            "At least one of h35_demand_kg or h70_demand_kg must be provided"
        )

    if h70_raw is not None:
        h70_demand = _require_sequence_floats(h70_raw, "h70_demand_kg", min_value=0.0)
        n_steps = len(h70_demand)
        h35_demand = (
            [0.0] * n_steps
            if h35_raw is None
            else _require_sequence_floats(
                h35_raw, "h35_demand_kg", expected_length=n_steps, min_value=0.0
            )
        )
    else:
        h35_demand = _require_sequence_floats(h35_raw, "h35_demand_kg", min_value=0.0)
        n_steps = len(h35_demand)
        h70_demand = [0.0] * n_steps

    total_demand_series = [h35_demand[t] + h70_demand[t] for t in range(n_steps)]

    grid_prices = _require_sequence_floats(
        cfg.get("electricity_price_eur_per_kwh"),
        "electricity_price_eur_per_kwh",
        expected_length=n_steps,
    )
    pv_kw = (
        [0.0] * n_steps
        if cfg.get("pv_generation_kw") is None
        else _require_sequence_floats(
            cfg.get("pv_generation_kw"),
            "pv_generation_kw",
            expected_length=n_steps,
            min_value=0.0,
        )
    )
    pv_prices = _expand_scalar_or_series(
        cfg.get("pv_opportunity_price_eur_per_kwh", 0.0),
        "pv_opportunity_price_eur_per_kwh",
        n_steps,
    )
    dt_series = _expand_scalar_or_series(
        cfg.get("dt_hours", 1.0), "dt_hours", n_steps, min_value=0.0, strict_min=True
    )
    amb_series = _expand_scalar_or_series(
        cfg.get("ambient_temp_c", 20.0),
        "ambient_temp_c",
        n_steps,
        min_value=-60.0,
        max_value=65.0,
    )
    grid_ef_series = _expand_scalar_or_series(
        cfg.get("grid_emission_factor_kg_co2e_per_kwh", 0.25),
        "grid_emission_factor_kg_co2e_per_kwh",
        n_steps,
        min_value=0.0,
    )
    pv_ef = _require_finite_float(
        cfg.get("pv_emission_factor_kg_co2e_per_kwh", 0.0),
        "pv_emission_factor_kg_co2e_per_kwh",
        min_value=0.0,
    )

    tank_temp_c = _require_finite_float(
        cfg.get("tank_temp_c", 25.0), "tank_temp_c", min_value=-40.0, max_value=65.0
    )
    tank_temp_k = tank_temp_c + KELVIN_OFFSET
    el_out_p = _require_finite_float(
        cfg.get("electrolyser_outlet_pressure_bar", 30.0),
        "electrolyser_outlet_pressure_bar",
        min_value=1.0,
        max_value=200.0,
    )
    eta_is = _require_finite_float(
        cfg.get("compressor_isentropic_efficiency", 0.75),
        "compressor_isentropic_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_mech = _require_finite_float(
        cfg.get("compressor_mechanical_efficiency", 0.92),
        "compressor_mechanical_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    el_max_kw = _require_finite_float(
        cfg.get("electrolyser_max_power_kw", 3_000.0),
        "electrolyser_max_power_kw",
        min_value=0.0,
        strict_min=True,
    )
    el_min_frac = _require_finite_float(
        cfg.get("electrolyser_min_load_fraction", 0.0),
        "electrolyser_min_load_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    el_sec_nom = _require_finite_float(
        cfg.get("electrolyser_sec_nominal_kwh_per_kg", 52.0),
        "electrolyser_sec_nominal_kwh_per_kg",
        min_value=1.0,
    )
    el_sec_ov = _require_finite_float(
        cfg.get("electrolyser_sec_overload_kwh_per_kg", 56.0),
        "electrolyser_sec_overload_kwh_per_kg",
        min_value=el_sec_nom,
    )
    ov_thresh = _require_finite_float(
        cfg.get("overload_threshold_fraction", 0.75),
        "overload_threshold_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    ov_deg_cost = _require_finite_float(
        cfg.get("overload_degradation_eur_per_kg", 0.0),
        "overload_degradation_eur_per_kg",
        min_value=0.0,
    )
    grid_cap_raw = cfg.get("grid_import_cap_kw")
    grid_cap_kw: float | None = (
        None
        if grid_cap_raw is None
        else _require_finite_float(grid_cap_raw, "grid_import_cap_kw", min_value=0.0)
    )
    eta_chg = _require_finite_float(
        cfg.get("charge_efficiency", 0.985),
        "charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_dis = _require_finite_float(
        cfg.get("discharge_efficiency", 0.99),
        "discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    retention_per_h = _require_finite_float(
        cfg.get("storage_retention_per_hour", 1.0),
        "storage_retention_per_hour",
        min_value=0.9,
        max_value=1.0,
    )
    shortage_penalty = _require_finite_float(
        cfg.get("shortage_penalty_eur_per_kg", 120.0),
        "shortage_penalty_eur_per_kg",
        min_value=0.0,
        strict_min=True,
    )

    water_l_per_kg = _require_finite_float(
        cfg.get("water_liters_per_kg", 9.0), "water_liters_per_kg", min_value=0.0
    )
    water_eur_per_m3 = _require_finite_float(
        cfg.get("water_cost_eur_per_m3", 2.5), "water_cost_eur_per_m3", min_value=0.0
    )
    var_om_eur_per_kg = _require_finite_float(
        cfg.get("variable_om_eur_per_kg", 0.15), "variable_om_eur_per_kg", min_value=0.0
    )
    total_capex_eur = _require_finite_float(
        cfg.get("total_capex_eur", 6_500_000.0), "total_capex_eur", min_value=0.0
    )
    discount_rate = _require_finite_float(
        cfg.get("discount_rate", 0.06), "discount_rate", min_value=0.0, max_value=0.5
    )
    lifetime_years = _require_finite_float(
        cfg.get("lifetime_years", 15.0),
        "lifetime_years",
        min_value=1.0,
        max_value=60.0,
    )
    fixed_om_frac = _require_finite_float(
        cfg.get("fixed_om_fraction_of_capex", 0.03),
        "fixed_om_fraction_of_capex",
        min_value=0.0,
        max_value=0.5,
    )
    h70_cap_kg_h = _require_finite_float(
        cfg.get("h70_dispenser_capacity_kg_per_h", 120.0),
        "h70_dispenser_capacity_kg_per_h",
        min_value=0.0,
    )
    h35_cap_kg_h = _require_finite_float(
        cfg.get("h35_dispenser_capacity_kg_per_h", 120.0),
        "h35_dispenser_capacity_kg_per_h",
        min_value=0.0,
    )
    delta_p_min = _require_finite_float(
        cfg.get("delta_p_min_bar", 20.0),
        "delta_p_min_bar",
        min_value=0.0,
        max_value=200.0,
    )
    h70_target_p = _require_finite_float(
        cfg.get("h70_target_pressure_bar", 700.0),
        "h70_target_pressure_bar",
        min_value=350.0,
        max_value=1000.0,
    )

    # Parse cascade banks & compute thermodynamic profile
    banks = _parse_cascade_banks(cfg.get("cascade_banks"), tank_temp_k, el_out_p)
    bank_comp_details: dict[str, dict[str, float]] = {}
    usable_mass_parts: list[float] = []
    init_usable_parts: list[float] = []
    weighted_sec_parts: list[float] = []

    for bank in banks:
        comp_detail = compute_compression_work_kwh_per_kg(
            el_out_p,
            bank.max_pressure_bar,
            inlet_temp_k=tank_temp_k,
            stages=bank.compression_stages,
            isentropic_efficiency=eta_is,
            mechanical_efficiency=eta_mech,
        )
        bank_comp_details[bank.name] = comp_detail
        usable_mass_parts.append(bank.usable_mass_kg)
        init_usable_parts.append(bank.initial_mass_kg - bank.min_mass_kg)
        weighted_sec_parts.append(
            bank.usable_mass_kg * comp_detail["specific_electrical_work_kwh_per_kg"]
        )

    total_usable_cap_kg = math.fsum(usable_mass_parts)
    init_usable_kg = math.fsum(init_usable_parts)
    avg_comp_sec = math.fsum(weighted_sec_parts) / total_usable_cap_kg

    # Terminal storage bounds (default: unconstrained [0.0, total_usable_cap_kg],
    # or caller-specified storage_terminal_min_kg / storage_terminal_max_kg)
    term_min_raw = cfg.get("storage_terminal_min_kg")
    term_max_raw = cfg.get("storage_terminal_max_kg")
    s_term_min = (
        0.0
        if term_min_raw is None
        else _require_finite_float(
            term_min_raw,
            "storage_terminal_min_kg",
            min_value=0.0,
            max_value=total_usable_cap_kg,
        )
    )
    s_term_max = (
        total_usable_cap_kg
        if term_max_raw is None
        else _require_finite_float(
            term_max_raw,
            "storage_terminal_max_kg",
            min_value=s_term_min,
            max_value=total_usable_cap_kg,
        )
    )

    water_var_cost_per_kg = (
        water_l_per_kg / 1_000.0
    ) * water_eur_per_m3 + var_om_eur_per_kg

    # Step 1: Exact optimal electrolyser + cascade buffer dispatch (Slope Trick DP)
    dispatch_res = optimize_electrolyser_dispatch(
        {
            "demand_kg": total_demand_series,
            "electricity_price_eur_per_kwh": grid_prices,
            "pv_generation_kw": pv_kw,
            "pv_opportunity_price_eur_per_kwh": pv_prices,
            "dt_hours": dt_series,
            "electrolyser_max_power_kw": el_max_kw,
            "electrolyser_min_load_fraction": el_min_frac,
            "electrolyser_sec_nominal_kwh_per_kg": el_sec_nom,
            "electrolyser_sec_overload_kwh_per_kg": el_sec_ov,
            "overload_threshold_fraction": ov_thresh,
            "overload_degradation_eur_per_kg": ov_deg_cost,
            "compression_sec_kwh_per_kg": avg_comp_sec,
            "variable_om_and_water_eur_per_kg": water_var_cost_per_kg,
            "grid_import_cap_kw": grid_cap_kw,
            "storage_min_kg": 0.0,
            "storage_max_kg": total_usable_cap_kg,
            "storage_initial_kg": init_usable_kg,
            "storage_terminal_min_kg": s_term_min,
            "storage_terminal_max_kg": s_term_max,
            "charge_efficiency": eta_chg,
            "discharge_efficiency": eta_dis,
            "storage_retention_per_hour": retention_per_h,
            "shortage_penalty_eur_per_kg": shortage_penalty,
        }
    )

    # Step 2: Simulate physical LP -> MP -> HP cascade dispensing on optimized production
    cascade_common: dict[str, Any] = {
        "h35_demand_kg": h35_demand,
        "h70_demand_kg": h70_demand,
        "dt_hours": dt_series,
        "cascade_banks": cfg.get("cascade_banks"),
        "ambient_temp_c": amb_series,
        "tank_temp_c": tank_temp_c,
        "delta_p_min_bar": delta_p_min,
        "h35_initial_pressure_bar": cfg.get("h35_initial_pressure_bar", 50.0),
        "h35_target_pressure_bar": cfg.get("h35_target_pressure_bar", 350.0),
        "h70_initial_pressure_bar": cfg.get("h70_initial_pressure_bar", 100.0),
        "h70_target_pressure_bar": h70_target_p,
        "h35_precool_temp_c": cfg.get(
            "h35_precool_temp_c", SAE_J2601_T20_PRECOOL_TEMP_C
        ),
        "h70_precool_temp_c": cfg.get(
            "h70_precool_temp_c", SAE_J2601_T40_PRECOOL_TEMP_C
        ),
        "chiller_carnot_efficiency": cfg.get("chiller_carnot_efficiency", 0.35),
        "precooler_standby_power_kw": cfg.get("precooler_standby_power_kw", 4.0),
        "h35_dispenser_capacity_kg_per_h": h35_cap_kg_h,
        "h70_dispenser_capacity_kg_per_h": h70_cap_kg_h,
        "electrolyser_outlet_pressure_bar": el_out_p,
        "compressor_isentropic_efficiency": eta_is,
        "compressor_mechanical_efficiency": eta_mech,
        "charge_efficiency": eta_chg,
        "discharge_efficiency": eta_dis,
        "storage_retention_per_hour": retention_per_h,
        "refill_priority": cfg.get("refill_priority", "hp_first"),
    }
    cascade_opt = simulate_cascade_dispensing(
        {**cascade_common, "h2_supply_kg": dispatch_res["h2_produced_kg"]}
    )

    # Step 3: Naive grid-only immediate-refill baseline (no PV, no tariff arbitrage)
    naive_sched = _compute_naive_grid_only_schedule(
        demand_kg=total_demand_series,
        dt_series=dt_series,
        el_max_kw=el_max_kw,
        el_min_frac=el_min_frac,
        el_sec_nom=el_sec_nom,
        el_sec_ov=el_sec_ov,
        ov_thresh=ov_thresh,
        comp_sec=avg_comp_sec,
        grid_cap_kw=grid_cap_kw,
        eta_chg=eta_chg,
        eta_dis=eta_dis,
        retention_per_h=retention_per_h,
        s_min=0.0,
        s_max=total_usable_cap_kg,
        s_init=init_usable_kg,
        s_term_min=s_term_min,
        s_term_max=s_term_max,
        grid_prices=grid_prices,
        var_cost=water_var_cost_per_kg,
        ov_deg_cost=ov_deg_cost,
    )
    cascade_base = simulate_cascade_dispensing(
        {**cascade_common, "h2_supply_kg": naive_sched["h2_produced_kg"]}
    )

    # Step 4: Economics (LCOH breakdown) & EU RFNBO carbon intensity
    horizon_hours = math.fsum(dt_series)
    horizon_fraction = horizon_hours / HOURS_PER_YEAR
    crf = _capital_recovery_factor(discount_rate, lifetime_years)
    horizon_capex_eur = total_capex_eur * crf * horizon_fraction
    horizon_fixed_om_eur = total_capex_eur * fixed_om_frac * horizon_fraction

    pv_avail_kwh = [pv_kw[t] * dt_series[t] for t in range(n_steps)]
    station_has_pv = [pv_kw[t] > 0.0 for t in range(n_steps)]
    grid_cap_kwh_series: list[float] | None = (
        None
        if grid_cap_kw is None
        else [grid_cap_kw * dt_series[t] for t in range(n_steps)]
    )
    opt_comp_kwh = [
        dispatch_res["h2_produced_kg"][t] * avg_comp_sec for t in range(n_steps)
    ]
    opt_el_kwh = [
        max(
            0.0,
            dispatch_res["pv_used_kwh"][t]
            + dispatch_res["grid_import_kwh"][t]
            - opt_comp_kwh[t],
        )
        for t in range(n_steps)
    ]
    base_comp_kwh = [
        naive_sched["h2_produced_kg"][t] * avg_comp_sec for t in range(n_steps)
    ]
    base_el_kwh = [
        max(0.0, naive_sched["grid_import_kwh"][t] - base_comp_kwh[t])
        for t in range(n_steps)
    ]

    raw_base_terminal_deficit_kg = max(
        0.0, s_term_min - naive_sched["final_storage_kg"]
    )
    base_terminal_deficit_kg = (
        0.0
        if raw_base_terminal_deficit_kg <= _EPS_MASS
        else raw_base_terminal_deficit_kg
    )
    max_pos_elec_price = max(
        [0.0, *grid_prices, *(pv_prices if any(station_has_pv) else ())]
    )
    max_storage_prod_cost_per_kg = (
        max_pos_elec_price * (el_sec_ov + avg_comp_sec)
        + water_var_cost_per_kg
        + ov_deg_cost
    ) / eta_chg
    terminal_deficit_penalty = max(shortage_penalty, max_storage_prod_cost_per_kg)

    opt_econ = _evaluate_lcoh_and_emissions(
        dispensed_h2_kg=cascade_opt["summary"]["total_dispensed_kg"],
        unserved_h2_kg=dispatch_res["summary"]["total_unserved_h2_kg"],
        shortage_penalty_eur_per_kg=shortage_penalty,
        h2_produced_kg=dispatch_res["summary"]["total_h2_produced_kg"],
        electrolyser_elec_kwh=opt_el_kwh,
        compression_kwh=opt_comp_kwh,
        precooling_kwh=cascade_opt["precooling_kwh"],
        pv_available_kwh=pv_avail_kwh,
        grid_import_cap_kwh=grid_cap_kwh_series,
        pv_prices=pv_prices,
        grid_prices=grid_prices,
        grid_ef_series=grid_ef_series,
        pv_ef=pv_ef,
        water_liters_per_kg=water_l_per_kg,
        water_cost_eur_per_m3=water_eur_per_m3,
        variable_om_eur_per_kg=var_om_eur_per_kg,
        overload_deg_cost_eur=dispatch_res["overload_degradation_cost_eur"],
        horizon_capex_eur=horizon_capex_eur,
        horizon_fixed_om_eur=horizon_fixed_om_eur,
        station_has_pv=station_has_pv,
    )
    base_econ = _evaluate_lcoh_and_emissions(
        dispensed_h2_kg=cascade_base["summary"]["total_dispensed_kg"],
        unserved_h2_kg=math.fsum(naive_sched["unserved_h2_kg"]),
        shortage_penalty_eur_per_kg=shortage_penalty,
        h2_produced_kg=math.fsum(naive_sched["h2_produced_kg"]),
        electrolyser_elec_kwh=base_el_kwh,
        compression_kwh=base_comp_kwh,
        precooling_kwh=cascade_base["precooling_kwh"],
        pv_available_kwh=[0.0] * n_steps,
        grid_import_cap_kwh=grid_cap_kwh_series,
        pv_prices=pv_prices,
        grid_prices=grid_prices,
        grid_ef_series=grid_ef_series,
        pv_ef=pv_ef,
        water_liters_per_kg=water_l_per_kg,
        water_cost_eur_per_m3=water_eur_per_m3,
        variable_om_eur_per_kg=var_om_eur_per_kg,
        overload_deg_cost_eur=naive_sched["overload_degradation_cost_eur"],
        horizon_capex_eur=horizon_capex_eur,
        horizon_fixed_om_eur=horizon_fixed_om_eur,
        station_has_pv=station_has_pv,
        terminal_deficit_kg=base_terminal_deficit_kg,
        terminal_deficit_penalty_eur_per_kg=terminal_deficit_penalty,
    )

    # Step 5: EU AFIR Art. 6 (Regulation 2023/1804) daily 700-bar adequacy
    horizon_days = horizon_hours / HOURS_PER_DAY
    el_rated_kg_per_day = (
        (el_max_kw * HOURS_PER_DAY)
        * (ov_thresh / el_sec_nom + (1.0 - ov_thresh) / el_sec_ov)
        * eta_chg
        * eta_dis
    )
    h70_dispenser_kg_per_day = h70_cap_kg_h * HOURS_PER_DAY
    has_h70_pressure_bank = (
        h70_target_p >= AFIR_ART6_REQUIRED_PRESSURE_BAR
        and banks[-1].max_pressure_bar
        >= max(AFIR_ART6_REQUIRED_PRESSURE_BAR, h70_target_p) + delta_p_min
    )
    afir_rated_h70_capacity_kg_per_day = (
        min(el_rated_kg_per_day, h70_dispenser_kg_per_day)
        if has_h70_pressure_bank and h70_cap_kg_h > 0.0
        else 0.0
    )
    observed_avg_daily_dispensed_kg = (
        cascade_opt["summary"]["total_dispensed_kg"] / horizon_days
        if horizon_days > 0.0
        else 0.0
    )
    observed_avg_daily_h70_kg = (
        cascade_opt["summary"]["total_dispensed_h70_kg"] / horizon_days
        if horizon_days > 0.0
        else 0.0
    )
    afir_compliant = (
        has_h70_pressure_bank
        and h70_cap_kg_h > 0.0
        and afir_rated_h70_capacity_kg_per_day >= AFIR_ART6_MIN_DAILY_CAPACITY_KG
    )

    # Step 6: Baseline delta KPIs
    total_pv_avail_kwh = math.fsum(pv_avail_kwh)
    cost_savings_eur = base_econ["total_cost_eur"] - opt_econ["total_cost_eur"]
    cost_savings_pct = (
        (cost_savings_eur / base_econ["total_cost_eur"]) * 100.0
        if base_econ["total_cost_eur"] > 0.0
        else 0.0
    )
    lcoh_delta = base_econ["lcoh_total_eur_per_kg"] - opt_econ["lcoh_total_eur_per_kg"]
    co2_reduction_kg = base_econ["total_co2e_kg"] - opt_econ["total_co2e_kg"]
    grid_import_reduction_kwh = (
        base_econ["total_grid_import_kwh"] - opt_econ["total_grid_import_kwh"]
    )
    pv_self_consumption_rate = (
        opt_econ["total_pv_self_consumed_kwh"] / total_pv_avail_kwh
        if total_pv_avail_kwh > 0.0
        else 0.0
    )

    # Reference thermodynamic snapshot at ambient mean & 700 bar
    mean_amb_c = math.fsum(amb_series) / n_steps
    ref_precool_h70 = compute_precooling_energy_kwh_per_kg(
        banks[-1].max_pressure_bar,
        h70_target_p,
        ambient_temp_c=mean_amb_c,
        precool_temp_c=cfg.get("h70_precool_temp_c", SAE_J2601_T40_PRECOOL_TEMP_C),
        carnot_efficiency_fraction=cfg.get("chiller_carnot_efficiency", 0.35),
    )

    return {
        "thermodynamics": {
            "tank_temp_k": tank_temp_k,
            "mean_ambient_temp_c": mean_amb_c,
            "z_at_700_bar_tank_temp": hydrogen_compressibility_z(700.0, tank_temp_k),
            "z_at_hp_max_pressure": hydrogen_compressibility_z(
                banks[-1].max_pressure_bar, tank_temp_k
            ),
            "weighted_average_compression_sec_kwh_per_kg": avg_comp_sec,
            "bank_compression": bank_comp_details,
            "reference_h70_precooling": ref_precool_h70,
        },
        "dispatch": dispatch_res,
        "cascade": cascade_opt,
        "economics": opt_econ,
        "baseline_grid_only": {
            "economics": base_econ,
            "cascade_summary": cascade_base["summary"],
            "final_storage_kg": naive_sched["final_storage_kg"],
            "dispatch_unserved_h2_kg": math.fsum(naive_sched["unserved_h2_kg"]),
            "terminal_storage_deficit_kg": base_terminal_deficit_kg,
        },
        "baseline_delta": {
            "cost_savings_eur": cost_savings_eur,
            "cost_savings_pct": cost_savings_pct,
            "lcoh_reduction_eur_per_kg": lcoh_delta,
            "co2e_reduction_kg": co2_reduction_kg,
            "grid_import_reduction_kwh": grid_import_reduction_kwh,
            "pv_self_consumption_rate": pv_self_consumption_rate,
        },
        "compliance": {
            "afir_art6_min_daily_capacity_kg": AFIR_ART6_MIN_DAILY_CAPACITY_KG,
            "afir_rated_h70_capacity_kg_per_day": afir_rated_h70_capacity_kg_per_day,
            "afir_has_h70_pressure_bank": has_h70_pressure_bank,
            "afir_h70_dispenser_present": h70_cap_kg_h > 0.0,
            "afir_capacity_adequacy_ratio": (
                afir_rated_h70_capacity_kg_per_day / AFIR_ART6_MIN_DAILY_CAPACITY_KG
            ),
            "afir_compliant": afir_compliant,
            "observed_avg_daily_dispensed_kg": observed_avg_daily_dispensed_kg,
            "observed_avg_daily_h70_kg": observed_avg_daily_h70_kg,
            "rfnbo_threshold_kg_co2e_per_kg_h2": (
                RFNBO_MAX_CARBON_INTENSITY_KG_CO2E_PER_KG_H2
            ),
            "rfnbo_carbon_intensity_kg_co2e_per_kg_h2": opt_econ[
                "carbon_intensity_kg_co2e_per_kg_h2"
            ],
            "rfnbo_compliant": opt_econ["rfnbo_compliant"],
            "rfnbo_ghg_savings_pct": opt_econ["rfnbo_ghg_savings_pct"],
        },
    }
