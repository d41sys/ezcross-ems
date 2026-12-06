# 0018. Technology Stack per Architecture Block

## Status

Accepted. Date: 2026-12-06. Resolves [#11](https://github.com/d41sys/ezcross-ems/issues/11).

## Context

The platform structure was agreed on 2026-11-18 ([ADR 0014](0014-system-architecture-agreed.md); SysML model in [ezcross-platform.sysml](../architecture/model/ezcross-platform.sysml)), building on earlier decisions to run the same services both on a researcher's computer and on a lab server ([ADR 0009](0009-run-locally-and-on-a-lab-server.md)), keep local and server data separate ([ADR 0010](0010-keep-local-and-server-data-separate.md)), evolve the existing app in place ([ADR 0011](0011-grow-the-platform-out-of-the-current-app.md)), use Electron for the desktop window ([ADR 0012](0012-desktop-window-electron.md)), build the desktop design system on existing primitives ([ADR 0015](0015-desktop-design-system-on-existing-primitives.md)), publish algorithms to the IoE platform rather than calling IoE from the job runner ([ADR 0016](0016-ioe-algorithm-direction.md)), and select local dispatch implementations by objective ([ADR 0017](0017-keep-dispatch-by-objective.md)).

[system-architecture.md](../architecture/system-architecture.md) §5.3 still listed the technology choices for the five architecture blocks as unagreed proposals. In particular, issue #11 left one decisive question open: adopt the proven current stack as the target for the local and server product, or place speculative Rust rewrites (site-model Rust/WASM+PyO3 crate and Rust agent core) and a Vite SPA extraction on the critical path.

Three milestone M1 spikes and the codebase reuse inventory now provide measured input:

- **Shell benchmark on macOS** ([spike 204](../research/platform/spikes/204-shell-test-macos.md)): compared Electron 45.3.0, Tauri 2.12.5, and `emswin` on the real Next.js pages (`canvas`, `charts`, `scene`).
- **Site-model WASM spike** ([spike 205](../research/platform/spikes/205-site-model-wasm.md)): tested a 3-rule Rust/WASM validator under both Next.js 16.4.6 (Turbopack) and Vite 8.3.8.
- **Agent-to-API MCP spike** ([spike 206](../research/platform/spikes/206-agent-tool-link.md)): tested a separate agent process calling a FastAPI `/mcp/` tool with the user's JWT.
- **Reuse inventory** ([reuse-inventory.md](../research/platform/reuse-inventory.md)): audited 33 pages, 75 design-system components, 194 API endpoints, 21 pure calculation modules, 38 database tables, 1,210 backend test functions, 1,033 frontend unit tests, 230 `ezcross-engine` tests, and 381 Bun harness tests.

Leaving §5.3 undecided blocks downstream roadmap tickets even where working implementations already exist on the current stack.

## Decision

We adopt the current working stack across all five architecture blocks in [system-architecture.md](../architecture/system-architecture.md) §5.3, replace macOS-only `emsd` supervision with a cross-platform Python/Node supervisor paired with Electron, standardize the site model on a versioned canonical JSON Schema + RFC 8785 JCS contract, and defer multi-month Rust and Vite rewrites behind explicit measurable revisit triggers.

| Architecture block (§5.3) | Decided technology | Critical-path deferrals |
|---|---|---|
| **UI** | React + TypeScript on the existing Next.js App Router workbench (`@xyflow/react`, `ECharts`, `MapLibre + deck.gl` for the planned geo view, `three.js` / react-three-fiber, `@/components/ui` shadcn primitives per [ADR 0015](0015-desktop-design-system-on-existing-primitives.md)) | Defer Vite SPA extraction (estimated 4–6 weeks including packaging; 2–3 weeks touching 81 files) until an explicit static-bundle requirement justifies the cost |
| **Desktop shell and local supervisor** | Electron window ([ADR 0012](0012-desktop-window-electron.md)) paired with a cross-platform Python/Node local service supervisor (`desktop/electron` launcher and packaging path), superseding macOS-only `emsd` launchd lock-in from [ADR 0008](0008-desktop-app-native-daemon-hybrid-window.md) | Do not port `emsd` (launchd, Unix socket, macOS Keychain) to Windows services and Linux systemd units; keep the shell behind a thin adapter (~1–2 weeks to swap) |
| **API, jobs, scheduler, engines** | Python: `FastAPI`, `SQLAlchemy 2.0` + `asyncpg`, `PostgreSQL 16`, `Celery + Redis`, `SciPy/HiGHS`, `PyTorch`, and `packages/ezcross-engine` (preserving [ADR 0016](0016-ioe-algorithm-direction.md) IoE boundary and [ADR 0017](0017-keep-dispatch-by-objective.md) solver selection); stores: PostgreSQL records, Parquet datasets, MLflow experiment records | Do not rewrite the 194-endpoint API or port backend models to SQLite |
| **Site model** | Versioned canonical JSON Schema + RFC 8785 JCS (JSON Canonicalization Scheme) contract with a shared cross-runtime validation test corpus (`spec/site-validation-cases/`, planned across backend, frontend, and harness) as the single authoritative source of truth | Keep Rust/WASM ([spike 205](../research/platform/spikes/205-site-model-wasm.md)) as an optional drop-in accelerator, not a critical-path rewrite or PyO3 wheel-packaging blocker |
| **AI agent** | TypeScript `ezc-core` / `ezc-server` / `ezc-wire` running in its own Bun process ([ADR 0007](0007-ezc-server-agent-host.md)) acting strictly through typed API tools with core-owned fail-closed approval gates; keep the Python loop (`backend/app/services/agent/`) until evaluation parity passes per [ADR 0011](0011-grow-the-platform-out-of-the-current-app.md) | Defer the estimated 10–12 week (13–16 weeks total) Rust agent core rewrite unless cross-platform distribution measurements demand it |

### 1. Workbench UI

Keep the existing React + TypeScript workbench on Next.js App Router (`frontend/`), serving both the browser deployment and the Electron desktop window from one codebase:

- **Visual and interactive libraries:** `@xyflow/react` for the planning canvas, `ECharts` for time-series and analytical charts, `three.js` / react-three-fiber for the read-only 3D building preview, `MapLibre + deck.gl` when the geographic view is built, and `@/components/ui` shadcn/Radix primitives styled per [ADR 0015](0015-desktop-design-system-on-existing-primitives.md).
- **No Vite migration on the critical path:** [ui-stack.md](../research/platform/ui-stack.md) estimates 2–3 weeks (81 files importing `next/*` or `next-auth`) for SPA extraction and 4–6 weeks including packaging. Because Next.js standalone already runs locally inside Electron (`desktop/electron/main.js`) and serves the lab server unchanged, Vite extraction is deferred until a concrete static-bundle constraint requires it.
- **No native UI rewrite:** [desktop-stack-comparison.md](../research/platform/desktop-stack-comparison.md) estimates 69–160 person-weeks for native toolkits (Qt 6, Avalonia, Flutter, GPUI, egui) against 7–9 person-weeks for a web shell, with no drop-in equivalent for `@xyflow/react` and `ECharts`.

### 2. Desktop Shell and Local Supervisor

Pair the Electron desktop window ([ADR 0012](0012-desktop-window-electron.md)) with a cross-platform Python/Node local service supervisor built along the `desktop/electron` launcher and packaging path ([desktop/electron/README.md](../../desktop/electron/README.md)):

- **Window:** Electron gives one Chromium engine on macOS, Windows, and Linux, supports Playwright end-to-end testing, matches every surveyed desktop app that ships a Python or R compute engine (ComfyUI Desktop, JupyterLab Desktop, Positron, RStudio; [desktop-app-survey.md](../research/platform/desktop-app-survey.md)), and avoids the macOS WebKit 60 Hz private-API workaround and Linux WebKitGTK/X11-only child-webview limits.
- **Local supervisor:** [ADR 0008](0008-desktop-app-native-daemon-hybrid-window.md)'s `emsd` daemon depends on macOS-only primitives (launchd registration, Unix domain socket, Keychain, `~/Library/Application Support/`). Rather than porting and maintaining three OS-specific Rust daemon backends (launchd, Windows service/named pipe, systemd user unit), local service lifecycle management (starting, health-checking, and stopping PostgreSQL/Redis, FastAPI, Celery worker, Next.js standalone, and `ezc-server` on loopback-only listeners) is owned by one cross-platform Python/Node supervisor integrated with Electron's main process (`desktop/electron/main.js`).
- **Swap boundary:** Keep OS shell integration (window chrome, menus, dialogs, updates) behind a thin adapter so switching shells later costs roughly 1–2 weeks ([desktop-stack-comparison.md](../research/platform/desktop-stack-comparison.md) §1).

### 3. API, Jobs, Scheduler, Engines, and Stores

Keep the Python backend and compute stack in `backend/` and `packages/ezcross-engine/`:

- **Runtime and libraries:** `FastAPI` for the application API (194 endpoints), `SQLAlchemy 2.0` + `asyncpg` against `PostgreSQL 16`, `Celery + Redis` for long-running job execution and `celery-beat` for scheduled runs, `SciPy/HiGHS` for linear/MILP dispatch, `PyTorch` and `packages/ezcross-engine` for forecasting, RL, and dispatch solvers.
- **Preserved boundaries:** All business logic stays in `services/`, `services/calculations/` stays pure (21 modules, zero SQLAlchemy imports), local dispatch algorithm selection follows [ADR 0017](0017-keep-dispatch-by-objective.md), and IoE integration stays strictly algorithm publication rather than remote job execution ([ADR 0016](0016-ioe-algorithm-direction.md)).
- **Stores:** PostgreSQL for relational and environment records, Parquet files for dataset time series, and MLflow for experiment tracking and artifacts.

### 4. Site Model

Define the site model as a **versioned canonical JSON Schema + RFC 8785 JCS (JSON Canonicalization Scheme)** contract, validated across backend (Python), frontend (TypeScript), and harness (Bun) against one shared conformance corpus (`spec/site-validation-cases/`, to be checked in as site-model implementation lands):

- **Authoritative source of truth:** Versioned JSON Schema specifies entities, typed carrier ports, connections, and separate view-layout payloads; RFC 8785 JCS guarantees deterministic canonical serialization for hashing, diffing, audit trails, and lossless migration tests of saved `grid_canvas_state` v3 environments ([ADR 0011](0011-grow-the-platform-out-of-the-current-app.md) point 3).
- **Rust/WASM as optional accelerator, not critical-path gate:** [spike 205](../research/platform/spikes/205-site-model-wasm.md) proved that a Rust/WASM validator loads cleanly under both Next.js 16.4.6 Turbopack and Vite 8.3.8 with zero bundler config, but it did not test a production ~50-rule crate, Firefox/Safari, enforced CSP (`wasm-unsafe-eval`), or cross-platform PyO3 `abi3` wheel packaging across macOS/Windows/Linux ([shared-site-model-ownership.md](../research/platform/shared-site-model-ownership.md)). Anchoring the contract on JSON Schema + RFC 8785 JCS + shared fixtures lets backend, frontend, and harness evolve immediately while keeping a future Rust/WASM or PyO3 drop-in validator strictly behind the same schema and fixture corpus.

### 5. AI Agent

Keep the TypeScript agent packages (`ezc-core`, `ezc-server`, `ezc-wire`, `ezc-ai`, `ezc-harness`, `ezc-cli` in `harness/`) running in a dedicated Bun process ([ADR 0007](0007-ezc-server-agent-host.md)):

- **Process and trust boundary:** The agent runs in its own process, streams typed `ezc-wire` frames over WebSocket with single-use Redis ticket redemption (with browser declarations generated directly from the Bun host contract in [ezc-wire.d.ts](../../frontend/lib/agent/generated/ezc-wire.d.ts)), and acts strictly through typed API tools using the user's normal bearer token (never direct DB or engine access).
- **Fail-closed approvals:** Approval policies live in `ezc-core`, never trusting tool-advertised read-only annotations, matching the security rule in [system-architecture.md](../architecture/system-architecture.md) §5.4 and MCP specification guidance noted in [rust-agent-core.md](../research/platform/rust-agent-core.md) §2.1.
- **Staged retirement of the Python loop:** Per [ADR 0011](0011-grow-the-platform-out-of-the-current-app.md) point 2, `backend/app/services/agent/` stays active until the replacement passes all 20 evaluation cases (`harness/packages/ezc-cli/evals/forecast-v1.jsonl`) with zero invented numbers (D5 = 0).
- **MCP tool surface without a Rust rewrite:** [spike 206](../research/platform/spikes/206-agent-tool-link.md) showed FastAPI can expose authenticated tools over Streamable HTTP `/mcp/` in 57 lines with 5.2–9.3 ms median per-call latency. Typed API tools (REST or curated `/mcp/` endpoints) can be consumed by the Bun agent directly without spending 10–12 weeks (13–16 weeks total) rewriting `ezc-core` in Rust before product workflows stabilize.

## Evidence and Measured Numbers

Every number below is copied verbatim from repository spikes, ADRs, and inventories:

| Source | Measured / verified evidence | Relevance to decision |
|---|---|---|
| [Spike 204](../research/platform/spikes/204-shell-test-macos.md) (macOS M4 Pro, 120 Hz) | 500-node `canvas`: Electron 117.3 fps (p95 9.2 ms) vs Tauri 81.5 fps (cap off, 53.6 fps default) vs `emswin` 63.2 fps (cap off, 59.4 fps default). Idle footprint: Electron 438–853 MB, Tauri 312–560 MB, `emswin` 629–738 MB. 30-min `scene` soak: Electron +4.6% (no stalls), Tauri +1.3% (no stalls), `emswin` did not complete. Linux `wry` `build_as_child`: X11 only. | Confirms Electron ([ADR 0012](0012-desktop-window-electron.md)) as the only tested shell holding 120 Hz on the 500-node canvas with one browser engine across macOS, Windows, and Linux. |
| [Desktop stack comparison](../research/platform/desktop-stack-comparison.md) §2, §4 | Native UI rewrite: 69–160 person-weeks vs 7–9 person-weeks for a web shell. Electron bundle ~254 MB vs Tauri 3.8 MB, beside ~1.8 GB Python runtime pack. Electron had 50 published advisories in 2026 vs Tauri's 2. | Rules out native UI rewrites; shows Electron bundle size is minor beside the 1.8 GB Python runtime; flags Electron update cadence as an operational requirement. |
| [Spike 205](../research/platform/spikes/205-site-model-wasm.md) (macOS M4 Pro, Chromium 158) | 3-rule Rust/WASM validator: 105,461 bytes raw, 47,204 bytes gzip -9; loads under Next.js 16.4.6 (Turbopack) and Vite 8.3.8 with zero bundler config; prod cold init 6–8 ms (~430 ms `next dev`); validate 100 assets ~0.115 ms, 1,000 assets ~1.13 ms amortised (1.3–1.4 ms JSON round trip). Untested: ~50-rule crate, Firefox/Safari, PyO3 wheels, enforced CSP. | Proves Rust/WASM is a viable future drop-in accelerator without requiring a Vite move, while showing PyO3/full-crate packaging is still unproven and should not block site-model delivery. |
| [Spike 206](../research/platform/spikes/206-agent-tool-link.md) (macOS M4 Pro, Python 3.13.12, `mcp` 2.3.0) | FastAPI `/mcp/` (Streamable HTTP, protocol `2026-07-28`): 5 bad-credential cases refused with HTTP 401 before tool code ran; 40 concurrent alternating two-user calls leaked zero rows; median 5.2–9.3 ms per MCP `tools/call` vs 4.1–4.5 ms REST. Catch: Python MCP client masks 401 as JSON-RPC `-32603`; Rust `rmcp` client was not run. | Confirms API-mediated tool access with standard user JWTs is cheap and enforces per-user isolation; shows Rust `rmcp` interoperability and 401 refresh handling remain unmeasured work. |
| [Reuse inventory](../research/platform/reuse-inventory.md) (commit `e2358403`) | Frontend: 33 pages, 75 DS components, 1,033 unit tests, 19 Playwright tests. Backend: 194 endpoints, 21 pure calculation modules (0 SQLAlchemy imports), 38 tables, 1,210 test functions (1,195 cited in earlier architecture draft). `packages/ezcross-engine`: 230 tests. `harness/`: 6 packages, 13,286 LOC, 381 tests, 20 eval cases. | Quantifies the working tested surface preserved by growing in place ([ADR 0011](0011-grow-the-platform-out-of-the-current-app.md)). |
| [ADR 0017](0017-keep-dispatch-by-objective.md) | Reference 24h office site benchmark across backend and engine solvers (greedy 0.06 / 0.37 ms, tariff LP 0.99 ms, export MILP 6.98 ms, rolling MPC 6.20 ms, trained QMIX 109.76 ms). | Confirms Python/SciPy/PyTorch dispatch stack meets local research workflows without native solver rewrites. |

## Rejected Alternatives and Tradeoffs

1. **Immediate Vite SPA extraction (4–6 weeks):** Rejected for now. Removing Next.js removes the local `next start` standalone process inside Electron, but requires migrating 81 files importing `next/*` or `next-auth` and re-testing auth/routing across both deployments before delivering user-facing EMS features. Tradeoff accepted: Electron supervises a local Next.js standalone server until static bundling is justified.
2. **Porting macOS-only `emsd` (Rust/launchd) to Windows and Linux:** Rejected. `emsd` ties process supervision, IPC, and credential storage to macOS launchd, Unix sockets, and Keychain. Maintaining three native daemon backends plus a Rust IPC protocol adds effort unrelated to energy research. Tradeoff accepted: local services run under a Python/Node supervisor tied to Electron's lifecycle rather than an OS login daemon that outlives the window.
3. **Tauri 2 system webview shell:** Rejected (following [ADR 0012](0012-desktop-window-electron.md)). Saves ~130–300 MB idle RAM and ~250 MB download, but introduces three OS web engines (WKWebView, WebView2, WebKitGTK), requires a private WebKit preference to lift macOS's 60 Hz cap, drops to 81.5 fps on the 500-node canvas, and lacks Playwright E2E on macOS. Tradeoff accepted: higher Electron memory footprint and mandatory Electron security-update cadence.
4. **Rust/WASM + PyO3 crate as the immediate site-model critical path:** Rejected. Requires maintaining a Cargo/wasm-bindgen/wasm-opt/PyO3/maturin multi-OS wheel build matrix before the canonical site schema and lossless `grid_canvas_state` v3 migration exist. Tradeoff accepted: validation rules initially execute in Python and TypeScript kept in lockstep by the canonical JSON Schema + RFC 8785 JCS contract and shared conformance fixtures, rather than one compiled binary.
5. **Immediate Rust agent core rewrite (10–12 weeks core, 13–16 weeks total):** Rejected. `harness/` already implements `ezc-core`, `ezc-server`, `ezc-wire`, and 381 tests with a generated browser wire contract. Combining an agent rewrite with ongoing workbench evolution carries high schedule risk (Goose reverted a combined UI and backend rewrite; [desktop-stack-comparison.md](../research/platform/desktop-stack-comparison.md) §5). Tradeoff accepted: local desktop packaging must bundle or invoke the Bun runtime alongside Python and Node.
6. **Rewriting the 194-endpoint Python API or adopting an agent framework:** Rejected, consistent with [system-architecture.md](../architecture/system-architecture.md) §5.5 (zero of 15 surveyed Rust agent apps used an agent framework).

## Open Evidence Gaps and Revisit Triggers

Recording this decision does not hide missing empirical data. The following gaps remain tracked explicitly and define the conditions that trigger revisiting a block decision:

| Gap (tracked work) | What is not yet measured | Revisit trigger |
|---|---|---|
| **Clean-account desktop start/stop, disk, and startup** (#13) | Clean-account install/start/stop timings, total disk footprint (bundled Python venv + Electron + Bun + PostgreSQL/Redis), and cold startup latency | Revisit supervisor or runtime packaging if clean-account cold start exceeds interactive budgets or bundled footprint blocks lab distribution |
| **Windows and Linux Electron supervision** (#203, #229) | Electron packaging, service startup/shutdown (`taskkill`/process-group cleanup), loopback firewall prompts, and Ubuntu 24.04 sandbox behavior on real Windows 11 and Linux machines | Revisit the Electron/Node supervisor boundary (or re-evaluate a dedicated cross-platform supervisor binary) if Windows/Linux service teardown leaks orphan processes or fails cleanly |
| **Vite SPA extraction** | Maintenance cost of running Next.js standalone inside packaged desktop builds across OSes | Revisit Vite extraction if Next.js standalone adds recurring packaging failures or memory overhead that justifies 4–6 weeks of migration |
| **Site-model validation latency and drift** | Validation latency on production-scale (>1,000-asset) sites with the full rule set, and drift rate between Python and TypeScript validators | Promote the [spike 205](../research/platform/spikes/205-site-model-wasm.md) Rust/WASM (+ PyO3) validator behind the existing JSON Schema + fixture contract if interactive canvas validation exceeds a 16 ms frame budget or dual-runtime fixture drift recurs |
| **Rust agent core & MCP Tasks** | Bun bundling/code-signing overhead on Windows/Linux; Python MCP SDK SEP-2663 Tasks maturity; Rust `rmcp` interoperability | Revisit the Rust agent core rewrite only if Bun cross-platform distribution measurements show unacceptable install/signing cost or memory overhead after `ezc eval` (20/20, D5 = 0) parity is achieved |

## Consequences

- **Unblocks roadmap execution:** All five blocks in [system-architecture.md](../architecture/system-architecture.md) §5.3 are now decided, unblocking dependent tickets that build on the existing Next.js, Electron, FastAPI/Celery, PostgreSQL/Redis, and Bun `ezc-server` stack.
- **One code path for local and lab server:** Local desktop installs and shared lab servers run the same Next.js, FastAPI, Celery, PostgreSQL/Redis, and `ezc-server` services ([ADR 0009](0009-run-locally-and-on-a-lab-server.md), [ADR 0010](0010-keep-local-and-server-data-separate.md)).
- **Electron security maintenance:** Electron ships a new major release roughly every 8 weeks with the last 3 supported (50 published advisories in 2026); the repo must budget regular Electron upgrades.
- **Contract discipline on the site model:** Without a single compiled Rust binary in phase 1, parity between Python, TypeScript, and Bun depends strictly on the versioned canonical JSON Schema, RFC 8785 JCS canonicalization, and CI execution of the shared fixture corpus (`spec/site-validation-cases/`).
- **Two agent loops remain temporarily:** `backend/app/services/agent/` remains until the Bun `ezc-server` path passes the [ADR 0011](0011-grow-the-platform-out-of-the-current-app.md) 20/20 evaluation gate with zero invented numbers, at which point the Python loop is retired while preserving its run, plan, and audit tables.
- **ADR 0008 superseded in full for new work:** [ADR 0012](0012-desktop-window-electron.md) superseded `emswin`; this record supersedes macOS-only `emsd` supervision in favor of a cross-platform Python/Node supervisor paired with Electron.
