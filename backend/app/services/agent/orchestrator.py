"""Lead agent orchestrator — state machine for approved-plan execution.

Coordinates the gateway, tool registry, and experiment command service.
"""

from __future__ import annotations

import copy
import logging
import time
from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AgentRunState
from app.repositories.agent_repository import append_event, get_run
from app.services.agent.contracts import (
    GatewayError,
    GatewayRequest,
    ToolCallProposed,
)
from app.services.agent.gateway import AgentModelGateway
from app.services.agent.tool_registry import (
    get_tool_definition,
    is_tool_allowed,
    validate_tool_arguments,
)
from app.services.agent.tools.study_archive import (
    STUDY_ARCHIVE_TOOLS,
    execute_study_archive_tool,
)

logger = logging.getLogger(__name__)

_ORCHESTRATOR_ERRORS: Final[tuple[type[Exception], ...]] = (
    SQLAlchemyError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    OSError,
    TimeoutError,
)
_TOOL_EXECUTION_ERRORS: Final[tuple[type[Exception], ...]] = (
    SQLAlchemyError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    LookupError,
    OSError,
    TimeoutError,
)
_RESERVED_TOOL_KWARGS: Final[frozenset[str]] = frozenset(
    {"db", "created_by", "workspace_id"}
)


def _require_positive_id(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _parse_positive_int_arg(raw_value: object, field_name: str) -> int:
    if isinstance(raw_value, bool):
        raise ValueError(f"{field_name} must be a positive integer")
    if isinstance(raw_value, int):
        parsed = raw_value
    elif isinstance(raw_value, str) and raw_value.strip().isdigit():
        parsed = int(raw_value.strip())
    else:
        raise ValueError(f"{field_name} must be a positive integer")
    if parsed <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return parsed


def _enum_or_str(value: object) -> str | None:
    if value is None:
        return None
    raw = getattr(value, "value", value)
    return str(raw)


async def _safe_append_event(
    db: AsyncSession,
    run_id: int,
    conversation_id: int,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    try:
        await append_event(db, run_id, conversation_id, event_type, payload)
    except SQLAlchemyError:
        logger.exception(
            "Failed to record %s audit event for run %d", event_type, run_id
        )


async def execute_lead_run(
    db: AsyncSession,
    run_id: int,
    conversation_id: int,
    gateway: AgentModelGateway,
    plan_payload: Mapping[str, Any],
    *,
    user_id: int,
    workspace_id: int,
) -> None:
    """Execute a lead run from an approved plan.

    This is called by the Celery task. It processes gateway events,
    handles tool proposals, and updates run status.
    """
    _require_positive_id(run_id, "run_id")
    _require_positive_id(conversation_id, "conversation_id")
    _require_positive_id(user_id, "user_id")
    _require_positive_id(workspace_id, "workspace_id")
    if not isinstance(plan_payload, Mapping):
        raise TypeError("plan_payload must be a mapping")

    safe_payload = copy.deepcopy(dict(plan_payload))
    run = await get_run(db, run_id, user_id, workspace_id)
    if run is None or run.status != AgentRunState.RUNNING:
        return

    # Build the initial messages from plan payload
    messages = [
        {"role": "system", "content": "You are a DigiRES experiment lead agent."},
        {
            "role": "user",
            "content": (
                f"Execute the approved plan: {safe_payload.get('objective', '')}. "
                f"Service: {safe_payload.get('service', 'unknown')}. "
                f"Algorithms: {safe_payload.get('algorithm_ids', [])}. "
                f"KPIs: {safe_payload.get('kpi_ids', [])}."
            ),
        },
    ]

    try:
        request = GatewayRequest(
            profile="lead",
            messages=messages,
            idempotency_key=f"lead-run-{run_id}",
        )
        events = await gateway.stream(request)

        for event in events:
            if isinstance(event, GatewayError):
                await _safe_append_event(
                    db,
                    run_id,
                    conversation_id,
                    "error",
                    {
                        "message": "Model gateway error",
                        "error_code": event.code or "gateway_error",
                    },
                )
                continue
            if isinstance(event, ToolCallProposed):
                if is_tool_allowed(event.name, "lead"):
                    await _execute_tool(
                        db,
                        event,
                        run_id,
                        conversation_id,
                        user_id=user_id,
                        workspace_id=workspace_id,
                    )
                else:
                    await append_event(
                        db,
                        run_id,
                        conversation_id,
                        "tool_rejected",
                        {"call_id": event.call_id, "name": event.name},
                    )
    except _ORCHESTRATOR_ERRORS as exc:
        logger.exception("Lead run %d failed", run_id)
        await _safe_append_event(
            db,
            run_id,
            conversation_id,
            "error",
            {"message": "Run failed", "error_code": type(exc).__name__},
        )


async def _emit_tool_exec(
    db: AsyncSession,
    run_id: int,
    conversation_id: int,
    tool_call: ToolCallProposed,
    started: float,
    *,
    result: dict[str, Any] | None = None,
    exc: Exception | None = None,
) -> None:
    """Record one real tool call: arguments, JSON result or a user-safe error, measured duration.

    Raw exception text is logged server-side only; events carry the class name.
    """
    safe_args: dict[str, Any] = (
        copy.deepcopy(dict(tool_call.arguments))
        if isinstance(tool_call.arguments, Mapping)
        else {}
    )
    payload: dict[str, Any] = {
        "call_id": tool_call.call_id,
        "tool": tool_call.name,
        "arguments": safe_args,
        "success": exc is None,
        "duration_s": round(max(0.0, time.monotonic() - started), 3),
    }
    if exc is None:
        payload["result"] = copy.deepcopy(result) if result is not None else {}
    else:
        logger.error("Tool %s failed in run %d", tool_call.name, run_id, exc_info=exc)
        payload["error"] = "Tool execution failed"
        payload["error_code"] = type(exc).__name__
    await _safe_append_event(db, run_id, conversation_id, "tool_exec", payload)
    if exc is not None:
        await _safe_append_event(
            db,
            run_id,
            conversation_id,
            "tool_error",
            {
                "call_id": tool_call.call_id,
                "message": "Tool execution failed",
                "error_code": type(exc).__name__,
            },
        )


async def _execute_tool(
    db: AsyncSession,
    tool_call: ToolCallProposed,
    run_id: int,
    conversation_id: int,
    *,
    user_id: int,
    workspace_id: int,
) -> None:
    """Execute an approved tool call."""
    _require_positive_id(run_id, "run_id")
    _require_positive_id(conversation_id, "conversation_id")
    _require_positive_id(user_id, "user_id")
    _require_positive_id(workspace_id, "workspace_id")

    tool_def = get_tool_definition(tool_call.name)
    if tool_def is None:
        await _safe_append_event(
            db,
            run_id,
            conversation_id,
            "tool_error",
            {"call_id": tool_call.call_id, "message": "Unknown tool"},
        )
        return

    started = time.monotonic()
    if not isinstance(tool_call.arguments, Mapping):
        await _emit_tool_exec(
            db,
            run_id,
            conversation_id,
            tool_call,
            started,
            exc=TypeError("Tool arguments must be a mapping"),
        )
        return

    if tool_call.name == "run_experiment":
        from app.services import experiment_command_service

        try:
            reserved_present = _RESERVED_TOOL_KWARGS.intersection(
                tool_call.arguments.keys()
            )
            if reserved_present:
                raise ValueError(
                    f"Reserved tool argument(s) not allowed: {sorted(reserved_present)}"
                )
            call_kwargs = copy.deepcopy(dict(tool_call.arguments))
            created = await experiment_command_service.create_and_enqueue(
                db,
                created_by=user_id,
                workspace_id=workspace_id,
                **call_kwargs,
            )
            if not isinstance(created, Mapping):
                raise RuntimeError("Experiment service returned invalid payload")
        except _TOOL_EXECUTION_ERRORS as exc:
            await _emit_tool_exec(
                db, run_id, conversation_id, tool_call, started, exc=exc
            )
            return

        exp_id = created.get("id")
        task_id = created.get("task_id")
        exp_status = created.get("status")
        await _emit_tool_exec(
            db,
            run_id,
            conversation_id,
            tool_call,
            started,
            result={
                "id": exp_id,
                "task_id": task_id,
                "status": exp_status,
            },
        )
        await _safe_append_event(
            db,
            run_id,
            conversation_id,
            "experiment_created",
            {"experiment_id": exp_id, "task_id": task_id},
        )
    elif tool_call.name == "get_explanation_artifact":
        from app.repositories import explanation_artifact_repository

        try:
            artifact_id = _parse_positive_int_arg(
                tool_call.arguments.get("artifact_id"), "artifact_id"
            )
            artifact = await explanation_artifact_repository.get_artifact(
                db, artifact_id, user_id
            )
            if (
                artifact is not None
                and artifact.workspace_id is not None
                and artifact.workspace_id != workspace_id
            ):
                artifact = None
        except _TOOL_EXECUTION_ERRORS as exc:
            await _emit_tool_exec(
                db, run_id, conversation_id, tool_call, started, exc=exc
            )
            return
        await _emit_tool_exec(
            db,
            run_id,
            conversation_id,
            tool_call,
            started,
            result={
                "artifact_id": artifact_id,
                "found": artifact is not None,
                "status": _enum_or_str(artifact.status) if artifact else None,
            },
        )
    elif tool_call.name in STUDY_ARCHIVE_TOOLS:
        try:
            validated_args = validate_tool_arguments(
                tool_call.name, tool_call.arguments
            )
            archive_result = await execute_study_archive_tool(
                db,
                tool_name=tool_call.name,
                user_id=user_id,
                workspace_id=workspace_id,
                arguments=validated_args,
            )
        except _TOOL_EXECUTION_ERRORS as exc:
            await _emit_tool_exec(
                db, run_id, conversation_id, tool_call, started, exc=exc
            )
            return
        await _emit_tool_exec(
            db,
            run_id,
            conversation_id,
            tool_call,
            started,
            result=archive_result,
        )
    else:
        await _emit_tool_exec(
            db,
            run_id,
            conversation_id,
            tool_call,
            started,
            exc=NotImplementedError(f"Unsupported tool executor: {tool_call.name}"),
        )
