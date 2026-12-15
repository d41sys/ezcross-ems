"""KPI computation helpers for the optimization engine.

Pure functions — no DB access, no side effects.
"""

from __future__ import annotations

import math
from numbers import Real
from typing import Any

from app.services.optimization.schemas import HourlyDispatch, KPIs, TariffSchedule


def _normalize_zero(value: float) -> float:
    """Normalize negative zero (-0.0) to positive zero (0.0)."""
    return 0.0 if value == 0.0 else value


def _validate_finite_float(value: Any, name: str) -> float:
    """Validate that a value is a finite non-boolean real number."""
    if isinstance(value, bool) or type(value).__name__ == "bool_":
        raise ValueError(f"{name} must be a finite number, not bool")
    if not isinstance(value, (int, float, Real)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return _normalize_zero(numeric)


def _safe_fsum(values: list[float], name: str) -> float:
    """Sum floats accurately with math.fsum, rejecting overflow."""
    try:
        total = math.fsum(values)
    except OverflowError as exc:
        raise ValueError(f"{name} overflowed finite float bounds") from exc
    return _normalize_zero(total)


def compute_kpis(
    dispatch: list[HourlyDispatch],
    tariffs: TariffSchedule,
    pv_forecast: list[float],
    *,
    import_limits_kw: list[float] | None = None,
    export_limits_kw: list[float] | None = None,
) -> KPIs:
    """Derive KPIs from a completed hourly dispatch schedule.

    Args:
        dispatch: Hourly dispatch decisions (length == horizon_hours).
        tariffs: Import/export price schedule aligned to dispatch.
        pv_forecast: Hourly PV generation forecast (kWh) aligned to dispatch.
        import_limits_kw: Optional per-step grid import cap (kW).
        export_limits_kw: Optional per-step grid export cap (kW).

    Returns:
        Immutable KPIs object.

    Raises:
        ValueError: If any numeric input is boolean, non-finite, or overflows.
    """
    import_prices = [
        _validate_finite_float(price, f"tariffs.import_prices[{idx}]")
        for idx, price in enumerate(tariffs.import_prices)
    ]
    export_prices = [
        _validate_finite_float(price, f"tariffs.export_prices[{idx}]")
        for idx, price in enumerate(tariffs.export_prices)
    ]
    validated_pv_forecast = [
        _validate_finite_float(pv, f"pv_forecast[{idx}]")
        for idx, pv in enumerate(pv_forecast)
    ]
    validated_import_limits = (
        [
            _validate_finite_float(lim, f"import_limits_kw[{idx}]")
            for idx, lim in enumerate(import_limits_kw)
        ]
        if import_limits_kw is not None
        else None
    )
    validated_export_limits = (
        [
            _validate_finite_float(lim, f"export_limits_kw[{idx}]")
            for idx, lim in enumerate(export_limits_kw)
        ]
        if export_limits_kw is not None
        else None
    )

    breach_tol = 1e-4
    import_terms: list[float] = []
    export_terms: list[float] = []
    cost_terms: list[float] = []
    pv_direct_terms: list[float] = []
    curtailed_zero_export_terms: list[float] = []
    peak_import = 0.0
    grid_limit_breach_steps = 0
    max_import_utilization_pct = 0.0
    zero_export_window_steps = 0

    for h, disp in enumerate(dispatch):
        grid_import_kw = _validate_finite_float(
            disp.grid_import_kw, f"dispatch[{h}].grid_import_kw"
        )
        grid_export_kw = _validate_finite_float(
            disp.grid_export_kw, f"dispatch[{h}].grid_export_kw"
        )
        pv_kw = _validate_finite_float(disp.pv_kw, f"dispatch[{h}].pv_kw")

        imp_price = import_prices[h] if h < len(import_prices) else 0.0
        exp_price = export_prices[h] if h < len(export_prices) else 0.0

        imp_cost = grid_import_kw * imp_price
        exp_revenue = grid_export_kw * exp_price
        if not math.isfinite(imp_cost) or not math.isfinite(exp_revenue):
            raise ValueError(f"dispatch[{h}] cost calculation overflowed")

        import_terms.append(grid_import_kw)
        export_terms.append(grid_export_kw)
        cost_terms.append(imp_cost)
        cost_terms.append(-exp_revenue)
        peak_import = max(peak_import, grid_import_kw)

        # PV directly consumed = PV not exported and not used to charge battery
        pv_direct = max(0.0, pv_kw - grid_export_kw)
        pv_direct_terms.append(pv_direct)

        imp_lim = (
            validated_import_limits[h]
            if validated_import_limits is not None and h < len(validated_import_limits)
            else None
        )
        exp_lim = (
            validated_export_limits[h]
            if validated_export_limits is not None and h < len(validated_export_limits)
            else None
        )
        breached = False
        if imp_lim is not None:
            if grid_import_kw > imp_lim + breach_tol:
                breached = True
            if imp_lim > 0.0:
                max_import_utilization_pct = max(
                    max_import_utilization_pct, (grid_import_kw / imp_lim) * 100.0
                )
        if exp_lim is not None:
            if grid_export_kw > exp_lim + breach_tol:
                breached = True
            if exp_lim <= 1e-9:
                zero_export_window_steps += 1
                pv_avail = (
                    validated_pv_forecast[h]
                    if h < len(validated_pv_forecast)
                    else pv_kw
                )
                curtailed_zero_export_terms.append(max(0.0, pv_avail - pv_kw))
        if breached:
            grid_limit_breach_steps += 1

    total_import_kwh = _safe_fsum(import_terms, "grid_import_kwh")
    total_export_kwh = _safe_fsum(export_terms, "grid_export_kwh")
    total_cost_eur = _safe_fsum(cost_terms, "total_cost_eur")
    total_pv_generated = _safe_fsum(
        validated_pv_forecast[: len(dispatch)], "pv_forecast"
    )
    pv_used_directly = _safe_fsum(pv_direct_terms, "pv_used_directly")
    curtailed_during_zero_export_kwh = _safe_fsum(
        curtailed_zero_export_terms, "curtailed_during_zero_export_kwh"
    )

    # Self-consumption: share of PV that was used on-site (not exported)
    self_consumption = (
        (pv_used_directly / total_pv_generated * 100.0)
        if total_pv_generated > 0.0
        else 100.0
    )
    # Self-sufficiency: share of demand met without grid import
    demand_served = total_import_kwh + total_pv_generated
    if not math.isfinite(demand_served):
        raise ValueError("demand_served overflowed finite float bounds")
    self_sufficiency = (
        ((demand_served - total_import_kwh) / demand_served * 100.0)
        if demand_served > 0.0
        else 100.0
    )

    return KPIs(
        total_cost_eur=_normalize_zero(round(total_cost_eur, 4)),
        grid_import_kwh=_normalize_zero(round(total_import_kwh, 4)),
        grid_export_kwh=_normalize_zero(round(total_export_kwh, 4)),
        self_consumption_pct=_normalize_zero(
            round(min(100.0, max(0.0, self_consumption)), 2)
        ),
        self_sufficiency_pct=_normalize_zero(
            round(min(100.0, max(0.0, self_sufficiency)), 2)
        ),
        peak_import_kw=_normalize_zero(round(peak_import, 4)),
        grid_limit_breach_steps=grid_limit_breach_steps,
        max_import_utilization_pct=_normalize_zero(
            round(max(0.0, max_import_utilization_pct), 2)
        ),
        zero_export_window_steps=zero_export_window_steps,
        curtailed_during_zero_export_kwh=_normalize_zero(
            round(max(0.0, curtailed_during_zero_export_kwh), 4)
        ),
    )
