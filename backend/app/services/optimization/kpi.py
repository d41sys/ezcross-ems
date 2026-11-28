"""KPI computation helpers for the optimization engine.

Pure functions — no DB access, no side effects.
"""

from app.services.optimization.schemas import HourlyDispatch, KPIs, TariffSchedule


def compute_kpis(
    dispatch: list[HourlyDispatch],
    tariffs: TariffSchedule,
    pv_forecast: list[float],
) -> KPIs:
    """Derive KPIs from a completed hourly dispatch schedule.

    Args:
        dispatch: Hourly dispatch decisions (length == horizon_hours).
        tariffs: Import/export price schedule aligned to dispatch.
        pv_forecast: Hourly PV generation forecast (kWh) aligned to dispatch.

    Returns:
        Immutable KPIs object.
    """
    total_import_kwh = 0.0
    total_export_kwh = 0.0
    total_cost_eur = 0.0
    total_pv_generated = sum(pv_forecast[: len(dispatch)])
    pv_used_directly = 0.0
    peak_import = 0.0

    for h, disp in enumerate(dispatch):
        imp_price = tariffs.import_prices[h] if h < len(tariffs.import_prices) else 0.0
        exp_price = tariffs.export_prices[h] if h < len(tariffs.export_prices) else 0.0

        total_import_kwh += disp.grid_import_kw
        total_export_kwh += disp.grid_export_kw
        total_cost_eur += disp.grid_import_kw * imp_price
        total_cost_eur -= disp.grid_export_kw * exp_price
        peak_import = max(peak_import, disp.grid_import_kw)

        # PV directly consumed = PV not exported and not used to charge battery
        pv_direct = max(0.0, disp.pv_kw - disp.grid_export_kw)
        pv_used_directly += pv_direct

    # Self-consumption: share of PV that was used on-site (not exported)
    self_consumption = (
        (pv_used_directly / total_pv_generated * 100.0)
        if total_pv_generated > 0.0
        else 100.0
    )
    # Self-sufficiency: share of demand met without grid import
    demand_served = total_import_kwh + total_pv_generated
    self_sufficiency = (
        ((demand_served - total_import_kwh) / demand_served * 100.0)
        if demand_served > 0.0
        else 100.0
    )

    return KPIs(
        total_cost_eur=round(total_cost_eur, 4),
        grid_import_kwh=round(total_import_kwh, 4),
        grid_export_kwh=round(total_export_kwh, 4),
        self_consumption_pct=round(min(100.0, max(0.0, self_consumption)), 2),
        self_sufficiency_pct=round(min(100.0, max(0.0, self_sufficiency)), 2),
        peak_import_kw=round(peak_import, 4),
    )
