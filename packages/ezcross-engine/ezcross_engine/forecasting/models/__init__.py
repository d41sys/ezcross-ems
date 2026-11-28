"""Trusted forecasting model registry.

Model artifacts are operator-managed files under ``EZCROSS_MODEL_DIR`` or an
explicit trusted directory supplied by the backend. User payloads reference
model IDs only; they never provide raw artifact paths.
"""

from __future__ import annotations

import hashlib
import json
import os
import pickle
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ForecastModelRegistryError(ValueError):
    """Raised when a trusted model manifest or artifact is invalid."""


class TrainingConfig(BaseModel):
    """Immutable training-time configuration (what the model was trained with)."""

    model_config = ConfigDict(frozen=True)

    input_chunk_length: int = Field(gt=0)
    output_chunk_length: int = Field(gt=0)
    trained_resolution_minutes: int = Field(gt=0)
    trained_covariates: list[str] = Field(default_factory=list)
    time_column: str | None = None
    # Inclusive calendar dates of the history the artifact was fitted on.
    trained_from: date | None = None
    trained_to: date | None = None


class InferenceConstraints(BaseModel):
    """Runtime flexibility bounds (what the model can accept at inference)."""

    model_config = ConfigDict(frozen=True)

    min_resolution_minutes: int | None = Field(default=None, gt=0)
    max_resolution_minutes: int | None = Field(default=None, gt=0)
    min_horizon_steps: int = Field(default=1, gt=0)
    max_horizon_steps: int | None = Field(default=None, gt=0)
    required_covariates: list[str] = Field(default_factory=list)
    optional_covariates: list[str] = Field(default_factory=list)


class ForecastModelManifest(BaseModel):
    """Metadata for a pre-trained forecasting artifact.

    Supports both legacy (v1) and new (v2) manifest formats:
    - v1: flat structure with resolution_minutes, horizon_steps, feature_columns
    - v2: nested training_config + inference_constraints
    """

    model_config = ConfigDict(frozen=True)

    model_id: str = Field(min_length=1)
    model_name: str = Field(min_length=1)
    model_version: int = Field(ge=1)
    algorithm_id: str = Field(min_length=1)
    target_role: str = Field(min_length=1)
    created_at: datetime
    artifact: str = Field(min_length=1)
    artifact_sha256: str = Field(min_length=64, max_length=64)
    compatible_engine_version: str | None = None

    # v2 structure (preferred)
    training_config: TrainingConfig | None = None
    inference_constraints: InferenceConstraints | None = None

    # v1 fields (deprecated, for backward compatibility)
    resolution_minutes: int | None = Field(default=None, gt=0)
    horizon_steps: int | None = Field(default=None, gt=0)
    feature_columns: list[str] = Field(default_factory=list)
    time_column: str | None = None
    input_chunk_length: int | None = Field(default=None, gt=0)
    output_chunk_length: int | None = Field(default=None, gt=0)


@dataclass(frozen=True)
class LoadedForecastModel:
    """A verified pre-trained model artifact plus its manifest."""

    manifest: ForecastModelManifest
    artifact: Any
    artifact_path: Path


def default_model_dir() -> Path:
    """Return the configured trusted model directory."""
    configured = os.getenv("EZCROSS_MODEL_DIR")
    if configured:
        return Path(configured)
    return Path.cwd() / "model-artifacts"


def _resolve_model_dir(model_dir: str | Path | None = None) -> Path:
    return (Path(model_dir) if model_dir is not None else default_model_dir()).resolve()


def _manifest_path(model_id: str, model_dir: str | Path | None = None) -> Path:
    if "/" in model_id or "\\" in model_id or model_id in {"", ".", ".."}:
        raise ForecastModelRegistryError("Invalid model_id")
    root = _resolve_model_dir(model_dir)
    path = (root / model_id / "model.json").resolve()
    if not path.is_relative_to(root):
        raise ForecastModelRegistryError(
            "Model manifest must stay inside trusted model directory"
        )
    return path


def _read_manifest(path: Path) -> ForecastModelManifest:
    if not path.exists():
        raise ForecastModelRegistryError(
            f"Missing model manifest for '{path.parent.name}'"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))

        # Backward compatibility: migrate v1 to v2 structure. Uploaded v1
        # manifests may omit chunk lengths; training_config is optional then.
        if (
            "training_config" not in data
            and "resolution_minutes" in data
            and data.get("input_chunk_length")
            and data.get("output_chunk_length")
        ):
            # This is a v1 manifest — migrate to v2 structure
            data["training_config"] = {
                "input_chunk_length": data.get("input_chunk_length"),
                "output_chunk_length": data.get("output_chunk_length"),
                "trained_resolution_minutes": data.get("resolution_minutes"),
                "trained_covariates": data.get("feature_columns", []),
                "time_column": data.get("time_column"),
            }

        if "inference_constraints" not in data and "training_config" in data:
            # Generate default constraints from training config (strict mode)
            tc = data["training_config"]
            data["inference_constraints"] = {
                "min_resolution_minutes": tc.get("trained_resolution_minutes"),
                "max_resolution_minutes": tc.get("trained_resolution_minutes"),
                "min_horizon_steps": 1,
                "max_horizon_steps": None,  # Unlimited autoregression
                "required_covariates": [],
                "optional_covariates": tc.get("trained_covariates", []),
            }

        return ForecastModelManifest.model_validate(data)
    except Exception as exc:
        raise ForecastModelRegistryError(f"Invalid model manifest: {exc}") from exc


def _artifact_path(
    manifest: ForecastModelManifest,
    *,
    manifest_path: Path,
    model_dir: str | Path | None = None,
) -> Path:
    root = _resolve_model_dir(model_dir)
    path = (manifest_path.parent / manifest.artifact).resolve()
    if not path.is_relative_to(root) or not path.is_relative_to(manifest_path.parent):
        raise ForecastModelRegistryError(
            "Model artifact must stay inside trusted model directory"
        )
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def list_forecast_models(
    model_dir: str | Path | None = None,
) -> list[ForecastModelManifest]:
    """List valid manifests from the trusted model directory."""
    root = _resolve_model_dir(model_dir)
    if not root.exists():
        return []
    manifests: list[ForecastModelManifest] = []
    for path in sorted(root.glob("*/model.json")):
        manifests.append(_read_manifest(path))
    return manifests


def load_forecast_model(
    model_id: str,
    model_dir: str | Path | None = None,
) -> LoadedForecastModel:
    """Verify and load a trusted Darts/PyTorch pickle artifact by model ID."""
    # CRITICAL: Force CPU device to avoid MPS float64 issues
    import torch
    import os
    os.environ["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"
    if torch.backends.mps.is_available():
        torch.set_default_device("cpu")

    manifest_path = _manifest_path(model_id, model_dir)
    manifest = _read_manifest(manifest_path)

    # Validate manifest completeness (support both v1 and v2)
    if manifest.training_config:
        # v2 manifest
        if not manifest.training_config.trained_covariates:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Model '{model_id}' has no trained_covariates in manifest")

        if manifest.training_config.input_chunk_length is None:
            raise ForecastModelRegistryError(
                f"Model '{model_id}' missing input_chunk_length in training_config"
            )

        if manifest.training_config.output_chunk_length is None:
            raise ForecastModelRegistryError(
                f"Model '{model_id}' missing output_chunk_length in training_config"
            )
    else:
        # v1 manifest (backward compatibility)
        if not manifest.feature_columns:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Model '{model_id}' has no feature_columns in manifest")

        if manifest.input_chunk_length is None:
            raise ForecastModelRegistryError(
                f"Model '{model_id}' missing required input_chunk_length in manifest"
            )

        if manifest.output_chunk_length is None:
            raise ForecastModelRegistryError(
                f"Model '{model_id}' missing required output_chunk_length in manifest"
            )

    artifact = _artifact_path(
        manifest, manifest_path=manifest_path, model_dir=model_dir
    )
    if not artifact.exists():
        raise ForecastModelRegistryError(f"Missing model artifact for '{model_id}'")
    actual_hash = _sha256(artifact)
    if actual_hash.lower() != manifest.artifact_sha256.lower():
        raise ForecastModelRegistryError(
            f"Model artifact hash mismatch for '{model_id}'"
        )

    try:
        # Darts models need both .pkl and .pkl.ckpt files
        # Use the Darts loader which handles the PyTorch-Lightning checkpoint
        ckpt_path = artifact.with_suffix('.pkl.ckpt')
        if not ckpt_path.exists():
            raise ForecastModelRegistryError(
                f"Missing PyTorch checkpoint file for '{model_id}': {ckpt_path.name}"
            )

        # Import Darts model classes
        from darts.models import TiDEModel, RNNModel, XGBModel

        # Detect model type from algorithm_id and load appropriately
        # Pass weights_only=False to allow optimizer state in checkpoint (trusted local artifacts)
        algorithm_id = manifest.algorithm_id.lower()
        loaded = None
        try:
            if algorithm_id == 'tide':
                loaded = TiDEModel.load(str(artifact), map_location="cpu", weights_only=False)
            elif algorithm_id in ('lstm', 'gru'):
                loaded = RNNModel.load(str(artifact), map_location="cpu", weights_only=False)
            elif algorithm_id == 'xgboost':
                loaded = XGBModel.load(str(artifact))
        except (RuntimeError, ValueError, OSError):
            # If Darts-specific loader fails (e.g. non-standard checkpoint format),
            # fall back to generic pickle load for backward-compatible artifacts
            pass

        if loaded is None:
            # Fallback to generic pickle load for non-Darts models or failed Darts loads
            with artifact.open("rb") as handle:
                loaded = pickle.load(handle)

    except Exception as exc:
        raise ForecastModelRegistryError(
            f"Could not load model artifact: {exc}"
        ) from exc

    return LoadedForecastModel(
        manifest=manifest,
        artifact=loaded,
        artifact_path=artifact,
    )
