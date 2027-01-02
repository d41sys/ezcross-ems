# Integrating a custom algorithm into the engine

> **Audience:** developers adding a forecasting model or an optimisation algorithm.
> **Scope:** algorithms written in Python that run inside the existing Celery workers. Pre-trained
> artifacts (`.pkl`/`.pt` files) are covered by [MODEL-REGISTRY.md](../MODEL-REGISTRY.md).
> Every statement below cites the file it comes from; the worked examples are tested by
> `backend/tests/services/algorithm_integration/` (see [Examples](#8-worked-examples-and-their-tests)).

## 1. Pick the path

There is no single plug-in registry. Three code paths exist, and the right one depends on what you
build and where it must show up:

| You build | Contract | Selected through | Registered in |
|---|---|---|---|
| **A. Forecasting model** | `Forecaster` protocol + `ModelSpec` (`ezcross-engine`) | Forecast tasks / forecasting experiments (`algorithm_ids`, `model_id`) | `MODEL_SPECS` + `BASELINE_REGISTRY` |
| **B. Optimisation algorithm for Experiments / Environment runs** | `ezcross_engine.algorithms.base.OptimizationAlgorithm` | `run_optimization(scenario, algorithm=<slug \| dotted path \| instance>)` | `_ALGORITHM_CLASS_MAP` + `_ALGORITHMS` |
| **C. Optimisation algorithm for Simulations** | `app.services.optimization.registry.OptimizationAlgorithm` | `Strategy.algorithm` (`AlgorithmType` enum) | `app/services/optimization/algorithms/<module>.py` via `_ALGORITHM` |

Rule of thumb: new research algorithms go to **A** or **B** (they live in `packages/ezcross-engine/`,
the engine package the backend depends on: `backend/pyproject.toml` → `ezcross-engine[darts]`, path
`../packages/ezcross-engine`). **C** is the older backend-local registry used by simulations,
algorithm comparison and counterfactuals (`simulation_runner.py`, `algorithm_comparison_service.py`,
`counterfactual_service.py`); `registry.list_all()` has no API consumer, so C algorithms are never
listed to the UI.

Do not edit `packages/metalearn/`; it is third-party research code.

## 2. Architecture and lifecycle

```
register  ─►  config schema  ─►  run  ─►  results
```

| Step | Path A (forecasting) | Path B (optimisation, experiments) | Path C (simulation) |
|---|---|---|---|
| **Register** | `MODEL_SPECS` tuple in `forecasting/catalog.py`; factory in `BASELINE_REGISTRY` (`forecasting/forecasters/__init__.py`) | slug → class path in `_ALGORITHM_CLASS_MAP` (`ezcross_engine/engine.py`); listing in `_ALGORITHMS` (`ezcross_engine/registry.py`) | module in `backend/app/services/optimization/algorithms/` ending with `_ALGORITHM = MyAlgo()`; `AlgorithmRegistry.auto_discover()` imports it |
| **Config schema** | `ParamSpec`/`LookbackSpec` on the `ModelSpec`; served by `GET /api/v1/forecast-tasks/model-catalog` | `Scenario.overrides` (`dict[str, float]`) and `Scenario.metadata` (`dict[str, Any]`) | frozen Pydantic `ProblemInputs` (`optimization/schemas.py`) |
| **Run** | Celery task `experiment.run` → `experiment_runner.run_experiment` → `run_forecasting_workflow` → `build_forecaster(...).predict(ctx)` | Celery task `experiment.run` → `experiment_runner.run_experiment` → `run_optimization(scenario, algorithm=id)`; Environment runs call it from `environment_run_runner.py` (task `environment_run.execute`) | Celery task `simulation.run` → `simulation_runner` → `registry.get(name).solve(problem)` |
| **Results** | `ForecastResult` → metrics, `forecastRows`, `perAlgorithm` stored on the `Experiment` | engine `Solution` (xarray sequences + scalars) → KPIs + chart data on the `Experiment` | `Solution` (`optimization/schemas.py`) → stored dispatch + KPI suite on the `Simulation` |

Celery wiring (`backend/app/tasks/`):

- `celery_app.py` lists the task modules in `include=[...]`. A new algorithm does **not** need a new
  task: it runs inside the existing `experiment.run` (`experiment_task.py`, enqueued from
  `api/v1/endpoints/experiments.py`, `experiment_command_service.py` and
  `forecast_task_service.py`) or `simulation.run` (`simulation_task.py`, enqueued from
  `api/v1/endpoints/simulations.py`). Only a brand-new *task* needs an `include` entry.
- Run a worker with `make worker` (`Makefile`; it restarts on edits to `app/` and
  `packages/ezcross-engine/ezcross_engine/`). The worker is a separate process: restart it (or use
  `make worker`) after you change algorithm code.
- Tasks are synchronous Celery wrappers; async DB work happens in the runner via
  `run_async_task`. Algorithm code itself is plain synchronous Python and never touches the DB.

## 3. Rules every algorithm must follow

- **Purity.** The engine package has no DB, HTTP or session access; `OptimizationAlgorithm` states
  that implementations must not mutate their inputs and must be stateless between calls
  (`algorithms/base.py`). In the backend, `services/calculations/` must be pure functions with no DB
  access (`AGENTS.md`). If your algorithm needs data, the runner passes it in; do not fetch it.
- **Determinism.** Same input, same output. Seed anything random from an input, never from the clock
  (`ai_dispatch` seeds from `Scenario.overrides["ai_seed"]`; baseline forecasters are documented as
  "cheap, deterministic and seeded" in `forecasters/base.py`).
- **No leakage (forecasting).** A forecast issued at row `origin` may read only rows before
  `origin`; `ForecastContext` documents this for `windows` and `blocks()`.
- **Immutable inputs.** `Scenario`, `District`, `ForecastBundle`, `KPIs`, `Solution` and the backend
  `ProblemInputs`/`Solution` are frozen Pydantic models. Build new objects.
- **Performance.** Heavy native stacks are loaded lazily. The catalog probes optional runtimes with
  `importlib.util.find_spec` instead of importing them because LightGBM and PyTorch ship conflicting
  OpenMP runtimes (`catalog.py`, `_IMPORT_PROBED_MODULES`). Import `torch`/`lightgbm`/solvers inside
  `predict()`/`solve()`, as `_build_ets` and `_build_quantile_gbm` do.
- **Errors.** See each path below. Do not swallow exceptions and return plausible numbers.

## 4. Path A: forecasting model

Source of truth: `packages/ezcross-engine/ezcross_engine/forecasting/` (`catalog.py`,
`forecasters/base.py`, `forecasters/__init__.py`, `workflow.py`).

### Contract

**Catalog entry (`ModelSpec`).** Declares the model and its config schema. Fields: `id`, `name`,
`description`, `supports_quantiles`, `params: tuple[ParamSpec, ...]`, `lookback: LookbackSpec | None`,
`runtime_modules` (importable dependencies required), `pretrained` (needs a registry artifact),
`forecast_type`, `standalone` and a few metadata fields. A `ParamSpec` has `key`, `label`,
`type` (`"int" | "float" | "select"`), `default`, `min`/`max`/`step` or `options`, `description`.

The config schema is **not Pydantic**: `resolve_model_params(model_id, raw)` returns every declared
key, replaces missing/invalid values with the default, clamps numbers to `[min, max]`, restricts
`select` to its options and drops unknown keys. It never raises, so also treat the resolved dict as
the only config your code reads. `resolve_lookback_days` clamps the training window the same way.

**Forecaster (`Forecaster` protocol).** Attributes `name: str`, `supports_quantiles: bool`, method
`predict(ctx: ForecastContext) -> ForecastResult`.

- *Input* `ForecastContext` (frozen dataclass): `values` (full target series, native cadence),
  `train_rows`, `rows_per_day`, `horizon`, `resolution_minutes`, `model_horizon_steps`,
  `covariates: dict[str, tuple[float, ...]]` (full-length arrays keyed by column), `covariate_order`,
  `issued_covariates`, `quantile_levels`, `params` (already resolved), `lookback_rows`, `windows`,
  `start_timestamp`. Helpers: `blocks()` yields `(origin, steps)` forecast blocks,
  `history_start(origin)` honours the lookback, `window_covariates(origin)` returns covariates as known
  at issue time, `output_rows()` lists the rows you must produce.
- *Output* `ForecastResult(point, quantiles=None, fallback_triggered=False, fallback_reason=None,
  effective_params=None)`. `point` must hold exactly one value per output row (blocks concatenated in
  order); the workflow raises `ValueError` otherwise (`workflow.py`). `quantiles` maps each requested
  level to a list of the same length, or `None` for point-only.

**Covariates manifest.** For a catalog model the covariate columns come from the task
(`covariate_columns`) and reach you in `ctx.covariates`. For *pre-trained* artifacts the manifest
(`ForecastModelManifest`, `forecasting/models/__init__.py`) declares them in
`inference_constraints.required_covariates` / `optional_covariates`, and `feature_columns` fixes the
training order; the catalog exposes the required list as `required_covariates` in the model entry
(`manifest_required_covariates`). The workflow passes `covariate_order` in that order, so never
re-sort covariates yourself. Manifest authoring is in [MODEL-REGISTRY.md](../MODEL-REGISTRY.md).

**Errors.**

- Raise `ValueError` with a message the user can act on. In a single-model run the exception fails
  the experiment. In an `auto` tournament one failing candidate is recorded under
  `failures[...]` and the others continue (`workflow.py`); only if all fail does the run fail.
- To degrade on purpose return `ForecastResult(..., fallback_triggered=True, fallback_reason="...")`;
  the workflow then records `seasonal_naive` as the model that ran and logs the reason. Never
  silently substitute another model.
- Availability problems (missing dependency/artifact) belong in the spec, not in `predict`:
  `model_availability()` reports `available=False` plus a reason and the API returns 422
  ("is unavailable") instead of starting a run (`forecast_task_service.py`).

### Register and expose

1. Add the `ModelSpec` to `MODEL_SPECS` in `catalog.py` (the catalog is "the single source of truth
   for which forecasting models a product surface may offer").
2. Map its id to a factory in `BASELINE_REGISTRY` (`forecasters/__init__.py`). `build_forecaster`
   returns a registry artifact forecaster first, then the factory, and otherwise **seasonal-naive**,
   so a missing factory silently runs the wrong model; the example test guards this.
3. UI: nothing to do. `GET /api/v1/forecast-tasks/model-catalog` (`forecast_tasks.py`) serialises
   `model_catalog()`, and the frontend renders params/lookback from it
   (`frontend/lib/api/forecast-tasks.ts`).
4. Beware: a catalog model that is available and not `standalone=True` automatically becomes a
   candidate of the `auto` tournament (`auto_candidates`). Pick the flag deliberately.

### Minimal example

`backend/tests/services/algorithm_integration/recent_mean.py` (mean of the same hour over the last
`window_days` days) is a complete `ModelSpec` + `Forecaster`. The core:

```python
RECENT_MEAN_SPEC = ModelSpec(
    id="recent_mean", name="Recent same-slot mean", description="...",
    supports_quantiles=False,
    params=(ParamSpec(key="window_days", label="Window (days)", type="int",
                      default=3, min=1, max=14, step=1, description="..."),),
    lookback=LookbackSpec(default_days=14, min_days=2, max_days=90),
)

class RecentMeanForecaster:
    name = "recent_mean"
    supports_quantiles = False

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        window = resolve_model_params(self.name, ctx.params)["window_days"]
        point = []
        for origin, steps in ctx.blocks():
            ...  # read only ctx.values[ctx.history_start(origin):origin]
        return ForecastResult(point=point, effective_params={"window_days": window})
```

## 5. Path B: optimisation algorithm (Experiments, Environment runs)

Source of truth: `packages/ezcross-engine/ezcross_engine/` (`algorithms/base.py`, `engine.py`,
`registry.py`, `scenario.py`, `results.py`).

### Contract

Subclass `OptimizationAlgorithm` and implement:

- `name` (property): unique slug; stored as `Solution.algorithm`.
- `solve(district: District | Scenario, forecast: ForecastBundle | None = None) -> Solution`.
  Passing a `ForecastBundle` is deprecated (`run_optimization` warns); handle a `Scenario`.
- `metadata() -> AlgorithmMetadata` (`name`, `version`, `solver`, `description`,
  `supports_multi_building`, `supports_rl_step`, `requires_extras`, `extra_info`).

The base class also gives you `backtest()` and `compare()` for free.

**Input.** `Scenario` (frozen): `district` (buildings, devices, `grid_limit_kw`), `forecasts`
(`ForecastBundle`: `demand`, `pv`, optional `price`, `carbon`, `pricing_export`,
`outdoor_temperature`), `horizon_hours`, `start_offset_hours`, `runtime_cadence_minutes`,
`overrides` and `metadata`. Call `scenario.slice_forecasts()` to get the window to optimise. Take
tunables from `overrides` (floats) and, if you also want non-numeric data, `metadata` (the experiment
runner fills `metadata` with environment parameters). Existing algorithms read both with a default:
`milp.py`, `day_ahead_aggregator.py`, `qmix.py` (`qmix_*` prefix).

**Output.** `Solution(status, sequences, scalars, metadata)`:

- `status`: `OptimisationStatus` (`OPTIMAL`, `FEASIBLE`, `INFEASIBLE`, `ERROR`, `FALLBACK`).
  `is_feasible` is true for the first two.
- `sequences`: an `xarray.Dataset` with a `time` coordinate. The runner and `Solution.dispatch` read
  the variables `demand_kw`, `pv_kw`, `grid_import_kw`, `grid_export_kw`, `battery_charge_kw`,
  `battery_discharge_kw`, `soc_kwh` (`experiment_runner._solution_chart_data`); any missing name is
  charted as zeros, so provide at least the grid and demand/PV series.
- `scalars`: `dict[str, float]` that must satisfy `KPIs(**scalars)`. Required keys:
  `total_cost_eur`, `peak_import_kw`, `grid_import_kwh`, `grid_export_kwh`, `pv_generation_kwh`,
  `self_consumption_pct`, `self_sufficiency_pct`; the rest default to 0 (`results.py`). An experiment asks
  for a KPI by the same name; a name that is not there yields no value.
  The runner works out `total_cost_eur` itself, from `grid_import_kw` and `grid_export_kw` at the
  prices it put in the forecast (`app/services/energy_prices.py`), so that runs compare.
- `metadata.extra_info["solve_time_s"]` feeds `Solution.solve_time_s`.

**Errors.** `run_optimization(..., fallback_on_error=True)` (the default) catches any exception
other than `NotImplementedError`, re-solves with `RuleBasedDispatch` and returns a `Solution` with
status `FALLBACK`, `extra_info["fallback_reason"]` and `original_algorithm`. In the experiment runner
an exception that still escapes is recorded as `per_algorithm[alg_id] = {"status": "error", ...}`
and the remaining algorithms continue. So:

- raise `ValueError`/`TypeError` for invalid config or input (it is surfaced, not hidden);
- return `INFEASIBLE` (with the reason in `extra_info`) when the problem is valid but cannot be
  served, as `RuleBasedDispatch` does for unserved demand;
- raise `NotImplementedError` only for genuinely unsupported input; it bypasses the fallback.

### Register and expose

1. Put the module under `packages/ezcross-engine/ezcross_engine/algorithms/`.
2. Add the slug to `_ALGORITHM_CLASS_MAP` in `engine.py`
   (`"my_algo": "ezcross_engine.algorithms.my_algo.MyAlgo"`). `_load_algorithm` also accepts any
   dotted class path and an instance, which is how you try an algorithm without registering it.
3. To make it selectable in the UI add an `AlgorithmInfo(id, name, description, service="optimisation",
   engine_id="ezcross")` to `_ALGORITHMS` in `registry.py`. `GET /api/v1/engines/{engine_id}/algorithms`
   (`engines.py`) returns it and the wizard lists it (`frontend/lib/api/experiments.ts`).
   `experiment_command_service` validates the `engine_id` but not `algorithm_ids`, so an id that is
   in the map but not in `_ALGORITHMS` is runnable via the API and absent from the UI.
4. Optional extras go in `packages/ezcross-engine/pyproject.toml` and are named in
   `AlgorithmMetadata.requires_extras`; import them inside `solve()`.

### Minimal example

`backend/tests/services/algorithm_integration/import_cap.py`: PV first, then grid import up to
`Scenario.overrides["import_cap_kw"]`; reports unserved demand as `INFEASIBLE` and rejects a
non-positive cap with `ValueError`.

```python
class ImportCapDispatch(OptimizationAlgorithm):
    @property
    def name(self) -> str:
        return "import_cap"

    def solve(self, district, forecast=None) -> Solution:
        if not isinstance(district, Scenario):
            raise TypeError("import_cap needs a Scenario")
        sliced = district.slice_forecasts()
        cap_kw = float(district.overrides.get("import_cap_kw", district.district.grid_limit_kw))
        if cap_kw <= 0:
            raise ValueError("import_cap_kw must be positive")
        ...  # per-step dispatch -> xr.Dataset + KPIs(...).model_dump()
        return Solution(status=..., sequences=sequences, scalars=kpis.model_dump(),
                        metadata=AlgorithmMetadata(name="import_cap", ...))

solution = run_optimization(scenario, algorithm=ImportCapDispatch())
```

## 6. Path C: simulation registry (backend)

Source of truth: `backend/app/services/optimization/` (`registry.py`, `schemas.py`, `kpi.py`,
`algorithms/rule_based.py`).

- **Contract.** Subclass the backend `OptimizationAlgorithm`: `name`, `solve(inputs: ProblemInputs) ->
  Solution`, `metadata() -> dict` (JSON-serialisable). `ProblemInputs` carries `horizon_hours`,
  `pv_forecast_p50`, `demand_forecast`, `assets: list[AssetSpec]`, `tariffs`, `grid_limit_kw`;
  `Solution` carries `algorithm`, `status` (lower-case literal), `dispatch: list[HourlyDispatch]`,
  `kpis`, `solve_time_s`. Reuse `compute_kpis(dispatch, tariffs, pv_forecast)`; it is a pure function.
- **Register.** Create `app/services/optimization/algorithms/<module>.py` and end it with
  `_ALGORITHM = MyAlgo()`. `AlgorithmRegistry.auto_discover()` imports every module in that package and
  registers `_ALGORITHM` (skipping modules that raise `ImportError`, i.e. missing optional
  dependencies, and names already registered). `register()` raises `ValueError` on a duplicate
  name. `simulation_runner` calls `registry.auto_discover()` before every solve.
- **Expose.** Simulations choose an algorithm via the `AlgorithmType` enum
  (`backend/app/models/enums.py`), persisted on `Strategy.algorithm` and exposed in
  `schemas/strategy.py`; `simulation_runner._resolve_algorithm` maps enum value to registry key (unknown
  values fall back to `milp`). A new value needs: the enum member, a mapping entry, and a new Alembic
  migration generated with `alembic revision --autogenerate`. Never hand-edit existing migration
  files. Also add display metadata in `algorithm_metadata_seeder.py` if recommendations should
  know about it, and extend the hand-written `AlgorithmType` union in `frontend/types/simulation.ts`.
  Names in `_MULTI_BUILDING_ALGORITHMS` (`district_milp`, `day_ahead_aggregator`, `qmix`) are not
  solved by this registry: `simulation_runner` routes them to the engine District optimiser
  (path B) through `district_bridge`.
- **Errors.** An exception that escapes `solve()` makes `simulation_runner` write status `FAILED`
  with `error_message=str(exc)` and re-raise. For solver outcomes return `status="infeasible"` or
  `"error"` instead. There is no automatic fallback on this path.
- **Example.** `backend/tests/services/algorithm_integration/grid_only.py`; not discovered by
  `auto_discover()` because it lives outside the `algorithms` package and defines no `_ALGORITHM`.

## 7. Checklist before opening a PR

- [ ] **Path chosen** and registered exactly where section 2 says; nothing else edited to "make it work".
- [ ] **Purity:** no DB/HTTP/file access in `solve()`/`predict()`; inputs not mutated; frozen models
      rebuilt, not modified. Calculation helpers added under `backend/app/services/calculations/` are pure
      dict-in/dict-out functions.
- [ ] **Determinism:** same input gives byte-identical output; randomness seeded from an input;
      a test asserts it (see `test_import_cap_is_deterministic_and_does_not_mutate_inputs`).
- [ ] **Config:** every tunable has a default and a bound (`ParamSpec`) or a validated override;
      invalid config raises a clear error and does not silently change behaviour.
- [ ] **Contract:** `point` length equals the scheduled rows; `scalars` satisfy `KPIs(**scalars)`;
      sequence names match section 5; no leakage past the forecast origin.
- [ ] **Performance:** heavy imports lazy; expected cost stated in `metadata()` (path C convention:
      `typical_solve_time_ms`, see `rule_based.py`); measured on a full-year hourly input (8,760
      steps, the size `AGENTS.md` calls out for Celery). Slow work runs in the Celery task, never in
      an endpoint handler.
- [ ] **Failure behaviour:** unsupported/missing dependency is reported through availability, not by
      crashing mid-run; fallbacks are explicit (`fallback_triggered` / `FALLBACK`) and visible.
- [ ] **Validation data:** tested against a small fixed dataset with known expected values (hand-
      computable, as in the examples) and, for research-grade algorithms, a reference comparison
      marked `@pytest.mark.validation` (see `backend/tests/validation/`). Validation-marked tests are
      excluded from CI (`-m "not validation"` in `.github/workflows/ci.yml`), so the DB-free correctness tests must
      not carry that marker. Real fixtures live under `backend/fixtures/` and
      `packages/ezcross-engine/tests/`.
- [ ] **Docs:** a user-facing model/algorithm gets a catalog `description`; update this guide if you
      change a contract.

## 8. Worked examples and their tests

All examples live in `backend/tests/services/algorithm_integration/` and are **test-only**: they are
registered only inside their tests (via `monkeypatch` for the forecasting catalog, a fresh
`AlgorithmRegistry()` for path C, an instance or dotted path for path B), so no toy model appears in
the product catalog, the engine list or the UI. Tests assert this
(`test_recent_mean_is_not_in_the_product_catalog`, `test_import_cap_is_not_in_the_product_algorithm_list`,
`test_grid_only_is_not_in_the_product_registry`).

| Example | Path | Test |
|---|---|---|
| `recent_mean.py` | A | spec clamping, factory dispatch, leakage-free `predict`, full `run_forecasting_workflow` + `model_catalog()` entry |
| `import_cap.py` | B | `run_optimization` by instance and by dotted path, determinism, infeasible status, fallback and `fallback_on_error=False` |
| `grid_only.py` | C | `AlgorithmRegistry.register/get/list_all`, duplicate rejection |

The tests live under `backend/tests/services/`, so `tests/services/conftest.py` replaces the
autouse DB fixture with a no-op and they need no Postgres. They carry no `validation` marker, hence
the default backend run (`pytest -q -m "not validation"`) collects them:

```bash
cd backend && uv run pytest -q tests/services/algorithm_integration
```

Note: `tests/conftest.py` refuses a non-`*_test` `DATABASE_URL` and re-seeds demo users at session
end, so run with `DATABASE_URL=postgresql+asyncpg://.../digires_test` (see `AGENTS.md`).
