"""Tests for scoped agent repository — ownership and membership enforcement."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import WorkspaceRole
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.repositories.agent_repository import (
    append_event,
    append_message,
    create_conversation,
    create_plan,
    create_run,
    get_conversation,
    get_run,
    list_events_after,
    list_inputs,
    list_messages,
    upsert_input,
)


async def _create_user(db: AsyncSession, email: str) -> User:
    user = User(email=email, name="Test", password_hash="fake")
    db.add(user)
    await db.flush()
    return user


async def _create_workspace(db: AsyncSession, owner: User, slug: str) -> Workspace:
    ws = Workspace(name="Test WS", slug=slug, owner_id=owner.id)
    db.add(ws)
    await db.flush()
    return ws


async def _add_member(
    db: AsyncSession, user: User, workspace: Workspace, role: WorkspaceRole
) -> WorkspaceMember:
    member = WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=role)
    db.add(member)
    await db.flush()
    return member


@pytest.mark.asyncio
async def test_get_conversation_requires_workspace_membership(
    db: AsyncSession,
) -> None:
    """Non-members must not read conversations."""
    owner = await _create_user(db, "owner@test.com")
    intruder = await _create_user(db, "intruder@test.com")
    ws = await _create_workspace(db, owner, "ws-1")

    conv = await create_conversation(db, ws.id, owner.id)

    # Owner is a member via workspace creation (need explicit member record)
    await _add_member(db, owner, ws, WorkspaceRole.OWNER)

    # Owner can read
    result = await get_conversation(db, conv.id, owner.id, ws.id)
    assert result is not None
    assert result.id == conv.id

    # Intruder cannot read
    result2 = await get_conversation(db, conv.id, intruder.id, ws.id)
    assert result2 is None


@pytest.mark.asyncio
async def test_get_run_requires_workspace_membership(db: AsyncSession) -> None:
    """Non-members must not read runs."""
    owner = await _create_user(db, "owner@test.com")
    intruder = await _create_user(db, "intruder@test.com")
    ws = await _create_workspace(db, owner, "ws-2")
    await _add_member(db, owner, ws, WorkspaceRole.OWNER)

    conv = await create_conversation(db, ws.id, owner.id)
    plan = await create_plan(db, conv.id, version=1, content_hash="h", payload={})
    run = await create_run(db, plan.id, idempotency_key="ik-1")

    result = await get_run(db, run.id, owner.id, ws.id)
    assert result is not None

    result2 = await get_run(db, run.id, intruder.id, ws.id)
    assert result2 is None


@pytest.mark.asyncio
async def test_append_event_allocates_monotonic_sequence(
    db: AsyncSession,
) -> None:
    """Events must get increasing sequence numbers."""
    owner = await _create_user(db, "owner@test.com")
    ws = await _create_workspace(db, owner, "ws-3")
    await _add_member(db, owner, ws, WorkspaceRole.OWNER)

    conv = await create_conversation(db, ws.id, owner.id)
    plan = await create_plan(db, conv.id, version=1, content_hash="h", payload={})
    run = await create_run(db, plan.id, idempotency_key="ik-2")

    ev1 = await append_event(db, run.id, conv.id, "message_delta", {"t": "a"})
    ev2 = await append_event(db, run.id, conv.id, "completed")
    ev3 = await append_event(db, run.id, conv.id, "error", {"msg": "x"})

    assert ev1.sequence == 1
    assert ev2.sequence == 2
    assert ev3.sequence == 3

    events = await list_events_after(db, run.id, after_sequence=1)
    assert len(events) == 2
    assert events[0].sequence == 2
    assert events[1].sequence == 3


@pytest.mark.asyncio
async def test_list_messages_returns_conversation_scoped(
    db: AsyncSession,
) -> None:
    owner = await _create_user(db, "owner@test.com")
    ws = await _create_workspace(db, owner, "ws-4")
    await _add_member(db, owner, ws, WorkspaceRole.OWNER)

    conv = await create_conversation(db, ws.id, owner.id)
    await append_message(db, conv.id, "user", "hello")
    await append_message(db, conv.id, "assistant", "hi")

    msgs = await list_messages(db, conv.id)
    assert len(msgs) == 2
    assert msgs[0].content == "hello"
    assert msgs[1].content == "hi"


@pytest.mark.asyncio
async def test_upsert_input_creates_and_updates(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    ws = await _create_workspace(db, owner, "ws-5")
    await _add_member(db, owner, ws, WorkspaceRole.OWNER)

    conv = await create_conversation(db, ws.id, owner.id)

    inp = await upsert_input(db, conv.id, "environment_id", 42, "confirmed")
    assert inp.field == "environment_id"
    assert inp.value == 42

    inp2 = await upsert_input(db, conv.id, "environment_id", 99, "confirmed")
    assert inp2.id == inp.id  # same row updated
    assert inp2.value == 99

    inputs = await list_inputs(db, conv.id)
    assert len(inputs) == 1
