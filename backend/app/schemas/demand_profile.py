from pydantic import BaseModel


class DemandProfileResponse(BaseModel):
    id: int
    demand_type: str
    resolution: str
    values: list[float]
    peak_kw: float
    annual_kwh: float
    building_id: int

    model_config = {"from_attributes": True}
