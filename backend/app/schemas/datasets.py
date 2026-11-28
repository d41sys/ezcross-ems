from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.enums import DatasetCategory, FileType


class DatasetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    file_type: FileType
    category: DatasetCategory
    file_size_bytes: int
    row_count: int | None
    metadata_: dict[str, Any] | None
    tags: list[str]
    uploaded_by: int
    created_at: datetime
    updated_at: datetime


class DatasetPreviewResponse(BaseModel):
    id: int
    name: str
    columns: list[str]
    rows: list[dict[str, str]]
    total_rows: int | None
