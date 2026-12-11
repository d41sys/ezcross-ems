#!/usr/bin/env python3
"""Core Application API OpenAPI contract exporter, TypeScript generator, and checker.

Single source of truth workflow (Issue #16):
  1. ``export``   — extract canonical OpenAPI 3.1 contract for core domains to ``spec/openapi-core.json``.
  2. ``generate`` — read ONLY ``spec/openapi-core.json`` and emit ``frontend/lib/api/generated/contract.ts``.
  3. ``check``    — fail if live FastAPI OpenAPI drifts from ``spec/openapi-core.json`` or generated TS drifts.
  4. ``diff``     — run ``diff_breaking(baseline, candidate)`` and fail on breaking contract changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SPEC_PATH = REPO_ROOT / "spec" / "openapi-core.json"
DEFAULT_TS_PATH = REPO_ROOT / "frontend" / "lib" / "api" / "generated" / "contract.ts"

CORE_PATH_PREFIXES: tuple[str, ...] = (
    "/api/v1/workspaces",
    "/api/v1/environments",
    "/api/v1/datasets",
    "/api/v1/experiments",
    "/api/v1/forecast-tasks",
    "/api/v1/simulations",
    "/api/v1/comparisons",
    "/api/v1/explanations",
    "/api/v1/experiment-explanations",
)

HTTP_METHODS: tuple[str, ...] = (
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "options",
    "head",
    "trace",
)

_TS_IDENTIFIER_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


def is_core_path(path: str) -> bool:
    """Return True when ``path`` belongs to one of the core application API domains."""
    return any(
        path == prefix or path.startswith(f"{prefix}/") for prefix in CORE_PATH_PREFIXES
    )


def _collect_schema_refs(
    node: Any,
    all_schemas: dict[str, Any],
    collected: set[str],
) -> None:
    """Recursively collect transitive ``#/components/schemas/*`` references."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            name = ref.removeprefix("#/components/schemas/")
            if name not in collected:
                collected.add(name)
                if name in all_schemas:
                    _collect_schema_refs(all_schemas[name], all_schemas, collected)
        for value in node.values():
            _collect_schema_refs(value, all_schemas, collected)
    elif isinstance(node, list):
        for item in node:
            _collect_schema_refs(item, all_schemas, collected)


def _collect_security_scheme_names(node: Any, names: set[str]) -> None:
    """Collect security scheme names referenced in operation ``security`` blocks."""
    if isinstance(node, dict):
        sec = node.get("security")
        if isinstance(sec, list):
            for requirement in sec:
                if isinstance(requirement, dict):
                    names.update(requirement.keys())
        for value in node.values():
            _collect_security_scheme_names(value, names)
    elif isinstance(node, list):
        for item in node:
            _collect_security_scheme_names(item, names)


def _collect_operation_tags(paths: dict[str, Any]) -> set[str]:
    tags: set[str] = set()
    for path_item in paths.values():
        if not isinstance(path_item, dict):
            continue
        for method in HTTP_METHODS:
            op = path_item.get(method)
            if isinstance(op, dict) and isinstance(op.get("tags"), list):
                tags.update(t for t in op["tags"] if isinstance(t, str))
    return tags


def _normalize_node(node: Any, *, key_name: str | None = None) -> Any:
    """Deterministically sort dict keys and set-like OpenAPI arrays."""
    if isinstance(node, dict):
        return {k: _normalize_node(node[k], key_name=k) for k in sorted(node.keys())}
    if isinstance(node, list):
        normalized_items = [_normalize_node(item) for item in node]
        if key_name == "required" and all(isinstance(x, str) for x in normalized_items):
            return sorted(set(normalized_items))
        if key_name == "parameters" and all(
            isinstance(x, dict) for x in normalized_items
        ):
            return sorted(
                normalized_items,
                key=lambda p: (str(p.get("in", "")), str(p.get("name", ""))),
            )
        if key_name == "tags":
            if all(isinstance(x, str) for x in normalized_items):
                return sorted(set(normalized_items))
            if all(isinstance(x, dict) for x in normalized_items):
                return sorted(normalized_items, key=lambda t: str(t.get("name", "")))
        return normalized_items
    return node


def extract_core_openapi(full_spec: dict[str, Any]) -> dict[str, Any]:
    """Scope a full OpenAPI 3.1 spec to core domains + transitive ``$ref`` schemas."""
    raw_paths = full_spec.get("paths", {})
    core_paths = {
        path: raw_paths[path] for path in sorted(raw_paths) if is_core_path(path)
    }

    raw_components = full_spec.get("components", {})
    all_schemas = raw_components.get("schemas", {})
    referenced_schemas: set[str] = set()
    _collect_schema_refs(core_paths, all_schemas, referenced_schemas)

    scoped_schemas = {
        name: all_schemas[name]
        for name in sorted(referenced_schemas)
        if name in all_schemas
    }

    components: dict[str, Any] = {"schemas": scoped_schemas}

    all_security_schemes = raw_components.get("securitySchemes", {})
    used_security_schemes: set[str] = set()
    _collect_security_scheme_names(core_paths, used_security_schemes)
    scoped_security_schemes = {
        name: all_security_schemes[name]
        for name in sorted(used_security_schemes)
        if name in all_security_schemes
    }
    if scoped_security_schemes:
        components["securitySchemes"] = scoped_security_schemes

    scoped: dict[str, Any] = {
        "openapi": full_spec.get("openapi", "3.1.0"),
        "info": full_spec.get("info", {}),
        "paths": core_paths,
        "components": components,
    }

    used_tags = _collect_operation_tags(core_paths)
    raw_tags = full_spec.get("tags")
    if isinstance(raw_tags, list) and used_tags:
        scoped_tags = [
            tag
            for tag in raw_tags
            if isinstance(tag, dict) and tag.get("name") in used_tags
        ]
        if scoped_tags:
            scoped["tags"] = scoped_tags

    normalized: dict[str, Any] = _normalize_node(scoped)
    return normalized


def serialize_openapi(spec: dict[str, Any]) -> str:
    """Serialize an OpenAPI spec dict to canonical, deterministic JSON."""
    return json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def compute_sha256(text: str) -> str:
    """Compute hex SHA-256 digest for UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_live_core_openapi() -> dict[str, Any]:
    """Import FastAPI ``app`` from ``backend/`` and extract the core OpenAPI contract."""
    backend_dir = str(REPO_ROOT / "backend")
    engine_dir = str(REPO_ROOT / "packages" / "ezcross-engine")
    metalearn_dir = str(REPO_ROOT / "packages" / "metalearn")
    for entry in (metalearn_dir, engine_dir, backend_dir):
        if entry not in sys.path:
            sys.path.insert(0, entry)

    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_contract",
    )
    os.environ.setdefault(
        "SECRET_KEY",
        "contract-export-placeholder-key-0123456789abcdef",
    )

    from app.main import app  # noqa: PLC0415

    return extract_core_openapi(app.openapi())


# ─── TypeScript Code Generator ───────────────────────────────────────────────


def _ts_string_literal(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f"'{escaped}'"


def _ts_literal(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return _ts_string_literal(value)
    return "unknown"


def _ts_prop_key(name: str) -> str:
    if _TS_IDENTIFIER_RE.match(name):
        return name
    return _ts_string_literal(name)


def _needs_parens_for_array(ts_type: str) -> bool:
    return " | " in ts_type or " & " in ts_type or "\n" in ts_type


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _render_object_body(
    properties: dict[str, Any],
    required: set[str],
    indent: int,
) -> str:
    pad = "  " * indent
    inner_pad = "  " * (indent + 1)
    lines: list[str] = ["{"]
    for prop_name in sorted(properties.keys()):
        prop_schema = properties[prop_name]
        opt = "" if prop_name in required else "?"
        prop_ts = schema_to_ts(prop_schema, indent + 1)
        lines.append(f"{inner_pad}{_ts_prop_key(prop_name)}{opt}: {prop_ts}")
    lines.append(f"{pad}}}")
    return "\n".join(lines)


def _render_primitive_type(schema: dict[str, Any], type_name: str, indent: int) -> str:
    if type_name == "null":
        return "null"
    if type_name == "string":
        return "string"
    if type_name in ("integer", "number"):
        return "number"
    if type_name == "boolean":
        return "boolean"
    if type_name == "array":
        prefix_items = schema.get("prefixItems")
        if isinstance(prefix_items, list) and prefix_items:
            tuple_parts = [schema_to_ts(item, indent) for item in prefix_items]
            rest_items = schema.get("items")
            if isinstance(rest_items, dict):
                rest_ts = schema_to_ts(rest_items, indent)
                if _needs_parens_for_array(rest_ts):
                    tuple_parts.append(f"...Array<{rest_ts}>")
                else:
                    tuple_parts.append(f"...{rest_ts}[]")
            return f"[{', '.join(tuple_parts)}]"
        items = schema.get("items")
        if isinstance(items, dict):
            item_ts = schema_to_ts(items, indent)
            if _needs_parens_for_array(item_ts):
                return f"Array<{item_ts}>"
            return f"{item_ts}[]"
        return "unknown[]"
    if type_name == "object":
        return _render_object_schema(schema, indent)
    return "unknown"


def _render_object_schema(schema: dict[str, Any], indent: int) -> str:
    properties = schema.get("properties")
    additional = schema.get("additionalProperties")

    if isinstance(properties, dict) and len(properties) > 0:
        required = set(schema.get("required", []))
        body = _render_object_body(properties, required, indent)
        if additional is True:
            return f"{body} & Record<string, unknown>"
        if isinstance(additional, dict):
            ap_ts = schema_to_ts(additional, indent)
            return f"{body} & Record<string, {ap_ts}>"
        return body

    if isinstance(additional, dict):
        ap_ts = schema_to_ts(additional, indent)
        return f"Record<string, {ap_ts}>"
    return "Record<string, unknown>"


def schema_to_ts(schema: Any, indent: int = 0) -> str:
    """Convert an OpenAPI 3.1 / JSON Schema node into strict TypeScript syntax."""
    if not isinstance(schema, dict) or not schema:
        return "unknown"

    nullable = schema.get("nullable") is True

    def _with_nullable(rendered: str) -> str:
        if not nullable:
            return rendered
        parts = [p.strip() for p in rendered.split("|")]
        if "null" in parts:
            return rendered
        if " & " in rendered:
            return f"({rendered}) | null"
        return f"{rendered} | null"

    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
        return _with_nullable(ref.removeprefix("#/components/schemas/"))

    if "const" in schema:
        return _with_nullable(_ts_literal(schema["const"]))

    if "enum" in schema and isinstance(schema["enum"], list) and schema["enum"]:
        literals = _dedupe_preserve_order([_ts_literal(v) for v in schema["enum"]])
        return _with_nullable(" | ".join(literals))

    for union_key in ("anyOf", "oneOf"):
        variants = schema.get(union_key)
        if isinstance(variants, list) and variants:
            rendered_variants: list[str] = []
            for variant in variants:
                piece = schema_to_ts(variant, indent)
                if " & " in piece and "\n" not in piece:
                    piece = f"({piece})"
                rendered_variants.append(piece)
            deduped = _dedupe_preserve_order(rendered_variants)
            return _with_nullable(" | ".join(deduped))

    all_of = schema.get("allOf")
    if isinstance(all_of, list) and all_of:
        rendered_parts: list[str] = []
        for sub in all_of:
            piece = schema_to_ts(sub, indent)
            if " | " in piece and "\n" not in piece:
                piece = f"({piece})"
            rendered_parts.append(piece)
        deduped = _dedupe_preserve_order(rendered_parts)
        return _with_nullable(" & ".join(deduped))

    schema_type = schema.get("type")
    if isinstance(schema_type, list) and schema_type:
        rendered_types = _dedupe_preserve_order(
            [_render_primitive_type(schema, t, indent) for t in schema_type]
        )
        return _with_nullable(" | ".join(rendered_types))

    if isinstance(schema_type, str):
        return _with_nullable(_render_primitive_type(schema, schema_type, indent))

    if "properties" in schema or "additionalProperties" in schema:
        return _with_nullable(_render_object_schema(schema, indent))

    if "items" in schema or "prefixItems" in schema:
        return _with_nullable(_render_primitive_type(schema, "array", indent))

    return _with_nullable("unknown")


def _emit_component_schema(name: str, schema: dict[str, Any]) -> str:
    """Emit a top-level ``export interface`` or ``export type`` declaration."""
    is_plain_object = (
        schema.get("type") == "object"
        and isinstance(schema.get("properties"), dict)
        and len(schema["properties"]) > 0
        and not schema.get("additionalProperties")
        and "anyOf" not in schema
        and "oneOf" not in schema
        and "allOf" not in schema
        and "enum" not in schema
        and "const" not in schema
        and schema.get("nullable") is not True
    )
    if is_plain_object:
        required = set(schema.get("required", []))
        body = _render_object_body(schema["properties"], required, indent=0)
        return f"export interface {name} {body}"

    ts_expr = schema_to_ts(schema, indent=0)
    return f"export type {name} = {ts_expr}"


def _operation_request_body_ts(op: dict[str, Any], indent: int) -> str:
    rb = op.get("requestBody")
    if not isinstance(rb, dict):
        return "never"
    content = rb.get("content")
    if not isinstance(content, dict) or not content:
        return "never"

    selected_schema: Any = None
    for preferred in ("application/json", "multipart/form-data"):
        if preferred in content and isinstance(content[preferred], dict):
            selected_schema = content[preferred].get("schema")
            break
    if selected_schema is None:
        first_media = content[sorted(content.keys())[0]]
        if isinstance(first_media, dict):
            selected_schema = first_media.get("schema")

    if selected_schema is None:
        return "unknown"
    body_ts = schema_to_ts(selected_schema, indent)
    if rb.get("required") is not True and "undefined" not in body_ts:
        return f"{body_ts} | undefined"
    return body_ts


def _operation_response_ts(resp: dict[str, Any], indent: int) -> str:
    content = resp.get("content")
    if not isinstance(content, dict) or not content:
        return "void"

    selected_schema: Any = None
    if "application/json" in content and isinstance(content["application/json"], dict):
        selected_schema = content["application/json"].get("schema")
    else:
        for media_type in sorted(content.keys()):
            if media_type.endswith("+json") and isinstance(content[media_type], dict):
                selected_schema = content[media_type].get("schema")
                break
        if selected_schema is None:
            first_media = content[sorted(content.keys())[0]]
            if isinstance(first_media, dict):
                selected_schema = first_media.get("schema")

    if selected_schema is None:
        return "unknown"
    return schema_to_ts(selected_schema, indent)


def _render_parameters_block(
    path_item: dict[str, Any],
    op: dict[str, Any],
    indent: int,
) -> str:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for source in (path_item.get("parameters", []), op.get("parameters", [])):
        if not isinstance(source, list):
            continue
        for param in source:
            if isinstance(param, dict) and "in" in param and "name" in param:
                merged[(str(param["in"]), str(param["name"]))] = param

    grouped: dict[str, list[dict[str, Any]]] = {"path": [], "query": [], "header": []}
    for (loc, _name), param in sorted(merged.items()):
        if loc in grouped:
            grouped[loc].append(param)

    pad = "  " * indent
    inner_pad = "  " * (indent + 1)
    lines = ["{"]
    for loc in ("path", "query", "header"):
        params = grouped[loc]
        if not params:
            lines.append(f"{inner_pad}{loc}: never")
            continue
        param_pad = "  " * (indent + 2)
        lines.append(f"{inner_pad}{loc}: {{")
        for param in params:
            pname = str(param["name"])
            is_req = param.get("required") is True or loc == "path"
            opt = "" if is_req else "?"
            pschema = param.get("schema", {})
            pts = schema_to_ts(pschema, indent + 2)
            lines.append(f"{param_pad}{_ts_prop_key(pname)}{opt}: {pts}")
        lines.append(f"{inner_pad}}}")
    lines.append(f"{pad}}}")
    return "\n".join(lines)


def _operation_id(path: str, method: str, op: dict[str, Any]) -> str:
    op_id = op.get("operationId")
    if isinstance(op_id, str) and op_id:
        return op_id
    slug = re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_")
    return f"{method}_{slug}"


def generate_typescript_from_spec(spec: dict[str, Any], spec_sha256: str) -> str:
    """Generate strict, zero-import TypeScript declarations solely from an OpenAPI spec."""
    lines: list[str] = [
        "// AUTO-GENERATED FILE — DO NOT EDIT DIRECTLY.",
        "// Source of truth: spec/openapi-core.json",
        "// Generator: scripts/api_contract.py generate",
        f"// Contract SHA-256: {spec_sha256}",
        "",
        f"export const OPENAPI_CONTRACT_SHA256 = '{spec_sha256}' as const",
        "",
        "// ─── Component Schemas ──────────────────────────────────────────────────────",
        "",
    ]

    schemas = spec.get("components", {}).get("schemas", {})
    for name in sorted(schemas.keys()):
        schema = schemas[name]
        if isinstance(schema, dict):
            lines.append(_emit_component_schema(name, schema))
            lines.append("")

    # Build operations map and paths map
    paths = spec.get("paths", {})
    operations_entries: list[tuple[str, str, str, dict[str, Any], dict[str, Any]]] = []
    path_methods: dict[str, list[tuple[str, str]]] = {}

    for path in sorted(paths.keys()):
        path_item = paths[path]
        if not isinstance(path_item, dict):
            continue
        method_list: list[tuple[str, str]] = []
        for method in HTTP_METHODS:
            op = path_item.get(method)
            if not isinstance(op, dict):
                continue
            op_id = _operation_id(path, method, op)
            operations_entries.append((op_id, path, method, path_item, op))
            method_list.append((method, op_id))
        if method_list:
            path_methods[path] = method_list

    operations_entries.sort(key=lambda item: item[0])

    lines.append(
        "// ─── Operations ─────────────────────────────────────────────────────────────"
    )
    lines.append("")
    lines.append("export interface ApiOperations {")
    for op_id, path, method, path_item, op in operations_entries:
        params_ts = _render_parameters_block(path_item, op, indent=2)
        req_ts = _operation_request_body_ts(op, indent=2)
        responses = op.get("responses", {})
        resp_lines: list[str] = ["{"]
        if isinstance(responses, dict) and responses:
            for code in sorted(responses.keys()):
                resp_obj = responses[code]
                resp_ts = (
                    _operation_response_ts(resp_obj, indent=3)
                    if isinstance(resp_obj, dict)
                    else "unknown"
                )
                code_key = code if code.isdigit() else _ts_string_literal(code)
                resp_lines.append(f"      {code_key}: {resp_ts}")
        else:
            resp_lines.append("      200: unknown")
        resp_lines.append("    }")
        resp_block = "\n".join(resp_lines)

        lines.append(f"  {_ts_prop_key(op_id)}: {{")
        lines.append(f"    path: {_ts_string_literal(path)}")
        lines.append(f"    method: {_ts_string_literal(method)}")
        lines.append(f"    parameters: {params_ts}")
        lines.append(f"    requestBody: {req_ts}")
        lines.append(f"    responses: {resp_block}")
        lines.append("  }")
    lines.append("}")
    lines.append("")

    lines.append(
        "// ─── Paths ──────────────────────────────────────────────────────────────────"
    )
    lines.append("")
    lines.append("export interface ApiPaths {")
    for path in sorted(path_methods.keys()):
        lines.append(f"  {_ts_string_literal(path)}: {{")
        for method, op_id in path_methods[path]:
            lines.append(f"    {method}: ApiOperations[{_ts_string_literal(op_id)}]")
        lines.append("  }")
    lines.append("}")
    lines.append("")

    return "\n".join(lines)


# ─── Breaking-Change Detector ────────────────────────────────────────────────


def _resolve_schema(
    schema: Any,
    spec: dict[str, Any],
    seen: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Resolve ``$ref`` and merge ``allOf`` subschemas with cycle protection."""
    if not isinstance(schema, dict):
        return {}

    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
        name = ref.removeprefix("#/components/schemas/")
        if name in seen:
            return {"$cyclic_ref": name}
        target = spec.get("components", {}).get("schemas", {}).get(name)
        if isinstance(target, dict):
            resolved = _resolve_schema(target, spec, seen | {name})
            if schema.get("nullable") is True:
                return {**resolved, "nullable": True}
            return resolved
        return {}

    all_of = schema.get("allOf")
    if isinstance(all_of, list) and all_of:
        merged_props: dict[str, Any] = {}
        merged_req: set[str] = set()
        merged: dict[str, Any] = {}
        for sub in all_of:
            rsub = _resolve_schema(sub, spec, seen)
            if isinstance(rsub.get("properties"), dict):
                merged_props.update(rsub["properties"])
            if isinstance(rsub.get("required"), list):
                merged_req.update(rsub["required"])
            for k, v in rsub.items():
                if k not in ("properties", "required", "allOf"):
                    merged[k] = v
        if merged_props:
            merged["type"] = "object"
            merged["properties"] = merged_props
        if merged_req:
            merged["required"] = sorted(merged_req)
        if schema.get("nullable") is True:
            merged["nullable"] = True
        return merged

    return schema


def _decompose_schema(
    schema: Any,
    spec: dict[str, Any],
    seen: frozenset[str] = frozenset(),
) -> tuple[bool, list[dict[str, Any]]]:
    """Return ``(is_nullable, non_null_variants)`` for an OpenAPI 3.0/3.1 schema."""
    if not isinstance(schema, dict):
        return False, []

    next_seen = seen
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
        ref_name = ref.removeprefix("#/components/schemas/")
        if ref_name in seen:
            return schema.get("nullable") is True, [{"$cyclic_ref": ref_name}]
        next_seen = seen | {ref_name}
        target = spec.get("components", {}).get("schemas", {}).get(ref_name)
        if not isinstance(target, dict):
            return schema.get("nullable") is True, [{}]
        sub_null, sub_variants = _decompose_schema(target, spec, next_seen)
        return (schema.get("nullable") is True) or sub_null, sub_variants

    resolved = _resolve_schema(schema, spec, next_seen)
    if not resolved:
        return False, [{}]

    nullable = resolved.get("nullable") is True

    for union_key in ("anyOf", "oneOf"):
        variants = resolved.get(union_key)
        if isinstance(variants, list) and variants:
            non_null: list[dict[str, Any]] = []
            for variant in variants:
                sub_null, sub_variants = _decompose_schema(variant, spec, next_seen)
                nullable = nullable or sub_null
                non_null.extend(sub_variants)
            return nullable, non_null

    schema_type = resolved.get("type")
    if schema_type == "null":
        return True, []
    if isinstance(schema_type, list):
        non_null = []
        for t in schema_type:
            if t == "null":
                nullable = True
            else:
                non_null.append({**resolved, "type": t})
        return nullable, non_null

    if "const" in resolved and resolved["const"] is None:
        return True, []

    if "enum" in resolved and isinstance(resolved["enum"], list):
        non_null_vals = [v for v in resolved["enum"] if v is not None]
        if len(non_null_vals) != len(resolved["enum"]):
            nullable = True
        if not non_null_vals:
            return True, []
        return nullable, [{**resolved, "enum": non_null_vals}]

    return nullable, [resolved]


def _variant_type_name(variant: dict[str, Any]) -> str:
    if "$cyclic_ref" in variant:
        return f"ref:{variant['$cyclic_ref']}"
    if "const" in variant:
        val = variant["const"]
        if isinstance(val, bool):
            return "boolean"
        if isinstance(val, int):
            return "integer"
        if isinstance(val, float):
            return "number"
        if isinstance(val, str):
            return "string"
        if isinstance(val, list):
            return "array"
        if isinstance(val, dict):
            return "object"
        return "any"
    if isinstance(variant.get("type"), str):
        return str(variant["type"])
    if "properties" in variant or "additionalProperties" in variant:
        return "object"
    if "items" in variant or "prefixItems" in variant:
        return "array"
    if "enum" in variant and isinstance(variant["enum"], list) and variant["enum"]:
        first = variant["enum"][0]
        if isinstance(first, bool):
            return "boolean"
        if isinstance(first, int):
            return "integer"
        if isinstance(first, float):
            return "number"
        if isinstance(first, str):
            return "string"
    return "any"


def _extract_enum_values(variants: list[dict[str, Any]]) -> list[Any] | None:
    """Return closed set of allowed literal values if all variants constrain enum/const."""
    if not variants:
        return None
    values: list[Any] = []
    for variant in variants:
        if "const" in variant:
            values.append(variant["const"])
        elif "enum" in variant and isinstance(variant["enum"], list):
            values.extend(variant["enum"])
        else:
            return None
    return values


def _extract_non_null_ref(schema: Any) -> str | None:
    """Return the single ``$ref`` inside a schema or nullable ``anyOf``/``oneOf``."""
    if not isinstance(schema, dict):
        return None
    ref = schema.get("$ref")
    if isinstance(ref, str):
        return ref
    for union_key in ("anyOf", "oneOf"):
        variants = schema.get(union_key)
        if isinstance(variants, list):
            non_null_refs: list[str] = []
            for variant in variants:
                if isinstance(variant, dict) and variant.get("type") == "null":
                    continue
                sub_ref = _extract_non_null_ref(variant)
                if sub_ref is None:
                    return None
                non_null_refs.append(sub_ref)
            if len(non_null_refs) == 1:
                return non_null_refs[0]
    return None


def _compare_schemas(
    base_schema: Any,
    cand_schema: Any,
    base_spec: dict[str, Any],
    cand_spec: dict[str, Any],
    *,
    location: str,
    mode: str,
    issues: list[str],
    visited: frozenset[tuple[str, str]] = frozenset(),
) -> None:
    """Compare baseline and candidate schemas in ``'response'`` or ``'request'`` mode."""
    base_nullable, base_variants = _decompose_schema(base_schema, base_spec)
    cand_nullable, cand_variants = _decompose_schema(cand_schema, cand_spec)

    if mode == "response" and not base_nullable and cand_nullable:
        issues.append(f"Newly nullable response field at {location}")
    if mode == "request" and base_nullable and not cand_nullable:
        issues.append(f"Request field no longer accepts null at {location}")

    if not base_variants or not cand_variants:
        return

    base_types = {_variant_type_name(v) for v in base_variants}
    cand_types = {_variant_type_name(v) for v in cand_variants}

    if mode == "response":
        if "any" not in base_types:
            incompatible = cand_types - base_types
            if incompatible:
                issues.append(
                    f"Incompatible response type change at {location}: "
                    f"{sorted(base_types)} -> {sorted(cand_types)}"
                )
                return
    else:
        if "any" not in cand_types:
            missing_types: set[str] = set()
            for bt in base_types:
                if bt == "any":
                    missing_types.add(bt)
                elif bt in cand_types:
                    continue
                elif bt == "integer" and "number" in cand_types:
                    # Widening integer -> number in a request is backwards-compatible.
                    continue
                else:
                    missing_types.add(bt)
            if missing_types:
                issues.append(
                    f"Incompatible request type change at {location}: "
                    f"{sorted(base_types)} -> {sorted(cand_types)}"
                )
                return

    # Enum / literal checks
    base_enum = _extract_enum_values(base_variants)
    cand_enum = _extract_enum_values(cand_variants)
    if mode == "request" and base_enum is not None:
        if cand_enum is not None:
            removed = [v for v in base_enum if v not in cand_enum]
            if removed:
                issues.append(
                    f"Removed request enum value(s) {removed!r} at {location}"
                )
    elif mode == "response" and base_enum is not None:
        if cand_enum is None:
            issues.append(f"Response enum constraint removed (widened) at {location}")
        else:
            added = [v for v in cand_enum if v not in base_enum]
            if added:
                issues.append(
                    f"Added unexpected response enum value(s) {added!r} at {location}"
                )

    base_ref = _extract_non_null_ref(base_schema)
    cand_ref = _extract_non_null_ref(cand_schema)
    if isinstance(base_ref, str) and isinstance(cand_ref, str):
        pair = (base_ref, cand_ref)
        if pair in visited:
            return
        visited = visited | {pair}

    # Object property checks (when single object variant on both sides)
    base_objs = [v for v in base_variants if _variant_type_name(v) == "object"]
    cand_objs = [v for v in cand_variants if _variant_type_name(v) == "object"]
    if len(base_objs) == 1 and len(cand_objs) == 1:
        base_obj = base_objs[0]
        cand_obj = cand_objs[0]
        base_props = base_obj.get("properties")
        cand_props = cand_obj.get("properties")
        base_req = set(base_obj.get("required", []))
        cand_req = set(cand_obj.get("required", []))

        if isinstance(base_props, dict) and isinstance(cand_props, dict):
            if mode == "response":
                for prop_name in sorted(base_props.keys()):
                    if prop_name not in cand_props:
                        issues.append(
                            f"Removed response property '{prop_name}' at {location}"
                        )
                    else:
                        if prop_name in base_req and prop_name not in cand_req:
                            issues.append(
                                f"Removed required response field '{prop_name}' at {location}"
                            )
                        _compare_schemas(
                            base_props[prop_name],
                            cand_props[prop_name],
                            base_spec,
                            cand_spec,
                            location=f"{location}.{prop_name}",
                            mode=mode,
                            issues=issues,
                            visited=visited,
                        )
            else:
                for req_name in sorted(cand_req - base_req):
                    issues.append(
                        f"Added required request field '{req_name}' at {location}"
                    )
                for prop_name in sorted(base_props.keys()):
                    if prop_name not in cand_props:
                        if cand_obj.get("additionalProperties") is not True:
                            issues.append(
                                f"Removed request property '{prop_name}' at {location}"
                            )
                    else:
                        _compare_schemas(
                            base_props[prop_name],
                            cand_props[prop_name],
                            base_spec,
                            cand_spec,
                            location=f"{location}.{prop_name}",
                            mode=mode,
                            issues=issues,
                            visited=visited,
                        )

        base_ap = base_obj.get("additionalProperties")
        cand_ap = cand_obj.get("additionalProperties")
        if isinstance(base_ap, dict) and isinstance(cand_ap, dict):
            _compare_schemas(
                base_ap,
                cand_ap,
                base_spec,
                cand_spec,
                location=f"{location}[*]",
                mode=mode,
                issues=issues,
                visited=visited,
            )
        elif mode == "response":
            if isinstance(base_ap, dict) and cand_ap is True:
                _, base_ap_variants = _decompose_schema(base_ap, base_spec)
                base_ap_types = {_variant_type_name(v) for v in base_ap_variants}
                if "any" not in base_ap_types:
                    issues.append(
                        f"Widened response additionalProperties from "
                        f"{sorted(base_ap_types)} to unrestricted at {location}[*]"
                    )
        else:
            if base_ap is True and cand_ap is False:
                issues.append(
                    f"Disallowed request additionalProperties at {location}[*]"
                )
            elif base_ap is True and isinstance(cand_ap, dict):
                _, cand_ap_variants = _decompose_schema(cand_ap, cand_spec)
                cand_ap_types = {_variant_type_name(v) for v in cand_ap_variants}
                if "any" not in cand_ap_types:
                    issues.append(
                        f"Narrowed request additionalProperties from unrestricted to "
                        f"{sorted(cand_ap_types)} at {location}[*]"
                    )
            elif isinstance(base_ap, dict) and cand_ap is False:
                issues.append(
                    f"Disallowed request additionalProperties at {location}[*]"
                )

    # Array items / prefixItems checks
    base_arrs = [v for v in base_variants if _variant_type_name(v) == "array"]
    cand_arrs = [v for v in cand_variants if _variant_type_name(v) == "array"]
    if len(base_arrs) == 1 and len(cand_arrs) == 1:
        base_arr = base_arrs[0]
        cand_arr = cand_arrs[0]
        if isinstance(base_arr.get("items"), dict) and isinstance(
            cand_arr.get("items"), dict
        ):
            _compare_schemas(
                base_arr["items"],
                cand_arr["items"],
                base_spec,
                cand_spec,
                location=f"{location}[]",
                mode=mode,
                issues=issues,
                visited=visited,
            )
        base_prefix = base_arr.get("prefixItems")
        cand_prefix = cand_arr.get("prefixItems")
        if isinstance(base_prefix, list):
            if not isinstance(cand_prefix, list) or len(cand_prefix) != len(
                base_prefix
            ):
                issues.append(f"Changed tuple shape at {location}")
            else:
                for idx, (bp, cp) in enumerate(zip(base_prefix, cand_prefix)):
                    _compare_schemas(
                        bp,
                        cp,
                        base_spec,
                        cand_spec,
                        location=f"{location}[{idx}]",
                        mode=mode,
                        issues=issues,
                        visited=visited,
                    )


def _index_parameters(
    path_item: dict[str, Any],
    op: dict[str, Any],
) -> dict[tuple[str, str], dict[str, Any]]:
    params: dict[tuple[str, str], dict[str, Any]] = {}
    for source in (path_item.get("parameters", []), op.get("parameters", [])):
        if not isinstance(source, list):
            continue
        for param in source:
            if isinstance(param, dict) and "in" in param and "name" in param:
                params[(str(param["in"]), str(param["name"]))] = param
    return params


def diff_breaking(
    baseline_spec: dict[str, Any],
    candidate_spec: dict[str, Any],
) -> list[str]:
    """Detect breaking OpenAPI contract changes from ``baseline_spec`` to ``candidate_spec``."""
    issues: list[str] = []
    base_paths = baseline_spec.get("paths", {})
    cand_paths = candidate_spec.get("paths", {})

    for path in sorted(base_paths.keys()):
        if path not in cand_paths:
            issues.append(f"Removed path: {path}")
            continue

        base_item = base_paths[path]
        cand_item = cand_paths[path]
        if not isinstance(base_item, dict) or not isinstance(cand_item, dict):
            continue

        for method in HTTP_METHODS:
            if method not in base_item:
                continue
            op_label = f"{method.upper()} {path}"
            if method not in cand_item:
                issues.append(f"Removed operation: {op_label}")
                continue

            base_op = base_item[method]
            cand_op = cand_item[method]
            if not isinstance(base_op, dict) or not isinstance(cand_op, dict):
                continue

            # 1. Parameters
            base_params = _index_parameters(base_item, base_op)
            cand_params = _index_parameters(cand_item, cand_op)

            for (loc, name), base_param in sorted(base_params.items()):
                if (loc, name) not in cand_params:
                    issues.append(f"Removed parameter '{name}' ({loc}) in {op_label}")
                    continue
                cand_param = cand_params[(loc, name)]
                base_req = base_param.get("required") is True or loc == "path"
                cand_req = cand_param.get("required") is True or loc == "path"
                if not base_req and cand_req:
                    issues.append(
                        f"Parameter '{name}' ({loc}) became required in {op_label}"
                    )
                _compare_schemas(
                    base_param.get("schema", {}),
                    cand_param.get("schema", {}),
                    baseline_spec,
                    candidate_spec,
                    location=f"{op_label} param {loc}.{name}",
                    mode="request",
                    issues=issues,
                )

            for (loc, name), cand_param in sorted(cand_params.items()):
                if (loc, name) not in base_params:
                    if cand_param.get("required") is True or loc == "path":
                        issues.append(
                            f"Added required parameter '{name}' ({loc}) in {op_label}"
                        )

            # 2. Request body
            base_rb = base_op.get("requestBody")
            cand_rb = cand_op.get("requestBody")
            if base_rb is None and isinstance(cand_rb, dict):
                if cand_rb.get("required") is True:
                    issues.append(f"Added required request body in {op_label}")
            elif isinstance(base_rb, dict):
                if not isinstance(cand_rb, dict):
                    issues.append(f"Removed request body in {op_label}")
                else:
                    if base_rb.get("required") is not True and (
                        cand_rb.get("required") is True
                    ):
                        issues.append(f"Request body became required in {op_label}")
                    base_content = base_rb.get("content", {})
                    cand_content = cand_rb.get("content", {})
                    if isinstance(base_content, dict) and isinstance(
                        cand_content, dict
                    ):
                        for media_type in sorted(base_content.keys()):
                            if media_type not in cand_content:
                                issues.append(
                                    f"Removed request content type '{media_type}' in {op_label}"
                                )
                                continue
                            _compare_schemas(
                                base_content[media_type].get("schema", {}),
                                cand_content[media_type].get("schema", {}),
                                baseline_spec,
                                candidate_spec,
                                location=f"{op_label} request[{media_type}]",
                                mode="request",
                                issues=issues,
                            )

            # 3. 2xx JSON responses
            base_responses = base_op.get("responses", {})
            cand_responses = cand_op.get("responses", {})
            if isinstance(base_responses, dict) and isinstance(cand_responses, dict):
                for status_code in sorted(base_responses.keys()):
                    if not str(status_code).startswith("2"):
                        continue
                    if status_code not in cand_responses:
                        issues.append(f"Removed {status_code} response in {op_label}")
                        continue
                    base_resp = base_responses[status_code]
                    cand_resp = cand_responses[status_code]
                    if not isinstance(base_resp, dict) or not isinstance(
                        cand_resp, dict
                    ):
                        continue
                    base_content = base_resp.get("content", {})
                    cand_content = cand_resp.get("content", {})
                    if not isinstance(base_content, dict):
                        continue
                    for media_type in sorted(base_content.keys()):
                        if not (
                            media_type == "application/json"
                            or media_type.endswith("+json")
                        ):
                            continue
                        if not isinstance(cand_content, dict) or (
                            media_type not in cand_content
                        ):
                            issues.append(
                                f"Removed response content type '{media_type}' "
                                f"for {status_code} in {op_label}"
                            )
                            continue
                        _compare_schemas(
                            base_content[media_type].get("schema", {}),
                            cand_content[media_type].get("schema", {}),
                            baseline_spec,
                            candidate_spec,
                            location=f"{op_label} response[{status_code}][{media_type}]",
                            mode="response",
                            issues=issues,
                        )

    return issues


# ─── CLI Commands ────────────────────────────────────────────────────────────


def cmd_export(spec_path: Path) -> int:
    spec = load_live_core_openapi()
    serialized = serialize_openapi(spec)
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(serialized, encoding="utf-8")
    print(
        f"Exported {len(spec['paths'])} paths and "
        f"{len(spec['components']['schemas'])} schemas to {spec_path}"
    )
    return 0


def cmd_generate(spec_path: Path, ts_path: Path) -> int:
    raw_spec = spec_path.read_text(encoding="utf-8")
    spec = json.loads(raw_spec)
    digest = compute_sha256(raw_spec)
    ts_code = generate_typescript_from_spec(spec, digest)
    ts_path.parent.mkdir(parents=True, exist_ok=True)
    ts_path.write_text(ts_code, encoding="utf-8")
    print(
        f"Generated {ts_path} from {spec_path} "
        f"(sha256={digest[:12]}..., {len(ts_code.splitlines())} lines)"
    )
    return 0


def cmd_check(spec_path: Path, ts_path: Path) -> int:
    errors: list[str] = []

    live_spec = load_live_core_openapi()
    expected_json = serialize_openapi(live_spec)

    if not spec_path.exists():
        errors.append(f"Missing committed OpenAPI contract: {spec_path}")
        committed_json = ""
    else:
        committed_json = spec_path.read_text(encoding="utf-8")
        if committed_json != expected_json:
            errors.append(
                f"OpenAPI contract drift detected in {spec_path}. "
                "Run: python scripts/api_contract.py export && "
                "python scripts/api_contract.py generate"
            )

    if committed_json:
        committed_spec = json.loads(committed_json)
        digest = compute_sha256(committed_json)
        expected_ts = generate_typescript_from_spec(committed_spec, digest)
        if not ts_path.exists():
            errors.append(f"Missing generated TypeScript contract: {ts_path}")
        else:
            actual_ts = ts_path.read_text(encoding="utf-8")
            if actual_ts != expected_ts:
                errors.append(
                    f"Generated TypeScript drift detected in {ts_path}. "
                    "Run: python scripts/api_contract.py generate"
                )

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(f"OK: {spec_path} and {ts_path} are in sync with live FastAPI OpenAPI.")
    return 0


def cmd_diff(baseline_path: Path, candidate_path: Path) -> int:
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    breaking = diff_breaking(baseline, candidate)
    if breaking:
        print(
            f"Found {len(breaking)} breaking OpenAPI contract change(s):",
            file=sys.stderr,
        )
        for item in breaking:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("OK: No breaking OpenAPI contract changes detected.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export, generate, check, and diff the core Application API contract."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_export = sub.add_parser("export", help="Export core OpenAPI 3.1 contract JSON.")
    p_export.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_SPEC_PATH,
        help="Path to write openapi-core.json",
    )

    p_gen = sub.add_parser(
        "generate",
        help="Generate TypeScript types solely from openapi-core.json.",
    )
    p_gen.add_argument(
        "--spec",
        type=Path,
        default=DEFAULT_SPEC_PATH,
        help="Path to openapi-core.json",
    )
    p_gen.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_TS_PATH,
        help="Path to write generated TypeScript contract",
    )

    p_check = sub.add_parser(
        "check",
        help="Verify zero drift between FastAPI, openapi-core.json, and contract.ts.",
    )
    p_check.add_argument(
        "--spec",
        type=Path,
        default=DEFAULT_SPEC_PATH,
        help="Path to openapi-core.json",
    )
    p_check.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_TS_PATH,
        help="Path to generated TypeScript contract",
    )

    p_diff = sub.add_parser(
        "diff",
        help="Check two OpenAPI specs for breaking changes.",
    )
    p_diff.add_argument("baseline", type=Path, help="Baseline OpenAPI JSON file")
    p_diff.add_argument("candidate", type=Path, help="Candidate OpenAPI JSON file")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "export":
        return cmd_export(args.output)
    if args.command == "generate":
        return cmd_generate(args.spec, args.output)
    if args.command == "check":
        return cmd_check(args.spec, args.output)
    if args.command == "diff":
        return cmd_diff(args.baseline, args.candidate)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
