"""Unified local engine contract and cooperative job runner (Issue #31).

Provides Pydantic v2 models, a structural ``LocalEngineProtocol``, thread- and
async-safe ``CancellationToken``, and ``LocalEngineJobRunner`` aligned with the
algorithm provider contract (PR #106 / ADR 0016) so simulation, optimisation,
and forecasting engines all execute as tracked jobs with monotonic progress and
cooperative cancellation.
"""

from __future__ import annotations

import asyncio
import inspect
import math
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EngineCapability = Literal["simulation", "optimisation", "forecasting"]
EngineJobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]

TERMINAL_STATUSES: frozenset[EngineJobStatus] = frozenset(
    {"completed", "failed", "cancelled"}
)

_CAPABILITY_ALIASES: dict[str, EngineCapability] = {
    "simulation": "simulation",
    "optimisation": "optimisation",
    "optimization": "optimisation",
    "forecasting": "forecasting",
}


def normalize_capability(raw: str) -> EngineCapability:
    """Normalise capability labels (including US/UK spelling) to canonical values."""
    normalized = _CAPABILITY_ALIASES.get(raw.strip().lower())
    if normalized is None:
        raise EngineValidationError(
            f"Unsupported engine capability '{raw}'. "
            "Expected one of: simulation, optimisation, forecasting."
        )
    return normalized


class LocalEngineError(Exception):
    """Base exception for local engine contract errors."""


class EngineValidationError(LocalEngineError):
    """Raised when an engine run request has invalid inputs or unsupported algorithm."""


class EngineCancelledError(LocalEngineError):
    """Raised when a running engine job is cooperatively cancelled."""


class EngineNotFoundError(LocalEngineError):
    """Raised when an engine, capability, or job cannot be found."""


class CancellationToken:
    """Thread- and async-safe cooperative cancellation token for engine jobs."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason: str | None = None

    def cancel(self, reason: str | None = None) -> None:
        """Request cooperative cancellation with an optional human-readable reason."""
        with self._lock:
            if reason is not None and self._reason is None:
                self._reason = reason
            self._event.set()

    @property
    def is_cancelled(self) -> bool:
        """Return ``True`` once cancellation has been requested."""
        return self._event.is_set()

    @property
    def reason(self) -> str | None:
        """Return the cancellation reason, if one was supplied."""
        with self._lock:
            return self._reason

    def raise_if_cancelled(self) -> None:
        """Raise ``EngineCancelledError`` if cancellation has been requested."""
        if self._event.is_set():
            raise EngineCancelledError(self.reason or "Job cancelled")


class EngineDescriptor(BaseModel):
    """Immutable metadata describing a local engine and its supported algorithms."""

    model_config = ConfigDict(frozen=True)

    engine_id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(default="1.0.0", min_length=1, max_length=64)
    capability: EngineCapability
    algorithms: list[str] = Field(default_factory=list)
    supports_cancel: bool = True
    supports_progress: bool = True
    publishable_to_ioe: bool = True
    description: str = ""

    @field_validator("engine_id", "name", "version")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped

    @field_validator("algorithms")
    @classmethod
    def _validate_algorithms(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            stripped = item.strip()
            if not stripped:
                raise ValueError("algorithm id must not be blank")
            if stripped not in cleaned:
                cleaned.append(stripped)
        return cleaned


class EngineRunRequest(BaseModel):
    """Unified run request accepted by every local engine."""

    capability: EngineCapability
    algorithm: str = Field(min_length=1, max_length=120)
    inputs: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    job_id: str | None = Field(default=None, min_length=1, max_length=128)
    engine_id: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("capability", mode="before")
    @classmethod
    def _normalize_capability(cls, value: Any) -> Any:
        if isinstance(value, str):
            mapped = _CAPABILITY_ALIASES.get(value.strip().lower())
            if mapped is not None:
                return mapped
        return value

    @field_validator("algorithm")
    @classmethod
    def _reject_blank_algorithm(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("algorithm must not be blank")
        return stripped

    @field_validator("job_id", "engine_id")
    @classmethod
    def _reject_blank_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class EngineProgressEvent(BaseModel):
    """Normalised progress event emitted during local engine job execution."""

    job_id: str = Field(min_length=1, max_length=128)
    engine_id: str = Field(min_length=1, max_length=120)
    capability: EngineCapability
    stage: str = Field(min_length=1, max_length=120)
    percent: float = Field(ge=0.0, le=100.0)
    status: EngineJobStatus
    message: str = Field(default="", max_length=1000)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    metrics_preview: dict[str, Any] = Field(default_factory=dict)

    @field_validator("percent")
    @classmethod
    def _validate_finite_percent(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("percent must be finite")
        return value


class EngineRunResult(BaseModel):
    """Unified terminal outcome returned by every local engine."""

    job_id: str = Field(min_length=1, max_length=128)
    engine_id: str = Field(min_length=1, max_length=120)
    capability: EngineCapability
    algorithm: str = Field(min_length=1, max_length=120)
    status: EngineJobStatus
    kpis: dict[str, Any] = Field(default_factory=dict)
    series: dict[str, Any] = Field(default_factory=dict)
    outputs: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _compute_duration_if_missing(self) -> EngineRunResult:
        if (
            self.duration_seconds is None
            and self.started_at is not None
            and self.finished_at is not None
        ):
            delta = (self.finished_at - self.started_at).total_seconds()
            self.duration_seconds = max(0.0, delta)
        return self


ProgressCallback = Callable[[EngineProgressEvent], Awaitable[None] | None]


@runtime_checkable
class LocalEngineProtocol(Protocol):
    """Structural protocol implemented by every local calculation engine."""

    def describe(self) -> EngineDescriptor:
        """Return immutable metadata describing this engine."""
        ...

    def validate_inputs(self, request: EngineRunRequest) -> None:
        """Validate engine-specific inputs before calculation starts.

        Raises:
            EngineValidationError: If inputs or algorithm are invalid.
        """
        ...

    async def run(
        self,
        request: EngineRunRequest,
        progress_cb: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> EngineRunResult:
        """Execute the calculation, emitting progress events and checking cancellation."""
        ...


async def emit_progress(
    progress_cb: ProgressCallback,
    *,
    job_id: str,
    engine_id: str,
    capability: EngineCapability,
    stage: str,
    percent: float,
    status: EngineJobStatus = "running",
    message: str = "",
    metrics_preview: dict[str, Any] | None = None,
) -> None:
    """Build and dispatch a progress event, yielding control to the event loop."""
    event = EngineProgressEvent(
        job_id=job_id,
        engine_id=engine_id,
        capability=capability,
        stage=stage,
        percent=percent,
        status=status,
        message=message,
        metrics_preview=metrics_preview or {},
    )
    maybe = progress_cb(event)
    if inspect.isawaitable(maybe):
        await maybe
    await asyncio.sleep(0)


@dataclass
class _JobRecord:
    """Internal mutable job state tracked by ``LocalEngineJobRunner``."""

    job_id: str
    engine_id: str
    capability: EngineCapability
    algorithm: str
    cancel_token: CancellationToken
    status: EngineJobStatus = "queued"
    progress_percent: float = 0.0
    events: list[EngineProgressEvent] = field(default_factory=list)
    result: EngineRunResult | None = None
    task: asyncio.Task[EngineRunResult] | None = None


class LocalEngineJobRunner:
    """Manages async local engine jobs with monotonic progress and cooperative cancel."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, _JobRecord] = {}

    def submit(
        self,
        engine: LocalEngineProtocol,
        request: EngineRunRequest,
        *,
        progress_cb: ProgressCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> str:
        """Schedule an engine job in the current event loop and return its ``job_id``."""
        descriptor = engine.describe()
        token = cancel_token if cancel_token is not None else CancellationToken()

        with self._lock:
            job_id = request.job_id or uuid.uuid4().hex
            if job_id in self._jobs:
                raise EngineValidationError(f"Job '{job_id}' already exists")
            record = _JobRecord(
                job_id=job_id,
                engine_id=descriptor.engine_id,
                capability=descriptor.capability,
                algorithm=request.algorithm,
                cancel_token=token,
            )
            self._jobs[job_id] = record

        effective_request = request.model_copy(
            update={"job_id": job_id, "engine_id": descriptor.engine_id}
        )
        task = asyncio.create_task(
            self._execute_job(
                engine, descriptor, effective_request, record, progress_cb
            )
        )
        with self._lock:
            record.task = task
        return job_id

    async def run_job(
        self,
        engine: LocalEngineProtocol,
        request: EngineRunRequest,
        *,
        progress_cb: ProgressCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> EngineRunResult:
        """Submit a job and await its terminal ``EngineRunResult``."""
        job_id = self.submit(
            engine,
            request,
            progress_cb=progress_cb,
            cancel_token=cancel_token,
        )
        return await self.wait(job_id)

    async def wait(self, job_id: str) -> EngineRunResult:
        """Await completion of a previously submitted job."""
        record = self._get_record(job_id)
        task = record.task
        if task is None:
            if record.result is not None:
                return record.result
            raise EngineNotFoundError(f"Job '{job_id}' has no active task")
        return await task

    def cancel(self, job_id: str, reason: str | None = None) -> bool:
        """Cooperatively cancel a non-terminal job.

        Returns ``True`` if cancellation was signalled, or ``False`` if the job
        had already reached a terminal state (``completed``, ``failed``, or
        ``cancelled``). Never overwrites a completed or failed result.
        """
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                raise EngineNotFoundError(f"Job '{job_id}' not found")
            if record.status in TERMINAL_STATUSES:
                return False
            record.cancel_token.cancel(reason or "Job cancelled")
            return True

    def get_status(self, job_id: str) -> EngineJobStatus:
        """Return the current lifecycle status of ``job_id``."""
        with self._lock:
            return self._get_record_locked(job_id).status

    def get_result(self, job_id: str) -> EngineRunResult | None:
        """Return the terminal ``EngineRunResult`` if finished, else ``None``."""
        with self._lock:
            return self._get_record_locked(job_id).result

    def get_progress_events(self, job_id: str) -> list[EngineProgressEvent]:
        """Return a snapshot list of all recorded progress events for ``job_id``."""
        with self._lock:
            return list(self._get_record_locked(job_id).events)

    def list_jobs(self) -> list[str]:
        """Return all tracked job IDs in insertion order."""
        with self._lock:
            return list(self._jobs.keys())

    def _get_record(self, job_id: str) -> _JobRecord:
        with self._lock:
            return self._get_record_locked(job_id)

    def _get_record_locked(self, job_id: str) -> _JobRecord:
        record = self._jobs.get(job_id)
        if record is None:
            raise EngineNotFoundError(f"Job '{job_id}' not found")
        return record

    async def _execute_job(
        self,
        engine: LocalEngineProtocol,
        descriptor: EngineDescriptor,
        request: EngineRunRequest,
        record: _JobRecord,
        progress_cb: ProgressCallback | None,
    ) -> EngineRunResult:
        job_id = record.job_id
        engine_id = descriptor.engine_id
        capability = descriptor.capability
        token = record.cancel_token
        started_at = datetime.now(UTC)
        start_mono = time.monotonic()

        async def _record_and_forward(event: EngineProgressEvent) -> None:
            pct = float(event.percent)
            if not math.isfinite(pct):
                raise ValueError("percent must be finite")
            clamped = min(100.0, max(0.0, pct))
            with self._lock:
                monotonic_pct = max(record.progress_percent, clamped)
                normalized = event.model_copy(
                    update={
                        "job_id": job_id,
                        "engine_id": engine_id,
                        "capability": capability,
                        "percent": monotonic_pct,
                    }
                )
                record.progress_percent = monotonic_pct
                if record.status not in TERMINAL_STATUSES:
                    record.status = normalized.status
                record.events.append(normalized)

            if progress_cb is not None:
                maybe = progress_cb(normalized)
                if inspect.isawaitable(maybe):
                    await maybe

        async def _emit_terminal_best_effort(
            status: EngineJobStatus,
            *,
            stage: str,
            percent: float,
            message: str,
        ) -> None:
            try:
                await _record_and_forward(
                    EngineProgressEvent(
                        job_id=job_id,
                        engine_id=engine_id,
                        capability=capability,
                        stage=stage,
                        percent=percent,
                        status=status,
                        message=message,
                    )
                )
            except Exception:
                # Terminal transitions must still finalise job state even if a
                # subscriber raises in its callback.
                pass

        try:
            await _record_and_forward(
                EngineProgressEvent(
                    job_id=job_id,
                    engine_id=engine_id,
                    capability=capability,
                    stage="queued",
                    percent=0.0,
                    status="queued",
                    message=f"Queued {request.algorithm} on {engine_id}",
                )
            )

            token.raise_if_cancelled()

            if request.capability != descriptor.capability:
                raise EngineValidationError(
                    f"Engine '{engine_id}' handles '{descriptor.capability}', "
                    f"not '{request.capability}'"
                )

            try:
                engine.validate_inputs(request)
            except EngineValidationError:
                raise
            except ValueError as exc:
                raise EngineValidationError(str(exc)) from exc

            token.raise_if_cancelled()

            raw_result = await engine.run(request, _record_and_forward, token)
            if not isinstance(raw_result, EngineRunResult):
                raise TypeError(
                    f"Engine '{engine_id}' returned '{type(raw_result).__name__}', "
                    "expected EngineRunResult"
                )

            if token.is_cancelled and raw_result.status != "completed":
                raise EngineCancelledError(token.reason or "Job cancelled")

            finished_at = raw_result.finished_at or datetime.now(UTC)
            duration_seconds = (
                raw_result.duration_seconds
                if raw_result.duration_seconds is not None
                else round(max(0.0, time.monotonic() - start_mono), 6)
            )
            final_result = raw_result.model_copy(
                update={
                    "job_id": job_id,
                    "engine_id": engine_id,
                    "capability": capability,
                    "algorithm": request.algorithm,
                    "started_at": raw_result.started_at or started_at,
                    "finished_at": finished_at,
                    "duration_seconds": duration_seconds,
                }
            )

            with self._lock:
                needs_terminal = not (
                    record.events
                    and record.events[-1].status == "completed"
                    and record.events[-1].percent == 100.0
                )

            if final_result.status == "completed" and needs_terminal:
                await _emit_terminal_best_effort(
                    "completed",
                    stage="completed",
                    percent=100.0,
                    message=f"Completed {request.algorithm}",
                )

            with self._lock:
                record.status = final_result.status
                record.result = final_result
            return final_result

        except EngineCancelledError as exc:
            finished_at = datetime.now(UTC)
            duration_seconds = round(max(0.0, time.monotonic() - start_mono), 6)
            cancel_msg = str(exc) or "Job cancelled"
            with self._lock:
                current_pct = record.progress_percent
            await _emit_terminal_best_effort(
                "cancelled",
                stage="cancelled",
                percent=current_pct,
                message=cancel_msg,
            )
            cancelled_result = EngineRunResult(
                job_id=job_id,
                engine_id=engine_id,
                capability=capability,
                algorithm=request.algorithm,
                status="cancelled",
                error=cancel_msg,
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=duration_seconds,
            )
            with self._lock:
                record.status = "cancelled"
                record.result = cancelled_result
            return cancelled_result

        except Exception as exc:
            finished_at = datetime.now(UTC)
            duration_seconds = round(max(0.0, time.monotonic() - start_mono), 6)
            error_msg = f"{type(exc).__name__}: {exc}"
            with self._lock:
                current_pct = record.progress_percent
            await _emit_terminal_best_effort(
                "failed",
                stage="failed",
                percent=current_pct,
                message=error_msg,
            )
            failed_result = EngineRunResult(
                job_id=job_id,
                engine_id=engine_id,
                capability=capability,
                algorithm=request.algorithm,
                status="failed",
                error=error_msg,
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=duration_seconds,
            )
            with self._lock:
                record.status = "failed"
                record.result = failed_result
            return failed_result
