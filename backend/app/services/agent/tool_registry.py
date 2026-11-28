"""Allowlisted tool definitions and authorization policy.

The agent may only call tools registered here. Tool calls are validated
against schemas and authorization before execution. The model proposes
tools; the orchestrator validates and executes them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolDefinition:
    """A single allowlisted tool."""

    name: str
    description: str
    input_schema: dict[str, Any]
    authorization: str  # "user_action" | "auto_read" | "auto_write"
    profiles: frozenset[str]  # which agent profiles can use this tool


# ── Registry ──────────────────────────────────────────────────────────────────

TOOL_DEFINITIONS: dict[str, ToolDefinition] = {
    "run_experiment": ToolDefinition(
        name="run_experiment",
        description="Create and enqueue an experiment from an approved plan.",
        input_schema={
            "type": "object",
            "properties": {
                "environment_id": {"type": ["integer", "null"]},
                "engine_id": {"type": "string"},
                "service": {"type": "string", "enum": ["forecasting", "optimisation"]},
                "algorithm_ids": {"type": "array", "items": {"type": "string"}},
                "kpi_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["engine_id", "service", "algorithm_ids", "kpi_ids"],
        },
        authorization="user_action",  # requires explicit plan approval
        profiles=frozenset({"lead", "planner"}),
    ),
    "get_explanation_artifact": ToolDefinition(
        name="get_explanation_artifact",
        description="Read an explanation artifact by ID.",
        input_schema={
            "type": "object",
            "properties": {"artifact_id": {"type": "integer"}},
            "required": ["artifact_id"],
        },
        authorization="auto_read",
        profiles=frozenset({"lead", "evidence_summarizer"}),
    ),
    "get_evidence_block": ToolDefinition(
        name="get_evidence_block",
        description="Read a single evidence block from an artifact.",
        input_schema={
            "type": "object",
            "properties": {
                "artifact_id": {"type": "integer"},
                "block_id": {"type": "string"},
            },
            "required": ["artifact_id", "block_id"],
        },
        authorization="auto_read",
        profiles=frozenset({"lead", "evidence_summarizer"}),
    ),
}

# Profile → allowed tool names
PROFILE_TOOL_POLICY: dict[str, frozenset[str]] = {
    "planner": frozenset({"run_experiment"}),
    "lead": frozenset(
        {"run_experiment", "get_explanation_artifact", "get_evidence_block"}
    ),
    "specialist": frozenset(),  # specialists get their own per-type allowlist
    "evidence_summarizer": frozenset(
        {"get_explanation_artifact", "get_evidence_block"}
    ),
}


def is_tool_allowed(tool_name: str, profile: str) -> bool:
    """Check if a tool is in the profile's allowlist."""
    allowed = PROFILE_TOOL_POLICY.get(profile, frozenset())
    return tool_name in allowed


def get_tool_definition(tool_name: str) -> ToolDefinition | None:
    return TOOL_DEFINITIONS.get(tool_name)
