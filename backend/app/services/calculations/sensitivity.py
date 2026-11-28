"""
Sensitivity analysis: vary key parameters and measure KPI impact.
All pure functions.
"""

from __future__ import annotations

from app.services.calculations.costs import calc_npv


def sensitivity_analysis(
    base_capex: float,
    base_annual_revenue: float,
    base_annual_opex: float,
    discount_rate: float = 0.05,
    lifetime_years: int = 20,
) -> dict[str, object]:
    """
    Vary each parameter by +/-20% and measure NPV impact.
    Returns dict with parameter names -> list of (variation_pct, npv) tuples.
    """
    base_npv = calc_npv(
        base_capex, base_annual_revenue, base_annual_opex, discount_rate, lifetime_years
    )
    variations = [-0.30, -0.20, -0.10, 0.0, 0.10, 0.20, 0.30]

    results: dict[str, list[dict[str, float]]] = {}

    # Vary energy price (revenue proxy)
    revenue_series: list[dict[str, float]] = []
    for v in variations:
        npv = calc_npv(
            base_capex,
            base_annual_revenue * (1 + v),
            base_annual_opex,
            discount_rate,
            lifetime_years,
        )
        revenue_series.append({"variation_pct": v * 100, "npv_eur": round(npv, 0)})
    results["energy_price"] = revenue_series

    # Vary CAPEX
    capex_series: list[dict[str, float]] = []
    for v in variations:
        npv = calc_npv(
            base_capex * (1 + v),
            base_annual_revenue,
            base_annual_opex,
            discount_rate,
            lifetime_years,
        )
        capex_series.append({"variation_pct": v * 100, "npv_eur": round(npv, 0)})
    results["capex"] = capex_series

    # Vary discount rate (add absolute delta of up to +/-2%)
    rate_series: list[dict[str, float]] = []
    rate_deltas = [-0.02, -0.01, 0.0, 0.01, 0.02]
    for delta in rate_deltas:
        r = max(0.001, discount_rate + delta)
        npv = calc_npv(
            base_capex, base_annual_revenue, base_annual_opex, r, lifetime_years
        )
        rate_series.append({"variation_pct": delta * 100, "npv_eur": round(npv, 0)})
    results["discount_rate"] = rate_series

    # Tornado: NPV sensitivity range for each parameter at +/-20%
    tornado: list[dict[str, object]] = []
    for param, series in results.items():
        low = next(
            (s["npv_eur"] for s in series if abs(s["variation_pct"] + 20) < 1), base_npv
        )
        high = next(
            (s["npv_eur"] for s in series if abs(s["variation_pct"] - 20) < 1), base_npv
        )
        tornado.append(
            {
                "parameter": param,
                "low_npv": low,
                "high_npv": high,
                "base_npv": round(base_npv, 0),
            }
        )
    tornado.sort(
        key=lambda x: abs(float(x["high_npv"]) - float(x["low_npv"])),  # type: ignore[arg-type]
        reverse=True,
    )

    return {"series": results, "tornado": tornado, "base_npv": round(base_npv, 0)}
