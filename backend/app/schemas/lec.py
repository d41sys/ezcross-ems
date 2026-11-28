from datetime import datetime

from pydantic import BaseModel, Field


class LECTopologyRow(BaseModel):
    bus: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=255)
    ps_limit_kw: float = Field(ge=0.0)
    ph_limit_kw: float = Field(ge=0.0)
    soc_ini_pct: float = Field(ge=0.0, le=100.0)
    soc_max_pct: float = Field(ge=0.0, le=100.0)
    soc_min_pct: float = Field(ge=0.0, le=100.0)
    pess_limit_kw: float = Field(ge=0.0)
    battery_capacity_kwh: float = Field(ge=0.0)
    e_cycle: float = Field(ge=0.0)
    pess_ramp_kw: float = Field(ge=0.0)
    eff_ch_pct: float = Field(ge=0.0, le=100.0)
    eff_dis_pct: float = Field(ge=0.0, le=100.0)


class LECTopologies(BaseModel):
    topologies: dict[str, list[LECTopologyRow]] = Field(default_factory=dict)


class LECCreate(BaseModel):
    name: str = Field(max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    transformer_capacity_kw: float = Field(gt=0.0)


class LECUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = None
    transformer_capacity_kw: float | None = Field(default=None, gt=0.0)


class LECResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    description: str | None
    transformer_capacity_kw: float
    topologies: dict[str, list[dict[str, object]]] = Field(default_factory=dict)
    environment_id: int
    building_ids: list[int] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class LECBuildingAdd(BaseModel):
    building_id: int
