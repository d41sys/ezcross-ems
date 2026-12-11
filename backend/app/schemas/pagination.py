"""Generic pagination schema for list endpoints."""

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_PAGE_LIMIT = 1000


def _ensure_finite_nested(value: Any) -> Any:
    """Iteratively reject NaN/±Inf anywhere inside nested payload items."""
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


class PaginatedResponse[T](BaseModel):
    """Paginated list response wrapper.

    Usage in endpoints:
        @router.get("", response_model=PaginatedResponse[AssetResponse])
        async def list_assets(skip: int = 0, limit: int = 50): ...
    """

    model_config = ConfigDict(allow_inf_nan=False)

    items: list[T]
    total: int = Field(ge=0)
    skip: int = Field(ge=0)
    limit: int = Field(ge=1, le=MAX_PAGE_LIMIT)
    has_more: bool

    @field_validator("items")
    @classmethod
    def validate_finite_items(cls, v: list[Any]) -> list[Any]:
        _ensure_finite_nested(v)
        return v
