"""Unit, round-trip, validation, demo-site, and AST purity tests for NGSI-LD serializer."""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.ngsi_ld import (
    ASSET_TYPE_TO_NGSI_TYPE,
    NGSI_LD_CORE_CONTEXT,
    NGSI_TYPE_TO_ASSET_TYPE,
    SMART_DATA_MODELS_CONTEXT,
    export_environment_to_ngsi_ld,
    import_ngsi_ld_to_environment,
    validate_ngsi_ld_bundle,
)

# ---------------------------------------------------------------------------
# Fixtures: Canonical Demo Sites & All-9-Assets Environment
# ---------------------------------------------------------------------------


def _innova_office_environment() -> dict[str, Any]:
    """Innova Office demo site (Den Haag, NL)."""
    return {
        "id": "innova-office",
        "name": "Innova Office Den Haag",
        "description": "Commercial office with PV carport, EV charging hub, and BESS",
        "environment_type": "LEC",
        "status": "PUBLISHED",
        "country": "NL",
        "latitude": 52.0705,
        "longitude": 4.3007,
        "grid_import_limit_kw": 250.0,
        "grid_export_limit_kw": 120.0,
        "metadata": {"demo_site": "innova", "dso": "Stedin"},
        "buildings": [
            {
                "id": "innova-main",
                "name": "Innova Main Building",
                "building_type": "OFFICE",
                "address": "Laan van Nieuw Oost-Indie 131, Den Haag",
                "latitude": 52.0705,
                "longitude": 4.3007,
                "floor_area_m2": 2500.0,
                "num_floors": 3,
                "construction_year": 2005,
                "height_m": 12.5,
                "is_energy_hub": True,
                "connected_to_network": True,
                "heating_demand_kwh_m2_yr": 48.0,
                "cooling_demand_kwh_m2_yr": 22.0,
                "electricity_demand_kwh_m2_yr": 65.0,
            }
        ],
        "assets": [
            {
                "id": "innova-pv-1",
                "name": "PV Carport Array",
                "asset_type": "SOLAR_PV",
                "building_id": "innova-main",
                "capacity_kw": 61.0,
                "efficiency": 0.21,
                "tilt_deg": 15.0,
                "azimuth_deg": 180.0,
                "collector_area_m2": 310.0,
            },
            {
                "id": "innova-bess-1",
                "name": "BESS 100kWh",
                "asset_type": "BATTERY",
                "building_id": "innova-main",
                "capacity_kw": 60.0,
                "storage_kwh": 100.0,
                "efficiency": 0.92,
                "min_soc": 0.1,
                "max_soc": 0.9,
                "initial_soc": 0.5,
                "max_charge_kw": 60.0,
                "max_discharge_kw": 60.0,
            },
            {
                "id": "innova-ev-1",
                "name": "EV Charger Hub",
                "asset_type": "EV_CHARGER",
                "building_id": "innova-main",
                "capacity_kw": 220.0,
                "num_chargers": 10,
                "v2g_capable": True,
            },
        ],
    }


def _befo_zero_export_environment() -> dict[str, Any]:
    """Befo factory demo site (Almelo, NL) with hard zero-export grid constraint."""
    return {
        "id": 2,
        "name": "Befo Factory Almelo",
        "description": "Industrial site in net-congested area; export to grid forbidden",
        "environment_type": "BUILDING",
        "country": "NL",
        "latitude": 52.3567,
        "longitude": 6.6625,
        "grid_import_limit_kw": 400.0,
        "grid_export_limit_kw": 0.0,
        "buildings": [
            {
                "id": 20,
                "name": "Befo Production Hall",
                "building_type": "PRODUCTION",
                "address": "Bedrijvenpark Twente, Almelo",
                "latitude": 52.3567,
                "longitude": 6.6625,
                "floor_area_m2": 4200.0,
                "num_floors": 1,
                "construction_year": 2015,
            }
        ],
        "assets": [
            {
                "id": 201,
                "name": "PV Rooftop 168kWp",
                "asset_type": "SOLAR_PV",
                "building_id": 20,
                "capacity_kw": 168.0,
                "tilt_deg": 10.0,
                "azimuth_deg": 180.0,
            },
            {
                "id": 202,
                "name": "Befo BESS 100kWh",
                "asset_type": "BATTERY",
                "building_id": 20,
                "capacity_kw": 50.0,
                "storage_kwh": 100.0,
                "efficiency": 0.9,
            },
        ],
    }


def _all_nine_assets_environment() -> dict[str, Any]:
    """Environment containing all 9 canonical DigiRES asset types."""
    return {
        "id": "chalmers-campus",
        "name": "Chalmers Multi-Energy Campus",
        "country": "SE",
        "latitude": 57.6898,
        "longitude": 11.9742,
        "grid_import_limit_kw": 2500.0,
        "grid_export_limit_kw": 1000.0,
        "buildings": [
            {
                "id": "hub-north",
                "name": "North Energy Hub",
                "building_type": "MIXED",
                "address": "Chalmersplatsen 4, Gothenburg",
                "latitude": 57.6898,
                "longitude": 11.9742,
                "floor_area_m2": 6400.0,
            },
            {
                "id": "lab-south",
                "name": "South Thermal Lab",
                "building_type": "OFFICE",
                "latitude": 57.6881,
                "longitude": 11.9755,
                "floor_area_m2": 1800.0,
            },
        ],
        "assets": [
            {
                "id": "a-pv",
                "name": "Campus Solar PV",
                "asset_type": "SOLAR_PV",
                "building_id": "hub-north",
                "capacity_kw": 831.0,
                "tilt_deg": 25.0,
                "azimuth_deg": 180.0,
                "collector_area_m2": 4100.0,
            },
            {
                "id": "a-st",
                "name": "Solar Thermal Collectors",
                "asset_type": "SOLAR_THERMAL",
                "building_id": "hub-north",
                "capacity_kw": 120.0,
                "thermal_efficiency": 0.72,
                "tilt_deg": 35.0,
                "azimuth_deg": 180.0,
                "collector_area_m2": 180.0,
                "supply_temperature_c": 75.0,
            },
            {
                "id": "a-bess",
                "name": "Campus BESS",
                "asset_type": "BATTERY",
                "building_id": "hub-north",
                "capacity_kw": 150.0,
                "storage_kwh": 300.0,
                "efficiency": 0.91,
                "min_soc": 0.15,
                "max_soc": 0.95,
            },
            {
                "id": "a-ev",
                "name": "EV Fast Charger",
                "asset_type": "EV_CHARGER",
                "building_id": "hub-north",
                "capacity_kw": 180.0,
                "num_chargers": 4,
                "v2g_capable": False,
            },
            {
                "id": "a-hp",
                "name": "Ground-Source Heat Pump",
                "asset_type": "HEAT_PUMP",
                "building_id": "lab-south",
                "capacity_kw": 120.0,
                "thermal_capacity_kw": 420.0,
                "cop": 3.5,
                "supply_temperature_c": 55.0,
                "return_temperature_c": 40.0,
            },
            {
                "id": "a-tes",
                "name": "Hot Water Thermal Tank",
                "asset_type": "THERMAL_STORAGE",
                "building_id": "lab-south",
                "capacity_kw": 200.0,
                "storage_kwh": 1200.0,
                "efficiency": 0.95,
                "min_temperature_c": 45.0,
                "max_temperature_c": 85.0,
            },
            {
                "id": "a-boiler",
                "name": "Peak Backup Boiler",
                "asset_type": "BOILER",
                "building_id": "lab-south",
                "capacity_kw": 500.0,
                "thermal_efficiency": 0.93,
                "supply_temperature_c": 80.0,
            },
            {
                "id": "a-chp",
                "name": "Campus Biomass CHP",
                "asset_type": "CHP",
                "capacity_kw": 9000.0,
                "electrical_capacity_kw": 3000.0,
                "thermal_capacity_kw": 6000.0,
                "electrical_efficiency": 0.32,
                "thermal_efficiency": 0.56,
                "metadata": {"fuel": "biomass"},
            },
            {
                "id": "a-p2x",
                "name": "PEM Electrolyser",
                "asset_type": "P2X",
                "building_id": "hub-north",
                "capacity_kw": 500.0,
                "electrical_efficiency": 0.68,
                "hydrogen_output_kg_h": 9.5,
            },
        ],
    }


# ---------------------------------------------------------------------------
# Export Structure & Standards Compliance Tests
# ---------------------------------------------------------------------------


def test_export_context_and_entity_structure_innova() -> None:
    env = _innova_office_environment()
    original = copy.deepcopy(env)

    bundle = export_environment_to_ngsi_ld(env)
    # Input dict must not be mutated.
    assert env == original

    assert NGSI_LD_CORE_CONTEXT in bundle["@context"]
    assert SMART_DATA_MODELS_CONTEXT in bundle["@context"]

    validation = validate_ngsi_ld_bundle(bundle)
    assert validation == {"valid": True, "errors": []}

    entities = bundle["entities"]
    # 1 EnergyCommunity + 1 Building + 3 Assets = 5 entities.
    assert len(entities) == 5

    site = entities[0]
    assert site["id"] == "urn:ngsi-ld:EnergyCommunity:innova-office"
    assert site["type"] == "EnergyCommunity"
    assert site["name"] == {"type": "Property", "value": "Innova Office Den Haag"}
    assert site["country"] == {"type": "Property", "value": "NL"}
    assert site["gridImportLimitKw"] == {
        "type": "Property",
        "value": 250.0,
        "unitCode": "KWT",
    }
    assert site["gridExportLimitKw"] == {
        "type": "Property",
        "value": 120.0,
        "unitCode": "KWT",
    }
    assert site["hasBuilding"] == {
        "type": "Relationship",
        "object": "urn:ngsi-ld:Building:innova-main",
    }
    # GeoJSON Point MUST be [longitude, latitude] per RFC 7946 / ETSI GS CIM 009.
    assert site["location"] == {
        "type": "GeoProperty",
        "value": {"type": "Point", "coordinates": [4.3007, 52.0705]},
    }

    bldg = entities[1]
    assert bldg["id"] == "urn:ngsi-ld:Building:innova-main"
    assert bldg["type"] == "Building"
    assert bldg["floorArea"] == {"type": "Property", "value": 2500.0, "unitCode": "MTK"}
    assert bldg["address"] == {
        "type": "Property",
        "value": "Laan van Nieuw Oost-Indie 131, Den Haag",
    }
    assert bldg["refSite"] == {
        "type": "Relationship",
        "object": "urn:ngsi-ld:EnergyCommunity:innova-office",
    }
    assert bldg["hasPhotovoltaicDevice"] == {
        "type": "Relationship",
        "object": "urn:ngsi-ld:PhotovoltaicDevice:innova-pv-1",
    }
    assert bldg["hasBattery"] == {
        "type": "Relationship",
        "object": "urn:ngsi-ld:Battery:innova-bess-1",
    }
    assert bldg["hasDevice"] == {
        "type": "Relationship",
        "object": "urn:ngsi-ld:EVChargingStation:innova-ev-1",
    }


def test_befo_zero_export_preserved_on_export_and_roundtrip() -> None:
    env = _befo_zero_export_environment()
    bundle = export_environment_to_ngsi_ld(env)

    validation = validate_ngsi_ld_bundle(bundle)
    assert validation["valid"] is True

    site = bundle["entities"][0]
    assert site["gridExportLimitKw"] == {
        "type": "Property",
        "value": 0.0,
        "unitCode": "KWT",
    }

    restored = import_ngsi_ld_to_environment(bundle)
    assert restored["id"] == 2
    assert restored["grid_export_limit_kw"] == 0.0
    assert restored["grid_export_limit_kw"] is not None
    assert restored["grid_import_limit_kw"] == 400.0
    assert len(restored["buildings"]) == 1
    assert restored["buildings"][0]["id"] == 20
    assert restored["buildings"][0]["floor_area_m2"] == 4200.0
    assert len(restored["assets"]) == 2
    assert {a["id"] for a in restored["assets"]} == {201, 202}
    assert all(a["building_id"] == 20 for a in restored["assets"])


def test_all_nine_canonical_asset_types_and_unit_codes() -> None:
    assert len(ASSET_TYPE_TO_NGSI_TYPE) == 9
    assert len(NGSI_TYPE_TO_ASSET_TYPE) == 9

    env = _all_nine_assets_environment()
    bundle = export_environment_to_ngsi_ld(env)
    assert validate_ngsi_ld_bundle(bundle) == {"valid": True, "errors": []}

    entities_by_type = {e["type"]: e for e in bundle["entities"]}
    expected_mappings = {
        "SOLAR_PV": "PhotovoltaicDevice",
        "SOLAR_THERMAL": "SolarThermalCollector",
        "BATTERY": "Battery",
        "EV_CHARGER": "EVChargingStation",
        "HEAT_PUMP": "HeatPump",
        "THERMAL_STORAGE": "ThermalStorage",
        "BOILER": "Boiler",
        "CHP": "CombinedHeatPower",
        "P2X": "Electrolyser",
    }
    for digires_type, ngsi_type in expected_mappings.items():
        assert ngsi_type in entities_by_type
        entity = entities_by_type[ngsi_type]
        assert entity["assetType"] == {"type": "Property", "value": digires_type}
        assert entity["nominalPower"]["unitCode"] == "KWT"
        assert entity["refSite"] == {
            "type": "Relationship",
            "object": "urn:ngsi-ld:EnergyCommunity:chalmers-campus",
        }

    # Check specific UN/CEFACT unitCodes across asset types.
    assert entities_by_type["Battery"]["energyCapacity"]["unitCode"] == "KWH"
    assert entities_by_type["Battery"]["efficiency"]["unitCode"] == "P1"
    assert entities_by_type["PhotovoltaicDevice"]["tiltAngle"]["unitCode"] == "DD"
    assert entities_by_type["PhotovoltaicDevice"]["collectorArea"]["unitCode"] == "MTK"
    assert entities_by_type["HeatPump"]["supplyTemperature"]["unitCode"] == "CEL"
    assert entities_by_type["HeatPump"]["coefficientOfPerformance"]["unitCode"] == "C62"
    assert entities_by_type["Electrolyser"]["hydrogenOutputRate"]["unitCode"] == "KGM"

    # Site-level CHP (no building_id) attaches to site hasDevice, not refBuilding.
    chp = entities_by_type["CombinedHeatPower"]
    assert "refBuilding" not in chp
    site = entities_by_type["EnergyCommunity"]
    assert site["hasDevice"] == {
        "type": "Relationship",
        "object": "urn:ngsi-ld:CombinedHeatPower:a-chp",
    }
    assert site["hasBuilding"] == {
        "type": "Relationship",
        "object": [
            "urn:ngsi-ld:Building:hub-north",
            "urn:ngsi-ld:Building:lab-south",
        ],
    }


def test_deterministic_ordering_independent_of_input_order() -> None:
    env_a = _all_nine_assets_environment()
    env_b = copy.deepcopy(env_a)
    env_b["buildings"] = list(reversed(env_b["buildings"]))
    env_b["assets"] = list(reversed(env_b["assets"]))

    bundle_a = export_environment_to_ngsi_ld(env_a)
    bundle_b = export_environment_to_ngsi_ld(env_b)

    assert json.dumps(bundle_a) == json.dumps(bundle_b)


# ---------------------------------------------------------------------------
# Round-Trip Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "env_factory",
    [
        _innova_office_environment,
        _befo_zero_export_environment,
        _all_nine_assets_environment,
    ],
)
def test_lossless_roundtrip_export_then_import(env_factory: Any) -> None:
    env = env_factory()
    bundle = export_environment_to_ngsi_ld(env)
    restored = import_ngsi_ld_to_environment(bundle)

    # Sort lists by id string for canonical comparison (export sorts by URN).
    expected = copy.deepcopy(env)
    expected["buildings"] = sorted(expected["buildings"], key=lambda b: str(b["id"]))
    restored_buildings = sorted(restored["buildings"], key=lambda b: str(b["id"]))
    expected["assets"] = sorted(expected["assets"], key=lambda a: str(a["id"]))
    restored_assets = sorted(restored["assets"], key=lambda a: str(a["id"]))

    restored_comparable = dict(restored)
    restored_comparable["buildings"] = restored_buildings
    restored_comparable["assets"] = restored_assets

    assert restored_comparable == expected

    # Second round-trip produces identical NGSI-LD JSON-LD bundle.
    bundle_again = export_environment_to_ngsi_ld(restored)
    assert json.dumps(bundle_again) == json.dumps(bundle)


def test_export_accepts_nested_building_assets_and_aliases() -> None:
    env: dict[str, Any] = {
        "id": "site-alias",
        "entity_type": "Site",
        "name": "Alias Site",
        "country": "BE",
        "buildings": [
            {
                "id": "b1",
                "name": "Living Lab",
                "floor_area": 850.0,
                "assets": [
                    {
                        "id": "batt-1",
                        "name": "Storage Unit",
                        "asset_type": "BATTERY",
                        "capacity_kw": 25.0,
                        "capacity_kwh": 50.0,
                    }
                ],
            }
        ],
    }

    bundle = export_environment_to_ngsi_ld(env)
    assert validate_ngsi_ld_bundle(bundle) == {"valid": True, "errors": []}
    assert bundle["entities"][0]["type"] == "Site"
    assert bundle["entities"][0]["id"] == "urn:ngsi-ld:Site:site-alias"

    restored = import_ngsi_ld_to_environment(bundle)
    assert restored["id"] == "site-alias"
    assert restored["buildings"][0]["floor_area_m2"] == 850.0
    assert restored["assets"][0]["storage_kwh"] == 50.0
    assert restored["assets"][0]["building_id"] == "b1"


def test_import_external_bundle_without_asset_type_or_ref_building() -> None:
    """External Smart Data Models bundles may omit assetType and refBuilding."""
    bundle: dict[str, Any] = {
        "@context": NGSI_LD_CORE_CONTEXT,
        "entities": [
            {
                "id": "urn:ngsi-ld:Site:ext-1",
                "type": "Site",
                "name": {"type": "Property", "value": "External Site"},
                "country": {"type": "Property", "value": "NL"},
                "hasBuilding": {
                    "type": "Relationship",
                    "object": "urn:ngsi-ld:Building:ext-b1",
                },
            },
            {
                "id": "urn:ngsi-ld:Building:ext-b1",
                "type": "Building",
                "name": {"type": "Property", "value": "Ext Building"},
                "refSite": {
                    "type": "Relationship",
                    "object": "urn:ngsi-ld:Site:ext-1",
                },
                "hasBattery": {
                    "type": "Relationship",
                    "object": "urn:ngsi-ld:Battery:ext-bat-1",
                },
            },
            {
                "id": "urn:ngsi-ld:Battery:ext-bat-1",
                "type": "Battery",
                "name": {"type": "Property", "value": "Ext Battery"},
                "nominalPower": {
                    "type": "Property",
                    "value": 30.0,
                    "unitCode": "KWT",
                },
                "energyCapacity": {
                    "type": "Property",
                    "value": 60.0,
                    "unitCode": "KWH",
                },
            },
        ],
    }

    assert validate_ngsi_ld_bundle(bundle) == {"valid": True, "errors": []}
    restored = import_ngsi_ld_to_environment(bundle)
    assert restored["assets"][0]["asset_type"] == "BATTERY"
    assert restored["assets"][0]["building_id"] == "ext-b1"
    assert restored["assets"][0]["capacity_kw"] == 30.0
    assert restored["assets"][0]["storage_kwh"] == 60.0


# ---------------------------------------------------------------------------
# Edge Cases: Missing Geo, Empty Assets/Buildings, Already-URN IDs
# ---------------------------------------------------------------------------


def test_edge_case_missing_geo_and_empty_buildings_and_assets() -> None:
    env: dict[str, Any] = {
        "id": "minimal-env",
        "name": "Minimal Environment",
        "country": "NL",
        "buildings": [],
        "assets": [],
    }
    bundle = export_environment_to_ngsi_ld(env)
    assert validate_ngsi_ld_bundle(bundle) == {"valid": True, "errors": []}
    assert len(bundle["entities"]) == 1
    assert "location" not in bundle["entities"][0]
    assert "hasBuilding" not in bundle["entities"][0]

    restored = import_ngsi_ld_to_environment(bundle)
    assert restored == {
        "id": "minimal-env",
        "name": "Minimal Environment",
        "country": "NL",
        "buildings": [],
        "assets": [],
    }


def test_edge_case_building_without_geo_or_assets() -> None:
    env: dict[str, Any] = {
        "id": "urn:ngsi-ld:EnergyCommunity:already-urn",
        "name": "No-Geo Community",
        "country": "BE",
        "buildings": [
            {
                "id": "b-nogeo",
                "name": "No-Geo Building",
                "floor_area_m2": 320.0,
            }
        ],
        "assets": [],
    }
    bundle = export_environment_to_ngsi_ld(env)
    assert validate_ngsi_ld_bundle(bundle) == {"valid": True, "errors": []}
    bldg = bundle["entities"][1]
    assert "location" not in bldg
    assert "hasPhotovoltaicDevice" not in bldg
    assert "hasBattery" not in bldg
    assert "hasDevice" not in bldg

    restored = import_ngsi_ld_to_environment(bundle)
    assert restored["id"] == "already-urn"
    assert restored["buildings"][0] == {
        "id": "b-nogeo",
        "name": "No-Geo Building",
        "floor_area_m2": 320.0,
    }


def test_export_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="environment must be a dict"):
        export_environment_to_ngsi_ld("not-a-dict")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Unsupported site entity_type"):
        export_environment_to_ngsi_ld({"id": "1", "entity_type": "Unknown"})

    with pytest.raises(ValueError, match="missing or invalid id"):
        export_environment_to_ngsi_ld({"name": "No ID"})

    with pytest.raises(ValueError, match="empty id"):
        export_environment_to_ngsi_ld({"id": "   "})

    with pytest.raises(ValueError, match="Invalid NGSI-LD URN"):
        export_environment_to_ngsi_ld({"id": "bad id with spaces"})

    with pytest.raises(ValueError, match="coordinates must be finite"):
        export_environment_to_ngsi_ld(
            {"id": "1", "latitude": float("nan"), "longitude": 4.3}
        )

    with pytest.raises(ValueError, match="coordinates must be finite"):
        export_environment_to_ngsi_ld(
            {"id": "1", "latitude": 52.0, "longitude": float("inf")}
        )

    with pytest.raises(ValueError, match="real numbers"):
        export_environment_to_ngsi_ld({"id": "1", "latitude": 52.0, "longitude": None})

    with pytest.raises(ValueError, match="longitude .* out of range"):
        export_environment_to_ngsi_ld({"id": "1", "latitude": 52.0, "longitude": 181.0})

    with pytest.raises(ValueError, match="latitude .* out of range"):
        export_environment_to_ngsi_ld({"id": "1", "latitude": -91.0, "longitude": 4.0})

    with pytest.raises(ValueError, match="Property value must be finite"):
        export_environment_to_ngsi_ld({"id": "1", "grid_import_limit_kw": float("inf")})

    with pytest.raises(ValueError, match="Unsupported DigiRES asset_type"):
        export_environment_to_ngsi_ld(
            {
                "id": "1",
                "assets": [{"id": "a1", "asset_type": "NUCLEAR", "capacity_kw": 100.0}],
            }
        )

    with pytest.raises(ValueError, match="unknown building_id"):
        export_environment_to_ngsi_ld(
            {
                "id": "1",
                "buildings": [],
                "assets": [
                    {
                        "id": "a1",
                        "asset_type": "SOLAR_PV",
                        "building_id": "missing-bldg",
                        "capacity_kw": 10.0,
                    }
                ],
            }
        )

    with pytest.raises(ValueError, match="Duplicate building URN"):
        export_environment_to_ngsi_ld(
            {
                "id": "1",
                "buildings": [{"id": "b1"}, {"id": "b1"}],
            }
        )

    with pytest.raises(ValueError, match="Duplicate asset URN"):
        export_environment_to_ngsi_ld(
            {
                "id": "1",
                "assets": [
                    {"id": "pv1", "asset_type": "SOLAR_PV", "capacity_kw": 5.0},
                    {"id": "pv1", "asset_type": "SOLAR_PV", "capacity_kw": 10.0},
                ],
            }
        )

    with pytest.raises(ValueError, match="must be a list"):
        export_environment_to_ngsi_ld({"id": "1", "buildings": "bad"})

    with pytest.raises(ValueError, match="building entry must be a dict"):
        export_environment_to_ngsi_ld({"id": "1", "buildings": ["bad"]})

    with pytest.raises(ValueError, match="'assets' must be a list"):
        export_environment_to_ngsi_ld(
            {"id": "1", "buildings": [{"id": "b1", "assets": "bad"}]}
        )

    with pytest.raises(ValueError, match="Each asset in building"):
        export_environment_to_ngsi_ld(
            {"id": "1", "buildings": [{"id": "b1", "assets": ["bad"]}]}
        )

    with pytest.raises(ValueError, match="environment\\['assets'\\] must be a list"):
        export_environment_to_ngsi_ld({"id": "1", "assets": "bad"})

    with pytest.raises(ValueError, match="Each asset entry must be a dict"):
        export_environment_to_ngsi_ld({"id": "1", "assets": ["bad"]})


# ---------------------------------------------------------------------------
# Validator Error Cases
# ---------------------------------------------------------------------------


def _codes(result: dict[str, Any]) -> set[str]:
    return {err["code"] for err in result["errors"]}


def test_validate_bundle_top_level_and_context_errors() -> None:
    res = validate_ngsi_ld_bundle("not-a-dict")  # type: ignore[arg-type]
    assert res["valid"] is False
    assert "INVALID_BUNDLE" in _codes(res)

    # Missing @context
    res = validate_ngsi_ld_bundle({"entities": []})
    assert res["valid"] is False
    assert "MISSING_CONTEXT" in _codes(res)

    # Empty @context list
    res = validate_ngsi_ld_bundle({"@context": [], "entities": []})
    assert "INVALID_CONTEXT" in _codes(res)

    # Invalid @context URI string
    res = validate_ngsi_ld_bundle({"@context": "ftp://invalid", "entities": []})
    assert "INVALID_CONTEXT" in _codes(res)

    # Invalid @context list entries (bad URI, empty dict, int)
    res = validate_ngsi_ld_bundle({"@context": ["not-a-uri", {}, 42], "entities": []})
    assert res["valid"] is False
    assert len(res["errors"]) == 3
    assert _codes(res) == {"INVALID_CONTEXT"}

    # Non-string/non-list @context
    res = validate_ngsi_ld_bundle({"@context": 123, "entities": []})
    assert "INVALID_CONTEXT" in _codes(res)

    # Valid inline context mapping + URI
    res = validate_ngsi_ld_bundle(
        {
            "@context": [{"foo": "https://example.org/foo"}, NGSI_LD_CORE_CONTEXT],
            "entities": [],
        }
    )
    assert res["valid"] is True

    # Missing entities list
    res = validate_ngsi_ld_bundle({"@context": [NGSI_LD_CORE_CONTEXT]})
    assert "INVALID_ENTITIES" in _codes(res)


def test_validate_entity_urn_type_and_duplicate_ids() -> None:
    bundle: dict[str, Any] = {
        "@context": [NGSI_LD_CORE_CONTEXT],
        "entities": [
            "not-a-dict",
            {"id": "bad-urn", "type": "Building"},
            {"id": "urn:ngsi-ld:Building:dup-1", "type": ""},
            {"id": "urn:ngsi-ld:Building:dup-1", "type": "Building"},
        ],
    }
    res = validate_ngsi_ld_bundle(bundle)
    assert res["valid"] is False
    codes = _codes(res)
    assert "INVALID_ENTITY" in codes
    assert "INVALID_URN" in codes
    assert "MISSING_ENTITY_TYPE" in codes
    assert "DUPLICATE_ENTITY_ID" in codes


def test_validate_property_errors() -> None:
    bundle: dict[str, Any] = {
        "@context": [NGSI_LD_CORE_CONTEXT],
        "entities": [
            {
                "id": "urn:ngsi-ld:Battery:b1",
                "type": "Battery",
                "rawString": "not-an-attribute-dict",
                "unknownAttr": {"type": "TemporalProperty", "value": 1},
                "missingVal": {"type": "Property"},
                "nullVal": {"type": "Property", "value": None},
                "nanVal": {"type": "Property", "value": float("nan")},
                "infVal": {"type": "Property", "value": float("inf")},
                "badUnit": {"type": "Property", "value": 10.0, "unitCode": "  "},
            }
        ],
    }
    res = validate_ngsi_ld_bundle(bundle)
    assert res["valid"] is False
    codes = _codes(res)
    assert "INVALID_ATTRIBUTE" in codes
    assert "INVALID_ATTRIBUTE_TYPE" in codes
    assert "MISSING_PROPERTY_VALUE" in codes
    assert "NON_FINITE_VALUE" in codes
    assert "INVALID_UNIT_CODE" in codes


@pytest.mark.parametrize(
    ("geo_attr", "expected_code"),
    [
        ({"type": "GeoProperty"}, "MISSING_GEO_VALUE"),
        ({"type": "GeoProperty", "value": "not-a-dict"}, "INVALID_GEO_PROPERTY"),
        (
            {"type": "GeoProperty", "value": {"type": "Polygon", "coordinates": []}},
            "INVALID_GEO_PROPERTY",
        ),
        (
            {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [4.3]}},
            "INVALID_GEO_COORDINATES",
        ),
        (
            {
                "type": "GeoProperty",
                "value": {"type": "Point", "coordinates": [True, 52.0]},
            },
            "INVALID_GEO_COORDINATES",
        ),
        (
            {
                "type": "GeoProperty",
                "value": {"type": "Point", "coordinates": [float("nan"), 52.0]},
            },
            "INVALID_GEO_COORDINATES",
        ),
        (
            {
                "type": "GeoProperty",
                "value": {"type": "Point", "coordinates": [4.3, float("-inf")]},
            },
            "INVALID_GEO_COORDINATES",
        ),
        (
            {
                "type": "GeoProperty",
                "value": {"type": "Point", "coordinates": [181.0, 52.0]},
            },
            "INVALID_GEO_COORDINATES",
        ),
        (
            {
                "type": "GeoProperty",
                "value": {"type": "Point", "coordinates": [4.3, -95.0]},
            },
            "INVALID_GEO_COORDINATES",
        ),
    ],
)
def test_validate_geo_property_errors(
    geo_attr: dict[str, Any], expected_code: str
) -> None:
    bundle: dict[str, Any] = {
        "@context": [NGSI_LD_CORE_CONTEXT],
        "entities": [
            {
                "id": "urn:ngsi-ld:Building:geo-test",
                "type": "Building",
                "location": geo_attr,
            }
        ],
    }
    res = validate_ngsi_ld_bundle(bundle)
    assert res["valid"] is False
    assert expected_code in _codes(res)


def test_validate_geo_property_accepts_3d_coordinates() -> None:
    bundle: dict[str, Any] = {
        "@context": [NGSI_LD_CORE_CONTEXT],
        "entities": [
            {
                "id": "urn:ngsi-ld:Building:geo-3d",
                "type": "Building",
                "location": {
                    "type": "GeoProperty",
                    "value": {"type": "Point", "coordinates": [4.3007, 52.0705, 5.2]},
                },
            }
        ],
    }
    assert validate_ngsi_ld_bundle(bundle) == {"valid": True, "errors": []}


def test_validate_relationship_errors_and_dangling_urns() -> None:
    bundle: dict[str, Any] = {
        "@context": [NGSI_LD_CORE_CONTEXT],
        "entities": [
            {
                "id": "urn:ngsi-ld:Building:b1",
                "type": "Building",
                "missingObj": {"type": "Relationship"},
                "emptyList": {"type": "Relationship", "object": []},
                "badType": {"type": "Relationship", "object": 123},
                "nonStringItem": {"type": "Relationship", "object": [123]},
                "malformedUrn": {"type": "Relationship", "object": "not:a:urn"},
                "danglingSingle": {
                    "type": "Relationship",
                    "object": "urn:ngsi-ld:EnergyCommunity:does-not-exist",
                },
                "danglingList": {
                    "type": "Relationship",
                    "object": [
                        "urn:ngsi-ld:Building:b1",
                        "urn:ngsi-ld:Battery:missing-bat",
                    ],
                },
            }
        ],
    }
    res = validate_ngsi_ld_bundle(bundle)
    assert res["valid"] is False
    codes = _codes(res)
    assert "MISSING_RELATIONSHIP_OBJECT" in codes
    assert "INVALID_RELATIONSHIP_OBJECT" in codes
    assert "INVALID_URN" in codes
    assert "DANGLING_RELATIONSHIP" in codes


def test_import_rejects_invalid_or_malformed_bundles() -> None:
    # Fails validation -> raises ValueError
    with pytest.raises(ValueError, match="Invalid NGSI-LD bundle"):
        import_ngsi_ld_to_environment({"entities": []})

    # Zero site entities
    with pytest.raises(ValueError, match="Expected exactly 1 EnergyCommunity/Site"):
        import_ngsi_ld_to_environment(
            {
                "@context": [NGSI_LD_CORE_CONTEXT],
                "entities": [{"id": "urn:ngsi-ld:Building:b1", "type": "Building"}],
            }
        )

    # Unrecognized asset type
    with pytest.raises(ValueError, match="Unrecognized NGSI-LD asset entity type"):
        import_ngsi_ld_to_environment(
            {
                "@context": [NGSI_LD_CORE_CONTEXT],
                "entities": [
                    {"id": "urn:ngsi-ld:EnergyCommunity:e1", "type": "EnergyCommunity"},
                    {"id": "urn:ngsi-ld:FluxCapacitor:f1", "type": "FluxCapacitor"},
                ],
            }
        )

    # Unsupported assetType property value
    with pytest.raises(ValueError, match="Unsupported DigiRES assetType"):
        import_ngsi_ld_to_environment(
            {
                "@context": [NGSI_LD_CORE_CONTEXT],
                "entities": [
                    {"id": "urn:ngsi-ld:EnergyCommunity:e1", "type": "EnergyCommunity"},
                    {
                        "id": "urn:ngsi-ld:Battery:b1",
                        "type": "Battery",
                        "assetType": {"type": "Property", "value": "FUSION_REACTOR"},
                    },
                ],
            }
        )


@pytest.mark.parametrize("ngsi_key", ["gridImportLimitKw", "gridExportLimitKw"])
@pytest.mark.parametrize(
    "bad_value",
    [
        "NaN",
        "nan",
        "Infinity",
        "-Infinity",
        "inf",
        "-inf",
        "250.0",
        "not-a-number",
        True,
        False,
        {"kw": 100},
        [100.0],
        10**400,
    ],
)
def test_import_rejects_non_finite_bool_and_non_numeric_grid_limits(
    ngsi_key: str, bad_value: Any
) -> None:
    """Reject NaN/Inf strings, booleans, dicts/lists, and huge ints with ValueError."""
    bundle: dict[str, Any] = {
        "@context": [NGSI_LD_CORE_CONTEXT],
        "entities": [
            {
                "id": "urn:ngsi-ld:EnergyCommunity:e1",
                "type": "EnergyCommunity",
                ngsi_key: {"type": "Property", "value": bad_value, "unitCode": "KWT"},
            }
        ],
    }
    with pytest.raises(ValueError):
        import_ngsi_ld_to_environment(bundle)


def test_import_accepts_integer_and_zero_grid_limits() -> None:
    """Integer grid limits (including 0) are accepted and coerced to float."""
    bundle: dict[str, Any] = {
        "@context": [NGSI_LD_CORE_CONTEXT],
        "entities": [
            {
                "id": "urn:ngsi-ld:EnergyCommunity:e1",
                "type": "EnergyCommunity",
                "gridImportLimitKw": {
                    "type": "Property",
                    "value": 300,
                    "unitCode": "KWT",
                },
                "gridExportLimitKw": {
                    "type": "Property",
                    "value": 0,
                    "unitCode": "KWT",
                },
            }
        ],
    }
    restored = import_ngsi_ld_to_environment(bundle)
    assert restored["grid_import_limit_kw"] == 300.0
    assert isinstance(restored["grid_import_limit_kw"], float)
    assert restored["grid_export_limit_kw"] == 0.0
    assert isinstance(restored["grid_export_limit_kw"], float)


@pytest.mark.parametrize(
    "environment",
    [
        # Building collides with environment URN
        {
            "id": "site-1",
            "buildings": [{"id": "urn:ngsi-ld:EnergyCommunity:site-1"}],
        },
        # Environment pre-formatted URN collides with building URN
        {
            "id": "urn:ngsi-ld:Building:b1",
            "buildings": [{"id": "b1"}],
        },
        # Asset collides with environment URN
        {
            "id": "site-1",
            "assets": [
                {
                    "id": "urn:ngsi-ld:EnergyCommunity:site-1",
                    "asset_type": "SOLAR_PV",
                    "capacity_kw": 10.0,
                }
            ],
        },
        # Environment pre-formatted URN collides with asset URN
        {
            "id": "urn:ngsi-ld:Battery:bat-1",
            "assets": [
                {
                    "id": "bat-1",
                    "asset_type": "BATTERY",
                    "capacity_kw": 25.0,
                }
            ],
        },
        # Asset collides with building URN
        {
            "id": "site-1",
            "buildings": [{"id": "b1"}],
            "assets": [
                {
                    "id": "urn:ngsi-ld:Building:b1",
                    "asset_type": "SOLAR_PV",
                    "building_id": "b1",
                    "capacity_kw": 10.0,
                }
            ],
        },
        # Building pre-formatted URN collides with nested asset URN
        {
            "id": "site-1",
            "buildings": [
                {
                    "id": "urn:ngsi-ld:PhotovoltaicDevice:pv-1",
                    "assets": [
                        {
                            "id": "pv-1",
                            "asset_type": "SOLAR_PV",
                            "capacity_kw": 15.0,
                        }
                    ],
                }
            ],
        },
    ],
)
def test_export_rejects_cross_collection_urn_collisions(
    environment: dict[str, Any],
) -> None:
    """Export must raise ValueError on URN collisions across env, buildings, and assets."""
    with pytest.raises(ValueError, match="Duplicate entity URN across collections"):
        export_environment_to_ngsi_ld(environment)


# ---------------------------------------------------------------------------
# AST Purity Guard
# ---------------------------------------------------------------------------


def test_ngsi_ld_module_is_strictly_pure_stdlib_only() -> None:
    """Verify ngsi_ld.py has zero DB, FastAPI, network, filesystem, or app imports."""
    module_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "ngsi_ld.py"
    )
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))

    allowed_stdlib = {"__future__", "copy", "math", "re", "typing"}
    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_modules.add(node.module.split(".")[0])

    disallowed = imported_modules - allowed_stdlib
    assert disallowed == set(), (
        f"Disallowed imports in ngsi_ld.py: {sorted(disallowed)}"
    )
