"""Scoped repository for agent runtime records.

Every getter requires (entity_id, user_id, workspace_id) and returns None
for non-members. No unscoped get_by_id is exposed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import (
    AgentConversation,
    AgentEvent,
    AgentInput,
    AgentMessage,
    AgentPlan,
    AgentRun,
)
from app.models.enums import (
    AgentConversationState,
    AgentPlanState,
    AgentRunState,
)
from app.models.workspace import WorkspaceMember

# ── Bounds & Helpers ──────────────────────────────────────────────────────────

MAX_CONVERSATIONS_LIMIT = 200
MAX_MESSAGES_LIMIT = 500
MAX_INPUTS_LIMIT = 500
MAX_EVENTS_LIMIT = 1000


def _clamp_limit(limit: int, *, maximum: int) -> int:
    """Clamp a query limit to ``[0, maximum]``."""
    return max(0, min(limit, maximum))


def _clamp_pagination(skip: int, limit: int, *, maximum: int) -> tuple[int, int]:
    """Clamp pagination offset and limit to safe non-negative bounds."""
    return max(0, skip), _clamp_limit(limit, maximum=maximum)


async def _is_workspace_member(
    db: AsyncSession, user_id: int, workspace_id: int
) -> bool:
    result = await db.execute(
        select(WorkspaceMember.id)
        .where(
            WorkspaceMember.user_id == user_id,
            WorkspaceMember.workspace_id == workspace_id,
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


# ── Conversations ─────────────────────────────────────────────────────────────


async def get_conversation(
    db: AsyncSession,
    conversation_id: int,
    user_id: int,
    workspace_id: int,
) -> AgentConversation | None:
    """Return conversation only if user is a workspace member."""
    if not await _is_workspace_member(db, user_id, workspace_id):
        return None
    result = await db.execute(
        select(AgentConversation)
        .where(
            AgentConversation.id == conversation_id,
            AgentConversation.workspace_id == workspace_id,
        )
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_conversation_workspace_id(
    db: AsyncSession, conversation_id: int, user_id: int
) -> int | None:
    """Return the workspace of a user's own conversation while they are a member."""
    return await db.scalar(
        select(AgentConversation.workspace_id)
        .join(
            WorkspaceMember,
            WorkspaceMember.workspace_id == AgentConversation.workspace_id,
        )
        .where(
            AgentConversation.id == conversation_id,
            AgentConversation.owner_id == user_id,
            WorkspaceMember.user_id == user_id,
        )
    )


async def create_conversation(
    db: AsyncSession,
    workspace_id: int,
    owner_id: int,
    title: str = "New conversation",
) -> AgentConversation:
    conv = AgentConversation(
        workspace_id=workspace_id,
        owner_id=owner_id,
        title=title,
        state=AgentConversationState.COLLECTING,
    )
    db.add(conv)
    await db.flush()
    return conv


async def list_conversations(
    db: AsyncSession,
    user_id: int,
    workspace_id: int | None,
    limit: int = 50,
    include_archived: bool = False,
    *,
    skip: int = 0,
) -> list[AgentConversation]:
    """Return the user's past conversations, newest first.

    ``workspace_id=None`` covers every workspace the user is a member of.
    """
    safe_skip, safe_limit = _clamp_pagination(
        skip, limit, maximum=MAX_CONVERSATIONS_LIMIT
    )
    if safe_limit == 0:
        return []
    conditions = [AgentConversation.owner_id == user_id]
    if workspace_id is None:
        conditions.append(
            AgentConversation.workspace_id.in_(
                select(WorkspaceMember.workspace_id).where(
                    WorkspaceMember.user_id == user_id
                )
            )
        )
    elif await _is_workspace_member(db, user_id, workspace_id):
        conditions.append(AgentConversation.workspace_id == workspace_id)
    else:
        return []
    if not include_archived:
        conditions.append(AgentConversation.state != AgentConversationState.ARCHIVED)
    result = await db.execute(
        select(AgentConversation)
        .where(*conditions)
        .order_by(AgentConversation.created_at.desc(), AgentConversation.id.desc())
        .offset(safe_skip)
        .limit(safe_limit)
    )
    return list(result.scalars().all())


async def update_conversation(
    db: AsyncSession,
    conv: AgentConversation,
    *,
    title: str | None = None,
    state: AgentConversationState | str | None = None,
) -> AgentConversation:
    """Update mutable metadata/state fields on an agent conversation."""
    if title is not None:
        conv.title = title
    if state is not None:
        conv.state = state
    conv.updated_at = datetime.now(UTC)
    await db.flush()
    return conv


async def delete_conversation(
    db: AsyncSession,
    conv: AgentConversation,
) -> None:
    """Hard-delete a conversation; child messages, inputs, plans, runs cascade."""
    await db.delete(conv)
    await db.flush()


# ── Messages ──────────────────────────────────────────────────────────────────


async def append_message(
    db: AsyncSession,
    conversation_id: int,
    role: str,
    content: str,
    message_type: str = "text",
    entity_refs: list[dict[str, Any]] | None = None,
    citations: list[dict[str, Any]] | None = None,
    reasoning_summary: str | None = None,
    reasoning_duration_s: float | None = None,
) -> AgentMessage:
    msg = AgentMessage(
        conversation_id=conversation_id,
        role=role,
        message_type=message_type,
        content=content,
        entity_refs=list(entity_refs) if entity_refs else [],
        citations=list(citations) if citations else [],
        reasoning_summary=reasoning_summary,
        reasoning_duration_s=reasoning_duration_s,
    )
    db.add(msg)
    await db.flush()
    return msg


async def list_messages(
    db: AsyncSession,
    conversation_id: int,
    limit: int = 100,
    *,
    skip: int = 0,
) -> list[AgentMessage]:
    safe_skip, safe_limit = _clamp_pagination(skip, limit, maximum=MAX_MESSAGES_LIMIT)
    if safe_limit == 0:
        return []
    result = await db.execute(
        select(AgentMessage)
        .where(AgentMessage.conversation_id == conversation_id)
        .order_by(AgentMessage.created_at, AgentMessage.id)
        .offset(safe_skip)
        .limit(safe_limit)
    )
    return list(result.scalars().all())


# ── Inputs ────────────────────────────────────────────────────────────────────


async def upsert_input(
    db: AsyncSession,
    conversation_id: int,
    field: str,
    value: Any,
    status: str = "confirmed",
) -> AgentInput:
    result = await db.execute(
        select(AgentInput)
        .where(
            AgentInput.conversation_id == conversation_id,
            AgentInput.field == field,
        )
        .order_by(AgentInput.id.desc())
        .limit(1)
    )
    existing = result.scalar_one_or_none()
    if existing is not None:
        existing.value = value
        existing.status = status
        existing.updated_at = datetime.now(UTC)
        await db.flush()
        return existing
    inp = AgentInput(
        conversation_id=conversation_id,
        field=field,
        value=value,
        status=status,
    )
    db.add(inp)
    await db.flush()
    return inp


async def list_inputs(
    db: AsyncSession,
    conversation_id: int,
    *,
    limit: int = MAX_INPUTS_LIMIT,
) -> list[AgentInput]:
    safe_limit = _clamp_limit(limit, maximum=MAX_INPUTS_LIMIT)
    if safe_limit == 0:
        return []
    result = await db.execute(
        select(AgentInput)
        .where(AgentInput.conversation_id == conversation_id)
        .order_by(AgentInput.created_at, AgentInput.id)
        .limit(safe_limit)
    )
    return list(result.scalars().all())


# ── Plans ─────────────────────────────────────────────────────────────────────


async def get_current_plan(
    db: AsyncSession,
    conversation_id: int,
) -> AgentPlan | None:
    """Return the latest non-superseded plan for a conversation."""
    result = await db.execute(
        select(AgentPlan)
        .where(
            AgentPlan.conversation_id == conversation_id,
            AgentPlan.state != AgentPlanState.SUPERSEDED,
        )
        .order_by(AgentPlan.version.desc(), AgentPlan.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def create_plan(
    db: AsyncSession,
    conversation_id: int,
    version: int,
    content_hash: str,
    payload: dict[str, Any],
    state: AgentPlanState = AgentPlanState.PROPOSED,
) -> AgentPlan:
    plan = AgentPlan(
        conversation_id=conversation_id,
        version=version,
        content_hash=content_hash,
        payload=dict(payload),
        state=state,
    )
    db.add(plan)
    await db.flush()
    return plan


async def approve_plan(
    db: AsyncSession,
    plan: AgentPlan,
    user_id: int,
) -> AgentPlan:
    plan.state = AgentPlanState.APPROVED
    plan.approved_by = user_id
    plan.approved_at = datetime.now(UTC)
    await db.flush()
    return plan


async def get_plan_by_id(
    db: AsyncSession,
    plan_id: int,
    user_id: int,
    workspace_id: int,
) -> AgentPlan | None:
    """Return plan only if user is a workspace member."""
    if not await _is_workspace_member(db, user_id, workspace_id):
        return None
    result = await db.execute(
        select(AgentPlan)
        .join(AgentConversation, AgentConversation.id == AgentPlan.conversation_id)
        .where(
            AgentPlan.id == plan_id,
            AgentConversation.workspace_id == workspace_id,
        )
        .limit(1)
    )
    return result.scalar_one_or_none()


# ── Runs ──────────────────────────────────────────────────────────────────────


async def get_run(
    db: AsyncSession,
    run_id: int,
    user_id: int,
    workspace_id: int,
) -> AgentRun | None:
    """Return run only if user is a workspace member."""
    if not await _is_workspace_member(db, user_id, workspace_id):
        return None
    result = await db.execute(
        select(AgentRun)
        .join(AgentPlan, AgentPlan.id == AgentRun.plan_id)
        .join(AgentConversation, AgentConversation.id == AgentPlan.conversation_id)
        .where(
            AgentRun.id == run_id,
            AgentConversation.workspace_id == workspace_id,
        )
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_run_by_idempotency(
    db: AsyncSession,
    idempotency_key: str,
) -> AgentRun | None:
    if not idempotency_key:
        return None
    result = await db.execute(
        select(AgentRun).where(AgentRun.idempotency_key == idempotency_key).limit(1)
    )
    return result.scalar_one_or_none()


async def get_latest_run(db: AsyncSession, conversation_id: int) -> AgentRun | None:
    """Most recently created run of any plan in the conversation."""
    result = await db.execute(
        select(AgentRun)
        .join(AgentPlan, AgentPlan.id == AgentRun.plan_id)
        .where(AgentPlan.conversation_id == conversation_id)
        .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def create_run(
    db: AsyncSession,
    plan_id: int,
    idempotency_key: str,
) -> AgentRun:
    run = AgentRun(
        plan_id=plan_id,
        idempotency_key=idempotency_key,
        status=AgentRunState.QUEUED,
    )
    db.add(run)
    await db.flush()
    return run


# ── Events ────────────────────────────────────────────────────────────────────


async def append_event(
    db: AsyncSession,
    run_id: int,
    conversation_id: int,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> AgentEvent:
    # Allocate monotonic sequence
    result = await db.execute(
        select(func.coalesce(func.max(AgentEvent.sequence), 0)).where(
            AgentEvent.run_id == run_id
        )
    )
    max_seq = int(result.scalar_one() or 0)
    ev = AgentEvent(
        run_id=run_id,
        conversation_id=conversation_id,
        sequence=max_seq + 1,
        event_type=event_type,
        payload=dict(payload) if payload else {},
    )
    db.add(ev)
    await db.flush()
    return ev


async def list_events_after(
    db: AsyncSession,
    run_id: int,
    after_sequence: int = 0,
    *,
    limit: int = MAX_EVENTS_LIMIT,
) -> list[AgentEvent]:
    safe_after = max(0, after_sequence)
    safe_limit = _clamp_limit(limit, maximum=MAX_EVENTS_LIMIT)
    if safe_limit == 0:
        return []
    result = await db.execute(
        select(AgentEvent)
        .where(
            AgentEvent.run_id == run_id,
            AgentEvent.sequence > safe_after,
        )
        .order_by(AgentEvent.sequence)
        .limit(safe_limit)
    )
    return list(result.scalars().all())
