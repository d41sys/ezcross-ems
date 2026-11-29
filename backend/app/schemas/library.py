from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    DatasetCategory,
    FileType,
    ReferenceType,
    SimulationStatus,
)

# ── Datasets ──────────────────────────────────────────────────────────────────


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    file_type: FileType
    category: DatasetCategory
    tags: list[str] = []


class DatasetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int | None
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


class DatasetPreviewRow(BaseModel):
    """One row of a CSV preview, represented as a dict of column→value."""

    data: dict[str, str]


class DatasetReadWithPreview(DatasetRead):
    preview_rows: list[dict[str, str]] | None = None
    preview_columns: list[str] | None = None


# ── References ────────────────────────────────────────────────────────────────


class ReferenceCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str | None = None
    ref_type: ReferenceType
    url: str | None = None
    authors: str | None = None
    year: int | None = Field(default=None, ge=1900, le=2100)
    doi: str | None = None
    tags: list[str] = []


class ReferenceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    title: str
    description: str | None
    ref_type: ReferenceType
    url: str | None
    file_path: str | None
    authors: str | None
    year: int | None
    doi: str | None
    tags: list[str]
    created_by: int
    created_at: datetime
    updated_at: datetime


class ReferenceUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    ref_type: ReferenceType | None = None
    url: str | None = None
    authors: str | None = None
    year: int | None = Field(default=None, ge=1900, le=2100)
    doi: str | None = None
    tags: list[str] | None = None


class ReferenceSearchRequest(BaseModel):
    """Query for ``POST /library/references/search``."""

    query: str = Field(min_length=1, max_length=2000)
    max_tokens: int | None = Field(
        default=None,
        ge=1000,
        le=64000,
        description="Token budget for the returned text (36 000 if omitted)",
    )
    workspace_id: int | None = Field(
        default=None,
        description="Search this workspace only (default: all of the user's)",
    )
    compare: bool = Field(
        default=False,
        description="The question compares or surveys several papers: long papers "
        "are cut to their best-matching part so that more papers fit",
    )
    reference_id: int | None = Field(
        default=None,
        description="Search inside this paper only (a `reference_id` from "
        "`also_matched`)",
    )


class ReferenceSearchHit(BaseModel):
    """One uploaded paper of the result, with the fields a citation needs."""

    reference_id: int
    workspace_id: int
    title: str
    authors: str | None
    year: int | None
    doi: str | None
    url: str | None
    pages: str | None = Field(description='Pages of `text` in the file, e.g. "3-7"')
    text: str = Field(description="The paper, or the matching part of a long one")


class ReferenceMatch(BaseModel):
    """A paper that matched but did not fit the token budget: no text."""

    reference_id: int
    workspace_id: int
    title: str
    authors: str | None
    year: int | None
    pages: str | None = Field(description="Pages of its best-matching part")


class ReferenceSearchResponse(BaseModel):
    """Result of ``POST /library/references/search``, best match first."""

    query: str
    retriever: str | None = Field(description="null when no file could be searched")
    estimated_tokens: int
    papers: list[ReferenceSearchHit]
    also_matched: list[ReferenceMatch] = Field(
        default_factory=list,
        description="Papers that also matched but did not fit; search again with "
        "their `reference_id` to read one",
    )


# ── Simulations library ───────────────────────────────────────────────────────


class SimulationRunLibraryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    environment_id: int
    environment_name: str
    algorithm: str
    status: SimulationStatus
    result_summary: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime
