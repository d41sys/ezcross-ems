"""Compliance report API endpoints.

Phase 5: EU AI Act compliance reports with algorithm summaries,
SHAP, rules, and override history.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import User
from app.models.simulation import Simulation
from app.schemas.compliance import (
    ComplianceChecklistResponse,
    ComplianceReportResponse,
)

router = APIRouter(tags=["compliance"])


async def _get_owned_simulation_or_404(
    db: AsyncSession,
    simulation_id: int,
    user_id: int,
) -> Simulation:
    """Fetch a simulation and verify ownership.

    Walks the FK chain: Simulation.strategy_id -> Strategy.scenario_id ->
    Scenario.environment_id -> Environment.user_id
    """
    result = await db.execute(select(Simulation).where(Simulation.id == simulation_id))
    simulation = result.scalar_one_or_none()
    if simulation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Simulation {simulation_id} not found",
        )
    from app.models.environment import Environment
    from app.models.scenario import Scenario
    from app.models.strategy import Strategy

    strategy_result = await db.execute(
        select(Strategy).where(Strategy.id == simulation.strategy_id)
    )
    strategy = strategy_result.scalar_one_or_none()
    if strategy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Strategy not found",
        )
    scenario_result = await db.execute(
        select(Scenario).where(Scenario.id == strategy.scenario_id)
    )
    scenario = scenario_result.scalar_one_or_none()
    if scenario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scenario not found",
        )
    env_result = await db.execute(
        select(Environment).where(Environment.id == scenario.environment_id)
    )
    environment = env_result.scalar_one_or_none()
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden",
        )
    return simulation


@router.get(
    "/simulations/{simulation_id}/compliance-report",
    response_model=ComplianceReportResponse,
)
async def get_compliance_report(
    simulation_id: int,
    include_shap: bool = True,
    include_rules: bool = True,
    include_override_history: bool = True,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ComplianceReportResponse:
    """Get EU AI Act compliance report for a simulation run.

    Phase 5: Generates comprehensive compliance documentation including:
    - Algorithm summary (type, performance, constraints)
    - SHAP explanation summaries (top features, method)
    - Extracted decision rules (IF-THEN format with fidelity score)
    - Human override history
    - EU AI Act compliance checklist

    Args:
        simulation_id: ID of the completed simulation
        include_shap: Include SHAP summaries (default: true)
        include_rules: Include extracted rules (default: true)
        include_override_history: Include override history (default: true)

    Returns:
        Compliance report with all sections
    """
    from app.services.compliance.compliance_report import ComplianceReportGenerator

    await _get_owned_simulation_or_404(db, simulation_id, current_user.id)

    generator = ComplianceReportGenerator(db)

    try:
        report = await generator.generate_report(
            simulation_id=simulation_id,
            include_shap=include_shap,
            include_rules=include_rules,
            include_override_history=include_override_history,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    return ComplianceReportResponse.model_validate(report)


@router.get(
    "/simulations/{simulation_id}/compliance-checklist",
    response_model=ComplianceChecklistResponse,
)
async def get_compliance_checklist(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ComplianceChecklistResponse:
    """Get EU AI Act compliance checklist for a simulation.

    Returns the compliance checklist showing which EU AI Act requirements
    are met by the optimization system.

    Args:
        simulation_id: ID of the simulation to check
    """
    from app.services.compliance.compliance_report import ComplianceReportGenerator

    await _get_owned_simulation_or_404(db, simulation_id, current_user.id)

    generator = ComplianceReportGenerator(db)

    return ComplianceChecklistResponse(**generator._build_compliance_checklist())
