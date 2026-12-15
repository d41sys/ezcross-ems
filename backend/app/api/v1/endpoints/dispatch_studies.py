"""Thin HTTP endpoints for rolling-horizon dispatch, intraday re-dispatch, and study manifests.

All DB hydration, ownership checks, unit conversion guardrails, and pure-calculation
orchestration live in :class:`RollingHorizonStudyService`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.dispatch_studies import (
    IntradayRedispatchRequest,
    IntradayRedispatchResponse,
    RollingHorizonStudyRequest,
    RollingHorizonStudyResponse,
    StudyManifestRequest,
    StudyManifestResponse,
)
from app.services.rolling_horizon_service import (
    RollingHorizonStudyService,
    get_rolling_horizon_study_service,
)

router = APIRouter(prefix="/dispatch-studies", tags=["dispatch-studies"])


@router.post(
    "/rolling-horizon",
    response_model=RollingHorizonStudyResponse,
    status_code=status.HTTP_200_OK,
)
async def run_rolling_horizon_endpoint(
    payload: RollingHorizonStudyRequest,
    service: RollingHorizonStudyService = Depends(get_rolling_horizon_study_service),
    current_user: User = Depends(get_current_user),
) -> RollingHorizonStudyResponse:
    """Run two-stage DA -> RT rolling-horizon dispatch with O1-O5 scorecard & SHA-256 manifest."""
    return await service.run_rolling_horizon_study(payload, current_user.id)


@router.post(
    "/intraday-redispatch",
    response_model=IntradayRedispatchResponse,
    status_code=status.HTTP_200_OK,
)
async def run_intraday_redispatch_endpoint(
    payload: IntradayRedispatchRequest,
    service: RollingHorizonStudyService = Depends(get_rolling_horizon_study_service),
    current_user: User = Depends(get_current_user),
) -> IntradayRedispatchResponse:
    """Run 3-stage DA -> SIDC Intraday -> RT BESS re-dispatch attribution."""
    return await service.run_intraday_redispatch_study(payload, current_user.id)


@router.post(
    "/study-manifest",
    response_model=StudyManifestResponse,
    status_code=status.HTTP_200_OK,
)
async def build_study_manifest_endpoint(
    payload: StudyManifestRequest,
    service: RollingHorizonStudyService = Depends(get_rolling_horizon_study_service),
    current_user: User = Depends(get_current_user),
) -> StudyManifestResponse:
    """Build a canonical deterministic SHA-256 study manifest."""
    return await service.build_canonical_study_manifest(payload, current_user.id)
