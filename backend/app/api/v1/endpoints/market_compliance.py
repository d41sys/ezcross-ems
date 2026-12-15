"""EU NC DR baseline-gaming audit and 15-min MTU settlement alignment endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import User
from app.schemas.market_compliance import (
    Mtu15MinImpactRequest,
    Mtu15MinImpactResponse,
    NcDrAuditRequest,
    NcDrAuditResponse,
)
from app.services.market_compliance_service import (
    MarketComplianceService,
    get_market_compliance_service,
)

router = APIRouter(prefix="/market-compliance", tags=["market-compliance"])


@router.post(
    "/nc-dr-audit",
    response_model=NcDrAuditResponse,
)
async def post_nc_dr_audit(
    request: NcDrAuditRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: MarketComplianceService = Depends(get_market_compliance_service),
) -> NcDrAuditResponse:
    """Benchmark 5 canonical EU NC DR CBL methodologies and audit gaming risk."""
    return await service.run_nc_dr_audit(
        db=db,
        user_id=current_user.id,
        request=request,
    )


@router.post(
    "/mtu-15min-impact",
    response_model=Mtu15MinImpactResponse,
)
async def post_mtu_15min_impact(
    request: Mtu15MinImpactRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    service: MarketComplianceService = Depends(get_market_compliance_service),
) -> Mtu15MinImpactResponse:
    """Evaluate 60-min hourly baseline vs 15-min MTU SDAC/MARI/PICASSO alignment."""
    return await service.run_mtu_15min_impact(
        db=db,
        user_id=current_user.id,
        request=request,
    )
