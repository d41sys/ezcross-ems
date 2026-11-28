"""
KPI metric functions — all pure, all accept/return plain Python types.

Migrated from:
  backend/app/services/optimization/kpi.py
  backend/app/services/calculations/kpi_suite.py
"""

from __future__ import annotations

from ezcross_engine.data import CarbonIntensity, PricingSchedule
from ezcross_engine.results import HourlyDispatch, KPIs

# Grid emission factors (kg CO₂/kWh) — annual average by country
_EMISSION_FACTORS: dict[str, float] = {
    "NL": 0.45,
    "SE": 0.09,
    "BE": 0.20,
    "DE": 0.40,
    "FR": 0.06,
    "ES": 0.25,
}
_DEFAULT_EMISSION_FACTOR = 0.40


def _emission_factor(country: str) -> float:
    return _EMISSION_FACTORS.get(country.upper(), _DEFAULT_EMISSION_FACTOR)


def compute_kpis(
    dispatch: tuple[HourlyDispatch, ...],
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
        Tuple of HourlyDispatch records (one per hour).
    pricing:
        Import/export tariff schedule. If None, defaults to 0.10 / 0.05 EUR/kWh.
    carbon:
        Hourly carbon intensity. If None, uses country annual average.
    country:
        ISO country code for default emission factor.
    baseline_peak_kw:
        Peak import without storage/optimisation. Used to compute
        ``peak_reduction_pct``. If None, peak reduction is reported as 0.

    Returns
    -------
    KPIs
        Frozen KPI record.

    Notes
    -----
    Full implementation will be enriched during migration from the backend
    kpi_suite. Stub computes the core 8 metrics.
    """
    n = len(dispatch)
    if n == 0:
        raise ValueError("dispatch is empty — cannot compute KPIs.")

    default_import_price = 0.10
    default_export_price = 0.05

    total_cost = 0.0
    total_import = 0.0
    total_export = 0.0
    total_pv = 0.0
    total_demand = 0.0
    total_bess_charge = 0.0
    total_bess_discharge = 0.0
    peak_import = 0.0
    total_co2 = 0.0

    for d in dispatch:
        h = d.hour
        imp_price = (
            pricing.import_prices[h] if pricing and h < len(pricing.import_prices)
            else default_import_price
        )
        exp_price = (
            pricing.export_prices[h] if pricing and h < len(pricing.export_prices)
            else default_export_price
        )
        co2_factor = (
            carbon.values[h] if carbon and h < len(carbon.values)
            else _emission_factor(country)
        )

        total_cost += d.grid_import_kw * imp_price - d.grid_export_kw * exp_price
        total_import += d.grid_import_kw
        total_export += d.grid_export_kw
        total_pv += d.pv_kw
        total_demand += d.demand_kw
        total_bess_charge += d.battery_charge_kw
        total_bess_discharge += d.battery_discharge_kw
        total_co2 += d.grid_import_kw * co2_factor
        peak_import = max(peak_import, d.grid_import_kw)

    # Self-consumption: share of PV used on-site
    pv_used_on_site = min(total_pv, total_demand + total_bess_charge - total_bess_discharge)
    sc = pv_used_on_site / total_pv * 100.0 if total_pv > 0 else 0.0

    # Self-sufficiency: share of demand met by PV
    ss = pv_used_on_site / total_demand * 100.0 if total_demand > 0 else 0.0

    peak_reduction = (
        (baseline_peak_kw - peak_import) / baseline_peak_kw * 100.0
        if baseline_peak_kw and baseline_peak_kw > 0
        else 0.0
    )

    return KPIs(
        total_cost_eur=round(total_cost, 4),
        peak_import_kw=round(peak_import, 4),
        grid_import_kwh=round(total_import, 4),
        grid_export_kwh=round(total_export, 4),
        pv_generation_kwh=round(total_pv, 4),
        self_consumption_pct=round(min(sc, 100.0), 2),
        self_sufficiency_pct=round(min(ss, 100.0), 2),
        co2_kg=round(total_co2, 4),
        peak_reduction_pct=round(max(0.0, peak_reduction), 2),
    )
