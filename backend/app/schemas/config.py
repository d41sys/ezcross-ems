from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

from app.schemas._validators import (
    STRICT_REQUEST_CONFIG,
    FiniteJsonDict,
    FiniteJsonValue,
)

ConfigScope = Literal["global", "workspace", "environment"]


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
    model_config = STRICT_REQUEST_CONFIG

    value_json: FiniteJsonValue
    description: str | None = None
    scope: ConfigScope = "global"
    scope_id: int | None = None

    @model_validator(mode="after")
    def validate_scope_id(self) -> Self:
        if self.scope == "global":
            if self.scope_id is not None:
                raise ValueError("scope_id must be null for global scope")
        elif self.scope_id is None or self.scope_id <= 0:
            raise ValueError(
                f"scope_id must be a positive integer for {self.scope!r} scope"
            )
        return self


class ScopedParameters(BaseModel):
    """Flat key → value map for a single scope (lec/building/asset).

    Used by the convenience endpoints under /lecs/{id}/parameters,
    /buildings/{id}/parameters, /assets/{id}/parameters.
    """

    model_config = STRICT_REQUEST_CONFIG

    parameters: FiniteJsonDict
