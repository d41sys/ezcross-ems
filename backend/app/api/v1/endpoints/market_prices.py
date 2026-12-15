"""Day-ahead electricity market price endpoints."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.market_prices import (
    BiddingZoneRead,
    DayAheadPriceResponse,
    SaveTariffDatasetRequest,
    SaveTariffDatasetResponse,
)
from app.services import market_price_service
from app.services.market_prices.day_ahead_feed import (
    DayAheadPriceError,
    DayAheadPriceValidationError,
)

router = APIRouter(prefix="/market-prices", tags=["market-prices"])


@router.get("/zones", response_model=list[BiddingZoneRead])
async def list_bidding_zones(
    _current_user: User = Depends(get_current_user),
) -> list[BiddingZoneRead]:
    """List supported European day-ahead bidding zones."""
    return market_price_service.list_bidding_zones()


@router.get("/day-ahead", response_model=DayAheadPriceResponse)
async def get_day_ahead_prices(
    zone: str = Query(..., min_length=1, max_length=16),
    start_date: date = Query(...),
    end_date: date = Query(...),
    resolution_minutes: int = Query(default=15),
    _current_user: User = Depends(get_current_user),
) -> DayAheadPriceResponse:
    """Fetch cached day-ahead spot prices for a bidding zone and date range."""
    try:
        return await market_price_service.get_day_ahead_prices(
            zone=zone,
            start_date=start_date,
            end_date=end_date,
            resolution_minutes=resolution_minutes,
        )
    except DayAheadPriceValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except DayAheadPriceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc


@router.post(
    "/day-ahead/save-dataset",
    response_model=SaveTariffDatasetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def save_day_ahead_dataset(
    payload: SaveTariffDatasetRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SaveTariffDatasetResponse:
    """Fetch day-ahead prices and save them as a TARIFF CSV dataset."""
    try:
        return await market_price_service.save_day_ahead_as_tariff_dataset(
            db,
            user=current_user,
            zone=payload.zone,
            start_date=payload.start_date,
            end_date=payload.end_date,
            resolution_minutes=payload.resolution_minutes,
            name=payload.name,
            workspace_id=payload.workspace_id,
        )
    except DayAheadPriceValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except DayAheadPriceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
