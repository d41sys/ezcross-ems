"""Techno-economic project finance valuation, debt/DSCR, LCOE, and sensitivity engine.

Pure calculation module — Python standard library only.
No database, ORM, FastAPI, Pydantic, numpy, or I/O imports.
All public entry points are deterministic ``dict`` in / ``dict`` out functions
using ``math.fsum`` for all summations and scaled ``math.isclose`` for
conservation and amortization reconciliation checks.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------
_IRR_MIN_EXCLUSIVE: float = -0.99
_IRR_MAX_INCLUSIVE: float = 10.0
_IRR_MAX_BISECTION_ITERS: int = 160
_IRR_RESIDUAL_ABS_TOL: float = 1e-8

_DEFAULT_MIN_DSCR_COVENANT: float = 1.20
_DEFAULT_SWING_PCT: float = 20.0

_REL_TOL: float = 1e-9
_ABS_TOL: float = 1e-12

_TORNADO_DRIVERS: tuple[str, ...] = (
    "capex_eur",
    "discount_rate",
    "annual_revenue_eur",
    "annual_opex_eur",
    "degradation_rate",
)


# ---------------------------------------------------------------------------
# Input validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(payload: Any, name: str = "payload") -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError(f"{name} must be a dict/mapping")
    return payload


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    min_inclusive: bool = True,
    max_value: float | None = None,
    max_inclusive: bool = True,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if min_value is not None:
        if min_inclusive and result < min_value:
            raise ValueError(f"{name} must be >= {min_value} (got {result})")
        if not min_inclusive and result <= min_value:
            raise ValueError(f"{name} must be > {min_value} (got {result})")
    if max_value is not None:
        if max_inclusive and result > max_value:
            raise ValueError(f"{name} must be <= {max_value} (got {result})")
        if not max_inclusive and result >= max_value:
            raise ValueError(f"{name} must be < {max_value} (got {result})")
    return result


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {value})")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value} (got {value})")
    return value


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    min_len: int = 1,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if len(value) < min_len:
        raise ValueError(f"{name} must contain at least {min_len} items")
    return tuple(
        _require_finite_float(item, f"{name}[{idx}]") for idx, item in enumerate(value)
    )


def _scaled_isclose(a: float, b: float, scale: float) -> bool:
    """Compare two floats using scaled tolerances suitable for currency sums."""
    eff_scale = max(1.0, abs(scale))
    return math.isclose(a, b, rel_tol=_REL_TOL, abs_tol=_ABS_TOL * eff_scale)


# ---------------------------------------------------------------------------
# Core numerical helpers
# ---------------------------------------------------------------------------
def _discount_value(value: float, period: int, rate: float) -> float:
    """Return ``value / (1 + rate)^period`` with log-space overflow/underflow guards."""
    if period == 0 or value == 0.0 or rate == 0.0:
        return float(value)
    log_denom = float(period) * math.log1p(rate)
    if log_denom >= 700.0:
        return 0.0
    if log_denom <= -700.0:
        raise ValueError(
            f"Discount factor underflow at period {period} for discount_rate={rate}"
        )
    term = value / ((1.0 + rate) ** period)
    if not math.isfinite(term):
        raise ValueError(
            f"Non-finite discounted cashflow at period {period} for discount_rate={rate}"
        )
    return term


def _discount_cashflows(cashflows: Sequence[float], rate: float) -> list[float]:
    """Return discounted cashflows ``CF_t / (1 + rate)^t`` for ``t = 0..N``."""
    return [_discount_value(cf, t, rate) for t, cf in enumerate(cashflows)]


def _compound_factor(rate: float, period: int, name: str) -> float:
    """Return ``(1 + rate)^period`` with log-space overflow/underflow guards."""
    if period == 0 or rate == 0.0:
        return 1.0
    log_val = float(period) * math.log1p(rate)
    if log_val >= 700.0:
        raise ValueError(
            f"{name} compounding overflow at period {period} for rate={rate}"
        )
    if log_val <= -700.0:
        return 0.0
    return (1.0 + rate) ** period


def _npv(cashflows: Sequence[float], rate: float) -> float:
    """Compute Net Present Value ``sum_{t=0}^N CF_t / (1 + rate)^t``."""
    return math.fsum(_discount_cashflows(cashflows, rate))


def _npv_scaled_for_root(cashflows: Sequence[float], rate: float) -> float:
    """Evaluate NPV with log-shift scaling so extreme rates/horizons never overflow.

    Preserves the exact sign and zeros of ``NPV(rate)`` on ``rate > -1.0``.
    """
    log_base = math.log1p(rate)
    nonzero_logs: list[tuple[float, float]] = []
    for t, cf in enumerate(cashflows):
        if cf != 0.0:
            nonzero_logs.append((math.log(abs(cf)) - t * log_base, cf))
    if not nonzero_logs:
        return 0.0

    max_log = max(entry[0] for entry in nonzero_logs)
    min_log = min(entry[0] for entry in nonzero_logs)
    if max_log < 600.0 and min_log > -600.0:
        return _npv(cashflows, rate)

    terms: list[float] = []
    for log_mag, cf in nonzero_logs:
        shifted = log_mag - max_log
        if shifted > -745.0:
            terms.append(math.copysign(math.exp(shifted), cf))
    return math.fsum(terms)


def _build_irr_scan_grid() -> tuple[float, ...]:
    """Build a dense multi-scale scan grid covering ``(-0.99, 10.0]``."""
    points: list[float] = [
        _IRR_MIN_EXCLUSIVE,
        -0.989999,
        -0.9899,
        -0.989,
        -0.985,
    ]
    # -0.98 to 0.0 in steps of 0.005 (196 steps)
    for k in range(-196, 1):
        points.append(k * 0.005)
    # 0.005 to 1.0 in steps of 0.005 (200 steps)
    for k in range(1, 201):
        points.append(k * 0.005)
    # 1.02 to 10.0 in steps of 0.02 (450 steps)
    for k in range(51, 501):
        points.append(k * 0.02)
    return tuple(points)


_IRR_SCAN_GRID: tuple[float, ...] = _build_irr_scan_grid()


def _solve_irr(cashflows: Sequence[float]) -> float | None:
    """Compute unique IRR on ``(-0.99, 10.0]`` via bracketed scanning and bisection.

    Returns ``None`` when all cashflows share a sign, when no real root exists in
    ``(-0.99, 10.0]``, or when multiple sign-change roots exist in that interval.
    """
    has_pos = any(cf > 0.0 for cf in cashflows)
    has_neg = any(cf < 0.0 for cf in cashflows)
    if not (has_pos and has_neg):
        return None

    grid = _IRR_SCAN_GRID
    values = [_npv_scaled_for_root(cashflows, r) for r in grid]

    brackets: list[tuple[float, float]] = []
    n_pts = len(grid)
    for idx in range(n_pts - 1):
        v_lo = values[idx]
        v_hi = values[idx + 1]
        if v_lo == 0.0:
            if grid[idx] > _IRR_MIN_EXCLUSIVE:
                brackets.append((grid[idx], grid[idx]))
        elif v_hi == 0.0:
            # Recorded when idx advances to idx + 1 (or at final endpoint).
            continue
        elif (v_lo > 0.0 and v_hi < 0.0) or (v_lo < 0.0 and v_hi > 0.0):
            brackets.append((grid[idx], grid[idx + 1]))

    if values[-1] == 0.0:
        brackets.append((grid[-1], grid[-1]))

    if len(brackets) != 1:
        return None

    lo, hi = brackets[0]
    if lo == hi:
        root = lo
    else:
        f_lo = _npv_scaled_for_root(cashflows, lo)
        root = 0.5 * (lo + hi)
        for _ in range(_IRR_MAX_BISECTION_ITERS):
            mid = 0.5 * (lo + hi)
            if mid == lo or mid == hi:
                root = mid
                break
            f_mid = _npv_scaled_for_root(cashflows, mid)
            if f_mid == 0.0:
                root = mid
                break
            if (f_lo > 0.0 and f_mid < 0.0) or (f_lo < 0.0 and f_mid > 0.0):
                hi = mid
            else:
                lo = mid
                f_lo = f_mid
            root = 0.5 * (lo + hi)
            if hi - lo <= 1e-15 * max(1.0, abs(root)):
                break
        # Pick the endpoint/midpoint with minimal |NPV| within the converged ULP bracket.
        candidates = (lo, root, hi)
        root = min(candidates, key=lambda r: abs(_npv_scaled_for_root(cashflows, r)))

    if not (_IRR_MIN_EXCLUSIVE < root <= _IRR_MAX_INCLUSIVE) or not math.isfinite(root):
        return None

    try:
        residual = abs(_npv(cashflows, root))
    except ValueError:
        return None

    scale = math.fsum(abs(cf) for cf in cashflows)
    tol = max(_IRR_RESIDUAL_ABS_TOL, _ABS_TOL * scale)
    if residual >= tol:
        return None

    return root


def _log_sum_exp(log_values: Sequence[float]) -> float:
    """Compute ``log(sum(exp(x)))`` via max-shifted ``math.fsum`` without overflow."""
    max_val = max(log_values)
    shifted_sum = math.fsum(
        math.exp(v - max_val) for v in log_values if v - max_val > -745.0
    )
    return max_val + math.log(shifted_sum)


def _compute_mirr(
    cashflows: Sequence[float],
    finance_rate: float,
    reinvestment_rate: float,
) -> float | None:
    """Compute Modified IRR in overflow-safe log space using ``math.fsum``."""
    n_periods = len(cashflows) - 1
    log_reinv = math.log1p(reinvestment_rate)
    log_fin = math.log1p(finance_rate)

    pos_logs = [
        math.log(cf) + float(n_periods - t) * log_reinv
        for t, cf in enumerate(cashflows)
        if cf > 0.0
    ]
    neg_logs = [
        math.log(-cf) - float(t) * log_fin for t, cf in enumerate(cashflows) if cf < 0.0
    ]
    if not pos_logs or not neg_logs:
        return None

    log_fv_pos = _log_sum_exp(pos_logs)
    log_pv_neg = _log_sum_exp(neg_logs)
    exponent = (log_fv_pos - log_pv_neg) / float(n_periods)
    if exponent >= 700.0:
        return None
    return math.expm1(exponent)


def _compute_payback(series: Sequence[float]) -> float | None:
    """Compute payback period in years with sub-year linear interpolation.

    Returns ``0.0`` when ``series[0] >= 0.0`` and ``None`` when cumulative
    cashflow never reaches ``>= 0.0``.
    """
    if series[0] >= 0.0:
        return 0.0

    prev_cum = series[0]
    for t in range(1, len(series)):
        curr_cum = math.fsum(series[: t + 1])
        if curr_cum >= 0.0:
            step = series[t]
            fraction = (-prev_cum) / step if step > 0.0 else 0.0
            fraction = max(0.0, min(1.0, fraction))
            return float(t - 1) + fraction
        prev_cum = curr_cum
    return None


def _build_project_cashflows(
    *,
    capex_eur: float,
    annual_revenue_eur: float,
    annual_opex_eur: float,
    lifetime_years: int,
    degradation_rate: float,
    escalation_rate: float,
    residual_value_eur: float,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Build project cashflows, operating CFADS, revenues, and OPEX series.

    Year 1 uses nominal ``annual_revenue_eur`` and ``annual_opex_eur``; subsequent
    years compound degradation ``(1 - degradation_rate)^(t - 1)`` on revenue and
    escalation ``(1 + escalation_rate)^(t - 1)`` on revenue and OPEX.
    ``residual_value_eur`` is added to project cashflow in the final year ``N``.
    """
    revenues: list[float] = []
    opex_series: list[float] = []
    operating_cfs: list[float] = []
    cashflows: list[float] = [-capex_eur]

    for year in range(1, lifetime_years + 1):
        deg_factor = _compound_factor(-degradation_rate, year - 1, "degradation_rate")
        esc_factor = _compound_factor(escalation_rate, year - 1, "escalation_rate")
        rev_y = annual_revenue_eur * deg_factor * esc_factor
        opex_y = annual_opex_eur * esc_factor
        if not (math.isfinite(rev_y) and math.isfinite(opex_y)):
            raise ValueError(
                f"Non-finite operating cashflow at year {year} for "
                f"escalation_rate={escalation_rate}"
            )
        op_cf_y = rev_y - opex_y
        revenues.append(rev_y)
        opex_series.append(opex_y)
        operating_cfs.append(op_cf_y)
        if year == lifetime_years:
            cashflows.append(math.fsum((op_cf_y, residual_value_eur)))
        else:
            cashflows.append(op_cf_y)

    return cashflows, operating_cfs, revenues, opex_series


def _compute_tornado_sensitivity(
    *,
    capex_eur: float,
    annual_revenue_eur: float,
    annual_opex_eur: float,
    lifetime_years: int,
    discount_rate: float,
    degradation_rate: float,
    escalation_rate: float,
    residual_value_eur: float,
    swing_pct: float,
) -> tuple[float, list[dict[str, Any]]]:
    """Compute one-at-a-time Tornado NPV sensitivity across the five core drivers."""
    swing = swing_pct / 100.0

    def _eval_npv(
        *,
        capex: float = capex_eur,
        revenue: float = annual_revenue_eur,
        opex: float = annual_opex_eur,
        rate: float = discount_rate,
        degradation: float = degradation_rate,
    ) -> float:
        cfs, _, _, _ = _build_project_cashflows(
            capex_eur=capex,
            annual_revenue_eur=revenue,
            annual_opex_eur=opex,
            lifetime_years=lifetime_years,
            degradation_rate=degradation,
            escalation_rate=escalation_rate,
            residual_value_eur=residual_value_eur,
        )
        return _npv(cfs, rate)

    base_npv = _eval_npv()

    if discount_rate >= 0.0:
        dr_low = discount_rate * (1.0 - swing)
        dr_high = discount_rate * (1.0 + swing)
    else:
        dr_low = min(discount_rate, max(-1.0 + 1e-9, discount_rate * (1.0 + swing)))
        dr_high = discount_rate * (1.0 - swing)

    driver_specs: dict[str, tuple[float, float, float]] = {
        "capex_eur": (
            capex_eur,
            capex_eur * (1.0 - swing),
            capex_eur * (1.0 + swing),
        ),
        "discount_rate": (discount_rate, dr_low, dr_high),
        "annual_revenue_eur": (
            annual_revenue_eur,
            annual_revenue_eur * (1.0 - swing),
            annual_revenue_eur * (1.0 + swing),
        ),
        "annual_opex_eur": (
            annual_opex_eur,
            annual_opex_eur * (1.0 - swing),
            annual_opex_eur * (1.0 + swing),
        ),
        "degradation_rate": (
            degradation_rate,
            degradation_rate * (1.0 - swing),
            max(degradation_rate, min(0.999999, degradation_rate * (1.0 + swing))),
        ),
    }

    tornado: list[dict[str, Any]] = []
    for driver in _TORNADO_DRIVERS:
        base_val, low_val, high_val = driver_specs[driver]
        if driver == "capex_eur":
            low_npv = _eval_npv(capex=low_val)
            high_npv = _eval_npv(capex=high_val)
        elif driver == "discount_rate":
            low_npv = _eval_npv(rate=low_val)
            high_npv = _eval_npv(rate=high_val)
        elif driver == "annual_revenue_eur":
            low_npv = _eval_npv(revenue=low_val)
            high_npv = _eval_npv(revenue=high_val)
        elif driver == "annual_opex_eur":
            low_npv = _eval_npv(opex=low_val)
            high_npv = _eval_npv(opex=high_val)
        else:  # degradation_rate
            low_npv = _eval_npv(degradation=low_val)
            high_npv = _eval_npv(degradation=high_val)

        tornado.append(
            {
                "driver": driver,
                "base_value": base_val,
                "low_value": low_val,
                "high_value": high_val,
                "base_npv": base_npv,
                "low_npv": low_npv,
                "high_npv": high_npv,
                "npv_swing_eur": abs(high_npv - low_npv),
            }
        )

    tornado.sort(key=lambda row: (-float(row["npv_swing_eur"]), str(row["driver"])))
    return base_npv, tornado


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def compute_project_valuation(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute core discounted cashflow valuation metrics for a project.

    Args:
        payload: Dictionary with:
            - ``cashflows_eur`` (Sequence[float]): Cashflows ``[CF_0, ..., CF_N]``
              in EUR starting at year 0 (length >= 2).
            - ``discount_rate`` (float): Annual discount rate (``> -1.0``).
            - ``finance_rate`` (float, optional): Borrowing rate for negative
              cashflows in MIRR (``> -1.0``, defaults to ``discount_rate``).
            - ``reinvestment_rate`` (float, optional): Reinvestment rate for
              positive cashflows in MIRR (``> -1.0``, defaults to ``discount_rate``).

    Returns:
        Dictionary containing ``npv_eur``, ``irr``, ``mirr``,
        ``simple_payback_years``, ``discounted_payback_years``,
        ``profitability_index``, ``benefit_cost_ratio``, present value breakdown,
        cumulative series, and reconciliation flag ``npv_reconciled``.
    """
    data = _require_mapping(payload)
    if "cashflows_eur" not in data:
        raise ValueError("cashflows_eur is required")
    if "discount_rate" not in data:
        raise ValueError("discount_rate is required")

    cashflows = _require_float_sequence(
        data["cashflows_eur"], "cashflows_eur", min_len=2
    )
    discount_rate = _require_finite_float(
        data["discount_rate"], "discount_rate", min_value=-1.0, min_inclusive=False
    )

    raw_finance = data.get("finance_rate")
    finance_rate = (
        discount_rate
        if raw_finance is None
        else _require_finite_float(
            raw_finance, "finance_rate", min_value=-1.0, min_inclusive=False
        )
    )
    raw_reinvest = data.get("reinvestment_rate")
    reinvestment_rate = (
        discount_rate
        if raw_reinvest is None
        else _require_finite_float(
            raw_reinvest, "reinvestment_rate", min_value=-1.0, min_inclusive=False
        )
    )

    discounted_cfs = _discount_cashflows(cashflows, discount_rate)
    npv_eur = math.fsum(discounted_cfs)

    pv_inflows_eur = math.fsum(dcf for dcf in discounted_cfs if dcf > 0.0)
    pv_outflows_eur = math.fsum(-dcf for dcf in discounted_cfs if dcf < 0.0)
    npv_scale = max(1.0, pv_inflows_eur, pv_outflows_eur)
    npv_reconciled = _scaled_isclose(
        npv_eur, pv_inflows_eur - pv_outflows_eur, npv_scale
    )

    irr = _solve_irr(cashflows)
    mirr = _compute_mirr(cashflows, finance_rate, reinvestment_rate)

    simple_payback_years = _compute_payback(cashflows)
    discounted_payback_years = _compute_payback(discounted_cfs)

    profitability_index: float | None = (
        pv_inflows_eur / pv_outflows_eur if pv_outflows_eur > 0.0 else None
    )
    benefit_cost_ratio: float | None = profitability_index

    cumulative_cashflows = [
        math.fsum(cashflows[: idx + 1]) for idx in range(len(cashflows))
    ]
    cumulative_discounted_cashflows = [
        math.fsum(discounted_cfs[: idx + 1]) for idx in range(len(discounted_cfs))
    ]

    return {
        "npv_eur": npv_eur,
        "irr": irr,
        "mirr": mirr,
        "simple_payback_years": simple_payback_years,
        "discounted_payback_years": discounted_payback_years,
        "profitability_index": profitability_index,
        "benefit_cost_ratio": benefit_cost_ratio,
        "pv_inflows_eur": pv_inflows_eur,
        "pv_outflows_eur": pv_outflows_eur,
        "discount_rate": discount_rate,
        "finance_rate": finance_rate,
        "reinvestment_rate": reinvestment_rate,
        "horizon_years": len(cashflows) - 1,
        "discounted_cashflows_eur": discounted_cfs,
        "cumulative_cashflows_eur": cumulative_cashflows,
        "cumulative_discounted_cashflows_eur": cumulative_discounted_cashflows,
        "npv_reconciled": npv_reconciled,
    }


def compute_debt_schedule_and_dscr(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute level-annuity debt amortization schedule, DSCR, and LLCR metrics.

    Args:
        payload: Dictionary with:
            - ``capex_eur`` (float): Total capital expenditure in EUR (``>= 0.0``).
            - ``debt_ratio`` (float): Debt share of CAPEX in ``[0.0, 1.0]``.
            - ``interest_rate`` (float): Annual nominal loan interest rate (``>= 0.0``).
            - ``tenor_years`` (int): Total loan tenor in years (``>= 1``).
            - ``cfads_eur`` (Sequence[float]): Cash Flow Available for Debt Service
              per operating year in EUR (length ``>= tenor_years``).
            - ``grace_years`` (int, optional): Initial interest-only years
              (``0 <= grace_years < tenor_years``, default ``0``).
            - ``min_dscr_covenant`` (float, optional): Minimum DSCR required for
              bankability (``> 0.0``, default ``1.20``).

    Returns:
        Dictionary with loan summary, exact amortization closure metrics
        (``ending_balance_eur``, ``principal_reconciled``), ``min_dscr``,
        ``avg_dscr``, ``llcr``, ``bankable`` (``True`` when ``loan_principal_eur == 0.0``
        as no debt covenant applies), and per-year ``schedule`` rows.
    """
    data = _require_mapping(payload)
    for key in ("capex_eur", "debt_ratio", "interest_rate", "tenor_years", "cfads_eur"):
        if key not in data:
            raise ValueError(f"{key} is required")

    capex_eur = _require_finite_float(data["capex_eur"], "capex_eur", min_value=0.0)
    debt_ratio = _require_finite_float(
        data["debt_ratio"], "debt_ratio", min_value=0.0, max_value=1.0
    )
    interest_rate = _require_finite_float(
        data["interest_rate"], "interest_rate", min_value=0.0
    )
    tenor_years = _require_int(data["tenor_years"], "tenor_years", min_value=1)
    cfads = _require_float_sequence(data["cfads_eur"], "cfads_eur", min_len=tenor_years)

    raw_grace = data.get("grace_years", 0)
    grace_years = _require_int(
        0 if raw_grace is None else raw_grace,
        "grace_years",
        min_value=0,
        max_value=tenor_years - 1,
    )
    raw_covenant = data.get("min_dscr_covenant", _DEFAULT_MIN_DSCR_COVENANT)
    min_dscr_covenant = _require_finite_float(
        _DEFAULT_MIN_DSCR_COVENANT if raw_covenant is None else raw_covenant,
        "min_dscr_covenant",
        min_value=0.0,
        min_inclusive=False,
    )

    loan_principal = capex_eur * debt_ratio
    equity_contribution = capex_eur - loan_principal
    amort_years = tenor_years - grace_years

    if loan_principal == 0.0:
        schedule = [
            {
                "year": year,
                "beginning_balance_eur": 0.0,
                "interest_eur": 0.0,
                "principal_eur": 0.0,
                "debt_service_eur": 0.0,
                "ending_balance_eur": 0.0,
                "cfads_eur": cfads[year - 1],
                "dscr": None,
            }
            for year in range(1, tenor_years + 1)
        ]
        return {
            "loan_principal_eur": 0.0,
            "equity_contribution_eur": equity_contribution,
            "debt_ratio": debt_ratio,
            "interest_rate": interest_rate,
            "tenor_years": tenor_years,
            "grace_years": grace_years,
            "amortization_years": amort_years,
            "annual_annuity_eur": 0.0,
            "total_interest_eur": 0.0,
            "total_principal_eur": 0.0,
            "total_debt_service_eur": 0.0,
            "ending_balance_eur": 0.0,
            "principal_reconciled": True,
            "min_dscr": None,
            "avg_dscr": None,
            "llcr": None,
            "min_dscr_covenant": min_dscr_covenant,
            "bankable": True,
            "schedule": schedule,
        }

    if interest_rate == 0.0:
        level_payment = loan_principal / float(amort_years)
    else:
        exponent = float(amort_years) * math.log1p(interest_rate)
        if exponent > 709.0:
            level_payment = loan_principal * interest_rate
        else:
            denom = -math.expm1(-exponent)
            if denom == 0.0:
                level_payment = loan_principal / float(amort_years)
            else:
                level_payment = (loan_principal * interest_rate) / denom
    if not math.isfinite(level_payment):
        raise ValueError(
            f"Non-finite annuity payment for interest_rate={interest_rate}, "
            f"amortization_years={amort_years}"
        )

    balance = loan_principal
    schedule = []
    interest_series: list[float] = []
    principal_series: list[float] = []
    debt_service_series: list[float] = []
    valid_dscrs: list[float] = []
    maturity_residual_ok = True

    for year in range(1, tenor_years + 1):
        beginning_balance = balance
        interest_eur = beginning_balance * interest_rate

        if year <= grace_years:
            principal_eur = 0.0
            debt_service_eur = interest_eur
            ending_balance = beginning_balance
        elif year == tenor_years:
            formula_principal = level_payment - interest_eur
            maturity_residual_ok = _scaled_isclose(
                beginning_balance, formula_principal, loan_principal
            )
            principal_eur = beginning_balance
            debt_service_eur = interest_eur + principal_eur
            ending_balance = 0.0
        else:
            debt_service_eur = level_payment
            principal_eur = debt_service_eur - interest_eur
            ending_balance = beginning_balance - principal_eur

        balance = ending_balance
        cfads_y = cfads[year - 1]
        dscr_y: float | None = (
            cfads_y / debt_service_eur if debt_service_eur > 0.0 else None
        )

        interest_series.append(interest_eur)
        principal_series.append(principal_eur)
        debt_service_series.append(debt_service_eur)
        if dscr_y is not None:
            valid_dscrs.append(dscr_y)

        schedule.append(
            {
                "year": year,
                "beginning_balance_eur": beginning_balance,
                "interest_eur": interest_eur,
                "principal_eur": principal_eur,
                "debt_service_eur": debt_service_eur,
                "ending_balance_eur": ending_balance,
                "cfads_eur": cfads_y,
                "dscr": dscr_y,
            }
        )

    total_interest = math.fsum(interest_series)
    total_principal = math.fsum(principal_series)
    total_debt_service = math.fsum(debt_service_series)
    reconcile_scale = max(1.0, loan_principal, total_debt_service)
    principal_reconciled = (
        maturity_residual_ok
        and balance == 0.0
        and _scaled_isclose(total_principal, loan_principal, reconcile_scale)
        and _scaled_isclose(
            total_debt_service,
            math.fsum((total_principal, total_interest)),
            reconcile_scale,
        )
    )

    min_dscr: float | None = min(valid_dscrs) if valid_dscrs else None
    avg_dscr: float | None = (
        math.fsum(valid_dscrs) / float(len(valid_dscrs)) if valid_dscrs else None
    )

    pv_cfads_tenor = math.fsum(
        _discount_cashflows([0.0, *cfads[:tenor_years]], interest_rate)
    )
    llcr = pv_cfads_tenor / loan_principal
    bankable = min_dscr is not None and min_dscr >= min_dscr_covenant

    return {
        "loan_principal_eur": loan_principal,
        "equity_contribution_eur": equity_contribution,
        "debt_ratio": debt_ratio,
        "interest_rate": interest_rate,
        "tenor_years": tenor_years,
        "grace_years": grace_years,
        "amortization_years": amort_years,
        "annual_annuity_eur": level_payment,
        "total_interest_eur": total_interest,
        "total_principal_eur": total_principal,
        "total_debt_service_eur": total_debt_service,
        "ending_balance_eur": balance,
        "principal_reconciled": principal_reconciled,
        "min_dscr": min_dscr,
        "avg_dscr": avg_dscr,
        "llcr": llcr,
        "min_dscr_covenant": min_dscr_covenant,
        "bankable": bankable,
        "schedule": schedule,
    }


def compute_lcoe_and_sensitivity(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute discounted LCOE (EUR/MWh) and one-at-a-time Tornado NPV sensitivity.

    Args:
        payload: Dictionary with:
            - ``capex_eur`` (float): Capital expenditure in EUR (``>= 0.0``).
            - ``annual_opex_eur`` (float): Year-1 annual OPEX in EUR (``>= 0.0``).
            - ``annual_energy_kwh`` (float): Year-1 energy output in kWh (``> 0.0``).
              Alternatively ``annual_energy_mwh`` (``> 0.0``) may be provided.
            - ``lifetime_years`` (int): Economic lifetime in years (``>= 1``).
            - ``discount_rate`` (float): Annual discount rate (``> -1.0``).
            - ``annual_revenue_eur`` (float, optional): Year-1 gross revenue in EUR
              used for Tornado NPV evaluation (defaults to ``0.0`` if omitted).
            - ``degradation_rate`` (float, optional): Annual energy/revenue
              degradation fraction in ``[0.0, 1.0)``, default ``0.0``.
            - ``escalation_rate`` (float, optional): Annual OPEX/revenue inflation
              rate (``> -1.0``), default ``0.0``.
            - ``residual_value_eur`` (float, optional): Terminal salvage value in
              EUR at year ``N``, default ``0.0``.
            - ``swing_pct`` (float, optional): Percentage perturbation for Tornado
              sensitivity in ``(0.0, 100.0)``, default ``20.0`` (i.e. +/-20%).

    Returns:
        Dictionary with ``lcoe_eur_per_mwh``, ``lcoe_eur_per_kwh``, discounted
        cost/energy components, ``base_npv_eur``, ``swing_pct``, and ``tornado``
        sorted strictly descending by ``abs(high_npv - low_npv)``.
    """
    data = _require_mapping(payload)
    for key in ("capex_eur", "annual_opex_eur", "lifetime_years", "discount_rate"):
        if key not in data:
            raise ValueError(f"{key} is required")

    capex_eur = _require_finite_float(data["capex_eur"], "capex_eur", min_value=0.0)
    annual_opex_eur = _require_finite_float(
        data["annual_opex_eur"], "annual_opex_eur", min_value=0.0
    )
    lifetime_years = _require_int(data["lifetime_years"], "lifetime_years", min_value=1)
    discount_rate = _require_finite_float(
        data["discount_rate"], "discount_rate", min_value=-1.0, min_inclusive=False
    )

    if "annual_energy_kwh" in data and data["annual_energy_kwh"] is not None:
        annual_energy_kwh = _require_finite_float(
            data["annual_energy_kwh"],
            "annual_energy_kwh",
            min_value=0.0,
            min_inclusive=False,
        )
    elif "annual_energy_mwh" in data and data["annual_energy_mwh"] is not None:
        annual_energy_kwh = (
            _require_finite_float(
                data["annual_energy_mwh"],
                "annual_energy_mwh",
                min_value=0.0,
                min_inclusive=False,
            )
            * 1000.0
        )
    else:
        raise ValueError("annual_energy_kwh (or annual_energy_mwh) is required")

    raw_revenue = data.get("annual_revenue_eur", 0.0)
    annual_revenue_eur = _require_finite_float(
        0.0 if raw_revenue is None else raw_revenue, "annual_revenue_eur"
    )
    raw_deg = data.get("degradation_rate", 0.0)
    degradation_rate = _require_finite_float(
        0.0 if raw_deg is None else raw_deg,
        "degradation_rate",
        min_value=0.0,
        max_value=1.0,
        max_inclusive=False,
    )
    raw_esc = data.get("escalation_rate", 0.0)
    escalation_rate = _require_finite_float(
        0.0 if raw_esc is None else raw_esc,
        "escalation_rate",
        min_value=-1.0,
        min_inclusive=False,
    )
    raw_residual = data.get("residual_value_eur", 0.0)
    residual_value_eur = _require_finite_float(
        0.0 if raw_residual is None else raw_residual, "residual_value_eur"
    )
    raw_swing = data.get("swing_pct", _DEFAULT_SWING_PCT)
    swing_pct = _require_finite_float(
        _DEFAULT_SWING_PCT if raw_swing is None else raw_swing,
        "swing_pct",
        min_value=0.0,
        min_inclusive=False,
        max_value=100.0,
        max_inclusive=False,
    )

    opex_series: list[float] = []
    energy_mwh_series: list[float] = []

    for year in range(1, lifetime_years + 1):
        esc_factor = _compound_factor(escalation_rate, year - 1, "escalation_rate")
        deg_factor = _compound_factor(-degradation_rate, year - 1, "degradation_rate")
        opex_y = annual_opex_eur * esc_factor
        if not math.isfinite(opex_y):
            raise ValueError(
                f"Non-finite OPEX at year {year} for escalation_rate={escalation_rate}"
            )
        opex_series.append(opex_y)
        energy_mwh_series.append((annual_energy_kwh * deg_factor) / 1000.0)

    pv_opex_terms = _discount_cashflows([0.0, *opex_series], discount_rate)[1:]
    pv_energy_mwh_terms = _discount_cashflows([0.0, *energy_mwh_series], discount_rate)[
        1:
    ]

    pv_opex_eur = math.fsum(pv_opex_terms)
    pv_residual_eur = _discount_value(residual_value_eur, lifetime_years, discount_rate)
    pv_total_cost_eur = math.fsum((capex_eur, pv_opex_eur, -pv_residual_eur))
    pv_energy_mwh = math.fsum(pv_energy_mwh_terms)
    total_undiscounted_energy_mwh = math.fsum(energy_mwh_series)

    if pv_energy_mwh <= 0.0 or not math.isfinite(pv_energy_mwh):
        raise ValueError(
            f"Discounted energy output underflowed to zero or non-finite ({pv_energy_mwh}) "
            f"for discount_rate={discount_rate} over lifetime_years={lifetime_years}"
        )

    lcoe_eur_per_mwh = pv_total_cost_eur / pv_energy_mwh
    if not math.isfinite(lcoe_eur_per_mwh):
        raise ValueError(
            f"Non-finite LCOE ({lcoe_eur_per_mwh}) for discount_rate={discount_rate}"
        )

    base_npv_eur, tornado = _compute_tornado_sensitivity(
        capex_eur=capex_eur,
        annual_revenue_eur=annual_revenue_eur,
        annual_opex_eur=annual_opex_eur,
        lifetime_years=lifetime_years,
        discount_rate=discount_rate,
        degradation_rate=degradation_rate,
        escalation_rate=escalation_rate,
        residual_value_eur=residual_value_eur,
        swing_pct=swing_pct,
    )

    return {
        "lcoe_eur_per_mwh": lcoe_eur_per_mwh,
        "lcoe_eur_per_kwh": lcoe_eur_per_mwh / 1000.0,
        "pv_total_cost_eur": pv_total_cost_eur,
        "pv_opex_eur": pv_opex_eur,
        "pv_residual_eur": pv_residual_eur,
        "pv_energy_mwh": pv_energy_mwh,
        "total_undiscounted_energy_mwh": total_undiscounted_energy_mwh,
        "base_npv_eur": base_npv_eur,
        "swing_pct": swing_pct,
        "tornado": tornado,
    }


def evaluate_project_finance(payload: dict[str, Any]) -> dict[str, Any]:
    """Unified techno-economic project finance orchestrator with reconciliation receipt.

    Builds multi-year project cashflows from either ``annual_revenue_eur`` or
    ``energy_savings_eur`` + ``faas_revenue_eur``, then runs valuation, optional
    debt/DSCR sizing, LCOE & Tornado sensitivity, and a reconciliation receipt.

    Note:
        Operating ``CFADS`` passed to debt/DSCR equals annual ``revenue - opex``
        (excluding terminal ``residual_value_eur`` so debt underwriting relies on
        recurring operating cashflows).
    """
    data = _require_mapping(payload)
    for key in ("capex_eur", "annual_opex_eur", "lifetime_years", "discount_rate"):
        if key not in data:
            raise ValueError(f"{key} is required")

    capex_eur = _require_finite_float(data["capex_eur"], "capex_eur", min_value=0.0)
    annual_opex_eur = _require_finite_float(
        data["annual_opex_eur"], "annual_opex_eur", min_value=0.0
    )
    lifetime_years = _require_int(data["lifetime_years"], "lifetime_years", min_value=1)
    discount_rate = _require_finite_float(
        data["discount_rate"], "discount_rate", min_value=-1.0, min_inclusive=False
    )

    has_total_rev = (
        "annual_revenue_eur" in data and data["annual_revenue_eur"] is not None
    )
    has_savings = (
        "energy_savings_eur" in data and data["energy_savings_eur"] is not None
    )
    has_faas = "faas_revenue_eur" in data and data["faas_revenue_eur"] is not None

    if has_total_rev and (has_savings or has_faas):
        raise ValueError(
            "Provide either annual_revenue_eur or energy_savings_eur/faas_revenue_eur, not both"
        )
    if has_total_rev:
        annual_revenue_eur = _require_finite_float(
            data["annual_revenue_eur"], "annual_revenue_eur"
        )
        energy_savings_eur: float | None = None
        faas_revenue_eur: float | None = None
    elif has_savings or has_faas:
        energy_savings_eur = (
            _require_finite_float(data["energy_savings_eur"], "energy_savings_eur")
            if has_savings
            else 0.0
        )
        faas_revenue_eur = (
            _require_finite_float(data["faas_revenue_eur"], "faas_revenue_eur")
            if has_faas
            else 0.0
        )
        annual_revenue_eur = math.fsum((energy_savings_eur, faas_revenue_eur))
    else:
        raise ValueError(
            "Must provide annual_revenue_eur or energy_savings_eur/faas_revenue_eur"
        )

    raw_deg = data.get("degradation_rate", 0.0)
    degradation_rate = _require_finite_float(
        0.0 if raw_deg is None else raw_deg,
        "degradation_rate",
        min_value=0.0,
        max_value=1.0,
        max_inclusive=False,
    )
    raw_esc = data.get("escalation_rate", 0.0)
    escalation_rate = _require_finite_float(
        0.0 if raw_esc is None else raw_esc,
        "escalation_rate",
        min_value=-1.0,
        min_inclusive=False,
    )
    raw_residual = data.get("residual_value_eur", 0.0)
    residual_value_eur = _require_finite_float(
        0.0 if raw_residual is None else raw_residual, "residual_value_eur"
    )
    raw_swing = data.get("swing_pct", _DEFAULT_SWING_PCT)
    swing_pct = _require_finite_float(
        _DEFAULT_SWING_PCT if raw_swing is None else raw_swing,
        "swing_pct",
        min_value=0.0,
        min_inclusive=False,
        max_value=100.0,
        max_inclusive=False,
    )

    cashflows, operating_cfs, annual_revenues, annual_opex_series = (
        _build_project_cashflows(
            capex_eur=capex_eur,
            annual_revenue_eur=annual_revenue_eur,
            annual_opex_eur=annual_opex_eur,
            lifetime_years=lifetime_years,
            degradation_rate=degradation_rate,
            escalation_rate=escalation_rate,
            residual_value_eur=residual_value_eur,
        )
    )

    valuation = compute_project_valuation(
        {
            "cashflows_eur": cashflows,
            "discount_rate": discount_rate,
            "finance_rate": data.get("finance_rate"),
            "reinvestment_rate": data.get("reinvestment_rate"),
        }
    )

    debt: dict[str, Any] | None = None
    if "debt_ratio" in data and data["debt_ratio"] is not None:
        debt_ratio_val = _require_finite_float(
            data["debt_ratio"], "debt_ratio", min_value=0.0, max_value=1.0
        )
        raw_interest = data.get("interest_rate")
        if raw_interest is None:
            if debt_ratio_val == 0.0:
                interest_rate_val = 0.0
            else:
                raise ValueError("interest_rate is required when debt_ratio > 0")
        else:
            interest_rate_val = _require_finite_float(
                raw_interest, "interest_rate", min_value=0.0
            )
        raw_tenor = data.get("tenor_years")
        tenor_years_val = (
            lifetime_years
            if raw_tenor is None
            else _require_int(
                raw_tenor, "tenor_years", min_value=1, max_value=lifetime_years
            )
        )
        debt = compute_debt_schedule_and_dscr(
            {
                "capex_eur": capex_eur,
                "debt_ratio": debt_ratio_val,
                "interest_rate": interest_rate_val,
                "tenor_years": tenor_years_val,
                "cfads_eur": operating_cfs[:tenor_years_val],
                "grace_years": data.get("grace_years", 0),
                "min_dscr_covenant": data.get(
                    "min_dscr_covenant", _DEFAULT_MIN_DSCR_COVENANT
                ),
            }
        )

    annual_energy_kwh: float | None = None
    if "annual_energy_kwh" in data and data["annual_energy_kwh"] is not None:
        annual_energy_kwh = _require_finite_float(
            data["annual_energy_kwh"],
            "annual_energy_kwh",
            min_value=0.0,
            min_inclusive=False,
        )
    elif "annual_energy_mwh" in data and data["annual_energy_mwh"] is not None:
        annual_energy_kwh = (
            _require_finite_float(
                data["annual_energy_mwh"],
                "annual_energy_mwh",
                min_value=0.0,
                min_inclusive=False,
            )
            * 1000.0
        )

    lcoe_and_sensitivity: dict[str, Any]
    if annual_energy_kwh is not None:
        lcoe_and_sensitivity = compute_lcoe_and_sensitivity(
            {
                "capex_eur": capex_eur,
                "annual_opex_eur": annual_opex_eur,
                "annual_energy_kwh": annual_energy_kwh,
                "annual_revenue_eur": annual_revenue_eur,
                "lifetime_years": lifetime_years,
                "discount_rate": discount_rate,
                "degradation_rate": degradation_rate,
                "escalation_rate": escalation_rate,
                "residual_value_eur": residual_value_eur,
                "swing_pct": swing_pct,
            }
        )
    else:
        base_npv_eur, tornado = _compute_tornado_sensitivity(
            capex_eur=capex_eur,
            annual_revenue_eur=annual_revenue_eur,
            annual_opex_eur=annual_opex_eur,
            lifetime_years=lifetime_years,
            discount_rate=discount_rate,
            degradation_rate=degradation_rate,
            escalation_rate=escalation_rate,
            residual_value_eur=residual_value_eur,
            swing_pct=swing_pct,
        )
        lcoe_and_sensitivity = {
            "lcoe_eur_per_mwh": None,
            "lcoe_eur_per_kwh": None,
            "pv_total_cost_eur": None,
            "pv_opex_eur": None,
            "pv_residual_eur": None,
            "pv_energy_mwh": None,
            "total_undiscounted_energy_mwh": None,
            "base_npv_eur": base_npv_eur,
            "swing_pct": swing_pct,
            "tornado": tornado,
        }

    total_revenue_eur = math.fsum(annual_revenues)
    total_opex_eur = math.fsum(annual_opex_series)
    cashflow_sum_eur = math.fsum(cashflows)
    expected_net_cashflow_eur = math.fsum(
        (-capex_eur, total_revenue_eur, -total_opex_eur, residual_value_eur)
    )
    cf_scale = max(
        1.0,
        capex_eur,
        abs(total_revenue_eur),
        abs(total_opex_eur),
        abs(residual_value_eur),
    )
    cashflow_reconciled = _scaled_isclose(
        cashflow_sum_eur, expected_net_cashflow_eur, cf_scale
    )

    val_npv = float(valuation["npv_eur"])
    sens_npv = float(lcoe_and_sensitivity["base_npv_eur"])
    npv_valuation_vs_sensitivity_reconciled = _scaled_isclose(
        val_npv, sens_npv, max(1.0, abs(val_npv), abs(sens_npv), cf_scale)
    )

    irr_val = valuation["irr"]
    irr_residual_eur: float | None = (
        abs(_npv(cashflows, float(irr_val))) if irr_val is not None else None
    )
    irr_tol = max(
        _IRR_RESIDUAL_ABS_TOL,
        _ABS_TOL * math.fsum(abs(cf) for cf in cashflows),
    )
    irr_reconciled = irr_residual_eur is None or irr_residual_eur < irr_tol
    debt_principal_reconciled = (
        bool(debt["principal_reconciled"]) if debt is not None else True
    )
    npv_pv_identity_reconciled = bool(valuation["npv_reconciled"])

    reconciliation = {
        "cashflow_sum_eur": cashflow_sum_eur,
        "expected_net_cashflow_eur": expected_net_cashflow_eur,
        "cashflow_reconciled": cashflow_reconciled,
        "npv_pv_identity_reconciled": npv_pv_identity_reconciled,
        "npv_valuation_vs_sensitivity_reconciled": npv_valuation_vs_sensitivity_reconciled,
        "irr_residual_eur": irr_residual_eur,
        "irr_reconciled": irr_reconciled,
        "debt_principal_reconciled": debt_principal_reconciled,
        "all_checks_passed": (
            cashflow_reconciled
            and npv_pv_identity_reconciled
            and npv_valuation_vs_sensitivity_reconciled
            and irr_reconciled
            and debt_principal_reconciled
        ),
    }

    return {
        "inputs": {
            "capex_eur": capex_eur,
            "annual_revenue_eur": annual_revenue_eur,
            "energy_savings_eur": energy_savings_eur,
            "faas_revenue_eur": faas_revenue_eur,
            "annual_opex_eur": annual_opex_eur,
            "lifetime_years": lifetime_years,
            "discount_rate": discount_rate,
            "degradation_rate": degradation_rate,
            "escalation_rate": escalation_rate,
            "residual_value_eur": residual_value_eur,
            "annual_energy_kwh": annual_energy_kwh,
        },
        "cashflows_eur": cashflows,
        "operating_cashflows_eur": operating_cfs,
        "annual_revenues_eur": annual_revenues,
        "annual_opex_series_eur": annual_opex_series,
        "valuation": valuation,
        "debt": debt,
        "lcoe_and_sensitivity": lcoe_and_sensitivity,
        "reconciliation": reconciliation,
    }
