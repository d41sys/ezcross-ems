"""Contract drift, TypeScript codegen, and breaking-change tests (Issue #16)."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "api_contract.py"


def _load_contract_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("api_contract", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["api_contract"] = module
    spec.loader.exec_module(module)
    return module


api_contract = _load_contract_module()


@pytest.fixture(autouse=True)
async def clean_db() -> None:  # type: ignore[override]
    """No-op override: contract tests inspect schemas in memory and need no DB."""


def _sample_spec() -> dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {"title": "Sample API", "version": "1.0.0"},
        "paths": {
            "/api/v1/workspaces": {
                "get": {
                    "operationId": "list_workspaces",
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer"},
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {
                                            "$ref": "#/components/schemas/WorkspaceItem"
                                        },
                                    }
                                }
                            },
                        }
                    },
                },
                "post": {
                    "operationId": "create_workspace",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/WorkspaceCreateInput"
                                }
                            }
                        },
                    },
                    "responses": {
                        "201": {
                            "description": "Created",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "$ref": "#/components/schemas/WorkspaceItem"
                                    }
                                }
                            },
                        }
                    },
                },
            }
        },
        "components": {
            "schemas": {
                "WorkspaceRole": {
                    "type": "string",
                    "enum": ["OWNER", "ADMIN", "MEMBER"],
                },
                "WorkspaceCreateInput": {
                    "type": "object",
                    "required": ["name"],
                    "properties": {
                        "name": {"type": "string"},
                        "description": {
                            "anyOf": [{"type": "string"}, {"type": "null"}]
                        },
                        "role": {"$ref": "#/components/schemas/WorkspaceRole"},
                    },
                },
                "WorkspaceItem": {
                    "type": "object",
                    "required": ["id", "name", "role"],
                    "properties": {
                        "id": {"type": "integer"},
                        "name": {"type": "string"},
                        "description": {
                            "anyOf": [{"type": "string"}, {"type": "null"}]
                        },
                        "role": {"$ref": "#/components/schemas/WorkspaceRole"},
                    },
                },
            }
        },
    }


def test_live_openapi_matches_committed_contract() -> None:
    live_core = api_contract.extract_core_openapi(app.openapi())
    expected_json = api_contract.serialize_openapi(live_core)

    committed_path = api_contract.DEFAULT_SPEC_PATH
    assert committed_path.exists(), f"Missing {committed_path}"
    committed_json = committed_path.read_text(encoding="utf-8")

    assert committed_json == expected_json, (
        "Live FastAPI OpenAPI drifted from spec/openapi-core.json. "
        "Re-run: python scripts/api_contract.py export && "
        "python scripts/api_contract.py generate"
    )


def test_generated_typescript_matches_committed_contract() -> None:
    spec_path = api_contract.DEFAULT_SPEC_PATH
    ts_path = api_contract.DEFAULT_TS_PATH

    raw_spec = spec_path.read_text(encoding="utf-8")
    spec = json.loads(raw_spec)
    digest = api_contract.compute_sha256(raw_spec)

    expected_ts = api_contract.generate_typescript_from_spec(spec, digest)
    assert ts_path.exists(), f"Missing {ts_path}"
    actual_ts = ts_path.read_text(encoding="utf-8")

    assert actual_ts == expected_ts, (
        "frontend/lib/api/generated/contract.ts drifted from spec/openapi-core.json. "
        "Re-run: python scripts/api_contract.py generate"
    )
    assert f"export const OPENAPI_CONTRACT_SHA256 = '{digest}' as const" in actual_ts
    assert not re.search(r"\bany\b", actual_ts), "Generated TS must not emit 'any'"
    assert "import " not in actual_ts, "Generated TS must have zero imports"


def test_cli_check_command_succeeds() -> None:
    rc = api_contract.cmd_check(
        api_contract.DEFAULT_SPEC_PATH,
        api_contract.DEFAULT_TS_PATH,
    )
    assert rc == 0


def test_all_five_core_domains_present_in_contract_and_ts() -> None:
    spec = json.loads(api_contract.DEFAULT_SPEC_PATH.read_text(encoding="utf-8"))
    ts_code = api_contract.DEFAULT_TS_PATH.read_text(encoding="utf-8")

    paths = set(spec["paths"].keys())
    schemas = set(spec["components"]["schemas"].keys())

    # 1. Workspaces
    assert "/api/v1/workspaces" in paths
    assert "WorkspaceRead" in schemas
    assert "export interface WorkspaceRead" in ts_code

    # 2. Environments
    assert "/api/v1/environments" in paths
    assert "EnvironmentResponse" in schemas
    assert "export interface EnvironmentResponse" in ts_code

    # 3. Datasets
    assert "/api/v1/datasets" in paths
    assert "DatasetResponse" in schemas
    assert "export interface DatasetResponse" in ts_code

    # 4. Runs (environment runs, experiments, forecast tasks, simulations)
    assert "/api/v1/environments/{environment_id}/runs" in paths
    assert "/api/v1/experiments" in paths
    assert "/api/v1/forecast-tasks/{task_id}/runs" in paths
    assert "/api/v1/simulations/{simulation_id}" in paths
    assert "EnvironmentRunResponse" in schemas
    assert "SimulationResponse" in schemas
    assert "export interface EnvironmentRunResponse" in ts_code
    assert "export interface SimulationResponse" in ts_code

    # 5. Results (experiment results, simulation detail, comparisons, explanations)
    assert "/api/v1/experiments/{experiment_id}/results" in paths
    assert "/api/v1/simulations/{simulation_id}/detail" in paths
    assert "/api/v1/comparisons/{comparison_id}" in paths
    assert "/api/v1/comparisons/{comparison_id}/dispatch" in paths
    assert "/api/v1/experiments/{experiment_id}/explanations" in paths
    assert "SimulationDetail" in schemas
    assert "AlgorithmComparisonResponse" in schemas
    assert "AlgorithmComparisonDispatchResponse" in schemas
    assert "export interface SimulationDetail" in ts_code
    assert "export interface AlgorithmComparisonResponse" in ts_code
    assert "export interface ApiPaths" in ts_code
    assert "export interface ApiOperations" in ts_code


def test_diff_breaking_identical_real_contract_has_zero_issues() -> None:
    spec = json.loads(api_contract.DEFAULT_SPEC_PATH.read_text(encoding="utf-8"))
    assert api_contract.diff_breaking(spec, copy.deepcopy(spec)) == []


def test_diff_breaking_detects_removed_path_and_method() -> None:
    base = _sample_spec()

    removed_path = copy.deepcopy(base)
    del removed_path["paths"]["/api/v1/workspaces"]
    issues = api_contract.diff_breaking(base, removed_path)
    assert any("Removed path: /api/v1/workspaces" in msg for msg in issues)

    removed_method = copy.deepcopy(base)
    del removed_method["paths"]["/api/v1/workspaces"]["post"]
    issues = api_contract.diff_breaking(base, removed_method)
    assert any("Removed operation: POST /api/v1/workspaces" in msg for msg in issues)


def test_diff_breaking_detects_response_breaking_changes() -> None:
    base = _sample_spec()

    # 1. Removed response property
    removed_prop = copy.deepcopy(base)
    del removed_prop["components"]["schemas"]["WorkspaceItem"]["properties"]["name"]
    removed_prop["components"]["schemas"]["WorkspaceItem"]["required"].remove("name")
    issues = api_contract.diff_breaking(base, removed_prop)
    assert any("Removed response property 'name'" in msg for msg in issues)

    # 2. Removed required field (property stays optional)
    optionalized = copy.deepcopy(base)
    optionalized["components"]["schemas"]["WorkspaceItem"]["required"].remove("name")
    issues = api_contract.diff_breaking(base, optionalized)
    assert any("Removed required response field 'name'" in msg for msg in issues)

    # 3. Incompatible response type change
    type_changed = copy.deepcopy(base)
    type_changed["components"]["schemas"]["WorkspaceItem"]["properties"]["id"] = {
        "type": "string"
    }
    issues = api_contract.diff_breaking(base, type_changed)
    assert any("Incompatible response type change" in msg for msg in issues)

    # 4. Newly nullable response field
    newly_nullable = copy.deepcopy(base)
    newly_nullable["components"]["schemas"]["WorkspaceItem"]["properties"]["name"] = {
        "anyOf": [{"type": "string"}, {"type": "null"}]
    }
    issues = api_contract.diff_breaking(base, newly_nullable)
    assert any("Newly nullable response field" in msg for msg in issues)


def test_diff_breaking_detects_request_and_parameter_breaking_changes() -> None:
    base = _sample_spec()

    # 1. Newly added required field in request body
    added_req = copy.deepcopy(base)
    added_req["components"]["schemas"]["WorkspaceCreateInput"]["properties"]["slug"] = {
        "type": "string"
    }
    added_req["components"]["schemas"]["WorkspaceCreateInput"]["required"].append(
        "slug"
    )
    issues = api_contract.diff_breaking(base, added_req)
    assert any("Added required request field 'slug'" in msg for msg in issues)

    # 2. Removed enum value in request
    narrowed_enum = copy.deepcopy(base)
    narrowed_enum["components"]["schemas"]["WorkspaceRole"]["enum"] = [
        "OWNER",
        "ADMIN",
    ]
    issues = api_contract.diff_breaking(base, narrowed_enum)
    assert any("Removed request enum value(s)" in msg for msg in issues)

    # 3. Parameter becomes required
    param_req = copy.deepcopy(base)
    param_req["paths"]["/api/v1/workspaces"]["get"]["parameters"][0]["required"] = True
    issues = api_contract.diff_breaking(base, param_req)
    assert any("Parameter 'limit' (query) became required" in msg for msg in issues)

    # 4. Parameter type changed
    param_type = copy.deepcopy(base)
    param_type["paths"]["/api/v1/workspaces"]["get"]["parameters"][0]["schema"] = {
        "type": "string"
    }
    issues = api_contract.diff_breaking(base, param_type)
    assert any("Incompatible request type change" in msg for msg in issues)


def test_diff_breaking_allows_safe_additive_changes() -> None:
    base = _sample_spec()
    cand = copy.deepcopy(base)

    # New optional request field
    cand["components"]["schemas"]["WorkspaceCreateInput"]["properties"]["slug"] = {
        "type": "string"
    }
    # New optional query parameter
    cand["paths"]["/api/v1/workspaces"]["get"]["parameters"].append(
        {
            "name": "offset",
            "in": "query",
            "required": False,
            "schema": {"type": "integer"},
        }
    )
    # New response property (even required)
    cand["components"]["schemas"]["WorkspaceItem"]["properties"]["member_count"] = {
        "type": "integer"
    }
    cand["components"]["schemas"]["WorkspaceItem"]["required"].append("member_count")
    # Nullable response property becomes non-nullable (tightening response is safe)
    cand["components"]["schemas"]["WorkspaceItem"]["properties"]["description"] = {
        "type": "string"
    }
    # New endpoint
    cand["paths"]["/api/v1/workspaces/{workspace_id}"] = {
        "get": {
            "operationId": "get_workspace",
            "parameters": [
                {
                    "name": "workspace_id",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "integer"},
                }
            ],
            "responses": {
                "200": {
                    "description": "OK",
                    "content": {
                        "application/json": {
                            "schema": {"$ref": "#/components/schemas/WorkspaceItem"}
                        }
                    },
                }
            },
        }
    }

    assert api_contract.diff_breaking(base, cand) == []


def test_diff_breaking_detects_additional_properties_value_changes() -> None:
    base = _sample_spec()
    base["components"]["schemas"]["WorkspaceItem"]["properties"]["metrics"] = {
        "type": "object",
        "additionalProperties": {"type": "number"},
    }
    base["components"]["schemas"]["WorkspaceCreateInput"]["properties"]["params"] = {
        "type": "object",
        "additionalProperties": {"type": "number"},
    }
    base["components"]["schemas"]["WorkspaceCreateInput"]["properties"]["metadata"] = {
        "type": "object",
        "additionalProperties": True,
    }

    # Identical map schemas produce zero issues
    assert api_contract.diff_breaking(base, copy.deepcopy(base)) == []

    # 1. Both dict: response Record<string, number> -> Record<string, string>
    resp_val_changed = copy.deepcopy(base)
    resp_val_changed["components"]["schemas"]["WorkspaceItem"]["properties"][
        "metrics"
    ] = {
        "type": "object",
        "additionalProperties": {"type": "string"},
    }
    issues = api_contract.diff_breaking(base, resp_val_changed)
    assert any(
        "Incompatible response type change" in msg and ".metrics[*]" in msg
        for msg in issues
    )

    # 2. Both dict: request Record<string, number> -> Record<string, integer>
    req_val_narrowed = copy.deepcopy(base)
    req_val_narrowed["components"]["schemas"]["WorkspaceCreateInput"]["properties"][
        "params"
    ] = {
        "type": "object",
        "additionalProperties": {"type": "integer"},
    }
    issues = api_contract.diff_breaking(base, req_val_narrowed)
    assert any(
        "Incompatible request type change" in msg and ".params[*]" in msg
        for msg in issues
    )

    # 3. Response dict -> True is breaking widening
    resp_widened = copy.deepcopy(base)
    resp_widened["components"]["schemas"]["WorkspaceItem"]["properties"]["metrics"] = {
        "type": "object",
        "additionalProperties": True,
    }
    issues = api_contract.diff_breaking(base, resp_widened)
    assert any(
        "Widened response additionalProperties" in msg and ".metrics[*]" in msg
        for msg in issues
    )

    # 4. Request True -> dict is breaking narrowing
    req_true_to_dict = copy.deepcopy(base)
    req_true_to_dict["components"]["schemas"]["WorkspaceCreateInput"]["properties"][
        "metadata"
    ] = {
        "type": "object",
        "additionalProperties": {"type": "string"},
    }
    issues = api_contract.diff_breaking(base, req_true_to_dict)
    assert any(
        "Narrowed request additionalProperties" in msg and ".metadata[*]" in msg
        for msg in issues
    )

    # 5. Request True -> False is breaking narrowing
    req_true_to_false = copy.deepcopy(base)
    req_true_to_false["components"]["schemas"]["WorkspaceCreateInput"]["properties"][
        "metadata"
    ] = {
        "type": "object",
        "additionalProperties": False,
    }
    issues = api_contract.diff_breaking(base, req_true_to_false)
    assert any(
        "Disallowed request additionalProperties" in msg and ".metadata[*]" in msg
        for msg in issues
    )

    # 6. Request dict -> False is breaking narrowing
    req_dict_to_false = copy.deepcopy(base)
    req_dict_to_false["components"]["schemas"]["WorkspaceCreateInput"]["properties"][
        "params"
    ] = {
        "type": "object",
        "additionalProperties": False,
    }
    issues = api_contract.diff_breaking(base, req_dict_to_false)
    assert any(
        "Disallowed request additionalProperties" in msg and ".params[*]" in msg
        for msg in issues
    )

    # 7. Safe directions: request dict -> True (widening) & response True -> dict (narrowing)
    safe_base = copy.deepcopy(base)
    safe_base["components"]["schemas"]["WorkspaceItem"]["properties"]["extra"] = {
        "type": "object",
        "additionalProperties": True,
    }
    safe_cand = copy.deepcopy(safe_base)
    safe_cand["components"]["schemas"]["WorkspaceItem"]["properties"]["extra"] = {
        "type": "object",
        "additionalProperties": {"type": "number"},
    }
    safe_cand["components"]["schemas"]["WorkspaceCreateInput"]["properties"][
        "params"
    ] = {
        "type": "object",
        "additionalProperties": True,
    }
    assert api_contract.diff_breaking(safe_base, safe_cand) == []


def test_diff_breaking_handles_recursive_ref_unions_without_recursion_error() -> None:
    base = _sample_spec()
    base["components"]["schemas"]["RecursiveAnyOf"] = {
        "anyOf": [
            {"type": "string"},
            {"$ref": "#/components/schemas/RecursiveAnyOf"},
        ]
    }
    base["components"]["schemas"]["RecursiveOneOf"] = {
        "oneOf": [
            {"type": "integer"},
            {"$ref": "#/components/schemas/RecursiveOneOf"},
        ]
    }
    base["components"]["schemas"]["RecursiveNode"] = {
        "type": "object",
        "properties": {
            "label": {"type": "string"},
            "child": {
                "anyOf": [
                    {"$ref": "#/components/schemas/RecursiveNode"},
                    {"type": "null"},
                ]
            },
        },
    }
    base["components"]["schemas"]["WorkspaceItem"]["properties"]["expr"] = {
        "$ref": "#/components/schemas/RecursiveAnyOf"
    }
    base["components"]["schemas"]["WorkspaceItem"]["properties"]["choice"] = {
        "$ref": "#/components/schemas/RecursiveOneOf"
    }
    base["components"]["schemas"]["WorkspaceItem"]["properties"]["tree"] = {
        "$ref": "#/components/schemas/RecursiveNode"
    }

    # Identical recursive schemas must terminate cleanly with zero issues
    assert api_contract.diff_breaking(base, copy.deepcopy(base)) == []

    # Breaking widening inside recursive anyOf union is still detected
    widened_expr = copy.deepcopy(base)
    widened_expr["components"]["schemas"]["RecursiveAnyOf"]["anyOf"].append(
        {"type": "boolean"}
    )
    issues = api_contract.diff_breaking(base, widened_expr)
    assert any(
        "Incompatible response type change" in msg and ".expr" in msg for msg in issues
    )

    # Breaking change inside nullable recursive object is still detected
    broken_node = copy.deepcopy(base)
    del broken_node["components"]["schemas"]["RecursiveNode"]["properties"]["label"]
    issues = api_contract.diff_breaking(base, broken_node)
    assert any(
        "Removed response property 'label'" in msg and ".tree" in msg for msg in issues
    )


def test_diff_breaking_catches_empty_schema_widening_and_narrowing() -> None:
    assert api_contract._decompose_schema({}, {}) == (False, [{}])
    assert api_contract._variant_type_name({}) == "any"

    base = _sample_spec()
    base["components"]["schemas"]["WorkspaceCreateInput"]["properties"]["payload"] = {}
    base["components"]["schemas"]["WorkspaceItem"]["properties"]["opaque"] = {}

    # 1. Response widening: string -> {} is breaking
    resp_widened = copy.deepcopy(base)
    resp_widened["components"]["schemas"]["WorkspaceItem"]["properties"]["name"] = {}
    issues = api_contract.diff_breaking(base, resp_widened)
    assert any(
        "Incompatible response type change" in msg
        and ".name" in msg
        and "['string'] -> ['any']" in msg
        for msg in issues
    )

    # 2. Request narrowing: {} -> string is breaking
    req_narrowed = copy.deepcopy(base)
    req_narrowed["components"]["schemas"]["WorkspaceCreateInput"]["properties"][
        "payload"
    ] = {"type": "string"}
    issues = api_contract.diff_breaking(base, req_narrowed)
    assert any(
        "Incompatible request type change" in msg
        and ".payload" in msg
        and "['any'] -> ['string']" in msg
        for msg in issues
    )

    # 3. Safe directions: response {} -> string, request string -> {}, and {} -> {}
    safe_cand = copy.deepcopy(base)
    safe_cand["components"]["schemas"]["WorkspaceItem"]["properties"]["opaque"] = {
        "type": "string"
    }
    safe_cand["components"]["schemas"]["WorkspaceCreateInput"]["properties"][
        "name"
    ] = {}
    assert api_contract.diff_breaking(base, safe_cand) == []
