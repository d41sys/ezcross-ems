"""Tests for the unified job contract API, header-auth SSE, cancel, and schedules."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.jobs import get_job_service
from app.core.database import get_db
from app.main import app
from app.models.enums import (
    AlgorithmType,
    Country,
    EnvironmentType,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
)
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.experiment import Experiment, ExperimentStatus
from app.models.experiment_schedule import ExperimentSchedule
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.repositories.experiment_repository import (
    add_experiment_logs,
    set_experiment_task,
    update_experiment_results,
    update_experiment_status,
)
from app.repositories.run_handover import RunTakenError, take_run
from app.repositories.simulation import update_simulation_results
from app.schemas.job import JobKind, JobResponse, JobStatus, JobTrigger
from app.services.environment_run_runner import run_environment_run
from app.services.experiment_runner import run_experiment
from app.services.job_service import (
    JobService,
    JobStateError,
    JobWorkspaceAccessError,
    create_in_memory_job_service,
)
from app.services.schedule_service import run_due_schedules
from app.services.simulation_runner import run_simulation
from tests.conftest import TestSession, wait_until_blocking

pytestmark = pytest.mark.db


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


async def _seed_runs(owner_id: int) -> tuple[int, int]:
    """A simulation and an environment run that wait, of this owner."""
    async with TestSession() as db:
        env = Environment(
            name="Owner A Env",
            environment_type=EnvironmentType.LEC,
            country=Country.NL,
            user_id=owner_id,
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
        return sim.id, env_run.id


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

    from app.core.rate_limit import limiter as _auth_rate_limiter

    _auth_rate_limiter.reset()
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_job_service] = lambda: service

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c, service, dispatched, revoked

    app.dependency_overrides.clear()
    _auth_rate_limiter.reset()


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

    # Its run is over too, and waits again when the job is retried.
    async def status_of_run() -> str:
        schedule = await client.get(f"/api/v1/schedules/{schedule_id}", headers=headers)
        return str(schedule.json()["recent_runs"][0]["status"])

    assert await status_of_run() == "cancelled"
    retried = await client.post(
        f"/api/v1/jobs/{scheduled_job.job_id}/retry", headers=headers
    )
    assert retried.status_code == 201
    assert await status_of_run() == "queued"
    await client.post(
        f"/api/v1/jobs/{retried.json()['job']['job_id']}/cancel", headers=headers
    )
    assert await status_of_run() == "cancelled"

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
async def test_run_now_makes_one_run_and_leaves_the_next_usual_time(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, dispatched, _ = job_env
    _, headers = await _register_user(client, "run-now")
    made = await client.post(
        "/api/v1/schedules",
        headers=headers,
        json={
            "name": "Morning",
            "cron_expression": "0 6 * * *",
            "template_config": {"service": "forecasting"},
        },
    )
    url = f"/api/v1/schedules/{made.json()['id']}"
    usual = made.json()["next_run_at"]
    paused = await client.patch(url, headers=headers, json={"enabled": False})
    assert paused.json()["next_run_at"] == usual

    answers = await asyncio.gather(
        *(client.post(f"{url}/trigger", headers=headers) for _ in range(3))
    )
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409]
    assert len(dispatched) == 1
    now = (await client.get(url, headers=headers)).json()
    assert [run["status"] for run in now["recent_runs"]] == ["queued"]
    assert (now["next_run_at"], now["enabled"]) == (usual, False)

    # A run that no worker got is over, and does not stand in the way of the next one.
    async with TestSession() as db:
        run = await db.get(Experiment, now["recent_runs"][0]["id"])
        assert run is not None
        await update_experiment_status(db, run, ExperimentStatus.RUNNING)
        await update_experiment_status(db, run, ExperimentStatus.COMPLETED)
    app.dependency_overrides[get_job_service] = lambda: create_in_memory_job_service(
        dispatcher=lambda _job: None
    )
    lost = await client.post(f"{url}/trigger", headers=headers)
    assert lost.status_code == 201
    now = (await client.get(url, headers=headers)).json()
    assert [run["status"] for run in now["recent_runs"]] == ["failed", "completed"]
    assert "worker" in now["recent_runs"][0]["error_message"]
    app.dependency_overrides[get_job_service] = lambda: service
    again = await client.post(f"{url}/trigger", headers=headers)
    assert again.status_code == 201


@pytest.mark.asyncio
async def test_a_retry_gives_the_run_to_one_worker(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, dispatched, _ = job_env
    _, headers = await _register_user(client, "retry")
    made = await client.post(
        "/api/v1/schedules",
        headers=headers,
        json={
            "name": "Morning",
            "cron_expression": "0 6 * * *",
            "template_config": {"service": "forecasting"},
        },
    )
    url = f"/api/v1/schedules/{made.json()['id']}"
    first = (await client.post(f"{url}/trigger", headers=headers)).json()
    run_id = first["target_id"]
    async with TestSession() as db:
        # What the worker of the first job has in hand.
        in_hand = await db.get(Experiment, run_id)
        assert in_hand is not None
        take_run(in_hand, first["job_id"])
        owner_id = in_hand.created_by
        await update_experiment_status(db, in_hand, ExperimentStatus.RUNNING)
        await update_experiment_results(db, in_hand, {"of": "the first"})
        await client.post(f"/api/v1/jobs/{first['job_id']}/cancel", headers=headers)

        retry = f"/api/v1/jobs/{first['job_id']}/retry"
        answers = await asyncio.gather(
            *(client.post(retry, headers=headers) for _ in range(3))
        )
        assert sorted(answer.status_code for answer in answers) == [201, 409, 409]
        assert len(dispatched) == 2

        # It comes back from a long calculation, and writes nothing over the other one.
        with pytest.raises(RunTakenError):
            await update_experiment_results(db, in_hand, {"metrics": {}})
        with pytest.raises(RunTakenError):
            await add_experiment_logs(db, in_hand, ["Too late"])
    second = next(a.json()["job"] for a in answers if a.status_code == 201)
    async with TestSession() as db:
        run = await db.get(Experiment, run_id)
        assert run is not None
        assert (run.status, run.task_id) == (ExperimentStatus.QUEUED, second["job_id"])
        assert (run.results, run.progress_pct) == (None, 0)
        assert "Too late" not in run.logs
        with pytest.raises(RunTakenError):
            await run_experiment(run_id, db, task_id=first["job_id"])

    # Another run of the schedule is under way: a retry waits for it, as "Run now" does.
    await client.post(f"/api/v1/jobs/{second['job_id']}/cancel", headers=headers)
    other = await client.post(f"{url}/trigger", headers=headers)
    assert other.status_code == 201
    retry = f"/api/v1/jobs/{second['job_id']}/retry"
    assert (await client.post(retry, headers=headers)).status_code == 409
    async with TestSession() as db:
        # Also when the request does not say that the run is of a schedule.
        with pytest.raises(JobStateError):
            await service.start_job(
                user_id=owner_id,
                kind=JobKind.FORECAST,
                target_id=run_id,
                trigger=JobTrigger.RETRY,
                db=db,
            )
    await client.post(f"/api/v1/jobs/{other.json()['job_id']}/cancel", headers=headers)

    # No worker can be reached: that is said, and it can be tried again.
    service._dispatcher = lambda _job: None
    lost = (await client.post(retry, headers=headers)).json()["job"]
    assert lost["status"] == "failed" and "worker" in lost["error"]
    runs = (await client.get(url, headers=headers)).json()["recent_runs"]
    assert {run["id"]: run["status"] for run in runs}[run_id] == "failed"
    service._dispatcher = lambda job: job.job_id
    again = await client.post(f"/api/v1/jobs/{lost['job_id']}/retry", headers=headers)
    assert again.json()["job"]["status"] == "queued"


@pytest.mark.asyncio
async def test_a_worker_that_is_faster_than_the_answer_keeps_its_status(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, _, _, _ = job_env
    _, headers = await _register_user(client, "fast")
    made = await client.post(
        "/api/v1/schedules",
        headers=headers,
        json={"name": "Fast", "interval_seconds": 3600, "template_config": {}},
    )
    url = f"/api/v1/schedules/{made.json()['id']}/trigger"
    run_id = (await client.post(url, headers=headers)).json()["target_id"]
    async with TestSession() as db, TestSession() as worker:
        run = await db.get(Experiment, run_id)
        fast = await worker.get(Experiment, run_id)
        assert run is not None and fast is not None
        await update_experiment_status(worker, fast, ExperimentStatus.RUNNING)
        await update_experiment_status(worker, fast, ExperimentStatus.COMPLETED)
        run = await set_experiment_task(db, run, "celery-1")
        assert (run.status, run.task_id) == (ExperimentStatus.COMPLETED, "celery-1")


@pytest.mark.asyncio
async def test_resuming_a_schedule_does_not_make_up_for_the_pause(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, dispatched, _ = job_env
    _, headers = await _register_user(client, "resume")
    made = await client.post(
        "/api/v1/schedules",
        headers=headers,
        json={"name": "Daily", "interval_seconds": 86400, "template_config": {}},
    )
    url = f"/api/v1/schedules/{made.json()['id']}"
    past = datetime.now(UTC) - timedelta(days=7, hours=9)
    async with TestSession() as db:
        row = await db.get(ExperimentSchedule, made.json()["id"])
        assert row is not None
        row.next_run_at = past
        await db.commit()

    # It is not paused: nothing changes, and it is still due.
    same = await client.patch(url, headers=headers, json={"enabled": True})
    assert datetime.fromisoformat(same.json()["next_run_at"]) == past

    await client.patch(url, headers=headers, json={"enabled": False})
    resumed = await client.patch(url, headers=headers, json={"enabled": True})
    assert datetime.fromisoformat(resumed.json()["next_run_at"]) == past + timedelta(
        days=8
    )
    async with TestSession() as db:
        assert await run_due_schedules(db, job_service=service) == []
    assert dispatched == []


async def _make_due(schedule_id: int, planned: datetime) -> None:
    async with TestSession() as db:
        await db.execute(
            update(ExperimentSchedule)
            .where(ExperimentSchedule.id == schedule_id)
            .values(next_run_at=planned)
        )
        await db.commit()


@pytest.mark.asyncio
async def test_a_schedule_keeps_its_rhythm_when_the_look_comes_late(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, dispatched, _ = job_env
    _, headers = await _register_user(client, "late")
    made = await client.post(
        "/api/v1/schedules",
        headers=headers,
        json={"name": "Hourly", "interval_seconds": 3600, "template_config": {}},
    )
    url = f"/api/v1/schedules/{made.json()['id']}"
    planned = datetime.now(UTC) - timedelta(minutes=4)
    await _make_due(made.json()["id"], planned)

    async with TestSession() as db:
        assert len(await run_due_schedules(db, job_service=service)) == 1

    assert len(dispatched) == 1
    after = (await client.get(url, headers=headers)).json()["next_run_at"]
    assert datetime.fromisoformat(after) == planned + timedelta(hours=1)


@pytest.mark.asyncio
async def test_two_that_look_at_the_same_time_start_a_due_schedule_once(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, dispatched, _ = job_env
    _, headers = await _register_user(client, "two-beats")
    made = await client.post(
        "/api/v1/schedules",
        headers=headers,
        json={"name": "Hourly", "interval_seconds": 3600, "template_config": {}},
    )
    schedule_id = made.json()["id"]
    await _make_due(schedule_id, datetime.now(UTC) - timedelta(minutes=4))

    async with TestSession() as first, TestSession() as second:
        row = await first.get(ExperimentSchedule, schedule_id, with_for_update=True)
        assert row is not None
        # The second one sees that it is due, and waits for the first to let go of it.
        late = asyncio.create_task(run_due_schedules(second, job_service=service))
        await wait_until_blocking(first)
        row.next_run_at = datetime.now(UTC) + timedelta(minutes=56)
        await first.commit()
        assert await late == []
    assert dispatched == []


@pytest.mark.asyncio
async def test_a_schedule_is_read_in_the_time_zone_that_it_was_made_in(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, _, _, _ = job_env
    _, headers = await _register_user(client, "zone")
    body = {
        "name": "Morning",
        "cron_expression": "0 6 * * *",
        "start_in_seconds": None,
        "template_config": {},
    }

    async def make(**more: str) -> dict[str, Any]:
        made = await client.post(
            "/api/v1/schedules", headers=headers, json={**body, **more}
        )
        assert made.status_code == 201, made.text
        return dict(made.json())

    def hour(schedule: dict[str, Any], zone: str) -> int:
        planned = datetime.fromisoformat(schedule["next_run_at"])
        return planned.astimezone(ZoneInfo(zone)).hour

    there = await make(timezone="Asia/Ho_Chi_Minh")
    assert there["timezone"] == "Asia/Ho_Chi_Minh"
    assert hour(there, "Asia/Ho_Chi_Minh") == 6
    plain = await make()
    assert plain["timezone"] == "UTC"
    assert hour(plain, "UTC") == 6

    wrong = await client.post(
        "/api/v1/schedules", headers=headers, json={**body, "timezone": "Mars/Base"}
    )
    assert wrong.status_code == 422


@pytest.mark.asyncio
async def test_a_job_without_a_run_to_start_has_failed() -> None:
    service = create_in_memory_job_service()
    job = await service.start_job(user_id=7, kind=JobKind.SIMULATION)
    assert job.status == JobStatus.FAILED
    assert job.error == "The job does not say which run to start."


@pytest.mark.asyncio
async def test_a_retry_gives_a_simulation_and_an_environment_run_to_one_worker(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, _, _, _ = job_env
    _, headers = await _register_user(client, "one-worker")
    sim_id, run_id = await _seed_runs(
        (await client.get("/api/v1/auth/me", headers=headers)).json()["id"]
    )
    for model, kind, target in (
        (Simulation, "simulation", sim_id),
        (EnvironmentRun, "environment_run", run_id),
    ):
        body = {"kind": kind, "target_id": target}
        first = (await client.post("/api/v1/jobs", headers=headers, json=body)).json()
        url = f"/api/v1/jobs/{first['job_id']}"
        await client.post(f"{url}/cancel", headers=headers)
        second = (await client.post(f"{url}/retry", headers=headers)).json()["job"]

        # The first worker still has the run in its queue.
        async with TestSession() as db:
            with pytest.raises(RunTakenError):
                if model is Simulation:
                    await run_simulation(target, db, task_id=first["job_id"])
                else:
                    await run_environment_run(target, db, task_id=first["job_id"])
        async with TestSession() as db:
            run = await db.get(model, target)
            assert run is not None
            assert (run.status, run.task_id) == (
                SimulationStatus.PENDING,
                second["job_id"],
            )


@pytest.mark.asyncio
async def test_a_worker_writes_no_results_over_a_simulation_that_was_taken_from_it(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, _, _, _ = job_env
    _, headers = await _register_user(client, "late-results")
    sim_id, _ = await _seed_runs(
        (await client.get("/api/v1/auth/me", headers=headers)).json()["id"]
    )
    body = {"kind": "simulation", "target_id": sim_id}
    first = (await client.post("/api/v1/jobs", headers=headers, json=body)).json()
    url = f"/api/v1/jobs/{first['job_id']}"
    async with TestSession() as db:
        # What the worker of the first job has in hand.
        in_hand = await db.get(Simulation, sim_id)
        assert in_hand is not None
        take_run(in_hand, first["job_id"])
        await client.post(f"{url}/cancel", headers=headers)
        retried = await client.post(f"{url}/retry", headers=headers)
        assert retried.status_code == 201
        with pytest.raises(RunTakenError):
            await update_simulation_results(
                db, in_hand, [], {"cost": 1.0}, {}, 1.0, "MILP"
            )
    async with TestSession() as db:
        run = await db.get(Simulation, sim_id)
        assert run is not None
        assert (run.status, run.kpis) == (SimulationStatus.PENDING, None)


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
    from app.services.job_store import RedisJobStore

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

    sim_id, run_id = await _seed_runs(owner_a_id)
    async with TestSession() as db:
        env_run = await db.get(EnvironmentRun, run_id)
        assert env_run is not None
        exp = await create_experiment(
            db,
            created_by=owner_a_id,
            environment_id=env_run.environment_id,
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
        {"kind": "scheduled", "schedule_id": schedule_a_id},
        {"kind": "scheduled", "target_id": exp_id, "schedule_id": schedule_a_id},
    ):
        resp = await client.post("/api/v1/jobs", headers=headers_a, json=body)
        assert resp.status_code == 201, f"Expected 201 for {body}, got {resp.text}"
    again = await client.post(
        "/api/v1/jobs",
        headers=headers_a,
        json={"kind": "forecast", "target_id": exp_id},
    )
    assert again.status_code == 409, "it has a worker already"

    assert len(dispatched) == 5


@pytest.mark.asyncio
async def test_a_job_is_made_only_for_a_run_that_is_not_done(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    client, service, dispatched, _ = job_env
    _, headers = await _register_user(client, "done")
    sim_id, run_id = await _seed_runs(
        (await client.get("/api/v1/auth/me", headers=headers)).json()["id"]
    )
    for model, kind, target in (
        (Simulation, "simulation", sim_id),
        (EnvironmentRun, "environment_run", run_id),
    ):

        async def stored() -> tuple[SimulationStatus, str | None]:
            async with TestSession() as db:
                run = await db.get(model, target)
                assert run is not None
                return run.status, run.error_message

        async def put(status: SimulationStatus, why: str | None = None) -> None:
            async with TestSession() as db:
                await db.execute(
                    update(model)
                    .where(model.id == target)
                    .values(status=status, error_message=why)
                )
                await db.commit()

        body = {"kind": kind, "target_id": target}
        sent = len(dispatched)
        for status in (SimulationStatus.COMPLETED, SimulationStatus.RUNNING):
            await put(status)
            answer = await client.post("/api/v1/jobs", headers=headers, json=body)
            assert answer.status_code == 409
            assert await stored() == (status, None)
        assert len(dispatched) == sent

        # One that failed is made again, and waits like a new one.
        await put(SimulationStatus.FAILED, "It broke")
        job = (await client.post("/api/v1/jobs", headers=headers, json=body)).json()
        assert await stored() == (SimulationStatus.PENDING, None)

        # Its job was cancelled, and its worker ended with it.
        await put(SimulationStatus.RUNNING)
        await client.post(f"/api/v1/jobs/{job['job_id']}/cancel", headers=headers)
        retry = f"/api/v1/jobs/{job['job_id']}/retry"
        service._dispatcher = lambda _job: None
        lost = (await client.post(retry, headers=headers)).json()["job"]
        assert lost["status"] == "failed"
        status, why = await stored()
        assert status == SimulationStatus.FAILED and "worker" in (why or "")
        service._dispatcher = lambda job: job.job_id
        again = await client.post(retry, headers=headers)
        assert again.status_code == 201
        assert await stored() == (SimulationStatus.PENDING, None)

        # Cancelled before a worker had it: it does not wait for ever.
        new_job = again.json()["job"]["job_id"]
        await client.post(f"/api/v1/jobs/{new_job}/cancel", headers=headers)
        assert await stored() == (
            SimulationStatus.FAILED,
            "Cancelled before it started.",
        )


@pytest.mark.asyncio
async def test_a_run_that_its_owner_may_not_start_says_so(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service, _, _ = job_env
    _, headers = await _register_user(client, "left")
    made = await client.post(
        "/api/v1/schedules",
        headers=headers,
        json={"name": "Left", "interval_seconds": 3600, "template_config": {}},
    )
    url = f"/api/v1/schedules/{made.json()['id']}"

    async def refuse(*_: object, **__: object) -> None:
        raise JobWorkspaceAccessError("You are not a member of this workspace")

    monkeypatch.setattr(service, "start_job", refuse)
    answer = await client.post(f"{url}/trigger", headers=headers)
    assert answer.status_code == 403
    (run,) = (await client.get(url, headers=headers)).json()["recent_runs"]
    assert run["status"] == "failed"
    assert run["error_message"] == "You are not a member of this workspace"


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
    from app.schemas.job import JobProgressEvent
    from app.services.job_store import RedisJobStore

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
    from app.schemas.job import JobProgressEvent
    from app.services.job_store import InMemoryJobStore, RedisJobStore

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


@pytest.mark.asyncio
async def test_schedule_trigger_enforces_environment_and_dataset_ownership(
    job_env: tuple[AsyncClient, JobService, list[str], list[str]],
) -> None:
    """Schedules cannot reference foreign environments, personal datasets, or non-member workspace datasets."""
    from app.models.dataset import Dataset
    from app.models.enums import (
        Country,
        DatasetCategory,
        EnvironmentType,
        FileType,
        WorkspaceRole,
    )
    from app.models.environment import Environment
    from app.models.experiment import Experiment
    from app.repositories import workspace_repository

    client, service, dispatched, _ = job_env
    _, headers_a = await _register_user(client, "res-owner-a")
    _, headers_b = await _register_user(client, "res-attacker-b")
    _, headers_c = await _register_user(client, "res-member-c")

    # Resolve user IDs via /auth/me
    user_a_id = int(
        (await client.get("/api/v1/auth/me", headers=headers_a)).json()["id"]
    )
    user_c_id = int(
        (await client.get("/api/v1/auth/me", headers=headers_c)).json()["id"]
    )

    # User A creates Workspace A
    ws_resp = await client.post(
        "/api/v1/workspaces",
        headers=headers_a,
        json={"name": "Schedule Resource Workspace A"},
    )
    assert ws_resp.status_code == 201, ws_resp.text
    ws_a_id = int(ws_resp.json()["id"])

    # Seed Environment, personal Dataset, workspace Dataset, and Workspace A membership for User C
    async with TestSession() as db:
        await workspace_repository.add_member(
            db, ws_a_id, user_c_id, WorkspaceRole.MEMBER
        )
        env_a = Environment(
            name="Owner A Env",
            environment_type=EnvironmentType.LEC,
            country=Country.NL,
            user_id=user_a_id,
        )
        personal_ds_a = Dataset(
            workspace_id=None,
            name="Owner A Personal CSV",
            file_type=FileType.CSV,
            category=DatasetCategory.OTHER,
            file_path="users/a/personal.csv",
            file_size_bytes=128,
            uploaded_by=user_a_id,
        )
        ws_ds_a = Dataset(
            workspace_id=ws_a_id,
            name="Workspace A Shared CSV",
            file_type=FileType.CSV,
            category=DatasetCategory.OTHER,
            file_path="workspaces/a/shared.csv",
            file_size_bytes=256,
            uploaded_by=user_a_id,
        )
        db.add_all([env_a, personal_ds_a, ws_ds_a])
        await db.commit()
        await db.refresh(env_a)
        await db.refresh(personal_ds_a)
        await db.refresh(ws_ds_a)
        env_a_id = env_a.id
        personal_ds_a_id = personal_ds_a.id
        ws_ds_a_id = ws_ds_a.id

    async def _create_and_trigger(
        headers: dict[str, str], template_config: dict[str, Any]
    ) -> tuple[int, int]:
        sched_resp = await client.post(
            "/api/v1/schedules",
            headers=headers,
            json={
                "name": "Resource Check Schedule",
                "interval_seconds": 3600,
                "template_config": {
                    "engine_id": "innova",
                    "service": "forecasting",
                    **template_config,
                },
            },
        )
        assert sched_resp.status_code == 201, sched_resp.text
        sched_id = int(sched_resp.json()["id"])
        trig_resp = await client.post(
            f"/api/v1/schedules/{sched_id}/trigger", headers=headers
        )
        return sched_id, trig_resp.status_code

    # User B (attacker) rejected on foreign environment, personal dataset, workspace dataset, and time_series_inputs
    rejected_cases: list[tuple[dict[str, str], dict[str, Any], int]] = [
        (headers_b, {"environment_id": env_a_id}, 403),
        (headers_b, {"environment_id": 999_999}, 404),
        (headers_b, {"dataset_id": personal_ds_a_id}, 403),
        (headers_b, {"dataset_id": ws_ds_a_id}, 403),
        (headers_b, {"dataset_id": 999_999}, 404),
        (
            headers_b,
            {
                "time_series_inputs": [
                    {
                        "role": "load",
                        "dataset_id": ws_ds_a_id,
                        "time_column": "timestamp",
                        "value_column": "load_kw",
                    }
                ]
            },
            403,
        ),
        (
            headers_b,
            {
                "time_series_inputs": [
                    {
                        "role": "load",
                        "dataset_id": personal_ds_a_id,
                        "time_column": "timestamp",
                        "value_column": "load_kw",
                    }
                ]
            },
            403,
        ),
        # User C is a workspace member, NOT the owner of User A's personal dataset
        (headers_c, {"dataset_id": personal_ds_a_id}, 403),
        # Malformed IDs and structures must return 422 cleanly (never 500)
        (headers_b, {"environment_id": "not-an-int"}, 422),
        (headers_b, {"dataset_id": True}, 422),
        (headers_b, {"dataset_id": 0}, 422),
        (headers_b, {"time_series_inputs": "not-a-list"}, 422),
        (headers_b, {"time_series_inputs": ["not-a-dict"]}, 422),
        (
            headers_b,
            {"time_series_inputs": [{"role": "load", "dataset_id": -5}]},
            422,
        ),
    ]

    rejected_schedule_ids: list[int] = []
    for headers, cfg, expected_status in rejected_cases:
        sched_id, actual_status = await _create_and_trigger(headers, cfg)
        rejected_schedule_ids.append(sched_id)
        assert actual_status == expected_status, (
            f"Expected {expected_status} for {cfg}, got {actual_status}"
        )

    assert dispatched == []

    # Verify zero Experiment rows were created for any rejected schedule
    async with TestSession() as db:
        exps = (
            (
                await db.execute(
                    select(Experiment).where(
                        Experiment.source_schedule_id.in_(rejected_schedule_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert exps == []

    # Positive: User A triggers with own environment + personal dataset + workspace dataset
    _, status_a = await _create_and_trigger(
        headers_a,
        {
            "workspace_id": ws_a_id,
            "environment_id": env_a_id,
            "dataset_id": personal_ds_a_id,
            "time_series_inputs": [
                {
                    "role": "load",
                    "dataset_id": ws_ds_a_id,
                    "time_column": "timestamp",
                    "value_column": "load_kw",
                }
            ],
        },
    )
    assert status_a == 201

    # Positive: User C (member of Workspace A) triggers with Workspace A dataset (with and without explicit workspace_id)
    sched_c_id, status_c = await _create_and_trigger(
        headers_c,
        {
            "workspace_id": ws_a_id,
            "dataset_id": ws_ds_a_id,
        },
    )
    assert status_c == 201
    _, status_c_no_ws = await _create_and_trigger(
        headers_c,
        {
            "dataset_id": ws_ds_a_id,
        },
    )
    assert status_c_no_ws == 201
    assert len(dispatched) == 3

    # Revoking User C's membership blocks subsequent beat dispatch via run_due_schedules
    async with TestSession() as db:
        member_c = await workspace_repository.get_member(db, ws_a_id, user_c_id)
        assert member_c is not None
        await workspace_repository.remove_member(db, member_c)

        sched_c = (
            await db.execute(
                select(ExperimentSchedule).where(ExperimentSchedule.id == sched_c_id)
            )
        ).scalar_one()
        sched_c.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
        await db.commit()

        beat_jobs = await run_due_schedules(db, job_service=service)
        assert all(j.schedule_id != sched_c_id for j in beat_jobs)

        sched_c_exps = (
            (
                await db.execute(
                    select(Experiment).where(
                        Experiment.source_schedule_id == sched_c_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(sched_c_exps) == 1

    assert len(dispatched) == 3


@pytest.mark.asyncio
async def test_terminal_job_states_are_strictly_immutable() -> None:
    """Terminal states (COMPLETED, FAILED, CANCELLED) cannot transition or emit contradictory SSE events."""
    service = create_in_memory_job_service(
        dispatcher=lambda job: f"task-{job.job_id[:6]}",
        revoker=lambda _tid: None,
        inspector=lambda _tid: None,
    )

    # 1. FAILED -> mark_completed must be a no-op
    failed_job = await service.start_job(user_id=1, kind=JobKind.SIMULATION)
    await service.mark_failed(failed_job.job_id, "Solver diverged")
    after_complete = await service.mark_completed(
        failed_job.job_id, result={"late": True}
    )
    assert after_complete.status == JobStatus.FAILED
    assert after_complete.error == "Solver diverged"
    assert after_complete.result is None
    failed_events = await service.store.get_events(failed_job.job_id)
    assert [e.event for e in failed_events] == ["progress", "failed"]

    # 2. COMPLETED -> mark_failed must be a no-op
    completed_job = await service.start_job(user_id=1, kind=JobKind.FORECAST)
    await service.mark_completed(completed_job.job_id, result={"rmse": 0.42})
    after_fail = await service.mark_failed(completed_job.job_id, "Late worker error")
    assert after_fail.status == JobStatus.COMPLETED
    assert after_fail.result == {"rmse": 0.42}
    assert after_fail.error is None
    completed_events = await service.store.get_events(completed_job.job_id)
    assert [e.event for e in completed_events] == ["progress", "completed"]

    # 3. CANCELLED -> mark_completed and mark_failed must both be no-ops
    cancelled_job = await service.start_job(user_id=1, kind=JobKind.OPTIMIZATION)
    await service.cancel_job(cancelled_job.job_id, user_id=1)
    assert (await service.mark_completed(cancelled_job.job_id)).status == (
        JobStatus.CANCELLED
    )
    assert (await service.mark_failed(cancelled_job.job_id, "Late error")).status == (
        JobStatus.CANCELLED
    )
    cancelled_events = await service.store.get_events(cancelled_job.job_id)
    assert [e.event for e in cancelled_events] == ["progress", "cancelled"]


@pytest.mark.asyncio
async def test_list_jobs_syncs_celery_before_status_filter_and_pagination() -> None:
    """list_jobs syncs non-terminal Celery jobs BEFORE applying status filter and offset/limit."""
    celery_states: dict[str, dict[str, Any]] = {}

    service = create_in_memory_job_service(
        dispatcher=lambda job: f"celery-{job.job_id}",
        revoker=lambda _tid: None,
        inspector=lambda tid: celery_states.get(tid),
    )

    job_oldest = await service.start_job(
        user_id=7, kind=JobKind.SIMULATION, name="oldest"
    )
    await asyncio.sleep(0.005)
    job_middle = await service.start_job(
        user_id=7, kind=JobKind.SIMULATION, name="middle"
    )
    await asyncio.sleep(0.005)
    job_newest = await service.start_job(
        user_id=7, kind=JobKind.SIMULATION, name="newest"
    )

    # Mark all three running initially
    for job in (job_oldest, job_middle, job_newest):
        await service.record_progress(job.job_id, 10, "running")

    assert job_oldest.celery_task_id is not None
    assert job_middle.celery_task_id is not None
    assert job_newest.celery_task_id is not None

    # Celery completes newest, fails oldest, keeps middle running
    celery_states[job_newest.celery_task_id] = {
        "state": "SUCCESS",
        "info": None,
        "ready": True,
        "result": {"kpis": {"cost": 100.0}},
    }
    celery_states[job_middle.celery_task_id] = {
        "state": "PROGRESS",
        "info": {"percent": 60, "stage": "solving"},
        "ready": False,
        "result": None,
    }
    celery_states[job_oldest.celery_task_id] = {
        "state": "FAILURE",
        "info": None,
        "ready": True,
        "result": "Worker OOM",
    }

    # Filtering status=running must NOT return completed/failed jobs and must paginate accurately
    running_page = await service.list_jobs(
        user_id=7, status=JobStatus.RUNNING, limit=1, offset=0
    )
    assert running_page.total == 1
    assert [j.job_id for j in running_page.items] == [job_middle.job_id]
    assert running_page.items[0].status == JobStatus.RUNNING
    assert running_page.items[0].progress_pct == 60

    # Filtering status=completed sees newly completed Celery jobs immediately (even if called first!)
    job_extra = await service.start_job(
        user_id=7, kind=JobKind.SIMULATION, name="extra-completed"
    )
    assert job_extra.celery_task_id is not None
    celery_states[job_extra.celery_task_id] = {
        "state": "SUCCESS",
        "info": None,
        "ready": True,
        "result": {"kpis": {"cost": 90.0}},
    }

    completed_page_1 = await service.list_jobs(
        user_id=7, status=JobStatus.COMPLETED, limit=1, offset=0
    )
    assert completed_page_1.total == 2
    assert [j.job_id for j in completed_page_1.items] == [job_extra.job_id]
    assert completed_page_1.items[0].status == JobStatus.COMPLETED

    completed_page_2 = await service.list_jobs(
        user_id=7, status=JobStatus.COMPLETED, limit=1, offset=1
    )
    assert completed_page_2.total == 2
    assert [j.job_id for j in completed_page_2.items] == [job_newest.job_id]

    failed_list = await service.list_jobs(user_id=7, status=JobStatus.FAILED)
    assert failed_list.total == 1
    assert [j.job_id for j in failed_list.items] == [job_oldest.job_id]
    assert failed_list.items[0].error == "Worker OOM"
