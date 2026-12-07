from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


def _require_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Value must not be empty or whitespace-only")
    return value


class PriceRange(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    min: float
    max: float
    avg: float

    @field_validator("min", "max", "avg", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @model_validator(mode="after")
    def _validate_bounds(self) -> PriceRange:
        if self.min > self.max:
            raise ValueError("min price must be less than or equal to max price")
        if not (self.min <= self.avg <= self.max):
            raise ValueError("avg price must fall between min and max price")
        return self


class MarketServiceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    name: str = Field(min_length=1)
    service_type: str = Field(min_length=1)
    country: str = Field(min_length=1)
    min_capacity_mw: float = Field(ge=0.0)
    min_duration_hours: float | None = Field(..., ge=0.0)
    price_range_eur: PriceRange | None
    risk_level: str = Field(min_length=1)
    description: str | None

    @field_validator("name", "service_type", "country", "risk_level")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("id", "min_capacity_mw", "min_duration_hours", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class EligibilityResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    eligible: bool
    portfolio_capacity_mw: float = Field(ge=0.0)
    min_required_mw: float = Field(ge=0.0)
    gap_mw: float
    reason: str | None

    @field_validator(
        "portfolio_capacity_mw", "min_required_mw", "gap_mw", mode="before"
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)
