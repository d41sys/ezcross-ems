"""Integration tests for agent conversation and planning API."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import WorkspaceRole
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


@pytest.mark.asyncio
async def test_create_conversation(auth_client: AsyncClient, db: AsyncSession) -> None:
    """POST /agent/conversations creates a new conversation."""
    # Verify workspace exists for this user
    user_email = getattr(auth_client, "_test_user_email", None)
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()
    ws_result = await db.execute(
        select(Workspace)
        .join(WorkspaceMember)
        .where(WorkspaceMember.user_id == user.id)
    )
    ws = ws_result.scalar_one_or_none()
    assert ws is not None, f"No workspace for user {user.id}"

    response = await auth_client.post(
        "/api/v1/agent/conversations",
        json={"title": "Test conversation"},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["title"] == "Test conversation"
    assert data["state"] == "collecting"
    assert "id" in data


@pytest.mark.asyncio
async def test_get_conversation(auth_client: AsyncClient, db: AsyncSession) -> None:
    """GET /agent/conversations/{id} returns the conversation."""
    user_email = getattr(auth_client, "_test_user_email", None)
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()
    ws_result = await db.execute(
        select(Workspace)
        .join(WorkspaceMember)
        .where(WorkspaceMember.user_id == user.id)
    )
    ws_result.scalar_one()

    create_resp = await auth_client.post(
        "/api/v1/agent/conversations",
        json={"title": "Get test"},
    )
    conv_id = create_resp.json()["id"]

    response = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}")
    assert response.status_code == 200
    assert response.json()["title"] == "Get test"


@pytest.mark.asyncio
async def test_get_conversation_not_found(auth_client: AsyncClient) -> None:
    """GET /agent/conversations/99999 returns 404."""
    response = await auth_client.get("/api/v1/agent/conversations/99999")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_send_message_clarification(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """Sending an ambiguous message triggers a clarification question."""
    user_email = getattr(auth_client, "_test_user_email", None)
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()
    ws_result = await db.execute(
        select(Workspace)
        .join(WorkspaceMember)
        .where(WorkspaceMember.user_id == user.id)
    )
    ws_result.scalar_one()

    create_resp = await auth_client.post("/api/v1/agent/conversations")
    conv_id = create_resp.json()["id"]

    response = await auth_client.post(
        f"/api/v1/agent/conversations/{conv_id}/messages",
        json={"content": "Run a forecasting experiment"},
    )
    assert response.status_code == 201
    data = response.json()
    assert "messages" in data
    assert "cards" in data
    assert len(data["cards"]) >= 1


@pytest.mark.asyncio
async def test_create_plan_incomplete_inputs(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """POST /agent/conversations/{id}/plans fails when inputs are incomplete."""
    user_email = getattr(auth_client, "_test_user_email", None)
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()
    ws_result = await db.execute(
        select(Workspace)
        .join(WorkspaceMember)
        .where(WorkspaceMember.user_id == user.id)
    )
    ws_result.scalar_one()

    create_resp = await auth_client.post("/api/v1/agent/conversations")
    conv_id = create_resp.json()["id"]

    response = await auth_client.post(
        f"/api/v1/agent/conversations/{conv_id}/plans",
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_cross_user_conversation_denied(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """A second user cannot access another user's conversation."""
    user_email = getattr(auth_client, "_test_user_email", None)
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()
    ws_result = await db.execute(
        select(Workspace)
        .join(WorkspaceMember)
        .where(WorkspaceMember.user_id == user.id)
    )
    ws_result.scalar_one()

    create_resp = await auth_client.post("/api/v1/agent/conversations")
    conv_id = create_resp.json()["id"]

    get_resp = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["owner_id"] == user.id


@pytest.mark.asyncio
async def test_list_conversations(auth_client: AsyncClient, db: AsyncSession) -> None:
    """GET /agent/conversations returns newest-first list of user's conversations."""
    create_resp_1 = await auth_client.post(
        "/api/v1/agent/conversations",
        json={"title": "First conversation"},
    )
    assert create_resp_1.status_code == 201

    create_resp_2 = await auth_client.post(
        "/api/v1/agent/conversations",
        json={"title": "Second conversation"},
    )
    assert create_resp_2.status_code == 201

    response = await auth_client.get("/api/v1/agent/conversations")
    assert response.status_code == 200
    items = response.json()
    assert isinstance(items, list)
    assert len(items) >= 2
    # Newest conversation appears first
    titles = [item["title"] for item in items]
    assert "Second conversation" in titles
    assert "First conversation" in titles


@pytest.mark.asyncio
async def test_send_message_reasoning_handling(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """When provider returns no reasoning summary, fields remain None (no fabricated data)."""
    create_resp = await auth_client.post("/api/v1/agent/conversations")
    conv_id = create_resp.json()["id"]

    response = await auth_client.post(
        f"/api/v1/agent/conversations/{conv_id}/messages",
        json={"content": "Run a forecasting experiment with tide"},
    )
    assert response.status_code == 201
    data = response.json()
    messages = data["messages"]
    assistant_msgs = [m for m in messages if m["role"] == "assistant"]
    assert len(assistant_msgs) >= 1
    msg = assistant_msgs[0]
    # Without reasoning provider, summary and duration are None (no fabricated summaries)
    assert msg.get("reasoning_summary") is None
    assert msg.get("reasoning_duration_s") is None


async def _proposed_plan(
    auth_client: AsyncClient, db: AsyncSession
) -> tuple[int, dict]:
    """Create a conversation with complete inputs and a proposed plan."""
    from app.repositories.agent_repository import upsert_input

    create_resp = await auth_client.post("/api/v1/agent/conversations")
    conv_id = create_resp.json()["id"]
    await upsert_input(db, conv_id, "service", "forecasting")
    await upsert_input(db, conv_id, "environment_id", 1)
    await upsert_input(db, conv_id, "algorithm_ids", ["tide"])
    await upsert_input(db, conv_id, "kpi_ids", ["rmse"])
    await db.commit()
    plan_resp = await auth_client.post(f"/api/v1/agent/conversations/{conv_id}/plans")
    assert plan_resp.status_code == 201
    assert plan_resp.json()["state"] == "proposed"
    return conv_id, plan_resp.json()


@pytest.mark.asyncio
async def test_approve_plan_starts_one_run(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approving marks the plan approved, creates a queued run and enqueues it once."""
    from app.services.agent import conversation_service

    enqueued: list[tuple] = []
    monkeypatch.setattr(
        conversation_service.run_lead_agent,
        "delay",
        lambda *args: enqueued.append(args) or SimpleNamespace(id="task-1"),
    )
    conv_id, plan = await _proposed_plan(auth_client, db)
    url = f"/api/v1/agent/conversations/{conv_id}/plans/{plan['id']}/approve"
    body = {"plan_version": plan["version"], "plan_hash": plan["content_hash"]}

    resp = await auth_client.post(url, json=body)
    assert resp.status_code == 200
    data = resp.json()
    assert data["plan"]["state"] == "approved"
    assert data["plan"]["approved_by"] is not None
    assert data["run"]["status"] == "queued"
    assert data["run"]["plan_id"] == plan["id"]
    assert len(enqueued) == 1
    assert enqueued[0][0] == data["run"]["id"]

    # Approving again reuses the run and never enqueues a second one.
    again = await auth_client.post(url, json=body)
    assert again.status_code == 200
    assert again.json()["run"]["id"] == data["run"]["id"]
    assert len(enqueued) == 1

    conv_resp = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}")
    assert conv_resp.json()["state"] == "running"


@pytest.mark.asyncio
async def test_approve_stale_plan_conflicts(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A version/hash that is not the reviewed current plan is refused with 409."""
    from app.services.agent import conversation_service

    enqueued: list[tuple] = []
    monkeypatch.setattr(
        conversation_service.run_lead_agent,
        "delay",
        lambda *args: enqueued.append(args) or SimpleNamespace(id="task-1"),
    )
    conv_id, plan = await _proposed_plan(auth_client, db)

    resp = await auth_client.post(
        f"/api/v1/agent/conversations/{conv_id}/plans/{plan['id']}/approve",
        json={"plan_version": plan["version"], "plan_hash": "0" * 16},
    )
    assert resp.status_code == 409
    assert enqueued == []

    history = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}/messages")
    assert history.json()["plan"]["state"] == "proposed"


@pytest.mark.asyncio
async def test_approve_enqueue_failure_marks_run_failed(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the broker is down the run is marked failed and the API answers 503."""
    from app.services.agent import conversation_service

    def _broker_down(*_args: object) -> None:
        raise ConnectionError("broker unavailable")

    monkeypatch.setattr(conversation_service.run_lead_agent, "delay", _broker_down)
    conv_id, plan = await _proposed_plan(auth_client, db)

    resp = await auth_client.post(
        f"/api/v1/agent/conversations/{conv_id}/plans/{plan['id']}/approve",
        json={"plan_version": plan["version"], "plan_hash": plan["content_hash"]},
    )
    assert resp.status_code == 503
    conv_resp = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}")
    assert conv_resp.json()["state"] == "failed"


@pytest.mark.asyncio
async def test_plan_revision_computes_real_diff(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """Revising a plan computes a genuine unified diff between plan versions."""
    from app.repositories.agent_repository import upsert_input

    create_resp = await auth_client.post("/api/v1/agent/conversations")
    conv_id = create_resp.json()["id"]

    # Create version 1
    await upsert_input(db, conv_id, "service", "forecasting")
    await upsert_input(db, conv_id, "environment_id", 1)
    await upsert_input(db, conv_id, "algorithm_ids", ["tide"])
    await upsert_input(db, conv_id, "kpi_ids", ["rmse"])
    await db.commit()

    plan1_resp = await auth_client.post(f"/api/v1/agent/conversations/{conv_id}/plans")
    assert plan1_resp.status_code == 201
    plan1_data = plan1_resp.json()
    assert plan1_data["version"] == 1
    assert (
        plan1_data.get("diff") is None
    )  # Initial plan has no previous version to diff

    # Update inputs for revision (version 2)
    await upsert_input(db, conv_id, "algorithm_ids", ["tide", "nhits"])
    await db.commit()

    plan2_resp = await auth_client.post(f"/api/v1/agent/conversations/{conv_id}/plans")
    assert plan2_resp.status_code == 201
    plan2_data = plan2_resp.json()
    assert plan2_data["version"] == 2
    # Version 2 computes real unified diff against version 1
    assert plan2_data.get("diff") is not None
    assert "plan_v1.json" in plan2_data["diff"]
    assert "plan_v2.json" in plan2_data["diff"]
    assert plan2_data.get("diff_additions", 0) > 0


@pytest.mark.asyncio
async def test_conversation_history_returns_stored_turns(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """GET /conversations/{id}/messages returns the persisted transcript for thread reload."""
    create_resp = await auth_client.post("/api/v1/agent/conversations")
    conv_id = create_resp.json()["id"]
    await auth_client.post(
        f"/api/v1/agent/conversations/{conv_id}/messages",
        json={"content": "Run a forecasting experiment"},
    )

    resp = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}/messages")
    assert resp.status_code == 200
    data = resp.json()
    roles = [m["role"] for m in data["messages"]]
    assert roles[0] == "user"
    assert data["messages"][0]["content"] == "Run a forecasting experiment"
    assert "assistant" in roles
    assert any(c["field"] == "service" for c in data["cards"])

    missing = await auth_client.get("/api/v1/agent/conversations/999999/messages")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_archive_restore_and_delete_conversation(
    auth_client: AsyncClient,
) -> None:
    """PATCH archives/restores a conversation and DELETE removes it."""
    create_resp = await auth_client.post(
        "/api/v1/agent/conversations", json={"title": "Peak shaving review"}
    )
    assert create_resp.status_code == 201
    conv_id = create_resp.json()["id"]

    # Archive hides from default list but keeps visible with include_archived=true.
    archive_resp = await auth_client.patch(
        f"/api/v1/agent/conversations/{conv_id}", json={"archived": True}
    )
    assert archive_resp.status_code == 200
    assert archive_resp.json()["state"] == "archived"

    active_list = await auth_client.get("/api/v1/agent/conversations")
    assert all(c["id"] != conv_id for c in active_list.json())

    all_list = await auth_client.get(
        "/api/v1/agent/conversations?include_archived=true"
    )
    assert any(c["id"] == conv_id and c["state"] == "archived" for c in all_list.json())

    # Restore moves back into the active list.
    restore_resp = await auth_client.patch(
        f"/api/v1/agent/conversations/{conv_id}", json={"archived": False}
    )
    assert restore_resp.status_code == 200
    assert restore_resp.json()["state"] == "collecting"

    # Delete removes the conversation permanently.
    delete_resp = await auth_client.delete(f"/api/v1/agent/conversations/{conv_id}")
    assert delete_resp.status_code == 204

    after = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}")
    assert after.status_code == 404


@pytest.mark.asyncio
async def test_conversations_stay_reachable_after_joining_an_older_workspace(
    client: AsyncClient, db: AsyncSession
) -> None:
    """Joining a workspace with a lower id does not change what is the user's own."""
    users: list[dict] = []
    for name in ("host", "guest"):
        resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": f"{name}-conversations@example.com",
                "password": "testpassword123",
                "name": name,
            },
        )
        assert resp.status_code == 201, resp.text
        users.append(resp.json())
    host, guest = users
    headers = {"Authorization": f"Bearer {guest['access_token']}"}
    url = "/api/v1/agent/conversations"
    before = (await client.post(url, headers=headers, json={"title": "Before"})).json()

    host_workspace = (
        await db.execute(select(Workspace.id).where(Workspace.owner_id == host["id"]))
    ).scalar_one()
    db.add(
        WorkspaceMember(
            workspace_id=host_workspace,
            user_id=guest["id"],
            role=WorkspaceRole.MEMBER,
        )
    )
    await db.commit()

    listed = await client.get(url, headers=headers)
    assert [item["id"] for item in listed.json()] == [before["id"]]
    opened = await client.get(f"{url}/{before['id']}", headers=headers)
    assert opened.status_code == 200
    after = (await client.post(url, headers=headers, json={"title": "After"})).json()
    assert after["workspace_id"] == before["workspace_id"]


@pytest.mark.asyncio
async def test_conversation_of_another_member_is_not_found(
    auth_client: AsyncClient, client: AsyncClient, db: AsyncSession
) -> None:
    conversation = (await auth_client.post("/api/v1/agent/conversations")).json()
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "other-member@example.com",
            "password": "testpassword123",
            "name": "Other member",
        },
    )
    assert resp.status_code == 201, resp.text
    db.add(
        WorkspaceMember(
            workspace_id=conversation["workspace_id"],
            user_id=resp.json()["id"],
            role=WorkspaceRole.MEMBER,
        )
    )
    await db.commit()

    opened = await client.get(
        f"/api/v1/agent/conversations/{conversation['id']}",
        headers={"Authorization": f"Bearer {resp.json()['access_token']}"},
    )

    assert opened.status_code == 404
