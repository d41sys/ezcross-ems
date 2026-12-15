"""API endpoints for Heavy Industry Process Flexibility & Offshore Hybrid Export Studio."""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.heavy_industry_offshore import (
    KilnTmpPortfolioRequest,
    KilnTmpPortfolioResponse,
    OffshoreHybridParkRequest,
    OffshoreHybridParkResponse,
    SmelterEafInterruptibleRequest,
    SmelterEafInterruptibleResponse,
)
from app.services.heavy_industry_offshore_service import (
    EnvironmentNotFoundError,
    HeavyIndustryValidationError,
    run_kiln_tmp_portfolio,
    run_offshore_hybrid_park,
    run_smelter_eaf_interruptible,
)


class _NonFiniteJsonError(ValueError):
    """Raised when raw request JSON contains NaN, Infinity, or -Infinity."""


def _reject_non_finite(token: str) -> Any:
    raise _NonFiniteJsonError(f"Non-finite JSON constant not allowed: {token}")


class _StrictJsonRoute(APIRoute):
    """APIRoute subclass rejecting raw unquoted JSON NaN/Infinity/-Infinity with HTTP 422."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_handler = super().get_route_handler()

        async def strict_handler(request: Request) -> Response:
            if request.method in {"POST", "PUT", "PATCH"}:
                raw_body = await request.body()
                if raw_body:
                    try:
                        json.loads(
                            raw_body.decode("utf-8"),
                            parse_constant=_reject_non_finite,
                        )
                    except _NonFiniteJsonError as exc:
                        return JSONResponse(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            content={"detail": str(exc)},
                        )
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        # Delegate standard malformed JSON handling to FastAPI.
                        pass
            return await original_handler(request)

        return strict_handler


router = APIRouter(
    prefix="/heavy-industry-offshore",
    tags=["heavy-industry-offshore"],
    route_class=_StrictJsonRoute,
)


@router.post("/kiln-tmp-portfolio", response_model=KilnTmpPortfolioResponse)
async def optimize_kiln_tmp_portfolio_endpoint(
    payload: KilnTmpPortfolioRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> KilnTmpPortfolioResponse:
    """Co-optimize TMP pulp refiner chest storage and hybrid electric/gas drying kiln."""
    try:
        return await run_kiln_tmp_portfolio(db, payload, current_user.id)
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (HeavyIndustryValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post(
    "/smelter-eaf-interruptible",
    response_model=SmelterEafInterruptibleResponse,
)
async def evaluate_smelter_eaf_interruptible_endpoint(
    payload: SmelterEafInterruptibleRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SmelterEafInterruptibleResponse:
    """Evaluate aluminum smelter virtual battery and steel EAF interruptible DR portfolio."""
    try:
        return await run_smelter_eaf_interruptible(db, payload, current_user.id)
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (HeavyIndustryValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/offshore-hybrid-park", response_model=OffshoreHybridParkResponse)
async def evaluate_offshore_hybrid_park_endpoint(
    payload: OffshoreHybridParkRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> OffshoreHybridParkResponse:
    """Evaluate offshore wind, floating PV, subsea cable, BESS, and H2 hybrid export park."""
    try:
        return await run_offshore_hybrid_park(db, payload, current_user.id)
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (HeavyIndustryValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
