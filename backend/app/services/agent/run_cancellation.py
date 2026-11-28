"""Agent run cancellation.

The API requests cancellation; the worker honours it at its next checkpoint.
A queued run is revoked at the broker and cancelled immediately. A running run
only gets ``cancellation_requested_at``; the lead task checks it before every
tool call / child experiment enqueue and before completing, then moves the run
to CANCELLED. Terminal runs are returned unchanged.

Child experiments the run enqueued (its ``experiment_created`` events) that are
still QUEUED are revoked and CANCELLED. Children already RUNNING finish; they
are counted (``count_running_children``) so the UI can say so.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import (
    AgentConversation,
    AgentEvent,
    AgentPlan,
    AgentRun,
    SpecialistTask,
)
from app.models.enums import (
    AgentConversationState,
    AgentRunState,
    ExperimentStatus,
    SpecialistTaskState,
)
from app.models.experiment import Experiment
from app.repositories.experiment_repository import validate_status_transition
from app.services.agent.state import (
    CONVERSATION_STATE_FOR_RUN,
    assert_run_transition,
    assert_specialist_transition,
)
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

TERMINAL_RUN_STATES = frozenset(
    {AgentRunState.COMPLETED, AgentRunState.FAILED, AgentRunState.CANCELLED}
)
_ACTIVE_SPECIALIST_STATES = (
    SpecialistTaskState.PENDING,
    SpecialistTaskState.RUNNING,
    SpecialistTaskState.RETRYING,
)


async def request_run_cancellation(db: AsyncSession, run: AgentRun) -> AgentRun:
    """Cancel a queued run or flag a running one. Idempotent; commits.

    The row is re-read under a lock so a concurrent worker transition
    (start or completion) is never overwritten.
    """
    await db.refresh(run, with_for_update=True)
    status = AgentRunState(run.status)
    if status in TERMINAL_RUN_STATES:
        # Also heals a conversation left RUNNING by an earlier ended run.
        await settle_conversation(db, run)
        await db.commit()
        return run

    now = datetime.now(UTC)
    if status == AgentRunState.QUEUED:
        assert_run_transition(status, AgentRunState.CANCELLED)
        if run.celery_task_id:
            try:
                celery_app.control.revoke(run.celery_task_id)
            except Exception as exc:
                # The worker still sees CANCELLED and exits without running.
                logger.warning("Could not revoke agent run %d: %s", run.id, exc)
        run.cancellation_requested_at = run.cancellation_requested_at or now
        run.status = AgentRunState.CANCELLED
        run.finished_at = now
        await cancel_active_specialists(db, run.id, now)
    elif run.cancellation_requested_at is None:
        run.cancellation_requested_at = now
    await cancel_queued_children(db, run.id)
    await settle_conversation(db, run)
    await db.commit()
    return run


async def cancel_requested(db: AsyncSession, run: AgentRun) -> bool:
    """Re-read the run and report whether the worker must stop now."""
    await db.refresh(run)
    return run.cancellation_requested_at is not None or (
        run.status == AgentRunState.CANCELLED
    )


async def finish_cancelled_run(db: AsyncSession, run: AgentRun) -> None:
    """Worker side: move a running run with a pending request to CANCELLED."""
    await db.refresh(run, with_for_update=True)
    status = AgentRunState(run.status)
    if status in TERMINAL_RUN_STATES:
        await settle_conversation(db, run)
        await db.commit()
        return
    assert_run_transition(status, AgentRunState.CANCELLED)
    now = datetime.now(UTC)
    run.status = AgentRunState.CANCELLED
    run.finished_at = now
    await cancel_active_specialists(db, run.id, now)
    await cancel_queued_children(db, run.id)
    await settle_conversation(db, run)
    await db.commit()


async def settle_conversation(
    db: AsyncSession, run: AgentRun
) -> AgentConversation | None:
    """Move the run's RUNNING conversation to the state matching its ended run.

    Single place used by completion, failure and cancellation. No-op while the
    run is not terminal, when the conversation is not RUNNING, or when another
    run of the conversation is still active. The caller commits.
    """
    target = CONVERSATION_STATE_FOR_RUN.get(AgentRunState(run.status))
    if target is None:
        return None
    conv = (
        await db.execute(
            select(AgentConversation)
            .join(AgentPlan, AgentPlan.conversation_id == AgentConversation.id)
            .where(AgentPlan.id == run.plan_id)
            .with_for_update(of=AgentConversation)
        )
    ).scalar_one_or_none()
    if conv is None or conv.state != AgentConversationState.RUNNING:
        return conv
    other_active = (
        await db.execute(
            select(func.count())
            .select_from(AgentRun)
            .join(AgentPlan, AgentPlan.id == AgentRun.plan_id)
            .where(
                AgentPlan.conversation_id == conv.id,
                AgentRun.id != run.id,
                AgentRun.status.in_((AgentRunState.QUEUED, AgentRunState.RUNNING)),
            )
        )
    ).scalar_one()
    if not other_active:
        conv.state = target
    return conv


async def cancel_active_specialists(
    db: AsyncSession, run_id: int, now: datetime
) -> None:
    """Cascade cancellation to the run's unfinished specialist tasks."""
    result = await db.execute(
        select(SpecialistTask).where(
            SpecialistTask.run_id == run_id,
            SpecialistTask.status.in_(_ACTIVE_SPECIALIST_STATES),
        )
    )
    for task in result.scalars():
        assert_specialist_transition(
            SpecialistTaskState(task.status), SpecialistTaskState.CANCELLED
        )
        task.status = SpecialistTaskState.CANCELLED
        task.finished_at = now


async def _child_experiment_ids(db: AsyncSession, run_id: int) -> list[int]:
    """Experiments the lead task enqueued (its ``experiment_created`` events)."""
    result = await db.execute(
        select(AgentEvent.payload).where(
            AgentEvent.run_id == run_id,
            AgentEvent.event_type == "experiment_created",
        )
    )
    return [int(p["experiment_id"]) for p in result.scalars() if "experiment_id" in p]


async def cancel_child_experiments(db: AsyncSession, run_id: int) -> None:
    """Revoke queued children and mark running children CANCELLED.

    Queued children are revoked at the broker and marked CANCELLED with
    completed_at set to now. Running children get status CANCELLED too, so
    they stop cooperatively at their next checkpoint without overwriting.
    """
    ids = await _child_experiment_ids(db, run_id)
    if not ids:
        return
    result = await db.execute(
        select(Experiment)
        .where(
            Experiment.id.in_(ids),
            Experiment.status.in_((ExperimentStatus.QUEUED, ExperimentStatus.RUNNING)),
        )
        .with_for_update()
    )
    now = datetime.now(UTC)
    for exp in result.scalars():
        validate_status_transition(exp.status, ExperimentStatus.CANCELLED)
        if exp.status == ExperimentStatus.QUEUED:
            if exp.task_id:
                try:
                    celery_app.control.revoke(exp.task_id)
                except Exception as exc:
                    logger.warning("Could not revoke experiment %d: %s", exp.id, exc)
            exp.status = ExperimentStatus.CANCELLED
            exp.completed_at = now
        elif exp.status == ExperimentStatus.RUNNING:
            exp.status = ExperimentStatus.CANCELLED


cancel_queued_children = cancel_child_experiments


async def count_running_children(db: AsyncSession, run_id: int) -> int:
    """Child experiments still finishing their current step after cancel."""
    ids = await _child_experiment_ids(db, run_id)
    if not ids:
        return 0
    result = await db.execute(
        select(func.count())
        .select_from(Experiment)
        .where(
            Experiment.id.in_(ids),
            or_(
                Experiment.status == ExperimentStatus.RUNNING,
                (Experiment.status == ExperimentStatus.CANCELLED)
                & (Experiment.completed_at.is_(None)),
            ),
        )
    )
    return int(result.scalar_one())
