"""Distributed ADMM multi-building Local Energy Community (LEC) coordination.

Pure stdlib-only calculation module implementing privacy-preserving two-block
Sharing ADMM (Boyd et al. 2011, Section 7.3) for multi-building energy
communities sharing a feeder transformer with import and export capacity limits.

Architecture & Privacy Invariant:
- Each building ``m`` solves its private local strictly-convex proximal QP via
  exact 1D dual-space piecewise-linear Bellman dynamic programming (``O(T)``
  forward-backward pass, machine-precision global optimality). Private demand,
  PV generation, BESS parameters, SoC trajectories, and curtailment schedules
  never leave the building subproblem.
- The community coordinator receives ONLY each building's net grid-exchange
  vector ``p_m[t]`` [kW] and performs an exact closed-form sharing projection
  onto the community feeder tariff + transformer box (with optional soft
  overload penalty and optional peak feeder demand charge), then broadcasts
  only the allocation shift and scaled dual signal ``u[t]``.
- Adaptive penalty balancing (Boyd et al. 2011, Section 3.4.1) with
  over-relaxation drives primal and dual residuals to tight tolerances,
  matching a centralized global LP optimum to ``< 1e-4`` relative gap.

Conventions:
- Pure functions, dict-in / dict-out, zero DB/IO, zero third-party packages.
- All floating-point summations use ``math.fsum`` to prevent accumulation drift.
- Net power ``p[t] > 0`` denotes grid import; ``p[t] < 0`` denotes grid export.
- Battery degradation is charged on total throughput
  ``degradation_eur_per_kwh * (p_ch[t] + p_dis[t]) * dt_hours``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

_EPS = 1e-13
_POLY_MERGE_EPS = 1e-12
_DUAL_NOISE_EPS = 1e-9
_RHO_MIN = 1e-6
_RHO_MAX = 1e4


# ---------------------------------------------------------------------------
# Internal validated data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _BuildingSpec:
    """Validated private specification for a single LEC building."""

    building_id: str
    demand_kw: tuple[float, ...]
    pv_kw: tuple[float, ...]
    base_net_kw: tuple[float, ...]
    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    soc_min: float
    soc_max: float
    soc_init: float
    soc_terminal: float
    e_min_kwh: float
    e_max_kwh: float
    e_init_kwh: float
    e_terminal_kwh: float
    eta_charge: float
    eta_discharge: float
    degradation_eur_per_kwh: float
    enforce_terminal_soc: bool
    allow_pv_curtailment: bool
    pv_curtailment_cost_eur_per_kwh: float
    max_pv_curtailment_kw: tuple[float, ...]
    max_load_curtailment_kw: tuple[float, ...]
    load_curtailment_cost_eur_per_kwh: float

    @property
    def has_bess(self) -> bool:
        return (
            self.capacity_kwh > 0.0
            and (self.max_charge_kw > 0.0 or self.max_discharge_kw > 0.0)
            and self.e_max_kwh > self.e_min_kwh
        )


@dataclass(frozen=True)
class _ProblemSpec:
    """Validated multi-building LEC coordination problem specification."""

    horizon: int
    dt_hours: float
    feeder_import_limit_kw: float
    feeder_export_limit_kw: float
    import_price_eur_per_kwh: tuple[float, ...]
    export_price_eur_per_kwh: tuple[float, ...]
    p2p_sharing_fee_eur_per_kwh: float
    peak_demand_charge_eur_per_kw: float
    overload_penalty_eur_per_kwh: float | None
    buildings: tuple[_BuildingSpec, ...]
    rho: float | None
    adaptive_rho: bool
    over_relaxation: float
    mu_balance: float
    tau_incr: float
    tau_decr: float
    max_iter: int
    abs_tol: float
    rel_tol: float
    feeder_tol_kw: float
    initial_dual_u: tuple[float, ...] | None
    initial_z_bar: tuple[float, ...] | None


@dataclass(frozen=True)
class _BuildingDispatch:
    """Private building dispatch returned by the local subproblem solver."""

    net_power_kw: list[float]
    charge_kw: list[float]
    discharge_kw: list[float]
    pv_curtailment_kw: list[float]
    load_curtailment_kw: list[float]
    soc_kwh: list[float]


# ---------------------------------------------------------------------------
# Strict input validation helpers
# ---------------------------------------------------------------------------


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _require_non_negative_float(value: Any, name: str) -> float:
    out = _require_finite_float(value, name)
    if out < 0.0:
        raise ValueError(f"{name} must be >= 0, got {out}")
    return out


def _require_positive_float(value: Any, name: str) -> float:
    out = _require_finite_float(value, name)
    if out <= 0.0:
        raise ValueError(f"{name} must be > 0, got {out}")
    return out


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_int(value: Any, name: str, *, min_value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {type(value).__name__}")
    if value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    return value


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    non_negative: bool = False,
) -> tuple[float, ...]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) does not match horizon ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        v = _require_finite_float(item, f"{name}[{idx}]")
        if non_negative and v < 0.0:
            raise ValueError(f"{name}[{idx}] must be >= 0, got {v}")
        out.append(v)
    return tuple(out)


def _parse_building(
    raw: Any,
    index: int,
    horizon: int,
) -> _BuildingSpec:
    if not isinstance(raw, Mapping):
        raise ValueError(f"buildings[{index}] must be a mapping")

    raw_id = raw.get("building_id", f"building_{index}")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError(f"buildings[{index}].building_id must be a non-empty string")
    building_id = raw_id

    if "demand_kw" not in raw:
        raise ValueError(f"buildings[{index}] is missing required field 'demand_kw'")
    demand_kw = _require_float_sequence(
        raw["demand_kw"],
        f"buildings[{index}].demand_kw",
        expected_len=horizon,
        non_negative=True,
    )

    if "pv_kw" in raw and raw["pv_kw"] is not None:
        pv_kw = _require_float_sequence(
            raw["pv_kw"],
            f"buildings[{index}].pv_kw",
            expected_len=horizon,
            non_negative=True,
        )
    else:
        pv_kw = (0.0,) * horizon

    base_net_kw = tuple(demand_kw[t] - pv_kw[t] for t in range(horizon))

    # BESS configuration (nested `bess` mapping, or flat keys if `bess` absent)
    flat_bess_keys = (
        "capacity_kwh",
        "max_charge_kw",
        "max_discharge_kw",
        "soc_min",
        "soc_max",
        "soc_init",
        "soc_terminal",
        "eta_charge",
        "eta_discharge",
        "degradation_eur_per_kwh",
        "enforce_terminal_soc",
    )
    has_nested_bess = "bess" in raw and raw["bess"] is not None
    has_flat_bess = any(key in raw for key in flat_bess_keys)
    if has_nested_bess and has_flat_bess:
        raise ValueError(
            f"buildings[{index}] specifies both 'bess' and flat BESS keys; use one form"
        )

    bess_cfg: Mapping[str, Any]
    if has_nested_bess:
        if not isinstance(raw["bess"], Mapping):
            raise ValueError(f"buildings[{index}].bess must be a mapping or None")
        bess_cfg = raw["bess"]
    elif has_flat_bess:
        bess_cfg = raw
    else:
        bess_cfg = {}

    prefix = f"buildings[{index}].bess"
    capacity_kwh = _require_non_negative_float(
        bess_cfg.get("capacity_kwh", 0.0), f"{prefix}.capacity_kwh"
    )
    max_charge_kw = _require_non_negative_float(
        bess_cfg.get("max_charge_kw", 0.0), f"{prefix}.max_charge_kw"
    )
    max_discharge_kw = _require_non_negative_float(
        bess_cfg.get("max_discharge_kw", 0.0), f"{prefix}.max_discharge_kw"
    )
    soc_min = _require_finite_float(bess_cfg.get("soc_min", 0.1), f"{prefix}.soc_min")
    soc_max = _require_finite_float(bess_cfg.get("soc_max", 0.9), f"{prefix}.soc_max")
    soc_init = _require_finite_float(
        bess_cfg.get("soc_init", 0.5), f"{prefix}.soc_init"
    )
    if soc_min < 0.0 or soc_max > 1.0 or soc_min > soc_max:
        raise ValueError(
            f"{prefix} requires 0 <= soc_min <= soc_max <= 1, "
            f"got soc_min={soc_min}, soc_max={soc_max}"
        )
    if soc_init < soc_min - 1e-12 or soc_init > soc_max + 1e-12:
        raise ValueError(
            f"{prefix}.soc_init ({soc_init}) must lie in [{soc_min}, {soc_max}]"
        )
    soc_init_clamped = max(soc_min, min(soc_max, soc_init))

    raw_soc_terminal = bess_cfg.get("soc_terminal", None)
    if raw_soc_terminal is None:
        soc_terminal_clamped = soc_init_clamped
    else:
        soc_terminal = _require_finite_float(raw_soc_terminal, f"{prefix}.soc_terminal")
        if soc_terminal < soc_min - 1e-12 or soc_terminal > soc_max + 1e-12:
            raise ValueError(
                f"{prefix}.soc_terminal ({soc_terminal}) must lie in "
                f"[{soc_min}, {soc_max}]"
            )
        soc_terminal_clamped = max(soc_min, min(soc_max, soc_terminal))

    eta_charge = _require_positive_float(
        bess_cfg.get("eta_charge", 0.95), f"{prefix}.eta_charge"
    )
    eta_discharge = _require_positive_float(
        bess_cfg.get("eta_discharge", 0.95), f"{prefix}.eta_discharge"
    )
    if eta_charge > 1.0:
        raise ValueError(f"{prefix}.eta_charge must be in (0, 1], got {eta_charge}")
    if eta_discharge > 1.0:
        raise ValueError(
            f"{prefix}.eta_discharge must be in (0, 1], got {eta_discharge}"
        )
    degradation = _require_non_negative_float(
        bess_cfg.get("degradation_eur_per_kwh", 0.0),
        f"{prefix}.degradation_eur_per_kwh",
    )
    enforce_terminal_soc = _require_bool(
        bess_cfg.get("enforce_terminal_soc", False),
        f"{prefix}.enforce_terminal_soc",
    )

    allow_pv_curtailment = _require_bool(
        raw.get("allow_pv_curtailment", False),
        f"buildings[{index}].allow_pv_curtailment",
    )
    pv_curt_cost = _require_non_negative_float(
        raw.get("pv_curtailment_cost_eur_per_kwh", 0.0),
        f"buildings[{index}].pv_curtailment_cost_eur_per_kwh",
    )
    max_pv_curt = pv_kw if allow_pv_curtailment else (0.0,) * horizon

    raw_shed = raw.get("max_load_curtailment_kw", 0.0)
    if isinstance(raw_shed, int | float) and not isinstance(raw_shed, bool):
        shed_val = _require_non_negative_float(
            raw_shed, f"buildings[{index}].max_load_curtailment_kw"
        )
        max_load_curt = tuple(min(shed_val, demand_kw[t]) for t in range(horizon))
    else:
        shed_seq = _require_float_sequence(
            raw_shed,
            f"buildings[{index}].max_load_curtailment_kw",
            expected_len=horizon,
            non_negative=True,
        )
        max_load_curt = tuple(min(shed_seq[t], demand_kw[t]) for t in range(horizon))
    load_curt_cost = _require_non_negative_float(
        raw.get("load_curtailment_cost_eur_per_kwh", 0.0),
        f"buildings[{index}].load_curtailment_cost_eur_per_kwh",
    )

    return _BuildingSpec(
        building_id=building_id,
        demand_kw=demand_kw,
        pv_kw=pv_kw,
        base_net_kw=base_net_kw,
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_charge_kw,
        max_discharge_kw=max_discharge_kw,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init_clamped,
        soc_terminal=soc_terminal_clamped,
        e_min_kwh=soc_min * capacity_kwh,
        e_max_kwh=soc_max * capacity_kwh,
        e_init_kwh=soc_init_clamped * capacity_kwh,
        e_terminal_kwh=soc_terminal_clamped * capacity_kwh,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        degradation_eur_per_kwh=degradation,
        enforce_terminal_soc=enforce_terminal_soc,
        allow_pv_curtailment=allow_pv_curtailment,
        pv_curtailment_cost_eur_per_kwh=pv_curt_cost,
        max_pv_curtailment_kw=max_pv_curt,
        max_load_curtailment_kw=max_load_curt,
        load_curtailment_cost_eur_per_kwh=load_curt_cost,
    )


def _parse_problem(payload: Mapping[str, Any]) -> _ProblemSpec:
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")

    if "import_price_eur_per_kwh" not in payload:
        raise ValueError("payload is missing required field 'import_price_eur_per_kwh'")
    import_prices = _require_float_sequence(
        payload["import_price_eur_per_kwh"], "import_price_eur_per_kwh"
    )
    horizon = len(import_prices)

    if (
        "export_price_eur_per_kwh" in payload
        and payload["export_price_eur_per_kwh"] is not None
    ):
        export_prices = _require_float_sequence(
            payload["export_price_eur_per_kwh"],
            "export_price_eur_per_kwh",
            expected_len=horizon,
        )
    else:
        export_prices = tuple(min(0.0, price) for price in import_prices)

    min_spread = math.inf
    for t in range(horizon):
        spread = import_prices[t] - export_prices[t]
        if spread < -1e-12:
            raise ValueError(
                f"export_price_eur_per_kwh[{t}] ({export_prices[t]}) must be <= "
                f"import_price_eur_per_kwh[{t}] ({import_prices[t]}) for convexity"
            )
        if spread < min_spread:
            min_spread = spread

    p2p_fee = _require_non_negative_float(
        payload.get("p2p_sharing_fee_eur_per_kwh", 0.0),
        "p2p_sharing_fee_eur_per_kwh",
    )
    if p2p_fee > max(0.0, min_spread) + 1e-12:
        raise ValueError(
            f"p2p_sharing_fee_eur_per_kwh ({p2p_fee}) must be <= minimum "
            f"import-export spread ({max(0.0, min_spread)}) for convexity"
        )

    dt_hours = _require_positive_float(payload.get("dt_hours", 1.0), "dt_hours")

    if "feeder_import_limit_kw" not in payload:
        raise ValueError("payload is missing required field 'feeder_import_limit_kw'")
    feeder_import_limit = _require_non_negative_float(
        payload["feeder_import_limit_kw"], "feeder_import_limit_kw"
    )
    if (
        "feeder_export_limit_kw" in payload
        and payload["feeder_export_limit_kw"] is not None
    ):
        feeder_export_limit = _require_non_negative_float(
            payload["feeder_export_limit_kw"], "feeder_export_limit_kw"
        )
    else:
        feeder_export_limit = feeder_import_limit

    peak_charge = _require_non_negative_float(
        payload.get("peak_demand_charge_eur_per_kw", 0.0),
        "peak_demand_charge_eur_per_kw",
    )

    raw_ov_pen = payload.get("overload_penalty_eur_per_kwh", None)
    overload_penalty: float | None = (
        None
        if raw_ov_pen is None
        else _require_positive_float(raw_ov_pen, "overload_penalty_eur_per_kwh")
    )

    raw_buildings = payload.get("buildings")
    if isinstance(raw_buildings, str | bytes | bytearray) or not isinstance(
        raw_buildings, Sequence
    ):
        raise ValueError("buildings must be a non-empty sequence of building dicts")
    if len(raw_buildings) == 0:
        raise ValueError("buildings must contain at least one building")
    buildings = tuple(
        _parse_building(raw_b, idx, horizon) for idx, raw_b in enumerate(raw_buildings)
    )

    raw_rho = payload.get("rho", None)
    rho: float | None = (
        None if raw_rho is None else _require_positive_float(raw_rho, "rho")
    )
    adaptive_rho = _require_bool(payload.get("adaptive_rho", True), "adaptive_rho")
    over_relaxation = _require_finite_float(
        payload.get("over_relaxation", 1.6), "over_relaxation"
    )
    if over_relaxation <= 0.0 or over_relaxation >= 2.0:
        raise ValueError(
            f"over_relaxation must be strictly in (0, 2), got {over_relaxation}"
        )
    mu_balance = _require_finite_float(payload.get("mu_balance", 10.0), "mu_balance")
    if mu_balance <= 1.0:
        raise ValueError(f"mu_balance must be > 1, got {mu_balance}")
    tau_incr = _require_finite_float(payload.get("tau_incr", 2.0), "tau_incr")
    if tau_incr <= 1.0:
        raise ValueError(f"tau_incr must be > 1, got {tau_incr}")
    tau_decr = _require_finite_float(payload.get("tau_decr", 2.0), "tau_decr")
    if tau_decr <= 1.0:
        raise ValueError(f"tau_decr must be > 1, got {tau_decr}")

    max_iter = _require_int(payload.get("max_iter", 2000), "max_iter", min_value=1)
    abs_tol = _require_positive_float(payload.get("abs_tol", 1e-6), "abs_tol")
    rel_tol = _require_positive_float(payload.get("rel_tol", 1e-5), "rel_tol")
    feeder_tol_kw = _require_positive_float(
        payload.get("feeder_tol_kw", 1e-5), "feeder_tol_kw"
    )

    raw_init_u = payload.get("initial_dual_u", None)
    initial_dual_u = (
        None
        if raw_init_u is None
        else _require_float_sequence(raw_init_u, "initial_dual_u", expected_len=horizon)
    )
    raw_init_z = payload.get("initial_z_bar", None)
    initial_z_bar = (
        None
        if raw_init_z is None
        else _require_float_sequence(raw_init_z, "initial_z_bar", expected_len=horizon)
    )

    return _ProblemSpec(
        horizon=horizon,
        dt_hours=dt_hours,
        feeder_import_limit_kw=feeder_import_limit,
        feeder_export_limit_kw=feeder_export_limit,
        import_price_eur_per_kwh=import_prices,
        export_price_eur_per_kwh=export_prices,
        p2p_sharing_fee_eur_per_kwh=p2p_fee,
        peak_demand_charge_eur_per_kw=peak_charge,
        overload_penalty_eur_per_kwh=overload_penalty,
        buildings=buildings,
        rho=rho,
        adaptive_rho=adaptive_rho,
        over_relaxation=over_relaxation,
        mu_balance=mu_balance,
        tau_incr=tau_incr,
        tau_decr=tau_decr,
        max_iter=max_iter,
        abs_tol=abs_tol,
        rel_tol=rel_tol,
        feeder_tol_kw=feeder_tol_kw,
        initial_dual_u=initial_dual_u,
        initial_z_bar=initial_z_bar,
    )


# ---------------------------------------------------------------------------
# Exact 1D monotone piecewise-linear polyline algebra (dual-space DP engine)
# ---------------------------------------------------------------------------
# A polyline is represented by two equal-length flat lists `(ms, ys)` with
# `ms[0] <= ms[1] <= ... <= ms[n-1]` and `ys[0] <= ys[1] <= ... <= ys[n-1]`.
# For `mu < ms[0]` the value is constant `ys[0]`; for `mu > ms[-1]` it is
# constant `ys[-1]`. Repeated `mu` entries represent vertical set-valued jumps.


def _add_polylines(
    m1: list[float],
    y1: list[float],
    m2: list[float],
    y2: list[float],
) -> tuple[list[float], list[float]]:
    """Compute exact vertical sum of two non-decreasing piecewise-linear graphs."""
    n1 = len(m1)
    n2 = len(m2)
    if n1 == 1:
        v1 = y1[0]
        return m2[:], [v1 + v for v in y2]
    if n2 == 1:
        v2 = y2[0]
        return m1[:], [v + v2 for v in y1]

    rm: list[float] = []
    ry: list[float] = []
    rm_app = rm.append
    ry_app = ry.append
    i = 0
    j = 0
    eps = _EPS

    while i < n1 or j < n2:
        if i < n1 and (j >= n2 or m1[i] < m2[j] - eps):
            m = m1[i]
            a1 = y1[i]
            while i + 1 < n1 and m1[i + 1] <= m + eps:
                i += 1
            b1 = y1[i]
            i += 1
            if j == 0:
                a2 = b2 = y2[0]
            elif j >= n2:
                a2 = b2 = y2[-1]
            else:
                jm1 = j - 1
                m0 = m2[jm1]
                y0 = y2[jm1]
                a2 = b2 = y0 + (y2[j] - y0) * (m - m0) / (m2[j] - m0)
        elif j < n2 and (i >= n1 or m2[j] < m1[i] - eps):
            m = m2[j]
            a2 = y2[j]
            while j + 1 < n2 and m2[j + 1] <= m + eps:
                j += 1
            b2 = y2[j]
            j += 1
            if i == 0:
                a1 = b1 = y1[0]
            elif i >= n1:
                a1 = b1 = y1[-1]
            else:
                im1 = i - 1
                m0 = m1[im1]
                y0 = y1[im1]
                a1 = b1 = y0 + (y1[i] - y0) * (m - m0) / (m1[i] - m0)
        else:
            m = 0.5 * (m1[i] + m2[j])
            a1 = y1[i]
            while i + 1 < n1 and m1[i + 1] <= m + eps:
                i += 1
            b1 = y1[i]
            i += 1
            a2 = y2[j]
            while j + 1 < n2 and m2[j + 1] <= m + eps:
                j += 1
            b2 = y2[j]
            j += 1

        lo_y = a1 + a2
        hi_y = b1 + b2
        rm_app(m)
        ry_app(lo_y)
        if hi_y > lo_y + _POLY_MERGE_EPS:
            rm_app(m)
            ry_app(hi_y)

    return rm, ry


def _clamp_polyline(
    ms: list[float],
    ys: list[float],
    y_min: float,
    y_max: float,
) -> tuple[list[float], list[float]]:
    """Clamp the range of a non-decreasing polyline to ``[y_min, y_max]``."""
    n = len(ms)
    if ys[-1] <= y_min + _EPS:
        return [ms[-1]], [y_min]
    if ys[0] >= y_max - _EPS:
        return [ms[0]], [y_max]

    rm: list[float] = []
    ry: list[float] = []
    rm_app = rm.append
    ry_app = ry.append

    prev_m = ms[0]
    prev_y = ys[0]
    if y_min <= prev_y <= y_max:
        rm_app(prev_m)
        ry_app(prev_y)

    for i in range(1, n):
        m = ms[i]
        y = ys[i]
        if prev_y < y_min < y:
            m_cross = prev_m + (m - prev_m) * (y_min - prev_y) / (y - prev_y)
            rm_app(m_cross)
            ry_app(y_min)
        if prev_y < y_max < y:
            m_cross = prev_m + (m - prev_m) * (y_max - prev_y) / (y - prev_y)
            rm_app(m_cross)
            ry_app(y_max)
        if y_min <= y <= y_max:
            rm_app(m)
            ry_app(y)
        prev_m = m
        prev_y = y

    if not rm:
        return [ms[0]], [max(y_min, min(y_max, ys[0]))]

    start = 0
    end = len(rm) - 1
    while start < end and ry[start] <= y_min + _EPS and ry[start + 1] <= y_min + _EPS:
        start += 1
    while end > start and ry[end] >= y_max - _EPS and ry[end - 1] >= y_max - _EPS:
        end -= 1
    if start > 0 or end < len(rm) - 1:
        return rm[start : end + 1], ry[start : end + 1]
    return rm, ry


def _clip_polyline_x(
    ms: list[float],
    ys: list[float],
    x_min: float,
    x_max: float,
) -> tuple[list[float], list[float]]:
    """Restrict a non-decreasing polyline to domain ``[x_min, x_max]``.

    Never artificially extends endpoints beyond the polyline's own ``[ms[0], ms[-1]]``
    when the polyline already lies inside ``[x_min, x_max]``.
    """
    n = len(ms)
    if n == 0 or x_min > x_max + _EPS:
        return [], []
    if ms[-1] < x_min - _EPS:
        return [x_min], [ys[-1]]
    if ms[0] > x_max + _EPS:
        return [x_max], [ys[0]]

    rm: list[float] = []
    ry: list[float] = []

    if math.isfinite(x_min) and x_min > ms[0] + _EPS:
        _, y_hi = _eval_polyline_range(ms, ys, x_min)
        rm.append(x_min)
        ry.append(y_hi)

    for i in range(n):
        m = ms[i]
        if m >= x_min - _EPS and m <= x_max + _EPS:
            if not rm or m > rm[-1] + _EPS or ys[i] > ry[-1] + _POLY_MERGE_EPS:
                rm.append(m)
                ry.append(ys[i])

    if math.isfinite(x_max) and x_max < ms[-1] - _EPS:
        y_lo, _ = _eval_polyline_range(ms, ys, x_max)
        if not rm or x_max > rm[-1] + _EPS or y_lo > ry[-1] + _POLY_MERGE_EPS:
            rm.append(x_max)
            ry.append(y_lo)

    return rm, ry


def _eval_polyline_range(
    ms: list[float],
    ys: list[float],
    mu: float,
) -> tuple[float, float]:
    """Evaluate set-valued interval ``[y_lo, y_hi]`` of polyline at ``mu``."""
    n = len(ms)
    if mu < ms[0] - _EPS:
        return ys[0], ys[0]
    if mu > ms[-1] + _EPS:
        return ys[-1], ys[-1]

    lo = 0
    hi = n - 1
    while lo < hi:
        mid = (lo + hi) >> 1
        if ms[mid] < mu - _EPS:
            lo = mid + 1
        else:
            hi = mid

    if abs(ms[lo] - mu) <= _EPS:
        y_lo = ys[lo]
        k = lo
        while k + 1 < n and abs(ms[k + 1] - mu) <= _EPS:
            k += 1
        return y_lo, ys[k]

    m0 = ms[lo - 1]
    y0 = ys[lo - 1]
    m1 = ms[lo]
    y1 = ys[lo]
    y = y0 + (y1 - y0) * (mu - m0) / (m1 - m0)
    return y, y


def _invert_polyline(ms: list[float], ys: list[float], target_y: float) -> float:
    """Find ``mu`` such that ``target_y`` belongs to the polyline graph at ``mu``."""
    n = len(ms)
    if n == 1 or target_y <= ys[0]:
        return ms[0]
    if target_y >= ys[-1]:
        return ms[-1]

    lo = 0
    hi = n - 1
    while lo < hi:
        mid = (lo + hi) >> 1
        if ys[mid] < target_y:
            lo = mid + 1
        else:
            hi = mid

    if lo == 0:
        return ms[0]
    m0 = ms[lo - 1]
    y0 = ys[lo - 1]
    m1 = ms[lo]
    y1 = ys[lo]
    if y1 - y0 <= 1e-15:
        return m0
    return m0 + (m1 - m0) * (target_y - y0) / (y1 - y0)


def _trim_flat_ends(
    ms: list[float],
    ys: list[float],
) -> tuple[list[float], list[float]]:
    """Remove redundant leading/trailing constant vertices while preserving jumps."""
    n = len(ms)
    if n <= 1:
        return ms, ys
    start = 0
    y_first = ys[0]
    while start + 1 < n and ys[start + 1] <= y_first + _EPS:
        start += 1
    end = n - 1
    y_last = ys[-1]
    while end - 1 >= start and ys[end - 1] >= y_last - _EPS:
        end -= 1
    if start > 0 or end < n - 1:
        return ms[start : end + 1], ys[start : end + 1]
    return ms, ys


# ---------------------------------------------------------------------------
# Private Building Local Subproblem Solver (Exact Dual-Space Bellman DP)
# ---------------------------------------------------------------------------


def _build_u_of_g_polyline(
    base_net: float,
    target_v: float,
    rho: float,
    dt_hours: float,
    p2p_half_dt: float,
    max_pv_curt: float,
    pv_curt_cost: float,
    max_load_curt: float,
    load_curt_cost: float,
    u_lower_needed: float,
    u_upper_needed: float,
) -> tuple[list[float], list[float]]:
    """Build exact monotone polyline ``u(g) = p(g) - q(-g) - base_net``.

    Used when PV curtailment, load shedding, or P2P sharing fee is active.
    """
    g0 = -rho * target_v
    # Wide bracket guaranteed to cover [u_lower_needed, u_upper_needed]
    p_lo = u_lower_needed + base_net - max_load_curt - 1.0
    p_hi = u_upper_needed + base_net + max_pv_curt + 1.0
    g_min = (
        min(
            rho * (p_lo - target_v) - p2p_half_dt,
            g0 - p2p_half_dt,
            -pv_curt_cost * dt_hours,
            load_curt_cost * dt_hours,
        )
        - 1.0
    )
    g_max = (
        max(
            rho * (p_hi - target_v) + p2p_half_dt,
            g0 + p2p_half_dt,
            -pv_curt_cost * dt_hours,
            load_curt_cost * dt_hours,
        )
        + 1.0
    )

    # Polyline p(g)
    if p2p_half_dt > 0.0:
        g_left = g0 - p2p_half_dt
        g_right = g0 + p2p_half_dt
        pm = [g_min, g_left, g_right, g_max]
        py = [
            target_v + (g_min + p2p_half_dt) / rho,
            0.0,
            0.0,
            target_v + (g_max - p2p_half_dt) / rho,
        ]
    else:
        pm = [g_min, g_max]
        py = [target_v + g_min / rho, target_v + g_max / rho]

    # Polyline -q(-g)
    qm: list[float] = []
    qy: list[float] = []
    g_c = -pv_curt_cost * dt_hours
    g_s = load_curt_cost * dt_hours
    if max_pv_curt > 0.0 and max_load_curt > 0.0:
        if abs(g_c - g_s) <= _EPS:
            qm = [g_c, g_c]
            qy = [-max_pv_curt, max_load_curt]
        else:
            qm = [g_c, g_c, g_s, g_s]
            qy = [-max_pv_curt, 0.0, 0.0, max_load_curt]
    elif max_pv_curt > 0.0:
        qm = [g_c, g_c]
        qy = [-max_pv_curt, 0.0]
    elif max_load_curt > 0.0:
        qm = [g_s, g_s]
        qy = [0.0, max_load_curt]
    else:
        qm = [0.0]
        qy = [0.0]

    um, uy_raw = _add_polylines(pm, py, qm, qy)
    return um, [val - base_net for val in uy_raw]


def _recover_curtailment_from_u(
    u_bess: float,
    base_net: float,
    target_v: float,
    rho: float,
    dt_hours: float,
    p2p_half_dt: float,
    max_pv_curt: float,
    pv_curt_cost: float,
    max_load_curt: float,
    load_curt_cost: float,
    u_poly_g: list[float],
    u_poly_u: list[float],
) -> tuple[float, float, float]:
    """Recover exact ``(p_net, p_curt, p_shed)`` for fixed battery power ``u_bess``."""
    g_star = _invert_polyline(u_poly_g, u_poly_u, u_bess)
    g0 = -rho * target_v
    if p2p_half_dt > 0.0:
        if g_star < g0 - p2p_half_dt:
            p_star = target_v + (g_star + p2p_half_dt) / rho
        elif g_star > g0 + p2p_half_dt:
            p_star = target_v + (g_star - p2p_half_dt) / rho
        else:
            p_star = 0.0
    else:
        p_star = target_v + g_star / rho

    q = max(-max_load_curt, min(max_pv_curt, p_star - base_net - u_bess))
    p_curt = q if q > 0.0 else 0.0
    p_shed = -q if q < 0.0 else 0.0
    p_net = base_net + u_bess + p_curt - p_shed
    return p_net, p_curt, p_shed


def _stage_neg_de_fast(
    base_net: float,
    target_v: float,
    rho: float,
    dt_hours: float,
    p_ch_max: float,
    p_dis_max: float,
    eta_c: float,
    eta_d: float,
    deg: float,
) -> tuple[list[float], list[float]]:
    """Fast exact stage polyline ``-Delta e_t(mu)`` when no curtailment/P2P fee."""
    r_dt = rho / dt_hours
    vb = target_v - base_net
    diff_eta = (1.0 / eta_d) - eta_c
    mu_cross = (2.0 * deg / diff_eta) if diff_eta > _EPS else math.inf

    mu_ch_sat = (r_dt * (vb - p_ch_max) - deg) / eta_c
    mu_ch_0 = (r_dt * vb - deg) / eta_c
    mu_dis_0 = eta_d * (deg + r_dt * vb)
    mu_dis_sat = eta_d * (deg + r_dt * (vb + p_dis_max))

    # Fast path: all breakpoints strictly below mu_cross (all non-negative prices)
    if mu_dis_sat < mu_cross - _POLY_MERGE_EPS:
        ms: list[float] = []
        ys: list[float] = []
        if p_ch_max > 0.0:
            ms.append(mu_ch_sat)
            ys.append(-dt_hours * eta_c * p_ch_max)
            ms.append(mu_ch_0)
            ys.append(0.0)
        if p_dis_max > 0.0:
            if not ms or mu_dis_0 > ms[-1] + _EPS:
                ms.append(mu_dis_0)
                ys.append(0.0)
            ms.append(mu_dis_sat)
            ys.append(dt_hours * p_dis_max / eta_d)
        if not ms:
            return [0.0], [0.0]
        return ms, ys

    # Exact general regime including mu >= mu_cross (negative prices + tiny deg)
    u_mid = p_ch_max - p_dis_max
    mu_r1 = eta_d * (deg + r_dt * (vb - p_ch_max))
    mu_r2 = eta_d * (deg + r_dt * (vb - u_mid))
    mu_r3 = (r_dt * (vb - u_mid) - deg) / eta_c
    mu_r4 = (r_dt * (vb + p_dis_max) - deg) / eta_c

    def eval_left(m: float) -> float:
        u_ch = vb - dt_hours * (deg + m * eta_c) / rho
        u_dis = vb + dt_hours * (deg - m / eta_d) / rho
        if u_ch > 0.0:
            pch, pdis = min(u_ch, p_ch_max), 0.0
        elif u_dis < 0.0:
            pch, pdis = 0.0, min(-u_dis, p_dis_max)
        else:
            pch, pdis = 0.0, 0.0
        return -dt_hours * (eta_c * pch - pdis / eta_d)

    def eval_right(m: float) -> float:
        u_ch = vb - dt_hours * (deg + m * eta_c) / rho
        u_dis = vb + dt_hours * (deg - m / eta_d) / rho
        if u_dis >= u_mid:
            pch = p_ch_max
            pdis = max(0.0, min(p_dis_max, p_ch_max - u_dis))
        elif u_ch <= u_mid:
            pdis = p_dis_max
            pch = max(0.0, min(p_ch_max, p_dis_max + u_ch))
        else:
            pch, pdis = p_ch_max, p_dis_max
        return -dt_hours * (eta_c * pch - pdis / eta_d)

    left_mus = sorted(
        m for m in (mu_ch_sat, mu_ch_0, mu_dis_0, mu_dis_sat) if m < mu_cross - _EPS
    )
    right_mus = (
        sorted(m for m in (mu_r1, mu_r2, mu_r3, mu_r4) if m > mu_cross + _EPS)
        if math.isfinite(mu_cross)
        else []
    )

    ms_g: list[float] = []
    ys_g: list[float] = []
    for m in left_mus:
        if not ms_g or m > ms_g[-1] + _EPS:
            ms_g.append(m)
            ys_g.append(eval_left(m))
    if math.isfinite(mu_cross):
        yl = eval_left(mu_cross)
        yr = eval_right(mu_cross)
        min_y = -dt_hours * eta_c * p_ch_max
        max_y = dt_hours * p_dis_max / eta_d
        if yl > min_y + _EPS or yr < max_y - _EPS or yr > yl + _EPS:
            ms_g.append(mu_cross)
            ys_g.append(yl)
            if yr > yl + _POLY_MERGE_EPS:
                ms_g.append(mu_cross)
                ys_g.append(yr)
    for m in right_mus:
        if not ms_g or m > ms_g[-1] + _EPS:
            ms_g.append(m)
            ys_g.append(eval_right(m))

    if not ms_g:
        return [0.0], [0.0]
    return _trim_flat_ends(ms_g, ys_g)


def _stage_neg_de_general(
    u_poly_g: list[float],
    u_poly_u: list[float],
    dt_hours: float,
    p_ch_max: float,
    p_dis_max: float,
    eta_c: float,
    eta_d: float,
    deg: float,
) -> tuple[list[float], list[float]]:
    """Exact stage polyline ``-Delta e_t(mu)`` from general ``u(g)`` polyline."""
    diff_eta = (1.0 / eta_d) - eta_c
    mu_cross = (2.0 * deg / diff_eta) if diff_eta > _EPS else math.inf

    ms: list[float] = []
    ys: list[float] = []

    def append_piece(piece_m: list[float], piece_y: list[float]) -> None:
        for m_val, y_val in zip(piece_m, piece_y, strict=True):
            if ms and (m_val < ms[-1] - _EPS or y_val < ys[-1] - _EPS):
                continue
            if (
                ms
                and abs(m_val - ms[-1]) <= _EPS
                and abs(y_val - ys[-1]) <= _POLY_MERGE_EPS
            ):
                continue
            ms.append(m_val)
            ys.append(y_val)

    # Left branch (mu <= mu_cross): charging [0, p_ch_max] then discharging [-p_dis_max, 0]
    if p_ch_max > 0.0:
        cg, cu = _clamp_polyline(u_poly_g, u_poly_u, 0.0, p_ch_max)
        # g_ch(mu) = -dt * (deg + mu * eta_c) => mu = (-g / dt - deg) / eta_c
        cm = [(-g / dt_hours - deg) / eta_c for g in reversed(cg)]
        cy = [-dt_hours * eta_c * u_val for u_val in reversed(cu)]
        if math.isfinite(mu_cross):
            cm, cy = _clip_polyline_x(cm, cy, -math.inf, mu_cross)
        append_piece(cm, cy)

    if p_dis_max > 0.0:
        dg, du = _clamp_polyline(u_poly_g, u_poly_u, -p_dis_max, 0.0)
        # g_dis(mu) = dt * (deg - mu / eta_d) => mu = eta_d * (deg - g / dt)
        dm = [eta_d * (deg - g / dt_hours) for g in reversed(dg)]
        dy = [-(dt_hours / eta_d) * u_val for u_val in reversed(du)]
        if not math.isfinite(mu_cross) or dm[0] <= mu_cross + _EPS:
            if math.isfinite(mu_cross):
                dm, dy = _clip_polyline_x(dm, dy, -math.inf, mu_cross)
            append_piece(dm, dy)

    # Right branch (mu >= mu_cross): saturated simultaneous cycling
    if math.isfinite(mu_cross) and (p_ch_max > 0.0 or p_dis_max > 0.0):
        u_mid = p_ch_max - p_dis_max
        if p_dis_max > 0.0:
            ug, uu = _clamp_polyline(u_poly_g, u_poly_u, u_mid, p_ch_max)
            um = [eta_d * (deg - g / dt_hours) for g in reversed(ug)]
            uy = [
                -dt_hours * (eta_c * p_ch_max - (p_ch_max - u_val) / eta_d)
                for u_val in reversed(uu)
            ]
            if um[-1] >= mu_cross - _EPS:
                um, uy = _clip_polyline_x(um, uy, mu_cross, math.inf)
                append_piece(um, uy)
        if p_ch_max > 0.0:
            lg, lu = _clamp_polyline(u_poly_g, u_poly_u, -p_dis_max, u_mid)
            lm = [(-g / dt_hours - deg) / eta_c for g in reversed(lg)]
            ly = [
                -dt_hours * (eta_c * (p_dis_max + u_val) - p_dis_max / eta_d)
                for u_val in reversed(lu)
            ]
            lm, ly = _clip_polyline_x(lm, ly, mu_cross, math.inf)
            append_piece(lm, ly)

    if not ms:
        return [0.0], [0.0]
    return _trim_flat_ends(ms, ys)


def _terminal_soc_reachable_bounds_kwh(
    building: _BuildingSpec,
    horizon: int,
    dt_hours: float,
) -> tuple[float, float]:
    """Return physically reachable terminal SoC interval ``[e_lo, e_hi]`` [kWh]."""
    if not building.has_bess:
        return building.e_init_kwh, building.e_init_kwh
    max_gain = horizon * dt_hours * building.eta_charge * building.max_charge_kw
    max_drop = horizon * dt_hours * (building.max_discharge_kw / building.eta_discharge)
    e_lo = max(building.e_min_kwh, building.e_init_kwh - max_drop)
    e_hi = min(building.e_max_kwh, building.e_init_kwh + max_gain)
    return e_lo, e_hi


def _is_terminal_soc_unreachable(
    building: _BuildingSpec,
    horizon: int,
    dt_hours: float,
) -> bool:
    """Return True if ``enforce_terminal_soc`` requests an unreachable target."""
    if not building.enforce_terminal_soc or building.capacity_kwh <= 0.0:
        return False
    e_lo, e_hi = _terminal_soc_reachable_bounds_kwh(building, horizon, dt_hours)
    tol = 1e-9 * max(1.0, building.capacity_kwh)
    return building.e_terminal_kwh < e_lo - tol or building.e_terminal_kwh > e_hi + tol


def _solve_building_subproblem(
    building: _BuildingSpec,
    target_kw: Sequence[float],
    rho: float,
    dt_hours: float,
    p2p_sharing_fee_eur_per_kwh: float,
) -> _BuildingDispatch:
    """Solve building ``m``'s private strictly-convex ADMM proximal subproblem.

    Privacy guarantee: accepts only building ``m``'s own private spec and the
    coordinator's broadcast ``target_kw`` vector; returns building ``m``'s
    optimal local dispatch with machine-precision SoC and Kirchhoff balance.
    """
    horizon = len(building.base_net_kw)
    p2p_half_dt = 0.5 * p2p_sharing_fee_eur_per_kwh * dt_hours
    has_flex = (
        p2p_half_dt > 0.0
        or building.allow_pv_curtailment
        or any(v > 0.0 for v in building.max_load_curtailment_kw)
    )

    if not building.has_bess:
        soc_kwh = [building.e_init_kwh] * (horizon + 1)
        zeros = [0.0] * horizon
        if not has_flex:
            return _BuildingDispatch(
                net_power_kw=list(building.base_net_kw),
                charge_kw=zeros,
                discharge_kw=zeros[:],
                pv_curtailment_kw=zeros[:],
                load_curtailment_kw=zeros[:],
                soc_kwh=soc_kwh,
            )
        p_net = [0.0] * horizon
        p_curt = [0.0] * horizon
        p_shed = [0.0] * horizon
        for t in range(horizon):
            ug, uu = _build_u_of_g_polyline(
                building.base_net_kw[t],
                target_kw[t],
                rho,
                dt_hours,
                p2p_half_dt,
                building.max_pv_curtailment_kw[t],
                building.pv_curtailment_cost_eur_per_kwh,
                building.max_load_curtailment_kw[t],
                building.load_curtailment_cost_eur_per_kwh,
                0.0,
                0.0,
            )
            pn, pc, ps = _recover_curtailment_from_u(
                0.0,
                building.base_net_kw[t],
                target_kw[t],
                rho,
                dt_hours,
                p2p_half_dt,
                building.max_pv_curtailment_kw[t],
                building.pv_curtailment_cost_eur_per_kwh,
                building.max_load_curtailment_kw[t],
                building.load_curtailment_cost_eur_per_kwh,
                ug,
                uu,
            )
            p_net[t] = pn
            p_curt[t] = pc
            p_shed[t] = ps
        return _BuildingDispatch(
            net_power_kw=p_net,
            charge_kw=zeros,
            discharge_kw=zeros[:],
            pv_curtailment_kw=p_curt,
            load_curtailment_kw=p_shed,
            soc_kwh=soc_kwh,
        )

    p_ch_max = building.max_charge_kw
    p_dis_max = building.max_discharge_kw
    eta_c = building.eta_charge
    eta_d = building.eta_discharge
    deg = building.degradation_eur_per_kwh
    e_min = building.e_min_kwh
    e_max = building.e_max_kwh
    e_init = building.e_init_kwh
    e_lo_reach, e_hi_reach = _terminal_soc_reachable_bounds_kwh(
        building, horizon, dt_hours
    )
    e_terminal = max(e_lo_reach, min(e_hi_reach, building.e_terminal_kwh))

    v_ms: list[list[float]] = [[] for _ in range(horizon + 1)]
    v_ys: list[list[float]] = [[] for _ in range(horizon + 1)]
    stage_ms: list[list[float]] = [[] for _ in range(horizon)]
    stage_ys: list[list[float]] = [[] for _ in range(horizon)]
    sum_ms: list[list[float]] = [[] for _ in range(horizon)]
    sum_ys: list[list[float]] = [[] for _ in range(horizon)]
    u_polys: list[tuple[list[float], list[float]] | None] = [None] * horizon

    if building.enforce_terminal_soc:
        v_ms[horizon] = [0.0]
        v_ys[horizon] = [e_terminal]
    else:
        v_ms[horizon] = [0.0, 0.0]
        v_ys[horizon] = [e_min, e_max]

    # Backward Bellman pass in dual (marginal energy value) space
    for t in range(horizon - 1, -1, -1):
        if not has_flex:
            sm, sy = _stage_neg_de_fast(
                building.base_net_kw[t],
                target_kw[t],
                rho,
                dt_hours,
                p_ch_max,
                p_dis_max,
                eta_c,
                eta_d,
                deg,
            )
        else:
            ug, uu = _build_u_of_g_polyline(
                building.base_net_kw[t],
                target_kw[t],
                rho,
                dt_hours,
                p2p_half_dt,
                building.max_pv_curtailment_kw[t],
                building.pv_curtailment_cost_eur_per_kwh,
                building.max_load_curtailment_kw[t],
                building.load_curtailment_cost_eur_per_kwh,
                -p_dis_max,
                p_ch_max,
            )
            u_polys[t] = (ug, uu)
            sm, sy = _stage_neg_de_general(
                ug, uu, dt_hours, p_ch_max, p_dis_max, eta_c, eta_d, deg
            )

        stage_ms[t] = sm
        stage_ys[t] = sy
        um, uy = _add_polylines(v_ms[t + 1], v_ys[t + 1], sm, sy)
        sum_ms[t] = um
        sum_ys[t] = uy
        if t > 0:
            v_ms[t], v_ys[t] = _clamp_polyline(um, uy, e_min, e_max)
        else:
            v_ms[0], v_ys[0] = um, uy

    # Forward optimal trajectory recovery
    soc = [0.0] * (horizon + 1)
    soc[0] = e_init
    p_net = [0.0] * horizon
    p_ch = [0.0] * horizon
    p_dis = [0.0] * horizon
    p_curt = [0.0] * horizon
    p_shed = [0.0] * horizon

    diff_eta = (1.0 / eta_d) - eta_c
    mu_cross = (2.0 * deg / diff_eta) if diff_eta > _EPS else math.inf

    for t in range(horizon):
        mu = _invert_polyline(sum_ms[t], sum_ys[t], soc[t])
        a1, b1 = _eval_polyline_range(v_ms[t + 1], v_ys[t + 1], mu)
        a2, b2 = _eval_polyline_range(stage_ms[t], stage_ys[t], mu)
        lo_next = max(a1, soc[t] - b2)
        hi_next = min(b1, soc[t] - a2)
        step_lo = max(e_min, soc[t] - dt_hours * p_dis_max / eta_d)
        step_hi = min(e_max, soc[t] + dt_hours * eta_c * p_ch_max)
        if t == horizon - 1 and building.enforce_terminal_soc:
            e_next = max(step_lo, min(step_hi, e_terminal))
        else:
            e_next = max(step_lo, min(step_hi, 0.5 * (lo_next + hi_next)))
        soc[t + 1] = e_next

        de = e_next - soc[t]
        if de >= 0.0:
            pch0 = min(p_ch_max, de / (dt_hours * eta_c))
            pdis0 = 0.0
        else:
            pch0 = 0.0
            pdis0 = min(p_dis_max, -de * eta_d / dt_hours)

        if mu >= mu_cross - _POLY_MERGE_EPS and diff_eta > _EPS:
            w_max = min(eta_c * (p_ch_max - pch0), (p_dis_max - pdis0) / eta_d)
            if w_max > 0.0:
                u0 = pch0 - pdis0
                coeff_u = (1.0 / eta_c) - eta_d
                coeff_deg = dt_hours * deg * ((1.0 / eta_c) + eta_d)
                if not has_flex:
                    w_star = (
                        -(building.base_net_kw[t] + u0 - target_kw[t])
                        - coeff_deg / (rho * coeff_u)
                    ) / coeff_u
                    w = max(0.0, min(w_max, w_star))
                else:
                    # Target marginal slope g_target = -coeff_deg / coeff_u
                    ug_pair = u_polys[t]
                    assert ug_pair is not None
                    u_lo_w, u_hi_w = _eval_polyline_range(
                        ug_pair[0], ug_pair[1], -coeff_deg / coeff_u
                    )
                    u_star = 0.5 * (u_lo_w + u_hi_w)
                    w = max(0.0, min(w_max, (u_star - u0) / coeff_u))
                pch0 += w / eta_c
                pdis0 += w * eta_d

        p_ch[t] = pch0
        p_dis[t] = pdis0
        u_bess = pch0 - pdis0

        if not has_flex:
            p_net[t] = building.base_net_kw[t] + u_bess
        else:
            ug_pair = u_polys[t]
            assert ug_pair is not None
            pn, pc, ps = _recover_curtailment_from_u(
                u_bess,
                building.base_net_kw[t],
                target_kw[t],
                rho,
                dt_hours,
                p2p_half_dt,
                building.max_pv_curtailment_kw[t],
                building.pv_curtailment_cost_eur_per_kwh,
                building.max_load_curtailment_kw[t],
                building.load_curtailment_cost_eur_per_kwh,
                ug_pair[0],
                ug_pair[1],
            )
            p_net[t] = pn
            p_curt[t] = pc
            p_shed[t] = ps

    return _BuildingDispatch(
        net_power_kw=p_net,
        charge_kw=p_ch,
        discharge_kw=p_dis,
        pv_curtailment_kw=p_curt,
        load_curtailment_kw=p_shed,
        soc_kwh=soc,
    )


def _solve_uncoordinated_building(
    building: _BuildingSpec,
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    dt_hours: float,
) -> _BuildingDispatch:
    """Solve a single building's selfish individual LP ignoring the shared feeder.

    Uses the exact same dual-space Bellman DP at ``rho = 0`` (piecewise-linear
    staircase stage response) to obtain the exact global optimum for each
    independent building.
    """
    horizon = len(building.base_net_kw)
    p_ch_max = building.max_charge_kw
    p_dis_max = building.max_discharge_kw
    eta_c = building.eta_charge
    eta_d = building.eta_discharge
    deg = building.degradation_eur_per_kwh
    e_min = building.e_min_kwh
    e_max = building.e_max_kwh
    e_init = building.e_init_kwh
    e_lo_reach, e_hi_reach = _terminal_soc_reachable_bounds_kwh(
        building, horizon, dt_hours
    )
    e_terminal = max(e_lo_reach, min(e_hi_reach, building.e_terminal_kwh))

    def build_lp_u_poly(t: int) -> tuple[list[float], list[float]]:
        b_t = building.base_net_kw[t]
        c_imp_dt = import_prices[t] * dt_hours
        c_exp_dt = export_prices[t] * dt_hours
        max_c = building.max_pv_curtailment_kw[t]
        max_s = building.max_load_curtailment_kw[t]
        g_c = -building.pv_curtailment_cost_eur_per_kwh * dt_hours
        g_s = building.load_curtailment_cost_eur_per_kwh * dt_hours

        # Bounded range sufficient to cover all physical power values
        p_bound = abs(b_t) + p_ch_max + p_dis_max + max_c + max_s + 10.0
        # p(g) for c_imp*[p]_+ - c_exp*[-p]_+
        if abs(c_imp_dt - c_exp_dt) <= _EPS:
            pm = [c_exp_dt, c_imp_dt]
            py = [-p_bound, p_bound]
        else:
            pm = [c_exp_dt, c_exp_dt, c_imp_dt, c_imp_dt]
            py = [-p_bound, 0.0, 0.0, p_bound]

        if max_c > 0.0 and max_s > 0.0:
            if abs(g_c - g_s) <= _EPS:
                qm = [g_c, g_c]
                qy = [-max_c, max_s]
            else:
                qm = [g_c, g_c, g_s, g_s]
                qy = [-max_c, 0.0, 0.0, max_s]
        elif max_c > 0.0:
            qm = [g_c, g_c]
            qy = [-max_c, 0.0]
        elif max_s > 0.0:
            qm = [g_s, g_s]
            qy = [0.0, max_s]
        else:
            qm = [0.0]
            qy = [0.0]

        um, uy_raw = _add_polylines(pm, py, qm, qy)
        return um, [val - b_t for val in uy_raw]

    def recover_lp_curtailment(t: int, u_bess: float) -> tuple[float, float, float]:
        # Minimize dt * (c_imp*[p]_+ - c_exp*[-p]_+ + c_curt*pc + c_shed*ps)
        # over pc in [0, max_c], ps in [0, max_s], p = b_t + u_bess + pc - ps.
        base_p = building.base_net_kw[t] + u_bess
        max_c = building.max_pv_curtailment_kw[t]
        max_s = building.max_load_curtailment_kw[t]
        c_imp = import_prices[t]
        c_exp = export_prices[t]
        c_curt = building.pv_curtailment_cost_eur_per_kwh
        c_shed = building.load_curtailment_cost_eur_per_kwh

        # Evaluate exact convex piecewise-linear cost at all breakpoints of q = pc - ps
        candidates = [0.0, max_c, -max_s]
        q_zero = -base_p
        if -max_s <= q_zero <= max_c:
            candidates.append(q_zero)

        best_q = 0.0
        best_cost = math.inf
        for q in candidates:
            pc = q if q > 0.0 else 0.0
            ps = -q if q < 0.0 else 0.0
            p_val = base_p + q
            cost = (
                c_imp * max(p_val, 0.0)
                - c_exp * max(-p_val, 0.0)
                + c_curt * pc
                + c_shed * ps
            )
            if cost < best_cost - 1e-14 or (
                abs(cost - best_cost) <= 1e-14 and abs(q) < abs(best_q)
            ):
                best_cost = cost
                best_q = q

        p_curt = best_q if best_q > 0.0 else 0.0
        p_shed = -best_q if best_q < 0.0 else 0.0
        return base_p + p_curt - p_shed, p_curt, p_shed

    if not building.has_bess:
        p_net = [0.0] * horizon
        p_curt = [0.0] * horizon
        p_shed = [0.0] * horizon
        for t in range(horizon):
            pn, pc, ps = recover_lp_curtailment(t, 0.0)
            p_net[t] = pn
            p_curt[t] = pc
            p_shed[t] = ps
        zeros = [0.0] * horizon
        return _BuildingDispatch(
            net_power_kw=p_net,
            charge_kw=zeros,
            discharge_kw=zeros[:],
            pv_curtailment_kw=p_curt,
            load_curtailment_kw=p_shed,
            soc_kwh=[e_init] * (horizon + 1),
        )

    v_ms: list[list[float]] = [[] for _ in range(horizon + 1)]
    v_ys: list[list[float]] = [[] for _ in range(horizon + 1)]
    stage_ms: list[list[float]] = [[] for _ in range(horizon)]
    stage_ys: list[list[float]] = [[] for _ in range(horizon)]
    sum_ms: list[list[float]] = [[] for _ in range(horizon)]
    sum_ys: list[list[float]] = [[] for _ in range(horizon)]

    if building.enforce_terminal_soc:
        v_ms[horizon] = [0.0]
        v_ys[horizon] = [e_terminal]
    else:
        v_ms[horizon] = [0.0, 0.0]
        v_ys[horizon] = [e_min, e_max]

    for t in range(horizon - 1, -1, -1):
        ug, uu = build_lp_u_poly(t)
        sm, sy = _stage_neg_de_general(
            ug, uu, dt_hours, p_ch_max, p_dis_max, eta_c, eta_d, deg
        )
        stage_ms[t] = sm
        stage_ys[t] = sy
        um, uy = _add_polylines(v_ms[t + 1], v_ys[t + 1], sm, sy)
        sum_ms[t] = um
        sum_ys[t] = uy
        if t > 0:
            v_ms[t], v_ys[t] = _clamp_polyline(um, uy, e_min, e_max)
        else:
            v_ms[0], v_ys[0] = um, uy

    soc = [0.0] * (horizon + 1)
    soc[0] = e_init
    p_net = [0.0] * horizon
    p_ch = [0.0] * horizon
    p_dis = [0.0] * horizon
    p_curt = [0.0] * horizon
    p_shed = [0.0] * horizon

    diff_eta = (1.0 / eta_d) - eta_c

    for t in range(horizon):
        mu = _invert_polyline(sum_ms[t], sum_ys[t], soc[t])
        a1, b1 = _eval_polyline_range(v_ms[t + 1], v_ys[t + 1], mu)
        a2, b2 = _eval_polyline_range(stage_ms[t], stage_ys[t], mu)
        lo_next = max(a1, soc[t] - b2)
        hi_next = min(b1, soc[t] - a2)
        step_lo = max(e_min, soc[t] - dt_hours * p_dis_max / eta_d)
        step_hi = min(e_max, soc[t] + dt_hours * eta_c * p_ch_max)
        if t == horizon - 1 and building.enforce_terminal_soc:
            e_next = max(step_lo, min(step_hi, e_terminal))
        else:
            e_next = max(step_lo, min(step_hi, 0.5 * (lo_next + hi_next)))
        soc[t + 1] = e_next

        de = e_next - soc[t]
        if de >= 0.0:
            pch0 = min(p_ch_max, de / (dt_hours * eta_c))
            pdis0 = 0.0
        else:
            pch0 = 0.0
            pdis0 = min(p_dis_max, -de * eta_d / dt_hours)

        if diff_eta > _EPS:
            w_max = min(eta_c * (p_ch_max - pch0), (p_dis_max - pdis0) / eta_d)
            if w_max > 0.0:
                # Choose w in [0, w_max] minimizing LP stage cost for fixed de.
                # All interior piecewise-linear breakpoints occur where base_p(w)
                # hits 0, -max_pv_curtailment_kw[t], or +max_load_curtailment_kw[t].
                coeff_u = (1.0 / eta_c) - eta_d
                coeff_deg = deg * ((1.0 / eta_c) + eta_d)
                base_u0 = building.base_net_kw[t] + pch0 - pdis0
                w_cands = [0.0, w_max]
                for target_base_p in (
                    0.0,
                    -building.max_pv_curtailment_kw[t],
                    building.max_load_curtailment_kw[t],
                ):
                    w_cand = (target_base_p - base_u0) / coeff_u
                    if 0.0 < w_cand < w_max:
                        w_cands.append(w_cand)
                best_w = 0.0
                best_val = math.inf
                for w_val in w_cands:
                    u_try = (pch0 - pdis0) + coeff_u * w_val
                    pn_try, pc_try, ps_try = recover_lp_curtailment(t, u_try)
                    val = (
                        import_prices[t] * max(pn_try, 0.0)
                        - export_prices[t] * max(-pn_try, 0.0)
                        + building.pv_curtailment_cost_eur_per_kwh * pc_try
                        + building.load_curtailment_cost_eur_per_kwh * ps_try
                        + coeff_deg * w_val
                    )
                    if val < best_val - 1e-14 or (
                        abs(val - best_val) <= 1e-14 and w_val < best_w
                    ):
                        best_val = val
                        best_w = w_val
                pch0 += best_w / eta_c
                pdis0 += best_w * eta_d

        p_ch[t] = pch0
        p_dis[t] = pdis0
        pn, pc, ps = recover_lp_curtailment(t, pch0 - pdis0)
        p_net[t] = pn
        p_curt[t] = pc
        p_shed[t] = ps

    return _BuildingDispatch(
        net_power_kw=p_net,
        charge_kw=p_ch,
        discharge_kw=p_dis,
        pv_curtailment_kw=p_curt,
        load_curtailment_kw=p_shed,
        soc_kwh=soc,
    )


# ---------------------------------------------------------------------------
# Privacy-Preserving Community Coordinator z-Update (Boyd et al. 2011 §7.3)
# ---------------------------------------------------------------------------


def _prox_feeder_single_step(
    target_agg: float,
    gamma: float,
    dt_hours: float,
    c_imp_eff: float,
    c_exp_eff: float,
    p_imp_max: float,
    p_exp_max: float,
    overload_penalty: float | None,
    upper_cap: float,
) -> float:
    """Exact closed-form prox for aggregate feeder tariff + box / soft cap."""
    inv_gamma_dt = dt_hours / gamma
    if overload_penalty is None:
        cap_hi = min(p_imp_max, upper_cap)
        z_imp = target_agg - inv_gamma_dt * c_imp_eff
        if z_imp > 0.0:
            return min(z_imp, cap_hi)
        z_exp = target_agg - inv_gamma_dt * c_exp_eff
        if z_exp < 0.0:
            return max(z_exp, -p_exp_max)
        return 0.0

    # Soft feeder cap: 4-piece convex piecewise-linear tariff + overload penalty
    z_ov_imp = target_agg - inv_gamma_dt * (c_imp_eff + overload_penalty)
    if z_ov_imp > p_imp_max:
        return min(z_ov_imp, upper_cap)
    z_imp = target_agg - inv_gamma_dt * c_imp_eff
    if z_imp > p_imp_max:
        return min(p_imp_max, upper_cap)
    if z_imp > 0.0:
        return min(z_imp, upper_cap)
    z_exp = target_agg - inv_gamma_dt * c_exp_eff
    if z_exp >= 0.0:
        return 0.0
    if z_exp >= -p_exp_max:
        return z_exp
    z_ov_exp = target_agg - inv_gamma_dt * (c_exp_eff - overload_penalty)
    if z_ov_exp >= -p_exp_max:
        return -p_exp_max
    return z_ov_exp


def _coordinator_z_update(
    building_net_powers: Sequence[Sequence[float]],
    z_m_prev: Sequence[Sequence[float]],
    u_prev: Sequence[float],
    *,
    rho: float,
    over_relaxation: float,
    dt_hours: float,
    import_prices_eff: Sequence[float],
    export_prices_eff: Sequence[float],
    feeder_import_limit_kw: float,
    feeder_export_limit_kw: float,
    peak_demand_charge_eur_per_kw: float,
    overload_penalty_eur_per_kwh: float | None,
) -> tuple[list[list[float]], list[float], list[float], list[float]]:
    """Privacy-preserving community coordinator update (Boyd et al. 2011 §7.3).

    Receives ONLY each building's net power vector ``building_net_powers[m]``
    (never private demand, PV, BESS state, or curtailment). Returns
    ``(z_m_new, z_bar_new, u_new, p_bar)``.
    """
    m_count = len(building_net_powers)
    horizon = len(u_prev)
    inv_m = 1.0 / m_count
    gamma = rho * inv_m
    one_minus_alpha = 1.0 - over_relaxation

    p_bar = [
        math.fsum(building_net_powers[m][t] for m in range(m_count)) * inv_m
        for t in range(horizon)
    ]
    p_hat: list[list[float]] = [
        [
            over_relaxation * building_net_powers[m][t]
            + one_minus_alpha * z_m_prev[m][t]
            for t in range(horizon)
        ]
        for m in range(m_count)
    ]
    p_hat_bar = [
        math.fsum(p_hat[m][t] for m in range(m_count)) * inv_m for t in range(horizon)
    ]

    targets_agg = [m_count * (p_hat_bar[t] + u_prev[t]) for t in range(horizon)]

    # Uncapped-by-peak aggregate feeder projection
    z_agg = [
        _prox_feeder_single_step(
            targets_agg[t],
            gamma,
            dt_hours,
            import_prices_eff[t],
            export_prices_eff[t],
            feeder_import_limit_kw,
            feeder_export_limit_kw,
            overload_penalty_eur_per_kwh,
            math.inf,
        )
        for t in range(horizon)
    ]

    # Exact epigraph water-filling when peak feeder demand charge > 0
    if peak_demand_charge_eur_per_kw > 0.0:
        if overload_penalty_eur_per_kwh is None:
            # For s in [0, feeder_import_limit_kw], Z_t <= s <= feeder_import_limit_kw,
            # so active timesteps use unclamped z_imp = A_t - (dt / gamma) * c_imp_eff.
            inv_gamma_dt = dt_hours / gamma
            unclamped_pos = [
                targets_agg[t] - inv_gamma_dt * import_prices_eff[t]
                for t in range(horizon)
            ]
            pos_vals = sorted((val for val in unclamped_pos if val > 0.0), reverse=True)
            if pos_vals:
                budget = peak_demand_charge_eur_per_kw / gamma
                prefix_sum = 0.0
                s_star = 0.0
                for idx, val in enumerate(pos_vals):
                    prefix_sum = math.fsum((prefix_sum, val))
                    count = idx + 1
                    candidate = (prefix_sum - budget) / count
                    next_val = pos_vals[idx + 1] if idx + 1 < len(pos_vals) else 0.0
                    if candidate >= next_val:
                        s_star = max(0.0, candidate)
                        break
                s_star = min(feeder_import_limit_kw, s_star)
                z_agg = [min(val, s_star) if val > s_star else val for val in z_agg]
        else:
            max_pos = max(0.0, max(z_agg))
            if max_pos > 0.0:
                # Exact convex 1D bisection on s in [0, max_pos] for soft cap + peak
                ov_pen = overload_penalty_eur_per_kwh

                def neg_slope_at(s_val: float) -> float:
                    terms: list[float] = []
                    for t in range(horizon):
                        if z_agg[t] <= s_val:
                            continue
                        slope_grid = dt_hours * (
                            import_prices_eff[t]
                            + (ov_pen if s_val > feeder_import_limit_kw else 0.0)
                        )
                        neg_d = gamma * (targets_agg[t] - s_val) - slope_grid
                        if neg_d > 0.0:
                            terms.append(neg_d)
                    return math.fsum(terms)

                if neg_slope_at(0.0) <= peak_demand_charge_eur_per_kw:
                    s_star = 0.0
                else:
                    lo_s = 0.0
                    hi_s = max_pos
                    for _ in range(64):
                        mid_s = 0.5 * (lo_s + hi_s)
                        if neg_slope_at(mid_s) > peak_demand_charge_eur_per_kw:
                            lo_s = mid_s
                        else:
                            hi_s = mid_s
                    s_star = 0.5 * (lo_s + hi_s)
                z_agg = [min(val, s_star) if val > s_star else val for val in z_agg]

    z_bar_new = [val * inv_m for val in z_agg]
    z_m_new: list[list[float]] = [
        [p_hat[m][t] + (z_bar_new[t] - p_hat_bar[t]) for t in range(horizon)]
        for m in range(m_count)
    ]
    u_new = [u_prev[t] + p_hat_bar[t] - z_bar_new[t] for t in range(horizon)]
    return z_m_new, z_bar_new, u_new, p_bar


# ---------------------------------------------------------------------------
# Metrics, conservation, and shadow-price reporting
# ---------------------------------------------------------------------------


def _evaluate_community_metrics(
    spec: _ProblemSpec,
    dispatches: Sequence[_BuildingDispatch],
    *,
    z_bar: Sequence[float],
    u_dual: Sequence[float],
    final_rho: float,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Compute exact community KPIs, building reports, and conservation residuals."""
    m_count = len(spec.buildings)
    horizon = spec.horizon
    dt = spec.dt_hours

    net_power_kw = [
        math.fsum(dispatches[m].net_power_kw[t] for m in range(m_count))
        for t in range(horizon)
    ]
    z_consensus_kw = [m_count * z_bar[t] for t in range(horizon)]
    grid_import_kw = [max(val, 0.0) for val in net_power_kw]
    grid_export_kw = [max(-val, 0.0) for val in net_power_kw]
    p2p_shared_kw = [
        0.5
        * max(
            0.0,
            math.fsum(abs(dispatches[m].net_power_kw[t]) for m in range(m_count))
            - abs(net_power_kw[t]),
        )
        for t in range(horizon)
    ]

    # Community marginal clearing price and feeder congestion shadow price
    community_price = [(final_rho / dt) * u_dual[t] for t in range(horizon)]
    half_p2p = 0.5 * spec.p2p_sharing_fee_eur_per_kwh
    lambda_feeder: list[float] = []
    for t in range(horizon):
        c_imp_eff = spec.import_price_eur_per_kwh[t] - half_p2p
        c_exp_eff = spec.export_price_eur_per_kwh[t] + half_p2p
        pi_t = community_price[t]
        if pi_t > c_imp_eff + _DUAL_NOISE_EPS:
            lam = pi_t - c_imp_eff
        elif pi_t < c_exp_eff - _DUAL_NOISE_EPS:
            lam = pi_t - c_exp_eff
        else:
            lam = 0.0
        lambda_feeder.append(lam)

    imp_ov_kw = [
        max(0.0, net_power_kw[t] - spec.feeder_import_limit_kw) for t in range(horizon)
    ]
    exp_ov_kw = [
        max(0.0, -net_power_kw[t] - spec.feeder_export_limit_kw) for t in range(horizon)
    ]
    max_imp_ov = max(imp_ov_kw)
    max_exp_ov = max(exp_ov_kw)
    max_viol = max(max_imp_ov, max_exp_ov)
    total_ov_kwh = dt * math.fsum(imp_ov_kw[t] + exp_ov_kw[t] for t in range(horizon))
    overload_steps = 0
    for t in range(horizon):
        if max(imp_ov_kw[t], exp_ov_kw[t]) > spec.feeder_tol_kw:
            overload_steps += 1

    peak_import_kw = max(grid_import_kw)
    peak_export_kw = max(grid_export_kw)
    total_imp_kwh = dt * math.fsum(grid_import_kw)
    total_exp_kwh = dt * math.fsum(grid_export_kw)
    total_p2p_kwh = dt * math.fsum(p2p_shared_kw)

    energy_cost_eur = dt * math.fsum(
        spec.import_price_eur_per_kwh[t] * grid_import_kw[t]
        - spec.export_price_eur_per_kwh[t] * grid_export_kw[t]
        for t in range(horizon)
    )
    p2p_fee_eur = spec.p2p_sharing_fee_eur_per_kwh * total_p2p_kwh
    peak_charge_eur = spec.peak_demand_charge_eur_per_kw * peak_import_kw
    overload_penalty_eur = (
        0.0
        if spec.overload_penalty_eur_per_kwh is None
        else spec.overload_penalty_eur_per_kwh * total_ov_kwh
    )

    building_reports: list[dict[str, Any]] = []
    deg_cost_terms: list[float] = []
    curt_cost_terms: list[float] = []
    b_kirchhoff_max = 0.0
    soc_err_max = 0.0

    demand_terms: list[float] = []
    pv_terms: list[float] = []
    pv_curt_terms: list[float] = []
    load_curt_terms: list[float] = []
    bess_ch_terms: list[float] = []
    bess_dis_terms: list[float] = []
    bess_loss_terms: list[float] = []
    bess_dsoc_terms: list[float] = []

    for m, bld in enumerate(spec.buildings):
        disp = dispatches[m]
        deg_eur = (
            dt
            * bld.degradation_eur_per_kwh
            * math.fsum(
                disp.charge_kw[t] + disp.discharge_kw[t] for t in range(horizon)
            )
        )
        curt_eur = dt * math.fsum(
            bld.pv_curtailment_cost_eur_per_kwh * disp.pv_curtailment_kw[t]
            + bld.load_curtailment_cost_eur_per_kwh * disp.load_curtailment_kw[t]
            for t in range(horizon)
        )
        settlement_eur = (
            dt
            * math.fsum(
                community_price[t] * disp.net_power_kw[t] for t in range(horizon)
            )
            + deg_eur
            + curt_eur
        )
        deg_cost_terms.append(deg_eur)
        curt_cost_terms.append(curt_eur)

        k_err_m = 0.0
        s_err_m = 0.0
        for t in range(horizon):
            rhs_p = (
                bld.demand_kw[t]
                - disp.load_curtailment_kw[t]
                - (bld.pv_kw[t] - disp.pv_curtailment_kw[t])
                + disp.charge_kw[t]
                - disp.discharge_kw[t]
            )
            k_err = abs(disp.net_power_kw[t] - rhs_p)
            if k_err > k_err_m:
                k_err_m = k_err
            rhs_e = disp.soc_kwh[t] + dt * (
                bld.eta_charge * disp.charge_kw[t]
                - disp.discharge_kw[t] / bld.eta_discharge
            )
            s_err = abs(disp.soc_kwh[t + 1] - rhs_e)
            if s_err > s_err_m:
                s_err_m = s_err

        if k_err_m > b_kirchhoff_max:
            b_kirchhoff_max = k_err_m
        if s_err_m > soc_err_max:
            soc_err_max = s_err_m

        soc_frac = (
            [val / bld.capacity_kwh for val in disp.soc_kwh]
            if bld.capacity_kwh > 0.0
            else [0.0] * (horizon + 1)
        )

        building_reports.append(
            {
                "building_id": bld.building_id,
                "net_power_kw": list(disp.net_power_kw),
                "charge_kw": list(disp.charge_kw),
                "discharge_kw": list(disp.discharge_kw),
                "pv_curtailment_kw": list(disp.pv_curtailment_kw),
                "load_curtailment_kw": list(disp.load_curtailment_kw),
                "soc_kwh": list(disp.soc_kwh),
                "soc_fraction": soc_frac,
                "degradation_cost_eur": deg_eur,
                "curtailment_cost_eur": curt_eur,
                "settlement_cost_eur": settlement_eur,
                "kirchhoff_max_error_kw": k_err_m,
                "soc_max_error_kwh": s_err_m,
            }
        )

        ch_kwh = dt * math.fsum(disp.charge_kw)
        dis_kwh = dt * math.fsum(disp.discharge_kw)
        dsoc_kwh = disp.soc_kwh[-1] - disp.soc_kwh[0]
        loss_kwh = dt * math.fsum(
            (1.0 - bld.eta_charge) * disp.charge_kw[t]
            + ((1.0 / bld.eta_discharge) - 1.0) * disp.discharge_kw[t]
            for t in range(horizon)
        )
        demand_terms.append(dt * math.fsum(bld.demand_kw))
        pv_terms.append(dt * math.fsum(bld.pv_kw))
        pv_curt_terms.append(dt * math.fsum(disp.pv_curtailment_kw))
        load_curt_terms.append(dt * math.fsum(disp.load_curtailment_kw))
        bess_ch_terms.append(ch_kwh)
        bess_dis_terms.append(dis_kwh)
        bess_loss_terms.append(loss_kwh)
        bess_dsoc_terms.append(dsoc_kwh)

    degradation_cost_eur = math.fsum(deg_cost_terms)
    curtailment_cost_eur = math.fsum(curt_cost_terms)
    total_cost_eur = math.fsum(
        (
            energy_cost_eur,
            p2p_fee_eur,
            peak_charge_eur,
            overload_penalty_eur,
            degradation_cost_eur,
            curtailment_cost_eur,
        )
    )

    comm_kirchhoff_max = 0.0
    for t in range(horizon):
        c_err = abs(
            (grid_import_kw[t] - grid_export_kw[t])
            - math.fsum(dispatches[m].net_power_kw[t] for m in range(m_count))
        )
        if c_err > comm_kirchhoff_max:
            comm_kirchhoff_max = c_err

    tot_demand_kwh = math.fsum(demand_terms)
    tot_pv_kwh = math.fsum(pv_terms)
    tot_pv_curt_kwh = math.fsum(pv_curt_terms)
    tot_load_curt_kwh = math.fsum(load_curt_terms)
    tot_bess_ch_kwh = math.fsum(bess_ch_terms)
    tot_bess_dis_kwh = math.fsum(bess_dis_terms)
    tot_bess_loss_kwh = math.fsum(bess_loss_terms)
    tot_bess_dsoc_kwh = math.fsum(bess_dsoc_terms)

    # Global energy conservation:
    # grid_import + pv - pv_curt = demand - load_curt + grid_export + delta_soc + bess_losses
    supply_kwh = math.fsum((total_imp_kwh, tot_pv_kwh, -tot_pv_curt_kwh))
    sink_kwh = math.fsum(
        (
            tot_demand_kwh,
            -tot_load_curt_kwh,
            total_exp_kwh,
            tot_bess_dsoc_kwh,
            tot_bess_loss_kwh,
        )
    )
    global_balance_err = abs(supply_kwh - sink_kwh)

    community_dict: dict[str, Any] = {
        "net_power_kw": net_power_kw,
        "z_consensus_kw": z_consensus_kw,
        "grid_import_kw": grid_import_kw,
        "grid_export_kw": grid_export_kw,
        "p2p_shared_kw": p2p_shared_kw,
        "community_price_eur_per_kwh": community_price,
        "lambda_feeder_eur_per_kwh": lambda_feeder,
        "scaled_dual_u": list(u_dual),
        "feeder_import_overload_kw": imp_ov_kw,
        "feeder_export_overload_kw": exp_ov_kw,
        "max_import_overload_kw": max_imp_ov,
        "max_export_overload_kw": max_exp_ov,
        "max_feeder_violation_kw": max_viol,
        "total_overload_kwh": total_ov_kwh,
        "overload_timesteps": overload_steps,
        "peak_import_kw": peak_import_kw,
        "peak_export_kw": peak_export_kw,
        "total_grid_import_kwh": total_imp_kwh,
        "total_grid_export_kwh": total_exp_kwh,
        "total_p2p_shared_kwh": total_p2p_kwh,
        "energy_cost_eur": energy_cost_eur,
        "p2p_fee_eur": p2p_fee_eur,
        "peak_demand_charge_eur": peak_charge_eur,
        "overload_penalty_eur": overload_penalty_eur,
        "degradation_cost_eur": degradation_cost_eur,
        "curtailment_cost_eur": curtailment_cost_eur,
        "total_cost_eur": total_cost_eur,
    }

    conservation_dict: dict[str, Any] = {
        "community_kirchhoff_max_error_kw": comm_kirchhoff_max,
        "building_kirchhoff_max_error_kw": b_kirchhoff_max,
        "soc_conservation_max_error_kwh": soc_err_max,
        "total_demand_kwh": tot_demand_kwh,
        "total_pv_kwh": tot_pv_kwh,
        "total_pv_curtailed_kwh": tot_pv_curt_kwh,
        "total_load_curtailed_kwh": tot_load_curt_kwh,
        "total_bess_charge_kwh": tot_bess_ch_kwh,
        "total_bess_discharge_kwh": tot_bess_dis_kwh,
        "total_bess_losses_kwh": tot_bess_loss_kwh,
        "total_bess_delta_soc_kwh": tot_bess_dsoc_kwh,
        "global_energy_balance_error_kwh": global_balance_err,
    }

    return community_dict, building_reports, conservation_dict


# ---------------------------------------------------------------------------
# Public Entry Points
# ---------------------------------------------------------------------------


def solve_admm_lec_coordination(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Solve privacy-preserving multi-building LEC dispatch via Sharing ADMM.

    Args:
        payload: Input dictionary with community tariffs, shared feeder
            transformer limits, building specifications, and optional ADMM
            tuning parameters. Caller payload is never mutated.

    Returns:
        Dictionary with convergence diagnostics, community aggregate dispatch,
        feeder congestion shadow prices, per-building private dispatches,
        energy conservation residuals, and privacy audit metadata.
    """
    spec = _parse_problem(payload)
    m_count = len(spec.buildings)
    horizon = spec.horizon
    dt = spec.dt_hours

    half_p2p = 0.5 * spec.p2p_sharing_fee_eur_per_kwh
    import_eff = tuple(p - half_p2p for p in spec.import_price_eur_per_kwh)
    export_eff = tuple(p + half_p2p for p in spec.export_price_eur_per_kwh)

    # Auto-scale initial rho when not explicitly provided
    if spec.rho is not None:
        rho = spec.rho
    else:
        price_scale = max(
            0.05,
            math.fsum(abs(p) for p in spec.import_price_eur_per_kwh) / horizon,
        )
        agg_base_abs = math.fsum(
            abs(math.fsum(b.base_net_kw[t] for b in spec.buildings))
            for t in range(horizon)
        )
        power_scale = max(1.0, agg_base_abs / (m_count * horizon))
        rho = max(0.02, min(1.0, 0.5 * m_count * price_scale * dt / power_scale))

    # Initialize consensus copies z_m and scaled dual u
    z_m: list[list[float]] = [list(b.base_net_kw) for b in spec.buildings]
    if spec.initial_z_bar is not None:
        base_bar = [
            math.fsum(z_m[m][t] for m in range(m_count)) / m_count
            for t in range(horizon)
        ]
        for m in range(m_count):
            for t in range(horizon):
                z_m[m][t] += spec.initial_z_bar[t] - base_bar[t]
        z_bar = list(spec.initial_z_bar)
    else:
        z_bar = [
            math.fsum(z_m[m][t] for m in range(m_count)) / m_count
            for t in range(horizon)
        ]

    if spec.initial_dual_u is not None:
        u = list(spec.initial_dual_u)
    else:
        u = [0.5 * (import_eff[t] + export_eff[t]) * dt / rho for t in range(horizon)]

    sqrt_mt = math.sqrt(m_count * horizon)
    primal_hist: list[float] = []
    dual_hist: list[float] = []
    rho_hist: list[float] = []

    dispatches: list[_BuildingDispatch] = []
    converged = False
    terminal_soc_infeasible = any(
        _is_terminal_soc_unreachable(bld, horizon, dt) for bld in spec.buildings
    )
    infeasible_detected = terminal_soc_infeasible
    iterations = 0
    r_norm = 0.0
    s_norm = 0.0
    r_agg = 0.0
    s_agg = 0.0

    # Stagnation tracker for strict hard-cap primal infeasibility detection
    stagnant_infeasible_steps = 0
    prev_r_norm = math.inf
    prev_u_norm = 0.0

    for it in range(1, spec.max_iter + 1):
        iterations = it

        # Step 1 (Parallel & PRIVATE): Each building solves its own proximal QP
        dispatches = []
        building_net_powers: list[list[float]] = []
        for m, bld in enumerate(spec.buildings):
            z_row = z_m[m]
            target_kw = [z_row[t] - u[t] for t in range(horizon)]
            disp = _solve_building_subproblem(
                bld,
                target_kw,
                rho,
                dt,
                spec.p2p_sharing_fee_eur_per_kwh,
            )
            dispatches.append(disp)
            # Only the net meter power profile leaves building m!
            building_net_powers.append(disp.net_power_kw)

        # Step 2 (Coordinator): Receives ONLY building_net_powers
        z_m_new, z_bar_new, u_new, p_bar = _coordinator_z_update(
            building_net_powers,
            z_m,
            u,
            rho=rho,
            over_relaxation=spec.over_relaxation,
            dt_hours=dt,
            import_prices_eff=import_eff,
            export_prices_eff=export_eff,
            feeder_import_limit_kw=spec.feeder_import_limit_kw,
            feeder_export_limit_kw=spec.feeder_export_limit_kw,
            peak_demand_charge_eur_per_kw=spec.peak_demand_charge_eur_per_kw,
            overload_penalty_eur_per_kwh=spec.overload_penalty_eur_per_kwh,
        )

        # Exact primal & dual residuals (full M x T and aggregate Boyd §7.3 norms)
        r_terms: list[float] = []
        s_terms: list[float] = []
        p_terms: list[float] = []
        z_terms: list[float] = []
        for m in range(m_count):
            pm = building_net_powers[m]
            zm_old = z_m[m]
            zm_cur = z_m_new[m]
            for t in range(horizon):
                dr = pm[t] - zm_cur[t]
                ds = zm_cur[t] - zm_old[t]
                r_terms.append(dr * dr)
                s_terms.append(ds * ds)
                p_terms.append(pm[t] * pm[t])
                z_terms.append(zm_cur[t] * zm_cur[t])

        r_norm = math.sqrt(math.fsum(r_terms))
        s_norm = rho * math.sqrt(math.fsum(s_terms))
        r_agg = math.sqrt(
            m_count * math.fsum((p_bar[t] - z_bar_new[t]) ** 2 for t in range(horizon))
        )
        s_agg = rho * math.sqrt(
            m_count * math.fsum((z_bar_new[t] - z_bar[t]) ** 2 for t in range(horizon))
        )

        primal_hist.append(r_norm)
        dual_hist.append(s_norm)
        rho_hist.append(rho)

        z_m = z_m_new
        z_bar = z_bar_new
        u = u_new

        p_norm = math.sqrt(math.fsum(p_terms))
        z_norm = math.sqrt(math.fsum(z_terms))
        u_scaled_norm = rho * math.sqrt(m_count * math.fsum(val * val for val in u))

        eps_pri = sqrt_mt * spec.abs_tol + spec.rel_tol * max(p_norm, z_norm)
        eps_dual = sqrt_mt * spec.abs_tol + spec.rel_tol * u_scaled_norm

        max_step_viol = 0.0
        if spec.overload_penalty_eur_per_kwh is None:
            for t in range(horizon):
                agg_t = m_count * p_bar[t]
                viol_t = max(
                    0.0,
                    agg_t - spec.feeder_import_limit_kw,
                    -agg_t - spec.feeder_export_limit_kw,
                )
                if viol_t > max_step_viol:
                    max_step_viol = viol_t

        if (
            r_norm <= eps_pri
            and s_norm <= eps_dual
            and max_step_viol <= spec.feeder_tol_kw
        ):
            if not terminal_soc_infeasible:
                converged = True
            break

        # Hard-cap primal infeasibility certificate check (privacy-preserving)
        if spec.overload_penalty_eur_per_kwh is None and it >= 60:
            if (
                max_step_viol > max(1e-4, 10.0 * spec.feeder_tol_kw)
                and s_norm <= 1e-5 * max(1.0, rho * r_norm)
                and abs(r_norm - prev_r_norm) <= 1e-5 * max(1.0, r_norm)
                and u_scaled_norm > prev_u_norm
            ):
                stagnant_infeasible_steps += 1
                if stagnant_infeasible_steps >= 25:
                    infeasible_detected = True
                    break
            else:
                stagnant_infeasible_steps = 0
        prev_r_norm = r_norm
        prev_u_norm = u_scaled_norm

        # Boyd et al. (2011) Section 3.4.1 adaptive rho residual balancing,
        # normalized by primal/dual tolerance scales. Adapt periodically during
        # the warm-up phase and freeze rho afterwards to guarantee Lyapunov
        # convergence without parametric oscillation (He et al. 2000; Boyd §3.4.1).
        if spec.adaptive_rho and it % 10 == 0 and it <= 200:
            r_ratio = r_norm / max(eps_pri, 1e-12)
            s_ratio = s_norm / max(eps_dual, 1e-12)
            if r_ratio > spec.mu_balance * s_ratio and rho < _RHO_MAX:
                rho_next = min(_RHO_MAX, rho * spec.tau_incr)
                scale = rho_next / rho
                rho = rho_next
                u = [val / scale for val in u]
            elif s_ratio > spec.mu_balance * r_ratio and rho > _RHO_MIN:
                rho_next = max(_RHO_MIN, rho / spec.tau_decr)
                scale = rho_next / rho
                rho = rho_next
                u = [val / scale for val in u]

    community, building_reports, conservation = _evaluate_community_metrics(
        spec,
        dispatches,
        z_bar=z_bar,
        u_dual=u,
        final_rho=rho,
    )

    hard_cap_ok = (
        spec.overload_penalty_eur_per_kwh is not None
        or community["max_feeder_violation_kw"] <= spec.feeder_tol_kw
    )
    feasible = (not infeasible_detected) and hard_cap_ok

    if infeasible_detected:
        status = "infeasible"
    elif converged:
        status = "optimal"
    else:
        status = "max_iter_reached"

    return {
        "status": status,
        "converged": converged,
        "feasible": feasible,
        "iterations": iterations,
        "final_rho": rho,
        "primal_residual": r_norm,
        "dual_residual": s_norm,
        "aggregate_primal_residual": r_agg,
        "aggregate_dual_residual": s_agg,
        "primal_residual_history": primal_hist,
        "dual_residual_history": dual_hist,
        "rho_history": rho_hist,
        "community": community,
        "buildings": building_reports,
        "conservation": conservation,
        "privacy": {
            "coordinator_received_fields": ["net_power_kw"],
            "private_fields_withheld": [
                "demand_kw",
                "pv_kw",
                "bess",
                "soc_kwh",
                "charge_kw",
                "discharge_kw",
                "pv_curtailment_kw",
                "load_curtailment_kw",
            ],
            "messages_exchanged": 2 * m_count * iterations,
        },
    }


def calculate_admm_lec_coordination(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compare uncoordinated selfish dispatch against ADMM LEC coordination.

    Runs each building's independent selfish BESS/flexibility optimization
    (ignoring the shared feeder transformer cap and other buildings), then runs
    privacy-preserving Sharing ADMM coordination, and reports exact baseline
    deltas including transformer overload elimination and LEC cost savings.

    Args:
        payload: Same input dictionary accepted by ``solve_admm_lec_coordination``.

    Returns:
        Dictionary with ``coordinated``, ``uncoordinated``, and
        ``baseline_comparison`` sections.
    """
    spec = _parse_problem(payload)
    dt = spec.dt_hours
    horizon = spec.horizon

    # 1. Exact uncoordinated selfish baseline (each building optimizes alone)
    unc_dispatches = [
        _solve_uncoordinated_building(
            bld,
            spec.import_price_eur_per_kwh,
            spec.export_price_eur_per_kwh,
            dt,
        )
        for bld in spec.buildings
    ]
    unc_z_bar = [
        math.fsum(disp.net_power_kw[t] for disp in unc_dispatches) / len(spec.buildings)
        for t in range(horizon)
    ]
    unc_community, unc_buildings, unc_conservation = _evaluate_community_metrics(
        spec,
        unc_dispatches,
        z_bar=unc_z_bar,
        u_dual=[0.0] * horizon,
        final_rho=1.0,
    )

    # Individual-metered cost (sum of standalone building bills without LEC netting)
    indiv_cost_terms: list[float] = []
    for m, bld in enumerate(spec.buildings):
        disp = unc_dispatches[m]
        energy_m = dt * math.fsum(
            spec.import_price_eur_per_kwh[t] * max(disp.net_power_kw[t], 0.0)
            - spec.export_price_eur_per_kwh[t] * max(-disp.net_power_kw[t], 0.0)
            for t in range(horizon)
        )
        indiv_cost_terms.append(energy_m)
        indiv_cost_terms.append(unc_buildings[m]["degradation_cost_eur"])
        indiv_cost_terms.append(unc_buildings[m]["curtailment_cost_eur"])
    uncoordinated_individual_cost_eur = math.fsum(indiv_cost_terms)
    uncoordinated_community_cost_eur = math.fsum(
        (
            unc_community["energy_cost_eur"],
            unc_community["p2p_fee_eur"],
            unc_community["peak_demand_charge_eur"],
            unc_community["degradation_cost_eur"],
            unc_community["curtailment_cost_eur"],
        )
    )

    # 2. ADMM coordinated dispatch
    coordinated = solve_admm_lec_coordination(payload)
    coord_comm = coordinated["community"]

    unc_max_viol = float(unc_community["max_feeder_violation_kw"])
    coord_max_viol = float(coord_comm["max_feeder_violation_kw"])
    unc_ov_kwh = float(unc_community["total_overload_kwh"])
    coord_ov_kwh = float(coord_comm["total_overload_kwh"])

    return {
        "coordinated": coordinated,
        "uncoordinated": {
            "community": unc_community,
            "buildings": unc_buildings,
            "conservation": unc_conservation,
            "individual_total_cost_eur": uncoordinated_individual_cost_eur,
            "community_metered_cost_eur": uncoordinated_community_cost_eur,
        },
        "baseline_comparison": {
            "uncoordinated_max_feeder_violation_kw": unc_max_viol,
            "coordinated_max_feeder_violation_kw": coord_max_viol,
            "feeder_violation_reduction_kw": unc_max_viol - coord_max_viol,
            "uncoordinated_total_overload_kwh": unc_ov_kwh,
            "coordinated_total_overload_kwh": coord_ov_kwh,
            "overload_energy_eliminated_kwh": unc_ov_kwh - coord_ov_kwh,
            "uncoordinated_overload_timesteps": int(
                unc_community["overload_timesteps"]
            ),
            "coordinated_overload_timesteps": int(coord_comm["overload_timesteps"]),
            "overloads_eliminated": bool(
                coordinated["feasible"] and coord_max_viol <= spec.feeder_tol_kw
            ),
            "uncoordinated_individual_cost_eur": uncoordinated_individual_cost_eur,
            "uncoordinated_community_cost_eur": uncoordinated_community_cost_eur,
            "coordinated_total_cost_eur": float(coord_comm["total_cost_eur"]),
            "cost_delta_vs_uncoordinated_community_eur": (
                float(coord_comm["total_cost_eur"]) - uncoordinated_community_cost_eur
            ),
            "cost_savings_vs_individual_eur": (
                uncoordinated_individual_cost_eur - float(coord_comm["total_cost_eur"])
            ),
            "peak_import_reduction_kw": (
                float(unc_community["peak_import_kw"])
                - float(coord_comm["peak_import_kw"])
            ),
            "p2p_shared_increase_kwh": (
                float(coord_comm["total_p2p_shared_kwh"])
                - float(unc_community["total_p2p_shared_kwh"])
            ),
        },
    }


def solve_rolling_admm_lec(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Run rolling-window / multi-block ADMM LEC coordination over long horizons.

    Designed for multi-day and full-year (8,760h) LEC simulations: partitions
    the horizon into sequential windows of ``window_steps`` (with optional
    ``lookahead_steps`` receding lookahead), chains each building's exact
    terminal SoC into the next window without drift, and aggregates exact
    full-horizon energy conservation and feeder compliance metrics.

    Args:
        payload: Same input dictionary as ``solve_admm_lec_coordination``, plus
            optional ``window_steps`` (default 24), ``lookahead_steps``
            (default 0), and ``warm_start_dual`` (default True).

    Returns:
        Dictionary with stitched full-horizon ``community``, ``buildings``,
        ``conservation``, and rolling ``windows`` diagnostics.
    """
    spec = _parse_problem(payload)
    window_steps = _require_int(
        payload.get("window_steps", 24), "window_steps", min_value=1
    )
    lookahead_steps = _require_int(
        payload.get("lookahead_steps", 0), "lookahead_steps", min_value=0
    )
    warm_start_dual = _require_bool(
        payload.get("warm_start_dual", True), "warm_start_dual"
    )

    horizon = spec.horizon
    m_count = len(spec.buildings)

    current_soc_frac = [bld.soc_init for bld in spec.buildings]
    prev_dual_u: list[float] | None = None

    stitched_dispatches = [
        _BuildingDispatch(
            net_power_kw=[],
            charge_kw=[],
            discharge_kw=[],
            pv_curtailment_kw=[],
            load_curtailment_kw=[],
            soc_kwh=[bld.e_init_kwh],
        )
        for bld in spec.buildings
    ]
    stitched_z_bar: list[float] = []
    stitched_u: list[float] = []
    stitched_community_price: list[float] = []
    stitched_lambda_feeder: list[float] = []

    window_summaries: list[dict[str, Any]] = []
    total_iterations = 0
    max_window_iterations = 0
    all_converged = True
    all_feasible = True

    start = 0
    while start < horizon:
        commit_end = min(horizon, start + window_steps)
        solve_end = min(horizon, commit_end + lookahead_steps)
        commit_len = commit_end - start
        solve_len = solve_end - start

        win_buildings: list[dict[str, Any]] = []
        for m, bld in enumerate(spec.buildings):
            # Terminal SoC applies on windows reaching the full horizon end
            # (targeting the original bld.soc_terminal, defaulting to bld.soc_init),
            # or on every window when lookahead_steps == 0 (cyclic per window).
            enforce_term = bld.enforce_terminal_soc and (
                lookahead_steps == 0 or solve_end == horizon
            )
            target_soc_term = bld.soc_terminal if solve_end == horizon else bld.soc_init
            win_b: dict[str, Any] = {
                "building_id": bld.building_id,
                "demand_kw": list(bld.demand_kw[start:solve_end]),
                "pv_kw": list(bld.pv_kw[start:solve_end]),
                "allow_pv_curtailment": bld.allow_pv_curtailment,
                "pv_curtailment_cost_eur_per_kwh": bld.pv_curtailment_cost_eur_per_kwh,
                "max_load_curtailment_kw": list(
                    bld.max_load_curtailment_kw[start:solve_end]
                ),
                "load_curtailment_cost_eur_per_kwh": (
                    bld.load_curtailment_cost_eur_per_kwh
                ),
            }
            if bld.capacity_kwh > 0.0:
                win_b["bess"] = {
                    "capacity_kwh": bld.capacity_kwh,
                    "max_charge_kw": bld.max_charge_kw,
                    "max_discharge_kw": bld.max_discharge_kw,
                    "soc_min": bld.soc_min,
                    "soc_max": bld.soc_max,
                    "soc_init": current_soc_frac[m],
                    "soc_terminal": target_soc_term,
                    "eta_charge": bld.eta_charge,
                    "eta_discharge": bld.eta_discharge,
                    "degradation_eur_per_kwh": bld.degradation_eur_per_kwh,
                    "enforce_terminal_soc": enforce_term,
                }
            win_buildings.append(win_b)

        win_payload: dict[str, Any] = {
            "dt_hours": spec.dt_hours,
            "feeder_import_limit_kw": spec.feeder_import_limit_kw,
            "feeder_export_limit_kw": spec.feeder_export_limit_kw,
            "import_price_eur_per_kwh": list(
                spec.import_price_eur_per_kwh[start:solve_end]
            ),
            "export_price_eur_per_kwh": list(
                spec.export_price_eur_per_kwh[start:solve_end]
            ),
            "p2p_sharing_fee_eur_per_kwh": spec.p2p_sharing_fee_eur_per_kwh,
            "peak_demand_charge_eur_per_kw": spec.peak_demand_charge_eur_per_kw,
            "overload_penalty_eur_per_kwh": spec.overload_penalty_eur_per_kwh,
            "buildings": win_buildings,
            "rho": spec.rho,
            "adaptive_rho": spec.adaptive_rho,
            "over_relaxation": spec.over_relaxation,
            "mu_balance": spec.mu_balance,
            "tau_incr": spec.tau_incr,
            "tau_decr": spec.tau_decr,
            "max_iter": spec.max_iter,
            "abs_tol": spec.abs_tol,
            "rel_tol": spec.rel_tol,
            "feeder_tol_kw": spec.feeder_tol_kw,
        }
        if (
            warm_start_dual
            and prev_dual_u is not None
            and len(prev_dual_u) == solve_len
        ):
            win_payload["initial_dual_u"] = prev_dual_u

        win_res = solve_admm_lec_coordination(win_payload)
        win_comm = win_res["community"]
        win_it = int(win_res["iterations"])
        total_iterations += win_it
        if win_it > max_window_iterations:
            max_window_iterations = win_it
        if not bool(win_res["converged"]):
            all_converged = False
        if not bool(win_res["feasible"]):
            all_feasible = False

        # Warm-start dual scaled back to next window's initial rho if needed
        if warm_start_dual and spec.rho is not None:
            scale = float(win_res["final_rho"]) / spec.rho
            prev_dual_u = [val * scale for val in win_comm["scaled_dual_u"]]
        elif warm_start_dual:
            prev_dual_u = list(win_comm["scaled_dual_u"])

        for m in range(m_count):
            wb = win_res["buildings"][m]
            dst = stitched_dispatches[m]
            dst.net_power_kw.extend(wb["net_power_kw"][:commit_len])
            dst.charge_kw.extend(wb["charge_kw"][:commit_len])
            dst.discharge_kw.extend(wb["discharge_kw"][:commit_len])
            dst.pv_curtailment_kw.extend(wb["pv_curtailment_kw"][:commit_len])
            dst.load_curtailment_kw.extend(wb["load_curtailment_kw"][:commit_len])
            dst.soc_kwh.extend(wb["soc_kwh"][1 : commit_len + 1])

            bld = spec.buildings[m]
            if bld.capacity_kwh > 0.0:
                next_soc = wb["soc_kwh"][commit_len] / bld.capacity_kwh
                current_soc_frac[m] = max(bld.soc_min, min(bld.soc_max, next_soc))

        stitched_z_bar.extend(
            val / m_count for val in win_comm["z_consensus_kw"][:commit_len]
        )
        stitched_u.extend(win_comm["scaled_dual_u"][:commit_len])
        stitched_community_price.extend(
            win_comm["community_price_eur_per_kwh"][:commit_len]
        )
        stitched_lambda_feeder.extend(
            win_comm["lambda_feeder_eur_per_kwh"][:commit_len]
        )

        window_summaries.append(
            {
                "window_index": len(window_summaries),
                "start_step": start,
                "end_step": commit_end,
                "status": win_res["status"],
                "converged": win_res["converged"],
                "feasible": win_res["feasible"],
                "iterations": win_it,
                "primal_residual": win_res["primal_residual"],
                "dual_residual": win_res["dual_residual"],
                "max_feeder_violation_kw": win_comm["max_feeder_violation_kw"],
            }
        )
        start = commit_end

    # Compute full-horizon stitched metrics & exact conservation
    community, building_reports, conservation = _evaluate_community_metrics(
        spec,
        stitched_dispatches,
        z_bar=stitched_z_bar,
        u_dual=stitched_u,
        final_rho=1.0,
    )
    # Preserve per-window physical clearing prices & shadow prices
    community["community_price_eur_per_kwh"] = stitched_community_price
    community["lambda_feeder_eur_per_kwh"] = stitched_lambda_feeder

    for m, b_rep in enumerate(building_reports):
        disp = stitched_dispatches[m]
        b_rep["settlement_cost_eur"] = (
            spec.dt_hours
            * math.fsum(
                stitched_community_price[t] * disp.net_power_kw[t]
                for t in range(horizon)
            )
            + float(b_rep["degradation_cost_eur"])
            + float(b_rep["curtailment_cost_eur"])
        )

    any_infeasible = any(w["status"] == "infeasible" for w in window_summaries)
    if any_infeasible:
        status = "infeasible"
    elif all_converged and all_feasible:
        status = "optimal"
    else:
        status = "max_iter_reached"

    return {
        "status": status,
        "all_windows_converged": all_converged,
        "all_windows_feasible": all_feasible,
        "windows_count": len(window_summaries),
        "window_steps": window_steps,
        "lookahead_steps": lookahead_steps,
        "total_iterations": total_iterations,
        "max_window_iterations": max_window_iterations,
        "windows": window_summaries,
        "community": community,
        "buildings": building_reports,
        "conservation": conservation,
    }
