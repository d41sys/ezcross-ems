"""Bounded specialist-agent delegation.

Each specialist is an immutable definition with profile, purpose, tool
allowlist, budget, and retry policy. The lead agent may delegate at most
one level deep.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final


def _require_non_empty_str(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _require_non_negative_int(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


# ── Specialist definitions ────────────────────────────────────────────────────


@dataclass(frozen=True)
class SpecialistDefinition:
    """Immutable definition for a specialist type."""

    name: str
    profile: str
    purpose: str
    tool_names: frozenset[str]
    token_limit: int = 4096
    wall_clock_limit_s: float = 120.0
    max_retries: int = 2
    blocks_parent: bool = False  # if True, parent run fails when this fails

    def __post_init__(self) -> None:
        _require_non_empty_str(self.name, "name")
        _require_non_empty_str(self.profile, "profile")
        _require_non_empty_str(self.purpose, "purpose")
        if not isinstance(self.tool_names, frozenset) or not all(
            isinstance(t, str) and bool(t.strip()) for t in self.tool_names
        ):
            raise ValueError("tool_names must be a frozenset of non-empty strings")
        if (
            isinstance(self.token_limit, bool)
            or not isinstance(self.token_limit, int)
            or self.token_limit <= 0
        ):
            raise ValueError("token_limit must be a positive integer")
        if (
            isinstance(self.wall_clock_limit_s, bool)
            or not isinstance(self.wall_clock_limit_s, (int, float))
            or not math.isfinite(self.wall_clock_limit_s)
            or self.wall_clock_limit_s <= 0.0
        ):
            raise ValueError("wall_clock_limit_s must be a finite positive number")
        _require_non_negative_int(self.max_retries, "max_retries")
        if not isinstance(self.blocks_parent, bool):
            raise ValueError("blocks_parent must be a boolean")


_SPECIALIST_DEFINITIONS: dict[str, SpecialistDefinition] = {
    "environment_validation": SpecialistDefinition(
        name="environment_validation",
        profile="specialist",
        purpose="Validate environment configuration and building data consistency",
        tool_names=frozenset(),
        blocks_parent=True,
    ),
    "dataset_role_validation": SpecialistDefinition(
        name="dataset_role_validation",
        profile="specialist",
        purpose="Validate dataset column roles and time-series integrity",
        tool_names=frozenset(),
        blocks_parent=True,
    ),
    "forecast_model_selection": SpecialistDefinition(
        name="forecast_model_selection",
        profile="specialist",
        purpose="Select optimal forecast model based on data characteristics",
        tool_names=frozenset(),
    ),
    "optimization_setup_validation": SpecialistDefinition(
        name="optimization_setup_validation",
        profile="specialist",
        purpose="Validate optimization constraints and objective configuration",
        tool_names=frozenset(),
        blocks_parent=True,
    ),
    "result_analysis": SpecialistDefinition(
        name="result_analysis",
        profile="specialist",
        purpose="Analyse experiment results and extract key findings",
        tool_names=frozenset(),
    ),
    "explanation_method_selection": SpecialistDefinition(
        name="explanation_method_selection",
        profile="specialist",
        purpose="Select compatible explanation methods for the workload",
        tool_names=frozenset({"get_explanation_artifact"}),
    ),
    "counterfactual_proposal": SpecialistDefinition(
        name="counterfactual_proposal",
        profile="specialist",
        purpose="Draft counterfactual proposals with domain constraints",
        tool_names=frozenset(),
    ),
}

SPECIALIST_CATALOGUE: Final[Mapping[str, SpecialistDefinition]] = MappingProxyType(
    _SPECIALIST_DEFINITIONS
)


# ── Runtime constants ─────────────────────────────────────────────────────────

MAX_DELEGATION_DEPTH: Final[int] = 1  # lead → specialist only, no further nesting
MAX_CONCURRENT_SPECIALISTS: Final[int] = 3
MAX_SPECIALISTS_PER_RUN: Final[int] = 10


def get_specialist(name: str) -> SpecialistDefinition | None:
    if not isinstance(name, str):
        return None
    return SPECIALIST_CATALOGUE.get(name)


def validate_delegation(
    specialist_name: str,
    current_depth: int,
    active_count: int,
    total_count: int,
) -> str | None:
    """Return an error message if delegation is not allowed, else None."""
    _require_non_negative_int(current_depth, "current_depth")
    _require_non_negative_int(active_count, "active_count")
    _require_non_negative_int(total_count, "total_count")

    if (
        not isinstance(specialist_name, str)
        or specialist_name not in SPECIALIST_CATALOGUE
    ):
        return f"Unknown specialist: {specialist_name}"
    if current_depth >= MAX_DELEGATION_DEPTH:
        return "Maximum delegation depth exceeded"
    if active_count >= MAX_CONCURRENT_SPECIALISTS:
        return "Maximum concurrent specialists reached"
    if total_count >= MAX_SPECIALISTS_PER_RUN:
        return "Maximum specialists per run reached"
    return None
