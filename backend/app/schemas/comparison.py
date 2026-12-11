from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.models.enums import ComparisonStatus, ProfileKind
from app.schemas._validators import STRICT_REQUEST_CONFIG


class BuildingProfileResponse(BaseModel):
    kind: ProfileKind
    year: int
    row_count: int
    preview: list[float]


class BuildingProfileSummary(BaseModel):
    kind: ProfileKind
    year: int
    row_count: int

    model_config = {"from_attributes": True}


class AlgorithmComparisonCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    year: int = Field(ge=2000, le=2100)
    pv_factor: float = Field(ge=0.0, le=100.0)
    bat_capacity_kwh: float = Field(gt=0.0)
    bat_power_kw: float = Field(gt=0.0)
    soc_min: float = Field(ge=0.0, le=1.0)
    soc_max: float = Field(ge=0.0, le=1.0)
    soc_initial: float = Field(ge=0.0, le=1.0)
    charge_efficiency: float = Field(gt=0.0, le=1.0)
    discharge_efficiency: float = Field(gt=0.0, le=1.0)
    power_contract_kw: float = Field(gt=0.0)
    mpc_horizon_hours: int = Field(default=24, ge=1, le=168)
    mpc_step_hours: int = Field(default=4, ge=1, le=24)

    @model_validator(mode="after")
    def _validate_physical_ranges(self) -> "AlgorithmComparisonCreate":
        if self.soc_min > self.soc_max:
            raise ValueError("soc_min must be less than or equal to soc_max")
        if not (self.soc_min <= self.soc_initial <= self.soc_max):
            raise ValueError("soc_initial must be between soc_min and soc_max")
        if self.mpc_step_hours > self.mpc_horizon_hours:
            raise ValueError(
                "mpc_step_hours must be less than or equal to mpc_horizon_hours"
            )
        return self


class AlgorithmComparisonResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    building_id: int
    year: int
    pv_factor: float
    bat_capacity_kwh: float
    bat_power_kw: float
    soc_min: float
    soc_max: float
    soc_initial: float
    charge_efficiency: float
    discharge_efficiency: float
    power_contract_kw: float
    status: ComparisonStatus
    task_id: str | None
    error_message: str | None
    rule_based_kpis: dict[str, Any] | None
    milp_kpis: dict[str, Any] | None
    mpc_kpis: dict[str, Any] | None
    mpc_horizon_hours: int
    mpc_step_hours: int
    created_at: datetime
    completed_at: datetime | None
    solve_time_s: float | None


class AlgorithmComparisonDispatchResponse(BaseModel):
    timestamps: list[str]
    rule_based: dict[str, list[float]]
    milp: dict[str, list[float]]
    mpc: dict[str, list[float]]
