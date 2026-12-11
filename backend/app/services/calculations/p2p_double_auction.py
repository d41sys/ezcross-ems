"""Pure P2P double-auction energy market and PTDF feeder-congestion clearing engine.

Implements canonical peer-to-peer (P2P) electricity market-clearing mechanisms and
network-aware DC Optimal Power Flow (DC-OPF) locational marginal pricing (LMP) for
Local Energy Communities (LECs):

1. Canonical Double-Auction Mechanisms:
   - Uniform-Price k-Double Auction (k in [0, 1]) with pro-rata and deterministic
     priority tie-breaking at marginal price levels.
   - Pay-as-Bid (Discriminatory) Double Auction with matched-pair accounting,
     bilateral k-settlement or bid-ask spread settlement, and exact surplus tracking.
   - McAfee (1992) Dominant-Strategy Incentive-Compatible (DSIC), Individually
     Rational (IR), and Weakly Budget-Balanced (WBB) Double Auction (exact unit
     and divisible multi-unit trade-reduction rule).
2. PTDF Locational Marginal Feeder-Congestion Clearing:
   - Pure stdlib DC Power Transfer Distribution Factor (PTDF) builder from radial
     or meshed feeder susceptance matrices (or explicit PTDF matrices).
   - Pure stdlib Bounded-Variable Revised Simplex LP solver with Phase-I feasibility
     and Bland's anti-cycling rule, returning exact nodal LMPs, line congestion
     shadow prices, merchandising surplus (congestion rent), and KKT diagnostics.
3. Multi-Period Community Settlement & Baseline-Delta KPIs:
   - Compares retail grid-only (import at retail / export at feed-in tariff) against
     P2P community markets over arbitrary horizons (including 8,760h and 35,040-step
     15-minute MTU), reporting bill savings, self-sufficiency, local trading share,
     Gini & Jain fairness indices, congestion rent, and invariant audit flags.

Design constraints:
- Pure stdlib only (__future__, collections.abc, dataclasses, math, typing).
- Zero DB, I/O, network, environment, or clock side effects.
- Strict dict-in / dict-out public API with zero caller mutation.
- Exact floating-point summation via math.fsum exclusively (zero bare sum()).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

__all__ = [
    "clear_mcafee_double_auction",
    "clear_pay_as_bid_double_auction",
    "clear_ptdf_lmp_market",
    "clear_uniform_double_auction",
    "compute_fairness_indices",
    "compute_ptdf_matrix",
    "simulate_p2p_community_market",
]

TieBreaking = Literal["pro_rata", "deterministic_priority"]
PayAsBidSettlementRule = Literal["bilateral_k", "bid_ask_spread"]
MarketMechanism = Literal["uniform", "pay_as_bid", "mcafee", "ptdf_lmp"]

_TOL: float = 1e-12
_PIVOT_TOL: float = 1e-11
_DUAL_TOL: float = 1e-10
_FEAS_TOL: float = 1e-9
_REFACTOR_INTERVAL: int = 20
_BLAND_DEGENERATE_STREAK: int = 10
_MAX_SIMPLEX_ITERS: int = 50_000

_STATE_BASIC: int = 0
_STATE_LOWER: int = -1
_STATE_UPPER: int = 1
_STATE_FIXED: int = 2


@dataclass(frozen=True, slots=True)
class _Order:
    order_id: str
    agent_id: str
    price: float
    quantity: float
    priority: int
    bus_id: str | None


@dataclass(frozen=True, slots=True)
class _LineSpec:
    line_id: str
    from_bus: str | None
    to_bus: str | None
    susceptance: float | None
    min_flow: float
    max_flow: float


@dataclass(frozen=True, slots=True)
class _PreparedNetwork:
    buses: tuple[str, ...]
    bus_index: dict[str, int]
    slack_bus: str | None
    line_ids: tuple[str, ...]
    min_flows: tuple[float, ...]
    max_flows: tuple[float, ...]
    ptdf: tuple[tuple[float, ...], ...]


# ---------------------------------------------------------------------------
# Strict input validation helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value!r})")
    return result


def _require_non_negative_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0 (got {result})")
    return result


def _require_positive_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be > 0 (got {result})")
    return result


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_k_factor(value: Any, name: str = "k_factor") -> float:
    k = _require_finite_float(value, name)
    if k < 0.0 or k > 1.0:
        raise ValueError(f"{name} must be in [0, 1] (got {k})")
    return k


def _require_tie_breaking(value: Any) -> TieBreaking:
    if value == "pro_rata":
        return "pro_rata"
    if value == "deterministic_priority":
        return "deterministic_priority"
    raise ValueError(
        f"tie_breaking must be 'pro_rata' or 'deterministic_priority' (got {value!r})"
    )


def _require_pab_settlement_rule(value: Any) -> PayAsBidSettlementRule:
    if value == "bilateral_k":
        return "bilateral_k"
    if value == "bid_ask_spread":
        return "bid_ask_spread"
    raise ValueError(
        f"settlement_rule must be 'bilateral_k' or 'bid_ask_spread' (got {value!r})"
    )


def _require_mechanism(value: Any) -> MarketMechanism:
    if value == "uniform":
        return "uniform"
    if value == "pay_as_bid":
        return "pay_as_bid"
    if value == "mcafee":
        return "mcafee"
    if value == "ptdf_lmp":
        return "ptdf_lmp"
    raise ValueError(
        "mechanism must be one of 'uniform', 'pay_as_bid', 'mcafee', 'ptdf_lmp' "
        f"(got {value!r})"
    )


def _parse_orders(
    raw_orders: Any,
    side: str,
    *,
    require_bus: bool = False,
) -> list[_Order]:
    if not isinstance(raw_orders, Sequence) or isinstance(
        raw_orders, (str, bytes, bytearray)
    ):
        raise ValueError(f"{side} must be a sequence of order mappings")
    parsed: list[_Order] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_orders):
        m = _require_mapping(item, f"{side}[{idx}]")
        order_id = _require_non_empty_str(m.get("order_id"), f"{side}[{idx}].order_id")
        if order_id in seen_ids:
            raise ValueError(f"Duplicate order_id {order_id!r} in {side}")
        seen_ids.add(order_id)

        raw_agent = m.get("agent_id", order_id)
        agent_id = _require_non_empty_str(raw_agent, f"{side}[{idx}].agent_id")
        price = _require_finite_float(
            m.get("price_eur_per_kwh"), f"{side}[{idx}].price_eur_per_kwh"
        )
        quantity = _require_positive_float(
            m.get("quantity_kwh"), f"{side}[{idx}].quantity_kwh"
        )
        raw_priority = m.get("priority", 0)
        priority = _require_int(raw_priority, f"{side}[{idx}].priority")

        raw_bus = m.get("bus_id")
        bus_id: str | None
        if require_bus:
            bus_id = _require_non_empty_str(raw_bus, f"{side}[{idx}].bus_id")
        elif raw_bus is None:
            bus_id = None
        else:
            bus_id = _require_non_empty_str(raw_bus, f"{side}[{idx}].bus_id")

        parsed.append(
            _Order(
                order_id=order_id,
                agent_id=agent_id,
                price=price,
                quantity=quantity,
                priority=priority,
                bus_id=bus_id,
            )
        )
    return parsed


def _parse_series(
    value: Any,
    length: int,
    name: str,
    *,
    non_negative: bool = False,
) -> list[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = (
            _require_non_negative_float(value, name)
            if non_negative
            else _require_finite_float(value, name)
        )
        return [scalar] * length
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        if len(value) != length:
            raise ValueError(
                f"{name} length ({len(value)}) must equal horizon length ({length})"
            )
        out: list[float] = []
        for idx, elem in enumerate(value):
            val = (
                _require_non_negative_float(elem, f"{name}[{idx}]")
                if non_negative
                else _require_finite_float(elem, f"{name}[{idx}]")
            )
            out.append(val)
        return out
    raise ValueError(f"{name} must be a finite number or a sequence of finite numbers")


# ---------------------------------------------------------------------------
# Pure stdlib linear algebra (Gaussian elimination with partial pivoting)
# ---------------------------------------------------------------------------


def _invert_matrix(matrix: list[list[float]]) -> list[list[float]]:
    """Invert a square n x n matrix using Gauss-Jordan with partial pivoting."""
    n = len(matrix)
    if n == 0:
        return []
    aug: list[list[float]] = []
    for i in range(n):
        row = list(matrix[i])
        ident = [0.0] * n
        ident[i] = 1.0
        aug.append(row + ident)

    for col in range(n):
        pivot_row = col
        pivot_abs = abs(aug[col][col])
        for r in range(col + 1, n):
            cand = abs(aug[r][col])
            if cand > pivot_abs:
                pivot_abs = cand
                pivot_row = r
        if pivot_abs <= 1e-13:
            raise ValueError("Matrix is singular or numerically rank-deficient")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        pivot_val = aug[col][col]
        inv_pivot = 1.0 / pivot_val
        p_row = aug[col]
        for j in range(col, 2 * n):
            p_row[j] *= inv_pivot

        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor == 0.0:
                continue
            t_row = aug[r]
            t_row[col] = 0.0
            for j in range(col + 1, 2 * n):
                t_row[j] -= factor * p_row[j]

    return [row[n:] for row in aug]


# ---------------------------------------------------------------------------
# PTDF matrix builder & network preparation
# ---------------------------------------------------------------------------


def _parse_line_limits(
    line_map: Mapping[str, Any],
    idx: int,
    *,
    dt_hours: float = 1.0,
) -> tuple[float, float]:
    has_min = "min_flow_kwh" in line_map
    has_max = "max_flow_kwh" in line_map
    has_sym_kwh = "limit_kwh" in line_map
    has_sym_kw = "limit_kw" in line_map
    has_min_kw = "min_flow_kw" in line_map
    has_max_kw = "max_flow_kw" in line_map

    if has_min or has_max:
        if not (has_min and has_max):
            raise ValueError(
                f"lines[{idx}] must specify both min_flow_kwh and max_flow_kwh"
            )
        min_f = _require_finite_float(
            line_map["min_flow_kwh"], f"lines[{idx}].min_flow_kwh"
        )
        max_f = _require_finite_float(
            line_map["max_flow_kwh"], f"lines[{idx}].max_flow_kwh"
        )
    elif has_min_kw or has_max_kw:
        if not (has_min_kw and has_max_kw):
            raise ValueError(
                f"lines[{idx}] must specify both min_flow_kw and max_flow_kw"
            )
        min_f = (
            _require_finite_float(line_map["min_flow_kw"], f"lines[{idx}].min_flow_kw")
            * dt_hours
        )
        max_f = (
            _require_finite_float(line_map["max_flow_kw"], f"lines[{idx}].max_flow_kw")
            * dt_hours
        )
    elif has_sym_kwh:
        lim = _require_non_negative_float(
            line_map["limit_kwh"], f"lines[{idx}].limit_kwh"
        )
        min_f = -lim
        max_f = lim
    elif has_sym_kw:
        lim = (
            _require_non_negative_float(line_map["limit_kw"], f"lines[{idx}].limit_kw")
            * dt_hours
        )
        min_f = -lim
        max_f = lim
    else:
        raise ValueError(
            f"lines[{idx}] must provide thermal limits "
            "(limit_kwh, limit_kw, min_flow_kwh/max_flow_kwh, or min_flow_kw/max_flow_kw)"
        )

    if min_f > max_f:
        raise ValueError(f"lines[{idx}] min_flow ({min_f}) exceeds max_flow ({max_f})")
    return min_f, max_f


def _build_ptdf_from_topology(
    topology: Mapping[str, Any],
    *,
    require_limits: bool = False,
    dt_hours: float = 1.0,
) -> tuple[_PreparedNetwork, list[list[float]]]:
    raw_buses = topology.get("buses")
    if not isinstance(raw_buses, Sequence) or isinstance(
        raw_buses, (str, bytes, bytearray)
    ):
        raise ValueError("buses must be a non-empty sequence of bus IDs")
    if len(raw_buses) == 0:
        raise ValueError("buses must contain at least one bus")

    buses: list[str] = []
    bus_index: dict[str, int] = {}
    for idx, b in enumerate(raw_buses):
        bus_id = _require_non_empty_str(b, f"buses[{idx}]")
        if bus_id in bus_index:
            raise ValueError(f"Duplicate bus_id {bus_id!r} in buses")
        bus_index[bus_id] = idx
        buses.append(bus_id)

    raw_slack = topology.get("slack_bus", buses[0])
    slack_bus = _require_non_empty_str(raw_slack, "slack_bus")
    if slack_bus not in bus_index:
        raise ValueError(f"slack_bus {slack_bus!r} is not in buses")
    slack_idx = bus_index[slack_bus]

    raw_lines = topology.get("lines")
    if not isinstance(raw_lines, Sequence) or isinstance(
        raw_lines, (str, bytes, bytearray)
    ):
        raise ValueError("lines must be a sequence of line mappings")

    n_buses = len(buses)
    if n_buses > 1 and len(raw_lines) == 0:
        raise ValueError(
            "Network topology is disconnected: multi-bus network has no lines"
        )

    lines: list[_LineSpec] = []
    seen_line_ids: set[str] = set()
    adjacency: list[list[int]] = [[] for _ in range(n_buses)]

    for idx, item in enumerate(raw_lines):
        lm = _require_mapping(item, f"lines[{idx}]")
        line_id = _require_non_empty_str(lm.get("line_id"), f"lines[{idx}].line_id")
        if line_id in seen_line_ids:
            raise ValueError(f"Duplicate line_id {line_id!r} in lines")
        seen_line_ids.add(line_id)

        from_bus = _require_non_empty_str(lm.get("from_bus"), f"lines[{idx}].from_bus")
        to_bus = _require_non_empty_str(lm.get("to_bus"), f"lines[{idx}].to_bus")
        if from_bus not in bus_index:
            raise ValueError(f"lines[{idx}].from_bus {from_bus!r} is not in buses")
        if to_bus not in bus_index:
            raise ValueError(f"lines[{idx}].to_bus {to_bus!r} is not in buses")
        if from_bus == to_bus:
            raise ValueError(f"lines[{idx}] is a self-loop on bus {from_bus!r}")

        has_x = "reactance_pu" in lm
        has_b = "susceptance_pu" in lm
        if has_x and has_b:
            x_pu = _require_positive_float(
                lm["reactance_pu"], f"lines[{idx}].reactance_pu"
            )
            b_pu = _require_positive_float(
                lm["susceptance_pu"], f"lines[{idx}].susceptance_pu"
            )
            if abs(b_pu - 1.0 / x_pu) > 1e-6 * max(1.0, b_pu):
                raise ValueError(
                    f"lines[{idx}] has inconsistent reactance_pu and susceptance_pu"
                )
            susceptance = b_pu
        elif has_x:
            x_pu = _require_positive_float(
                lm["reactance_pu"], f"lines[{idx}].reactance_pu"
            )
            susceptance = 1.0 / x_pu
        elif has_b:
            susceptance = _require_positive_float(
                lm["susceptance_pu"], f"lines[{idx}].susceptance_pu"
            )
        else:
            raise ValueError(
                f"lines[{idx}] must specify positive reactance_pu or susceptance_pu"
            )

        if require_limits or any(
            k in lm
            for k in (
                "limit_kwh",
                "limit_kw",
                "min_flow_kwh",
                "max_flow_kwh",
                "min_flow_kw",
                "max_flow_kw",
            )
        ):
            min_f, max_f = _parse_line_limits(lm, idx, dt_hours=dt_hours)
        else:
            min_f, max_f = -math.inf, math.inf

        u = bus_index[from_bus]
        v = bus_index[to_bus]
        adjacency[u].append(v)
        adjacency[v].append(u)

        lines.append(
            _LineSpec(
                line_id=line_id,
                from_bus=from_bus,
                to_bus=to_bus,
                susceptance=susceptance,
                min_flow=min_f,
                max_flow=max_f,
            )
        )

    # Connectivity check via BFS from slack_idx
    visited = [False] * n_buses
    queue = [slack_idx]
    visited[slack_idx] = True
    head = 0
    while head < len(queue):
        curr = queue[head]
        head += 1
        for nxt in adjacency[curr]:
            if not visited[nxt]:
                visited[nxt] = True
                queue.append(nxt)
    if len(queue) != n_buses:
        unreachable = [buses[i] for i in range(n_buses) if not visited[i]]
        raise ValueError(
            f"Network topology is disconnected; unreachable buses: {unreachable}"
        )

    # Assemble nodal susceptance matrix B (N x N) using math.fsum
    diag_terms: list[list[float]] = [[] for _ in range(n_buses)]
    off_terms: dict[tuple[int, int], list[float]] = {}
    for line in lines:
        assert line.from_bus is not None and line.to_bus is not None
        assert line.susceptance is not None
        u = bus_index[line.from_bus]
        v = bus_index[line.to_bus]
        b_val = line.susceptance
        diag_terms[u].append(b_val)
        diag_terms[v].append(b_val)
        off_terms.setdefault((u, v), []).append(-b_val)
        off_terms.setdefault((v, u), []).append(-b_val)

    b_matrix: list[list[float]] = [[0.0] * n_buses for _ in range(n_buses)]
    for i in range(n_buses):
        b_matrix[i][i] = math.fsum(diag_terms[i])
    for (u, v), terms in off_terms.items():
        b_matrix[u][v] = math.fsum(terms)

    # Reduced susceptance matrix removing slack row/col
    non_slack = [i for i in range(n_buses) if i != slack_idx]
    b_red = [[b_matrix[r][c] for c in non_slack] for r in non_slack]
    b_red_inv = _invert_matrix(b_red)

    # Expand to full angle-sensitivity matrix Theta (N x N)
    theta: list[list[float]] = [[0.0] * n_buses for _ in range(n_buses)]
    for ri, bus_r in enumerate(non_slack):
        for ci, bus_c in enumerate(non_slack):
            theta[bus_r][bus_c] = b_red_inv[ri][ci]

    # Compute exact PTDF rows H_{l, n} = b_l * (Theta_{u, n} - Theta_{v, n})
    ptdf_rows: list[tuple[float, ...]] = []
    for line in lines:
        assert line.from_bus is not None and line.to_bus is not None
        assert line.susceptance is not None
        u = bus_index[line.from_bus]
        v = bus_index[line.to_bus]
        b_val = line.susceptance
        row_vals: list[float] = []
        for n in range(n_buses):
            val = b_val * (theta[u][n] - theta[v][n])
            if abs(val) <= 1e-15:
                val = 0.0
            row_vals.append(val)
        ptdf_rows.append(tuple(row_vals))

    prepared = _PreparedNetwork(
        buses=tuple(buses),
        bus_index=bus_index,
        slack_bus=slack_bus,
        line_ids=tuple(line.line_id for line in lines),
        min_flows=tuple(line.min_flow for line in lines),
        max_flows=tuple(line.max_flow for line in lines),
        ptdf=tuple(ptdf_rows),
    )
    return prepared, b_matrix


def _prepare_network(
    network: Mapping[str, Any],
    *,
    dt_hours: float = 1.0,
) -> _PreparedNetwork:
    """Prepare a network either from explicit PTDF matrix or topology."""
    if "ptdf_matrix" in network and network["ptdf_matrix"] is not None:
        raw_buses = network.get("buses")
        if not isinstance(raw_buses, Sequence) or isinstance(
            raw_buses, (str, bytes, bytearray)
        ):
            raise ValueError("buses must be a non-empty sequence of bus IDs")
        if len(raw_buses) == 0:
            raise ValueError("buses must contain at least one bus")
        buses: list[str] = []
        bus_index: dict[str, int] = {}
        for idx, b in enumerate(raw_buses):
            bus_id = _require_non_empty_str(b, f"buses[{idx}]")
            if bus_id in bus_index:
                raise ValueError(f"Duplicate bus_id {bus_id!r} in buses")
            bus_index[bus_id] = idx
            buses.append(bus_id)

        raw_lines = network.get("lines")
        if not isinstance(raw_lines, Sequence) or isinstance(
            raw_lines, (str, bytes, bytearray)
        ):
            raise ValueError("lines must be a sequence of line mappings")

        raw_ptdf = network["ptdf_matrix"]
        if not isinstance(raw_ptdf, Sequence) or isinstance(
            raw_ptdf, (str, bytes, bytearray)
        ):
            raise ValueError("ptdf_matrix must be a 2D sequence of finite floats")
        if len(raw_ptdf) != len(raw_lines):
            raise ValueError(
                f"ptdf_matrix row count ({len(raw_ptdf)}) must match "
                f"lines count ({len(raw_lines)})"
            )

        line_ids: list[str] = []
        min_flows: list[float] = []
        max_flows: list[float] = []
        ptdf_rows: list[tuple[float, ...]] = []
        seen_line_ids: set[str] = set()

        for idx, item in enumerate(raw_lines):
            lm = _require_mapping(item, f"lines[{idx}]")
            line_id = _require_non_empty_str(lm.get("line_id"), f"lines[{idx}].line_id")
            if line_id in seen_line_ids:
                raise ValueError(f"Duplicate line_id {line_id!r} in lines")
            seen_line_ids.add(line_id)
            min_f, max_f = _parse_line_limits(lm, idx, dt_hours=dt_hours)
            line_ids.append(line_id)
            min_flows.append(min_f)
            max_flows.append(max_f)

            raw_row = raw_ptdf[idx]
            if not isinstance(raw_row, Sequence) or isinstance(
                raw_row, (str, bytes, bytearray)
            ):
                raise ValueError(f"ptdf_matrix[{idx}] must be a sequence")
            if len(raw_row) != len(buses):
                raise ValueError(
                    f"ptdf_matrix[{idx}] length ({len(raw_row)}) must match "
                    f"buses count ({len(buses)})"
                )
            ptdf_rows.append(
                tuple(
                    _require_finite_float(val, f"ptdf_matrix[{idx}][{c}]")
                    for c, val in enumerate(raw_row)
                )
            )

        raw_slack = network.get("slack_bus")
        slack_bus: str | None = None
        if raw_slack is not None:
            slack_bus = _require_non_empty_str(raw_slack, "slack_bus")
            if slack_bus not in bus_index:
                raise ValueError(f"slack_bus {slack_bus!r} is not in buses")

        return _PreparedNetwork(
            buses=tuple(buses),
            bus_index=bus_index,
            slack_bus=slack_bus,
            line_ids=tuple(line_ids),
            min_flows=tuple(min_flows),
            max_flows=tuple(max_flows),
            ptdf=tuple(ptdf_rows),
        )

    prepared, _ = _build_ptdf_from_topology(
        network, require_limits=True, dt_hours=dt_hours
    )
    return prepared


def compute_ptdf_matrix(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute exact DC PTDF matrix H from a radial or meshed feeder topology.

    Args:
        params: Mapping containing:
            - ``buses``: non-empty sequence of unique bus ID strings.
            - ``lines``: sequence of line dicts with ``line_id``, ``from_bus``,
              ``to_bus``, and ``reactance_pu`` (or ``susceptance_pu``).
            - ``slack_bus`` (optional): reference bus ID (defaults to ``buses[0]``).

    Returns:
        Dictionary with ``buses``, ``slack_bus``, ``line_ids``, ``ptdf_matrix``,
        ``ptdf_by_line``, and ``susceptance_matrix``.
    """
    topo = _require_mapping(params, "params")
    prepared, b_matrix = _build_ptdf_from_topology(topo, require_limits=False)
    ptdf_list = [list(row) for row in prepared.ptdf]
    ptdf_by_line: dict[str, dict[str, float]] = {
        prepared.line_ids[l_idx]: {
            prepared.buses[b_idx]: prepared.ptdf[l_idx][b_idx]
            for b_idx in range(len(prepared.buses))
        }
        for l_idx in range(len(prepared.line_ids))
    }
    return {
        "buses": list(prepared.buses),
        "slack_bus": prepared.slack_bus,
        "line_ids": list(prepared.line_ids),
        "ptdf_matrix": ptdf_list,
        "ptdf_by_line": ptdf_by_line,
        "susceptance_matrix": b_matrix,
    }


# ---------------------------------------------------------------------------
# Merit-order & rationing helpers (shared by uniform, pay-as-bid, McAfee)
# ---------------------------------------------------------------------------


def _sort_bids(bids: Sequence[_Order]) -> list[_Order]:
    return sorted(bids, key=lambda o: (-o.price, o.priority, o.order_id))


def _sort_asks(asks: Sequence[_Order]) -> list[_Order]:
    return sorted(asks, key=lambda o: (o.price, o.priority, o.order_id))


def _group_price_levels(
    sorted_orders: Sequence[_Order],
) -> list[tuple[float, list[_Order], float]]:
    levels: list[tuple[float, list[_Order], float]] = []
    for order in sorted_orders:
        if levels and levels[-1][0] == order.price:
            levels[-1][1].append(order)
        else:
            levels.append((order.price, [order], 0.0))
    return [
        (price, group, math.fsum(o.quantity for o in group))
        for price, group, _ in levels
    ]


def _walrasian_crossing(
    sorted_bids: Sequence[_Order],
    sorted_asks: Sequence[_Order],
) -> tuple[float, float | None, float | None, float | None, float | None, float]:
    """Compute exact Walrasian volume Q*, boundary prices (b_k, a_k, b_{k+1}, a_{k+1}),
    and first-best Walrasian social welfare.
    """
    if not sorted_bids or not sorted_asks:
        return 0.0, None, None, None, None, 0.0
    if sorted_bids[0].price < sorted_asks[0].price:
        return 0.0, None, None, None, None, 0.0

    bid_levels = _group_price_levels(sorted_bids)
    ask_levels = _group_price_levels(sorted_asks)

    bi = 0
    ai = 0
    rem_b = bid_levels[0][2]
    rem_a = ask_levels[0][2]
    matched_chunks: list[float] = []
    welfare_chunks: list[float] = []
    last_bi = -1
    last_ai = -1
    last_rem_b = 0.0
    last_rem_a = 0.0

    while bi < len(bid_levels) and ai < len(ask_levels):
        b_price = bid_levels[bi][0]
        a_price = ask_levels[ai][0]
        if b_price < a_price:
            break
        dq = rem_b if rem_b <= rem_a else rem_a
        matched_chunks.append(dq)
        welfare_chunks.append(dq * (b_price - a_price))
        last_bi = bi
        last_ai = ai
        rem_b -= dq
        rem_a -= dq
        last_rem_b = rem_b
        last_rem_a = rem_a
        if rem_b <= _TOL:
            bi += 1
            rem_b = bid_levels[bi][2] if bi < len(bid_levels) else 0.0
            last_rem_b = 0.0
        if rem_a <= _TOL:
            ai += 1
            rem_a = ask_levels[ai][2] if ai < len(ask_levels) else 0.0
            last_rem_a = 0.0

    q_star = math.fsum(matched_chunks)
    if q_star <= _TOL or last_bi < 0 or last_ai < 0:
        return 0.0, None, None, None, None, 0.0

    b_k = bid_levels[last_bi][0]
    a_k = ask_levels[last_ai][0]

    # b_{k+1}: highest bid price strictly after Q* units of demand
    if last_rem_b > _TOL:
        b_next: float | None = b_k
    elif last_bi + 1 < len(bid_levels):
        b_next = bid_levels[last_bi + 1][0]
    else:
        b_next = None

    # a_{k+1}: lowest ask price strictly after Q* units of supply
    if last_rem_a > _TOL:
        a_next: float | None = a_k
    elif last_ai + 1 < len(ask_levels):
        a_next = ask_levels[last_ai + 1][0]
    else:
        a_next = None

    welfare = math.fsum(welfare_chunks)
    return q_star, b_k, a_k, b_next, a_next, welfare


def _allocate_volume_by_merit(
    sorted_orders: Sequence[_Order],
    target_volume: float,
    tie_breaking: TieBreaking,
) -> dict[str, float]:
    """Allocate exact target_volume across sorted orders with marginal tie-breaking."""
    allocations: dict[str, float] = {o.order_id: 0.0 for o in sorted_orders}
    if target_volume <= _TOL or not sorted_orders:
        return allocations

    levels = _group_price_levels(sorted_orders)
    allocated_so_far: list[float] = []
    for _, group, level_qty in levels:
        remaining = target_volume - math.fsum(allocated_so_far)
        if remaining <= _TOL:
            break
        if level_qty <= remaining + _TOL:
            if level_qty <= remaining:
                for order in group:
                    allocations[order.order_id] = order.quantity
                    allocated_so_far.append(order.quantity)
            else:
                # Level exceeds remaining by <= _TOL; absorb sub-tolerance cleanly
                ratio = remaining / level_qty
                assigned: list[float] = []
                for idx, order in enumerate(group):
                    if idx == len(group) - 1:
                        q = max(
                            0.0,
                            min(order.quantity, remaining - math.fsum(assigned)),
                        )
                    else:
                        q = min(order.quantity, order.quantity * ratio)
                    allocations[order.order_id] = q
                    assigned.append(q)
                    allocated_so_far.append(q)
                break
        else:
            # Marginal price level requires rationing
            if tie_breaking == "pro_rata":
                ratio = remaining / level_qty
                assigned_pr: list[float] = []
                # Absorb any sub-ULP rounding residual onto the largest order
                largest_idx = 0
                largest_qty = group[0].quantity
                for idx, order in enumerate(group):
                    if order.quantity > largest_qty:
                        largest_qty = order.quantity
                        largest_idx = idx
                raw_shares: list[float] = [
                    min(order.quantity, order.quantity * ratio) for order in group
                ]
                other_sum = math.fsum(
                    raw_shares[idx] for idx in range(len(group)) if idx != largest_idx
                )
                raw_shares[largest_idx] = max(
                    0.0, min(group[largest_idx].quantity, remaining - other_sum)
                )
                for idx, order in enumerate(group):
                    allocations[order.order_id] = raw_shares[idx]
                    assigned_pr.append(raw_shares[idx])
                    allocated_so_far.append(raw_shares[idx])
            else:
                # Deterministic priority: group is already sorted by (priority, order_id)
                rem_local = remaining
                for order in group:
                    if rem_local <= _TOL:
                        break
                    q = order.quantity if order.quantity <= rem_local else rem_local
                    allocations[order.order_id] = q
                    allocated_so_far.append(q)
                    rem_local = remaining - math.fsum(
                        allocations[o.order_id] for o in group
                    )
            break

    return allocations


# ---------------------------------------------------------------------------
# 1A. Uniform-Price k-Double Auction
# ---------------------------------------------------------------------------


def _clear_uniform_core(
    bids: Sequence[_Order],
    asks: Sequence[_Order],
    k_factor: float,
    tie_breaking: TieBreaking,
) -> dict[str, Any]:
    sorted_bids = _sort_bids(bids)
    sorted_asks = _sort_asks(asks)
    q_star, b_k, a_k, b_next, a_next, _ = _walrasian_crossing(sorted_bids, sorted_asks)

    if q_star <= _TOL or b_k is None or a_k is None:
        return {
            "mechanism": "uniform",
            "k_factor": k_factor,
            "tie_breaking": tie_breaking,
            "cleared_volume_kwh": 0.0,
            "cleared_buy_kwh": 0.0,
            "cleared_sell_kwh": 0.0,
            "clearing_price_eur_per_kwh": None,
            "price_interval_eur_per_kwh": None,
            "buyer_surplus_eur": 0.0,
            "seller_surplus_eur": 0.0,
            "platform_budget_surplus_eur": 0.0,
            "social_welfare_eur": 0.0,
            "cleared_bids": [
                {
                    "order_id": o.order_id,
                    "agent_id": o.agent_id,
                    "bid_price_eur_per_kwh": o.price,
                    "requested_kwh": o.quantity,
                    "cleared_kwh": 0.0,
                    "clearing_price_eur_per_kwh": None,
                    "payment_eur": 0.0,
                    "surplus_eur": 0.0,
                }
                for o in bids
            ],
            "cleared_asks": [
                {
                    "order_id": o.order_id,
                    "agent_id": o.agent_id,
                    "ask_price_eur_per_kwh": o.price,
                    "offered_kwh": o.quantity,
                    "cleared_kwh": 0.0,
                    "clearing_price_eur_per_kwh": None,
                    "revenue_eur": 0.0,
                    "surplus_eur": 0.0,
                }
                for o in asks
            ],
            "invariants": {
                "volume_balanced": True,
                "individually_rational": True,
                "weakly_budget_balanced": True,
                "zero_budget_deficit": True,
                "dsic_mechanism": False,
                "volume_imbalance_kwh": 0.0,
            },
        }

    p_min = a_k if b_next is None else max(a_k, b_next)
    p_max = b_k if a_next is None else min(b_k, a_next)
    clearing_price = (1.0 - k_factor) * p_min + k_factor * p_max

    bid_alloc = _allocate_volume_by_merit(sorted_bids, q_star, tie_breaking)
    ask_alloc = _allocate_volume_by_merit(sorted_asks, q_star, tie_breaking)

    cleared_bids: list[dict[str, Any]] = []
    buy_qtys: list[float] = []
    buy_payments: list[float] = []
    buy_surpluses: list[float] = []
    ir_ok = True

    for o in bids:
        q = bid_alloc[o.order_id]
        pay = q * clearing_price
        surp = q * (o.price - clearing_price)
        if q > _TOL and clearing_price > o.price + _FEAS_TOL:
            ir_ok = False
        buy_qtys.append(q)
        buy_payments.append(pay)
        buy_surpluses.append(surp)
        cleared_bids.append(
            {
                "order_id": o.order_id,
                "agent_id": o.agent_id,
                "bid_price_eur_per_kwh": o.price,
                "requested_kwh": o.quantity,
                "cleared_kwh": q,
                "clearing_price_eur_per_kwh": clearing_price if q > 0.0 else None,
                "payment_eur": pay,
                "surplus_eur": surp,
            }
        )

    cleared_asks: list[dict[str, Any]] = []
    sell_qtys: list[float] = []
    sell_revenues: list[float] = []
    sell_surpluses: list[float] = []

    for o in asks:
        q = ask_alloc[o.order_id]
        rev = q * clearing_price
        surp = q * (clearing_price - o.price)
        if q > _TOL and clearing_price < o.price - _FEAS_TOL:
            ir_ok = False
        sell_qtys.append(q)
        sell_revenues.append(rev)
        sell_surpluses.append(surp)
        cleared_asks.append(
            {
                "order_id": o.order_id,
                "agent_id": o.agent_id,
                "ask_price_eur_per_kwh": o.price,
                "offered_kwh": o.quantity,
                "cleared_kwh": q,
                "clearing_price_eur_per_kwh": clearing_price if q > 0.0 else None,
                "revenue_eur": rev,
                "surplus_eur": surp,
            }
        )

    cleared_buy = math.fsum(buy_qtys)
    cleared_sell = math.fsum(sell_qtys)
    imbalance = abs(cleared_buy - cleared_sell)
    total_pay = math.fsum(buy_payments)
    total_rev = math.fsum(sell_revenues)
    platform_surplus = total_pay - total_rev
    if abs(platform_surplus) <= _TOL:
        platform_surplus = 0.0
    buyer_surplus = math.fsum(buy_surpluses)
    seller_surplus = math.fsum(sell_surpluses)
    social_welfare = math.fsum([buyer_surplus, seller_surplus, platform_surplus])

    return {
        "mechanism": "uniform",
        "k_factor": k_factor,
        "tie_breaking": tie_breaking,
        "cleared_volume_kwh": cleared_buy,
        "cleared_buy_kwh": cleared_buy,
        "cleared_sell_kwh": cleared_sell,
        "clearing_price_eur_per_kwh": clearing_price,
        "price_interval_eur_per_kwh": [p_min, p_max],
        "buyer_surplus_eur": buyer_surplus,
        "seller_surplus_eur": seller_surplus,
        "platform_budget_surplus_eur": platform_surplus,
        "social_welfare_eur": social_welfare,
        "cleared_bids": cleared_bids,
        "cleared_asks": cleared_asks,
        "invariants": {
            "volume_balanced": imbalance <= _FEAS_TOL,
            "individually_rational": ir_ok,
            "weakly_budget_balanced": platform_surplus >= -_FEAS_TOL,
            "zero_budget_deficit": platform_surplus >= -_FEAS_TOL,
            "dsic_mechanism": False,
            "volume_imbalance_kwh": imbalance,
        },
    }


def clear_uniform_double_auction(params: Mapping[str, Any]) -> dict[str, Any]:
    """Clear a uniform-price k-double auction.

    Args:
        params: Mapping containing:
            - ``bids``: sequence of buy orders (``order_id``, ``price_eur_per_kwh``,
              ``quantity_kwh``, optional ``agent_id``, ``priority``).
            - ``asks``: sequence of sell orders.
            - ``k_factor`` (optional, default 0.5): price weight in [0, 1] over
              ``[max(a_k, b_{k+1}), min(b_k, a_{k+1})]``.
            - ``tie_breaking`` (optional, default ``"pro_rata"``): either
              ``"pro_rata"`` or ``"deterministic_priority"``.

    Returns:
        Clearing result dictionary with price, interval, volumes, per-order
        settlements, welfare breakdown, and invariant flags.
    """
    m = _require_mapping(params, "params")
    bids = _parse_orders(m.get("bids", ()), "bids")
    asks = _parse_orders(m.get("asks", ()), "asks")
    k_factor = _require_k_factor(m.get("k_factor", 0.5))
    tie_breaking = _require_tie_breaking(m.get("tie_breaking", "pro_rata"))
    return _clear_uniform_core(bids, asks, k_factor, tie_breaking)


# ---------------------------------------------------------------------------
# 1B. Pay-as-Bid (Discriminatory) Double Auction
# ---------------------------------------------------------------------------


def _clear_pay_as_bid_core(
    bids: Sequence[_Order],
    asks: Sequence[_Order],
    k_factor: float,
    tie_breaking: TieBreaking,
    settlement_rule: PayAsBidSettlementRule,
) -> dict[str, Any]:
    sorted_bids = _sort_bids(bids)
    sorted_asks = _sort_asks(asks)
    q_star, b_k, a_k, _, _, _ = _walrasian_crossing(sorted_bids, sorted_asks)

    if q_star <= _TOL or b_k is None or a_k is None:
        return {
            "mechanism": "pay_as_bid",
            "settlement_rule": settlement_rule,
            "k_factor": k_factor,
            "tie_breaking": tie_breaking,
            "cleared_volume_kwh": 0.0,
            "cleared_buy_kwh": 0.0,
            "cleared_sell_kwh": 0.0,
            "volume_weighted_buy_price_eur_per_kwh": None,
            "volume_weighted_sell_price_eur_per_kwh": None,
            "total_bid_ask_spread_eur": 0.0,
            "buyer_surplus_eur": 0.0,
            "seller_surplus_eur": 0.0,
            "platform_budget_surplus_eur": 0.0,
            "social_welfare_eur": 0.0,
            "matched_pairs": [],
            "cleared_bids": [
                {
                    "order_id": o.order_id,
                    "agent_id": o.agent_id,
                    "bid_price_eur_per_kwh": o.price,
                    "requested_kwh": o.quantity,
                    "cleared_kwh": 0.0,
                    "effective_price_eur_per_kwh": None,
                    "payment_eur": 0.0,
                    "surplus_eur": 0.0,
                }
                for o in bids
            ],
            "cleared_asks": [
                {
                    "order_id": o.order_id,
                    "agent_id": o.agent_id,
                    "ask_price_eur_per_kwh": o.price,
                    "offered_kwh": o.quantity,
                    "cleared_kwh": 0.0,
                    "effective_price_eur_per_kwh": None,
                    "revenue_eur": 0.0,
                    "surplus_eur": 0.0,
                }
                for o in asks
            ],
            "invariants": {
                "volume_balanced": True,
                "individually_rational": True,
                "weakly_budget_balanced": True,
                "zero_budget_deficit": True,
                "dsic_mechanism": False,
                "volume_imbalance_kwh": 0.0,
            },
        }

    bid_alloc = _allocate_volume_by_merit(sorted_bids, q_star, tie_breaking)
    ask_alloc = _allocate_volume_by_merit(sorted_asks, q_star, tie_breaking)

    # Active cleared orders in merit order
    active_bids = [
        (o, bid_alloc[o.order_id]) for o in sorted_bids if bid_alloc[o.order_id] > 0.0
    ]
    active_asks = [
        (o, ask_alloc[o.order_id]) for o in sorted_asks if ask_alloc[o.order_id] > 0.0
    ]

    bi = 0
    ai = 0
    rem_b = active_bids[0][1] if active_bids else 0.0
    rem_a = active_asks[0][1] if active_asks else 0.0
    err_b = err_a = 0.0

    matched_pairs: list[dict[str, Any]] = []
    bid_payments_map: dict[str, list[float]] = {o.order_id: [] for o in bids}
    bid_surplus_map: dict[str, list[float]] = {o.order_id: [] for o in bids}
    bid_qty_map: dict[str, list[float]] = {o.order_id: [] for o in bids}
    ask_revenues_map: dict[str, list[float]] = {o.order_id: [] for o in asks}
    ask_surplus_map: dict[str, list[float]] = {o.order_id: [] for o in asks}
    ask_qty_map: dict[str, list[float]] = {o.order_id: [] for o in asks}

    spread_chunks: list[float] = []
    pair_qty_chunks: list[float] = []
    ir_ok = True

    while bi < len(active_bids) and ai < len(active_asks):
        b_ord = active_bids[bi][0]
        a_ord = active_asks[ai][0]
        dq = rem_b if rem_b <= rem_a else rem_a
        if settlement_rule == "bilateral_k":
            pair_price = (1.0 - k_factor) * a_ord.price + k_factor * b_ord.price
            buy_p = pair_price
            sell_p = pair_price
        else:
            buy_p = b_ord.price
            sell_p = a_ord.price

        if buy_p > b_ord.price + _FEAS_TOL or sell_p < a_ord.price - _FEAS_TOL:
            ir_ok = False

        spread_unit = b_ord.price - a_ord.price
        spread_eur = dq * spread_unit
        b_pay = dq * buy_p
        s_rev = dq * sell_p
        b_surp = dq * (b_ord.price - buy_p)
        s_surp = dq * (sell_p - a_ord.price)
        plat_surp = b_pay - s_rev

        matched_pairs.append(
            {
                "buy_order_id": b_ord.order_id,
                "sell_order_id": a_ord.order_id,
                "buyer_id": b_ord.agent_id,
                "seller_id": a_ord.agent_id,
                "quantity_kwh": dq,
                "bid_price_eur_per_kwh": b_ord.price,
                "ask_price_eur_per_kwh": a_ord.price,
                "buyer_price_eur_per_kwh": buy_p,
                "seller_price_eur_per_kwh": sell_p,
                "spread_eur_per_kwh": spread_unit,
                "spread_eur": spread_eur,
                "buyer_surplus_eur": b_surp,
                "seller_surplus_eur": s_surp,
                "platform_surplus_eur": plat_surp,
                "pair_welfare_eur": spread_eur,
            }
        )
        bid_payments_map[b_ord.order_id].append(b_pay)
        bid_surplus_map[b_ord.order_id].append(b_surp)
        bid_qty_map[b_ord.order_id].append(dq)
        ask_revenues_map[a_ord.order_id].append(s_rev)
        ask_surplus_map[a_ord.order_id].append(s_surp)
        ask_qty_map[a_ord.order_id].append(dq)
        spread_chunks.append(spread_eur)
        pair_qty_chunks.append(dq)

        # Compensate repeated subtraction when one order spans many small fills.
        if dq < rem_b:
            delta_b = dq - err_b
            next_b = rem_b - delta_b
            err_b = (rem_b - next_b) - delta_b
            rem_b = next_b
        else:
            rem_b = 0.0
        if dq < rem_a:
            delta_a = dq - err_a
            next_a = rem_a - delta_a
            err_a = (rem_a - next_a) - delta_a
            rem_a = next_a
        else:
            rem_a = 0.0
        if rem_b <= 0.0:
            bi += 1
            rem_b = active_bids[bi][1] if bi < len(active_bids) else 0.0
            err_b = 0.0
        if rem_a <= 0.0:
            ai += 1
            rem_a = active_asks[ai][1] if ai < len(active_asks) else 0.0
            err_a = 0.0

    cleared_bids: list[dict[str, Any]] = []
    all_buy_qtys: list[float] = []
    all_buy_pays: list[float] = []
    all_buy_surps: list[float] = []
    for o in bids:
        q = math.fsum(bid_qty_map[o.order_id])
        pay = math.fsum(bid_payments_map[o.order_id])
        surp = math.fsum(bid_surplus_map[o.order_id])
        all_buy_qtys.append(q)
        all_buy_pays.append(pay)
        all_buy_surps.append(surp)
        cleared_bids.append(
            {
                "order_id": o.order_id,
                "agent_id": o.agent_id,
                "bid_price_eur_per_kwh": o.price,
                "requested_kwh": o.quantity,
                "cleared_kwh": q,
                "effective_price_eur_per_kwh": (pay / q) if q > 0.0 else None,
                "payment_eur": pay,
                "surplus_eur": surp,
            }
        )

    cleared_asks: list[dict[str, Any]] = []
    all_sell_qtys: list[float] = []
    all_sell_revs: list[float] = []
    all_sell_surps: list[float] = []
    for o in asks:
        q = math.fsum(ask_qty_map[o.order_id])
        rev = math.fsum(ask_revenues_map[o.order_id])
        surp = math.fsum(ask_surplus_map[o.order_id])
        all_sell_qtys.append(q)
        all_sell_revs.append(rev)
        all_sell_surps.append(surp)
        cleared_asks.append(
            {
                "order_id": o.order_id,
                "agent_id": o.agent_id,
                "ask_price_eur_per_kwh": o.price,
                "offered_kwh": o.quantity,
                "cleared_kwh": q,
                "effective_price_eur_per_kwh": (rev / q) if q > 0.0 else None,
                "revenue_eur": rev,
                "surplus_eur": surp,
            }
        )

    cleared_buy = math.fsum(all_buy_qtys)
    cleared_sell = math.fsum(all_sell_qtys)
    imbalance = abs(cleared_buy - cleared_sell)
    total_pay = math.fsum(all_buy_pays)
    total_rev = math.fsum(all_sell_revs)
    platform_surplus = total_pay - total_rev
    if abs(platform_surplus) <= _TOL:
        platform_surplus = 0.0
    buyer_surplus = math.fsum(all_buy_surps)
    seller_surplus = math.fsum(all_sell_surps)
    total_spread = math.fsum(spread_chunks)
    social_welfare = math.fsum([buyer_surplus, seller_surplus, platform_surplus])

    return {
        "mechanism": "pay_as_bid",
        "settlement_rule": settlement_rule,
        "k_factor": k_factor,
        "tie_breaking": tie_breaking,
        "cleared_volume_kwh": math.fsum(pair_qty_chunks),
        "cleared_buy_kwh": cleared_buy,
        "cleared_sell_kwh": cleared_sell,
        "volume_weighted_buy_price_eur_per_kwh": (
            total_pay / cleared_buy if cleared_buy > 0.0 else None
        ),
        "volume_weighted_sell_price_eur_per_kwh": (
            total_rev / cleared_sell if cleared_sell > 0.0 else None
        ),
        "total_bid_ask_spread_eur": total_spread,
        "buyer_surplus_eur": buyer_surplus,
        "seller_surplus_eur": seller_surplus,
        "platform_budget_surplus_eur": platform_surplus,
        "social_welfare_eur": social_welfare,
        "matched_pairs": matched_pairs,
        "cleared_bids": cleared_bids,
        "cleared_asks": cleared_asks,
        "invariants": {
            "volume_balanced": imbalance <= _FEAS_TOL,
            "individually_rational": ir_ok,
            "weakly_budget_balanced": platform_surplus >= -_FEAS_TOL,
            "zero_budget_deficit": platform_surplus >= -_FEAS_TOL,
            "dsic_mechanism": False,
            "volume_imbalance_kwh": imbalance,
        },
    }


def clear_pay_as_bid_double_auction(params: Mapping[str, Any]) -> dict[str, Any]:
    """Clear a Pay-as-Bid (discriminatory) double auction with matched pairs.

    Args:
        params: Mapping containing ``bids``, ``asks``, optional ``settlement_rule``
            (``"bilateral_k"`` default or ``"bid_ask_spread"``), ``k_factor``
            (default 0.5), and ``tie_breaking`` (default ``"pro_rata"``).

    Returns:
        Clearing result dictionary with ``matched_pairs``, volume-weighted prices,
        spread, buyer/seller/platform surplus, social welfare, and invariants.
    """
    m = _require_mapping(params, "params")
    bids = _parse_orders(m.get("bids", ()), "bids")
    asks = _parse_orders(m.get("asks", ()), "asks")
    k_factor = _require_k_factor(m.get("k_factor", 0.5))
    tie_breaking = _require_tie_breaking(m.get("tie_breaking", "pro_rata"))
    settlement_rule = _require_pab_settlement_rule(
        m.get("settlement_rule", "bilateral_k")
    )
    return _clear_pay_as_bid_core(bids, asks, k_factor, tie_breaking, settlement_rule)


# ---------------------------------------------------------------------------
# 1C. McAfee (1992) DSIC Double Auction
# ---------------------------------------------------------------------------


def _clear_mcafee_core(
    bids: Sequence[_Order],
    asks: Sequence[_Order],
) -> dict[str, Any]:
    """Exact McAfee (1992) DSIC, IR, WBB double auction.

    Handles both homogeneous unit/equal-lot orders (reducing identically to
    McAfee 1992) and heterogeneous divisible orders while preserving exact
    Dominant-Strategy Incentive Compatibility (DSIC), Individual Rationality (IR),
    and Weak Budget Balance (WBB):

    - Sort bids descending by (price, -priority_tie) using bid-independent
      deterministic tie-breaking ``(priority, order_id)``.
    - Find Walrasian crossing volume Q* and marginal cleared indices (kb, ks).
    - If BOTH marginal orders kb and ks clear 100% of their quantities AND
      both out-of-the-money next orders (kb+1, ks+1) exist AND
      ``p_0 = (b_{kb+1} + a_{ks+1}) / 2`` satisfies ``a_{ks} <= p_0 <= b_{kb}``:
        clear orders 0..kb and 0..ks at uniform price ``p_0`` (zero trade
        reduction, 100% Walrasian efficiency, zero platform budget surplus).
    - Otherwise (McAfee trade-reduction rule):
        exclude marginal orders kb and ks; set ``p_b = b_{kb}`` and ``p_s = a_{ks}``.
        Clear strictly in-the-money orders 0..(kb-1) and 0..(ks-1) with balanced
        volume ``Q_tr = min(Q_B^-, Q_S^-)`` (pro-rata scaling independent of own
        bid price if quantities are asymmetric). Platform collects non-negative
        budget surplus ``Q_tr * (p_b - p_s) >= 0``.
    """
    sorted_bids = _sort_bids(bids)
    sorted_asks = _sort_asks(asks)

    _, _, _, _, _, walrasian_welfare = _walrasian_crossing(sorted_bids, sorted_asks)

    def _zero_result(
        *,
        trade_reduced: bool,
        p0_val: float | None,
    ) -> dict[str, Any]:
        eff = 1.0 if walrasian_welfare <= _TOL else 0.0
        return {
            "mechanism": "mcafee",
            "trade_reduced": trade_reduced,
            "p0_eur_per_kwh": p0_val,
            "buyer_price_eur_per_kwh": None,
            "seller_price_eur_per_kwh": None,
            "cleared_volume_kwh": 0.0,
            "cleared_buy_kwh": 0.0,
            "cleared_sell_kwh": 0.0,
            "buyer_surplus_eur": 0.0,
            "seller_surplus_eur": 0.0,
            "platform_budget_surplus_eur": 0.0,
            "social_welfare_eur": 0.0,
            "walrasian_welfare_eur": walrasian_welfare,
            "efficiency_ratio": eff,
            "cleared_bids": [
                {
                    "order_id": o.order_id,
                    "agent_id": o.agent_id,
                    "bid_price_eur_per_kwh": o.price,
                    "requested_kwh": o.quantity,
                    "cleared_kwh": 0.0,
                    "clearing_price_eur_per_kwh": None,
                    "payment_eur": 0.0,
                    "surplus_eur": 0.0,
                }
                for o in bids
            ],
            "cleared_asks": [
                {
                    "order_id": o.order_id,
                    "agent_id": o.agent_id,
                    "ask_price_eur_per_kwh": o.price,
                    "offered_kwh": o.quantity,
                    "cleared_kwh": 0.0,
                    "clearing_price_eur_per_kwh": None,
                    "revenue_eur": 0.0,
                    "surplus_eur": 0.0,
                }
                for o in asks
            ],
            "invariants": {
                "volume_balanced": True,
                "individually_rational": True,
                "weakly_budget_balanced": True,
                "zero_budget_deficit": True,
                "dsic_mechanism": True,
                "volume_imbalance_kwh": 0.0,
            },
        }

    if (
        not sorted_bids
        or not sorted_asks
        or sorted_bids[0].price < sorted_asks[0].price
    ):
        return _zero_result(trade_reduced=False, p0_val=None)

    # Order-by-order Walrasian matching to locate exact marginal indices (kb, ks)
    bi = 0
    ai = 0
    rem_b = sorted_bids[0].quantity
    rem_a = sorted_asks[0].quantity
    b_clr = [0.0] * len(sorted_bids)
    a_clr = [0.0] * len(sorted_asks)
    matched: list[float] = []

    while (
        bi < len(sorted_bids)
        and ai < len(sorted_asks)
        and sorted_bids[bi].price >= sorted_asks[ai].price
    ):
        dq = rem_b if rem_b <= rem_a else rem_a
        b_clr[bi] += dq
        a_clr[ai] += dq
        matched.append(dq)
        rem_b -= dq
        rem_a -= dq
        if rem_b <= _TOL:
            bi += 1
            rem_b = sorted_bids[bi].quantity if bi < len(sorted_bids) else 0.0
        if rem_a <= _TOL:
            ai += 1
            rem_a = sorted_asks[ai].quantity if ai < len(sorted_asks) else 0.0

    q_walrasian = math.fsum(matched)
    if q_walrasian <= _TOL:
        return _zero_result(trade_reduced=False, p0_val=None)

    kb = -1
    for i in range(len(sorted_bids)):
        if b_clr[i] > _TOL:
            kb = i
    ks = -1
    for j in range(len(sorted_asks)):
        if a_clr[j] > _TOL:
            ks = j

    b_full = abs(b_clr[kb] - sorted_bids[kb].quantity) <= _TOL
    a_full = abs(a_clr[ks] - sorted_asks[ks].quantity) <= _TOL

    p0_val: float | None = None
    if kb + 1 < len(sorted_bids) and ks + 1 < len(sorted_asks):
        p0_val = 0.5 * (sorted_bids[kb + 1].price + sorted_asks[ks + 1].price)

    bid_alloc: dict[str, float] = {o.order_id: 0.0 for o in bids}
    ask_alloc: dict[str, float] = {o.order_id: 0.0 for o in asks}

    if (
        b_full
        and a_full
        and p0_val is not None
        and sorted_asks[ks].price <= p0_val <= sorted_bids[kb].price
        # Per-order fill tolerance can hide drift summed over many orders.
        and abs(
            math.fsum(sorted_bids[i].quantity for i in range(kb + 1))
            - math.fsum(sorted_asks[j].quantity for j in range(ks + 1))
        )
        <= _TOL
    ):
        trade_reduced = False
        buyer_price = p0_val
        seller_price = p0_val
        for i in range(kb + 1):
            bid_alloc[sorted_bids[i].order_id] = sorted_bids[i].quantity
        for j in range(ks + 1):
            ask_alloc[sorted_asks[j].order_id] = sorted_asks[j].quantity
    else:
        trade_reduced = True
        buyer_price = sorted_bids[kb].price
        seller_price = sorted_asks[ks].price
        qb_rem = math.fsum(sorted_bids[i].quantity for i in range(kb))
        qs_rem = math.fsum(sorted_asks[j].quantity for j in range(ks))
        q_tr = qb_rem if qb_rem <= qs_rem else qs_rem
        if q_tr <= _TOL:
            return _zero_result(trade_reduced=True, p0_val=p0_val)
        rb_scale = q_tr / qb_rem
        rs_scale = q_tr / qs_rem
        for i in range(kb):
            bid_alloc[sorted_bids[i].order_id] = sorted_bids[i].quantity * rb_scale
        for j in range(ks):
            ask_alloc[sorted_asks[j].order_id] = sorted_asks[j].quantity * rs_scale

    cleared_bids: list[dict[str, Any]] = []
    buy_qtys: list[float] = []
    buy_pays: list[float] = []
    buy_surps: list[float] = []
    ir_ok = True

    for o in bids:
        q = bid_alloc[o.order_id]
        pay = q * buyer_price
        surp = q * (o.price - buyer_price)
        if q > _TOL and buyer_price > o.price + _FEAS_TOL:
            ir_ok = False
        buy_qtys.append(q)
        buy_pays.append(pay)
        buy_surps.append(surp)
        cleared_bids.append(
            {
                "order_id": o.order_id,
                "agent_id": o.agent_id,
                "bid_price_eur_per_kwh": o.price,
                "requested_kwh": o.quantity,
                "cleared_kwh": q,
                "clearing_price_eur_per_kwh": buyer_price if q > _TOL else None,
                "payment_eur": pay,
                "surplus_eur": surp,
            }
        )

    cleared_asks: list[dict[str, Any]] = []
    sell_qtys: list[float] = []
    sell_revs: list[float] = []
    sell_surps: list[float] = []

    for o in asks:
        q = ask_alloc[o.order_id]
        rev = q * seller_price
        surp = q * (seller_price - o.price)
        if q > _TOL and seller_price < o.price - _FEAS_TOL:
            ir_ok = False
        sell_qtys.append(q)
        sell_revs.append(rev)
        sell_surps.append(surp)
        cleared_asks.append(
            {
                "order_id": o.order_id,
                "agent_id": o.agent_id,
                "ask_price_eur_per_kwh": o.price,
                "offered_kwh": o.quantity,
                "cleared_kwh": q,
                "clearing_price_eur_per_kwh": seller_price if q > _TOL else None,
                "revenue_eur": rev,
                "surplus_eur": surp,
            }
        )

    cleared_buy = math.fsum(buy_qtys)
    cleared_sell = math.fsum(sell_qtys)
    imbalance = abs(cleared_buy - cleared_sell)
    total_pay = math.fsum(buy_pays)
    total_rev = math.fsum(sell_revs)
    platform_surplus = total_pay - total_rev
    if abs(platform_surplus) <= _TOL:
        platform_surplus = 0.0
    buyer_surplus = math.fsum(buy_surps)
    seller_surplus = math.fsum(sell_surps)
    social_welfare = math.fsum([buyer_surplus, seller_surplus, platform_surplus])
    efficiency_ratio = (
        (social_welfare / walrasian_welfare) if walrasian_welfare > _TOL else 1.0
    )

    return {
        "mechanism": "mcafee",
        "trade_reduced": trade_reduced,
        "p0_eur_per_kwh": p0_val,
        "buyer_price_eur_per_kwh": buyer_price,
        "seller_price_eur_per_kwh": seller_price,
        "cleared_volume_kwh": cleared_buy,
        "cleared_buy_kwh": cleared_buy,
        "cleared_sell_kwh": cleared_sell,
        "buyer_surplus_eur": buyer_surplus,
        "seller_surplus_eur": seller_surplus,
        "platform_budget_surplus_eur": platform_surplus,
        "social_welfare_eur": social_welfare,
        "walrasian_welfare_eur": walrasian_welfare,
        "efficiency_ratio": efficiency_ratio,
        "cleared_bids": cleared_bids,
        "cleared_asks": cleared_asks,
        "invariants": {
            "volume_balanced": imbalance <= _FEAS_TOL,
            "individually_rational": ir_ok,
            "weakly_budget_balanced": platform_surplus >= -_FEAS_TOL,
            "zero_budget_deficit": platform_surplus >= -_FEAS_TOL,
            "dsic_mechanism": True,
            "volume_imbalance_kwh": imbalance,
        },
    }


def clear_mcafee_double_auction(params: Mapping[str, Any]) -> dict[str, Any]:
    """Clear a McAfee (1992) DSIC, IR, and Weakly Budget-Balanced double auction.

    Args:
        params: Mapping containing ``bids`` and ``asks``.

    Returns:
        Clearing result dictionary with ``trade_reduced``, ``p0_eur_per_kwh``,
        ``buyer_price_eur_per_kwh``, ``seller_price_eur_per_kwh``,
        ``platform_budget_surplus_eur``, ``walrasian_welfare_eur``,
        ``efficiency_ratio``, per-order allocations, and invariant audit flags.
    """
    m = _require_mapping(params, "params")
    bids = _parse_orders(m.get("bids", ()), "bids")
    asks = _parse_orders(m.get("asks", ()), "asks")
    return _clear_mcafee_core(bids, asks)


# ---------------------------------------------------------------------------
# 2. Pure Stdlib Bounded-Variable Revised Simplex LP Solver & PTDF LMP Market
# ---------------------------------------------------------------------------


def _solve_bounded_simplex(
    cols: list[list[float]],
    costs: list[float],
    lowers: list[float],
    uppers: list[float],
    rhs: list[float],
    basis: list[int],
    states: list[int],
    x_vals: list[float],
    n_structural: int,
) -> tuple[list[float], list[float], list[int], list[int]]:
    """Solve min c^T x s.t. A x = rhs, lowers <= x <= uppers from a feasible basis.

    Uses Bounded-Variable Revised Simplex with explicit B^{-1} updates, periodic
    Gauss-Jordan refactorization for numerical precision, and Bland's anti-cycling
    rule after consecutive degenerate pivots.

    Returns:
        (x_vals, duals_y, basis, states)
    """
    m = len(rhs)
    n_total = len(cols)

    def _refactor_basis() -> list[list[float]]:
        b_mat = [[cols[basis[c]][r] for c in range(m)] for r in range(m)]
        b_inv = _invert_matrix(b_mat)
        # Recompute exact basic primal values: x_B = B^{-1} (rhs - sum_{j nonbasic} A_j x_j)
        eff_rhs: list[float] = []
        for r in range(m):
            terms = [rhs[r]]
            for j in range(n_total):
                if states[j] != _STATE_BASIC and x_vals[j] != 0.0:
                    a_rj = cols[j][r]
                    if a_rj != 0.0:
                        terms.append(-a_rj * x_vals[j])
            eff_rhs.append(math.fsum(terms))
        for r in range(m):
            val = math.fsum(b_inv[r][k] * eff_rhs[k] for k in range(m))
            v = basis[r]
            if val < lowers[v] and lowers[v] - val <= 1e-10:
                val = lowers[v]
            elif val > uppers[v] and val - uppers[v] <= 1e-10:
                val = uppers[v]
            x_vals[v] = val
        return b_inv

    b_inv = _refactor_basis()
    pivots_since_refactor = 0
    degenerate_streak = 0

    for _ in range(_MAX_SIMPLEX_ITERS):
        # Compute duals y^T = c_B^T B^{-1}
        c_b = [costs[basis[r]] for r in range(m)]
        duals = [math.fsum(c_b[r] * b_inv[r][k] for r in range(m)) for k in range(m)]

        use_bland = degenerate_streak >= _BLAND_DEGENERATE_STREAK

        # Pricing: select entering nonbasic variable
        enter_idx = -1
        enter_dir = 0
        best_violation = _DUAL_TOL

        for j in range(n_total):
            st = states[j]
            if st == _STATE_BASIC or st == _STATE_FIXED:
                continue
            col_j = cols[j]
            rc = costs[j] - math.fsum(duals[k] * col_j[k] for k in range(m))
            if st == _STATE_LOWER and rc < -_DUAL_TOL:
                if use_bland:
                    enter_idx = j
                    enter_dir = 1
                    break
                if -rc > best_violation:
                    best_violation = -rc
                    enter_idx = j
                    enter_dir = 1
            elif st == _STATE_UPPER and rc > _DUAL_TOL:
                if use_bland:
                    enter_idx = j
                    enter_dir = -1
                    break
                if rc > best_violation:
                    best_violation = rc
                    enter_idx = j
                    enter_dir = -1

        if enter_idx < 0:
            # Verify optimality after a fresh refactor if pivots accumulated
            if pivots_since_refactor > 0:
                b_inv = _refactor_basis()
                pivots_since_refactor = 0
                c_b = [costs[basis[r]] for r in range(m)]
                duals = [
                    math.fsum(c_b[r] * b_inv[r][k] for r in range(m)) for k in range(m)
                ]
                still_optimal = True
                for j in range(n_total):
                    st = states[j]
                    if st == _STATE_BASIC or st == _STATE_FIXED:
                        continue
                    col_j = cols[j]
                    rc = costs[j] - math.fsum(duals[k] * col_j[k] for k in range(m))
                    if (st == _STATE_LOWER and rc < -_DUAL_TOL) or (
                        st == _STATE_UPPER and rc > _DUAL_TOL
                    ):
                        still_optimal = False
                        break
                if still_optimal:
                    return x_vals, duals, basis, states
                continue
            return x_vals, duals, basis, states

        # Compute pivot column d = B^{-1} A_e
        col_e = cols[enter_idx]
        d_col = [math.fsum(b_inv[r][k] * col_e[k] for k in range(m)) for r in range(m)]

        # Bounded-variable ratio test: x_{B_r}(theta) = x_{B_r} - (enter_dir * d_r) * theta
        theta_max = uppers[enter_idx] - lowers[enter_idx]
        best_theta = theta_max
        leave_row = -1
        leave_state = _STATE_FIXED
        best_leave_key: tuple[int, float] = (1, 0.0)

        for r in range(m):
            delta = enter_dir * d_col[r]
            if abs(delta) <= _PIVOT_TOL:
                continue
            v = basis[r]
            if delta > 0.0:
                bound = lowers[v]
                if not math.isfinite(bound):
                    continue
                step = (x_vals[v] - bound) / delta
                cand_state = _STATE_FIXED if uppers[v] == lowers[v] else _STATE_LOWER
            else:
                bound = uppers[v]
                if not math.isfinite(bound):
                    continue
                step = (bound - x_vals[v]) / (-delta)
                cand_state = _STATE_FIXED if uppers[v] == lowers[v] else _STATE_UPPER

            if step < 0.0:
                step = 0.0

            if step < best_theta or (step == best_theta and leave_row < 0):
                best_theta = step
                leave_row = r
                leave_state = cand_state
                is_art = 0 if v >= n_structural else 1
                best_leave_key = (is_art, -abs(delta))
            elif leave_row >= 0 and step == best_theta:
                if use_bland:
                    if v < basis[leave_row]:
                        leave_row = r
                        leave_state = cand_state
                else:
                    is_art = 0 if v >= n_structural else 1
                    cand_key = (is_art, -abs(delta))
                    if cand_key < best_leave_key:
                        leave_row = r
                        leave_state = cand_state
                        best_leave_key = cand_key

        if not math.isfinite(best_theta):
            raise ValueError("Linear program is unbounded")

        # Update basic variable values
        for r in range(m):
            v = basis[r]
            x_vals[v] -= (enter_dir * d_col[r]) * best_theta

        if leave_row < 0:
            # Entering variable flips to its opposite bound; basis unchanged
            if enter_dir == 1:
                x_vals[enter_idx] = uppers[enter_idx]
                states[enter_idx] = _STATE_UPPER
            else:
                x_vals[enter_idx] = lowers[enter_idx]
                states[enter_idx] = _STATE_LOWER
            degenerate_streak = 0
            continue

        # Standard basis exchange: enter_idx replaces basis[leave_row]
        leave_var = basis[leave_row]
        if enter_dir == 1:
            x_vals[enter_idx] = lowers[enter_idx] + best_theta
        else:
            x_vals[enter_idx] = uppers[enter_idx] - best_theta

        if leave_state == _STATE_UPPER:
            x_vals[leave_var] = uppers[leave_var]
        else:
            x_vals[leave_var] = lowers[leave_var]

        basis[leave_row] = enter_idx
        states[enter_idx] = _STATE_BASIC
        states[leave_var] = leave_state

        if best_theta <= _TOL:
            degenerate_streak += 1
        else:
            degenerate_streak = 0

        pivots_since_refactor += 1
        pivot_elem = d_col[leave_row]
        if pivots_since_refactor >= _REFACTOR_INTERVAL or abs(pivot_elem) < 1e-6:
            b_inv = _refactor_basis()
            pivots_since_refactor = 0
        else:
            inv_p = 1.0 / pivot_elem
            piv_row = [val * inv_p for val in b_inv[leave_row]]
            b_inv[leave_row] = piv_row
            for r in range(m):
                if r == leave_row:
                    continue
                factor = d_col[r]
                if factor == 0.0:
                    continue
                row_r = b_inv[r]
                for k in range(m):
                    row_r[k] -= factor * piv_row[k]

    raise ValueError("Simplex solver exceeded maximum iterations without converging")


def _require_feasible_zero_flow(network: _PreparedNetwork) -> None:
    for line_id, min_flow, max_flow in zip(
        network.line_ids, network.min_flows, network.max_flows, strict=True
    ):
        if min_flow > _FEAS_TOL or max_flow < -_FEAS_TOL:
            raise ValueError(
                "Network-constrained market clearing LP is infeasible: "
                f"line {line_id!r} bounds exclude zero flow with empty bids or asks"
            )


def _clear_ptdf_lmp_core(
    bids: Sequence[_Order],
    asks: Sequence[_Order],
    network: _PreparedNetwork,
) -> dict[str, Any]:
    """Solve exact PTDF network-constrained P2P clearing via pure stdlib LP."""
    n_buses = len(network.buses)
    n_lines = len(network.line_ids)
    n_bids = len(bids)
    n_asks = len(asks)

    # Validate order bus references against network
    bid_bus_idx: list[int] = []
    for o in bids:
        if o.bus_id is None or o.bus_id not in network.bus_index:
            raise ValueError(
                f"Bid {o.order_id!r} references unknown bus_id {o.bus_id!r}"
            )
        bid_bus_idx.append(network.bus_index[o.bus_id])

    ask_bus_idx: list[int] = []
    for o in asks:
        if o.bus_id is None or o.bus_id not in network.bus_index:
            raise ValueError(
                f"Ask {o.order_id!r} references unknown bus_id {o.bus_id!r}"
            )
        ask_bus_idx.append(network.bus_index[o.bus_id])

    # Handle empty market side cleanly (verify zero flow is feasible!)
    if n_bids == 0 or n_asks == 0:
        _require_feasible_zero_flow(network)
        return {
            "mechanism": "ptdf_lmp",
            "cleared_volume_kwh": 0.0,
            "cleared_buy_kwh": 0.0,
            "cleared_sell_kwh": 0.0,
            "lambda_eur_per_kwh": 0.0,
            "nodal_lmp_eur_per_kwh": {b: 0.0 for b in network.buses},
            "buyer_surplus_eur": 0.0,
            "seller_surplus_eur": 0.0,
            "congestion_rent_eur": 0.0,
            "platform_budget_surplus_eur": 0.0,
            "social_welfare_eur": 0.0,
            "line_results": [
                {
                    "line_id": network.line_ids[l_idx],
                    "flow_kwh": 0.0,
                    "min_flow_kwh": network.min_flows[l_idx],
                    "max_flow_kwh": network.max_flows[l_idx],
                    "mu_pos_eur_per_kwh": 0.0,
                    "mu_neg_eur_per_kwh": 0.0,
                    "shadow_price_eur_per_kwh": 0.0,
                    "congested": False,
                }
                for l_idx in range(n_lines)
            ],
            "cleared_bids": [
                {
                    "order_id": o.order_id,
                    "agent_id": o.agent_id,
                    "bus_id": o.bus_id,
                    "bid_price_eur_per_kwh": o.price,
                    "requested_kwh": o.quantity,
                    "cleared_kwh": 0.0,
                    "lmp_eur_per_kwh": 0.0,
                    "payment_eur": 0.0,
                    "surplus_eur": 0.0,
                }
                for o in bids
            ],
            "cleared_asks": [
                {
                    "order_id": o.order_id,
                    "agent_id": o.agent_id,
                    "bus_id": o.bus_id,
                    "ask_price_eur_per_kwh": o.price,
                    "offered_kwh": o.quantity,
                    "cleared_kwh": 0.0,
                    "lmp_eur_per_kwh": 0.0,
                    "revenue_eur": 0.0,
                    "surplus_eur": 0.0,
                }
                for o in asks
            ],
            "invariants": {
                "volume_balanced": True,
                "individually_rational": True,
                "weakly_budget_balanced": True,
                "zero_budget_deficit": True,
                "zero_thermal_violations": True,
                "kkt_optimal": True,
                "dsic_mechanism": False,
                "volume_imbalance_kwh": 0.0,
                "max_thermal_violation_kwh": 0.0,
                "max_kkt_dual_residual": 0.0,
                "max_complementarity_error": 0.0,
                "strong_duality_gap_eur": 0.0,
                "congestion_rent_identity_gap_eur": 0.0,
            },
        }

    # Build bounded-variable LP:
    # Rows: 0 = power balance (sum q_i - sum s_j = 0)
    #       1..L = line flow balance (sum H_{l,n(j)} s_j - sum H_{l,n(i)} q_i - f_l = 0)
    # Structural vars: q_0..q_{nb-1}, s_0..s_{ns-1}, f_0..f_{L-1}
    m = 1 + n_lines
    cols: list[list[float]] = []
    costs: list[float] = []
    lowers: list[float] = []
    uppers: list[float] = []
    states: list[int] = []
    x_vals: list[float] = []

    for i, o in enumerate(bids):
        b_idx = bid_bus_idx[i]
        col = [1.0] + [-network.ptdf[l_idx][b_idx] for l_idx in range(n_lines)]
        cols.append(col)
        costs.append(-o.price)
        lowers.append(0.0)
        uppers.append(o.quantity)
        states.append(_STATE_LOWER)
        x_vals.append(0.0)

    for j, o in enumerate(asks):
        b_idx = ask_bus_idx[j]
        col = [-1.0] + [network.ptdf[l_idx][b_idx] for l_idx in range(n_lines)]
        cols.append(col)
        costs.append(o.price)
        lowers.append(0.0)
        uppers.append(o.quantity)
        states.append(_STATE_LOWER)
        x_vals.append(0.0)

    line_var_offset = n_bids + n_asks
    for l_idx in range(n_lines):
        col = [0.0] * m
        col[1 + l_idx] = -1.0
        cols.append(col)
        costs.append(0.0)
        min_f = network.min_flows[l_idx]
        max_f = network.max_flows[l_idx]
        lowers.append(min_f)
        uppers.append(max_f)
        states.append(_STATE_LOWER)
        x_vals.append(0.0)

    n_structural = len(cols)
    rhs = [0.0] * m
    basis: list[int] = [-1] * m

    # Construct initial feasible basis (with artificials where 0 not in [min_f, max_f])
    art_indices: list[int] = []
    need_phase1 = False

    # Row 0: artificial z_0 at value 0.0
    z0_idx = len(cols)
    z0_col = [0.0] * m
    z0_col[0] = 1.0
    cols.append(z0_col)
    costs.append(0.0)
    lowers.append(0.0)
    uppers.append(0.0)
    states.append(_STATE_BASIC)
    x_vals.append(0.0)
    basis[0] = z0_idx
    art_indices.append(z0_idx)

    for l_idx in range(n_lines):
        f_var = line_var_offset + l_idx
        min_f = network.min_flows[l_idx]
        max_f = network.max_flows[l_idx]
        if min_f <= 0.0 <= max_f:
            basis[1 + l_idx] = f_var
            states[f_var] = _STATE_BASIC
            x_vals[f_var] = 0.0
        else:
            need_phase1 = True
            if min_f > 0.0:
                f_init = min_f
                states[f_var] = _STATE_FIXED if min_f == max_f else _STATE_LOWER
                art_sign = 1.0  # -f_init + (+1)*z = 0 => z = +f_init > 0
                z_init = f_init
            else:
                f_init = max_f
                states[f_var] = _STATE_FIXED if min_f == max_f else _STATE_UPPER
                art_sign = -1.0  # -f_init + (-1)*z = 0 => z = -f_init > 0
                z_init = -f_init
            x_vals[f_var] = f_init
            z_idx = len(cols)
            z_col = [0.0] * m
            z_col[1 + l_idx] = art_sign
            cols.append(z_col)
            costs.append(0.0)
            lowers.append(0.0)
            uppers.append(math.inf)
            states.append(_STATE_BASIC)
            x_vals.append(z_init)
            basis[1 + l_idx] = z_idx
            art_indices.append(z_idx)

    if need_phase1:
        # Phase-I: minimize sum of non-zero artificials
        p1_costs = [0.0] * len(cols)
        for z_idx in art_indices:
            if z_idx != z0_idx:
                p1_costs[z_idx] = 1.0
        x_vals, _, basis, states = _solve_bounded_simplex(
            cols,
            p1_costs,
            lowers,
            uppers,
            rhs,
            basis,
            states,
            x_vals,
            n_structural,
        )
        p1_obj = math.fsum(x_vals[z_idx] for z_idx in art_indices)
        if p1_obj > _FEAS_TOL:
            raise ValueError(
                "Network-constrained market clearing LP is infeasible "
                f"(Phase-I residual={p1_obj:.3e})"
            )
        # Lock all artificials at 0.0 for Phase-II
        for z_idx in art_indices:
            lowers[z_idx] = 0.0
            uppers[z_idx] = 0.0
            x_vals[z_idx] = 0.0
            if states[z_idx] != _STATE_BASIC:
                states[z_idx] = _STATE_FIXED

    # Phase-II: minimize original welfare objective (-sum b_i q_i + sum a_j s_j)
    x_vals, duals, basis, states = _solve_bounded_simplex(
        cols,
        costs,
        lowers,
        uppers,
        rhs,
        basis,
        states,
        x_vals,
        n_structural,
    )

    # Extract exact primal flows & duals
    # Dual mapping: y_0 = -lambda, y_{1+l} = -(mu_l^+ - mu_l^-)
    lam = -duals[0]
    mu_pos: list[float] = []
    mu_neg: list[float] = []
    for l_idx in range(n_lines):
        y_l = duals[1 + l_idx]
        if y_l < -_TOL:
            mu_pos.append(-y_l)
            mu_neg.append(0.0)
        elif y_l > _TOL:
            mu_pos.append(0.0)
            mu_neg.append(y_l)
        else:
            mu_pos.append(0.0)
            mu_neg.append(0.0)

    # Nodal LMP_n = lambda - sum_l (mu_l^+ - mu_l^-) * H_{l, n}
    nodal_lmp_vec: list[float] = []
    for b_idx in range(n_buses):
        cong_terms = [
            -(mu_pos[l_idx] - mu_neg[l_idx]) * network.ptdf[l_idx][b_idx]
            for l_idx in range(n_lines)
        ]
        nodal_lmp_vec.append(math.fsum([lam, *cong_terms]))

    nodal_lmp_map = {
        network.buses[b_idx]: nodal_lmp_vec[b_idx] for b_idx in range(n_buses)
    }

    # Assemble cleared bids & asks and check KKT / IR
    cleared_bids: list[dict[str, Any]] = []
    buy_qtys: list[float] = []
    buy_pays: list[float] = []
    buy_surps: list[float] = []
    ir_ok = True
    max_kkt_dual = 0.0

    for i, o in enumerate(bids):
        q = max(0.0, min(o.quantity, x_vals[i]))
        lmp = nodal_lmp_vec[bid_bus_idx[i]]
        pay = q * lmp
        surp = q * (o.price - lmp)
        if q > _FEAS_TOL and lmp > o.price + _FEAS_TOL:
            ir_ok = False
        # KKT dual feasibility on buyer i: rc = lmp - b_i
        rc = lmp - o.price
        if q == 0.0:
            max_kkt_dual = max(max_kkt_dual, max(0.0, -rc))
        elif q == o.quantity:
            max_kkt_dual = max(max_kkt_dual, max(0.0, rc))
        else:
            max_kkt_dual = max(max_kkt_dual, abs(rc))
        buy_qtys.append(q)
        buy_pays.append(pay)
        buy_surps.append(surp)
        cleared_bids.append(
            {
                "order_id": o.order_id,
                "agent_id": o.agent_id,
                "bus_id": o.bus_id,
                "bid_price_eur_per_kwh": o.price,
                "requested_kwh": o.quantity,
                "cleared_kwh": q,
                "lmp_eur_per_kwh": lmp,
                "payment_eur": pay,
                "surplus_eur": surp,
            }
        )

    cleared_asks: list[dict[str, Any]] = []
    sell_qtys: list[float] = []
    sell_revs: list[float] = []
    sell_surps: list[float] = []

    for j, o in enumerate(asks):
        s = max(0.0, min(o.quantity, x_vals[n_bids + j]))
        lmp = nodal_lmp_vec[ask_bus_idx[j]]
        rev = s * lmp
        surp = s * (lmp - o.price)
        if s > _FEAS_TOL and lmp < o.price - _FEAS_TOL:
            ir_ok = False
        # KKT dual feasibility on seller j: rc = a_j - lmp
        rc = o.price - lmp
        if s == 0.0:
            max_kkt_dual = max(max_kkt_dual, max(0.0, -rc))
        elif s == o.quantity:
            max_kkt_dual = max(max_kkt_dual, max(0.0, rc))
        else:
            max_kkt_dual = max(max_kkt_dual, abs(rc))
        sell_qtys.append(s)
        sell_revs.append(rev)
        sell_surps.append(surp)
        cleared_asks.append(
            {
                "order_id": o.order_id,
                "agent_id": o.agent_id,
                "bus_id": o.bus_id,
                "ask_price_eur_per_kwh": o.price,
                "offered_kwh": o.quantity,
                "cleared_kwh": s,
                "lmp_eur_per_kwh": lmp,
                "revenue_eur": rev,
                "surplus_eur": surp,
            }
        )

    # Recompute exact line flows directly from cleared injections: p_n = sum s - sum q
    nodal_inj_terms: list[list[float]] = [[] for _ in range(n_buses)]
    for i in range(n_bids):
        if buy_qtys[i] != 0.0:
            nodal_inj_terms[bid_bus_idx[i]].append(-buy_qtys[i])
    for j in range(n_asks):
        if sell_qtys[j] != 0.0:
            nodal_inj_terms[ask_bus_idx[j]].append(sell_qtys[j])
    nodal_inj = [math.fsum(terms) for terms in nodal_inj_terms]

    line_results: list[dict[str, Any]] = []
    max_thermal_viol = 0.0
    max_comp_err = 0.0
    dual_line_terms: list[float] = []

    for l_idx in range(n_lines):
        flow = math.fsum(
            network.ptdf[l_idx][b_idx] * nodal_inj[b_idx] for b_idx in range(n_buses)
        )
        if abs(flow) <= 1e-14:
            flow = 0.0
        min_f = network.min_flows[l_idx]
        max_f = network.max_flows[l_idx]
        viol = max(0.0, flow - max_f, min_f - flow)
        if viol > max_thermal_viol:
            max_thermal_viol = viol

        mp = mu_pos[l_idx]
        mn = mu_neg[l_idx]
        comp_p = mp * abs(max_f - flow)
        comp_n = mn * abs(flow - min_f)
        if comp_p > max_comp_err:
            max_comp_err = comp_p
        if comp_n > max_comp_err:
            max_comp_err = comp_n

        dual_line_terms.append(mp * max_f)
        dual_line_terms.append(-mn * min_f)

        congested = (
            (mp > _FEAS_TOL)
            or (mn > _FEAS_TOL)
            or (abs(flow - max_f) <= _FEAS_TOL and mp > 0.0)
            or (abs(flow - min_f) <= _FEAS_TOL and mn > 0.0)
        )
        line_results.append(
            {
                "line_id": network.line_ids[l_idx],
                "flow_kwh": flow,
                "min_flow_kwh": min_f,
                "max_flow_kwh": max_f,
                "mu_pos_eur_per_kwh": mp,
                "mu_neg_eur_per_kwh": mn,
                "shadow_price_eur_per_kwh": mp - mn,
                "congested": congested,
            }
        )

    cleared_buy = math.fsum(buy_qtys)
    cleared_sell = math.fsum(sell_qtys)
    imbalance = abs(cleared_buy - cleared_sell)
    total_pay = math.fsum(buy_pays)
    total_rev = math.fsum(sell_revs)
    congestion_rent = total_pay - total_rev
    if abs(congestion_rent) <= _TOL:
        congestion_rent = 0.0

    buyer_surplus = math.fsum(buy_surps)
    seller_surplus = math.fsum(sell_surps)
    social_welfare = math.fsum(
        [
            *(buy_qtys[i] * bids[i].price for i in range(n_bids)),
            *(-sell_qtys[j] * asks[j].price for j in range(n_asks)),
        ]
    )

    # Dual objective = sum_i Q_i * max(0, b_i - LMP_i) + sum_j S_j * max(0, LMP_j - a_j)
    #                  + sum_l (mu_l^+ F_l^max - mu_l^- F_l^min)
    dual_terms: list[float] = list(dual_line_terms)
    for i, o in enumerate(bids):
        gap = o.price - nodal_lmp_vec[bid_bus_idx[i]]
        if gap > 0.0:
            dual_terms.append(o.quantity * gap)
    for j, o in enumerate(asks):
        gap = nodal_lmp_vec[ask_bus_idx[j]] - o.price
        if gap > 0.0:
            dual_terms.append(o.quantity * gap)
    dual_obj = math.fsum(dual_terms)
    strong_duality_gap = abs(social_welfare - dual_obj)
    rent_from_duals = math.fsum(dual_line_terms)
    rent_identity_gap = abs(congestion_rent - rent_from_duals)

    kkt_optimal = (
        imbalance <= _FEAS_TOL
        and max_thermal_viol <= _FEAS_TOL
        and max_kkt_dual <= 1e-7
        and max_comp_err <= 1e-7
        and strong_duality_gap <= 1e-7
    )

    return {
        "mechanism": "ptdf_lmp",
        "cleared_volume_kwh": cleared_buy,
        "cleared_buy_kwh": cleared_buy,
        "cleared_sell_kwh": cleared_sell,
        "lambda_eur_per_kwh": lam,
        "nodal_lmp_eur_per_kwh": nodal_lmp_map,
        "buyer_surplus_eur": buyer_surplus,
        "seller_surplus_eur": seller_surplus,
        "congestion_rent_eur": congestion_rent,
        "platform_budget_surplus_eur": congestion_rent,
        "social_welfare_eur": social_welfare,
        "line_results": line_results,
        "cleared_bids": cleared_bids,
        "cleared_asks": cleared_asks,
        "invariants": {
            "volume_balanced": imbalance <= _FEAS_TOL,
            "individually_rational": ir_ok,
            "weakly_budget_balanced": congestion_rent >= -_FEAS_TOL,
            "zero_budget_deficit": congestion_rent >= -_FEAS_TOL,
            "zero_thermal_violations": max_thermal_viol <= _FEAS_TOL,
            "kkt_optimal": kkt_optimal,
            "dsic_mechanism": False,
            "volume_imbalance_kwh": imbalance,
            "max_thermal_violation_kwh": max_thermal_viol,
            "max_kkt_dual_residual": max_kkt_dual,
            "max_complementarity_error": max_comp_err,
            "strong_duality_gap_eur": strong_duality_gap,
            "congestion_rent_identity_gap_eur": rent_identity_gap,
        },
    }


def clear_ptdf_lmp_market(params: Mapping[str, Any]) -> dict[str, Any]:
    """Clear a PTDF network-constrained P2P energy market with nodal LMPs.

    Args:
        params: Mapping containing:
            - ``bids``: sequence of buy orders with ``bus_id``.
            - ``asks``: sequence of sell orders with ``bus_id``.
            - ``network``: mapping describing either a feeder topology
              (``buses``, ``lines`` with ``from_bus``, ``to_bus``, ``reactance_pu``
              or ``susceptance_pu``, thermal limits, optional ``slack_bus``) or an
              explicit ``ptdf_matrix`` with ``buses`` and ``lines``.
            - ``dt_hours`` (optional, default 1.0): interval duration in hours for
              converting ``limit_kw`` / ``min_flow_kw`` / ``max_flow_kw`` to kWh.

    Returns:
        Network-constrained clearing result with nodal LMPs, line flows and
        congestion shadow prices, congestion rent, welfare breakdown, and
        KKT optimality audit flags.
    """
    m = _require_mapping(params, "params")
    dt_hours = _require_positive_float(m.get("dt_hours", 1.0), "dt_hours")
    network_raw = _require_mapping(m.get("network"), "network")
    prepared = _prepare_network(network_raw, dt_hours=dt_hours)
    bids = _parse_orders(m.get("bids", ()), "bids", require_bus=True)
    asks = _parse_orders(m.get("asks", ()), "asks", require_bus=True)
    return _clear_ptdf_lmp_core(bids, asks, prepared)


# ---------------------------------------------------------------------------
# 3. Fairness Indices & Multi-Period Community Settlement
# ---------------------------------------------------------------------------


def _compute_fairness_core(values: Sequence[float]) -> dict[str, float]:
    scale = max((abs(v) for v in values), default=0.0)
    if scale == 0.0:
        return {"gini_index": 0.0, "jain_fairness_index": 1.0}

    n = len(values)
    normalized = [v / scale for v in values]
    total = math.fsum(normalized)
    sum_sq = math.fsum(v * v for v in normalized)
    jain = max(0.0, min(1.0, (total * total) / (n * sum_sq)))

    # Gini is defined on non-negative values; clip losses before normalizing.
    gini = 0.0
    positive_scale = max(values)
    if n > 1 and positive_scale > 0.0:
        ordered = sorted(v / positive_scale if v > 0.0 else 0.0 for v in values)
        weighted = math.fsum(
            (2 * (idx + 1) - n - 1) * val for idx, val in enumerate(ordered)
        )
        gini = max(0.0, min(1.0, weighted / (n * math.fsum(ordered))))

    return {"gini_index": gini, "jain_fairness_index": jain}


def compute_fairness_indices(params: Mapping[str, Any]) -> dict[str, float]:
    """Compute Gini inequality index and Jain's fairness index for a distribution.

    Args:
        params: Mapping containing ``values`` (sequence of finite floats).

    Returns:
        Dictionary with ``gini_index`` in [0, 1] and ``jain_fairness_index`` in [0, 1].
    """
    m = _require_mapping(params, "params")
    raw_values = m.get("values")
    if not isinstance(raw_values, Sequence) or isinstance(
        raw_values, (str, bytes, bytearray)
    ):
        raise ValueError("values must be a sequence of finite numbers")
    vals = [
        _require_finite_float(v, f"values[{idx}]") for idx, v in enumerate(raw_values)
    ]
    return _compute_fairness_core(vals)


@dataclass(frozen=True, slots=True)
class _ParsedAgentSeries:
    agent_id: str
    bus_id: str | None
    priority: int
    load: list[float]
    generation: list[float]
    bid_prices: list[float]
    ask_prices: list[float]


def simulate_p2p_community_market(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate a multi-period LEC P2P market vs retail grid-only baseline.

    Supports arbitrary horizons (including 8,760h hourly and 35,040-step 15-min
    MTU) across all four clearing mechanisms: ``"uniform"``, ``"pay_as_bid"``,
    ``"mcafee"``, and ``"ptdf_lmp"``.

    Args:
        params: Mapping containing:
            - ``agents``: non-empty sequence of agent dicts with ``agent_id``,
              ``load_kwh``, ``generation_kwh``, optional ``bus_id`` (required for
              ``ptdf_lmp``), optional ``bid_price_eur_per_kwh`` (defaults to
              retail tariff), optional ``ask_price_eur_per_kwh`` (defaults to
              feed-in tariff), optional ``priority``.
            - ``retail_price_eur_per_kwh``: scalar or length-T sequence.
            - ``feed_in_tariff_eur_per_kwh``: scalar or length-T sequence
              (must satisfy ``retail[t] >= fit[t]`` for all t).
            - ``mechanism`` (default ``"uniform"``).
            - ``k_factor`` (default 0.5).
            - ``tie_breaking`` (default ``"pro_rata"``).
            - ``settlement_rule`` (default ``"bilateral_k"`` for ``pay_as_bid``).
            - ``network`` (required when ``mechanism == "ptdf_lmp"``).
            - ``dt_hours`` (default 1.0).
            - ``include_period_results`` (default ``False``).

    Returns:
        Dictionary of baseline vs P2P energy/cost KPIs, bill savings (EUR & %),
        self-sufficiency & local trading share (%), Gini & Jain fairness indices,
        congestion rent & platform surplus, per-agent settlement summaries, and
        aggregated invariant audit flags.
    """
    m = _require_mapping(params, "params")
    mechanism = _require_mechanism(m.get("mechanism", "uniform"))
    k_factor = _require_k_factor(m.get("k_factor", 0.5))
    tie_breaking = _require_tie_breaking(m.get("tie_breaking", "pro_rata"))
    settlement_rule = _require_pab_settlement_rule(
        m.get("settlement_rule", "bilateral_k")
    )
    dt_hours = _require_positive_float(m.get("dt_hours", 1.0), "dt_hours")
    include_period_results = _require_bool(
        m.get("include_period_results", False), "include_period_results"
    )

    raw_agents = m.get("agents")
    if not isinstance(raw_agents, Sequence) or isinstance(
        raw_agents, (str, bytes, bytearray)
    ):
        raise ValueError("agents must be a non-empty sequence of agent mappings")
    if len(raw_agents) == 0:
        raise ValueError("agents must contain at least one agent")

    prepared_network: _PreparedNetwork | None = None
    if mechanism == "ptdf_lmp":
        network_raw = _require_mapping(m.get("network"), "network")
        prepared_network = _prepare_network(network_raw, dt_hours=dt_hours)

    # Infer horizon length from first agent's load_kwh
    first_agent = _require_mapping(raw_agents[0], "agents[0]")
    first_load = first_agent.get("load_kwh")
    if not isinstance(first_load, Sequence) or isinstance(
        first_load, (str, bytes, bytearray)
    ):
        raise ValueError("agents[0].load_kwh must be a non-empty sequence")
    horizon = len(first_load)
    if horizon == 0:
        raise ValueError("Horizon length must be >= 1")

    retail_series = _parse_series(
        m.get("retail_price_eur_per_kwh"), horizon, "retail_price_eur_per_kwh"
    )
    fit_series = _parse_series(
        m.get("feed_in_tariff_eur_per_kwh"), horizon, "feed_in_tariff_eur_per_kwh"
    )
    for t in range(horizon):
        if retail_series[t] < fit_series[t]:
            raise ValueError(
                f"retail_price_eur_per_kwh[{t}] ({retail_series[t]}) must be >= "
                f"feed_in_tariff_eur_per_kwh[{t}] ({fit_series[t]})"
            )

    agents: list[_ParsedAgentSeries] = []
    seen_agents: set[str] = set()
    for idx, item in enumerate(raw_agents):
        am = _require_mapping(item, f"agents[{idx}]")
        agent_id = _require_non_empty_str(am.get("agent_id"), f"agents[{idx}].agent_id")
        if agent_id in seen_agents:
            raise ValueError(f"Duplicate agent_id {agent_id!r} in agents")
        seen_agents.add(agent_id)

        raw_bus = am.get("bus_id")
        bus_id: str | None = None
        if mechanism == "ptdf_lmp":
            assert prepared_network is not None
            bus_id = _require_non_empty_str(raw_bus, f"agents[{idx}].bus_id")
            if bus_id not in prepared_network.bus_index:
                raise ValueError(
                    f"agents[{idx}].bus_id {bus_id!r} is not in network buses"
                )
        elif raw_bus is not None:
            bus_id = _require_non_empty_str(raw_bus, f"agents[{idx}].bus_id")

        priority = _require_int(am.get("priority", 0), f"agents[{idx}].priority")
        load_s = _parse_series(
            am.get("load_kwh"), horizon, f"agents[{idx}].load_kwh", non_negative=True
        )
        gen_s = _parse_series(
            am.get("generation_kwh"),
            horizon,
            f"agents[{idx}].generation_kwh",
            non_negative=True,
        )
        if "bid_price_eur_per_kwh" in am and am["bid_price_eur_per_kwh"] is not None:
            bid_s = _parse_series(
                am["bid_price_eur_per_kwh"],
                horizon,
                f"agents[{idx}].bid_price_eur_per_kwh",
            )
        else:
            bid_s = retail_series
        if "ask_price_eur_per_kwh" in am and am["ask_price_eur_per_kwh"] is not None:
            ask_s = _parse_series(
                am["ask_price_eur_per_kwh"],
                horizon,
                f"agents[{idx}].ask_price_eur_per_kwh",
            )
        else:
            ask_s = fit_series

        agents.append(
            _ParsedAgentSeries(
                agent_id=agent_id,
                bus_id=bus_id,
                priority=priority,
                load=load_s,
                generation=gen_s,
                bid_prices=bid_s,
                ask_prices=ask_s,
            )
        )

    n_agents = len(agents)
    agent_idx_by_id = {a.agent_id: i for i, a in enumerate(agents)}

    # Per-agent chunked accumulators (flushed with math.fsum periodically to stay O(1) memory)
    ag_load = [0.0] * n_agents
    ag_gen = [0.0] * n_agents
    ag_self = [0.0] * n_agents
    ag_base_imp = [0.0] * n_agents
    ag_base_exp = [0.0] * n_agents
    ag_base_bill = [0.0] * n_agents
    ag_p2p_buy = [0.0] * n_agents
    ag_p2p_sell = [0.0] * n_agents
    ag_p2p_bill = [0.0] * n_agents
    ag_market_surplus = [0.0] * n_agents

    # Use chunk buffers of size 512 flushed via math.fsum so 35,040 steps stay fast & accurate
    _CHUNK = 512
    buf_load: list[list[float]] = [[] for _ in range(n_agents)]
    buf_gen: list[list[float]] = [[] for _ in range(n_agents)]
    buf_self: list[list[float]] = [[] for _ in range(n_agents)]
    buf_base_imp: list[list[float]] = [[] for _ in range(n_agents)]
    buf_base_exp: list[list[float]] = [[] for _ in range(n_agents)]
    buf_base_bill: list[list[float]] = [[] for _ in range(n_agents)]
    buf_p2p_buy: list[list[float]] = [[] for _ in range(n_agents)]
    buf_p2p_sell: list[list[float]] = [[] for _ in range(n_agents)]
    buf_p2p_bill: list[list[float]] = [[] for _ in range(n_agents)]
    buf_market_surplus: list[list[float]] = [[] for _ in range(n_agents)]

    buf_traded: list[float] = []
    buf_cong_rent: list[float] = []
    buf_plat_surplus: list[float] = []
    buf_welfare: list[float] = []

    total_traded = 0.0
    total_cong_rent = 0.0
    total_plat_surplus = 0.0
    total_welfare = 0.0

    all_vol_bal = True
    all_ir = True
    all_wbb = True
    all_thermal = True
    max_vol_imbalance = 0.0
    max_thermal_viol = 0.0
    min_plat_surplus = math.inf
    congested_periods = 0
    trade_reduced_periods = 0
    period_results: list[dict[str, Any]] = []

    def _flush_buffers() -> None:
        nonlocal total_traded, total_cong_rent, total_plat_surplus, total_welfare
        for i in range(n_agents):
            ag_load[i] = math.fsum([ag_load[i], *buf_load[i]])
            buf_load[i].clear()
            ag_gen[i] = math.fsum([ag_gen[i], *buf_gen[i]])
            buf_gen[i].clear()
            ag_self[i] = math.fsum([ag_self[i], *buf_self[i]])
            buf_self[i].clear()
            ag_base_imp[i] = math.fsum([ag_base_imp[i], *buf_base_imp[i]])
            buf_base_imp[i].clear()
            ag_base_exp[i] = math.fsum([ag_base_exp[i], *buf_base_exp[i]])
            buf_base_exp[i].clear()
            ag_base_bill[i] = math.fsum([ag_base_bill[i], *buf_base_bill[i]])
            buf_base_bill[i].clear()
            ag_p2p_buy[i] = math.fsum([ag_p2p_buy[i], *buf_p2p_buy[i]])
            buf_p2p_buy[i].clear()
            ag_p2p_sell[i] = math.fsum([ag_p2p_sell[i], *buf_p2p_sell[i]])
            buf_p2p_sell[i].clear()
            ag_p2p_bill[i] = math.fsum([ag_p2p_bill[i], *buf_p2p_bill[i]])
            buf_p2p_bill[i].clear()
            ag_market_surplus[i] = math.fsum(
                [ag_market_surplus[i], *buf_market_surplus[i]]
            )
            buf_market_surplus[i].clear()

        total_traded = math.fsum([total_traded, *buf_traded])
        buf_traded.clear()
        total_cong_rent = math.fsum([total_cong_rent, *buf_cong_rent])
        buf_cong_rent.clear()
        total_plat_surplus = math.fsum([total_plat_surplus, *buf_plat_surplus])
        buf_plat_surplus.clear()
        total_welfare = math.fsum([total_welfare, *buf_welfare])
        buf_welfare.clear()

    for t in range(horizon):
        retail_t = retail_series[t]
        fit_t = fit_series[t]

        bids_t: list[_Order] = []
        asks_t: list[_Order] = []
        deficits = [0.0] * n_agents
        surpluses = [0.0] * n_agents

        for i, ag in enumerate(agents):
            ld = ag.load[t]
            gn = ag.generation[t]
            sc = ld if ld <= gn else gn
            deficit = ld - sc
            surplus = gn - sc
            deficits[i] = deficit
            surpluses[i] = surplus

            buf_load[i].append(ld)
            buf_gen[i].append(gn)
            buf_self[i].append(sc)
            buf_base_imp[i].append(deficit)
            buf_base_exp[i].append(surplus)
            buf_base_bill[i].append(deficit * retail_t - surplus * fit_t)

            if deficit > _TOL:
                bids_t.append(
                    _Order(
                        order_id=ag.agent_id,
                        agent_id=ag.agent_id,
                        price=ag.bid_prices[t],
                        quantity=deficit,
                        priority=ag.priority,
                        bus_id=ag.bus_id,
                    )
                )
            if surplus > _TOL:
                asks_t.append(
                    _Order(
                        order_id=ag.agent_id,
                        agent_id=ag.agent_id,
                        price=ag.ask_prices[t],
                        quantity=surplus,
                        priority=ag.priority,
                        bus_id=ag.bus_id,
                    )
                )

        if not bids_t or not asks_t:
            # With no counterparty, only zero flow can satisfy power balance.
            if prepared_network is not None:
                _require_feasible_zero_flow(prepared_network)
            for i in range(n_agents):
                buf_p2p_bill[i].append(deficits[i] * retail_t - surpluses[i] * fit_t)
            if min_plat_surplus > 0.0:
                min_plat_surplus = 0.0
            if include_period_results:
                period_results.append(
                    {
                        "period": t,
                        "cleared_volume_kwh": 0.0,
                        "platform_budget_surplus_eur": 0.0,
                        "congestion_rent_eur": 0.0,
                        "social_welfare_eur": 0.0,
                    }
                )
        else:
            if mechanism == "uniform":
                res = _clear_uniform_core(bids_t, asks_t, k_factor, tie_breaking)
            elif mechanism == "pay_as_bid":
                res = _clear_pay_as_bid_core(
                    bids_t, asks_t, k_factor, tie_breaking, settlement_rule
                )
            elif mechanism == "mcafee":
                res = _clear_mcafee_core(bids_t, asks_t)
                if res["trade_reduced"]:
                    trade_reduced_periods += 1
            else:
                assert prepared_network is not None
                res = _clear_ptdf_lmp_core(bids_t, asks_t, prepared_network)
                if any(lr["congested"] for lr in res["line_results"]):
                    congested_periods += 1

            p2p_buy_t = [0.0] * n_agents
            p2p_pay_t = [0.0] * n_agents
            p2p_sell_t = [0.0] * n_agents
            p2p_rev_t = [0.0] * n_agents
            mkt_surp_t = [0.0] * n_agents

            for cb in res["cleared_bids"]:
                idx = agent_idx_by_id[cb["agent_id"]]
                p2p_buy_t[idx] = cb["cleared_kwh"]
                p2p_pay_t[idx] = cb["payment_eur"]
                mkt_surp_t[idx] += cb["surplus_eur"]
            for ca in res["cleared_asks"]:
                idx = agent_idx_by_id[ca["agent_id"]]
                p2p_sell_t[idx] = ca["cleared_kwh"]
                p2p_rev_t[idx] = ca["revenue_eur"]
                mkt_surp_t[idx] += ca["surplus_eur"]

            for i in range(n_agents):
                rem_imp = max(0.0, deficits[i] - p2p_buy_t[i])
                rem_exp = max(0.0, surpluses[i] - p2p_sell_t[i])
                bill_p2p = math.fsum(
                    [
                        p2p_pay_t[i],
                        -p2p_rev_t[i],
                        rem_imp * retail_t,
                        -rem_exp * fit_t,
                    ]
                )
                buf_p2p_buy[i].append(p2p_buy_t[i])
                buf_p2p_sell[i].append(p2p_sell_t[i])
                buf_p2p_bill[i].append(bill_p2p)
                buf_market_surplus[i].append(mkt_surp_t[i])

            traded_t = float(res["cleared_volume_kwh"])
            plat_t = float(res["platform_budget_surplus_eur"])
            cong_t = float(res.get("congestion_rent_eur", 0.0))
            welf_t = float(res["social_welfare_eur"])

            buf_traded.append(traded_t)
            buf_plat_surplus.append(plat_t)
            buf_cong_rent.append(cong_t)
            buf_welfare.append(welf_t)

            inv = res["invariants"]
            if not inv["volume_balanced"]:
                all_vol_bal = False
            if not inv["individually_rational"]:
                all_ir = False
            if not inv["weakly_budget_balanced"]:
                all_wbb = False
            if not inv.get("zero_thermal_violations", True):
                all_thermal = False
            imb = float(inv["volume_imbalance_kwh"])
            if imb > max_vol_imbalance:
                max_vol_imbalance = imb
            tv = float(inv.get("max_thermal_violation_kwh", 0.0))
            if tv > max_thermal_viol:
                max_thermal_viol = tv
            if plat_t < min_plat_surplus:
                min_plat_surplus = plat_t

            if include_period_results:
                period_results.append(
                    {
                        "period": t,
                        "cleared_volume_kwh": traded_t,
                        "platform_budget_surplus_eur": plat_t,
                        "congestion_rent_eur": cong_t,
                        "social_welfare_eur": welf_t,
                    }
                )

        if (t + 1) % _CHUNK == 0:
            _flush_buffers()

    _flush_buffers()

    if not math.isfinite(min_plat_surplus):
        min_plat_surplus = 0.0

    total_load = math.fsum(ag_load)
    total_gen = math.fsum(ag_gen)
    total_self = math.fsum(ag_self)
    base_grid_imp = math.fsum(ag_base_imp)
    base_grid_exp = math.fsum(ag_base_exp)
    p2p_grid_imp = max(0.0, base_grid_imp - total_traded)
    p2p_grid_exp = max(0.0, base_grid_exp - total_traded)

    base_bill_total = math.fsum(ag_base_bill)
    p2p_bill_total = math.fsum(ag_p2p_bill)
    bill_savings_eur = base_bill_total - p2p_bill_total
    bill_savings_pct = (
        100.0 * bill_savings_eur / abs(base_bill_total)
        if abs(base_bill_total) > _TOL
        else 0.0
    )
    net_savings_with_surplus = math.fsum([bill_savings_eur, total_plat_surplus])

    base_self_suff_pct = (100.0 * total_self / total_load) if total_load > _TOL else 0.0
    p2p_self_suff_pct = (
        100.0 * math.fsum([total_self, total_traded]) / total_load
        if total_load > _TOL
        else 0.0
    )
    local_trading_share_pct = (
        100.0 * total_traded / base_grid_imp if base_grid_imp > _TOL else 0.0
    )
    p2p_share_of_load_pct = (
        100.0 * total_traded / total_load if total_load > _TOL else 0.0
    )

    ag_savings = [ag_base_bill[i] - ag_p2p_bill[i] for i in range(n_agents)]
    savings_fairness = _compute_fairness_core(ag_savings)
    surplus_fairness = _compute_fairness_core(ag_market_surplus)

    agent_summaries = [
        {
            "agent_id": agents[i].agent_id,
            "bus_id": agents[i].bus_id,
            "total_load_kwh": ag_load[i],
            "total_generation_kwh": ag_gen[i],
            "behind_meter_self_consumption_kwh": ag_self[i],
            "p2p_bought_kwh": ag_p2p_buy[i],
            "p2p_sold_kwh": ag_p2p_sell[i],
            "baseline_bill_eur": ag_base_bill[i],
            "p2p_bill_eur": ag_p2p_bill[i],
            "bill_savings_eur": ag_savings[i],
            "market_surplus_eur": ag_market_surplus[i],
        }
        for i in range(n_agents)
    ]

    output: dict[str, Any] = {
        "mechanism": mechanism,
        "horizon_periods": horizon,
        "dt_hours": dt_hours,
        "total_load_kwh": total_load,
        "total_generation_kwh": total_gen,
        "total_behind_meter_self_consumption_kwh": total_self,
        "total_p2p_traded_kwh": total_traded,
        "baseline_grid_import_kwh": base_grid_imp,
        "baseline_grid_export_kwh": base_grid_exp,
        "p2p_grid_import_kwh": p2p_grid_imp,
        "p2p_grid_export_kwh": p2p_grid_exp,
        "baseline_community_bill_eur": base_bill_total,
        "p2p_community_bill_eur": p2p_bill_total,
        "community_bill_savings_eur": bill_savings_eur,
        "community_bill_savings_pct": bill_savings_pct,
        "community_net_savings_including_platform_surplus_eur": net_savings_with_surplus,
        "total_social_welfare_eur": total_welfare,
        "total_platform_budget_surplus_eur": total_plat_surplus,
        "total_congestion_rent_eur": total_cong_rent,
        "baseline_self_sufficiency_pct": base_self_suff_pct,
        "p2p_self_sufficiency_pct": p2p_self_suff_pct,
        "self_sufficiency_gain_pct_pts": p2p_self_suff_pct - base_self_suff_pct,
        "local_trading_share_pct": local_trading_share_pct,
        "p2p_share_of_total_load_pct": p2p_share_of_load_pct,
        "savings_gini_index": savings_fairness["gini_index"],
        "savings_jain_fairness_index": savings_fairness["jain_fairness_index"],
        "surplus_gini_index": surplus_fairness["gini_index"],
        "surplus_jain_fairness_index": surplus_fairness["jain_fairness_index"],
        "congested_periods": congested_periods,
        "trade_reduced_periods": trade_reduced_periods,
        "agent_summaries": agent_summaries,
        "invariants": {
            "all_periods_volume_balanced": all_vol_bal,
            "all_periods_individually_rational": all_ir,
            "all_periods_weakly_budget_balanced": all_wbb,
            "all_periods_zero_thermal_violations": all_thermal,
            "mechanism_is_dsic": mechanism == "mcafee",
            "max_volume_imbalance_kwh": max_vol_imbalance,
            "max_thermal_violation_kwh": max_thermal_viol,
            "min_platform_surplus_eur": min_plat_surplus,
        },
    }
    if include_period_results:
        output["period_results"] = period_results
    return output
