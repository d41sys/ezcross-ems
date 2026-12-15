"""Thin HTTP endpoints for the End-to-End District Study Workflow Orchestrator."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.study_pipeline import (
    PortfolioScorecardRequest,
    PortfolioScorecardResponse,
    ReplayVerifyRequest,
    ReplayVerifyResponse,
    StudyPipelineRunRequest,
    StudyPipelineRunResponse,
)
from app.services.study_pipeline_service import StudyPipelineService

router = APIRouter(prefix="/study-pipelines", tags=["study-pipelines"])


@router.post("/run", response_model=StudyPipelineRunResponse)
async def run_study_pipeline(
    data: StudyPipelineRunRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StudyPipelineRunResponse:
    """Run all 6 stages of a reproducible district energy study pipeline."""
    return await StudyPipelineService.run_pipeline(db, current_user.id, data)


@router.post("/scorecard", response_model=PortfolioScorecardResponse)
async def evaluate_portfolio_scorecard(
    data: PortfolioScorecardRequest,
    _current_user: User = Depends(get_current_user),
) -> PortfolioScorecardResponse:
    """Evaluate a standalone 7-pillar EMS portfolio scorecard and MCDA ranking."""
    return StudyPipelineService.evaluate_scorecard(data)


@router.post("/replay-verify", response_model=ReplayVerifyResponse)
async def verify_study_replay(
    data: ReplayVerifyRequest,
    _current_user: User = Depends(get_current_user),
) -> ReplayVerifyResponse:
    """Verify HMAC-SHA256 signature and deterministic replay equality of a study package."""
    return StudyPipelineService.verify_replay(data)
