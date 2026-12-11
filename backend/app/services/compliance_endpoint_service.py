"""Service layer for EU AI Act compliance API endpoints."""

from __future__ import annotations

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.schemas.compliance import (
    ComplianceChecklistResponse,
    ComplianceReportResponse,
)
from app.services.compliance.compliance_report import ComplianceReportGenerator


class ComplianceEndpointService:
    """Verifies simulation ownership and delegates EU AI Act compliance reporting."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def get_owned_simulation_or_404(
        self,
        simulation_id: int,
        user_id: int,
    ) -> Simulation:
        """Fetch a simulation and verify ownership.

        Walks the FK chain: Simulation.strategy_id -> Strategy.scenario_id ->
        Scenario.environment_id -> Environment.user_id.
        """
        result = await self._db.execute(
            select(Simulation).where(Simulation.id == simulation_id)
        )
        simulation = result.scalar_one_or_none()
        if simulation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Simulation {simulation_id} not found",
            )

        strategy_result = await self._db.execute(
            select(Strategy).where(Strategy.id == simulation.strategy_id)
        )
        strategy = strategy_result.scalar_one_or_none()
        if strategy is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Strategy not found",
            )

        scenario_result = await self._db.execute(
            select(Scenario).where(Scenario.id == strategy.scenario_id)
        )
        scenario = scenario_result.scalar_one_or_none()
        if scenario is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Scenario not found",
            )

        env_result = await self._db.execute(
            select(Environment).where(Environment.id == scenario.environment_id)
        )
        environment = env_result.scalar_one_or_none()
        if environment is None or environment.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden",
            )
        return simulation

    async def get_compliance_report(
        self,
        simulation_id: int,
        user_id: int,
        *,
        include_shap: bool = True,
        include_rules: bool = True,
        include_override_history: bool = True,
    ) -> ComplianceReportResponse:
        """Verify ownership and generate the EU AI Act compliance report."""
        await self.get_owned_simulation_or_404(simulation_id, user_id)
        generator = ComplianceReportGenerator(self._db)

        try:
            report = await generator.generate_report(
                simulation_id=simulation_id,
                include_shap=include_shap,
                include_rules=include_rules,
                include_override_history=include_override_history,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        return ComplianceReportResponse.model_validate(report)

    async def get_compliance_checklist(
        self,
        simulation_id: int,
        user_id: int,
    ) -> ComplianceChecklistResponse:
        """Verify ownership and build the EU AI Act compliance checklist."""
        await self.get_owned_simulation_or_404(simulation_id, user_id)
        generator = ComplianceReportGenerator(self._db)
        return ComplianceChecklistResponse(**generator._build_compliance_checklist())


def get_compliance_endpoint_service(
    db: AsyncSession = Depends(get_db),
) -> ComplianceEndpointService:
    """FastAPI dependency provider for ComplianceEndpointService."""
    return ComplianceEndpointService(db)
