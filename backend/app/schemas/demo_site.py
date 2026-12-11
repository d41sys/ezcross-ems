from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _validate_finite_payload(value: Any) -> Any:
    """Iteratively reject NaN/±Inf floats anywhere inside arbitrary payloads."""
    if value is None:
        return value
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError(
                    "Payload must not contain NaN or infinite float values"
                )
        elif isinstance(current, dict):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, (list, tuple, set, frozenset)):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current)
    return value


class DemoSiteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    name: str = Field(min_length=1)
    country: str = Field(min_length=1)
    city: str = Field(min_length=1)
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    site_type: str = Field(min_length=1)
    description: str | None
    assets: list[dict[str, Any]] | None
    kpis: dict[str, Any] | None

    @field_validator("name", "country", "city", "site_type")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value must not be empty or whitespace-only")
        return value

    @field_validator("id", "latitude", "longitude", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean value is not allowed for numeric fields")
        return value

    @field_validator("assets", "kpis")
    @classmethod
    def _finite_payloads(cls, value: Any) -> Any:
        return _validate_finite_payload(value)
