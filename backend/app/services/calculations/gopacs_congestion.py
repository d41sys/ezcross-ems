"""USEF / GOPACS IDCONS congestion management and ATR85 / TDTR curtailment engine.

Pure stdlib-only calculation module (no DB access, no I/O, no side effects).
All public functions follow the deterministic ``dict[str, Any]`` in /
``dict[str, Any]`` out contract, use ``math.fsum`` for floating-point
summation, and apply magnitude-scaled ``math.isclose`` tolerances.

Implements:
1. ``clear_gopacs_idcons_market`` — GOPACS Intraday Congestion Spread (IDCONS)
   order-book matching between relieving orders inside a congested zone and
   counter-orders outside the congested zone, preserving strict zero TSO
   national imbalance (``matched_in_zone_mw == matched_counter_zone_mw``) with
   optional EU Regulation (EU) 2019/943 Art. 13 non-market redispatch fallback.
2. ``evaluate_flexible_connection_doe`` — Netbeheer Nederland ATR85 (85% firm /
   15% non-firm transport rights), TDTR, and Dynamic Operating Envelope (DOE)
   curtailment evaluation with voluntary vs involuntary Art. 13 split and exact
   energy conservation across 8,760h and 35,040 15-min MTU profiles.
3. ``evaluate_dso_congestion_study`` — Multi-MTU GOPACS IDCONS + multi-site
   flexible-connection portfolio evaluation with unified relief, cost, and
   reconciliation accounting.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------
_DEFAULT_MTU_HOURS: float = 0.25  # 15-minute MTU (ISP)
_DEFAULT_TIMESTEP_HOURS: float = 1.0  # Hourly default for DOE series
_DEFAULT_NON_FIRM_HOUR_BUDGET_FRACTION: float = 0.15  # NL ATR85 (15% non-firm)
_DEFAULT_ART13_COMPENSATION_EUR_PER_MWH: float = 0.0

_VALID_DIRECTIONS: frozenset[str] = frozenset({"over_injection", "over_consumption"})
_VALID_SIDES: frozenset[str] = frozenset({"buy", "sell"})

_EPS: float = 1e-12
_REL_TOL: float = 1e-9
_KW_PER_MW: float = 1000.0


# ---------------------------------------------------------------------------
# Internal validation & numerical helpers
# ---------------------------------------------------------------------------
def _is_close(a: float, b: float, scale: float | None = None) -> bool:
    """Magnitude-scaled floating-point equality check."""
    ref = max(abs(a), abs(b)) if scale is None else max(abs(a), abs(b), abs(scale))
    return math.isclose(a, b, rel_tol=_REL_TOL, abs_tol=max(_EPS, _REL_TOL * ref))


def _clamp_zero(value: float) -> float:
    """Clamp tiny numerical noise within ``_EPS`` of zero to ``0.0``."""
    return 0.0 if abs(value) <= _EPS else value


def _validate_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a dict, got {type(value).__name__}")
    return value


def _validate_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _validate_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _validate_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (not NaN or Inf), got {value!r}")
    return result


def _validate_positive_float(value: Any, name: str) -> float:
    result = _validate_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {result!r}")
    return result


def _validate_non_negative_float(value: Any, name: str) -> float:
    result = _validate_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0, got {result!r}")
    return result


def _validate_fraction(value: Any, name: str) -> float:
    result = _validate_finite_float(value, name)
    if result < 0.0 or result > 1.0:
        raise ValueError(f"{name} must be within [0.0, 1.0], got {result!r}")
    return result


def _validate_limit_series(
    value: Any,
    name: str,
    expected_length: int,
) -> list[float] | None:
    """Validate an optional scalar or per-step non-negative power limit (kW)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a non-negative number or sequence, not bool")
    if isinstance(value, (int, float)):
        scalar = _validate_non_negative_float(value, name)
        return [scalar] * expected_length
    if isinstance(value, (list, tuple)):
        if len(value) != expected_length:
            raise ValueError(
                f"{name} length ({len(value)}) must match baseline_net_kw "
                f"length ({expected_length})"
            )
        return [
            _validate_non_negative_float(item, f"{name}[{idx}]")
            for idx, item in enumerate(value)
        ]
    raise ValueError(
        f"{name} must be a non-negative number, sequence, or None, "
        f"got {type(value).__name__}"
    )


# ---------------------------------------------------------------------------
# Internal GOPACS IDCONS order matching helpers
# ---------------------------------------------------------------------------
def _parse_orders(raw_orders: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_orders, (list, tuple)):
        raise ValueError(
            f"orders must be a list or tuple, got {type(raw_orders).__name__}"
        )

    parsed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, item in enumerate(raw_orders):
        order = _validate_dict(item, f"orders[{idx}]")
        order_id = _validate_non_empty_str(
            order.get("order_id"), f"orders[{idx}].order_id"
        )
        if order_id in seen_ids:
            raise ValueError(f"Duplicate order_id detected: {order_id!r}")
        seen_ids.add(order_id)

        zone_id = _validate_non_empty_str(
            order.get("zone_id"), f"orders[{idx}].zone_id"
        )
        side = order.get("side")
        if not isinstance(side, str) or side not in _VALID_SIDES:
            raise ValueError(
                f"orders[{idx}].side must be 'buy' or 'sell', got {side!r}"
            )

        volume_mw = _validate_positive_float(
            order.get("volume_mw"), f"orders[{idx}].volume_mw"
        )
        price_eur_per_mwh = _validate_finite_float(
            order.get("price_eur_per_mwh"), f"orders[{idx}].price_eur_per_mwh"
        )
        divisible_raw = order.get("divisible", True)
        divisible = _validate_bool(divisible_raw, f"orders[{idx}].divisible")

        parsed.append(
            {
                "order_id": order_id,
                "zone_id": zone_id,
                "side": side,
                "volume_mw": volume_mw,
                "price_eur_per_mwh": price_eur_per_mwh,
                "divisible": divisible,
            }
        )

    return parsed


def _pair_spread(
    direction: str,
    in_order: dict[str, Any],
    out_order: dict[str, Any],
) -> tuple[float, float]:
    """Return ``(raw_spread_eur_per_mwh, dso_spread_eur_per_mwh)`` for a pair.

    GOPACS cashflow sign convention:
    - ``"over_injection"``: in-zone order is ``"buy"`` (at ``buy_price``),
      counter-zone order is ``"sell"`` (at ``sell_price``).
    - ``"over_consumption"``: in-zone order is ``"sell"`` (at ``sell_price``),
      counter-zone order is ``"buy"`` (at ``buy_price``).

    In both directions:
    - ``raw_spread = sell_price - buy_price``
    - ``dso_spread = max(0.0, raw_spread)`` (if ``sell_price <= buy_price``,
      orders cross naturally at zero DSO spread payment).
    """
    if direction == "over_injection":
        buy_price = float(in_order["price_eur_per_mwh"])
        sell_price = float(out_order["price_eur_per_mwh"])
    else:
        sell_price = float(in_order["price_eur_per_mwh"])
        buy_price = float(out_order["price_eur_per_mwh"])

    raw_spread = sell_price - buy_price
    dso_spread = raw_spread if raw_spread > 0.0 else 0.0
    return raw_spread, dso_spread


def _sort_merit(orders: list[dict[str, Any]], side: str) -> list[dict[str, Any]]:
    """Sort orders in GOPACS merit order (highest buy / lowest sell first)."""
    if side == "buy":
        return sorted(
            orders,
            key=lambda o: (-float(o["price_eur_per_mwh"]), str(o["order_id"])),
        )
    return sorted(
        orders,
        key=lambda o: (float(o["price_eur_per_mwh"]), str(o["order_id"])),
    )


def _try_fill_anchor(
    anchor_idx: int,
    anchor_order: dict[str, Any],
    target_mw: float,
    pool_orders: list[dict[str, Any]],
    pool_rem: list[float],
    anchor_is_in_zone: bool,
    direction: str,
    max_spread: float | None,
) -> tuple[float, float, float, list[tuple[int, int, float, float, float]]] | None:
    """Greedily fill an indivisible anchor order from the opposite order pool.

    Returns ``(avg_dso_spread, avg_raw_spread, total_mw, legs)`` where each leg
    is ``(in_idx, out_idx, leg_mw, raw_spread, dso_spread)``, or ``None`` if the
    anchor order cannot be completely filled without violating ``max_spread`` or
    partially filling an indivisible counter-order.
    """
    need_mw = target_mw
    legs: list[tuple[int, int, float, float, float]] = []
    dso_weighted_terms: list[float] = []
    raw_weighted_terms: list[float] = []

    for pool_idx, candidate in enumerate(pool_orders):
        avail_mw = pool_rem[pool_idx]
        if avail_mw <= _EPS:
            continue

        if anchor_is_in_zone:
            raw_spread, dso_spread = _pair_spread(direction, anchor_order, candidate)
            in_idx = anchor_idx
            out_idx = pool_idx
        else:
            raw_spread, dso_spread = _pair_spread(direction, candidate, anchor_order)
            in_idx = pool_idx
            out_idx = anchor_idx

        if max_spread is not None and dso_spread > max_spread + _EPS:
            # Pool is monotonically sorted in merit order; later orders have >= spread.
            break

        if bool(candidate["divisible"]):
            take_mw = need_mw if need_mw < avail_mw else avail_mw
        else:
            if avail_mw > need_mw + _EPS:
                continue
            take_mw = avail_mw

        if take_mw <= _EPS:
            continue

        legs.append((in_idx, out_idx, take_mw, raw_spread, dso_spread))
        dso_weighted_terms.append(take_mw * dso_spread)
        raw_weighted_terms.append(take_mw * raw_spread)
        need_mw = _clamp_zero(need_mw - take_mw)
        if need_mw <= _EPS:
            break

    if need_mw > _EPS or not legs:
        return None

    total_mw = math.fsum(leg[2] for leg in legs)
    if not _is_close(total_mw, target_mw, scale=target_mw):
        return None

    avg_dso = math.fsum(dso_weighted_terms) / total_mw
    avg_raw = math.fsum(raw_weighted_terms) / total_mw
    return avg_dso, avg_raw, total_mw, legs


def _first_active_index(remaining: list[float]) -> int | None:
    for idx, vol in enumerate(remaining):
        if vol > _EPS:
            return idx
    return None


def _first_active_divisible_index(
    orders: list[dict[str, Any]],
    remaining: list[float],
) -> int | None:
    for idx, vol in enumerate(remaining):
        if vol > _EPS and bool(orders[idx]["divisible"]):
            return idx
    return None


# ---------------------------------------------------------------------------
# Public API 1: GOPACS IDCONS Market Clearing
# ---------------------------------------------------------------------------
def clear_gopacs_idcons_market(payload: dict[str, Any]) -> dict[str, Any]:
    """Clear a single-MTU GOPACS IDCONS congestion order book.

    Matches minimum-spread pairs between relieving orders inside
    ``congested_zone_id`` and counter-orders outside ``congested_zone_id`` so
    national TSO balance remains strictly zero-imbalance
    (``matched_in_zone_mw == matched_counter_zone_mw``).

    Args:
        payload: Dict containing:
            - ``congestion_direction`` (str): ``"over_injection"`` or
              ``"over_consumption"``.
            - ``required_relief_mw`` (float): Required congestion relief (> 0 MW).
            - ``congested_zone_id`` (str): Identifier of the congested grid zone.
            - ``orders`` (list[dict]): Intraday limit orders with ``order_id``,
              ``zone_id``, ``side`` (``"buy"`` / ``"sell"``), ``volume_mw`` (> 0),
              ``price_eur_per_mwh`` (EUR/MWh, finite), and optional
              ``divisible`` (bool, default ``True``).
            - ``max_spread_eur_per_mwh`` (float | None): Optional maximum DSO
              spread cap (>= 0 EUR/MWh). ``None`` means uncapped.
            - ``mtu_hours`` (float): Market time unit duration (> 0 h, default
              ``0.25``).
            - ``art13_compensation_eur_per_mwh`` (float): Optional EU 2019/943
              Art. 13 non-market redispatch compensation rate (>= 0 EUR/MWh,
              default ``0.0``).

    Returns:
        Dict with matched power/energy, DSO spread costs, residual congestion,
        Art. 13 fallback curtailment/compensation, match ledger, counter-zone
        breakdown, and reconciliation flags.
    """
    data = _validate_dict(payload, "payload")

    direction = data.get("congestion_direction")
    if not isinstance(direction, str) or direction not in _VALID_DIRECTIONS:
        raise ValueError(
            "congestion_direction must be 'over_injection' or 'over_consumption', "
            f"got {direction!r}"
        )

    required_relief_mw = _validate_positive_float(
        data.get("required_relief_mw"), "required_relief_mw"
    )
    congested_zone_id = _validate_non_empty_str(
        data.get("congested_zone_id"), "congested_zone_id"
    )

    max_spread_raw = data.get("max_spread_eur_per_mwh")
    max_spread: float | None = (
        None
        if max_spread_raw is None
        else _validate_non_negative_float(max_spread_raw, "max_spread_eur_per_mwh")
    )

    mtu_hours = _validate_positive_float(
        data.get("mtu_hours", _DEFAULT_MTU_HOURS), "mtu_hours"
    )
    art13_rate = _validate_non_negative_float(
        data.get(
            "art13_compensation_eur_per_mwh", _DEFAULT_ART13_COMPENSATION_EUR_PER_MWH
        ),
        "art13_compensation_eur_per_mwh",
    )

    all_orders = _parse_orders(data.get("orders"))

    if direction == "over_injection":
        in_zone_side = "buy"
        counter_side = "sell"
    else:
        in_zone_side = "sell"
        counter_side = "buy"

    in_zone_orders = _sort_merit(
        [
            o
            for o in all_orders
            if o["zone_id"] == congested_zone_id and o["side"] == in_zone_side
        ],
        in_zone_side,
    )
    counter_orders = _sort_merit(
        [
            o
            for o in all_orders
            if o["zone_id"] != congested_zone_id and o["side"] == counter_side
        ],
        counter_side,
    )

    in_used_legs: list[list[float]] = [[] for _ in in_zone_orders]
    out_used_legs: list[list[float]] = [[] for _ in counter_orders]
    rem_in: list[float] = [float(o["volume_mw"]) for o in in_zone_orders]
    rem_out: list[float] = [float(o["volume_mw"]) for o in counter_orders]

    committed_legs: list[tuple[int, int, float, float, float]] = []
    matched_mw_terms: list[float] = []

    while True:
        matched_so_far = math.fsum(matched_mw_terms)
        remaining_relief = _clamp_zero(required_relief_mw - matched_so_far)
        if remaining_relief <= _EPS:
            break

        i0 = _first_active_index(rem_in)
        j0 = _first_active_index(rem_out)
        if i0 is None or j0 is None:
            break

        top_raw, top_dso = _pair_spread(
            direction, in_zone_orders[i0], counter_orders[j0]
        )
        if max_spread is not None and top_dso > max_spread + _EPS:
            # Both pools are merit-sorted: no remaining pair can beat top_dso.
            break

        if bool(in_zone_orders[i0]["divisible"]) and bool(
            counter_orders[j0]["divisible"]
        ):
            take_mw = min(remaining_relief, rem_in[i0], rem_out[j0])
            chosen_legs: list[tuple[int, int, float, float, float]] = [
                (i0, j0, take_mw, top_raw, top_dso)
            ]
        else:
            best_key: tuple[float, float, float, str] | None = None
            chosen_legs = []

            # Candidate 1: Best divisible-to-divisible pair
            div_i = _first_active_divisible_index(in_zone_orders, rem_in)
            div_j = _first_active_divisible_index(counter_orders, rem_out)
            if div_i is not None and div_j is not None:
                raw_s, dso_s = _pair_spread(
                    direction, in_zone_orders[div_i], counter_orders[div_j]
                )
                if max_spread is None or dso_s <= max_spread + _EPS:
                    take_mw = min(remaining_relief, rem_in[div_i], rem_out[div_j])
                    cand_key = (
                        dso_s,
                        raw_s,
                        -take_mw,
                        f"div:{in_zone_orders[div_i]['order_id']}:{counter_orders[div_j]['order_id']}",
                    )
                    best_key = cand_key
                    chosen_legs = [(div_i, div_j, take_mw, raw_s, dso_s)]

            # Candidate 2: Atomic fill of any active indivisible in-zone order
            for idx, order in enumerate(in_zone_orders):
                if bool(order["divisible"]) or rem_in[idx] <= _EPS:
                    continue
                if rem_in[idx] > remaining_relief + _EPS:
                    continue
                filled = _try_fill_anchor(
                    anchor_idx=idx,
                    anchor_order=order,
                    target_mw=rem_in[idx],
                    pool_orders=counter_orders,
                    pool_rem=rem_out,
                    anchor_is_in_zone=True,
                    direction=direction,
                    max_spread=max_spread,
                )
                if filled is not None:
                    avg_dso, avg_raw, total_mw, legs = filled
                    cand_key = (avg_dso, avg_raw, -total_mw, f"in:{order['order_id']}")
                    if best_key is None or cand_key < best_key:
                        best_key = cand_key
                        chosen_legs = legs

            # Candidate 3: Atomic fill of any active indivisible counter-zone order
            for idx, order in enumerate(counter_orders):
                if bool(order["divisible"]) or rem_out[idx] <= _EPS:
                    continue
                if rem_out[idx] > remaining_relief + _EPS:
                    continue
                filled = _try_fill_anchor(
                    anchor_idx=idx,
                    anchor_order=order,
                    target_mw=rem_out[idx],
                    pool_orders=in_zone_orders,
                    pool_rem=rem_in,
                    anchor_is_in_zone=False,
                    direction=direction,
                    max_spread=max_spread,
                )
                if filled is not None:
                    avg_dso, avg_raw, total_mw, legs = filled
                    cand_key = (avg_dso, avg_raw, -total_mw, f"out:{order['order_id']}")
                    if best_key is None or cand_key < best_key:
                        best_key = cand_key
                        chosen_legs = legs

            if not chosen_legs:
                break

        for in_idx, out_idx, leg_mw, raw_s, dso_s in chosen_legs:
            committed_legs.append((in_idx, out_idx, leg_mw, raw_s, dso_s))
            matched_mw_terms.append(leg_mw)
            in_used_legs[in_idx].append(leg_mw)
            out_used_legs[out_idx].append(leg_mw)
            rem_in[in_idx] = max(
                0.0,
                _clamp_zero(
                    float(in_zone_orders[in_idx]["volume_mw"])
                    - math.fsum(in_used_legs[in_idx])
                ),
            )
            rem_out[out_idx] = max(
                0.0,
                _clamp_zero(
                    float(counter_orders[out_idx]["volume_mw"])
                    - math.fsum(out_used_legs[out_idx])
                ),
            )

    # Build match ledger & exact aggregates
    matches: list[dict[str, Any]] = []
    in_zone_mw_terms: list[float] = []
    counter_zone_mw_terms: list[float] = []
    spread_cost_terms: list[float] = []
    counter_zone_buckets: dict[str, list[float]] = defaultdict(list)

    for in_idx, out_idx, leg_mw, raw_s, dso_s in committed_legs:
        in_ord = in_zone_orders[in_idx]
        out_ord = counter_orders[out_idx]
        leg_mwh = leg_mw * mtu_hours
        leg_cost_eur = leg_mwh * dso_s

        in_zone_mw_terms.append(leg_mw)
        counter_zone_mw_terms.append(leg_mw)
        spread_cost_terms.append(leg_cost_eur)
        counter_zone_buckets[str(out_ord["zone_id"])].append(leg_mw)

        matches.append(
            {
                "in_zone_order_id": str(in_ord["order_id"]),
                "counter_order_id": str(out_ord["order_id"]),
                "in_zone_id": str(in_ord["zone_id"]),
                "counter_zone_id": str(out_ord["zone_id"]),
                "in_zone_side": str(in_ord["side"]),
                "counter_side": str(out_ord["side"]),
                "in_zone_price_eur_per_mwh": float(in_ord["price_eur_per_mwh"]),
                "counter_price_eur_per_mwh": float(out_ord["price_eur_per_mwh"]),
                "matched_mw": leg_mw,
                "matched_mwh": leg_mwh,
                "raw_spread_eur_per_mwh": raw_s,
                "spread_eur_per_mwh": dso_s,
                "dso_spread_cost_eur": leg_cost_eur,
            }
        )

    matched_in_zone_mw = math.fsum(in_zone_mw_terms)
    matched_counter_zone_mw = math.fsum(counter_zone_mw_terms)
    net_system_imbalance_mw = matched_in_zone_mw - matched_counter_zone_mw
    matched_volume_mw = matched_in_zone_mw
    matched_energy_mwh = matched_volume_mw * mtu_hours
    required_relief_mwh = required_relief_mw * mtu_hours

    dso_spread_cost_eur = math.fsum(spread_cost_terms)
    weighted_avg_spread = (
        dso_spread_cost_eur / matched_energy_mwh if matched_energy_mwh > 0.0 else 0.0
    )

    unsolved_congestion_mw = max(
        0.0, _clamp_zero(required_relief_mw - matched_volume_mw)
    )
    unsolved_congestion_mwh = unsolved_congestion_mw * mtu_hours

    art13_curtailment_mw = unsolved_congestion_mw
    art13_curtailment_mwh = unsolved_congestion_mwh
    art13_compensation_eur = art13_curtailment_mwh * art13_rate
    total_dso_cost_eur = math.fsum([dso_spread_cost_eur, art13_compensation_eur])

    market_relief_share = matched_volume_mw / required_relief_mw
    art13_relief_share = art13_curtailment_mw / required_relief_mw

    matched_by_counter_zone_mw: dict[str, float] = {
        zone: math.fsum(vols) for zone, vols in sorted(counter_zone_buckets.items())
    }

    # Reconciliation proofs
    system_balance_reconciled = abs(net_system_imbalance_mw) < _EPS and _is_close(
        matched_in_zone_mw, matched_counter_zone_mw, scale=required_relief_mw
    )
    relief_reconciled = _is_close(
        math.fsum([matched_volume_mw, unsolved_congestion_mw]),
        required_relief_mw,
        scale=required_relief_mw,
    )
    cost_reconciled = _is_close(
        math.fsum([dso_spread_cost_eur, art13_compensation_eur]),
        total_dso_cost_eur,
        scale=max(1.0, total_dso_cost_eur),
    )

    indivisible_ok = True
    for idx, order in enumerate(in_zone_orders):
        if not bool(order["divisible"]):
            cleared = math.fsum(in_used_legs[idx])
            vol = float(order["volume_mw"])
            if cleared > _EPS and not _is_close(cleared, vol, scale=vol):
                indivisible_ok = False
    for idx, order in enumerate(counter_orders):
        if not bool(order["divisible"]):
            cleared = math.fsum(out_used_legs[idx])
            vol = float(order["volume_mw"])
            if cleared > _EPS and not _is_close(cleared, vol, scale=vol):
                indivisible_ok = False

    all_reconciled = (
        system_balance_reconciled
        and relief_reconciled
        and cost_reconciled
        and indivisible_ok
    )

    return {
        "congestion_direction": direction,
        "congested_zone_id": congested_zone_id,
        "mtu_hours": mtu_hours,
        "required_relief_mw": required_relief_mw,
        "required_relief_mwh": required_relief_mwh,
        "matched_in_zone_mw": matched_in_zone_mw,
        "matched_counter_zone_mw": matched_counter_zone_mw,
        "net_system_imbalance_mw": net_system_imbalance_mw,
        "matched_volume_mw": matched_volume_mw,
        "matched_energy_mwh": matched_energy_mwh,
        "dso_spread_cost_eur": dso_spread_cost_eur,
        "weighted_avg_spread_eur_per_mwh": weighted_avg_spread,
        "unsolved_congestion_mw": unsolved_congestion_mw,
        "unsolved_congestion_mwh": unsolved_congestion_mwh,
        "art13_curtailment_mw": art13_curtailment_mw,
        "art13_curtailment_mwh": art13_curtailment_mwh,
        "art13_compensation_eur": art13_compensation_eur,
        "total_dso_cost_eur": total_dso_cost_eur,
        "market_relief_share": market_relief_share,
        "art13_relief_share": art13_relief_share,
        "congestion_fully_solved_by_market": unsolved_congestion_mw <= _EPS,
        "matches": matches,
        "matched_by_counter_zone_mw": matched_by_counter_zone_mw,
        "system_balance_reconciled": system_balance_reconciled,
        "relief_reconciled": relief_reconciled,
        "cost_reconciled": cost_reconciled,
        "indivisible_orders_reconciled": indivisible_ok,
        "all_reconciled": all_reconciled,
    }


# ---------------------------------------------------------------------------
# Public API 2: Flexible Connection Agreements (ATR85 / TDTR / DOE)
# ---------------------------------------------------------------------------
def evaluate_flexible_connection_doe(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a site's baseline profile against ATR85 / TDTR / DOE limits.

    Decomposes baseline net power (positive = grid import, negative = grid
    export) against per-step or scalar import/export envelope limits
    ``[p_export_limit_kw[t], p_import_limit_kw[t]]`` (both >= 0 kW) and
    optional ATR85 firm transport capacity and non-firm hour budget.

    Curtailment below firm capacity (``p_firm_import_kw`` / ``p_firm_export_kw``)
    or occurring after the ATR85 non-firm hour budget is exhausted is classified
    as involuntary (EU 2019/943 Art. 13 compensable); curtailment of non-firm
    capacity within the hour budget is classified as voluntary / contractual.

    Args:
        payload: Dict containing:
            - ``baseline_net_kw`` (list[float]): Non-empty per-step net power
              in kW (> 0 import, < 0 export).
            - ``timestep_hours`` (float): Step duration in hours (> 0, default
              ``1.0``; e.g. ``0.25`` for 35,040 15-min steps).
            - ``p_import_limit_kw`` (float | list[float] | None): Non-negative
              DOE/TDTR import limit in kW (scalar or per-step series; ``None``
              = uncapped).
            - ``p_export_limit_kw`` (float | list[float] | None): Non-negative
              DOE/TDTR export magnitude limit in kW (scalar or per-step series;
              ``None`` = uncapped).
            - ``p_firm_kw`` (float | None): Optional symmetric ATR85 firm
              transport capacity in kW (>= 0), applied when directional firm
              limits are not individually given.
            - ``p_firm_import_kw`` (float | None): Optional ATR85 firm import
              capacity in kW (>= 0).
            - ``p_firm_export_kw`` (float | None): Optional ATR85 firm export
              capacity in kW (>= 0).
            - ``non_firm_hour_budget_fraction`` (float): Maximum fraction of
              total hours allowed for contractual non-firm curtailment
              (within ``[0.0, 1.0]``, default ``0.15`` for ATR85).
            - ``art13_compensation_eur_per_mwh`` (float): Compensation rate in
              EUR/MWh for involuntary curtailment (>= 0, default ``0.0``).
            - ``include_timeseries`` (bool): Include per-step output series
              (default ``True``).

    Returns:
        Dict with baseline/delivered/curtailed energy totals (kWh), voluntary
        vs involuntary curtailment split, ATR85 hour-budget compliance metrics,
        Art. 13 compensation (EUR), peak power metrics (kW), exact energy
        conservation flags, and optional per-step series.
    """
    data = _validate_dict(payload, "payload")

    raw_baseline = data.get("baseline_net_kw")
    if not isinstance(raw_baseline, (list, tuple)) or len(raw_baseline) == 0:
        raise ValueError("baseline_net_kw must be a non-empty list or tuple")

    baseline_net_kw = [
        _validate_finite_float(val, f"baseline_net_kw[{idx}]")
        for idx, val in enumerate(raw_baseline)
    ]
    n_steps = len(baseline_net_kw)

    timestep_hours = _validate_positive_float(
        data.get("timestep_hours", _DEFAULT_TIMESTEP_HOURS), "timestep_hours"
    )
    import_limits = _validate_limit_series(
        data.get("p_import_limit_kw"), "p_import_limit_kw", n_steps
    )
    export_limits = _validate_limit_series(
        data.get("p_export_limit_kw"), "p_export_limit_kw", n_steps
    )

    p_firm_raw = data.get("p_firm_kw")
    p_firm_symmetric: float | None = (
        None
        if p_firm_raw is None
        else _validate_non_negative_float(p_firm_raw, "p_firm_kw")
    )

    p_firm_imp_raw = data.get("p_firm_import_kw")
    p_firm_import_kw: float | None = (
        p_firm_symmetric
        if p_firm_imp_raw is None
        else _validate_non_negative_float(p_firm_imp_raw, "p_firm_import_kw")
    )

    p_firm_exp_raw = data.get("p_firm_export_kw")
    p_firm_export_kw: float | None = (
        p_firm_symmetric
        if p_firm_exp_raw is None
        else _validate_non_negative_float(p_firm_exp_raw, "p_firm_export_kw")
    )

    non_firm_budget_frac = _validate_fraction(
        data.get(
            "non_firm_hour_budget_fraction",
            _DEFAULT_NON_FIRM_HOUR_BUDGET_FRACTION,
        ),
        "non_firm_hour_budget_fraction",
    )
    art13_rate = _validate_non_negative_float(
        data.get(
            "art13_compensation_eur_per_mwh",
            _DEFAULT_ART13_COMPENSATION_EUR_PER_MWH,
        ),
        "art13_compensation_eur_per_mwh",
    )
    include_timeseries = _validate_bool(
        data.get("include_timeseries", True), "include_timeseries"
    )

    total_hours = n_steps * timestep_hours
    atr85_budget_hours = total_hours * non_firm_budget_frac

    base_imp_kwh_terms: list[float] = []
    base_exp_kwh_terms: list[float] = []
    deliv_imp_kwh_terms: list[float] = []
    deliv_exp_kwh_terms: list[float] = []
    curt_imp_kwh_terms: list[float] = []
    curt_exp_kwh_terms: list[float] = []
    vol_imp_kwh_terms: list[float] = []
    vol_exp_kwh_terms: list[float] = []
    invol_imp_kwh_terms: list[float] = []
    invol_exp_kwh_terms: list[float] = []

    delivered_net_series: list[float] = []
    curtailed_import_series: list[float] = []
    curtailed_export_series: list[float] = []

    curtailed_steps = 0
    non_firm_curtailed_steps = 0
    peak_base_imp_kw = 0.0
    peak_base_exp_kw = 0.0
    peak_deliv_imp_kw = 0.0
    peak_deliv_exp_kw = 0.0

    for t in range(n_steps):
        net_kw = baseline_net_kw[t]
        base_imp = net_kw if net_kw > 0.0 else 0.0
        base_exp = -net_kw if net_kw < 0.0 else 0.0

        if import_limits is None:
            deliv_imp = base_imp
        else:
            imp_lim = import_limits[t]
            deliv_imp = base_imp if base_imp <= imp_lim else imp_lim

        if export_limits is None:
            deliv_exp = base_exp
        else:
            exp_lim = export_limits[t]
            deliv_exp = base_exp if base_exp <= exp_lim else exp_lim

        curt_imp = base_imp - deliv_imp
        curt_exp = base_exp - deliv_exp
        if curt_imp <= _EPS:
            deliv_imp = base_imp
            curt_imp = 0.0
        if curt_exp <= _EPS:
            deliv_exp = base_exp
            curt_exp = 0.0

        if base_imp > peak_base_imp_kw:
            peak_base_imp_kw = base_imp
        if base_exp > peak_base_exp_kw:
            peak_base_exp_kw = base_exp
        if deliv_imp > peak_deliv_imp_kw:
            peak_deliv_imp_kw = deliv_imp
        if deliv_exp > peak_deliv_exp_kw:
            peak_deliv_exp_kw = deliv_exp

        step_curtailed = curt_imp > 0.0 or curt_exp > 0.0
        if step_curtailed:
            curtailed_steps += 1

            if p_firm_import_kw is not None:
                firm_entitled_imp = (
                    base_imp if base_imp <= p_firm_import_kw else p_firm_import_kw
                )
                firm_breach_imp = (
                    firm_entitled_imp - deliv_imp
                    if deliv_imp < firm_entitled_imp
                    else 0.0
                )
                if firm_breach_imp <= _EPS:
                    firm_breach_imp = 0.0
            else:
                firm_breach_imp = 0.0

            if p_firm_export_kw is not None:
                firm_entitled_exp = (
                    base_exp if base_exp <= p_firm_export_kw else p_firm_export_kw
                )
                firm_breach_exp = (
                    firm_entitled_exp - deliv_exp
                    if deliv_exp < firm_entitled_exp
                    else 0.0
                )
                if firm_breach_exp <= _EPS:
                    firm_breach_exp = 0.0
            else:
                firm_breach_exp = 0.0

            non_firm_curt_imp = max(0.0, curt_imp - firm_breach_imp)
            if non_firm_curt_imp <= _EPS:
                firm_breach_imp = curt_imp
                non_firm_curt_imp = 0.0

            non_firm_curt_exp = max(0.0, curt_exp - firm_breach_exp)
            if non_firm_curt_exp <= _EPS:
                firm_breach_exp = curt_exp
                non_firm_curt_exp = 0.0

            if non_firm_curt_imp > 0.0 or non_firm_curt_exp > 0.0:
                non_firm_hours_before = non_firm_curtailed_steps * timestep_hours
                non_firm_curtailed_steps += 1

                if non_firm_hours_before + timestep_hours <= atr85_budget_hours + _EPS:
                    within_budget_frac = 1.0
                elif non_firm_hours_before >= atr85_budget_hours - _EPS:
                    within_budget_frac = 0.0
                else:
                    within_budget_frac = max(
                        0.0,
                        min(
                            1.0,
                            (atr85_budget_hours - non_firm_hours_before)
                            / timestep_hours,
                        ),
                    )
            else:
                within_budget_frac = 0.0

            vol_imp = non_firm_curt_imp * within_budget_frac
            invol_imp = firm_breach_imp + (non_firm_curt_imp - vol_imp)
            vol_exp = non_firm_curt_exp * within_budget_frac
            invol_exp = firm_breach_exp + (non_firm_curt_exp - vol_exp)
        else:
            vol_imp = 0.0
            invol_imp = 0.0
            vol_exp = 0.0
            invol_exp = 0.0

        base_imp_kwh_terms.append(base_imp * timestep_hours)
        base_exp_kwh_terms.append(base_exp * timestep_hours)
        deliv_imp_kwh_terms.append(deliv_imp * timestep_hours)
        deliv_exp_kwh_terms.append(deliv_exp * timestep_hours)
        curt_imp_kwh_terms.append(curt_imp * timestep_hours)
        curt_exp_kwh_terms.append(curt_exp * timestep_hours)
        vol_imp_kwh_terms.append(vol_imp * timestep_hours)
        vol_exp_kwh_terms.append(vol_exp * timestep_hours)
        invol_imp_kwh_terms.append(invol_imp * timestep_hours)
        invol_exp_kwh_terms.append(invol_exp * timestep_hours)

        if include_timeseries:
            delivered_net_series.append(deliv_imp - deliv_exp)
            curtailed_import_series.append(curt_imp)
            curtailed_export_series.append(curt_exp)

    baseline_import_kwh = math.fsum(base_imp_kwh_terms)
    baseline_export_kwh = math.fsum(base_exp_kwh_terms)
    delivered_import_kwh = math.fsum(deliv_imp_kwh_terms)
    delivered_export_kwh = math.fsum(deliv_exp_kwh_terms)
    curtailed_import_kwh = math.fsum(curt_imp_kwh_terms)
    curtailed_export_kwh = math.fsum(curt_exp_kwh_terms)
    total_curtailed_kwh = math.fsum([curtailed_import_kwh, curtailed_export_kwh])

    voluntary_curtailed_import_kwh = math.fsum(vol_imp_kwh_terms)
    voluntary_curtailed_export_kwh = math.fsum(vol_exp_kwh_terms)
    voluntary_curtailed_kwh = math.fsum(
        [voluntary_curtailed_import_kwh, voluntary_curtailed_export_kwh]
    )

    involuntary_curtailed_import_kwh = math.fsum(invol_imp_kwh_terms)
    involuntary_curtailed_export_kwh = math.fsum(invol_exp_kwh_terms)
    involuntary_curtailed_kwh = math.fsum(
        [involuntary_curtailed_import_kwh, involuntary_curtailed_export_kwh]
    )

    art13_compensation_eur = (involuntary_curtailed_kwh / _KW_PER_MW) * art13_rate

    curtailed_hours = curtailed_steps * timestep_hours
    curtailed_hours_fraction = curtailed_hours / total_hours
    non_firm_curtailed_hours = non_firm_curtailed_steps * timestep_hours
    raw_excess_hours = non_firm_curtailed_hours - atr85_budget_hours
    atr85_budget_compliant = raw_excess_hours <= _EPS
    atr85_budget_excess_hours = 0.0 if raw_excess_hours <= _EPS else raw_excess_hours

    import_reconciled = _is_close(
        math.fsum([delivered_import_kwh, curtailed_import_kwh]),
        baseline_import_kwh,
        scale=max(1.0, baseline_import_kwh),
    )
    export_reconciled = _is_close(
        math.fsum([delivered_export_kwh, curtailed_export_kwh]),
        baseline_export_kwh,
        scale=max(1.0, baseline_export_kwh),
    )
    curtailment_split_reconciled = _is_close(
        math.fsum([voluntary_curtailed_kwh, involuntary_curtailed_kwh]),
        total_curtailed_kwh,
        scale=max(1.0, total_curtailed_kwh),
    )
    energy_reconciled = (
        import_reconciled and export_reconciled and curtailment_split_reconciled
    )

    result: dict[str, Any] = {
        "total_steps": n_steps,
        "timestep_hours": timestep_hours,
        "total_hours": total_hours,
        "baseline_import_kwh": baseline_import_kwh,
        "baseline_export_kwh": baseline_export_kwh,
        "delivered_import_kwh": delivered_import_kwh,
        "delivered_export_kwh": delivered_export_kwh,
        "curtailed_import_kwh": curtailed_import_kwh,
        "curtailed_export_kwh": curtailed_export_kwh,
        "total_curtailed_kwh": total_curtailed_kwh,
        "voluntary_curtailed_import_kwh": voluntary_curtailed_import_kwh,
        "voluntary_curtailed_export_kwh": voluntary_curtailed_export_kwh,
        "voluntary_curtailed_kwh": voluntary_curtailed_kwh,
        "involuntary_curtailed_import_kwh": involuntary_curtailed_import_kwh,
        "involuntary_curtailed_export_kwh": involuntary_curtailed_export_kwh,
        "involuntary_curtailed_kwh": involuntary_curtailed_kwh,
        "art13_compensation_eur": art13_compensation_eur,
        "curtailed_steps": curtailed_steps,
        "curtailed_hours": curtailed_hours,
        "curtailed_hours_fraction": curtailed_hours_fraction,
        "non_firm_hour_budget_fraction": non_firm_budget_frac,
        "atr85_budget_hours": atr85_budget_hours,
        "atr85_budget_compliant": atr85_budget_compliant,
        "atr85_budget_excess_hours": atr85_budget_excess_hours,
        "p_firm_import_kw": p_firm_import_kw,
        "p_firm_export_kw": p_firm_export_kw,
        "peak_baseline_import_kw": peak_base_imp_kw,
        "peak_baseline_export_kw": peak_base_exp_kw,
        "peak_delivered_import_kw": peak_deliv_imp_kw,
        "peak_delivered_export_kw": peak_deliv_exp_kw,
        "import_reconciled": import_reconciled,
        "export_reconciled": export_reconciled,
        "curtailment_split_reconciled": curtailment_split_reconciled,
        "energy_reconciled": energy_reconciled,
    }

    if include_timeseries:
        result["delivered_net_kw"] = delivered_net_series
        result["curtailed_import_kw"] = curtailed_import_series
        result["curtailed_export_kw"] = curtailed_export_series

    return result


# ---------------------------------------------------------------------------
# Public API 3: Unified DSO Congestion Management Portfolio Study
# ---------------------------------------------------------------------------
def evaluate_dso_congestion_study(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a unified multi-MTU GOPACS IDCONS and ATR85/TDTR DOE study.

    Combines multi-MTU market-based GOPACS IDCONS congestion clearing with
    multi-site flexible-connection DOE enforcement, reporting total congestion
    energy relieved (MWh), market-based vs contractual-flex vs Art. 13 share,
    total DSO cost (EUR), ATR85 compliance, and portfolio-wide reconciliation.

    Args:
        payload: Dict containing at least one non-empty entry in:
            - ``idcons_mtus`` (list[dict]): Optional list of per-MTU payloads
              for ``clear_gopacs_idcons_market`` (may include ``mtu_id``).
            - ``flexible_connections`` (list[dict]): Optional list of per-site
              payloads for ``evaluate_flexible_connection_doe`` (may include
              ``site_id``).
            - Optional study-level defaults propagated when absent on an entry:
              ``congested_zone_id``, ``mtu_hours``, ``max_spread_eur_per_mwh``,
              ``art13_compensation_eur_per_mwh``, ``timestep_hours``,
              ``non_firm_hour_budget_fraction``.

    Returns:
        Dict containing per-MTU and per-site results, aggregated energy and
        cost KPIs, relief shares, ATR85 compliance summary, and
        ``all_reconciled``.
    """
    data = _validate_dict(payload, "payload")

    raw_mtus = data.get("idcons_mtus", [])
    raw_sites = data.get("flexible_connections", [])

    if not isinstance(raw_mtus, (list, tuple)):
        raise ValueError(
            f"idcons_mtus must be a list or tuple, got {type(raw_mtus).__name__}"
        )
    if not isinstance(raw_sites, (list, tuple)):
        raise ValueError(
            "flexible_connections must be a list or tuple, "
            f"got {type(raw_sites).__name__}"
        )
    if len(raw_mtus) == 0 and len(raw_sites) == 0:
        raise ValueError(
            "At least one of idcons_mtus or flexible_connections must be non-empty"
        )

    mtu_defaults: dict[str, Any] = {}
    for key in (
        "congested_zone_id",
        "mtu_hours",
        "max_spread_eur_per_mwh",
        "art13_compensation_eur_per_mwh",
    ):
        if key in data:
            mtu_defaults[key] = data[key]

    site_defaults: dict[str, Any] = {}
    for key in (
        "timestep_hours",
        "non_firm_hour_budget_fraction",
        "art13_compensation_eur_per_mwh",
        "include_timeseries",
    ):
        if key in data:
            site_defaults[key] = data[key]

    mtu_results: list[dict[str, Any]] = []
    seen_mtu_ids: set[str] = set()
    for idx, raw_mtu in enumerate(raw_mtus):
        entry = _validate_dict(raw_mtu, f"idcons_mtus[{idx}]")
        mtu_id = (
            _validate_non_empty_str(entry["mtu_id"], f"idcons_mtus[{idx}].mtu_id")
            if "mtu_id" in entry
            else f"mtu_{idx}"
        )
        if mtu_id in seen_mtu_ids:
            raise ValueError(f"Duplicate mtu_id detected: {mtu_id!r}")
        seen_mtu_ids.add(mtu_id)

        merged_mtu = dict(mtu_defaults)
        merged_mtu.update(entry)
        cleared = clear_gopacs_idcons_market(merged_mtu)
        cleared["mtu_id"] = mtu_id
        mtu_results.append(cleared)

    site_results: list[dict[str, Any]] = []
    seen_site_ids: set[str] = set()
    for idx, raw_site in enumerate(raw_sites):
        entry = _validate_dict(raw_site, f"flexible_connections[{idx}]")
        site_id = (
            _validate_non_empty_str(
                entry["site_id"], f"flexible_connections[{idx}].site_id"
            )
            if "site_id" in entry
            else f"site_{idx}"
        )
        if site_id in seen_site_ids:
            raise ValueError(f"Duplicate site_id detected: {site_id!r}")
        seen_site_ids.add(site_id)

        merged_site = dict(site_defaults)
        merged_site.update(entry)
        evaluated = evaluate_flexible_connection_doe(merged_site)
        evaluated["site_id"] = site_id
        site_results.append(evaluated)

    # Aggregate GOPACS IDCONS metrics
    total_required_relief_mwh = math.fsum(
        float(r["required_relief_mwh"]) for r in mtu_results
    )
    total_gopacs_matched_mwh = math.fsum(
        float(r["matched_energy_mwh"]) for r in mtu_results
    )
    total_gopacs_unsolved_mwh = math.fsum(
        float(r["unsolved_congestion_mwh"]) for r in mtu_results
    )
    total_gopacs_spread_cost_eur = math.fsum(
        float(r["dso_spread_cost_eur"]) for r in mtu_results
    )
    total_gopacs_art13_comp_eur = math.fsum(
        float(r["art13_compensation_eur"]) for r in mtu_results
    )
    weighted_avg_gopacs_spread = (
        total_gopacs_spread_cost_eur / total_gopacs_matched_mwh
        if total_gopacs_matched_mwh > 0.0
        else 0.0
    )
    max_abs_imbalance_mw = max(
        (abs(float(r["net_system_imbalance_mw"])) for r in mtu_results),
        default=0.0,
    )

    # Aggregate Flexible Connection DOE metrics (convert kWh -> MWh)
    total_doe_curtailed_mwh = math.fsum(
        float(r["total_curtailed_kwh"]) / _KW_PER_MW for r in site_results
    )
    total_doe_voluntary_mwh = math.fsum(
        float(r["voluntary_curtailed_kwh"]) / _KW_PER_MW for r in site_results
    )
    total_doe_involuntary_mwh = math.fsum(
        float(r["involuntary_curtailed_kwh"]) / _KW_PER_MW for r in site_results
    )
    total_doe_art13_comp_eur = math.fsum(
        float(r["art13_compensation_eur"]) for r in site_results
    )

    non_compliant_site_ids = [
        str(r["site_id"]) for r in site_results if not bool(r["atr85_budget_compliant"])
    ]
    all_sites_atr85_compliant = len(non_compliant_site_ids) == 0

    # Unified portfolio totals
    market_based_relief_mwh = total_gopacs_matched_mwh
    contractual_flex_relief_mwh = total_doe_voluntary_mwh
    art13_mandatory_relief_mwh = math.fsum(
        [total_gopacs_unsolved_mwh, total_doe_involuntary_mwh]
    )
    total_congestion_relieved_mwh = math.fsum(
        [
            market_based_relief_mwh,
            contractual_flex_relief_mwh,
            art13_mandatory_relief_mwh,
        ]
    )

    if total_congestion_relieved_mwh > 0.0:
        market_based_share = market_based_relief_mwh / total_congestion_relieved_mwh
        contractual_flex_share = (
            contractual_flex_relief_mwh / total_congestion_relieved_mwh
        )
        art13_mandatory_share = (
            art13_mandatory_relief_mwh / total_congestion_relieved_mwh
        )
    else:
        market_based_share = 0.0
        contractual_flex_share = 0.0
        art13_mandatory_share = 0.0

    total_art13_compensation_eur = math.fsum(
        [total_gopacs_art13_comp_eur, total_doe_art13_comp_eur]
    )
    total_dso_cost_eur = math.fsum(
        [total_gopacs_spread_cost_eur, total_art13_compensation_eur]
    )

    # Portfolio-wide reconciliation
    all_mtus_reconciled = all(bool(r["all_reconciled"]) for r in mtu_results)
    all_sites_reconciled = all(bool(r["energy_reconciled"]) for r in site_results)
    portfolio_relief_reconciled = _is_close(
        math.fsum(
            [
                market_based_relief_mwh,
                contractual_flex_relief_mwh,
                art13_mandatory_relief_mwh,
            ]
        ),
        total_congestion_relieved_mwh,
        scale=max(1.0, total_congestion_relieved_mwh),
    ) and _is_close(
        math.fsum([total_gopacs_matched_mwh, total_gopacs_unsolved_mwh]),
        total_required_relief_mwh,
        scale=max(1.0, total_required_relief_mwh),
    )
    portfolio_cost_reconciled = _is_close(
        math.fsum([total_gopacs_spread_cost_eur, total_art13_compensation_eur]),
        total_dso_cost_eur,
        scale=max(1.0, total_dso_cost_eur),
    )
    system_balance_reconciled = max_abs_imbalance_mw < _EPS
    all_reconciled = (
        all_mtus_reconciled
        and all_sites_reconciled
        and portfolio_relief_reconciled
        and portfolio_cost_reconciled
        and system_balance_reconciled
    )

    return {
        "mtu_count": len(mtu_results),
        "site_count": len(site_results),
        "mtu_results": mtu_results,
        "site_results": site_results,
        "total_required_relief_mwh": total_required_relief_mwh,
        "total_gopacs_matched_mwh": total_gopacs_matched_mwh,
        "total_gopacs_unsolved_mwh": total_gopacs_unsolved_mwh,
        "total_gopacs_spread_cost_eur": total_gopacs_spread_cost_eur,
        "total_gopacs_art13_compensation_eur": total_gopacs_art13_comp_eur,
        "weighted_avg_gopacs_spread_eur_per_mwh": weighted_avg_gopacs_spread,
        "max_abs_system_imbalance_mw": max_abs_imbalance_mw,
        "total_doe_curtailed_mwh": total_doe_curtailed_mwh,
        "total_doe_voluntary_curtailed_mwh": total_doe_voluntary_mwh,
        "total_doe_involuntary_curtailed_mwh": total_doe_involuntary_mwh,
        "total_doe_art13_compensation_eur": total_doe_art13_comp_eur,
        "all_sites_atr85_compliant": all_sites_atr85_compliant,
        "non_compliant_site_ids": non_compliant_site_ids,
        "market_based_relief_mwh": market_based_relief_mwh,
        "contractual_flex_relief_mwh": contractual_flex_relief_mwh,
        "art13_mandatory_relief_mwh": art13_mandatory_relief_mwh,
        "total_congestion_relieved_mwh": total_congestion_relieved_mwh,
        "market_based_share": market_based_share,
        "contractual_flex_share": contractual_flex_share,
        "art13_mandatory_share": art13_mandatory_share,
        "total_art13_compensation_eur": total_art13_compensation_eur,
        "total_dso_cost_eur": total_dso_cost_eur,
        "all_mtus_reconciled": all_mtus_reconciled,
        "all_sites_reconciled": all_sites_reconciled,
        "portfolio_relief_reconciled": portfolio_relief_reconciled,
        "portfolio_cost_reconciled": portfolio_cost_reconciled,
        "system_balance_reconciled": system_balance_reconciled,
        "all_reconciled": all_reconciled,
    }
