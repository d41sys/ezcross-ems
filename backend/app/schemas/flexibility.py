from __future__ import annotations

import math
import re
from datetime import date as dt_date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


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


class FlexHour(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    hour: int = Field(ge=0, le=23)
    flex_up_kw: float = Field(ge=0.0)
    flex_down_kw: float = Field(ge=0.0)
    breakdown: dict[str, Any] | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)

    @field_validator(
        "hour",
        "flex_up_kw",
        "flex_down_kw",
        "confidence",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("breakdown")
    @classmethod
    def _finite_breakdown(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        result: dict[str, Any] | None = _validate_finite_payload(value)
        return result


class FlexibilityResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    date: str = Field(min_length=1)  # ISO date string YYYY-MM-DD
    hours: list[FlexHour]
    total_flex_up_kw: float = Field(ge=0.0)
    total_flex_down_kw: float = Field(ge=0.0)

    @field_validator(
        "environment_id",
        "total_flex_up_kw",
        "total_flex_down_kw",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("date")
    @classmethod
    def _validate_iso_date(cls, value: str) -> str:
        if not value.strip() or not _ISO_DATE_RE.fullmatch(value):
            raise ValueError("date must be an ISO date string in YYYY-MM-DD format")
        try:
            dt_date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(
                "date must be a valid calendar date in YYYY-MM-DD format"
            ) from exc
        return value
