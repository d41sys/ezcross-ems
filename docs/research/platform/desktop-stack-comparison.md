# Desktop stack comparison for ezcross-ems (2026-11)

Research date: 2026-11-11. This page compares every realistic way to build the ezcross-ems desktop app against the five requirements, using four evidence reports in this folder:

| Report | What it holds |
|---|---|
| [desktop-webview-shells.md](desktop-webview-shells.md) | 9 web-UI shells (Electron, Tauri 2, Tauri 3 + CEF, Wails, Neutralino, Qt WebEngine, Electrobun, pywebview, PWA): criteria matrix, bugs, updater, signing, E2E, a11y |
| [desktop-native-toolkits.md](desktop-native-toolkits.md) | 14 native toolkits (Qt, Avalonia, MAUI, WPF/WinUI, Flutter, Compose, JavaFX, Slint, GPUI, egui, iced, Dioxus Native, Xilem, Makepad): ecosystem per requirement, licences, rebuild effort |
| [desktop-app-survey.md](desktop-app-survey.md) | 83 real apps (engineering/energy, data science, AI agents, Rust-core tools): stack, UI-to-engine link, migrations 2022-2026 |
| [desktop-shell-benchmark.md](desktop-shell-benchmark.md) | Measured on this Mac: Tauri 2.12.5 vs Electron 45.3.0 (Chrome 157 partial) on ECharts, xyflow and framer-motion + blur scenes |

Requirements used throughout:

- **R1** 2D/3D planning canvas (xyflow today; MapLibre/deck.gl geo; r3f for PV shading).
- **R2** Rust AI-agent core written by the owner, integrated with the app.
- **R3** Full EMS: Python/FastAPI/Celery engine, Postgres/Redis, supervised locally by `emsd` (ADR 0008).
- **R4** Reports and visualisation: ECharts, 8,760-step series, linked charts, export.
- **R5** UI rethink of 34 pages / ~90k lines TS/TSX, design system with framer-motion and `backdrop-filter`.

## 1. Answer

1. **Keep the web UI. Every native toolkit is a 70-160 person-week rewrite** that loses the web twin and has weaker charts and node editors than ECharts and xyflow. The web-shell path costs 7-9 person-weeks.
2. **The shell is a close call between Tauri 2 and Electron; decide it with the gate in §8.** A first benchmark pointed to Electron because Tauri's WKWebView ran at 60 Hz. A follow-up (§4.1) found that cap is a WebKit default that one private preference removes, and most of the gap goes with it:
   - With the cap removed WKWebView ran the xyflow scene at 116 fps (Electron 120), the chart scene at 72 fps (Electron 59), and the blur + animation scene at 90 fps (Electron 120).
   - Electron still leads on the blur + animation scene, has one Chromium on all OSes, real Playwright E2E and the most mature signing and update tooling, and is what the closest analogues ship (ComfyUI, JupyterLab Desktop, Positron, Codex/ChatGPT, Goose, OpenCode).
   - Tauri 2 uses about half the memory, is 3.8 MB instead of 254 MB, and puts Rust in the shell. Its risks: the cap removal is a private WebKit API, wry#1848 (WKWebView freezes with framer-motion + `backdrop-filter`) is open and untriaged, and each OS has a different engine.
3. **The Rust core is unaffected by the shell choice.** `emsd` and `ezc-agent` stay separate Rust processes. The shell is a thin client over `ezc-wire`, the pattern Codex (Rust app-server over stdio JSON-RPC) and Goose (Rust `goose serve` over WSS) use.
4. **Lean: Tauri 2 first, Electron as fallback.** It fits "Rust core + JS view" and the measured performance objection is mostly gone. Take Electron if the 30-minute soak shows frozen frames, if the private preference is unacceptable, or if Playwright E2E on macOS is required.
5. **Keep the shell swappable.** Everything the shell does (window, menus, tray, notifications, dialogs, deep links, self-update) sits behind one small adapter, and data goes to `emsd` over WebSocket/HTTP, not shell IPC. Switching shells then costs about 1-2 weeks.

## 2. The full field, ranked for this app

### 2.1 Web UI in a shell (reuses the existing React code)

| Rank | Option | Verdict | Deciding fact |
|---|---|---|---|
| 1= | **Tauri 2.12** (system webview) | **Lean, pending gate** | Rust shell, 2x less memory, 66x smaller; near-Electron frame rates once the WebKit 60 Hz preference is off (private API); 3 different engines across OSes; wry#1848 untested |
| 1= | **Electron 45** | **Fallback, pending gate** | One Chromium everywhere; best on the blur + animation scene; Playwright `_electron`; what the closest analogues ship |
| 3 | Tauri 3 alpha + CEF | Watch; spike only | Rust shell + Chromium, but alpha with no stable date, Linux X11-only, Windows sandbox off by default |
| 4 | Electrobun 2.0 | Track only | 97 % single author, no Windows signing, no E2E story |
| 5 | Wails 3 (Go) | No | Go shell contradicts the Rust core; same webview risk as Tauri 2; stable for 16 days |

Also reviewed and rejected: Qt WebEngine (Chromium 140 base, no WebGPU, 1.3-2.4x slower than Chrome on Speedometer per QTBUG-149450, macOS animation bugs), pywebview (no tray, notifications or updater), Neutralino (JSON + base64 IPC, one process per window). An installed **PWA** is a useful extra mode served by `emsd`, not a replacement: it cannot supervise `emsd`, Postgres or the Python venv.

### 2.2 Native UI (rewrite)

| Rank (if native were mandatory) | Toolkit | Rebuild (person-weeks) | Best at | Blocks this app |
|---|---|---|---|---|
| 1 | Qt 6.12 LTS (C++/QML or PySide6) | 70-120 | Node editor (QtNodes, QGraphicsView), docking, tables, a11y; VeraGrid and OMEdit prove power-system editors | Charts: Qt Graphs is GPL-3-only, no heatmap; GPL-3 or commercial licence for Graphs/Quick 3D/KDDockWidgets |
| 2 | Avalonia 12 (C#) | 69-115 | CSS-like theming, ScottPlot 5, Dock | Free tier non-commercial since 2026-04-07; TreeDataGrid, Markdown and Charts are paid |
| 3 | Flutter 3.47 | 82-133 | Polish, hot reload, flutter_rust_bridge | Thin node editor (0.x), fl_chart has no heatmap/decimation; Syncfusion community licence excludes tax-funded orgs |
| 4 | GPUI Kit 0.9 (Rust) | 93-150 | Docking, virtual tables, markdown chat; Zed and Cap ship on it | No node editor, static charts only, weekly breaking releases, open Vietnamese IME bugs in Zed |
| 5 | egui 0.37 (Rust) | 101-160 | egui_plot (200k points at 3.5 ms/frame), egui-snarl; Rerun is the reference | Immediate-mode look, no minimap node editor, AccessKit lacks rich text |

Rejected outright: MAUI (no Linux), WPF/WinUI 3 (Windows-only; best ecosystem but macOS only via XPF at 29,500 EUR/app), Compose Multiplatform (no node editor, docking or grid), JavaFX (thin ecosystem), Slint (no charts), iced (no accessibility, no virtual table), Dioxus Native, Xilem and Makepad (not viable today).

Vietnamese/Telex input on macOS is unverified for every native toolkit; a webview gets the system IME for free.

## 3. Requirement fit

H = low risk, M = needs a test, L = high risk or blocker. Sources: §3.1 of the shells report, §3-4 of the toolkits report, the benchmark.

| Requirement | Electron | Tauri 2 | Qt 6 | Flutter | GPUI / egui |
|---|---|---|---|---|---|
| R1 canvas (xyflow, geo, 3D) | H: existing code; 500 nodes at 120 Hz measured; r3f not measured | H on macOS: 500 nodes at 116 fps with the cap off (60 by default); r3f not measured; Linux WebKitGTK fragile | M: QtNodes, rewrite; geo via QMapLibre | L-M: node editor 0.x | L (GPUI) / M (egui-snarl) |
| R2 Rust agent core | H: separate process (Codex/Goose pattern) | H: same, plus Rust in the shell | M: separate process or cxx-qt | M: flutter_rust_bridge | H: in-process Rust |
| R3 Python engine + `emsd` | H: shell is a client of `emsd` | H: same | H: same | H: same | H: same |
| R4 charts | H: ECharts; 59 fps with ~0.5M points in range | H: ECharts; 72 fps with the cap off | L-M: no ECharts-class chart | L: no heatmap/decimation free | M (egui_plot) / L (GPUI) |
| R5 UI rethink, 414 components | H: 120 fps, p95 9.3 ms on blur scene | M: 90 fps, p95 15 ms with the cap off; 1 frame > 50 ms per run; wry#1848 soak pending | L: full rewrite | L: full rewrite | L: full rewrite |
| Effort | 7-9 pw | 7-9 pw | 70-120 pw | 82-133 pw | 93-160 pw |

## 4. Measured: Tauri 2 vs Electron on this Mac

M4 Pro, 24 GB, macOS 27.2, on battery, other agents running (noisy; Tauri and Electron ran sequentially). Same Vite + React 19 page in both. Medians of 3 runs, 10 s scripted each. Full method and raw rows: [desktop-shell-benchmark.md](desktop-shell-benchmark.md).

| Metric | Tauri 2.12.5 (WKWebView) | Electron 45.3.0 (Chromium 156) | Better |
|---|---|---|---|
| Refresh achieved | 60 Hz on every scene | 120 Hz (ProMotion) | Electron |
| Charts: 5 ECharts, 4x12x8,760 + 87,600 pts, zoom every frame (p95) | 18 ms, 59.5 fps | 25 ms, 58.6 fps | Tauri (both ~60 fps, no hitches) |
| Flow: xyflow 500 nodes / 600 edges, pan + zoom + drag (p95) | 18 ms, 59.9 fps | 9.2 ms, 119.9 fps | Both hold refresh |
| UI: 2,000 framer-motion cards + `backdrop-filter` blur + scroll (p95 / frames > 50 ms) | 23 ms / 1 per run | 9.3 ms / 0-1 | **Electron** (~2.5x faster per frame) |
| Cold start to `load` (warm cache) | 445 ms | 316 ms | Electron |
| Idle memory (RSS sum / physical footprint) | 192 / 97 MB | 412 / 122 MB | Tauri |
| Memory after charts scene (RSS / footprint) | 642 / 653 MB | 1,210 / 1,131 MB | Tauri (~0.55x) |
| Bundle | 3.8 MB | 254 MB | Tauri (66x) |
| 10 MB Float64Array to the page | 4 ms (`ipc::Response` raw bytes); 178 ms if returned as JSON `Vec<u8>` | 13.5 ms (`ipcRenderer.invoke` Buffer) | Both fine for R4 sizes; avoid Tauri's JSON trap |

Reading:

- R1 and R4 do not separate the shells; both hold 60 fps on the heavy chart scene.
- R5 does, by default: WKWebView runs `requestAnimationFrame` at 60 Hz and misses that budget on the blur + animation scene. §4.1 shows what changes with the cap removed.
- Not measured: Safari, Windows/Linux, Lenis smooth scroll, a 30-minute soak, and `ws://127.0.0.1` from the `tauri://` origin. The run was stopped when disk fell to 1.4 GB.

### 4.1 Follow-up: the 60 Hz cap is a WebKit default, and it can be turned off

**Cause.** WebKit has a preference `PreferPageRenderingUpdatesNear60FPSEnabled`, on by default on macOS. It rounds a 120 Hz display down to 60 Hz for `requestAnimationFrame` (compositor-driven scrolling and CSS transitions are not affected). Safari has the same default ("Prefer Page Rendering Updates near 60fps" in its feature flags). There is no public `WKWebView` API for it; the only switch is the private `WKPreferences` `_features` / `_setEnabled:forFeature:` call. Sources: [tauri#13978](https://github.com/tauri-apps/tauri/issues/13978) (closed as not planned), [wails#6056](https://github.com/wailsapp/wails/issues/6056) (maintainer analysis of the WebKit source; Wails ships it as an opt-in), [WebKit bug 294338](https://bugs.webkit.org/show_bug.cgi?id=294338) (open), [tauri-plugin-macos-fps](https://github.com/userFRM/tauri-plugin-macos-fps) (15 stars; its claim that macOS 26+ removed the cap is wrong, per the measurement below).

**Measured 2026-11-12** on the same Mac (macOS 27.2, built-in 120 Hz display): the same benchmark page in a plain `WKWebView` host, preference default vs set to false before the webview is created. Medians of 3 interleaved runs. The default rows reproduce the Tauri numbers above, so the host is equivalent for rendering. Electron figures are from the first run on the previous day, not re-measured.

| Scene | WKWebView default | WKWebView, cap off | Electron 45 (earlier run) |
|---|---|---|---|
| Bare `requestAnimationFrame` | 60 fps | 120 fps | — |
| Flow (xyflow 500/600): fps / p95 | 59.9 / 17 ms | 116 / 11 ms | 119.9 / 9.2 ms |
| UI (blur + framer-motion): fps / p95 / frames > 50 ms | 59.6 / 23 ms / 1 | 90 / 15 ms / 1 | 119.6 / 9.3 ms / 0-1 |
| Charts (ECharts): fps / p95 | 59.6 / 18 ms | 72 / 17 ms | 58.6 / 25 ms |

What this changes: the xyflow gap was refresh rate only; Electron keeps a lead on blur + animation (120 vs 90 fps). The one frame over 50 ms per UI run stays in WKWebView either way. The chart row (72 vs 59 fps) is not a like-for-like result: the Electron run was a day earlier under swap pressure. Re-run both in one session before relying on it.

Scope of the cap: it throttles `requestAnimationFrame` only. Native wheel scrolling and CSS transitions are reported to run at 120 Hz by default (tauri#13978, not measured here). The UI scene sets `scrollTop` inside `requestAnimationFrame`, so it understates default WKWebView scroll smoothness; the gate should use real wheel scrolling. The r3f render loop, xyflow panning and ECharts zoom are `requestAnimationFrame`-driven and do hit the cap.

Limits: measured in a plain `WKWebView`, not inside Tauri (the plugin applies the preference after the webview exists; not tested here). It is a private API: not allowed in the Mac App Store (not a target for this app), and a future macOS can remove it, in which case the app falls back to 60 Hz. Higher frame rates cost battery. Memory with the cap off was not measured.

## 5. What comparable apps chose

From 83 surveyed apps ([desktop-app-survey.md](desktop-app-survey.md) §3):

| Group | Electron / Chromium | System webview (Tauri etc.) | Native | Browser only |
|---|---|---|---|---|
| Classic engineering / simulation (15) | 1 (MATLAB R2025a) | 0 | 12 + 2 Qt hybrids | 0 |
| EMS / home-energy (7) | 0 | 0 | 0 | **7** (OpenEMS, evcc, Home Assistant, FlexMeasures, ...) |
| Data science / dev tools (22) | **13** | 2 | 7 (older Qt/SWT/Swing) | several |
| AI-agent apps (13) | **8** (Claude, Codex/ChatGPT, Cursor, Goose, LM Studio, OpenCode, ...) | 2 (Ollama, Jan) | 3 (Zed, Warp, ChatGPT macOS 2024) | 0 |
| Rust-core tools (3) | 0 | 2 (GitButler, Spacedrive) | 2 (Cap, Spacedrive GPUI track) | — |

Patterns that apply here:

1. **UI shell + separate engine process, always.** The engine also runs headless (LM Studio `llmster`, Codex app-server, Goose `goose serve`, Spacedrive `sd-daemon`). This is the `emsd` + `ezc-agent` shape already in ADR 0008.
2. **Typed JSON-RPC over stdio or WebSocket for UI-to-agent; MCP for tools.** Codex tried MCP as the UI protocol and dropped it. Keep `ezc-wire` for the UI and MCP for FastAPI tools.
3. **Rebuilds go to web tech, not native.** MATLAB (Swing to JS/HTML), RStudio (Qt to Electron), Positron (Code OSS). Native toolkits only move within themselves (Qt5 to Qt6).
4. **Both directions exist between Tauri and Electron.** Jan and Fluxzy moved to Tauri for size and memory. OpenCode moved back to Electron to cut maintenance. Fluxzy's retrospective lists the Tauri costs: incompatible updaters needed a bridge release, two-pass Windows signing, WebKitGTK/Wayland issues.
5. **Do not migrate the protocol and the UI in one step.** Goose removed a combined UI-refresh + ACP attempt after a few weeks and re-landed the backend change alone.

## 6. When to pick what

| If this is true | Pick |
|---|---|
| macOS-first, Rust core, size and memory matter, the private WebKit preference is acceptable, and the soak passes | **Tauri 2 + thin adapter + Rust processes** |
| The soak shows frozen frames, you need Playwright E2E on macOS, or Windows/Linux must render identically | **Electron + thin adapter + Rust processes** |
| Rust in the shell process is a hard requirement and Chromium is needed | Tauri 3 + CEF, after it ships stable |
| Windows-only deployment with budget for vendor controls | WPF (+ SciChart, Nodify, DevExpress) |
| Product becomes a native single-line-diagram editor without a web twin, and GPL-3 or a Qt licence is acceptable | Qt 6 |
| Product becomes a time-series workbench written entirely in Rust | egui (Rerun pattern) |

## 7. Costs to accept up front

- **If Electron, security treadmill:** a major every 8 weeks, the last 3 supported. Plan an upgrade at least every 6 months. Electron had 50 advisories in 2026.
- **If Tauri 2:** a private WebKit preference for 120 Hz, a different engine per OS, and WebdriverIO instead of Playwright on macOS.
- **If Electron, size:** about 270 MB shell, small next to the 1.8 GB Python runtime pack.
- **Runtime pack updates:** no shell updates a 1.8 GB pack as its own artifact. `emsd` owns a content-addressed updater for the pack; the shell updater only updates the app.
- **Bulk data:** send series renderer to `emsd`/FastAPI over WebSocket/HTTP, not through shell IPC.
- **Linux:** Electron's SUID/user-namespace sandbox friction on Ubuntu 24.04+ (electron#42510).

## 8. Gate before committing (2 days)

Run the real SPA, not the synthetic page:

1. 30-minute soak with framer-motion pages + `backdrop-filter` in scroll containers, Lenis on and off. Count frozen frames (wry#1848). In Tauri, run it with the 60 Hz preference off, applied inside Tauri.
2. ECharts with 8,760 x 12 series and a 10-year series, data fetched from `emsd`. Target p95 under the display's frame budget.
3. xyflow ~200 nodes, MapLibre + deck.gl, and the r3f scene together: WebGL2 context count and fps.
4. `ws://127.0.0.1:<port>` from each shell's origin under CSP `connect-src` (WebKit bug 171934).
5. Windows 11 box: same three scenes, RSS, installer size.

Tauri 2 passes all five with the preference off: take Tauri 2. Otherwise: Electron.
