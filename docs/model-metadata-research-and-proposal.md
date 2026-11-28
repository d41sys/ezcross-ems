# Model Metadata vs Experiment Configuration — Research & Proposal

**Date:** 2026-06-26  
**Status:** Proposal  
**Authors:** Research + Analysis

---

## Executive Summary

**Current problem:** DigiRES bakes runtime-configurable parameters (horizon, resolution, covariates) into `model.json`, forcing models to be retrained for different forecasting scenarios. This violates the ML industry separation between **model artifacts** (immutable, trained) and **inference configuration** (runtime, flexible).

**Proposal:** Separate model artifacts (architecture, weights, training metadata) from inference configuration (horizon, covariates, quantiles), following MLflow/Hugging Face/Ray Serve patterns. Allow experiments to override compatible parameters at runtime while enforcing model compatibility checks.

---

## 1. Current DigiRES Architecture

### 1.1 What's in `model.json` (Immutable Manifest)

**File:** `backend/model-artifacts/innova-tide-load-v1/model.json`

```json
{
  "model_id": "innova-tide-load-v1",
  "algorithm_id": "tide",
  "target_role": "load",
  "resolution_minutes": 60,           ← PROBLEM: Baked at training
  "horizon_steps": 24,                ← PROBLEM: Baked at training
  "feature_columns": [                ← PROBLEM: Baked at training
    "temperature_2m",
    "sunshine_duration",
    ...
  ],
  "input_chunk_length": 168,
  "output_chunk_length": 24,
  "artifact": "model.pkl",
  "artifact_sha256": "10c370..."
}
```

### 1.2 What Experiment Provides (Runtime)

**File:** `backend/app/api/v1/endpoints/experiments.py`

```python
class ExperimentCreate(BaseModel):
    algorithm_ids: list[str]
    model_selection: dict[str, str]          # {"tide": "innova-tide-load-v1"}
    forecast_horizon_days: int = 60          # ← RUNTIME: User wants 60d
    forecast_horizon_steps: int | None       # ← RUNTIME: User wants 1440 steps
    covariate_columns: list[str]             # ← RUNTIME: User selects columns
    target_column: str                       # ← RUNTIME: Dataset column
    validation_window_days: int | None
    quantile_levels: list[float] | None
```

### 1.3 Current Conflict

**Scenario:** User creates experiment with:
- Dataset: 15-minute resolution (96 rows/day)
- Horizon: 7 days ahead (672 steps)
- Covariates: `["temperature_2m", "wind_speed"]`

**Model artifact** `innova-tide-load-v1` specifies:
- `resolution_minutes: 60` (hourly)
- `horizon_steps: 24`
- `feature_columns: ["temperature_2m", "sunshine_duration", ...]`

**Result:**
1. ❌ **Experiment fails** — resolution mismatch (15min vs 60min)
2. ❌ **Cannot use model** for 7-day forecast (trained for 24-step)
3. ❌ **Covariate mismatch** — model expects `sunshine_duration`, user provided `wind_speed`

**Current workaround:** Train a new model for every combination of (resolution, horizon, covariate set).

---

## 2. Industry Patterns — How Others Solve This

### 2.1 MLflow — Model Registry + Inference Config

**Pattern:** Model artifacts are versioned and immutable. Runtime parameters passed separately.

```python
# Training: Register model with metadata
mlflow.pytorch.log_model(
    pytorch_model=model,
    artifact_path="model",
    signature=signature,  # Input/output schema
    input_example=sample_input,
)

# Inference: Pass runtime config separately
loaded_model = mlflow.pyfunc.load_model(model_uri)
predictions = loaded_model.predict(
    data=new_data,
    params={
        "horizon": 48,           # Runtime override
        "quantiles": [0.1, 0.5, 0.9],
        "temperature": 0.8,
    }
)
```

**Key principle:** Model signature defines **compatible inputs**. Runtime params adjust **inference behavior** without retraining.

### 2.2 Hugging Face Transformers — GenerationConfig

**Pattern:** Model weights + architecture are frozen. Generation behavior configured at runtime.

```python
from transformers import AutoModelForCausalLM, GenerationConfig

# Load pre-trained model (immutable)
model = AutoModelForCausalLM.from_pretrained("gpt2")

# Runtime generation config (flexible)
generation_config = GenerationConfig(
    max_new_tokens=100,      # Runtime: How many tokens to generate
    temperature=0.7,         # Runtime: Sampling temperature
    top_p=0.9,              # Runtime: Nucleus sampling
    do_sample=True,         # Runtime: Sampling vs greedy
)

outputs = model.generate(inputs, generation_config=generation_config)
```

**Separation:**
- **Model artifact:** Weights, architecture, vocab
- **Runtime config:** Generation length, sampling strategy, constraints

### 2.3 Ray Serve — Model Deployment + Request Config

**Pattern:** Model deployed once. Each request carries inference parameters.

```python
from ray import serve

@serve.deployment
class ForecastModel:
    def __init__(self, model_path: str):
        self.model = load_model(model_path)  # Immutable artifact
    
    def __call__(self, request: dict):
        # Extract runtime params from request
        horizon = request.get("horizon", 24)
        quantiles = request.get("quantiles", [0.5])
        covariates = request.get("covariates", [])
        
        # Model adapts to runtime params
        return self.model.predict(
            data=request["data"],
            horizon=horizon,
            quantiles=quantiles,
            future_covariates=covariates,
        )
```

**Key:** Model deployment is decoupled from request-time configuration.

### 2.4 Darts — Flexible Horizon at Inference

**Pattern:** Models trained with `output_chunk_length`, but can predict different horizons via autoregression.

```python
from darts.models import TiDEModel

# Training: Fixed output_chunk_length
model = TiDEModel(
    input_chunk_length=168,   # How much history needed
    output_chunk_length=24,   # Native prediction window
)
model.fit(train_series)

# Inference: Flexible horizon (autoregressive roll-forward)
forecast_7d = model.predict(n=168)  # 7 days * 24 hours (beyond trained 24)
forecast_1d = model.predict(n=24)   # Exactly trained horizon
```

**Separation:**
- `output_chunk_length` — trained prediction window
- `n` (at inference) — requested forecast length (can exceed trained)

### 2.5 Prophet / NeuralProphet — Runtime Horizon

**Pattern:** Model learns patterns. Horizon specified at prediction time.

```python
from prophet import Prophet

# Training: No horizon specified
model = Prophet()
model.fit(train_df)

# Inference: Horizon is runtime parameter
future_7d = model.make_future_dataframe(periods=7, freq='D')
forecast_7d = model.predict(future_7d)

future_30d = model.make_future_dataframe(periods=30, freq='D')
forecast_30d = model.predict(future_30d)
```

---

## 3. Comparison: DigiRES vs Industry

| Aspect | DigiRES (Current) | Industry Standard |
|--------|-------------------|-------------------|
| **Horizon** | Baked in `model.json` | Runtime parameter (`n`, `periods`, `horizon`) |
| **Resolution** | Baked in `model.json` | Inferred from data or runtime `freq` |
| **Covariates** | Fixed `feature_columns` in manifest | Runtime selection (subset of trained features) |
| **Quantiles** | Not in manifest (good!) | Runtime parameter (already flexible) |
| **Model reuse** | New model per (horizon, resolution) | One model → many inference scenarios |
| **Experiment flexibility** | Low — manifest overrides experiment | High — experiment config takes precedence |

**Key insight:** DigiRES treats model artifacts like monolithic binaries. Industry treats them like **functions with flexible arguments**.

---

## 4. Proposed Architecture — Separate Concerns

### 4.1 New Manifest Structure (`model.json`)

**Immutable** — what was true at training time:

```json
{
  "model_id": "innova-tide-load-v1",
  "model_name": "Innova TIDE Load",
  "model_version": 1,
  "algorithm_id": "tide",
  "target_role": "load",
  "created_at": "2026-05-01T00:00:00Z",
  "artifact": "model.pkl",
  "artifact_sha256": "10c370...",
  
  "training_config": {
    "input_chunk_length": 168,
    "output_chunk_length": 24,
    "trained_resolution_minutes": 60,
    "trained_covariates": [
      "temperature_2m",
      "sunshine_duration",
      "shortwave_radiation",
      "relative_humidity_2m",
      "precipitation",
      "cloud_cover"
    ]
  },
  
  "inference_constraints": {
    "min_resolution_minutes": 15,
    "max_resolution_minutes": 1440,
    "min_horizon_steps": 1,
    "max_horizon_steps": null,
    "required_covariates": [],
    "optional_covariates": [
      "temperature_2m",
      "sunshine_duration",
      "shortwave_radiation",
      "relative_humidity_2m",
      "precipitation",
      "cloud_cover"
    ]
  },
  
  "compatible_engine_version": "0.1.0"
}
```

**Changes:**
1. Move current fields into `training_config` — what the model was trained with
2. Add `inference_constraints` — what the model can accept at runtime
3. `required_covariates: []` — model can run without covariates (zero-shot)
4. `optional_covariates` — model can use these if provided (subset OK)
5. No `horizon_steps` in root — only `trained_output_chunk_length`

### 4.2 Experiment Config (Runtime Parameters)

**File:** `backend/app/api/v1/endpoints/experiments.py`

```python
class ExperimentCreate(BaseModel):
    # Model selection
    algorithm_ids: list[str]
    model_selection: dict[str, str]
    
    # RUNTIME OVERRIDES (take precedence over manifest defaults)
    forecast_horizon_steps: int | None = None
    forecast_horizon_days: int = 60
    target_column: str | None = None
    covariate_columns: list[str] = Field(default_factory=list)
    quantile_levels: list[float] | None = None
    
    # Dataset
    dataset_id: int | None = None
    time_column: str | None = None
```

**Priority order:**
1. **Experiment config** (user intent)
2. **Model constraints** (compatibility check)
3. **Manifest training config** (fallback defaults)

### 4.3 Validation Logic (Compatibility Check)

**File:** `packages/ezcross-engine/ezcross_engine/forecasting/models/__init__.py`

```python
def validate_inference_config(
    manifest: ModelManifest,
    experiment_config: dict[str, Any],
) -> dict[str, Any]:
    """Validate experiment config against model constraints.
    
    Returns validated config or raises ValueError.
    """
    constraints = manifest.inference_constraints
    training = manifest.training_config
    
    # 1. Resolution check
    requested_resolution = experiment_config.get("resolution_minutes")
    if requested_resolution:
        if constraints.min_resolution_minutes and requested_resolution < constraints.min_resolution_minutes:
            raise ValueError(
                f"Model {manifest.model_id} requires resolution >= "
                f"{constraints.min_resolution_minutes}min, got {requested_resolution}min"
            )
        if constraints.max_resolution_minutes and requested_resolution > constraints.max_resolution_minutes:
            raise ValueError(
                f"Model {manifest.model_id} requires resolution <= "
                f"{constraints.max_resolution_minutes}min, got {requested_resolution}min"
            )
    
    # 2. Horizon check
    requested_horizon = experiment_config.get("horizon_steps")
    if requested_horizon:
        if constraints.max_horizon_steps and requested_horizon > constraints.max_horizon_steps:
            raise ValueError(
                f"Model {manifest.model_id} supports max horizon "
                f"{constraints.max_horizon_steps} steps, got {requested_horizon}"
            )
    
    # 3. Covariate check
    requested_covariates = set(experiment_config.get("covariate_columns", []))
    available_covariates = set(constraints.optional_covariates)
    required_covariates = set(constraints.required_covariates)
    
    missing_required = required_covariates - requested_covariates
    if missing_required:
        raise ValueError(
            f"Model {manifest.model_id} requires covariates: {sorted(missing_required)}"
        )
    
    unavailable = requested_covariates - available_covariates - required_covariates
    if unavailable:
        logger.warning(
            f"Model {manifest.model_id} not trained on: {sorted(unavailable)}. "
            "These will be ignored."
        )
    
    # Use only covariates the model knows about
    validated_covariates = list(requested_covariates & (available_covariates | required_covariates))
    
    return {
        "horizon_steps": requested_horizon or training.output_chunk_length,
        "resolution_minutes": requested_resolution or training.trained_resolution_minutes,
        "covariate_columns": validated_covariates,
    }
```

### 4.4 Inference Call (Use Experiment Config)

**File:** `packages/ezcross-engine/ezcross_engine/forecasting/forecasters/darts_adapter.py`

```python
class ArtifactForecaster:
    def predict(self, ctx: ForecastContext) -> ForecastResult:
        # ctx.horizon now comes from EXPERIMENT, not manifest
        # ctx.resolution_minutes from EXPERIMENT
        # ctx.covariate_order from EXPERIMENT
        
        # Model adapts to runtime horizon via autoregression
        if ctx.horizon > self._manifest.training_config.output_chunk_length:
            logger.info(
                f"[Darts] Requested horizon {ctx.horizon} exceeds trained "
                f"{self._manifest.training_config.output_chunk_length}. "
                "Using autoregressive roll-forward."
            )
        
        forecast = self._artifact.predict(n=ctx.horizon)  # Darts handles autoregression
        return forecast
```

---

## 5. Implementation Roadmap

### Phase 1: Backward-Compatible Manifest Migration

**Goal:** Support both old and new manifest formats.

**Tasks:**
1. Add `training_config` and `inference_constraints` to new manifests
2. Loader falls back to root-level fields for old manifests
3. Validation logic checks constraints when present, skips when absent

**Code:**
```python
# packages/ezcross-engine/ezcross_engine/forecasting/models/__init__.py

def load_forecast_model(model_id: str) -> LoadedModel:
    manifest_dict = json.loads((model_dir / "model.json").read_text())
    
    # Backward compatibility: migrate old format
    if "training_config" not in manifest_dict:
        manifest_dict["training_config"] = {
            "input_chunk_length": manifest_dict.pop("input_chunk_length", None),
            "output_chunk_length": manifest_dict.pop("output_chunk_length", None),
            "trained_resolution_minutes": manifest_dict.pop("resolution_minutes", None),
            "trained_covariates": manifest_dict.pop("feature_columns", []),
        }
    
    if "inference_constraints" not in manifest_dict:
        # Old models: no runtime flexibility
        manifest_dict["inference_constraints"] = {
            "min_resolution_minutes": manifest_dict["training_config"]["trained_resolution_minutes"],
            "max_resolution_minutes": manifest_dict["training_config"]["trained_resolution_minutes"],
            "required_covariates": manifest_dict["training_config"]["trained_covariates"],
            "optional_covariates": [],
        }
    
    manifest = ModelManifest(**manifest_dict)
    # ... rest of loading
```

### Phase 2: Experiment Config Priority

**Goal:** Experiment parameters override manifest defaults.

**Tasks:**
1. Workflow calls `validate_inference_config(manifest, experiment)` before inference
2. ForecastContext built from **validated experiment config**, not manifest
3. Manifest used only for compatibility checks + fallback defaults

**Code:**
```python
# packages/ezcross-engine/ezcross_engine/forecasting/workflow.py

def _load_selected_models(
    algorithm_ids: list[str],
    model_selection: dict[str, str],
    experiment_config: dict[str, Any],  # NEW: pass experiment config
) -> dict[str, LoadedModel]:
    models = {}
    for algo_id in algorithm_ids:
        model_id = model_selection.get(algo_id)
        loaded = load_forecast_model(model_id)
        
        # Validate experiment config against model constraints
        validated_config = validate_inference_config(
            loaded.manifest,
            experiment_config,
        )
        
        # Store validated config with model for use in forecaster
        loaded.runtime_config = validated_config
        models[algo_id] = loaded
    
    return models
```

### Phase 3: Covariate Subsetting

**Goal:** Allow experiments to use subset of trained covariates.

**Tasks:**
1. Manifest lists `optional_covariates` (all trained features)
2. Experiment selects subset via `covariate_columns`
3. Darts adapter builds covariate TimeSeries with only selected columns
4. Model runs with fewer features (zero-padded or feature-drop depending on architecture)

**Note:** Requires model architecture to support variable-length covariate sets (most Darts models do via `future_covariates`).

### Phase 4: Resolution Flexibility

**Goal:** Allow experiments to use different resolutions (with resampling).

**Tasks:**
1. Manifest specifies `min_resolution_minutes`, `max_resolution_minutes`
2. Workflow resamples dataset to target resolution before inference
3. Model trained at 60min can run on 15min data (after upsampling) or 120min (after downsampling)

**Constraint:** Resolution must be compatible factor (15min → 60min OK, 17min → 60min requires interpolation).

---

## 6. Benefits

### 6.1 Model Reusability

**Before:** 10 scenarios × 3 resolutions × 4 horizons = **120 models**

**After:** 1 model → 120 experiment configurations

### 6.2 Experiment Flexibility

Users can:
- Run 7-day forecast with model trained for 1-day
- Use hourly model on 15-minute data (resampled)
- Select covariate subset (temperature-only vs full weather)
- Compare quantile strategies (`[0.1, 0.9]` vs `[0.05, 0.5, 0.95]`)

All with **same model artifact**.

### 6.3 Faster Iteration

**Current:** Retrain model (1–8 hours) → test experiment (5 min) → repeat

**Proposed:** Train once → test 10 experiment configs (5 min each) → iterate

### 6.4 Audit Trail

Results include both:
- `training_config` — what the model was trained with
- `inference_config` — what the experiment requested

Full provenance: "This forecast used model trained at 60min/24h, run at 15min/168h with temperature_2m only."

---

## 7. Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **Model trained at 60min fails at 15min** | Validation rejects incompatible resolutions before inference |
| **Covariate subset degrades accuracy** | Log warning when using fewer features; track `inferenceFallback` |
| **Horizon beyond trained causes extrapolation errors** | Darts autoregression handles this; metrics flag out-of-distribution |
| **Breaking change for existing manifests** | Phase 1 backward-compatibility loader supports old format |
| **Model doesn't support variable covariates** | Mark `required_covariates: [all]` in manifest; validation enforces |

---

## 8. Comparison Table — Before vs After

| Scenario | Current | Proposed |
|----------|---------|----------|
| **15min resolution, 7d horizon** | ❌ Need new model | ✅ Resample + autoregression |
| **Hourly, 1d vs 7d horizon** | ❌ Two models | ✅ Same model, different `n` |
| **Temperature-only forecast** | ❌ Retrain without other features | ✅ Select `["temperature_2m"]` |
| **Quantile 0.05–0.95 vs 0.1–0.9** | ✅ Already flexible | ✅ Already flexible |
| **Model compatibility check** | ❌ Silent failure or crash | ✅ Validation error before inference |
| **Audit trail** | ❌ Only manifest | ✅ Manifest + experiment config |

---

## 9. Recommended Next Steps

### Immediate (Week 1–2)
1. ✅ **Accept proposal** or request changes
2. 📝 **Create Phase 1 implementation plan** (backward-compatible migration)
3. 🔍 **Audit existing models** — which ones can support flexible inference?

### Short-term (Week 3–4)
4. 🛠️ **Implement Phase 1** — manifest migration + validation
5. 🧪 **Test with `innova-tide-load-v1`** — run same model with different horizons
6. 📊 **Measure accuracy impact** — does 7d forecast degrade vs 1d?

### Medium-term (Month 2–3)
7. 🛠️ **Implement Phase 2** — experiment config priority
8. 🛠️ **Implement Phase 3** — covariate subsetting
9. 📚 **Document new patterns** — update `model-artifacts/README.md`

### Long-term (Month 3+)
10. 🛠️ **Implement Phase 4** — resolution flexibility with resampling
11. 🏭 **Retrain models** with new `inference_constraints`
12. 🧹 **Deprecate old manifest format**

---

## 10. Conclusion

**Current architecture:** Tight coupling between model artifacts and inference scenarios forces model proliferation.

**Proposed architecture:** Separate model artifacts (immutable training metadata) from inference configuration (runtime parameters), following MLflow/Hugging Face/Darts patterns.

**Impact:**
- ✅ One model → many experiment configurations
- ✅ Faster iteration (no retraining for horizon/covariate changes)
- ✅ Better audit trail (training vs inference provenance)
- ✅ Industry-standard separation of concerns

**Risk:** Low — backward-compatible migration path, validation prevents incompatible configs.

**Recommendation:** Proceed with **Phase 1** (manifest migration) as proof-of-concept.


