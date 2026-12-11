"""Water/WWTP variable-speed pumping, elevated reservoir & biogas CHP flexibility.

Pure calculation module (stdlib-only, zero DB/IO imports, dict in / dict out).
Models:
1. Variable-speed pumping hydraulics via Darcy-Weisbach head
   ``H(Q) = h_static_m + k_friction_h2_per_m5 * Q^2`` and affinity efficiency
   peaking at the Best Efficiency Point (BEP), plus VFD/motor efficiency.
2. Elevated storage reservoir / tank conservation with mandatory fire-fighting
   reserve ``v_min_effective_m3 = max(v_min_m3, v_fire_reserve_m3)`` that is
   never breached during price arbitrage or peak shaving.
3. Optional WWTP anaerobic digester biogas gasometer & CHP co-dispatch with
   exact biogas mass conservation and safety flaring.
4. Exact multi-carrier electrical balance, baseline-delta KPIs, and provable
   cost dominance (``flexible_total_cost_eur <= baseline_total_cost_eur``)
   across all well-posed scenarios using ``math.fsum`` and Neumaier compensated
   summation.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physical constants & fallback defaults
# ---------------------------------------------------------------------------
_GRAVITY_M_PER_S2: float = 9.80665
_DEFAULT_WATER_DENSITY_KG_PER_M3: float = 1000.0
_DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH: float = 0.389  # NL grid kgCO2/kWh
_DEFAULT_ETA_PUMP_BEP: float = 0.82
_DEFAULT_ETA_PUMP_MIN: float = 0.45
_DEFAULT_EFF_DROP_COEFF: float = 0.35
_DEFAULT_ETA_VFD: float = 0.94
_DEFAULT_BIOGAS_LHV_KWH_PER_NM3: float = 6.0
_DEFAULT_CHP_ETA_ELEC: float = 0.38
_DEFAULT_CHP_ETA_TH: float = 0.45
_FLARE_TIE_BREAK_COST: float = 1e-9
_NONLINEAR_TRANCHE_COUNT: int = 8


# ---------------------------------------------------------------------------
# Internal typed specifications
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _PumpSpec:
    h_static_m: float
    k_friction_h2_per_m5: float
    q_max_m3_per_h: float
    q_min_m3_per_h: float
    q_bep_m3_per_h: float
    eta_pump_bep: float
    eta_pump_min: float
    eff_drop_coeff: float
    eta_vfd: float
    water_density_kg_per_m3: float


@dataclass(frozen=True, slots=True)
class _ReservoirSpec:
    capacity_m3: float
    v_min_m3: float
    v_fire_reserve_m3: float
    v_min_effective_m3: float
    v_max_m3: float
    v_init_m3: float


@dataclass(frozen=True, slots=True)
class _BiogasSpec:
    inflow_nm3_per_h: tuple[float, ...]
    gasometer_capacity_nm3: float
    g_min_nm3: float
    g_max_nm3: float
    g_init_nm3: float
    biogas_lhv_kwh_per_nm3: float
    chp_eta_elec: float
    chp_eta_th: float
    chp_p_elec_max_kw: float
    chp_p_elec_min_kw: float
    chp_var_om_eur_per_kwh: float
    biogas_emission_factor_kg_per_kwh_elec: float
    elec_kwh_per_nm3: float
    th_kwh_per_nm3: float
    b_chp_max_nm3_per_h: float
    b_chp_min_nm3_per_h: float


@dataclass(frozen=True, slots=True)
class _SimulationInput:
    step_hours: float
    horizon_steps: int
    water_demand_m3_per_h: tuple[float, ...]
    import_price_eur_per_kwh: tuple[float, ...]
    export_price_eur_per_kwh: tuple[float, ...]
    pv_generation_kw: tuple[float, ...]
    aux_load_kw: tuple[float, ...]
    grid_emission_factor_kg_per_kwh: tuple[float, ...]
    demand_charge_eur_per_kw: float
    billing_period_steps: int | None
    allow_grid_export: bool
    grid_import_limit_kw: float | None
    grid_export_limit_kw: float | None
    pump: _PumpSpec
    reservoir: _ReservoirSpec
    biogas: _BiogasSpec | None


@dataclass(slots=True)
class _ScheduleEvaluation:
    pump_flow_m3_per_h: list[float]
    water_served_m3_per_h: list[float]
    unmet_water_m3_per_h: list[float]
    reservoir_volume_m3: list[float]
    pump_head_m: list[float]
    pump_efficiency: list[float]
    pump_elec_kw: list[float]
    pv_curtailed_kw: list[float]
    chp_elec_kw: list[float]
    chp_th_kw: list[float]
    biogas_chp_nm3_per_h: list[float]
    biogas_flared_nm3_per_h: list[float]
    gasometer_volume_nm3: list[float]
    grid_import_kw: list[float]
    grid_export_kw: list[float]
    energy_cost_eur: float
    demand_charge_eur: float
    total_cost_eur: float
    total_water_demand_m3: float
    total_water_served_m3: float
    total_water_pumped_m3: float
    unmet_water_m3: float
    reservoir_min_observed_m3: float
    reservoir_max_observed_m3: float
    pump_elec_kwh: float
    aux_elec_kwh: float
    total_elec_load_kwh: float
    specific_energy_kwh_per_m3: float
    pv_total_kwh: float
    pv_curtailed_kwh: float
    pv_self_consumed_kwh: float
    chp_elec_kwh: float
    chp_th_kwh: float
    biogas_inflow_nm3: float
    biogas_chp_nm3: float
    biogas_flared_nm3: float
    biogas_self_sufficiency_ratio: float
    grid_import_kwh: float
    grid_export_kwh: float
    peak_grid_import_kw: float
    co2_emissions_kg: float
    max_elec_balance_error_kw: float
    reservoir_conservation_error_m3: float
    biogas_conservation_error_nm3: float


# ---------------------------------------------------------------------------
# Tolerances & strict input validation helpers
# ---------------------------------------------------------------------------
def _scaled_tol(scale: float, rel: float = 1e-9, abs_tol: float = 1e-12) -> float:
    """Return magnitude-scaled numerical tolerance ``max(abs_tol, rel * |scale|)``."""
    return max(abs_tol, rel * abs(scale))


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    """Validate that *value* is a finite non-boolean real number within bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and result <= 0.0:
        raise ValueError(f"{name} must be strictly positive, got {result}")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {result}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {result}")
    return result


def _require_bool(value: Any, name: str) -> bool:
    """Validate that *value* is strictly a bool."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_series(
    value: Any,
    name: str,
    expected_len: int | None = None,
    *,
    non_negative: bool = False,
) -> tuple[float, ...]:
    """Validate a non-empty numeric sequence of finite floats."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    length = len(value)
    if length == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and length != expected_len:
        raise ValueError(
            f"{name} length ({length}) must match horizon ({expected_len})"
        )
    min_val = 0.0 if non_negative else None
    return tuple(
        _require_finite_float(item, f"{name}[{idx}]", min_value=min_val)
        for idx, item in enumerate(value)
    )


def _parse_pump_spec(raw: Any) -> _PumpSpec:
    if not isinstance(raw, Mapping):
        raise ValueError("pump must be a mapping")
    h_static_m = _require_finite_float(
        raw.get("h_static_m"), "pump.h_static_m", min_value=0.0
    )
    k_friction = _require_finite_float(
        raw.get("k_friction_h2_per_m5", 0.0),
        "pump.k_friction_h2_per_m5",
        min_value=0.0,
    )
    q_max = _require_finite_float(
        raw.get("q_max_m3_per_h"),
        "pump.q_max_m3_per_h",
        strictly_positive=True,
    )
    q_min = _require_finite_float(
        raw.get("q_min_m3_per_h", 0.0),
        "pump.q_min_m3_per_h",
        min_value=0.0,
        max_value=q_max,
    )
    q_bep_raw = raw.get("q_bep_m3_per_h", 0.75 * q_max)
    q_bep = _require_finite_float(
        q_bep_raw,
        "pump.q_bep_m3_per_h",
        strictly_positive=True,
    )
    eta_bep = _require_finite_float(
        raw.get("eta_pump_bep", _DEFAULT_ETA_PUMP_BEP),
        "pump.eta_pump_bep",
        strictly_positive=True,
        max_value=1.0,
    )
    eta_min_default = min(_DEFAULT_ETA_PUMP_MIN, eta_bep)
    eta_min = _require_finite_float(
        raw.get("eta_pump_min", eta_min_default),
        "pump.eta_pump_min",
        strictly_positive=True,
        max_value=eta_bep,
    )
    eff_drop_coeff = _require_finite_float(
        raw.get("eff_drop_coeff", _DEFAULT_EFF_DROP_COEFF),
        "pump.eff_drop_coeff",
        min_value=0.0,
    )
    eta_vfd = _require_finite_float(
        raw.get("eta_vfd", _DEFAULT_ETA_VFD),
        "pump.eta_vfd",
        strictly_positive=True,
        max_value=1.0,
    )
    density = _require_finite_float(
        raw.get("water_density_kg_per_m3", _DEFAULT_WATER_DENSITY_KG_PER_M3),
        "pump.water_density_kg_per_m3",
        strictly_positive=True,
    )
    return _PumpSpec(
        h_static_m=h_static_m,
        k_friction_h2_per_m5=k_friction,
        q_max_m3_per_h=q_max,
        q_min_m3_per_h=q_min,
        q_bep_m3_per_h=q_bep,
        eta_pump_bep=eta_bep,
        eta_pump_min=eta_min,
        eff_drop_coeff=eff_drop_coeff,
        eta_vfd=eta_vfd,
        water_density_kg_per_m3=density,
    )


def _parse_reservoir_spec(raw: Any) -> _ReservoirSpec:
    if not isinstance(raw, Mapping):
        raise ValueError("reservoir must be a mapping")
    capacity = _require_finite_float(
        raw.get("capacity_m3"),
        "reservoir.capacity_m3",
        strictly_positive=True,
    )
    v_min = _require_finite_float(
        raw.get("v_min_m3", 0.0),
        "reservoir.v_min_m3",
        min_value=0.0,
        max_value=capacity,
    )
    v_fire = _require_finite_float(
        raw.get("v_fire_reserve_m3", 0.0),
        "reservoir.v_fire_reserve_m3",
        min_value=0.0,
        max_value=capacity,
    )
    v_min_eff = max(v_min, v_fire)
    v_max = _require_finite_float(
        raw.get("v_max_m3", capacity),
        "reservoir.v_max_m3",
        min_value=v_min_eff,
        max_value=capacity,
    )
    v_init = _require_finite_float(
        raw.get("v_init_m3", 0.5 * (v_min_eff + v_max)),
        "reservoir.v_init_m3",
        min_value=v_min_eff,
        max_value=v_max,
    )
    return _ReservoirSpec(
        capacity_m3=capacity,
        v_min_m3=v_min,
        v_fire_reserve_m3=v_fire,
        v_min_effective_m3=v_min_eff,
        v_max_m3=v_max,
        v_init_m3=v_init,
    )


def _parse_biogas_spec(raw: Any, horizon_steps: int) -> _BiogasSpec | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("biogas must be a mapping or None")
    inflow = _require_series(
        raw.get("inflow_nm3_per_h"),
        "biogas.inflow_nm3_per_h",
        expected_len=horizon_steps,
        non_negative=True,
    )
    cap = _require_finite_float(
        raw.get("gasometer_capacity_nm3"),
        "biogas.gasometer_capacity_nm3",
        min_value=0.0,
    )
    g_min = _require_finite_float(
        raw.get("g_min_nm3", 0.0),
        "biogas.g_min_nm3",
        min_value=0.0,
        max_value=cap,
    )
    g_max = _require_finite_float(
        raw.get("g_max_nm3", cap),
        "biogas.g_max_nm3",
        min_value=g_min,
        max_value=cap,
    )
    g_init = _require_finite_float(
        raw.get("g_init_nm3", 0.5 * (g_min + g_max)),
        "biogas.g_init_nm3",
        min_value=g_min,
        max_value=g_max,
    )
    lhv = _require_finite_float(
        raw.get("biogas_lhv_kwh_per_nm3", _DEFAULT_BIOGAS_LHV_KWH_PER_NM3),
        "biogas.biogas_lhv_kwh_per_nm3",
        strictly_positive=True,
    )
    eta_elec = _require_finite_float(
        raw.get("chp_eta_elec", _DEFAULT_CHP_ETA_ELEC),
        "biogas.chp_eta_elec",
        strictly_positive=True,
        max_value=1.0,
    )
    eta_th = _require_finite_float(
        raw.get("chp_eta_th", _DEFAULT_CHP_ETA_TH),
        "biogas.chp_eta_th",
        min_value=0.0,
        max_value=1.0,
    )
    if eta_elec + eta_th > 1.0 + 1e-12:
        raise ValueError(
            f"biogas.chp_eta_elec + biogas.chp_eta_th must be <= 1.0, got {eta_elec + eta_th}"
        )
    p_max = _require_finite_float(
        raw.get("chp_p_elec_max_kw"),
        "biogas.chp_p_elec_max_kw",
        min_value=0.0,
    )
    p_min = _require_finite_float(
        raw.get("chp_p_elec_min_kw", 0.0),
        "biogas.chp_p_elec_min_kw",
        min_value=0.0,
        max_value=p_max,
    )
    var_om = _require_finite_float(
        raw.get("chp_var_om_eur_per_kwh", 0.0),
        "biogas.chp_var_om_eur_per_kwh",
        min_value=0.0,
    )
    ef_chp = _require_finite_float(
        raw.get("biogas_emission_factor_kg_per_kwh_elec", 0.0),
        "biogas.biogas_emission_factor_kg_per_kwh_elec",
        min_value=0.0,
    )
    elec_yield = lhv * eta_elec
    th_yield = lhv * eta_th
    return _BiogasSpec(
        inflow_nm3_per_h=inflow,
        gasometer_capacity_nm3=cap,
        g_min_nm3=g_min,
        g_max_nm3=g_max,
        g_init_nm3=g_init,
        biogas_lhv_kwh_per_nm3=lhv,
        chp_eta_elec=eta_elec,
        chp_eta_th=eta_th,
        chp_p_elec_max_kw=p_max,
        chp_p_elec_min_kw=p_min,
        chp_var_om_eur_per_kwh=var_om,
        biogas_emission_factor_kg_per_kwh_elec=ef_chp,
        elec_kwh_per_nm3=elec_yield,
        th_kwh_per_nm3=th_yield,
        b_chp_max_nm3_per_h=p_max / elec_yield,
        b_chp_min_nm3_per_h=p_min / elec_yield,
    )


def _parse_simulation_input(payload: Mapping[str, Any]) -> _SimulationInput:
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")

    step_hours = _require_finite_float(
        payload.get("step_hours", 1.0),
        "step_hours",
        strictly_positive=True,
    )
    water_demand = _require_series(
        payload.get("water_demand_m3_per_h"),
        "water_demand_m3_per_h",
        non_negative=True,
    )
    horizon_steps = len(water_demand)

    import_price = _require_series(
        payload.get("electricity_price_eur_per_kwh"),
        "electricity_price_eur_per_kwh",
        expected_len=horizon_steps,
    )

    raw_export = payload.get("export_price_eur_per_kwh")
    if raw_export is None:
        export_price = (0.0,) * horizon_steps
    else:
        export_price = _require_series(
            raw_export,
            "export_price_eur_per_kwh",
            expected_len=horizon_steps,
        )

    raw_pv = payload.get("pv_generation_kw")
    pv_gen = (
        (0.0,) * horizon_steps
        if raw_pv is None
        else _require_series(
            raw_pv,
            "pv_generation_kw",
            expected_len=horizon_steps,
            non_negative=True,
        )
    )

    raw_aux = payload.get("aux_load_kw")
    aux_load = (
        (0.0,) * horizon_steps
        if raw_aux is None
        else _require_series(
            raw_aux,
            "aux_load_kw",
            expected_len=horizon_steps,
            non_negative=True,
        )
    )

    raw_ef = payload.get(
        "grid_emission_factor_kg_per_kwh",
        _DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH,
    )
    if isinstance(raw_ef, Sequence) and not isinstance(raw_ef, (str, bytes)):
        grid_ef = _require_series(
            raw_ef,
            "grid_emission_factor_kg_per_kwh",
            expected_len=horizon_steps,
            non_negative=True,
        )
    else:
        ef_scalar = _require_finite_float(
            raw_ef,
            "grid_emission_factor_kg_per_kwh",
            min_value=0.0,
        )
        grid_ef = (ef_scalar,) * horizon_steps

    demand_charge = _require_finite_float(
        payload.get("demand_charge_eur_per_kw", 0.0),
        "demand_charge_eur_per_kw",
        min_value=0.0,
    )

    raw_billing = payload.get("billing_period_steps")
    billing_period_steps: int | None
    if raw_billing is None:
        billing_period_steps = None
    else:
        if isinstance(raw_billing, bool) or not isinstance(raw_billing, int):
            raise ValueError("billing_period_steps must be an int >= 1 or None")
        if raw_billing < 1:
            raise ValueError(f"billing_period_steps must be >= 1, got {raw_billing}")
        billing_period_steps = raw_billing

    allow_grid_export = _require_bool(
        payload.get("allow_grid_export", True),
        "allow_grid_export",
    )

    raw_imp_lim = payload.get("grid_import_limit_kw")
    grid_import_limit = (
        None
        if raw_imp_lim is None
        else _require_finite_float(raw_imp_lim, "grid_import_limit_kw", min_value=0.0)
    )

    raw_exp_lim = payload.get("grid_export_limit_kw")
    grid_export_limit = (
        None
        if raw_exp_lim is None
        else _require_finite_float(raw_exp_lim, "grid_export_limit_kw", min_value=0.0)
    )

    pump = _parse_pump_spec(payload.get("pump"))
    reservoir = _parse_reservoir_spec(payload.get("reservoir"))
    biogas = _parse_biogas_spec(payload.get("biogas"), horizon_steps)

    return _SimulationInput(
        step_hours=step_hours,
        horizon_steps=horizon_steps,
        water_demand_m3_per_h=water_demand,
        import_price_eur_per_kwh=import_price,
        export_price_eur_per_kwh=export_price,
        pv_generation_kw=pv_gen,
        aux_load_kw=aux_load,
        grid_emission_factor_kg_per_kwh=grid_ef,
        demand_charge_eur_per_kw=demand_charge,
        billing_period_steps=billing_period_steps,
        allow_grid_export=allow_grid_export,
        grid_import_limit_kw=grid_import_limit,
        grid_export_limit_kw=grid_export_limit,
        pump=pump,
        reservoir=reservoir,
        biogas=biogas,
    )


# ---------------------------------------------------------------------------
# Public hydraulic calculation functions
# ---------------------------------------------------------------------------
def _pump_head_fast(flow_m3_per_h: float, pump: _PumpSpec) -> float:
    return pump.h_static_m + pump.k_friction_h2_per_m5 * flow_m3_per_h * flow_m3_per_h


def _pump_eff_fast(flow_m3_per_h: float, pump: _PumpSpec) -> float:
    rel_dev = (flow_m3_per_h - pump.q_bep_m3_per_h) / pump.q_bep_m3_per_h
    eta = pump.eta_pump_bep * (1.0 - pump.eff_drop_coeff * rel_dev * rel_dev)
    if eta < pump.eta_pump_min:
        return pump.eta_pump_min
    if eta > pump.eta_pump_bep:
        return pump.eta_pump_bep
    return eta


def _pump_power_fast(flow_m3_per_h: float, pump: _PumpSpec) -> float:
    if flow_m3_per_h <= 0.0:
        return 0.0
    head_m = _pump_head_fast(flow_m3_per_h, pump)
    eta_pump = _pump_eff_fast(flow_m3_per_h, pump)
    flow_m3_per_s = flow_m3_per_h / 3600.0
    hydraulic_kw = (
        pump.water_density_kg_per_m3
        * _GRAVITY_M_PER_S2
        * flow_m3_per_s
        * head_m
        / 1000.0
    )
    return hydraulic_kw / (eta_pump * pump.eta_vfd)


def _invert_pump_power_to_flow(target_kw: float, pump: _PumpSpec) -> float:
    """Invert ``P(Q) = target_kw`` on ``[0, q_max]`` via monotone bisection."""
    if target_kw <= 0.0:
        return 0.0
    p_max = _pump_power_fast(pump.q_max_m3_per_h, pump)
    if target_kw >= p_max:
        return pump.q_max_m3_per_h
    lo = 0.0
    hi = pump.q_max_m3_per_h
    for _ in range(36):
        mid = 0.5 * (lo + hi)
        if _pump_power_fast(mid, pump) < target_kw:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def calculate_pump_head_m(
    flow_m3_per_h: float,
    h_static_m: float,
    k_friction_h2_per_m5: float = 0.0,
) -> float:
    """Compute Darcy-Weisbach hydraulic head ``H(Q) = h_static + k * Q^2`` (m).

    Args:
        flow_m3_per_h: Volumetric pump flow rate in m³/h (>= 0).
        h_static_m: Static elevation head in meters (>= 0).
        k_friction_h2_per_m5: Pipe friction coefficient in h²/m⁵ (>= 0).

    Returns:
        Total dynamic hydraulic head in meters.
    """
    q = _require_finite_float(flow_m3_per_h, "flow_m3_per_h", min_value=0.0)
    h_stat = _require_finite_float(h_static_m, "h_static_m", min_value=0.0)
    k_fric = _require_finite_float(
        k_friction_h2_per_m5,
        "k_friction_h2_per_m5",
        min_value=0.0,
    )
    return h_stat + k_fric * q * q


def calculate_pump_efficiency(
    flow_m3_per_h: float,
    q_bep_m3_per_h: float,
    eta_pump_bep: float = _DEFAULT_ETA_PUMP_BEP,
    eta_pump_min: float = _DEFAULT_ETA_PUMP_MIN,
    eff_drop_coeff: float = _DEFAULT_EFF_DROP_COEFF,
) -> float:
    """Compute variable-speed pump efficiency peaking at BEP, clamped to ``[eta_min, eta_bep]``.

    Args:
        flow_m3_per_h: Volumetric flow rate in m³/h (>= 0).
        q_bep_m3_per_h: Best Efficiency Point flow rate in m³/h (> 0).
        eta_pump_bep: Peak pump efficiency at BEP in (0, 1].
        eta_pump_min: Minimum clamped pump efficiency in (0, eta_pump_bep].
        eff_drop_coeff: Quadratic off-BEP efficiency drop coefficient (>= 0).

    Returns:
        Dimensionless pump hydraulic efficiency in ``[eta_pump_min, eta_pump_bep]``.
    """
    q = _require_finite_float(flow_m3_per_h, "flow_m3_per_h", min_value=0.0)
    q_bep = _require_finite_float(
        q_bep_m3_per_h, "q_bep_m3_per_h", strictly_positive=True
    )
    e_bep = _require_finite_float(
        eta_pump_bep,
        "eta_pump_bep",
        strictly_positive=True,
        max_value=1.0,
    )
    e_min = _require_finite_float(
        eta_pump_min,
        "eta_pump_min",
        strictly_positive=True,
        max_value=e_bep,
    )
    drop = _require_finite_float(eff_drop_coeff, "eff_drop_coeff", min_value=0.0)
    rel_dev = (q - q_bep) / q_bep
    eta = e_bep * (1.0 - drop * rel_dev * rel_dev)
    return max(e_min, min(e_bep, eta))


def calculate_pump_power_kw(
    flow_m3_per_h: float,
    pump_config: Mapping[str, Any],
) -> float:
    """Compute variable-speed electrical pumping power ``P(Q)`` (kW).

    Returns strictly ``0.0`` when ``flow_m3_per_h == 0.0``.

    Args:
        flow_m3_per_h: Volumetric flow rate in m³/h in ``[0, q_max_m3_per_h]``.
        pump_config: Pump parameter mapping (see ``simulate_water_pumping_flexibility``).

    Returns:
        Electrical input power in kW.
    """
    pump = _parse_pump_spec(pump_config)
    q = _require_finite_float(
        flow_m3_per_h,
        "flow_m3_per_h",
        min_value=0.0,
        max_value=pump.q_max_m3_per_h,
    )
    return _pump_power_fast(q, pump)


# ---------------------------------------------------------------------------
# Electrical settlement & full exact schedule evaluation
# ---------------------------------------------------------------------------
def _settle_electrical_step(
    load_kw: float,
    pv_kw: float,
    chp_elec_kw: float,
    export_price: float,
    allow_grid_export: bool,
    grid_export_limit_kw: float | None,
) -> tuple[float, float, float]:
    """Return ``(grid_import_kw, grid_export_kw, pv_curtailed_kw)`` with exact balance.

    Enforces:
    ``grid_import_kw - grid_export_kw + pv_kw + chp_elec_kw == load_kw + pv_curtailed_kw``
    """
    net = load_kw - pv_kw - chp_elec_kw
    if net >= 0.0:
        return (net, 0.0, 0.0)

    surplus = -net
    if not allow_grid_export or export_price < 0.0:
        max_export = 0.0
    elif grid_export_limit_kw is not None:
        max_export = grid_export_limit_kw
    else:
        max_export = math.inf

    if surplus > max_export:
        curtail_needed = surplus - max_export
        pv_curtailed = pv_kw if curtail_needed >= pv_kw else curtail_needed
    else:
        pv_curtailed = 0.0

    grid_export = surplus - pv_curtailed
    if grid_export < 0.0:
        grid_export = 0.0
    return (0.0, grid_export, pv_curtailed)


def _step_electrical_cost_eur(
    load_kw: float,
    pv_kw: float,
    chp_elec_kw: float,
    import_price: float,
    export_price: float,
    chp_var_om: float,
    allow_grid_export: bool,
    grid_export_limit_kw: float | None,
    step_hours: float,
) -> float:
    imp, exp, _ = _settle_electrical_step(
        load_kw,
        pv_kw,
        chp_elec_kw,
        export_price,
        allow_grid_export,
        grid_export_limit_kw,
    )
    return (
        imp * import_price - exp * export_price + chp_elec_kw * chp_var_om
    ) * step_hours


def _compute_demand_charge(
    grid_import_kw: Sequence[float],
    demand_charge_eur_per_kw: float,
    billing_period_steps: int | None,
) -> float:
    if demand_charge_eur_per_kw <= 0.0 or not grid_import_kw:
        return 0.0
    if billing_period_steps is None:
        return demand_charge_eur_per_kw * max(grid_import_kw)
    period_peaks: list[float] = []
    n = len(grid_import_kw)
    for start in range(0, n, billing_period_steps):
        end = min(n, start + billing_period_steps)
        period_peaks.append(max(grid_import_kw[start:end]))
    return demand_charge_eur_per_kw * math.fsum(period_peaks)


def _reconstruct_reservoir_trajectory(
    q_pump: list[float],
    q_served: list[float],
    reservoir: _ReservoirSpec,
    q_max: float,
    step_hours: float,
) -> tuple[list[float], list[float], float]:
    """Reconstruct exact Neumaier-compensated reservoir trajectory within bounds.

    Returns ``(adjusted_q_pump, v_traj, conservation_error_m3)``.
    """
    n = len(q_pump)
    v_init = reservoir.v_init_m3
    v_min_eff = reservoir.v_min_effective_m3
    v_max = reservoir.v_max_m3
    q_adj = list(q_pump)
    v_traj: list[float] = [v_init] * (n + 1)

    running = 0.0
    comp = 0.0
    deltas: list[float] = [0.0] * n

    for t in range(n):
        q_t = q_adj[t]
        if q_t < 0.0:
            q_t = 0.0
        elif q_t > q_max:
            q_t = q_max

        dv = (q_t - q_served[t]) * step_hours
        # Tentative Neumaier update
        s_try = running + dv
        c_try = comp + (
            (running - s_try) + dv
            if abs(running) >= abs(dv)
            else (dv - s_try) + running
        )
        v_next = v_init + (s_try + c_try)

        if v_next < v_min_eff:
            needed_q = q_t + (v_min_eff - v_next) / step_hours
            if needed_q <= q_max + _scaled_tol(q_max):
                q_t = min(q_max, needed_q)
                dv = (q_t - q_served[t]) * step_hours
                s_try = running + dv
                c_try = comp + (
                    (running - s_try) + dv
                    if abs(running) >= abs(dv)
                    else (dv - s_try) + running
                )
                v_next = v_init + (s_try + c_try)
                if v_next < v_min_eff and q_t < q_max:
                    q_t = min(q_max, math.nextafter(q_t, math.inf))
                    dv = (q_t - q_served[t]) * step_hours
                    s_try = running + dv
                    c_try = comp + (
                        (running - s_try) + dv
                        if abs(running) >= abs(dv)
                        else (dv - s_try) + running
                    )
                    v_next = v_init + (s_try + c_try)
        elif v_next > v_max:
            reduced_q = q_t - (v_next - v_max) / step_hours
            if reduced_q >= -_scaled_tol(q_max):
                q_t = max(0.0, reduced_q)
                dv = (q_t - q_served[t]) * step_hours
                s_try = running + dv
                c_try = comp + (
                    (running - s_try) + dv
                    if abs(running) >= abs(dv)
                    else (dv - s_try) + running
                )
                v_next = v_init + (s_try + c_try)
                if v_next > v_max and q_t > 0.0:
                    q_t = max(0.0, math.nextafter(q_t, 0.0))
                    dv = (q_t - q_served[t]) * step_hours
                    s_try = running + dv
                    c_try = comp + (
                        (running - s_try) + dv
                        if abs(running) >= abs(dv)
                        else (dv - s_try) + running
                    )
                    v_next = v_init + (s_try + c_try)

        q_adj[t] = q_t
        deltas[t] = dv
        running = s_try
        comp = c_try
        v_traj[t + 1] = v_next

    net_flow_m3 = math.fsum(deltas)
    conservation_error = abs((v_traj[-1] - v_init) - net_flow_m3)
    return q_adj, v_traj, conservation_error


def _reconstruct_biogas_trajectory(
    b_chp: list[float],
    b_flare: list[float],
    biogas: _BiogasSpec | None,
    step_hours: float,
    horizon_steps: int,
) -> tuple[list[float], list[float], list[float], float]:
    """Reconstruct exact Neumaier-compensated gasometer trajectory within bounds."""
    if biogas is None:
        zeros = [0.0] * horizon_steps
        return zeros, list(zeros), [0.0] * (horizon_steps + 1), 0.0

    g_init = biogas.g_init_nm3
    g_min = biogas.g_min_nm3
    g_max = biogas.g_max_nm3
    b_max = biogas.b_chp_max_nm3_per_h
    inflow = biogas.inflow_nm3_per_h

    chp_adj = list(b_chp)
    flare_adj = list(b_flare)
    g_traj: list[float] = [g_init] * (horizon_steps + 1)
    deltas: list[float] = [0.0] * horizon_steps

    running = 0.0
    comp = 0.0

    for t in range(horizon_steps):
        bc = min(b_max, max(0.0, chp_adj[t]))
        bf = max(0.0, flare_adj[t])
        dg = (inflow[t] - bc - bf) * step_hours
        s_try = running + dg
        c_try = comp + (
            (running - s_try) + dg
            if abs(running) >= abs(dg)
            else (dg - s_try) + running
        )
        g_next = g_init + (s_try + c_try)

        if g_next < g_min:
            deficit_rate = (g_min - g_next) / step_hours
            # Reduce flare first, then CHP
            reduce_f = min(bf, deficit_rate)
            bf -= reduce_f
            rem = deficit_rate - reduce_f
            if rem > 0.0:
                bc = max(0.0, bc - rem)
            dg = (inflow[t] - bc - bf) * step_hours
            s_try = running + dg
            c_try = comp + (
                (running - s_try) + dg
                if abs(running) >= abs(dg)
                else (dg - s_try) + running
            )
            g_next = g_init + (s_try + c_try)
            if g_next < g_min and bc > 0.0:
                bc = max(0.0, math.nextafter(bc, 0.0))
                dg = (inflow[t] - bc - bf) * step_hours
                s_try = running + dg
                c_try = comp + (
                    (running - s_try) + dg
                    if abs(running) >= abs(dg)
                    else (dg - s_try) + running
                )
                g_next = g_init + (s_try + c_try)
        elif g_next > g_max:
            excess_rate = (g_next - g_max) / step_hours
            bf += excess_rate
            dg = (inflow[t] - bc - bf) * step_hours
            s_try = running + dg
            c_try = comp + (
                (running - s_try) + dg
                if abs(running) >= abs(dg)
                else (dg - s_try) + running
            )
            g_next = g_init + (s_try + c_try)
            if g_next > g_max:
                bf = math.nextafter(bf, math.inf)
                dg = (inflow[t] - bc - bf) * step_hours
                s_try = running + dg
                c_try = comp + (
                    (running - s_try) + dg
                    if abs(running) >= abs(dg)
                    else (dg - s_try) + running
                )
                g_next = g_init + (s_try + c_try)

        chp_adj[t] = bc
        flare_adj[t] = bf
        deltas[t] = dg
        running = s_try
        comp = c_try
        g_traj[t + 1] = g_next

    net_biogas = math.fsum(deltas)
    conservation_error = abs((g_traj[-1] - g_init) - net_biogas)
    return chp_adj, flare_adj, g_traj, conservation_error


def _evaluate_schedule(
    inp: _SimulationInput,
    q_pump: list[float],
    q_served: list[float],
    b_chp: list[float],
    b_flare: list[float],
) -> _ScheduleEvaluation:
    """Evaluate exact hydraulics, multi-carrier electrical balance, costs, and KPIs."""
    n = inp.horizon_steps
    dt = inp.step_hours
    pump = inp.pump
    biogas = inp.biogas

    q_adj, v_traj, res_err = _reconstruct_reservoir_trajectory(
        q_pump,
        q_served,
        inp.reservoir,
        pump.q_max_m3_per_h,
        dt,
    )
    chp_adj, flare_adj, g_traj, bio_err = _reconstruct_biogas_trajectory(
        b_chp,
        b_flare,
        biogas,
        dt,
        n,
    )

    unmet_water: list[float] = [0.0] * n
    pump_head: list[float] = [0.0] * n
    pump_eff: list[float] = [0.0] * n
    pump_elec: list[float] = [0.0] * n
    pv_curt: list[float] = [0.0] * n
    chp_elec: list[float] = [0.0] * n
    chp_th: list[float] = [0.0] * n
    grid_imp: list[float] = [0.0] * n
    grid_exp: list[float] = [0.0] * n

    step_costs: list[float] = [0.0] * n
    step_co2: list[float] = [0.0] * n
    step_pv_self: list[float] = [0.0] * n

    elec_yield = biogas.elec_kwh_per_nm3 if biogas is not None else 0.0
    th_yield = biogas.th_kwh_per_nm3 if biogas is not None else 0.0
    chp_om = biogas.chp_var_om_eur_per_kwh if biogas is not None else 0.0
    chp_ef = (
        biogas.biogas_emission_factor_kg_per_kwh_elec if biogas is not None else 0.0
    )

    max_bal_err = 0.0
    demand = inp.water_demand_m3_per_h
    pv_gen = inp.pv_generation_kw
    aux_load = inp.aux_load_kw
    imp_price = inp.import_price_eur_per_kwh
    exp_price = inp.export_price_eur_per_kwh
    grid_ef = inp.grid_emission_factor_kg_per_kwh
    allow_exp = inp.allow_grid_export
    exp_lim = inp.grid_export_limit_kw

    for t in range(n):
        q_t = q_adj[t]
        unmet = demand[t] - q_served[t]
        unmet_water[t] = unmet if unmet > 0.0 else 0.0

        h_t = _pump_head_fast(q_t, pump)
        e_t = _pump_eff_fast(q_t, pump) if q_t > 0.0 else 0.0
        p_t = _pump_power_fast(q_t, pump)
        pump_head[t] = h_t
        pump_eff[t] = e_t
        pump_elec[t] = p_t

        ce_t = chp_adj[t] * elec_yield
        ct_t = chp_adj[t] * th_yield
        chp_elec[t] = ce_t
        chp_th[t] = ct_t

        load_t = p_t + aux_load[t]
        gi_t, ge_t, pc_t = _settle_electrical_step(
            load_t,
            pv_gen[t],
            ce_t,
            exp_price[t],
            allow_exp,
            exp_lim,
        )
        grid_imp[t] = gi_t
        grid_exp[t] = ge_t
        pv_curt[t] = pc_t

        lhs = gi_t - ge_t + pv_gen[t] + ce_t
        rhs = p_t + aux_load[t] + pc_t
        bal_err = abs(lhs - rhs)
        if bal_err > max_bal_err:
            max_bal_err = bal_err

        step_costs[t] = (gi_t * imp_price[t] - ge_t * exp_price[t] + ce_t * chp_om) * dt
        step_co2[t] = (gi_t * grid_ef[t] + ce_t * chp_ef) * dt
        pv_used_t = max(0.0, pv_gen[t] - pc_t - ge_t)
        step_pv_self[t] = pv_used_t * dt

    energy_cost = math.fsum(step_costs)
    demand_charge = _compute_demand_charge(
        grid_imp,
        inp.demand_charge_eur_per_kw,
        inp.billing_period_steps,
    )
    total_cost = energy_cost + demand_charge

    total_water_demand = math.fsum(d * dt for d in demand)
    total_water_served = math.fsum(s * dt for s in q_served)
    total_water_pumped = math.fsum(q * dt for q in q_adj)
    total_unmet = math.fsum(u * dt for u in unmet_water)

    pump_kwh = math.fsum(p * dt for p in pump_elec)
    aux_kwh = math.fsum(a * dt for a in aux_load)
    total_load_kwh = pump_kwh + aux_kwh
    specific_energy = pump_kwh / total_water_pumped if total_water_pumped > 0.0 else 0.0

    pv_total_kwh = math.fsum(p * dt for p in pv_gen)
    pv_curt_kwh = math.fsum(c * dt for c in pv_curt)
    pv_self_kwh = math.fsum(step_pv_self)

    chp_elec_kwh = math.fsum(c * dt for c in chp_elec)
    chp_th_kwh = math.fsum(c * dt for c in chp_th)
    bio_in_nm3 = (
        math.fsum(b * dt for b in biogas.inflow_nm3_per_h)
        if biogas is not None
        else 0.0
    )
    bio_chp_nm3 = math.fsum(b * dt for b in chp_adj)
    bio_flare_nm3 = math.fsum(b * dt for b in flare_adj)
    bio_self_suff = chp_elec_kwh / total_load_kwh if total_load_kwh > 0.0 else 0.0

    grid_imp_kwh = math.fsum(g * dt for g in grid_imp)
    grid_exp_kwh = math.fsum(g * dt for g in grid_exp)
    peak_imp = max(grid_imp) if grid_imp else 0.0
    co2_kg = math.fsum(step_co2)

    return _ScheduleEvaluation(
        pump_flow_m3_per_h=q_adj,
        water_served_m3_per_h=list(q_served),
        unmet_water_m3_per_h=unmet_water,
        reservoir_volume_m3=v_traj,
        pump_head_m=pump_head,
        pump_efficiency=pump_eff,
        pump_elec_kw=pump_elec,
        pv_curtailed_kw=pv_curt,
        chp_elec_kw=chp_elec,
        chp_th_kw=chp_th,
        biogas_chp_nm3_per_h=chp_adj,
        biogas_flared_nm3_per_h=flare_adj,
        gasometer_volume_nm3=g_traj,
        grid_import_kw=grid_imp,
        grid_export_kw=grid_exp,
        energy_cost_eur=energy_cost,
        demand_charge_eur=demand_charge,
        total_cost_eur=total_cost,
        total_water_demand_m3=total_water_demand,
        total_water_served_m3=total_water_served,
        total_water_pumped_m3=total_water_pumped,
        unmet_water_m3=total_unmet,
        reservoir_min_observed_m3=min(v_traj),
        reservoir_max_observed_m3=max(v_traj),
        pump_elec_kwh=pump_kwh,
        aux_elec_kwh=aux_kwh,
        total_elec_load_kwh=total_load_kwh,
        specific_energy_kwh_per_m3=specific_energy,
        pv_total_kwh=pv_total_kwh,
        pv_curtailed_kwh=pv_curt_kwh,
        pv_self_consumed_kwh=pv_self_kwh,
        chp_elec_kwh=chp_elec_kwh,
        chp_th_kwh=chp_th_kwh,
        biogas_inflow_nm3=bio_in_nm3,
        biogas_chp_nm3=bio_chp_nm3,
        biogas_flared_nm3=bio_flare_nm3,
        biogas_self_sufficiency_ratio=bio_self_suff,
        grid_import_kwh=grid_imp_kwh,
        grid_export_kwh=grid_exp_kwh,
        peak_grid_import_kw=peak_imp,
        co2_emissions_kg=co2_kg,
        max_elec_balance_error_kw=max_bal_err,
        reservoir_conservation_error_m3=res_err,
        biogas_conservation_error_nm3=bio_err,
    )


# ---------------------------------------------------------------------------
# Baseline dispatch (demand-following pumping + run-of-digester biogas CHP)
# ---------------------------------------------------------------------------
def _run_baseline_pumping(inp: _SimulationInput) -> tuple[list[float], list[float]]:
    """Demand-following pumping without price/PV shifting, respecting fire reserve."""
    n = inp.horizon_steps
    dt = inp.step_hours
    pump = inp.pump
    res = inp.reservoir
    v_min_eff = res.v_min_effective_m3
    v_max = res.v_max_m3
    v_init = res.v_init_m3
    q_min = pump.q_min_m3_per_h
    q_max = pump.q_max_m3_per_h

    q_pump: list[float] = [0.0] * n
    q_served: list[float] = [0.0] * n
    v = v_init
    running = 0.0
    comp = 0.0

    for t in range(n):
        d = inp.water_demand_m3_per_h[t]
        max_servable = max(0.0, (v - v_min_eff) / dt + q_max)
        served = d if d <= max_servable else max_servable

        q_lo = max(0.0, served + (v_min_eff - v) / dt)
        q_hi = min(q_max, max(0.0, served + (v_max - v) / dt))
        if q_lo > q_hi:
            q_lo = q_hi

        # Target tracks demand and restores volume toward v_init after peak deficits
        q_target = served + (v_init - v) / dt
        q_t = min(q_hi, max(q_lo, q_target))

        if q_min > 0.0 and 0.0 < q_t < q_min:
            # Discrete on/off hysteresis when feasible within [q_lo, q_hi]
            if q_lo <= 0.0:
                q_t = 0.0
            elif q_min <= q_hi:
                q_t = q_min
            # Otherwise degenerate tiny tank: stay at q_lo

        q_pump[t] = q_t
        q_served[t] = served

        dv = (q_t - served) * dt
        s_try = running + dv
        c_try = comp + (
            (running - s_try) + dv
            if abs(running) >= abs(dv)
            else (dv - s_try) + running
        )
        running = s_try
        comp = c_try
        v = v_init + (running + comp)

    return q_pump, q_served


def _run_baseline_biogas(
    inp: _SimulationInput,
    pump_elec_kw: Sequence[float],
) -> tuple[list[float], list[float]]:
    """Run-of-digester biogas CHP dispatch without price shifting."""
    n = inp.horizon_steps
    biogas = inp.biogas
    if biogas is None:
        return [0.0] * n, [0.0] * n

    dt = inp.step_hours
    g_min = biogas.g_min_nm3
    g_max = biogas.g_max_nm3
    g_init = biogas.g_init_nm3
    b_max = biogas.b_chp_max_nm3_per_h
    b_min = biogas.b_chp_min_nm3_per_h
    elec_yield = biogas.elec_kwh_per_nm3

    b_chp: list[float] = [0.0] * n
    b_flare: list[float] = [0.0] * n
    g = g_init
    running = 0.0
    comp = 0.0

    for t in range(n):
        inflow = biogas.inflow_nm3_per_h[t]
        max_avail_rate = max(0.0, inflow + (g - g_min) / dt)

        # Export-limited CHP electrical ceiling
        if not inp.allow_grid_export:
            max_elec_t = pump_elec_kw[t] + inp.aux_load_kw[t]
            b_cap_exp = max_elec_t / elec_yield
            if b_cap_exp * elec_yield > max_elec_t and b_cap_exp > 0.0:
                b_cap_exp = math.nextafter(b_cap_exp, 0.0)
            b_cap = min(b_max, b_cap_exp)
        elif inp.grid_export_limit_kw is not None:
            max_elec_t = pump_elec_kw[t] + inp.aux_load_kw[t] + inp.grid_export_limit_kw
            b_cap_exp = max_elec_t / elec_yield
            if b_cap_exp * elec_yield > max_elec_t and b_cap_exp > 0.0:
                b_cap_exp = math.nextafter(b_cap_exp, 0.0)
            b_cap = min(b_max, b_cap_exp)
        else:
            b_cap = b_max

        b_cap = min(b_cap, max_avail_rate)

        # Run-of-digester tracks inflow and gently returns gasometer toward g_init
        b_target = max(0.0, inflow + (g - g_init) / dt)
        bc = min(b_cap, b_target)

        if b_min > 0.0 and 0.0 < bc < b_min:
            # If holding in gasometer avoids overflow, wait; else run at b_min if feasible
            if g + inflow * dt <= g_max:
                bc = 0.0
            elif b_min <= b_cap:
                bc = b_min
            else:
                bc = 0.0

        # Flare any overflow above g_max
        g_tent = g + (inflow - bc) * dt
        bf = (g_tent - g_max) / dt if g_tent > g_max else 0.0

        b_chp[t] = bc
        b_flare[t] = bf

        dg = (inflow - bc - bf) * dt
        s_try = running + dg
        c_try = comp + (
            (running - s_try) + dg
            if abs(running) >= abs(dg)
            else (dg - s_try) + running
        )
        running = s_try
        comp = c_try
        g = g_init + (running + comp)

    return b_chp, b_flare


# ---------------------------------------------------------------------------
# Exact O(N log N) Cumulative Min-Cost Flow Solver (Dual Lazy Heaps)
# ---------------------------------------------------------------------------
def _lower_convex_hull_tranches(
    points: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Return ``(slope, width)`` segments of the lower convex hull of sorted *(x, y)* points."""
    hull: list[tuple[float, float]] = []
    for x, y in points:
        if hull and abs(x - hull[-1][0]) <= 1e-15:
            if y < hull[-1][1]:
                hull[-1] = (x, y)
            continue
        while len(hull) >= 2:
            x1, y1 = hull[-2]
            x2, y2 = hull[-1]
            # Cross product <= 0 means (x2, y2) is on or above the chord (x1, y1)-(x, y)
            if (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1) <= 0.0:
                hull.pop()
            else:
                break
        hull.append((x, y))

    tranches: list[tuple[float, float]] = []
    for idx in range(len(hull) - 1):
        x0, y0 = hull[idx]
        x1, y1 = hull[idx + 1]
        width = x1 - x0
        if width > 1e-15:
            tranches.append(((y1 - y0) / width, width))
    return tranches


def _solve_cumulative_min_cost_flow(
    lower_bounds: list[float],
    upper_bounds: list[float],
    step_tranches: list[list[tuple[float, float]]],
) -> list[float]:
    """Solve exact min-cost cumulative storage flow in ``O(N log N)``.

    Minimizes ``sum_{t,m} cost_{t,m} * x_{t,m}`` subject to:
    ``lower_bounds[t] <= sum_{s<=t} x_s <= upper_bounds[t]`` for all ``t``,
    and ``0 <= x_{t,m} <= width_{t,m}``.

    Also purchases any remaining strictly negative-cost tranches at the end of
    the horizon without violating any ``upper_bounds[t]``.
    """
    n = len(lower_bounds)
    alloc: list[float] = [0.0] * n

    # Parallel arrays indexed by tranche uid for fast O(1) lookup
    rem_by_id: list[float] = []
    step_by_id: list[int] = []
    cost_by_id: list[float] = []

    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []

    cum_bought = 0.0
    pool_cap = 0.0
    next_uid = 0

    for t in range(n):
        for cost, width in step_tranches[t]:
            if width <= 0.0:
                continue
            uid = next_uid
            next_uid += 1
            rem_by_id.append(width)
            step_by_id.append(t)
            cost_by_id.append(cost)
            heapq.heappush(min_heap, (cost, uid))
            heapq.heappush(max_heap, (-cost, uid))
            pool_cap += width

        # 1. Satisfy cumulative lower bound L[t] using cheapest tranches
        need = lower_bounds[t] - cum_bought
        while need > 1e-13 and min_heap:
            cost_val, uid = heapq.heappop(min_heap)
            rem = rem_by_id[uid]
            if rem <= 1e-15:
                continue
            if rem <= need:
                alloc[step_by_id[uid]] += rem
                cum_bought += rem
                pool_cap -= rem
                rem_by_id[uid] = 0.0
                need = lower_bounds[t] - cum_bought
            else:
                alloc[step_by_id[uid]] += need
                cum_bought += need
                pool_cap -= need
                rem_by_id[uid] = rem - need
                heapq.heappush(min_heap, (cost_val, uid))
                need = 0.0

        # 2. Trim most expensive unpurchased tranches so cum_bought + pool_cap <= U[t]
        max_pool_allowed = upper_bounds[t] - cum_bought
        if max_pool_allowed < 0.0:
            max_pool_allowed = 0.0
        excess = pool_cap - max_pool_allowed
        while excess > 1e-13 and max_heap:
            neg_cost, uid = heapq.heappop(max_heap)
            rem = rem_by_id[uid]
            if rem <= 1e-15:
                continue
            if rem <= excess:
                pool_cap -= rem
                rem_by_id[uid] = 0.0
                excess = pool_cap - max_pool_allowed
            else:
                pool_cap -= excess
                rem_by_id[uid] = rem - excess
                heapq.heappush(max_heap, (neg_cost, uid))
                excess = 0.0

    # 3. Purchase any surviving strictly negative-cost tranches (all upper bounds safe)
    while min_heap:
        cost_val, uid = heapq.heappop(min_heap)
        if cost_val >= 0.0:
            break
        rem = rem_by_id[uid]
        if rem <= 1e-15:
            continue
        alloc[step_by_id[uid]] += rem
        rem_by_id[uid] = 0.0

    return alloc


# ---------------------------------------------------------------------------
# Flexible dispatch optimizer (hydraulics + biogas CHP + peak demand shaving)
# ---------------------------------------------------------------------------
def _compute_max_servable_water(inp: _SimulationInput) -> tuple[list[float], float]:
    """Compute maximum physically servable water demand with pre-pumping foresight."""
    n = inp.horizon_steps
    dt = inp.step_hours
    res = inp.reservoir
    v_min_eff = res.v_min_effective_m3
    v_max = res.v_max_m3
    q_max = inp.pump.q_max_m3_per_h

    q_served: list[float] = [0.0] * n
    v_hi = res.v_init_m3
    for t in range(n):
        d = inp.water_demand_m3_per_h[t]
        max_serv = max(0.0, (v_hi - v_min_eff) / dt + q_max)
        served = d if d <= max_serv else max_serv
        q_served[t] = served
        v_hi = min(v_max, v_hi + (q_max - served) * dt)
    return q_served, v_hi


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Merge overlapping or touching closed intervals ``[a, b]``."""
    if not intervals:
        return []
    intervals.sort()
    merged: list[tuple[float, float]] = [intervals[0]]
    for lo, hi in intervals[1:]:
        prev_lo, prev_hi = merged[-1]
        if lo <= prev_hi + 1e-12:
            if hi > prev_hi:
                merged[-1] = (prev_lo, hi)
        else:
            merged.append((lo, hi))
    return merged


def _project_pump_q_min(
    q_cont: list[float],
    q_served: list[float],
    inp: _SimulationInput,
    v_target_end: float,
    chp_elec_kw: Sequence[float] | None = None,
) -> list[float]:
    """Project continuous pump flows onto ``{0} U [q_min, q_max]`` preserving feasibility."""
    q_min = inp.pump.q_min_m3_per_h
    if q_min <= 0.0:
        return q_cont

    n = inp.horizon_steps
    dt = inp.step_hours
    res = inp.reservoir
    v_init = res.v_init_m3
    v_min_eff = res.v_min_effective_m3
    v_max = res.v_max_m3
    q_max = inp.pump.q_max_m3_per_h
    q_min_vol = q_min * dt
    vol_tol = _scaled_tol(res.capacity_m3, rel=1e-11, abs_tol=1e-11)

    def _build_feasible_sets(
        q_hi_per_step: Sequence[float],
    ) -> list[list[tuple[float, float]]]:
        sets: list[list[tuple[float, float]]] = [[] for _ in range(n + 1)]
        sets[n] = [(v_target_end, v_max)]
        for t_idx in range(n - 1, -1, -1):
            d_vol = q_served[t_idx] * dt
            q_hi_t = q_hi_per_step[t_idx]
            q_hi_vol = q_hi_t * dt
            prev_intervals: list[tuple[float, float]] = []
            for a, b in sets[t_idx + 1]:
                # Branch 1: pump OFF (q = 0) -> v - d_vol in [a, b]
                lo0 = max(v_min_eff, a + d_vol)
                hi0 = min(v_max, b + d_vol)
                if lo0 <= hi0 + 1e-12:
                    prev_intervals.append((lo0, max(lo0, hi0)))
                # Branch 2: pump ON (q in [q_min, q_hi_t]) -> v + q*dt - d_vol in [a, b]
                if q_hi_t + 1e-12 >= q_min:
                    lo1 = max(v_min_eff, a + d_vol - q_hi_vol)
                    hi1 = min(v_max, b + d_vol - q_min_vol)
                    if lo1 <= hi1 + 1e-12:
                        prev_intervals.append((lo1, max(lo1, hi1)))
            merged = _merge_intervals(prev_intervals)
            if len(merged) > 64:
                # Keep widest intervals if pathological fixed-speed step fragments
                merged.sort(key=lambda iv: iv[1] - iv[0], reverse=True)
                merged = _merge_intervals(merged[:64])
            sets[t_idx] = merged
        return sets

    # Exact backward feasible-interval propagation for discrete action set {0} U [q_min, q_hi_t],
    # honoring grid_import_limit_kw whenever a discrete feasible schedule exists within it.
    q_hi_active: list[float] = [q_max] * n
    feasible_sets: list[list[tuple[float, float]]] = []
    discrete_feasible = False

    if inp.grid_import_limit_kw is not None:
        imp_lim = inp.grid_import_limit_kw
        q_lim_per_step: list[float] = []
        for t_idx in range(n):
            chp_t = chp_elec_kw[t_idx] if chp_elec_kw is not None else 0.0
            p_lim_t = (
                imp_lim + inp.pv_generation_kw[t_idx] + chp_t - inp.aux_load_kw[t_idx]
            )
            if p_lim_t <= 0.0:
                q_lim_per_step.append(0.0)
            else:
                ql = _invert_pump_power_to_flow(p_lim_t, inp.pump)
                if _pump_power_fast(ql, inp.pump) > p_lim_t and ql > 0.0:
                    ql = math.nextafter(ql, 0.0)
                q_lim_per_step.append(ql)
        lim_sets = _build_feasible_sets(q_lim_per_step)
        if any(a - vol_tol <= v_init <= b + vol_tol for a, b in lim_sets[0]):
            q_hi_active = q_lim_per_step
            feasible_sets = lim_sets
            discrete_feasible = True

    if not discrete_feasible:
        feasible_sets = _build_feasible_sets(q_hi_active)
        discrete_feasible = any(
            a - vol_tol <= v_init <= b + vol_tol for a, b in feasible_sets[0]
        )

    # Fallback continuous suffix bounds only if no discrete schedule exists from v_init
    v_req_min: list[float] = [v_min_eff] * (n + 1)
    v_req_max: list[float] = [v_max] * (n + 1)
    if not discrete_feasible:
        v_req_min[n] = v_target_end
        v_req_max[n] = v_max
        for t in range(n - 1, -1, -1):
            v_req_min[t] = max(v_min_eff, v_req_min[t + 1] - (q_max - q_served[t]) * dt)
            v_req_max[t] = min(v_max, v_req_max[t + 1] + q_served[t] * dt)

    q_out: list[float] = [0.0] * n
    v = v_init
    running = 0.0
    comp = 0.0
    carry_vol = 0.0

    for t in range(n):
        d = q_served[t]
        desired = q_cont[t] + carry_vol / dt

        if discrete_feasible:
            next_set = feasible_sets[t + 1]
            # Check exact Neumaier v_next for q = 0.0
            dv0 = -d * dt
            s0 = running + dv0
            c0 = comp + (
                (running - s0) + dv0
                if abs(running) >= abs(dv0)
                else (dv0 - s0) + running
            )
            v_zero = v_init + (s0 + c0)
            can_zero = v_zero >= v_min_eff and any(
                a - vol_tol <= v_zero <= b + vol_tol for a, b in next_set
            )

            q_hi_t = q_hi_active[t]
            best_q_on: float | None = None
            best_on_dist = math.inf
            if q_hi_t + 1e-12 >= q_min:
                for a, b in next_set:
                    qa = max(q_min, d + (a - v) / dt)
                    qb = min(q_hi_t, d + (b - v) / dt)
                    if qa > qb + vol_tol / dt:
                        continue
                    if qa > qb:
                        mid = min(q_hi_t, max(q_min, 0.5 * (qa + qb)))
                        qa = mid
                        qb = mid
                    q_cand = min(qb, max(qa, desired))
                    q_cand = min(q_hi_t, max(q_min, q_cand))
                    dist = abs(q_cand - desired)
                    if dist < best_on_dist:
                        best_on_dist = dist
                        best_q_on = q_cand

            if can_zero and best_q_on is not None:
                q_chosen = 0.0 if desired <= 0.5 * best_q_on else best_q_on
            elif can_zero:
                q_chosen = 0.0
            elif best_q_on is not None:
                q_chosen = best_q_on
            else:
                q_lo = max(0.0, d + (v_min_eff - v) / dt)
                q_hi = min(q_max, max(0.0, d + (v_max - v) / dt))
                q_chosen = min(q_hi, max(q_lo, desired))
        else:
            q_lo = max(0.0, d + (v_req_min[t + 1] - v) / dt)
            q_hi = min(q_max, max(0.0, d + (v_req_max[t + 1] - v) / dt))
            if q_lo > q_hi:
                q_lo = q_hi
            target = min(q_hi, max(q_lo, desired))
            if 0.0 < target < q_min:
                can_zero_fb = q_lo <= 1e-12
                can_qmin_fb = q_min <= q_hi + 1e-12
                if can_zero_fb and can_qmin_fb:
                    q_chosen = q_min if target >= 0.5 * q_min else 0.0
                elif can_qmin_fb:
                    q_chosen = min(q_hi, q_min)
                elif can_zero_fb:
                    q_chosen = 0.0
                else:
                    q_chosen = target
            else:
                q_chosen = target

        carry_vol += (q_cont[t] - q_chosen) * dt
        q_out[t] = q_chosen
        dv = (q_chosen - d) * dt
        s_try = running + dv
        c_try = comp + (
            (running - s_try) + dv
            if abs(running) >= abs(dv)
            else (dv - s_try) + running
        )
        running = s_try
        comp = c_try
        v = v_init + (running + comp)

    return q_out


def _polish_adjacent_pumping(
    q_pump: list[float],
    q_served: list[float],
    chp_elec_kw: Sequence[float],
    inp: _SimulationInput,
    import_cap_per_step: Sequence[float] | None,
) -> list[float]:
    """Fast O(T) adjacent-pair smoothing for nonlinear Darcy-Weisbach friction."""
    if inp.pump.q_min_m3_per_h > 0.0 or (
        inp.pump.k_friction_h2_per_m5 == 0.0 and inp.pump.eff_drop_coeff == 0.0
    ):
        return q_pump

    n = inp.horizon_steps
    if n < 2:
        return q_pump

    dt = inp.step_hours
    pump = inp.pump
    q_max = pump.q_max_m3_per_h
    v_min_eff = inp.reservoir.v_min_effective_m3
    v_max = inp.reservoir.v_max_m3
    chp_om = inp.biogas.chp_var_om_eur_per_kwh if inp.biogas is not None else 0.0
    imp_lim = inp.grid_import_limit_kw
    cap_pen_per_kwh = (
        (inp.demand_charge_eur_per_kw + 1e3) / dt
        if import_cap_per_step is not None
        else 0.0
    )
    imp_lim_penalty = (
        max(
            1e4,
            100.0 * max(abs(p) for p in inp.import_price_eur_per_kwh)
            + cap_pen_per_kwh
            + 1e4,
        )
        if imp_lim is not None
        else 0.0
    )

    q_lim: list[float] | None = None
    if imp_lim is not None:
        q_lim = []
        for t_idx in range(n):
            p_lim_t = (
                imp_lim
                + inp.pv_generation_kw[t_idx]
                + chp_elec_kw[t_idx]
                - inp.aux_load_kw[t_idx]
            )
            if p_lim_t <= 0.0:
                q_lim.append(0.0)
            else:
                ql = _invert_pump_power_to_flow(p_lim_t, pump)
                if _pump_power_fast(ql, pump) > p_lim_t and ql > 0.0:
                    ql = math.nextafter(ql, 0.0)
                q_lim.append(ql)

    q = list(q_pump)
    _, v_traj, _ = _reconstruct_reservoir_trajectory(
        q, q_served, inp.reservoir, q_max, dt
    )

    def _step_obj(t_idx: int, flow: float) -> float:
        p_t = _pump_power_fast(flow, pump)
        load_t = p_t + inp.aux_load_kw[t_idx]
        imp, exp, _ = _settle_electrical_step(
            load_t,
            inp.pv_generation_kw[t_idx],
            chp_elec_kw[t_idx],
            inp.export_price_eur_per_kwh[t_idx],
            inp.allow_grid_export,
            inp.grid_export_limit_kw,
        )
        base_c = (
            imp * inp.import_price_eur_per_kwh[t_idx]
            - exp * inp.export_price_eur_per_kwh[t_idx]
            + chp_elec_kw[t_idx] * chp_om
        ) * dt
        if import_cap_per_step is not None and imp > import_cap_per_step[t_idx]:
            base_c += (imp - import_cap_per_step[t_idx]) * (
                inp.demand_charge_eur_per_kw + 1e3
            )
        if imp_lim is not None and imp > imp_lim:
            base_c += (imp - imp_lim) * imp_lim_penalty * dt
        return base_c

    for t in range(n - 1):
        # Shifting +dq to t and -dq to t+1 changes v_traj[t+1] by +dq * dt
        max_pos_dq = min(
            q_max - q[t],
            q[t + 1],
            (v_max - v_traj[t + 1]) / dt,
        )
        max_neg_dq = min(
            q[t],
            q_max - q[t + 1],
            (v_traj[t + 1] - v_min_eff) / dt,
        )
        if (
            q_lim is not None
            and q[t] <= q_lim[t] + 1e-12
            and q[t + 1] <= q_lim[t + 1] + 1e-12
        ):
            max_pos_dq = min(max_pos_dq, max(0.0, q_lim[t] - q[t]))
            max_neg_dq = min(max_neg_dq, max(0.0, q_lim[t + 1] - q[t + 1]))
        if max_pos_dq <= 1e-12 and max_neg_dq <= 1e-12:
            continue

        lo = -max_neg_dq
        hi = max_pos_dq
        # Quick derivative check via small finite step
        c0 = _step_obj(t, q[t]) + _step_obj(t + 1, q[t + 1])
        eps = min(1e-4 * q_max, 0.25 * max(max_pos_dq, max_neg_dq))
        if eps <= 1e-12:
            continue
        improved = False
        if max_pos_dq >= eps and (
            _step_obj(t, q[t] + eps) + _step_obj(t + 1, q[t + 1] - eps) < c0 - 1e-13
        ):
            lo = 0.0
            improved = True
        elif max_neg_dq >= eps and (
            _step_obj(t, q[t] - eps) + _step_obj(t + 1, q[t + 1] + eps) < c0 - 1e-13
        ):
            hi = 0.0
            improved = True

        if not improved:
            continue

        # 12-iteration golden-section search on [lo, hi]
        inv_phi = 0.6180339887498949
        inv_phi2 = 0.3819660112501051
        a, b = lo, hi
        x1 = a + inv_phi2 * (b - a)
        x2 = a + inv_phi * (b - a)
        f1 = _step_obj(t, q[t] + x1) + _step_obj(t + 1, q[t + 1] - x1)
        f2 = _step_obj(t, q[t] + x2) + _step_obj(t + 1, q[t + 1] - x2)
        for _ in range(12):
            if f1 < f2:
                b, x2, f2 = x2, x1, f1
                x1 = a + inv_phi2 * (b - a)
                f1 = _step_obj(t, q[t] + x1) + _step_obj(t + 1, q[t + 1] - x1)
            else:
                a, x1, f1 = x1, x2, f2
                x2 = a + inv_phi * (b - a)
                f2 = _step_obj(t, q[t] + x2) + _step_obj(t + 1, q[t + 1] - x2)
        best_dq = x1 if f1 <= f2 else x2
        best_f = f1 if f1 <= f2 else f2
        edge_dq = hi if lo == 0.0 else lo
        edge_f = _step_obj(t, q[t] + edge_dq) + _step_obj(t + 1, q[t + 1] - edge_dq)
        if edge_f < best_f:
            best_dq = edge_dq
            best_f = edge_f
        if best_f < c0 - 1e-13:
            q[t] += best_dq
            q[t + 1] -= best_dq
            v_traj[t + 1] += best_dq * dt

    return q


def _optimize_pumping_pass(
    inp: _SimulationInput,
    q_served: list[float],
    v_target_end: float,
    chp_elec_kw: Sequence[float],
    q_ref: Sequence[float],
    import_cap_per_step: Sequence[float] | None = None,
    cap_penalty_per_kwh: float = 0.0,
) -> list[float]:
    """Optimize variable-speed pumping trajectory via exact cumulative min-cost flow."""
    n = inp.horizon_steps
    dt = inp.step_hours
    pump = inp.pump
    res = inp.reservoir
    q_max = pump.q_max_m3_per_h
    chp_om = inp.biogas.chp_var_om_eur_per_kwh if inp.biogas is not None else 0.0
    is_nonlinear = pump.k_friction_h2_per_m5 > 0.0 or pump.eff_drop_coeff > 0.0

    # Cumulative bounds L[t] <= sum_{s<=t} (q[s] * dt) <= U[t]
    lower_bounds: list[float] = [0.0] * n
    upper_bounds: list[float] = [0.0] * n
    headroom_down = res.v_init_m3 - res.v_min_effective_m3
    headroom_up = res.v_max_m3 - res.v_init_m3
    cum_y = 0.0
    comp_y = 0.0
    for t in range(n):
        dy = q_served[t] * dt
        s_y = cum_y + dy
        comp_y += (cum_y - s_y) + dy if abs(cum_y) >= abs(dy) else (dy - s_y) + cum_y
        cum_y = s_y
        y_t = cum_y + comp_y
        lower_bounds[t] = max(0.0, y_t - headroom_down)
        upper_bounds[t] = y_t + headroom_up

    # Terminal volume floor: V[T] >= v_target_end
    terminal_lb = (cum_y + comp_y) + (v_target_end - res.v_init_m3)
    if terminal_lb > lower_bounds[n - 1]:
        lower_bounds[n - 1] = terminal_lb

    # Build piecewise-linear lower convex hull tranches for each step
    step_tranches: list[list[tuple[float, float]]] = [[] for _ in range(n)]
    imp_prices = inp.import_price_eur_per_kwh
    exp_prices = inp.export_price_eur_per_kwh
    pv_gen = inp.pv_generation_kw
    aux_load = inp.aux_load_kw
    allow_exp = inp.allow_grid_export
    exp_lim = inp.grid_export_limit_kw
    imp_lim = inp.grid_import_limit_kw
    imp_lim_penalty = (
        max(1e4, 100.0 * max(abs(p) for p in imp_prices) + cap_penalty_per_kwh + 1e4)
        if imp_lim is not None
        else 0.0
    )

    base_grid: tuple[float, ...] = (
        tuple(
            q_max * (k / _NONLINEAR_TRANCHE_COUNT)
            for k in range(1, _NONLINEAR_TRANCHE_COUNT)
        )
        if is_nonlinear
        else ()
    )

    for t in range(n):
        pts_q: list[float] = [0.0, q_max]
        if base_grid:
            pts_q.extend(base_grid)
        if 0.0 < q_ref[t] < q_max:
            pts_q.append(q_ref[t])
        if is_nonlinear and 0.0 < pump.q_bep_m3_per_h < q_max:
            pts_q.append(pump.q_bep_m3_per_h)

        # PV + CHP self-consumption kink
        free_gen_kw = pv_gen[t] + chp_elec_kw[t] - aux_load[t]
        if free_gen_kw > 0.0:
            q_self = _invert_pump_power_to_flow(free_gen_kw, pump)
            if 0.0 < q_self < q_max:
                pts_q.append(q_self)

        # Peak demand cap kink
        cap_kw = import_cap_per_step[t] if import_cap_per_step is not None else None
        if cap_kw is not None:
            p_at_cap = cap_kw + free_gen_kw
            if p_at_cap > 0.0:
                q_cap = _invert_pump_power_to_flow(p_at_cap, pump)
                if 0.0 < q_cap < q_max:
                    pts_q.append(q_cap)

        # Grid import limit kink
        if imp_lim is not None:
            p_at_lim = imp_lim + free_gen_kw
            if p_at_lim > 0.0:
                q_lim = _invert_pump_power_to_flow(p_at_lim, pump)
                if 0.0 < q_lim < q_max:
                    pts_q.append(q_lim)

        pts_q.sort()
        pv_t = pv_gen[t]
        ce_t = chp_elec_kw[t]
        aux_t = aux_load[t]
        pi_t = imp_prices[t]
        pe_t = exp_prices[t]

        xy_pts: list[tuple[float, float]] = []
        c_zero = 0.0
        for idx, q_val in enumerate(pts_q):
            if idx > 0 and q_val - pts_q[idx - 1] <= 1e-12:
                continue
            p_val = _pump_power_fast(q_val, pump)
            load_val = p_val + aux_t
            gi, ge, _ = _settle_electrical_step(
                load_val,
                pv_t,
                ce_t,
                pe_t,
                allow_exp,
                exp_lim,
            )
            cost_val = (gi * pi_t - ge * pe_t + ce_t * chp_om) * dt
            if cap_kw is not None and gi > cap_kw:
                cost_val += (gi - cap_kw) * cap_penalty_per_kwh * dt
            if imp_lim is not None and gi > imp_lim:
                cost_val += (gi - imp_lim) * imp_lim_penalty * dt
            if idx == 0:
                c_zero = cost_val
            xy_pts.append((q_val * dt, cost_val - c_zero))

        step_tranches[t] = _lower_convex_hull_tranches(xy_pts)

    vol_alloc = _solve_cumulative_min_cost_flow(
        lower_bounds, upper_bounds, step_tranches
    )
    q_opt = [min(q_max, max(0.0, v_alloc / dt)) for v_alloc in vol_alloc]

    # Guard negative-price chord over-optimism if volume ended above v_target_end
    _, v_check, _ = _reconstruct_reservoir_trajectory(q_opt, q_served, res, q_max, dt)
    if v_check[-1] > v_target_end + _scaled_tol(res.capacity_m3):
        # Trim any tail surplus from steps whose true cost is actually >= 0
        excess_end = v_check[-1] - v_target_end
        for t in range(n - 1, -1, -1):
            if excess_end <= 1e-12:
                break
            if q_opt[t] <= 0.0:
                continue
            c_cur = _step_electrical_cost_eur(
                _pump_power_fast(q_opt[t], pump) + aux_load[t],
                pv_gen[t],
                chp_elec_kw[t],
                imp_prices[t],
                exp_prices[t],
                chp_om,
                allow_exp,
                exp_lim,
                dt,
            )
            c_0 = _step_electrical_cost_eur(
                aux_load[t],
                pv_gen[t],
                chp_elec_kw[t],
                imp_prices[t],
                exp_prices[t],
                chp_om,
                allow_exp,
                exp_lim,
                dt,
            )
            if c_cur > c_0 + 1e-12:
                # Can reduce step t only up to min downstream headroom above v_min_eff
                min_headroom = min(
                    v_check[k] - res.v_min_effective_m3 for k in range(t + 1, n + 1)
                )
                cut_vol = min(excess_end, q_opt[t] * dt, max(0.0, min_headroom))
                if cut_vol > 1e-12:
                    q_opt[t] -= cut_vol / dt
                    excess_end -= cut_vol
                    for k in range(t + 1, n + 1):
                        v_check[k] -= cut_vol

    if pump.q_min_m3_per_h > 0.0:
        q_opt = _project_pump_q_min(q_opt, q_served, inp, v_target_end, chp_elec_kw)
    elif is_nonlinear:
        q_opt = _polish_adjacent_pumping(
            q_opt, q_served, chp_elec_kw, inp, import_cap_per_step
        )

    return q_opt


def _reconstruct_causal_flare(
    b_chp: Sequence[float],
    biogas: _BiogasSpec,
    step_hours: float,
) -> list[float]:
    """Derive causal safety flaring strictly from gasometer overflow above ``g_max``."""
    n = len(b_chp)
    g_init = biogas.g_init_nm3
    g_max = biogas.g_max_nm3
    inflow = biogas.inflow_nm3_per_h
    b_flare: list[float] = [0.0] * n

    running = 0.0
    comp = 0.0
    for t in range(n):
        dg = (inflow[t] - b_chp[t]) * step_hours
        s_try = running + dg
        c_try = comp + (
            (running - s_try) + dg
            if abs(running) >= abs(dg)
            else (dg - s_try) + running
        )
        g_tent = g_init + (s_try + c_try)
        if g_tent > g_max:
            bf = (g_tent - g_max) / step_hours
            dg = (inflow[t] - b_chp[t] - bf) * step_hours
            s_try = running + dg
            c_try = comp + (
                (running - s_try) + dg
                if abs(running) >= abs(dg)
                else (dg - s_try) + running
            )
            g_tent = g_init + (s_try + c_try)
            if g_tent > g_max:
                bf = math.nextafter(bf, math.inf)
                dg = (inflow[t] - b_chp[t] - bf) * step_hours
                s_try = running + dg
                c_try = comp + (
                    (running - s_try) + dg
                    if abs(running) >= abs(dg)
                    else (dg - s_try) + running
                )
            b_flare[t] = bf
        running = s_try
        comp = c_try

    return b_flare


def _project_biogas_b_min(
    b_chp_cont: list[float],
    biogas: _BiogasSpec,
    step_hours: float,
    g_target_end: float,
    b_export_cap: Sequence[float] | None = None,
    need_imp_shave: Sequence[bool] | None = None,
) -> tuple[list[float], list[float]]:
    """Project continuous CHP biogas flow onto ``{0} U [b_min, b_max]`` with causal flaring."""
    b_min = biogas.b_chp_min_nm3_per_h
    if b_min <= 0.0:
        return b_chp_cont, _reconstruct_causal_flare(b_chp_cont, biogas, step_hours)

    n = len(b_chp_cont)
    dt = step_hours
    g_init = biogas.g_init_nm3
    g_min = biogas.g_min_nm3
    g_max = biogas.g_max_nm3
    b_max = biogas.b_chp_max_nm3_per_h
    inflow = biogas.inflow_nm3_per_h

    # Backward suffix floor so gasometer can always recover to g_target_end by step n
    g_req_min: list[float] = [g_min] * (n + 1)
    g_req_min[n] = g_target_end
    for t in range(n - 1, -1, -1):
        g_req_min[t] = max(g_min, g_req_min[t + 1] - inflow[t] * dt)

    g_tol = _scaled_tol(
        max(biogas.gasometer_capacity_nm3, 1.0), rel=1e-11, abs_tol=1e-12
    )
    b_chp_out: list[float] = [0.0] * n
    b_flare_out: list[float] = [0.0] * n
    g = g_init
    running = 0.0
    comp = 0.0

    for t in range(n):
        floor_next = g_req_min[t + 1]
        max_avail = max(0.0, inflow[t] + (g - floor_next) / dt)
        b_cap = min(b_max, max_avail)
        if b_export_cap is not None:
            b_cap = min(b_cap, b_export_cap[t])
        bc = min(b_cap, max(0.0, b_chp_cont[t]))
        if 0.0 < bc < b_min:
            must_shave = need_imp_shave is not None and need_imp_shave[t]
            if b_min <= b_cap and (bc >= 0.5 * b_min or must_shave):
                bc = b_min
            else:
                bc = 0.0

        # Causal overflow flaring only when g_next > g_max
        dg = (inflow[t] - bc) * dt
        s_try = running + dg
        c_try = comp + (
            (running - s_try) + dg
            if abs(running) >= abs(dg)
            else (dg - s_try) + running
        )
        g_next = g_init + (s_try + c_try)
        if g_next < floor_next - g_tol:
            bc = 0.0
            dg = inflow[t] * dt
            s_try = running + dg
            c_try = comp + (
                (running - s_try) + dg
                if abs(running) >= abs(dg)
                else (dg - s_try) + running
            )
            g_next = g_init + (s_try + c_try)

        bf = 0.0
        if g_next > g_max:
            bf = (g_next - g_max) / dt
            dg = (inflow[t] - bc - bf) * dt
            s_try = running + dg
            c_try = comp + (
                (running - s_try) + dg
                if abs(running) >= abs(dg)
                else (dg - s_try) + running
            )
            g_next = g_init + (s_try + c_try)
            if g_next > g_max:
                bf = math.nextafter(bf, math.inf)
                dg = (inflow[t] - bc - bf) * dt
                s_try = running + dg
                c_try = comp + (
                    (running - s_try) + dg
                    if abs(running) >= abs(dg)
                    else (dg - s_try) + running
                )
                g_next = g_init + (s_try + c_try)

        b_chp_out[t] = bc
        b_flare_out[t] = bf
        running = s_try
        comp = c_try
        g = g_next

    return b_chp_out, b_flare_out


def _optimize_biogas_pass(
    inp: _SimulationInput,
    pump_elec_kw: Sequence[float],
    g_target_end: float,
    import_cap_per_step: Sequence[float] | None = None,
    cap_penalty_per_kwh: float = 0.0,
) -> tuple[list[float], list[float]]:
    """Optimize biogas gasometer storage, CHP dispatch, and causal flaring in ``O(T log T)``."""
    n = inp.horizon_steps
    biogas = inp.biogas
    if biogas is None:
        return [0.0] * n, [0.0] * n

    dt = inp.step_hours
    g_init = biogas.g_init_nm3
    g_min = biogas.g_min_nm3
    g_max = biogas.g_max_nm3
    b_max = biogas.b_chp_max_nm3_per_h
    elec_yield = biogas.elec_kwh_per_nm3
    chp_om = biogas.chp_var_om_eur_per_kwh
    inflow = biogas.inflow_nm3_per_h

    # Cumulative bounds on removed biogas Z[t] = sum_{s<=t} (b_chp[s] + b_flare[s]) * dt:
    # g_min <= g_init + I[t] - Z[t] <= g_max
    # => g_init + I[t] - g_max <= Z[t] <= g_init + I[t] - g_min
    lower_bounds: list[float] = [0.0] * n
    upper_bounds: list[float] = [0.0] * n
    cum_in = 0.0
    comp_in = 0.0
    for t in range(n):
        di = inflow[t] * dt
        s_i = cum_in + di
        comp_in += (
            (cum_in - s_i) + di if abs(cum_in) >= abs(di) else (di - s_i) + cum_in
        )
        cum_in = s_i
        i_t = cum_in + comp_in
        lower_bounds[t] = max(0.0, g_init + i_t - g_max)
        upper_bounds[t] = max(lower_bounds[t], g_init + i_t - g_min)

    # Terminal fairness bound: G[T] >= g_target_end => Z[T-1] <= g_init + I[T-1] - g_target_end
    terminal_ub = max(lower_bounds[n - 1], g_init + (cum_in + comp_in) - g_target_end)
    if terminal_ub < upper_bounds[n - 1]:
        upper_bounds[n - 1] = terminal_ub

    flare_cap = max(1.0, g_init + cum_in + comp_in + 1.0)
    imp_prices = inp.import_price_eur_per_kwh
    exp_prices = inp.export_price_eur_per_kwh
    pv_gen = inp.pv_generation_kw
    aux_load = inp.aux_load_kw
    allow_exp = inp.allow_grid_export
    exp_lim = inp.grid_export_limit_kw
    imp_lim = inp.grid_import_limit_kw
    imp_lim_penalty = (
        max(1e4, 100.0 * max(abs(p) for p in imp_prices) + cap_penalty_per_kwh + 1e4)
        if imp_lim is not None
        else 0.0
    )

    # For each step, record profitable CHP tranches (strictly cheaper than flaring)
    step_tranches: list[list[tuple[float, float]]] = [[] for _ in range(n)]
    profitable_chp_cap_nm3: list[float] = [0.0] * n

    for t in range(n):
        load_t = pump_elec_kw[t] + aux_load[t]
        net_imp_no_chp = max(0.0, load_t - pv_gen[t])
        max_chp_vol = b_max * dt
        tranches: list[tuple[float, float]] = []
        used_chp_vol = 0.0
        # Strictly decreasing flare cost with t so overflow flaring occurs causally at step t
        flare_cost_t = _FLARE_TIE_BREAK_COST * (1.0 + (n - t) / n)

        # 0. Grid-import-limit shaving CHP tranche (highest priority above grid_import_limit_kw)
        if imp_lim is not None and net_imp_no_chp > imp_lim:
            lim_excess_kw = net_imp_no_chp - imp_lim
            lim_vol = min(max_chp_vol, (lim_excess_kw / elec_yield) * dt)
            lim_cost = (chp_om - imp_prices[t] - imp_lim_penalty) * elec_yield
            if lim_vol > 1e-15 and lim_cost < flare_cost_t:
                tranches.append((lim_cost, lim_vol))
                used_chp_vol += lim_vol
                net_imp_no_chp = max(0.0, net_imp_no_chp - (lim_vol / dt) * elec_yield)

        # 1. Peak-shaving CHP tranche (above import_cap_per_step[t])
        rem_chp_vol = max_chp_vol - used_chp_vol
        cap_kw = import_cap_per_step[t] if import_cap_per_step is not None else None
        if (
            rem_chp_vol > 1e-15
            and cap_kw is not None
            and net_imp_no_chp > cap_kw
            and cap_penalty_per_kwh > 0.0
        ):
            peak_excess_kw = net_imp_no_chp - cap_kw
            peak_vol = min(rem_chp_vol, (peak_excess_kw / elec_yield) * dt)
            peak_cost = (chp_om - imp_prices[t] - cap_penalty_per_kwh) * elec_yield
            if peak_vol > 1e-15 and peak_cost < flare_cost_t:
                tranches.append((peak_cost, peak_vol))
                used_chp_vol += peak_vol
                net_imp_no_chp = max(0.0, net_imp_no_chp - (peak_vol / dt) * elec_yield)

        # 2. Normal grid-import displacement CHP tranche
        rem_chp_vol = max_chp_vol - used_chp_vol
        if rem_chp_vol > 1e-15 and net_imp_no_chp > 1e-15:
            imp_vol = min(rem_chp_vol, (net_imp_no_chp / elec_yield) * dt)
            imp_cost = (chp_om - imp_prices[t]) * elec_yield
            if imp_vol > 1e-15 and imp_cost < flare_cost_t:
                tranches.append((imp_cost, imp_vol))
                used_chp_vol += imp_vol

        # 3. Grid-export CHP tranche (only if export allowed & profitable)
        rem_chp_vol = max_chp_vol - used_chp_vol
        if rem_chp_vol > 1e-15 and allow_exp and exp_prices[t] > chp_om:
            if exp_lim is not None:
                # Available export headroom beyond surplus PV
                pv_surplus = max(0.0, pv_gen[t] - load_t)
                exp_headroom_kw = max(0.0, exp_lim - pv_surplus)
                exp_vol = min(rem_chp_vol, (exp_headroom_kw / elec_yield) * dt)
            else:
                exp_vol = rem_chp_vol
            exp_cost = (chp_om - exp_prices[t]) * elec_yield
            if exp_vol > 1e-15 and exp_cost < flare_cost_t:
                tranches.append((exp_cost, exp_vol))
                used_chp_vol += exp_vol

        profitable_chp_cap_nm3[t] = used_chp_vol
        # 4. Unlimited safety flare tranche (zero financial cost, causal decreasing tie-breaker)
        tranches.append((flare_cost_t, flare_cap))
        tranches.sort(key=lambda item: item[0])
        step_tranches[t] = tranches

    z_alloc = _solve_cumulative_min_cost_flow(lower_bounds, upper_bounds, step_tranches)

    b_chp: list[float] = [0.0] * n
    for t in range(n):
        z_t = max(0.0, z_alloc[t])
        chp_vol = min(z_t, profitable_chp_cap_nm3[t])
        bc_rate = min(b_max, chp_vol / dt)
        if not allow_exp:
            max_elec_t = pump_elec_kw[t] + aux_load[t]
            if bc_rate * elec_yield > max_elec_t:
                bc_rate = max_elec_t / elec_yield
                if bc_rate * elec_yield > max_elec_t and bc_rate > 0.0:
                    bc_rate = math.nextafter(bc_rate, 0.0)
        b_chp[t] = bc_rate

    if biogas.b_chp_min_nm3_per_h > 0.0:
        b_exp_cap: list[float] | None = None
        if not allow_exp:
            b_exp_cap = []
            for t in range(n):
                max_e = max(0.0, pump_elec_kw[t] + aux_load[t])
                cap_r = max_e / elec_yield
                if cap_r * elec_yield > max_e and cap_r > 0.0:
                    cap_r = math.nextafter(cap_r, 0.0)
                b_exp_cap.append(cap_r)
        elif exp_lim is not None:
            b_exp_cap = [
                max(0.0, pump_elec_kw[t] + aux_load[t] + exp_lim) / elec_yield
                for t in range(n)
            ]
        need_imp_shave: list[bool] | None = None
        if imp_lim is not None:
            lim_tol = _scaled_tol(max(imp_lim, 1.0))
            need_imp_shave = [
                (pump_elec_kw[t] + aux_load[t] - pv_gen[t]) > imp_lim + lim_tol
                for t in range(n)
            ]
        b_chp, b_flare = _project_biogas_b_min(
            b_chp, biogas, dt, g_target_end, b_exp_cap, need_imp_shave
        )
    else:
        b_flare = _reconstruct_causal_flare(b_chp, biogas, dt)

    return b_chp, b_flare


def _build_period_caps(
    base_import_kw: Sequence[float],
    unconstrained_import_kw: Sequence[float],
    scale: float,
    billing_period_steps: int | None,
) -> list[float]:
    n = len(base_import_kw)
    if billing_period_steps is None:
        ref_peak = max(max(base_import_kw), max(unconstrained_import_kw))
        return [scale * ref_peak] * n

    caps: list[float] = [0.0] * n
    for start in range(0, n, billing_period_steps):
        end = min(n, start + billing_period_steps)
        p_base = max(base_import_kw[start:end])
        p_unc = max(unconstrained_import_kw[start:end])
        cap_val = scale * max(p_base, p_unc)
        for t in range(start, end):
            caps[t] = cap_val
    return caps


def _run_flexible_dispatch(
    inp: _SimulationInput,
    base_eval: _ScheduleEvaluation,
) -> _ScheduleEvaluation:
    """Run coupled flexible pump + biogas CHP optimization with exact baseline dominance."""
    q_served_flex, v_end_max = _compute_max_servable_water(inp)
    res = inp.reservoir
    same_service = abs(
        math.fsum(q_served_flex) - math.fsum(base_eval.water_served_m3_per_h)
    ) <= _scaled_tol(max(1.0, math.fsum(inp.water_demand_m3_per_h)))

    # Fair terminal reservoir volume: never drain below baseline's ending volume
    v_end_base = base_eval.reservoir_volume_m3[-1]
    v_target_end = min(res.v_init_m3, v_end_base, v_end_max)
    v_target_end = max(res.v_min_effective_m3, v_target_end)

    # Fair terminal gasometer volume: never cheat by burning initial gasometer stock
    if inp.biogas is not None:
        g_end_base = base_eval.gasometer_volume_nm3[-1]
        g_target_end = min(inp.biogas.g_init_nm3, g_end_base)
        g_target_end = max(inp.biogas.g_min_nm3, g_target_end)
    else:
        g_target_end = 0.0

    def _feasibility_metrics(
        ev: _ScheduleEvaluation,
    ) -> tuple[float, int, float, float]:
        imp_excess = 0.0
        if inp.grid_import_limit_kw is not None:
            lim = inp.grid_import_limit_kw
            lim_tol = _scaled_tol(max(lim, 1.0))
            imp_excess = math.fsum(
                (g - lim) * inp.step_hours
                for g in ev.grid_import_kw
                if g > lim + lim_tol
            )
        q_min_val = inp.pump.q_min_m3_per_h
        q_min_viol = 0
        if q_min_val > 0.0:
            q_tol = _scaled_tol(q_min_val)
            for q_val in ev.pump_flow_m3_per_h:
                if 1e-12 < q_val < q_min_val - q_tol:
                    q_min_viol += 1
        v_end_tol = _scaled_tol(max(res.capacity_m3, 1.0))
        v_term_def = (
            v_target_end - ev.reservoir_volume_m3[-1]
            if ev.reservoir_volume_m3[-1] < v_target_end - v_end_tol
            else 0.0
        )
        g_term_def = 0.0
        if inp.biogas is not None:
            g_end_tol = _scaled_tol(max(inp.biogas.gasometer_capacity_nm3, 1.0))
            if ev.gasometer_volume_nm3[-1] < g_target_end - g_end_tol:
                g_term_def = g_target_end - ev.gasometer_volume_nm3[-1]
        return (imp_excess, q_min_viol, ev.unmet_water_m3, v_term_def + g_term_def)

    def _try_candidate(
        q_cand: list[float],
        bc_cand: list[float],
        bf_cand: list[float],
        current_best: _ScheduleEvaluation,
    ) -> _ScheduleEvaluation:
        cand = _evaluate_schedule(inp, q_cand, q_served_flex, bc_cand, bf_cand)
        c_imp, c_qviol, c_unmet, c_term = _feasibility_metrics(cand)
        b_imp, b_qviol, b_unmet, b_term = _feasibility_metrics(current_best)

        # Lexicographic priority:
        # 1. grid_import_limit_kw excess
        if c_imp < b_imp - 1e-9:
            return cand
        if c_imp > b_imp + 1e-9:
            return current_best
        # 2. q_min_m3_per_h discrete violations
        if c_qviol < b_qviol:
            return cand
        if c_qviol > b_qviol:
            return current_best
        # 3. Unmet water demand
        if c_unmet < b_unmet - 1e-9:
            return cand
        if c_unmet > b_unmet + 1e-9:
            return current_best
        # 4. Terminal reservoir & gasometer stock fairness (never liquidate initial stock)
        if c_term < b_term - 1e-9:
            return cand
        if c_term > b_term + 1e-9:
            return current_best
        # 5. Exact total cost (energy + demand charge)
        if cand.total_cost_eur < current_best.total_cost_eur - 1e-12:
            return cand
        # 6. Tie-breakers: lower flaring, then lower peak grid import
        if abs(cand.total_cost_eur - current_best.total_cost_eur) <= 1e-12:
            if cand.biogas_flared_nm3 < current_best.biogas_flared_nm3 - 1e-9:
                return cand
            if cand.peak_grid_import_kw < current_best.peak_grid_import_kw - 1e-9:
                return cand
        return current_best

    # Initialize best schedule from baseline whenever water service matches
    if same_service:
        best_eval = base_eval
        cur_q = list(base_eval.pump_flow_m3_per_h)
        cur_bc = list(base_eval.biogas_chp_nm3_per_h)
        cur_bf = list(base_eval.biogas_flared_nm3_per_h)
    else:
        # Shortage scenario where flexible foresight serves strictly more water than baseline
        cur_bc = list(base_eval.biogas_chp_nm3_per_h)
        cur_bf = list(base_eval.biogas_flared_nm3_per_h)
        cur_q = _optimize_pumping_pass(
            inp,
            q_served_flex,
            v_target_end,
            base_eval.chp_elec_kw,
            base_eval.pump_flow_m3_per_h,
        )
        best_eval = _evaluate_schedule(inp, cur_q, q_served_flex, cur_bc, cur_bf)

    # Phase 1: Unconstrained energy-cost alternating co-dispatch (Pump <-> Biogas CHP)
    rounds = 2 if inp.biogas is not None else 1
    q_work = list(cur_q)
    bc_work = list(cur_bc)
    bf_work = list(cur_bf)
    chp_elec_work = list(best_eval.chp_elec_kw)
    pump_elec_work = list(best_eval.pump_elec_kw)
    unconstrained_eval = best_eval

    for _ in range(rounds):
        q_new = _optimize_pumping_pass(
            inp,
            q_served_flex,
            v_target_end,
            chp_elec_work,
            base_eval.pump_flow_m3_per_h,
        )
        q_work = q_new
        pump_elec_work = [_pump_power_fast(q_val, inp.pump) for q_val in q_work]

        if inp.biogas is not None:
            bc_new, bf_new = _optimize_biogas_pass(
                inp,
                pump_elec_work,
                g_target_end,
            )
            bc_work, bf_work = bc_new, bf_new
            elec_yield = inp.biogas.elec_kwh_per_nm3
            chp_elec_work = [b_val * elec_yield for b_val in bc_work]

        unconstrained_eval = _evaluate_schedule(
            inp, q_work, q_served_flex, bc_work, bf_work
        )
        best_eval = _try_candidate(q_work, bc_work, bf_work, best_eval)

    # Also test biogas-only optimization on top of baseline pumping (guarantees biogas-only gains)
    if inp.biogas is not None and same_service:
        bc_base_p, bf_base_p = _optimize_biogas_pass(
            inp,
            base_eval.pump_elec_kw,
            g_target_end,
        )
        best_eval = _try_candidate(
            list(base_eval.pump_flow_m3_per_h),
            bc_base_p,
            bf_base_p,
            best_eval,
        )

    # Phase 2: Joint peak-demand shaving sweep when demand_charge_eur_per_kw > 0
    if inp.demand_charge_eur_per_kw > 0.0:
        unconstrained_imp = unconstrained_eval.grid_import_kw
        max_price = max(abs(p) for p in inp.import_price_eur_per_kwh)
        cap_penalty = max(
            inp.demand_charge_eur_per_kw / inp.step_hours + 2.0 * max_price + 10.0,
            1e3,
        )

        # Build candidate peak-cap profiles covering both peak shaving below baseline
        # and energy-vs-demand-charge tradeoffs between baseline and unconstrained peaks.
        cap_profiles: list[list[float]] = []
        if inp.billing_period_steps is None:
            p_base = base_eval.peak_grid_import_kw
            p_unc = unconstrained_eval.peak_grid_import_kw
            p_lo = min(p_base, p_unc)
            p_hi = max(p_base, p_unc)
            if p_hi > 0.0:
                n_steps = inp.horizon_steps
                cap_scalars: list[float] = []
                if p_lo > 0.0:
                    for frac in (0.35, 0.55, 0.72, 0.85, 0.94, 1.0):
                        cap_scalars.append(frac * p_lo)
                if p_hi > p_lo + 1e-9:
                    for alpha in (0.2, 0.4, 0.6, 0.8):
                        cap_scalars.append(p_lo + alpha * (p_hi - p_lo))
                for val in cap_scalars:
                    cap_profiles.append([val] * n_steps)
        else:
            for frac in (0.5, 0.7, 0.85, 0.95, 1.0):
                cap_profiles.append(
                    _build_period_caps(
                        base_eval.grid_import_kw,
                        unconstrained_imp,
                        frac,
                        inp.billing_period_steps,
                    )
                )

        best_cap_val: float | None = None
        for caps in cap_profiles:
            chp_cur = list(best_eval.chp_elec_kw)
            q_cap = _optimize_pumping_pass(
                inp,
                q_served_flex,
                v_target_end,
                chp_cur,
                base_eval.pump_flow_m3_per_h,
                import_cap_per_step=caps,
                cap_penalty_per_kwh=cap_penalty,
            )
            if inp.biogas is not None:
                p_cap_elec = [_pump_power_fast(qv, inp.pump) for qv in q_cap]
                bc_cap, bf_cap = _optimize_biogas_pass(
                    inp,
                    p_cap_elec,
                    g_target_end,
                    import_cap_per_step=caps,
                    cap_penalty_per_kwh=cap_penalty,
                )
                elec_yield = inp.biogas.elec_kwh_per_nm3
                chp_cap_elec = [bv * elec_yield for bv in bc_cap]
                # One coupled pump + biogas refinement with the peak-shaving cap
                q_cap2 = _optimize_pumping_pass(
                    inp,
                    q_served_flex,
                    v_target_end,
                    chp_cap_elec,
                    base_eval.pump_flow_m3_per_h,
                    import_cap_per_step=caps,
                    cap_penalty_per_kwh=cap_penalty,
                )
                p_cap2_elec = [_pump_power_fast(qv, inp.pump) for qv in q_cap2]
                bc_cap2, bf_cap2 = _optimize_biogas_pass(
                    inp,
                    p_cap2_elec,
                    g_target_end,
                    import_cap_per_step=caps,
                    cap_penalty_per_kwh=cap_penalty,
                )
                prev_cost = best_eval.total_cost_eur
                best_eval = _try_candidate(q_cap, bc_cap, bf_cap, best_eval)
                best_eval = _try_candidate(q_cap2, bc_cap2, bf_cap2, best_eval)
                if (
                    best_eval.total_cost_eur < prev_cost - 1e-12
                    and inp.billing_period_steps is None
                ):
                    best_cap_val = caps[0]
            else:
                prev_cost = best_eval.total_cost_eur
                best_eval = _try_candidate(q_cap, bc_work, bf_work, best_eval)
                if (
                    best_eval.total_cost_eur < prev_cost - 1e-12
                    and inp.billing_period_steps is None
                ):
                    best_cap_val = caps[0]

        # Fine local refinement around the winning single-horizon peak cap
        if (
            inp.billing_period_steps is None
            and best_cap_val is not None
            and best_cap_val > 0.0
        ):
            n_steps = inp.horizon_steps
            for mult in (0.92, 0.96, 1.04, 1.08):
                fine_caps = [best_cap_val * mult] * n_steps
                q_fine = _optimize_pumping_pass(
                    inp,
                    q_served_flex,
                    v_target_end,
                    best_eval.chp_elec_kw,
                    base_eval.pump_flow_m3_per_h,
                    import_cap_per_step=fine_caps,
                    cap_penalty_per_kwh=cap_penalty,
                )
                if inp.biogas is not None:
                    p_fine_elec = [_pump_power_fast(qv, inp.pump) for qv in q_fine]
                    bc_fine, bf_fine = _optimize_biogas_pass(
                        inp,
                        p_fine_elec,
                        g_target_end,
                        import_cap_per_step=fine_caps,
                        cap_penalty_per_kwh=cap_penalty,
                    )
                    best_eval = _try_candidate(q_fine, bc_fine, bf_fine, best_eval)
                else:
                    best_eval = _try_candidate(q_fine, bc_work, bf_work, best_eval)

    return best_eval


# ---------------------------------------------------------------------------
# Output serialization & public simulation entry point
# ---------------------------------------------------------------------------
def _serialize_evaluation(
    ev: _ScheduleEvaluation,
    inp: _SimulationInput,
) -> dict[str, Any]:
    return {
        "timeseries": {
            "pump_flow_m3_per_h": ev.pump_flow_m3_per_h,
            "water_served_m3_per_h": ev.water_served_m3_per_h,
            "unmet_water_m3_per_h": ev.unmet_water_m3_per_h,
            "reservoir_volume_m3": ev.reservoir_volume_m3,
            "pump_head_m": ev.pump_head_m,
            "pump_efficiency": ev.pump_efficiency,
            "pump_elec_kw": ev.pump_elec_kw,
            "aux_elec_kw": list(inp.aux_load_kw),
            "pv_kw": list(inp.pv_generation_kw),
            "pv_curtailed_kw": ev.pv_curtailed_kw,
            "chp_elec_kw": ev.chp_elec_kw,
            "chp_th_kw": ev.chp_th_kw,
            "biogas_chp_nm3_per_h": ev.biogas_chp_nm3_per_h,
            "biogas_flared_nm3_per_h": ev.biogas_flared_nm3_per_h,
            "gasometer_volume_nm3": ev.gasometer_volume_nm3,
            "grid_import_kw": ev.grid_import_kw,
            "grid_export_kw": ev.grid_export_kw,
        },
        "summary": {
            "energy_cost_eur": ev.energy_cost_eur,
            "demand_charge_eur": ev.demand_charge_eur,
            "total_cost_eur": ev.total_cost_eur,
            "total_water_demand_m3": ev.total_water_demand_m3,
            "total_water_served_m3": ev.total_water_served_m3,
            "total_water_pumped_m3": ev.total_water_pumped_m3,
            "unmet_water_m3": ev.unmet_water_m3,
            "reservoir_start_m3": ev.reservoir_volume_m3[0],
            "reservoir_end_m3": ev.reservoir_volume_m3[-1],
            "reservoir_min_observed_m3": ev.reservoir_min_observed_m3,
            "reservoir_max_observed_m3": ev.reservoir_max_observed_m3,
            "pump_elec_kwh": ev.pump_elec_kwh,
            "aux_elec_kwh": ev.aux_elec_kwh,
            "total_elec_load_kwh": ev.total_elec_load_kwh,
            "specific_energy_kwh_per_m3": ev.specific_energy_kwh_per_m3,
            "pv_total_kwh": ev.pv_total_kwh,
            "pv_curtailed_kwh": ev.pv_curtailed_kwh,
            "pv_self_consumed_kwh": ev.pv_self_consumed_kwh,
            "chp_elec_kwh": ev.chp_elec_kwh,
            "chp_th_kwh": ev.chp_th_kwh,
            "biogas_inflow_nm3": ev.biogas_inflow_nm3,
            "biogas_chp_nm3": ev.biogas_chp_nm3,
            "biogas_flared_nm3": ev.biogas_flared_nm3,
            "gasometer_start_nm3": ev.gasometer_volume_nm3[0],
            "gasometer_end_nm3": ev.gasometer_volume_nm3[-1],
            "biogas_self_sufficiency_ratio": ev.biogas_self_sufficiency_ratio,
            "grid_import_kwh": ev.grid_import_kwh,
            "grid_export_kwh": ev.grid_export_kwh,
            "peak_grid_import_kw": ev.peak_grid_import_kw,
            "co2_emissions_kg": ev.co2_emissions_kg,
            "max_elec_balance_error_kw": ev.max_elec_balance_error_kw,
            "reservoir_conservation_error_m3": ev.reservoir_conservation_error_m3,
            "biogas_conservation_error_nm3": ev.biogas_conservation_error_nm3,
        },
    }


def simulate_water_pumping_flexibility(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate baseline vs flexible water/WWTP pumping, reservoir & biogas CHP dispatch.

    Args:
        payload: Input configuration dictionary containing ``step_hours``,
            ``water_demand_m3_per_h``, ``electricity_price_eur_per_kwh``,
            ``pump``, ``reservoir``, and optional ``export_price_eur_per_kwh``,
            ``pv_generation_kw``, ``aux_load_kw``, ``grid_emission_factor_kg_per_kwh``,
            ``demand_charge_eur_per_kw``, ``billing_period_steps``,
            ``allow_grid_export``, ``grid_import_limit_kw``,
            ``grid_export_limit_kw``, and ``biogas``.

    Returns:
        Dictionary with ``baseline``, ``flexible``, ``kpis``, and metadata.
    """
    inp = _parse_simulation_input(payload)

    # 1. Baseline dispatch
    q_base, q_served_base = _run_baseline_pumping(inp)
    pump_elec_base = [_pump_power_fast(qv, inp.pump) for qv in q_base]
    bc_base, bf_base = _run_baseline_biogas(inp, pump_elec_base)
    base_eval = _evaluate_schedule(inp, q_base, q_served_base, bc_base, bf_base)

    # 2. Flexible dispatch
    flex_eval = _run_flexible_dispatch(inp, base_eval)

    # 3. Baseline-delta KPIs
    cost_savings = base_eval.total_cost_eur - flex_eval.total_cost_eur
    cost_savings_pct = (
        100.0 * cost_savings / abs(base_eval.total_cost_eur)
        if abs(base_eval.total_cost_eur) > 1e-12
        else 0.0
    )
    peak_reduction = base_eval.peak_grid_import_kw - flex_eval.peak_grid_import_kw
    peak_reduction_pct = (
        100.0 * peak_reduction / base_eval.peak_grid_import_kw
        if base_eval.peak_grid_import_kw > 1e-12
        else 0.0
    )

    fire_tol = _scaled_tol(inp.reservoir.capacity_m3)
    fire_reserve_respected = (
        base_eval.reservoir_min_observed_m3
        >= inp.reservoir.v_min_effective_m3 - fire_tol
        and flex_eval.reservoir_min_observed_m3
        >= inp.reservoir.v_min_effective_m3 - fire_tol
    )
    cost_tol = _scaled_tol(
        max(abs(base_eval.total_cost_eur), abs(flex_eval.total_cost_eur), 1.0)
    )
    cost_dominant = flex_eval.total_cost_eur <= base_eval.total_cost_eur + cost_tol

    return {
        "step_hours": inp.step_hours,
        "horizon_steps": inp.horizon_steps,
        "v_min_effective_m3": inp.reservoir.v_min_effective_m3,
        "biogas_enabled": inp.biogas is not None,
        "baseline": _serialize_evaluation(base_eval, inp),
        "flexible": _serialize_evaluation(flex_eval, inp),
        "kpis": {
            "baseline_total_cost_eur": base_eval.total_cost_eur,
            "flexible_total_cost_eur": flex_eval.total_cost_eur,
            "cost_savings_eur": cost_savings,
            "cost_savings_pct": cost_savings_pct,
            "energy_cost_savings_eur": base_eval.energy_cost_eur
            - flex_eval.energy_cost_eur,
            "demand_charge_savings_eur": (
                base_eval.demand_charge_eur - flex_eval.demand_charge_eur
            ),
            "baseline_pump_elec_kwh": base_eval.pump_elec_kwh,
            "flexible_pump_elec_kwh": flex_eval.pump_elec_kwh,
            "pump_elec_delta_kwh": flex_eval.pump_elec_kwh - base_eval.pump_elec_kwh,
            "baseline_grid_import_kwh": base_eval.grid_import_kwh,
            "flexible_grid_import_kwh": flex_eval.grid_import_kwh,
            "grid_import_reduction_kwh": base_eval.grid_import_kwh
            - flex_eval.grid_import_kwh,
            "baseline_specific_energy_kwh_per_m3": base_eval.specific_energy_kwh_per_m3,
            "flexible_specific_energy_kwh_per_m3": flex_eval.specific_energy_kwh_per_m3,
            "specific_energy_delta_kwh_per_m3": (
                flex_eval.specific_energy_kwh_per_m3
                - base_eval.specific_energy_kwh_per_m3
            ),
            "baseline_peak_import_kw": base_eval.peak_grid_import_kw,
            "flexible_peak_import_kw": flex_eval.peak_grid_import_kw,
            "peak_demand_reduction_kw": peak_reduction,
            "peak_demand_reduction_pct": peak_reduction_pct,
            "baseline_biogas_self_sufficiency_ratio": base_eval.biogas_self_sufficiency_ratio,
            "flexible_biogas_self_sufficiency_ratio": flex_eval.biogas_self_sufficiency_ratio,
            "biogas_self_sufficiency_delta": (
                flex_eval.biogas_self_sufficiency_ratio
                - base_eval.biogas_self_sufficiency_ratio
            ),
            "baseline_biogas_flared_nm3": base_eval.biogas_flared_nm3,
            "flexible_biogas_flared_nm3": flex_eval.biogas_flared_nm3,
            "flared_biogas_reduction_nm3": (
                base_eval.biogas_flared_nm3 - flex_eval.biogas_flared_nm3
            ),
            "baseline_co2_emissions_kg": base_eval.co2_emissions_kg,
            "flexible_co2_emissions_kg": flex_eval.co2_emissions_kg,
            "co2_reduction_kg": base_eval.co2_emissions_kg - flex_eval.co2_emissions_kg,
            "fire_reserve_respected": fire_reserve_respected,
            "cost_dominant": cost_dominant,
        },
    }
