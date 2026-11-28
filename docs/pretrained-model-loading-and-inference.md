# Pretrained Model Loading & Inference

**System:** DigiRES (ezcross-ems) — forecasting engine
**Last verified:** 2026-06-26 against the live codebase

This document explains how the app loads a pretrained forecasting model
(`.pkl` artifact) together with its tracking files (`model.json` manifest +
`.pkl.ckpt` PyTorch checkpoint) and runs inference end to end.

> Note on extension: the artifacts are **`.pkl`** (Darts/pickle), not `.pkt`.
> Neural models also ship a **`.pkl.ckpt`** PyTorch-Lightning checkpoint.

---

## 1. Where artifacts live

Default directory: `backend/model-artifacts/` (overridable via the
`EZCROSS_MODEL_DIR` environment variable).

`default_model_dir()` in
`packages/ezcross-engine/ezcross_engine/forecasting/models/__init__.py`:

```python
def default_model_dir() -> Path:
    configured = os.getenv("EZCROSS_MODEL_DIR")
    if configured:
        return Path(configured)
    return Path.cwd() / "model-artifacts"
```

Each model is one sub-directory named after its `model_id`.

### Actual on-disk state (2026-06-26)

```
backend/model-artifacts/
├── innova-tide-load-v1/        ← REAL trained model
│   ├── model.json      656 B
│   ├── model.pkl        ~29 MB   (Darts TiDEModel)
│   ├── model.pkl.ckpt   ~28 MB   (PyTorch-Lightning weights)
│   └── model.ckpt       ~28 MB   (duplicate checkpoint)
├── innova-gru-load-v1/         ← PLACEHOLDER
│   ├── model.json      558 B
│   └── model.pkl         98 B    (pickled dict {"demo": true}, NO weights)
├── innova-lstm-load-v1/        ← PLACEHOLDER
│   ├── model.json      561 B
│   └── model.pkl        100 B
└── innova-xgboost-load-v1/     ← PLACEHOLDER
    ├── model.json      570 B
    └── model.pkl        106 B
```

**Only `innova-tide-load-v1` is a real model.** The GRU/LSTM/XGBoost `.pkl`
files are ~100-byte pickled dicts (`{"model_id": ..., "demo": true}`) with no
`predict` method and no `.pkl.ckpt`. Selecting them does **not** crash the run —
inference catches the failure and falls back to a seasonal-naive forecast
(see §6). This matches the memory note `forecasting-investigation-2026-06-05`.

---

## 2. Tracking file: `model.json` manifest

Real TiDE manifest (`backend/model-artifacts/innova-tide-load-v1/model.json`):

```json
{
  "model_id": "innova-tide-load-v1",
  "model_name": "Innova TIDE Load",
  "model_version": 1,
  "algorithm_id": "tide",
  "target_role": "load",
  "resolution_minutes": 60,
  "horizon_steps": 24,
  "created_at": "2026-05-01T00:00:00+00:00",
  "artifact": "model.pkl",
  "artifact_sha256": "10c370cff0fd5b3b7a7addd9169d366617afde809aba68ed0ec7ef507f24dca5",
  "feature_columns": [
    "temperature_2m", "sunshine_duration", "shortwave_radiation",
    "relative_humidity_2m", "precipitation", "cloud_cover"
  ],
  "time_column": "DateTime",
  "input_chunk_length": 168,
  "output_chunk_length": 24,
  "compatible_engine_version": "0.1.0"
}
```

Validated by the frozen Pydantic model `ForecastModelManifest`
(`forecasting/models/__init__.py`). Field meanings:

| Field | Purpose |
|---|---|
| `model_id` | Unique id = directory name; used for path resolution |
| `artifact` | Filename of the main pickle (always `model.pkl`) |
| `artifact_sha256` | SHA-256 of `model.pkl`; integrity gate before load |
| `feature_columns` | **Ordered** covariate names — must match training order |
| `input_chunk_length` | Lookback window (timesteps); **required**, load fails if null |
| `output_chunk_length` | Forecast block length; **required**, load fails if null |
| `horizon_steps` | Manifest horizon adopted by the workflow (overrides UI value) |
| `resolution_minutes` | Data cadence (60 = hourly) |
| `target_role` | `load` / `pv` / `price` etc. |
| `algorithm_id` | `tide` / `lstm` / `gru` / `xgboost` — selects the Darts loader |

---

## 3. End-to-end call chain

```
POST /api/v1/experiments/{id}/run
  → run_experiment_task.delay(exp.id)                 # Celery dispatch
      backend/app/api/v1/endpoints/experiments.py:292

  → run_experiment_task(experiment_id)                # Celery worker
      backend/app/tasks/experiment_task.py:22
      (bridges sync Celery → async via run_async_task)

  → run_experiment(experiment_id, db)                 # service entry
      backend/app/services/experiment_runner.py:556

  → _run_dataset_forecast(...)                        # builds params
      backend/app/services/experiment_runner.py:331
      passes model_selection={algorithm_id: model_id}

  → run_forecasting_workflow(...)                     # engine orchestration
      packages/ezcross-engine/.../forecasting/workflow.py:259

  → _load_selected_models(...) → load_forecast_model(model_id)
      packages/ezcross-engine/.../forecasting/models/__init__.py

  → build_forecaster(algo, loaded_model) → ArtifactForecaster.predict(ctx)
      packages/ezcross-engine/.../forecasting/forecasters/darts_adapter.py
```

Heavy forecasting therefore runs **inside a Celery worker**, not in the request
thread. The endpoint returns immediately after `.delay()`.

---

## 4. Loading the artifact — `load_forecast_model(model_id)`

File: `packages/ezcross-engine/ezcross_engine/forecasting/models/__init__.py`

Steps, in order:

1. **Force CPU.** Sets `PYTORCH_ENABLE_MPS_FALLBACK=1` and
   `torch.set_default_device("cpu")` — Darts uses float64 which Apple MPS
   cannot convert.

2. **Resolve + validate manifest path** (`_manifest_path`). Rejects `model_id`
   containing `/`, `\`, `.`, `..`; resolves the path and asserts it stays inside
   the trusted root via `is_relative_to(root)` (path-traversal guard).

3. **Read + validate manifest** (`_read_manifest`) into `ForecastModelManifest`.
   Raises if `input_chunk_length` or `output_chunk_length` is missing; warns if
   `feature_columns` is empty.

4. **Resolve artifact path** (`_artifact_path`) = `<dir>/model.pkl`, again
   guarded to stay inside the trusted root.

5. **Integrity check.** Streams the file through SHA-256 and compares to
   `manifest.artifact_sha256`; mismatch raises `ForecastModelRegistryError`.

6. **Require the checkpoint** for neural models:
   ```python
   ckpt_path = artifact.with_suffix('.pkl.ckpt')
   if not ckpt_path.exists():
       raise ForecastModelRegistryError(f"Missing PyTorch checkpoint: {ckpt_path.name}")
   ```

7. **Algorithm-specific load:**
   ```python
   if algorithm_id == 'tide':
       loaded = TiDEModel.load(str(artifact), map_location="cpu", weights_only=False)
   elif algorithm_id in ('lstm', 'gru'):
       loaded = RNNModel.load(str(artifact), map_location="cpu", weights_only=False)
   elif algorithm_id == 'xgboost':
       loaded = XGBModel.load(str(artifact))
   else:
       with artifact.open("rb") as handle:
           loaded = pickle.load(handle)   # generic fallback
   ```
   `TiDEModel.load("model.pkl")` internally reads the sibling `model.pkl.ckpt`.
   `weights_only=False` is required to restore optimizer state (artifacts are
   trusted, local, and admin-uploaded).

Returns a `LoadedForecastModel(manifest, artifact, artifact_path)`.

> Placeholder models break at step 6/7: there is no `.pkl.ckpt`, so loading
> raises inside `_load_selected_models`, which re-raises a `ValueError`. For the
> primary algorithm this surfaces as a workflow error; in practice only `tide`
> is selectable end-to-end today.

---

## 5. The three artifact files explained

| File | Required for | Contents |
|---|---|---|
| `model.pkl` | all models | Darts model object: architecture, hyperparameters, metadata. For neural models this is the Darts wrapper; weights live in the checkpoint. |
| `model.pkl.ckpt` | TiDE/LSTM/GRU | PyTorch-Lightning checkpoint: trained `state_dict`, optimizer/scheduler state, epoch. Loaded automatically by `<Model>.load()`. |
| `model.json` | all models | Tracking manifest: metadata, training config, `feature_columns` order, SHA-256, engine compatibility. Read for discovery/validation **without** unpickling. |

`model.ckpt` (present for TiDE) is a duplicate of the checkpoint; the loader
uses the `.pkl.ckpt` variant. XGBoost keeps its weights inside `model.pkl` and
needs no checkpoint.

---

## 6. Inference — `ArtifactForecaster.predict(ctx)`

File: `packages/ezcross-engine/ezcross_engine/forecasting/forecasters/darts_adapter.py`

The adapter is duck-typed: any artifact exposing a callable `predict` is treated
as a Darts predictor. The whole body is wrapped so **inference never crashes the
run** — on any exception it logs a warning and returns a seasonal-naive forecast
with `fallback_triggered=True`.

Pipeline:

1. **Pin CPU** again (`torch.set_default_device("cpu")`, force
   `trainer_params={"accelerator": "cpu", "devices": 1}`) so the Lightning
   trainer used by `historical_forecasts` doesn't auto-pick MPS/CUDA.

2. **Build target series** on a real datetime index anchored at
   `ctx.start_timestamp` (the dataset's first real timestamp), frequency
   `f"{resolution_minutes}min"`.

3. **Scale the target** with `Scaler(global_fit=True)` fit on the **training
   slice only**, then transform the full series. Pretrained models expect scaled
   inputs identical to their training pipeline.

4. **Build + scale covariates** in the manifest's `feature_columns` order, cast
   to `float32`. The order is validated against the manifest and logged as an
   error on mismatch (wrong order → wrong/failed inference).

5. **Choose covariate kind:** `future_covariates` for TiDE/LSTM/GRU/TFT/TSMixer;
   `past_covariates` for transformer/nbeats/randomforest/xgboost
   (`_get_covariate_arg_name`).

6. **Run a rolling backtest** with `historical_forecasts(...)`:
   `start = train_end + 1 step`, `forecast_horizon = output_chunk_length`,
   `stride = output_chunk_length`, `retrain=False`, `num_samples=1` for
   deterministic models (probabilistic only when the model supports sampling).
   This re-anchors on real actuals each block instead of feeding predictions
   back — matching the Innova notebook methodology.

7. **Inverse-transform** the scaled forecast back to original units, take the
   per-step median, then truncate/pad to the requested horizon.

8. **Quantile bands:** if the model is deterministic, bands are synthesised from
   training residuals (`residual_quantile_bands`); if probabilistic, from the
   sampled paths.

Output: `ForecastResult(point=[...], quantiles={level: [...]})`.

---

## 7. Workflow output

`run_forecasting_workflow` assembles (workflow.py):
- `metrics` — selected KPIs (mae, rmse, mape, r2, smape; optionally pinball,
  crps, coverage)
- `chartData` / `forecastRows` — per-timestamp actual vs forecasted (+ p10/p50/p90)
- `forecastConfig` — dataset, horizon, resolution, **`modelId`**,
  **`artifactSha256`**, covariate columns, etc.
- `split` — train/validation row counts and boundary timestamps
- `perAlgorithm` — per-algorithm status incl. **`inferenceFallback`** (True means
  the selected model did NOT run and metrics come from the baseline)

The workflow also **adopts the manifest horizon**: if the model's
`horizon_steps` differs from the UI value, it overrides to the manifest value so
output blocks align with the trained `output_chunk_length`.

---

## 8. Upload & registry endpoints

File: `backend/app/api/v1/endpoints/models.py`

| Method | Route | Auth | Action |
|---|---|---|---|
| GET | `/api/v1/models` | any authenticated user | list manifests, filter by algorithm/role/resolution/horizon |
| POST | `/api/v1/models` | **ADMIN/OPERATOR only** | upload artifact, write `model.pkl` + `model.json` |
| DELETE | `/api/v1/models/{model_id}` | **ADMIN/OPERATOR only** | `shutil.rmtree` the model dir |

Upload specifics:
- Allowed extensions: `.pkl`, `.pt`, `.pth`; max 500 MB.
- `model_id` is **server-generated** as `{algorithm}-{role}-v{version}` — clients
  never supply raw paths (traversal prevention).
- Server computes SHA-256 and writes the manifest.

**Security:** `pickle.load` / `Model.load` execute arbitrary code. Upload is
intentionally gated to ADMIN/OPERATOR; never expose it to ordinary users.

> Caveat: the manifest written by the upload endpoint does **not** include
> `input_chunk_length` / `output_chunk_length`. Those are required by
> `load_forecast_model`, so an uploaded neural model also needs a manifest
> carrying both chunk lengths (and the sibling `.pkl.ckpt`) to be runnable.

---

## 9. Frontend touch points

- API client: `frontend/lib/api/models.ts` (`getForecastModels`,
  `getModelComparison`) — maps snake_case API → camelCase `ForecastModel`.
- Comparison UI: `frontend/components/experiments/model-comparison-table.tsx`.

---

## 10. Quick verification

```bash
cd backend
# Load the real model and print its manifest
.venv/bin/python -c "
from ezcross_engine.forecasting.models import load_forecast_model
m = load_forecast_model('innova-tide-load-v1')
print(m.manifest.model_name, '| features:', m.manifest.feature_columns)
print('artifact:', type(m.artifact).__name__)
"

# Confirm artifact integrity matches the manifest hash
cd model-artifacts/innova-tide-load-v1 && shasum -a 256 model.pkl
# compare against artifact_sha256 in model.json
```

---

## Key file reference

| Concern | File |
|---|---|
| Registry load / manifest / integrity | `packages/ezcross-engine/ezcross_engine/forecasting/models/__init__.py` |
| Inference adapter (scaling, backtest) | `packages/ezcross-engine/ezcross_engine/forecasting/forecasters/darts_adapter.py` |
| Workflow orchestration | `packages/ezcross-engine/ezcross_engine/forecasting/workflow.py` |
| Service entry | `backend/app/services/experiment_runner.py` (`run_experiment`, `_run_dataset_forecast`) |
| Celery task | `backend/app/tasks/experiment_task.py` |
| API trigger | `backend/app/api/v1/endpoints/experiments.py` (`.delay`) |
| Upload / list / delete | `backend/app/api/v1/endpoints/models.py` |
| Frontend client | `frontend/lib/api/models.ts` |

---

---

## 11. Full experiment lifecycle — create to completion

This section expands §3's call chain to show the complete workflow: database
creation, status transitions, Celery dispatch, execution, progress updates,
result persistence, and SSE streaming.

### 11.1 Frontend → Create Experiment

**User action:** Click "Run Experiment" in the UI

**Request:**
```http
POST /api/v1/experiments
Content-Type: application/json
Authorization: Bearer <JWT>

{
  "name": "TiDE Load Forecast",
  "service": "forecasting",
  "engine_id": "ezcross-v0.1",
  "dataset_id": 42,
  "target_column": "load",
  "covariate_columns": ["temperature_2m", "sunshine_duration", ...],
  "algorithm_ids": ["tide"],
  "kpi_ids": ["mae", "rmse", "smape"],
  "forecast_horizon_days": 60,
  "model_selection": {
    "tide": "innova-tide-load-v1"
  }
}
```

### 11.2 Endpoint → Create DB Row + Enqueue Task

**File:** `backend/app/api/v1/endpoints/experiments.py:251`

```python
@router.post("/experiments", ...)
async def create_experiment_endpoint(payload, db, current_user):
    # 1. Validate engine_id exists
    if payload.engine_id not in _valid_engine_ids():
        raise HTTPException(422, "Unknown engine_id")
    
    # 2. Create experiment row (status=QUEUED, logs=[])
    exp = await create_experiment(
        db,
        created_by=current_user.id,
        name=payload.name,
        service="forecasting",
        dataset_id=payload.dataset_id,
        target_column=payload.target_column,
        covariate_columns=payload.covariate_columns,
        algorithm_ids=payload.algorithm_ids,
        model_selection=payload.model_selection,
        # ... all other fields
    )
    # exp.status = ExperimentStatus.QUEUED at creation (repository.py:100)
    
    # 3. Dispatch Celery task (non-blocking)
    result = run_experiment_task.delay(exp.id)
    
    # 4. Store Celery task_id in DB
    exp = await update_experiment_status(
        db, exp, ExperimentStatus.QUEUED, task_id=str(result.id)
    )
    
    # 5. Return immediately (task runs in background)
    return ExperimentOut.from_orm_model(exp)
```

**Database state after this step:**

| Field | Value |
|---|---|
| `id` | 123 (auto-incremented) |
| `status` | `QUEUED` |
| `task_id` | `"abc123-celery-task-uuid"` |
| `logs` | `[]` |
| `results` | `null` |
| `progress_pct` | `null` |
| `created_at` | `2026-06-26T14:30:00Z` |
| `started_at` | `null` |
| `completed_at` | `null` |

**Response to frontend:**
```json
{
  "id": 123,
  "status": "QUEUED",
  "task_id": "abc123-celery-task-uuid",
  ...
}
```

### 11.3 Celery Worker → Pick Up Task

**File:** `backend/app/tasks/experiment_task.py:22`

```python
@celery_app.task(bind=True, name="experiment.run", max_retries=0)
def run_experiment_task(self, experiment_id: int):
    # 1. Update Celery task state (for Celery result backend)
    self.update_state(state="PROGRESS", meta={"percent": 0, "step": "starting"})
    
    # 2. Bridge sync Celery → async runner
    async def _run(eid: int):
        async with AsyncSessionLocal() as db:
            await run_experiment(eid, db)  # The real work
    
    try:
        self.update_state(state="PROGRESS", meta={"percent": 5, "step": "running"})
        run_async_task(lambda: _run(experiment_id))  # Runs new event loop
        return {"status": "COMPLETED", "experiment_id": experiment_id}
    except Exception as exc:
        return {"status": "FAILED", "experiment_id": experiment_id, "error": str(exc)}
```

**Key:** The task immediately spawns an async context and delegates to
`run_experiment`, which handles all DB updates internally.

### 11.4 Experiment Runner → Orchestrate + Persist

**File:** `backend/app/services/experiment_runner.py:556`

**Entry:** `async def run_experiment(experiment_id: int, db: AsyncSession)`

#### Phase 1: Mark RUNNING

```python
exp = await get_experiment(db, experiment_id)
started_at = datetime.now(UTC)

await update_experiment_status(
    db, exp, ExperimentStatus.RUNNING, started_at=started_at
)
await update_experiment_progress(
    db, exp,
    progress_pct=5,
    log_entry="2026-06-26 14:30:05 Loading environment data..."
)
```

**Database update:**
- `status` → `RUNNING`
- `started_at` → `2026-06-26T14:30:05Z`
- `progress_pct` → `5`
- `logs` → `["2026-06-26 14:30:05 Loading environment data..."]`

#### Phase 2: Load Dataset + Resolve Inputs

```python
if exp.service == "forecasting":
    dataset = await get_dataset_by_id(db, exp.dataset_id)
    dataset_path = UPLOAD_DIR / dataset.file_path
    
    # Resolve any weather or coupled forecast inputs
    resolved_inputs = await _resolve_forecast_time_series_inputs(db, exp)
```

#### Phase 3: Run Forecasting Workflow (progress 5 → 55 → 100)

```python
await update_experiment_progress(
    db, exp,
    progress_pct=55,
    log_entry="2026-06-26 14:30:10 Running dataset-backed forecasting workflow..."
)

# Capture workflow logs in memory
workflow_logs = []
def _log_to_memory(message: str):
    workflow_logs.append(f"2026-06-26 14:30:15 {message}")

# THE CORE FORECASTING CALL (see §3 for full chain)
forecast_results = _run_dataset_forecast(
    exp,
    dataset_path,
    time_series_inputs=resolved_inputs,
    log_callback=_log_to_memory,  # Workflow logs feed here
)
# Returns: dict with keys metrics, chartData, forecastRows, forecastConfig, split, perAlgorithm
```

**Workflow logs captured during execution:**
```python
workflow_logs = [
    "2026-06-26 14:30:15 [Workflow] Starting forecasting workflow",
    "2026-06-26 14:30:15 [Data] Dataset shape: 8760 rows, 24 rows/day, resolution: 1h",
    "2026-06-26 14:30:15 [Model] Loaded 1 model(s)",
    "2026-06-26 14:30:16 [Inference] Using pre-trained model: Innova TIDE Load v1",
    "2026-06-26 14:30:16 [Darts] Scaling target series with Scaler(global_fit=True)",
    "2026-06-26 14:30:17 [Darts] Running historical_forecasts from 2024-03-01 00:00:00",
    "2026-06-26 14:30:25 [Darts] Generated 1440 forecast points",
    "2026-06-26 14:30:25 [Inference] Inference complete: 1440 points generated",
    "2026-06-26 14:30:25 [Metrics] Calculated metrics: {'mae': 45.2, 'rmse': 67.8, ...}",
]
```

#### Phase 4: Persist Results + Mark COMPLETED

```python
# Batch-append all workflow logs
for log_entry in workflow_logs:
    exp.logs = [*exp.logs, log_entry]
flag_modified(exp, "logs")  # SQLAlchemy JSON array change detection
await db.commit()

completed_at = datetime.now(UTC)
duration_sec = (completed_at - started_at).total_seconds()

# Persist results (repository.py:186)
await update_experiment_results(
    db, exp,
    results=forecast_results,  # Full dict written to JSONB column
    progress_pct=100,
)

# Mark COMPLETED
await update_experiment_status(
    db, exp,
    ExperimentStatus.COMPLETED,
    completed_at=completed_at,
    duration_sec=duration_sec,
)
```

**Final database state:**

| Field | Value |
|---|---|
| `status` | `COMPLETED` |
| `progress_pct` | `100` |
| `results` | `{ "metrics": {...}, "chartData": [...], "forecastRows": [...], ... }` |
| `logs` | `["2026-06-26 14:30:05 Loading...", "2026-06-26 14:30:15 [Workflow]...", ...]` |
| `started_at` | `2026-06-26T14:30:05Z` |
| `completed_at` | `2026-06-26T14:30:25Z` |
| `duration_sec` | `20.3` |
| `error_message` | `null` |

#### Phase 5: Error Handling

If any exception occurs:

```python
except Exception as exc:
    completed_at = datetime.now(UTC)
    duration_sec = (completed_at - started_at).total_seconds()
    
    if exp is not None:
        await update_experiment_status(
            db, exp,
            ExperimentStatus.FAILED,
            error_message=str(exc),
            completed_at=completed_at,
            duration_sec=duration_sec,
        )
    raise  # Re-raise so Celery task records failure
```

**Database on failure:**
- `status` → `FAILED`
- `error_message` → `"Model 'innova-gru-load-v1' could not be loaded: Missing PyTorch checkpoint"`
- `completed_at` set, `duration_sec` recorded

### 11.5 Frontend → Poll or Stream Progress

#### Option 1: Polling (GET /experiments/{id})

**Frontend polls every 2 seconds:**
```javascript
async function pollExperiment(id) {
  while (true) {
    const exp = await fetch(`/api/v1/experiments/${id}`).then(r => r.json())
    updateUI(exp.status, exp.progress_pct, exp.logs)
    
    if (exp.status === 'COMPLETED' || exp.status === 'FAILED') {
      return exp  // Final state with full results
    }
    
    await sleep(2000)
  }
}
```

#### Option 2: Server-Sent Events (GET /experiments/{id}/stream)

**File:** `backend/app/api/v1/endpoints/experiments.py:610`

**Frontend opens SSE stream:**
```javascript
const eventSource = new EventSource(`/api/v1/experiments/${id}/stream`)

eventSource.onmessage = (event) => {
  const { status, progress_pct, log } = JSON.parse(event.data)
  updateUI(status, progress_pct, log)
}

eventSource.addEventListener('done', (event) => {
  eventSource.close()
  fetchFinalResults(id)  // GET /experiments/{id} for full results
})
```

**Server generator (simplified):**
```python
async def _sse_generator(db, experiment_id, user_id):
    while True:
        exp = await get_experiment(db, experiment_id)
        
        # Emit progress update
        yield f"data: {json.dumps({
            'status': exp.status.value,
            'progress_pct': exp.progress_pct,
            'log': exp.logs[-1] if exp.logs else None
        })}\n\n"
        
        # Stop on terminal status
        if exp.status in {ExperimentStatus.COMPLETED, ExperimentStatus.FAILED}:
            yield f"event: done\ndata: {json.dumps({'status': exp.status.value, 'done': True})}\n\n"
            return
        
        await asyncio.sleep(1.5)  # Poll DB every 1.5s
```

**SSE event sequence:**
```
data: {"status": "QUEUED", "progress_pct": null, "log": null}

data: {"status": "RUNNING", "progress_pct": 5, "log": "2026-06-26 14:30:05 Loading environment data..."}

data: {"status": "RUNNING", "progress_pct": 55, "log": "2026-06-26 14:30:10 Running dataset-backed forecasting workflow..."}

data: {"status": "RUNNING", "progress_pct": 100, "log": "2026-06-26 14:30:25 [Metrics] Calculated metrics: ..."}

event: done
data: {"status": "COMPLETED", "done": true}
```

### 11.6 Status Transition Diagram

```
          POST /experiments
                 │
                 v
         ┌──────────────┐
         │   QUEUED     │  ← DB row created, task_id stored
         └──────┬───────┘
                │ Celery picks up task
                v
         ┌──────────────┐
         │   RUNNING    │  ← started_at set, progress_pct=5
         └──────┬───────┘
                │ Workflow executes, logs appended
                │ progress: 5 → 55 → 100
                v
      ┌─────────┴─────────┐
      │                   │
      v                   v
┌────────────┐    ┌──────────────┐
│ COMPLETED  │    │   FAILED     │
│            │    │              │
│ results ✓  │    │ error_msg ✓  │
│ duration ✓ │    │ duration ✓   │
└────────────┘    └──────────────┘
```

### 11.7 Result Structure (JSONB `results` column)

After workflow completion, the `results` column contains:

```json
{
  "metrics": {
    "mae": 45.2,
    "rmse": 67.8,
    "mape": 5.3,
    "r2": 0.89,
    "smape": 12.3
  },
  "chartData": [
    {"t": "D1 00:00", "day": 1, "actual": 120.5, "forecasted": 118.3, "p10": 110.2, "p90": 126.4},
    {"t": "D1 01:00", "day": 1, "actual": 115.2, "forecasted": 116.8, "p10": 108.5, "p90": 125.1},
    ...
  ],
  "forecastRows": [
    {
      "timestamp": "2024-03-01T00:00:00Z",
      "actual": 120.5,
      "forecasted": 118.3,
      "error": -2.2,
      "absoluteError": 2.2,
      "targetRole": "load",
      "modelName": "Innova TIDE Load",
      "modelVersion": 1,
      "modelId": "innova-tide-load-v1",
      "algorithmId": "tide",
      "quantiles": {"0.1": 110.2, "0.5": 118.3, "0.9": 126.4},
      "temperature_2m": 15.3,
      "sunshine_duration": 8.2,
      ...
    },
    ...
  ],
  "forecastConfig": {
    "dataset": "innova_2024.csv",
    "timeColumn": "DateTime",
    "targetColumn": "load",
    "covariateColumns": ["temperature_2m", "sunshine_duration", ...],
    "validationDays": 60,
    "rowsPerDay": 24,
    "resolution": "1h",
    "resolutionMinutes": 60,
    "forecastHorizonSteps": 24,
    "modelId": "innova-tide-load-v1",
    "modelName": "Innova TIDE Load",
    "modelVersion": 1,
    "algorithmId": "tide",
    "artifactSha256": "10c370cff0fd5b3b7a7addd9169d366617afde809aba68ed0ec7ef507f24dca5",
    "targetRole": "load",
    "updateTime": "2026-06-26T14:30:25Z"
  },
  "split": {
    "mode": "time",
    "trainRows": 7320,
    "validationRows": 1440,
    "trainStart": "2024-01-01T00:00:00Z",
    "trainEnd": "2024-10-31T23:00:00Z",
    "validationStart": "2024-11-01T00:00:00Z",
    "validationEnd": "2024-12-30T23:00:00Z"
  },
  "perAlgorithm": {
    "tide": {
      "status": "completed",
      "model": "innova-tide-load-v1",
      "modelName": "Innova TIDE Load",
      "modelVersion": 1,
      "artifactSha256": "10c370cff0fd5b3b7a7addd9169d366617afde809aba68ed0ec7ef507f24dca5",
      "horizon": "24 steps",
      "resolution": "1h",
      "targetColumn": "load",
      "targetRole": "load",
      "covariateColumns": ["temperature_2m", ...],
      "updateTime": "2026-06-26T14:30:25Z",
      "kpis": {"mae": 45.2, "rmse": 67.8, ...},
      "inferenceFallback": false
    }
  }
}
```

**Key result fields:**
- `metrics` — top-level KPIs for the primary algorithm
- `chartData` — lightweight points for UI charts (D1 00:00 labels)
- `forecastRows` — full per-timestamp data + covariates (for CSV export)
- `forecastConfig` — complete run configuration + model provenance
- `split` — train/validation boundary timestamps
- `perAlgorithm[algo].inferenceFallback` — `true` if model failed and fell back to seasonal-naive

### 11.8 Repository Functions (Database Layer)

**File:** `backend/app/repositories/experiment_repository.py`

| Function | Purpose | DB Columns Updated |
|---|---|---|
| `create_experiment` | Insert new row | All config fields, `status=QUEUED`, `logs=[]` |
| `update_experiment_status` | Transition status | `status`, `task_id`, `started_at`, `completed_at`, `duration_sec`, `error_message` |
| `update_experiment_progress` | Log + progress | `progress_pct`, append to `logs[]` |
| `update_experiment_results` | Persist results | `results` (JSONB), `progress_pct` |

**Status transitions enforced implicitly** (no state machine validation — last write wins).

---

## Summary

### Quick reference: create to result

1. **POST /experiments** → `create_experiment` DB row (`status=QUEUED`) + `run_experiment_task.delay()` Celery dispatch
2. **Celery worker** → `run_experiment_task` bridges sync → async, spawns `run_experiment()`
3. **run_experiment()** orchestrator:
   - Mark `RUNNING`, `progress_pct=5`
   - Load dataset/environment
   - Call `_run_dataset_forecast()` → `run_forecasting_workflow()` (§3 chain)
   - Workflow calls `load_forecast_model()` (§4) → `ArtifactForecaster.predict()` (§6)
   - Batch-append workflow logs
   - Write results to JSONB `results` column
   - Mark `COMPLETED`, `progress_pct=100`
4. **Frontend** polls `GET /experiments/{id}` or streams `GET /experiments/{id}/stream` (SSE)
5. **Final fetch** `GET /experiments/{id}` returns full `results` object with metrics, chartData, forecastRows

### Model loading in context

The model loading documented in §4–6 happens **inside step 3** above, specifically:

```
run_experiment
  → _run_dataset_forecast (experiment_runner.py:331)
    → run_forecasting_workflow (workflow.py:259)
      → _load_selected_models (workflow.py:455)
        → load_forecast_model (models/__init__.py)  ← §4 manifest + artifact load
      → build_forecaster (forecasters/__init__.py)
        → ArtifactForecaster.predict (darts_adapter.py)  ← §6 scaling + inference
```

The workflow returns a results dict, which the runner persists to the `results` column.
