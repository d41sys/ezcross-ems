from pydantic import BaseModel

from app.models.enums import AssetType


class SizingRecommendation(BaseModel):
    asset_type: AssetType
    recommended_capacity_kw: float
    unit: str
    rationale: str


class SizingResponse(BaseModel):
    environment_id: int
    recommendations: list[SizingRecommendation]
