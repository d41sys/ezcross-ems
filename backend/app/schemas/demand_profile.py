from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DemandProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    demand_type: str = Field(min_length=1)
    resolution: str = Field(min_length=1)
    values: list[float]
    peak_kw: float = Field(ge=0.0)
    annual_kwh: float = Field(ge=0.0)
    building_id: int

    @field_validator("demand_type", "resolution")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value must not be empty or whitespace-only")
        return value

    @field_validator("id", "peak_kw", "annual_kwh", "building_id", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean value is not allowed for numeric fields")
        return value

    @field_validator("values", mode="before")
    @classmethod
    def _no_bool_in_values(cls, value: Any) -> Any:
        if isinstance(value, list):
            for item in value:
                if isinstance(item, bool):
                    raise ValueError("Boolean value is not allowed in demand values")
        return value
