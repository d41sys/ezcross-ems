from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

from app.models.enums import DatasetCategory, FileType
from app.schemas.library import (
    DatasetInspectRead,
    DatasetReferenceRead,
    DatasetVersionRead,
)


class DatasetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    file_type: FileType
    category: DatasetCategory
    file_path: str
    file_size_bytes: int
    row_count: int | None
    metadata_: dict[str, Any] | None
    tags: list[str]
    uploaded_by: int
    created_at: datetime
    updated_at: datetime
    version: int = 1
    content_hash: str | None = None
    deduplicated: bool = False
    previous_version_id: int | None = None

    @model_validator(mode="after")
    def _populate_version_fields(self) -> DatasetResponse:
        meta = self.metadata_ or {}
        if self.content_hash is None and isinstance(meta.get("content_hash"), str):
            self.content_hash = meta["content_hash"]
        if isinstance(meta.get("version"), int):
            self.version = meta["version"]
        if isinstance(meta.get("deduplicated"), bool):
            self.deduplicated = meta["deduplicated"]
        if self.previous_version_id is None and isinstance(
            meta.get("previous_version_id"), int
        ):
            self.previous_version_id = meta["previous_version_id"]
        return self


class DatasetPreviewResponse(BaseModel):
    id: int
    name: str
    columns: list[str]
    rows: list[dict[str, str]]
    total_rows: int | None


__all__ = [
    "DatasetInspectRead",
    "DatasetPreviewResponse",
    "DatasetReferenceRead",
    "DatasetResponse",
    "DatasetVersionRead",
]
