"""ETSI GS CIM 009 NGSI-LD v1.8 and Smart Data Models interoperability serializer.

Provides pure, side-effect-free functions (dict in / dict out, zero DB or I/O
dependencies) to serialize, deserialize, and validate DigiRES digital-twin
environments, buildings, and multi-energy assets as ETSI GS CIM 009 NGSI-LD
v1.8 JSON-LD bundles aligned with FIWARE Smart Data Models.

Standards referenced:
- ETSI GS CIM 009 (NGSI-LD API & Information Model, Core Context v1.8):
  https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context-v1.8.jsonld
- FIWARE / Smart Data Models Initiative:
  https://smart-data-models.github.io/data-models/context.jsonld
- UN/CEFACT Recommendation 20 unit codes:
  KWT (kW), KWH (kWh), CEL (°C), P1 (percent/ratio), DD (degree), MTK (m²),
  MTR (m), C62 (dimensionless one), KGM (kg).
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

# ---------------------------------------------------------------------------
# Standards & Context Constants
# ---------------------------------------------------------------------------

NGSI_LD_CORE_CONTEXT: str = (
    "https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context-v1.8.jsonld"
)
SMART_DATA_MODELS_CONTEXT: str = (
    "https://smart-data-models.github.io/data-models/context.jsonld"
)
DEFAULT_NGSI_LD_CONTEXT: tuple[str, ...] = (
    SMART_DATA_MODELS_CONTEXT,
    NGSI_LD_CORE_CONTEXT,
)

SITE_ENTITY_TYPES: frozenset[str] = frozenset({"EnergyCommunity", "Site"})
DEFAULT_SITE_ENTITY_TYPE: str = "EnergyCommunity"
BUILDING_ENTITY_TYPE: str = "Building"

# All 9 canonical DigiRES asset types -> Smart Data Models / NGSI-LD entity types.
ASSET_TYPE_TO_NGSI_TYPE: dict[str, str] = {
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
NGSI_TYPE_TO_ASSET_TYPE: dict[str, str] = {
    ngsi_type: asset_type for asset_type, ngsi_type in ASSET_TYPE_TO_NGSI_TYPE.items()
}

# Building relationship attribute chosen by DigiRES asset type.
_ASSET_RELATIONSHIP_BY_TYPE: dict[str, str] = {
    "SOLAR_PV": "hasPhotovoltaicDevice",
    "BATTERY": "hasBattery",
}
_DEFAULT_BUILDING_ASSET_RELATIONSHIP: str = "hasDevice"

# URN syntax per ETSI GS CIM 009: urn:ngsi-ld:<EntityType>:<EntityId>
_URN_PATTERN: re.Pattern[str] = re.compile(
    r"^urn:ngsi-ld:(?P<entity_type>[A-Za-z][A-Za-z0-9_-]*):(?P<local_id>[A-Za-z0-9][A-Za-z0-9._:@-]*)$"
)
_URI_PATTERN: re.Pattern[str] = re.compile(r"^https?://[^\s]+$")
_INT_ID_PATTERN: re.Pattern[str] = re.compile(r"^(?:0|[1-9][0-9]*)$")

# ---------------------------------------------------------------------------
# Property Mapping Tables (DigiRES snake_case <-> NGSI-LD camelCase + unitCode)
# ---------------------------------------------------------------------------

# (digires_key, ngsi_ld_key, unit_code_or_none)
_ENVIRONMENT_PROPERTY_SPECS: tuple[tuple[str, str, str | None], ...] = (
    ("name", "name", None),
    ("description", "description", None),
    ("environment_type", "environmentType", None),
    ("status", "status", None),
    ("country", "country", None),
    ("grid_import_limit_kw", "gridImportLimitKw", "KWT"),
    ("grid_export_limit_kw", "gridExportLimitKw", "KWT"),
    ("metadata", "metadata", None),
)

_BUILDING_PROPERTY_SPECS: tuple[tuple[str, str, str | None], ...] = (
    ("name", "name", None),
    ("building_type", "buildingType", None),
    ("address", "address", None),
    ("floor_area_m2", "floorArea", "MTK"),
    ("num_floors", "floorsAboveGround", None),
    ("construction_year", "constructionYear", None),
    ("height_m", "height", "MTR"),
    ("is_energy_hub", "isEnergyHub", None),
    ("connected_to_network", "connectedToNetwork", None),
    ("heating_demand_kwh_m2_yr", "heatingDemand", "KWH"),
    ("cooling_demand_kwh_m2_yr", "coolingDemand", "KWH"),
    ("electricity_demand_kwh_m2_yr", "electricityDemand", "KWH"),
    ("metadata", "metadata", None),
)

_ASSET_PROPERTY_SPECS: tuple[tuple[str, str, str | None], ...] = (
    ("name", "name", None),
    ("capacity_kw", "nominalPower", "KWT"),
    ("thermal_capacity_kw", "thermalCapacity", "KWT"),
    ("electrical_capacity_kw", "electricalCapacity", "KWT"),
    ("max_charge_kw", "maxChargePower", "KWT"),
    ("max_discharge_kw", "maxDischargePower", "KWT"),
    ("storage_kwh", "energyCapacity", "KWH"),
    ("efficiency", "efficiency", "P1"),
    ("thermal_efficiency", "thermalEfficiency", "P1"),
    ("electrical_efficiency", "electricalEfficiency", "P1"),
    ("min_soc", "minStateOfCharge", "P1"),
    ("max_soc", "maxStateOfCharge", "P1"),
    ("initial_soc", "initialStateOfCharge", "P1"),
    ("cop", "coefficientOfPerformance", "C62"),
    ("supply_temperature_c", "supplyTemperature", "CEL"),
    ("return_temperature_c", "returnTemperature", "CEL"),
    ("min_temperature_c", "minTemperature", "CEL"),
    ("max_temperature_c", "maxTemperature", "CEL"),
    ("tilt_deg", "tiltAngle", "DD"),
    ("azimuth_deg", "azimuthAngle", "DD"),
    ("collector_area_m2", "collectorArea", "MTK"),
    ("num_chargers", "socketNumber", None),
    ("v2g_capable", "v2gCapable", None),
    ("hydrogen_output_kg_h", "hydrogenOutputRate", "KGM"),
    ("metadata", "metadata", None),
)

_VALID_ATTRIBUTE_TYPES: frozenset[str] = frozenset(
    {"Property", "GeoProperty", "Relationship"}
)


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


def _is_real_number(value: Any) -> bool:
    """Return True if value is an int or float (excluding bool)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite_real_number(value: Any) -> bool:
    """Return True if value is a real number (not bool) convertible to a finite float."""
    if not _is_real_number(value):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _coerce_finite_float(value: Any, label: str) -> float:
    """Validate that value is a finite real number (not bool) and return float."""
    if not _is_finite_real_number(value):
        raise ValueError(f"{label} must be a finite real number, got {value!r}")
    return float(value)


def _validate_coordinates(
    lon: Any, lat: Any, context_label: str
) -> tuple[float, float]:
    """Validate WGS84 (longitude, latitude) coordinates and return floats.

    Args:
        lon: Longitude in decimal degrees, must lie in [-180, 180].
        lat: Latitude in decimal degrees, must lie in [-90, 90].
        context_label: Label used in ValueError messages.

    Returns:
        Tuple of (float(lon), float(lat)).

    Raises:
        ValueError: If coordinates are non-numeric, non-finite, or out of bounds.
    """
    if not _is_real_number(lon) or not _is_real_number(lat):
        raise ValueError(
            f"{context_label}: longitude and latitude must be real numbers"
        )
    if not (_is_finite_real_number(lon) and _is_finite_real_number(lat)):
        raise ValueError(f"{context_label}: coordinates must be finite")
    lon_f = float(lon)
    lat_f = float(lat)
    if not (-180.0 <= lon_f <= 180.0):
        raise ValueError(f"{context_label}: longitude {lon_f} out of range [-180, 180]")
    if not (-90.0 <= lat_f <= 90.0):
        raise ValueError(f"{context_label}: latitude {lat_f} out of range [-90, 90]")
    return lon_f, lat_f


def _make_urn(entity_type: str, raw_id: Any) -> str:
    """Build and verify a canonical NGSI-LD URN `urn:ngsi-ld:<Type>:<Id>`."""
    if raw_id is None or isinstance(raw_id, bool):
        raise ValueError(f"Entity of type {entity_type!r} has missing or invalid id")
    raw_str = str(raw_id).strip()
    if not raw_str:
        raise ValueError(f"Entity of type {entity_type!r} has empty id")
    if raw_str.startswith("urn:ngsi-ld:"):
        urn = raw_str
    else:
        urn = f"urn:ngsi-ld:{entity_type}:{raw_str}"
    if _URN_PATTERN.match(urn) is None:
        raise ValueError(f"Invalid NGSI-LD URN generated: {urn!r}")
    return urn


def _decode_local_id(urn: str) -> int | str:
    """Extract local identifier from an NGSI-LD URN, restoring integer IDs."""
    match = _URN_PATTERN.match(urn)
    if match is None:
        raise ValueError(f"Invalid NGSI-LD URN: {urn!r}")
    local_id = match.group("local_id")
    if _INT_ID_PATTERN.match(local_id) is not None:
        return int(local_id)
    return local_id


def _make_property(value: Any, unit_code: str | None = None) -> dict[str, Any]:
    """Construct an NGSI-LD Property attribute dict."""
    if _is_real_number(value) and not _is_finite_real_number(value):
        raise ValueError(f"Property value must be finite, got {value!r}")
    prop: dict[str, Any] = {
        "type": "Property",
        "value": copy.deepcopy(value),
    }
    if unit_code is not None:
        prop["unitCode"] = unit_code
    return prop


def _make_geo_point(lon: float, lat: float) -> dict[str, Any]:
    """Construct an NGSI-LD GeoProperty dict with a WGS84 GeoJSON Point."""
    return {
        "type": "GeoProperty",
        "value": {
            "type": "Point",
            "coordinates": [lon, lat],
        },
    }


def _make_relationship(targets: list[str]) -> dict[str, Any]:
    """Construct an NGSI-LD Relationship attribute dict (single or sorted multi-object)."""
    unique_sorted = sorted(set(targets))
    if len(unique_sorted) == 1:
        return {"type": "Relationship", "object": unique_sorted[0]}
    return {"type": "Relationship", "object": unique_sorted}


def _extract_relationship_targets(attr: dict[str, Any]) -> list[str]:
    """Extract target URN(s) from a validated Relationship attribute."""
    obj = attr.get("object")
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, list):
        return [item for item in obj if isinstance(item, str)]
    return []


def _extract_location(
    entity: dict[str, Any],
) -> tuple[float, float] | None:
    """Extract (latitude, longitude) from an entity's `location` GeoProperty."""
    location = entity.get("location")
    if not isinstance(location, dict) or location.get("type") != "GeoProperty":
        return None
    geo_value = location.get("value")
    if not isinstance(geo_value, dict) or geo_value.get("type") != "Point":
        return None
    coords = geo_value.get("coordinates")
    if not isinstance(coords, list) or len(coords) < 2:
        return None
    lon, lat = _validate_coordinates(
        coords[0], coords[1], f"Entity {entity.get('id')!r}"
    )
    return lat, lon


def _add_error(
    errors: list[dict[str, str]],
    code: str,
    path: str,
    message: str,
) -> None:
    """Append a structured validation error entry."""
    errors.append({"code": code, "path": path, "message": message})


def _validate_context(bundle: dict[str, Any], errors: list[dict[str, str]]) -> None:
    """Validate top-level `@context` per ETSI GS CIM 009."""
    if "@context" not in bundle:
        _add_error(
            errors,
            "MISSING_CONTEXT",
            "@context",
            "NGSI-LD bundle must include a top-level '@context'.",
        )
        return

    context = bundle["@context"]
    if isinstance(context, str):
        if _URI_PATTERN.match(context) is None:
            _add_error(
                errors,
                "INVALID_CONTEXT",
                "@context",
                f"'@context' string must be a valid HTTP(S) URI, got {context!r}.",
            )
        return

    if isinstance(context, list):
        if not context:
            _add_error(
                errors,
                "INVALID_CONTEXT",
                "@context",
                "'@context' list must not be empty.",
            )
            return
        for idx, item in enumerate(context):
            if isinstance(item, str):
                if _URI_PATTERN.match(item) is None:
                    _add_error(
                        errors,
                        "INVALID_CONTEXT",
                        f"@context[{idx}]",
                        f"Context entry must be a valid HTTP(S) URI, got {item!r}.",
                    )
            elif isinstance(item, dict):
                if not item:
                    _add_error(
                        errors,
                        "INVALID_CONTEXT",
                        f"@context[{idx}]",
                        "Inline '@context' object must not be empty.",
                    )
            else:
                _add_error(
                    errors,
                    "INVALID_CONTEXT",
                    f"@context[{idx}]",
                    "Context entry must be a URI string or inline mapping.",
                )
        return

    _add_error(
        errors,
        "INVALID_CONTEXT",
        "@context",
        "'@context' must be a URI string or a non-empty list of URIs/mappings.",
    )


def _validate_geo_property(
    attr: dict[str, Any],
    path: str,
    errors: list[dict[str, str]],
) -> None:
    """Validate an NGSI-LD GeoProperty carrying a WGS84 GeoJSON Point."""
    if "value" not in attr or attr["value"] is None:
        _add_error(
            errors,
            "MISSING_GEO_VALUE",
            f"{path}.value",
            "GeoProperty must contain a non-null GeoJSON 'value'.",
        )
        return

    geo_value = attr["value"]
    if not isinstance(geo_value, dict):
        _add_error(
            errors,
            "INVALID_GEO_PROPERTY",
            f"{path}.value",
            "GeoProperty 'value' must be a GeoJSON object.",
        )
        return

    if geo_value.get("type") != "Point":
        _add_error(
            errors,
            "INVALID_GEO_PROPERTY",
            f"{path}.value.type",
            f"GeoProperty 'value.type' must be 'Point', got {geo_value.get('type')!r}.",
        )
        return

    coords = geo_value.get("coordinates")
    if not isinstance(coords, list) or len(coords) not in (2, 3):
        _add_error(
            errors,
            "INVALID_GEO_COORDINATES",
            f"{path}.value.coordinates",
            "GeoJSON Point 'coordinates' must be a [lon, lat] (or [lon, lat, alt]) list.",
        )
        return

    if not all(_is_real_number(c) for c in coords):
        _add_error(
            errors,
            "INVALID_GEO_COORDINATES",
            f"{path}.value.coordinates",
            "GeoJSON Point coordinates must be real numbers (not booleans or strings).",
        )
        return

    if not all(_is_finite_real_number(c) for c in coords):
        _add_error(
            errors,
            "INVALID_GEO_COORDINATES",
            f"{path}.value.coordinates",
            "GeoJSON Point coordinates must be finite numbers (no NaN or Infinity).",
        )
        return

    floats = [float(c) for c in coords]

    lon, lat = floats[0], floats[1]
    if not (-180.0 <= lon <= 180.0):
        _add_error(
            errors,
            "INVALID_GEO_COORDINATES",
            f"{path}.value.coordinates[0]",
            f"Longitude {lon} is outside valid WGS84 range [-180, 180].",
        )
    if not (-90.0 <= lat <= 90.0):
        _add_error(
            errors,
            "INVALID_GEO_COORDINATES",
            f"{path}.value.coordinates[1]",
            f"Latitude {lat} is outside valid WGS84 range [-90, 90].",
        )


def _validate_property(
    attr: dict[str, Any],
    path: str,
    errors: list[dict[str, str]],
) -> None:
    """Validate an NGSI-LD Property attribute."""
    if "value" not in attr or attr["value"] is None:
        _add_error(
            errors,
            "MISSING_PROPERTY_VALUE",
            f"{path}.value",
            "Property must contain a non-null 'value'.",
        )
    else:
        val = attr["value"]
        if _is_real_number(val) and not _is_finite_real_number(val):
            _add_error(
                errors,
                "NON_FINITE_VALUE",
                f"{path}.value",
                f"Numeric Property value must be finite, got {val!r}.",
            )

    if "unitCode" in attr:
        unit_code = attr["unitCode"]
        if not isinstance(unit_code, str) or not unit_code.strip():
            _add_error(
                errors,
                "INVALID_UNIT_CODE",
                f"{path}.unitCode",
                "Property 'unitCode' must be a non-empty UN/CEFACT string.",
            )


def _validate_relationship(
    attr: dict[str, Any],
    path: str,
    known_ids: set[str],
    errors: list[dict[str, str]],
) -> None:
    """Validate an NGSI-LD Relationship attribute and referential integrity."""
    if "object" not in attr or attr["object"] is None:
        _add_error(
            errors,
            "MISSING_RELATIONSHIP_OBJECT",
            f"{path}.object",
            "Relationship must contain a non-null 'object' URN or list of URNs.",
        )
        return

    obj = attr["object"]
    if isinstance(obj, str):
        targets: list[tuple[str, str]] = [(f"{path}.object", obj)]
    elif isinstance(obj, list):
        if not obj:
            _add_error(
                errors,
                "INVALID_RELATIONSHIP_OBJECT",
                f"{path}.object",
                "Relationship 'object' list must not be empty.",
            )
            return
        targets = []
        for idx, item in enumerate(obj):
            if not isinstance(item, str):
                _add_error(
                    errors,
                    "INVALID_RELATIONSHIP_OBJECT",
                    f"{path}.object[{idx}]",
                    "Relationship 'object' list entries must be URN strings.",
                )
            else:
                targets.append((f"{path}.object[{idx}]", item))
    else:
        _add_error(
            errors,
            "INVALID_RELATIONSHIP_OBJECT",
            f"{path}.object",
            "Relationship 'object' must be a URN string or a list of URN strings.",
        )
        return

    for target_path, target_urn in targets:
        if _URN_PATTERN.match(target_urn) is None:
            _add_error(
                errors,
                "INVALID_URN",
                target_path,
                f"Relationship target {target_urn!r} is not a valid NGSI-LD URN.",
            )
        elif target_urn not in known_ids:
            _add_error(
                errors,
                "DANGLING_RELATIONSHIP",
                target_path,
                f"Relationship target {target_urn!r} does not exist in bundle entities.",
            )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def export_environment_to_ngsi_ld(environment: dict[str, Any]) -> dict[str, Any]:
    """Serialize a DigiRES environment dict into an ETSI GS CIM 009 NGSI-LD v1.8 bundle.

    Converts a DigiRES environment (site metadata, grid import/export limits in kW,
    buildings with optional WGS84 lat/lon and floor area in m², and all 9 canonical
    asset types with physical parameters) into a deterministically ordered JSON-LD
    bundle with `@context` and normalized `entities`.

    Args:
        environment: Canonical DigiRES environment dict containing `id`, `name`,
            `country`, optional `grid_import_limit_kw` (kW), `grid_export_limit_kw`
            (kW, preserving `0.0` for zero-export sites), `latitude`/`longitude`
            (degrees), `buildings` (list of building dicts), and `assets` (list of
            asset dicts, or nested inside each building under `building["assets"]`).

    Returns:
        Dict with keys:
            - `@context`: List of JSON-LD context URIs (Smart Data Models + ETSI v1.8).
            - `entities`: Deterministically ordered list of NGSI-LD entity dicts
              (`EnergyCommunity`/`Site`, then `Building`s sorted by URN, then assets
              sorted by URN).

    Raises:
        ValueError: If required fields are missing, an asset type is unsupported,
            coordinates are invalid/non-finite, IDs collide, or an asset references
            an unknown building.
    """
    if not isinstance(environment, dict):
        raise ValueError("environment must be a dict")

    site_type = str(environment.get("entity_type") or DEFAULT_SITE_ENTITY_TYPE)
    if site_type not in SITE_ENTITY_TYPES:
        raise ValueError(
            f"Unsupported site entity_type {site_type!r}; expected one of {sorted(SITE_ENTITY_TYPES)}"
        )

    env_id = environment.get("id")
    env_urn = _make_urn(site_type, env_id)
    seen_urns: set[str] = {env_urn}

    env_entity: dict[str, Any] = {
        "id": env_urn,
        "type": site_type,
    }
    for digires_key, ngsi_key, unit_code in _ENVIRONMENT_PROPERTY_SPECS:
        val = environment.get(digires_key)
        if val is not None:
            env_entity[ngsi_key] = _make_property(val, unit_code)

    env_lat = environment.get("latitude")
    env_lon = environment.get("longitude")
    if env_lat is not None or env_lon is not None:
        lon_f, lat_f = _validate_coordinates(
            env_lon, env_lat, f"Environment {env_id!r}"
        )
        env_entity["location"] = _make_geo_point(lon_f, lat_f)

    # Collect buildings and any assets nested under buildings.
    raw_buildings = environment.get("buildings") or []
    if not isinstance(raw_buildings, list):
        raise ValueError("environment['buildings'] must be a list")

    building_entities_by_urn: dict[str, dict[str, Any]] = {}
    building_id_to_urn: dict[str, str] = {}
    building_asset_rels: dict[str, dict[str, list[str]]] = {}
    collected_assets: list[dict[str, Any]] = []

    for bldg in raw_buildings:
        if not isinstance(bldg, dict):
            raise ValueError("Each building entry must be a dict")
        bldg_id = bldg.get("id")
        bldg_urn = _make_urn(BUILDING_ENTITY_TYPE, bldg_id)
        if bldg_urn in building_entities_by_urn:
            raise ValueError(f"Duplicate building URN: {bldg_urn}")
        if bldg_urn in seen_urns:
            raise ValueError(f"Duplicate entity URN across collections: {bldg_urn}")
        seen_urns.add(bldg_urn)

        bldg_entity: dict[str, Any] = {
            "id": bldg_urn,
            "type": BUILDING_ENTITY_TYPE,
        }
        for digires_key, ngsi_key, unit_code in _BUILDING_PROPERTY_SPECS:
            val = bldg.get(digires_key)
            if val is None and digires_key == "floor_area_m2":
                val = bldg.get("floor_area")
            if val is not None:
                bldg_entity[ngsi_key] = _make_property(val, unit_code)

        bldg_lat = bldg.get("latitude")
        bldg_lon = bldg.get("longitude")
        if bldg_lat is not None or bldg_lon is not None:
            lon_f, lat_f = _validate_coordinates(
                bldg_lon, bldg_lat, f"Building {bldg_id!r}"
            )
            bldg_entity["location"] = _make_geo_point(lon_f, lat_f)

        bldg_entity["refSite"] = _make_relationship([env_urn])
        building_entities_by_urn[bldg_urn] = bldg_entity
        building_id_to_urn[str(bldg_id)] = bldg_urn
        building_id_to_urn[bldg_urn] = bldg_urn
        building_asset_rels[bldg_urn] = {}

        nested_assets = bldg.get("assets") or []
        if not isinstance(nested_assets, list):
            raise ValueError(f"Building {bldg_id!r} 'assets' must be a list")
        for nested in nested_assets:
            if not isinstance(nested, dict):
                raise ValueError(f"Each asset in building {bldg_id!r} must be a dict")
            asset_copy = dict(nested)
            if asset_copy.get("building_id") is None:
                asset_copy["building_id"] = bldg_id
            collected_assets.append(asset_copy)

    # Also collect top-level assets on environment.
    top_level_assets = environment.get("assets") or []
    if not isinstance(top_level_assets, list):
        raise ValueError("environment['assets'] must be a list")
    for asset in top_level_assets:
        if not isinstance(asset, dict):
            raise ValueError("Each asset entry must be a dict")
        collected_assets.append(asset)

    asset_entities_by_urn: dict[str, dict[str, Any]] = {}
    site_level_asset_urns: list[str] = []

    for asset in collected_assets:
        raw_asset_type = asset.get("asset_type")
        if (
            not isinstance(raw_asset_type, str)
            or raw_asset_type not in ASSET_TYPE_TO_NGSI_TYPE
        ):
            raise ValueError(
                f"Unsupported DigiRES asset_type {raw_asset_type!r}; "
                f"expected one of {sorted(ASSET_TYPE_TO_NGSI_TYPE)}"
            )
        ngsi_asset_type = ASSET_TYPE_TO_NGSI_TYPE[raw_asset_type]
        asset_id = asset.get("id")
        asset_urn = _make_urn(ngsi_asset_type, asset_id)
        if asset_urn in asset_entities_by_urn:
            raise ValueError(f"Duplicate asset URN: {asset_urn}")
        if asset_urn in seen_urns:
            raise ValueError(f"Duplicate entity URN across collections: {asset_urn}")
        seen_urns.add(asset_urn)

        asset_entity: dict[str, Any] = {
            "id": asset_urn,
            "type": ngsi_asset_type,
            "assetType": _make_property(raw_asset_type),
        }

        for digires_key, ngsi_key, unit_code in _ASSET_PROPERTY_SPECS:
            val = asset.get(digires_key)
            if val is None and digires_key == "storage_kwh":
                val = asset.get("capacity_kwh")
            if val is not None:
                asset_entity[ngsi_key] = _make_property(val, unit_code)

        asset_entity["refSite"] = _make_relationship([env_urn])

        raw_bldg_ref = asset.get("building_id")
        if raw_bldg_ref is not None:
            bldg_ref_key = str(raw_bldg_ref)
            if bldg_ref_key not in building_id_to_urn:
                raise ValueError(
                    f"Asset {asset_id!r} references unknown building_id {raw_bldg_ref!r}"
                )
            bldg_urn = building_id_to_urn[bldg_ref_key]
            asset_entity["refBuilding"] = _make_relationship([bldg_urn])
            rel_name = _ASSET_RELATIONSHIP_BY_TYPE.get(
                raw_asset_type, _DEFAULT_BUILDING_ASSET_RELATIONSHIP
            )
            building_asset_rels[bldg_urn].setdefault(rel_name, []).append(asset_urn)
        else:
            site_level_asset_urns.append(asset_urn)

        asset_entities_by_urn[asset_urn] = asset_entity

    # Attach sorted building relationships to site and asset relationships to buildings.
    sorted_building_urns = sorted(building_entities_by_urn.keys())
    if sorted_building_urns:
        env_entity["hasBuilding"] = _make_relationship(sorted_building_urns)
    if site_level_asset_urns:
        env_entity["hasDevice"] = _make_relationship(site_level_asset_urns)

    for bldg_urn in sorted_building_urns:
        bldg_entity = building_entities_by_urn[bldg_urn]
        rels = building_asset_rels[bldg_urn]
        for rel_name in ("hasPhotovoltaicDevice", "hasBattery", "hasDevice"):
            targets = rels.get(rel_name)
            if targets:
                bldg_entity[rel_name] = _make_relationship(targets)

    ordered_entities: list[dict[str, Any]] = [env_entity]
    ordered_entities.extend(
        building_entities_by_urn[urn] for urn in sorted_building_urns
    )
    ordered_entities.extend(
        asset_entities_by_urn[urn] for urn in sorted(asset_entities_by_urn.keys())
    )

    return {
        "@context": list(DEFAULT_NGSI_LD_CONTEXT),
        "entities": ordered_entities,
    }


def validate_ngsi_ld_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Validate an ETSI GS CIM 009 NGSI-LD v1.8 bundle dict.

    Checks:
    - Top-level `@context` presence and URI/mapping validity.
    - `entities` list structure, valid `urn:ngsi-ld:<Type>:<Id>` URN syntax,
      non-empty `type`, and uniqueness of entity `id`s.
    - `Property` attributes have non-null finite `value` and valid `unitCode` if set.
    - `GeoProperty` attributes carry valid WGS84 GeoJSON `Point` coordinates
      `[lon, lat]` within `[-180, 180]` and `[-90, 90]` with finite values.
    - `Relationship` attributes carry valid URN `object`(s) with no dangling
      references outside the bundle's entities.

    Args:
        bundle: Candidate NGSI-LD bundle dict containing `@context` and `entities`.

    Returns:
        Dict with keys:
            - `valid` (bool): True iff `errors` is empty.
            - `errors` (list[dict[str, str]]): List of structured error dicts with
              keys `code`, `path`, and `message`.
    """
    errors: list[dict[str, str]] = []

    if not isinstance(bundle, dict):
        _add_error(
            errors,
            "INVALID_BUNDLE",
            "$",
            "NGSI-LD bundle must be a JSON object (dict).",
        )
        return {"valid": False, "errors": errors}

    _validate_context(bundle, errors)

    entities = bundle.get("entities")
    if not isinstance(entities, list):
        _add_error(
            errors,
            "INVALID_ENTITIES",
            "entities",
            "NGSI-LD bundle must contain an 'entities' list.",
        )
        return {"valid": False, "errors": errors}

    # First pass: collect entity IDs, check URN syntax, types, and duplicates.
    known_ids: set[str] = set()
    valid_entity_indices: list[tuple[int, dict[str, Any]]] = []

    for idx, entity in enumerate(entities):
        entity_path = f"entities[{idx}]"
        if not isinstance(entity, dict):
            _add_error(
                errors,
                "INVALID_ENTITY",
                entity_path,
                "Each entity must be a dict.",
            )
            continue

        entity_id = entity.get("id")
        if not isinstance(entity_id, str) or _URN_PATTERN.match(entity_id) is None:
            _add_error(
                errors,
                "INVALID_URN",
                f"{entity_path}.id",
                f"Entity 'id' must match 'urn:ngsi-ld:<Type>:<Id>', got {entity_id!r}.",
            )
        else:
            if entity_id in known_ids:
                _add_error(
                    errors,
                    "DUPLICATE_ENTITY_ID",
                    f"{entity_path}.id",
                    f"Duplicate entity id {entity_id!r} in bundle.",
                )
            known_ids.add(entity_id)

        entity_type = entity.get("type")
        if not isinstance(entity_type, str) or not entity_type.strip():
            _add_error(
                errors,
                "MISSING_ENTITY_TYPE",
                f"{entity_path}.type",
                "Entity 'type' must be a non-empty string.",
            )

        valid_entity_indices.append((idx, entity))

    # Second pass: validate every attribute on every entity.
    for idx, entity in valid_entity_indices:
        entity_path = f"entities[{idx}]"
        for attr_name in sorted(entity.keys()):
            if attr_name in ("id", "type", "@context"):
                continue
            attr = entity[attr_name]
            attr_path = f"{entity_path}.{attr_name}"
            if not isinstance(attr, dict):
                _add_error(
                    errors,
                    "INVALID_ATTRIBUTE",
                    attr_path,
                    f"Attribute {attr_name!r} must be an NGSI-LD attribute object.",
                )
                continue

            attr_type = attr.get("type")
            if attr_type not in _VALID_ATTRIBUTE_TYPES:
                _add_error(
                    errors,
                    "INVALID_ATTRIBUTE_TYPE",
                    f"{attr_path}.type",
                    f"Attribute type must be one of {sorted(_VALID_ATTRIBUTE_TYPES)}, got {attr_type!r}.",
                )
                continue

            if attr_type == "Property":
                _validate_property(attr, attr_path, errors)
            elif attr_type == "GeoProperty":
                _validate_geo_property(attr, attr_path, errors)
            elif attr_type == "Relationship":
                _validate_relationship(attr, attr_path, known_ids, errors)

    return {"valid": len(errors) == 0, "errors": errors}


def import_ngsi_ld_to_environment(bundle: dict[str, Any]) -> dict[str, Any]:
    """Deserialize a valid ETSI GS CIM 009 NGSI-LD v1.8 bundle back to a DigiRES dict.

    Validates the bundle first via :func:`validate_ngsi_ld_bundle`, then reconstructs
    canonical DigiRES environment metadata (preserving zero values such as
    `grid_export_limit_kw == 0.0`), buildings (with `latitude`, `longitude`,
    `floor_area_m2`), and all 9 asset types with their physical parameters.

    Args:
        bundle: NGSI-LD bundle dict containing `@context` and `entities`.

    Returns:
        Canonical DigiRES environment dict with `id`, `name`, `country`, optional
        metadata/grid limits/coordinates, `buildings` (list of building dicts), and
        `assets` (list of asset dicts).

    Raises:
        ValueError: If the bundle fails validation, lacks a unique
            `EnergyCommunity`/`Site` entity, or contains an unrecognized asset type.
    """
    validation = validate_ngsi_ld_bundle(bundle)
    if not validation["valid"]:
        details = "; ".join(
            f"{err['path']} [{err['code']}]: {err['message']}"
            for err in validation["errors"]
        )
        raise ValueError(f"Invalid NGSI-LD bundle: {details}")

    entities: list[dict[str, Any]] = bundle["entities"]
    site_entities = [e for e in entities if e["type"] in SITE_ENTITY_TYPES]
    if len(site_entities) != 1:
        raise ValueError(
            f"Expected exactly 1 EnergyCommunity/Site entity, found {len(site_entities)}"
        )

    site_entity = site_entities[0]
    env_dict: dict[str, Any] = {
        "id": _decode_local_id(site_entity["id"]),
    }

    for digires_key, ngsi_key, _unit_code in _ENVIRONMENT_PROPERTY_SPECS:
        attr = site_entity.get(ngsi_key)
        if isinstance(attr, dict) and attr.get("type") == "Property":
            val = copy.deepcopy(attr["value"])
            if digires_key in ("grid_import_limit_kw", "grid_export_limit_kw"):
                val = _coerce_finite_float(val, f"{site_entity['id']}.{ngsi_key}")
            env_dict[digires_key] = val

    env_location = _extract_location(site_entity)
    if env_location is not None:
        env_dict["latitude"], env_dict["longitude"] = env_location

    # Buildings sorted deterministically by entity URN.
    building_entities = sorted(
        (e for e in entities if e["type"] == BUILDING_ENTITY_TYPE),
        key=lambda e: str(e["id"]),
    )
    buildings: list[dict[str, Any]] = []
    asset_urn_to_bldg_id: dict[str, int | str] = {}
    for bldg_entity in building_entities:
        bldg_local_id = _decode_local_id(bldg_entity["id"])
        bldg_dict: dict[str, Any] = {
            "id": bldg_local_id,
        }
        for digires_key, ngsi_key, _unit_code in _BUILDING_PROPERTY_SPECS:
            attr = bldg_entity.get(ngsi_key)
            if isinstance(attr, dict) and attr.get("type") == "Property":
                bldg_dict[digires_key] = copy.deepcopy(attr["value"])

        bldg_location = _extract_location(bldg_entity)
        if bldg_location is not None:
            bldg_dict["latitude"], bldg_dict["longitude"] = bldg_location

        for rel_name in ("hasPhotovoltaicDevice", "hasBattery", "hasDevice"):
            rel_attr = bldg_entity.get(rel_name)
            if isinstance(rel_attr, dict) and rel_attr.get("type") == "Relationship":
                for target_urn in _extract_relationship_targets(rel_attr):
                    asset_urn_to_bldg_id[target_urn] = bldg_local_id

        buildings.append(bldg_dict)

    # Assets sorted deterministically by entity URN.
    asset_entities = sorted(
        (
            e
            for e in entities
            if e["type"] not in SITE_ENTITY_TYPES and e["type"] != BUILDING_ENTITY_TYPE
        ),
        key=lambda e: str(e["id"]),
    )
    assets: list[dict[str, Any]] = []
    for asset_entity in asset_entities:
        ngsi_type = str(asset_entity["type"])
        asset_type_attr = asset_entity.get("assetType")
        if (
            isinstance(asset_type_attr, dict)
            and asset_type_attr.get("type") == "Property"
            and isinstance(asset_type_attr.get("value"), str)
        ):
            canonical_type = asset_type_attr["value"]
        elif ngsi_type in NGSI_TYPE_TO_ASSET_TYPE:
            canonical_type = NGSI_TYPE_TO_ASSET_TYPE[ngsi_type]
        else:
            raise ValueError(
                f"Unrecognized NGSI-LD asset entity type {ngsi_type!r} on {asset_entity['id']!r}"
            )

        if canonical_type not in ASSET_TYPE_TO_NGSI_TYPE:
            raise ValueError(
                f"Unsupported DigiRES assetType {canonical_type!r} on {asset_entity['id']!r}"
            )

        asset_dict: dict[str, Any] = {
            "id": _decode_local_id(asset_entity["id"]),
            "asset_type": canonical_type,
        }
        for digires_key, ngsi_key, _unit_code in _ASSET_PROPERTY_SPECS:
            attr = asset_entity.get(ngsi_key)
            if isinstance(attr, dict) and attr.get("type") == "Property":
                asset_dict[digires_key] = copy.deepcopy(attr["value"])

        ref_bldg = asset_entity.get("refBuilding")
        if isinstance(ref_bldg, dict) and ref_bldg.get("type") == "Relationship":
            targets = _extract_relationship_targets(ref_bldg)
            if targets:
                asset_dict["building_id"] = _decode_local_id(targets[0])
        elif asset_entity["id"] in asset_urn_to_bldg_id:
            asset_dict["building_id"] = asset_urn_to_bldg_id[asset_entity["id"]]

        assets.append(asset_dict)

    env_dict["buildings"] = buildings
    env_dict["assets"] = assets
    return env_dict
