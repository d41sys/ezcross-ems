"""Network-aware privacy-preserving LinDistFlow ADMM LEC coordination and TSO-DSO P-Q FOR.

Pure calculation module (no DB access, no I/O, no framework imports). All public
entrypoints are deterministic dict-in / dict-out functions backed by exact
three-phase balanced radial LinDistFlow physics, conservative 16-sided inscribed
apparent-power polygons, Lawson-Hanson NNLS Euclidean polytope projections, and
SciPy HiGHS linear programming.

Physics & Algorithmic Guarantees
--------------------------------
- **3-Phase Balanced Radial LinDistFlow**:
  For nominal line-to-line voltage ``V_LL`` [kV], shared-path resistance and
  reactance matrices ``R_bj`` and ``X_bj`` [Ohm], and bus net active/reactive
  injections ``P_j`` [kW] (positive = import/load, negative = export/generation)
  and ``Q_j`` [kvar] (positive = inductive consumption, negative = capacitive
  injection):

      v_b[t] = V_slack^2 - (2 / (1000 * V_LL^2)) * sum_j (R_bj P_j[t] + X_bj Q_j[t])

  where ``v_b = (V_b / V_nom)^2 in [V_min^2, V_max^2]`` (EN 50160 defaults:
  ``0.90 .. 1.10`` p.u.).
- **Conservative 16-Sided Apparent-Power Polygon**:
  ``cos(2*pi*l/16) * P + sin(2*pi*l/16) * Q <= S_max * cos(pi/16)`` for
  ``l = 0..15``, strictly guaranteeing ``sqrt(P^2 + Q^2) <= S_max`` at every
  bus inverter, feeder branch, and PCC transformer.
- **Privacy-Preserving Consensus ADMM**:
  Each building subproblem retains its private demand, PV generation, BESS SoC
  dynamics, and curtailment locally and communicates ONLY net ``(P_m[t], Q_m[t])``
  vectors with the feeder coordinator. The coordinator enforces radial voltage,
  branch thermal, and PCC limits via exact row-normalized Lawson-Hanson NNLS
  projection and updates scaled duals with Boyd adaptive ``rho`` balancing.
- **TSO-DSO P-Q Feasible Operating Region (FOR)**:
  Directional support-function LPs compute both the copper-plate outer capability
  polygon and the network-aware LinDistFlow FOR polygon at the PCC, returning
  CCW convex-hull vertices, exact shoelace areas, binding buses/branches, and
  per-vertex physical feasibility verification.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import linprog as _linprog  # type: ignore[import-untyped]
from scipy.optimize import nnls as _nnls  # type: ignore[import-untyped]
from scipy.sparse import csc_matrix as _csc_matrix  # type: ignore[import-untyped]
from scipy.sparse import diags as _diags  # type: ignore[import-untyped]
from scipy.sparse.linalg import splu as _splu  # type: ignore[import-untyped]

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

_POLYGON_SIDES: int = 16
_POLYGON_SCALE: float = math.cos(math.pi / _POLYGON_SIDES)
_POLYGON_ANGLES: tuple[float, ...] = tuple(
    2.0 * math.pi * k / _POLYGON_SIDES for k in range(_POLYGON_SIDES)
)
_POLYGON_COS: tuple[float, ...] = tuple(math.cos(a) for a in _POLYGON_ANGLES)
_POLYGON_SIN: tuple[float, ...] = tuple(math.sin(a) for a in _POLYGON_ANGLES)

_DEFAULT_V_SLACK_PU: float = 1.0
_DEFAULT_V_MIN_PU: float = 0.90
_DEFAULT_V_MAX_PU: float = 1.10
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_MAX_ITER: int = 300
_DEFAULT_ABS_TOL: float = 1e-4
_DEFAULT_REL_TOL: float = 1e-4
_DEFAULT_OVER_RELAXATION: float = 1.6
_DEFAULT_N_DIRECTIONS: int = 36

_MU_BALANCE: float = 10.0
_TAU_INCR: float = 2.0
_TAU_DECR: float = 2.0
_RHO_MIN: float = 1e-6
_RHO_MAX: float = 1e5

_VOLTAGE_VIOL_TOL_PU: float = 1e-4
_THERMAL_VIOL_TOL_KVA: float = 1e-3
_VERTEX_DEDUP_EPS: float = 1e-6
_BINDING_V_TOL_PU: float = 5e-4
_BINDING_LOADING_RATIO: float = _POLYGON_SCALE - 5e-4


# ---------------------------------------------------------------------------
# Validated internal data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _BusSpec:
    bus_id: str
    is_slack: bool


@dataclass(frozen=True)
class _BranchSpec:
    branch_id: str
    from_bus: str
    to_bus: str
    parent_idx: int
    child_idx: int
    r_ohm: float
    x_ohm: float
    s_max_kva: float
    downstream_buses: tuple[int, ...]


@dataclass(frozen=True)
class _FeederSpec:
    v_nom_kv: float
    v_slack_pu: float
    v_min_pu: float
    v_max_pu: float
    pcc_s_max_kva: float
    kappa: float
    buses: tuple[_BusSpec, ...]
    bus_index_by_id: dict[str, int]
    slack_idx: int
    non_slack_indices: tuple[int, ...]
    branches: tuple[_BranchSpec, ...]
    r_mat: NDArray[np.float64]
    x_mat: NDArray[np.float64]


@dataclass(frozen=True)
class _BessSpec:
    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    soc_min: float
    soc_max: float
    soc_init: float
    soc_terminal: float
    enforce_terminal_soc: bool
    eta_charge: float
    eta_discharge: float
    degradation_eur_per_kwh: float

    @property
    def e_min_kwh(self) -> float:
        return self.soc_min * self.capacity_kwh

    @property
    def e_max_kwh(self) -> float:
        return self.soc_max * self.capacity_kwh

    @property
    def e_init_kwh(self) -> float:
        return self.soc_init * self.capacity_kwh

    @property
    def e_terminal_kwh(self) -> float:
        return self.soc_terminal * self.capacity_kwh

    @property
    def active(self) -> bool:
        return (
            self.capacity_kwh > 0.0
            and (self.max_charge_kw > 0.0 or self.max_discharge_kw > 0.0)
            and self.e_max_kwh > self.e_min_kwh
        )


@dataclass(frozen=True)
class _BuildingSpec:
    building_id: str
    bus_id: str
    bus_idx: int
    demand_kw: tuple[float, ...]
    pv_kw: tuple[float, ...]
    q_base_kvar: tuple[float, ...]
    bess: _BessSpec
    inverter_s_max_kva: float | None
    q_min_kvar: float
    q_max_kvar: float
    allow_pv_curtailment: bool
    pv_curtailment_cost_eur_per_kwh: float


@dataclass(frozen=True)
class _AdmmProblemSpec:
    feeder: _FeederSpec
    buildings: tuple[_BuildingSpec, ...]
    horizon: int
    dt_hours: float
    import_price_eur_per_kwh: tuple[float, ...]
    export_price_eur_per_kwh: tuple[float, ...]
    max_iter: int
    abs_tol: float
    rel_tol: float
    over_relaxation_alpha: float
    initial_rho: float | None


@dataclass(frozen=True)
class _DerSpec:
    der_id: str
    bus_id: str
    bus_idx: int
    p_min_kw: float
    p_max_kw: float
    q_min_kvar: float
    q_max_kvar: float
    s_rated_kva: float
    p_base_kw: float
    q_base_kvar: float


@dataclass(frozen=True)
class _ConstraintRowMeta:
    kind: str  # "v_max", "v_min", "branch", "pcc"
    entity_id: str
    entity_idx: int


@dataclass(frozen=True)
class _NetworkConstraintSystem:
    a_net: NDArray[np.float64]
    b_net: NDArray[np.float64]
    a_norm: NDArray[np.float64]
    b_norm: NDArray[np.float64]
    row_norms: NDArray[np.float64]
    row_meta: tuple[_ConstraintRowMeta, ...]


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


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {type(value).__name__}")
    if value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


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


def _require_scalar_or_sequence(
    value: Any,
    name: str,
    *,
    horizon: int,
) -> tuple[float, ...]:
    if not isinstance(value, bool) and isinstance(value, int | float):
        scalar = _require_finite_float(value, name)
        return (scalar,) * horizon
    return _require_float_sequence(value, name, expected_len=horizon)


# ---------------------------------------------------------------------------
# Radial feeder parsing & shared-path impedance construction
# ---------------------------------------------------------------------------


def _parse_feeder(raw: Any) -> _FeederSpec:
    if not isinstance(raw, Mapping):
        raise ValueError("feeder must be a mapping")

    if "v_nom_kv" not in raw:
        raise ValueError("feeder is missing required field 'v_nom_kv'")
    v_nom_kv = _require_positive_float(raw["v_nom_kv"], "feeder.v_nom_kv")
    v_slack_pu = _require_positive_float(
        raw.get("v_slack_pu", _DEFAULT_V_SLACK_PU), "feeder.v_slack_pu"
    )
    v_min_pu = _require_positive_float(
        raw.get("v_min_pu", _DEFAULT_V_MIN_PU), "feeder.v_min_pu"
    )
    v_max_pu = _require_positive_float(
        raw.get("v_max_pu", _DEFAULT_V_MAX_PU), "feeder.v_max_pu"
    )
    if v_min_pu >= v_max_pu:
        raise ValueError(
            f"feeder.v_min_pu ({v_min_pu}) must be strictly < feeder.v_max_pu ({v_max_pu})"
        )
    if v_slack_pu < v_min_pu - 1e-12 or v_slack_pu > v_max_pu + 1e-12:
        raise ValueError(
            f"feeder.v_slack_pu ({v_slack_pu}) must lie within [{v_min_pu}, {v_max_pu}]"
        )
    if "pcc_s_max_kva" not in raw:
        raise ValueError("feeder is missing required field 'pcc_s_max_kva'")
    pcc_s_max_kva = _require_positive_float(
        raw["pcc_s_max_kva"], "feeder.pcc_s_max_kva"
    )

    raw_buses = raw.get("buses")
    if isinstance(raw_buses, str | bytes | bytearray) or not isinstance(
        raw_buses, Sequence
    ):
        raise ValueError("feeder.buses must be a non-empty sequence")
    if len(raw_buses) == 0:
        raise ValueError("feeder.buses must contain at least one bus")

    buses: list[_BusSpec] = []
    bus_index_by_id: dict[str, int] = {}
    slack_indices: list[int] = []
    for i, raw_bus in enumerate(raw_buses):
        if not isinstance(raw_bus, Mapping):
            raise ValueError(f"feeder.buses[{i}] must be a mapping")
        bus_id = _require_non_empty_str(
            raw_bus.get("bus_id"), f"feeder.buses[{i}].bus_id"
        )
        if bus_id in bus_index_by_id:
            raise ValueError(f"Duplicate bus_id '{bus_id}' in feeder.buses")
        is_slack = _require_bool(
            raw_bus.get("is_slack", False), f"feeder.buses[{i}].is_slack"
        )
        bus_index_by_id[bus_id] = i
        buses.append(_BusSpec(bus_id=bus_id, is_slack=is_slack))
        if is_slack:
            slack_indices.append(i)

    if len(slack_indices) != 1:
        raise ValueError(
            f"feeder.buses must contain exactly one slack bus (is_slack=True), "
            f"found {len(slack_indices)}"
        )
    slack_idx = slack_indices[0]
    n_buses = len(buses)

    raw_branches = raw.get("branches", [])
    if isinstance(raw_branches, str | bytes | bytearray) or not isinstance(
        raw_branches, Sequence
    ):
        raise ValueError("feeder.branches must be a sequence")
    if len(raw_branches) != n_buses - 1:
        raise ValueError(
            f"Radial feeder tree with {n_buses} buses must have exactly "
            f"{n_buses - 1} branches, got {len(raw_branches)}"
        )

    parsed_raw_branches: list[tuple[str, str, str, int, int, float, float, float]] = []
    seen_branch_ids: set[str] = set()
    adjacency: list[list[tuple[int, int]]] = [[] for _ in range(n_buses)]
    for e_idx, raw_br in enumerate(raw_branches):
        if not isinstance(raw_br, Mapping):
            raise ValueError(f"feeder.branches[{e_idx}] must be a mapping")
        branch_id = _require_non_empty_str(
            raw_br.get("branch_id"), f"feeder.branches[{e_idx}].branch_id"
        )
        if branch_id in seen_branch_ids:
            raise ValueError(f"Duplicate branch_id '{branch_id}' in feeder.branches")
        seen_branch_ids.add(branch_id)
        from_bus = _require_non_empty_str(
            raw_br.get("from_bus"), f"feeder.branches[{e_idx}].from_bus"
        )
        to_bus = _require_non_empty_str(
            raw_br.get("to_bus"), f"feeder.branches[{e_idx}].to_bus"
        )
        if from_bus not in bus_index_by_id:
            raise ValueError(
                f"feeder.branches[{e_idx}].from_bus '{from_bus}' is not in feeder.buses"
            )
        if to_bus not in bus_index_by_id:
            raise ValueError(
                f"feeder.branches[{e_idx}].to_bus '{to_bus}' is not in feeder.buses"
            )
        u_idx = bus_index_by_id[from_bus]
        v_idx = bus_index_by_id[to_bus]
        if u_idx == v_idx:
            raise ValueError(
                f"feeder.branches[{e_idx}] ('{branch_id}') is a self-loop on '{from_bus}'"
            )
        r_ohm = _require_non_negative_float(
            raw_br.get("r_ohm"), f"feeder.branches[{e_idx}].r_ohm"
        )
        x_ohm = _require_non_negative_float(
            raw_br.get("x_ohm"), f"feeder.branches[{e_idx}].x_ohm"
        )
        s_max_kva = _require_positive_float(
            raw_br.get("s_max_kva"), f"feeder.branches[{e_idx}].s_max_kva"
        )
        parsed_raw_branches.append(
            (branch_id, from_bus, to_bus, u_idx, v_idx, r_ohm, x_ohm, s_max_kva)
        )
        adjacency[u_idx].append((v_idx, e_idx))
        adjacency[v_idx].append((u_idx, e_idx))

    # BFS from slack bus to verify rooted radial tree and orient branches
    visited = [False] * n_buses
    visited[slack_idx] = True
    parent_bus: list[int] = [-1] * n_buses
    parent_branch: list[int] = [-1] * n_buses
    bfs_order: list[int] = [slack_idx]
    queue: deque[int] = deque([slack_idx])

    while queue:
        curr = queue.popleft()
        for nbr, e_idx in adjacency[curr]:
            if nbr == parent_bus[curr]:
                continue
            if visited[nbr]:
                raise ValueError(
                    "feeder.branches contains a cycle; radial tree required"
                )
            visited[nbr] = True
            parent_bus[nbr] = curr
            parent_branch[nbr] = e_idx
            bfs_order.append(nbr)
            queue.append(nbr)

    if not all(visited):
        unreachable = [buses[i].bus_id for i in range(n_buses) if not visited[i]]
        raise ValueError(
            f"feeder.branches is disconnected; unreachable buses: {unreachable}"
        )

    # Path of branch indices from slack to each bus
    path_branches: list[frozenset[int]] = [frozenset()] * n_buses
    for b_idx in bfs_order[1:]:
        p_idx = parent_bus[b_idx]
        e_idx = parent_branch[b_idx]
        path_branches[b_idx] = path_branches[p_idx] | frozenset((e_idx,))

    # Subtree downstream buses per branch (bottom-up accumulation)
    subtree_lists: list[list[int]] = [[i] for i in range(n_buses)]
    for b_idx in reversed(bfs_order[1:]):
        p_idx = parent_bus[b_idx]
        subtree_lists[p_idx].extend(subtree_lists[b_idx])

    oriented_branches: list[_BranchSpec] = []
    for e_idx, (
        branch_id,
        from_bus,
        to_bus,
        u_idx,
        v_idx,
        r_ohm,
        x_ohm,
        s_max_kva,
    ) in enumerate(parsed_raw_branches):
        if parent_bus[v_idx] == u_idx:
            p_idx, c_idx = u_idx, v_idx
        else:
            p_idx, c_idx = v_idx, u_idx
        downstream = tuple(sorted(subtree_lists[c_idx]))
        oriented_branches.append(
            _BranchSpec(
                branch_id=branch_id,
                from_bus=from_bus,
                to_bus=to_bus,
                parent_idx=p_idx,
                child_idx=c_idx,
                r_ohm=r_ohm,
                x_ohm=x_ohm,
                s_max_kva=s_max_kva,
                downstream_buses=downstream,
            )
        )

    # Shared-path R and X matrices using math.fsum
    r_mat = np.zeros((n_buses, n_buses), dtype=np.float64)
    x_mat = np.zeros((n_buses, n_buses), dtype=np.float64)
    for b_i in range(n_buses):
        for b_j in range(b_i, n_buses):
            shared = path_branches[b_i] & path_branches[b_j]
            r_val = math.fsum(oriented_branches[e].r_ohm for e in shared)
            x_val = math.fsum(oriented_branches[e].x_ohm for e in shared)
            r_mat[b_i, b_j] = r_val
            r_mat[b_j, b_i] = r_val
            x_mat[b_i, b_j] = x_val
            x_mat[b_j, b_i] = x_val

    kappa = 2.0 / (1000.0 * v_nom_kv * v_nom_kv)
    non_slack_indices = tuple(i for i in range(n_buses) if i != slack_idx)

    return _FeederSpec(
        v_nom_kv=v_nom_kv,
        v_slack_pu=v_slack_pu,
        v_min_pu=v_min_pu,
        v_max_pu=v_max_pu,
        pcc_s_max_kva=pcc_s_max_kva,
        kappa=kappa,
        buses=tuple(buses),
        bus_index_by_id=bus_index_by_id,
        slack_idx=slack_idx,
        non_slack_indices=non_slack_indices,
        branches=tuple(oriented_branches),
        r_mat=r_mat,
        x_mat=x_mat,
    )


# ---------------------------------------------------------------------------
# ADMM problem parsing
# ---------------------------------------------------------------------------


def _parse_bess(raw: Any, prefix: str) -> _BessSpec:
    if raw is None:
        return _BessSpec(
            capacity_kwh=0.0,
            max_charge_kw=0.0,
            max_discharge_kw=0.0,
            soc_min=0.1,
            soc_max=0.9,
            soc_init=0.5,
            soc_terminal=0.5,
            enforce_terminal_soc=False,
            eta_charge=0.95,
            eta_discharge=0.95,
            degradation_eur_per_kwh=0.0,
        )
    if not isinstance(raw, Mapping):
        raise ValueError(f"{prefix} must be a mapping or None")
    capacity_kwh = _require_non_negative_float(
        raw.get("capacity_kwh", 0.0), f"{prefix}.capacity_kwh"
    )
    max_charge_kw = _require_non_negative_float(
        raw.get("max_charge_kw", 0.0), f"{prefix}.max_charge_kw"
    )
    max_discharge_kw = _require_non_negative_float(
        raw.get("max_discharge_kw", 0.0), f"{prefix}.max_discharge_kw"
    )
    soc_min = _require_finite_float(raw.get("soc_min", 0.1), f"{prefix}.soc_min")
    soc_max = _require_finite_float(raw.get("soc_max", 0.9), f"{prefix}.soc_max")
    soc_init = _require_finite_float(raw.get("soc_init", 0.5), f"{prefix}.soc_init")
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

    raw_term = raw.get("soc_terminal", None)
    if raw_term is None:
        soc_term_clamped = soc_init_clamped
    else:
        soc_term = _require_finite_float(raw_term, f"{prefix}.soc_terminal")
        if soc_term < soc_min - 1e-12 or soc_term > soc_max + 1e-12:
            raise ValueError(
                f"{prefix}.soc_terminal ({soc_term}) must lie in [{soc_min}, {soc_max}]"
            )
        soc_term_clamped = max(soc_min, min(soc_max, soc_term))

    enforce_terminal_soc = _require_bool(
        raw.get("enforce_terminal_soc", False), f"{prefix}.enforce_terminal_soc"
    )
    eta_charge = _require_positive_float(
        raw.get("eta_charge", 0.95), f"{prefix}.eta_charge"
    )
    eta_discharge = _require_positive_float(
        raw.get("eta_discharge", 0.95), f"{prefix}.eta_discharge"
    )
    if eta_charge > 1.0:
        raise ValueError(f"{prefix}.eta_charge must be in (0, 1], got {eta_charge}")
    if eta_discharge > 1.0:
        raise ValueError(
            f"{prefix}.eta_discharge must be in (0, 1], got {eta_discharge}"
        )
    degradation = _require_non_negative_float(
        raw.get("degradation_eur_per_kwh", 0.0), f"{prefix}.degradation_eur_per_kwh"
    )
    return _BessSpec(
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_charge_kw,
        max_discharge_kw=max_discharge_kw,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init_clamped,
        soc_terminal=soc_term_clamped,
        enforce_terminal_soc=enforce_terminal_soc,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        degradation_eur_per_kwh=degradation,
    )


def _parse_admm_problem(payload: Any) -> _AdmmProblemSpec:
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")
    if "feeder" not in payload:
        raise ValueError("payload is missing required field 'feeder'")
    feeder = _parse_feeder(payload["feeder"])

    raw_buildings = payload.get("buildings")
    if isinstance(raw_buildings, str | bytes | bytearray) or not isinstance(
        raw_buildings, Sequence
    ):
        raise ValueError("buildings must be a non-empty sequence")
    if len(raw_buildings) == 0:
        raise ValueError("buildings must contain at least one building")

    # Determine horizon from first building's demand_kw
    first_b = raw_buildings[0]
    if not isinstance(first_b, Mapping) or "demand_kw" not in first_b:
        raise ValueError("buildings[0] must be a mapping with 'demand_kw'")
    first_dem = _require_float_sequence(
        first_b["demand_kw"], "buildings[0].demand_kw", non_negative=True
    )
    horizon = len(first_dem)

    dt_hours = _require_positive_float(
        payload.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours"
    )
    if "import_price_eur_per_kwh" not in payload:
        raise ValueError("payload is missing required field 'import_price_eur_per_kwh'")
    import_prices = _require_scalar_or_sequence(
        payload["import_price_eur_per_kwh"],
        "import_price_eur_per_kwh",
        horizon=horizon,
    )
    if (
        "export_price_eur_per_kwh" in payload
        and payload["export_price_eur_per_kwh"] is not None
    ):
        export_prices = _require_scalar_or_sequence(
            payload["export_price_eur_per_kwh"],
            "export_price_eur_per_kwh",
            horizon=horizon,
        )
    else:
        export_prices = tuple(min(0.0, p) for p in import_prices)

    for t in range(horizon):
        if export_prices[t] > import_prices[t] + 1e-12:
            raise ValueError(
                f"export_price_eur_per_kwh[{t}] ({export_prices[t]}) must be <= "
                f"import_price_eur_per_kwh[{t}] ({import_prices[t]}) for convexity"
            )

    buildings: list[_BuildingSpec] = []
    seen_ids: set[str] = set()
    for idx, raw_b in enumerate(raw_buildings):
        if not isinstance(raw_b, Mapping):
            raise ValueError(f"buildings[{idx}] must be a mapping")
        building_id = _require_non_empty_str(
            raw_b.get("building_id"), f"buildings[{idx}].building_id"
        )
        if building_id in seen_ids:
            raise ValueError(f"Duplicate building_id '{building_id}' in buildings")
        seen_ids.add(building_id)
        bus_id = _require_non_empty_str(raw_b.get("bus_id"), f"buildings[{idx}].bus_id")
        if bus_id not in feeder.bus_index_by_id:
            raise ValueError(
                f"buildings[{idx}].bus_id '{bus_id}' is not in feeder.buses"
            )
        bus_idx = feeder.bus_index_by_id[bus_id]
        if "demand_kw" not in raw_b:
            raise ValueError(f"buildings[{idx}] is missing required field 'demand_kw'")
        demand_kw = _require_float_sequence(
            raw_b["demand_kw"],
            f"buildings[{idx}].demand_kw",
            expected_len=horizon,
            non_negative=True,
        )
        if "pv_kw" in raw_b and raw_b["pv_kw"] is not None:
            pv_kw = _require_float_sequence(
                raw_b["pv_kw"],
                f"buildings[{idx}].pv_kw",
                expected_len=horizon,
                non_negative=True,
            )
        else:
            pv_kw = (0.0,) * horizon

        if "q_base_kvar" in raw_b and raw_b["q_base_kvar"] is not None:
            q_base_kvar = _require_float_sequence(
                raw_b["q_base_kvar"],
                f"buildings[{idx}].q_base_kvar",
                expected_len=horizon,
            )
        else:
            q_base_kvar = (0.0,) * horizon

        bess = _parse_bess(raw_b.get("bess"), f"buildings[{idx}].bess")

        raw_s_inv = raw_b.get("inverter_s_max_kva", None)
        inverter_s_max_kva: float | None = (
            None
            if raw_s_inv is None
            else _require_positive_float(
                raw_s_inv, f"buildings[{idx}].inverter_s_max_kva"
            )
        )
        raw_q_min = raw_b.get("q_min_kvar", None)
        raw_q_max = raw_b.get("q_max_kvar", None)
        if inverter_s_max_kva is not None:
            q_min_kvar = (
                -inverter_s_max_kva
                if raw_q_min is None
                else _require_finite_float(raw_q_min, f"buildings[{idx}].q_min_kvar")
            )
            q_max_kvar = (
                inverter_s_max_kva
                if raw_q_max is None
                else _require_finite_float(raw_q_max, f"buildings[{idx}].q_max_kvar")
            )
        else:
            if raw_q_min is None and raw_q_max is None:
                q_min_kvar = 0.0
                q_max_kvar = 0.0
            else:
                q_min_kvar = (
                    0.0
                    if raw_q_min is None
                    else _require_finite_float(
                        raw_q_min, f"buildings[{idx}].q_min_kvar"
                    )
                )
                q_max_kvar = (
                    0.0
                    if raw_q_max is None
                    else _require_finite_float(
                        raw_q_max, f"buildings[{idx}].q_max_kvar"
                    )
                )
        if q_min_kvar > q_max_kvar + 1e-12:
            raise ValueError(
                f"buildings[{idx}].q_min_kvar ({q_min_kvar}) must be <= "
                f"q_max_kvar ({q_max_kvar})"
            )

        allow_curt = _require_bool(
            raw_b.get("allow_pv_curtailment", False),
            f"buildings[{idx}].allow_pv_curtailment",
        )
        curt_cost = _require_non_negative_float(
            raw_b.get("pv_curtailment_cost_eur_per_kwh", 0.0),
            f"buildings[{idx}].pv_curtailment_cost_eur_per_kwh",
        )

        buildings.append(
            _BuildingSpec(
                building_id=building_id,
                bus_id=bus_id,
                bus_idx=bus_idx,
                demand_kw=demand_kw,
                pv_kw=pv_kw,
                q_base_kvar=q_base_kvar,
                bess=bess,
                inverter_s_max_kva=inverter_s_max_kva,
                q_min_kvar=q_min_kvar,
                q_max_kvar=q_max_kvar,
                allow_pv_curtailment=allow_curt,
                pv_curtailment_cost_eur_per_kwh=curt_cost,
            )
        )

    max_iter = _require_int(
        payload.get("max_iter", _DEFAULT_MAX_ITER), "max_iter", min_value=1
    )
    abs_tol = _require_positive_float(
        payload.get("abs_tol", _DEFAULT_ABS_TOL), "abs_tol"
    )
    rel_tol = _require_positive_float(
        payload.get("rel_tol", _DEFAULT_REL_TOL), "rel_tol"
    )
    over_relaxation = _require_finite_float(
        payload.get("over_relaxation_alpha", _DEFAULT_OVER_RELAXATION),
        "over_relaxation_alpha",
    )
    if over_relaxation <= 0.0 or over_relaxation >= 2.0:
        raise ValueError(
            f"over_relaxation_alpha must be strictly in (0, 2), got {over_relaxation}"
        )
    raw_rho = payload.get("initial_rho", None)
    initial_rho: float | None = (
        None if raw_rho is None else _require_positive_float(raw_rho, "initial_rho")
    )

    return _AdmmProblemSpec(
        feeder=feeder,
        buildings=tuple(buildings),
        horizon=horizon,
        dt_hours=dt_hours,
        import_price_eur_per_kwh=import_prices,
        export_price_eur_per_kwh=export_prices,
        max_iter=max_iter,
        abs_tol=abs_tol,
        rel_tol=rel_tol,
        over_relaxation_alpha=over_relaxation,
        initial_rho=initial_rho,
    )


# ---------------------------------------------------------------------------
# Network constraint system & exact LinDistFlow evaluation
# ---------------------------------------------------------------------------


def _build_network_constraint_system(
    feeder: _FeederSpec,
    entity_bus_indices: Sequence[int],
) -> _NetworkConstraintSystem:
    """Build per-timestep linear inequality system ``A_net z <= b_net``.

    ``z = [P_0, ..., P_{M-1}, Q_0, ..., Q_{M-1}]`` where ``M = len(entity_bus_indices)``.
    Includes exact LinDistFlow voltage bounds, 16-sided branch thermal polygons,
    and 16-sided PCC transformer apparent-power polygon.
    """
    m_count = len(entity_bus_indices)
    rows: list[NDArray[np.float64]] = []
    rhs: list[float] = []
    meta: list[_ConstraintRowMeta] = []

    v_slack_sq = feeder.v_slack_pu * feeder.v_slack_pu
    v_min_sq = feeder.v_min_pu * feeder.v_min_pu
    v_max_sq = feeder.v_max_pu * feeder.v_max_pu

    # 1. LinDistFlow nodal voltage limits for non-slack buses
    for b_idx in feeder.non_slack_indices:
        bus_id = feeder.buses[b_idx].bus_id
        # Upper voltage: v_slack^2 - kappa * sum(R*P + X*Q) <= v_max^2
        #  <=> -kappa * sum(R*P + X*Q) <= v_max^2 - v_slack^2
        row_hi = np.zeros(2 * m_count, dtype=np.float64)
        row_lo = np.zeros(2 * m_count, dtype=np.float64)
        for m, j_idx in enumerate(entity_bus_indices):
            kr = feeder.kappa * float(feeder.r_mat[b_idx, j_idx])
            kx = feeder.kappa * float(feeder.x_mat[b_idx, j_idx])
            row_hi[m] = -kr
            row_hi[m_count + m] = -kx
            row_lo[m] = kr
            row_lo[m_count + m] = kx
        rows.append(row_hi)
        rhs.append(v_max_sq - v_slack_sq)
        meta.append(
            _ConstraintRowMeta(kind="v_max", entity_id=bus_id, entity_idx=b_idx)
        )

        rows.append(row_lo)
        rhs.append(v_slack_sq - v_min_sq)
        meta.append(
            _ConstraintRowMeta(kind="v_min", entity_id=bus_id, entity_idx=b_idx)
        )

    # 2. Branch thermal 16-gon
    for e_idx, br in enumerate(feeder.branches):
        downstream_set = frozenset(br.downstream_buses)
        s_lim = br.s_max_kva * _POLYGON_SCALE
        for l_idx in range(_POLYGON_SIDES):
            row = np.zeros(2 * m_count, dtype=np.float64)
            ca = _POLYGON_COS[l_idx]
            sa = _POLYGON_SIN[l_idx]
            for m, j_idx in enumerate(entity_bus_indices):
                if j_idx in downstream_set:
                    row[m] = ca
                    row[m_count + m] = sa
            rows.append(row)
            rhs.append(s_lim)
            meta.append(
                _ConstraintRowMeta(
                    kind="branch", entity_id=br.branch_id, entity_idx=e_idx
                )
            )

    # 3. PCC transformer 16-gon
    pcc_lim = feeder.pcc_s_max_kva * _POLYGON_SCALE
    for l_idx in range(_POLYGON_SIDES):
        row = np.zeros(2 * m_count, dtype=np.float64)
        row[:m_count] = _POLYGON_COS[l_idx]
        row[m_count:] = _POLYGON_SIN[l_idx]
        rows.append(row)
        rhs.append(pcc_lim)
        meta.append(_ConstraintRowMeta(kind="pcc", entity_id="PCC", entity_idx=0))

    a_net = np.vstack(rows)
    b_net = np.array(rhs, dtype=np.float64)

    # Normalize each non-zero row to unit Euclidean norm for conditioned NNLS
    row_norms = np.linalg.norm(a_net, axis=1)
    safe_norms = np.where(row_norms > 1e-15, row_norms, 1.0)
    a_norm = a_net / safe_norms[:, None]
    b_norm = b_net / safe_norms

    return _NetworkConstraintSystem(
        a_net=a_net,
        b_net=b_net,
        a_norm=a_norm,
        b_norm=b_norm,
        row_norms=row_norms,
        row_meta=tuple(meta),
    )


def _project_network_polytope(
    net_sys: _NetworkConstraintSystem,
    z_tilde: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Exact Euclidean projection ``min 0.5 ||z - z_tilde||_2^2 s.t. A z <= b``.

    Uses Lawson-Hanson LDP-to-NNLS reduction on row-normalized inequalities.
    Returns ``(z_proj, lam_unscaled)`` where ``lam_unscaled >= 0`` satisfies
    ``(z_proj - z_tilde) + A_net.T @ lam_unscaled == 0``.
    """
    n_rows = net_sys.a_norm.shape[0]
    n_dim = z_tilde.shape[0]
    f = net_sys.a_norm @ z_tilde - net_sys.b_norm

    # Active-row filter for zero rows (no active entities on a branch/bus)
    nonzero_mask = net_sys.row_norms > 1e-15
    if np.any((~nonzero_mask) & (net_sys.b_net < -1e-12)):
        raise ValueError("Feeder network constraint polytope is empty/infeasible")

    f_nz = f[nonzero_mask]
    if f_nz.size == 0 or float(np.max(f_nz)) <= 1e-12:
        return z_tilde.copy(), np.zeros(n_rows, dtype=np.float64)

    a_nz = net_sys.a_norm[nonzero_mask]
    e_mat = np.empty((n_dim + 1, a_nz.shape[0]), dtype=np.float64)
    e_mat[:n_dim, :] = -a_nz.T
    e_mat[n_dim, :] = f_nz
    e_rhs = np.zeros(n_dim + 1, dtype=np.float64)
    e_rhs[n_dim] = 1.0

    u_sol, _ = _nnls(e_mat, e_rhs)
    residual = e_mat @ u_sol - e_rhs
    r_last = float(residual[n_dim])
    if abs(r_last) <= 1e-14:
        raise ValueError("Feeder network constraint polytope is empty/infeasible")

    z_proj = z_tilde - residual[:n_dim] / r_last
    lam_norm = -u_sol / r_last
    lam_full = np.zeros(n_rows, dtype=np.float64)
    lam_full[nonzero_mask] = lam_norm / net_sys.row_norms[nonzero_mask]
    return z_proj, lam_full


def _evaluate_network_physics(
    feeder: _FeederSpec,
    building_bus_indices: Sequence[int],
    p_mat: NDArray[np.float64],
    q_mat: NDArray[np.float64],
) -> dict[str, Any]:
    """Evaluate exact 3-phase balanced radial LinDistFlow physics over ``T`` steps."""
    m_count, horizon = p_mat.shape
    n_buses = len(feeder.buses)
    v_slack_sq = feeder.v_slack_pu * feeder.v_slack_pu

    # Aggregate net P, Q per bus using math.fsum
    p_bus = np.zeros((n_buses, horizon), dtype=np.float64)
    q_bus = np.zeros((n_buses, horizon), dtype=np.float64)
    bus_members: list[list[int]] = [[] for _ in range(n_buses)]
    for m, b_idx in enumerate(building_bus_indices):
        bus_members[b_idx].append(m)

    for b_idx in range(n_buses):
        members = bus_members[b_idx]
        if not members:
            continue
        for t in range(horizon):
            p_bus[b_idx, t] = math.fsum(float(p_mat[m, t]) for m in members)
            q_bus[b_idx, t] = math.fsum(float(q_mat[m, t]) for m in members)

    # Nodal voltages
    bus_voltages_pu: dict[str, list[float]] = {}
    voltage_violations = 0
    max_v_excursion_pu = 0.0
    v_min_seen = math.inf
    v_max_seen = -math.inf

    for b_idx, bus in enumerate(feeder.buses):
        series: list[float] = []
        for t in range(horizon):
            drop_terms = [
                float(feeder.r_mat[b_idx, j]) * float(p_bus[j, t])
                + float(feeder.x_mat[b_idx, j]) * float(q_bus[j, t])
                for j in range(n_buses)
            ]
            v_sq = v_slack_sq - feeder.kappa * math.fsum(drop_terms)
            v_pu = math.sqrt(max(0.0, v_sq))
            series.append(v_pu)
            if v_pu < v_min_seen:
                v_min_seen = v_pu
            if v_pu > v_max_seen:
                v_max_seen = v_pu
            if b_idx != feeder.slack_idx:
                excursion = max(
                    0.0,
                    v_pu - feeder.v_max_pu,
                    feeder.v_min_pu - v_pu,
                )
                if excursion > max_v_excursion_pu:
                    max_v_excursion_pu = excursion
                if excursion > _VOLTAGE_VIOL_TOL_PU:
                    voltage_violations += 1
        bus_voltages_pu[bus.bus_id] = series

    # Branch flows and thermal loadings
    branch_loading_pct: dict[str, list[float]] = {}
    branch_peak_loading_pct: dict[str, float] = {}
    thermal_violations = 0
    max_branch_loading_pct = 0.0

    for br in feeder.branches:
        loadings: list[float] = []
        peak_load = 0.0
        for t in range(horizon):
            p_flow = math.fsum(float(p_bus[j, t]) for j in br.downstream_buses)
            q_flow = math.fsum(float(q_bus[j, t]) for j in br.downstream_buses)
            s_flow = math.hypot(p_flow, q_flow)
            pct = (s_flow / br.s_max_kva) * 100.0
            loadings.append(pct)
            if pct > peak_load:
                peak_load = pct
            if pct > max_branch_loading_pct:
                max_branch_loading_pct = pct
            if s_flow > br.s_max_kva + _THERMAL_VIOL_TOL_KVA:
                thermal_violations += 1
        branch_loading_pct[br.branch_id] = loadings
        branch_peak_loading_pct[br.branch_id] = peak_load

    # PCC flows
    pcc_p_kw: list[float] = []
    pcc_q_kvar: list[float] = []
    pcc_loading_pct: list[float] = []
    pcc_violations = 0
    max_pcc_loading_pct = 0.0
    for t in range(horizon):
        pt = math.fsum(float(p_mat[m, t]) for m in range(m_count))
        qt = math.fsum(float(q_mat[m, t]) for m in range(m_count))
        st = math.hypot(pt, qt)
        pct = (st / feeder.pcc_s_max_kva) * 100.0
        pcc_p_kw.append(pt)
        pcc_q_kvar.append(qt)
        pcc_loading_pct.append(pct)
        if pct > max_pcc_loading_pct:
            max_pcc_loading_pct = pct
        if st > feeder.pcc_s_max_kva + _THERMAL_VIOL_TOL_KVA:
            pcc_violations += 1

    return {
        "bus_voltages_pu": bus_voltages_pu,
        "v_min_pu": v_min_seen,
        "v_max_pu": v_max_seen,
        "voltage_violations": voltage_violations,
        "max_voltage_excursion_pu": max_v_excursion_pu,
        "branch_loading_pct": branch_loading_pct,
        "branch_peak_loading_pct": branch_peak_loading_pct,
        "max_branch_loading_pct": max_branch_loading_pct,
        "thermal_violations": thermal_violations,
        "pcc_p_kw": pcc_p_kw,
        "pcc_q_kvar": pcc_q_kvar,
        "pcc_loading_pct": pcc_loading_pct,
        "max_pcc_loading_pct": max_pcc_loading_pct,
        "pcc_violations": pcc_violations,
    }


# ---------------------------------------------------------------------------
# Centralized HiGHS LP solver (Reference OPF & Copper-Plate Baseline)
# ---------------------------------------------------------------------------


def _solve_centralized_lp(
    spec: _AdmmProblemSpec,
    *,
    enforce_network: bool,
    fix_unity_pf: bool,
) -> dict[str, Any]:
    """Solve centralized multi-building LP via SciPy HiGHS.

    Variable layout per building ``m``, timestep ``t`` (8 variables):
        0: P_net [kW]
        1: Q_net [kvar]
        2: p_imp [kW] >= 0
        3: p_exp [kW] >= 0
        4: p_ch  [kW] >= 0
        5: p_dis [kW] >= 0
        6: p_curt [kW] >= 0
        7: e_soc [kWh]
    """
    m_count = len(spec.buildings)
    horizon = spec.horizon
    dt = spec.dt_hours
    n_per = 8
    n_vars = m_count * horizon * n_per

    def v_idx(m: int, t: int, k: int) -> int:
        return (m * horizon + t) * n_per + k

    c_obj = np.zeros(n_vars, dtype=np.float64)
    lb = np.full(n_vars, -np.inf, dtype=np.float64)
    ub = np.full(n_vars, np.inf, dtype=np.float64)

    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    eq_rhs: list[float] = []

    ub_rows: list[int] = []
    ub_cols: list[int] = []
    ub_vals: list[float] = []
    ub_rhs: list[float] = []

    eq_r = 0
    ub_r = 0

    for m, b in enumerate(spec.buildings):
        bess = b.bess
        for t in range(horizon):
            i_p = v_idx(m, t, 0)
            i_q = v_idx(m, t, 1)
            i_imp = v_idx(m, t, 2)
            i_exp = v_idx(m, t, 3)
            i_ch = v_idx(m, t, 4)
            i_dis = v_idx(m, t, 5)
            i_curt = v_idx(m, t, 6)
            i_e = v_idx(m, t, 7)

            c_obj[i_imp] = spec.import_price_eur_per_kwh[t] * dt
            c_obj[i_exp] = -spec.export_price_eur_per_kwh[t] * dt
            c_obj[i_ch] = bess.degradation_eur_per_kwh * dt
            c_obj[i_dis] = bess.degradation_eur_per_kwh * dt
            c_obj[i_curt] = b.pv_curtailment_cost_eur_per_kwh * dt

            lb[i_imp] = 0.0
            lb[i_exp] = 0.0
            if bess.active:
                lb[i_ch], ub[i_ch] = 0.0, bess.max_charge_kw
                lb[i_dis], ub[i_dis] = 0.0, bess.max_discharge_kw
                lb[i_e], ub[i_e] = bess.e_min_kwh, bess.e_max_kwh
            else:
                lb[i_ch], ub[i_ch] = 0.0, 0.0
                lb[i_dis], ub[i_dis] = 0.0, 0.0
                lb[i_e], ub[i_e] = bess.e_init_kwh, bess.e_init_kwh

            if b.allow_pv_curtailment:
                lb[i_curt], ub[i_curt] = 0.0, b.pv_kw[t]
            else:
                lb[i_curt], ub[i_curt] = 0.0, 0.0

            q_base_t = b.q_base_kvar[t]
            if fix_unity_pf:
                q_inv_fixed = max(b.q_min_kvar, min(b.q_max_kvar, 0.0))
                lb[i_q] = q_base_t + q_inv_fixed
                ub[i_q] = q_base_t + q_inv_fixed
            else:
                lb[i_q] = q_base_t + b.q_min_kvar
                ub[i_q] = q_base_t + b.q_max_kvar

            # Active power balance: P - p_ch + p_dis - p_curt = demand - pv
            eq_rows.extend((eq_r, eq_r, eq_r, eq_r))
            eq_cols.extend((i_p, i_ch, i_dis, i_curt))
            eq_vals.extend((1.0, -1.0, 1.0, -1.0))
            eq_rhs.append(b.demand_kw[t] - b.pv_kw[t])
            eq_r += 1

            # Import/export split: P - p_imp + p_exp = 0
            eq_rows.extend((eq_r, eq_r, eq_r))
            eq_cols.extend((i_p, i_imp, i_exp))
            eq_vals.extend((1.0, -1.0, 1.0))
            eq_rhs.append(0.0)
            eq_r += 1

            # SoC dynamics
            if t == 0:
                eq_rows.extend((eq_r, eq_r, eq_r))
                eq_cols.extend((i_e, i_ch, i_dis))
                eq_vals.extend((1.0, -bess.eta_charge * dt, dt / bess.eta_discharge))
                eq_rhs.append(bess.e_init_kwh)
                eq_r += 1
            else:
                eq_rows.extend((eq_r, eq_r, eq_r, eq_r))
                eq_cols.extend((i_e, v_idx(m, t - 1, 7), i_ch, i_dis))
                eq_vals.extend(
                    (1.0, -1.0, -bess.eta_charge * dt, dt / bess.eta_discharge)
                )
                eq_rhs.append(0.0)
                eq_r += 1

            # Inverter 16-gon on (p_inv = P - demand, q_inv = Q - q_base)
            if b.inverter_s_max_kva is not None:
                s_lim = b.inverter_s_max_kva * _POLYGON_SCALE
                for l_idx in range(_POLYGON_SIDES):
                    ca = _POLYGON_COS[l_idx]
                    sa = _POLYGON_SIN[l_idx]
                    ub_rows.extend((ub_r, ub_r))
                    ub_cols.extend((i_p, i_q))
                    ub_vals.extend((ca, sa))
                    ub_rhs.append(s_lim + ca * b.demand_kw[t] + sa * q_base_t)
                    ub_r += 1

        if bess.active and bess.enforce_terminal_soc:
            i_e_last = v_idx(m, horizon - 1, 7)
            eq_rows.append(eq_r)
            eq_cols.append(i_e_last)
            eq_vals.append(1.0)
            eq_rhs.append(bess.e_terminal_kwh)
            eq_r += 1

    # Feeder / PCC constraints
    building_bus_indices = [b.bus_idx for b in spec.buildings]
    if enforce_network:
        net_sys = _build_network_constraint_system(spec.feeder, building_bus_indices)
        n_net_rows = net_sys.a_net.shape[0]
        for t in range(horizon):
            for r_i in range(n_net_rows):
                row_vals = net_sys.a_net[r_i]
                for m in range(m_count):
                    vp = float(row_vals[m])
                    vq = float(row_vals[m_count + m])
                    if vp != 0.0:
                        ub_rows.append(ub_r)
                        ub_cols.append(v_idx(m, t, 0))
                        ub_vals.append(vp)
                    if vq != 0.0:
                        ub_rows.append(ub_r)
                        ub_cols.append(v_idx(m, t, 1))
                        ub_vals.append(vq)
                ub_rhs.append(float(net_sys.b_net[r_i]))
                ub_r += 1
    else:
        # Copper-plate: PCC apparent-power 16-gon only
        pcc_lim = spec.feeder.pcc_s_max_kva * _POLYGON_SCALE
        for t in range(horizon):
            for l_idx in range(_POLYGON_SIDES):
                ca = _POLYGON_COS[l_idx]
                sa = _POLYGON_SIN[l_idx]
                for m in range(m_count):
                    if ca != 0.0:
                        ub_rows.append(ub_r)
                        ub_cols.append(v_idx(m, t, 0))
                        ub_vals.append(ca)
                    if sa != 0.0:
                        ub_rows.append(ub_r)
                        ub_cols.append(v_idx(m, t, 1))
                        ub_vals.append(sa)
                ub_rhs.append(pcc_lim)
                ub_r += 1

    a_eq = _csc_matrix((eq_vals, (eq_rows, eq_cols)), shape=(eq_r, n_vars))
    a_ub = (
        _csc_matrix((ub_vals, (ub_rows, ub_cols)), shape=(ub_r, n_vars))
        if ub_r > 0
        else None
    )
    b_ub = np.array(ub_rhs, dtype=np.float64) if ub_r > 0 else None

    result = _linprog(
        c_obj,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=np.array(eq_rhs, dtype=np.float64),
        bounds=list(zip(lb.tolist(), ub.tolist(), strict=True)),
        method="highs",
    )
    if not result.success or result.x is None:
        label = "Centralized LinDistFlow OPF" if enforce_network else "Copper-plate LP"
        raise ValueError(f"{label} failed to solve: {result.message}")

    x_sol = np.asarray(result.x, dtype=np.float64)
    p_mat = np.zeros((m_count, horizon), dtype=np.float64)
    q_mat = np.zeros((m_count, horizon), dtype=np.float64)
    for m in range(m_count):
        for t in range(horizon):
            p_mat[m, t] = float(x_sol[v_idx(m, t, 0)])
            q_mat[m, t] = float(x_sol[v_idx(m, t, 1)])

    cost_terms = [float(c_obj[i]) * float(x_sol[i]) for i in range(n_vars)]
    total_cost = math.fsum(cost_terms)
    physics = _evaluate_network_physics(spec.feeder, building_bus_indices, p_mat, q_mat)

    return {
        "total_cost_eur": total_cost,
        "p_mat": p_mat,
        "q_mat": q_mat,
        "physics": physics,
    }


# ---------------------------------------------------------------------------
# Private Building Local Proximal QP Solver (Encapsulated Privacy Boundary)
# ---------------------------------------------------------------------------


class _PrivateBuildingSolver:
    """Encapsulated local proximal QP solver for one LEC member building.

    Private data (``demand_kw``, ``pv_kw``, ``bess`` parameters, SoC trajectory,
    and curtailment schedule) remain strictly inside this object. The public
    ADMM interface ``solve_proximal`` accepts ONLY coordinator consensus targets
    and emits ONLY ``(p_net_kw, q_net_kvar)``.
    """

    def __init__(
        self,
        building: _BuildingSpec,
        import_prices: tuple[float, ...],
        export_prices: tuple[float, ...],
        dt_hours: float,
    ) -> None:
        self._building = building
        self._horizon = len(building.demand_kw)
        self._dt = dt_hours
        self._n_per = 8
        n = self._n_per * self._horizon

        c_lin = np.zeros(n, dtype=np.float64)
        rows: list[int] = []
        cols: list[int] = []
        vals: list[float] = []
        lo: list[float] = []
        hi: list[float] = []
        r_idx = 0

        bess = building.bess
        for t in range(self._horizon):
            base = self._n_per * t
            i_p, i_q, i_imp, i_exp, i_ch, i_dis, i_curt, i_e = range(base, base + 8)
            c_lin[i_imp] = import_prices[t] * dt_hours
            c_lin[i_exp] = -export_prices[t] * dt_hours
            c_lin[i_ch] = bess.degradation_eur_per_kwh * dt_hours
            c_lin[i_dis] = bess.degradation_eur_per_kwh * dt_hours
            c_lin[i_curt] = building.pv_curtailment_cost_eur_per_kwh * dt_hours

            q_base_t = building.q_base_kvar[t]
            ch_ub = bess.max_charge_kw if bess.active else 0.0
            dis_ub = bess.max_discharge_kw if bess.active else 0.0
            e_lb = bess.e_min_kwh if bess.active else bess.e_init_kwh
            e_ub = bess.e_max_kwh if bess.active else bess.e_init_kwh
            curt_ub = building.pv_kw[t] if building.allow_pv_curtailment else 0.0

            box_specs = (
                (i_q, q_base_t + building.q_min_kvar, q_base_t + building.q_max_kvar),
                (i_imp, 0.0, math.inf),
                (i_exp, 0.0, math.inf),
                (i_ch, 0.0, ch_ub),
                (i_dis, 0.0, dis_ub),
                (i_curt, 0.0, curt_ub),
                (i_e, e_lb, e_ub),
            )
            for col, l_v, u_v in box_specs:
                rows.append(r_idx)
                cols.append(col)
                vals.append(1.0)
                lo.append(l_v)
                hi.append(u_v)
                r_idx += 1

            # Active power balance: P - p_ch + p_dis - p_curt = demand - pv
            rhs_p = building.demand_kw[t] - building.pv_kw[t]
            rows.extend((r_idx, r_idx, r_idx, r_idx))
            cols.extend((i_p, i_ch, i_dis, i_curt))
            vals.extend((1.0, -1.0, 1.0, -1.0))
            lo.append(rhs_p)
            hi.append(rhs_p)
            r_idx += 1

            # Import/export split: P - p_imp + p_exp = 0
            rows.extend((r_idx, r_idx, r_idx))
            cols.extend((i_p, i_imp, i_exp))
            vals.extend((1.0, -1.0, 1.0))
            lo.append(0.0)
            hi.append(0.0)
            r_idx += 1

            # SoC dynamics
            if t == 0:
                rows.extend((r_idx, r_idx, r_idx))
                cols.extend((i_e, i_ch, i_dis))
                vals.extend(
                    (1.0, -bess.eta_charge * dt_hours, dt_hours / bess.eta_discharge)
                )
                lo.append(bess.e_init_kwh)
                hi.append(bess.e_init_kwh)
                r_idx += 1
            else:
                rows.extend((r_idx, r_idx, r_idx, r_idx))
                cols.extend((i_e, self._n_per * (t - 1) + 7, i_ch, i_dis))
                vals.extend(
                    (
                        1.0,
                        -1.0,
                        -bess.eta_charge * dt_hours,
                        dt_hours / bess.eta_discharge,
                    )
                )
                lo.append(0.0)
                hi.append(0.0)
                r_idx += 1

            # Inverter 16-gon
            if building.inverter_s_max_kva is not None:
                s_lim = building.inverter_s_max_kva * _POLYGON_SCALE
                for l_idx in range(_POLYGON_SIDES):
                    ca = _POLYGON_COS[l_idx]
                    sa = _POLYGON_SIN[l_idx]
                    rows.extend((r_idx, r_idx))
                    cols.extend((i_p, i_q))
                    vals.extend((ca, sa))
                    lo.append(-math.inf)
                    hi.append(s_lim + ca * building.demand_kw[t] + sa * q_base_t)
                    r_idx += 1

        if bess.active and bess.enforce_terminal_soc:
            rows.append(r_idx)
            cols.append(self._n_per * (self._horizon - 1) + 7)
            vals.append(1.0)
            lo.append(bess.e_terminal_kwh)
            hi.append(bess.e_terminal_kwh)
            r_idx += 1

        self._n = n
        self._m = r_idx
        self._c_lin = c_lin
        self._a = _csc_matrix((vals, (rows, cols)), shape=(r_idx, n))
        self._at = self._a.T.tocsc()
        self._ata = (self._at @ self._a).tocsc()
        self._lo = np.array(lo, dtype=np.float64)
        self._hi = np.array(hi, dtype=np.float64)

        pq_diag = np.zeros(n, dtype=np.float64)
        pq_diag[0::8] = 1.0
        pq_diag[1::8] = 1.0
        self._pq_diag = pq_diag

        self._x = np.zeros(n, dtype=np.float64)
        self._z = np.zeros(r_idx, dtype=np.float64)
        self._y = np.zeros(r_idx, dtype=np.float64)
        self._lu: Any = None
        self._lu_key: tuple[float, float] | None = None

    def solve_proximal(
        self,
        rho: float,
        target_p: NDArray[np.float64],
        target_q: NDArray[np.float64],
        *,
        tol: float = 1e-7,
        max_inner: int = 500,
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Solve private local proximal QP; emit ONLY ``(p_net_kw, q_net_kvar)``."""
        sigma = 1e-6
        tau = max(1.0, rho)
        key = (rho, tau)
        if self._lu is None or self._lu_key != key:
            h_diag = rho * self._pq_diag + sigma
            k_mat = _diags(h_diag, format="csc") + tau * self._ata
            self._lu = _splu(k_mat)
            self._lu_key = key

        q_vec = self._c_lin.copy()
        q_vec[0::8] -= rho * target_p
        q_vec[1::8] -= rho * target_q

        x = self._x
        z = self._z
        y = self._y
        a_mat = self._a
        at_mat = self._at
        lo = self._lo
        hi = self._hi
        lu = self._lu
        inv_tau = 1.0 / tau

        for it in range(max_inner):
            rhs = sigma * x - q_vec + at_mat @ (tau * z - y)
            x_new = np.asarray(lu.solve(rhs), dtype=np.float64)
            ax = np.asarray(a_mat @ x_new, dtype=np.float64)
            z_new = np.clip(ax + y * inv_tau, lo, hi)
            y = y + tau * (ax - z_new)
            if (it + 1) % 8 == 0:
                r_p = float(np.max(np.abs(ax - z_new)))
                r_d = tau * float(np.max(np.abs(z_new - z)))
                if r_p <= tol and r_d <= tol:
                    x = x_new
                    z = z_new
                    break
            x = x_new
            z = z_new

        self._x = x
        self._z = z
        self._y = y
        return x[0::8].copy(), x[1::8].copy()

    def evaluate_local_cost(self) -> float:
        """Compute building economic cost locally using ``math.fsum``."""
        return math.fsum(
            float(self._c_lin[i]) * float(self._x[i]) for i in range(self._n)
        )

    def verify_local_inverter_bounds(self) -> bool:
        """Verify inverter apparent-power circle feasibility locally."""
        s_max = self._building.inverter_s_max_kva
        if s_max is None:
            return True
        p_net = self._x[0::8]
        q_net = self._x[1::8]
        for t in range(self._horizon):
            p_inv = float(p_net[t]) - self._building.demand_kw[t]
            q_inv = float(q_net[t]) - self._building.q_base_kvar[t]
            if math.hypot(p_inv, q_inv) > s_max + _THERMAL_VIOL_TOL_KVA:
                return False
        return True


# ---------------------------------------------------------------------------
# Public Entrypoint 1: Network-Aware Privacy-Preserving LinDistFlow ADMM
# ---------------------------------------------------------------------------


def solve_network_aware_admm(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve privacy-preserving LinDistFlow ADMM LEC coordination with baselines.

    Runs three aligned comparators on identical feeder & building inputs:
    1. ``network_aware``: Privacy-preserving Consensus ADMM (buildings retain
       private demand/PV/BESS/curtailment and share only ``(P_m, Q_m)``).
    2. ``copper_plate_baseline``: Unconstrained internal feeder (PCC only,
       unity power factor) evaluated through exact LinDistFlow to expose
       internal EN 50160 voltage and branch thermal violations.
    3. ``centralized_reference``: Single HiGHS LinDistFlow OPF LP verifying
       ADMM global optimality gap.
    """
    spec = _parse_admm_problem(payload)
    m_count = len(spec.buildings)
    horizon = spec.horizon
    building_bus_indices = [b.bus_idx for b in spec.buildings]

    # 1. Solve centralized LinDistFlow OPF reference & copper-plate baseline
    centralized = _solve_centralized_lp(spec, enforce_network=True, fix_unity_pf=False)
    copper_plate = _solve_centralized_lp(spec, enforce_network=False, fix_unity_pf=True)

    # 2. Initialize private building subproblems & coordinator polytope
    solvers = [
        _PrivateBuildingSolver(
            b,
            spec.import_price_eur_per_kwh,
            spec.export_price_eur_per_kwh,
            spec.dt_hours,
        )
        for b in spec.buildings
    ]
    net_sys = _build_network_constraint_system(spec.feeder, building_bus_indices)

    if spec.initial_rho is not None:
        rho = spec.initial_rho
    else:
        med_price = float(np.median(np.abs(np.asarray(spec.import_price_eur_per_kwh))))
        rho = max(0.05, min(2.0, med_price * spec.dt_hours * 0.5))

    alpha = spec.over_relaxation_alpha
    n_tot = 2 * m_count * horizon
    sqrt_n_tot = math.sqrt(float(n_tot))

    p_mat = np.zeros((m_count, horizon), dtype=np.float64)
    q_mat = np.zeros((m_count, horizon), dtype=np.float64)
    z_p = np.zeros((m_count, horizon), dtype=np.float64)
    z_q = np.zeros((m_count, horizon), dtype=np.float64)
    u_p = np.zeros((m_count, horizon), dtype=np.float64)
    u_q = np.zeros((m_count, horizon), dtype=np.float64)
    last_lam = np.zeros((horizon, net_sys.a_net.shape[0]), dtype=np.float64)

    primal_residual_history: list[float] = []
    dual_residual_history: list[float] = []
    rho_history: list[float] = []

    converged = False
    iterations = 0

    for k in range(spec.max_iter):
        iterations = k + 1
        inner_tol = 1e-7 if k < 20 else 1e-8

        # Block 1: Private building proximal updates (only (P_m, Q_m) emitted)
        for m in range(m_count):
            p_m, q_m = solvers[m].solve_proximal(
                rho,
                z_p[m] - u_p[m],
                z_q[m] - u_q[m],
                tol=inner_tol,
            )
            p_mat[m] = p_m
            q_mat[m] = q_m

        # Block 2: Coordinator LinDistFlow + thermal + PCC projection per step
        z_p_old = z_p.copy()
        z_q_old = z_q.copy()
        p_hat = alpha * p_mat + (1.0 - alpha) * z_p
        q_hat = alpha * q_mat + (1.0 - alpha) * z_q

        for t in range(horizon):
            z_tilde = np.empty(2 * m_count, dtype=np.float64)
            z_tilde[:m_count] = p_hat[:, t] + u_p[:, t]
            z_tilde[m_count:] = q_hat[:, t] + u_q[:, t]
            z_proj, lam_t = _project_network_polytope(net_sys, z_tilde)
            z_p[:, t] = z_proj[:m_count]
            z_q[:, t] = z_proj[m_count:]
            last_lam[t] = lam_t

        # Scaled dual update
        u_p += p_hat - z_p
        u_q += q_hat - z_q

        # Primal and dual residual norms (Boyd et al. 2011, Section 3.3.1)
        r_sq = math.fsum(
            float((p_mat[m, t] - z_p[m, t]) ** 2 + (q_mat[m, t] - z_q[m, t]) ** 2)
            for m in range(m_count)
            for t in range(horizon)
        )
        s_sq = math.fsum(
            float((z_p[m, t] - z_p_old[m, t]) ** 2 + (z_q[m, t] - z_q_old[m, t]) ** 2)
            for m in range(m_count)
            for t in range(horizon)
        )
        r_norm = math.sqrt(max(0.0, r_sq))
        s_norm = rho * math.sqrt(max(0.0, s_sq))

        primal_residual_history.append(r_norm)
        dual_residual_history.append(s_norm)
        rho_history.append(rho)

        pq_norm = math.sqrt(
            max(
                0.0,
                math.fsum(
                    float(p_mat[m, t] ** 2 + q_mat[m, t] ** 2)
                    for m in range(m_count)
                    for t in range(horizon)
                ),
            )
        )
        z_norm = math.sqrt(
            max(
                0.0,
                math.fsum(
                    float(z_p[m, t] ** 2 + z_q[m, t] ** 2)
                    for m in range(m_count)
                    for t in range(horizon)
                ),
            )
        )
        u_norm = math.sqrt(
            max(
                0.0,
                math.fsum(
                    float(u_p[m, t] ** 2 + u_q[m, t] ** 2)
                    for m in range(m_count)
                    for t in range(horizon)
                ),
            )
        )

        eps_pri = sqrt_n_tot * spec.abs_tol + spec.rel_tol * max(pq_norm, z_norm)
        eps_dual = sqrt_n_tot * spec.abs_tol + spec.rel_tol * rho * u_norm

        if r_norm <= eps_pri and s_norm <= eps_dual:
            # Confirm physical feasibility of building dispatch (P, Q) before stopping
            phys_check = _evaluate_network_physics(
                spec.feeder, building_bus_indices, p_mat, q_mat
            )
            if (
                phys_check["voltage_violations"] == 0
                and phys_check["thermal_violations"] == 0
                and phys_check["pcc_violations"] == 0
            ):
                converged = True
                break

        # Boyd adaptive rho balancing (mu = 10, tau = 2)
        if r_norm > _MU_BALANCE * s_norm and rho * _TAU_INCR <= _RHO_MAX:
            rho *= _TAU_INCR
            u_p /= _TAU_INCR
            u_q /= _TAU_INCR
        elif s_norm > _MU_BALANCE * r_norm and rho / _TAU_DECR >= _RHO_MIN:
            rho /= _TAU_DECR
            u_p *= _TAU_DECR
            u_q *= _TAU_DECR

    # Final physics & cost evaluation
    net_physics = _evaluate_network_physics(
        spec.feeder, building_bus_indices, p_mat, q_mat
    )
    admm_total_cost = math.fsum(s.evaluate_local_cost() for s in solvers)
    all_inverters_feasible = all(s.verify_local_inverter_bounds() for s in solvers)

    # Congestion shadow prices (EUR/kWh) from scaled duals & coordinator multipliers
    bus_shadow_prices: dict[str, list[float]] = {}
    for b_idx, bus in enumerate(spec.feeder.buses):
        members = [m for m, b in enumerate(spec.buildings) if b.bus_idx == b_idx]
        if members:
            bus_shadow_prices[bus.bus_id] = [
                math.fsum((rho * float(u_p[m, t])) / spec.dt_hours for m in members)
                / len(members)
                for t in range(horizon)
            ]
        else:
            bus_shadow_prices[bus.bus_id] = [0.0] * horizon

    branch_shadow_prices: dict[str, list[float]] = {
        br.branch_id: [0.0] * horizon for br in spec.feeder.branches
    }
    for row_i, meta in enumerate(net_sys.row_meta):
        if meta.kind == "branch":
            series = branch_shadow_prices[meta.entity_id]
            for t in range(horizon):
                series[t] = math.fsum(
                    (series[t], (rho * float(last_lam[t, row_i])) / spec.dt_hours)
                )

    max_congestion_shadow_price = max(
        (abs(val) for series in bus_shadow_prices.values() for val in series),
        default=0.0,
    )

    cent_cost = float(centralized["total_cost_eur"])
    cp_cost = float(copper_plate["total_cost_eur"])
    cp_phys = copper_plate["physics"]

    rel_gap = abs(admm_total_cost - cent_cost) / max(1.0, abs(cent_cost))

    building_exchanges = {
        b.building_id: {
            "bus_id": b.bus_id,
            "p_net_kw": [float(p_mat[m, t]) for t in range(horizon)],
            "q_net_kvar": [float(q_mat[m, t]) for t in range(horizon)],
        }
        for m, b in enumerate(spec.buildings)
    }

    return {
        "converged": converged,
        "iterations": iterations,
        "final_rho": rho,
        "primal_residual_history": primal_residual_history,
        "dual_residual_history": dual_residual_history,
        "rho_history": rho_history,
        "network_aware": {
            "total_cost_eur": admm_total_cost,
            "bus_voltages_pu": net_physics["bus_voltages_pu"],
            "v_min_pu": net_physics["v_min_pu"],
            "v_max_pu": net_physics["v_max_pu"],
            "voltage_violations": net_physics["voltage_violations"],
            "max_voltage_excursion_pu": net_physics["max_voltage_excursion_pu"],
            "branch_loading_pct": net_physics["branch_loading_pct"],
            "branch_peak_loading_pct": net_physics["branch_peak_loading_pct"],
            "max_branch_loading_pct": net_physics["max_branch_loading_pct"],
            "thermal_violations": net_physics["thermal_violations"],
            "pcc_p_kw": net_physics["pcc_p_kw"],
            "pcc_q_kvar": net_physics["pcc_q_kvar"],
            "pcc_loading_pct": net_physics["pcc_loading_pct"],
            "max_pcc_loading_pct": net_physics["max_pcc_loading_pct"],
            "pcc_violations": net_physics["pcc_violations"],
            "bus_congestion_shadow_price_eur_per_kwh": bus_shadow_prices,
            "branch_congestion_shadow_price_eur_per_kvah": branch_shadow_prices,
            "max_congestion_shadow_price_eur_per_kwh": max_congestion_shadow_price,
            "all_inverters_feasible": all_inverters_feasible,
            "building_exchanges": building_exchanges,
        },
        "copper_plate_baseline": {
            "total_cost_eur": cp_cost,
            "bus_voltages_pu": cp_phys["bus_voltages_pu"],
            "v_min_pu": cp_phys["v_min_pu"],
            "v_max_pu": cp_phys["v_max_pu"],
            "voltage_violations": cp_phys["voltage_violations"],
            "max_voltage_excursion_pu": cp_phys["max_voltage_excursion_pu"],
            "branch_loading_pct": cp_phys["branch_loading_pct"],
            "branch_peak_loading_pct": cp_phys["branch_peak_loading_pct"],
            "max_branch_loading_pct": cp_phys["max_branch_loading_pct"],
            "thermal_violations": cp_phys["thermal_violations"],
            "pcc_p_kw": cp_phys["pcc_p_kw"],
            "pcc_q_kvar": cp_phys["pcc_q_kvar"],
            "pcc_loading_pct": cp_phys["pcc_loading_pct"],
            "max_pcc_loading_pct": cp_phys["max_pcc_loading_pct"],
            "pcc_violations": cp_phys["pcc_violations"],
        },
        "centralized_reference": {
            "total_cost_eur": cent_cost,
            "admm_vs_centralized_rel_gap": rel_gap,
            "v_min_pu": centralized["physics"]["v_min_pu"],
            "v_max_pu": centralized["physics"]["v_max_pu"],
            "voltage_violations": centralized["physics"]["voltage_violations"],
            "thermal_violations": centralized["physics"]["thermal_violations"],
        },
        "baseline_delta": {
            "voltage_violations_eliminated": (
                cp_phys["voltage_violations"] - net_physics["voltage_violations"]
            ),
            "thermal_violations_eliminated": (
                cp_phys["thermal_violations"] - net_physics["thermal_violations"]
            ),
            "max_voltage_excursion_reduction_pu": (
                cp_phys["max_voltage_excursion_pu"]
                - net_physics["max_voltage_excursion_pu"]
            ),
            "network_feasibility_cost_delta_eur": admm_total_cost - cp_cost,
        },
        "privacy_audit": {
            "shared_fields": ["p_net_kw", "q_net_kvar"],
            "private_fields_retained_locally": [
                "demand_kw",
                "pv_kw",
                "bess_soc",
                "curtailment_kw",
            ],
            "coordinator_accesses_private_profiles": False,
        },
    }


# ---------------------------------------------------------------------------
# Public Entrypoint 2: TSO-DSO P-Q Feasible Operating Region (FOR)
# ---------------------------------------------------------------------------


def _parse_ders(raw_ders: Any, feeder: _FeederSpec) -> tuple[_DerSpec, ...]:
    if isinstance(raw_ders, str | bytes | bytearray) or not isinstance(
        raw_ders, Sequence
    ):
        raise ValueError("ders must be a non-empty sequence")
    if len(raw_ders) == 0:
        raise ValueError("ders must contain at least one DER")

    ders: list[_DerSpec] = []
    seen_ids: set[str] = set()
    for idx, raw_d in enumerate(raw_ders):
        if not isinstance(raw_d, Mapping):
            raise ValueError(f"ders[{idx}] must be a mapping")
        der_id = _require_non_empty_str(raw_d.get("der_id"), f"ders[{idx}].der_id")
        if der_id in seen_ids:
            raise ValueError(f"Duplicate der_id '{der_id}' in ders")
        seen_ids.add(der_id)
        bus_id = _require_non_empty_str(raw_d.get("bus_id"), f"ders[{idx}].bus_id")
        if bus_id not in feeder.bus_index_by_id:
            raise ValueError(f"ders[{idx}].bus_id '{bus_id}' is not in feeder.buses")
        bus_idx = feeder.bus_index_by_id[bus_id]
        if "p_min_kw" not in raw_d or "p_max_kw" not in raw_d:
            raise ValueError(f"ders[{idx}] requires 'p_min_kw' and 'p_max_kw'")
        p_min = _require_finite_float(raw_d["p_min_kw"], f"ders[{idx}].p_min_kw")
        p_max = _require_finite_float(raw_d["p_max_kw"], f"ders[{idx}].p_max_kw")
        if p_min > p_max + 1e-12:
            raise ValueError(
                f"ders[{idx}].p_min_kw ({p_min}) must be <= p_max_kw ({p_max})"
            )
        if "s_rated_kva" not in raw_d:
            raise ValueError(f"ders[{idx}] requires 's_rated_kva'")
        s_rated = _require_positive_float(
            raw_d["s_rated_kva"], f"ders[{idx}].s_rated_kva"
        )
        raw_q_min = raw_d.get("q_min_kvar", None)
        raw_q_max = raw_d.get("q_max_kvar", None)
        q_min = (
            -s_rated
            if raw_q_min is None
            else _require_finite_float(raw_q_min, f"ders[{idx}].q_min_kvar")
        )
        q_max = (
            s_rated
            if raw_q_max is None
            else _require_finite_float(raw_q_max, f"ders[{idx}].q_max_kvar")
        )
        if q_min > q_max + 1e-12:
            raise ValueError(
                f"ders[{idx}].q_min_kvar ({q_min}) must be <= q_max_kvar ({q_max})"
            )
        p_base = _require_finite_float(
            raw_d.get("p_base_kw", 0.0), f"ders[{idx}].p_base_kw"
        )
        q_base = _require_finite_float(
            raw_d.get("q_base_kvar", 0.0), f"ders[{idx}].q_base_kvar"
        )
        ders.append(
            _DerSpec(
                der_id=der_id,
                bus_id=bus_id,
                bus_idx=bus_idx,
                p_min_kw=p_min,
                p_max_kw=p_max,
                q_min_kvar=q_min,
                q_max_kvar=q_max,
                s_rated_kva=s_rated,
                p_base_kw=p_base,
                q_base_kvar=q_base,
            )
        )
    return tuple(ders)


def _cross_2d(
    o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _convex_hull_ccw(
    points: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Deduplicate and order 2D convex hull vertices strictly counter-clockwise."""
    if not points:
        return []

    # Deduplicate near-identical points via rounded grid + Euclidean check
    sorted_pts = sorted(points, key=lambda pt: (pt[0], pt[1]))
    unique: list[tuple[float, float]] = []
    for pt in sorted_pts:
        if not any(
            math.hypot(pt[0] - ex[0], pt[1] - ex[1]) <= _VERTEX_DEDUP_EPS
            for ex in unique
        ):
            unique.append(pt)

    if len(unique) <= 2:
        return unique

    lower: list[tuple[float, float]] = []
    for pt in unique:
        while len(lower) >= 2 and _cross_2d(lower[-2], lower[-1], pt) <= 1e-9:
            lower.pop()
        lower.append(pt)

    upper: list[tuple[float, float]] = []
    for pt in reversed(unique):
        while len(upper) >= 2 and _cross_2d(upper[-2], upper[-1], pt) <= 1e-9:
            upper.pop()
        upper.append(pt)

    hull = lower[:-1] + upper[:-1]
    return hull if hull else unique[:1]


def _polygon_area_shoelace(vertices: Sequence[tuple[float, float]]) -> float:
    """Compute exact 2D polygon area using shoelace formula and ``math.fsum``."""
    n = len(vertices)
    if n < 3:
        return 0.0
    terms = [
        vertices[i][0] * vertices[(i + 1) % n][1]
        - vertices[(i + 1) % n][0] * vertices[i][1]
        for i in range(n)
    ]
    return 0.5 * abs(math.fsum(terms))


def _solve_pq_for_region(
    feeder: _FeederSpec,
    ders: tuple[_DerSpec, ...],
    n_directions: int,
    *,
    enforce_network: bool,
) -> dict[str, Any]:
    """Compute PCC P-Q Feasible Operating Region via directional HiGHS LPs."""
    d_count = len(ders)
    # Variables: [p_der_0, ..., p_der_{D-1}, q_der_0, ..., q_der_{D-1}]
    # Total nodal injection per DER entry: P_d = p_base_d + p_der_d, Q_d = q_base_d + q_der_d
    n_vars = 2 * d_count
    bounds = [(d.p_min_kw, d.p_max_kw) for d in ders] + [
        (d.q_min_kvar, d.q_max_kvar) for d in ders
    ]

    p_base_vec = np.array([d.p_base_kw for d in ders], dtype=np.float64)
    q_base_vec = np.array([d.q_base_kvar for d in ders], dtype=np.float64)
    p_base_sum = math.fsum(d.p_base_kw for d in ders)
    q_base_sum = math.fsum(d.q_base_kvar for d in ders)

    ub_rows: list[int] = []
    ub_cols: list[int] = []
    ub_vals: list[float] = []
    ub_rhs: list[float] = []
    ub_r = 0

    # 1. DER inverter 16-gon on (p_der, q_der)
    for d_idx, der in enumerate(ders):
        s_lim = der.s_rated_kva * _POLYGON_SCALE
        for l_idx in range(_POLYGON_SIDES):
            ub_rows.extend((ub_r, ub_r))
            ub_cols.extend((d_idx, d_count + d_idx))
            ub_vals.extend((_POLYGON_COS[l_idx], _POLYGON_SIN[l_idx]))
            ub_rhs.append(s_lim)
            ub_r += 1

    # 2. Feeder / PCC constraints shifted by base load
    der_bus_indices = [d.bus_idx for d in ders]
    if enforce_network:
        net_sys = _build_network_constraint_system(feeder, der_bus_indices)
        base_z = np.concatenate([p_base_vec, q_base_vec])
        shifted_rhs = net_sys.b_net - net_sys.a_net @ base_z
        for r_i in range(net_sys.a_net.shape[0]):
            row = net_sys.a_net[r_i]
            for col_i in range(n_vars):
                val = float(row[col_i])
                if val != 0.0:
                    ub_rows.append(ub_r)
                    ub_cols.append(col_i)
                    ub_vals.append(val)
            ub_rhs.append(float(shifted_rhs[r_i]))
            ub_r += 1
    else:
        pcc_lim = feeder.pcc_s_max_kva * _POLYGON_SCALE
        for l_idx in range(_POLYGON_SIDES):
            ca = _POLYGON_COS[l_idx]
            sa = _POLYGON_SIN[l_idx]
            for d_idx in range(d_count):
                if ca != 0.0:
                    ub_rows.append(ub_r)
                    ub_cols.append(d_idx)
                    ub_vals.append(ca)
                if sa != 0.0:
                    ub_rows.append(ub_r)
                    ub_cols.append(d_count + d_idx)
                    ub_vals.append(sa)
            ub_rhs.append(pcc_lim - (ca * p_base_sum + sa * q_base_sum))
            ub_r += 1

    a_ub = _csc_matrix((ub_vals, (ub_rows, ub_cols)), shape=(ub_r, n_vars))
    b_ub = np.array(ub_rhs, dtype=np.float64)

    # Always include cardinal directions (0, 90, 180, 270 deg) alongside uniform sweep
    # so P/Q headroom bounds are exact even when n_directions is not divisible by 4.
    angles: list[float] = [
        2.0 * math.pi * k / n_directions for k in range(n_directions)
    ]
    for cardinal in (0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi):
        if not any(abs(a - cardinal) <= 1e-9 for a in angles):
            angles.append(cardinal)

    raw_points: list[tuple[float, float]] = []
    all_vertices_feasible = True

    bus_binding_counts: dict[str, int] = {
        feeder.buses[b_idx].bus_id: 0 for b_idx in feeder.non_slack_indices
    }
    bus_min_v: dict[str, float] = {
        feeder.buses[b_idx].bus_id: math.inf for b_idx in feeder.non_slack_indices
    }
    bus_max_v: dict[str, float] = {
        feeder.buses[b_idx].bus_id: -math.inf for b_idx in feeder.non_slack_indices
    }
    branch_binding_counts: dict[str, int] = {br.branch_id: 0 for br in feeder.branches}
    branch_max_loading: dict[str, float] = {br.branch_id: 0.0 for br in feeder.branches}

    for theta in angles:
        c_vec = np.empty(n_vars, dtype=np.float64)
        c_vec[:d_count] = -math.cos(theta)
        c_vec[d_count:] = -math.sin(theta)

        res = _linprog(
            c_vec,
            A_ub=a_ub,
            b_ub=b_ub,
            bounds=bounds,
            method="highs",
        )
        if not res.success or res.x is None:
            label = "Network-aware FOR" if enforce_network else "Copper-plate FOR"
            raise ValueError(
                f"{label} is infeasible along direction {math.degrees(theta):.1f} deg: "
                f"{res.message}"
            )

        x_sol = np.asarray(res.x, dtype=np.float64)
        p_der = x_sol[:d_count]
        q_der = x_sol[d_count:]
        p_tot = p_base_vec + p_der
        q_tot = q_base_vec + q_der

        p_pcc = math.fsum(float(v) for v in p_tot)
        q_pcc = math.fsum(float(v) for v in q_tot)
        raw_points.append((p_pcc, q_pcc))

        # Exact DER inverter circle check
        for d_idx, der in enumerate(ders):
            if (
                math.hypot(float(p_der[d_idx]), float(q_der[d_idx]))
                > der.s_rated_kva + _THERMAL_VIOL_TOL_KVA
            ):
                all_vertices_feasible = False

        # Exact LinDistFlow & branch thermal check for this boundary point
        phys = _evaluate_network_physics(
            feeder,
            der_bus_indices,
            p_tot.reshape(d_count, 1),
            q_tot.reshape(d_count, 1),
        )
        if enforce_network:
            if (
                phys["voltage_violations"] > 0
                or phys["thermal_violations"] > 0
                or phys["pcc_violations"] > 0
            ):
                all_vertices_feasible = False
        else:
            if phys["pcc_violations"] > 0:
                all_vertices_feasible = False

        for b_idx in feeder.non_slack_indices:
            bid = feeder.buses[b_idx].bus_id
            v_val = phys["bus_voltages_pu"][bid][0]
            if v_val < bus_min_v[bid]:
                bus_min_v[bid] = v_val
            if v_val > bus_max_v[bid]:
                bus_max_v[bid] = v_val
            if (
                abs(v_val - feeder.v_max_pu) <= _BINDING_V_TOL_PU
                or abs(v_val - feeder.v_min_pu) <= _BINDING_V_TOL_PU
            ):
                bus_binding_counts[bid] += 1

        for br in feeder.branches:
            bid = br.branch_id
            load_pct = phys["branch_peak_loading_pct"][bid]
            if load_pct > branch_max_loading[bid]:
                branch_max_loading[bid] = load_pct
            if load_pct >= _BINDING_LOADING_RATIO * 100.0:
                branch_binding_counts[bid] += 1

    hull = _convex_hull_ccw(raw_points)
    area_kva2 = _polygon_area_shoelace(hull)
    p_values = [pt[0] for pt in hull]
    q_values = [pt[1] for pt in hull]

    p_min_kw = min(p_values)
    p_max_kw = max(p_values)
    q_min_kvar = min(q_values)
    q_max_kvar = max(q_values)

    binding_buses = [
        {
            "bus_id": bid,
            "binding_directions": count,
            "min_voltage_pu": bus_min_v[bid],
            "max_voltage_pu": bus_max_v[bid],
            "bound_hit": (
                "both"
                if abs(bus_max_v[bid] - feeder.v_max_pu) <= _BINDING_V_TOL_PU
                and abs(bus_min_v[bid] - feeder.v_min_pu) <= _BINDING_V_TOL_PU
                else (
                    "upper"
                    if abs(bus_max_v[bid] - feeder.v_max_pu) <= _BINDING_V_TOL_PU
                    else "lower"
                )
            ),
        }
        for bid, count in sorted(
            bus_binding_counts.items(), key=lambda kv: (-kv[1], kv[0])
        )
        if count > 0
    ]

    binding_branches = [
        {
            "branch_id": bid,
            "binding_directions": count,
            "max_loading_pct": branch_max_loading[bid],
        }
        for bid, count in sorted(
            branch_binding_counts.items(), key=lambda kv: (-kv[1], kv[0])
        )
        if count > 0
    ]

    return {
        "vertices": [{"p_kw": pt[0], "q_kvar": pt[1]} for pt in hull],
        "vertex_count": len(hull),
        "area_kva2": area_kva2,
        "p_min_kw": p_min_kw,
        "p_max_kw": p_max_kw,
        "q_min_kvar": q_min_kvar,
        "q_max_kvar": q_max_kvar,
        "all_vertices_feasible": all_vertices_feasible,
        "binding_buses": binding_buses,
        "binding_branches": binding_branches,
    }


def compute_pq_feasible_operating_region(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute Copper-Plate vs Network-Aware LinDistFlow TSO-DSO P-Q FOR polygons."""
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")
    if "feeder" not in payload:
        raise ValueError("payload is missing required field 'feeder'")
    feeder = _parse_feeder(payload["feeder"])
    ders = _parse_ders(payload.get("ders"), feeder)
    n_directions = _require_int(
        payload.get("n_directions", _DEFAULT_N_DIRECTIONS),
        "n_directions",
        min_value=8,
        max_value=72,
    )

    copper_plate_for = _solve_pq_for_region(
        feeder, ders, n_directions, enforce_network=False
    )
    network_aware_for = _solve_pq_for_region(
        feeder, ders, n_directions, enforce_network=True
    )

    cp_area = float(copper_plate_for["area_kva2"])
    net_area = float(network_aware_for["area_kva2"])
    shrink_pct = (
        0.0 if cp_area <= 1e-12 else max(0.0, ((cp_area - net_area) / cp_area) * 100.0)
    )

    return {
        "n_directions": n_directions,
        "copper_plate_for": copper_plate_for,
        "network_aware_for": network_aware_for,
        "baseline_delta": {
            "copper_plate_area_kva2": cp_area,
            "network_aware_area_kva2": net_area,
            "for_area_shrink_pct": shrink_pct,
            "active_import_headroom_delta_kw": (
                float(network_aware_for["p_max_kw"])
                - float(copper_plate_for["p_max_kw"])
            ),
            "active_export_headroom_delta_kw": (
                float(copper_plate_for["p_min_kw"])
                - float(network_aware_for["p_min_kw"])
            ),
            "reactive_inductive_delta_kvar": (
                float(network_aware_for["q_max_kvar"])
                - float(copper_plate_for["q_max_kvar"])
            ),
            "reactive_capacitive_delta_kvar": (
                float(copper_plate_for["q_min_kvar"])
                - float(network_aware_for["q_min_kvar"])
            ),
            "binding_buses": network_aware_for["binding_buses"],
            "binding_branches": network_aware_for["binding_branches"],
        },
    }
