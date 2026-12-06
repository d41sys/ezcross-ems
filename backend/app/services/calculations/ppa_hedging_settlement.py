"""EU EMD 2024/1711 & EFET renewable PPA, Two-Way CfD, capture-rate, and CVaR95 risk engine.

Provides pure, side-effect-free, stdlib-only calculation functions for:
- Renewable capture price, capture rate, cannibalization discount, profile risk,
  and EU State Aid / EEG consecutive negative-price streak detection.
- EFET Power Purchase Agreement (PPA) settlement across Pay-as-Produced (PaP),
  Baseload, Shaped-Block, and Pay-as-Nominated (PaN) structures with optional
  imbalance settlement and negative-price clauses.
- EU Electricity Market Design (EMD) 2024/1711 Two-Way Contracts for Difference
  (CfDs) with optional collar deadbands, negative-price suspension streaks, and
  capability/deemed-generation settlement bases.
- Portfolio hedge effectiveness and empirical VaR95 / CVaR95 expected shortfall
  analysis across periodic risk buckets (hourly, daily, monthly, 15-min MTU).

All public functions follow the pure dict-in / dict-out contract with strict
input boundary validation, ``math.fsum`` accumulation, and magnitude-scaled
``math.isclose`` cashflow conservation checks.
"""

from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_NEGATIVE_PRICE_THRESHOLD_EUR_PER_MWH: float = 0.0
_DEFAULT_SUSPENSION_STREAK_HOURS: float = 6.0
_DEFAULT_HEDGE_RATIO: float = 1.0
_DEFAULT_CONFIDENCE_LEVEL: float = 0.95
_DEFAULT_DAILY_HOURS: float = 24.0

_VALID_PPA_CONTRACT_TYPES: frozenset[str] = frozenset(
    {"pay_as_produced", "baseload", "shaped", "pay_as_nominated"}
)
_VALID_NEGATIVE_PRICE_RULES: frozenset[str] = frozenset(
    {"none", "zero_floor", "suspend_on_streak", "curtail_on_negative"}
)
_VALID_HEDGE_TYPES: frozenset[str] = frozenset({"ppa", "two_way_cfd", "cfd"})


# ---------------------------------------------------------------------------
# Internal validation & numerical helpers
# ---------------------------------------------------------------------------
def _require_dict(params: Any, name: str = "params") -> dict[str, Any]:
    if not isinstance(params, dict):
        raise ValueError(f"'{name}' must be a dict")
    return params


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    allow_negative: bool = True,
    allow_zero: bool = True,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"'{name}' must be a finite numeric value, not bool/non-number"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite (got {result!r})")
    if not allow_negative and result < 0.0:
        raise ValueError(f"'{name}' must be non-negative (got {result})")
    if not allow_zero and result == 0.0:
        raise ValueError(f"'{name}' must be non-zero")
    return result


def _validate_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be a positive integer")
    if value <= 0:
        raise ValueError(f"'{name}' must be > 0 (got {value})")
    return value


def _validate_float_series(
    value: Any,
    name: str,
    *,
    allow_negative: bool = True,
    expected_length: int | None = None,
) -> list[float]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"'{name}' must be a list or tuple of numbers")
    if len(value) == 0:
        raise ValueError(f"'{name}' must not be empty")
    if expected_length is not None and len(value) != expected_length:
        raise ValueError(
            f"'{name}' length ({len(value)}) does not match expected length ({expected_length})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _validate_finite_float(
                item,
                f"{name}[{idx}]",
                allow_negative=allow_negative,
            )
        )
    return out


def _validate_scalar_or_series(
    value: Any,
    name: str,
    n_steps: int,
    *,
    allow_negative: bool = True,
    max_value: float | None = None,
) -> list[float]:
    if isinstance(value, (list, tuple)):
        series = _validate_float_series(
            value,
            name,
            allow_negative=allow_negative,
            expected_length=n_steps,
        )
        if max_value is not None:
            for idx, item in enumerate(series):
                if item > max_value:
                    raise ValueError(
                        f"'{name}[{idx}]' must be <= {max_value} (got {item})"
                    )
        return series
    scalar = _validate_finite_float(value, name, allow_negative=allow_negative)
    if max_value is not None and scalar > max_value:
        raise ValueError(f"'{name}' must be <= {max_value} (got {scalar})")
    return [scalar] * n_steps


def _extract_generation_mw(params: dict[str, Any]) -> list[float]:
    has_mw = "generation_mw" in params and params["generation_mw"] is not None
    has_kw = "generation_kw" in params and params["generation_kw"] is not None
    if has_mw and has_kw:
        raise ValueError("Provide either 'generation_mw' or 'generation_kw', not both")
    if has_mw:
        return _validate_float_series(
            params["generation_mw"],
            "generation_mw",
            allow_negative=False,
        )
    if has_kw:
        gen_kw = _validate_float_series(
            params["generation_kw"],
            "generation_kw",
            allow_negative=False,
        )
        return [kw / 1000.0 for kw in gen_kw]
    raise ValueError("'generation_mw' (or 'generation_kw') is required")


def _extract_dt_hours(params: dict[str, Any]) -> float:
    raw = params.get("dt_hours", _DEFAULT_DT_HOURS)
    return _validate_finite_float(
        raw,
        "dt_hours",
        allow_negative=False,
        allow_zero=False,
    )


def _is_reconciled(lhs: float, rhs: float, *scales: float) -> bool:
    scale = max(abs(lhs), abs(rhs), *(abs(s) for s in scales))
    return math.isclose(
        lhs,
        rhs,
        rel_tol=1e-9,
        abs_tol=max(1e-12, 1e-9 * scale),
    )


def _detect_negative_streaks(
    spot_prices: list[float],
    threshold: float,
    dt_hours: float,
    suspension_streak_hours: float | None,
) -> tuple[list[bool], list[bool], int, int | None, int]:
    """Identify negative-price steps and qualifying consecutive suspension streaks.

    A step is negative iff ``spot_prices[t] < threshold`` (EU EEG standard:
    strictly below 0.0 EUR/MWh by default). When ``suspension_streak_hours`` is
    provided, every step belonging to a maximal consecutive negative-price run
    of length ``>= max(1, int(round(suspension_streak_hours / dt_hours)))`` is
    flagged as suspended.
    """
    n = len(spot_prices)
    neg_mask: list[bool] = [price < threshold for price in spot_prices]
    suspended_mask: list[bool] = [False] * n

    streak_steps: int | None
    if suspension_streak_hours is None:
        streak_steps = None
    else:
        streak_steps = max(1, int(round(suspension_streak_hours / dt_hours)))

    max_streak_steps = 0
    qualifying_streak_count = 0
    idx = 0
    while idx < n:
        if not neg_mask[idx]:
            idx += 1
            continue
        start = idx
        while idx < n and neg_mask[idx]:
            idx += 1
        run_len = idx - start
        if run_len > max_streak_steps:
            max_streak_steps = run_len
        if streak_steps is not None and run_len >= streak_steps:
            qualifying_streak_count += 1
            for pos in range(start, idx):
                suspended_mask[pos] = True

    return (
        neg_mask,
        suspended_mask,
        max_streak_steps,
        streak_steps,
        qualifying_streak_count,
    )


def _compute_tail_risk_stats(
    buckets: list[float],
    confidence_level: float,
) -> dict[str, float]:
    """Compute mean, population variance/std, empirical VaR, and exact weighted CVaR."""
    m = len(buckets)
    mean_val = math.fsum(buckets) / m
    variance_val = math.fsum((x - mean_val) ** 2 for x in buckets) / m
    std_val = math.sqrt(max(0.0, variance_val))

    sorted_vals = sorted(buckets)
    alpha = 1.0 - confidence_level
    tail_count = alpha * m
    nearest_int = round(tail_count)
    if math.isclose(tail_count, float(nearest_int), rel_tol=1e-12, abs_tol=1e-12):
        full_count = int(nearest_int)
        frac = 0.0
    else:
        full_count = int(math.floor(tail_count))
        frac = tail_count - full_count

    if full_count <= 0:
        var_val = sorted_vals[0]
        cvar_val = sorted_vals[0]
    elif frac == 0.0:
        var_idx = min(full_count - 1, m - 1)
        var_val = sorted_vals[var_idx]
        cvar_val = math.fsum(sorted_vals[:full_count]) / full_count
    else:
        var_idx = min(full_count, m - 1)
        var_val = sorted_vals[var_idx]
        weighted_tail = [*sorted_vals[:full_count], frac * sorted_vals[var_idx]]
        cvar_val = math.fsum(weighted_tail) / tail_count

    return {
        "mean": mean_val,
        "variance": variance_val,
        "std": std_val,
        "var": var_val,
        "cvar": cvar_val,
    }


def _aggregate_into_buckets(
    step_values: list[float],
    bucket_steps: int,
) -> list[float]:
    buckets: list[float] = []
    n = len(step_values)
    for start in range(0, n, bucket_steps):
        buckets.append(math.fsum(step_values[start : start + bucket_steps]))
    return buckets


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def compute_renewable_capture_metrics(params: dict[str, Any]) -> dict[str, Any]:
    """Compute renewable capture price, capture rate, cannibalization, and negative-price streaks.

    Args:
        params: Dictionary with keys:
            - ``generation_mw`` (or ``generation_kw``): Non-negative generation
              profile time series (MW or kW).
            - ``spot_price_eur_per_mwh``: Day-ahead spot price series (EUR/MWh).
            - ``dt_hours`` (optional, default ``1.0``): Time-step duration (hours).
            - ``negative_price_threshold_eur_per_mwh`` (optional, default ``0.0``):
              Strict upper threshold for negative-price classification
              (``spot < threshold``, EU EEG standard).
            - ``suspension_streak_hours`` (optional, default ``6.0``; ``None`` disables):
              Minimum consecutive negative-price duration (hours) that flags all
              steps in the streak as suspended.

    Returns:
        Dictionary of capture-rate, cannibalization, profile-risk, and
        negative-price streak metrics including the exact ``suspended_steps`` mask.
    """
    data = _require_dict(params)
    gen_mw = _extract_generation_mw(data)
    n_steps = len(gen_mw)
    dt_hours = _extract_dt_hours(data)
    spot_prices = _validate_float_series(
        data.get("spot_price_eur_per_mwh"),
        "spot_price_eur_per_mwh",
        allow_negative=True,
        expected_length=n_steps,
    )
    neg_threshold = _validate_finite_float(
        data.get(
            "negative_price_threshold_eur_per_mwh",
            _DEFAULT_NEGATIVE_PRICE_THRESHOLD_EUR_PER_MWH,
        ),
        "negative_price_threshold_eur_per_mwh",
        allow_negative=True,
    )
    raw_susp_hours = data.get(
        "suspension_streak_hours",
        _DEFAULT_SUSPENSION_STREAK_HOURS,
    )
    susp_hours: float | None
    if raw_susp_hours is None:
        susp_hours = None
    else:
        susp_hours = _validate_finite_float(
            raw_susp_hours,
            "suspension_streak_hours",
            allow_negative=False,
            allow_zero=False,
        )

    gen_mwh = [g * dt_hours for g in gen_mw]
    total_generation_mwh = math.fsum(gen_mwh)
    merchant_revenue_eur = math.fsum(
        g * p for g, p in zip(gen_mwh, spot_prices, strict=True)
    )
    baseload_price = math.fsum(spot_prices) / n_steps

    capture_price: float | None
    capture_rate: float | None
    cannibalization_discount: float | None
    profile_risk_cost_eur: float

    if total_generation_mwh > 0.0:
        capture_price = merchant_revenue_eur / total_generation_mwh
        if math.isclose(baseload_price, 0.0, rel_tol=0.0, abs_tol=1e-12):
            capture_rate = None
        else:
            capture_rate = capture_price / baseload_price
        cannibalization_discount = baseload_price - capture_price
        profile_risk_cost_eur = (
            baseload_price * total_generation_mwh - merchant_revenue_eur
        )
    else:
        capture_price = None
        capture_rate = None
        cannibalization_discount = None
        profile_risk_cost_eur = 0.0

    (
        neg_mask,
        suspended_steps,
        max_streak_steps,
        streak_steps,
        qualifying_streaks,
    ) = _detect_negative_streaks(
        spot_prices=spot_prices,
        threshold=neg_threshold,
        dt_hours=dt_hours,
        suspension_streak_hours=susp_hours,
    )

    neg_price_steps = 0
    neg_gen_terms: list[float] = []
    susp_step_count = 0
    susp_gen_terms: list[float] = []
    for g_val, is_neg, is_susp in zip(gen_mwh, neg_mask, suspended_steps, strict=True):
        if is_neg:
            neg_price_steps += 1
            neg_gen_terms.append(g_val)
        if is_susp:
            susp_step_count += 1
            susp_gen_terms.append(g_val)

    negative_price_generation_mwh = math.fsum(neg_gen_terms)
    negative_price_generation_share = (
        negative_price_generation_mwh / total_generation_mwh
        if total_generation_mwh > 0.0
        else 0.0
    )
    suspended_generation_mwh = math.fsum(susp_gen_terms)

    return {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "total_generation_mwh": total_generation_mwh,
        "merchant_revenue_eur": merchant_revenue_eur,
        "baseload_price_eur_per_mwh": baseload_price,
        "capture_price_eur_per_mwh": capture_price,
        "capture_rate": capture_rate,
        "cannibalization_discount_eur_per_mwh": cannibalization_discount,
        "profile_risk_cost_eur": profile_risk_cost_eur,
        "negative_price_threshold_eur_per_mwh": neg_threshold,
        "negative_price_steps": neg_price_steps,
        "negative_price_hours": neg_price_steps * dt_hours,
        "negative_price_generation_mwh": negative_price_generation_mwh,
        "negative_price_generation_share": negative_price_generation_share,
        "max_negative_streak_steps": max_streak_steps,
        "max_negative_streak_hours": max_streak_steps * dt_hours,
        "suspension_streak_steps": streak_steps,
        "negative_streak_count": qualifying_streaks,
        "suspended_steps": suspended_steps,
        "suspended_step_count": susp_step_count,
        "suspended_generation_mwh": suspended_generation_mwh,
    }


def settle_ppa_contract(params: dict[str, Any]) -> dict[str, Any]:
    """Settle a European renewable PPA contract with exact cashflow conservation.

    Supports EFET structures:
    - ``"pay_as_produced"``: ``q_ppa[t] = hedge_ratio * gen_mwh[t]``.
    - ``"baseload"``: constant ``q_ppa[t] = baseload_mw * dt_hours``.
    - ``"shaped"``: profile ``q_ppa[t] = contracted_mw[t] * dt_hours``.
    - ``"pay_as_nominated"``: schedule ``q_ppa[t] = nominated_mw[t] * dt_hours``
      with nomination-error imbalance settlement.

    Negative-price clauses (``negative_price_rule``):
    - ``"none"``: Standard PPA settlement at ``strike_eur_per_mwh`` on all steps.
    - ``"zero_floor"``: Effective PPA strike is set to ``0.0 EUR/MWh`` on steps
      where ``spot < negative_price_threshold_eur_per_mwh``.
    - ``"suspend_on_streak"``: PPA settlement is suspended (``0.0 EUR``) during
      consecutive negative-price streaks of length ``>= suspension_streak_hours``.
    - ``"curtail_on_negative"``: PPA does not pay when ``spot < threshold`` and
      the generator voluntarily curtails output to ``0.0 MWh`` to avoid paying
      negative spot prices.

    Args:
        params: Input dictionary with generation, spot prices, contract terms,
            optional imbalance prices (EUR/MWh), and negative-price rule settings.

    Returns:
        Dictionary of aggregated and per-step PPA cashflows, realized price,
        profile/volume risk costs, buyer net payment, and ``cashflow_reconciled``.
    """
    data = _require_dict(params)
    gen_mw = _extract_generation_mw(data)
    n_steps = len(gen_mw)
    dt_hours = _extract_dt_hours(data)
    spot_prices = _validate_float_series(
        data.get("spot_price_eur_per_mwh"),
        "spot_price_eur_per_mwh",
        allow_negative=True,
        expected_length=n_steps,
    )
    if "strike_eur_per_mwh" not in data:
        raise ValueError("'strike_eur_per_mwh' is required")
    strike = _validate_finite_float(
        data["strike_eur_per_mwh"],
        "strike_eur_per_mwh",
        allow_negative=True,
    )

    contract_type = data.get("contract_type")
    if (
        not isinstance(contract_type, str)
        or contract_type not in _VALID_PPA_CONTRACT_TYPES
    ):
        raise ValueError(
            f"'contract_type' must be one of {sorted(_VALID_PPA_CONTRACT_TYPES)}"
        )

    neg_rule = data.get("negative_price_rule", "none")
    if not isinstance(neg_rule, str) or neg_rule not in _VALID_NEGATIVE_PRICE_RULES:
        raise ValueError(
            f"'negative_price_rule' must be one of {sorted(_VALID_NEGATIVE_PRICE_RULES)}"
        )

    neg_threshold = _validate_finite_float(
        data.get(
            "negative_price_threshold_eur_per_mwh",
            _DEFAULT_NEGATIVE_PRICE_THRESHOLD_EUR_PER_MWH,
        ),
        "negative_price_threshold_eur_per_mwh",
        allow_negative=True,
    )
    raw_susp_hours = data.get(
        "suspension_streak_hours",
        _DEFAULT_SUSPENSION_STREAK_HOURS,
    )
    susp_hours: float | None
    if raw_susp_hours is None:
        susp_hours = None
    else:
        susp_hours = _validate_finite_float(
            raw_susp_hours,
            "suspension_streak_hours",
            allow_negative=False,
            allow_zero=False,
        )

    # Validate optional imbalance price series/scalars (default to spot prices).
    raw_imb_short = data.get("imbalance_short_eur_per_mwh")
    imb_short_prices = (
        spot_prices
        if raw_imb_short is None
        else _validate_scalar_or_series(
            raw_imb_short,
            "imbalance_short_eur_per_mwh",
            n_steps,
            allow_negative=True,
        )
    )
    raw_imb_long = data.get("imbalance_long_eur_per_mwh")
    imb_long_prices = (
        spot_prices
        if raw_imb_long is None
        else _validate_scalar_or_series(
            raw_imb_long,
            "imbalance_long_eur_per_mwh",
            n_steps,
            allow_negative=True,
        )
    )

    gen_avail_mwh = [g * dt_hours for g in gen_mw]

    # Build nominal contracted volume per step before negative-price curtailment.
    hedge_ratio = _DEFAULT_HEDGE_RATIO
    base_contracted_mwh: list[float]
    if contract_type == "pay_as_produced":
        hedge_ratio = _validate_finite_float(
            data.get("hedge_ratio", _DEFAULT_HEDGE_RATIO),
            "hedge_ratio",
            allow_negative=False,
        )
        if hedge_ratio > 1.0:
            raise ValueError(f"'hedge_ratio' must be in [0.0, 1.0] (got {hedge_ratio})")
        base_contracted_mwh = [hedge_ratio * g for g in gen_avail_mwh]
    elif contract_type == "baseload":
        if "baseload_mw" not in data:
            raise ValueError("'baseload_mw' is required for baseload PPA")
        baseload_mw = _validate_finite_float(
            data["baseload_mw"],
            "baseload_mw",
            allow_negative=False,
        )
        q_step = baseload_mw * dt_hours
        base_contracted_mwh = [q_step] * n_steps
    elif contract_type == "shaped":
        if "contracted_mw" not in data:
            raise ValueError("'contracted_mw' is required for shaped PPA")
        contracted_mw = _validate_float_series(
            data["contracted_mw"],
            "contracted_mw",
            allow_negative=False,
            expected_length=n_steps,
        )
        base_contracted_mwh = [c * dt_hours for c in contracted_mw]
    else:  # "pay_as_nominated"
        if "nominated_mw" not in data:
            raise ValueError("'nominated_mw' is required for pay_as_nominated PPA")
        nominated_mw = _validate_float_series(
            data["nominated_mw"],
            "nominated_mw",
            allow_negative=False,
            expected_length=n_steps,
        )
        base_contracted_mwh = [nom * dt_hours for nom in nominated_mw]

    neg_mask, suspended_mask, _, _, _ = _detect_negative_streaks(
        spot_prices=spot_prices,
        threshold=neg_threshold,
        dt_hours=dt_hours,
        suspension_streak_hours=susp_hours,
    )

    step_gen_actual: list[float] = []
    step_curtailed: list[float] = []
    step_q_eff: list[float] = []
    step_deficit: list[float] = []
    step_surplus: list[float] = []
    step_merchant: list[float] = []
    step_ppa_settlement: list[float] = []
    step_imbalance_cost: list[float] = []
    step_realized: list[float] = []
    step_buyer_payment: list[float] = []
    step_contracted_spot_val: list[float] = []
    suspended_steps_count = 0

    for idx in range(n_steps):
        p_spot = spot_prices[idx]
        g_avail = gen_avail_mwh[idx]
        q_nom = base_contracted_mwh[idx]
        is_neg = neg_mask[idx]
        is_susp = suspended_mask[idx]

        if neg_rule == "curtail_on_negative" and is_neg:
            g_actual = 0.0
            curtailed = g_avail
            q_eff = 0.0
            ppa_pay = 0.0
            imb_cost = 0.0
            buyer_pay = 0.0
            suspended_steps_count += 1
        else:
            g_actual = g_avail
            curtailed = 0.0
            q_eff = q_nom

            if neg_rule == "suspend_on_streak" and is_susp:
                ppa_pay = 0.0
                buyer_pay = p_spot * q_eff
                suspended_steps_count += 1
            elif neg_rule == "zero_floor" and is_neg:
                ppa_pay = (0.0 - p_spot) * q_eff
                buyer_pay = 0.0
            else:
                ppa_pay = (strike - p_spot) * q_eff
                buyer_pay = strike * q_eff

            if contract_type == "pay_as_produced":
                imb_cost = 0.0
            elif g_actual < q_eff:
                imb_cost = (q_eff - g_actual) * (imb_short_prices[idx] - p_spot)
            elif g_actual > q_eff:
                imb_cost = (g_actual - q_eff) * (p_spot - imb_long_prices[idx])
            else:
                imb_cost = 0.0

        merch_rev = g_actual * p_spot
        realized_rev = merch_rev + ppa_pay - imb_cost
        deficit = max(0.0, q_eff - g_actual)
        surplus = max(0.0, g_actual - q_eff)

        step_gen_actual.append(g_actual)
        step_curtailed.append(curtailed)
        step_q_eff.append(q_eff)
        step_deficit.append(deficit)
        step_surplus.append(surplus)
        step_merchant.append(merch_rev)
        step_ppa_settlement.append(ppa_pay)
        step_imbalance_cost.append(imb_cost)
        step_realized.append(realized_rev)
        step_buyer_payment.append(buyer_pay)
        step_contracted_spot_val.append(q_eff * p_spot)

    total_available_mwh = math.fsum(gen_avail_mwh)
    total_generation_mwh = math.fsum(step_gen_actual)
    curtailed_generation_mwh = math.fsum(step_curtailed)
    total_contracted_mwh = math.fsum(step_q_eff)
    total_deficit_mwh = math.fsum(step_deficit)
    total_surplus_mwh = math.fsum(step_surplus)

    merchant_revenue_eur = math.fsum(step_merchant)
    ppa_settlement_eur = math.fsum(step_ppa_settlement)
    imbalance_cost_eur = math.fsum(step_imbalance_cost)
    total_realized_revenue_eur = math.fsum(step_realized)
    buyer_net_payment_eur = math.fsum(step_buyer_payment)

    baseload_price = math.fsum(spot_prices) / n_steps
    if total_generation_mwh > 0.0:
        capture_price = merchant_revenue_eur / total_generation_mwh
        realized_price: float | None = total_realized_revenue_eur / total_generation_mwh
        profile_risk_eur = baseload_price * total_generation_mwh - merchant_revenue_eur
        if contract_type == "pay_as_produced":
            volume_risk_eur = 0.0
        else:
            contracted_spot_eur = math.fsum(step_contracted_spot_val)
            volume_risk_eur = (
                contracted_spot_eur - total_contracted_mwh * capture_price
            ) + imbalance_cost_eur
    else:
        realized_price = None
        profile_risk_eur = 0.0
        if contract_type == "pay_as_produced" or total_contracted_mwh == 0.0:
            volume_risk_eur = 0.0
        else:
            volume_risk_eur = math.fsum(step_contracted_spot_val) + imbalance_cost_eur

    reconciled_lhs = merchant_revenue_eur + ppa_settlement_eur - imbalance_cost_eur
    cashflow_reconciled = _is_reconciled(
        reconciled_lhs,
        total_realized_revenue_eur,
        math.fsum(abs(x) for x in step_merchant),
        math.fsum(abs(x) for x in step_ppa_settlement),
        math.fsum(abs(x) for x in step_imbalance_cost),
    )

    return {
        "contract_type": contract_type,
        "negative_price_rule": neg_rule,
        "dt_hours": dt_hours,
        "n_steps": n_steps,
        "strike_eur_per_mwh": strike,
        "total_available_generation_mwh": total_available_mwh,
        "total_generation_mwh": total_generation_mwh,
        "curtailed_generation_mwh": curtailed_generation_mwh,
        "total_contracted_mwh": total_contracted_mwh,
        "total_deficit_mwh": total_deficit_mwh,
        "total_surplus_mwh": total_surplus_mwh,
        "suspended_steps_count": suspended_steps_count,
        "merchant_revenue_eur": merchant_revenue_eur,
        "ppa_settlement_eur": ppa_settlement_eur,
        "imbalance_cost_eur": imbalance_cost_eur,
        "total_realized_revenue_eur": total_realized_revenue_eur,
        "realized_price_eur_per_mwh": realized_price,
        "buyer_net_payment_eur": buyer_net_payment_eur,
        "profile_risk_eur": profile_risk_eur,
        "volume_risk_eur": volume_risk_eur,
        "cashflow_reconciled": cashflow_reconciled,
        "step_merchant_revenue_eur": step_merchant,
        "step_ppa_settlement_eur": step_ppa_settlement,
        "step_imbalance_cost_eur": step_imbalance_cost,
        "step_realized_revenue_eur": step_realized,
    }


def settle_two_way_cfd(params: dict[str, Any]) -> dict[str, Any]:
    """Settle an EU EMD 2024/1711 Two-Way Contract for Difference (CfD).

    Supports:
    - Symmetric two-way strike (``collar_low == strike == collar_high``) or an
      optional deadband collar ``[collar_low_eur_per_mwh, collar_high_eur_per_mwh]``
      with ``collar_low <= strike <= collar_high``:
      - ``spot < collar_low``: top-up support ``(collar_low - spot) * q_cfd``
        (suspended to ``0.0`` during consecutive negative-price streaks of
        length ``>= negative_price_suspension_hours``).
      - ``collar_low <= spot <= collar_high``: deadband, zero CfD transfer.
      - ``spot > collar_high``: clawback ``(spot - collar_high) * q_cfd``
        returned to the counterparty / state.
    - Capability / deemed-generation settlement via either
      ``deemed_generation_mwh`` or ``reference_capacity_factor`` +
      ``installed_capacity_mw``.

    Args:
        params: Input dictionary with generation, spot prices, strike, optional
            collar bounds, negative-price suspension rule, and optional deemed
            generation basis.

    Returns:
        Dictionary of CfD support, clawback, net settlement, counterparty
        cashflow, total generator revenue, suspended MWh, and exact reconciliation.
    """
    data = _require_dict(params)
    gen_mw = _extract_generation_mw(data)
    n_steps = len(gen_mw)
    dt_hours = _extract_dt_hours(data)
    spot_prices = _validate_float_series(
        data.get("spot_price_eur_per_mwh"),
        "spot_price_eur_per_mwh",
        allow_negative=True,
        expected_length=n_steps,
    )
    if "strike_eur_per_mwh" not in data:
        raise ValueError("'strike_eur_per_mwh' is required")
    strike = _validate_finite_float(
        data["strike_eur_per_mwh"],
        "strike_eur_per_mwh",
        allow_negative=True,
    )

    raw_collar_low = data.get("collar_low_eur_per_mwh")
    raw_collar_high = data.get("collar_high_eur_per_mwh")
    collar_low = (
        strike
        if raw_collar_low is None
        else _validate_finite_float(
            raw_collar_low,
            "collar_low_eur_per_mwh",
            allow_negative=True,
        )
    )
    collar_high = (
        strike
        if raw_collar_high is None
        else _validate_finite_float(
            raw_collar_high,
            "collar_high_eur_per_mwh",
            allow_negative=True,
        )
    )
    if collar_low > collar_high:
        raise ValueError(
            f"'collar_low_eur_per_mwh' ({collar_low}) cannot exceed "
            f"'collar_high_eur_per_mwh' ({collar_high})"
        )
    if collar_low > strike or strike > collar_high:
        raise ValueError(
            f"Collar bounds must satisfy collar_low <= strike <= collar_high "
            f"(got collar_low={collar_low}, strike={strike}, collar_high={collar_high})"
        )

    neg_threshold = _validate_finite_float(
        data.get(
            "negative_price_threshold_eur_per_mwh",
            _DEFAULT_NEGATIVE_PRICE_THRESHOLD_EUR_PER_MWH,
        ),
        "negative_price_threshold_eur_per_mwh",
        allow_negative=True,
    )
    raw_susp_hours = data.get(
        "negative_price_suspension_hours",
        _DEFAULT_SUSPENSION_STREAK_HOURS,
    )
    susp_hours: float | None
    if raw_susp_hours is None:
        susp_hours = None
    else:
        susp_hours = _validate_finite_float(
            raw_susp_hours,
            "negative_price_suspension_hours",
            allow_negative=False,
            allow_zero=False,
        )

    gen_mwh = [g * dt_hours for g in gen_mw]

    has_deemed = (
        "deemed_generation_mwh" in data and data["deemed_generation_mwh"] is not None
    )
    has_ref_cf = (
        "reference_capacity_factor" in data
        and data["reference_capacity_factor"] is not None
    )
    if has_deemed and has_ref_cf:
        raise ValueError(
            "Provide either 'deemed_generation_mwh' or 'reference_capacity_factor', not both"
        )

    settlement_basis: str
    cfd_volume_mwh: list[float]
    if has_deemed:
        settlement_basis = "deemed_generation"
        cfd_volume_mwh = _validate_float_series(
            data["deemed_generation_mwh"],
            "deemed_generation_mwh",
            allow_negative=False,
            expected_length=n_steps,
        )
    elif has_ref_cf:
        settlement_basis = "deemed_generation"
        if "installed_capacity_mw" not in data or data["installed_capacity_mw"] is None:
            raise ValueError(
                "'installed_capacity_mw' is required when 'reference_capacity_factor' is provided"
            )
        installed_mw = _validate_finite_float(
            data["installed_capacity_mw"],
            "installed_capacity_mw",
            allow_negative=False,
        )
        ref_cf = _validate_scalar_or_series(
            data["reference_capacity_factor"],
            "reference_capacity_factor",
            n_steps,
            allow_negative=False,
            max_value=1.0,
        )
        cfd_volume_mwh = [installed_mw * cf * dt_hours for cf in ref_cf]
    else:
        settlement_basis = "actual_generation"
        cfd_volume_mwh = gen_mwh

    _, suspended_mask, _, _, _ = _detect_negative_streaks(
        spot_prices=spot_prices,
        threshold=neg_threshold,
        dt_hours=dt_hours,
        suspension_streak_hours=susp_hours,
    )

    step_merchant: list[float] = []
    step_support: list[float] = []
    step_clawback: list[float] = []
    step_net_cfd: list[float] = []
    step_total_rev: list[float] = []
    suspended_vol_terms: list[float] = []
    suspended_steps_count = 0

    for idx in range(n_steps):
        p_spot = spot_prices[idx]
        g_mwh = gen_mwh[idx]
        q_cfd = cfd_volume_mwh[idx]
        is_susp = suspended_mask[idx]

        merch_rev = g_mwh * p_spot
        support = 0.0
        clawback = 0.0

        if is_susp:
            suspended_steps_count += 1
            suspended_vol_terms.append(q_cfd)

        if p_spot < collar_low:
            if not is_susp:
                support = (collar_low - p_spot) * q_cfd
        elif p_spot > collar_high:
            clawback = (p_spot - collar_high) * q_cfd

        net_cfd = support - clawback
        total_rev = merch_rev + net_cfd

        step_merchant.append(merch_rev)
        step_support.append(support)
        step_clawback.append(clawback)
        step_net_cfd.append(net_cfd)
        step_total_rev.append(total_rev)

    total_generation_mwh = math.fsum(gen_mwh)
    total_cfd_volume_mwh = math.fsum(cfd_volume_mwh)
    suspended_mwh = math.fsum(suspended_vol_terms)
    merchant_revenue_eur = math.fsum(step_merchant)
    cfd_support_eur = math.fsum(step_support)
    cfd_clawback_eur = math.fsum(step_clawback)
    net_cfd_settlement_eur = math.fsum(step_net_cfd)
    counterparty_net_cashflow_eur = cfd_clawback_eur - cfd_support_eur
    total_generator_revenue_eur = math.fsum(step_total_rev)

    realized_price: float | None = (
        total_generator_revenue_eur / total_generation_mwh
        if total_generation_mwh > 0.0
        else None
    )

    gross_merchant_scale = math.fsum(abs(x) for x in step_merchant)
    cashflow_reconciled = (
        _is_reconciled(
            cfd_support_eur - cfd_clawback_eur,
            net_cfd_settlement_eur,
            cfd_support_eur,
            cfd_clawback_eur,
        )
        and _is_reconciled(
            merchant_revenue_eur + net_cfd_settlement_eur,
            total_generator_revenue_eur,
            gross_merchant_scale,
            cfd_support_eur,
            cfd_clawback_eur,
        )
        and _is_reconciled(
            net_cfd_settlement_eur + counterparty_net_cashflow_eur,
            0.0,
            cfd_support_eur,
            cfd_clawback_eur,
        )
    )

    return {
        "dt_hours": dt_hours,
        "n_steps": n_steps,
        "strike_eur_per_mwh": strike,
        "collar_low_eur_per_mwh": collar_low,
        "collar_high_eur_per_mwh": collar_high,
        "settlement_basis": settlement_basis,
        "total_generation_mwh": total_generation_mwh,
        "total_cfd_volume_mwh": total_cfd_volume_mwh,
        "suspended_steps_count": suspended_steps_count,
        "suspended_mwh": suspended_mwh,
        "merchant_revenue_eur": merchant_revenue_eur,
        "cfd_support_eur": cfd_support_eur,
        "cfd_clawback_eur": cfd_clawback_eur,
        "net_cfd_settlement_eur": net_cfd_settlement_eur,
        "counterparty_net_cashflow_eur": counterparty_net_cashflow_eur,
        "total_generator_revenue_eur": total_generator_revenue_eur,
        "realized_price_eur_per_mwh": realized_price,
        "cashflow_reconciled": cashflow_reconciled,
        "step_merchant_revenue_eur": step_merchant,
        "step_cfd_support_eur": step_support,
        "step_cfd_clawback_eur": step_clawback,
        "step_net_cfd_settlement_eur": step_net_cfd,
        "step_total_generator_revenue_eur": step_total_rev,
    }


def _compact_settlement_summary(settlement: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in settlement.items() if not k.startswith("step_")}


def _resolve_portfolio_cashflows(
    data: dict[str, Any],
) -> tuple[
    list[float],
    list[float],
    float,
    bool,
    dict[str, Any] | list[dict[str, Any]] | None,
]:
    has_direct = "merchant_cashflows_eur" in data or "hedged_cashflows_eur" in data
    has_gen = ("generation_mw" in data and data["generation_mw"] is not None) or (
        "generation_kw" in data and data["generation_kw"] is not None
    )

    if has_direct and has_gen:
        raise ValueError(
            "Provide either direct cashflows ('merchant_cashflows_eur'/'hedged_cashflows_eur') "
            "or generation-based contract inputs, not both"
        )

    dt_hours = _extract_dt_hours(data)

    if has_direct:
        merchant_steps = _validate_float_series(
            data.get("merchant_cashflows_eur"),
            "merchant_cashflows_eur",
            allow_negative=True,
        )
        hedged_steps = _validate_float_series(
            data.get("hedged_cashflows_eur"),
            "hedged_cashflows_eur",
            allow_negative=True,
            expected_length=len(merchant_steps),
        )
        return merchant_steps, hedged_steps, dt_hours, True, None

    if not has_gen:
        raise ValueError(
            "Provide either 'generation_mw'/'generation_kw' with contract settings "
            "or direct 'merchant_cashflows_eur' and 'hedged_cashflows_eur'"
        )

    if "contracts" in data and data["contracts"] is not None:
        raw_contracts = data["contracts"]
        if not isinstance(raw_contracts, (list, tuple)) or len(raw_contracts) == 0:
            raise ValueError("'contracts' must be a non-empty list of contract dicts")

        base_fields: dict[str, Any] = {
            "spot_price_eur_per_mwh": data.get("spot_price_eur_per_mwh"),
            "dt_hours": dt_hours,
        }
        if "generation_mw" in data and data["generation_mw"] is not None:
            base_fields["generation_mw"] = data["generation_mw"]
        if "generation_kw" in data and data["generation_kw"] is not None:
            base_fields["generation_kw"] = data["generation_kw"]

        if len(raw_contracts) == 1:
            single_spec = _require_dict(raw_contracts[0], "contracts[0]")
            merged = {**single_spec, **base_fields}
            hedge_type = merged.get("hedge_type", "ppa")
            if not isinstance(hedge_type, str) or hedge_type not in _VALID_HEDGE_TYPES:
                raise ValueError(
                    f"'hedge_type' must be one of {sorted(_VALID_HEDGE_TYPES)}"
                )
            if hedge_type == "ppa":
                res = settle_ppa_contract(merged)
                return (
                    res["step_merchant_revenue_eur"],
                    res["step_realized_revenue_eur"],
                    dt_hours,
                    bool(res["cashflow_reconciled"]),
                    [_compact_settlement_summary(res)],
                )
            res = settle_two_way_cfd(merged)
            return (
                res["step_merchant_revenue_eur"],
                res["step_total_generator_revenue_eur"],
                dt_hours,
                bool(res["cashflow_reconciled"]),
                [_compact_settlement_summary(res)],
            )

        # Multi-contract overlay: accumulate financial hedge settlements over shared merchant flow.
        summaries: list[dict[str, Any]] = []
        merchant_steps_multi: list[float] | None = None
        hedge_overlays: list[list[float]] = []
        all_reconciled = True

        for idx, raw_spec in enumerate(raw_contracts):
            spec = _require_dict(raw_spec, f"contracts[{idx}]")
            merged = {**spec, **base_fields}
            hedge_type = merged.get("hedge_type", "ppa")
            if not isinstance(hedge_type, str) or hedge_type not in _VALID_HEDGE_TYPES:
                raise ValueError(
                    f"'contracts[{idx}].hedge_type' must be one of {sorted(_VALID_HEDGE_TYPES)}"
                )
            if hedge_type == "ppa":
                if merged.get("negative_price_rule") == "curtail_on_negative":
                    raise ValueError(
                        "'curtail_on_negative' is not supported in multi-contract overlays"
                    )
                res = settle_ppa_contract(merged)
                overlay = [
                    p - imb
                    for p, imb in zip(
                        res["step_ppa_settlement_eur"],
                        res["step_imbalance_cost_eur"],
                        strict=True,
                    )
                ]
            else:
                res = settle_two_way_cfd(merged)
                overlay = list(res["step_net_cfd_settlement_eur"])

            if merchant_steps_multi is None:
                merchant_steps_multi = list(res["step_merchant_revenue_eur"])
            hedge_overlays.append(overlay)
            all_reconciled = all_reconciled and bool(res["cashflow_reconciled"])
            summaries.append(_compact_settlement_summary(res))

        assert merchant_steps_multi is not None
        n_steps = len(merchant_steps_multi)
        hedged_steps_multi: list[float] = []
        for t in range(n_steps):
            hedged_steps_multi.append(
                math.fsum([merchant_steps_multi[t], *(ov[t] for ov in hedge_overlays)])
            )
        return (
            merchant_steps_multi,
            hedged_steps_multi,
            dt_hours,
            all_reconciled,
            summaries,
        )

    # Single contract directly in params.
    raw_hedge_type = data.get("hedge_type")
    if raw_hedge_type is None:
        hedge_type = "ppa" if "contract_type" in data else "two_way_cfd"
    elif isinstance(raw_hedge_type, str) and raw_hedge_type in _VALID_HEDGE_TYPES:
        hedge_type = raw_hedge_type
    else:
        raise ValueError(f"'hedge_type' must be one of {sorted(_VALID_HEDGE_TYPES)}")

    if hedge_type == "ppa":
        res = settle_ppa_contract(data)
        return (
            res["step_merchant_revenue_eur"],
            res["step_realized_revenue_eur"],
            dt_hours,
            bool(res["cashflow_reconciled"]),
            _compact_settlement_summary(res),
        )

    res = settle_two_way_cfd(data)
    return (
        res["step_merchant_revenue_eur"],
        res["step_total_generator_revenue_eur"],
        dt_hours,
        bool(res["cashflow_reconciled"]),
        _compact_settlement_summary(res),
    )


def evaluate_ppa_hedging_portfolio(params: dict[str, Any]) -> dict[str, Any]:
    """Evaluate merchant vs hedged cashflow risk, variance reduction, VaR95, and CVaR95.

    Aggregates step-level merchant and hedged revenues into periodic risk
    buckets (e.g. ``bucket_steps=24`` for hourly daily buckets, ``96`` for
    15-minute daily buckets, or ``730`` for hourly monthly buckets), computes
    mean, standard deviation, variance reduction %, empirical VaR95 and exact
    weighted-tail CVaR95 (expected shortfall), and verifies end-to-end cashflow
    conservation.

    Args:
        params: Input dictionary containing either:
            - Generation + spot prices + single PPA/CfD contract parameters (or
              ``contracts`` list for multi-contract overlays), OR
            - Direct ``merchant_cashflows_eur`` and ``hedged_cashflows_eur`` series.
            Optional keys:
            - ``bucket_steps``: Positive integer steps per risk bucket. Defaults
              to daily buckets when at least 2 full days are present, else ``1``.
            - ``confidence_level`` (default ``0.95``): VaR/CVaR confidence level
              in ``(0.0, 1.0)``.

    Returns:
        Dictionary of portfolio totals, bucket statistics, variance reduction %,
        VaR95/CVaR95 values, uplifts, and ``cashflow_reconciled``.
    """
    data = _require_dict(params)

    confidence_level = _validate_finite_float(
        data.get("confidence_level", _DEFAULT_CONFIDENCE_LEVEL),
        "confidence_level",
        allow_negative=False,
        allow_zero=False,
    )
    if confidence_level >= 1.0:
        raise ValueError(
            f"'confidence_level' must be strictly in (0.0, 1.0) (got {confidence_level})"
        )

    (
        merchant_steps,
        hedged_steps,
        dt_hours,
        underlying_reconciled,
        settlement_summary,
    ) = _resolve_portfolio_cashflows(data)

    n_steps = len(merchant_steps)
    raw_bucket_steps = data.get("bucket_steps")
    if raw_bucket_steps is None:
        daily_steps = max(1, int(round(_DEFAULT_DAILY_HOURS / dt_hours)))
        bucket_steps = daily_steps if n_steps >= 2 * daily_steps else 1
    else:
        bucket_steps = _validate_positive_int(raw_bucket_steps, "bucket_steps")
        if bucket_steps > n_steps:
            raise ValueError(
                f"'bucket_steps' ({bucket_steps}) cannot exceed number of time steps ({n_steps})"
            )

    merchant_buckets = _aggregate_into_buckets(merchant_steps, bucket_steps)
    hedged_buckets = _aggregate_into_buckets(hedged_steps, bucket_steps)
    n_buckets = len(merchant_buckets)
    has_partial_final_bucket = (n_steps % bucket_steps) != 0

    merchant_stats = _compute_tail_risk_stats(merchant_buckets, confidence_level)
    hedged_stats = _compute_tail_risk_stats(hedged_buckets, confidence_level)

    merchant_var = merchant_stats["variance"]
    hedged_var = hedged_stats["variance"]
    variance_reduction_pct: float | None
    if merchant_var > 1e-24:
        variance_reduction_pct = ((merchant_var - hedged_var) / merchant_var) * 100.0
    elif hedged_var <= 1e-24:
        variance_reduction_pct = 0.0
    else:
        variance_reduction_pct = None

    total_merchant_revenue_eur = math.fsum(merchant_steps)
    total_hedged_revenue_eur = math.fsum(hedged_steps)
    total_hedge_settlement_eur = total_hedged_revenue_eur - total_merchant_revenue_eur

    merchant_bucket_sum = math.fsum(merchant_buckets)
    hedged_bucket_sum = math.fsum(hedged_buckets)
    merchant_gross_scale = math.fsum(abs(x) for x in merchant_steps)
    hedged_gross_scale = math.fsum(abs(x) for x in hedged_steps)

    cashflow_reconciled = (
        underlying_reconciled
        and _is_reconciled(
            merchant_bucket_sum,
            total_merchant_revenue_eur,
            merchant_gross_scale,
        )
        and _is_reconciled(
            hedged_bucket_sum,
            total_hedged_revenue_eur,
            hedged_gross_scale,
        )
    )

    return {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "bucket_steps": bucket_steps,
        "n_buckets": n_buckets,
        "has_partial_final_bucket": has_partial_final_bucket,
        "confidence_level": confidence_level,
        "total_merchant_revenue_eur": total_merchant_revenue_eur,
        "total_hedged_revenue_eur": total_hedged_revenue_eur,
        "total_hedge_settlement_eur": total_hedge_settlement_eur,
        "merchant_mean_bucket_eur": merchant_stats["mean"],
        "hedged_mean_bucket_eur": hedged_stats["mean"],
        "merchant_std_bucket_eur": merchant_stats["std"],
        "hedged_std_bucket_eur": hedged_stats["std"],
        "merchant_variance_bucket_eur2": merchant_var,
        "hedged_variance_bucket_eur2": hedged_var,
        "variance_reduction_pct": variance_reduction_pct,
        "merchant_var95_eur": merchant_stats["var"],
        "hedged_var95_eur": hedged_stats["var"],
        "var95_uplift_eur": hedged_stats["var"] - merchant_stats["var"],
        "merchant_cvar95_eur": merchant_stats["cvar"],
        "hedged_cvar95_eur": hedged_stats["cvar"],
        "cvar95_uplift_eur": hedged_stats["cvar"] - merchant_stats["cvar"],
        "cashflow_reconciled": cashflow_reconciled,
        "merchant_bucket_cashflows_eur": merchant_buckets,
        "hedged_bucket_cashflows_eur": hedged_buckets,
        "settlement_summary": settlement_summary,
    }
