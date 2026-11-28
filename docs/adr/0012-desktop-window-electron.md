# 0012. Desktop Window: Electron

The desktop app's window is built with Electron. This replaces the window half of ADR 0008 (`emswin`: a native winit + wgpu window with WKWebView page slots). Decided by the owner on 2026-11-13.

## Context

Researchers use macOS, Windows and Linux (#203). ADR 0008 describes a macOS-only app. Three windows were compared on the real pages on macOS (`docs/research/platform/spikes/204-shell-test-macos.md`; Windows and Linux not tested):

| | Electron | Tauri 2 | `emswin` (ADR 0008) |
|---|---|---|---|
| Browser engine | Its own Chromium on every system | System web view: WebKit, WebView2 or WebKitGTK | System WebKit; macOS only |
| 500-node canvas, 120 Hz display | 117 fps | 82 fps (private WebKit setting needed above 60 Hz) | 63 fps (same setting needed) |
| Idle memory | 438-853 MB | 312-560 MB | 629-738 MB |
| On Linux | Runs | Runs | Child web view works under X11 only |

Electron is also what the closest apps with a Python engine ship (ComfyUI Desktop, JupyterLab Desktop, Positron; `desktop-app-survey.md`), and Playwright can drive it for end-to-end tests.

## Decision

- The desktop window is Electron, loading the same web interface as the browser version.
- `emswin` and its page slots are not built further.

## Consequences

- One browser engine to test on three systems. The 60 Hz WebKit cap and its private-API workaround no longer apply.
- Costs: about 130-300 MB more idle memory than Tauri, a larger download (254 MB, beside a Python runtime of about 1.8 GB), and more published security advisories, so Electron must be kept up to date.
- **The local supervisor is not settled by this record.** ADR 0008's `emsd` is built on macOS-only parts: launchd registration, a Unix socket, a password in the Keychain and a data folder under `~/Library/Application Support/`. On Windows and Linux it needs a port (a Windows service or named pipe, a systemd user unit, the Windows Credential Manager or libsecret). The alternative is to let Electron's main process start and stop the services itself. Choosing between the two is open (#229); neither is estimated.
- The Windows and Linux part of #204 shrinks to Electron only, but it is more than a smoke test: it includes starting the local services on each system.
- ADR 0008's backend decisions (bundled PostgreSQL and Redis, `ezc-server` as the agent host) are not changed by this record.
