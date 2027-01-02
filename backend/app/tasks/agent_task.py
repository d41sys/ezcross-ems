"""Durable agent lead and specialist Celery tasks."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from numbers import Real
from typing import Any, Protocol, cast

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.enums import AgentRunState
from app.repositories.agent_repository import (
    append_event,
    get_run,
)
from app.services.agent.contracts import GatewayRequest
from app.services.agent.gateway import AgentModelGateway
from app.services.agent.run_cancellation import (
    cancel_requested,
    finish_cancelled_run,
    settle_conversation,
)
from app.services.agent.state import assert_run_transition
from app.services.run_errors import RunStoppedError
from app.tasks.async_bridge import run_once
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)\S+"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^:\s/]*:)[^@\s/]+@"),
        r"\1[REDACTED]@",
    ),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|token|secret|password|passwd|pwd)\s*[=:]\s*\S+"
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
)


class _AsyncResult(Protocol):
    id: str | None


class _CeleryTask[**P, R](Protocol):
    name: str

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R: ...

    def delay(self, *args: P.args, **kwargs: P.kwargs) -> _AsyncResult: ...

    def apply_async(
        self,
        args: tuple[Any, ...] | None = None,
        kwargs: dict[str, Any] | None = None,
        **options: Any,
    ) -> _AsyncResult: ...


def _celery_task[**P, R](
    *,
    name: str,
) -> Callable[[Callable[P, R]], _CeleryTask[P, R]]:
    def _decorator(func: Callable[P, R]) -> _CeleryTask[P, R]:
        return cast(_CeleryTask[P, R], celery_app.task(name=name)(func))

    return _decorator


def _sanitize_error(exc: BaseException, *, max_len: int = 200) -> str:
    """Return a single-line, credential-redacted error summary."""
    raw = str(exc).replace("\r", " ").replace("\n", " ").strip()
    if not raw:
        raw = type(exc).__name__
    for pattern, replacement in _SECRET_PATTERNS:
        raw = pattern.sub(replacement, raw)
    return raw[:max_len]


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _has_non_finite_value(value: Any) -> bool:
    if isinstance(value, (bool, int)):
        return False
    if isinstance(value, (float, Decimal)):
        return not math.isfinite(float(value))
    if isinstance(value, Real):
        return not math.isfinite(float(value))
    if isinstance(value, dict):
        return any(
            _has_non_finite_value(k) or _has_non_finite_value(v)
            for k, v in value.items()
        )
    if isinstance(value, (list, tuple, set)):
        return any(_has_non_finite_value(item) for item in value)
    return False


def _validate_run_ids(
    run_id: object,
    conversation_id: object,
    user_id: object,
    workspace_id: object,
) -> str | None:
    for field_name, field_value in (
        ("run_id", run_id),
        ("conversation_id", conversation_id),
        ("user_id", user_id),
        ("workspace_id", workspace_id),
    ):
        if not _is_positive_int(field_value):
            return f"Invalid {field_name}: expected a positive integer"
    return None


def _validate_plan_payload(plan_payload: object) -> str | None:
    if not isinstance(plan_payload, dict):
        return "Invalid plan_payload: expected a mapping"
    if _has_non_finite_value(plan_payload):
        return "Invalid plan_payload: contains non-finite numeric values"
    return None


def _validate_tool_arguments(arguments: object) -> str | None:
    if not isinstance(arguments, dict):
        return "Invalid tool arguments: expected a mapping"
    if any(not isinstance(key, str) for key in arguments):
        return "Invalid tool arguments: keys must be strings"
    if "created_by" in arguments:
        return "Invalid tool arguments: 'created_by' cannot be overridden"
    if _has_non_finite_value(arguments):
        return "Invalid tool arguments: contains non-finite numeric values"
    return None


async def _safe_rollback(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except Exception as rollback_exc:
        logger.warning(
            "Agent task DB rollback failed: %s",
            _sanitize_error(rollback_exc),
        )


async def _mark_run_failed(
    db: AsyncSession,
    run_id: int,
    user_id: int,
    workspace_id: int,
    error_message: str,
) -> None:
    """Safely roll back and transition an active run to terminal FAILED state."""
    await _safe_rollback(db)
    try:
        failed = await get_run(db, run_id, user_id, workspace_id)
        if failed is None:
            return
        await db.refresh(failed, with_for_update=True)
        if failed.status in (AgentRunState.QUEUED, AgentRunState.RUNNING):
            failed.status = AgentRunState.FAILED
            failed.error_summary = error_message[:500]
            failed.finished_at = datetime.now(UTC)
            await settle_conversation(db, failed)
            await db.commit()
        else:
            await _safe_rollback(db)
    except Exception as persist_exc:
        logger.error(
            "Lead run %d: failed to persist terminal FAILED state: %s",
            run_id,
            _sanitize_error(persist_exc),
        )
        await _safe_rollback(db)


@_celery_task(name="app.tasks.agent_task.run_lead_agent")
def run_lead_agent(
    run_id: int,
    conversation_id: int,
    plan_payload: dict[str, Any],
    user_id: int,
    workspace_id: int,
) -> dict[str, Any]:
    """Execute a lead agent run for an approved plan.

    This is a Celery task — runs in a worker process.
    """
    id_error = _validate_run_ids(run_id, conversation_id, user_id, workspace_id)
    if id_error is not None:
        logger.warning("Lead run rejected due to invalid identifiers: %s", id_error)
        return {"status": "failed", "error": id_error}

    async def _execute() -> dict[str, Any]:
        from app.services.agent.providers import create_configured_adapter

        async_engine = None
        try:
            async_engine = create_async_engine(settings.DATABASE_URL)
            session_factory = async_sessionmaker(async_engine, expire_on_commit=False)

            async with session_factory() as db:
                try:
                    adapter = create_configured_adapter()
                    gateway = AgentModelGateway(adapter=adapter)
                except Exception as exc:
                    sanitized = _sanitize_error(exc, max_len=200)
                    logger.error(
                        "Lead run %d failed to initialize model adapter: %s",
                        run_id,
                        sanitized,
                    )
                    await _mark_run_failed(
                        db,
                        run_id,
                        user_id,
                        workspace_id,
                        _sanitize_error(exc, max_len=500),
                    )
                    return {
                        "status": "failed",
                        "run_id": run_id,
                        "error": sanitized,
                    }

                return await execute_lead_run(
                    db,
                    gateway,
                    run_id,
                    conversation_id,
                    plan_payload,
                    user_id,
                    workspace_id,
                )
        except Exception as exc:
            sanitized = _sanitize_error(exc, max_len=200)
            logger.error("Lead run %d infrastructure failure: %s", run_id, sanitized)
            return {
                "status": "failed",
                "run_id": run_id,
                "error": sanitized,
            }
        finally:
            if async_engine is not None:
                await async_engine.dispose()

    return run_once(run_lead_agent, f"agent_run:{run_id}", _execute)


async def execute_lead_run(
    db: AsyncSession,
    gateway: AgentModelGateway,
    run_id: int,
    conversation_id: int,
    plan_payload: dict[str, Any],
    user_id: int,
    workspace_id: int,
) -> dict[str, Any]:
    """Run the lead agent loop, honouring cancellation at every checkpoint."""
    from app.services.agent.contracts import ToolCallProposed
    from app.services.agent.tool_registry import is_tool_allowed
    from app.services.experiment_command_service import create_and_enqueue

    id_error = _validate_run_ids(run_id, conversation_id, user_id, workspace_id)
    if id_error is not None:
        logger.warning("Lead run rejected due to invalid identifiers: %s", id_error)
        return {"status": "failed", "error": id_error}

    try:
        run = await get_run(db, run_id, user_id, workspace_id)
        if run is None:
            return {"error": "Run not found"}

        # Locked re-read so a concurrent cancel cannot be overwritten by the start.
        await db.refresh(run, with_for_update=True)
        if (
            run.status == AgentRunState.RUNNING
            and run.cancellation_requested_at is None
        ):
            # Its worker was killed, and the task was handed out again.
            stopped = str(RunStoppedError())
            await _mark_run_failed(db, run_id, user_id, workspace_id, stopped)
            return {"status": "failed", "run_id": run_id, "error": stopped}
        if run.status not in (AgentRunState.QUEUED, AgentRunState.RUNNING):
            # Cancelled while queued (revoke raced the worker) or already handled.
            status = run.status
            await _safe_rollback(db)
            return {"status": status, "run_id": run_id}
        if run.cancellation_requested_at is not None:
            await finish_cancelled_run(db, run)
            return {"status": AgentRunState.CANCELLED, "run_id": run_id}

        payload_error = _validate_plan_payload(plan_payload)
        if payload_error is not None:
            logger.warning("Lead run %d rejected: %s", run_id, payload_error)
            await _mark_run_failed(db, run_id, user_id, workspace_id, payload_error)
            return {"status": "failed", "run_id": run_id, "error": payload_error}

        assert_run_transition(AgentRunState.QUEUED, AgentRunState.RUNNING)
        run.status = AgentRunState.RUNNING
        run.started_at = datetime.now(UTC)
        await db.commit()

        messages = [
            {
                "role": "system",
                "content": "You are a DigiRES experiment lead agent.",
            },
            {
                "role": "user",
                "content": (
                    f"Execute the approved plan: "
                    f"{plan_payload.get('objective', '')}. "
                    f"Service: {plan_payload.get('service', 'unknown')}. "
                    f"Algorithms: "
                    f"{plan_payload.get('algorithm_ids', [])}. "
                    f"KPIs: {plan_payload.get('kpi_ids', [])}."
                ),
            },
        ]

        request = GatewayRequest(
            profile="lead",
            messages=messages,
            idempotency_key=f"lead-run-{run_id}",
        )
        events = await gateway.stream(request)

        for event in events:
            if not isinstance(event, ToolCallProposed):
                continue
            if not is_tool_allowed(event.name, "lead"):
                continue
            # Checkpoint: never start a tool call / child enqueue after cancel.
            if await cancel_requested(db, run):
                await finish_cancelled_run(db, run)
                return {"status": AgentRunState.CANCELLED, "run_id": run_id}

            arg_error = _validate_tool_arguments(event.arguments)
            if arg_error is not None:
                logger.warning(
                    "Lead run %d rejected malformed tool call %s: %s",
                    run_id,
                    event.call_id,
                    arg_error,
                )
                try:
                    await append_event(
                        db,
                        run_id,
                        conversation_id,
                        "tool_error",
                        {
                            "call_id": event.call_id,
                            "message": arg_error[:200],
                        },
                    )
                    await db.commit()
                except Exception as event_exc:
                    logger.warning(
                        "Lead run %d failed to record tool_error event: %s",
                        run_id,
                        _sanitize_error(event_exc),
                    )
                    await _safe_rollback(db)
                continue

            try:
                result = await create_and_enqueue(
                    db,
                    created_by=user_id,
                    **event.arguments,
                )
                if (
                    not isinstance(result, dict)
                    or "id" not in result
                    or "task_id" not in result
                ):
                    raise ValueError(
                        "Experiment enqueue returned a malformed response payload"
                    )
                await append_event(
                    db,
                    run_id,
                    conversation_id,
                    "experiment_created",
                    {
                        "experiment_id": result["id"],
                        "task_id": result["task_id"],
                    },
                )
                await db.commit()
            except Exception as exc:
                sanitized_tool_err = _sanitize_error(exc, max_len=200)
                logger.warning(
                    "Lead run %d tool call %s failed: %s",
                    run_id,
                    event.call_id,
                    sanitized_tool_err,
                )
                await _safe_rollback(db)
                try:
                    await append_event(
                        db,
                        run_id,
                        conversation_id,
                        "tool_error",
                        {
                            "call_id": event.call_id,
                            "message": sanitized_tool_err,
                        },
                    )
                    await db.commit()
                except Exception as event_exc:
                    logger.warning(
                        "Lead run %d failed to record tool_error event: %s",
                        run_id,
                        _sanitize_error(event_exc),
                    )
                    await _safe_rollback(db)

        if await cancel_requested(db, run):
            await finish_cancelled_run(db, run)
            return {"status": AgentRunState.CANCELLED, "run_id": run_id}

        # Mark completed — locked so a concurrent cancel cannot interleave.
        await db.refresh(run, with_for_update=True)
        if run.status == AgentRunState.RUNNING:
            if run.cancellation_requested_at is not None:
                await finish_cancelled_run(db, run)
                return {"status": AgentRunState.CANCELLED, "run_id": run_id}
            assert_run_transition(AgentRunState.RUNNING, AgentRunState.COMPLETED)
            run.status = AgentRunState.COMPLETED
            run.finished_at = datetime.now(UTC)
            await settle_conversation(db, run)
        await db.commit()

        return {"status": "completed", "run_id": run_id}

    except Exception as exc:
        sanitized = _sanitize_error(exc, max_len=200)
        logger.error("Lead run %d failed: %s", run_id, sanitized)
        await _mark_run_failed(
            db,
            run_id,
            user_id,
            workspace_id,
            _sanitize_error(exc, max_len=500),
        )
        return {"status": "failed", "run_id": run_id, "error": sanitized}
