from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

_PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


class MonthlyBreakdownItem(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    market_service_id: int
    market_service_name: str = Field(min_length=1)
    amount_eur: float
    energy_kwh: float = Field(ge=0.0)

    @field_validator("market_service_name")
    @classmethod
    def _non_blank_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value must not be empty or whitespace-only")
        return value

    @field_validator("market_service_id", "amount_eur", "energy_kwh", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class MonthlyRevenue(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    period: str = Field(min_length=1)  # "YYYY-MM"
    total_amount_eur: float
    total_energy_kwh: float = Field(ge=0.0)
    breakdown: list[MonthlyBreakdownItem]

    @field_validator("period")
    @classmethod
    def _validate_period(cls, value: str) -> str:
        if not value.strip() or not _PERIOD_RE.fullmatch(value):
            raise ValueError("period must be in YYYY-MM format with month 01-12")
        return value

    @field_validator("total_amount_eur", "total_energy_kwh", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class RevenueProjectionResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    scenario_id: int
    monthly: list[MonthlyRevenue]
    total_eur: float
    total_kwh: float = Field(ge=0.0)
    cumulative_eur: list[float]

    @field_validator(
        "environment_id",
        "scenario_id",
        "total_eur",
        "total_kwh",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("cumulative_eur", mode="before")
    @classmethod
    def _no_bool_in_cumulative(cls, value: Any) -> Any:
        if isinstance(value, list):
            for item in value:
                if isinstance(item, bool):
                    raise ValueError(
                        "Boolean value is not allowed in cumulative_eur values"
                    )
        return value
