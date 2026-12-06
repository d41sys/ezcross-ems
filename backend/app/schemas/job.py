"""Pydantic v2 schemas for the unified job contract (Issue #18)."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class JobKind(enum.StrEnum):
    """Supported asynchronous calculation job kinds."""

    SIMULATION = "simulation"
    FORECAST = "forecast"
    OPTIMIZATION = "optimization"
    EXPERIMENT = "experiment"
    ENVIRONMENT_RUN = "environment_run"
    SCHEDULED = "scheduled"


class JobStatus(enum.StrEnum):
    """Lifecycle states of a job."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}
)


class JobTrigger(enum.StrEnum):
    """How a job execution was initiated."""

    API = "api"
    SCHEDULE = "schedule"
    RETRY = "retry"


JobEventType = Literal["progress", "completed", "failed", "cancelled"]


class JobStartRequest(BaseModel):
    """Payload to start a new job via ``POST /api/v1/jobs``."""

    kind: JobKind
    workspace_id: int | None = Field(default=None, ge=1)
    target_id: int | None = Field(default=None, ge=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    schedule_id: int | None = Field(default=None, ge=1)
    trigger: JobTrigger = JobTrigger.API
    name: str | None = Field(default=None, max_length=255)


class JobResponse(BaseModel):
    """Canonical representation of a job across API, SSE, and schedules."""

    model_config = ConfigDict(from_attributes=True)

    job_id: str
    celery_task_id: str | None = None
    kind: JobKind
    status: JobStatus
    trigger: JobTrigger = JobTrigger.API
    user_id: int
    workspace_id: int | None = None
    target_id: int | None = None
    schedule_id: int | None = None
    name: str | None = None
    progress_pct: int = Field(default=0, ge=0, le=100)
    stage: str = "queued"
    message: str | None = None
    retry_count: int = Field(default=0, ge=0)
    parent_job_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class JobProgressEvent(BaseModel):
    """Structured Server-Sent Event payload emitted for a job."""

    job_id: str
    event: JobEventType
    status: JobStatus
    progress_pct: int = Field(default=0, ge=0, le=100)
    stage: str
    message: str | None = None
    error: str | None = None
    result: dict[str, Any] | None = None
    timestamp: datetime


class JobCancelResponse(BaseModel):
    """Response returned by ``POST /api/v1/jobs/{job_id}/cancel``."""

    job_id: str
    status: JobStatus
    cancelled: bool
    already_terminal: bool = False
    message: str


class JobRetryResponse(BaseModel):
    """Response returned by ``POST /api/v1/jobs/{job_id}/retry``."""

    job: JobResponse
    retried_from_job_id: str


class JobListResponse(BaseModel):
    """Paginated list of jobs scoped to the current user/workspace."""

    items: list[JobResponse]
    total: int
