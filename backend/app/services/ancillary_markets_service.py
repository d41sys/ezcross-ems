"""Service layer for Multi-Market Ancillary Service Stacking & Aggregated Portfolio Prequalification.

Wires the pure calculation engines ``ancillary_service_stack`` and
``vpp_portfolio_aggregation`` to PostgreSQL ``Environment`` / ``Asset`` / ``LEC``
hydration, ENTSO-E EBGL defaults, and labelled NL/SE/BE sample scenarios.
"""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType
from app.repositories import asset as asset_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.schemas.ancillary_markets import (
    AssetFirmBreakdown,
    AssetProductScreening,
    BessStackSpec,
    BessSummary,
    CountryCode,
    DispatchComparison,
    DispatchStrategyReport,
    ExcludedAssetNote,
    FeasibilitySummary,
    FirmCapacityResult,
    PortfolioDataSource,
    PortfolioPrequalificationRequest,
    PortfolioPrequalificationResponse,
    PortfolioPresetId,
    PrequalificationResult,
    ProductPrequalificationResult,
    ProductSpecSummary,
    RevenueStackDataSource,
    RevenueStackPresetId,
    RevenueStackRequest,
    RevenueStackResponse,
    RevenueStackTimeseries,
    SimulationSummary,
    VppAssetInput,
    VppAssetType,
    VppDispatchResult,
)
from app.services.calculations.ancillary_service_stack import (
    evaluate_ancillary_stack_value,
)
from app.services.calculations.vpp_portfolio_aggregation import (
    evaluate_vpp_portfolio,
)


class AncillaryMarketsError(Exception):
    """Domain error translated to an HTTP status by the endpoint layer."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# ---------------------------------------------------------------------------
# Explicit DB AssetType -> VPP lowercase VALID_ASSET_TYPES mapping
# ---------------------------------------------------------------------------

_DB_ASSET_TYPE_TO_VPP: dict[AssetType, VppAssetType] = {
    AssetType.BATTERY: "bess",
    AssetType.SOLAR_PV: "pv_curtailable",
    AssetType.EV_CHARGER: "ev_fleet",
    AssetType.HEAT_PUMP: "heat_pump",
    AssetType.CHP: "chp",
}

_ENTSOE_TYPE_DEFAULTS: dict[VppAssetType, dict[str, float]] = {
    "bess": {
        "availability_prob": 0.97,
        "ramp_factor_per_min": 4.0,
        "response_time_s": 2.0,
        "max_duration_hours": 2.0,
        "marginal_activation_cost_eur_per_kwh": 0.06,
        "co2_kg_per_kwh": 0.02,
    },
    "pv_curtailable": {
        "availability_prob": 0.72,
        "ramp_factor_per_min": 2.0,
        "response_time_s": 5.0,
        "max_duration_hours": 3.0,
        "marginal_activation_cost_eur_per_kwh": 0.03,
        "co2_kg_per_kwh": 0.0,
    },
    "ev_fleet": {
        "availability_prob": 0.84,
        "ramp_factor_per_min": 1.5,
        "response_time_s": 8.0,
        "max_duration_hours": 2.0,
        "marginal_activation_cost_eur_per_kwh": 0.09,
        "co2_kg_per_kwh": 0.05,
    },
    "heat_pump": {
        "availability_prob": 0.88,
        "ramp_factor_per_min": 0.6,
        "response_time_s": 45.0,
        "max_duration_hours": 1.5,
        "marginal_activation_cost_eur_per_kwh": 0.08,
        "co2_kg_per_kwh": 0.08,
    },
    "chp": {
        "availability_prob": 0.93,
        "ramp_factor_per_min": 0.35,
        "response_time_s": 120.0,
        "max_duration_hours": 4.0,
        "marginal_activation_cost_eur_per_kwh": 0.14,
        "co2_kg_per_kwh": 0.28,
    },
    "flexible_load": {
        "availability_prob": 0.90,
        "ramp_factor_per_min": 2.0,
        "response_time_s": 10.0,
        "max_duration_hours": 2.0,
        "marginal_activation_cost_eur_per_kwh": 0.07,
        "co2_kg_per_kwh": 0.0,
    },
    "genset": {
        "availability_prob": 0.95,
        "ramp_factor_per_min": 0.5,
        "response_time_s": 90.0,
        "max_duration_hours": 6.0,
        "marginal_activation_cost_eur_per_kwh": 0.24,
        "co2_kg_per_kwh": 0.55,
    },
    "wind_curtailable": {
        "availability_prob": 0.78,
        "ramp_factor_per_min": 1.5,
        "response_time_s": 10.0,
        "max_duration_hours": 4.0,
        "marginal_activation_cost_eur_per_kwh": 0.04,
        "co2_kg_per_kwh": 0.0,
    },
}

# ---------------------------------------------------------------------------
# Deterministic country market curves (24h diurnal profiles tiled cleanly)
# ---------------------------------------------------------------------------

_COUNTRY_DA_24H: dict[CountryCode, tuple[float, ...]] = {
    "SE": (
        34.0,
        31.0,
        29.0,
        28.0,
        30.0,
        38.0,
        58.0,
        82.0,
        92.0,
        78.0,
        66.0,
        60.0,
        54.0,
        52.0,
        56.0,
        68.0,
        88.0,
        108.0,
        112.0,
        94.0,
        76.0,
        62.0,
        48.0,
        39.0,
    ),
    "NL": (
        46.0,
        42.0,
        39.0,
        38.0,
        41.0,
        54.0,
        78.0,
        104.0,
        98.0,
        72.0,
        48.0,
        28.0,
        20.0,
        24.0,
        38.0,
        64.0,
        96.0,
        138.0,
        152.0,
        128.0,
        96.0,
        74.0,
        58.0,
        50.0,
    ),
    "BE": (
        48.0,
        44.0,
        41.0,
        39.0,
        42.0,
        56.0,
        84.0,
        112.0,
        106.0,
        82.0,
        62.0,
        46.0,
        38.0,
        42.0,
        54.0,
        74.0,
        104.0,
        136.0,
        144.0,
        122.0,
        94.0,
        76.0,
        60.0,
        52.0,
    ),
}

_COUNTRY_FCR_CAP_24H: dict[CountryCode, tuple[float, ...]] = {
    "SE": (
        24.0,
        24.0,
        24.0,
        24.0,
        26.0,
        26.0,
        26.0,
        26.0,
        32.0,
        32.0,
        32.0,
        32.0,
        30.0,
        30.0,
        30.0,
        30.0,
        36.0,
        36.0,
        36.0,
        36.0,
        28.0,
        28.0,
        28.0,
        28.0,
    ),
    "NL": (
        20.0,
        20.0,
        20.0,
        20.0,
        22.0,
        22.0,
        22.0,
        22.0,
        28.0,
        28.0,
        28.0,
        28.0,
        26.0,
        26.0,
        26.0,
        26.0,
        32.0,
        32.0,
        32.0,
        32.0,
        24.0,
        24.0,
        24.0,
        24.0,
    ),
    "BE": (
        18.0,
        18.0,
        18.0,
        18.0,
        20.0,
        20.0,
        20.0,
        20.0,
        24.0,
        24.0,
        24.0,
        24.0,
        22.0,
        22.0,
        22.0,
        22.0,
        26.0,
        26.0,
        26.0,
        26.0,
        20.0,
        20.0,
        20.0,
        20.0,
    ),
}

_COUNTRY_AFRR_UP_CAP_24H: dict[CountryCode, tuple[float, ...]] = {
    "SE": (
        14.0,
        14.0,
        13.0,
        13.0,
        15.0,
        18.0,
        22.0,
        25.0,
        24.0,
        20.0,
        18.0,
        17.0,
        16.0,
        16.0,
        18.0,
        21.0,
        26.0,
        28.0,
        27.0,
        23.0,
        19.0,
        17.0,
        15.0,
        14.0,
    ),
    "NL": (
        12.0,
        12.0,
        11.0,
        11.0,
        13.0,
        16.0,
        19.0,
        22.0,
        20.0,
        16.0,
        14.0,
        12.0,
        12.0,
        13.0,
        15.0,
        18.0,
        23.0,
        25.0,
        24.0,
        20.0,
        17.0,
        15.0,
        13.0,
        12.0,
    ),
    "BE": (
        16.0,
        16.0,
        15.0,
        15.0,
        17.0,
        20.0,
        24.0,
        28.0,
        26.0,
        22.0,
        20.0,
        18.0,
        18.0,
        19.0,
        21.0,
        24.0,
        29.0,
        31.0,
        30.0,
        26.0,
        22.0,
        19.0,
        17.0,
        16.0,
    ),
}

_COUNTRY_AFRR_DOWN_CAP_24H: dict[CountryCode, tuple[float, ...]] = {
    "SE": (
        15.0,
        16.0,
        17.0,
        17.0,
        16.0,
        14.0,
        13.0,
        12.0,
        13.0,
        15.0,
        17.0,
        19.0,
        20.0,
        19.0,
        17.0,
        14.0,
        13.0,
        12.0,
        12.0,
        13.0,
        14.0,
        15.0,
        15.0,
        15.0,
    ),
    "NL": (
        13.0,
        14.0,
        15.0,
        15.0,
        14.0,
        12.0,
        11.0,
        11.0,
        12.0,
        16.0,
        20.0,
        24.0,
        26.0,
        24.0,
        20.0,
        15.0,
        12.0,
        11.0,
        11.0,
        12.0,
        13.0,
        13.0,
        13.0,
        13.0,
    ),
    "BE": (
        16.0,
        17.0,
        18.0,
        18.0,
        17.0,
        15.0,
        14.0,
        13.0,
        14.0,
        18.0,
        22.0,
        25.0,
        26.0,
        25.0,
        21.0,
        17.0,
        15.0,
        14.0,
        14.0,
        15.0,
        16.0,
        16.0,
        16.0,
        16.0,
    ),
}

_COUNTRY_MFRR_UP_CAP_24H: dict[CountryCode, tuple[float, ...]] = {
    "SE": (
        8.0,
        8.0,
        7.0,
        7.0,
        8.0,
        9.0,
        11.0,
        13.0,
        13.0,
        11.0,
        10.0,
        9.0,
        9.0,
        9.0,
        10.0,
        12.0,
        14.0,
        15.0,
        15.0,
        13.0,
        11.0,
        10.0,
        9.0,
        8.0,
    ),
    "NL": (
        7.0,
        7.0,
        6.0,
        6.0,
        7.0,
        8.0,
        10.0,
        12.0,
        11.0,
        9.0,
        8.0,
        7.0,
        7.0,
        8.0,
        9.0,
        11.0,
        13.0,
        14.0,
        14.0,
        12.0,
        10.0,
        9.0,
        8.0,
        7.0,
    ),
    "BE": (
        10.0,
        10.0,
        9.0,
        9.0,
        10.0,
        12.0,
        14.0,
        17.0,
        16.0,
        13.0,
        12.0,
        11.0,
        11.0,
        12.0,
        13.0,
        15.0,
        18.0,
        19.0,
        18.0,
        16.0,
        14.0,
        12.0,
        11.0,
        10.0,
    ),
}

_COUNTRY_MFRR_DOWN_CAP_24H: dict[CountryCode, tuple[float, ...]] = {
    "SE": (
        6.0,
        6.0,
        7.0,
        7.0,
        6.0,
        5.0,
        5.0,
        5.0,
        6.0,
        7.0,
        8.0,
        9.0,
        9.0,
        8.0,
        7.0,
        6.0,
        5.0,
        5.0,
        5.0,
        6.0,
        6.0,
        6.0,
        6.0,
        6.0,
    ),
    "NL": (
        5.0,
        6.0,
        6.0,
        6.0,
        6.0,
        5.0,
        5.0,
        5.0,
        6.0,
        8.0,
        10.0,
        11.0,
        12.0,
        11.0,
        9.0,
        7.0,
        6.0,
        5.0,
        5.0,
        6.0,
        6.0,
        6.0,
        5.0,
        5.0,
    ),
    "BE": (
        8.0,
        8.0,
        9.0,
        9.0,
        8.0,
        7.0,
        7.0,
        6.0,
        7.0,
        9.0,
        11.0,
        12.0,
        13.0,
        12.0,
        10.0,
        8.0,
        7.0,
        7.0,
        7.0,
        8.0,
        8.0,
        8.0,
        8.0,
        8.0,
    ),
}

_SAMPLE_COMMERCIAL_LOAD_24H: tuple[float, ...] = (
    260.0,
    245.0,
    235.0,
    230.0,
    240.0,
    290.0,
    420.0,
    590.0,
    740.0,
    820.0,
    860.0,
    880.0,
    845.0,
    830.0,
    855.0,
    870.0,
    790.0,
    680.0,
    540.0,
    430.0,
    360.0,
    320.0,
    290.0,
    270.0,
)

# Realistic mild balancing activations (small net energy drift, LER-friendly)
_SAMPLE_FCR_ACT_24H: tuple[float, ...] = (
    0.04,
    -0.03,
    0.02,
    -0.04,
    0.03,
    0.05,
    -0.02,
    0.04,
    -0.05,
    0.03,
    -0.04,
    0.02,
    -0.03,
    0.04,
    -0.02,
    0.05,
    0.04,
    -0.04,
    0.03,
    -0.03,
    0.02,
    -0.02,
    0.03,
    -0.03,
)

_SAMPLE_AFRR_UP_ACT_24H: tuple[float, ...] = (
    0.02,
    0.01,
    0.01,
    0.01,
    0.02,
    0.03,
    0.05,
    0.08,
    0.07,
    0.04,
    0.02,
    0.01,
    0.01,
    0.02,
    0.03,
    0.05,
    0.08,
    0.10,
    0.09,
    0.06,
    0.04,
    0.03,
    0.02,
    0.02,
)

_SAMPLE_AFRR_DOWN_ACT_24H: tuple[float, ...] = (
    0.03,
    0.04,
    0.04,
    0.04,
    0.03,
    0.02,
    0.01,
    0.01,
    0.02,
    0.04,
    0.07,
    0.09,
    0.10,
    0.08,
    0.05,
    0.03,
    0.01,
    0.01,
    0.01,
    0.02,
    0.03,
    0.03,
    0.03,
    0.03,
)

_SAMPLE_MFRR_UP_ACT_24H: tuple[float, ...] = (
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.02,
    0.04,
    0.03,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.02,
    0.04,
    0.06,
    0.05,
    0.02,
    0.0,
    0.0,
    0.0,
    0.0,
)

_SAMPLE_MFRR_DOWN_ACT_24H: tuple[float, ...] = (
    0.01,
    0.02,
    0.02,
    0.01,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.02,
    0.04,
    0.05,
    0.05,
    0.04,
    0.02,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.01,
    0.01,
    0.01,
)


def _sample_diurnal(
    pattern_24h: tuple[float, ...], n_steps: int, dt_hours: float
) -> list[float]:
    """Sample a 24-hour diurnal pattern cleanly at arbitrary ``dt_hours`` and ``n_steps``."""
    out: list[float] = []
    for step in range(n_steps):
        hour_idx = int((step * dt_hours) % 24.0)
        out.append(pattern_24h[hour_idx])
    return out


def _build_step_labels(n_steps: int, dt_hours: float) -> list[str]:
    """Build concise step axis labels (e.g. ``00:00`` or ``D1 00:00``)."""
    total_hours = n_steps * dt_hours
    multi_day = total_hours > 24.0
    labels: list[str] = []
    for step in range(n_steps):
        total_min = round(step * dt_hours * 60.0)
        day = total_min // (24 * 60) + 1
        rem_min = total_min % (24 * 60)
        hh = rem_min // 60
        mm = rem_min % 60
        if multi_day:
            labels.append(f"D{day} {hh:02d}:{mm:02d}")
        else:
            labels.append(f"{hh:02d}:{mm:02d}")
    return labels


def _normalize_country(raw: str | None) -> CountryCode:
    if raw == "NL":
        return "NL"
    if raw == "BE":
        return "BE"
    return "SE"


# ---------------------------------------------------------------------------
# Sample Presets (Explicitly labelled in UI as sample scenarios)
# ---------------------------------------------------------------------------


def _get_revenue_stack_preset(preset_id: RevenueStackPresetId) -> dict[str, Any]:
    if preset_id == "se_bengtsfors_3500kwh_fcr_afrr":
        return {
            "country": "SE",
            "bess": BessStackSpec(
                energy_capacity_kwh=3500.0,
                p_charge_max_kw=1500.0,
                p_discharge_max_kw=1500.0,
                soc_min_kwh=350.0,
                soc_max_kwh=3150.0,
                soc_initial_kwh=1750.0,
                eta_charge=0.95,
                eta_discharge=0.95,
                grid_import_limit_kw=1500.0,
                grid_export_limit_kw=1500.0,
            ),
            "enable_peak_shaving": False,
            "capacity_tariff_eur_per_kw": 0.0,
            "peak_threshold_kw": None,
            "include_site_load": False,
            "note": (
                "Sample scenario: Bengtsfors Energy Park 3.5 MWh / 1.5 MW BESS stacked "
                "across SE3 FCR Cooperation (4h blocks), PICASSO aFRR, MARI mFRR, and DA."
            ),
        }
    if preset_id == "nl_commercial_bess_fcr_peak":
        return {
            "country": "NL",
            "bess": BessStackSpec(
                energy_capacity_kwh=1000.0,
                p_charge_max_kw=500.0,
                p_discharge_max_kw=500.0,
                soc_min_kwh=100.0,
                soc_max_kwh=900.0,
                soc_initial_kwh=500.0,
                eta_charge=0.95,
                eta_discharge=0.95,
                grid_import_limit_kw=500.0,
                grid_export_limit_kw=500.0,
            ),
            "enable_peak_shaving": True,
            "capacity_tariff_eur_per_kw": 12.5,
            "peak_threshold_kw": 650.0,
            "include_site_load": True,
            "note": (
                "Sample scenario: NL Commercial Park 1.0 MWh / 500 kW BESS co-stacking "
                "behind-the-meter peak shaving (12.5 EUR/kW) with FCR, aFRR, and DA arbitrage."
            ),
        }
    return {
        "country": "BE",
        "bess": BessStackSpec(
            energy_capacity_kwh=2000.0,
            p_charge_max_kw=800.0,
            p_discharge_max_kw=800.0,
            soc_min_kwh=200.0,
            soc_max_kwh=1800.0,
            soc_initial_kwh=1000.0,
            eta_charge=0.94,
            eta_discharge=0.94,
            grid_import_limit_kw=800.0,
            grid_export_limit_kw=800.0,
        ),
        "enable_peak_shaving": False,
        "capacity_tariff_eur_per_kw": 0.0,
        "peak_threshold_kw": None,
        "include_site_load": False,
        "note": (
            "Sample scenario: BE Local Energy Community 2.0 MWh / 800 kW BESS stacking "
            "PICASSO aFRR, MARI mFRR, FCR Cooperation, and Day-Ahead arbitrage."
        ),
    }


def _get_portfolio_preset(
    preset_id: PortfolioPresetId,
) -> tuple[CountryCode, list[VppAssetInput], str]:
    if preset_id == "se_bengtsfors_mixed_vpp":
        assets = [
            VppAssetInput(
                asset_id="bess_main_1",
                label="Bengtsfors Second-Life BESS Rack A",
                asset_type="bess",
                p_max_kw=1200.0,
                availability_prob=0.97,
                ramp_kw_per_min=4800.0,
                response_time_s=1.5,
                max_duration_hours=2.5,
                marginal_activation_cost_eur_per_kwh=0.055,
                co2_kg_per_kwh=0.015,
            ),
            VppAssetInput(
                asset_id="bess_aux_2",
                label="Bengtsfors BESS Rack B",
                asset_type="bess",
                p_max_kw=600.0,
                availability_prob=0.96,
                ramp_kw_per_min=2400.0,
                response_time_s=2.0,
                max_duration_hours=2.0,
                marginal_activation_cost_eur_per_kwh=0.065,
                co2_kg_per_kwh=0.015,
            ),
            VppAssetInput(
                asset_id="hp_district_1",
                label="District Heat Pump Cascade",
                asset_type="heat_pump",
                p_max_kw=450.0,
                availability_prob=0.90,
                ramp_kw_per_min=270.0,
                response_time_s=45.0,
                max_duration_hours=2.0,
                marginal_activation_cost_eur_per_kwh=0.08,
                co2_kg_per_kwh=0.03,
            ),
            VppAssetInput(
                asset_id="chp_biomass_1",
                label="Biomass CHP Unit",
                asset_type="chp",
                p_max_kw=500.0,
                availability_prob=0.94,
                ramp_kw_per_min=200.0,
                response_time_s=120.0,
                max_duration_hours=6.0,
                marginal_activation_cost_eur_per_kwh=0.13,
                co2_kg_per_kwh=0.12,
            ),
            VppAssetInput(
                asset_id="ev_depot_1",
                label="Municipal EV Fleet Chargers",
                asset_type="ev_fleet",
                p_max_kw=350.0,
                availability_prob=0.85,
                ramp_kw_per_min=600.0,
                response_time_s=8.0,
                max_duration_hours=2.0,
                marginal_activation_cost_eur_per_kwh=0.095,
                co2_kg_per_kwh=0.02,
            ),
            VppAssetInput(
                asset_id="pv_curtail_1",
                label="Energy Park Curtailable PV",
                asset_type="pv_curtailable",
                p_max_kw=400.0,
                availability_prob=0.78,
                ramp_kw_per_min=1200.0,
                response_time_s=5.0,
                max_duration_hours=3.0,
                marginal_activation_cost_eur_per_kwh=0.035,
                co2_kg_per_kwh=0.0,
            ),
        ]
        return (
            "SE",
            assets,
            "Sample scenario: Bengtsfors 6-asset / 5-type Aggregator Portfolio (3.5 MW installed) screened against ENTSO-E FCR, aFRR, and mFRR gates.",
        )

    if preset_id == "nl_commercial_flex_pool":
        assets = [
            VppAssetInput(
                asset_id="nl_bess_1",
                label="Commercial BESS Container",
                asset_type="bess",
                p_max_kw=500.0,
                availability_prob=0.96,
                ramp_kw_per_min=2000.0,
                response_time_s=2.0,
                max_duration_hours=2.0,
                marginal_activation_cost_eur_per_kwh=0.06,
                co2_kg_per_kwh=0.04,
            ),
            VppAssetInput(
                asset_id="nl_ev_hub_1",
                label="Logistics EV Charging Hub",
                asset_type="ev_fleet",
                p_max_kw=450.0,
                availability_prob=0.86,
                ramp_kw_per_min=750.0,
                response_time_s=6.0,
                max_duration_hours=2.0,
                marginal_activation_cost_eur_per_kwh=0.09,
                co2_kg_per_kwh=0.06,
            ),
            VppAssetInput(
                asset_id="nl_flex_hvac_1",
                label="Cold-Store Flexible Load",
                asset_type="flexible_load",
                p_max_kw=400.0,
                availability_prob=0.92,
                ramp_kw_per_min=800.0,
                response_time_s=10.0,
                max_duration_hours=2.5,
                marginal_activation_cost_eur_per_kwh=0.075,
                co2_kg_per_kwh=0.0,
            ),
            VppAssetInput(
                asset_id="nl_hp_office_1",
                label="Campus Heat Pump Plant",
                asset_type="heat_pump",
                p_max_kw=300.0,
                availability_prob=0.89,
                ramp_kw_per_min=210.0,
                response_time_s=45.0,
                max_duration_hours=1.5,
                marginal_activation_cost_eur_per_kwh=0.085,
                co2_kg_per_kwh=0.10,
            ),
            VppAssetInput(
                asset_id="nl_pv_roof_1",
                label="Warehouse Curtailable PV",
                asset_type="pv_curtailable",
                p_max_kw=350.0,
                availability_prob=0.74,
                ramp_kw_per_min=900.0,
                response_time_s=5.0,
                max_duration_hours=3.0,
                marginal_activation_cost_eur_per_kwh=0.04,
                co2_kg_per_kwh=0.0,
            ),
            VppAssetInput(
                asset_id="nl_chp_1",
                label="Industrial Gas CHP",
                asset_type="chp",
                p_max_kw=400.0,
                availability_prob=0.93,
                ramp_kw_per_min=160.0,
                response_time_s=150.0,
                max_duration_hours=5.0,
                marginal_activation_cost_eur_per_kwh=0.16,
                co2_kg_per_kwh=0.32,
            ),
        ]
        return (
            "NL",
            assets,
            "Sample scenario: NL Commercial Flexibility Pool (2.4 MW across 6 DER types) comparing pooled firm capacity vs standalone availability.",
        )

    assets = [
        VppAssetInput(
            asset_id="be_bess_lec_1",
            label="Community BESS Module",
            asset_type="bess",
            p_max_kw=400.0,
            availability_prob=0.95,
            ramp_kw_per_min=1600.0,
            response_time_s=2.0,
            max_duration_hours=2.0,
            marginal_activation_cost_eur_per_kwh=0.06,
            co2_kg_per_kwh=0.03,
        ),
        VppAssetInput(
            asset_id="be_ev_shared_1",
            label="Shared Mobility EV Chargers",
            asset_type="ev_fleet",
            p_max_kw=250.0,
            availability_prob=0.84,
            ramp_kw_per_min=450.0,
            response_time_s=8.0,
            max_duration_hours=2.0,
            marginal_activation_cost_eur_per_kwh=0.095,
            co2_kg_per_kwh=0.05,
        ),
        VppAssetInput(
            asset_id="be_flex_load_1",
            label="Retail HVAC Curtain Load",
            asset_type="flexible_load",
            p_max_kw=200.0,
            availability_prob=0.90,
            ramp_kw_per_min=400.0,
            response_time_s=12.0,
            max_duration_hours=2.0,
            marginal_activation_cost_eur_per_kwh=0.07,
            co2_kg_per_kwh=0.0,
        ),
        VppAssetInput(
            asset_id="be_hp_block_1",
            label="Residential Heat Pump Cluster",
            asset_type="heat_pump",
            p_max_kw=200.0,
            availability_prob=0.88,
            ramp_kw_per_min=140.0,
            response_time_s=50.0,
            max_duration_hours=1.5,
            marginal_activation_cost_eur_per_kwh=0.085,
            co2_kg_per_kwh=0.07,
        ),
        VppAssetInput(
            asset_id="be_pv_coop_1",
            label="LEC Rooftop Curtailable PV",
            asset_type="pv_curtailable",
            p_max_kw=300.0,
            availability_prob=0.72,
            ramp_kw_per_min=750.0,
            response_time_s=5.0,
            max_duration_hours=3.0,
            marginal_activation_cost_eur_per_kwh=0.03,
            co2_kg_per_kwh=0.0,
        ),
    ]
    return (
        "BE",
        assets,
        "Sample scenario: BE Local Energy Community DER Pool (1.35 MW across 5 DER types) highlighting FCR prequalification and 1 MW aFRR/mFRR bid-size bottlenecks.",
    )


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


def _resolve_bess_kwh_bounds(spec: BessStackSpec) -> dict[str, Any]:
    """Convert BessStackSpec explicitly to kWh SoC fields expected by ancillary_service_stack."""
    cap = spec.energy_capacity_kwh
    soc_min_kwh = (
        spec.soc_min_kwh
        if spec.soc_min_kwh is not None
        else (
            spec.soc_min_fraction * cap
            if spec.soc_min_fraction is not None
            else 0.10 * cap
        )
    )
    soc_max_kwh = (
        spec.soc_max_kwh
        if spec.soc_max_kwh is not None
        else (
            spec.soc_max_fraction * cap
            if spec.soc_max_fraction is not None
            else 0.90 * cap
        )
    )
    soc_initial_kwh = (
        spec.soc_initial_kwh
        if spec.soc_initial_kwh is not None
        else (
            spec.soc_initial_fraction * cap
            if spec.soc_initial_fraction is not None
            else 0.5 * (soc_min_kwh + soc_max_kwh)
        )
    )
    return {
        "energy_capacity_kwh": cap,
        "p_charge_max_kw": spec.p_charge_max_kw,
        "p_discharge_max_kw": spec.p_discharge_max_kw,
        "soc_min_kwh": soc_min_kwh,
        "soc_max_kwh": soc_max_kwh,
        "soc_initial_kwh": soc_initial_kwh,
        "eta_charge": spec.eta_charge,
        "eta_discharge": spec.eta_discharge,
        "grid_import_limit_kw": spec.grid_import_limit_kw,
        "grid_export_limit_kw": spec.grid_export_limit_kw,
    }


def _aggregate_db_bess(
    assets: list[Asset],
    grid_limit_kw: float | None,
) -> tuple[BessStackSpec | None, int]:
    """Aggregate DB BATTERY assets into a single BESS stack specification."""
    batteries = [a for a in assets if a.asset_type == AssetType.BATTERY]
    if not batteries:
        return None, 0

    total_p_kw = math.fsum(a.capacity_kw for a in batteries)
    total_e_kwh = math.fsum(
        (
            float(a.storage_kwh)
            if a.storage_kwh is not None and a.storage_kwh > 0.0
            else a.capacity_kw * 2.0
        )
        for a in batteries
    )
    if total_p_kw <= 0.0 or total_e_kwh <= 0.0:
        return None, len(batteries)

    weighted_rt = (
        math.fsum(
            (
                float(a.efficiency)
                if a.efficiency is not None and 0.5 <= a.efficiency <= 1.0
                else 0.90
            )
            * a.capacity_kw
            for a in batteries
        )
        / total_p_kw
    )
    eta_one_way = min(1.0, max(0.7, math.sqrt(weighted_rt)))

    spec = BessStackSpec(
        energy_capacity_kwh=round(total_e_kwh, 4),
        p_charge_max_kw=round(total_p_kw, 4),
        p_discharge_max_kw=round(total_p_kw, 4),
        soc_min_kwh=round(0.10 * total_e_kwh, 4),
        soc_max_kwh=round(0.90 * total_e_kwh, 4),
        soc_initial_kwh=round(0.50 * total_e_kwh, 4),
        eta_charge=round(eta_one_way, 4),
        eta_discharge=round(eta_one_way, 4),
        grid_import_limit_kw=grid_limit_kw,
        grid_export_limit_kw=grid_limit_kw,
    )
    return spec, len(batteries)


def _map_db_assets_to_vpp(
    db_assets: list[Asset],
) -> tuple[list[VppAssetInput], list[ExcludedAssetNote]]:
    """Map DB Asset ORM rows into lowercase VALID_ASSET_TYPES VPP asset dicts."""
    included: list[VppAssetInput] = []
    excluded: list[ExcludedAssetNote] = []

    for db_asset in db_assets:
        vpp_type = _DB_ASSET_TYPE_TO_VPP.get(db_asset.asset_type)
        if vpp_type is None:
            excluded.append(
                ExcludedAssetNote(
                    asset_id=f"asset_{db_asset.id}",
                    name=db_asset.name,
                    asset_type=str(db_asset.asset_type),
                    reason=(
                        "Thermal-only asset excluded from electrical ENTSO-E balancing portfolio"
                    ),
                )
            )
            continue

        defaults = _ENTSOE_TYPE_DEFAULTS[vpp_type]
        p_max_kw = float(db_asset.capacity_kw)
        duration_h = defaults["max_duration_hours"]
        if (
            vpp_type == "bess"
            and db_asset.storage_kwh is not None
            and db_asset.storage_kwh > 0.0
            and p_max_kw > 0.0
        ):
            duration_h = max(0.25, min(168.0, float(db_asset.storage_kwh) / p_max_kw))

        included.append(
            VppAssetInput(
                asset_id=f"asset_{db_asset.id}",
                label=db_asset.name,
                asset_type=vpp_type,
                p_max_kw=p_max_kw,
                availability_prob=defaults["availability_prob"],
                ramp_kw_per_min=round(p_max_kw * defaults["ramp_factor_per_min"], 4),
                response_time_s=defaults["response_time_s"],
                max_duration_hours=round(duration_h, 4),
                marginal_activation_cost_eur_per_kwh=defaults[
                    "marginal_activation_cost_eur_per_kwh"
                ],
                co2_kg_per_kwh=defaults["co2_kg_per_kwh"],
            )
        )

    return included, excluded


def _build_default_activation_profile(
    firm_capacity_kw: float,
    expected_capacity_kw: float,
    n_steps: int = 12,
) -> list[float]:
    """Generate a realistic multi-event TSO activation profile scaled to portfolio capacity."""
    base_kw = firm_capacity_kw if firm_capacity_kw > 0.0 else 0.5 * expected_capacity_kw
    if base_kw <= 0.0:
        return [0.0] * n_steps
    pattern = (0.0, 0.35, 0.70, 0.85, 0.55, 0.0, 0.0, 0.45, 0.80, 0.90, 0.40, 0.0)
    return [round(base_kw * pattern[i % len(pattern)], 2) for i in range(n_steps)]


# ---------------------------------------------------------------------------
# Public Async Service Entry Points
# ---------------------------------------------------------------------------


async def evaluate_revenue_stack(
    db: AsyncSession,
    user_id: int,
    request: RevenueStackRequest,
) -> RevenueStackResponse:
    """Evaluate multi-market BESS revenue stacking against a DA-only baseline."""
    notes: list[str] = []
    environment_name: str | None = None
    preset_id: str | None = request.sample_preset
    data_source: RevenueStackDataSource
    country: CountryCode
    bess_spec: BessStackSpec
    preset_peak_shaving = False
    preset_cap_tariff = 0.0
    preset_peak_threshold: float | None = None
    preset_include_load = False

    if request.environment_id is not None:
        env = await environment_repo.get_environment(db, request.environment_id)
        if env is None or env.user_id != user_id:
            raise AncillaryMarketsError(404, "Environment not found")
        environment_name = env.name
        country = request.country or _normalize_country(str(env.country))

        db_assets = await asset_repo.get_assets(db, env.id, limit=1000)
        lecs = await lec_repo.get_lecs_by_environment(db, env.id)
        lec_limits = [
            float(lec.transformer_capacity_kw)
            for lec in lecs
            if lec.transformer_capacity_kw is not None
            and lec.transformer_capacity_kw > 0.0
        ]
        grid_limit_kw = math.fsum(lec_limits) if lec_limits else None

        db_bess, battery_count = _aggregate_db_bess(db_assets, grid_limit_kw)
        if request.bess is not None:
            bess_spec = request.bess
            if (
                bess_spec.grid_import_limit_kw is None
                and bess_spec.grid_export_limit_kw is None
                and grid_limit_kw is not None
            ):
                bess_spec = bess_spec.model_copy(
                    update={
                        "grid_import_limit_kw": grid_limit_kw,
                        "grid_export_limit_kw": grid_limit_kw,
                    }
                )
            data_source = "user_supplied"
            notes.append(
                f"Hydrated environment '{env.name}' ({country}) with user-supplied BESS overrides."
            )
        elif db_bess is not None:
            bess_spec = db_bess
            data_source = "database_bess_with_market_prices"
            notes.append(
                f"Hydrated {battery_count} BATTERY asset(s) from environment '{env.name}' "
                f"({bess_spec.energy_capacity_kwh:.0f} kWh / {bess_spec.p_discharge_max_kw:.0f} kW) "
                f"paired with {country} ENTSO-E reference market prices."
            )
        else:
            bess_spec = BessStackSpec(
                energy_capacity_kwh=500.0,
                p_charge_max_kw=250.0,
                p_discharge_max_kw=250.0,
                soc_min_kwh=50.0,
                soc_max_kwh=450.0,
                soc_initial_kwh=250.0,
                eta_charge=0.95,
                eta_discharge=0.95,
                grid_import_limit_kw=grid_limit_kw,
                grid_export_limit_kw=grid_limit_kw,
            )
            data_source = "database_environment_fallback_bess"
            notes.append(
                f"Environment '{env.name}' has no persisted BATTERY assets; applied "
                f"reference 500 kWh / 250 kW BESS sizing with {country} market prices."
            )
    elif request.bess is not None and request.sample_preset is None:
        bess_spec = request.bess
        country = request.country or "NL"
        data_source = "user_supplied"
        notes.append(
            f"Evaluated user-supplied BESS parameters against {country} market series."
        )
    else:
        resolved_preset: RevenueStackPresetId = (
            request.sample_preset or "se_bengtsfors_3500kwh_fcr_afrr"
        )
        preset_id = resolved_preset
        preset_cfg = _get_revenue_stack_preset(resolved_preset)
        country = request.country or preset_cfg["country"]
        bess_spec = request.bess or preset_cfg["bess"]
        preset_peak_shaving = bool(preset_cfg["enable_peak_shaving"])
        preset_cap_tariff = float(preset_cfg["capacity_tariff_eur_per_kw"])
        preset_peak_threshold = preset_cfg["peak_threshold_kw"]
        preset_include_load = bool(preset_cfg["include_site_load"])
        data_source = "sample_preset"
        notes.append(str(preset_cfg["note"]))

    n_steps = request.horizon_steps
    dt_hours = request.dt_hours

    da_price = (
        list(request.da_price_eur_per_mwh)
        if request.da_price_eur_per_mwh is not None
        else _sample_diurnal(_COUNTRY_DA_24H[country], n_steps, dt_hours)
    )
    fcr_cap = (
        list(request.fcr_capacity_eur_per_mw_h)
        if request.fcr_capacity_eur_per_mw_h is not None
        else _sample_diurnal(_COUNTRY_FCR_CAP_24H[country], n_steps, dt_hours)
    )
    afrr_up_cap = (
        list(request.afrr_up_capacity_eur_per_mw_h)
        if request.afrr_up_capacity_eur_per_mw_h is not None
        else _sample_diurnal(_COUNTRY_AFRR_UP_CAP_24H[country], n_steps, dt_hours)
    )
    afrr_dn_cap = (
        list(request.afrr_down_capacity_eur_per_mw_h)
        if request.afrr_down_capacity_eur_per_mw_h is not None
        else _sample_diurnal(_COUNTRY_AFRR_DOWN_CAP_24H[country], n_steps, dt_hours)
    )
    mfrr_up_cap = (
        list(request.mfrr_up_capacity_eur_per_mw_h)
        if request.mfrr_up_capacity_eur_per_mw_h is not None
        else _sample_diurnal(_COUNTRY_MFRR_UP_CAP_24H[country], n_steps, dt_hours)
    )
    mfrr_dn_cap = (
        list(request.mfrr_down_capacity_eur_per_mw_h)
        if request.mfrr_down_capacity_eur_per_mw_h is not None
        else _sample_diurnal(_COUNTRY_MFRR_DOWN_CAP_24H[country], n_steps, dt_hours)
    )

    afrr_up_en = (
        list(request.afrr_up_energy_eur_per_mwh)
        if request.afrr_up_energy_eur_per_mwh is not None
        else [round(p + 35.0, 2) for p in da_price]
    )
    afrr_dn_en = (
        list(request.afrr_down_energy_eur_per_mwh)
        if request.afrr_down_energy_eur_per_mwh is not None
        else [round(p - 25.0, 2) for p in da_price]
    )
    mfrr_up_en = (
        list(request.mfrr_up_energy_eur_per_mwh)
        if request.mfrr_up_energy_eur_per_mwh is not None
        else [round(p + 55.0, 2) for p in da_price]
    )
    mfrr_dn_en = (
        list(request.mfrr_down_energy_eur_per_mwh)
        if request.mfrr_down_energy_eur_per_mwh is not None
        else [round(p - 35.0, 2) for p in da_price]
    )

    enable_peak_shaving = (
        request.enable_peak_shaving
        if request.enable_peak_shaving is not None
        else preset_peak_shaving
    )
    site_load: list[float] | None = None
    if request.site_load_kw is not None:
        site_load = list(request.site_load_kw)
    elif enable_peak_shaving or preset_include_load:
        site_load = _sample_diurnal(_SAMPLE_COMMERCIAL_LOAD_24H, n_steps, dt_hours)

    capacity_tariff = (
        request.capacity_tariff_eur_per_kw
        if request.capacity_tariff_eur_per_kw is not None
        else (preset_cap_tariff if enable_peak_shaving else 0.0)
    )
    if enable_peak_shaving and capacity_tariff == 0.0:
        capacity_tariff = 12.5

    peak_threshold = request.peak_threshold_kw
    if enable_peak_shaving and peak_threshold is None and site_load is not None:
        peak_threshold = (
            preset_peak_threshold
            if preset_peak_threshold is not None
            else round(0.75 * max(site_load), 2)
        )

    fcr_act = (
        list(request.fcr_activation_frac)
        if request.fcr_activation_frac is not None
        else _sample_diurnal(_SAMPLE_FCR_ACT_24H, n_steps, dt_hours)
    )
    afrr_up_act = (
        list(request.afrr_up_activation_frac)
        if request.afrr_up_activation_frac is not None
        else _sample_diurnal(_SAMPLE_AFRR_UP_ACT_24H, n_steps, dt_hours)
    )
    afrr_dn_act = (
        list(request.afrr_down_activation_frac)
        if request.afrr_down_activation_frac is not None
        else _sample_diurnal(_SAMPLE_AFRR_DOWN_ACT_24H, n_steps, dt_hours)
    )
    mfrr_up_act = (
        list(request.mfrr_up_activation_frac)
        if request.mfrr_up_activation_frac is not None
        else _sample_diurnal(_SAMPLE_MFRR_UP_ACT_24H, n_steps, dt_hours)
    )
    mfrr_dn_act = (
        list(request.mfrr_down_activation_frac)
        if request.mfrr_down_activation_frac is not None
        else _sample_diurnal(_SAMPLE_MFRR_DOWN_ACT_24H, n_steps, dt_hours)
    )

    bess_params = _resolve_bess_kwh_bounds(bess_spec)
    calc_payload: dict[str, Any] = {
        **bess_params,
        "dt_hours": dt_hours,
        "fcr_ler_duration_h": request.fcr_ler_duration_h,
        "afrr_reserve_h": request.afrr_reserve_h,
        "mfrr_reserve_h": request.mfrr_reserve_h,
        "fcr_block_hours": request.fcr_block_hours,
        "enforce_fcr_blocks": request.enforce_fcr_blocks,
        "min_bid_kw": request.min_bid_kw,
        "degradation_eur_per_kwh": request.degradation_eur_per_kwh,
        "non_delivery_penalty_eur_per_kwh": request.non_delivery_penalty_eur_per_kwh,
        "capacity_tariff_eur_per_kw": capacity_tariff,
        "peak_threshold_kw": peak_threshold,
        "enable_fcr": request.enable_fcr,
        "enable_afrr": request.enable_afrr,
        "enable_mfrr": request.enable_mfrr,
        "enable_da": request.enable_da,
        "enable_peak_shaving": enable_peak_shaving,
        "enable_ler_recovery": request.enable_ler_recovery,
        "da_price_eur_per_mwh": da_price,
        "fcr_capacity_eur_per_mw_h": fcr_cap,
        "afrr_up_capacity_eur_per_mw_h": afrr_up_cap,
        "afrr_down_capacity_eur_per_mw_h": afrr_dn_cap,
        "mfrr_up_capacity_eur_per_mw_h": mfrr_up_cap,
        "mfrr_down_capacity_eur_per_mw_h": mfrr_dn_cap,
        "afrr_up_energy_eur_per_mwh": afrr_up_en,
        "afrr_down_energy_eur_per_mwh": afrr_dn_en,
        "mfrr_up_energy_eur_per_mwh": mfrr_up_en,
        "mfrr_down_energy_eur_per_mwh": mfrr_dn_en,
        "fcr_activation_frac": fcr_act,
        "afrr_up_activation_frac": afrr_up_act,
        "afrr_down_activation_frac": afrr_dn_act,
        "mfrr_up_activation_frac": mfrr_up_act,
        "mfrr_down_activation_frac": mfrr_dn_act,
    }
    if site_load is not None:
        calc_payload["site_load_kw"] = site_load

    try:
        raw = evaluate_ancillary_stack_value(calc_payload)
    except ValueError as exc:
        raise AncillaryMarketsError(422, str(exc)) from exc

    alloc = raw["allocation"]
    feas = raw["feasibility"]
    sim = raw["simulation"]

    p_fcr_kw: list[float] = alloc["p_fcr_kw"]
    soc_min_kwh: float = bess_params["soc_min_kwh"]
    soc_max_kwh: float = bess_params["soc_max_kwh"]
    eta_c: float = bess_params["eta_charge"]
    eta_d: float = bess_params["eta_discharge"]
    ler_h = request.fcr_ler_duration_h

    ler_lower = [
        round(min(soc_max_kwh, soc_min_kwh + ler_h * p / eta_d), 3) for p in p_fcr_kw
    ]
    ler_upper = [
        round(max(soc_min_kwh, soc_max_kwh - ler_h * p * eta_c), 3) for p in p_fcr_kw
    ]
    soc_series = [round(v, 3) for v in sim["soc_trajectory_kwh"][:-1]]

    return RevenueStackResponse(
        data_source=data_source,
        preset_id=preset_id,
        environment_id=request.environment_id,
        environment_name=environment_name,
        country=country,
        n_steps=int(raw["n_steps"]),
        dt_hours=float(raw["dt_hours"]),
        bess_summary=BessSummary(
            energy_capacity_kwh=bess_params["energy_capacity_kwh"],
            p_charge_max_kw=bess_params["p_charge_max_kw"],
            p_discharge_max_kw=bess_params["p_discharge_max_kw"],
            soc_min_kwh=soc_min_kwh,
            soc_max_kwh=soc_max_kwh,
            soc_initial_kwh=bess_params["soc_initial_kwh"],
            eta_charge=eta_c,
            eta_discharge=eta_d,
            grid_import_limit_kw=bess_params["grid_import_limit_kw"],
            grid_export_limit_kw=bess_params["grid_export_limit_kw"],
            fcr_ler_duration_h=ler_h,
            fcr_block_hours=request.fcr_block_hours,
            strategy_mode=str(alloc.get("strategy_mode", "auto")),
        ),
        feasible=bool(raw["feasible"]),
        energy_reconciled=bool(raw["energy_reconciled"]),
        revenue_reconciled=bool(raw["revenue_reconciled"]),
        availability_factor=float(raw["availability_factor"]),
        fcr_capacity_eur=float(raw["fcr_capacity_eur"]),
        afrr_capacity_eur=float(raw["afrr_capacity_eur"]),
        afrr_energy_eur=float(raw["afrr_energy_eur"]),
        mfrr_capacity_eur=float(raw["mfrr_capacity_eur"]),
        mfrr_energy_eur=float(raw["mfrr_energy_eur"]),
        da_arbitrage_eur=float(raw["da_arbitrage_eur"]),
        ler_recovery_energy_eur=float(raw["ler_recovery_energy_eur"]),
        peak_shaving_savings_eur=float(raw["peak_shaving_savings_eur"]),
        gross_revenue_eur=float(raw["gross_revenue_eur"]),
        non_delivery_penalty_eur=float(raw["non_delivery_penalty_eur"]),
        degradation_cost_eur=float(raw["degradation_cost_eur"]),
        total_costs_eur=float(raw["total_costs_eur"]),
        net_value_eur=float(raw["net_value_eur"]),
        da_only_da_arbitrage_eur=float(raw["da_only_da_arbitrage_eur"]),
        da_only_degradation_cost_eur=float(raw["da_only_degradation_cost_eur"]),
        da_only_net_value_eur=float(raw["da_only_net_value_eur"]),
        stacking_uplift_eur=float(raw["stacking_uplift_eur"]),
        stacking_uplift_pct=(
            float(raw["stacking_uplift_pct"])
            if raw["stacking_uplift_pct"] is not None
            else None
        ),
        feasibility=FeasibilitySummary(
            feasible=bool(feas["feasible"]),
            total_violations=int(feas["total_violations"]),
            power_up_violations=int(feas["power_up_violations"]),
            power_down_violations=int(feas["power_down_violations"]),
            soc_up_violations=int(feas["soc_up_violations"]),
            soc_down_violations=int(feas["soc_down_violations"]),
            block_constancy_violations=int(feas["block_constancy_violations"]),
            min_bid_violations=int(feas["min_bid_violations"]),
            min_power_up_margin_kw=float(feas["min_power_up_margin_kw"]),
            min_power_down_margin_kw=float(feas["min_power_down_margin_kw"]),
            min_soc_up_margin_kwh=float(feas["min_soc_up_margin_kwh"]),
            min_soc_down_margin_kwh=float(feas["min_soc_down_margin_kwh"]),
        ),
        simulation_summary=SimulationSummary(
            soc_initial_kwh=float(sim["soc_initial_kwh"]),
            soc_final_kwh=float(sim["soc_final_kwh"]),
            total_charge_kwh=float(sim["total_charge_kwh"]),
            total_discharge_kwh=float(sim["total_discharge_kwh"]),
            total_throughput_kwh=float(sim["total_throughput_kwh"]),
            requested_activation_kwh=float(sim["requested_activation_kwh"]),
            delivered_activation_kwh=float(sim["delivered_activation_kwh"]),
            shortfall_activation_kwh=float(sim["shortfall_activation_kwh"]),
            soc_balance_residual_kwh=float(sim["soc_balance_residual_kwh"]),
        ),
        timeseries=RevenueStackTimeseries(
            step_labels=_build_step_labels(n_steps, dt_hours),
            p_fcr_kw=[round(v, 3) for v in p_fcr_kw],
            p_afrr_up_kw=[round(v, 3) for v in alloc["p_afrr_up_kw"]],
            p_afrr_down_kw=[round(v, 3) for v in alloc["p_afrr_down_kw"]],
            p_mfrr_up_kw=[round(v, 3) for v in alloc["p_mfrr_up_kw"]],
            p_mfrr_down_kw=[round(v, 3) for v in alloc["p_mfrr_down_kw"]],
            p_da_kw=[round(v, 3) for v in alloc["p_da_kw"]],
            p_peak_shave_kw=[round(v, 3) for v in alloc["p_peak_shave_kw"]],
            soc_kwh=soc_series,
            ler_soc_lower_kwh=ler_lower,
            ler_soc_upper_kwh=ler_upper,
            da_price_eur_per_mwh=[round(v, 2) for v in da_price],
            fcr_capacity_eur_per_mw_h=[round(v, 2) for v in fcr_cap],
            site_load_kw=[round(v, 2) for v in site_load]
            if site_load is not None
            else None,
        ),
        notes=notes,
    )


async def evaluate_portfolio_prequalification(
    db: AsyncSession,
    user_id: int,
    request: PortfolioPrequalificationRequest,
) -> PortfolioPrequalificationResponse:
    """Evaluate aggregated DER firm capacity, ENTSO-E prequalification, and activation dispatch."""
    notes: list[str] = []
    excluded_assets: list[ExcludedAssetNote] = []
    environment_name: str | None = None
    country: str | None = None
    preset_id: str | None = request.sample_preset
    data_source: PortfolioDataSource
    included_assets: list[VppAssetInput]

    if request.environment_id is not None:
        env = await environment_repo.get_environment(db, request.environment_id)
        if env is None or env.user_id != user_id:
            raise AncillaryMarketsError(404, "Environment not found")
        environment_name = env.name
        country = str(env.country)

        if request.assets is not None:
            included_assets = list(request.assets)
            data_source = "user_supplied"
            notes.append(
                f"Evaluated {len(included_assets)} user-supplied DER assets in context of environment '{env.name}'."
            )
        else:
            db_assets = await asset_repo.get_assets(db, env.id, limit=1000)
            included_assets, excluded_assets = _map_db_assets_to_vpp(db_assets)
            if not included_assets:
                raise AncillaryMarketsError(
                    400,
                    f"Environment '{env.name}' contains no electrical DER assets eligible for "
                    "balancing prequalification (supported: BATTERY, SOLAR_PV, EV_CHARGER, HEAT_PUMP, CHP).",
                )
            data_source = "database_assets_with_entsoe_defaults"
            notes.append(
                f"Hydrated {len(included_assets)} electrical DER asset(s) from environment "
                f"'{env.name}' with ENTSO-E availability, ramp, and latency defaults."
            )
            if excluded_assets:
                notes.append(
                    f"Excluded {len(excluded_assets)} thermal-only asset(s) from electrical balancing pool."
                )
    elif request.assets is not None:
        included_assets = list(request.assets)
        data_source = "user_supplied"
        notes.append(
            f"Evaluated {len(included_assets)} user-supplied DER assets at "
            f"{request.confidence_level * 100:.0f}% confidence."
        )
    else:
        resolved_preset: PortfolioPresetId = (
            request.sample_preset or "se_bengtsfors_mixed_vpp"
        )
        preset_id = resolved_preset
        preset_country, preset_assets, preset_note = _get_portfolio_preset(
            resolved_preset
        )
        country = preset_country
        included_assets = preset_assets
        data_source = "sample_preset"
        notes.append(preset_note)

    asset_dicts: list[dict[str, Any]] = [
        {
            "asset_id": a.asset_id,
            "asset_type": a.asset_type,
            "p_max_kw": a.p_max_kw,
            "availability_prob": a.availability_prob,
            "ramp_kw_per_min": a.ramp_kw_per_min,
            "response_time_s": a.response_time_s,
            "max_duration_hours": a.max_duration_hours,
            "marginal_activation_cost_eur_per_kwh": a.marginal_activation_cost_eur_per_kwh,
            "co2_kg_per_kwh": a.co2_kg_per_kwh,
        }
        for a in included_assets
    ]

    product_specs_override: dict[str, dict[str, float]] | None = None
    if request.product_specs is not None:
        product_specs_override = {
            name: override.model_dump(exclude_none=True)
            for name, override in request.product_specs.items()
        }

    base_input: dict[str, Any] = {
        "assets": asset_dicts,
        "confidence_level": request.confidence_level,
        "product_specs": product_specs_override,
    }

    activation_series = (
        list(request.activation_request_kw)
        if request.activation_request_kw is not None
        else None
    )

    try:
        raw_base = evaluate_vpp_portfolio(base_input)
        if activation_series is None and request.run_sample_activation:
            activation_series = _build_default_activation_profile(
                float(raw_base["firm_capacity"]["firm_capacity_kw"]),
                float(raw_base["firm_capacity"]["expected_capacity_kw"]),
            )

        if activation_series is not None:
            dispatch_input: dict[str, Any] = {
                **base_input,
                "activation_request_kw": activation_series,
                "step_hours": request.step_hours,
                "activation_price_eur_per_kwh": request.activation_price_eur_per_kwh,
                "capacity_price_eur_per_kw_h": request.capacity_price_eur_per_kw_h,
                "penalty_eur_per_kwh": request.penalty_eur_per_kwh,
                "enforce_ramp_limits": request.enforce_ramp_limits,
                "enforce_energy_limits": request.enforce_energy_limits,
                "include_timeseries": True,
            }
            if request.contracted_capacity_kw is not None:
                dispatch_input["contracted_capacity_kw"] = (
                    request.contracted_capacity_kw
                )
            raw = evaluate_vpp_portfolio(dispatch_input)
        else:
            raw = raw_base
    except ValueError as exc:
        raise AncillaryMarketsError(422, str(exc)) from exc

    fc = raw["firm_capacity"]
    pq = raw["prequalification"]
    disp = raw["dispatch"]

    firm_result = FirmCapacityResult(
        asset_count=int(fc["asset_count"]),
        stochastic_asset_count=int(fc["stochastic_asset_count"]),
        confidence_level=float(fc["confidence_level"]),
        method=str(fc["method"]),
        quantization_bins=(
            int(fc["quantization_bins"])
            if fc["quantization_bins"] is not None
            else None
        ),
        total_installed_kw=float(fc["total_installed_kw"]),
        expected_capacity_kw=float(fc["expected_capacity_kw"]),
        capacity_std_kw=float(fc["capacity_std_kw"]),
        firm_capacity_kw=float(fc["firm_capacity_kw"]),
        achieved_confidence=float(fc["achieved_confidence"]),
        firm_capacity_ratio=float(fc["firm_capacity_ratio"]),
        standalone_firm_capacity_sum_kw=float(fc["standalone_firm_capacity_sum_kw"]),
        pooling_gain_kw=float(fc["pooling_gain_kw"]),
        n_minus_1_kw=float(fc["n_minus_1_kw"]),
        n_minus_2_kw=float(fc["n_minus_2_kw"]),
        asset_breakdown=[
            AssetFirmBreakdown(
                asset_id=str(item["asset_id"]),
                asset_type=str(item["asset_type"]),
                p_max_kw=float(item["p_max_kw"]),
                availability_prob=float(item["availability_prob"]),
                expected_kw=float(item["expected_kw"]),
                standalone_firm_kw=float(item["standalone_firm_kw"]),
            )
            for item in fc["asset_breakdown"]
        ],
    )

    products_out: dict[str, ProductPrequalificationResult] = {}
    for prod_name, prod_data in pq["products"].items():
        spec_d = prod_data["spec"]
        products_out[prod_name] = ProductPrequalificationResult(
            product=str(prod_data["product"]),
            spec=ProductSpecSummary(
                max_response_time_s=float(spec_d["max_response_time_s"]),
                full_activation_time_s=float(spec_d["full_activation_time_s"]),
                min_duration_hours=float(spec_d["min_duration_hours"]),
                min_bid_kw=float(spec_d["min_bid_kw"]),
            ),
            method=str(prod_data["method"]),
            total_installed_kw=float(prod_data["total_installed_kw"]),
            deliverable_capacity_kw=float(prod_data["deliverable_capacity_kw"]),
            expected_deliverable_kw=float(prod_data["expected_deliverable_kw"]),
            firm_capacity_kw=float(prod_data["firm_capacity_kw"]),
            achieved_confidence=float(prod_data["achieved_confidence"]),
            n_minus_1_kw=float(prod_data["n_minus_1_kw"]),
            n_minus_2_kw=float(prod_data["n_minus_2_kw"]),
            min_bid_kw=float(prod_data["min_bid_kw"]),
            meets_min_bid=bool(prod_data["meets_min_bid"]),
            prequalified=bool(prod_data["prequalified"]),
            prequalified_capacity_kw=float(prod_data["prequalified_capacity_kw"]),
            eligible_asset_count=int(prod_data["eligible_asset_count"]),
            ineligible_asset_count=int(prod_data["ineligible_asset_count"]),
            bottlenecks=[str(b) for b in prod_data["bottlenecks"]],
            primary_bottleneck=(
                str(prod_data["primary_bottleneck"])
                if prod_data["primary_bottleneck"] is not None
                else None
            ),
            asset_results=[
                AssetProductScreening(
                    asset_id=str(ar["asset_id"]),
                    asset_type=str(ar["asset_type"]),
                    p_max_kw=float(ar["p_max_kw"]),
                    deliverable_kw=float(ar["deliverable_kw"]),
                    eligible=bool(ar["eligible"]),
                    ramp_limited=bool(ar["ramp_limited"]),
                    bottlenecks=[str(b) for b in ar["bottlenecks"]],
                    primary_bottleneck=(
                        str(ar["primary_bottleneck"])
                        if ar["primary_bottleneck"] is not None
                        else None
                    ),
                )
                for ar in prod_data["asset_results"]
            ],
        )

    preq_result = PrequalificationResult(
        confidence_level=float(pq["confidence_level"]),
        asset_count=int(pq["asset_count"]),
        products=products_out,
        prequalified_products=[str(p) for p in pq["prequalified_products"]],
        max_prequalified_capacity_kw=float(pq["max_prequalified_capacity_kw"]),
    )

    dispatch_out: VppDispatchResult | None = None
    if disp is not None and activation_series is not None:

        def _build_strategy(raw_strat: dict[str, Any]) -> DispatchStrategyReport:
            return DispatchStrategyReport(
                delivered_energy_kwh=float(raw_strat["delivered_energy_kwh"]),
                shortfall_energy_kwh=float(raw_strat["shortfall_energy_kwh"]),
                delivery_rate=float(raw_strat["delivery_rate"]),
                capacity_revenue_eur=float(raw_strat["capacity_revenue_eur"]),
                activation_revenue_eur=float(raw_strat["activation_revenue_eur"]),
                activation_cost_eur=float(raw_strat["activation_cost_eur"]),
                non_delivery_penalty_eur=float(raw_strat["non_delivery_penalty_eur"]),
                total_cost_and_penalty_eur=float(
                    raw_strat["total_cost_and_penalty_eur"]
                ),
                net_profit_eur=float(raw_strat["net_profit_eur"]),
                co2_emissions_kg=float(raw_strat["co2_emissions_kg"]),
                max_conservation_error_kw=float(raw_strat["max_conservation_error_kw"]),
                per_asset_delivered_kwh={
                    str(k): float(v)
                    for k, v in raw_strat["per_asset_delivered_kwh"].items()
                },
                per_asset_activation_cost_eur={
                    str(k): float(v)
                    for k, v in raw_strat["per_asset_activation_cost_eur"].items()
                },
                delivered_kw=(
                    [round(float(v), 3) for v in raw_strat["delivered_kw"]]
                    if raw_strat.get("delivered_kw") is not None
                    else None
                ),
                shortfall_kw=(
                    [round(float(v), 3) for v in raw_strat["shortfall_kw"]]
                    if raw_strat.get("shortfall_kw") is not None
                    else None
                ),
            )

        comp = disp["comparison"]
        dispatch_out = VppDispatchResult(
            step_count=int(disp["step_count"]),
            step_hours=float(disp["step_hours"]),
            horizon_hours=float(disp["horizon_hours"]),
            event_count=int(disp["event_count"]),
            contracted_capacity_kw=float(disp["contracted_capacity_kw"]),
            requested_energy_kwh=float(disp["requested_energy_kwh"]),
            activation_request_kw=[round(v, 3) for v in activation_series],
            merit_order=_build_strategy(disp["merit_order"]),
            pro_rata=_build_strategy(disp["pro_rata"]),
            comparison=DispatchComparison(
                activation_cost_savings_eur=float(comp["activation_cost_savings_eur"]),
                shortfall_reduction_kwh=float(comp["shortfall_reduction_kwh"]),
                total_cost_and_penalty_savings_eur=float(
                    comp["total_cost_and_penalty_savings_eur"]
                ),
                net_profit_gain_eur=float(comp["net_profit_gain_eur"]),
                co2_delta_kg=float(comp["co2_delta_kg"]),
            ),
        )

    return PortfolioPrequalificationResponse(
        data_source=data_source,
        preset_id=preset_id,
        environment_id=request.environment_id,
        environment_name=environment_name,
        country=country,
        included_assets=included_assets,
        excluded_assets=excluded_assets,
        firm_capacity=firm_result,
        prequalification=preq_result,
        dispatch=dispatch_out,
        notes=notes,
    )
