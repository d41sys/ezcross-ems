"""Full KPI suite for DigiRES — Phase D.1–D.4.

Pure calculation module (no DB access, no side effects).
All functions are deterministic: dict in / dict out.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Grid emission factors (kgCO2/kWh) — EU average + country-specific
_EMISSION_FACTORS: dict[str, float] = {
    "NL": 0.389,
    "SE": 0.013,
    "BE": 0.167,
    "EU": 0.295,
}

_FALLBACK_EMISSION_FACTOR: float = 0.295  # EU average


def _emission_factor(country: str) -> float:
    """Return grid emission factor for the given country code (kgCO2/kWh)."""
    return _EMISSION_FACTORS.get(country.upper(), _FALLBACK_EMISSION_FACTOR)


def _round2(value: float) -> float:
    return round(value, 2)


def _round4(value: float) -> float:
    return round(value, 4)


# ---------------------------------------------------------------------------
# D.1  Energy KPIs
# ---------------------------------------------------------------------------


def _compute_energy_kpis(
    dispatch: list[dict[str, Any]],
    demand_forecast: list[float],
    pv_forecast_p50: list[float],
) -> dict[str, Any]:
    """Compute energy balance KPIs from hourly dispatch dicts."""
    grid_import_kwh = sum(d.get("grid_import_kw", 0.0) for d in dispatch)
    grid_export_kwh = sum(d.get("grid_export_kw", 0.0) for d in dispatch)
    peak_import_kw = max((d.get("grid_import_kw", 0.0) for d in dispatch), default=0.0)

    total_demand = sum(demand_forecast[: len(dispatch)])

    # Self-sufficiency: fraction of demand NOT covered by grid
    self_sufficiency_pct = (
        _round2(max(0.0, min(100.0, (1.0 - grid_import_kwh / total_demand) * 100.0)))
        if total_demand > 0.0
        else 0.0
    )

    # Self-consumption: fraction of PV actually used on-site (not exported)
    total_pv = sum(pv_forecast_p50[: len(dispatch)])
    pv_exported = grid_export_kwh
    pv_used = max(0.0, total_pv - pv_exported)
    self_consumption_pct = (
        _round2(max(0.0, min(100.0, (pv_used / total_pv) * 100.0)))
        if total_pv > 0.0
        else 0.0
    )

    # Battery cycles (if battery data present)
    battery_cycles: float | None = None
    total_charge_kwh = sum(d.get("battery_charge_kw", 0.0) for d in dispatch)
    # Use battery_soc on last entry as a proxy for capacity presence
    last_soc = dispatch[-1].get("battery_soc", 0.0) if dispatch else 0.0
    any_battery_active = any(
        d.get("battery_charge_kw", 0.0) > 0.0
        or d.get("battery_discharge_kw", 0.0) > 0.0
        for d in dispatch
    )
    if any_battery_active and last_soc > 0.0:
        # Estimate capacity from max observed SoC across all hours
        max_soc = max((d.get("battery_soc", 0.0) for d in dispatch), default=0.0)
        if max_soc > 0.0:
            battery_cycles = _round2(total_charge_kwh / max_soc)

    return {
        "self_sufficiency_pct": self_sufficiency_pct,
        "self_consumption_pct": self_consumption_pct,
        "grid_import_kwh": _round2(grid_import_kwh),
        "grid_export_kwh": _round2(grid_export_kwh),
        "peak_import_kw": _round2(peak_import_kw),
        "battery_cycles": battery_cycles,
    }


# ---------------------------------------------------------------------------
# D.2  Economic KPIs
# ---------------------------------------------------------------------------


def _compute_economic_kpis(
    dispatch: list[dict[str, Any]],
    demand_forecast: list[float],
    tariffs_import: list[float],
    tariffs_export: list[float],
    capex_eur: float,
    discount_rate: float,
    grid_import_kwh: float,
    npv_horizon_years: int = 10,
) -> dict[str, Any]:
    """Compute cost, payback, NPV, and LCOE KPIs."""
    n = len(dispatch)

    # Actual cost: sum(import * import_price - export * export_price)
    total_cost_eur = 0.0
    for h, d in enumerate(dispatch):
        imp_price = tariffs_import[h] if h < len(tariffs_import) else 0.0
        exp_price = tariffs_export[h] if h < len(tariffs_export) else 0.0
        total_cost_eur += d.get("grid_import_kw", 0.0) * imp_price
        total_cost_eur -= d.get("grid_export_kw", 0.0) * exp_price

    # Baseline cost: all demand from grid at import price (no PV, no battery)
    baseline_cost_eur = sum(
        demand_forecast[h] * (tariffs_import[h] if h < len(tariffs_import) else 0.0)
        for h in range(min(n, len(demand_forecast)))
    )

    savings_eur = baseline_cost_eur - total_cost_eur
    grid_savings_eur_pct = (
        _round2((savings_eur / baseline_cost_eur) * 100.0)
        if baseline_cost_eur > 0.0
        else 0.0
    )

    # Simple payback (years)
    simple_payback_years: float | None = None
    if savings_eur > 0.0:
        # Annualise 24h savings to yearly (8760h)
        annual_savings = savings_eur * (8760.0 / max(1, n))
        simple_payback_years = (
            _round2(capex_eur / annual_savings) if annual_savings > 0.0 else None
        )

    # NPV over npv_horizon_years (annualised)
    annual_savings_for_npv = savings_eur * (8760.0 / max(1, n))
    npv_eur = -capex_eur
    for year in range(1, npv_horizon_years + 1):
        npv_eur += annual_savings_for_npv / ((1.0 + discount_rate) ** year)
    npv_eur = _round2(npv_eur)

    # LCOE: total_cost / total_demand
    total_demand = sum(demand_forecast[:n])
    lcoe_eur_kwh = _round4(total_cost_eur / total_demand) if total_demand > 0.0 else 0.0

    return {
        "total_cost_eur": _round2(total_cost_eur),
        "grid_savings_eur_pct": grid_savings_eur_pct,
        "simple_payback_years": simple_payback_years,
        "npv_eur": npv_eur,
        "lcoe_eur_kwh": lcoe_eur_kwh,
    }


# ---------------------------------------------------------------------------
# D.3  Environmental KPIs
# ---------------------------------------------------------------------------


def _compute_environmental_kpis(
    grid_import_kwh: float,
    demand_forecast: list[float],
    dispatch_len: int,
    country: str,
    tariffs_import: list[float],
) -> dict[str, Any]:
    """Compute CO2 and renewable share KPIs."""
    ef = _emission_factor(country)
    co2_emissions_kg = _round2(grid_import_kwh * ef)

    # Baseline: all demand from grid
    total_demand = sum(demand_forecast[:dispatch_len])
    baseline_import = sum(
        demand_forecast[h] for h in range(min(dispatch_len, len(demand_forecast)))
    )
    co2_savings_kg = _round2(baseline_import * ef - co2_emissions_kg)

    renewable_share_pct = (
        _round2(max(0.0, min(100.0, (1.0 - grid_import_kwh / total_demand) * 100.0)))
        if total_demand > 0.0
        else 0.0
    )

    return {
        "co2_emissions_kg": co2_emissions_kg,
        "co2_savings_kg": co2_savings_kg,
        "renewable_share_pct": renewable_share_pct,
    }


# ---------------------------------------------------------------------------
# D.4  Operational KPIs
# ---------------------------------------------------------------------------


def _compute_operational_kpis(
    dispatch: list[dict[str, Any]],
    algorithm: str,
    solve_time_s: float,
    forecast_mape_pct: float | None,
) -> dict[str, Any]:
    """Compute algorithm / operational KPIs."""
    end_of_day_soc_pct: float | None = None
    if dispatch:
        last_soc = dispatch[-1].get("battery_soc", None)
        if last_soc is not None and last_soc > 0.0:
            # Express SoC as pct of max SoC in the horizon
            max_soc = max((d.get("battery_soc", 0.0) for d in dispatch), default=0.0)
            if max_soc > 0.0:
                end_of_day_soc_pct = _round2(last_soc / max_soc * 100.0)

    return {
        "algorithm": algorithm,
        "solve_time_s": _round2(solve_time_s),
        "forecast_mape_pct": (
            _round2(forecast_mape_pct) if forecast_mape_pct is not None else None
        ),
        "end_of_day_soc_pct": end_of_day_soc_pct,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def compute_full_kpi_suite(
    dispatch: list[dict[str, Any]],
    pv_forecast_p50: list[float],
    demand_forecast: list[float],
    tariffs_import: list[float],
    tariffs_export: list[float],
    capex_eur: float,
    discount_rate: float,
    project_lifetime_years: int,
    country: str,
    algorithm: str,
    solve_time_s: float,
    forecast_mape_pct: float | None,
    config: CalculationConfig | None = None,
    transformer_capacity_kw: float
    | None = None,  # reserved for future grid-constraint KPIs
) -> dict[str, Any]:
    """Compute the full KPI suite from hourly dispatch data.

    This is a pure function -- no DB access, no side effects.

    Args:
        dispatch: List of HourlyDispatch-compatible dicts from an optimization
            solution. Each dict must contain at minimum the keys:
            grid_import_kw, grid_export_kw, battery_charge_kw,
            battery_discharge_kw, battery_soc, pv_kw.
        pv_forecast_p50: Hourly PV generation (P50) in kWh.
        demand_forecast: Hourly total electricity demand in kWh.
        tariffs_import: Hourly import electricity tariff in EUR/kWh.
        tariffs_export: Hourly export electricity tariff in EUR/kWh.
        capex_eur: Capital expenditure of the system in EUR.
        discount_rate: Annual discount rate (e.g. 0.05 for 5%).
        project_lifetime_years: Lifetime used for economic calculations
            (currently passed through; NPV uses 10-year fixed horizon).
        country: ISO-2 country code for emission factor lookup (e.g. "NL").
        algorithm: Name of the optimization algorithm used.
        solve_time_s: Wall-clock solve time in seconds.
        forecast_mape_pct: Mean absolute percentage error of the PV forecast,
            or None if unavailable.

    Returns:
        Flat dict with all KPI keys. All float values are rounded to 2
        decimals (LCOE to 4).
    """
    if not dispatch:
        return {
            "self_sufficiency_pct": 0.0,
            "self_consumption_pct": 0.0,
            "grid_import_kwh": 0.0,
            "grid_export_kwh": 0.0,
            "peak_import_kw": 0.0,
            "battery_cycles": None,
            "total_cost_eur": 0.0,
            "grid_savings_eur_pct": 0.0,
            "simple_payback_years": None,
            "npv_eur": _round2(-capex_eur),
            "lcoe_eur_kwh": 0.0,
            "co2_emissions_kg": 0.0,
            "co2_savings_kg": 0.0,
            "renewable_share_pct": 0.0,
            "algorithm": algorithm,
            "solve_time_s": _round2(solve_time_s),
            "forecast_mape_pct": (
                _round2(forecast_mape_pct) if forecast_mape_pct is not None else None
            ),
            "end_of_day_soc_pct": None,
        }

    energy = _compute_energy_kpis(dispatch, demand_forecast, pv_forecast_p50)

    # Read configurable NPV horizon (default 10 years)
    npv_horizon: int = 10
    if config:
        kpi_cfg = config.get("kpi", {})
        npv_horizon = int(kpi_cfg.get("npv_horizon_years", 10) if kpi_cfg else 10)

    economic = _compute_economic_kpis(
        dispatch=dispatch,
        demand_forecast=demand_forecast,
        tariffs_import=tariffs_import,
        tariffs_export=tariffs_export,
        capex_eur=capex_eur,
        discount_rate=discount_rate,
        grid_import_kwh=energy["grid_import_kwh"],
        npv_horizon_years=npv_horizon,
    )

    environmental = _compute_environmental_kpis(
        grid_import_kwh=energy["grid_import_kwh"],
        demand_forecast=demand_forecast,
        dispatch_len=len(dispatch),
        country=country,
        tariffs_import=tariffs_import,
    )

    operational = _compute_operational_kpis(
        dispatch=dispatch,
        algorithm=algorithm,
        solve_time_s=solve_time_s,
        forecast_mape_pct=forecast_mape_pct,
    )

    return {**energy, **economic, **environmental, **operational}
