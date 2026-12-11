# Plan: Forecasting / Optimization / Visualization / Workflow Overhaul (DigiRES EneCross)

> **Branch:** `feature/forecasting-overhaul` (off `dev`). Approved 2026-05-31.
> Original plan file: `~/.claude/plans/greedy-shimmying-mist.md`.

## Implementation Status (live)

**Done & verified** (additive, lint-clean, 18/18 engine forecasting tests green):
- **1A** Forecaster protocol + real inference wiring — `packages/ezcross-engine/ezcross_engine/forecasting/forecasters/` (`base`, `seasonal_naive`, `statistical` ETS, `quantile_gbm`, `darts_adapter` duck-typed `.predict` + graceful fallback, `residual_bands`, `__init__` `build_forecaster`); `workflow.py` dispatches via `build_forecaster`. New test: `tests/test_forecaster_dispatch.py`.
- **1B** Probabilistic output — `forecasting/metrics.py` (point/pinball/CRPS/coverage); rows carry `p10/p50/p90` + `quantiles`; `forecastConfig.quantileLevels`; `experiment_runner` defaults to a (0.1,0.5,0.9) fan.
- **1C** Backtesting — `forecasting/backtest.py` `historical_forecasts` (expanding window) → `results.backtest`; opt-in `backtest` kwarg.
- **1D** Open-Meteo crawler — `backend/app/services/weather/open_meteo.py` (archive=past, forecast=future, cache/retry/fallback) + config URLs; tests `backend/tests/services/test_open_meteo.py`. NOTE: placed in backend (engine stays pure) — deviation from plan's engine placement.
- **2A (backend half)** — `GET /models` registry endpoint: `backend/app/api/v1/endpoints/models.py` + `app/schemas/models.py`, wired in router.
- **Migration `6ce534179394`** — 8 new experiment columns (quantile_levels, backtest_config, weather_source, latitude, longitude, forecast_source_experiment_id, robust_quantile, parent_id self-FK).
- **1E** forecast→optimization coupling — `ExperimentCreate` fields + `create_experiment` + runner `_coupled_demand_values`.
- **2B** clone (`POST /experiments/{id}/clone`, sets `parent_id`) + dataset validation (`app/services/dataset_validation.py` wired into upload → `metadata_.validation`).
- **1F (backend half)** results export — `GET /experiments/{id}/export?format=json|csv`.
- Tests: `backend/tests/test_experiment_extras.py` + `tests/services/test_open_meteo.py` (13 pass).

- **1F (complete)** — export fixed; p10/p90 band in `ForecastChart`; view toggle (Forecast/Residuals); series-visibility chips; backtest leaderboard DS `DataTable`; pinball/crps/coverage KPI chips.
- **2A frontend (complete)** — `getForecastModels` in wizard; per-algorithm model `Select` in `step-algorithms.tsx`; `modelSelection` state driven by user.
- **1D complete** — `step-dataset.tsx` weather selector (Off/Open-Meteo/CSV); wizard `weatherSource`; `experiment_runner._run_dataset_forecast` injects Open-Meteo weather as temperature/irradiance role inputs.

**✅ MVP Complete.** All 8 MVP tasks done. 18/18 engine tests · 13/13 backend tests · `pnpm typecheck` passes · ruff-clean.

**✅ Second wave complete:**
- SSE progress stream (`GET /experiments/{id}/stream` + `EventSource` frontend)
- 2C Cross-experiment compare (`/experiments/compare?ids=`) 
- 2D Drift monitoring (`forecast_drift.py` + `/experiments/{id}/drift` + results page panel)
- Celery-beat scheduler (`ExperimentSchedule` model + migration + `/schedules` CRUD + beat task)
- **364 backend tests pass · 8 new second-wave tests**

**✅ Third wave complete:**
- `POST /models` (admin/operator-gated, 500 MB limit, traversal-proof model_id, sha256 integrity, manifest.json write) + `DELETE /models/{id}`.
- `croniter` installed; `_compute_next_run` now parses real cron expressions with graceful fallback.
- `app/(dashboard)/schedules/page.tsx` — schedule management UI (list, create dialog: interval + cron modes, enable/disable toggle, delete). Sidebar "Schedules" entry.
- Duplicate button on ExperimentCard → `cloneExperiment()` prepends clone to list.
- **371 backend tests pass · 7 new model/cron tests.**

**Remaining:** Pyomo/HiGHS MILP (defer — only when integer constraints needed), visual E2E (needs the containers and Redis).

**Notes:** Local infra uses brew **postgresql@15** (no container engine available); role `digires`/`digires_dev`, DBs `digires`+`digires_test` migrated to head; test with `DATABASE_URL=postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test`. Pre-existing unrelated failure on `dev`: `tests/test_lstm_forecasting.py::test_registry_lists_lstm_only_for_forecasting` (stale assertion). Live status also in memory `forecasting-overhaul-progress.md`.

---

## Context

DigiRES advertises a rebase.energy-style forecasting workflow — the experiment wizard offers **LSTM / TiDE / GRU / XGBoost** with "pre-trained compatible" tags, and a real model registry exists ([`forecasting/models/__init__.py`](../../packages/ezcross-engine/ezcross_engine/forecasting/models/__init__.py)) that SHA256-verifies and unpickles Darts/PyTorch artifacts. **But the platform never actually runs them.** [`run_forecasting_workflow`](../../packages/ezcross-engine/ezcross_engine/forecasting/workflow.py#L432) loads the selected model *only to read its manifest metadata*, then forecasts with `_seasonal_naive_forecast` regardless of choice. Forecasts are therefore point-only seasonal-naive: no real ML inference, no probabilistic bands, no backtesting, no weather/market ingestion, and optimization consumes only a single P50 profile.

This plan builds the **infrastructure around pluggable models** (the user will supply `.pkl` artifacts later — algorithm internals are out of scope), with a two-tier forecaster contract (fast statistical/GBM baseline + optional deep-learning artifact tier), probabilistic output, backtesting, forecast→optimization coupling, richer result visualization, and workflow automation. It is **additive and backward-compatible** throughout, sequenced as: **Phase 1 = real models + bands + backtest + viz now**, **Phase 2 = MLOps (registry UI, scheduling, monitoring) later**.

Industry references shaping the design: rebase.energy (create/train/deploy/monitor forecasting models at scale, GBDT + neural nets, probabilistic forecasts), Amperon (51-outcome probabilistic scenarios + backtests across ISOs), and GEFCom-style quantile/pinball evaluation. Common thread: **probabilistic point+quantile forecasts, rolling-origin backtests, a model registry, and automated recurring runs feeding optimization.**

---

## Current State & Key Gaps (verified in code)

| Area | Today | Gap |
|---|---|---|
| Forecast inference | `_seasonal_naive_forecast` always; model loaded for metadata only | Real model `.predict()` never called |
| Probabilistic | Point only (`actual`/`forecasted`) | No p10/p50/p90, no pinball/CRPS |
| Backtesting | Single train/validation split | No rolling-origin / per-fold metrics |
| Weather/covariates | Covariates flow as CSV roles; temperature synthetic | No known-future covariate concept, no NWP connector |
| Optimization | Engine `run_optimization` on single P50 profile; backend `optimization/` pkg unused by runner | Not uncertainty-aware; `ForecastBundle.pv_p10/p50/p90` exist but return identical values ([`data.py:202`](../../packages/ezcross-engine/ezcross_engine/data.py)) |
| Results viz | actual-vs-forecast line, KPI bars, dispatch stacked area | No fan/band, residual/error-over-horizon, backtest leaderboard, cross-experiment compare, results export, series toggles |
| Model registry | Filesystem under `EZCROSS_MODEL_DIR`; loader exists | No list/upload endpoint, not surfaced in wizard (hardcoded `preTrainedAlgorithmIds`) |
| Automation | Celery one-shot, interval polling | No scheduling, no clone, no SSE, no dataset validation |

Note: the `codex/rebase-forecasting` branch (`0f4813d`) is already an ancestor of `dev` — its registry + dataset refactor are **already merged**; this plan extends current `dev`.

---

## Guiding Principles
- **Additive only.** New optional kwargs (defaulted), new JSON keys (read with `.get`/`??`), new nullable columns. Every existing test stays green; point-only consumers untouched.
- **Pluggable models, two tiers.** A `Forecaster` protocol both baseline (numpy/statsmodels/LightGBM, no torch) and registry-loaded Darts artifacts satisfy. Baseline always works with zero extras; DL tier behind an optional extra.
- **No training at request time.** Baseline `fit` on the train slice is cheap/deterministic/seeded; DL tier is strictly inference (`.predict()`), never `.fit()`.
- **Alembic autogenerate only** — edit models, autogenerate, review, upgrade. Never hand-edit migrations.
- **Reuse-first UI, one consistent theme.** Extend existing components and option builders before creating anything new; new files only when no existing component can be parameterized. All UI follows the DigiRES design system — `@/components/ui` shadcn primitives, Lucide-only icons, color tokens (no hardcoded colors), `echarts-theme.ts` for charts. Conform to the `design-system-compliance` and `design-taste-frontend` skills; run the DS compliance check before merge. Match the existing visual language of the experiments/results pages exactly — no new layout idioms.

## SOTA ML-Platform Standards (architecture targets)
The platform is designed to the same standards as production forecasting platforms (rebase.energy, Amperon, Darts/MLflow ecosystems). Each is mapped to a concrete deliverable below, not left aspirational:
- **Probabilistic-first.** Every forecast carries point + quantile fan; evaluation uses proper scoring rules — **pinball loss, CRPS, and empirical coverage / interval-width** (GEFCom standard), not just MAE/RMSE. *(1B, 1C)*
- **Rigorous evaluation.** Rolling-origin / expanding-window backtests with per-fold + aggregate (mean ± std) metrics — never trust a single split. *(1C)*
- **Versioned model registry with lineage.** Immutable manifests (`model_id`, `model_version`, `algorithm_id`, `target_role`, resolution, horizon, `feature_columns`, `artifact_sha256`, `compatible_engine_version`, `created_at`); content-addressed (SHA256) artifacts; every forecast records which `model_id`+version produced it (already in `forecastConfig`/`perAlgorithm`). *(2A)*
- **Experiment tracking & reproducibility.** Each run persists config + data window + git/engine version + seed + metrics + artifact reference, so any result is reproducible and comparable (cross-experiment compare = a leaderboard). *(1F/2C; existing `Experiment.results` extended)*
- **Feature/covariate management.** Declared covariate roles with PAST vs known-FUTURE semantics and a pluggable provider layer (CSV / live weather crawl), preventing target leakage. *(1D)*
- **Monitoring & drift.** Forecast-accuracy tracking over time and input-distribution/data-drift checks feeding alerts; backtest metrics stored per run enable accuracy-trend dashboards. *(2D, new)*
- **Automation & scheduling.** Recurring retrain/forecast pipelines (rebase "deploy & monitor at scale"). *(2B)*
- **Safe artifact handling.** Operator-gated upload, SHA256 verification, engine-version compatibility enforcement — no unsafe pickle ingestion path. *(2A)*

---

## Phase 1 — Real Models Now

### 1A. Forecaster protocol + real inference wiring (engine)
New package `packages/ezcross-engine/ezcross_engine/forecasting/forecasters/`:
- `base.py` — `Forecaster` Protocol (`name`, `supports_quantiles`, `predict(history, horizon, quantile_levels) -> ForecastResult`), `ForecastInput` (frozen: `target_history`, `covariate_history`, `future_covariates`, `rows_per_day`, `resolution_minutes`, `timestamps`), `ForecastResult` (frozen: `point`, `quantiles: dict[float,list]|None`). Documents the inference-only / fit-on-history boundary.
- `seasonal_naive.py` — move existing `_seasonal_naive_forecast` here behind the protocol (zero deps). Default fallback for unknown DL ids with no model selected → keeps current tests green.
- `statistical.py` — ETS/ARIMA via `statsmodels` (optional extra); native prediction intervals → quantiles.
- `quantile_gbm.py` — LightGBM `objective="quantile"`, one model per level (existing `[lgbm]` extra); lag + calendar + covariate features from `ForecastInput`.
- `darts_adapter.py` — wraps a registry artifact; `model.predict(n=horizon, num_samples=N, ...)`, slices covariates per manifest `input_chunk_length`/`feature_columns`; enforces unused `compatible_engine_version` to fail fast (`[darts]` extra).
- `residual_bands.py` — empirical per-hour-of-day residual quantiles for point baselines.
- `__init__.py` — `BASELINE_REGISTRY` + `build_forecaster(algorithm_id, loaded_model, want_quantiles)`; optional adapter imports lazily try-guarded with clear `ValueError` if an extra is missing.

Changes in [`workflow.py`](../../packages/ezcross-engine/ezcross_engine/forecasting/workflow.py):
- Add helpers `_build_forecast_input()` and `_resolve_forecaster()`. If `model_selection[algorithm_id]` present → `load_forecast_model()` (keep existing SHA256 guard) → `DartsForecaster`; else → baseline tier by id.
- Replace the forecast-generation block (~lines 394–401) with `forecaster.predict(...)`. When the validation window exceeds `horizon_steps`, roll forward block-by-block (generalizes the current seasonal loop, honors the manifest guard at lines 189–194).
- New optional kwargs: `quantile_levels=()`, `backtest=None`, `covariate_source="csv"` — all defaulted, no caller breakage.
- `forecasting/__init__.py` exports `Forecaster`, `ForecastResult`, `build_forecaster`, `historical_forecasts`.

`pyproject.toml` extras: add `statsmodels`, `darts` (pulls torch); `forecast = [lgbm, statsmodels]` (no-torch baseline tier); extend `full` with `statsmodels, darts`.

### 1B. Probabilistic / quantile output (additive contract)
- Per `forecastRows[i]`: optional `p10`/`p50`/`p90` + `quantiles:{"0.1":…}` (omitted entirely when point-only).
- `chartData[i]`: optional `p10`/`p90` for band rendering.
- `forecastConfig.quantileLevels` (empty list = point-only).
- New `metrics.py`: `pinball_loss`, `crps_from_quantiles` (label CRPS approximate; require ≥5 quantiles). Extend `_SUPPORTED_KPIS` with `pinball`/`crps`; default KPI tuple unchanged.
- Sources: baselines → residual bands; quantile_gbm → native; ETS/ARIMA → interval→quantile; darts → `num_samples` sampling.

### 1C. Backtesting (rolling-origin)
- New `backtest.py`: `historical_forecasts(forecaster, input, *, start, stride, horizon, expanding=True)` reusing `Forecaster.predict`.
- Triggered by `backtest` kwarg; single-split path still runs (UI unaffected). New top-level `results.backtest = {mode, stride, horizon, folds, perFold:[{foldIndex, originTimestamp, metrics, quantileMetrics}], aggregate}`.
- [`experiment_runner._run_dataset_forecast`](../../backend/app/services/experiment_runner.py#L328) passes `backtest=getattr(exp,"backtest_config",None)` (defaults None).

### 1D. Weather / covariate ingestion — real open-source crawler (pluggable)
New `forecasting/covariates/`:
- `base.py` — `CovariateProvider` protocol (`fetch(start, end, resolution, location) -> pd.DataFrame`) + `PAST`/`FUTURE` covariate kind.
- `csv_provider.py` — wraps current role/CSV inputs (refactor parts of `_load_role_input`/`_role_based_dataframe`).
- `open_meteo_provider.py` — **fully implemented open-source weather crawler.** [Open-Meteo](https://open-meteo.com) is free, no API key, global, CC-BY: Historical Weather/ERA5 archive API for **past** covariates and the Forecast API for **known-future** covariates (temperature, shortwave/direct/diffuse irradiance, wind speed, cloud cover, humidity). Both PAST and FUTURE in one provider so weather is genuinely known over the horizon. Implemented in Phase 1 (not a stub), with: HTTP via `httpx` (already a backend dep), on-disk + Redis response cache keyed by `(lat, lon, var, range, resolution)`, retry/backoff, graceful degradation to `synthetic_provider` on network failure, and unit normalization to engine conventions. Location resolved from environment/building coordinates or an explicit `(lat, lon)` experiment field.
- `synthetic_provider.py` — reuse [`temperature.generate_temperature`](../../packages/ezcross-engine/ezcross_engine/forecasting/temperature.py) as offline fallback when crawling is disabled or fails.
- `__init__.py` — `build_covariate_provider(source)` where `source ∈ {"csv","open_meteo","synthetic"}`; default `"csv"` preserves today's behaviour.
- `ForecastInput.future_covariates` lets GBM/Darts consume known-future weather; guard against leaking actuals (future weather = forecast values, never observed). `forecastConfig.covariateRoles` + `forecastConfig.covariateSource` added.
- Wizard: weather-source selector added **inside the existing** [`step-dataset.tsx`](../../frontend/components/experiments/wizard-steps/step-dataset.tsx) using its current radio/checkbox + DS primitives (Off / Crawl Open-Meteo / Upload CSV); when crawling, auto-attach selected weather variables as future covariates. Reuse the step's existing covariate-selection UI rather than a new panel. Config via env (`OPEN_METEO_BASE_URL`, cache TTL) — no secrets needed.

### 1E. Forecast → Optimization coupling (backend)
- Extend `ExperimentCreate` ([`experiments.py:59`](../../backend/app/api/v1/endpoints/experiments.py)) with optional `forecast_source_experiment_id` and `robust_quantile` (`"p50"|"p90"|"p10"|"p50+p90"`), persisted in the existing `model_selection`/new `coupling` JSON (no new column for MVP).
- New `_forecast_from_experiment(db, source_exp_id, owner)` in `experiment_runner.py` (ownership-checked like `_resolve_forecast_time_series_inputs`): reads source `results.forecastRows`, builds `ForecastBundle(demand, pv)` (with p10/p90 when present) instead of building-profile sum.
- `robust_quantile == "p50+p90"` → run `run_optimization` twice; store both under `results.perAlgorithm[alg]["p50"]/["p90"]` + worst-case KPIs (additive).
- **MILP decision: keep scipy `linprog(method="highs")` for MVP** — the formulation has no binaries, so HiGHS-LP is already correct. Document a `pyomo + highspy` upgrade path (open-source, no CBC) for when discrete decisions (unit commitment, EV windows, min-up/down) are introduced. First **clarify which MILP is canonical** — the runner uses the engine optimizer; `backend/app/services/optimization/` is currently unused by the runner.

### 1F. Results visualization (frontend, ECharts) — extend, don't recreate
**Reuse map (no new chart components unless noted):**
- **Uncertainty band** → *extend* the existing `ForecastChart` in [`results-chart.tsx`](../../frontend/components/experiments/results-chart.tsx) and *extend* `buildVisualizationChartOption` / the forecast option builder in [`visualization-chart-options.ts`](../../frontend/lib/visualization-chart-options.ts) to add two optional band series (transparent `p10` base + filled `p90-p10` delta) behind the existing P50/actual lines, reading `forecastRows[].p10/p90`. No new component; band renders only when quantiles exist (point-only path unchanged). *Sequence after 1B emits distinct quantiles.*
- **Residual / error-over-horizon** → add as additional series/tabs computed inside the existing `ForecastChart` (per-row `error`/`absoluteError`/`hour` already present) using the existing option builder + `echarts-theme.ts`. Surface via the existing tab/section pattern already on the results page — no new file unless the results page has no tab slot, in which case one small `results-chart.tsx` export is added alongside the others.
- **Backtest leaderboard** → reuse the existing `OptimizationResultsChart` bar pattern for per-fold metrics and the existing DS `Table` (`@/components/ui`) for the fold table; render `results.backtest.perFold` through the same components the page already uses.
- **New metric chips (pinball/CRPS/coverage)** → reuse [`results-kpi-card.tsx`](../../frontend/components/experiments/results-kpi-card.tsx) as-is; just feed new entries into the existing KPI grid.
- **Series visibility toggles** → drive the existing charts' ECharts `legend.selected` via the DS toggle/checkbox primitive already in `@/components/ui`; wire as a controlled prop into `ForecastChart`/`OptimizationDispatchChart` (no standalone component).
- **Results export** → `GET /experiments/{id}/export?format=csv|json` (`StreamingResponse`, ownership-checked) flattening `forecastRows`/dispatch rows; add `exportExperimentResults()` to [`lib/api/experiments.ts`](../../frontend/lib/api/experiments.ts) and reuse the existing download-button affordance already present on the results page. **Fixes the current bug** where [`results/page.tsx:455`](<../../frontend/app/(dashboard)/experiments/[id]/results/page.tsx>) `handleDownload` wrongly calls `downloadDataset`.

---

## Phase 2 — MLOps Later

### 2A. Model registry surfacing
- New router `backend/app/api/v1/endpoints/models.py` (`/models`):
  - `GET /models?algorithm_id=&target_role=&resolution_minutes=&horizon_steps_gte=` → `list_forecast_models(default_model_dir())`, filter, return `ModelOut`.
  - `POST /models` multipart (artifact + manifest form fields). Server computes SHA256, generates `model_id` server-side (slug+version, traversal-guarded like `_manifest_path`), writes `<model_id>/model.pkl` + `model.json`. Size/`.pkl` limits via `MAX_FILE_SIZE`. **MUST be admin/operator-gated** — `pickle.load` is RCE; highest-priority security control.
- Wizard: replace hardcoded `preTrainedAlgorithmIds` in [`step-algorithms.tsx`](../../frontend/components/experiments/wizard-steps/step-algorithms.tsx) with `/models`-derived availability. Add the per-algorithm model Select **within the existing step-algorithms layout** (reuse the step's checkbox/tag pattern + DS `Select` from `@/components/ui`), writing the already-plumbed `modelSelection` map — only add a separate `step-model-picker.tsx` if the algorithms step grows past the ~800-line limit.
- **Keep static KPI stub** — fixed domain list; a `/kpis` endpoint adds round-trips for no benefit.
- Optional `model_registry` table only if filesystem listing perf ever matters (defer; avoid sync drift).

### 2B. Automation
- **SSE progress** (recommended over WS — one-way, low-freq): `GET /experiments/{id}/stream` async generator re-reads status/progress/log until terminal; frontend `EventSource` replaces `setInterval` polling. Note `X-Accel-Buffering: no` for proxies. (MVP may keep polling.)
- **Scheduling** via Celery beat + DB table `experiment_schedules` (new model `backend/app/models/experiment_schedule.py`: `id, owner_id FK, name, template_config JSON, cron_or_interval, next_run_at [indexed], enabled, last_run_experiment_id`). One beat tick (~5 min) runs `dispatch_due_schedules` → claims due rows (advance `next_run_at` before enqueue for idempotency) → clones config → enqueues `run_experiment`.
- **Clone**: `POST /experiments/{id}/clone` copies config into new row with `Experiment.parent_id` (new nullable FK→experiments, `ON DELETE SET NULL`, indexed), status QUEUED, enqueues. `cloneExperiment()` + "Duplicate" button.
- **Dataset validation**: `backend/app/services/dataset_validation.py` `validate_dataset_frame` (time-column parseable, numeric values, monotonic timestamps, gap/dup vs inferred resolution, NaN ratio) called in [`datasets.py`](../../backend/app/api/v1/endpoints/datasets.py) upload; store `validation` blob in `Dataset.metadata_`; surface warnings in preview. Block only on unparseable/empty.

### 2C. Cross-experiment comparison (leaderboard)
- Route `app/(dashboard)/experiments/compare/page.tsx`; select N completed experiments (`?ids=`), overlay metrics (incl. pinball/CRPS/coverage) + forecast lines. **Reuse** `getExperiments`, the existing `ForecastChart` (multi-series overlay) and DS `Table` for the sortable leaderboard — no bespoke panel component. = the "experiment tracking" surface.

### 2D. Monitoring & drift (SOTA standard)
- `backend/app/services/monitoring/forecast_drift.py`: pure functions — accuracy-trend (per-run backtest metrics over time) and input data-drift (PSI / KS test between training covariate distribution and recent live/crawled covariates).
- Store per-run summary so trends are queryable; `GET /experiments/{id}/drift` returns drift verdict + accuracy trend.
- Frontend: render accuracy-over-time with the existing chart builder + `echarts-theme.ts`, and drift status via existing DS `Badge`/`results-kpi-card` chips inside the results page's existing section pattern — no new `drift-panel` component unless the page lacks a slot. Optional alert (log/email hook) when accuracy degrades past a threshold — ties into the scheduler (2B) for "monitor at scale."

---

## DB / Migration Summary (all additive)
| Need | Storage | Why |
|---|---|---|
| Quantile bands, backtest folds | JSON in `results` | per-experiment, whole-object read, never queried by band |
| Coupling/robust config | JSON in `model_selection` / `coupling` | untyped config bag, no new column for MVP |
| `Experiment.parent_id` (clones) | new nullable FK + index | queryable lineage; one autogenerate migration |
| `experiment_schedules` | new normalized table | queried by "due" predicate → indexed columns needed |
| Model catalog | filesystem (source of truth) | mirror table only if listing perf matters |

---

## Risks
1. **Pickle RCE** — upload endpoint feeds `pickle.load`; admin-gate + size/type limit. Top priority.
2. **Two MILP implementations** diverge (engine vs `backend/app/services/optimization/`); pick canonical before any pyomo investment.
3. **Quantile stub** in [`data.py:202`](../../packages/ezcross-engine/ezcross_engine/data.py) returns identical p10/p50/p90 → fan charts flat until 1B emits real quantiles; sequence fan UI after the workflow does.
4. **Missing extras in prod** — baseline must work with zero extras; DL request without `[darts]` raises a clear actionable error, not a stack trace.
5. **Determinism / latency** — baseline fit at request time must be seeded/single-threaded; cap or document large train slices. DL never fits.
6. **Schedule idempotency / SSE proxy buffering** — claim rows before enqueue; disable proxy buffering.

---

## Recommended MVP Cut (first wave)
Real inference wiring (1A) + quantile output incl. pinball/CRPS/coverage (1B) + rolling-origin backtest (1C) · **Open-Meteo weather crawler (1D)** · residual/error + series-toggle viz + results export (1F) · forecast→optimization coupling (1E, P50 only) · `/models` list endpoint + wizard model picker (2A list/picker) · dataset validation (2B). **Second wave:** fan chart, backtest leaderboard, cross-experiment compare/leaderboard, drift monitoring (2D), SSE, Celery-beat scheduler, operator model upload UI, pyomo/HiGHS MILP.

---

## Verification
- **Engine unit tests** (`packages/ezcross-engine/tests/`): existing `test_forecasting_workflow.py` must stay green (point-only path byte-identical). Add tests: forecaster protocol dispatch (selected model → artifact `.predict` used, not seasonal-naive), quantile keys present when `quantile_levels` set, pinball/CRPS/coverage values, `backtest` fold structure, baseline works with no extras, clear error when `[darts]` missing. **Open-Meteo provider tests use a mocked `httpx` transport** (no live network in CI) asserting PAST vs FUTURE fetch, unit normalization, cache hit, and synthetic fallback on failure; one optional live smoke test gated behind an env flag.
- **Backend** (`cd backend && unset DATABASE_URL && .venv/bin/pytest --tb=short -q`): new tests for `/models` list+upload (admin-gate, sha256, traversal guard), `/experiments/{id}/export`, `/clone`, forecast→optimization coupling, dataset validation; `ruff check . && ruff format . && mypy app/`.
- **Migrations**: `alembic revision --autogenerate -m "experiment parent_id + schedules"` → review → `alembic upgrade head` on test DB; assert no unexpected diffs.
- **Frontend** (`pnpm test`, `pnpm typecheck`, `pnpm lint`): unit tests for the extended forecast option builder (band/residual series) and series-toggle behaviour; update `experiment-wizard.test.tsx`/`step-dataset.test.tsx` for the weather-source selector + model picker. Run the **DS compliance check** (per `design-system-compliance`) — confirm no hardcoded colors, Lucide-only icons, `@/components/ui` primitives, and that no redundant new component duplicates an existing one.
- **E2E (preview tools / Playwright)**: create a forecasting experiment selecting a registered model → results page shows real (non-naive) forecast + p10/p90 band + residual chart + working CSV export; run an optimization experiment coupled to that forecast → dispatch chart renders; clone an experiment → new QUEUED run appears. Verify with `preview_start` → `preview_snapshot`/`preview_screenshot` and `preview_network` for the export/`/models` calls.
- **Demo login**: `demo@digires.eu` / `demo1234`.
