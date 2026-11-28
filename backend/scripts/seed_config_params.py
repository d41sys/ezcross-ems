#!/usr/bin/env python3
"""Seed global config parameters. Safe to run multiple times (idempotent).

Usage:
    cd backend && .venv/bin/python scripts/seed_config_params.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

# Ensure the app package is importable from the project root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.config_parameter import ConfigParameter

# ---------------------------------------------------------------------------
# Global default parameters (key, value, description)
# ---------------------------------------------------------------------------

GLOBAL_PARAMS: list[tuple[str, Any, str]] = [
    # --- Costs ---
    ("costs.capex_eur_per_kw.solar_pv", 900.0, "Solar PV CAPEX (EUR/kW)"),
    ("costs.capex_eur_per_kw.battery", 400.0, "Battery CAPEX (EUR/kWh)"),
    ("costs.capex_eur_per_kw.heat_pump", 800.0, "Heat pump CAPEX (EUR/kW)"),
    ("costs.capex_eur_per_kw.ev_charger", 2000.0, "EV charger CAPEX (EUR/unit)"),
    ("costs.opex_fraction.solar_pv", 0.015, "Solar PV annual OPEX fraction"),
    ("costs.lifetime_years.solar_pv", 25, "Solar PV lifetime (years)"),
    ("costs.lifetime_years.battery", 15, "Battery lifetime (years)"),
    ("costs.discount_rate", 0.05, "Default discount rate for NPV"),
    # --- Sizing ---
    ("sizing.solar_yield_kwh_kwp", 950.0, "Default solar yield (kWh/kWp/year)"),
    ("sizing.roof_density_kwp_m2", 0.15, "Solar panel density (kWp/m²)"),
    # --- Heating ---
    ("heating.specific_loss.OFFICE", 1.8, "Office specific heat loss (W/m²K)"),
    ("heating.specific_loss.RESIDENTIAL", 1.5, "Residential heat loss (W/m²K)"),
    ("heating.t_set_default", 20.0, "Default indoor setpoint temperature (°C)"),
    ("heating.t_design.NL", -7.0, "NL design outdoor temperature (°C)"),
    # --- Electricity ---
    ("electricity.base_demand_w_m2.OFFICE", 20.0, "Office base demand (W/m²)"),
    ("electricity.base_demand_w_m2.RESIDENTIAL", 5.0, "Residential base demand (W/m²)"),
    # --- KPI ---
    ("kpi.emission_factor.NL", 0.389, "NL grid emission factor (kgCO2/kWh)"),
    ("kpi.emission_factor.SE", 0.013, "SE grid emission factor (kgCO2/kWh)"),
    ("kpi.emission_factor.BE", 0.167, "BE grid emission factor (kgCO2/kWh)"),
    ("kpi.npv_horizon_years", 10, "Default NPV analysis horizon (years)"),
    # --- PV Forecast ---
    ("forecast_pv.uncertainty", 0.15, "PV forecast uncertainty factor"),
    ("forecast_pv.system_loss", 0.14, "PV system loss factor"),
    # --- Tariffs ---
    ("tariffs.flat_import_eur_kwh.NL", 0.25, "NL flat import tariff (EUR/kWh)"),
    ("tariffs.flat_export_eur_kwh.NL", 0.08, "NL flat export tariff (EUR/kWh)"),
    # --- Geo ---
    ("geo.country_lat.NL", 52.1, "NL centroid latitude"),
    ("geo.country_lon.NL", 5.3, "NL centroid longitude"),
    ("geo.country_lat.SE", 62.0, "SE centroid latitude"),
    ("geo.country_lon.SE", 15.0, "SE centroid longitude"),
    ("geo.country_lat.BE", 50.5, "BE centroid latitude"),
    ("geo.country_lon.BE", 4.5, "BE centroid longitude"),
    # --- Weather ---
    (
        "weather.station_names.NL",
        ["Schiphol Airport", "De Bilt", "Rotterdam"],
        "NL weather stations",
    ),
    # --- Constants ---
    ("constants.hours_per_year", 8760, "Hours per year"),
]


async def seed_global_params() -> None:
    engine = create_async_engine(settings.DATABASE_URL, echo=False)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

    async with SessionLocal() as db:
        for key, value, description in GLOBAL_PARAMS:
            stmt = (
                pg_insert(ConfigParameter)
                .values(
                    scope="global",
                    scope_id=None,
                    key=key,
                    value_json=value,
                    description=description,
                )
                .on_conflict_do_nothing(constraint="uq_config_scope_key")
            )
            await db.execute(stmt)

        await db.commit()

    await engine.dispose()
    print(f"Seeded {len(GLOBAL_PARAMS)} global config parameters (idempotent).")


if __name__ == "__main__":
    asyncio.run(seed_global_params())
