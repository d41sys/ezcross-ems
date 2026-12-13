"""Thin authenticated REST endpoints for Research Analytics Studio (P11/P13/P15/P16/P17/P19)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.research_analytics import (
    AnalyticsCatalogResponse,
    BatteryDegradationRequest,
    BatteryDegradationResponse,
    CapacitySweepRequest,
    CapacitySweepResponse,
    CarbonAccountingRequest,
    CarbonAccountingResponse,
    ConformalPriceForecastRequest,
    ConformalPriceForecastResponse,
    IpmvpMvRequest,
    IpmvpMvResponse,
    OpenAdrDrRequest,
    OpenAdrDrResponse,
)
from app.services.research_analytics_service import (
    ResearchAnalyticsService,
    get_research_analytics_service,
)

router = APIRouter(prefix="/analytics", tags=["research-analytics"])


@router.get(
    "/catalog",
    response_model=AnalyticsCatalogResponse,
    status_code=status.HTTP_200_OK,
)
async def get_analytics_catalog(
    service: ResearchAnalyticsService = Depends(get_research_analytics_service),
    _current_user: User = Depends(get_current_user),
) -> AnalyticsCatalogResponse:
    """Return catalog metadata for all 6 wired Research Analytics Studio engines."""
    return service.get_analytics_catalog()


@router.post(
    "/carbon",
    response_model=CarbonAccountingResponse,
    status_code=status.HTTP_200_OK,
)
async def run_carbon_accounting(
    payload: CarbonAccountingRequest,
    db: AsyncSession = Depends(get_db),
    service: ResearchAnalyticsService = Depends(get_research_analytics_service),
    current_user: User = Depends(get_current_user),
) -> CarbonAccountingResponse:
    """Run P11 time-resolved Scope 2, 24/7 CFE, and MEF carbon accounting."""
    return await service.run_carbon_accounting(db, user=current_user, payload=payload)


@router.post(
    "/battery-degradation",
    response_model=BatteryDegradationResponse,
    status_code=status.HTTP_200_OK,
)
async def run_battery_degradation(
    payload: BatteryDegradationRequest,
    db: AsyncSession = Depends(get_db),
    service: ResearchAnalyticsService = Depends(get_research_analytics_service),
    current_user: User = Depends(get_current_user),
) -> BatteryDegradationResponse:
    """Run P13 ASTM E1049-85 rainflow degradation, Arrhenius aging, and LCOS."""
    return await service.run_battery_degradation(db, user=current_user, payload=payload)


@router.post(
    "/capacity-sweep",
    response_model=CapacitySweepResponse,
    status_code=status.HTTP_200_OK,
)
async def run_capacity_sweep(
    payload: CapacitySweepRequest,
    db: AsyncSession = Depends(get_db),
    service: ResearchAnalyticsService = Depends(get_research_analytics_service),
    current_user: User = Depends(get_current_user),
) -> CapacitySweepResponse:
    """Run P15 2D PV x BESS capacity sweep with sensitivity grid."""
    return await service.run_capacity_sweep(db, user=current_user, payload=payload)


@router.post(
    "/conformal-price-forecast",
    response_model=ConformalPriceForecastResponse,
    status_code=status.HTTP_200_OK,
)
async def run_conformal_price_forecast(
    payload: ConformalPriceForecastRequest,
    service: ResearchAnalyticsService = Depends(get_research_analytics_service),
    _current_user: User = Depends(get_current_user),
) -> ConformalPriceForecastResponse:
    """Run P16 conformal day-ahead electricity price intervals & BESS arbitrage risk bands."""
    return service.run_conformal_price_forecast(payload)


@router.post(
    "/ipmvp-mv",
    response_model=IpmvpMvResponse,
    status_code=status.HTTP_200_OK,
)
async def run_ipmvp_mv(
    payload: IpmvpMvRequest,
    service: ResearchAnalyticsService = Depends(get_research_analytics_service),
    _current_user: User = Depends(get_current_user),
) -> IpmvpMvResponse:
    """Run P17 weather-normalised IPMVP Option C / ASHRAE 14 / ISO 50001 M&V study."""
    return service.run_ipmvp_mv(payload)


@router.post(
    "/dr-event",
    response_model=OpenAdrDrResponse,
    status_code=status.HTTP_200_OK,
)
async def run_openadr_dr_event(
    payload: OpenAdrDrRequest,
    service: ResearchAnalyticsService = Depends(get_research_analytics_service),
    _current_user: User = Depends(get_current_user),
) -> OpenAdrDrResponse:
    """Run P19 OpenADR 3.0 DR event simulator with High-X-of-Y CBL M&V settlement."""
    return service.run_openadr_dr_event(payload)
