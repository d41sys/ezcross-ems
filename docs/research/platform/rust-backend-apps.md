# B1 — Rust backend survey: what 35 real apps use (research date 2026-11-12)

Scope: backend stack choice for `ezcross-ems` (Python FastAPI/SQLAlchemy/Celery/Redis/Postgres 16 → Rust step by step; Python kept only for PyTorch / MILP / SHAP workers). Read-only research; nothing in the repo was edited.

Evidence legend
- **lock** = direct dependencies of workspace members, parsed from the committed `Cargo.lock` at the default branch on 2026-11-12 (a crate is "direct" if a path/workspace package lists it). This includes optional/dev deps, so counts can overstate runtime use.
- **tree** = repo file tree listing. **code** = a source/doc file I opened. **gh** = GitHub API (stars, releases, issues). **crates.io** = crates.io API.
- `[vendor]` = self-claim by the project. `[INFERENCE]` = my reasoning. `n/d` = looked, insufficient data.

---

## 1. Answer first

**Recommended stack (ranked), with the survey number behind each pick**

| Rank | Layer | Pick | Why (survey evidence) |
|--:|---|---|---|
| 1 | HTTP + runtime | **tokio + axum 0.8 + tower-http + tracing** | tokio is a direct dep in 35/35 (Zed's editor side also uses smol/async-std). axum is a direct dep in **24/35** apps (23 use it as the only HTTP framework; Vector mixes it with warp). actix-web 4, poem 1, rocket 1, warp 2 (1 overlap), custom hyper 3, dropshot 1. 21/24 axum apps are on 0.8.x (lock). The two closest analogues to us (crates.io, Windmill) are axum. Every framework move found in the survey went *to* axum (tide→axum Kanidm, actix-web→axum OpenObserve 2026-01, conduit→axum crates.io, warp→axum Vector issue still open); none went away from it. |
| 2 | Postgres layer | **sqlx 0.9 (SQL-first, no schema ownership) — keep Alembic as the only DDL owner** | sqlx is the most common relational layer: direct in **15/35**; diesel 5 (3 with diesel-async); sea-orm 5. For a team with Alembic-owned migrations, sqlx adds no second schema source: PostHog (Django owns the main DB; Rust services use sqlx) is the documented precedent (§5a). Diesel is the credible alternative (crates.io, Lemmy, Neon; Postgres-only needs are fine) but wants `schema.rs` kept in sync. sea-orm 2.0 went stable 2026-07-20 and brings its own migration tool/entity-first workflow — not needed here. |
| 3 | Jobs / long-running work | **Postgres job table claimed with `FOR UPDATE SKIP LOCKED` inside `emsd`, Rust spawns Python worker subprocess (JSON in, JSON-lines progress out), cancel = signal + DB flag** | Windmill (the one surveyed app that runs Python from a Rust server) does exactly this: queue = Postgres `v2_job_queue` + `SKIP LOCKED`, worker spawns `uv`/python via `Command`, args in `args.json`. crates.io (`crates_io_worker`) and PostHog (`cyclotron`) also use own Postgres queues. **apalis: 0/35 apps**, 1.0 only on 2026-10-12. Celery-from-Rust crate (`celery` 0.5.5) last released 2023-09 → do not build on it. |
| 4 | API contract | **REST + OpenAPI via `utoipa` 6 + `utoipa-axum`; TS client via `openapi-typescript`** | utoipa direct in **11/35** (crates.io, Convex, Restate use `utoipa-axum`); aide only Svix (1/35, 0.15.1 from 2025-08, 0.16 still alpha). crates.io ships `packages/crates-io-api-client` built with openapi-typescript (code). GraphQL 2/35 (SurrealDB, Tabby), JSON-RPC 0, gRPC (tonic) 18/35 — mostly DB engines; not needed for a lab UI. |
| 5 | Shared types for `SiteModel` / UI | **`ts-rs` 12 for domain types → TS; `schemars` 1.x for JSON Schema (asset forms + MCP tool schemas)** | ts-rs: Lemmy (27 workspace crates), 437 reverse deps, 10.5 M recent downloads, 2 releases in 12 months. specta: only Spacedrive in apps and Tauri itself; `specta` 2.x has been `-rc` since **2023-07-17** (rc.28 on 2026-11-05; `tauri-specta` rc.28 on 2026-11-11) — use only if you want typed Tauri commands and accept RC churn. schemars 1.2.3: 14/35 apps, 642 M downloads, and `rmcp` (official MCP SDK, 7/35 apps) uses it for tool schemas (`schemars` is an optional normal dependency of rmcp 3.9.0 per the crates.io dependencies API). |
| 6 | Agent / MCP | **`rmcp` 3.9** | 7/35 apps already ship it (Spacedrive, GitButler, SurrealDB, Atuin, Windmill, Rerun, PostHog); official `modelcontextprotocol/rust-sdk`, Apache-2.0, 28 M recent downloads. No surveyed app documents an approvals flow → n/d; model approvals as DB rows + SSE [INFERENCE]. |
| 7 | IoE partner client | **`reqwest` 0.13 + `serde` types; generate with `progenitor` 0.16 only if the partner's OpenAPI is 3.0.x** | reqwest: direct in 34/35 apps (904 M downloads). progenitor targets OpenAPI **3.0.x** (README) and is used in Oxide's Omicron (20 workspace crates) but **0/34 other apps**. Partner spec version = unknown → gap. |
| 8 | Config / observability / auth | **clap + serde + toml (+dotenvy); tracing + tracing-subscriber (OTLP optional); `jsonwebtoken` + `openidconnect` for TU/e SSO** | clap 31/35, toml 22, dotenvy 12; `config` crate 5, figment 3 (figment last release 2024-05-17). tracing 33/35, OTLP exporter 20/35. jsonwebtoken 20/35, argon2 11, openidconnect 5. |

**Not recommended:** loco-rs (0/35 apps; README names 2 adopters; 13 GitHub dependents), apalis for the Python bridge, poem/salvo (1 and 0 notable apps; poem has had no crates.io release since 2025-07-28), PyO3-embedding Python into `emsd` for PyTorch/MILP (only InfluxDB 3 embeds Python; it bundles `python-build-standalone` and links `libpython` — heavy and crash-coupled [INFERENCE]).

**How the 7 capabilities map**
1. `SiteModel` + shared `validate()`: plain Rust crate (no framework dep) → `ts-rs` types; field-level checks with hand code or `validator` 0.21 (4/35 apps); `garde` 0/35. Cross-field site-topology rules need code either way [INFERENCE]. WASM sharing with the SPA: n/d in this survey.
2. Schema-driven asset forms: `schemars` JSON Schema from the Rust asset structs. No surveyed app ships forms from it → UI side n/d.
3. AI agent + MCP + approvals: `rmcp` in `ezc-agent`; approvals n/d (see above).
4. Explainable AI results: Python SHAP writes JSON/Arrow artifacts, Rust stores + serves them; survey has no direct example → n/d.
5. Hourly datasets (8,760 steps/yr): out of this report's scope (peer `RustAgentDataStack`); nothing in the survey contradicts plain Postgres tables for this volume [INFERENCE].
6. IoE client: reqwest (+ progenitor if OpenAPI 3.0.x).
7. Jobs with progress/cancel → Python workers: row 3 above; gRPC to a warm model server (Hugging Face TGI pattern) only if model load time forces it.

---

## 2. Survey: 35 apps (identity)

Selected from your candidate list after verification; dropped: Shuttle, AppFlowy-Cloud, TensorZero (all **archived** on GitHub), Lance/LanceDB (libraries; axum only in `lance-namespace-impls` / `lancedb-cli`), Pingora (framework, no lockfile), ParadeDB (Postgres extension, no server), Garage / Deno Deploy / Kittycad-Zoo (not checked → insufficient data), Hoppscotch *backend* (NestJS/Prisma; only its Tauri Agent is Rust). Added: Kanidm, Rauthy, Sentry Relay, Restate, Materialize, Stalwart, RustFS, PostHog `rust/`, Hoppscotch Agent, Supabase edge-runtime, Oxide Omicron. Stars/pushes from GitHub API on 2026-11-12. "Latest GH release" is the repo's Releases feed; several repos do not use it for their real cadence (Spacedrive 0.4.3 from 2025-03 while `main` was pushed 2026-11-06; Neon's feed shows a 2025-07 proxy tag; Databend tags are nightly-style `v1.2.881`).

| # | App | Category | Stars | Latest GH release (date) | Last push | Licence |
|--:|---|---|--:|---|---|---|
| 1 | [Spacedrive](https://github.com/spacedriveapp/spacedrive) | Local-first file manager; Tauri desktop + Rust core/CLI daemon | 39,500 | 0.4.3 (2025-03-24) | 2026-11-06 | Apache-2.0 |
| 2 | [GitButler](https://github.com/gitbutlerapp/gitbutler) | Desktop Git client (Tauri); Rust local server crate `but-server` | 21,959 | release/0.23.4 (2026-11-11) | 2026-11-12 | FSL-1.1-MIT |
| 3 | [Zed (collab server)](https://github.com/zed-industries/zed) | Editor; `crates/collab` server (collaboration, Postgres) | 94,803 | v1.28.1 (2026-11-11) | 2026-11-12 | GPL-3.0-or-later (collab) / Apache-2.0 per crate |
| 4 | [Lemmy](https://github.com/LemmyNet/lemmy) | Self-hosted federated forum + web UI | 14,678 | 0.19.21 (2026-10-26) | 2026-11-10 | AGPL-3.0 |
| 5 | [Meilisearch](https://github.com/meilisearch/meilisearch) | Self-hosted search engine, HTTP API | 59,841 | v1.56.2 (2026-11-09) | 2026-11-12 | MIT + BUSL-1.1 (EE parts) |
| 6 | [Qdrant](https://github.com/qdrant/qdrant) | Vector DB, REST + gRPC | 35,526 | v1.20.0 (2026-10-22) | 2026-11-12 | Apache-2.0 |
| 7 | [InfluxDB 3 Core](https://github.com/influxdata/influxdb) | Time-series DB (data/analytics), embedded Python engine | 31,809 | v3.12.2 (2026-11-02) | 2026-11-11 | Apache-2.0 |
| 8 | [GreptimeDB](https://github.com/GreptimeTeam/greptimedb) | Time-series / observability DB | 6,808 | v1.3.0 (2026-10-28) | 2026-11-12 | Apache-2.0 |
| 9 | [RisingWave](https://github.com/risingwavelabs/risingwave) | Streaming DB | 9,411 | v3.1.1 (2026-11-05) | 2026-11-12 | Apache-2.0 |
| 10 | [Databend](https://github.com/databendlabs/databend) | Cloud data warehouse | 9,492 | v1.2.881 (2026-04-17) | 2026-11-12 | Apache-2.0 |
| 11 | [SurrealDB](https://github.com/surrealdb/surrealdb) | Multi-model DB server | 33,308 | v4.0.1 (2026-11-09) | 2026-11-09 | BSL-1.1 |
| 12 | [Neon](https://github.com/neondatabase/neon) | Serverless Postgres control/storage plane | 23,325 | release-proxy-8853 (2025-07-29) | 2026-08-31 | Apache-2.0 |
| 13 | [Vector](https://github.com/vectordotdev/vector) | Observability data pipeline agent/daemon | 22,875 | v0.61.0 (2026-10-29) | 2026-11-12 | MPL-2.0 |
| 14 | [Atuin (client + sync server)](https://github.com/atuinsh/atuin) | Shell-history sync: local SQLite client + self-hosted server | 32,326 | v18.24.6 (2026-11-10) | 2026-11-12 | MIT |
| 15 | [Vaultwarden](https://github.com/dani-garcia/vaultwarden) | Self-hosted password manager server + web vault | 70,640 | 1.37.5 (2026-11-01) | 2026-11-11 | AGPL-3.0 |
| 16 | [crates.io backend](https://github.com/rust-lang/crates.io) | Package registry backend + Ember web UI | 3,754 | no GH release feed | 2026-11-12 | Apache-2.0 (GH)  |
| 17 | [Windmill](https://github.com/windmill-labs/windmill) | Self-hosted workflow/job platform; Rust server+workers run Python/TS/etc. scripts | 18,548 | v1.870.0 (2026-11-12) | 2026-11-12 | AGPL-3.0 / Apache-2.0 + proprietary EE |
| 18 | [Rerun](https://github.com/rerun-io/rerun) | Data viz SDK + viewer/server (analytics) | 11,780 | 0.43.1 (2026-11-11) | 2026-11-12 | Apache-2.0 |
| 19 | [Rivet](https://github.com/rivet-gg/rivet) | Self-hosted actor/game-server orchestration engine | 6,878 | v3.1.1 (2026-11-11) | 2026-11-12 | Apache-2.0 |
| 20 | [Svix server](https://github.com/svix/svix-webhooks) | Webhooks-as-a-service server (Postgres + Redis) | 3,480 | server-v1.105.0 (2026-11-11) | 2026-11-12 | MIT |
| 21 | [Convex backend](https://github.com/get-convex/convex-backend) | Self-hostable reactive DB + backend platform | 12,795 | precompiled-2026-10-22-1447815 (2026-10-22) | 2026-11-12 | FSL-1.1-Apache-2.0 |
| 22 | [Tabby](https://github.com/TabbyML/tabby) | Self-hosted AI coding assistant server + web UI | 33,935 | v0.32.0 (2026-01-25) | 2026-06-30 | Apache-2.0 + proprietary ee/ |
| 23 | [OpenObserve](https://github.com/openobserve/openobserve) | Observability platform (logs/metrics/traces) + web UI | 23,031 | v1.2.0-rc2 (2026-11-12) | 2026-11-12 | AGPL-3.0 |
| 24 | [Quickwit](https://github.com/quickwit-oss/quickwit) | Distributed search/log engine | 11,788 | v0.9.3 (2026-10-22) | 2026-11-12 | Apache-2.0 |
| 25 | [Kanidm](https://github.com/kanidm/kanidm) | Self-hosted identity management server | 5,559 | v1.12.0 (2026-11-01) | 2026-11-12 | MPL-2.0 |
| 26 | [Rauthy](https://github.com/sebadob/rauthy) | Self-hosted OIDC provider + web UI | 1,443 | v0.37.2 (2026-10-19) | 2026-11-12 | Apache-2.0 |
| 27 | [Sentry Relay](https://github.com/getsentry/relay) | Event-ingest proxy (Rust service beside Python Sentry) | 405 | 26.10.1 (2026-10-28) | 2026-11-12 | FSL-1.1-Apache-2.0 |
| 28 | [Restate](https://github.com/restatedev/restate) | Durable-execution runtime server | 4,693 | v1.8.1 (2026-10-21) | 2026-11-12 | BUSL-1.1 |
| 29 | [Materialize](https://github.com/MaterializeInc/materialize) | Streaming SQL DB | 6,400 | v26.50.0 (2026-11-12) | 2026-11-12 | BSL (BUSL-style) |
| 30 | [Stalwart](https://github.com/stalwartlabs/stalwart) | Mail/collab server + web admin | 15,876 | v1.1.0 (2026-11-09) | 2026-11-10 | AGPL-3.0 + enterprise licence |
| 31 | [RustFS](https://github.com/rustfs/rustfs) | S3-compatible object store + console | 36,012 | 1.0.5 (2026-11-10) | 2026-11-12 | Apache-2.0 |
| 32 | [PostHog (`rust/` workspace)](https://github.com/PostHog/posthog) | Product analytics; Rust services beside Django monolith | 40,761 | posthog-cli/v0.20.0 (2026-11-12) | 2026-11-12 | MIT Expat + proprietary ee/ |
| 33 | [Hoppscotch Agent (`packages/hoppscotch-agent`)](https://github.com/hoppscotch/hoppscotch) | Rust daemon inside Tauri app for API client; (Hoppscotch backend itself is NestJS/Prisma, not Rust) | 80,788 | 2026.10.1 (2026-11-05) | 2026-11-05 | MIT |
| 34 | [Supabase edge-runtime](https://github.com/supabase/edge-runtime) | Deno/V8 function host (hyper) | 998 | v1.78.1 (2026-11-05) | 2026-11-05 | MIT |
| 35 | [Oxide Omicron](https://github.com/oxidecomputer/omicron) | Rack control plane; dropshot servers, progenitor-generated clients | 620 | no GH release feed | 2026-11-12 | MPL-2.0 |

Row numbers match the table above. All "version" values are the highest version of that crate present in the lock (transitive copies can inflate; e.g. Zed's axum 0.6.20 is the collab server's).

## 3. Survey: stack per app (HTTP, DB, migrations, jobs)

Runtime is **tokio in 35/35** (Zed's editor side also uses smol/async-std; collab is tokio).

| # | App | HTTP / RPC framework (lock) | DB layer → database | Migrations | Background-job mechanism |
|--:|---|---|---|---|---|
| 1 | Spacedrive | axum 0.7.9 | sea-orm 1.1.16 + sqlx 0.8.6 + rusqlite; SQLite [INFERENCE] | sea-orm-migration (tree `core/src/infra/db/migration`) | own job system (tree `core/src/infra/job`, `crates/task-system`) |
| 2 | GitButler | axum 0.8.9 (only crate `but-server`) | rusqlite → SQLite | n/d | n/d |
| 3 | Zed collab | axum 0.6.20 | sea-orm 1.1.10 + sqlx 0.8.6 → Postgres (lock has sqlx-postgres; tree `crates/collab/migrations`) | SQL files in `crates/collab/migrations`; tool n/d (no sea-orm-migration in lock) | n/d |
| 4 | Lemmy | actix-web 4.18.1 | diesel 2.3.14 + diesel-async → Postgres | diesel_migrations (tree `migrations/` 1,039 files) | `clokwerk` scheduler (lock); federation send queue n/d |
| 5 | Meilisearch | actix-web 4.14.1 (a `rocket` entry in lock is only the vendored `reqwest-eventsource` crate) | none (embedded engine) | n/a | own task queue (tree `crates/index-scheduler`) |
| 6 | Qdrant | actix-web 4.15.0 (REST) + tonic 0.14.6 (gRPC) | none (embedded storage) | n/a | n/d |
| 7 | InfluxDB 3 | custom hyper 1.x + tower (no axum/actix direct) + tonic | sqlx (1 crate, backends in lock: pg/sqlite/mysql) | n/d | n/d |
| 8 | GreptimeDB | axum 0.8.4 (+0.6.20) + tonic 0.14.2 | own engine; sqlx/tokio-postgres/mysql_async used for metadata/protocol | n/a | n/d |
| 9 | RisingWave | axum 0.8.8 + tonic (via `madsim-tonic` fork) | sea-orm 1.1.1 + sqlx 0.8.2 → SQLite/PG/MySQL meta store | sea-orm-migration | streaming-job engine (not a task queue) |
| 10 | Databend | **poem 3.1.10** + tonic 0.14.5 | own engine; sqlx 2 crates, mysql_async, redis | n/a | n/d |
| 11 | SurrealDB | axum 0.8.9 + tonic 0.14.6 | own KV | n/a | n/d |
| 12 | Neon | axum 0.8.1 + hyper + tonic 0.13.1 | diesel 2.2.6 + diesel-async + tokio-postgres → Postgres (storage controller) | diesel_migrations | n/d |
| 13 | Vector | **warp 0.4.3 + axum 0.7.9/0.8.9** + tonic | none (sqlx/tokio-postgres only as sources) | n/a | n/a |
| 14 | Atuin | axum 0.8.9 + tonic 0.14.6 | sqlx 0.9.0 → Postgres / SQLite / MySQL; client rusqlite | sqlx migrations per backend (tree `crates/atuin-server/src/db/{postgres,sqlite,mysql}/migrations`) | none seen |
| 15 | Vaultwarden | **rocket 0.5.2** | diesel 2.3.14 → SQLite / MySQL / Postgres (lock: libsqlite3-sys, mysqlclient-sys, pq-sys) | diesel_migrations (tree `migrations/` 506 files) | n/d |
| 16 | crates.io | axum 0.8.9 | diesel 2.3.14 + diesel-async + tokio-postgres → Postgres | diesel_migrations (tree `migrations/` 890 files) | **own Postgres queue `crates_io_worker`**: `background_jobs` table, priorities, dedup, retry/backoff, `NOTIFY`/`LISTEN` wake-up + polling (code: crate README) |
| 17 | Windmill | axum 0.8.9 + tonic | sqlx 0.8.6 → Postgres (+tokio-postgres, mysql_async, tiberius — likely script-resource drivers [INFERENCE]) | SQL files in `backend/migrations` (1,436) | **Postgres queue `v2_job_queue`, `FOR UPDATE SKIP LOCKED`** (code `windmill-common/src/worker.rs`) |
| 18 | Rerun | axum 0.8.9 + tonic 0.14.6 | none | n/a | n/a |
| 19 | Rivet | axum 0.8.9 (+0.7.9) | rusqlite; own storage (tree `engine/packages/depot-worker`) | n/d | own workflow engine [INFERENCE] |
| 20 | Svix | axum 0.8.9 | sea-orm 2.0.4 + sqlx 0.9.0 → Postgres/SQLite; redis (bb8) | `.up.sql/.down.sql` files (tree `server/svix-server/migrations`, 33) | own queue module (tree `src/queue`; Redis, RabbitMQ `lapin` in lock) |
| 21 | Convex | axum 0.8.8 + tonic 0.14.9 | custom DB over tokio-postgres / mysql_async / rusqlite | n/d | own `cron_jobs`, `scheduled_jobs` crates (tree) |
| 22 | Tabby | axum 0.7.5/0.8.3 | sqlx 0.7.3 (old) → SQLite [INFERENCE] | SQL files (tree `ee/tabby-db/migrations`, 99) | own `background_job` service (tree `ee/tabby-webserver/src/service/background_job`) |
| 23 | OpenObserve | axum 0.8.9 (**from actix-web**, 2026-01) + tonic | sea-orm 1.1.20 + sqlx 0.8.6 → SQLite/PG/MySQL meta store | sea-orm-migration (tree `src/infra/src/table/migration`) | own `jobs`/`scheduler` (tree) + NATS (`async-nats`) |
| 24 | Quickwit | **warp 0.4.3** + tonic | sqlx 0.8.6 + sea-query → Postgres metastore [INFERENCE] | n/d | n/d |
| 25 | Kanidm | axum 0.8.9 (**from tide**) | rusqlite → SQLite | n/d | n/d |
| 26 | Rauthy | actix-web 4.18.1 | hiqlite (Raft SQLite) + rusqlite + tokio-postgres/deadpool | **refinery** (+ tree `migrations/`) | n/d |
| 27 | Sentry Relay | axum 0.8.9 | redis, sqlx (1 crate), rdkafka | n/d | n/d |
| 28 | Restate | axum 0.8.9 + tonic 0.14.9 | own storage | n/a | n/a (it *is* the job runtime) |
| 29 | Materialize | axum 0.8.9 + tonic 0.14.9 | tokio-postgres / deadpool / rusqlite | n/d | n/d |
| 30 | Stalwart | **custom hyper 1.x** (no axum/actix) | pg / mysql / sqlite / redis / Kafka / NATS backends | n/d | async-nats, rdkafka |
| 31 | RustFS | axum 0.8.9 + hyper + tonic | tokio-postgres / mysql_async / redis as notification targets | n/a | async-nats, lapin |
| 32 | PostHog `rust/` | axum (lock 0.6/0.7/0.8; workspace pin 0.7.5) + tonic | sqlx 0.8.6 → Postgres; rdkafka, ClickHouse | **sqlx for Rust-owned DBs** (`Dockerfile.sqlx-migrate`: persons, behavioral cohorts, cyclotron); main DB schema owned by Django `bin/migrate` (code: `rust/README.md`) | **`cyclotron`: Postgres-backed job queue with Node bindings** (code: README) |
| 33 | Hoppscotch Agent | axum 0.7.9 inside Tauri `src-tauri` | none | n/a | n/a |
| 34 | Supabase edge-runtime | custom hyper 0.14/1.5 + tower; embeds Deno | none | n/a | n/a |
| 35 | Oxide Omicron | **dropshot** (73 crates) + hyper; clients via **progenitor** (20 crates) | diesel 2.3.13 (11 crates) + tokio-postgres (12) | n/d | n/d |

## 4. Survey: API style, TypeScript types, auth, observability, config

| # | App | API style | TS type generation | Auth crates (lock) | Observability | Config |
|--:|---|---|---|---|---|---|
| 1 | Spacedrive | typed internal ops (tree `core/src/ops/api_types.rs`) + `rmcp` | **specta 2.0.0-rc.22** + specta-typescript (code-search hit in `core/src/ops/api_types.rs`) | argon2 | tracing, tracing-subscriber, tracing-appender | clap, toml, serde_yaml |
| 2 | GitButler | Tauri commands + `rmcp` | n/d | none | tracing (+console-subscriber) | clap, toml |
| 3 | Zed collab | protobuf RPC (prost) | n/d | jsonwebtoken | tracing, prometheus | envy, dotenvy, toml |
| 4 | Lemmy | REST JSON (no OpenAPI crate) | **ts-rs 12.0.1** in 27 workspace crates (code-search hits in `crates/db_schema/src/source/*.rs`) | jsonwebtoken, bcrypt, totp-rs | tracing, prometheus | clap |
| 5 | Meilisearch | REST + **utoipa 5.5.0 + utoipa-scalar**; own `openapi-generator` crate (tree) | n/d | jsonwebtoken (+ own `meilisearch-auth`) | tracing, prometheus | clap, toml |
| 6 | Qdrant | REST + gRPC; schemars | n/d | jsonwebtoken | tracing, prometheus | `config`, clap |
| 7 | InfluxDB 3 | custom HTTP + gRPC; embedded Python | n/a | none direct | tracing, prometheus | clap, dotenvy |
| 8 | GreptimeDB | HTTP + gRPC + MySQL/PG wire | n/d | none direct | tracing, OTLP, prometheus | `config`, clap, toml |
| 9 | RisingWave | gRPC + PG wire + axum dashboard | n/d | jsonwebtoken | tracing, OTLP, prometheus | clap, toml, serde_yaml |
| 10 | Databend | HTTP + MySQL/ClickHouse/Flight | n/d | jsonwebtoken | log, OTLP | clap, toml, serde_yaml |
| 11 | SurrealDB | **GraphQL (async-graphql 7.2.1)** + REST + RPC; `rmcp` | n/d | jsonwebtoken, argon2, bcrypt | tracing, OTLP | clap, toml |
| 12 | Neon | REST/gRPC (internal) | n/d | jsonwebtoken | tracing, OTLP, sentry, prometheus | clap, toml |
| 13 | Vector | HTTP sinks/sources + gRPC | n/a | none | tracing, metrics | clap, toml, serde_yaml |
| 14 | Atuin | REST JSON + gRPC + `rmcp` | n/a | argon2 (+ own session tokens [INFERENCE]) | tracing, OTLP, metrics | **`config`**, clap, toml |
| 15 | Vaultwarden | REST (Bitwarden-compatible) | n/a | jsonwebtoken, argon2, webauthn-rs, openidconnect | tracing, log | dotenvy |
| 16 | crates.io | REST + **utoipa 6.0.0 + utoipa-axum** | **OpenAPI → openapi-typescript** (tree `packages/crates-io-api-client`, `crates-io-msw`) | oauth2 (GitHub), jsonwebtoken | tracing, OTLP | dotenvy, clap, toml |
| 17 | Windmill | REST; **hand-written `openapi.yaml`** (tree) + `rmcp` | n/d | jsonwebtoken, oauth2, openidconnect, argon2, tower-cookies | tracing, OTLP, prometheus | env vars, toml |
| 18 | Rerun | gRPC (re_protos) + `rmcp` | n/a | jsonwebtoken | tracing, OTLP | clap, toml |
| 19 | Rivet | REST + **utoipa 5.5.0** → committed `engine/artifacts/openapi.json` (tree) | n/d | jsonwebtoken | tracing, OTLP, sentry, prometheus | **figment, config**, dotenvy |
| 20 | Svix | REST + **aide 0.14.2** → committed `server/openapi.json`; `codegen/` for SDKs (tree) | OpenAPI-driven SDK codegen (tree `codegen/lib-openapi.json`) | none direct (custom) | tracing, OTLP, sentry | **figment**, dotenvy, clap |
| 21 | Convex | REST + gRPC + **utoipa 5.5.0 + utoipa-axum**; committed `*-openapi.json` (tree `npm-packages/@convex-dev/platform`) | n/d | oauth2, openidconnect, tower-cookies | tracing, sentry, prometheus, metrics | dotenvy, clap |
| 22 | Tabby | REST + **utoipa 5.3.1 + swagger-ui**; **GraphQL (juniper)**; `clients/tabby-openapi/openapi.json` (tree) | n/d | jsonwebtoken, argon2, openidconnect | tracing, OTLP | dotenvy, clap |
| 23 | OpenObserve | REST + **utoipa 5.5.0 + swagger-ui** + gRPC | n/d | jsonwebtoken, argon2 | tracing, OTLP, prometheus | **`config` (39 workspace crates)**, dotenvy |
| 24 | Quickwit | REST + **utoipa 4.2.3** + gRPC | n/d | none | tracing, OTLP, prometheus | serde_yaml, toml, dotenvy |
| 25 | Kanidm | REST + **utoipa 5.5.0 + swagger-ui** | n/d | webauthn-rs | tracing, OTLP | clap, toml |
| 26 | Rauthy | REST + **utoipa 6.0.0 + swagger-ui** | n/d | argon2, webauthn-rs | tracing, prometheus | toml, dotenvy, validator |
| 27 | Sentry Relay | HTTP ingest | n/a | none | **sentry**, metrics | clap, serde_yaml |
| 28 | Restate | REST + **utoipa 6.0.0 + utoipa-axum** + gRPC + schemars | n/d | jsonwebtoken | tracing, OTLP, metrics | **figment**, clap, toml |
| 29 | Materialize | PG wire + HTTP + utoipa 6.0.0 | n/d | jsonwebtoken, tower-sessions | tracing, OTLP, sentry, prometheus | clap, toml |
| 30 | Stalwart | JMAP/IMAP/SMTP + admin REST | n/a | jsonwebtoken, argon2, totp-rs | none direct (own) | n/d |
| 31 | RustFS | S3 REST + gRPC | n/a | jsonwebtoken, openidconnect, argon2 | tracing, OTLP, metrics | clap, toml |
| 32 | PostHog `rust/` | REST + gRPC + `rmcp` | n/d | jsonwebtoken | tracing, OTLP (old 0.22) | **envconfig 0.10.0** (manifest), clap |
| 33 | Hoppscotch Agent | local HTTP relay | n/a | none | tracing | n/d |
| 34 | edge-runtime | HTTP (Deno host) | n/a | none | tracing, OTLP | dotenvy, clap |
| 35 | Omicron | **dropshot** → OpenAPI (schemars 76 crates, openapiv3 10) → **progenitor** clients | n/a | argon2, **oso** | slog (110 crates), tracing (1) | clap, toml |

## 5. Counts per choice (35 apps, lock direct deps)

| Choice | Count | Apps |
|---|--:|---|
| tokio | 35/35 | all |
| **axum** | **24** | 23 sole + Vector (also warp) |
| actix-web | 4 | Lemmy, Meilisearch, Qdrant, Rauthy |
| warp | 2 | Vector (also axum), Quickwit |
| poem | 1 | Databend |
| rocket | 1 | Vaultwarden |
| salvo | 0 | — |
| loco-rs | 0 | (framework itself excluded) |
| custom hyper/tower (no framework) | 3 | InfluxDB 3, Stalwart, edge-runtime |
| dropshot | 1 | Omicron |
| tonic (gRPC) | 18 | mostly DB engines + Windmill, Atuin, Convex, RustFS, Kanidm, Restate |
| **sqlx** | **15** | Spacedrive, Zed, InfluxDB 3, GreptimeDB, RisingWave, Databend, Vector, Atuin, Windmill, Svix, Tabby, OpenObserve, Quickwit, Relay, PostHog (as the *app-state* layer: Atuin, Windmill, Svix, Tabby, PostHog, Zed, Spacedrive, OpenObserve, Quickwit [INFERENCE]) |
| diesel (+diesel-async) | 5 (3) | Lemmy, Vaultwarden, crates.io, Neon, Omicron (diesel-async: Lemmy, Neon, crates.io) |
| sea-orm | 5 | Spacedrive, Zed, RisingWave, Svix, OpenObserve |
| tokio-postgres (direct) | 15 | mostly drivers inside engines/clients; as the app-state layer only Rauthy and Omicron [INFERENCE] |
| rusqlite | 9 | local/embedded SQLite |
| apalis / tokio-cron-scheduler | 0 / 0 | — |
| own Postgres-backed queue (verified in code/README) | 3 | crates.io (`crates_io_worker`), Windmill (`v2_job_queue`), PostHog (`cyclotron`) |
| other own job/scheduler modules (tree dirs; backing store n/d) | 6 | Spacedrive, Meilisearch, Convex, Tabby, OpenObserve, Svix (Redis/RabbitMQ queue module) |
| utoipa | 11 | Meilisearch, crates.io, Rivet, Convex, Tabby, OpenObserve, Quickwit, Kanidm, Rauthy, Restate, Materialize |
| aide / dropshot / poem-openapi | 1 / 1 / 0 | Svix / Omicron / — |
| async-graphql / juniper | 1 / 1 | SurrealDB / Tabby |
| rmcp (MCP) | 7 | Spacedrive, GitButler, SurrealDB, Atuin, Windmill, Rerun, PostHog |
| schemars | 14 | many (config schemas, MCP, OpenAPI via dropshot/aide) |
| ts-rs / specta / typeshare | 1 / 1 / 0 | Lemmy / Spacedrive / (archived Shuttle) |
| migrations: diesel_migrations / sea-orm-migration / refinery | 4 / 3 / 1 | + plain `sqlx migrate`-style SQL dirs (Atuin, Svix, PostHog, Windmill, Tabby, Zed) |
| jsonwebtoken / argon2 / openidconnect / oauth2 | 20 / 11 / 5 / 3 | — |
| tracing / OTLP exporter / tracing-opentelemetry / prometheus / sentry | 33 / 20 / 17 / 16 / 6 | — |
| clap / toml / dotenvy / serde_yaml / `config` / figment | 31 / 22 / 12 / 9 / 5 / 3 | — |
| validator / garde | 4 / 0 | Qdrant, Svix, Tabby, Rauthy |
| pyo3 | 5 | **embed in server**: InfluxDB 3; **Python modules built from Rust**: Qdrant (`qdrant-edge-py`), Databend (`bendpy`), Rerun (`rerun_py`), PostHog (`hogql_parser_rs`, `deltalite-python`) (lock: crates depending on pyo3) |
| reqwest / rust-embed | 34 / 10 | — |

axum version spread among its 24 users (max in lock): 0.8.x = 21, 0.7.x = 2 (Spacedrive, Hoppscotch Agent), 0.6.x = 1 (Zed). sqlx spread among 15 (max in lock): 0.9.x = 3 (GreptimeDB, Atuin, Svix; Loco demo too), 0.8.x = 11, 0.7.x = 1 (Tabby).

## 5b. Notable framework / ORM migrations with stated reasons

| App | Move | Date | Reason stated | Source |
|---|---|---|---|---|
| Kanidm | tide → axum | issue 2023-06-28 | "`tide` is unmaintained". Maintainer comment rejects actix ("we used it in the past and I had bad experiences"), rocket ("not a fan of its architecture, slow is an issue"); axum chosen for hyper/reqwest alignment, support, maintenance | issue #1787 |
| OpenObserve | actix-web → axum | merged 2026-01-13 (PR #9912, +10,781/−12,201, 127 files; follow-up fixes #10040, #10783, #10805); last transitive actix-web dropped 2026-11-09 (PR #16601) | PR body does not state a reason → n/d | PR #9912 |
| crates.io | conduit/`conduit-axum` → axum | 2023 (cleanup PRs #5781, #5856, #6305, #6446, #6631) | reason not read → n/d | PR list |
| crates.io | sync diesel + r2d2 → `diesel-async` (incremental) | 2024-02 → 2024-11 (#8182, #9161, #10041) | "r2d2 is not supported by diesel_async"; step 1 adds async pools beside r2d2 and migrates one endpoint + one job; step 2 uses `AsyncConnectionWrapper` + `spawn_blocking` as "an intermediate step" so sync and async queries coexist | PRs #8182, #9161 |
| Vector | warp → axum | issue 2022-07-15, **still open** in 2026-11 (both direct) | "axum … has replaced warp in several dependencies (specifically tonic) — consolidate usage and reduce dependencies" | issue #13579 |
| AppFlowy-Cloud (archived) | mixed actix-web 4.11 + axum 0.7.9 | lock | reason n/d | lock |
| diesel ↔ sqlx | none found among the 35 | — | insufficient data (no app documents such a move) | — |

Counter-direction: none found. Lemmy, Meilisearch, Qdrant, Rauthy remain on actix-web (all four are healthy; actix-web had 12 releases in the last 12 months).

## 6. Crate health (crates.io + GitHub API, 2026-11-12)

"Rel/12mo" = non-yanked releases created since 2025-11-12 (stable in brackets). "Issues" = GitHub `open_issues_count` (includes PRs). Owners are crates.io owners. MSRV is the crates.io `rust_version` of the latest release.

| Crate | Latest stable (date) | Pre-release | Downloads total / recent (90d) | Reverse deps | Owner / org | Licence | MSRV | GH issues · last push | Rel/12mo | 2025-26 signals |
|---|---|---|---|--:|---|---|---|---|---|---|
| axum | 0.8.9 (2026-04-14) | none current | 586.5 M / 161.2 M | 10,587 | tokio-rs core team | MIT | 1.80 | 111 · 2026-11-12 | 3 (3) | 0.8.0 on 2025-01-01 (breaking: ws `Message` uses `Bytes`/`Utf8Bytes`, `Option` extractors changed). Still 0.x. |
| actix-web | 4.19.0 (2026-11-09) | none | 90.4 M / 13.3 M | 1,766 | actix core team | MIT OR Apache-2.0 | 1.89 | 195 · 2026-11-11 | 12 (12) | **4 RustSec advisories dated 2026-11-06**: RUSTSEC-2026-0447 (compressed bodies exhaust memory, fixed ≥4.18.2) and actix-http 0446 (chunked-trailer request smuggling), 0448 (unbounded decompression), 0455 (large-window Brotli) |
| poem | 3.1.12 (2025-07-28) | none | 6.3 M / 0.9 M | 151 | individuals (sunli829, ZhangHanDong) | MIT OR Apache-2.0 | 1.85 | 187 · 2026-11-06 | **0** | no crates.io release for 15+ months while repo still pushed; `poem-openapi` 5.1.16 same date |
| salvo | 1.1.2 (2026-11-10) | none | 13.4 M / 1.1 M | 107 | salvo-rs maintainers | Apache-2.0 | **1.95** | 24 · 2026-11-10 | 26 (26) | very fast release cadence; aggressive MSRV; no notable app in survey |
| loco-rs | 1.3.1 (2026-11-06) | none | 0.75 M / 0.16 M | 26 (GH dependents: 13 repos) | jondot, kaplanelad | Apache-2.0 | 1.94 | 14 · 2026-11-06 | 6 (6) | **1.0.0 on 2026-07-25**, intentionally breaking: Sea-ORM 2.0 + sqlx 0.9, MSRV floor raised; 1.3.1 fixes SQLite `PoolTimedOut` at boot |
| sqlx | 0.9.0 (2026-05-21; changelog says 2026-05-06) | none | 187.9 M / 57.2 M | 4,299 | abonander, mehcode | MIT OR Apache-2.0 | **1.94** | 781 · 2026-11-10 | **1** (1) | repo moved launchbadge → **transact-rs** (changelog: "not owned or maintained by LaunchBadge for a few years", "collective ownership of principal authors"); 0.9.0 breaking: `sqlx.toml`, MSRV 1.94, `Cargo.lock` untracked. Only 1 release in the last 12 months. RUSTSEC-2024-0363 (older) |
| diesel | 2.3.14 (2026-10-07) | none | 45.3 M / 12.1 M | 679 | diesel-rs core team | MIT OR Apache-2.0 | 1.86 | 174 · 2026-11-12 | 11 (11) | **2026 advisories**: RUSTSEC-2026-0111/0134/0135/0136/0137 (2026-04-24, fixed ≥2.3.8) and 0172 (2026-06-05, fixed ≥2.3.10): SQLite UTF-8/transmute/alignment/use-after-free, MySQL padding, and **command injection in `COPY FROM/TO` (0136, Postgres)** |
| diesel-async | 0.9.2 (2026-06-19) | none | 17.6 M / 6.4 M | n/d | weiznich (single owner) | MIT OR Apache-2.0 | 1.84 | n/d | 4 (4) | RUSTSEC-2026-0138 (MySQL padding, fixed ≥0.9.0); bus-factor 1 |
| sea-orm | 2.0.4 (2026-09-27) | 2.0.0-rc.43 (2026-07-15) | 29.4 M / 6.2 M | 580 | SeaQL (tyt2y3, billy1624) | MIT OR Apache-2.0 | **1.94** | 224 · 2026-11-10 | 31 (6) | **2.0.0 stable 2026-07-20** after 43 RCs; new entity format, SeaQuery 1.0, sqlx 0.9; major migration for 1.x users |
| apalis | 1.1.1 (2026-11-10) | 1.0.0-rc.12 (2026-10-09) | 1.5 M / 0.46 M | 32 | geofmureithi (single owner) | MIT OR Apache-2.0 | n/d | 1 · 2026-11-10 | 18 (4) | **1.0.0 on 2026-10-12** (breaking, see changelog), 1.1.0/1.1.1 on 2026-11-10; 0/35 survey apps |
| utoipa | 6.0.0 (2026-09-22) | none | 62.9 M / 22.4 M | 2,004 | juhaku (single user) | MIT OR Apache-2.0 | 1.88 | 258 · 2026-10-20 | 2 (2) | **6.0.0 breaking**: removes expression ignore in `ToSchema`/`IntoParams`, yaml feature swapped to `yaml_serde`, MSRV 1.88; adds OpenAPI 3.2. Apps still on 4.2/5.x (Quickwit 4.2.3, Tabby 5.3.1, many 5.5.0); crates.io, Restate, Rauthy, Materialize already on 6.0.0 |
| utoipa-axum | 0.3.0 (2026-09-22) | — | 10.8 M / 5.0 M | 82 | juhaku | MIT OR Apache-2.0 | 1.88 | (same repo) | 1 (1) | pre-1.0 |
| aide | 0.15.1 (2025-08-19) | 0.16.0-alpha.4 (2026-04-14) | 3.9 M / 1.4 M | 53 | jplatte, tamasfe, others | MIT OR Apache-2.0 | n/d | 47 · 2026-09-21 | 3 (**0**) | no stable release in 15 months; only Svix among surveyed apps |
| specta | 2.0.0-rc.28 (2026-11-05); last "stable" 1.0.5 (2023-07-17) | RC line since **2023-07-17** | 4.1 M / 2.1 M | 151 | oscartbeaumont | MIT | n/d | 6 · 2026-11-10 | 6 (**0**) | `tauri-specta` 2.0.0-rc.28 (2026-11-11, 1.9 M total); Tauri itself pins specta rc.20; Spacedrive rc.22 |
| ts-rs | 12.0.1 (2026-01-31) | none | 22.9 M / 10.5 M | 437 | Aleph-Alpha org (NyxCode) | MIT | 1.78 | 31 · 2026-11-09 | 2 (2) | steady; major numbers move often (12.x) |
| schemars | 1.2.3 (2026-10-12) | 1.0.0-rc.2 (2025-06-19) | 642.6 M / 246.3 M | 7,144 | GREsau (single user) | MIT | 1.74 | 124 · 2026-10-12 | 4 (4) | 1.0 line since mid-2025; locks still carry 0.8.22 / 0.9.0 / 1.x side by side (major-version skew via transitive deps) |
| garde | 0.23.0 (2026-05-23) | none | 6.2 M / 2.8 M | 112 | jprochazk (single user) | MIT OR Apache-2.0 | 1.87 | 33 · 2026-07-31 | 2 (2) | 0.x; 0/35 apps |
| validator | 0.21.0 (2026-07-27) | none | 76.8 M / 16.8 M | 754 | Keats (single user) | MIT | 1.88 | 67 · 2026-07-27 | 1 (1) | 0.x; Loco pins 0.20; 4/35 apps |
| reqwest | 0.13.5 (2026-09-08) | none | 904.1 M / 260.9 M | n/d | seanmonstar | MIT OR Apache-2.0 | 1.85 | 494 · 2026-11-11 | 11 (10) | **0.13.0 on 2025-12-30 breaking**: rustls default (aws-lc provider), `rustls-tls` renamed `rustls`, `query`/`form` now opt-in features, deprecated features removed |
| progenitor | 0.16.0 (2026-11-07) | 0.17.0-alpha.1 (2026-11-07) | 6.8 M / 2.1 M | 77 | Oxide (ahl) | **MPL-2.0** | 1.88 | 116 · 2026-11-09 | 7 (6) | generates clients from **OpenAPI 3.0.x** (README); primary target = Dropshot specs |
| tonic | 0.14.9 (2026-10-29) | — | 470.8 M / 112.7 M | 3,864 | hyperium team; repo now `grpc/grpc-rust` | MIT | 1.88 | 348 · 2026-11-11 | 7 (7) | repo moved to the grpc org; app locks carry 0.9 / 0.11 / 0.12 / 0.13 / 0.14 together |

Supporting crates (same sources):

| Crate | Latest (date) | Downloads total / recent | Notes |
|---|---|---|---|
| rmcp (MCP SDK) | 3.9.0 (2026-11-05); 3.0.0-beta.5 earlier | 48.3 M / 28.0 M | official `modelcontextprotocol/rust-sdk`, Apache-2.0, MSRV 1.88; 46 releases in 12 months (fast-moving); `schemars` is an optional dependency |
| pyo3 | 0.30.1 (2026-10-14) | 303.1 M / 74.5 M | MSRV 1.85; RUSTSEC-2026-0013 (abi3 type confusion, ≥0.28.2), 0176 + 0177 (OOB read in list/tuple iterators; missing `Sync` bound; both ≥0.29.0) |
| tokio | 1.54.1 (2026-10-21) | 1.18 B / 303 M | RUSTSEC-2026-0384 (race in `time::Interval` on 1.54.0, fixed 1.54.1), 0386 (`AsyncFd` I/O safety) |
| tokio-postgres | 0.7.18 (2026-06-12) | 87.0 M / 26.6 M | RUSTSEC-2026-0178 (panic on short `DataRow`, DoS, fixed 0.7.18) |
| figment | 0.10.19 (2024-05-17) | 47.8 M / 13.6 M | no release in 17+ months; used by Rivet, Svix, Restate |
| refinery | 0.10.0 (2026-10-02) | 13.0 M / 3.6 M | used by Rauthy; MSRV 1.92 |
| celery (Rust) | 0.5.5 (2023-09-25) | 0.28 M total | repo `rusty-celery/rusty-celery` last pushed 2024-06-17 — dormant |
| pgmq | 0.33.7 (2026-05-20) | 0.29 M total | Postgres queue extension, 5,394 stars, PostgreSQL licence; Rust client in repo (`pgmq-rs`) + Python client repo `pgmq/pgmq-py` |

MSRV note: sqlx, sea-orm, loco need **Rust ≥ 1.94** (released 2026-03-05) and salvo ≥ 1.95 → pin a recent stable in `rust-toolchain.toml` [INFERENCE: matters for CI images / Tauri build hosts].

---

## 7. The three specific questions

### (a) One Postgres schema, Rust service + Python service, gradual migration with Alembic-owned migrations

Documented cases found: **2 usable + 1 proof-of-concept**. Everything beyond that is tooling documentation, not a case → insufficient data for more.

1. **PostHog (Django + Rust in one repo).** `rust/README.md`: Rust subprojects live in `posthog/rust`; "Ensure that `bin/migrate` has run" (Django migrations) before Rust dev; "Migrations for *most* Rust workspace subprojects are managed by the sqlx tool"; `Dockerfile.sqlx-migrate` covers only **persons, behavioral cohorts, cyclotron** — i.e. the Rust side owns separate databases while Django remains the DDL owner of the main `posthog` database. Rust `feature-flags` queries Django-owned tables (code search for `posthog_featureflag` hits `rust/feature-flags/src/flags/feature_flag_list.rs`, `database/postgres_router.rs`, `flags/cache_builder.rs`; I did not read the query text). Strangler by endpoint: "`/flags` natively supported, and legacy `/decide` traffic is gradually being shifted to the Rust service". `rust/.sqlx/` is committed (sqlx offline query data). **Pattern: Python keeps DDL for shared tables; Rust gets its own DB/schema for tables it owns; Rust reads shared tables via sqlx with offline-checked queries.**
2. **PhyWare PhyCloud (Python → Rust, vendor doc).** Rust ships `sqlx migrate` files "equivalent to the historical Alembic head"; "schema is forward-compatible … no data re-keying"; `PHYCLOUD_AUTO_MIGRATE` runs `sqlx::migrate!()` and replaces the Alembic job; DB URL loses the `+asyncpg` suffix; rollout = drain → switch → verify. This is an **ownership hand-over at cutover, not long-lived coexistence** (small vendor project; [vendor]).
3. **Bakken & Baeck "Parviocula" (2022 blog, proof of concept).** axum serves Rust-native routes and forwards everything else to the existing FastAPI ASGI app through PyO3 (`parviocula` crate), so routes move piece by piece; no DB-sharing details; "only used for a proof of concept".

Mechanisms that make coexistence safe (docs I opened):
- sqlx: `Migrator::set_ignore_missing(bool)` ("applied migrations missing from the resolved migrations should be ignored") and `dangerous_set_table_name` (override the `_sqlx_migrations` table / schema); sqlx **0.9.0** adds `sqlx.toml` to "rename or relocate the `_sqlx_migrations` table (for multiple crates using the same database)" and multi-tenant/multi-schema examples (CHANGELOG 0.9.0).
- Alembic: `version_table` and `version_table_schema` options in `EnvironmentContext.configure()`, and the `include_object` hook to keep autogenerate away from tables it does not own (autogenerate docs).
- crates.io's own incremental path (sync diesel + `AsyncConnectionWrapper` beside diesel-async) shows the same "run both access layers in one process during the move" idea [INFERENCE for transfer to sqlx].

[INFERENCE] Safe rule for ezcross-ems: Alembic stays sole DDL owner for existing tables; Rust uses `sqlx::query!` with `.sqlx` offline data checked in CI against a DB built by `alembic upgrade head`; any Rust-only tables go in a separate Postgres schema/DB with its own `_sqlx_migrations` table; flip ownership of a table to Rust only at its cutover (PhyWare pattern).

### (b) Is a batteries-included framework (loco-rs) used by notable apps?

**No.** 0 of the 35 surveyed apps use loco-rs. The Loco README lists two adopters ("SpectralOps — various services", "Nativish — app backend"); GitHub's dependents page shows 13 repositories; crates.io shows 26 reverse-dependency crates (largest: `loco-openapi`, 46 k downloads). Notable apps assemble **axum + crates** (e.g. crates.io = axum + diesel-async + utoipa-axum + own worker; Windmill = axum + sqlx + own queue). Loco itself is axum 0.8 + sea-orm 2.0 + sqlx 0.9 + tower-http + validator 0.20 + tokio-cron-scheduler (demo lock) and is healthy (1.0 stable 2026-07-25, 6 releases in 12 months, 14 open issues) — it is a reasonable scaffold, but it would force sea-orm and its conventions on a team that keeps Alembic as DDL owner [INFERENCE].

### (c) Patterns for Rust orchestrating Python workers

| Pattern | Real example (evidence) | How it works | Fit for PyTorch / MILP / SHAP jobs [INFERENCE] |
|---|---|---|---|
| **Subprocess + JSON files/stdio** | **Windmill**: worker crate `windmill-worker` (code `python_executor.rs`) uses `Command`/`start_child_process` to run `uv` (`UV_PATH`) or Python, optionally inside `nsjail`; `create_args_and_out_file` writes `args.json` into a per-job dir; `handle_child` streams logs, handles cancel, kills the process (tree on Windows); jobs come from Postgres `v2_job_queue … FOR UPDATE SKIP LOCKED` | job row claimed → temp dir → wrapper script → child process → result file → row update | **Best fit.** Crash-isolated, no GIL issues, venv per worker image, cancel = kill process group. Cost: model/library start-up per job |
| **gRPC to long-lived Python server** | **Hugging Face TGI** (`docs/source/architecture.md`): Rust "router" (web server) prepares gRPC calls to a Python "model server"; Rust "launcher" starts one or several model-server shards and launches the router; router and model server "can be two different machines" | persistent Python process keeps the model warm | Good for **forecast inference** where model load is expensive; overkill for one-shot MILP/SHAP |
| **Shared Postgres queue** | PostHog `cyclotron` (Rust Postgres-backed queue with Node bindings); crates.io `crates_io_worker`; `pgmq` (Postgres extension with Rust client in-repo and Python client `pgmq/pgmq-py`, pushed 2026-11-02) | both languages enqueue/claim rows | Good if Python workers should *pull* jobs themselves (replacing Celery) — pick pgmq or a hand-rolled `SKIP LOCKED` table |
| **PyO3 embedding (Python inside Rust)** | **InfluxDB 3** processing engine (`README_processing_engine.md`): "embedded Python VM"; built with PyO3, links `libpython`; official builds bundle `python-build-standalone` and have an open issue for minor-version upgrade verification (#26045) | in-process Python plugins | Poor for heavy native stacks (torch/HiGHS/Gurobi/SHAP): packaging, GIL, crash coupling, 2026 PyO3 advisories |
| **PyO3 the other way (Rust module in Python)** | PostHog `hogql_parser_rs`, Qdrant `qdrant-edge-py`, Databend `bendpy`, Rerun `rerun_py` | Rust hot path called from Python | Useful during the migration for moving validators/parsers without changing the FastAPI surface |
| **Rust enqueues Celery tasks** | `celery` crate 0.5.5 (2023-09), repo last pushed 2024-06 | speaks Celery protocol | **Avoid** (dormant) |

---

## 8. Gaps

- Per-app cells marked `n/d` (jobs, auth, TS generation, migration tool for Zed/GitButler/Quickwit/Windmill/Tabby/Convex, config for Lemmy/Stalwart) were not traced into source; the survey is lock + tree + selected files, not a code audit.
- Lock counts include optional/dev/test dependencies and the default-branch HEAD only; versions can reflect transitive copies.
- Reasons for OpenObserve's actix→axum and crates.io's conduit→axum moves not stated in the PR bodies I read; no diesel↔sqlx migration found.
- Not checked: Garage (hosted on Forgejo), Deno Deploy pieces, Kittycad/Zoo API, Pingora downstream users; ParadeDB and Lance/LanceDB excluded as non-servers; AppFlowy-Cloud, Shuttle, TensorZero archived (so excluded from "actively maintained"; reasons for archiving not verified).
- Not researched here: shared `validate()` via WASM in the SPA; schema-driven form libraries on the React side; approvals UX for MCP agents; hourly dataset storage (Parquet/Arrow vs Postgres) — owned by other peers.
- The IoE partner's OpenAPI version (3.0 vs 3.1) is unknown; it decides whether progenitor is usable.
- Download/recent-download numbers are crates.io counters on 2026-11-12; reverse-dependency counts include non-notable crates.
- Whether sqlx's org move to `transact-rs` affects release cadence (1 release in 12 months) is not established.
- Time-boxed: no benchmarks, no build tests.

---

## 9. Sources (opened this session)

Repos / manifests (Cargo.lock at default branch, raw.githubusercontent.com): spacedriveapp/spacedrive, gitbutlerapp/gitbutler, zed-industries/zed, LemmyNet/lemmy, meilisearch/meilisearch, qdrant/qdrant, influxdata/influxdb, GreptimeTeam/greptimedb, risingwavelabs/risingwave, databendlabs/databend, surrealdb/surrealdb, neondatabase/neon, vectordotdev/vector, atuinsh/atuin, dani-garcia/vaultwarden, rust-lang/crates.io, windmill-labs/windmill (`backend/Cargo.lock`), rerun-io/rerun, rivet-gg/rivet, svix/svix-webhooks (`server/Cargo.lock`), get-convex/convex-backend, TabbyML/tabby, openobserve/openobserve, quickwit-oss/quickwit (`quickwit/Cargo.lock`), kanidm/kanidm, sebadob/rauthy, getsentry/relay, restatedev/restate, MaterializeInc/materialize, stalwartlabs/stalwart, rustfs/rustfs, PostHog/posthog (`rust/Cargo.lock`, `rust/Cargo.toml`), hoppscotch/hoppscotch (`packages/hoppscotch-agent/src-tauri/Cargo.lock`), supabase/edge-runtime, oxidecomputer/omicron, loco-rs/loco (`examples/demo/Cargo.lock`, `Cargo.toml`), tauri-apps/tauri, lance-format/lance, lancedb/lancedb. Metadata via `gh api repos/<owner>/<repo>` and `/releases/latest`.

Key files / pages:
- PostHog Rust workspace README: https://raw.githubusercontent.com/PostHog/posthog/master/rust/README.md ; https://raw.githubusercontent.com/PostHog/posthog/master/rust/Dockerfile.sqlx-migrate ; code search `posthog_featureflag` in `rust/feature-flags`
- PhyWare migration guide: https://docs.phyware.io/phycloud/migration
- Bakken & Baeck (Parviocula): https://bakkenbaeck.com/tech/converting-a-project-from-python-to-rust-piece-by-piece
- sqlx CHANGELOG 0.9.0: https://raw.githubusercontent.com/transact-rs/sqlx/main/CHANGELOG.md ; Migrator docs: https://docs.rs/sqlx/latest/sqlx/migrate/struct.Migrator.html
- Alembic: https://alembic.sqlalchemy.org/en/latest/api/runtime.html ; https://alembic.sqlalchemy.org/en/latest/autogenerate.html
- Windmill: `backend/windmill-worker/src/python_executor.rs`, `handle_child.rs`, `common.rs`, `backend/windmill-common/src/worker.rs` (SKIP LOCKED) on raw.githubusercontent.com/windmill-labs/windmill/main
- crates.io worker README: https://raw.githubusercontent.com/rust-lang/crates.io/main/crates/crates_io_worker/README.md ; PRs #8182, #9161 (https://github.com/rust-lang/crates.io/pull/8182, /9161)
- Kanidm tide→axum: https://github.com/kanidm/kanidm/issues/1787 ; Vector warp→axum: https://github.com/vectordotdev/vector/issues/13579 ; OpenObserve: https://github.com/openobserve/openobserve/pull/9912
- InfluxDB 3 embedded Python: https://raw.githubusercontent.com/influxdata/influxdb/main/README_processing_engine.md
- Hugging Face TGI architecture: https://raw.githubusercontent.com/huggingface/text-generation-inference/main/docs/source/architecture.md
- Loco: https://raw.githubusercontent.com/loco-rs/loco/master/README.md ; https://github.com/loco-rs/loco/network/dependents ; release v1.0.0 notes (GitHub releases API)
- RustSec advisory DB: https://github.com/rustsec/advisory-db/tree/main/crates (actix-web, actix-http, diesel, diesel-async, tokio, tokio-postgres, pyo3)
- Release notes: axum 0.8.0/0.8.9, utoipa 6.0.0, reqwest 0.13.0, sea-orm 2.0.0, apalis 1.0.0, tonic 0.14.9 (GitHub releases API)
- crates.io API (`/api/v1/crates/<name>`, `/owners`, `/reverse_dependencies`, `/<ver>/dependencies`) for every crate in §6
- progenitor README: https://github.com/oxidecomputer/progenitor ; pgmq: https://github.com/pgmq/pgmq, https://github.com/pgmq/pgmq-py ; rusty-celery: https://github.com/rusty-celery/rusty-celery
