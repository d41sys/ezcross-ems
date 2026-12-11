import math
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _ensure_finite_nested(value: Any) -> Any:
    """Iteratively reject NaN/±Inf anywhere inside nested dict/list payloads."""
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError("Non-finite float values (NaN, Inf) are not allowed")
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


class NotificationCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    type: str = Field(min_length=1, max_length=50)
    title: str = Field(min_length=1, max_length=200)
    body: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    workspace_id: int | None = Field(default=None, ge=1)

    @field_validator("type", "title")
    @classmethod
    def required_string_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Value must not be blank")
        return v

    @field_validator("metadata")
    @classmethod
    def validate_finite_metadata(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    user_id: int
    workspace_id: int | None
    type: str
    title: str
    body: str | None
    metadata: dict[str, Any]
    read: bool
    created_at: datetime

    @field_validator("metadata")
    @classmethod
    def validate_finite_metadata(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v


class NotificationUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    read: bool | None = None


class UnreadCountOut(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    count: int = Field(ge=0)
