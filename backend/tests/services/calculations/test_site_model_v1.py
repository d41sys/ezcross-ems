"""Unit tests for site_model_v1 (catalog, separation, fingerprinting, lossless v3 migration)."""

from __future__ import annotations

import ast
import copy
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.site_model_v1 import (
    ASSET_TYPE_SPECS,
    ASSET_TYPES,
    CONNECTION_TYPE_SPECS,
    CONNECTION_TYPES,
    GRID_CANVAS_STATE_V3_LAYOUT_VERSION,
    SITE_MODEL_SCHEMA_VERSION,
    VIEW_LAYOUTS_SCHEMA_VERSION,
    canonical_json,
    compute_site_model_fingerprint,
    create_site_model,
    create_view_layouts,
    from_grid_canvas_state_v3,
    to_grid_canvas_state_v3,
    update_view_layout,
    validate_site_model,
    validate_view_layouts,
)


def _make_befo_site_input() -> dict[str, Any]:
    """Befo factory (Almelo, NL) fixture: net-congested zero-export site."""
    return {
        "site_id": "site-befo-almelo",
        "name": "Befo Factory Almelo",
        "country": "NL",
        "grid_import_limit_kw": 250.0,
        "grid_export_limit_kw": 0.0,
        "assets": [
            {
                "id": "grid-main",
                "asset_type": "GRID",
                "name": "Main Grid Connection",
                "params": {
                    "import_limit_kw": 250.0,
                    "export_limit_kw": 0.0,
                    "voltage_kv": 10.0,
                },
            },
            {
                "id": "pv-roof",
                "asset_type": "SOLAR_PV",
                "name": "Factory Roof PV",
                "params": {
                    "capacity_kwp": 168.0,
                    "tilt_deg": 15.0,
                    "azimuth_deg": 180.0,
                    "inverter_efficiency_pct": 97.5,
                },
            },
            {
                "id": "bess-1",
                "asset_type": "BATTERY",
                "name": "Planned BESS",
                "params": {
                    "power_kw": 50.0,
                    "storage_kwh": 100.0,
                    "round_trip_efficiency_pct": 90.0,
                    "soc_min_pct": 10.0,
                    "soc_max_pct": 90.0,
                },
            },
        ],
        "connections": [],
    }


def _make_full_v3_state() -> dict[str, Any]:
    return {
        "version": 2,
        "layoutVersion": 3,
        "buildingNodePositions": {
            "12": {"x": 480.0, "y": 260.0},
            "13": {"x": 820.5, "y": 260.0},
        },
        "nodePositions": {
            "gridSource": {"x": 60.0, "y": 80.0},
            "mvBus": {"x": 240.0, "y": 140.0},
            "transformer-1": {"x": 240.0, "y": 220.0},
            "bess-1": {"x": 520.0, "y": 410.0},
        },
        "nodeSizes": {
            "mvBus": {"width": 720.0},
            "building-12": {"width": 320.0, "height": 180.0},
        },
        "customEdges": [
            {
                "id": "edge-mv-tx1",
                "source": "mvBus",
                "sourceHandle": "bottom-center",
                "target": "transformer-1",
                "targetHandle": "top",
                "distance_meters": 85.0,
                "label": "MV Feeder 1",
                "cable_type": "underground",
                "voltage_level": 10.0,
                "max_capacity_kw": 250.0,
                "waypoints": [{"x": 240.0, "y": 180.0}, {"x": 245.0, "y": 200.0}],
            },
            {
                "id": "edge-heat-loop",
                "source": "hp-1",
                "sourceHandle": "out-heat",
                "target": "tes-1",
                "targetHandle": "in-heat",
                "distance_meters": 22.5,
                "label": "DHW Loop",
                "max_capacity_kw": 80.0,
                "carrier": "heat",
                "vendor_tag": "insulated-pex",
            },
            {
                "id": "edge-minimal",
                "source": "transformer-1",
                "sourceHandle": "bottom",
                "target": "bess-1",
                "targetHandle": "top",
            },
        ],
        "deletedEdgeIds": ["e-legacy-1"],
        "deletedNodeIds": ["n-legacy-2"],
        "expandedBuildingId": 12,
        "selectedTool": "arrow",
        "annotations": [
            {
                "id": "note-1",
                "type": "text",
                "position": {"x": 120.0, "y": 90.0},
                "text": "Zero-export congested feeder",
            },
            {
                "id": "zone-1",
                "type": "highlight",
                "position": {"x": 400.0, "y": 200.0},
                "size": {"width": 260.0, "height": 140.0},
                "label": "Industrial hall",
            },
            {
                "id": "zone-2",
                "type": "highlight",
                "position": {"x": 10.0, "y": 20.0},
                "size": {"width": 80.0, "height": 40.0},
            },
            {
                "id": "arrow-1",
                "type": "arrow",
                "source": "mvBus",
                "target": "bess-1",
                "label": "Flex dispatch",
            },
            {
                "id": "arrow-2",
                "type": "arrow",
                "source": "gridSource",
                "target": "mvBus",
            },
        ],
        "grid_scale_meters": 25.0,
        "dismissed_suggestions": ["suggest-pv-tilt", "suggest-bess-cap"],
        "viewport": {
            "zoom": 1.25,
            "center": {"x": 360.0, "y": 220.0},
        },
        "customTheme": "dark-grid",
        "snapGridPx": 16,
        "experimentalMeta": {"owner": "tue-lab", "flags": [True, False]},
    }


def test_asset_and_connection_catalog_completeness() -> None:
    expected_assets = {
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
    }
    assert set(ASSET_TYPES) == expected_assets
    assert set(ASSET_TYPE_SPECS.keys()) == expected_assets

    for asset_type, spec in ASSET_TYPE_SPECS.items():
        assert spec["type"] == asset_type
        assert spec["label"]
        assert len(spec["carriers"]) >= 1
        assert len(spec["fields"]) >= 1
        seen_keys: set[str] = set()
        for field in spec["fields"]:
            assert field["key"] not in seen_keys
            seen_keys.add(field["key"])
            assert field["unit"].strip() != ""
            assert isinstance(field["required"], bool)
            if field["value_type"] == "number":
                assert field["min"] is not None
                assert field["max"] is not None
                assert math.isfinite(field["min"])
                assert math.isfinite(field["max"])
                assert field["min"] <= field["max"]
            else:
                assert field["value_type"] == "boolean"
                assert field["unit"] == "bool"
                assert field["min"] is None
                assert field["max"] is None

    expected_connections = {
        "ELECTRIC_AC",
        "ELECTRIC_DC",
        "THERMAL_HEAT",
        "THERMAL_COOLING",
        "FUEL_GAS",
        "HYDROGEN",
    }
    assert set(CONNECTION_TYPES) == expected_connections
    assert set(CONNECTION_TYPE_SPECS.keys()) == expected_connections

    for conn_type, conn_spec in CONNECTION_TYPE_SPECS.items():
        assert conn_spec["type"] == conn_type
        assert conn_spec["label"]
        by_key = {f["key"]: f for f in conn_spec["fields"]}
        assert by_key["rated_capacity_kw"]["unit"] == "kW"
        assert by_key["length_m"]["unit"] == "m"
        assert by_key["loss_pct"]["unit"] == "%"
        assert by_key["bidirectional"]["value_type"] == "boolean"
        for field in conn_spec["fields"]:
            assert field["unit"].strip() != ""
            if field["value_type"] == "number":
                assert field["min"] is not None and field["max"] is not None
                assert field["min"] <= field["max"]


def test_layout_mutations_never_change_site_model_or_fingerprint() -> None:
    document = from_grid_canvas_state_v3(_make_befo_site_input(), _make_full_v3_state())
    original_model = copy.deepcopy(document["site_model"])
    original_fingerprint = compute_site_model_fingerprint(original_model)

    assert len(original_fingerprint) == 64

    # 1. Move nodes, move building, resize node, edit waypoints, add annotation, pan/zoom
    def _edit_schematic(view: dict[str, Any]) -> dict[str, Any]:
        view["nodePositions"]["gridSource"] = {"x": 999.0, "y": -120.5}
        view["buildingNodePositions"]["12"] = {"x": 1500.0, "y": 880.0}
        view["nodeSizes"]["mvBus"] = {"width": 980.0, "height": 42.0}
        view["edgeWaypoints"]["edge-mv-tx1"] = [{"x": 100.0, "y": 200.0}]
        view["annotations"].append(
            {
                "id": "note-moved",
                "type": "text",
                "position": {"x": 50.0, "y": 50.0},
                "text": "Repositioned on screen",
            }
        )
        view["activeTool"] = "text"
        view["viewport"] = {"zoom": 2.5, "center": {"x": -40.0, "y": 512.0}}
        return view

    after_schematic = update_view_layout(document, "schematic", _edit_schematic)
    assert after_schematic["site_model"] == original_model
    assert (
        compute_site_model_fingerprint(after_schematic["site_model"])
        == original_fingerprint
    )
    assert after_schematic["layouts"]["views"]["schematic"]["nodePositions"][
        "gridSource"
    ] == {"x": 999.0, "y": -120.5}

    # 2. Add/update geographic map view layout
    def _edit_map(view: dict[str, Any]) -> dict[str, Any]:
        view["nodeCoordinates"]["grid-main"] = {"lat": 52.3567, "lon": 6.6625}
        view["nodeCoordinates"]["pv-roof"] = {"lat": 52.3569, "lon": 6.6628}
        view["edgeRoutes"] = {
            "edge-mv-tx1": [
                {"lat": 52.3567, "lon": 6.6625},
                {"lat": 52.3569, "lon": 6.6628},
            ]
        }
        view["viewport"] = {
            "zoom": 16.0,
            "center": {"lat": 52.3568, "lon": 6.6626},
            "pitch": 30.0,
            "bearing": 15.0,
        }
        return view

    after_map = update_view_layout(after_schematic, "map", _edit_map)
    assert after_map["site_model"] == original_model
    assert (
        compute_site_model_fingerprint(after_map["site_model"]) == original_fingerprint
    )
    assert after_map["layouts"]["views"]["map"]["nodeCoordinates"]["grid-main"] == {
        "lat": 52.3567,
        "lon": 6.6625,
    }

    # 3. Changing a physical site-model attribute DOES change the fingerprint
    modified_model = copy.deepcopy(original_model)
    modified_model["grid_export_limit_kw"] = 25.0
    assert compute_site_model_fingerprint(modified_model) != original_fingerprint


def test_lossless_v3_round_trip_and_separation() -> None:
    v3_fixture = _make_full_v3_state()
    converted = from_grid_canvas_state_v3(_make_befo_site_input(), v3_fixture)

    site_model = converted["site_model"]
    layouts = converted["layouts"]

    assert site_model["schema_version"] == SITE_MODEL_SCHEMA_VERSION
    assert layouts["schema_version"] == VIEW_LAYOUTS_SCHEMA_VERSION

    # Topology extracted to site_model.connections without pixel waypoints
    assert len(site_model["connections"]) == 3
    by_id = {c["id"]: c for c in site_model["connections"]}
    assert by_id["edge-mv-tx1"]["connection_type"] == "ELECTRIC_AC"
    assert by_id["edge-mv-tx1"]["params"]["rated_capacity_kw"] == 250.0
    assert by_id["edge-mv-tx1"]["params"]["length_m"] == 85.0
    assert by_id["edge-mv-tx1"]["params"]["voltage_kv"] == 10.0
    assert by_id["edge-mv-tx1"]["params"]["cable_type"] == "underground"
    assert "waypoints" not in by_id["edge-mv-tx1"]
    assert "waypoints" not in by_id["edge-mv-tx1"]["params"]

    assert by_id["edge-heat-loop"]["connection_type"] == "THERMAL_HEAT"
    assert by_id["edge-heat-loop"]["label"] == "DHW Loop"

    # Layout + unknown extension fields isolated in views.schematic
    schematic = layouts["views"]["schematic"]
    assert schematic["activeTool"] == "arrow"
    assert schematic["edgeWaypoints"]["edge-mv-tx1"] == [
        {"x": 240.0, "y": 180.0},
        {"x": 245.0, "y": 200.0},
    ]
    assert schematic["preservedV3Fields"] == {
        "customTheme": "dark-grid",
        "snapGridPx": 16,
        "experimentalMeta": {"owner": "tue-lab", "flags": [True, False]},
    }

    # Exact lossless round-trip back to v3
    round_tripped = to_grid_canvas_state_v3(site_model, layouts)
    assert round_tripped == v3_fixture
    assert round_tripped["layoutVersion"] == GRID_CANVAS_STATE_V3_LAYOUT_VERSION


def test_carrier_inference_variants_round_trip() -> None:
    edges = [
        {
            "id": "c-dc",
            "source": "pv",
            "sourceHandle": "out",
            "target": "bess",
            "targetHandle": "in",
            "carrier": "dc",
            "max_capacity_kw": 50.0,
        },
        {
            "id": "c-cool",
            "source": "hp",
            "sourceHandle": "cool",
            "target": "b1",
            "targetHandle": "cool",
            "carrier": "cooling",
            "max_capacity_kw": 30.0,
        },
        {
            "id": "c-gas",
            "source": "gas-grid",
            "sourceHandle": "out",
            "target": "boiler",
            "targetHandle": "in",
            "carrier": "gas",
            "max_capacity_kw": 120.0,
        },
        {
            "id": "c-h2",
            "source": "p2x",
            "sourceHandle": "out",
            "target": "h2-tank",
            "targetHandle": "in",
            "carrier": "hydrogen",
            "max_capacity_kw": 40.0,
        },
    ]
    v3_in = {
        "version": 1,
        "layoutVersion": 3,
        "buildingNodePositions": {},
        "nodePositions": {},
        "nodeSizes": {},
        "customEdges": edges,
        "deletedEdgeIds": [],
        "deletedNodeIds": [],
        "expandedBuildingId": None,
        "selectedTool": "select",
        "annotations": [],
    }
    doc = from_grid_canvas_state_v3(_make_befo_site_input(), v3_in)
    conn_types = {
        c["id"]: c["connection_type"] for c in doc["site_model"]["connections"]
    }
    assert conn_types == {
        "c-dc": "ELECTRIC_DC",
        "c-cool": "THERMAL_COOLING",
        "c-gas": "FUEL_GAS",
        "c-h2": "HYDROGEN",
    }
    assert to_grid_canvas_state_v3(doc["site_model"], doc["layouts"]) == v3_in


def test_empty_and_partial_v3_states() -> None:
    doc_empty = from_grid_canvas_state_v3(_make_befo_site_input(), {})
    v3_out = to_grid_canvas_state_v3(doc_empty["site_model"], doc_empty["layouts"])
    assert v3_out == {
        "version": 1,
        "layoutVersion": 3,
        "buildingNodePositions": {},
        "nodePositions": {},
        "nodeSizes": {},
        "customEdges": [],
        "deletedEdgeIds": [],
        "deletedNodeIds": [],
        "expandedBuildingId": None,
        "selectedTool": "select",
        "annotations": [],
    }

    doc_none = from_grid_canvas_state_v3(_make_befo_site_input(), None)
    assert (
        to_grid_canvas_state_v3(doc_none["site_model"], doc_none["layouts"]) == v3_out
    )

    doc_partial = from_grid_canvas_state_v3(
        _make_befo_site_input(),
        {
            "layoutVersion": 3,
            "activeTool": "shape",
            "nodePositions": {"g": {"x": 0, "y": 5}},
        },
    )
    assert doc_partial["layouts"]["views"]["schematic"]["activeTool"] == "shape"
    assert doc_partial["layouts"]["views"]["schematic"]["preservedV3Fields"] == {
        "activeTool": "shape"
    }


def test_befo_zero_export_and_site_model_validation() -> None:
    befo = create_site_model(**_make_befo_site_input())
    assert befo["grid_export_limit_kw"] == 0.0

    validation = validate_site_model(befo)
    assert validation["valid"] is True
    assert validation["errors"] == []

    # Reject negative grid export limit
    with pytest.raises(ValueError, match="grid_export_limit_kw"):
        create_site_model(**{**_make_befo_site_input(), "grid_export_limit_kw": -1.0})

    # Detect forbidden layout keys leaked into SiteModelV1
    polluted = copy.deepcopy(befo)
    polluted["nodePositions"] = {"pv-roof": {"x": 10.0, "y": 20.0}}
    polluted_res = validate_site_model(polluted)
    assert polluted_res["valid"] is False
    assert any(e["code"] == "FORBIDDEN_LAYOUT_FIELD" for e in polluted_res["errors"])

    # Detect unknown asset type, duplicate ID, out-of-range param, and invalid connection
    bad = copy.deepcopy(befo)
    bad["assets"].append(
        {
            "id": "pv-roof",
            "asset_type": "NUCLEAR_REACTOR",
            "name": "Invalid",
            "params": {},
        }
    )
    bad["assets"][1]["params"]["tilt_deg"] = 180.0
    bad["connections"].append(
        {
            "id": "conn-bad",
            "connection_type": "ELECTRIC_AC",
            "source_id": "grid-main",
            "target_id": "pv-roof",
            "params": {"rated_capacity_kw": -5.0, "bidirectional": "yes"},
        }
    )
    bad_res = validate_site_model(bad)
    assert bad_res["valid"] is False
    codes = {e["code"] for e in bad_res["errors"]}
    assert {
        "DUPLICATE_ASSET_ID",
        "UNKNOWN_ASSET_TYPE",
        "ABOVE_MAX",
        "BELOW_MIN",
        "INVALID_FIELD_TYPE",
    }.issubset(codes)


@pytest.mark.parametrize(
    "bad_coord",
    [
        {"x": math.nan, "y": 10.0},
        {"x": math.inf, "y": 10.0},
        {"x": 10.0, "y": -math.inf},
        {"x": True, "y": 10.0},
    ],
)
def test_non_finite_coordinate_rejection(bad_coord: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="finite number"):
        from_grid_canvas_state_v3(
            _make_befo_site_input(),
            {
                "layoutVersion": 3,
                "nodePositions": {"pv-roof": bad_coord},
            },
        )

    doc = from_grid_canvas_state_v3(_make_befo_site_input(), {})
    with pytest.raises(ValueError, match="finite number"):
        update_view_layout(
            doc,
            "schematic",
            lambda view: {**view, "buildingNodePositions": {"1": bad_coord}},
        )

    with pytest.raises(ValueError, match="finite number"):
        create_view_layouts(
            map_view={"nodeCoordinates": {"pv": {"lat": math.nan, "lon": 5.4}}}
        )


def test_invalid_layout_version_and_geo_bounds_rejected() -> None:
    with pytest.raises(ValueError, match="layoutVersion"):
        from_grid_canvas_state_v3(_make_befo_site_input(), {"layoutVersion": 2})

    with pytest.raises(ValueError, match="lat must be in"):
        validate_view_layouts(
            {
                "schema_version": "1.0",
                "views": {
                    "map": {"nodeCoordinates": {"b1": {"lat": 95.0, "lon": 5.0}}}
                },
            }
        )

    with pytest.raises(ValueError, match="lon must be in"):
        validate_view_layouts(
            {
                "schema_version": "1.0",
                "views": {
                    "map": {"nodeCoordinates": {"b1": {"lat": 52.0, "lon": -185.0}}}
                },
            }
        )


def test_canonical_json_and_cross_language_golden_fingerprint() -> None:
    model = create_site_model(
        site_id="site-befo-almelo",
        name="Befo Factory Almelo",
        country="NL",
        grid_import_limit_kw=250.0,
        grid_export_limit_kw=0.0,
        assets=[
            {
                "id": "pv-1",
                "asset_type": "SOLAR_PV",
                "name": "Roof PV",
                "params": {"capacity_kwp": 168.0},
            }
        ],
        connections=[
            {
                "id": "conn-1",
                "connection_type": "ELECTRIC_AC",
                "source_id": "pv-1",
                "target_id": "grid-1",
                "params": {"rated_capacity_kw": 250.0, "length_m": 12.5},
            }
        ],
    )
    expected_canonical = (
        '{"assets":[{"asset_type":"SOLAR_PV","id":"pv-1","name":"Roof PV",'
        '"params":{"capacity_kwp":168}}],'
        '"connections":[{"connection_type":"ELECTRIC_AC","id":"conn-1",'
        '"params":{"length_m":12.5,"rated_capacity_kw":250},'
        '"source_id":"pv-1","target_id":"grid-1"}],'
        '"country":"NL","grid_export_limit_kw":0,"grid_import_limit_kw":250,'
        '"name":"Befo Factory Almelo","schema_version":"1.0",'
        '"site_id":"site-befo-almelo"}'
    )
    assert canonical_json(model) == expected_canonical
    # Key-order independence
    reordered = {
        "site_id": model["site_id"],
        "schema_version": model["schema_version"],
        "name": model["name"],
        "grid_import_limit_kw": 250,
        "grid_export_limit_kw": -0.0,
        "country": model["country"],
        "connections": model["connections"],
        "assets": model["assets"],
    }
    expected_digest = "22e779630ebd22182d52839e3339a36f47d615083116024be05fbbbdc8e7a36d"
    assert compute_site_model_fingerprint(model) == expected_digest
    assert compute_site_model_fingerprint(reordered) == expected_digest


def test_rfc8785_jcs_number_and_utf16_key_parity() -> None:
    assert canonical_json(0.00001) == "0.00001"
    assert canonical_json(0.00005) == "0.00005"
    assert canonical_json(0.000001) == "0.000001"
    assert canonical_json(1e-7) == "1e-7"
    assert canonical_json(-1e-7) == "-1e-7"
    assert canonical_json(1.23e-10) == "1.23e-10"
    assert canonical_json(1e20) == "100000000000000000000"
    assert canonical_json(1e21) == "1e+21"
    assert canonical_json(10**21) == "1e+21"
    assert canonical_json(-0.0) == "0"
    assert canonical_json(1.0) == "1"
    assert (
        canonical_json({"🔋": 1, "￥": 2, "a": 3, "é": 4, "⚡": 5})
        == '{"a":3,"é":4,"⚡":5,"🔋":1,"￥":2}'
    )

    jcs_model: dict[str, Any] = {
        "schema_version": "1.0",
        "site_id": "site-jcs-parity",
        "name": "JCS Parity",
        "country": "NL",
        "grid_import_limit_kw": 1e21,
        "grid_export_limit_kw": -0.0,
        "assets": [
            {
                "id": "a1",
                "asset_type": "SOLAR_PV",
                "name": "PV",
                "params": {
                    "🔋": 1,
                    "￥": 2,
                    "a": 3,
                    "é": 4,
                    "⚡": 5,
                    "f1": 0.00001,
                    "f2": 0.00005,
                    "f3": 0.000001,
                    "f4": 1e-7,
                    "f5": 1e21,
                    "f6": 1.0,
                },
            }
        ],
        "connections": [],
    }
    assert (
        compute_site_model_fingerprint(jcs_model)
        == "3349a8f94664bdda22d77b546e2d34621b4352dbec4192b6a881dbf8e5e73a32"
    )


def test_v3_explicit_json_null_optional_fields_parity() -> None:
    site_input = {
        "site_id": "site-null-parity",
        "name": "Null Parity Site",
        "country": "NL",
        "grid_import_limit_kw": 100.0,
        "grid_export_limit_kw": 0.0,
        "assets": [],
        "connections": [],
    }
    null_v3: dict[str, Any] = {
        "version": 1,
        "layoutVersion": 3,
        "buildingNodePositions": {"1": {"x": 10, "y": 20}},
        "nodePositions": {"g": {"x": 0, "y": 0}},
        "nodeSizes": {"g": {"width": 100, "height": None}},
        "customEdges": [
            {
                "id": "e-null",
                "source": "g",
                "sourceHandle": "out",
                "target": "b1",
                "targetHandle": "in",
                "distance_meters": None,
                "label": None,
                "cable_type": None,
                "voltage_level": None,
                "max_capacity_kw": None,
                "waypoints": None,
            }
        ],
        "deletedEdgeIds": [],
        "deletedNodeIds": [],
        "expandedBuildingId": None,
        "selectedTool": "select",
        "annotations": [
            {
                "id": "h1",
                "type": "highlight",
                "position": {"x": 1, "y": 2},
                "size": {"width": 50, "height": 30},
                "label": None,
            },
            {
                "id": "a1",
                "type": "arrow",
                "source": "g",
                "target": "b1",
                "label": None,
            },
        ],
        "grid_scale_meters": None,
        "dismissed_suggestions": None,
        "viewport": None,
    }
    doc = from_grid_canvas_state_v3(site_input, null_v3)
    assert (
        compute_site_model_fingerprint(doc["site_model"])
        == "8417dde4719bab0b26670f6c91ac1173c2acc2488c9ea62c777c60667178a762"
    )
    assert "height" not in doc["layouts"]["views"]["schematic"]["nodeSizes"]["g"]
    assert "viewport" not in doc["layouts"]["views"]["schematic"]
    assert doc["site_model"]["connections"][0]["params"] == {}


def test_backend_module_ast_stdlib_only_purity() -> None:
    module_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "site_model_v1.py"
    )
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, (
                "Relative imports are disallowed in pure calc module"
            )
            assert node.module is not None
            imported_roots.add(node.module.split(".")[0])

    non_stdlib = imported_roots - set(sys.stdlib_module_names)
    assert non_stdlib == set(), f"Non-stdlib imports found: {sorted(non_stdlib)}"
