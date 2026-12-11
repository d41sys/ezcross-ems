from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import AlgorithmType, SimulationScope
from app.schemas._validators import (
    STRICT_REQUEST_CONFIG,
    FiniteJsonDict,
    NonBlankStr,
)


class StrategyCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr = Field(min_length=1, max_length=255)
    scope: SimulationScope
    building_id: int | None = Field(default=None, gt=0)
    lec_id: int | None = Field(default=None, gt=0)
    algorithm: AlgorithmType
    parameters: FiniteJsonDict | None = None


class StrategyResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    scenario_id: int
    scope: SimulationScope
    building_id: int | None
    lec_id: int | None
    algorithm: AlgorithmType
    parameters: dict[str, Any] | None
    created_at: datetime
