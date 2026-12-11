from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas._validators import STRICT_REQUEST_CONFIG, NonBlankStr

BUILDING_TYPES = Literal[
    "RESIDENTIAL",
    "OFFICE",
    "SCHOOL",
    "RETAIL",
    "HOTEL",
    "WAREHOUSE",
    "PRODUCTION",
    "MIXED",
]

# Reusable annotated types for geographic coordinates
Latitude = Annotated[float, Field(ge=-90.0, le=90.0, allow_inf_nan=False)]
Longitude = Annotated[float, Field(ge=-180.0, le=180.0, allow_inf_nan=False)]


class BuildingCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr = Field(min_length=1, max_length=200)
    building_type: BUILDING_TYPES
    floor_area_m2: float = Field(gt=0, le=1_000_000)
    num_floors: int = Field(default=1, ge=1, le=200)
    construction_year: int | None = Field(default=None, ge=1800, le=2100)
    height_m: float | None = Field(default=None, ge=0, le=1000)
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    is_energy_hub: bool = False
    connected_to_network: bool = False
    heating_demand_kwh_m2_yr: float | None = Field(default=None, ge=0, le=10_000)
    cooling_demand_kwh_m2_yr: float | None = Field(default=None, ge=0, le=10_000)
    electricity_demand_kwh_m2_yr: float | None = Field(default=None, ge=0, le=10_000)


class BuildingUpdate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr | None = Field(default=None, min_length=1, max_length=200)
    building_type: BUILDING_TYPES | None = None
    floor_area_m2: float | None = Field(default=None, gt=0, le=1_000_000)
    num_floors: int | None = Field(default=None, ge=1, le=200)
    construction_year: int | None = Field(default=None, ge=1800, le=2100)
    height_m: float | None = Field(default=None, ge=0, le=1000)
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    is_energy_hub: bool | None = None
    connected_to_network: bool | None = None
    heating_demand_kwh_m2_yr: float | None = Field(default=None, ge=0, le=10_000)
    cooling_demand_kwh_m2_yr: float | None = Field(default=None, ge=0, le=10_000)
    electricity_demand_kwh_m2_yr: float | None = Field(default=None, ge=0, le=10_000)


class BuildingResponse(BaseModel):
    id: int
    name: str
    building_type: str
    floor_area_m2: float
    num_floors: int
    construction_year: int | None
    height_m: float | None
    latitude: float | None
    longitude: float | None
    is_energy_hub: bool
    connected_to_network: bool
    heating_demand_kwh_m2_yr: float | None
    cooling_demand_kwh_m2_yr: float | None
    electricity_demand_kwh_m2_yr: float | None
    environment_id: int

    model_config = {"from_attributes": True}
