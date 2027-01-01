from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas._validators import (
    STRICT_REQUEST_CONFIG,
    FiniteJsonDict,
    NonBlankStr,
)


class EnvironmentCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    environment_type: Literal["BUILDING", "LEC"] = "LEC"
    country: Literal["NL", "SE", "BE"] = "NL"
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)


class EnvironmentCopy(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr = Field(min_length=1, max_length=200)


class EnvironmentUpdate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    environment_type: Literal["BUILDING", "LEC"] | None = None
    status: Literal["DRAFT", "PUBLISHED"] | None = None
    country: Literal["NL", "SE", "BE"] | None = None
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    metadata: FiniteJsonDict | None = None


class EnvironmentResponse(BaseModel):
    id: int
    name: str
    description: str | None
    environment_type: str
    status: str
    country: str
    latitude: float | None
    longitude: float | None
    metadata: dict[str, Any] | None = Field(
        default=None,
        validation_alias="metadata_",
        serialization_alias="metadata",
    )
    user_id: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class EnvironmentListItem(EnvironmentResponse):
    """An environment as the list of them shows it."""

    experiment_count: int

    @classmethod
    def from_environment(
        cls, environment: object, experiment_count: int
    ) -> "EnvironmentListItem":
        base = EnvironmentResponse.model_validate(environment)
        return cls(**base.model_dump(), experiment_count=experiment_count)


class EnvironmentFileUploadResponse(BaseModel):
    """Response returned after a successful file upload."""

    fileName: str
    filePath: str
    category: str
    uploadedAt: str


class EnvironmentFileListResponse(BaseModel):
    """Response containing list of uploaded files for an environment."""

    files: list[EnvironmentFileUploadResponse]


# Map-required rules:
#   LEC      → True  (spatial layout matters for LEC planning)
#   BUILDING → False (single building, map is optional)
_MAP_REQUIRED: dict[str, bool] = {
    "LEC": True,
    "BUILDING": False,
}


class EnvironmentDetailResponse(EnvironmentResponse):
    """Extends EnvironmentResponse with computed fields for GET /environments/{id}."""

    map_required: bool

    @classmethod
    def from_environment(cls, environment: object) -> "EnvironmentDetailResponse":
        base = EnvironmentResponse.model_validate(environment)
        environment_type_key = str(base.environment_type).split(".")[-1]
        return cls(
            **base.model_dump(),
            map_required=_MAP_REQUIRED.get(environment_type_key, False),
        )
