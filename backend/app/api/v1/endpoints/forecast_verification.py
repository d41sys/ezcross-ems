"""API endpoints for multivariate probabilistic forecast verification and conformalized MinT."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.forecast_verification import (
    ConformalMintRequest,
    ConformalMintResponse,
    CoverageBacktestRequest,
    CoverageBacktestResponse,
    DieboldMarianoRequest,
    DieboldMarianoResponse,
    MultivariateScoreRequest,
    MultivariateScoreResponse,
)
from app.services.forecast_verification_service import (
    ForecastVerificationNotFoundError,
    ForecastVerificationValidationError,
    evaluate_multivariate_scores_service,
    run_conformal_mint_service,
    run_coverage_backtest_service,
    run_diebold_mariano_service,
)

router = APIRouter(prefix="/forecast-verification", tags=["forecast-verification"])


@router.post(
    "/multivariate-score",
    response_model=MultivariateScoreResponse,
    status_code=status.HTTP_200_OK,
)
async def multivariate_score_endpoint(
    request: MultivariateScoreRequest,
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Compute unbiased ensemble Energy Score and Variogram Score with optional baseline deltas."""
    try:
        return await evaluate_multivariate_scores_service(request)
    except ForecastVerificationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.post(
    "/coverage-backtest",
    response_model=CoverageBacktestResponse,
    status_code=status.HTTP_200_OK,
)
async def coverage_backtest_endpoint(
    request: CoverageBacktestRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Run Kupiec POF, Christoffersen independence, and conditional coverage backtest."""
    try:
        return await run_coverage_backtest_service(db, current_user.id, request)
    except ForecastVerificationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ForecastVerificationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.post(
    "/diebold-mariano",
    response_model=DieboldMarianoResponse,
    status_code=status.HTTP_200_OK,
)
async def diebold_mariano_endpoint(
    request: DieboldMarianoRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Run Finite-Sample Modified Diebold-Mariano test with Newey-West HAC variance."""
    try:
        return await run_diebold_mariano_service(db, current_user.id, request)
    except ForecastVerificationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ForecastVerificationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.post(
    "/conformal-mint",
    response_model=ConformalMintResponse,
    status_code=status.HTTP_200_OK,
)
async def conformal_mint_endpoint(
    request: ConformalMintRequest,
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run distribution-free split-conformalized MinT hierarchical forecast reconciliation."""
    try:
        return await run_conformal_mint_service(request)
    except ForecastVerificationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
