"""Simulation endpoints for DigiRES EMS.

Routes
------
POST   /strategies/{strategy_id}/simulations    201  create + enqueue
GET    /strategies/{strategy_id}/simulations    200  list for strategy
GET    /simulations/{simulation_id}             200  full record
GET    /simulations/{simulation_id}/status      200  lightweight poll
GET    /simulations/{simulation_id}/detail      200  full + dispatch + forecast
POST   /simulations/{simulation_id}/rerun       200  reset + re-enqueue
DELETE /simulations/{simulation_id}             204  hard delete

Ownership is enforced by walking the FK chain:
  Simulation.strategy_id → Strategy.scenario_id → Scenario.environment_id
  → Environment.user_id
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.enums import SimulationStatus
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.repositories.simulation import (
    create_simulation,
    delete_simulation,
    get_simulation,
    get_simulations_by_strategy,
    update_simulation_status,
)
from app.repositories.strategy import get_strategy
from app.schemas.simulation import (
    SimulationCreate,
    SimulationDetail,
    SimulationResponse,
    SimulationStatusResponse,
)
from app.tasks.simulation_task import run_simulation_task

logger = logging.getLogger(__name__)

router = APIRouter(tags=["simulations"])


# -------------------------------------------------------------------------
# Ownership helpers
# -------------------------------------------------------------------------


async def _resolve_strategy_owner(
    db: AsyncSession,
    strategy: Strategy,
) -> Environment:
    """Return the Environment that owns *strategy*, through scenario."""
    scenario_result = await db.execute(
        select(Scenario).where(Scenario.id == strategy.scenario_id)
    )
    scenario = scenario_result.scalar_one_or_none()
    if scenario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scenario not found",
        )
    environment_result = await db.execute(
        select(Environment).where(Environment.id == scenario.environment_id)
    )
    environment = environment_result.scalar_one_or_none()
    if environment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Environment not found",
        )
    return environment


async def _get_strategy_or_404(
    db: AsyncSession,
    strategy_id: int,
    user_id: int,
) -> Strategy:
    """Load *strategy_id* and verify it belongs to *user_id*."""
    strategy = await get_strategy(db, strategy_id)
    if strategy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Strategy not found",
        )
    project = await _resolve_strategy_owner(db, strategy)
    if project.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Strategy not found",
        )
    return strategy


async def _get_simulation_or_404(
    db: AsyncSession,
    simulation_id: int,
    user_id: int,
) -> Simulation:
    """Load *simulation_id* and verify ownership via strategy → project."""
    sim = await get_simulation(db, simulation_id)
    if sim is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation not found",
        )
    strategy = await get_strategy(db, sim.strategy_id)
    if strategy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation not found",
        )
    project = await _resolve_strategy_owner(db, strategy)
    if project.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation not found",
        )
    return sim


# -------------------------------------------------------------------------
# Routes
# -------------------------------------------------------------------------


@router.post(
    "/strategies/{strategy_id}/simulations",
    response_model=SimulationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_simulation_endpoint(
    strategy_id: int,
    payload: SimulationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationResponse:
    """Create Simulation row (status=PENDING) and enqueue Celery task."""
    await _get_strategy_or_404(db, strategy_id, current_user.id)

    sim = await create_simulation(db, strategy_id=strategy_id, data=payload)

    # Fire-and-forget — do NOT await
    run_simulation_task.delay(sim.id)

    logger.info(
        "Simulation %d created and enqueued for strategy %d (user %d)",
        sim.id,
        strategy_id,
        current_user.id,
    )
    return SimulationResponse.model_validate(sim)


@router.get(
    "/strategies/{strategy_id}/simulations",
    response_model=list[SimulationResponse],
)
async def list_simulations(
    strategy_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[SimulationResponse]:
    """Return all simulations belonging to *strategy_id*."""
    await _get_strategy_or_404(db, strategy_id, current_user.id)
    simulations = await get_simulations_by_strategy(db, strategy_id)
    return [SimulationResponse.model_validate(s) for s in simulations]


@router.get(
    "/simulations/{simulation_id}",
    response_model=SimulationResponse,
)
async def get_simulation_endpoint(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationResponse:
    """Return full simulation record (without heavy dispatch/forecast_data)."""
    sim = await _get_simulation_or_404(db, simulation_id, current_user.id)
    return SimulationResponse.model_validate(sim)


@router.get(
    "/simulations/{simulation_id}/status",
    response_model=SimulationStatusResponse,
)
async def get_simulation_status(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationStatusResponse:
    """Lightweight status-poll: id, status, solve_time_s, error_message."""
    sim = await _get_simulation_or_404(db, simulation_id, current_user.id)
    return SimulationStatusResponse(
        id=sim.id,
        status=sim.status,
        solve_time_s=sim.solve_time_s,
        error_message=sim.error_message,
    )


@router.get(
    "/simulations/{simulation_id}/detail",
    response_model=SimulationDetail,
)
async def get_simulation_detail(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationDetail:
    """Return full simulation record *including* dispatch and forecast_data."""
    sim = await _get_simulation_or_404(db, simulation_id, current_user.id)
    return SimulationDetail.model_validate(sim)


@router.post(
    "/simulations/{simulation_id}/rerun",
    response_model=SimulationResponse,
)
async def rerun_simulation(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationResponse:
    """Reset an existing simulation to PENDING and re-enqueue the Celery task."""
    sim = await _get_simulation_or_404(db, simulation_id, current_user.id)

    # Clear previous run artefacts
    sim.error_message = None
    sim.started_at = None
    sim.completed_at = None
    sim.dispatch = None
    sim.kpis = None
    sim.forecast_data = None
    sim.solve_time_s = None
    sim.algorithm_used = None

    # Persist reset state, then transition to PENDING via the shared helper
    # (update_simulation_status handles the DB commit + refresh)
    sim = await update_simulation_status(db, sim, SimulationStatus.PENDING)

    # Fire-and-forget re-enqueue
    run_simulation_task.delay(sim.id)

    logger.info(
        "Simulation %d re-run enqueued (user %d)",
        sim.id,
        current_user.id,
    )

    return SimulationResponse.model_validate(sim)


# ---------------------------------------------------------------------------
# SSE progress stream
# ---------------------------------------------------------------------------

_TERMINAL_SIM_STATUSES = frozenset(
    {SimulationStatus.COMPLETED, SimulationStatus.FAILED}
)
_SSE_POLL_SECONDS = 1.5
_SSE_MAX_TICKS = 7200  # 3h ceiling at 1.5s/tick
_SSE_HEARTBEAT_INTERVAL = 20  # keep-alive every ~30s (20 * 1.5s)


async def _simulation_sse_generator(
    db: AsyncSession,
    simulation_id: int,
    user_id: int,
) -> AsyncGenerator[str, None]:
    """Yield SSE events until the simulation reaches a terminal status."""
    last_progress: int | None = None
    last_heartbeat = 0
    ticks = 0

    while ticks < _SSE_MAX_TICKS:
        sim = await get_simulation(db, simulation_id)
        if sim is None:
            yield 'event: error\ndata: {"detail": "not found"}\n\n'
            return

        # Verify ownership
        strategy = await get_strategy(db, sim.strategy_id)
        if strategy is None:
            yield 'event: error\ndata: {"detail": "strategy not found"}\n\n'
            return

        scenario_result = await db.execute(
            select(Scenario).where(Scenario.id == strategy.scenario_id)
        )
        scenario = scenario_result.scalar_one_or_none()
        if scenario is None:
            yield 'event: error\ndata: {"detail": "scenario not found"}\n\n'
            return

        env_result = await db.execute(
            select(Environment).where(Environment.id == scenario.environment_id)
        )
        environment = env_result.scalar_one_or_none()
        if environment is None or environment.user_id != user_id:
            yield 'event: error\ndata: {"detail": "forbidden"}\n\n'
            return

        current_status = (
            sim.status.value
            if isinstance(sim.status, SimulationStatus)
            else str(sim.status)
        )
        current_progress = sim.progress_pct

        # Only emit when something changed (reduces noise)
        if current_progress != last_progress or ticks == 0:
            payload = json.dumps(
                {
                    "status": current_status,
                    "progress_pct": current_progress,
                    "algorithm_used": sim.algorithm_used,
                },
                default=str,
            )
            yield f"data: {payload}\n\n"
            last_progress = current_progress
            last_heartbeat = ticks

        if sim.status in _TERMINAL_SIM_STATUSES:
            final = json.dumps({"status": current_status, "done": True})
            yield f"event: done\ndata: {final}\n\n"
            return

        # Heartbeat keep-alive every 30 seconds to prevent timeout
        if ticks - last_heartbeat >= _SSE_HEARTBEAT_INTERVAL:
            yield ": keep-alive\n\n"
            last_heartbeat = ticks

        await asyncio.sleep(_SSE_POLL_SECONDS)
        ticks += 1

    yield 'event: timeout\ndata: {"detail": "stream timed out"}\n\n'


@router.get("/simulations/{simulation_id}/stream")
async def stream_simulation_progress(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Server-Sent Events stream for live simulation progress.

    Emits ``data`` events with ``{status, progress_pct, algorithm_used}`` until the
    simulation reaches a terminal status, then emits a ``done`` event.
    The client should do a final ``GET /simulations/{id}`` after receiving
    ``done`` to load the complete results.

    Note: Set ``X-Accel-Buffering: no`` in Nginx/proxy config to prevent
    response buffering.
    """
    # Quick ownership check before starting the stream.
    sim = await get_simulation(db, simulation_id)
    if sim is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Simulation not found"
        )
    strategy = await get_strategy(db, sim.strategy_id)
    if strategy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Strategy not found"
        )
    scenario_result = await db.execute(
        select(Scenario).where(Scenario.id == strategy.scenario_id)
    )
    scenario = scenario_result.scalar_one_or_none()
    if scenario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found"
        )
    env_result = await db.execute(
        select(Environment).where(Environment.id == scenario.environment_id)
    )
    environment = env_result.scalar_one_or_none()
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    return StreamingResponse(
        _simulation_sse_generator(db, simulation_id, current_user.id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.delete(
    "/simulations/{simulation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_simulation_endpoint(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Hard-delete a simulation row."""
    sim = await _get_simulation_or_404(db, simulation_id, current_user.id)
    await delete_simulation(db, sim)
    logger.info(
        "Simulation %d deleted (user %d)",
        simulation_id,
        current_user.id,
    )
