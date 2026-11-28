"""Immutable state transition maps for agent runtime models."""

from __future__ import annotations

from app.models.enums import (
    AgentConversationState,
    AgentPlanState,
    AgentRunState,
    SpecialistTaskState,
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


def assert_plan_transition(current: AgentPlanState, target: AgentPlanState) -> None:
    """Raise ValueError if the plan transition is not allowed."""
    if current == target:
        return
    if (current, target) not in VALID_PLAN_TRANSITIONS:
        raise ValueError(f"Invalid plan transition: {current.value} → {target.value}")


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


def assert_run_transition(current: AgentRunState, target: AgentRunState) -> None:
    """Raise ValueError if the run transition is not allowed."""
    if current == target:
        return
    if (current, target) not in VALID_RUN_TRANSITIONS:
        raise ValueError(f"Invalid run transition: {current.value} → {target.value}")


# ── Conversation settlement ───────────────────────────────────────────────────

# Conversation state a RUNNING conversation moves to when its run ends.
CONVERSATION_STATE_FOR_RUN: dict[AgentRunState, AgentConversationState] = {
    AgentRunState.COMPLETED: AgentConversationState.COMPLETED,
    AgentRunState.FAILED: AgentConversationState.FAILED,
    AgentRunState.CANCELLED: AgentConversationState.CANCELLED,
}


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


def assert_specialist_transition(
    current: SpecialistTaskState, target: SpecialistTaskState
) -> None:
    """Raise ValueError if the specialist task transition is not allowed."""
    if current == target:
        return
    if (current, target) not in VALID_SPECIALIST_TRANSITIONS:
        raise ValueError(
            f"Invalid specialist transition: {current.value} → {target.value}"
        )
