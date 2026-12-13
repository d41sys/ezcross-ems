"""End-to-End District Study Workflow Orchestrator & Multi-Criteria Portfolio Scorecard Service.

Coordinates all six stages of a reproducible district energy study:
1. Dual site-model adaptation and validation (``site_model_v1`` + ``site_validation``)
2. Real DB environment hydration or labelled sample-preset profile synthesis
3. Forecast uncertainty banding (P10/P50/P90) and Seasonal-Naive skill evaluation
4. Baseline vs candidate rolling-horizon dispatch and dynamic tariff reconciliation
5. Unified 7-pillar EMS portfolio scorecard and MCDA / TOPSIS / Pareto / OAT ranking
6. Canonical SHA-256 study manifest, HMAC-SHA256 signing, and deterministic replay audit
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import math
from collections.abc import Sequence
from typing import Any, Literal, cast

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import AssetType, ProfileKind
from app.repositories.asset import get_assets
from app.repositories.building import get_buildings
from app.repositories.building_timeseries import list_building_timeseries
from app.repositories.environment import get_environment
from app.repositories.lec import get_lecs_by_environment
from app.schemas.study_pipeline import (
    CandidateStrategyId,
    DataSourceTag,
    DispatchComparisonOut,
    DispatchStrategyResultOut,
    ForecastEvaluationOut,
    PipelineStageSummary,
    PortfolioScorecardRequest,
    PortfolioScorecardResponse,
    ProfilesSummaryOut,
    ReplayVerifyRequest,
    ReplayVerifyResponse,
    SamplePresetId,
    SiteValidationIssueOut,
    SiteValidationStageOut,
    StageStatus,
    StudyCountry,
    StudyPackageOut,
    StudyPipelineAssetInput,
    StudyPipelineRunRequest,
    StudyPipelineRunResponse,
)
from app.services.calculations import (
    demand_electricity,
    ems_portfolio_scorecard,
    forecast_demand,
    forecast_pv,
    outdoor_temperature,
    rolling_horizon_dispatch,
    site_model_v1,
    site_validation,
    tariff_structures,
)

PIPELINE_VERSION: str = "1.0.0"
PACKAGE_VERSION: str = "1.0.0"
BASELINE_ID: str = "no_flexibility_baseline"
_REFERENCE_YEAR_START = datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC)
_HOURS_PER_YEAR: int = 8760
_INVARIANT_TOL: float = 1e-6

# Country-specific tariff, tax, emission, and geographic defaults for NL / SE / BE.
_COUNTRY_DEFAULTS: dict[StudyCountry, dict[str, Any]] = {
    "NL": {
        "latitude": 52.1,
        "import_base_eur_per_mwh": 240.0,
        "import_amp_eur_per_mwh": 95.0,
        "export_eur_per_mwh": 65.0,
        "imbalance_eur_per_mwh": 135.0,
        "energy_tax_eur_per_kwh": 0.1088,
        "fixed_daily_fee_eur": 2.50,
        "vat_rate": 0.21,
        "co2_kg_per_kwh": 0.27,
        "capacity_tariff_eur_per_kw_yr": 48.0,
        "gas_price_eur_per_mwh_th": 92.0,
    },
    "SE": {
        "latitude": 59.3,
        "import_base_eur_per_mwh": 125.0,
        "import_amp_eur_per_mwh": 55.0,
        "export_eur_per_mwh": 45.0,
        "imbalance_eur_per_mwh": 95.0,
        "energy_tax_eur_per_kwh": 0.042,
        "fixed_daily_fee_eur": 2.20,
        "vat_rate": 0.25,
        "co2_kg_per_kwh": 0.04,
        "capacity_tariff_eur_per_kw_yr": 54.0,
        "gas_price_eur_per_mwh_th": 85.0,
    },
    "BE": {
        "latitude": 50.8,
        "import_base_eur_per_mwh": 255.0,
        "import_amp_eur_per_mwh": 100.0,
        "export_eur_per_mwh": 60.0,
        "imbalance_eur_per_mwh": 140.0,
        "energy_tax_eur_per_kwh": 0.085,
        "fixed_daily_fee_eur": 2.40,
        "vat_rate": 0.21,
        "co2_kg_per_kwh": 0.16,
        "capacity_tariff_eur_per_kw_yr": 62.0,
        "gas_price_eur_per_mwh_th": 88.0,
    },
}

_SAMPLE_PRESETS: dict[SamplePresetId, dict[str, Any]] = {
    "nl_office_pv_bess": {
        "site_id": "sample-nl-office-pv-bess",
        "site_name": "NL Commercial Office PV + BESS",
        "sample_label": "Sample scenario (labelled): NL Commercial Office PV + BESS",
        "country": "NL",
        "latitude": 52.1,
        "grid_import_limit_kw": 400.0,
        "grid_export_limit_kw": 250.0,
        "buildings": [
            {
                "name": "Office Building North",
                "building_type": "OFFICE",
                "floor_area_m2": 4500.0,
            }
        ],
        "assets": [
            {
                "id": "pv-rooftop-1",
                "name": "Rooftop Solar PV",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 250.0,
                "efficiency": 0.96,
                "curtailment_allowed": True,
            },
            {
                "id": "bess-main-1",
                "name": "Commercial BESS",
                "asset_type": "BATTERY",
                "capacity_kw": 150.0,
                "storage_kwh": 400.0,
                "efficiency": 0.92,
                "min_soc": 0.10,
                "max_soc": 0.90,
                "initial_soc": 0.50,
            },
        ],
        "include_heat": False,
    },
    "nl_congested_zero_export": {
        "site_id": "sample-nl-congested-zero-export",
        "site_name": "NL Zero-Export Congested Industrial Site",
        "sample_label": (
            "Sample scenario (labelled): NL Zero-Export Congested Industrial Site"
        ),
        "country": "NL",
        "latitude": 51.45,
        "grid_import_limit_kw": 350.0,
        "grid_export_limit_kw": 0.0,
        "buildings": [
            {
                "name": "Production Hall A",
                "building_type": "PRODUCTION",
                "floor_area_m2": 5000.0,
            }
        ],
        "assets": [
            {
                "id": "pv-hall-1",
                "name": "Hall Rooftop PV Array",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 320.0,
                "efficiency": 0.95,
                "curtailment_allowed": True,
            },
            {
                "id": "bess-congestion-1",
                "name": "Congestion Relief BESS",
                "asset_type": "BATTERY",
                "capacity_kw": 200.0,
                "storage_kwh": 500.0,
                "efficiency": 0.92,
                "min_soc": 0.10,
                "max_soc": 0.90,
                "initial_soc": 0.40,
            },
        ],
        "include_heat": False,
    },
    "se_campus_multi_energy": {
        "site_id": "sample-se-campus-multi-energy",
        "site_name": "SE Campus Multi-Energy District",
        "sample_label": ("Sample scenario (labelled): SE Campus Multi-Energy District"),
        "country": "SE",
        "latitude": 59.3,
        "grid_import_limit_kw": 600.0,
        "grid_export_limit_kw": 300.0,
        "buildings": [
            {
                "name": "Academic Hall",
                "building_type": "SCHOOL",
                "floor_area_m2": 3600.0,
            },
            {
                "name": "Research Wing",
                "building_type": "OFFICE",
                "floor_area_m2": 2400.0,
            },
        ],
        "assets": [
            {
                "id": "pv-campus-1",
                "name": "Campus Solar PV",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 280.0,
                "efficiency": 0.96,
                "curtailment_allowed": True,
            },
            {
                "id": "bess-campus-1",
                "name": "District BESS",
                "asset_type": "BATTERY",
                "capacity_kw": 250.0,
                "storage_kwh": 750.0,
                "efficiency": 0.91,
                "min_soc": 0.10,
                "max_soc": 0.90,
                "initial_soc": 0.50,
            },
            {
                "id": "hp-campus-1",
                "name": "Central Heat Pump",
                "asset_type": "HEAT_PUMP",
                "capacity_kw": 60.0,
                "thermal_capacity_kw": 200.0,
                "cop": 3.4,
            },
            {
                "id": "tes-campus-1",
                "name": "Thermal Buffer Tank",
                "asset_type": "THERMAL_STORAGE",
                "capacity_kw": 120.0,
                "storage_kwh": 400.0,
                "efficiency": 0.95,
            },
        ],
        "include_heat": True,
    },
    "be_living_lab_lec": {
        "site_id": "sample-be-living-lab-lec",
        "site_name": "BE Living Lab Local Energy Community",
        "sample_label": (
            "Sample scenario (labelled): BE Living Lab Local Energy Community"
        ),
        "country": "BE",
        "latitude": 50.8,
        "grid_import_limit_kw": 450.0,
        "grid_export_limit_kw": 220.0,
        "buildings": [
            {
                "name": "Mixed Community Hub",
                "building_type": "MIXED",
                "floor_area_m2": 3800.0,
            }
        ],
        "assets": [
            {
                "id": "pv-lec-1",
                "name": "Shared Community PV",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 200.0,
                "efficiency": 0.96,
                "curtailment_allowed": True,
            },
            {
                "id": "bess-lec-1",
                "name": "Community Shared BESS",
                "asset_type": "BATTERY",
                "capacity_kw": 120.0,
                "storage_kwh": 320.0,
                "efficiency": 0.92,
                "min_soc": 0.10,
                "max_soc": 0.90,
                "initial_soc": 0.50,
            },
            {
                "id": "ev-lec-1",
                "name": "Shared EV Charging Plaza",
                "asset_type": "EV_CHARGER",
                "capacity_kw": 66.0,
                "connector_count": 6,
                "efficiency": 0.94,
            },
            {
                "id": "hp-lec-1",
                "name": "LEC Heat Pump",
                "asset_type": "HEAT_PUMP",
                "capacity_kw": 35.0,
                "thermal_capacity_kw": 112.0,
                "cop": 3.2,
            },
        ],
        "include_heat": True,
    },
}

_STRATEGY_LABELS: dict[CandidateStrategyId, str] = {
    "self_consumption_bess": "Self-Consumption BESS Dispatch",
    "tariff_arbitrage_bess": "Dynamic Tariff Arbitrage + Peak Shaving",
    "zero_export_congested": "Zero-Export Congestion Compliance",
    "low_imbalance_reserve": "Low-Imbalance BRP + FaaS Reserve",
}

_HEAT_SUPPLY_ASSET_TYPES: frozenset[str] = frozenset(
    {"HEAT_PUMP", "BOILER", "CHP", "SOLAR_THERMAL", "THERMAL_STORAGE"}
)


# ---------------------------------------------------------------------------
# Canonical JSON Normalization & HMAC-SHA256 Signing Helpers
# ---------------------------------------------------------------------------


def canonicalize_json_numbers(value: Any) -> Any:
    """Normalize finite integral floats to ints (skipping bool) recursively.

    Ensures Python ``json.dumps`` produces byte-for-byte identical JSON to
    browser ``JSON.stringify`` where ``100.0`` serializes as ``100``.
    """
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite number encountered: {value!r}")
        if value == 0.0:
            return 0
        if value.is_integer():
            return int(value)
        return value
    if isinstance(value, (list, tuple)):
        return [canonicalize_json_numbers(item) for item in value]
    if isinstance(value, dict):
        return {str(k): canonicalize_json_numbers(v) for k, v in value.items()}
    return value


def _canonical_sha256(obj: Any) -> str:
    """Compute SHA-256 hex digest over number-canonicalized sorted JSON."""
    import json  # noqa: PLC0415

    normalized = canonicalize_json_numbers(obj)
    payload = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _sign_fingerprint(fingerprint_sha256: str) -> str:
    """Compute deterministic HMAC-SHA256 signature over a study fingerprint."""
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        fingerprint_sha256.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _round6(val: float) -> float:
    rounded = round(float(val), 6)
    return 0.0 if rounded == 0.0 else rounded


def _round4(val: float) -> float:
    rounded = round(float(val), 4)
    return 0.0 if rounded == 0.0 else rounded


# ---------------------------------------------------------------------------
# Dual Site-Model Adapter (site_model_v1 + site_validation)
# ---------------------------------------------------------------------------


def _normalize_efficiency_fraction(
    raw_eff: float | None, default: float = 0.92
) -> float:
    if raw_eff is None or not math.isfinite(raw_eff) or raw_eff <= 0.0:
        return default
    if raw_eff > 1.0 and raw_eff <= 100.0:
        return max(0.5, min(1.0, raw_eff / 100.0))
    return max(0.5, min(1.0, raw_eff))


def _normalize_cop(raw_cop: float | None, default: float = 3.2) -> float:
    if raw_cop is None or not math.isfinite(raw_cop) or raw_cop <= 1.0:
        return default
    return min(8.0, raw_cop)


def _adapt_asset_to_site_model_v1(
    asset: dict[str, Any],
    *,
    grid_import_limit_kw: float,
    grid_export_limit_kw: float,
    annual_elec_kwh: float,
    annual_heat_kwh: float,
) -> dict[str, Any]:
    """Convert normalized internal asset into SiteModelV1 asset with percentage params."""
    atype = str(asset["asset_type"])
    cap = max(float(asset.get("capacity_kw", 10.0)), 0.1)
    eff_frac = _normalize_efficiency_fraction(asset.get("efficiency"))
    eff_pct = round(eff_frac * 100.0, 2)

    params: dict[str, Any]
    if atype == "SOLAR_PV":
        params = {
            "capacity_kwp": cap,
            "inverter_efficiency_pct": max(50.0, min(100.0, eff_pct)),
        }
    elif atype == "SOLAR_THERMAL":
        params = {
            "capacity_kw_th": cap,
            "efficiency_pct": max(10.0, min(100.0, eff_pct)),
        }
    elif atype == "BATTERY":
        storage_kwh = max(float(asset.get("storage_kwh") or (cap * 2.0)), 1.0)
        raw_min = asset.get("min_soc")
        raw_max = asset.get("max_soc")
        raw_init = asset.get("initial_soc")
        min_soc = float(raw_min) if raw_min is not None else 0.1
        max_soc = float(raw_max) if raw_max is not None else 0.9
        init_soc = float(raw_init) if raw_init is not None else 0.5
        params = {
            "power_kw": cap,
            "storage_kwh": storage_kwh,
            "round_trip_efficiency_pct": max(50.0, min(100.0, eff_pct)),
            "soc_min_pct": round(min_soc * 100.0, 2),
            "soc_max_pct": round(max_soc * 100.0, 2),
            "initial_soc_pct": round(init_soc * 100.0, 2),
        }
    elif atype == "EV_CHARGER":
        connectors = float(asset.get("connector_count") or max(1, round(cap / 11.0)))
        params = {
            "max_power_kw": cap,
            "connector_count": max(1.0, min(500.0, connectors)),
            "efficiency_pct": max(50.0, min(100.0, eff_pct)),
        }
    elif atype == "HEAT_PUMP":
        cop = _normalize_cop(asset.get("cop"))
        th_cap = float(asset.get("thermal_capacity_kw") or (cap * cop))
        params = {
            "thermal_capacity_kw": max(th_cap, 0.1),
            "cop_nominal": cop,
            "electric_capacity_kw": cap,
        }
    elif atype == "THERMAL_STORAGE":
        storage_kwh = max(float(asset.get("storage_kwh") or (cap * 3.0)), 1.0)
        params = {
            "storage_kwh_th": storage_kwh,
            "max_power_kw_th": cap,
        }
    elif atype == "BOILER":
        params = {
            "thermal_capacity_kw": cap,
            "efficiency_pct": max(50.0, min(105.0, eff_pct)),
        }
    elif atype == "CHP":
        th_cap = float(asset.get("thermal_capacity_kw") or (cap * 1.4))
        params = {
            "electric_capacity_kw": cap,
            "thermal_capacity_kw": max(th_cap, 0.1),
            "electric_efficiency_pct": 35.0,
            "thermal_efficiency_pct": 50.0,
        }
    elif atype == "P2X":
        params = {
            "electric_input_kw": cap,
            "conversion_efficiency_pct": max(30.0, min(95.0, eff_pct)),
        }
    elif atype == "GRID":
        params = {
            "import_limit_kw": grid_import_limit_kw,
            "export_limit_kw": grid_export_limit_kw,
        }
    elif atype == "BUILDING":
        floor_area = max(float(asset.get("floor_area_m2") or 1000.0), 1.0)
        params = {"floor_area_m2": floor_area}
    elif atype == "ELECTRICITY_DEMAND":
        params = {"annual_demand_kwh": max(annual_elec_kwh, 1.0)}
    elif atype == "HEAT_DEMAND":
        params = {"annual_demand_kwh_th": max(annual_heat_kwh, 1.0)}
    else:  # BUS
        params = {"rated_power_kw": max(cap, 1.0)}

    return {
        "id": str(asset["id"]),
        "name": str(asset.get("name") or asset["id"]),
        "asset_type": atype,
        "params": params,
    }


def _adapt_asset_to_site_validation(asset: dict[str, Any]) -> dict[str, Any]:
    """Convert normalized internal asset into flat site_validation asset (0-1 fractions)."""
    raw_type = str(asset["asset_type"])
    # site_validation.CANONICAL_ASSET_TYPES does not include BUILDING; map cleanly.
    atype = "ELECTRICITY_DEMAND" if raw_type == "BUILDING" else raw_type
    cap = max(float(asset.get("capacity_kw", 10.0)), 0.1)

    flat: dict[str, Any] = {
        "id": str(asset["id"]),
        "asset_type": atype,
    }
    if atype in site_validation.CAPACITY_REQUIRED_TYPES:
        flat["capacity_kw"] = cap
    if atype in site_validation.STORAGE_REQUIRED_TYPES:
        flat["storage_kwh"] = max(float(asset.get("storage_kwh") or (cap * 2.0)), 1.0)

    if atype == "HEAT_PUMP":
        flat["cop"] = _normalize_cop(asset.get("cop"))
    elif atype == "CHP":
        flat["electric_efficiency"] = 0.35
        flat["thermal_efficiency"] = 0.50
    elif atype in (
        "SOLAR_PV",
        "SOLAR_THERMAL",
        "BATTERY",
        "EV_CHARGER",
        "THERMAL_STORAGE",
        "BOILER",
        "P2X",
    ):
        flat["efficiency"] = _normalize_efficiency_fraction(asset.get("efficiency"))

    if atype == "BATTERY":
        raw_min = asset.get("min_soc")
        raw_max = asset.get("max_soc")
        raw_init = asset.get("initial_soc")
        flat["min_soc"] = float(raw_min) if raw_min is not None else 0.10
        flat["max_soc"] = float(raw_max) if raw_max is not None else 0.90
        flat["initial_soc"] = float(raw_init) if raw_init is not None else 0.50
    if atype == "SOLAR_PV":
        flat["curtailment_allowed"] = bool(asset.get("curtailment_allowed", True))

    return flat


def _build_dual_site_models(
    *,
    site_id: str,
    site_name: str,
    country: StudyCountry,
    grid_import_limit_kw: float,
    grid_export_limit_kw: float,
    raw_assets: list[dict[str, Any]],
    annual_elec_kwh: float,
    annual_heat_kwh: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build both SiteModelV1 and site_validation canonical dicts with valid topology."""
    assets_list: list[dict[str, Any]] = [dict(a) for a in raw_assets]
    existing_types = {str(a["asset_type"]) for a in assets_list}
    existing_ids = {str(a["id"]) for a in assets_list}

    grid_id = "grid-pcc"
    if "GRID" not in existing_types:
        while grid_id in existing_ids:
            grid_id = f"{grid_id}-1"
        assets_list.append(
            {
                "id": grid_id,
                "name": "Grid Point of Common Coupling",
                "asset_type": "GRID",
                "capacity_kw": max(grid_import_limit_kw, 1.0),
            }
        )
        existing_ids.add(grid_id)
    else:
        grid_id = next(str(a["id"]) for a in assets_list if a["asset_type"] == "GRID")

    elec_demand_id = "elec-demand-site"
    if "ELECTRICITY_DEMAND" not in existing_types:
        while elec_demand_id in existing_ids:
            elec_demand_id = f"{elec_demand_id}-1"
        assets_list.append(
            {
                "id": elec_demand_id,
                "name": "Site Electricity Demand",
                "asset_type": "ELECTRICITY_DEMAND",
                "capacity_kw": max(annual_elec_kwh / 3000.0, 1.0),
            }
        )
        existing_ids.add(elec_demand_id)

    has_heat_supply = bool(existing_types & _HEAT_SUPPLY_ASSET_TYPES)
    heat_demand_id: str | None = None
    if annual_heat_kwh > 0.0 and has_heat_supply:
        if "HEAT_DEMAND" not in existing_types:
            heat_demand_id = "heat-demand-site"
            while heat_demand_id in existing_ids:
                heat_demand_id = f"{heat_demand_id}-1"
            assets_list.append(
                {
                    "id": heat_demand_id,
                    "name": "Site Thermal Demand",
                    "asset_type": "HEAT_DEMAND",
                    "capacity_kw": max(annual_heat_kwh / 2500.0, 1.0),
                }
            )
            existing_ids.add(heat_demand_id)
        else:
            heat_demand_id = next(
                str(a["id"]) for a in assets_list if a["asset_type"] == "HEAT_DEMAND"
            )

    v1_assets = [
        _adapt_asset_to_site_model_v1(
            a,
            grid_import_limit_kw=grid_import_limit_kw,
            grid_export_limit_kw=grid_export_limit_kw,
            annual_elec_kwh=annual_elec_kwh,
            annual_heat_kwh=annual_heat_kwh,
        )
        for a in assets_list
    ]
    sv_assets = [_adapt_asset_to_site_validation(a) for a in assets_list]

    v1_connections: list[dict[str, Any]] = []
    sv_connections: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()
    conn_idx = 0

    for sv_asset in sv_assets:
        aid = str(sv_asset["id"])
        atype = str(sv_asset["asset_type"])
        carriers = site_validation.ASSET_CARRIERS.get(atype, frozenset())

        if "electricity" in carriers and aid != grid_id:
            edge = (min(grid_id, aid), max(grid_id, aid), "electricity")
            if edge not in seen_edges:
                seen_edges.add(edge)
                conn_idx += 1
                cid = f"conn-elec-{conn_idx}"
                rated = max(
                    float(sv_asset.get("capacity_kw") or grid_import_limit_kw),
                    1.0,
                )
                v1_connections.append(
                    {
                        "id": cid,
                        "source_id": grid_id,
                        "target_id": aid,
                        "connection_type": "ELECTRIC_AC",
                        "params": {
                            "rated_capacity_kw": rated,
                            "bidirectional": True,
                        },
                    }
                )
                sv_connections.append(
                    {
                        "id": cid,
                        "source_id": grid_id,
                        "target_id": aid,
                        "carrier": "electricity",
                    }
                )

        if heat_demand_id is not None and "heat" in carriers and aid != heat_demand_id:
            edge = (min(aid, heat_demand_id), max(aid, heat_demand_id), "heat")
            if edge not in seen_edges:
                seen_edges.add(edge)
                conn_idx += 1
                cid = f"conn-heat-{conn_idx}"
                rated = max(float(sv_asset.get("capacity_kw") or 50.0), 1.0)
                v1_connections.append(
                    {
                        "id": cid,
                        "source_id": aid,
                        "target_id": heat_demand_id,
                        "connection_type": "THERMAL_HEAT",
                        "params": {
                            "rated_capacity_kw": rated,
                            "bidirectional": False,
                        },
                    }
                )
                sv_connections.append(
                    {
                        "id": cid,
                        "source_id": aid,
                        "target_id": heat_demand_id,
                        "carrier": "heat",
                    }
                )

    v1_model = site_model_v1.create_site_model(
        site_id=site_id,
        name=site_name,
        country=country,
        grid_import_limit_kw=grid_import_limit_kw,
        grid_export_limit_kw=grid_export_limit_kw,
        assets=v1_assets,
        connections=v1_connections,
    )
    sv_model: dict[str, Any] = {
        "id": site_id,
        "grid_export_limit_kw": grid_export_limit_kw,
        "assets": sv_assets,
        "connections": sv_connections,
    }
    return canonicalize_json_numbers(v1_model), canonicalize_json_numbers(sv_model)


# ---------------------------------------------------------------------------
# Profile Synthesis, Tariff, and Forecast Evaluation Helpers
# ---------------------------------------------------------------------------


def _slice_circular(series: Sequence[float], start: int, length: int) -> list[float]:
    n = len(series)
    if n == 0:
        return [0.0] * length
    return [float(series[(start + i) % n]) for i in range(length)]


def _resample_to_hourly(values: Sequence[float], cadence_minutes: int) -> list[float]:
    if not values:
        return []
    if cadence_minutes == 60:
        return [max(0.0, float(v)) for v in values]
    if cadence_minutes < 60 and 60 % cadence_minutes == 0:
        step = 60 // cadence_minutes
        out: list[float] = []
        for idx in range(0, len(values), step):
            chunk = values[idx : idx + step]
            out.append(max(0.0, math.fsum(float(v) for v in chunk) / len(chunk)))
        return out
    return [max(0.0, float(v)) for v in values]


def _generate_tou_prices(
    country: StudyCountry, horizon_hours: int, start_hour: int
) -> tuple[list[float], list[float]]:
    cfg = _COUNTRY_DEFAULTS[country]
    base = float(cfg["import_base_eur_per_mwh"])
    amp = float(cfg["import_amp_eur_per_mwh"])
    export_base = float(cfg["export_eur_per_mwh"])

    import_prices: list[float] = []
    export_prices: list[float] = []
    for i in range(horizon_hours):
        h = (start_hour + i) % 24
        day = ((start_hour + i) // 24) % 7
        weekend_mult = 0.88 if day >= 5 else 1.0
        # Double-peaked European day-ahead diurnal curve (morning 08h + evening 18-20h)
        morning = math.exp(-0.5 * ((h - 8.5) / 2.0) ** 2)
        evening = math.exp(-0.5 * ((h - 19.0) / 2.2) ** 2)
        solar_dip = -0.35 * math.exp(-0.5 * ((h - 13.0) / 2.0) ** 2)
        night_dip = -0.45 * math.exp(-0.5 * ((min(h, 24 - h) - 3.0) / 2.5) ** 2)
        price_mwh = max(
            15.0,
            (base + amp * (0.45 * morning + 0.85 * evening + solar_dip + night_dip))
            * weekend_mult,
        )
        export_mwh = max(
            5.0,
            export_base * (1.0 + 0.25 * evening + 0.5 * solar_dip) * weekend_mult,
        )
        import_prices.append(_round4(price_mwh))
        export_prices.append(_round4(export_mwh))
    return import_prices, export_prices


def _build_deterministic_forecast(
    *,
    actual_load_kw: list[float],
    actual_pv_kw: list[float],
    pv_p10_kw: list[float],
    pv_p90_kw: list[float],
    seed: int,
) -> dict[str, Any]:
    """Generate deterministic day-ahead forecast + P10/P50/P90 + Naive Skill Score."""
    horizon = len(actual_load_kw)
    forecast_load: list[float] = []
    forecast_pv_p50: list[float] = []
    net_p10: list[float] = []
    net_p50: list[float] = []
    net_p90: list[float] = []

    phase_l = ((seed * 2654435761) % 360) * (math.pi / 180.0)
    phase_p = (((seed + 17) * 2246822519) % 360) * (math.pi / 180.0)

    for t in range(horizon):
        load_err = 0.045 * math.sin(
            2.0 * math.pi * t / 19.0 + phase_l
        ) + 0.025 * math.cos(2.0 * math.pi * t / 7.0 - phase_l)
        pv_err = 0.065 * math.sin(2.0 * math.pi * t / 13.0 + phase_p)

        fl = max(0.0, actual_load_kw[t] * (1.0 + load_err))
        fp = max(0.0, actual_pv_kw[t] * (1.0 + pv_err))
        forecast_load.append(_round4(fl))
        forecast_pv_p50.append(_round4(fp))

        load_half_band = max(0.12 * fl, 0.5)
        pv_low = min(pv_p10_kw[t], fp)
        pv_high = max(pv_p90_kw[t], fp)
        pv_half_band = 0.5 * (pv_high - pv_low)
        net_half_band = math.hypot(load_half_band, pv_half_band)
        net_mid = fl - fp
        net_p50.append(_round4(net_mid))
        net_p10.append(_round4(net_mid - net_half_band))
        net_p90.append(_round4(net_mid + net_half_band))

    actual_net = [
        l_val - p_val for l_val, p_val in zip(actual_load_kw, actual_pv_kw, strict=True)
    ]
    naive_lag = 24 if horizon >= 48 else 1

    sq_err: list[float] = []
    abs_err: list[float] = []
    naive_sq_err: list[float] = []
    naive_abs_err: list[float] = []
    covered = 0

    for t in range(naive_lag, horizon):
        e = net_p50[t] - actual_net[t]
        ne = actual_net[t - naive_lag] - actual_net[t]
        sq_err.append(e * e)
        abs_err.append(abs(e))
        naive_sq_err.append(ne * ne)
        naive_abs_err.append(abs(ne))

    for t in range(horizon):
        if net_p10[t] - 1e-6 <= actual_net[t] <= net_p90[t] + 1e-6:
            covered += 1

    n_eval = max(1, len(sq_err))
    rmse_kw = math.sqrt(math.fsum(sq_err) / n_eval)
    mae_kw = math.fsum(abs_err) / n_eval
    naive_rmse_kw = math.sqrt(math.fsum(naive_sq_err) / n_eval)
    naive_mae_kw = math.fsum(naive_abs_err) / n_eval
    rmse_skill = 1.0 - (rmse_kw / naive_rmse_kw) if naive_rmse_kw > 1e-12 else None
    mae_delta = mae_kw - naive_mae_kw
    coverage_pct = (covered / horizon) * 100.0 if horizon > 0 else 0.0

    return {
        "naive_lag_steps": naive_lag,
        "rmse_kw": _round4(rmse_kw),
        "mae_kw": _round4(mae_kw),
        "naive_rmse_kw": _round4(naive_rmse_kw),
        "naive_mae_kw": _round4(naive_mae_kw),
        "rmse_skill_score": _round4(rmse_skill) if rmse_skill is not None else None,
        "mae_delta_kw": _round4(mae_delta),
        "p10_p90_coverage_pct": _round4(coverage_pct),
        "forecast_load_kw": forecast_load,
        "forecast_pv_p50_kw": forecast_pv_p50,
        "forecast_pv_p10_kw": [_round4(v) for v in pv_p10_kw],
        "forecast_pv_p90_kw": [_round4(v) for v in pv_p90_kw],
        "forecast_net_load_p50_kw": net_p50,
        "forecast_net_load_p10_kw": net_p10,
        "forecast_net_load_p90_kw": net_p90,
    }


def _extract_bess_aggregate(assets: list[dict[str, Any]]) -> dict[str, float]:
    """Aggregate all BATTERY assets into one equivalent BESS envelope for dispatch."""
    batteries = [a for a in assets if a["asset_type"] == "BATTERY"]
    if not batteries:
        return {
            "capacity_kwh": 0.0,
            "max_charge_kw": 0.0,
            "max_discharge_kw": 0.0,
            "min_soc": 0.10,
            "max_soc": 0.90,
            "initial_soc": 0.50,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        }
    total_kwh = math.fsum(
        max(float(b.get("storage_kwh") or (float(b["capacity_kw"]) * 2.0)), 1.0)
        for b in batteries
    )
    total_kw = math.fsum(max(float(b["capacity_kw"]), 0.1) for b in batteries)
    weighted_rte = (
        math.fsum(
            _normalize_efficiency_fraction(b.get("efficiency"), 0.92)
            * max(float(b.get("storage_kwh") or (float(b["capacity_kw"]) * 2.0)), 1.0)
            for b in batteries
        )
        / total_kwh
    )
    one_way_eff = math.sqrt(max(0.5, min(1.0, weighted_rte)))
    min_soc = max(
        0.0,
        min(
            0.4,
            math.fsum(
                float(b["min_soc"] if b.get("min_soc") is not None else 0.10)
                for b in batteries
            )
            / len(batteries),
        ),
    )
    max_soc = max(
        min_soc + 0.1,
        min(
            1.0,
            math.fsum(
                float(b["max_soc"] if b.get("max_soc") is not None else 0.90)
                for b in batteries
            )
            / len(batteries),
        ),
    )
    init_soc = max(
        min_soc,
        min(
            max_soc,
            math.fsum(
                float(b["initial_soc"] if b.get("initial_soc") is not None else 0.50)
                for b in batteries
            )
            / len(batteries),
        ),
    )
    return {
        "capacity_kwh": _round4(total_kwh),
        "max_charge_kw": _round4(total_kw),
        "max_discharge_kw": _round4(total_kw),
        "min_soc": _round4(min_soc),
        "max_soc": _round4(max_soc),
        "initial_soc": _round4(init_soc),
        "charge_efficiency": _round4(one_way_eff),
        "discharge_efficiency": _round4(one_way_eff),
    }


def _build_strategy_committed_schedule(
    *,
    strategy_id: str,
    forecast_load_kw: list[float],
    forecast_pv_kw: list[float],
    import_prices_mwh: list[float],
    bess: dict[str, float],
    grid_import_limit_kw: float,
    grid_export_limit_kw: float,
    dt_hours: float,
) -> tuple[list[float], dict[str, float], float, float]:
    """Build committed schedule, BESS config, export limit, and FaaS reserve revenue."""
    horizon = len(forecast_load_kw)
    raw_net = [fl - fp for fl, fp in zip(forecast_load_kw, forecast_pv_kw, strict=True)]

    if strategy_id == BASELINE_ID:
        zero_bess = {
            **bess,
            "capacity_kwh": 0.0,
            "max_charge_kw": 0.0,
            "max_discharge_kw": 0.0,
        }
        sched = [
            max(-grid_export_limit_kw, min(grid_import_limit_kw, val))
            for val in raw_net
        ]
        return sched, zero_bess, grid_export_limit_kw, 0.0

    strat_bess = dict(bess)
    eff_export_limit = grid_export_limit_kw
    faas_revenue_eur = 0.0
    cap_kwh = bess["capacity_kwh"]
    p_max = bess["max_discharge_kw"]
    p_chg = bess["max_charge_kw"]
    eta_c = bess["charge_efficiency"]
    eta_d = bess["discharge_efficiency"]

    if strategy_id == "zero_export_congested":
        eff_export_limit = 0.0

    if strategy_id == "low_imbalance_reserve" and cap_kwh > 0.0:
        span = bess["max_soc"] - bess["min_soc"]
        pad = min(0.08, span * 0.15)
        strat_bess["min_soc"] = _round4(bess["min_soc"] + pad)
        strat_bess["max_soc"] = _round4(bess["max_soc"] - pad)
        strat_bess["initial_soc"] = _round4(
            max(strat_bess["min_soc"], min(strat_bess["max_soc"], bess["initial_soc"]))
        )
        # FaaS reserve headroom remuneration (EUR/MW/h * reserve MW * horizon hours)
        reserve_mw = (0.35 * p_max) / 1000.0
        faas_revenue_eur = reserve_mw * 14.5 * horizon * dt_hours

    if cap_kwh <= 0.0 or p_max <= 0.0:
        sched = [
            max(-eff_export_limit, min(grid_import_limit_kw, val)) for val in raw_net
        ]
        return sched, strat_bess, eff_export_limit, _round4(faas_revenue_eur)

    # Simulate day-ahead planned BESS schedule over forecast horizon so the committed
    # schedule reflects each strategy's distinct physical intent (self-consumption,
    # tariff arbitrage, zero-export peak shaving, or low-imbalance reserve).
    soc_e = strat_bess["initial_soc"] * cap_kwh
    e_min = strat_bess["min_soc"] * cap_kwh
    e_max = strat_bess["max_soc"] * cap_kwh
    mean_price = math.fsum(import_prices_mwh) / max(1, horizon)
    sorted_prices = sorted(import_prices_mwh)
    low_thresh = sorted_prices[max(0, int(0.30 * horizon) - 1)]
    high_thresh = sorted_prices[min(horizon - 1, int(0.72 * horizon))]
    peak_raw = max((max(0.0, v) for v in raw_net), default=0.0)
    peak_cap = (
        0.78 * peak_raw
        if strategy_id == "zero_export_congested"
        else (
            0.82 * peak_raw
            if strategy_id == "tariff_arbitrage_bess"
            else 0.88 * peak_raw
        )
    )

    committed: list[float] = []
    for t in range(horizon):
        net_t = raw_net[t]
        price_t = import_prices_mwh[t]
        bess_p = 0.0  # >0 discharge, <0 charge

        if strategy_id == "self_consumption_bess":
            if net_t < 0.0:
                want_chg = min(p_chg, -net_t)
                max_chg = max(0.0, (e_max - soc_e) / (eta_c * dt_hours))
                bess_p = -min(want_chg, max_chg)
            elif net_t > 0.0:
                want_dis = min(p_max, net_t)
                max_dis = max(0.0, (soc_e - e_min) * eta_d / dt_hours)
                bess_p = min(want_dis, max_dis)

        elif strategy_id == "tariff_arbitrage_bess":
            if net_t < 0.0:
                want_chg = min(p_chg, -net_t)
                max_chg = max(0.0, (e_max - soc_e) / (eta_c * dt_hours))
                bess_p = -min(want_chg, max_chg)
            elif price_t <= low_thresh and net_t < peak_cap:
                want_chg = min(p_chg * 0.75, max(0.0, grid_import_limit_kw - net_t))
                max_chg = max(0.0, (e_max - soc_e) / (eta_c * dt_hours))
                bess_p = -min(want_chg, max_chg)
            elif price_t >= high_thresh or net_t > peak_cap:
                want_dis = min(p_max, max(net_t - peak_cap, net_t * 0.85))
                max_dis = max(0.0, (soc_e - e_min) * eta_d / dt_hours)
                bess_p = min(want_dis, max_dis)

        elif strategy_id == "zero_export_congested":
            if net_t < 0.0:
                want_chg = min(p_chg, -net_t)
                max_chg = max(0.0, (e_max - soc_e) / (eta_c * dt_hours))
                bess_p = -min(want_chg, max_chg)
            elif net_t > peak_cap:
                want_dis = min(p_max, net_t - peak_cap)
                max_dis = max(0.0, (soc_e - e_min) * eta_d / dt_hours)
                bess_p = min(want_dis, max_dis)
            elif price_t >= mean_price and net_t > 0.0:
                want_dis = min(p_max * 0.5, net_t * 0.4)
                max_dis = max(0.0, (soc_e - e_min) * eta_d / dt_hours)
                bess_p = min(want_dis, max_dis)

        else:  # low_imbalance_reserve
            if net_t < 0.0:
                want_chg = min(p_chg * 0.65, -net_t)
                max_chg = max(0.0, (e_max - soc_e) / (eta_c * dt_hours))
                bess_p = -min(want_chg, max_chg)
            elif net_t > peak_cap or price_t >= high_thresh:
                want_dis = min(p_max * 0.65, net_t * 0.6)
                max_dis = max(0.0, (soc_e - e_min) * eta_d / dt_hours)
                bess_p = min(want_dis, max_dis)

        if bess_p < 0.0:
            soc_e = min(e_max, soc_e + (-bess_p) * dt_hours * eta_c)
        elif bess_p > 0.0:
            soc_e = max(e_min, soc_e - (bess_p * dt_hours) / eta_d)

        planned_grid = net_t - bess_p
        planned_grid = max(-eff_export_limit, min(grid_import_limit_kw, planned_grid))
        committed.append(_round4(planned_grid))

    if strategy_id == "tariff_arbitrage_bess":
        # Modest intraday balancing / congestion flexibility revenue stream
        faas_revenue_eur = (0.18 * p_max / 1000.0) * 11.0 * horizon * dt_hours

    return committed, strat_bess, eff_export_limit, _round4(faas_revenue_eur)


def _run_dispatch_strategy(
    *,
    strategy_id: str,
    label: str,
    is_baseline: bool,
    actual_load_kw: list[float],
    actual_pv_kw: list[float],
    forecast_load_kw: list[float],
    forecast_pv_kw: list[float],
    import_prices_mwh: list[float],
    export_prices_mwh: list[float],
    imbalance_price_mwh: float,
    co2_kg_per_kwh: float,
    country: StudyCountry,
    bess: dict[str, float],
    grid_import_limit_kw: float,
    grid_export_limit_kw: float,
    timestep_minutes: float,
    lookahead_steps: int,
) -> DispatchStrategyResultOut:
    dt_hours = timestep_minutes / 60.0
    committed_schedule, strat_bess, eff_export_limit, faas_rev_eur = (
        _build_strategy_committed_schedule(
            strategy_id=strategy_id,
            forecast_load_kw=forecast_load_kw,
            forecast_pv_kw=forecast_pv_kw,
            import_prices_mwh=import_prices_mwh,
            bess=bess,
            grid_import_limit_kw=grid_import_limit_kw,
            grid_export_limit_kw=grid_export_limit_kw,
            dt_hours=dt_hours,
        )
    )

    dispatch_out = rolling_horizon_dispatch.run_rolling_horizon_dispatch(
        {
            "committed_schedule_kw": committed_schedule,
            "actual_load_kw": actual_load_kw,
            "actual_pv_kw": actual_pv_kw,
            "forecast_load_kw": forecast_load_kw,
            "forecast_pv_kw": forecast_pv_kw,
            "timestep_minutes": timestep_minutes,
            "lookahead_steps": min(lookahead_steps, len(actual_load_kw)),
            "bess": strat_bess,
            "grid_import_limit_kw": grid_import_limit_kw,
            "grid_export_limit_kw": eff_export_limit,
            "imbalance_price_eur_per_mwh": imbalance_price_mwh,
            "retail_tariff_eur_per_mwh": import_prices_mwh,
            "co2_kg_per_kwh": co2_kg_per_kwh,
        }
    )

    summary = dict(dispatch_out["summary"])
    series = dict(dispatch_out["series"])
    cfg = _COUNTRY_DEFAULTS[country]
    horizon_days = (len(actual_load_kw) * dt_hours) / 24.0
    peak_kw = float(summary["peak_import_kw"])
    capacity_peak_cost = (
        peak_kw * float(cfg["capacity_tariff_eur_per_kw_yr"]) * (horizon_days / 365.0)
    )

    tariff_bill = tariff_structures.compute_dynamic_energy_bill(
        {
            "net_import_kw": series["net_grid_kw"],
            "import_price_eur_per_kwh": [p / 1000.0 for p in import_prices_mwh],
            "export_price_eur_per_kwh": [p / 1000.0 for p in export_prices_mwh],
            "dt_hours": dt_hours,
            "energy_tax_eur_per_kwh": float(cfg["energy_tax_eur_per_kwh"]),
            "fixed_daily_fee_eur": float(cfg["fixed_daily_fee_eur"]),
            "capacity_peak_cost_eur": capacity_peak_cost,
            "vat_rate": float(cfg["vat_rate"]),
        }
    )

    summary["market_revenue_eur"] = _round4(faas_rev_eur)
    summary["tariff_total_bill_eur"] = _round4(float(tariff_bill["total_bill_eur"]))
    summary["tariff_subtotal_eur"] = _round4(float(tariff_bill["subtotal_eur"]))
    summary["effective_export_limit_kw"] = _round4(eff_export_limit)

    invariants_ok = (
        int(summary["zero_export_violations"]) == 0
        and int(summary["import_limit_violations"]) == 0
        and int(summary["soc_violations"]) == 0
        and abs(float(summary["bess_energy_balance_error_kwh"])) <= _INVARIANT_TOL
    )

    return DispatchStrategyResultOut(
        strategy_id=strategy_id,
        label=label,
        is_baseline=is_baseline,
        summary=summary,
        tariff_bill=tariff_bill,
        faas_ancillary_revenue_eur=_round4(faas_rev_eur),
        invariants_ok=invariants_ok,
        series=series,
    )


def _build_pillar_snapshot(
    *,
    result: DispatchStrategyResultOut,
    annualization_factor: float,
    bess: dict[str, float],
    total_pv_kw: float,
    actual_load_kw: list[float],
    heat_demand_kw: list[float],
    has_heat_pump: bool,
    country: StudyCountry,
    dt_hours: float,
) -> dict[str, Any]:
    """Map dispatch & tariff results into exact ems_portfolio_scorecard _PILLAR_SPECS."""
    summary = result.summary
    bill = result.tariff_bill
    is_base = result.is_baseline
    cfg = _COUNTRY_DEFAULTS[country]

    annual_energy_cost = float(bill["subtotal_eur"]) * annualization_factor
    annual_imbalance_cost = float(summary["imbalance_cost_eur"]) * annualization_factor
    annual_faas_rev = float(result.faas_ancillary_revenue_eur) * annualization_factor
    annual_import_kwh = float(summary["total_grid_import_kwh"]) * annualization_factor
    annual_export_kwh = float(summary["total_grid_export_kwh"]) * annualization_factor
    peak_kw = float(summary["peak_import_kw"])
    sc_pct = max(0.0, min(100.0, float(summary["self_consumption_pct"])))
    ss_pct = max(0.0, min(100.0, float(summary["self_sufficiency_pct"])))

    # 24/7 hourly carbon-free energy matching percentage
    cfe_hours = 0
    total_steps = max(1, len(actual_load_kw))
    for net_kw, load_kw in zip(
        result.series["net_grid_kw"], actual_load_kw, strict=True
    ):
        if load_kw <= 1e-6 or net_kw <= 1e-6:
            cfe_hours += 1
        else:
            local_share = max(0.0, 1.0 - (net_kw / load_kw))
            if local_share >= 0.50:
                cfe_hours += 1
    hourly_cfe_pct = (cfe_hours / total_steps) * 100.0
    scope2_tco2e = (float(summary["co2_kg"]) * annualization_factor) / 1000.0

    # Islanded autonomy hours (usable BESS energy / mean site load)
    mean_load_kw = math.fsum(actual_load_kw) / total_steps
    usable_bess_kwh = (
        0.0
        if is_base
        else max(0.0, bess["capacity_kwh"] * (bess["max_soc"] - bess["min_soc"]))
    )
    autonomy_hours = usable_bess_kwh / mean_load_kw if mean_load_kw > 1e-6 else 0.0
    en50160_pct = 99.8 if result.invariants_ok else 95.0

    # Finance pillar: incremental BESS + EMS CAPEX & OPEX relative to baseline
    bess_capex = (
        0.0
        if is_base
        else (bess["capacity_kwh"] * 320.0 + bess["max_discharge_kw"] * 120.0 + 4500.0)
    )
    ems_opex = 0.0 if is_base else (bess_capex * 0.015)
    salvage = 0.0 if is_base else (bess_capex * 0.12)

    pillars: dict[str, Any] = {
        "electricity_markets": {
            "energy_cost_eur": _round4(annual_energy_cost),
            "faas_ancillary_revenue_eur": _round4(annual_faas_rev),
            "imbalance_cost_eur": _round4(annual_imbalance_cost),
            "peak_demand_kw": _round4(peak_kw),
            "grid_import_kwh": _round4(annual_import_kwh),
            "grid_export_kwh": _round4(annual_export_kwh),
            "self_consumption_pct": _round4(sc_pct),
            "self_sufficiency_pct": _round4(ss_pct),
        },
        "carbon_24_7_cfe": {
            "scope2_tco2e": _round4(scope2_tco2e),
            "total_tco2e": _round4(scope2_tco2e),
            "hourly_cfe_24_7_pct": _round4(min(100.0, max(0.0, hourly_cfe_pct))),
        },
        "resilience_adequacy": {
            "islanded_autonomy_hours": _round4(autonomy_hours),
            "en50160_compliance_pct": _round4(en50160_pct),
        },
        "finance": {
            "capex_eur": _round4(bess_capex),
            "opex_eur_per_yr": _round4(ems_opex),
            "salvage_value_eur": _round4(salvage),
        },
    }

    total_heat_kwh = math.fsum(heat_demand_kw) * dt_hours
    if total_heat_kwh > 0.0:
        annual_heat_mwh = (total_heat_kwh * annualization_factor) / 1000.0
        hp_share = 0.85 if has_heat_pump else 0.0
        hp_heat_mwh = annual_heat_mwh * hp_share
        # Thermal cost reflects auxiliary boiler/gas cost for residual non-HP heat
        thermal_cost = (annual_heat_mwh - hp_heat_mwh) * float(
            cfg["gas_price_eur_per_mwh_th"]
        )
        ren_heat_pct = min(
            100.0,
            hp_share * (35.0 + 0.55 * ss_pct + (10.0 if total_pv_kw > 0 else 0.0)),
        )
        pillars["heat_multi_carrier"] = {
            "thermal_demand_mwh": _round4(annual_heat_mwh),
            "thermal_cost_eur": _round4(thermal_cost),
            "heat_pump_heat_mwh": _round4(hp_heat_mwh),
            "renewable_heat_share_pct": _round4(max(0.0, ren_heat_pct)),
        }

    return pillars


def _extract_expected_metrics(
    *,
    dispatch_comparison: DispatchComparisonOut,
    portfolio_scorecard: dict[str, Any],
) -> dict[str, float]:
    """Collect deterministic numeric metrics for exact replay equality checking."""
    metrics: dict[str, float] = {
        "baseline_grid_import_kwh": _round6(
            float(dispatch_comparison.baseline.summary["total_grid_import_kwh"])
        ),
        "baseline_peak_import_kw": _round6(
            float(dispatch_comparison.baseline.summary["peak_import_kw"])
        ),
        "baseline_tariff_total_bill_eur": _round6(
            float(dispatch_comparison.baseline.tariff_bill["total_bill_eur"])
        ),
    }
    topsis_scores = portfolio_scorecard["mcda_ranking"]["topsis"][
        "closeness_coefficients"
    ]
    for cand in dispatch_comparison.candidates:
        sid = cand.strategy_id
        metrics[f"{sid}.grid_import_kwh"] = _round6(
            float(cand.summary["total_grid_import_kwh"])
        )
        metrics[f"{sid}.grid_export_kwh"] = _round6(
            float(cand.summary["total_grid_export_kwh"])
        )
        metrics[f"{sid}.peak_import_kw"] = _round6(
            float(cand.summary["peak_import_kw"])
        )
        metrics[f"{sid}.imbalance_cost_eur"] = _round6(
            float(cand.summary["imbalance_cost_eur"])
        )
        metrics[f"{sid}.tariff_total_bill_eur"] = _round6(
            float(cand.tariff_bill["total_bill_eur"])
        )
        metrics[f"{sid}.npv_eur"] = _round6(
            float(
                portfolio_scorecard["scenario_scorecards"][sid]["financial_summary"][
                    "npv_eur"
                ]
            )
        )
        metrics[f"{sid}.topsis_score"] = _round6(float(topsis_scores[sid]))
    return cast(dict[str, float], canonicalize_json_numbers(metrics))


# ---------------------------------------------------------------------------
# Core Deterministic Pipeline Execution (Shared by Run & Replay-Verify)
# ---------------------------------------------------------------------------


def _execute_resolved_pipeline(
    spec: dict[str, Any],
) -> tuple[StudyPipelineRunResponse, dict[str, Any]]:
    """Execute all 6 deterministic stages from a fully resolved specification."""
    site_id = str(spec["site_id"])
    site_name = str(spec["site_name"])
    country: StudyCountry = spec["country"]
    environment_id: int | None = spec.get("environment_id")
    sample_preset: SamplePresetId | None = spec.get("sample_preset")
    is_sample = bool(spec["is_sample"])
    sample_label: str | None = spec.get("sample_label")
    site_data_source: DataSourceTag = spec["site_data_source"]
    load_data_source: DataSourceTag = spec["load_data_source"]
    pv_data_source: DataSourceTag = spec["pv_data_source"]
    heat_data_source: DataSourceTag = spec["heat_data_source"]
    grid_import_limit_kw = float(spec["grid_import_limit_kw"])
    grid_export_limit_kw = float(spec["grid_export_limit_kw"])
    assets: list[dict[str, Any]] = [dict(a) for a in spec["assets"]]
    building_count = int(spec["building_count"])
    horizon_hours = int(spec["horizon_hours"])
    start_hour = int(spec["start_hour"])
    timestep_minutes = float(spec["timestep_minutes"])
    lookahead_steps = int(spec["lookahead_steps"])
    dt_hours = timestep_minutes / 60.0
    annualization_factor = _HOURS_PER_YEAR / (horizon_hours * dt_hours)

    actual_load_kw = [float(v) for v in spec["actual_load_kw"]]
    actual_pv_kw = [float(v) for v in spec["actual_pv_kw"]]
    pv_p10_kw = [float(v) for v in spec["pv_p10_kw"]]
    pv_p90_kw = [float(v) for v in spec["pv_p90_kw"]]
    heat_demand_kw = [float(v) for v in spec["heat_demand_kw"]]
    import_prices_mwh = [float(v) for v in spec["import_price_eur_per_mwh"]]
    export_prices_mwh = [float(v) for v in spec["export_price_eur_per_mwh"]]
    imbalance_price_mwh = float(spec["imbalance_price_eur_per_mwh"])
    co2_kg_per_kwh = float(spec["co2_kg_per_kwh"])
    candidate_strategies: list[CandidateStrategyId] = list(spec["candidate_strategies"])
    discount_rate = float(spec["discount_rate"])
    project_lifetime_years = int(spec["project_lifetime_years"])
    criteria: list[dict[str, Any]] | None = spec.get("criteria")
    oat_delta = float(spec["oat_delta"])
    oat_method: str = str(spec["oat_method"])
    oat_perturbation_mode: str = str(spec["oat_perturbation_mode"])
    seed = int(spec["seed"])

    total_load_kwh = math.fsum(actual_load_kw) * dt_hours
    total_pv_kwh = math.fsum(actual_pv_kw) * dt_hours
    total_heat_kwh = math.fsum(heat_demand_kw) * dt_hours
    annual_elec_kwh = total_load_kwh * annualization_factor
    annual_heat_kwh = total_heat_kwh * annualization_factor

    # ── Stage 1: Dual Site-Model Validation ──────────────────────────────
    v1_model, sv_model = _build_dual_site_models(
        site_id=site_id,
        site_name=site_name,
        country=country,
        grid_import_limit_kw=grid_import_limit_kw,
        grid_export_limit_kw=grid_export_limit_kw,
        raw_assets=assets,
        annual_elec_kwh=annual_elec_kwh,
        annual_heat_kwh=annual_heat_kwh,
    )
    v1_res = site_model_v1.validate_site_model(v1_model)
    sv_res = site_validation.validate_site_model(sv_model)
    site_fingerprint = site_model_v1.compute_site_model_fingerprint(v1_model)

    combined_issues: list[SiteValidationIssueOut] = []
    for issue in v1_res["errors"]:
        combined_issues.append(
            SiteValidationIssueOut(
                validator="site_model_v1",
                code=str(issue["code"]),
                severity="error",
                target=str(issue["path"]),
                message=str(issue["message"]),
            )
        )
    for issue in v1_res["warnings"]:
        combined_issues.append(
            SiteValidationIssueOut(
                validator="site_model_v1",
                code=str(issue["code"]),
                severity="warning",
                target=str(issue["path"]),
                message=str(issue["message"]),
            )
        )
    for sv_issue in sv_res["issues"]:
        sev: Literal["error", "warning"] = (
            "error" if sv_issue["severity"] == "error" else "warning"
        )
        combined_issues.append(
            SiteValidationIssueOut(
                validator="site_validation",
                code=str(sv_issue["code"]),
                severity=sev,
                target=str(sv_issue["target_id"]),
                message=str(sv_issue["message"]),
            )
        )

    overall_site_valid = bool(v1_res["valid"]) and bool(sv_res["valid"])
    stage1_out = SiteValidationStageOut(
        site_id=site_id,
        site_name=site_name,
        country=country,
        environment_id=environment_id,
        sample_preset=sample_preset,
        is_sample=is_sample,
        data_source=site_data_source,
        grid_import_limit_kw=_round4(grid_import_limit_kw),
        grid_export_limit_kw=_round4(grid_export_limit_kw),
        asset_count=len(assets),
        building_count=building_count,
        site_model_v1_valid=bool(v1_res["valid"]),
        site_validation_valid=bool(sv_res["valid"]),
        overall_valid=overall_site_valid,
        site_fingerprint_sha256=site_fingerprint,
        issues=combined_issues,
        assets_summary=[
            {
                "id": a["id"],
                "name": a.get("name") or a["id"],
                "asset_type": a["asset_type"],
                "capacity_kw": _round4(float(a["capacity_kw"])),
                "storage_kwh": (
                    _round4(float(a["storage_kwh"]))
                    if a.get("storage_kwh") is not None
                    else None
                ),
            }
            for a in assets
        ],
    )

    # ── Stage 2: Demand, PV, Thermal & Tariff Profiles ───────────────────
    timestamps = [
        (
            _REFERENCE_YEAR_START
            + datetime.timedelta(minutes=int(start_hour * 60 + i * timestep_minutes))
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        for i in range(horizon_hours)
    ]
    stage2_out = ProfilesSummaryOut(
        horizon_hours=horizon_hours,
        timestep_minutes=timestep_minutes,
        annualization_factor=_round4(annualization_factor),
        load_data_source=load_data_source,
        pv_data_source=pv_data_source,
        heat_data_source=heat_data_source,
        total_load_kwh=_round4(total_load_kwh),
        peak_load_kw=_round4(max(actual_load_kw, default=0.0)),
        total_pv_kwh=_round4(total_pv_kwh),
        peak_pv_kw=_round4(max(actual_pv_kw, default=0.0)),
        total_heat_kwh=_round4(total_heat_kwh),
        mean_import_price_eur_per_mwh=_round4(
            math.fsum(import_prices_mwh) / max(1, len(import_prices_mwh))
        ),
        co2_kg_per_kwh=_round4(co2_kg_per_kwh),
        timestamps=timestamps,
        actual_load_kw=[_round4(v) for v in actual_load_kw],
        actual_pv_kw=[_round4(v) for v in actual_pv_kw],
        heat_demand_kw=[_round4(v) for v in heat_demand_kw],
        import_price_eur_per_mwh=[_round4(v) for v in import_prices_mwh],
    )

    # ── Stage 3: Forecast Uncertainty & Seasonal-Naive Skill Score ───────
    fc = _build_deterministic_forecast(
        actual_load_kw=actual_load_kw,
        actual_pv_kw=actual_pv_kw,
        pv_p10_kw=pv_p10_kw,
        pv_p90_kw=pv_p90_kw,
        seed=seed,
    )
    stage3_out = ForecastEvaluationOut(
        data_source=load_data_source,
        **fc,
    )

    # ── Stage 4: Baseline vs Candidate Dispatch Co-Simulation ────────────
    bess = _extract_bess_aggregate(assets)
    baseline_res = _run_dispatch_strategy(
        strategy_id=BASELINE_ID,
        label="No-Flexibility Baseline (PV + Grid Only)",
        is_baseline=True,
        actual_load_kw=actual_load_kw,
        actual_pv_kw=actual_pv_kw,
        forecast_load_kw=fc["forecast_load_kw"],
        forecast_pv_kw=fc["forecast_pv_p50_kw"],
        import_prices_mwh=import_prices_mwh,
        export_prices_mwh=export_prices_mwh,
        imbalance_price_mwh=imbalance_price_mwh,
        co2_kg_per_kwh=co2_kg_per_kwh,
        country=country,
        bess=bess,
        grid_import_limit_kw=grid_import_limit_kw,
        grid_export_limit_kw=grid_export_limit_kw,
        timestep_minutes=timestep_minutes,
        lookahead_steps=lookahead_steps,
    )

    candidate_results: list[DispatchStrategyResultOut] = []
    for strat_id in candidate_strategies:
        candidate_results.append(
            _run_dispatch_strategy(
                strategy_id=strat_id,
                label=_STRATEGY_LABELS[strat_id],
                is_baseline=False,
                actual_load_kw=actual_load_kw,
                actual_pv_kw=actual_pv_kw,
                forecast_load_kw=fc["forecast_load_kw"],
                forecast_pv_kw=fc["forecast_pv_p50_kw"],
                import_prices_mwh=import_prices_mwh,
                export_prices_mwh=export_prices_mwh,
                imbalance_price_mwh=imbalance_price_mwh,
                co2_kg_per_kwh=co2_kg_per_kwh,
                country=country,
                bess=bess,
                grid_import_limit_kw=grid_import_limit_kw,
                grid_export_limit_kw=grid_export_limit_kw,
                timestep_minutes=timestep_minutes,
                lookahead_steps=lookahead_steps,
            )
        )

    all_invariants_ok = baseline_res.invariants_ok and all(
        c.invariants_ok for c in candidate_results
    )
    stage4_out = DispatchComparisonOut(
        baseline_id=BASELINE_ID,
        baseline=baseline_res,
        candidates=candidate_results,
        all_invariants_ok=all_invariants_ok,
    )

    # ── Stage 5: Unified 7-Pillar Scorecard & MCDA / TOPSIS / OAT ────────
    total_pv_kw = math.fsum(
        float(a["capacity_kw"]) for a in assets if a["asset_type"] == "SOLAR_PV"
    )
    has_heat_pump = any(a["asset_type"] == "HEAT_PUMP" for a in assets)

    baseline_pillars = _build_pillar_snapshot(
        result=baseline_res,
        annualization_factor=annualization_factor,
        bess=bess,
        total_pv_kw=total_pv_kw,
        actual_load_kw=actual_load_kw,
        heat_demand_kw=heat_demand_kw,
        has_heat_pump=has_heat_pump,
        country=country,
        dt_hours=dt_hours,
    )
    scenario_inputs = [
        {
            "scenario_id": cand.strategy_id,
            "pillars": _build_pillar_snapshot(
                result=cand,
                annualization_factor=annualization_factor,
                bess=bess,
                total_pv_kw=total_pv_kw,
                actual_load_kw=actual_load_kw,
                heat_demand_kw=heat_demand_kw,
                has_heat_pump=has_heat_pump,
                country=country,
                dt_hours=dt_hours,
            ),
        }
        for cand in candidate_results
    ]

    scorecard_payload: dict[str, Any] = {
        "baseline": baseline_pillars,
        "scenarios": scenario_inputs,
        "discount_rate": discount_rate,
        "project_lifetime_years": project_lifetime_years,
        "oat_delta": oat_delta,
        "oat_method": oat_method,
        "oat_perturbation_mode": oat_perturbation_mode,
    }
    if criteria is not None:
        scorecard_payload["criteria"] = criteria

    raw_scorecard = ems_portfolio_scorecard.evaluate_ems_portfolio_scorecard(
        scorecard_payload
    )
    stage5_out = PortfolioScorecardResponse(
        annualization_factor=_round4(annualization_factor),
        scenario_count=int(raw_scorecard["scenario_count"]),
        scenario_ids=list(raw_scorecard["scenario_ids"]),
        scenario_scorecards=raw_scorecard["scenario_scorecards"],
        mcda_ranking=raw_scorecard["mcda_ranking"],
        portfolio_summary=raw_scorecard["portfolio_summary"],
    )

    # DigiRES O1-O5 Baseline-Delta scorecard for top TOPSIS candidate vs Baseline
    best_topsis_id = str(raw_scorecard["portfolio_summary"]["best_topsis_scenario_id"])
    best_cand = next(
        (c for c in candidate_results if c.strategy_id == best_topsis_id),
        candidate_results[0],
    )
    best_fin = raw_scorecard["scenario_scorecards"][best_cand.strategy_id][
        "financial_summary"
    ]
    base_kpis: dict[str, float] = {
        "market_revenue_eur": float(baseline_res.faas_ancillary_revenue_eur)
        * annualization_factor,
        "avoided_cost_eur": float(baseline_res.summary["avoided_cost_eur"])
        * annualization_factor,
        "self_consumption_pct": float(baseline_res.summary["self_consumption_pct"]),
        "self_sufficiency_pct": float(baseline_res.summary["self_sufficiency_pct"]),
        "peak_demand_kw": float(baseline_res.summary["peak_import_kw"]),
        "grid_import_kwh": float(baseline_res.summary["total_grid_import_kwh"])
        * annualization_factor,
        "co2_kg": float(baseline_res.summary["co2_kg"]) * annualization_factor,
        "curtailment_kwh": float(baseline_res.summary["total_pv_curtailed_kwh"])
        * annualization_factor,
        "imbalance_cost_eur": float(baseline_res.summary["imbalance_cost_eur"])
        * annualization_factor,
    }
    cand_kpis: dict[str, float] = {
        "market_revenue_eur": float(best_cand.faas_ancillary_revenue_eur)
        * annualization_factor,
        "avoided_cost_eur": float(best_cand.summary["avoided_cost_eur"])
        * annualization_factor,
        "self_consumption_pct": float(best_cand.summary["self_consumption_pct"]),
        "self_sufficiency_pct": float(best_cand.summary["self_sufficiency_pct"]),
        "peak_demand_kw": float(best_cand.summary["peak_import_kw"]),
        "grid_import_kwh": float(best_cand.summary["total_grid_import_kwh"])
        * annualization_factor,
        "co2_kg": float(best_cand.summary["co2_kg"]) * annualization_factor,
        "curtailment_kwh": float(best_cand.summary["total_pv_curtailed_kwh"])
        * annualization_factor,
        "imbalance_cost_eur": float(best_cand.summary["imbalance_cost_eur"])
        * annualization_factor,
    }
    if best_fin.get("simple_payback_years") is not None:
        base_kpis["payback_time_years"] = float(project_lifetime_years)
        cand_kpis["payback_time_years"] = float(best_fin["simple_payback_years"])

    digires_scorecard = (
        rolling_horizon_dispatch.compute_digires_baseline_delta_scorecard(
            {"candidate": cand_kpis, "baseline": base_kpis}
        )
    )
    digires_scorecard["evaluated_scenario_id"] = best_cand.strategy_id

    # ── Stage 6: Reproducible Manifest & HMAC-SHA256 Study Package ───────
    dataset_payload = canonicalize_json_numbers(
        {
            "actual_load_kw": [_round4(v) for v in actual_load_kw],
            "actual_pv_kw": [_round4(v) for v in actual_pv_kw],
            "pv_p10_kw": [_round4(v) for v in pv_p10_kw],
            "pv_p90_kw": [_round4(v) for v in pv_p90_kw],
            "heat_demand_kw": [_round4(v) for v in heat_demand_kw],
            "import_price_eur_per_mwh": [_round4(v) for v in import_prices_mwh],
            "export_price_eur_per_mwh": [_round4(v) for v in export_prices_mwh],
            "imbalance_price_eur_per_mwh": _round4(imbalance_price_mwh),
            "co2_kg_per_kwh": _round4(co2_kg_per_kwh),
        }
    )
    dataset_hash = _canonical_sha256(dataset_payload)
    dataset_version = (
        f"env-{environment_id}-v1"
        if environment_id is not None
        else f"preset-{sample_preset or 'custom'}-v1"
    )
    algorithm_params = canonicalize_json_numbers(
        {
            "candidate_strategies": list(candidate_strategies),
            "lookahead_steps": lookahead_steps,
            "start_hour": start_hour,
            "discount_rate": discount_rate,
            "project_lifetime_years": project_lifetime_years,
            "criteria": criteria,
            "oat_delta": oat_delta,
            "oat_method": oat_method,
            "oat_perturbation_mode": oat_perturbation_mode,
        }
    )

    # Canonicalize site_config & algorithm_params BEFORE hashing so browser JSON
    # round-trip (where 100.0 -> 100) reproduces the exact SHA-256 fingerprint.
    manifest = canonicalize_json_numbers(
        rolling_horizon_dispatch.build_study_manifest(
            {
                "site_config": canonicalize_json_numbers(v1_model),
                "dataset_version": dataset_version,
                "dataset_hash": dataset_hash,
                "algorithm_id": "study_pipeline_v1",
                "algorithm_params": algorithm_params,
                "baseline_id": BASELINE_ID,
                "seed": seed,
                "horizon_steps": horizon_hours,
                "timestep_minutes": timestep_minutes,
            }
        )
    )
    signature = _sign_fingerprint(str(manifest["study_fingerprint_sha256"]))
    expected_metrics = _extract_expected_metrics(
        dispatch_comparison=stage4_out,
        portfolio_scorecard=raw_scorecard,
    )

    canonical_replay_spec = canonicalize_json_numbers(
        {
            "site_id": site_id,
            "site_name": site_name,
            "country": country,
            "environment_id": environment_id,
            "sample_preset": sample_preset,
            "is_sample": is_sample,
            "sample_label": sample_label,
            "site_data_source": site_data_source,
            "load_data_source": load_data_source,
            "pv_data_source": pv_data_source,
            "heat_data_source": heat_data_source,
            "grid_import_limit_kw": _round4(grid_import_limit_kw),
            "grid_export_limit_kw": _round4(grid_export_limit_kw),
            "assets": assets,
            "building_count": building_count,
            "horizon_hours": horizon_hours,
            "start_hour": start_hour,
            "timestep_minutes": timestep_minutes,
            "lookahead_steps": lookahead_steps,
            "actual_load_kw": [_round4(v) for v in actual_load_kw],
            "actual_pv_kw": [_round4(v) for v in actual_pv_kw],
            "pv_p10_kw": [_round4(v) for v in pv_p10_kw],
            "pv_p90_kw": [_round4(v) for v in pv_p90_kw],
            "heat_demand_kw": [_round4(v) for v in heat_demand_kw],
            "import_price_eur_per_mwh": [_round4(v) for v in import_prices_mwh],
            "export_price_eur_per_mwh": [_round4(v) for v in export_prices_mwh],
            "imbalance_price_eur_per_mwh": _round4(imbalance_price_mwh),
            "co2_kg_per_kwh": _round4(co2_kg_per_kwh),
            "candidate_strategies": list(candidate_strategies),
            "discount_rate": discount_rate,
            "project_lifetime_years": project_lifetime_years,
            "criteria": criteria,
            "oat_delta": oat_delta,
            "oat_method": oat_method,
            "oat_perturbation_mode": oat_perturbation_mode,
            "seed": seed,
        }
    )

    provenance_summary = {
        "site_data_source": site_data_source,
        "load_data_source": load_data_source,
        "pv_data_source": pv_data_source,
        "heat_data_source": heat_data_source,
        "is_sample": is_sample,
        "environment_id": environment_id,
        "sample_preset": sample_preset,
        "dataset_version": dataset_version,
    }

    stage6_out = StudyPackageOut(
        package_version=PACKAGE_VERSION,
        manifest=manifest,
        signature_hmac_sha256=signature,
        replay_spec=canonical_replay_spec,
        expected_metrics=expected_metrics,
        provenance_summary=provenance_summary,
    )

    # ── Pipeline Stage Summary Badges ────────────────────────────────────
    s1_status: StageStatus = (
        "fail"
        if not overall_site_valid
        else (
            "warn" if any(i.severity == "warning" for i in combined_issues) else "pass"
        )
    )
    s3_status: StageStatus = (
        "pass"
        if (fc["rmse_skill_score"] is None or fc["rmse_skill_score"] >= 0.0)
        else "warn"
    )
    s4_status: StageStatus = "pass" if all_invariants_ok else "fail"
    s5_status: StageStatus = (
        "warn"
        if raw_scorecard["portfolio_summary"]["rank_reversal_detected"]
        else "pass"
    )

    pipeline_stages = [
        PipelineStageSummary(
            stage_id="site_validation",
            stage_number=1,
            label="Site Model & Dual Validation",
            status=s1_status,
            data_source=site_data_source,
            summary=(
                f"{len(assets)} assets validated across site_model_v1 & site_validation "
                f"({len(combined_issues)} issues)"
            ),
        ),
        PipelineStageSummary(
            stage_id="profiles",
            stage_number=2,
            label="Demand, PV & Tariff Profiles",
            status="pass",
            data_source=load_data_source,
            summary=(
                f"{horizon_hours}h horizon · {stage2_out.total_load_kwh:.0f} kWh load · "
                f"{stage2_out.total_pv_kwh:.0f} kWh PV"
            ),
        ),
        PipelineStageSummary(
            stage_id="forecast",
            stage_number=3,
            label="Forecast Uncertainty & Skill",
            status=s3_status,
            data_source=load_data_source,
            summary=(
                f"RMSE {stage3_out.rmse_kw:.1f} kW · "
                f"Skill {stage3_out.rmse_skill_score if stage3_out.rmse_skill_score is not None else 0.0:.2f} · "
                f"P10–P90 {stage3_out.p10_p90_coverage_pct:.0f}%"
            ),
        ),
        PipelineStageSummary(
            stage_id="dispatch",
            stage_number=4,
            label="Baseline vs Candidate Dispatch",
            status=s4_status,
            data_source=load_data_source,
            summary=(
                f"Baseline + {len(candidate_results)} candidates · "
                f"{'all hard constraints satisfied' if all_invariants_ok else 'constraint violation'}"
            ),
        ),
        PipelineStageSummary(
            stage_id="scorecard",
            stage_number=5,
            label="7-Pillar Scorecard & MCDA",
            status=s5_status,
            data_source=site_data_source,
            summary=(
                f"Top TOPSIS: {best_topsis_id} · "
                f"OAT stability {raw_scorecard['portfolio_summary']['top_rank_stability_rate'] * 100:.0f}%"
            ),
        ),
        PipelineStageSummary(
            stage_id="study_package",
            stage_number=6,
            label="Signed Reproducible Package",
            status="pass",
            data_source=site_data_source,
            summary=f"SHA-256 {str(manifest['study_fingerprint_sha256'])[:12]}… (HMAC-SHA256 signed)",
        ),
    ]

    response = StudyPipelineRunResponse(
        pipeline_version=PIPELINE_VERSION,
        is_sample=is_sample,
        sample_label=sample_label,
        pipeline_stages=pipeline_stages,
        site_validation=stage1_out,
        profiles_summary=stage2_out,
        forecast_evaluation=stage3_out,
        dispatch_comparison=stage4_out,
        portfolio_scorecard=stage5_out,
        digires_scorecard=digires_scorecard,
        study_package=stage6_out,
    )
    return response, {
        "manifest": manifest,
        "expected_metrics": expected_metrics,
    }


# ---------------------------------------------------------------------------
# Public Service Class
# ---------------------------------------------------------------------------


class StudyPipelineService:
    """Orchestrates end-to-end district energy studies, scorecards, and replay audits."""

    @staticmethod
    async def run_pipeline(
        db: AsyncSession,
        user_id: int,
        request: StudyPipelineRunRequest,
    ) -> StudyPipelineRunResponse:
        """Resolve site & profiles (DB-first or labelled sample) and run all 6 stages."""
        spec = await StudyPipelineService._resolve_request_to_spec(db, user_id, request)
        response, _ = _execute_resolved_pipeline(spec)
        return response

    @staticmethod
    def evaluate_scorecard(
        request: PortfolioScorecardRequest,
    ) -> PortfolioScorecardResponse:
        """Run standalone unified 7-pillar EMS portfolio scorecard & MCDA ranking."""
        payload: dict[str, Any] = {
            "baseline": request.baseline,
            "scenarios": [
                {"scenario_id": s.scenario_id, "pillars": s.pillars}
                for s in request.scenarios
            ],
            "discount_rate": request.discount_rate,
            "project_lifetime_years": request.project_lifetime_years,
            "oat_delta": request.oat_delta,
            "oat_method": request.oat_method,
            "oat_perturbation_mode": request.oat_perturbation_mode,
        }
        if request.criteria is not None:
            payload["criteria"] = [c.model_dump() for c in request.criteria]

        try:
            result = ems_portfolio_scorecard.evaluate_ems_portfolio_scorecard(payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        return PortfolioScorecardResponse(
            annualization_factor=None,
            scenario_count=int(result["scenario_count"]),
            scenario_ids=list(result["scenario_ids"]),
            scenario_scorecards=result["scenario_scorecards"],
            mcda_ranking=result["mcda_ranking"],
            portfolio_summary=result["portfolio_summary"],
        )

    @staticmethod
    def verify_replay(request: ReplayVerifyRequest) -> ReplayVerifyResponse:
        """Verify HMAC-SHA256 signature and deterministic replay equality of a study package."""
        pkg = request.study_package
        manifest = pkg.get("manifest")
        replay_spec = pkg.get("replay_spec")
        claimed_metrics = pkg.get("expected_metrics")
        claimed_sig = request.signature_hmac_sha256 or pkg.get("signature_hmac_sha256")

        if (
            not isinstance(manifest, dict)
            or not isinstance(replay_spec, dict)
            or not isinstance(claimed_metrics, dict)
            or not isinstance(claimed_sig, str)
            or not claimed_sig.strip()
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "study_package must contain valid 'manifest', 'replay_spec', "
                    "'expected_metrics', and 'signature_hmac_sha256' fields"
                ),
            )

        claimed_fp = manifest.get("study_fingerprint_sha256")
        if not isinstance(claimed_fp, str) or not claimed_fp.strip():
            raise HTTPException(
                status_code=422,
                detail="study_package.manifest must include 'study_fingerprint_sha256'",
            )

        expected_sig = _sign_fingerprint(claimed_fp)
        signature_valid = hmac.compare_digest(expected_sig, claimed_sig.strip())

        try:
            _, recomputed = _execute_resolved_pipeline(
                canonicalize_json_numbers(replay_spec)
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid replay_spec for deterministic replay: {exc}",
            ) from exc

        recomputed_manifest = recomputed["manifest"]
        recomputed_fp = str(recomputed_manifest["study_fingerprint_sha256"])
        fingerprint_matches = hmac.compare_digest(claimed_fp, recomputed_fp)

        recomputed_metrics: dict[str, float] = recomputed["expected_metrics"]
        checked_metrics: dict[str, dict[str, float]] = {}
        max_diff = 0.0
        all_keys = sorted(set(claimed_metrics.keys()) | set(recomputed_metrics.keys()))
        keys_match = set(claimed_metrics.keys()) == set(recomputed_metrics.keys())

        for key in all_keys:
            orig_raw = claimed_metrics.get(key)
            rec_raw = recomputed_metrics.get(key)
            if (
                isinstance(orig_raw, (int, float))
                and not isinstance(orig_raw, bool)
                and isinstance(rec_raw, (int, float))
                and not isinstance(rec_raw, bool)
            ):
                diff = abs(float(orig_raw) - float(rec_raw))
                max_diff = max(max_diff, diff)
                checked_metrics[key] = {
                    "original": float(orig_raw),
                    "recomputed": float(rec_raw),
                    "abs_diff": _round6(diff),
                }
            else:
                keys_match = False
                max_diff = max(max_diff, float("inf"))

        results_identical = keys_match and max_diff == 0.0
        notes: list[str] = []
        if not signature_valid:
            notes.append(
                "HMAC-SHA256 signature does not match the claimed study fingerprint."
            )
        if not fingerprint_matches:
            notes.append(
                "Recomputed SHA-256 study fingerprint differs from the packaged manifest "
                "(input parameters, site model, or profile data were modified)."
            )
        if not results_identical:
            notes.append(
                f"Replayed numeric KPIs diverged from expected_metrics (max_diff={max_diff})."
            )
        if signature_valid and fingerprint_matches and results_identical:
            notes.append(
                "HMAC-SHA256 signature verified, SHA-256 manifest matched byte-for-byte, "
                "and deterministic replay reproduced all KPIs with 0.0 numeric drift."
            )

        return ReplayVerifyResponse(
            signature_valid=signature_valid,
            fingerprint_matches=fingerprint_matches,
            results_identical=results_identical,
            max_numeric_diff=0.0 if not math.isfinite(max_diff) else _round6(max_diff),
            original_fingerprint_sha256=claimed_fp,
            recomputed_fingerprint_sha256=recomputed_fp,
            checked_metrics=checked_metrics,
            notes=notes,
        )

    @staticmethod
    async def _resolve_request_to_spec(
        db: AsyncSession,
        user_id: int,
        request: StudyPipelineRunRequest,
    ) -> dict[str, Any]:
        """Hydrate DB environment or resolve labelled preset/custom inputs."""
        horizon = request.horizon_hours
        start_hour = request.start_hour
        preset_id = request.sample_preset
        is_sample = False
        sample_label: str | None = None
        site_data_source: DataSourceTag = "sample_preset"
        load_data_source: DataSourceTag = "sample_preset"
        pv_data_source: DataSourceTag = "sample_preset"
        heat_data_source: DataSourceTag = "sample_preset"

        db_load_series: list[float] | None = None
        db_pv_series: list[float] | None = None
        buildings_spec: list[dict[str, Any]] = []
        include_heat = False

        if request.environment_id is not None:
            env = await get_environment(db, request.environment_id)
            if env is None or env.user_id != user_id:
                raise HTTPException(status_code=404, detail="Environment not found")

            db_buildings = await get_buildings(db, env.id, limit=200)
            db_assets = await get_assets(db, env.id, limit=200)
            db_lecs = await get_lecs_by_environment(db, env.id, limit=50)

            country: StudyCountry = (
                request.country
                if request.country is not None
                else (
                    env.country.value
                    if env.country.value in ("NL", "SE", "BE")
                    else "NL"
                )
            )
            site_id = f"env-{env.id}"
            site_name = request.site_name or env.name
            latitude = (
                request.latitude
                if request.latitude is not None
                else (
                    float(env.latitude)
                    if env.latitude is not None
                    else float(_COUNTRY_DEFAULTS[country]["latitude"])
                )
            )
            site_data_source = "database_assets_physics_profile"
            load_data_source = "database_assets_physics_profile"
            pv_data_source = "database_assets_physics_profile"
            heat_data_source = "database_assets_physics_profile"

            buildings_spec = [
                {
                    "name": b.name,
                    "building_type": b.building_type.value,
                    "floor_area_m2": max(float(b.floor_area_m2), 50.0),
                }
                for b in db_buildings
            ]
            if not buildings_spec:
                buildings_spec = [
                    {
                        "name": f"{env.name} Reference Building",
                        "building_type": "OFFICE",
                        "floor_area_m2": 2500.0,
                    }
                ]

            # Aggregate any stored BuildingTimeSeries across buildings in the environment
            demand_accum: list[float] | None = None
            pv_accum: list[float] | None = None
            for b in db_buildings:
                ts_rows = await list_building_timeseries(db, building_id=b.id, limit=20)
                latest_demand = next(
                    (
                        r
                        for r in reversed(ts_rows)
                        if r.kind == ProfileKind.DEMAND and len(r.values) >= 24
                    ),
                    None,
                )
                if latest_demand is not None:
                    hourly = _resample_to_hourly(
                        latest_demand.values, latest_demand.cadence_minutes
                    )
                    sliced = _slice_circular(hourly, start_hour, horizon)
                    if demand_accum is None:
                        demand_accum = sliced
                    else:
                        demand_accum = [
                            a + b_val
                            for a, b_val in zip(demand_accum, sliced, strict=True)
                        ]
                latest_pv = next(
                    (
                        r
                        for r in reversed(ts_rows)
                        if r.kind == ProfileKind.PV and len(r.values) >= 24
                    ),
                    None,
                )
                if latest_pv is not None:
                    hourly_pv = _resample_to_hourly(
                        latest_pv.values, latest_pv.cadence_minutes
                    )
                    sliced_pv = _slice_circular(hourly_pv, start_hour, horizon)
                    if pv_accum is None:
                        pv_accum = sliced_pv
                    else:
                        pv_accum = [
                            a + b_val
                            for a, b_val in zip(pv_accum, sliced_pv, strict=True)
                        ]

            if demand_accum is not None:
                db_load_series = demand_accum
                load_data_source = "database_timeseries"
            if pv_accum is not None:
                db_pv_series = pv_accum
                pv_data_source = "database_timeseries"

            assets: list[dict[str, Any]] = []
            for a in db_assets:
                atype = a.asset_type.value
                entry: dict[str, Any] = {
                    "id": f"asset-{a.id}",
                    "name": a.name,
                    "asset_type": atype,
                    "capacity_kw": max(float(a.capacity_kw), 1.0),
                }
                if a.asset_type == AssetType.BATTERY:
                    entry["storage_kwh"] = (
                        float(a.storage_kwh)
                        if (a.storage_kwh is not None and a.storage_kwh > 0.0)
                        else max(float(a.capacity_kw) * 2.0, 10.0)
                    )
                    entry["efficiency"] = _normalize_efficiency_fraction(
                        a.efficiency, 0.92
                    )
                    entry["min_soc"] = 0.10
                    entry["max_soc"] = 0.90
                    entry["initial_soc"] = 0.50
                elif a.asset_type == AssetType.HEAT_PUMP:
                    cop = _normalize_cop(a.efficiency, 3.2)
                    entry["cop"] = cop
                    entry["thermal_capacity_kw"] = max(float(a.capacity_kw) * cop, 1.0)
                elif a.asset_type == AssetType.SOLAR_PV:
                    entry["efficiency"] = _normalize_efficiency_fraction(
                        a.efficiency, 0.96
                    )
                    entry["curtailment_allowed"] = True
                elif a.asset_type == AssetType.EV_CHARGER:
                    entry["connector_count"] = max(
                        1, round(float(a.capacity_kw) / 11.0)
                    )
                    entry["efficiency"] = _normalize_efficiency_fraction(
                        a.efficiency, 0.94
                    )
                else:
                    entry["efficiency"] = _normalize_efficiency_fraction(
                        a.efficiency, 0.90
                    )
                assets.append(entry)

            if request.assets is not None:
                assets = [
                    StudyPipelineService._asset_input_to_dict(a) for a in request.assets
                ]
                site_data_source = "user_supplied"

            lec_cap = math.fsum(
                max(float(lec.transformer_capacity_kw), 0.0) for lec in db_lecs
            )
            default_grid_cap = max(
                lec_cap,
                math.fsum(float(a["capacity_kw"]) for a in assets) * 1.25,
                250.0,
            )
            grid_import_limit_kw = (
                request.grid_import_limit_kw
                if request.grid_import_limit_kw is not None
                else _round4(default_grid_cap)
            )
            grid_export_limit_kw = (
                request.grid_export_limit_kw
                if request.grid_export_limit_kw is not None
                else _round4(default_grid_cap * 0.75)
            )
            include_heat = any(
                a["asset_type"] in _HEAT_SUPPLY_ASSET_TYPES for a in assets
            )
        elif request.assets is not None and preset_id is None:
            country = request.country or "NL"
            site_id = "custom-site-study"
            site_name = request.site_name or "Custom District Study"
            latitude = (
                request.latitude
                if request.latitude is not None
                else float(_COUNTRY_DEFAULTS[country]["latitude"])
            )
            assets = [
                StudyPipelineService._asset_input_to_dict(a) for a in request.assets
            ]
            default_cap = max(
                math.fsum(float(a["capacity_kw"]) for a in assets) * 1.25, 250.0
            )
            grid_import_limit_kw = (
                request.grid_import_limit_kw
                if request.grid_import_limit_kw is not None
                else _round4(default_cap)
            )
            grid_export_limit_kw = (
                request.grid_export_limit_kw
                if request.grid_export_limit_kw is not None
                else _round4(default_cap * 0.75)
            )
            buildings_spec = [
                {
                    "name": "Custom Reference Building",
                    "building_type": "OFFICE",
                    "floor_area_m2": 3000.0,
                }
            ]
            site_data_source = "user_supplied"
            load_data_source = "user_supplied"
            pv_data_source = "user_supplied"
            heat_data_source = "user_supplied"
            include_heat = request.heat_demand_kw is not None or any(
                a["asset_type"] in _HEAT_SUPPLY_ASSET_TYPES for a in assets
            )
        else:
            preset_key: SamplePresetId = preset_id or "nl_office_pv_bess"
            preset = _SAMPLE_PRESETS[preset_key]
            is_sample = True
            sample_label = str(preset["sample_label"])
            preset_id = preset_key
            country = request.country or preset["country"]
            site_id = str(preset["site_id"])
            site_name = request.site_name or str(preset["site_name"])
            latitude = (
                request.latitude
                if request.latitude is not None
                else float(preset["latitude"])
            )
            grid_import_limit_kw = (
                request.grid_import_limit_kw
                if request.grid_import_limit_kw is not None
                else float(preset["grid_import_limit_kw"])
            )
            grid_export_limit_kw = (
                request.grid_export_limit_kw
                if request.grid_export_limit_kw is not None
                else float(preset["grid_export_limit_kw"])
            )
            assets = (
                [StudyPipelineService._asset_input_to_dict(a) for a in request.assets]
                if request.assets is not None
                else [dict(a) for a in preset["assets"]]
            )
            buildings_spec = [dict(b) for b in preset["buildings"]]
            include_heat = bool(preset["include_heat"])

        # Resolve electricity load, PV, and thermal profiles
        temps_year = outdoor_temperature.generate_temperature_profile(country)
        if request.load_kw is not None:
            actual_load_kw = [float(v) for v in request.load_kw]
            load_data_source = "user_supplied"
        elif db_load_series is not None:
            actual_load_kw = db_load_series
        else:
            synth_load = [0.0] * horizon
            for bldg_spec in buildings_spec:
                annual_elec = demand_electricity.generate_electricity_profile(
                    str(bldg_spec["building_type"]), float(bldg_spec["floor_area_m2"])
                )
                sliced = _slice_circular(annual_elec, start_hour, horizon)
                synth_load = [a + c for a, c in zip(synth_load, sliced, strict=True)]
            actual_load_kw = synth_load

        total_pv_kw = math.fsum(
            float(a["capacity_kw"]) for a in assets if a["asset_type"] == "SOLAR_PV"
        )
        if request.pv_kw is not None:
            actual_pv_kw = [float(v) for v in request.pv_kw]
            pv_p10_kw = [max(0.0, v * 0.85) for v in actual_pv_kw]
            pv_p90_kw = [max(0.0, v * 1.15) for v in actual_pv_kw]
            pv_data_source = "user_supplied"
        elif db_pv_series is not None:
            actual_pv_kw = db_pv_series
            pv_p10_kw = [max(0.0, v * 0.85) for v in actual_pv_kw]
            pv_p90_kw = [max(0.0, v * 1.15) for v in actual_pv_kw]
        elif total_pv_kw > 0.0:
            pv_fc = forecast_pv.forecast_pv(
                capacity_kw=total_pv_kw,
                latitude=latitude,
                country=country,
                hourly_temps=temps_year,
            )
            actual_pv_kw = _slice_circular(pv_fc["hourly_kwh_p50"], start_hour, horizon)
            pv_p10_kw = _slice_circular(pv_fc["hourly_kwh_p10"], start_hour, horizon)
            pv_p90_kw = _slice_circular(pv_fc["hourly_kwh_p90"], start_hour, horizon)
        else:
            actual_pv_kw = [0.0] * horizon
            pv_p10_kw = [0.0] * horizon
            pv_p90_kw = [0.0] * horizon

        if request.heat_demand_kw is not None:
            heat_demand_kw = [float(v) for v in request.heat_demand_kw]
            heat_data_source = "user_supplied"
        elif include_heat:
            synth_heat = [0.0] * horizon
            for bldg_spec in buildings_spec:
                dd = forecast_demand.forecast_demand_degree_day(
                    building_type=str(bldg_spec["building_type"]),
                    floor_area_m2=float(bldg_spec["floor_area_m2"]),
                    country=country,
                    hourly_temps=temps_year,
                )
                sliced_h = _slice_circular(
                    dd["hourly_heating_kwh"], start_hour, horizon
                )
                synth_heat = [a + c for a, c in zip(synth_heat, sliced_h, strict=True)]
            heat_demand_kw = synth_heat
        else:
            heat_demand_kw = [0.0] * horizon

        default_imp, default_exp = _generate_tou_prices(country, horizon, start_hour)
        import_prices = (
            [float(v) for v in request.import_price_eur_per_mwh]
            if request.import_price_eur_per_mwh is not None
            else default_imp
        )
        export_prices = (
            [float(v) for v in request.export_price_eur_per_mwh]
            if request.export_price_eur_per_mwh is not None
            else default_exp
        )
        imbalance_price = (
            float(request.imbalance_price_eur_per_mwh)
            if request.imbalance_price_eur_per_mwh is not None
            else float(_COUNTRY_DEFAULTS[country]["imbalance_eur_per_mwh"])
        )
        co2_factor = (
            float(request.co2_kg_per_kwh)
            if request.co2_kg_per_kwh is not None
            else float(_COUNTRY_DEFAULTS[country]["co2_kg_per_kwh"])
        )

        if request.candidate_strategies is not None:
            strategies: list[CandidateStrategyId] = list(request.candidate_strategies)
        elif grid_export_limit_kw == 0.0:
            strategies = [
                "zero_export_congested",
                "self_consumption_bess",
                "tariff_arbitrage_bess",
                "low_imbalance_reserve",
            ]
        else:
            strategies = [
                "self_consumption_bess",
                "tariff_arbitrage_bess",
                "low_imbalance_reserve",
            ]

        return {
            "site_id": site_id,
            "site_name": site_name,
            "country": country,
            "environment_id": request.environment_id,
            "sample_preset": preset_id,
            "is_sample": is_sample,
            "sample_label": sample_label,
            "site_data_source": site_data_source,
            "load_data_source": load_data_source,
            "pv_data_source": pv_data_source,
            "heat_data_source": heat_data_source,
            "grid_import_limit_kw": grid_import_limit_kw,
            "grid_export_limit_kw": grid_export_limit_kw,
            "assets": assets,
            "building_count": len(buildings_spec),
            "horizon_hours": horizon,
            "start_hour": start_hour,
            "timestep_minutes": request.timestep_minutes,
            "lookahead_steps": request.lookahead_steps,
            "actual_load_kw": actual_load_kw,
            "actual_pv_kw": actual_pv_kw,
            "pv_p10_kw": pv_p10_kw,
            "pv_p90_kw": pv_p90_kw,
            "heat_demand_kw": heat_demand_kw,
            "import_price_eur_per_mwh": import_prices,
            "export_price_eur_per_mwh": export_prices,
            "imbalance_price_eur_per_mwh": imbalance_price,
            "co2_kg_per_kwh": co2_factor,
            "candidate_strategies": strategies,
            "discount_rate": request.discount_rate,
            "project_lifetime_years": request.project_lifetime_years,
            "criteria": (
                [c.model_dump() for c in request.criteria]
                if request.criteria is not None
                else None
            ),
            "oat_delta": request.oat_delta,
            "oat_method": request.oat_method,
            "oat_perturbation_mode": request.oat_perturbation_mode,
            "seed": request.seed,
        }

    @staticmethod
    def _asset_input_to_dict(asset: StudyPipelineAssetInput) -> dict[str, Any]:
        return {
            "id": asset.id,
            "name": asset.name or asset.id,
            "asset_type": asset.asset_type,
            "capacity_kw": asset.capacity_kw,
            "storage_kwh": asset.storage_kwh,
            "efficiency": asset.efficiency,
            "cop": asset.cop,
            "min_soc": asset.min_soc,
            "max_soc": asset.max_soc,
            "initial_soc": asset.initial_soc,
            "curtailment_allowed": asset.curtailment_allowed,
            "floor_area_m2": asset.floor_area_m2,
            "connector_count": asset.connector_count,
            "thermal_capacity_kw": asset.thermal_capacity_kw,
        }
