"""Pre-trained forecasting model registry endpoints.

GET  /models              list trusted models (any authenticated user)
POST /models              upload a new model artifact (admin/operator only)
DELETE /models/{model_id} delete a model (admin/operator only)

⚠️  SECURITY: The upload endpoint writes a pickle artifact to the trusted
    model directory. ``pickle.load`` executes arbitrary code; this endpoint
    is therefore gated behind the ADMIN or OPERATOR role. Never expose it
    to ordinary users.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status

from app.core.deps import get_current_user
from app.models.enums import Role
from app.models.user import User
from app.schemas.models import ForecastModelOut

# Maximum artifact size for upload (separate from dataset 50 MB limit —
# model files may be larger, but we cap at 500 MB to prevent abuse).
_MAX_MODEL_SIZE = 500 * 1024 * 1024  # 500 MB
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


def _require_admin_or_operator(user: User) -> None:
    """Raise 403 if the user is not ADMIN or OPERATOR."""
    if user.role not in (Role.ADMIN, Role.OPERATOR):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Model upload requires ADMIN or OPERATOR role.",
        )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@router.get("", response_model=list[ForecastModelOut])
async def list_models(
    algorithm_id: str | None = None,
    target_role: str | None = None,
    resolution_minutes: int | None = None,
    horizon_steps_gte: int | None = None,
    _user: User = Depends(get_current_user),
) -> list[ForecastModelOut]:
    """List trusted pre-trained models, filtered to compatible candidates."""
    if not EZCROSS_AVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Forecasting engine is not installed.",
        )

    manifests = list_forecast_models(default_model_dir())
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
        # Skip if required fields are None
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
    return results


@router.post("", response_model=ForecastModelOut, status_code=status.HTTP_201_CREATED)
async def upload_model(
    artifact: UploadFile,
    model_name: str = Form(..., min_length=1, max_length=255),
    algorithm_id: str = Form(..., min_length=1, max_length=64),
    target_role: str = Form(..., min_length=1, max_length=32),
    resolution_minutes: int = Form(..., gt=0, le=1440),
    horizon_steps: int = Form(..., gt=0, le=35_040),
    model_version: int = Form(default=1, ge=1),
    feature_columns: str = Form(default=""),
    compatible_engine_version: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
) -> ForecastModelOut:
    """Upload a pre-trained model artifact. ADMIN / OPERATOR only.

    The artifact must be a pickle (.pkl) or PyTorch (.pt / .pth) file. The
    server generates the model_id (slug + version) to prevent path traversal
    — clients never supply raw artifact paths.

    ⚠️  Pickle artifacts execute arbitrary code on load. Only upload artifacts
    you trust completely. This endpoint is intentionally gated.
    """
    _require_admin_or_operator(current_user)

    if not EZCROSS_AVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Forecasting engine is not installed.",
        )

    # Validate extension.
    filename = artifact.filename or "model"
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Unsupported extension '{ext}'. Allowed: {sorted(_ALLOWED_EXTENSIONS)}"
            ),
        )

    data = await artifact.read()
    if len(data) > _MAX_MODEL_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Artifact exceeds {_MAX_MODEL_SIZE // 1024 // 1024} MB limit.",
        )
    if not data:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Empty artifact file.",
        )

    # Server-generated model_id prevents traversal:  slug-v{version}
    slug = re.sub(r"[^a-z0-9._-]", "-", algorithm_id.lower())
    model_id = f"{slug}-{target_role.lower()}-v{model_version}"
    if not _MODEL_ID_PATTERN.match(model_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Generated model_id '{model_id}' contains invalid characters.",
        )

    model_dir = default_model_dir() / model_id
    if model_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Model '{model_id}' already exists. Increment model_version.",
        )

    model_dir.mkdir(parents=True, exist_ok=False)
    artifact_filename = f"model{ext}"
    artifact_path = model_dir / artifact_filename
    artifact_path.write_bytes(data)
    sha256 = _sha256_bytes(data)

    parsed_features = [f.strip() for f in feature_columns.split(",") if f.strip()]

    manifest: dict[str, Any] = {
        "model_id": model_id,
        "model_name": model_name,
        "model_version": model_version,
        "algorithm_id": algorithm_id,
        "target_role": target_role,
        "resolution_minutes": resolution_minutes,
        "horizon_steps": horizon_steps,
        "created_at": datetime.now(UTC).isoformat(),
        "artifact": artifact_filename,
        "artifact_sha256": sha256,
        "feature_columns": parsed_features,
        "compatible_engine_version": compatible_engine_version,
    }
    (model_dir / "model.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )

    return ForecastModelOut(
        model_id=model_id,
        model_name=model_name,
        model_version=model_version,
        algorithm_id=algorithm_id,
        target_role=target_role,
        resolution_minutes=resolution_minutes,
        horizon_steps=horizon_steps,
        created_at=datetime.fromisoformat(str(manifest["created_at"])),
        artifact_sha256=sha256,
        feature_columns=parsed_features,
        compatible_engine_version=compatible_engine_version,
    )


@router.delete("/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model(
    model_id: str,
    current_user: User = Depends(get_current_user),
) -> None:
    """Delete a model artifact from the registry. ADMIN / OPERATOR only."""
    _require_admin_or_operator(current_user)

    if not EZCROSS_AVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Forecasting engine is not installed.",
        )

    # Guard against path traversal.
    if "/" in model_id or "\\" in model_id or model_id in {"", ".", ".."}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid model_id.",
        )

    model_dir = default_model_dir() / model_id
    if not model_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Model '{model_id}' not found.",
        )

    import shutil

    shutil.rmtree(model_dir)
