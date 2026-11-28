"""Tests for agent runtime models — unique constraints and relationships."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import (
    AgentConversation,
    AgentEvent,
    AgentPlan,
    AgentRun,
    SpecialistTask,
)
from app.models.enums import (
    AgentConversationState,
    AgentPlanState,
    AgentRunState,
    SpecialistTaskState,
)
from app.models.user import User
from app.models.workspace import Workspace


async def _create_user(db: AsyncSession, email: str = "test@example.com") -> User:
    user = User(email=email, name="Test", password_hash="fake")
    db.add(user)
    await db.flush()
    return user


async def _create_workspace(
    db: AsyncSession, owner: User, slug: str = "test-ws"
) -> Workspace:
    ws = Workspace(name="Test WS", slug=slug, owner_id=owner.id)
    db.add(ws)
    await db.flush()
    return ws


@pytest.mark.asyncio
async def test_agent_conversation_defaults(db: AsyncSession) -> None:
    """AgentConversation stores workspace/owner and defaults to COLLECTING."""
    user = await _create_user(db)
    ws = await _create_workspace(db, user)
    conv = AgentConversation(workspace_id=ws.id, owner_id=user.id)
    db.add(conv)
    await db.flush()
    assert conv.id is not None
    assert conv.state == AgentConversationState.COLLECTING
    assert conv.title == "New conversation"


@pytest.mark.asyncio
async def test_agent_plan_version_unique_per_conversation(db: AsyncSession) -> None:
    """Plan (conversation_id, version) must be unique."""
    user = await _create_user(db)
    ws = await _create_workspace(db, user)
    conv = AgentConversation(workspace_id=ws.id, owner_id=user.id)
    db.add(conv)
    await db.flush()

    plan1 = AgentPlan(
        conversation_id=conv.id,
        version=1,
        content_hash="abc123",
        payload={"objective": "forecast"},
        state=AgentPlanState.COLLECTING,
    )
    db.add(plan1)
    await db.flush()

    plan2 = AgentPlan(
        conversation_id=conv.id,
        version=1,
        content_hash="def456",
        payload={"objective": "optimise"},
        state=AgentPlanState.COLLECTING,
    )
    db.add(plan2)
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_agent_run_idempotency_key_unique(db: AsyncSession) -> None:
    """AgentRun idempotency_key must be unique."""
    user = await _create_user(db)
    ws = await _create_workspace(db, user)
    conv = AgentConversation(workspace_id=ws.id, owner_id=user.id)
    db.add(conv)
    await db.flush()

    plan = AgentPlan(
        conversation_id=conv.id,
        version=1,
        content_hash="abc",
        payload={},
        state=AgentPlanState.APPROVED,
    )
    db.add(plan)
    await db.flush()

    run1 = AgentRun(plan_id=plan.id, idempotency_key="key-1")
    db.add(run1)
    await db.flush()

    run2 = AgentRun(plan_id=plan.id, idempotency_key="key-1")
    db.add(run2)
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_agent_event_sequence_unique_per_run(db: AsyncSession) -> None:
    """Event (run_id, sequence) must be unique."""
    user = await _create_user(db)
    ws = await _create_workspace(db, user)
    conv = AgentConversation(workspace_id=ws.id, owner_id=user.id)
    db.add(conv)
    await db.flush()

    plan = AgentPlan(
        conversation_id=conv.id,
        version=1,
        content_hash="x",
        payload={},
        state=AgentPlanState.APPROVED,
    )
    db.add(plan)
    await db.flush()

    run = AgentRun(plan_id=plan.id, idempotency_key="rk")
    db.add(run)
    await db.flush()

    ev1 = AgentEvent(
        run_id=run.id,
        conversation_id=conv.id,
        sequence=1,
        event_type="message_delta",
        payload={"text": "hello"},
    )
    db.add(ev1)
    await db.flush()

    ev2 = AgentEvent(
        run_id=run.id,
        conversation_id=conv.id,
        sequence=1,
        event_type="completed",
        payload={},
    )
    db.add(ev2)
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_agent_conversation_has_workspace_and_owner(db: AsyncSession) -> None:
    """Every conversation carries workspace_id and owner_id."""
    user = await _create_user(db)
    ws = await _create_workspace(db, user)
    conv = AgentConversation(workspace_id=ws.id, owner_id=user.id)
    db.add(conv)
    await db.flush()
    assert conv.workspace_id == ws.id
    assert conv.owner_id == user.id


@pytest.mark.asyncio
async def test_agent_run_has_plan_fk(db: AsyncSession) -> None:
    """AgentRun references a plan via plan_id FK."""
    user = await _create_user(db)
    ws = await _create_workspace(db, user)
    conv = AgentConversation(workspace_id=ws.id, owner_id=user.id)
    db.add(conv)
    await db.flush()

    plan = AgentPlan(
        conversation_id=conv.id,
        version=1,
        content_hash="h",
        payload={},
        state=AgentPlanState.APPROVED,
    )
    db.add(plan)
    await db.flush()

    run = AgentRun(plan_id=plan.id, idempotency_key="ik1")
    db.add(run)
    await db.flush()
    assert run.plan_id == plan.id
    assert run.status == AgentRunState.QUEUED


@pytest.mark.asyncio
async def test_specialist_task_has_run_fk(db: AsyncSession) -> None:
    """SpecialistTask references a run via run_id FK."""
    user = await _create_user(db)
    ws = await _create_workspace(db, user)
    conv = AgentConversation(workspace_id=ws.id, owner_id=user.id)
    db.add(conv)
    await db.flush()

    plan = AgentPlan(
        conversation_id=conv.id,
        version=1,
        content_hash="h",
        payload={},
        state=AgentPlanState.APPROVED,
    )
    db.add(plan)
    await db.flush()

    run = AgentRun(plan_id=plan.id, idempotency_key="ik2")
    db.add(run)
    await db.flush()

    task = SpecialistTask(
        run_id=run.id,
        specialist_type="environment_validation",
        purpose="Validate environment config",
        status=SpecialistTaskState.PENDING,
    )
    db.add(task)
    await db.flush()
    assert task.run_id == run.id
    assert task.status == SpecialistTaskState.PENDING


@pytest.mark.asyncio
async def test_agent_plan_state_values(db: AsyncSession) -> None:
    """AgentPlan state enum has expected values."""
    user = await _create_user(db)
    ws = await _create_workspace(db, user)
    conv = AgentConversation(workspace_id=ws.id, owner_id=user.id)
    db.add(conv)
    await db.flush()

    for idx, state in enumerate(AgentPlanState):
        plan = AgentPlan(
            conversation_id=conv.id,
            version=idx + 1,
            content_hash=f"h-{state}",
            payload={},
            state=state,
        )
        db.add(plan)
    await db.flush()
