"""European capacity peak-tariff (BE VREG, SE Effektavgift, NL kWmax/Saldering) and dynamic ToU billing engine.

Pure, deterministic Python stdlib calculation module implementing:
1. Belgium / Flanders VREG Capaciteitstarief (``compute_be_vreg_capacity_tariff``):
   Monthly peak demand billing with statutory 2.5 kW floor, 12-month rolling
   average billing peak, and annual/pro-rated capacity charge.
2. Sweden Effektavgift (``compute_se_effektavgift_tariff``):
   Sub-hourly to hourly demand aggregation, optional nighttime/off-peak
   weighting factor (e.g. 0.5x during 22:00-06:00), monthly top-K distinct
   peak hours selection (with optional distinct-days rule), and monthly/total
   capacity charges.
3. Netherlands ACM/Netbeheer kWmax & Salderingsregeling
   (``compute_nl_kwmax_and_saldering``):
   Contracted capacity fee, overshoot penalty above contracted kW, configurable
   net-metering phase-out (``saldering_ratio`` in [0.0, 1.0]), feed-in credit,
   and feed-in fee (``terugleverkosten``).
4. Dynamic Spot / ToU Energy Bill (``compute_dynamic_energy_bill``):
   Exact bill decomposition across scalar or dynamic price series with VAT and
   magnitude-scaled reconciliation receipts.
5. Baseline-vs-Controlled Orchestrator
   (``compare_tariff_baseline_vs_controlled``):
   Unified NL/BE/SE comparison of baseline vs flexible/BESS-controlled profiles
   returning component bills, peak-demand reduction, capacity-charge savings,
   energy-arbitrage savings, total net savings, and reconciliation receipts.

All functions are side-effect free: Python stdlib only (no DB, ORM, FastAPI,
Pydantic, numpy, or I/O imports). Summations use ``math.fsum`` and financial
reconciliation checks use magnitude-scaled ``math.isclose``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Literal

CountryCode = Literal["NL", "BE", "SE"]
OvershootMode = Literal["annual", "monthly"]
TerugleverkostenBasis = Literal["total_export", "unnetted_export"]

_VALID_COUNTRIES: frozenset[str] = frozenset({"NL", "BE", "SE"})
_VALID_OVERSHOOT_MODES: frozenset[str] = frozenset({"annual", "monthly"})
_VALID_TERUGLEVER_BASES: frozenset[str] = frozenset({"total_export", "unnetted_export"})

_STANDARD_MONTH_DAYS: tuple[int, ...] = (
    31,
    28,
    31,
    30,
    31,
    30,
    31,
    31,
    30,
    31,
    30,
    31,
)
_CUMULATIVE_MONTH_DAYS: tuple[int, ...] = (
    31,
    59,
    90,
    120,
    151,
    181,
    212,
    243,
    273,
    304,
    334,
    365,
)
_LEAP_MONTH_DAYS: tuple[int, ...] = (
    31,
    29,
    31,
    30,
    31,
    30,
    31,
    31,
    30,
    31,
    30,
    31,
)
_LEAP_CUMULATIVE_MONTH_DAYS: tuple[int, ...] = (
    31,
    60,
    91,
    121,
    152,
    182,
    213,
    244,
    274,
    305,
    335,
    366,
)
_DAYS_PER_YEAR: int = 365
_LEAP_DAYS_PER_YEAR: int = 366
_HOURS_PER_DAY: float = 24.0
_HOURS_PER_YEAR: float = 8760.0
_MONTHS_PER_YEAR: int = 12
_QUARTER_HOUR: float = 0.25
_QUARTER_HOUR_YEAR_STEPS: frozenset[int] = frozenset({35040, 35136})

_REL_TOL: float = 1e-9
_ABS_TOL: float = 1e-12

# Module-level fallback defaults by country (EUR, kW, kWh)
_DEFAULT_BE_MIN_BILLING_PEAK_KW: float = 2.5
_DEFAULT_BE_CAPACITY_RATE_EUR_PER_KW_YEAR: float = 41.0
_DEFAULT_BE_IMPORT_PRICE_EUR_PER_KWH: float = 0.28
_DEFAULT_BE_EXPORT_PRICE_EUR_PER_KWH: float = 0.05
_DEFAULT_BE_ENERGY_TAX_EUR_PER_KWH: float = 0.02
_DEFAULT_BE_FIXED_DAILY_FEE_EUR: float = 0.25
_DEFAULT_BE_VAT_RATE: float = 0.06

_DEFAULT_SE_TOP_K: int = 3
_DEFAULT_SE_CAPACITY_RATE_EUR_PER_KW_MONTH: float = 7.0
_DEFAULT_SE_OFF_PEAK_WEIGHT: float = 1.0
_DEFAULT_SE_PRESET_OFF_PEAK_WEIGHT: float = 0.5
_DEFAULT_SE_OFF_PEAK_HOURS: tuple[int, ...] = (22, 23, 0, 1, 2, 3, 4, 5)
_DEFAULT_SE_IMPORT_PRICE_EUR_PER_KWH: float = 0.14
_DEFAULT_SE_EXPORT_PRICE_EUR_PER_KWH: float = 0.06
_DEFAULT_SE_ENERGY_TAX_EUR_PER_KWH: float = 0.045
_DEFAULT_SE_FIXED_DAILY_FEE_EUR: float = 0.60
_DEFAULT_SE_VAT_RATE: float = 0.25

_DEFAULT_NL_CONTRACTED_KW: float = 10.0
_DEFAULT_NL_CAPACITY_RATE_EUR_PER_KW_YEAR: float = 38.0
_DEFAULT_NL_OVERSHOOT_RATE_EUR_PER_KW: float = 25.0
_DEFAULT_NL_SALDERING_RATIO: float = 1.0
_DEFAULT_NL_FEED_IN_EUR_PER_KWH: float = 0.08
_DEFAULT_NL_TERUGLEVERKOSTEN_EUR_PER_KWH: float = 0.0
_DEFAULT_NL_IMPORT_PRICE_EUR_PER_KWH: float = 0.25
_DEFAULT_NL_ENERGY_TAX_EUR_PER_KWH: float = 0.1316
_DEFAULT_NL_FIXED_DAILY_FEE_EUR: float = 0.80
_DEFAULT_NL_VAT_RATE: float = 0.21


# ---------------------------------------------------------------------------
# Numerical & validation helpers
# ---------------------------------------------------------------------------


def _isclose_scaled(a: float, b: float, scale: float = 1.0) -> bool:
    """Compare two finite floats using relative tolerance and magnitude-scaled abs_tol."""
    eff_scale = max(1.0, abs(scale), abs(a), abs(b))
    return math.isclose(a, b, rel_tol=_REL_TOL, abs_tol=_ABS_TOL * eff_scale)


def _validate_payload_dict(payload: Any) -> dict[str, Any]:
    """Ensure the top-level payload is a dict."""
    if not isinstance(payload, dict):
        raise ValueError(f"payload must be a dict, got {type(payload).__name__}")
    return payload


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    allow_negative: bool = False,
    strictly_positive: bool = False,
) -> float:
    """Validate a scalar number as a finite float, rejecting bool/NaN/Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {result}")
    if not allow_negative and result < 0.0:
        raise ValueError(f"{name} must be non-negative, got {result}")
    return result


def _validate_non_bool_int(
    value: Any,
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """Validate an integer parameter, explicitly rejecting booleans and floats."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}, got {value}")
    return value


def _validate_bool(value: Any, name: str) -> bool:
    """Validate a strict boolean parameter."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _validate_float_series(
    value: Any,
    name: str,
    *,
    allow_negative: bool = False,
    expected_length: int | None = None,
) -> list[float]:
    """Validate a non-empty sequence of finite floats, rejecting bool/NaN/Inf."""
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and len(value) != expected_length:
        raise ValueError(f"{name} must have length {expected_length}, got {len(value)}")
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
    length: int,
    *,
    allow_negative: bool = True,
) -> list[float]:
    """Validate either a scalar finite float or a float sequence of length ``length``."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number or sequence, got bool")
    if isinstance(value, (int, float)):
        scalar = _validate_finite_float(value, name, allow_negative=allow_negative)
        return [scalar] * length
    return _validate_float_series(
        value,
        name,
        allow_negative=allow_negative,
        expected_length=length,
    )


def _validate_int_series(
    value: Any,
    name: str,
    *,
    expected_length: int | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
) -> list[int]:
    """Validate a non-empty sequence of non-bool integers within optional bounds."""
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of integers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and len(value) != expected_length:
        raise ValueError(f"{name} must have length {expected_length}, got {len(value)}")
    out: list[int] = []
    for idx, item in enumerate(value):
        out.append(
            _validate_non_bool_int(
                item,
                f"{name}[{idx}]",
                minimum=minimum,
                maximum=maximum,
            )
        )
    return out


def _day_of_year_to_month(day_index: int, *, leap_year: bool = False) -> int:
    """Map a 0-based day-of-year to calendar month 1..12."""
    days_per_year = _LEAP_DAYS_PER_YEAR if leap_year else _DAYS_PER_YEAR
    cumulative_days = (
        _LEAP_CUMULATIVE_MONTH_DAYS if leap_year else _CUMULATIVE_MONTH_DAYS
    )
    d = day_index % days_per_year
    for month_idx, upper_bound in enumerate(cumulative_days, start=1):
        if d < upper_bound:
            return month_idx
    return _MONTHS_PER_YEAR  # pragma: no cover


def _resolve_month_indices(
    n_steps: int,
    dt_hours: float,
    month_indices: Any = None,
) -> list[int]:
    """Validate explicit ``month_indices`` (1..12) or derive from calendar days.

    Uses 366-day leap-year month counts when the horizon covers exactly 366
    calendar days (e.g. 8,784h or 35,136 15-min steps), preventing Dec 31 from
    wrapping into January.
    """
    if month_indices is not None:
        return _validate_int_series(
            month_indices,
            "month_indices",
            expected_length=n_steps,
            minimum=1,
            maximum=12,
        )

    steps_per_day_float = _HOURS_PER_DAY / dt_hours
    steps_per_day = round(steps_per_day_float)
    if steps_per_day >= 1 and math.isclose(
        steps_per_day * dt_hours,
        _HOURS_PER_DAY,
        rel_tol=_REL_TOL,
        abs_tol=_ABS_TOL,
    ):
        day_indices = [i // steps_per_day for i in range(n_steps)]
    else:
        day_indices = [
            int(math.floor((i * dt_hours + _ABS_TOL) / _HOURS_PER_DAY))
            for i in range(n_steps)
        ]

    total_days = day_indices[-1] + 1
    is_leap_year = total_days == _LEAP_DAYS_PER_YEAR
    return [_day_of_year_to_month(d, leap_year=is_leap_year) for d in day_indices]


def _group_contiguous_month_peaks(
    months: Sequence[int],
    values: Sequence[float],
) -> list[tuple[int, float]]:
    """Group peak values chronologically by contiguous calendar-month runs.

    Starts a new billing period whenever ``m != prev_m``, avoiding month-number
    collisions across multi-year horizons while preserving exact 1..12 month
    behavior.
    """
    periods: list[tuple[int, float]] = []
    prev_m: int | None = None
    for m, val in zip(months, values, strict=True):
        if m != prev_m:
            periods.append((m, val))
            prev_m = m
        elif val > periods[-1][1]:
            periods[-1] = (m, val)
    return periods


def _extract_import_series(payload: dict[str, Any]) -> list[float]:
    """Extract non-negative import power series (kW) from ``import_kw`` or ``net_import_kw``."""
    if "import_kw" in payload and payload["import_kw"] is not None:
        return _validate_float_series(
            payload["import_kw"],
            "import_kw",
            allow_negative=False,
        )
    if "net_import_kw" in payload and payload["net_import_kw"] is not None:
        net = _validate_float_series(
            payload["net_import_kw"],
            "net_import_kw",
            allow_negative=True,
        )
        return [max(0.0, p) for p in net]
    raise ValueError("payload must include 'import_kw' or 'net_import_kw'")


def _extract_import_export_series(
    payload: dict[str, Any],
) -> tuple[list[float], list[float]]:
    """Extract aligned non-negative ``(import_kw, export_kw)`` series from payload."""
    if "net_import_kw" in payload and payload["net_import_kw"] is not None:
        net = _validate_float_series(
            payload["net_import_kw"],
            "net_import_kw",
            allow_negative=True,
        )
        import_kw = [max(0.0, p) for p in net]
        export_kw = [max(0.0, -p) for p in net]
        return import_kw, export_kw

    if "import_kw" in payload and payload["import_kw"] is not None:
        import_kw = _validate_float_series(
            payload["import_kw"],
            "import_kw",
            allow_negative=False,
        )
        if "export_kw" in payload and payload["export_kw"] is not None:
            export_kw = _validate_float_series(
                payload["export_kw"],
                "export_kw",
                allow_negative=False,
                expected_length=len(import_kw),
            )
        else:
            export_kw = [0.0] * len(import_kw)
        return import_kw, export_kw

    raise ValueError("payload must include 'net_import_kw' or 'import_kw'")


def _build_bill_summary(
    *,
    total_import_kwh: float,
    total_export_kwh: float,
    peak_import_kw: float,
    peak_export_kw: float,
    days_covered: float,
    energy_cost_eur: float,
    capacity_peak_cost_eur: float,
    fixed_cost_eur: float,
    tax_levy_eur: float,
    export_revenue_eur: float,
    vat_rate: float,
) -> dict[str, Any]:
    """Assemble and reconcile a standardized dynamic energy bill dictionary."""
    subtotal_eur = math.fsum(
        [
            energy_cost_eur,
            capacity_peak_cost_eur,
            fixed_cost_eur,
            tax_levy_eur,
            -export_revenue_eur,
        ]
    )
    vat_eur = subtotal_eur * vat_rate
    total_bill_eur = subtotal_eur * (1.0 + vat_rate)

    component_scale = math.fsum(
        [
            abs(energy_cost_eur),
            abs(capacity_peak_cost_eur),
            abs(fixed_cost_eur),
            abs(tax_levy_eur),
            abs(export_revenue_eur),
        ]
    )
    recomputed_subtotal = (
        energy_cost_eur
        + capacity_peak_cost_eur
        + fixed_cost_eur
        + tax_levy_eur
        - export_revenue_eur
    )
    subtotal_residual_eur = recomputed_subtotal - subtotal_eur
    subtotal_reconciled = _isclose_scaled(
        recomputed_subtotal,
        subtotal_eur,
        scale=component_scale,
    )

    total_scale = max(abs(subtotal_eur), abs(total_bill_eur), component_scale)
    total_from_vat = subtotal_eur + vat_eur
    total_residual_eur = total_from_vat - total_bill_eur
    total_reconciled = _isclose_scaled(
        total_from_vat,
        total_bill_eur,
        scale=total_scale,
    ) and _isclose_scaled(
        subtotal_eur * (1.0 + vat_rate),
        total_bill_eur,
        scale=total_scale,
    )
    all_reconciled = subtotal_reconciled and total_reconciled

    effective_rate = (
        total_bill_eur / total_import_kwh if total_import_kwh > 0.0 else 0.0
    )

    return {
        "total_import_kwh": total_import_kwh,
        "total_export_kwh": total_export_kwh,
        "net_import_kwh": total_import_kwh - total_export_kwh,
        "peak_import_kw": peak_import_kw,
        "peak_export_kw": peak_export_kw,
        "days_covered": days_covered,
        "energy_cost_eur": energy_cost_eur,
        "capacity_peak_cost_eur": capacity_peak_cost_eur,
        "fixed_cost_eur": fixed_cost_eur,
        "tax_levy_eur": tax_levy_eur,
        "export_revenue_eur": export_revenue_eur,
        "subtotal_eur": subtotal_eur,
        "vat_rate": vat_rate,
        "vat_eur": vat_eur,
        "total_bill_eur": total_bill_eur,
        "effective_import_rate_eur_per_kwh": effective_rate,
        "reconciliation": {
            "subtotal_reconciled": subtotal_reconciled,
            "total_reconciled": total_reconciled,
            "all_reconciled": all_reconciled,
            "subtotal_residual_eur": subtotal_residual_eur,
            "total_residual_eur": total_residual_eur,
        },
    }


# ---------------------------------------------------------------------------
# 1. Belgium / Flanders VREG Capaciteitstarief
# ---------------------------------------------------------------------------


def compute_be_vreg_capacity_tariff(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute Flanders VREG Capaciteitstarief with 2.5 kW monthly floor.

    Args:
        payload: Dictionary containing:
            - ``import_kw`` (Sequence[float], kW >= 0) or ``net_import_kw``
              (Sequence[float], signed kW; positive = import).
            - ``dt_hours`` (float, optional, default ``0.25`` if length == 35040
              else ``1.0``): Timestep duration in hours.
            - ``month_indices`` (Sequence[int], optional): 1..12 month index per
              step. If omitted, derived from standard non-leap calendar day counts
              ``[31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]``.
            - ``min_billing_peak_kw`` (float, optional, default ``2.5``):
              Statutory VREG minimum monthly billing peak in kW.
            - ``capacity_rate_eur_per_kw_year`` (float, optional, default ``41.0``):
              Annual capacity tariff rate in EUR/kW/year.

    Returns:
        Dictionary with monthly peak breakdown, floor application counts,
        12-month rolling average billing peak (kW), annual/pro-rated capacity
        cost (EUR), and reconciliation status.
    """
    data = _validate_payload_dict(payload)
    import_series = _extract_import_series(data)
    n_steps = len(import_series)

    default_dt = _QUARTER_HOUR if n_steps in _QUARTER_HOUR_YEAR_STEPS else 1.0
    dt_hours = _validate_finite_float(
        data.get("dt_hours", default_dt),
        "dt_hours",
        strictly_positive=True,
    )
    min_billing_peak_kw = _validate_finite_float(
        data.get("min_billing_peak_kw", _DEFAULT_BE_MIN_BILLING_PEAK_KW),
        "min_billing_peak_kw",
        allow_negative=False,
    )
    capacity_rate = _validate_finite_float(
        data.get(
            "capacity_rate_eur_per_kw_year",
            _DEFAULT_BE_CAPACITY_RATE_EUR_PER_KW_YEAR,
        ),
        "capacity_rate_eur_per_kw_year",
        allow_negative=False,
    )

    months = _resolve_month_indices(n_steps, dt_hours, data.get("month_indices"))

    # If sub-15-min data is provided, aggregate into 15-min average power blocks per VREG rules.
    if dt_hours < _QUARTER_HOUR:
        steps_per_quarter = round(_QUARTER_HOUR / dt_hours)
        if steps_per_quarter < 2 or not math.isclose(
            steps_per_quarter * dt_hours,
            _QUARTER_HOUR,
            rel_tol=_REL_TOL,
            abs_tol=_ABS_TOL,
        ):
            raise ValueError(
                f"Sub-15-min dt_hours ({dt_hours}) must evenly divide 0.25 hours"
            )
        if n_steps % steps_per_quarter != 0:
            raise ValueError(
                f"series length ({n_steps}) must be a multiple of "
                f"steps_per_quarter ({steps_per_quarter})"
            )
        agg_import: list[float] = []
        agg_months: list[int] = []
        for start in range(0, n_steps, steps_per_quarter):
            chunk = import_series[start : start + steps_per_quarter]
            agg_import.append(math.fsum(chunk) / steps_per_quarter)
            agg_months.append(months[start])
        import_series = agg_import
        months = agg_months

    # Group chronologically by contiguous calendar-month runs.
    period_peaks = _group_contiguous_month_peaks(months, import_series)

    months_covered = len(period_peaks)
    monthly_rate = capacity_rate / _MONTHS_PER_YEAR

    actual_peaks: list[float] = []
    billed_peaks: list[float] = []
    monthly_costs: list[float] = []
    monthly_breakdown: list[dict[str, Any]] = []
    floor_binding_months = 0

    for idx, (m, actual_peak) in enumerate(period_peaks):
        billed_peak = max(actual_peak, min_billing_peak_kw)
        floor_applied = actual_peak < min_billing_peak_kw
        if floor_applied:
            floor_binding_months += 1

        actual_peaks.append(actual_peak)
        billed_peaks.append(billed_peak)

        window_start = max(0, idx + 1 - _MONTHS_PER_YEAR)
        window = billed_peaks[window_start : idx + 1]
        rolling_avg_peak = math.fsum(window) / len(window)
        month_cost = billed_peak * monthly_rate
        monthly_costs.append(month_cost)

        monthly_breakdown.append(
            {
                "month": m,
                "actual_peak_kw": actual_peak,
                "billed_peak_kw": billed_peak,
                "floor_applied": floor_applied,
                "rolling_12m_avg_peak_kw": rolling_avg_peak,
                "monthly_cost_eur": month_cost,
            }
        )

    billed_peak_kw = math.fsum(billed_peaks) / months_covered
    mean_actual_peak_kw = math.fsum(actual_peaks) / months_covered
    max_actual_peak_kw = max(actual_peaks)

    annualized_capacity_cost_eur = billed_peak_kw * capacity_rate
    proration_factor = months_covered / _MONTHS_PER_YEAR
    annual_capacity_cost_eur = annualized_capacity_cost_eur * proration_factor
    sum_monthly_costs_eur = math.fsum(monthly_costs)

    cost_scale = max(annual_capacity_cost_eur, sum_monthly_costs_eur, 1.0)
    reconciled = _isclose_scaled(
        sum_monthly_costs_eur,
        annual_capacity_cost_eur,
        scale=cost_scale,
    )

    return {
        "country": "BE",
        "tariff_type": "vreg_capaciteitstarief",
        "months_covered": months_covered,
        "proration_factor": proration_factor,
        "min_billing_peak_kw": min_billing_peak_kw,
        "capacity_rate_eur_per_kw_year": capacity_rate,
        "max_actual_peak_kw": max_actual_peak_kw,
        "mean_actual_peak_kw": mean_actual_peak_kw,
        "billed_peak_kw": billed_peak_kw,
        "floor_binding_months": floor_binding_months,
        "annualized_capacity_cost_eur": annualized_capacity_cost_eur,
        "annual_capacity_cost_eur": annual_capacity_cost_eur,
        "capacity_cost_eur": annual_capacity_cost_eur,
        "monthly_costs_eur": monthly_costs,
        "monthly_breakdown": monthly_breakdown,
        "reconciled": reconciled,
    }


# ---------------------------------------------------------------------------
# 2. Sweden Effektavgift (Top-K Peak Hours)
# ---------------------------------------------------------------------------


def compute_se_effektavgift_tariff(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute Swedish Effektavgift capacity tariff using monthly top-K peak hours.

    Args:
        payload: Dictionary containing:
            - ``import_kw`` (Sequence[float], kW >= 0) or ``net_import_kw``
              (Sequence[float], signed kW; positive = import).
            - ``dt_hours`` (float, optional, default ``0.25`` if length == 35040
              else ``1.0``): Timestep duration in hours; must evenly divide 1.0h.
            - ``top_k`` (int, optional, default ``3``): Number of highest peak
              hours averaged per month.
            - ``distinct_days`` (bool, optional, default ``True``): When True,
              at most one peak hour per calendar day counts toward the monthly
              top-K selection (matching Swedish DSOs such as Ellevio).
            - ``off_peak_weight`` (float, optional, default ``1.0``): Weighting
              factor applied during ``off_peak_hours`` (e.g. ``0.5`` for 50%
              nighttime discount).
            - ``off_peak_hours`` (Sequence[int], optional, default
              ``(22, 23, 0, 1, 2, 3, 4, 5)``): Hours of day (0..23) weighted by
              ``off_peak_weight``.
            - ``capacity_rate_eur_per_kw_month`` (float, optional, default ``7.0``):
              Monthly peak tariff rate in EUR/kW/month.
            - ``min_billing_peak_kw`` (float, optional, default ``0.0``):
              Optional minimum monthly billed peak floor in kW.
            - ``month_indices`` (Sequence[int], optional): Month index (1..12)
              per input step or per aggregated hour.
            - ``day_indices`` (Sequence[int], optional): Non-negative day index
              per input step or per aggregated hour.
            - ``hour_of_day`` (Sequence[int], optional): Hour-of-day (0..23)
              per input step or per aggregated hour.

    Returns:
        Dictionary with monthly billed peaks (kW), monthly costs (EUR),
        ``total_capacity_cost_eur``, detailed per-month peak selection, and
        reconciliation status.
    """
    data = _validate_payload_dict(payload)
    import_series = _extract_import_series(data)
    n_steps = len(import_series)

    default_dt = _QUARTER_HOUR if n_steps in _QUARTER_HOUR_YEAR_STEPS else 1.0
    dt_hours = _validate_finite_float(
        data.get("dt_hours", default_dt),
        "dt_hours",
        strictly_positive=True,
    )
    if dt_hours > 1.0:
        raise ValueError(
            f"dt_hours must be <= 1.0 for hourly Effektavgift billing, got {dt_hours}"
        )

    steps_per_hour = round(1.0 / dt_hours)
    if steps_per_hour < 1 or not math.isclose(
        steps_per_hour * dt_hours,
        1.0,
        rel_tol=_REL_TOL,
        abs_tol=_ABS_TOL,
    ):
        raise ValueError(
            f"dt_hours ({dt_hours}) must evenly divide 1.0 hour for Effektavgift"
        )
    if n_steps % steps_per_hour != 0:
        raise ValueError(
            f"series length ({n_steps}) must be a multiple of "
            f"steps_per_hour ({steps_per_hour})"
        )

    top_k = _validate_non_bool_int(
        data.get("top_k", _DEFAULT_SE_TOP_K),
        "top_k",
        minimum=1,
    )
    distinct_days = _validate_bool(data.get("distinct_days", True), "distinct_days")
    off_peak_weight = _validate_finite_float(
        data.get("off_peak_weight", _DEFAULT_SE_OFF_PEAK_WEIGHT),
        "off_peak_weight",
        allow_negative=False,
    )
    raw_off_peak_hours = data.get("off_peak_hours", _DEFAULT_SE_OFF_PEAK_HOURS)
    if isinstance(raw_off_peak_hours, (str, bytes, bytearray)) or not isinstance(
        raw_off_peak_hours, Sequence
    ):
        raise ValueError("off_peak_hours must be a sequence of integers in 0..23")
    off_peak_hours_set: set[int] = set()
    for idx, h in enumerate(raw_off_peak_hours):
        off_peak_hours_set.add(
            _validate_non_bool_int(
                h,
                f"off_peak_hours[{idx}]",
                minimum=0,
                maximum=23,
            )
        )

    capacity_rate_month = _validate_finite_float(
        data.get(
            "capacity_rate_eur_per_kw_month",
            _DEFAULT_SE_CAPACITY_RATE_EUR_PER_KW_MONTH,
        ),
        "capacity_rate_eur_per_kw_month",
        allow_negative=False,
    )
    min_billing_peak_kw = _validate_finite_float(
        data.get("min_billing_peak_kw", 0.0),
        "min_billing_peak_kw",
        allow_negative=False,
    )

    n_hours = n_steps // steps_per_hour
    if steps_per_hour == 1:
        hourly_kw = import_series
    else:
        hourly_kw = [
            math.fsum(import_series[i : i + steps_per_hour]) / steps_per_hour
            for i in range(0, n_steps, steps_per_hour)
        ]

    # Resolve hourly month_indices
    raw_months = data.get("month_indices")
    if raw_months is None:
        hourly_months = _resolve_month_indices(n_hours, 1.0, None)
    else:
        validated_months = _validate_int_series(
            raw_months,
            "month_indices",
            minimum=1,
            maximum=12,
        )
        if len(validated_months) == n_hours:
            hourly_months = validated_months
        elif len(validated_months) == n_steps:
            hourly_months = [
                validated_months[i * steps_per_hour] for i in range(n_hours)
            ]
        else:
            raise ValueError(
                f"month_indices must have length {n_steps} or {n_hours}, "
                f"got {len(validated_months)}"
            )

    # Resolve hourly day_indices
    raw_days = data.get("day_indices")
    if raw_days is None:
        hourly_days = [h // 24 for h in range(n_hours)]
    else:
        validated_days = _validate_int_series(
            raw_days,
            "day_indices",
            minimum=0,
        )
        if len(validated_days) == n_hours:
            hourly_days = validated_days
        elif len(validated_days) == n_steps:
            hourly_days = [validated_days[i * steps_per_hour] for i in range(n_hours)]
        else:
            raise ValueError(
                f"day_indices must have length {n_steps} or {n_hours}, "
                f"got {len(validated_days)}"
            )

    # Resolve hour_of_day
    raw_hod = data.get("hour_of_day")
    if raw_hod is None:
        hourly_hod = [h % 24 for h in range(n_hours)]
    else:
        validated_hod = _validate_int_series(
            raw_hod,
            "hour_of_day",
            minimum=0,
            maximum=23,
        )
        if len(validated_hod) == n_hours:
            hourly_hod = validated_hod
        elif len(validated_hod) == n_steps:
            hourly_hod = [validated_hod[i * steps_per_hour] for i in range(n_hours)]
        else:
            raise ValueError(
                f"hour_of_day must have length {n_steps} or {n_hours}, "
                f"got {len(validated_hod)}"
            )

    # Group hourly records chronologically by contiguous calendar-month runs.
    # Each entry: (weighted_kw, raw_kw, hour_idx, day_idx, hod)
    period_months: list[int] = []
    period_records: list[list[tuple[float, float, int, int, int]]] = []
    prev_m: int | None = None
    for hour_idx in range(n_hours):
        m = hourly_months[hour_idx]
        d = hourly_days[hour_idx]
        hod = hourly_hod[hour_idx]
        raw_p = hourly_kw[hour_idx]
        weight = off_peak_weight if hod in off_peak_hours_set else 1.0
        weighted_p = raw_p * weight
        if m != prev_m:
            period_months.append(m)
            period_records.append([])
            prev_m = m
        period_records[-1].append((weighted_p, raw_p, hour_idx, d, hod))

    monthly_billed_peak_kw: list[float] = []
    monthly_costs_eur: list[float] = []
    monthly_breakdown: list[dict[str, Any]] = []

    for m, records in zip(period_months, period_records, strict=True):
        raw_month_peak = max(rec[1] for rec in records)

        if distinct_days:
            best_by_day: dict[int, tuple[float, float, int, int, int]] = {}
            for rec in records:
                day_key = rec[3]
                prev = best_by_day.get(day_key)
                if prev is None or rec[0] > prev[0]:
                    best_by_day[day_key] = rec
            candidates = list(best_by_day.values())
        else:
            candidates = list(records)

        # Deterministic descending sort by weighted_kw, tie-broken by earliest hour_idx.
        candidates.sort(key=lambda r: (-r[0], r[2]))
        selected = candidates[: min(top_k, len(candidates))]
        selected_weighted = [r[0] for r in selected]
        selected_raw = [r[1] for r in selected]
        selected_hours = [r[2] for r in selected]
        selected_days = [r[3] for r in selected]

        mean_selected_kw = math.fsum(selected_weighted) / len(selected_weighted)
        billed_peak = max(mean_selected_kw, min_billing_peak_kw)
        month_cost = billed_peak * capacity_rate_month

        monthly_billed_peak_kw.append(billed_peak)
        monthly_costs_eur.append(month_cost)
        monthly_breakdown.append(
            {
                "month": m,
                "raw_peak_kw": raw_month_peak,
                "selected_weighted_peaks_kw": selected_weighted,
                "selected_raw_peaks_kw": selected_raw,
                "selected_hour_indices": selected_hours,
                "selected_day_indices": selected_days,
                "billed_peak_kw": billed_peak,
                "monthly_cost_eur": month_cost,
            }
        )

    months_covered = len(period_months)
    mean_billed_peak_kw = math.fsum(monthly_billed_peak_kw) / months_covered
    max_billed_peak_kw = max(monthly_billed_peak_kw)
    total_capacity_cost_eur = math.fsum(monthly_costs_eur)

    expected_from_mean = mean_billed_peak_kw * capacity_rate_month * months_covered
    cost_scale = max(total_capacity_cost_eur, expected_from_mean, 1.0)
    reconciled = _isclose_scaled(
        total_capacity_cost_eur,
        expected_from_mean,
        scale=cost_scale,
    )

    return {
        "country": "SE",
        "tariff_type": "effektavgift",
        "months_covered": months_covered,
        "hours_evaluated": n_hours,
        "top_k": top_k,
        "distinct_days": distinct_days,
        "off_peak_weight": off_peak_weight,
        "off_peak_hours": sorted(off_peak_hours_set),
        "capacity_rate_eur_per_kw_month": capacity_rate_month,
        "min_billing_peak_kw": min_billing_peak_kw,
        "monthly_billed_peak_kw": monthly_billed_peak_kw,
        "mean_billed_peak_kw": mean_billed_peak_kw,
        "max_billed_peak_kw": max_billed_peak_kw,
        "monthly_costs_eur": monthly_costs_eur,
        "total_capacity_cost_eur": total_capacity_cost_eur,
        "capacity_cost_eur": total_capacity_cost_eur,
        "monthly_breakdown": monthly_breakdown,
        "reconciled": reconciled,
    }


# ---------------------------------------------------------------------------
# 3. Netherlands ACM/Netbeheer kWmax + Salderingsregeling Phase-Out
# ---------------------------------------------------------------------------


def compute_nl_kwmax_and_saldering(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute Dutch kWmax capacity charges, overshoot penalty, and saldering.

    Args:
        payload: Dictionary containing:
            - ``net_import_kw`` (Sequence[float], signed kW; positive = import,
              negative = export) OR ``import_kw`` (+ optional ``export_kw``).
            - ``dt_hours`` (float, optional, default ``0.25`` if length == 35040
              else ``1.0``): Timestep duration in hours.
            - ``fraction_of_year`` (float, optional): Period fraction of a
              standard 8,760-hour year; defaults to ``(n * dt_hours) / 8760.0``.
            - ``contracted_kw`` (float, optional, default ``10.0``): Contracted
              connection capacity in kW.
            - ``capacity_rate_eur_per_kw_year`` (float, optional, default ``38.0``):
              Annual contracted capacity tariff in EUR/kW/year.
            - ``overshoot_rate_eur_per_kw`` (float, optional, default ``25.0``):
              Penalty rate per kW of peak overshoot above ``contracted_kw``.
            - ``overshoot_mode`` (``"annual" | "monthly"``, optional, default
              ``"annual"``): Evaluate overshoot once against the horizon peak or
              sum monthly peak overshoots.
            - ``month_indices`` (Sequence[int], optional): Month indices (1..12),
              used when ``overshoot_mode == "monthly"``.
            - ``import_price_eur_per_kwh`` (float | Sequence[float], optional,
              default ``0.25``): Retail/spot import energy price in EUR/kWh.
            - ``energy_tax_eur_per_kwh`` (float, optional, default ``0.1316``):
              Dutch Energiebelasting in EUR/kWh.
            - ``saldering_ratio`` (float, optional, default ``1.0``): Net-metering
              ratio in ``[0.0, 1.0]`` (``1.0`` full saldering, ``0.0`` post-2027
              phase-out).
            - ``feed_in_eur_per_kwh`` (float | Sequence[float], optional, default
              ``0.08``): Credit rate for unnetted export in EUR/kWh (falls back
              to ``export_price_eur_per_kwh`` if provided).
            - ``terugleverkosten_eur_per_kwh`` (float, optional, default ``0.0``):
              Supplier feed-in fee in EUR/kWh.
            - ``terugleverkosten_basis`` (``"total_export" | "unnetted_export"``,
              optional, default ``"total_export"``): Volume basis for feed-in fee.

    Returns:
        Dictionary with kWmax capacity & overshoot breakdown, saldering volumes
        and credits, terugleverkosten, net energy/tax costs, total NL cost, and
        reconciliation status.
    """
    data = _validate_payload_dict(payload)
    import_series, export_series = _extract_import_export_series(data)
    n_steps = len(import_series)

    default_dt = _QUARTER_HOUR if n_steps in _QUARTER_HOUR_YEAR_STEPS else 1.0
    dt_hours = _validate_finite_float(
        data.get("dt_hours", default_dt),
        "dt_hours",
        strictly_positive=True,
    )
    default_fraction = (n_steps * dt_hours) / _HOURS_PER_YEAR
    fraction_of_year = _validate_finite_float(
        data.get("fraction_of_year", default_fraction),
        "fraction_of_year",
        strictly_positive=True,
    )

    contracted_kw = _validate_finite_float(
        data.get("contracted_kw", _DEFAULT_NL_CONTRACTED_KW),
        "contracted_kw",
        allow_negative=False,
    )
    capacity_rate = _validate_finite_float(
        data.get(
            "capacity_rate_eur_per_kw_year",
            _DEFAULT_NL_CAPACITY_RATE_EUR_PER_KW_YEAR,
        ),
        "capacity_rate_eur_per_kw_year",
        allow_negative=False,
    )
    overshoot_rate = _validate_finite_float(
        data.get("overshoot_rate_eur_per_kw", _DEFAULT_NL_OVERSHOOT_RATE_EUR_PER_KW),
        "overshoot_rate_eur_per_kw",
        allow_negative=False,
    )
    overshoot_mode_raw = data.get("overshoot_mode", "annual")
    if (
        not isinstance(overshoot_mode_raw, str)
        or overshoot_mode_raw not in _VALID_OVERSHOOT_MODES
    ):
        raise ValueError(
            f"overshoot_mode must be one of {sorted(_VALID_OVERSHOOT_MODES)}, "
            f"got {overshoot_mode_raw!r}"
        )

    import_prices = _validate_scalar_or_series(
        data.get("import_price_eur_per_kwh", _DEFAULT_NL_IMPORT_PRICE_EUR_PER_KWH),
        "import_price_eur_per_kwh",
        n_steps,
        allow_negative=True,
    )
    energy_tax = _validate_finite_float(
        data.get("energy_tax_eur_per_kwh", _DEFAULT_NL_ENERGY_TAX_EUR_PER_KWH),
        "energy_tax_eur_per_kwh",
        allow_negative=False,
    )
    saldering_ratio = _validate_finite_float(
        data.get("saldering_ratio", _DEFAULT_NL_SALDERING_RATIO),
        "saldering_ratio",
        allow_negative=False,
    )
    if saldering_ratio > 1.0:
        raise ValueError(
            f"saldering_ratio must be in [0.0, 1.0], got {saldering_ratio}"
        )

    raw_feed_in = data.get(
        "feed_in_eur_per_kwh",
        data.get("export_price_eur_per_kwh", _DEFAULT_NL_FEED_IN_EUR_PER_KWH),
    )
    feed_in_prices = _validate_scalar_or_series(
        raw_feed_in,
        "feed_in_eur_per_kwh",
        n_steps,
        allow_negative=True,
    )
    terugleverkosten_rate = _validate_finite_float(
        data.get(
            "terugleverkosten_eur_per_kwh",
            _DEFAULT_NL_TERUGLEVERKOSTEN_EUR_PER_KWH,
        ),
        "terugleverkosten_eur_per_kwh",
        allow_negative=False,
    )
    teruglever_basis_raw = data.get("terugleverkosten_basis", "total_export")
    if (
        not isinstance(teruglever_basis_raw, str)
        or teruglever_basis_raw not in _VALID_TERUGLEVER_BASES
    ):
        raise ValueError(
            f"terugleverkosten_basis must be one of {sorted(_VALID_TERUGLEVER_BASES)}, "
            f"got {teruglever_basis_raw!r}"
        )

    # Capacity (kWmax) charge and overshoot penalty
    peak_import_kw = max(import_series)
    peak_export_kw = max(export_series)
    contracted_capacity_cost_eur = contracted_kw * capacity_rate * fraction_of_year

    monthly_overshoots_kw: list[float] = []
    if overshoot_mode_raw == "annual":
        overshoot_kw = max(0.0, peak_import_kw - contracted_kw)
        overshoot_penalty_eur = overshoot_kw * overshoot_rate
    else:
        months = _resolve_month_indices(n_steps, dt_hours, data.get("month_indices"))
        period_peaks = _group_contiguous_month_peaks(months, import_series)
        monthly_overshoots_kw = [
            max(0.0, peak - contracted_kw) for _, peak in period_peaks
        ]
        overshoot_kw = math.fsum(monthly_overshoots_kw)
        overshoot_penalty_eur = math.fsum(
            ov * overshoot_rate for ov in monthly_overshoots_kw
        )

    total_capacity_cost_eur = contracted_capacity_cost_eur + overshoot_penalty_eur

    # Energy volumes, saldering, feed-in credit, and terugleverkosten
    import_kwh_series = [p * dt_hours for p in import_series]
    export_kwh_series = [p * dt_hours for p in export_series]
    total_import_kwh = math.fsum(import_kwh_series)
    total_export_kwh = math.fsum(export_kwh_series)

    gross_import_energy_cost_eur = math.fsum(
        e * p for e, p in zip(import_kwh_series, import_prices, strict=True)
    )
    weighted_import_price = (
        gross_import_energy_cost_eur / total_import_kwh
        if total_import_kwh > 0.0
        else 0.0
    )
    gross_energy_tax_eur = total_import_kwh * energy_tax

    netted_kwh = min(total_import_kwh, total_export_kwh) * saldering_ratio
    billable_import_kwh = total_import_kwh - netted_kwh
    unnetted_export_kwh = total_export_kwh - netted_kwh

    saldering_energy_offset_eur = netted_kwh * weighted_import_price
    saldering_tax_offset_eur = netted_kwh * energy_tax
    saldering_total_credit_eur = saldering_energy_offset_eur + saldering_tax_offset_eur

    net_import_energy_cost_eur = (
        gross_import_energy_cost_eur - saldering_energy_offset_eur
    )
    net_energy_tax_eur = gross_energy_tax_eur - saldering_tax_offset_eur

    gross_export_value_eur = math.fsum(
        e * p for e, p in zip(export_kwh_series, feed_in_prices, strict=True)
    )
    weighted_feed_in_price = (
        gross_export_value_eur / total_export_kwh if total_export_kwh > 0.0 else 0.0
    )
    unnetted_export_credit_eur = unnetted_export_kwh * weighted_feed_in_price

    terugleverkosten_kwh = (
        total_export_kwh
        if teruglever_basis_raw == "total_export"
        else unnetted_export_kwh
    )
    terugleverkosten_eur = terugleverkosten_kwh * terugleverkosten_rate
    net_export_revenue_eur = unnetted_export_credit_eur - terugleverkosten_eur

    net_energy_and_tax_cost_eur = math.fsum(
        [
            net_import_energy_cost_eur,
            net_energy_tax_eur,
            -net_export_revenue_eur,
        ]
    )
    total_nl_cost_eur = math.fsum(
        [total_capacity_cost_eur, net_energy_and_tax_cost_eur]
    )

    # Exact reconciliation checks
    gross_reconciled_energy = math.fsum(
        [
            gross_import_energy_cost_eur,
            gross_energy_tax_eur,
            -saldering_total_credit_eur,
            -unnetted_export_credit_eur,
            terugleverkosten_eur,
        ]
    )
    energy_scale = math.fsum(
        [
            abs(gross_import_energy_cost_eur),
            abs(gross_energy_tax_eur),
            abs(saldering_total_credit_eur),
            abs(unnetted_export_credit_eur),
            abs(terugleverkosten_eur),
        ]
    )
    volume_reconciled = _isclose_scaled(
        billable_import_kwh + netted_kwh,
        total_import_kwh,
        scale=max(total_import_kwh, 1.0),
    ) and _isclose_scaled(
        unnetted_export_kwh + netted_kwh,
        total_export_kwh,
        scale=max(total_export_kwh, 1.0),
    )
    energy_cost_reconciled = _isclose_scaled(
        gross_reconciled_energy,
        net_energy_and_tax_cost_eur,
        scale=max(energy_scale, 1.0),
    )
    total_cost_reconciled = _isclose_scaled(
        total_capacity_cost_eur + net_energy_and_tax_cost_eur,
        total_nl_cost_eur,
        scale=max(energy_scale + total_capacity_cost_eur, 1.0),
    )
    reconciled = volume_reconciled and energy_cost_reconciled and total_cost_reconciled

    return {
        "country": "NL",
        "tariff_type": "kwmax_and_saldering",
        "fraction_of_year": fraction_of_year,
        "contracted_kw": contracted_kw,
        "peak_import_kw": peak_import_kw,
        "peak_export_kw": peak_export_kw,
        "overshoot_mode": overshoot_mode_raw,
        "overshoot_kw": overshoot_kw,
        "monthly_overshoots_kw": monthly_overshoots_kw,
        "contracted_capacity_cost_eur": contracted_capacity_cost_eur,
        "overshoot_penalty_eur": overshoot_penalty_eur,
        "total_capacity_cost_eur": total_capacity_cost_eur,
        "capacity_cost_eur": total_capacity_cost_eur,
        "total_import_kwh": total_import_kwh,
        "total_export_kwh": total_export_kwh,
        "saldering_ratio": saldering_ratio,
        "netted_kwh": netted_kwh,
        "billable_import_kwh": billable_import_kwh,
        "unnetted_export_kwh": unnetted_export_kwh,
        "weighted_import_price_eur_per_kwh": weighted_import_price,
        "weighted_feed_in_eur_per_kwh": weighted_feed_in_price,
        "gross_import_energy_cost_eur": gross_import_energy_cost_eur,
        "gross_energy_tax_eur": gross_energy_tax_eur,
        "saldering_energy_offset_eur": saldering_energy_offset_eur,
        "saldering_tax_offset_eur": saldering_tax_offset_eur,
        "saldering_total_credit_eur": saldering_total_credit_eur,
        "net_import_energy_cost_eur": net_import_energy_cost_eur,
        "net_energy_tax_eur": net_energy_tax_eur,
        "unnetted_export_credit_eur": unnetted_export_credit_eur,
        "terugleverkosten_basis": teruglever_basis_raw,
        "terugleverkosten_kwh": terugleverkosten_kwh,
        "terugleverkosten_eur": terugleverkosten_eur,
        "net_export_revenue_eur": net_export_revenue_eur,
        "net_energy_and_tax_cost_eur": net_energy_and_tax_cost_eur,
        "total_nl_cost_eur": total_nl_cost_eur,
        "reconciled": reconciled,
    }


# ---------------------------------------------------------------------------
# 4. Dynamic Spot / ToU Energy Billing Engine
# ---------------------------------------------------------------------------


def compute_dynamic_energy_bill(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute dynamic Spot / ToU energy bill with exact component reconciliation.

    Evaluates signed ``net_import_kw`` (positive = import, negative = export)
    against scalar or dynamic price series, energy tax, daily fixed standing
    charge, optional capacity peak charge, and VAT.

    Reconciliation identities verified with ``math.fsum`` and scaled ``math.isclose``:
    - ``energy_cost_eur + capacity_peak_cost_eur + fixed_cost_eur + tax_levy_eur - export_revenue_eur == subtotal_eur``
    - ``subtotal_eur * (1 + vat_rate) == total_bill_eur``

    Args:
        payload: Dictionary containing:
            - ``net_import_kw`` (Sequence[float], signed kW) or ``import_kw``
              (+ optional ``export_kw``).
            - ``import_price_eur_per_kwh`` (float | Sequence[float]): Scalar or
              per-step import price in EUR/kWh (negative spot prices allowed).
            - ``export_price_eur_per_kwh`` (float | Sequence[float], optional,
              default ``0.0``): Scalar or per-step export price in EUR/kWh.
            - ``dt_hours`` (float, optional, default ``0.25`` if length == 35040
              else ``1.0``): Timestep duration in hours.
            - ``energy_tax_eur_per_kwh`` (float, optional, default ``0.0``):
              Volumetric energy tax/levy applied to imported kWh in EUR/kWh.
            - ``fixed_daily_fee_eur`` (float, optional, default ``0.0``):
              Fixed daily standing charge in EUR/day.
            - ``capacity_peak_cost_eur`` (float, optional, default ``0.0``):
              Pre-computed grid capacity/peak charge in EUR.
            - ``vat_rate`` (float, optional, default ``0.0``): Value-added tax
              fraction (e.g. ``0.21`` for 21% VAT).

    Returns:
        Dictionary with energy totals, peak demand, itemized bill components,
        VAT, total bill (EUR), and reconciliation receipt.
    """
    data = _validate_payload_dict(payload)
    import_series, export_series = _extract_import_export_series(data)
    n_steps = len(import_series)

    default_dt = _QUARTER_HOUR if n_steps in _QUARTER_HOUR_YEAR_STEPS else 1.0
    dt_hours = _validate_finite_float(
        data.get("dt_hours", default_dt),
        "dt_hours",
        strictly_positive=True,
    )
    if (
        "import_price_eur_per_kwh" not in data
        or data["import_price_eur_per_kwh"] is None
    ):
        raise ValueError("payload must include 'import_price_eur_per_kwh'")
    import_prices = _validate_scalar_or_series(
        data["import_price_eur_per_kwh"],
        "import_price_eur_per_kwh",
        n_steps,
        allow_negative=True,
    )
    export_prices = _validate_scalar_or_series(
        data.get("export_price_eur_per_kwh", 0.0),
        "export_price_eur_per_kwh",
        n_steps,
        allow_negative=True,
    )
    energy_tax = _validate_finite_float(
        data.get("energy_tax_eur_per_kwh", 0.0),
        "energy_tax_eur_per_kwh",
        allow_negative=False,
    )
    fixed_daily_fee = _validate_finite_float(
        data.get("fixed_daily_fee_eur", 0.0),
        "fixed_daily_fee_eur",
        allow_negative=False,
    )
    capacity_peak_cost_eur = _validate_finite_float(
        data.get("capacity_peak_cost_eur", 0.0),
        "capacity_peak_cost_eur",
        allow_negative=False,
    )
    vat_rate = _validate_finite_float(
        data.get("vat_rate", 0.0),
        "vat_rate",
        allow_negative=False,
    )

    import_kwh_series = [p * dt_hours for p in import_series]
    export_kwh_series = [p * dt_hours for p in export_series]
    total_import_kwh = math.fsum(import_kwh_series)
    total_export_kwh = math.fsum(export_kwh_series)

    energy_cost_eur = math.fsum(
        e * p for e, p in zip(import_kwh_series, import_prices, strict=True)
    )
    export_revenue_eur = math.fsum(
        e * p for e, p in zip(export_kwh_series, export_prices, strict=True)
    )
    tax_levy_eur = total_import_kwh * energy_tax
    days_covered = (n_steps * dt_hours) / _HOURS_PER_DAY
    fixed_cost_eur = fixed_daily_fee * days_covered

    return _build_bill_summary(
        total_import_kwh=total_import_kwh,
        total_export_kwh=total_export_kwh,
        peak_import_kw=max(import_series),
        peak_export_kw=max(export_series),
        days_covered=days_covered,
        energy_cost_eur=energy_cost_eur,
        capacity_peak_cost_eur=capacity_peak_cost_eur,
        fixed_cost_eur=fixed_cost_eur,
        tax_levy_eur=tax_levy_eur,
        export_revenue_eur=export_revenue_eur,
        vat_rate=vat_rate,
    )


# ---------------------------------------------------------------------------
# 5. Unified Baseline-vs-Controlled Tariff Orchestrator (NL / BE / SE)
# ---------------------------------------------------------------------------


def _evaluate_country_profile(
    country: CountryCode,
    net_import_kw: list[float],
    dt_hours: float,
    params: dict[str, Any],
    *,
    month_indices: Any = None,
    day_indices: Any = None,
    hour_of_day: Any = None,
) -> tuple[dict[str, Any], dict[str, Any], float]:
    """Evaluate a single profile under country tariff rules.

    Returns ``(capacity_detail, bill, billed_peak_kw)``.
    """
    n_steps = len(net_import_kw)
    days_covered = (n_steps * dt_hours) / _HOURS_PER_DAY

    if country == "BE":
        cap_payload: dict[str, Any] = {
            "net_import_kw": net_import_kw,
            "dt_hours": dt_hours,
            "month_indices": month_indices,
            "min_billing_peak_kw": params.get(
                "min_billing_peak_kw", _DEFAULT_BE_MIN_BILLING_PEAK_KW
            ),
            "capacity_rate_eur_per_kw_year": params.get(
                "capacity_rate_eur_per_kw_year",
                _DEFAULT_BE_CAPACITY_RATE_EUR_PER_KW_YEAR,
            ),
        }
        cap_detail = compute_be_vreg_capacity_tariff(cap_payload)
        bill = compute_dynamic_energy_bill(
            {
                "net_import_kw": net_import_kw,
                "dt_hours": dt_hours,
                "import_price_eur_per_kwh": params.get(
                    "import_price_eur_per_kwh", _DEFAULT_BE_IMPORT_PRICE_EUR_PER_KWH
                ),
                "export_price_eur_per_kwh": params.get(
                    "export_price_eur_per_kwh", _DEFAULT_BE_EXPORT_PRICE_EUR_PER_KWH
                ),
                "energy_tax_eur_per_kwh": params.get(
                    "energy_tax_eur_per_kwh", _DEFAULT_BE_ENERGY_TAX_EUR_PER_KWH
                ),
                "fixed_daily_fee_eur": params.get(
                    "fixed_daily_fee_eur", _DEFAULT_BE_FIXED_DAILY_FEE_EUR
                ),
                "capacity_peak_cost_eur": cap_detail["capacity_cost_eur"],
                "vat_rate": params.get("vat_rate", _DEFAULT_BE_VAT_RATE),
            }
        )
        return cap_detail, bill, float(cap_detail["billed_peak_kw"])

    if country == "SE":
        cap_payload = {
            "net_import_kw": net_import_kw,
            "dt_hours": dt_hours,
            "month_indices": month_indices,
            "day_indices": day_indices,
            "hour_of_day": hour_of_day,
            "top_k": params.get("top_k", _DEFAULT_SE_TOP_K),
            "distinct_days": params.get("distinct_days", True),
            "off_peak_weight": params.get(
                "off_peak_weight", _DEFAULT_SE_PRESET_OFF_PEAK_WEIGHT
            ),
            "off_peak_hours": params.get("off_peak_hours", _DEFAULT_SE_OFF_PEAK_HOURS),
            "capacity_rate_eur_per_kw_month": params.get(
                "capacity_rate_eur_per_kw_month",
                _DEFAULT_SE_CAPACITY_RATE_EUR_PER_KW_MONTH,
            ),
            "min_billing_peak_kw": params.get("min_billing_peak_kw", 0.0),
        }
        cap_detail = compute_se_effektavgift_tariff(cap_payload)
        bill = compute_dynamic_energy_bill(
            {
                "net_import_kw": net_import_kw,
                "dt_hours": dt_hours,
                "import_price_eur_per_kwh": params.get(
                    "import_price_eur_per_kwh", _DEFAULT_SE_IMPORT_PRICE_EUR_PER_KWH
                ),
                "export_price_eur_per_kwh": params.get(
                    "export_price_eur_per_kwh", _DEFAULT_SE_EXPORT_PRICE_EUR_PER_KWH
                ),
                "energy_tax_eur_per_kwh": params.get(
                    "energy_tax_eur_per_kwh", _DEFAULT_SE_ENERGY_TAX_EUR_PER_KWH
                ),
                "fixed_daily_fee_eur": params.get(
                    "fixed_daily_fee_eur", _DEFAULT_SE_FIXED_DAILY_FEE_EUR
                ),
                "capacity_peak_cost_eur": cap_detail["total_capacity_cost_eur"],
                "vat_rate": params.get("vat_rate", _DEFAULT_SE_VAT_RATE),
            }
        )
        return cap_detail, bill, float(cap_detail["mean_billed_peak_kw"])

    # country == "NL"
    nl_payload: dict[str, Any] = {
        "net_import_kw": net_import_kw,
        "dt_hours": dt_hours,
        "month_indices": month_indices,
        "contracted_kw": params.get("contracted_kw", _DEFAULT_NL_CONTRACTED_KW),
        "capacity_rate_eur_per_kw_year": params.get(
            "capacity_rate_eur_per_kw_year",
            _DEFAULT_NL_CAPACITY_RATE_EUR_PER_KW_YEAR,
        ),
        "overshoot_rate_eur_per_kw": params.get(
            "overshoot_rate_eur_per_kw", _DEFAULT_NL_OVERSHOOT_RATE_EUR_PER_KW
        ),
        "overshoot_mode": params.get("overshoot_mode", "annual"),
        "import_price_eur_per_kwh": params.get(
            "import_price_eur_per_kwh", _DEFAULT_NL_IMPORT_PRICE_EUR_PER_KWH
        ),
        "energy_tax_eur_per_kwh": params.get(
            "energy_tax_eur_per_kwh", _DEFAULT_NL_ENERGY_TAX_EUR_PER_KWH
        ),
        "saldering_ratio": params.get("saldering_ratio", _DEFAULT_NL_SALDERING_RATIO),
        "feed_in_eur_per_kwh": params.get(
            "feed_in_eur_per_kwh",
            params.get("export_price_eur_per_kwh", _DEFAULT_NL_FEED_IN_EUR_PER_KWH),
        ),
        "terugleverkosten_eur_per_kwh": params.get(
            "terugleverkosten_eur_per_kwh",
            _DEFAULT_NL_TERUGLEVERKOSTEN_EUR_PER_KWH,
        ),
        "terugleverkosten_basis": params.get("terugleverkosten_basis", "total_export"),
    }
    if "fraction_of_year" in params and params["fraction_of_year"] is not None:
        nl_payload["fraction_of_year"] = params["fraction_of_year"]

    nl_detail = compute_nl_kwmax_and_saldering(nl_payload)
    fixed_daily_fee = _validate_finite_float(
        params.get("fixed_daily_fee_eur", _DEFAULT_NL_FIXED_DAILY_FEE_EUR),
        "fixed_daily_fee_eur",
        allow_negative=False,
    )
    vat_rate = _validate_finite_float(
        params.get("vat_rate", _DEFAULT_NL_VAT_RATE),
        "vat_rate",
        allow_negative=False,
    )
    fixed_cost_eur = fixed_daily_fee * days_covered

    bill = _build_bill_summary(
        total_import_kwh=float(nl_detail["total_import_kwh"]),
        total_export_kwh=float(nl_detail["total_export_kwh"]),
        peak_import_kw=float(nl_detail["peak_import_kw"]),
        peak_export_kw=float(nl_detail["peak_export_kw"]),
        days_covered=days_covered,
        energy_cost_eur=float(nl_detail["net_import_energy_cost_eur"]),
        capacity_peak_cost_eur=float(nl_detail["total_capacity_cost_eur"]),
        fixed_cost_eur=fixed_cost_eur,
        tax_levy_eur=float(nl_detail["net_energy_tax_eur"]),
        export_revenue_eur=float(nl_detail["net_export_revenue_eur"]),
        vat_rate=vat_rate,
    )
    return nl_detail, bill, float(nl_detail["peak_import_kw"])


def compare_tariff_baseline_vs_controlled(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare baseline vs controlled net-import profiles under NL/BE/SE tariffs.

    Args:
        payload: Dictionary containing:
            - ``country`` (``"NL" | "BE" | "SE"``): Country tariff preset.
            - ``baseline_net_import_kw`` (Sequence[float], signed kW): Baseline
              grid net-import profile (positive = import, negative = export).
            - ``controlled_net_import_kw`` (Sequence[float], signed kW):
              Controlled/BESS grid net-import profile of equal length.
            - ``dt_hours`` (float, optional, default ``0.25`` if length == 35040
              else ``1.0``): Timestep duration in hours.
            - ``month_indices`` (Sequence[int], optional): Month indices (1..12).
            - ``day_indices`` (Sequence[int], optional): Day indices (SE).
            - ``hour_of_day`` (Sequence[int], optional): Hour-of-day 0..23 (SE).
            - ``tariff_params`` (dict[str, Any], optional): Country tariff
              overrides (rates, prices, taxes, VAT, saldering_ratio, etc.).

    Returns:
        Dictionary containing full baseline and controlled component bills,
        tariff details, peak-demand reduction (kW & %), capacity-charge savings
        (EUR), energy-arbitrage savings (EUR), tax/VAT savings, total net
        savings (EUR & %), and exact reconciliation receipts.
    """
    data = _validate_payload_dict(payload)
    raw_country = data.get("country")
    if not isinstance(raw_country, str):
        raise ValueError(
            f"country must be one of {sorted(_VALID_COUNTRIES)}, "
            f"got {type(raw_country).__name__}"
        )
    country_upper = raw_country.strip().upper()
    if country_upper not in _VALID_COUNTRIES:
        raise ValueError(
            f"country must be one of {sorted(_VALID_COUNTRIES)}, got {raw_country!r}"
        )
    country: CountryCode = (
        "NL" if country_upper == "NL" else ("BE" if country_upper == "BE" else "SE")
    )

    if "baseline_net_import_kw" not in data or data["baseline_net_import_kw"] is None:
        raise ValueError("payload must include 'baseline_net_import_kw'")
    if (
        "controlled_net_import_kw" not in data
        or data["controlled_net_import_kw"] is None
    ):
        raise ValueError("payload must include 'controlled_net_import_kw'")

    baseline_kw = _validate_float_series(
        data["baseline_net_import_kw"],
        "baseline_net_import_kw",
        allow_negative=True,
    )
    controlled_kw = _validate_float_series(
        data["controlled_net_import_kw"],
        "controlled_net_import_kw",
        allow_negative=True,
        expected_length=len(baseline_kw),
    )

    n_steps = len(baseline_kw)
    default_dt = _QUARTER_HOUR if n_steps in _QUARTER_HOUR_YEAR_STEPS else 1.0
    dt_hours = _validate_finite_float(
        data.get("dt_hours", default_dt),
        "dt_hours",
        strictly_positive=True,
    )

    raw_params = data.get("tariff_params", {})
    if not isinstance(raw_params, dict):
        raise ValueError(
            f"tariff_params must be a dict, got {type(raw_params).__name__}"
        )

    month_indices = data.get("month_indices")
    day_indices = data.get("day_indices")
    hour_of_day = data.get("hour_of_day")

    base_detail, base_bill, base_billed_peak = _evaluate_country_profile(
        country,
        baseline_kw,
        dt_hours,
        raw_params,
        month_indices=month_indices,
        day_indices=day_indices,
        hour_of_day=hour_of_day,
    )
    ctrl_detail, ctrl_bill, ctrl_billed_peak = _evaluate_country_profile(
        country,
        controlled_kw,
        dt_hours,
        raw_params,
        month_indices=month_indices,
        day_indices=day_indices,
        hour_of_day=hour_of_day,
    )

    # Peak reductions
    base_peak = float(base_bill["peak_import_kw"])
    ctrl_peak = float(ctrl_bill["peak_import_kw"])
    peak_demand_reduction_kw = base_peak - ctrl_peak
    peak_demand_reduction_pct = (
        (peak_demand_reduction_kw / base_peak) * 100.0 if base_peak > 0.0 else 0.0
    )
    billed_peak_reduction_kw = base_billed_peak - ctrl_billed_peak

    # Component savings (positive = cost reduced / savings achieved)
    capacity_charge_savings_eur = float(base_bill["capacity_peak_cost_eur"]) - float(
        ctrl_bill["capacity_peak_cost_eur"]
    )
    base_net_energy = float(base_bill["energy_cost_eur"]) - float(
        base_bill["export_revenue_eur"]
    )
    ctrl_net_energy = float(ctrl_bill["energy_cost_eur"]) - float(
        ctrl_bill["export_revenue_eur"]
    )
    energy_arbitrage_savings_eur = base_net_energy - ctrl_net_energy
    tax_levy_savings_eur = float(base_bill["tax_levy_eur"]) - float(
        ctrl_bill["tax_levy_eur"]
    )
    fixed_cost_savings_eur = float(base_bill["fixed_cost_eur"]) - float(
        ctrl_bill["fixed_cost_eur"]
    )

    subtotal_savings_eur = float(base_bill["subtotal_eur"]) - float(
        ctrl_bill["subtotal_eur"]
    )
    vat_savings_eur = float(base_bill["vat_eur"]) - float(ctrl_bill["vat_eur"])
    total_net_savings_eur = float(base_bill["total_bill_eur"]) - float(
        ctrl_bill["total_bill_eur"]
    )
    base_total = float(base_bill["total_bill_eur"])
    total_net_savings_pct = (
        (total_net_savings_eur / abs(base_total)) * 100.0
        if abs(base_total) > 0.0
        else 0.0
    )

    # Savings reconciliation checks
    sum_component_savings = math.fsum(
        [
            capacity_charge_savings_eur,
            energy_arbitrage_savings_eur,
            tax_levy_savings_eur,
            fixed_cost_savings_eur,
        ]
    )
    savings_scale = math.fsum(
        [
            abs(float(base_bill["energy_cost_eur"])),
            abs(float(ctrl_bill["energy_cost_eur"])),
            abs(float(base_bill["export_revenue_eur"])),
            abs(float(ctrl_bill["export_revenue_eur"])),
            abs(float(base_bill["capacity_peak_cost_eur"])),
            abs(float(ctrl_bill["capacity_peak_cost_eur"])),
            abs(float(base_bill["tax_levy_eur"])),
            abs(float(ctrl_bill["tax_levy_eur"])),
            abs(float(base_bill["fixed_cost_eur"])),
            abs(float(ctrl_bill["fixed_cost_eur"])),
        ]
    )
    savings_subtotal_reconciled = _isclose_scaled(
        sum_component_savings,
        subtotal_savings_eur,
        scale=max(savings_scale, 1.0),
    )
    savings_total_reconciled = _isclose_scaled(
        subtotal_savings_eur + vat_savings_eur,
        total_net_savings_eur,
        scale=max(
            savings_scale,
            abs(float(base_bill["total_bill_eur"])),
            abs(float(ctrl_bill["total_bill_eur"])),
            1.0,
        ),
    )

    baseline_reconciled = bool(base_detail["reconciled"]) and bool(
        base_bill["reconciliation"]["all_reconciled"]
    )
    controlled_reconciled = bool(ctrl_detail["reconciled"]) and bool(
        ctrl_bill["reconciliation"]["all_reconciled"]
    )
    all_reconciled = (
        baseline_reconciled
        and controlled_reconciled
        and savings_subtotal_reconciled
        and savings_total_reconciled
    )

    return {
        "country": country,
        "steps": n_steps,
        "dt_hours": dt_hours,
        "baseline_tariff_detail": base_detail,
        "controlled_tariff_detail": ctrl_detail,
        "baseline_bill": base_bill,
        "controlled_bill": ctrl_bill,
        "peak_demand_reduction_kw": peak_demand_reduction_kw,
        "peak_demand_reduction_pct": peak_demand_reduction_pct,
        "billed_peak_reduction_kw": billed_peak_reduction_kw,
        "capacity_charge_savings_eur": capacity_charge_savings_eur,
        "energy_arbitrage_savings_eur": energy_arbitrage_savings_eur,
        "tax_levy_savings_eur": tax_levy_savings_eur,
        "fixed_cost_savings_eur": fixed_cost_savings_eur,
        "subtotal_savings_eur": subtotal_savings_eur,
        "vat_savings_eur": vat_savings_eur,
        "total_net_savings_eur": total_net_savings_eur,
        "total_net_savings_pct": total_net_savings_pct,
        "reconciliation": {
            "baseline_reconciled": baseline_reconciled,
            "controlled_reconciled": controlled_reconciled,
            "savings_subtotal_reconciled": savings_subtotal_reconciled,
            "savings_total_reconciled": savings_total_reconciled,
            "all_reconciled": all_reconciled,
        },
    }
