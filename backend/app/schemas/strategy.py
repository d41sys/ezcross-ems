from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import AlgorithmType, SimulationScope


class StrategyCreate(BaseModel):
    name: str = Field(max_length=255)
    scope: SimulationScope
    building_id: int | None = None
    lec_id: int | None = None
    algorithm: AlgorithmType
    parameters: dict[str, Any] | None = None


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
