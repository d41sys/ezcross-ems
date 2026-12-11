"""Micro-CHP/fuel-cell and residential HEMS bi-level Stackelberg aggregator engine.

Pure calculation module (stdlib-only, dict in / dict out, zero DB/network/I/O
side effects, ``math.fsum`` for every summation).

Models a two-level Stackelberg dynamic-pricing game between a flexibility
aggregator (Leader) and a community of heterogeneous residential Home Energy
Management Systems (Followers) equipped with shiftable/elastic loads and
optional micro-CHP / PEM or SOFC fuel-cell co-generation units:

* **Follower best-response** (:func:`solve_hems_follower_response`):
  Solves each household's strictly convex quadratic discomfort + electricity
  bill minimization subject to horizon energy conservation and box bounds via
  exact :math:`O(T \\log T)` bounded quadratic water-filling, together with
  exact KKT micro-CHP co-generation dispatch (heat-led or economic power-led
  with thermal credit, optional heat dump, and optional quadratic ramp wear).
* **Leader Stackelberg equilibrium** (:func:`solve_stackelberg_aggregator_game`):
  Maximizes aggregator net profit (or community social welfare) over dynamic
  retail prices subject to per-step price bounds and a consumer-protection
  average-price cap, accounting for the exact piecewise-affine follower
  best-response map, wholesale EPEX spot costs, and quadratic feeder
  congestion. Produces a baseline-delta community scorecard against a flat
  tariff including Peak-to-Average Ratio (PAR) reduction, fuel/CO2 balance,
  and individual rationality under bill-cap protection.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level fallback constants (NL / EU residential defaults)
# ---------------------------------------------------------------------------
_DEFAULT_TIMESTEP_HOURS = 1.0
_DEFAULT_DISCOMFORT_WEIGHT = 0.15  # EUR / (kW * kWh)
_DEFAULT_CONGESTION_WEIGHT = 0.01  # EUR / (kW * kWh)
_DEFAULT_P_MIN_EUR_PER_KWH = 0.05
_DEFAULT_P_MAX_EUR_PER_KWH = 0.60
_DEFAULT_FUEL_PRICE_EUR_PER_KWH = 0.095  # natural gas LHV
_DEFAULT_FUEL_CO2_KG_PER_KWH = 0.202  # kgCO2 / kWh_fuel (natural gas LHV)
_DEFAULT_GRID_CO2_KG_PER_KWH = 0.389  # kgCO2 / kWh_e (NL grid)
_DEFAULT_BOILER_EFFICIENCY = 0.92
_EPS = 1e-12
_BOUND_TOL = 1e-10

_CHP_PRESETS: dict[str, dict[str, float]] = {
    "pem": {
        "eta_e": 0.37,
        "eta_th": 0.50,
        "min_electric_kw": 0.2,
        "max_electric_kw": 1.5,
        "om_cost_eur_per_kwh_e": 0.015,
        "modulation_cost_eur_per_kw2h": 0.04,
    },
    "sofc": {
        "eta_e": 0.55,
        "eta_th": 0.30,
        "min_electric_kw": 0.5,
        "max_electric_kw": 1.5,
        "om_cost_eur_per_kwh_e": 0.020,
        "modulation_cost_eur_per_kw2h": 0.08,
    },
    "stirling": {
        "eta_e": 0.15,
        "eta_th": 0.77,
        "min_electric_kw": 0.2,
        "max_electric_kw": 1.0,
        "om_cost_eur_per_kwh_e": 0.012,
        "modulation_cost_eur_per_kw2h": 0.03,
    },
    "ice": {
        "eta_e": 0.28,
        "eta_th": 0.60,
        "min_electric_kw": 0.5,
        "max_electric_kw": 3.0,
        "om_cost_eur_per_kwh_e": 0.018,
        "modulation_cost_eur_per_kw2h": 0.035,
    },
    "custom": {
        "eta_e": 0.35,
        "eta_th": 0.50,
        "min_electric_kw": 0.0,
        "max_electric_kw": 1.5,
        "om_cost_eur_per_kwh_e": 0.015,
        "modulation_cost_eur_per_kw2h": 0.04,
    },
}


# ---------------------------------------------------------------------------
# Internal validated data structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _CHPSpec:
    technology: str
    dispatch_mode: str  # "power_led" | "heat_led"
    eta_e: float
    eta_th: float
    min_electric_kw: float
    max_electric_kw: float
    nominal_electric_kw: float
    fuel_price_eur_per_kwh: float
    om_cost_eur_per_kwh_e: float
    modulation_cost_eur_per_kw2h: float
    ramp_cost_eur_per_kw2: float
    ramp_limit_kw_per_h: float | None
    startup_cost_eur: float
    boiler_efficiency: float
    fuel_co2_kg_per_kwh: float
    thermal_demand_kw: tuple[float, ...]
    allow_heat_dump: bool


@dataclass(frozen=True)
class _FollowerSpec:
    household_id: str
    preferred_demand_kw: tuple[float, ...]
    min_demand_kw: tuple[float, ...]
    max_demand_kw: tuple[float, ...]
    discomfort_weight: tuple[float, ...]
    target_energy_kwh: float
    enforce_energy_conservation: bool
    baseload_kw: tuple[float, ...]
    pv_generation_kw: tuple[float, ...]
    timestep_hours: float
    grid_co2_kg_per_kwh: float
    chp: _CHPSpec | None


@dataclass(frozen=True)
class _DemandSolution:
    demand_kw: list[float]
    lagrange_multiplier: float
    active_free: list[int]
    active_lower: list[int]
    active_upper: list[int]
    kkt_residual: float
    energy_balance_error_kwh: float


@dataclass(frozen=True)
class _CHPSolution:
    electric_kw: list[float]
    thermal_kw: list[float]
    heat_utilized_kw: list[float]
    heat_dumped_kw: list[float]
    aux_boiler_thermal_kw: list[float]
    chp_fuel_kwh: float
    aux_boiler_fuel_kwh: float
    chp_fuel_cost_eur: float
    aux_boiler_fuel_cost_eur: float
    chp_om_cost_eur: float
    chp_modulation_cost_eur: float
    chp_ramp_cost_eur: float
    chp_startup_cost_eur: float
    chp_startup_events: int
    total_chp_and_heat_cost_eur: float
    co2_fuel_kg: float
    kkt_residual: float
    free_indices: list[int]


@dataclass(frozen=True)
class _FollowerEval:
    spec: _FollowerSpec
    demand: _DemandSolution
    chp: _CHPSolution
    net_grid_import_kw: list[float]
    electricity_bill_eur: float
    discomfort_cost_eur: float
    total_objective_eur: float
    total_cost_with_startup_eur: float
    co2_grid_kg: float
    co2_total_kg: float
    max_kkt_residual: float


# ---------------------------------------------------------------------------
# Validation & parsing helpers
# ---------------------------------------------------------------------------
def _as_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_float_sequence(
    value: Any,
    length: int,
    name: str,
    default: float | None = None,
) -> tuple[float, ...]:
    if value is None:
        if default is None:
            raise ValueError(f"{name} is required")
        return (default,) * length
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _as_finite_float(value, name)
        return (scalar,) * length
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of floats or a scalar")
    if len(value) != length:
        raise ValueError(f"{name} must have length {length}, got {len(value)}")
    return tuple(_as_finite_float(v, f"{name}[{idx}]") for idx, v in enumerate(value))


def _parse_chp_spec(
    raw: Any,
    horizon: int,
) -> _CHPSpec | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("chp must be a mapping or None")
    technology = str(raw.get("technology", "pem")).lower()
    if technology not in _CHP_PRESETS:
        raise ValueError(
            f"Unsupported chp technology {technology!r}; "
            f"expected one of {sorted(_CHP_PRESETS)}"
        )
    preset = _CHP_PRESETS[technology]
    dispatch_mode = str(raw.get("dispatch_mode", "power_led")).lower()
    if dispatch_mode not in ("power_led", "heat_led"):
        raise ValueError(
            f"Unsupported chp dispatch_mode {dispatch_mode!r}; "
            "expected 'power_led' or 'heat_led'"
        )

    eta_e = _as_finite_float(raw.get("eta_e", preset["eta_e"]), "chp.eta_e")
    eta_th = _as_finite_float(raw.get("eta_th", preset["eta_th"]), "chp.eta_th")
    if not (0.0 < eta_e < 1.0):
        raise ValueError(f"chp.eta_e must be in (0, 1), got {eta_e}")
    if not (0.0 <= eta_th < 1.0):
        raise ValueError(f"chp.eta_th must be in [0, 1), got {eta_th}")
    if eta_e + eta_th > 1.0 + 1e-9:
        raise ValueError(
            f"chp.eta_e + chp.eta_th must be <= 1.0, got {eta_e + eta_th:.6f}"
        )

    min_kw = _as_finite_float(
        raw.get("min_electric_kw", preset["min_electric_kw"]), "chp.min_electric_kw"
    )
    max_kw = _as_finite_float(
        raw.get("max_electric_kw", preset["max_electric_kw"]), "chp.max_electric_kw"
    )
    if min_kw < 0.0:
        raise ValueError(f"chp.min_electric_kw must be >= 0, got {min_kw}")
    if max_kw < min_kw:
        raise ValueError(
            f"chp.max_electric_kw ({max_kw}) must be >= chp.min_electric_kw ({min_kw})"
        )

    nom_raw = raw.get("nominal_electric_kw")
    nominal_kw = (
        min_kw
        if nom_raw is None
        else _as_finite_float(nom_raw, "chp.nominal_electric_kw")
    )
    if nominal_kw < 0.0:
        raise ValueError(f"chp.nominal_electric_kw must be >= 0, got {nominal_kw}")

    fuel_price = _as_finite_float(
        raw.get("fuel_price_eur_per_kwh", _DEFAULT_FUEL_PRICE_EUR_PER_KWH),
        "chp.fuel_price_eur_per_kwh",
    )
    if fuel_price < 0.0:
        raise ValueError(f"chp.fuel_price_eur_per_kwh must be >= 0, got {fuel_price}")

    om_cost = _as_finite_float(
        raw.get("om_cost_eur_per_kwh_e", preset["om_cost_eur_per_kwh_e"]),
        "chp.om_cost_eur_per_kwh_e",
    )
    if om_cost < 0.0:
        raise ValueError(f"chp.om_cost_eur_per_kwh_e must be >= 0, got {om_cost}")

    mod_cost = _as_finite_float(
        raw.get("modulation_cost_eur_per_kw2h", preset["modulation_cost_eur_per_kw2h"]),
        "chp.modulation_cost_eur_per_kw2h",
    )
    if mod_cost <= 0.0:
        raise ValueError(
            f"chp.modulation_cost_eur_per_kw2h must be > 0, got {mod_cost}"
        )

    ramp_cost = _as_finite_float(
        raw.get("ramp_cost_eur_per_kw2", 0.0), "chp.ramp_cost_eur_per_kw2"
    )
    if ramp_cost < 0.0:
        raise ValueError(f"chp.ramp_cost_eur_per_kw2 must be >= 0, got {ramp_cost}")

    ramp_lim_raw = raw.get("ramp_limit_kw_per_h")
    ramp_limit: float | None = None
    if ramp_lim_raw is not None:
        ramp_limit = _as_finite_float(ramp_lim_raw, "chp.ramp_limit_kw_per_h")
        if ramp_limit < 0.0:
            raise ValueError(f"chp.ramp_limit_kw_per_h must be >= 0, got {ramp_limit}")

    startup_cost = _as_finite_float(
        raw.get("startup_cost_eur", 0.0), "chp.startup_cost_eur"
    )
    if startup_cost < 0.0:
        raise ValueError(f"chp.startup_cost_eur must be >= 0, got {startup_cost}")

    boiler_eff = _as_finite_float(
        raw.get("boiler_efficiency", _DEFAULT_BOILER_EFFICIENCY),
        "chp.boiler_efficiency",
    )
    if not (0.0 < boiler_eff <= 1.0):
        raise ValueError(f"chp.boiler_efficiency must be in (0, 1], got {boiler_eff}")

    fuel_co2 = _as_finite_float(
        raw.get("fuel_co2_kg_per_kwh", _DEFAULT_FUEL_CO2_KG_PER_KWH),
        "chp.fuel_co2_kg_per_kwh",
    )
    if fuel_co2 < 0.0:
        raise ValueError(f"chp.fuel_co2_kg_per_kwh must be >= 0, got {fuel_co2}")

    thermal_demand = _as_float_sequence(
        raw.get("thermal_demand_kw", 0.0), horizon, "chp.thermal_demand_kw"
    )
    for idx, h in enumerate(thermal_demand):
        if h < 0.0:
            raise ValueError(f"chp.thermal_demand_kw[{idx}] must be >= 0, got {h}")

    allow_heat_dump = raw.get("allow_heat_dump", True)
    if not isinstance(allow_heat_dump, bool):
        raise ValueError(
            f"chp.allow_heat_dump must be a bool, got {type(allow_heat_dump).__name__}"
        )

    return _CHPSpec(
        technology=technology,
        dispatch_mode=dispatch_mode,
        eta_e=eta_e,
        eta_th=eta_th,
        min_electric_kw=min_kw,
        max_electric_kw=max_kw,
        nominal_electric_kw=nominal_kw,
        fuel_price_eur_per_kwh=fuel_price,
        om_cost_eur_per_kwh_e=om_cost,
        modulation_cost_eur_per_kw2h=mod_cost,
        ramp_cost_eur_per_kw2=ramp_cost,
        ramp_limit_kw_per_h=ramp_limit,
        startup_cost_eur=startup_cost,
        boiler_efficiency=boiler_eff,
        fuel_co2_kg_per_kwh=fuel_co2,
        thermal_demand_kw=thermal_demand,
        allow_heat_dump=allow_heat_dump,
    )


def _parse_follower_spec(
    raw: Mapping[str, Any],
    horizon: int,
    timestep_hours: float,
    default_grid_co2: float,
    default_id: str,
) -> _FollowerSpec:
    household_id = str(raw.get("household_id", default_id))
    preferred = _as_float_sequence(
        raw.get("preferred_demand_kw"), horizon, f"{household_id}.preferred_demand_kw"
    )
    min_demand = _as_float_sequence(
        raw.get("min_demand_kw", 0.0), horizon, f"{household_id}.min_demand_kw"
    )
    if raw.get("max_demand_kw") is None:
        max_demand = tuple(
            max(2.0 * d, min_demand[i], 1.0) for i, d in enumerate(preferred)
        )
    else:
        max_demand = _as_float_sequence(
            raw.get("max_demand_kw"), horizon, f"{household_id}.max_demand_kw"
        )
    for t in range(horizon):
        if max_demand[t] < min_demand[t] - _EPS:
            raise ValueError(
                f"{household_id}: max_demand_kw[{t}] ({max_demand[t]}) "
                f"< min_demand_kw[{t}] ({min_demand[t]})"
            )
    # Snap tiny floating tolerances so min <= max strictly
    max_demand = tuple(max(min_demand[t], max_demand[t]) for t in range(horizon))

    discomfort = _as_float_sequence(
        raw.get("discomfort_weight", _DEFAULT_DISCOMFORT_WEIGHT),
        horizon,
        f"{household_id}.discomfort_weight",
    )
    for t, alpha in enumerate(discomfort):
        if alpha <= 0.0:
            raise ValueError(
                f"{household_id}.discomfort_weight[{t}] must be > 0, got {alpha}"
            )

    raw_conserve = raw.get("enforce_energy_conservation", True)
    if not isinstance(raw_conserve, bool):
        raise ValueError(
            f"{household_id}.enforce_energy_conservation must be a bool, "
            f"got {type(raw_conserve).__name__}"
        )
    enforce_conservation = raw_conserve
    min_energy = math.fsum(min_demand) * timestep_hours
    max_energy = math.fsum(max_demand) * timestep_hours
    raw_target = raw.get("target_energy_kwh")
    if raw_target is None:
        pref_energy = math.fsum(preferred) * timestep_hours
        target_energy = min(max(pref_energy, min_energy), max_energy)
    else:
        target_energy = _as_finite_float(
            raw_target, f"{household_id}.target_energy_kwh"
        )
        if enforce_conservation and (
            target_energy < min_energy - 1e-9 or target_energy > max_energy + 1e-9
        ):
            raise ValueError(
                f"{household_id}: target_energy_kwh ({target_energy:.6f}) outside "
                f"feasible range [{min_energy:.6f}, {max_energy:.6f}]"
            )
        if enforce_conservation:
            target_energy = min(max(target_energy, min_energy), max_energy)

    baseload = _as_float_sequence(
        raw.get("baseload_kw", 0.0), horizon, f"{household_id}.baseload_kw"
    )
    pv_gen = _as_float_sequence(
        raw.get("pv_generation_kw", 0.0), horizon, f"{household_id}.pv_generation_kw"
    )
    for t, pv in enumerate(pv_gen):
        if pv < 0.0:
            raise ValueError(f"{household_id}.pv_generation_kw[{t}] must be >= 0")

    grid_co2 = _as_finite_float(
        raw.get("grid_co2_kg_per_kwh", default_grid_co2),
        f"{household_id}.grid_co2_kg_per_kwh",
    )
    if grid_co2 < 0.0:
        raise ValueError(f"{household_id}.grid_co2_kg_per_kwh must be >= 0")

    chp = _parse_chp_spec(raw.get("chp"), horizon)

    return _FollowerSpec(
        household_id=household_id,
        preferred_demand_kw=preferred,
        min_demand_kw=min_demand,
        max_demand_kw=max_demand,
        discomfort_weight=discomfort,
        target_energy_kwh=target_energy,
        enforce_energy_conservation=enforce_conservation,
        baseload_kw=baseload,
        pv_generation_kw=pv_gen,
        timestep_hours=timestep_hours,
        grid_co2_kg_per_kwh=grid_co2,
        chp=chp,
    )


# ---------------------------------------------------------------------------
# Exact O(T log T) bounded quadratic water-filling solver
# ---------------------------------------------------------------------------
def _waterfill_bounded_quadratic(
    preferred: Sequence[float],
    prices: Sequence[float],
    alphas: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
    target_sum: float,
) -> tuple[list[float], float]:
    """Solve ``min sum_t [0.5 * alpha_t * (d_t - ref_t)^2 + p_t * d_t]``
    subject to ``lower_t <= d_t <= upper_t`` and ``sum_t d_t == target_sum``
    in exact :math:`O(T \\log T)` time via breakpoint sorting.

    Returns ``(d_star, lambda_star)`` where
    ``d_star[t] = clip(ref[t] - (p[t] + lambda_star) / alpha[t], lower[t], upper[t])``.
    """
    n = len(preferred)
    sum_low = math.fsum(lower)
    sum_high = math.fsum(upper)

    if target_sum <= sum_low + 1e-14:
        lam_high = max(
            alphas[t] * (preferred[t] - lower[t]) - prices[t] for t in range(n)
        )
        return [lower[t] for t in range(n)], lam_high

    if target_sum >= sum_high - 1e-14:
        lam_low = min(
            alphas[t] * (preferred[t] - upper[t]) - prices[t] for t in range(n)
        )
        return [upper[t] for t in range(n)], lam_low

    # Build 2*T breakpoint events:
    # For lam <= lam_low_t:  d_t = upper_t  (slope 0)
    # For lam_low_t < lam < lam_high_t: d_t = ref_t - (p_t + lam)/alpha_t (slope -1/alpha_t)
    # For lam >= lam_high_t: d_t = lower_t  (slope 0)
    events: list[tuple[float, float]] = []
    for t in range(n):
        if upper[t] <= lower[t] + 1e-15:
            continue
        inv_a = 1.0 / alphas[t]
        lam_low_t = alphas[t] * (preferred[t] - upper[t]) - prices[t]
        lam_high_t = alphas[t] * (preferred[t] - lower[t]) - prices[t]
        events.append((lam_low_t, inv_a))
        events.append((lam_high_t, -inv_a))

    events.sort(key=lambda item: item[0])

    # Sweep from left (all at upper bound) to right (all at lower bound)
    cur_val = sum_high
    neg_slope = 0.0  # -dS/dlam >= 0
    lam_star: float | None = None
    bracket_low = events[0][0]
    bracket_high = events[-1][0]

    idx = 0
    m = len(events)
    while idx < m:
        bp = events[idx][0]
        # Aggregate all events at the exact same breakpoint
        delta_slope = 0.0
        while idx < m and events[idx][0] == bp:
            delta_slope += events[idx][1]
            idx += 1
        neg_slope = max(0.0, neg_slope + delta_slope)
        if idx >= m:
            lam_star = bp
            bracket_low = bp
            bracket_high = bp
            break
        next_bp = events[idx][0]
        next_val = cur_val - neg_slope * (next_bp - bp)
        if next_val <= target_sum + 1e-14:
            bracket_low = bp
            bracket_high = next_bp
            if neg_slope > 0.0:
                lam_star = bp + (cur_val - target_sum) / neg_slope
            else:
                lam_star = bp
            break
        cur_val = next_val

    if lam_star is None:
        lam_star = events[-1][0]

    # Exact refinement using math.fsum on the bracket midpoint's active set
    # to eliminate any cumulative floating-point drift across the sweep.
    mid = 0.5 * (bracket_low + bracket_high)
    fixed_terms: list[float] = []
    free_const_terms: list[float] = []
    free_inv_alpha: list[float] = []
    for t in range(n):
        if upper[t] <= lower[t] + 1e-15:
            fixed_terms.append(lower[t])
            continue
        val_mid = preferred[t] - (prices[t] + mid) / alphas[t]
        if val_mid <= lower[t]:
            fixed_terms.append(lower[t])
        elif val_mid >= upper[t]:
            fixed_terms.append(upper[t])
        else:
            inv_a = 1.0 / alphas[t]
            free_const_terms.append(preferred[t] - prices[t] * inv_a)
            free_inv_alpha.append(inv_a)

    denom = math.fsum(free_inv_alpha)
    if denom > 0.0:
        lam_refined = (
            math.fsum(fixed_terms) + math.fsum(free_const_terms) - target_sum
        ) / denom
        # Accept refinement if it stays consistent with the bracket
        if bracket_low - 1e-10 <= lam_refined <= bracket_high + 1e-10:
            lam_star = lam_refined

    # One final Newton/secant safeguard if near-coincident breakpoints shifted an active slot
    for _ in range(3):
        d_try: list[float] = []
        free_inv: list[float] = []
        for t in range(n):
            raw = preferred[t] - (prices[t] + lam_star) / alphas[t]
            if raw <= lower[t]:
                d_try.append(lower[t])
            elif raw >= upper[t]:
                d_try.append(upper[t])
            else:
                d_try.append(raw)
                free_inv.append(1.0 / alphas[t])
        residual = math.fsum(d_try) - target_sum
        if abs(residual) <= 1e-14:
            return d_try, lam_star
        slope = math.fsum(free_inv)
        if slope <= 0.0:
            break
        lam_star += residual / slope

    d_final = [
        min(max(preferred[t] - (prices[t] + lam_star) / alphas[t], lower[t]), upper[t])
        for t in range(n)
    ]
    return d_final, lam_star


def _solve_follower_demand(
    spec: _FollowerSpec,
    prices: Sequence[float],
) -> _DemandSolution:
    n = len(prices)
    dt = spec.timestep_hours
    if spec.enforce_energy_conservation:
        target_sum = spec.target_energy_kwh / dt
        d_star, lam = _waterfill_bounded_quadratic(
            spec.preferred_demand_kw,
            prices,
            spec.discomfort_weight,
            spec.min_demand_kw,
            spec.max_demand_kw,
            target_sum,
        )
    else:
        lam = 0.0
        d_star = [
            min(
                max(
                    spec.preferred_demand_kw[t] - prices[t] / spec.discomfort_weight[t],
                    spec.min_demand_kw[t],
                ),
                spec.max_demand_kw[t],
            )
            for t in range(n)
        ]

    active_free: list[int] = []
    active_lower: list[int] = []
    active_upper: list[int] = []
    max_res = 0.0

    for t in range(n):
        lo = spec.min_demand_kw[t]
        hi = spec.max_demand_kw[t]
        d_t = d_star[t]
        # Bound violation
        if d_t < lo:
            max_res = max(max_res, lo - d_t)
        if d_t > hi:
            max_res = max(max_res, d_t - hi)

        grad_t = (
            spec.discomfort_weight[t] * (d_t - spec.preferred_demand_kw[t])
            + prices[t]
            + lam
        )
        at_lo = d_t <= lo + _BOUND_TOL
        at_hi = d_t >= hi - _BOUND_TOL
        if at_lo and at_hi:
            active_lower.append(t)
            active_upper.append(t)
            # Fixed slot: mu_minus - mu_plus = grad_t always feasible
        elif at_lo:
            active_lower.append(t)
            # Need grad_t >= 0 (so mu_minus = grad_t >= 0)
            if grad_t < 0.0:
                max_res = max(max_res, -grad_t)
        elif at_hi:
            active_upper.append(t)
            # Need grad_t <= 0 (so mu_plus = -grad_t >= 0)
            if grad_t > 0.0:
                max_res = max(max_res, grad_t)
        else:
            active_free.append(t)
            max_res = max(max_res, abs(grad_t))

    energy_err = 0.0
    if spec.enforce_energy_conservation:
        energy_err = abs(math.fsum(d_star) * dt - spec.target_energy_kwh)
        max_res = max(max_res, energy_err)

    return _DemandSolution(
        demand_kw=d_star,
        lagrange_multiplier=lam,
        active_free=active_free,
        active_lower=active_lower,
        active_upper=active_upper,
        kkt_residual=max_res,
        energy_balance_error_kwh=energy_err,
    )


# ---------------------------------------------------------------------------
# Exact linear-algebra helpers (stdlib-only)
# ---------------------------------------------------------------------------
def _solve_tridiagonal(
    lower_diag: Sequence[float],
    main_diag: Sequence[float],
    upper_diag: Sequence[float],
    rhs: Sequence[float],
) -> list[float]:
    """Solve an SPD tridiagonal linear system in :math:`O(n)` via Thomas algorithm."""
    n = len(main_diag)
    if n == 0:
        return []
    if n == 1:
        return [rhs[0] / main_diag[0]]

    c_prime = [0.0] * n
    d_prime = [0.0] * n

    b0 = main_diag[0]
    c_prime[0] = upper_diag[0] / b0
    d_prime[0] = rhs[0] / b0

    for i in range(1, n):
        denom = main_diag[i] - lower_diag[i - 1] * c_prime[i - 1]
        if i < n - 1:
            c_prime[i] = upper_diag[i] / denom
        d_prime[i] = (rhs[i] - lower_diag[i - 1] * d_prime[i - 1]) / denom

    x = [0.0] * n
    x[n - 1] = d_prime[n - 1]
    for i in range(n - 2, -1, -1):
        x[i] = d_prime[i] - c_prime[i] * x[i + 1]
    return x


def _solve_linear_system(
    a: list[list[float]], b: Sequence[float]
) -> list[float] | None:
    """Solve dense ``A x = b`` via Gaussian elimination with partial pivoting."""
    n = len(b)
    if n == 0:
        return []
    mat = [row[:] + [b[i]] for i, row in enumerate(a)]

    for col in range(n):
        pivot_row = col
        pivot_val = abs(mat[col][col])
        for row in range(col + 1, n):
            val = abs(mat[row][col])
            if val > pivot_val:
                pivot_val = val
                pivot_row = row
        if pivot_val < 1e-15:
            return None
        if pivot_row != col:
            mat[col], mat[pivot_row] = mat[pivot_row], mat[col]

        piv = mat[col][col]
        row_col = mat[col]
        for row in range(col + 1, n):
            factor = mat[row][col] / piv
            if factor == 0.0:
                continue
            target = mat[row]
            target[col] = 0.0
            for k in range(col + 1, n + 1):
                target[k] -= factor * row_col[k]

    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        terms = [mat[i][k] * x[k] for k in range(i + 1, n)]
        x[i] = (mat[i][n] - math.fsum(terms)) / mat[i][i]
    return x


# ---------------------------------------------------------------------------
# Micro-CHP / Fuel-Cell exact KKT dispatcher
# ---------------------------------------------------------------------------
def _solve_chp_with_ramp(
    chp: _CHPSpec,
    prices: Sequence[float],
    dt: float,
    c_net: float,
    c_gen: float,
    c_credit: float,
    g_th_caps: Sequence[float],
    g_upper: Sequence[float],
) -> tuple[list[float], list[int]]:
    """Solve strictly convex quadratic power-led CHP dispatch with quadratic ramp
    cost ``sum_{t>=1} 0.5 * rho * (g_t - g_{t-1})^2`` via exact active-set
    tridiagonal solves.
    """
    n = len(prices)
    gamma = chp.modulation_cost_eur_per_kw2h
    rho = chp.ramp_cost_eur_per_kw2
    g_min = chp.min_electric_kw
    g_nom = chp.nominal_electric_kw
    allow_dump = chp.allow_heat_dump

    # Regime codes per timestep:
    # 0 = pinned at g_min
    # 1 = free below thermal kink (linear cost c_net)
    # 2 = pinned at g_th_cap (only when allow_dump and g_min < g_th_cap < g_upper[t])
    # 3 = free above thermal kink (linear cost c_gen)
    # 4 = pinned at g_upper[t]
    def _has_interior_kink(t: int) -> bool:
        return allow_dump and (g_min + 1e-12 < g_th_caps[t] < g_upper[t] - 1e-12)

    # Initialize from zero-ramp exact solution
    g = [0.0] * n
    regimes = [1] * n
    for t in range(n):
        hi = g_upper[t]
        if hi <= g_min + 1e-15:
            g[t] = g_min
            regimes[t] = 0
            continue
        if _has_interior_kink(t):
            g1 = g_nom + (prices[t] - c_net) / gamma
            g2 = g_nom + (prices[t] - c_gen) / gamma
            cap = g_th_caps[t]
            raw = min(max(cap, g2), g1)
            val = min(max(raw, g_min), hi)
            g[t] = val
            if val <= g_min + 1e-12:
                regimes[t] = 0
            elif val >= hi - 1e-12:
                regimes[t] = 4
            elif abs(val - cap) <= 1e-12:
                regimes[t] = 2
            elif val < cap:
                regimes[t] = 1
            else:
                regimes[t] = 3
        else:
            slope_cost = (
                c_gen if (allow_dump and g_min >= g_th_caps[t] - 1e-12) else c_net
            )
            val = min(max(g_nom + (prices[t] - slope_cost) / gamma, g_min), hi)
            g[t] = val
            if val <= g_min + 1e-12:
                regimes[t] = 0
            elif val >= hi - 1e-12:
                regimes[t] = 4
            else:
                regimes[t] = 3 if (allow_dump and g_min >= g_th_caps[t] - 1e-12) else 1

    # Coordinate descent warm-start for monotone fast regime identification
    for _ in range(12):
        max_move = 0.0
        for t in range(n):
            hi = g_upper[t]
            if hi <= g_min + 1e-15:
                continue
            coeff = gamma * dt
            rhs = (gamma * g_nom + prices[t]) * dt
            if t > 0:
                coeff += rho
                rhs += rho * g[t - 1]
            if t < n - 1:
                coeff += rho
                rhs += rho * g[t + 1]
            if _has_interior_kink(t):
                g1 = (rhs - c_net * dt) / coeff
                g2 = (rhs - c_gen * dt) / coeff
                new_val = min(max(min(max(g_th_caps[t], g2), g1), g_min), hi)
            else:
                slope_cost = (
                    c_gen if (allow_dump and g_min >= g_th_caps[t] - 1e-12) else c_net
                )
                new_val = min(max((rhs - slope_cost * dt) / coeff, g_min), hi)
            move = abs(new_val - g[t])
            if move > max_move:
                max_move = move
            g[t] = new_val
        if max_move < 1e-12:
            break

    # Classify regimes from warm start and run exact tridiagonal active-set polish
    for t in range(n):
        hi = g_upper[t]
        if hi <= g_min + 1e-15 or g[t] <= g_min + 1e-11:
            regimes[t] = 0
            g[t] = g_min
        elif g[t] >= hi - 1e-11:
            regimes[t] = 4
            g[t] = hi
        elif _has_interior_kink(t) and abs(g[t] - g_th_caps[t]) <= 1e-11:
            regimes[t] = 2
            g[t] = g_th_caps[t]
        elif _has_interior_kink(t) and g[t] > g_th_caps[t]:
            regimes[t] = 3
        elif allow_dump and g_min >= g_th_caps[t] - 1e-12:
            regimes[t] = 3
        else:
            regimes[t] = 1

    for _ in range(4 * n + 20):
        # Solve exact tridiagonal sub-blocks of contiguous free slots
        idx = 0
        while idx < n:
            if regimes[idx] not in (1, 3):
                idx += 1
                continue
            start = idx
            while idx < n and regimes[idx] in (1, 3):
                idx += 1
            end = idx  # contiguous free block [start, end)
            m = end - start
            main_d = [0.0] * m
            low_d = [-rho] * (m - 1)
            up_d = [-rho] * (m - 1)
            rhs_vec = [0.0] * m
            for k in range(m):
                t = start + k
                diag = gamma * dt
                lin_cost = c_net if regimes[t] == 1 else c_gen
                rhs_val = (gamma * g_nom + prices[t] - lin_cost) * dt
                if t > 0:
                    diag += rho
                    if k == 0:
                        rhs_val += rho * g[t - 1]
                if t < n - 1:
                    diag += rho
                    if k == m - 1:
                        rhs_val += rho * g[t + 1]
                main_d[k] = diag
                rhs_vec[k] = rhs_val
            sol = _solve_tridiagonal(low_d, main_d, up_d, rhs_vec)
            for k in range(m):
                g[start + k] = sol[k]

        # Check feasibility of free slots and optimality of pinned slots
        changed = False
        for t in range(n):
            hi = g_upper[t]
            if hi <= g_min + 1e-15:
                g[t] = g_min
                regimes[t] = 0
                continue
            if regimes[t] in (1, 3):
                if g[t] < g_min - 1e-12:
                    g[t] = g_min
                    regimes[t] = 0
                    changed = True
                elif g[t] > hi + 1e-12:
                    g[t] = hi
                    regimes[t] = 4
                    changed = True
                elif _has_interior_kink(t):
                    cap = g_th_caps[t]
                    if regimes[t] == 1 and g[t] > cap + 1e-12:
                        g[t] = cap
                        regimes[t] = 2
                        changed = True
                    elif regimes[t] == 3 and g[t] < cap - 1e-12:
                        g[t] = cap
                        regimes[t] = 2
                        changed = True
        if changed:
            continue

        # Check KKT subdifferential at pinned slots
        worst_idx = -1
        worst_viol = 1e-12
        next_regime = -1
        for t in range(n):
            hi = g_upper[t]
            if hi <= g_min + 1e-15 or regimes[t] in (1, 3):
                continue
            # Smooth derivative of modulation + ramp - price*g
            base_grad = (gamma * (g[t] - g_nom) - prices[t]) * dt
            if t > 0:
                base_grad += rho * (g[t] - g[t - 1])
            if t < n - 1:
                base_grad += rho * (g[t] - g[t + 1])

            if regimes[t] == 0:
                slope_right = (
                    c_gen if (allow_dump and g_min >= g_th_caps[t] - 1e-12) else c_net
                )
                right_deriv = base_grad + slope_right * dt
                if -right_deriv > worst_viol:
                    worst_viol = -right_deriv
                    worst_idx = t
                    next_regime = (
                        3 if (allow_dump and g_min >= g_th_caps[t] - 1e-12) else 1
                    )
            elif regimes[t] == 4:
                slope_left = (
                    c_gen if (allow_dump and hi > g_th_caps[t] + 1e-12) else c_net
                )
                left_deriv = base_grad + slope_left * dt
                if left_deriv > worst_viol:
                    worst_viol = left_deriv
                    worst_idx = t
                    next_regime = 3 if (allow_dump and hi > g_th_caps[t] + 1e-12) else 1
            elif regimes[t] == 2:
                left_deriv = base_grad + c_net * dt
                right_deriv = base_grad + c_gen * dt
                if left_deriv > worst_viol:
                    worst_viol = left_deriv
                    worst_idx = t
                    next_regime = 1
                elif -right_deriv > worst_viol:
                    worst_viol = -right_deriv
                    worst_idx = t
                    next_regime = 3

        if worst_idx < 0:
            break
        regimes[worst_idx] = next_regime

    free_indices = [t for t in range(n) if regimes[t] in (1, 3)]
    return g, free_indices


def _solve_follower_chp(
    chp: _CHPSpec | None,
    prices: Sequence[float],
    dt: float,
) -> _CHPSolution:
    n = len(prices)
    if chp is None:
        zeros = [0.0] * n
        return _CHPSolution(
            electric_kw=zeros,
            thermal_kw=zeros[:],
            heat_utilized_kw=zeros[:],
            heat_dumped_kw=zeros[:],
            aux_boiler_thermal_kw=zeros[:],
            chp_fuel_kwh=0.0,
            aux_boiler_fuel_kwh=0.0,
            chp_fuel_cost_eur=0.0,
            aux_boiler_fuel_cost_eur=0.0,
            chp_om_cost_eur=0.0,
            chp_modulation_cost_eur=0.0,
            chp_ramp_cost_eur=0.0,
            chp_startup_cost_eur=0.0,
            chp_startup_events=0,
            total_chp_and_heat_cost_eur=0.0,
            co2_fuel_kg=0.0,
            kkt_residual=0.0,
            free_indices=[],
        )

    hpr = chp.eta_th / chp.eta_e  # heat-to-power ratio
    if chp.dispatch_mode == "heat_led":
        g_th_caps = [
            (chp.thermal_demand_kw[t] / hpr) if hpr > 0.0 else 0.0 for t in range(n)
        ]
    else:
        g_th_caps = [
            (chp.thermal_demand_kw[t] / hpr) if hpr > 0.0 else chp.max_electric_kw
            for t in range(n)
        ]
    c_gen = chp.fuel_price_eur_per_kwh / chp.eta_e + chp.om_cost_eur_per_kwh_e
    c_credit = (hpr / chp.boiler_efficiency) * chp.fuel_price_eur_per_kwh
    c_net = c_gen - c_credit
    gamma = chp.modulation_cost_eur_per_kw2h
    rho = chp.ramp_cost_eur_per_kw2
    g_min = chp.min_electric_kw
    g_max = chp.max_electric_kw
    g_nom = chp.nominal_electric_kw

    free_indices: list[int] = []
    kkt_res = 0.0

    if chp.dispatch_mode == "heat_led":
        g_star = [0.0] * n
        for t in range(n):
            target = min(max(g_th_caps[t], g_min), g_max)
            if t > 0 and chp.ramp_limit_kw_per_h is not None:
                max_step = chp.ramp_limit_kw_per_h * dt
                target = min(
                    max(target, g_star[t - 1] - max_step), g_star[t - 1] + max_step
                )
                target = min(max(target, g_min), g_max)
            g_star[t] = target
        # Heat-led dispatch is thermal-tracking (price-inelastic), KKT residual = 0
        free_indices = []
        kkt_res = 0.0
    else:
        # Economic power-led dispatch
        g_upper = [
            (g_max if chp.allow_heat_dump else max(g_min, min(g_max, g_th_caps[t])))
            for t in range(n)
        ]

        if rho > 0.0 and n > 1:
            g_star, free_indices = _solve_chp_with_ramp(
                chp, prices, dt, c_net, c_gen, c_credit, g_th_caps, g_upper
            )
        else:
            g_star = [0.0] * n
            for t in range(n):
                hi = g_upper[t]
                if hi <= g_min + 1e-15:
                    g_star[t] = g_min
                    continue
                if chp.allow_heat_dump and (g_min < g_th_caps[t] < hi):
                    g1 = g_nom + (prices[t] - c_net) / gamma
                    g2 = g_nom + (prices[t] - c_gen) / gamma
                    raw = min(max(g_th_caps[t], g2), g1)
                    val = min(max(raw, g_min), hi)
                    g_star[t] = val
                    if (
                        val > g_min + _BOUND_TOL
                        and val < hi - _BOUND_TOL
                        and abs(val - g_th_caps[t]) > _BOUND_TOL
                    ):
                        free_indices.append(t)
                else:
                    slope_cost = (
                        c_gen
                        if (chp.allow_heat_dump and g_min >= g_th_caps[t] - 1e-12)
                        else c_net
                    )
                    val = min(max(g_nom + (prices[t] - slope_cost) / gamma, g_min), hi)
                    g_star[t] = val
                    if val > g_min + _BOUND_TOL and val < hi - _BOUND_TOL:
                        free_indices.append(t)

        # Compute exact subdifferential KKT residual for power-led CHP
        for t in range(n):
            hi = g_upper[t]
            gt = g_star[t]
            if gt < g_min:
                kkt_res = max(kkt_res, g_min - gt)
            if gt > hi:
                kkt_res = max(kkt_res, gt - hi)
            base_grad = (gamma * (gt - g_nom) - prices[t]) * dt
            if rho > 0.0:
                if t > 0:
                    base_grad += rho * (gt - g_star[t - 1])
                if t < n - 1:
                    base_grad += rho * (gt - g_star[t + 1])

            # Subdifferential interval [sub_lo, sub_hi] of fuel+OM+heat term
            if chp.allow_heat_dump:
                cap = g_th_caps[t]
                if gt < cap - _BOUND_TOL:
                    sub_lo = c_net * dt
                    sub_hi = c_net * dt
                elif gt > cap + _BOUND_TOL:
                    sub_lo = c_gen * dt
                    sub_hi = c_gen * dt
                else:
                    sub_lo = c_net * dt
                    sub_hi = c_gen * dt
            else:
                sub_lo = c_net * dt
                sub_hi = c_net * dt

            tot_lo = base_grad + sub_lo
            tot_hi = base_grad + sub_hi
            at_lo = gt <= g_min + _BOUND_TOL
            at_hi = gt >= hi - _BOUND_TOL
            if at_lo and at_hi:
                viol = 0.0
            elif at_lo:
                # Normal cone adds (-inf, 0], so need tot_hi >= 0
                viol = max(0.0, -tot_hi)
            elif at_hi:
                # Normal cone adds [0, +inf), so need tot_lo <= 0
                viol = max(0.0, tot_lo)
            else:
                # Need 0 in [tot_lo, tot_hi]
                if tot_lo > 0.0:
                    viol = tot_lo
                elif tot_hi < 0.0:
                    viol = -tot_hi
                else:
                    viol = 0.0
            kkt_res = max(kkt_res, viol)

    # Energy, thermal, cost & emission accounting
    thermal_kw = [g_star[t] * hpr for t in range(n)]
    heat_utilized_kw = [min(thermal_kw[t], chp.thermal_demand_kw[t]) for t in range(n)]
    heat_dumped_kw = [
        max(0.0, thermal_kw[t] - chp.thermal_demand_kw[t]) for t in range(n)
    ]
    aux_boiler_thermal_kw = [
        max(0.0, chp.thermal_demand_kw[t] - thermal_kw[t]) for t in range(n)
    ]

    chp_elec_kwh = math.fsum(g_star) * dt
    chp_fuel_kwh = chp_elec_kwh / chp.eta_e
    aux_boiler_fuel_kwh = math.fsum(aux_boiler_thermal_kw) * dt / chp.boiler_efficiency

    chp_fuel_cost = chp_fuel_kwh * chp.fuel_price_eur_per_kwh
    aux_boiler_fuel_cost = aux_boiler_fuel_kwh * chp.fuel_price_eur_per_kwh
    chp_om_cost = chp_elec_kwh * chp.om_cost_eur_per_kwh_e
    chp_mod_cost = (
        0.5 * gamma * dt * math.fsum((g_star[t] - g_nom) ** 2 for t in range(n))
    )
    chp_ramp_cost = (
        0.5 * rho * math.fsum((g_star[t] - g_star[t - 1]) ** 2 for t in range(1, n))
        if (rho > 0.0 and n > 1)
        else 0.0
    )

    startup_events = 0
    prev_on = False
    for gt in g_star:
        is_on = gt > 1e-9
        if is_on and not prev_on:
            startup_events += 1
        prev_on = is_on
    startup_cost_total = startup_events * chp.startup_cost_eur

    total_chp_and_heat_cost = math.fsum(
        [
            chp_fuel_cost,
            aux_boiler_fuel_cost,
            chp_om_cost,
            chp_mod_cost,
            chp_ramp_cost,
        ]
    )
    co2_fuel = (chp_fuel_kwh + aux_boiler_fuel_kwh) * chp.fuel_co2_kg_per_kwh

    return _CHPSolution(
        electric_kw=g_star,
        thermal_kw=thermal_kw,
        heat_utilized_kw=heat_utilized_kw,
        heat_dumped_kw=heat_dumped_kw,
        aux_boiler_thermal_kw=aux_boiler_thermal_kw,
        chp_fuel_kwh=chp_fuel_kwh,
        aux_boiler_fuel_kwh=aux_boiler_fuel_kwh,
        chp_fuel_cost_eur=chp_fuel_cost,
        aux_boiler_fuel_cost_eur=aux_boiler_fuel_cost,
        chp_om_cost_eur=chp_om_cost,
        chp_modulation_cost_eur=chp_mod_cost,
        chp_ramp_cost_eur=chp_ramp_cost,
        chp_startup_cost_eur=startup_cost_total,
        chp_startup_events=startup_events,
        total_chp_and_heat_cost_eur=total_chp_and_heat_cost,
        co2_fuel_kg=co2_fuel,
        kkt_residual=kkt_res,
        free_indices=free_indices,
    )


def _evaluate_follower(
    spec: _FollowerSpec,
    prices: Sequence[float],
) -> _FollowerEval:
    n = len(prices)
    dt = spec.timestep_hours
    demand_sol = _solve_follower_demand(spec, prices)
    chp_sol = _solve_follower_chp(spec.chp, prices, dt)

    net_import = [
        demand_sol.demand_kw[t]
        + spec.baseload_kw[t]
        - spec.pv_generation_kw[t]
        - chp_sol.electric_kw[t]
        for t in range(n)
    ]

    bill = math.fsum(prices[t] * net_import[t] for t in range(n)) * dt
    discomfort = (
        0.5
        * dt
        * math.fsum(
            spec.discomfort_weight[t]
            * (demand_sol.demand_kw[t] - spec.preferred_demand_kw[t]) ** 2
            for t in range(n)
        )
    )
    total_obj = math.fsum([bill, discomfort, chp_sol.total_chp_and_heat_cost_eur])
    total_with_startup = total_obj + chp_sol.chp_startup_cost_eur

    co2_grid = math.fsum(net_import) * dt * spec.grid_co2_kg_per_kwh
    co2_total = co2_grid + chp_sol.co2_fuel_kg
    max_kkt = max(demand_sol.kkt_residual, chp_sol.kkt_residual)

    return _FollowerEval(
        spec=spec,
        demand=demand_sol,
        chp=chp_sol,
        net_grid_import_kw=net_import,
        electricity_bill_eur=bill,
        discomfort_cost_eur=discomfort,
        total_objective_eur=total_obj,
        total_cost_with_startup_eur=total_with_startup,
        co2_grid_kg=co2_grid,
        co2_total_kg=co2_total,
        max_kkt_residual=max_kkt,
    )


def _follower_eval_to_dict(ev: _FollowerEval) -> dict[str, Any]:
    dt = ev.spec.timestep_hours
    total_shiftable_kwh = math.fsum(ev.demand.demand_kw) * dt
    return {
        "household_id": ev.spec.household_id,
        "timestep_hours": dt,
        "shiftable_demand_kw": list(ev.demand.demand_kw),
        "net_grid_import_kw": list(ev.net_grid_import_kw),
        "chp_electric_kw": list(ev.chp.electric_kw),
        "chp_thermal_kw": list(ev.chp.thermal_kw),
        "chp_heat_utilized_kw": list(ev.chp.heat_utilized_kw),
        "chp_heat_dumped_kw": list(ev.chp.heat_dumped_kw),
        "aux_boiler_thermal_kw": list(ev.chp.aux_boiler_thermal_kw),
        "chp_fuel_kwh": ev.chp.chp_fuel_kwh,
        "aux_boiler_fuel_kwh": ev.chp.aux_boiler_fuel_kwh,
        "total_fuel_kwh": ev.chp.chp_fuel_kwh + ev.chp.aux_boiler_fuel_kwh,
        "electricity_bill_eur": ev.electricity_bill_eur,
        "discomfort_cost_eur": ev.discomfort_cost_eur,
        "chp_fuel_cost_eur": ev.chp.chp_fuel_cost_eur,
        "aux_boiler_fuel_cost_eur": ev.chp.aux_boiler_fuel_cost_eur,
        "chp_om_cost_eur": ev.chp.chp_om_cost_eur,
        "chp_modulation_cost_eur": ev.chp.chp_modulation_cost_eur,
        "chp_ramp_cost_eur": ev.chp.chp_ramp_cost_eur,
        "chp_startup_cost_eur": ev.chp.chp_startup_cost_eur,
        "chp_startup_events": ev.chp.chp_startup_events,
        "total_chp_and_heat_cost_eur": ev.chp.total_chp_and_heat_cost_eur,
        "total_objective_eur": ev.total_objective_eur,
        "total_cost_with_startup_eur": ev.total_cost_with_startup_eur,
        "co2_grid_kg": ev.co2_grid_kg,
        "co2_fuel_kg": ev.chp.co2_fuel_kg,
        "co2_total_kg": ev.co2_total_kg,
        "total_shiftable_energy_kwh": total_shiftable_kwh,
        "target_energy_kwh": ev.spec.target_energy_kwh,
        "energy_balance_error_kwh": ev.demand.energy_balance_error_kwh,
        "lagrange_multiplier_eur_per_kwh": ev.demand.lagrange_multiplier,
        "demand_kkt_residual": ev.demand.kkt_residual,
        "chp_kkt_residual": ev.chp.kkt_residual,
        "max_kkt_residual": ev.max_kkt_residual,
        "active_lower_bounds": list(ev.demand.active_lower),
        "active_upper_bounds": list(ev.demand.active_upper),
    }


# ---------------------------------------------------------------------------
# Public API 1: Follower Best-Response
# ---------------------------------------------------------------------------
def solve_hems_follower_response(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Solve a residential HEMS follower's exact KKT best-response to retail prices.

    Args:
        payload: Dict containing ``prices_eur_per_kwh`` (EUR/kWh),
            ``preferred_demand_kw`` (kW), optional ``min_demand_kw`` /
            ``max_demand_kw`` (kW), ``discomfort_weight`` (EUR/(kW*kWh)),
            ``target_energy_kwh`` (kWh), ``enforce_energy_conservation`` (bool),
            ``baseload_kw`` (kW), ``pv_generation_kw`` (kW), ``timestep_hours`` (h),
            ``grid_co2_kg_per_kwh`` (kgCO2/kWh), and optional ``chp`` dict for a
            PEM/SOFC/Stirling/ICE micro-CHP unit.

    Returns:
        Dict with optimal shiftable demand, micro-CHP electric/thermal dispatch,
        net grid import, bills, discomfort & fuel costs, CO2 balance, Lagrange
        multiplier, and exact ``max_kkt_residual``.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")
    raw_prices = payload.get("prices_eur_per_kwh")
    if isinstance(raw_prices, (str, bytes)) or not isinstance(raw_prices, Sequence):
        raise ValueError("prices_eur_per_kwh must be a non-empty sequence of floats")
    horizon = len(raw_prices)
    if horizon == 0:
        raise ValueError("prices_eur_per_kwh must be non-empty")
    prices = _as_float_sequence(raw_prices, horizon, "prices_eur_per_kwh")

    dt = _as_finite_float(
        payload.get("timestep_hours", _DEFAULT_TIMESTEP_HOURS), "timestep_hours"
    )
    if dt <= 0.0:
        raise ValueError(f"timestep_hours must be > 0, got {dt}")

    grid_co2 = _as_finite_float(
        payload.get("grid_co2_kg_per_kwh", _DEFAULT_GRID_CO2_KG_PER_KWH),
        "grid_co2_kg_per_kwh",
    )
    if grid_co2 < 0.0:
        raise ValueError(f"grid_co2_kg_per_kwh must be >= 0, got {grid_co2}")

    spec = _parse_follower_spec(payload, horizon, dt, grid_co2, "household_1")
    ev = _evaluate_follower(spec, prices)
    return _follower_eval_to_dict(ev)


# ---------------------------------------------------------------------------
# Bi-level Stackelberg Leader Solver internals
# ---------------------------------------------------------------------------
def _project_capped_box(
    x: Sequence[float],
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
) -> list[float]:
    """Exact Euclidean projection onto ``{p : p_min <= p <= p_max, sum(p) <= sum_max}``."""
    n = len(x)
    clipped = [min(max(x[t], p_min[t]), p_max[t]) for t in range(n)]
    if sum_max is None or math.fsum(clipped) <= sum_max + 1e-14:
        return clipped
    # Minimize 0.5 * sum (p_t - x_t)^2 s.t. p_min <= p <= p_max, sum(p) == sum_max
    ones = [1.0] * n
    zeros = [0.0] * n
    proj, _ = _waterfill_bounded_quadratic(x, zeros, ones, p_min, p_max, sum_max)
    return proj


def _apply_follower_jacobian(
    evals: Sequence[_FollowerEval],
    v: Sequence[float],
) -> list[float]:
    """Compute ``J(p) @ v`` in :math:`O(N T)` where ``J(p) = dQ/dp <= 0``."""
    n = len(v)
    out = [0.0] * n
    for ev in evals:
        spec = ev.spec
        # Shiftable demand Jacobian
        free = ev.demand.active_free
        if free:
            if spec.enforce_energy_conservation:
                inv_a = [1.0 / spec.discomfort_weight[t] for t in free]
                s_inv = math.fsum(inv_a)
                dot_av = math.fsum(inv_a[k] * v[free[k]] for k in range(len(free)))
                avg_v = dot_av / s_inv
                for k, t in enumerate(free):
                    out[t] += -inv_a[k] * (v[t] - avg_v)
            else:
                for t in free:
                    out[t] += -v[t] / spec.discomfort_weight[t]

        # Power-led micro-CHP Jacobian (enters net load with minus sign)
        chp = spec.chp
        if chp is not None and chp.dispatch_mode == "power_led" and ev.chp.free_indices:
            gamma = chp.modulation_cost_eur_per_kw2h
            rho = chp.ramp_cost_eur_per_kw2
            dt = spec.timestep_hours
            if rho <= 0.0 or n == 1:
                inv_g = 1.0 / gamma
                for t in ev.chp.free_indices:
                    out[t] -= inv_g * v[t]
            else:
                free_set = set(ev.chp.free_indices)
                idx = 0
                while idx < n:
                    if idx not in free_set:
                        idx += 1
                        continue
                    start = idx
                    while idx < n and idx in free_set:
                        idx += 1
                    end = idx
                    m = end - start
                    main_d = [
                        gamma * dt
                        + (rho if (start + k) > 0 else 0.0)
                        + (rho if (start + k) < n - 1 else 0.0)
                        for k in range(m)
                    ]
                    off_d = [-rho] * (m - 1)
                    rhs = [dt * v[start + k] for k in range(m)]
                    dg = _solve_tridiagonal(off_d, main_d, off_d, rhs)
                    for k in range(m):
                        out[start + k] -= dg[k]
    return out


def _build_jacobian_matrix(evals: Sequence[_FollowerEval], n: int) -> list[list[float]]:
    """Build exact symmetric negative-semidefinite ``J(p) = dQ/dp`` (``n x n``)."""
    j_mat = [[0.0] * n for _ in range(n)]
    for ev in evals:
        spec = ev.spec
        free = ev.demand.active_free
        if free:
            if spec.enforce_energy_conservation:
                inv_a = [1.0 / spec.discomfort_weight[t] for t in free]
                s_inv = math.fsum(inv_a)
                inv_s = 1.0 / s_inv
                for k_i, t_i in enumerate(free):
                    ai = inv_a[k_i]
                    j_mat[t_i][t_i] -= ai
                    row_i = j_mat[t_i]
                    scale = ai * inv_s
                    for k_j, t_j in enumerate(free):
                        row_i[t_j] += scale * inv_a[k_j]
            else:
                for t in free:
                    j_mat[t][t] -= 1.0 / spec.discomfort_weight[t]

        chp = spec.chp
        if chp is not None and chp.dispatch_mode == "power_led" and ev.chp.free_indices:
            gamma = chp.modulation_cost_eur_per_kw2h
            rho = chp.ramp_cost_eur_per_kw2
            dt = spec.timestep_hours
            if rho <= 0.0 or n == 1:
                inv_g = 1.0 / gamma
                for t in ev.chp.free_indices:
                    j_mat[t][t] -= inv_g
            else:
                free_set = set(ev.chp.free_indices)
                idx = 0
                while idx < n:
                    if idx not in free_set:
                        idx += 1
                        continue
                    start = idx
                    while idx < n and idx in free_set:
                        idx += 1
                    end = idx
                    m = end - start
                    main_d = [
                        gamma * dt
                        + (rho if (start + k) > 0 else 0.0)
                        + (rho if (start + k) < n - 1 else 0.0)
                        for k in range(m)
                    ]
                    off_d = [-rho] * (m - 1)
                    for col in range(m):
                        rhs = [0.0] * m
                        rhs[col] = dt
                        dg = _solve_tridiagonal(off_d, main_d, off_d, rhs)
                        t_col = start + col
                        for row in range(m):
                            j_mat[start + row][t_col] -= dg[row]
    return j_mat


@dataclass
class _LeaderEval:
    prices: list[float]
    follower_evals: list[_FollowerEval]
    aggregate_load_kw: list[float]
    leader_profit_eur: float
    social_welfare_eur: float
    objective_eur: float
    gradient: list[float]


def _evaluate_leader(
    prices: Sequence[float],
    followers: Sequence[_FollowerSpec],
    wholesale: Sequence[float],
    beta: float,
    dt: float,
    objective: str,
    need_gradient: bool = True,
) -> _LeaderEval:
    n = len(prices)
    f_evals = [_evaluate_follower(spec, prices) for spec in followers]
    q_agg = [math.fsum(ev.net_grid_import_kw[t] for ev in f_evals) for t in range(n)]

    profit = (
        math.fsum(
            (prices[t] - wholesale[t]) * q_agg[t] - 0.5 * beta * (q_agg[t] ** 2)
            for t in range(n)
        )
        * dt
    )
    follower_costs = math.fsum(ev.total_objective_eur for ev in f_evals)
    welfare = profit - follower_costs
    obj_val = profit if objective == "profit" else welfare

    grad: list[float] = []
    if need_gradient:
        margin = [prices[t] - wholesale[t] - beta * q_agg[t] for t in range(n)]
        j_margin = _apply_follower_jacobian(f_evals, margin)
        if objective == "profit":
            grad = [dt * (q_agg[t] + j_margin[t]) for t in range(n)]
        else:
            grad = [dt * j_margin[t] for t in range(n)]

    return _LeaderEval(
        prices=list(prices),
        follower_evals=f_evals,
        aggregate_load_kw=q_agg,
        leader_profit_eur=profit,
        social_welfare_eur=welfare,
        objective_eur=obj_val,
        gradient=grad,
    )


def _solve_linear_capped_box(
    grad: Sequence[float],
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
) -> list[float]:
    """Exact :math:`O(T \\log T)` LP solver for ``max g^T p`` over capped box."""
    n = len(grad)
    if sum_max is None:
        return [p_max[t] if grad[t] >= 0.0 else p_min[t] for t in range(n)]
    p = list(p_min)
    budget = sum_max - math.fsum(p_min)
    if budget <= 0.0:
        return p
    order = sorted(range(n), key=lambda t: grad[t], reverse=True)
    for t in order:
        if grad[t] <= 0.0 or budget <= 0.0:
            break
        add = min(p_max[t] - p_min[t], budget)
        p[t] += add
        budget -= add
    return p


def _solve_active_set_qp(
    m_mat: list[list[float]],
    p_ref: Sequence[float],
    grad: Sequence[float],
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
) -> list[float]:
    """Solve strictly convex QP:
    ``min 0.5 * (y - p_ref)^T M (y - p_ref) - grad^T (y - p_ref)``
    subject to ``p_min <= y <= p_max`` and ``sum(y) <= sum_max``.
    """
    n = len(p_ref)
    y = list(p_ref)
    # Working sets
    fixed_lo: set[int] = set()
    fixed_hi: set[int] = set()
    for t in range(n):
        if p_max[t] <= p_min[t] + 1e-14:
            fixed_lo.add(t)
            y[t] = p_min[t]
        elif y[t] <= p_min[t] + 1e-12:
            fixed_lo.add(t)
            y[t] = p_min[t]
        elif y[t] >= p_max[t] - 1e-12:
            fixed_hi.add(t)
            y[t] = p_max[t]

    cap_active = sum_max is not None and math.fsum(y) >= sum_max - 1e-11

    for _ in range(8 * n + 30):
        # Current QP gradient: qg = M (y - p_ref) - grad
        diff = [y[t] - p_ref[t] for t in range(n)]
        qg = [
            math.fsum(m_mat[i][j] * diff[j] for j in range(n)) - grad[i]
            for i in range(n)
        ]

        free = [t for t in range(n) if t not in fixed_lo and t not in fixed_hi]
        nf = len(free)

        dy = [0.0] * n
        nu = 0.0

        if nf > 0:
            if cap_active and sum_max is not None:
                # Equality-constrained KKT system of size nf + 1
                size = nf + 1
                kkt_a = [[0.0] * size for _ in range(size)]
                kkt_b = [0.0] * size
                for i_idx, ti in enumerate(free):
                    for j_idx, tj in enumerate(free):
                        kkt_a[i_idx][j_idx] = m_mat[ti][tj]
                    kkt_a[i_idx][nf] = 1.0
                    kkt_a[nf][i_idx] = 1.0
                    kkt_b[i_idx] = -qg[ti]
                kkt_b[nf] = sum_max - math.fsum(y)
                sol = _solve_linear_system(kkt_a, kkt_b)
                if sol is None:
                    break
                for i_idx, ti in enumerate(free):
                    dy[ti] = sol[i_idx]
                nu = sol[nf]
            else:
                sub_a = [[m_mat[ti][tj] for tj in free] for ti in free]
                sub_b = [-qg[ti] for ti in free]
                sol = _solve_linear_system(sub_a, sub_b)
                if sol is None:
                    break
                for i_idx, ti in enumerate(free):
                    dy[ti] = sol[i_idx]

        step_norm = max((abs(d) for d in dy), default=0.0)
        if step_norm <= 1e-13:
            # Check Lagrange multipliers for active constraints
            # Reduced gradient: rg_t = qg_t + nu (since cap constraint is sum(y) <= sum_max)
            worst_kind = ""
            worst_idx = -1
            worst_viol = 1e-11

            # Check cap multiplier first (nu >= 0 required for sum(y) <= sum_max)
            if cap_active and nf > 0 and nu < -worst_viol:
                worst_viol = -nu
                worst_kind = "cap"

            if cap_active and nf == 0:
                # All variables fixed; cap multiplier is arbitrary >= 0
                nu = 0.0

            for t in fixed_lo:
                if p_max[t] <= p_min[t] + 1e-14:
                    continue
                rg_t = qg[t] + nu
                if rg_t < -worst_viol:
                    worst_viol = -rg_t
                    worst_kind = "lo"
                    worst_idx = t

            for t in fixed_hi:
                if p_max[t] <= p_min[t] + 1e-14:
                    continue
                rg_t = qg[t] + nu
                if rg_t > worst_viol:
                    worst_viol = rg_t
                    worst_kind = "hi"
                    worst_idx = t

            if not worst_kind:
                break
            if worst_kind == "cap":
                cap_active = False
            elif worst_kind == "lo":
                fixed_lo.remove(worst_idx)
            else:
                fixed_hi.remove(worst_idx)
            continue

        # Compute max feasible step alpha in [0, 1]
        alpha = 1.0
        block_kind = ""
        block_idx = -1

        for t in free:
            d = dy[t]
            if d < -1e-15:
                a_lo = (p_min[t] - y[t]) / d
                if a_lo < alpha:
                    alpha = max(0.0, a_lo)
                    block_kind = "lo"
                    block_idx = t
            elif d > 1e-15:
                a_hi = (p_max[t] - y[t]) / d
                if a_hi < alpha:
                    alpha = max(0.0, a_hi)
                    block_kind = "hi"
                    block_idx = t

        if not cap_active and sum_max is not None:
            sum_dy = math.fsum(dy)
            if sum_dy > 1e-15:
                a_cap = (sum_max - math.fsum(y)) / sum_dy
                if a_cap < alpha:
                    alpha = max(0.0, a_cap)
                    block_kind = "cap"
                    block_idx = -1

        for t in free:
            y[t] = min(max(y[t] + alpha * dy[t], p_min[t]), p_max[t])

        if block_kind == "lo":
            y[block_idx] = p_min[block_idx]
            fixed_lo.add(block_idx)
        elif block_kind == "hi":
            y[block_idx] = p_max[block_idx]
            fixed_hi.add(block_idx)
        elif block_kind == "cap":
            cap_active = True

    return _project_capped_box(y, p_min, p_max, sum_max)


def _golden_search_1d(
    fn: Any,
    lo: float,
    hi: float,
    iters: int = 44,
) -> tuple[float, float]:
    """Maximize a unimodal 1D function ``fn(x)`` on ``[lo, hi]``."""
    if hi - lo <= 1e-14:
        mid = 0.5 * (lo + hi)
        return mid, float(fn(mid))
    inv_phi = 0.5 * (math.sqrt(5.0) - 1.0)
    a = lo
    b = hi
    c = b - inv_phi * (b - a)
    d = a + inv_phi * (b - a)
    fc = float(fn(c))
    fd = float(fn(d))
    for _ in range(iters):
        if b - a <= 1e-13 * max(1.0, abs(a), abs(b)):
            break
        if fc < fd:
            a = c
            c = d
            fc = fd
            d = a + inv_phi * (b - a)
            fd = float(fn(d))
        else:
            b = d
            d = c
            fd = fc
            c = b - inv_phi * (b - a)
            fc = float(fn(c))
    if fc >= fd:
        return c, fc
    return d, fd


def _kink_polish_leader(
    ev: _LeaderEval,
    followers: Sequence[_FollowerSpec],
    wholesale: Sequence[float],
    beta: float,
    dt: float,
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
    objective: str,
) -> _LeaderEval:
    """Targeted coordinate and pairwise-exchange exact 1D polish for kink points."""
    p = list(ev.prices)
    best_obj = ev.objective_eur
    n = len(p)

    for _sweep in range(8):
        improved_sweep = False
        cur_ev = _evaluate_leader(p, followers, wholesale, beta, dt, objective)
        g = cur_ev.gradient
        cap_tight = sum_max is not None and math.fsum(p) >= sum_max - 1e-9

        # Identify reference multiplier nu >= 0 on interior slots (median gradient)
        interior_g = sorted(
            g[t] for t in range(n) if p_min[t] + 1e-8 < p[t] < p_max[t] - 1e-8
        )
        nu_ref = (
            max(0.0, interior_g[len(interior_g) // 2])
            if (cap_tight and interior_g)
            else 0.0
        )

        # Prioritize coordinates with largest KKT residual
        def _coord_viol(idx: int) -> float:
            rg = g[idx] - nu_ref
            if p[idx] <= p_min[idx] + 1e-8:
                return max(0.0, rg)
            if p[idx] >= p_max[idx] - 1e-8:
                return max(0.0, -rg)
            return abs(rg)

        active_coords = [t for t in range(n) if _coord_viol(t) > 1e-7]
        if not active_coords:
            break
        active_coords.sort(key=_coord_viol, reverse=True)

        # 1. Single-coordinate polish on active coordinates: always allow downward
        # moves (even when cap_tight) so the solver can leave the cap hyperplane.
        slack = (sum_max - math.fsum(p)) if sum_max is not None else float("inf")
        for t in active_coords:
            lo = p_min[t]
            hi = min(p_max[t], p[t] + max(0.0, slack))
            if hi - lo <= 1e-12:
                continue
            orig_pt = p[t]

            def _eval_coord(val: float, idx: int = t) -> float:
                p[idx] = val
                return _evaluate_leader(
                    p,
                    followers,
                    wholesale,
                    beta,
                    dt,
                    objective,
                    need_gradient=False,
                ).objective_eur

            # Quick local probe so already-stationary kinks skip full golden search
            eps_c = min(1e-6, 0.25 * (hi - lo))
            f_up = (
                _eval_coord(min(hi, orig_pt + eps_c))
                if hi > orig_pt + 1e-12
                else best_obj
            )
            f_dn = (
                _eval_coord(max(lo, orig_pt - eps_c))
                if lo < orig_pt - 1e-12
                else best_obj
            )
            p[t] = orig_pt
            if f_up <= best_obj + 1e-14 and f_dn <= best_obj + 1e-14:
                continue

            search_lo = orig_pt if f_up >= f_dn else lo
            search_hi = hi if f_up >= f_dn else orig_pt
            x_opt, f_opt = _golden_search_1d(
                _eval_coord, search_lo, search_hi, iters=34
            )
            if f_opt > best_obj + 1e-13:
                p[t] = x_opt
                best_obj = f_opt
                slack = (
                    (sum_max - math.fsum(p)) if sum_max is not None else float("inf")
                )
                cap_tight = sum_max is not None and math.fsum(p) >= sum_max - 1e-9
                improved_sweep = True
            else:
                p[t] = orig_pt

        # 2. Coupled-kink tangent slide: when >= 2 slots sit on a coupled kink
        # hyperplane (e.g. ramp-coupled CHP or conserving demand), slide along the
        # exact tangent direction (delta_a, -(jump_a / jump_b) * delta_a).
        if n >= 2:
            cur_ev = _evaluate_leader(p, followers, wholesale, beta, dt, objective)
            g = cur_ev.gradient
            kink_jumps: list[tuple[int, float]] = []
            for t in active_coords[:8]:
                if p[t] <= p_min[t] + 1e-8 or p[t] >= p_max[t] - 1e-8:
                    continue
                p_l = list(p)
                p_r = list(p)
                p_l[t] = max(p_min[t], p[t] - 1e-8)
                p_r[t] = min(p_max[t], p[t] + 1e-8)
                g_l = _evaluate_leader(
                    p_l, followers, wholesale, beta, dt, objective
                ).gradient[t]
                g_r = _evaluate_leader(
                    p_r, followers, wholesale, beta, dt, objective
                ).gradient[t]
                if g_l > nu_ref + 1e-7 and g_r < nu_ref - 1e-7:
                    kink_jumps.append((t, g_l - g_r))

            # Pick an interior reference slot to absorb cap slack if cap_tight
            interior_cap_slots = [
                t
                for t in range(n)
                if p_min[t] + 1e-6 < p[t] < p_max[t] - 1e-6
                and all(t != kj[0] for kj in kink_jumps)
            ]
            for idx_a in range(len(kink_jumps)):
                a_idx, jump_a = kink_jumps[idx_a]
                for idx_b in range(idx_a + 1, len(kink_jumps)):
                    b_idx, jump_b = kink_jumps[idx_b]
                    ratio = jump_a / jump_b
                    pa0 = p[a_idx]
                    pb0 = p[b_idx]
                    c_idx = (
                        interior_cap_slots[0]
                        if (
                            cap_tight
                            and interior_cap_slots
                            and abs(1.0 - ratio) > 1e-12
                        )
                        else -1
                    )
                    pc0 = p[c_idx] if c_idx >= 0 else 0.0
                    # Feasible delta for p[a] = pa0 + delta, p[b] = pb0 - ratio * delta
                    d_lo = max(p_min[a_idx] - pa0, (pb0 - p_max[b_idx]) / ratio)
                    d_hi = min(p_max[a_idx] - pa0, (pb0 - p_min[b_idx]) / ratio)
                    if c_idx >= 0:
                        rem_coeff = 1.0 - ratio
                        if rem_coeff > 0.0:
                            d_lo = max(d_lo, (pc0 - p_max[c_idx]) / rem_coeff)
                            d_hi = min(d_hi, (pc0 - p_min[c_idx]) / rem_coeff)
                        else:
                            d_lo = max(d_lo, (pc0 - p_min[c_idx]) / rem_coeff)
                            d_hi = min(d_hi, (pc0 - p_max[c_idx]) / rem_coeff)
                    elif sum_max is not None and abs(1.0 - ratio) > 1e-12:
                        rem = sum_max - math.fsum(p)
                        if 1.0 - ratio > 0.0:
                            d_hi = min(d_hi, rem / (1.0 - ratio))
                        else:
                            d_lo = max(d_lo, rem / (1.0 - ratio))
                    if d_hi - d_lo <= 1e-12:
                        continue

                    def _eval_tangent(
                        delta: float,
                        ia: int = a_idx,
                        ib: int = b_idx,
                        ic: int = c_idx,
                        a0: float = pa0,
                        b0: float = pb0,
                        c0: float = pc0,
                        rat: float = ratio,
                    ) -> float:
                        p[ia] = a0 + delta
                        p[ib] = b0 - rat * delta
                        if ic >= 0:
                            p[ic] = c0 - (1.0 - rat) * delta
                        return _evaluate_leader(
                            p,
                            followers,
                            wholesale,
                            beta,
                            dt,
                            objective,
                            need_gradient=False,
                        ).objective_eur

                    eps_t = min(1e-5, 0.25 * (d_hi - d_lo))
                    fp = _eval_tangent(min(d_hi, eps_t)) if d_hi > 1e-12 else best_obj
                    fm = _eval_tangent(max(d_lo, -eps_t)) if d_lo < -1e-12 else best_obj
                    p[a_idx] = pa0
                    p[b_idx] = pb0
                    if c_idx >= 0:
                        p[c_idx] = pc0
                    if fp <= best_obj + 1e-14 and fm <= best_obj + 1e-14:
                        continue
                    s_lo = 0.0 if fp >= fm else d_lo
                    s_hi = d_hi if fp >= fm else 0.0
                    d_opt, f_opt = _golden_search_1d(
                        _eval_tangent, s_lo, s_hi, iters=32
                    )
                    if f_opt > best_obj + 1e-13:
                        p[a_idx] = pa0 + d_opt
                        p[b_idx] = pb0 - ratio * d_opt
                        if c_idx >= 0:
                            p[c_idx] = pc0 - (1.0 - ratio) * d_opt
                        best_obj = f_opt
                        cap_tight = (
                            sum_max is not None and math.fsum(p) >= sum_max - 1e-9
                        )
                        improved_sweep = True
                    else:
                        p[a_idx] = pa0
                        p[b_idx] = pb0
                        if c_idx >= 0:
                            p[c_idx] = pc0

        # 3. Pairwise-exchange polish on active kink coordinates when cap is tight
        if cap_tight and n >= 2:
            cur_ev = _evaluate_leader(p, followers, wholesale, beta, dt, objective)
            g = cur_ev.gradient
            # Pick a clean interior reference partner for each outlier slot
            interior_slots = [
                t for t in range(n) if p_min[t] + 1e-7 < p[t] < p_max[t] - 1e-7
            ]
            ref_partners = (
                sorted(interior_slots, key=lambda idx: abs(g[idx] - nu_ref))[:2]
                if interior_slots
                else [sorted(range(n), key=lambda idx: g[idx])[0]]
            )

            pairs: list[tuple[int, int]] = []
            seen_pairs: set[tuple[int, int]] = set()
            # Pair each active outlier with the reference interior slots and with
            # opposite-sign outliers
            high_out = [t for t in active_coords if g[t] > nu_ref + 1e-7][:6]
            low_out = [t for t in active_coords if g[t] < nu_ref - 1e-7][:6]
            for a_idx in high_out:
                for b_idx in low_out + ref_partners:
                    if a_idx != b_idx and (a_idx, b_idx) not in seen_pairs:
                        seen_pairs.add((a_idx, b_idx))
                        pairs.append((a_idx, b_idx))
            for b_idx in low_out:
                for a_idx in ref_partners:
                    if a_idx != b_idx and (a_idx, b_idx) not in seen_pairs:
                        seen_pairs.add((a_idx, b_idx))
                        pairs.append((a_idx, b_idx))

            for a_idx, b_idx in pairs:
                pa0 = p[a_idx]
                pb0 = p[b_idx]
                d_lo = max(p_min[a_idx] - pa0, pb0 - p_max[b_idx])
                d_hi = min(p_max[a_idx] - pa0, pb0 - p_min[b_idx])
                if d_hi - d_lo <= 1e-12:
                    continue

                # Focus search window around current point first, then full bracket
                # if current point moves to the edge of the local window.
                def _eval_pair(
                    delta: float,
                    ia: int = a_idx,
                    ib: int = b_idx,
                    a0: float = pa0,
                    b0: float = pb0,
                ) -> float:
                    p[ia] = a0 + delta
                    p[ib] = b0 - delta
                    return _evaluate_leader(
                        p,
                        followers,
                        wholesale,
                        beta,
                        dt,
                        objective,
                        need_gradient=False,
                    ).objective_eur

                # Quick probe at tiny perturbation to skip already-optimal kinks
                eps_probe = min(1e-6, 0.25 * (d_hi - d_lo))
                f_plus = _eval_pair(min(d_hi, eps_probe)) if d_hi > 1e-12 else best_obj
                f_minus = (
                    _eval_pair(max(d_lo, -eps_probe)) if d_lo < -1e-12 else best_obj
                )
                p[a_idx] = pa0
                p[b_idx] = pb0
                if f_plus <= best_obj + 1e-14 and f_minus <= best_obj + 1e-14:
                    continue

                search_lo = 0.0 if f_plus >= f_minus else d_lo
                search_hi = d_hi if f_plus >= f_minus else 0.0
                d_opt, f_opt = _golden_search_1d(
                    _eval_pair, search_lo, search_hi, iters=32
                )
                if f_opt > best_obj + 1e-13:
                    p[a_idx] = pa0 + d_opt
                    p[b_idx] = pb0 - d_opt
                    best_obj = f_opt
                    improved_sweep = True
                else:
                    p[a_idx] = pa0
                    p[b_idx] = pb0

        if not improved_sweep:
            break

    p = _project_capped_box(p, p_min, p_max, sum_max)
    return _evaluate_leader(p, followers, wholesale, beta, dt, objective)


def _estimate_cap_multiplier(
    p: Sequence[float],
    g: Sequence[float],
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
    pinned: set[int],
) -> float:
    n = len(p)
    if sum_max is None or math.fsum(p) < sum_max - 1e-9:
        return 0.0
    free_g = sorted(
        g[t]
        for t in range(n)
        if t not in pinned and p_min[t] + 1e-8 < p[t] < p_max[t] - 1e-8
    )
    if free_g:
        return max(0.0, free_g[len(free_g) // 2])
    all_g = sorted(g)
    return max(0.0, all_g[len(all_g) // 2])


def _chp_kink_prices_for_slot(
    followers: Sequence[_FollowerSpec],
    t: int,
    follower_evals: Sequence[_FollowerEval] | None = None,
    dt: float = 1.0,
) -> list[float]:
    """Return exact (or conditional for ``rho > 0``) price breakpoints where any
    power-led CHP switches regime at slot ``t``.
    """
    bps: list[float] = []
    for idx, spec in enumerate(followers):
        chp = spec.chp
        if chp is None or chp.dispatch_mode != "power_led":
            continue
        gamma = chp.modulation_cost_eur_per_kw2h
        rho = chp.ramp_cost_eur_per_kw2
        g_nom = chp.nominal_electric_kw
        g_min = chp.min_electric_kw
        g_max = chp.max_electric_kw
        hpr = chp.eta_th / chp.eta_e
        g_cap = (chp.thermal_demand_kw[t] / hpr) if hpr > 0.0 else g_max
        c_gen = chp.fuel_price_eur_per_kwh / chp.eta_e + chp.om_cost_eur_per_kwh_e
        c_credit = (hpr / chp.boiler_efficiency) * chp.fuel_price_eur_per_kwh
        c_net = c_gen - c_credit

        n_len = len(spec.preferred_demand_kw)
        deg = 0
        nbr_sum = 0.0
        if rho > 0.0 and n_len > 1 and follower_evals is not None:
            g_cur = follower_evals[idx].chp.electric_kw
            if t > 0:
                deg += 1
                nbr_sum += g_cur[t - 1]
            if t < n_len - 1:
                deg += 1
                nbr_sum += g_cur[t + 1]
        elif rho > 0.0 and n_len > 1:
            continue

        def _bp(slope_c: float, g_bound: float) -> float:
            ramp_term = (rho / dt) * (deg * g_bound - nbr_sum) if deg > 0 else 0.0
            return slope_c + gamma * (g_bound - g_nom) + ramp_term

        if chp.allow_heat_dump and (g_min < g_cap < g_max):
            bps.append(_bp(c_net, g_min))
            bps.append(_bp(c_net, g_cap))
            bps.append(_bp(c_gen, g_cap))
            bps.append(_bp(c_gen, g_max))
        else:
            hi = g_max if chp.allow_heat_dump else max(g_min, min(g_max, g_cap))
            slope_c = (
                c_gen if (chp.allow_heat_dump and g_min >= g_cap - 1e-12) else c_net
            )
            bps.append(_bp(slope_c, g_min))
            bps.append(_bp(slope_c, hi))
    return bps


def _demand_kink_prices_for_slot(
    follower_evals: Sequence[_FollowerEval],
    t: int,
) -> list[float]:
    """Return conditional demand-bound price breakpoints at slot ``t``."""
    bps: list[float] = []
    for fe in follower_evals:
        spec = fe.spec
        if spec.max_demand_kw[t] <= spec.min_demand_kw[t] + 1e-12:
            continue
        alpha_t = spec.discomfort_weight[t]
        lam = fe.demand.lagrange_multiplier
        bps.append(
            alpha_t * (spec.preferred_demand_kw[t] - spec.min_demand_kw[t]) - lam
        )
        bps.append(
            alpha_t * (spec.preferred_demand_kw[t] - spec.max_demand_kw[t]) - lam
        )
    return bps


def _solve_leader_from_start(
    p_init: Sequence[float],
    followers: Sequence[_FollowerSpec],
    wholesale: Sequence[float],
    beta: float,
    dt: float,
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
    objective: str,
) -> tuple[_LeaderEval, int, bool]:
    """Run active-set Newton-SQP with exact kink pinning (for ``T <= 64``) or
    Spectral Projected Gradient (for ``T > 64``) from a single feasible start.
    """
    n = len(p_init)
    p = _project_capped_box(p_init, p_min, p_max, sum_max)
    ev = _evaluate_leader(p, followers, wholesale, beta, dt, objective)

    use_newton = n <= 64
    max_iters = 40 if use_newton else 200
    converged = False
    iters_done = 0
    tiny_improv_streak = 0
    kink_pinned: set[int] = set()

    # Static CHP kink prices per slot when all CHPs have rho == 0
    has_ramp_chp = any(
        spec.chp is not None
        and spec.chp.dispatch_mode == "power_led"
        and spec.chp.ramp_cost_eur_per_kw2 > 0.0
        for spec in followers
    )
    static_chp_kinks: list[list[float]] = (
        [_chp_kink_prices_for_slot(followers, t) for t in range(n)]
        if (use_newton and not has_ramp_chp)
        else []
    )

    # State for spectral projected gradient (large T)
    prev_p: list[float] | None = None
    prev_g: list[float] | None = None
    bb_step = 0.2

    for it in range(1, max_iters + 1):
        iters_done = it
        g = ev.gradient

        # Effective bounds pinning any subdifferential-stationary kink slots
        eff_lo = [p[t] if t in kink_pinned else p_min[t] for t in range(n)]
        eff_hi = [p[t] if t in kink_pinned else p_max[t] for t in range(n)]

        pg_target = _project_capped_box(
            [p[t] + g[t] for t in range(n)], eff_lo, eff_hi, sum_max
        )
        pg_norm = max((abs(pg_target[t] - p[t]) for t in range(n)), default=0.0)

        if pg_norm <= 1e-12:
            if not kink_pinned:
                converged = True
                break
            # Verify Clarke subdifferential optimality on every kink-pinned slot
            nu_est = _estimate_cap_multiplier(p, g, p_min, p_max, sum_max, kink_pinned)
            unpinned_any = False
            for t in list(kink_pinned):
                eps_k = 1e-8
                p_left = list(p)
                p_right = list(p)
                p_left[t] = max(p_min[t], p[t] - eps_k)
                p_right[t] = min(p_max[t], p[t] + eps_k)
                g_left = _evaluate_leader(
                    p_left, followers, wholesale, beta, dt, objective
                ).gradient[t]
                g_right = _evaluate_leader(
                    p_right, followers, wholesale, beta, dt, objective
                ).gradient[t]
                # Kink is stationary iff left_deriv >= nu >= right_deriv (up to tol)
                if not (g_left >= nu_est - 1e-7 and g_right <= nu_est + 1e-7):
                    kink_pinned.remove(t)
                    unpinned_any = True
            if not unpinned_any:
                if not has_ramp_chp:
                    converged = True
                break
            eff_lo = [p[t] if t in kink_pinned else p_min[t] for t in range(n)]
            eff_hi = [p[t] if t in kink_pinned else p_max[t] for t in range(n)]

        if use_newton:
            j_mat = _build_jacobian_matrix(ev.follower_evals, n)
            j_norm = max(
                (abs(j_mat[i][j]) for i in range(n) for j in range(n)), default=0.0
            )
            if j_norm <= 1e-15:
                y_target = _solve_linear_capped_box(g, eff_lo, eff_hi, sum_max)
            else:
                j_mult = 2.0 if objective == "profit" else 1.0
                m_mat = [[0.0] * n for _ in range(n)]
                max_diag = 0.0
                for i in range(n):
                    row_j = j_mat[i]
                    for j in range(i, n):
                        j2_ij = (
                            math.fsum(row_j[k] * j_mat[k][j] for k in range(n))
                            if beta > 0.0
                            else 0.0
                        )
                        val = -dt * (j_mult * row_j[j] - beta * j2_ij)
                        m_mat[i][j] = val
                        m_mat[j][i] = val
                    if m_mat[i][i] > max_diag:
                        max_diag = m_mat[i][i]
                damp = 1e-11 * max(1.0, max_diag)
                for i in range(n):
                    m_mat[i][i] += damp

                y_target = _solve_active_set_qp(m_mat, p, g, eff_lo, eff_hi, sum_max)
        else:
            if prev_p is not None and prev_g is not None:
                s_vec = [p[t] - prev_p[t] for t in range(n)]
                y_vec = [prev_g[t] - g[t] for t in range(n)]
                sy = math.fsum(s_vec[t] * y_vec[t] for t in range(n))
                ss = math.fsum(s_vec[t] * s_vec[t] for t in range(n))
                if sy > 1e-15:
                    bb_step = min(max(ss / sy, 1e-5), 50.0)
            y_target = _project_capped_box(
                [p[t] + bb_step * g[t] for t in range(n)], eff_lo, eff_hi, sum_max
            )

        direction = [y_target[t] - p[t] for t in range(n)]
        dir_norm = max((abs(d) for d in direction), default=0.0)
        if dir_norm <= 1e-13:
            if not kink_pinned:
                converged = True
                break
            kink_pinned.clear()
            continue

        dir_deriv = math.fsum(g[t] * direction[t] for t in range(n))
        accepted = False
        best_cand: _LeaderEval | None = None
        step_fraction = 1.0

        if dir_deriv > 0.0:
            cand_full = _evaluate_leader(
                y_target, followers, wholesale, beta, dt, objective
            )
            if cand_full.objective_eur >= ev.objective_eur + 1e-14:
                best_cand = cand_full
                accepted = True
            elif cand_full.objective_eur >= ev.objective_eur - 1e-14 * max(
                1.0, abs(ev.objective_eur)
            ):
                pg_cand_t = _project_capped_box(
                    [cand_full.prices[t] + cand_full.gradient[t] for t in range(n)],
                    eff_lo,
                    eff_hi,
                    sum_max,
                )
                pg_cand = max(
                    (abs(pg_cand_t[t] - cand_full.prices[t]) for t in range(n)),
                    default=0.0,
                )
                if pg_cand < 0.5 * pg_norm:
                    best_cand = cand_full
                    accepted = True
            if not accepted:

                def _ray_eval(theta: float) -> float:
                    p_try = [p[t] + theta * direction[t] for t in range(n)]
                    return _evaluate_leader(
                        p_try,
                        followers,
                        wholesale,
                        beta,
                        dt,
                        objective,
                        need_gradient=False,
                    ).objective_eur

                th_opt, f_opt = _golden_search_1d(_ray_eval, 0.0, 1.0, iters=18)
                if f_opt > ev.objective_eur + 1e-14:
                    p_best = [p[t] + th_opt * direction[t] for t in range(n)]
                    best_cand = _evaluate_leader(
                        p_best, followers, wholesale, beta, dt, objective
                    )
                    accepted = True
                    step_fraction = th_opt

        if not accepted:
            step = 0.25
            for _ls in range(14):
                p_try = _project_capped_box(
                    [p[t] + step * g[t] for t in range(n)], eff_lo, eff_hi, sum_max
                )
                if max(abs(p_try[t] - p[t]) for t in range(n)) <= 1e-14:
                    break
                cand = _evaluate_leader(
                    p_try, followers, wholesale, beta, dt, objective
                )
                if cand.objective_eur > ev.objective_eur + 1e-14:
                    best_cand = cand
                    accepted = True
                    step_fraction = 0.0
                    break
                step *= 0.25

        # Detect and pin CHP (incl. rho > 0) & demand-bound kink-blocked slots
        if use_newton and (not accepted or step_fraction < 0.5):
            cand_ev = best_cand if best_cand is not None else ev
            cand_p = cand_ev.prices
            cand_g = cand_ev.gradient
            nu_est = _estimate_cap_multiplier(
                cand_p, cand_g, p_min, p_max, sum_max, kink_pinned
            )
            pinned_new = False
            for t in range(n):
                if t in kink_pinned:
                    continue
                if abs(cand_g[t] - nu_est) <= 1e-5:
                    continue
                chp_bps = (
                    _chp_kink_prices_for_slot(followers, t, cand_ev.follower_evals, dt)
                    if has_ramp_chp
                    else static_chp_kinks[t]
                )
                slot_bps = chp_bps + _demand_kink_prices_for_slot(
                    cand_ev.follower_evals, t
                )
                pinned_t = False
                for bp in slot_bps:
                    if (
                        p_min[t] + 1e-9 < bp < p_max[t] - 1e-9
                        and abs(cand_p[t] - bp) < 5e-2
                    ):
                        p_l = list(cand_p)
                        p_r = list(cand_p)
                        p_l[t] = max(p_min[t], bp - 1e-8)
                        p_r[t] = min(p_max[t], bp + 1e-8)
                        g_l = _evaluate_leader(
                            p_l, followers, wholesale, beta, dt, objective
                        ).gradient[t]
                        g_r = _evaluate_leader(
                            p_r, followers, wholesale, beta, dt, objective
                        ).gradient[t]
                        if g_l > nu_est + 1e-7 and g_r < nu_est - 1e-7:
                            # Snap slot t exactly to the kink breakpoint, adjusting
                            # cap slack via projection on unpinned slots.
                            p_snap = list(cand_p)
                            p_snap[t] = bp
                            new_pinned = kink_pinned | {t}
                            lo_s = [
                                p_snap[k] if k in new_pinned else p_min[k]
                                for k in range(n)
                            ]
                            hi_s = [
                                p_snap[k] if k in new_pinned else p_max[k]
                                for k in range(n)
                            ]
                            p_snap = _project_capped_box(p_snap, lo_s, hi_s, sum_max)
                            snap_ev = _evaluate_leader(
                                p_snap, followers, wholesale, beta, dt, objective
                            )
                            if snap_ev.objective_eur >= ev.objective_eur - 1e-11:
                                kink_pinned.add(t)
                                best_cand = snap_ev
                                accepted = True
                                pinned_new = True
                                pinned_t = True
                                break
                # Direct local kink check catches coupled ramp/demand kinks at cand_p[t]
                if not pinned_t and p_min[t] + 1e-8 < cand_p[t] < p_max[t] - 1e-8:
                    p_l = list(cand_p)
                    p_r = list(cand_p)
                    p_l[t] = max(p_min[t], cand_p[t] - 1e-8)
                    p_r[t] = min(p_max[t], cand_p[t] + 1e-8)
                    g_l = _evaluate_leader(
                        p_l, followers, wholesale, beta, dt, objective
                    ).gradient[t]
                    g_r = _evaluate_leader(
                        p_r, followers, wholesale, beta, dt, objective
                    ).gradient[t]
                    if g_l > nu_est + 1e-7 and g_r < nu_est - 1e-7:
                        kink_pinned.add(t)
                        best_cand = cand_ev
                        accepted = True
                        pinned_new = True
            if pinned_new and best_cand is not None:
                prev_p = p
                prev_g = g
                p = best_cand.prices
                ev = best_cand
                tiny_improv_streak = 0
                continue

        if not accepted or best_cand is None:
            # Verify whether current point is Clarke-stationary on pinned kinks
            # (only mark converged directly when no ramp-coupled CHP requires tangent slide)
            if kink_pinned and not has_ramp_chp:
                nu_chk = _estimate_cap_multiplier(
                    p, g, p_min, p_max, sum_max, kink_pinned
                )
                pg_eff = _project_capped_box(
                    [p[t] + g[t] for t in range(n)], eff_lo, eff_hi, sum_max
                )
                pg_eff_norm = max(
                    (abs(pg_eff[t] - p[t]) for t in range(n)), default=0.0
                )
                if pg_eff_norm <= 1e-7:
                    all_ok = True
                    for t in kink_pinned:
                        p_l = list(p)
                        p_r = list(p)
                        p_l[t] = max(p_min[t], p[t] - 1e-8)
                        p_r[t] = min(p_max[t], p[t] + 1e-8)
                        g_l = _evaluate_leader(
                            p_l, followers, wholesale, beta, dt, objective
                        ).gradient[t]
                        g_r = _evaluate_leader(
                            p_r, followers, wholesale, beta, dt, objective
                        ).gradient[t]
                        if not (g_l >= nu_chk - 1e-6 and g_r <= nu_chk + 1e-6):
                            all_ok = False
                            break
                    if all_ok:
                        converged = True
            break

        prev_p = p
        prev_g = g
        p = best_cand.prices
        improvement = best_cand.objective_eur - ev.objective_eur
        ev = best_cand
        if improvement <= 1e-13 * max(1.0, abs(ev.objective_eur)):
            tiny_improv_streak += 1
            if tiny_improv_streak >= 2 or dir_norm <= 1e-10:
                if not kink_pinned and pg_norm <= 1e-9:
                    converged = True
                break
        else:
            tiny_improv_streak = 0

    return ev, iters_done, converged


def _compute_par(load_kw: Sequence[float]) -> float:
    n = len(load_kw)
    if n == 0:
        return 1.0
    mean_q = math.fsum(load_kw) / n
    peak_q = max(load_kw)
    if mean_q > 1e-12:
        return peak_q / mean_q
    abs_vals = [abs(q) for q in load_kw]
    mean_abs = math.fsum(abs_vals) / n
    if mean_abs <= 1e-12:
        return 1.0
    return max(abs_vals) / mean_abs


def _one_newton_step_on_piece(
    ev: _LeaderEval,
    followers: Sequence[_FollowerSpec],
    wholesale: Sequence[float],
    beta: float,
    dt: float,
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
    objective: str,
) -> _LeaderEval:
    """Compute one exact active-set QP step on the current active piece."""
    n = len(ev.prices)
    j_mat = _build_jacobian_matrix(ev.follower_evals, n)
    j_norm = max((abs(j_mat[i][j]) for i in range(n) for j in range(n)), default=0.0)
    if j_norm <= 1e-15:
        y_target = _solve_linear_capped_box(ev.gradient, p_min, p_max, sum_max)
    else:
        j_mult = 2.0 if objective == "profit" else 1.0
        m_mat = [[0.0] * n for _ in range(n)]
        max_diag = 0.0
        for i in range(n):
            row_j = j_mat[i]
            for j in range(i, n):
                j2_ij = (
                    math.fsum(row_j[k] * j_mat[k][j] for k in range(n))
                    if beta > 0.0
                    else 0.0
                )
                val = -dt * (j_mult * row_j[j] - beta * j2_ij)
                m_mat[i][j] = val
                m_mat[j][i] = val
            if m_mat[i][i] > max_diag:
                max_diag = m_mat[i][i]
        damp = 1e-11 * max(1.0, max_diag)
        for i in range(n):
            m_mat[i][i] += damp
        y_target = _solve_active_set_qp(
            m_mat, ev.prices, ev.gradient, p_min, p_max, sum_max
        )
    return _evaluate_leader(y_target, followers, wholesale, beta, dt, objective)


def _active_signature(
    ev: _LeaderEval,
) -> tuple[tuple[tuple[int, ...], tuple[int, ...]], ...]:
    return tuple(
        (tuple(fe.demand.active_free), tuple(fe.chp.free_indices))
        for fe in ev.follower_evals
    )


def _project_with_fixed_slot(
    p_base: Sequence[float],
    slot: int,
    slot_val: float,
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
    preserve_cap: bool,
) -> list[float]:
    """Set ``p[slot] = slot_val`` and project onto the capped box, redistributing
    cap budget across other slots when ``preserve_cap`` is True so a downward
    kink jump stays on the active cap hyperplane.
    """
    n = len(p_base)
    p_new = list(p_base)
    p_new[slot] = min(max(slot_val, p_min[slot]), p_max[slot])
    if sum_max is None:
        return p_new
    if not preserve_cap:
        return _project_capped_box(p_new, p_min, p_max, sum_max)
    # Fix p_new[slot] and redistribute remaining sum_max - p_new[slot] across other slots
    lo = list(p_min)
    hi = list(p_max)
    lo[slot] = p_new[slot]
    hi[slot] = p_new[slot]
    sum_lo = math.fsum(lo)
    sum_hi = math.fsum(hi)
    if sum_max <= sum_lo + 1e-14:
        return lo
    if sum_max >= sum_hi - 1e-14:
        return hi
    ones = [1.0] * n
    zeros = [0.0] * n
    proj, _ = _waterfill_bounded_quadratic(p_new, zeros, ones, lo, hi, sum_max)
    return proj


def _bfgs_sqp_kink_polish(
    ev: _LeaderEval,
    followers: Sequence[_FollowerSpec],
    wholesale: Sequence[float],
    beta: float,
    dt: float,
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
    objective: str,
) -> tuple[_LeaderEval, int]:
    """Powell-damped BFGS-SQP polish for multi-slot coupled kink manifolds
    where exact piece-Newton oscillates across intersecting kinks.
    """
    n = len(ev.prices)
    p = list(ev.prices)
    cur = ev
    b_mat = [[10.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    iters = 0
    stall_streak = 0

    for it in range(1, 45):
        iters = it
        g = cur.gradient
        y_t = _solve_active_set_qp(b_mat, p, g, p_min, p_max, sum_max)
        d = [y_t[i] - p[i] for i in range(n)]
        if max((abs(x) for x in d), default=0.0) <= 1e-12:
            break

        theta = 1.0
        cand: _LeaderEval | None = None
        for _ls in range(22):
            pt = [p[i] + theta * d[i] for i in range(n)]
            c = _evaluate_leader(pt, followers, wholesale, beta, dt, objective)
            if c.objective_eur > cur.objective_eur + 1e-14:
                cand = c
                break
            theta *= 0.4

        if cand is None:
            # Curvature probe across the blocking kink so BFGS learns its normal
            pt = [p[i] + 1e-6 * d[i] for i in range(n)]
            c_probe = _evaluate_leader(pt, followers, wholesale, beta, dt, objective)
            s = [pt[i] - p[i] for i in range(n)]
            y = [g[i] - c_probe.gradient[i] for i in range(n)]
            stall_streak += 1
        else:
            s = [cand.prices[i] - p[i] for i in range(n)]
            y = [g[i] - cand.gradient[i] for i in range(n)]
            improv = cand.objective_eur - cur.objective_eur
            p = cand.prices
            cur = cand
            if improv <= 1e-13 * max(1.0, abs(cur.objective_eur)):
                stall_streak += 1
            else:
                stall_streak = 0

        if stall_streak >= 16:
            break

        bs = [math.fsum(b_mat[i][j] * s[j] for j in range(n)) for i in range(n)]
        sbs = math.fsum(s[i] * bs[i] for i in range(n))
        sy = math.fsum(s[i] * y[i] for i in range(n))
        if sbs > 1e-18:
            if sy < 0.2 * sbs:
                th_p = (0.8 * sbs) / max(sbs - sy, 1e-18)
                y = [th_p * y[i] + (1.0 - th_p) * bs[i] for i in range(n)]
                sy = math.fsum(s[i] * y[i] for i in range(n))
            if sy > 1e-18:
                inv_sy = 1.0 / sy
                inv_sbs = 1.0 / sbs
                for i in range(n):
                    row_b = b_mat[i]
                    yi = y[i] * inv_sy
                    bsi = bs[i] * inv_sbs
                    for j in range(n):
                        row_b[j] += yi * y[j] - bsi * bs[j]

    return cur, iters


def _probe_opposite_kink_basins(
    best_ev: _LeaderEval,
    followers: Sequence[_FollowerSpec],
    wholesale: Sequence[float],
    beta: float,
    dt: float,
    p_min: Sequence[float],
    p_max: Sequence[float],
    sum_max: float | None,
    objective: str,
) -> tuple[_LeaderEval, int, bool]:
    """Multi-pass probe across opposite sides of CHP (including ``rho > 0``)
    and demand-bound (both clamped-to-interior and interior-to-clamped) kinks
    to escape non-concave bimodal local optima and boundary-kink stalls.
    """
    n = len(best_ev.prices)
    if n > 64:
        return best_ev, 0, False

    cur_best = best_ev
    extra_iters = 0
    improved_any = False
    has_ramp_chp = any(
        spec.chp is not None
        and spec.chp.dispatch_mode == "power_led"
        and spec.chp.ramp_cost_eur_per_kw2 > 0.0
        for spec in followers
    )
    max_passes = min(n, 8) if (has_ramp_chp or n <= 12) else 4

    for _pass in range(max_passes):
        p = cur_best.prices
        q_agg = cur_best.aggregate_load_kw
        base_sig = _active_signature(cur_best)
        cap_tight = sum_max is not None and math.fsum(p) >= sum_max - 1e-9
        nu_est = _estimate_cap_multiplier(
            p, cur_best.gradient, p_min, p_max, sum_max, set()
        )
        slot_kinks = [
            _chp_kink_prices_for_slot(followers, t, cur_best.follower_evals, dt)
            for t in range(n)
        ]

        candidates: list[tuple[float, int, list[float]]] = []

        def _add_slot_probe(
            score: float, slot: int, target_val: float, also_free: bool = False
        ) -> None:
            pr = _project_with_fixed_slot(
                p, slot, target_val, p_min, p_max, sum_max, preserve_cap=cap_tight
            )
            candidates.append((score, slot, pr))
            if also_free and cap_tight and target_val < p[slot] - 1e-6:
                pr_free = _project_with_fixed_slot(
                    p, slot, target_val, p_min, p_max, sum_max, preserve_cap=False
                )
                candidates.append((score + 0.05, slot, pr_free))

        for t in range(n):
            span = p_max[t] - p_min[t]
            if span <= 1e-10:
                continue
            margin_t = p[t] - wholesale[t] - beta * q_agg[t]
            eps_cross = min(0.05 * span, 2e-3)
            delta_jump = min(0.25 * span, max(0.02, 0.06 * span))

            # (a) Power-led CHP kink crossings (skip strictly concave stationary peaks
            # for separable rho == 0 CHPs; always probe ramp-coupled kinks)
            for bp in slot_kinks[t]:
                if not (p_min[t] + 1e-9 < bp < p_max[t] - 1e-9):
                    continue
                dist = abs(p[t] - bp)
                if not has_ramp_chp and dist < 1e-5:
                    p_l = list(p)
                    p_r = list(p)
                    p_l[t] = max(p_min[t], bp - 1e-8)
                    p_r[t] = min(p_max[t], bp + 1e-8)
                    g_l = _evaluate_leader(
                        p_l, followers, wholesale, beta, dt, objective
                    ).gradient[t]
                    g_r = _evaluate_leader(
                        p_r, followers, wholesale, beta, dt, objective
                    ).gradient[t]
                    if g_l > nu_est + 1e-7 and g_r < nu_est - 1e-7:
                        continue
                if dist > 0.35:
                    continue
                weight = dist * (0.5 if margin_t < 0.0 else 1.0)
                if has_ramp_chp and dist < 2e-2:
                    _add_slot_probe(weight, t, max(p_min[t], bp - eps_cross))
                    _add_slot_probe(weight, t, min(p_max[t], bp + eps_cross))
                    _add_slot_probe(weight + 0.01, t, max(p_min[t], bp - delta_jump))
                    _add_slot_probe(weight + 0.01, t, min(p_max[t], bp + delta_jump))
                else:
                    if p[t] >= bp - 1e-5:
                        _add_slot_probe(
                            weight, t, max(p_min[t], bp - eps_cross), also_free=True
                        )
                        if dist > 0.02:
                            _add_slot_probe(weight + 0.005, t, bp)
                    else:
                        _add_slot_probe(weight, t, min(p_max[t], bp + eps_cross))
                        if dist > 0.02:
                            _add_slot_probe(weight + 0.005, t, bp)

            # (b) Demand-bound kink crossings: BOTH clamped-to-interior AND
            # interior-to-clamped (tight eps_cross avoids overshooting narrow peaks).
            for fe in cur_best.follower_evals:
                spec = fe.spec
                if spec.max_demand_kw[t] <= spec.min_demand_kw[t] + 1e-12:
                    continue
                lam = fe.demand.lagrange_multiplier
                alpha_t = spec.discomfort_weight[t]
                d_t = fe.demand.demand_kw[t]
                bp_lo = (
                    alpha_t * (spec.preferred_demand_kw[t] - spec.min_demand_kw[t])
                    - lam
                )
                bp_hi = (
                    alpha_t * (spec.preferred_demand_kw[t] - spec.max_demand_kw[t])
                    - lam
                )
                if d_t <= spec.min_demand_kw[t] + _BOUND_TOL:
                    dist_d = abs(p[t] - bp_lo)
                    t_near = max(p_min[t], min(p[t], bp_lo) - eps_cross)
                    if t_near < p[t] - 1e-6:
                        _add_slot_probe(dist_d, t, t_near, also_free=True)
                elif d_t >= spec.max_demand_kw[t] - _BOUND_TOL:
                    dist_d = abs(p[t] - bp_hi)
                    t_near = min(p_max[t], max(p[t], bp_hi) + eps_cross)
                    if t_near > p[t] + 1e-6:
                        _add_slot_probe(dist_d, t, t_near)
                else:
                    if p[t] < bp_lo < p_max[t] - 1e-9:
                        dist_d = abs(p[t] - bp_lo)
                        _add_slot_probe(dist_d, t, min(p_max[t], bp_lo + eps_cross))
                        if p_max[t] > bp_lo + delta_jump + 1e-6:
                            _add_slot_probe(dist_d + 0.05, t, p_max[t])
                    if p_min[t] + 1e-9 < bp_hi < p[t]:
                        dist_d = abs(p[t] - bp_hi)
                        _add_slot_probe(
                            dist_d, t, max(p_min[t], bp_hi - eps_cross), also_free=True
                        )
                        if p_min[t] < bp_hi - delta_jump - 1e-6:
                            _add_slot_probe(dist_d + 0.05, t, p_min[t])

        # Uniform shift probes when ramp-coupled CHP exists and cap has slack
        if has_ramp_chp and not cap_tight:
            for shift in (-0.04, 0.04, -0.015, 0.015):
                p_sh = _project_capped_box(
                    [p[t] + shift for t in range(n)], p_min, p_max, sum_max
                )
                candidates.append((0.02, -1, p_sh))

        if not candidates:
            break

        candidates.sort(key=lambda item: item[0])
        max_probes = min(8 * n, 192) if (has_ramp_chp or n <= 12) else min(3 * n, 48)
        unique_probes: list[tuple[int, list[float]]] = []
        for _score, slot_idx, pr in candidates:
            if max(abs(pr[t] - p[t]) for t in range(n)) <= 1e-7:
                continue
            if any(
                max(abs(pr[t] - prev[t]) for t in range(n)) <= 5e-4
                for _, prev in unique_probes
            ):
                continue
            unique_probes.append((slot_idx, pr))
            if len(unique_probes) >= max_probes:
                break

        # Screen ALL unique probes with 1 fast Newton piece step (+ 1D coordinate
        # step along the probed slot so kinks on other slots cannot block it).
        pass_improved = False
        deferred: list[tuple[float, list[float]]] = []

        for slot_idx, pr in unique_probes:
            ev_pr = _evaluate_leader(pr, followers, wholesale, beta, dt, objective)
            # Necessary condition for a distinct opposite-side peak on a 1-slot jump:
            # either objective already improved OR reduced gradient points further
            # into the jumped side (non-concave slope reversal across the kink).
            if slot_idx >= 0 and ev_pr.objective_eur <= cur_best.objective_eur + 1e-12:
                jump_dir = pr[slot_idx] - p[slot_idx]
                rg_slot = ev_pr.gradient[slot_idx] - nu_est
                if jump_dir * rg_slot <= 1e-9:
                    continue
            ev_step = _one_newton_step_on_piece(
                ev_pr, followers, wholesale, beta, dt, p_min, p_max, sum_max, objective
            )
            seed_ev = ev_step if ev_step.objective_eur >= ev_pr.objective_eur else ev_pr
            if ev_step.objective_eur < ev_pr.objective_eur:
                p_mid = [0.5 * (pr[t] + ev_step.prices[t]) for t in range(n)]
                ev_mid = _evaluate_leader(
                    p_mid, followers, wholesale, beta, dt, objective
                )
                if ev_mid.objective_eur > seed_ev.objective_eur:
                    seed_ev = ev_mid
            if (
                slot_idx >= 0
                and seed_ev.objective_eur <= cur_best.objective_eur + 1e-12
            ):
                rg_slot = ev_pr.gradient[slot_idx] - nu_est
                if abs(rg_slot) > 1e-6:
                    span_s = p_max[slot_idx] - p_min[slot_idx]
                    step_1d = min(0.15 * span_s, 0.03) * (
                        1.0 if rg_slot > 0.0 else -1.0
                    )
                    p_1d = _project_with_fixed_slot(
                        pr,
                        slot_idx,
                        pr[slot_idx] + step_1d,
                        p_min,
                        p_max,
                        sum_max,
                        preserve_cap=cap_tight,
                    )
                    ev_1d = _evaluate_leader(
                        p_1d, followers, wholesale, beta, dt, objective
                    )
                    if ev_1d.objective_eur > seed_ev.objective_eur:
                        seed_ev = ev_1d
            if seed_ev.objective_eur > cur_best.objective_eur + 1e-12:
                refined, iters_r, _conv_r = _solve_leader_from_start(
                    seed_ev.prices,
                    followers,
                    wholesale,
                    beta,
                    dt,
                    p_min,
                    p_max,
                    sum_max,
                    objective,
                )
                extra_iters += iters_r
                if refined.objective_eur > cur_best.objective_eur + 1e-11:
                    cur_best = refined
                    improved_any = True
                    pass_improved = True
                    break
            elif _active_signature(ev_pr) != base_sig:
                deferred.append((seed_ev.objective_eur, seed_ev.prices))

        if not pass_improved and deferred:
            deferred.sort(key=lambda item: item[0], reverse=True)
            max_full = 12 if (has_ramp_chp or n <= 12) else 4
            for _sc, pr in deferred[:max_full]:
                refined, iters_r, _conv_r = _solve_leader_from_start(
                    pr,
                    followers,
                    wholesale,
                    beta,
                    dt,
                    p_min,
                    p_max,
                    sum_max,
                    objective,
                )
                extra_iters += iters_r
                if refined.objective_eur > cur_best.objective_eur + 1e-11:
                    cur_best = refined
                    improved_any = True
                    pass_improved = True
                    break

        if not pass_improved:
            break

    return cur_best, extra_iters, improved_any


def _solve_single_block_game(
    followers: Sequence[_FollowerSpec],
    wholesale: Sequence[float],
    beta: float,
    dt: float,
    p_min: Sequence[float],
    p_max: Sequence[float],
    p_avg_max: float | None,
    flat_tariff: float,
    objective: str,
) -> tuple[_LeaderEval, _LeaderEval, int, bool]:
    n = len(wholesale)
    sum_max = (n * p_avg_max) if p_avg_max is not None else None

    flat_prices = [flat_tariff] * n
    baseline_ev = _evaluate_leader(
        flat_prices, followers, wholesale, beta, dt, objective
    )

    # Multi-start feasible initializations:
    # 1. Flat baseline projected onto P (guarantees leader dominance if flat is feasible)
    start_flat = _project_capped_box(flat_prices, p_min, p_max, sum_max)

    # 2. Unshifted Pigouvian marginal-cost start (critical for social_welfare & low-price CHP)
    mc = [wholesale[t] + beta * baseline_ev.aggregate_load_kw[t] for t in range(n)]
    start_pigouvian = _project_capped_box(mc, p_min, p_max, sum_max)

    # 3. Lower-interior start (escapes T=1 & upper-boundary demand-clamped kinks)
    upper_ref = min(p_avg_max, flat_tariff) if p_avg_max is not None else flat_tariff
    start_lower_int = _project_capped_box(
        [
            p_min[t] + 0.25 * max(0.0, min(p_max[t], upper_ref) - p_min[t])
            for t in range(n)
        ],
        p_min,
        p_max,
        sum_max,
    )

    # 4. Upper-boundary start (explores high-price demand-clamped / CHP-saturated basins)
    start_upper = _project_capped_box(p_max, p_min, p_max, sum_max)

    # 5. Marginal-cost signal shifted to cap / midpoint (fast start for capped profit)
    target_mean = (
        p_avg_max
        if p_avg_max is not None
        else 0.5 * (math.fsum(p_min) + math.fsum(p_max)) / n
    )
    mc_mean = math.fsum(mc) / n
    start_shifted = _project_capped_box(
        [mc[t] + (target_mean - mc_mean) for t in range(n)], p_min, p_max, sum_max
    )

    # Deduplicate identical projected starts (e.g. tight box p_min == p_max)
    raw_starts = [
        start_flat,
        start_pigouvian,
        start_lower_int,
        start_upper,
        start_shifted,
    ]
    starts: list[list[float]] = []
    for st in raw_starts:
        if not any(
            max(abs(st[t] - prev[t]) for t in range(n)) <= 1e-9 for prev in starts
        ):
            starts.append(st)

    best_ev: _LeaderEval | None = None
    best_iters = 0
    best_conv = False
    best_pg = float("inf")

    for st in starts:
        cand_ev, iters, conv = _solve_leader_from_start(
            st, followers, wholesale, beta, dt, p_min, p_max, sum_max, objective
        )
        pg_c_proj = _project_capped_box(
            [cand_ev.prices[t] + cand_ev.gradient[t] for t in range(n)],
            p_min,
            p_max,
            sum_max,
        )
        cand_pg = max(
            (abs(pg_c_proj[t] - cand_ev.prices[t]) for t in range(n)), default=0.0
        )
        if best_ev is None:
            is_better = True
        else:
            obj_tol = 1e-12 * max(1.0, abs(best_ev.objective_eur))
            if cand_ev.objective_eur > best_ev.objective_eur + obj_tol:
                is_better = True
            elif abs(cand_ev.objective_eur - best_ev.objective_eur) <= obj_tol:
                is_better = (conv and not best_conv) or (
                    conv == best_conv and cand_pg < best_pg
                )
            else:
                is_better = False
        if is_better:
            best_ev = cand_ev
            best_iters = iters
            best_conv = conv
            best_pg = cand_pg

    assert best_ev is not None
    # Post-convergence opposite-side kink-crossing probe for bimodal CHP / demand kinks
    probed_ev, probe_iters, improved = _probe_opposite_kink_basins(
        best_ev, followers, wholesale, beta, dt, p_min, p_max, sum_max, objective
    )
    if improved:
        best_ev = probed_ev
        best_iters += probe_iters
        best_conv = False

    # Targeted kink & coupled-kink polish if not yet cleanly converged (or if
    # ramp-coupled CHP left non-zero projected gradient on a coupled kink)
    has_ramp_chp_blk = any(
        spec.chp is not None
        and spec.chp.dispatch_mode == "power_led"
        and spec.chp.ramp_cost_eur_per_kw2 > 0.0
        for spec in followers
    )
    if (not best_conv or has_ramp_chp_blk) and n <= 64:
        pg_target = _project_capped_box(
            [best_ev.prices[t] + best_ev.gradient[t] for t in range(n)],
            p_min,
            p_max,
            sum_max,
        )
        pg_norm = max(
            (abs(pg_target[t] - best_ev.prices[t]) for t in range(n)), default=0.0
        )
        if pg_norm > 1e-10:
            for _p_round in range(3):
                prev_obj = best_ev.objective_eur
                bfgs_ev, bfgs_iters = _bfgs_sqp_kink_polish(
                    best_ev,
                    followers,
                    wholesale,
                    beta,
                    dt,
                    p_min,
                    p_max,
                    sum_max,
                    objective,
                )
                best_iters += bfgs_iters
                if bfgs_ev.objective_eur > best_ev.objective_eur:
                    best_ev = bfgs_ev
                polished = _kink_polish_leader(
                    best_ev,
                    followers,
                    wholesale,
                    beta,
                    dt,
                    p_min,
                    p_max,
                    sum_max,
                    objective,
                )
                if polished.objective_eur > best_ev.objective_eur:
                    best_ev = polished
                cand_final, iters_f, conv_f = _solve_leader_from_start(
                    best_ev.prices,
                    followers,
                    wholesale,
                    beta,
                    dt,
                    p_min,
                    p_max,
                    sum_max,
                    objective,
                )
                if cand_final.objective_eur >= best_ev.objective_eur - 1e-13:
                    best_ev = cand_final
                    best_iters += iters_f
                    best_conv = best_conv or conv_f
                if best_ev.objective_eur - prev_obj <= 1e-12:
                    break
            # Verify Clarke stationarity across all coordinates (smooth + kink)
            if not best_conv:
                nu_final = _estimate_cap_multiplier(
                    best_ev.prices,
                    best_ev.gradient,
                    p_min,
                    p_max,
                    sum_max,
                    set(),
                )
                clarke_ok = True
                for t in range(n):
                    pt = best_ev.prices[t]
                    gt = best_ev.gradient[t]
                    if pt <= p_min[t] + 1e-8:
                        if gt > nu_final + 1e-5:
                            clarke_ok = False
                            break
                    elif pt >= p_max[t] - 1e-8:
                        if gt < nu_final - 1e-5:
                            clarke_ok = False
                            break
                    elif abs(gt - nu_final) > 1e-5:
                        p_l = list(best_ev.prices)
                        p_r = list(best_ev.prices)
                        p_l[t] = max(p_min[t], pt - 1e-8)
                        p_r[t] = min(p_max[t], pt + 1e-8)
                        g_l = _evaluate_leader(
                            p_l, followers, wholesale, beta, dt, objective
                        ).gradient[t]
                        g_r = _evaluate_leader(
                            p_r, followers, wholesale, beta, dt, objective
                        ).gradient[t]
                        if not (g_l >= nu_final - 1e-5 and g_r <= nu_final + 1e-5):
                            clarke_ok = False
                            break
                if clarke_ok:
                    best_conv = True
        else:
            best_conv = True

    # Verify dominance against projected flat baseline (never worse than feasible flat)
    flat_is_feasible = all(
        p_min[t] - 1e-12 <= flat_tariff <= p_max[t] + 1e-12 for t in range(n)
    ) and (sum_max is None or n * flat_tariff <= sum_max + 1e-12)
    if flat_is_feasible and baseline_ev.objective_eur > best_ev.objective_eur:
        best_ev = baseline_ev
        best_conv = True

    return best_ev, baseline_ev, best_iters, best_conv


def _slice_follower_spec(
    raw: Mapping[str, Any],
    start: int,
    end: int,
    block_idx: int,
    num_blocks: int,
    full_horizon: int,
    timestep_hours: float,
    default_grid_co2: float,
    default_id: str,
) -> _FollowerSpec:
    block_len = end - start
    sliced: dict[str, Any] = {
        "household_id": raw.get("household_id", default_id),
        "enforce_energy_conservation": raw.get("enforce_energy_conservation", True),
        "grid_co2_kg_per_kwh": raw.get("grid_co2_kg_per_kwh", default_grid_co2),
    }

    for seq_key in (
        "preferred_demand_kw",
        "min_demand_kw",
        "max_demand_kw",
        "discomfort_weight",
        "baseload_kw",
        "pv_generation_kw",
    ):
        val = raw.get(seq_key)
        if val is None:
            continue
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            sliced[seq_key] = val
        elif isinstance(val, Sequence) and not isinstance(val, (str, bytes)):
            if len(val) != full_horizon:
                raise ValueError(
                    f"{default_id}.{seq_key} must have length {full_horizon}, got {len(val)}"
                )
            sliced[seq_key] = list(val[start:end])
        else:
            raise ValueError(f"{default_id}.{seq_key} must be a float or sequence")

    # Handle target_energy_kwh for sliced block:
    # If daily_target_energy_kwh is provided, pick block index; else if scalar
    # target_energy_kwh is provided over the full horizon, scale proportionally
    # to block preferred demand; else default to block preferred demand sum.
    daily_targets = raw.get("daily_target_energy_kwh")
    if daily_targets is not None:
        if isinstance(daily_targets, (str, bytes)) or not isinstance(
            daily_targets, Sequence
        ):
            raise ValueError(f"{default_id}.daily_target_energy_kwh must be a sequence")
        if len(daily_targets) != num_blocks:
            raise ValueError(
                f"{default_id}.daily_target_energy_kwh must have one entry per block "
                f"({num_blocks}), got {len(daily_targets)}"
            )
        sliced["target_energy_kwh"] = daily_targets[block_idx]
    elif raw.get("target_energy_kwh") is not None:
        total_target = _as_finite_float(
            raw["target_energy_kwh"], f"{default_id}.target_energy_kwh"
        )
        full_pref = _as_float_sequence(
            raw.get("preferred_demand_kw"),
            full_horizon,
            f"{default_id}.preferred_demand_kw",
        )
        full_pref_kwh = math.fsum(full_pref) * timestep_hours
        block_pref_kwh = math.fsum(full_pref[start:end]) * timestep_hours
        if full_pref_kwh > 1e-12:
            raw_block_target = total_target * (block_pref_kwh / full_pref_kwh)
        else:
            raw_block_target = total_target * (block_len / full_horizon)
        # Clamp to block's feasible energy range
        blk_min = _as_float_sequence(
            sliced.get("min_demand_kw", 0.0), block_len, f"{default_id}.min_demand_kw"
        )
        if "max_demand_kw" in sliced:
            blk_max = _as_float_sequence(
                sliced["max_demand_kw"], block_len, f"{default_id}.max_demand_kw"
            )
        else:
            blk_pref = _as_float_sequence(
                sliced["preferred_demand_kw"],
                block_len,
                f"{default_id}.preferred_demand_kw",
            )
            blk_max = tuple(
                max(2.0 * blk_pref[i], blk_min[i], 1.0) for i in range(block_len)
            )
        lo_e = math.fsum(blk_min) * timestep_hours
        hi_e = math.fsum(blk_max) * timestep_hours
        sliced["target_energy_kwh"] = min(max(raw_block_target, lo_e), hi_e)

    raw_chp = raw.get("chp")
    if raw_chp is not None:
        if not isinstance(raw_chp, Mapping):
            raise ValueError(f"{default_id}.chp must be a mapping or None")
        chp_copy = dict(raw_chp)
        th = raw_chp.get("thermal_demand_kw")
        if isinstance(th, Sequence) and not isinstance(th, (str, bytes)):
            if len(th) != full_horizon:
                raise ValueError(
                    f"{default_id}.chp.thermal_demand_kw must have length {full_horizon}"
                )
            chp_copy["thermal_demand_kw"] = list(th[start:end])
        sliced["chp"] = chp_copy

    return _parse_follower_spec(
        sliced, block_len, timestep_hours, default_grid_co2, default_id
    )


# ---------------------------------------------------------------------------
# Public API 2: Bi-Level Stackelberg Aggregator Game
# ---------------------------------------------------------------------------
def solve_stackelberg_aggregator_game(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Solve the bi-level Stackelberg dynamic-pricing game for a residential HEMS
    community and produce a baseline-delta scorecard against a flat tariff.

    Args:
        payload: Dict with ``wholesale_prices_eur_per_kwh`` (EUR/kWh),
            ``households`` (non-empty list of follower specs), optional
            ``congestion_weight_eur_per_kw2h`` (EUR/(kW*kWh)),
            ``p_min_eur_per_kwh`` / ``p_max_eur_per_kwh`` (EUR/kWh, scalar or
            per-step), ``p_avg_max_eur_per_kwh`` (optional consumer-protection
            average-price cap), ``flat_tariff_eur_per_kwh`` (optional baseline
            flat tariff), ``objective`` (``"profit"`` or ``"social_welfare"``),
            ``timestep_hours`` (h), ``grid_co2_kg_per_kwh`` (kgCO2/kWh), and
            optional ``block_hours`` (h, e.g. 24 for 8,760h annual multi-day
            runs).

    Returns:
        Dict with equilibrium retail prices, aggregate load, leader profit &
        social welfare, follower KKT diagnostics, per-household results, and a
        comprehensive ``scorecard`` comparing Stackelberg dynamic pricing
        against the flat-tariff baseline.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")

    raw_wholesale = payload.get("wholesale_prices_eur_per_kwh")
    if isinstance(raw_wholesale, (str, bytes)) or not isinstance(
        raw_wholesale, Sequence
    ):
        raise ValueError(
            "wholesale_prices_eur_per_kwh must be a non-empty sequence of floats"
        )
    horizon = len(raw_wholesale)
    if horizon == 0:
        raise ValueError("wholesale_prices_eur_per_kwh must be non-empty")
    wholesale = _as_float_sequence(
        raw_wholesale, horizon, "wholesale_prices_eur_per_kwh"
    )

    raw_households = payload.get("households")
    if isinstance(raw_households, (str, bytes)) or not isinstance(
        raw_households, Sequence
    ):
        raise ValueError("households must be a non-empty sequence of mappings")
    num_households = len(raw_households)
    if num_households == 0:
        raise ValueError("households must be non-empty")
    for idx, hh in enumerate(raw_households):
        if not isinstance(hh, Mapping):
            raise ValueError(f"households[{idx}] must be a mapping")

    dt = _as_finite_float(
        payload.get("timestep_hours", _DEFAULT_TIMESTEP_HOURS), "timestep_hours"
    )
    if dt <= 0.0:
        raise ValueError(f"timestep_hours must be > 0, got {dt}")

    beta = _as_finite_float(
        payload.get("congestion_weight_eur_per_kw2h", _DEFAULT_CONGESTION_WEIGHT),
        "congestion_weight_eur_per_kw2h",
    )
    if beta < 0.0:
        raise ValueError(f"congestion_weight_eur_per_kw2h must be >= 0, got {beta}")

    objective = str(payload.get("objective", "profit")).lower()
    if objective not in ("profit", "social_welfare"):
        raise ValueError(
            f"Unsupported objective {objective!r}; expected 'profit' or 'social_welfare'"
        )

    grid_co2 = _as_finite_float(
        payload.get("grid_co2_kg_per_kwh", _DEFAULT_GRID_CO2_KG_PER_KWH),
        "grid_co2_kg_per_kwh",
    )
    if grid_co2 < 0.0:
        raise ValueError(f"grid_co2_kg_per_kwh must be >= 0, got {grid_co2}")

    p_min = _as_float_sequence(
        payload.get("p_min_eur_per_kwh", _DEFAULT_P_MIN_EUR_PER_KWH),
        horizon,
        "p_min_eur_per_kwh",
    )
    p_max = _as_float_sequence(
        payload.get("p_max_eur_per_kwh", _DEFAULT_P_MAX_EUR_PER_KWH),
        horizon,
        "p_max_eur_per_kwh",
    )
    for t in range(horizon):
        if p_max[t] < p_min[t] - _EPS:
            raise ValueError(
                f"p_max_eur_per_kwh[{t}] ({p_max[t]}) < p_min_eur_per_kwh[{t}] ({p_min[t]})"
            )
    p_max = tuple(max(p_min[t], p_max[t]) for t in range(horizon))

    raw_cap = payload.get("p_avg_max_eur_per_kwh")
    p_avg_max: float | None = (
        None if raw_cap is None else _as_finite_float(raw_cap, "p_avg_max_eur_per_kwh")
    )

    # Determine horizon block partitioning (single block or multi-day blocks)
    raw_block_hours = payload.get("block_hours")
    if raw_block_hours is None:
        block_ranges = [(0, horizon)]
    else:
        block_hours = _as_finite_float(raw_block_hours, "block_hours")
        if block_hours <= 0.0:
            raise ValueError(f"block_hours must be > 0, got {block_hours}")
        steps_per_block = int(round(block_hours / dt))
        if steps_per_block <= 0 or abs(steps_per_block * dt - block_hours) > 1e-9:
            raise ValueError(
                f"block_hours ({block_hours}) must be a positive integer multiple of timestep_hours ({dt})"
            )
        block_ranges = [
            (s, min(s + steps_per_block, horizon))
            for s in range(0, horizon, steps_per_block)
        ]

    # Validate average-price cap feasibility on every block
    if p_avg_max is not None:
        for b_start, b_end in block_ranges:
            b_len = b_end - b_start
            avg_p_min = math.fsum(p_min[b_start:b_end]) / b_len
            if p_avg_max < avg_p_min - 1e-12:
                raise ValueError(
                    f"p_avg_max_eur_per_kwh ({p_avg_max:.6f}) is below average "
                    f"p_min_eur_per_kwh ({avg_p_min:.6f}) on steps [{b_start}, {b_end})"
                )

    # Determine flat-tariff baseline
    raw_flat = payload.get("flat_tariff_eur_per_kwh")
    if raw_flat is not None:
        flat_tariff = _as_finite_float(raw_flat, "flat_tariff_eur_per_kwh")
    else:
        max_lo = max(p_min)
        min_hi = min(p_max)
        if p_avg_max is not None:
            if max_lo <= min_hi:
                flat_tariff = min(max(p_avg_max, max_lo), min_hi)
            else:
                flat_tariff = p_avg_max
        else:
            flat_tariff = 0.5 * (math.fsum(p_min) + math.fsum(p_max)) / horizon
            if max_lo <= min_hi:
                flat_tariff = min(max(flat_tariff, max_lo), min_hi)

    # Solve each block and stitch full horizon series
    eq_prices: list[float] = []
    eq_agg_load: list[float] = []
    base_agg_load: list[float] = []

    leader_profit_blocks: list[float] = []
    leader_obj_blocks: list[float] = []
    welfare_blocks: list[float] = []
    base_profit_blocks: list[float] = []
    base_obj_blocks: list[float] = []
    base_welfare_blocks: list[float] = []

    total_iterations = 0
    all_converged = True
    max_follower_kkt = 0.0
    max_pg_norm = 0.0

    # Per-household accumulators across blocks
    hh_eq_series: list[dict[str, list[float]]] = [
        {
            "shiftable_demand_kw": [],
            "net_grid_import_kw": [],
            "chp_electric_kw": [],
            "chp_thermal_kw": [],
            "chp_heat_utilized_kw": [],
            "chp_heat_dumped_kw": [],
            "aux_boiler_thermal_kw": [],
        }
        for _ in range(num_households)
    ]
    hh_eq_scalars: list[dict[str, float]] = [
        {
            "chp_fuel_kwh": 0.0,
            "aux_boiler_fuel_kwh": 0.0,
            "electricity_bill_eur": 0.0,
            "discomfort_cost_eur": 0.0,
            "chp_fuel_cost_eur": 0.0,
            "aux_boiler_fuel_cost_eur": 0.0,
            "chp_om_cost_eur": 0.0,
            "chp_modulation_cost_eur": 0.0,
            "chp_ramp_cost_eur": 0.0,
            "chp_startup_cost_eur": 0.0,
            "chp_startup_events": 0.0,
            "total_chp_and_heat_cost_eur": 0.0,
            "total_objective_eur": 0.0,
            "total_cost_with_startup_eur": 0.0,
            "co2_grid_kg": 0.0,
            "co2_fuel_kg": 0.0,
            "co2_total_kg": 0.0,
            "target_energy_kwh": 0.0,
            "energy_balance_error_kwh": 0.0,
            "max_kkt_residual": 0.0,
            "demand_kkt_residual": 0.0,
            "chp_kkt_residual": 0.0,
        }
        for _ in range(num_households)
    ]
    hh_base_scalars: list[dict[str, float]] = [
        {
            "electricity_bill_eur": 0.0,
            "discomfort_cost_eur": 0.0,
            "total_chp_and_heat_cost_eur": 0.0,
            "total_objective_eur": 0.0,
            "chp_electric_kwh": 0.0,
            "chp_thermal_kwh": 0.0,
            "chp_fuel_kwh": 0.0,
            "aux_boiler_fuel_kwh": 0.0,
            "co2_total_kg": 0.0,
        }
        for _ in range(num_households)
    ]
    hh_ids: list[str] = [""] * num_households
    hh_last_lambda: list[float] = [0.0] * num_households

    for b_idx, (b_start, b_end) in enumerate(block_ranges):
        b_len = b_end - b_start
        b_wholesale = wholesale[b_start:b_end]
        b_p_min = p_min[b_start:b_end]
        b_p_max = p_max[b_start:b_end]

        if len(block_ranges) == 1:
            b_followers = [
                _parse_follower_spec(hh, horizon, dt, grid_co2, f"household_{idx + 1}")
                for idx, hh in enumerate(raw_households)
            ]
        else:
            b_followers = [
                _slice_follower_spec(
                    hh,
                    b_start,
                    b_end,
                    b_idx,
                    len(block_ranges),
                    horizon,
                    dt,
                    grid_co2,
                    f"household_{idx + 1}",
                )
                for idx, hh in enumerate(raw_households)
            ]

        eq_ev, base_ev, iters, conv = _solve_single_block_game(
            b_followers,
            b_wholesale,
            beta,
            dt,
            b_p_min,
            b_p_max,
            p_avg_max,
            flat_tariff,
            objective,
        )

        eq_prices.extend(eq_ev.prices)
        eq_agg_load.extend(eq_ev.aggregate_load_kw)
        base_agg_load.extend(base_ev.aggregate_load_kw)

        leader_profit_blocks.append(eq_ev.leader_profit_eur)
        leader_obj_blocks.append(eq_ev.objective_eur)
        welfare_blocks.append(eq_ev.social_welfare_eur)
        base_profit_blocks.append(base_ev.leader_profit_eur)
        base_obj_blocks.append(base_ev.objective_eur)
        base_welfare_blocks.append(base_ev.social_welfare_eur)

        total_iterations += iters
        all_converged = all_converged and conv

        sum_max_blk = (b_len * p_avg_max) if p_avg_max is not None else None
        pg_proj = _project_capped_box(
            [eq_ev.prices[t] + eq_ev.gradient[t] for t in range(b_len)],
            b_p_min,
            b_p_max,
            sum_max_blk,
        )
        pg_blk = max(
            (abs(pg_proj[t] - eq_ev.prices[t]) for t in range(b_len)), default=0.0
        )
        max_pg_norm = max(max_pg_norm, pg_blk)

        for i in range(num_households):
            fe = eq_ev.follower_evals[i]
            fb = base_ev.follower_evals[i]
            hh_ids[i] = fe.spec.household_id
            hh_last_lambda[i] = fe.demand.lagrange_multiplier
            max_follower_kkt = max(
                max_follower_kkt, fe.max_kkt_residual, fb.max_kkt_residual
            )

            ser = hh_eq_series[i]
            ser["shiftable_demand_kw"].extend(fe.demand.demand_kw)
            ser["net_grid_import_kw"].extend(fe.net_grid_import_kw)
            ser["chp_electric_kw"].extend(fe.chp.electric_kw)
            ser["chp_thermal_kw"].extend(fe.chp.thermal_kw)
            ser["chp_heat_utilized_kw"].extend(fe.chp.heat_utilized_kw)
            ser["chp_heat_dumped_kw"].extend(fe.chp.heat_dumped_kw)
            ser["aux_boiler_thermal_kw"].extend(fe.chp.aux_boiler_thermal_kw)

            sc = hh_eq_scalars[i]
            sc["chp_fuel_kwh"] += fe.chp.chp_fuel_kwh
            sc["aux_boiler_fuel_kwh"] += fe.chp.aux_boiler_fuel_kwh
            sc["electricity_bill_eur"] += fe.electricity_bill_eur
            sc["discomfort_cost_eur"] += fe.discomfort_cost_eur
            sc["chp_fuel_cost_eur"] += fe.chp.chp_fuel_cost_eur
            sc["aux_boiler_fuel_cost_eur"] += fe.chp.aux_boiler_fuel_cost_eur
            sc["chp_om_cost_eur"] += fe.chp.chp_om_cost_eur
            sc["chp_modulation_cost_eur"] += fe.chp.chp_modulation_cost_eur
            sc["chp_ramp_cost_eur"] += fe.chp.chp_ramp_cost_eur
            sc["chp_startup_cost_eur"] += fe.chp.chp_startup_cost_eur
            sc["chp_startup_events"] += float(fe.chp.chp_startup_events)
            sc["total_chp_and_heat_cost_eur"] += fe.chp.total_chp_and_heat_cost_eur
            sc["total_objective_eur"] += fe.total_objective_eur
            sc["total_cost_with_startup_eur"] += fe.total_cost_with_startup_eur
            sc["co2_grid_kg"] += fe.co2_grid_kg
            sc["co2_fuel_kg"] += fe.chp.co2_fuel_kg
            sc["co2_total_kg"] += fe.co2_total_kg
            sc["target_energy_kwh"] += fe.spec.target_energy_kwh
            sc["energy_balance_error_kwh"] = max(
                sc["energy_balance_error_kwh"], fe.demand.energy_balance_error_kwh
            )
            sc["max_kkt_residual"] = max(sc["max_kkt_residual"], fe.max_kkt_residual)
            sc["demand_kkt_residual"] = max(
                sc["demand_kkt_residual"], fe.demand.kkt_residual
            )
            sc["chp_kkt_residual"] = max(sc["chp_kkt_residual"], fe.chp.kkt_residual)

            bs = hh_base_scalars[i]
            bs["electricity_bill_eur"] += fb.electricity_bill_eur
            bs["discomfort_cost_eur"] += fb.discomfort_cost_eur
            bs["total_chp_and_heat_cost_eur"] += fb.chp.total_chp_and_heat_cost_eur
            bs["total_objective_eur"] += fb.total_objective_eur
            bs["chp_electric_kwh"] += math.fsum(fb.chp.electric_kw) * dt
            bs["chp_thermal_kwh"] += math.fsum(fb.chp.thermal_kw) * dt
            bs["chp_fuel_kwh"] += fb.chp.chp_fuel_kwh
            bs["aux_boiler_fuel_kwh"] += fb.chp.aux_boiler_fuel_kwh
            bs["co2_total_kg"] += fb.co2_total_kg

    # Aggregate totals with math.fsum
    leader_profit = math.fsum(leader_profit_blocks)
    leader_objective = math.fsum(leader_obj_blocks)
    social_welfare = math.fsum(welfare_blocks)
    base_profit = math.fsum(base_profit_blocks)
    base_objective = math.fsum(base_obj_blocks)
    base_welfare = math.fsum(base_welfare_blocks)

    avg_price = math.fsum(eq_prices) / horizon
    cap_active = p_avg_max is not None and avg_price >= p_avg_max - 1e-7

    # Per-household outputs & Individual Rationality (bill-cap protection)
    households_out: list[dict[str, Any]] = []
    per_hh_deltas: list[dict[str, Any]] = []
    rebates: list[float] = []
    raw_ir_all = True
    prot_ir_all = True
    needing_cap_count = 0

    for i in range(num_households):
        sc = hh_eq_scalars[i]
        bs = hh_base_scalars[i]
        ser = hh_eq_series[i]

        bill_flat = bs["electricity_bill_eur"]
        bill_raw = sc["electricity_bill_eur"]
        cost_flat = bs["total_objective_eur"]
        cost_raw = sc["total_objective_eur"]

        # Bill-cap protection ensures no household is worse off in EITHER
        # total cost (bill + discomfort + CHP/heat) OR electricity bill.
        rebate = max(0.0, cost_raw - cost_flat, bill_raw - bill_flat)
        if rebate > 1e-12:
            needing_cap_count += 1
        bill_prot = bill_raw - rebate
        cost_prot = cost_raw - rebate

        raw_ir_ok = (cost_raw <= cost_flat + 1e-9) and (bill_raw <= bill_flat + 1e-9)
        prot_ir_ok = (cost_prot <= cost_flat + 1e-9) and (bill_prot <= bill_flat + 1e-9)
        raw_ir_all = raw_ir_all and raw_ir_ok
        prot_ir_all = prot_ir_all and prot_ir_ok
        rebates.append(rebate)

        chp_elec_eq_kwh = math.fsum(ser["chp_electric_kw"]) * dt
        chp_th_eq_kwh = math.fsum(ser["chp_thermal_kw"]) * dt

        households_out.append(
            {
                "household_id": hh_ids[i],
                "timestep_hours": dt,
                "shiftable_demand_kw": ser["shiftable_demand_kw"],
                "net_grid_import_kw": ser["net_grid_import_kw"],
                "chp_electric_kw": ser["chp_electric_kw"],
                "chp_thermal_kw": ser["chp_thermal_kw"],
                "chp_heat_utilized_kw": ser["chp_heat_utilized_kw"],
                "chp_heat_dumped_kw": ser["chp_heat_dumped_kw"],
                "aux_boiler_thermal_kw": ser["aux_boiler_thermal_kw"],
                "chp_fuel_kwh": sc["chp_fuel_kwh"],
                "aux_boiler_fuel_kwh": sc["aux_boiler_fuel_kwh"],
                "total_fuel_kwh": sc["chp_fuel_kwh"] + sc["aux_boiler_fuel_kwh"],
                "electricity_bill_eur": bill_raw,
                "bill_cap_rebate_eur": rebate,
                "protected_electricity_bill_eur": bill_prot,
                "discomfort_cost_eur": sc["discomfort_cost_eur"],
                "total_chp_and_heat_cost_eur": sc["total_chp_and_heat_cost_eur"],
                "total_objective_eur": cost_raw,
                "protected_total_objective_eur": cost_prot,
                "total_cost_with_startup_eur": sc["total_cost_with_startup_eur"],
                "chp_startup_events": int(round(sc["chp_startup_events"])),
                "co2_grid_kg": sc["co2_grid_kg"],
                "co2_fuel_kg": sc["co2_fuel_kg"],
                "co2_total_kg": sc["co2_total_kg"],
                "total_shiftable_energy_kwh": math.fsum(ser["shiftable_demand_kw"])
                * dt,
                "target_energy_kwh": sc["target_energy_kwh"],
                "energy_balance_error_kwh": sc["energy_balance_error_kwh"],
                "lagrange_multiplier_eur_per_kwh": hh_last_lambda[i],
                "demand_kkt_residual": sc["demand_kkt_residual"],
                "chp_kkt_residual": sc["chp_kkt_residual"],
                "max_kkt_residual": sc["max_kkt_residual"],
                "individual_rationality_raw_satisfied": raw_ir_ok,
                "individual_rationality_protected_satisfied": prot_ir_ok,
            }
        )

        per_hh_deltas.append(
            {
                "household_id": hh_ids[i],
                "bill_flat_eur": bill_flat,
                "bill_stackelberg_raw_eur": bill_raw,
                "bill_cap_rebate_eur": rebate,
                "bill_stackelberg_protected_eur": bill_prot,
                "bill_savings_raw_eur": bill_flat - bill_raw,
                "bill_savings_protected_eur": bill_flat - bill_prot,
                "total_cost_flat_eur": cost_flat,
                "total_cost_stackelberg_raw_eur": cost_raw,
                "total_cost_stackelberg_protected_eur": cost_prot,
                "discomfort_cost_eur": sc["discomfort_cost_eur"],
                "chp_electric_flat_kwh": bs["chp_electric_kwh"],
                "chp_electric_stackelberg_kwh": chp_elec_eq_kwh,
                "chp_thermal_stackelberg_kwh": chp_th_eq_kwh,
                "fuel_flat_kwh": bs["chp_fuel_kwh"] + bs["aux_boiler_fuel_kwh"],
                "fuel_stackelberg_kwh": sc["chp_fuel_kwh"] + sc["aux_boiler_fuel_kwh"],
                "co2_flat_kg": bs["co2_total_kg"],
                "co2_stackelberg_kg": sc["co2_total_kg"],
                "individual_rationality_raw_satisfied": raw_ir_ok,
                "individual_rationality_protected_satisfied": prot_ir_ok,
            }
        )

    # Community scorecard metrics
    par_flat = _compute_par(base_agg_load)
    par_eq = _compute_par(eq_agg_load)
    par_red_pct = 100.0 * (par_flat - par_eq) / par_flat if par_flat > 1e-12 else 0.0

    peak_flat = max(base_agg_load)
    peak_eq = max(eq_agg_load)
    peak_red_kw = peak_flat - peak_eq
    peak_red_pct = 100.0 * peak_red_kw / peak_flat if peak_flat > 1e-12 else 0.0

    agg_bill_flat = math.fsum(bs["electricity_bill_eur"] for bs in hh_base_scalars)
    agg_bill_raw = math.fsum(sc["electricity_bill_eur"] for sc in hh_eq_scalars)
    total_rebates = math.fsum(rebates)
    agg_bill_prot = agg_bill_raw - total_rebates
    agg_discomfort = math.fsum(sc["discomfort_cost_eur"] for sc in hh_eq_scalars)

    chp_elec_flat_kwh = math.fsum(bs["chp_electric_kwh"] for bs in hh_base_scalars)
    chp_elec_eq_kwh_tot = math.fsum(
        math.fsum(ser["chp_electric_kw"]) * dt for ser in hh_eq_series
    )
    chp_th_flat_kwh = math.fsum(bs["chp_thermal_kwh"] for bs in hh_base_scalars)
    chp_th_eq_kwh_tot = math.fsum(
        math.fsum(ser["chp_thermal_kw"]) * dt for ser in hh_eq_series
    )
    chp_fuel_flat = math.fsum(bs["chp_fuel_kwh"] for bs in hh_base_scalars)
    chp_fuel_eq = math.fsum(sc["chp_fuel_kwh"] for sc in hh_eq_scalars)
    boiler_fuel_flat = math.fsum(bs["aux_boiler_fuel_kwh"] for bs in hh_base_scalars)
    boiler_fuel_eq = math.fsum(sc["aux_boiler_fuel_kwh"] for sc in hh_eq_scalars)

    co2_flat = math.fsum(bs["co2_total_kg"] for bs in hh_base_scalars)
    co2_eq = math.fsum(sc["co2_total_kg"] for sc in hh_eq_scalars)

    dominance_gain = leader_objective - base_objective
    dominance_ok = dominance_gain >= -1e-9

    scorecard: dict[str, Any] = {
        "aggregator_profit_flat_eur": base_profit,
        "aggregator_profit_stackelberg_eur": leader_profit,
        "aggregator_profit_delta_eur": leader_profit - base_profit,
        "aggregator_profit_after_bill_cap_rebates_eur": leader_profit - total_rebates,
        "social_welfare_flat_eur": base_welfare,
        "social_welfare_stackelberg_eur": social_welfare,
        "social_welfare_delta_eur": social_welfare - base_welfare,
        "aggregate_household_bill_flat_eur": agg_bill_flat,
        "aggregate_household_bill_stackelberg_raw_eur": agg_bill_raw,
        "aggregate_household_bill_stackelberg_protected_eur": agg_bill_prot,
        "aggregate_household_bill_savings_raw_eur": agg_bill_flat - agg_bill_raw,
        "aggregate_household_bill_savings_protected_eur": agg_bill_flat - agg_bill_prot,
        "total_bill_cap_rebate_eur": total_rebates,
        "aggregate_discomfort_cost_eur": agg_discomfort,
        "par_flat": par_flat,
        "par_stackelberg": par_eq,
        "par_reduction_pct": par_red_pct,
        "feeder_peak_flat_kw": peak_flat,
        "feeder_peak_stackelberg_kw": peak_eq,
        "feeder_peak_reduction_kw": peak_red_kw,
        "feeder_peak_reduction_pct": peak_red_pct,
        "chp_electric_generation_flat_kwh": chp_elec_flat_kwh,
        "chp_electric_generation_stackelberg_kwh": chp_elec_eq_kwh_tot,
        "chp_thermal_generation_flat_kwh": chp_th_flat_kwh,
        "chp_thermal_generation_stackelberg_kwh": chp_th_eq_kwh_tot,
        "chp_fuel_flat_kwh": chp_fuel_flat,
        "chp_fuel_stackelberg_kwh": chp_fuel_eq,
        "aux_boiler_fuel_flat_kwh": boiler_fuel_flat,
        "aux_boiler_fuel_stackelberg_kwh": boiler_fuel_eq,
        "total_fuel_delta_kwh": (chp_fuel_eq + boiler_fuel_eq)
        - (chp_fuel_flat + boiler_fuel_flat),
        "co2_flat_kg": co2_flat,
        "co2_stackelberg_kg": co2_eq,
        "co2_delta_kg": co2_eq - co2_flat,
        "individual_rationality_raw_all_satisfied": raw_ir_all,
        "individual_rationality_protected_all_satisfied": prot_ir_all,
        "households_needing_bill_cap_count": needing_cap_count,
        "per_household_deltas": per_hh_deltas,
    }

    return {
        "objective": objective,
        "timestep_hours": dt,
        "horizon_steps": horizon,
        "num_households": num_households,
        "num_blocks": len(block_ranges),
        "equilibrium_prices_eur_per_kwh": eq_prices,
        "flat_tariff_eur_per_kwh": flat_tariff,
        "average_price_eur_per_kwh": avg_price,
        "average_price_cap_eur_per_kwh": p_avg_max,
        "average_price_cap_active": cap_active,
        "aggregate_net_load_kw": eq_agg_load,
        "baseline_aggregate_net_load_kw": base_agg_load,
        "leader_profit_eur": leader_profit,
        "leader_objective_eur": leader_objective,
        "social_welfare_eur": social_welfare,
        "baseline_leader_profit_eur": base_profit,
        "baseline_social_welfare_eur": base_welfare,
        "leader_dominance_gain_eur": dominance_gain,
        "leader_dominance_satisfied": dominance_ok,
        "max_follower_kkt_residual": max_follower_kkt,
        "leader_projected_gradient_norm": max_pg_norm,
        "converged": all_converged,
        "iterations": total_iterations,
        "households": households_out,
        "scorecard": scorecard,
    }
