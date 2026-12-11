"""Pre-trained forecasting model registry endpoints.

GET  /models              list trusted models (any authenticated user)
POST /models              upload a new model artifact (admin/operator only)
DELETE /models/{model_id} delete a model (admin/operator only)

SECURITY: The upload endpoint writes a pickle artifact to the trusted
model directory. ``pickle.load`` executes arbitrary code; this endpoint
is therefore gated behind the ADMIN or OPERATOR role. Never expose it
to ordinary users.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from app.core.deps import get_current_user
from app.models.enums import Role
from app.models.user import User
from app.schemas.models import ForecastModelOut

logger = logging.getLogger(__name__)

# Maximum artifact size for upload (separate from dataset 50 MB limit —
# model files may be larger, but we cap at 500 MB to prevent abuse).
_MAX_MODEL_SIZE = 500 * 1024 * 1024  # 500 MB
_READ_CHUNK_SIZE = 1024 * 1024  # 1 MB
_MAX_SKIP = 10_000
_MAX_LIMIT = 500
_MAX_FEATURE_COLUMNS = 256
_ALLOWED_EXTENSIONS = frozenset({".pkl", ".pt", ".pth"})
_MODEL_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,62}[a-z0-9]$")

try:
    from ezcross_engine.forecasting.models import (
        default_model_dir,
        list_forecast_models,
    )

    EZCROSS_AVAILABLE = True
except ImportError:  # pragma: no cover - engine always installed in app runtime
    EZCROSS_AVAILABLE = False

router = APIRouter(prefix="/models", tags=["models"])


def _require_admin_or_operator(user: User, *, action: str = "Model upload") -> None:
    """Raise 403 if the user is not ADMIN or OPERATOR."""
    if user.role not in (Role.ADMIN, Role.OPERATOR):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{action} requires ADMIN or OPERATOR role.",
        )


def _require_engine_available() -> None:
    if not EZCROSS_AVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Forecasting engine is not installed.",
        )


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _clean_text_field(value: str, field_name: str) -> str:
    if _has_control_chars(value):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field_name} cannot contain control characters.",
        )
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field_name} cannot be blank.",
        )
    return cleaned


def _parse_feature_columns(raw: str) -> list[str]:
    if _has_control_chars(raw):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="feature_columns cannot contain control characters.",
        )
    parsed = [col.strip() for col in raw.split(",") if col.strip()]
    if len(parsed) > _MAX_FEATURE_COLUMNS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"At most {_MAX_FEATURE_COLUMNS} feature columns are allowed.",
        )
    return parsed


def _resolve_model_dir(model_id: str) -> Path:
    """Validate model_id and confirm its directory is strictly inside default_model_dir()."""
    if (
        not model_id
        or "/" in model_id
        or "\\" in model_id
        or ".." in model_id
        or _has_control_chars(model_id)
        or not _MODEL_ID_PATTERN.match(model_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid model_id.",
        )

    base_dir = default_model_dir().resolve()
    candidate = base_dir / model_id
    if candidate.is_symlink() or candidate.parent != base_dir:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid model_id.",
        )
    resolved_candidate = candidate.resolve()
    if resolved_candidate.parent != base_dir:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid model_id.",
        )
    return candidate


async def _read_model_artifact(artifact: UploadFile) -> tuple[bytes, str]:
    """Stream-read an uploaded model artifact up to _MAX_MODEL_SIZE bytes and hash it."""
    chunks: list[bytes] = []
    hasher = hashlib.sha256()
    total = 0
    try:
        while True:
            chunk = await artifact.read(_READ_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_MODEL_SIZE:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Artifact exceeds {_MAX_MODEL_SIZE // 1024 // 1024} MB limit.",
                )
            hasher.update(chunk)
            chunks.append(chunk)
    finally:
        await artifact.close()

    if total == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Empty artifact file.",
        )
    return b"".join(chunks), hasher.hexdigest()


def _write_model_bundle(
    model_dir: Path,
    artifact_filename: str,
    data: bytes,
    manifest: dict[str, Any],
) -> None:
    """Create model_dir exclusively and write artifact + manifest with rollback on error."""
    model_dir.mkdir(parents=True, exist_ok=False)
    try:
        (model_dir / artifact_filename).write_bytes(data)
        (model_dir / "model.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
    except OSError:
        shutil.rmtree(model_dir, ignore_errors=True)
        raise


@router.get("", response_model=list[ForecastModelOut])
async def list_models(
    algorithm_id: str | None = Query(default=None, min_length=1, max_length=64),
    target_role: str | None = Query(default=None, min_length=1, max_length=32),
    resolution_minutes: int | None = Query(default=None, ge=1, le=1440),
    horizon_steps_gte: int | None = Query(default=None, ge=1, le=35_040),
    skip: int = Query(default=0, ge=0, le=_MAX_SKIP),
    limit: int = Query(default=100, ge=1, le=_MAX_LIMIT),
    _user: User = Depends(get_current_user),
) -> list[ForecastModelOut]:
    """List trusted pre-trained models, filtered to compatible candidates."""
    _require_engine_available()

    manifests = await run_in_threadpool(list_forecast_models, default_model_dir())
    results: list[ForecastModelOut] = []
    for manifest in manifests:
        if algorithm_id is not None and manifest.algorithm_id != algorithm_id:
            continue
        if target_role is not None and manifest.target_role != target_role:
            continue
        if (
            resolution_minutes is not None
            and manifest.resolution_minutes != resolution_minutes
        ):
            continue
        if horizon_steps_gte is not None and (
            manifest.horizon_steps is None or manifest.horizon_steps < horizon_steps_gte
        ):
            continue
        if manifest.resolution_minutes is None or manifest.horizon_steps is None:
            continue
        results.append(
            ForecastModelOut(
                model_id=manifest.model_id,
                model_name=manifest.model_name,
                model_version=manifest.model_version,
                algorithm_id=manifest.algorithm_id,
                target_role=manifest.target_role,
                resolution_minutes=manifest.resolution_minutes,
                horizon_steps=manifest.horizon_steps,
                created_at=manifest.created_at,
                artifact_sha256=manifest.artifact_sha256,
                feature_columns=list(manifest.feature_columns),
                compatible_engine_version=manifest.compatible_engine_version,
            )
        )
    return results[skip : skip + limit]


@router.post("", response_model=ForecastModelOut, status_code=status.HTTP_201_CREATED)
async def upload_model(
    artifact: UploadFile,
    model_name: str = Form(..., min_length=1, max_length=255),
    algorithm_id: str = Form(..., min_length=1, max_length=64),
    target_role: str = Form(..., min_length=1, max_length=32),
    resolution_minutes: int = Form(..., gt=0, le=1440),
    horizon_steps: int = Form(..., gt=0, le=35_040),
    model_version: int = Form(default=1, ge=1, le=1_000_000),
    feature_columns: str = Form(default="", max_length=4096),
    compatible_engine_version: str | None = Form(default=None, max_length=64),
    current_user: User = Depends(get_current_user),
) -> ForecastModelOut:
    """Upload a pre-trained model artifact. ADMIN / OPERATOR only.

    The artifact must be a pickle (.pkl) or PyTorch (.pt / .pth) file. The
    server generates the model_id (slug + version) to prevent path traversal
    — clients never supply raw artifact paths.

    Pickle artifacts execute arbitrary code on load. Only upload artifacts
    you trust completely. This endpoint is intentionally gated.
    """
    _require_admin_or_operator(current_user, action="Model upload")
    _require_engine_available()

    clean_model_name = _clean_text_field(model_name, "model_name")
    clean_algorithm_id = _clean_text_field(algorithm_id, "algorithm_id")
    clean_target_role = _clean_text_field(target_role, "target_role")
    clean_engine_version = (
        _clean_text_field(compatible_engine_version, "compatible_engine_version")
        if compatible_engine_version is not None
        else None
    )
    parsed_features = _parse_feature_columns(feature_columns)

    raw_filename = artifact.filename or "model"
    if _has_control_chars(raw_filename):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid artifact filename.",
        )
    ext = Path(Path(raw_filename).name).suffix.lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Unsupported extension '{ext}'. Allowed: {sorted(_ALLOWED_EXTENSIONS)}"
            ),
        )

    algo_slug = re.sub(r"[^a-z0-9._-]", "-", clean_algorithm_id.lower())
    role_slug = re.sub(r"[^a-z0-9._-]", "-", clean_target_role.lower())
    model_id = f"{algo_slug}-{role_slug}-v{model_version}"
    if ".." in model_id or not _MODEL_ID_PATTERN.match(model_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Generated model_id '{model_id}' contains invalid characters.",
        )

    model_dir = _resolve_model_dir(model_id)
    if model_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Model '{model_id}' already exists. Increment model_version.",
        )

    data, sha256 = await _read_model_artifact(artifact)
    created_at = datetime.now(UTC)
    artifact_filename = f"model{ext}"
    manifest: dict[str, Any] = {
        "model_id": model_id,
        "model_name": clean_model_name,
        "model_version": model_version,
        "algorithm_id": clean_algorithm_id,
        "target_role": clean_target_role,
        "resolution_minutes": resolution_minutes,
        "horizon_steps": horizon_steps,
        "created_at": created_at.isoformat(),
        "artifact": artifact_filename,
        "artifact_sha256": sha256,
        "feature_columns": parsed_features,
        "compatible_engine_version": clean_engine_version,
    }

    try:
        await run_in_threadpool(
            _write_model_bundle, model_dir, artifact_filename, data, manifest
        )
    except FileExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Model '{model_id}' already exists. Increment model_version.",
        ) from exc
    except OSError as exc:
        logger.exception("Failed to write model bundle %s", model_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to persist model artifact.",
        ) from exc

    return ForecastModelOut(
        model_id=model_id,
        model_name=clean_model_name,
        model_version=model_version,
        algorithm_id=clean_algorithm_id,
        target_role=clean_target_role,
        resolution_minutes=resolution_minutes,
        horizon_steps=horizon_steps,
        created_at=created_at,
        artifact_sha256=sha256,
        feature_columns=parsed_features,
        compatible_engine_version=clean_engine_version,
    )


@router.delete("/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model(
    model_id: str,
    current_user: User = Depends(get_current_user),
) -> None:
    """Delete a model artifact from the registry. ADMIN / OPERATOR only."""
    _require_admin_or_operator(current_user, action="Model deletion")
    _require_engine_available()

    model_dir = _resolve_model_dir(model_id)
    if not model_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Model '{model_id}' not found.",
        )
    if model_dir.is_symlink() or not model_dir.is_dir():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid model_id.",
        )

    try:
        await run_in_threadpool(shutil.rmtree, model_dir)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Model '{model_id}' not found.",
        ) from exc
    except OSError as exc:
        logger.exception("Failed to delete model bundle %s", model_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete model artifact.",
        ) from exc
