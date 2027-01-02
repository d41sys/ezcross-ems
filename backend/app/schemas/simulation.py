from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, Field, model_validator

from app.models.enums import SimulationStatus
from app.schemas._validators import STRICT_REQUEST_CONFIG, NonBlankStr


class SimulationParameters(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    horizon_hours: int = Field(default=24, ge=1, le=8760)
    pv_factor: float = Field(default=1.0, ge=0.1, le=10.0)
    bess_factor: float = Field(default=1.0, ge=0.1, le=10.0)
    power_contract_kw: float | None = Field(default=None, gt=0.0)


class SimulationCreate(SimulationParameters):
    sim_year: int | None = Field(default=None, ge=2000, le=2100)


class EnvironmentSimulationCreate(SimulationParameters):
    """A named rule-based simulation of one building, or of a whole community."""

    name: NonBlankStr = Field(min_length=1, max_length=200)
    building_id: int | None = Field(default=None, gt=0)
    lec_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _of_one_thing(self) -> Self:
        if (self.building_id is None) == (self.lec_id is None):
            raise ValueError("Give either building_id or lec_id")
        return self


class SimulationResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    strategy_id: int
    status: SimulationStatus
    algorithm_used: str | None
    horizon_hours: int
    sim_year: int | None
    pv_factor: float
    bess_factor: float
    power_contract_kw: float | None
    kpis: dict[str, Any] | None
    solve_time_s: float | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class EnvironmentSimulationResponse(SimulationResponse):
    name: str
    building_id: int | None
    building_name: str | None
    lec_id: int | None
    lec_name: str | None


class SimulationDetail(SimulationResponse):
    dispatch: list[dict[str, Any]] | None
    forecast_data: dict[str, Any] | None


class SimulationStatusResponse(BaseModel):
    id: int
    status: SimulationStatus
    solve_time_s: float | None
    error_message: str | None
