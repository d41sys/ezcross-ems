"""Airport eGSE & Electric Aircraft Turnaround Microgrid Flexibility Engine.

Pure calculation module (dict in / dict out, zero DB/IO/network/time side
effects, ``math.fsum`` for floating-point summation). The stdlib heuristics run
first; SciPy's HiGHS LP is the exact fallback when they find no schedule.

Models:
1. Flight-bank turnaround apron loads: non-shiftable 400 Hz Ground Power Unit
   (GPU) demand, ambient-temperature-dependent Pre-Conditioned Air (PCA)
   heating/cooling demand, regional electric aircraft high-power fast-charging
   turnaround deadlines, and displaced onboard APU Jet-A1 fuel & CO2e.
2. Shiftable eGSE fleet & regional electric aircraft charging coordination:
   exact uncoordinated ASAP plug-and-charge baseline vs price- and peak-aware
   convex smart scheduling (with EDF feeder-cap feasibility, optional V2G
   bidirectionality, and exact unserved turnaround energy tracking).
3. Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick
   with periodic renormalization) co-optimizing airport microgrid BESS against
   time-varying electricity spot/negative prices, terminal PV canopies, feeder
   import/export limits, peak demand charges (EUR/kW), asymmetric efficiencies,
   self-discharge, degradation cost, emergency reserve floors, and terminal SoC.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scipy.optimize import linprog as _linprog  # type: ignore[import-untyped]
from scipy.sparse import csc_matrix as _csc_matrix  # type: ignore[import-untyped]

# ---------------------------------------------------------------------------
# Physical & engineering defaults (ICAO Doc 9889 / EU airport benchmarks)
# ---------------------------------------------------------------------------

_JET_A1_CO2_KG_PER_KG_FUEL: float = 3.16
_DIESEL_CO2_KG_PER_LITER: float = 2.68
_DEFAULT_GRID_CO2_KG_PER_KWH: float = 0.295
_DEFAULT_PCA_COOL_SETPOINT_C: float = 22.0
_DEFAULT_PCA_HEAT_SETPOINT_C: float = 16.0
_DEFAULT_AMBIENT_TEMP_C: float = 15.0
_DEFAULT_EXPORT_PRICE_RATIO: float = 0.85

_AIRCRAFT_CLASS_DEFAULTS: dict[str, dict[str, float]] = {
    "narrow_body": {
        "gpu_kw": 45.0,
        "pca_vent_kw": 8.0,
        "pca_cool_slope_kw_per_c": 4.5,
        "pca_heat_slope_kw_per_c": 3.5,
        "pca_cop_cool": 3.0,
        "pca_cop_heat": 2.5,
        "pca_max_kw": 95.0,
        "apu_fuel_kg_per_hour": 110.0,
    },
    "wide_body": {
        "gpu_kw": 90.0,
        "pca_vent_kw": 18.0,
        "pca_cool_slope_kw_per_c": 9.0,
        "pca_heat_slope_kw_per_c": 7.0,
        "pca_cop_cool": 3.0,
        "pca_cop_heat": 2.5,
        "pca_max_kw": 210.0,
        "apu_fuel_kg_per_hour": 220.0,
    },
    "regional_turboprop": {
        "gpu_kw": 22.0,
        "pca_vent_kw": 4.0,
        "pca_cool_slope_kw_per_c": 2.2,
        "pca_heat_slope_kw_per_c": 1.8,
        "pca_cop_cool": 3.0,
        "pca_cop_heat": 2.5,
        "pca_max_kw": 45.0,
        "apu_fuel_kg_per_hour": 55.0,
    },
    "regional_electric": {
        "gpu_kw": 12.0,
        "pca_vent_kw": 3.0,
        "pca_cool_slope_kw_per_c": 1.8,
        "pca_heat_slope_kw_per_c": 1.5,
        "pca_cop_cool": 3.2,
        "pca_cop_heat": 2.6,
        "pca_max_kw": 35.0,
        "apu_fuel_kg_per_hour": 0.0,
    },
}

_EGSE_DIESEL_L_PER_KWH: dict[str, float] = {
    "baggage_tractor": 0.30,
    "pushback_tug": 0.34,
    "belt_loader": 0.28,
    "catering_truck": 0.32,
    "fuel_hydrant_truck": 0.31,
    "passenger_stair": 0.29,
}

_NUM_TOL: float = 1e-12
_FEAS_TOL: float = 1e-9
_RENORM_THRESHOLD: float = 1e-6
_MIN_RETENTION_FACTOR: float = 1e-12
_MAINT_VIOL_WEIGHT: float = 1e6


# ---------------------------------------------------------------------------
# Internal immutable data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _TurnaroundSpec:
    flight_id: str
    aircraft_class: str
    t_arr: int
    t_dep: int
    gpu_kw: float
    pca_enabled: bool
    pca_vent_kw: float
    pca_cool_slope_kw_per_c: float
    pca_heat_slope_kw_per_c: float
    pca_cool_setpoint_c: float
    pca_heat_setpoint_c: float
    pca_cop_cool: float
    pca_cop_heat: float
    pca_max_kw: float
    apu_fuel_kg_per_hour: float
    charge_energy_kwh: float
    charge_p_max_kw: float
    charge_efficiency: float


@dataclass(frozen=True)
class _ShiftableSession:
    session_id: str
    category: str  # "aircraft" or "egse"
    equipment_type: str
    t_arr: int
    t_dep: int
    required_batt_kwh: float
    required_ac_kwh: float
    p_charge_max_kw: float
    charge_efficiency: float
    diesel_equiv_l_per_kwh: float


@dataclass(frozen=True)
class _V2GSession:
    session_id: str
    equipment_type: str
    t_arr: int
    t_dep: int
    battery_capacity_kwh: float
    soc_init: float
    soc_target: float
    soc_min: float
    soc_max: float
    p_charge_max_kw: float
    p_discharge_max_kw: float
    charge_efficiency: float
    discharge_efficiency: float
    degradation_eur_per_kwh: float
    diesel_equiv_l_per_kwh: float


@dataclass(frozen=True)
class _BessConfig:
    capacity_kwh: float
    p_charge_max_kw: float
    p_discharge_max_kw: float
    soc_init: float
    soc_min: float
    soc_max: float
    emergency_reserve_soc: float
    effective_soc_min: float
    soc_terminal_min: float
    soc_terminal_max: float
    eta_charge: float
    eta_discharge: float
    self_discharge_per_hour: float
    charge_degradation_eur_per_kwh: float
    discharge_degradation_eur_per_kwh: float
    peak_demand_charge_eur_per_kw: float
    existing_peak_kw: float


@dataclass(frozen=True)
class _StepHull:
    de_min: float
    de_max: float
    cost_at_min: float
    # Each tuple is (slope_eur_per_kwh, width_kwh) in ascending slope order
    segments: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class _SinglePassSolution:
    feasible: bool
    objective_eur: float
    energy_cost_eur: float
    degradation_cost_eur: float
    peak_demand_cost_eur: float
    peak_import_kw: float
    bess_charge_kw: list[float]
    bess_discharge_kw: list[float]
    soc_trajectory: list[float]
    energy_kwh_trajectory: list[float]
    grid_import_kw: list[float]
    grid_export_kw: list[float]
    renormalization_count: int


@dataclass(frozen=True)
class _FlexProfiles:
    """Coordinated session schedule (kW per step over each session window)."""

    unidir_kw: list[list[float]]
    unidir_delivered_ac_kwh: list[float]
    v2g_charge_kw: list[list[float]]
    v2g_discharge_kw: list[list[float]]
    v2g_delivered_batt_kwh: list[float]
    v2g_degradation_eur: float


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------


def _require_mapping(obj: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(obj, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return obj


def _require_bool(val: Any, name: str) -> bool:
    if not isinstance(val, bool):
        raise ValueError(f"{name} must be a bool")
    return val


def _require_int(
    val: Any,
    name: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be an integer (not bool)")
    if min_val is not None and val < min_val:
        raise ValueError(f"{name} must be >= {min_val}, got {val}")
    if max_val is not None and val > max_val:
        raise ValueError(f"{name} must be <= {max_val}, got {val}")
    return val


def _require_float(
    val: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a finite real number (not bool)")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {val!r}")
    if min_val is not None:
        if strict_min and fval <= min_val:
            raise ValueError(f"{name} must be > {min_val}, got {fval}")
        if not strict_min and fval < min_val:
            raise ValueError(f"{name} must be >= {min_val}, got {fval}")
    if max_val is not None:
        if strict_max and fval >= max_val:
            raise ValueError(f"{name} must be < {max_val}, got {fval}")
        if not strict_max and fval > max_val:
            raise ValueError(f"{name} must be <= {max_val}, got {fval}")
    return fval


def _require_float_sequence(
    val: Any,
    name: str,
    expected_len: int | None = None,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
) -> list[float]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if len(val) == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_len is not None and len(val) != expected_len:
        raise ValueError(
            f"{name} length mismatch: expected {expected_len}, got {len(val)}"
        )
    out: list[float] = []
    for idx, item in enumerate(val):
        out.append(
            _require_float(
                item,
                f"{name}[{idx}]",
                min_val=min_val,
                max_val=max_val,
                strict_min=strict_min,
            )
        )
    return out


def _expand_scalar_or_series(
    val: Any,
    name: str,
    horizon: int,
    *,
    default: float | None = None,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
) -> list[float]:
    if val is None:
        if default is None:
            raise ValueError(f"{name} is required")
        return [default] * horizon
    if isinstance(val, (str, bytes)):
        raise ValueError(f"{name} must be a number or sequence of numbers")
    if isinstance(val, Sequence):
        return _require_float_sequence(
            val,
            name,
            expected_len=horizon,
            min_val=min_val,
            max_val=max_val,
            strict_min=strict_min,
        )
    scalar = _require_float(
        val,
        name,
        min_val=min_val,
        max_val=max_val,
        strict_min=strict_min,
    )
    return [scalar] * horizon


def _expand_optional_limit_series(
    val: Any,
    name: str,
    horizon: int,
) -> list[float] | None:
    if val is None:
        return None
    return _expand_scalar_or_series(val, name, horizon, min_val=0.0)


def _resolve_export_prices(
    import_prices: Sequence[float],
    export_prices_raw: Any,
    export_price_ratio_raw: Any,
    export_spread_raw: Any,
) -> list[float]:
    horizon = len(import_prices)
    if export_prices_raw is not None:
        export_prices = _require_float_sequence(
            export_prices_raw,
            "export_prices_eur_per_kwh",
            expected_len=horizon,
        )
        for idx, (p_imp, p_exp) in enumerate(
            zip(import_prices, export_prices, strict=True)
        ):
            if p_exp > p_imp + _FEAS_TOL:
                raise ValueError(
                    f"export_prices_eur_per_kwh[{idx}] ({p_exp}) cannot exceed "
                    f"import_prices_eur_per_kwh[{idx}] ({p_imp})"
                )
            if p_exp > p_imp:
                export_prices[idx] = p_imp
        return export_prices

    if export_spread_raw is not None:
        spread = _require_float(
            export_spread_raw,
            "export_spread_eur_per_kwh",
            min_val=0.0,
        )
        return [p - spread for p in import_prices]

    ratio = (
        _DEFAULT_EXPORT_PRICE_RATIO
        if export_price_ratio_raw is None
        else _require_float(
            export_price_ratio_raw,
            "export_price_ratio",
            min_val=0.0,
            max_val=1.0,
        )
    )
    # Guard negative import prices so export_price <= import_price always holds
    return [min(p, p * ratio) for p in import_prices]


# ---------------------------------------------------------------------------
# Section 1: Flight-Bank Turnaround Apron Loads (400 Hz GPU, PCA, Electric AC)
# ---------------------------------------------------------------------------


def _parse_turnarounds(
    raw_turnarounds: Any,
    horizon: int,
    dt_hours: Sequence[float],
    *,
    allow_unserved_energy: bool,
) -> list[_TurnaroundSpec]:
    if raw_turnarounds is None:
        return []
    if isinstance(raw_turnarounds, (str, bytes)) or not isinstance(
        raw_turnarounds, Sequence
    ):
        raise ValueError("turnarounds must be a sequence of turnaround dicts")

    specs: list[_TurnaroundSpec] = []
    for idx, item in enumerate(raw_turnarounds):
        m = _require_mapping(item, f"turnarounds[{idx}]")
        flight_id_raw = m.get("flight_id", f"FLT-{idx + 1:04d}")
        if not isinstance(flight_id_raw, str) or not flight_id_raw.strip():
            raise ValueError(f"turnarounds[{idx}].flight_id must be a non-empty string")
        ac_class = m.get("aircraft_class", "narrow_body")
        if not isinstance(ac_class, str) or ac_class not in _AIRCRAFT_CLASS_DEFAULTS:
            allowed = ", ".join(sorted(_AIRCRAFT_CLASS_DEFAULTS))
            raise ValueError(
                f"turnarounds[{idx}].aircraft_class must be one of {{{allowed}}}, "
                f"got {ac_class!r}"
            )
        defaults = _AIRCRAFT_CLASS_DEFAULTS[ac_class]

        t_arr = _require_int(
            m.get("t_arr"), f"turnarounds[{idx}].t_arr", min_val=0, max_val=horizon - 1
        )
        t_dep = _require_int(
            m.get("t_dep"),
            f"turnarounds[{idx}].t_dep",
            min_val=t_arr + 1,
            max_val=horizon,
        )

        gpu_kw = (
            defaults["gpu_kw"]
            if m.get("gpu_kw") is None
            else _require_float(
                m.get("gpu_kw"), f"turnarounds[{idx}].gpu_kw", min_val=0.0
            )
        )
        pca_enabled = _require_bool(
            m.get("pca_enabled", True), f"turnarounds[{idx}].pca_enabled"
        )
        pca_vent_kw = (
            defaults["pca_vent_kw"]
            if m.get("pca_vent_kw") is None
            else _require_float(
                m.get("pca_vent_kw"), f"turnarounds[{idx}].pca_vent_kw", min_val=0.0
            )
        )
        pca_cool_slope = (
            defaults["pca_cool_slope_kw_per_c"]
            if m.get("pca_cool_slope_kw_per_c") is None
            else _require_float(
                m.get("pca_cool_slope_kw_per_c"),
                f"turnarounds[{idx}].pca_cool_slope_kw_per_c",
                min_val=0.0,
            )
        )
        pca_heat_slope = (
            defaults["pca_heat_slope_kw_per_c"]
            if m.get("pca_heat_slope_kw_per_c") is None
            else _require_float(
                m.get("pca_heat_slope_kw_per_c"),
                f"turnarounds[{idx}].pca_heat_slope_kw_per_c",
                min_val=0.0,
            )
        )
        pca_cool_sp = (
            _DEFAULT_PCA_COOL_SETPOINT_C
            if m.get("pca_cool_setpoint_c") is None
            else _require_float(
                m.get("pca_cool_setpoint_c"), f"turnarounds[{idx}].pca_cool_setpoint_c"
            )
        )
        pca_heat_sp = (
            _DEFAULT_PCA_HEAT_SETPOINT_C
            if m.get("pca_heat_setpoint_c") is None
            else _require_float(
                m.get("pca_heat_setpoint_c"), f"turnarounds[{idx}].pca_heat_setpoint_c"
            )
        )
        if pca_heat_sp > pca_cool_sp:
            raise ValueError(
                f"turnarounds[{idx}].pca_heat_setpoint_c ({pca_heat_sp}) cannot "
                f"exceed pca_cool_setpoint_c ({pca_cool_sp})"
            )
        pca_cop_cool = (
            defaults["pca_cop_cool"]
            if m.get("pca_cop_cool") is None
            else _require_float(
                m.get("pca_cop_cool"),
                f"turnarounds[{idx}].pca_cop_cool",
                min_val=0.0,
                strict_min=True,
            )
        )
        pca_cop_heat = (
            defaults["pca_cop_heat"]
            if m.get("pca_cop_heat") is None
            else _require_float(
                m.get("pca_cop_heat"),
                f"turnarounds[{idx}].pca_cop_heat",
                min_val=0.0,
                strict_min=True,
            )
        )
        pca_max_kw = (
            defaults["pca_max_kw"]
            if m.get("pca_max_kw") is None
            else _require_float(
                m.get("pca_max_kw"), f"turnarounds[{idx}].pca_max_kw", min_val=0.0
            )
        )
        apu_fuel = (
            defaults["apu_fuel_kg_per_hour"]
            if m.get("apu_fuel_kg_per_hour") is None
            else _require_float(
                m.get("apu_fuel_kg_per_hour"),
                f"turnarounds[{idx}].apu_fuel_kg_per_hour",
                min_val=0.0,
            )
        )

        # Regional electric aircraft charging requirement
        energy_raw = m.get("energy_kwh", m.get("charge_energy_kwh", 0.0))
        charge_energy_kwh = _require_float(
            energy_raw, f"turnarounds[{idx}].energy_kwh", min_val=0.0
        )
        p_max_raw = m.get("p_max_kw", m.get("charge_p_max_kw", 0.0))
        charge_p_max_kw = _require_float(
            p_max_raw, f"turnarounds[{idx}].p_max_kw", min_val=0.0
        )
        charge_eff = _require_float(
            m.get("charge_efficiency", 0.94),
            f"turnarounds[{idx}].charge_efficiency",
            min_val=0.0,
            max_val=1.0,
            strict_min=True,
        )

        if charge_energy_kwh > 0.0:
            window_hours = math.fsum(dt_hours[t_arr:t_dep])
            max_deliverable = charge_p_max_kw * charge_eff * window_hours
            if (
                not allow_unserved_energy
                and charge_energy_kwh > max_deliverable + _FEAS_TOL
            ):
                raise ValueError(
                    f"turnarounds[{idx}] ({flight_id_raw}) deadline infeasible: "
                    f"required {charge_energy_kwh:.4f} kWh exceeds max deliverable "
                    f"{max_deliverable:.4f} kWh in [{t_arr}, {t_dep})"
                )

        specs.append(
            _TurnaroundSpec(
                flight_id=flight_id_raw,
                aircraft_class=ac_class,
                t_arr=t_arr,
                t_dep=t_dep,
                gpu_kw=gpu_kw,
                pca_enabled=pca_enabled,
                pca_vent_kw=pca_vent_kw,
                pca_cool_slope_kw_per_c=pca_cool_slope,
                pca_heat_slope_kw_per_c=pca_heat_slope,
                pca_cool_setpoint_c=pca_cool_sp,
                pca_heat_setpoint_c=pca_heat_sp,
                pca_cop_cool=pca_cop_cool,
                pca_cop_heat=pca_cop_heat,
                pca_max_kw=pca_max_kw,
                apu_fuel_kg_per_hour=apu_fuel,
                charge_energy_kwh=charge_energy_kwh,
                charge_p_max_kw=charge_p_max_kw,
                charge_efficiency=charge_eff,
            )
        )
    return specs


def _compute_apron_loads_from_specs(
    specs: Sequence[_TurnaroundSpec],
    horizon: int,
    dt_hours: Sequence[float],
    ambient_temp_c: Sequence[float],
    jet_a1_co2_kg_per_kg: float,
) -> dict[str, Any]:
    gpu_kw = [0.0] * horizon
    pca_kw = [0.0] * horizon
    active_count = [0] * horizon
    apu_fuel_terms: list[float] = []
    aircraft_sessions: list[dict[str, Any]] = []

    for spec in specs:
        window_hours = math.fsum(dt_hours[spec.t_arr : spec.t_dep])
        if spec.apu_fuel_kg_per_hour > 0.0:
            apu_fuel_terms.append(spec.apu_fuel_kg_per_hour * window_hours)

        for t in range(spec.t_arr, spec.t_dep):
            active_count[t] += 1
            gpu_kw[t] = math.fsum((gpu_kw[t], spec.gpu_kw))
            if spec.pca_enabled:
                temp = ambient_temp_c[t]
                cool_kw = (
                    max(0.0, temp - spec.pca_cool_setpoint_c)
                    * spec.pca_cool_slope_kw_per_c
                    / spec.pca_cop_cool
                )
                heat_kw = (
                    max(0.0, spec.pca_heat_setpoint_c - temp)
                    * spec.pca_heat_slope_kw_per_c
                    / spec.pca_cop_heat
                )
                unit_pca = min(
                    spec.pca_max_kw, math.fsum((spec.pca_vent_kw, cool_kw, heat_kw))
                )
                pca_kw[t] = math.fsum((pca_kw[t], unit_pca))

        if spec.charge_energy_kwh > 0.0:
            aircraft_sessions.append(
                {
                    "session_id": spec.flight_id,
                    "aircraft_class": spec.aircraft_class,
                    "t_arr": spec.t_arr,
                    "t_dep": spec.t_dep,
                    "energy_kwh": spec.charge_energy_kwh,
                    "p_max_kw": spec.charge_p_max_kw,
                    "charge_efficiency": spec.charge_efficiency,
                }
            )

    total_apron_fixed_kw = [
        math.fsum((g, p)) for g, p in zip(gpu_kw, pca_kw, strict=True)
    ]
    total_gpu_kwh = math.fsum(g * dt for g, dt in zip(gpu_kw, dt_hours, strict=True))
    total_pca_kwh = math.fsum(p * dt for p, dt in zip(pca_kw, dt_hours, strict=True))
    avoided_apu_jet_fuel_kg = math.fsum(apu_fuel_terms)
    avoided_apu_co2_kg = avoided_apu_jet_fuel_kg * jet_a1_co2_kg_per_kg

    return {
        "gpu_kw": gpu_kw,
        "pca_kw": pca_kw,
        "apron_fixed_kw": total_apron_fixed_kw,
        "active_aircraft_count": active_count,
        "total_gpu_kwh": total_gpu_kwh,
        "total_pca_kwh": total_pca_kwh,
        "peak_apron_fixed_kw": max(total_apron_fixed_kw, default=0.0),
        "avoided_apu_jet_fuel_kg": avoided_apu_jet_fuel_kg,
        "avoided_apu_co2_kg": avoided_apu_co2_kg,
        "aircraft_charging_sessions": aircraft_sessions,
    }


def calculate_turnaround_apron_loads(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute per-step 400 Hz GPU, ambient-temp PCA, and avoided APU emissions.

    Args:
        params: Mapping with keys:
            - ``horizon`` (int, >= 1) OR inferred from ``ambient_temp_c``.
            - ``dt_hours`` (float or sequence of floats > 0, default 1.0).
            - ``ambient_temp_c`` (float or sequence of floats, °C, default 15.0).
            - ``turnarounds`` (sequence of turnaround dicts).
            - ``allow_unserved_energy`` (bool, default False).
            - ``jet_a1_co2_kg_per_kg`` (float >= 0, default 3.16).

    Returns:
        Dict containing ``gpu_kw``, ``pca_kw``, ``apron_fixed_kw``,
        ``active_aircraft_count``, energy totals (kWh), ``avoided_apu_jet_fuel_kg``,
        ``avoided_apu_co2_kg``, and extracted ``aircraft_charging_sessions``.
    """
    cfg = _require_mapping(params, "params")
    ambient_raw = cfg.get("ambient_temp_c")
    horizon_raw = cfg.get("horizon")

    if horizon_raw is not None:
        horizon = _require_int(horizon_raw, "horizon", min_val=1)
    elif (
        ambient_raw is not None
        and not isinstance(ambient_raw, (str, bytes))
        and isinstance(ambient_raw, Sequence)
    ):
        if len(ambient_raw) == 0:
            raise ValueError("ambient_temp_c must be non-empty")
        horizon = len(ambient_raw)
    else:
        raise ValueError("horizon or sequence ambient_temp_c must be provided")

    dt_hours = _expand_scalar_or_series(
        cfg.get("dt_hours"),
        "dt_hours",
        horizon,
        default=1.0,
        min_val=0.0,
        strict_min=True,
    )
    ambient_temp_c = _expand_scalar_or_series(
        ambient_raw, "ambient_temp_c", horizon, default=_DEFAULT_AMBIENT_TEMP_C
    )
    allow_unserved = _require_bool(
        cfg.get("allow_unserved_energy", False), "allow_unserved_energy"
    )
    jet_a1_ef = _require_float(
        cfg.get("jet_a1_co2_kg_per_kg", _JET_A1_CO2_KG_PER_KG_FUEL),
        "jet_a1_co2_kg_per_kg",
        min_val=0.0,
    )

    specs = _parse_turnarounds(
        cfg.get("turnarounds"),
        horizon,
        dt_hours,
        allow_unserved_energy=allow_unserved,
    )
    return _compute_apron_loads_from_specs(
        specs, horizon, dt_hours, ambient_temp_c, jet_a1_ef
    )


# ---------------------------------------------------------------------------
# Section 2: Exact O(T log T) Two-Heap Slope Trick BESS + Peak Co-Optimizer
# ---------------------------------------------------------------------------


def _strip_rect_vertices(
    p_c_max: float,
    p_d_max: float,
    u_lo: float,
    u_hi: float,
) -> list[tuple[float, float]]:
    """Return vertices of [0, p_c_max] x [0, p_d_max] intersected with u_lo <= pc - pd <= u_hi."""
    lo = max(u_lo, -p_d_max)
    hi = min(u_hi, p_c_max)
    if lo > hi + 1e-13:
        return []
    if lo > hi:
        mid = 0.5 * (lo + hi)
        lo = mid
        hi = mid

    pts: list[tuple[float, float]] = []
    # Rectangle corners inside strip
    for pc, pd in (
        (0.0, 0.0),
        (p_c_max, 0.0),
        (0.0, p_d_max),
        (p_c_max, p_d_max),
    ):
        u = pc - pd
        if lo - 1e-13 <= u <= hi + 1e-13:
            pts.append((pc, pd))

    # Strip boundary intersections with rectangle edges
    bounds = (lo,) if abs(hi - lo) <= 1e-14 else (lo, hi)
    for v in bounds:
        # pd = 0 -> pc = v
        if -1e-13 <= v <= p_c_max + 1e-13:
            pts.append((max(0.0, min(p_c_max, v)), 0.0))
        # pd = p_d_max -> pc = p_d_max + v
        pc_top = p_d_max + v
        if -1e-13 <= pc_top <= p_c_max + 1e-13:
            pts.append((max(0.0, min(p_c_max, pc_top)), p_d_max))
        # pc = 0 -> pd = -v
        pd_left = -v
        if -1e-13 <= pd_left <= p_d_max + 1e-13:
            pts.append((0.0, max(0.0, min(p_d_max, pd_left))))
        # pc = p_c_max -> pd = p_c_max - v
        pd_right = p_c_max - v
        if -1e-13 <= pd_right <= p_d_max + 1e-13:
            pts.append((p_c_max, max(0.0, min(p_d_max, pd_right))))

    return pts


def _compute_step_hull(
    net_load_kw: float,
    c_imp: float,
    c_exp: float,
    dt: float,
    p_c_max: float,
    p_d_max: float,
    eta_c: float,
    eta_d: float,
    d_c: float,
    d_d: float,
    g_lo: float,
    g_hi: float,
) -> _StepHull | None:
    """Compute exact lower convex hull of single-step LP cost h_t(delta_E)."""
    u_lo = g_lo - net_load_kw
    u_hi = g_hi - net_load_kw
    if u_lo > u_hi + 1e-13:
        return None
    if u_lo > u_hi:
        mid = 0.5 * (u_lo + u_hi)
        u_lo = mid
        u_hi = mid

    u_zero = -net_load_kw
    inv_eta_d = 1.0 / eta_d
    candidates: list[tuple[float, float]] = []

    # Export region: g <= 0  <=>  pc - pd <= -net_load_kw
    exp_hi = min(u_hi, u_zero)
    if u_lo <= exp_hi + 1e-13:
        for pc, pd in _strip_rect_vertices(p_c_max, p_d_max, u_lo, exp_hi):
            de = (eta_c * pc - inv_eta_d * pd) * dt
            g = net_load_kw + pc - pd
            cost = (c_exp * g + d_c * pc + d_d * pd) * dt
            candidates.append((de, cost))

    # Import region: g >= 0  <=>  pc - pd >= -net_load_kw
    imp_lo = max(u_lo, u_zero)
    if imp_lo <= u_hi + 1e-13:
        for pc, pd in _strip_rect_vertices(p_c_max, p_d_max, imp_lo, u_hi):
            de = (eta_c * pc - inv_eta_d * pd) * dt
            g = net_load_kw + pc - pd
            cost = (c_imp * g + d_c * pc + d_d * pd) * dt
            candidates.append((de, cost))

    if not candidates:
        return None

    candidates.sort(key=lambda pt: (pt[0], pt[1]))
    # Deduplicate identical delta_E keeping minimum cost
    dedup: list[tuple[float, float]] = [candidates[0]]
    for x, y in candidates[1:]:
        prev_x, prev_y = dedup[-1]
        if abs(x - prev_x) <= 1e-13 * max(1.0, abs(x), abs(prev_x)):
            if y < prev_y:
                dedup[-1] = (prev_x, y)
        else:
            dedup.append((x, y))

    # Lower convex hull (Andrew's monotone chain with slope check)
    hull: list[tuple[float, float]] = []
    for pt in dedup:
        while len(hull) >= 2:
            x0, y0 = hull[-2]
            x1, y1 = hull[-1]
            x2, y2 = pt
            # Slope comparison: pop middle point if non-strictly-convex
            s01 = (y1 - y0) / (x1 - x0)
            s12 = (y2 - y1) / (x2 - x1)
            if s12 <= s01 + 1e-13 * max(1.0, abs(s01), abs(s12)):
                hull.pop()
            else:
                break
        hull.append(pt)

    segments: list[tuple[float, float]] = []
    for idx in range(len(hull) - 1):
        x0, y0 = hull[idx]
        x1, y1 = hull[idx + 1]
        width = x1 - x0
        if width > 1e-15:
            segments.append(((y1 - y0) / width, width))

    return _StepHull(
        de_min=hull[0][0],
        de_max=hull[-1][0],
        cost_at_min=hull[0][1],
        segments=tuple(segments),
    )


def _recover_step_dispatch(
    delta_e: float,
    net_load_kw: float,
    c_imp: float,
    c_exp: float,
    dt: float,
    p_c_max: float,
    p_d_max: float,
    eta_c: float,
    eta_d: float,
    d_c: float,
    d_d: float,
    g_lo: float,
    g_hi: float,
) -> tuple[float, float, float, float]:
    """Recover exact optimal (p_c, p_d, g_imp, g_exp) for a given delta_E at step t."""
    delta_rate = delta_e / dt
    inv_eta_c = 1.0 / eta_c
    inv_eta_d = 1.0 / eta_d
    alpha = inv_eta_c * inv_eta_d - 1.0

    # Feasible interval for p_d given eta_c * p_c - p_d / eta_d = delta_rate
    pd_lo = max(0.0, -eta_d * delta_rate)
    pd_hi = min(p_d_max, eta_d * (eta_c * p_c_max - delta_rate))

    if alpha > 1e-15:
        base_g = net_load_kw + delta_rate * inv_eta_c
        if math.isfinite(g_lo):
            pd_lo = max(pd_lo, (g_lo - base_g) / alpha)
        if math.isfinite(g_hi):
            pd_hi = min(pd_hi, (g_hi - base_g) / alpha)

    if pd_lo > pd_hi:
        mid = 0.5 * (pd_lo + pd_hi)
        pd_lo = max(0.0, min(p_d_max, mid))
        pd_hi = pd_lo

    cand_pds: list[float] = [pd_lo, pd_hi]
    if alpha > 1e-15:
        pd_zero = (-net_load_kw - delta_rate * inv_eta_c) / alpha
        if pd_lo < pd_zero < pd_hi:
            cand_pds.append(pd_zero)

    best_cost = math.inf
    best_pc = 0.0
    best_pd = 0.0
    for pd_cand in cand_pds:
        pd = max(0.0, min(p_d_max, pd_cand))
        pc = max(0.0, min(p_c_max, (delta_rate + pd * inv_eta_d) * inv_eta_c))
        g = net_load_kw + pc - pd
        g_cost = c_imp * g if g >= 0.0 else c_exp * g
        cost = (g_cost + d_c * pc + d_d * pd) * dt
        if cost < best_cost - 1e-15 or (
            abs(cost - best_cost) <= 1e-15 and pd < best_pd
        ):
            best_cost = cost
            best_pc = pc
            best_pd = pd

    g_net = net_load_kw + best_pc - best_pd
    g_imp = g_net if g_net > 0.0 else 0.0
    g_exp = -g_net if g_net < 0.0 else 0.0
    return best_pc, best_pd, g_imp, g_exp


def _compute_maintenance_step_hull(
    net_load_kw: float,
    dt: float,
    p_c_max: float,
    p_d_max: float,
    eta_c: float,
    eta_d: float,
    g_lo: float,
    g_hi: float,
    target_g_lo: float,
    target_g_hi: float,
    act_weight: float,
) -> _StepHull | None:
    """Compute exact lower convex hull for price-blind minimal-violation SoC maintenance."""
    u_lo = g_lo - net_load_kw
    u_hi = g_hi - net_load_kw
    if u_lo > u_hi + 1e-13:
        return None
    if u_lo > u_hi:
        mid = 0.5 * (u_lo + u_hi)
        u_lo = mid
        u_hi = mid

    u_exp = target_g_lo - net_load_kw
    u_imp = target_g_hi - net_load_kw
    inv_eta_d = 1.0 / eta_d
    candidates: list[tuple[float, float]] = []

    def _collect_strip(s_lo: float, s_hi: float) -> None:
        if s_lo > s_hi + 1e-13:
            return
        if s_lo > s_hi:
            m = 0.5 * (s_lo + s_hi)
            s_lo = m
            s_hi = m
        for pc, pd in _strip_rect_vertices(p_c_max, p_d_max, s_lo, s_hi):
            de = (eta_c * pc - inv_eta_d * pd) * dt
            g = net_load_kw + pc - pd
            v_imp = max(0.0, g - target_g_hi) if math.isfinite(target_g_hi) else 0.0
            v_exp = max(0.0, target_g_lo - g) if math.isfinite(target_g_lo) else 0.0
            cost = (_MAINT_VIOL_WEIGHT * (v_imp + v_exp) + act_weight * (pc + pd)) * dt
            candidates.append((de, cost))

    if math.isfinite(u_exp):
        _collect_strip(u_lo, min(u_hi, u_exp))
    _collect_strip(max(u_lo, u_exp), min(u_hi, u_imp))
    if math.isfinite(u_imp):
        _collect_strip(max(u_lo, u_imp), u_hi)

    if not candidates:
        return None

    candidates.sort(key=lambda pt: (pt[0], pt[1]))
    dedup: list[tuple[float, float]] = [candidates[0]]
    for x, y in candidates[1:]:
        prev_x, prev_y = dedup[-1]
        if abs(x - prev_x) <= 1e-13 * max(1.0, abs(x), abs(prev_x)):
            if y < prev_y:
                dedup[-1] = (prev_x, y)
        else:
            dedup.append((x, y))

    hull: list[tuple[float, float]] = []
    for pt in dedup:
        while len(hull) >= 2:
            x0, y0 = hull[-2]
            x1, y1 = hull[-1]
            x2, y2 = pt
            s01 = (y1 - y0) / (x1 - x0)
            s12 = (y2 - y1) / (x2 - x1)
            if s12 <= s01 + 1e-13 * max(1.0, abs(s01), abs(s12)):
                hull.pop()
            else:
                break
        hull.append(pt)

    segments: list[tuple[float, float]] = []
    for idx in range(len(hull) - 1):
        x0, y0 = hull[idx]
        x1, y1 = hull[idx + 1]
        width = x1 - x0
        if width > 1e-15:
            segments.append(((y1 - y0) / width, width))

    return _StepHull(
        de_min=hull[0][0],
        de_max=hull[-1][0],
        cost_at_min=hull[0][1],
        segments=tuple(segments),
    )


def _recover_maintenance_step_dispatch(
    delta_e: float,
    net_load_kw: float,
    dt: float,
    p_c_max: float,
    p_d_max: float,
    eta_c: float,
    eta_d: float,
    g_lo: float,
    g_hi: float,
    target_g_lo: float,
    target_g_hi: float,
    act_weight: float,
) -> tuple[float, float, float, float]:
    """Recover exact minimal-violation SoC-maintenance (p_c, p_d, g_imp, g_exp)."""
    delta_rate = delta_e / dt
    inv_eta_c = 1.0 / eta_c
    inv_eta_d = 1.0 / eta_d
    alpha = inv_eta_c * inv_eta_d - 1.0

    pd_lo = max(0.0, -eta_d * delta_rate)
    pd_hi = min(p_d_max, eta_d * (eta_c * p_c_max - delta_rate))

    base_g = net_load_kw + delta_rate * inv_eta_c
    if alpha > 1e-15:
        if math.isfinite(g_lo):
            pd_lo = max(pd_lo, (g_lo - base_g) / alpha)
        if math.isfinite(g_hi):
            pd_hi = min(pd_hi, (g_hi - base_g) / alpha)

    if pd_lo > pd_hi:
        mid = 0.5 * (pd_lo + pd_hi)
        pd_lo = max(0.0, min(p_d_max, mid))
        pd_hi = pd_lo

    cand_pds: list[float] = [pd_lo, pd_hi]
    if alpha > 1e-15:
        if math.isfinite(target_g_hi):
            pd_imp = (target_g_hi - base_g) / alpha
            if pd_lo < pd_imp < pd_hi:
                cand_pds.append(pd_imp)
        if math.isfinite(target_g_lo):
            pd_exp = (target_g_lo - base_g) / alpha
            if pd_lo < pd_exp < pd_hi:
                cand_pds.append(pd_exp)

    best_cost = math.inf
    best_pc = 0.0
    best_pd = 0.0
    for pd_cand in cand_pds:
        pd = max(0.0, min(p_d_max, pd_cand))
        pc = max(0.0, min(p_c_max, (delta_rate + pd * inv_eta_d) * inv_eta_c))
        g = net_load_kw + pc - pd
        v_imp = max(0.0, g - target_g_hi) if math.isfinite(target_g_hi) else 0.0
        v_exp = max(0.0, target_g_lo - g) if math.isfinite(target_g_lo) else 0.0
        cost = (_MAINT_VIOL_WEIGHT * (v_imp + v_exp) + act_weight * (pc + pd)) * dt
        if cost < best_cost - 1e-15 or (
            abs(cost - best_cost) <= 1e-15 and pd < best_pd
        ):
            best_cost = cost
            best_pc = pc
            best_pd = pd

    g_net = net_load_kw + best_pc - best_pd
    g_imp = g_net if g_net > 0.0 else 0.0
    g_exp = -g_net if g_net < 0.0 else 0.0
    return best_pc, best_pd, g_imp, g_exp


def _step_de_bounds(
    net_load_kw: float,
    dt: float,
    p_c_max: float,
    p_d_max: float,
    eta_c: float,
    eta_d: float,
    g_lo: float,
    g_hi: float,
) -> tuple[float, float] | None:
    """Fast O(1) min/max feasible delta_E at a single step (for O(T) feasibility checks)."""
    u_lo = max(g_lo - net_load_kw, -p_d_max)
    u_hi = min(g_hi - net_load_kw, p_c_max)
    if u_lo > u_hi + 1e-13:
        return None
    if u_lo > u_hi:
        mid = 0.5 * (u_lo + u_hi)
        u_lo = mid
        u_hi = mid

    inv_eta_d = 1.0 / eta_d
    # Min delta_E: maximize p_d and minimize p_c subject to pc - pd >= u_lo
    # Since eta_c <= 1 <= 1/eta_d, reducing (pc - pd) always reduces delta_E,
    # and for fixed u = pc - pd, increasing pd reduces delta_E = (eta_c*u + (eta_c - 1/eta_d)*pd)*dt.
    # So min delta_E occurs at u = u_lo with max feasible pd = min(p_d_max, p_c_max - u_lo).
    pd_for_min = min(p_d_max, p_c_max - u_lo)
    pd_for_min = max(0.0, pd_for_min)
    pc_for_min = max(0.0, min(p_c_max, u_lo + pd_for_min))
    de_min = (eta_c * pc_for_min - inv_eta_d * pd_for_min) * dt

    # Max delta_E occurs at u = u_hi with min feasible pd = max(0, -u_hi).
    pd_for_max = max(0.0, min(p_d_max, -u_hi))
    pc_for_max = max(0.0, min(p_c_max, u_hi + pd_for_max))
    de_max = (eta_c * pc_for_max - inv_eta_d * pd_for_max) * dt
    if de_min > de_max:
        de_min = de_max
    return de_min, de_max


def _check_bess_feasibility(
    net_load_kw: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    cfg: _BessConfig,
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
    peak_cap_kw: float | None,
) -> bool:
    """Exact O(T) feasibility check for a given peak import cap M (no heaps)."""
    horizon = len(net_load_kw)
    e_min = cfg.effective_soc_min * cfg.capacity_kwh
    e_max = cfg.soc_max * cfg.capacity_kwh
    e_term_min = cfg.soc_terminal_min * cfg.capacity_kwh
    e_term_max = cfg.soc_terminal_max * cfg.capacity_kwh

    lo = cfg.soc_init * cfg.capacity_kwh
    hi = lo

    for t in range(horizon):
        g_hi = math.inf
        if feeder_imp_limits is not None:
            g_hi = min(g_hi, feeder_imp_limits[t])
        if peak_cap_kw is not None:
            g_hi = min(g_hi, peak_cap_kw)
        g_lo = -feeder_exp_limits[t] if feeder_exp_limits is not None else -math.inf

        bounds = _step_de_bounds(
            net_load_kw[t],
            dt_hours[t],
            cfg.p_charge_max_kw,
            cfg.p_discharge_max_kw,
            cfg.eta_charge,
            cfg.eta_discharge,
            g_lo,
            g_hi,
        )
        if bounds is None:
            return False
        de_min, de_max = bounds
        gamma = gammas[t]
        lo = gamma * lo + de_min
        hi = gamma * hi + de_max

        box_lo = e_term_min if t == horizon - 1 else e_min
        box_hi = e_term_max if t == horizon - 1 else e_max
        if hi < box_lo - 1e-13 or lo > box_hi + 1e-13:
            return False
        lo = max(lo, box_lo)
        hi = min(hi, box_hi)
        if lo > hi:
            mid = 0.5 * (lo + hi)
            lo = mid
            hi = mid
    return True


def _compute_retention_factors(
    self_discharge_per_hour: float,
    dt_hours: Sequence[float],
) -> list[float]:
    """Compute per-step BESS energy retention factors gamma_t = (1 - r)^dt.

    Rejects extreme self-discharge / step-duration combinations whose retention
    factor underflows below ``_MIN_RETENTION_FACTOR`` (preventing division by
    zero or overflow during Slope Trick renormalization).
    """
    if self_discharge_per_hour == 0.0:
        return [1.0] * len(dt_hours)
    base = 1.0 - self_discharge_per_hour
    gammas: list[float] = []
    for idx, dt in enumerate(dt_hours):
        g = base**dt
        if not math.isfinite(g) or g < _MIN_RETENTION_FACTOR:
            raise ValueError(
                f"Retention factor (1 - self_discharge_per_hour)**dt_hours[{idx}] = {g:.3e} "
                f"is below numerical floor {_MIN_RETENTION_FACTOR:.0e}; "
                "reduce self_discharge_per_hour or dt_hours"
            )
        gammas.append(g)
    return gammas


def _solve_bess_fixed_peak(
    net_load_kw: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    cfg: _BessConfig,
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
    peak_cap_kw: float | None,
    *,
    maintenance_mode: bool = False,
    maintenance_feeder_imp: Sequence[float] | None = None,
    maintenance_feeder_exp: Sequence[float] | None = None,
) -> _SinglePassSolution:
    """Exact O(T log T) two-heap Slope Trick Bellman DP with periodic renormalization."""
    horizon = len(net_load_kw)
    e_min = cfg.effective_soc_min * cfg.capacity_kwh
    e_max = cfg.soc_max * cfg.capacity_kwh
    e_term_min = cfg.soc_terminal_min * cfg.capacity_kwh
    e_term_max = cfg.soc_terminal_max * cfg.capacity_kwh
    e_init = cfg.soc_init * cfg.capacity_kwh

    # Handle zero-capacity BESS cleanly
    if cfg.capacity_kwh == 0.0:
        bess_c = [0.0] * horizon
        bess_d = [0.0] * horizon
        g_imp_list: list[float] = []
        g_exp_list: list[float] = []
        e_terms: list[float] = []
        for t in range(horizon):
            g_hi = math.inf
            if feeder_imp_limits is not None:
                g_hi = min(g_hi, feeder_imp_limits[t])
            if peak_cap_kw is not None:
                g_hi = min(g_hi, peak_cap_kw)
            g_lo = -feeder_exp_limits[t] if feeder_exp_limits is not None else -math.inf
            net = net_load_kw[t]
            if net > g_hi + _FEAS_TOL or net < g_lo - _FEAS_TOL:
                return _infeasible_solution()
            g_imp = net if net > 0.0 else 0.0
            g_exp = -net if net < 0.0 else 0.0
            g_imp_list.append(g_imp)
            g_exp_list.append(g_exp)
            e_terms.append(
                (import_prices[t] * g_imp - export_prices[t] * g_exp) * dt_hours[t]
            )
        energy_cost = math.fsum(e_terms)
        peak_imp = max(cfg.existing_peak_kw, max(g_imp_list, default=0.0))
        peak_cost = cfg.peak_demand_charge_eur_per_kw * peak_imp
        return _SinglePassSolution(
            feasible=True,
            objective_eur=energy_cost + peak_cost,
            energy_cost_eur=energy_cost,
            degradation_cost_eur=0.0,
            peak_demand_cost_eur=peak_cost,
            peak_import_kw=peak_imp,
            bess_charge_kw=bess_c,
            bess_discharge_kw=bess_d,
            soc_trajectory=[cfg.soc_init] * (horizon + 1),
            energy_kwh_trajectory=[0.0] * (horizon + 1),
            grid_import_kw=g_imp_list,
            grid_export_kw=g_exp_list,
            renormalization_count=0,
        )

    # Parallel arrays indexed by segment id for fast O(1) lazy-deletion two-heap
    seg_step: list[int] = []
    seg_slope: list[float] = []
    seg_width: list[float] = []
    seg_phys_per_unit: list[float] = []

    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []
    live_count = 0

    gamma_cum = 1.0
    l_norm = e_init
    active_width_norm = 0.0
    renorm_count = 0

    step_de_min: list[float] = [0.0] * horizon
    step_de_commit_terms: list[list[float]] = [[] for _ in range(horizon)]
    g_lo_list: list[float] = [0.0] * horizon
    g_hi_list: list[float] = [0.0] * horizon

    def _renormalize() -> None:
        nonlocal \
            gamma_cum, \
            l_norm, \
            active_width_norm, \
            min_heap, \
            max_heap, \
            renorm_count, \
            live_count
        scale = gamma_cum
        inv_scale = 1.0 / scale
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        width_terms: list[float] = []
        l_shift = 0.0
        for sid, w in enumerate(seg_width):
            if w > 0.0:
                nw = w * scale
                ns = seg_slope[sid] * inv_scale
                nphys = seg_phys_per_unit[sid] * inv_scale
                if (
                    nw <= 1e-280
                    or nphys >= 1e280
                    or not math.isfinite(ns)
                    or not math.isfinite(nphys)
                ):
                    if seg_slope[sid] < 0.0:
                        step_de_commit_terms[seg_step[sid]].append(
                            w * seg_phys_per_unit[sid]
                        )
                        l_shift += nw
                    seg_width[sid] = 0.0
                    live_count -= 1
                    continue
                seg_width[sid] = nw
                seg_slope[sid] = ns
                seg_phys_per_unit[sid] = nphys
                new_min.append((ns, sid))
                new_max.append((-ns, sid))
                width_terms.append(nw)
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        min_heap = new_min
        max_heap = new_max
        l_norm = l_norm * scale + l_shift
        active_width_norm = math.fsum(width_terms)
        gamma_cum = 1.0
        renorm_count += 1

    def _compact_heaps() -> None:
        nonlocal min_heap, max_heap, active_width_norm
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        width_terms: list[float] = []
        for sid, w in enumerate(seg_width):
            if w > 0.0:
                s = seg_slope[sid]
                new_min.append((s, sid))
                new_max.append((-s, sid))
                width_terms.append(w)
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        min_heap = new_min
        max_heap = new_max
        active_width_norm = math.fsum(width_terms)

    def _trim_left(amount: float) -> float:
        nonlocal live_count, active_width_norm
        remaining = amount
        trimmed = 0.0
        while remaining > 1e-15 and min_heap:
            slope, sid = heapq.heappop(min_heap)
            w = seg_width[sid]
            if w <= 0.0:
                continue
            if w <= remaining:
                seg_width[sid] = 0.0
                live_count -= 1
                step_de_commit_terms[seg_step[sid]].append(w * seg_phys_per_unit[sid])
                remaining -= w
                trimmed += w
            else:
                seg_width[sid] = w - remaining
                step_de_commit_terms[seg_step[sid]].append(
                    remaining * seg_phys_per_unit[sid]
                )
                trimmed += remaining
                remaining = 0.0
                heapq.heappush(min_heap, (slope, sid))
        active_width_norm = max(0.0, active_width_norm - trimmed)
        return trimmed

    def _trim_right(amount: float) -> float:
        nonlocal live_count, active_width_norm
        remaining = amount
        trimmed = 0.0
        while remaining > 1e-15 and max_heap:
            neg_slope, sid = heapq.heappop(max_heap)
            w = seg_width[sid]
            if w <= 0.0:
                continue
            if w <= remaining:
                seg_width[sid] = 0.0
                live_count -= 1
                remaining -= w
                trimmed += w
            else:
                seg_width[sid] = w - remaining
                trimmed += remaining
                remaining = 0.0
                heapq.heappush(max_heap, (neg_slope, sid))
        active_width_norm = max(0.0, active_width_norm - trimmed)
        return trimmed

    for t in range(horizon):
        g_hi = math.inf
        if feeder_imp_limits is not None:
            g_hi = min(g_hi, feeder_imp_limits[t])
        if peak_cap_kw is not None:
            g_hi = min(g_hi, peak_cap_kw)
        g_lo = -feeder_exp_limits[t] if feeder_exp_limits is not None else -math.inf
        g_lo_list[t] = g_lo
        g_hi_list[t] = g_hi

        if maintenance_mode:
            target_g_hi = (
                maintenance_feeder_imp[t]
                if maintenance_feeder_imp is not None
                else math.inf
            )
            target_g_lo = (
                -maintenance_feeder_exp[t]
                if maintenance_feeder_exp is not None
                else -math.inf
            )
            act_weight = 1.0 + 1e-4 * (t / max(1, horizon))
            hull = _compute_maintenance_step_hull(
                net_load_kw[t],
                dt_hours[t],
                cfg.p_charge_max_kw,
                cfg.p_discharge_max_kw,
                cfg.eta_charge,
                cfg.eta_discharge,
                g_lo,
                g_hi,
                target_g_lo,
                target_g_hi,
                act_weight,
            )
        else:
            hull = _compute_step_hull(
                net_load_kw[t],
                import_prices[t],
                export_prices[t],
                dt_hours[t],
                cfg.p_charge_max_kw,
                cfg.p_discharge_max_kw,
                cfg.eta_charge,
                cfg.eta_discharge,
                cfg.charge_degradation_eur_per_kwh,
                cfg.discharge_degradation_eur_per_kwh,
                g_lo,
                g_hi,
            )
        if hull is None:
            return _infeasible_solution()

        gamma_t = gammas[t]
        if not math.isfinite(gamma_t) or gamma_t < _MIN_RETENTION_FACTOR:
            raise ValueError(
                f"Retention factor gammas[{t}] = {gamma_t:.3e} is below numerical floor "
                f"{_MIN_RETENTION_FACTOR:.0e}"
            )
        gamma_cum *= gamma_t
        if gamma_cum < _RENORM_THRESHOLD:
            _renormalize()

        inv_gamma = 1.0 / gamma_cum
        step_de_min[t] = hull.de_min
        l_norm += hull.de_min * inv_gamma

        for m_phys, w_phys in hull.segments:
            w_norm = w_phys * inv_gamma
            if w_norm <= 0.0:
                continue
            s_norm = m_phys * gamma_cum
            sid = len(seg_width)
            seg_step.append(t)
            seg_slope.append(s_norm)
            seg_width.append(w_norm)
            seg_phys_per_unit.append(gamma_cum)
            heapq.heappush(min_heap, (s_norm, sid))
            heapq.heappush(max_heap, (-s_norm, sid))
            live_count += 1
            active_width_norm += w_norm

        r_norm = l_norm + active_width_norm
        box_lo = e_term_min if t == horizon - 1 else e_min
        box_hi = e_term_max if t == horizon - 1 else e_max
        box_lo_norm = box_lo * inv_gamma
        box_hi_norm = box_hi * inv_gamma
        tol_norm = _FEAS_TOL * inv_gamma

        if r_norm < box_lo_norm - tol_norm or l_norm > box_hi_norm + tol_norm:
            return _infeasible_solution()

        if l_norm < box_lo_norm:
            need_left = min(box_lo_norm - l_norm, active_width_norm)
            _trim_left(need_left)
            l_norm = box_lo_norm

        r_norm = l_norm + active_width_norm
        if r_norm > box_hi_norm:
            need_right = min(r_norm - box_hi_norm, active_width_norm)
            _trim_right(need_right)

        # Periodic lazy-deletion compaction to keep memory & heap height O(T)
        if len(min_heap) > 4 * live_count + 4096:
            _compact_heaps()

    # Terminal minimization: commit all remaining negative-slope segments
    while min_heap:
        slope, sid = heapq.heappop(min_heap)
        w = seg_width[sid]
        if w <= 0.0:
            continue
        if slope < 0.0:
            seg_width[sid] = 0.0
            step_de_commit_terms[seg_step[sid]].append(w * seg_phys_per_unit[sid])
        else:
            break

    # Reconstruct exact step-by-step physical trajectory & power dispatch
    e_traj: list[float] = [e_init]
    soc_traj: list[float] = [cfg.soc_init]
    bess_c = []
    bess_d = []
    g_imp_list = []
    g_exp_list = []
    energy_cost_terms: list[float] = []
    deg_cost_terms: list[float] = []

    inv_cap = 1.0 / cfg.capacity_kwh
    for t in range(horizon):
        de_t = math.fsum((step_de_min[t], *step_de_commit_terms[t]))
        e_prev = e_traj[-1]
        e_next = gammas[t] * e_prev + de_t

        box_lo = e_term_min if t == horizon - 1 else e_min
        box_hi = e_term_max if t == horizon - 1 else e_max
        if e_next < box_lo - 1e-6 or e_next > box_hi + 1e-6:
            return _infeasible_solution()
        if e_next < box_lo:
            e_next = box_lo
            de_t = e_next - gammas[t] * e_prev
        elif e_next > box_hi:
            e_next = box_hi
            de_t = e_next - gammas[t] * e_prev

        if maintenance_mode:
            target_g_hi = (
                maintenance_feeder_imp[t]
                if maintenance_feeder_imp is not None
                else math.inf
            )
            target_g_lo = (
                -maintenance_feeder_exp[t]
                if maintenance_feeder_exp is not None
                else -math.inf
            )
            act_weight = 1.0 + 1e-4 * (t / max(1, horizon))
            pc, pd, g_imp, g_exp = _recover_maintenance_step_dispatch(
                de_t,
                net_load_kw[t],
                dt_hours[t],
                cfg.p_charge_max_kw,
                cfg.p_discharge_max_kw,
                cfg.eta_charge,
                cfg.eta_discharge,
                g_lo_list[t],
                g_hi_list[t],
                target_g_lo,
                target_g_hi,
                act_weight,
            )
        else:
            pc, pd, g_imp, g_exp = _recover_step_dispatch(
                de_t,
                net_load_kw[t],
                import_prices[t],
                export_prices[t],
                dt_hours[t],
                cfg.p_charge_max_kw,
                cfg.p_discharge_max_kw,
                cfg.eta_charge,
                cfg.eta_discharge,
                cfg.charge_degradation_eur_per_kwh,
                cfg.discharge_degradation_eur_per_kwh,
                g_lo_list[t],
                g_hi_list[t],
            )

        # Recompute exact e_next from recovered (pc, pd) for zero conservation drift
        e_next_exact = (
            gammas[t] * e_prev
            + (cfg.eta_charge * pc - pd / cfg.eta_discharge) * dt_hours[t]
        )
        if e_next_exact < box_lo:
            e_next_exact = box_lo
        elif e_next_exact > box_hi:
            e_next_exact = box_hi

        e_traj.append(e_next_exact)
        soc_traj.append(e_next_exact * inv_cap)
        bess_c.append(pc)
        bess_d.append(pd)
        g_imp_list.append(g_imp)
        g_exp_list.append(g_exp)
        energy_cost_terms.append(
            (import_prices[t] * g_imp - export_prices[t] * g_exp) * dt_hours[t]
        )
        deg_cost_terms.append(
            (
                cfg.charge_degradation_eur_per_kwh * pc
                + cfg.discharge_degradation_eur_per_kwh * pd
            )
            * dt_hours[t]
        )

    energy_cost = math.fsum(energy_cost_terms)
    deg_cost = math.fsum(deg_cost_terms)
    actual_peak = max(cfg.existing_peak_kw, max(g_imp_list, default=0.0))
    billed_peak = (
        max(actual_peak, peak_cap_kw)
        if peak_cap_kw is not None and actual_peak > peak_cap_kw
        else actual_peak
    )
    peak_cost = cfg.peak_demand_charge_eur_per_kw * billed_peak

    return _SinglePassSolution(
        feasible=True,
        objective_eur=math.fsum((energy_cost, deg_cost, peak_cost)),
        energy_cost_eur=energy_cost,
        degradation_cost_eur=deg_cost,
        peak_demand_cost_eur=peak_cost,
        peak_import_kw=billed_peak,
        bess_charge_kw=bess_c,
        bess_discharge_kw=bess_d,
        soc_trajectory=soc_traj,
        energy_kwh_trajectory=e_traj,
        grid_import_kw=g_imp_list,
        grid_export_kw=g_exp_list,
        renormalization_count=renorm_count,
    )


def _infeasible_solution() -> _SinglePassSolution:
    return _SinglePassSolution(
        feasible=False,
        objective_eur=math.inf,
        energy_cost_eur=math.inf,
        degradation_cost_eur=math.inf,
        peak_demand_cost_eur=math.inf,
        peak_import_kw=math.inf,
        bess_charge_kw=[],
        bess_discharge_kw=[],
        soc_trajectory=[],
        energy_kwh_trajectory=[],
        grid_import_kw=[],
        grid_export_kw=[],
        renormalization_count=0,
    )


def _find_min_feasible_peak(
    net_load_kw: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    cfg: _BessConfig,
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
    m_upper: float,
) -> float:
    """Binary search exact minimum feasible peak cap M_min >= existing_peak_kw using O(T) check."""
    lo = cfg.existing_peak_kw
    if _check_bess_feasibility(
        net_load_kw, dt_hours, gammas, cfg, feeder_imp_limits, feeder_exp_limits, lo
    ):
        return lo
    hi = m_upper
    for _ in range(72):
        if hi - lo <= 1e-14 * max(1.0, m_upper):
            break
        mid = 0.5 * (lo + hi)
        if _check_bess_feasibility(
            net_load_kw,
            dt_hours,
            gammas,
            cfg,
            feeder_imp_limits,
            feeder_exp_limits,
            mid,
        ):
            hi = mid
        else:
            lo = mid
    return hi


def _solve_bess_with_peak_charge(
    net_load_kw: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    cfg: _BessConfig,
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
) -> tuple[_SinglePassSolution, int]:
    """Co-optimize energy + degradation + peak demand charge to < 1e-11 EUR gap."""
    # Step 1: unconstrained peak solve (still respects feeder_imp_limits)
    sol_uncon = _solve_bess_fixed_peak(
        net_load_kw,
        import_prices,
        export_prices,
        dt_hours,
        gammas,
        cfg,
        feeder_imp_limits,
        feeder_exp_limits,
        peak_cap_kw=None,
    )
    if not sol_uncon.feasible:
        return sol_uncon, 1

    lam = cfg.peak_demand_charge_eur_per_kw
    if lam == 0.0 or cfg.capacity_kwh == 0.0:
        return sol_uncon, 1

    m_max = sol_uncon.peak_import_kw
    if m_max <= cfg.existing_peak_kw + 1e-12:
        return sol_uncon, 1

    # Step 2: find exact minimum feasible peak cap M_min in O(60 * T)
    m_min = _find_min_feasible_peak(
        net_load_kw,
        dt_hours,
        gammas,
        cfg,
        feeder_imp_limits,
        feeder_exp_limits,
        m_max,
    )
    if m_max - m_min <= 1e-12 * max(1.0, m_max):
        sol_min = _solve_bess_fixed_peak(
            net_load_kw,
            import_prices,
            export_prices,
            dt_hours,
            gammas,
            cfg,
            feeder_imp_limits,
            feeder_exp_limits,
            peak_cap_kw=m_min,
        )
        if sol_min.feasible and sol_min.objective_eur < sol_uncon.objective_eur:
            return sol_min, 2
        return sol_uncon, 2

    # Evaluate exact Phi(M) = V(M) + lam * M (note: when actual_peak < M, V(M) is flat)
    eval_count = 1
    best_sol = sol_uncon

    def _eval_phi(m_val: float) -> tuple[float, _SinglePassSolution]:
        nonlocal eval_count, best_sol
        sol = _solve_bess_fixed_peak(
            net_load_kw,
            import_prices,
            export_prices,
            dt_hours,
            gammas,
            cfg,
            feeder_imp_limits,
            feeder_exp_limits,
            peak_cap_kw=m_val,
        )
        eval_count += 1
        if not sol.feasible:
            return math.inf, sol
        # Exact Phi(M) = V(M) + lam * max(existing_peak_kw, m_val)
        phi_val = math.fsum(
            (
                sol.energy_cost_eur,
                sol.degradation_cost_eur,
                lam * max(cfg.existing_peak_kw, m_val),
            )
        )
        if sol.objective_eur < best_sol.objective_eur:
            best_sol = sol
        return phi_val, sol

    phi_min, _ = _eval_phi(m_min)
    # Handle tiny numerical boundary where m_min is right on the feasibility knife-edge
    if not math.isfinite(phi_min):
        step_nudge = 1e-14 * max(1.0, m_max)
        while not math.isfinite(phi_min) and m_min + step_nudge < m_max:
            m_min += step_nudge
            phi_min, _ = _eval_phi(m_min)
            step_nudge *= 10.0
        if not math.isfinite(phi_min):
            return best_sol, eval_count

    phi_max = math.fsum(
        (sol_uncon.energy_cost_eur, sol_uncon.degradation_cost_eur, lam * m_max)
    )

    # Sorted evaluated points (x, phi(x)) for safeguarded 1D Kelley / secant search
    xs: list[float] = [m_min, m_max]
    ys: list[float] = [phi_min, phi_max]

    def _insert_point(x: float, y: float) -> None:
        pos = 0
        while pos < len(xs) and xs[pos] < x:
            pos += 1
        if pos < len(xs) and abs(xs[pos] - x) <= 1e-15 * max(1.0, m_max):
            if y < ys[pos]:
                ys[pos] = y
            return
        xs.insert(pos, x)
        ys.insert(pos, y)

    # Add interior midpoint to bootstrap left/right secants
    x_init_mid = 0.5 * (m_min + m_max)
    y_init_mid, _ = _eval_phi(x_init_mid)
    _insert_point(x_init_mid, y_init_mid)

    max_iters = 100
    for _ in range(max_iters):
        # Find index of best evaluated point
        best_idx = 0
        best_y = ys[0]
        for idx in range(1, len(ys)):
            if ys[idx] < best_y:
                best_y = ys[idx]
                best_idx = idx

        # Compute rigorous convex lower bounds on [xs[best_idx-1], xs[best_idx]]
        # and [xs[best_idx], xs[best_idx+1]]
        left_lb = best_y
        left_probe: float | None = None
        if best_idx > 0:
            xl = xs[best_idx - 1]
            yl = ys[best_idx - 1]
            xb = xs[best_idx]
            yb = ys[best_idx]
            width_l = xb - xl
            if width_l > 1e-14 * max(1.0, m_max):
                # Right slope at xb
                if best_idx + 1 < len(xs):
                    sr = (ys[best_idx + 1] - yb) / (xs[best_idx + 1] - xb)
                else:
                    # Beyond m_max, V(M) is constant so slope is +lam
                    sr = lam
                if best_idx >= 2:
                    sl = (yl - ys[best_idx - 2]) / (xl - xs[best_idx - 2])
                    if sr > sl + 1e-15:
                        x_int = ((yb - sr * xb) - (yl - sl * xl)) / (sl - sr)
                        if xl <= x_int <= xb:
                            left_lb = yl + sl * (x_int - xl)
                            margin = 0.01 * width_l
                            if xl + margin <= x_int <= xb - margin:
                                left_probe = x_int
                            else:
                                left_probe = 0.5 * (xl + xb)
                        else:
                            left_lb = min(yl, yb)
                            left_probe = 0.5 * (xl + xb)
                    else:
                        left_lb = min(yl, yb)
                        left_probe = 0.5 * (xl + xb)
                else:
                    # No point left of xl = m_min: lower bound not yet tight unless narrow
                    left_lb = yb - max(0.0, sr) * width_l - 1.0
                    left_probe = 0.5 * (xl + xb)

        right_lb = best_y
        right_probe: float | None = None
        if best_idx + 1 < len(xs):
            xb = xs[best_idx]
            yb = ys[best_idx]
            xr = xs[best_idx + 1]
            yr = ys[best_idx + 1]
            width_r = xr - xb
            if width_r > 1e-14 * max(1.0, m_max):
                if best_idx >= 1:
                    sl = (yb - ys[best_idx - 1]) / (xb - xs[best_idx - 1])
                else:
                    sl = -math.inf
                if best_idx + 2 < len(xs):
                    sr = (ys[best_idx + 2] - yr) / (xs[best_idx + 2] - xr)
                else:
                    # xr == m_max: for M > m_max, slope is +lam
                    sr = lam

                if math.isfinite(sl) and sr > sl + 1e-15:
                    x_int = ((yr - sr * xr) - (yb - sl * xb)) / (sl - sr)
                    if xb <= x_int <= xr:
                        right_lb = yb + sl * (x_int - xb)
                        margin = 0.01 * width_r
                        if xb + margin <= x_int <= xr - margin:
                            right_probe = x_int
                        else:
                            right_probe = 0.5 * (xb + xr)
                    else:
                        right_lb = min(yb, yr)
                        right_probe = 0.5 * (xb + xr)
                elif not math.isfinite(sl):
                    # best_idx == 0 (at m_min): rapid 1000x contraction probe near m_min;
                    # by convexity, if Phi(xb + 1e-3*w) >= Phi(xb), optimum lies in [xb, probe].
                    right_lb = yr - max(0.0, sr) * width_r - 1.0
                    right_probe = xb + 0.001 * width_r
                else:
                    right_lb = min(yb, yr)
                    right_probe = 0.5 * (xb + xr)

        # Global optimality gap check (strict absolute + float64 relative floor)
        global_lb = min(left_lb, right_lb)
        if best_y - global_lb <= max(1e-12, 1e-14 * abs(best_y)):
            break

        # Choose side with larger potential improvement
        if left_probe is not None and (right_probe is None or left_lb <= right_lb):
            x_next = left_probe
        elif right_probe is not None:
            x_next = right_probe
        else:
            break

        y_next, _ = _eval_phi(x_next)
        _insert_point(x_next, y_next)

    return best_sol, eval_count


def _parse_bess_config(cfg: Mapping[str, Any]) -> _BessConfig:
    capacity = _require_float(cfg.get("capacity_kwh", 0.0), "capacity_kwh", min_val=0.0)
    p_c_max = _require_float(
        cfg.get("p_charge_max_kw", cfg.get("p_max_kw", 0.0)),
        "p_charge_max_kw",
        min_val=0.0,
    )
    p_d_max = _require_float(
        cfg.get("p_discharge_max_kw", cfg.get("p_max_kw", 0.0)),
        "p_discharge_max_kw",
        min_val=0.0,
    )
    soc_min = _require_float(
        cfg.get("soc_min", 0.10), "soc_min", min_val=0.0, max_val=1.0
    )
    soc_max = _require_float(
        cfg.get("soc_max", 0.95), "soc_max", min_val=0.0, max_val=1.0
    )
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) cannot exceed soc_max ({soc_max})")

    emergency_reserve = _require_float(
        cfg.get("emergency_reserve_soc", 0.0),
        "emergency_reserve_soc",
        min_val=0.0,
        max_val=1.0,
    )
    effective_soc_min = max(soc_min, emergency_reserve)
    if effective_soc_min > soc_max:
        raise ValueError(
            f"effective_soc_min ({effective_soc_min}) exceeds soc_max ({soc_max})"
        )

    soc_init = _require_float(
        cfg.get("soc_init", max(0.50, effective_soc_min)),
        "soc_init",
        min_val=0.0,
        max_val=1.0,
    )
    if capacity > 0.0 and (
        soc_init < effective_soc_min - _NUM_TOL or soc_init > soc_max + _NUM_TOL
    ):
        raise ValueError(
            f"soc_init ({soc_init}) must lie in [{effective_soc_min}, {soc_max}]"
        )
    soc_init = max(effective_soc_min, min(soc_max, soc_init))

    soc_term_min = (
        effective_soc_min
        if cfg.get("soc_terminal_min") is None
        else _require_float(
            cfg.get("soc_terminal_min"), "soc_terminal_min", min_val=0.0, max_val=1.0
        )
    )
    soc_term_max = (
        soc_max
        if cfg.get("soc_terminal_max") is None
        else _require_float(
            cfg.get("soc_terminal_max"), "soc_terminal_max", min_val=0.0, max_val=1.0
        )
    )
    if soc_term_min < effective_soc_min - _NUM_TOL or soc_term_max > soc_max + _NUM_TOL:
        raise ValueError(
            f"terminal SoC bounds [{soc_term_min}, {soc_term_max}] must lie inside "
            f"[{effective_soc_min}, {soc_max}]"
        )
    if soc_term_min > soc_term_max:
        raise ValueError(
            f"soc_terminal_min ({soc_term_min}) cannot exceed soc_terminal_max ({soc_term_max})"
        )

    eta_c = _require_float(
        cfg.get("eta_charge", 0.95),
        "eta_charge",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
    )
    eta_d = _require_float(
        cfg.get("eta_discharge", 0.95),
        "eta_discharge",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
    )
    self_discharge = _require_float(
        cfg.get("self_discharge_per_hour", 0.0),
        "self_discharge_per_hour",
        min_val=0.0,
        max_val=1.0,
        strict_max=True,
    )
    deg_default = _require_float(
        cfg.get("degradation_eur_per_kwh", 0.0),
        "degradation_eur_per_kwh",
        min_val=0.0,
    )
    deg_c = (
        deg_default
        if cfg.get("charge_degradation_eur_per_kwh") is None
        else _require_float(
            cfg.get("charge_degradation_eur_per_kwh"),
            "charge_degradation_eur_per_kwh",
            min_val=0.0,
        )
    )
    deg_d = (
        deg_default
        if cfg.get("discharge_degradation_eur_per_kwh") is None
        else _require_float(
            cfg.get("discharge_degradation_eur_per_kwh"),
            "discharge_degradation_eur_per_kwh",
            min_val=0.0,
        )
    )
    peak_charge = _require_float(
        cfg.get("peak_demand_charge_eur_per_kw", 0.0),
        "peak_demand_charge_eur_per_kw",
        min_val=0.0,
    )
    existing_peak = _require_float(
        cfg.get("existing_peak_kw", 0.0),
        "existing_peak_kw",
        min_val=0.0,
    )
    return _BessConfig(
        capacity_kwh=capacity,
        p_charge_max_kw=p_c_max,
        p_discharge_max_kw=p_d_max,
        soc_init=soc_init,
        soc_min=soc_min,
        soc_max=soc_max,
        emergency_reserve_soc=emergency_reserve,
        effective_soc_min=effective_soc_min,
        soc_terminal_min=soc_term_min,
        soc_terminal_max=soc_term_max,
        eta_charge=eta_c,
        eta_discharge=eta_d,
        self_discharge_per_hour=self_discharge,
        charge_degradation_eur_per_kwh=deg_c,
        discharge_degradation_eur_per_kwh=deg_d,
        peak_demand_charge_eur_per_kw=peak_charge,
        existing_peak_kw=existing_peak,
    )


def optimize_airport_bess_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Exact O(T log T) Slope Trick BESS + peak-demand tariff co-optimizer.

    Args:
        params: Mapping with keys:
            - ``net_load_kw``: Sequence of net load (kW, positive=consumption, negative=PV surplus).
            - ``import_prices_eur_per_kwh``: Sequence of spot import prices (EUR/kWh, may be negative).
            - ``export_prices_eur_per_kwh`` (optional): Sequence of export prices (<= import prices).
            - ``dt_hours`` (float or sequence > 0, default 1.0).
            - BESS parameters: ``capacity_kwh``, ``p_charge_max_kw``, ``p_discharge_max_kw``,
              ``soc_init``, ``soc_min``, ``soc_max``, ``emergency_reserve_soc``,
              ``soc_terminal_min``, ``soc_terminal_max``, ``eta_charge``, ``eta_discharge``,
              ``self_discharge_per_hour``, ``degradation_eur_per_kwh``,
              ``charge_degradation_eur_per_kwh``, ``discharge_degradation_eur_per_kwh``.
            - Grid & tariff parameters: ``feeder_import_limit_kw``, ``feeder_export_limit_kw``,
              ``peak_demand_charge_eur_per_kw``, ``existing_peak_kw``.

    Returns:
        Dict with exact optimal BESS power/SoC trajectories, grid import/export,
        cost breakdown (EUR), throughput (kWh), equivalent full cycles, and solver stats.
    """
    cfg = _require_mapping(params, "params")
    net_load = _require_float_sequence(cfg.get("net_load_kw"), "net_load_kw")
    horizon = len(net_load)
    import_prices = _require_float_sequence(
        cfg.get("import_prices_eur_per_kwh"),
        "import_prices_eur_per_kwh",
        expected_len=horizon,
    )
    export_prices = _resolve_export_prices(
        import_prices,
        cfg.get("export_prices_eur_per_kwh"),
        cfg.get("export_price_ratio"),
        cfg.get("export_spread_eur_per_kwh"),
    )
    dt_hours = _expand_scalar_or_series(
        cfg.get("dt_hours"),
        "dt_hours",
        horizon,
        default=1.0,
        min_val=0.0,
        strict_min=True,
    )
    bess_cfg = _parse_bess_config(cfg)
    feeder_imp = _expand_optional_limit_series(
        cfg.get("feeder_import_limit_kw"), "feeder_import_limit_kw", horizon
    )
    feeder_exp = _expand_optional_limit_series(
        cfg.get("feeder_export_limit_kw"), "feeder_export_limit_kw", horizon
    )

    gammas = _compute_retention_factors(bess_cfg.self_discharge_per_hour, dt_hours)
    sol, peak_iters = _solve_bess_with_peak_charge(
        net_load,
        import_prices,
        export_prices,
        dt_hours,
        gammas,
        bess_cfg,
        feeder_imp,
        feeder_exp,
    )
    if not sol.feasible:
        raise ValueError(
            "Airport BESS dispatch is infeasible under the given feeder limits, "
            "power ratings, and terminal SoC constraints"
        )

    bess_net = [
        c - d for c, d in zip(sol.bess_charge_kw, sol.bess_discharge_kw, strict=True)
    ]
    charge_kwh = math.fsum(
        c * dt for c, dt in zip(sol.bess_charge_kw, dt_hours, strict=True)
    )
    discharge_kwh = math.fsum(
        d * dt for d, dt in zip(sol.bess_discharge_kw, dt_hours, strict=True)
    )
    throughput_kwh = math.fsum((charge_kwh, discharge_kwh))
    efc = (
        0.5 * throughput_kwh / bess_cfg.capacity_kwh
        if bess_cfg.capacity_kwh > 0.0
        else 0.0
    )

    return {
        "bess_charge_kw": sol.bess_charge_kw,
        "bess_discharge_kw": sol.bess_discharge_kw,
        "bess_net_kw": bess_net,
        "soc_trajectory": sol.soc_trajectory,
        "energy_kwh_trajectory": sol.energy_kwh_trajectory,
        "grid_import_kw": sol.grid_import_kw,
        "grid_export_kw": sol.grid_export_kw,
        "peak_import_kw": sol.peak_import_kw,
        "energy_cost_eur": sol.energy_cost_eur,
        "degradation_cost_eur": sol.degradation_cost_eur,
        "peak_demand_cost_eur": sol.peak_demand_cost_eur,
        "total_cost_eur": sol.objective_eur,
        "charge_kwh": charge_kwh,
        "discharge_kwh": discharge_kwh,
        "throughput_kwh": throughput_kwh,
        "equivalent_full_cycles": efc,
        "effective_soc_min": bess_cfg.effective_soc_min,
        "renormalization_count": sol.renormalization_count,
        "peak_search_iterations": peak_iters,
    }


# ---------------------------------------------------------------------------
# Section 3: eGSE & Regional Electric Aircraft Smart Charging Coordination
# ---------------------------------------------------------------------------


def _parse_egse_and_aircraft_sessions(
    egse_raw: Any,
    aircraft_raw: Any,
    horizon: int,
    dt_hours: Sequence[float],
    *,
    allow_unserved_energy: bool,
) -> tuple[list[_ShiftableSession], list[_V2GSession]]:
    unidir: list[_ShiftableSession] = []
    v2g: list[_V2GSession] = []

    if aircraft_raw is not None:
        if isinstance(aircraft_raw, (str, bytes)) or not isinstance(
            aircraft_raw, Sequence
        ):
            raise ValueError("aircraft_charging_sessions must be a sequence of dicts")
        for idx, item in enumerate(aircraft_raw):
            m = _require_mapping(item, f"aircraft_charging_sessions[{idx}]")
            sid = m.get("session_id", m.get("flight_id", f"AC-{idx + 1:04d}"))
            if not isinstance(sid, str) or not sid.strip():
                raise ValueError(
                    f"aircraft_charging_sessions[{idx}].session_id must be a non-empty string"
                )
            t_arr = _require_int(
                m.get("t_arr"),
                f"aircraft_charging_sessions[{idx}].t_arr",
                min_val=0,
                max_val=horizon - 1,
            )
            t_dep = _require_int(
                m.get("t_dep"),
                f"aircraft_charging_sessions[{idx}].t_dep",
                min_val=t_arr + 1,
                max_val=horizon,
            )
            e_batt = _require_float(
                m.get("energy_kwh"),
                f"aircraft_charging_sessions[{idx}].energy_kwh",
                min_val=0.0,
            )
            p_max = _require_float(
                m.get("p_max_kw"),
                f"aircraft_charging_sessions[{idx}].p_max_kw",
                min_val=0.0,
            )
            eta = _require_float(
                m.get("charge_efficiency", 0.94),
                f"aircraft_charging_sessions[{idx}].charge_efficiency",
                min_val=0.0,
                max_val=1.0,
                strict_min=True,
            )
            window_hours = math.fsum(dt_hours[t_arr:t_dep])
            max_deliv = p_max * eta * window_hours
            if not allow_unserved_energy and e_batt > max_deliv + _FEAS_TOL:
                raise ValueError(
                    f"aircraft_charging_sessions[{idx}] ({sid}) deadline infeasible: "
                    f"required {e_batt:.4f} kWh exceeds max deliverable {max_deliv:.4f} kWh"
                )
            unidir.append(
                _ShiftableSession(
                    session_id=sid,
                    category="aircraft",
                    equipment_type="regional_electric",
                    t_arr=t_arr,
                    t_dep=t_dep,
                    required_batt_kwh=e_batt,
                    required_ac_kwh=e_batt / eta,
                    p_charge_max_kw=p_max,
                    charge_efficiency=eta,
                    diesel_equiv_l_per_kwh=0.0,
                )
            )

    if egse_raw is not None:
        if isinstance(egse_raw, (str, bytes)) or not isinstance(egse_raw, Sequence):
            raise ValueError("egse_sessions must be a sequence of dicts")
        for idx, item in enumerate(egse_raw):
            m = _require_mapping(item, f"egse_sessions[{idx}]")
            sid = m.get("session_id", f"EGSE-{idx + 1:04d}")
            if not isinstance(sid, str) or not sid.strip():
                raise ValueError(
                    f"egse_sessions[{idx}].session_id must be a non-empty string"
                )
            eq_type = m.get("equipment_type", "baggage_tractor")
            if not isinstance(eq_type, str) or eq_type not in _EGSE_DIESEL_L_PER_KWH:
                allowed = ", ".join(sorted(_EGSE_DIESEL_L_PER_KWH))
                raise ValueError(
                    f"egse_sessions[{idx}].equipment_type must be one of {{{allowed}}}, "
                    f"got {eq_type!r}"
                )
            t_arr = _require_int(
                m.get("t_arr"),
                f"egse_sessions[{idx}].t_arr",
                min_val=0,
                max_val=horizon - 1,
            )
            t_dep = _require_int(
                m.get("t_dep"),
                f"egse_sessions[{idx}].t_dep",
                min_val=t_arr + 1,
                max_val=horizon,
            )
            cap = _require_float(
                m.get("battery_capacity_kwh"),
                f"egse_sessions[{idx}].battery_capacity_kwh",
                min_val=0.0,
                strict_min=True,
            )
            soc_min = _require_float(
                m.get("soc_min", 0.15),
                f"egse_sessions[{idx}].soc_min",
                min_val=0.0,
                max_val=1.0,
            )
            soc_max = _require_float(
                m.get("soc_max", 1.0),
                f"egse_sessions[{idx}].soc_max",
                min_val=0.0,
                max_val=1.0,
            )
            if soc_min > soc_max:
                raise ValueError(
                    f"egse_sessions[{idx}].soc_min ({soc_min}) > soc_max ({soc_max})"
                )
            soc_init = _require_float(
                m.get("soc_init"),
                f"egse_sessions[{idx}].soc_init",
                min_val=0.0,
                max_val=1.0,
            )
            soc_target = _require_float(
                m.get("soc_target"),
                f"egse_sessions[{idx}].soc_target",
                min_val=0.0,
                max_val=1.0,
            )
            v2g_enabled = _require_bool(
                m.get("v2g_enabled", False), f"egse_sessions[{idx}].v2g_enabled"
            )
            if v2g_enabled:
                if soc_init < soc_min - _NUM_TOL or soc_init > soc_max + _NUM_TOL:
                    raise ValueError(
                        f"egse_sessions[{idx}].soc_init ({soc_init}) must lie in "
                        f"[{soc_min}, {soc_max}]"
                    )
                if soc_target < soc_min - _NUM_TOL or soc_target > soc_max + _NUM_TOL:
                    raise ValueError(
                        f"egse_sessions[{idx}].soc_target ({soc_target}) must lie in "
                        f"[{soc_min}, {soc_max}]"
                    )
            else:
                if soc_target < soc_init - _NUM_TOL:
                    raise ValueError(
                        f"egse_sessions[{idx}].soc_target ({soc_target}) cannot be below "
                        f"soc_init ({soc_init}) when v2g_enabled is False"
                    )

            p_c_max = _require_float(
                m.get("p_charge_max_kw", m.get("p_max_kw")),
                f"egse_sessions[{idx}].p_charge_max_kw",
                min_val=0.0,
            )
            eta_c = _require_float(
                m.get("charge_efficiency", 0.92),
                f"egse_sessions[{idx}].charge_efficiency",
                min_val=0.0,
                max_val=1.0,
                strict_min=True,
            )
            diesel_factor = (
                _EGSE_DIESEL_L_PER_KWH[eq_type]
                if m.get("diesel_equiv_l_per_kwh") is None
                else _require_float(
                    m.get("diesel_equiv_l_per_kwh"),
                    f"egse_sessions[{idx}].diesel_equiv_l_per_kwh",
                    min_val=0.0,
                )
            )

            e_batt = max(0.0, (soc_target - soc_init) * cap)
            window_hours = math.fsum(dt_hours[t_arr:t_dep])
            max_deliv = p_c_max * eta_c * window_hours
            if not allow_unserved_energy and e_batt > max_deliv + _FEAS_TOL:
                raise ValueError(
                    f"egse_sessions[{idx}] ({sid}) deadline infeasible: "
                    f"required {e_batt:.4f} kWh exceeds max deliverable {max_deliv:.4f} kWh"
                )

            if v2g_enabled:
                p_d_max = _require_float(
                    m.get("p_discharge_max_kw", p_c_max),
                    f"egse_sessions[{idx}].p_discharge_max_kw",
                    min_val=0.0,
                )
                eta_d = _require_float(
                    m.get("discharge_efficiency", 0.92),
                    f"egse_sessions[{idx}].discharge_efficiency",
                    min_val=0.0,
                    max_val=1.0,
                    strict_min=True,
                )
                deg = _require_float(
                    m.get("degradation_eur_per_kwh", 0.02),
                    f"egse_sessions[{idx}].degradation_eur_per_kwh",
                    min_val=0.0,
                )
                v2g.append(
                    _V2GSession(
                        session_id=sid,
                        equipment_type=eq_type,
                        t_arr=t_arr,
                        t_dep=t_dep,
                        battery_capacity_kwh=cap,
                        soc_init=max(soc_min, min(soc_max, soc_init)),
                        soc_target=max(soc_min, min(soc_max, soc_target)),
                        soc_min=soc_min,
                        soc_max=soc_max,
                        p_charge_max_kw=p_c_max,
                        p_discharge_max_kw=p_d_max,
                        charge_efficiency=eta_c,
                        discharge_efficiency=eta_d,
                        degradation_eur_per_kwh=deg,
                        diesel_equiv_l_per_kwh=diesel_factor,
                    )
                )
            else:
                unidir.append(
                    _ShiftableSession(
                        session_id=sid,
                        category="egse",
                        equipment_type=eq_type,
                        t_arr=t_arr,
                        t_dep=t_dep,
                        required_batt_kwh=e_batt,
                        required_ac_kwh=e_batt / eta_c,
                        p_charge_max_kw=p_c_max,
                        charge_efficiency=eta_c,
                        diesel_equiv_l_per_kwh=diesel_factor,
                    )
                )

    return unidir, v2g


def _asap_session_profile(
    t_arr: int,
    t_dep: int,
    required_ac_kwh: float,
    p_charge_max_kw: float,
    dt_hours: Sequence[float],
    slot_caps: Sequence[float] | None = None,
) -> tuple[list[float], float]:
    """Uncoordinated plug-and-charge (ASAP up to min(p_charge_max_kw, slot_cap))."""
    width = t_dep - t_arr
    powers = [0.0] * width
    rem = required_ac_kwh
    for offset in range(width):
        if rem <= 1e-15:
            break
        dt = dt_hours[t_arr + offset]
        cap_kw = p_charge_max_kw
        if slot_caps is not None:
            cap_kw = min(cap_kw, max(0.0, slot_caps[offset]))
        max_e = cap_kw * dt
        if max_e <= 0.0:
            continue
        take_e = min(rem, max_e)
        powers[offset] = take_e / dt
        rem -= take_e
    delivered_ac = max(0.0, required_ac_kwh - max(0.0, rem))
    return powers, delivered_ac


def _fill_single_session_under_cap(
    sess: _ShiftableSession,
    rem_load: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    slot_caps: Sequence[float],
    feeder_exp_limits: Sequence[float] | None = None,
) -> tuple[list[float], float, float]:
    """Exact optimal allocation for one unidirectional session under fixed per-slot power caps.

    When ``feeder_exp_limits`` is provided, mandatory export-relief charging
    ``max(0, -(rem_load[t] + feeder_exp_limits[t]))`` is prioritized strictly
    ahead of unconstrained price/PV allocation.

    Returns (powers_in_window, delivered_ac_kwh, energy_cost_delta_eur).
    """
    a = sess.t_arr
    d = sess.t_dep
    w = d - a
    powers = [0.0] * w
    target_ac = sess.required_ac_kwh
    if target_ac <= 1e-15:
        return powers, 0.0, 0.0

    # Each slot splits into up to 3 linear cost segments with priority tiers:
    # Tier 0: Mandatory export-relief charging (rem_load + p <= -feeder_exp_limit) at export_prices[t]
    # Tier 1a: Absorbing remaining PV surplus (rem_load < 0) at marginal price export_prices[t]
    # Tier 1b: Importing from grid (rem_load + p >= 0) at marginal price import_prices[t]
    # Tuple: (priority_tier, price, rem_load, offset, seg_power_cap_kw)
    segs: list[tuple[int, float, float, int, float]] = []
    for offset in range(w):
        t = a + offset
        cap = slot_caps[offset]
        if cap <= 1e-15:
            continue
        rl = rem_load[t]
        exp_relief = 0.0
        if feeder_exp_limits is not None:
            exp_need = -(rl + feeder_exp_limits[t])
            if exp_need > 1e-15:
                exp_relief = min(cap, exp_need)
                segs.append((0, export_prices[t], rl, offset, exp_relief))
        rem_cap = cap - exp_relief
        if rem_cap <= 1e-15:
            continue
        rl_after = rl + exp_relief
        if rl_after < 0.0:
            pv_room = min(rem_cap, -rl_after)
            if pv_room > 1e-15:
                segs.append((1, export_prices[t], rl_after, offset, pv_room))
            imp_room = rem_cap - pv_room
            if imp_room > 1e-15:
                segs.append((1, import_prices[t], 0.0, offset, imp_room))
        else:
            segs.append((1, import_prices[t], rl_after, offset, rem_cap))

    segs.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    rem_e = target_ac
    cost_terms: list[float] = []
    for _tier, price, _rl, offset, cap_kw in segs:
        if rem_e <= 1e-15:
            break
        dt = dt_hours[a + offset]
        max_e = cap_kw * dt
        take_e = min(rem_e, max_e)
        powers[offset] = math.fsum((powers[offset], take_e / dt))
        cost_terms.append(price * take_e)
        rem_e -= take_e

    delivered_ac = max(0.0, target_ac - max(0.0, rem_e))
    return powers, delivered_ac, math.fsum(cost_terms)


def _optimize_single_unidir_session(
    sess: _ShiftableSession,
    rem_load: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
    peak_charge: float,
    other_peak_kw: float,
) -> tuple[list[float], float]:
    """Optimize one unidirectional session against energy tariff, feeder caps & peak charge."""
    a = sess.t_arr
    d = sess.t_dep
    w = d - a

    base_caps: list[float] = []
    for offset in range(w):
        t = a + offset
        cap = sess.p_charge_max_kw
        if feeder_imp_limits is not None:
            headroom = max(0.0, feeder_imp_limits[t] - rem_load[t])
            cap = min(cap, headroom)
        base_caps.append(cap)

    p_uncon, deliv_uncon, cost_uncon = _fill_single_session_under_cap(
        sess,
        rem_load,
        import_prices,
        export_prices,
        dt_hours,
        base_caps,
        feeder_exp_limits=feeder_exp_limits,
    )
    if peak_charge == 0.0 or deliv_uncon <= 1e-15:
        return p_uncon, deliv_uncon

    peak_uncon = max(
        other_peak_kw,
        max(
            (max(0.0, rem_load[a + idx] + p_uncon[idx]) for idx in range(w)),
            default=0.0,
        ),
    )
    if peak_uncon <= other_peak_kw + 1e-12:
        return p_uncon, deliv_uncon

    # Minimum peak M_min achievable while still delivering deliv_uncon
    lo = other_peak_kw
    hi = peak_uncon

    def _cap_energy(m_val: float) -> float:
        return math.fsum(
            min(base_caps[idx], max(0.0, m_val - rem_load[a + idx])) * dt_hours[a + idx]
            for idx in range(w)
        )

    if _cap_energy(lo) >= deliv_uncon - 1e-12:
        m_min = lo
    else:
        for _ in range(45):
            mid = 0.5 * (lo + hi)
            if _cap_energy(mid) >= deliv_uncon - 1e-12:
                hi = mid
            else:
                lo = mid
        m_min = hi

    best_p = p_uncon
    best_obj = cost_uncon + peak_charge * peak_uncon

    def _eval_m(m_val: float) -> tuple[float, list[float], float]:
        caps = [
            min(base_caps[idx], max(0.0, m_val - rem_load[a + idx])) for idx in range(w)
        ]
        p_try, deliv_try, c_try = _fill_single_session_under_cap(
            sess,
            rem_load,
            import_prices,
            export_prices,
            dt_hours,
            caps,
            feeder_exp_limits=feeder_exp_limits,
        )
        if deliv_try < deliv_uncon - 1e-9:
            return math.inf, p_try, deliv_try
        pk = max(
            other_peak_kw,
            max(
                (max(0.0, rem_load[a + idx] + p_try[idx]) for idx in range(w)),
                default=0.0,
            ),
        )
        return c_try + peak_charge * pk, p_try, deliv_try

    # Golden-section search on 1D convex objective over [m_min, peak_uncon]
    inv_phi = 0.5 * (math.sqrt(5.0) - 1.0)
    a_m = m_min
    b_m = peak_uncon
    obj_min, p_min, _ = _eval_m(a_m)
    if obj_min < best_obj:
        best_obj = obj_min
        best_p = p_min

    if b_m - a_m > 1e-9:
        c_m = b_m - inv_phi * (b_m - a_m)
        d_m = a_m + inv_phi * (b_m - a_m)
        fc, pc, _ = _eval_m(c_m)
        fd, pd, _ = _eval_m(d_m)
        if fc < best_obj:
            best_obj = fc
            best_p = pc
        if fd < best_obj:
            best_obj = fd
            best_p = pd
        for _ in range(28):
            if b_m - a_m <= 1e-9 * max(1.0, peak_uncon):
                break
            if fc <= fd:
                b_m = d_m
                d_m = c_m
                fd = fc
                c_m = b_m - inv_phi * (b_m - a_m)
                fc, pc, _ = _eval_m(c_m)
                if fc < best_obj:
                    best_obj = fc
                    best_p = pc
            else:
                a_m = c_m
                c_m = d_m
                fc = fd
                d_m = a_m + inv_phi * (b_m - a_m)
                fd, pd, _ = _eval_m(d_m)
                if fd < best_obj:
                    best_obj = fd
                    best_p = pd

    return best_p, deliv_uncon


def _edf_allocate_unidir(
    sessions: Sequence[_ShiftableSession],
    base_net_load: Sequence[float],
    dt_hours: Sequence[float],
    feeder_imp_limits: Sequence[float],
) -> tuple[list[list[float]], list[float]]:
    """Earliest-Deadline-First allocation under tight aggregate feeder caps."""
    horizon = len(base_net_load)
    n = len(sessions)
    profiles: list[list[float]] = [[0.0] * (s.t_dep - s.t_arr) for s in sessions]
    rem_ac: list[float] = [s.required_ac_kwh for s in sessions]

    # Map each step t to sessions starting at t
    starts: list[list[int]] = [[] for _ in range(horizon)]
    for idx, s in enumerate(sessions):
        starts[s.t_arr].append(idx)

    active: list[int] = []
    for t in range(horizon):
        if starts[t]:
            active.extend(starts[t])
        active = [
            idx for idx in active if sessions[idx].t_dep > t and rem_ac[idx] > 1e-15
        ]
        if not active:
            continue
        headroom = max(0.0, feeder_imp_limits[t] - base_net_load[t])
        if headroom <= 1e-15:
            continue
        active.sort(key=lambda idx: (sessions[idx].t_dep, idx))
        dt = dt_hours[t]
        for idx in active:
            if headroom <= 1e-15:
                break
            s = sessions[idx]
            need_kw = rem_ac[idx] / dt
            take_kw = min(headroom, s.p_charge_max_kw, need_kw)
            if take_kw > 0.0:
                profiles[idx][t - s.t_arr] = take_kw
                rem_ac[idx] = max(0.0, rem_ac[idx] - take_kw * dt)
                headroom -= take_kw

    delivered = [max(0.0, sessions[i].required_ac_kwh - rem_ac[i]) for i in range(n)]
    return profiles, delivered


def _dinic_max_flow(
    adj: Sequence[Sequence[int]],
    edge_to: Sequence[int],
    edge_cap: list[float],
    source: int,
    sink: int,
) -> None:
    """Iterative Dinic max-flow (strongly polynomial, zero recursion).

    Edges are stored in forward/reverse pairs (``e ^ 1`` is the reverse of ``e``);
    ``edge_cap`` is updated in place to residual capacities, so the flow on a
    forward edge ``e`` is ``edge_cap[e ^ 1]``.
    """
    num_nodes = len(adj)
    eps = 1e-12
    while True:
        level = [-1] * num_nodes
        level[source] = 0
        queue: list[int] = [source]
        q_head = 0
        while q_head < len(queue):
            u = queue[q_head]
            q_head += 1
            next_lvl = level[u] + 1
            for e in adj[u]:
                if edge_cap[e] > eps:
                    v = edge_to[e]
                    if level[v] == -1:
                        level[v] = next_lvl
                        queue.append(v)
        if level[sink] == -1:
            break

        ptr = [0] * num_nodes
        path_nodes: list[int] = [source]
        path_edges: list[int] = []
        while path_nodes:
            u = path_nodes[-1]
            if u == sink:
                min_cap = math.inf
                for e in path_edges:
                    if edge_cap[e] < min_cap:
                        min_cap = edge_cap[e]
                first_sat = len(path_edges) - 1
                for idx_e, e in enumerate(path_edges):
                    rem_c = edge_cap[e] - min_cap
                    if rem_c <= eps:
                        edge_cap[e] = 0.0
                        if idx_e < first_sat:
                            first_sat = idx_e
                    else:
                        edge_cap[e] = rem_c
                    edge_cap[e ^ 1] += min_cap
                del path_nodes[first_sat + 1 :]
                del path_edges[first_sat:]
                continue

            deg = len(adj[u])
            p_idx = ptr[u]
            advanced = False
            while p_idx < deg:
                e = adj[u][p_idx]
                if edge_cap[e] > eps:
                    v = edge_to[e]
                    if level[v] == level[u] + 1:
                        ptr[u] = p_idx
                        path_edges.append(e)
                        path_nodes.append(v)
                        advanced = True
                        break
                p_idx += 1
            if not advanced:
                ptr[u] = deg
                level[u] = -1
                path_nodes.pop()
                if path_edges:
                    path_edges.pop()
                    ptr[path_nodes[-1]] += 1


def _maxflow_allocate_unidir(
    sessions: Sequence[_ShiftableSession],
    base_net_load: Sequence[float],
    dt_hours: Sequence[float],
    feeder_imp_limits: Sequence[float],
) -> tuple[list[list[float]], list[float]]:
    """Exact bipartite max-flow (iterative Dinic) for heterogeneous-cap feasibility.

    Models ``source -> session -> slot -> sink`` with energy capacities (kWh),
    guaranteeing maximum aggregate delivered energy across heterogeneous
    per-session power caps and aggregate feeder import limits.
    """
    horizon = len(base_net_load)
    n = len(sessions)
    source = 0
    sess_offset = 1
    slot_offset = 1 + n
    sink = 1 + n + horizon
    num_nodes = sink + 1
    eps = 1e-12

    adj: list[list[int]] = [[] for _ in range(num_nodes)]
    edge_to: list[int] = []
    edge_cap: list[float] = []

    def _add_edge(u: int, v: int, cap: float) -> int:
        fwd = len(edge_to)
        edge_to.append(v)
        edge_cap.append(cap)
        adj[u].append(fwd)
        edge_to.append(u)
        edge_cap.append(0.0)
        adj[v].append(fwd + 1)
        return fwd

    slot_cap_kwh: list[float] = [
        max(0.0, feeder_imp_limits[t] - base_net_load[t]) * dt_hours[t]
        for t in range(horizon)
    ]
    for t in range(horizon):
        if slot_cap_kwh[t] > eps:
            _add_edge(slot_offset + t, sink, slot_cap_kwh[t])

    sess_slot_edges: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for i, s in enumerate(sessions):
        req_e = s.required_ac_kwh
        if req_e <= eps:
            continue
        u_sess = sess_offset + i
        _add_edge(source, u_sess, req_e)
        for offset in range(s.t_dep - s.t_arr):
            t = s.t_arr + offset
            sc = slot_cap_kwh[t]
            if sc <= eps:
                continue
            c_edge = min(req_e, s.p_charge_max_kw * dt_hours[t], sc)
            if c_edge > eps:
                fwd = _add_edge(u_sess, slot_offset + t, c_edge)
                sess_slot_edges[i].append((offset, fwd))

    _dinic_max_flow(adj, edge_to, edge_cap, source, sink)

    profiles: list[list[float]] = [[0.0] * (s.t_dep - s.t_arr) for s in sessions]
    delivered: list[float] = [0.0] * n
    for i, s in enumerate(sessions):
        e_terms: list[float] = []
        for offset, fwd in sess_slot_edges[i]:
            flow_kwh = edge_cap[fwd ^ 1]
            if flow_kwh > 0.0:
                dt = dt_hours[s.t_arr + offset]
                profiles[i][offset] = flow_kwh / dt
                e_terms.append(flow_kwh)
        delivered[i] = min(s.required_ac_kwh, math.fsum(e_terms))
    return profiles, delivered


def _joint_charge_only_allocation(
    unidir_sessions: Sequence[_ShiftableSession],
    v2g_sessions: Sequence[_V2GSession],
    base_net_load: Sequence[float],
    dt_hours: Sequence[float],
    feeder_imp_limits: Sequence[float],
) -> tuple[list[list[float]], list[float], list[list[float]]] | None:
    """Allocate unidirectional and V2G sessions (charge-only) in one exact max-flow.

    Returns ``(unidir_profiles, unidir_delivered_ac, v2g_charge_profiles)`` when
    every session reaches its target under the feeder import caps, else ``None``.
    """
    sessions = list(unidir_sessions)
    for v in v2g_sessions:
        req_batt = max(0.0, (v.soc_target - v.soc_init) * v.battery_capacity_kwh)
        sessions.append(
            _ShiftableSession(
                session_id=v.session_id,
                category="egse",
                equipment_type=v.equipment_type,
                t_arr=v.t_arr,
                t_dep=v.t_dep,
                required_batt_kwh=req_batt,
                required_ac_kwh=req_batt / v.charge_efficiency,
                p_charge_max_kw=v.p_charge_max_kw,
                charge_efficiency=v.charge_efficiency,
                diesel_equiv_l_per_kwh=v.diesel_equiv_l_per_kwh,
            )
        )
    profiles, delivered = _maxflow_allocate_unidir(
        sessions, base_net_load, dt_hours, feeder_imp_limits
    )
    if any(
        s.required_batt_kwh - deliv * s.charge_efficiency > _FEAS_TOL
        for s, deliv in zip(sessions, delivered, strict=True)
    ):
        return None
    n_unidir = len(unidir_sessions)
    return profiles[:n_unidir], delivered[:n_unidir], profiles[n_unidir:]


def _export_excess_kwh(
    net_load: Sequence[float],
    feeder_exp_limits: Sequence[float] | None,
    dt_hours: Sequence[float],
) -> float:
    """Total energy (kWh) by which negative net load violates feeder export limits."""
    if feeder_exp_limits is None:
        return 0.0
    return math.fsum(
        max(0.0, -v - lim) * dt
        for v, lim, dt in zip(net_load, feeder_exp_limits, dt_hours, strict=True)
    )


def _exceeds_feeder_caps(
    net_load: Sequence[float],
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
) -> bool:
    """True when any step's net load breaks the feeder import or export limit."""
    return any(
        (feeder_imp_limits is not None and v > feeder_imp_limits[t] + _FEAS_TOL)
        or (feeder_exp_limits is not None and -v > feeder_exp_limits[t] + _FEAS_TOL)
        for t, v in enumerate(net_load)
    )


def _evaluate_load_cost(
    net_load: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    peak_charge: float,
    extra_cost_eur: float = 0.0,
) -> float:
    e_terms: list[float] = []
    peak = 0.0
    for net, p_imp, p_exp, dt in zip(
        net_load, import_prices, export_prices, dt_hours, strict=True
    ):
        if net >= 0.0:
            e_terms.append(p_imp * net * dt)
            if net > peak:
                peak = net
        else:
            e_terms.append(p_exp * net * dt)
    return math.fsum((math.fsum(e_terms), peak_charge * peak, extra_cost_eur))


def _build_session_metrics(
    unidir_sessions: Sequence[_ShiftableSession],
    unidir_profiles: Sequence[list[float]],
    unidir_deliv_ac: Sequence[float],
    v2g_sessions: Sequence[_V2GSession],
    v2g_charge_profiles: Sequence[list[float]],
    v2g_discharge_profiles: Sequence[list[float]],
    v2g_net_profiles: Sequence[list[float]],
    v2g_deliv_batt: Sequence[float],
    dt_hours: Sequence[float],
) -> dict[str, Any]:
    """Compute per-session summaries, utilization, unserved energy, and diesel savings."""
    ac_actual_kwh_terms: list[float] = []
    ac_rated_kwh_terms: list[float] = []
    egse_actual_kwh_terms: list[float] = []
    egse_rated_kwh_terms: list[float] = []
    unserved_aircraft_terms: list[float] = []
    unserved_egse_terms: list[float] = []
    diesel_l_terms: list[float] = []
    session_summaries: list[dict[str, Any]] = []

    for s, prof, deliv_ac in zip(
        unidir_sessions, unidir_profiles, unidir_deliv_ac, strict=True
    ):
        window_h = math.fsum(dt_hours[s.t_arr : s.t_dep])
        rated_e = s.p_charge_max_kw * window_h
        deliv_batt = min(s.required_batt_kwh, deliv_ac * s.charge_efficiency)
        unserved = max(0.0, s.required_batt_kwh - deliv_batt)
        if unserved <= _FEAS_TOL:
            unserved = 0.0
        if s.category == "aircraft":
            ac_actual_kwh_terms.append(deliv_ac)
            ac_rated_kwh_terms.append(rated_e)
            unserved_aircraft_terms.append(unserved)
        else:
            egse_actual_kwh_terms.append(deliv_ac)
            egse_rated_kwh_terms.append(rated_e)
            unserved_egse_terms.append(unserved)
            diesel_l_terms.append(deliv_batt * s.diesel_equiv_l_per_kwh)
        session_summaries.append(
            {
                "session_id": s.session_id,
                "category": s.category,
                "equipment_type": s.equipment_type,
                "t_arr": s.t_arr,
                "t_dep": s.t_dep,
                "required_energy_kwh": s.required_batt_kwh,
                "delivered_energy_kwh": deliv_batt,
                "unserved_energy_kwh": unserved,
                "v2g_enabled": False,
                "power_kw": list(prof),
            }
        )

    for v, ch_p, dis_p, net_p, deliv_batt in zip(
        v2g_sessions,
        v2g_charge_profiles,
        v2g_discharge_profiles,
        v2g_net_profiles,
        v2g_deliv_batt,
        strict=True,
    ):
        window_h = math.fsum(dt_hours[v.t_arr : v.t_dep])
        rated_e = v.p_charge_max_kw * window_h
        ch_ac = math.fsum(c * dt_hours[v.t_arr + idx] for idx, c in enumerate(ch_p))
        dis_ac = math.fsum(
            dis * dt_hours[v.t_arr + idx] for idx, dis in enumerate(dis_p)
        )
        req_batt = max(0.0, (v.soc_target - v.soc_init) * v.battery_capacity_kwh)
        clamped_deliv = min(req_batt, max(0.0, deliv_batt))
        unserved = max(0.0, req_batt - clamped_deliv)
        if unserved <= _FEAS_TOL:
            unserved = 0.0
        egse_actual_kwh_terms.append(math.fsum((ch_ac, dis_ac)))
        egse_rated_kwh_terms.append(rated_e)
        unserved_egse_terms.append(unserved)
        diesel_l_terms.append(clamped_deliv * v.diesel_equiv_l_per_kwh)
        session_summaries.append(
            {
                "session_id": v.session_id,
                "category": "egse",
                "equipment_type": v.equipment_type,
                "t_arr": v.t_arr,
                "t_dep": v.t_dep,
                "required_energy_kwh": req_batt,
                "delivered_energy_kwh": clamped_deliv,
                "unserved_energy_kwh": unserved,
                "v2g_enabled": True,
                "power_kw": list(net_p),
                "charge_kw": list(ch_p),
                "discharge_kw": list(dis_p),
            }
        )

    ac_actual_kwh = math.fsum(ac_actual_kwh_terms)
    ac_rated_kwh = math.fsum(ac_rated_kwh_terms)
    egse_actual_kwh = math.fsum(egse_actual_kwh_terms)
    egse_rated_kwh = math.fsum(egse_rated_kwh_terms)
    total_actual_kwh = math.fsum((ac_actual_kwh, egse_actual_kwh))
    total_rated_kwh = math.fsum((ac_rated_kwh, egse_rated_kwh))

    ac_util_pct = (
        min(100.0, 100.0 * ac_actual_kwh / ac_rated_kwh) if ac_rated_kwh > 0.0 else 0.0
    )
    egse_util_pct = (
        min(100.0, 100.0 * egse_actual_kwh / egse_rated_kwh)
        if egse_rated_kwh > 0.0
        else 0.0
    )
    overall_util_pct = (
        min(100.0, 100.0 * total_actual_kwh / total_rated_kwh)
        if total_rated_kwh > 0.0
        else 0.0
    )

    unserved_aircraft = math.fsum(unserved_aircraft_terms)
    unserved_egse = math.fsum(unserved_egse_terms)
    unserved_total = math.fsum((unserved_aircraft, unserved_egse))
    avoided_diesel_liters = math.fsum(diesel_l_terms)

    return {
        "sessions": session_summaries,
        "unserved_aircraft_energy_kwh": unserved_aircraft,
        "unserved_egse_energy_kwh": unserved_egse,
        "unserved_turnaround_energy_kwh": unserved_total,
        "aircraft_charger_utilization_pct": ac_util_pct,
        "egse_charger_utilization_pct": egse_util_pct,
        "overall_charger_utilization_pct": overall_util_pct,
        "avoided_diesel_gse_liters": avoided_diesel_liters,
    }


def _joint_lp_flex_profiles(
    base_net_load: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    unidir_sessions: Sequence[_ShiftableSession],
    v2g_sessions: Sequence[_V2GSession],
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
    peak_charge: float,
    bess: tuple[_BessConfig, Sequence[float]] | None = None,
) -> _FlexProfiles | None:
    """Exact joint LP schedule of sessions, V2G and BESS under feeder caps.

    The fallback once every heuristic candidate fails (issue #443): it finds a
    schedule whenever one exists, including ones where sessions or the BESS must
    absorb PV export and where a V2G session must discharge to serve others.

    Per step, ``grid_import - grid_export`` = base load + session charging - V2G
    discharge + BESS charge - BESS discharge, with grid import/export capped by the
    feeder limits. Unidirectional sessions draw exactly ``required_ac_kwh``. V2G and
    BESS (``bess`` = config and per-step retention factors) energies follow
    ``E[t+1] = gamma_t * E[t] + (eta_c * charge - discharge / eta_d) * dt`` inside
    their SoC bounds and end at or above the V2G target / inside the BESS terminal
    bounds. Minimises energy cost (export valued at ``min(export, import)`` price,
    so grid arbitrage stays bounded), degradation and peak demand charge.

    Returns ``None`` when no schedule exists.
    """
    horizon = len(base_net_load)
    lower: list[float] = []
    upper: list[float | None] = []
    cost: list[float] = []
    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    b_eq: list[float] = []

    def _var(lo: float, hi: float | None, c: float) -> int:
        lower.append(lo)
        upper.append(hi)
        cost.append(c)
        return len(cost) - 1

    def _row(terms: Iterable[tuple[int, float]], rhs: float) -> None:
        r = len(b_eq)
        for col, val in terms:
            eq_rows.append(r)
            eq_cols.append(col)
            eq_vals.append(val)
        b_eq.append(rhs)

    grid_imp: list[int] = []
    balance: list[list[tuple[int, float]]] = []
    for t in range(horizon):
        dt = dt_hours[t]
        gi = _var(
            0.0,
            feeder_imp_limits[t] if feeder_imp_limits is not None else None,
            import_prices[t] * dt,
        )
        ge = _var(
            0.0,
            feeder_exp_limits[t] if feeder_exp_limits is not None else None,
            -min(export_prices[t], import_prices[t]) * dt,
        )
        grid_imp.append(gi)
        balance.append([(gi, 1.0), (ge, -1.0)])

    unidir_cols: list[list[int]] = []
    for s in unidir_sessions:
        cols = [_var(0.0, s.p_charge_max_kw, 0.0) for _ in range(s.t_arr, s.t_dep)]
        for col, t in zip(cols, range(s.t_arr, s.t_dep), strict=True):
            balance[t].append((col, -1.0))
        _row(
            ((col, dt_hours[t]) for col, t in zip(cols, range(s.t_arr, s.t_dep))),
            s.required_ac_kwh,
        )
        unidir_cols.append(cols)

    def _storage(
        t_steps: range,
        e_init: float,
        retention: Sequence[float],
        p_c_max: float,
        p_d_max: float,
        eta_c: float,
        eta_d: float,
        deg_c: float,
        deg_d: float,
        e_bounds: tuple[float, float],
        e_last_bounds: tuple[float, float],
    ) -> tuple[list[int], list[int]]:
        charge: list[int] = []
        discharge: list[int] = []
        e_prev = -1
        for t in t_steps:
            dt = dt_hours[t]
            c = _var(0.0, p_c_max, deg_c * dt)
            d = _var(0.0, p_d_max, deg_d * dt)
            lo, hi = e_last_bounds if t == t_steps[-1] else e_bounds
            e = _var(lo, hi, 0.0)
            terms = [(e, 1.0), (c, -eta_c * dt), (d, dt / eta_d)]
            if e_prev < 0:
                _row(terms, retention[t] * e_init)
            else:
                _row([*terms, (e_prev, -retention[t])], 0.0)
            balance[t].extend(((c, -1.0), (d, 1.0)))
            charge.append(c)
            discharge.append(d)
            e_prev = e
        return charge, discharge

    v2g_cols: list[tuple[list[int], list[int]]] = []
    for v in v2g_sessions:
        cap = v.battery_capacity_kwh
        v2g_cols.append(
            _storage(
                range(v.t_arr, v.t_dep),
                v.soc_init * cap,
                [1.0] * horizon,
                v.p_charge_max_kw,
                v.p_discharge_max_kw,
                v.charge_efficiency,
                v.discharge_efficiency,
                v.degradation_eur_per_kwh,
                v.degradation_eur_per_kwh,
                (v.soc_min * cap, v.soc_max * cap),
                (v.soc_target * cap, v.soc_max * cap),
            )
        )

    existing_peak = 0.0
    if bess is not None and bess[0].capacity_kwh > 0.0:
        cfg, gammas = bess
        cap = cfg.capacity_kwh
        existing_peak = cfg.existing_peak_kw
        _storage(
            range(horizon),
            cfg.soc_init * cap,
            gammas,
            cfg.p_charge_max_kw,
            cfg.p_discharge_max_kw,
            cfg.eta_charge,
            cfg.eta_discharge,
            cfg.charge_degradation_eur_per_kwh,
            cfg.discharge_degradation_eur_per_kwh,
            (cfg.effective_soc_min * cap, cfg.soc_max * cap),
            (cfg.soc_terminal_min * cap, cfg.soc_terminal_max * cap),
        )
    elif bess is not None:
        existing_peak = bess[0].existing_peak_kw

    for t in range(horizon):
        _row(balance[t], base_net_load[t])

    a_ub = None
    b_ub = None
    if peak_charge > 0.0:
        peak = _var(existing_peak, None, peak_charge)
        a_ub = _csc_matrix(
            (
                [1.0, -1.0] * horizon,
                (
                    [t for t in range(horizon) for _ in range(2)],
                    [col for gi in grid_imp for col in (gi, peak)],
                ),
            ),
            shape=(horizon, len(cost)),
        )
        b_ub = [0.0] * horizon

    res = _linprog(
        cost,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=_csc_matrix((eq_vals, (eq_rows, eq_cols)), shape=(len(b_eq), len(cost))),
        b_eq=b_eq,
        bounds=list(zip(lower, upper, strict=True)),
        method="highs",
        options={"primal_feasibility_tolerance": 1e-9},
    )
    if res.status != 0:
        return None
    x = res.x

    def _clip(cols: Sequence[int], hi: float) -> list[float]:
        return [min(hi, max(0.0, float(x[col]))) for col in cols]

    unidir_kw = [
        _clip(cols, s.p_charge_max_kw)
        for s, cols in zip(unidir_sessions, unidir_cols, strict=True)
    ]
    v2g_charge_kw = [
        _clip(c_cols, v.p_charge_max_kw)
        for v, (c_cols, _) in zip(v2g_sessions, v2g_cols, strict=True)
    ]
    v2g_discharge_kw = [
        _clip(d_cols, v.p_discharge_max_kw)
        for v, (_, d_cols) in zip(v2g_sessions, v2g_cols, strict=True)
    ]
    return _FlexProfiles(
        unidir_kw=unidir_kw,
        unidir_delivered_ac_kwh=[
            math.fsum(kw * dt_hours[s.t_arr + k] for k, kw in enumerate(prof))
            for s, prof in zip(unidir_sessions, unidir_kw, strict=True)
        ],
        v2g_charge_kw=v2g_charge_kw,
        v2g_discharge_kw=v2g_discharge_kw,
        v2g_delivered_batt_kwh=[
            max(0.0, (v.soc_target - v.soc_init) * v.battery_capacity_kwh)
            for v in v2g_sessions
        ],
        v2g_degradation_eur=math.fsum(
            v.degradation_eur_per_kwh * (c + d) * dt_hours[v.t_arr + k]
            for v, cp, dp in zip(
                v2g_sessions, v2g_charge_kw, v2g_discharge_kw, strict=True
            )
            for k, (c, d) in enumerate(zip(cp, dp, strict=True))
        ),
    )


def _heuristic_flex_profiles(
    base_net_load: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    unidir_sessions: Sequence[_ShiftableSession],
    v2g_sessions: Sequence[_V2GSession],
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
    peak_charge: float,
    base_unidir_profiles: Sequence[Sequence[float]],
    base_unidir_delivered_ac: Sequence[float],
    *,
    allow_unserved_energy: bool,
) -> _FlexProfiles:
    """Coordinated schedule: EDF/max-flow, block coordinate descent, per-session V2G DP.

    Raises ``ValueError`` when a session misses its target and unserved energy is
    not allowed.
    """
    horizon = len(base_net_load)

    # 2) Coordinated smart charging for unidirectional sessions
    n_unidir = len(unidir_sessions)
    if feeder_imp_limits is not None and n_unidir > 0:
        # Start from EDF, falling back to exact bipartite max-flow when heterogeneous caps
        # leave unserved energy under EDF.
        flex_unidir_profiles, flex_unidir_deliv_ac = _edf_allocate_unidir(
            unidir_sessions, base_net_load, dt_hours, feeder_imp_limits
        )
        has_edf_unserved = any(
            s.required_ac_kwh - deliv > _FEAS_TOL
            for s, deliv in zip(unidir_sessions, flex_unidir_deliv_ac, strict=True)
        )
        if has_edf_unserved:
            mf_profiles, mf_deliv_ac = _maxflow_allocate_unidir(
                unidir_sessions, base_net_load, dt_hours, feeder_imp_limits
            )
            if math.fsum(mf_deliv_ac) > math.fsum(flex_unidir_deliv_ac) + _FEAS_TOL:
                flex_unidir_profiles = mf_profiles
                flex_unidir_deliv_ac = mf_deliv_ac
    else:
        flex_unidir_profiles = [list(p) for p in base_unidir_profiles]
        flex_unidir_deliv_ac = list(base_unidir_delivered_ac)

    agg_load = list(base_net_load)
    for s, prof in zip(unidir_sessions, flex_unidir_profiles, strict=True):
        for offset, kw in enumerate(prof):
            agg_load[s.t_arr + offset] = math.fsum((agg_load[s.t_arr + offset], kw))

    # Block coordinate descent over unidirectional sessions
    if n_unidir > 0:
        # Order by largest required energy first (tie-break by tighter deadline)
        order = sorted(
            range(n_unidir),
            key=lambda i: (
                -unidir_sessions[i].required_ac_kwh,
                unidir_sessions[i].t_dep - unidir_sessions[i].t_arr,
                i,
            ),
        )
        prev_exp_viol = _export_excess_kwh(agg_load, feeder_exp_limits, dt_hours)
        prev_obj = _evaluate_load_cost(
            agg_load, import_prices, export_prices, dt_hours, peak_charge
        )
        max_passes = (
            6
            if peak_charge > 0.0
            or feeder_imp_limits is not None
            or feeder_exp_limits is not None
            else 2
        )
        for _ in range(max_passes):
            for idx in order:
                s = unidir_sessions[idx]
                old_prof = flex_unidir_profiles[idx]
                old_deliv = flex_unidir_deliv_ac[idx]
                # Remove session idx from aggregate load
                for offset, kw in enumerate(old_prof):
                    agg_load[s.t_arr + offset] -= kw

                # Compute peak outside [t_arr, t_dep)
                other_peak = 0.0
                if peak_charge > 0.0:
                    for t_out in range(s.t_arr):
                        if agg_load[t_out] > other_peak:
                            other_peak = agg_load[t_out]
                    for t_out in range(s.t_dep, horizon):
                        if agg_load[t_out] > other_peak:
                            other_peak = agg_load[t_out]

                new_prof, new_deliv = _optimize_single_unidir_session(
                    s,
                    agg_load,
                    import_prices,
                    export_prices,
                    dt_hours,
                    feeder_imp_limits,
                    feeder_exp_limits,
                    peak_charge,
                    other_peak,
                )
                # Keep new allocation if it delivers at least as much energy
                if new_deliv + 1e-9 >= old_deliv:
                    flex_unidir_profiles[idx] = new_prof
                    flex_unidir_deliv_ac[idx] = new_deliv
                    chosen = new_prof
                else:
                    chosen = old_prof
                for offset, kw in enumerate(chosen):
                    agg_load[s.t_arr + offset] = math.fsum(
                        (agg_load[s.t_arr + offset], kw)
                    )

            cur_exp_viol = _export_excess_kwh(agg_load, feeder_exp_limits, dt_hours)
            cur_obj = _evaluate_load_cost(
                agg_load, import_prices, export_prices, dt_hours, peak_charge
            )
            if abs(cur_exp_viol - prev_exp_viol) <= 1e-9 and prev_obj - cur_obj <= 1e-9:
                break
            prev_exp_viol = cur_exp_viol
            prev_obj = cur_obj

    # Verify aggregate unserved energy on unidirectional sessions
    for s, deliv_ac in zip(unidir_sessions, flex_unidir_deliv_ac, strict=True):
        deliv_batt = min(s.required_batt_kwh, deliv_ac * s.charge_efficiency)
        shortfall = max(0.0, s.required_batt_kwh - deliv_batt)
        if shortfall <= _FEAS_TOL:
            shortfall = 0.0
        if not allow_unserved_energy and shortfall > 0.0:
            raise ValueError(
                f"Session {s.session_id} deadline infeasible under aggregate feeder limits: "
                f"unserved {shortfall:.4f} kWh"
            )

    # 3) Coordinated V2G sessions via exact Slope Trick DP on each session window
    flex_v2g_charge_profiles: list[list[float]] = []
    flex_v2g_discharge_profiles: list[list[float]] = []
    flex_v2g_delivered_batt: list[float] = []
    v2g_deg_cost_terms: list[float] = []
    for v in v2g_sessions:
        a = v.t_arr
        d = v.t_dep
        other_peak = 0.0
        if peak_charge > 0.0:
            for t_out in range(a):
                if agg_load[t_out] > other_peak:
                    other_peak = agg_load[t_out]
            for t_out in range(d, horizon):
                if agg_load[t_out] > other_peak:
                    other_peak = agg_load[t_out]

        v_cfg = _BessConfig(
            capacity_kwh=v.battery_capacity_kwh,
            p_charge_max_kw=v.p_charge_max_kw,
            p_discharge_max_kw=v.p_discharge_max_kw,
            soc_init=v.soc_init,
            soc_min=v.soc_min,
            soc_max=v.soc_max,
            emergency_reserve_soc=0.0,
            effective_soc_min=v.soc_min,
            soc_terminal_min=v.soc_target,
            soc_terminal_max=v.soc_max,
            eta_charge=v.charge_efficiency,
            eta_discharge=v.discharge_efficiency,
            self_discharge_per_hour=0.0,
            charge_degradation_eur_per_kwh=v.degradation_eur_per_kwh,
            discharge_degradation_eur_per_kwh=v.degradation_eur_per_kwh,
            peak_demand_charge_eur_per_kw=peak_charge,
            existing_peak_kw=other_peak,
        )
        w = d - a
        sub_imp_lim = (
            list(feeder_imp_limits[a:d]) if feeder_imp_limits is not None else None
        )
        sub_exp_lim = (
            list(feeder_exp_limits[a:d]) if feeder_exp_limits is not None else None
        )
        v_sol, _ = _solve_bess_with_peak_charge(
            agg_load[a:d],
            import_prices[a:d],
            export_prices[a:d],
            dt_hours[a:d],
            [1.0] * w,
            v_cfg,
            sub_imp_lim,
            sub_exp_lim,
        )
        req_batt = max(0.0, (v.soc_target - v.soc_init) * v.battery_capacity_kwh)
        if not v_sol.feasible:
            if not allow_unserved_energy:
                # Sessions scheduled earlier may have taken headroom this one needs:
                # re-allocate every session charge-only in one exact max-flow.
                joint = (
                    _joint_charge_only_allocation(
                        unidir_sessions,
                        v2g_sessions,
                        base_net_load,
                        dt_hours,
                        feeder_imp_limits,
                    )
                    if feeder_imp_limits is not None
                    else None
                )
                if joint is not None and feeder_exp_limits is not None:
                    # Charge-only allocation ignores export caps: accept it only when
                    # it leaves no export-cap violation (export relief: issue #443).
                    joint_load = list(base_net_load)
                    joint_sessions: list[_ShiftableSession | _V2GSession] = [
                        *unidir_sessions,
                        *v2g_sessions,
                    ]
                    for sess, prof in zip(
                        joint_sessions, [*joint[0], *joint[2]], strict=True
                    ):
                        for offset, kw in enumerate(prof):
                            joint_load[sess.t_arr + offset] += kw
                    if (
                        _export_excess_kwh(joint_load, feeder_exp_limits, dt_hours)
                        > _FEAS_TOL
                    ):
                        joint = None
                if joint is None:
                    raise ValueError(
                        f"V2G eGSE session {v.session_id} infeasible under feeder/target constraints"
                    )
                flex_unidir_profiles, flex_unidir_deliv_ac, v2g_charge = joint
                flex_v2g_charge_profiles = [list(p) for p in v2g_charge]
                flex_v2g_discharge_profiles = [
                    [0.0] * (s.t_dep - s.t_arr) for s in v2g_sessions
                ]
                flex_v2g_delivered_batt = [
                    max(0.0, (s.soc_target - s.soc_init) * s.battery_capacity_kwh)
                    for s in v2g_sessions
                ]
                v2g_deg_cost_terms = []
                break
            # Fall back to feeder-capped ASAP charge profile and track actual delivered energy
            slot_caps: list[float] | None = None
            if feeder_imp_limits is not None:
                slot_caps = [
                    max(0.0, feeder_imp_limits[a + offset] - agg_load[a + offset])
                    for offset in range(w)
                ]
            req_ac = req_batt / v.charge_efficiency
            fb_p, fb_deliv_ac = _asap_session_profile(
                a, d, req_ac, v.p_charge_max_kw, dt_hours, slot_caps=slot_caps
            )
            deliv_batt = min(req_batt, fb_deliv_ac * v.charge_efficiency)
            flex_v2g_delivered_batt.append(deliv_batt)
            flex_v2g_charge_profiles.append(list(fb_p))
            flex_v2g_discharge_profiles.append([0.0] * w)
            for offset, kw in enumerate(fb_p):
                agg_load[a + offset] = math.fsum((agg_load[a + offset], kw))
        else:
            net_p = [
                c - dis
                for c, dis in zip(
                    v_sol.bess_charge_kw, v_sol.bess_discharge_kw, strict=True
                )
            ]
            flex_v2g_delivered_batt.append(req_batt)
            flex_v2g_charge_profiles.append(v_sol.bess_charge_kw)
            flex_v2g_discharge_profiles.append(v_sol.bess_discharge_kw)
            v2g_deg_cost_terms.append(v_sol.degradation_cost_eur)
            for offset, kw in enumerate(net_p):
                agg_load[a + offset] = math.fsum((agg_load[a + offset], kw))

    return _FlexProfiles(
        unidir_kw=flex_unidir_profiles,
        unidir_delivered_ac_kwh=flex_unidir_deliv_ac,
        v2g_charge_kw=flex_v2g_charge_profiles,
        v2g_discharge_kw=flex_v2g_discharge_profiles,
        v2g_delivered_batt_kwh=flex_v2g_delivered_batt,
        v2g_degradation_eur=math.fsum(v2g_deg_cost_terms),
    )


def _schedule_sessions_core(
    base_net_load: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    unidir_sessions: Sequence[_ShiftableSession],
    v2g_sessions: Sequence[_V2GSession],
    feeder_imp_limits: Sequence[float] | None,
    feeder_exp_limits: Sequence[float] | None,
    peak_charge: float,
    *,
    allow_unserved_energy: bool,
    flex: _FlexProfiles | None = None,
) -> dict[str, Any]:
    """Baseline (ASAP) vs coordinated session schedule with per-session metrics.

    ``flex`` supplies a precomputed coordinated schedule (the exact joint LP);
    by default the heuristic in ``_heuristic_flex_profiles`` computes it.
    """
    horizon = len(base_net_load)

    # 1) Uncoordinated ASAP baseline for all sessions (including V2G treated as unidirectional ASAP)
    base_aircraft_kw = [0.0] * horizon
    base_egse_kw = [0.0] * horizon
    base_unidir_profiles: list[list[float]] = []
    base_unidir_delivered_ac: list[float] = []
    for s in unidir_sessions:
        prof, deliv_ac = _asap_session_profile(
            s.t_arr, s.t_dep, s.required_ac_kwh, s.p_charge_max_kw, dt_hours
        )
        base_unidir_profiles.append(prof)
        base_unidir_delivered_ac.append(deliv_ac)
        target_arr = base_aircraft_kw if s.category == "aircraft" else base_egse_kw
        for offset, kw in enumerate(prof):
            target_arr[s.t_arr + offset] = math.fsum((target_arr[s.t_arr + offset], kw))

    base_v2g_profiles: list[list[float]] = []
    base_v2g_delivered_ac: list[float] = []
    base_v2g_delivered_batt: list[float] = []
    for v in v2g_sessions:
        req_batt = max(0.0, (v.soc_target - v.soc_init) * v.battery_capacity_kwh)
        req_ac = req_batt / v.charge_efficiency
        prof, deliv_ac = _asap_session_profile(
            v.t_arr, v.t_dep, req_ac, v.p_charge_max_kw, dt_hours
        )
        base_v2g_profiles.append(prof)
        base_v2g_delivered_ac.append(deliv_ac)
        base_v2g_delivered_batt.append(min(req_batt, deliv_ac * v.charge_efficiency))
        for offset, kw in enumerate(prof):
            base_egse_kw[v.t_arr + offset] = math.fsum(
                (base_egse_kw[v.t_arr + offset], kw)
            )

    base_total_net_load = [
        math.fsum((b, a, e))
        for b, a, e in zip(base_net_load, base_aircraft_kw, base_egse_kw, strict=True)
    ]

    exact_schedule = flex is not None
    if flex is None:
        flex = _heuristic_flex_profiles(
            base_net_load,
            import_prices,
            export_prices,
            dt_hours,
            unidir_sessions,
            v2g_sessions,
            feeder_imp_limits,
            feeder_exp_limits,
            peak_charge,
            base_unidir_profiles,
            base_unidir_delivered_ac,
            allow_unserved_energy=allow_unserved_energy,
        )
    flex_unidir_profiles = flex.unidir_kw
    flex_unidir_deliv_ac = flex.unidir_delivered_ac_kwh
    flex_v2g_charge_profiles = flex.v2g_charge_kw
    flex_v2g_discharge_profiles = flex.v2g_discharge_kw
    flex_v2g_net_profiles = [
        [c - dis for c, dis in zip(cp, dp, strict=True)]
        for cp, dp in zip(
            flex_v2g_charge_profiles, flex_v2g_discharge_profiles, strict=True
        )
    ]
    flex_v2g_delivered_batt = flex.v2g_delivered_batt_kwh

    # Assemble flexible aircraft & eGSE aggregate profiles
    flex_aircraft_kw = [0.0] * horizon
    flex_egse_kw = [0.0] * horizon
    for s, prof in zip(unidir_sessions, flex_unidir_profiles, strict=True):
        target_arr = flex_aircraft_kw if s.category == "aircraft" else flex_egse_kw
        for offset, kw in enumerate(prof):
            target_arr[s.t_arr + offset] = math.fsum((target_arr[s.t_arr + offset], kw))
    for v, net_p in zip(v2g_sessions, flex_v2g_net_profiles, strict=True):
        for offset, kw in enumerate(net_p):
            flex_egse_kw[v.t_arr + offset] = math.fsum(
                (flex_egse_kw[v.t_arr + offset], kw)
            )

    flex_total_net_load = [
        math.fsum((b, a, e))
        for b, a, e in zip(base_net_load, flex_aircraft_kw, flex_egse_kw, strict=True)
    ]

    # Ensure charging coordination alone is never worse than ASAP when feeder-feasible
    v2g_deg_cost = flex.v2g_degradation_eur
    base_cost = _evaluate_load_cost(
        base_total_net_load, import_prices, export_prices, dt_hours, peak_charge
    )
    flex_cost = _evaluate_load_cost(
        flex_total_net_load,
        import_prices,
        export_prices,
        dt_hours,
        peak_charge,
        extra_cost_eur=v2g_deg_cost,
    )
    base_feeder_ok = True
    if feeder_imp_limits is not None:
        base_feeder_ok = base_feeder_ok and all(
            v <= lim + _FEAS_TOL
            for v, lim in zip(base_total_net_load, feeder_imp_limits, strict=True)
        )
    if feeder_exp_limits is not None:
        base_feeder_ok = base_feeder_ok and all(
            -v <= lim + _FEAS_TOL
            for v, lim in zip(base_total_net_load, feeder_exp_limits, strict=True)
        )
    # (Skipped for the exact LP schedule: it already minimises this cost under caps.)
    if not exact_schedule and base_feeder_ok and flex_cost > base_cost + 1e-9:
        flex_aircraft_kw = list(base_aircraft_kw)
        flex_egse_kw = list(base_egse_kw)
        flex_total_net_load = list(base_total_net_load)
        flex_unidir_profiles = [list(p) for p in base_unidir_profiles]
        flex_unidir_deliv_ac = list(base_unidir_delivered_ac)
        flex_v2g_net_profiles = [list(p) for p in base_v2g_profiles]
        flex_v2g_charge_profiles = [list(p) for p in base_v2g_profiles]
        flex_v2g_discharge_profiles = [
            [0.0] * (v.t_dep - v.t_arr) for v in v2g_sessions
        ]
        flex_v2g_delivered_batt = list(base_v2g_delivered_batt)
        v2g_deg_cost = 0.0

    # Build consistent per-session summaries & KPIs for both flexible and baseline schedules
    flex_metrics = _build_session_metrics(
        unidir_sessions,
        flex_unidir_profiles,
        flex_unidir_deliv_ac,
        v2g_sessions,
        flex_v2g_charge_profiles,
        flex_v2g_discharge_profiles,
        flex_v2g_net_profiles,
        flex_v2g_delivered_batt,
        dt_hours,
    )
    base_metrics = _build_session_metrics(
        unidir_sessions,
        base_unidir_profiles,
        base_unidir_delivered_ac,
        v2g_sessions,
        base_v2g_profiles,
        [[0.0] * (v.t_dep - v.t_arr) for v in v2g_sessions],
        base_v2g_profiles,
        base_v2g_delivered_batt,
        dt_hours,
    )

    return {
        "baseline_aircraft_charge_kw": base_aircraft_kw,
        "baseline_egse_kw": base_egse_kw,
        "baseline_total_net_load_kw": base_total_net_load,
        "flexible_aircraft_charge_kw": flex_aircraft_kw,
        "flexible_egse_kw": flex_egse_kw,
        "flexible_total_net_load_kw": flex_total_net_load,
        "v2g_degradation_cost_eur": v2g_deg_cost,
        "unserved_aircraft_energy_kwh": flex_metrics["unserved_aircraft_energy_kwh"],
        "unserved_egse_energy_kwh": flex_metrics["unserved_egse_energy_kwh"],
        "unserved_turnaround_energy_kwh": flex_metrics[
            "unserved_turnaround_energy_kwh"
        ],
        "aircraft_charger_utilization_pct": flex_metrics[
            "aircraft_charger_utilization_pct"
        ],
        "egse_charger_utilization_pct": flex_metrics["egse_charger_utilization_pct"],
        "overall_charger_utilization_pct": flex_metrics[
            "overall_charger_utilization_pct"
        ],
        "avoided_diesel_gse_liters": flex_metrics["avoided_diesel_gse_liters"],
        "sessions": flex_metrics["sessions"],
        "baseline_unserved_aircraft_energy_kwh": base_metrics[
            "unserved_aircraft_energy_kwh"
        ],
        "baseline_unserved_egse_energy_kwh": base_metrics["unserved_egse_energy_kwh"],
        "baseline_unserved_turnaround_energy_kwh": base_metrics[
            "unserved_turnaround_energy_kwh"
        ],
        "baseline_aircraft_charger_utilization_pct": base_metrics[
            "aircraft_charger_utilization_pct"
        ],
        "baseline_egse_charger_utilization_pct": base_metrics[
            "egse_charger_utilization_pct"
        ],
        "baseline_overall_charger_utilization_pct": base_metrics[
            "overall_charger_utilization_pct"
        ],
        "baseline_avoided_diesel_gse_liters": base_metrics["avoided_diesel_gse_liters"],
        "baseline_sessions": base_metrics["sessions"],
    }


def schedule_egse_and_aircraft_charging(params: Mapping[str, Any]) -> dict[str, Any]:
    """Schedule shiftable eGSE fleet & regional electric aircraft charging sessions.

    Args:
        params: Mapping with keys:
            - ``import_prices_eur_per_kwh``: Sequence of import prices (EUR/kWh).
            - ``export_prices_eur_per_kwh`` (optional): Sequence of export prices.
            - ``base_net_load_kw`` (optional): Non-shiftable apron + terminal - PV load (kW).
            - ``dt_hours`` (float or sequence > 0, default 1.0).
            - ``egse_sessions`` (optional): Sequence of eGSE session dicts.
            - ``aircraft_charging_sessions`` (optional): Sequence of electric aircraft dicts.
            - ``feeder_import_limit_kw`` (optional): Scalar or sequence >= 0 (kW).
            - ``feeder_export_limit_kw`` (optional): Scalar or sequence >= 0 (kW).
            - ``peak_demand_charge_eur_per_kw`` (float >= 0, default 0.0).
            - ``allow_unserved_energy`` (bool, default False).

    Returns:
        Dict with baseline vs flexible profiles, charger utilization, avoided diesel
        liters, unserved turnaround energy (0.0 on feasible schedules), and per-session logs.
    """
    cfg = _require_mapping(params, "params")
    import_prices = _require_float_sequence(
        cfg.get("import_prices_eur_per_kwh"), "import_prices_eur_per_kwh"
    )
    horizon = len(import_prices)
    export_prices = _resolve_export_prices(
        import_prices,
        cfg.get("export_prices_eur_per_kwh"),
        cfg.get("export_price_ratio"),
        cfg.get("export_spread_eur_per_kwh"),
    )
    base_net_load = _expand_scalar_or_series(
        cfg.get("base_net_load_kw"), "base_net_load_kw", horizon, default=0.0
    )
    dt_hours = _expand_scalar_or_series(
        cfg.get("dt_hours"),
        "dt_hours",
        horizon,
        default=1.0,
        min_val=0.0,
        strict_min=True,
    )
    feeder_imp = _expand_optional_limit_series(
        cfg.get("feeder_import_limit_kw"), "feeder_import_limit_kw", horizon
    )
    feeder_exp = _expand_optional_limit_series(
        cfg.get("feeder_export_limit_kw"), "feeder_export_limit_kw", horizon
    )
    peak_charge = _require_float(
        cfg.get("peak_demand_charge_eur_per_kw", 0.0),
        "peak_demand_charge_eur_per_kw",
        min_val=0.0,
    )
    allow_unserved = _require_bool(
        cfg.get("allow_unserved_energy", False), "allow_unserved_energy"
    )

    unidir, v2g = _parse_egse_and_aircraft_sessions(
        cfg.get("egse_sessions"),
        cfg.get("aircraft_charging_sessions"),
        horizon,
        dt_hours,
        allow_unserved_energy=allow_unserved,
    )
    try:
        sched: dict[str, Any] | None = _schedule_sessions_core(
            base_net_load,
            import_prices,
            export_prices,
            dt_hours,
            unidir,
            v2g,
            feeder_imp,
            feeder_exp,
            peak_charge,
            allow_unserved_energy=allow_unserved,
        )
        heuristic_error: ValueError | None = None
    except ValueError as exc:
        sched = None
        heuristic_error = exc
    if sched is not None and not _exceeds_feeder_caps(
        sched["flexible_total_net_load_kw"], feeder_imp, feeder_exp
    ):
        return sched
    # The heuristic missed a target or a feeder cap: the exact joint LP finds a
    # compliant schedule whenever one exists.
    lp_flex = _joint_lp_flex_profiles(
        base_net_load,
        import_prices,
        export_prices,
        dt_hours,
        unidir,
        v2g,
        feeder_imp,
        feeder_exp,
        peak_charge,
    )
    if lp_flex is not None:
        return _schedule_sessions_core(
            base_net_load,
            import_prices,
            export_prices,
            dt_hours,
            unidir,
            v2g,
            feeder_imp,
            feeder_exp,
            peak_charge,
            allow_unserved_energy=allow_unserved,
            flex=lp_flex,
        )
    if sched is None:
        raise ValueError(str(heuristic_error)) from heuristic_error
    return sched


# ---------------------------------------------------------------------------
# Section 4: Full Airport eGSE & Electric Aircraft Microgrid Simulation
# ---------------------------------------------------------------------------


def _evaluate_idle_bess_baseline(
    net_load: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    bess_cfg: _BessConfig,
    feeder_imp: Sequence[float] | None,
    feeder_exp: Sequence[float] | None,
) -> tuple[bool, bool, bool, float, dict[str, Any]]:
    """Evaluate idle-BESS baseline and check both feeder and terminal-SoC feasibility.

    Returns (idle_fully_feasible, feeder_feasible, soc_feasible, max_feeder_violation_kw, summary_dict).
    """
    horizon = len(net_load)
    g_imp_list: list[float] = []
    g_exp_list: list[float] = []
    e_terms: list[float] = []
    max_violation = 0.0

    for t in range(horizon):
        net = net_load[t]
        g_imp = net if net > 0.0 else 0.0
        g_exp = -net if net < 0.0 else 0.0
        g_imp_list.append(g_imp)
        g_exp_list.append(g_exp)
        e_terms.append(
            (import_prices[t] * g_imp - export_prices[t] * g_exp) * dt_hours[t]
        )
        if feeder_imp is not None and g_imp > feeder_imp[t]:
            max_violation = max(max_violation, g_imp - feeder_imp[t])
        if feeder_exp is not None and g_exp > feeder_exp[t]:
            max_violation = max(max_violation, g_exp - feeder_exp[t])

    feeder_ok = max_violation <= _FEAS_TOL

    # Check whether an idle BESS satisfies SoC bounds & terminal SoC constraint
    soc_ok = True
    if bess_cfg.capacity_kwh > 0.0:
        e_cur = bess_cfg.soc_init * bess_cfg.capacity_kwh
        e_min = bess_cfg.effective_soc_min * bess_cfg.capacity_kwh
        e_max = bess_cfg.soc_max * bess_cfg.capacity_kwh
        for t in range(horizon):
            e_cur *= gammas[t]
            if t < horizon - 1 and (
                e_cur < e_min - _FEAS_TOL or e_cur > e_max + _FEAS_TOL
            ):
                soc_ok = False
                break
        e_term_min = bess_cfg.soc_terminal_min * bess_cfg.capacity_kwh
        e_term_max = bess_cfg.soc_terminal_max * bess_cfg.capacity_kwh
        if e_cur < e_term_min - _FEAS_TOL or e_cur > e_term_max + _FEAS_TOL:
            soc_ok = False

    energy_cost = math.fsum(e_terms)
    peak_imp = max(bess_cfg.existing_peak_kw, max(g_imp_list, default=0.0))
    peak_cost = bess_cfg.peak_demand_charge_eur_per_kw * peak_imp
    total_cost = math.fsum((energy_cost, peak_cost))

    return (
        feeder_ok and soc_ok,
        feeder_ok,
        soc_ok,
        max_violation,
        {
            "grid_import_kw": g_imp_list,
            "grid_export_kw": g_exp_list,
            "peak_import_kw": peak_imp,
            "energy_cost_eur": energy_cost,
            "degradation_cost_eur": 0.0,
            "peak_demand_cost_eur": peak_cost,
            "total_cost_eur": total_cost,
            "bess_mode": "idle",
        },
    )


def _solve_baseline_bess_with_min_feeder_slack(
    net_load: Sequence[float],
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    bess_cfg: _BessConfig,
    feeder_imp: Sequence[float] | None,
    feeder_exp: Sequence[float] | None,
) -> tuple[_SinglePassSolution, float]:
    """Solve minimal-violation SoC-maintenance baseline BESS without price arbitrage.

    Computes the minimum minimax feeder-cap slack needed for SoC feasibility, then
    solves a price-blind minimal-violation / minimal-throughput Slope Trick DP
    bounded by that slack so non-bottleneck steps never incur feeder violations or
    opportunistic price arbitrage.
    """
    max_imp_excess = 0.0
    if feeder_imp is not None:
        for nl, lim in zip(net_load, feeder_imp, strict=True):
            need = nl + bess_cfg.p_charge_max_kw - lim
            if need > max_imp_excess:
                max_imp_excess = need
    max_exp_excess = 0.0
    if feeder_exp is not None:
        for nl, lim in zip(net_load, feeder_exp, strict=True):
            need = -nl + bess_cfg.p_discharge_max_kw - lim
            if need > max_exp_excess:
                max_exp_excess = need

    lo = 0.0
    hi = max(max_imp_excess, max_exp_excess) + 1.0
    imp_hi = [lim + hi for lim in feeder_imp] if feeder_imp is not None else None
    exp_hi = [lim + hi for lim in feeder_exp] if feeder_exp is not None else None
    if not _check_bess_feasibility(
        net_load, dt_hours, gammas, bess_cfg, imp_hi, exp_hi, peak_cap_kw=None
    ):
        return _infeasible_solution(), 0.0

    for _ in range(56):
        if hi - lo <= 1e-12 * max(1.0, hi):
            break
        mid = 0.5 * (lo + hi)
        imp_try = [lim + mid for lim in feeder_imp] if feeder_imp is not None else None
        exp_try = [lim + mid for lim in feeder_exp] if feeder_exp is not None else None
        if _check_bess_feasibility(
            net_load, dt_hours, gammas, bess_cfg, imp_try, exp_try, peak_cap_kw=None
        ):
            hi = mid
        else:
            lo = mid

    slack = hi
    rel_imp = [lim + slack for lim in feeder_imp] if feeder_imp is not None else None
    rel_exp = [lim + slack for lim in feeder_exp] if feeder_exp is not None else None
    sol = _solve_bess_fixed_peak(
        net_load,
        import_prices,
        export_prices,
        dt_hours,
        gammas,
        bess_cfg,
        rel_imp,
        rel_exp,
        peak_cap_kw=None,
        maintenance_mode=True,
        maintenance_feeder_imp=feeder_imp,
        maintenance_feeder_exp=feeder_exp,
    )
    if not sol.feasible:
        sol = _solve_bess_fixed_peak(
            net_load,
            import_prices,
            export_prices,
            dt_hours,
            gammas,
            bess_cfg,
            None,
            None,
            peak_cap_kw=None,
            maintenance_mode=True,
            maintenance_feeder_imp=feeder_imp,
            maintenance_feeder_exp=feeder_exp,
        )

    max_viol = 0.0
    if sol.feasible:
        if feeder_imp is not None:
            for g, lim in zip(sol.grid_import_kw, feeder_imp, strict=True):
                if g > lim:
                    max_viol = max(max_viol, g - lim)
        if feeder_exp is not None:
            for g, lim in zip(sol.grid_export_kw, feeder_exp, strict=True):
                if g > lim:
                    max_viol = max(max_viol, g - lim)
    return sol, max_viol


def _estimate_bess_feeder_assist(
    base_fixed_net_load: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    bess_cfg: _BessConfig,
    feeder_imp: Sequence[float] | None,
    feeder_exp: Sequence[float] | None,
    *,
    has_unidir: bool,
    has_v2g: bool,
) -> tuple[list[float], list[float]]:
    """Compute per-step reachable BESS import (discharge) & export (charge) assist (kW).

    Caps each step's advertised assist by both inverter power rating and reachable
    battery energy above ``effective_soc_min`` (for discharge) or below ``soc_max``
    (for charge), preventing phantom assist when the BESS starts at an SoC bound.
    """
    horizon = len(base_fixed_net_load)
    if bess_cfg.capacity_kwh <= 0.0:
        return [0.0] * horizon, [0.0] * horizon

    e_min = bess_cfg.effective_soc_min * bess_cfg.capacity_kwh
    e_max = bess_cfg.soc_max * bess_cfg.capacity_kwh
    e_term_min = bess_cfg.soc_terminal_min * bess_cfg.capacity_kwh
    e_term_max = bess_cfg.soc_terminal_max * bess_cfg.capacity_kwh
    e_hi = bess_cfg.soc_init * bess_cfg.capacity_kwh
    e_lo = e_hi

    imp_assist: list[float] = [0.0] * horizon
    exp_assist: list[float] = [0.0] * horizon

    for t in range(horizon):
        dt = dt_hours[t]
        g_t = gammas[t]
        box_lo = e_term_min if t == horizon - 1 else e_min
        box_hi = e_term_max if t == horizon - 1 else e_max

        avail_dis_batt = max(0.0, g_t * e_hi - box_lo)
        imp_assist[t] = min(
            bess_cfg.p_discharge_max_kw,
            (avail_dis_batt * bess_cfg.eta_discharge) / dt,
        )

        avail_chg_batt = max(0.0, box_hi - g_t * e_lo)
        exp_assist[t] = min(
            bess_cfg.p_charge_max_kw,
            avail_chg_batt / (bess_cfg.eta_charge * dt),
        )

        if feeder_imp is not None and not has_v2g:
            max_chg_kw = min(
                bess_cfg.p_charge_max_kw,
                max(0.0, feeder_imp[t] - base_fixed_net_load[t]),
            )
        else:
            max_chg_kw = bess_cfg.p_charge_max_kw
        e_hi = min(
            box_hi,
            max(box_lo, g_t * e_hi + bess_cfg.eta_charge * max_chg_kw * dt),
        )

        if feeder_exp is not None and not has_unidir and not has_v2g:
            max_dis_kw = min(
                bess_cfg.p_discharge_max_kw,
                max(0.0, feeder_exp[t] + base_fixed_net_load[t]),
            )
        else:
            max_dis_kw = bess_cfg.p_discharge_max_kw
        e_lo = max(
            box_lo,
            min(box_hi, g_t * e_lo - (max_dis_kw / bess_cfg.eta_discharge) * dt),
        )

    return imp_assist, exp_assist


def _joint_bess_reserve_flow_kw(
    demands: Sequence[tuple[int, int, float, float]],
    slot_cap_kwh: Sequence[float],
    dt_hours: Sequence[float],
    bess_demand_kwh: Sequence[float],
    bess_supply_kwh: float,
    chain_cap_kwh: Sequence[float],
    p_charge_max_kw: float,
    p_discharge_max_kw: float,
) -> list[float] | None:
    """Max-flow split of feeder headroom between sessions and a virtual BESS.

    Graph: ``source -> slot t`` (feeder headroom), ``slot t -> session -> sink``
    (session energy, must saturate), ``slot t <-> bess t`` (charge / discharge
    power), ``bess t -> bess t+1`` (stored energy, ``chain_cap_kwh[t]``),
    ``bess t -> sink`` (``bess_demand_kwh[t]``, must saturate) and
    ``source -> bess 0`` (``bess_supply_kwh``). Returns the BESS's net grid-side
    charging per step (kW, negative = discharge) when every demand is served,
    else ``None``.
    """
    horizon = len(slot_cap_kwh)
    n = len(demands)
    source = 0
    slot_offset = 1
    bess_offset = 1 + horizon
    sess_offset = 1 + 2 * horizon
    sink = sess_offset + n
    eps = 1e-12

    adj: list[list[int]] = [[] for _ in range(sink + 1)]
    edge_to: list[int] = []
    edge_cap: list[float] = []

    def _add_edge(u: int, v: int, cap_kwh: float) -> int:
        fwd = len(edge_to)
        edge_to.append(v)
        edge_cap.append(cap_kwh)
        adj[u].append(fwd)
        edge_to.append(u)
        edge_cap.append(0.0)
        adj[v].append(fwd + 1)
        return fwd

    sink_edges: list[int] = []
    for i, (t_arr, t_dep, req_e, p_max) in enumerate(demands):
        if req_e <= eps:
            continue
        sink_edges.append(_add_edge(sess_offset + i, sink, req_e))
        for t in range(t_arr, t_dep):
            c_edge = min(req_e, p_max * dt_hours[t])
            if c_edge > eps:
                _add_edge(slot_offset + t, sess_offset + i, c_edge)

    if bess_supply_kwh > eps:
        _add_edge(source, bess_offset, bess_supply_kwh)
    charge_edges: list[int] = []
    discharge_edges: list[int] = []
    for t in range(horizon):
        if slot_cap_kwh[t] > eps:
            _add_edge(source, slot_offset + t, slot_cap_kwh[t])
        if bess_demand_kwh[t] > eps:
            sink_edges.append(_add_edge(bess_offset + t, sink, bess_demand_kwh[t]))
        if t + 1 < horizon and chain_cap_kwh[t] > eps:
            _add_edge(bess_offset + t, bess_offset + t + 1, chain_cap_kwh[t])
        charge_edges.append(
            _add_edge(slot_offset + t, bess_offset + t, p_charge_max_kw * dt_hours[t])
        )
        discharge_edges.append(
            _add_edge(
                bess_offset + t, slot_offset + t, p_discharge_max_kw * dt_hours[t]
            )
        )

    total_demand = math.fsum(edge_cap[e] for e in sink_edges)
    _dinic_max_flow(adj, edge_to, edge_cap, source, sink)
    served = math.fsum(edge_cap[e ^ 1] for e in sink_edges)
    if served < total_demand - _FEAS_TOL:
        return None
    return [
        (edge_cap[c ^ 1] - edge_cap[d ^ 1]) / dt_hours[t]
        for t, (c, d) in enumerate(zip(charge_edges, discharge_edges, strict=True))
    ]


def _joint_bess_reserve_candidates_kw(
    unidir_sessions: Sequence[_ShiftableSession],
    v2g_sessions: Sequence[_V2GSession],
    base_net_load: Sequence[float],
    dt_hours: Sequence[float],
    gammas: Sequence[float],
    bess_cfg: _BessConfig,
    feeder_imp_limits: Sequence[float],
) -> list[list[float]]:
    """BESS net-charging reserves (kW) under which sessions and BESS SoC both fit.

    Treats the BESS as a virtual session in the session max-flow, so the headroom
    split is jointly feasible with the real sessions (V2G sessions enter as
    charge-only). ``lower[t]`` is the lowest end-of-step energy from which
    ``effective_soc_min`` and ``soc_terminal_min`` stay reachable at full charge
    power; its increments are the BESS's must-serve demands.

    1. Storage model (charge, discharge, stored energy up to ``soc_max``): exact
       when the BESS is lossless, a relaxation otherwise.
    2. With losses, a charge-only model in grid kWh whose cumulative deadlines
       count self-discharge as if all charging happened at t=0 (sufficient).
    3. Last, charging only what ``lower`` forces, as late as possible (ignores the
       sessions; it can still succeed when the conservative model is too strict).
    """
    horizon = len(base_net_load)
    cap = bess_cfg.capacity_kwh
    e_min = bess_cfg.effective_soc_min * cap
    e_term = max(e_min, bess_cfg.soc_terminal_min * cap)
    e_init = bess_cfg.soc_init * cap
    slot_cap_kwh = [
        max(0.0, feeder_imp_limits[t] - base_net_load[t]) * dt_hours[t]
        for t in range(horizon)
    ]
    demands: list[tuple[int, int, float, float]] = [
        (s.t_arr, s.t_dep, s.required_ac_kwh, s.p_charge_max_kw)
        for s in unidir_sessions
    ]
    for v in v2g_sessions:
        req_batt = max(0.0, (v.soc_target - v.soc_init) * v.battery_capacity_kwh)
        demands.append(
            (v.t_arr, v.t_dep, req_batt / v.charge_efficiency, v.p_charge_max_kw)
        )

    def _lower_bounds(eta_c: float, retention: Sequence[float]) -> list[float]:
        lower = [0.0] * horizon
        lower[-1] = e_term
        for t in range(horizon - 1, 0, -1):
            max_gain = eta_c * bess_cfg.p_charge_max_kw * dt_hours[t]
            lower[t - 1] = max(e_min, (lower[t] - max_gain) / retention[t])
        return lower

    candidates: list[list[float]] = []

    # 1) Lossless storage model (stored kWh above lower[t]).
    lower = _lower_bounds(1.0, [1.0] * horizon)
    storage_demand = [max(0.0, lower[0] - e_init)] + [
        lower[t] - lower[t - 1] for t in range(1, horizon)
    ]
    reserve = _joint_bess_reserve_flow_kw(
        demands,
        slot_cap_kwh,
        dt_hours,
        storage_demand,
        max(0.0, e_init - lower[0]),
        [max(0.0, bess_cfg.soc_max * cap - lo) for lo in lower],
        bess_cfg.p_charge_max_kw,
        bess_cfg.p_discharge_max_kw,
    )
    if reserve is not None:
        candidates.append(reserve)

    lossless = (
        bess_cfg.eta_charge == 1.0
        and bess_cfg.eta_discharge == 1.0
        and all(g == 1.0 for g in gammas)
    )
    lower = _lower_bounds(bess_cfg.eta_charge, gammas)
    if not lossless:
        # 2) Conservative charge-only model (cumulative grid kWh drawn by end of step k).
        deadline_kwh = [0.0] * horizon
        retention_from_0 = 1.0
        retention_from_1 = 1.0
        need_prev = 0.0
        for k in range(horizon):
            retention_from_0 *= gammas[k]
            if k > 0:
                retention_from_1 *= gammas[k]
            if retention_from_1 < _MIN_RETENTION_FACTOR:
                # Charge drawn at t=0 has all but decayed by step k (product
                # underflow): the model cannot certify this horizon, so skip it.
                break
            need = max(
                need_prev,
                (lower[k] - e_init * retention_from_0)
                / (bess_cfg.eta_charge * retention_from_1),
            )
            deadline_kwh[k] = need - need_prev
            need_prev = need
        else:
            reserve = _joint_bess_reserve_flow_kw(
                demands,
                slot_cap_kwh,
                dt_hours,
                deadline_kwh,
                0.0,
                [math.inf] * horizon,
                bess_cfg.p_charge_max_kw,
                0.0,
            )
            if reserve is not None:
                candidates.append(reserve)

    # 3) As-late-as-possible charging of exactly what ``lower`` forces.
    alap = [0.0] * horizon
    energy = e_init
    for t in range(horizon):
        decayed = gammas[t] * energy
        need_kw = max(0.0, lower[t] - decayed) / (bess_cfg.eta_charge * dt_hours[t])
        alap[t] = min(bess_cfg.p_charge_max_kw, need_kw)
        energy = decayed + bess_cfg.eta_charge * alap[t] * dt_hours[t]
    candidates.append(alap)
    return candidates


def simulate_airport_egse_microgrid(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run full airport eGSE, electric aircraft turnaround, PV & BESS microgrid simulation.

    Compares an uncoordinated plug-and-charge baseline against coordinated eGSE +
    electric aircraft smart charging + exact O(T log T) Slope Trick BESS peak-shaving
    and tariff co-optimization. Guarantees ``flexible_cost <= baseline_cost`` on every
    feasible scenario while tracking avoided APU Jet-A1 & diesel GSE CO2e emissions.

    Args:
        params: Mapping with keys:
            - ``import_prices_eur_per_kwh``: Sequence of import spot prices (EUR/kWh).
            - ``export_prices_eur_per_kwh`` (optional): Sequence of export prices.
            - ``dt_hours`` (float or sequence > 0, default 1.0).
            - ``ambient_temp_c`` (float or sequence, °C, default 15.0).
            - ``pv_generation_kw`` (float or sequence >= 0, kW, default 0.0).
            - ``terminal_base_load_kw`` (float or sequence >= 0, kW, default 0.0).
            - ``grid_co2_kg_per_kwh`` (float or sequence >= 0, default 0.295).
            - ``turnarounds`` (optional): Sequence of aircraft turnaround dicts.
            - ``egse_sessions`` (optional): Sequence of eGSE charging session dicts.
            - ``aircraft_charging_sessions`` (optional): Extra electric aircraft sessions.
            - ``bess`` (optional): Mapping of airport microgrid BESS parameters.
            - ``feeder_import_limit_kw`` (optional): Scalar or sequence >= 0 (kW).
            - ``feeder_export_limit_kw`` (optional): Scalar or sequence >= 0 (kW).
            - ``peak_demand_charge_eur_per_kw`` (float >= 0, default 0.0).
            - ``existing_peak_kw`` (float >= 0, default 0.0).
            - ``allow_unserved_energy`` (bool, default False).
            - ``jet_a1_co2_kg_per_kg`` (float >= 0, default 3.16).
            - ``diesel_co2_kg_per_liter`` (float >= 0, default 2.68).

    Returns:
        Dict with ``baseline``, ``flexible``, ``kpis``, ``apron_loads``, and ``profiles``.
    """
    cfg = _require_mapping(params, "params")
    import_prices = _require_float_sequence(
        cfg.get("import_prices_eur_per_kwh"), "import_prices_eur_per_kwh"
    )
    horizon = len(import_prices)
    export_prices = _resolve_export_prices(
        import_prices,
        cfg.get("export_prices_eur_per_kwh"),
        cfg.get("export_price_ratio"),
        cfg.get("export_spread_eur_per_kwh"),
    )
    dt_hours = _expand_scalar_or_series(
        cfg.get("dt_hours"),
        "dt_hours",
        horizon,
        default=1.0,
        min_val=0.0,
        strict_min=True,
    )
    ambient_temp_c = _expand_scalar_or_series(
        cfg.get("ambient_temp_c"),
        "ambient_temp_c",
        horizon,
        default=_DEFAULT_AMBIENT_TEMP_C,
    )
    pv_kw = _expand_scalar_or_series(
        cfg.get("pv_generation_kw"),
        "pv_generation_kw",
        horizon,
        default=0.0,
        min_val=0.0,
    )
    terminal_base_kw = _expand_scalar_or_series(
        cfg.get("terminal_base_load_kw"),
        "terminal_base_load_kw",
        horizon,
        default=0.0,
        min_val=0.0,
    )
    grid_co2 = _expand_scalar_or_series(
        cfg.get("grid_co2_kg_per_kwh"),
        "grid_co2_kg_per_kwh",
        horizon,
        default=_DEFAULT_GRID_CO2_KG_PER_KWH,
        min_val=0.0,
    )
    feeder_imp = _expand_optional_limit_series(
        cfg.get("feeder_import_limit_kw"), "feeder_import_limit_kw", horizon
    )
    feeder_exp = _expand_optional_limit_series(
        cfg.get("feeder_export_limit_kw"), "feeder_export_limit_kw", horizon
    )
    peak_charge = _require_float(
        cfg.get("peak_demand_charge_eur_per_kw", 0.0),
        "peak_demand_charge_eur_per_kw",
        min_val=0.0,
    )
    existing_peak = _require_float(
        cfg.get("existing_peak_kw", 0.0),
        "existing_peak_kw",
        min_val=0.0,
    )
    allow_unserved = _require_bool(
        cfg.get("allow_unserved_energy", False), "allow_unserved_energy"
    )
    jet_a1_ef = _require_float(
        cfg.get("jet_a1_co2_kg_per_kg", _JET_A1_CO2_KG_PER_KG_FUEL),
        "jet_a1_co2_kg_per_kg",
        min_val=0.0,
    )
    diesel_ef = _require_float(
        cfg.get("diesel_co2_kg_per_liter", _DIESEL_CO2_KG_PER_LITER),
        "diesel_co2_kg_per_liter",
        min_val=0.0,
    )

    # Parse BESS config (inheriting top-level peak charge / existing peak if not set in bess)
    bess_raw = cfg.get("bess")
    bess_dict: dict[str, Any] = {}
    if bess_raw is not None:
        bess_map = _require_mapping(bess_raw, "bess")
        for k, v in bess_map.items():
            bess_dict[k] = v
    bess_dict.setdefault("peak_demand_charge_eur_per_kw", peak_charge)
    bess_dict.setdefault("existing_peak_kw", existing_peak)
    bess_cfg = _parse_bess_config(bess_dict)

    # 1) Turnaround apron loads (GPU + PCA + extracted electric aircraft charging)
    turnaround_specs = _parse_turnarounds(
        cfg.get("turnarounds"),
        horizon,
        dt_hours,
        allow_unserved_energy=allow_unserved,
    )
    apron = _compute_apron_loads_from_specs(
        turnaround_specs, horizon, dt_hours, ambient_temp_c, jet_a1_ef
    )

    # Combine turnaround-extracted electric aircraft charging with any explicit extra sessions
    extra_ac_raw = cfg.get("aircraft_charging_sessions")
    combined_ac_raw: list[Any] = list(apron["aircraft_charging_sessions"])
    if extra_ac_raw is not None:
        if isinstance(extra_ac_raw, (str, bytes)) or not isinstance(
            extra_ac_raw, Sequence
        ):
            raise ValueError("aircraft_charging_sessions must be a sequence of dicts")
        combined_ac_raw.extend(extra_ac_raw)

    base_fixed_net_load = [
        math.fsum((term, apr, -pv))
        for term, apr, pv in zip(
            terminal_base_kw, apron["apron_fixed_kw"], pv_kw, strict=True
        )
    ]

    # 2) Schedule eGSE & regional electric aircraft charging
    unidir_sessions, v2g_sessions = _parse_egse_and_aircraft_sessions(
        cfg.get("egse_sessions"),
        combined_ac_raw,
        horizon,
        dt_hours,
        allow_unserved_energy=allow_unserved,
    )

    gammas = _compute_retention_factors(bess_cfg.self_discharge_per_hour, dt_hours)

    # Allow reachable BESS discharge (import) & charge (export) headroom during pre-BESS charging
    imp_assist, exp_assist = _estimate_bess_feeder_assist(
        base_fixed_net_load,
        dt_hours,
        gammas,
        bess_cfg,
        feeder_imp,
        feeder_exp,
        has_unidir=len(unidir_sessions) > 0,
        has_v2g=len(v2g_sessions) > 0,
    )

    def _scaled_charging_limits(
        imp_scale: float, exp_scale: float
    ) -> tuple[list[float] | None, list[float] | None]:
        c_imp = (
            [
                lim + imp_scale * assist
                for lim, assist in zip(feeder_imp, imp_assist, strict=True)
            ]
            if feeder_imp is not None
            else None
        )
        c_exp = (
            [
                lim + exp_scale * assist
                for lim, assist in zip(feeder_exp, exp_assist, strict=True)
            ]
            if feeder_exp is not None
            else None
        )
        return c_imp, c_exp

    charging_feeder_imp, charging_feeder_exp = _scaled_charging_limits(1.0, 1.0)

    try:
        sched: dict[str, Any] | None = _schedule_sessions_core(
            base_fixed_net_load,
            import_prices,
            export_prices,
            dt_hours,
            unidir_sessions,
            v2g_sessions,
            charging_feeder_imp,
            charging_feeder_exp,
            bess_cfg.peak_demand_charge_eur_per_kw,
            allow_unserved_energy=allow_unserved,
        )
        heuristic_error: ValueError | None = None
    except ValueError as exc:
        # The retries and the exact joint LP below may still find a schedule.
        sched = None
        heuristic_error = exc

    flexible_net_load: list[float] = []
    v2g_deg_cost = 0.0
    flex_bess_sol, flex_peak_iters = _infeasible_solution(), 0
    if sched is not None:
        flexible_net_load = sched["flexible_total_net_load_kw"]
        v2g_deg_cost = sched["v2g_degradation_cost_eur"]
        # 3) Solve exact BESS dispatch on flexible load AND evaluate baseline strictly
        flex_bess_sol, flex_peak_iters = _solve_bess_with_peak_charge(
            flexible_net_load,
            import_prices,
            export_prices,
            dt_hours,
            gammas,
            bess_cfg,
            feeder_imp,
            feeder_exp,
        )

    # If multi-step BESS energy coupling makes the pre-BESS assisted schedule infeasible
    # under strict feeder caps, re-run charging with tightened / zero BESS assist, and
    # finally with import headroom reserved for the BESS's mandatory charging.
    if (
        not flex_bess_sol.feasible
        and bess_cfg.capacity_kwh > 0.0
        and (feeder_imp is not None or feeder_exp is not None)
    ):
        has_imp_assist = feeder_imp is not None and any(a > 1e-12 for a in imp_assist)
        has_exp_assist = feeder_exp is not None and any(a > 1e-12 for a in exp_assist)

        def _retry_limits() -> Iterator[tuple[list[float] | None, list[float] | None]]:
            if has_imp_assist or has_exp_assist:
                tried_scales: set[tuple[float, float]] = {(1.0, 1.0)}
                for raw_i, raw_e in (
                    (0.5, 0.5),
                    (0.0, 1.0),
                    (1.0, 0.0),
                    (0.25, 0.25),
                    (0.0, 0.5),
                    (0.5, 0.0),
                    (0.0, 0.0),
                ):
                    eff_pair = (
                        raw_i if has_imp_assist else 1.0,
                        raw_e if has_exp_assist else 1.0,
                    )
                    if eff_pair in tried_scales:
                        continue
                    tried_scales.add(eff_pair)
                    yield _scaled_charging_limits(eff_pair[0], eff_pair[1])
            if feeder_imp is not None:
                for reserve_kw in _joint_bess_reserve_candidates_kw(
                    unidir_sessions,
                    v2g_sessions,
                    base_fixed_net_load,
                    dt_hours,
                    gammas,
                    bess_cfg,
                    feeder_imp,
                ):
                    if any(abs(r) > 1e-12 for r in reserve_kw):
                        yield (
                            [
                                lim - r
                                for lim, r in zip(feeder_imp, reserve_kw, strict=True)
                            ],
                            list(feeder_exp) if feeder_exp is not None else None,
                        )

        # Retries only run once the first schedule failed; keep the cheapest that works.
        best_total = math.inf
        for cand_imp, cand_exp in _retry_limits():
            try:
                cand_sched = _schedule_sessions_core(
                    base_fixed_net_load,
                    import_prices,
                    export_prices,
                    dt_hours,
                    unidir_sessions,
                    v2g_sessions,
                    cand_imp,
                    cand_exp,
                    bess_cfg.peak_demand_charge_eur_per_kw,
                    allow_unserved_energy=allow_unserved,
                )
            except ValueError:
                continue
            cand_flex_load: list[float] = cand_sched["flexible_total_net_load_kw"]
            cand_bess_sol, cand_peak_iters = _solve_bess_with_peak_charge(
                cand_flex_load,
                import_prices,
                export_prices,
                dt_hours,
                gammas,
                bess_cfg,
                feeder_imp,
                feeder_exp,
            )
            cand_total = math.fsum(
                (cand_bess_sol.objective_eur, cand_sched["v2g_degradation_cost_eur"])
            )
            if cand_bess_sol.feasible and cand_total < best_total - 1e-9:
                best_total = cand_total
                sched = cand_sched
                flexible_net_load = cand_flex_load
                v2g_deg_cost = cand_sched["v2g_degradation_cost_eur"]
                flex_bess_sol = cand_bess_sol
                flex_peak_iters = cand_peak_iters

    # Every heuristic candidate failed: schedule sessions, V2G and BESS in one exact
    # LP under the real feeder caps (export relief, V2G discharge; issue #443).
    if not flex_bess_sol.feasible:
        lp_flex = _joint_lp_flex_profiles(
            base_fixed_net_load,
            import_prices,
            export_prices,
            dt_hours,
            unidir_sessions,
            v2g_sessions,
            feeder_imp,
            feeder_exp,
            bess_cfg.peak_demand_charge_eur_per_kw,
            (bess_cfg, gammas),
        )
        if lp_flex is not None:
            lp_sched = _schedule_sessions_core(
                base_fixed_net_load,
                import_prices,
                export_prices,
                dt_hours,
                unidir_sessions,
                v2g_sessions,
                feeder_imp,
                feeder_exp,
                bess_cfg.peak_demand_charge_eur_per_kw,
                allow_unserved_energy=allow_unserved,
                flex=lp_flex,
            )
            lp_bess_sol, lp_peak_iters = _solve_bess_with_peak_charge(
                lp_sched["flexible_total_net_load_kw"],
                import_prices,
                export_prices,
                dt_hours,
                gammas,
                bess_cfg,
                feeder_imp,
                feeder_exp,
            )
            if lp_bess_sol.feasible:
                sched = lp_sched
                flexible_net_load = lp_sched["flexible_total_net_load_kw"]
                v2g_deg_cost = lp_sched["v2g_degradation_cost_eur"]
                flex_bess_sol = lp_bess_sol
                flex_peak_iters = lp_peak_iters

    if sched is None:
        raise ValueError(str(heuristic_error)) from heuristic_error
    baseline_net_load: list[float] = sched["baseline_total_net_load_kw"]

    base_bess_sol, base_peak_iters = _solve_bess_with_peak_charge(
        baseline_net_load,
        import_prices,
        export_prices,
        dt_hours,
        gammas,
        bess_cfg,
        feeder_imp,
        feeder_exp,
    )

    if not flex_bess_sol.feasible and not base_bess_sol.feasible:
        raise ValueError(
            "Airport microgrid dispatch is infeasible under the given feeder limits, "
            "BESS ratings, and terminal SoC constraints"
        )

    # Strict dominance safeguard: if base_net_load + optimal BESS beats flex_net_load + optimal BESS
    # (or flex was infeasible while base was feasible), adopt base charging + optimal BESS.
    flex_total_with_v2g = (
        math.fsum((flex_bess_sol.objective_eur, v2g_deg_cost))
        if flex_bess_sol.feasible
        else math.inf
    )
    if base_bess_sol.feasible and (
        not flex_bess_sol.feasible
        or base_bess_sol.objective_eur < flex_total_with_v2g - 1e-9
    ):
        chosen_sol = base_bess_sol
        chosen_peak_iters = base_peak_iters
        chosen_net_load = list(baseline_net_load)
        chosen_ac_kw = list(sched["baseline_aircraft_charge_kw"])
        chosen_egse_kw = list(sched["baseline_egse_kw"])
        chosen_v2g_deg = 0.0
        chosen_sessions = sched["baseline_sessions"]
        chosen_unserved_turnaround = sched["baseline_unserved_turnaround_energy_kwh"]
        chosen_unserved_aircraft = sched["baseline_unserved_aircraft_energy_kwh"]
        chosen_unserved_egse = sched["baseline_unserved_egse_energy_kwh"]
        chosen_ac_util = sched["baseline_aircraft_charger_utilization_pct"]
        chosen_egse_util = sched["baseline_egse_charger_utilization_pct"]
        chosen_overall_util = sched["baseline_overall_charger_utilization_pct"]
        chosen_avoided_diesel_liters = sched["baseline_avoided_diesel_gse_liters"]
    else:
        chosen_sol = flex_bess_sol
        chosen_peak_iters = flex_peak_iters
        chosen_net_load = list(flexible_net_load)
        chosen_ac_kw = list(sched["flexible_aircraft_charge_kw"])
        chosen_egse_kw = list(sched["flexible_egse_kw"])
        chosen_v2g_deg = v2g_deg_cost
        chosen_sessions = sched["sessions"]
        chosen_unserved_turnaround = sched["unserved_turnaround_energy_kwh"]
        chosen_unserved_aircraft = sched["unserved_aircraft_energy_kwh"]
        chosen_unserved_egse = sched["unserved_egse_energy_kwh"]
        chosen_ac_util = sched["aircraft_charger_utilization_pct"]
        chosen_egse_util = sched["egse_charger_utilization_pct"]
        chosen_overall_util = sched["overall_charger_utilization_pct"]
        chosen_avoided_diesel_liters = sched["avoided_diesel_gse_liters"]

    # 4) Baseline evaluation with strict feasibility semantics
    idle_fully_ok, idle_feeder_ok, idle_soc_ok, max_feeder_viol, idle_summary = (
        _evaluate_idle_bess_baseline(
            baseline_net_load,
            import_prices,
            export_prices,
            dt_hours,
            gammas,
            bess_cfg,
            feeder_imp,
            feeder_exp,
        )
    )

    if idle_fully_ok:
        baseline_summary = idle_summary
        baseline_feeder_feasible = True
        baseline_soc_feasible = True
        baseline_max_violation = 0.0
    elif base_bess_sol.feasible:
        # Tight feeder cap or self-discharge terminal SoC makes idle BESS infeasible:
        # baseline uses feasibility-preserving BESS on the uncoordinated ASAP load,
        # ensuring apples-to-apples feasible comparison (flexible_cost <= baseline_cost).
        baseline_summary = {
            "grid_import_kw": base_bess_sol.grid_import_kw,
            "grid_export_kw": base_bess_sol.grid_export_kw,
            "peak_import_kw": base_bess_sol.peak_import_kw,
            "energy_cost_eur": base_bess_sol.energy_cost_eur,
            "degradation_cost_eur": base_bess_sol.degradation_cost_eur,
            "peak_demand_cost_eur": base_bess_sol.peak_demand_cost_eur,
            "total_cost_eur": base_bess_sol.objective_eur,
            "bess_mode": "feasibility_constrained",
        }
        baseline_feeder_feasible = True
        baseline_soc_feasible = True
        baseline_max_violation = 0.0
    elif not idle_soc_ok:
        # Uncoordinated ASAP leaves insufficient feeder headroom for BESS to satisfy
        # mandatory SoC/terminal-SoC constraints: relax feeder limits minimally so the
        # baseline still pays for mandatory BESS recharge while reporting exact feeder violation.
        rel_sol, rel_viol = _solve_baseline_bess_with_min_feeder_slack(
            baseline_net_load,
            import_prices,
            export_prices,
            dt_hours,
            gammas,
            bess_cfg,
            feeder_imp,
            feeder_exp,
        )
        if rel_sol.feasible:
            baseline_summary = {
                "grid_import_kw": rel_sol.grid_import_kw,
                "grid_export_kw": rel_sol.grid_export_kw,
                "peak_import_kw": rel_sol.peak_import_kw,
                "energy_cost_eur": rel_sol.energy_cost_eur,
                "degradation_cost_eur": rel_sol.degradation_cost_eur,
                "peak_demand_cost_eur": rel_sol.peak_demand_cost_eur,
                "total_cost_eur": rel_sol.objective_eur,
                "bess_mode": "feeder_relaxed_soc_feasible",
            }
            baseline_feeder_feasible = rel_viol <= _FEAS_TOL
            baseline_soc_feasible = True
            baseline_max_violation = 0.0 if baseline_feeder_feasible else rel_viol
        else:
            baseline_summary = idle_summary
            baseline_feeder_feasible = idle_feeder_ok
            baseline_soc_feasible = False
            baseline_max_violation = max_feeder_viol
    else:
        # Uncoordinated ASAP load blows feeder cap even with BESS while idle BESS
        # already satisfies SoC/terminal-SoC bounds.
        baseline_summary = idle_summary
        baseline_feeder_feasible = idle_feeder_ok
        baseline_soc_feasible = True
        baseline_max_violation = max_feeder_viol

    # 5) Aggregate KPIs, emissions, energy balance, and resilience metrics
    base_grid_imp_kw: list[float] = baseline_summary["grid_import_kw"]
    base_grid_exp_kw: list[float] = baseline_summary["grid_export_kw"]
    flex_grid_imp_kw: list[float] = chosen_sol.grid_import_kw
    flex_grid_exp_kw: list[float] = chosen_sol.grid_export_kw

    base_imp_kwh = math.fsum(
        g * dt for g, dt in zip(base_grid_imp_kw, dt_hours, strict=True)
    )
    base_exp_kwh = math.fsum(
        g * dt for g, dt in zip(base_grid_exp_kw, dt_hours, strict=True)
    )
    flex_imp_kwh = math.fsum(
        g * dt for g, dt in zip(flex_grid_imp_kw, dt_hours, strict=True)
    )
    flex_exp_kwh = math.fsum(
        g * dt for g, dt in zip(flex_grid_exp_kw, dt_hours, strict=True)
    )

    base_grid_co2_kg = math.fsum(
        g * dt * ef
        for g, dt, ef in zip(base_grid_imp_kw, dt_hours, grid_co2, strict=True)
    )
    flex_grid_co2_kg = math.fsum(
        g * dt * ef
        for g, dt, ef in zip(flex_grid_imp_kw, dt_hours, grid_co2, strict=True)
    )
    grid_co2_reduction_kg = base_grid_co2_kg - flex_grid_co2_kg

    avoided_apu_fuel_kg: float = apron["avoided_apu_jet_fuel_kg"]
    avoided_apu_co2_kg: float = apron["avoided_apu_co2_kg"]
    avoided_diesel_liters: float = chosen_avoided_diesel_liters
    avoided_diesel_co2_kg = avoided_diesel_liters * diesel_ef
    avoided_fossil_co2_kg = math.fsum((avoided_apu_co2_kg, avoided_diesel_co2_kg))
    net_avoided_co2_kg = avoided_fossil_co2_kg - flex_grid_co2_kg

    flex_total_cost = math.fsum((chosen_sol.objective_eur, chosen_v2g_deg))
    base_total_cost: float = baseline_summary["total_cost_eur"]
    opex_savings_eur = base_total_cost - flex_total_cost
    opex_savings_pct = (
        100.0 * opex_savings_eur / abs(base_total_cost)
        if abs(base_total_cost) > 1e-12
        else 0.0
    )

    base_peak_kw: float = baseline_summary["peak_import_kw"]
    flex_peak_kw: float = chosen_sol.peak_import_kw
    peak_reduction_kw = base_peak_kw - flex_peak_kw
    peak_reduction_pct = (
        100.0 * peak_reduction_kw / base_peak_kw if base_peak_kw > 1e-12 else 0.0
    )

    total_pv_kwh = math.fsum(p * dt for p, dt in zip(pv_kw, dt_hours, strict=True))
    pv_self_consumed_kwh = max(0.0, total_pv_kwh - flex_exp_kwh)
    pv_self_consumption_pct = (
        min(100.0, 100.0 * pv_self_consumed_kwh / total_pv_kwh)
        if total_pv_kwh > 1e-12
        else 0.0
    )

    total_gross_demand_kwh = math.fsum(
        math.fsum((term, apr, ac, max(0.0, eg))) * dt
        for term, apr, ac, eg, dt in zip(
            terminal_base_kw,
            apron["apron_fixed_kw"],
            chosen_ac_kw,
            chosen_egse_kw,
            dt_hours,
            strict=True,
        )
    )
    self_sufficiency_pct = (
        max(0.0, min(100.0, 100.0 * (1.0 - flex_imp_kwh / total_gross_demand_kwh)))
        if total_gross_demand_kwh > 1e-12
        else 0.0
    )

    bess_charge_kwh = math.fsum(
        c * dt for c, dt in zip(chosen_sol.bess_charge_kw, dt_hours, strict=True)
    )
    bess_discharge_kwh = math.fsum(
        d * dt for d, dt in zip(chosen_sol.bess_discharge_kw, dt_hours, strict=True)
    )
    bess_throughput_kwh = math.fsum((bess_charge_kwh, bess_discharge_kwh))
    bess_efc = (
        0.5 * bess_throughput_kwh / bess_cfg.capacity_kwh
        if bess_cfg.capacity_kwh > 0.0
        else 0.0
    )

    feeder_headroom_kw: float | None = None
    if feeder_imp is not None:
        feeder_headroom_kw = min(
            lim - g for lim, g in zip(feeder_imp, flex_grid_imp_kw, strict=True)
        )

    bess_net_kw = [
        c - d
        for c, d in zip(
            chosen_sol.bess_charge_kw, chosen_sol.bess_discharge_kw, strict=True
        )
    ]

    return {
        "baseline": {
            "energy_cost_eur": baseline_summary["energy_cost_eur"],
            "degradation_cost_eur": baseline_summary["degradation_cost_eur"],
            "peak_demand_cost_eur": baseline_summary["peak_demand_cost_eur"],
            "total_cost_eur": base_total_cost,
            "peak_import_kw": base_peak_kw,
            "grid_import_kwh": base_imp_kwh,
            "grid_export_kwh": base_exp_kwh,
            "grid_co2_kg": base_grid_co2_kg,
            "bess_mode": baseline_summary["bess_mode"],
            "feeder_feasible": baseline_feeder_feasible,
            "soc_feasible": baseline_soc_feasible,
            "feasible": baseline_feeder_feasible and baseline_soc_feasible,
            "max_feeder_violation_kw": baseline_max_violation,
        },
        "flexible": {
            "energy_cost_eur": chosen_sol.energy_cost_eur,
            "degradation_cost_eur": math.fsum(
                (chosen_sol.degradation_cost_eur, chosen_v2g_deg)
            ),
            "peak_demand_cost_eur": chosen_sol.peak_demand_cost_eur,
            "total_cost_eur": flex_total_cost,
            "peak_import_kw": flex_peak_kw,
            "grid_import_kwh": flex_imp_kwh,
            "grid_export_kwh": flex_exp_kwh,
            "grid_co2_kg": flex_grid_co2_kg,
            "bess_dispatch": {
                "bess_charge_kw": chosen_sol.bess_charge_kw,
                "bess_discharge_kw": chosen_sol.bess_discharge_kw,
                "bess_net_kw": bess_net_kw,
                "soc_trajectory": chosen_sol.soc_trajectory,
                "energy_kwh_trajectory": chosen_sol.energy_kwh_trajectory,
                "throughput_kwh": bess_throughput_kwh,
                "equivalent_full_cycles": bess_efc,
                "effective_soc_min": bess_cfg.effective_soc_min,
                "renormalization_count": chosen_sol.renormalization_count,
                "peak_search_iterations": chosen_peak_iters,
            },
            "charging_sessions": chosen_sessions,
        },
        "kpis": {
            "total_opex_savings_eur": opex_savings_eur,
            "total_opex_savings_pct": opex_savings_pct,
            "peak_feeder_reduction_kw": peak_reduction_kw,
            "peak_feeder_reduction_pct": peak_reduction_pct,
            "deferred_substation_upgrade_kw": max(0.0, peak_reduction_kw),
            "avoided_apu_jet_fuel_kg": avoided_apu_fuel_kg,
            "avoided_apu_co2_kg": avoided_apu_co2_kg,
            "avoided_diesel_gse_liters": avoided_diesel_liters,
            "avoided_diesel_gse_co2_kg": avoided_diesel_co2_kg,
            "avoided_fossil_co2_kg": avoided_fossil_co2_kg,
            "baseline_grid_co2_kg": base_grid_co2_kg,
            "flexible_grid_co2_kg": flex_grid_co2_kg,
            "grid_co2_reduction_kg": grid_co2_reduction_kg,
            "net_avoided_co2_kg": net_avoided_co2_kg,
            "unserved_turnaround_energy_kwh": chosen_unserved_turnaround,
            "unserved_aircraft_energy_kwh": chosen_unserved_aircraft,
            "unserved_egse_energy_kwh": chosen_unserved_egse,
            "aircraft_charger_utilization_pct": chosen_ac_util,
            "egse_charger_utilization_pct": chosen_egse_util,
            "overall_charger_utilization_pct": chosen_overall_util,
            "pv_self_consumption_pct": pv_self_consumption_pct,
            "microgrid_self_sufficiency_pct": self_sufficiency_pct,
            "bess_equivalent_full_cycles": bess_efc,
            "feeder_headroom_kw": feeder_headroom_kw,
            "emergency_reserve_kwh": bess_cfg.effective_soc_min * bess_cfg.capacity_kwh,
        },
        "apron_loads": {
            "gpu_kw": apron["gpu_kw"],
            "pca_kw": apron["pca_kw"],
            "apron_fixed_kw": apron["apron_fixed_kw"],
            "active_aircraft_count": apron["active_aircraft_count"],
            "pv_kw": pv_kw,
            "terminal_base_kw": terminal_base_kw,
        },
        "profiles": {
            "baseline_net_load_kw": baseline_net_load,
            "flexible_net_load_kw": chosen_net_load,
            "baseline_grid_import_kw": base_grid_imp_kw,
            "flexible_grid_import_kw": flex_grid_imp_kw,
            "baseline_grid_export_kw": base_grid_exp_kw,
            "flexible_grid_export_kw": flex_grid_exp_kw,
            "baseline_aircraft_charge_kw": sched["baseline_aircraft_charge_kw"],
            "flexible_aircraft_charge_kw": chosen_ac_kw,
            "baseline_egse_kw": sched["baseline_egse_kw"],
            "flexible_egse_kw": chosen_egse_kw,
        },
    }
