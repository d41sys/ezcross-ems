"""Lead agent orchestrator — state machine for approved-plan execution.

Coordinates the gateway, tool registry, and experiment command service.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AgentRunState
from app.repositories.agent_repository import append_event
from app.services.agent.contracts import ToolCallProposed
from app.services.agent.gateway import AgentModelGateway
from app.services.agent.tool_registry import get_tool_definition, is_tool_allowed

logger = logging.getLogger(__name__)


async def execute_lead_run(
    db: AsyncSession,
    run_id: int,
    conversation_id: int,
    gateway: AgentModelGateway,
    plan_payload: dict[str, Any],
    *,
    user_id: int,
    workspace_id: int,
) -> None:
    """Execute a lead run from an approved plan.

    This is called by the Celery task. It processes gateway events,
    handles tool proposals, and updates run status.
    """
    from app.repositories.agent_repository import get_run

    run = await get_run(db, run_id, user_id, workspace_id)
    if run is None or run.status != AgentRunState.RUNNING:
        return

    # Build the initial messages from plan payload
    messages = [
        {"role": "system", "content": "You are a DigiRES experiment lead agent."},
        {
            "role": "user",
            "content": (
                f"Execute the approved plan: {plan_payload.get('objective', '')}. "
                f"Service: {plan_payload.get('service', 'unknown')}. "
                f"Algorithms: {plan_payload.get('algorithm_ids', [])}. "
                f"KPIs: {plan_payload.get('kpi_ids', [])}."
            ),
        },
    ]

    try:
        from app.services.agent.contracts import GatewayRequest

        request = GatewayRequest(
            profile="lead",
            messages=messages,
            idempotency_key=f"lead-run-{run_id}",
        )
        events = await gateway.stream(request)

        for event in events:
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
    except Exception as exc:
        logger.exception("Lead run %d failed", run_id)
        await append_event(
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
    payload: dict[str, Any] = {
        "call_id": tool_call.call_id,
        "tool": tool_call.name,
        "arguments": tool_call.arguments,
        "success": exc is None,
        "duration_s": round(time.monotonic() - started, 3),
    }
    if exc is None:
        payload["result"] = result or {}
    else:
        logger.error("Tool %s failed in run %d", tool_call.name, run_id, exc_info=exc)
        payload["error"] = "Tool execution failed"
        payload["error_code"] = type(exc).__name__
    await append_event(db, run_id, conversation_id, "tool_exec", payload)
    if exc is not None:
        await append_event(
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
    tool_def = get_tool_definition(tool_call.name)
    if tool_def is None:
        await append_event(
            db,
            run_id,
            conversation_id,
            "tool_error",
            {"call_id": tool_call.call_id, "message": "Unknown tool"},
        )
        return

    started = time.monotonic()
    if tool_call.name == "run_experiment":
        from app.services.experiment_command_service import create_and_enqueue

        try:
            created = await create_and_enqueue(
                db,
                created_by=user_id,
                **tool_call.arguments,
            )
        except Exception as exc:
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
                "id": created.get("id"),
                "task_id": created.get("task_id"),
                "status": created.get("status"),
            },
        )
        await append_event(
            db,
            run_id,
            conversation_id,
            "experiment_created",
            {"experiment_id": created["id"], "task_id": created["task_id"]},
        )
    elif tool_call.name == "get_explanation_artifact":
        from app.repositories import explanation_artifact_repository

        try:
            artifact_id = int(tool_call.arguments["artifact_id"])
            artifact = await explanation_artifact_repository.get_artifact(
                db, artifact_id, user_id
            )
        except Exception as exc:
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
                "status": artifact.status if artifact else None,
            },
        )
