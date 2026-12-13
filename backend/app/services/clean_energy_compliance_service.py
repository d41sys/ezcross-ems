"""Service layer for EU Regulatory Readiness & 24/7 Clean-Energy Compliance Studio.

Orchestrates DB environment hydration (strictly owner-scoped) and invokes the
pure calculation modules:
- ``epbd_sri_assessment`` (EPBD 2024/1275 & EU 2020/2155 SRI)
- ``corporate_goo_portfolio`` (24/7 hourly CFE & EU RFNBO GoO matching)
- ``ppa_hedging_settlement`` (EFET PPA & EU EMD 2024/1711 Two-Way CfD risk)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, BuildingType
from app.models.environment import Environment
from app.schemas.clean_energy_compliance import (
    EnvironmentHydrationInfo,
    EpbdPresetLiteral,
    EpbdSriRequest,
    EpbdSriResponse,
    EpbdSriSummary,
    HourlyGooPresetLiteral,
    HourlyGooRequest,
    HourlyGooResponse,
    PpaHedgePresetLiteral,
    PpaHedgeRequest,
    PpaHedgeResponse,
    SriCatalogueResponse,
    SriMethodLiteral,
    SriServiceStateInput,
)
from app.services.calculations.corporate_goo_portfolio import (
    evaluate_corporate_goo_portfolio,
)
from app.services.calculations.epbd_sri_assessment import (
    calculate_epbd_sri_assessment,
    get_sri_service_catalogue,
)
from app.services.calculations.ppa_hedging_settlement import (
    compute_renewable_capture_metrics,
    evaluate_ppa_hedging_portfolio,
)

COUNTRY_TO_BIDDING_ZONE: dict[str, str] = {
    "NL": "NL",
    "SE": "SE3",
    "BE": "BE",
}

COUNTRY_TO_EPBD_PRESET: dict[str, EpbdPresetLiteral] = {
    "NL": "nl_campus",
    "SE": "se_office",
    "BE": "be_industrial",
}

COUNTRY_TO_GOO_PRESET: dict[str, HourlyGooPresetLiteral] = {
    "NL": "nl_campus_247",
    "SE": "se_nordic_247",
    "BE": "be_industrial_247",
}

KW_PER_MW: float = 1000.0
KWH_PER_MWH: float = 1000.0


class CleanEnergyComplianceError(Exception):
    """Base domain error raised by the clean-energy compliance service."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class EnvironmentNotFoundError(CleanEnergyComplianceError):
    """Raised when an environment does not exist or belongs to another user."""

    status_code = 404


class ComplianceValidationError(CleanEnergyComplianceError):
    """Raised when pure calculation modules reject invalid domain inputs."""

    status_code = 422


def kw_to_mw(power_kw: float) -> float:
    """Convert power from kW (DB asset unit) to MW (GoO/PPA calculation unit)."""
    return power_kw / KW_PER_MW


def kwh_to_mwh(energy_kwh: float) -> float:
    """Convert energy from kWh (DB asset unit) to MWh (GoO/PPA calculation unit)."""
    return energy_kwh / KWH_PER_MWH


def map_country_to_bidding_zone(country: str) -> str:
    """Map an ISO country code to its default European bidding zone."""
    return COUNTRY_TO_BIDDING_ZONE.get(country.upper(), country.upper())


@dataclass(frozen=True)
class _HydratedEnvironment:
    environment: Environment
    buildings: list[Building]
    assets: list[Asset]
    info: EnvironmentHydrationInfo


async def _load_owned_environment(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> _HydratedEnvironment:
    """Load an Environment with its buildings and assets, enforcing owner scope."""
    env_result = await db.execute(
        select(Environment).where(
            Environment.id == environment_id,
            Environment.user_id == user_id,
        )
    )
    env = env_result.scalar_one_or_none()
    if env is None:
        raise EnvironmentNotFoundError(f"Environment {environment_id} not found")

    buildings_result = await db.execute(
        select(Building)
        .where(Building.environment_id == env.id)
        .order_by(Building.id.asc())
    )
    buildings = list(buildings_result.scalars().all())

    assets_result = await db.execute(
        select(Asset).where(Asset.environment_id == env.id).order_by(Asset.id.asc())
    )
    assets = list(assets_result.scalars().all())

    country = str(env.country.value if hasattr(env.country, "value") else env.country)
    bidding_zone = map_country_to_bidding_zone(country)

    total_floor_area = math.fsum(max(0.0, float(b.floor_area_m2)) for b in buildings)
    solar_pv_kw = math.fsum(
        max(0.0, float(a.capacity_kw))
        for a in assets
        if a.asset_type == AssetType.SOLAR_PV
    )
    battery_power_kw = math.fsum(
        max(0.0, float(a.capacity_kw))
        for a in assets
        if a.asset_type == AssetType.BATTERY
    )
    battery_energy_kwh = math.fsum(
        max(
            0.0,
            float(a.storage_kwh)
            if a.storage_kwh is not None
            else float(a.capacity_kw) * 2.0,
        )
        for a in assets
        if a.asset_type == AssetType.BATTERY
    )
    ev_charger_count = sum(1 for a in assets if a.asset_type == AssetType.EV_CHARGER)

    info = EnvironmentHydrationInfo(
        environment_id=env.id,
        environment_name=env.name,
        country=country,
        bidding_zone=bidding_zone,
        building_count=len(buildings),
        total_floor_area_m2=round(total_floor_area, 2),
        solar_pv_kw=round(solar_pv_kw, 3),
        solar_pv_mw=round(kw_to_mw(solar_pv_kw), 6),
        battery_power_kw=round(battery_power_kw, 3),
        battery_power_mw=round(kw_to_mw(battery_power_kw), 6),
        battery_energy_kwh=round(battery_energy_kwh, 3),
        battery_energy_mwh=round(kwh_to_mwh(battery_energy_kwh), 6),
        ev_charger_count=ev_charger_count,
        notes=[],
    )
    return _HydratedEnvironment(
        environment=env,
        buildings=buildings,
        assets=assets,
        info=info,
    )


# ---------------------------------------------------------------------------
# Deterministic Sample Scenario Builders (NL / SE / BE)
# ---------------------------------------------------------------------------


def _build_epbd_preset(preset: EpbdPresetLiteral) -> dict[str, Any]:
    """Return a physically plausible, deterministic EU EPBD/SRI sample payload."""
    if preset == "se_office":
        return {
            "sri": {
                "method": "A",
                "country": "SE",
                "building_type": "non_residential",
                "service_states": {
                    "H-1a": 2,
                    "H-1d": 1,
                    "H-2a": 2,
                    "H-4": 1,
                    "DHW-1a": 1,
                    "DHW-3": 1,
                    "C-1a": 1,
                    "C-1d": 1,
                    "C-2a": 1,
                    "C-4": 0,
                    "V-1a": 2,
                    "V-3": 2,
                    "V-6": 2,
                    "L-1a": 2,
                    "L-2": 2,
                    "DE-1": 1,
                    "DE-2": 1,
                    "E-2": 2,
                    "E-3": 1,
                    "E-4": 1,
                    "EV-15": 1,
                    "EV-16": 0,
                    "EV-17": 1,
                    "MC-4": 1,
                    "MC-13": 2,
                    "MC-25": 1,
                    "MC-30": 1,
                },
            },
            "epbd_compliance": {
                "building_category": "existing_public_non_residential",
                "assessment_year": 2026,
                "useful_floor_area_m2": 4200.0,
                "hvac_rated_output_kw": 310.0,
                "is_solar_ready": True,
                "has_solar_installation": True,
                "installed_solar_kwp": 95.0,
                "parking_spaces": 40,
                "ev_charging_points": 4,
                "ev_pre_cabled_spaces": 10,
                "ev_ducting_spaces": 12,
                "is_office_building": True,
                "on_site_fossil_co2_kg_per_m2_yr": 0.0,
                "total_primary_energy_kwh_per_m2_yr": 58.0,
            },
            "retrofits": {
                "budget_eur": 70000.0,
                "packages": [
                    {
                        "package_id": "bacs_supervisory",
                        "name": "Art. 13 BACS Fault Detection & Supervisory Hub",
                        "capex_eur": 24000.0,
                        "annual_energy_savings_eur": 6200.0,
                        "service_upgrades": {"MC-4": 2, "MC-13": 3, "MC-30": 2},
                    },
                    {
                        "package_id": "district_heat_flex",
                        "name": "Hydronic Balancing & District Heating Flexibility",
                        "capex_eur": 19500.0,
                        "annual_energy_savings_eur": 5100.0,
                        "service_upgrades": {"H-1a": 3, "H-1d": 3, "H-4": 3},
                    },
                    {
                        "package_id": "smart_ev_fleet",
                        "name": "Smart EV Load Balancing & Fleet Telemetry",
                        "capex_eur": 16000.0,
                        "annual_energy_savings_eur": 2800.0,
                        "service_upgrades": {"EV-15": 3, "EV-16": 2, "EV-17": 2},
                    },
                    {
                        "package_id": "bess_self_consumption",
                        "name": "PV + BESS Self-Consumption & Grid Signal Dispatch",
                        "capex_eur": 38000.0,
                        "annual_energy_savings_eur": 7400.0,
                        "service_upgrades": {"E-2": 4, "E-3": 3, "E-4": 3, "MC-25": 3},
                    },
                    {
                        "package_id": "ventilation_iaq_daylight",
                        "name": "Demand-Controlled Ventilation & Daylight Dimming",
                        "capex_eur": 14500.0,
                        "annual_energy_savings_eur": 3600.0,
                        "service_upgrades": {"V-1a": 4, "V-6": 4, "L-2": 4},
                    },
                ],
            },
        }

    if preset == "be_industrial":
        return {
            "sri": {
                "method": "A",
                "country": "BE",
                "building_type": "non_residential",
                "service_states": {
                    "H-1a": 1,
                    "H-1d": 1,
                    "H-2a": 1,
                    "H-4": 0,
                    "DHW-1a": 1,
                    "DHW-3": 0,
                    "C-1a": 1,
                    "C-1d": 1,
                    "C-2a": 1,
                    "C-4": 0,
                    "V-1a": 1,
                    "V-3": 1,
                    "V-6": 1,
                    "L-1a": 1,
                    "L-2": 1,
                    "DE-1": 0,
                    "DE-2": 0,
                    "E-2": 2,
                    "E-3": 1,
                    "E-4": 1,
                    "EV-15": 1,
                    "EV-16": 0,
                    "EV-17": 0,
                    "MC-4": 1,
                    "MC-13": 1,
                    "MC-25": 0,
                    "MC-30": 0,
                },
            },
            "epbd_compliance": {
                "building_category": "existing_non_residential",
                "assessment_year": 2026,
                "useful_floor_area_m2": 8800.0,
                "hvac_rated_output_kw": 540.0,
                "is_solar_ready": True,
                "has_solar_installation": True,
                "installed_solar_kwp": 320.0,
                "parking_spaces": 85,
                "ev_charging_points": 6,
                "ev_pre_cabled_spaces": 14,
                "ev_ducting_spaces": 22,
                "is_office_building": False,
                "on_site_fossil_co2_kg_per_m2_yr": 6.5,
                "total_primary_energy_kwh_per_m2_yr": 86.0,
            },
            "retrofits": {
                "budget_eur": 110000.0,
                "packages": [
                    {
                        "package_id": "bacs_industrial",
                        "name": "Art. 13 Industrial BACS & Fault Diagnostics Suite",
                        "capex_eur": 34000.0,
                        "annual_energy_savings_eur": 9800.0,
                        "service_upgrades": {"MC-4": 2, "MC-13": 3, "MC-30": 2},
                    },
                    {
                        "package_id": "hvac_hydronic_flex",
                        "name": "Hydronic Balancing & Thermal Peak Shaving",
                        "capex_eur": 29000.0,
                        "annual_energy_savings_eur": 8400.0,
                        "service_upgrades": {
                            "H-1a": 3,
                            "H-1d": 3,
                            "H-4": 3,
                            "C-4": 3,
                        },
                    },
                    {
                        "package_id": "pv_bess_ems",
                        "name": "320 kWp PV + Storage EMS & Grid Integration",
                        "capex_eur": 46000.0,
                        "annual_energy_savings_eur": 12500.0,
                        "service_upgrades": {
                            "E-2": 4,
                            "E-3": 4,
                            "E-4": 3,
                            "MC-25": 3,
                        },
                    },
                    {
                        "package_id": "ev_depot_smart",
                        "name": "Fleet Depot Smart EV Charging & V1G Control",
                        "capex_eur": 24000.0,
                        "annual_energy_savings_eur": 4100.0,
                        "service_upgrades": {"EV-15": 3, "EV-16": 2, "EV-17": 2},
                    },
                    {
                        "package_id": "lighting_vent_retrofit",
                        "name": "Occupancy Lighting & Free-Cooling Ventilation",
                        "capex_eur": 21000.0,
                        "annual_energy_savings_eur": 6200.0,
                        "service_upgrades": {"L-1a": 3, "L-2": 3, "V-1a": 3, "V-3": 3},
                    },
                ],
            },
        }

    # Default: nl_campus (Eindhoven Innovation Campus)
    return {
        "sri": {
            "method": "A",
            "country": "NL",
            "building_type": "non_residential",
            "service_states": {
                "H-1a": 2,
                "H-1d": 1,
                "H-2a": 2,
                "H-4": 1,
                "DHW-1a": 1,
                "DHW-3": 1,
                "C-1a": 2,
                "C-1d": 1,
                "C-2a": 1,
                "C-4": 1,
                "V-1a": 2,
                "V-3": 1,
                "V-6": 1,
                "L-1a": 2,
                "L-2": 1,
                "DE-1": 1,
                "DE-2": 0,
                "E-2": 2,
                "E-3": 1,
                "E-4": 1,
                "EV-15": 2,
                "EV-16": 0,
                "EV-17": 1,
                "MC-4": 1,
                "MC-13": 2,
                "MC-25": 1,
                "MC-30": 0,
            },
        },
        "epbd_compliance": {
            "building_category": "existing_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 6500.0,
            "hvac_rated_output_kw": 420.0,
            "is_solar_ready": True,
            "has_solar_installation": True,
            "installed_solar_kwp": 180.0,
            "parking_spaces": 60,
            "ev_charging_points": 4,
            "ev_pre_cabled_spaces": 12,
            "ev_ducting_spaces": 18,
            "is_office_building": True,
            "on_site_fossil_co2_kg_per_m2_yr": 4.2,
            "total_primary_energy_kwh_per_m2_yr": 74.0,
        },
        "retrofits": {
            "budget_eur": 85000.0,
            "packages": [
                {
                    "package_id": "bacs_core",
                    "name": "Art. 13 BACS Platform & Fault Detection Upgrade",
                    "capex_eur": 26000.0,
                    "annual_energy_savings_eur": 7800.0,
                    "service_upgrades": {"MC-4": 2, "MC-13": 3, "MC-30": 2},
                },
                {
                    "package_id": "hydronic_flex",
                    "name": "Automatic Hydronic Balancing & Thermal Flexibility",
                    "capex_eur": 22000.0,
                    "annual_energy_savings_eur": 6400.0,
                    "service_upgrades": {"H-1a": 3, "H-1d": 3, "H-4": 3, "C-4": 3},
                },
                {
                    "package_id": "pv_bess_self_consumption",
                    "name": "Campus PV + BESS Self-Consumption & Grid Dispatch",
                    "capex_eur": 39000.0,
                    "annual_energy_savings_eur": 9600.0,
                    "service_upgrades": {"E-2": 4, "E-3": 4, "E-4": 3, "MC-25": 3},
                },
                {
                    "package_id": "smart_ev_v2g",
                    "name": "Smart & Bidirectional EV Campus Charging",
                    "capex_eur": 19000.0,
                    "annual_energy_savings_eur": 3500.0,
                    "service_upgrades": {"EV-15": 4, "EV-16": 2, "EV-17": 2},
                },
                {
                    "package_id": "daylight_iaq_controls",
                    "name": "Daylight Dimming, Solar Shading & IAQ Ventilation",
                    "capex_eur": 17500.0,
                    "annual_energy_savings_eur": 4900.0,
                    "service_upgrades": {
                        "L-1a": 3,
                        "L-2": 4,
                        "DE-1": 3,
                        "V-1a": 4,
                        "V-6": 4,
                    },
                },
            ],
        },
    }


def _generate_diurnal_series(
    horizon: int,
    *,
    base_load_mw: float,
    peak_load_mw: float,
    pv_peak_mw: float,
    wind_peak_mw: float,
    base_price_eur_mwh: float,
    peak_price_eur_mwh: float,
    phase_offset: int = 0,
    include_negative_streak: bool = False,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Generate deterministic multi-day load, PV, wind, and wholesale price series."""
    load_mw: list[float] = []
    pv_mw: list[float] = []
    wind_mw: list[float] = []
    prices: list[float] = []

    for step in range(horizon):
        hour = step % 24
        day = step // 24
        is_weekend = (day % 7) in (5, 6)

        # Commercial / campus load: lower overnight and on weekends, busy 08:00-18:00
        diurnal_load = max(
            0.0, 0.5 * (1.0 - math.cos(2.0 * math.pi * (hour - 3) / 24.0))
        )
        weekend_factor = 0.72 if is_weekend else 1.0
        load_val = (
            base_load_mw + (peak_load_mw - base_load_mw) * (diurnal_load**1.3)
        ) * weekend_factor
        load_mw.append(round(max(0.05, load_val), 4))

        # Solar PV bell curve between 06:00 and 19:00 with multi-day weather modulation
        if 6 <= hour <= 19:
            solar_shape = max(0.0, math.sin(math.pi * (hour - 6) / 13.0)) ** 1.6
            weather_mod = 0.78 + 0.22 * math.cos(0.9 * (day + phase_offset))
            pv_val = pv_peak_mw * solar_shape * weather_mod
        else:
            pv_val = 0.0
        pv_mw.append(round(max(0.0, pv_val), 4))

        # Wind generation: synoptic wave + nocturnal breeze
        wind_wave = (
            0.45
            + 0.35 * math.sin(2.0 * math.pi * (step + 5 + phase_offset * 3) / 52.0)
            + 0.20 * math.cos(2.0 * math.pi * (hour - 22) / 24.0)
        )
        wind_val = wind_peak_mw * max(0.06, min(1.0, wind_wave))
        wind_mw.append(round(wind_val, 4))

        # Day-ahead price: midday solar depression + morning/evening peaks
        morning_peak = math.exp(-0.5 * ((hour - 8.5) / 2.0) ** 2)
        evening_peak = math.exp(-0.5 * ((hour - 18.5) / 2.2) ** 2)
        solar_dip = math.exp(-0.5 * ((hour - 13.0) / 2.1) ** 2)
        price_span = peak_price_eur_mwh - base_price_eur_mwh
        if include_negative_streak:
            # Multi-day European wholesale regime dispersion (windy lows vs tight-grid spikes)
            day_regimes = (-24.0, 42.0, -18.0, 58.0, 22.0, -20.0, -12.0)
            regime_shift = day_regimes[(day + phase_offset) % len(day_regimes)]
        else:
            regime_shift = 6.0 * math.sin(0.8 * day + phase_offset)
        price = (
            base_price_eur_mwh
            + price_span
            * (0.48 * morning_peak + 0.92 * evening_peak - 0.55 * solar_dip)
            + regime_shift
        )
        if is_weekend:
            price -= 10.0
        if include_negative_streak and (day % 7) == 6 and 11 <= hour <= 16:
            # 6-hour consecutive Sunday midday negative-price solar cannibalization streak
            price = -14.0 + 2.0 * abs(hour - 13.5)
        prices.append(round(price, 2))

    return load_mw, pv_mw, wind_mw, prices


def _build_hourly_goo_preset(
    preset: HourlyGooPresetLiteral,
    horizon_hours: int,
) -> dict[str, Any]:
    """Return a deterministic NL/SE/BE 24/7 hourly GoO matching scenario (MW / MWh)."""
    if preset == "se_nordic_247":
        load_mw, pv_mw, wind_mw, prices = _generate_diurnal_series(
            horizon_hours,
            base_load_mw=1.4,
            peak_load_mw=2.7,
            pv_peak_mw=1.6,
            wind_peak_mw=2.6,
            base_price_eur_mwh=34.0,
            peak_price_eur_mwh=92.0,
            phase_offset=2,
        )
        export_prices = [round(p - 4.0, 2) for p in prices]
        return {
            "dt_hours": 1.0,
            "load_sites": [
                {
                    "site_id": "se3-municipal-campus",
                    "bidding_zone": "SE3",
                    "load_mw": load_mw,
                }
            ],
            "renewable_assets": [
                {
                    "asset_id": "se3-rooftop-pv",
                    "bidding_zone": "SE3",
                    "technology": "solar_pv",
                    "generation_mw": pv_mw,
                    "additional": True,
                    "direct_connection": True,
                    "ppa_price_eur_mwh": 42.0,
                },
                {
                    "asset_id": "se3-onshore-wind",
                    "bidding_zone": "SE3",
                    "technology": "onshore_wind",
                    "generation_mw": wind_mw,
                    "additional": True,
                    "direct_connection": False,
                    "ppa_price_eur_mwh": 46.0,
                },
            ],
            "market": {
                "wholesale_price_eur_mwh": prices,
                "export_price_eur_mwh": export_prices,
                "residual_mix_gco2_kwh": 45.0,
                "carbon_price_eur_tco2": 85.0,
                "goo_shortfall_penalty_eur_mwh": 14.0,
            },
            "storage": {
                "bidding_zone": "SE3",
                "energy_capacity_mwh": 6.0,
                "min_soc_mwh": 0.6,
                "initial_soc_mwh": 1.8,
                "max_charge_mw": 2.0,
                "max_discharge_mw": 2.0,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
                "retention_per_step": 1.0,
                "throughput_cost_eur_mwh": 1.8,
                "annualized_capex_eur": 9500.0,
                "renewable_only_charging": True,
            },
            "compliance": {
                "target_cfe_score": 0.90,
                "require_bidding_zone_match": True,
                "require_additionality": True,
                "rfnbo_temporal_mode": "hourly",
            },
        }

    if preset == "be_industrial_247":
        load_mw, pv_mw, wind_mw, prices = _generate_diurnal_series(
            horizon_hours,
            base_load_mw=1.8,
            peak_load_mw=3.5,
            pv_peak_mw=4.1,
            wind_peak_mw=2.2,
            base_price_eur_mwh=52.0,
            peak_price_eur_mwh=152.0,
            phase_offset=4,
        )
        export_prices = [round(p - 6.0, 2) for p in prices]
        return {
            "dt_hours": 1.0,
            "load_sites": [
                {
                    "site_id": "be-flanders-hub",
                    "bidding_zone": "BE",
                    "load_mw": load_mw,
                }
            ],
            "renewable_assets": [
                {
                    "asset_id": "be-industrial-pv",
                    "bidding_zone": "BE",
                    "technology": "solar_pv",
                    "generation_mw": pv_mw,
                    "additional": True,
                    "direct_connection": True,
                    "ppa_price_eur_mwh": 50.0,
                },
                {
                    "asset_id": "be-offshore-wind-ppa",
                    "bidding_zone": "BE",
                    "technology": "offshore_wind",
                    "generation_mw": wind_mw,
                    "additional": True,
                    "direct_connection": False,
                    "ppa_price_eur_mwh": 64.0,
                },
            ],
            "market": {
                "wholesale_price_eur_mwh": prices,
                "export_price_eur_mwh": export_prices,
                "residual_mix_gco2_kwh": 220.0,
                "carbon_price_eur_tco2": 85.0,
                "goo_shortfall_penalty_eur_mwh": 18.0,
            },
            "storage": {
                "bidding_zone": "BE",
                "energy_capacity_mwh": 10.0,
                "min_soc_mwh": 1.0,
                "initial_soc_mwh": 2.5,
                "max_charge_mw": 3.0,
                "max_discharge_mw": 3.0,
                "charge_efficiency": 0.94,
                "discharge_efficiency": 0.94,
                "retention_per_step": 1.0,
                "throughput_cost_eur_mwh": 2.0,
                "annualized_capex_eur": 14500.0,
                "renewable_only_charging": True,
            },
            "compliance": {
                "target_cfe_score": 0.90,
                "require_bidding_zone_match": True,
                "require_additionality": True,
                "rfnbo_temporal_mode": "hourly",
            },
        }

    # Default: nl_campus_247
    load_mw, pv_mw, wind_mw, prices = _generate_diurnal_series(
        horizon_hours,
        base_load_mw=1.2,
        peak_load_mw=2.8,
        pv_peak_mw=3.6,
        wind_peak_mw=1.8,
        base_price_eur_mwh=48.0,
        peak_price_eur_mwh=142.0,
        phase_offset=0,
    )
    export_prices = [round(p - 5.0, 2) for p in prices]
    return {
        "dt_hours": 1.0,
        "load_sites": [
            {
                "site_id": "nl-campus-main",
                "bidding_zone": "NL",
                "load_mw": load_mw,
            }
        ],
        "renewable_assets": [
            {
                "asset_id": "nl-campus-solar-pv",
                "bidding_zone": "NL",
                "technology": "solar_pv",
                "generation_mw": pv_mw,
                "additional": True,
                "direct_connection": True,
                "ppa_price_eur_mwh": 48.0,
            },
            {
                "asset_id": "nl-northsea-wind-ppa",
                "bidding_zone": "NL",
                "technology": "offshore_wind",
                "generation_mw": wind_mw,
                "additional": True,
                "direct_connection": False,
                "ppa_price_eur_mwh": 62.0,
            },
        ],
        "market": {
            "wholesale_price_eur_mwh": prices,
            "export_price_eur_mwh": export_prices,
            "residual_mix_gco2_kwh": 370.0,
            "carbon_price_eur_tco2": 85.0,
            "goo_shortfall_penalty_eur_mwh": 18.0,
        },
        "storage": {
            "bidding_zone": "NL",
            "energy_capacity_mwh": 8.0,
            "min_soc_mwh": 0.8,
            "initial_soc_mwh": 2.0,
            "max_charge_mw": 2.5,
            "max_discharge_mw": 2.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "retention_per_step": 1.0,
            "throughput_cost_eur_mwh": 2.0,
            "annualized_capex_eur": 12000.0,
            "renewable_only_charging": True,
        },
        "compliance": {
            "target_cfe_score": 0.90,
            "require_bidding_zone_match": True,
            "require_additionality": True,
            "rfnbo_temporal_mode": "hourly",
        },
    }


def _build_ppa_hedge_preset(
    preset: PpaHedgePresetLiteral,
    horizon_hours: int,
) -> dict[str, Any]:
    """Return a deterministic European PPA or Two-Way CfD hedge scenario (MW)."""
    _, pv_mw, wind_mw, prices = _generate_diurnal_series(
        horizon_hours,
        base_load_mw=1.0,
        peak_load_mw=2.0,
        pv_peak_mw=10.0,
        wind_peak_mw=6.5,
        base_price_eur_mwh=52.0,
        peak_price_eur_mwh=146.0,
        phase_offset=1,
        include_negative_streak=True,
    )
    hybrid_mw = [
        round(0.65 * pv + 0.85 * wind, 4)
        for pv, wind in zip(pv_mw, wind_mw, strict=True)
    ]

    if preset == "baseload_ppa":
        return {
            "dt_hours": 1.0,
            "generation_mw": hybrid_mw,
            "spot_price_eur_per_mwh": prices,
            "hedge_type": "ppa",
            "contract_type": "baseload",
            "strike_eur_per_mwh": 72.0,
            "baseload_mw": 4.2,
            "negative_price_rule": "suspend_on_streak",
            "suspension_streak_hours": 6.0,
            "bucket_steps": 24,
            "confidence_level": 0.95,
        }

    if preset == "two_way_cfd_collar":
        return {
            "dt_hours": 1.0,
            "generation_mw": hybrid_mw,
            "spot_price_eur_per_mwh": prices,
            "hedge_type": "two_way_cfd",
            "strike_eur_per_mwh": 70.0,
            "collar_low_eur_per_mwh": 60.0,
            "collar_high_eur_per_mwh": 85.0,
            "negative_price_suspension_hours": 6.0,
            "bucket_steps": 24,
            "confidence_level": 0.95,
        }

    if preset == "multi_contract_overlay":
        return {
            "dt_hours": 1.0,
            "generation_mw": hybrid_mw,
            "spot_price_eur_per_mwh": prices,
            "contracts": [
                {
                    "hedge_type": "ppa",
                    "contract_type": "pay_as_produced",
                    "strike_eur_per_mwh": 66.0,
                    "hedge_ratio": 0.45,
                    "negative_price_rule": "zero_floor",
                },
                {
                    "hedge_type": "two_way_cfd",
                    "strike_eur_per_mwh": 72.0,
                    "collar_low_eur_per_mwh": 62.0,
                    "collar_high_eur_per_mwh": 86.0,
                    "negative_price_suspension_hours": 6.0,
                },
            ],
            "bucket_steps": 24,
            "confidence_level": 0.95,
        }

    # Default: pap_ppa (Pay-as-Produced Solar PPA)
    return {
        "dt_hours": 1.0,
        "generation_mw": pv_mw,
        "spot_price_eur_per_mwh": prices,
        "hedge_type": "ppa",
        "contract_type": "pay_as_produced",
        "strike_eur_per_mwh": 68.0,
        "hedge_ratio": 0.80,
        "negative_price_rule": "zero_floor",
        "bucket_steps": 24,
        "confidence_level": 0.95,
    }


# ---------------------------------------------------------------------------
# Public Service Operations
# ---------------------------------------------------------------------------


async def get_sri_catalogue(method: SriMethodLiteral = "A") -> SriCatalogueResponse:
    """Return the EU 2020/2155 SRI service catalogue for Method A or B."""
    try:
        raw = await run_in_threadpool(get_sri_service_catalogue, method)
    except ValueError as exc:
        raise ComplianceValidationError(str(exc)) from exc
    return SriCatalogueResponse(**raw)


def _normalize_service_states(
    raw_states: dict[str, int | SriServiceStateInput],
) -> dict[str, int | dict[str, Any]]:
    normalized: dict[str, int | dict[str, Any]] = {}
    for sid, val in raw_states.items():
        if isinstance(val, SriServiceStateInput):
            normalized[sid] = {"level": val.level, "applicable": val.applicable}
        else:
            normalized[sid] = val
    return normalized


async def evaluate_epbd_sri(
    db: AsyncSession,
    user_id: int,
    request: EpbdSriRequest,
) -> EpbdSriResponse:
    """Run integrated EPBD 2024/1275 SRI, compliance screening, and retrofit ranking."""
    hydrated: _HydratedEnvironment | None = None
    if request.environment_id is not None:
        hydrated = await _load_owned_environment(db, request.environment_id, user_id)

    preset_used: EpbdPresetLiteral | None = request.preset
    is_sample = False

    if request.sri is None:
        if preset_used is None:
            if hydrated is not None:
                preset_used = COUNTRY_TO_EPBD_PRESET.get(
                    hydrated.info.country, "nl_campus"
                )
            else:
                preset_used = "nl_campus"
        params = _build_epbd_preset(preset_used)
        is_sample = True
    else:
        sri_dict: dict[str, Any] = {
            "method": request.sri.method,
            "country": request.sri.country,
            "building_type": request.sri.building_type,
            "service_states": _normalize_service_states(request.sri.service_states),
        }
        if request.sri.climate_zone is not None:
            sri_dict["climate_zone"] = request.sri.climate_zone
        if request.sri.excluded_domains:
            sri_dict["excluded_domains"] = list(request.sri.excluded_domains)
        params = {"sri": sri_dict}

    # Explicit compliance override from request
    if request.epbd_compliance is not None:
        epbd_dict = request.epbd_compliance.model_dump(exclude_none=True)
        params["epbd_compliance"] = epbd_dict

    # Explicit retrofit packages override from request
    if request.retrofits is not None:
        retro_dict: dict[str, Any] = {
            "packages": [
                pkg.model_dump(exclude_none=True) for pkg in request.retrofits.packages
            ]
        }
        if request.retrofits.budget_eur is not None:
            retro_dict["budget_eur"] = request.retrofits.budget_eur
        params["retrofits"] = retro_dict

    # Apply environment hydration (country, floor area, building type, solar PV, EV)
    hydration_info: EnvironmentHydrationInfo | None = None
    if hydrated is not None:
        hydration_info = hydrated.info.model_copy(deep=True)
        notes = list(hydration_info.notes)

        if request.sri is None:
            params["sri"]["country"] = hydrated.info.country
            if hydrated.buildings:
                all_residential = all(
                    b.building_type == BuildingType.RESIDENTIAL
                    for b in hydrated.buildings
                )
                params["sri"]["building_type"] = (
                    "residential" if all_residential else "non_residential"
                )
                notes.append(
                    f"Hydrated country={hydrated.info.country} and "
                    f"building_type={params['sri']['building_type']} from "
                    f"{hydrated.info.building_count} building(s)."
                )

        if request.epbd_compliance is None and "epbd_compliance" in params:
            epbd_cfg = dict(params["epbd_compliance"])
            # Omit country/has_bacs/has_automatic_hydronic_balancing so calculation
            # auto-inherits them from the hydrated SRI configuration.
            epbd_cfg.pop("country", None)
            if hydrated.info.total_floor_area_m2 > 0.0:
                epbd_cfg["useful_floor_area_m2"] = hydrated.info.total_floor_area_m2
                notes.append(
                    f"Hydrated useful_floor_area_m2={hydrated.info.total_floor_area_m2:.1f} m²."
                )
            if hydrated.buildings:
                all_residential = all(
                    b.building_type == BuildingType.RESIDENTIAL
                    for b in hydrated.buildings
                )
                has_office = any(
                    b.building_type == BuildingType.OFFICE for b in hydrated.buildings
                )
                epbd_cfg["building_category"] = (
                    "existing_residential"
                    if all_residential
                    else "existing_non_residential"
                )
                epbd_cfg["is_office_building"] = has_office
            if hydrated.info.solar_pv_kw > 0.0:
                epbd_cfg["has_solar_installation"] = True
                epbd_cfg["is_solar_ready"] = True
                epbd_cfg["installed_solar_kwp"] = hydrated.info.solar_pv_kw
                notes.append(
                    f"Hydrated installed_solar_kwp={hydrated.info.solar_pv_kw:.1f} kWp "
                    f"from {hydrated.info.environment_name}."
                )
            if hydrated.info.ev_charger_count > 0:
                epbd_cfg["ev_charging_points"] = hydrated.info.ev_charger_count
                notes.append(
                    f"Hydrated ev_charging_points={hydrated.info.ev_charger_count}."
                )
            params["epbd_compliance"] = epbd_cfg

        hydration_info.notes = notes

    if request.budget_eur_override is not None and "retrofits" in params:
        params["retrofits"]["budget_eur"] = request.budget_eur_override

    if request.assessment_year_override is not None and "epbd_compliance" in params:
        params["epbd_compliance"]["assessment_year"] = request.assessment_year_override

    try:
        raw_result = await run_in_threadpool(calculate_epbd_sri_assessment, params)
    except ValueError as exc:
        raise ComplianceValidationError(str(exc)) from exc

    return EpbdSriResponse(
        preset_used=preset_used,
        is_sample=is_sample,
        hydration=hydration_info,
        sri=dict(raw_result["sri"]),
        epbd_compliance=(
            dict(raw_result["epbd_compliance"])
            if raw_result["epbd_compliance"] is not None
            else None
        ),
        retrofit_optimization=(
            dict(raw_result["retrofit_optimization"])
            if raw_result["retrofit_optimization"] is not None
            else None
        ),
        summary=EpbdSriSummary(**raw_result["summary"]),
    )


async def evaluate_hourly_goo(
    db: AsyncSession,
    user_id: int,
    request: HourlyGooRequest,
) -> HourlyGooResponse:
    """Run 24/7 hourly CFE & EU RFNBO GoO matching with optimal storage shifting.

    All power/energy fields passed to ``evaluate_corporate_goo_portfolio`` are
    strictly in MW and MWh. DB ``Asset.capacity_kw`` / ``storage_kwh`` values
    are explicitly divided by 1000.0 before entering the calculation payload.
    """
    hydrated: _HydratedEnvironment | None = None
    if request.environment_id is not None:
        hydrated = await _load_owned_environment(db, request.environment_id, user_id)

    preset_used: HourlyGooPresetLiteral | None = request.preset
    is_sample = False

    if request.load_sites is None:
        if preset_used is None:
            if hydrated is not None:
                preset_used = COUNTRY_TO_GOO_PRESET.get(
                    hydrated.info.country, "nl_campus_247"
                )
            else:
                preset_used = "nl_campus_247"
        payload = _build_hourly_goo_preset(
            preset_used,
            horizon_hours=request.horizon_hours,
        )
        payload["dt_hours"] = request.dt_hours
        is_sample = True
    else:
        payload = {
            "dt_hours": request.dt_hours,
            "load_sites": [site.model_dump() for site in request.load_sites],
            "renewable_assets": (
                [asset.model_dump() for asset in request.renewable_assets]
                if request.renewable_assets is not None
                else []
            ),
        }

    # Apply explicit overrides from request
    if request.market is not None:
        payload["market"] = request.market.model_dump(exclude_none=True)
    if request.storage is not None:
        payload["storage"] = request.storage.model_dump(exclude_none=True)
    if request.compliance is not None:
        payload["compliance"] = request.compliance.model_dump(exclude_none=True)

    # Hydrate DB environment capacities in MW / MWh (kW / 1000, kWh / 1000)
    hydration_info: EnvironmentHydrationInfo | None = None
    if hydrated is not None:
        hydration_info = hydrated.info.model_copy(deep=True)
        notes = list(hydration_info.notes)
        zone = hydrated.info.bidding_zone

        if request.load_sites is None:
            for site in payload["load_sites"]:
                site["site_id"] = f"env-{hydrated.info.environment_id}-site"
                site["bidding_zone"] = zone
            for asset in payload["renewable_assets"]:
                asset["bidding_zone"] = zone

            # Scale solar PV asset to hydrated MW capacity (kW -> MW) if DB has PV
            if hydrated.info.solar_pv_mw > 0.0:
                pv_assets = [
                    a
                    for a in payload["renewable_assets"]
                    if a.get("technology") == "solar_pv"
                ]
                if pv_assets:
                    cur_peak = max(pv_assets[0]["generation_mw"]) or 1.0
                    scale = hydrated.info.solar_pv_mw / cur_peak
                    pv_assets[0]["generation_mw"] = [
                        round(val * scale, 6) for val in pv_assets[0]["generation_mw"]
                    ]
                    notes.append(
                        f"Scaled solar PV profile to {hydrated.info.solar_pv_mw:.4f} MW "
                        f"({hydrated.info.solar_pv_kw:.1f} kW / 1000)."
                    )

            # Scale load proportionally if environment floor area is known
            if hydrated.info.total_floor_area_m2 > 0.0:
                # ~80 W/m² commercial peak intensity -> MW
                target_peak_mw = max(
                    0.05, kw_to_mw(hydrated.info.total_floor_area_m2 * 0.08)
                )
                cur_load_peak = max(payload["load_sites"][0]["load_mw"]) or 1.0
                load_scale = target_peak_mw / cur_load_peak
                payload["load_sites"][0]["load_mw"] = [
                    round(val * load_scale, 6)
                    for val in payload["load_sites"][0]["load_mw"]
                ]
                # Keep wind PPA sized reasonably relative to site load when sample
                wind_assets = [
                    a
                    for a in payload["renewable_assets"]
                    if a.get("technology") != "solar_pv"
                ]
                for w_asset in wind_assets:
                    w_asset["generation_mw"] = [
                        round(val * load_scale, 6) for val in w_asset["generation_mw"]
                    ]
                notes.append(
                    f"Scaled sample hourly load profile to {target_peak_mw:.4f} MW peak "
                    f"from {hydrated.info.total_floor_area_m2:.1f} m² floor area."
                )

        # Hydrate BESS storage in MW / MWh if caller did not supply explicit storage
        if (
            request.storage is None
            and not request.disable_storage
            and hydrated.info.battery_energy_mwh > 0.0
            and hydrated.info.battery_power_mw > 0.0
        ):
            e_cap_mwh = hydrated.info.battery_energy_mwh
            p_mw = hydrated.info.battery_power_mw
            min_soc = round(0.10 * e_cap_mwh, 6)
            init_soc = round(0.25 * e_cap_mwh, 6)
            payload["storage"] = {
                "bidding_zone": zone if request.load_sites is None else None,
                "energy_capacity_mwh": e_cap_mwh,
                "min_soc_mwh": min_soc,
                "initial_soc_mwh": init_soc,
                "max_charge_mw": p_mw,
                "max_discharge_mw": p_mw,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
                "retention_per_step": 1.0,
                "throughput_cost_eur_mwh": 2.0,
                "annualized_capex_eur": 0.0,
                "renewable_only_charging": True,
            }
            notes.append(
                f"Hydrated BESS storage {p_mw:.4f} MW / {e_cap_mwh:.4f} MWh "
                f"({hydrated.info.battery_power_kw:.1f} kW / "
                f"{hydrated.info.battery_energy_kwh:.1f} kWh ÷ 1000)."
            )
        elif (
            request.storage is None
            and "storage" in payload
            and request.load_sites is None
        ):
            payload["storage"]["bidding_zone"] = zone

        hydration_info.notes = notes

    if request.disable_storage:
        payload["storage"] = None

    payload["include_timeseries"] = request.include_timeseries

    try:
        raw_result = await run_in_threadpool(evaluate_corporate_goo_portfolio, payload)
    except ValueError as exc:
        raise ComplianceValidationError(str(exc)) from exc

    return HourlyGooResponse(
        preset_used=preset_used,
        is_sample=is_sample,
        hydration=hydration_info,
        horizon_steps=int(raw_result["horizon_steps"]),
        dt_hours=float(raw_result["dt_hours"]),
        portfolio=dict(raw_result["portfolio"]),
        accounting=dict(raw_result["accounting"]),
        economics=dict(raw_result["economics"]),
        storage_dispatch=dict(raw_result["storage_dispatch"]),
        compliance=dict(raw_result["compliance"]),
        timeseries=(
            dict(raw_result["timeseries"])
            if "timeseries" in raw_result and raw_result["timeseries"] is not None
            else None
        ),
    )


async def evaluate_ppa_hedge(
    db: AsyncSession,
    user_id: int,
    request: PpaHedgeRequest,
) -> PpaHedgeResponse:
    """Evaluate PPA / EU EMD Two-Way CfD hedge risk and renewable capture metrics."""
    hydrated: _HydratedEnvironment | None = None
    if request.environment_id is not None:
        hydrated = await _load_owned_environment(db, request.environment_id, user_id)

    has_custom_gen = (
        request.generation_mw is not None or request.generation_kw is not None
    )
    preset_used: PpaHedgePresetLiteral | None = request.preset
    is_sample = False

    if not has_custom_gen:
        if preset_used is None:
            preset_used = "pap_ppa"
        params = _build_ppa_hedge_preset(
            preset_used,
            horizon_hours=request.horizon_hours,
        )
        params["dt_hours"] = request.dt_hours
        is_sample = True
    else:
        params = {
            "dt_hours": request.dt_hours,
            "confidence_level": request.confidence_level,
        }
        # Pass EITHER generation_mw OR generation_kw — never both!
        if request.generation_mw is not None:
            params["generation_mw"] = list(request.generation_mw)
        elif request.generation_kw is not None:
            params["generation_kw"] = list(request.generation_kw)

        if request.spot_price_eur_per_mwh is not None:
            params["spot_price_eur_per_mwh"] = list(request.spot_price_eur_per_mwh)
        elif preset_used is not None:
            preset_base = _build_ppa_hedge_preset(
                preset_used,
                horizon_hours=len(request.generation_mw or request.generation_kw or []),
            )
            params["spot_price_eur_per_mwh"] = preset_base["spot_price_eur_per_mwh"]

    # Apply interactive overrides cleanly (works for both presets and custom inputs)
    if request.contracts is not None:
        params.pop("hedge_type", None)
        params.pop("contract_type", None)
        params.pop("strike_eur_per_mwh", None)
        params.pop("hedge_ratio", None)
        params.pop("baseload_mw", None)
        params.pop("collar_low_eur_per_mwh", None)
        params.pop("collar_high_eur_per_mwh", None)
        params["contracts"] = [
            leg.model_dump(exclude_none=True) for leg in request.contracts
        ]
    else:
        optional_scalar_fields = (
            "hedge_type",
            "strike_eur_per_mwh",
            "contract_type",
            "hedge_ratio",
            "baseload_mw",
            "contracted_mw",
            "nominated_mw",
            "negative_price_rule",
            "negative_price_threshold_eur_per_mwh",
            "suspension_streak_hours",
            "collar_low_eur_per_mwh",
            "collar_high_eur_per_mwh",
            "negative_price_suspension_hours",
            "imbalance_short_eur_per_mwh",
            "imbalance_long_eur_per_mwh",
        )
        for field_name in optional_scalar_fields:
            val = getattr(request, field_name)
            if val is not None:
                params[field_name] = val

    if request.bucket_steps is not None:
        params["bucket_steps"] = request.bucket_steps
    params["confidence_level"] = request.confidence_level

    # Hydrate DB environment solar PV capacity (kW -> MW) if no custom gen supplied
    hydration_info: EnvironmentHydrationInfo | None = None
    if hydrated is not None:
        hydration_info = hydrated.info.model_copy(deep=True)
        notes = list(hydration_info.notes)
        if not has_custom_gen and hydrated.info.solar_pv_mw > 0.0:
            gen_list = params.get("generation_mw")
            if isinstance(gen_list, list) and gen_list:
                cur_peak = max(gen_list) or 1.0
                scale = hydrated.info.solar_pv_mw / cur_peak
                params["generation_mw"] = [round(val * scale, 6) for val in gen_list]
                if "baseload_mw" in params and request.baseload_mw is None:
                    params["baseload_mw"] = round(
                        float(params["baseload_mw"]) * scale, 6
                    )
                notes.append(
                    f"Scaled generation profile to {hydrated.info.solar_pv_mw:.4f} MW "
                    f"({hydrated.info.solar_pv_kw:.1f} kW ÷ 1000) from "
                    f"{hydrated.info.environment_name}."
                )
        hydration_info.notes = notes

    # Build capture metrics payload using the exact same single generation key
    capture_params: dict[str, Any] = {
        "spot_price_eur_per_mwh": params["spot_price_eur_per_mwh"],
        "dt_hours": params["dt_hours"],
    }
    if "generation_mw" in params:
        capture_params["generation_mw"] = params["generation_mw"]
    elif "generation_kw" in params:
        capture_params["generation_kw"] = params["generation_kw"]

    if "negative_price_threshold_eur_per_mwh" in params:
        capture_params["negative_price_threshold_eur_per_mwh"] = params[
            "negative_price_threshold_eur_per_mwh"
        ]
    if "suspension_streak_hours" in params:
        capture_params["suspension_streak_hours"] = params["suspension_streak_hours"]
    elif "negative_price_suspension_hours" in params:
        capture_params["suspension_streak_hours"] = params[
            "negative_price_suspension_hours"
        ]

    try:
        portfolio_result = await run_in_threadpool(
            evaluate_ppa_hedging_portfolio, params
        )
        capture_result = await run_in_threadpool(
            compute_renewable_capture_metrics, capture_params
        )
    except ValueError as exc:
        raise ComplianceValidationError(str(exc)) from exc

    return PpaHedgeResponse(
        preset_used=preset_used,
        is_sample=is_sample,
        hydration=hydration_info,
        capture_metrics=dict(capture_result),
        **portfolio_result,
    )
