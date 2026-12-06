"""Tests for the unified job contract API, header-auth SSE, cancel, and schedules."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.jobs import get_job_service
from app.core.database import get_db
from app.main import app
from app.models.experiment_schedule import ExperimentSchedule
from app.schemas.job import JobKind, JobResponse, JobStatus, JobTrigger
from app.services.job_service import (
    JobService,
    create_in_memory_job_service,
)
from app.services.schedule_service import run_due_schedules
from tests.conftest import TestSession


def _parse_sse_frames(body: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse raw SSE text into a list of ``(event_name, json_payload)`` pairs."""
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in body.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            frames.append((event_name, json.loads("\n".join(data_lines))))
    return frames


async def _register_user(
    client: AsyncClient, prefix: str = "job-user"
) -> tuple[str, dict[str, str]]:
    unique = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{prefix}-{unique}@example.com",
            "password": "testpassword123",
            "name": f"Test {prefix}",
        },
    )
    assert resp.status_code == 201, f"Registration failed: {resp.text}"
    token = str(resp.json()["access_token"])
    return token, {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def job_env() -> AsyncGenerator[
    tuple[AsyncClient, JobService, list[str], list[str]], None
]:
    """Isolated HTTP client + in-memory JobService with dispatch/revoke recorders."""
    dispatched: list[str] = []
    revoked: list[str] = []

    def fake_dispatcher(job: JobResponse) -> str:
        task_id = f"celery-{len(dispatched) + 1}-{job.job_id[:8]}"
        dispatched.append(task_id)
        return task_id

    def fake_revoker(task_id: str) -> None:
        revoked.append(task_id)

    def fake_inspector(_task_id: str) -> None:
        return None

    service = create_in_memory_job_service(
        dispatcher=fake_dispatcher,
        revoker=fake_revoker,
        inspector=fake_inspector,
    )

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_job_service] = lambda: service

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, service, dispatched, revoked

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_job_lifecycle_start_progress_complete_fail_retry_cancel(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, dispatched, revoked = job_env
    _, headers = await _register_user(client, "lifecycle")

    # 1. Start a simulation job
    start_resp = await client.post(
        "/api/v1/jobs",
        headers=headers,
        json={
            "kind": "simulation",
            "name": "Annual PV dispatch",
            "payload": {"horizon_hours": 8760},
        },
    )
    assert start_resp.status_code == 201, start_resp.text
    job = start_resp.json()
    job_id = job["job_id"]
    assert job["kind"] == JobKind.SIMULATION.value
    assert job["status"] == JobStatus.QUEUED.value
    assert job["progress_pct"] == 0
    assert job["stage"] == "queued"
    assert job["trigger"] == JobTrigger.API.value
    assert job["retry_count"] == 0
    assert job["celery_task_id"] == dispatched[0]

    # 2. Inspect & list
    get_resp = await client.get(f"/api/v1/jobs/{job_id}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["job_id"] == job_id

    list_resp = await client.get(
        "/api/v1/jobs", headers=headers, params={"kind": "simulation"}
    )
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1
    assert list_resp.json()["items"][0]["job_id"] == job_id

    # 3. Record progress & complete
    await service.record_progress(
        job_id, 45, "solving_milp", message="Solving day 160/365"
    )
    running = (await client.get(f"/api/v1/jobs/{job_id}", headers=headers)).json()
    assert running["status"] == JobStatus.RUNNING.value
    assert running["progress_pct"] == 45
    assert running["stage"] == "solving_milp"
    assert running["started_at"] is not None

    await service.mark_completed(job_id, result={"self_consumption_pct": 68.4})
    done = (await client.get(f"/api/v1/jobs/{job_id}", headers=headers)).json()
    assert done["status"] == JobStatus.COMPLETED.value
    assert done["progress_pct"] == 100
    assert done["result"] == {"self_consumption_pct": 68.4}
    assert done["finished_at"] is not None

    # 4. Idempotent cancel on already-completed job does not revoke or mutate status
    cancel_done = await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)
    assert cancel_done.status_code == 200
    assert cancel_done.json()["status"] == JobStatus.COMPLETED.value
    assert cancel_done.json()["cancelled"] is False
    assert cancel_done.json()["already_terminal"] is True
    assert revoked == []

    # Retrying a completed job is rejected with 409 Conflict
    retry_completed = await client.post(f"/api/v1/jobs/{job_id}/retry", headers=headers)
    assert retry_completed.status_code == 409

    # 5. Fail -> Retry lifecycle
    fail_job_resp = await client.post(
        "/api/v1/jobs",
        headers=headers,
        json={"kind": "forecast", "name": "Load forecast"},
    )
    assert fail_job_resp.status_code == 201
    failed_id = fail_job_resp.json()["job_id"]
    await service.mark_failed(failed_id, "Solver convergence timeout")

    failed = (await client.get(f"/api/v1/jobs/{failed_id}", headers=headers)).json()
    assert failed["status"] == JobStatus.FAILED.value
    assert failed["error"] == "Solver convergence timeout"

    retry_resp = await client.post(f"/api/v1/jobs/{failed_id}/retry", headers=headers)
    assert retry_resp.status_code == 201, retry_resp.text
    retry_data = retry_resp.json()
    assert retry_data["retried_from_job_id"] == failed_id
    retried = retry_data["job"]
    assert retried["job_id"] != failed_id
    assert retried["parent_job_id"] == failed_id
    assert retried["retry_count"] == 1
    assert retried["trigger"] == JobTrigger.RETRY.value
    assert retried["status"] == JobStatus.QUEUED.value

    # 6. Cancel active job + idempotent second cancel + late progress ignored
    cancel_resp = await client.post(
        f"/api/v1/jobs/{retried['job_id']}/cancel", headers=headers
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == JobStatus.CANCELLED.value
    assert cancel_resp.json()["cancelled"] is True
    assert cancel_resp.json()["already_terminal"] is False
    assert revoked == [retried["celery_task_id"]]

    # Second cancel is idempotent and does not revoke twice
    cancel_again = await client.post(
        f"/api/v1/jobs/{retried['job_id']}/cancel", headers=headers
    )
    assert cancel_again.status_code == 200
    assert cancel_again.json()["status"] == JobStatus.CANCELLED.value
    assert cancel_again.json()["cancelled"] is True
    assert cancel_again.json()["already_terminal"] is True
    assert len(revoked) == 1

    # Late worker progress must not resurrect cancelled job
    await service.record_progress(retried["job_id"], 80, "late_update")
    after_late = (
        await client.get(f"/api/v1/jobs/{retried['job_id']}", headers=headers)
    ).json()
    assert after_late["status"] == JobStatus.CANCELLED.value


@pytest.mark.asyncio
async def test_sse_events_header_auth_and_rejects_query_tokens(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, _, _ = job_env
    token, headers = await _register_user(client, "sse-user")

    start_resp = await client.post(
        "/api/v1/jobs",
        headers=headers,
        json={"kind": "optimization", "name": "MPC run"},
    )
    assert start_resp.status_code == 201
    job_id = start_resp.json()["job_id"]

    # Record progress + completion so SSE replay streams all frames and terminates
    await service.record_progress(job_id, 50, "optimizing", message="Halfway done")
    await service.mark_completed(job_id, result={"cost_eur": 142.5})

    # Security: reject ?token=... WITHOUT Authorization header
    resp_q_only = await client.get(f"/api/v1/jobs/{job_id}/events?token={token}")
    assert resp_q_only.status_code == 400
    assert "Authorization header" in resp_q_only.json()["detail"]

    # Security: reject ?token=... EVEN WHEN a valid Authorization header is also sent
    resp_q_and_hdr = await client.get(
        f"/api/v1/jobs/{job_id}/events?token={token}",
        headers=headers,
    )
    assert resp_q_and_hdr.status_code == 400
    assert "Authorization header" in resp_q_and_hdr.json()["detail"]

    # Security: reject ?access_token=... with and without header
    resp_at_only = await client.get(
        f"/api/v1/jobs/{job_id}/events?access_token={token}"
    )
    assert resp_at_only.status_code == 400
    assert "Authorization header" in resp_at_only.json()["detail"]

    resp_at_and_hdr = await client.get(
        f"/api/v1/jobs/{job_id}/events?access_token={token}",
        headers=headers,
    )
    assert resp_at_and_hdr.status_code == 400

    for extra_key in ("jwt", "bearer", "authorization"):
        resp_extra = await client.get(
            f"/api/v1/jobs/{job_id}/events?{extra_key}={token}",
            headers=headers,
        )
        assert resp_extra.status_code == 400
        assert "Authorization header" in resp_extra.json()["detail"]

    # Security: reject missing Authorization header (no query token)
    resp_no_auth = await client.get(f"/api/v1/jobs/{job_id}/events")
    assert resp_no_auth.status_code in (401, 403)

    # Valid header-auth SSE stream
    sse_resp = await client.get(f"/api/v1/jobs/{job_id}/events", headers=headers)
    assert sse_resp.status_code == 200
    assert sse_resp.headers["content-type"].startswith("text/event-stream")
    assert "no-cache" in sse_resp.headers["cache-control"]

    frames = _parse_sse_frames(sse_resp.text)
    assert len(frames) == 3
    assert frames[0][0] == "progress"
    assert frames[0][1]["status"] == "queued"
    assert frames[0][1]["progress_pct"] == 0
    assert frames[1][0] == "progress"
    assert frames[1][1]["status"] == "running"
    assert frames[1][1]["progress_pct"] == 50
    assert frames[1][1]["stage"] == "optimizing"
    assert frames[2][0] == "completed"
    assert frames[2][1]["status"] == "completed"
    assert frames[2][1]["progress_pct"] == 100
    assert frames[2][1]["result"] == {"cost_eur": 142.5}


@pytest.mark.asyncio
async def test_sse_live_stream_delivers_progress_and_cancel_in_realtime(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, _, _ = job_env
    _, headers = await _register_user(client, "sse-live")

    start_resp = await client.post(
        "/api/v1/jobs",
        headers=headers,
        json={"kind": "experiment", "name": "Live watch"},
    )
    assert start_resp.status_code == 201
    job_id = start_resp.json()["job_id"]
    user_id = start_resp.json()["user_id"]

    received: list[str] = []

    async def consume() -> None:
        async for chunk in service.stream_events(
            job_id, user_id=user_id, heartbeat_seconds=1.0
        ):
            received.append(chunk)

    consumer_task = asyncio.create_task(consume())
    await asyncio.sleep(0.05)

    await service.record_progress(job_id, 30, "training", message="Epoch 3/10")
    await asyncio.sleep(0.05)
    cancel_resp = await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)
    assert cancel_resp.status_code == 200

    await asyncio.wait_for(consumer_task, timeout=2.0)

    frames = _parse_sse_frames("".join(received))
    event_names = [name for name, _ in frames]
    assert event_names == ["progress", "progress", "cancelled"]
    assert frames[1][1]["progress_pct"] == 30
    assert frames[2][1]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_cross_tenant_idor_and_workspace_isolation(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, _, _, _ = job_env
    _, headers_a = await _register_user(client, "tenant-a")
    _, headers_b = await _register_user(client, "tenant-b")

    # User A creates a workspace
    ws_resp = await client.post(
        "/api/v1/workspaces",
        headers=headers_a,
        json={"name": "Lab Workspace A"},
    )
    assert ws_resp.status_code == 201, ws_resp.text
    workspace_id = ws_resp.json()["id"]

    # User A starts a job scoped to that workspace
    start_resp = await client.post(
        "/api/v1/jobs",
        headers=headers_a,
        json={"kind": "simulation", "workspace_id": workspace_id},
    )
    assert start_resp.status_code == 201, start_resp.text
    job = start_resp.json()
    job_id = job["job_id"]
    celery_task_id = job["celery_task_id"]

    # User B cannot start a job in User A's workspace
    ws_forbid = await client.post(
        "/api/v1/jobs",
        headers=headers_b,
        json={"kind": "simulation", "workspace_id": workspace_id},
    )
    assert ws_forbid.status_code == 403

    # User B receives 404 on inspect, events, cancel, retry, and task status
    assert (
        await client.get(f"/api/v1/jobs/{job_id}", headers=headers_b)
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/jobs/{job_id}/events", headers=headers_b)
    ).status_code == 404
    assert (
        await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers_b)
    ).status_code == 404
    assert (
        await client.post(f"/api/v1/jobs/{job_id}/retry", headers=headers_b)
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/tasks/{celery_task_id}/status", headers=headers_b)
    ).status_code == 404

    # User B's job list is empty
    list_b = await client.get("/api/v1/jobs", headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 0

    # User A querying with a mismatched workspace header also gets 404
    wrong_ws = await client.get(
        f"/api/v1/jobs/{job_id}",
        headers={**headers_a, "X-Workspace-ID": str(workspace_id + 999)},
    )
    assert wrong_ws.status_code == 404

    # User A can inspect via backward-compatible /tasks/{task_id}/status
    task_status = await client.get(
        f"/api/v1/tasks/{celery_task_id}/status", headers=headers_a
    )
    assert task_status.status_code == 200
    assert task_status.json()["job_id"] == job_id
    assert task_status.json()["status"] == "queued"
    assert task_status.json()["state"] == "PENDING"

    # User A's job was NOT cancelled by User B's attempt
    still_queued = await client.get(f"/api/v1/jobs/{job_id}", headers=headers_a)
    assert still_queued.status_code == 200
    assert still_queued.json()["status"] == "queued"


@pytest.mark.asyncio
async def test_scheduled_run_uses_unified_job_contract(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, dispatched, revoked = job_env
    _, headers = await _register_user(client, "sched-owner")
    _, other_headers = await _register_user(client, "sched-other")

    # 1. Create a schedule through the API
    sched_resp = await client.post(
        "/api/v1/schedules",
        headers=headers,
        json={
            "name": "Morning Load Forecast",
            "interval_seconds": 3600,
            "template_config": {
                "engine_id": "innova",
                "service": "forecasting",
                "algorithm_ids": ["lightgbm"],
                "kpi_ids": ["rmse"],
            },
        },
    )
    assert sched_resp.status_code == 201, sched_resp.text
    schedule_id = sched_resp.json()["id"]

    # 2. Mark schedule due in the DB and invoke run_due_schedules (beat path)
    async with TestSession() as db:
        result = await db.execute(
            select(ExperimentSchedule).where(ExperimentSchedule.id == schedule_id)
        )
        sched_row = result.scalar_one()
        sched_row.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
        await db.commit()

        jobs = await run_due_schedules(db, job_service=service)

    assert len(jobs) == 1
    scheduled_job = jobs[0]
    assert scheduled_job.kind == JobKind.SCHEDULED
    assert scheduled_job.trigger == JobTrigger.SCHEDULE
    assert scheduled_job.schedule_id == schedule_id
    assert scheduled_job.target_id is not None
    assert scheduled_job.celery_task_id == dispatched[0]

    # 3. Scheduled job is inspectable, listable, watchable (SSE), and cancellable via /api/v1/jobs
    get_resp = await client.get(f"/api/v1/jobs/{scheduled_job.job_id}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["schedule_id"] == schedule_id
    assert get_resp.json()["trigger"] == "schedule"

    list_resp = await client.get(
        "/api/v1/jobs", headers=headers, params={"schedule_id": schedule_id}
    )
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    # Cancel scheduled job through /api/v1/jobs/{job_id}/cancel
    cancel_resp = await client.post(
        f"/api/v1/jobs/{scheduled_job.job_id}/cancel", headers=headers
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"
    assert revoked == [scheduled_job.celery_task_id]

    # Watch SSE replay for the cancelled scheduled job using header auth
    sse_resp = await client.get(
        f"/api/v1/jobs/{scheduled_job.job_id}/events", headers=headers
    )
    assert sse_resp.status_code == 200
    frames = _parse_sse_frames(sse_resp.text)
    assert frames[-1][0] == "cancelled"
    assert frames[-1][1]["status"] == "cancelled"

    # 4. Triggering a schedule on demand via POST /schedules/{id}/trigger uses same contract
    other_trigger = await client.post(
        f"/api/v1/schedules/{schedule_id}/trigger", headers=other_headers
    )
    assert other_trigger.status_code == 403

    trigger_resp = await client.post(
        f"/api/v1/schedules/{schedule_id}/trigger", headers=headers
    )
    assert trigger_resp.status_code == 201, trigger_resp.text
    triggered_job = trigger_resp.json()
    assert triggered_job["schedule_id"] == schedule_id
    assert triggered_job["trigger"] == "schedule"
    assert triggered_job["kind"] == "scheduled"

    # Confirm the on-demand scheduled job is visible in /api/v1/jobs
    inspect_triggered = await client.get(
        f"/api/v1/jobs/{triggered_job['job_id']}", headers=headers
    )
    assert inspect_triggered.status_code == 200
    assert inspect_triggered.json()["schedule_id"] == schedule_id


@pytest.mark.asyncio
async def test_celery_state_sync_maps_progress_and_soft_failure() -> None:
    """JobService syncs Celery PROGRESS and soft-FAILED task payloads accurately."""
    celery_snapshot: dict[str, Any] = {
        "state": "PROGRESS",
        "info": {"percent": 65, "step": "forecasting"},
        "ready": False,
        "result": None,
    }

    service = create_in_memory_job_service(
        dispatcher=lambda job: f"task-{job.job_id[:6]}",
        revoker=lambda _tid: None,
        inspector=lambda _tid: celery_snapshot,
    )

    job = await service.start_job(
        user_id=7,
        kind=JobKind.EXPERIMENT,
        target_id=42,
    )

    synced_running = await service.get_job(job.job_id, user_id=7)
    assert synced_running.status == JobStatus.RUNNING
    assert synced_running.progress_pct == 65
    assert synced_running.stage == "forecasting"

    # Experiment/simulation tasks return {"status": "FAILED", "error": ...} inside SUCCESS
    celery_snapshot.update(
        {
            "state": "SUCCESS",
            "info": None,
            "ready": True,
            "result": {"status": "FAILED", "error": "Input dataset missing column"},
        }
    )
    synced_failed = await service.get_job(job.job_id, user_id=7)
    assert synced_failed.status == JobStatus.FAILED
    assert synced_failed.error == "Input dataset missing column"


@pytest.mark.asyncio
async def test_redis_job_store_falls_back_cleanly_when_redis_unreachable() -> None:
    """RedisJobStore degrades to in-memory storage if Redis cannot be reached."""
    from app.repositories.job_store import RedisJobStore

    store = RedisJobStore(
        "redis://127.0.0.1:1/0",
        key_prefix=f"test-fallback-{uuid.uuid4().hex[:6]}",
    )
    service = JobService(
        store=store,
        dispatcher=lambda job: f"fallback-{job.job_id[:6]}",
        revoker=lambda _tid: None,
        inspector=lambda _tid: None,
    )

    job = await service.start_job(
        user_id=99,
        kind=JobKind.FORECAST,
        name="Offline fallback run",
    )
    fetched = await service.get_job(job.job_id, user_id=99)
    assert fetched.job_id == job.job_id
    assert fetched.status == JobStatus.QUEUED

    await service.record_progress(job.job_id, 50, "running", message="Halfway")
    cancel_res = await service.cancel_job(job.job_id, user_id=99)
    assert cancel_res.status == JobStatus.CANCELLED
    assert cancel_res.cancelled is True

    frames: list[str] = []
    async for chunk in service.stream_events(job.job_id, user_id=99):
        frames.append(chunk)
    parsed = _parse_sse_frames("".join(frames))
    assert parsed[-1][0] == "cancelled"


@pytest.mark.asyncio
async def test_start_job_enforces_target_id_and_schedule_id_ownership(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    """User B cannot start jobs referencing User A's simulation, run, experiment, or schedule."""
    from app.models.enums import (
        AlgorithmType,
        Country,
        EnvironmentType,
        ScenarioStrategy,
        SimulationScope,
    )
    from app.models.environment import Environment
    from app.models.environment_run import EnvironmentRun
    from app.models.scenario import Scenario
    from app.models.simulation import Simulation
    from app.models.strategy import Strategy
    from app.models.user import User
    from app.repositories.experiment_repository import create_experiment

    client, _, dispatched, _ = job_env
    _, headers_a = await _register_user(client, "owner-a")
    _, headers_b = await _register_user(client, "attacker-b")

    # Resolve User A's DB id via /auth/me or schedules creation
    sched_resp = await client.post(
        "/api/v1/schedules",
        headers=headers_a,
        json={
            "name": "Owner A Schedule",
            "interval_seconds": 3600,
            "template_config": {
                "engine_id": "innova",
                "service": "forecasting",
                "algorithm_ids": ["lightgbm"],
                "kpi_ids": ["rmse"],
            },
        },
    )
    assert sched_resp.status_code == 201, sched_resp.text
    schedule_a_id = int(sched_resp.json()["id"])
    owner_a_id = int(sched_resp.json()["owner_id"])

    # Seed owned Environment -> Scenario -> Strategy -> Simulation, EnvironmentRun, Experiment
    async with TestSession() as db:
        owner_row = (
            await db.execute(select(User).where(User.id == owner_a_id))
        ).scalar_one()
        env = Environment(
            name="Owner A Env",
            environment_type=EnvironmentType.LEC,
            country=Country.NL,
            user_id=owner_row.id,
        )
        db.add(env)
        await db.flush()

        scenario = Scenario(
            name="Base Scenario",
            strategy=ScenarioStrategy.BALANCED,
            environment_id=env.id,
        )
        db.add(scenario)
        await db.flush()

        strategy = Strategy(
            name="Network MILP",
            scenario_id=scenario.id,
            scope=SimulationScope.NETWORK,
            algorithm=AlgorithmType.MILP,
        )
        db.add(strategy)
        await db.flush()

        sim = Simulation(strategy_id=strategy.id)
        db.add(sim)

        env_run = EnvironmentRun(environment_id=env.id, algorithm="milp")
        db.add(env_run)
        await db.commit()
        await db.refresh(sim)
        await db.refresh(env_run)

        exp = await create_experiment(
            db,
            created_by=owner_row.id,
            environment_id=env.id,
            name="Owner A Exp",
            engine_id="innova",
            service="forecasting",
            dataset_id=None,
            target_column=None,
            baseline_column=None,
            covariate_columns=[],
            algorithm_ids=["lightgbm"],
            kpi_ids=["rmse"],
        )
        sim_id = sim.id
        run_id = env_run.id
        exp_id = exp.id

    # User B must receive 404 for every foreign target_id and schedule_id, with zero dispatches
    for body in (
        {"kind": "simulation", "target_id": sim_id},
        {"kind": "optimization", "target_id": sim_id},
        {"kind": "environment_run", "target_id": run_id},
        {"kind": "experiment", "target_id": exp_id},
        {"kind": "forecast", "target_id": exp_id},
        {"kind": "scheduled", "target_id": exp_id},
        {"kind": "scheduled", "schedule_id": schedule_a_id},
        {"kind": "simulation", "target_id": 999_999},
    ):
        resp = await client.post("/api/v1/jobs", headers=headers_b, json=body)
        assert resp.status_code == 404, (
            f"Expected 404 for {body}, got {resp.status_code}"
        )

    assert dispatched == []

    # User A succeeds for their own targets and schedule
    for body in (
        {"kind": "simulation", "target_id": sim_id},
        {"kind": "optimization", "target_id": sim_id},
        {"kind": "environment_run", "target_id": run_id},
        {"kind": "experiment", "target_id": exp_id},
        {"kind": "scheduled", "target_id": exp_id, "schedule_id": schedule_a_id},
    ):
        resp = await client.post("/api/v1/jobs", headers=headers_a, json=body)
        assert resp.status_code == 201, f"Expected 201 for {body}, got {resp.text}"

    assert len(dispatched) == 5


@pytest.mark.asyncio
async def test_schedule_trigger_rejects_foreign_or_invalid_workspace_id(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    """Non-member cannot trigger a schedule referencing another user's workspace_id."""
    from app.models.experiment import Experiment

    client, _, dispatched, _ = job_env
    _, headers_a = await _register_user(client, "ws-owner-a")
    _, headers_b = await _register_user(client, "ws-nonmember-b")

    ws_resp = await client.post(
        "/api/v1/workspaces",
        headers=headers_a,
        json={"name": "Private Lab Workspace"},
    )
    assert ws_resp.status_code == 201
    ws_a_id = int(ws_resp.json()["id"])

    # User B creates a schedule pointing to User A's workspace
    sched_foreign = await client.post(
        "/api/v1/schedules",
        headers=headers_b,
        json={
            "name": "Foreign Workspace Schedule",
            "interval_seconds": 3600,
            "template_config": {
                "workspace_id": ws_a_id,
                "engine_id": "innova",
                "service": "forecasting",
            },
        },
    )
    assert sched_foreign.status_code == 201
    foreign_sched_id = int(sched_foreign.json()["id"])

    trigger_forbid = await client.post(
        f"/api/v1/schedules/{foreign_sched_id}/trigger", headers=headers_b
    )
    assert trigger_forbid.status_code == 403
    assert dispatched == []

    # Verify no Experiment row was created for the rejected schedule trigger
    async with TestSession() as db:
        exps = (
            (
                await db.execute(
                    select(Experiment).where(
                        Experiment.source_schedule_id == foreign_sched_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert exps == []

    # User B creates a schedule with an invalid non-int workspace_id
    sched_bad = await client.post(
        "/api/v1/schedules",
        headers=headers_b,
        json={
            "name": "Bad Workspace Type Schedule",
            "interval_seconds": 3600,
            "template_config": {
                "workspace_id": "not-an-int",
                "engine_id": "innova",
                "service": "forecasting",
            },
        },
    )
    assert sched_bad.status_code == 201
    bad_sched_id = int(sched_bad.json()["id"])

    trigger_bad = await client.post(
        f"/api/v1/schedules/{bad_sched_id}/trigger", headers=headers_b
    )
    assert trigger_bad.status_code == 422


@pytest.mark.asyncio
async def test_redis_pubsub_survives_idle_timeouts_and_propagates_caller_errors() -> (
    None
):
    """RedisJobStore.subscribe survives idle TimeoutError/None and propagates caller exceptions."""
    from app.repositories.job_store import RedisJobStore
    from app.schemas.job import JobProgressEvent

    event_payload = JobProgressEvent(
        job_id="job-pubsub-1",
        event="progress",
        status=JobStatus.RUNNING,
        progress_pct=42,
        stage="solving",
        message="After idle interval",
        timestamp=datetime.now(UTC),
    )

    class _FakePubSub:
        def __init__(self, responses: list[Any]) -> None:
            self._responses = list(responses)
            self.subscribed: list[str] = []
            self.unsubscribed: list[str] = []
            self.closed = False

        async def subscribe(self, channel: str) -> None:
            self.subscribed.append(channel)

        async def get_message(
            self,
            *,
            ignore_subscribe_messages: bool = True,
            timeout: float = 1.0,
        ) -> Any:
            if self._responses:
                nxt = self._responses.pop(0)
                if isinstance(nxt, BaseException):
                    raise nxt
                return nxt
            await asyncio.sleep(0.02)
            return None

        async def unsubscribe(self, channel: str) -> None:
            self.unsubscribed.append(channel)

        async def aclose(self) -> None:
            self.closed = True

    class _FakeRedisClient:
        def __init__(self, pubsub_obj: _FakePubSub) -> None:
            self._pubsub_obj = pubsub_obj

        def pubsub(self) -> _FakePubSub:
            return self._pubsub_obj

    # 1. Idle None + TimeoutError must NOT terminate _pump_pubsub; subsequent event arrives
    fake_pubsub_idle = _FakePubSub(
        [
            None,
            TimeoutError("simulated 2s socket idle"),
            None,
            {"type": "message", "data": event_payload.model_dump_json()},
        ]
    )
    store = RedisJobStore("redis://unused/0")
    store._get_pubsub_client = lambda: _FakeRedisClient(fake_pubsub_idle)  # type: ignore[method-assign]

    async with store.subscribe("job-pubsub-1") as queue:
        received = await asyncio.wait_for(queue.get(), timeout=1.0)
        assert received.job_id == "job-pubsub-1"
        assert received.progress_pct == 42
        assert received.stage == "solving"

    assert fake_pubsub_idle.closed is True
    assert len(fake_pubsub_idle.unsubscribed) == 1

    # 2. Exception raised by caller inside `async with store.subscribe(...)` propagates cleanly
    fake_pubsub_err = _FakePubSub([None])
    store._get_pubsub_client = lambda: _FakeRedisClient(fake_pubsub_err)  # type: ignore[method-assign]

    class _ClientDisconnectedError(RuntimeError):
        pass

    with pytest.raises(_ClientDisconnectedError, match="client disconnected"):
        async with store.subscribe("job-pubsub-err"):
            raise _ClientDisconnectedError("client disconnected")

    assert fake_pubsub_err.closed is True
    assert len(fake_pubsub_err.unsubscribed) == 1


@pytest.mark.asyncio
async def test_redis_store_does_not_leak_to_fallback_and_memory_store_is_bounded() -> (
    None
):
    """Healthy Redis writes never populate _fallback; InMemoryJobStore evicts past max_jobs."""
    from app.repositories.job_store import InMemoryJobStore, RedisJobStore
    from app.schemas.job import JobProgressEvent

    class _FakePipe:
        def __init__(self) -> None:
            self.ops: list[tuple[str, Any]] = []

        def set(self, key: str, val: str, ex: int | None = None) -> None:
            self.ops.append(("set", key))

        def zadd(self, key: str, mapping: dict[str, float]) -> None:
            self.ops.append(("zadd", key))

        def expire(self, key: str, ttl: int) -> None:
            self.ops.append(("expire", key))

        def rpush(self, key: str, val: str) -> None:
            self.ops.append(("rpush", key))

        def ltrim(self, key: str, start: int, end: int) -> None:
            self.ops.append(("ltrim", key))

        def publish(self, channel: str, val: str) -> None:
            self.ops.append(("publish", channel))

        async def execute(self) -> list[Any]:
            return [True for _ in self.ops]

    class _HealthyFakeRedis:
        def pipeline(self) -> _FakePipe:
            return _FakePipe()

    redis_store = RedisJobStore("redis://unused/0")
    redis_store._get_client = lambda: _HealthyFakeRedis()  # type: ignore[method-assign]

    now = datetime.now(UTC)
    sample_job = JobResponse(
        job_id="redis-only-1",
        celery_task_id="task-redis-1",
        kind=JobKind.SIMULATION,
        status=JobStatus.QUEUED,
        user_id=1,
        created_at=now,
        updated_at=now,
    )
    await redis_store.save(sample_job)
    await redis_store.append_event(
        sample_job.job_id,
        JobProgressEvent(
            job_id=sample_job.job_id,
            event="progress",
            status=JobStatus.QUEUED,
            progress_pct=0,
            stage="queued",
            timestamp=now,
        ),
    )

    assert await redis_store._fallback.get("redis-only-1") is None
    assert await redis_store._fallback.get_events("redis-only-1") == []

    # Bounded InMemoryJobStore evicts oldest terminal jobs when cap exceeded
    mem_store = InMemoryJobStore(max_jobs=3)
    for idx in range(5):
        t = now + timedelta(seconds=idx)
        await mem_store.save(
            JobResponse(
                job_id=f"mem-{idx}",
                celery_task_id=f"task-mem-{idx}",
                kind=JobKind.FORECAST,
                status=JobStatus.COMPLETED if idx < 3 else JobStatus.RUNNING,
                user_id=1,
                created_at=t,
                updated_at=t,
            )
        )

    items, total = await mem_store.list_for_user(1)
    assert total == 3
    remaining_ids = {j.job_id for j in items}
    assert remaining_ids == {"mem-2", "mem-3", "mem-4"}
    assert await mem_store.get_by_celery_task_id("task-mem-0") is None
