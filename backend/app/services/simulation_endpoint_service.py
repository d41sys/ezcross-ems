"""Application service backing the ``/simulations`` API endpoints.

Encapsulates tenant ownership checks across the FK chain
(``Simulation -> Strategy -> Scenario -> Environment.user_id``), repository
orchestration, Celery task dispatch, rerun resets, and SSE progress streaming so
that ``app.api.v1.endpoints.simulations`` remains a thin HTTP adapter with zero
direct SQLAlchemy usage.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncGenerator

from fastapi import Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.core.database import get_db
from app.models.enums import SimulationStatus
from app.models.environment import Environment
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.repositories import building as building_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.repositories import scenario as scenario_repo
from app.repositories import simulation as simulation_repo
from app.repositories import strategy as strategy_repo
from app.repositories.run_handover import fail_waiting_run
from app.schemas.simulation import (
    EnvironmentSimulationCreate,
    EnvironmentSimulationResponse,
    SimulationCreate,
    SimulationResponse,
)
from app.services.job_service import NO_WORKER
from app.tasks import simulation_task as simulation_task_module

logger = logging.getLogger(__name__)

_TERMINAL_SIM_STATUSES = frozenset(
    {SimulationStatus.COMPLETED, SimulationStatus.FAILED}
)
_SSE_POLL_SECONDS = 1.5
_SSE_MAX_TICKS = 7200  # 3h ceiling at 1.5s/tick
_SSE_HEARTBEAT_INTERVAL = 20  # keep-alive every ~30s (20 * 1.5s)


class SimulationEndpointService:
    """Service orchestrating simulation CRUD, reruns, ownership checks, and SSE."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _resolve_strategy_owner(self, strategy: Strategy) -> Environment:
        """Return the Environment that owns *strategy*, through scenario."""
        scenario = await scenario_repo.get_scenario(self._db, strategy.scenario_id)
        if scenario is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Scenario not found",
            )
        environment = await environment_repo.get_environment(
            self._db, scenario.environment_id
        )
        if environment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )
        return environment

    async def _get_strategy_or_404(
        self,
        strategy_id: int,
        user_id: int,
    ) -> Strategy:
        """Load *strategy_id* and verify it belongs to *user_id*."""
        strategy = await strategy_repo.get_strategy(self._db, strategy_id)
        if strategy is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Strategy not found",
            )
        environment = await self._resolve_strategy_owner(strategy)
        if environment.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Strategy not found",
            )
        return strategy

    async def _get_simulation_or_404(
        self,
        simulation_id: int,
        user_id: int,
    ) -> Simulation:
        """Load *simulation_id* and verify ownership via strategy -> environment."""
        sim = await simulation_repo.get_simulation(self._db, simulation_id)
        if sim is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Simulation not found",
            )
        strategy = await strategy_repo.get_strategy(self._db, sim.strategy_id)
        if strategy is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Simulation not found",
            )
        environment = await self._resolve_strategy_owner(strategy)
        if environment.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Simulation not found",
            )
        return sim

    async def _check_environment_owner(self, environment_id: int, user_id: int) -> None:
        environment = await environment_repo.get_environment(self._db, environment_id)
        if environment is None or environment.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )

    async def create_environment_simulation(
        self,
        environment_id: int,
        user_id: int,
        payload: EnvironmentSimulationCreate,
    ) -> Simulation:
        """Create and enqueue a simulation of a building or a community; a refusal leaves nothing behind."""
        await self._check_environment_owner(environment_id, user_id)
        if payload.lec_id is not None:
            payload = await self._within_transformer(
                environment_id, payload.lec_id, payload
            )
        elif payload.building_id is not None:
            building = await building_repo.get_building(
                self._db, payload.building_id, environment_id=environment_id
            )
            if building is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Building not found",
                )

        scenario, sim = await simulation_repo.create_environment_simulation(
            self._db, environment_id, payload
        )
        try:
            self._enqueue(sim.id)
        except HTTPException:
            await scenario_repo.delete_scenario(self._db, scenario)
            raise
        await invalidate("environment_summary")
        return sim

    @staticmethod
    def _enqueue(simulation_id: int, task_id: str | None = None) -> None:
        """Hand a simulation to a worker, or answer 503."""
        task = simulation_task_module.run_simulation_task
        try:
            # The run reports through its own row. Asking for a Celery result as well would
            # subscribe to the result store, whose failure is not an OperationalError.
            task.apply_async((simulation_id,), task_id=task_id, ignore_result=True)
        except task.OperationalError as exc:
            logger.error("Failed to enqueue simulation %d: %s", simulation_id, exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The simulation could not be queued. Try again in a moment.",
            ) from exc

    async def _enqueue_or_fail(
        self, simulation_id: int, task_id: str | None = None
    ) -> None:
        """Hand a simulation to a worker. One that can not be queued has failed."""
        try:
            self._enqueue(simulation_id, task_id)
        except HTTPException:
            await fail_waiting_run(self._db, Simulation, simulation_id, NO_WORKER)
            raise

    async def _within_transformer(
        self, environment_id: int, lec_id: int, payload: EnvironmentSimulationCreate
    ) -> EnvironmentSimulationCreate:
        """Limit a community to what its transformer carries."""
        lec = await lec_repo.get_lec(self._db, lec_id, environment_id=environment_id)
        if lec is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Community not found",
            )
        if not await lec_repo.get_lec_building_ids(self._db, lec.id):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The community has no buildings",
            )
        most = lec.transformer_capacity_kw
        asked = payload.power_contract_kw
        limit = most if asked is None else min(asked, most)
        return payload.model_copy(update={"power_contract_kw": limit})

    async def list_environment_simulations(
        self,
        environment_id: int,
        user_id: int,
    ) -> list[EnvironmentSimulationResponse]:
        """Return the simulations of every scenario of the environment, newest first."""
        await self._check_environment_owner(environment_id, user_id)
        rows = await simulation_repo.list_environment_simulations(
            self._db, environment_id
        )
        return [
            EnvironmentSimulationResponse(
                **SimulationResponse.model_validate(sim).model_dump(),
                name=name,
                building_id=strategy.building_id,
                building_name=building_name,
                lec_id=strategy.lec_id,
                lec_name=lec_name,
            )
            for sim, strategy, name, building_name, lec_name in rows
        ]

    async def create_simulation(
        self,
        strategy_id: int,
        user_id: int,
        payload: SimulationCreate,
    ) -> Simulation:
        """Create Simulation row (status=PENDING) and enqueue Celery task."""
        await self._get_strategy_or_404(strategy_id, user_id)

        sim = await simulation_repo.create_simulation(
            self._db, strategy_id=strategy_id, data=payload
        )

        await self._enqueue_or_fail(sim.id)

        logger.info(
            "Simulation %d created and enqueued for strategy %d (user %d)",
            sim.id,
            strategy_id,
            user_id,
        )
        return sim

    async def list_simulations(
        self,
        strategy_id: int,
        user_id: int,
    ) -> list[Simulation]:
        """Return all simulations belonging to *strategy_id*."""
        await self._get_strategy_or_404(strategy_id, user_id)
        return await simulation_repo.get_simulations_by_strategy(self._db, strategy_id)

    async def get_simulation(
        self,
        simulation_id: int,
        user_id: int,
    ) -> Simulation:
        """Return *simulation_id* after verifying tenant ownership."""
        return await self._get_simulation_or_404(simulation_id, user_id)

    async def rerun_simulation(
        self,
        simulation_id: int,
        user_id: int,
    ) -> Simulation:
        """Make a simulation that is over wait for a worker again."""
        sim = await self._get_simulation_or_404(simulation_id, user_id)
        task_id = str(uuid.uuid4())
        requeued = await simulation_repo.requeue_simulation(self._db, sim, task_id)
        if requeued is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This simulation is queued or running already.",
            )
        await self._enqueue_or_fail(simulation_id, task_id)

        logger.info(
            "Simulation %d re-run enqueued (user %d)",
            simulation_id,
            user_id,
        )
        return requeued

    async def verify_stream_access(
        self,
        simulation_id: int,
        user_id: int,
    ) -> None:
        """Verify ownership before starting the SSE progress stream."""
        sim = await simulation_repo.get_simulation(self._db, simulation_id)
        if sim is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Simulation not found",
            )
        strategy = await strategy_repo.get_strategy(self._db, sim.strategy_id)
        if strategy is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Strategy not found",
            )
        scenario = await scenario_repo.get_scenario(self._db, strategy.scenario_id)
        if scenario is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Scenario not found",
            )
        environment = await environment_repo.get_environment(
            self._db, scenario.environment_id
        )
        if environment is None or environment.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden",
            )

    async def stream_simulation_events(
        self,
        simulation_id: int,
        user_id: int,
        *,
        poll_seconds: float = _SSE_POLL_SECONDS,
        max_ticks: int = _SSE_MAX_TICKS,
        heartbeat_interval: int = _SSE_HEARTBEAT_INTERVAL,
    ) -> AsyncGenerator[str, None]:
        """Yield SSE events until the simulation reaches a terminal status."""
        last_progress: int | None = None
        last_heartbeat = 0
        ticks = 0

        while ticks < max_ticks:
            sim = await simulation_repo.get_simulation(self._db, simulation_id)
            if sim is None:
                yield 'event: error\ndata: {"detail": "not found"}\n\n'
                return

            # Verify ownership
            strategy = await strategy_repo.get_strategy(self._db, sim.strategy_id)
            if strategy is None:
                yield 'event: error\ndata: {"detail": "strategy not found"}\n\n'
                return

            scenario = await scenario_repo.get_scenario(self._db, strategy.scenario_id)
            if scenario is None:
                yield 'event: error\ndata: {"detail": "scenario not found"}\n\n'
                return

            environment = await environment_repo.get_environment(
                self._db, scenario.environment_id
            )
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
            if ticks - last_heartbeat >= heartbeat_interval:
                yield ": keep-alive\n\n"
                last_heartbeat = ticks

            # Gives the connection back, and the next look reads the run anew.
            await self._db.rollback()
            await asyncio.sleep(poll_seconds)
            ticks += 1

        yield 'event: timeout\ndata: {"detail": "stream timed out"}\n\n'

    async def delete_simulation(
        self,
        simulation_id: int,
        user_id: int,
    ) -> None:
        """Hard-delete a simulation row."""
        sim = await self._get_simulation_or_404(simulation_id, user_id)
        if not await simulation_repo.delete_simulation(self._db, sim):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This simulation is queued or running. Delete it when it is over.",
            )
        logger.info(
            "Simulation %d deleted (user %d)",
            simulation_id,
            user_id,
        )


def get_simulation_endpoint_service(
    db: AsyncSession = Depends(get_db),
) -> SimulationEndpointService:
    """FastAPI dependency returning a request-scoped simulation endpoint service."""
    return SimulationEndpointService(db)
