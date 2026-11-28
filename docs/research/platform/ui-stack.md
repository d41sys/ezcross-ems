# R3 — UI technology and design best practice for the ezcross-ems desktop app

Date of research: 2026-11-11. Star counts, versions and push dates come from the GitHub API on that day. "[vendor]" marks a claim made by the project or vendor itself. "[INFERENCE]" marks my reasoning, not an observed fact. "Insufficient data" means I looked and found no primary source.

## 0. Recommendation in one page

1. **Keep the daemon half of ADR 0008, drop the hand-drawn window half.** `emsd` + `proto` (supervisor, Unix-socket protocol, drain-and-upgrade, Keychain identity) are UI-agnostic and stay. `emswin` (winit + wgpu + glyphon, ~7k lines of Rust, macOS/Metal only) and the "WKWebView slot inside a wgpu window" layout should be replaced by a **Tauri shell that renders one web UI**. Rust stays the owner of the shell, the daemon and (later) the agent core. JS owns the view. That is exactly "Rust + a JS view".
2. **Ship one UI for web and desktop: the authenticated app becomes a client-side SPA.** In this repo SSR buys nothing behind a login (data is fetched client-side with a token, see §3). Next's static export is blocked by features this repo uses (dynamic routes without `generateStaticParams`, redirects, headers, proxy, a route handler), so the clean target is a Vite SPA for the authed app; Next stays only for marketing/docs if SEO matters. 81 files import `next/*` or `next-auth`, so the conversion is mechanical (adapter for router/link/session), not a rewrite.
3. **Pick the web renderer by measurement, not by taste.** Start on **Tauri 2.12.5 with the system webview (wry)**. In parallel run a 2-day gate against **Tauri 3.0.0-alpha.6 with the new CEF (bundled Chromium) runtime** and **Electron 45**. The repo's own ADR 0005 test already found Electron smoother on chart pages, and a wry issue filed in September 2026 shows WKWebView freezing frames on macOS 26 in an app that uses framer-motion and `backdrop-filter`, which this repo also uses. In Tauri 3, swapping wry for CEF is a Cargo.toml + one-line change, so the gate does not lock you in. Installer size is not a deciding factor: the 1.8 GB Python venv dwarfs Chromium's ~120–180 MB.
4. **Do not go all-native Rust for the planning/simulation pages now.** No xyflow equivalent exists in any Rust UI toolkit I found; ECharts has no native equivalent; the ADR's own estimate is 6–9 months. GPUI Kit (v0.9.1, Apache-2.0) is the one native stack worth re-checking in 6–12 months for single panels.
5. **The EE tools that use C++/Qt/.NET/Java are not a template.** They are 1990s–2000s desktop products where the solver and the UI shared a process. The newest big move among them, MATLAB R2025a, rebuilt its desktop and graphics in JavaScript/HTML/WebGL and split front end from back end. That is the architecture recommended here: web UI, separate compute engine (Python today, Rust daemon around it).

Rough effort for the recommended path: 7–9 person-weeks [INFERENCE], about the same as ADR 0008 phases 1–4 (6–9 weeks per `desktop/README.md`), but it removes the Node/Next standalone server and the Auth.js cookie handoff from the bundle, and opens Windows/Linux.

---

## 1. What established engineering tools are built with

| Tool | UI technology | Evidence | Confidence |
|---|---|---|---|
| MATLAB desktop | Java (Swing) for ~20 years → **JavaScript + HTML** from R2025a; graphics rendering is **WebGL** by default; front end separated from back end (MATLAB execution) | [MathWorks blog: What's with all the big changes in R2025a](https://blogs.mathworks.com/matlab/2025/05/16/whats-with-all-the-big-changes-in-r2025a/), [WebGL: MATLAB's new graphics rendering system](https://blogs.mathworks.com/graphics-and-apps/2025/10/20/webgl-matlabs-new-graphics-rendering-system/), [Java Swing alternatives](https://www.mathworks.com/products/matlab/app-designer/java-swing-alternatives.html) | High (first party) |
| Simulink | Simulink Online exists; editor toolkit: insufficient data (MathWorks pages returned 403) | [What is Simulink Online](https://www.mathworks.com/help/simulink/slref/what-is-simulink-online.html) (title only seen in search) | Low |
| DIgSILENT PowerFactory | C++ Windows application; Qt "desirable" for UI developers; "fully compatible with MS Windows 64-bit"; integrated script editor and Report Designer | [DIgSILENT job posting, C++ UI developer](https://jobs.digsilent.de/jobposting/aafcf7111151e56ef3de37f5a78822d5bb8d3db1), [General software information](https://www.digsilent.de/en/general-software-information.html) | Medium-high |
| ETAP | Insufficient data (job posts show C++ roles, no UI toolkit named) | [ETAP careers](https://etap.com/company/careers) | Low |
| PSCAD | Windows: requires Microsoft .NET Framework + Visual C++ redistributables | [PSCAD KB: prerequisite software](https://www.pscad.com/knowledge-base/article/753) | Medium (prerequisites, not an explicit UI statement) |
| PLECS | Insufficient data (no primary source found) | — | — |
| LTspice | Windows-native (macOS native port since 2013); UI toolkit not stated by ADI. Forum evidence only: "Microsoft Visual C++ Runtime Library" string, speculation about C/C++ | [Wikipedia: LTspice](https://en.wikipedia.org/wiki/LTspice), [ElectronDepot thread](https://www.electrondepot.com/electrodesign/ltspice-tools-used-for-its-creation-799594-) | Low |
| KiCad | wxWidgets (the KiCon 2020 Q&A asks the lead devs whether they regret the wxWidgets choice) | [KiCad forum: future of wxWidgets](https://forum.kicad.info/t/what-is-the-future-of-wxwidgets/25068) | Medium |
| FreeCAD | Qt, with PySide for Python-side UI; Qt6 migration tracked upstream | [FreeCAD issue #6992 Supporting Qt6/PySide6](https://github.com/FreeCAD/FreeCAD/issues/6992) | High |
| OpenModelica OMEdit | Qt (C++); build file requests `QT += network core gui webkit xml svg opengl` and `webkitwidgets`, i.e. even this Qt app embeds a web engine | [OMEdit.pro](https://github.com/OpenModelica/OMEdit/blob/master/OMEdit/OMEditGUI/OMEditGUI.pro) | High |
| Blender | Own custom UI drawn with its own GPU/OpenGL code; "no third-party toolkit"; Python used to define panels | [Blender devtalk: GUI design and implementation](https://devtalk.blender.org/t/blender-gui-design-and-implementation/13602) | High |
| COMSOL | Java (job post asks for Java/.NET platform engineers; API docs show building apps with Swing look-and-feel) | [COMSOL job post](https://www.simplyhired.se/job/BdjLsHNQTNSXidlwXUR1CAmn8oHG_GAjxfw5Bhka_L-JfpJHBxZTWQ), [COMSOL API docs](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_gui.53.11.html) | Medium-low |
| Ansys | Insufficient data on toolkit | — | — |
| Zed | GPUI: Rust, GPU-accelerated, "hybrid immediate and retained mode"; `gpui` 0.2.2 on crates.io (2026-10-30), Apache-2.0; ships a `a11y` (AccessKit) example | [gpui.rs](https://www.gpui.rs/), [Zed blog: UI at 120 FPS](https://zed.dev/blog/videogame) | High |
| Figma | C++ renderer compiled to WebAssembly (Emscripten) in the browser and to native for server-side; moved WebGL → **WebGPU** in 2025 | [Figma: Rendering powered by WebGPU](https://www.figma.com/blog/figma-rendering-powered-by-webgpu/) | High |
| VS Code | Electron; the same workbench also runs in the browser (vscode.dev) | [VS Code FAQ](https://code.visualstudio.com/docs/supporting/FAQ) (mentions Electron updates), [VS Code for the Web](https://code.visualstudio.com/docs/editor/vscode-web) | High |

### What the table says

- **Legacy engineering suites are native C++/Qt/.NET/Java because the solver and UI shared a process on Windows desktops 15–30 years ago.** The language choice followed the era, not an engineering-UX requirement. [INFERENCE]
- **The newest rebuilds go the other way.** MathWorks' reasons are explicit: one code base for Windows/Mac/Linux *and* MATLAB Online (2.8 million users last year, more than local Mac+Linux combined per the blog), a front end/back end split that also enabled the VS Code extension and language server, and Jupyter/web-app use. Figma put a C++ engine behind a web view. VS Code is Electron.
- **Cost of the move is real.** MATLAB users report sluggishness and instability after R2025a in the MathWorks Central thread ([discussion](https://www.mathworks.com/matlabcentral/discussions/general/883224-podcast-what-s-behind-the-big-change-in-the-new-matlab-desktop); anecdotal comments such as "figures taking 30 seconds to appear", "sluggish startup", "slow plotting"). MathWorks ran 2-year betas first. Lesson: budget for a long beta and a performance gate, and keep the heavy compute out of the UI process.
- **Rust-native UI is proven for code editors (Zed), not yet for engineering workbenches.** I found no shipped EMS/power-system/simulation product on GPUI, Slint, egui, iced or Xilem. [INFERENCE: absence of evidence, not proof.] GPUI Kit's README claims "Longbridge Pro" (a trading desktop app) as its production use [vendor].
- **"EE tools use other languages" answers a different question.** It's about solver language. Here the solver is Python (`ezcross-engine`, MetaLearn) and Rust (planned agent core); the UI talks to it over HTTP/WebSocket/socket, exactly the MATLAB R2025a split.

---

## 2. Rust + JS view options in 2026

### 2.1 Facts about this codebase that decide most criteria

Verified in the repo (2026-11-11):

- 34 pages, ~86k lines of non-story TS/TSX in `app/`, `components/`, `lib/`; 159 files in `components/ui`; React 19.3, Next 16.4.3, Tailwind 4, Radix, shadcn, Storybook 10 (framework `@storybook/nextjs-vite`), Vitest 5, Vite 8 already present as dev tooling.
- `@xyflow/react` in 26 files; `components/energy-system` is ~7.2k lines (editor, properties panel, tree view, drag palette, context menus, history hook, keyboard shortcuts). ECharts in 18 files, `components/charts` ~3.9k lines. three.js/r3f in 3 files.
- An agent UI already exists in the web app: `components/agent/*`, ~6.4k lines (drawer, transcript, approval/question/plan cards). ADR 0008's native chat duplicates it.
- Design uses `framer-motion` (7 files), `backdrop-blur` (3 files), Lenis JS scrolling (1 file).
- ADR 0005 measured, on the same `localhost:3000` build: Tauri 2.11 (WKWebView) vs Electron 44: Electron felt smoother scrolling chart pages (with Lenis active, which may account for the gap); Tauri 9.5 MB binary vs 288 MB; ~73 MB vs ~412 MB shell RAM at launch. Source: `docs/adr/0005-desktop-app-electron-ui-with-python-app-server.md:12`.
- Bundle reality: Python venv 1.8 GB (ADR 0008 context). A 120–180 MB Chromium is 6–10 % of the installer; not a driver.

### 2.2 Option summaries

**A. Tauri 2 (system webview via wry/tao)** — stable 2.12.5 (2026-10-21), Apache-2.0/MIT, 112.7k stars; wry 0.57.2, 5.1k stars; last push 2026-11-10.
- JS frontend of choice, Rust core; IPC is async message passing with JSON serialization; for big payloads use `tauri::ipc::Response` (raw bytes) or Channels ([docs](https://v2.tauri.app/develop/calling-rust/)). The docs warn JSON serialization of large data slows the app.
- Sidecars: `bundle.externalBin`; docs cite Python CLIs/API servers via PyInstaller ([sidecar docs](https://v2.tauri.app/develop/sidecar/)). Our `emsd` supervisor makes that unnecessary: the Tauri app is just a client of `emsd`.
- Mobile targets (iOS/Android) exist; irrelevant now.
- Auto-update: first-party updater plugin; Windows, Linux, macOS; **signature verification is mandatory and cannot be disabled**; static JSON or dynamic server ([updater](https://v2.tauri.app/plugin/updater/)).
- Signing: macOS needs an Apple Developer account for notarization ([docs](https://v2.tauri.app/distribute/sign/macos/)); Windows: since 2024 EV certificates no longer give instant SmartScreen reputation, EV and OV build it the same way ([docs](https://v2.tauri.app/distribute/sign/windows/)).
- Multiple webviews in one window exist behind the `unstable` feature ([runtime docs](https://v3.tauri.app/develop/webview-runtime/)); this would cover "slot" needs without writing a layout engine. [INFERENCE: not prototyped.]
- Remote content (e.g. a local `http://127.0.0.1:port` page) can get IPC access only through capability `remote` entries ([capabilities](https://v2.tauri.app/security/capabilities/)).
- E2E: **macOS has no WKWebView driver**; `tauri-driver` works on Windows/Linux only ([WebDriver docs](https://v2.tauri.app/develop/tests/webdriver/)). Run Playwright against the SPA in Chromium in CI; use tauri-driver for Win/Linux shell smoke tests.
- Webview matrix: Windows = WebView2 (Chromium, self-updating, preinstalled on Windows 11); macOS/iOS = WKWebView; Linux = webkit2gtk ([webview versions](https://v2.tauri.app/reference/webview-versions/)).
- Known pain: Linux WebKitGTK blank windows/flicker with NVIDIA/DMABUF ([Tauri Linux graphics](https://v2.tauri.app/develop/debug/linux-graphics/)); macOS 26 WKWebView intermittently stops presenting frames while DOM and accessibility tree stay live, reported on a production app using framer-motion enter animations and `backdrop-filter: blur()` ([wry#1848](https://github.com/tauri-apps/wry/issues/1848), wry 0.55.1/tauri 2.11.5; open when I read it, root cause unknown). Anecdotal jitter reports also exist ([Babylon.js forum](https://forum.babylonjs.com/t/performance-between-safari-and-wkwebview-tauri/60811)).

**B. Tauri 3 alpha with CEF runtime** — `tauri 3.0.0-alpha.6` and `tauri-runtime-cef 3.0.0-alpha.7`, both 2026-11-06; requires Rust 1.95+; npm under `@next` tag; community plugins must be ported ([migration guide](https://v3.tauri.app/start/migrate/from-tauri-2/), [CEF guide](https://v3.tauri.app/develop/cef/)).
- CEF "embeds a full Chromium browser": identical Chromium on Windows/macOS/Linux; Chrome DevTools Protocol, Chromium sandbox/permissions available from Rust. Costs per the docs: bundles "hundreds of megabytes larger", more memory, desktop only (mobile stays on wry), first build downloads ~1 GB CEF distribution and needs CMake+Ninja on Windows/macOS; the app is a single executable that also serves as renderer/GPU/utility helper; macOS signing needs extra Chromium entitlements (handled by the CLI).
- Runtime is selected in code: `tauri::Builder::default().runtime(tauri_runtime_wry::Wry::default())` vs `...runtime(tauri_runtime_cef::Cef::default())`; "swapping wry for CEF is a change to Cargo.toml and to the runtime call" ([webview runtime guide](https://v3.tauri.app/develop/webview-runtime/), [PR #15985](https://github.com/tauri-apps/tauri/pull/15985)).
- `cef-rs` (`tauri-apps/cef-rs`, 490 stars, Apache-2.0/MIT) supports x86_64 and ARM64 on Linux, macOS, Windows ([README](https://github.com/tauri-apps/cef-rs/)).
- Maturity: alpha; API "may still change before the stable release"; third-party summary says same ([AICrier digest](https://aicrier.com/post/zj1civgt6maeri2wom7p), secondary source). Insufficient data on a stable date.
- Effect for this repo: fixes the Linux WebKitGTK problem and the WKWebView compositing risk, and lets Playwright/Chromium tests match the shipped renderer. Costs: build time, alpha churn.

**C. wry/tao used directly (ADR 0008 variant)** — you own windowing, menus, tray, updater and packaging. wry README: `build_as_child` works on macOS, Windows and **Linux X11 only**; on Linux with winit you must call `gtk::init` and pump the GTK loop yourself; Wayland needs `build_gtk` with `tao` ([wry README](https://github.com/tauri-apps/wry)). So ADR 0008's winit+wgpu+child-webview design cannot extend to Wayland without rework. Verdict: strictly more work than Tauri for no feature gain, unless you need the wgpu surface.

**D. Electron 45.3.0 (2026-11-10) + Rust** — MIT, 123.9k stars. Consistent Chromium on all OSes; mature packaging/signing/update; built-in `autoUpdater` is Squirrel-based, with a serverless static-storage flow ([Electron updates](https://www.electronjs.org/docs/latest/tutorial/updates)). Rust in the same process via `napi-rs` (Node-API; 8.0k stars; one binary spans compatible Node versions; [napi.rs](https://napi.rs/)), but the cleaner fit here is the daemon (`emsd`) with Electron as a thin socket client. Measured idle footprint is much higher than Tauri (third-party numbers: 287 MB vs 3.9 MB on disk, ~85 MB vs ~64 MB idle for an empty window; [vipertecpro, 2026](https://vipertecpro.com/blog/tauri-vs-electron-2026); real-app numbers differ widely between sources, and ADR 0005 measured 288 MB vs 9.5 MB and ~412 MB vs ~73 MB for this repo). Fallback of choice if the CEF alpha is not ready when Windows/Linux builds are needed. Rust ownership is weaker (Node main process).

**E. Dioxus 0.7.10 (2026-07-30), 39.7k stars** — UI is written in Rust (RSX), not JS; desktop renders in wry (system webview), so it inherits all webview issues; the new "Dioxus Native" renderer is Blitz, which is explicitly "beta", renders HTML/CSS with Vello/wgpu and has "no bindings for other languages (JavaScript…)" ([Dioxus 0.7 notes](https://github.com/DioxusLabs/dioxus/releases/tag/v0.7.0), [Blitz README](https://github.com/DioxusLabs/blitz)). Zero reuse of 414 React components, ECharts or xyflow. Reject.

**F. All-native Rust** (for comparison)

| Toolkit | Version / maturity | Data tables, docking, charts | Accessibility | Fit |
|---|---|---|---|---|
| GPUI + GPUI Kit (longbridge) | GPUI 0.2.2 (Zed, Apache-2.0); GPUI Kit v0.9.1 (2026-11-09, Apache-2.0, 20.3k stars), pre-1.0 with weekly releases | README [vendor]: virtual data tables "hundreds of thousands of rows", serializable dock layout, built-in charts, code editor, WASM target | AccessKit built into the interaction layer [vendor]; GPUI ships an `a11y` example | Most credible native option; no node-graph editor found in its README (a code search for "graph node" returned 61 raw hits I did not triage), no ECharts-class chart set |
| Slint 1.18.1 | Own DSL; licences: royalty-free (proprietary), GPLv3, commercial | Not evaluated: insufficient data | Insufficient data | Not a JS/React path |
| egui 0.37 (+`egui_plot`, 491 stars) | Immediate mode, 32k stars | Plotting yes; docking and rich tables via third parties [INFERENCE] | AccessKit on Windows/macOS; web is canvas with an "experimental built-in screen reader" ([README](https://github.com/emilk/egui)) | Good for tools/debug views |
| iced 0.14.0 | README: "currently experimental software" | — | — | No |
| Xilem 0.4.0 / Masonry | README: "experimental" | — | AccessKit-centred | No |
| Makepad | 7.3k stars, no GitHub releases | — | — | No |

Common cost for F: no React/ECharts/xyflow reuse; custom text input/IME (this product ships a Vietnamese font, `Be Vietnam Pro`, so composition input matters [INFERENCE]); the existing `emswin` has no AccessKit dependency (verified in `desktop/emswin/Cargo.toml`: bytemuck, glyphon, libc, pollster, proto, serde_json, wgpu, winit).

### 2.3 Criteria matrix (A = Tauri 2/wry, B = Tauri 3/CEF, C = wry+winit as in ADR 0008, D = Electron, F = GPUI Kit)

| Criterion | A | B | C (ADR 0008) | D | F |
|---|---|---|---|---|---|
| Dev speed / reuse of 414 components + design system | High | High | High for pages, low for shell (custom layout, no CSS) | High | Low (rewrite; ADR says 6–9 months) |
| ECharts + xyflow reuse | Full | Full | Full inside slots | Full | None |
| Large time series (8,760 × N; multi-year) | Good if WebGL/Canvas charts + decimation; GPU path varies by OS webview | Same Chromium everywhere | Same as A | Same as B | Fast table scrolling claimed [vendor]; charts immature |
| Accessibility | Browser a11y tree (WKWebView exposes it; wry#1848 shows it live) | Chromium a11y | Native chrome has none; slots have web a11y | Chromium a11y | AccessKit [vendor], young |
| Cross-platform | mac/Win/Linux (+mobile); Linux webkit2gtk quirks | mac/Win/Linux desktop | macOS only in practice (Linux X11 only for child views, Wayland unsolved) | mac/Win/Linux | mac/Win/Linux |
| Webview inconsistency | **Yes**: WKWebView / WebView2 / WebKitGTK | **No**: one Chromium | Yes (WKWebView) | **No** | n/a |
| Bundle size | Smallest | +hundreds of MB | Small shell + Node + Next | +~120–180 MB | Small |
| Auto-update | First-party plugin, mandatory signature | Same plugin | Build your own (daemon has drain-and-upgrade) | autoUpdater/Squirrel, electron-updater | Build your own |
| Code signing | Documented per OS | Same + Chromium entitlements | Manual | Mature | Manual |
| E2E | No WKWebView driver on macOS | Chromium/CDP available | Same as A | Playwright can drive Electron | Custom headless harness [vendor] |
| Risk | WKWebView bugs; Linux | Alpha | Highest (all custom) | Memory/size; weaker Rust story | Pre-1.0, rewrite |

### 2.4 Performance for time-series (applies to every web option)

- 8,760 points × 8 bytes = 70 KB per series; 10 years hourly = 87,600 points = 0.7 MB per series. Raw volume is not a problem; **JSON encoding, main-thread parsing and per-point DOM/Canvas cost are**. [INFERENCE from arithmetic]
- ECharts 6.1.0 (Apache-2.0, 67.7k stars): line series support `sampling: 'lttb'` and `'minmax'` in source (`src/processor/dataSample.ts`), and a `large` mode; Canvas renderer is the documented choice for large element counts ([handbook](https://echarts.apache.org/handbook/en/best-practices/canvas-vs-svg/)). ADR 0005 notes the repo imports ECharts in full with no downsampling or dirty-rect rendering: a shell-independent fix.
- uPlot (MIT, 10.6k stars): "166,650 data points in 25 ms" cold start on Canvas 2D [vendor] ([README](https://github.com/leeoniya/uPlot)); candidate for dense multi-series timelines with synced cursors.
- Glide Data Grid (MIT, 5.4k): canvas grid for "millions of rows" [vendor] ([README](https://github.com/glideapps/glide-data-grid)).
- Perspective (Apache-2.0, 11.4k): WebAssembly streaming query engine (C++), runs in browser or server-side in Python/Node/Rust, uses Arrow [vendor] ([README](https://github.com/perspective-dev/perspective)); good for pivot/explore of results.
- Rules: send results as binary (typed arrays or Arrow IPC) for ≥1 MB payloads; decimate server-side per zoom range (min/max or LTTB) and re-query on `dataZoom`; parse and decimate in a Web Worker; WebGL heatmaps for hour×day grids. In Tauri, use `ipc::Response`/Channels if data comes through the Rust core instead of FastAPI HTTP.
- WebGPU: Safari 26 shipped it ([WebKit blog](https://webkit.org/blog/17333/webkit-features-in-safari-26-0/)); on Linux it only appears for the WPE test browser in 2026-11 in Can I WebView ([caniwebview](https://caniwebview.com/features/web-feature-webgpu/)). So do not make WebGPU a dependency of the shared UI; use WebGL (MATLAB made the same call, §1).

---

## 3. Should Next.js stay? How to share one UI

### 3.1 Evidence from the repo

- Next 16.4.3 with `output: 'standalone'`; only **one route handler** (`app/api/auth/[...nextauth]/route.ts`) and `proxy.ts` (auth gate for `/dashboard` and `/environments`).
- 34 pages; 310 files with `'use client'`; 0 `'use server'`; 24 of 34 `page.tsx` have no `'use client'`, but they mostly do `await auth()` (9 pages + `app/(dashboard)/layout.tsx`) and render client components; sampled page `forecasting/[taskId]/page.tsx` is `'use client'` and fetches from FastAPI with `session.user.accessToken`. Data is not fetched by the server. **SSR gives nothing behind the login.**
- 81 files import from `next/*` or `next-auth`: `next/navigation` 40, `next-auth/react` 30, `next/link` 12, `next/dynamic` 2, `next/image` 1, `next-themes` 4. No `next/headers`, `next/server` or `next/font` in app code.
- Next static export docs list unsupported features: dynamic routes without `generateStaticParams`, route handlers relying on request cookies, rewrites, **redirects**, **headers**, **proxy**, ISR, Server Actions, default image optimization ([Next docs](https://nextjs.org/docs/app/guides/static-exports)). This repo uses redirects (≈10 legacy rules), CSP headers, the proxy, the next-auth handler and 7 dynamic `[id]` routes. Tauri's own Next.js guide: "Use static exports… Tauri doesn't support server-based solutions" ([Tauri Next.js guide](https://v2.tauri.app/start/frontend/nextjs/)).
- ADR 0008 consequence: shipping Node (+~50 MB), `next start` supervised by `emsd`, and the Auth.js cookie handoff (`GET /api/auth/csrf` + credentials callback) which the ADR itself lists as one of two integration risks.

### 3.2 Options

| Option | What changes | Pros | Cons |
|---|---|---|---|
| 1. Keep Next + run `next start` in the desktop bundle (ADR 0008) | Nothing in frontend | No frontend work | Node in bundle; cookie handoff; Next's server in the loop on every launch; no Windows story without Node packaging |
| 2. Next static export for the authed app | Remove proxy/route handler/redirects/headers; add `generateStaticParams` or move ids to query/hash; replace server `auth()` | Stays on one framework | Fights the framework on 5 unsupported features; still a Next build with a client router |
| 3. **Vite SPA for the authed app; Next only for marketing/docs** (recommended) | Router + auth adapter; 81 files touched; `components/` unchanged | Works identically on web and desktop; Vite 8 + React plugin + Vitest + Storybook already in the repo; deploy as static files behind nginx or from the Rust shell | Lose Next conveniences (image, route-level code splitting becomes explicit); marketing lives in a second app |

Tauri's frontend guides cover Vite among others ([Tauri frontend configuration](https://v2.tauri.app/start/frontend/nextjs/) sidebar lists Leptos, Next.js, Nuxt, Qwik, SvelteKit, Trunk, Vite).

### 3.3 Recommended structure [INFERENCE for the file layout]

```
packages/ui        design tokens (globals.css), components/ui, charts, energy-system, agent UI
apps/app           Vite SPA: the authed workbench (web + desktop)
apps/site          Next: marketing, docs, login landing (web only)
desktop/           Rust workspace: emsd, proto, ems-shell (Tauri)
```

- **Platform adapter** in the SPA: one `platform` interface with `web` and `tauri` implementations for runtime info (API base URL, WS URL), file open/save dialogs, notifications, "open in OS", backend service status, window controls. Web falls back to browser APIs. Detect desktop at startup, not per component.
- **Auth**: SPA logs in against FastAPI (`POST /api/v1/auth/login`) and keeps the JWT in memory plus a refresh mechanism; on desktop the shell asks `emsd` for the JWT it already obtains (ADR 0008 Identity step 1), so there is no login screen and no Auth.js cookie. This removes ADR 0008 risk #2.
- **API base URL** comes from the platform adapter (web: same origin; desktop: `http://127.0.0.1:<port>` chosen by `emsd`); the CSP `connect-src` in `next.config.mjs` must be re-expressed for the SPA host (Tauri CSP).
- **Agent chat**: reuse the existing React agent UI (6.4k lines) against `ezc-server` over WebSocket exactly as the web does; `emsd` keeps supervising `ezc-server`. Native approval notification when the window is closed can still come from `emsd` (OS notification via the shell). This deletes `emswin/src/chat.rs`, `composer.rs`, `dialog.rs`.
- **Router**: TanStack Router or React Router in SPA mode (not evaluated in depth; the repo already uses TanStack Query and TanStack Form). Replace `next/navigation` (40 files) and `next/link` (12) with a thin `@/lib/nav` module first, then swap the implementation.
- **Estimate**: 2–3 person-weeks for the SPA extraction including the 7 dynamic routes, redirects and the auth swap [INFERENCE from counts].

---

## 4. Engineering-app UX patterns (what to adopt, what the repo already has)

| Pattern | Best-practice reference | Libraries / approach (version, licence, maturity) | In repo today | Gap |
|---|---|---|---|---|
| **Dockable workbench** (panels, tabs, floating, pop-out) | MATLAB's R2025a desktop moved to customizable rails and side panels plus tabbed figures ([MATLAB blog](https://blogs.mathworks.com/matlab/2025/05/16/whats-with-all-the-big-changes-in-r2025a/)); PowerFactory: "tabbed windows and flexible layout" ([DIgSILENT](https://www.digsilent.de/en/general-software-information.html)) | **dockview 8.9.0** (2026-11-08; core/react packages MIT; zero dependencies; floating panels and pop-out windows; [site](https://dockview.dev/)); FlexLayout (MIT, 1.4k stars); GoldenLayout (MIT, 6.7k). Persist layouts as JSON per workspace, with "reset layout" | `components/energy-system/editor-dock.tsx` (fixed dock) | No generic workbench shell; pop-out under Tauri needs a window-open bridge [INFERENCE: not tested] |
| **Property inspector** | Selection-driven, schema-driven form; show units, defaults, validation and "modified" markers inline | Generate forms from backend Pydantic/OpenAPI + zod; `@tanstack/react-form` already present | `properties-panel.tsx`, `edge-properties-panel.tsx` | Multi-select common-field editing; unify with a command history (below) |
| **Command palette** | [VS Code UX guideline: Command Palette](https://code.visualstudio.com/api/ux-guidelines/command-palette) | `cmdk` 1.1.1 (MIT, 13.1k, last push 2025-10) already used | `components/command-palette/*`, `app/command-menu.tsx` | Make a **command registry** the single source for menus, shortcuts, palette and agent tools, so the AI agent invokes the same commands users see [INFERENCE] |
| **Model tree** | Tree with sync'd selection across tree ↔ canvas ↔ inspector | Virtualize with TanStack Virtual (7.2k, MIT); one selection store | `network-tree-view.tsx` | Virtualization at scale; shared selection model |
| **Multi-document tabs** | Each environment/experiment/run = a document with dirty state, own undo stack, session restore | Tabs in the dockview shell; `emsd` already has `restore.json` for sessions | Per-page navigation only | Document model + restore of open tabs on relaunch |
| **Results workbench** | Linked views: shared time-range brush and cursor across charts; run-vs-run comparison; export; report designer (PowerFactory has an integrated Report Designer and script editor, per DIgSILENT page above) | ECharts `connect` for linked axes; uPlot for dense synced timelines; Perspective for pivots | Comparison pages, `components/charts` | Linked cursor/brush; export (CSV/Parquet/PNG/PDF); decimation |
| **Keyboard-first** | Every command bound and discoverable; palette shows shortcuts | `react-hotkeys-hook` 5.3.3 is a dependency but I found 0 imports; editor uses custom `use-editor-keyboard-shortcuts.ts` | Editor only | Global keymap tied to the command registry; remove the unused dep or use it |
| **Dense data tables** | Virtualized, sortable, resizable, column-pinned, copy/paste, inline edit | TanStack Table 8 (28.6k, MIT) + TanStack Virtual for headless; Glide Data Grid (canvas, millions of rows [vendor]); AG Grid has Community and Enterprise editions (GitHub licence field reads NOASSERTION; verify before use) | `components/ui` tables (not audited) | Pick one grid for datasets/schedules/time-series tables |
| **Units** | Canonical SI in the store/API, a user-selectable display system (kW/MW/GW, kWh/MWh, €/MWh), explicit power-vs-energy typing; strict input parsing that echoes the interpretation. Cautionary example: LTspice treats `m` as milli and `MEG` as mega, case-insensitive, and silently ignores trailing text ("5V", "5Volts" and "5" are equal) ([Wikipedia: number conventions](https://en.wikipedia.org/wiki/LTspice)) | Backend: Pint (BSD-ish, 2.8k; GitHub licence NOASSERTION); TS: mathjs units (Apache-2.0, 15.1k); Rust core: `uom` (Apache-2.0/MIT, 1.3k, last push 2026-04) | `lib/formatters.ts` | A `Quantity` type at API boundary + one formatter; no unit math scattered in components |
| **Undo/redo** | Per-document command history covering inspector edits, canvas edits and **agent edits as one undoable transaction** | `zustand` 5 present; `zundo` 2.x is in `package.json` but I found no imports; the real implementation is `use-canvas-history.ts` | Canvas history in the environment editor | Extend to inspector/asset-form edits and tag agent-originated changes |
| **Scripting console** | MATLAB Command Window equivalent: a Python/IPython kernel next to the engine; same kernel serves the agent and notebooks | xterm.js 21.3k (MIT) + PTY to `python -i`/IPython supervised by `emsd`; or Jupyter kernel protocol (JupyterLab 15.4k, BSD-3); Monaco 47k (MIT) for the editor; Pyodide (14.9k, MPL-2.0) only for light client-side scripts because it cannot load the PyTorch/engine stack [INFERENCE] | None found | Desktop: single trusted local user, so arbitrary-code console is acceptable; for multi-user web it must be sandboxed or disabled [INFERENCE] |
| **Notebooks** | Reactive, git-friendly notebooks next to results (MATLAB Live Editor analogue) | marimo (Apache-2.0, 23.5k): "reactive Python notebook that's reproducible, git-friendly, and deployable as scripts or apps" [vendor]; JupyterLab as the conservative option | None | Optional phase; marimo as a supervised sidecar panel is the cheapest path [INFERENCE] |
| **Accessibility, theming** | Web a11y tree is free in a webview; Storybook a11y addon already installed | Keep `@storybook/addon-a11y`, Radix primitives | Present | Do not draw core chrome natively (no AccessKit in current `emswin`) |

Notes:
- **Keep layout, theme and tokens in one place.** The same `globals.css` tokens drive web and desktop; ADR 0008's generated `theme.rs` is only needed if native chrome survives.
- **Avoid known WKWebView triggers in scroll containers** until the gate passes: `backdrop-filter` and enter animations on content swapped in scroll panels (wry#1848); the Lenis JS scroll layer (ADR 0005 flagged it as the likely cause of the Tauri/Electron gap).

---

## 5. ADR 0008: keep, change to Tauri, or other

### 5.1 What ADR 0008 gets right (keep)

- Daemon/client split (`emsd`/`proto`): the agent and long runs survive window quit/crash/update; a second client can speak the same socket.
- Backend stack unchanged and supervised (Postgres, Redis, FastAPI, Celery, `ezc-server`); ADR 0005's SQLite rewrite stays rejected.
- Identity via daemon login + Keychain.

### 5.2 What I would change

| ADR 0008 element | Problem | Replacement |
|---|---|---|
| `emswin`: winit + wgpu + glyphon, hand-drawn sidebar/chat | macOS-only (Metal), no layout engine/CSS, no AccessKit dependency, hand-rolled text input/IME/selection (this product ships a Vietnamese font), duplicate of the 6.4k-line React agent UI; its own plan prototype is "example data… no result is calculated" | Tauri shell (`ems-shell` crate) loading the SPA; reuse `proto` for the socket client |
| WKWebView slots as child views over a wgpu surface | A child `WKWebView` always paints above the wgpu layer, so native overlays must sit outside the slot (ADR text); wry child views are X11-only on Linux; slot bounds/HiDPI/hide-show handled by hand | One webview per window (or Tauri's `unstable` multiwebview) |
| `next start` under Node supervised by `emsd` + Auth.js cookie handoff | +~50 MB, one more process, ADR-listed integration risk | SPA from static files + JWT from `emsd` |
| Native chat as the first native page | Divergent code paths for the most-changing UI | Reuse the React agent UI; keep `emsd`'s dialog bridge only for notifications when the window is closed |
| Plan-view prototype in wgpu | A second renderer to maintain | Do planning/site views in the web UI (three.js/r3f already in the repo, xyflow editor already 7k lines) |
| macOS-only installer assumptions | Owner targets web + desktop; Windows needs a Redis answer: Redis has no official Windows build, Redis docs point to Memurai or WSL2 ([Redis on Windows](https://redis.io/docs/latest/operate/oss_and_stack/install/archive/install-redis/install-redis-on-windows/)) | Keep macOS first; plan Windows with Memurai/embedded alternative or reduce Redis use (`core/cache.py`, `ws_ticket.py`, Celery broker) — backend decision, not UI |

### 5.3 Ranked options for THIS repo

1. **Tauri shell + `emsd` + one SPA, renderer chosen by a gate (wry now, CEF/Electron if the gate fails).** Effort 7–9 person-weeks. Preserves 100 % of React/ECharts/xyflow, Rust owns shell/daemon/agent core, web and desktop share one UI, signing and updating are documented. Trade-offs: system-webview inconsistency; Tauri 3 CEF is alpha; SPA conversion work; no WKWebView E2E on macOS.
2. **Electron shell + `emsd` + the same SPA.** Effort similar or slightly lower; Chromium everywhere; best-trodden packaging/update path; measured smoother on this repo's chart pages in ADR 0005 (Lenis caveat). Trade-offs: ~120–180 MB more, higher RAM, Rust is a daemon not an in-process runtime. Choose it if the gate shows wry/CEF problems and a Windows/Linux build is needed before Tauri 3 stabilizes.
3. **Keep ADR 0008 as written.** Effort 6–9 weeks to macOS parity (README phases 1–4), but every later platform, accessibility, text-input and overlay requirement is custom work on a renderer with a 7k-line base. Only defensible if a native (non-web) chat and Tern-style feel are the product goal.
4. **GPUI Kit for selected panels later.** Re-evaluate in 6–12 months; today's gap is node-graph editing and chart depth, and it is pre-1.0.
5. **Dioxus / Slint / egui / iced / Xilem / Makepad.** No React reuse; reject for this codebase.

### 5.4 Plan and gate

| Step | Scope | Estimate [INFERENCE] |
|---|---|---|
| 0 | **Renderer gate** (2 days): one SPA build (or the current Next build) in Tauri 2/wry, Tauri 3/CEF alpha, Electron 45 on macOS 26 and Windows 11. Pages: forecasting result with 8,760 × 12 series and a 10-year dataset, environment editor with ~200 xyflow nodes, a scroll-heavy page with framer-motion + blur. Pass: p95 frame time < 16.7 ms during scroll/zoom; no frozen frames in a 30-minute soak (wry#1848 pattern); memory and cold start recorded. Also remove Lenis from the app shell first | 0.5 week |
| 1 | ADR 0008 phases 1–2 unchanged: `ezc-server` worker, supervisor (`emsd`) | 3 weeks (README estimates) |
| 2 | SPA extraction (§3.3): router/auth/platform adapters, 7 dynamic routes, redirects, CSP | 2–3 weeks |
| 3 | `ems-shell` (Tauri): socket client via `proto`, runtime info, JWT handoff, window state, menus, notifications; delete `emswin` chat/composer/dialog; keep `emsd` unchanged | 1 week |
| 4 | Packaging: split a small app payload from the 1.8 GB runtime pack (venv/Postgres/Redis) and update the runtime pack independently through `emsd`; Tauri updater with mandatory signature for the app; Apple notarization; Windows certificate (OV/EV build SmartScreen reputation alike since 2024) | 1–2 weeks |
| 5 | Workbench UX (dockview shell, command registry, linked results, units type) | open-ended, incremental |

### 5.5 Risks

1. **WKWebView compositing/scroll quality on macOS 26** (wry#1848, ADR 0005 measurement). Mitigation: gate; CEF or Electron fallback; avoid blur/animations in scroll containers.
2. **Tauri 3 alpha churn**: plugin ecosystem must be ported; CEF first build downloads ~1 GB; Rust 1.95 required. Mitigation: stay on Tauri 2.12 stable unless the gate fails; the runtime switch is localized to `Cargo.toml` and one builder call.
3. **Linux**: WebKitGTK GPU issues (Tauri doc) → CEF or Electron for Linux; Windows desktop needs a Redis solution.
4. **Conversion regressions** in auth and routing (81 files). Mitigation: land the platform/nav adapters while still on Next, then swap the implementation; keep Playwright e2e running on the SPA in Chromium.
5. **No WKWebView WebDriver on macOS** → rely on Chromium-based Playwright for UI tests, and a small manual/AppleScript smoke test for the shell.
6. **Bundle updates**: Tauri's updater ships whole artifacts; with a 1.8 GB venv, you must separate runtime packs from the app [INFERENCE].
7. **Owner's Rust-native aspiration**: keep the `emsd` protocol UI-agnostic so a GPUI client for a single panel can be added later without redoing the stack.

---

## Sources

MATLAB / MathWorks
- https://blogs.mathworks.com/matlab/2025/05/16/whats-with-all-the-big-changes-in-r2025a/ — first-party rationale for the Java → JavaScript/HTML rebuild, front end/back end split, MATLAB Online scale.
- https://blogs.mathworks.com/graphics-and-apps/2025/10/20/webgl-matlabs-new-graphics-rendering-system/ — WebGL as default renderer in R2025a, crash reduction claims.
- https://www.mathworks.com/products/matlab/app-designer/java-swing-alternatives.html — Java Swing/ActiveX apps unsupported from R2025a.
- https://www.mathworks.com/matlabcentral/discussions/general/883224-podcast-what-s-behind-the-big-change-in-the-new-matlab-desktop — user feedback on sluggishness after the move (anecdotal).

Engineering tools
- https://jobs.digsilent.de/jobposting/aafcf7111151e56ef3de37f5a78822d5bb8d3db1 — PowerFactory UI developer posting: C++, Qt desirable, MS Windows application.
- https://www.digsilent.de/en/general-software-information.html — PowerFactory features: tabbed windows, script editor, Report Designer, Windows 64-bit.
- https://www.pscad.com/knowledge-base/article/753 — PSCAD prerequisites: .NET Framework, VC++ redistributables.
- https://en.wikipedia.org/wiki/LTspice — LTspice history, platforms, scale-factor number conventions.
- https://www.electrondepot.com/electrodesign/ltspice-tools-used-for-its-creation-799594- — speculation about LTspice's implementation language (low confidence).
- https://forum.kicad.info/t/what-is-the-future-of-wxwidgets/25068 — KiCad and wxWidgets.
- https://github.com/FreeCAD/FreeCAD/issues/6992 — FreeCAD Qt6/PySide6 migration.
- https://github.com/OpenModelica/OMEdit/blob/master/OMEdit/OMEditGUI/OMEditGUI.pro — OMEdit Qt modules including webkit.
- https://devtalk.blender.org/t/blender-gui-design-and-implementation/13602 — Blender draws its own UI, no third-party toolkit.
- https://www.simplyhired.se/job/BdjLsHNQTNSXidlwXUR1CAmn8oHG_GAjxfw5Bhka_L-JfpJHBxZTWQ and https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_gui.53.11.html — COMSOL Java/.NET engineers; Swing in API docs.
- https://www.gpui.rs/ and https://zed.dev/blog/videogame — GPUI description and rationale.
- https://www.figma.com/blog/figma-rendering-powered-by-webgpu/ — Figma C++/Wasm renderer, WebGL → WebGPU.
- https://code.visualstudio.com/docs/supporting/FAQ and https://code.visualstudio.com/docs/editor/vscode-web — VS Code on Electron and in the browser.

Tauri / Electron / Rust UI
- https://v3.tauri.app/start/migrate/from-tauri-2/ — Tauri 3 alpha: runtime crates, CEF new in 3.0, Rust 1.95.
- https://v3.tauri.app/develop/webview-runtime/ — runtime selection, `unstable` multiwebview, runtime crate features.
- https://v3.tauri.app/develop/cef/ — CEF runtime: consistency, size/memory/build costs, desktop-only, entry point.
- https://github.com/tauri-apps/tauri/pull/15985 — decoupling wry/CEF runtimes from `tauri`.
- https://github.com/tauri-apps/cef-rs/ — cef-rs targets.
- https://aicrier.com/post/zj1civgt6maeri2wom7p — secondary summary of the Tauri 3 alpha CEF trade-offs.
- https://v2.tauri.app/reference/webview-versions/ — WebView2 / WKWebView / webkit2gtk by platform.
- https://v2.tauri.app/develop/calling-rust/ — IPC JSON serialization cost, `ipc::Response`, Channels.
- https://v2.tauri.app/develop/sidecar/ — external binaries (Python via PyInstaller).
- https://v2.tauri.app/plugin/updater/ — updater platforms, mandatory signatures.
- https://v2.tauri.app/distribute/sign/macos/ and https://v2.tauri.app/distribute/sign/windows/ — signing requirements, SmartScreen note.
- https://v2.tauri.app/start/frontend/nextjs/ — Next.js requires static export in Tauri.
- https://v2.tauri.app/develop/debug/linux-graphics/ — WebKitGTK graphics problems.
- https://v2.tauri.app/develop/tests/webdriver/ — no WKWebView driver on macOS.
- https://v2.tauri.app/security/capabilities/ — capabilities and remote API access.
- https://github.com/tauri-apps/wry — wry README: child webviews, Linux X11-only, GTK requirement.
- https://github.com/tauri-apps/wry/issues/1848 — WKWebView stops presenting frames on macOS 26.
- https://forum.babylonjs.com/t/performance-between-safari-and-wkwebview-tauri/60811 — anecdotal WKWebView jitter vs Safari.
- https://vipertecpro.com/blog/tauri-vs-electron-2026 — third-party Tauri 2.12 vs Electron 44.5 measurements.
- https://www.electronjs.org/docs/latest/tutorial/updates — Electron update mechanisms.
- https://napi.rs/ — napi-rs Node-API support.
- https://github.com/DioxusLabs/dioxus/releases/tag/v0.7.0 and https://github.com/DioxusLabs/blitz — Dioxus 0.7, Dioxus Native/Blitz beta, no JS bindings.
- https://github.com/longbridge/gpui-kit — GPUI Kit features and licence (vendor claims).
- https://github.com/emilk/egui — egui accessibility via AccessKit.
- https://github.com/slint-ui/slint, https://github.com/iced-rs/iced, https://github.com/linebender/xilem, https://github.com/makepad/makepad — status/licence lines read from READMEs/API.

Web stack / data / UX
- https://nextjs.org/docs/app/guides/static-exports — features unsupported by static export.
- https://caniwebview.com/features/web-feature-webgpu/ and https://webkit.org/blog/17333/webkit-features-in-safari-26-0/ — WebGPU availability by webview.
- https://echarts.apache.org/handbook/en/best-practices/canvas-vs-svg/ and https://github.com/apache/echarts/blob/master/src/processor/dataSample.ts — Canvas for large charts; `lttb`/`minmax` sampling in source.
- https://github.com/leeoniya/uPlot, https://github.com/glideapps/glide-data-grid, https://github.com/perspective-dev/perspective — chart/grid/analytics libraries (vendor claims).
- https://dockview.dev/ and https://github.com/dockview/dockview — docking layout manager and package licences (MIT).
- https://code.visualstudio.com/api/ux-guidelines/command-palette — command palette guidance.
- https://github.com/marimo-team/marimo — reactive notebook.
- https://redis.io/docs/latest/operate/oss_and_stack/install/archive/install-redis/install-redis-on-windows/ — Redis on Windows via Memurai/WSL.

Repo files read
- `docs/adr/0008-desktop-app-native-daemon-hybrid-window.md`, `docs/adr/0005-desktop-app-electron-ui-with-python-app-server.md`, `desktop/README.md`, `desktop/emswin/Cargo.toml`, `frontend/package.json`, `frontend/next.config.mjs`, `frontend/proxy.ts`, `frontend/app/(dashboard)/forecasting/[taskId]/page.tsx`.
