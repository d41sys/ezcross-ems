from typing import Any

from pydantic import BaseModel


class FlexHour(BaseModel):
    hour: int
    flex_up_kw: float
    flex_down_kw: float
    breakdown: dict[str, Any] | None = None
    confidence: float = 1.0


class FlexibilityResponse(BaseModel):
    environment_id: int
    date: str  # ISO date string YYYY-MM-DD
    hours: list[FlexHour]
    total_flex_up_kw: float
    total_flex_down_kw: float
