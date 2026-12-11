"""Active distribution network OLTC tap-changer, DER Volt-Var, and CVR engine.

Pure calculation module (stdlib-only, dict in / dict out, zero DB/network/I/O
side effects, ``math.fsum`` for all summations — zero bare ``sum()``).

Implements three tightly coupled layers for active LV/MV radial distribution
networks:

1. **Radial LinDistFlow Physics & ZIP CVR Load Model**
   - Strict tree topology validation (single slack root, connected, acyclic,
     strictly positive branch R and X, non-negative thermal ratings).
   - Exact O(N) backward-forward radial LinDistFlow voltage profile
     (:math:`V_i^2` and :math:`V_i = \\sqrt{\\max(V_i^2, \\epsilon)}`), branch
     active/reactive flows, and sending-end :math:`I^2 R` / :math:`I^2 X`
     losses.
   - Voltage-dependent ZIP loads (:math:`P(V) = P_0 (Z_p (V/V_0)^2 + I_p (V/V_0)
     + P_p)` and :math:`Q(V)`) with exact Conservation Voltage Reduction (CVR)
     factor and kW/kWh savings.

2. **IEEE 1547-2018 / EN 50549 DER Inverter Volt-Var & Volt-Watt Equilibrium**
   - Piecewise-linear Category B Volt-Var deadband/droop curve
     (:math:`V_1 < V_2 \\le V_3 < V_4`, :math:`Q_{\\max}`) and optional
     Volt-Watt curtailment (:math:`V_{\\text{vw1}} < V_{\\text{vw2}}`) with
     apparent-power circle limit :math:`Q_{\\text{circle}} = \\sqrt{\\max(0,
     S_{\\text{rated}}^2 - P^2)}`.
   - Coupled fixed-point equilibrium solver combining Lipschitz-bounded damped
     Picard contraction, safeguarded Anderson acceleration, and damped
     semismooth Newton-Picard fallback, with explicit post-solve self-consistency
     verification (:math:`\\|T(V^*) - V^*\\|_\\infty < 10^{-10}` pu).

3. **Exact Discrete OLTC Tap-Changer Dynamic Programming**
   - Globally optimal discrete tap trajectory over ``(t, tap, switches_used)``
     handling tap-switching wear cost (EUR/step), horizon and/or daily switching
     budgets, per-interval max tap step limits, voltage violation penalties,
     thermal overload penalties, line losses, DER curtailment, and CVR load
     energy costs.
   - Unconditional baseline dominance against fixed-tap operation
     (:math:`k_t = k_{\\text{init}}`) plus passive unity-power-factor reference.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level default constants
# ---------------------------------------------------------------------------
_DEFAULT_BASE_KVA: float = 1000.0
_DEFAULT_BASE_KV: float = 0.4
_DEFAULT_V_NOM_PU: float = 1.0
_DEFAULT_V_MIN_PU: float = 0.95
_DEFAULT_V_MAX_PU: float = 1.05
_DEFAULT_EN50160_V_MIN_PU: float = 0.90
_DEFAULT_EN50160_V_MAX_PU: float = 1.10

# IEEE 1547-2018 Category B defaults
_DEFAULT_VV_V1_PU: float = 0.92
_DEFAULT_VV_V2_PU: float = 0.98
_DEFAULT_VV_V3_PU: float = 1.02
_DEFAULT_VV_V4_PU: float = 1.08
_DEFAULT_VV_Q_MAX_PU: float = 0.44

_DEFAULT_VW_V1_PU: float = 1.06
_DEFAULT_VW_V2_PU: float = 1.10
_DEFAULT_VW_P_MIN_PU: float = 0.0

# OLTC and economic defaults
_DEFAULT_TAP_MIN: int = -8
_DEFAULT_TAP_MAX: int = 8
_DEFAULT_TAP_INIT: int = 0
_DEFAULT_TAP_STEP_PU: float = 0.00625
_DEFAULT_TAP_WEAR_COST_EUR: float = 0.25
_DEFAULT_ENERGY_PRICE_EUR_PER_KWH: float = 0.20
_DEFAULT_VOLTAGE_PENALTY_EUR_PER_PU_H: float = 5000.0
_DEFAULT_THERMAL_PENALTY_EUR_PER_KVA_H: float = 0.0
_DEFAULT_DT_HOURS: float = 1.0

# Fixed-point solver defaults
_DEFAULT_TOL_PU: float = 1e-12
_DEFAULT_MAX_ITERATIONS: int = 500
_MIN_VOLTAGE_SQ_FLOOR: float = 1e-12
_ZIP_SUM_TOL: float = 1e-9
_INF: float = float("inf")


# ---------------------------------------------------------------------------
# Strict numeric validation helpers
# ---------------------------------------------------------------------------
def _as_finite_float(value: Any, name: str) -> float:
    """Validate that ``value`` is a finite real number (not ``bool``)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _as_positive_float(value: Any, name: str) -> float:
    """Validate that ``value`` is strictly positive and finite."""
    result = _as_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {result}")
    return result


def _as_non_negative_float(value: Any, name: str) -> float:
    """Validate that ``value`` is non-negative and finite."""
    result = _as_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0, got {result}")
    return result


def _as_int(value: Any, name: str) -> int:
    """Validate that ``value`` is an integer (not ``bool``)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return int(value)


def _as_non_negative_int(value: Any, name: str) -> int:
    """Validate that ``value`` is a non-negative integer."""
    result = _as_int(value, name)
    if result < 0:
        raise ValueError(f"{name} must be >= 0, got {result}")
    return result


def _as_bool(value: Any, name: str) -> bool:
    """Validate that ``value`` is a boolean."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _parse_zip_coeffs(
    spec: dict[str, Any] | None,
    name: str,
) -> tuple[float, float, float]:
    """Validate ZIP coefficients ``(z, i, p)`` >= 0 summing to 1.0."""
    if spec is None:
        return (0.0, 0.0, 1.0)
    if not isinstance(spec, dict):
        raise ValueError(f"{name} must be a dict with keys 'z', 'i', 'p'")
    z_val = _as_non_negative_float(spec.get("z", 0.0), f"{name}.z")
    i_val = _as_non_negative_float(spec.get("i", 0.0), f"{name}.i")
    p_val = _as_non_negative_float(spec.get("p", 0.0), f"{name}.p")
    total = math.fsum((z_val, i_val, p_val))
    if abs(total - 1.0) > _ZIP_SUM_TOL:
        raise ValueError(
            f"{name} coefficients (z={z_val}, i={i_val}, p={p_val}) must sum to 1.0, got {total}"
        )
    return (z_val, i_val, p_val)


# ---------------------------------------------------------------------------
# Internal compiled structures (fast flat arrays, never exposed mutably)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _CompiledInverter:
    s_rated_kva: float
    p_rated_kw: float
    p_avail_kw: float
    volt_var_enabled: bool
    v1_pu: float
    v2_pu: float
    v3_pu: float
    v4_pu: float
    q_cap_kvar: float
    volt_watt_enabled: bool
    v_vw1_pu: float
    v_vw2_pu: float
    p_min_pu: float


@dataclass(frozen=True)
class _CompiledLoad:
    p0_kw: float
    q0_kvar: float
    v0_pu: float
    z_p: float
    i_p: float
    p_p: float
    z_q: float
    i_q: float
    p_q: float


@dataclass(frozen=True)
class _CompiledFeeder:
    base_kva: float
    base_kv: float
    slack_bus: str
    bus_ids: tuple[str, ...]  # index 0 is always slack
    bus_index: dict[str, int]
    parent: tuple[int, ...]  # parent[0] = -1
    children: tuple[tuple[int, ...], ...]
    depth: tuple[int, ...]
    branch_ids: tuple[str, ...]  # indexed by child bus idx (branch_ids[0] = "")
    r_pu: tuple[float, ...]  # indexed by child bus idx (r_pu[0] = 0.0)
    x_pu: tuple[float, ...]  # indexed by child bus idx (x_pu[0] = 0.0)
    s_max_kva: tuple[float, ...]  # indexed by child bus idx (s_max_kva[0] = 0.0)
    bus_v0_pu: tuple[float, ...]
    bus_zip_p: tuple[tuple[float, float, float], ...]
    bus_zip_q: tuple[tuple[float, float, float], ...]
    bus_v_min_pu: tuple[float | None, ...]
    bus_v_max_pu: tuple[float | None, ...]


@dataclass(frozen=True)
class _EquilibriumCore:
    converged: bool
    iterations: int
    max_residual_pu: float
    lipschitz_bound: float
    damping_alpha: float
    estimated_contraction_factor: float
    voltage_collapse: bool
    v_slack_pu: float
    v_pu: list[float]
    u_pu: list[float]
    p_load_kw: list[float]
    q_load_kvar: list[float]
    p_der_kw: list[float]
    q_der_kvar: list[float]
    p_curt_kw: list[float]
    p_flow_pu: list[float]
    q_flow_pu: list[float]
    i_sq_pu: list[float]
    p_loss_kw: list[float]
    q_loss_kvar: list[float]
    overload_kva: list[float]


# ---------------------------------------------------------------------------
# Topology compilation & strict validation
# ---------------------------------------------------------------------------
def _compile_feeder(network: dict[str, Any]) -> _CompiledFeeder:
    """Strictly validate radial tree topology and compile into flat arrays."""
    if not isinstance(network, dict):
        raise ValueError("network must be a dict")

    if "base_mva" in network and "base_kva" in network:
        base_kva = _as_positive_float(network["base_kva"], "network.base_kva")
        base_mva = _as_positive_float(network["base_mva"], "network.base_mva")
        if abs(base_kva - base_mva * 1000.0) > 1e-6 * max(1.0, base_kva):
            raise ValueError(
                f"Conflicting base_kva ({base_kva}) and base_mva ({base_mva})"
            )
    elif "base_mva" in network:
        base_kva = _as_positive_float(network["base_mva"], "network.base_mva") * 1000.0
    else:
        base_kva = _as_positive_float(
            network.get("base_kva", _DEFAULT_BASE_KVA), "network.base_kva"
        )

    base_kv = _as_positive_float(
        network.get("base_kv", _DEFAULT_BASE_KV), "network.base_kv"
    )
    z_base_ohm = (base_kv * base_kv * 1000.0) / base_kva

    default_zip_p = _parse_zip_coeffs(network.get("default_zip_p"), "default_zip_p")
    default_zip_q = _parse_zip_coeffs(network.get("default_zip_q"), "default_zip_q")

    raw_buses = network.get("buses")
    if not isinstance(raw_buses, list) or len(raw_buses) == 0:
        raise ValueError("network.buses must be a non-empty list")

    bus_meta: dict[str, dict[str, Any]] = {}
    slack_candidates: list[str] = []

    for idx, raw_bus in enumerate(raw_buses):
        if isinstance(raw_bus, str):
            bus_id = raw_bus.strip()
            bus_dict: dict[str, Any] = {"id": bus_id}
        elif isinstance(raw_bus, dict):
            raw_id = raw_bus.get("id")
            if not isinstance(raw_id, str) or not raw_id.strip():
                raise ValueError(f"buses[{idx}].id must be a non-empty string")
            bus_id = raw_id.strip()
            bus_dict = raw_bus
        else:
            raise ValueError(f"buses[{idx}] must be a dict or bus id string")

        if not bus_id:
            raise ValueError(f"buses[{idx}].id must be a non-empty string")
        if bus_id in bus_meta:
            raise ValueError(f"Duplicate bus id: {bus_id!r}")

        is_slack = _as_bool(
            bus_dict.get("is_slack", False), f"buses[{bus_id}].is_slack"
        )
        if is_slack:
            slack_candidates.append(bus_id)

        v0_pu = _as_positive_float(
            bus_dict.get("v0_pu", _DEFAULT_V_NOM_PU), f"buses[{bus_id}].v0_pu"
        )
        zip_p = (
            _parse_zip_coeffs(bus_dict["zip_p"], f"buses[{bus_id}].zip_p")
            if "zip_p" in bus_dict and bus_dict["zip_p"] is not None
            else default_zip_p
        )
        zip_q = (
            _parse_zip_coeffs(bus_dict["zip_q"], f"buses[{bus_id}].zip_q")
            if "zip_q" in bus_dict and bus_dict["zip_q"] is not None
            else default_zip_q
        )
        v_min = (
            _as_positive_float(bus_dict["v_min_pu"], f"buses[{bus_id}].v_min_pu")
            if bus_dict.get("v_min_pu") is not None
            else None
        )
        v_max = (
            _as_positive_float(bus_dict["v_max_pu"], f"buses[{bus_id}].v_max_pu")
            if bus_dict.get("v_max_pu") is not None
            else None
        )
        if v_min is not None and v_max is not None and v_min >= v_max:
            raise ValueError(
                f"buses[{bus_id}] requires v_min_pu < v_max_pu, got {v_min} >= {v_max}"
            )

        bus_meta[bus_id] = {
            "v0_pu": v0_pu,
            "zip_p": zip_p,
            "zip_q": zip_q,
            "v_min_pu": v_min,
            "v_max_pu": v_max,
        }

    explicit_slack = network.get("slack_bus")
    if explicit_slack is not None:
        if (
            not isinstance(explicit_slack, str)
            or explicit_slack.strip() not in bus_meta
        ):
            raise ValueError(
                f"network.slack_bus {explicit_slack!r} is not present in network.buses"
            )
        slack_bus = explicit_slack.strip()
        if slack_candidates and (
            len(slack_candidates) > 1 or slack_candidates[0] != slack_bus
        ):
            raise ValueError(
                f"Conflicting slack bus declarations: slack_bus={slack_bus!r}, "
                f"is_slack buses={slack_candidates!r}"
            )
    else:
        if len(slack_candidates) != 1:
            raise ValueError(
                f"Radial network must have exactly one slack bus, found {len(slack_candidates)}"
            )
        slack_bus = slack_candidates[0]

    raw_branches = network.get("branches", [])
    if not isinstance(raw_branches, list):
        raise ValueError("network.branches must be a list")

    num_buses = len(bus_meta)
    num_branches = len(raw_branches)

    adjacency: dict[str, list[tuple[str, str, float, float, float]]] = {
        bid: [] for bid in bus_meta
    }
    seen_branch_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()

    for idx, br in enumerate(raw_branches):
        if not isinstance(br, dict):
            raise ValueError(f"branches[{idx}] must be a dict")
        raw_from = br.get("from_bus")
        raw_to = br.get("to_bus")
        if not isinstance(raw_from, str) or raw_from.strip() not in bus_meta:
            raise ValueError(f"branches[{idx}].from_bus {raw_from!r} not in buses")
        if not isinstance(raw_to, str) or raw_to.strip() not in bus_meta:
            raise ValueError(f"branches[{idx}].to_bus {raw_to!r} not in buses")
        u_bus = raw_from.strip()
        v_bus = raw_to.strip()
        if u_bus == v_bus:
            raise ValueError(f"branches[{idx}] is a self-loop on bus {u_bus!r}")

        pair = (u_bus, v_bus) if u_bus < v_bus else (v_bus, u_bus)
        if pair in seen_pairs:
            raise ValueError(
                f"Parallel branch / cycle detected between {u_bus!r} and {v_bus!r}"
            )
        seen_pairs.add(pair)

        raw_br_id = br.get("id")
        if raw_br_id is None:
            br_id = f"{u_bus}->{v_bus}"
        elif isinstance(raw_br_id, str) and raw_br_id.strip():
            br_id = raw_br_id.strip()
        else:
            raise ValueError(f"branches[{idx}].id must be a non-empty string")
        if br_id in seen_branch_ids:
            raise ValueError(f"Duplicate branch id: {br_id!r}")
        seen_branch_ids.add(br_id)

        has_pu = "r_pu" in br or "x_pu" in br
        has_ohm = "r_ohm" in br or "x_ohm" in br
        if has_pu and has_ohm:
            raise ValueError(
                f"branches[{br_id}] must specify either (r_pu, x_pu) or (r_ohm, x_ohm), not both"
            )
        if has_pu:
            if "r_pu" not in br or "x_pu" not in br:
                raise ValueError(f"branches[{br_id}] must specify both r_pu and x_pu")
            r_pu = _as_positive_float(br["r_pu"], f"branches[{br_id}].r_pu")
            x_pu = _as_positive_float(br["x_pu"], f"branches[{br_id}].x_pu")
        elif has_ohm:
            if "r_ohm" not in br or "x_ohm" not in br:
                raise ValueError(f"branches[{br_id}] must specify both r_ohm and x_ohm")
            r_ohm = _as_positive_float(br["r_ohm"], f"branches[{br_id}].r_ohm")
            x_ohm = _as_positive_float(br["x_ohm"], f"branches[{br_id}].x_ohm")
            r_pu = r_ohm / z_base_ohm
            x_pu = x_ohm / z_base_ohm
        else:
            raise ValueError(
                f"branches[{br_id}] must specify positive (r_pu, x_pu) or (r_ohm, x_ohm)"
            )

        s_max_kva = _as_non_negative_float(
            br.get("s_max_kva", 0.0), f"branches[{br_id}].s_max_kva"
        )

        adjacency[u_bus].append((v_bus, br_id, r_pu, x_pu, s_max_kva))
        adjacency[v_bus].append((u_bus, br_id, r_pu, x_pu, s_max_kva))

    if num_branches > num_buses - 1:
        raise ValueError(
            f"Network contains cycle(s): {num_branches} branches for {num_buses} buses"
        )
    if num_branches < num_buses - 1:
        raise ValueError(
            f"Network is disconnected: {num_branches} branches for {num_buses} buses"
        )

    # BFS from slack root to verify connectivity, acyclicity, and orient edges
    order_ids: list[str] = [slack_bus]
    bus_index: dict[str, int] = {slack_bus: 0}
    parent_list: list[int] = [-1]
    children_lists: list[list[int]] = [[]]
    depth_list: list[int] = [0]
    branch_id_list: list[str] = [""]
    r_list: list[float] = [0.0]
    x_list: list[float] = [0.0]
    s_max_list: list[float] = [0.0]

    queue: deque[int] = deque([0])
    while queue:
        p_idx = queue.popleft()
        p_id = order_ids[p_idx]
        for nb_id, br_id, r_val, x_val, s_val in adjacency[p_id]:
            if nb_id in bus_index:
                nb_idx = bus_index[nb_id]
                if nb_idx != parent_list[p_idx]:
                    raise ValueError(
                        f"Cycle detected involving branch {br_id!r} ({p_id!r} - {nb_id!r})"
                    )
                continue
            c_idx = len(order_ids)
            order_ids.append(nb_id)
            bus_index[nb_id] = c_idx
            parent_list.append(p_idx)
            children_lists[p_idx].append(c_idx)
            children_lists.append([])
            depth_list.append(depth_list[p_idx] + 1)
            branch_id_list.append(br_id)
            r_list.append(r_val)
            x_list.append(x_val)
            s_max_list.append(s_val)
            queue.append(c_idx)

    if len(order_ids) != num_buses:
        unreachable = sorted(bid for bid in bus_meta if bid not in bus_index)
        raise ValueError(
            f"Network is disconnected: buses unreachable from slack {slack_bus!r}: {unreachable}"
        )

    return _CompiledFeeder(
        base_kva=base_kva,
        base_kv=base_kv,
        slack_bus=slack_bus,
        bus_ids=tuple(order_ids),
        bus_index=bus_index,
        parent=tuple(parent_list),
        children=tuple(tuple(ch) for ch in children_lists),
        depth=tuple(depth_list),
        branch_ids=tuple(branch_id_list),
        r_pu=tuple(r_list),
        x_pu=tuple(x_list),
        s_max_kva=tuple(s_max_list),
        bus_v0_pu=tuple(float(bus_meta[bid]["v0_pu"]) for bid in order_ids),
        bus_zip_p=tuple(bus_meta[bid]["zip_p"] for bid in order_ids),
        bus_zip_q=tuple(bus_meta[bid]["zip_q"] for bid in order_ids),
        bus_v_min_pu=tuple(bus_meta[bid]["v_min_pu"] for bid in order_ids),
        bus_v_max_pu=tuple(bus_meta[bid]["v_max_pu"] for bid in order_ids),
    )


def validate_radial_network(network: dict[str, Any]) -> dict[str, Any]:
    """Validate radial feeder topology and return oriented tree metadata.

    Args:
        network: Radial distribution network dict with ``buses`` (containing
            one slack bus via ``slack_bus`` or ``is_slack=True``), ``branches``
            (positive ``r_pu``/``x_pu`` or ``r_ohm``/``x_ohm``, non-negative
            ``s_max_kva``), and optional ``base_kva`` (default 1000 kVA),
            ``base_kv`` (default 0.4 kV), and default ZIP coefficients.

    Returns:
        Dict describing the validated radial tree: ``valid``, ``slack_bus``,
        ``bus_count``, ``branch_count``, ``base_kva``, ``base_kv``,
        ``topological_order``, ``parent_map``, ``depth_map``, ``max_depth``,
        and ``branches_oriented``.
    """
    feeder = _compile_feeder(network)
    parent_map: dict[str, str | None] = {
        feeder.bus_ids[i]: (
            None if feeder.parent[i] < 0 else feeder.bus_ids[feeder.parent[i]]
        )
        for i in range(len(feeder.bus_ids))
    }
    depth_map: dict[str, int] = {
        feeder.bus_ids[i]: feeder.depth[i] for i in range(len(feeder.bus_ids))
    }
    branches_oriented: list[dict[str, Any]] = [
        {
            "id": feeder.branch_ids[i],
            "from_bus": feeder.bus_ids[feeder.parent[i]],
            "to_bus": feeder.bus_ids[i],
            "r_pu": feeder.r_pu[i],
            "x_pu": feeder.x_pu[i],
            "s_max_kva": feeder.s_max_kva[i],
        }
        for i in range(1, len(feeder.bus_ids))
    ]
    return {
        "valid": True,
        "slack_bus": feeder.slack_bus,
        "bus_count": len(feeder.bus_ids),
        "branch_count": len(feeder.bus_ids) - 1,
        "base_kva": feeder.base_kva,
        "base_kv": feeder.base_kv,
        "topological_order": list(feeder.bus_ids),
        "parent_map": parent_map,
        "depth_map": depth_map,
        "max_depth": max(feeder.depth),
        "branches_oriented": branches_oriented,
    }


# ---------------------------------------------------------------------------
# ZIP CVR load model
# ---------------------------------------------------------------------------
def _zip_eval_scalar(
    p0: float,
    v_pu: float,
    v0_pu: float,
    z_c: float,
    i_c: float,
    p_c: float,
) -> tuple[float, float]:
    """Return ``(P(V), dP/dV)`` for a single ZIP load component."""
    ratio = v_pu / v0_pu
    val = p0 * math.fsum((z_c * ratio * ratio, i_c * ratio, p_c))
    deriv = p0 * math.fsum((2.0 * z_c * ratio, i_c)) / v0_pu
    return (val, deriv)


def evaluate_zip_load(load_spec: dict[str, Any]) -> dict[str, Any]:
    """Evaluate voltage-dependent ZIP active/reactive load and CVR factors.

    Args:
        load_spec: Dict containing ``p0_kw`` (kW), ``v_pu`` (pu > 0), optional
            ``q0_kvar`` (kvar, default 0.0), ``v0_pu`` (pu > 0, default 1.0),
            and ``zip_p`` / ``zip_q`` dicts ``{"z": ..., "i": ..., "p": ...}``.

    Returns:
        Dict with ``p_kw``, ``q_kvar``, ``delta_p_kw``, ``cvr_savings_kw``,
        ``cvr_factor_p``, ``cvr_factor_q``, ``theoretical_cvr_factor_p``,
        and ``theoretical_cvr_factor_q``.
    """
    if not isinstance(load_spec, dict):
        raise ValueError("load_spec must be a dict")
    p0_kw = _as_finite_float(load_spec.get("p0_kw", 0.0), "load_spec.p0_kw")
    q0_kvar = _as_finite_float(load_spec.get("q0_kvar", 0.0), "load_spec.q0_kvar")
    v_pu = _as_positive_float(load_spec["v_pu"], "load_spec.v_pu")
    v0_pu = _as_positive_float(
        load_spec.get("v0_pu", _DEFAULT_V_NOM_PU), "load_spec.v0_pu"
    )
    z_p, i_p, p_p = _parse_zip_coeffs(load_spec.get("zip_p"), "load_spec.zip_p")
    z_q, i_q, p_q = _parse_zip_coeffs(load_spec.get("zip_q"), "load_spec.zip_q")

    p_kw, _ = _zip_eval_scalar(p0_kw, v_pu, v0_pu, z_p, i_p, p_p)
    q_kvar, _ = _zip_eval_scalar(q0_kvar, v_pu, v0_pu, z_q, i_q, p_q)

    delta_p_kw = p_kw - p0_kw
    delta_q_kvar = q_kvar - q0_kvar
    dv_rel = (v_pu - v0_pu) / v0_pu

    theo_p = math.fsum((2.0 * z_p, i_p))
    theo_q = math.fsum((2.0 * z_q, i_q))

    if abs(p0_kw) <= 1e-15:
        cvr_p = 0.0
    elif abs(dv_rel) <= 1e-12:
        cvr_p = theo_p
    else:
        cvr_p = (delta_p_kw / p0_kw) / dv_rel

    if abs(q0_kvar) <= 1e-15:
        cvr_q = 0.0
    elif abs(dv_rel) <= 1e-12:
        cvr_q = theo_q
    else:
        cvr_q = (delta_q_kvar / q0_kvar) / dv_rel

    return {
        "p_kw": p_kw,
        "q_kvar": q_kvar,
        "delta_p_kw": delta_p_kw,
        "cvr_savings_kw": -delta_p_kw,
        "cvr_factor_p": cvr_p,
        "cvr_factor_q": cvr_q,
        "theoretical_cvr_factor_p": theo_p,
        "theoretical_cvr_factor_q": theo_q,
    }


# ---------------------------------------------------------------------------
# IEEE 1547-2018 / EN 50549 DER Inverter Volt-Var & Volt-Watt model
# ---------------------------------------------------------------------------
def _compile_inverter(spec: dict[str, Any], name: str) -> _CompiledInverter:
    """Validate and compile an inverter configuration dict."""
    if not isinstance(spec, dict):
        raise ValueError(f"{name} must be a dict")

    s_rated_kva = _as_non_negative_float(
        spec.get("s_rated_kva", 0.0), f"{name}.s_rated_kva"
    )
    if spec.get("p_rated_kw") is None:
        p_rated_kw = s_rated_kva
    else:
        p_rated_kw = _as_non_negative_float(spec["p_rated_kw"], f"{name}.p_rated_kw")
        if p_rated_kw > s_rated_kva + 1e-12:
            raise ValueError(
                f"{name}.p_rated_kw ({p_rated_kw}) cannot exceed s_rated_kva ({s_rated_kva})"
            )

    p_avail_kw = _as_non_negative_float(
        spec.get("p_avail_kw", 0.0), f"{name}.p_avail_kw"
    )
    volt_var_enabled = _as_bool(
        spec.get("volt_var_enabled", True), f"{name}.volt_var_enabled"
    )

    v1 = _as_positive_float(spec.get("v1_pu", _DEFAULT_VV_V1_PU), f"{name}.v1_pu")
    v2 = _as_positive_float(spec.get("v2_pu", _DEFAULT_VV_V2_PU), f"{name}.v2_pu")
    v3 = _as_positive_float(spec.get("v3_pu", _DEFAULT_VV_V3_PU), f"{name}.v3_pu")
    v4 = _as_positive_float(spec.get("v4_pu", _DEFAULT_VV_V4_PU), f"{name}.v4_pu")
    if not (v1 < v2 <= v3 < v4):
        raise ValueError(
            f"{name} Volt-Var breakpoints must satisfy V1 < V2 <= V3 < V4, "
            f"got ({v1}, {v2}, {v3}, {v4})"
        )

    if "q_max_kvar" in spec and spec["q_max_kvar"] is not None:
        q_cap_kvar = _as_non_negative_float(spec["q_max_kvar"], f"{name}.q_max_kvar")
        q_cap_kvar = min(q_cap_kvar, s_rated_kva)
    else:
        q_max_pu = _as_non_negative_float(
            spec.get("q_max_pu", _DEFAULT_VV_Q_MAX_PU), f"{name}.q_max_pu"
        )
        if q_max_pu > 1.0 + 1e-12:
            raise ValueError(f"{name}.q_max_pu must be <= 1.0, got {q_max_pu}")
        q_cap_kvar = min(1.0, q_max_pu) * s_rated_kva

    volt_watt_enabled = _as_bool(
        spec.get("volt_watt_enabled", False), f"{name}.volt_watt_enabled"
    )
    v_vw1 = _as_positive_float(
        spec.get("v_vw1_pu", _DEFAULT_VW_V1_PU), f"{name}.v_vw1_pu"
    )
    v_vw2 = _as_positive_float(
        spec.get("v_vw2_pu", _DEFAULT_VW_V2_PU), f"{name}.v_vw2_pu"
    )
    if not (v_vw1 < v_vw2):
        raise ValueError(
            f"{name} Volt-Watt breakpoints must satisfy V_vw1 < V_vw2, "
            f"got ({v_vw1}, {v_vw2})"
        )
    p_min_pu = _as_non_negative_float(
        spec.get("p_min_pu", _DEFAULT_VW_P_MIN_PU), f"{name}.p_min_pu"
    )
    if p_min_pu > 1.0 + 1e-12:
        raise ValueError(f"{name}.p_min_pu must be <= 1.0, got {p_min_pu}")
    p_min_pu = min(1.0, p_min_pu)

    return _CompiledInverter(
        s_rated_kva=s_rated_kva,
        p_rated_kw=p_rated_kw,
        p_avail_kw=p_avail_kw,
        volt_var_enabled=volt_var_enabled,
        v1_pu=v1,
        v2_pu=v2,
        v3_pu=v3,
        v4_pu=v4,
        q_cap_kvar=q_cap_kvar,
        volt_watt_enabled=volt_watt_enabled,
        v_vw1_pu=v_vw1,
        v_vw2_pu=v_vw2,
        p_min_pu=p_min_pu,
    )


def _eval_inverter_core(
    inv: _CompiledInverter,
    v_pu: float,
) -> tuple[float, float, float, float, float, float, str, bool]:
    """Evaluate inverter ``(p_kw, q_kvar, dp_dv, dq_dv, p_curt_kw, q_circle, region, vw_active)``."""
    s_rated = inv.s_rated_kva
    if s_rated <= 0.0:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, "disabled", False)

    p_pre = min(inv.p_avail_kw, inv.p_rated_kw)
    p_kw = p_pre
    dp_dv = 0.0
    vw_active = False

    if inv.volt_watt_enabled and v_pu > inv.v_vw1_pu:
        if v_pu >= inv.v_vw2_pu:
            p_lim = inv.p_rated_kw * inv.p_min_pu
            if p_lim < p_pre:
                p_kw = p_lim
                vw_active = True
        else:
            slope_vw = (1.0 - inv.p_min_pu) / (inv.v_vw2_pu - inv.v_vw1_pu)
            f_vw = 1.0 - slope_vw * (v_pu - inv.v_vw1_pu)
            p_lim = inv.p_rated_kw * f_vw
            if p_lim < p_pre:
                p_kw = p_lim
                dp_dv = -inv.p_rated_kw * slope_vw
                vw_active = True

    p_curt_kw = max(0.0, p_pre - p_kw)
    q_circle = math.sqrt(max(0.0, s_rated * s_rated - p_kw * p_kw))

    if not inv.volt_var_enabled or inv.q_cap_kvar <= 0.0:
        return (p_kw, 0.0, dp_dv, 0.0, p_curt_kw, q_circle, "disabled", vw_active)

    if v_pu <= inv.v1_pu:
        q_req = inv.q_cap_kvar
        dq_req_dv = 0.0
        region = "full_inject"
    elif v_pu < inv.v2_pu:
        slope = inv.q_cap_kvar / (inv.v2_pu - inv.v1_pu)
        q_req = slope * (inv.v2_pu - v_pu)
        dq_req_dv = -slope
        region = "droop_inject"
    elif v_pu <= inv.v3_pu:
        q_req = 0.0
        dq_req_dv = 0.0
        region = "deadband"
    elif v_pu < inv.v4_pu:
        slope = inv.q_cap_kvar / (inv.v4_pu - inv.v3_pu)
        q_req = -slope * (v_pu - inv.v3_pu)
        dq_req_dv = -slope
        region = "droop_absorb"
    else:
        q_req = -inv.q_cap_kvar
        dq_req_dv = 0.0
        region = "full_absorb"

    if q_req > q_circle:
        q_kvar = q_circle
        dq_dv = (-p_kw * dp_dv / q_circle) if q_circle > 1e-12 else 0.0
    elif q_req < -q_circle:
        q_kvar = -q_circle
        dq_dv = (p_kw * dp_dv / q_circle) if q_circle > 1e-12 else 0.0
    else:
        q_kvar = q_req
        dq_dv = dq_req_dv

    return (p_kw, q_kvar, dp_dv, dq_dv, p_curt_kw, q_circle, region, vw_active)


def evaluate_ieee1547_inverter(inverter_spec: dict[str, Any]) -> dict[str, Any]:
    """Evaluate IEEE 1547-2018 / EN 50549 Volt-Var ``Q(V)`` and Volt-Watt ``P(V)``.

    Args:
        inverter_spec: Dict with ``v_pu`` (pu > 0), ``s_rated_kva`` (kVA >= 0),
            optional ``p_avail_kw`` (kW >= 0), ``p_rated_kw``,
            ``volt_var_enabled`` (default True), ``v1_pu``..``v4_pu``,
            ``q_max_pu`` (default 0.44) or ``q_max_kvar``,
            ``volt_watt_enabled`` (default False), ``v_vw1_pu``, ``v_vw2_pu``,
            and ``p_min_pu``.

    Returns:
        Dict with ``p_kw``, ``q_kvar``, ``p_curtailed_kw``,
        ``q_circle_limit_kvar``, ``q_cap_kvar``, ``s_apparent_kva``,
        ``power_factor``, ``volt_var_region``, and ``volt_watt_active``.
    """
    if not isinstance(inverter_spec, dict):
        raise ValueError("inverter_spec must be a dict")
    v_pu = _as_positive_float(inverter_spec["v_pu"], "inverter_spec.v_pu")
    inv = _compile_inverter(inverter_spec, "inverter_spec")
    p_kw, q_kvar, _, _, p_curt_kw, q_circle, region, vw_active = _eval_inverter_core(
        inv, v_pu
    )
    s_app = math.hypot(p_kw, q_kvar)
    pf = (p_kw / s_app) if s_app > 1e-15 else 1.0
    return {
        "p_kw": p_kw,
        "q_kvar": q_kvar,
        "p_curtailed_kw": p_curt_kw,
        "q_circle_limit_kvar": q_circle,
        "q_cap_kvar": inv.q_cap_kvar,
        "s_apparent_kva": s_app,
        "power_factor": pf,
        "volt_var_region": region,
        "volt_watt_active": vw_active,
    }


# ---------------------------------------------------------------------------
# Coupled radial LinDistFlow + ZIP + IEEE 1547 fixed-point equilibrium solver
# ---------------------------------------------------------------------------
def _compile_loads_for_step(
    feeder: _CompiledFeeder,
    loads_dict: dict[str, Any] | None,
) -> list[_CompiledLoad]:
    """Compile per-bus ZIP load specs into an array indexed by bus order."""
    if loads_dict is None:
        loads_dict = {}
    if not isinstance(loads_dict, dict):
        raise ValueError("loads must be a dict mapping bus_id -> load spec")
    for bid in loads_dict:
        if bid not in feeder.bus_index:
            raise ValueError(f"Load references unknown bus {bid!r}")

    compiled: list[_CompiledLoad] = []
    for idx, bid in enumerate(feeder.bus_ids):
        raw = loads_dict.get(bid)
        if raw is None:
            z_p, i_p, p_p = feeder.bus_zip_p[idx]
            z_q, i_q, p_q = feeder.bus_zip_q[idx]
            compiled.append(
                _CompiledLoad(
                    p0_kw=0.0,
                    q0_kvar=0.0,
                    v0_pu=feeder.bus_v0_pu[idx],
                    z_p=z_p,
                    i_p=i_p,
                    p_p=p_p,
                    z_q=z_q,
                    i_q=i_q,
                    p_q=p_q,
                )
            )
            continue
        if not isinstance(raw, dict):
            raise ValueError(f"loads[{bid!r}] must be a dict")
        p0_kw = _as_finite_float(raw.get("p0_kw", 0.0), f"loads[{bid}].p0_kw")
        q0_kvar = _as_finite_float(raw.get("q0_kvar", 0.0), f"loads[{bid}].q0_kvar")
        v0_pu = (
            _as_positive_float(raw["v0_pu"], f"loads[{bid}].v0_pu")
            if raw.get("v0_pu") is not None
            else feeder.bus_v0_pu[idx]
        )
        z_p, i_p, p_p = (
            _parse_zip_coeffs(raw["zip_p"], f"loads[{bid}].zip_p")
            if raw.get("zip_p") is not None
            else feeder.bus_zip_p[idx]
        )
        z_q, i_q, p_q = (
            _parse_zip_coeffs(raw["zip_q"], f"loads[{bid}].zip_q")
            if raw.get("zip_q") is not None
            else feeder.bus_zip_q[idx]
        )
        compiled.append(
            _CompiledLoad(
                p0_kw=p0_kw,
                q0_kvar=q0_kvar,
                v0_pu=v0_pu,
                z_p=z_p,
                i_p=i_p,
                p_p=p_p,
                z_q=z_q,
                i_q=i_q,
                p_q=p_q,
            )
        )
    return compiled


def _compile_inverters_for_step(
    feeder: _CompiledFeeder,
    base_inverters: dict[str, Any] | None,
    step_inverters: dict[str, Any] | None,
    *,
    force_passive: bool = False,
) -> list[_CompiledInverter | None]:
    """Compile per-bus inverter configs, merging base defaults with step overrides."""
    base_map: dict[str, Any] = {} if base_inverters is None else base_inverters
    step_map: dict[str, Any] = {} if step_inverters is None else step_inverters
    if not isinstance(base_map, dict):
        raise ValueError(
            "base inverters must be a dict mapping bus_id -> inverter spec"
        )
    if not isinstance(step_map, dict):
        raise ValueError(
            "step inverters must be a dict mapping bus_id -> inverter spec"
        )

    for bid in base_map:
        if bid not in feeder.bus_index:
            raise ValueError(f"Inverter references unknown bus {bid!r}")
    for bid in step_map:
        if bid not in feeder.bus_index:
            raise ValueError(f"Step inverter references unknown bus {bid!r}")

    compiled: list[_CompiledInverter | None] = [None] * len(feeder.bus_ids)
    for idx, bid in enumerate(feeder.bus_ids):
        in_base = bid in base_map and base_map[bid] is not None
        in_step = bid in step_map and step_map[bid] is not None
        if not in_base and not in_step:
            continue
        merged: dict[str, Any] = {}
        if in_base:
            if not isinstance(base_map[bid], dict):
                raise ValueError(f"inverters[{bid!r}] must be a dict")
            merged.update(base_map[bid])
        if in_step:
            if not isinstance(step_map[bid], dict):
                raise ValueError(f"step inverters[{bid!r}] must be a dict")
            merged.update(step_map[bid])
        if force_passive:
            merged["volt_var_enabled"] = False
            merged["volt_watt_enabled"] = False
        compiled[idx] = _compile_inverter(merged, f"inverters[{bid}]")
    return compiled


def _radial_sweep(
    feeder: _CompiledFeeder,
    v_slack_pu: float,
    loads: list[_CompiledLoad],
    inverters: list[_CompiledInverter | None],
    v_in: list[float],
) -> tuple[
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
]:
    """One exact O(N) LinDistFlow backward-forward sweep at voltage vector ``v_in``.

    Returns ``(v_new, u_new, p_load, q_load, p_der, q_der, p_curt, p_flow_pu,
    q_flow_pu, gp_pu, gq_pu)``.
    """
    n_bus = len(feeder.bus_ids)
    inv_base = 1.0 / feeder.base_kva

    p_load = [0.0] * n_bus
    q_load = [0.0] * n_bus
    p_der = [0.0] * n_bus
    q_der = [0.0] * n_bus
    p_curt = [0.0] * n_bus
    gp_pu = [0.0] * n_bus
    gq_pu = [0.0] * n_bus
    p_net_pu = [0.0] * n_bus
    q_net_pu = [0.0] * n_bus

    for i in range(n_bus):
        vi = v_slack_pu if i == 0 else v_in[i]
        ld = loads[i]
        pl, dpl_dv = _zip_eval_scalar(ld.p0_kw, vi, ld.v0_pu, ld.z_p, ld.i_p, ld.p_p)
        ql, dql_dv = _zip_eval_scalar(ld.q0_kvar, vi, ld.v0_pu, ld.z_q, ld.i_q, ld.p_q)
        p_load[i] = pl
        q_load[i] = ql

        inv = inverters[i]
        if inv is not None:
            pd, qd, dpd_dv, dqd_dv, pc, _, _, _ = _eval_inverter_core(inv, vi)
            p_der[i] = pd
            q_der[i] = qd
            p_curt[i] = pc
        else:
            pd = 0.0
            qd = 0.0
            dpd_dv = 0.0
            dqd_dv = 0.0

        p_net_pu[i] = (pl - pd) * inv_base
        q_net_pu[i] = (ql - qd) * inv_base
        gp_pu[i] = (dpl_dv - dpd_dv) * inv_base
        gq_pu[i] = (dql_dv - dqd_dv) * inv_base

    # Backward sweep: accumulate subtree active/reactive flows from leaves to root
    p_flow_pu = [0.0] * n_bus
    q_flow_pu = [0.0] * n_bus
    for i in range(n_bus - 1, 0, -1):
        chs = feeder.children[i]
        if not chs:
            p_flow_pu[i] = p_net_pu[i]
            q_flow_pu[i] = q_net_pu[i]
        else:
            p_terms = [p_net_pu[i]]
            q_terms = [q_net_pu[i]]
            for ch in chs:
                p_terms.append(p_flow_pu[ch])
                q_terms.append(q_flow_pu[ch])
            p_flow_pu[i] = math.fsum(p_terms)
            q_flow_pu[i] = math.fsum(q_terms)

    # Forward sweep: exact LinDistFlow squared-voltage drops
    u_new = [0.0] * n_bus
    v_new = [0.0] * n_bus
    u_new[0] = v_slack_pu * v_slack_pu
    v_new[0] = v_slack_pu
    for i in range(1, n_bus):
        parent_idx = feeder.parent[i]
        drop = 2.0 * math.fsum(
            (feeder.r_pu[i] * p_flow_pu[i], feeder.x_pu[i] * q_flow_pu[i])
        )
        ui = u_new[parent_idx] - drop
        u_new[i] = ui
        v_new[i] = math.sqrt(
            ui if ui > _MIN_VOLTAGE_SQ_FLOOR else _MIN_VOLTAGE_SQ_FLOOR
        )

    return (
        v_new,
        u_new,
        p_load,
        q_load,
        p_der,
        q_der,
        p_curt,
        p_flow_pu,
        q_flow_pu,
        gp_pu,
        gq_pu,
    )


def _compute_lipschitz_bound(
    feeder: _CompiledFeeder,
    loads: list[_CompiledLoad],
    inverters: list[_CompiledInverter | None],
    v_ref_min: float = 0.85,
    v_ref_max: float = 1.15,
) -> float:
    """Compute an O(N) infinity-norm upper bound on ``||J_T(V)||_inf``."""
    n_bus = len(feeder.bus_ids)
    if n_bus <= 1:
        return 0.0

    inv_base = 1.0 / feeder.base_kva
    dp_max = [0.0] * n_bus
    dq_max = [0.0] * n_bus

    for i in range(1, n_bus):
        ld = loads[i]
        # Max |dP_load/dV| on [v_ref_min, v_ref_max]
        dp_ld = abs(ld.p0_kw) * math.fsum(
            (2.0 * ld.z_p * v_ref_max / (ld.v0_pu * ld.v0_pu), ld.i_p / ld.v0_pu)
        )
        dq_ld = abs(ld.q0_kvar) * math.fsum(
            (2.0 * ld.z_q * v_ref_max / (ld.v0_pu * ld.v0_pu), ld.i_q / ld.v0_pu)
        )

        dp_inv = 0.0
        dq_inv = 0.0
        inv = inverters[i]
        if inv is not None and inv.s_rated_kva > 0.0:
            if inv.volt_watt_enabled and inv.p_avail_kw > inv.p_rated_kw * inv.p_min_pu:
                dp_inv = (
                    inv.p_rated_kw
                    * (1.0 - inv.p_min_pu)
                    / (inv.v_vw2_pu - inv.v_vw1_pu)
                )
            if inv.volt_var_enabled and inv.q_cap_kvar > 0.0:
                s1 = inv.q_cap_kvar / (inv.v2_pu - inv.v1_pu)
                s2 = inv.q_cap_kvar / (inv.v4_pu - inv.v3_pu)
                dq_inv = max(s1, s2)

        dp_max[i] = math.fsum((dp_ld, dp_inv)) * inv_base
        dq_max[i] = math.fsum((dq_ld, dq_inv)) * inv_base

    # Backward sweep for subtree totals of max slopes
    p_sub = [0.0] * n_bus
    q_sub = [0.0] * n_bus
    for i in range(n_bus - 1, 0, -1):
        chs = feeder.children[i]
        if not chs:
            p_sub[i] = dp_max[i]
            q_sub[i] = dq_max[i]
        else:
            p_sub[i] = math.fsum([dp_max[i], *(p_sub[c] for c in chs)])
            q_sub[i] = math.fsum([dq_max[i], *(q_sub[c] for c in chs)])

    # Forward sweep for row sums of (R_mat * dp_max + X_mat * dq_max)
    row_sum = [0.0] * n_bus
    max_bound = 0.0
    inv_vmin = 1.0 / max(v_ref_min, 0.5)
    for i in range(1, n_bus):
        inc = math.fsum((feeder.r_pu[i] * p_sub[i], feeder.x_pu[i] * q_sub[i]))
        row_sum[i] = row_sum[feeder.parent[i]] + inc
        bound_i = row_sum[i] * inv_vmin
        if bound_i > max_bound:
            max_bound = bound_i
    return max_bound


def _solve_linear_system(
    a_mat: list[list[float]], b_vec: list[float]
) -> list[float] | None:
    """Solve dense ``A x = b`` via Gaussian elimination with partial pivoting."""
    n = len(b_vec)
    if n == 0:
        return []
    aug = [row[:] + [b_vec[i]] for i, row in enumerate(a_mat)]
    for col in range(n):
        pivot_row = col
        pivot_abs = abs(aug[col][col])
        for row in range(col + 1, n):
            cand = abs(aug[row][col])
            if cand > pivot_abs:
                pivot_abs = cand
                pivot_row = row
        if pivot_abs <= 1e-15:
            return None
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        pivot_val = aug[col][col]
        for row in range(col + 1, n):
            factor = aug[row][col] / pivot_val
            if factor == 0.0:
                continue
            aug[row][col] = 0.0
            for j in range(col + 1, n + 1):
                aug[row][j] -= factor * aug[col][j]

    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        terms = [aug[i][j] * x[j] for j in range(i + 1, n)]
        rhs = aug[i][n] - math.fsum(terms)
        x[i] = rhs / aug[i][i]
    return x


def _build_rx_path_matrices(
    feeder: _CompiledFeeder,
) -> tuple[list[list[float]], list[list[float]]]:
    """Build symmetric positive-definite path matrices ``R_mat`` and ``X_mat``."""
    m = len(feeder.bus_ids) - 1
    if m <= 0:
        return ([], [])
    ancestors: list[list[int]] = [[] for _ in range(m + 1)]
    for i in range(1, m + 1):
        cur = i
        path: list[int] = []
        while cur > 0:
            path.append(cur)
            cur = feeder.parent[cur]
        ancestors[i] = path

    r_mat = [[0.0] * m for _ in range(m)]
    x_mat = [[0.0] * m for _ in range(m)]
    anc_sets = [set(ancestors[i]) for i in range(m + 1)]
    for i in range(1, m + 1):
        for j in range(i, m + 1):
            shared = anc_sets[i].intersection(anc_sets[j])
            r_val = math.fsum(feeder.r_pu[k] for k in shared)
            x_val = math.fsum(feeder.x_pu[k] for k in shared)
            r_mat[i - 1][j - 1] = r_val
            r_mat[j - 1][i - 1] = r_val
            x_mat[i - 1][j - 1] = x_val
            x_mat[j - 1][i - 1] = x_val
    return (r_mat, x_mat)


def _anderson_candidate(
    v_hist: list[list[float]],
    r_hist: list[list[float]],
    damping_beta: float,
) -> list[float] | None:
    """Compute Anderson(m) extrapolation candidate from recent iterates/residuals."""
    k_hist = len(v_hist)
    if k_hist < 2:
        return None
    m = k_hist - 1
    n_bus = len(v_hist[0])
    # Differences dR_j = r_{j+1} - r_j, dV_j = v_{j+1} - v_j (non-slack indices 1..n-1)
    dr_cols: list[list[float]] = []
    dv_cols: list[list[float]] = []
    for j in range(m):
        dr_cols.append([r_hist[j + 1][i] - r_hist[j][i] for i in range(1, n_bus)])
        dv_cols.append([v_hist[j + 1][i] - v_hist[j][i] for i in range(1, n_bus)])

    r_last = [r_hist[-1][i] for i in range(1, n_bus)]
    v_last = v_hist[-1]

    # Solve regularized normal equations (dR^T dR + reg I) gamma = dR^T r_last
    gram = [[0.0] * m for _ in range(m)]
    rhs = [0.0] * m
    for a in range(m):
        rhs[a] = math.fsum(dr_cols[a][i] * r_last[i] for i in range(n_bus - 1))
        for b in range(a, m):
            dot = math.fsum(dr_cols[a][i] * dr_cols[b][i] for i in range(n_bus - 1))
            gram[a][b] = dot
            gram[b][a] = dot
    diag_scale = max((gram[a][a] for a in range(m)), default=1.0)
    reg = max(1e-18, 1e-12 * diag_scale)
    for a in range(m):
        gram[a][a] += reg

    gamma = _solve_linear_system(gram, rhs)
    if gamma is None:
        return None

    v_cand = [v_last[0]]
    for idx_ns in range(n_bus - 1):
        i = idx_ns + 1
        dv_comb = math.fsum(gamma[j] * dv_cols[j][idx_ns] for j in range(m))
        dr_comb = math.fsum(gamma[j] * dr_cols[j][idx_ns] for j in range(m))
        val = v_last[i] - dv_comb + damping_beta * (r_last[idx_ns] - dr_comb)
        if not math.isfinite(val) or val <= 0.05:
            return None
        v_cand.append(val)
    return v_cand


def _max_abs_diff(a: list[float], b: list[float]) -> float:
    """Compute infinity-norm ``max_i |a[i] - b[i]|``."""
    best = 0.0
    for ai, bi in zip(a, b, strict=True):
        diff = abs(ai - bi)
        if diff > best:
            best = diff
    return best


def _solve_equilibrium_core(
    feeder: _CompiledFeeder,
    v_slack_pu: float,
    loads: list[_CompiledLoad],
    inverters: list[_CompiledInverter | None],
    *,
    tol_pu: float = _DEFAULT_TOL_PU,
    max_iterations: int = _DEFAULT_MAX_ITERATIONS,
    v_init: list[float] | None = None,
    rx_cache: tuple[list[list[float]], list[list[float]]] | None = None,
    lipschitz_override: float | None = None,
) -> _EquilibriumCore:
    """Solve coupled LinDistFlow + ZIP + IEEE 1547 fixed-point equilibrium."""
    n_bus = len(feeder.bus_ids)
    lipschitz = (
        lipschitz_override
        if lipschitz_override is not None
        else _compute_lipschitz_bound(feeder, loads, inverters)
    )
    alpha_safe = 1.0 / (1.0 + lipschitz)

    if v_init is not None and len(v_init) == n_bus:
        v_cur = [v_slack_pu if i == 0 else max(0.2, v_init[i]) for i in range(n_bus)]
    else:
        v_cur = [v_slack_pu] * n_bus

    # Single-bus trivial feeder
    if n_bus == 1:
        sweep = _radial_sweep(feeder, v_slack_pu, loads, inverters, v_cur)
        v_new, u_new, pl, ql, pd, qd, pc, pf, qf, _, _ = sweep
        return _EquilibriumCore(
            converged=True,
            iterations=1,
            max_residual_pu=0.0,
            lipschitz_bound=0.0,
            damping_alpha=1.0,
            estimated_contraction_factor=0.0,
            voltage_collapse=False,
            v_slack_pu=v_slack_pu,
            v_pu=v_new,
            u_pu=u_new,
            p_load_kw=pl,
            q_load_kvar=ql,
            p_der_kw=pd,
            q_der_kvar=qd,
            p_curt_kw=pc,
            p_flow_pu=pf,
            q_flow_pu=qf,
            i_sq_pu=[0.0],
            p_loss_kw=[0.0],
            q_loss_kvar=[0.0],
            overload_kva=[0.0],
        )

    sweep = _radial_sweep(feeder, v_slack_pu, loads, inverters, v_cur)
    v_eval = sweep[0]
    res_vec = [v_eval[i] - v_cur[i] for i in range(n_bus)]
    res_norm = _max_abs_diff(v_eval, v_cur)

    # Check if already exact (e.g. pure constant-power, no active DER)
    if res_norm < tol_pu:
        iterations = 1
        contraction_est = 0.0
    else:
        v_hist: list[list[float]] = [v_cur[:]]
        r_hist: list[list[float]] = [res_vec[:]]
        aa_depth = 4
        alpha_cur = min(1.0, 1.4 / (1.0 + lipschitz)) if lipschitz > 0.0 else 1.0
        contraction_est = 0.0
        iterations = 0
        newton_threshold = 6 if n_bus <= 30 else 20
        use_newton = False
        r_mat: list[list[float]] = []
        x_mat: list[list[float]] = []

        for it in range(1, max_iterations + 1):
            iterations = it
            prev_res = res_norm

            # Switch to exact damped semismooth Newton-Picard if stiff feeder
            if (
                not use_newton
                and it >= newton_threshold
                and n_bus <= 80
                and res_norm >= tol_pu
            ):
                use_newton = True
                if rx_cache is not None:
                    r_mat, x_mat = rx_cache
                else:
                    r_mat, x_mat = _build_rx_path_matrices(feeder)

            accepted = False
            if use_newton:
                # Exact Clarke Jacobian of F(V) = V^2 - U_eval(V) = 0
                m = n_bus - 1
                u_eval = sweep[1]
                gp_pu = sweep[9]
                gq_pu = sweep[10]
                f_vec = [v_cur[i] * v_cur[i] - u_eval[i] for i in range(1, n_bus)]
                jac = [[0.0] * m for _ in range(m)]
                for a in range(m):
                    for b in range(m):
                        val = 2.0 * math.fsum(
                            (r_mat[a][b] * gp_pu[b + 1], x_mat[a][b] * gq_pu[b + 1])
                        )
                        if a == b:
                            val += 2.0 * v_cur[a + 1]
                        jac[a][b] = val
                step = _solve_linear_system(jac, [-fv for fv in f_vec])
                if step is not None:
                    # Backtracking line search on ||T(V) - V||_inf
                    lam = 1.0
                    for _ in range(12):
                        v_try = [v_slack_pu]
                        valid_try = True
                        for a in range(m):
                            val_v = v_cur[a + 1] + lam * step[a]
                            if not math.isfinite(val_v) or val_v <= 0.05:
                                valid_try = False
                                break
                            v_try.append(val_v)
                        if valid_try:
                            sw_try = _radial_sweep(
                                feeder, v_slack_pu, loads, inverters, v_try
                            )
                            res_try = _max_abs_diff(sw_try[0], v_try)
                            if res_try < res_norm or res_try < tol_pu:
                                v_cur = v_try
                                sweep = sw_try
                                res_norm = res_try
                                accepted = True
                                break
                        lam *= 0.5

            if not accepted:
                # Fast path: single-sweep Picard/damped step when contracting cleanly
                if lipschitz < 0.75 and alpha_cur >= 0.99:
                    v_next = [
                        v_slack_pu if i == 0 else max(0.05, sweep[0][i])
                        for i in range(n_bus)
                    ]
                    sw_next = _radial_sweep(
                        feeder, v_slack_pu, loads, inverters, v_next
                    )
                    res_next = _max_abs_diff(sw_next[0], v_next)
                    if res_next < 0.6 * res_norm or res_next < tol_pu:
                        v_cur = v_next
                        sweep = sw_next
                        res_norm = res_next
                        r_vec_new = [sweep[0][i] - v_cur[i] for i in range(n_bus)]
                        v_hist.append(v_cur[:])
                        r_hist.append(r_vec_new)
                        if len(v_hist) > aa_depth + 1:
                            v_hist.pop(0)
                            r_hist.pop(0)
                        accepted = True

            if not accepted:
                # Safeguarded Anderson acceleration + guaranteed damped contraction
                v_damped = [
                    v_slack_pu
                    if i == 0
                    else max(0.05, v_cur[i] + alpha_cur * (sweep[0][i] - v_cur[i]))
                    for i in range(n_bus)
                ]
                sw_damped = _radial_sweep(
                    feeder, v_slack_pu, loads, inverters, v_damped
                )
                res_damped = _max_abs_diff(sw_damped[0], v_damped)

                # If aggressive alpha failed to decrease residual, fall back to safe alpha
                if res_damped > res_norm and alpha_cur > alpha_safe:
                    alpha_cur = alpha_safe
                    v_damped = [
                        v_slack_pu
                        if i == 0
                        else max(0.05, v_cur[i] + alpha_cur * (sweep[0][i] - v_cur[i]))
                        for i in range(n_bus)
                    ]
                    sw_damped = _radial_sweep(
                        feeder, v_slack_pu, loads, inverters, v_damped
                    )
                    res_damped = _max_abs_diff(sw_damped[0], v_damped)

                best_v = v_damped
                best_sw = sw_damped
                best_res = res_damped

                # Invoke Anderson acceleration only if damped contraction is slow
                if best_res >= tol_pu and (
                    best_res > 0.25 * res_norm or lipschitz >= 0.75
                ):
                    v_aa = _anderson_candidate(v_hist, r_hist, alpha_safe)
                    if v_aa is not None:
                        sw_aa = _radial_sweep(
                            feeder, v_slack_pu, loads, inverters, v_aa
                        )
                        res_aa = _max_abs_diff(sw_aa[0], v_aa)
                        if res_aa < best_res:
                            best_v = v_aa
                            best_sw = sw_aa
                            best_res = res_aa

                v_cur = best_v
                sweep = best_sw
                res_norm = best_res
                r_vec_new = [sweep[0][i] - v_cur[i] for i in range(n_bus)]
                v_hist.append(v_cur[:])
                r_hist.append(r_vec_new)
                if len(v_hist) > aa_depth + 1:
                    v_hist.pop(0)
                    r_hist.pop(0)

            if prev_res > 0.0:
                contraction_est = res_norm / prev_res
            if res_norm < tol_pu:
                break

    # Explicit independent post-solve self-consistency verification on v_ret
    v_ret = v_cur
    verify_sweep = _radial_sweep(feeder, v_slack_pu, loads, inverters, v_ret)
    (
        v_verify,
        u_verify,
        p_load,
        q_load,
        p_der,
        q_der,
        p_curt,
        p_flow_pu,
        q_flow_pu,
        _,
        _,
    ) = verify_sweep
    verified_residual = _max_abs_diff(v_verify, v_ret)
    # Accept one polish step ONLY when contractive and strictly improving residual
    if verified_residual < tol_pu and verified_residual > 1e-15 and lipschitz < 0.8:
        cand_sweep = _radial_sweep(feeder, v_slack_pu, loads, inverters, v_verify)
        cand_residual = _max_abs_diff(cand_sweep[0], v_verify)
        if cand_residual < verified_residual:
            v_ret = v_verify
            verify_sweep = cand_sweep
            (
                v_verify,
                u_verify,
                p_load,
                q_load,
                p_der,
                q_der,
                p_curt,
                p_flow_pu,
                q_flow_pu,
                _,
                _,
            ) = verify_sweep
            verified_residual = cand_residual
    converged = verified_residual < tol_pu
    voltage_collapse = any(u <= 0.0 for u in u_verify)

    # Compute exact sending-end I^2 R / I^2 X branch losses & thermal overloads
    i_sq_pu = [0.0] * n_bus
    p_loss_kw = [0.0] * n_bus
    q_loss_kvar = [0.0] * n_bus
    overload_kva = [0.0] * n_bus
    for i in range(1, n_bus):
        parent_idx = feeder.parent[i]
        u_send = max(u_verify[parent_idx], _MIN_VOLTAGE_SQ_FLOOR)
        pf_i = p_flow_pu[i]
        qf_i = q_flow_pu[i]
        s_sq_pu = math.fsum((pf_i * pf_i, qf_i * qf_i))
        i2 = s_sq_pu / u_send
        i_sq_pu[i] = i2
        p_loss_kw[i] = feeder.r_pu[i] * i2 * feeder.base_kva
        q_loss_kvar[i] = feeder.x_pu[i] * i2 * feeder.base_kva
        if feeder.s_max_kva[i] > 0.0:
            s_kva = math.sqrt(s_sq_pu) * feeder.base_kva
            overload_kva[i] = max(0.0, s_kva - feeder.s_max_kva[i])

    return _EquilibriumCore(
        converged=converged,
        iterations=iterations,
        max_residual_pu=verified_residual,
        lipschitz_bound=lipschitz,
        damping_alpha=alpha_safe,
        estimated_contraction_factor=contraction_est,
        voltage_collapse=voltage_collapse,
        v_slack_pu=v_slack_pu,
        v_pu=v_ret,
        u_pu=u_verify,
        p_load_kw=p_load,
        q_load_kvar=q_load,
        p_der_kw=p_der,
        q_der_kvar=q_der,
        p_curt_kw=p_curt,
        p_flow_pu=p_flow_pu,
        q_flow_pu=q_flow_pu,
        i_sq_pu=i_sq_pu,
        p_loss_kw=p_loss_kw,
        q_loss_kvar=q_loss_kvar,
        overload_kva=overload_kva,
    )


def _compute_voltage_violations(
    feeder: _CompiledFeeder,
    v_pu: list[float],
    v_min_default: float,
    v_max_default: float,
) -> tuple[float, float, list[str]]:
    """Return ``(total_violation_pu, max_violation_pu, violated_bus_ids)``."""
    viol_terms: list[float] = []
    max_viol = 0.0
    violated_buses: list[str] = []
    for i, bid in enumerate(feeder.bus_ids):
        raw_vmin = feeder.bus_v_min_pu[i]
        raw_vmax = feeder.bus_v_max_pu[i]
        vmin = v_min_default if raw_vmin is None else raw_vmin
        vmax = v_max_default if raw_vmax is None else raw_vmax
        vi = v_pu[i]
        viol = max(0.0, vmin - vi) + max(0.0, vi - vmax)
        if viol > 0.0:
            viol_terms.append(viol)
            violated_buses.append(bid)
            if viol > max_viol:
                max_viol = viol
    return (math.fsum(viol_terms), max_viol, violated_buses)


def _compute_cvr_metrics(
    loads: list[_CompiledLoad],
    v_pu: list[float],
    p_load_kw: list[float],
) -> tuple[float, float, float, float, float]:
    """Return ``(total_p0, total_p, cvr_savings_kw, weighted_avg_v, cvr_factor)``."""
    total_p0 = math.fsum(ld.p0_kw for ld in loads)
    total_p = math.fsum(p_load_kw)
    cvr_savings_kw = total_p0 - total_p

    # P0-weighted relative voltage ratio (or uniform average if total_p0 == 0)
    pos_weight = math.fsum(abs(ld.p0_kw) for ld in loads)
    if pos_weight > 1e-15:
        weighted_ratio = (
            math.fsum(
                abs(ld.p0_kw) * (v_pu[i] / ld.v0_pu) for i, ld in enumerate(loads)
            )
            / pos_weight
        )
        theo_cvr = (
            math.fsum(abs(ld.p0_kw) * math.fsum((2.0 * ld.z_p, ld.i_p)) for ld in loads)
            / pos_weight
        )
    else:
        weighted_ratio = math.fsum(v_pu) / len(v_pu)
        theo_cvr = 0.0

    dv_rel = weighted_ratio - 1.0
    if abs(total_p0) <= 1e-15:
        cvr_factor = 0.0
    elif abs(dv_rel) <= 1e-12:
        cvr_factor = theo_cvr
    else:
        cvr_factor = ((total_p - total_p0) / total_p0) / dv_rel

    return (total_p0, total_p, cvr_savings_kw, weighted_ratio, cvr_factor)


def solve_radial_lindistflow_equilibrium(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve single-step radial LinDistFlow + ZIP load + IEEE 1547 equilibrium.

    Args:
        payload: Dict with ``network``, optional ``v_slack_pu`` (pu > 0) or
            ``v_primary_pu``/``tap_position``/``tap_step_pu``, ``loads``
            (``bus_id -> {p0_kw, q0_kvar, ...}``), optional ``inverters``
            (``bus_id -> inverter spec``), voltage limits (``v_min_pu``,
            ``v_max_pu``, ``en50160_v_min_pu``, ``en50160_v_max_pu``),
            ``tol_pu`` (default 1e-12), ``max_iterations`` (default 500),
            and ``dt_hours`` (default 1.0).

    Returns:
        Dict with convergence diagnostics (``converged``, ``iterations``,
        ``max_residual_pu``, ``lipschitz_bound``, ``damping_alpha``,
        ``estimated_contraction_factor``), nodal voltages, loads, DER active/
        reactive outputs & curtailment, branch flows & ``I^2 R`` losses, CVR
        savings/factor, and EN 50160 / planning voltage violation summaries.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")

    feeder = _compile_feeder(payload["network"])
    if "v_slack_pu" in payload and payload["v_slack_pu"] is not None:
        v_slack_pu = _as_positive_float(payload["v_slack_pu"], "v_slack_pu")
    else:
        v_primary = _as_positive_float(
            payload.get("v_primary_pu", _DEFAULT_V_NOM_PU), "v_primary_pu"
        )
        tap_pos = _as_int(
            payload.get("tap_position", _DEFAULT_TAP_INIT), "tap_position"
        )
        tap_step = _as_positive_float(
            payload.get("tap_step_pu", _DEFAULT_TAP_STEP_PU), "tap_step_pu"
        )
        v_slack_pu = v_primary * (1.0 + tap_pos * tap_step)
        if v_slack_pu <= 0.0:
            raise ValueError(f"Resulting v_slack_pu must be > 0, got {v_slack_pu}")

    v_min_pu = _as_positive_float(
        payload.get("v_min_pu", _DEFAULT_V_MIN_PU), "v_min_pu"
    )
    v_max_pu = _as_positive_float(
        payload.get("v_max_pu", _DEFAULT_V_MAX_PU), "v_max_pu"
    )
    if v_min_pu >= v_max_pu:
        raise ValueError(f"v_min_pu ({v_min_pu}) must be < v_max_pu ({v_max_pu})")

    en_min = _as_positive_float(
        payload.get("en50160_v_min_pu", _DEFAULT_EN50160_V_MIN_PU), "en50160_v_min_pu"
    )
    en_max = _as_positive_float(
        payload.get("en50160_v_max_pu", _DEFAULT_EN50160_V_MAX_PU), "en50160_v_max_pu"
    )
    if en_min >= en_max:
        raise ValueError(
            f"en50160_v_min_pu ({en_min}) must be < en50160_v_max_pu ({en_max})"
        )

    tol_pu = _as_positive_float(payload.get("tol_pu", _DEFAULT_TOL_PU), "tol_pu")
    max_iter = _as_int(
        payload.get("max_iterations", _DEFAULT_MAX_ITERATIONS), "max_iterations"
    )
    if max_iter < 1:
        raise ValueError(f"max_iterations must be >= 1, got {max_iter}")
    dt_hours = _as_positive_float(
        payload.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours"
    )

    loads = _compile_loads_for_step(feeder, payload.get("loads"))
    inverters = _compile_inverters_for_step(feeder, None, payload.get("inverters"))

    core = _solve_equilibrium_core(
        feeder,
        v_slack_pu,
        loads,
        inverters,
        tol_pu=tol_pu,
        max_iterations=max_iter,
    )

    total_p0, total_p, cvr_kw, avg_v, cvr_factor = _compute_cvr_metrics(
        loads, core.v_pu, core.p_load_kw
    )
    total_q = math.fsum(core.q_load_kvar)
    total_der_p = math.fsum(core.p_der_kw)
    total_der_q = math.fsum(core.q_der_kvar)
    total_curt = math.fsum(core.p_curt_kw)
    total_loss_p = math.fsum(core.p_loss_kw)
    total_loss_q = math.fsum(core.q_loss_kvar)
    total_overload = math.fsum(core.overload_kva)

    substation_p_kw = math.fsum((total_p, -total_der_p, total_loss_p))
    substation_q_kvar = math.fsum((total_q, -total_der_q, total_loss_q))

    viol_pu, max_viol_pu, viol_buses = _compute_voltage_violations(
        feeder, core.v_pu, v_min_pu, v_max_pu
    )
    en_viol_pu = math.fsum(
        max(0.0, en_min - vi) + max(0.0, vi - en_max) for vi in core.v_pu
    )

    branch_flows: list[dict[str, Any]] = []
    for i in range(1, len(feeder.bus_ids)):
        p_kw_br = core.p_flow_pu[i] * feeder.base_kva
        q_kvar_br = core.q_flow_pu[i] * feeder.base_kva
        s_kva_br = math.hypot(p_kw_br, q_kvar_br)
        loading_pct = (
            (s_kva_br / feeder.s_max_kva[i]) * 100.0
            if feeder.s_max_kva[i] > 0.0
            else 0.0
        )
        branch_flows.append(
            {
                "id": feeder.branch_ids[i],
                "from_bus": feeder.bus_ids[feeder.parent[i]],
                "to_bus": feeder.bus_ids[i],
                "p_kw": p_kw_br,
                "q_kvar": q_kvar_br,
                "s_kva": s_kva_br,
                "i_sq_pu": core.i_sq_pu[i],
                "p_loss_kw": core.p_loss_kw[i],
                "q_loss_kvar": core.q_loss_kvar[i],
                "loading_pct": loading_pct,
                "overload_kva": core.overload_kva[i],
            }
        )

    return {
        "converged": core.converged,
        "iterations": core.iterations,
        "max_residual_pu": core.max_residual_pu,
        "lipschitz_bound": core.lipschitz_bound,
        "damping_alpha": core.damping_alpha,
        "estimated_contraction_factor": core.estimated_contraction_factor,
        "voltage_collapse": core.voltage_collapse,
        "v_slack_pu": core.v_slack_pu,
        "bus_voltages_pu": {bid: core.v_pu[i] for i, bid in enumerate(feeder.bus_ids)},
        "bus_voltages_sq_pu": {
            bid: core.u_pu[i] for i, bid in enumerate(feeder.bus_ids)
        },
        "bus_loads_kw": {
            bid: core.p_load_kw[i] for i, bid in enumerate(feeder.bus_ids)
        },
        "bus_loads_kvar": {
            bid: core.q_load_kvar[i] for i, bid in enumerate(feeder.bus_ids)
        },
        "bus_der_kw": {bid: core.p_der_kw[i] for i, bid in enumerate(feeder.bus_ids)},
        "bus_der_kvar": {
            bid: core.q_der_kvar[i] for i, bid in enumerate(feeder.bus_ids)
        },
        "bus_der_curtailed_kw": {
            bid: core.p_curt_kw[i] for i, bid in enumerate(feeder.bus_ids)
        },
        "branch_flows": branch_flows,
        "total_base_load_kw": total_p0,
        "total_load_kw": total_p,
        "total_load_kvar": total_q,
        "total_der_kw": total_der_p,
        "total_der_kvar": total_der_q,
        "total_der_curtailed_kw": total_curt,
        "total_loss_kw": total_loss_p,
        "total_loss_kvar": total_loss_q,
        "substation_p_kw": substation_p_kw,
        "substation_q_kvar": substation_q_kvar,
        "min_voltage_pu": min(core.v_pu),
        "max_voltage_pu": max(core.v_pu),
        "weighted_avg_voltage_pu": avg_v,
        "cvr_savings_kw": cvr_kw,
        "cvr_savings_kwh": cvr_kw * dt_hours,
        "cvr_factor": cvr_factor,
        "total_voltage_violation_pu": viol_pu,
        "max_voltage_violation_pu": max_viol_pu,
        "violated_buses": viol_buses,
        "en50160_violation_pu": en_viol_pu,
        "en50160_compliant": en_viol_pu <= 0.0,
        "total_thermal_overload_kva": total_overload,
    }


# ---------------------------------------------------------------------------
# Exact Discrete OLTC Tap-Changer Dynamic Programming
# ---------------------------------------------------------------------------
def _solve_oltc_dp(
    stage_costs: list[list[float]],
    init_idx: int,
    wear_cost_eur_per_step: float,
    max_tap_ops: int | None,
    max_tap_ops_per_day: int | None,
    steps_per_day: int | None,
    max_step_per_interval: int | None,
) -> tuple[list[int], float]:
    """Compute exact globally optimal discrete tap index sequence via DP.

    Handles all combinations of horizon budget (``max_tap_ops``), daily budget
    (``max_tap_ops_per_day``), and per-interval max step
    (``max_step_per_interval``) with exact state-space dynamic programming.
    """
    n_steps = len(stage_costs)
    n_taps = len(stage_costs[0])
    step_cap = (
        n_taps - 1
        if max_step_per_interval is None
        else min(n_taps - 1, max_step_per_interval)
    )

    # Case 1: Unlimited tap operations budget -> O(T * K * step_cap)
    if max_tap_ops is None and max_tap_ops_per_day is None:
        prev_cost = [_INF] * n_taps
        prev_ops = [0] * n_taps
        back: list[list[int]] = []

        # t = 0 transition from init_idx
        row0_back = [-1] * n_taps
        lo0 = max(0, init_idx - step_cap)
        hi0 = min(n_taps - 1, init_idx + step_cap)
        for k in range(lo0, hi0 + 1):
            delta = abs(k - init_idx)
            prev_cost[k] = stage_costs[0][k] + wear_cost_eur_per_step * delta
            prev_ops[k] = delta
            row0_back[k] = init_idx
        back.append(row0_back)

        for t in range(1, n_steps):
            cur_cost = [_INF] * n_taps
            cur_ops = [0] * n_taps
            row_back = [-1] * n_taps
            sc_t = stage_costs[t]
            for k in range(n_taps):
                lo = max(0, k - step_cap)
                hi = min(n_taps - 1, k + step_cap)
                best_c = _INF
                best_o = 0
                best_p = -1
                sc_tk = sc_t[k]
                for pk in range(lo, hi + 1):
                    pc = prev_cost[pk]
                    if pc == _INF:
                        continue
                    delta = abs(k - pk)
                    cand_c = pc + sc_tk + wear_cost_eur_per_step * delta
                    cand_o = prev_ops[pk] + delta
                    if cand_c < best_c or (cand_c == best_c and cand_o < best_o):
                        best_c = cand_c
                        best_o = cand_o
                        best_p = pk
                cur_cost[k] = best_c
                cur_ops[k] = best_o
                row_back[k] = best_p
            prev_cost = cur_cost
            prev_ops = cur_ops
            back.append(row_back)

        best_k = 0
        best_total = _INF
        best_total_ops = 0
        for k in range(n_taps):
            if prev_cost[k] < best_total or (
                prev_cost[k] == best_total and prev_ops[k] < best_total_ops
            ):
                best_total = prev_cost[k]
                best_total_ops = prev_ops[k]
                best_k = k

        traj = [0] * n_steps
        cur_k = best_k
        for t in range(n_steps - 1, -1, -1):
            traj[t] = cur_k
            cur_k = back[t][cur_k]
        return (traj, best_total)

    # Case 2: Single budget dimension (horizon-only OR daily-only)
    if max_tap_ops is None or max_tap_ops_per_day is None:
        is_daily = max_tap_ops_per_day is not None
        budget = max_tap_ops_per_day if is_daily else max_tap_ops
        assert budget is not None
        eff_budget = min(
            budget,
            (steps_per_day if is_daily and steps_per_day is not None else n_steps)
            * step_cap,
        )

        # dp[k][u] = min cost ending at tap k with u switches used in current window
        prev_dp: list[list[float]] = [[_INF] * (eff_budget + 1) for _ in range(n_taps)]
        # back_ptr[t][k][u] = (prev_k, prev_u)
        back_2d: list[list[list[tuple[int, int]]]] = []

        # t = 0
        b0: list[list[tuple[int, int]]] = [
            [(-1, -1)] * (eff_budget + 1) for _ in range(n_taps)
        ]
        lo0 = max(0, init_idx - min(step_cap, eff_budget))
        hi0 = min(n_taps - 1, init_idx + min(step_cap, eff_budget))
        for k in range(lo0, hi0 + 1):
            delta = abs(k - init_idx)
            prev_dp[k][delta] = stage_costs[0][k] + wear_cost_eur_per_step * delta
            b0[k][delta] = (init_idx, 0)
        back_2d.append(b0)

        for t in range(1, n_steps):
            day_reset = (
                is_daily and steps_per_day is not None and (t % steps_per_day == 0)
            )
            sc_t = stage_costs[t]
            cur_dp: list[list[float]] = [
                [_INF] * (eff_budget + 1) for _ in range(n_taps)
            ]
            bt: list[list[tuple[int, int]]] = [
                [(-1, -1)] * (eff_budget + 1) for _ in range(n_taps)
            ]

            if day_reset:
                # Collapse prior day's switching counter for each ending tap pk
                best_prev_cost = [_INF] * n_taps
                best_prev_u = [-1] * n_taps
                for pk in range(n_taps):
                    row_pk = prev_dp[pk]
                    bc = _INF
                    bu = -1
                    for pu in range(eff_budget + 1):
                        val = row_pk[pu]
                        if val < bc:
                            bc = val
                            bu = pu
                    best_prev_cost[pk] = bc
                    best_prev_u[pk] = bu

                max_delta = min(step_cap, eff_budget)
                for k in range(n_taps):
                    lo = max(0, k - max_delta)
                    hi = min(n_taps - 1, k + max_delta)
                    sc_tk = sc_t[k]
                    for pk in range(lo, hi + 1):
                        pc = best_prev_cost[pk]
                        if pc == _INF:
                            continue
                        delta = abs(k - pk)
                        cand = pc + sc_tk + wear_cost_eur_per_step * delta
                        if cand < cur_dp[k][delta]:
                            cur_dp[k][delta] = cand
                            bt[k][delta] = (pk, best_prev_u[pk])
            else:
                # Track active prev states to avoid scanning unreachable cells
                active_prev: list[list[tuple[int, float]]] = []
                for pk in range(n_taps):
                    row_pk = prev_dp[pk]
                    active_prev.append(
                        [
                            (pu, row_pk[pu])
                            for pu in range(eff_budget + 1)
                            if row_pk[pu] < _INF
                        ]
                    )

                for k in range(n_taps):
                    lo = max(0, k - step_cap)
                    hi = min(n_taps - 1, k + step_cap)
                    sc_tk = sc_t[k]
                    cur_row = cur_dp[k]
                    bt_row = bt[k]
                    for pk in range(lo, hi + 1):
                        delta = abs(k - pk)
                        if delta > eff_budget:
                            continue
                        add_cost = sc_tk + wear_cost_eur_per_step * delta
                        max_pu = eff_budget - delta
                        for pu, pc in active_prev[pk]:
                            if pu > max_pu:
                                break
                            nu = pu + delta
                            cand = pc + add_cost
                            if cand < cur_row[nu]:
                                cur_row[nu] = cand
                                bt_row[nu] = (pk, pu)

            prev_dp = cur_dp
            back_2d.append(bt)

        best_k = 0
        best_u = 0
        best_total = _INF
        for k in range(n_taps):
            for u in range(eff_budget + 1):
                val = prev_dp[k][u]
                if val < best_total or (val == best_total and u < best_u):
                    best_total = val
                    best_k = k
                    best_u = u

        traj = [0] * n_steps
        cur_k, cur_u = best_k, best_u
        for t in range(n_steps - 1, -1, -1):
            traj[t] = cur_k
            cur_k, cur_u = back_2d[t][cur_k][cur_u]
        return (traj, best_total)

    # Case 3: Both horizon AND daily switching budgets active simultaneously
    assert steps_per_day is not None
    b_hor = min(max_tap_ops, n_steps * step_cap)
    b_day = min(max_tap_ops_per_day, steps_per_day * step_cap)

    # Sparse exact DP: state = (k, day_u, hor_u) -> cost
    prev_states: dict[tuple[int, int, int], float] = {}
    back_3d: list[dict[tuple[int, int, int], tuple[int, int, int]]] = []

    b0_3d: dict[tuple[int, int, int], tuple[int, int, int]] = {}
    max_d0 = min(step_cap, b_day, b_hor)
    for k in range(max(0, init_idx - max_d0), min(n_taps - 1, init_idx + max_d0) + 1):
        delta = abs(k - init_idx)
        prev_states[(k, delta, delta)] = (
            stage_costs[0][k] + wear_cost_eur_per_step * delta
        )
        b0_3d[(k, delta, delta)] = (init_idx, 0, 0)
    back_3d.append(b0_3d)

    for t in range(1, n_steps):
        day_reset = t % steps_per_day == 0
        sc_t = stage_costs[t]
        cur_states: dict[tuple[int, int, int], float] = {}
        bt_3d: dict[tuple[int, int, int], tuple[int, int, int]] = {}

        if day_reset:
            # Collapse day_u for each (pk, hu)
            collapsed: dict[tuple[int, int], tuple[float, int]] = {}
            for (pk, du, hu), pc in prev_states.items():
                key = (pk, hu)
                existing = collapsed.get(key)
                if existing is None or pc < existing[0]:
                    collapsed[key] = (pc, du)

            for (pk, hu), (pc, best_du) in collapsed.items():
                rem_hor = b_hor - hu
                max_d = min(step_cap, b_day, rem_hor)
                lo = max(0, pk - max_d)
                hi = min(n_taps - 1, pk + max_d)
                for k in range(lo, hi + 1):
                    delta = abs(k - pk)
                    nstate = (k, delta, hu + delta)
                    cand = pc + sc_t[k] + wear_cost_eur_per_step * delta
                    old = cur_states.get(nstate)
                    if old is None or cand < old:
                        cur_states[nstate] = cand
                        bt_3d[nstate] = (pk, best_du, hu)
        else:
            for (pk, du, hu), pc in prev_states.items():
                max_d = min(step_cap, b_day - du, b_hor - hu)
                lo = max(0, pk - max_d)
                hi = min(n_taps - 1, pk + max_d)
                for k in range(lo, hi + 1):
                    delta = abs(k - pk)
                    nstate = (k, du + delta, hu + delta)
                    cand = pc + sc_t[k] + wear_cost_eur_per_step * delta
                    old = cur_states.get(nstate)
                    if old is None or cand < old:
                        cur_states[nstate] = cand
                        bt_3d[nstate] = (pk, du, hu)

        prev_states = cur_states
        back_3d.append(bt_3d)

    best_state: tuple[int, int, int] | None = None
    best_total = _INF
    for state, val in prev_states.items():
        if val < best_total or (
            val == best_total and best_state is not None and state[2] < best_state[2]
        ):
            best_total = val
            best_state = state

    assert best_state is not None
    traj = [0] * n_steps
    cur_state = best_state
    for t in range(n_steps - 1, -1, -1):
        traj[t] = cur_state[0]
        cur_state = back_3d[t][cur_state]
    return (traj, best_total)


def _evaluate_trajectory_summary(
    feeder: _CompiledFeeder,
    step_loads: list[list[_CompiledLoad]],
    step_inverters: list[list[_CompiledInverter | None]],
    v_primary_series: list[float],
    tap_positions: list[int],
    tap_init: int,
    tap_step_pu: float,
    wear_cost_eur_per_step: float,
    loss_prices: list[float],
    cvr_prices: list[float],
    curt_prices: list[float],
    voltage_penalty: float,
    thermal_penalty: float,
    v_min_pu: float,
    v_max_pu: float,
    en_min_pu: float,
    en_max_pu: float,
    dt_hours: float,
    tol_pu: float,
    max_iter: int,
    rx_cache: tuple[list[list[float]], list[list[float]]] | None,
    *,
    collect_timeseries: bool = False,
    v_init_series: list[list[float]] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], float, float]:
    """Evaluate a complete tap trajectory and return KPIs, timeseries, avg V, peak load."""
    n_steps = len(tap_positions)
    wear_costs: list[float] = []
    loss_costs: list[float] = []
    cvr_costs: list[float] = []
    curt_costs: list[float] = []
    viol_costs: list[float] = []
    therm_costs: list[float] = []

    loss_kwh_list: list[float] = []
    load_kwh_list: list[float] = []
    base_load_kwh_list: list[float] = []
    der_kwh_list: list[float] = []
    curt_kwh_list: list[float] = []
    viol_pu_h_list: list[float] = []

    w_v_num_terms: list[float] = []
    w_v_den_terms: list[float] = []
    theo_cvr_num_terms: list[float] = []

    max_viol_pu = 0.0
    en50160_viol_steps = 0
    min_v_all = _INF
    max_v_all = 0.0
    max_res_all = 0.0
    all_converged = True
    peak_load_kw = 0.0

    timeseries: list[dict[str, Any]] = []
    prev_tap = tap_init

    for t in range(n_steps):
        tap_k = tap_positions[t]
        delta_k = abs(tap_k - prev_tap)
        prev_tap = tap_k

        v_slack = v_primary_series[t] * (1.0 + tap_k * tap_step_pu)
        core = _solve_equilibrium_core(
            feeder,
            v_slack,
            step_loads[t],
            step_inverters[t],
            tol_pu=tol_pu,
            max_iterations=max_iter,
            v_init=None if v_init_series is None else v_init_series[t],
            rx_cache=rx_cache,
        )

        total_p0, total_p, cvr_kw, avg_v, _ = _compute_cvr_metrics(
            step_loads[t], core.v_pu, core.p_load_kw
        )
        total_der_p = math.fsum(core.p_der_kw)
        total_der_q = math.fsum(core.q_der_kvar)
        total_curt_p = math.fsum(core.p_curt_kw)
        total_loss_p = math.fsum(core.p_loss_kw)
        total_overload = math.fsum(core.overload_kva)

        viol_pu, step_max_viol, _ = _compute_voltage_violations(
            feeder, core.v_pu, v_min_pu, v_max_pu
        )
        en_viol = math.fsum(
            max(0.0, en_min_pu - vi) + max(0.0, vi - en_max_pu) for vi in core.v_pu
        )
        if en_viol > 0.0:
            en50160_viol_steps += 1

        step_wear = wear_cost_eur_per_step * delta_k
        step_loss_cost = total_loss_p * dt_hours * loss_prices[t]
        step_cvr_cost = total_p * dt_hours * cvr_prices[t]
        step_curt_cost = total_curt_p * dt_hours * curt_prices[t]
        step_viol_cost = viol_pu * dt_hours * voltage_penalty
        step_therm_cost = total_overload * dt_hours * thermal_penalty

        wear_costs.append(step_wear)
        loss_costs.append(step_loss_cost)
        cvr_costs.append(step_cvr_cost)
        curt_costs.append(step_curt_cost)
        viol_costs.append(step_viol_cost)
        therm_costs.append(step_therm_cost)

        loss_kwh_list.append(total_loss_p * dt_hours)
        load_kwh_list.append(total_p * dt_hours)
        base_load_kwh_list.append(total_p0 * dt_hours)
        der_kwh_list.append(total_der_p * dt_hours)
        curt_kwh_list.append(total_curt_p * dt_hours)
        viol_pu_h_list.append(viol_pu * dt_hours)

        pos_w = math.fsum(abs(ld.p0_kw) for ld in step_loads[t])
        if pos_w > 1e-15:
            w_v_num_terms.append(pos_w * avg_v)
            w_v_den_terms.append(pos_w)
            theo_cvr_num_terms.append(
                math.fsum(
                    abs(ld.p0_kw) * math.fsum((2.0 * ld.z_p, ld.i_p))
                    for ld in step_loads[t]
                )
            )

        if step_max_viol > max_viol_pu:
            max_viol_pu = step_max_viol
        step_min_v = min(core.v_pu)
        step_max_v = max(core.v_pu)
        if step_min_v < min_v_all:
            min_v_all = step_min_v
        if step_max_v > max_v_all:
            max_v_all = step_max_v
        if core.max_residual_pu > max_res_all:
            max_res_all = core.max_residual_pu
        if not core.converged:
            all_converged = False
        if total_p > peak_load_kw:
            peak_load_kw = total_p

        if collect_timeseries:
            stage_c = math.fsum(
                (
                    step_loss_cost,
                    step_cvr_cost,
                    step_curt_cost,
                    step_viol_cost,
                    step_therm_cost,
                )
            )
            timeseries.append(
                {
                    "step": t,
                    "tap_position": tap_k,
                    "tap_change": delta_k,
                    "v_slack_pu": v_slack,
                    "min_voltage_pu": step_min_v,
                    "max_voltage_pu": step_max_v,
                    "weighted_avg_voltage_pu": avg_v,
                    "total_load_kw": total_p,
                    "total_base_load_kw": total_p0,
                    "cvr_savings_kw": cvr_kw,
                    "total_der_kw": total_der_p,
                    "total_der_kvar": total_der_q,
                    "total_curtailed_kw": total_curt_p,
                    "total_loss_kw": total_loss_p,
                    "total_voltage_violation_pu": viol_pu,
                    "en50160_violation_pu": en_viol,
                    "stage_cost_eur": stage_c,
                    "tap_wear_cost_eur": step_wear,
                    "max_residual_pu": core.max_residual_pu,
                    "converged": core.converged,
                }
            )

    wear_eur = math.fsum(wear_costs)
    loss_eur = math.fsum(loss_costs)
    cvr_eur = math.fsum(cvr_costs)
    curt_eur = math.fsum(curt_costs)
    viol_eur = math.fsum(viol_costs)
    therm_eur = math.fsum(therm_costs)
    total_cost_eur = math.fsum(
        (wear_eur, loss_eur, cvr_eur, curt_eur, viol_eur, therm_eur)
    )

    total_loss_kwh = math.fsum(loss_kwh_list)
    total_load_kwh = math.fsum(load_kwh_list)
    total_base_load_kwh = math.fsum(base_load_kwh_list)
    total_der_kwh = math.fsum(der_kwh_list)
    total_curt_kwh = math.fsum(curt_kwh_list)
    total_viol_pu_h = math.fsum(viol_pu_h_list)

    w_den = math.fsum(w_v_den_terms)
    if w_den > 1e-15:
        horizon_avg_v = math.fsum(w_v_num_terms) / w_den
        horizon_theo_cvr = math.fsum(theo_cvr_num_terms) / w_den
    else:
        horizon_avg_v = 1.0
        horizon_theo_cvr = 0.0

    cvr_vs_nom_kwh = total_base_load_kwh - total_load_kwh
    dv_nom = horizon_avg_v - 1.0
    if abs(total_base_load_kwh) <= 1e-15:
        cvr_factor_nom = 0.0
    elif abs(dv_nom) <= 1e-12:
        cvr_factor_nom = horizon_theo_cvr
    else:
        cvr_factor_nom = (
            (total_load_kwh - total_base_load_kwh) / total_base_load_kwh
        ) / dv_nom

    summary: dict[str, Any] = {
        "total_cost_eur": total_cost_eur,
        "tap_wear_cost_eur": wear_eur,
        "loss_cost_eur": loss_eur,
        "cvr_energy_cost_eur": cvr_eur,
        "curtailment_cost_eur": curt_eur,
        "voltage_violation_cost_eur": viol_eur,
        "thermal_overload_cost_eur": therm_eur,
        "total_loss_kwh": total_loss_kwh,
        "total_load_kwh": total_load_kwh,
        "total_base_load_kwh": total_base_load_kwh,
        "total_der_kwh": total_der_kwh,
        "total_curtailed_kwh": total_curt_kwh,
        "total_voltage_violation_pu_h": total_viol_pu_h,
        "max_voltage_violation_pu": max_viol_pu,
        "en50160_violation_steps": en50160_viol_steps,
        "min_voltage_pu": min_v_all,
        "max_voltage_pu": max_v_all,
        "max_fixed_point_residual_pu": max_res_all,
        "all_converged": all_converged,
        "cvr_savings_vs_nominal_kwh": cvr_vs_nom_kwh,
        "cvr_factor_vs_nominal": cvr_factor_nom,
    }
    return (summary, timeseries, horizon_avg_v, peak_load_kw)


def optimize_oltc_volt_var_vvo(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve exact multi-period discrete OLTC Volt-Var Optimization via DP.

    Args:
        payload: Dict with:
            - ``network``: Radial network definition dict.
            - ``timesteps``: Non-empty list of per-step dicts containing
              ``loads``, optional ``inverters`` overrides, ``v_primary_pu``,
              and per-step energy/loss/CVR/curtailment prices (EUR/kWh).
            - ``inverters`` (optional): Base per-bus IEEE 1547 inverter specs.
            - ``oltc`` (optional): ``tap_min``, ``tap_max``, ``tap_init``,
              ``tap_step_pu``, ``wear_cost_eur_per_step``, ``max_tap_ops``,
              ``max_tap_ops_per_day``, ``max_step_per_interval``.
            - ``economics`` (optional): ``dt_hours``, ``energy_price_eur_per_kwh``,
              ``loss_price_eur_per_kwh``, ``cvr_price_eur_per_kwh``,
              ``curtailment_price_eur_per_kwh``, ``voltage_penalty_eur_per_pu_h``,
              ``thermal_penalty_eur_per_kva_h``.
            - ``limits`` (optional): ``v_min_pu``, ``v_max_pu``,
              ``en50160_v_min_pu``, ``en50160_v_max_pu``.
            - ``solver`` (optional): ``tol_pu``, ``max_iterations``,
              ``include_timeseries`` (default True), ``include_stage_costs``
              (default False).

    Returns:
        Dict with exact optimal ``tap_positions``, ``tap_changes``,
        ``total_tap_operations``, ``max_daily_tap_operations``,
        ``optimized``, ``baseline`` (fixed tap ``k_init`` with configured
        inverters), ``passive_baseline`` (fixed tap ``k_init`` with reactive
        deadband), ``comparison``, optional ``stage_costs_eur`` and ``tap_grid``,
        and ``timeseries``.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")

    feeder = _compile_feeder(payload["network"])

    raw_steps = payload.get("timesteps")
    if not isinstance(raw_steps, list) or len(raw_steps) == 0:
        raise ValueError("payload.timesteps must be a non-empty list")
    n_steps = len(raw_steps)

    # Parse OLTC configuration
    oltc = payload.get("oltc", {})
    if not isinstance(oltc, dict):
        raise ValueError("payload.oltc must be a dict")
    tap_min = _as_int(oltc.get("tap_min", _DEFAULT_TAP_MIN), "oltc.tap_min")
    tap_max = _as_int(oltc.get("tap_max", _DEFAULT_TAP_MAX), "oltc.tap_max")
    if tap_min > tap_max:
        raise ValueError(f"oltc.tap_min ({tap_min}) must be <= tap_max ({tap_max})")
    tap_init = _as_int(oltc.get("tap_init", _DEFAULT_TAP_INIT), "oltc.tap_init")
    if not (tap_min <= tap_init <= tap_max):
        raise ValueError(
            f"oltc.tap_init ({tap_init}) must lie in [{tap_min}, {tap_max}]"
        )
    tap_step_pu = _as_positive_float(
        oltc.get("tap_step_pu", _DEFAULT_TAP_STEP_PU), "oltc.tap_step_pu"
    )
    wear_cost = _as_non_negative_float(
        oltc.get("wear_cost_eur_per_step", _DEFAULT_TAP_WEAR_COST_EUR),
        "oltc.wear_cost_eur_per_step",
    )
    max_tap_ops = (
        _as_non_negative_int(oltc["max_tap_ops"], "oltc.max_tap_ops")
        if oltc.get("max_tap_ops") is not None
        else None
    )
    max_tap_ops_per_day = (
        _as_non_negative_int(oltc["max_tap_ops_per_day"], "oltc.max_tap_ops_per_day")
        if oltc.get("max_tap_ops_per_day") is not None
        else None
    )
    max_step_per_interval = (
        _as_non_negative_int(
            oltc["max_step_per_interval"], "oltc.max_step_per_interval"
        )
        if oltc.get("max_step_per_interval") is not None
        else None
    )

    # Parse economics
    econ = payload.get("economics", {})
    if not isinstance(econ, dict):
        raise ValueError("payload.economics must be a dict")
    dt_hours = _as_positive_float(
        econ.get("dt_hours", _DEFAULT_DT_HOURS), "economics.dt_hours"
    )
    default_energy_price = _as_finite_float(
        econ.get("energy_price_eur_per_kwh", _DEFAULT_ENERGY_PRICE_EUR_PER_KWH),
        "economics.energy_price_eur_per_kwh",
    )
    default_loss_price = (
        _as_finite_float(
            econ["loss_price_eur_per_kwh"], "economics.loss_price_eur_per_kwh"
        )
        if econ.get("loss_price_eur_per_kwh") is not None
        else default_energy_price
    )
    default_cvr_price = (
        _as_finite_float(
            econ["cvr_price_eur_per_kwh"], "economics.cvr_price_eur_per_kwh"
        )
        if econ.get("cvr_price_eur_per_kwh") is not None
        else default_energy_price
    )
    default_curt_price = (
        _as_finite_float(
            econ["curtailment_price_eur_per_kwh"],
            "economics.curtailment_price_eur_per_kwh",
        )
        if econ.get("curtailment_price_eur_per_kwh") is not None
        else default_energy_price
    )
    voltage_penalty = _as_non_negative_float(
        econ.get("voltage_penalty_eur_per_pu_h", _DEFAULT_VOLTAGE_PENALTY_EUR_PER_PU_H),
        "economics.voltage_penalty_eur_per_pu_h",
    )
    thermal_penalty = _as_non_negative_float(
        econ.get(
            "thermal_penalty_eur_per_kva_h", _DEFAULT_THERMAL_PENALTY_EUR_PER_KVA_H
        ),
        "economics.thermal_penalty_eur_per_kva_h",
    )

    steps_per_day_raw = 24.0 / dt_hours
    steps_per_day_int = int(round(steps_per_day_raw))
    if abs(steps_per_day_raw - steps_per_day_int) <= 1e-9 and steps_per_day_int >= 1:
        steps_per_day: int | None = steps_per_day_int
    else:
        steps_per_day = None
        if max_tap_ops_per_day is not None:
            raise ValueError(
                f"oltc.max_tap_ops_per_day requires 24.0 / dt_hours to be a positive integer, "
                f"got dt_hours={dt_hours}"
            )

    # Parse voltage limits
    limits = payload.get("limits", {})
    if not isinstance(limits, dict):
        raise ValueError("payload.limits must be a dict")
    v_min_pu = _as_positive_float(
        limits.get("v_min_pu", _DEFAULT_V_MIN_PU), "limits.v_min_pu"
    )
    v_max_pu = _as_positive_float(
        limits.get("v_max_pu", _DEFAULT_V_MAX_PU), "limits.v_max_pu"
    )
    if v_min_pu >= v_max_pu:
        raise ValueError(
            f"limits.v_min_pu ({v_min_pu}) must be < v_max_pu ({v_max_pu})"
        )
    en_min_pu = _as_positive_float(
        limits.get("en50160_v_min_pu", _DEFAULT_EN50160_V_MIN_PU),
        "limits.en50160_v_min_pu",
    )
    en_max_pu = _as_positive_float(
        limits.get("en50160_v_max_pu", _DEFAULT_EN50160_V_MAX_PU),
        "limits.en50160_v_max_pu",
    )
    if en_min_pu >= en_max_pu:
        raise ValueError(
            f"limits.en50160_v_min_pu ({en_min_pu}) must be < en50160_v_max_pu ({en_max_pu})"
        )

    # Parse solver options
    solver_cfg = payload.get("solver", {})
    if not isinstance(solver_cfg, dict):
        raise ValueError("payload.solver must be a dict")
    tol_pu = _as_positive_float(
        solver_cfg.get("tol_pu", _DEFAULT_TOL_PU), "solver.tol_pu"
    )
    max_iter = _as_int(
        solver_cfg.get("max_iterations", _DEFAULT_MAX_ITERATIONS),
        "solver.max_iterations",
    )
    if max_iter < 1:
        raise ValueError(f"solver.max_iterations must be >= 1, got {max_iter}")
    include_timeseries = _as_bool(
        solver_cfg.get("include_timeseries", True), "solver.include_timeseries"
    )
    include_stage_costs = _as_bool(
        solver_cfg.get("include_stage_costs", False), "solver.include_stage_costs"
    )

    default_v_primary = _as_positive_float(
        payload.get("v_primary_pu", _DEFAULT_V_NOM_PU), "v_primary_pu"
    )
    base_inverters = payload.get("inverters")

    # Compile all timesteps upfront (immutable read from payload)
    step_loads: list[list[_CompiledLoad]] = []
    step_inverters: list[list[_CompiledInverter | None]] = []
    step_passive_inverters: list[list[_CompiledInverter | None]] = []
    v_primary_series: list[float] = []
    loss_prices: list[float] = []
    cvr_prices: list[float] = []
    curt_prices: list[float] = []

    for t, step in enumerate(raw_steps):
        if not isinstance(step, dict):
            raise ValueError(f"timesteps[{t}] must be a dict")
        vp = _as_positive_float(
            step.get("v_primary_pu", default_v_primary), f"timesteps[{t}].v_primary_pu"
        )
        v_primary_series.append(vp)

        step_energy = (
            _as_finite_float(
                step["energy_price_eur_per_kwh"],
                f"timesteps[{t}].energy_price_eur_per_kwh",
            )
            if step.get("energy_price_eur_per_kwh") is not None
            else None
        )
        lp = (
            _as_finite_float(
                step["loss_price_eur_per_kwh"],
                f"timesteps[{t}].loss_price_eur_per_kwh",
            )
            if step.get("loss_price_eur_per_kwh") is not None
            else (step_energy if step_energy is not None else default_loss_price)
        )
        cp = (
            _as_finite_float(
                step["cvr_price_eur_per_kwh"],
                f"timesteps[{t}].cvr_price_eur_per_kwh",
            )
            if step.get("cvr_price_eur_per_kwh") is not None
            else (step_energy if step_energy is not None else default_cvr_price)
        )
        cup = (
            _as_finite_float(
                step["curtailment_price_eur_per_kwh"],
                f"timesteps[{t}].curtailment_price_eur_per_kwh",
            )
            if step.get("curtailment_price_eur_per_kwh") is not None
            else (step_energy if step_energy is not None else default_curt_price)
        )
        loss_prices.append(lp)
        cvr_prices.append(cp)
        curt_prices.append(cup)

        step_loads.append(_compile_loads_for_step(feeder, step.get("loads")))
        step_inverters.append(
            _compile_inverters_for_step(feeder, base_inverters, step.get("inverters"))
        )
        step_passive_inverters.append(
            _compile_inverters_for_step(
                feeder, base_inverters, step.get("inverters"), force_passive=True
            )
        )

    # Validate tap grid voltages stay strictly positive for every timestep
    tap_grid = list(range(tap_min, tap_max + 1))
    n_taps = len(tap_grid)
    init_idx = tap_init - tap_min
    min_tap_factor = 1.0 + tap_min * tap_step_pu
    if min_tap_factor <= 0.0:
        raise ValueError(
            f"Minimum OLTC voltage multiplier 1 + tap_min * tap_step_pu must be > 0, "
            f"got {min_tap_factor}"
        )

    rx_cache = _build_rx_path_matrices(feeder) if len(feeder.bus_ids) <= 80 else None

    # Precompute exact per-(t, k) operating stage costs with warm-starting across taps
    stage_costs: list[list[float]] = []
    v_grid_cache: list[list[list[float]]] = []
    for t in range(n_steps):
        row_costs = [0.0] * n_taps
        row_vs: list[list[float]] = []
        vp = v_primary_series[t]
        lp = loss_prices[t]
        cp = cvr_prices[t]
        cup = curt_prices[t]
        loads_t = step_loads[t]
        invs_t = step_inverters[t]
        lip_t = _compute_lipschitz_bound(feeder, loads_t, invs_t)

        v_warm: list[float] | None = None
        for j, tap_k in enumerate(tap_grid):
            v_slack = vp * (1.0 + tap_k * tap_step_pu)
            if v_warm is not None:
                shift = v_slack - v_warm[0]
                v_guess = [max(0.2, val + shift) for val in v_warm]
            else:
                v_guess = None
            core = _solve_equilibrium_core(
                feeder,
                v_slack,
                loads_t,
                invs_t,
                tol_pu=tol_pu,
                max_iterations=max_iter,
                v_init=v_guess,
                rx_cache=rx_cache,
                lipschitz_override=lip_t,
            )
            v_warm = core.v_pu
            row_vs.append(core.v_pu)

            total_p = math.fsum(core.p_load_kw)
            total_loss = math.fsum(core.p_loss_kw)
            total_curt = math.fsum(core.p_curt_kw)
            total_over = math.fsum(core.overload_kva)
            viol_pu, _, _ = _compute_voltage_violations(
                feeder, core.v_pu, v_min_pu, v_max_pu
            )

            row_costs[j] = math.fsum(
                (
                    total_loss * dt_hours * lp,
                    total_p * dt_hours * cp,
                    total_curt * dt_hours * cup,
                    viol_pu * dt_hours * voltage_penalty,
                    total_over * dt_hours * thermal_penalty,
                )
            )
        stage_costs.append(row_costs)
        v_grid_cache.append(row_vs)

    # Exact discrete DP
    opt_indices, _ = _solve_oltc_dp(
        stage_costs=stage_costs,
        init_idx=init_idx,
        wear_cost_eur_per_step=wear_cost,
        max_tap_ops=max_tap_ops,
        max_tap_ops_per_day=max_tap_ops_per_day,
        steps_per_day=steps_per_day,
        max_step_per_interval=max_step_per_interval,
    )
    opt_taps = [tap_grid[idx] for idx in opt_indices]

    tap_changes: list[int] = []
    prev_k = tap_init
    for k in opt_taps:
        tap_changes.append(abs(k - prev_k))
        prev_k = k
    total_tap_ops = int(math.fsum(tap_changes))

    if steps_per_day is not None:
        max_daily_ops = 0
        for start in range(0, n_steps, steps_per_day):
            day_ops = int(math.fsum(tap_changes[start : start + steps_per_day]))
            if day_ops > max_daily_ops:
                max_daily_ops = day_ops
    else:
        max_daily_ops = total_tap_ops

    # Evaluate exact KPIs for optimized, fixed-tap baseline, and passive baseline
    opt_v_init = [v_grid_cache[t][opt_indices[t]] for t in range(n_steps)]
    base_v_init = [v_grid_cache[t][init_idx] for t in range(n_steps)]

    opt_summary, opt_ts, opt_avg_v, opt_peak_kw = _evaluate_trajectory_summary(
        feeder=feeder,
        step_loads=step_loads,
        step_inverters=step_inverters,
        v_primary_series=v_primary_series,
        tap_positions=opt_taps,
        tap_init=tap_init,
        tap_step_pu=tap_step_pu,
        wear_cost_eur_per_step=wear_cost,
        loss_prices=loss_prices,
        cvr_prices=cvr_prices,
        curt_prices=curt_prices,
        voltage_penalty=voltage_penalty,
        thermal_penalty=thermal_penalty,
        v_min_pu=v_min_pu,
        v_max_pu=v_max_pu,
        en_min_pu=en_min_pu,
        en_max_pu=en_max_pu,
        dt_hours=dt_hours,
        tol_pu=tol_pu,
        max_iter=max_iter,
        rx_cache=rx_cache,
        collect_timeseries=include_timeseries,
        v_init_series=opt_v_init,
    )

    fixed_taps = [tap_init] * n_steps
    base_summary, _, base_avg_v, base_peak_kw = _evaluate_trajectory_summary(
        feeder=feeder,
        step_loads=step_loads,
        step_inverters=step_inverters,
        v_primary_series=v_primary_series,
        tap_positions=fixed_taps,
        tap_init=tap_init,
        tap_step_pu=tap_step_pu,
        wear_cost_eur_per_step=wear_cost,
        loss_prices=loss_prices,
        cvr_prices=cvr_prices,
        curt_prices=curt_prices,
        voltage_penalty=voltage_penalty,
        thermal_penalty=thermal_penalty,
        v_min_pu=v_min_pu,
        v_max_pu=v_max_pu,
        en_min_pu=en_min_pu,
        en_max_pu=en_max_pu,
        dt_hours=dt_hours,
        tol_pu=tol_pu,
        max_iter=max_iter,
        rx_cache=rx_cache,
        collect_timeseries=False,
        v_init_series=base_v_init,
    )

    passive_summary, _, _, _ = _evaluate_trajectory_summary(
        feeder=feeder,
        step_loads=step_loads,
        step_inverters=step_passive_inverters,
        v_primary_series=v_primary_series,
        tap_positions=fixed_taps,
        tap_init=tap_init,
        tap_step_pu=tap_step_pu,
        wear_cost_eur_per_step=wear_cost,
        loss_prices=loss_prices,
        cvr_prices=cvr_prices,
        curt_prices=curt_prices,
        voltage_penalty=voltage_penalty,
        thermal_penalty=thermal_penalty,
        v_min_pu=v_min_pu,
        v_max_pu=v_max_pu,
        en_min_pu=en_min_pu,
        en_max_pu=en_max_pu,
        dt_hours=dt_hours,
        tol_pu=tol_pu,
        max_iter=max_iter,
        rx_cache=rx_cache,
        collect_timeseries=False,
    )

    cost_savings_eur = base_summary["total_cost_eur"] - opt_summary["total_cost_eur"]
    base_abs_cost = abs(base_summary["total_cost_eur"])
    cost_savings_pct = (
        (cost_savings_eur / base_abs_cost) * 100.0 if base_abs_cost > 1e-15 else 0.0
    )

    cvr_vs_base_kwh = base_summary["total_load_kwh"] - opt_summary["total_load_kwh"]
    dv_base = (opt_avg_v - base_avg_v) / base_avg_v if base_avg_v > 1e-15 else 0.0
    if abs(base_summary["total_load_kwh"]) <= 1e-15 or abs(dv_base) <= 1e-12:
        cvr_factor_base = 0.0
    else:
        cvr_factor_base = (
            (opt_summary["total_load_kwh"] - base_summary["total_load_kwh"])
            / base_summary["total_load_kwh"]
        ) / dv_base

    result: dict[str, Any] = {
        "horizon_steps": n_steps,
        "dt_hours": dt_hours,
        "tap_grid": tap_grid,
        "tap_positions": opt_taps,
        "tap_changes": tap_changes,
        "total_tap_operations": total_tap_ops,
        "max_daily_tap_operations": max_daily_ops,
        "optimized": opt_summary,
        "baseline": base_summary,
        "passive_baseline": passive_summary,
        "comparison": {
            "cost_savings_eur": cost_savings_eur,
            "cost_savings_pct": cost_savings_pct,
            "loss_reduction_kwh": (
                base_summary["total_loss_kwh"] - opt_summary["total_loss_kwh"]
            ),
            "voltage_violation_reduction_pu_h": (
                base_summary["total_voltage_violation_pu_h"]
                - opt_summary["total_voltage_violation_pu_h"]
            ),
            "cvr_savings_vs_baseline_kwh": cvr_vs_base_kwh,
            "cvr_peak_shaving_kw": base_peak_kw - opt_peak_kw,
            "cvr_factor_vs_baseline": cvr_factor_base,
            "passive_cost_savings_eur": (
                passive_summary["total_cost_eur"] - opt_summary["total_cost_eur"]
            ),
            "passive_loss_reduction_kwh": (
                passive_summary["total_loss_kwh"] - opt_summary["total_loss_kwh"]
            ),
            "passive_voltage_violation_reduction_pu_h": (
                passive_summary["total_voltage_violation_pu_h"]
                - opt_summary["total_voltage_violation_pu_h"]
            ),
            "passive_en50160_violation_steps_reduced": (
                passive_summary["en50160_violation_steps"]
                - opt_summary["en50160_violation_steps"]
            ),
        },
        "timeseries": opt_ts,
    }
    if include_stage_costs:
        result["stage_costs_eur"] = stage_costs
    return result
