"""Two-stage stochastic and CVaR-constrained BESS/microgrid dispatch engine.

Pure calculation module (no DB access, no I/O, no framework imports).
All public entrypoints are deterministic dict-in / dict-out functions backed by
a sparse SciPy HiGHS linear program.

Formulation overview
--------------------
Given a discrete scenario tree ``s in {0, ..., S-1}`` with strictly positive
probabilities ``p_s`` summing to 1 over horizon ``t in {0, ..., T-1}`` with step
duration ``dt_hours``:

- **First-stage (here-and-now, non-anticipative across all scenarios):**
  Day-ahead market buy ``p_da_buy[t] >= 0`` and sell ``p_da_sell[t] >= 0``
  bounded by ``grid_import_limit_kw`` and ``grid_export_limit_kw``.
- **Second-stage (wait-and-see recourse per scenario ``s``):**
  Physical net grid flow ``p_net_grid[s, t] in [-P_exp_max, +P_imp_max]``,
  dual-price BRP imbalance deficit ``p_imb_up[s, t] >= 0`` and surplus
  ``p_imb_dn[s, t] >= 0``, battery charge ``p_ch[s, t]`` / discharge
  ``p_dis[s, t]`` / end-of-step SoC ``e[s, t]``, optional PV curtailment
  ``p_curt[s, t]``, optional load shedding ``p_shed[s, t]`` at
  ``voll_eur_per_kwh``, and optional per-scenario peak grid import ``p_peak[s]``.
- **Objective (Rockafellar-Uryasev convex combination of expected cost and CVaR):**
  ``min (1 - lambda) * E[cost] + lambda * (eta + (1 / (1 - alpha)) * E[u])``
  subject to ``u_s >= cost_s - eta``, ``u_s >= 0``.

Classical stochastic programming metrics (Birge & Louveaux):
  - ``WS`` (Wait-and-See / perfect foresight): ``E[min_{x, y} cost_s(x, y)]``
  - ``RP`` (Recourse Problem): optimal risk-neutral two-stage expected cost
  - ``EEV`` (Expected Result of EV Solution): expected cost when fixing
    first-stage DA schedule to the deterministic expected-value solution
  - ``WS <= RP <= EEV``, ``EVPI = RP - WS >= 0``, ``VSS = EEV - RP >= 0``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import Bounds as _Bounds  # type: ignore[import-untyped]
from scipy.optimize import (  # type: ignore[import-untyped]
    LinearConstraint as _LinearConstraint,
)
from scipy.optimize import linprog as _linprog  # type: ignore[import-untyped]
from scipy.optimize import milp as _milp  # type: ignore[import-untyped]
from scipy.sparse import csc_matrix as _csc_matrix  # type: ignore[import-untyped]

# ---------------------------------------------------------------------------
# Module-level default constants
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_GRID_IMPORT_LIMIT_KW: float = 1_000.0
_DEFAULT_GRID_EXPORT_LIMIT_KW: float = 1_000.0
_DEFAULT_CHARGE_EFFICIENCY: float = 0.95
_DEFAULT_DISCHARGE_EFFICIENCY: float = 0.95
_DEFAULT_SOC_MIN_FRACTION: float = 0.10
_DEFAULT_SOC_MAX_FRACTION: float = 0.90
_DEFAULT_INITIAL_SOC_FRACTION: float = 0.50
_DEFAULT_SELF_DISCHARGE_RATE: float = 0.0
_DEFAULT_TERMINAL_SOC_MODE: str = "free"
_DEFAULT_DEGRADATION_EUR_PER_KWH: float = 0.0
_DEFAULT_VOLL_EUR_PER_KWH: float = 5.0
_DEFAULT_CURTAILMENT_COST_EUR_PER_KWH: float = 0.0
_DEFAULT_DEMAND_CHARGE_EUR_PER_KW: float = 0.0
_DEFAULT_RISK_AVERSION: float = 0.0
_DEFAULT_CVAR_ALPHA: float = 0.90
_DEFAULT_BLOCK_STEPS: int = 24
_DEFAULT_SOC_CARRYOVER: str = "per_scenario"
_DEFAULT_PARETO_LAMBDAS: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0)

_PROB_SUM_TOL: float = 1e-6
_ZERO_SNAP_TOL: float = 1e-11
_SIMUL_TOL: float = 1e-9
_MILP_REL_GAP: float = 1e-9
_NONNEG_DIFF_TOL: float = 1e-6
_VALID_TERMINAL_MODES: frozenset[str] = frozenset(
    {"free", "cyclic", "at_least_initial"}
)
_VALID_CARRYOVER_MODES: frozenset[str] = frozenset(
    {"per_scenario", "expected", "reset"}
)


# ---------------------------------------------------------------------------
# Internal validated problem representation (immutable)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _BatterySpec:
    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    charge_efficiency: float
    discharge_efficiency: float
    soc_min_kwh: float
    soc_max_kwh: float
    initial_soc_kwh: float
    retention_factor: float
    terminal_soc_mode: str
    degradation_eur_per_kwh: float


@dataclass(frozen=True)
class _ScenarioSpec:
    scenario_id: str
    probability: float
    demand_kw: tuple[float, ...]
    pv_kw: tuple[float, ...]
    da_import_price: tuple[float, ...]
    da_export_price: tuple[float, ...]
    imb_deficit_price: tuple[float, ...]
    imb_surplus_price: tuple[float, ...]


@dataclass(frozen=True)
class _ProblemSpec:
    horizon_steps: int
    dt_hours: float
    grid_import_limit_kw: float
    grid_export_limit_kw: float
    battery: _BatterySpec
    scenarios: tuple[_ScenarioSpec, ...]
    allow_pv_curtailment: bool
    pv_curtailment_cost_eur_per_kwh: float
    allow_load_shedding: bool
    voll_eur_per_kwh: float
    demand_charge_eur_per_kw: float
    risk_aversion: float
    cvar_alpha: float
    cost_budget_eur: float | None
    peak_threshold_kw: float | None


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: object, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _validate_bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _validate_finite_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {result!r})")
    return result


def _validate_positive_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be an integer >= 1")
    return value


def _validate_series(
    value: object,
    name: str,
    *,
    expected_len: int | None = None,
    non_negative: bool = False,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(f"{name} must have length {expected_len} (got {len(value)})")
    out: list[float] = []
    for idx, item in enumerate(value):
        num = _validate_finite_float(item, f"{name}[{idx}]")
        if non_negative and num < 0.0:
            raise ValueError(f"{name}[{idx}] must be >= 0 (got {num})")
        out.append(num)
    return tuple(out)


def _clamp_zero(value: float) -> float:
    if abs(value) <= _ZERO_SNAP_TOL:
        return 0.0
    return value


def _clamp_nonneg_diff(minuend: float, subtrahend: float, label: str) -> float:
    value = minuend - subtrahend
    scale = max(1.0, abs(minuend), abs(subtrahend))
    if value < -_NONNEG_DIFF_TOL * scale:
        raise RuntimeError(
            f"Mathematical invariant violated for {label}: got {value:.6e} < 0"
        )
    return 0.0 if value < 0.0 else value


def _parse_battery(raw: object, dt_hours: float) -> _BatterySpec:
    if raw is None:
        return _BatterySpec(
            capacity_kwh=0.0,
            max_charge_kw=0.0,
            max_discharge_kw=0.0,
            charge_efficiency=_DEFAULT_CHARGE_EFFICIENCY,
            discharge_efficiency=_DEFAULT_DISCHARGE_EFFICIENCY,
            soc_min_kwh=0.0,
            soc_max_kwh=0.0,
            initial_soc_kwh=0.0,
            retention_factor=1.0,
            terminal_soc_mode=_DEFAULT_TERMINAL_SOC_MODE,
            degradation_eur_per_kwh=_DEFAULT_DEGRADATION_EUR_PER_KWH,
        )

    cfg = _require_mapping(raw, "battery")
    capacity_kwh = _validate_finite_float(
        cfg.get("capacity_kwh", 0.0), "battery.capacity_kwh"
    )
    if capacity_kwh < 0.0:
        raise ValueError("battery.capacity_kwh must be >= 0")

    fallback_power = cfg.get("max_power_kw", 0.0)
    max_charge_kw = _validate_finite_float(
        cfg.get("max_charge_kw", fallback_power), "battery.max_charge_kw"
    )
    max_discharge_kw = _validate_finite_float(
        cfg.get("max_discharge_kw", fallback_power), "battery.max_discharge_kw"
    )
    if max_charge_kw < 0.0:
        raise ValueError("battery.max_charge_kw must be >= 0")
    if max_discharge_kw < 0.0:
        raise ValueError("battery.max_discharge_kw must be >= 0")

    charge_eff = _validate_finite_float(
        cfg.get("charge_efficiency", _DEFAULT_CHARGE_EFFICIENCY),
        "battery.charge_efficiency",
    )
    discharge_eff = _validate_finite_float(
        cfg.get("discharge_efficiency", _DEFAULT_DISCHARGE_EFFICIENCY),
        "battery.discharge_efficiency",
    )
    if not (0.0 < charge_eff <= 1.0):
        raise ValueError("battery.charge_efficiency must be in (0, 1]")
    if not (0.0 < discharge_eff <= 1.0):
        raise ValueError("battery.discharge_efficiency must be in (0, 1]")

    soc_min_frac = _validate_finite_float(
        cfg.get("soc_min_fraction", _DEFAULT_SOC_MIN_FRACTION),
        "battery.soc_min_fraction",
    )
    soc_max_frac = _validate_finite_float(
        cfg.get("soc_max_fraction", _DEFAULT_SOC_MAX_FRACTION),
        "battery.soc_max_fraction",
    )
    init_soc_frac = _validate_finite_float(
        cfg.get("initial_soc_fraction", _DEFAULT_INITIAL_SOC_FRACTION),
        "battery.initial_soc_fraction",
    )
    if not (0.0 <= soc_min_frac <= soc_max_frac <= 1.0):
        raise ValueError(
            "battery SoC bounds must satisfy 0 <= soc_min_fraction <= soc_max_fraction <= 1"
        )
    if not (soc_min_frac <= init_soc_frac <= soc_max_frac):
        raise ValueError(
            "battery.initial_soc_fraction must lie within [soc_min_fraction, soc_max_fraction]"
        )

    loss_rate = _validate_finite_float(
        cfg.get("self_discharge_rate_per_hour", _DEFAULT_SELF_DISCHARGE_RATE),
        "battery.self_discharge_rate_per_hour",
    )
    if loss_rate < 0.0:
        raise ValueError("battery.self_discharge_rate_per_hour must be >= 0")
    if loss_rate * dt_hours >= 1.0:
        raise ValueError("battery.self_discharge_rate_per_hour * dt_hours must be < 1")
    retention_factor = 1.0 - loss_rate * dt_hours

    terminal_mode = cfg.get("terminal_soc_mode", _DEFAULT_TERMINAL_SOC_MODE)
    if not isinstance(terminal_mode, str) or terminal_mode not in _VALID_TERMINAL_MODES:
        raise ValueError(
            f"battery.terminal_soc_mode must be one of {sorted(_VALID_TERMINAL_MODES)}"
        )

    degradation = _validate_finite_float(
        cfg.get("degradation_eur_per_kwh", _DEFAULT_DEGRADATION_EUR_PER_KWH),
        "battery.degradation_eur_per_kwh",
    )
    if degradation < 0.0:
        raise ValueError("battery.degradation_eur_per_kwh must be >= 0")

    if capacity_kwh == 0.0:
        max_charge_kw = 0.0
        max_discharge_kw = 0.0
        soc_min_kwh = 0.0
        soc_max_kwh = 0.0
        initial_soc_kwh = 0.0
    else:
        soc_min_kwh = soc_min_frac * capacity_kwh
        soc_max_kwh = soc_max_frac * capacity_kwh
        initial_soc_kwh = init_soc_frac * capacity_kwh

    return _BatterySpec(
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_charge_kw,
        max_discharge_kw=max_discharge_kw,
        charge_efficiency=charge_eff,
        discharge_efficiency=discharge_eff,
        soc_min_kwh=soc_min_kwh,
        soc_max_kwh=soc_max_kwh,
        initial_soc_kwh=initial_soc_kwh,
        retention_factor=retention_factor,
        terminal_soc_mode=terminal_mode,
        degradation_eur_per_kwh=degradation,
    )


def _parse_problem(payload: Mapping[str, Any]) -> _ProblemSpec:
    cfg = _require_mapping(payload, "payload")

    dt_hours = _validate_finite_float(
        cfg.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours"
    )
    if dt_hours <= 0.0:
        raise ValueError("dt_hours must be > 0")

    grid_import_limit_kw = _validate_finite_float(
        cfg.get("grid_import_limit_kw", _DEFAULT_GRID_IMPORT_LIMIT_KW),
        "grid_import_limit_kw",
    )
    grid_export_limit_kw = _validate_finite_float(
        cfg.get("grid_export_limit_kw", _DEFAULT_GRID_EXPORT_LIMIT_KW),
        "grid_export_limit_kw",
    )
    if grid_import_limit_kw < 0.0:
        raise ValueError("grid_import_limit_kw must be >= 0")
    if grid_export_limit_kw < 0.0:
        raise ValueError("grid_export_limit_kw must be >= 0")

    allow_pv_curtailment = _validate_bool(
        cfg.get("allow_pv_curtailment", True), "allow_pv_curtailment"
    )
    pv_curtailment_cost = _validate_finite_float(
        cfg.get(
            "pv_curtailment_cost_eur_per_kwh", _DEFAULT_CURTAILMENT_COST_EUR_PER_KWH
        ),
        "pv_curtailment_cost_eur_per_kwh",
    )
    if pv_curtailment_cost < 0.0:
        raise ValueError("pv_curtailment_cost_eur_per_kwh must be >= 0")

    allow_load_shedding = _validate_bool(
        cfg.get("allow_load_shedding", True), "allow_load_shedding"
    )
    voll = _validate_finite_float(
        cfg.get("voll_eur_per_kwh", _DEFAULT_VOLL_EUR_PER_KWH), "voll_eur_per_kwh"
    )
    if voll < 0.0:
        raise ValueError("voll_eur_per_kwh must be >= 0")

    demand_charge = _validate_finite_float(
        cfg.get("demand_charge_eur_per_kw", _DEFAULT_DEMAND_CHARGE_EUR_PER_KW),
        "demand_charge_eur_per_kw",
    )
    if demand_charge < 0.0:
        raise ValueError("demand_charge_eur_per_kw must be >= 0")

    risk_aversion = _validate_finite_float(
        cfg.get("risk_aversion", _DEFAULT_RISK_AVERSION), "risk_aversion"
    )
    if not (0.0 <= risk_aversion <= 1.0):
        raise ValueError("risk_aversion must be in [0, 1]")

    cvar_alpha = _validate_finite_float(
        cfg.get("cvar_alpha", _DEFAULT_CVAR_ALPHA), "cvar_alpha"
    )
    if not (0.0 < cvar_alpha < 1.0):
        raise ValueError("cvar_alpha must be strictly in (0, 1)")

    raw_budget = cfg.get("cost_budget_eur")
    cost_budget_eur = (
        None
        if raw_budget is None
        else _validate_finite_float(raw_budget, "cost_budget_eur")
    )
    raw_peak_threshold = cfg.get("peak_threshold_kw")
    peak_threshold_kw: float | None = None
    if raw_peak_threshold is not None:
        peak_threshold_kw = _validate_finite_float(
            raw_peak_threshold, "peak_threshold_kw"
        )
        if peak_threshold_kw < 0.0:
            raise ValueError("peak_threshold_kw must be >= 0")

    raw_scenarios = cfg.get("scenarios")
    if (
        isinstance(raw_scenarios, (str, bytes, Mapping))
        or not isinstance(raw_scenarios, Sequence)
        or len(raw_scenarios) == 0
    ):
        raise ValueError("scenarios must be a non-empty sequence of scenario dicts")

    explicit_horizon = cfg.get("horizon_steps")
    horizon_steps: int | None = (
        None
        if explicit_horizon is None
        else _validate_positive_int(explicit_horizon, "horizon_steps")
    )

    top_da_imp_raw = cfg.get("da_import_price_eur_per_kwh")
    top_da_exp_raw = cfg.get("da_export_price_eur_per_kwh")
    top_imb_def_raw = cfg.get("imb_deficit_price_eur_per_kwh")
    top_imb_sur_raw = cfg.get("imb_surplus_price_eur_per_kwh")

    top_da_imp: tuple[float, ...] | None = None
    if top_da_imp_raw is not None:
        top_da_imp = _validate_series(
            top_da_imp_raw,
            "da_import_price_eur_per_kwh",
            expected_len=horizon_steps,
        )
        horizon_steps = len(top_da_imp)

    top_da_exp: tuple[float, ...] | None = None
    if top_da_exp_raw is not None:
        top_da_exp = _validate_series(
            top_da_exp_raw,
            "da_export_price_eur_per_kwh",
            expected_len=horizon_steps,
        )
        horizon_steps = len(top_da_exp)

    top_imb_def: tuple[float, ...] | None = None
    if top_imb_def_raw is not None:
        top_imb_def = _validate_series(
            top_imb_def_raw,
            "imb_deficit_price_eur_per_kwh",
            expected_len=horizon_steps,
        )
        horizon_steps = len(top_imb_def)

    top_imb_sur: tuple[float, ...] | None = None
    if top_imb_sur_raw is not None:
        top_imb_sur = _validate_series(
            top_imb_sur_raw,
            "imb_surplus_price_eur_per_kwh",
            expected_len=horizon_steps,
        )
        horizon_steps = len(top_imb_sur)

    raw_probs: list[float] = []
    parsed_entries: list[
        tuple[
            str,
            float,
            tuple[float, ...],
            tuple[float, ...],
            tuple[float, ...],
            tuple[float, ...],
            tuple[float, ...],
            tuple[float, ...],
        ]
    ] = []
    seen_ids: set[str] = set()

    for idx, raw_s in enumerate(raw_scenarios):
        s_map = _require_mapping(raw_s, f"scenarios[{idx}]")
        raw_id = s_map.get("scenario_id", f"s{idx}")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"scenarios[{idx}].scenario_id must be a non-empty string")
        if raw_id in seen_ids:
            raise ValueError(f"Duplicate scenario_id: {raw_id!r}")
        seen_ids.add(raw_id)

        prob = _validate_finite_float(
            s_map.get("probability"), f"scenarios[{idx}].probability"
        )
        if prob <= 0.0:
            raise ValueError(
                f"scenarios[{idx}].probability must be strictly > 0 (got {prob})"
            )
        raw_probs.append(prob)

        demand_kw = _validate_series(
            s_map.get("demand_kw"),
            f"scenarios[{idx}].demand_kw",
            expected_len=horizon_steps,
            non_negative=True,
        )
        if horizon_steps is None:
            horizon_steps = len(demand_kw)

        raw_pv = s_map.get("pv_kw")
        pv_kw = (
            tuple(0.0 for _ in range(horizon_steps))
            if raw_pv is None
            else _validate_series(
                raw_pv,
                f"scenarios[{idx}].pv_kw",
                expected_len=horizon_steps,
                non_negative=True,
            )
        )

        s_da_imp_raw = s_map.get("da_import_price_eur_per_kwh")
        if s_da_imp_raw is not None:
            da_imp = _validate_series(
                s_da_imp_raw,
                f"scenarios[{idx}].da_import_price_eur_per_kwh",
                expected_len=horizon_steps,
            )
        elif top_da_imp is not None:
            da_imp = top_da_imp
        else:
            raise ValueError(
                f"scenarios[{idx}] missing da_import_price_eur_per_kwh "
                "and no top-level default provided"
            )

        s_da_exp_raw = s_map.get("da_export_price_eur_per_kwh")
        if s_da_exp_raw is not None:
            da_exp = _validate_series(
                s_da_exp_raw,
                f"scenarios[{idx}].da_export_price_eur_per_kwh",
                expected_len=horizon_steps,
            )
        elif top_da_exp is not None:
            da_exp = top_da_exp
        else:
            da_exp = da_imp

        s_imb_def_raw = s_map.get("imb_deficit_price_eur_per_kwh")
        if s_imb_def_raw is not None:
            imb_def = _validate_series(
                s_imb_def_raw,
                f"scenarios[{idx}].imb_deficit_price_eur_per_kwh",
                expected_len=horizon_steps,
            )
        elif top_imb_def is not None:
            imb_def = top_imb_def
        else:
            raise ValueError(
                f"scenarios[{idx}] missing imb_deficit_price_eur_per_kwh "
                "and no top-level default provided"
            )

        s_imb_sur_raw = s_map.get("imb_surplus_price_eur_per_kwh")
        if s_imb_sur_raw is not None:
            imb_sur = _validate_series(
                s_imb_sur_raw,
                f"scenarios[{idx}].imb_surplus_price_eur_per_kwh",
                expected_len=horizon_steps,
            )
        elif top_imb_sur is not None:
            imb_sur = top_imb_sur
        else:
            raise ValueError(
                f"scenarios[{idx}] missing imb_surplus_price_eur_per_kwh "
                "and no top-level default provided"
            )

        for t in range(horizon_steps):
            if da_exp[t] > da_imp[t]:
                raise ValueError(
                    f"scenarios[{idx}] step {t}: da_export_price ({da_exp[t]}) "
                    f"exceeds da_import_price ({da_imp[t]}), creating DA arbitrage"
                )
            if imb_sur[t] > imb_def[t]:
                raise ValueError(
                    f"scenarios[{idx}] step {t}: imb_surplus_price ({imb_sur[t]}) "
                    f"exceeds imb_deficit_price ({imb_def[t]}), creating unbounded "
                    "imbalance arbitrage"
                )

        parsed_entries.append(
            (raw_id, prob, demand_kw, pv_kw, da_imp, da_exp, imb_def, imb_sur)
        )

    assert horizon_steps is not None
    prob_total = math.fsum(raw_probs)
    if abs(prob_total - 1.0) > _PROB_SUM_TOL:
        raise ValueError(
            f"Scenario probabilities must sum to 1.0 within {_PROB_SUM_TOL} "
            f"(got {prob_total:.10f})"
        )

    scenarios = tuple(
        _ScenarioSpec(
            scenario_id=entry[0],
            probability=entry[1] / prob_total,
            demand_kw=entry[2],
            pv_kw=entry[3],
            da_import_price=entry[4],
            da_export_price=entry[5],
            imb_deficit_price=entry[6],
            imb_surplus_price=entry[7],
        )
        for entry in parsed_entries
    )

    battery = _parse_battery(cfg.get("battery"), dt_hours)

    return _ProblemSpec(
        horizon_steps=horizon_steps,
        dt_hours=dt_hours,
        grid_import_limit_kw=grid_import_limit_kw,
        grid_export_limit_kw=grid_export_limit_kw,
        battery=battery,
        scenarios=scenarios,
        allow_pv_curtailment=allow_pv_curtailment,
        pv_curtailment_cost_eur_per_kwh=pv_curtailment_cost,
        allow_load_shedding=allow_load_shedding,
        voll_eur_per_kwh=voll,
        demand_charge_eur_per_kw=demand_charge,
        risk_aversion=risk_aversion,
        cvar_alpha=cvar_alpha,
        cost_budget_eur=cost_budget_eur,
        peak_threshold_kw=peak_threshold_kw,
    )


# ---------------------------------------------------------------------------
# Exact discrete Rockafellar-Uryasev VaR / CVaR calculator
# ---------------------------------------------------------------------------
def compute_discrete_cvar(
    scenario_costs: Sequence[float],
    probabilities: Sequence[float],
    alpha: float,
) -> dict[str, float]:
    """Compute exact discrete expectation, VaR, and CVaR at confidence ``alpha``.

    Uses the exact Rockafellar-Uryasev (2002) discrete tail integral:
    sorting scenarios from worst (highest cost) to best and integrating the
    upper ``(1 - alpha)`` probability mass.

    Args:
        scenario_costs: Per-scenario total cost in EUR (length ``S >= 1``).
        probabilities: Strictly positive scenario probabilities summing to 1.
        alpha: Tail confidence level strictly in ``(0, 1)``.

    Returns:
        Dict with ``expected_cost_eur``, ``var_eur``, ``cvar_eur``,
        ``worst_case_cost_eur``, ``best_case_cost_eur``, and ``cost_std_eur``.
    """
    costs = _validate_series(scenario_costs, "scenario_costs")
    probs = _validate_series(probabilities, "probabilities")
    if len(costs) != len(probs):
        raise ValueError("scenario_costs and probabilities must have equal length")
    alpha_f = _validate_finite_float(alpha, "alpha")
    if not (0.0 < alpha_f < 1.0):
        raise ValueError("alpha must be strictly in (0, 1)")
    for idx, p in enumerate(probs):
        if p <= 0.0:
            raise ValueError(f"probabilities[{idx}] must be strictly > 0 (got {p})")
    prob_total = math.fsum(probs)
    if abs(prob_total - 1.0) > _PROB_SUM_TOL:
        raise ValueError(
            f"probabilities must sum to 1.0 within {_PROB_SUM_TOL} (got {prob_total})"
        )
    norm_probs = tuple(p / prob_total for p in probs)

    expected_cost = math.fsum(p * c for p, c in zip(norm_probs, costs, strict=True))
    variance = math.fsum(
        p * ((c - expected_cost) ** 2) for p, c in zip(norm_probs, costs, strict=True)
    )
    cost_std = math.sqrt(max(0.0, variance))

    # VaR_alpha = inf { eta : P(cost <= eta) >= alpha }
    asc_pairs = sorted(zip(costs, norm_probs, strict=True), key=lambda pair: pair[0])
    cum_prob = 0.0
    var_eur = asc_pairs[-1][0]
    for cost_val, p_val in asc_pairs:
        cum_prob += p_val
        if cum_prob + 1e-12 >= alpha_f:
            var_eur = cost_val
            break

    # Exact discrete CVaR_alpha via descending upper (1 - alpha) tail mass
    tail_mass = 1.0 - alpha_f
    remaining = tail_mass
    tail_terms: list[float] = []
    for cost_val, p_val in reversed(asc_pairs):
        if remaining <= 0.0:
            break
        take = p_val if p_val < remaining else remaining
        tail_terms.append(take * cost_val)
        remaining -= take
    cvar_eur = math.fsum(tail_terms) / tail_mass

    return {
        "expected_cost_eur": expected_cost,
        "var_eur": var_eur,
        "cvar_eur": cvar_eur,
        "worst_case_cost_eur": asc_pairs[-1][0],
        "best_case_cost_eur": asc_pairs[0][0],
        "cost_std_eur": cost_std,
    }


# ---------------------------------------------------------------------------
# Sparse LP / conditional MILP core solver
# ---------------------------------------------------------------------------
def _find_simultaneous_battery_pairs(
    sol: NDArray[np.float64],
    *,
    num_scenarios: int,
    horizon_steps: int,
    first_stage_vars: int,
    vars_per_scenario: int,
) -> list[tuple[int, int]]:
    """Return ``(s, t)`` pairs where battery charge and discharge both exceed ``_SIMUL_TOL``."""
    violations: list[tuple[int, int]] = []
    for s_idx in range(num_scenarios):
        base = first_stage_vars + s_idx * vars_per_scenario
        ch_base = base + 3 * horizon_steps
        dis_base = base + 4 * horizon_steps
        for t in range(horizon_steps):
            if (
                float(sol[ch_base + t]) > _SIMUL_TOL
                and float(sol[dis_base + t]) > _SIMUL_TOL
            ):
                violations.append((s_idx, t))
    return violations


def _prescreen_mutual_exclusion_pairs(
    spec: _ProblemSpec,
    initial_violations: Sequence[tuple[int, int]],
) -> set[tuple[int, int]]:
    """Pre-screen ``(s, t)`` pairs where lossy waste-heat cycling can lower cost."""
    bat = spec.battery
    eta_rt = bat.charge_efficiency * bat.discharge_efficiency
    # Simultaneous ch/dis with delta_dis = eta_rt * delta_ch holds SoC constant while
    # absorbing (1 - eta_rt) * delta_ch; this reduces cost whenever marginal price <= threshold.
    waste_heat_threshold = (
        -bat.degradation_eur_per_kwh * (1.0 + eta_rt) / (1.0 - eta_rt) + 1e-9
    )
    pairs: set[tuple[int, int]] = set(initial_violations)
    for s_idx, scen in enumerate(spec.scenarios):
        for t in range(spec.horizon_steps):
            min_price = min(
                scen.da_import_price[t],
                scen.da_export_price[t],
                scen.imb_deficit_price[t],
                scen.imb_surplus_price[t],
            )
            if min_price <= waste_heat_threshold:
                pairs.add((s_idx, t))
            elif scen.pv_kw[t] > 0.0 and (
                not spec.allow_pv_curtailment
                or (
                    spec.pv_curtailment_cost_eur_per_kwh > 0.0
                    and -spec.pv_curtailment_cost_eur_per_kwh <= waste_heat_threshold
                )
            ):
                pairs.add((s_idx, t))
    return pairs


def _solve_milp_with_binary_pairs(
    *,
    spec: _ProblemSpec,
    c: NDArray[np.float64],
    bounds: Sequence[tuple[float | None, float | None]],
    eq_rows: Sequence[int],
    eq_cols: Sequence[int],
    eq_data: Sequence[float],
    b_eq: NDArray[np.float64],
    eq_row_count: int,
    ub_rows: Sequence[int],
    ub_cols: Sequence[int],
    ub_data: Sequence[float],
    b_ub_list: Sequence[float],
    ub_row_count: int,
    first_stage_vars: int,
    vars_per_scenario: int,
    binary_pairs: Sequence[tuple[int, int]],
) -> tuple[NDArray[np.float64] | None, NDArray[np.float64] | None, float, int, str]:
    """Solve the dispatch MILP with binary mutual-exclusion vars on ``binary_pairs``."""
    T = spec.horizon_steps
    bat = spec.battery
    total_vars = len(bounds)
    n_bin = len(binary_pairs)
    milp_vars = total_vars + n_bin

    c_milp = np.zeros(milp_vars, dtype=np.float64)
    c_milp[:total_vars] = c

    integrality = np.zeros(milp_vars, dtype=np.int8)
    integrality[total_vars:] = 1

    lb = np.empty(milp_vars, dtype=np.float64)
    ub = np.empty(milp_vars, dtype=np.float64)
    for col_idx, (lo, hi) in enumerate(bounds):
        lb[col_idx] = -np.inf if lo is None else lo
        ub[col_idx] = np.inf if hi is None else hi
    lb[total_vars:] = 0.0
    ub[total_vars:] = 1.0

    A_eq_milp = _csc_matrix(
        (eq_data, (eq_rows, eq_cols)), shape=(eq_row_count, milp_vars)
    )
    eq_con = _LinearConstraint(A_eq_milp, b_eq, b_eq)

    m_ub_rows = list(ub_rows)
    m_ub_cols = list(ub_cols)
    m_ub_data = list(ub_data)
    m_b_ub = list(b_ub_list)
    m_row = ub_row_count

    for k, (s_idx, t) in enumerate(binary_pairs):
        z_col = total_vars + k
        base = first_stage_vars + s_idx * vars_per_scenario
        ch_col = base + 3 * T + t
        dis_col = base + 4 * T + t
        # p_ch[s, t] <= max_charge_kw * z[s, t]
        m_ub_rows.extend((m_row, m_row))
        m_ub_cols.extend((ch_col, z_col))
        m_ub_data.extend((1.0, -bat.max_charge_kw))
        m_b_ub.append(0.0)
        m_row += 1
        # p_dis[s, t] <= max_discharge_kw * (1 - z[s, t])
        m_ub_rows.extend((m_row, m_row))
        m_ub_cols.extend((dis_col, z_col))
        m_ub_data.extend((1.0, bat.max_discharge_kw))
        m_b_ub.append(bat.max_discharge_kw)
        m_row += 1

    A_ub_milp = _csc_matrix(
        (m_ub_data, (m_ub_rows, m_ub_cols)),
        shape=(m_row, milp_vars),
    )
    b_ub_arr = np.array(m_b_ub, dtype=np.float64)
    ub_con = _LinearConstraint(
        A_ub_milp,
        np.full(m_row, -np.inf, dtype=np.float64),
        b_ub_arr,
    )

    res = _milp(
        c=c_milp,
        integrality=integrality,
        bounds=_Bounds(lb=lb, ub=ub),
        constraints=[eq_con, ub_con],
        options={"mip_rel_gap": _MILP_REL_GAP},
    )
    if not res.success or res.x is None or not bool(np.all(np.isfinite(res.x))):
        return None, None, math.nan, int(res.status), str(res.message)
    sol = np.asarray(res.x[:total_vars], dtype=np.float64)
    z_vals = np.asarray(res.x[total_vars:], dtype=np.float64)
    return sol, z_vals, float(res.fun), int(res.status), str(res.message)


def _solve_lp_with_battery_exclusivity(
    *,
    spec: _ProblemSpec,
    c: NDArray[np.float64],
    bounds: Sequence[tuple[float | None, float | None]],
    A_eq: Any,
    b_eq: NDArray[np.float64],
    eq_rows: Sequence[int],
    eq_cols: Sequence[int],
    eq_data: Sequence[float],
    eq_row_count: int,
    A_ub: Any,
    b_ub: NDArray[np.float64] | None,
    ub_rows: Sequence[int],
    ub_cols: Sequence[int],
    ub_data: Sequence[float],
    b_ub_list: Sequence[float],
    ub_row_count: int,
    first_stage_vars: int,
    vars_per_scenario: int,
) -> tuple[NDArray[np.float64] | None, float, str]:
    """Solve fast HiGHS LP; re-solve via HiGHS MILP only if lossy battery cycles."""
    res = _linprog(
        c,
        A_ub=A_ub,
        b_ub=b_ub,
        A_eq=A_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
    )
    if not res.success or res.x is None or not bool(np.all(np.isfinite(res.x))):
        return (
            None,
            math.nan,
            f"Stochastic dispatch LP failed to solve (status={res.status}): "
            f"{res.message}",
        )

    sol: NDArray[np.float64] = np.asarray(res.x, dtype=np.float64)
    fun = float(res.fun)

    bat = spec.battery
    can_waste_heat = (
        bat.capacity_kwh > 0.0
        and bat.max_charge_kw > 0.0
        and bat.max_discharge_kw > 0.0
        and bat.charge_efficiency * bat.discharge_efficiency < 1.0 - 1e-12
    )
    if not can_waste_heat:
        return sol, fun, ""

    S = len(spec.scenarios)
    T = spec.horizon_steps
    violations = _find_simultaneous_battery_pairs(
        sol,
        num_scenarios=S,
        horizon_steps=T,
        first_stage_vars=first_stage_vars,
        vars_per_scenario=vars_per_scenario,
    )
    if not violations:
        return sol, fun, ""

    # LP relaxation exhibited unphysical simultaneous charging and discharging.
    # Re-solve as a HiGHS MILP with binary mutual-exclusion variables on
    # pre-screened waste-heat-prone (s, t) pairs, expanding lazily if needed.
    binary_pairs = _prescreen_mutual_exclusion_pairs(spec, violations)
    while True:
        ordered_pairs = sorted(binary_pairs)
        milp_sol, z_vals, milp_fun, milp_status, milp_msg = (
            _solve_milp_with_binary_pairs(
                spec=spec,
                c=c,
                bounds=bounds,
                eq_rows=eq_rows,
                eq_cols=eq_cols,
                eq_data=eq_data,
                b_eq=b_eq,
                eq_row_count=eq_row_count,
                ub_rows=ub_rows,
                ub_cols=ub_cols,
                ub_data=ub_data,
                b_ub_list=b_ub_list,
                ub_row_count=ub_row_count,
                first_stage_vars=first_stage_vars,
                vars_per_scenario=vars_per_scenario,
                binary_pairs=ordered_pairs,
            )
        )
        if milp_sol is None or z_vals is None:
            return (
                None,
                math.nan,
                f"Stochastic dispatch MILP failed to solve (status={milp_status}): "
                f"{milp_msg}",
            )

        remaining = _find_simultaneous_battery_pairs(
            milp_sol,
            num_scenarios=S,
            horizon_steps=T,
            first_stage_vars=first_stage_vars,
            vars_per_scenario=vars_per_scenario,
        )
        new_pairs = [pair for pair in remaining if pair not in binary_pairs]
        if new_pairs:
            binary_pairs.update(new_pairs)
            continue

        if remaining:
            # Polish via fixed-mode continuous LP if HiGHS integrality tolerance
            # left tiny simultaneous leakage on a large-M binary constraint.
            polished_bounds = list(bounds)
            for k, (s_idx, t) in enumerate(ordered_pairs):
                base = first_stage_vars + s_idx * vars_per_scenario
                if float(z_vals[k]) >= 0.5:
                    polished_bounds[base + 4 * T + t] = (0.0, 0.0)
                else:
                    polished_bounds[base + 3 * T + t] = (0.0, 0.0)
            res_pol = _linprog(
                c,
                A_ub=A_ub,
                b_ub=b_ub,
                A_eq=A_eq,
                b_eq=b_eq,
                bounds=polished_bounds,
                method="highs",
            )
            if (
                res_pol.success
                and res_pol.x is not None
                and bool(np.all(np.isfinite(res_pol.x)))
            ):
                return np.asarray(res_pol.x, dtype=np.float64), float(res_pol.fun), ""

        return milp_sol, milp_fun, ""


def _solve_core_lp(
    spec: _ProblemSpec,
    *,
    risk_aversion: float,
    fixed_da_buy: Sequence[float] | None = None,
    fixed_da_sell: Sequence[float] | None = None,
    initial_soc_kwh_by_scenario: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Assemble and solve the two-stage sparse HiGHS LP (with conditional MILP exclusivity)."""
    T = spec.horizon_steps
    S = len(spec.scenarios)
    dt = spec.dt_hours
    bat = spec.battery
    has_demand_charge = spec.demand_charge_eur_per_kw > 0.0
    use_cvar = risk_aversion > 0.0

    if initial_soc_kwh_by_scenario is not None:
        init_soc_per_s = tuple(initial_soc_kwh_by_scenario)
    else:
        init_soc_per_s = tuple(bat.initial_soc_kwh for _ in range(S))

    # Variable index layout:
    # First-stage (2*T):
    #   da_buy[t]  : t
    #   da_sell[t] : T + t
    # Per scenario s (stride = 8*T + 1 + (1 if has_demand_charge else 0)):
    #   net_grid[s, t] : base + 0*T + t
    #   imb_up[s, t]   : base + 1*T + t
    #   imb_dn[s, t]   : base + 2*T + t
    #   p_ch[s, t]     : base + 3*T + t
    #   p_dis[s, t]    : base + 4*T + t
    #   e[s, t]        : base + 5*T + t
    #   p_curt[s, t]   : base + 6*T + t
    #   p_shed[s, t]   : base + 7*T + t
    #   cost[s]        : base + 8*T
    #   p_peak[s]      : base + 8*T + 1   (only when has_demand_charge)
    # CVaR auxiliary (only when use_cvar):
    #   eta            : cvar_base
    #   u[s]           : cvar_base + 1 + s
    first_stage_vars = 2 * T
    vars_per_scenario = 8 * T + 1 + (1 if has_demand_charge else 0)
    cvar_base = first_stage_vars + S * vars_per_scenario
    total_vars = cvar_base + (1 + S if use_cvar else 0)

    bounds: list[tuple[float | None, float | None]] = [(0.0, 0.0)] * total_vars

    # First-stage bounds
    for t in range(T):
        if fixed_da_buy is not None:
            val_b = fixed_da_buy[t]
            bounds[t] = (val_b, val_b)
        else:
            bounds[t] = (0.0, spec.grid_import_limit_kw)

        if fixed_da_sell is not None:
            val_s = fixed_da_sell[t]
            bounds[T + t] = (val_s, val_s)
        else:
            bounds[T + t] = (0.0, spec.grid_export_limit_kw)

    imb_upper = spec.grid_import_limit_kw + spec.grid_export_limit_kw

    # Second-stage bounds
    for s_idx, scen in enumerate(spec.scenarios):
        base = first_stage_vars + s_idx * vars_per_scenario
        init_e = init_soc_per_s[s_idx]
        for t in range(T):
            bounds[base + t] = (-spec.grid_export_limit_kw, spec.grid_import_limit_kw)
            bounds[base + T + t] = (0.0, imb_upper)
            bounds[base + 2 * T + t] = (0.0, imb_upper)
            bounds[base + 3 * T + t] = (0.0, bat.max_charge_kw)
            bounds[base + 4 * T + t] = (0.0, bat.max_discharge_kw)

            if t == T - 1 and bat.capacity_kwh > 0.0:
                if bat.terminal_soc_mode == "cyclic":
                    bounds[base + 5 * T + t] = (init_e, init_e)
                elif bat.terminal_soc_mode == "at_least_initial":
                    bounds[base + 5 * T + t] = (init_e, bat.soc_max_kwh)
                else:
                    bounds[base + 5 * T + t] = (bat.soc_min_kwh, bat.soc_max_kwh)
            else:
                bounds[base + 5 * T + t] = (bat.soc_min_kwh, bat.soc_max_kwh)

            curt_ub = scen.pv_kw[t] if spec.allow_pv_curtailment else 0.0
            shed_ub = scen.demand_kw[t] if spec.allow_load_shedding else 0.0
            bounds[base + 6 * T + t] = (0.0, curt_ub)
            bounds[base + 7 * T + t] = (0.0, shed_ub)

        # cost[s] is unconstrained
        bounds[base + 8 * T] = (None, None)
        if has_demand_charge:
            bounds[base + 8 * T + 1] = (0.0, spec.grid_import_limit_kw)

    if use_cvar:
        bounds[cvar_base] = (None, None)  # eta
        for s_idx in range(S):
            bounds[cvar_base + 1 + s_idx] = (0.0, None)  # u[s] >= 0

    # Assemble equality constraints A_eq x = b_eq
    # Per scenario:
    #   T rows: net_grid[s, t] - da_buy[t] + da_sell[t] - imb_up[s, t] + imb_dn[s, t] = 0
    #   T rows: net_grid[s, t] - p_ch[s, t] + p_dis[s, t] - p_curt[s, t] + p_shed[s, t] = d - pv
    #   T rows: e[s, t] - rho * e[s, t-1] - eta_ch*dt*p_ch + (dt/eta_dis)*p_dis = rhs
    #   1 row : cost[s] - sum_t dt*(...) - c_peak * p_peak[s] = 0
    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_data: list[float] = []
    b_eq_list: list[float] = []
    eq_row = 0

    eta_ch_dt = bat.charge_efficiency * dt
    inv_eta_dis_dt = dt / bat.discharge_efficiency
    rho = bat.retention_factor
    deg_dt = bat.degradation_eur_per_kwh * dt
    curt_dt = spec.pv_curtailment_cost_eur_per_kwh * dt
    voll_dt = spec.voll_eur_per_kwh * dt

    for s_idx, scen in enumerate(spec.scenarios):
        base = first_stage_vars + s_idx * vars_per_scenario
        init_e = init_soc_per_s[s_idx]

        # 1. Net grid flow vs DA + imbalance settlement
        for t in range(T):
            eq_rows.extend((eq_row, eq_row, eq_row, eq_row, eq_row))
            eq_cols.extend((base + t, t, T + t, base + T + t, base + 2 * T + t))
            eq_data.extend((1.0, -1.0, 1.0, -1.0, 1.0))
            b_eq_list.append(0.0)
            eq_row += 1

        # 2. Physical energy balance
        for t in range(T):
            eq_rows.extend((eq_row, eq_row, eq_row, eq_row, eq_row))
            eq_cols.extend(
                (
                    base + t,
                    base + 3 * T + t,
                    base + 4 * T + t,
                    base + 6 * T + t,
                    base + 7 * T + t,
                )
            )
            eq_data.extend((1.0, -1.0, 1.0, -1.0, 1.0))
            b_eq_list.append(scen.demand_kw[t] - scen.pv_kw[t])
            eq_row += 1

        # 3. Battery SoC recurrence
        for t in range(T):
            eq_rows.append(eq_row)
            eq_cols.append(base + 5 * T + t)
            eq_data.append(1.0)
            if t > 0:
                eq_rows.append(eq_row)
                eq_cols.append(base + 5 * T + (t - 1))
                eq_data.append(-rho)
                rhs_soc = 0.0
            else:
                rhs_soc = rho * init_e

            if bat.capacity_kwh > 0.0:
                eq_rows.extend((eq_row, eq_row))
                eq_cols.extend((base + 3 * T + t, base + 4 * T + t))
                eq_data.extend((-eta_ch_dt, inv_eta_dis_dt))
            b_eq_list.append(rhs_soc)
            eq_row += 1

        # 4. Exact scenario total cost definition
        cost_col = base + 8 * T
        eq_rows.append(eq_row)
        eq_cols.append(cost_col)
        eq_data.append(1.0)
        for t in range(T):
            c_da_imp = scen.da_import_price[t] * dt
            if c_da_imp != 0.0:
                eq_rows.append(eq_row)
                eq_cols.append(t)
                eq_data.append(-c_da_imp)
            c_da_exp = scen.da_export_price[t] * dt
            if c_da_exp != 0.0:
                eq_rows.append(eq_row)
                eq_cols.append(T + t)
                eq_data.append(c_da_exp)
            c_imb_def = scen.imb_deficit_price[t] * dt
            if c_imb_def != 0.0:
                eq_rows.append(eq_row)
                eq_cols.append(base + T + t)
                eq_data.append(-c_imb_def)
            c_imb_sur = scen.imb_surplus_price[t] * dt
            if c_imb_sur != 0.0:
                eq_rows.append(eq_row)
                eq_cols.append(base + 2 * T + t)
                eq_data.append(c_imb_sur)
            if deg_dt != 0.0 and bat.capacity_kwh > 0.0:
                eq_rows.extend((eq_row, eq_row))
                eq_cols.extend((base + 3 * T + t, base + 4 * T + t))
                eq_data.extend((-deg_dt, -deg_dt))
            if curt_dt != 0.0 and spec.allow_pv_curtailment:
                eq_rows.append(eq_row)
                eq_cols.append(base + 6 * T + t)
                eq_data.append(-curt_dt)
            if voll_dt != 0.0 and spec.allow_load_shedding:
                eq_rows.append(eq_row)
                eq_cols.append(base + 7 * T + t)
                eq_data.append(-voll_dt)

        if has_demand_charge:
            eq_rows.append(eq_row)
            eq_cols.append(base + 8 * T + 1)
            eq_data.append(-spec.demand_charge_eur_per_kw)
        b_eq_list.append(0.0)
        eq_row += 1

    A_eq = _csc_matrix((eq_data, (eq_rows, eq_cols)), shape=(eq_row, total_vars))
    b_eq = np.array(b_eq_list, dtype=np.float64)

    # Assemble inequality constraints A_ub x <= b_ub
    ub_rows: list[int] = []
    ub_cols: list[int] = []
    ub_data: list[float] = []
    b_ub_list: list[float] = []
    ub_row = 0

    if has_demand_charge:
        for s_idx in range(S):
            base = first_stage_vars + s_idx * vars_per_scenario
            peak_col = base + 8 * T + 1
            for t in range(T):
                ub_rows.extend((ub_row, ub_row))
                ub_cols.extend((base + t, peak_col))
                ub_data.extend((1.0, -1.0))
                b_ub_list.append(0.0)
                ub_row += 1

    if use_cvar:
        for s_idx in range(S):
            base = first_stage_vars + s_idx * vars_per_scenario
            cost_col = base + 8 * T
            u_col = cvar_base + 1 + s_idx
            ub_rows.extend((ub_row, ub_row, ub_row))
            ub_cols.extend((cost_col, cvar_base, u_col))
            ub_data.extend((1.0, -1.0, -1.0))
            b_ub_list.append(0.0)
            ub_row += 1

    A_ub = (
        _csc_matrix((ub_data, (ub_rows, ub_cols)), shape=(ub_row, total_vars))
        if ub_row > 0
        else None
    )
    b_ub = np.array(b_ub_list, dtype=np.float64) if ub_row > 0 else None

    # Objective vector c
    c = np.zeros(total_vars, dtype=np.float64)
    w_exp = 1.0 - risk_aversion
    for s_idx, scen in enumerate(spec.scenarios):
        base = first_stage_vars + s_idx * vars_per_scenario
        if w_exp != 0.0:
            c[base + 8 * T] = w_exp * scen.probability
    if use_cvar:
        c[cvar_base] = risk_aversion
        cvar_scale = risk_aversion / (1.0 - spec.cvar_alpha)
        for s_idx, scen in enumerate(spec.scenarios):
            c[cvar_base + 1 + s_idx] = cvar_scale * scen.probability

    sol, obj_fun, err_msg = _solve_lp_with_battery_exclusivity(
        spec=spec,
        c=c,
        bounds=bounds,
        A_eq=A_eq,
        b_eq=b_eq,
        eq_rows=eq_rows,
        eq_cols=eq_cols,
        eq_data=eq_data,
        eq_row_count=eq_row,
        A_ub=A_ub,
        b_ub=b_ub,
        ub_rows=ub_rows,
        ub_cols=ub_cols,
        ub_data=ub_data,
        b_ub_list=b_ub_list,
        ub_row_count=ub_row,
        first_stage_vars=first_stage_vars,
        vars_per_scenario=vars_per_scenario,
    )
    if sol is None:
        raise ValueError(err_msg)

    # Lexicographic Pareto tie-breaking for pure CVaR (risk_aversion == 1.0):
    # non-tail scenarios carry zero weight under pure CVaR, so minimize E[cost]
    # subject to keeping CVaR_alpha <= cvar_star to eliminate arbitrary waste
    # in non-tail scenarios while preserving exact CVaR optimality.
    if risk_aversion == 1.0 and S > 1:
        cvar_star = obj_fun
        tie_ub_rows = list(ub_rows)
        tie_ub_cols = list(ub_cols)
        tie_ub_data = list(ub_data)
        tie_b_ub = list(b_ub_list)
        tie_row = ub_row
        tie_ub_rows.append(tie_row)
        tie_ub_cols.append(cvar_base)
        tie_ub_data.append(1.0)
        inv_tail = 1.0 / (1.0 - spec.cvar_alpha)
        for s_idx, scen in enumerate(spec.scenarios):
            tie_ub_rows.append(tie_row)
            tie_ub_cols.append(cvar_base + 1 + s_idx)
            tie_ub_data.append(scen.probability * inv_tail)
        cvar_cap = cvar_star + 1e-9 * max(1.0, abs(cvar_star))
        tie_b_ub.append(cvar_cap)

        A_ub_tie = _csc_matrix(
            (tie_ub_data, (tie_ub_rows, tie_ub_cols)),
            shape=(tie_row + 1, total_vars),
        )
        b_ub_tie = np.array(tie_b_ub, dtype=np.float64)
        c_tie = np.zeros(total_vars, dtype=np.float64)
        for s_idx, scen in enumerate(spec.scenarios):
            base = first_stage_vars + s_idx * vars_per_scenario
            c_tie[base + 8 * T] = scen.probability

        cand_sol, _, _ = _solve_lp_with_battery_exclusivity(
            spec=spec,
            c=c_tie,
            bounds=bounds,
            A_eq=A_eq,
            b_eq=b_eq,
            eq_rows=eq_rows,
            eq_cols=eq_cols,
            eq_data=eq_data,
            eq_row_count=eq_row,
            A_ub=A_ub_tie,
            b_ub=b_ub_tie,
            ub_rows=tie_ub_rows,
            ub_cols=tie_ub_cols,
            ub_data=tie_ub_data,
            b_ub_list=tie_b_ub,
            ub_row_count=tie_row + 1,
            first_stage_vars=first_stage_vars,
            vars_per_scenario=vars_per_scenario,
        )
        if cand_sol is not None:
            cand_cvar = float(cand_sol[cvar_base]) + inv_tail * math.fsum(
                scen.probability * float(cand_sol[cvar_base + 1 + s_idx])
                for s_idx, scen in enumerate(spec.scenarios)
            )
            if cand_cvar <= cvar_star + 1e-7 * max(1.0, abs(cvar_star)):
                sol = cand_sol

    return _extract_solution(
        spec=spec,
        sol=sol,
        risk_aversion=risk_aversion,
        init_soc_per_s=init_soc_per_s,
        has_demand_charge=has_demand_charge,
        use_cvar=use_cvar,
        vars_per_scenario=vars_per_scenario,
        cvar_base=cvar_base,
    )


def _extract_solution(
    *,
    spec: _ProblemSpec,
    sol: NDArray[np.float64],
    risk_aversion: float,
    init_soc_per_s: tuple[float, ...],
    has_demand_charge: bool,
    use_cvar: bool,
    vars_per_scenario: int,
    cvar_base: int,
) -> dict[str, Any]:
    T = spec.horizon_steps
    S = len(spec.scenarios)
    dt = spec.dt_hours
    bat = spec.battery
    first_stage_vars = 2 * T

    da_buy_kw: list[float] = [max(0.0, _clamp_zero(float(sol[t]))) for t in range(T)]
    da_sell_kw: list[float] = [
        max(0.0, _clamp_zero(float(sol[T + t]))) for t in range(T)
    ]

    # Net simultaneous DA buy/sell when DA import and export prices coincide
    # across every scenario (zero cost impact, exact net position preserved).
    for t in range(T):
        if da_buy_kw[t] > 0.0 and da_sell_kw[t] > 0.0:
            same_da_price = all(
                abs(scen.da_import_price[t] - scen.da_export_price[t]) <= 1e-12
                for scen in spec.scenarios
            )
            if same_da_price:
                common = min(da_buy_kw[t], da_sell_kw[t])
                da_buy_kw[t] = _clamp_zero(da_buy_kw[t] - common)
                da_sell_kw[t] = _clamp_zero(da_sell_kw[t] - common)

    da_net_kw: list[float] = [
        _clamp_zero(da_buy_kw[t] - da_sell_kw[t]) for t in range(T)
    ]

    scenario_outputs: list[dict[str, Any]] = []
    scenario_costs: list[float] = []
    probs: list[float] = []

    exp_shed_terms: list[float] = []
    exp_curt_terms: list[float] = []
    exp_imb_up_terms: list[float] = []
    exp_imb_dn_terms: list[float] = []
    shed_prob_terms: list[float] = []

    for s_idx, scen in enumerate(spec.scenarios):
        base = first_stage_vars + s_idx * vars_per_scenario
        init_e = init_soc_per_s[s_idx]

        net_grid_kw: list[float] = [_clamp_zero(float(sol[base + t])) for t in range(T)]
        imb_up_kw: list[float] = [
            max(0.0, _clamp_zero(float(sol[base + T + t]))) for t in range(T)
        ]
        imb_dn_kw: list[float] = [
            max(0.0, _clamp_zero(float(sol[base + 2 * T + t]))) for t in range(T)
        ]
        for t in range(T):
            if (
                imb_up_kw[t] > 0.0
                and imb_dn_kw[t] > 0.0
                and abs(scen.imb_deficit_price[t] - scen.imb_surplus_price[t]) <= 1e-12
            ):
                common_imb = min(imb_up_kw[t], imb_dn_kw[t])
                imb_up_kw[t] = _clamp_zero(imb_up_kw[t] - common_imb)
                imb_dn_kw[t] = _clamp_zero(imb_dn_kw[t] - common_imb)

        p_ch_kw: list[float] = [
            max(0.0, _clamp_zero(float(sol[base + 3 * T + t]))) for t in range(T)
        ]
        p_dis_kw: list[float] = [
            max(0.0, _clamp_zero(float(sol[base + 4 * T + t]))) for t in range(T)
        ]
        if (
            bat.capacity_kwh > 0.0
            and abs(bat.charge_efficiency * bat.discharge_efficiency - 1.0) <= 1e-12
        ):
            for t in range(T):
                if p_ch_kw[t] > 0.0 and p_dis_kw[t] > 0.0:
                    common_bat = min(p_ch_kw[t], p_dis_kw[t])
                    p_ch_kw[t] = _clamp_zero(p_ch_kw[t] - common_bat)
                    p_dis_kw[t] = _clamp_zero(p_dis_kw[t] - common_bat)
        soc_kwh: list[float] = [
            max(0.0, _clamp_zero(float(sol[base + 5 * T + t]))) for t in range(T)
        ]
        p_curt_kw: list[float] = [
            max(0.0, _clamp_zero(float(sol[base + 6 * T + t]))) for t in range(T)
        ]
        p_shed_kw: list[float] = [
            max(0.0, _clamp_zero(float(sol[base + 7 * T + t]))) for t in range(T)
        ]

        # Exact cost components recomputed independently with math.fsum
        da_cost_eur = math.fsum(
            dt
            * (
                scen.da_import_price[t] * da_buy_kw[t]
                - scen.da_export_price[t] * da_sell_kw[t]
            )
            for t in range(T)
        )
        imbalance_cost_eur = math.fsum(
            dt
            * (
                scen.imb_deficit_price[t] * imb_up_kw[t]
                - scen.imb_surplus_price[t] * imb_dn_kw[t]
            )
            for t in range(T)
        )
        degradation_cost_eur = (
            math.fsum(
                dt * bat.degradation_eur_per_kwh * (p_ch_kw[t] + p_dis_kw[t])
                for t in range(T)
            )
            if bat.capacity_kwh > 0.0 and bat.degradation_eur_per_kwh > 0.0
            else 0.0
        )
        curtailment_cost_eur = (
            math.fsum(
                dt * spec.pv_curtailment_cost_eur_per_kwh * p_curt_kw[t]
                for t in range(T)
            )
            if spec.pv_curtailment_cost_eur_per_kwh > 0.0
            else 0.0
        )
        load_shedding_cost_eur = (
            math.fsum(dt * spec.voll_eur_per_kwh * p_shed_kw[t] for t in range(T))
            if spec.voll_eur_per_kwh > 0.0
            else 0.0
        )
        peak_import_kw = max(0.0, max(net_grid_kw))
        demand_charge_eur = (
            spec.demand_charge_eur_per_kw * peak_import_kw if has_demand_charge else 0.0
        )
        total_cost_eur = math.fsum(
            (
                da_cost_eur,
                imbalance_cost_eur,
                degradation_cost_eur,
                curtailment_cost_eur,
                load_shedding_cost_eur,
                demand_charge_eur,
            )
        )

        # Verify physical residuals per step
        max_balance_res = 0.0
        max_soc_res = 0.0
        prev_soc = init_e
        for t in range(T):
            settlement_net = da_net_kw[t] + (imb_up_kw[t] - imb_dn_kw[t])
            physical_net = (
                scen.demand_kw[t]
                - p_shed_kw[t]
                - (scen.pv_kw[t] - p_curt_kw[t])
                + p_ch_kw[t]
                - p_dis_kw[t]
            )
            res_settle = abs(net_grid_kw[t] - settlement_net)
            res_phys = abs(net_grid_kw[t] - physical_net)
            if res_settle > max_balance_res:
                max_balance_res = res_settle
            if res_phys > max_balance_res:
                max_balance_res = res_phys

            if bat.capacity_kwh > 0.0:
                expected_soc = (
                    bat.retention_factor * prev_soc
                    + bat.charge_efficiency * p_ch_kw[t] * dt
                    - (p_dis_kw[t] / bat.discharge_efficiency) * dt
                )
            else:
                expected_soc = 0.0
            soc_err = abs(soc_kwh[t] - expected_soc)
            if soc_err > max_soc_res:
                max_soc_res = soc_err
            prev_soc = soc_kwh[t]

        scenario_costs.append(total_cost_eur)
        probs.append(scen.probability)

        scen_shed_kwh = math.fsum(v * dt for v in p_shed_kw)
        scen_curt_kwh = math.fsum(v * dt for v in p_curt_kw)
        scen_imb_up_kwh = math.fsum(v * dt for v in imb_up_kw)
        scen_imb_dn_kwh = math.fsum(v * dt for v in imb_dn_kw)
        exp_shed_terms.append(scen.probability * scen_shed_kwh)
        exp_curt_terms.append(scen.probability * scen_curt_kwh)
        exp_imb_up_terms.append(scen.probability * scen_imb_up_kwh)
        exp_imb_dn_terms.append(scen.probability * scen_imb_dn_kwh)
        if scen_shed_kwh > _ZERO_SNAP_TOL:
            shed_prob_terms.append(scen.probability)

        scenario_outputs.append(
            {
                "scenario_id": scen.scenario_id,
                "probability": scen.probability,
                "total_cost_eur": total_cost_eur,
                "da_cost_eur": da_cost_eur,
                "imbalance_cost_eur": imbalance_cost_eur,
                "degradation_cost_eur": degradation_cost_eur,
                "curtailment_cost_eur": curtailment_cost_eur,
                "load_shedding_cost_eur": load_shedding_cost_eur,
                "demand_charge_eur": demand_charge_eur,
                "peak_import_kw": peak_import_kw,
                "net_grid_kw": net_grid_kw,
                "imb_up_kw": imb_up_kw,
                "imb_dn_kw": imb_dn_kw,
                "battery_charge_kw": p_ch_kw,
                "battery_discharge_kw": p_dis_kw,
                "battery_soc_kwh": soc_kwh,
                "battery_initial_soc_kwh": init_e,
                "battery_terminal_soc_kwh": soc_kwh[-1],
                "pv_curtailment_kw": p_curt_kw,
                "load_shedding_kw": p_shed_kw,
                "max_energy_balance_residual_kw": max_balance_res,
                "max_soc_residual_kwh": max_soc_res,
            }
        )

    risk_stats = compute_discrete_cvar(scenario_costs, probs, spec.cvar_alpha)
    expected_cost_eur = risk_stats["expected_cost_eur"]
    cvar_eur = risk_stats["cvar_eur"]
    var_eur = risk_stats["var_eur"]
    objective_eur = (1.0 - risk_aversion) * expected_cost_eur + risk_aversion * cvar_eur

    lp_var_eta_eur: float | None = None
    lp_cvar_eur: float | None = None
    if use_cvar:
        lp_var_eta_eur = float(sol[cvar_base])
        lp_cvar_eur = lp_var_eta_eur + (
            math.fsum(
                spec.scenarios[s_idx].probability
                * max(0.0, float(sol[cvar_base + 1 + s_idx]))
                for s_idx in range(S)
            )
            / (1.0 - spec.cvar_alpha)
        )

    # Tail-exceedance / chance-constraint diagnostics
    budget_exc_prob: float | None = None
    budget_exc_count: int | None = None
    if spec.cost_budget_eur is not None:
        exc_probs = [
            scen.probability
            for scen, c_val in zip(spec.scenarios, scenario_costs, strict=True)
            if c_val > spec.cost_budget_eur + _ZERO_SNAP_TOL
        ]
        budget_exc_prob = math.fsum(exc_probs)
        budget_exc_count = len(exc_probs)

    peak_exc_prob: float | None = None
    peak_exc_count: int | None = None
    if spec.peak_threshold_kw is not None:
        exc_peak_probs = [
            scen.probability
            for scen, s_out in zip(spec.scenarios, scenario_outputs, strict=True)
            if float(s_out["peak_import_kw"]) > spec.peak_threshold_kw + _ZERO_SNAP_TOL
        ]
        peak_exc_prob = math.fsum(exc_peak_probs)
        peak_exc_count = len(exc_peak_probs)

    return {
        "status": "optimal",
        "horizon_steps": T,
        "dt_hours": dt,
        "scenario_count": S,
        "risk_aversion": risk_aversion,
        "cvar_alpha": spec.cvar_alpha,
        "objective_eur": objective_eur,
        "expected_cost_eur": expected_cost_eur,
        "var_eur": var_eur,
        "cvar_eur": cvar_eur,
        "lp_cvar_eur": lp_cvar_eur,
        "lp_var_eta_eur": lp_var_eta_eur,
        "worst_case_cost_eur": risk_stats["worst_case_cost_eur"],
        "best_case_cost_eur": risk_stats["best_case_cost_eur"],
        "cost_std_eur": risk_stats["cost_std_eur"],
        "first_stage": {
            "da_buy_kw": da_buy_kw,
            "da_sell_kw": da_sell_kw,
            "da_net_kw": da_net_kw,
            "da_buy_kwh": math.fsum(v * dt for v in da_buy_kw),
            "da_sell_kwh": math.fsum(v * dt for v in da_sell_kw),
        },
        "scenarios": scenario_outputs,
        "tail_diagnostics": {
            "var_eur": var_eur,
            "cvar_eur": cvar_eur,
            "cost_budget_eur": spec.cost_budget_eur,
            "cost_budget_exceedance_prob": budget_exc_prob,
            "cost_budget_exceedance_count": budget_exc_count,
            "peak_threshold_kw": spec.peak_threshold_kw,
            "peak_threshold_exceedance_prob": peak_exc_prob,
            "peak_threshold_exceedance_count": peak_exc_count,
            "load_shedding_prob": math.fsum(shed_prob_terms),
            "expected_load_shedding_kwh": math.fsum(exp_shed_terms),
            "expected_pv_curtailment_kwh": math.fsum(exp_curt_terms),
            "expected_imbalance_up_kwh": math.fsum(exp_imb_up_terms),
            "expected_imbalance_dn_kwh": math.fsum(exp_imb_dn_terms),
        },
    }


def _single_scenario_spec(
    spec: _ProblemSpec,
    scenario: _ScenarioSpec,
    *,
    risk_aversion: float = 0.0,
) -> _ProblemSpec:
    unit_scenario = _ScenarioSpec(
        scenario_id=scenario.scenario_id,
        probability=1.0,
        demand_kw=scenario.demand_kw,
        pv_kw=scenario.pv_kw,
        da_import_price=scenario.da_import_price,
        da_export_price=scenario.da_export_price,
        imb_deficit_price=scenario.imb_deficit_price,
        imb_surplus_price=scenario.imb_surplus_price,
    )
    return _ProblemSpec(
        horizon_steps=spec.horizon_steps,
        dt_hours=spec.dt_hours,
        grid_import_limit_kw=spec.grid_import_limit_kw,
        grid_export_limit_kw=spec.grid_export_limit_kw,
        battery=spec.battery,
        scenarios=(unit_scenario,),
        allow_pv_curtailment=spec.allow_pv_curtailment,
        pv_curtailment_cost_eur_per_kwh=spec.pv_curtailment_cost_eur_per_kwh,
        allow_load_shedding=spec.allow_load_shedding,
        voll_eur_per_kwh=spec.voll_eur_per_kwh,
        demand_charge_eur_per_kw=spec.demand_charge_eur_per_kw,
        risk_aversion=risk_aversion,
        cvar_alpha=spec.cvar_alpha,
        cost_budget_eur=spec.cost_budget_eur,
        peak_threshold_kw=spec.peak_threshold_kw,
    )


def _expected_scenario(spec: _ProblemSpec) -> _ScenarioSpec:
    T = spec.horizon_steps
    scens = spec.scenarios
    return _ScenarioSpec(
        scenario_id="expected_value",
        probability=1.0,
        demand_kw=tuple(
            math.fsum(s.probability * s.demand_kw[t] for s in scens) for t in range(T)
        ),
        pv_kw=tuple(
            math.fsum(s.probability * s.pv_kw[t] for s in scens) for t in range(T)
        ),
        da_import_price=tuple(
            math.fsum(s.probability * s.da_import_price[t] for s in scens)
            for t in range(T)
        ),
        da_export_price=tuple(
            math.fsum(s.probability * s.da_export_price[t] for s in scens)
            for t in range(T)
        ),
        imb_deficit_price=tuple(
            math.fsum(s.probability * s.imb_deficit_price[t] for s in scens)
            for t in range(T)
        ),
        imb_surplus_price=tuple(
            math.fsum(s.probability * s.imb_surplus_price[t] for s in scens)
            for t in range(T)
        ),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def solve_stochastic_dispatch(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve the two-stage stochastic & CVaR-constrained BESS/microgrid LP.

    Args:
        payload: Dict specifying ``scenarios``, market prices (EUR/kWh),
            ``grid_import_limit_kw`` / ``grid_export_limit_kw`` (kW),
            ``dt_hours`` (h), optional ``battery`` config (kWh, kW, efficiencies,
            SoC fractions, self-discharge rate, terminal mode, degradation),
            ``risk_aversion`` (lambda in ``[0, 1]``), ``cvar_alpha`` in ``(0, 1)``,
            and optional penalty/diagnostic settings.

    Returns:
        Dict with optimal first-stage DA schedule, per-scenario second-stage
        recourse schedules and cost breakdowns, exact ``VaR`` / ``CVaR`` metrics,
        LP auxiliary verification values, and tail-exceedance diagnostics.
    """
    spec = _parse_problem(payload)
    return _solve_core_lp(spec, risk_aversion=spec.risk_aversion)


def calculate_stochastic_dispatch(payload: dict[str, Any]) -> dict[str, Any]:
    """Run full two-stage stochastic dispatch with WS, RP, EV/EEV, EVPI, and VSS.

    Computes:
      - **RP (Recourse Problem):** risk-neutral (``lambda = 0``) and, if
        ``risk_aversion > 0``, risk-averse stochastic solutions.
      - **WS (Wait-and-See / Perfect Information):** independent optimal
        deterministic dispatch per scenario weighted by scenario probability.
      - **EV & EEV:** deterministic expected-value problem producing first-stage
        commitment ``x_EV``, evaluated under optimal second-stage recourse across
        all real scenarios.
      - **EVPI = RP_neutral - WS >= 0** and **VSS = EEV - RP_neutral >= 0**.
      - **Risk-averse comparison:** ``cvar_reduction_eur >= 0`` and
        ``expected_cost_premium_eur >= 0``.

    Args:
        payload: Same input schema as :func:`solve_stochastic_dispatch`.

    Returns:
        Dict containing ``dispatch`` (primary solution at requested
        ``risk_aversion``), ``rp_neutral``, ``stochastic_value`` (WS/RP/EEV/EVPI/VSS),
        ``risk_comparison``, ``ev_first_stage``, ``ws_scenarios``, and
        ``eev_scenarios``.
    """
    spec = _parse_problem(payload)

    # 1. Recourse Problem (risk-neutral and optionally risk-averse)
    rp_neutral = _solve_core_lp(spec, risk_aversion=0.0)
    if spec.risk_aversion > 0.0:
        primary_dispatch = _solve_core_lp(spec, risk_aversion=spec.risk_aversion)
    else:
        primary_dispatch = rp_neutral

    # 2. Wait-and-See (perfect information per scenario)
    ws_scenarios: list[dict[str, Any]] = []
    ws_cost_terms: list[float] = []
    for scen in spec.scenarios:
        ws_sol = _solve_core_lp(_single_scenario_spec(spec, scen), risk_aversion=0.0)
        ws_cost = float(ws_sol["expected_cost_eur"])
        ws_cost_terms.append(scen.probability * ws_cost)
        ws_scenarios.append(
            {
                "scenario_id": scen.scenario_id,
                "probability": scen.probability,
                "perfect_info_cost_eur": ws_cost,
                "da_net_kw": list(ws_sol["first_stage"]["da_net_kw"]),
            }
        )
    ws_expected_cost = math.fsum(ws_cost_terms)

    # 3. Expected Value (EV) deterministic solution -> EEV recourse evaluation
    ev_scen = _expected_scenario(spec)
    ev_sol = _solve_core_lp(_single_scenario_spec(spec, ev_scen), risk_aversion=0.0)
    ev_deterministic_cost = float(ev_sol["expected_cost_eur"])
    ev_da_buy: list[float] = list(ev_sol["first_stage"]["da_buy_kw"])
    ev_da_sell: list[float] = list(ev_sol["first_stage"]["da_sell_kw"])
    ev_da_net: list[float] = list(ev_sol["first_stage"]["da_net_kw"])

    eev_scenarios: list[dict[str, Any]] = []
    eev_costs: list[float] = []
    probs: list[float] = []
    for scen in spec.scenarios:
        eev_s = _solve_core_lp(
            _single_scenario_spec(spec, scen),
            risk_aversion=0.0,
            fixed_da_buy=ev_da_buy,
            fixed_da_sell=ev_da_sell,
        )
        c_val = float(eev_s["expected_cost_eur"])
        eev_costs.append(c_val)
        probs.append(scen.probability)
        eev_scenarios.append(
            {
                "scenario_id": scen.scenario_id,
                "probability": scen.probability,
                "total_cost_eur": c_val,
            }
        )
    eev_stats = compute_discrete_cvar(eev_costs, probs, spec.cvar_alpha)
    eev_expected_cost = eev_stats["expected_cost_eur"]

    # 4. Classical stochastic programming value metrics
    rp_neutral_cost = float(rp_neutral["expected_cost_eur"])
    evpi_eur = _clamp_nonneg_diff(rp_neutral_cost, ws_expected_cost, "EVPI (RP - WS)")
    vss_eur = _clamp_nonneg_diff(eev_expected_cost, rp_neutral_cost, "VSS (EEV - RP)")

    evpi_pct_of_rp = (
        (evpi_eur / abs(rp_neutral_cost)) * 100.0
        if abs(rp_neutral_cost) > 1e-9
        else 0.0
    )
    vss_pct_of_eev = (
        (vss_eur / abs(eev_expected_cost)) * 100.0
        if abs(eev_expected_cost) > 1e-9
        else 0.0
    )

    # 5. Risk-averse vs risk-neutral comparison
    rp_expected_cost = float(primary_dispatch["expected_cost_eur"])
    rp_cvar = float(primary_dispatch["cvar_eur"])
    rp_neutral_cvar = float(rp_neutral["cvar_eur"])
    expected_cost_premium_eur = _clamp_nonneg_diff(
        rp_expected_cost, rp_neutral_cost, "expected_cost_premium"
    )
    cvar_reduction_eur = _clamp_nonneg_diff(rp_neutral_cvar, rp_cvar, "cvar_reduction")

    return {
        "status": "optimal",
        "dispatch": primary_dispatch,
        "rp_neutral": rp_neutral,
        "stochastic_value": {
            "ws_expected_cost_eur": ws_expected_cost,
            "rp_neutral_expected_cost_eur": rp_neutral_cost,
            "eev_expected_cost_eur": eev_expected_cost,
            "eev_cvar_eur": eev_stats["cvar_eur"],
            "ev_deterministic_cost_eur": ev_deterministic_cost,
            "evpi_eur": evpi_eur,
            "vss_eur": vss_eur,
            "evpi_pct_of_rp": evpi_pct_of_rp,
            "vss_pct_of_eev": vss_pct_of_eev,
        },
        "risk_comparison": {
            "risk_aversion": spec.risk_aversion,
            "cvar_alpha": spec.cvar_alpha,
            "rp_expected_cost_eur": rp_expected_cost,
            "rp_cvar_eur": rp_cvar,
            "rp_neutral_expected_cost_eur": rp_neutral_cost,
            "rp_neutral_cvar_eur": rp_neutral_cvar,
            "expected_cost_premium_eur": expected_cost_premium_eur,
            "cvar_reduction_eur": cvar_reduction_eur,
        },
        "ev_first_stage": {
            "da_buy_kw": ev_da_buy,
            "da_sell_kw": ev_da_sell,
            "da_net_kw": ev_da_net,
        },
        "ws_scenarios": ws_scenarios,
        "eev_scenarios": eev_scenarios,
    }


def compute_cvar_pareto_frontier(
    payload: dict[str, Any],
    lambdas: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Compute the exact Expected-Cost vs CVaR_alpha Pareto frontier across lambdas.

    Args:
        payload: Same input schema as :func:`solve_stochastic_dispatch`.
        lambdas: Optional non-empty sequence of risk-aversion weights in ``[0, 1]``.
            Defaults to ``(0.0, 0.25, 0.5, 0.75, 1.0)``. Evaluated in ascending order.

    Returns:
        Dict with ``cvar_alpha``, ordered frontier ``points``, exact monotonicity
        flags (``is_expected_cost_monotone``, ``is_cvar_monotone``), and total
        trade-off spans across the frontier.
    """
    spec = _parse_problem(payload)
    if lambdas is None:
        raw_lambdas: Sequence[float] = _DEFAULT_PARETO_LAMBDAS
    else:
        if isinstance(lambdas, (str, bytes, Mapping)) or not isinstance(
            lambdas, Sequence
        ):
            raise ValueError("lambdas must be a non-empty sequence of floats in [0, 1]")
        if len(lambdas) == 0:
            raise ValueError("lambdas must not be empty")
        raw_lambdas = lambdas

    validated_lambdas: list[float] = []
    for idx, lam in enumerate(raw_lambdas):
        lam_f = _validate_finite_float(lam, f"lambdas[{idx}]")
        if not (0.0 <= lam_f <= 1.0):
            raise ValueError(f"lambdas[{idx}] must be in [0, 1] (got {lam_f})")
        validated_lambdas.append(lam_f)

    ordered_lambdas = sorted(validated_lambdas)

    points: list[dict[str, Any]] = []
    base_expected: float | None = None
    base_cvar: float | None = None

    for lam in ordered_lambdas:
        sol = _solve_core_lp(spec, risk_aversion=lam)
        exp_cost = float(sol["expected_cost_eur"])
        cvar_val = float(sol["cvar_eur"])
        if base_expected is None:
            base_expected = exp_cost
            base_cvar = cvar_val
        assert base_cvar is not None
        points.append(
            {
                "risk_aversion": lam,
                "objective_eur": float(sol["objective_eur"]),
                "expected_cost_eur": exp_cost,
                "var_eur": float(sol["var_eur"]),
                "cvar_eur": cvar_val,
                "worst_case_cost_eur": float(sol["worst_case_cost_eur"]),
                "expected_cost_premium_eur": _clamp_nonneg_diff(
                    exp_cost, base_expected, "frontier_expected_cost_premium"
                ),
                "cvar_reduction_eur": _clamp_nonneg_diff(
                    base_cvar, cvar_val, "frontier_cvar_reduction"
                ),
                "da_net_kw": list(sol["first_stage"]["da_net_kw"]),
            }
        )

    is_exp_monotone = True
    is_cvar_monotone = True
    for idx in range(1, len(points)):
        prev_e = float(points[idx - 1]["expected_cost_eur"])
        curr_e = float(points[idx]["expected_cost_eur"])
        prev_c = float(points[idx - 1]["cvar_eur"])
        curr_c = float(points[idx]["cvar_eur"])
        tol_e = 1e-6 * max(1.0, abs(prev_e), abs(curr_e))
        tol_c = 1e-6 * max(1.0, abs(prev_c), abs(curr_c))
        if curr_e + tol_e < prev_e:
            is_exp_monotone = False
        if curr_c - tol_c > prev_c:
            is_cvar_monotone = False

    max_cvar_red = float(points[-1]["cvar_reduction_eur"]) if points else 0.0
    max_exp_prem = float(points[-1]["expected_cost_premium_eur"]) if points else 0.0

    return {
        "status": "optimal",
        "cvar_alpha": spec.cvar_alpha,
        "points": points,
        "is_expected_cost_monotone": is_exp_monotone,
        "is_cvar_monotone": is_cvar_monotone,
        "max_cvar_reduction_eur": max_cvar_red,
        "max_expected_cost_premium_eur": max_exp_prem,
    }


def solve_rolling_stochastic_dispatch(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve a long-horizon (e.g. 8,760h) dispatch as consecutive stochastic blocks.

    Partitions the full horizon into sequential blocks of ``block_steps``
    (default 24 steps, i.e. daily day-ahead commitment blocks) and stitches
    the first-stage schedules, per-scenario recourse trajectories, and battery
    SoC across block boundaries.

    Args:
        payload: Same input schema as :func:`solve_stochastic_dispatch`, plus
            optional ``block_steps`` (int >= 1, default 24) and
            ``soc_carryover`` in ``{"per_scenario", "expected", "reset"}``
            (default ``"per_scenario"``).

    Returns:
        Dict with full-horizon stitched first-stage and per-scenario series,
        exact full-horizon energy-balance and SoC residuals, aggregate cost and
        CVaR statistics, and per-block summaries.
    """
    spec = _parse_problem(payload)
    block_steps = _validate_positive_int(
        payload.get("block_steps", _DEFAULT_BLOCK_STEPS), "block_steps"
    )
    soc_carryover = payload.get("soc_carryover", _DEFAULT_SOC_CARRYOVER)
    if (
        not isinstance(soc_carryover, str)
        or soc_carryover not in _VALID_CARRYOVER_MODES
    ):
        raise ValueError(
            f"soc_carryover must be one of {sorted(_VALID_CARRYOVER_MODES)}"
        )

    T = spec.horizon_steps
    S = len(spec.scenarios)
    bat = spec.battery
    dt = spec.dt_hours

    current_init_soc: tuple[float, ...] = tuple(bat.initial_soc_kwh for _ in range(S))

    stitched_da_buy: list[float] = []
    stitched_da_sell: list[float] = []
    stitched_da_net: list[float] = []

    scen_net_grid: list[list[float]] = [[] for _ in range(S)]
    scen_imb_up: list[list[float]] = [[] for _ in range(S)]
    scen_imb_dn: list[list[float]] = [[] for _ in range(S)]
    scen_ch: list[list[float]] = [[] for _ in range(S)]
    scen_dis: list[list[float]] = [[] for _ in range(S)]
    scen_soc: list[list[float]] = [[] for _ in range(S)]
    scen_curt: list[list[float]] = [[] for _ in range(S)]
    scen_shed: list[list[float]] = [[] for _ in range(S)]

    scen_da_cost_parts: list[list[float]] = [[] for _ in range(S)]
    scen_imb_cost_parts: list[list[float]] = [[] for _ in range(S)]
    scen_deg_cost_parts: list[list[float]] = [[] for _ in range(S)]
    scen_curt_cost_parts: list[list[float]] = [[] for _ in range(S)]
    scen_shed_cost_parts: list[list[float]] = [[] for _ in range(S)]
    scen_demand_charge_parts: list[list[float]] = [[] for _ in range(S)]
    scen_total_cost_parts: list[list[float]] = [[] for _ in range(S)]

    blocks_summary: list[dict[str, Any]] = []
    block_idx = 0

    for start in range(0, T, block_steps):
        end = min(start + block_steps, T)
        sub_scenarios = tuple(
            _ScenarioSpec(
                scenario_id=scen.scenario_id,
                probability=scen.probability,
                demand_kw=scen.demand_kw[start:end],
                pv_kw=scen.pv_kw[start:end],
                da_import_price=scen.da_import_price[start:end],
                da_export_price=scen.da_export_price[start:end],
                imb_deficit_price=scen.imb_deficit_price[start:end],
                imb_surplus_price=scen.imb_surplus_price[start:end],
            )
            for scen in spec.scenarios
        )
        sub_spec = _ProblemSpec(
            horizon_steps=end - start,
            dt_hours=dt,
            grid_import_limit_kw=spec.grid_import_limit_kw,
            grid_export_limit_kw=spec.grid_export_limit_kw,
            battery=bat,
            scenarios=sub_scenarios,
            allow_pv_curtailment=spec.allow_pv_curtailment,
            pv_curtailment_cost_eur_per_kwh=spec.pv_curtailment_cost_eur_per_kwh,
            allow_load_shedding=spec.allow_load_shedding,
            voll_eur_per_kwh=spec.voll_eur_per_kwh,
            demand_charge_eur_per_kw=spec.demand_charge_eur_per_kw,
            risk_aversion=spec.risk_aversion,
            cvar_alpha=spec.cvar_alpha,
            cost_budget_eur=None,
            peak_threshold_kw=spec.peak_threshold_kw,
        )
        block_res = _solve_core_lp(
            sub_spec,
            risk_aversion=spec.risk_aversion,
            initial_soc_kwh_by_scenario=current_init_soc,
        )

        stitched_da_buy.extend(block_res["first_stage"]["da_buy_kw"])
        stitched_da_sell.extend(block_res["first_stage"]["da_sell_kw"])
        stitched_da_net.extend(block_res["first_stage"]["da_net_kw"])

        term_socs: list[float] = []
        for s_idx, s_out in enumerate(block_res["scenarios"]):
            scen_net_grid[s_idx].extend(s_out["net_grid_kw"])
            scen_imb_up[s_idx].extend(s_out["imb_up_kw"])
            scen_imb_dn[s_idx].extend(s_out["imb_dn_kw"])
            scen_ch[s_idx].extend(s_out["battery_charge_kw"])
            scen_dis[s_idx].extend(s_out["battery_discharge_kw"])
            scen_soc[s_idx].extend(s_out["battery_soc_kwh"])
            scen_curt[s_idx].extend(s_out["pv_curtailment_kw"])
            scen_shed[s_idx].extend(s_out["load_shedding_kw"])

            scen_da_cost_parts[s_idx].append(float(s_out["da_cost_eur"]))
            scen_imb_cost_parts[s_idx].append(float(s_out["imbalance_cost_eur"]))
            scen_deg_cost_parts[s_idx].append(float(s_out["degradation_cost_eur"]))
            scen_curt_cost_parts[s_idx].append(float(s_out["curtailment_cost_eur"]))
            scen_shed_cost_parts[s_idx].append(float(s_out["load_shedding_cost_eur"]))
            scen_demand_charge_parts[s_idx].append(float(s_out["demand_charge_eur"]))
            scen_total_cost_parts[s_idx].append(float(s_out["total_cost_eur"]))
            term_socs.append(float(s_out["battery_terminal_soc_kwh"]))

        blocks_summary.append(
            {
                "block_index": block_idx,
                "start_step": start,
                "end_step": end,
                "expected_cost_eur": float(block_res["expected_cost_eur"]),
                "cvar_eur": float(block_res["cvar_eur"]),
            }
        )
        block_idx += 1

        if bat.capacity_kwh > 0.0:
            if soc_carryover == "per_scenario":
                current_init_soc = tuple(
                    min(bat.soc_max_kwh, max(bat.soc_min_kwh, val)) for val in term_socs
                )
            elif soc_carryover == "expected":
                exp_soc = math.fsum(
                    spec.scenarios[s_idx].probability * term_socs[s_idx]
                    for s_idx in range(S)
                )
                clamped_exp = min(bat.soc_max_kwh, max(bat.soc_min_kwh, exp_soc))
                current_init_soc = tuple(clamped_exp for _ in range(S))
            else:
                current_init_soc = tuple(bat.initial_soc_kwh for _ in range(S))

    # Stitch full-horizon scenario diagnostics and verify conservation
    stitched_scenarios: list[dict[str, Any]] = []
    full_costs: list[float] = []
    probs: list[float] = []

    for s_idx, scen in enumerate(spec.scenarios):
        total_cost = math.fsum(scen_total_cost_parts[s_idx])
        full_costs.append(total_cost)
        probs.append(scen.probability)

        max_bal_res = 0.0
        max_soc_res = 0.0
        prev_e = bat.initial_soc_kwh
        for t in range(T):
            settle = stitched_da_net[t] + (
                scen_imb_up[s_idx][t] - scen_imb_dn[s_idx][t]
            )
            phys = (
                scen.demand_kw[t]
                - scen_shed[s_idx][t]
                - (scen.pv_kw[t] - scen_curt[s_idx][t])
                + scen_ch[s_idx][t]
                - scen_dis[s_idx][t]
            )
            max_bal_res = max(
                max_bal_res,
                abs(scen_net_grid[s_idx][t] - settle),
                abs(scen_net_grid[s_idx][t] - phys),
            )
            if soc_carryover == "per_scenario" or t == 0 or (t % block_steps != 0):
                if bat.capacity_kwh > 0.0:
                    exp_e = (
                        bat.retention_factor * prev_e
                        + bat.charge_efficiency * scen_ch[s_idx][t] * dt
                        - (scen_dis[s_idx][t] / bat.discharge_efficiency) * dt
                    )
                else:
                    exp_e = 0.0
                max_soc_res = max(max_soc_res, abs(scen_soc[s_idx][t] - exp_e))
            prev_e = scen_soc[s_idx][t]

        stitched_scenarios.append(
            {
                "scenario_id": scen.scenario_id,
                "probability": scen.probability,
                "total_cost_eur": total_cost,
                "da_cost_eur": math.fsum(scen_da_cost_parts[s_idx]),
                "imbalance_cost_eur": math.fsum(scen_imb_cost_parts[s_idx]),
                "degradation_cost_eur": math.fsum(scen_deg_cost_parts[s_idx]),
                "curtailment_cost_eur": math.fsum(scen_curt_cost_parts[s_idx]),
                "load_shedding_cost_eur": math.fsum(scen_shed_cost_parts[s_idx]),
                "demand_charge_eur": math.fsum(scen_demand_charge_parts[s_idx]),
                "peak_import_kw": max(0.0, max(scen_net_grid[s_idx])),
                "net_grid_kw": scen_net_grid[s_idx],
                "imb_up_kw": scen_imb_up[s_idx],
                "imb_dn_kw": scen_imb_dn[s_idx],
                "battery_charge_kw": scen_ch[s_idx],
                "battery_discharge_kw": scen_dis[s_idx],
                "battery_soc_kwh": scen_soc[s_idx],
                "battery_initial_soc_kwh": bat.initial_soc_kwh,
                "battery_terminal_soc_kwh": scen_soc[s_idx][-1],
                "pv_curtailment_kw": scen_curt[s_idx],
                "load_shedding_kw": scen_shed[s_idx],
                "max_energy_balance_residual_kw": max_bal_res,
                "max_soc_residual_kwh": max_soc_res,
            }
        )

    full_stats = compute_discrete_cvar(full_costs, probs, spec.cvar_alpha)
    return {
        "status": "optimal",
        "horizon_steps": T,
        "dt_hours": dt,
        "scenario_count": S,
        "block_steps": block_steps,
        "block_count": len(blocks_summary),
        "soc_carryover": soc_carryover,
        "risk_aversion": spec.risk_aversion,
        "cvar_alpha": spec.cvar_alpha,
        "expected_cost_eur": full_stats["expected_cost_eur"],
        "var_eur": full_stats["var_eur"],
        "cvar_eur": full_stats["cvar_eur"],
        "worst_case_cost_eur": full_stats["worst_case_cost_eur"],
        "best_case_cost_eur": full_stats["best_case_cost_eur"],
        "first_stage": {
            "da_buy_kw": stitched_da_buy,
            "da_sell_kw": stitched_da_sell,
            "da_net_kw": stitched_da_net,
            "da_buy_kwh": math.fsum(v * dt for v in stitched_da_buy),
            "da_sell_kwh": math.fsum(v * dt for v in stitched_da_sell),
        },
        "scenarios": stitched_scenarios,
        "blocks": blocks_summary,
    }
