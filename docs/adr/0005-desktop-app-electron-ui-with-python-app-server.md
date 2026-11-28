# 0005. Desktop App: Electron UI Shell with a Python App-Server

> Superseded by [ADR 0008](0008-desktop-app-native-daemon-hybrid-window.md) (2026-10-30): native Rust daemon + hybrid window, backend stack bundled unchanged. Kept for the rendering measurements and the reference-app notes.

DigiRES ships a macOS desktop app in which Electron only renders UI and supervises processes; the agent harness, forecasting, and optimization run in a separate Python app-server process, and terminal access runs in an Electron `utilityProcess`. The web app remains the primary product and is reused unchanged.

## Context

The desktop app must provide: (1) an AI agent harness (loop, RAG, approval gates, orchestration) with high performance and low cost; (2) the best achievable UI/UX for chart- and graph-heavy pages (ECharts, React Flow); (3) terminal and package interaction; (4) local AI-based forecasting and optimization.

Evidence gathered (2026-10, macOS only):
- **Rendering**: a Tauri 2.11 shell (WKWebView) and an Electron 44 shell were both pointed at the same `localhost:3000` build. Scrolling chart pages felt smoother in Electron (Chromium). The test ran with Lenis JS-driven scrolling active (`components/ui/fade-in.tsx`), which may account for the gap. Tauri was lighter (9.5 MB binary vs 288 MB; ~73 MB shell RAM vs ~412 MB at launch).
- **Reference apps on this machine**: ChatGPT.app (bundle id `com.openai.codex`) and Claude.app are both Electron. ChatGPT runs its agent loop in a separate Rust `codex app-server` process (JSON-RPC over stdio, Thread/Turn/Item model, server-initiated approval requests). Claude.app runs Node work in `utilityProcess` helpers and OS integration in native addons (`claude-native-binding.node` is Rust, `swift_addon.node` is Swift). Both bundle `node-pty`. Neither bundles a Python interpreter; their models run in the cloud.
- **DigiRES compute is Python-native** (PyTorch forecasting, optimization solvers) and the frontend already talks to FastAPI over HTTP + SSE (`lib/api.ts`, `hooks/use-agent-stream.ts`).

Options considered:
1. *Tauri + Python sidecar*: lighter, but worse scrolling on chart pages in our test; Linux WebKitGTK risk if scope grows. (Rejected for now: measured with Lenis active; re-test after native scrolling lands before reconsidering.)
2. *Native GPU UI (Rust, as in Tern)*: would require reimplementing ECharts and React Flow. (Rejected.)
3. *Electron with all logic in Node/Rust, as in Codex*: Codex can do this because it has no local Python; ours would duplicate the Python tool layer. (Rejected.)
4. *Electron UI shell + Python app-server* (Adopted).

## Decision

- **Electron main** is a supervisor only: windows, menu, updater, Keychain (`safeStorage`), and lifecycle of child processes. No business logic, no heavy I/O.
- **Renderer** renders UI only: the existing Next.js frontend, ECharts, React Flow, xterm.js. Initially loaded from Next `output: 'standalone'` run as a child process; a static export (removing the next-auth route handler and the 7 dynamic `[id]` routes) is a later optimization, not a prerequisite.
- **`utilityProcess` (Node)** hosts the terminal (`node-pty`) and local SQLite storage. Rust via napi-rs is allowed only for hot paths shown by profiling (e.g. LTTB downsampling, Arrow parsing).
- **Python app-server** (FastAPI) hosts the agent harness, RAG, gates, and the forecasting/optimization tools, so agent tool calls are in-process function calls. The harness follows the Codex model: thread → turn → item, streamed events, and approvals as server-to-client requests.
- **Transport** stays HTTP + SSE on `127.0.0.1` with a random port and a per-launch token issued by Electron main. stdio JSON-RPC was rejected to avoid rewriting `lib/api.ts`.
- **Python environments and packages** are managed with `uv`.
- **Agent cost** is controlled at the token level (prompt caching, context trimming, model routing to cheaper or local models), not by implementation language.

### Prerequisite: a single job-dispatch seam

Celery `.delay()` is called directly from 11 sites, including endpoint handlers (`endpoints/simulations.py:160,260`, `experiments.py:458,684`, `comparisons.py:80`, `explanations.py:164`), services (`experiment_command_service.py:79`, `experiment_runner.py:858`, `forecast_task_service.py:877`, `agent/conversation_service.py:353`) and `tasks/schedule_task.py:127`. Calls from endpoint handlers already violate the services-only rule. Before any desktop runtime work, all enqueueing moves behind one service-layer dispatch function (e.g. `services/dispatch.py`). The desktop build then keeps Celery with a broker that needs no Redis (kombu `filesystem://` or SQLAlchemy/SQLite transport), so web and desktop share one code path. Replacing Celery with a local process pool is deferred until that seam exists and a measured need appears.

## Consequences

- The web app and desktop app share the frontend and backend code; the desktop app adds a shell and process supervision only.
- Desktop footprint is Electron-sized (hundreds of MB bundle, ~300–400 MB RAM for the shell), accepted for rendering quality, consistent with ChatGPT and Claude.
- UI responsiveness no longer depends on compute: long runs live in worker processes and stream progress over existing SSE hooks.
- Known UX work independent of the shell: `components/ui/fade-in.tsx` uses Lenis JS-driven scrolling, which reads `data-motion-level` once on mount before the provider sets it; ECharts is imported in full (`components/charts/echarts-base.tsx`) without dirty-rect rendering or downsampling.
- `EventSource` cannot carry a Bearer token; desktop SSE keeps the existing ticket mechanism, with the token held by Electron main.
