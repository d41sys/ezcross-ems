"""Pydantic v2 schemas for ETSI GS CIM 009 NGSI-LD interoperability endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _ensure_non_blank(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("Value must not be blank")
    return stripped


class NgsiLdValidationIssue(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    code: str
    path: str
    message: str


class NgsiLdValidationResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    valid: bool
    errors: list[NgsiLdValidationIssue] = Field(default_factory=list)
    warnings: list[NgsiLdValidationIssue] = Field(default_factory=list)
    entity_count: int = 0
    entity_types: dict[str, int] = Field(default_factory=dict)


class NgsiLdValidateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    bundle: dict[str, Any]


class NgsiLdExportResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    environment_name: str
    entity_count: int
    entity_types: dict[str, int]
    bundle: dict[str, Any]


class NgsiLdImportRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    bundle: dict[str, Any]
    workspace_id: int | None = Field(default=None, ge=1)
    name_override: str | None = Field(default=None, min_length=1, max_length=255)

    @field_validator("name_override")
    @classmethod
    def _validate_name_override(cls, value: str | None) -> str | None:
        return None if value is None else _ensure_non_blank(value)


class NgsiLdImportResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    name: str
    country: str
    buildings_created: int
    assets_created: int
    warnings: list[str] = Field(default_factory=list)


class NgsiLdPushRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    broker_url: str | None = Field(default=None, max_length=512)
    tenant: str | None = Field(default=None, max_length=128)

    @field_validator("broker_url", "tenant")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class NgsiLdPushResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    broker_url: str
    tenant: str | None = None
    status_code: int
    upserted_count: int
    entity_ids: list[str] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)


class NgsiLdTemporalQueryRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    broker_url: str | None = Field(default=None, max_length=512)
    entity_id: str = Field(..., min_length=1, max_length=512)
    attribute: str = Field(..., min_length=1, max_length=256)
    start_date: str = Field(..., min_length=1, max_length=64)
    end_date: str = Field(..., min_length=1, max_length=64)
    tenant: str | None = Field(default=None, max_length=128)

    @field_validator("entity_id", "attribute", "start_date", "end_date")
    @classmethod
    def _required_non_blank(cls, value: str) -> str:
        return _ensure_non_blank(value)

    @field_validator("broker_url", "tenant")
    @classmethod
    def _optional_trimmed(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class NgsiLdTemporalPoint(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    timestamp: str
    value: float


class NgsiLdTemporalQueryResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    broker_url: str
    entity_id: str
    attribute: str
    tenant: str | None = None
    point_count: int
    start: str | None = None
    end: str | None = None
    points: list[NgsiLdTemporalPoint] = Field(default_factory=list)
