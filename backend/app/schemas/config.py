from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class ConfigParameterRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    scope: str
    scope_id: int | None
    key: str
    value_json: Any
    description: str | None
    updated_by: int | None
    updated_at: datetime


class ConfigParameterUpdate(BaseModel):
    value_json: Any
    description: str | None = None
    scope: str = "global"
    scope_id: int | None = None


class ScopedParameters(BaseModel):
    """Flat key → value map for a single scope (lec/building/asset).

    Used by the convenience endpoints under /lecs/{id}/parameters,
    /buildings/{id}/parameters, /assets/{id}/parameters.
    """

    parameters: dict[str, Any]
