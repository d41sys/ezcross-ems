"""European SIDC/XBID intraday continuous trading and real-time BESS re-dispatch.

Pure stdlib-only calculation module (zero DB access, zero I/O, zero external
dependencies, ``math.fsum`` accumulation, full ``mypy --strict`` typing).

Models a three-stage causal information-set pipeline:
    1. Stage 1 — Day-Ahead (DA) commitment (user-provided or exact convex DP).
    2. Stage 2 — Single Intraday Coupling (SIDC/XBID) continuous re-trading
       across piecewise-linear bid/ask order-book liquidity tiers with exchange
       fees and per-step gate-closure masking. Strictly non-anticipative: uses
       only DA commitments, ID-updated forecasts, order books, and expected BRP
       prices — never realized actual demand/PV.
    3. Stage 3 — Real-Time (RT) physical BESS recourse and BRP dual-price
       imbalance settlement against realized demand and PV with exact per-step
       Kirchhoff power balance and BESS SoC conservation.

Provides side-by-side economic attribution across four benchmarks:
    - ``hold_da_baseline``: locked DA commitment + DA planned BESS only.
    - ``rt_bess_only``: locked DA commitment + RT physical BESS recourse.
    - ``id_and_rt_redispatch``: full 3-stage DA + SIDC ID + RT BESS recourse.
    - ``perfect_foresight_oracle``: full-information DA lower bound on actuals.
"""

from __future__ import annotations

import heapq
import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

_SLOPE_TOL: float = 1e-12
_TRIM_TOL: float = 1e-12
_BOUND_TOL: float = 1e-9
_MAX_PWL_POINTS: int = 256
_DEFAULT_GRID_LIMIT_KW: float = 1_000_000.0
_DEFAULT_VOLL_EUR_PER_KWH: float = 3.0


@dataclass(frozen=True)
class _BessSpec:
    """Validated BESS physical and economic parameters."""

    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    charge_efficiency: float
    discharge_efficiency: float
    soc_min_kwh: float
    soc_max_kwh: float
    soc_init_kwh: float
    terminal_soc_min_kwh: float
    terminal_soc_max_kwh: float
    degradation_cost_eur_per_kwh: float

    @property
    def active(self) -> bool:
        """Return True if the battery has positive usable capacity and power."""
        return (
            self.capacity_kwh > 0.0
            and (self.soc_max_kwh - self.soc_min_kwh) > 0.0
            and (self.max_charge_kw > 0.0 or self.max_discharge_kw > 0.0)
        )


@dataclass(frozen=True)
class _OrderBookStep:
    """Validated single-step SIDC/XBID order book."""

    ask_tiers: tuple[tuple[float, float], ...]
    bid_tiers: tuple[tuple[float, float], ...]
    gate_open: bool


@dataclass(frozen=True)
class _PwlFunction:
    """Piecewise-linear stage cost function defined by domain and (width, slope) segments."""

    x_min: float
    x_max: float
    segments: tuple[tuple[float, float], ...]
    neg_segments: tuple[tuple[float, float], ...] = ()
    pos_segments: tuple[tuple[float, float], ...] = ()
    is_convex: bool = True


@dataclass(frozen=True)
class _GridStepModel:
    """Per-step grid cost model around a kink power level."""

    p_min_kw: float
    p_max_kw: float
    kink_kw: float
    segments: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class _RealizationResult:
    """Physical dispatch and exact additive cost breakdown for one benchmark."""

    net_grid_phys_kw: list[float]
    imbalance_up_kw: list[float]
    imbalance_dn_kw: list[float]
    bess_charge_kw: list[float]
    bess_discharge_kw: list[float]
    bess_soc_kwh: list[float]
    pv_curtailment_kw: list[float]
    load_shed_kw: list[float]
    da_cost_eur: float
    id_trade_cost_eur: float
    id_fee_eur: float
    brp_imbalance_cost_eur: float
    degradation_cost_eur: float
    voll_cost_eur: float
    total_cost_eur: float
    total_imbalance_up_kwh: float
    total_imbalance_dn_kwh: float
    total_imbalance_volume_kwh: float
    total_bess_charge_kwh: float
    total_bess_discharge_kwh: float
    total_pv_curtailment_kwh: float
    total_load_shed_kwh: float
    max_kirchhoff_residual_kw: float
    max_soc_residual_kwh: float


# ---------------------------------------------------------------------------
# Strict Input Validation
# ---------------------------------------------------------------------------


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
    max_value: float | None = None,
) -> float:
    """Validate a finite numeric scalar, rejecting bool, NaN, and +/-Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {result}")
    if strictly_positive and result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {result}")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {result}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {result}")
    return result


def _require_bool(value: Any, name: str) -> bool:
    """Validate a strict boolean flag."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
) -> list[float]:
    """Validate a non-empty 1D numeric sequence of finite floats."""
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    n = len(value)
    if n == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_len is not None and n != expected_len:
        raise ValueError(
            f"{name} length {n} does not match expected length {expected_len}"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(_require_finite_float(item, f"{name}[{idx}]", min_value=min_value))
    return out


def _require_scalar_or_series(
    value: Any,
    name: str,
    horizon: int,
    *,
    min_value: float | None = None,
) -> list[float]:
    """Validate either a scalar float broadcast to horizon or a length-horizon series."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _require_finite_float(value, name, min_value=min_value)
        return [scalar] * horizon
    return _require_series(value, name, expected_len=horizon, min_value=min_value)


def _parse_tier_ladder(
    raw_tiers: Any,
    name: str,
    *,
    ascending: bool,
) -> tuple[tuple[float, float], ...]:
    """Validate an order-book ladder of (price_eur_per_kwh, volume_kw) pairs."""
    if isinstance(raw_tiers, (str, bytes, Mapping)) or not isinstance(
        raw_tiers, Sequence
    ):
        raise ValueError(f"{name} must be a sequence of (price, volume_kw) tiers")

    parsed: list[tuple[float, float]] = []
    prev_price: float | None = None
    for idx, entry in enumerate(raw_tiers):
        if isinstance(entry, Mapping):
            if "price_eur_per_kwh" not in entry or "volume_kw" not in entry:
                raise ValueError(
                    f"{name}[{idx}] dict must contain 'price_eur_per_kwh' and 'volume_kw'"
                )
            price = _require_finite_float(
                entry["price_eur_per_kwh"], f"{name}[{idx}].price_eur_per_kwh"
            )
            vol = _require_finite_float(
                entry["volume_kw"], f"{name}[{idx}].volume_kw", min_value=0.0
            )
        elif (
            not isinstance(entry, (str, bytes))
            and isinstance(entry, Sequence)
            and len(entry) == 2
        ):
            price = _require_finite_float(entry[0], f"{name}[{idx}][0]")
            vol = _require_finite_float(entry[1], f"{name}[{idx}][1]", min_value=0.0)
        else:
            raise ValueError(
                f"{name}[{idx}] must be a (price, volume_kw) pair or mapping"
            )

        if prev_price is not None:
            if ascending and price < prev_price:
                raise ValueError(
                    f"{name} ask prices must be non-decreasing: "
                    f"tier {idx} ({price}) < tier {idx - 1} ({prev_price})"
                )
            if not ascending and price > prev_price:
                raise ValueError(
                    f"{name} bid prices must be non-increasing: "
                    f"tier {idx} ({price}) > tier {idx - 1} ({prev_price})"
                )
        prev_price = price
        parsed.append((price, vol))

    return tuple(parsed)


def _validate_non_crossed_book(
    ask_tiers: tuple[tuple[float, float], ...],
    bid_tiers: tuple[tuple[float, float], ...],
    label: str,
) -> None:
    """Reject crossed order books where best resting ask < best resting bid."""
    best_ask: float | None = None
    for price, vol in ask_tiers:
        if vol > 0.0:
            best_ask = price
            break
    best_bid: float | None = None
    for price, vol in bid_tiers:
        if vol > 0.0:
            best_bid = price
            break
    if best_ask is not None and best_bid is not None and best_ask < best_bid:
        raise ValueError(
            f"{label}: crossed order book (best ask {best_ask} < best bid {best_bid})"
        )


def _parse_bess_spec(raw_bess: Any) -> _BessSpec:
    """Validate optional BESS dictionary into an immutable ``_BessSpec``."""
    if raw_bess is None:
        return _BessSpec(
            capacity_kwh=0.0,
            max_charge_kw=0.0,
            max_discharge_kw=0.0,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
            soc_min_kwh=0.0,
            soc_max_kwh=0.0,
            soc_init_kwh=0.0,
            terminal_soc_min_kwh=0.0,
            terminal_soc_max_kwh=0.0,
            degradation_cost_eur_per_kwh=0.0,
        )
    if not isinstance(raw_bess, Mapping):
        raise ValueError("bess must be a mapping or None")

    cap = _require_finite_float(
        raw_bess.get("capacity_kwh", 0.0), "bess.capacity_kwh", min_value=0.0
    )
    p_ch_max = _require_finite_float(
        raw_bess.get("max_charge_kw", 0.0), "bess.max_charge_kw", min_value=0.0
    )
    p_dis_max = _require_finite_float(
        raw_bess.get("max_discharge_kw", p_ch_max),
        "bess.max_discharge_kw",
        min_value=0.0,
    )
    eta_c = _require_finite_float(
        raw_bess.get("charge_efficiency", 0.95),
        "bess.charge_efficiency",
        strictly_positive=True,
        max_value=1.0,
    )
    eta_d = _require_finite_float(
        raw_bess.get("discharge_efficiency", 0.95),
        "bess.discharge_efficiency",
        strictly_positive=True,
        max_value=1.0,
    )
    soc_min = _require_finite_float(
        raw_bess.get("soc_min_kwh", 0.0),
        "bess.soc_min_kwh",
        min_value=0.0,
        max_value=cap,
    )
    soc_max = _require_finite_float(
        raw_bess.get("soc_max_kwh", cap),
        "bess.soc_max_kwh",
        min_value=soc_min,
        max_value=cap,
    )
    soc_init = _require_finite_float(
        raw_bess.get("soc_init_kwh", soc_min),
        "bess.soc_init_kwh",
        min_value=soc_min,
        max_value=soc_max,
    )
    enforce_cyclic = _require_bool(
        raw_bess.get("enforce_cyclic_soc", False), "bess.enforce_cyclic_soc"
    )
    raw_t_min = raw_bess.get("terminal_soc_min_kwh")
    raw_t_max = raw_bess.get("terminal_soc_max_kwh")
    if enforce_cyclic:
        if raw_t_min is not None or raw_t_max is not None:
            raise ValueError(
                "bess.enforce_cyclic_soc cannot be combined with explicit "
                "terminal_soc_min_kwh or terminal_soc_max_kwh"
            )
        t_min = soc_init
        t_max = soc_init
    else:
        t_min = (
            _require_finite_float(
                raw_t_min,
                "bess.terminal_soc_min_kwh",
                min_value=soc_min,
                max_value=soc_max,
            )
            if raw_t_min is not None
            else soc_min
        )
        t_max = (
            _require_finite_float(
                raw_t_max,
                "bess.terminal_soc_max_kwh",
                min_value=t_min,
                max_value=soc_max,
            )
            if raw_t_max is not None
            else soc_max
        )
    c_deg = _require_finite_float(
        raw_bess.get("degradation_cost_eur_per_kwh", 0.0),
        "bess.degradation_cost_eur_per_kwh",
        min_value=0.0,
    )

    return _BessSpec(
        capacity_kwh=cap,
        max_charge_kw=p_ch_max,
        max_discharge_kw=p_dis_max,
        charge_efficiency=eta_c,
        discharge_efficiency=eta_d,
        soc_min_kwh=soc_min,
        soc_max_kwh=soc_max,
        soc_init_kwh=soc_init,
        terminal_soc_min_kwh=t_min,
        terminal_soc_max_kwh=t_max,
        degradation_cost_eur_per_kwh=c_deg,
    )


def _parse_order_book(
    params: Mapping[str, Any],
    horizon: int,
    default_liquidity_kw: list[float],
) -> list[_OrderBookStep]:
    """Parse multi-tier or single-tier SIDC order book across the full horizon."""
    raw_gate = params.get("id_gate_open")
    if raw_gate is None:
        gate_open = [True] * horizon
    else:
        if isinstance(raw_gate, (str, bytes, Mapping)) or not isinstance(
            raw_gate, Sequence
        ):
            raise ValueError("id_gate_open must be a sequence of booleans")
        if len(raw_gate) != horizon:
            raise ValueError(
                f"id_gate_open length {len(raw_gate)} does not match horizon {horizon}"
            )
        gate_open = [
            _require_bool(flag, f"id_gate_open[{idx}]")
            for idx, flag in enumerate(raw_gate)
        ]

    raw_ask_tiers = params.get("id_ask_tiers")
    raw_bid_tiers = params.get("id_bid_tiers")
    raw_liq = params.get("id_liquidity_limit_kw")
    liq_series = (
        _require_scalar_or_series(
            raw_liq, "id_liquidity_limit_kw", horizon, min_value=0.0
        )
        if raw_liq is not None
        else default_liquidity_kw
    )

    ask_ladders: list[tuple[tuple[float, float], ...]] = []
    if raw_ask_tiers is not None:
        if isinstance(raw_ask_tiers, (str, bytes, Mapping)) or not isinstance(
            raw_ask_tiers, Sequence
        ):
            raise ValueError(
                "id_ask_tiers must be a horizon-length sequence of ladders"
            )
        if len(raw_ask_tiers) != horizon:
            raise ValueError(
                f"id_ask_tiers length {len(raw_ask_tiers)} does not match horizon {horizon}"
            )
        for t in range(horizon):
            ask_ladders.append(
                _parse_tier_ladder(
                    raw_ask_tiers[t], f"id_ask_tiers[{t}]", ascending=True
                )
            )
    else:
        if "id_ask_price_eur_per_kwh" not in params:
            raise ValueError("Provide either id_ask_tiers or id_ask_price_eur_per_kwh")
        ask_prices = _require_series(
            params["id_ask_price_eur_per_kwh"],
            "id_ask_price_eur_per_kwh",
            expected_len=horizon,
        )
        for t in range(horizon):
            ask_ladders.append(((ask_prices[t], liq_series[t]),))

    bid_ladders: list[tuple[tuple[float, float], ...]] = []
    if raw_bid_tiers is not None:
        if isinstance(raw_bid_tiers, (str, bytes, Mapping)) or not isinstance(
            raw_bid_tiers, Sequence
        ):
            raise ValueError(
                "id_bid_tiers must be a horizon-length sequence of ladders"
            )
        if len(raw_bid_tiers) != horizon:
            raise ValueError(
                f"id_bid_tiers length {len(raw_bid_tiers)} does not match horizon {horizon}"
            )
        for t in range(horizon):
            bid_ladders.append(
                _parse_tier_ladder(
                    raw_bid_tiers[t], f"id_bid_tiers[{t}]", ascending=False
                )
            )
    else:
        if "id_bid_price_eur_per_kwh" not in params:
            raise ValueError("Provide either id_bid_tiers or id_bid_price_eur_per_kwh")
        bid_prices = _require_series(
            params["id_bid_price_eur_per_kwh"],
            "id_bid_price_eur_per_kwh",
            expected_len=horizon,
        )
        for t in range(horizon):
            bid_ladders.append(((bid_prices[t], liq_series[t]),))

    steps: list[_OrderBookStep] = []
    for t in range(horizon):
        _validate_non_crossed_book(ask_ladders[t], bid_ladders[t], f"order_book[t={t}]")
        steps.append(
            _OrderBookStep(
                ask_tiers=ask_ladders[t],
                bid_tiers=bid_ladders[t],
                gate_open=gate_open[t],
            )
        )
    return steps


# ---------------------------------------------------------------------------
# Public Order-Book Clearing Function
# ---------------------------------------------------------------------------


def clear_intraday_order_book(params: Mapping[str, Any]) -> dict[str, Any]:
    """Clear a signed SIDC/XBID intraday order against piecewise-linear liquidity tiers.

    Parameters
    ----------
    params:
        Dictionary with keys:
        - ``requested_kw`` (float): signed power (``> 0`` buy, ``< 0`` sell).
        - ``dt_hours`` (float, default 1.0): time step duration in hours (``> 0``).
        - ``ask_tiers`` (optional sequence of ``(price, volume_kw)`` or mappings):
          ascending ask ladder. Falls back to single-tier
          ``(id_ask_price_eur_per_kwh, id_liquidity_limit_kw)``.
        - ``bid_tiers`` (optional sequence of ``(price, volume_kw)`` or mappings):
          descending bid ladder. Falls back to single-tier
          ``(id_bid_price_eur_per_kwh, id_liquidity_limit_kw)``.
        - ``id_fee_eur_per_kwh`` (float, default 0.0): exchange transaction fee.
        - ``gate_open`` (bool, default True): when False, zero volume clears.

    Returns
    -------
    dict[str, Any]
        Cleared buy/sell power, unfilled power, trade cost, exchange fee,
        total cost, VWAP, order-book slippage, and per-tier fill breakdown.
    """
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")
    if "requested_kw" not in params:
        raise ValueError("requested_kw is required")

    requested_kw = _require_finite_float(params["requested_kw"], "requested_kw")
    dt_hours = _require_finite_float(
        params.get("dt_hours", 1.0), "dt_hours", strictly_positive=True
    )
    id_fee = _require_finite_float(
        params.get("id_fee_eur_per_kwh", 0.0), "id_fee_eur_per_kwh", min_value=0.0
    )
    gate_open = _require_bool(params.get("gate_open", True), "gate_open")

    raw_liq = params.get("id_liquidity_limit_kw", _DEFAULT_GRID_LIMIT_KW)
    liq_kw = _require_finite_float(raw_liq, "id_liquidity_limit_kw", min_value=0.0)

    if "ask_tiers" in params and params["ask_tiers"] is not None:
        ask_tiers = _parse_tier_ladder(params["ask_tiers"], "ask_tiers", ascending=True)
    elif "id_ask_price_eur_per_kwh" in params:
        ask_p = _require_finite_float(
            params["id_ask_price_eur_per_kwh"], "id_ask_price_eur_per_kwh"
        )
        ask_tiers = ((ask_p, liq_kw),)
    else:
        ask_tiers = ()

    if "bid_tiers" in params and params["bid_tiers"] is not None:
        bid_tiers = _parse_tier_ladder(
            params["bid_tiers"], "bid_tiers", ascending=False
        )
    elif "id_bid_price_eur_per_kwh" in params:
        bid_p = _require_finite_float(
            params["id_bid_price_eur_per_kwh"], "id_bid_price_eur_per_kwh"
        )
        bid_tiers = ((bid_p, liq_kw),)
    else:
        bid_tiers = ()

    _validate_non_crossed_book(ask_tiers, bid_tiers, "clear_intraday_order_book")

    return _clear_order_book_internal(
        requested_kw=requested_kw,
        dt_hours=dt_hours,
        ask_tiers=ask_tiers,
        bid_tiers=bid_tiers,
        id_fee_eur_per_kwh=id_fee,
        gate_open=gate_open,
    )


def _clear_order_book_internal(
    *,
    requested_kw: float,
    dt_hours: float,
    ask_tiers: tuple[tuple[float, float], ...],
    bid_tiers: tuple[tuple[float, float], ...],
    id_fee_eur_per_kwh: float,
    gate_open: bool,
) -> dict[str, Any]:
    """Internal validated order-book clearing kernel."""
    if not gate_open or requested_kw == 0.0:
        return {
            "filled_buy_kw": 0.0,
            "filled_sell_kw": 0.0,
            "net_filled_kw": 0.0,
            "unfilled_kw": abs(requested_kw),
            "trade_cost_eur": 0.0,
            "fee_eur": 0.0,
            "total_cost_eur": 0.0,
            "vwap_eur_per_kwh": None,
            "slippage_eur_per_kwh": 0.0,
            "tier_fills": [],
            "gate_open": gate_open,
        }

    tier_fills: list[dict[str, float]] = []
    fill_powers: list[float] = []
    fill_costs: list[float] = []

    if requested_kw > 0.0:
        remaining = requested_kw
        best_price: float | None = None
        for price, vol_kw in ask_tiers:
            if vol_kw <= 0.0:
                continue
            if best_price is None:
                best_price = price
            if remaining <= 0.0:
                break
            take = min(remaining, vol_kw)
            cost = take * dt_hours * price
            fill_powers.append(take)
            fill_costs.append(cost)
            tier_fills.append(
                {
                    "price_eur_per_kwh": price,
                    "filled_kw": take,
                    "cost_eur": cost,
                }
            )
            remaining -= take
        filled_buy_kw = math.fsum(fill_powers)
        filled_sell_kw = 0.0
        unfilled_kw = max(0.0, requested_kw - filled_buy_kw)
        trade_cost_eur = math.fsum(fill_costs)
        fee_eur = filled_buy_kw * dt_hours * id_fee_eur_per_kwh
        total_cost_eur = trade_cost_eur + fee_eur
        vwap: float | None = None
        if filled_buy_kw > 0.0 and best_price is not None:
            vwap_val = trade_cost_eur / (filled_buy_kw * dt_hours)
            vwap = vwap_val
            slippage = max(0.0, vwap_val - best_price)
        else:
            slippage = 0.0
    else:
        target_sell = -requested_kw
        remaining = target_sell
        best_price = None
        for price, vol_kw in bid_tiers:
            if vol_kw <= 0.0:
                continue
            if best_price is None:
                best_price = price
            if remaining <= 0.0:
                break
            take = min(remaining, vol_kw)
            # Selling at positive bid price yields negative cost (revenue)
            cost = -take * dt_hours * price
            fill_powers.append(take)
            fill_costs.append(cost)
            tier_fills.append(
                {
                    "price_eur_per_kwh": price,
                    "filled_kw": take,
                    "cost_eur": cost,
                }
            )
            remaining -= take
        filled_buy_kw = 0.0
        filled_sell_kw = math.fsum(fill_powers)
        unfilled_kw = max(0.0, target_sell - filled_sell_kw)
        trade_cost_eur = math.fsum(fill_costs)
        fee_eur = filled_sell_kw * dt_hours * id_fee_eur_per_kwh
        total_cost_eur = trade_cost_eur + fee_eur
        vwap = None
        if filled_sell_kw > 0.0 and best_price is not None:
            vwap_val = (-trade_cost_eur) / (filled_sell_kw * dt_hours)
            vwap = vwap_val
            slippage = max(0.0, best_price - vwap_val)
        else:
            slippage = 0.0

    return {
        "filled_buy_kw": filled_buy_kw,
        "filled_sell_kw": filled_sell_kw,
        "net_filled_kw": filled_buy_kw - filled_sell_kw,
        "unfilled_kw": unfilled_kw,
        "trade_cost_eur": trade_cost_eur,
        "fee_eur": fee_eur,
        "total_cost_eur": total_cost_eur,
        "vwap_eur_per_kwh": vwap,
        "slippage_eur_per_kwh": slippage,
        "tier_fills": tier_fills,
        "gate_open": gate_open,
    }


# ---------------------------------------------------------------------------
# Piecewise-Linear Convex Stage Modeling & Exact O(T log T) BESS DP
# ---------------------------------------------------------------------------


def _merge_sorted_segments(
    segments: Sequence[tuple[float, float]],
) -> tuple[tuple[float, float], ...]:
    """Sort segments by non-decreasing slope, dropping zero-width and merging ties."""
    nonzero = [(w, s) for w, s in segments if w > 0.0]
    nonzero.sort(key=lambda item: item[1])
    merged: list[tuple[float, float]] = []
    for w, s in nonzero:
        if merged and abs(s - merged[-1][1]) <= _SLOPE_TOL * max(1.0, abs(s)):
            prev_w, prev_s = merged[-1]
            merged[-1] = (prev_w + w, prev_s)
        else:
            merged.append((w, s))
    return tuple(merged)


def _build_two_slope_grid_model(
    *,
    p_min_kw: float,
    p_max_kw: float,
    kink_kw: float,
    left_slope: float,
    right_slope: float,
) -> _GridStepModel:
    """Build a 2-segment convex grid cost model on [p_min_kw, p_max_kw] around kink_kw."""
    clamped_kink = min(p_max_kw, max(p_min_kw, kink_kw))
    segs: list[tuple[float, float]] = []
    w_left = clamped_kink - p_min_kw
    if w_left > 0.0:
        segs.append((w_left, left_slope))
    w_right = p_max_kw - clamped_kink
    if w_right > 0.0:
        segs.append((w_right, right_slope))
    return _GridStepModel(
        p_min_kw=p_min_kw,
        p_max_kw=p_max_kw,
        kink_kw=clamped_kink,
        segments=_merge_sorted_segments(segs),
    )


def _build_stage2_grid_model(
    *,
    p_min_kw: float,
    p_max_kw: float,
    p_da_kw: float,
    book: _OrderBookStep,
    id_fee: float,
    exp_imb_def: float,
    exp_imb_surp: float,
) -> _GridStepModel:
    """Build the causal Stage 2 piecewise-linear cost model for planned grid power."""
    if not book.gate_open:
        return _build_two_slope_grid_model(
            p_min_kw=p_min_kw,
            p_max_kw=p_max_kw,
            kink_kw=p_da_kw,
            left_slope=exp_imb_surp,
            right_slope=exp_imb_def,
        )

    # Profitable ask tiers (ascending) for covering positive gap above p_da_kw
    buy_tiers: list[tuple[float, float]] = []
    for price, vol_kw in book.ask_tiers:
        eff_price = price + id_fee
        if vol_kw > 0.0 and eff_price <= exp_imb_def:
            buy_tiers.append((vol_kw, eff_price))

    # Profitable bid tiers (descending) for covering negative gap below p_da_kw
    sell_tiers: list[tuple[float, float]] = []
    for price, vol_kw in book.bid_tiers:
        eff_rev = price - id_fee
        if vol_kw > 0.0 and eff_rev >= exp_imb_surp:
            sell_tiers.append((vol_kw, eff_rev))

    # Build segments on [p_min_kw, p_max_kw] moving left-to-right
    left_segs_rev: list[tuple[float, float]] = []  # from p_da going left toward p_min
    right_segs: list[tuple[float, float]] = []  # from p_da going right toward p_max

    if p_da_kw >= p_min_kw:
        # Handle any part of [p_min_kw, min(p_da_kw, p_max_kw)] via sell tiers
        pre_skip = max(0.0, p_da_kw - p_max_kw)
        left_span = min(p_da_kw, p_max_kw) - p_min_kw
        rem_skip = pre_skip
        rem_span = left_span
        for vol_kw, eff_rev in sell_tiers:
            avail = vol_kw
            if rem_skip > 0.0:
                used = min(rem_skip, avail)
                rem_skip -= used
                avail -= used
            if avail > 0.0 and rem_span > 0.0:
                take = min(rem_span, avail)
                left_segs_rev.append((take, eff_rev))
                rem_span -= take
        if rem_span > 0.0:
            left_segs_rev.append((rem_span, exp_imb_surp))

    if p_da_kw <= p_max_kw:
        # Handle any part of [max(p_da_kw, p_min_kw), p_max_kw] via buy tiers
        pre_skip = max(0.0, p_min_kw - p_da_kw)
        right_span = p_max_kw - max(p_da_kw, p_min_kw)
        rem_skip = pre_skip
        rem_span = right_span
        for vol_kw, eff_price in buy_tiers:
            avail = vol_kw
            if rem_skip > 0.0:
                used = min(rem_skip, avail)
                rem_skip -= used
                avail -= used
            if avail > 0.0 and rem_span > 0.0:
                take = min(rem_span, avail)
                right_segs.append((take, eff_price))
                rem_span -= take
        if rem_span > 0.0:
            right_segs.append((rem_span, exp_imb_def))

    ordered_segs = list(reversed(left_segs_rev)) + right_segs
    # Ensure convexity via lower convex hull if unusual single-price BRP crosses ID book
    convex_segs = _lower_convex_hull_segments(p_min_kw, ordered_segs)
    clamped_kink = min(p_max_kw, max(p_min_kw, p_da_kw))
    return _GridStepModel(
        p_min_kw=p_min_kw,
        p_max_kw=p_max_kw,
        kink_kw=clamped_kink,
        segments=convex_segs,
    )


def _lower_convex_hull_segments(
    x_start: float,
    ordered_segs: Sequence[tuple[float, float]],
) -> tuple[tuple[float, float], ...]:
    """Compute the exact lower convex envelope of contiguous (width, slope) segments."""
    clean = [(w, s) for w, s in ordered_segs if w > 0.0]
    if len(clean) <= 1:
        return tuple(clean)

    # Fast path: already non-decreasing slopes
    is_convex = True
    for i in range(len(clean) - 1):
        if clean[i][1] > clean[i + 1][1] + _SLOPE_TOL * max(1.0, abs(clean[i][1])):
            is_convex = False
            break
    if is_convex:
        return _merge_sorted_segments(clean)

    # Andrew's monotone chain on the piecewise-linear vertices (x_k, y_k)
    pts: list[tuple[float, float]] = [(x_start, 0.0)]
    x_cur = x_start
    y_cur = 0.0
    for w, s in clean:
        x_cur += w
        y_cur += w * s
        pts.append((x_cur, y_cur))

    hull: list[tuple[float, float]] = []
    for pt in pts:
        while len(hull) >= 2:
            x1, y1 = hull[-2]
            x2, y2 = hull[-1]
            x3, y3 = pt
            # Cross product <= 0 means right turn or collinear -> pop middle vertex
            if (x2 - x1) * (y3 - y1) - (y2 - y1) * (x3 - x1) <= 0.0:
                hull.pop()
            else:
                break
        hull.append(pt)

    out: list[tuple[float, float]] = []
    for i in range(len(hull) - 1):
        dx = hull[i + 1][0] - hull[i][0]
        if dx > 0.0:
            slope = (hull[i + 1][1] - hull[i][1]) / dx
            out.append((dx, slope))
    return _merge_sorted_segments(out)


def _build_storage_step_function(
    *,
    grid_model: _GridStepModel,
    demand_kw: float,
    pv_kw: float,
    allow_pv_curtailment: bool,
    voll_eur_per_kwh: float,
    bess: _BessSpec,
    dt_hours: float,
) -> _PwlFunction:
    """Build exact convex piecewise-linear stage cost g_t(delta_e) for one step."""
    c_max = pv_kw if allow_pv_curtailment else 0.0
    s_max = demand_kw

    # Infimal convolution of grid cost H_grid(p_grid) with curtailment (slope 0) and shedding (slope VoLL)
    conv_segs: list[tuple[float, float]] = list(grid_model.segments)
    if c_max > 0.0:
        conv_segs.append((c_max, 0.0))
    if s_max > 0.0:
        conv_segs.append((s_max, voll_eur_per_kwh))
    h_segs = _merge_sorted_segments(conv_segs)

    # Feasible domain of L = demand - pv + p_batt
    l_min = grid_model.p_min_kw - c_max
    l_max = grid_model.p_max_kw + s_max
    l_zero = demand_kw - pv_kw

    # Feasible domain of p_batt = L - l_zero clipped to [-p_dis_max, +p_ch_max]
    pb_lo = max(-bess.max_discharge_kw, l_min - l_zero)
    pb_hi = min(bess.max_charge_kw, l_max - l_zero)
    if pb_lo > pb_hi + _BOUND_TOL:
        raise ValueError(
            "Infeasible physical energy balance: net load violates grid limits "
            "even at maximum BESS power and curtailment/shedding bounds"
        )
    if pb_lo > pb_hi:
        mid = 0.5 * (pb_lo + pb_hi)
        pb_lo = mid
        pb_hi = mid

    # Extract segments of H(l_zero + p_batt) on [pb_lo, pb_hi], split at p_batt = 0
    neg_segs: list[tuple[float, float]] = []  # p_batt in [pb_lo, min(0, pb_hi)]
    pos_segs: list[tuple[float, float]] = []  # p_batt in [max(0, pb_lo), pb_hi]

    cur_pb = l_min - l_zero
    for width_kw, slope_eur_kwh in h_segs:
        seg_a = cur_pb
        seg_b = cur_pb + width_kw
        cur_pb = seg_b

        lo = max(seg_a, pb_lo)
        hi = min(seg_b, pb_hi)
        if hi <= lo:
            continue

        if lo < 0.0:
            neg_hi = min(hi, 0.0)
            w_neg = neg_hi - lo
            if w_neg > 0.0:
                # delta_e = p_batt * dt / eta_d; d(cost)/d(delta_e) = eta_d * (s - c_deg)
                neg_segs.append(
                    (
                        w_neg * dt_hours / bess.discharge_efficiency,
                        bess.discharge_efficiency
                        * (slope_eur_kwh - bess.degradation_cost_eur_per_kwh),
                    )
                )
        if hi > 0.0:
            pos_lo = max(lo, 0.0)
            w_pos = hi - pos_lo
            if w_pos > 0.0:
                # delta_e = eta_c * p_batt * dt; d(cost)/d(delta_e) = (s + c_deg) / eta_c
                pos_segs.append(
                    (
                        w_pos * bess.charge_efficiency * dt_hours,
                        (slope_eur_kwh + bess.degradation_cost_eur_per_kwh)
                        / bess.charge_efficiency,
                    )
                )

    delta_min = (
        pb_lo * dt_hours / bess.discharge_efficiency
        if pb_lo < 0.0
        else pb_lo * bess.charge_efficiency * dt_hours
    )
    delta_max = (
        pb_hi * bess.charge_efficiency * dt_hours
        if pb_hi > 0.0
        else pb_hi * dt_hours / bess.discharge_efficiency
    )

    neg_merged = _merge_sorted_segments(neg_segs)
    pos_merged = _merge_sorted_segments(pos_segs)

    is_convex = True
    if neg_merged and pos_merged:
        if neg_merged[-1][1] > pos_merged[0][1] + _SLOPE_TOL:
            is_convex = False

    if is_convex:
        convex_segs = _merge_sorted_segments(neg_merged + pos_merged)
        return _PwlFunction(
            x_min=delta_min,
            x_max=delta_max,
            segments=convex_segs,
            neg_segments=neg_merged,
            pos_segments=pos_merged,
            is_convex=True,
        )

    return _PwlFunction(
        x_min=delta_min,
        x_max=delta_max,
        segments=neg_merged + pos_merged,
        neg_segments=neg_merged,
        pos_segments=pos_merged,
        is_convex=False,
    )


def _trim_left(
    amount: float,
    min_heap: list[tuple[float, int]],
    rem: dict[int, float],
) -> float:
    """Trim ``amount`` total width from the minimum-slope end of the value function."""
    last_slope = -math.inf
    remaining = amount
    while remaining > _TRIM_TOL:
        while min_heap and min_heap[0][1] not in rem:
            heapq.heappop(min_heap)
        if not min_heap:
            break
        slope, sid = min_heap[0]
        w = rem[sid]
        last_slope = slope
        if w <= remaining + _TRIM_TOL:
            heapq.heappop(min_heap)
            del rem[sid]
            remaining -= w
        else:
            rem[sid] = w - remaining
            remaining = 0.0
    return last_slope


def _trim_right(
    amount: float,
    max_heap: list[tuple[float, int]],
    rem: dict[int, float],
) -> float:
    """Trim ``amount`` total width from the maximum-slope end of the value function."""
    last_slope = math.inf
    remaining = amount
    while remaining > _TRIM_TOL:
        while max_heap and max_heap[0][1] not in rem:
            heapq.heappop(max_heap)
        if not max_heap:
            break
        neg_slope, sid = max_heap[0]
        w = rem[sid]
        last_slope = -neg_slope
        if w <= remaining + _TRIM_TOL:
            heapq.heappop(max_heap)
            del rem[sid]
            remaining -= w
        else:
            rem[sid] = w - remaining
            remaining = 0.0
    return last_slope


def _optimal_delta_interval(
    fn: _PwlFunction,
    shadow_price: float,
) -> tuple[float, float]:
    """Return closed interval [d_lo, d_hi] = argmin_delta [g(delta) - p * delta]."""
    tol = _SLOPE_TOL * max(1.0, abs(shadow_price))
    below_widths: list[float] = []
    at_widths: list[float] = []
    for width, slope in fn.segments:
        if slope < shadow_price - tol:
            below_widths.append(width)
        elif slope <= shadow_price + tol:
            at_widths.append(width)
        else:
            break
    d_lo = min(fn.x_max, fn.x_min + math.fsum(below_widths))
    d_hi = min(fn.x_max, d_lo + math.fsum(at_widths))
    return (d_lo, d_hi)


def _eval_pwl(verts: Sequence[tuple[float, float]], x: float) -> float:
    """Evaluate a continuous PWL function defined by sorted (x, y) vertices."""
    n = len(verts)
    if n == 1 or x <= verts[0][0]:
        return verts[0][1]
    if x >= verts[-1][0]:
        return verts[-1][1]
    lo = 0
    hi = n - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if verts[mid][0] <= x:
            lo = mid
        else:
            hi = mid
    x0, y0 = verts[lo]
    x1, y1 = verts[hi]
    dx = x1 - x0
    if dx <= 0.0:
        return min(y0, y1)
    return y0 + ((x - x0) / dx) * (y1 - y0)


def _clean_pwl(
    verts: Sequence[tuple[float, float]],
    x_tol: float,
) -> list[tuple[float, float]]:
    """Deduplicate near-identical x vertices and drop strictly collinear interior points."""
    if len(verts) <= 1:
        return list(verts)

    dedup: list[tuple[float, float]] = [verts[0]]
    last_idx = len(verts) - 1
    for i in range(1, len(verts)):
        x, y = verts[i]
        px, py = dedup[-1]
        if x - px <= x_tol:
            if i == last_idx:
                if len(dedup) == 1:
                    dedup[0] = (px, min(py, y))
                else:
                    dedup[-1] = (x, min(py, y))
            elif y < py:
                dedup[-1] = (px, y)
        else:
            dedup.append((x, y))

    if len(dedup) <= 2:
        return dedup

    # Drop collinear interior vertices by scale-proportional vertical chord deviation
    max_abs_y = 0.0
    for _, y in dedup:
        ay = y if y >= 0.0 else -y
        if ay > max_abs_y:
            max_abs_y = ay
    y_tol = _SLOPE_TOL * max_abs_y

    out: list[tuple[float, float]] = [dedup[0]]
    n_dedup = len(dedup)
    for i in range(1, n_dedup - 1):
        x0, y0 = out[-1]
        x1, y1 = dedup[i]
        x2, y2 = dedup[i + 1]
        dx = x2 - x0
        if dx <= x_tol:
            continue
        y_chord = y0 + ((x1 - x0) / dx) * (y2 - y0)
        diff = y1 - y_chord
        if diff < 0.0:
            diff = -diff
        if diff <= y_tol:
            continue
        out.append((x1, y1))
    out.append(dedup[-1])
    return out


def _compress_pwl(
    verts: list[tuple[float, float]],
    max_points: int,
    x_tol: float,
) -> list[tuple[float, float]]:
    """Reduce PWL vertex count to <= max_points via min-vertical-deviation pruning.

    Preserves both domain endpoints so reachable SoC intervals stay exact.
    """
    n = len(verts)
    if n <= max_points or max_points < 2:
        return verts

    prev_idx = [i - 1 for i in range(n)]
    next_idx = [i + 1 for i in range(n)]
    alive = [True] * n
    cur_err = [math.inf] * n

    def _vertex_err(idx: int) -> float:
        li = prev_idx[idx]
        ri = next_idx[idx]
        xl, yl = verts[li]
        xi, yi = verts[idx]
        xr, yr = verts[ri]
        dx = xr - xl
        if dx <= x_tol:
            return 0.0
        y_chord = yl + ((xi - xl) / dx) * (yr - yl)
        return abs(yi - y_chord)

    heap: list[tuple[float, int]] = []
    for i in range(1, n - 1):
        err = _vertex_err(i)
        cur_err[i] = err
        heapq.heappush(heap, (err, i))

    remaining = n
    while remaining > max_points and heap:
        err, i = heapq.heappop(heap)
        if not alive[i] or err != cur_err[i]:
            continue
        alive[i] = False
        remaining -= 1
        li = prev_idx[i]
        ri = next_idx[i]
        next_idx[li] = ri
        prev_idx[ri] = li
        if li > 0:
            new_err = _vertex_err(li)
            cur_err[li] = new_err
            heapq.heappush(heap, (new_err, li))
        if ri < n - 1:
            new_err = _vertex_err(ri)
            cur_err[ri] = new_err
            heapq.heappush(heap, (new_err, ri))

    return [verts[i] for i in range(n) if alive[i]]


def _clip_pwl(
    verts: Sequence[tuple[float, float]],
    box_lo: float,
    box_hi: float,
    x_tol: float,
) -> list[tuple[float, float]]:
    """Restrict a PWL function to [box_lo, box_hi]; return [] if disjoint."""
    if not verts:
        return []
    x_first = verts[0][0]
    x_last = verts[-1][0]
    if x_last < box_lo - x_tol or x_first > box_hi + x_tol:
        return []

    left = max(x_first, box_lo)
    right = min(x_last, box_hi)
    if left >= right - x_tol:
        mid = min(box_hi, max(box_lo, 0.5 * (left + right)))
        x_eval = min(x_last, max(x_first, mid))
        return [(mid, _eval_pwl(verts, x_eval))]

    out: list[tuple[float, float]] = [(left, _eval_pwl(verts, left))]
    for x, y in verts:
        if left + x_tol < x < right - x_tol:
            out.append((x, y))
    out.append((right, _eval_pwl(verts, right)))
    return _clean_pwl(out, x_tol)


def _sliding_min_steps(
    f: Sequence[tuple[float, float]],
    width: float,
) -> list[tuple[float, float, float]]:
    """Compute piecewise-constant lower envelope of [(x_i, x_i + width, y_i)] in O(n)."""
    n = len(f)
    dq: deque[tuple[float, float]] = deque()
    steps: list[tuple[float, float, float]] = []
    i_add = 0
    i_exp = 0

    while i_add < n or i_exp < n:
        next_add = f[i_add][0] if i_add < n else math.inf
        next_exp = f[i_exp][0] + width if i_exp < n else math.inf
        t_cur = next_add if next_add <= next_exp else next_exp

        while i_exp < n and f[i_exp][0] + width <= t_cur:
            i_exp += 1
        while dq and dq[0][0] <= t_cur:
            dq.popleft()

        while i_add < n and f[i_add][0] <= t_cur:
            xi, yi = f[i_add]
            exp_x = xi + width
            while dq and dq[-1][1] >= yi:
                dq.pop()
            dq.append((exp_x, yi))
            i_add += 1

        if not dq:
            continue

        n_add = f[i_add][0] if i_add < n else math.inf
        n_exp = f[i_exp][0] + width if i_exp < n else math.inf
        t_next = n_add if n_add <= n_exp else n_exp
        if math.isfinite(t_next) and t_next > t_cur:
            h_val = dq[0][1]
            if steps and steps[-1][2] == h_val and steps[-1][1] == t_cur:
                steps[-1] = (steps[-1][0], t_next, h_val)
            else:
                steps.append((t_cur, t_next, h_val))
    return steps


def _clamp_pwl_by_steps(
    curve: Sequence[tuple[float, float]],
    steps: Sequence[tuple[float, float, float]],
    x_tol: float,
) -> list[tuple[float, float]]:
    """Return pointwise minimum of a continuous PWL curve and piecewise-constant steps."""
    if not steps or len(curve) <= 1:
        return list(curve)

    out: list[tuple[float, float]] = []
    n_steps = len(steps)
    is_ = 0

    for ic in range(len(curve) - 1):
        x0, y0 = curve[ic]
        x1, y1 = curve[ic + 1]
        dx = x1 - x0
        if dx <= 0.0:
            continue
        slope = (y1 - y0) / dx
        x_cur = x0
        while x_cur < x1:
            while is_ < n_steps and steps[is_][1] <= x_cur:
                is_ += 1
            if is_ >= n_steps or steps[is_][0] >= x1:
                out.append((x_cur, y0 + (x_cur - x0) * slope))
                x_cur = x1
            elif steps[is_][0] > x_cur:
                x_next = steps[is_][0]
                out.append((x_cur, y0 + (x_cur - x0) * slope))
                x_cur = x_next
            else:
                s_hi = steps[is_][1]
                h_val = steps[is_][2]
                x_next = x1 if x1 <= s_hi else s_hi
                m0 = y0 + (x_cur - x0) * slope
                m1 = y0 + (x_next - x0) * slope
                out.append((x_cur, m0 if m0 <= h_val else h_val))
                if (m0 < h_val and m1 > h_val) or (m0 > h_val and m1 < h_val):
                    t = (h_val - m0) / (m1 - m0)
                    xc = x_cur + t * (x_next - x_cur)
                    if x_cur + x_tol < xc < x_next - x_tol:
                        out.append((xc, h_val))
                x_cur = x_next

    end_x, end_y = curve[-1]
    while is_ < n_steps and steps[is_][1] < end_x:
        is_ += 1
    if is_ < n_steps and steps[is_][0] <= end_x <= steps[is_][1]:
        h_end = steps[is_][2]
        if h_end < end_y:
            end_y = h_end
    out.append((end_x, end_y))
    return _clean_pwl(out, x_tol)


def _convolve_single_segment(
    verts: Sequence[tuple[float, float]],
    width: float,
    slope: float,
    x_tol: float,
) -> list[tuple[float, float]]:
    """Exact O(n) infimal convolution of any PWL curve with segment [0, width] of given slope."""
    if width <= 0.0 or not verts:
        return list(verts)

    if len(verts) == 1:
        x0, y0 = verts[0]
        return [(x0, y0), (x0 + width, y0 + width * slope)]

    x_ref = verts[0][0]
    tilted = [(x, y - slope * (x - x_ref)) for x, y in verts]
    steps = _sliding_min_steps(tilted, width)

    a = tilted[0][0]
    b = tilted[-1][0]
    shifted = [(x + width, y) for x, y in tilted]

    if a + width <= b + x_tol:
        edge_min = _min_two_pwl(tilted, shifted, x_tol)
        f_env = _clamp_pwl_by_steps(edge_min, steps, x_tol)
    else:
        left_env = _clamp_pwl_by_steps(tilted, steps, x_tol)
        right_env = _clamp_pwl_by_steps(shifted, steps, x_tol)
        f_env = _clean_pwl(left_env + right_env, x_tol)

    return [(x, y + slope * (x - x_ref)) for x, y in f_env]


def _convolve_convex_branch(
    verts: Sequence[tuple[float, float]],
    branch_x_min: float,
    branch_y_start: float,
    branch_segs: Sequence[tuple[float, float]],
    box_lo: float,
    box_hi: float,
    x_tol: float,
    max_points: int,
) -> list[tuple[float, float]]:
    """Exact associative infimal convolution of any PWL curve with a convex stage branch."""
    cur = [(x + branch_x_min, y + branch_y_start) for x, y in verts]
    rem_w = math.fsum(w for w, _ in branch_segs if w > 0.0)
    cur = _clip_pwl(cur, box_lo - rem_w, box_hi, x_tol)
    if not cur:
        return []
    for w, s in branch_segs:
        if w > 0.0:
            rem_w -= w
            if rem_w < 0.0:
                rem_w = 0.0
            cur = _convolve_single_segment(cur, w, s, x_tol)
            cur = _clip_pwl(cur, box_lo - rem_w, box_hi, x_tol)
            if not cur:
                return []
            if len(cur) > max_points:
                cur = _compress_pwl(cur, max_points, x_tol)
    return cur


def _min_two_pwl(
    a: Sequence[tuple[float, float]],
    b: Sequence[tuple[float, float]],
    x_tol: float,
) -> list[tuple[float, float]]:
    """Compute the exact pointwise lower envelope of two overlapping PWL curves."""
    na = len(a)
    nb = len(b)
    if na == 0:
        return list(b)
    if nb == 0:
        return list(a)
    if na == 1 and nb == 1:
        return [(a[0][0], min(a[0][1], b[0][1]))]
    if na == 1:
        xa, ya = a[0]
        if abs(xa - b[0][0]) <= x_tol:
            return [(b[0][0], min(ya, b[0][1]))] + list(b[1:])
        if abs(xa - b[-1][0]) <= x_tol:
            return list(b[:-1]) + [(b[-1][0], min(ya, b[-1][1]))]
        return list(b)
    if nb == 1:
        xb, yb = b[0]
        if abs(xb - a[0][0]) <= x_tol:
            return [(a[0][0], min(yb, a[0][1]))] + list(a[1:])
        if abs(xb - a[-1][0]) <= x_tol:
            return list(a[:-1]) + [(a[-1][0], min(yb, a[-1][1]))]
        return list(a)

    ax_lo = a[0][0]
    ax_hi = a[-1][0]
    bx_lo = b[0][0]
    bx_hi = b[-1][0]
    ov_lo = max(ax_lo, bx_lo)
    ov_hi = min(ax_hi, bx_hi)

    out: list[tuple[float, float]] = []

    if ax_lo < ov_lo - x_tol:
        for pt in a:
            if pt[0] < ov_lo - x_tol:
                out.append(pt)
            else:
                break
    elif bx_lo < ov_lo - x_tol:
        for pt in b:
            if pt[0] < ov_lo - x_tol:
                out.append(pt)
            else:
                break

    if ov_hi <= ov_lo + x_tol:
        mid = 0.5 * (ov_lo + ov_hi)
        ya = _eval_pwl(a, min(ax_hi, max(ax_lo, mid)))
        yb = _eval_pwl(b, min(bx_hi, max(bx_lo, mid)))
        out.append((mid, min(ya, yb)))
    else:
        ia = 0
        while ia + 1 < na - 1 and a[ia + 1][0] <= ov_lo:
            ia += 1
        ib = 0
        while ib + 1 < nb - 1 and b[ib + 1][0] <= ov_lo:
            ib += 1

        x_cur = ov_lo
        while x_cur < ov_hi:
            while ia + 1 < na - 1 and a[ia + 1][0] <= x_cur:
                ia += 1
            while ib + 1 < nb - 1 and b[ib + 1][0] <= x_cur:
                ib += 1

            ax0, ay0 = a[ia]
            ax1, ay1 = a[ia + 1]
            bx0, by0 = b[ib]
            bx1, by1 = b[ib + 1]
            x_next = min(ov_hi, ax1, bx1)
            if x_next <= x_cur:
                break

            adx = ax1 - ax0
            bdx = bx1 - bx0
            ya0 = ay0 + ((x_cur - ax0) / adx) * (ay1 - ay0) if adx > 0.0 else ay0
            ya1 = ay0 + ((x_next - ax0) / adx) * (ay1 - ay0) if adx > 0.0 else ay1
            yb0 = by0 + ((x_cur - bx0) / bdx) * (by1 - by0) if bdx > 0.0 else by0
            yb1 = by0 + ((x_next - bx0) / bdx) * (by1 - by0) if bdx > 0.0 else by1

            out.append((x_cur, min(ya0, yb0)))

            d0 = ya0 - yb0
            d1 = ya1 - yb1
            if (d0 > 0.0 and d1 < 0.0) or (d0 < 0.0 and d1 > 0.0):
                t = d0 / (d0 - d1)
                xc = x_cur + t * (x_next - x_cur)
                yc = ya0 + t * (ya1 - ya0)
                if x_cur + x_tol < xc < x_next - x_tol:
                    out.append((xc, yc))

            x_cur = x_next

        out.append((ov_hi, min(_eval_pwl(a, ov_hi), _eval_pwl(b, ov_hi))))

    if ax_hi > ov_hi + x_tol:
        for pt in a:
            if pt[0] > ov_hi + x_tol:
                out.append(pt)
    elif bx_hi > ov_hi + x_tol:
        for pt in b:
            if pt[0] > ov_hi + x_tol:
                out.append(pt)

    return _clean_pwl(out, x_tol)


def _build_stage_pwl_and_branches(
    fn: _PwlFunction,
    x_tol: float,
) -> tuple[
    list[tuple[float, float]],
    list[tuple[float, float, float, tuple[tuple[float, float], ...]]],
]:
    """Return exact stage-cost vertices and convex branches for one step function."""
    if fn.is_convex:
        verts: list[tuple[float, float]] = [(fn.x_min, 0.0)]
        x_cur = fn.x_min
        y_cur = 0.0
        for w, s in fn.segments:
            if w > 0.0:
                x_cur += w
                y_cur += w * s
                verts.append((x_cur, y_cur))
        if len(verts) >= 2:
            verts[-1] = (fn.x_max, verts[-1][1])
        branches = [(fn.x_min, fn.x_max, 0.0, fn.segments)]
        return (_clean_pwl(verts, x_tol), branches)

    y_neg_start = -math.fsum(w * s for w, s in fn.neg_segments)
    verts = [(fn.x_min, y_neg_start)]
    x_cur = fn.x_min
    y_cur = y_neg_start
    for w, s in fn.neg_segments:
        if w > 0.0:
            x_cur += w
            y_cur += w * s
            verts.append((x_cur, y_cur))
    verts[-1] = (0.0, 0.0)

    x_cur = 0.0
    y_cur = 0.0
    for w, s in fn.pos_segments:
        if w > 0.0:
            x_cur += w
            y_cur += w * s
            verts.append((x_cur, y_cur))
    if len(verts) >= 2:
        verts[-1] = (fn.x_max, verts[-1][1])

    branches = [
        (fn.x_min, 0.0, y_neg_start, fn.neg_segments),
        (0.0, fn.x_max, 0.0, fn.pos_segments),
    ]
    return (_clean_pwl(verts, x_tol), branches)


def _solve_bess_dp_nonconvex(
    step_fns: Sequence[_PwlFunction],
    bess: _BessSpec,
) -> list[float]:
    """Exact continuous PWL lower-envelope Bellman solver for single-mode BESS dispatch.

    Handles concave negative-price kinks at delta_e = 0 without convex-hull
    relaxation, using scale-proportional tolerances and bounded PWL vertex
    compression for predictable runtime on long negative-price horizons.
    """
    horizon = len(step_fns)
    e_min = bess.soc_min_kwh
    e_max = bess.soc_max_kwh
    usable_cap = e_max - e_min
    if usable_cap <= 0.0:
        return [bess.soc_init_kwh] * (horizon + 1)

    x_tol = 1e-12 * usable_cap
    rel_init = bess.soc_init_kwh - e_min
    rel_t_min = bess.terminal_soc_min_kwh - e_min
    rel_t_max = bess.terminal_soc_max_kwh - e_min

    v_table: list[list[tuple[float, float]]] = [[(rel_init, 0.0)]]
    stage_pwls: list[list[tuple[float, float]]] = []

    for t in range(horizon):
        fn = step_fns[t]
        v_prev = v_table[t]
        g_verts, branches = _build_stage_pwl_and_branches(fn, x_tol)
        stage_pwls.append(g_verts)

        lo_e = v_prev[0][0] + fn.x_min
        hi_e = v_prev[-1][0] + fn.x_max
        box_lo = rel_t_min if t == horizon - 1 else 0.0
        box_hi = rel_t_max if t == horizon - 1 else usable_cap

        if hi_e < box_lo - _BOUND_TOL or lo_e > box_hi + _BOUND_TOL:
            raise ValueError(
                f"Infeasible BESS trajectory at step {t}: reachable SoC "
                f"[{e_min + lo_e:.6f}, {e_min + hi_e:.6f}] does not intersect "
                f"[{e_min + box_lo:.6f}, {e_min + box_hi:.6f}]"
            )

        if hi_e <= box_lo + x_tol:
            v_next: list[tuple[float, float]] = [(box_lo, 0.0)]
        elif lo_e >= box_hi - x_tol:
            v_next = [(box_hi, 0.0)]
        else:
            branch_envs: list[list[tuple[float, float]]] = []
            for bx_min, _bx_max, by_start, b_segs in branches:
                clipped = _convolve_convex_branch(
                    v_prev,
                    bx_min,
                    by_start,
                    b_segs,
                    box_lo,
                    box_hi,
                    x_tol,
                    _MAX_PWL_POINTS,
                )
                if clipped:
                    branch_envs.append(clipped)

            if not branch_envs:
                mid = min(
                    box_hi, max(box_lo, 0.5 * (max(lo_e, box_lo) + min(hi_e, box_hi)))
                )
                v_next = [(mid, 0.0)]
            elif len(branch_envs) == 1:
                v_next = branch_envs[0]
            else:
                v_next = _min_two_pwl(branch_envs[0], branch_envs[1], x_tol)

            if len(v_next) > _MAX_PWL_POINTS:
                v_next = _compress_pwl(v_next, _MAX_PWL_POINTS, x_tol)

            # Re-zero minimum value at each step to prevent floating-point drift
            min_y = min(y for _, y in v_next)
            v_next = [(x, y - min_y) for x, y in v_next]

        v_table.append(v_next)

    # Backward trajectory recovery using exact stage costs
    rel_soc = [0.0] * (horizon + 1)
    v_term = v_table[horizon]
    best_x = v_term[0][0]
    best_y = v_term[0][1]
    best_dist = abs(best_x - rel_init)
    v_term_scale = max((abs(y) for _, y in v_term), default=0.0)
    for x, y in v_term[1:]:
        tol = _SLOPE_TOL * max(v_term_scale, abs(y), abs(best_y))
        dist = abs(x - rel_init)
        if y < best_y - tol or (abs(y - best_y) <= tol and dist < best_dist - x_tol):
            best_x = x
            best_y = y
            best_dist = dist
    rel_soc[horizon] = best_x

    for t in range(horizon - 1, -1, -1):
        v_prev = v_table[t]
        g_verts = stage_pwls[t]
        fn = step_fns[t]
        e_next = rel_soc[t + 1]
        a_t = v_prev[0][0]
        b_t = v_prev[-1][0]
        u_lo = max(a_t, e_next - fn.x_max)
        u_hi = min(b_t, e_next - fn.x_min)

        if u_lo >= u_hi - x_tol:
            rel_soc[t] = min(b_t, max(a_t, 0.5 * (u_lo + u_hi)))
            continue

        candidates: list[float] = [u_lo, u_hi]
        if u_lo < e_next < u_hi:
            candidates.append(e_next)
        for vx, _ in v_prev:
            if u_lo < vx < u_hi:
                candidates.append(vx)
        for gx, _ in g_verts:
            ce = e_next - gx
            if u_lo < ce < u_hi:
                candidates.append(ce)

        step_scale = max(
            max((abs(vy) for _, vy in v_prev), default=0.0),
            max((abs(gy) for _, gy in g_verts), default=0.0),
        )
        chosen_e = u_lo
        chosen_val = math.inf
        chosen_dist = math.inf
        for cand in candidates:
            delta_e = min(fn.x_max, max(fn.x_min, e_next - cand))
            val = _eval_pwl(v_prev, cand) + _eval_pwl(g_verts, delta_e)
            dist = abs(cand - e_next)
            tol = _SLOPE_TOL * max(
                step_scale,
                abs(val),
                abs(chosen_val) if math.isfinite(chosen_val) else 0.0,
            )
            if val < chosen_val - tol or (
                abs(val - chosen_val) <= tol and dist < chosen_dist - x_tol
            ):
                chosen_val = val
                chosen_e = cand
                chosen_dist = dist
        rel_soc[t] = chosen_e

    soc = [0.0] * (horizon + 1)
    soc[0] = bess.soc_init_kwh
    for t in range(1, horizon + 1):
        box_lo_abs = bess.terminal_soc_min_kwh if t == horizon else e_min
        box_hi_abs = bess.terminal_soc_max_kwh if t == horizon else e_max
        soc[t] = min(box_hi_abs, max(box_lo_abs, e_min + rel_soc[t]))
    return soc


def _solve_bess_dp(
    step_fns: Sequence[_PwlFunction],
    bess: _BessSpec,
) -> list[float]:
    """Exact BESS Bellman solver: O(T log T) convex DP, PWL lower-envelope for non-convex kinks.

    Returns an optimal energy trajectory ``soc[0..T]`` (length ``T + 1``).
    """
    horizon = len(step_fns)
    if not bess.active:
        return [bess.soc_init_kwh] * (horizon + 1)

    if any(not fn.is_convex for fn in step_fns):
        return _solve_bess_dp_nonconvex(step_fns, bess)

    e_min = bess.soc_min_kwh
    e_max = bess.soc_max_kwh
    t_min = bess.terminal_soc_min_kwh
    t_max = bess.terminal_soc_max_kwh

    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []
    rem: dict[int, float] = {}
    next_id = 0

    lo_e = bess.soc_init_kwh
    hi_e = bess.soc_init_kwh
    lam_low: list[float] = [-math.inf] * (horizon + 1)
    lam_high: list[float] = [math.inf] * (horizon + 1)

    # Forward Bellman derivative propagation via infimal convolution + clipping
    for t in range(horizon):
        fn = step_fns[t]
        lo_e += fn.x_min
        hi_e += fn.x_max
        for width, slope in fn.segments:
            if width > 0.0:
                sid = next_id
                next_id += 1
                rem[sid] = width
                heapq.heappush(min_heap, (slope, sid))
                heapq.heappush(max_heap, (-slope, sid))

        box_lo = t_min if t == horizon - 1 else e_min
        box_hi = t_max if t == horizon - 1 else e_max

        if hi_e < box_lo - _BOUND_TOL or lo_e > box_hi + _BOUND_TOL:
            raise ValueError(
                f"Infeasible BESS trajectory at step {t}: reachable SoC "
                f"[{lo_e:.6f}, {hi_e:.6f}] does not intersect [{box_lo:.6f}, {box_hi:.6f}]"
            )

        if lo_e < box_lo:
            trim_l = box_lo - lo_e
            lam_low[t + 1] = _trim_left(trim_l, min_heap, rem)
            lo_e = box_lo
        if hi_e > box_hi:
            trim_r = hi_e - box_hi
            lam_high[t + 1] = _trim_right(trim_r, max_heap, rem)
            hi_e = box_hi
        if lo_e > hi_e:
            mid = 0.5 * (lo_e + hi_e)
            lo_e = mid
            hi_e = mid

    # Backward dual shadow-price clamping recurrence
    shadow_prices = [0.0] * horizon
    p_cur = 0.0
    for t in range(horizon - 1, -1, -1):
        p_cur = min(lam_high[t + 1], max(lam_low[t + 1], p_cur))
        shadow_prices[t] = p_cur

    # Primal feasibility intervals + complementary slackness
    b_lo = [e_min] * (horizon + 1)
    b_hi = [e_max] * (horizon + 1)
    b_lo[0] = bess.soc_init_kwh
    b_hi[0] = bess.soc_init_kwh
    b_lo[horizon] = t_min
    b_hi[horizon] = t_max

    for t in range(1, horizon):
        p_prev = shadow_prices[t - 1]
        p_next = shadow_prices[t]
        tol = _SLOPE_TOL * max(1.0, abs(p_prev), abs(p_next))
        if p_prev > p_next + tol:
            b_lo[t] = e_min
            b_hi[t] = e_min
        elif p_prev < p_next - tol:
            b_lo[t] = e_max
            b_hi[t] = e_max

    if t_max > t_min:
        p_last = shadow_prices[horizon - 1]
        tol = _SLOPE_TOL * max(1.0, abs(p_last))
        if p_last > tol:
            b_lo[horizon] = t_min
            b_hi[horizon] = t_min
        elif p_last < -tol:
            b_lo[horizon] = t_max
            b_hi[horizon] = t_max

    d_lo_list = [0.0] * horizon
    d_hi_list = [0.0] * horizon
    for t in range(horizon):
        d_lo, d_hi = _optimal_delta_interval(step_fns[t], shadow_prices[t])
        d_lo_list[t] = d_lo
        d_hi_list[t] = d_hi

    # Backward interval tightening
    for t in range(horizon - 1, -1, -1):
        new_lo = max(b_lo[t], b_lo[t + 1] - d_hi_list[t])
        new_hi = min(b_hi[t], b_hi[t + 1] - d_lo_list[t])
        if new_lo > new_hi:
            mid = 0.5 * (new_lo + new_hi)
            box_lo = bess.soc_init_kwh if t == 0 else e_min
            box_hi = bess.soc_init_kwh if t == 0 else e_max
            mid = min(box_hi, max(box_lo, mid))
            b_lo[t] = mid
            b_hi[t] = mid
        else:
            b_lo[t] = new_lo
            b_hi[t] = new_hi

    # Forward primal selection (minimal unnecessary cycling when indifferent)
    soc = [0.0] * (horizon + 1)
    soc[0] = bess.soc_init_kwh
    for t in range(horizon):
        reach_lo = max(b_lo[t + 1], soc[t] + d_lo_list[t])
        reach_hi = min(b_hi[t + 1], soc[t] + d_hi_list[t])
        if reach_lo > reach_hi:
            target = 0.5 * (reach_lo + reach_hi)
        else:
            # Stay as close to soc[t] as possible inside the optimal interval
            target = min(reach_hi, max(reach_lo, soc[t]))
        # Hard-clamp to step power limits and SoC box
        fn = step_fns[t]
        box_lo = t_min if t == horizon - 1 else e_min
        box_hi = t_max if t == horizon - 1 else e_max
        hard_lo = max(box_lo, soc[t] + fn.x_min)
        hard_hi = min(box_hi, soc[t] + fn.x_max)
        if hard_lo > hard_hi:
            target = min(box_hi, max(box_lo, 0.5 * (hard_lo + hard_hi)))
        else:
            target = min(hard_hi, max(hard_lo, target))
        soc[t + 1] = target

    return soc


# ---------------------------------------------------------------------------
# Exact Per-Step Physical Realization & Cost Accounting
# ---------------------------------------------------------------------------


def _eval_pwl_grid_cost(
    p_grid: float,
    model: _GridStepModel,
    dt_hours: float,
) -> float:
    """Evaluate relative convex grid cost (up to an additive constant) at p_grid."""
    cost = 0.0
    pos = model.p_min_kw
    for width, slope in model.segments:
        seg_end = pos + width
        if p_grid <= pos:
            break
        used = min(p_grid, seg_end) - pos
        cost += used * dt_hours * slope
        pos = seg_end
    return cost


def _solve_step_curt_shed(
    *,
    raw_net_kw: float,
    pv_kw: float,
    demand_kw: float,
    allow_pv_curtailment: bool,
    voll_eur_per_kwh: float,
    model: _GridStepModel,
    dt_hours: float,
) -> tuple[float, float, float]:
    """Choose exact optimal (p_curt_kw, p_shed_kw, p_grid_kw) for a fixed raw net load."""
    c_max = pv_kw if allow_pv_curtailment else 0.0
    s_max = demand_kw
    p_lo = max(model.p_min_kw, raw_net_kw - s_max)
    p_hi = min(model.p_max_kw, raw_net_kw + c_max)
    if p_lo > p_hi + _BOUND_TOL:
        raise ValueError(
            f"Infeasible grid balance: raw_net_kw={raw_net_kw:.4f} cannot reach "
            f"[{model.p_min_kw:.4f}, {model.p_max_kw:.4f}] with c_max={c_max:.4f}, s_max={s_max:.4f}"
        )
    if p_lo > p_hi:
        p_opt = min(model.p_max_kw, max(model.p_min_kw, 0.5 * (p_lo + p_hi)))
    else:
        candidates: list[float] = [p_lo, p_hi]
        clamped_raw = min(p_hi, max(p_lo, raw_net_kw))
        candidates.append(clamped_raw)
        pos = model.p_min_kw
        for width, _ in model.segments:
            pos += width
            if p_lo < pos < p_hi:
                candidates.append(pos)

        best_p = clamped_raw
        best_val = math.inf
        best_dist = math.inf
        for cand in candidates:
            shed = max(0.0, raw_net_kw - cand)
            val = _eval_pwl_grid_cost(cand, model, dt_hours) + (
                shed * dt_hours * voll_eur_per_kwh
            )
            dist = abs(cand - raw_net_kw)
            tol = _SLOPE_TOL * max(1.0, abs(val), abs(best_val))
            if val < best_val - tol or (
                abs(val - best_val) <= tol and dist < best_dist - _SLOPE_TOL
            ):
                best_val = val
                best_p = cand
                best_dist = dist
        p_opt = best_p

    if p_opt >= raw_net_kw:
        p_curt = min(c_max, max(0.0, p_opt - raw_net_kw))
        p_shed = 0.0
    else:
        p_curt = 0.0
        p_shed = min(s_max, max(0.0, raw_net_kw - p_opt))
    p_grid = raw_net_kw + p_curt - p_shed
    return (p_curt, p_shed, p_grid)


def _soc_to_power_schedule(
    soc_plan: Sequence[float],
    bess: _BessSpec,
    dt_hours: float,
) -> tuple[list[float], list[float], list[float], float]:
    """Convert an energy trajectory soc[0..T] into exact (p_ch, p_dis, soc, max_residual).

    Uses Neumaier compensated summation to prevent floating-point drift over
    35,040-step runs while preserving exact physical transition equations.
    """
    horizon = len(soc_plan) - 1
    p_ch_list = [0.0] * horizon
    p_dis_list = [0.0] * horizon
    soc_real = [0.0] * (horizon + 1)
    soc_real[0] = bess.soc_init_kwh

    if not bess.active:
        for t in range(horizon):
            soc_real[t + 1] = bess.soc_init_kwh
        return (p_ch_list, p_dis_list, soc_real, 0.0)

    running = bess.soc_init_kwh
    comp = 0.0
    max_soc_res = 0.0
    for t in range(horizon):
        target = soc_plan[t + 1]
        delta_req = target - soc_real[t]
        if delta_req > 0.0:
            max_delta = min(
                bess.soc_max_kwh - soc_real[t],
                bess.charge_efficiency * bess.max_charge_kw * dt_hours,
            )
            delta_use = min(delta_req, max(0.0, max_delta))
            p_ch = delta_use / (bess.charge_efficiency * dt_hours)
            p_ch = min(bess.max_charge_kw, max(0.0, p_ch))
            p_dis = 0.0
        elif delta_req < 0.0:
            max_drop = min(
                soc_real[t] - bess.soc_min_kwh,
                (bess.max_discharge_kw / bess.discharge_efficiency) * dt_hours,
            )
            drop_use = min(-delta_req, max(0.0, max_drop))
            p_dis = drop_use * bess.discharge_efficiency / dt_hours
            p_dis = min(bess.max_discharge_kw, max(0.0, p_dis))
            p_ch = 0.0
        else:
            p_ch = 0.0
            p_dis = 0.0

        delta_exact = (
            bess.charge_efficiency * p_ch - p_dis / bess.discharge_efficiency
        ) * dt_hours
        # Neumaier compensated sum for zero drift over 35,040 steps
        tmp = running + delta_exact
        if abs(running) >= abs(delta_exact):
            comp += (running - tmp) + delta_exact
        else:
            comp += (delta_exact - tmp) + running
        running = tmp
        next_soc = running + comp
        if next_soc < bess.soc_min_kwh:
            next_soc = bess.soc_min_kwh
            running = next_soc
            comp = 0.0
        elif next_soc > bess.soc_max_kwh:
            next_soc = bess.soc_max_kwh
            running = next_soc
            comp = 0.0

        res = abs(next_soc - (soc_real[t] + delta_exact))
        if res > max_soc_res:
            max_soc_res = res

        p_ch_list[t] = p_ch
        p_dis_list[t] = p_dis
        soc_real[t + 1] = next_soc

    return (p_ch_list, p_dis_list, soc_real, max_soc_res)


def _compute_da_cost(
    da_position_kw: Sequence[float],
    da_import_price: Sequence[float],
    da_export_price: Sequence[float],
    dt_hours: float,
) -> float:
    """Compute exact locked Day-Ahead commercial settlement cost via math.fsum."""
    terms: list[float] = []
    for p_da, p_imp, p_exp in zip(
        da_position_kw, da_import_price, da_export_price, strict=True
    ):
        if p_da >= 0.0:
            terms.append(p_da * dt_hours * p_imp)
        else:
            terms.append(p_da * dt_hours * p_exp)
    return math.fsum(terms)


def _realize_rt_from_powers(
    *,
    p_ch_list: Sequence[float],
    p_dis_list: Sequence[float],
    soc_list: Sequence[float],
    max_soc_res: float,
    committed_position_kw: Sequence[float],
    actual_demand_kw: Sequence[float],
    actual_pv_kw: Sequence[float],
    imb_deficit_price: Sequence[float],
    imb_surplus_price: Sequence[float],
    grid_import_limit_kw: Sequence[float],
    grid_export_limit_kw: Sequence[float],
    allow_pv_curtailment: bool,
    voll_eur_per_kwh: float,
    da_cost_eur: float,
    id_trade_cost_eur: float,
    id_fee_eur: float,
    bess: _BessSpec,
    dt_hours: float,
) -> _RealizationResult:
    """Realize physical RT dispatch, BRP dual-price imbalance, and exact additive costs."""
    horizon = len(actual_demand_kw)
    net_grid_phys = [0.0] * horizon
    imb_up = [0.0] * horizon
    imb_dn = [0.0] * horizon
    pv_curt = [0.0] * horizon
    load_shed = [0.0] * horizon

    imb_cost_terms: list[float] = []
    deg_cost_terms: list[float] = []
    voll_cost_terms: list[float] = []
    imb_up_kwh_terms: list[float] = []
    imb_dn_kwh_terms: list[float] = []
    ch_kwh_terms: list[float] = []
    dis_kwh_terms: list[float] = []
    curt_kwh_terms: list[float] = []
    shed_kwh_terms: list[float] = []

    max_kirchhoff_res = 0.0
    for t in range(horizon):
        p_ch = p_ch_list[t]
        p_dis = p_dis_list[t]
        raw_net = actual_demand_kw[t] - actual_pv_kw[t] + p_ch - p_dis
        rt_model = _build_two_slope_grid_model(
            p_min_kw=-grid_export_limit_kw[t],
            p_max_kw=grid_import_limit_kw[t],
            kink_kw=committed_position_kw[t],
            left_slope=imb_surplus_price[t],
            right_slope=imb_deficit_price[t],
        )
        c_kw, s_kw, _ = _solve_step_curt_shed(
            raw_net_kw=raw_net,
            pv_kw=actual_pv_kw[t],
            demand_kw=actual_demand_kw[t],
            allow_pv_curtailment=allow_pv_curtailment,
            voll_eur_per_kwh=voll_eur_per_kwh,
            model=rt_model,
            dt_hours=dt_hours,
        )
        phys_kw = (actual_demand_kw[t] - s_kw) - (actual_pv_kw[t] - c_kw) + p_ch - p_dis
        diff_kw = phys_kw - committed_position_kw[t]
        up_kw = diff_kw if diff_kw > 0.0 else 0.0
        dn_kw = -diff_kw if diff_kw < 0.0 else 0.0

        # Verify both forms of Kirchhoff conservation
        comm_recon = committed_position_kw[t] + up_kw - dn_kw
        res = abs(phys_kw - comm_recon)
        if res > max_kirchhoff_res:
            max_kirchhoff_res = res

        net_grid_phys[t] = phys_kw
        imb_up[t] = up_kw
        imb_dn[t] = dn_kw
        pv_curt[t] = c_kw
        load_shed[t] = s_kw

        imb_cost_terms.append(
            (up_kw * imb_deficit_price[t] - dn_kw * imb_surplus_price[t]) * dt_hours
        )
        deg_cost_terms.append(
            (p_ch + p_dis) * dt_hours * bess.degradation_cost_eur_per_kwh
        )
        voll_cost_terms.append(s_kw * dt_hours * voll_eur_per_kwh)
        imb_up_kwh_terms.append(up_kw * dt_hours)
        imb_dn_kwh_terms.append(dn_kw * dt_hours)
        ch_kwh_terms.append(p_ch * dt_hours)
        dis_kwh_terms.append(p_dis * dt_hours)
        curt_kwh_terms.append(c_kw * dt_hours)
        shed_kwh_terms.append(s_kw * dt_hours)

    brp_imbalance_cost = math.fsum(imb_cost_terms)
    degradation_cost = math.fsum(deg_cost_terms)
    voll_cost = math.fsum(voll_cost_terms)
    total_cost = math.fsum(
        [
            da_cost_eur,
            id_trade_cost_eur,
            id_fee_eur,
            brp_imbalance_cost,
            degradation_cost,
            voll_cost,
        ]
    )
    tot_up = math.fsum(imb_up_kwh_terms)
    tot_dn = math.fsum(imb_dn_kwh_terms)

    return _RealizationResult(
        net_grid_phys_kw=net_grid_phys,
        imbalance_up_kw=imb_up,
        imbalance_dn_kw=imb_dn,
        bess_charge_kw=list(p_ch_list),
        bess_discharge_kw=list(p_dis_list),
        bess_soc_kwh=list(soc_list),
        pv_curtailment_kw=pv_curt,
        load_shed_kw=load_shed,
        da_cost_eur=da_cost_eur,
        id_trade_cost_eur=id_trade_cost_eur,
        id_fee_eur=id_fee_eur,
        brp_imbalance_cost_eur=brp_imbalance_cost,
        degradation_cost_eur=degradation_cost,
        voll_cost_eur=voll_cost,
        total_cost_eur=total_cost,
        total_imbalance_up_kwh=tot_up,
        total_imbalance_dn_kwh=tot_dn,
        total_imbalance_volume_kwh=tot_up + tot_dn,
        total_bess_charge_kwh=math.fsum(ch_kwh_terms),
        total_bess_discharge_kwh=math.fsum(dis_kwh_terms),
        total_pv_curtailment_kwh=math.fsum(curt_kwh_terms),
        total_load_shed_kwh=math.fsum(shed_kwh_terms),
        max_kirchhoff_residual_kw=max_kirchhoff_res,
        max_soc_residual_kwh=max_soc_res,
    )


def _solve_da_schedule(
    *,
    demand_kw: Sequence[float],
    pv_kw: Sequence[float],
    import_price: Sequence[float],
    export_price: Sequence[float],
    grid_import_limit_kw: Sequence[float],
    grid_export_limit_kw: Sequence[float],
    allow_pv_curtailment: bool,
    voll_eur_per_kwh: float,
    bess: _BessSpec,
    dt_hours: float,
) -> tuple[
    list[float], list[float], list[float], list[float], list[float], list[float], float
]:
    """Solve exact convex Day-Ahead BESS + grid commitment problem."""
    horizon = len(demand_kw)
    models: list[_GridStepModel] = []
    step_fns: list[_PwlFunction] = []
    for t in range(horizon):
        gm = _build_two_slope_grid_model(
            p_min_kw=-grid_export_limit_kw[t],
            p_max_kw=grid_import_limit_kw[t],
            kink_kw=0.0,
            left_slope=export_price[t],
            right_slope=import_price[t],
        )
        models.append(gm)
        step_fns.append(
            _build_storage_step_function(
                grid_model=gm,
                demand_kw=demand_kw[t],
                pv_kw=pv_kw[t],
                allow_pv_curtailment=allow_pv_curtailment,
                voll_eur_per_kwh=voll_eur_per_kwh,
                bess=bess,
                dt_hours=dt_hours,
            )
        )

    soc_plan = _solve_bess_dp(step_fns, bess)
    p_ch, p_dis, soc_real, max_soc_res = _soc_to_power_schedule(
        soc_plan, bess, dt_hours
    )

    da_pos = [0.0] * horizon
    da_curt = [0.0] * horizon
    da_shed = [0.0] * horizon
    for t in range(horizon):
        raw_net = demand_kw[t] - pv_kw[t] + p_ch[t] - p_dis[t]
        c_kw, s_kw, p_grid = _solve_step_curt_shed(
            raw_net_kw=raw_net,
            pv_kw=pv_kw[t],
            demand_kw=demand_kw[t],
            allow_pv_curtailment=allow_pv_curtailment,
            voll_eur_per_kwh=voll_eur_per_kwh,
            model=models[t],
            dt_hours=dt_hours,
        )
        da_curt[t] = c_kw
        da_shed[t] = s_kw
        da_pos[t] = p_grid

    return (da_pos, p_ch, p_dis, soc_real, da_curt, da_shed, max_soc_res)


def _solve_rt_recourse(
    *,
    committed_position_kw: Sequence[float],
    actual_demand_kw: Sequence[float],
    actual_pv_kw: Sequence[float],
    imb_deficit_price: Sequence[float],
    imb_surplus_price: Sequence[float],
    grid_import_limit_kw: Sequence[float],
    grid_export_limit_kw: Sequence[float],
    allow_pv_curtailment: bool,
    voll_eur_per_kwh: float,
    da_cost_eur: float,
    id_trade_cost_eur: float,
    id_fee_eur: float,
    bess: _BessSpec,
    dt_hours: float,
) -> _RealizationResult:
    """Solve exact Stage 3 real-time physical BESS recourse against BRP dual prices."""
    horizon = len(actual_demand_kw)
    step_fns: list[_PwlFunction] = []
    for t in range(horizon):
        gm = _build_two_slope_grid_model(
            p_min_kw=-grid_export_limit_kw[t],
            p_max_kw=grid_import_limit_kw[t],
            kink_kw=committed_position_kw[t],
            left_slope=imb_surplus_price[t],
            right_slope=imb_deficit_price[t],
        )
        step_fns.append(
            _build_storage_step_function(
                grid_model=gm,
                demand_kw=actual_demand_kw[t],
                pv_kw=actual_pv_kw[t],
                allow_pv_curtailment=allow_pv_curtailment,
                voll_eur_per_kwh=voll_eur_per_kwh,
                bess=bess,
                dt_hours=dt_hours,
            )
        )

    soc_plan = _solve_bess_dp(step_fns, bess)
    p_ch, p_dis, soc_real, max_soc_res = _soc_to_power_schedule(
        soc_plan, bess, dt_hours
    )
    return _realize_rt_from_powers(
        p_ch_list=p_ch,
        p_dis_list=p_dis,
        soc_list=soc_real,
        max_soc_res=max_soc_res,
        committed_position_kw=committed_position_kw,
        actual_demand_kw=actual_demand_kw,
        actual_pv_kw=actual_pv_kw,
        imb_deficit_price=imb_deficit_price,
        imb_surplus_price=imb_surplus_price,
        grid_import_limit_kw=grid_import_limit_kw,
        grid_export_limit_kw=grid_export_limit_kw,
        allow_pv_curtailment=allow_pv_curtailment,
        voll_eur_per_kwh=voll_eur_per_kwh,
        da_cost_eur=da_cost_eur,
        id_trade_cost_eur=id_trade_cost_eur,
        id_fee_eur=id_fee_eur,
        bess=bess,
        dt_hours=dt_hours,
    )


def _solve_stage2_intraday(
    *,
    da_position_kw: Sequence[float],
    id_demand_forecast_kw: Sequence[float],
    id_pv_forecast_kw: Sequence[float],
    order_book: Sequence[_OrderBookStep],
    id_fee_eur_per_kwh: float,
    exp_imb_deficit_price: Sequence[float],
    exp_imb_surplus_price: Sequence[float],
    grid_import_limit_kw: Sequence[float],
    grid_export_limit_kw: Sequence[float],
    allow_pv_curtailment: bool,
    voll_eur_per_kwh: float,
    bess: _BessSpec,
    dt_hours: float,
) -> dict[str, Any]:
    """Causal Stage 2 SIDC continuous re-trading and planned BESS re-dispatch.

    Strictly non-anticipative: accepts ONLY DA positions, ID-updated forecasts,
    SIDC order books, expected BRP prices, and BESS specs — never realized actuals.
    """
    horizon = len(da_position_kw)
    models: list[_GridStepModel] = []
    step_fns: list[_PwlFunction] = []
    for t in range(horizon):
        gm = _build_stage2_grid_model(
            p_min_kw=-grid_export_limit_kw[t],
            p_max_kw=grid_import_limit_kw[t],
            p_da_kw=da_position_kw[t],
            book=order_book[t],
            id_fee=id_fee_eur_per_kwh,
            exp_imb_def=exp_imb_deficit_price[t],
            exp_imb_surp=exp_imb_surplus_price[t],
        )
        models.append(gm)
        step_fns.append(
            _build_storage_step_function(
                grid_model=gm,
                demand_kw=id_demand_forecast_kw[t],
                pv_kw=id_pv_forecast_kw[t],
                allow_pv_curtailment=allow_pv_curtailment,
                voll_eur_per_kwh=voll_eur_per_kwh,
                bess=bess,
                dt_hours=dt_hours,
            )
        )

    soc_plan = _solve_bess_dp(step_fns, bess)
    id_ch, id_dis, id_soc, _ = _soc_to_power_schedule(soc_plan, bess, dt_hours)

    id_buy = [0.0] * horizon
    id_sell = [0.0] * horizon
    id_net = [0.0] * horizon
    comm_pos = [0.0] * horizon
    id_vwap: list[float | None] = [None] * horizon
    id_slippage = [0.0] * horizon

    trade_cost_terms: list[float] = []
    fee_terms: list[float] = []
    buy_kwh_terms: list[float] = []
    sell_kwh_terms: list[float] = []
    open_gate_steps = 0

    for t in range(horizon):
        book = order_book[t]
        if book.gate_open:
            open_gate_steps += 1
        raw_net = id_demand_forecast_kw[t] - id_pv_forecast_kw[t] + id_ch[t] - id_dis[t]
        _, _, planned_grid = _solve_step_curt_shed(
            raw_net_kw=raw_net,
            pv_kw=id_pv_forecast_kw[t],
            demand_kw=id_demand_forecast_kw[t],
            allow_pv_curtailment=allow_pv_curtailment,
            voll_eur_per_kwh=voll_eur_per_kwh,
            model=models[t],
            dt_hours=dt_hours,
        )

        gap_kw = planned_grid - da_position_kw[t]
        requested_kw = 0.0
        if book.gate_open and gap_kw > 0.0:
            max_buy_cap = max(0.0, grid_import_limit_kw[t] - da_position_kw[t])
            target_buy = min(gap_kw, max_buy_cap)
            prof_ask_vol = math.fsum(
                vol
                for price, vol in book.ask_tiers
                if vol > 0.0
                and (price + id_fee_eur_per_kwh) <= exp_imb_deficit_price[t]
            )
            requested_kw = min(target_buy, prof_ask_vol)
        elif book.gate_open and gap_kw < 0.0:
            max_sell_cap = max(0.0, da_position_kw[t] + grid_export_limit_kw[t])
            target_sell = min(-gap_kw, max_sell_cap)
            prof_bid_vol = math.fsum(
                vol
                for price, vol in book.bid_tiers
                if vol > 0.0
                and (price - id_fee_eur_per_kwh) >= exp_imb_surplus_price[t]
            )
            requested_kw = -min(target_sell, prof_bid_vol)

        cleared = _clear_order_book_internal(
            requested_kw=requested_kw,
            dt_hours=dt_hours,
            ask_tiers=book.ask_tiers,
            bid_tiers=book.bid_tiers,
            id_fee_eur_per_kwh=id_fee_eur_per_kwh,
            gate_open=book.gate_open,
        )
        b_kw = float(cleared["filled_buy_kw"])
        s_kw = float(cleared["filled_sell_kw"])
        id_buy[t] = b_kw
        id_sell[t] = s_kw
        id_net[t] = b_kw - s_kw
        comm_pos[t] = da_position_kw[t] + b_kw - s_kw
        id_vwap[t] = cleared["vwap_eur_per_kwh"]
        id_slippage[t] = float(cleared["slippage_eur_per_kwh"])

        trade_cost_terms.append(float(cleared["trade_cost_eur"]))
        fee_terms.append(float(cleared["fee_eur"]))
        buy_kwh_terms.append(b_kw * dt_hours)
        sell_kwh_terms.append(s_kw * dt_hours)

    tot_buy_kwh = math.fsum(buy_kwh_terms)
    tot_sell_kwh = math.fsum(sell_kwh_terms)

    return {
        "id_buy_kw": id_buy,
        "id_sell_kw": id_sell,
        "id_net_trade_kw": id_net,
        "committed_position_kw": comm_pos,
        "id_planned_charge_kw": id_ch,
        "id_planned_discharge_kw": id_dis,
        "id_planned_soc_kwh": id_soc,
        "id_vwap_eur_per_kwh": id_vwap,
        "id_slippage_eur_per_kwh": id_slippage,
        "id_trade_cost_eur": math.fsum(trade_cost_terms),
        "id_fee_eur": math.fsum(fee_terms),
        "total_id_buy_kwh": tot_buy_kwh,
        "total_id_sell_kwh": tot_sell_kwh,
        "total_id_volume_kwh": tot_buy_kwh + tot_sell_kwh,
        "open_gate_steps": open_gate_steps,
    }


def _validate_provided_da_bess(
    *,
    p_ch: Sequence[float],
    p_dis: Sequence[float],
    bess: _BessSpec,
    dt_hours: float,
) -> tuple[list[float], float]:
    """Validate user-supplied DA BESS charge/discharge schedules and compute SoC."""
    horizon = len(p_ch)
    soc = [0.0] * (horizon + 1)
    soc[0] = bess.soc_init_kwh
    running = bess.soc_init_kwh
    comp = 0.0
    max_res = 0.0

    for t in range(horizon):
        c = p_ch[t]
        d = p_dis[t]
        if c > bess.max_charge_kw + _BOUND_TOL:
            raise ValueError(
                f"da_bess_charge_kw[{t}] ({c}) exceeds bess.max_charge_kw ({bess.max_charge_kw})"
            )
        if d > bess.max_discharge_kw + _BOUND_TOL:
            raise ValueError(
                f"da_bess_discharge_kw[{t}] ({d}) exceeds bess.max_discharge_kw ({bess.max_discharge_kw})"
            )
        if c > 0.0 and d > 0.0:
            raise ValueError(
                f"da_bess_charge_kw[{t}] and da_bess_discharge_kw[{t}] cannot both be positive"
            )
        delta = (bess.charge_efficiency * c - d / bess.discharge_efficiency) * dt_hours
        tmp = running + delta
        if abs(running) >= abs(delta):
            comp += (running - tmp) + delta
        else:
            comp += (delta - tmp) + running
        running = tmp
        next_soc = running + comp
        if (
            next_soc < bess.soc_min_kwh - _BOUND_TOL
            or next_soc > bess.soc_max_kwh + _BOUND_TOL
        ):
            raise ValueError(
                f"Provided DA BESS schedule violates SoC bounds at step {t + 1}: "
                f"{next_soc:.6f} not in [{bess.soc_min_kwh:.6f}, {bess.soc_max_kwh:.6f}]"
            )
        next_soc = min(bess.soc_max_kwh, max(bess.soc_min_kwh, next_soc))
        res = abs(next_soc - (soc[t] + delta))
        if res > max_res:
            max_res = res
        soc[t + 1] = next_soc

    if (
        soc[horizon] < bess.terminal_soc_min_kwh - _BOUND_TOL
        or soc[horizon] > bess.terminal_soc_max_kwh + _BOUND_TOL
    ):
        raise ValueError(
            f"Provided DA BESS schedule violates terminal SoC bounds: "
            f"{soc[horizon]:.6f} not in [{bess.terminal_soc_min_kwh:.6f}, {bess.terminal_soc_max_kwh:.6f}]"
        )
    return (soc, max_res)


def _realize_oracle_from_da(
    *,
    da_pos: Sequence[float],
    p_ch_list: Sequence[float],
    p_dis_list: Sequence[float],
    soc_list: Sequence[float],
    pv_curt: Sequence[float],
    load_shed: Sequence[float],
    max_soc_res: float,
    actual_demand_kw: Sequence[float],
    actual_pv_kw: Sequence[float],
    da_cost_eur: float,
    voll_eur_per_kwh: float,
    bess: _BessSpec,
    dt_hours: float,
) -> _RealizationResult:
    """Realize the full-information DA oracle (zero ID trades, zero BRP imbalance)."""
    horizon = len(actual_demand_kw)
    zeros = [0.0] * horizon
    deg_cost_terms: list[float] = []
    voll_cost_terms: list[float] = []
    ch_kwh_terms: list[float] = []
    dis_kwh_terms: list[float] = []
    curt_kwh_terms: list[float] = []
    shed_kwh_terms: list[float] = []
    max_kirchhoff_res = 0.0

    for t in range(horizon):
        phys_recon = (
            (actual_demand_kw[t] - load_shed[t])
            - (actual_pv_kw[t] - pv_curt[t])
            + p_ch_list[t]
            - p_dis_list[t]
        )
        res = abs(da_pos[t] - phys_recon)
        if res > max_kirchhoff_res:
            max_kirchhoff_res = res
        deg_cost_terms.append(
            (p_ch_list[t] + p_dis_list[t])
            * dt_hours
            * bess.degradation_cost_eur_per_kwh
        )
        voll_cost_terms.append(load_shed[t] * dt_hours * voll_eur_per_kwh)
        ch_kwh_terms.append(p_ch_list[t] * dt_hours)
        dis_kwh_terms.append(p_dis_list[t] * dt_hours)
        curt_kwh_terms.append(pv_curt[t] * dt_hours)
        shed_kwh_terms.append(load_shed[t] * dt_hours)

    degradation_cost = math.fsum(deg_cost_terms)
    voll_cost = math.fsum(voll_cost_terms)
    total_cost = math.fsum([da_cost_eur, degradation_cost, voll_cost])

    return _RealizationResult(
        net_grid_phys_kw=list(da_pos),
        imbalance_up_kw=list(zeros),
        imbalance_dn_kw=list(zeros),
        bess_charge_kw=list(p_ch_list),
        bess_discharge_kw=list(p_dis_list),
        bess_soc_kwh=list(soc_list),
        pv_curtailment_kw=list(pv_curt),
        load_shed_kw=list(load_shed),
        da_cost_eur=da_cost_eur,
        id_trade_cost_eur=0.0,
        id_fee_eur=0.0,
        brp_imbalance_cost_eur=0.0,
        degradation_cost_eur=degradation_cost,
        voll_cost_eur=voll_cost,
        total_cost_eur=total_cost,
        total_imbalance_up_kwh=0.0,
        total_imbalance_dn_kwh=0.0,
        total_imbalance_volume_kwh=0.0,
        total_bess_charge_kwh=math.fsum(ch_kwh_terms),
        total_bess_discharge_kwh=math.fsum(dis_kwh_terms),
        total_pv_curtailment_kwh=math.fsum(curt_kwh_terms),
        total_load_shed_kwh=math.fsum(shed_kwh_terms),
        max_kirchhoff_residual_kw=max_kirchhoff_res,
        max_soc_residual_kwh=max_soc_res,
    )


def _clamp_hold_da_powers(
    *,
    da_ch: Sequence[float],
    da_dis: Sequence[float],
    actual_demand_kw: Sequence[float],
    actual_pv_kw: Sequence[float],
    grid_import_limit_kw: Sequence[float],
    grid_export_limit_kw: Sequence[float],
    allow_pv_curtailment: bool,
    bess: _BessSpec,
    dt_hours: float,
) -> tuple[list[float], list[float], list[float], float]:
    """Apply physical SoC and PCC protection clamping to fixed DA BESS powers in RT.

    Leaves the DA BESS schedule completely unchanged whenever it is physically
    feasible under realized demand/PV and grid limits; clips only the minimum
    excess power if an extreme forecast error would otherwise violate the PCC
    connection limit even after full curtailment/shedding.
    """
    horizon = len(actual_demand_kw)
    if not bess.active:
        return (
            [0.0] * horizon,
            [0.0] * horizon,
            [bess.soc_init_kwh] * (horizon + 1),
            0.0,
        )

    p_ch_out = [0.0] * horizon
    p_dis_out = [0.0] * horizon
    soc_out = [0.0] * (horizon + 1)
    soc_out[0] = bess.soc_init_kwh

    running = bess.soc_init_kwh
    comp = 0.0
    max_soc_res = 0.0

    for t in range(horizon):
        c_max = actual_pv_kw[t] if allow_pv_curtailment else 0.0
        s_max = actual_demand_kw[t]

        max_ch_soc = max(
            0.0, (bess.soc_max_kwh - soc_out[t]) / (bess.charge_efficiency * dt_hours)
        )
        max_dis_soc = max(
            0.0, (soc_out[t] - bess.soc_min_kwh) * bess.discharge_efficiency / dt_hours
        )
        p_ch = min(da_ch[t], bess.max_charge_kw, max_ch_soc)
        p_dis = min(da_dis[t], bess.max_discharge_kw, max_dis_soc)

        # PCC export protection: even with max PV curtailment, grid flow >= -grid_export_limit
        min_grid_with_curt = (
            actual_demand_kw[t] - actual_pv_kw[t] + p_ch - p_dis + c_max
        )
        if min_grid_with_curt < -grid_export_limit_kw[t]:
            excess_exp = -grid_export_limit_kw[t] - min_grid_with_curt
            p_dis = max(0.0, p_dis - excess_exp)

        # PCC import protection: even with max load shedding, grid flow <= grid_import_limit
        max_grid_with_shed = (
            actual_demand_kw[t] - actual_pv_kw[t] + p_ch - p_dis - s_max
        )
        if max_grid_with_shed > grid_import_limit_kw[t]:
            excess_imp = max_grid_with_shed - grid_import_limit_kw[t]
            p_ch = max(0.0, p_ch - excess_imp)

        delta_exact = (
            bess.charge_efficiency * p_ch - p_dis / bess.discharge_efficiency
        ) * dt_hours
        tmp = running + delta_exact
        if abs(running) >= abs(delta_exact):
            comp += (running - tmp) + delta_exact
        else:
            comp += (delta_exact - tmp) + running
        running = tmp
        next_soc = running + comp
        if next_soc < bess.soc_min_kwh:
            next_soc = bess.soc_min_kwh
            running = next_soc
            comp = 0.0
        elif next_soc > bess.soc_max_kwh:
            next_soc = bess.soc_max_kwh
            running = next_soc
            comp = 0.0

        res = abs(next_soc - (soc_out[t] + delta_exact))
        if res > max_soc_res:
            max_soc_res = res

        p_ch_out[t] = p_ch
        p_dis_out[t] = p_dis
        soc_out[t + 1] = next_soc

    return (p_ch_out, p_dis_out, soc_out, max_soc_res)


def _format_benchmark(res: _RealizationResult) -> dict[str, Any]:
    """Format a ``_RealizationResult`` into a public benchmark summary dict."""
    return {
        "total_cost_eur": res.total_cost_eur,
        "da_cost_eur": res.da_cost_eur,
        "id_trade_cost_eur": res.id_trade_cost_eur,
        "id_fee_eur": res.id_fee_eur,
        "brp_imbalance_cost_eur": res.brp_imbalance_cost_eur,
        "degradation_cost_eur": res.degradation_cost_eur,
        "voll_cost_eur": res.voll_cost_eur,
        "total_imbalance_up_kwh": res.total_imbalance_up_kwh,
        "total_imbalance_dn_kwh": res.total_imbalance_dn_kwh,
        "total_imbalance_volume_kwh": res.total_imbalance_volume_kwh,
        "total_bess_charge_kwh": res.total_bess_charge_kwh,
        "total_bess_discharge_kwh": res.total_bess_discharge_kwh,
        "total_pv_curtailment_kwh": res.total_pv_curtailment_kwh,
        "total_load_shed_kwh": res.total_load_shed_kwh,
        "final_soc_kwh": res.bess_soc_kwh[-1],
        "max_kirchhoff_residual_kw": res.max_kirchhoff_residual_kw,
        "max_soc_residual_kwh": res.max_soc_residual_kwh,
    }


# ---------------------------------------------------------------------------
# Public Main Pipeline
# ---------------------------------------------------------------------------


def calculate_intraday_redispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run the 3-stage causal DA -> SIDC Intraday -> RT BESS re-dispatch pipeline.

    Does not mutate ``params`` or any nested sequences/mappings.

    Parameters
    ----------
    params:
        Dictionary containing:
        - ``da_demand_forecast_kw`` (sequence of float >= 0)
        - ``da_pv_forecast_kw`` (sequence of float >= 0)
        - ``id_demand_forecast_kw`` (sequence of float >= 0)
        - ``id_pv_forecast_kw`` (sequence of float >= 0)
        - ``actual_demand_kw`` (sequence of float >= 0)
        - ``actual_pv_kw`` (sequence of float >= 0)
        - ``da_import_price_eur_per_kwh`` (sequence of float)
        - ``da_export_price_eur_per_kwh`` (optional sequence of float, defaults to import)
        - ``imb_deficit_price_eur_per_kwh`` (sequence of float)
        - ``imb_surplus_price_eur_per_kwh`` (optional sequence of float, defaults to deficit)
        - ``expected_imb_deficit_price_eur_per_kwh`` (optional sequence of float for Stage 2)
        - ``expected_imb_surplus_price_eur_per_kwh`` (optional sequence of float for Stage 2)
        - ``id_ask_tiers`` / ``id_bid_tiers`` (optional multi-tier order books) OR
          ``id_ask_price_eur_per_kwh`` / ``id_bid_price_eur_per_kwh`` + ``id_liquidity_limit_kw``
        - ``id_fee_eur_per_kwh`` (float >= 0, default 0.0)
        - ``id_gate_open`` (optional sequence of bool, default all True)
        - ``da_position_kw`` (optional user-locked DA net grid commitment)
        - ``da_bess_charge_kw`` / ``da_bess_discharge_kw`` (optional DA BESS schedule)
        - ``bess`` (optional mapping of BESS parameters)
        - ``dt_hours`` (float > 0, default 1.0)
        - ``grid_import_limit_kw`` (float or sequence >= 0, default 1_000_000.0)
        - ``grid_export_limit_kw`` (float or sequence >= 0, defaults to import limit)
        - ``allow_pv_curtailment`` (bool, default True)
        - ``voll_eur_per_kwh`` (float >= 0, default 3.0)

    Returns
    -------
    dict[str, Any]
        Full stage-by-stage trajectories, 4-benchmark economic attribution,
        baseline savings deltas, perfect-foresight regret, and exact additive
        cost reconciliation.
    """
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")

    required_keys = (
        "da_demand_forecast_kw",
        "da_pv_forecast_kw",
        "id_demand_forecast_kw",
        "id_pv_forecast_kw",
        "actual_demand_kw",
        "actual_pv_kw",
        "da_import_price_eur_per_kwh",
        "imb_deficit_price_eur_per_kwh",
    )
    for key in required_keys:
        if key not in params:
            raise ValueError(f"Missing required parameter: {key}")

    da_demand = _require_series(
        params["da_demand_forecast_kw"], "da_demand_forecast_kw", min_value=0.0
    )
    horizon = len(da_demand)
    da_pv = _require_series(
        params["da_pv_forecast_kw"],
        "da_pv_forecast_kw",
        expected_len=horizon,
        min_value=0.0,
    )
    id_demand = _require_series(
        params["id_demand_forecast_kw"],
        "id_demand_forecast_kw",
        expected_len=horizon,
        min_value=0.0,
    )
    id_pv = _require_series(
        params["id_pv_forecast_kw"],
        "id_pv_forecast_kw",
        expected_len=horizon,
        min_value=0.0,
    )
    actual_demand = _require_series(
        params["actual_demand_kw"],
        "actual_demand_kw",
        expected_len=horizon,
        min_value=0.0,
    )
    actual_pv = _require_series(
        params["actual_pv_kw"],
        "actual_pv_kw",
        expected_len=horizon,
        min_value=0.0,
    )

    da_import_price = _require_series(
        params["da_import_price_eur_per_kwh"],
        "da_import_price_eur_per_kwh",
        expected_len=horizon,
    )
    da_export_price = (
        _require_series(
            params["da_export_price_eur_per_kwh"],
            "da_export_price_eur_per_kwh",
            expected_len=horizon,
        )
        if params.get("da_export_price_eur_per_kwh") is not None
        else list(da_import_price)
    )
    for t in range(horizon):
        if da_export_price[t] > da_import_price[t]:
            raise ValueError(
                f"da_export_price_eur_per_kwh[{t}] ({da_export_price[t]}) "
                f"exceeds da_import_price_eur_per_kwh[{t}] ({da_import_price[t]})"
            )

    imb_def_price = _require_series(
        params["imb_deficit_price_eur_per_kwh"],
        "imb_deficit_price_eur_per_kwh",
        expected_len=horizon,
    )
    imb_surp_price = (
        _require_series(
            params["imb_surplus_price_eur_per_kwh"],
            "imb_surplus_price_eur_per_kwh",
            expected_len=horizon,
        )
        if params.get("imb_surplus_price_eur_per_kwh") is not None
        else list(imb_def_price)
    )
    for t in range(horizon):
        if imb_surp_price[t] > imb_def_price[t]:
            raise ValueError(
                f"imb_surplus_price_eur_per_kwh[{t}] ({imb_surp_price[t]}) "
                f"exceeds imb_deficit_price_eur_per_kwh[{t}] ({imb_def_price[t]})"
            )

    exp_imb_def = (
        _require_series(
            params["expected_imb_deficit_price_eur_per_kwh"],
            "expected_imb_deficit_price_eur_per_kwh",
            expected_len=horizon,
        )
        if params.get("expected_imb_deficit_price_eur_per_kwh") is not None
        else list(imb_def_price)
    )
    exp_imb_surp = (
        _require_series(
            params["expected_imb_surplus_price_eur_per_kwh"],
            "expected_imb_surplus_price_eur_per_kwh",
            expected_len=horizon,
        )
        if params.get("expected_imb_surplus_price_eur_per_kwh") is not None
        else list(imb_surp_price)
    )
    for t in range(horizon):
        if exp_imb_surp[t] > exp_imb_def[t]:
            raise ValueError(
                f"expected_imb_surplus_price_eur_per_kwh[{t}] ({exp_imb_surp[t]}) "
                f"exceeds expected_imb_deficit_price_eur_per_kwh[{t}] ({exp_imb_def[t]})"
            )

    dt_hours = _require_finite_float(
        params.get("dt_hours", 1.0), "dt_hours", strictly_positive=True
    )
    id_fee = _require_finite_float(
        params.get("id_fee_eur_per_kwh", 0.0), "id_fee_eur_per_kwh", min_value=0.0
    )
    allow_curt = _require_bool(
        params.get("allow_pv_curtailment", True), "allow_pv_curtailment"
    )
    voll = _require_finite_float(
        params.get("voll_eur_per_kwh", _DEFAULT_VOLL_EUR_PER_KWH),
        "voll_eur_per_kwh",
        min_value=0.0,
    )

    grid_imp_lim = _require_scalar_or_series(
        params.get("grid_import_limit_kw", _DEFAULT_GRID_LIMIT_KW),
        "grid_import_limit_kw",
        horizon,
        min_value=0.0,
    )
    grid_exp_lim = (
        _require_scalar_or_series(
            params["grid_export_limit_kw"],
            "grid_export_limit_kw",
            horizon,
            min_value=0.0,
        )
        if params.get("grid_export_limit_kw") is not None
        else list(grid_imp_lim)
    )
    default_liq = [max(grid_imp_lim[t], grid_exp_lim[t]) for t in range(horizon)]

    bess = _parse_bess_spec(params.get("bess"))
    order_book = _parse_order_book(params, horizon, default_liq)

    # ------------------------------------------------------------------
    # Stage 1: Day-Ahead Commitment (strictly DA-forecast information set)
    # ------------------------------------------------------------------
    raw_da_pos = params.get("da_position_kw")
    if raw_da_pos is not None:
        da_pos = _require_series(raw_da_pos, "da_position_kw", expected_len=horizon)
        raw_da_ch = params.get("da_bess_charge_kw")
        raw_da_dis = params.get("da_bess_discharge_kw")
        if (raw_da_ch is None) != (raw_da_dis is None):
            raise ValueError(
                "da_bess_charge_kw and da_bess_discharge_kw must be provided together"
            )
        if raw_da_ch is not None and raw_da_dis is not None:
            da_ch = _require_series(
                raw_da_ch, "da_bess_charge_kw", expected_len=horizon, min_value=0.0
            )
            da_dis = _require_series(
                raw_da_dis, "da_bess_discharge_kw", expected_len=horizon, min_value=0.0
            )
            da_soc, da_soc_res = _validate_provided_da_bess(
                p_ch=da_ch, p_dis=da_dis, bess=bess, dt_hours=dt_hours
            )
        else:
            if (
                bess.soc_init_kwh < bess.terminal_soc_min_kwh - _BOUND_TOL
                or bess.soc_init_kwh > bess.terminal_soc_max_kwh + _BOUND_TOL
            ):
                raise ValueError(
                    "Provide da_bess_charge_kw and da_bess_discharge_kw when "
                    "da_position_kw is supplied and bess.soc_init_kwh is outside "
                    "terminal SoC bounds"
                )
            da_ch = [0.0] * horizon
            da_dis = [0.0] * horizon
            da_soc = [bess.soc_init_kwh] * (horizon + 1)
            da_soc_res = 0.0
        da_curt = [0.0] * horizon
        da_shed = [0.0] * horizon
        stage1_source = "provided"
    else:
        (
            da_pos,
            da_ch,
            da_dis,
            da_soc,
            da_curt,
            da_shed,
            da_soc_res,
        ) = _solve_da_schedule(
            demand_kw=da_demand,
            pv_kw=da_pv,
            import_price=da_import_price,
            export_price=da_export_price,
            grid_import_limit_kw=grid_imp_lim,
            grid_export_limit_kw=grid_exp_lim,
            allow_pv_curtailment=allow_curt,
            voll_eur_per_kwh=voll,
            bess=bess,
            dt_hours=dt_hours,
        )
        stage1_source = "optimized"

    da_cost_eur = _compute_da_cost(da_pos, da_import_price, da_export_price, dt_hours)

    # ------------------------------------------------------------------
    # Stage 2: Causal SIDC Intraday Re-Trading (ZERO access to actuals)
    # ------------------------------------------------------------------
    stage2 = _solve_stage2_intraday(
        da_position_kw=da_pos,
        id_demand_forecast_kw=id_demand,
        id_pv_forecast_kw=id_pv,
        order_book=order_book,
        id_fee_eur_per_kwh=id_fee,
        exp_imb_deficit_price=exp_imb_def,
        exp_imb_surplus_price=exp_imb_surp,
        grid_import_limit_kw=grid_imp_lim,
        grid_export_limit_kw=grid_exp_lim,
        allow_pv_curtailment=allow_curt,
        voll_eur_per_kwh=voll,
        bess=bess,
        dt_hours=dt_hours,
    )

    # ------------------------------------------------------------------
    # Benchmark 1: Hold-DA Baseline (no ID trades, fixed DA planned BESS)
    # ------------------------------------------------------------------
    hold_ch, hold_dis, hold_soc, hold_soc_res = _clamp_hold_da_powers(
        da_ch=da_ch,
        da_dis=da_dis,
        actual_demand_kw=actual_demand,
        actual_pv_kw=actual_pv,
        grid_import_limit_kw=grid_imp_lim,
        grid_export_limit_kw=grid_exp_lim,
        allow_pv_curtailment=allow_curt,
        bess=bess,
        dt_hours=dt_hours,
    )
    hold_da_res = _realize_rt_from_powers(
        p_ch_list=hold_ch,
        p_dis_list=hold_dis,
        soc_list=hold_soc,
        max_soc_res=hold_soc_res,
        committed_position_kw=da_pos,
        actual_demand_kw=actual_demand,
        actual_pv_kw=actual_pv,
        imb_deficit_price=imb_def_price,
        imb_surplus_price=imb_surp_price,
        grid_import_limit_kw=grid_imp_lim,
        grid_export_limit_kw=grid_exp_lim,
        allow_pv_curtailment=allow_curt,
        voll_eur_per_kwh=voll,
        da_cost_eur=da_cost_eur,
        id_trade_cost_eur=0.0,
        id_fee_eur=0.0,
        bess=bess,
        dt_hours=dt_hours,
    )

    # ------------------------------------------------------------------
    # Benchmark 2: RT-BESS-Only (no ID trades, physical RT BESS recourse)
    # ------------------------------------------------------------------
    rt_bess_res = _solve_rt_recourse(
        committed_position_kw=da_pos,
        actual_demand_kw=actual_demand,
        actual_pv_kw=actual_pv,
        imb_deficit_price=imb_def_price,
        imb_surplus_price=imb_surp_price,
        grid_import_limit_kw=grid_imp_lim,
        grid_export_limit_kw=grid_exp_lim,
        allow_pv_curtailment=allow_curt,
        voll_eur_per_kwh=voll,
        da_cost_eur=da_cost_eur,
        id_trade_cost_eur=0.0,
        id_fee_eur=0.0,
        bess=bess,
        dt_hours=dt_hours,
    )

    # ------------------------------------------------------------------
    # Benchmark 3 (Stage 3): Full SIDC ID + RT Physical BESS Recourse
    # ------------------------------------------------------------------
    id_rt_res = _solve_rt_recourse(
        committed_position_kw=stage2["committed_position_kw"],
        actual_demand_kw=actual_demand,
        actual_pv_kw=actual_pv,
        imb_deficit_price=imb_def_price,
        imb_surplus_price=imb_surp_price,
        grid_import_limit_kw=grid_imp_lim,
        grid_export_limit_kw=grid_exp_lim,
        allow_pv_curtailment=allow_curt,
        voll_eur_per_kwh=voll,
        da_cost_eur=da_cost_eur,
        id_trade_cost_eur=float(stage2["id_trade_cost_eur"]),
        id_fee_eur=float(stage2["id_fee_eur"]),
        bess=bess,
        dt_hours=dt_hours,
    )

    # ------------------------------------------------------------------
    # Benchmark 4: Perfect-Foresight DA Oracle (full info on actuals)
    # ------------------------------------------------------------------
    (
        oracle_da_pos,
        oracle_ch,
        oracle_dis,
        oracle_soc,
        oracle_curt,
        oracle_shed,
        oracle_soc_res,
    ) = _solve_da_schedule(
        demand_kw=actual_demand,
        pv_kw=actual_pv,
        import_price=da_import_price,
        export_price=da_export_price,
        grid_import_limit_kw=grid_imp_lim,
        grid_export_limit_kw=grid_exp_lim,
        allow_pv_curtailment=allow_curt,
        voll_eur_per_kwh=voll,
        bess=bess,
        dt_hours=dt_hours,
    )
    oracle_da_cost = _compute_da_cost(
        oracle_da_pos, da_import_price, da_export_price, dt_hours
    )
    oracle_res = _realize_oracle_from_da(
        da_pos=oracle_da_pos,
        p_ch_list=oracle_ch,
        p_dis_list=oracle_dis,
        soc_list=oracle_soc,
        pv_curt=oracle_curt,
        load_shed=oracle_shed,
        max_soc_res=oracle_soc_res,
        actual_demand_kw=actual_demand,
        actual_pv_kw=actual_pv,
        da_cost_eur=oracle_da_cost,
        voll_eur_per_kwh=voll,
        bess=bess,
        dt_hours=dt_hours,
    )

    # ------------------------------------------------------------------
    # Baseline-Delta Economic Attribution
    # ------------------------------------------------------------------
    deltas = {
        "rt_bess_vs_hold_da_savings_eur": (
            hold_da_res.total_cost_eur - rt_bess_res.total_cost_eur
        ),
        "id_rt_vs_hold_da_savings_eur": (
            hold_da_res.total_cost_eur - id_rt_res.total_cost_eur
        ),
        "id_rt_vs_rt_bess_savings_eur": (
            rt_bess_res.total_cost_eur - id_rt_res.total_cost_eur
        ),
        "information_regret_eur": (
            id_rt_res.total_cost_eur - oracle_res.total_cost_eur
        ),
        "hold_da_information_regret_eur": (
            hold_da_res.total_cost_eur - oracle_res.total_cost_eur
        ),
        "rt_bess_information_regret_eur": (
            rt_bess_res.total_cost_eur - oracle_res.total_cost_eur
        ),
        "imbalance_volume_reduction_vs_hold_da_kwh": (
            hold_da_res.total_imbalance_volume_kwh
            - id_rt_res.total_imbalance_volume_kwh
        ),
        "imbalance_volume_reduction_vs_rt_bess_kwh": (
            rt_bess_res.total_imbalance_volume_kwh
            - id_rt_res.total_imbalance_volume_kwh
        ),
    }

    return {
        "horizon_steps": horizon,
        "dt_hours": dt_hours,
        "stage1_day_ahead": {
            "da_position_kw": da_pos,
            "da_planned_charge_kw": da_ch,
            "da_planned_discharge_kw": da_dis,
            "da_planned_soc_kwh": da_soc,
            "da_planned_curtailment_kw": da_curt,
            "da_planned_shed_kw": da_shed,
            "da_cost_eur": da_cost_eur,
            "source": stage1_source,
        },
        "stage2_intraday": stage2,
        "stage3_realtime": {
            "net_grid_phys_kw": id_rt_res.net_grid_phys_kw,
            "imbalance_up_kw": id_rt_res.imbalance_up_kw,
            "imbalance_dn_kw": id_rt_res.imbalance_dn_kw,
            "bess_charge_kw": id_rt_res.bess_charge_kw,
            "bess_discharge_kw": id_rt_res.bess_discharge_kw,
            "bess_soc_kwh": id_rt_res.bess_soc_kwh,
            "pv_curtailment_kw": id_rt_res.pv_curtailment_kw,
            "load_shed_kw": id_rt_res.load_shed_kw,
            "max_kirchhoff_residual_kw": id_rt_res.max_kirchhoff_residual_kw,
            "max_soc_residual_kwh": id_rt_res.max_soc_residual_kwh,
        },
        "benchmarks": {
            "hold_da_baseline": _format_benchmark(hold_da_res),
            "rt_bess_only": _format_benchmark(rt_bess_res),
            "id_and_rt_redispatch": _format_benchmark(id_rt_res),
            "perfect_foresight_oracle": _format_benchmark(oracle_res),
        },
        "deltas": deltas,
        "total_cost_eur": id_rt_res.total_cost_eur,
        "da_cost_eur": id_rt_res.da_cost_eur,
        "id_trade_cost_eur": id_rt_res.id_trade_cost_eur,
        "id_fee_eur": id_rt_res.id_fee_eur,
        "brp_imbalance_cost_eur": id_rt_res.brp_imbalance_cost_eur,
        "degradation_cost_eur": id_rt_res.degradation_cost_eur,
        "voll_cost_eur": id_rt_res.voll_cost_eur,
    }
