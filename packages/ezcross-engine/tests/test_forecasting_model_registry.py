from __future__ import annotations

import hashlib
import json
import pickle
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ezcross_engine.forecasting.models import (
    ForecastModelRegistryError,
    list_forecast_models,
    load_forecast_model,
)


def _write_model(
    root: Path,
    *,
    model_id: str = "innova-tide-load-v1",
    artifact_bytes: bytes | None = None,
    artifact_name: str = "model.pkl",
    sha256: str | None = None,
) -> bytes:
    model_dir = root / model_id
    model_dir.mkdir(parents=True)
    payload = (
        artifact_bytes if artifact_bytes is not None else pickle.dumps({"bias": 1.5})
    )
    artifact_path = model_dir / artifact_name
    artifact_path.write_bytes(payload)
    
    # Write companion .pkl.ckpt file for PyTorch/Darts models
    # (production code expects both files)
    ckpt_path = model_dir / f"{artifact_name}.ckpt"
    ckpt_path.write_bytes(payload)
    
    digest = hashlib.sha256(payload).hexdigest()
    manifest = {
        "model_id": model_id,
        "model_name": "Innova TiDE Load",
        "model_version": 3,
        "algorithm_id": "tide",
        "target_role": "load",
        "resolution_minutes": 15,
        "horizon_steps": 96,
        "created_at": datetime(2026, 5, 1, tzinfo=UTC).isoformat(),
        "artifact": artifact_name,
        "artifact_sha256": sha256 or digest,
        "feature_columns": ["load", "temperature", "price"],
        "time_column": "DateTime",
        "input_chunk_length": 168,
        "output_chunk_length": 96,
        "compatible_engine_version": "0.1.0",
    }
    (model_dir / "model.json").write_text(json.dumps(manifest), encoding="utf-8")
    return payload


def test_list_forecast_models_reads_trusted_manifests(tmp_path: Path) -> None:
    _write_model(tmp_path)

    models = list_forecast_models(tmp_path)

    assert [model.model_id for model in models] == ["innova-tide-load-v1"]
    assert models[0].algorithm_id == "tide"
    assert models[0].target_role == "load"
    assert models[0].resolution_minutes == 15
    assert models[0].horizon_steps == 96


def test_load_forecast_model_verifies_hash_before_unpickling(tmp_path: Path) -> None:
    payload = _write_model(tmp_path)

    loaded = load_forecast_model("innova-tide-load-v1", tmp_path)

    assert loaded.manifest.model_name == "Innova TiDE Load"
    assert loaded.artifact == pickle.loads(payload)


def test_load_forecast_model_rejects_wrong_hash(tmp_path: Path) -> None:
    _write_model(tmp_path, sha256="0" * 64)

    with pytest.raises(ForecastModelRegistryError, match="hash"):
        load_forecast_model("innova-tide-load-v1", tmp_path)


def test_load_forecast_model_rejects_path_traversal_artifacts(tmp_path: Path) -> None:
    model_dir = tmp_path / "bad-model"
    model_dir.mkdir()
    (tmp_path / "outside.pkl").write_bytes(pickle.dumps({"unsafe": True}))
    manifest = {
        "model_id": "bad-model",
        "model_name": "Bad Model",
        "model_version": 1,
        "algorithm_id": "lstm",
        "target_role": "load",
        "resolution_minutes": 15,
        "horizon_steps": 96,
        "created_at": datetime(2026, 5, 1, tzinfo=UTC).isoformat(),
        "artifact": "../outside.pkl",
        "artifact_sha256": hashlib.sha256(
            (tmp_path / "outside.pkl").read_bytes()
        ).hexdigest(),
        # v1 manifests need these fields for v1→v2 migration
        "input_chunk_length": 168,
        "output_chunk_length": 96,
    }
    (model_dir / "model.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ForecastModelRegistryError, match="trusted model directory"):
        load_forecast_model("bad-model", tmp_path)
