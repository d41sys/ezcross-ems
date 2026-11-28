from pydantic import BaseModel


class MonthlyBreakdownItem(BaseModel):
    market_service_id: int
    market_service_name: str
    amount_eur: float
    energy_kwh: float


class MonthlyRevenue(BaseModel):
    period: str  # "YYYY-MM"
    total_amount_eur: float
    total_energy_kwh: float
    breakdown: list[MonthlyBreakdownItem]


class RevenueProjectionResponse(BaseModel):
    environment_id: int
    scenario_id: int
    monthly: list[MonthlyRevenue]
    total_eur: float
    total_kwh: float
    cumulative_eur: list[float]
