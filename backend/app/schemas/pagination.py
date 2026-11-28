"""Generic pagination schema for list endpoints."""

from typing import TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class PaginatedResponse[T](BaseModel):
    """Paginated list response wrapper.

    Usage in endpoints:
        @router.get("", response_model=PaginatedResponse[AssetResponse])
        async def list_assets(skip: int = 0, limit: int = 50): ...
    """

    items: list[T]
    total: int
    skip: int
    limit: int
    has_more: bool
