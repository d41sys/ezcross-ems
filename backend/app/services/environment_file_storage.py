from __future__ import annotations

import csv
import io
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import gettempdir
from typing import Literal

from fastapi import HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.environment import Environment
from app.repositories.environment import get_environment, update_environment
from app.services.csv_parser import parse_demand_csv, parse_pv_generation_csv
from app.services.library_service import UPLOAD_DIR

StoredUploadKind = Literal["demand", "production", "building-parameter", "price"]

# Each environment keeps one file per category, always under the same name.
_STORED_SUFFIXES: dict[StoredUploadKind, str] = {
    "demand": "demand",
    "production": "production",
    "building-parameter": "building_parameters",
    "price": "day_ahead_price",
}
_MAX_FILE_SIZE = 50 * 1024 * 1024
_READ_CHUNK_SIZE = 64 * 1024
_MAX_FILENAME_LENGTH = 255
# The web server and the workers share the upload directory, and it outlives both.
_STORAGE_ROOT = UPLOAD_DIR.resolve() / "environment-files"
# Files uploaded before they were kept there. They are only read.
_OLD_STORAGE_ROOT = Path(gettempdir()) / "digires-environment-files"


def _validate_environment_id(environment_id: object) -> int:
    if (
        isinstance(environment_id, bool)
        or not isinstance(environment_id, int)
        or environment_id <= 0
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid environment_id: must be a positive integer.",
        )
    return environment_id


def _validate_category(category: object) -> StoredUploadKind:
    if not isinstance(category, str) or category not in _STORED_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported upload category: {category!r}.",
        )
    return category  # type: ignore[return-value]


def _validate_csv_upload(file: UploadFile) -> None:
    if file.content_type and file.content_type not in (
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type: {file.content_type}. Expected CSV.",
        )


async def _read_upload_bounded(upload: UploadFile, max_bytes: int) -> bytes:
    """Read upload payload in fixed chunks, aborting once ``max_bytes`` is exceeded."""
    buf = bytearray()
    while True:
        try:
            chunk = await upload.read(_READ_CHUNK_SIZE)
        except TypeError:
            chunk = await upload.read()
            if not chunk:
                break
            if len(buf) + len(chunk) > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="File too large. Maximum size is 50 MB.",
                )
            buf.extend(chunk)
            break

        if not chunk:
            break
        if len(buf) + len(chunk) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File too large. Maximum size is 50 MB.",
            )
        buf.extend(chunk)
    return bytes(buf)


def _sanitize_filename(raw_name: str | None, fallback: str) -> str:
    """Return a safe single-component filename stripped of paths and control chars."""
    if not raw_name:
        return fallback

    cleaned = "".join(ch for ch in raw_name if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    candidate = cleaned.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if candidate in {"", ".", ".."}:
        return fallback

    if len(candidate) > _MAX_FILENAME_LENGTH:
        suffix = PurePosixPath(candidate).suffix
        if suffix and len(suffix) < _MAX_FILENAME_LENGTH:
            stem = candidate[: _MAX_FILENAME_LENGTH - len(suffix)]
            candidate = f"{stem}{suffix}"
        else:
            candidate = candidate[:_MAX_FILENAME_LENGTH]
        candidate = candidate.strip()

    if candidate in {"", ".", ".."}:
        return fallback
    return candidate


def _stored_filename(environment_id: int, category: StoredUploadKind) -> str:
    return f"{environment_id}_{_STORED_SUFFIXES[category]}.csv"


def _validate_table_csv(content: bytes, label: str) -> None:
    """Validate that an upload is a non-empty, well-formed CSV with a header row."""
    if b"\x00" in content:
        raise ValueError(f"{label} CSV contains NUL bytes.")

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")

    text = text.lstrip("\ufeff")
    if not text.strip():
        raise ValueError(f"{label} CSV is empty.")

    first_line = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","

    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        raise ValueError(f"Invalid {label.lower()} CSV: {exc}") from exc

    if not rows or not any(cell.strip() for cell in rows[0]):
        raise ValueError(f"{label} CSV must have a non-empty header row.")

    data_rows = [row for row in rows[1:] if any(cell.strip() for cell in row)]
    if not data_rows:
        raise ValueError(f"{label} CSV must contain at least one non-empty data row.")


def _reject_symlink(path: Path, label: str) -> None:
    if path.is_symlink():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Refusing unsafe symlinked storage {label}.",
        )


def _ensure_private_directory(path: Path, label: str, *, parents: bool) -> None:
    _reject_symlink(path, label)
    if path.exists() and not path.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Storage {label} is not a directory.",
        )
    path.mkdir(parents=parents, exist_ok=True, mode=0o700)
    _reject_symlink(path, label)
    os.chmod(path, 0o700)


def _verify_directory_nofollow(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        dir_fd = os.open(path, flags)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Refusing unsafe storage directory.",
        ) from exc
    os.close(dir_fd)


def _write_file_atomically(
    *,
    environment_id: int,
    filename: str,
    content: bytes,
) -> Path:
    """Safely write uploaded bytes into a 0o700 dir via 0o600 temp file + os.replace."""
    _ensure_private_directory(_STORAGE_ROOT, "root", parents=True)
    resolved_root = _STORAGE_ROOT.resolve()

    target_dir = _STORAGE_ROOT / str(environment_id)
    _ensure_private_directory(target_dir, "directory", parents=False)
    _verify_directory_nofollow(target_dir)

    resolved_dir = target_dir.resolve()
    if resolved_dir == resolved_root or not resolved_dir.is_relative_to(resolved_root):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Storage directory escapes configured storage root.",
        )

    target_path = target_dir / filename
    _reject_symlink(target_path, "file")
    if target_path.exists() and target_path.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Storage target path is a directory.",
        )

    resolved_target = target_path.resolve()
    if (
        not resolved_target.is_relative_to(resolved_root)
        or resolved_target.parent != resolved_dir
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Storage target path escapes configured storage root.",
        )

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{filename}.",
        suffix=".tmp",
        dir=target_dir,
    )
    tmp_path = Path(tmp_name)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        _reject_symlink(target_path, "file")
        os.replace(tmp_path, target_path)
    except Exception:
        if fd >= 0:
            os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise

    return target_path


async def store_environment_input_file(
    *,
    environment_id: int,
    category: StoredUploadKind,
    upload: UploadFile,
    db: AsyncSession,
) -> dict[str, str]:
    """Store an uploaded CSV to disk and track it in environment.metadata_.

    Returns dict with keys: fileName, filePath, category, uploadedAt.
    """
    validated_env_id = _validate_environment_id(environment_id)
    validated_category = _validate_category(category)
    _validate_csv_upload(upload)

    content = await _read_upload_bounded(upload, _MAX_FILE_SIZE)
    if len(content) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    try:
        if validated_category == "demand":
            parse_demand_csv(content)
        elif validated_category == "production":
            parse_pv_generation_csv(content)
        elif validated_category == "price":
            _validate_table_csv(content, "Price")
        else:
            _validate_table_csv(content, "Building parameter")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    # Uploads for one environment take turns from here to the commit: they share one list
    # of records, and that list decides which files a run reads.
    environment = await get_environment(db, validated_env_id, for_update=True)

    filename = _stored_filename(validated_env_id, validated_category)
    target_path = _write_file_atomically(
        environment_id=validated_env_id,
        filename=filename,
        content=content,
    )

    uploaded_at = datetime.now(UTC).isoformat()
    safe_file_name = _sanitize_filename(upload.filename, filename)
    file_metadata = {
        "fileName": safe_file_name,
        "filePath": str(target_path),
        "category": validated_category,
        "uploadedAt": uploaded_at,
    }

    # Track in environment.metadata_.uploaded_files using fresh copies so
    # SQLAlchemy JSONB change tracking always detects the update.
    if environment:
        metadata: dict[str, object] = (
            dict(environment.metadata_)
            if isinstance(environment.metadata_, dict)
            else {}
        )
        raw_uploaded = metadata.get("uploaded_files")
        uploaded_files = (
            [
                dict(entry)
                for entry in raw_uploaded
                if isinstance(entry, dict)
                and entry.get("category") != validated_category
            ]
            if isinstance(raw_uploaded, list)
            else []
        )
        uploaded_files.append(dict(file_metadata))
        metadata["uploaded_files"] = uploaded_files

        await update_environment(db, environment, metadata=metadata)

    return file_metadata


@dataclass(frozen=True, slots=True)
class StoredInputFile:
    """An uploaded file: the name the user gave it, and its bytes."""

    name: str
    content: bytes


def _open_stored_file(root: Path, environment_id: int, stored_name: str) -> int:
    nofollow = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    dir_fd = os.open(
        root / str(environment_id), nofollow | getattr(os, "O_DIRECTORY", 0)
    )
    try:
        return os.open(stored_name, nofollow, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)


def read_environment_input_file(
    environment: Environment, category: StoredUploadKind
) -> StoredInputFile | None:
    """Read the file uploaded for *environment*, or None when there is no upload record.

    The location follows from the environment id and the category alone. A path found in
    the metadata is never opened.
    """
    metadata = environment.metadata_
    records = metadata.get("uploaded_files") if isinstance(metadata, dict) else None
    if not isinstance(records, list):
        return None
    record = next(
        (
            entry
            for entry in reversed(records)
            if isinstance(entry, dict) and entry.get("category") == category
        ),
        None,
    )
    if record is None:
        return None

    stored_name = _stored_filename(environment.id, category)
    raw_name = record.get("fileName")
    name = _sanitize_filename(
        raw_name if isinstance(raw_name, str) else None, stored_name
    )
    try:
        try:
            file_fd = _open_stored_file(_STORAGE_ROOT, environment.id, stored_name)
        except FileNotFoundError:
            file_fd = _open_stored_file(_OLD_STORAGE_ROOT, environment.id, stored_name)
    except OSError:
        raise ValueError(
            f"The uploaded file {name} is no longer on the server; upload it again"
        ) from None
    with os.fdopen(file_fd, "rb") as handle:
        return StoredInputFile(name=name, content=handle.read())


def copy_environment_input_files(source: Environment, copy_id: int) -> dict[str, str]:
    """Give the environment ``copy_id`` its own copy of every file of ``source``.

    Returns where the copy keeps each file, by the stored name of the original. A file
    that is gone from the disk is gone for the copy too, and a run of it says so.
    """
    locations: dict[str, str] = {}
    for category in _STORED_SUFFIXES:
        filename = _stored_filename(copy_id, category)
        locations[_stored_filename(source.id, category)] = str(
            _STORAGE_ROOT / str(copy_id) / filename
        )
        try:
            stored = read_environment_input_file(source, category)
        except ValueError:
            continue
        if stored is not None:
            _write_file_atomically(
                environment_id=copy_id, filename=filename, content=stored.content
            )
    return locations


def delete_environment_input_files(environment_id: int) -> None:
    """Delete the files of an environment that was never saved."""
    shutil.rmtree(_STORAGE_ROOT / str(environment_id), ignore_errors=True)
