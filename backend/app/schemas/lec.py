from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.schemas._validators import STRICT_REQUEST_CONFIG, NonBlankStr


class LECTopologyRow(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    bus: int = Field(ge=1)
    name: NonBlankStr = Field(min_length=1, max_length=255)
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

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> "LECTopologyRow":
        if self.soc_min_pct > self.soc_max_pct:
            raise ValueError("soc_min_pct must be less than or equal to soc_max_pct")
        if not (self.soc_min_pct <= self.soc_ini_pct <= self.soc_max_pct):
            raise ValueError("soc_ini_pct must be between soc_min_pct and soc_max_pct")
        return self


class LECTopologies(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    topologies: dict[NonBlankStr, list[LECTopologyRow]] = Field(default_factory=dict)


class LECCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    transformer_capacity_kw: float = Field(gt=0.0)


class LECUpdate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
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
    building_id: int = Field(gt=0)
