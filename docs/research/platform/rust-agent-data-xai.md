# B2 — Rust agent, dataset/time-series stack, explainable AI

Research date: 2026-11-12. Read-only. Nothing was built or installed.
Method: GitHub API (repo metadata, `Cargo.toml`, `Cargo.lock` at `main` HEAD today), crates.io API (`/crates/<name>`, `/reverse_dependencies`), vendor docs. Lock files are authoritative for "which crate an app really depends on". Tags: `[vendor]` = the project's own claim, `[INFERENCE]` = my reasoning, "insufficient data" = I looked and found nothing.

---

## 0. Answer first

| Part | Pick | Runner-up | Why the pick wins |
|---|---|---|---|
| **A. AI agent** | **Own agent loop in `ezc-agent`** on a thin layer: `reqwest` + `eventsource-stream` (SSE), `rmcp` (MCP), `schemars` 1.x (tool JSON Schema). Add `genai` only if you want one client for Anthropic + OpenAI + Ollama. | `rig-core` + `rig-agent` (full framework) | Codex, Goose, Zed and Jan each ship their own provider/agent code (verified from workspace crates / directory layout). 0 of 15 lock files contain `rig-core`, `swiftide`, `langchain-rust`, `kalosm`, `llm`, `llm-chain` or `mistralrs`. Only Jan (`genai`, exact-pinned to a beta) and grok-build (`async-openai`) use a third-party LLM client. `rmcp` is the one shared dependency (8 of 15 locks). |
| **B. Datasets / time series** | **Parquet files (`parquet` + `arrow` 60.x, `object_store`) as the dataset store + the existing PostgreSQL (sqlx 0.9) as the catalog/version manifest.** Add `datafusion` only when you need SQL over the files. Python workers read the same Parquet with pyarrow / polars / DuckDB. | TimescaleDB hypertables in the existing Postgres | Open format, no extra server, every Python tool reads it, scale (tens of GB) is easy. Timescale's compression and continuous aggregates live in its `tsl/` directory, under the non-OSI Timescale License. |
| **C. Explainable AI** | **Compute in Python (`shap`, `captum`, `dice-ml`). Rust only stores and serves the results** (Parquet + small JSON summary in Postgres, plus MLflow artefacts). | Rust-native TreeSHAP through LightGBM `predict_contrib` (`lightgbm3`) | No maintained Rust crate does SHAP / LIME / permutation importance / counterfactuals at production quality. The only candidates are 0.1.0 crates with 0 stars and <1k downloads. |

Hard numbers behind the picks are in the sections below.

---

## Part A — AI agent in Rust

### A1. What the serious Rust agent apps actually depend on (from `Cargo.lock` / manifests)

Stars/licence from GitHub API on 2026-11-12. "Own" = no third-party LLM-client or agent framework in the lock; the crate list is the app's own workspace crates.

| App (stars, licence) | LLM client | MCP | ACP | Tool JSON Schema | Streaming | Approvals / sandbox | Framework dep? |
|---|---|---|---|---|---|---|---|
| **openai/codex** (135,024; Apache-2.0) | Own crates `codex-api`, `codex-client`, `codex-http-client` (workspace `reqwest 0.12`) | `rmcp =3.5.1`, pinned to a git rev, default-features off | none in lock | `schemars 0.8.22` (workspace) plus 0.9/1.2 transitively; `ts-rs 11` for TS bindings | `eventsource-stream 0.2.3` (SSE), `tokio-tungstenite 0.28` (WebSocket, openai fork patched) | `AskForApproval {UnlessTrusted, OnRequest, Granular, Never}`, `SandboxPolicy {DangerFullAccess, ReadOnly, WorkspaceWrite}`; OS sandbox: `landlock 0.4.4` + `seccompiler 0.5.0` + bubblewrap (Linux), Seatbelt `.sbpl` (macOS), `windows-sandbox-rs`; command rules in Starlark (`starlark 0.14.2`, crate `execpolicy`) | none |
| **aaif-goose/goose** (56,498; Apache-2.0; v1.59.0) | Own `goose-providers` (`anthropic.rs`, `openai.rs`, `ollama.rs`, `google.rs`, `openrouter.rs`, Bedrock via AWS SDK); `reqwest 0.13.2`; local: `llama-cpp-2 =0.1.146`, `candle 0.11` | `rmcp 3.4.1` | `agent-client-protocol 2.2.0` | `schemars 1.x` + `jsonschema 0.56` | no SSE crate in lock (own parsing) [INFERENCE] | Permission module (`permission_inspector`, `permission_judge`, `permission_store`) + `tool_approval` state machine; no landlock/seccomp crate in lock | none |
| **zed-industries/zed** (94,804; mixed GPL/AGPL/Apache, GitHub says NOASSERTION) | Own crates `anthropic`, `open_ai`, `ollama`, `google_ai`, `bedrock`, `mistral`, `deepseek`, `lmstudio`, `open_router`, `x_ai`…; zed fork of `reqwest` | **Own `context_server` crate; no `rmcp` in lock** | `agent-client-protocol =5.2.0` | `schemars 1.0.4`; `trait AgentTool { type Input: JsonSchema }` and `schemars::schema_for!(Self::Input)` in `agent/src/thread.rs`; `jsonschema 0.51` | own HTTP client | `tool_permissions.rs`: hard-coded deny regexes that settings cannot override + user rules; own `sandbox` crate (GPL-3.0-or-later): Seatbelt (macOS), bubblewrap (Linux), WSL | none |
| **warpdotdev/warp** (65,995; AGPL-3.0) | not inspected (insufficient data) | `rmcp 3.5.0` | none | `schemars 0.9/1.0.4`, `jsonschema 0.45.1` | `eventsource-stream 0.2.3` | insufficient data | none |
| **janhq/jan** (45,687; GitHub NOASSERTION; v0.8.8; Tauri) | **`genai =0.7.0-beta.19`** (exact pin, native-tls / rustls features per target) plus raw `reqwest` for OpenAI-style calls; llama.cpp via own Tauri plugin | `rmcp 3.2.0` (`transport-streamable-http-client-reqwest`) | `agent-client-protocol 2.2.0` (optional `cli` feature) | `schemars 1`; own `normalize_openai_tool_parameters_schema` | `eventsource-stream 0.2.3` | insufficient data | thin client only; **own agent loop** in `src-tauri/src/core/agent/` (`loop.rs`, `compaction.rs`, sub-agents as TOML) |
| **TabbyML/tabby** (33,935; GitHub NOASSERTION; last push 2026-06-30) | `ollama-rs 0.1.9`, own HTTP bindings | none in lock | none | `schemars 0.9/1.0.4` | `reqwest-eventsource 0.6.0` | n/a (completion/chat server) | none |
| **codewhale-hq/Codewhale** (41,178; MIT) | not inspected | `rmcp 3.9.0` | `agent-client-protocol 5.2.0` | `schemars 1.2.2`, `jsonschema 0.57` | n/a | `keyring` | none |
| **xai-org/grok-build** (27,756; Apache-2.0) | **`async-openai 0.33.1`** | `rmcp 3.4.0` | `agent-client-protocol 0.10.4` | `schemars 0.8.22/1.0.4`, `jsonschema 0.30`, `ts-rs 12` | `eventsource-stream`, `reqwest-eventsource` | `landlock 0.4.4` | none |
| **BloopAI/vibe-kanban** (28,669; Apache-2.0) | not inspected | `rmcp 0.15.0` and `1.3.0` (two versions in one lock) | ACP 0.8.0 and 3.4.0 | `schemars 0.8.22/0.9/1.2.1`, `ts-rs` | `eventsource-stream` | `landlock`, `seccompiler`, `starlark` (same trio as Codex) [INFERENCE: re-uses Codex crates] | none |
| **zeroclaw-labs/zeroclaw** (33,339; Apache-2.0) | no client/framework crate in lock | none | none | `schemars`, `jsonschema 0.48.5` | n/a | `landlock 0.4.7`, `wasmtime 48.0.8` | none |
| **RightNow-AI/openfang** (18,253; Apache-2.0) | no client/framework crate in lock | `rmcp 1.3.0` | none | `schemars` | n/a | `wasmtime 43.0.2` | none |
| **1jehuang/jcode** (21,719; MIT) | none | none | none | `jsonschema 0.49.3` (no `schemars`) | n/a | none | none |
| **sigoden/aichat** (10,567; Apache-2.0) | own provider code | none | none | none | `reqwest-eventsource 0.6.0` + `eventsource-stream` | none | none |

Not usable as evidence: `ultraworkers/claw-code` (194,788 stars) has a 333-package lock with no LLM/MCP/schema crate; its description says it is an agent-managed "museum exhibit". `tinyhumansai/openhuman` (42,669; GPL-3.0) has `schemars 1.2.3`, `jsonschema 0.58.6`, `landlock 0.4.7`, no `rmcp`, no framework.

Sources for the whole table: lock files fetched from each repo's `main` (list in Sources), `codex-rs/Cargo.toml`, `goose/Cargo.toml` + `crates/goose/Cargo.toml`, `zed/Cargo.toml`, `janhq/jan/src-tauri/Cargo.toml` (line 306: `genai = { version = "=0.7.0-beta.19", ... }`).

### A2. Do serious Rust agent apps use a framework?

**No.** Evidence:

1. Across 15 lock files, `rig-core`, `swiftide`, `langchain-rust`, `kalosm`, `llm`, `llm-chain`, `mistralrs` appear **0** times. `genai` appears **1** time (Jan). `async-openai` appears **1** time (grok-build).
2. Every large app ships its own provider crates and its own loop: Codex (`codex-api`, `core`), Goose (`goose-providers`, `goose-agent`), Zed (`anthropic`, `open_ai`, `ollama`, `agent`, `language_models`), Jan (`core/agent/loop.rs` on top of `genai`).
3. What *is* shared: `rmcp` (Codex, Goose, Jan, Warp, Codewhale, grok-build, vibe-kanban, openfang), `schemars`, `jsonschema`, `agent-client-protocol` (Zed, Goose, Jan, Codewhale, grok-build, vibe-kanban), `eventsource-stream` / `reqwest-eventsource` (Codex, Warp, Jan, Tabby, grok-build, aichat, vibe-kanban).
4. Rig itself is moving the other way: its README (0.46.0) now ships its own coding agent CLI (`rig`) built on `rig-agent`, `rig-tools`, `rig-mcp-client`, `rig-acp` [vendor].

### A3. Framework / crate comparison

Downloads = all-time / last ~90 days (crates.io `downloads` / `recent_downloads`). "Rev-deps" = crates.io reverse dependency count. "Breaking bumps" = new 0.x minor or new major first published between 2025-11-12 and 2026-11-12, counted by me from the crates.io version list (non-yanked, non-pre-release).

| Crate | Latest (date) | Stars | Maintainer | Licence | Downloads | Rev-deps | Breaking bumps /12 mo | Providers | Streaming + tools | MCP | Surveyed apps using it |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **rig-core** | 0.46.0 (2026-10-31) | 9,123 | 0xPlaygrounds | MIT | 4.32 M / 2.14 M | 238 | **21** (0.26→0.46); README: "pre-1.0, releases contain breaking changes" [vendor] | `providers/`: anthropic, openai, ollama, gemini, azure, groq, mistral, deepseek, llamacpp, openrouter, xai… + Bedrock, Vertex, Candle crates | yes: "agents with tools, multi-turn streaming and typed hooks" [vendor] | yes, via `rig-mcp-client` / `rig-rmcp` (depend on `rmcp`) | none |
| **rmcp** | 3.9.0 (2026-11-05) | 4,110 | `modelcontextprotocol` org (official) | Apache-2.0 | 48.3 M / 28.0 M | 2,489 | **12** (0.9→3.0, three majors) | n/a (not an LLM client) | n/a | implements MCP spec `2026-07-28`, compatible with `2025-11-25`; `#[tool]` macros with `schemars`; client + server; streamable HTTP, stdio, OAuth, tasks [vendor] | 8 of 15 |
| **genai** | 0.7.4 (2026-11-11) | 940 | jeremychone (individual) | MIT OR Apache-2.0 | 0.60 M / 0.29 M | 85 | 3 (0.5→0.7); 156 releases | native adapters: openai, openai_resp, anthropic, gemini, ollama, groq, bedrock, vertex, github_copilot… | yes; scope is "text chat, vision, function calling" [vendor] | no (not in scope) | Jan (`=0.7.0-beta.19`) |
| **async-openai** | 0.43.0 (2026-11-01) | 2,033 | 64bit (individual) | MIT | 10.65 M / 3.43 M | 287 | 13 (0.31→0.43) | OpenAI APIs; others only as OpenAI-compatible (`byot`) | SSE streaming, Responses API, Realtime, tools via typed requests | no | grok-build (0.33.1) |
| **swiftide** | 0.34.0 (2026-11-06) | 805 | bosun-ai | MIT | 86 k / 2.5 k | 4 | 2 | OpenAI, Azure OpenAI, Anthropic, Gemini, OpenRouter, Bedrock, Groq, Ollama, Dashscope [vendor README table] | yes; agent loop with hooks, human-approval pause/resume | yes (tools "from MCP servers") | none |
| **langchain-rust** | 8.0.0 (2026-11-03) | 1,362 | Abraxas-365 | MIT | 163 k / 11 k | 5 | 4 majors (5→8) | OpenAI, Azure OpenAI, Ollama, Anthropic Claude | yes; agents, ReAct | no mention in README | none |
| **llm** (graniet) | 1.3.8 (2026-04-19) | 366 | graniet | MIT | 134 k / 21 k | 35 | n/a (steady 1.x) | OpenAI, Anthropic, Ollama, DeepSeek, xAI, Groq, Google, Mistral… | yes (function calling) | no mention in README | none. Note: crate name previously belonged to the archived `rustformers/llm` [vendor] |
| **llm-chain** | 0.13.0 (2023-11-15) | 1,602 | sobelio | MIT | 102 k / 7.9 k | n/a | repo last push 2024-10-31 | OpenAI, LLaMA | little | no | none. **Stale.** |
| **kalosm** | 0.4.0 (2025-02-09) | 2,237 | floneum | MIT/Apache-2.0 | 26 k / 2.3 k | 10 | no release in 21 months | local models (Llama, Phi…) | local streaming | no | none |
| **agent-client-protocol** | 5.2.0 (2026-11-10) | 245 | `agentclientprotocol` org (Zed-originated) | Apache-2.0 | 6.19 M / 2.49 M | 153 | **12** (0.8→5.0) | n/a (editor↔agent protocol) | n/a | has `agent-client-protocol-rmcp` bridge | Zed (`=5.2.0`), Codewhale, Goose, Jan, grok-build, vibe-kanban |
| **mistralrs** (mistral.rs) | 0.8.1 (2026-04-02; crate created 2026-01-27) | 7,832 | EricLBuehler | MIT | 246 k / 94 k | 23 | 2 (0.7, 0.8) | local only; serves OpenAI-compatible and Anthropic-compatible `/v1/messages` endpoints [vendor] | yes (server) | built-in agentic runtime (shell, web search, Python exec) [vendor] | none |
| **candle-core** | 0.11.1 (2026-10-31) | 21,309 | Hugging Face | MIT OR Apache-2.0 | 11.7 M / 4.7 M | n/a | — | local inference framework | — | — | Goose (0.11, optional `local-inference`), Warp (0.9.2) |
| **schemars** | 1.2.3 (2026-10-12) | 1,431 | GREsau | MIT | 642.6 M / 246.3 M | 7,144 | 0 | — | — | JSON Schema 2020-12 generation used by `rmcp` | Codex, Goose, Zed, Jan, Warp, Codewhale, grok-build… (8+ of 15) |
| `eventsource-stream` | 0.2.3 (2022-02-17) | — | jpopesculian | MIT OR Apache-2.0 | 34.6 M / 16.4 M | n/a | stale but ubiquitous | — | SSE decoder | — | Codex, Warp, Jan, Tabby, grok-build, aichat, vibe-kanban |
| `reqwest-eventsource` | 0.6.0 (2024-03-29) | — | jpopesculian | MIT OR Apache-2.0 | 12.7 M / 2.5 M | n/a | stale | — | SSE over reqwest | — | Tabby, grok-build, aichat |
| `ollama-rs` | 0.3.6 (2026-07-24) | 1,062 | pepperoni21 | crates.io says "non-standard" (GitHub: MIT) | 581 k / 121 k | n/a | — | Ollama only | yes | no | Tabby (0.1.9, old) |
| Anthropic-specific SDKs | `misanthropy 0.0.8` (2025-06-08), `anthropic-sdk-rust 0.1.1` (2025-06-11) | — | individuals | MIT | 12.9 k / 15.2 k total | — | — | Anthropic only | — | — | none. **I found no official Anthropic Rust SDK on crates.io; insufficient data on any other.** |

Not an LLM client, but the common prerequisite: `rmcp 3.x` changes major roughly every 1–2 months (12 breaking bumps in 12 months), so pin it (Codex pins an exact git rev; Jan and Goose use `3.x` ranges).

### A4. JSON Schema for tools, approvals, sandboxing — what the apps do

- **Tool schemas**: `schemars` derive on the argument struct is the norm. Zed: `AgentTool { type Input: Deserialize + Serialize + JsonSchema }` and `schemars::schema_for!(Self::Input)`. `rmcp`'s `#[tool]` macro does the same with a `Parameters<T>` wrapper. Codex uses `schemars` + `ts-rs` to emit both JSON Schema and TypeScript types for the app-server protocol. Several apps validate model-supplied arguments with `jsonschema` (Goose 0.56, Zed 0.51, Warp 0.45, Codewhale 0.57). Jan adds a provider-specific normaliser (`normalize_openai_tool_parameters_schema`) because OpenAI-style APIs reject some schemars output [INFERENCE from the function name and its use in `upstream.rs`].
- **Approvals**: an explicit policy enum plus a rules layer. Codex: `AskForApproval` + Starlark exec-policy rules. Zed: permissions per tool with built-in deny rules that settings cannot override. Goose: inspector + judge + persisted store of allow decisions.
- **Sandboxing**: only coding agents that run shell commands sandbox at OS level. Codex = Landlock + seccomp + bwrap (Linux), Seatbelt (macOS), Windows sandbox crates. Zed = Seatbelt + bubblewrap + WSL; its README states the default profile is "not secure against attacks" in all cases and lists a proc-macro escape [vendor]. Goose has no OS-sandbox crate in its lock (approval-only). WASM sandboxes (`wasmtime`) appear in zeroclaw and openfang.

### A5. Recommendation for `ezc-agent` [INFERENCE, built on the evidence above]

1. **Loop**: write it yourself (turn loop, tool dispatch, approval gate, cancel). Codex, Goose, Zed, Jan all did; it is the part that carries your product behaviour (SiteModel validate, approvals).
2. **Client**: `reqwest` + `eventsource-stream` per provider *or* `genai` for Anthropic + OpenAI + Ollama in one API. If `genai`: exact-pin the version like Jan does; it is 3 breaking bumps a year, single maintainer.
3. **MCP**: `rmcp` (official, 28 M recent downloads); pin the major and plan an upgrade every quarter.
4. **Tool schemas**: `schemars` 1.x derive on the same Rust types that implement `SiteModel` operations; validate model arguments with `jsonschema`.
5. **Approvals**: an enum like Codex's `AskForApproval` stored per session; side-effect tools default to ask. OS sandboxing is only needed if `ezc-agent` can run shell or arbitrary code; the Python workers are separate processes with a narrow job API, so a process boundary plus an allow-listed job list is the cheaper control.
6. **Runner-up `rig`**: pick it only if you want the framework to own the loop. Cost: 21 breaking minors a year, and no surveyed top app uses it.

---

## Part B — Datasets and hourly time series in Rust

Workload: 8,760 steps/year × N series × multi-year, tens of GB at most. [INFERENCE sizing] 10,000 series × 5 years × 8,760 = 438 M points; as raw `f64` that is 3.5 GB, as a narrow Postgres row (ts + series_id + value + ~23 B row header ≈ 50 B) ≈ 21 GB uncompressed. Columnar Parquet is typically several times smaller than that for smooth series (not measured here).

### B1. Crate / engine comparison

| Option | Latest (date) | Licence | Stars | Downloads all/90 d | Rev-deps | Breaking bumps /12 mo | Maturity signal | Production users (manifest evidence) | Python interop |
|---|---|---|---|---|---|---|---|---|---|
| **arrow** + **parquet** (arrow-rs) | 60.1.0 (2026-10-28) | Apache-2.0 | 3,668 | arrow 98.9 M / 27.8 M; parquet 93.8 M / 24.6 M | 1,363 / 938 | 3 majors (58→60) | Reference Rust implementation | InfluxDB 3 (57.3.1), GreptimeDB (59.2.0), OpenObserve (59.3.0), RisingWave (58.4.0), Spice.ai (59.3.2), LanceDB (59.3.2) | `arrow-pyarrow` 60.1.0 (C Data Interface, pyo3); `arrow-flight` 60.1.0; Parquet read by pyarrow, polars, DuckDB, pandas |
| **object_store** | 0.14.2 (2026-09-15) | MIT/Apache-2.0 | 337 | 109.4 M / 30.4 M | 686 | 2 | Apache arrow-rs sub-project | InfluxDB 3 (0.12.5), GreptimeDB, OpenObserve, RisingWave, Spice.ai, LanceDB, Polars (0.14.2), nushell, openhuman | local FS / S3 / GCS / Azure behind one API |
| **datafusion** | 55.2.0 (2026-10-07) | Apache-2.0 | 9,600 | 32.4 M / 7.9 M | 466 | 5 majors (51→55) | Apache project; "stable API, but we also improve it… deprecate before removing" [vendor] | InfluxDB 3 (52.5.0), GreptimeDB (55.1.0), OpenObserve (55.1.0), RisingWave (53/54), Spice.ai (55.2.0), LanceDB (55.2.0) | `datafusion-python` bindings (SQL + DataFrame) |
| **polars** (Rust) | 0.55.2 (2026-08-06) | MIT | 40,334 | 17.5 M / 3.8 M | 640 | 3 minors (0.53→0.55) | Python API is the primary product; Rust crate is `0.x` | nushell `nu_plugin_polars` (0.55.2); Polars repo itself | Same engine as Python Polars; `pyo3-polars 0.28.0` for plugins; Arrow zero-copy [vendor] |
| **duckdb** (duckdb-rs) | 1.20000.1 (2026-10-28) | MIT | 988 | 6.0 M / 2.6 M | 290 | version scheme `1.<DuckDB>.<patch>`; DuckDB core v2.0.0 released 2026-10-21 [INFERENCE: crate tracks it] | Thin wrapper over embedded DuckDB; `bundled` feature compiles DuckDB (long build) | Dependents I saw: `datafusion_iceberg`, `prqlc`. **No large app lock I checked uses it: insufficient data on big production users** | DuckDB Python reads the same Parquet; `vtab-arrow` and `parquet` features; Arrow in/out |
| **lance** / **lancedb** | lance 14.0.2, lancedb 0.41.0 (both 2026-10-29) | Apache-2.0 | 7,284 / 11,886 | lance 5.0 M / 2.7 M; lancedb 2.3 M / 1.4 M | 39 / 100 | **13** majors (lance 1→14), 12 (lancedb) | Format versioning is separate from SDK versioning; "write with a stable `data_storage_version`" [vendor] | RisingWave (lance 6.0.0, lancedb 0.29.0); Rig has a `rig-lancedb` integration | `pylance`; built-in versioning, time travel, tags, branches [vendor]; ML training IO focus (random access) [vendor] |
| **deltalake** (delta-rs) | 1.1.2 (2026-10-17) | Apache-2.0 | 3,362 | 3.8 M / 1.0 M | 32 | 4 (0.30→1.0) | 1.0 reached in 2026 | RisingWave (0.32.0) | Python `deltalake` package built from the same repo [vendor]; versioned tables with time travel |
| **iceberg** (iceberg-rust) | 0.11.0 (2026-11-03) | Apache-2.0 | 1,445 | 4.8 M / 3.1 M | 52 | 4 (0.8→0.11) | `0.x`; catalog crates for REST, Glue, HMS, S3 Tables, SQL | RisingWave (0.10.0), Spice.ai (0.11.0) | Python via PyIceberg (separate project); heavyweight catalog concept for this scale |
| **sqlx** → PostgreSQL / **TimescaleDB** | sqlx 0.9.0 (2026-05-21); TimescaleDB 2.32.0 (2026-11-12) | sqlx MIT OR Apache-2.0 (GitHub: Apache-2.0); TimescaleDB: **Apache-2.0 outside `tsl/`, Timescale License inside `tsl/`** (repo `LICENSE`) | sqlx 17,662; timescaledb 23,850 | sqlx 187.9 M / 57.2 M | — | sqlx 1 (0.9.0) | Both widely used. Compression (`tsl/src/compression`) and continuous aggregates (`tsl/src/continuous_aggs`) are in the TSL directory | sqlx: Codex (`=0.9.0`), Goose (0.9.0), GreptimeDB, InfluxDB 3, OpenObserve, RisingWave | Python: psycopg/asyncpg; rows go over the wire, no shared file |

Not a Rust crate but relevant: **Arrow IPC** (`arrow-ipc`, same repo and version as `arrow`) is the zero-decode exchange format; **Arrow Flight** (`arrow-flight` 60.1.0, 14.0 M downloads) streams record batches between a Rust service and Python without re-serialising.

### B2. Python-worker interop (PyTorch workers reading the same data)

- **Parquet**: read natively by pyarrow, polars, DuckDB and pandas from a path or object-store URL. Zero *file* copies; the decode into memory still happens in each reader [INFERENCE, standard Parquet behaviour].
- **Arrow IPC file** (memory-mappable) is the choice when a worker must read a hot slice with no decode [INFERENCE]. Use it for scratch hand-off, Parquet for the durable store.
- **In-process bridge** (if a worker is a pyo3 module): `arrow-pyarrow` (C Data Interface) moves a `RecordBatch` to pyarrow without copying; `pyo3-polars` does the same for Polars.
- **Lance** gives zero-copy versioning and a dataset reader that Python (`pylance`) can open directly, but 13 majors in 12 months is the highest churn of the options.

### B3. Dataset versioning and metadata

| Approach | What you store | Cost |
|---|---|---|
| **Recommended**: Parquet files + Postgres catalog [INFERENCE design] | Content hash, schema, row count, time range, source, unit, series ids, parent dataset, `uri` (local/S3 via `object_store`) | Smallest dependency set; version = immutable file path + hash row |
| Delta Lake (`deltalake`) | Transaction log beside the data, time travel | Extra log format; two readers (Rust + Python) must stay compatible |
| Lance | Built-in versions/tags/branches | Highest SDK churn; one more engine |
| Iceberg | Catalog + manifests | Needs a catalog service; overkill for tens of GB |
| lakeFS | Git-like branches over object storage | Licence is **Business Source License 1.1** (`LICENSE`: Licensed Work lakeFS 1.87.0, additional use grant limited to unmodified production use) |

### B4. Experiment / dataset tracking tools with Rust-friendly access

| Tool | Version (date) | Access from Rust | Notes |
|---|---|---|---|
| **MLflow** (Apache-2.0, 28,784★) | v3.18.0 (2026-11-04) | **REST `/api/2.0/mlflow/...`**: experiments, runs (`create`, `update`, `search`), `log-metric`, `log-param`, `log-batch`, `log-inputs`, model registry, artifacts, presigned upload/download URLs [vendor docs] | Crate `trs-mlflow 0.8.0` (2026-09-15, 27.9 k downloads, GitLab repo, async REST 2.0 client). `mlflow_rs 0.1.11` last updated 2024-06-26. Since the repo already runs MLflow: call its REST from Rust or use `reqwest` against the documented endpoints; no need for a heavy crate. |
| **DVC** (Apache-2.0, 15,972★, repo now `treeverse/dvc`) | — | crates.io search for "dvc" returned no DVC client (only unrelated RDP "DVC" crates) | **Insufficient data on any Rust client or server REST API**; CLI-oriented. |
| **lakeFS** (BSL 1.1, 5,585★) | v1.88.0 (2026-10-01) | `lakefs-rs 1.1.7` (2023-07-25, dormant); `deltalake-lakefs 1.0.0` (2026-09-21); `opendal-service-lakefs` | See licence row above. |
| **Hugging Face datasets / Hub** | `hf-hub 1.0.0` (2026-07-10), 24.3 M downloads, Apache-2.0, repo `huggingface/hf-hub` (344★) | Rust client for the Hub API | Good for pulling public datasets; not an experiment tracker. |
| W&B | `wandb 0.18.7-alpha.1` (2024-10-29) | Alpha Rust SDK, 1.7 k downloads | Stale. |

### B5. Recommendation for `ezcross-ems` [INFERENCE]

1. Dataset payloads: **Parquet** written with `parquet`/`arrow`, one file (or partition) per dataset version, stored through `object_store` (local disk now, S3/MinIO later).
2. Catalog + version manifest in **PostgreSQL via `sqlx 0.9`** (already in your stack). Version = immutable file URI + SHA-256 + schema + time range.
3. Rust serving of slices/aggregates: `parquet` reader for simple range reads; add **`datafusion`** if users need SQL/aggregation on these files. Use `polars` in Rust only if `emsd` needs dataframe ops (40 k stars, but Rust crate is 0.x).
4. Python workers: open the same Parquet with pyarrow or polars; do **not** introduce Lance or Delta unless you need time travel inside one table.
5. Lineage: log the dataset digest to MLflow via `log-inputs` (REST) so runs point at the exact version.
6. **Runner-up**: TimescaleDB hypertable in the Postgres you already run. Pros: one system, SQL, `sqlx`. Cons: workers read through SQL (copy), compression and continuous aggregates are under the Timescale License, plain Postgres at ~21 GB for a large case still works but is wasteful.

---

## Part C — Explainable AI

### C1. Is there a production-quality Rust SHAP / LIME / permutation importance / counterfactual?

**No.** Searches on crates.io (2026-11-12) for `shap`, `treeshap`, `shapley`, `lime`, `feature importance`, `permutation importance`, `counterfactual`, `explainability`, `interpretable`:

| Candidate | Version (date) | Downloads | Stars / repo | What it is | Verdict |
|---|---|---|---|---|---|
| `shap-rs` | 0.1.0 (2026-08-18) | 930 | 0★, MIT, created 2026-08-17 (`mi7plus/shap-rs`) | Exact, permutation, Kernel, linear, polynomial TreeSHAP, partition, expected-gradients explainers behind an `ndarray` model trait [vendor README] | Broad on paper; 3 months old, one author, no stars. Not production evidence. |
| `treeshap` | 0.1.0 (2026-07-23) | 22 | single-author repo | TreeSHAP | Not production. |
| `shap` | 0.1.0 (2024-01-14) | 2,226 | no repo | placeholder | Unusable. |
| `forust-ml` | 0.8.0 (2026-10-13) | 106 k | 98★, Apache-2.0 | Own GBDT; Python wrapper has `predict_contributions` | Explains only its own models. |
| `perpetual` | 3.0.0-rc.2 (2026-11-11) | 58.7 k | 718★, Apache-2.0 | Own GBM with "feature importance, PDP, Shapley values" [vendor] | Explains only its own models; RC. |
| `lightgbm3` | 1.0.11 (2026-09-08) | 192 k | — | LightGBM binding; **`Booster::predict_contrib`** → `C_API_PREDICT_CONTRIB` | The one real path to TreeSHAP in Rust, for LightGBM models only. |
| `xgboost` / `xgboost-rs` | 0.1.4 (2019-03-05) / 0.3.0 (2023-04-04) | 13 k / 20 k | — | Bindings expose `PredictOption::PredictContribitions` (0x04) | Exposed but both crates are stale. |
| `linfa` (0.8.1, 2025-12-23), `smartcore` (0.7.0, 2026-10-26) | — | 2.1 M / 0.6 M | — | File-tree search found no permutation-importance / SHAP / LIME / explain file (linfa: 415 paths, smartcore: 207 paths) | None. |
| `ort` (2.0.0-rc.15, 2026-10-19) | — | 25.9 M | 2,615★ | ONNX Runtime inference | Runs a model, does not explain it. An ONNX export carries no SHAP. |
| LIME, counterfactual (DiCE-style), Captum-style gradients, permutation importance | — | — | — | No dedicated crate surfaced in search | **Insufficient data / none found.** |

### C2. What must stay in Python

| Capability | Python tool (version, date, stars, licence) | Why not Rust |
|---|---|---|
| SHAP for tree models, kernel, deep, plots | `shap` v0.54.1 (2026-10-16), 25,858★, MIT | No maintained Rust equivalent. |
| Gradient attribution for PyTorch forecasters (Integrated Gradients, DeepLift, etc.) | `captum` v0.9.0 (2026-04-17), 5,722★, BSD-3-Clause | Needs autograd on the PyTorch model. |
| Counterfactual explanations | `dice-ml` (`DiCE`) v0.12 (2025-07-13), 1,533★, MIT (last push 2025-07-13) | No Rust implementation found. |
| LIME | `lime` (marcotcr), 12,169★, BSD-2-Clause, last push 2024-07-24 | No Rust implementation found; project is quiet. |
| Forecast-specific explainers | Darts `ShapExplainer` (sklearn + Torch models) and `TFTExplainer` [vendor docs] | Same reason. |
| Permutation importance / ablation on the forecasting model | scikit-learn or hand-written loop on the PyTorch worker | Needs the model in memory. |
| Any explanation of the PyTorch (TiDE/Chronos-2) forecasts, and of MILP dual values / sensitivity | Python workers (torch, shap/captum; MILP solver's own sensitivity output) | Model and solver live in Python. |

### C3. How apps serve Python-computed explanations from another backend

Evidence-backed patterns:

1. **MLflow artefact convention** [vendor]: `mlflow.shap.log_explanation` writes a run-relative directory with `base_values.npy`, `shap_values.npy`, `summary_bar_plot.png` (default path `model_explanations_shap`). `log_explainer` pickles explainer state; the docs warn "SHAP explainer artifacts contain pickle-based state. Load them only from sources you trust" → do **not** load pickles in the Rust backend.
2. **OpenSTEF** (LF Energy, MPL-2.0, 182★) splits explanation into two APIs: `ExplainableForecaster.feature_importances` (a DataFrame, global) and `ContributionsMixin` (per-sample feature contributions; for XGBoost "SHAP TreeExplainer values"; for ensembles "each base model's contribution weight"), with plotters for both [vendor, from `openstef_models/explainability/mixins.py`].
3. **Rust side serves, never computes**: read a Parquet/JSON artefact by URI and return it to the UI (ECharts bar/waterfall/beeswarm).

Proposed stored schema [INFERENCE; not an existing standard]:

```
explanation {
  id, run_id (MLflow), model_id/version, dataset_version_id,
  method: "tree_shap" | "kernel_shap" | "integrated_gradients" | "permutation" | "counterfactual",
  target: { series_id, horizon_step | timestamp_range },
  base_value, output_unit,
  baseline: "mean" | "zero" | "background_k=100",
  additivity_residual,            // |base + sum(attr) - prediction|
  created_at, tool: { name, version },
  artefact_uri                    // Parquet in object store
}
attribution rows (Parquet, long format):
  explanation_id, ts, feature, lag_or_window, value, abs_rank
global_importance rows:
  explanation_id, feature, mean_abs_value
```

Python writes the rows (pyarrow) and POSTs the summary row; Rust validates against a `schemars`-generated JSON Schema that the Python worker also checks with pydantic [INFERENCE].

### C4. How other platforms present explanations (brief)

| Platform | What users see | Status / source |
|---|---|---|
| **Vertex Explainable AI (Google)** | Per-prediction feature attributions vs a chosen baseline; sampled Shapley and integrated gradients; also example-based (nearest neighbours) | **Deprecated 2026-03-16, unavailable from 2027-03-16** per its own docs banner. |
| **Amazon SageMaker Clarify** | SHAP attributions, partial-dependence plots, asymmetric Shapley for time series | "No longer open to new customers"; no new features planned. |
| **OpenSTEF 4.0** (energy forecasting, LF Energy) | Feature-importance chart plus per-timestep contribution plot; ensemble base-model weights; Chronos-2 foundation models are available as an extra | Active; MPL-2.0. |
| **Darts** (time-series library) | `ShapExplainer` for sklearn/Torch forecasters; `TFTExplainer` for Temporal Fusion Transformer | Active. |
| **MLflow** | SHAP values and bar plot stored as run artefacts | Active (v3.18.0). |

Takeaway [INFERENCE]: the two big cloud explainers are frozen or deprecated; the open Python stack (SHAP + stored artefacts + chart in the UI) is what is still maintained and fits your MLflow setup.

---

## Gaps (what I did not establish)

1. Warp's and Tabby's agent loop location and Warp's approvals/sandbox: only manifest-level evidence.
2. Jan's approvals/sandbox model: not inspected.
3. Goose provider streaming implementation (own SSE parsing is inferred from the absence of an SSE crate).
4. No benchmark was run (Parquet size/speed on hourly series, Postgres vs Timescale, DataFusion latency). Sizing in Part B is arithmetic only.
5. `polars` Rust API stability policy was not read beyond the release cadence (3 minors/12 mo). `delta-rs` and `iceberg-rust` write-path maturity was not tested.
6. `duckdb-rs`: no large production user found; `bundled` build time and binary size not measured.
7. DVC: no Rust client or REST API found. lakeFS: BSL 1.1 reviewed only in the first ~30 lines of `LICENSE`; the full change date and conversion licence were not read.
8. Timescale: which features are TSL was taken from directory layout (`tsl/src/compression`, `tsl/src/continuous_aggs`) and the repo `LICENSE`, not from the vendor feature matrix.
9. XAI: no crate for LIME, counterfactuals or permutation importance surfaced from crates.io keyword search; a differently named crate could exist. `shap-rs` / `treeshap` numerical accuracy was not tested.
10. No official Anthropic Rust SDK found; `misanthropy` and `anthropic-sdk-rust` are tiny and stale.
11. Provider coverage for `rig` was read from the `providers/` directory and README; per-provider feature parity (tool calling, streaming, caching) was not tested. For `llm` (graniet), `langchain-rust`, `swiftide` MCP/streaming claims come from their READMEs only.
12. Star counts and "recent downloads" are point-in-time (2026-11-12); `recent_downloads` is crates.io's rolling window.

---

## Sources (all opened this session, 2026-11-12)

**GitHub repo metadata** (via `gh api repos/<owner>/<repo>`): openai/codex, aaif-goose/goose, zed-industries/zed, janhq/jan, TabbyML/tabby, warpdotdev/warp, ultraworkers/claw-code, zeroclaw-labs/zeroclaw, RightNow-AI/openfang, 1jehuang/jcode, codewhale-hq/Codewhale, sigoden/aichat, xai-org/grok-build, BloopAI/vibe-kanban, tinyhumansai/openhuman, 0xPlaygrounds/rig, modelcontextprotocol/rust-sdk, jeremychone/rust-genai, 64bit/async-openai, bosun-ai/swiftide, Abraxas-365/langchain-rust, floneum/kalosm, graniet/llm, sobelio/llm-chain, agentclientprotocol/rust-sdk, EricLBuehler/mistral.rs, huggingface/candle, pola-rs/polars, apache/arrow-rs, apache/datafusion, duckdb/duckdb-rs, lance-format/lance, lancedb/lancedb, delta-io/delta-rs, apache/iceberg-rust, transact-rs/sqlx (was launchbadge/sqlx), timescale/timescaledb, treeverse/lakeFS, mlflow/mlflow, treeverse/dvc, huggingface/hf-hub, shap/shap, pytorch/captum, interpretml/DiCE, marcotcr/lime, jinlow/forust, perpetual-ml/perpetual, mi7plus/shap-rs, OpenSTEF/openstef.

**Manifests / locks** (raw from `main`):
- https://github.com/openai/codex/blob/main/codex-rs/Cargo.toml, `codex-rs/Cargo.lock`, `codex-rs/protocol/src/protocol.rs` (`AskForApproval` l.1183, `SandboxPolicy` l.1270), `codex-rs/sandboxing/src/` (listing: `seatbelt.rs`, `landlock.rs`, `bwrap.rs`, `windows.rs`)
- https://github.com/aaif-goose/goose/blob/main/Cargo.toml, `crates/goose/Cargo.toml`, `Cargo.lock`, repo tree (`crates/goose/src/permission/*`, `crates/goose-providers/src/*`)
- https://github.com/zed-industries/zed/blob/main/Cargo.toml, `Cargo.lock`, `crates/agent/src/thread.rs` (l.5511–5540), `crates/agent/src/tool_permissions.rs`, `crates/sandbox/{Cargo.toml,README.md}`, `crates/context_server/Cargo.toml`
- https://github.com/janhq/jan/blob/main/src-tauri/Cargo.toml (l.306 `genai`), `src-tauri/Cargo.lock`, `src-tauri/src/core/agent/upstream.rs` and tree listing
- Lock files: TabbyML/tabby, warpdotdev/warp, ultraworkers/claw-code (`rust/Cargo.lock`), zeroclaw-labs/zeroclaw, RightNow-AI/openfang, 1jehuang/jcode, codewhale-hq/Codewhale, sigoden/aichat, xai-org/grok-build, BloopAI/vibe-kanban, tinyhumansai/openhuman, influxdata/influxdb, GreptimeTeam/greptimedb, nushell/nushell, risingwavelabs/risingwave, openobserve/openobserve, spiceai/spiceai, lancedb/lancedb, pola-rs/polars
- READMEs: https://github.com/0xPlaygrounds/rig (crate table, pre-1.0 warning), `crates/rig-core/src/providers/` listing, `plugins/rig-mcp-client/Cargo.toml`; https://github.com/modelcontextprotocol/rust-sdk; https://github.com/jeremychone/rust-genai; https://github.com/64bit/async-openai; https://github.com/bosun-ai/swiftide (+ `swiftide-integrations/src` listing); https://github.com/Abraxas-365/langchain-rust; https://github.com/graniet/llm; https://github.com/sobelio/llm-chain; https://github.com/floneum/kalosm; https://github.com/EricLBuehler/mistral.rs; https://github.com/agentclientprotocol/rust-sdk; https://github.com/pola-rs/polars; https://github.com/lance-format/lance; https://github.com/delta-io/delta-rs; https://github.com/apache/iceberg-rust; https://github.com/apache/datafusion; https://github.com/duckdb/duckdb-rs; https://github.com/timescale/timescaledb (+ `LICENSE`, `tsl/src` listing); https://github.com/treeverse/lakeFS (`LICENSE`); https://github.com/pykeio/ort; https://github.com/jinlow/forust; https://github.com/perpetual-ml/perpetual; https://github.com/mi7plus/shap-rs; https://github.com/Mottl/lightgbm3-rs (`src/booster.rs`, `predict_contrib`); https://github.com/geo-engine/xgboost-rs and https://github.com/davechallis/rust-xgboost (`src/booster.rs`); https://github.com/OpenSTEF/openstef (+ `packages/openstef-models/src/openstef_models/explainability/mixins.py`, `examples/tutorials/model_explainability.py`)

**crates.io API** (https://crates.io/api/v1/crates/<name> and `/reverse_dependencies`, and `?q=` searches): rig-core, rmcp, genai, async-openai, llm, llm-chain, swiftide, langchain-rust, kalosm, agent-client-protocol, mistralrs, candle-core, schemars, polars, arrow, parquet, datafusion, duckdb, lance, lancedb, object_store, deltalake, iceberg, sqlx, ort, linfa, smartcore, xgboost, xgboost-rs, lightgbm, lightgbm3, shap, shap-rs, treeshap, forust-ml, perpetual, hessboost, tract-onnx, burn, ollama-rs, misanthropy, anthropic-sdk-rust, reqwest-eventsource, eventsource-stream, arrow-pyarrow, arrow-flight, pyo3-polars, trs-mlflow, hf-hub; searches for mlflow, lakefs, dvc, wandb, shap, treeshap, shapley, lime, feature importance, permutation importance, counterfactual, explainability.

**Docs pages**:
- MLflow REST API: https://mlflow.org/docs/latest/api_reference/rest-api.html
- `mlflow.shap`: https://mlflow.org/docs/latest/python_api/mlflow.shap.html
- Darts explainability: https://unit8co.github.io/darts/generated_api/darts.explainability.html
- Vertex Explainable AI overview: https://cloud.google.com/vertex-ai/docs/explainable-ai/overview
- SageMaker Clarify explainability: https://docs.aws.amazon.com/sagemaker/latest/dg/clarify-model-explainability.html
- OpenSTEF: https://github.com/OpenSTEF/openstef
