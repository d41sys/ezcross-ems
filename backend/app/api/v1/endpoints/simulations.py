"""Simulation endpoints for DigiRES EMS.

Routes
------
POST   /environments/{environment_id}/simulations  201  create for a building + enqueue
GET    /environments/{environment_id}/simulations  200  list for environment
POST   /strategies/{strategy_id}/simulations    201  create + enqueue
GET    /strategies/{strategy_id}/simulations    200  list for strategy
GET    /simulations/{simulation_id}             200  full record
GET    /simulations/{simulation_id}/status      200  lightweight poll
GET    /simulations/{simulation_id}/detail      200  full + dispatch + forecast
POST   /simulations/{simulation_id}/rerun       200  reset + re-enqueue
GET    /simulations/{simulation_id}/stream      200  SSE progress stream
DELETE /simulations/{simulation_id}             204  hard delete

Ownership is enforced in :class:`SimulationEndpointService` by walking the FK chain:
  Simulation.strategy_id -> Strategy.scenario_id -> Scenario.environment_id
  -> Environment.user_id
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.simulation import (
    EnvironmentSimulationCreate,
    EnvironmentSimulationResponse,
    SimulationCreate,
    SimulationDetail,
    SimulationResponse,
    SimulationStatusResponse,
)
from app.services.simulation_endpoint_service import (
    SimulationEndpointService,
    get_simulation_endpoint_service,
)

router = APIRouter(tags=["simulations"])


@router.post(
    "/environments/{environment_id}/simulations",
    response_model=SimulationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_environment_simulation(
    environment_id: int,
    payload: EnvironmentSimulationCreate,
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> SimulationResponse:
    """Create a rule-based simulation of a building or a community and enqueue it."""
    sim = await service.create_environment_simulation(
        environment_id, current_user.id, payload
    )
    return SimulationResponse.model_validate(sim)


@router.get(
    "/environments/{environment_id}/simulations",
    response_model=list[EnvironmentSimulationResponse],
)
async def list_environment_simulations(
    environment_id: int,
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> list[EnvironmentSimulationResponse]:
    """Return the simulations of an environment, newest first, without hourly series."""
    return await service.list_environment_simulations(environment_id, current_user.id)


@router.post(
    "/strategies/{strategy_id}/simulations",
    response_model=SimulationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_simulation_endpoint(
    strategy_id: int,
    payload: SimulationCreate,
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> SimulationResponse:
    """Create Simulation row (status=PENDING) and enqueue Celery task."""
    sim = await service.create_simulation(strategy_id, current_user.id, payload)
    return SimulationResponse.model_validate(sim)


@router.get(
    "/strategies/{strategy_id}/simulations",
    response_model=list[SimulationResponse],
)
async def list_simulations(
    strategy_id: int,
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> list[SimulationResponse]:
    """Return all simulations belonging to *strategy_id*."""
    simulations = await service.list_simulations(strategy_id, current_user.id)
    return [SimulationResponse.model_validate(s) for s in simulations]


@router.get(
    "/simulations/{simulation_id}",
    response_model=SimulationResponse,
)
async def get_simulation_endpoint(
    simulation_id: int,
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> SimulationResponse:
    """Return full simulation record (without heavy dispatch/forecast_data)."""
    sim = await service.get_simulation(simulation_id, current_user.id)
    return SimulationResponse.model_validate(sim)


@router.get(
    "/simulations/{simulation_id}/status",
    response_model=SimulationStatusResponse,
)
async def get_simulation_status(
    simulation_id: int,
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> SimulationStatusResponse:
    """Lightweight status-poll: id, status, solve_time_s, error_message."""
    sim = await service.get_simulation(simulation_id, current_user.id)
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
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> SimulationDetail:
    """Return full simulation record *including* dispatch and forecast_data."""
    sim = await service.get_simulation(simulation_id, current_user.id)
    return SimulationDetail.model_validate(sim)


@router.post(
    "/simulations/{simulation_id}/rerun",
    response_model=SimulationResponse,
)
async def rerun_simulation(
    simulation_id: int,
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> SimulationResponse:
    """Reset an existing simulation to PENDING and re-enqueue the Celery task."""
    sim = await service.rerun_simulation(simulation_id, current_user.id)
    return SimulationResponse.model_validate(sim)


@router.get("/simulations/{simulation_id}/stream")
async def stream_simulation_progress(
    simulation_id: int,
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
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
    await service.verify_stream_access(simulation_id, current_user.id)
    return StreamingResponse(
        service.stream_simulation_events(simulation_id, current_user.id),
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
    service: SimulationEndpointService = Depends(get_simulation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> None:
    """Hard-delete a simulation row."""
    await service.delete_simulation(simulation_id, current_user.id)
