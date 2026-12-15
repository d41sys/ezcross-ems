"""HTTP endpoints for P6 Conservative Flexibility Region & P7 Market Flex Offers."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.core.deps import get_current_user
from app.models.enums import Country
from app.models.user import User
from app.schemas.flexibility import (
    FlexibilityRegionRequest,
    FlexibilityRegionResponse,
    MarketOfferGenerationRequest,
    MarketOffersResponse,
    MarketProductsResponse,
)
from app.services.flexibility_service import (
    FlexibilityService,
    get_flexibility_service,
    list_market_products,
)

router = APIRouter(prefix="/flexibility", tags=["flexibility"])


@router.post("/region", response_model=FlexibilityRegionResponse)
async def compute_flexibility_region_endpoint(
    payload: FlexibilityRegionRequest,
    current_user: User = Depends(get_current_user),
    service: FlexibilityService = Depends(get_flexibility_service),
) -> FlexibilityRegionResponse:
    """Compute the conservative Flexibility Region (KER4.2) for an environment."""
    return await service.compute_region(payload, current_user.id)


@router.post("/market-offers", response_model=MarketOffersResponse)
async def generate_market_offers_endpoint(
    payload: MarketOfferGenerationRequest,
    current_user: User = Depends(get_current_user),
    service: FlexibilityService = Depends(get_flexibility_service),
) -> MarketOffersResponse:
    """Compute Flexibility Region and map to European market-product flex offers."""
    return await service.generate_market_offers(payload, current_user.id)


@router.get("/products", response_model=MarketProductsResponse)
async def get_market_products_endpoint(
    country: Country | None = Query(
        default=None,
        description="Optional ISO-3166 country filter (NL, SE, or BE).",
    ),
    _current_user: User = Depends(get_current_user),
) -> MarketProductsResponse:
    """List European market products and technical eligibility requirements."""
    return list_market_products(country=country)
