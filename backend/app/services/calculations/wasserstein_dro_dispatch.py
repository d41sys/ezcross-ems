"""Type-1 Wasserstein distributionally robust optimization (W-DRO) dispatch engine.

Pure calculation module (no DB access, no I/O, no framework imports).
All public entrypoints are deterministic dict-in / dict-out functions backed by
a sparse SciPy HiGHS linear program (with conditional MILP battery exclusivity
when lossy simultaneous charging/discharging could occur under negative prices).

Formulation overview
--------------------
Given empirical scenarios ``i in {0, ..., N-1}`` with strictly positive
probabilities ``p_i`` summing to 1 over horizon ``t in {0, ..., T-1}`` with step
duration ``dt_hours`` and empirical net load ``xi_hat[i, t] = d[i, t] - g[i, t]``,
box support bounds ``xi_min[t] <= xi[t] <= xi_max[t]``, and a Type-1 Wasserstein
ambiguity ball of radius ``epsilon >= 0`` [kWh] under the ``l_1`` energy-transport
metric ``d(xi, xi_hat) = sum_t |xi[t] - xi_hat[t]| * dt_hours``:

- **First-stage (here-and-now):**
  Day-ahead commitment ``p_da_buy[t] in [0, P_imp_max]``,
  ``p_da_sell[t] in [0, P_exp_max]``, net ``p_da[t] = p_da_buy[t] - p_da_sell[t]``.
- **Second-stage nominal recourse per scenario ``i``:**
  BESS charge ``p_ch[i, t]``, discharge ``p_dis[i, t]``, end-of-step SoC
  ``e[i, t]``, optional PV curtailment ``p_curt[i, t]``, optional load shedding
  ``p_shed[i, t]``, optional peak import ``p_peak[i]``, and physical net grid flow
  ``p_net[i, t] = (d[i, t] - g[i, t]) + p_ch[i, t] - p_dis[i, t] + p_curt[i, t] - p_shed[i, t]``
  with residual DA deviation ``z[i, t] = p_net[i, t] - p_da[t]``.
- **Exact dual-price imbalance recourse coupled with Type-1 Wasserstein dual epigraph:**
  With deficit penalty ``c_plus[i, t]`` and surplus settlement price
  ``c_minus[i, t]`` (``c_plus >= c_minus``), perturbation bounds
  ``d_hi[i, t] = max(0, xi_max[t] - xi_hat[i, t])`` and
  ``d_lo[i, t] = max(0, xi_hat[i, t] - xi_min[t])``, dual multiplier
  ``lambda >= 0``, and linear epigraph variables ``u_pos[i, t], u_neg[i, t] >= 0``
  and ``q[i, t]``:
    ``u_pos[i, t] >= (c_plus[i, t] - lambda) * d_hi[i, t] * dt``
    ``u_pos[i, t] >= (-c_plus[i, t] - lambda) * d_lo[i, t] * dt``
    ``u_neg[i, t] >= (c_minus[i, t] - lambda) * d_hi[i, t] * dt``
    ``u_neg[i, t] >= (-c_minus[i, t] - lambda) * d_lo[i, t] * dt``
    ``q[i, t] >= c_plus[i, t] * z[i, t] * dt + u_pos[i, t]``
    ``q[i, t] >= c_minus[i, t] * z[i, t] * dt + u_neg[i, t]``
- **Objective (with optional CVaR weighting ``beta`` at confidence ``alpha``):**
  ``min lambda * epsilon + (1 - beta) * sum_i p_i * s_i + beta * (eta + (1/(1-alpha)) * sum_i p_i * v_i)``
  subject to ``v_i >= s_i - eta``, ``v_i >= 0``.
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

from app.services.calculations.stochastic_dispatch import compute_discrete_cvar

# ---------------------------------------------------------------------------
# Module-level constants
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
_DEFAULT_CVAR_ALPHA: float = 0.95
_DEFAULT_SUPPORT_MARGIN_KW: float = 10.0
_DEFAULT_WASSERSTEIN_RADIUS_KWH: float = 0.0
_DEFAULT_FRONTIER_RADII_KWH: tuple[float, ...] = (0.0, 2.5, 5.0, 10.0, 20.0, 40.0)
_DEFAULT_OOS_VARIANCE_SCALE: float = 1.25
_DEFAULT_OOS_TAIL_PROBABILITY: float = 0.20
_DEFAULT_OOS_TEST_SCENARIOS: int = 24
_DEFAULT_OOS_SEED: int = 42

_PROB_SUM_TOL: float = 1e-6
_ZERO_SNAP_TOL: float = 1e-11
_PHYSICS_TOL: float = 1e-5
_SIMUL_TOL: float = 1e-9
_MILP_REL_GAP: float = 1e-9
_MONOTONE_REL_TOL: float = 1e-6
_OOS_CVAR_ALPHA: float = 0.95
_VALID_TERMINAL_MODES: frozenset[str] = frozenset(
    {"free", "cyclic", "at_least_initial"}
)


# ---------------------------------------------------------------------------
# Internal immutable dataclasses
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
class _ShiftSpec:
    mean_shift_kw: float
    variance_scale: float
    tail_spike_kw: float
    tail_probability: float
    n_test_scenarios: int
    seed: int


@dataclass(frozen=True)
class _DroProblemSpec:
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
    wasserstein_radius_kwh: float
    support_margin_kw: float
    net_load_min_kw: tuple[float, ...]
    net_load_max_kw: tuple[float, ...]
    shift_spec: _ShiftSpec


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


def _validate_nonneg_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be an integer >= 0")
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
    return 0.0 if abs(value) <= _ZERO_SNAP_TOL else value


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


def _parse_shift_spec(raw: object, support_margin_kw: float) -> _ShiftSpec:
    if raw is None:
        return _ShiftSpec(
            mean_shift_kw=0.0,
            variance_scale=_DEFAULT_OOS_VARIANCE_SCALE,
            tail_spike_kw=max(0.0, 0.5 * support_margin_kw),
            tail_probability=_DEFAULT_OOS_TAIL_PROBABILITY,
            n_test_scenarios=_DEFAULT_OOS_TEST_SCENARIOS,
            seed=_DEFAULT_OOS_SEED,
        )

    cfg = _require_mapping(raw, "out_of_sample_shift")
    mean_shift_kw = _validate_finite_float(
        cfg.get("mean_shift_kw", 0.0), "out_of_sample_shift.mean_shift_kw"
    )
    variance_scale = _validate_finite_float(
        cfg.get("variance_scale", _DEFAULT_OOS_VARIANCE_SCALE),
        "out_of_sample_shift.variance_scale",
    )
    if variance_scale <= 0.0:
        raise ValueError("out_of_sample_shift.variance_scale must be > 0")

    tail_spike_kw = _validate_finite_float(
        cfg.get("tail_spike_kw", 0.0), "out_of_sample_shift.tail_spike_kw"
    )
    if tail_spike_kw < 0.0:
        raise ValueError("out_of_sample_shift.tail_spike_kw must be >= 0")

    tail_probability = _validate_finite_float(
        cfg.get("tail_probability", _DEFAULT_OOS_TAIL_PROBABILITY),
        "out_of_sample_shift.tail_probability",
    )
    if not (0.0 <= tail_probability <= 1.0):
        raise ValueError("out_of_sample_shift.tail_probability must be in [0, 1]")

    n_test_scenarios = _validate_positive_int(
        cfg.get("n_test_scenarios", _DEFAULT_OOS_TEST_SCENARIOS),
        "out_of_sample_shift.n_test_scenarios",
    )
    seed = _validate_nonneg_int(
        cfg.get("seed", _DEFAULT_OOS_SEED), "out_of_sample_shift.seed"
    )
    return _ShiftSpec(
        mean_shift_kw=mean_shift_kw,
        variance_scale=variance_scale,
        tail_spike_kw=tail_spike_kw,
        tail_probability=tail_probability,
        n_test_scenarios=n_test_scenarios,
        seed=seed,
    )


def _get_optional_price(
    container: Mapping[str, Any], primary_key: str, alias_key: str
) -> object:
    if primary_key in container and container[primary_key] is not None:
        return container[primary_key]
    if alias_key in container and container[alias_key] is not None:
        return container[alias_key]
    return None


def _parse_dro_problem(payload: Mapping[str, Any]) -> _DroProblemSpec:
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

    wasserstein_radius_kwh = _validate_finite_float(
        cfg.get("wasserstein_radius_kwh", _DEFAULT_WASSERSTEIN_RADIUS_KWH),
        "wasserstein_radius_kwh",
    )
    if wasserstein_radius_kwh < 0.0:
        raise ValueError("wasserstein_radius_kwh must be >= 0")

    support_margin_kw = _validate_finite_float(
        cfg.get("support_margin_kw", _DEFAULT_SUPPORT_MARGIN_KW),
        "support_margin_kw",
    )
    if support_margin_kw < 0.0:
        raise ValueError("support_margin_kw must be >= 0")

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
    top_imb_def_raw = _get_optional_price(
        cfg, "imb_deficit_price_eur_per_kwh", "imbalance_up_price_eur_per_kwh"
    )
    top_imb_sur_raw = _get_optional_price(
        cfg, "imb_surplus_price_eur_per_kwh", "imbalance_down_price_eur_per_kwh"
    )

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

        s_imb_def_raw = _get_optional_price(
            s_map, "imb_deficit_price_eur_per_kwh", "imbalance_up_price_eur_per_kwh"
        )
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

        s_imb_sur_raw = _get_optional_price(
            s_map, "imb_surplus_price_eur_per_kwh", "imbalance_down_price_eur_per_kwh"
        )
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

    # Polyhedral box support bounds xi_min[t] <= xi[t] <= xi_max[t]
    emp_min_net = [
        min(s.demand_kw[t] - s.pv_kw[t] for s in scenarios)
        for t in range(horizon_steps)
    ]
    emp_max_net = [
        max(s.demand_kw[t] - s.pv_kw[t] for s in scenarios)
        for t in range(horizon_steps)
    ]
    max_pv_by_t = [max(s.pv_kw[t] for s in scenarios) for t in range(horizon_steps)]

    raw_min = cfg.get("net_load_min_kw")
    raw_max = cfg.get("net_load_max_kw")
    if raw_min is not None:
        net_load_min_kw = _validate_series(
            raw_min, "net_load_min_kw", expected_len=horizon_steps
        )
    else:
        # Respect physical bound d >= 0, g == 0 at night (no negative net load without PV)
        net_load_min_kw = tuple(
            max(0.0, emp_min_net[t] - support_margin_kw)
            if max_pv_by_t[t] <= _ZERO_SNAP_TOL
            else emp_min_net[t] - support_margin_kw
            for t in range(horizon_steps)
        )

    if raw_max is not None:
        net_load_max_kw = _validate_series(
            raw_max, "net_load_max_kw", expected_len=horizon_steps
        )
    else:
        net_load_max_kw = tuple(
            emp_max_net[t] + support_margin_kw for t in range(horizon_steps)
        )

    for t in range(horizon_steps):
        if net_load_min_kw[t] > net_load_max_kw[t] + _ZERO_SNAP_TOL:
            raise ValueError(
                f"net_load_min_kw[{t}] ({net_load_min_kw[t]}) exceeds "
                f"net_load_max_kw[{t}] ({net_load_max_kw[t]})"
            )
        if (
            net_load_min_kw[t] > emp_min_net[t] + 1e-9
            or net_load_max_kw[t] < emp_max_net[t] - 1e-9
        ):
            raise ValueError(
                f"Support bounds at step {t} [{net_load_min_kw[t]}, {net_load_max_kw[t]}] "
                f"must enclose empirical net load [{emp_min_net[t]}, {emp_max_net[t]}]"
            )

    battery = _parse_battery(cfg.get("battery"), dt_hours)
    shift_spec = _parse_shift_spec(cfg.get("out_of_sample_shift"), support_margin_kw)

    return _DroProblemSpec(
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
        wasserstein_radius_kwh=wasserstein_radius_kwh,
        support_margin_kw=support_margin_kw,
        net_load_min_kw=net_load_min_kw,
        net_load_max_kw=net_load_max_kw,
        shift_spec=shift_spec,
    )


# ---------------------------------------------------------------------------
# Battery exclusivity helpers (mirroring stochastic_dispatch.py safeguards)
# ---------------------------------------------------------------------------
def _find_simultaneous_battery_pairs(
    sol: NDArray[np.float64],
    *,
    num_scenarios: int,
    horizon_steps: int,
    scen_offset: int,
    vars_per_scenario: int,
    ch_offset: int,
    dis_offset: int,
) -> list[tuple[int, int]]:
    violations: list[tuple[int, int]] = []
    for s_idx in range(num_scenarios):
        base = scen_offset + s_idx * vars_per_scenario
        for t in range(horizon_steps):
            if (
                float(sol[base + ch_offset + t]) > _SIMUL_TOL
                and float(sol[base + dis_offset + t]) > _SIMUL_TOL
            ):
                violations.append((s_idx, t))
    return violations


def _solve_lp_or_milp(
    *,
    spec: _DroProblemSpec,
    scenarios: Sequence[_ScenarioSpec],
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
    scen_offset: int,
    vars_per_scenario: int,
    ch_offset: int,
    dis_offset: int,
) -> tuple[NDArray[np.float64], float]:
    total_vars = len(bounds)
    A_eq = _csc_matrix((eq_data, (eq_rows, eq_cols)), shape=(eq_row_count, total_vars))
    A_ub = (
        _csc_matrix((ub_data, (ub_rows, ub_cols)), shape=(ub_row_count, total_vars))
        if ub_row_count > 0
        else None
    )
    b_ub = np.array(b_ub_list, dtype=np.float64) if ub_row_count > 0 else None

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
        raise ValueError(
            f"W-DRO dispatch LP failed to solve (status={res.status}): {res.message}"
        )

    sol = np.asarray(res.x, dtype=np.float64)
    fun = float(res.fun)

    bat = spec.battery
    can_waste_heat = (
        bat.capacity_kwh > 0.0
        and bat.max_charge_kw > 0.0
        and bat.max_discharge_kw > 0.0
        and bat.charge_efficiency * bat.discharge_efficiency < 1.0 - 1e-12
    )
    if not can_waste_heat:
        return sol, fun

    S = len(scenarios)
    T = spec.horizon_steps
    violations = _find_simultaneous_battery_pairs(
        sol,
        num_scenarios=S,
        horizon_steps=T,
        scen_offset=scen_offset,
        vars_per_scenario=vars_per_scenario,
        ch_offset=ch_offset,
        dis_offset=dis_offset,
    )
    if not violations:
        return sol, fun

    binary_pairs: set[tuple[int, int]] = set(violations)
    while True:
        ordered_pairs = sorted(binary_pairs)
        n_bin = len(ordered_pairs)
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

        A_eq_m = _csc_matrix(
            (eq_data, (eq_rows, eq_cols)), shape=(eq_row_count, milp_vars)
        )
        m_ub_rows = list(ub_rows)
        m_ub_cols = list(ub_cols)
        m_ub_data = list(ub_data)
        m_b_ub = list(b_ub_list)
        m_row = ub_row_count

        for k, (s_idx, t) in enumerate(ordered_pairs):
            z_col = total_vars + k
            base = scen_offset + s_idx * vars_per_scenario
            ch_col = base + ch_offset + t
            dis_col = base + dis_offset + t
            m_ub_rows.extend((m_row, m_row))
            m_ub_cols.extend((ch_col, z_col))
            m_ub_data.extend((1.0, -bat.max_charge_kw))
            m_b_ub.append(0.0)
            m_row += 1

            m_ub_rows.extend((m_row, m_row))
            m_ub_cols.extend((dis_col, z_col))
            m_ub_data.extend((1.0, bat.max_discharge_kw))
            m_b_ub.append(bat.max_discharge_kw)
            m_row += 1

        A_ub_m = _csc_matrix(
            (m_ub_data, (m_ub_rows, m_ub_cols)), shape=(m_row, milp_vars)
        )
        constraints = [
            _LinearConstraint(A_eq_m, b_eq, b_eq),
            _LinearConstraint(
                A_ub_m,
                np.full(m_row, -np.inf, dtype=np.float64),
                np.array(m_b_ub, dtype=np.float64),
            ),
        ]
        m_res = _milp(
            c=c_milp,
            integrality=integrality,
            bounds=_Bounds(lb=lb, ub=ub),
            constraints=constraints,
            options={"mip_rel_gap": _MILP_REL_GAP},
        )
        if (
            not m_res.success
            or m_res.x is None
            or not bool(np.all(np.isfinite(m_res.x)))
        ):
            raise ValueError(
                f"W-DRO dispatch MILP failed to solve (status={m_res.status}): "
                f"{m_res.message}"
            )
        milp_sol = np.asarray(m_res.x[:total_vars], dtype=np.float64)
        remaining = _find_simultaneous_battery_pairs(
            milp_sol,
            num_scenarios=S,
            horizon_steps=T,
            scen_offset=scen_offset,
            vars_per_scenario=vars_per_scenario,
            ch_offset=ch_offset,
            dis_offset=dis_offset,
        )
        new_pairs = [pair for pair in remaining if pair not in binary_pairs]
        if new_pairs:
            binary_pairs.update(new_pairs)
            continue
        return milp_sol, float(m_res.fun)


# ---------------------------------------------------------------------------
# Core Type-1 Wasserstein DRO Dual LP solver
# ---------------------------------------------------------------------------
def _solve_wdro_core_lp(
    spec: _DroProblemSpec,
    *,
    scenarios: Sequence[_ScenarioSpec] | None = None,
    wasserstein_radius_kwh: float,
    risk_aversion: float,
    fixed_da_buy: Sequence[float] | None = None,
    fixed_da_sell: Sequence[float] | None = None,
    use_support_bounds: bool = True,
) -> dict[str, Any]:
    """Assemble and solve the exact Type-1 Wasserstein dual epigraph LP."""
    scens = tuple(spec.scenarios if scenarios is None else scenarios)
    T = spec.horizon_steps
    S = len(scens)
    dt = spec.dt_hours
    bat = spec.battery
    eps = wasserstein_radius_kwh
    has_demand_charge = spec.demand_charge_eur_per_kw > 0.0
    use_cvar = risk_aversion > 0.0

    # Global Lipschitz bound for dual multiplier lambda >= 0:
    # Any lambda >= max(|c+|, |c-|) yields u_pos = u_neg = 0 identically.
    lambda_max = 0.0
    for scen in scens:
        for t in range(T):
            cand = max(abs(scen.imb_deficit_price[t]), abs(scen.imb_surplus_price[t]))
            if cand > lambda_max:
                lambda_max = cand

    # Variable index layout:
    #   0 .. T-1        : da_buy[t]
    #   T .. 2T-1       : da_sell[t]
    #   2T              : lambda (Wasserstein dual multiplier >= 0)
    # Per scenario i (offset = scen_offset + i * vars_per_scenario):
    #   +0*T .. +1*T-1  : net_grid[i, t]
    #   +1*T .. +2*T-1  : p_ch[i, t]
    #   +2*T .. +3*T-1  : p_dis[i, t]
    #   +3*T .. +4*T-1  : e[i, t]
    #   +4*T .. +5*T-1  : p_curt[i, t]
    #   +5*T .. +6*T-1  : p_shed[i, t]
    #   +6*T .. +7*T-1  : q[i, t]       (worst-case imbalance epigraph)
    #   +7*T .. +8*T-1  : u_pos[i, t]   (upper branch Wasserstein epigraph >= 0)
    #   +8*T .. +9*T-1  : u_neg[i, t]   (lower branch Wasserstein epigraph >= 0)
    #   +9*T            : s[i]          (scenario worst-case total cost)
    #   +9*T + 1        : p_peak[i]     (only when has_demand_charge)
    # CVaR auxiliary (only when use_cvar):
    #   cvar_base       : eta
    #   cvar_base+1+i   : v[i] >= 0
    lam_col = 2 * T
    scen_offset = 2 * T + 1
    ch_offset = 1 * T
    dis_offset = 2 * T
    soc_offset = 3 * T
    curt_offset = 4 * T
    shed_offset = 5 * T
    q_offset = 6 * T
    upos_offset = 7 * T
    uneg_offset = 8 * T
    cost_offset = 9 * T
    peak_offset = 9 * T + 1
    vars_per_scenario = 9 * T + 1 + (1 if has_demand_charge else 0)
    cvar_base = scen_offset + S * vars_per_scenario
    total_vars = cvar_base + (1 + S if use_cvar else 0)

    bounds: list[tuple[float | None, float | None]] = [(0.0, 0.0)] * total_vars

    for t in range(T):
        if fixed_da_buy is not None:
            bounds[t] = (fixed_da_buy[t], fixed_da_buy[t])
        else:
            bounds[t] = (0.0, spec.grid_import_limit_kw)

        if fixed_da_sell is not None:
            bounds[T + t] = (fixed_da_sell[t], fixed_da_sell[t])
        else:
            bounds[T + t] = (0.0, spec.grid_export_limit_kw)

    # At eps == 0, fixing lambda = lambda_max drives u_pos = u_neg = 0 exactly
    # while remaining mathematically exact (zero transport penalty).
    if eps == 0.0 or not use_support_bounds:
        bounds[lam_col] = (lambda_max, lambda_max)
    else:
        bounds[lam_col] = (0.0, lambda_max)

    for s_idx, scen in enumerate(scens):
        base = scen_offset + s_idx * vars_per_scenario
        for t in range(T):
            bounds[base + t] = (-spec.grid_export_limit_kw, spec.grid_import_limit_kw)
            bounds[base + ch_offset + t] = (0.0, bat.max_charge_kw)
            bounds[base + dis_offset + t] = (0.0, bat.max_discharge_kw)

            if t == T - 1 and bat.capacity_kwh > 0.0:
                if bat.terminal_soc_mode == "cyclic":
                    bounds[base + soc_offset + t] = (
                        bat.initial_soc_kwh,
                        bat.initial_soc_kwh,
                    )
                elif bat.terminal_soc_mode == "at_least_initial":
                    bounds[base + soc_offset + t] = (
                        bat.initial_soc_kwh,
                        bat.soc_max_kwh,
                    )
                else:
                    bounds[base + soc_offset + t] = (bat.soc_min_kwh, bat.soc_max_kwh)
            else:
                bounds[base + soc_offset + t] = (bat.soc_min_kwh, bat.soc_max_kwh)

            curt_ub = scen.pv_kw[t] if spec.allow_pv_curtailment else 0.0
            shed_ub = scen.demand_kw[t] if spec.allow_load_shedding else 0.0
            bounds[base + curt_offset + t] = (0.0, curt_ub)
            bounds[base + shed_offset + t] = (0.0, shed_ub)

            bounds[base + q_offset + t] = (None, None)
            if eps == 0.0 or not use_support_bounds:
                bounds[base + upos_offset + t] = (0.0, 0.0)
                bounds[base + uneg_offset + t] = (0.0, 0.0)
            else:
                bounds[base + upos_offset + t] = (0.0, None)
                bounds[base + uneg_offset + t] = (0.0, None)

        bounds[base + cost_offset] = (None, None)
        if has_demand_charge:
            bounds[base + peak_offset] = (0.0, spec.grid_import_limit_kw)

    if use_cvar:
        bounds[cvar_base] = (None, None)
        for s_idx in range(S):
            bounds[cvar_base + 1 + s_idx] = (0.0, None)

    # Equality constraints A_eq x = b_eq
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

    for s_idx, scen in enumerate(scens):
        base = scen_offset + s_idx * vars_per_scenario

        # 1. Physical nodal power balance:
        # net_grid - p_ch + p_dis - p_curt + p_shed = demand - pv
        for t in range(T):
            eq_rows.extend((eq_row, eq_row, eq_row, eq_row, eq_row))
            eq_cols.extend(
                (
                    base + t,
                    base + ch_offset + t,
                    base + dis_offset + t,
                    base + curt_offset + t,
                    base + shed_offset + t,
                )
            )
            eq_data.extend((1.0, -1.0, 1.0, -1.0, 1.0))
            b_eq_list.append(scen.demand_kw[t] - scen.pv_kw[t])
            eq_row += 1

        # 2. Battery SoC recurrence
        for t in range(T):
            eq_rows.append(eq_row)
            eq_cols.append(base + soc_offset + t)
            eq_data.append(1.0)
            if t > 0:
                eq_rows.append(eq_row)
                eq_cols.append(base + soc_offset + (t - 1))
                eq_data.append(-rho)
                rhs_soc = 0.0
            else:
                rhs_soc = rho * bat.initial_soc_kwh

            if bat.capacity_kwh > 0.0:
                eq_rows.extend((eq_row, eq_row))
                eq_cols.extend((base + ch_offset + t, base + dis_offset + t))
                eq_data.extend((-eta_ch_dt, inv_eta_dis_dt))
            b_eq_list.append(rhs_soc)
            eq_row += 1

        # 3. Worst-case scenario total cost s[i] definition:
        # s[i] - DA_cost - BESS/curt/shed/demand_charge - sum_t q[i, t] = 0
        eq_rows.append(eq_row)
        eq_cols.append(base + cost_offset)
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
            eq_rows.append(eq_row)
            eq_cols.append(base + q_offset + t)
            eq_data.append(-1.0)
            if deg_dt != 0.0 and bat.capacity_kwh > 0.0:
                eq_rows.extend((eq_row, eq_row))
                eq_cols.extend((base + ch_offset + t, base + dis_offset + t))
                eq_data.extend((-deg_dt, -deg_dt))
            if curt_dt != 0.0 and spec.allow_pv_curtailment:
                eq_rows.append(eq_row)
                eq_cols.append(base + curt_offset + t)
                eq_data.append(-curt_dt)
            if voll_dt != 0.0 and spec.allow_load_shedding:
                eq_rows.append(eq_row)
                eq_cols.append(base + shed_offset + t)
                eq_data.append(-voll_dt)
        if has_demand_charge:
            eq_rows.append(eq_row)
            eq_cols.append(base + peak_offset)
            eq_data.append(-spec.demand_charge_eur_per_kw)
        b_eq_list.append(0.0)
        eq_row += 1

    b_eq = np.array(b_eq_list, dtype=np.float64)

    # Inequality constraints A_ub x <= b_ub
    ub_rows: list[int] = []
    ub_cols: list[int] = []
    ub_data: list[float] = []
    b_ub_list: list[float] = []
    ub_row = 0

    for s_idx, scen in enumerate(scens):
        base = scen_offset + s_idx * vars_per_scenario
        for t in range(T):
            c_plus = scen.imb_deficit_price[t]
            c_minus = scen.imb_surplus_price[t]
            c_plus_dt = c_plus * dt
            c_minus_dt = c_minus * dt

            # q[i, t] >= c_plus * (net_grid - da_buy + da_sell) * dt + u_pos[i, t]
            # => c_plus*dt*net_grid - c_plus*dt*da_buy + c_plus*dt*da_sell + u_pos - q <= 0
            if c_plus_dt != 0.0:
                ub_rows.extend((ub_row, ub_row, ub_row))
                ub_cols.extend((base + t, t, T + t))
                ub_data.extend((c_plus_dt, -c_plus_dt, c_plus_dt))
            ub_rows.extend((ub_row, ub_row))
            ub_cols.extend((base + upos_offset + t, base + q_offset + t))
            ub_data.extend((1.0, -1.0))
            b_ub_list.append(0.0)
            ub_row += 1

            # q[i, t] >= c_minus * (net_grid - da_buy + da_sell) * dt + u_neg[i, t]
            if c_minus_dt != 0.0:
                ub_rows.extend((ub_row, ub_row, ub_row))
                ub_cols.extend((base + t, t, T + t))
                ub_data.extend((c_minus_dt, -c_minus_dt, c_minus_dt))
            ub_rows.extend((ub_row, ub_row))
            ub_cols.extend((base + uneg_offset + t, base + q_offset + t))
            ub_data.extend((1.0, -1.0))
            b_ub_list.append(0.0)
            ub_row += 1

            if eps > 0.0 and use_support_bounds:
                xi_hat = scen.demand_kw[t] - scen.pv_kw[t]
                d_hi = max(0.0, spec.net_load_max_kw[t] - xi_hat)
                d_lo = max(0.0, xi_hat - spec.net_load_min_kw[t])
                d_hi_dt = d_hi * dt
                d_lo_dt = d_lo * dt

                # u_pos >= (c_plus - lambda) * d_hi * dt
                # => -u_pos - (d_hi * dt) * lambda <= -c_plus * d_hi * dt
                if d_hi_dt > 0.0:
                    ub_rows.extend((ub_row, ub_row))
                    ub_cols.extend((base + upos_offset + t, lam_col))
                    ub_data.extend((-1.0, -d_hi_dt))
                    b_ub_list.append(-c_plus * d_hi_dt)
                    ub_row += 1

                    # u_neg >= (c_minus - lambda) * d_hi * dt
                    ub_rows.extend((ub_row, ub_row))
                    ub_cols.extend((base + uneg_offset + t, lam_col))
                    ub_data.extend((-1.0, -d_hi_dt))
                    b_ub_list.append(-c_minus * d_hi_dt)
                    ub_row += 1

                # u_pos >= (-c_plus - lambda) * d_lo * dt
                # => -u_pos - (d_lo * dt) * lambda <= c_plus * d_lo * dt
                if d_lo_dt > 0.0:
                    ub_rows.extend((ub_row, ub_row))
                    ub_cols.extend((base + upos_offset + t, lam_col))
                    ub_data.extend((-1.0, -d_lo_dt))
                    b_ub_list.append(c_plus * d_lo_dt)
                    ub_row += 1

                    # u_neg >= (-c_minus - lambda) * d_lo * dt
                    ub_rows.extend((ub_row, ub_row))
                    ub_cols.extend((base + uneg_offset + t, lam_col))
                    ub_data.extend((-1.0, -d_lo_dt))
                    b_ub_list.append(c_minus * d_lo_dt)
                    ub_row += 1

        if has_demand_charge:
            for t in range(T):
                ub_rows.extend((ub_row, ub_row))
                ub_cols.extend((base + t, base + peak_offset))
                ub_data.extend((1.0, -1.0))
                b_ub_list.append(0.0)
                ub_row += 1

    if use_cvar:
        for s_idx in range(S):
            base = scen_offset + s_idx * vars_per_scenario
            ub_rows.extend((ub_row, ub_row, ub_row))
            ub_cols.extend((base + cost_offset, cvar_base, cvar_base + 1 + s_idx))
            ub_data.extend((1.0, -1.0, -1.0))
            b_ub_list.append(0.0)
            ub_row += 1

    # Objective vector c
    c = np.zeros(total_vars, dtype=np.float64)
    if eps > 0.0 and use_support_bounds:
        c[lam_col] = eps

    w_exp = 1.0 - risk_aversion
    for s_idx, scen in enumerate(scens):
        base = scen_offset + s_idx * vars_per_scenario
        if w_exp != 0.0:
            c[base + cost_offset] = w_exp * scen.probability
    if use_cvar:
        c[cvar_base] = risk_aversion
        cvar_scale = risk_aversion / (1.0 - spec.cvar_alpha)
        for s_idx, scen in enumerate(scens):
            c[cvar_base + 1 + s_idx] = cvar_scale * scen.probability

    sol, obj_fun = _solve_lp_or_milp(
        spec=spec,
        scenarios=scens,
        c=c,
        bounds=bounds,
        eq_rows=eq_rows,
        eq_cols=eq_cols,
        eq_data=eq_data,
        b_eq=b_eq,
        eq_row_count=eq_row,
        ub_rows=ub_rows,
        ub_cols=ub_cols,
        ub_data=ub_data,
        b_ub_list=b_ub_list,
        ub_row_count=ub_row,
        scen_offset=scen_offset,
        vars_per_scenario=vars_per_scenario,
        ch_offset=ch_offset,
        dis_offset=dis_offset,
    )

    # Lexicographic tie-break for pure CVaR (risk_aversion == 1.0) at eps == 0
    if risk_aversion == 1.0 and eps == 0.0 and S > 1:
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
        for s_idx, scen in enumerate(scens):
            tie_ub_rows.append(tie_row)
            tie_ub_cols.append(cvar_base + 1 + s_idx)
            tie_ub_data.append(scen.probability * inv_tail)
        tie_b_ub.append(cvar_star + 1e-9 * max(1.0, abs(cvar_star)))

        c_tie = np.zeros(total_vars, dtype=np.float64)
        for s_idx, scen in enumerate(scens):
            base = scen_offset + s_idx * vars_per_scenario
            c_tie[base + cost_offset] = scen.probability
        cand_sol, _ = _solve_lp_or_milp(
            spec=spec,
            scenarios=scens,
            c=c_tie,
            bounds=bounds,
            eq_rows=eq_rows,
            eq_cols=eq_cols,
            eq_data=eq_data,
            b_eq=b_eq,
            eq_row_count=eq_row,
            ub_rows=tie_ub_rows,
            ub_cols=tie_ub_cols,
            ub_data=tie_ub_data,
            b_ub_list=tie_b_ub,
            ub_row_count=tie_row + 1,
            scen_offset=scen_offset,
            vars_per_scenario=vars_per_scenario,
            ch_offset=ch_offset,
            dis_offset=dis_offset,
        )
        cand_cvar = float(cand_sol[cvar_base]) + inv_tail * math.fsum(
            scen.probability * float(cand_sol[cvar_base + 1 + s_idx])
            for s_idx, scen in enumerate(scens)
        )
        if cand_cvar <= cvar_star + 1e-7 * max(1.0, abs(cvar_star)):
            sol = cand_sol

    return _extract_wdro_solution(
        spec=spec,
        scens=scens,
        sol=sol,
        obj_fun=obj_fun,
        eps=eps,
        risk_aversion=risk_aversion,
        lam_col=lam_col,
        scen_offset=scen_offset,
        vars_per_scenario=vars_per_scenario,
        ch_offset=ch_offset,
        dis_offset=dis_offset,
        soc_offset=soc_offset,
        curt_offset=curt_offset,
        shed_offset=shed_offset,
        cost_offset=cost_offset,
    )


def _extract_wdro_solution(
    *,
    spec: _DroProblemSpec,
    scens: Sequence[_ScenarioSpec],
    sol: NDArray[np.float64],
    obj_fun: float,
    eps: float,
    risk_aversion: float,
    lam_col: int,
    scen_offset: int,
    vars_per_scenario: int,
    ch_offset: int,
    dis_offset: int,
    soc_offset: int,
    curt_offset: int,
    shed_offset: int,
    cost_offset: int,
) -> dict[str, Any]:
    T = spec.horizon_steps
    dt = spec.dt_hours
    bat = spec.battery
    has_demand_charge = spec.demand_charge_eur_per_kw > 0.0

    da_buy_kw = [max(0.0, _clamp_zero(float(sol[t]))) for t in range(T)]
    da_sell_kw = [max(0.0, _clamp_zero(float(sol[T + t]))) for t in range(T)]

    # Net simultaneous DA buy/sell when DA import and export prices coincide
    for t in range(T):
        if da_buy_kw[t] > 0.0 and da_sell_kw[t] > 0.0:
            same_da_price = all(
                abs(scen.da_import_price[t] - scen.da_export_price[t]) <= 1e-12
                for scen in scens
            )
            if same_da_price:
                common = min(da_buy_kw[t], da_sell_kw[t])
                da_buy_kw[t] = _clamp_zero(da_buy_kw[t] - common)
                da_sell_kw[t] = _clamp_zero(da_sell_kw[t] - common)

    da_net_kw = [_clamp_zero(da_buy_kw[t] - da_sell_kw[t]) for t in range(T)]
    dual_lambda = max(0.0, _clamp_zero(float(sol[lam_col])))

    scenario_outputs: list[dict[str, Any]] = []
    nominal_costs: list[float] = []
    worst_case_scen_costs: list[float] = []
    probs: list[float] = []
    soc_matrix: list[list[float]] = []
    all_physics_ok = True

    for s_idx, scen in enumerate(scens):
        base = scen_offset + s_idx * vars_per_scenario
        net_grid_kw = [_clamp_zero(float(sol[base + t])) for t in range(T)]
        p_ch_kw = [
            max(0.0, _clamp_zero(float(sol[base + ch_offset + t]))) for t in range(T)
        ]
        p_dis_kw = [
            max(0.0, _clamp_zero(float(sol[base + dis_offset + t]))) for t in range(T)
        ]
        if (
            bat.capacity_kwh > 0.0
            and abs(bat.charge_efficiency * bat.discharge_efficiency - 1.0) <= 1e-12
        ):
            for t in range(T):
                if p_ch_kw[t] > 0.0 and p_dis_kw[t] > 0.0:
                    common_b = min(p_ch_kw[t], p_dis_kw[t])
                    p_ch_kw[t] = _clamp_zero(p_ch_kw[t] - common_b)
                    p_dis_kw[t] = _clamp_zero(p_dis_kw[t] - common_b)
        soc_kwh = [
            max(0.0, _clamp_zero(float(sol[base + soc_offset + t]))) for t in range(T)
        ]
        p_curt_kw = [
            max(0.0, _clamp_zero(float(sol[base + curt_offset + t]))) for t in range(T)
        ]
        p_shed_kw = [
            max(0.0, _clamp_zero(float(sol[base + shed_offset + t]))) for t in range(T)
        ]
        soc_matrix.append(soc_kwh)

        imb_up_kw = [
            max(0.0, _clamp_zero(net_grid_kw[t] - da_net_kw[t])) for t in range(T)
        ]
        imb_dn_kw = [
            max(0.0, _clamp_zero(da_net_kw[t] - net_grid_kw[t])) for t in range(T)
        ]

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
        nominal_total_eur = math.fsum(
            (
                da_cost_eur,
                imbalance_cost_eur,
                degradation_cost_eur,
                curtailment_cost_eur,
                load_shedding_cost_eur,
                demand_charge_eur,
            )
        )
        worst_case_s_eur = float(sol[base + cost_offset])

        # Verify physical bounds & conservation residuals
        max_bal_res = 0.0
        max_soc_res = 0.0
        prev_soc = bat.initial_soc_kwh
        for t in range(T):
            phys_net = (
                scen.demand_kw[t]
                - p_shed_kw[t]
                - (scen.pv_kw[t] - p_curt_kw[t])
                + p_ch_kw[t]
                - p_dis_kw[t]
            )
            bal_err = abs(net_grid_kw[t] - phys_net)
            if bal_err > max_bal_res:
                max_bal_res = bal_err
            if (
                net_grid_kw[t] > spec.grid_import_limit_kw + _PHYSICS_TOL
                or net_grid_kw[t] < -spec.grid_export_limit_kw - _PHYSICS_TOL
            ):
                all_physics_ok = False
            if bat.capacity_kwh > 0.0:
                exp_soc = (
                    bat.retention_factor * prev_soc
                    + bat.charge_efficiency * p_ch_kw[t] * dt
                    - (p_dis_kw[t] / bat.discharge_efficiency) * dt
                )
                if (
                    soc_kwh[t] < bat.soc_min_kwh - _PHYSICS_TOL
                    or soc_kwh[t] > bat.soc_max_kwh + _PHYSICS_TOL
                    or p_ch_kw[t] > bat.max_charge_kw + _PHYSICS_TOL
                    or p_dis_kw[t] > bat.max_discharge_kw + _PHYSICS_TOL
                ):
                    all_physics_ok = False
            else:
                exp_soc = 0.0
            soc_err = abs(soc_kwh[t] - exp_soc)
            if soc_err > max_soc_res:
                max_soc_res = soc_err
            prev_soc = soc_kwh[t]

        if max_bal_res > _PHYSICS_TOL or max_soc_res > _PHYSICS_TOL:
            all_physics_ok = False

        nominal_costs.append(nominal_total_eur)
        worst_case_scen_costs.append(worst_case_s_eur)
        probs.append(scen.probability)

        scenario_outputs.append(
            {
                "scenario_id": scen.scenario_id,
                "probability": scen.probability,
                "nominal_cost_eur": nominal_total_eur,
                "worst_case_scenario_cost_eur": worst_case_s_eur,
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
                "pv_curtailment_kw": p_curt_kw,
                "load_shedding_kw": p_shed_kw,
                "max_energy_balance_residual_kw": max_bal_res,
                "max_soc_residual_kwh": max_soc_res,
            }
        )

    nominal_stats_alpha = compute_discrete_cvar(nominal_costs, probs, spec.cvar_alpha)
    nominal_stats_95 = compute_discrete_cvar(nominal_costs, probs, _OOS_CVAR_ALPHA)
    wc_stats_alpha = compute_discrete_cvar(
        worst_case_scen_costs, probs, spec.cvar_alpha
    )

    nominal_objective_eur = (1.0 - risk_aversion) * nominal_stats_alpha[
        "expected_cost_eur"
    ] + risk_aversion * nominal_stats_alpha["cvar_eur"]
    recomputed_wc_obj = (
        dual_lambda * eps
        + (1.0 - risk_aversion) * wc_stats_alpha["expected_cost_eur"]
        + risk_aversion * wc_stats_alpha["cvar_eur"]
    )
    # Use the solver objective when finite; recomputed value verifies exact dual assembly.
    worst_case_objective_eur = obj_fun if math.isfinite(obj_fun) else recomputed_wc_obj

    mean_soc_kwh = [
        math.fsum(
            scens[s_idx].probability * soc_matrix[s_idx][t]
            for s_idx in range(len(scens))
        )
        for t in range(T)
    ]
    min_soc_kwh = [
        min(soc_matrix[s_idx][t] for s_idx in range(len(scens))) for t in range(T)
    ]
    max_soc_kwh = [
        max(soc_matrix[s_idx][t] for s_idx in range(len(scens))) for t in range(T)
    ]

    return {
        "status": "optimal",
        "wasserstein_radius_kwh": eps,
        "dual_lambda_eur_per_kwh": dual_lambda,
        "worst_case_objective_eur": worst_case_objective_eur,
        "nominal_objective_eur": nominal_objective_eur,
        "nominal_expected_cost_eur": nominal_stats_alpha["expected_cost_eur"],
        "nominal_var_eur": nominal_stats_alpha["var_eur"],
        "nominal_cvar_eur": nominal_stats_alpha["cvar_eur"],
        "nominal_cvar95_eur": nominal_stats_95["cvar_eur"],
        "nominal_worst_case_cost_eur": nominal_stats_alpha["worst_case_cost_eur"],
        "first_stage": {
            "da_buy_kw": da_buy_kw,
            "da_sell_kw": da_sell_kw,
            "da_net_kw": da_net_kw,
            "da_buy_kwh": math.fsum(v * dt for v in da_buy_kw),
            "da_sell_kwh": math.fsum(v * dt for v in da_sell_kw),
        },
        "mean_soc_kwh": mean_soc_kwh,
        "min_soc_kwh": min_soc_kwh,
        "max_soc_kwh": max_soc_kwh,
        "all_physics_bounds_respected": all_physics_ok,
        "scenarios": scenario_outputs,
    }


def _expected_p50_scenario(spec: _DroProblemSpec) -> _ScenarioSpec:
    T = spec.horizon_steps
    scens = spec.scenarios
    return _ScenarioSpec(
        scenario_id="deterministic_p50",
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


def _generate_oos_scenarios(spec: _DroProblemSpec) -> tuple[_ScenarioSpec, ...]:
    """Deterministically generate distributionally shifted out-of-sample test scenarios."""
    T = spec.horizon_steps
    scens = spec.scenarios
    shift = spec.shift_spec
    n_test = shift.n_test_scenarios
    rng = np.random.default_rng(shift.seed)

    emp_probs = np.array([s.probability for s in scens], dtype=np.float64)
    emp_probs = emp_probs / float(np.sum(emp_probs))

    mean_d = [
        math.fsum(s.probability * s.demand_kw[t] for s in scens) for t in range(T)
    ]
    mean_g = [math.fsum(s.probability * s.pv_kw[t] for s in scens) for t in range(T)]
    std_d = [
        math.sqrt(
            max(
                0.0,
                math.fsum(
                    s.probability * ((s.demand_kw[t] - mean_d[t]) ** 2) for s in scens
                ),
            )
        )
        for t in range(T)
    ]
    std_g = [
        math.sqrt(
            max(
                0.0,
                math.fsum(
                    s.probability * ((s.pv_kw[t] - mean_g[t]) ** 2) for s in scens
                ),
            )
        )
        for t in range(T)
    ]

    # Stratified tail-spike assignment avoids Monte Carlo degeneracy on small N_test
    n_tail = int(round(shift.tail_probability * n_test))
    if shift.tail_probability > 0.0 and shift.tail_spike_kw > 0.0 and n_test >= 2:
        n_tail = max(1, min(n_test, n_tail))
    tail_flags = [False] * n_test
    if n_tail > 0 and shift.tail_spike_kw > 0.0:
        tail_indices = rng.choice(n_test, size=n_tail, replace=False)
        for idx in tail_indices:
            tail_flags[int(idx)] = True

    # Identify daytime / PV-active steps for realistic cloud-drop / peak tail stress
    pv_active_steps = [t for t in range(T) if mean_g[t] > _ZERO_SNAP_TOL]
    test_scenarios: list[_ScenarioSpec] = []
    prob_each = 1.0 / n_test

    for k in range(n_test):
        base_idx = int(rng.choice(len(scens), p=emp_probs))
        parent = scens[base_idx]
        d_noise = rng.normal(0.0, 1.0, size=T)
        g_noise = rng.normal(0.0, 1.0, size=T)
        is_tail = tail_flags[k]

        demand_vals: list[float] = []
        pv_vals: list[float] = []
        for t in range(T):
            dev_d = parent.demand_kw[t] - mean_d[t]
            dev_g = parent.pv_kw[t] - mean_g[t]
            d_val = max(
                0.0,
                mean_d[t]
                + shift.variance_scale * (dev_d + 0.25 * std_d[t] * float(d_noise[t]))
                + shift.mean_shift_kw,
            )
            g_val = (
                max(
                    0.0,
                    mean_g[t]
                    + shift.variance_scale
                    * (dev_g + 0.25 * std_g[t] * float(g_noise[t])),
                )
                if mean_g[t] > _ZERO_SNAP_TOL or parent.pv_kw[t] > _ZERO_SNAP_TOL
                else 0.0
            )
            if is_tail:
                # Apply upward net-load shock: first erode available PV (cloud drop),
                # then add any remaining shock to demand (cold-snap / load surge).
                if pv_active_steps:
                    if t in pv_active_steps:
                        pv_drop = min(g_val, shift.tail_spike_kw)
                        g_val -= pv_drop
                        d_val += shift.tail_spike_kw - pv_drop
                    else:
                        d_val += 0.35 * shift.tail_spike_kw
                else:
                    d_val += shift.tail_spike_kw
            demand_vals.append(d_val)
            pv_vals.append(g_val)

        test_scenarios.append(
            _ScenarioSpec(
                scenario_id=f"oos_{k:02d}" + ("_tail" if is_tail else ""),
                probability=prob_each,
                demand_kw=tuple(demand_vals),
                pv_kw=tuple(pv_vals),
                da_import_price=parent.da_import_price,
                da_export_price=parent.da_export_price,
                imb_deficit_price=parent.imb_deficit_price,
                imb_surplus_price=parent.imb_surplus_price,
            )
        )

    return tuple(test_scenarios)


def _evaluate_schedule_on_scenarios(
    spec: _DroProblemSpec,
    eval_scenarios: Sequence[_ScenarioSpec],
    da_buy_kw: Sequence[float],
    da_sell_kw: Sequence[float],
) -> dict[str, Any]:
    """Evaluate a fixed first-stage DA schedule under optimal physical recourse."""
    dt = spec.dt_hours
    costs: list[float] = []
    probs: list[float] = []
    imb_up_terms: list[float] = []
    imb_dn_terms: list[float] = []
    shed_terms: list[float] = []
    all_physics_ok = True

    for scen in eval_scenarios:
        unit_scen = _ScenarioSpec(
            scenario_id=scen.scenario_id,
            probability=1.0,
            demand_kw=scen.demand_kw,
            pv_kw=scen.pv_kw,
            da_import_price=scen.da_import_price,
            da_export_price=scen.da_export_price,
            imb_deficit_price=scen.imb_deficit_price,
            imb_surplus_price=scen.imb_surplus_price,
        )
        res = _solve_wdro_core_lp(
            spec,
            scenarios=(unit_scen,),
            wasserstein_radius_kwh=0.0,
            risk_aversion=0.0,
            fixed_da_buy=da_buy_kw,
            fixed_da_sell=da_sell_kw,
            use_support_bounds=False,
        )
        s_out = res["scenarios"][0]
        if not bool(res["all_physics_bounds_respected"]):
            all_physics_ok = False
        costs.append(float(s_out["nominal_cost_eur"]))
        probs.append(scen.probability)
        imb_up_kwh = math.fsum(v * dt for v in s_out["imb_up_kw"])
        imb_dn_kwh = math.fsum(v * dt for v in s_out["imb_dn_kw"])
        shed_kwh = math.fsum(v * dt for v in s_out["load_shedding_kw"])
        imb_up_terms.append(scen.probability * imb_up_kwh)
        imb_dn_terms.append(scen.probability * imb_dn_kwh)
        shed_terms.append(scen.probability * shed_kwh)

    stats_95 = compute_discrete_cvar(costs, probs, _OOS_CVAR_ALPHA)
    stats_alpha = compute_discrete_cvar(costs, probs, spec.cvar_alpha)
    exp_imb_up = math.fsum(imb_up_terms)
    exp_imb_dn = math.fsum(imb_dn_terms)
    return {
        "expected_cost_eur": stats_95["expected_cost_eur"],
        "var95_eur": stats_95["var_eur"],
        "cvar95_eur": stats_95["cvar_eur"],
        "cvar_alpha_eur": stats_alpha["cvar_eur"],
        "worst_case_cost_eur": stats_95["worst_case_cost_eur"],
        "cost_std_eur": stats_95["cost_std_eur"],
        "expected_imbalance_up_kwh": exp_imb_up,
        "expected_imbalance_dn_kwh": exp_imb_dn,
        "total_imbalance_volume_kwh": exp_imb_up + exp_imb_dn,
        "expected_load_shedding_kwh": math.fsum(shed_terms),
        "all_physics_bounds_respected": all_physics_ok,
    }


def _pct_reduction(baseline_val: float, candidate_val: float) -> float:
    denom = abs(baseline_val)
    if denom <= 1e-9:
        return 0.0
    return ((baseline_val - candidate_val) / denom) * 100.0


def _build_comparator_summary(
    *,
    name: str,
    first_stage: dict[str, Any],
    in_sample_eval: dict[str, Any],
    oos_eval: dict[str, Any],
    mean_soc_kwh: list[float],
    min_soc_kwh: list[float],
    max_soc_kwh: list[float],
    all_physics_ok: bool,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "strategy": name,
        "first_stage": first_stage,
        "in_sample_expected_cost_eur": float(in_sample_eval["expected_cost_eur"]),
        "in_sample_cvar95_eur": float(in_sample_eval["cvar95_eur"]),
        "in_sample_cvar_alpha_eur": float(in_sample_eval["cvar_alpha_eur"]),
        "in_sample_worst_case_cost_eur": float(in_sample_eval["worst_case_cost_eur"]),
        "oos_expected_cost_eur": float(oos_eval["expected_cost_eur"]),
        "oos_var95_eur": float(oos_eval["var95_eur"]),
        "oos_cvar95_eur": float(oos_eval["cvar95_eur"]),
        "oos_worst_case_cost_eur": float(oos_eval["worst_case_cost_eur"]),
        "oos_expected_imbalance_up_kwh": float(oos_eval["expected_imbalance_up_kwh"]),
        "oos_expected_imbalance_dn_kwh": float(oos_eval["expected_imbalance_dn_kwh"]),
        "oos_total_imbalance_volume_kwh": float(oos_eval["total_imbalance_volume_kwh"]),
        "oos_expected_load_shedding_kwh": float(oos_eval["expected_load_shedding_kwh"]),
        "mean_soc_kwh": mean_soc_kwh,
        "min_soc_kwh": min_soc_kwh,
        "max_soc_kwh": max_soc_kwh,
        "all_physics_bounds_respected": bool(
            all_physics_ok and oos_eval["all_physics_bounds_respected"]
        ),
    }
    if extra:
        out.update(extra)
    return out


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def evaluate_out_of_sample_shift(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a committed DA schedule against distributionally shifted test scenarios.

    Args:
        payload: Base W-DRO problem payload plus ``da_buy_kw`` and ``da_sell_kw``.

    Returns:
        Dict with generated out-of-sample shift config and recourse evaluation metrics.
    """
    spec = _parse_dro_problem(payload)
    da_buy = _validate_series(
        payload.get("da_buy_kw"),
        "da_buy_kw",
        expected_len=spec.horizon_steps,
        non_negative=True,
    )
    da_sell = _validate_series(
        payload.get("da_sell_kw"),
        "da_sell_kw",
        expected_len=spec.horizon_steps,
        non_negative=True,
    )
    oos_scenarios = _generate_oos_scenarios(spec)
    metrics = _evaluate_schedule_on_scenarios(spec, oos_scenarios, da_buy, da_sell)
    return {
        "out_of_sample_config": {
            "mean_shift_kw": spec.shift_spec.mean_shift_kw,
            "variance_scale": spec.shift_spec.variance_scale,
            "tail_spike_kw": spec.shift_spec.tail_spike_kw,
            "tail_probability": spec.shift_spec.tail_probability,
            "n_test_scenarios": spec.shift_spec.n_test_scenarios,
            "seed": spec.shift_spec.seed,
        },
        "metrics": metrics,
    }


def solve_wasserstein_dro_dispatch(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve Type-1 W-DRO dispatch with P50 & SAA baselines and OOS shift stress test.

    Computes three comparators on identical scenario, tariff, battery, and grid inputs:
      1. ``deterministic_p50_baseline``: expected-value (P50) deterministic DA schedule.
      2. ``empirical_saa_baseline``: ``epsilon = 0`` empirical SAA/CVaR schedule.
      3. ``wdro_solution``: Type-1 Wasserstein DRO schedule at ``wasserstein_radius_kwh``.

    All three committed DA schedules are evaluated on the exact same out-of-sample
    distributionally shifted test suite under optimal second-stage physical recourse.
    """
    spec = _parse_dro_problem(payload)
    dt = spec.dt_hours

    # 1. Deterministic P50 baseline
    p50_scen = _expected_p50_scenario(spec)
    p50_det = _solve_wdro_core_lp(
        spec,
        scenarios=(p50_scen,),
        wasserstein_radius_kwh=0.0,
        risk_aversion=0.0,
        use_support_bounds=False,
    )
    p50_da_buy: list[float] = list(p50_det["first_stage"]["da_buy_kw"])
    p50_da_sell: list[float] = list(p50_det["first_stage"]["da_sell_kw"])
    p50_in_sample_full = _solve_wdro_core_lp(
        spec,
        scenarios=spec.scenarios,
        wasserstein_radius_kwh=0.0,
        risk_aversion=0.0,
        fixed_da_buy=p50_da_buy,
        fixed_da_sell=p50_da_sell,
        use_support_bounds=False,
    )
    p50_in_sample_eval = {
        "expected_cost_eur": p50_in_sample_full["nominal_expected_cost_eur"],
        "cvar95_eur": p50_in_sample_full["nominal_cvar95_eur"],
        "cvar_alpha_eur": p50_in_sample_full["nominal_cvar_eur"],
        "worst_case_cost_eur": p50_in_sample_full["nominal_worst_case_cost_eur"],
    }

    # 2. Empirical SAA/CVaR baseline (epsilon = 0)
    saa_sol = _solve_wdro_core_lp(
        spec,
        scenarios=spec.scenarios,
        wasserstein_radius_kwh=0.0,
        risk_aversion=spec.risk_aversion,
        use_support_bounds=True,
    )
    saa_da_buy: list[float] = list(saa_sol["first_stage"]["da_buy_kw"])
    saa_da_sell: list[float] = list(saa_sol["first_stage"]["da_sell_kw"])
    saa_da_net: list[float] = list(saa_sol["first_stage"]["da_net_kw"])
    saa_in_sample_eval = {
        "expected_cost_eur": saa_sol["nominal_expected_cost_eur"],
        "cvar95_eur": saa_sol["nominal_cvar95_eur"],
        "cvar_alpha_eur": saa_sol["nominal_cvar_eur"],
        "worst_case_cost_eur": saa_sol["nominal_worst_case_cost_eur"],
    }

    # 3. Wasserstein DRO solution at requested radius
    if spec.wasserstein_radius_kwh == 0.0:
        wdro_raw = saa_sol
    else:
        wdro_raw = _solve_wdro_core_lp(
            spec,
            scenarios=spec.scenarios,
            wasserstein_radius_kwh=spec.wasserstein_radius_kwh,
            risk_aversion=spec.risk_aversion,
            use_support_bounds=True,
        )
    wdro_da_buy: list[float] = list(wdro_raw["first_stage"]["da_buy_kw"])
    wdro_da_sell: list[float] = list(wdro_raw["first_stage"]["da_sell_kw"])
    wdro_da_net: list[float] = list(wdro_raw["first_stage"]["da_net_kw"])
    wdro_in_sample_eval = {
        "expected_cost_eur": wdro_raw["nominal_expected_cost_eur"],
        "cvar95_eur": wdro_raw["nominal_cvar95_eur"],
        "cvar_alpha_eur": wdro_raw["nominal_cvar_eur"],
        "worst_case_cost_eur": wdro_raw["nominal_worst_case_cost_eur"],
    }

    # 4. Out-of-sample shifted stress evaluation (identical test suite for all 3)
    oos_scenarios = _generate_oos_scenarios(spec)
    p50_oos = _evaluate_schedule_on_scenarios(
        spec, oos_scenarios, p50_da_buy, p50_da_sell
    )
    saa_oos = _evaluate_schedule_on_scenarios(
        spec, oos_scenarios, saa_da_buy, saa_da_sell
    )
    if spec.wasserstein_radius_kwh == 0.0:
        wdro_oos = saa_oos
    else:
        wdro_oos = _evaluate_schedule_on_scenarios(
            spec, oos_scenarios, wdro_da_buy, wdro_da_sell
        )

    p50_summary = _build_comparator_summary(
        name="deterministic_p50",
        first_stage=p50_det["first_stage"],
        in_sample_eval=p50_in_sample_eval,
        oos_eval=p50_oos,
        mean_soc_kwh=p50_in_sample_full["mean_soc_kwh"],
        min_soc_kwh=p50_in_sample_full["min_soc_kwh"],
        max_soc_kwh=p50_in_sample_full["max_soc_kwh"],
        all_physics_ok=bool(
            p50_det["all_physics_bounds_respected"]
            and p50_in_sample_full["all_physics_bounds_respected"]
        ),
    )
    saa_summary = _build_comparator_summary(
        name="empirical_saa",
        first_stage=saa_sol["first_stage"],
        in_sample_eval=saa_in_sample_eval,
        oos_eval=saa_oos,
        mean_soc_kwh=saa_sol["mean_soc_kwh"],
        min_soc_kwh=saa_sol["min_soc_kwh"],
        max_soc_kwh=saa_sol["max_soc_kwh"],
        all_physics_ok=bool(saa_sol["all_physics_bounds_respected"]),
        extra={
            "in_sample_objective_eur": float(saa_sol["nominal_objective_eur"]),
            "dual_lambda_eur_per_kwh": float(saa_sol["dual_lambda_eur_per_kwh"]),
        },
    )
    wdro_summary = _build_comparator_summary(
        name="wasserstein_dro",
        first_stage=wdro_raw["first_stage"],
        in_sample_eval=wdro_in_sample_eval,
        oos_eval=wdro_oos,
        mean_soc_kwh=wdro_raw["mean_soc_kwh"],
        min_soc_kwh=wdro_raw["min_soc_kwh"],
        max_soc_kwh=wdro_raw["max_soc_kwh"],
        all_physics_ok=bool(wdro_raw["all_physics_bounds_respected"]),
        extra={
            "in_sample_worst_case_cost_eur": float(
                wdro_raw["worst_case_objective_eur"]
            ),
            "in_sample_nominal_cost_eur": float(wdro_raw["nominal_objective_eur"]),
            "dual_lambda_eur_per_kwh": float(wdro_raw["dual_lambda_eur_per_kwh"]),
            "scenarios": wdro_raw["scenarios"],
        },
    )

    # Price of robustness: nominal objective premium vs empirical SAA (>= 0)
    raw_por = float(wdro_raw["nominal_objective_eur"]) - float(
        saa_sol["nominal_objective_eur"]
    )
    price_of_robustness_eur = (
        0.0 if raw_por < 0.0 and abs(raw_por) <= 1e-5 else max(0.0, raw_por)
    )

    da_hedge_shift_kwh = math.fsum(
        (wdro_da_net[t] - saa_da_net[t]) * dt for t in range(spec.horizon_steps)
    )
    all_physics = bool(
        p50_summary["all_physics_bounds_respected"]
        and saa_summary["all_physics_bounds_respected"]
        and wdro_summary["all_physics_bounds_respected"]
    )

    p50_oos_exp = float(p50_oos["expected_cost_eur"])
    saa_oos_exp = float(saa_oos["expected_cost_eur"])
    wdro_oos_exp = float(wdro_oos["expected_cost_eur"])
    p50_oos_cvar95 = float(p50_oos["cvar95_eur"])
    saa_oos_cvar95 = float(saa_oos["cvar95_eur"])
    wdro_oos_cvar95 = float(wdro_oos["cvar95_eur"])

    return {
        "status": "optimal",
        "horizon_steps": spec.horizon_steps,
        "dt_hours": dt,
        "scenario_count": len(spec.scenarios),
        "wasserstein_radius_kwh": spec.wasserstein_radius_kwh,
        "support_margin_kw": spec.support_margin_kw,
        "risk_aversion": spec.risk_aversion,
        "cvar_alpha": spec.cvar_alpha,
        "dual_lambda_eur_per_kwh": float(wdro_raw["dual_lambda_eur_per_kwh"]),
        "support_bounds": {
            "net_load_min_kw": list(spec.net_load_min_kw),
            "net_load_max_kw": list(spec.net_load_max_kw),
        },
        "out_of_sample_config": {
            "mean_shift_kw": spec.shift_spec.mean_shift_kw,
            "variance_scale": spec.shift_spec.variance_scale,
            "tail_spike_kw": spec.shift_spec.tail_spike_kw,
            "tail_probability": spec.shift_spec.tail_probability,
            "n_test_scenarios": spec.shift_spec.n_test_scenarios,
            "seed": spec.shift_spec.seed,
        },
        "deterministic_p50_baseline": p50_summary,
        "empirical_saa_baseline": saa_summary,
        "wdro_solution": wdro_summary,
        "baseline_delta": {
            "in_sample_worst_case_cost_eur": float(
                wdro_raw["worst_case_objective_eur"]
            ),
            "in_sample_nominal_cost_eur": float(wdro_raw["nominal_objective_eur"]),
            "price_of_robustness_eur": price_of_robustness_eur,
            "dual_lambda_eur_per_kwh": float(wdro_raw["dual_lambda_eur_per_kwh"]),
            "oos_expected_cost_vs_p50_delta_eur": wdro_oos_exp - p50_oos_exp,
            "oos_expected_cost_vs_saa_delta_eur": wdro_oos_exp - saa_oos_exp,
            "oos_cvar95_vs_p50_delta_eur": wdro_oos_cvar95 - p50_oos_cvar95,
            "oos_cvar95_vs_saa_delta_eur": wdro_oos_cvar95 - saa_oos_cvar95,
            "tail_cost_reduction_vs_p50_pct": _pct_reduction(
                p50_oos_cvar95, wdro_oos_cvar95
            ),
            "tail_cost_reduction_vs_saa_pct": _pct_reduction(
                saa_oos_cvar95, wdro_oos_cvar95
            ),
            "imbalance_volume_delta_vs_p50_kwh": float(
                wdro_oos["total_imbalance_volume_kwh"]
            )
            - float(p50_oos["total_imbalance_volume_kwh"]),
            "da_hedge_shift_kwh": _clamp_zero(da_hedge_shift_kwh),
            "all_physics_bounds_respected": all_physics,
        },
    }


def compute_wasserstein_radius_frontier(payload: dict[str, Any]) -> dict[str, Any]:
    """Sweep Type-1 Wasserstein radii to map robustness vs out-of-sample tail risk.

    Args:
        payload: Same input schema as :func:`solve_wasserstein_dro_dispatch`, plus
            optional ``radii_kwh`` (sequence of non-negative floats; defaults to
            ``(0.0, 2.5, 5.0, 10.0, 20.0, 40.0)``).

    Returns:
        Dict with ordered frontier ``points``, ``recommended_radius_kwh`` (minimizing
        out-of-sample CVaR95), ``deterministic_p50_baseline``, and exact
        ``monotonicity_verified`` flag.
    """
    spec = _parse_dro_problem(payload)
    dt = spec.dt_hours

    raw_radii = payload.get("radii_kwh")
    if raw_radii is None:
        radii_vals: list[float] = list(_DEFAULT_FRONTIER_RADII_KWH)
    else:
        if isinstance(raw_radii, (str, bytes, Mapping)) or not isinstance(
            raw_radii, Sequence
        ):
            raise ValueError("radii_kwh must be a non-empty sequence of floats >= 0")
        if len(raw_radii) == 0:
            raise ValueError("radii_kwh must not be empty")
        radii_vals = []
        for idx, r_val in enumerate(raw_radii):
            rf = _validate_finite_float(r_val, f"radii_kwh[{idx}]")
            if rf < 0.0:
                raise ValueError(f"radii_kwh[{idx}] must be >= 0 (got {rf})")
            radii_vals.append(rf)

    ordered_radii = sorted(set(radii_vals))

    # Shared baselines and shared out-of-sample stress suite across all radii
    oos_scenarios = _generate_oos_scenarios(spec)

    p50_scen = _expected_p50_scenario(spec)
    p50_det = _solve_wdro_core_lp(
        spec,
        scenarios=(p50_scen,),
        wasserstein_radius_kwh=0.0,
        risk_aversion=0.0,
        use_support_bounds=False,
    )
    p50_da_buy: list[float] = list(p50_det["first_stage"]["da_buy_kw"])
    p50_da_sell: list[float] = list(p50_det["first_stage"]["da_sell_kw"])
    p50_in_sample_full = _solve_wdro_core_lp(
        spec,
        scenarios=spec.scenarios,
        wasserstein_radius_kwh=0.0,
        risk_aversion=0.0,
        fixed_da_buy=p50_da_buy,
        fixed_da_sell=p50_da_sell,
        use_support_bounds=False,
    )
    p50_oos = _evaluate_schedule_on_scenarios(
        spec, oos_scenarios, p50_da_buy, p50_da_sell
    )
    p50_summary = _build_comparator_summary(
        name="deterministic_p50",
        first_stage=p50_det["first_stage"],
        in_sample_eval={
            "expected_cost_eur": p50_in_sample_full["nominal_expected_cost_eur"],
            "cvar95_eur": p50_in_sample_full["nominal_cvar95_eur"],
            "cvar_alpha_eur": p50_in_sample_full["nominal_cvar_eur"],
            "worst_case_cost_eur": p50_in_sample_full["nominal_worst_case_cost_eur"],
        },
        oos_eval=p50_oos,
        mean_soc_kwh=p50_in_sample_full["mean_soc_kwh"],
        min_soc_kwh=p50_in_sample_full["min_soc_kwh"],
        max_soc_kwh=p50_in_sample_full["max_soc_kwh"],
        all_physics_ok=bool(
            p50_det["all_physics_bounds_respected"]
            and p50_in_sample_full["all_physics_bounds_respected"]
        ),
    )

    # Always compute empirical SAA anchor (epsilon = 0) for price_of_robustness & hedge shift
    saa_sol = _solve_wdro_core_lp(
        spec,
        scenarios=spec.scenarios,
        wasserstein_radius_kwh=0.0,
        risk_aversion=spec.risk_aversion,
        use_support_bounds=True,
    )
    saa_da_net: list[float] = list(saa_sol["first_stage"]["da_net_kw"])
    saa_nominal_obj = float(saa_sol["nominal_objective_eur"])

    points: list[dict[str, Any]] = []
    for radius in ordered_radii:
        if radius == 0.0:
            sol = saa_sol
        else:
            sol = _solve_wdro_core_lp(
                spec,
                scenarios=spec.scenarios,
                wasserstein_radius_kwh=radius,
                risk_aversion=spec.risk_aversion,
                use_support_bounds=True,
            )
        da_buy_kw = sol["first_stage"]["da_buy_kw"]
        da_sell_kw = sol["first_stage"]["da_sell_kw"]
        da_net_kw = sol["first_stage"]["da_net_kw"]
        oos_eval = _evaluate_schedule_on_scenarios(
            spec, oos_scenarios, da_buy_kw, da_sell_kw
        )

        raw_por = float(sol["nominal_objective_eur"]) - saa_nominal_obj
        por = 0.0 if raw_por < 0.0 and abs(raw_por) <= 1e-5 else max(0.0, raw_por)
        hedge_shift = _clamp_zero(
            math.fsum(
                (da_net_kw[t] - saa_da_net[t]) * dt for t in range(spec.horizon_steps)
            )
        )
        points.append(
            {
                "radius_kwh": radius,
                "worst_case_objective_eur": float(sol["worst_case_objective_eur"]),
                "nominal_expected_cost_eur": float(sol["nominal_expected_cost_eur"]),
                "dual_lambda_eur_per_kwh": float(sol["dual_lambda_eur_per_kwh"]),
                "oos_expected_cost_eur": float(oos_eval["expected_cost_eur"]),
                "oos_cvar95_eur": float(oos_eval["cvar95_eur"]),
                "oos_worst_case_cost_eur": float(oos_eval["worst_case_cost_eur"]),
                "da_hedge_shift_kwh": hedge_shift,
                "price_of_robustness_eur": por,
                "all_physics_bounds_respected": bool(
                    sol["all_physics_bounds_respected"]
                    and oos_eval["all_physics_bounds_respected"]
                ),
            }
        )

    monotonicity_verified = True
    for idx in range(1, len(points)):
        prev_wc = float(points[idx - 1]["worst_case_objective_eur"])
        curr_wc = float(points[idx]["worst_case_objective_eur"])
        tol = _MONOTONE_REL_TOL * max(1.0, abs(prev_wc), abs(curr_wc))
        if curr_wc + tol < prev_wc:
            monotonicity_verified = False
            break

    recommended_point = min(
        points,
        key=lambda pt: (
            round(float(pt["oos_cvar95_eur"]), 9),
            round(float(pt["oos_expected_cost_eur"]), 9),
            float(pt["radius_kwh"]),
        ),
    )

    return {
        "status": "optimal",
        "horizon_steps": spec.horizon_steps,
        "dt_hours": dt,
        "scenario_count": len(spec.scenarios),
        "risk_aversion": spec.risk_aversion,
        "cvar_alpha": spec.cvar_alpha,
        "radii_kwh": ordered_radii,
        "out_of_sample_config": {
            "mean_shift_kw": spec.shift_spec.mean_shift_kw,
            "variance_scale": spec.shift_spec.variance_scale,
            "tail_spike_kw": spec.shift_spec.tail_spike_kw,
            "tail_probability": spec.shift_spec.tail_probability,
            "n_test_scenarios": spec.shift_spec.n_test_scenarios,
            "seed": spec.shift_spec.seed,
        },
        "deterministic_p50_baseline": p50_summary,
        "points": points,
        "recommended_radius_kwh": float(recommended_point["radius_kwh"]),
        "recommended_point": recommended_point,
        "monotonicity_verified": monotonicity_verified,
    }
