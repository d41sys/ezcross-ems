from typing import Literal

from pydantic import BaseModel, Field

from app.schemas._validators import STRICT_REQUEST_CONFIG, NonBlankStr


class ScenarioParameters(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    # Optimisation weights (BALANCED strategy)
    self_consumption_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    market_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    price_assumption: Literal["min", "avg", "max"] = "avg"
    # Simulation parameters
    horizon_hours: int = Field(default=24, ge=1, le=8760)
    pv_factor: float = Field(default=1.0, ge=0.1, le=10.0)
    bess_factor: float = Field(default=1.0, ge=0.1, le=10.0)
    power_contract_kw: float | None = Field(default=None, gt=0.0)
    sim_year: int | None = Field(default=None, ge=2000, le=2100)
    # Scope
    scope: Literal["BUILDING", "LEC"] = "BUILDING"
    building_id: int | None = Field(default=None, gt=0)
    lec_id: int | None = Field(default=None, gt=0)


class ScenarioCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr = Field(min_length=1, max_length=200)
    strategy: Literal["SELF_CONSUMPTION", "MARKET_MAXIMIZER", "BALANCED"]
    parameters: ScenarioParameters | None = None


class ScenarioKPIs(BaseModel):
    annual_revenue_eur: float
    self_consumption_rate: float
    peak_reduction_pct: float
    co2_reduction_kg: float
    risk_score: float


class ScenarioResponse(BaseModel):
    id: int
    name: str
    strategy: str
    parameters: dict[str, object] | None
    results: ScenarioKPIs | None
    environment_id: int
    model_config = {"from_attributes": True}


class ScenarioCompareItem(BaseModel):
    id: int
    name: str
    strategy: str
    kpis: ScenarioKPIs


class ScenarioCompareResponse(BaseModel):
    scenarios: list[ScenarioCompareItem]
