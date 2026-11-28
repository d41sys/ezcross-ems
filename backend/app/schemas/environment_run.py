from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import SimulationStatus


class EnvironmentRunCreate(BaseModel):
    algorithm: str = Field(min_length=1, max_length=120)
    selected_simulation_ids: list[str] = Field(default_factory=list)
    input_metadata_snapshot: dict[str, Any] = Field(default_factory=dict)
    status: SimulationStatus = SimulationStatus.PENDING


class EnvironmentRunResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    environment_id: int
    status: SimulationStatus
    algorithm: str
    selected_simulation_ids: list[str]
    input_metadata_snapshot: dict[str, Any]
    result_summary: dict[str, Any] | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
