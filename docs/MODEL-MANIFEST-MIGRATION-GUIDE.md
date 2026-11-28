# Model Manifest Migration Guide

**Audience:** ML Engineers, DevOps  
**Purpose:** Migrate existing model artifacts from v1 to v2 manifest format  
**Status:** Phase 1 Complete — Auto-migration in place

---

## Quick Start

**Good news:** You don't need to manually migrate manifests! The loader auto-migrates v1 → v2 at runtime.

However, for **new models** or when **retraining existing models**, use the v2 format.

---

## v1 vs v2 Format

### v1 Format (Legacy)
```json
{
  "model_id": "my-model-v1",
  "resolution_minutes": 60,
  "horizon_steps": 24,
  "feature_columns": ["temperature_2m", "sunshine_duration"],
  "input_chunk_length": 168,
  "output_chunk_length": 24
}
```

### v2 Format (Recommended)
```json
{
  "model_id": "my-model-v2",
  "training_config": {
    "input_chunk_length": 168,
    "output_chunk_length": 24,
    "trained_resolution_minutes": 60,
    "trained_covariates": ["temperature_2m", "sunshine_duration"]
  },
  "inference_constraints": {
    "min_resolution_minutes": 60,
    "max_resolution_minutes": 60,
    "max_horizon_steps": null,
    "required_covariates": [],
    "optional_covariates": ["temperature_2m", "sunshine_duration"]
  }
}
```

---

## Migration Scenarios

### Scenario 1: Existing Models (Auto-Migration)
**No action required.** v1 manifests auto-migrate at runtime.

### Scenario 2: New Model Training
Use v2 format with:
- `max_horizon_steps: null` for unlimited autoregression
- `optional_covariates` = copy from `trained_covariates`
- `required_covariates: []` (most models work without covariates)

### Scenario 3: Retraining Existing Model
1. Increment `model_version`
2. Update `artifact_sha256`
3. Migrate to v2 format

---

## Field Mapping

| v1 Field | v2 Location |
|----------|-------------|
| `resolution_minutes` | `training_config.trained_resolution_minutes` |
| `feature_columns` | `training_config.trained_covariates` |
| `input_chunk_length` | `training_config.input_chunk_length` |
| `output_chunk_length` | `training_config.output_chunk_length` |

---

## Validation

Test loading:
```bash
cd backend
.venv/bin/python -c "
from ezcross_engine.forecasting.models import load_forecast_model
loaded = load_forecast_model('YOUR-MODEL', 'model-artifacts')
print(f'✓ {loaded.manifest.model_name}')
"
```

---

**Full details:** `docs/model-metadata-research-and-proposal.md`
