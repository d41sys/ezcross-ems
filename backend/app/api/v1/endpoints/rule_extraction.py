"""Rule extraction API endpoint.

Phase 5: Extract interpretable IF-THEN rules from completed simulation
dispatch schedules for compliance reporting and human understanding.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import User
from app.services.rule_extraction_service import (
    DatabaseSession,
    ExtractedRule,
    RuleExtractionForbiddenError,
    RuleExtractionNotFoundError,
    RuleExtractionResponse,
    SimulationNotCompletedForRulesError,
    extract_and_store_simulation_rules,
    get_stored_simulation_rules,
)

__all__ = [
    "ExtractedRule",
    "RuleExtractionResponse",
    "extract_rules",
    "get_extracted_rules",
    "router",
]

router = APIRouter(tags=["rule-extraction"])


@router.post(
    "/simulations/{simulation_id}/extract-rules",
    response_model=RuleExtractionResponse,
    status_code=status.HTTP_200_OK,
)
async def extract_rules(
    simulation_id: int,
    db: DatabaseSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RuleExtractionResponse:
    """Extract interpretable IF-THEN rules from a completed simulation.

    Analyzes the dispatch schedule to derive conditional rules based on
    price, state-of-charge, and PV generation thresholds. Rules are
    stored in the simulation KPIs for use by the compliance report.
    """
    try:
        return await extract_and_store_simulation_rules(
            db,
            simulation_id=simulation_id,
            user_id=current_user.id,
        )
    except RuleExtractionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except RuleExtractionForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except SimulationNotCompletedForRulesError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get(
    "/simulations/{simulation_id}/extracted-rules",
    response_model=RuleExtractionResponse,
)
async def get_extracted_rules(
    simulation_id: int,
    db: DatabaseSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RuleExtractionResponse:
    """Retrieve previously extracted rules for a simulation.

    Returns rules stored by a prior POST /extract-rules call,
    or indicates that no rules have been extracted yet.
    """
    try:
        return await get_stored_simulation_rules(
            db,
            simulation_id=simulation_id,
            user_id=current_user.id,
        )
    except RuleExtractionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except RuleExtractionForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
