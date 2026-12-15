"""FastAPI endpoints for Multi-Market Ancillary Service Stacking & Portfolio Prequalification."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.ancillary_markets import (
    PortfolioPrequalificationRequest,
    PortfolioPrequalificationResponse,
    RevenueStackRequest,
    RevenueStackResponse,
)
from app.services import ancillary_markets_service
from app.services.ancillary_markets_service import AncillaryMarketsError

router = APIRouter(prefix="/ancillary-markets", tags=["ancillary-markets"])


@router.post("/revenue-stack", response_model=RevenueStackResponse)
async def run_revenue_stack(
    data: RevenueStackRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RevenueStackResponse:
    """Evaluate ENTSO-E multi-market BESS revenue stacking vs DA-only baseline."""
    try:
        return await ancillary_markets_service.evaluate_revenue_stack(
            db, current_user.id, data
        )
    except AncillaryMarketsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/portfolio-prequalification",
    response_model=PortfolioPrequalificationResponse,
)
async def run_portfolio_prequalification(
    data: PortfolioPrequalificationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PortfolioPrequalificationResponse:
    """Evaluate aggregated DER firm capacity, ENTSO-E prequalification, and merit-order dispatch."""
    try:
        return await ancillary_markets_service.evaluate_portfolio_prequalification(
            db, current_user.id, data
        )
    except AncillaryMarketsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
