"""Library service: content-addressed dataset storage, versioning, inspection, and safe removal."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dataset import Dataset
from app.models.enums import DatasetCategory, FileType, WorkspaceRole
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.models.forecast_task import ForecastTask
from app.models.workspace import WorkspaceMember
from app.repositories import dataset_repository
from app.schemas.library import (
    DatasetCreate,
    DatasetInspectRead,
    DatasetReferenceRead,
    DatasetVersionRead,
)
from app.services import workspace_service
from app.services.dataset_validation import (
    DatasetValidationError,
    validate_dataset_frame,
)

logger = logging.getLogger(__name__)

UPLOAD_DIR = Path(os.getenv("DIGIRES_UPLOAD_DIR", "./uploads"))
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
UPLOAD_CHUNK_SIZE = 65_536  # 64 KiB
_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,15}$")


async def read_bounded_upload(
    file: UploadFile,
    *,
    max_bytes: int = MAX_FILE_SIZE,
    chunk_size: int = UPLOAD_CHUNK_SIZE,
) -> bytes:
    """Read *file* in bounded chunks, aborting immediately if *max_bytes* is exceeded."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="File exceeds the 50 MB upload limit",
            )
        chunks.append(chunk)
    return b"".join(chunks)


class LibraryService:
    @staticmethod
    def _parse_datetime(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    @staticmethod
    def _infer_resolution_minutes(
        rows: list[dict[str, str]], date_col: str
    ) -> int | None:
        parsed = [
            parsed_at
            for row in rows[:10]
            if (parsed_at := LibraryService._parse_datetime(row.get(date_col)))
            is not None
        ]
        deltas = [
            int((right - left).total_seconds() // 60)
            for left, right in zip(parsed, parsed[1:], strict=False)
            if right > left
        ]
        if not deltas:
            return None
        return sorted(deltas)[len(deltas) // 2]

    @staticmethod
    def parse_tags(raw_tags: str) -> list[str]:
        """Parse a JSON-encoded list of tag strings, falling back to an empty list."""
        try:
            parsed: Any = json.loads(raw_tags) if raw_tags.strip() else []
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
        except (json.JSONDecodeError, ValueError):
            pass
        return []

    @staticmethod
    def infer_file_type(filename: str | None) -> FileType:
        """Infer FileType from a filename extension, defaulting to CSV."""
        ext = Path(filename or "upload").suffix.upper().lstrip(".")
        try:
            return FileType(ext if ext in ("CSV", "EXCEL", "JSON") else "CSV")
        except ValueError:
            return FileType.CSV

    @staticmethod
    def compute_content_hash(content: bytes) -> str:
        """Return the SHA-256 hex digest for raw file bytes."""
        return hashlib.sha256(content).hexdigest()

    @staticmethod
    def sanitize_extension(
        filename: str | None, file_type: FileType | None = None
    ) -> str:
        """Return a safe lowercase file extension (e.g. '.csv') for blob naming."""
        raw_ext = Path(filename or "").suffix.lower()
        if _SAFE_EXT_RE.match(raw_ext):
            return raw_ext
        if file_type == FileType.CSV:
            return ".csv"
        if file_type == FileType.JSON:
            return ".json"
        if file_type == FileType.EXCEL:
            return ".xlsx"
        return ""

    @staticmethod
    def resolve_upload_path(relative_path: str) -> Path:
        """Resolve *relative_path* strictly inside ``UPLOAD_DIR``."""
        base = UPLOAD_DIR.resolve()
        target = (UPLOAD_DIR / relative_path).resolve()
        if target != base and not target.is_relative_to(base):
            raise ValueError("Invalid dataset file path outside upload root")
        return target

    @staticmethod
    def get_dataset_upload_path(workspace_id: int) -> Path:
        """Return (and create) the per-workspace dataset directory."""
        path = UPLOAD_DIR / str(workspace_id) / "datasets"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def get_reference_upload_path(workspace_id: int) -> Path:
        """Return (and create) the per-workspace reference directory."""
        path = UPLOAD_DIR / str(workspace_id) / "references"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def get_blob_storage_path(
        content_hash: str,
        *,
        ext: str,
        workspace_id: int | None,
        user_id: int,
    ) -> Path:
        """Return the deterministic content-addressed blob path for a dataset."""
        prefix = content_hash[:2]
        if workspace_id is not None:
            return (
                UPLOAD_DIR
                / str(workspace_id)
                / "blobs"
                / prefix
                / f"{content_hash}{ext}"
            )
        return (
            UPLOAD_DIR
            / "users"
            / str(user_id)
            / "blobs"
            / prefix
            / f"{content_hash}{ext}"
        )

    @staticmethod
    def save_content_addressed_blob(
        content: bytes,
        *,
        filename: str | None,
        file_type: FileType,
        workspace_id: int | None,
        user_id: int,
        existing_file_path: str | None = None,
    ) -> tuple[str, Path, str, bool]:
        """Store *content* under a content-addressed blob path without copying duplicates.

        Returns ``(relative_path, full_path, content_hash, deduplicated)``.
        When *existing_file_path* (or the deterministic blob path) already exists on
        disk, no second physical file is written and ``deduplicated`` is ``True``.
        """
        content_hash = LibraryService.compute_content_hash(content)

        if existing_file_path:
            existing_full = LibraryService.resolve_upload_path(existing_file_path)
            if existing_full.exists():
                return existing_file_path, existing_full, content_hash, True

        ext = LibraryService.sanitize_extension(filename, file_type)
        blob_path = LibraryService.get_blob_storage_path(
            content_hash,
            ext=ext,
            workspace_id=workspace_id,
            user_id=user_id,
        )
        relative_path = str(blob_path.relative_to(UPLOAD_DIR))

        if blob_path.exists():
            return relative_path, blob_path, content_hash, True

        blob_path.parent.mkdir(parents=True, exist_ok=True)
        blob_path.write_bytes(content)
        return relative_path, blob_path, content_hash, False

    @staticmethod
    async def save_uploaded_file(
        upload_file: UploadFile,
        dest_dir: Path,
        content: bytes | None = None,
    ) -> tuple[str, int]:
        """Persist *upload_file* to *dest_dir*.

        If *content* is supplied (already read by the caller for size-checking)
        it is written directly so the file doesn't have to be read twice.

        Returns ``(relative_path_from_UPLOAD_DIR, size_bytes)``.
        """
        original_name = upload_file.filename or "upload"
        safe_name = f"{uuid.uuid4().hex}_{Path(original_name).name}"
        dest_path = dest_dir / safe_name

        if content is None:
            content = await upload_file.read()

        await asyncio.to_thread(dest_path.write_bytes, content)

        relative_path = str(dest_path.relative_to(UPLOAD_DIR))
        return relative_path, len(content)

    @staticmethod
    def count_csv_rows(file_path: Path) -> int | None:
        """Count data rows in a CSV file (header row excluded)."""
        try:
            with open(file_path, newline="", encoding="utf-8-sig") as f:
                total = sum(1 for _ in csv.reader(f))
            return max(total - 1, 0)  # subtract header
        except Exception:
            return None

    @staticmethod
    def extract_csv_metadata(file_path: Path) -> dict[str, Any] | None:
        """Extract column names and optional first/last timestamps from a CSV."""
        try:
            with open(file_path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                columns = list(reader.fieldnames or [])
                if not columns:
                    return None

                rows = list(reader)
                metadata: dict[str, Any] = {"columns": columns}

                if rows:
                    # Heuristically locate a date/time column
                    date_col: str | None = next(
                        (
                            c
                            for c in columns
                            if any(
                                kw in c.lower()
                                for kw in ("date", "time", "timestamp", "datetime")
                            )
                        ),
                        None,
                    )
                    if date_col:
                        metadata["first_date"] = rows[0].get(date_col)
                        metadata["last_date"] = rows[-1].get(date_col)
                        resolution = LibraryService._infer_resolution_minutes(
                            rows, date_col
                        )
                        if resolution is not None:
                            metadata["resolution_minutes"] = resolution

                return metadata
        except Exception:
            return None

    @staticmethod
    def read_csv_preview(
        file_path: Path, max_rows: int = 50
    ) -> tuple[list[str], list[dict[str, str]]]:
        """Return ``(columns, first_N_rows)`` from a CSV file."""
        try:
            with open(file_path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                columns = list(reader.fieldnames or [])
                rows: list[dict[str, str]] = []
                for _, row in zip(range(max_rows), reader):
                    rows.append({k: (v or "") for k, v in row.items() if k})
            return columns, rows
        except Exception:
            return [], []

    @staticmethod
    def get_dataset_version(dataset: Dataset) -> int:
        """Return the 1-based dataset version recorded in metadata (default 1)."""
        meta = dataset.metadata_ or {}
        version = meta.get("version")
        return version if isinstance(version, int) and version >= 1 else 1

    @staticmethod
    def get_content_hash(dataset: Dataset) -> str | None:
        """Return the SHA-256 content hash recorded in metadata, if any."""
        meta = dataset.metadata_ or {}
        value = meta.get("content_hash")
        return value if isinstance(value, str) else None

    @staticmethod
    def build_dataset_provenance(dataset: Dataset) -> dict[str, Any]:
        """Build an immutable provenance snapshot for runs using *dataset*."""
        return {
            "dataset_id": dataset.id,
            "name": dataset.name,
            "version": LibraryService.get_dataset_version(dataset),
            "content_hash": LibraryService.get_content_hash(dataset),
            "file_path": dataset.file_path,
        }

    @staticmethod
    def to_version_read(dataset: Dataset) -> DatasetVersionRead:
        """Serialize a Dataset ORM instance into a DatasetVersionRead entry."""
        meta = dataset.metadata_ or {}
        prev_id = meta.get("previous_version_id")
        return DatasetVersionRead(
            id=dataset.id,
            name=dataset.name,
            version=LibraryService.get_dataset_version(dataset),
            content_hash=LibraryService.get_content_hash(dataset),
            file_path=dataset.file_path,
            file_size_bytes=dataset.file_size_bytes,
            row_count=dataset.row_count,
            deduplicated=bool(meta.get("deduplicated", False)),
            previous_version_id=prev_id if isinstance(prev_id, int) else None,
            uploaded_by=dataset.uploaded_by,
            created_at=dataset.created_at,
        )

    @staticmethod
    async def upload_dataset(
        db: AsyncSession,
        *,
        content: bytes,
        filename: str | None,
        name: str,
        description: str | None,
        file_type: FileType,
        category: DatasetCategory,
        tags: list[str],
        uploaded_by: int,
        workspace_id: int | None,
        validate_csv: bool = False,
        extra_metadata: dict[str, Any] | None = None,
    ) -> Dataset:
        """Upload a dataset with content-addressed deduplication and version lineage."""
        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="File exceeds the 50 MB upload limit",
            )

        content_hash = LibraryService.compute_content_hash(content)
        existing_match = await dataset_repository.find_by_content_hash(
            db,
            content_hash=content_hash,
            workspace_id=workspace_id,
            uploaded_by=uploaded_by,
        )

        relative_path, full_path, content_hash, deduplicated = await asyncio.to_thread(
            LibraryService.save_content_addressed_blob,
            content,
            filename=filename,
            file_type=file_type,
            workspace_id=workspace_id,
            user_id=uploaded_by,
            existing_file_path=(
                existing_match.file_path if existing_match is not None else None
            ),
        )

        row_count: int | None = None
        metadata_: dict[str, Any] = {}
        if file_type == FileType.CSV:

            def _inspect_uploaded_csv(
                path: Path,
            ) -> tuple[int | None, dict[str, Any] | None, dict[str, Any], str | None]:
                rows = LibraryService.count_csv_rows(path)
                meta = LibraryService.extract_csv_metadata(path)
                try:
                    return rows, meta, validate_dataset_frame(path), None
                except DatasetValidationError as err:
                    return rows, meta, {"ok": False, "warnings": [str(err)]}, str(err)

            row_count, extracted, validation, validation_err = await asyncio.to_thread(
                _inspect_uploaded_csv, full_path
            )
            if extracted:
                metadata_.update(extracted)
            if validation_err is not None and validate_csv:
                if not deduplicated:
                    await asyncio.to_thread(full_path.unlink, True)
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=validation_err,
                )
            metadata_["validation"] = validation

        existing_versions = await dataset_repository.list_versions_by_name(
            db,
            name=name,
            workspace_id=workspace_id,
            uploaded_by=uploaded_by,
        )
        if existing_versions:
            latest = max(
                existing_versions,
                key=lambda item: (LibraryService.get_dataset_version(item), item.id),
            )
            version = LibraryService.get_dataset_version(latest) + 1
            previous_version_id: int | None = latest.id
        else:
            version = 1
            previous_version_id = None

        if extra_metadata:
            metadata_.update(extra_metadata)

        metadata_.update(
            {
                "content_hash": content_hash,
                "version": version,
                "previous_version_id": previous_version_id,
                "deduplicated": deduplicated,
                "original_filename": Path(filename or "upload").name,
            }
        )

        data = DatasetCreate(
            name=name,
            description=description,
            file_type=file_type,
            category=category,
            tags=tags,
        )
        return await dataset_repository.create(
            db,
            workspace_id=workspace_id,
            data=data,
            uploaded_by=uploaded_by,
            file_path=relative_path,
            file_size_bytes=len(content),
            row_count=row_count,
            metadata_=metadata_,
        )

    @staticmethod
    async def list_dataset_versions(
        db: AsyncSession,
        dataset: Dataset,
    ) -> list[DatasetVersionRead]:
        """Return all versions belonging to *dataset*'s logical family in order."""
        rows = await dataset_repository.list_versions_by_name(
            db,
            name=dataset.name,
            workspace_id=dataset.workspace_id,
            uploaded_by=dataset.uploaded_by,
        )
        ordered = sorted(
            rows, key=lambda item: (LibraryService.get_dataset_version(item), item.id)
        )
        return [LibraryService.to_version_read(item) for item in ordered]

    @staticmethod
    async def find_dataset_references(
        db: AsyncSession,
        *,
        dataset_id: int,
        workspace_id: int | None = None,
        owner_id: int | None = None,
    ) -> list[DatasetReferenceRead]:
        """Find active entities referencing *dataset_id* across tasks, runs, schedules."""
        refs: list[DatasetReferenceRead] = []
        seen_keys: set[tuple[str, int]] = set()
        referencing_task_ids: set[int] = set()

        # 1. Forecast tasks referencing this dataset
        task_result = await db.execute(
            select(ForecastTask).where(ForecastTask.dataset_id == dataset_id)
        )
        for task in task_result.scalars().all():
            referencing_task_ids.add(task.id)
            key = ("forecast_task", task.id)
            if key not in seen_keys:
                seen_keys.add(key)
                refs.append(
                    DatasetReferenceRead(
                        entity_type="forecast_task",
                        entity_id=task.id,
                        name=task.name,
                        status=task.forecast_type,
                    )
                )

        # 2. Experiments referencing this dataset directly
        exp_result = await db.execute(
            select(Experiment).where(Experiment.dataset_id == dataset_id)
        )
        for exp in exp_result.scalars().all():
            key = ("experiment", exp.id)
            if key not in seen_keys:
                seen_keys.add(key)
                status_str = (
                    exp.status.value
                    if hasattr(exp.status, "value")
                    else str(exp.status)
                )
                refs.append(
                    DatasetReferenceRead(
                        entity_type="experiment",
                        entity_id=exp.id,
                        name=exp.name,
                        status=status_str,
                    )
                )

        workspace_member_ids = (
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == workspace_id
            )
            if workspace_id is not None
            else None
        )

        # 3. Experiments referencing this dataset via role-based time_series_inputs
        ts_stmt = select(Experiment)
        if workspace_id is not None and workspace_member_ids is not None:
            ts_stmt = ts_stmt.where(
                or_(
                    Experiment.workspace_id == workspace_id,
                    Experiment.created_by.in_(workspace_member_ids),
                )
            )
        elif owner_id is not None:
            ts_stmt = ts_stmt.where(Experiment.created_by == owner_id)

        ts_result = await db.execute(ts_stmt)
        for exp in ts_result.scalars().all():
            key = ("experiment", exp.id)
            if key in seen_keys:
                continue
            inputs = exp.time_series_inputs or []
            if any(
                isinstance(item, dict) and item.get("dataset_id") == dataset_id
                for item in inputs
            ):
                seen_keys.add(key)
                status_str = (
                    exp.status.value
                    if hasattr(exp.status, "value")
                    else str(exp.status)
                )
                refs.append(
                    DatasetReferenceRead(
                        entity_type="experiment",
                        entity_id=exp.id,
                        name=exp.name,
                        status=status_str,
                    )
                )

        # 4. Experiment schedules referencing this dataset in template_config
        sched_stmt = select(ExperimentSchedule)
        if workspace_id is not None and workspace_member_ids is not None:
            sched_stmt = sched_stmt.where(
                ExperimentSchedule.owner_id.in_(workspace_member_ids)
            )
        elif owner_id is not None:
            sched_stmt = sched_stmt.where(ExperimentSchedule.owner_id == owner_id)
        sched_result = await db.execute(sched_stmt)
        for sched in sched_result.scalars().all():
            cfg = sched.template_config or {}
            cfg_inputs = cfg.get("time_series_inputs") or []
            uses_dataset = (
                cfg.get("dataset_id") == dataset_id
                or any(
                    isinstance(item, dict) and item.get("dataset_id") == dataset_id
                    for item in cfg_inputs
                )
                or (
                    sched.forecast_task_id is not None
                    and sched.forecast_task_id in referencing_task_ids
                )
            )
            if uses_dataset:
                key = ("experiment_schedule", sched.id)
                if key not in seen_keys:
                    seen_keys.add(key)
                    refs.append(
                        DatasetReferenceRead(
                            entity_type="experiment_schedule",
                            entity_id=sched.id,
                            name=sched.name,
                            status="enabled" if sched.enabled else "disabled",
                        )
                    )

        return refs

    @staticmethod
    async def inspect_dataset(
        db: AsyncSession,
        dataset: Dataset,
        *,
        sample_rows: int = 20,
    ) -> DatasetInspectRead:
        """Inspect a dataset's version, hash, schema, sample rows, validation, and usage."""
        meta = dataset.metadata_ or {}
        versions = await LibraryService.list_dataset_versions(db, dataset)
        references = await LibraryService.find_dataset_references(
            db,
            dataset_id=dataset.id,
            workspace_id=dataset.workspace_id,
            owner_id=dataset.uploaded_by,
        )

        columns: list[str] = [str(col) for col in (meta.get("columns") or [])]
        preview_rows: list[dict[str, str]] = []
        if dataset.file_type == FileType.CSV:
            try:
                full_path = LibraryService.resolve_upload_path(dataset.file_path)
                if full_path.exists():
                    preview_cols, preview_rows = LibraryService.read_csv_preview(
                        full_path, max_rows=min(max(sample_rows, 1), 500)
                    )
                    if preview_cols:
                        columns = preview_cols
            except ValueError:
                logger.warning(
                    "Skipping preview for dataset %d due to invalid path %r",
                    dataset.id,
                    dataset.file_path,
                )

        prev_id = meta.get("previous_version_id")
        validation = meta.get("validation")
        return DatasetInspectRead(
            id=dataset.id,
            workspace_id=dataset.workspace_id,
            name=dataset.name,
            description=dataset.description,
            file_type=dataset.file_type,
            category=dataset.category,
            version=LibraryService.get_dataset_version(dataset),
            content_hash=LibraryService.get_content_hash(dataset),
            file_path=dataset.file_path,
            file_size_bytes=dataset.file_size_bytes,
            row_count=dataset.row_count,
            deduplicated=bool(meta.get("deduplicated", False)),
            previous_version_id=prev_id if isinstance(prev_id, int) else None,
            version_count=max(len(versions), 1),
            columns=columns,
            sample_rows=preview_rows,
            validation=validation if isinstance(validation, dict) else None,
            in_use_by=references,
            tags=[str(t) for t in (dataset.tags or [])],
            uploaded_by=dataset.uploaded_by,
            created_at=dataset.created_at,
            updated_at=dataset.updated_at,
        )

    @staticmethod
    async def delete_dataset(
        db: AsyncSession,
        dataset: Dataset,
        *,
        force: bool = False,
    ) -> None:
        """Delete *dataset* if unused (or when *force=True*) with ref-counted blob cleanup."""
        references = await LibraryService.find_dataset_references(
            db,
            dataset_id=dataset.id,
            workspace_id=dataset.workspace_id,
            owner_id=dataset.uploaded_by,
        )
        if references and not force:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": (
                        f"Dataset {dataset.id} ('{dataset.name}') is referenced by "
                        f"{len(references)} active item(s). Pass force=true to remove it."
                    ),
                    "dataset_id": dataset.id,
                    "references": [ref.model_dump() for ref in references],
                },
            )

        if references and force:
            logger.warning(
                "Force-deleting dataset %d ('%s') despite %d active reference(s)",
                dataset.id,
                dataset.name,
                len(references),
            )
            # Detach ForecastTask references cleanly in session before deleting
            ft_result = await db.execute(
                select(ForecastTask).where(ForecastTask.dataset_id == dataset.id)
            )
            for task in ft_result.scalars().all():
                task.dataset_id = None

        file_path = dataset.file_path
        remaining_file_refs = await dataset_repository.count_by_file_path(
            db, file_path, exclude_id=dataset.id
        )
        await dataset_repository.delete_record(db, dataset)

        if remaining_file_refs == 0:
            try:
                full_path = LibraryService.resolve_upload_path(file_path)
                full_path.unlink(missing_ok=True)
            except Exception:
                logger.exception("Failed to unlink dataset file %s", file_path)
        else:
            logger.info(
                "Retaining shared blob %s (%d remaining dataset reference(s))",
                file_path,
                remaining_file_refs,
            )

    @staticmethod
    async def list_datasets_for_user(
        db: AsyncSession,
        user_id: int,
    ) -> list[Dataset]:
        """List personal datasets and workspace datasets from active memberships."""
        return await dataset_repository.list_for_user(db, user_id)

    @staticmethod
    async def _get_workspace_membership(
        db: AsyncSession,
        workspace_id: int,
        user_id: int,
    ) -> WorkspaceMember | None:
        member_result = await db.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == user_id,
            )
        )
        return member_result.scalar_one_or_none()

    @staticmethod
    async def get_dataset_for_user(
        db: AsyncSession,
        *,
        dataset_id: int,
        user_id: int,
        required_workspace_role: WorkspaceRole = WorkspaceRole.VIEWER,
    ) -> Dataset:
        """Fetch *dataset_id* and enforce personal ownership or active workspace role.

        Workspace datasets (``workspace_id is not None``) always require an active
        ``WorkspaceMember`` row with at least *required_workspace_role*; original
        ``uploaded_by`` never bypasses membership removal or role downgrade.
        """
        dataset = await dataset_repository.get_by_id(db, dataset_id)
        if dataset is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Dataset not found",
            )
        if dataset.workspace_id is not None:
            member = await LibraryService._get_workspace_membership(
                db, dataset.workspace_id, user_id
            )
            if member is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Not authorized to access this dataset",
                )
            workspace_service.check_permission(member, required_workspace_role)
            return dataset

        if dataset.uploaded_by != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not your dataset",
            )
        return dataset

    @staticmethod
    async def _user_can_access_dataset(
        db: AsyncSession,
        dataset: Dataset,
        user_id: int,
    ) -> bool:
        if dataset.workspace_id is not None:
            return (
                await LibraryService._get_workspace_membership(
                    db, dataset.workspace_id, user_id
                )
                is not None
            )
        return dataset.uploaded_by == user_id

    @staticmethod
    async def resolve_dataset_provenance_for_run(
        db: AsyncSession,
        *,
        dataset_id: int | None,
        time_series_inputs: list[dict[str, Any]] | None = None,
        user_id: int,
        strict_missing: bool = False,
    ) -> dict[str, Any] | None:
        """Resolve dataset provenance for an experiment/run and enforce access control.

        Returns a dict containing ``dataset_provenance`` (when primary *dataset_id*
        resolves) and/or ``time_series_provenance`` (for role-based inputs), or
        ``None`` when no dataset records were resolved.
        """
        provenance_block: dict[str, Any] = {}

        if dataset_id is not None:
            dataset = await dataset_repository.get_by_id(db, dataset_id)
            if dataset is None:
                if strict_missing:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Dataset not found",
                    )
            else:
                if not await LibraryService._user_can_access_dataset(
                    db, dataset, user_id
                ):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Not authorized to use this dataset",
                    )
                prov = LibraryService.build_dataset_provenance(dataset)
                provenance_block["dataset_provenance"] = prov
                provenance_block["dataset_version"] = prov["version"]
                provenance_block["dataset_content_hash"] = prov["content_hash"]

        if time_series_inputs:
            ts_provenance: list[dict[str, Any]] = []
            for item in time_series_inputs:
                ts_dataset_id = item.get("dataset_id")
                if ts_dataset_id is None:
                    continue
                ts_dataset = await dataset_repository.get_by_id(db, int(ts_dataset_id))
                if ts_dataset is None:
                    if strict_missing:
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Dataset {ts_dataset_id} not found",
                        )
                    continue
                if not await LibraryService._user_can_access_dataset(
                    db, ts_dataset, user_id
                ):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Not authorized to use this dataset",
                    )
                ts_provenance.append(
                    {
                        "role": item.get("role"),
                        **LibraryService.build_dataset_provenance(ts_dataset),
                    }
                )
            if ts_provenance:
                provenance_block["time_series_provenance"] = ts_provenance

        return provenance_block or None
