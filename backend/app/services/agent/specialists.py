"""Bounded specialist-agent delegation.

Each specialist is an immutable definition with profile, purpose, tool
allowlist, budget, and retry policy. The lead agent may delegate at most
one level deep.
"""

from __future__ import annotations

from dataclasses import dataclass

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


SPECIALIST_CATALOGUE: dict[str, SpecialistDefinition] = {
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


# ── Runtime constants ─────────────────────────────────────────────────────────

MAX_DELEGATION_DEPTH = 1  # lead → specialist only, no further nesting
MAX_CONCURRENT_SPECIALISTS = 3
MAX_SPECIALISTS_PER_RUN = 10


def get_specialist(name: str) -> SpecialistDefinition | None:
    return SPECIALIST_CATALOGUE.get(name)


def validate_delegation(
    specialist_name: str,
    current_depth: int,
    active_count: int,
    total_count: int,
) -> str | None:
    """Return an error message if delegation is not allowed, else None."""
    if specialist_name not in SPECIALIST_CATALOGUE:
        return f"Unknown specialist: {specialist_name}"
    if current_depth >= MAX_DELEGATION_DEPTH:
        return "Maximum delegation depth exceeded"
    if active_count >= MAX_CONCURRENT_SPECIALISTS:
        return "Maximum concurrent specialists reached"
    if total_count >= MAX_SPECIALISTS_PER_RUN:
        return "Maximum specialists per run reached"
    return None
