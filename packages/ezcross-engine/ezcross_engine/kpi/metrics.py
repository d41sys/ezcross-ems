"""
KPI metric functions — all pure, all accept/return plain Python types.

Migrated from:
  backend/app/services/optimization/kpi.py
  backend/app/services/calculations/kpi_suite.py
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Final

from ezcross_engine.data import CarbonIntensity, PricingSchedule
from ezcross_engine.results import HourlyDispatch, KPIs

# Grid emission factors (kg CO₂/kWh) — annual average by country (read-only)
_EMISSION_FACTORS: Mapping[str, float] = MappingProxyType(
    {
        "NL": 0.45,
        "SE": 0.09,
        "BE": 0.20,
        "DE": 0.40,
        "FR": 0.06,
        "ES": 0.25,
    }
)
_DEFAULT_EMISSION_FACTOR: Final[float] = 0.40
_DEFAULT_IMPORT_PRICE: Final[float] = 0.10
_DEFAULT_EXPORT_PRICE: Final[float] = 0.05


def _require_finite_float(
    value: object,
    *,
    name: str,
    min_value: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(
            f"{name} must be a real number (not bool), got {type(value).__name__}"
        )
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None and out < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {out!r}")
    return out


def _emission_factor(country: str) -> float:
    if not isinstance(country, str):
        raise TypeError(f"country must be a str, got {type(country).__name__}")
    code = country.strip().upper()
    if not code:
        raise ValueError("country must be a non-empty ISO country code")
    return _EMISSION_FACTORS.get(code, _DEFAULT_EMISSION_FACTOR)


def compute_kpis(
    dispatch: Sequence[HourlyDispatch],
    *,
    pricing: PricingSchedule | None = None,
    carbon: CarbonIntensity | None = None,
    country: str = "NL",
    baseline_peak_kw: float | None = None,
) -> KPIs:
    """Compute the full KPI suite from a dispatch schedule.

    Parameters
    ----------
    dispatch:
        Sequence of HourlyDispatch records (one per hour).
    pricing:
        Import/export tariff schedule. If None, defaults to 0.10 / 0.05 EUR/kWh.
    carbon:
        Hourly carbon intensity. If None, uses country annual average.
    country:
        ISO country code for default emission factor.
    baseline_peak_kw:
        Peak import without storage/optimisation. Used to compute
        ``peak_reduction_pct``. If None or 0, peak reduction is reported as 0.

    Returns
    -------
    KPIs
        Frozen KPI record.
    """
    if isinstance(dispatch, (str, bytes)) or not isinstance(dispatch, Sequence):
        raise TypeError(
            f"dispatch must be a sequence of HourlyDispatch, "
            f"got {type(dispatch).__name__}"
        )
    if len(dispatch) == 0:
        raise ValueError("dispatch is empty — cannot compute KPIs.")
    if pricing is not None:
        if not isinstance(pricing, PricingSchedule):
            raise TypeError(
                f"pricing must be a PricingSchedule or None, "
                f"got {type(pricing).__name__}"
            )
        for idx, price in enumerate(pricing.import_prices):
            _require_finite_float(price, name=f"pricing.import_prices[{idx}]")
        for idx, price in enumerate(pricing.export_prices):
            _require_finite_float(price, name=f"pricing.export_prices[{idx}]")
    if carbon is not None:
        if not isinstance(carbon, CarbonIntensity):
            raise TypeError(
                f"carbon must be a CarbonIntensity or None, got {type(carbon).__name__}"
            )
        for idx, factor in enumerate(carbon.values):
            _require_finite_float(factor, name=f"carbon.values[{idx}]", min_value=0.0)

    default_co2_factor = _emission_factor(country)
    baseline_peak: float | None = None
    if baseline_peak_kw is not None:
        baseline_peak = _require_finite_float(
            baseline_peak_kw, name="baseline_peak_kw", min_value=0.0
        )

    total_cost = 0.0
    total_import = 0.0
    total_export = 0.0
    total_pv = 0.0
    total_demand = 0.0
    total_bess_charge = 0.0
    total_bess_discharge = 0.0
    peak_import = 0.0
    total_co2 = 0.0

    for idx, d in enumerate(dispatch):
        if not isinstance(d, HourlyDispatch):
            raise TypeError(
                f"dispatch[{idx}] must be an HourlyDispatch, got {type(d).__name__}"
            )
        if isinstance(d.hour, bool) or not isinstance(d.hour, numbers.Integral):
            raise TypeError(
                f"dispatch[{idx}].hour must be an int (not bool), "
                f"got {type(d.hour).__name__}"
            )
        h = int(d.hour)
        if h < 0:
            raise ValueError(f"dispatch[{idx}].hour must be >= 0, got {h}")

        grid_import_kw = _require_finite_float(
            d.grid_import_kw, name=f"dispatch[{idx}].grid_import_kw", min_value=0.0
        )
        grid_export_kw = _require_finite_float(
            d.grid_export_kw, name=f"dispatch[{idx}].grid_export_kw", min_value=0.0
        )
        pv_kw = _require_finite_float(
            d.pv_kw, name=f"dispatch[{idx}].pv_kw", min_value=0.0
        )
        demand_kw = _require_finite_float(
            d.demand_kw, name=f"dispatch[{idx}].demand_kw", min_value=0.0
        )
        battery_charge_kw = _require_finite_float(
            d.battery_charge_kw,
            name=f"dispatch[{idx}].battery_charge_kw",
            min_value=0.0,
        )
        battery_discharge_kw = _require_finite_float(
            d.battery_discharge_kw,
            name=f"dispatch[{idx}].battery_discharge_kw",
            min_value=0.0,
        )
        _require_finite_float(
            d.battery_soc, name=f"dispatch[{idx}].battery_soc", min_value=0.0
        )

        # Electricity tariffs may legitimately be negative (e.g. wholesale surplus).
        imp_price = (
            _require_finite_float(
                pricing.import_prices[h], name=f"pricing.import_prices[{h}]"
            )
            if pricing is not None and h < len(pricing.import_prices)
            else _DEFAULT_IMPORT_PRICE
        )
        exp_price = (
            _require_finite_float(
                pricing.export_prices[h], name=f"pricing.export_prices[{h}]"
            )
            if pricing is not None and h < len(pricing.export_prices)
            else _DEFAULT_EXPORT_PRICE
        )
        co2_factor = (
            _require_finite_float(
                carbon.values[h], name=f"carbon.values[{h}]", min_value=0.0
            )
            if carbon is not None and h < len(carbon.values)
            else default_co2_factor
        )

        total_cost += grid_import_kw * imp_price - grid_export_kw * exp_price
        total_import += grid_import_kw
        total_export += grid_export_kw
        total_pv += pv_kw
        total_demand += demand_kw
        total_bess_charge += battery_charge_kw
        total_bess_discharge += battery_discharge_kw
        total_co2 += grid_import_kw * co2_factor
        peak_import = max(peak_import, grid_import_kw)

    for metric_name, metric_value in (
        ("total_cost_eur", total_cost),
        ("peak_import_kw", peak_import),
        ("grid_import_kwh", total_import),
        ("grid_export_kwh", total_export),
        ("pv_generation_kwh", total_pv),
        ("demand_kwh", total_demand),
        ("bess_charge_kwh", total_bess_charge),
        ("bess_discharge_kwh", total_bess_discharge),
        ("co2_kg", total_co2),
    ):
        _require_finite_float(metric_value, name=metric_name)

    # Self-consumption: share of PV used on-site (clamped to [0, total_pv])
    net_onsite_absorption = total_demand + total_bess_charge - total_bess_discharge
    pv_used_on_site = max(0.0, min(total_pv, net_onsite_absorption))
    sc = (
        min(100.0, max(0.0, pv_used_on_site / total_pv * 100.0))
        if total_pv > 0.0
        else 0.0
    )

    # Self-sufficiency: share of demand met by PV (clamped to [0, 100])
    ss = (
        min(100.0, max(0.0, pv_used_on_site / total_demand * 100.0))
        if total_demand > 0.0
        else 0.0
    )

    # Peak reduction: guarded against zero denominator and overflow
    if (
        baseline_peak is not None
        and baseline_peak > 0.0
        and peak_import < baseline_peak
    ):
        peak_reduction = (baseline_peak - peak_import) / baseline_peak * 100.0
    else:
        peak_reduction = 0.0

    return KPIs(
        total_cost_eur=round(total_cost, 4),
        peak_import_kw=round(peak_import, 4),
        grid_import_kwh=round(total_import, 4),
        grid_export_kwh=round(total_export, 4),
        pv_generation_kwh=round(total_pv, 4),
        self_consumption_pct=round(sc, 2),
        self_sufficiency_pct=round(ss, 2),
        co2_kg=round(total_co2, 4),
        peak_reduction_pct=round(min(100.0, max(0.0, peak_reduction)), 2),
    )
