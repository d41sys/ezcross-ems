"""Compliance report API endpoints.

Phase 5: EU AI Act compliance reports with algorithm summaries,
SHAP, rules, and override history.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.deps import get_current_user
from app.models import User
from app.schemas.compliance import (
    ComplianceChecklistResponse,
    ComplianceReportResponse,
)
from app.services.compliance_endpoint_service import (
    ComplianceEndpointService,
    get_compliance_endpoint_service,
)

router = APIRouter(tags=["compliance"])


@router.get(
    "/simulations/{simulation_id}/compliance-report",
    response_model=ComplianceReportResponse,
)
async def get_compliance_report(
    simulation_id: int,
    include_shap: bool = True,
    include_rules: bool = True,
    include_override_history: bool = True,
    service: ComplianceEndpointService = Depends(get_compliance_endpoint_service),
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
    return await service.get_compliance_report(
        simulation_id=simulation_id,
        user_id=current_user.id,
        include_shap=include_shap,
        include_rules=include_rules,
        include_override_history=include_override_history,
    )


@router.get(
    "/simulations/{simulation_id}/compliance-checklist",
    response_model=ComplianceChecklistResponse,
)
async def get_compliance_checklist(
    simulation_id: int,
    service: ComplianceEndpointService = Depends(get_compliance_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> ComplianceChecklistResponse:
    """Get EU AI Act compliance checklist for a simulation.

    Returns the compliance checklist showing which EU AI Act requirements
    are met by the optimization system.

    Args:
        simulation_id: ID of the simulation to check
    """
    return await service.get_compliance_checklist(
        simulation_id=simulation_id,
        user_id=current_user.id,
    )
