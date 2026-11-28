"""The catalog tells the workbench exactly what an installed artifact can run on."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ezcross_engine.forecasting import catalog
from ezcross_engine.forecasting.catalog import model_catalog

INPUTS = ["temperature_2m", "sunshine_duration", "cloud_cover"]


def _write_tide(root: Path, *, training_period: bool) -> None:
    model_dir = root / "innova-tide-load-v1"
    model_dir.mkdir(parents=True)
    payload = b"artifact"
    (model_dir / "model.pkl").write_bytes(payload)
    training: dict[str, object] = {
        "input_chunk_length": 168,
        "output_chunk_length": 24,
        "trained_resolution_minutes": 60,
        "trained_covariates": INPUTS,
    }
    if training_period:
        training |= {"trained_from": "2024-01-01", "trained_to": "2025-06-30"}
    manifest = {
        "model_id": "innova-tide-load-v1",
        "model_name": "Innova TIDE Load",
        "model_version": 1,
        "algorithm_id": "tide",
        "target_role": "load",
        "created_at": datetime(2026, 5, 1, tzinfo=UTC).isoformat(),
        "artifact": "model.pkl",
        "artifact_sha256": hashlib.sha256(payload).hexdigest(),
        "training_config": training,
        "inference_constraints": {"required_covariates": INPUTS},
    }
    (model_dir / "model.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.fixture(autouse=True)
def _runtime_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    # Availability of the torch stack is not what these tests are about.
    monkeypatch.setattr(catalog, "_module_available", lambda _module: True)


def _models(root: Path) -> dict[str, dict[str, object]]:
    catalog_models = model_catalog("electric_demand", model_dir=root)["models"]
    return {m["id"]: m for m in catalog_models}


def test_pretrained_entry_reports_inputs_and_training_period(tmp_path: Path) -> None:
    _write_tide(tmp_path, training_period=True)
    models = _models(tmp_path)

    tide = models["tide"]
    assert tide["required_covariates"] == INPUTS
    assert tide["training_period"] == {"start": "2024-01-01", "end": "2025-06-30"}
    # Models fitted at run time take whatever covariates the user picks.
    assert models["quantile_gbm"]["required_covariates"] == []
    assert models["quantile_gbm"]["training_period"] is None


def test_training_period_absent_when_not_recorded(tmp_path: Path) -> None:
    _write_tide(tmp_path, training_period=False)
    assert _models(tmp_path)["tide"]["training_period"] is None
