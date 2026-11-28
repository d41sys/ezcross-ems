from pydantic import BaseModel


class AssetCostItem(BaseModel):
    asset_id: int
    asset_name: str
    asset_type: str
    capacity_kw: float
    capex_eur: float
    annual_opex_eur: float
    lcoe_eur_per_kwh: float | None = None


class ProjectCostSummary(BaseModel):
    total_capex_eur: float
    total_annual_opex_eur: float
    npv_eur: float
    simple_payback_years: float
    items: list[AssetCostItem]


class CostCalculateRequest(BaseModel):
    discount_rate: float = 0.05
    annual_revenue_eur: float = 0.0
