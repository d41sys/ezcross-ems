"""Unified JobService: start, track progress, stream SSE events, retry, and cancel."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.repositories import workspace_repository
from app.repositories.experiment_repository import (
    cancel_experiment_under_way,
    fail_waiting_experiment,
    hand_over_experiment,
    has_experiment_under_way,
)
from app.repositories.run_handover import Run, fail_waiting_run, hand_over_run
from app.schemas.job import (
    TERMINAL_JOB_STATUSES,
    JobCancelResponse,
    JobEventType,
    JobKind,
    JobListResponse,
    JobProgressEvent,
    JobResponse,
    JobRetryResponse,
    JobStatus,
    JobTrigger,
)
from app.services.job_store import InMemoryJobStore, JobStore, RedisJobStore

logger = logging.getLogger(__name__)

JobDispatcher = Callable[[JobResponse], str | None]
JobRevoker = Callable[[str], None]
JobStateInspector = Callable[[str], dict[str, Any] | None]

_JOB_STATUS_TO_CELERY_STATE: dict[JobStatus, str] = {
    JobStatus.QUEUED: "PENDING",
    JobStatus.RUNNING: "PROGRESS",
    JobStatus.COMPLETED: "SUCCESS",
    JobStatus.FAILED: "FAILURE",
    JobStatus.CANCELLED: "REVOKED",
}

# Kinds whose target is an experiment.
_EXPERIMENT_KINDS = {JobKind.EXPERIMENT, JobKind.FORECAST, JobKind.SCHEDULED}
_RUN_OF_KIND: dict[JobKind, Run] = {
    JobKind.SIMULATION: Simulation,
    JobKind.OPTIMIZATION: Simulation,
    JobKind.ENVIRONMENT_RUN: EnvironmentRun,
}

_LIST_SYNC_CONCURRENCY = 8


class JobNotFoundError(LookupError):
    """Raised when a job or referenced target does not exist or is not accessible."""


class JobWorkspaceAccessError(PermissionError):
    """Raised when the caller is not a member of the requested workspace."""


class JobStateError(ValueError):
    """Raised when an operation is invalid for the job's current lifecycle state."""


def _event_type_for_status(status: JobStatus) -> JobEventType:
    if status == JobStatus.COMPLETED:
        return "completed"
    if status == JobStatus.FAILED:
        return "failed"
    if status == JobStatus.CANCELLED:
        return "cancelled"
    return "progress"


def format_sse_event(event: JobProgressEvent) -> str:
    """Format a ``JobProgressEvent`` as a standard Server-Sent Events frame."""
    return f"event: {event.event}\ndata: {event.model_dump_json()}\n\n"


def _event_fingerprint(event: JobProgressEvent) -> tuple[Any, ...]:
    return (
        event.event,
        event.status.value,
        event.progress_pct,
        event.stage,
        event.message,
        event.timestamp.isoformat(),
    )


NO_WORKER = "The run could not be handed to a worker."
_NO_TARGET = "The job does not say which run to start."


def _default_dispatch_celery_task(job: JobResponse) -> str | None:
    """Dispatch a known calculation kind to its Celery task when ``target_id`` is set.

    The task is named after the job. The run has that name already: its worker knows by it that
    the run is its own.
    """
    if job.target_id is None:
        return None

    try:
        if job.kind in {JobKind.SIMULATION, JobKind.OPTIMIZATION}:
            from app.tasks.simulation_task import run_simulation_task

            async_result = run_simulation_task.apply_async(
                (job.target_id,), task_id=job.job_id
            )
            return str(async_result.id)
        if job.kind == JobKind.ENVIRONMENT_RUN:
            from app.tasks.environment_run_task import execute_environment_run_task

            async_result = execute_environment_run_task.apply_async(
                (job.target_id,), task_id=job.job_id
            )
            return str(async_result.id)
        if job.kind in _EXPERIMENT_KINDS:
            from app.tasks.experiment_task import run_experiment_task

            async_result = run_experiment_task.apply_async(
                (job.target_id,), task_id=job.job_id
            )
            return str(async_result.id)
    except Exception as exc:  # noqa: BLE001 — degrade cleanly if broker unavailable
        logger.warning(
            "Celery dispatch failed for job %s (kind=%s, target_id=%s): %s",
            job.job_id,
            job.kind.value,
            job.target_id,
            exc,
        )
    return None


def _default_revoke_celery_task(celery_task_id: str) -> None:
    """Safely revoke a Celery task without forcibly terminating the worker process."""
    try:
        from app.tasks.celery_app import celery_app

        celery_app.control.revoke(celery_task_id, terminate=False)
    except Exception as exc:  # noqa: BLE001 — cancel must remain safe offline
        logger.warning("Failed to revoke Celery task %s: %s", celery_task_id, exc)


def _default_inspect_celery_task(celery_task_id: str) -> dict[str, Any] | None:
    """Inspect a Celery AsyncResult without raising when broker/backend is down."""
    try:
        from app.tasks.celery_app import celery_app

        result = celery_app.AsyncResult(celery_task_id)
        state = str(result.state)
        info = result.info if isinstance(result.info, dict) else None
        ready = bool(result.ready())
        task_result = result.result if ready else None
        return {
            "state": state,
            "info": info,
            "ready": ready,
            "result": task_result,
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug("Celery state inspection skipped for %s: %s", celery_task_id, exc)
        return None


def _dispatched(job: JobResponse, dispatcher: JobDispatcher) -> JobResponse:
    """The job with the task it was sent as, or failed when no worker could be reached."""
    celery_task_id = dispatcher(job)
    if celery_task_id:
        return job.model_copy(update={"celery_task_id": celery_task_id})
    why = _NO_TARGET if job.target_id is None else NO_WORKER
    return job.model_copy(
        update={
            "status": JobStatus.FAILED,
            "stage": "failed",
            "message": why,
            "error": why,
            "finished_at": job.created_at,
        }
    )


class JobService:
    """Orchestrates unified calculation jobs across API, SSE, Celery, and schedules."""

    def __init__(
        self,
        store: JobStore | None = None,
        *,
        dispatcher: JobDispatcher | None = None,
        revoker: JobRevoker | None = None,
        inspector: JobStateInspector | None = None,
    ) -> None:
        self._store: JobStore = store or RedisJobStore(settings.REDIS_URL)
        self._dispatcher: JobDispatcher = dispatcher or _default_dispatch_celery_task
        self._revoker: JobRevoker = revoker or _default_revoke_celery_task
        self._inspector: JobStateInspector = inspector or _default_inspect_celery_task

    @property
    def store(self) -> JobStore:
        return self._store

    async def validate_workspace_access(
        self,
        db: AsyncSession,
        user_id: int,
        workspace_id: int,
    ) -> None:
        """Verify *workspace_id* exists and *user_id* is a member."""
        workspace = await workspace_repository.get_by_id(db, workspace_id)
        if workspace is None:
            raise JobNotFoundError(f"Workspace {workspace_id} not found")
        member = await workspace_repository.get_member(db, workspace_id, user_id)
        if member is None:
            raise JobWorkspaceAccessError("You are not a member of this workspace")

    async def _validate_target_access(
        self,
        db: AsyncSession,
        user_id: int,
        kind: JobKind,
        target_id: int,
    ) -> None:
        """Enforce ownership of the referenced calculation target before dispatch."""
        if kind in {JobKind.SIMULATION, JobKind.OPTIMIZATION}:
            sim_result = await db.execute(
                select(Simulation.id)
                .join(Strategy, Strategy.id == Simulation.strategy_id)
                .join(Scenario, Scenario.id == Strategy.scenario_id)
                .join(Environment, Environment.id == Scenario.environment_id)
                .where(
                    Simulation.id == target_id,
                    Environment.user_id == user_id,
                )
            )
            if sim_result.scalar_one_or_none() is None:
                raise JobNotFoundError("Target simulation not found")
            return

        if kind == JobKind.ENVIRONMENT_RUN:
            run_result = await db.execute(
                select(EnvironmentRun.id)
                .join(Environment, Environment.id == EnvironmentRun.environment_id)
                .where(
                    EnvironmentRun.id == target_id,
                    Environment.user_id == user_id,
                )
            )
            if run_result.scalar_one_or_none() is None:
                raise JobNotFoundError("Target environment run not found")
            return

        if kind in _EXPERIMENT_KINDS:
            exp_result = await db.execute(
                select(Experiment.id).where(
                    Experiment.id == target_id,
                    Experiment.created_by == user_id,
                )
            )
            if exp_result.scalar_one_or_none() is None:
                raise JobNotFoundError("Target experiment not found")

    async def _validate_schedule_access(
        self,
        db: AsyncSession,
        user_id: int,
        schedule_id: int,
    ) -> None:
        """Enforce ownership of the referenced schedule."""
        sched_result = await db.execute(
            select(ExperimentSchedule.id).where(
                ExperimentSchedule.id == schedule_id,
                ExperimentSchedule.owner_id == user_id,
            )
        )
        if sched_result.scalar_one_or_none() is None:
            raise JobNotFoundError("Schedule not found")

    @staticmethod
    def format_celery_task_status(
        job: JobResponse,
        task_id: str,
    ) -> dict[str, object]:
        """Convert a ``JobResponse`` into the backward-compatible ``/tasks`` payload."""
        state = _JOB_STATUS_TO_CELERY_STATE.get(job.status, "PENDING")
        meta: dict[str, object] | None = (
            {
                "percent": job.progress_pct,
                "stage": job.stage,
                "message": job.message,
            }
            if job.status == JobStatus.RUNNING
            else None
        )
        result_payload: object = (
            job.result
            if job.status == JobStatus.COMPLETED
            else ({"error": job.error} if job.status == JobStatus.FAILED else None)
        )
        return {
            "task_id": task_id,
            "job_id": job.job_id,
            "status": job.status.value,
            "state": state,
            "meta": meta,
            "result": result_payload,
        }

    async def start_job(
        self,
        *,
        user_id: int,
        kind: JobKind,
        workspace_id: int | None = None,
        target_id: int | None = None,
        payload: dict[str, Any] | None = None,
        trigger: JobTrigger = JobTrigger.API,
        schedule_id: int | None = None,
        name: str | None = None,
        parent_job_id: str | None = None,
        retry_count: int = 0,
        db: AsyncSession | None = None,
        dispatcher: JobDispatcher | None = None,
    ) -> JobResponse:
        """Validate access, register a queued job, dispatch execution, and emit initial event."""
        if db is not None:
            if workspace_id is not None:
                await self.validate_workspace_access(db, user_id, workspace_id)
            if target_id is not None:
                await self._validate_target_access(db, user_id, kind, target_id)
            if schedule_id is not None:
                await self._validate_schedule_access(db, user_id, schedule_id)

        now = datetime.now(UTC)
        job = JobResponse(
            job_id=str(uuid.uuid4()),
            celery_task_id=None,
            kind=kind,
            status=JobStatus.QUEUED,
            trigger=trigger,
            user_id=user_id,
            workspace_id=workspace_id,
            target_id=target_id,
            schedule_id=schedule_id,
            name=name,
            progress_pct=0,
            stage="queued",
            message="Job queued",
            retry_count=retry_count,
            parent_job_id=parent_job_id,
            payload=dict(payload or {}),
            result=None,
            error=None,
            created_at=now,
            updated_at=now,
            started_at=None,
            finished_at=None,
        )

        active_dispatcher = dispatcher or self._dispatcher
        if db is not None and target_id is not None and kind in _EXPERIMENT_KINDS:
            job = await self._start_experiment(db, job, target_id, active_dispatcher)
        elif db is not None and target_id is not None and kind in _RUN_OF_KIND:
            job = await self._start_run(db, job, target_id, active_dispatcher)
        else:
            job = _dispatched(job, active_dispatcher)

        await self._store.save(job)
        await self._store.append_event(
            job.job_id,
            JobProgressEvent(
                job_id=job.job_id,
                event=_event_type_for_status(job.status),
                status=job.status,
                progress_pct=job.progress_pct,
                stage=job.stage,
                message=job.message,
                error=job.error,
                timestamp=now,
            ),
        )
        return job

    @staticmethod
    async def _start_experiment(
        db: AsyncSession,
        job: JobResponse,
        experiment_id: int,
        dispatcher: JobDispatcher,
    ) -> JobResponse:
        """Hand the experiment of a job to one worker. One that no worker gets has failed."""
        again = job.trigger == JobTrigger.RETRY
        if again:
            schedule_id = await db.scalar(
                select(Experiment.source_schedule_id).where(
                    Experiment.id == experiment_id
                )
            )
            if schedule_id is not None:
                # "Run now" takes the same lock.
                await db.execute(
                    select(ExperimentSchedule.id)
                    .where(ExperimentSchedule.id == schedule_id)
                    .with_for_update()
                )
                if await has_experiment_under_way(db, schedule_id):
                    raise JobStateError("A run of this schedule is still under way.")
        if not await hand_over_experiment(db, experiment_id, job.job_id, again=again):
            raise JobStateError("This run is under way or done already.")

        job = _dispatched(job, dispatcher)
        if job.status == JobStatus.FAILED:
            await fail_waiting_experiment(db, experiment_id, NO_WORKER)
        return job

    @staticmethod
    async def _start_run(
        db: AsyncSession, job: JobResponse, run_id: int, dispatcher: JobDispatcher
    ) -> JobResponse:
        """Hand a simulation or an environment run to a worker, unless it is done."""
        run = _RUN_OF_KIND[job.kind]
        again = job.trigger == JobTrigger.RETRY
        if not await hand_over_run(db, run, run_id, job.job_id, again=again):
            raise JobStateError("This run is under way or done already.")
        job = _dispatched(job, dispatcher)
        if job.status == JobStatus.FAILED:
            await fail_waiting_run(db, run, run_id, NO_WORKER)
        return job

    def _assert_access(
        self,
        job: JobResponse | None,
        user_id: int,
        workspace_id: int | None = None,
    ) -> JobResponse:
        if job is None or job.user_id != user_id:
            raise JobNotFoundError("Job not found")
        if workspace_id is not None and job.workspace_id != workspace_id:
            raise JobNotFoundError("Job not found")
        return job

    async def _sync_from_celery(self, job: JobResponse) -> JobResponse:
        if job.status in TERMINAL_JOB_STATUSES or not job.celery_task_id:
            return job

        snapshot = self._inspector(job.celery_task_id)
        if snapshot is None:
            return job

        state = str(snapshot.get("state") or "").upper()
        info = snapshot.get("info")
        task_result = snapshot.get("result")

        if state == "PENDING":
            return job

        if state in {"STARTED", "RETRY", "PROGRESS"}:
            pct = job.progress_pct
            stage = job.stage
            message = job.message
            if isinstance(info, dict):
                raw_pct = info.get("progress_pct", info.get("percent"))
                if isinstance(raw_pct, int | float):
                    pct = max(0, min(100, int(raw_pct)))
                raw_stage = info.get("stage", info.get("step"))
                if isinstance(raw_stage, str) and raw_stage:
                    stage = raw_stage
                raw_msg = info.get("message")
                if isinstance(raw_msg, str):
                    message = raw_msg
            if stage == "queued":
                stage = "running"
            if (
                job.status != JobStatus.RUNNING
                or pct != job.progress_pct
                or stage != job.stage
                or message != job.message
            ):
                return await self.record_progress(
                    job.job_id, pct, stage, message=message
                )
            return job

        answered = (
            str(task_result.get("status", "")).upper()
            if state == "SUCCESS" and isinstance(task_result, dict)
            else ""
        )
        if answered == "CANCELLED":
            state = "REVOKED"

        if state == "SUCCESS":
            if isinstance(task_result, dict) and answered == "FAILED":
                err = str(task_result.get("error") or "Task reported failure")
                return await self.mark_failed(job.job_id, err)
            result_dict: dict[str, Any] | None = (
                task_result
                if isinstance(task_result, dict)
                else ({"value": task_result} if task_result is not None else None)
            )
            return await self.mark_completed(job.job_id, result=result_dict)

        if state == "FAILURE":
            err_msg = str(task_result) if task_result is not None else "Task failed"
            return await self.mark_failed(job.job_id, err_msg)

        if state == "REVOKED":
            now = datetime.now(UTC)
            updated = job.model_copy(
                update={
                    "status": JobStatus.CANCELLED,
                    "stage": "cancelled",
                    "message": "Task revoked",
                    "finished_at": now,
                    "updated_at": now,
                }
            )
            await self._store.save(updated)
            await self._store.append_event(
                updated.job_id,
                JobProgressEvent(
                    job_id=updated.job_id,
                    event="cancelled",
                    status=JobStatus.CANCELLED,
                    progress_pct=updated.progress_pct,
                    stage=updated.stage,
                    message=updated.message,
                    timestamp=now,
                ),
            )
            return updated

        return job

    async def get_job(
        self,
        job_id: str,
        user_id: int,
        workspace_id: int | None = None,
    ) -> JobResponse:
        """Fetch a single job with strict tenant/owner isolation and live Celery sync."""
        job = self._assert_access(
            await self._store.get(job_id),
            user_id=user_id,
            workspace_id=workspace_id,
        )
        return await self._sync_from_celery(job)

    async def get_job_by_task_or_job_id(
        self,
        identifier: str,
        user_id: int,
        workspace_id: int | None = None,
    ) -> JobResponse | None:
        """Resolve a tracked job by ``job_id`` or ``celery_task_id``.

        Returns ``None`` if untracked. Raises ``JobNotFoundError`` if tracked
        under a different user/workspace (prevents cross-tenant task leakage).
        """
        job = await self._store.get(identifier)
        if job is None:
            job = await self._store.get_by_celery_task_id(identifier)
        if job is None:
            return None
        job = self._assert_access(job, user_id=user_id, workspace_id=workspace_id)
        return await self._sync_from_celery(job)

    async def _sync_jobs_bounded(
        self,
        jobs: list[JobResponse],
        *,
        concurrency: int = _LIST_SYNC_CONCURRENCY,
    ) -> list[JobResponse]:
        """Sync non-terminal Celery-backed jobs concurrently under a semaphore cap."""
        if not jobs:
            return []
        semaphore = asyncio.Semaphore(max(1, concurrency))

        async def _sync_one(item: JobResponse) -> JobResponse:
            if item.status in TERMINAL_JOB_STATUSES or not item.celery_task_id:
                return item
            async with semaphore:
                return await self._sync_from_celery(item)

        return list(await asyncio.gather(*(_sync_one(item) for item in jobs)))

    async def list_jobs(
        self,
        user_id: int,
        workspace_id: int | None = None,
        *,
        kind: JobKind | None = None,
        status: JobStatus | None = None,
        schedule_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> JobListResponse:
        """List jobs scoped strictly to ``user_id`` (and optional workspace/filters)."""
        if status is None:
            page, total = await self._store.list_for_user(
                user_id,
                workspace_id=workspace_id,
                kind=kind,
                status=None,
                schedule_id=schedule_id,
                limit=limit,
                offset=offset,
            )
            synced_page = await self._sync_jobs_bounded(page)
            return JobListResponse(items=synced_page, total=total)

        candidates, _ = await self._store.list_for_user(
            user_id,
            workspace_id=workspace_id,
            kind=kind,
            status=None,
            schedule_id=schedule_id,
            limit=None,
            offset=0,
        )
        synced = await self._sync_jobs_bounded(candidates)
        filtered = [item for item in synced if item.status == status]
        return JobListResponse(
            items=filtered[offset : offset + limit],
            total=len(filtered),
        )

    async def record_progress(
        self,
        job_id: str,
        progress_pct: int,
        stage: str,
        message: str | None = None,
    ) -> JobResponse:
        """Update job progress and emit a ``progress`` SSE event."""
        job = await self._store.get(job_id)
        if job is None:
            raise JobNotFoundError(f"Job {job_id} not found")
        if job.status in TERMINAL_JOB_STATUSES:
            return job

        now = datetime.now(UTC)
        clamped_pct = max(0, min(100, progress_pct))
        updated = job.model_copy(
            update={
                "status": JobStatus.RUNNING,
                "progress_pct": clamped_pct,
                "stage": stage,
                "message": message,
                "started_at": job.started_at or now,
                "updated_at": now,
            }
        )
        await self._store.save(updated)
        await self._store.append_event(
            updated.job_id,
            JobProgressEvent(
                job_id=updated.job_id,
                event="progress",
                status=updated.status,
                progress_pct=updated.progress_pct,
                stage=updated.stage,
                message=updated.message,
                timestamp=now,
            ),
        )
        return updated

    async def mark_completed(
        self,
        job_id: str,
        result: dict[str, Any] | None = None,
        message: str | None = None,
    ) -> JobResponse:
        """Mark a job completed and emit a terminal ``completed`` SSE event."""
        job = await self._store.get(job_id)
        if job is None:
            raise JobNotFoundError(f"Job {job_id} not found")
        if job.status in TERMINAL_JOB_STATUSES:
            return job

        now = datetime.now(UTC)
        updated = job.model_copy(
            update={
                "status": JobStatus.COMPLETED,
                "progress_pct": 100,
                "stage": "completed",
                "message": message or "Job completed",
                "result": result,
                "error": None,
                "started_at": job.started_at or now,
                "finished_at": now,
                "updated_at": now,
            }
        )
        await self._store.save(updated)
        await self._store.append_event(
            updated.job_id,
            JobProgressEvent(
                job_id=updated.job_id,
                event="completed",
                status=JobStatus.COMPLETED,
                progress_pct=100,
                stage="completed",
                message=updated.message,
                result=result,
                timestamp=now,
            ),
        )
        return updated

    async def mark_failed(
        self,
        job_id: str,
        error: str,
        stage: str = "failed",
    ) -> JobResponse:
        """Mark a job failed and emit a terminal ``failed`` SSE event."""
        job = await self._store.get(job_id)
        if job is None:
            raise JobNotFoundError(f"Job {job_id} not found")
        if job.status in TERMINAL_JOB_STATUSES:
            return job

        now = datetime.now(UTC)
        updated = job.model_copy(
            update={
                "status": JobStatus.FAILED,
                "stage": stage,
                "message": error,
                "error": error,
                "started_at": job.started_at or now,
                "finished_at": now,
                "updated_at": now,
            }
        )
        await self._store.save(updated)
        await self._store.append_event(
            updated.job_id,
            JobProgressEvent(
                job_id=updated.job_id,
                event="failed",
                status=JobStatus.FAILED,
                progress_pct=updated.progress_pct,
                stage=stage,
                message=error,
                error=error,
                timestamp=now,
            ),
        )
        return updated

    async def cancel_job(
        self,
        job_id: str,
        user_id: int,
        workspace_id: int | None = None,
        *,
        reason: str | None = None,
        db: AsyncSession | None = None,
    ) -> JobCancelResponse:
        """Cancel a job idempotently, revoke Celery execution, and emit SSE event.

        With ``db`` the experiment of the job is cancelled too. A revoked task never
        runs, so nothing else would end it.
        """
        job = await self.get_job(job_id, user_id=user_id, workspace_id=workspace_id)
        if job.status in TERMINAL_JOB_STATUSES:
            return JobCancelResponse(
                job_id=job.job_id,
                status=job.status,
                cancelled=(job.status == JobStatus.CANCELLED),
                already_terminal=True,
                message=f"Job is already {job.status.value}",
            )

        if job.celery_task_id:
            self._revoker(job.celery_task_id)
        if db is not None and job.target_id and job.kind in _EXPERIMENT_KINDS:
            await cancel_experiment_under_way(db, job.target_id)
        elif db is not None and job.target_id and job.kind in _RUN_OF_KIND:
            await fail_waiting_run(
                db,
                _RUN_OF_KIND[job.kind],
                job.target_id,
                "Cancelled before it started.",
                task_id=job.job_id,
            )

        now = datetime.now(UTC)
        cancel_msg = reason or "Job cancelled by user"
        updated = job.model_copy(
            update={
                "status": JobStatus.CANCELLED,
                "stage": "cancelled",
                "message": cancel_msg,
                "finished_at": now,
                "updated_at": now,
            }
        )
        await self._store.save(updated)
        await self._store.append_event(
            updated.job_id,
            JobProgressEvent(
                job_id=updated.job_id,
                event="cancelled",
                status=JobStatus.CANCELLED,
                progress_pct=updated.progress_pct,
                stage="cancelled",
                message=cancel_msg,
                timestamp=now,
            ),
        )
        return JobCancelResponse(
            job_id=updated.job_id,
            status=JobStatus.CANCELLED,
            cancelled=True,
            already_terminal=False,
            message=cancel_msg,
        )

    async def retry_job(
        self,
        job_id: str,
        user_id: int,
        workspace_id: int | None = None,
        *,
        db: AsyncSession | None = None,
        dispatcher: JobDispatcher | None = None,
    ) -> JobRetryResponse:
        """Retry a failed or cancelled job by creating a linked follow-up job."""
        job = await self.get_job(job_id, user_id=user_id, workspace_id=workspace_id)
        if job.status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
            raise JobStateError(
                f"Cannot retry job in status '{job.status.value}'; "
                "only failed or cancelled jobs can be retried"
            )

        new_job = await self.start_job(
            user_id=user_id,
            kind=job.kind,
            workspace_id=job.workspace_id,
            target_id=job.target_id,
            payload=dict(job.payload),
            trigger=JobTrigger.RETRY,
            schedule_id=job.schedule_id,
            name=job.name,
            parent_job_id=job.job_id,
            retry_count=job.retry_count + 1,
            db=db,
            dispatcher=dispatcher,
        )
        return JobRetryResponse(job=new_job, retried_from_job_id=job.job_id)

    async def stream_events(
        self,
        job_id: str,
        user_id: int,
        workspace_id: int | None = None,
        *,
        heartbeat_seconds: float = 15.0,
        max_duration_seconds: float = 10_800.0,
    ) -> AsyncGenerator[str, None]:
        """Yield SSE frames for a job until it reaches a terminal state."""
        job = await self.get_job(job_id, user_id=user_id, workspace_id=workspace_id)
        started_monotonic = time.monotonic()
        seen: set[tuple[Any, ...]] = set()

        async with self._store.subscribe(job_id) as queue:
            history = await self._store.get_events(job_id)
            if history:
                for evt in history:
                    fp = _event_fingerprint(evt)
                    if fp in seen:
                        continue
                    seen.add(fp)
                    yield format_sse_event(evt)
                    if evt.status in TERMINAL_JOB_STATUSES:
                        return
            else:
                initial = JobProgressEvent(
                    job_id=job.job_id,
                    event=_event_type_for_status(job.status),
                    status=job.status,
                    progress_pct=job.progress_pct,
                    stage=job.stage,
                    message=job.message,
                    error=job.error,
                    result=job.result,
                    timestamp=job.updated_at,
                )
                seen.add(_event_fingerprint(initial))
                yield format_sse_event(initial)
                if job.status in TERMINAL_JOB_STATUSES:
                    return

            # Re-check live state in case Celery reached a terminal status.
            refreshed = await self.get_job(
                job_id, user_id=user_id, workspace_id=workspace_id
            )
            if refreshed.status in TERMINAL_JOB_STATUSES:
                terminal = JobProgressEvent(
                    job_id=refreshed.job_id,
                    event=_event_type_for_status(refreshed.status),
                    status=refreshed.status,
                    progress_pct=refreshed.progress_pct,
                    stage=refreshed.stage,
                    message=refreshed.message,
                    error=refreshed.error,
                    result=refreshed.result,
                    timestamp=refreshed.updated_at,
                )
                fp = _event_fingerprint(terminal)
                if fp not in seen:
                    seen.add(fp)
                    yield format_sse_event(terminal)
                return

            while (time.monotonic() - started_monotonic) < max_duration_seconds:
                remaining = max_duration_seconds - (
                    time.monotonic() - started_monotonic
                )
                wait_timeout = min(heartbeat_seconds, max(0.05, remaining))
                try:
                    evt = await asyncio.wait_for(queue.get(), timeout=wait_timeout)
                except TimeoutError:
                    current = await self.get_job(
                        job_id, user_id=user_id, workspace_id=workspace_id
                    )
                    if current.status in TERMINAL_JOB_STATUSES:
                        terminal = JobProgressEvent(
                            job_id=current.job_id,
                            event=_event_type_for_status(current.status),
                            status=current.status,
                            progress_pct=current.progress_pct,
                            stage=current.stage,
                            message=current.message,
                            error=current.error,
                            result=current.result,
                            timestamp=current.updated_at,
                        )
                        fp = _event_fingerprint(terminal)
                        if fp not in seen:
                            seen.add(fp)
                            yield format_sse_event(terminal)
                        return
                    yield ": keep-alive\n\n"
                    continue

                fp = _event_fingerprint(evt)
                if fp in seen:
                    continue
                seen.add(fp)
                yield format_sse_event(evt)
                if evt.status in TERMINAL_JOB_STATUSES:
                    return


_default_job_service: JobService | None = None


def get_default_job_service() -> JobService:
    """Return the process-wide ``JobService`` singleton."""
    global _default_job_service
    if _default_job_service is None:
        _default_job_service = JobService()
    return _default_job_service


def set_default_job_service(service: JobService | None) -> None:
    """Override or reset the default ``JobService`` (intended for tests)."""
    global _default_job_service
    _default_job_service = service


def create_in_memory_job_service(
    *,
    dispatcher: JobDispatcher | None = None,
    revoker: JobRevoker | None = None,
    inspector: JobStateInspector | None = None,
) -> JobService:
    """Helper factory creating an isolated in-memory ``JobService``."""
    return JobService(
        store=InMemoryJobStore(),
        dispatcher=dispatcher,
        revoker=revoker,
        inspector=inspector,
    )
