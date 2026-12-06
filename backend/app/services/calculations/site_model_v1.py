"""Site model v1: canonical assets, connections, separate view layouts, and v3 migration.

Pure stdlib calculation/domain module (dict in / dict out, zero DB/framework imports).
Defines the single canonical description of a DigiRES site (`SiteModelV1`) strictly
separated from per-view rendering layouts (`ViewLayoutsV1`), plus deterministic SHA-256
fingerprinting and lossless bidirectional conversion for `grid_canvas_state` v3.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Callable
from typing import Any, Literal, TypedDict, TypeGuard, cast

SITE_MODEL_SCHEMA_VERSION: Literal["1.0"] = "1.0"
VIEW_LAYOUTS_SCHEMA_VERSION: Literal["1.0"] = "1.0"
GRID_CANVAS_STATE_V3_LAYOUT_VERSION = 3

FieldValueType = Literal["number", "boolean"]
EnergyCarrier = Literal[
    "electricity",
    "heat",
    "cooling",
    "gas",
    "hydrogen",
    "mobility",
]
AssetTypeV1 = Literal[
    "SOLAR_PV",
    "SOLAR_THERMAL",
    "BATTERY",
    "EV_CHARGER",
    "HEAT_PUMP",
    "THERMAL_STORAGE",
    "BOILER",
    "CHP",
    "P2X",
    "GRID",
    "BUILDING",
    "ELECTRICITY_DEMAND",
    "HEAT_DEMAND",
    "BUS",
]
ConnectionTypeV1 = Literal[
    "ELECTRIC_AC",
    "ELECTRIC_DC",
    "THERMAL_HEAT",
    "THERMAL_COOLING",
    "FUEL_GAS",
    "HYDROGEN",
]
GridCanvasTool = Literal["select", "text", "shape", "arrow"]
CableType = Literal["overhead", "underground", "submarine"]
ViewName = Literal["schematic", "map"]

ASSET_TYPES: tuple[AssetTypeV1, ...] = (
    "SOLAR_PV",
    "SOLAR_THERMAL",
    "BATTERY",
    "EV_CHARGER",
    "HEAT_PUMP",
    "THERMAL_STORAGE",
    "BOILER",
    "CHP",
    "P2X",
    "GRID",
    "BUILDING",
    "ELECTRICITY_DEMAND",
    "HEAT_DEMAND",
    "BUS",
)

CONNECTION_TYPES: tuple[ConnectionTypeV1, ...] = (
    "ELECTRIC_AC",
    "ELECTRIC_DC",
    "THERMAL_HEAT",
    "THERMAL_COOLING",
    "FUEL_GAS",
    "HYDROGEN",
)

VALID_TOOLS: frozenset[str] = frozenset({"select", "text", "shape", "arrow"})
VALID_CABLE_TYPES: frozenset[str] = frozenset({"overhead", "underground", "submarine"})

_FORBIDDEN_SITE_MODEL_KEYS: frozenset[str] = frozenset(
    {
        "nodePositions",
        "buildingNodePositions",
        "nodeSizes",
        "edgeWaypoints",
        "waypoints",
        "annotations",
        "viewport",
        "activeTool",
        "selectedTool",
        "deletedEdgeIds",
        "deletedNodeIds",
        "expandedBuildingId",
        "grid_scale_meters",
        "dismissed_suggestions",
        "preservedV3Fields",
        "preservedEdgeFields",
        "node_positions",
        "building_node_positions",
        "node_sizes",
        "edge_waypoints",
    }
)

_KNOWN_V3_TOP_LEVEL_KEYS: frozenset[str] = frozenset(
    {
        "version",
        "layoutVersion",
        "buildingNodePositions",
        "nodePositions",
        "nodeSizes",
        "customEdges",
        "deletedEdgeIds",
        "deletedNodeIds",
        "expandedBuildingId",
        "selectedTool",
        "annotations",
        "grid_scale_meters",
        "dismissed_suggestions",
        "viewport",
    }
)

_KNOWN_V3_EDGE_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "source",
        "sourceHandle",
        "target",
        "targetHandle",
        "distance_meters",
        "label",
        "cable_type",
        "voltage_level",
        "max_capacity_kw",
        "waypoints",
    }
)

_CARRIER_TO_CONNECTION_TYPE: dict[str, ConnectionTypeV1] = {
    "electricity": "ELECTRIC_AC",
    "electric": "ELECTRIC_AC",
    "electric_ac": "ELECTRIC_AC",
    "ac": "ELECTRIC_AC",
    "electric_dc": "ELECTRIC_DC",
    "dc": "ELECTRIC_DC",
    "heat": "THERMAL_HEAT",
    "thermal": "THERMAL_HEAT",
    "thermal_heat": "THERMAL_HEAT",
    "cooling": "THERMAL_COOLING",
    "thermal_cooling": "THERMAL_COOLING",
    "gas": "FUEL_GAS",
    "fuel_gas": "FUEL_GAS",
    "natural_gas": "FUEL_GAS",
    "hydrogen": "HYDROGEN",
    "h2": "HYDROGEN",
}


class FieldSpec(TypedDict):
    key: str
    value_type: FieldValueType
    unit: str
    min: float | None
    max: float | None
    required: bool


class AssetTypeSpec(TypedDict):
    type: AssetTypeV1
    label: str
    carriers: tuple[EnergyCarrier, ...]
    fields: tuple[FieldSpec, ...]


class ConnectionTypeSpec(TypedDict):
    type: ConnectionTypeV1
    label: str
    carrier: EnergyCarrier
    fields: tuple[FieldSpec, ...]


class ValidationIssue(TypedDict):
    path: str
    code: str
    message: str
    severity: Literal["error", "warning"]


class ValidationResult(TypedDict):
    valid: bool
    errors: list[ValidationIssue]
    warnings: list[ValidationIssue]


def _num_field(
    key: str,
    unit: str,
    min_val: float,
    max_val: float,
    *,
    required: bool = False,
) -> FieldSpec:
    return {
        "key": key,
        "value_type": "number",
        "unit": unit,
        "min": min_val,
        "max": max_val,
        "required": required,
    }


def _bool_field(key: str, *, required: bool = False) -> FieldSpec:
    return {
        "key": key,
        "value_type": "boolean",
        "unit": "bool",
        "min": None,
        "max": None,
        "required": required,
    }


ASSET_TYPE_SPECS: dict[AssetTypeV1, AssetTypeSpec] = {
    "SOLAR_PV": {
        "type": "SOLAR_PV",
        "label": "Solar PV",
        "carriers": ("electricity",),
        "fields": (
            _num_field("capacity_kwp", "kWp", 0.0, 100_000.0, required=True),
            _num_field("tilt_deg", "deg", 0.0, 90.0),
            _num_field("azimuth_deg", "deg", 0.0, 360.0),
            _num_field("inverter_efficiency_pct", "%", 50.0, 100.0),
        ),
    },
    "SOLAR_THERMAL": {
        "type": "SOLAR_THERMAL",
        "label": "Solar Thermal",
        "carriers": ("heat",),
        "fields": (
            _num_field("capacity_kw_th", "kW_th", 0.0, 50_000.0, required=True),
            _num_field("collector_area_m2", "m2", 0.0, 100_000.0),
            _num_field("efficiency_pct", "%", 10.0, 100.0),
        ),
    },
    "BATTERY": {
        "type": "BATTERY",
        "label": "Battery Storage (BESS)",
        "carriers": ("electricity",),
        "fields": (
            _num_field("power_kw", "kW", 0.0, 100_000.0, required=True),
            _num_field("storage_kwh", "kWh", 0.0, 1_000_000.0, required=True),
            _num_field("round_trip_efficiency_pct", "%", 50.0, 100.0),
            _num_field("soc_min_pct", "%", 0.0, 100.0),
            _num_field("soc_max_pct", "%", 0.0, 100.0),
            _num_field("initial_soc_pct", "%", 0.0, 100.0),
        ),
    },
    "EV_CHARGER": {
        "type": "EV_CHARGER",
        "label": "EV Charger",
        "carriers": ("electricity", "mobility"),
        "fields": (
            _num_field("max_power_kw", "kW", 0.0, 5_000.0, required=True),
            _num_field("connector_count", "count", 1.0, 500.0, required=True),
            _num_field("efficiency_pct", "%", 50.0, 100.0),
            _bool_field("v2g_enabled"),
        ),
    },
    "HEAT_PUMP": {
        "type": "HEAT_PUMP",
        "label": "Heat Pump",
        "carriers": ("electricity", "heat", "cooling"),
        "fields": (
            _num_field("thermal_capacity_kw", "kW_th", 0.0, 50_000.0, required=True),
            _num_field("cop_nominal", "COP", 1.0, 8.0, required=True),
            _num_field("electric_capacity_kw", "kW", 0.0, 25_000.0),
        ),
    },
    "THERMAL_STORAGE": {
        "type": "THERMAL_STORAGE",
        "label": "Thermal Energy Storage",
        "carriers": ("heat",),
        "fields": (
            _num_field("storage_kwh_th", "kWh_th", 0.0, 500_000.0, required=True),
            _num_field("max_power_kw_th", "kW_th", 0.0, 50_000.0, required=True),
            _num_field("standby_loss_pct_per_day", "%/day", 0.0, 50.0),
            _num_field("temp_min_c", "degC", 0.0, 100.0),
            _num_field("temp_max_c", "degC", 20.0, 120.0),
        ),
    },
    "BOILER": {
        "type": "BOILER",
        "label": "Boiler",
        "carriers": ("gas", "heat"),
        "fields": (
            _num_field("thermal_capacity_kw", "kW_th", 0.0, 50_000.0, required=True),
            _num_field("efficiency_pct", "%", 50.0, 105.0, required=True),
        ),
    },
    "CHP": {
        "type": "CHP",
        "label": "Combined Heat and Power (CHP)",
        "carriers": ("gas", "electricity", "heat"),
        "fields": (
            _num_field("electric_capacity_kw", "kW", 0.0, 50_000.0, required=True),
            _num_field("thermal_capacity_kw", "kW_th", 0.0, 100_000.0, required=True),
            _num_field("electric_efficiency_pct", "%", 15.0, 65.0),
            _num_field("thermal_efficiency_pct", "%", 20.0, 80.0),
        ),
    },
    "P2X": {
        "type": "P2X",
        "label": "Power-to-X (Electrolyzer / P2G)",
        "carriers": ("electricity", "hydrogen", "heat"),
        "fields": (
            _num_field("electric_input_kw", "kW", 0.0, 100_000.0, required=True),
            _num_field("conversion_efficiency_pct", "%", 30.0, 95.0, required=True),
            _num_field("storage_kwh", "kWh", 0.0, 1_000_000.0),
        ),
    },
    "GRID": {
        "type": "GRID",
        "label": "Grid Connection Point",
        "carriers": ("electricity",),
        "fields": (
            _num_field("import_limit_kw", "kW", 0.0, 500_000.0, required=True),
            _num_field("export_limit_kw", "kW", 0.0, 500_000.0, required=True),
            _num_field("voltage_kv", "kV", 0.23, 400.0),
        ),
    },
    "BUILDING": {
        "type": "BUILDING",
        "label": "Building",
        "carriers": ("electricity", "heat", "cooling"),
        "fields": (
            _num_field("floor_area_m2", "m2", 1.0, 1_000_000.0, required=True),
            _num_field("height_m", "m", 1.0, 300.0),
            _num_field("peak_electric_demand_kw", "kW", 0.0, 50_000.0),
            _num_field("peak_heat_demand_kw", "kW_th", 0.0, 50_000.0),
        ),
    },
    "ELECTRICITY_DEMAND": {
        "type": "ELECTRICITY_DEMAND",
        "label": "Electricity Demand",
        "carriers": ("electricity",),
        "fields": (
            _num_field(
                "annual_demand_kwh", "kWh/yr", 0.0, 100_000_000.0, required=True
            ),
            _num_field("peak_demand_kw", "kW", 0.0, 50_000.0),
        ),
    },
    "HEAT_DEMAND": {
        "type": "HEAT_DEMAND",
        "label": "Heat Demand",
        "carriers": ("heat",),
        "fields": (
            _num_field(
                "annual_demand_kwh_th", "kWh_th/yr", 0.0, 100_000_000.0, required=True
            ),
            _num_field("peak_demand_kw_th", "kW_th", 0.0, 50_000.0),
            _num_field("supply_temp_c", "degC", 20.0, 120.0),
        ),
    },
    "BUS": {
        "type": "BUS",
        "label": "Energy Bus / Busbar",
        "carriers": ("electricity",),
        "fields": (
            _num_field("rated_power_kw", "kW", 0.0, 500_000.0, required=True),
            _num_field("voltage_kv", "kV", 0.23, 400.0),
        ),
    },
}


def _connection_fields(
    *,
    max_capacity_kw: float,
    max_length_m: float,
    voltage_range_kv: tuple[float, float] | None = None,
) -> tuple[FieldSpec, ...]:
    fields: list[FieldSpec] = [
        _num_field("rated_capacity_kw", "kW", 0.0, max_capacity_kw, required=True),
        _num_field("length_m", "m", 0.0, max_length_m),
        _num_field("loss_pct", "%", 0.0, 100.0),
        _bool_field("bidirectional"),
    ]
    if voltage_range_kv is not None:
        fields.append(
            _num_field("voltage_kv", "kV", voltage_range_kv[0], voltage_range_kv[1])
        )
    return tuple(fields)


CONNECTION_TYPE_SPECS: dict[ConnectionTypeV1, ConnectionTypeSpec] = {
    "ELECTRIC_AC": {
        "type": "ELECTRIC_AC",
        "label": "AC Electrical Feeder / Cable",
        "carrier": "electricity",
        "fields": _connection_fields(
            max_capacity_kw=500_000.0,
            max_length_m=100_000.0,
            voltage_range_kv=(0.23, 400.0),
        ),
    },
    "ELECTRIC_DC": {
        "type": "ELECTRIC_DC",
        "label": "DC Electrical Link",
        "carrier": "electricity",
        "fields": _connection_fields(
            max_capacity_kw=500_000.0,
            max_length_m=100_000.0,
            voltage_range_kv=(0.012, 100.0),
        ),
    },
    "THERMAL_HEAT": {
        "type": "THERMAL_HEAT",
        "label": "Thermal Heating Pipe",
        "carrier": "heat",
        "fields": _connection_fields(
            max_capacity_kw=200_000.0,
            max_length_m=50_000.0,
        ),
    },
    "THERMAL_COOLING": {
        "type": "THERMAL_COOLING",
        "label": "Thermal Cooling Pipe",
        "carrier": "cooling",
        "fields": _connection_fields(
            max_capacity_kw=200_000.0,
            max_length_m=50_000.0,
        ),
    },
    "FUEL_GAS": {
        "type": "FUEL_GAS",
        "label": "Gas Pipeline",
        "carrier": "gas",
        "fields": _connection_fields(
            max_capacity_kw=500_000.0,
            max_length_m=100_000.0,
        ),
    },
    "HYDROGEN": {
        "type": "HYDROGEN",
        "label": "Hydrogen Pipeline",
        "carrier": "hydrogen",
        "fields": _connection_fields(
            max_capacity_kw=500_000.0,
            max_length_m=100_000.0,
        ),
    },
}


def _is_finite_number(value: Any) -> TypeGuard[int | float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _require_finite_number(value: Any, label: str) -> float:
    if not _is_finite_number(value):
        raise ValueError(f"{label} must be a finite number, got {value!r}")
    num = float(value)
    return 0.0 if num == 0.0 else num


def _require_non_negative_number(value: Any, label: str) -> float:
    num = _require_finite_number(value, label)
    if num < 0.0:
        raise ValueError(f"{label} must be >= 0, got {num}")
    return num


def _require_positive_number(value: Any, label: str) -> float:
    num = _require_finite_number(value, label)
    if num <= 0.0:
        raise ValueError(f"{label} must be > 0, got {num}")
    return num


def _validate_point_2d(value: Any, label: str) -> dict[str, float]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object with x and y coordinates")
    x = _require_finite_number(value.get("x"), f"{label}.x")
    y = _require_finite_number(value.get("y"), f"{label}.y")
    return {"x": x, "y": y}


def _validate_node_size_2d(value: Any, label: str) -> dict[str, float]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object with width")
    width = _require_positive_number(value.get("width"), f"{label}.width")
    result: dict[str, float] = {"width": width}
    if "height" in value and value["height"] is not None:
        result["height"] = _require_positive_number(value["height"], f"{label}.height")
    return result


def _validate_geo_point(value: Any, label: str) -> dict[str, float]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object with lat and lon")
    lat = _require_finite_number(value.get("lat"), f"{label}.lat")
    lon = _require_finite_number(value.get("lon"), f"{label}.lon")
    if not (-90.0 <= lat <= 90.0):
        raise ValueError(f"{label}.lat must be in [-90, 90], got {lat}")
    if not (-180.0 <= lon <= 180.0):
        raise ValueError(f"{label}.lon must be in [-180, 180], got {lon}")
    return {"lat": lat, "lon": lon}


def _validate_annotation(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    ann_id = value.get("id")
    ann_type = value.get("type")
    if not isinstance(ann_id, str) or not ann_id:
        raise ValueError(f"{label}.id must be a non-empty string")
    if ann_type == "text":
        text = value.get("text")
        if not isinstance(text, str):
            raise ValueError(f"{label}.text must be a string")
        return {
            "id": ann_id,
            "type": "text",
            "position": _validate_point_2d(value.get("position"), f"{label}.position"),
            "text": text,
        }
    if ann_type == "highlight":
        size_raw = value.get("size")
        if not isinstance(size_raw, dict):
            raise ValueError(f"{label}.size must be an object")
        size = {
            "width": _require_positive_number(
                size_raw.get("width"), f"{label}.size.width"
            ),
            "height": _require_positive_number(
                size_raw.get("height"), f"{label}.size.height"
            ),
        }
        result: dict[str, Any] = {
            "id": ann_id,
            "type": "highlight",
            "position": _validate_point_2d(value.get("position"), f"{label}.position"),
            "size": size,
        }
        if "label" in value and value["label"] is not None:
            if not isinstance(value["label"], str):
                raise ValueError(f"{label}.label must be a string")
            result["label"] = value["label"]
        return result
    if ann_type == "arrow":
        source = value.get("source")
        target = value.get("target")
        if not isinstance(source, str) or not source:
            raise ValueError(f"{label}.source must be a non-empty string")
        if not isinstance(target, str) or not target:
            raise ValueError(f"{label}.target must be a non-empty string")
        arrow_result: dict[str, Any] = {
            "id": ann_id,
            "type": "arrow",
            "source": source,
            "target": target,
        }
        if "label" in value and value["label"] is not None:
            if not isinstance(value["label"], str):
                raise ValueError(f"{label}.label must be a string")
            arrow_result["label"] = value["label"]
        return arrow_result
    raise ValueError(f"{label}.type unsupported: {ann_type!r}")


def _validate_schematic_viewport(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    zoom = _require_positive_number(value.get("zoom"), f"{label}.zoom")
    center = _validate_point_2d(value.get("center"), f"{label}.center")
    return {"zoom": zoom, "center": center}


def _validate_schematic_layout(layout: dict[str, Any]) -> dict[str, Any]:
    raw_node_positions = (
        {} if layout.get("nodePositions") is None else layout["nodePositions"]
    )
    raw_building_positions = (
        {}
        if layout.get("buildingNodePositions") is None
        else layout["buildingNodePositions"]
    )
    raw_node_sizes = {} if layout.get("nodeSizes") is None else layout["nodeSizes"]
    raw_edge_waypoints = (
        {} if layout.get("edgeWaypoints") is None else layout["edgeWaypoints"]
    )
    raw_annotations = [] if layout.get("annotations") is None else layout["annotations"]
    active_tool = "select" if layout.get("activeTool") is None else layout["activeTool"]
    if active_tool not in VALID_TOOLS:
        raise ValueError(f"schematic.activeTool invalid: {active_tool!r}")

    if not isinstance(raw_node_positions, dict):
        raise ValueError("schematic.nodePositions must be a dict")
    if not isinstance(raw_building_positions, dict):
        raise ValueError("schematic.buildingNodePositions must be a dict")
    if not isinstance(raw_node_sizes, dict):
        raise ValueError("schematic.nodeSizes must be a dict")
    if not isinstance(raw_edge_waypoints, dict):
        raise ValueError("schematic.edgeWaypoints must be a dict")
    if not isinstance(raw_annotations, list):
        raise ValueError("schematic.annotations must be a list")

    node_positions = {
        str(node_id): _validate_point_2d(pos, f"schematic.nodePositions[{node_id}]")
        for node_id, pos in raw_node_positions.items()
    }
    building_node_positions = {
        str(b_id): _validate_point_2d(pos, f"schematic.buildingNodePositions[{b_id}]")
        for b_id, pos in raw_building_positions.items()
    }
    node_sizes = {
        str(node_id): _validate_node_size_2d(size, f"schematic.nodeSizes[{node_id}]")
        for node_id, size in raw_node_sizes.items()
    }
    edge_waypoints: dict[str, list[dict[str, float]]] = {}
    for edge_id, pts in raw_edge_waypoints.items():
        if not isinstance(pts, list):
            raise ValueError(f"schematic.edgeWaypoints[{edge_id}] must be a list")
        edge_waypoints[str(edge_id)] = [
            _validate_point_2d(pt, f"schematic.edgeWaypoints[{edge_id}][{idx}]")
            for idx, pt in enumerate(pts)
        ]

    annotations = [
        _validate_annotation(item, f"schematic.annotations[{idx}]")
        for idx, item in enumerate(raw_annotations)
    ]

    deleted_edge_ids = (
        [] if layout.get("deletedEdgeIds") is None else layout["deletedEdgeIds"]
    )
    deleted_node_ids = (
        [] if layout.get("deletedNodeIds") is None else layout["deletedNodeIds"]
    )
    if not isinstance(deleted_edge_ids, list) or not all(
        isinstance(item, str) for item in deleted_edge_ids
    ):
        raise ValueError("schematic.deletedEdgeIds must be a list of strings")
    if not isinstance(deleted_node_ids, list) or not all(
        isinstance(item, str) for item in deleted_node_ids
    ):
        raise ValueError("schematic.deletedNodeIds must be a list of strings")

    expanded_building_id = layout.get("expandedBuildingId", None)
    if expanded_building_id is not None and (
        not isinstance(expanded_building_id, int)
        or isinstance(expanded_building_id, bool)
    ):
        raise ValueError("schematic.expandedBuildingId must be an int or None")

    validated: dict[str, Any] = {
        "nodePositions": node_positions,
        "buildingNodePositions": building_node_positions,
        "nodeSizes": node_sizes,
        "edgeWaypoints": edge_waypoints,
        "annotations": annotations,
        "activeTool": active_tool,
        "deletedEdgeIds": list(deleted_edge_ids),
        "deletedNodeIds": list(deleted_node_ids),
        "expandedBuildingId": expanded_building_id,
    }

    if "viewport" in layout and layout["viewport"] is not None:
        validated["viewport"] = _validate_schematic_viewport(
            layout["viewport"], "schematic.viewport"
        )
    if "gridScaleMeters" in layout and layout["gridScaleMeters"] is not None:
        validated["gridScaleMeters"] = _require_positive_number(
            layout["gridScaleMeters"], "schematic.gridScaleMeters"
        )
    if "dismissedSuggestions" in layout and layout["dismissedSuggestions"] is not None:
        dismissed = layout["dismissedSuggestions"]
        if not isinstance(dismissed, list) or not all(
            isinstance(item, str) for item in dismissed
        ):
            raise ValueError("schematic.dismissedSuggestions must be a list of strings")
        validated["dismissedSuggestions"] = list(dismissed)
    if "sourceVersion" in layout and layout["sourceVersion"] is not None:
        src_ver = layout["sourceVersion"]
        if src_ver not in (1, 2) or isinstance(src_ver, bool):
            raise ValueError("schematic.sourceVersion must be 1 or 2")
        validated["sourceVersion"] = src_ver
    if "sourceLayoutVersion" in layout and layout["sourceLayoutVersion"] is not None:
        src_lv = layout["sourceLayoutVersion"]
        if not isinstance(src_lv, int) or isinstance(src_lv, bool):
            raise ValueError("schematic.sourceLayoutVersion must be an int")
        validated["sourceLayoutVersion"] = src_lv
    if "preservedEdgeFields" in layout and layout["preservedEdgeFields"] is not None:
        if not isinstance(layout["preservedEdgeFields"], dict):
            raise ValueError("schematic.preservedEdgeFields must be a dict")
        validated["preservedEdgeFields"] = copy.deepcopy(layout["preservedEdgeFields"])
    if "preservedV3Fields" in layout and layout["preservedV3Fields"] is not None:
        if not isinstance(layout["preservedV3Fields"], dict):
            raise ValueError("schematic.preservedV3Fields must be a dict")
        validated["preservedV3Fields"] = copy.deepcopy(layout["preservedV3Fields"])

    return validated


def _validate_map_layout(layout: dict[str, Any]) -> dict[str, Any]:
    raw_coords = (
        {} if layout.get("nodeCoordinates") is None else layout["nodeCoordinates"]
    )
    if not isinstance(raw_coords, dict):
        raise ValueError("map.nodeCoordinates must be a dict")
    node_coordinates = {
        str(node_id): _validate_geo_point(coord, f"map.nodeCoordinates[{node_id}]")
        for node_id, coord in raw_coords.items()
    }
    validated: dict[str, Any] = {"nodeCoordinates": node_coordinates}
    if "edgeRoutes" in layout and layout["edgeRoutes"] is not None:
        raw_routes = layout["edgeRoutes"]
        if not isinstance(raw_routes, dict):
            raise ValueError("map.edgeRoutes must be a dict")
        edge_routes: dict[str, list[dict[str, float]]] = {}
        for edge_id, route in raw_routes.items():
            if not isinstance(route, list):
                raise ValueError(f"map.edgeRoutes[{edge_id}] must be a list")
            edge_routes[str(edge_id)] = [
                _validate_geo_point(pt, f"map.edgeRoutes[{edge_id}][{idx}]")
                for idx, pt in enumerate(route)
            ]
        validated["edgeRoutes"] = edge_routes
    if "viewport" in layout and layout["viewport"] is not None:
        vp = layout["viewport"]
        if not isinstance(vp, dict):
            raise ValueError("map.viewport must be a dict")
        vp_out: dict[str, Any] = {
            "zoom": _require_non_negative_number(vp.get("zoom"), "map.viewport.zoom"),
            "center": _validate_geo_point(vp.get("center"), "map.viewport.center"),
        }
        if "pitch" in vp and vp["pitch"] is not None:
            vp_out["pitch"] = _require_finite_number(vp["pitch"], "map.viewport.pitch")
        if "bearing" in vp and vp["bearing"] is not None:
            vp_out["bearing"] = _require_finite_number(
                vp["bearing"], "map.viewport.bearing"
            )
        validated["viewport"] = vp_out
    return validated


def _format_jcs_float(value: float) -> str:
    """Format a finite IEEE-754 float per RFC 8785 / ECMAScript Number::toString."""
    if not math.isfinite(value):
        raise ValueError(f"Cannot canonicalize non-finite float: {value!r}")
    if value == 0.0:
        return "0"

    sign = "-" if value < 0.0 else ""
    text = repr(abs(value))
    if "e" in text or "E" in text:
        mantissa, exp_str = text.lower().split("e", 1)
        base_exp = int(exp_str)
    else:
        mantissa = text
        base_exp = 0

    if "." in mantissa:
        int_part, frac_part = mantissa.split(".", 1)
        raw_digits = int_part + frac_part
        dec_pos = len(int_part) + base_exp
    else:
        raw_digits = mantissa
        dec_pos = len(raw_digits) + base_exp

    stripped_left = raw_digits.lstrip("0")
    n = dec_pos - (len(raw_digits) - len(stripped_left))
    digits = stripped_left.rstrip("0")
    k = len(digits)

    if k <= n <= 21:
        body = digits + ("0" * (n - k))
    elif 0 < n <= 21:
        body = f"{digits[:n]}.{digits[n:]}"
    elif -6 < n <= 0:
        body = f"0.{'0' * (-n)}{digits}"
    else:
        exp = n - 1
        exp_sign = "+" if exp >= 0 else "-"
        if k == 1:
            body = f"{digits}e{exp_sign}{abs(exp)}"
        else:
            body = f"{digits[0]}.{digits[1:]}e{exp_sign}{abs(exp)}"

    return f"{sign}{body}"


def _canonical_json_value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, int):
        if abs(value) >= 10**21:
            return _format_jcs_float(float(value))
        return str(value)
    if isinstance(value, float):
        return _format_jcs_float(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_canonical_json_value(item) for item in value) + "]"
    if isinstance(value, dict):
        items = sorted(
            ((str(key), val) for key, val in value.items()),
            key=lambda kv: kv[0].encode("utf-16-be"),
        )
        return (
            "{"
            + ",".join(
                f"{json.dumps(key, ensure_ascii=False)}:{_canonical_json_value(val)}"
                for key, val in items
            )
            + "}"
        )
    raise TypeError(
        f"Unsupported value type for canonical JSON: {type(value).__name__}"
    )


def canonical_json(value: Any) -> str:
    """Serialize any JSON-compatible structure into RFC 8785 (JCS) canonical JSON."""
    return _canonical_json_value(value)


def compute_site_model_fingerprint(model: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest over canonical SiteModelV1 JSON."""
    payload = canonical_json(model).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def create_site_model(
    *,
    site_id: str,
    name: str,
    country: str,
    grid_import_limit_kw: float,
    grid_export_limit_kw: float,
    assets: list[dict[str, Any]] | None = None,
    connections: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Construct a validated, layout-free SiteModelV1 dictionary."""
    if not isinstance(site_id, str) or not site_id.strip():
        raise ValueError("site_id must be a non-empty string")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    if not isinstance(country, str) or not country.strip():
        raise ValueError("country must be a non-empty string")

    import_limit = _require_non_negative_number(
        grid_import_limit_kw, "grid_import_limit_kw"
    )
    export_limit = _require_non_negative_number(
        grid_export_limit_kw, "grid_export_limit_kw"
    )

    return {
        "schema_version": SITE_MODEL_SCHEMA_VERSION,
        "site_id": site_id,
        "name": name,
        "country": country,
        "grid_import_limit_kw": import_limit,
        "grid_export_limit_kw": export_limit,
        "assets": copy.deepcopy(assets) if assets is not None else [],
        "connections": copy.deepcopy(connections) if connections is not None else [],
    }


def create_view_layouts(
    *,
    schematic: dict[str, Any] | None = None,
    map_view: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a validated ViewLayoutsV1 dictionary."""
    views: dict[str, Any] = {}
    if schematic is not None:
        views["schematic"] = _validate_schematic_layout(schematic)
    if map_view is not None:
        views["map"] = _validate_map_layout(map_view)
    return {
        "schema_version": VIEW_LAYOUTS_SCHEMA_VERSION,
        "views": views,
    }


def _scan_forbidden_layout_keys(
    node: Any, path: str, issues: list[ValidationIssue]
) -> None:
    if isinstance(node, dict):
        for key, val in node.items():
            key_str = str(key)
            child_path = f"{path}.{key_str}" if path else key_str
            if key_str in _FORBIDDEN_SITE_MODEL_KEYS:
                issues.append(
                    {
                        "path": child_path,
                        "code": "FORBIDDEN_LAYOUT_FIELD",
                        "message": f"Layout key {key_str!r} must not appear in SiteModelV1",
                        "severity": "error",
                    }
                )
            _scan_forbidden_layout_keys(val, child_path, issues)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _scan_forbidden_layout_keys(item, f"{path}[{idx}]", issues)


def _validate_params_against_specs(
    params: Any,
    specs: tuple[FieldSpec, ...],
    path: str,
    errors: list[ValidationIssue],
    warnings: list[ValidationIssue],
    *,
    require_required_fields: bool,
) -> None:
    if not isinstance(params, dict):
        errors.append(
            {
                "path": path,
                "code": "INVALID_PARAMS",
                "message": "params must be a dictionary",
                "severity": "error",
            }
        )
        return

    for spec in specs:
        key = spec["key"]
        field_path = f"{path}.{key}"
        if key not in params or params[key] is None:
            if spec["required"]:
                target = errors if require_required_fields else warnings
                target.append(
                    {
                        "path": field_path,
                        "code": "MISSING_REQUIRED_FIELD",
                        "message": f"Missing required field {key!r} ({spec['unit']})",
                        "severity": "error" if require_required_fields else "warning",
                    }
                )
            continue

        val = params[key]
        if spec["value_type"] == "boolean":
            if not isinstance(val, bool):
                errors.append(
                    {
                        "path": field_path,
                        "code": "INVALID_FIELD_TYPE",
                        "message": f"Field {key!r} must be a boolean",
                        "severity": "error",
                    }
                )
        else:
            if not _is_finite_number(val):
                errors.append(
                    {
                        "path": field_path,
                        "code": "NON_FINITE_NUMBER",
                        "message": f"Field {key!r} ({spec['unit']}) must be a finite number",
                        "severity": "error",
                    }
                )
                continue
            num = float(val)
            min_val = spec["min"]
            max_val = spec["max"]
            if min_val is not None and num < min_val:
                errors.append(
                    {
                        "path": field_path,
                        "code": "BELOW_MIN",
                        "message": f"Field {key!r} ({num} {spec['unit']}) is below minimum {min_val}",
                        "severity": "error",
                    }
                )
            if max_val is not None and num > max_val:
                errors.append(
                    {
                        "path": field_path,
                        "code": "ABOVE_MAX",
                        "message": f"Field {key!r} ({num} {spec['unit']}) exceeds maximum {max_val}",
                        "severity": "error",
                    }
                )


def validate_site_model(
    model: dict[str, Any],
    *,
    require_connection_capacity: bool = True,
) -> ValidationResult:
    """Validate SiteModelV1 schema, asset/connection specs, and layout separation."""
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []

    if model.get("schema_version") != SITE_MODEL_SCHEMA_VERSION:
        errors.append(
            {
                "path": "schema_version",
                "code": "INVALID_SCHEMA_VERSION",
                "message": f"Expected schema_version {SITE_MODEL_SCHEMA_VERSION!r}",
                "severity": "error",
            }
        )

    for str_field in ("site_id", "name", "country"):
        val = model.get(str_field)
        if not isinstance(val, str) or not val.strip():
            errors.append(
                {
                    "path": str_field,
                    "code": "MISSING_STRING",
                    "message": f"{str_field} must be a non-empty string",
                    "severity": "error",
                }
            )

    for limit_field in ("grid_import_limit_kw", "grid_export_limit_kw"):
        val = model.get(limit_field)
        if not _is_finite_number(val) or float(val) < 0.0:
            errors.append(
                {
                    "path": limit_field,
                    "code": "INVALID_GRID_LIMIT",
                    "message": f"{limit_field} must be a finite number >= 0 kW",
                    "severity": "error",
                }
            )

    _scan_forbidden_layout_keys(model, "", errors)

    seen_asset_ids: set[str] = set()
    assets = model.get("assets")
    if not isinstance(assets, list):
        errors.append(
            {
                "path": "assets",
                "code": "INVALID_ASSETS",
                "message": "assets must be a list",
                "severity": "error",
            }
        )
    else:
        for idx, asset in enumerate(assets):
            prefix = f"assets[{idx}]"
            if not isinstance(asset, dict):
                errors.append(
                    {
                        "path": prefix,
                        "code": "INVALID_ASSET",
                        "message": "asset entry must be a dict",
                        "severity": "error",
                    }
                )
                continue
            asset_id = asset.get("id")
            if not isinstance(asset_id, str) or not asset_id.strip():
                errors.append(
                    {
                        "path": f"{prefix}.id",
                        "code": "INVALID_ASSET_ID",
                        "message": "asset id must be a non-empty string",
                        "severity": "error",
                    }
                )
            elif asset_id in seen_asset_ids:
                errors.append(
                    {
                        "path": f"{prefix}.id",
                        "code": "DUPLICATE_ASSET_ID",
                        "message": f"Duplicate asset id {asset_id!r}",
                        "severity": "error",
                    }
                )
            else:
                seen_asset_ids.add(asset_id)

            asset_type = asset.get("asset_type")
            if asset_type not in ASSET_TYPE_SPECS:
                errors.append(
                    {
                        "path": f"{prefix}.asset_type",
                        "code": "UNKNOWN_ASSET_TYPE",
                        "message": f"Unknown asset_type {asset_type!r}",
                        "severity": "error",
                    }
                )
            else:
                spec = ASSET_TYPE_SPECS[cast(AssetTypeV1, asset_type)]
                _validate_params_against_specs(
                    asset.get("params", {}),
                    spec["fields"],
                    f"{prefix}.params",
                    errors,
                    warnings,
                    require_required_fields=True,
                )

    seen_conn_ids: set[str] = set()
    connections = model.get("connections")
    if not isinstance(connections, list):
        errors.append(
            {
                "path": "connections",
                "code": "INVALID_CONNECTIONS",
                "message": "connections must be a list",
                "severity": "error",
            }
        )
    else:
        for idx, conn in enumerate(connections):
            prefix = f"connections[{idx}]"
            if not isinstance(conn, dict):
                errors.append(
                    {
                        "path": prefix,
                        "code": "INVALID_CONNECTION",
                        "message": "connection entry must be a dict",
                        "severity": "error",
                    }
                )
                continue
            conn_id = conn.get("id")
            if not isinstance(conn_id, str) or not conn_id.strip():
                errors.append(
                    {
                        "path": f"{prefix}.id",
                        "code": "INVALID_CONNECTION_ID",
                        "message": "connection id must be a non-empty string",
                        "severity": "error",
                    }
                )
            elif conn_id in seen_conn_ids:
                errors.append(
                    {
                        "path": f"{prefix}.id",
                        "code": "DUPLICATE_CONNECTION_ID",
                        "message": f"Duplicate connection id {conn_id!r}",
                        "severity": "error",
                    }
                )
            else:
                seen_conn_ids.add(conn_id)

            for endpoint in ("source_id", "target_id"):
                ep_val = conn.get(endpoint)
                if not isinstance(ep_val, str) or not ep_val.strip():
                    errors.append(
                        {
                            "path": f"{prefix}.{endpoint}",
                            "code": "INVALID_ENDPOINT",
                            "message": f"{endpoint} must be a non-empty string",
                            "severity": "error",
                        }
                    )

            conn_type = conn.get("connection_type")
            if conn_type not in CONNECTION_TYPE_SPECS:
                errors.append(
                    {
                        "path": f"{prefix}.connection_type",
                        "code": "UNKNOWN_CONNECTION_TYPE",
                        "message": f"Unknown connection_type {conn_type!r}",
                        "severity": "error",
                    }
                )
            else:
                conn_spec = CONNECTION_TYPE_SPECS[cast(ConnectionTypeV1, conn_type)]
                _validate_params_against_specs(
                    conn.get("params", {}),
                    conn_spec["fields"],
                    f"{prefix}.params",
                    errors,
                    warnings,
                    require_required_fields=require_connection_capacity,
                )

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def validate_view_layouts(layouts: dict[str, Any]) -> dict[str, Any]:
    """Validate and return a clean deep copy of ViewLayoutsV1."""
    if layouts.get("schema_version") != VIEW_LAYOUTS_SCHEMA_VERSION:
        raise ValueError(
            f"Expected view layouts schema_version {VIEW_LAYOUTS_SCHEMA_VERSION!r}"
        )
    views = layouts.get("views")
    if not isinstance(views, dict):
        raise ValueError("layouts.views must be a dict")
    validated_views: dict[str, Any] = {}
    if "schematic" in views and views["schematic"] is not None:
        if not isinstance(views["schematic"], dict):
            raise ValueError("layouts.views.schematic must be a dict")
        validated_views["schematic"] = _validate_schematic_layout(views["schematic"])
    if "map" in views and views["map"] is not None:
        if not isinstance(views["map"], dict):
            raise ValueError("layouts.views.map must be a dict")
        validated_views["map"] = _validate_map_layout(views["map"])
    return {
        "schema_version": VIEW_LAYOUTS_SCHEMA_VERSION,
        "views": validated_views,
    }


def update_view_layout(
    document: dict[str, Any],
    view_name: ViewName,
    updater: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """Return a new document with only the chosen view layout updated.

    Guarantees `site_model` is copied untouched and retains the exact same
    SHA-256 fingerprint before and after any layout change.
    """
    if view_name not in ("schematic", "map"):
        raise ValueError(f"Unsupported view_name: {view_name!r}")

    site_model = copy.deepcopy(document["site_model"])
    layouts = validate_view_layouts(document["layouts"])

    current_view: dict[str, Any]
    if view_name in layouts["views"]:
        current_view = copy.deepcopy(layouts["views"][view_name])
    elif view_name == "schematic":
        current_view = {
            "nodePositions": {},
            "buildingNodePositions": {},
            "nodeSizes": {},
            "edgeWaypoints": {},
            "annotations": [],
            "activeTool": "select",
            "deletedEdgeIds": [],
            "deletedNodeIds": [],
            "expandedBuildingId": None,
        }
    else:
        current_view = {"nodeCoordinates": {}}

    updated_view = updater(current_view)
    if not isinstance(updated_view, dict):
        raise ValueError("Layout updater must return a dict")

    next_views = copy.deepcopy(layouts["views"])
    if view_name == "schematic":
        next_views["schematic"] = _validate_schematic_layout(updated_view)
    else:
        next_views["map"] = _validate_map_layout(updated_view)

    return {
        "site_model": site_model,
        "layouts": {
            "schema_version": VIEW_LAYOUTS_SCHEMA_VERSION,
            "views": next_views,
        },
    }


def _infer_connection_type(edge: dict[str, Any]) -> ConnectionTypeV1:
    raw_carrier = edge.get("carrier")
    if isinstance(raw_carrier, str):
        normalized = raw_carrier.strip().lower()
        if normalized in _CARRIER_TO_CONNECTION_TYPE:
            return _CARRIER_TO_CONNECTION_TYPE[normalized]
    raw_type = edge.get("connection_type")
    if isinstance(raw_type, str) and raw_type in CONNECTION_TYPE_SPECS:
        return raw_type
    return "ELECTRIC_AC"


def from_grid_canvas_state_v3(
    site_input: dict[str, Any],
    grid_canvas_state_v3: dict[str, Any] | None,
) -> dict[str, Any]:
    """Convert site metadata + grid_canvas_state v3 into SiteModelV1 + ViewLayoutsV1.

    Separates topology (`customEdges` -> `site_model.connections`) from view layout
    (`nodePositions`, `buildingNodePositions`, `nodeSizes`, `edgeWaypoints`,
    `annotations`, `activeTool`, `viewport`, and preserved v3 extension keys).
    """
    state: dict[str, Any] = (
        dict(grid_canvas_state_v3) if grid_canvas_state_v3 is not None else {}
    )
    if "layoutVersion" in state and state["layoutVersion"] is not None:
        lv = state["layoutVersion"]
        if isinstance(lv, bool) or lv != GRID_CANVAS_STATE_V3_LAYOUT_VERSION:
            raise ValueError(
                f"Unsupported grid_canvas_state layoutVersion: expected "
                f"{GRID_CANVAS_STATE_V3_LAYOUT_VERSION}, got {lv!r}"
            )

    raw_version = 1 if state.get("version") is None else state["version"]
    if isinstance(raw_version, bool) or raw_version not in (1, 2):
        raise ValueError(f"Unsupported grid_canvas_state version: {raw_version!r}")
    source_version: Literal[1, 2] = cast(Literal[1, 2], raw_version)

    raw_tool = state.get("selectedTool")
    if raw_tool is None and "activeTool" in state:
        raw_tool = state["activeTool"]
    if raw_tool is None:
        raw_tool = "select"
    if not isinstance(raw_tool, str) or raw_tool not in VALID_TOOLS:
        raise ValueError(f"Invalid grid_canvas_state tool: {raw_tool!r}")

    raw_existing_conns = (
        [] if site_input.get("connections") is None else site_input["connections"]
    )
    existing_connections = copy.deepcopy(raw_existing_conns)
    if not isinstance(existing_connections, list):
        raise ValueError("site_input.connections must be a list")

    raw_custom_edges = [] if state.get("customEdges") is None else state["customEdges"]
    if not isinstance(raw_custom_edges, list):
        raise ValueError("grid_canvas_state.customEdges must be a list")

    edge_waypoints: dict[str, list[dict[str, float]]] = {}
    preserved_edge_fields: dict[str, dict[str, Any]] = {}
    connections: list[dict[str, Any]] = list(existing_connections)
    existing_ids = {
        str(conn["id"])
        for conn in connections
        if isinstance(conn, dict) and "id" in conn
    }

    for idx, raw_edge in enumerate(raw_custom_edges):
        if not isinstance(raw_edge, dict):
            raise ValueError(f"customEdges[{idx}] must be a dict")
        edge_id = raw_edge.get("id")
        source = raw_edge.get("source")
        source_handle = raw_edge.get("sourceHandle")
        target = raw_edge.get("target")
        target_handle = raw_edge.get("targetHandle")
        for field_name, field_val in (
            ("id", edge_id),
            ("source", source),
            ("sourceHandle", source_handle),
            ("target", target),
            ("targetHandle", target_handle),
        ):
            if not isinstance(field_val, str) or not field_val:
                raise ValueError(
                    f"customEdges[{idx}].{field_name} must be a non-empty string"
                )

        params: dict[str, Any] = {}
        if "distance_meters" in raw_edge and raw_edge["distance_meters"] is not None:
            params["length_m"] = _require_non_negative_number(
                raw_edge["distance_meters"], f"customEdges[{idx}].distance_meters"
            )
        if "max_capacity_kw" in raw_edge and raw_edge["max_capacity_kw"] is not None:
            params["rated_capacity_kw"] = _require_non_negative_number(
                raw_edge["max_capacity_kw"], f"customEdges[{idx}].max_capacity_kw"
            )
        if "voltage_level" in raw_edge and raw_edge["voltage_level"] is not None:
            params["voltage_kv"] = _require_positive_number(
                raw_edge["voltage_level"], f"customEdges[{idx}].voltage_level"
            )
        if "cable_type" in raw_edge and raw_edge["cable_type"] is not None:
            cable = raw_edge["cable_type"]
            if cable not in VALID_CABLE_TYPES:
                raise ValueError(f"customEdges[{idx}].cable_type invalid: {cable!r}")
            params["cable_type"] = cable

        if "waypoints" in raw_edge and raw_edge["waypoints"] is not None:
            raw_wps = raw_edge["waypoints"]
            if not isinstance(raw_wps, list):
                raise ValueError(f"customEdges[{idx}].waypoints must be a list")
            edge_waypoints[cast(str, edge_id)] = [
                _validate_point_2d(wp, f"customEdges[{idx}].waypoints[{wp_idx}]")
                for wp_idx, wp in enumerate(raw_wps)
            ]

        extra_edge_fields = {
            key: copy.deepcopy(val)
            for key, val in raw_edge.items()
            if key not in _KNOWN_V3_EDGE_KEYS
        }
        if extra_edge_fields:
            preserved_edge_fields[cast(str, edge_id)] = extra_edge_fields

        conn: dict[str, Any] = {
            "id": edge_id,
            "connection_type": _infer_connection_type(raw_edge),
            "source_id": source,
            "source_terminal": source_handle,
            "target_id": target,
            "target_terminal": target_handle,
            "params": params,
        }
        if "label" in raw_edge and raw_edge["label"] is not None:
            if not isinstance(raw_edge["label"], str):
                raise ValueError(f"customEdges[{idx}].label must be a string")
            conn["label"] = raw_edge["label"]

        if cast(str, edge_id) in existing_ids:
            connections = [
                conn if item.get("id") == edge_id else item for item in connections
            ]
        else:
            connections.append(conn)
            existing_ids.add(cast(str, edge_id))

    preserved_v3_fields = {
        key: copy.deepcopy(val)
        for key, val in state.items()
        if key not in _KNOWN_V3_TOP_LEVEL_KEYS
    }

    schematic_raw: dict[str, Any] = {
        "nodePositions": state.get("nodePositions", {}),
        "buildingNodePositions": state.get("buildingNodePositions", {}),
        "nodeSizes": state.get("nodeSizes", {}),
        "edgeWaypoints": edge_waypoints,
        "annotations": state.get("annotations", []),
        "activeTool": raw_tool,
        "deletedEdgeIds": state.get("deletedEdgeIds", []),
        "deletedNodeIds": state.get("deletedNodeIds", []),
        "expandedBuildingId": state.get("expandedBuildingId", None),
        "sourceVersion": source_version,
        "sourceLayoutVersion": GRID_CANVAS_STATE_V3_LAYOUT_VERSION,
    }
    if "grid_scale_meters" in state and state["grid_scale_meters"] is not None:
        schematic_raw["gridScaleMeters"] = state["grid_scale_meters"]
    if "dismissed_suggestions" in state and state["dismissed_suggestions"] is not None:
        schematic_raw["dismissedSuggestions"] = state["dismissed_suggestions"]
    if "viewport" in state and state["viewport"] is not None:
        schematic_raw["viewport"] = state["viewport"]
    if preserved_edge_fields:
        schematic_raw["preservedEdgeFields"] = preserved_edge_fields
    if preserved_v3_fields:
        schematic_raw["preservedV3Fields"] = preserved_v3_fields

    site_model = create_site_model(
        site_id=str(site_input["site_id"]),
        name=str(site_input["name"]),
        country=str(site_input["country"]),
        grid_import_limit_kw=site_input["grid_import_limit_kw"],
        grid_export_limit_kw=site_input["grid_export_limit_kw"],
        assets=site_input.get("assets", []),
        connections=connections,
    )
    layouts = create_view_layouts(schematic=schematic_raw)
    return {"site_model": site_model, "layouts": layouts}


def to_grid_canvas_state_v3(
    site_model: dict[str, Any],
    layouts: dict[str, Any],
) -> dict[str, Any]:
    """Reconstruct a lossless grid_canvas_state v3 object from SiteModelV1 + ViewLayoutsV1."""
    validated_layouts = validate_view_layouts(layouts)
    schematic: dict[str, Any] = validated_layouts["views"].get("schematic", {})

    edge_waypoints: dict[str, list[dict[str, float]]] = schematic.get(
        "edgeWaypoints", {}
    )
    preserved_edge_fields: dict[str, dict[str, Any]] = schematic.get(
        "preservedEdgeFields", {}
    )

    custom_edges: list[dict[str, Any]] = []
    for conn in site_model.get("connections", []):
        conn_id = str(conn["id"])
        params = conn.get("params", {})
        edge: dict[str, Any] = {
            "id": conn_id,
            "source": str(conn["source_id"]),
            "sourceHandle": str(conn.get("source_terminal", "default")),
            "target": str(conn["target_id"]),
            "targetHandle": str(conn.get("target_terminal", "default")),
        }
        if "length_m" in params and params["length_m"] is not None:
            edge["distance_meters"] = params["length_m"]
        if "label" in conn and conn["label"] is not None:
            edge["label"] = conn["label"]
        if "cable_type" in params and params["cable_type"] is not None:
            edge["cable_type"] = params["cable_type"]
        if "voltage_kv" in params and params["voltage_kv"] is not None:
            edge["voltage_level"] = params["voltage_kv"]
        if "rated_capacity_kw" in params and params["rated_capacity_kw"] is not None:
            edge["max_capacity_kw"] = params["rated_capacity_kw"]
        if conn_id in edge_waypoints:
            edge["waypoints"] = copy.deepcopy(edge_waypoints[conn_id])
        if conn_id in preserved_edge_fields:
            for extra_key, extra_val in preserved_edge_fields[conn_id].items():
                edge[extra_key] = copy.deepcopy(extra_val)
        custom_edges.append(edge)

    result: dict[str, Any] = {
        "version": schematic.get("sourceVersion", 1),
        "layoutVersion": GRID_CANVAS_STATE_V3_LAYOUT_VERSION,
        "buildingNodePositions": copy.deepcopy(
            schematic.get("buildingNodePositions", {})
        ),
        "nodePositions": copy.deepcopy(schematic.get("nodePositions", {})),
        "nodeSizes": copy.deepcopy(schematic.get("nodeSizes", {})),
        "customEdges": custom_edges,
        "deletedEdgeIds": list(schematic.get("deletedEdgeIds", [])),
        "deletedNodeIds": list(schematic.get("deletedNodeIds", [])),
        "expandedBuildingId": schematic.get("expandedBuildingId", None),
        "selectedTool": schematic.get("activeTool", "select"),
        "annotations": copy.deepcopy(schematic.get("annotations", [])),
    }

    if "gridScaleMeters" in schematic:
        result["grid_scale_meters"] = schematic["gridScaleMeters"]
    if "dismissedSuggestions" in schematic:
        result["dismissed_suggestions"] = list(schematic["dismissedSuggestions"])
    if "viewport" in schematic:
        result["viewport"] = copy.deepcopy(schematic["viewport"])
    if "preservedV3Fields" in schematic:
        for extra_key, extra_val in schematic["preservedV3Fields"].items():
            result[extra_key] = copy.deepcopy(extra_val)

    return result
