"""Durable agent lead and specialist Celery tasks."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from celery import shared_task  # type: ignore[import-untyped]
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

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

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.agent_task.run_lead_agent")  # type: ignore[untyped-decorator]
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
    import asyncio

    async def _execute() -> dict[str, Any]:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from app.services.agent.providers import create_configured_adapter

        async_engine = create_async_engine(settings.DATABASE_URL)
        AsyncSessionLocal = async_sessionmaker(async_engine, expire_on_commit=False)

        try:
            async with AsyncSessionLocal() as db:
                adapter = create_configured_adapter()
                return await execute_lead_run(
                    db,
                    AgentModelGateway(adapter=adapter),
                    run_id,
                    conversation_id,
                    plan_payload,
                    user_id,
                    workspace_id,
                )
        finally:
            await async_engine.dispose()

    return asyncio.run(_execute())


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

    run = await get_run(db, run_id, user_id, workspace_id)
    if run is None:
        return {"error": "Run not found"}
    # Locked re-read so a concurrent cancel cannot be overwritten by the start.
    await db.refresh(run, with_for_update=True)
    if run.status != AgentRunState.QUEUED:
        # Cancelled while queued (revoke raced the worker) or already handled.
        status = run.status
        await db.rollback()
        return {"status": status, "run_id": run_id}
    if run.cancellation_requested_at is not None:
        await finish_cancelled_run(db, run)
        return {"status": AgentRunState.CANCELLED, "run_id": run_id}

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

    try:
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
            try:
                result = await create_and_enqueue(
                    db,
                    created_by=user_id,
                    **event.arguments,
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
            except Exception as exc:
                await append_event(
                    db,
                    run_id,
                    conversation_id,
                    "tool_error",
                    {
                        "call_id": event.call_id,
                        "message": str(exc)[:200],
                    },
                )

        if await cancel_requested(db, run):
            await finish_cancelled_run(db, run)
            return {"status": AgentRunState.CANCELLED, "run_id": run_id}

        # Mark completed — locked so a concurrent cancel cannot interleave.
        await db.refresh(run, with_for_update=True)
        if run.status == AgentRunState.RUNNING:
            if run.cancellation_requested_at is not None:
                await finish_cancelled_run(db, run)
                return {"status": AgentRunState.CANCELLED, "run_id": run_id}
            run.status = AgentRunState.COMPLETED
            run.finished_at = datetime.now(UTC)
            await settle_conversation(db, run)
        await db.commit()

        return {"status": "completed", "run_id": run_id}

    except Exception as exc:
        logger.error("Lead run %d failed: %s", run_id, exc)
        await db.rollback()
        failed = await get_run(db, run_id, user_id, workspace_id)
        if failed and failed.status == AgentRunState.RUNNING:
            failed.status = AgentRunState.FAILED
            failed.error_summary = str(exc)[:500]
            failed.finished_at = datetime.now(UTC)
            await settle_conversation(db, failed)
            await db.commit()
        return {"status": "failed", "error": str(exc)[:200]}
