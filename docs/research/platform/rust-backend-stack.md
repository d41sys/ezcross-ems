# Rust backend stack for ezcross-ems (2026-11)

> **Status: proposal, not agreed.** This is a research recommendation. The owner has not accepted any technology choice on this page, and the platform has no agreed system architecture yet. Architecture comes first; these picks are input to it.

Research date: 2026-11-12. This page gives the stack and the migration order. Evidence, sources and per-app tables are in:

| Report | What it holds |
|---|---|
| [rust-backend-apps.md](rust-backend-apps.md) | 35 production Rust backends read from their manifests: web framework, database layer, jobs, API style, type generation; crate health; Rust + Python on one schema; Rust running Python workers |
| [rust-agent-data-xai.md](rust-agent-data-xai.md) | 15 Rust agent apps (Codex, Goose, Zed, Jan, ...): LLM clients, MCP, tool schemas, approvals; dataset and time-series crates; explainable-AI options |
| [shared-site-model-ownership.md](shared-site-model-ownership.md) | Which language owns `SiteModel` and `validate()` when the browser, Rust and Python all need them |

Counts below are direct dependencies found in `Cargo.lock` at each repo's HEAD. They include dev and optional dependencies, so they can overstate runtime use.

## 1. Answer

1. **Assemble the stack from the crates popular apps use; do not adopt a framework.** No surveyed app uses a batteries-included web framework (loco-rs: 0 of 35) or an agent framework (rig, swiftide, langchain-rust: 0 of 15).
2. **Rust owns `SiteModel` and every validation rule from day one**, in one pure crate. The browser runs the same crate as WASM and Python imports it as a wheel. Nothing is written twice. KittyCAD's modeling app ships exactly this three-target shape.
3. **Python keeps the API, the job queue and the models** (PyTorch forecasting, MILP optimisation, SHAP). No maintained Rust crate does SHAP, LIME or counterfactuals at production quality.
4. **Alembic stays the only owner of the database schema.** A Rust service that reads or writes PostgreSQL uses `sqlx` and writes no migrations.
5. **Rust takes two parts: the site model and the agent**, in the order in §4.
6. **The existing API stays in Python** (194 endpoints, 1,195 tests). The `axum` and `sqlx` picks in §2 are for the Rust services (`emsd`, `ezc-agent`), not for a rewrite of that API. A full Rust API is unpriced, and it brings no security gain from memory safety (Python is memory-safe too) and no measured performance gain. Both paths end with the same two backend runtimes, Rust and Python, because the models stay in Python.
7. **Jobs stay on Celery and Redis.** The earlier reason to move them was that the agent must own progress and cancellation. The agent gets that by calling start, status and cancel tools over MCP ([rust-agent-core.md](rust-agent-core.md) §3.4), so it needs no queue of its own. Celery or RQ with Redis is also what the surveyed Python apps and all three energy peers run ([component-app-survey.md](component-app-survey.md) §2-3).

## 2. The stack

| Layer | Pick | Evidence | Rejected, and why |
|---|---|---|---|
| HTTP + WebSocket (Rust services) | `axum` 0.8 on `tokio`, `tower-http`, `tracing` | 24 of 35 apps; every framework move found went to axum (Kanidm, OpenObserve, crates.io) | actix-web (4 of 35; four RustSec advisories dated 2026-11-06), poem (no release since 2025-07) |
| Database access from Rust | `sqlx` 0.9 on the existing PostgreSQL, only when a Rust service needs direct access | 15 of 35 | diesel (5; six advisories in 2026), sea-orm (5; 2.0 stable since 2026-07) |
| Jobs | Stay in Python on Celery + Redis; the Rust agent drives them through MCP start, status and cancel tools | Celery 5, RQ 4, Redis 13 of 25 Python server apps; OpenSTEF, REopt API and FlexMeasures all use a Redis-backed queue | A Rust-owned Postgres job table (Windmill, crates.io and PostHog do this): relevant only if job execution moves to Rust. apalis: 0 of 35. Rust `celery` crate: dormant since 2023 |
| API contract | `utoipa` 6 + `utoipa-axum` for OpenAPI | 11 of 35 | aide (no stable release in 15 months) |
| Types for the UI | `ts-rs` for Rust types; `openapi-typescript` for the HTTP client | KittyCAD (233 generated files), Codex, crates.io | Specta: release candidate since 2023 |
| Schemas and forms | `schemars` 1.x: JSON Schema from the model types drives the asset inspector forms and the agent's tool schemas | Used by every surveyed agent app | — |
| Partner IoE client | In the Python service layer, next to the code that creates runs | Not surveyed | Rust `reqwest` + `progenitor` (used by Oxide): relevant only if the client moves to Rust, and only for OpenAPI 3.0.x |

Earlier chat suggestions this research overturns: Specta (use `ts-rs`), apalis and a Rust job queue (keep Celery), rig (write the loop), polars as the store (use Parquet + Arrow).

Redis has four uses besides the Celery broker: the app cache (`backend/app/core/cache.py`), SHAP and counterfactual results (`services/cache_service.py`), cached comparison results (`endpoints/algorithm_comparison.py`) and the agent WebSocket ticket store (`services/agent/ws_ticket.py`).

## 3. Per capability

| Capability | Rust side | Python side |
|---|---|---|
| Environment planning | `ezc-site` crate: `SiteModel`, `validate()`, `can_connect()`, `migrate()`; WASM in the browser for instant checks while dragging | Imports the same crate as a PyO3 wheel; generated Pydantic types |
| Energy-asset config | JSON Schema from `schemars` feeds schema-driven forms with units | — |
| AI agent | Own loop in `ezc-agent` on `reqwest` + `eventsource-stream`, `rmcp` for MCP (8 of 15 agent apps), `schemars` for tool schemas; approval policy as an enum in the core, as in Codex | Tools exposed by FastAPI over MCP, including start, status and cancel for jobs |
| Explainable AI | — | Computes attributions (`shap`, `captum`, `dice-ml`), stores them (Parquet rows + a summary row in Postgres) and serves them through the API |
| Datasets | Reads Parquet with `parquet` + `arrow` only if the agent needs direct access | API writes Parquet with pyarrow; Postgres holds the catalog and version manifest; workers read the same files, no copy step |
| Experiment tracking | — | MLflow stays (`mlflow_service.py`) |
| IoE algorithms | — | HTTP client in the service layer; runs appear as jobs like local ones |

Notes:

- The agent needs an OS sandbox (Codex and Zed have one) only if it can run shell commands. With MCP tools only, the approval policy is enough.
- The attribution storage schema is this project's design, not an existing standard.
- ADR 0006 describes ezcross-ems as an algorithm provider to the IoE. Consuming IoE algorithms is the reverse direction over the same contract and needs a short ADR.

## 4. Order of work (replaces the Rust build order given in chat)

`SiteModel` comes first because the schematic and the isometric view both depend on it, and building it in Rust from the start avoids a rewrite.

| Step | Work | Weeks | Exit check |
|---|---|---|---|
| 1 | `ezc-site` crate + WASM spike in the frontend | 1 | Measured `.wasm` size and `validate()` latency; loaded under both the current Next.js/Turbopack build and Vite 8 (the phase-2 target). A Turbopack-only failure means "validate via `emsd` until phase 2", not "WASM blocked" |
| 2 | Type and schema export (`ts-rs`, `schemars`), shared fixture corpus run by `cargo test`, `vitest`, `pytest` | 1 | CI fails on type drift |
| 3 | xyflow wired to the crate; Python wheel and generated Pydantic types; asset registry and all rules | 3 | Old `grid_canvas_state` v3 migrates losslessly |
| 4 | `emsd` and `ezc-agent` use the crate; agent contract freeze | 1 | Fixtures round-trip in Rust |
| 5 | Agent core (10-12 weeks, see roadmap). Jobs, datasets and the IoE client stay in Python | see roadmap | 20/20 eval, D5 = 0 |

Fallback if WASM tooling blocks step 1: keep the crate as the only rule owner, call it through `emsd` on commit, and ship a generated compatibility table to TypeScript for hover feedback. Last resort: a hand-written TypeScript validator kept in step by the fixture corpus.

## 5. Not verified

- Nothing was built. WASM size and latency for `ezc-site` are unmeasured; WASM under Turbopack is untested.
- `packages/ezcross-engine` allows Python 3.11, which an `abi3-py312` wheel excludes.
- Only two documented cases of Rust and Python sharing one schema during a migration were found (PostHog, one vendor write-up).
- The IoE's OpenAPI version is unknown.
- `sqlx` had one release in 12 months and its repository moved organisation; `rmcp` shipped three major versions in 12 months. Pin both.
