"""Job state and progress event store (Redis with automatic in-memory fallback)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from app.schemas.job import (
    TERMINAL_JOB_STATUSES,
    JobKind,
    JobProgressEvent,
    JobResponse,
    JobStatus,
)

logger = logging.getLogger(__name__)

_DEFAULT_TTL_SECONDS = 7 * 24 * 3600  # 7 days
_MAX_EVENTS_PER_JOB = 500
_DEFAULT_MAX_MEMORY_JOBS = 1000
_PUBSUB_POLL_TIMEOUT_SECONDS = 1.0


class JobStore(Protocol):
    """Storage protocol for job records and progress event streams."""

    async def save(self, job: JobResponse) -> None: ...

    async def get(self, job_id: str) -> JobResponse | None: ...

    async def get_by_celery_task_id(
        self, celery_task_id: str
    ) -> JobResponse | None: ...

    async def list_for_user(
        self,
        user_id: int,
        *,
        workspace_id: int | None = None,
        kind: JobKind | None = None,
        status: JobStatus | None = None,
        schedule_id: int | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[JobResponse], int]: ...

    async def append_event(self, job_id: str, event: JobProgressEvent) -> None: ...

    async def get_events(self, job_id: str) -> list[JobProgressEvent]: ...

    def subscribe(self, job_id: str) -> Any: ...

    async def clear(self) -> None: ...


class InMemoryJobStore:
    """Bounded in-memory job store used for tests and Redis-offline fallback."""

    def __init__(
        self,
        *,
        max_jobs: int = _DEFAULT_MAX_MEMORY_JOBS,
        ttl_seconds: int = _DEFAULT_TTL_SECONDS,
    ) -> None:
        self._max_jobs = max(1, max_jobs)
        self._ttl_seconds = ttl_seconds
        self._jobs: dict[str, JobResponse] = {}
        self._task_index: dict[str, str] = {}
        self._events: dict[str, list[JobProgressEvent]] = {}
        self._subscribers: dict[str, set[asyncio.Queue[JobProgressEvent]]] = {}

    def _evict_job(self, job_id: str) -> None:
        removed = self._jobs.pop(job_id, None)
        if removed is not None and removed.celery_task_id:
            if self._task_index.get(removed.celery_task_id) == job_id:
                self._task_index.pop(removed.celery_task_id, None)
        self._events.pop(job_id, None)

    def _prune(self) -> None:
        cutoff = datetime.now(UTC) - timedelta(seconds=self._ttl_seconds)
        expired_ids = [
            jid for jid, job in self._jobs.items() if job.updated_at < cutoff
        ]
        for jid in expired_ids:
            self._evict_job(jid)

        if len(self._jobs) <= self._max_jobs:
            return

        # Evict oldest terminal jobs first, then oldest non-terminal jobs if needed.
        overflow = len(self._jobs) - self._max_jobs
        ordered = sorted(
            self._jobs.values(),
            key=lambda j: (j.status not in TERMINAL_JOB_STATUSES, j.updated_at),
        )
        for job in ordered[:overflow]:
            self._evict_job(job.job_id)

    async def save(self, job: JobResponse) -> None:
        stored = job.model_copy(deep=True)
        self._jobs[stored.job_id] = stored
        if stored.celery_task_id:
            self._task_index[stored.celery_task_id] = stored.job_id
        self._prune()

    async def get(self, job_id: str) -> JobResponse | None:
        job = self._jobs.get(job_id)
        return job.model_copy(deep=True) if job is not None else None

    async def get_by_celery_task_id(self, celery_task_id: str) -> JobResponse | None:
        job_id = self._task_index.get(celery_task_id)
        if job_id is None:
            return None
        return await self.get(job_id)

    async def list_for_user(
        self,
        user_id: int,
        *,
        workspace_id: int | None = None,
        kind: JobKind | None = None,
        status: JobStatus | None = None,
        schedule_id: int | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[JobResponse], int]:
        matching = [
            job.model_copy(deep=True)
            for job in self._jobs.values()
            if job.user_id == user_id
            and (workspace_id is None or job.workspace_id == workspace_id)
            and (kind is None or job.kind == kind)
            and (status is None or job.status == status)
            and (schedule_id is None or job.schedule_id == schedule_id)
        ]
        matching.sort(key=lambda j: j.created_at, reverse=True)
        total = len(matching)
        page = matching[offset:] if limit is None else matching[offset : offset + limit]
        return page, total

    async def append_event(self, job_id: str, event: JobProgressEvent) -> None:
        stored_event = event.model_copy(deep=True)
        events = self._events.setdefault(job_id, [])
        events.append(stored_event)
        if len(events) > _MAX_EVENTS_PER_JOB:
            del events[: len(events) - _MAX_EVENTS_PER_JOB]
        for queue in list(self._subscribers.get(job_id, ())):
            queue.put_nowait(stored_event.model_copy(deep=True))

    async def get_events(self, job_id: str) -> list[JobProgressEvent]:
        return [e.model_copy(deep=True) for e in self._events.get(job_id, [])]

    @asynccontextmanager
    async def subscribe(
        self, job_id: str
    ) -> AsyncIterator[asyncio.Queue[JobProgressEvent]]:
        queue: asyncio.Queue[JobProgressEvent] = asyncio.Queue()
        subscribers = self._subscribers.setdefault(job_id, set())
        subscribers.add(queue)
        try:
            yield queue
        finally:
            subscribers.discard(queue)
            if not subscribers:
                self._subscribers.pop(job_id, None)

    async def clear(self) -> None:
        self._jobs.clear()
        self._task_index.clear()
        self._events.clear()
        self._subscribers.clear()


class RedisJobStore:
    """Redis-backed job store with transparent in-memory fallback.

    Keeps separate ``redis.asyncio.Redis`` clients per running event loop so
    Celery tasks (``asyncio.run``) and FastAPI requests never hit cross-loop
    errors. Uses a dedicated pub/sub client without a short read timeout and
    polls ``pubsub.get_message`` so idle intervals never kill live SSE streams.
    Only writes to ``_fallback`` when Redis is unavailable.
    """

    def __init__(
        self,
        redis_url: str,
        *,
        ttl_seconds: int = _DEFAULT_TTL_SECONDS,
        key_prefix: str = "ezcross:jobs",
        max_fallback_jobs: int = _DEFAULT_MAX_MEMORY_JOBS,
    ) -> None:
        self._redis_url = redis_url
        self._ttl_seconds = ttl_seconds
        self._prefix = key_prefix
        self._fallback = InMemoryJobStore(
            max_jobs=max_fallback_jobs, ttl_seconds=ttl_seconds
        )
        self._client: Any = None
        self._client_loop: asyncio.AbstractEventLoop | None = None
        self._pubsub_client: Any = None
        self._pubsub_loop: asyncio.AbstractEventLoop | None = None
        self._warned_fallback = False

    def _job_key(self, job_id: str) -> str:
        return f"{self._prefix}:record:{job_id}"

    def _task_key(self, celery_task_id: str) -> str:
        return f"{self._prefix}:task:{celery_task_id}"

    def _user_index_key(self, user_id: int) -> str:
        return f"{self._prefix}:user:{user_id}"

    def _events_key(self, job_id: str) -> str:
        return f"{self._prefix}:events:{job_id}"

    def _channel_key(self, job_id: str) -> str:
        return f"{self._prefix}:ch:{job_id}"

    def _get_client(self) -> Any:
        try:
            import redis.asyncio as aioredis
        except ImportError:
            return None

        loop = asyncio.get_running_loop()
        if self._client is None or self._client_loop is not loop:
            self._client = aioredis.from_url(  # type: ignore[no-untyped-call]
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=2.0,
            )
            self._client_loop = loop
        return self._client

    def _get_pubsub_client(self) -> Any:
        """Return a Redis client configured for long-lived pub/sub subscriptions."""
        try:
            import redis.asyncio as aioredis
        except ImportError:
            return None

        loop = asyncio.get_running_loop()
        if self._pubsub_client is None or self._pubsub_loop is not loop:
            self._pubsub_client = aioredis.from_url(  # type: ignore[no-untyped-call]
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=None,
                health_check_interval=30,
            )
            self._pubsub_loop = loop
        return self._pubsub_client

    def _log_fallback(self, exc: Exception) -> None:
        if not self._warned_fallback:
            logger.warning(
                "Redis job store unavailable (%s); falling back to in-memory store",
                exc,
            )
            self._warned_fallback = True

    async def save(self, job: JobResponse) -> None:
        client = self._get_client()
        if client is not None:
            try:
                payload = job.model_dump_json()
                pipe = client.pipeline()
                pipe.set(self._job_key(job.job_id), payload, ex=self._ttl_seconds)
                pipe.zadd(
                    self._user_index_key(job.user_id),
                    {job.job_id: job.created_at.timestamp()},
                )
                pipe.expire(self._user_index_key(job.user_id), self._ttl_seconds)
                if job.celery_task_id:
                    pipe.set(
                        self._task_key(job.celery_task_id),
                        job.job_id,
                        ex=self._ttl_seconds,
                    )
                await pipe.execute()
                return
            except Exception as exc:  # noqa: BLE001
                self._log_fallback(exc)

        await self._fallback.save(job)

    async def get(self, job_id: str) -> JobResponse | None:
        client = self._get_client()
        if client is not None:
            try:
                raw = await client.get(self._job_key(job_id))
                if raw is not None:
                    return JobResponse.model_validate_json(raw)
                return None
            except Exception as exc:  # noqa: BLE001
                self._log_fallback(exc)
        return await self._fallback.get(job_id)

    async def get_by_celery_task_id(self, celery_task_id: str) -> JobResponse | None:
        client = self._get_client()
        if client is not None:
            try:
                job_id = await client.get(self._task_key(celery_task_id))
                if job_id is not None:
                    return await self.get(str(job_id))
                return None
            except Exception as exc:  # noqa: BLE001
                self._log_fallback(exc)
        return await self._fallback.get_by_celery_task_id(celery_task_id)

    async def list_for_user(
        self,
        user_id: int,
        *,
        workspace_id: int | None = None,
        kind: JobKind | None = None,
        status: JobStatus | None = None,
        schedule_id: int | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[JobResponse], int]:
        client = self._get_client()
        if client is not None:
            try:
                job_ids: list[str] = await client.zrevrange(
                    self._user_index_key(user_id), 0, -1
                )
                if job_ids:
                    raw_values: list[str | None] = await client.mget(
                        [self._job_key(jid) for jid in job_ids]
                    )
                    matching: list[JobResponse] = []
                    for raw in raw_values:
                        if raw is None:
                            continue
                        job = JobResponse.model_validate_json(raw)
                        if job.user_id != user_id:
                            continue
                        if (
                            workspace_id is not None
                            and job.workspace_id != workspace_id
                        ):
                            continue
                        if kind is not None and job.kind != kind:
                            continue
                        if status is not None and job.status != status:
                            continue
                        if schedule_id is not None and job.schedule_id != schedule_id:
                            continue
                        matching.append(job)
                    total = len(matching)
                    page = (
                        matching[offset:]
                        if limit is None
                        else matching[offset : offset + limit]
                    )
                    return page, total
                return [], 0
            except Exception as exc:  # noqa: BLE001
                self._log_fallback(exc)

        return await self._fallback.list_for_user(
            user_id,
            workspace_id=workspace_id,
            kind=kind,
            status=status,
            schedule_id=schedule_id,
            limit=limit,
            offset=offset,
        )

    async def append_event(self, job_id: str, event: JobProgressEvent) -> None:
        client = self._get_client()
        if client is not None:
            try:
                payload = event.model_dump_json()
                events_key = self._events_key(job_id)
                pipe = client.pipeline()
                pipe.rpush(events_key, payload)
                pipe.ltrim(events_key, -_MAX_EVENTS_PER_JOB, -1)
                pipe.expire(events_key, self._ttl_seconds)
                pipe.publish(self._channel_key(job_id), payload)
                await pipe.execute()
                return
            except Exception as exc:  # noqa: BLE001
                self._log_fallback(exc)

        await self._fallback.append_event(job_id, event)

    async def get_events(self, job_id: str) -> list[JobProgressEvent]:
        client = self._get_client()
        if client is not None:
            try:
                raw_events: list[str] = await client.lrange(
                    self._events_key(job_id), 0, -1
                )
                return [JobProgressEvent.model_validate_json(raw) for raw in raw_events]
            except Exception as exc:  # noqa: BLE001
                self._log_fallback(exc)
        return await self._fallback.get_events(job_id)

    async def _pump_pubsub(
        self,
        pubsub: Any,
        queue: asyncio.Queue[JobProgressEvent],
    ) -> None:
        """Continuously poll pub/sub messages without exiting on idle timeouts."""
        while True:
            try:
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=_PUBSUB_POLL_TIMEOUT_SECONDS,
                )
            except asyncio.CancelledError:
                return
            except TimeoutError:
                continue
            except Exception as exc:  # noqa: BLE001
                if exc.__class__.__name__ == "TimeoutError":
                    continue
                self._log_fallback(exc)
                return

            if message is None:
                await asyncio.sleep(0.01)
                continue
            if message.get("type") != "message":
                continue
            data = message.get("data")
            if isinstance(data, str):
                queue.put_nowait(JobProgressEvent.model_validate_json(data))

    @asynccontextmanager
    async def subscribe(
        self, job_id: str
    ) -> AsyncIterator[asyncio.Queue[JobProgressEvent]]:
        client = self._get_pubsub_client()
        if client is None:
            async with self._fallback.subscribe(job_id) as fallback_queue:
                yield fallback_queue
            return

        queue: asyncio.Queue[JobProgressEvent] = asyncio.Queue()
        pubsub: Any = None
        reader_task: asyncio.Task[None] | None = None
        setup_failed = False

        try:
            pubsub = client.pubsub()
            await pubsub.subscribe(self._channel_key(job_id))
            reader_task = asyncio.create_task(self._pump_pubsub(pubsub, queue))
        except Exception as exc:  # noqa: BLE001
            self._log_fallback(exc)
            setup_failed = True
            if pubsub is not None:
                try:
                    await pubsub.aclose()
                except Exception:  # noqa: BLE001
                    pass

        if setup_failed:
            async with self._fallback.subscribe(job_id) as fallback_queue:
                yield fallback_queue
            return

        try:
            yield queue
        finally:
            if reader_task is not None:
                reader_task.cancel()
                try:
                    await reader_task
                except asyncio.CancelledError:
                    pass
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(self._channel_key(job_id))
                    await pubsub.aclose()
                except Exception:  # noqa: BLE001
                    pass

    async def clear(self) -> None:
        await self._fallback.clear()
