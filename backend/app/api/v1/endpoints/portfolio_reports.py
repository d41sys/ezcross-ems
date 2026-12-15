"""Thin HTTP endpoints for P14 Workspace Portfolio Roll-up & P10 Study Reports.

Routes
------
GET  /portfolio/summary   200  Workspace or user-wide portfolio roll-up & MCDA benchmark
POST /reports/generate    200  Generate environment study or portfolio report (JSON / HTML / XLSX)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.portfolio_reports import (
    PortfolioSummaryResponse,
    ReportGenerateRequest,
)
from app.services import portfolio_service, report_export_service

router = APIRouter(tags=["portfolio-reports"])


@router.get(
    "/portfolio/summary",
    response_model=PortfolioSummaryResponse,
    status_code=status.HTTP_200_OK,
)
async def get_portfolio_summary_endpoint(
    workspace_id: int | None = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PortfolioSummaryResponse:
    """Return P14 workspace or user-wide portfolio roll-up and cross-environment benchmark."""
    return await portfolio_service.get_portfolio_summary(
        db,
        user=current_user,
        workspace_id=workspace_id,
    )


@router.post(
    "/reports/generate",
    status_code=status.HTTP_200_OK,
)
async def generate_report_endpoint(
    request: ReportGenerateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    """Generate a P10 run/study or portfolio report in JSON, HTML, or XLSX format."""
    generated = await report_export_service.generate_report(
        db,
        user=current_user,
        request=request,
    )
    if request.format == "json":
        return JSONResponse(
            content=generated.payload.model_dump(mode="json"),
            status_code=status.HTTP_200_OK,
        )

    return Response(
        content=generated.content,
        media_type=generated.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{generated.filename}"',
        },
    )
