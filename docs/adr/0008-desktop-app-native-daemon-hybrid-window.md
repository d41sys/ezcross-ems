# 0008. Desktop App: Native Daemon, Hybrid Window, Local Backend Stack, ezc-server Agent

> **Status:** the window half (`emswin` and its WKWebView page slots) is superseded by [ADR 0012](0012-desktop-window-electron.md) (Electron). Whether `emsd` stays the supervisor is open (#229).

The macOS desktop app is built the way Tern and `omp` are built: a per-user daemon (`emsd`, Rust, launchd) owns every long-running process, and the window (`emswin`, Rust, winit + wgpu) is a disposable client. The window draws the shell and the agent chat natively and shows the planning and simulation pages of the existing Next.js app inside embedded WKWebView slots. The backend stack (PostgreSQL, Redis, FastAPI, Celery, Next standalone, ezc-server) runs locally as children of the daemon, unchanged from the web product. Supersedes ADR 0005.

## Context

ADR 0005 chose Electron + a Python app-server. Since then two things changed:

- `~/Desktop/coding/app-rev/rebuild` exists: a working Rust daemon + native window pair (`appd`/`appwin`/`proto`, ~7.7k lines, 57 tests) with launchd registration, a versioned Unix-socket protocol, idempotent prompts, dialog (approval) relay, drain-and-upgrade, and crash restore. It hosts `omp --mode rpc` workers. Copied into `desktop/` as `emsd`/`emswin`/`proto` and builds green.
- ADR 0007 moved the EMS agent loop into `ezc-server` (Bun, `ezc-wire` over WebSocket), so a desktop agent worker already exists.

Facts that bound the design (2026-10-30, file:line in `desktop/README.md`):

- Web surface to port: 34 pages, 414 components, ECharts 6 + `@xyflow/react` 12. The rebuild window has no layout engine or CSS; Tern's `stencil_ui` is what made its all-native UI possible and is not available.
- Backend is PostgreSQL-only: `core/config.py:64-77` rejects any non-`postgresql+asyncpg` URL; 21 models import `sqlalchemy.dialects.postgresql` (JSONB in 8, BRIN index in `forecast_actual.py:83`); 25 migrations do the same. Redis is used outside Celery by `core/cache.py`, `services/cache_service.py`, `services/agent/ws_ticket.py` (single-use WS tickets, `SET NX EX`/`GETDEL`). Celery broker and result backend are `REDIS_URL` (`tasks/celery_app.py:7-8`).
- Python venv is 1.8 GB (PyTorch).

Options considered:

1. *Full native Rust UI (GPUI / Xilem) with chart and node-graph rewrites*: true Tern, 6–9 months before planning/simulation parity, new design system from scratch. (Rejected for now; per-page migration stays open, see Consequences.)
2. *Webview-only window (wry) + native daemon*: cheapest; ADR 0005 measured worse scrolling than Electron but with Lenis active. (Rejected: no native surface for the agent chat, which is the part that benefits most from the daemon split.)
3. *Native shell + chat, WKWebView slots for planning/simulation* (Adopted).
4. *Port the backend to SQLite + filesystem Celery broker* (ADR 0005 prerequisite): 21 models, 25 migrations, 3 Redis subsystems and the config gate to change; two code paths to maintain. (Rejected.)
5. *Bundle PostgreSQL and Redis binaries, supervised by the daemon*: zero backend changes, one code path with the web product, ~60 MB extra. (Adopted.)
6. *Agent worker = `omp --mode rpc` + EMS tools as MCP*: reuses the rebuild worker code verbatim but adds an `omp` runtime dependency and duplicates the EMS tool layer in ADR 0007. (Rejected.)
7. *Agent worker = `ezc-server` as a daemon child* (Adopted).

## Decision

- **`emsd` (daemon)** is the only parent of long-lived work: `postgres`, `redis-server`, `uvicorn app.main:app`, `celery worker` (+ beat), `next start` (standalone build), and `ezc-server`. It keeps the single-instance lock, the 0600 socket, launchd registration (`eu.digires.emsd`), discovery file, drain-and-upgrade and restore, exactly as in `desktop/PROTOCOL.md`. Data root `~/Library/Application Support/DigiRES/` (`$EMSD_HOME`).
- **`emswin` (window)** is a client. Native: sidebar (workspaces, agent sessions), agent chat, approval and question cards, status line. Web slots: one WKWebView per open page, positioned by the window's layout and shown/hidden with the stage, loading routes of the local Next server (`/dashboard`, `/environments`, `/experiments`, `/optimization`, `/schedules`, `/forecasting`, `/datasets`). Pages migrate to native one at a time only when a native implementation is measurably better; the chat is the first and, for now, the only native page.
- **Agent**: the daemon starts `ezc-server` with `EZC_BACKEND_URL` pointed at the local FastAPI and bridges `ezc-wire` frames (`event`, `approval-request`, `question-request`, `snapshot`, …) into the daemon protocol. `approval-request` becomes a `confirm` dialog, `question-request` a `select` dialog, so the window's existing dialog model is reused. `EZC_DEV_REDEEM` is never set in a packaged build.
- **Identity** (one local user per machine): on first start the daemon seeds a local user with a random password kept in the Keychain. On each start it logs in at `POST /api/v1/auth/login` for a backend JWT, issues a ticket with `POST /api/v1/agent/ws-ticket`, and opens the `ezc-wire` socket with `hello{ticket}` as the bridge client, so `ezc-server` redeems the ticket exactly as it does for the browser. For web slots the daemon signs in through the Next credentials provider (`GET /api/auth/csrf`, `POST /api/auth/callback/credentials`) and hands the resulting Auth.js session cookie to the window in `open_page`; the daemon never decrypts or mints that cookie itself, so `AUTH_SECRET` stays internal to `next start`. The login page keeps `demo@digires.eu` / `demo1234` for the web product; the desktop user is separate.
- **Protocol**: `desktop/PROTOCOL.md` v1 is kept and extended as v2 with `backend_status`/`backend_start`/`backend_stop`/`backend_logs`, `open_page {route}` → `{url, cookie}`, `workspace_list`, and the `backend {service,state}` event. `bot` is renamed `session` and gains `workspace`. The `appauth` crate and the `auth_*` commands are removed: model credentials come from `ezc-ai` AuthStorage, not from a Codex sign-in.
- **Design system**: no second design system. `emswin` consumes the same token names as `frontend/app/globals.css` (`--surface-*`, `--text-*`, `--accent-*`, `--radius-*`, `--motion-*`, status colors) through a generated `emswin/src/theme.rs`, and loads Be Vietnam Pro and Geist Mono from `frontend/public/fonts`. Native and web surfaces therefore render the same tokens; a token change lands in both.
- **Runtimes bundled**: Python venv via `uv` (CPU/MPS PyTorch), Node for the Next standalone server, Bun for `ezc-server`, PostgreSQL and Redis server binaries. All are children of `emsd`, bound to `127.0.0.1` on daemon-chosen ports, with a per-launch secret.
- **Code location**: `desktop/` Cargo workspace in this monorepo; `.github/workflows/ci.yml` gains a `desktop` job (`cargo build --workspace && cargo test --workspace`).

## Consequences

- Web and desktop share one backend and one frontend; the desktop app adds supervision and a native chat, not a second product. Any backend change ships to both.
- The agent keeps running when the window quits, crashes or updates (daemon split). A second client (CLI, phone over a tunnel) can speak the same socket protocol.
- Installer is large (venv 1.8 GB + runtimes); accepted, as in ADR 0005. Startup must be staged: daemon up in <1 s, Postgres/Redis in ~2 s, FastAPI and Next after, with the window showing per-service state meanwhile.
- Web slots are child web views (`wry` `build_as_child` on winit's raw window handle, bounds updated on every layout pass). A child `WKWebView` always paints above the wgpu layer, so native overlays (dialog card, palette, toasts) are laid out outside the slot rectangle or shown in a child `NSPanel`. The slot spike and the Auth.js cookie sign-in are the two integration risks and are built first in phase 3.
- Celery dispatch stays as is; the ADR 0005 "single dispatch seam" prerequisite no longer blocks desktop work (it remains a services-layer rule violation to fix independently).
- `ezc-server` is single-process and session files live on disk; fine for one user per machine.
- Tooling note from the rebuild: launchd cannot run executables stored in `~/Desktop`, `~/Documents`, `~/Downloads` or iCloud Drive (macOS privacy protection); development checkouts there run `emsd` as a child of the window (`EMSD_LAUNCHD=0`) or copy the binaries elsewhere.
