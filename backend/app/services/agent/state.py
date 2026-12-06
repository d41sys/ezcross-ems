"""Immutable state transition maps for agent runtime models."""

from __future__ import annotations

import enum
from collections.abc import Mapping
from types import MappingProxyType

from app.models.enums import (
    AgentConversationState,
    AgentPlanState,
    AgentRunState,
    SpecialistTaskState,
)


def _coerce_state[StateT: enum.StrEnum](
    value: object, enum_cls: type[StateT], label: str
) -> StateT:
    """Validate and coerce ``value`` into ``enum_cls`` without cross-enum leaks."""
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, enum.Enum):
        raise TypeError(
            f"Expected {enum_cls.__name__} for {label} state, "
            f"got {type(value).__name__}"
        )
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except ValueError as exc:
            raise ValueError(f"Invalid {label} state: {value!r}") from exc
    raise TypeError(
        f"Expected {enum_cls.__name__} for {label} state, got {type(value).__name__}"
    )


# ── Plan transitions ──────────────────────────────────────────────────────────

VALID_PLAN_TRANSITIONS: frozenset[tuple[AgentPlanState, AgentPlanState]] = frozenset(
    {
        (AgentPlanState.COLLECTING, AgentPlanState.VALID),
        (AgentPlanState.VALID, AgentPlanState.PROPOSED),
        (AgentPlanState.PROPOSED, AgentPlanState.APPROVED),
        (AgentPlanState.PROPOSED, AgentPlanState.SUPERSEDED),
        (AgentPlanState.COLLECTING, AgentPlanState.SUPERSEDED),
        (AgentPlanState.VALID, AgentPlanState.SUPERSEDED),
        (AgentPlanState.APPROVED, AgentPlanState.REVOKED),
    }
)

TERMINAL_PLAN_STATES: frozenset[AgentPlanState] = frozenset(
    {AgentPlanState.SUPERSEDED, AgentPlanState.REVOKED}
)


def assert_plan_transition(current: AgentPlanState, target: AgentPlanState) -> None:
    """Raise ValueError if the plan transition is not allowed."""
    current_state = _coerce_state(current, AgentPlanState, "plan")
    target_state = _coerce_state(target, AgentPlanState, "plan")
    if current_state == target_state:
        return
    if (current_state, target_state) not in VALID_PLAN_TRANSITIONS:
        raise ValueError(
            f"Invalid plan transition: {current_state.value} → {target_state.value}"
        )


# ── Run transitions ───────────────────────────────────────────────────────────

VALID_RUN_TRANSITIONS: frozenset[tuple[AgentRunState, AgentRunState]] = frozenset(
    {
        (AgentRunState.QUEUED, AgentRunState.RUNNING),
        (AgentRunState.QUEUED, AgentRunState.CANCELLED),
        (AgentRunState.RUNNING, AgentRunState.COMPLETED),
        (AgentRunState.RUNNING, AgentRunState.FAILED),
        (AgentRunState.RUNNING, AgentRunState.CANCELLED),
    }
)

TERMINAL_RUN_STATES: frozenset[AgentRunState] = frozenset(
    {AgentRunState.COMPLETED, AgentRunState.FAILED, AgentRunState.CANCELLED}
)


def assert_run_transition(current: AgentRunState, target: AgentRunState) -> None:
    """Raise ValueError if the run transition is not allowed."""
    current_state = _coerce_state(current, AgentRunState, "run")
    target_state = _coerce_state(target, AgentRunState, "run")
    if current_state == target_state:
        return
    if (current_state, target_state) not in VALID_RUN_TRANSITIONS:
        raise ValueError(
            f"Invalid run transition: {current_state.value} → {target_state.value}"
        )


# ── Conversation settlement ───────────────────────────────────────────────────

# Conversation state a RUNNING conversation moves to when its run ends.
CONVERSATION_STATE_FOR_RUN: Mapping[AgentRunState, AgentConversationState] = (
    MappingProxyType(
        {
            AgentRunState.COMPLETED: AgentConversationState.COMPLETED,
            AgentRunState.FAILED: AgentConversationState.FAILED,
            AgentRunState.CANCELLED: AgentConversationState.CANCELLED,
        }
    )
)


# ── Specialist task transitions ───────────────────────────────────────────────

VALID_SPECIALIST_TRANSITIONS: frozenset[
    tuple[SpecialistTaskState, SpecialistTaskState]
] = frozenset(
    {
        (SpecialistTaskState.PENDING, SpecialistTaskState.RUNNING),
        (SpecialistTaskState.PENDING, SpecialistTaskState.CANCELLED),
        (SpecialistTaskState.RUNNING, SpecialistTaskState.COMPLETED),
        (SpecialistTaskState.RUNNING, SpecialistTaskState.FAILED),
        (SpecialistTaskState.RUNNING, SpecialistTaskState.CANCELLED),
        (SpecialistTaskState.RUNNING, SpecialistTaskState.RETRYING),
        (SpecialistTaskState.RETRYING, SpecialistTaskState.RUNNING),
        (SpecialistTaskState.RETRYING, SpecialistTaskState.FAILED),
        (SpecialistTaskState.RETRYING, SpecialistTaskState.CANCELLED),
        (SpecialistTaskState.COMPLETED, SpecialistTaskState.CONSUMED),
    }
)

TERMINAL_SPECIALIST_STATES: frozenset[SpecialistTaskState] = frozenset(
    {
        SpecialistTaskState.FAILED,
        SpecialistTaskState.CANCELLED,
        SpecialistTaskState.CONSUMED,
    }
)


def assert_specialist_transition(
    current: SpecialistTaskState, target: SpecialistTaskState
) -> None:
    """Raise ValueError if the specialist task transition is not allowed."""
    current_state = _coerce_state(current, SpecialistTaskState, "specialist")
    target_state = _coerce_state(target, SpecialistTaskState, "specialist")
    if current_state == target_state:
        return
    if (current_state, target_state) not in VALID_SPECIALIST_TRANSITIONS:
        raise ValueError(
            f"Invalid specialist transition: "
            f"{current_state.value} → {target_state.value}"
        )
