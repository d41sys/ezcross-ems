"""Radial LV/MV distribution feeder AC power flow, LinDistFlow & hosting capacity engine.

Provides pure, side-effect-free calculations for balanced 3-phase radial distribution
feeders using only the Python standard library:

- ``solve_radial_power_flow``: Exact Backward-Forward Sweep (Shirmohammadi / Kersting)
  AC power flow with complex bus voltages, branch currents, ampacity loading, technical
  losses, EN 50160 voltage compliance, optional IEEE 1547 / EN 50549 Volt-Var reactive
  control, voltage-collapse detection, and exact complex power conservation.
- ``compute_lindistflow_sensitivities``: Analytical LinDistFlow voltage sensitivity
  matrices (``dV/dP`` in p.u./kW and ``dV/dQ`` in p.u./kVAr) via common-path impedance
  to the slack bus, plus LinDistFlow vs BFS voltage cross-check.
- ``compute_hosting_capacity``: Bracketed bisection on exact BFS power flow to find
  maximum nodal PV injection (kW) and EV charging load (kW) before hitting voltage,
  branch thermal, transformer rating, or collapse limits, including Volt-Var uplift.
- ``evaluate_feeder_study``: Multi-timestep (e.g. 8,760h or 35,040-step) time-series
  feeder simulation with annual technical loss calculation, EN 50160 / thermal
  violation tracking, and exact multi-step energy conservation.

Conventions:
- Balanced 3-phase system specified by nominal line-to-line voltage ``v_nom_kv`` (kV).
- Per-phase equivalent uses ``V_ph = V_ll / sqrt(3)`` and per-phase series impedance
  ``Z = R + j*X`` (Ohm).
- Active/reactive nodal powers ``p_load_kw`` (kW) and ``q_load_kvar`` (kVAr) follow
  load sign convention: positive = consumption/inductive absorption, negative =
  generation/capacitive injection.
"""

from __future__ import annotations

import cmath
import math
from collections import deque
from typing import Any, TypedDict

# ---------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------
_SQRT3 = math.sqrt(3.0)
_DEFAULT_V_SLACK_PU = 1.0
_DEFAULT_V_MIN_PU = 0.90  # EN 50160 lower bound (-10%)
_DEFAULT_V_MAX_PU = 1.10  # EN 50160 upper bound (+10%)
_DEFAULT_TOL_PU = 1e-10
_DEFAULT_MAX_ITERATIONS = 100
_COLLAPSE_MIN_V_PU = 0.05
_COLLAPSE_MAX_V_PU = 10.0

# IEEE 1547 Category B / EN 50549 default Volt-Var droop settings
_DEFAULT_VV_V1_PU = 0.92
_DEFAULT_VV_V2_PU = 0.98
_DEFAULT_VV_V3_PU = 1.02
_DEFAULT_VV_V4_PU = 1.08
_DEFAULT_VV_Q_MAX_RATIO = 0.44  # max |Q| / P_pv (approx cos(phi) = 0.90)


# ---------------------------------------------------------------------------
# Internal typed structures
# ---------------------------------------------------------------------------
class _VoltVarParams(TypedDict):
    v1_pu: float
    v2_pu: float
    v3_pu: float
    v4_pu: float
    q_max_ratio: float


class _ParsedFeeder(TypedDict):
    n_buses: int
    v_nom_kv: float
    v_ll_nom_v: float
    v_ph_nom_v: float
    v_slack_pu: float
    v_min_pu: float
    v_max_pu: float
    s_rated_kva: float | None
    slack_bus_id: str
    bus_ids: list[str]  # pre-order indexed, 0 == slack
    input_bus_order: list[str]
    bus_id_to_idx: dict[str, int]
    p_load_kw: list[float]
    q_load_kvar: list[float]
    parent: list[int]  # parent[0] = -1
    children: list[tuple[int, ...]]
    # Branch data aligned with child node index i in 1..n-1 (index 0 unused)
    branch_ids: list[str]
    branch_from_bus: list[str]
    branch_to_bus: list[str]
    branch_reversed: list[bool]
    r_ohm: list[float]
    x_ohm: list[float]
    z_ohm: list[complex]
    i_max_a: list[float | None]
    s_max_kva: list[float | None]


class _BFSKernelResult(TypedDict):
    converged: bool
    voltage_collapse: bool
    collapse_bus_id: str | None
    iterations: int
    max_delta_pu: float | None
    voltages_ph: list[complex]
    i_branch_re: list[float]
    i_branch_im: list[float]
    q_vv_kvar: list[float]
    p_slack_kw: float
    q_slack_kvar: float
    s_slack_kva: float
    p_total_load_kw: float
    q_total_load_kvar: float
    p_total_loss_kw: float
    q_total_loss_kvar: float


# ---------------------------------------------------------------------------
# Validation & numerical helpers
# ---------------------------------------------------------------------------
def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _is_close_scaled(
    a: float,
    b: float,
    scale: float,
    *,
    rel_tol: float = 1e-9,
) -> bool:
    """Magnitude-scaled floating-point closeness check."""
    return math.isclose(
        a,
        b,
        rel_tol=rel_tol,
        abs_tol=max(1e-12, rel_tol * abs(scale)),
    )


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value!r})")
    return result


def _require_positive_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be strictly positive (got {result})")
    return result


def _require_non_negative_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be non-negative (got {result})")
    return result


def _require_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _parse_volt_var_config(config: dict[str, Any] | None) -> _VoltVarParams:
    if config is None:
        return _VoltVarParams(
            v1_pu=_DEFAULT_VV_V1_PU,
            v2_pu=_DEFAULT_VV_V2_PU,
            v3_pu=_DEFAULT_VV_V3_PU,
            v4_pu=_DEFAULT_VV_V4_PU,
            q_max_ratio=_DEFAULT_VV_Q_MAX_RATIO,
        )
    if not isinstance(config, dict):
        raise ValueError("volt_var_config must be a dict")
    v1_pu = _require_positive_float(
        config.get("v1_pu", _DEFAULT_VV_V1_PU), "volt_var_config.v1_pu"
    )
    v2_pu = _require_positive_float(
        config.get("v2_pu", _DEFAULT_VV_V2_PU), "volt_var_config.v2_pu"
    )
    v3_pu = _require_positive_float(
        config.get("v3_pu", _DEFAULT_VV_V3_PU), "volt_var_config.v3_pu"
    )
    v4_pu = _require_positive_float(
        config.get("v4_pu", _DEFAULT_VV_V4_PU), "volt_var_config.v4_pu"
    )
    q_max_ratio = _require_non_negative_float(
        config.get("q_max_ratio", _DEFAULT_VV_Q_MAX_RATIO),
        "volt_var_config.q_max_ratio",
    )
    if not (v1_pu < v2_pu <= v3_pu < v4_pu):
        raise ValueError(
            "volt_var_config voltage breakpoints must satisfy v1_pu < v2_pu <= v3_pu < v4_pu"
        )
    if q_max_ratio > 1.0:
        raise ValueError("volt_var_config.q_max_ratio must be <= 1.0")
    return _VoltVarParams(
        v1_pu=v1_pu,
        v2_pu=v2_pu,
        v3_pu=v3_pu,
        v4_pu=v4_pu,
        q_max_ratio=q_max_ratio,
    )


def _volt_var_q_target_kvar(
    v_pu: float,
    p_pv_kw: float,
    vv: _VoltVarParams,
) -> float:
    """IEEE 1547 / EN 50549 piecewise-linear Volt-Var reactive power (load sign).

    Positive Q = inductive absorption (lowers overvoltage).
    Negative Q = capacitive injection (supports undervoltage).
    """
    if p_pv_kw <= 0.0 or vv["q_max_ratio"] <= 0.0:
        return 0.0
    q_max = vv["q_max_ratio"] * p_pv_kw
    v1 = vv["v1_pu"]
    v2 = vv["v2_pu"]
    v3 = vv["v3_pu"]
    v4 = vv["v4_pu"]
    if v_pu <= v1:
        return -q_max
    if v_pu < v2:
        return -q_max * ((v2 - v_pu) / (v2 - v1))
    if v_pu <= v3:
        return 0.0
    if v_pu < v4:
        return q_max * ((v_pu - v3) / (v4 - v3))
    return q_max


def _volt_var_local_slope(
    v_pu: float,
    rho_i: float,
    q_max: float,
    vv: _VoltVarParams,
) -> float:
    """Directional local slope dQ_target/dV (kVAr/p.u.) for semismooth Newton.

    At curve breakpoints (v1..v4), selects the left slope when rho_i > 0
    (increasing Q lowers V) and the right slope when rho_i < 0 (decreasing Q
    raises V). Returns 0.0 strictly inside the deadband and saturated regions.
    """
    if q_max <= 0.0:
        return 0.0
    v1 = vv["v1_pu"]
    v2 = vv["v2_pu"]
    v3 = vv["v3_pu"]
    v4 = vv["v4_pu"]
    if v_pu < v1 or (v_pu == v1 and rho_i >= 0.0):
        return 0.0
    if v_pu < v2 or (v_pu == v2 and rho_i > 0.0):
        return q_max / (v2 - v1)
    if v_pu < v3 or (v_pu == v3 and rho_i >= 0.0):
        return 0.0
    if v_pu < v4 or (v_pu == v4 and rho_i > 0.0):
        return q_max / (v4 - v3)
    return 0.0


def _solve_volt_var_tree_step(
    n: int,
    parent: list[int],
    children: list[tuple[int, ...]],
    x_tilde: list[float],
    pv_nodes: list[int],
    v_pu: list[float],
    q_vv_kvar: list[float],
    initial_rq: list[float],
    pv_cap_kw: list[float],
    q_max_vv: list[float],
    vv: _VoltVarParams,
    inner_tol: float,
) -> list[float]:
    """Solve the strictly convex piecewise-linear radial-tree Volt-Var subproblem.

    Finds ``dq`` satisfying ``q_vv + dq = g(v_pu - M_eff * dq)`` where
    ``(M_eff * dq)_i`` is the cumulative radial reactive voltage drop using
    ``x_tilde`` (pre-scaled by 1.25 for strictly positive-eigenvalue damping on
    active droop ramps).

    Using local directional slopes ``S_local`` in an O(N) radial-tree semismooth
    Newton loop with an exact 1D convex line search along each Newton step gives:
    - Exact 1-step jump to the target inside flat deadband / saturated regions
      (eliminating geometric creep ``(1 - alpha)^k`` when true ``dQ/dV = 0``),
    - Coupled O(N) radial-tree damping on active droop ramps, and
    - Guaranteed absence of 2-cycle oscillations when a step straddles curve
      breakpoints (v1, v2, v3, v4) under high X/R.
    """
    x = [0.0] * n
    u = [0.0] * n
    rho = list(initial_rq)
    s_local = [0.0] * n
    a_node = [0.0] * n
    alpha_ch = [0.0] * n
    beta_ch = [0.0] * n
    inv_denom = [1.0] * n
    du = [0.0] * n
    dx = [0.0] * n

    max_rho = 0.0
    for i in pv_nodes:
        abs_r = abs(rho[i])
        if abs_r > max_rho:
            max_rho = abs_r
    if max_rho <= inner_tol:
        return x

    for _ in range(16):
        for i in pv_nodes:
            s_local[i] = _volt_var_local_slope(v_pu[i] - u[i], rho[i], q_max_vv[i], vv)

        # Exact O(N) bottom-up elimination of (I + S_local * M_eff) dx = rho
        for i in range(n - 1, 0, -1):
            ch = children[i]
            if not ch:
                a_i = rho[i]
                b_i = s_local[i]
            else:
                a_terms = [rho[i]]
                b_terms = [s_local[i]]
                for c in ch:
                    a_terms.append(alpha_ch[c])
                    b_terms.append(beta_ch[c])
                a_i = math.fsum(a_terms)
                b_i = math.fsum(b_terms)
            inv_d = 1.0 / (1.0 + x_tilde[i] * b_i)
            a_node[i] = a_i
            inv_denom[i] = inv_d
            alpha_ch[i] = a_i * inv_d
            beta_ch[i] = b_i * inv_d

        # Exact O(N) top-down recovery of du = M_eff * dx and dx = rho - S_local * du
        du[0] = 0.0
        for i in range(1, n):
            du[i] = (du[parent[i]] + x_tilde[i] * a_node[i]) * inv_denom[i]
        for i in pv_nodes:
            dx[i] = rho[i] - s_local[i] * du[i]

        # Exact 1D convex line search along (x + t*dx, u + t*du), t in (0, 1].
        # phi'(t) = sum_{i in pv_nodes} du_i * (q_vv_i + x_i + t*dx_i - g_i(v_i - u_i - t*du_i))
        # is continuous and strictly increasing with phi'(0) <= 0.
        phi_0 = math.fsum([-du[i] * rho[i] for i in pv_nodes])
        if phi_0 >= 0.0:
            t_step = 1.0
        else:
            phi_1_terms: list[float] = []
            for i in pv_nodes:
                q_cand_1 = q_vv_kvar[i] + x[i] + dx[i]
                g_1 = _volt_var_q_target_kvar(v_pu[i] - u[i] - du[i], pv_cap_kw[i], vv)
                phi_1_terms.append(du[i] * (q_cand_1 - g_1))
            phi_1 = math.fsum(phi_1_terms)
            if phi_1 <= 0.0:
                t_step = 1.0
            else:
                lo = 0.0
                hi = 1.0
                f_lo = phi_0
                f_hi = phi_1
                t_step = 0.5
                abs_phi_0 = abs(phi_0)
                for ls_it in range(20):
                    if ls_it % 3 == 2 or f_hi <= f_lo:
                        t_mid = 0.5 * (lo + hi)
                    else:
                        frac = -f_lo / (f_hi - f_lo)
                        if frac < 0.05:
                            frac = 0.05
                        elif frac > 0.95:
                            frac = 0.95
                        t_mid = lo + frac * (hi - lo)
                    f_mid_terms: list[float] = []
                    for i in pv_nodes:
                        q_c = q_vv_kvar[i] + x[i] + t_mid * dx[i]
                        g_c = _volt_var_q_target_kvar(
                            v_pu[i] - u[i] - t_mid * du[i], pv_cap_kw[i], vv
                        )
                        f_mid_terms.append(du[i] * (q_c - g_c))
                    f_mid = math.fsum(f_mid_terms)
                    t_step = t_mid
                    if abs(f_mid) <= 1e-12 * abs_phi_0 or (hi - lo) <= 1e-12:
                        break
                    if f_mid < 0.0:
                        lo = t_mid
                        f_lo = f_mid
                    else:
                        hi = t_mid
                        f_hi = f_mid

        max_rho = 0.0
        for i in pv_nodes:
            u[i] += t_step * du[i]
            x[i] += t_step * dx[i]
            q_t = _volt_var_q_target_kvar(v_pu[i] - u[i], pv_cap_kw[i], vv)
            r_i = q_t - (q_vv_kvar[i] + x[i])
            rho[i] = r_i
            abs_r = abs(r_i)
            if abs_r > max_rho:
                max_rho = abs_r
        if max_rho <= inner_tol:
            break

    return x


# ---------------------------------------------------------------------------
# Topology parsing & validation
# ---------------------------------------------------------------------------
def _parse_branch_impedance(
    branch: dict[str, Any], branch_label: str
) -> tuple[float, float]:
    has_direct = "r_ohm" in branch or "x_ohm" in branch
    has_per_km = (
        "r_ohm_per_km" in branch or "x_ohm_per_km" in branch or "length_km" in branch
    )
    if has_direct and has_per_km:
        raise ValueError(
            f"Branch {branch_label!r} cannot specify both direct (r_ohm/x_ohm) "
            "and per-km (r_ohm_per_km/x_ohm_per_km/length_km) impedances"
        )
    if has_direct:
        if "r_ohm" not in branch or "x_ohm" not in branch:
            raise ValueError(
                f"Branch {branch_label!r} must specify both r_ohm and x_ohm"
            )
        r_ohm = _require_non_negative_float(branch["r_ohm"], f"{branch_label}.r_ohm")
        x_ohm = _require_non_negative_float(branch["x_ohm"], f"{branch_label}.x_ohm")
    elif has_per_km:
        if (
            "r_ohm_per_km" not in branch
            or "x_ohm_per_km" not in branch
            or "length_km" not in branch
        ):
            raise ValueError(
                f"Branch {branch_label!r} must specify r_ohm_per_km, "
                "x_ohm_per_km, and length_km"
            )
        r_km = _require_non_negative_float(
            branch["r_ohm_per_km"], f"{branch_label}.r_ohm_per_km"
        )
        x_km = _require_non_negative_float(
            branch["x_ohm_per_km"], f"{branch_label}.x_ohm_per_km"
        )
        length_km = _require_positive_float(
            branch["length_km"], f"{branch_label}.length_km"
        )
        r_ohm = r_km * length_km
        x_ohm = x_km * length_km
    else:
        raise ValueError(
            f"Branch {branch_label!r} must specify impedance via (r_ohm, x_ohm) "
            "or (r_ohm_per_km, x_ohm_per_km, length_km)"
        )

    if r_ohm + x_ohm <= 0.0:
        raise ValueError(
            f"Branch {branch_label!r} impedance must satisfy r_ohm + x_ohm > 0"
        )
    return r_ohm, x_ohm


def _parse_feeder(feeder: dict[str, Any]) -> _ParsedFeeder:
    if not isinstance(feeder, dict):
        raise ValueError("feeder must be a dict")

    v_nom_kv = _require_positive_float(feeder.get("v_nom_kv"), "v_nom_kv")
    v_slack_pu = _require_positive_float(
        feeder.get("v_slack_pu", _DEFAULT_V_SLACK_PU), "v_slack_pu"
    )
    v_min_pu = _require_positive_float(
        feeder.get("v_min_pu", _DEFAULT_V_MIN_PU), "v_min_pu"
    )
    v_max_pu = _require_positive_float(
        feeder.get("v_max_pu", _DEFAULT_V_MAX_PU), "v_max_pu"
    )
    if v_min_pu >= v_max_pu:
        raise ValueError(
            f"v_min_pu ({v_min_pu}) must be strictly less than v_max_pu ({v_max_pu})"
        )

    raw_s_rated = feeder.get("s_rated_kva")
    s_rated_kva: float | None = (
        None
        if raw_s_rated is None
        else _require_positive_float(raw_s_rated, "s_rated_kva")
    )

    raw_buses = feeder.get("buses")
    if not isinstance(raw_buses, list) or len(raw_buses) == 0:
        raise ValueError("feeder.buses must be a non-empty list")

    raw_branches = feeder.get("branches")
    if not isinstance(raw_branches, list):
        raise ValueError("feeder.branches must be a list")

    bus_records: dict[str, tuple[float, float]] = {}
    input_bus_order: list[str] = []
    slack_flagged: list[str] = []

    for idx, bus in enumerate(raw_buses):
        if not isinstance(bus, dict):
            raise ValueError(f"buses[{idx}] must be a dict")
        bus_id = _require_non_empty_str(bus.get("id"), f"buses[{idx}].id")
        if bus_id in bus_records:
            raise ValueError(f"Duplicate bus id: {bus_id!r}")
        p_kw = _require_finite_float(
            bus.get("p_load_kw", 0.0), f"buses[{bus_id!r}].p_load_kw"
        )
        q_kvar = _require_finite_float(
            bus.get("q_load_kvar", 0.0), f"buses[{bus_id!r}].q_load_kvar"
        )
        is_slack = _require_bool(
            bus.get("is_slack", False), f"buses[{bus_id!r}].is_slack"
        )
        if is_slack:
            slack_flagged.append(bus_id)
        bus_records[bus_id] = (p_kw, q_kvar)
        input_bus_order.append(bus_id)

    if len(slack_flagged) > 1:
        raise ValueError(
            f"Feeder must have exactly one slack bus (found {len(slack_flagged)})"
        )

    raw_slack_id = feeder.get("slack_bus_id")
    if raw_slack_id is not None:
        slack_bus_id = _require_non_empty_str(raw_slack_id, "slack_bus_id")
        if slack_bus_id not in bus_records:
            raise ValueError(f"slack_bus_id {slack_bus_id!r} not found in buses")
        if slack_flagged and slack_flagged[0] != slack_bus_id:
            raise ValueError(
                f"Conflicting slack_bus_id ({slack_bus_id!r}) and "
                f"is_slack bus ({slack_flagged[0]!r})"
            )
    elif len(slack_flagged) == 1:
        slack_bus_id = slack_flagged[0]
    else:
        raise ValueError(
            "Feeder must specify exactly one slack bus via is_slack=True or slack_bus_id"
        )

    v_ll_nom_v = v_nom_kv * 1000.0
    v_ph_nom_v = v_ll_nom_v / _SQRT3

    # Build undirected adjacency list and validate branch definitions
    adjacency: dict[str, list[tuple[str, dict[str, Any]]]] = {
        bid: [] for bid in bus_records
    }
    seen_branch_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()

    for idx, br in enumerate(raw_branches):
        if not isinstance(br, dict):
            raise ValueError(f"branches[{idx}] must be a dict")
        from_bus = _require_non_empty_str(
            br.get("from_bus"), f"branches[{idx}].from_bus"
        )
        to_bus = _require_non_empty_str(br.get("to_bus"), f"branches[{idx}].to_bus")
        if from_bus not in bus_records:
            raise ValueError(
                f"branches[{idx}].from_bus {from_bus!r} not found in buses"
            )
        if to_bus not in bus_records:
            raise ValueError(f"branches[{idx}].to_bus {to_bus!r} not found in buses")
        if from_bus == to_bus:
            raise ValueError(
                f"Branch {idx} is a self-loop on bus {from_bus!r}; radial tree required"
            )

        raw_br_id = br.get("id")
        br_id = (
            f"{from_bus}->{to_bus}"
            if raw_br_id is None
            else _require_non_empty_str(raw_br_id, f"branches[{idx}].id")
        )
        if br_id in seen_branch_ids:
            raise ValueError(f"Duplicate branch id: {br_id!r}")
        seen_branch_ids.add(br_id)

        pair = (from_bus, to_bus) if from_bus < to_bus else (to_bus, from_bus)
        if pair in seen_pairs:
            raise ValueError(
                f"Parallel branch between {from_bus!r} and {to_bus!r} creates a cycle; "
                "radial tree required"
            )
        seen_pairs.add(pair)

        r_ohm, x_ohm = _parse_branch_impedance(br, br_id)

        raw_i_max = br.get("i_max_a")
        i_max_explicit = (
            None
            if raw_i_max is None
            else _require_positive_float(raw_i_max, f"{br_id}.i_max_a")
        )
        raw_s_max = br.get("s_max_kva")
        s_max_kva = (
            None
            if raw_s_max is None
            else _require_positive_float(raw_s_max, f"{br_id}.s_max_kva")
        )
        effective_i_max: float | None = i_max_explicit
        if s_max_kva is not None:
            i_from_s = (s_max_kva * 1000.0) / (_SQRT3 * v_ll_nom_v)
            effective_i_max = (
                i_from_s if effective_i_max is None else min(effective_i_max, i_from_s)
            )

        br_meta: dict[str, Any] = {
            "id": br_id,
            "from_bus": from_bus,
            "to_bus": to_bus,
            "r_ohm": r_ohm,
            "x_ohm": x_ohm,
            "i_max_a": effective_i_max,
            "s_max_kva": s_max_kva,
        }
        adjacency[from_bus].append((to_bus, br_meta))
        adjacency[to_bus].append((from_bus, br_meta))

    # Traverse radial tree via BFS from slack bus; detect cycles and disconnection
    n_buses = len(bus_records)
    bus_ids: list[str] = []
    bus_id_to_idx: dict[str, int] = {}
    parent: list[int] = []
    children_lists: list[list[int]] = []
    branch_ids: list[str] = []
    branch_from_bus: list[str] = []
    branch_to_bus: list[str] = []
    branch_reversed: list[bool] = []
    r_ohm_list: list[float] = []
    x_ohm_list: list[float] = []
    z_ohm_list: list[complex] = []
    i_max_list: list[float | None] = []
    s_max_list: list[float | None] = []

    visited: set[str] = {slack_bus_id}
    parent_name: dict[str, str | None] = {slack_bus_id: None}
    queue: deque[str] = deque([slack_bus_id])

    bus_ids.append(slack_bus_id)
    bus_id_to_idx[slack_bus_id] = 0
    parent.append(-1)
    children_lists.append([])
    branch_ids.append("")
    branch_from_bus.append("")
    branch_to_bus.append("")
    branch_reversed.append(False)
    r_ohm_list.append(0.0)
    x_ohm_list.append(0.0)
    z_ohm_list.append(0.0j)
    i_max_list.append(None)
    s_max_list.append(None)

    while queue:
        u_id = queue.popleft()
        u_idx = bus_id_to_idx[u_id]
        u_parent = parent_name[u_id]
        for v_id, meta in adjacency[u_id]:
            if v_id == u_parent:
                continue
            if v_id in visited:
                raise ValueError(
                    f"Feeder topology contains a cycle involving bus {v_id!r}; "
                    "radial tree required"
                )
            visited.add(v_id)
            parent_name[v_id] = u_id
            v_idx = len(bus_ids)
            bus_ids.append(v_id)
            bus_id_to_idx[v_id] = v_idx
            parent.append(u_idx)
            children_lists[u_idx].append(v_idx)
            children_lists.append([])
            branch_ids.append(str(meta["id"]))
            f_bus = str(meta["from_bus"])
            t_bus = str(meta["to_bus"])
            branch_from_bus.append(f_bus)
            branch_to_bus.append(t_bus)
            branch_reversed.append(f_bus != u_id)
            r_val = float(meta["r_ohm"])
            x_val = float(meta["x_ohm"])
            r_ohm_list.append(r_val)
            x_ohm_list.append(x_val)
            z_ohm_list.append(complex(r_val, x_val))
            i_max_list.append(meta["i_max_a"])
            s_max_list.append(meta["s_max_kva"])
            queue.append(v_id)

    if len(visited) != n_buses:
        unreachable = [bid for bid in input_bus_order if bid not in visited]
        raise ValueError(
            f"Feeder topology is disconnected; unreachable buses: {unreachable}"
        )

    if len(raw_branches) != n_buses - 1:
        raise ValueError(
            "Feeder topology contains a cycle; radial tree must have exactly N - 1 branches"
        )

    p_load_kw = [bus_records[bid][0] for bid in bus_ids]
    q_load_kvar = [bus_records[bid][1] for bid in bus_ids]
    children = [tuple(c_list) for c_list in children_lists]

    return _ParsedFeeder(
        n_buses=n_buses,
        v_nom_kv=v_nom_kv,
        v_ll_nom_v=v_ll_nom_v,
        v_ph_nom_v=v_ph_nom_v,
        v_slack_pu=v_slack_pu,
        v_min_pu=v_min_pu,
        v_max_pu=v_max_pu,
        s_rated_kva=s_rated_kva,
        slack_bus_id=slack_bus_id,
        bus_ids=bus_ids,
        input_bus_order=input_bus_order,
        bus_id_to_idx=bus_id_to_idx,
        p_load_kw=p_load_kw,
        q_load_kvar=q_load_kvar,
        parent=parent,
        children=children,
        branch_ids=branch_ids,
        branch_from_bus=branch_from_bus,
        branch_to_bus=branch_to_bus,
        branch_reversed=branch_reversed,
        r_ohm=r_ohm_list,
        x_ohm=x_ohm_list,
        z_ohm=z_ohm_list,
        i_max_a=i_max_list,
        s_max_kva=s_max_list,
    )


# ---------------------------------------------------------------------------
# Backward-Forward Sweep numerical kernel
# ---------------------------------------------------------------------------
def _non_converged_kernel_result(
    *,
    voltage_collapse: bool,
    collapse_bus_id: str | None,
    iterations: int,
    max_delta_pu: float | None,
    voltages_ph: list[complex],
    i_branch_re: list[float],
    i_branch_im: list[float],
    q_vv_kvar: list[float],
) -> _BFSKernelResult:
    return _BFSKernelResult(
        converged=False,
        voltage_collapse=voltage_collapse,
        collapse_bus_id=collapse_bus_id,
        iterations=iterations,
        max_delta_pu=max_delta_pu,
        voltages_ph=voltages_ph,
        i_branch_re=i_branch_re,
        i_branch_im=i_branch_im,
        q_vv_kvar=q_vv_kvar,
        p_slack_kw=0.0,
        q_slack_kvar=0.0,
        s_slack_kva=0.0,
        p_total_load_kw=0.0,
        q_total_load_kvar=0.0,
        p_total_loss_kw=0.0,
        q_total_loss_kvar=0.0,
    )


def _run_bfs_kernel(
    parsed: _ParsedFeeder,
    p_load_kw: list[float],
    q_load_kvar: list[float],
    *,
    tol_pu: float,
    max_iterations: int,
    volt_var_params: _VoltVarParams | None = None,
    pv_cap_kw: list[float] | None = None,
    initial_voltages: list[complex] | None = None,
) -> _BFSKernelResult:
    n = parsed["n_buses"]
    v_ph_nom = parsed["v_ph_nom_v"]
    v_slack_ph = complex(parsed["v_slack_pu"] * v_ph_nom, 0.0)
    parent = parsed["parent"]
    children = parsed["children"]
    r_ohm = parsed["r_ohm"]
    x_ohm = parsed["x_ohm"]
    z_ohm = parsed["z_ohm"]
    bus_ids = parsed["bus_ids"]

    if initial_voltages is not None and len(initial_voltages) == n:
        voltages = list(initial_voltages)
        voltages[0] = v_slack_ph
    else:
        voltages = [v_slack_ph] * n

    i_br_re = [0.0] * n
    i_br_im = [0.0] * n
    q_vv_kvar = [0.0] * n

    # Precompute scaled radial reactive impedance weights x_tilde = 1.25 * X / V^2
    # for the O(N) local-slope semismooth Newton Volt-Var tree solver.
    use_vv = volt_var_params is not None and pv_cap_kw is not None
    has_active_vv = False
    pv_nodes: list[int] = []
    q_max_vv = [0.0] * n
    x_tilde = [0.0] * n
    if use_vv and n > 1:
        assert volt_var_params is not None
        assert pv_cap_kw is not None
        q_ratio = volt_var_params["q_max_ratio"]
        if q_ratio > 0.0:
            denom_scale = (
                parsed["v_slack_pu"] * parsed["v_nom_kv"] * parsed["v_nom_kv"] * 1000.0
            )
            for i in range(1, n):
                cap = pv_cap_kw[i]
                if cap > 0.0:
                    has_active_vv = True
                    pv_nodes.append(i)
                    q_max_vv[i] = q_ratio * cap
            if has_active_vv:
                for i in range(1, n):
                    x_tilde[i] = (1.25 * x_ohm[i]) / denom_scale

    # Trivial 1-bus feeder (slack only)
    if n == 1:
        p_tot = p_load_kw[0]
        q_tot = q_load_kvar[0]
        return _BFSKernelResult(
            converged=True,
            voltage_collapse=False,
            collapse_bus_id=None,
            iterations=1,
            max_delta_pu=0.0,
            voltages_ph=voltages,
            i_branch_re=i_br_re,
            i_branch_im=i_br_im,
            q_vv_kvar=q_vv_kvar,
            p_slack_kw=_clean_zero(p_tot),
            q_slack_kvar=_clean_zero(q_tot),
            s_slack_kva=math.hypot(p_tot, q_tot),
            p_total_load_kw=_clean_zero(p_tot),
            q_total_load_kvar=_clean_zero(q_tot),
            p_total_loss_kw=0.0,
            q_total_loss_kvar=0.0,
        )

    scale_ph = 1000.0 / 3.0
    inv_v_ph_nom = 1.0 / v_ph_nom
    v_min_collapse = _COLLAPSE_MIN_V_PU * v_ph_nom
    v_max_collapse = _COLLAPSE_MAX_V_PU * v_ph_nom

    converged = False
    polished = False
    collapse_bus_id: str | None = None
    last_delta_pu: float | None = None
    iterations = 0

    vv_step = 1.0
    prev_max_q_err = float("inf")
    consecutive_osc = 0
    # Paired inner BFS sweeps suppress the anti-holomorphic -rho voltage reflection
    # mode under high X/R reactive support while preserving upper-branch contraction.
    inner_sweeps = min(4, max_iterations) if has_active_vv else 1
    inner_early_tol = min(1e-12, 0.01 * tol_pu)

    v_pu_curr = [0.0] * n
    r_q = [0.0] * n
    max_q_err = 0.0
    max_q_scale = 1.0
    if has_active_vv:
        assert volt_var_params is not None
        assert pv_cap_kw is not None
        for i in pv_nodes:
            v_pu_i = abs(voltages[i]) * inv_v_ph_nom
            v_pu_curr[i] = v_pu_i
            q_target = _volt_var_q_target_kvar(v_pu_i, pv_cap_kw[i], volt_var_params)
            rq_i = q_target - q_vv_kvar[i]
            r_q[i] = rq_i
            abs_rq = abs(rq_i)
            if abs_rq > max_q_err:
                max_q_err = abs_rq
            if abs(q_target) > max_q_scale:
                max_q_scale = abs(q_target)

    for it in range(1, max_iterations + 1):
        iterations = it

        # Optional Volt-Var update via O(N) local-slope semismooth Newton tree solve
        if has_active_vv:
            assert volt_var_params is not None
            assert pv_cap_kw is not None
            inner_q_tol = max(1e-15, min(1e-12, 0.01 * tol_pu) * max_q_scale)
            dq = _solve_volt_var_tree_step(
                n,
                parent,
                children,
                x_tilde,
                pv_nodes,
                v_pu_curr,
                q_vv_kvar,
                r_q,
                pv_cap_kw,
                q_max_vv,
                volt_var_params,
                inner_q_tol,
            )
            for i in pv_nodes:
                q_lim = q_max_vv[i]
                q_new = q_vv_kvar[i] + vv_step * dq[i]
                if q_new > q_lim:
                    q_new = q_lim
                elif q_new < -q_lim:
                    q_new = -q_lim
                q_vv_kvar[i] = q_new

        max_delta_pu = 0.0
        for _ in range(inner_sweeps):
            # Backward sweep: leaves to children of slack
            for i in range(n - 1, 0, -1):
                v_i = voltages[i]
                v_abs = abs(v_i)
                if not (math.isfinite(v_i.real) and math.isfinite(v_i.imag)) or (
                    v_abs < v_min_collapse or v_abs > v_max_collapse
                ):
                    collapse_bus_id = bus_ids[i]
                    return _non_converged_kernel_result(
                        voltage_collapse=True,
                        collapse_bus_id=collapse_bus_id,
                        iterations=iterations,
                        max_delta_pu=None,
                        voltages_ph=voltages,
                        i_branch_re=i_br_re,
                        i_branch_im=i_br_im,
                        q_vv_kvar=q_vv_kvar,
                    )

                p_ph = p_load_kw[i] * scale_ph
                q_ph = (q_load_kvar[i] + q_vv_kvar[i]) * scale_ph
                i_load = complex(p_ph, -q_ph) / v_i.conjugate()

                ch = children[i]
                if not ch:
                    i_br_re[i] = i_load.real
                    i_br_im[i] = i_load.imag
                else:
                    re_terms = [i_load.real]
                    im_terms = [i_load.imag]
                    for c in ch:
                        re_terms.append(i_br_re[c])
                        im_terms.append(i_br_im[c])
                    i_br_re[i] = math.fsum(re_terms)
                    i_br_im[i] = math.fsum(im_terms)

            # Forward sweep: slack to leaves
            max_delta_pu = 0.0
            for i in range(1, n):
                v_new = voltages[parent[i]] - z_ohm[i] * complex(i_br_re[i], i_br_im[i])
                if not (math.isfinite(v_new.real) and math.isfinite(v_new.imag)):
                    collapse_bus_id = bus_ids[i]
                    return _non_converged_kernel_result(
                        voltage_collapse=True,
                        collapse_bus_id=collapse_bus_id,
                        iterations=iterations,
                        max_delta_pu=None,
                        voltages_ph=voltages,
                        i_branch_re=i_br_re,
                        i_branch_im=i_br_im,
                        q_vv_kvar=q_vv_kvar,
                    )
                v_new_abs = abs(v_new)
                if v_new_abs < v_min_collapse or v_new_abs > v_max_collapse:
                    collapse_bus_id = bus_ids[i]
                    return _non_converged_kernel_result(
                        voltage_collapse=True,
                        collapse_bus_id=collapse_bus_id,
                        iterations=iterations,
                        max_delta_pu=None,
                        voltages_ph=voltages,
                        i_branch_re=i_br_re,
                        i_branch_im=i_br_im,
                        q_vv_kvar=q_vv_kvar,
                    )
                delta_pu = abs(v_new - voltages[i]) * inv_v_ph_nom
                if delta_pu > max_delta_pu:
                    max_delta_pu = delta_pu
                voltages[i] = v_new
            if has_active_vv and max_delta_pu < inner_early_tol:
                break

        # Evaluate post-sweep Volt-Var residuals and adaptively damp persistent sign flips
        if has_active_vv:
            assert volt_var_params is not None
            assert pv_cap_kw is not None
            next_rq = [0.0] * n
            max_q_err = 0.0
            max_q_scale = 1.0
            sign_flipped = False
            for i in pv_nodes:
                v_pu_i = abs(voltages[i]) * inv_v_ph_nom
                v_pu_curr[i] = v_pu_i
                q_target = _volt_var_q_target_kvar(
                    v_pu_i, pv_cap_kw[i], volt_var_params
                )
                rq_i = q_target - q_vv_kvar[i]
                next_rq[i] = rq_i
                abs_rq = abs(rq_i)
                if abs_rq > max_q_err:
                    max_q_err = abs_rq
                if abs(q_target) > max_q_scale:
                    max_q_scale = abs(q_target)
                if it > 2 and r_q[i] * rq_i < 0.0 and abs_rq > 1e-12 * max_q_scale:
                    sign_flipped = True
            if it > 2 and sign_flipped and max_q_err >= 0.95 * prev_max_q_err:
                consecutive_osc += 1
                if consecutive_osc >= 2:
                    vv_step = max(vv_step * 0.5, 1.0 / 64.0)
                    consecutive_osc = 0
            else:
                consecutive_osc = 0
            prev_max_q_err = max_q_err
            r_q = next_rq

        last_delta_pu = max_delta_pu
        q_tol = max(1e-9, tol_pu * max_q_scale)
        if max_delta_pu < tol_pu and (not has_active_vv or max_q_err < q_tol):
            if not polished and max_delta_pu > 1e-14 and it < max_iterations:
                polished = True
                continue
            converged = True
            break

    if not converged:
        # Distinguish iteration-cap exhaustion (all voltages finite & bounded) from
        # genuine voltage collapse (non-finite or outside [v_min_collapse, v_max_collapse]).
        all_bounded = True
        worst_idx = 1
        worst_v = float("inf")
        for i in range(1, n):
            v_i = voltages[i]
            if not (math.isfinite(v_i.real) and math.isfinite(v_i.imag)):
                all_bounded = False
                worst_idx = i
                break
            v_abs = abs(v_i)
            if v_abs < v_min_collapse or v_abs > v_max_collapse:
                all_bounded = False
                worst_idx = i
                break
            if v_abs < worst_v:
                worst_v = v_abs
                worst_idx = i
        return _non_converged_kernel_result(
            voltage_collapse=not all_bounded,
            collapse_bus_id=None if all_bounded else bus_ids[worst_idx],
            iterations=iterations,
            max_delta_pu=last_delta_pu,
            voltages_ph=voltages,
            i_branch_re=i_br_re,
            i_branch_im=i_br_im,
            q_vv_kvar=q_vv_kvar,
        )

    # Slack current = slack nodal load current + sum of outgoing branch currents
    i_slack_load = (
        complex(p_load_kw[0] * scale_ph, -q_load_kvar[0] * scale_ph)
        / v_slack_ph.conjugate()
    )
    slack_re_terms = [i_slack_load.real]
    slack_im_terms = [i_slack_load.imag]
    for c in children[0]:
        slack_re_terms.append(i_br_re[c])
        slack_im_terms.append(i_br_im[c])
    i_slack = complex(math.fsum(slack_re_terms), math.fsum(slack_im_terms))
    s_slack_kva_complex = (3.0 * v_slack_ph * i_slack.conjugate()) / 1000.0
    p_slack_kw = _clean_zero(s_slack_kva_complex.real)
    q_slack_kvar = _clean_zero(s_slack_kva_complex.imag)
    s_slack_kva = math.hypot(p_slack_kw, q_slack_kvar)

    p_loss_terms: list[float] = []
    q_loss_terms: list[float] = []
    for i in range(1, n):
        i_sq = i_br_re[i] * i_br_re[i] + i_br_im[i] * i_br_im[i]
        p_loss_terms.append((3.0 * i_sq * r_ohm[i]) / 1000.0)
        q_loss_terms.append((3.0 * i_sq * x_ohm[i]) / 1000.0)

    p_total_loss_kw = _clean_zero(math.fsum(p_loss_terms))
    q_total_loss_kvar = _clean_zero(math.fsum(q_loss_terms))
    p_total_load_kw = _clean_zero(math.fsum(p_load_kw))
    q_total_load_kvar = _clean_zero(
        math.fsum(q_load_kvar[i] + q_vv_kvar[i] for i in range(n))
    )

    return _BFSKernelResult(
        converged=True,
        voltage_collapse=False,
        collapse_bus_id=None,
        iterations=iterations,
        max_delta_pu=last_delta_pu,
        voltages_ph=voltages,
        i_branch_re=i_br_re,
        i_branch_im=i_br_im,
        q_vv_kvar=q_vv_kvar,
        p_slack_kw=p_slack_kw,
        q_slack_kvar=q_slack_kvar,
        s_slack_kva=s_slack_kva,
        p_total_load_kw=p_total_load_kw,
        q_total_load_kvar=q_total_load_kvar,
        p_total_loss_kw=p_total_loss_kw,
        q_total_loss_kvar=q_total_loss_kvar,
    )


# ---------------------------------------------------------------------------
# Public API 1: Radial AC Power Flow (BFS)
# ---------------------------------------------------------------------------
def solve_radial_power_flow(
    feeder: dict[str, Any],
    *,
    tol_pu: float = _DEFAULT_TOL_PU,
    max_iterations: int = _DEFAULT_MAX_ITERATIONS,
    volt_var_enabled: bool = False,
    volt_var_config: dict[str, Any] | None = None,
    pv_capacities_kw: dict[str, float] | None = None,
    raise_on_non_convergence: bool = False,
) -> dict[str, Any]:
    """Solve balanced 3-phase radial distribution AC power flow via Backward-Forward Sweep.

    Args:
        feeder: Feeder specification dict with ``v_nom_kv`` (kV), ``buses``, ``branches``,
            and optional ``v_slack_pu``, ``v_min_pu``, ``v_max_pu``, ``s_rated_kva``,
            ``slack_bus_id``.
        tol_pu: Voltage convergence tolerance in p.u. (default ``1e-10``).
        max_iterations: Maximum BFS iterations (default ``100``).
        volt_var_enabled: Enable IEEE 1547 / EN 50549 Volt-Var reactive control on
            buses with PV injection (default ``False``).
        volt_var_config: Optional dict overriding ``v1_pu``, ``v2_pu``, ``v3_pu``,
            ``v4_pu``, ``q_max_ratio``.
        pv_capacities_kw: Optional mapping ``{bus_id: pv_kw}`` defining inverter PV
            capacity for Volt-Var. When omitted and ``volt_var_enabled=True``, uses
            ``max(0.0, -p_load_kw)`` on each non-slack bus.
        raise_on_non_convergence: When ``True``, raises ``ValueError`` on voltage
            collapse instead of returning ``converged=False``.

    Returns:
        Dict with convergence status, nodal voltages, branch flows/losses, slack
        injection, EN 50160 & thermal compliance, violations, and power conservation.
    """
    parsed = _parse_feeder(feeder)
    tol = _require_positive_float(tol_pu, "tol_pu")
    max_iter = _require_positive_int(max_iterations, "max_iterations")
    use_vv = _require_bool(volt_var_enabled, "volt_var_enabled")
    raise_nc = _require_bool(raise_on_non_convergence, "raise_on_non_convergence")
    vv_params = _parse_volt_var_config(volt_var_config) if use_vv else None

    n = parsed["n_buses"]
    bus_ids = parsed["bus_ids"]
    p_load_kw = list(parsed["p_load_kw"])
    q_load_kvar = list(parsed["q_load_kvar"])

    pv_caps: list[float] | None = None
    if use_vv:
        if pv_capacities_kw is not None:
            if not isinstance(pv_capacities_kw, dict):
                raise ValueError("pv_capacities_kw must be a dict")
            pv_caps = [0.0] * n
            for bid, raw_cap in pv_capacities_kw.items():
                if bid not in parsed["bus_id_to_idx"]:
                    raise ValueError(f"Unknown bus id in pv_capacities_kw: {bid!r}")
                cap_val = _require_non_negative_float(
                    raw_cap, f"pv_capacities_kw[{bid!r}]"
                )
                pv_caps[parsed["bus_id_to_idx"][bid]] = cap_val
        else:
            pv_caps = [0.0] + [max(0.0, -p_load_kw[i]) for i in range(1, n)]

    kernel = _run_bfs_kernel(
        parsed,
        p_load_kw,
        q_load_kvar,
        tol_pu=tol,
        max_iterations=max_iter,
        volt_var_params=vv_params,
        pv_cap_kw=pv_caps,
    )

    if not kernel["converged"]:
        is_collapse = kernel["voltage_collapse"]
        if raise_nc:
            if is_collapse:
                raise ValueError(
                    f"Radial power flow failed to converge (voltage collapse near bus "
                    f"{kernel['collapse_bus_id']!r})"
                )
            raise ValueError(
                f"Radial power flow failed to converge within {kernel['iterations']} "
                f"iterations (max_delta_pu={kernel['max_delta_pu']})"
            )
        nc_violation: dict[str, Any] = (
            {
                "type": "voltage_collapse",
                "element_id": kernel["collapse_bus_id"],
                "detail": "BFS power flow failed to converge (voltage collapse)",
            }
            if is_collapse
            else {
                "type": "max_iterations_exceeded",
                "element_id": None,
                "detail": (
                    f"BFS power flow did not converge within "
                    f"{kernel['iterations']} iterations"
                ),
            }
        )
        return {
            "converged": False,
            "voltage_collapse": is_collapse,
            "collapse_bus_id": kernel["collapse_bus_id"],
            "iterations": kernel["iterations"],
            "max_delta_pu": kernel["max_delta_pu"],
            "v_nom_kv": parsed["v_nom_kv"],
            "v_slack_pu": parsed["v_slack_pu"],
            "v_min_limit_pu": parsed["v_min_pu"],
            "v_max_limit_pu": parsed["v_max_pu"],
            "slack_bus_id": parsed["slack_bus_id"],
            "buses": {},
            "branches": [],
            "p_slack_kw": None,
            "q_slack_kvar": None,
            "s_slack_kva": None,
            "p_total_load_kw": _clean_zero(math.fsum(p_load_kw)),
            "q_total_load_kvar": _clean_zero(math.fsum(q_load_kvar)),
            "p_total_loss_kw": None,
            "q_total_loss_kvar": None,
            "loss_pct": None,
            "transformer_loading_pct": None,
            "v_min_observed_pu": None,
            "v_max_observed_pu": None,
            "en50160_compliant": False,
            "thermal_compliant": False,
            "transformer_compliant": False,
            "compliant": False,
            "violations": [nc_violation],
            "p_balance_error_kw": None,
            "q_balance_error_kvar": None,
            "power_reconciled": False,
        }

    v_ph_nom = parsed["v_ph_nom_v"]
    v_nom_kv = parsed["v_nom_kv"]
    v_min_lim = parsed["v_min_pu"]
    v_max_lim = parsed["v_max_pu"]
    voltages = kernel["voltages_ph"]
    i_br_re = kernel["i_branch_re"]
    i_br_im = kernel["i_branch_im"]
    q_vv_kvar = kernel["q_vv_kvar"]

    buses_out: dict[str, dict[str, Any]] = {}
    violations: list[dict[str, Any]] = []
    en50160_ok = True
    v_min_obs = float("inf")
    v_max_obs = float("-inf")

    for bid in parsed["input_bus_order"]:
        idx = parsed["bus_id_to_idx"][bid]
        v_c = voltages[idx]
        v_pu = abs(v_c) / v_ph_nom
        v_kv = v_pu * v_nom_kv
        angle_deg = _clean_zero(math.degrees(cmath.phase(v_c)))
        if v_pu < v_min_obs:
            v_min_obs = v_pu
        if v_pu > v_max_obs:
            v_max_obs = v_pu
        under_v = v_pu < v_min_lim
        over_v = v_pu > v_max_lim
        if under_v:
            en50160_ok = False
            violations.append(
                {
                    "type": "voltage_lower",
                    "element_id": bid,
                    "value": v_pu,
                    "limit": v_min_lim,
                }
            )
        if over_v:
            en50160_ok = False
            violations.append(
                {
                    "type": "voltage_upper",
                    "element_id": bid,
                    "value": v_pu,
                    "limit": v_max_lim,
                }
            )
        buses_out[bid] = {
            "id": bid,
            "is_slack": idx == 0,
            "v_pu": v_pu,
            "v_kv": v_kv,
            "angle_deg": angle_deg,
            "p_load_kw": _clean_zero(p_load_kw[idx]),
            "q_load_kvar": _clean_zero(q_load_kvar[idx] + q_vv_kvar[idx]),
            "q_volt_var_kvar": _clean_zero(q_vv_kvar[idx]),
            "en50160_compliant": not (under_v or over_v),
        }

    branches_out: list[dict[str, Any]] = []
    thermal_ok = True
    parent = parsed["parent"]
    for i in range(1, n):
        p_idx = parent[i]
        i_tree = complex(i_br_re[i], i_br_im[i])
        i_mag = abs(i_tree)
        i_sq = i_br_re[i] * i_br_re[i] + i_br_im[i] * i_br_im[i]
        p_loss_kw = _clean_zero((3.0 * i_sq * parsed["r_ohm"][i]) / 1000.0)
        q_loss_kvar = _clean_zero((3.0 * i_sq * parsed["x_ohm"][i]) / 1000.0)

        # Sending-end and receiving-end power respecting input (from_bus -> to_bus) orientation
        if not parsed["branch_reversed"][i]:
            s_from = (3.0 * voltages[p_idx] * i_tree.conjugate()) / 1000.0
            s_to = (3.0 * voltages[i] * i_tree.conjugate()) / 1000.0
        else:
            i_ft = -i_tree
            s_from = (3.0 * voltages[i] * i_ft.conjugate()) / 1000.0
            s_to = (3.0 * voltages[p_idx] * i_ft.conjugate()) / 1000.0

        i_max = parsed["i_max_a"][i]
        loading_pct: float | None = None
        thermal_violated = False
        if i_max is not None:
            loading_pct = (100.0 * i_mag) / i_max
            if i_mag > i_max:
                thermal_violated = True
                thermal_ok = False
                violations.append(
                    {
                        "type": "thermal_branch",
                        "element_id": parsed["branch_ids"][i],
                        "value": i_mag,
                        "limit": i_max,
                        "loading_pct": loading_pct,
                    }
                )

        branches_out.append(
            {
                "id": parsed["branch_ids"][i],
                "from_bus": parsed["branch_from_bus"][i],
                "to_bus": parsed["branch_to_bus"][i],
                "upstream_bus": bus_ids[p_idx],
                "downstream_bus": bus_ids[i],
                "r_ohm": parsed["r_ohm"][i],
                "x_ohm": parsed["x_ohm"][i],
                "i_mag_a": i_mag,
                "i_max_a": i_max,
                "loading_pct": loading_pct,
                "p_from_kw": _clean_zero(s_from.real),
                "q_from_kvar": _clean_zero(s_from.imag),
                "p_to_kw": _clean_zero(s_to.real),
                "q_to_kvar": _clean_zero(s_to.imag),
                "p_loss_kw": p_loss_kw,
                "q_loss_kvar": q_loss_kvar,
                "thermal_compliant": not thermal_violated,
            }
        )

    s_rated = parsed["s_rated_kva"]
    transformer_loading_pct: float | None = None
    transformer_ok = True
    if s_rated is not None:
        transformer_loading_pct = (100.0 * kernel["s_slack_kva"]) / s_rated
        if kernel["s_slack_kva"] > s_rated:
            transformer_ok = False
            violations.append(
                {
                    "type": "transformer_rating",
                    "element_id": parsed["slack_bus_id"],
                    "value": kernel["s_slack_kva"],
                    "limit": s_rated,
                    "loading_pct": transformer_loading_pct,
                }
            )

    p_slack = kernel["p_slack_kw"]
    q_slack = kernel["q_slack_kvar"]
    p_tot_load = kernel["p_total_load_kw"]
    q_tot_load = kernel["q_total_load_kvar"]
    p_tot_loss = kernel["p_total_loss_kw"]
    q_tot_loss = kernel["q_total_loss_kvar"]

    p_expected = p_tot_load + p_tot_loss
    q_expected = q_tot_load + q_tot_loss
    p_scale = max(
        abs(p_slack),
        math.fsum(abs(x) for x in p_load_kw),
        abs(p_tot_loss),
        1.0,
    )
    q_scale = max(
        abs(q_slack),
        math.fsum(abs(q_load_kvar[i] + q_vv_kvar[i]) for i in range(n)),
        abs(q_tot_loss),
        1.0,
    )
    reconcile_tol = 1e-9 if tol <= _DEFAULT_TOL_PU else max(1e-9, 100.0 * tol)
    p_reconciled = _is_close_scaled(p_slack, p_expected, p_scale, rel_tol=reconcile_tol)
    q_reconciled = _is_close_scaled(q_slack, q_expected, q_scale, rel_tol=reconcile_tol)
    power_reconciled = p_reconciled and q_reconciled

    # Total active power injected into feeder (slack import + local generation)
    total_injected_kw = math.fsum(
        [max(0.0, p_slack)] + [max(0.0, -p_load_kw[i]) for i in range(n)]
    )
    loss_pct = (
        (100.0 * p_tot_loss / total_injected_kw) if total_injected_kw > 0.0 else 0.0
    )

    return {
        "converged": True,
        "voltage_collapse": False,
        "collapse_bus_id": None,
        "iterations": kernel["iterations"],
        "max_delta_pu": kernel["max_delta_pu"],
        "v_nom_kv": v_nom_kv,
        "v_slack_pu": parsed["v_slack_pu"],
        "v_min_limit_pu": v_min_lim,
        "v_max_limit_pu": v_max_lim,
        "slack_bus_id": parsed["slack_bus_id"],
        "buses": buses_out,
        "branches": branches_out,
        "p_slack_kw": p_slack,
        "q_slack_kvar": q_slack,
        "s_slack_kva": kernel["s_slack_kva"],
        "p_total_load_kw": p_tot_load,
        "q_total_load_kvar": q_tot_load,
        "p_total_loss_kw": p_tot_loss,
        "q_total_loss_kvar": q_tot_loss,
        "loss_pct": loss_pct,
        "transformer_loading_pct": transformer_loading_pct,
        "v_min_observed_pu": v_min_obs,
        "v_max_observed_pu": v_max_obs,
        "en50160_compliant": en50160_ok,
        "thermal_compliant": thermal_ok,
        "transformer_compliant": transformer_ok,
        "compliant": en50160_ok and thermal_ok and transformer_ok,
        "violations": violations,
        "p_balance_error_kw": _clean_zero(p_slack - p_expected),
        "q_balance_error_kvar": _clean_zero(q_slack - q_expected),
        "power_reconciled": power_reconciled,
    }


# ---------------------------------------------------------------------------
# Public API 2: LinDistFlow Voltage Sensitivity Jacobian
# ---------------------------------------------------------------------------
def compute_lindistflow_sensitivities(
    feeder: dict[str, Any],
    *,
    compare_bfs: bool = True,
    tol_pu: float = _DEFAULT_TOL_PU,
    max_iterations: int = _DEFAULT_MAX_ITERATIONS,
) -> dict[str, Any]:
    """Compute exact radial LinDistFlow voltage sensitivities ``dV/dP`` and ``dV/dQ``.

    For every non-slack bus pair ``(j, k)``, computes common-path resistance ``R_jk``
    and reactance ``X_jk`` from the slack bus to ``LCA(j, k)``:

        V_j^2 = V_0^2 - (2 / (1000 * V_nom_kv^2)) * sum_k (R_jk * P_k + X_jk * Q_k)
        dV_j / dP_k = -R_jk / (V_0_pu * V_nom_kv^2 * 1000.0)   [p.u. / kW]
        dV_j / dQ_k = -X_jk / (V_0_pu * V_nom_kv^2 * 1000.0)   [p.u. / kVAr]

    Args:
        feeder: Feeder specification dict.
        compare_bfs: When ``True`` (default), also solves exact BFS power flow and
            reports voltage deviations between LinDistFlow and BFS.
        tol_pu: BFS convergence tolerance in p.u.
        max_iterations: BFS iteration cap.

    Returns:
        Dict with ``r_common_ohm``, ``x_common_ohm``, ``dv_dp_pu_per_kw``,
        ``dv_dq_pu_per_kvar``, ``v_lindistflow_pu``, and optional BFS comparison.
    """
    parsed = _parse_feeder(feeder)
    do_compare = _require_bool(compare_bfs, "compare_bfs")
    tol = _require_positive_float(tol_pu, "tol_pu")
    max_iter = _require_positive_int(max_iterations, "max_iterations")

    n = parsed["n_buses"]
    parent = parsed["parent"]
    r_ohm = parsed["r_ohm"]
    x_ohm = parsed["x_ohm"]
    bus_id_to_idx = parsed["bus_id_to_idx"]
    v_nom_kv = parsed["v_nom_kv"]
    v0 = parsed["v_slack_pu"]

    # Build path sets (branch indices on path from slack to bus idx)
    path_edges: list[frozenset[int]] = [frozenset()] * n
    for i in range(1, n):
        path_edges[i] = path_edges[parent[i]] | {i}

    non_slack_ids = [
        bid for bid in parsed["input_bus_order"] if bid != parsed["slack_bus_id"]
    ]

    denom_sens = v0 * v_nom_kv * v_nom_kv * 1000.0
    denom_sq = v_nom_kv * v_nom_kv * 1000.0

    r_common: dict[str, dict[str, float]] = {}
    x_common: dict[str, dict[str, float]] = {}
    dv_dp: dict[str, dict[str, float]] = {}
    dv_dq: dict[str, dict[str, float]] = {}

    for j_id in non_slack_ids:
        j_idx = bus_id_to_idx[j_id]
        j_edges = path_edges[j_idx]
        r_row: dict[str, float] = {}
        x_row: dict[str, float] = {}
        dp_row: dict[str, float] = {}
        dq_row: dict[str, float] = {}
        for k_id in non_slack_ids:
            k_idx = bus_id_to_idx[k_id]
            common = j_edges & path_edges[k_idx]
            r_jk = math.fsum(r_ohm[e] for e in common)
            x_jk = math.fsum(x_ohm[e] for e in common)
            r_row[k_id] = r_jk
            x_row[k_id] = x_jk
            dp_row[k_id] = _clean_zero(-r_jk / denom_sens)
            dq_row[k_id] = _clean_zero(-x_jk / denom_sens)
        r_common[j_id] = r_row
        x_common[j_id] = x_row
        dv_dp[j_id] = dp_row
        dv_dq[j_id] = dq_row

    # Predict bus voltages via exact LinDistFlow quadratic voltage-drop equation
    v_ldf: dict[str, float] = {parsed["slack_bus_id"]: v0}
    ldf_valid = True
    v0_sq = v0 * v0
    p_load = parsed["p_load_kw"]
    q_load = parsed["q_load_kvar"]

    for j_id in non_slack_ids:
        terms: list[float] = []
        r_row = r_common[j_id]
        x_row = x_common[j_id]
        for k_id in non_slack_ids:
            k_idx = bus_id_to_idx[k_id]
            terms.append(r_row[k_id] * p_load[k_idx])
            terms.append(x_row[k_id] * q_load[k_idx])
        v_sq = v0_sq - (2.0 * math.fsum(terms)) / denom_sq
        if v_sq > 0.0:
            v_ldf[j_id] = math.sqrt(v_sq)
        else:
            ldf_valid = False
            v_ldf[j_id] = 0.0

    # Order v_lindistflow_pu to match input bus order
    v_ldf_ordered = {bid: v_ldf[bid] for bid in parsed["input_bus_order"]}

    v_bfs_ordered: dict[str, float] = {}
    v_err_ordered: dict[str, float] = {}
    max_v_err: float | None = None
    bfs_converged: bool | None = None

    if do_compare:
        bfs = solve_radial_power_flow(feeder, tol_pu=tol, max_iterations=max_iter)
        bfs_converged = bool(bfs["converged"])
        if bfs_converged:
            bfs_buses: dict[str, dict[str, Any]] = bfs["buses"]
            max_err = 0.0
            for bid in parsed["input_bus_order"]:
                v_b = float(bfs_buses[bid]["v_pu"])
                v_bfs_ordered[bid] = v_b
                err = _clean_zero(v_ldf_ordered[bid] - v_b)
                v_err_ordered[bid] = err
                if abs(err) > max_err:
                    max_err = abs(err)
            max_v_err = max_err

    return {
        "slack_bus_id": parsed["slack_bus_id"],
        "bus_ids": non_slack_ids,
        "v_nom_kv": v_nom_kv,
        "v_slack_pu": v0,
        "r_common_ohm": r_common,
        "x_common_ohm": x_common,
        "dv_dp_pu_per_kw": dv_dp,
        "dv_dq_pu_per_kvar": dv_dq,
        "v_lindistflow_pu": v_ldf_ordered,
        "lindistflow_valid": ldf_valid,
        "bfs_converged": bfs_converged,
        "v_bfs_pu": v_bfs_ordered,
        "v_error_pu": v_err_ordered,
        "max_voltage_error_pu": max_v_err,
    }


# ---------------------------------------------------------------------------
# Hosting capacity helpers & Public API 3
# ---------------------------------------------------------------------------
class _FeasibilityEval(TypedDict):
    feasible: bool
    converged: bool
    collapse_bus_id: str | None
    v_pu: list[float]
    i_mag_a: list[float]
    s_slack_kva: float
    violations: list[
        tuple[str, str, float]
    ]  # (constraint_type, element_id, norm_excess)


def _evaluate_feasibility(
    parsed: _ParsedFeeder,
    p_load_kw: list[float],
    q_load_kvar: list[float],
    *,
    tol_pu: float,
    max_iterations: int,
    volt_var_params: _VoltVarParams | None = None,
    pv_cap_kw: list[float] | None = None,
) -> _FeasibilityEval:
    kernel = _run_bfs_kernel(
        parsed,
        p_load_kw,
        q_load_kvar,
        tol_pu=tol_pu,
        max_iterations=max_iterations,
        volt_var_params=volt_var_params,
        pv_cap_kw=pv_cap_kw,
    )
    if not kernel["converged"]:
        collapse_id = kernel["collapse_bus_id"]
        if collapse_id is None and parsed["n_buses"] > 1:
            voltages_nc = kernel["voltages_ph"]
            worst_idx = 1
            worst_v = abs(voltages_nc[1])
            for i in range(2, parsed["n_buses"]):
                v_abs = abs(voltages_nc[i])
                if v_abs < worst_v:
                    worst_v = v_abs
                    worst_idx = i
            collapse_id = parsed["bus_ids"][worst_idx]
        return _FeasibilityEval(
            feasible=False,
            converged=False,
            collapse_bus_id=collapse_id,
            v_pu=[],
            i_mag_a=[],
            s_slack_kva=0.0,
            violations=[("voltage_collapse", str(collapse_id or ""), float("inf"))],
        )

    n = parsed["n_buses"]
    inv_v_ph_nom = 1.0 / parsed["v_ph_nom_v"]
    v_min = parsed["v_min_pu"]
    v_max = parsed["v_max_pu"]
    v_span = v_max - v_min
    bus_ids = parsed["bus_ids"]
    voltages = kernel["voltages_ph"]
    i_re = kernel["i_branch_re"]
    i_im = kernel["i_branch_im"]

    v_pu_list = [abs(voltages[i]) * inv_v_ph_nom for i in range(n)]
    i_mag_list = [0.0] + [math.hypot(i_re[i], i_im[i]) for i in range(1, n)]
    violations: list[tuple[str, str, float]] = []

    for i in range(n):
        v_i = v_pu_list[i]
        if v_i > v_max:
            violations.append(("voltage_upper", bus_ids[i], (v_i - v_max) / v_span))
        elif v_i < v_min:
            violations.append(("voltage_lower", bus_ids[i], (v_min - v_i) / v_span))

    for i in range(1, n):
        i_max = parsed["i_max_a"][i]
        if i_max is not None and i_mag_list[i] > i_max:
            violations.append(
                (
                    "thermal_branch",
                    parsed["branch_ids"][i],
                    (i_mag_list[i] - i_max) / i_max,
                )
            )

    s_rated = parsed["s_rated_kva"]
    s_slack = kernel["s_slack_kva"]
    if s_rated is not None and s_slack > s_rated:
        violations.append(
            (
                "transformer_rating",
                parsed["slack_bus_id"],
                (s_slack - s_rated) / s_rated,
            )
        )

    return _FeasibilityEval(
        feasible=len(violations) == 0,
        converged=True,
        collapse_bus_id=None,
        v_pu=v_pu_list,
        i_mag_a=i_mag_list,
        s_slack_kva=s_slack,
        violations=violations,
    )


def _select_binding_constraint(
    parsed: _ParsedFeeder,
    lo_eval: _FeasibilityEval,
    hi_eval: _FeasibilityEval,
) -> tuple[str, str | None]:
    if not hi_eval["converged"]:
        return "voltage_collapse", hi_eval["collapse_bus_id"]
    if not hi_eval["violations"]:
        return "search_limit", None
    if len(hi_eval["violations"]) == 1:
        c_type, elem_id, _ = hi_eval["violations"][0]
        return c_type, elem_id

    # Multiple limits violated at hi: find the one that crossed its limit earliest
    # between lo (feasible) and hi (infeasible) via linear interpolation.
    best_t = float("inf")
    best_excess = -1.0
    best_pair = (hi_eval["violations"][0][0], hi_eval["violations"][0][1])

    v_min = parsed["v_min_pu"]
    v_max = parsed["v_max_pu"]
    s_rated = parsed["s_rated_kva"]
    bus_id_to_idx = parsed["bus_id_to_idx"]
    branch_id_to_idx = {parsed["branch_ids"][i]: i for i in range(1, parsed["n_buses"])}

    for c_type, elem_id, excess in hi_eval["violations"]:
        t_cross = 1.0
        if c_type == "voltage_upper":
            idx = bus_id_to_idx[elem_id]
            lo_v = lo_eval["v_pu"][idx]
            hi_v = hi_eval["v_pu"][idx]
            if hi_v > lo_v:
                t_cross = (v_max - lo_v) / (hi_v - lo_v)
        elif c_type == "voltage_lower":
            idx = bus_id_to_idx[elem_id]
            lo_v = lo_eval["v_pu"][idx]
            hi_v = hi_eval["v_pu"][idx]
            if lo_v > hi_v:
                t_cross = (lo_v - v_min) / (lo_v - hi_v)
        elif c_type == "thermal_branch":
            idx = branch_id_to_idx[elem_id]
            i_max = parsed["i_max_a"][idx]
            assert i_max is not None
            lo_i = lo_eval["i_mag_a"][idx]
            hi_i = hi_eval["i_mag_a"][idx]
            if hi_i > lo_i:
                t_cross = (i_max - lo_i) / (hi_i - lo_i)
        elif c_type == "transformer_rating" and s_rated is not None:
            lo_s = lo_eval["s_slack_kva"]
            hi_s = hi_eval["s_slack_kva"]
            if hi_s > lo_s:
                t_cross = (s_rated - lo_s) / (hi_s - lo_s)

        if t_cross < best_t - 1e-12 or (
            abs(t_cross - best_t) <= 1e-12 and excess > best_excess
        ):
            best_t = t_cross
            best_excess = excess
            best_pair = (c_type, elem_id)

    return best_pair


def _bisect_nodal_hosting_capacity(
    parsed: _ParsedFeeder,
    bus_idx: int,
    *,
    mode: str,  # "pv" or "ev"
    base_eval: _FeasibilityEval,
    tol_kw: float,
    max_search_kw: float,
    ev_tan_phi: float,
    volt_var_params: _VoltVarParams | None,
    pf_tol_pu: float,
    pf_max_iterations: int,
) -> tuple[float, str, str | None]:
    if not base_eval["feasible"]:
        if not base_eval["converged"]:
            return 0.0, "voltage_collapse", base_eval["collapse_bus_id"]
        worst = max(base_eval["violations"], key=lambda item: item[2])
        return 0.0, "base_violation", worst[1]

    n = parsed["n_buses"]
    base_p = parsed["p_load_kw"]
    base_q = parsed["q_load_kvar"]

    def _eval_at(delta_kw: float) -> _FeasibilityEval:
        p_vec = list(base_p)
        q_vec = list(base_q)
        pv_caps: list[float] | None = None
        if mode == "pv":
            p_vec[bus_idx] = base_p[bus_idx] - delta_kw
            if volt_var_params is not None:
                pv_caps = [0.0] * n
                pv_caps[bus_idx] = delta_kw
        else:
            p_vec[bus_idx] = base_p[bus_idx] + delta_kw
            if ev_tan_phi > 0.0:
                q_vec[bus_idx] = base_q[bus_idx] + delta_kw * ev_tan_phi
        return _evaluate_feasibility(
            parsed,
            p_vec,
            q_vec,
            tol_pu=pf_tol_pu,
            max_iterations=pf_max_iterations,
            volt_var_params=volt_var_params if mode == "pv" else None,
            pv_cap_kw=pv_caps,
        )

    # Exponential bracketing to locate an infeasible upper bound
    lo = 0.0
    lo_eval = base_eval
    hi = min(max(1.0, tol_kw * 16.0), max_search_kw)
    hi_eval = _eval_at(hi)

    while hi_eval["feasible"] and hi < max_search_kw:
        lo = hi
        lo_eval = hi_eval
        hi = min(hi * 2.0, max_search_kw)
        hi_eval = _eval_at(hi)

    if hi_eval["feasible"]:
        return hi, "search_limit", None

    # Exact bisection preserving invariant: lo feasible, hi infeasible
    for _ in range(120):
        if hi - lo <= tol_kw:
            break
        mid = 0.5 * (lo + hi)
        if mid == lo or mid == hi:
            break
        mid_eval = _eval_at(mid)
        if mid_eval["feasible"]:
            lo = mid
            lo_eval = mid_eval
        else:
            hi = mid
            hi_eval = mid_eval

    binding_constraint, binding_element_id = _select_binding_constraint(
        parsed, lo_eval, hi_eval
    )
    return _clean_zero(lo), binding_constraint, binding_element_id


def compute_hosting_capacity(
    feeder: dict[str, Any],
    *,
    target_buses: list[str] | None = None,
    tol_kw: float = 1e-3,
    max_search_kw: float = 1e6,
    ev_power_factor: float = 1.0,
    volt_var_enabled: bool = False,
    volt_var_config: dict[str, Any] | None = None,
    pf_tol_pu: float = _DEFAULT_TOL_PU,
    pf_max_iterations: int = _DEFAULT_MAX_ITERATIONS,
) -> dict[str, Any]:
    """Compute nodal PV and EV hosting capacity via bracketed bisection on exact BFS.

    Args:
        feeder: Feeder specification dict.
        target_buses: Optional list of non-slack bus IDs to evaluate (default: all
            non-slack buses).
        tol_kw: Bisection convergence tolerance in kW (default ``1e-3``).
        max_search_kw: Upper search cap in kW (default ``1e6``).
        ev_power_factor: Inductive power factor in ``(0, 1]`` for EV charging loads
            (default ``1.0``).
        volt_var_enabled: When ``True``, evaluates PV hosting capacity with IEEE 1547 /
            EN 50549 Volt-Var reactive support AND compares against unity-PF baseline
            to report ``volt_var_uplift_kw`` and ``volt_var_uplift_pct``.
        volt_var_config: Optional dict overriding Volt-Var curve parameters.
        pf_tol_pu: Power-flow convergence tolerance in p.u.
        pf_max_iterations: Power-flow iteration cap.

    Returns:
        Dict with per-bus PV/EV hosting capacities, binding constraints, binding
        elements, Volt-Var uplift metrics, and feeder-level bottlenecks.
    """
    parsed = _parse_feeder(feeder)
    tol = _require_positive_float(tol_kw, "tol_kw")
    max_kw = _require_positive_float(max_search_kw, "max_search_kw")
    if max_kw <= tol:
        raise ValueError("max_search_kw must be strictly greater than tol_kw")
    ev_pf = _require_positive_float(ev_power_factor, "ev_power_factor")
    if ev_pf > 1.0:
        raise ValueError("ev_power_factor must be in (0.0, 1.0]")
    use_vv = _require_bool(volt_var_enabled, "volt_var_enabled")
    vv_params = _parse_volt_var_config(volt_var_config) if use_vv else None
    pf_tol = _require_positive_float(pf_tol_pu, "pf_tol_pu")
    pf_max_iter = _require_positive_int(pf_max_iterations, "pf_max_iterations")

    slack_id = parsed["slack_bus_id"]
    bus_id_to_idx = parsed["bus_id_to_idx"]

    if target_buses is None:
        eval_bus_ids = [bid for bid in parsed["input_bus_order"] if bid != slack_id]
    else:
        if not isinstance(target_buses, list) or len(target_buses) == 0:
            raise ValueError("target_buses must be a non-empty list of bus IDs")
        seen_targets: set[str] = set()
        eval_bus_ids = []
        for idx, raw_bid in enumerate(target_buses):
            bid = _require_non_empty_str(raw_bid, f"target_buses[{idx}]")
            if bid not in bus_id_to_idx:
                raise ValueError(f"Unknown target bus id: {bid!r}")
            if bid == slack_id:
                raise ValueError(
                    f"Cannot compute nodal hosting capacity on slack bus {slack_id!r}"
                )
            if bid in seen_targets:
                raise ValueError(f"Duplicate target bus id: {bid!r}")
            seen_targets.add(bid)
            eval_bus_ids.append(bid)

    ev_tan_phi = (
        math.sqrt(max(0.0, 1.0 - ev_pf * ev_pf)) / ev_pf if ev_pf < 1.0 else 0.0
    )

    base_eval = _evaluate_feasibility(
        parsed,
        parsed["p_load_kw"],
        parsed["q_load_kvar"],
        tol_pu=pf_tol,
        max_iterations=pf_max_iter,
    )

    buses_hc: dict[str, dict[str, Any]] = {}
    min_pv_kw: float | None = None
    bottleneck_pv_bus: str | None = None
    min_ev_kw: float | None = None
    bottleneck_ev_bus: str | None = None

    for bid in eval_bus_ids:
        b_idx = bus_id_to_idx[bid]

        pv_unity_kw, pv_unity_constraint, pv_unity_elem = (
            _bisect_nodal_hosting_capacity(
                parsed,
                b_idx,
                mode="pv",
                base_eval=base_eval,
                tol_kw=tol,
                max_search_kw=max_kw,
                ev_tan_phi=0.0,
                volt_var_params=None,
                pf_tol_pu=pf_tol,
                pf_max_iterations=pf_max_iter,
            )
        )

        pv_vv_kw: float | None = None
        uplift_kw: float | None = None
        uplift_pct: float | None = None

        if use_vv:
            pv_vv_val, pv_vv_constraint, pv_vv_elem = _bisect_nodal_hosting_capacity(
                parsed,
                b_idx,
                mode="pv",
                base_eval=base_eval,
                tol_kw=tol,
                max_search_kw=max_kw,
                ev_tan_phi=0.0,
                volt_var_params=vv_params,
                pf_tol_pu=pf_tol,
                pf_max_iterations=pf_max_iter,
            )
            pv_vv_kw = pv_vv_val
            pv_active_kw = pv_vv_val
            pv_binding_constraint = pv_vv_constraint
            pv_binding_elem = pv_vv_elem
            uplift_kw = _clean_zero(pv_vv_val - pv_unity_kw)
            if pv_unity_kw > 0.0:
                uplift_pct = _clean_zero((100.0 * uplift_kw) / pv_unity_kw)
            elif pv_vv_val == 0.0:
                uplift_pct = 0.0
            else:
                uplift_pct = None
        else:
            pv_active_kw = pv_unity_kw
            pv_binding_constraint = pv_unity_constraint
            pv_binding_elem = pv_unity_elem

        ev_kw, ev_constraint, ev_elem = _bisect_nodal_hosting_capacity(
            parsed,
            b_idx,
            mode="ev",
            base_eval=base_eval,
            tol_kw=tol,
            max_search_kw=max_kw,
            ev_tan_phi=ev_tan_phi,
            volt_var_params=None,
            pf_tol_pu=pf_tol,
            pf_max_iterations=pf_max_iter,
        )

        if min_pv_kw is None or pv_active_kw < min_pv_kw:
            min_pv_kw = pv_active_kw
            bottleneck_pv_bus = bid
        if min_ev_kw is None or ev_kw < min_ev_kw:
            min_ev_kw = ev_kw
            bottleneck_ev_bus = bid

        buses_hc[bid] = {
            "bus_id": bid,
            "pv_hosting_capacity_kw": pv_active_kw,
            "pv_binding_constraint": pv_binding_constraint,
            "pv_binding_element_id": pv_binding_elem,
            "pv_hosting_capacity_unity_pf_kw": pv_unity_kw,
            "pv_hosting_capacity_volt_var_kw": pv_vv_kw,
            "volt_var_uplift_kw": uplift_kw,
            "volt_var_uplift_pct": uplift_pct,
            "ev_hosting_capacity_kw": ev_kw,
            "ev_binding_constraint": ev_constraint,
            "ev_binding_element_id": ev_elem,
        }

    return {
        "slack_bus_id": slack_id,
        "base_case_converged": base_eval["converged"],
        "base_case_compliant": base_eval["feasible"],
        "volt_var_enabled": use_vv,
        "ev_power_factor": ev_pf,
        "tol_kw": tol,
        "buses": buses_hc,
        "min_pv_hosting_capacity_kw": min_pv_kw,
        "bottleneck_pv_bus_id": bottleneck_pv_bus,
        "min_ev_hosting_capacity_kw": min_ev_kw,
        "bottleneck_ev_bus_id": bottleneck_ev_bus,
    }


# ---------------------------------------------------------------------------
# Public API 4: Multi-Timestep Feeder Study
# ---------------------------------------------------------------------------
def _validate_profile_map(
    raw_map: Any,
    name: str,
    bus_id_to_idx: dict[str, int],
    *,
    non_negative: bool = False,
) -> dict[int, list[float]]:
    if raw_map is None:
        return {}
    if not isinstance(raw_map, dict):
        raise ValueError(f"profiles.{name} must be a dict")
    result: dict[int, list[float]] = {}
    for bid, raw_series in raw_map.items():
        if bid not in bus_id_to_idx:
            raise ValueError(f"Unknown bus id in profiles.{name}: {bid!r}")
        if not isinstance(raw_series, list) or len(raw_series) == 0:
            raise ValueError(f"profiles.{name}[{bid!r}] must be a non-empty list")
        cleaned: list[float] = []
        for t, val in enumerate(raw_series):
            num = (
                _require_non_negative_float(val, f"profiles.{name}[{bid!r}][{t}]")
                if non_negative
                else _require_finite_float(val, f"profiles.{name}[{bid!r}][{t}]")
            )
            cleaned.append(num)
        result[bus_id_to_idx[bid]] = cleaned
    return result


def evaluate_feeder_study(
    feeder: dict[str, Any],
    profiles: dict[str, Any],
    *,
    dt_hours: float = 1.0,
    volt_var_enabled: bool = False,
    volt_var_config: dict[str, Any] | None = None,
    include_timeseries: bool = False,
    tol_pu: float = _DEFAULT_TOL_PU,
    max_iterations: int = _DEFAULT_MAX_ITERATIONS,
    raise_on_non_convergence: bool = False,
) -> dict[str, Any]:
    """Run multi-timestep radial AC power-flow study (e.g. 8,760h or 35,040 steps).

    Args:
        feeder: Feeder specification dict.
        profiles: Dict with at least one of ``bus_loads_kw``, ``bus_q_kvar``, or
            ``bus_pv_kw`` mapping ``bus_id -> list[float]`` of identical length ``T``.
            Unlisted buses retain their static base loads from ``feeder["buses"]``.
            When ``bus_pv_kw`` is given, its non-negative generation is subtracted from
            active load at each step.
        dt_hours: Timestep duration in hours (e.g. ``1.0`` for hourly, ``0.25`` for
            15-min MTU).
        volt_var_enabled: Enable IEEE 1547 / EN 50549 Volt-Var control per step.
        volt_var_config: Optional dict overriding Volt-Var curve parameters.
        include_timeseries: Include per-step summary list in output (default ``False``).
        tol_pu: BFS voltage tolerance in p.u.
        max_iterations: BFS iteration cap per step.
        raise_on_non_convergence: When ``True``, raises ``ValueError`` if any step
            fails to converge.

    Returns:
        Dict with annual/horizon energy totals, technical losses, exact energy
        conservation check (``energy_reconciled``), EN 50160 & thermal violation
        counts, peak loadings, and per-bus / per-branch summaries.
    """
    parsed = _parse_feeder(feeder)
    if not isinstance(profiles, dict):
        raise ValueError("profiles must be a dict")
    dt = _require_positive_float(dt_hours, "dt_hours")
    use_vv = _require_bool(volt_var_enabled, "volt_var_enabled")
    vv_params = _parse_volt_var_config(volt_var_config) if use_vv else None
    keep_ts = _require_bool(include_timeseries, "include_timeseries")
    tol = _require_positive_float(tol_pu, "tol_pu")
    max_iter = _require_positive_int(max_iterations, "max_iterations")
    raise_nc = _require_bool(raise_on_non_convergence, "raise_on_non_convergence")

    bus_id_to_idx = parsed["bus_id_to_idx"]
    p_profiles = _validate_profile_map(
        profiles.get("bus_loads_kw"), "bus_loads_kw", bus_id_to_idx
    )
    q_profiles = _validate_profile_map(
        profiles.get("bus_q_kvar"), "bus_q_kvar", bus_id_to_idx
    )
    pv_profiles = _validate_profile_map(
        profiles.get("bus_pv_kw"), "bus_pv_kw", bus_id_to_idx, non_negative=True
    )

    lengths: set[int] = set()
    for mapping in (p_profiles, q_profiles, pv_profiles):
        for series in mapping.values():
            lengths.add(len(series))

    if len(lengths) == 0:
        raise ValueError(
            "profiles must provide at least one non-empty series in "
            "bus_loads_kw, bus_q_kvar, or bus_pv_kw"
        )
    if len(lengths) > 1:
        raise ValueError(
            f"All profile series must have the same length (got lengths {sorted(lengths)})"
        )
    n_steps = next(iter(lengths))

    n = parsed["n_buses"]
    bus_ids = parsed["bus_ids"]
    r_ohm = parsed["r_ohm"]
    i_max_a = parsed["i_max_a"]
    s_rated = parsed["s_rated_kva"]
    v_min_lim = parsed["v_min_pu"]
    v_max_lim = parsed["v_max_pu"]
    inv_v_ph_nom = 1.0 / parsed["v_ph_nom_v"]

    base_p = parsed["p_load_kw"]
    base_q = parsed["q_load_kvar"]

    # Energy accumulation lists for exact math.fsum at end of study
    slack_p_kwh_steps: list[float] = []
    slack_import_kwh_steps: list[float] = []
    slack_export_kwh_steps: list[float] = []
    net_load_kwh_steps: list[float] = []
    gross_load_kwh_steps: list[float] = []
    pv_gen_kwh_steps: list[float] = []
    loss_kwh_steps: list[float] = []
    injected_kwh_steps: list[float] = []
    q_slack_kvarh_steps: list[float] = []
    q_load_kvarh_steps: list[float] = []
    q_loss_kvarh_steps: list[float] = []

    branch_loss_steps: list[list[float]] = [[] for _ in range(n)]
    branch_max_i: list[float] = [0.0] * n
    branch_viol_steps: list[int] = [0] * n

    bus_v_min: list[float] = [float("inf")] * n
    bus_v_max: list[float] = [float("-inf")] * n
    bus_under_steps: list[int] = [0] * n
    bus_over_steps: list[int] = [0] * n

    global_v_min = float("inf")
    global_v_min_bus: str | None = None
    global_v_min_step: int | None = None
    global_v_max = float("-inf")
    global_v_max_bus: str | None = None
    global_v_max_step: int | None = None

    en50160_violation_steps = 0
    voltage_under_steps = 0
    voltage_over_steps = 0
    thermal_violation_steps = 0
    transformer_violation_steps = 0
    non_converged_steps = 0

    peak_branch_loading_pct: float | None = None
    peak_branch_id: str | None = None
    peak_branch_step: int | None = None

    peak_tx_loading_pct: float | None = None
    peak_tx_step: int | None = None
    peak_slack_kva = 0.0
    peak_loss_kw = 0.0
    total_iterations = 0
    converged_steps = 0
    max_iterations_used = 0

    timeseries_out: list[dict[str, Any]] = []
    prev_voltages: list[complex] | None = None

    p_step = list(base_p)
    q_step = list(base_q)
    pv_step: list[float] = [0.0] * n
    gross_step: list[float] = [0.0] * n
    pv_val_step: list[float] = [0.0] * n

    # Pre-index profile arrays and branch constants outside the timestep loop
    p_prof_arr: list[list[float] | None] = [p_profiles.get(i) for i in range(n)]
    q_prof_arr: list[list[float] | None] = [q_profiles.get(i) for i in range(n)]
    pv_prof_arr: list[list[float] | None] = [pv_profiles.get(i) for i in range(n)]
    branch_ids = parsed["branch_ids"]
    branch_loss_scale = [((3.0 * r_ohm[i]) / 1000.0) * dt for i in range(n)]

    for t in range(n_steps):
        for i in range(n):
            p_arr = p_prof_arr[i]
            p_gross = p_arr[t] if p_arr is not None else base_p[i]
            pv_arr = pv_prof_arr[i]
            pv_val = pv_arr[t] if pv_arr is not None else 0.0
            q_arr = q_prof_arr[i]
            p_net = p_gross - pv_val
            gross_step[i] = p_gross
            pv_val_step[i] = pv_val
            p_step[i] = p_net
            q_step[i] = q_arr[t] if q_arr is not None else base_q[i]
            if use_vv:
                pv_step[i] = (
                    pv_val
                    if pv_arr is not None
                    else (max(0.0, -p_net) if i > 0 else 0.0)
                )

        kernel = _run_bfs_kernel(
            parsed,
            p_step,
            q_step,
            tol_pu=tol,
            max_iterations=max_iter,
            volt_var_params=vv_params,
            pv_cap_kw=pv_step if use_vv else None,
            initial_voltages=prev_voltages,
        )

        if not kernel["converged"]:
            if raise_nc:
                if kernel["voltage_collapse"]:
                    raise ValueError(
                        f"Feeder study failed to converge at step {t} "
                        f"(voltage collapse near bus {kernel['collapse_bus_id']!r})"
                    )
                raise ValueError(
                    f"Feeder study failed to converge at step {t} within "
                    f"{kernel['iterations']} iterations "
                    f"(max_delta_pu={kernel['max_delta_pu']})"
                )
            non_converged_steps += 1
            prev_voltages = None
            if keep_ts:
                timeseries_out.append(
                    {
                        "step": t,
                        "converged": False,
                        "v_min_pu": None,
                        "v_max_pu": None,
                        "p_slack_kw": None,
                        "p_loss_kw": None,
                        "s_slack_kva": None,
                    }
                )
            continue

        step_iters = kernel["iterations"]
        total_iterations += step_iters
        converged_steps += 1
        if step_iters > max_iterations_used:
            max_iterations_used = step_iters

        prev_voltages = kernel["voltages_ph"]
        voltages = kernel["voltages_ph"]
        i_re = kernel["i_branch_re"]
        i_im = kernel["i_branch_im"]

        step_v_min = float("inf")
        step_v_max = float("-inf")
        step_under = False
        step_over = False

        for i in range(n):
            v_pu = abs(voltages[i]) * inv_v_ph_nom
            if v_pu < bus_v_min[i]:
                bus_v_min[i] = v_pu
            if v_pu > bus_v_max[i]:
                bus_v_max[i] = v_pu
            if v_pu < step_v_min:
                step_v_min = v_pu
            if v_pu > step_v_max:
                step_v_max = v_pu
            if v_pu < global_v_min:
                global_v_min = v_pu
                global_v_min_bus = bus_ids[i]
                global_v_min_step = t
            if v_pu > global_v_max:
                global_v_max = v_pu
                global_v_max_bus = bus_ids[i]
                global_v_max_step = t
            if v_pu < v_min_lim:
                bus_under_steps[i] += 1
                step_under = True
            if v_pu > v_max_lim:
                bus_over_steps[i] += 1
                step_over = True

        if step_under:
            voltage_under_steps += 1
        if step_over:
            voltage_over_steps += 1
        if step_under or step_over:
            en50160_violation_steps += 1

        step_thermal_viol = False
        for i in range(1, n):
            i_sq = i_re[i] * i_re[i] + i_im[i] * i_im[i]
            i_mag = math.sqrt(i_sq)
            if i_mag > branch_max_i[i]:
                branch_max_i[i] = i_mag
            branch_loss_steps[i].append(i_sq * branch_loss_scale[i])
            lim = i_max_a[i]
            if lim is not None:
                loading = (100.0 * i_mag) / lim
                if peak_branch_loading_pct is None or loading > peak_branch_loading_pct:
                    peak_branch_loading_pct = loading
                    peak_branch_id = branch_ids[i]
                    peak_branch_step = t
                if i_mag > lim:
                    branch_viol_steps[i] += 1
                    step_thermal_viol = True

        if step_thermal_viol:
            thermal_violation_steps += 1

        s_slack = kernel["s_slack_kva"]
        if s_slack > peak_slack_kva:
            peak_slack_kva = s_slack
        if s_rated is not None:
            tx_loading = (100.0 * s_slack) / s_rated
            if peak_tx_loading_pct is None or tx_loading > peak_tx_loading_pct:
                peak_tx_loading_pct = tx_loading
                peak_tx_step = t
            if s_slack > s_rated:
                transformer_violation_steps += 1

        p_slack = kernel["p_slack_kw"]
        p_loss = kernel["p_total_loss_kw"]
        if p_loss > peak_loss_kw:
            peak_loss_kw = p_loss

        slack_p_kwh_steps.append(p_slack * dt)
        slack_import_kwh_steps.append(max(0.0, p_slack) * dt)
        slack_export_kwh_steps.append(max(0.0, -p_slack) * dt)
        net_load_kwh_steps.append(kernel["p_total_load_kw"] * dt)
        gross_load_kwh_steps.append(math.fsum(gross_step) * dt)
        pv_gen_kwh_steps.append(math.fsum(pv_val_step) * dt)
        loss_kwh_steps.append(p_loss * dt)
        injected_terms = [max(0.0, p_slack)]
        for p_net in p_step:
            if p_net < 0.0:
                injected_terms.append(-p_net)
        injected_kwh_steps.append(math.fsum(injected_terms) * dt)
        q_slack_kvarh_steps.append(kernel["q_slack_kvar"] * dt)
        q_load_kvarh_steps.append(kernel["q_total_load_kvar"] * dt)
        q_loss_kvarh_steps.append(kernel["q_total_loss_kvar"] * dt)

        if keep_ts:
            timeseries_out.append(
                {
                    "step": t,
                    "converged": True,
                    "v_min_pu": step_v_min,
                    "v_max_pu": step_v_max,
                    "p_slack_kw": p_slack,
                    "p_loss_kw": p_loss,
                    "s_slack_kva": s_slack,
                }
            )

    slack_energy_kwh = _clean_zero(math.fsum(slack_p_kwh_steps))
    slack_import_kwh = _clean_zero(math.fsum(slack_import_kwh_steps))
    slack_export_kwh = _clean_zero(math.fsum(slack_export_kwh_steps))
    net_load_energy_kwh = _clean_zero(math.fsum(net_load_kwh_steps))
    gross_load_energy_kwh = _clean_zero(math.fsum(gross_load_kwh_steps))
    pv_generation_kwh = _clean_zero(math.fsum(pv_gen_kwh_steps))
    loss_kwh = _clean_zero(math.fsum(loss_kwh_steps))
    total_injected_kwh = _clean_zero(math.fsum(injected_kwh_steps))
    q_slack_kvarh = _clean_zero(math.fsum(q_slack_kvarh_steps))
    q_load_kvarh = _clean_zero(math.fsum(q_load_kvarh_steps))
    q_loss_kvarh = _clean_zero(math.fsum(q_loss_kvarh_steps))

    loss_pct = (
        (100.0 * loss_kwh / total_injected_kwh) if total_injected_kwh > 0.0 else 0.0
    )

    p_expected_kwh = net_load_energy_kwh + loss_kwh
    q_expected_kvarh = q_load_kvarh + q_loss_kvarh
    p_energy_scale = max(
        abs(slack_energy_kwh),
        slack_import_kwh + slack_export_kwh,
        abs(net_load_energy_kwh),
        abs(gross_load_energy_kwh),
        pv_generation_kwh,
        abs(loss_kwh),
        1.0,
    )
    q_energy_scale = max(
        abs(q_slack_kvarh),
        abs(q_load_kvarh),
        abs(q_loss_kvarh),
        1.0,
    )
    reconcile_tol = 1e-9 if tol <= _DEFAULT_TOL_PU else max(1e-9, 100.0 * tol)
    all_converged = non_converged_steps == 0
    energy_reconciled = (
        all_converged
        and _is_close_scaled(
            slack_energy_kwh, p_expected_kwh, p_energy_scale, rel_tol=reconcile_tol
        )
        and _is_close_scaled(
            q_slack_kvarh, q_expected_kvarh, q_energy_scale, rel_tol=reconcile_tol
        )
    )

    compliant_v_steps = n_steps - en50160_violation_steps - non_converged_steps
    en50160_compliance_pct = (100.0 * compliant_v_steps) / n_steps

    per_bus_summary: dict[str, dict[str, Any]] = {}
    for bid in parsed["input_bus_order"]:
        idx = bus_id_to_idx[bid]
        has_obs = bus_v_min[idx] <= bus_v_max[idx]
        per_bus_summary[bid] = {
            "v_min_pu": bus_v_min[idx] if has_obs else None,
            "v_max_pu": bus_v_max[idx] if has_obs else None,
            "under_voltage_steps": bus_under_steps[idx],
            "over_voltage_steps": bus_over_steps[idx],
        }

    per_branch_summary: list[dict[str, Any]] = []
    for i in range(1, n):
        lim = i_max_a[i]
        max_loading = (100.0 * branch_max_i[i] / lim) if lim is not None else None
        per_branch_summary.append(
            {
                "id": parsed["branch_ids"][i],
                "from_bus": parsed["branch_from_bus"][i],
                "to_bus": parsed["branch_to_bus"][i],
                "max_i_mag_a": branch_max_i[i],
                "max_loading_pct": max_loading,
                "loss_kwh": _clean_zero(math.fsum(branch_loss_steps[i])),
                "violation_steps": branch_viol_steps[i],
            }
        )

    result: dict[str, Any] = {
        "n_steps": n_steps,
        "dt_hours": dt,
        "horizon_hours": n_steps * dt,
        "all_converged": all_converged,
        "non_converged_steps": non_converged_steps,
        "max_iterations_used": max_iterations_used,
        "mean_iterations": (
            total_iterations / converged_steps if converged_steps > 0 else 0.0
        ),
        "slack_energy_kwh": slack_energy_kwh,
        "slack_import_kwh": slack_import_kwh,
        "slack_export_kwh": slack_export_kwh,
        "net_load_energy_kwh": net_load_energy_kwh,
        "gross_load_energy_kwh": gross_load_energy_kwh,
        "pv_generation_kwh": pv_generation_kwh,
        "loss_kwh": loss_kwh,
        "loss_pct": loss_pct,
        "q_slack_kvarh": q_slack_kvarh,
        "q_load_kvarh": q_load_kvarh,
        "q_loss_kvarh": q_loss_kvarh,
        "energy_balance_error_kwh": _clean_zero(slack_energy_kwh - p_expected_kwh),
        "q_energy_balance_error_kvarh": _clean_zero(q_slack_kvarh - q_expected_kvarh),
        "energy_reconciled": energy_reconciled,
        "v_min_pu": global_v_min if global_v_min_bus is not None else None,
        "v_min_bus_id": global_v_min_bus,
        "v_min_step": global_v_min_step,
        "v_max_pu": global_v_max if global_v_max_bus is not None else None,
        "v_max_bus_id": global_v_max_bus,
        "v_max_step": global_v_max_step,
        "en50160_violation_steps": en50160_violation_steps,
        "voltage_under_steps": voltage_under_steps,
        "voltage_over_steps": voltage_over_steps,
        "en50160_compliance_pct": en50160_compliance_pct,
        "thermal_violation_steps": thermal_violation_steps,
        "transformer_violation_steps": transformer_violation_steps,
        "peak_branch_loading_pct": peak_branch_loading_pct,
        "peak_branch_id": peak_branch_id,
        "peak_branch_step": peak_branch_step,
        "peak_transformer_loading_pct": peak_tx_loading_pct,
        "peak_transformer_step": peak_tx_step,
        "peak_slack_kva": peak_slack_kva,
        "peak_loss_kw": peak_loss_kw,
        "per_bus_summary": per_bus_summary,
        "per_branch_summary": per_branch_summary,
    }
    if keep_ts:
        result["timeseries"] = timeseries_out
    return result
