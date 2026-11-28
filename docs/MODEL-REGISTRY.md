# Model Registry — Pre-trained Forecasting Artifacts

> **Audience:** Platform operators and ML engineers who want to plug their own trained models into DigiRES forecasting experiments.

---

## Overview

DigiRES supports two forecasting tiers:

| Tier | Models | When used |
|---|---|---|
| **Baseline** | Seasonal-naive, ETS, Quantile-GBM | Always available, no artifact needed |
| **Registry** | Your trained Darts/PyTorch `.pkl` file | When a matching model ID is registered for the algorithm |

The **model registry** is a directory of operator-managed artifacts. Each artifact is SHA-256 verified on load and must expose a Darts-compatible `.predict()` method. The registry is never written by end-users — only by admins via the upload API or by operators placing files directly.

---

## Directory Layout

```
$EZCROSS_MODEL_DIR/              # default: ./backend/model-artifacts/
│
├── innova-tide-load-v1/         # model_id (directory name)
│   ├── model.json               # manifest — required
│   └── model.pkl                # artifact — required
│
├── innova-lstm-load-v1/
│   ├── model.json
│   └── model.pkl
│
└── my-xgboost-pv-v2/
    ├── model.json
    └── model.pt                 # .pt and .pth are also accepted
```

Set the directory via environment variable:

```bash
# backend/.env
EZCROSS_MODEL_DIR=/opt/digires/model-artifacts
```

---

## Manifest (`model.json`)

Every model directory must contain a `model.json` that describes the artifact. The engine validates this on every load.

```json
{
  "model_id": "innova-tide-load-v1",
  "model_name": "Innova TiDE Load Forecaster",
  "model_version": 1,
  "algorithm_id": "tide",
  "target_role": "load",
  "resolution_minutes": 15,
  "horizon_steps": 96,
  "created_at": "2026-05-01T00:00:00+00:00",
  "artifact": "model.pkl",
  "artifact_sha256": "e3b0c44298fc1c149afb...",
  "feature_columns": ["load", "temperature", "price"],
  "time_column": "DateTime",
  "input_chunk_length": 168,
  "output_chunk_length": 96,
  "compatible_engine_version": "0.1.0"
}
```

### Field reference

| Field | Type | Required | Description |
|---|---|---|---|
| `model_id` | `string` | ✅ | Unique ID — must match the directory name |
| `model_name` | `string` | ✅ | Human-readable display name |
| `model_version` | `integer ≥ 1` | ✅ | Increment on each retrain |
| `algorithm_id` | `string` | ✅ | Matches a wizard algorithm: `tide`, `lstm`, `gru`, `xgboost` |
| `target_role` | `string` | ✅ | Forecasting target: `load`, `pv`, `heat`, `price` |
| `resolution_minutes` | `integer > 0` | ✅ | Dataset cadence: `15`, `30`, `60` |
| `horizon_steps` | `integer > 0` | ✅ | Max steps the model can forecast ahead |
| `created_at` | `ISO 8601 datetime` | ✅ | When the artifact was generated |
| `artifact` | `string` | ✅ | Filename relative to the model directory |
| `artifact_sha256` | `64-char hex` | ✅ | SHA-256 of the artifact bytes — verified on every load |
| `feature_columns` | `string[]` | | Column names the model expects as input features |
| `time_column` | `string` | | Name of the timestamp column in training data |
| `input_chunk_length` | `integer` | | Darts lookback window (used to slice covariates) |
| `output_chunk_length` | `integer` | | Darts output horizon |
| `compatible_engine_version` | `string` | | Semver of the engine the model was trained with |

---

## How to Register a Model

### Option A — Upload API (recommended)

`POST /api/v1/models` — requires **ADMIN** or **OPERATOR** role.

```bash
curl -X POST https://your-digires-host/api/v1/models \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -F "artifact=@/path/to/model.pkl" \
  -F "model_name=My TiDE Load v1" \
  -F "algorithm_id=tide" \
  -F "target_role=load" \
  -F "resolution_minutes=15" \
  -F "horizon_steps=96" \
  -F "model_version=1" \
  -F "feature_columns=load,temperature"
```

The server:
1. Validates extension (`.pkl`, `.pt`, `.pth`) and size (≤ 500 MB)
2. Generates a traversal-safe `model_id` from `algorithm_id-target_role-vN`
3. Computes SHA-256 of the uploaded bytes
4. Writes `model.pkl` + `model.json` under `$EZCROSS_MODEL_DIR/<model_id>/`
5. Returns the `ForecastModelOut` schema

> ⚠️ **Security note:** The upload endpoint calls `pickle.load()` on the artifact. Only upload artifacts you generated yourself. Never accept `.pkl` files from untrusted sources.

### Option B — Manual placement (operator-only)

```bash
# 1. Copy artifact
mkdir -p $EZCROSS_MODEL_DIR/innova-tide-load-v1
cp model.pkl $EZCROSS_MODEL_DIR/innova-tide-load-v1/

# 2. Compute SHA-256
sha256sum model.pkl
# → e3b0c44298fc1c149afb...  model.pkl

# 3. Write manifest
cat > $EZCROSS_MODEL_DIR/innova-tide-load-v1/model.json <<EOF
{
  "model_id": "innova-tide-load-v1",
  "model_name": "Innova TiDE Load v1",
  "model_version": 1,
  "algorithm_id": "tide",
  "target_role": "load",
  "resolution_minutes": 15,
  "horizon_steps": 96,
  "created_at": "2026-05-01T00:00:00+00:00",
  "artifact": "model.pkl",
  "artifact_sha256": "e3b0c44298fc1c149afb...",
  "feature_columns": ["load", "temperature"]
}
EOF
```

---

## How the Engine Loads a `.pkl`

The full call chain from an experiment run to inference:

```
POST /api/v1/experiments
  └─ run_experiment_task.delay(exp.id)               # Celery
      └─ experiment_runner.run_experiment()
          └─ _run_dataset_forecast(exp, dataset_path)
              └─ run_forecasting_workflow(
                   model_selection={"tide": "innova-tide-load-v1"},
                   algorithm_ids=["tide"],
                   ...
                 )
                  │
                  ├─ _load_selected_models()
                  │   └─ load_forecast_model("innova-tide-load-v1")
                  │         ├─ resolve path:  $MODEL_DIR/innova-tide-load-v1/model.json
                  │         ├─ validate manifest (Pydantic)
                  │         ├─ verify SHA-256 of artifact
                  │         └─ pickle.load(model.pkl)  ◀─ artifact loaded here
                  │               → LoadedForecastModel(manifest, artifact, path)
                  │
                  └─ build_forecaster(algorithm_id, loaded_model)
                      ├─ is_predictable(artifact)?   # callable .predict() ?
                      │   YES → ArtifactForecaster(artifact)    ← real inference
                      │   NO  → SeasonalNaiveForecaster()       ← fallback
                      │
                      └─ forecaster.predict(ForecastContext)
                          └─ artifact.predict(
                               n=horizon_steps,
                               series=history_ts,    # Darts TimeSeries
                               num_samples=200,      # for probabilistic output
                             )
```

### Source file map

| File | What it does |
|---|---|
| `packages/ezcross-engine/ezcross_engine/forecasting/models/__init__.py` | `load_forecast_model()` — path resolution, SHA-256 check, `pickle.load()` |
| `packages/ezcross-engine/ezcross_engine/forecasting/workflow.py` | `_load_selected_models()`, `build_forecaster()` |
| `packages/ezcross-engine/ezcross_engine/forecasting/forecasters/darts_adapter.py` | `ArtifactForecaster.predict()` — calls `artifact.predict(n=…)` |
| `packages/ezcross-engine/ezcross_engine/forecasting/forecasters/__init__.py` | `is_predictable()`, `build_forecaster()` dispatch |
| `backend/app/services/experiment_runner.py` | `_run_dataset_forecast()` — entry point from task |
| `backend/app/api/v1/endpoints/models.py` | `POST /models` upload endpoint |

---

## What Your Artifact Must Expose

The engine uses duck-typing — **any Python object with a `.predict()` method works**, not just Darts models.

```python
# Minimum interface required
artifact.predict(
    n=96,                          # int: steps to forecast
    series=darts_time_series,      # darts.TimeSeries: training history
    num_samples=200,               # int: Monte-Carlo samples for probabilistic output
)
# → must return a darts.TimeSeries (or array-compatible object)
```

For **deterministic models** (no uncertainty), set `num_samples=1`. The engine automatically falls back to empirical residual bands for the p10/p90 fan when only one sample is returned.

### Rolling forward

If `horizon_steps > manifest.horizon_steps`, the engine forecasts in blocks and rolls the history window forward automatically. Make sure your model is stateless (i.e. the same call to `.predict()` always returns the same output for the same input).

---

## Selecting a Model in the Wizard

Once registered, models appear automatically in the experiment wizard:

1. **Service** → Forecasting
2. **Dataset** → pick a CSV; the wizard fetches `/api/v1/models?target_role=load&resolution_minutes=15` to find compatible models
3. **Algorithms** → select `TiDE`; a **Model** dropdown appears listing all compatible registered models
4. The chosen model ID is stored in `experiment.model_selection: {"tide": "innova-tide-load-v1"}`

If no model is selected (or none is registered for that algorithm), the baseline seasonal-naive forecaster runs instead.

---

## Deleting a Model

```bash
# Via API (admin/operator only)
curl -X DELETE https://your-host/api/v1/models/innova-tide-load-v1 \
  -H "Authorization: Bearer $ADMIN_TOKEN"

# Or manually
rm -rf $EZCROSS_MODEL_DIR/innova-tide-load-v1/
```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Model not shown in wizard | `EZCROSS_MODEL_DIR` not set or wrong path | Check env var; confirm `model.json` exists |
| `ForecastModelRegistryError: hash mismatch` | Artifact was modified after manifest was written | Recompute SHA-256 and update `model.json` |
| Experiment uses seasonal-naive despite model selected | Artifact has no `.predict()` method | Ensure the unpickled object is a trained Darts model |
| `Could not load model artifact: …` | Pickle was built with a different Python/library version | Retrain and re-export with the same environment |
| Upload rejected with 403 | User is not ADMIN or OPERATOR | Promote the user's role or use manual placement |
| Upload rejected with 413 | Artifact > 500 MB | Compress or quantise the model before upload |

---

## Innova M1 (`innova_m1_tide`) — checkpoints without a manifest

Innova M1 is not a manifest artifact. It is Korea's day-ahead TiDE (trained on 2024, inference only) and brings its
own gate-safe weather, so a task selects no weather covariates for it. Nothing is copied into `EZCROSS_MODEL_DIR`: it
reads its inputs in place, read-only, from an `ioe-digires` checkout.

Set `IOE_DIGIRES_DIR` to that checkout (backend setting, default `../ioe-digires` next to this repo). Three paths are
derived from it:

```
$IOE_DIGIRES_DIR/
├── backend/model-artifacts/innova-m1/initial/             # model_A_hp2_L{48,96,168,240}[_shift][_w]_s{SEED}.pt + .pt.ckpt (both files per checkpoint)
└── tools/site-api-sim/data/innova_m1/
    ├── data/        # portfolio load, KNMI stations, ECMWF 18Z, ICON previous_day2 (see innova_m1_data.REQUIRED_FILES)
    └── reference/   # gate_safe_warm_w_s{42..46}.parquet, Korea's forecasts; only used by backend/scripts/check_d1_innova_m1.py
```

The catalog shows the model as available only when at least one checkpoint pair and all data files exist under `IOE_DIGIRES_DIR`
(otherwise `unavailable_reason` names the missing path), and lists the checkpoints found. A task picks one in `advanced_config.model_params.innova_m1_tide`
(`lookback_hours`, `output_hours`, `weather_aggregation`, `seed`; default 96 h, 40 h, weighted, seed 43) and the day-D
weather in `advanced_config.weather_source` (`mix`, `ec18`, `d2icon`). A value that is not installed is refused with
422; nothing is substituted. `test_start`/`test_end` are required (delivery days between 2025-01-01 and 2026-08-16).
The task's dataset must carry the Innova load (checked against the portfolio on the test days). `auto` never runs it.

Check D1 (January 2025 against Korea's seed-43 reference) after a run:

```bash
cd backend && python scripts/check_d1_innova_m1.py --experiment-id <id> --api-url http://localhost:8000/api/v1
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `EZCROSS_MODEL_DIR` | `./model-artifacts` | Trusted model directory (absolute path recommended) |
| `IOE_DIGIRES_DIR` | `../ioe-digires` | ioe-digires checkout Innova M1 reads checkpoints, data and reference from, read-only |

---

*Last updated: 2026-06-02 · Relates to: `feat: SOTA forecasting/optimization/viz/workflow overhaul`*
