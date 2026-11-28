from pydantic import BaseModel


class PriceRange(BaseModel):
    min: float
    max: float
    avg: float


class MarketServiceResponse(BaseModel):
    id: int
    name: str
    service_type: str
    country: str
    min_capacity_mw: float
    min_duration_hours: float | None
    price_range_eur: PriceRange | None
    risk_level: str
    description: str | None
    model_config = {"from_attributes": True}


class EligibilityResponse(BaseModel):
    eligible: bool
    portfolio_capacity_mw: float
    min_required_mw: float
    gap_mw: float
    reason: str | None
