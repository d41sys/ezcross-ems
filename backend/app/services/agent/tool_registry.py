"""Allowlisted tool definitions and authorization policy.

The agent may only call tools registered here. Tool calls are validated
against schemas and authorization before execution. The model proposes
tools; the orchestrator validates and executes them.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

VALID_AUTHORIZATIONS: frozenset[str] = frozenset(
    {"user_action", "auto_read", "auto_write"}
)
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_PROFILE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_JSON_SCHEMA_TYPES: frozenset[str] = frozenset(
    {"object", "array", "string", "integer", "number", "boolean", "null"}
)


def _assert_finite_schema_values(value: object, path: str) -> None:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains non-finite float: {value!r}")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{path} keys must be str, got {type(key).__name__}")
            _assert_finite_schema_values(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _assert_finite_schema_values(item, f"{path}[{idx}]")


def _validate_schema_type_spec(type_spec: object, path: str) -> None:
    if isinstance(type_spec, str):
        if type_spec not in _JSON_SCHEMA_TYPES:
            raise ValueError(f"{path} has unsupported JSON Schema type: {type_spec!r}")
        return
    if isinstance(type_spec, list) and type_spec:
        seen: set[str] = set()
        for item in type_spec:
            if not isinstance(item, str) or item not in _JSON_SCHEMA_TYPES:
                raise ValueError(f"{path} has unsupported JSON Schema type: {item!r}")
            if item in seen:
                raise ValueError(f"{path} has duplicate JSON Schema type: {item!r}")
            seen.add(item)
        return
    raise ValueError(f"{path} must declare a valid JSON Schema 'type'")


def _json_equal(a: object, b: object) -> bool:
    """JSON-type-aware equality that never conflates bool with int/float."""
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(
            _json_equal(x, y) for x, y in zip(a, b, strict=True)
        )
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return bool(a == b)


def _validate_property_schema(prop_schema: object, path: str) -> None:
    if not isinstance(prop_schema, dict):
        raise ValueError(f"{path} must be a schema dict")
    _validate_schema_type_spec(prop_schema.get("type"), f"{path}.type")
    if "enum" in prop_schema:
        enum_values = prop_schema["enum"]
        if not isinstance(enum_values, list) or not enum_values:
            raise ValueError(f"{path}.enum must be a non-empty list")
    if "additionalProperties" in prop_schema and not isinstance(
        prop_schema["additionalProperties"], bool
    ):
        raise ValueError(f"{path}.additionalProperties must be a bool")
    if "items" in prop_schema:
        _validate_property_schema(prop_schema["items"], f"{path}.items")
    if "properties" in prop_schema:
        nested_props = prop_schema["properties"]
        if not isinstance(nested_props, dict):
            raise ValueError(f"{path}.properties must be a dict")
        for nested_name, nested_schema in nested_props.items():
            if not isinstance(nested_name, str) or not nested_name.strip():
                raise ValueError(f"{path}.properties names must be non-empty strings")
            _validate_property_schema(nested_schema, f"{path}.properties.{nested_name}")
    if "required" in prop_schema:
        nested_required = prop_schema["required"]
        if not isinstance(nested_required, list):
            raise ValueError(f"{path}.required must be a list of property names")
        nested_props_map = prop_schema.get("properties")
        seen_req: set[str] = set()
        for req_name in nested_required:
            if not isinstance(req_name, str) or not req_name.strip():
                raise ValueError(f"{path}.required entries must be non-empty str")
            if isinstance(nested_props_map, dict) and req_name not in nested_props_map:
                raise ValueError(
                    f"{path}.required references undeclared property {req_name!r}"
                )
            if req_name in seen_req:
                raise ValueError(f"{path}.required has duplicate property {req_name!r}")
            seen_req.add(req_name)


def _validate_input_schema(schema: object) -> dict[str, Any]:
    if not isinstance(schema, dict):
        raise TypeError(f"input_schema must be a dict, got {type(schema).__name__}")
    _assert_finite_schema_values(schema, "input_schema")
    if schema.get("type") != "object":
        raise ValueError("input_schema must declare type='object'")
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        raise ValueError("input_schema must declare a 'properties' dict")
    if "additionalProperties" in schema and not isinstance(
        schema["additionalProperties"], bool
    ):
        raise ValueError("input_schema.additionalProperties must be a bool")
    for prop_name, prop_schema in properties.items():
        if not isinstance(prop_name, str) or not prop_name.strip():
            raise ValueError("input_schema property names must be non-empty strings")
        _validate_property_schema(prop_schema, f"input_schema.properties.{prop_name}")
    if "required" in schema:
        required = schema["required"]
        if not isinstance(required, list):
            raise ValueError("input_schema.required must be a list of property names")
        seen_req: set[str] = set()
        for req_name in required:
            if not isinstance(req_name, str) or not req_name.strip():
                raise ValueError("input_schema.required entries must be non-empty str")
            if req_name not in properties:
                raise ValueError(
                    f"input_schema.required references undeclared property {req_name!r}"
                )
            if req_name in seen_req:
                raise ValueError(
                    f"input_schema.required has duplicate property {req_name!r}"
                )
            seen_req.add(req_name)
    return copy.deepcopy(schema)


def _matches_json_type(value: object, type_name: str) -> bool:
    if type_name == "null":
        return value is None
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return True
        return isinstance(value, float) and math.isfinite(value)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "object":
        return isinstance(value, dict)
    return False


def _validate_value_against_prop(
    value: object, prop_schema: dict[str, Any], path: str
) -> None:
    _assert_finite_schema_values(value, path)
    type_spec = prop_schema["type"]
    allowed_types = [type_spec] if isinstance(type_spec, str) else type_spec
    if not any(_matches_json_type(value, t) for t in allowed_types):
        raise ValueError(
            f"{path} expected type {type_spec!r}, got {type(value).__name__}"
        )
    if "enum" in prop_schema and not any(
        _json_equal(value, allowed) for allowed in prop_schema["enum"]
    ):
        raise ValueError(f"{path} value {value!r} not in allowed enum")
    if isinstance(value, list) and "items" in prop_schema:
        item_schema = prop_schema["items"]
        for idx, item in enumerate(value):
            _validate_value_against_prop(item, item_schema, f"{path}[{idx}]")
    if isinstance(value, dict):
        nested_props: dict[str, dict[str, Any]] | None = prop_schema.get("properties")
        nested_required: list[str] = prop_schema.get("required", [])
        for req in nested_required:
            if req not in value:
                raise ValueError(f"{path} missing required property {req!r}")
        allow_extra = prop_schema.get("additionalProperties", True)
        for key, item in value.items():
            if nested_props is not None and key in nested_props:
                _validate_value_against_prop(item, nested_props[key], f"{path}.{key}")
            elif allow_extra is False:
                raise ValueError(f"{path} received unexpected property {key!r}")


@dataclass(frozen=True)
class ToolDefinition:
    """A single allowlisted tool."""

    name: str
    description: str
    input_schema: dict[str, Any]
    authorization: str  # "user_action" | "auto_read" | "auto_write"
    profiles: frozenset[str]  # which agent profiles can use this tool

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _TOOL_NAME_RE.fullmatch(self.name):
            raise ValueError(f"Invalid tool name: {self.name!r}")
        if not isinstance(self.description, str) or not self.description.strip():
            raise ValueError("Tool description must be a non-empty string")
        if (
            not isinstance(self.authorization, str)
            or self.authorization not in VALID_AUTHORIZATIONS
        ):
            raise ValueError(f"Invalid tool authorization: {self.authorization!r}")
        if not isinstance(self.profiles, frozenset):
            raise TypeError(
                f"profiles must be a frozenset, got {type(self.profiles).__name__}"
            )
        for profile in self.profiles:
            if not isinstance(profile, str) or not _PROFILE_NAME_RE.fullmatch(profile):
                raise ValueError(
                    f"Invalid profile name in tool {self.name!r}: {profile!r}"
                )
        object.__setattr__(
            self, "input_schema", _validate_input_schema(self.input_schema)
        )

    def copy(self) -> ToolDefinition:
        """Return an isolated copy whose ``input_schema`` cannot alias internal state."""
        return ToolDefinition(
            name=self.name,
            description=self.description,
            input_schema=copy.deepcopy(self.input_schema),
            authorization=self.authorization,
            profiles=self.profiles,
        )


class _ToolDefinitionSnapshot(Mapping[str, ToolDefinition]):
    """Read-only mapping returning an isolated copy on every lookup/iteration."""

    __slots__ = ("_items",)

    def __init__(self, items: Mapping[str, ToolDefinition]) -> None:
        self._items: dict[str, ToolDefinition] = {
            name: defn.copy() for name, defn in items.items()
        }

    def __getitem__(self, key: str) -> ToolDefinition:
        return self._items[key].copy()

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self._items

    def __repr__(self) -> str:
        return f"_ToolDefinitionSnapshot({sorted(self._items)!r})"


class ToolRegistry:
    """Allowlist registry preventing silent overwrites and external state mutation."""

    def __init__(
        self,
        definitions: tuple[ToolDefinition, ...] = (),
        *,
        known_profiles: frozenset[str] = frozenset(),
    ) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        self._known_profiles: set[str] = set()
        for profile in known_profiles:
            if not isinstance(profile, str) or not _PROFILE_NAME_RE.fullmatch(profile):
                raise ValueError(f"Invalid known profile name: {profile!r}")
            self._known_profiles.add(profile)
        for definition in definitions:
            self.register(definition)

    def register(self, definition: ToolDefinition) -> None:
        """Register a validated tool; rejects duplicate tool names."""
        if not isinstance(definition, ToolDefinition):
            raise TypeError(f"Expected ToolDefinition, got {type(definition).__name__}")
        if definition.name in self._tools:
            raise ValueError(f"Duplicate tool name: {definition.name!r}")
        self._tools[definition.name] = definition.copy()
        self._known_profiles.update(definition.profiles)

    def get(self, tool_name: str) -> ToolDefinition | None:
        """Return an isolated copy of the tool definition, or None if missing."""
        if not isinstance(tool_name, str) or not tool_name:
            return None
        defn = self._tools.get(tool_name)
        return defn.copy() if defn is not None else None

    def require(self, tool_name: str) -> ToolDefinition:
        """Return an isolated copy of the tool definition or raise KeyError."""
        defn = self.get(tool_name)
        if defn is None:
            raise KeyError(f"Unknown tool: {tool_name!r}")
        return defn

    def is_allowed(self, tool_name: str, profile: str) -> bool:
        """Return True iff ``tool_name`` is registered and permitted for ``profile``."""
        if (
            not isinstance(tool_name, str)
            or not isinstance(profile, str)
            or not tool_name
            or not profile
        ):
            return False
        defn = self._tools.get(tool_name)
        return defn is not None and profile in defn.profiles

    def list_tools(self) -> tuple[ToolDefinition, ...]:
        """Return isolated copies of all registered tools sorted by name."""
        return tuple(self._tools[name].copy() for name in sorted(self._tools))

    def list_tools_for_profile(self, profile: str) -> tuple[ToolDefinition, ...]:
        """Return isolated copies of tools permitted for ``profile``."""
        if not isinstance(profile, str) or not profile:
            return ()
        return tuple(
            self._tools[name].copy()
            for name in sorted(self._tools)
            if profile in self._tools[name].profiles
        )

    def validate_arguments(
        self, tool_name: str, arguments: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Validate tool call arguments against the tool's JSON Schema."""
        defn = self.require(tool_name)
        if not isinstance(arguments, Mapping):
            raise TypeError(
                f"arguments must be a mapping, got {type(arguments).__name__}"
            )
        schema = defn.input_schema
        properties: dict[str, dict[str, Any]] = schema["properties"]
        required: list[str] = schema.get("required", [])
        for req in required:
            if req not in arguments:
                raise ValueError(
                    f"Tool {tool_name!r} missing required argument {req!r}"
                )
        allow_extra = schema.get("additionalProperties", True)
        validated: dict[str, Any] = {}
        for key, value in arguments.items():
            if not isinstance(key, str):
                raise TypeError(f"Argument key must be str, got {type(key).__name__}")
            if key not in properties:
                if allow_extra is False:
                    raise ValueError(
                        f"Tool {tool_name!r} received unexpected argument {key!r}"
                    )
                _assert_finite_schema_values(value, f"arguments.{key}")
                validated[key] = copy.deepcopy(value)
                continue
            _validate_value_against_prop(value, properties[key], f"arguments.{key}")
            validated[key] = copy.deepcopy(value)
        return validated

    def snapshot_definitions(self) -> Mapping[str, ToolDefinition]:
        """Return a read-only view of registered tool definitions."""
        return _ToolDefinitionSnapshot(self._tools)

    def snapshot_profile_policy(self) -> Mapping[str, frozenset[str]]:
        """Return a read-only mapping of profile → allowed tool names."""
        policy: dict[str, set[str]] = {p: set() for p in self._known_profiles}
        for name, defn in self._tools.items():
            for profile in defn.profiles:
                policy.setdefault(profile, set()).add(name)
        return MappingProxyType({p: frozenset(names) for p, names in policy.items()})


# ── Registry ──────────────────────────────────────────────────────────────────

_DEFAULT_REGISTRY = ToolRegistry(
    definitions=(
        ToolDefinition(
            name="run_experiment",
            description="Create and enqueue an experiment from an approved plan.",
            input_schema={
                "type": "object",
                "properties": {
                    "environment_id": {"type": ["integer", "null"]},
                    "engine_id": {"type": "string"},
                    "service": {
                        "type": "string",
                        "enum": ["forecasting", "optimisation"],
                    },
                    "algorithm_ids": {"type": "array", "items": {"type": "string"}},
                    "kpi_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["engine_id", "service", "algorithm_ids", "kpi_ids"],
                "additionalProperties": False,
            },
            authorization="user_action",  # requires explicit plan approval
            profiles=frozenset({"lead", "planner"}),
        ),
        ToolDefinition(
            name="get_explanation_artifact",
            description="Read an explanation artifact by ID.",
            input_schema={
                "type": "object",
                "properties": {"artifact_id": {"type": "integer"}},
                "required": ["artifact_id"],
                "additionalProperties": False,
            },
            authorization="auto_read",
            profiles=frozenset({"lead", "evidence_summarizer"}),
        ),
        ToolDefinition(
            name="get_evidence_block",
            description="Read a single evidence block from an artifact.",
            input_schema={
                "type": "object",
                "properties": {
                    "artifact_id": {"type": "integer"},
                    "block_id": {"type": "string"},
                },
                "required": ["artifact_id", "block_id"],
                "additionalProperties": False,
            },
            authorization="auto_read",
            profiles=frozenset({"lead", "evidence_summarizer"}),
        ),
        ToolDefinition(
            name="list_environments",
            description="List owned environments with building, asset, and simulation counts.",
            input_schema={
                "type": "object",
                "properties": {
                    "country": {"type": ["string", "null"]},
                    "limit": {"type": "integer"},
                },
                "required": [],
                "additionalProperties": False,
            },
            authorization="auto_read",
            profiles=frozenset({"lead", "planner", "evidence_summarizer"}),
        ),
        ToolDefinition(
            name="get_environment_summary",
            description="Read detailed metadata, buildings, assets, LECs, and capacity totals for an owned environment.",
            input_schema={
                "type": "object",
                "properties": {
                    "environment_id": {"type": "integer"},
                },
                "required": ["environment_id"],
                "additionalProperties": False,
            },
            authorization="auto_read",
            profiles=frozenset({"lead", "planner", "evidence_summarizer"}),
        ),
        ToolDefinition(
            name="list_simulation_runs",
            description="List owned simulation runs with optional environment, status, or algorithm filters.",
            input_schema={
                "type": "object",
                "properties": {
                    "environment_id": {"type": ["integer", "null"]},
                    "status": {"type": ["string", "null"]},
                    "algorithm": {"type": ["string", "null"]},
                    "limit": {"type": "integer"},
                },
                "required": [],
                "additionalProperties": False,
            },
            authorization="auto_read",
            profiles=frozenset({"lead", "planner", "evidence_summarizer"}),
        ),
        ToolDefinition(
            name="compare_runs_baseline_delta",
            description="Compare two owned simulation runs as baseline-delta KPIs with DigiRES O1-O5 scorecard.",
            input_schema={
                "type": "object",
                "properties": {
                    "candidate_simulation_id": {"type": "integer"},
                    "baseline_simulation_id": {"type": "integer"},
                },
                "required": ["candidate_simulation_id", "baseline_simulation_id"],
                "additionalProperties": False,
            },
            authorization="auto_read",
            profiles=frozenset({"lead", "planner", "evidence_summarizer"}),
        ),
        ToolDefinition(
            name="list_study_references",
            description="List workspace-scoped datasets and bibliographic study references.",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": ["string", "null"]},
                    "limit": {"type": "integer"},
                },
                "required": [],
                "additionalProperties": False,
            },
            authorization="auto_read",
            profiles=frozenset({"lead", "planner", "evidence_summarizer"}),
        ),
    ),
    # specialists get their own per-type allowlist
    known_profiles=frozenset({"planner", "lead", "specialist", "evidence_summarizer"}),
)

TOOL_DEFINITIONS: Mapping[str, ToolDefinition] = (
    _DEFAULT_REGISTRY.snapshot_definitions()
)

# Profile → allowed tool names (derived from registry; read-only)
PROFILE_TOOL_POLICY: Mapping[str, frozenset[str]] = (
    _DEFAULT_REGISTRY.snapshot_profile_policy()
)


def snapshot_definitions() -> Mapping[str, ToolDefinition]:
    """Return a read-only snapshot of all registered tool definitions."""
    return _DEFAULT_REGISTRY.snapshot_definitions()


def is_tool_allowed(tool_name: str, profile: str) -> bool:
    """Check if a tool is registered and in the profile's allowlist."""
    if (
        not isinstance(tool_name, str)
        or not isinstance(profile, str)
        or not tool_name
        or not profile
    ):
        return False
    allowed = PROFILE_TOOL_POLICY.get(profile, frozenset())
    return tool_name in allowed and _DEFAULT_REGISTRY.is_allowed(tool_name, profile)


def get_tool_definition(tool_name: str) -> ToolDefinition | None:
    """Return an isolated copy of the registered tool definition, or None."""
    return _DEFAULT_REGISTRY.get(tool_name)


def validate_tool_arguments(
    tool_name: str, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    """Validate arguments for a registered tool against its input schema."""
    return _DEFAULT_REGISTRY.validate_arguments(tool_name, arguments)
