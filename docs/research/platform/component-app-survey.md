# Component choices checked against real apps (2026-11-12)

> **Status: evidence for a proposal, not agreed.** The "Choice" columns are research recommendations. The owner has not accepted them, and the platform has no agreed system architecture yet.

This page checks each component choice for the hybrid stack (Rust site model and agent, Python API and models, React UI in a shell) against what open-source apps declare in their dependency files. Rust-side evidence is in [rust-backend-apps.md](rust-backend-apps.md) and [rust-agent-data-xai.md](rust-agent-data-xai.md).

## Method and limits

- Read with `gh api` at each repo's default branch on 2026-11-12: one or two `package.json` files per frontend (33 apps), and `pyproject.toml` or `requirements.txt` per Python project (25 server apps, plus 9 energy and forecasting projects, which overlap by three).
- A count means "declared as a dependency in the files read". It does not prove the library is the app's main choice. MLflow, for example, declares both Flask and FastAPI.
- Monorepos keep dependencies in many packages, so counts can be too low. No source code was read.
- npm figures are downloads in the last week from the npm API.

## 1. Frontend (33 apps)

| Component | Choice | Count | Apps | Alternatives seen |
|---|---|---|---|---|
| UI framework | React | 24 | Dify, Langflow, Grafana, MLflow, Airflow, Goose, Jan, GridSuite study app | Vue 4, Svelte 3, Angular 1 (OpenEMS) |
| Build tool | Vite | 24 | Goose, Jan, Airflow, Home Assistant, evcc, GridSuite study app | Next.js 2 (Dify, Langfuse) |
| Desktop shell | Tauri 2, Electron as fallback | Tauri 2, Electron 3 | Tauri: Jan, GitButler. Electron: Goose, KittyCAD modeling app, Insomnia | — |
| Diagram canvas | xyflow | 12 | Dify, Langflow, Flowise, MLflow, PostHog, Airflow, Metabase, **GridSuite study app** (power-grid studies) | Vue Flow 1 (n8n) |
| Auto layout | ELK | 5 | Dify, Langflow, PostHog, Langfuse, Airflow | dagre 5 |
| Charts | ECharts | 6 | **Home Assistant**, **evcc**, Superset, Metabase, Dify, Appsmith | Chart.js 7 (incl. OpenEMS), Recharts 3, Plotly 3, uPlot 1 (Grafana) |
| Map | MapLibre + deck.gl | 4 and 2 | **PowSyBl diagram viewer** (both), Home Assistant, PostHog, kepler.gl, Superset | Leaflet 4 |
| 3D | three.js | 3 | KittyCAD modeling app, ComfyUI frontend, Open WebUI | react-three-fiber: 0 |
| Tables | TanStack Table + Virtual | 9 and 14 | MLflow, Airflow, Prefect, Metabase, GridSuite study app | AG Grid 5 |
| Panel layout | `react-resizable-panels` | 7 | KittyCAD modeling app, Jan, Airflow, GridSuite study app, Insomnia | dockview: 0 |
| Command palette | `cmdk` | 5 | Langflow, Langfuse, Prefect, marimo, ToolJet | kbar 2 (Grafana, Metabase) |
| Client state | zustand + TanStack Query | 7 and 7 | Dify, Langflow, MLflow, Airflow, Jan | — |
| API client types | `openapi-typescript` | 3 | KittyCAD modeling app, Prefect, Metabase | `@hey-api/openapi-ts` 2 |

Weekly npm downloads for scale: `@xyflow/react` 20.9 M, `elkjs` 19.6 M, `echarts` 10.5 M, `chart.js` 16.4 M, `uplot` 1.1 M, `three` 35.6 M, `@react-three/fiber` 9.2 M, `maplibre-gl` 10.1 M, `@tanstack/react-table` 35.5 M, `react-resizable-panels` 31.3 M, `dockview` 0.9 M, `cmdk` 46.7 M.

## 2. Python backend (25 server apps)

| Component | Choice | Count | Apps | Alternatives seen |
|---|---|---|---|---|
| API framework | FastAPI | 12 | Langflow, Open WebUI, MLflow, Airflow, Prefect, LiteLLM, ZenML, Argilla | Flask 5, Django 4, Quart 1 |
| ORM | SQLAlchemy | 15 | Airflow, Prefect, MLflow, Superset, FlexMeasures | Django ORM 4 |
| Migrations | Alembic | 10 direct + 3 through Flask-Migrate | Airflow, Prefect, MLflow, Langflow, Superset, FlexMeasures | Django migrations 4 |
| Job queue | Celery + Redis | Celery 5, Redis 13 | Langflow, Superset, Dify, REopt API, PostHog | RQ 4 (FlexMeasures, Label Studio, Argilla, LiteLLM), Temporal 1 |
| Agent tools | MCP (`mcp` package) | 9 | Langflow, Open WebUI, MLflow, Superset, LiteLLM, PostHog | FastMCP 5 |
| Columnar data | `pyarrow` | 9 | MLflow, Superset, Langflow, PostHog, marimo | polars 5, DuckDB 4 |
| Live updates | Server-sent events read with `fetch`, so the token travels in the `Authorization` header | SSE client library in 5 of 33 frontends | `@microsoft/fetch-event-source`: Flowise, PostHog, ToolJet. `eventsource-parser`: PostHog, Open WebUI, Metabase | WebSocket: `websockets` 6, Socket.IO 2 of 25 backends |

## 3. Energy and forecasting Python projects (9)

| Component | Choice | Count | Projects |
|---|---|---|---|
| Solver | HiGHS (`highspy`) | 5 | FlexMeasures, EMHASS, PyPSA, oemof-solph, Calliope |
| Modelling layer | Pyomo | 3 | FlexMeasures, oemof-solph, Calliope. Also linopy 1 (PyPSA), CVXPY 1 (EMHASS). **PuLP: 0** |
| Forecast models | LightGBM, XGBoost | 3 and 2 | FlexMeasures, OpenSTEF, Darts |
| Experiment tracking | MLflow | 2 | OpenSTEF (`mlflow-skinny`), Darts |
| Explainability | `shap` | 1 | Darts. `captum`: 0 |
| API framework | none in common | — | FlexMeasures: Flask. REopt API: Django. EMHASS: Quart. FastAPI: 0 |
| Job queue | Redis-backed | 3 | OpenSTEF and REopt API: Celery. FlexMeasures: RQ |

## 4. What the survey changes

1. **Panel layout: use `react-resizable-panels`, not dockview.** 7 of 33 apps against 0. It fits the fixed three-pane plan. Add docking only if users ask for it.
2. **Background jobs: keep Celery and Redis.** This is the common Python choice (Celery 5, RQ 4, Redis 13 of 25) and every energy peer uses a Redis-backed queue. Redis stays anyway as the cache. The Rust agent can start, poll and cancel Celery jobs through MCP tools ([rust-agent-core.md](rust-agent-core.md) §3.4), so it does not need its own queue. A Postgres job table is only relevant if job execution moves to Rust later.
3. **KittyCAD's modeling app ships in Electron**, not Tauri. It remains the closest match for the shared Rust model.
4. **react-three-fiber has no user in this sample** (three.js itself has 3). It is already installed and used in `components/building-panel/building-scene.tsx`, so it stays, but it is not backed by the survey.
5. **PuLP has no user among the nine energy projects; HiGHS is the solver in five.** The backend uses `pulp[cbc]`. Worth a separate look.

## 5. Already in this repo

- Installed: `echarts`, `cmdk`, `zustand`, `@tanstack/react-query`, `@xyflow/react`, `three`, `@react-three/fiber`.
- Not installed: `react-resizable-panels`, `@tanstack/react-table`, `elkjs`, `maplibre-gl`, `deck.gl`, `openapi-typescript`.
- Live updates already use server-sent events: `/experiments/{id}/stream` and the simulations stream endpoint, read by `components/forecasting/results/use-experiment-run.ts`.
- **Known weakness:** that hook opens a browser `EventSource`, which cannot set headers, so the access token is sent as `?token=` (`use-experiment-run.ts:73`, accepted by `get_current_user_sse` in `backend/app/core/deps.py`). Tokens in URLs end up in server and proxy logs, and the call bypasses `lib/api.ts`. Fix: read the stream with `fetch` and an `Authorization` header, or use a single-use ticket as ADR 0007 does for the agent WebSocket; then remove the query-string path.

## 6. Not checked

- Closed-source energy tools (PowerFactory, ETAP, HOMER Pro) publish no dependency files.
- Which mechanism each app uses for job progress. The dependency counts in §2 show the libraries exist, not what they carry.
- A client for the IoE platform. Under the hybrid it belongs in the Python service layer; no survey was done for client generators beyond download counts (`openapi-python-client` 1.2 M per week; Rust `progenitor` is used by Oxide's `oxide.rs` and `omicron`).
- How datasets are stored in this repo today.
