"""Cancel agent run: queued revoke, running checkpoint, idempotency, ownership."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentRun, SpecialistTask
from app.models.enums import AgentRunState, ExperimentStatus, SpecialistTaskState
from app.models.experiment import Experiment
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.services.agent.contracts import ToolCallProposed
from app.services.agent.gateway import AgentModelGateway
from app.services.agent.providers.fake import FakeAgentModelAdapter
from app.tasks.agent_task import execute_lead_run


async def _approved_run(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, dict[str, Any]]:
    from app.repositories.agent_repository import upsert_input
    from app.services.agent import conversation_service

    monkeypatch.setattr(
        conversation_service.run_lead_agent,
        "delay",
        lambda *args: SimpleNamespace(id="celery-task-1"),
    )
    conv_id = (await auth_client.post("/api/v1/agent/conversations")).json()["id"]
    await upsert_input(db, conv_id, "service", "forecasting")
    await upsert_input(db, conv_id, "environment_id", 1)
    await upsert_input(db, conv_id, "algorithm_ids", ["tide"])
    await upsert_input(db, conv_id, "kpi_ids", ["rmse"])
    await db.commit()
    plan = (
        await auth_client.post(f"/api/v1/agent/conversations/{conv_id}/plans")
    ).json()
    resp = await auth_client.post(
        f"/api/v1/agent/conversations/{conv_id}/plans/{plan['id']}/approve",
        json={"plan_version": plan["version"], "plan_hash": plan["content_hash"]},
    )
    assert resp.status_code == 200
    return conv_id, resp.json()["run"]


async def _ids(auth_client: AsyncClient, db: AsyncSession) -> tuple[int, int]:
    email = getattr(auth_client, "_test_user_email", None)
    user = (await db.execute(select(User).where(User.email == email))).scalar_one()
    ws = (
        await db.execute(
            select(Workspace)
            .join(WorkspaceMember)
            .where(WorkspaceMember.user_id == user.id)
        )
    ).scalar_one()
    return user.id, ws.id


def _cancel_url(conv_id: int, run_id: int) -> str:
    return f"/api/v1/agent/conversations/{conv_id}/runs/{run_id}/cancel"


@pytest.mark.asyncio
async def test_cancel_queued_run_revokes_and_cancels(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import run_cancellation

    revoked: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(
        run_cancellation.celery_app.control,
        "revoke",
        lambda *a, **kw: revoked.append((a, kw)),
    )
    conv_id, run = await _approved_run(auth_client, db, monkeypatch)
    stored = await db.get(AgentRun, run["id"])
    assert stored is not None and stored.celery_task_id == "celery-task-1"

    resp = await auth_client.post(_cancel_url(conv_id, run["id"]))

    assert resp.status_code == 202
    body = resp.json()["run"]
    assert body["status"] == AgentRunState.CANCELLED
    assert body["finished_at"] is not None
    assert revoked == [(("celery-task-1",), {})]
    assert resp.json()["conversation"]["state"] == "cancelled"

    # A worker that still picks the task up exits without running it.
    user_id, ws_id = await _ids(auth_client, db)
    adapter = FakeAgentModelAdapter()
    result = await execute_lead_run(
        db, AgentModelGateway(adapter=adapter), run["id"], conv_id, {}, user_id, ws_id
    )
    assert result["status"] == AgentRunState.CANCELLED
    assert adapter.call_count == 0


@pytest.mark.asyncio
async def test_cancel_running_run_stops_worker_before_next_tool_call(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import experiment_command_service

    conv_id, run = await _approved_run(auth_client, db, monkeypatch)
    user_id, ws_id = await _ids(auth_client, db)
    db.add(
        SpecialistTask(
            run_id=run["id"],
            specialist_type="forecast",
            purpose="p",
            status=SpecialistTaskState.RUNNING,
        )
    )
    await db.commit()

    enqueued: list[dict[str, Any]] = []
    cancel_bodies: list[dict[str, Any]] = []
    cancel_bodies_conv: list[str] = []

    async def _fake_enqueue(_db: AsyncSession, **kwargs: Any) -> dict[str, Any]:
        enqueued.append(kwargs)
        # The user cancels while the first child experiment is being enqueued.
        resp = await auth_client.post(_cancel_url(conv_id, run["id"]))
        assert resp.status_code == 202
        cancel_bodies.append(resp.json()["run"])
        cancel_bodies_conv.append(resp.json()["conversation"]["state"])
        return {"id": len(enqueued), "task_id": f"exp-{len(enqueued)}"}

    monkeypatch.setattr(experiment_command_service, "create_and_enqueue", _fake_enqueue)
    monkeypatch.setattr(
        "app.services.agent.tool_registry.is_tool_allowed", lambda *_: True
    )
    adapter = FakeAgentModelAdapter(
        events=[
            ToolCallProposed(call_id="c1", name="create_experiment", arguments={}),
            ToolCallProposed(call_id="c2", name="create_experiment", arguments={}),
        ]
    )

    result = await execute_lead_run(
        db, AgentModelGateway(adapter=adapter), run["id"], conv_id, {}, user_id, ws_id
    )

    assert result["status"] == AgentRunState.CANCELLED
    assert len(enqueued) == 1  # second tool call never happened
    assert cancel_bodies[0]["status"] == AgentRunState.RUNNING
    assert cancel_bodies_conv[0] == "running"
    conv_resp = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}")
    assert conv_resp.json()["state"] == "cancelled"
    assert cancel_bodies[0]["cancellation_requested_at"] is not None
    stored = await db.get(AgentRun, run["id"])
    assert stored is not None
    await db.refresh(stored)
    assert stored.status == AgentRunState.CANCELLED
    assert stored.finished_at is not None
    specialist = (
        await db.execute(
            select(SpecialistTask).where(SpecialistTask.run_id == run["id"])
        )
    ).scalar_one()
    assert specialist.status == SpecialistTaskState.CANCELLED


@pytest.mark.asyncio
async def test_cancel_requested_after_last_tool_call_wins_over_completion(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Completion race: a cancel landing after the last tool call is honoured."""
    from app.services import experiment_command_service

    conv_id, run = await _approved_run(auth_client, db, monkeypatch)
    user_id, ws_id = await _ids(auth_client, db)

    async def _fake_enqueue(_db: AsyncSession, **_kwargs: Any) -> dict[str, Any]:
        resp = await auth_client.post(_cancel_url(conv_id, run["id"]))
        assert resp.status_code == 202
        return {"id": 1, "task_id": "exp-1"}

    monkeypatch.setattr(experiment_command_service, "create_and_enqueue", _fake_enqueue)
    monkeypatch.setattr(
        "app.services.agent.tool_registry.is_tool_allowed", lambda *_: True
    )
    adapter = FakeAgentModelAdapter(
        events=[ToolCallProposed(call_id="c1", name="create_experiment", arguments={})]
    )

    result = await execute_lead_run(
        db, AgentModelGateway(adapter=adapter), run["id"], conv_id, {}, user_id, ws_id
    )

    assert result["status"] == AgentRunState.CANCELLED
    resp = await auth_client.post(_cancel_url(conv_id, run["id"]))
    assert resp.json()["run"]["status"] == AgentRunState.CANCELLED


@pytest.mark.asyncio
async def test_cancel_terminal_run_is_idempotent(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import run_cancellation

    revoked: list[Any] = []
    monkeypatch.setattr(
        run_cancellation.celery_app.control, "revoke", lambda *a: revoked.append(a)
    )
    conv_id, run = await _approved_run(auth_client, db, monkeypatch)
    user_id, ws_id = await _ids(auth_client, db)
    result = await execute_lead_run(
        db,
        AgentModelGateway(adapter=FakeAgentModelAdapter()),
        run["id"],
        conv_id,
        {},
        user_id,
        ws_id,
    )
    assert result["status"] == "completed"

    first = await auth_client.post(_cancel_url(conv_id, run["id"]))
    second = await auth_client.post(_cancel_url(conv_id, run["id"]))

    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert first.json()["run"]["status"] == AgentRunState.COMPLETED
    assert first.json()["run"]["cancellation_requested_at"] is None
    assert revoked == []
    assert first.json()["conversation"]["state"] == "completed"
    history = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}/messages")
    assert history.json()["run"]["id"] == run["id"]
    assert history.json()["run"]["status"] == AgentRunState.COMPLETED


@pytest.mark.asyncio
async def test_failed_run_settles_conversation_failed(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv_id, run = await _approved_run(auth_client, db, monkeypatch)
    user_id, ws_id = await _ids(auth_client, db)

    async def _boom(_request: object) -> list[object]:
        raise RuntimeError("model down")

    gateway = SimpleNamespace(stream=_boom)
    result = await execute_lead_run(
        db,
        gateway,  # type: ignore[arg-type]
        run["id"],
        conv_id,
        {},
        user_id,
        ws_id,
    )

    assert result["status"] == "failed"
    conv_resp = await auth_client.get(f"/api/v1/agent/conversations/{conv_id}")
    assert conv_resp.json()["state"] == "failed"


@pytest.mark.asyncio
async def test_cancel_revokes_queued_children_and_counts_running_ones(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.repositories.agent_repository import append_event
    from app.services.agent import run_cancellation

    revoked: list[Any] = []
    monkeypatch.setattr(
        run_cancellation.celery_app.control, "revoke", lambda *a: revoked.append(a)
    )
    conv_id, run = await _approved_run(auth_client, db, monkeypatch)
    user_id, _ws_id = await _ids(auth_client, db)
    stored_run = await db.get(AgentRun, run["id"])
    assert stored_run is not None
    stored_run.status = AgentRunState.RUNNING

    def _exp(status: ExperimentStatus, task_id: str) -> Experiment:
        return Experiment(
            created_by=user_id,
            name=f"child-{task_id}",
            engine_id="tide",
            service="forecasting",
            status=status,
            task_id=task_id,
        )

    queued, running, unrelated = (
        _exp(ExperimentStatus.QUEUED, "exp-q"),
        _exp(ExperimentStatus.RUNNING, "exp-r"),
        _exp(ExperimentStatus.QUEUED, "exp-other"),
    )
    db.add_all([queued, running, unrelated])
    await db.flush()
    for exp in (queued, running):
        await append_event(
            db,
            run["id"],
            conv_id,
            "experiment_created",
            {"experiment_id": exp.id, "task_id": exp.task_id},
        )
    await db.commit()

    resp = await auth_client.post(_cancel_url(conv_id, run["id"]))

    assert resp.status_code == 202
    body = resp.json()["run"]
    assert body["status"] == AgentRunState.RUNNING
    assert body["cancellation_requested_at"] is not None
    assert body["running_children"] == 1
    assert revoked == [("exp-q",)]
    for exp in (queued, running, unrelated):
        await db.refresh(exp)
    assert queued.status == ExperimentStatus.CANCELLED
    assert queued.completed_at is not None
    assert running.status == ExperimentStatus.CANCELLED
    assert unrelated.status == ExperimentStatus.QUEUED


@pytest.mark.asyncio
async def test_cancel_by_foreign_user_is_denied(
    auth_client: AsyncClient,
    client: AsyncClient,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conv_id, run = await _approved_run(auth_client, db, monkeypatch)
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"intruder-{uuid.uuid4().hex[:8]}@example.com",
            "password": "testpassword123",
            "name": "Intruder",
        },
    )
    assert reg.status_code == 201
    client.headers["Authorization"] = f"Bearer {reg.json()['access_token']}"

    resp = await client.post(_cancel_url(conv_id, run["id"]))

    assert resp.status_code == 404
    stored = await db.get(AgentRun, run["id"])
    assert stored is not None
    await db.refresh(stored)
    assert stored.status == AgentRunState.QUEUED
    assert stored.cancellation_requested_at is None


@pytest.mark.asyncio
async def test_cancel_run_of_other_conversation_is_denied(
    auth_client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _conv_id, run = await _approved_run(auth_client, db, monkeypatch)
    other = (await auth_client.post("/api/v1/agent/conversations")).json()["id"]

    resp = await auth_client.post(_cancel_url(other, run["id"]))

    assert resp.status_code == 404
