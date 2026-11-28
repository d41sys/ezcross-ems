# D2 — Native desktop UI toolkits for ezcross-ems (Qt 6, Avalonia, MAUI, WPF/WinUI 3, Flutter, Compose Multiplatform, JavaFX, Slint, GPUI Kit, egui, iced, Dioxus Native, Xilem, Makepad)

Research date: 2026-11-11. Marks: **[vendor]** = claim by the toolkit's own vendor/maintainer; **[INFERENCE]** = my reasoning, not an observed fact; "insufficient data" = I looked and found no primary source. Star counts, versions and dates come from GitHub/PyPI/pub.dev/NuGet/Maven on 2026-11-11 unless a link says otherwise. `web_search` was rate-limited for the whole session; every source was read directly (pages, `gh api`, package registries, the public Qt Jira, Wayback).

Structure: §1 bottom line · §2 repo facts used · §3 matrix · §4 per-toolkit verdicts · §5 effort model · §6 notable apps · §7 when a native toolkit is the right call · §8 spikes that would change my mind · Appendices A–D = full per-toolkit evidence (14-point structure; written by four research sub-agents, merged unedited): A Qt, B .NET + JavaFX, C Flutter + Compose, D Rust-native.

---

## 1. Bottom line (10 points)

1. **No native toolkit reuses any of the existing UI.** 414 React components, the shadcn/Radix layer (159 files in `components/ui`), ECharts (20 files) and the xyflow editor (26 files) cannot run in Qt, Avalonia, Flutter, Compose, JavaFX or any Rust toolkit. Every native option means a rewrite of ~90k lines of TS/TSX and **loses the web target** unless two UIs are kept. The only reuse path is a webview island, which is Tauri's architecture with a different host (Qt WebEngine, Avalonia `NativeWebView`, `gpui-webview`, `webview_flutter`).
2. **Rewrite cost is roughly 70–160 person-weeks for the viable options, against 7–9 for the recommended Tauri/SPA path in `docs/research/platform/ui-stack.md`** (§5 shows the arithmetic). Among the five viable toolkits the choice moves the total by about ±30 %; the 34 pages are the dominant cost in every one of them.
3. **Only five toolkits run on macOS, Windows and Linux with a plausible ecosystem**: Qt 6.12 LTS, Avalonia 12.1, Flutter 3.47, Compose Multiplatform 1.12 (JVM), and (younger) GPUI Kit 0.9 / egui 0.37. MAUI desktop is Windows + Mac Catalyst only, no Linux; WPF and WinUI 3 are Windows-only. JavaFX 27 runs everywhere but has the thinnest ecosystem of the cross-platform group.
4. **The hardest requirement to meet natively is R4 (charts), not R1.** No native stack ships an ECharts-class chart with dataZoom, brush, heatmap, linked tooltips and export. Best free interactive options: pyqtgraph (MIT, Python/PySide6 only), ScottPlot 5 (MIT, Avalonia control, "millions of points" for Signal plots [vendor]), egui_plot (200k points at 3.5 ms/frame after PR #260), Koala Plot (Compose, heatmaps + zoom, 0.x). Qt Graphs is GPL-3-only, QML-only, has no heatmap and has open CPU-regression issues (QTBUG-139252). Windows-only SciChart/LightningChart are the only vendor-documented "10⁹ points" options and neither has a native macOS .NET control.
5. **The node editor (R1) is solvable in Qt and WPF, partially in Avalonia/Flutter/egui/Slint, and not in Compose/GPUI/iced/Xilem.** Qt: QtNodes (BSD-3, 3.7k★) and QGraphicsView, with OpenModelica OMEdit and the PySide6 power-system tool VeraGrid as production evidence. WPF: Nodify (2.0k★). None reaches xyflow (39.0k★, MIT) in minimap, validation hooks, edge routing and ecosystem.
6. **Licensing traps are real and specific**: Qt Graphs/Charts, Quick 3D, Canvas Painter, KDDockWidgets and QCustomPlot are GPL-3-only or commercial; Avalonia's free tier became non-commercial on 2026-04-07 and TreeDataGrid, the Markdown Viewer, Charts and Hot Reload are paid; Syncfusion's Flutter community licence excludes tax-funded organisations (a TU/e lab plausibly qualifies as one [INFERENCE]); Slint's royalty-free licence requires an attribution surface and bars apps that expose Slint's API.
7. **Vietnamese/Telex input on macOS is unverified for every toolkit.** No Qt/Avalonia/Flutter/Compose/Slint/egui issue tracker contains a confirming or refuting report; there is direct negative evidence for GPUI (Zed issues #64707 and #59464, both open) and recent IME fixes in Avalonia (2026). A webview inherits WKWebView's system IME for free. Any native candidate needs a one-day typing spike before commitment.
8. **Accessibility favours Qt (UIA + NSAccessibility bridges in qtbase) and Avalonia (UIA/NSAccessibility/AT-SPI [vendor])** over AccessKit-based Rust UIs, whose adapters "don't yet support rich text or hypertext" (AccessKit README), which matters for a markdown chat.
9. **Where a Rust core exists, the easy interop is out-of-process.** `emsd`/`ezc-agent` speak a socket/WebSocket protocol; Qt (`QWebSocket`, `QProcess`), .NET (`UnixDomainSocketEndPoint`, `ClientWebSocket`), Dart (`dart:io` Unix sockets) and JVM (JEP 380) can all be clients with no FFI. In-process Rust is only first-class in egui/GPUI/Slint/iced (native Rust), cxx-qt 0.10 / Qt Bridge for Rust 0.4 (Qt), flutter_rust_bridge 2.13 (Flutter) and csbindgen/UniFFI-cs (.NET).
10. **My ranking if a native UI were mandated** [INFERENCE]: (1) **Qt 6 + QML/Widgets**, because the editor/dock/table half is proven in engineering tools, but only if GPL-3 or a commercial licence is acceptable and charts are handled with ECharts-in-WebEngine or pyqtgraph; (2) **Avalonia 12** if the team accepts C#/XAML and paid Pro controls; (3) **Flutter** for polish and tooling, at the cost of a weaker node/chart/dock ecosystem; (4) **GPUI Kit** for a Rust-only stack once IME and weekly breaking releases settle; (5) **egui** for a time-series-heavy workbench (Rerun is the reference). MAUI, WPF, WinUI 3, JavaFX, iced, Dioxus Native, Xilem and Makepad are not recommended for this app. None of the five beats the Tauri/Electron web-view path on cost, risk or the owner's stated "Rust core + JS view" preference.

---

## 2. Repo facts used (measured 2026-11-11 in `frontend/`)

| Fact | Value | How measured |
|---|---|---|
| Pages | 34 `page.tsx` under `app/` | `find app -name page.tsx` |
| Non-story TSX components | 315 files (owner's "~414" counts differently); 159 entries in `components/ui` (shadcn/Radix layer) | `find components -name '*.tsx'` minus stories |
| TS/TSX lines (app + components + lib, excluding stories) | ~90.6k | `wc -l` |
| Node editor | `components/energy-system` ≈ 8.5k lines, of which `nodes/` + `edges/` ≈ 1.2k; 98 `<Handle>` uses, `NodeResizer`, `Controls`, `Background`; 26 files import `@xyflow/react` | grep/wc |
| Charts | `components/charts` ≈ 4.3k lines; 20 files mention echarts; series types used: 18 `bar`, 12 `line`, 5 `heatmap`, 2 `sankey`, 2 `scatter` | grep |
| Agent UI | `components/agent` ≈ 7.3k lines; 9 files use markdown libs | grep/wc |
| Tables / dialogs | 36 files with table components, 49 files with `Dialog` | grep |
| 3D | 2 files use `@react-three/*` | grep |
| Reference sizes | xyflow 39.0k★ MIT (release `@xyflow/system@0.0.84`, 2026-11-02); ECharts 67.7k★ Apache-2.0 | `gh api` |
| Prior estimate for the web path | 7–9 person-weeks (Tauri shell + SPA) | `docs/research/platform/ui-stack.md` §0 |

Domain precedent measured (not from the repo): VeraGrid (ex-GridCal, power-systems planning, MPL-2.0, 643★, `PySide6>=6.10.0` in `requirements.txt`) has its bus-branch schematic and map in `src/VeraGrid/Gui/Diagrams/{SchematicWidget,MapWidget}` — 76 files, 1.42 MB of source in those two directories (`gh api` tree sizes) — and 32 `QGraphicsScene` hits in code search. That is a serious engineering editor, and also an indicator of how large a full-featured native power-system canvas gets (≈4–5× our editor's 8.5k lines if ~35–45 bytes/line [INFERENCE]).

---

## 3. Matrix

Rating words: **Strong** = production-proven for this need; **OK** = usable, gaps; **Weak** = DIY or immature; **None** = nothing found. Detail and sources for every cell are in the appendices.

| Toolkit (version, date) | Platforms (desktop / web) | Licence / cost | Node editor (vs xyflow 39k★) | Large time-series charts | Docking | Virtualised grid | Markdown chat | IME / a11y | Webview embed | Rust interop | Rebuild (pw, §5) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **Qt 6.12 LTS** (2026-09-30) | mac/win/linux; web only via Qt-for-WASM (not equivalent) | LGPL-3 core (dynamic link); **GPL-3-only: Graphs, Quick 3D, Canvas Painter, KDDockWidgets, QCustomPlot**; commercial: Small Business 546 EUR/yr (<1 MEUR revenue), standard price not public | **Strong**: QtNodes 3.7k★ BSD-3, QGraphicsView; OMEdit, VeraGrid | **Weak–OK**: Graphs no heatmap, QML-only, open CPU issue; pyqtgraph MIT downsampling; ECharts-in-WebEngine | **Strong**: QDockWidget, ADS (LGPL, 2.5k★) | **Strong**: QTableView; QML TableView | **Weak**: `Text.MarkdownText`, no code highlighting | UIA + NSAccessibility bridges; macOS 26 VoiceOver bugs open; Vietnamese **insufficient data** | WebEngine (Chromium; wheel 117–250 MB; no Mac App Store) / Qt WebView (WKWebView, WebView2) | cxx-qt 0.10 (MIT/Apache), Qt Bridge for Rust 0.4.1 beta (LGPL-3), or out-of-process | 70–120 |
| **Avalonia 12.1.6** (2026-11-09) | mac/win/linux/wasm/mobile | MIT core; Community tier non-commercial since 2026-04-07; Plus 299 EUR, **Pro 899 EUR/seat/yr** (TreeDataGrid, Markdown Viewer, Charts); Enterprise from 21,000 EUR/yr | **OK–Weak**: NodeEditor 291★, Nodify ports 317★/77★ (one with minimap); yFiles commercial | **OK**: ScottPlot 5 Avalonia (MIT; Signal "millions" [vendor]); LiveCharts2 lags Avalonia 12; Pro Charts paid | **OK**: Dock 1.5k★ MIT | **Weak–OK**: TableView read-only; TreeDataGrid paid; DataGrid deprecated | **OK**: Markdown.Avalonia 420★; AvaloniaEdit | macOS IME bugs fixed through Jul 2026; UIA/NSAccessibility/AT-SPI "full" [vendor]; Vietnamese macOS **insufficient data** | `NativeWebView` MIT (WKWebView/WebView2/WPE) | csbindgen, uniffi-bindgen-cs (MPL-2.0), or sockets | 70–115 |
| **.NET MAUI 11.0.0** (2026-11-10) | Windows + **Mac Catalyst only**, no Linux | MIT | **None** | via SkiaSharp / paid vendors | None | paid (Syncfusion/Telerik) | None | UIKit/WinUI native | `HybridWebView` (React example in docs) | P/Invoke | reject |
| **WPF (.NET 9–11)** / **WinUI 3** (WinAppSDK 2.6.5) | **Windows only** (macOS/Linux only via XPF, 29,500 EUR/app) | MIT; vendor suites 959–2,300 USD/dev/yr (Syncfusion 959, Telerik 1,149–1,649, DevExpress 1,099.99–2,299.99) | **Strong (WPF)**: Nodify 2k★ MIT | **Strong (paid)**: SciChart, LightningChart (from 1,375 USD), DevExpress, Telerik | **Strong**: AvalonDock, DevExpress | **Strong** (paid) | OK | UIA reference; macOS n/a | WebView2 | P/Invoke, windows-rs | WPF 60–100 (Windows-only) |
| **Flutter 3.47.9** (2026-10-29) | mac/win/linux/web (CanvasKit) | BSD-3; Syncfusion Charts/DataGrid paid or Community (excludes tax-funded orgs) | **OK–Weak**: vyuh_node_flow 0.32 (206★, MIT); fl_nodes archived | **Weak**: fl_chart no heatmap/decimation, zoom bugs; Syncfusion paid | **Weak**: `docking` 65★; multi-window experimental | **OK–Weak**: two_dimensional_scrollables, pluto_grid | **OK**: gpt_markdown (streaming-aware) | Telex fix 2022 (#82673); macOS Enter-commit bug #190525; VoiceOver/Narrator/Orca documented | macOS official; Windows community; Linux dev; `webview_cef` | flutter_rust_bridge 2.13; native assets | 80–135 |
| **Compose MP 1.12.2** (2026-10-15) | mac/win/linux (JVM), web Beta | Apache-2.0 | **None** (29★ library) | **Weak–OK**: Koala Plot 0.12 (heatmap, zoom), Vico | **None** (Jewel archived outside IDE) | **None** | **OK**: multiplatform-markdown-renderer (streaming) | CMP-4621 macOS Korean hotkeys open; a11y macOS yes, Windows via JAB, Linux no | KCEF archived; JavaFX/JCEF via Swing | UniFFI/Gobley, JNI, FFM | 95–150 |
| **JavaFX 27** (2026-09) | mac/win/linux | GPL-2 + Classpath | **None** | **Weak**: Chart-fx LGPL, last release 2024-03 | **Weak**: SnapFX 24★ | OK: TableView | Weak | macOS NSAccessibility still being filled in | WebView (WebKit) | JNI/FFM | 95–145 |
| **Slint 1.18.1** (2026-09-21) | mac/win/linux/embedded/wasm | Royalty-free (attribution) / GPLv3 / commercial; plan prices not retrievable | **Weak**: slint-node-editor 1.0 (21★) | **None** (plotters→image) | **None** | Weak (text-only cells) | OK: `StyledText` markdown | AccessKit; Telex **insufficient data** | none official (Servo example experimental) | native Rust/C++/Python beta | 110–175 |
| **GPUI Kit 0.9.1** (2026-11-09, weekly) | mac/win/linux (Wayland fixed in 0.8) | Apache-2.0 (+ pinned Zed `gpui-pre`) | **None first-party**; 3rd-party crates tiny | **Weak**: static charts, "sample large data" | **Strong**: serialisable Dock | **Strong**: virtual DataTable [vendor] | **Strong**: TextView MD+HTML, MessageScroller | AccessKit; **Vietnamese bugs open in Zed #64707/#59464** | `gpui-webview` experimental (covers popovers; no Wayland) | native Rust | 95–150 |
| **egui 0.37** (2026-10-15) | mac/win/linux/web | MIT/Apache | **OK**: egui-snarl 0.12 (609★, no minimap) | **OK–Strong (Rust)**: egui_plot 0.38 (linked cursors, heatmap; 200k pts 3.5 ms) | OK: egui_dock, egui_tiles | OK: egui_table (Rerun) | OK: egui_commonmark | AccessKit (no rich text); IME bugs being fixed; Telex **insufficient data** | none maintained | native Rust (best fit for emsd) | 100–160 |
| **iced 0.14** (2025-12-07) | mac/win/linux/web | MIT | **Weak** (`iced_nodegraph` 0.5, tiny) | Weak | pane_grid only | **None** (no virtualised table) | OK | **No upstream accessibility** (#552 since 2020) | 3rd-party texture-based | native Rust | 120–190 |
| **Dioxus Native / Blitz** (Blitz 0.3.0-beta.4; Dioxus 0.7.10 stable, 0.8-alpha.3) | mac/win/linux (beta) | Apache/MIT | **None** (Blitz SVG fill/stroke unsupported) | **None** | None | None | HTML→DOM | AccessKit | n/a | native Rust | not viable today |
| **Xilem 0.4 / Masonry** (2025-10-29) | mac/win/linux | Apache-2.0 | None | None | None | None | None | AccessKit; text input immature | none | native Rust | not viable |
| **Makepad** (crates 1.0.0 2025-05; repo active) | all + iOS/Android | MIT | None | None | OK (Robrix) | None | partial | **no accessibility** (#196) | none | native Rust | not viable |

Reference column for context (not a native option): Tauri 2 + SPA = **7–9 pw** (`ui-stack.md`).

---

## 4. Per-toolkit verdict for THIS app

**Qt 6 (Widgets and QML; C++ and PySide6).** The most capable native option for the *editor half* of the product: QGraphicsView/QtNodes for the single-line diagram, QDockWidget/ADS for the workbench, QTableView for dense data, QMapLibre or Qt Location for the map, real UIA/NSAccessibility bridges, a stable 5-year LTS (6.12, standard support to 2031-09-30), and the only native toolkit with a first-party Rust bridge in beta (Qt Bridge for Rust 0.4.1) plus KDAB's cxx-qt 0.10. It is the weakest on the *content half*: markdown with code blocks (only `Text.MarkdownText`), 1M-point linked charts (Qt Graphs is GPL-3-only, has no heatmap, no C++ wrapper — QTBUG-142036/147803 — and an open CPU-regression issue), and design-token theming (StyleKit is a tech preview; token → QML singleton generation is DIY). Licensing forces a decision up front: GPL-3 (fine for an academic open release, fatal for a closed product) or commercial. The only published price is Small Business at 546 EUR/yr, limited to companies under 1 MEUR revenue. VeraGrid proves the PySide6 route for a power-system planner, but it is a classic Qt-widgets UI with no design-system ambition. **Verdict: Plan B behind webview shells; the right call only if the app drops the web target and its shadcn-style design system, and can be GPL-3.** Appendix A.

**Avalonia 12.** The only .NET framework that satisfies macOS-first: MIT, Skia with Metal on macOS, Wayland (experimental), NSAccessibility/UIA/AT-SPI, an OSS `NativeWebView`, funded by Devolutions (US$3M/3 years [vendor]). CSS-like styling maps best of the non-web options onto a token system (ControlThemes + ThemeDictionaries; no existing CSS-to-AXAML generator). But: the free tier turned non-commercial on 2026-04-07; TreeDataGrid (archived OSS repo), Markdown Viewer, Charts and Hot Reload are paid; `DataGrid` is deprecated and the 12.1 `TableView` is read-only; LiveCharts2's NuGet package still targets Avalonia 11; macOS IME composition bugs were still being fixed in Jun–Jul 2026 (#21601, #21885, #21906) and #22168 shows the IME contract is unfinished; node editors are single-maintainer ports. **Verdict: the best non-Qt native choice if C#/XAML is acceptable; it abandons "Rust core + JS view" and the web target.** Appendix B §1.

**.NET MAUI 11.** Desktop = Windows (WinUI 3) + Mac Catalyst; no Linux (Avalonia is building a MAUI backend, announced 2025-11-11). No node editor, docking or chart ecosystem for desktop. **Reject.** Appendix B §2.

**WPF and WinUI 3.** WPF has the best component ecosystem anywhere (Nodify, SciChart, LightningChart, DevExpress, AvalonDock, UIA reference implementation) and is exactly what Windows-only engineering suites such as PSCAD (needs .NET Framework per its KB) use. But both are Windows-only; macOS reaches WPF only via XPF at 29,500 EUR per app [vendor]. **Reject for a macOS-first product; the right call only for a Windows-only deployment with a budget for vendor controls.** Appendix B §3–4.

**Flutter desktop.** First-party desktop with Canonical as lead maintainer (3.44, May 2026), Impeller default on macOS/Windows/Linux since 3.47, stateful hot reload, flutter_rust_bridge 2.13, `ThemeExtension` for tokens (Style Dictionary has a Dart output format), `gpt_markdown` for streaming chat. Gaps hit R1/R4/R5 directly: `vyuh_node_flow` is 0.x with 206 stars; fl_chart has no heatmap/decimation and open zoom-leak issues; Syncfusion charts/grid are the strong option but its Community licence excludes tax-funded organisations; docking is thin and multi-window is experimental; maplibre/deck.gl are absent on desktop; macOS IME-shortcut bug #190525. A 6-month, 3-person Flutter desktop rebuild of three legacy lab GUIs (Dartmouth Ocean Technologies) is a vendor case study, not evidence for a 34-page editor-plus-analytics suite. **Verdict: third choice; plausible, but the ecosystem gaps are in exactly the places this app is heaviest.** Appendix C Part A.

**Compose Multiplatform desktop.** Technically capable (Skia/Skiko, Compose Hot Reload with an MCP server, streaming markdown renderer, Koala Plot with heatmap + zoom), but the weakest ecosystem fit: no node editor (29★), no docking, no data grid, no code editor, KCEF archived, JVM bundling with no cross-OS installer building, Linux accessibility unsupported. Kotlin would be a third language beside Rust and TS. **Reject.** Appendix C Part B.

**JavaFX 27.** Metal on macOS, real CSS theming (+ AtlantaFX) and a built-in 3D scene graph, but no mature node editor, docking or modern charts (Chart-fx LGPL, last release 2024-03), a JVM sidecar and GPL+Classpath. **Reject.** Appendix B §5.

**Slint 1.18.** Best declarative DSL and tooling in Rust-land (live preview, SlintPad), LibrePCB as an EDA-class reference, royalty-free licence workable for a lab desktop tool (attribution required). But no charts, no docking, no rich data grid, no code editor, a 21-star node editor and no official webview. **Not recommended**; the ecosystem work is the project. Appendix D §1.

**GPUI + GPUI Kit.** The richest Rust component set (Dock, virtual DataTable, Editor, Markdown/HTML TextView, MessageScroller), a Tailwind-like fluent API and shadcn-like design — the closest look to the current UI — and native Rust alongside `emsd`/`ezc-agent`. Blocked today by: no first-party node editor, charts without zoom, weekly 0.x breaking releases on pinned Zed snapshots, and open macOS Vietnamese/IME issues in the shared text layer (Zed #64707 "Vietnamese cannot be used" in the agent chat box, #59464). **Re-evaluate in 6–12 months for individual panels**, consistent with `ui-stack.md`. Appendix D §2.

**egui.** Strongest evidence of any Rust UI for a data/time-series workbench: Rerun (11.8k★) is built on egui 0.37 + egui_plot 0.38 + egui_tiles + egui_table + egui_commonmark + wgpu (its `Cargo.toml`). Immediate-mode and "non-goal: native-looking interface" make a 34-page, token-driven form app the wrong shape; breaking releases every ~2 months. **Not recommended for the whole app; reasonable for a standalone results-explorer tool.** Appendix D §3.

**iced, Dioxus Native/Blitz, Xilem/Masonry, Makepad.** iced: no accessibility, no virtualised table, no release since 2025-12-07. Blitz: beta, no JS, no SVG fill/stroke. Xilem: experimental, no release in 12 months. Makepad: no accessibility, own DSL. **None viable.** Appendix D §4–7.

---

## 5. Effort to rebuild 34 pages / ~414 components / 7k-line node editor [INFERENCE — reasoning shown]

### 5.1 Method

Unit of work = person-weeks (pw) of one senior engineer already fluent in the toolkit. Inputs are the measured repo counts in §2.

1. Native rebuild size: ~90.6k lines of TS/TSX today. Native toolkits supply many controls the shadcn layer (159 files) re-implements, and server-state/forms/validation code can be shortened, so I assume 0.5–0.8× of that, i.e. **45–70k lines** of new UI code [INFERENCE; no source].
2. Throughput: with the React app as an executable spec and AI-assisted coding, **~500–800 net lines/person-week** including review and fixes gives 70–130 pw. Classic published-industry throughput is far lower (tens of lines per day, i.e. 150–250 lines/pw), which would give 200–450 pw. I use the AI-assisted figure and flag the sensitivity: **if the team does not use AI assistance, multiply every native estimate by 2–3×.**
3. Work packages (WPs), each with a low–high range per toolkit, driven by the counts in §2: A design system + primitives (159 files) · B shell/auth/API client/state · C 34 pages (49 dialog files, 36 table files; ~1.0–1.75 pw per page incl. forms/tables/dialogs) · D node editor + properties/tree/palette/undo (8.5k lines) · E charts/dashboards/heatmaps/linked zoom/PDF-CSV export (4.3k lines, 20 echarts files) · F agent chat + streaming markdown + approval cards (7.3k lines) · G map + read-only 3D · H IME/a11y/QA/packaging/signing.

### 5.2 Normalised table (my synthesis; sub-agents' raw figures in the last column)

| Toolkit | A | B | C (34 pages) | D editor | E charts | F chat | G map+3D | H | **Total pw** | Sub-agent raw estimate |
|---|---|---|---|---|---|---|---|---|---|---|
| Qt 6 (QML/Widgets) | 6–10 | 3–5 | 34–55 | 8–14 | 8–14 | 4–8 | 3–6 | 4–8 | **70–120** | 54–89 pw (assumes 1–1.5 days/page) |
| Avalonia 12 | 4–8 | 3–5 | 34–55 | 8–12 | 8–14 | 4–8 | 3–5 | 5–8 | **69–115** | 70–110 pw |
| Flutter | 4–8 | 3–5 | 40–60 | 10–16 | 12–20 | 4–8 | 4–8 | 5–8 | **82–133** | 90–130 pw |
| Compose MP | 6–10 | 3–5 | 45–65 | 14–24 | 12–20 | 3–6 | 5–8 | 6–10 | **94–148** | 110–160 pw |
| JavaFX | 4–8 | 3–5 | 40–60 | 16–24 | 14–22 | 6–10 | 5–8 | 6–10 | **94–147** | 90–140 pw |
| GPUI Kit | 6–10 | 3–5 | 45–65 | 12–22 | 14–24 | 3–6 | 4–8 (webview) | 6–10 | **93–150** | 12–18 pm ≈ 52–78 pw |
| egui | 10–16 | 3–5 | 50–75 | 12–20 | 8–14 | 6–10 | 6–10 | 6–10 | **101–160** | 10–15 pm ≈ 43–65 pw |
| Slint | 8–14 | 3–5 | 50–75 | 12–20 | 16–28 | 6–10 | 8–12 | 6–10 | **109–174** | 14–20 pm ≈ 61–87 pw |
| iced | 10–16 | 3–5 | 55–80 | 14–24 | 16–28 | 6–10 | 8–12 | 8–12 | **120–187** | 16–24 pm |
| WPF (Windows only) | 3–6 | 3–5 | 34–55 | 4–8 (Nodify) | 4–8 (paid suites) | 4–8 | 3–6 | 4–6 | **59–102** | n/a |
| Reference: Tauri 2 + SPA | – | – | – | – | – | – | – | – | **7–9** | `ui-stack.md` |

Why I replaced the Rust sub-agent's raw numbers: they assume 0.65–0.9 pw per page and a Rust-fluent engineer; the QML/XAML numbers assume 1.0–1.75. Mixing them makes the Rust toolkits look 30–50 % cheaper than Qt/Avalonia, which contradicts their missing widgets (no chart, dock or grid in Slint/iced). I normalised all toolkits to the same page cost and let missing widgets show up in A, D, E, G. Both sets are [INFERENCE] with no external benchmark.

**Reading the table**
- The 34 pages (C) are roughly 45–58 % of the total in every row (WPF highest), so toolkit choice moves the total by roughly ±30 % among the viable five. The matrix's last column is §5.2's total rounded to the nearest 5 pw.
- The node editor (D) is 8–14 pw where a proven library exists (Qt, Avalonia, WPF) and 14–24 pw where it has to be built (Compose, JavaFX, iced, GPUI). `slint-node-editor` and `egui-snarl` sit in between (12–20 pw: they supply the canvas but not undo, typed ports, properties, tree, palette).
- Charts (E) are where licensing bites: the free native options reach 87,600 × 12 points only by custom decimation; paid vendor controls (SciChart WPF, LightningChart .NET) have the best documented performance but are Windows-only.
- Cheapest hybrid: **native shell + webview islands** — Qt+WebEngine 8–16 pw, Avalonia+NativeWebView 8–12 pw (Qt and Avalonia agents). That reuses xyflow/ECharts/React, but it is Tauri with a heavier host (Qt WebEngine ships 117–250 MB of Chromium; Avalonia on macOS uses the same WKWebView as Tauri), so it has no reason to exist unless some other native requirement forces it.

---

## 6. Notable engineering / scientific / data-heavy apps per toolkit

| Toolkit | Apps (source) | Relevance |
|---|---|---|
| Qt | **FreeCAD** (README: Qt GUI; `find_package(Qt6)`), **OpenModelica OMEdit** (Modelica diagram editor, `ModelWidgetContainer.cpp` 381 KB), **QGIS** ("developed using the Qt toolkit and C++, since 2002"), **ParaView**, **Wireshark**, **Mixxx**, **PlotJuggler** (MPL-2.0, Qt6 incl. OpenGLWidgets; time-series), **VeraGrid** (PySide6, power-system schematic + map), NVIDIA Nsight (KDDockWidgets showcase) — https://github.com/FreeCAD/FreeCAD, https://github.com/OpenModelica/OpenModelica/tree/master/OMEdit, https://github.com/qgis/QGIS, https://github.com/PlotJuggler/PlotJuggler, https://github.com/SanPen/VeraGrid, https://github.com/KDAB/KDDockWidgets. DIgSILENT PowerFactory: C++ Windows app with Qt "desirable" per a job post (`ui-stack.md`); Maya/Krita not verified. **KiCad is wxWidgets, not Qt.** | Highest: editors + plots + tables are the Qt sweet spot. None is a chat- or token-driven UI. |
| Avalonia | JetBrains **dotMemory / dotTrace**, Devolutions Remote Desktop/PAM, LINQPad, Unity Plastic SCM, an "Industrial HMI platform", **PixiEditor** (node-based 2D graphics editor, 8.1k★, LGPL-3) — https://avaloniaui.net/showcase, https://github.com/PixiEditor/PixiEditor. No power-systems/EMS app found. | Medium: PixiEditor is the nearest graph-editing precedent. |
| WPF / WinUI | PSCAD (prerequisites: .NET Framework + VC++ runtimes — https://www.pscad.com/knowledge-base/article/753; not an explicit UI-toolkit statement); PowerToys, Files, Windows Terminal (WinUI, Microsoft) | Domain precedent only for PSCAD, weak evidence. |
| Flutter | **Dartmouth Ocean Technologies** (3 legacy sensor GUIs → one Flutter desktop app, live plots, 1 engineer + 2 scientists, 6 months [vendor case study] — https://flutter.dev/showcase/dartmouth-ocean-technologies), Superlist, Rows, Reqable, Canonical Ubuntu installer | Low–medium: instrument GUI, not a diagram editor. |
| Compose MP | **Meshtastic Desktop** (1.9k★), Meituan restaurant client [vendor] | Low. |
| JavaFX | Scene Builder, JabRef (4.9k★); Gephi's toolkit not verified | Low. |
| Slint | **LibrePCB** (EDA, GPL-3, 126 `.slint` files, C++ core + legacy Qt dialogs — https://github.com/LibrePCB/LibrePCB), rail/EV-charger HMIs (madewithslint.com) | Medium: closest to an EDA-style editor in Rust. |
| GPUI | **Zed** (94.7k★), **Longbridge Pro** (trading terminal; the Kit was extracted from it [vendor]) | Medium: dense desktop tooling, not diagrams. |
| egui | **Rerun viewer** (11.8k★; egui 0.37 + egui_plot + egui_tiles + egui_table + egui_commonmark in its `Cargo.toml`) | High for time-series workbench; no node editor. |
| iced | COSMIC desktop via libcosmic, Halloy IRC | Low. |
| Makepad | Robrix (Matrix), Moly (AI chat client) | Low (closest to agent chat). |
| Dioxus Native / Xilem | none production-grade found | – |

Domain observation: the open-source power-system tools I could verify are either **Python + PySide6** (VeraGrid), **web UI over a Java/Python engine** (OpenEMS: "OpenEMS UI is the real-time user interface for web browsers and smartphones", Java backend, AGPL-3.0; PyPSA is a Python library) or legacy **C++/.NET Windows** suites (PowerFactory, PSCAD) [INFERENCE from READMEs/job post]. No shipped EMS or power-system product on Flutter, Compose, Slint, GPUI, egui, iced or Xilem was found.

---

## 7. When would a native toolkit be the right call?

Conditions under which I would choose native over a webview shell [INFERENCE unless cited]:

| Condition | Native choice | Applies to ezcross-ems? |
|---|---|---|
| Greenfield app, no existing web UI to preserve | Qt, Avalonia, or Flutter by team skills | **No.** 90k lines exist and a web target is wanted. |
| UI must plot >1M points per series at 60 fps with GPU decimation, live | SciChart/LightningChart (Windows), pyqtgraph/OpenGL in Qt, egui_plot/Rerun-style custom | Not today: 87,600 × 12 ≈ 1.05M points total is within ECharts + `lttb`/`minmax` sampling and uPlot reach (`ui-stack.md` §2.4). |
| Windows-only enterprise deployment with a budget for vendor controls | WPF + DevExpress/Telerik/SciChart + Nodify | No: macOS first. |
| Python-centric team that wants a desktop UI in the same venv as the solver | PySide6 + pyqtgraph (VeraGrid is the precedent) | Partly: algorithms are Python, but the owner wants a Rust core + JS view and a separate service boundary. |
| Hard offline/air-gapped, no-browser-engine policy; tiny footprint | Slint, egui, Qt (static commercial) | No: the 1.8 GB PyTorch venv already dominates size (`ui-stack.md` §2.1). |
| Embedded/industrial HMI | Slint, Qt for Device Creation | No. |
| Single dense results/telemetry explorer as a separate tool | egui (Rerun pattern) or Qt (PlotJuggler pattern) | **Possible as a later add-on**, not as the main app. |
| Accessibility mandated at an OS-API level for screen-reader conformance | Qt, Avalonia, WPF/WinUI | Not stated as mandatory; web a11y tree is available for free in a webview. |
| WebView engine itself is the blocker (WKWebView compositing bug wry#1848, Linux WebKitGTK) | Prefer Chromium-based shells (Tauri 3 CEF, Electron) before a rewrite | Already covered by the renderer gate in `ui-stack.md` §5.4. |

**Conclusion for the owner**: a native toolkit becomes the right call only if the web target and the React investment are explicitly dropped *and* the team is willing to carry a 70–150 pw rewrite, a GPL/commercial (Qt) or paid-control (Avalonia) licensing decision, and an unverified Vietnamese IME risk. The data does not support that trade today.

---

## 8. Spikes that would change my mind (≤ 1 day each)

1. **Vietnamese Telex/VNI on macOS** in each shortlisted toolkit's text field, multi-line editor and markdown selection (Qt `TextArea`, Avalonia `TextBox` + AvaloniaEdit, Flutter `TextField`, GPUI Kit `Input`). This is the one cross-toolkit risk with no data anywhere.
2. **87,600 × 12 pan/zoom with a shared cursor**: ScottPlot Signal in Avalonia; pyqtgraph in PySide6; egui_plot with and without min/max decimation; Qt Graphs 6.12 with the CanvasPainter backend; measure frame time on the lab's slowest Mac.
3. **200 nodes / 400 edges editor** with typed ports and embedded forms: QtNodes, NodeEditor/Nodify-Avalonia, vyuh_node_flow, egui-snarl; compare against the current xyflow editor for interaction latency and minimap.
4. **Hybrid sanity check**: Avalonia `NativeWebView` and Qt `WebEngineView` loading the existing xyflow/ECharts pages, to quantify bundle size, memory and overlay behaviour against Tauri 2 (reuses ADR 0005's methodology).

---

# Appendices (full per-toolkit evidence, merged unedited from sub-agent files)

Each appendix follows the 14-point structure requested: version/licence/maturity/platforms · node editor · 2D/3D/GPU · charting · docking/grids · rich text/markdown/code editor · IME/a11y · theming · hot reload/dev speed · webview embedding · Rust/Python interop · notable apps · verdict + effort · risks. Where an appendix's effort numbers differ from §5, §5 is authoritative (reasoning in §5.2).



---

# Appendix A — Qt 6 (Widgets + QML/Qt Quick, C++, PySide6, Rust bridges)

# D2 part: Qt 6 (Widgets + QML/Qt Quick, C++ + PySide6 + Rust)

Research date 2026-11-11. Tags: **[vendor]** = The Qt Company / KDAB / project's own claim; **[INFERENCE]** = my reasoning; "insufficient data" = no primary source found.
Tooling note: `web_search` was rate-limited (429) for the whole session; all evidence below comes from direct page reads, `gh api`, the public Qt Jira REST API (qt-project.atlassian.net), PyPI JSON and the Wayback Machine.

---

## 0. Executive summary (read this first)

| Question | Answer |
|---|---|
| Current Qt | **Qt 6.12.0 LTS** released 2026-09-30 (5-year maintenance, ships "Hot Reload for QML" and Qt Graphs 2D with an opt-in CanvasPainter backend) [vendor: https://www.qt.io/blog/qt-6.12-released]. Qt 6.11.3 and 6.10.3 also current; 6.8 LTS is "commercial only" for post-initial patch releases [https://doc.qt.io/qt-6/qt-releases.html]. |
| Strongest fit areas | Node/diagram editor (QGraphicsView, proven by OMEdit and VeraGrid), docking (QDockWidget / KDDockWidgets / ADS), virtualised tables (QTableView), native macOS/Windows accessibility bridges, Rust interop (cxx-qt, new official Qt Bridge for Rust). |
| Weakest fit areas | **Charting** (Qt Charts deprecated since 6.10; Qt Graphs is GPLv3-only and has open CPU/C++-API gaps; no heatmap type), **markdown + code-block chat rendering** (only `Text.MarkdownText`), **re-using the 414 React components** (zero reuse; only via Qt WebEngine = bundled Chromium, 117-250 MB wheel). |
| Licence trap | Qt Graphs, Qt Charts, Qt Quick 3D(core), Qt Canvas Painter, KDDockWidgets, QCustomPlot are **GPL-3 (or commercial) only**. Qt Widgets/Quick/Controls/Location/WebEngine(Qt part)/WebView/PySide6 are LGPL-3 capable. Decide whether ezcross-ems is released GPL-compatible *before* choosing charts/3D/docking. |
| Rebuild cost | ~12-20 person-months for full parity in Qt (details §13); ~2-4 person-months for a Qt shell that mostly hosts the existing React UI in WebEngine (which defeats the point of going native). |
| Verdict | Qt is the most capable *native* option for the editor/dock/table/map half of the app and the least capable for the chart/markdown half; it does not satisfy "Rust core + JS view" unless the JS view is hosted in Qt WebEngine. Treat as Plan B behind Tauri-class shells. |

---

## 1. Version, licence & cost, maturity, platforms

### Versions / cadence
| Item | Value | Source |
|---|---|---|
| Latest Qt | 6.12.0 (LTS) 2026-09-30; 6.11.3; 6.10.3; 6.8.8 (LTS, commercial-only releases) | https://doc.qt.io/qt-6/qt-releases.html |
| Cadence | minor releases twice a year; LTS now every 2 years (6.8 → 6.12) with 5-year support | https://doc.qt.io/qt-6/qt-releases.html ; https://www.qt.io/blog/qt-6.12-released |
| Standard support end | 6.12: 2031-09-30; 6.11: 2027-03-17; 6.10: 2026-10-07; 6.8 LTS: 2029-10-08 | https://doc.qt.io/qt-6/qt-releases.html |
| Qt 6.12 CRA | commercial 6.12 LTS ships a EU Cyber Resilience Act Declaration of Conformity [vendor] | https://www.qt.io/blog/qt-6.12-released |
| qtbase repo | 3.1k GitHub stars (read-only mirror; development in Gerrit), pushed daily | `gh api repos/qt/qtbase` 2026-11-11 |
| PySide6 | 6.12.0 on PyPI 2026-10-08, Python >=3.10,<3.16, `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` metadata | https://pypi.org/project/PySide6/ |
| Backing company | The Qt Company (Qt Group, Finland); plus KDAB (KDDockWidgets, cxx-qt) | docs footers |

### Platforms
Windows, macOS, Linux desktop; also iOS/Android/WebAssembly/embedded/HarmonyOS (6.12 LTS) [vendor]. Web target = Qt for WebAssembly only (https://doc.qt.io/qt-6/wasm.html, referenced in 6.11 notes); not a substitute for a real web app [INFERENCE]. Windows ARM64EC supported, but WebEngine/WebView/Quick3D-Physics are not available there [https://doc.qt.io/qt-6/whatsnew612.html].

### Licence & cost (most important Qt-specific topic)
Qt is offered as (a) commercial, (b) LGPL-3 (or GPL), (c) Marketplace licence for components [https://doc.qt.io/qt-6/licensing.html].

**Modules that are GPL-3 only (or commercial) in open-source Qt** [https://doc.qt.io/qt-6/licensing.html, read 2026-11-11]:
Qt Canvas Painter, CoAP, **Graphs**, GRPC, HTTP Server, Lottie Animation, MQTT, Network Authorization, Qt Qml Compiler, **Quick 3D**, Quick 3D Physics, Quick Timeline, Virtual Keyboard, Wayland Compositor.
- **Qt Charts** is not in that list any more, but its repo and doc still say `LicenseRef-Qt-Commercial OR GPL-3.0-only` (header of `qchart.h`; https://doc.qt.io/qt-6/qtcharts-index.html "Licenses" section; `qt/qtcharts/LICENSES` has only GPL-3.0 + commercial). Treat Charts as GPL-3-only. The list changed between Wayback snapshots: Feb 2025 list contained Charts, Data Visualization, Graphical Effects; Sep 2025 added Graphs; Mar 2026 list dropped Charts/DataVis/GraphicalEffects (deprecated modules) [Wayback: https://web.archive.org/web/20250224095225/https://doc.qt.io/qt-6/licensing.html , https://web.archive.org/web/20250916133054/https://doc.qt.io/Qt-6/licensing.html , https://web.archive.org/web/20260302015843/https://doc.qt.io/qt-6/licensing.html].
- Qt Graphs 2D source header: `LicenseRef-Qt-Commercial OR GPL-3.0-only` (`qt/qtgraphs/src/graphs2d/linechart/qlineseries.h`). Qt Quick/QML/Controls core files: `... OR LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` (`qt/qtdeclarative/.../qquicktext.cpp`). Qt Location repo ships LGPL-3.0 + GPL; Qt WebSockets and Qt OpenAPI ship LGPL-3.0.
- Qt tools (Qt Creator, etc.) are GPL-3 + Qt GPL exception 1.0 or commercial [licensing.html].
- Qt Labs StyleKit: LGPL-3 or GPL-2 or commercial [https://doc.qt.io/qt-6/qtlabsstylekit-index.html].
- **Qt WebEngine**: Qt-specific parts commercial / LGPL-3 / GPL-3 / GPL-2; the Chromium part's most restrictive licence is LGPL-2.1 (FFmpeg etc.). WebEngine stays LGPL even in commercial-only LTS releases [https://doc.qt.io/qt-6/qtwebengine-licensing.html ; https://doc.qt.io/qt-6/qt-releases.html].
- **Qt for Python (PySide6)** follows Qt: LGPL-3/GPL-3 community, or commercial (use `qtpip`, not `pip install pyside6`, when under a commercial licence) [https://doc.qt.io/qtforpython-6/commercial/index.html]. Note: the `PySide6_Addons` wheel contains the GPL-only Graphs/Quick3D/Charts bindings while its PyPI licence field says LGPL [INFERENCE from module list in wheel: `QtGraphs.abi3.so`, `QtCharts.abi3.so`, `QtCanvasPainter.abi3.so` present; https://pypi.org/project/PySide6-Addons/]. Do not ship those parts in a non-GPL app.

**LGPL-3 obligations for a closed app** [INFERENCE + FAQ]: dynamic linking, ship the licence text, allow user relinking/replacement of Qt libs. Static linking is only allowed under a commercial licence: "static linking is allowed with a commercial Qt license" [https://www.qt.io/faq/qt-commercial-licensing].

**Commercial pricing** (qt.io/pricing, fetched 2026-11-11):
| Plan | Price | Notes |
|---|---|---|
| Qt for Application Development Enterprise, **Small Business** | **546 EUR (~$618) per year** | max 1 MEUR/USD annual revenue/funding, max 3 licences per company, support limited to 5 tickets/yr, 12-month term, manual renewal |
| Qt for Device Creation Professional, Small Business | 1,090 EUR per year | no distribution licences needed up to the revenue cap |
| Standard (non-small-business) Application Development | not published online ("contact sales") | insufficient data |
Sources: https://www.qt.io/pricing ; https://www.qt.io/development/qt-for-small-business. Rules: every developer needs a licence, no mixing commercial and open-source licences in one project, cannot migrate an open-source codebase to commercial without written consent from The Qt Company, can keep distributing after expiry if licence agreement >= 4.4 [https://www.qt.io/faq/qt-commercial-licensing]. Educational licences exist for students/educators in qualified institutions [https://doc.qt.io/qt-6/licensing.html]. Design Studio: Professional/Enterprise "designer" licences, mixable with developer licences; Edu licence for students/teachers [FAQ above; https://doc.qt.io/qtdesignstudio/studio-installation.html]; a free open-source tier: insufficient data.

**Qt Company licence/policy history 2024-2026 (what I could verify)**
- 2024-10: Qt 6.8 = first LTS with 5-year support (was 3 years before 6.8); post-initial 6.8.x patches are commercial-only [https://doc.qt.io/qt-6/qt-releases.html].
- Qt 6.8 (2024): Qt Graphs introduced as replacement for Charts/DataVisualization, GPL-3-only [https://doc.qt.io/qt-6/qtgraphs-migration-guide-2d.html]; by Mar 2026 licensing page no longer lists Charts/DataVis (Wayback links above). Qt Charts deprecated since 6.10 [https://doc.qt.io/qt-6/qtcharts-index.html].
- 2025-2026: new modules arrive GPL-3-only (Canvas Painter 6.11) or LGPL (Labs StyleKit 6.11, Qt OpenAPI/TaskTree not in GPL list) [whatsnew611 + licensing.html].
- 2026-07: Qt Bridges for Rust public beta, `LicenseRef-Qt-Commercial OR LGPL-3.0-only` [https://www.qt.io/blog/rust-ui-framework-via-bridging-technology ; `qt/qtbridge-rust` Cargo.toml].
- 2026-09: Qt 6.12 LTS first CRA-declared release [vendor].
- I found **no relicensing of the core LGPL modules (Core/Gui/Widgets/Qml/Quick/Controls) in 2024-2026**; the open-source model is unchanged: LGPL-3 for core, GPL-3-only for a growing add-on set, newest LTS patch releases commercial-only. Anything beyond this (e.g. internal pricing changes): insufficient data.

---

## 2. Node / graph editor options

| Option | Stack | Version/maturity | Licence | Fit vs xyflow |
|---|---|---|---|---|
| **QGraphicsView/QGraphicsScene (built-in)** | Widgets, C++ or PySide6 | Qt core; Graphics View uses BSP tree, "can visualize large scenes in real-time, even with millions of items" [vendor: https://doc.qt.io/qt-6/graphicsview.html] | LGPL-3 | Full control; you build ports, typed connections, minimap yourself. |
| **QtNodes (paceholder/nodeeditor)** | Widgets, QGraphicsView | 3.7k stars, 3.0.16 tag, last push 2026-07-31; 87 open issues; CI Qt 5.15 + Qt 6.3 MSVC | BSD-3 | v3 features: model-based graph (`AbstractGraphModel`), headless mode, dynamic ports, **datatype-aware connections**, embedded Qt widgets, 1-output→many-input, JSON styles, save/load JSON, undo/redo, duplication. No minimap listed; open issues: "OpenGL acceleration?" (#457), "Selective rendering artifacts with embedded widgets" (#521), zoom rendering bug (#121). 10k edges: insufficient data. https://github.com/paceholder/nodeeditor |
| **QuickQanava** | QML/Qt Quick + C++17 | 1.4k stars, 2.5.0 (2024-09-22), Qt >= 6.5; "medium-sized directed graphs" [vendor] | BSD-3 | QML delegates for custom nodes, ports/docks, visual connector, groups, selection, styles. Slow release cadence since 2024. https://github.com/cneben/QuickQanava |
| NodeGraphQt | PySide/PyQt, QGraphicsView | 1.8k stars, v0.6.44 2026-02-04 | MIT | Python-only; fine for prototypes. https://github.com/jchanvfx/NodeGraphQt |
| antroids/QmlNodeEditor | pure QML | 6 stars, last push 2023-09 | MIT | Toy-level. |
| Custom on Qt Quick | `Shape`/`PathSvg`, `DragHandler`, `PinchHandler`, `Flickable` | Qt core | LGPL | Build from scratch; Qt Quick Shapes + 6.12 Canvas Painter available. |

Evidence that Qt diagram editors are production-realistic:
- **OpenModelica OMEdit** (Modelica diagram editor, Qt Widgets): `ModelWidgetContainer.cpp` is 381 KB; plotting windows included [https://github.com/OpenModelica/OpenModelica/tree/master/OMEdit].
- **VeraGrid / GridCal** (power-systems planning tool, 643 stars, MPL-2.0, `PySide6>=6.10.0` in `requirements.txt`; 32 `QGraphicsScene` code hits) - closest domain match [https://github.com/SanPen/VeraGrid].

Gap vs xyflow [INFERENCE]: none of the Qt libraries give xyflow-level out-of-the-box UX (minimap, handles with validation callbacks, edge routing, a big plugin ecosystem). Our 7k-line editor would be re-implemented on QtNodes/QuickQanava/QGraphicsView; embedded forms inside nodes are easiest with QtNodes ("embedded Qt widgets") or QML delegates.

---

## 3. 2D / 3D canvas & GPU access

- **Rendering architecture**: Qt Quick scene graph on **QRhi** (Metal on macOS, D3D11/12 on Windows, Vulkan/GL on Linux) [https://doc.qt.io/qt-6/qrhi.html]; 6.12 adds indirect draw buffers to QRhi [whatsnew612].
- **Qt Canvas Painter** (6.11 tech preview → **supported in 6.12**): GPU-accelerated imperative 2D painter for C++ and QML, plus new QML `Canvas2D` (still tech preview). Vendor benchmark: ~2x QPainter+OpenGL on integrated/low-end PC GPU, 5-10x on Android tablets (Qt 6.11.0 RC, own QCPainterBench app) [vendor: https://www.qt.io/blog/accelerated-2d-canvas-benchmarks]. **GPL-3-only** [licensing.html].
- **Qt Quick Shapes** for vector paths; QPainter/QGraphicsView on Widgets (optionally `QOpenGLWidget` viewport) [graphicsview.html].
- **Qt Quick 3D** (read-only 3D viewer fits R1): glTF via Assimp 6.0.2, 6.11 added SSR/SSGI, OIT, picking (`pickInRect`, `rayPick`); 6.12 adds SkyMaterial, instancing LOD [whatsnew611/612]. Licence: commercial or **GPLv3** (`https://doc.qt.io/qt-6/qtquick3d-index.html`). Fallback: embed three.js in WebEngine/WebView.
- **Maps**: see §3a.

### 3a. Maps
| Option | Status | Licence |
|---|---|---|
| **Qt Location** (QML `Map`, `MapPolyline` etc.) | Maintained in Qt 6.12; plugin-based (OSM, Esri etc.), items are CPU-side QML items; GPU vector-tile/deck.gl-style layers: no equivalent [INFERENCE] | LGPL-3/GPL/commercial (repo licences) |
| **MapLibre Native Qt** (`QMapLibre`, Qt Location plugin) | 141 stars; **last release v3.0.0 = 2024-10-11; v4.0.0 still "unreleased"** though master is active (last commit 2026-11-01); v4 adds Vulkan/Metal/OpenGL backends, Qt >= 6.5 only; core BSD-2, QML bindings GPL-2/3 or **LGPL-3**, examples MIT [https://github.com/maplibre/maplibre-native-qt ; CHANGELOG]. | BSD-2 / LGPL-3 |
| MapLibre GL JS in WebEngine | Works (Chromium), costs a Chromium bundle (§10) | - |
deck.gl-class large point/arc layers: insufficient data for Qt-native equivalents.

---

## 4. Charting for 8,760 x 12 series and multi-year (87,600 x 12 ≈ 1.05 M points)

| Library | Licence | Status / evidence |
|---|---|---|
| **Qt Graphs 2D** (`GraphsView`) | commercial or **GPL-3 only** | Qt 6.8+ replacement for Charts. Types: area, bar, donut, line, pie, scatter, spline [https://doc.qt.io/qt-6/qtgraphs-overview-2d.html]. 6.9: built-in pan/zoom, zoom-area box. 6.10: multi-axis, hover, z-order, axis label elision. 6.11: `QCustomSeries` (user-defined types e.g. candlestick), multiple bar series, gaps for invalid values, `QDateTimeAxis` pan/zoom/`visualMin/Max`/time zone, `optimized` Catmull-Rom. 6.12: **`LogValueAxis`**, declarative `values`/`valueMapping`, **opt-in CanvasPainter 2D backend** (`-feature-graphs-2d-high-performance-backend`) [whatsnew610/611/612]. Uses Qt Quick Shapes for 2D rendering [https://doc.qt.io/qt-6/qtcharts-index.html]. |
| Qt Charts | commercial or GPL-3 only; **deprecated since 6.10** | Graphics View based, requires `QApplication` for QML [https://doc.qt.io/qt-6/qtcharts-index.html]; QML `useOpenGL` bug QTBUG-143887 (closed). |
| **pyqtgraph** | MIT | 4.4k stars, 0.14.0 (2025-11-16); works with PySide6/PyQt6; `setDownsampling(auto, method='peak'|'mean'|'subsample')`, `setClipToView` for large data; docs: "performance is usually sufficient for real-time interaction even for large numbers of points" [vendor: https://pyqtgraph.readthedocs.io/en/latest/api_reference/graphicsItems/plotdataitem.html]. Python/PySide6 only (C++ app would need to embed Python). Heatmap via `ImageItem`/`ColorBarItem` (library feature; not re-verified here). |
| QCustomPlot | **GPL** (commercial on request) | Widgets only; has colour maps, candlestick; "Default license GPL" [https://www.qcustomplot.com/]. |
| KDChart (KDAB) | GPL / commercial (SPDX NOASSERTION) | 179 stars, last release 3.0.0 (2022-08) - stale. |
| ECharts in Qt WebEngine | Apache-2.0 | Reuses current charts; Chromium cost (§10). |

**Documented point-count performance for Qt Graphs: none found.** Only issue-tracker evidence:
- **QTBUG-139252 "LineSeries: Qt Graphs has noticeably higher CPU load than Qt Charts"** - In Progress; Boot-to-Qt 6.8.4 on Raspberry Pi 4, 50 points appended every 250 ms up to 5,000 points; similar trend on Windows 10 / Intel HD 630; vendor comment 2025-10-01: "retest once QCPainter backend integration is far enough" (the 6.12 opt-in backend) [https://qt-project.atlassian.net/browse/QTBUG-139252].
- **QTBUG-126662 "2D Graphs: low performance on scrolling axis"** - "performance drastically decrease after ca. 1000 points added" - fixed in 6.8 (closed 2024-07) [https://qt-project.atlassian.net/browse/QTBUG-126662].
- QTBUG-134714 (2025-03) added a "performance manual test for 2D looking graphs" (closed).
- Open gaps: **QTBUG-142036 "Graphs module C++ support missing"** (2D is QML-only; reported 2025-11) and **QTBUG-147803** (no first-class C++/Widgets `GraphsView` wrapper; reported 2026-06; the QtCharts `QChartView` equivalent is missing) - for Widgets apps you must host QML via `QQuickWidget`. QTBUG-147822 "support custom line graphs" open. Regressions still being filed in 6.12 (e.g. QTBUG-151764 zValue ordering, 2026-10-22; QTBUG-150882 ghost series after removeSeries, closed 2026-09).
- Migration guide (written for 6.8) lists as **missing**: Qt Graphs Widgets, candlestick, box-and-whiskers, titles and legends, log axis, polar chart view [https://doc.qt.io/qt-6/qtgraphs-migration-guide-2d.html]; of these 6.11 added custom series and 6.12 log axis; legends/titles/polar: not re-verified.
- No heatmap series in the 2D type list. Zoom/linked cursors: built-in pan/zoom per `GraphsView` (`ValueAxis.zoom/pan`), linked cursors across views would be hand-written [INFERENCE]. LTTB-style decimation: none documented in Qt Graphs (insufficient data); pyqtgraph has peak-preserving downsampling.
- Conclusion [INFERENCE]: 105 k points (1 year x 12) is plausible in any of the options above; 1.05 M points with live zoom is only credibly covered by pyqtgraph (downsampling+clip) or ECharts-in-WebEngine; Qt Graphs has no published evidence at this scale.

---

## 5. Dockable panels; virtualised data grids

### Docking
| Option | Toolkit | Licence | Evidence |
|---|---|---|---|
| `QDockWidget` | Widgets | LGPL | Built-in; limited (nesting/tab-detach restrictions) [KDAB feature list below]. |
| **KDDockWidgets** | Widgets **and QtQuick/QML** (+Flutter/ImGui frontends) | **GPL-2/GPL-3 or commercial (KDAB)** | 946 stars, v2.5.1 (2026-10-23), actively released; used by NVIDIA Nsight [https://github.com/KDAB/KDDockWidgets]. |
| **Qt-Advanced-Docking-System** | Widgets only (PyQt5/6 bindings; no PySide6 or QML listed) | **LGPL-2.1** | 2.5k stars, v5.1.1 (2026-08-20), native Wayland support in current release [https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System]. |
| Qt Quick | - | - | No built-in docking; `SplitView` + `TabBar` only [https://doc.qt.io/qt-6/qml-qtquick-controls-splitview.html]; use KDDockWidgets QtQuick. Qt 6.11 emits `QAccessible::RoleChange` when dock widgets float/dock [whatsnew611]. |

### Tables / grids
- **Widgets**: `QTableView`/`QTreeView` + `QAbstractItemModel` are fully virtualised (model/view); `QRangeModel` (6.10) wraps any C++ range, 6.12 adds sort/match/drag-drop [whatsnew610/612]. Free, LGPL.
- **QML `TableView` / `TreeView`**: delegates created only for visible cells and recycled via a reuse pool (`reuseItems`, `pooled`/`reused` signals) [https://doc.qt.io/qt-6/qml-qtquick-tableview.html]; `HorizontalHeaderView` for headers; sorting/filtering via `SortFilterProxyModel` QML type (6.10 tech preview, filters extended in 6.12) [whatsnew610/612]; `TreeModel` (6.10) [whatsnew610]. Spreadsheet-grade features (frozen columns, Excel-like selection, column virtualisation of 100+ cols) - insufficient data.
- No paid grid is required for basic needs. Commercial grids: none verified.

---

## 6. Rich text / markdown (agent chat), code editor

- `Text`/`TextEdit` `textFormat: Text.MarkdownText` supports **CommonMark + GitHub tables and task lists** (MD4C, updated to 0.6.0 in 6.12) [https://doc.qt.io/qt-6/qml-qtquick-text.html ; https://doc.qt.io/qt-6/license-changes.html]. Markdown is not auto-detected (only HTML-like first-line detection via `Qt::mightBeRichText`).
- **No syntax highlighting for fenced code blocks**, no streaming-incremental rendering API, no approval-card widgets - you compose them from delegates. Streaming markdown into a `TextArea` re-parses the whole document each update [INFERENCE: `Text` takes the whole string].
- Code editing: `QPlainTextEdit` + `QSyntaxHighlighter` (Widgets) or `TextEdit` + `QQuickTextDocument` + `QSyntaxHighlighter` (QML); no built-in code-editor widget with folding/line numbers [INFERENCE]. Third-party QML code editor: none found with meaningful stars (gh search 2026-11-11).
- Rating for R2 [INFERENCE]: workable but far below `react-markdown` + Shiki; best path for chat in Qt is **a `WebEngineView` for the transcript only** or accept simple markdown.

---

## 7. IME / Unicode / Vietnamese; accessibility

**IME**
- Qt delegates to platform text input (NSTextInputClient on macOS, TSF/IMM on Windows). I found **no Vietnamese-specific Telex/VNI bug** in the public Jira for Qt 6 (JQL text search "Vietnamese"/"Telex" returned only locale/date/ICU issues, e.g. QTBUG-88543 date parsing in Vietnamese locale) - absence of reports is not proof of quality; macOS IME bugs do exist for other languages: QTBUG-136128 (Korean Hangul first input ignored after locale change, open), QTBUG-115038 (Japanese preedit lost on source switch, open), QTBUG-123848 (multi-modifier shortcuts no longer handled by input methods on macOS; fixed 6.8.0) [https://qt-project.atlassian.net/browse/QTBUG-136128 etc.]. **A manual Vietnamese Telex/VNI test on macOS + Windows is required before committing** [INFERENCE].
- 6.12: `QTextCursor::deletePreviousChar` handles multi-code-unit emoji; `Qt::ImhNoFullscreen`, `ImhDecimalNumbersOnly` [whatsnew612]. 6.11: font features/variable axes in `QTextCharFormat`.
- Text shaping via HarfBuzz (14.5.0 in 6.12) [license-changes].

**Accessibility**
- Qt has real platform bridges: Windows **UI Automation** provider (`qwindowsuiaaccessibility.cpp` etc. in `qtbase/src/plugins/platforms/windows/uiautomation`), macOS **NSAccessibility** (`qcocoaaccessibility.mm`, `qcocoaaccessibilityelement.mm`) [qtbase repo]. QML uses the `Accessible` attached type [https://doc.qt.io/qt-6/accessible-qtquick.html].
- Qt 6.10 high-contrast support in Fusion/macOS/Windows11 widgets styles and FluentWinUI3; refined a11y exposure of widgets/Quick controls [https://www.qt.io/blog/qt-6.10-released]; 6.11 `Switch` role, `Orientation` attribute; 6.12 `motionPreference` [whatsnew].
- Open macOS issues: QTBUG-145909 (macOS 26 VoiceOver no longer reads `Accessible.description`, 2026-04, reported), QTBUG-145814 (crash with VoiceOver in WebEngine simplebrowser), QTBUG-140557 (crash popping StackView with VoiceOver); several VoiceOver crashes fixed in 6.8.x/6.9.x (QTBUG-137100, 138075) [Jira queries 2026-11-11].
- Compared to web (ARIA) [INFERENCE]: coverage is real but needs per-control `Accessible.name/role` work; QML custom editors (node canvas) get no accessibility for free.

---

## 8. Theming vs CSS design-token system

- **Widgets**: Qt Style Sheets (CSS-inspired subset). Qt's own doc 6.12 states they are "a tool for prototyping and small, local adjustments; for the production look implement a QStyle or use StyleKit" [vendor: https://doc.qt.io/qt-6/stylesheet.html].
- **Qt Quick Controls**: built-in styles Basic/Fusion/Material/Universal/Imagine/native/FluentWinUI3 + custom styles selected via `qtquickcontrols2.conf` [https://doc.qt.io/qt-6/qtquickcontrols-customize.html]; **6.12 adds `QtQuick.Controls.Native`** (compile-time platform style selection) [whatsnew612].
- **Qt Labs StyleKit (6.11 tech preview, Labs in 6.12)**: one `Style` object with hierarchical property propagation, state-based styling, themes (light/dark/custom), variations, animated transitions; also styles Widgets via `QStyleKitStyle` (6.12); designed to map to Figma-style design systems [https://doc.qt.io/qt-6/qtlabsstylekit-index.html ; https://www.qt.io/blog/qt-6.12-released]. Tech preview → excluded from compatibility promise [whatsnew611].
- **Design tokens → QML singletons: yes, by generation** [INFERENCE]. QML supports `pragma Singleton` components with `readonly property color ...` (https://doc.qt.io/qt-6/qtqml-documents-definetypes.html); a build step (Style Dictionary / small script) can read the token source (`frontend/app/globals.css` CSS variables or a JSON export) and emit `Tokens.qml` + a StyleKit `Style`. No official CSS-variable consumer exists in Qt; no Tailwind-style utility classes at all. Tailwind/shadcn look would be rebuilt by hand per control (Qt Quick Controls templates + StyleKit).
- Qt Design Studio (4.8.2 docs) imports Figma and exports QML; commercial designer licence (§1).

---

## 9. Hot reload / dev speed / build times

- **Qt 6.12: hot reload built into the QML engine**; `qmlpreview` and Qt Creator (Build → QML Preview) preserve window position; older QML Preview re-created the whole scene and lost UI state; Qt 6.11 added input-event record/replay to get back to a deep state [vendor: https://www.qt.io/blog/hot-reload-in-qt-6.12]. Limitation (per the same post): backend state fetched from C++/network may change; replay is not robust to larger geometry changes.
- Old "QML Live" tool is unmaintained (qtproject/qt-apps-qmllive last push 2020-10) [GitHub].
- Qt Creator releases track independently (GitHub `qt-creator/qt-creator` latest tag v21.0.0-rc1 2026-10-27).
- QML language server added workspace and go-to-C++-definition (6.11) [whatsnew611]; `qmllint`, `qmlformat`.
- **Build times**: C++ Widgets/QML incremental builds are normal C++ builds; Qt Quick compiler turns QML into C++/bytecode at build time; vendor build-time numbers: insufficient data. Qt WebEngine cannot be built statically and requires a C++20 compiler, Node 20+, Python 3.8+, Ninja; building from source = a Chromium build (hours; no number found) - but prebuilt binaries exist [https://doc-snapshots.qt.io/qtwebengine/qtwebengine-platform-notes.html]. cxx-qt/Qt Bridge: cargo rebuilds crates from source and needs a C++ toolchain + `qmake` on PATH [https://www.qt.io/blog/rust-ui-framework-via-bridging-technology ; cxx-qt book].
- PySide6: no compile step; `pyside6-deploy` (Nuitka-based) for macOS/Windows/Linux packaging; PyInstaller/briefcase etc. also work [https://doc.qt.io/qtforpython-6/deployment/index.html].

---

## 10. Embedding a webview (reuse xyflow/ECharts/React pages)

| Option | Engine | Platforms | Size / caveats |
|---|---|---|---|
| **Qt WebEngine** (`QWebEngineView`, QML `WebEngineView`) | Bundled Chromium (PySide6_WebEngine 6.12.0.**140** = Chromium 140-based; qtwebengine-chromium has 140- and 146-based branches) | Windows, Linux, macOS only (no mobile; no Win-ARM64EC) | **PySide6_WebEngine wheel: 249.8 MB macOS universal2, 131.7 MB Windows, 116.7 MB Linux (compressed)** [https://pypi.org/project/PySide6-WebEngine/]. Not compatible with Mac App Store (private APIs + sandbox) [https://doc-snapshots.qt.io/qtwebengine/qtwebengine-platform-notes.html]. No static builds. Chromium security patch cadence is tied to Qt releases (docs: Chromium version = latest stable Chrome at feature freeze) [https://doc.qt.io/qt-6/qtwebengine-overview.html]. macOS notarisation needs entitlements for `QtWebEngineProcess` [https://doc.qt.io/qt-6/qtwebengine-deploying.html]. |
| **Qt WebView** (QML only) | system view: **WKWebView on macOS/iOS**, **WebView2** on Windows (new plugin in 6.10, no WebEngine needed), Linux requires WebEngine | desktop+mobile | "overlapping the WebView with other QML components is not supported" [https://doc.qt.io/qt-6/qtwebview-index.html]; 6.12: can load `qrc:/` content on macOS/Windows [whatsnew612]. |
| Bridge | **Qt WebChannel** exposes QObjects to JS (works with WebEngine out-of-the-box, or any browser via WebSockets) [https://doc.qt.io/qt-6/qtwebchannel-index.html] | | JS ↔ C++/QML RPC. |
- Open WebEngine issues: QTBUG-145453 (repeated hide/show of `WebEngineView` leaks RAM+VRAM → crash; closed "Out of scope", 2026-10) [Jira].
- 6.10 added Chromium extension support (`QWebEngineExtensionManager`) [whatsnew610]. Qt WebEngine licence: §1.
- [INFERENCE] Hosting the existing React app in `WebEngineView` is the only way to reuse the 414 components, but then Qt contributes only the window chrome and you ship ~120-250 MB of Chromium - the exact cost that makes a native toolkit attractive to avoid. Tauri/WKWebView uses the OS webview instead.

---

## 11. Interop: Rust core, Python/FastAPI

**Rust**
| Option | Maturity | Licence | Notes |
|---|---|---|---|
| **cxx-qt (KDAB)** | 1.6k stars; **v0.10.0 (2026-08-24)**; 0.9.0 2026-06, 0.9.1 2026-07 (release every ~1-2 months); README: "early development and the API changes frequently" | MIT OR Apache-2.0 | `#[qobject]` Rust types usable from QML/C++; QML/Qt Quick first-class, QWidgets "limited"; CI on Linux/Windows/macOS/WASM; supports Qt 5.15 + Qt 6; can build with Cargo or CMake; needs `qmake` discoverable (`QMAKE` env) [https://github.com/KDAB/cxx-qt ; book]. 0.10.0 changelog: JSON types, `ItemFlag`/`ItemDataRole`, `QVariantValue` for lists. |
| **Qt Bridge for Rust (official, public beta)** | `qt/qtbridge-rust` 317 stars, created 2026-01, **0.4.1 on 2026-10-29**; Rust 2024 edition, MSRV 1.88; 0.4.0 removed `QmlMethodInvoker` ("unsound"), added `QThreadHandle` | `LicenseRef-Qt-Commercial OR LGPL-3.0-only` | Pure-Rust app logic + QML UI, no C++ authored; still needs C++ toolchain and `qmake`; Linux/macOS/Windows [https://www.qt.io/blog/rust-ui-framework-via-bridging-technology ; repo]. The blog calls qmetaobject-rs "passively maintained" and CXX-Qt "designed for teams already living in C++". |
| Out-of-process | no FFI | - | **Fits ezcross-ems as designed**: `emsd`/`ezc-agent` stay separate Rust processes; Qt UI talks `ezc-wire` over `QWebSocket`/`QProcess` stdio. Qt 6.12 also has Qt HTTP Server, Qt GRPC (+compression), Qt Protobuf [whatsnew612]. [INFERENCE] |

**Python / FastAPI**
- Qt `QNetworkAccessManager` + `QWebSocket` (LGPL) can call FastAPI directly; **Qt OpenAPI (6.11 tech preview)** generates Qt HTTP clients from an OpenAPI spec (`qt_add_openapi_client`), which FastAPI emits [https://doc.qt.io/qt-6/whatsnew611.html ; https://doc.qt.io/qt-6/whatsnew612.html]. FastAPI-spec compatibility is [INFERENCE].
- **PySide6 + FastAPI in one process**: `QtAsyncio` runs asyncio on Qt's event loop [https://doc.qt.io/qtforpython-6/PySide6/QtAsyncio/index.html]; but the repo's Python stack is already an out-of-process service (Celery, Postgres, Redis, PyTorch) so Qt just needs HTTP/WS [INFERENCE]. Process model of PySide6 UI + Python algorithms in same venv is possible but couples UI to the PyTorch environment.

---

## 12. Notable engineering / scientific / data-heavy Qt apps

| App | Evidence |
|---|---|
| **FreeCAD** (35k stars) | README: "Qt: Graphical user interface built with Qt"; CMake `find_package(Qt6)` + PySide setup [https://github.com/FreeCAD/FreeCAD] |
| **OpenModelica OMEdit** | Modelica diagram editor + plot windows, Qt Creator build instructions [https://github.com/OpenModelica/OpenModelica/tree/master/OMEdit] |
| **QGIS** (14.8k) | "developed using the Qt toolkit and C++, since 2002" [https://github.com/qgis/QGIS] |
| **ParaView** (Kitware) | CMake `PARAVIEW_USE_QT` / `paraviewQt` [https://github.com/Kitware/ParaView] |
| **Wireshark** (10k) | "It uses Qt" [https://github.com/wireshark/wireshark] |
| **Mixxx** (7.4k) | `find_package(Qt6 ...)` requires Qt >= 6.4 [https://github.com/mixxxdj/mixxx] |
| **PlotJuggler** (6.3k, MPL-2.0) | time-series viewer; Qt6 Core/Gui/Widgets/Network/**OpenGLWidgets**/Xml/Svg [https://github.com/PlotJuggler/PlotJuggler] |
| **VeraGrid** (power systems, PySide6) | see §2 |
| NVIDIA Nsight | KDDockWidgets showcase (KDAB) [https://github.com/KDAB/KDDockWidgets] |
| **KiCad is NOT Qt** | `CMakeLists.txt` requires wxWidgets >= 3.2.0 [https://github.com/KiCad/kicad-source-mirror] |
| DigSILENT PowerFactory, Autodesk Maya, Krita | not verified from a primary source in this session (insufficient data) |

Takeaway [INFERENCE]: Qt dominates dense engineering tools with graph editors, tables and plots (OMEdit, VeraGrid, PlotJuggler, ParaView); none of those is a chat/markdown-centric or token-driven design-system UI.

---

## 13. Verdict for THIS app + rebuild effort

**Verdict.** Qt 6 is technically the strongest *native* toolkit for the planning editor (QGraphicsView or QtNodes + QDockWidget/ADS + QTableView + QMapLibre), has real accessibility bridges, and has a credible Rust story (cxx-qt, new official Qt Bridge for Rust). It is a poor match for R2/R4/R5: markdown/streaming chat with code blocks, 1 M-point linked charts and heatmaps, a Tailwind/shadcn design-token system and a 414-component React codebase all have to be rebuilt, and the official chart module is GPL-3-only, QML-only and still being stabilised. It also contradicts the owner's "Rust core + JS view" preference. Choose Qt only if the app can be GPL-3 (or a Qt commercial licence is bought) and the team accepts a full UI rewrite; otherwise keep a web view.

**Rebuild effort** [INFERENCE - assumptions: 2-3 engineers fluent in Qt, QML + C++ core, Rust stays out-of-process, features at parity with today's React app; I did not count the repo's components myself - using the 34 pages / ~414 components / ~7k-line editor numbers from the assignment]:
| Workstream | Estimate | Reasoning |
|---|---|---|
| Design system: StyleKit/Controls themed from tokens, ~60-80 primitive controls (shadcn/Radix equivalents: dialogs, popovers, selects, tabs, tooltips, command palette) | 6-10 person-weeks | Qt Quick Controls cover most primitives; generation script for tokens; StyleKit is tech preview. |
| Remaining ~330 domain components + 34 pages (forms, tables, wizards, dashboards) | 24-36 person-weeks | Roughly 1-1.5 days per page-level screen plus shared components; QML TableView/TreeView gaps add cost. |
| 7k-line xyflow editor → QtNodes/QGraphicsView or QuickQanava (properties panel, tree view, palette, context menus, undo (`QUndoStack`), shortcuts, typed ports) | 8-14 person-weeks | Library gives nodes/ports/typed connections/undo; minimap, edge routing, validation UX are custom; no 10k-edge evidence. |
| Charts: 8,760 x 12 + 87,600 x 12, heatmaps, linked cursors, PDF/CSV export | 6-12 person-weeks | Qt Graphs lacks heatmaps and has CPU/C++ gaps; likely custom GPU/CanvasPainter or pyqtgraph/ECharts-in-WebEngine. |
| Agent chat (markdown, streaming, code blocks, approval cards) | 3-6 person-weeks | `Text.MarkdownText` + custom delegates; no syntax highlighting. |
| Map (MapLibre Native Qt v4 unreleased, or Qt Location) + 3D (Quick 3D read-only) | 3-5 person-weeks | Libraries exist; GPL (Quick 3D) / unreleased (MapLibre v4) caveats. |
| macOS/Windows packaging, IME (Vietnamese) QA, accessibility pass | 4-6 person-weeks | Needs manual IME/VoiceOver testing. |
| **Total (full native rebuild)** | **~54-89 person-weeks ≈ 12-20 person-months** | Sum of rows above. |
| **Alternative: Qt shell + WebEngine hosting existing React UI** | **~8-16 person-weeks** | `QWebChannel` bridge, packaging, notarisation; but ships Chromium (117-250 MB) and keeps JS. |

---

## 14. Biggest risks / dealbreakers

- **Licence**: Graphs, Charts, Quick 3D (core), Canvas Painter, QCustomPlot, KDDockWidgets are GPL-3 only; closed distribution requires commercial Qt (small business 546 EUR/yr only under 1 MEUR revenue; standard price not public) [licensing.html; pricing page]. Mixing OSS and commercial in one project is forbidden; moving OSS→commercial needs written consent [FAQ]. For an academic (TU/e) lab, GPL-3 is the cheapest path but forces GPL on the app [INFERENCE].
- **Charting immaturity**: Qt Graphs 2D open perf issue vs Charts (QTBUG-139252), no C++ widget wrapper (QTBUG-147803), no heatmap, regressions still filed on 6.12 (QTBUG-151764); QtCharts deprecated [Jira; qtcharts-index.html].
- **No path to reuse React code**; WebEngine reuse costs 117-250 MB per platform and no Mac App Store [PyPI; platform notes].
- **WebEngine memory leak report** on hide/show (QTBUG-145453, closed out-of-scope) [Jira].
- **MapLibre Native Qt**: v4.0 unreleased since 2024-10 (v3.0.0 last release) [GitHub].
- **Rust**: cxx-qt says API changes frequently; Qt Bridge for Rust is public beta v0.4.x with breaking changes per release (0.4.0 removed an API as unsound) [READMEs/CHANGELOG].
- **macOS accessibility**: macOS 26 VoiceOver regression and crash reports still open (QTBUG-145909, QTBUG-145814, QTBUG-140557) [Jira].
- **IME**: no Vietnamese-specific data either way; known open macOS IME bugs for other languages (QTBUG-136128, QTBUG-115038) [Jira].
- **Node editor**: no xyflow-parity library; QtNodes issues include embedded-widget rendering artifacts and OpenGL not used (#521, #457); QuickQanava targets "medium-sized" graphs [GitHub].
- **Design-token workflow** is custom; StyleKit is Labs/tech preview (no API/ABI promise) [whatsnew611].
- **Web target**: Qt for WebAssembly is not a substitute for the existing web UI [INFERENCE].

---

## Sources

Qt docs / vendor
- https://doc.qt.io/qt-6/qt-releases.html
- https://doc.qt.io/qt-6/licensing.html
- https://doc.qt.io/qt-6/whatsnew610.html , https://doc.qt.io/qt-6/whatsnew611.html , https://doc.qt.io/qt-6/whatsnew612.html
- https://doc.qt.io/qt-6/qtgraphs-index.html , https://doc.qt.io/qt-6/qtgraphs-overview-2d.html , https://doc.qt.io/qt-6/qtgraphs-migration-guide-2d.html , https://doc.qt.io/qt-6/qtgraphs-known-issues.html , https://doc.qt.io/qt-6/qtgraphs-configure-options.html , https://doc.qt.io/qt-6/qml-qtgraphs-graphsview.html
- https://doc.qt.io/qt-6/qtcharts-index.html
- https://doc.qt.io/qt-6/qtquick3d-index.html , https://doc.qt.io/qt-6/qtlocation-index.html
- https://doc.qt.io/qt-6/qtlabsstylekit-index.html , https://doc.qt.io/qt-6/stylesheet.html , https://doc.qt.io/qt-6/qtquickcontrols-customize.html , https://doc.qt.io/qt-6/qtqml-documents-definetypes.html
- https://doc.qt.io/qt-6/qml-qtquick-text.html , https://doc.qt.io/qt-6/qml-qtquick-tableview.html , https://doc.qt.io/qt-6/qml-qtquick-controls-splitview.html , https://doc.qt.io/qt-6/graphicsview.html , https://doc.qt.io/qt-6/qrhi.html
- https://doc.qt.io/qt-6/accessible-qtquick.html , https://doc.qt.io/qt-6/license-changes.html
- https://doc.qt.io/qt-6/qtwebview-index.html , https://doc.qt.io/qt-6/qtwebchannel-index.html , https://doc.qt.io/qt-6/qtwebengine-overview.html , https://doc.qt.io/qt-6/qtwebengine-deploying.html
- https://doc-snapshots.qt.io/qtwebengine/qtwebengine-licensing.html , https://doc-snapshots.qt.io/qtwebengine/qtwebengine-platform-notes.html , https://doc-snapshots.qt.io/qtwebengine/qtwebengine-index.html
- https://doc.qt.io/qtforpython-6/commercial/index.html , https://doc.qt.io/qtforpython-6/deployment/index.html , https://doc.qt.io/qtforpython-6/PySide6/QtAsyncio/index.html
- https://doc.qt.io/qtdesignstudio/studio-installation.html , https://doc.qt.io/qtdesignstudio/
- https://www.qt.io/blog/qt-6.10-released , https://www.qt.io/blog/qt-6.12-released , https://www.qt.io/blog/hot-reload-in-qt-6.12 , https://www.qt.io/blog/accelerated-2d-canvas-benchmarks , https://www.qt.io/blog/rust-ui-framework-via-bridging-technology
- https://www.qt.io/pricing , https://www.qt.io/development/qt-for-small-business , https://www.qt.io/faq/qt-commercial-licensing
- Wayback: https://web.archive.org/web/20250224095225/https://doc.qt.io/qt-6/licensing.html , https://web.archive.org/web/20250916133054/https://doc.qt.io/Qt-6/licensing.html , https://web.archive.org/web/20260302015843/https://doc.qt.io/qt-6/licensing.html

Issue tracker (public Qt Jira, queried 2026-11-11)
- https://qt-project.atlassian.net/browse/QTBUG-139252 , QTBUG-126662 , QTBUG-134714 , QTBUG-142036 , QTBUG-147803 , QTBUG-147822 , QTBUG-151764 , QTBUG-150882 , QTBUG-143887
- QTBUG-145453 , QTBUG-145909 , QTBUG-145814 , QTBUG-140557 , QTBUG-137100 , QTBUG-138075 , QTBUG-136128 , QTBUG-115038 , QTBUG-123848 , QTBUG-88543 (all under https://qt-project.atlassian.net/browse/)

GitHub / PyPI
- https://github.com/qt/qtbase , qt/qtgraphs , qt/qtcharts , qt/qtquick3d , qt/qtlocation , qt/qtwebengine , qt/qtwebengine-chromium , qt/qtdeclarative , qt/qtopenapi , qt/qtwebsockets (LICENSES/SPDX headers via `gh api`)
- https://github.com/KDAB/cxx-qt (README, CHANGELOG.md, releases) ; https://github.com/qt/qtbridge-rust ; https://github.com/qt/qtbridge-rust-examples
- https://github.com/paceholder/nodeeditor ; https://github.com/cneben/QuickQanava ; https://github.com/jchanvfx/NodeGraphQt ; https://github.com/antroids/QmlNodeEditor
- https://github.com/KDAB/KDDockWidgets ; https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System ; https://github.com/KDAB/KDChart
- https://github.com/maplibre/maplibre-native-qt (README, CHANGELOG.md, VERSION.txt)
- https://github.com/pyqtgraph/pyqtgraph , https://pyqtgraph.readthedocs.io/en/latest/api_reference/graphicsItems/plotdataitem.html ; https://www.qcustomplot.com/
- https://github.com/FreeCAD/FreeCAD , OpenModelica/OpenModelica , qgis/QGIS , Kitware/ParaView , wireshark/wireshark , mixxxdj/mixxx , PlotJuggler/PlotJuggler , SanPen/VeraGrid , KiCad/kicad-source-mirror , qtproject/qt-apps-qmllive , qt-creator/qt-creator
- https://pypi.org/project/PySide6/ , https://pypi.org/project/PySide6-Essentials/ (116.0 MB macOS / 84.3 MB Linux / 82.2 MB Windows) , https://pypi.org/project/PySide6-Addons/ (90.5 / 59.2 / 40.5 MB) , https://pypi.org/project/PySide6-WebEngine/ (249.8 / 116.7 / 131.7 MB)


---

# Appendix B — .NET toolkits (Avalonia, MAUI, WPF, WinUI 3) and JavaFX

# D2 part: .NET desktop toolkits (Avalonia, MAUI, WPF, WinUI 3) and JavaFX

Date of research: 2026-11-11. Target: ezcross-ems, macOS-first, Windows/Linux/web later, Rust core + agent, Python backend, 34 pages / ~414 React components / 7k-line xyflow editor / ECharts 8,760-87,600 pt x ~12 series.
Tags: **[vendor]** = vendor claim, **[INFERENCE]** = my reasoning, "insufficient data" = could not verify. `web_search` was rate-limited (429) the whole session; everything below comes from direct page reads, `gh api` and NuGet/Maven metadata.

## 0. Summary table

| Toolkit | macOS desktop? | Linux? | Node editor | Big-series charts (OSS) | Docking | Verdict for ezcross-ems |
|---|---|---|---|---|---|---|
| **Avalonia 12.1.6** | Yes, native backend, Metal | Yes (X11; Wayland experimental 12.1) | Ports/3rd party; none as mature as xyflow | ScottPlot 5 (Skia), OxyPlot; LiveCharts2 (stable lib still targets Avalonia 11) | Dock (MIT), Actipro (paid) | Only credible native option; still a 14-24 person-month rewrite; no web target for the UI |
| **.NET MAUI 11** | Mac Catalyst only | **No** (Avalonia-powered backend in progress) | none | via SkiaSharp/Syncfusion/Telerik (paid) | none | Reject: mobile-first, Catalyst desktop |
| **WPF (.NET 9/10/11)** | **No** | No | Nodify (WPF), best-in-class | SciChart, LightningChart, ScottPlot, LiveCharts2 | AvalonDock, DevExpress, Telerik | Reject: Windows-only. Only reaches macOS via paid XPF |
| **WinUI 3 / WinAppSDK 2.6.5** | **No** | No | none known | ScottPlot.WinUI, Syncfusion, Telerik | none native | Reject: Windows-only |
| **JavaFX 27** | Yes (Metal default in 27) | Yes | none mature (GEF, fxgraph 2021) | Chart-fx (LGPL, 2024), built-in charts | SnapFX (24 stars) | Reject: thinnest ecosystem for node editor/docking; no strong Rust story |

---

## 1. Avalonia UI

### Avalonia UI (11.3.x LTS-ish line and 12.1.x)
**1. Version, licence, maturity, platforms**
- Avalonia **12.1.6** (2026-11-09) and 11.3.23 (2026-11-09) both released the same day; 12.1.5 on 2026-11-02, 12.1.4 on 2026-10-09 (roughly 2-3 week patch cadence) ([releases via GitHub API](https://github.com/AvaloniaUI/Avalonia/releases)). 31.8k stars, **MIT**, ~340 contributors (GitHub contributors API page count).
- Avalonia 12.0.0 shipped 2026-04-07: .NET 10 + SkiaSharp 3.0 baseline, compositor rework, compiled bindings on by default, `Direct2D1` and Tizen removed, Avalonia.Browser.Blazor removed ([12.0 blog](https://avaloniaui.net/blog/avalonia-12), [12.0.0 release notes](https://github.com/AvaloniaUI/Avalonia/releases/tag/12.0.0), [breaking changes](https://docs.avaloniaui.net/docs/avalonia12-breaking-changes)). Claims "up to 1,867% FPS increase" on a 350,000-visual scene [vendor].
- 12.1 (2026-07-08): native **Wayland** backend (experimental, opt-in `UseWayland()`), XDND drag/drop on X11, `TableView`, stencil buffers on by default, multi-dirty-rect clipping off by default, SBOM shipped ([12.1 blog](https://avaloniaui.net/blog/release-12-1)).
- Company: AvaloniaUI OÜ, ~19-20 staff; **Devolutions committed US$3M over 3 years (announced 2025-06)**; claims 410M builds in H1 2026 and Q1 2026 best quarter [vendor] ([year-one post](https://avaloniaui.net/blog/year-one-devolutions)). 12.0 post claims 122M builds / 2.1M projects in 2025 [vendor].
- Platforms: Windows, macOS, Linux (X11; Wayland experimental), iOS, Android, WebAssembly, embedded Linux.
- **Commercial model (changed 2026-04-07):** "Accelerate" brand retired; tiers Free (MIT framework) / Community (non-commercial only; commercial use of old free tier ended, 50% transition discount offered) / **Plus €299/yr/seat** (VS/VS Code/DevTools/Parcel + Hot Reload) / **Pro €899/yr/seat** (adds TreeDataGrid, Markdown Viewer, Rich Text Editor, PDF Viewer, Media Player, On-Screen Keyboard, 70+ Charts) / **Enterprise from €21,000/yr, 3 seats** (source for premium controls, SLAs, 5 yr LTS security updates) ([retiring-accelerate](https://avaloniaui.net/blog/retiring-accelerate), [pricing](https://avaloniaui.net/pricing)). Existing Accelerate subscribers keep locked pricing. Pricing page says prices exclude VAT.
- **XPF** (separate product): binary-compatible WPF runtime for macOS/Linux, **€29,500 per app (Business tier)** [vendor] ([XPF page](https://avaloniaui.net/xpf)). Irrelevant to us (no WPF code) but it is how WPF-only controls (SciChart, Telerik, DevExpress) reach macOS.
- Security note: 2026-10-22/23 attacker reached the marketing-site CMS via a leaked credential; vendor reports 39 NuGet publish attempts rejected, no package tampering found, investigation was still ongoing at posting ([incident post](https://avaloniaui.net/blog/security-incident-oct26)).

**2. Node/graph editor options**

| Library | Stars / licence / last push | Notes |
|---|---|---|
| [wieslawsoltes/NodeEditor](https://github.com/wieslawsoltes/NodeEditor) | 291 / MIT / 2026-11-06; v12.1.5 2026-11-06 | Avalonia control; nodes/pins/connectors retemplatable from XAML; view-model driven; undo/redo, selection tools, JSON persistence, wire styles in its browser (WASM) sample; ships a logic-circuit "LogicLab" sample. Single main maintainer. |
| [BAndysc/nodify-avalonia](https://github.com/BAndysc/nodify-avalonia) | 317 / MIT / 2026-02-14 | Direct port of Nodify (WPF, "highly performant controls for node-based editors"). Upstream README points to it. |
| [trrahul/nodify-avalonia](https://github.com/trrahul/nodify-avalonia) (`Nodify.Avalonia`) | 77 / MIT / 2026-07-14 | Separate port targeting **Avalonia 12.0.5 / .NET 8**; "Nodify v7-style InputProcessor", connection multi-select, cutting lines, grouping, **minimap** |
| [miroiu/nodify](https://github.com/miroiu/nodify) (WPF only) | 2k / MIT; v7.3.0 2026-04-23 | Original; WPF only, not usable on macOS |
| [yFiles for Avalonia](https://www.yfiles.com/the-yfiles-sdk/dotnet/yfiles-for-avalonia) | commercial, price on request | Requires Avalonia 12+. Layout algorithms (orthogonal, hierarchical), grouping/folding, snapping, orthogonal edge editing, labels, context menus; 40+ demos. Strongest option; price insufficient data |
| [Oaz/AvaloniaGraphControl](https://github.com/Oaz/AvaloniaGraphControl) | 356 / last push 2026-04-19 | Graph *layout panel* (viewing), not an editor |
- Versus xyflow: all above give pan/zoom, ports, custom node templates (full XAML, so embedded forms are fine), and minimap (trrahul port). **Typed connection validation, edge routing, 10k-edge scale, keyboard/a11y parity with xyflow are insufficient data**; the 7k-line editor (properties panel, tree, palette, undo, shortcuts) would be a rewrite on top of a control that gives the canvas only. Hit-testing cost with many visuals was improved "several hundredfold in extreme cases" in 12.1 ([#21310 via 12.1 blog](https://avaloniaui.net/blog/release-12-1)), and Avalonia's own perf guide warns linear hit-test walks are slow with many children and recommends overlay or custom rendering ([perf guide](https://docs.avaloniaui.net/docs/app-development/performance)). [INFERENCE] a 1-3k node diagram is fine; 10k edges needs custom-drawn connections.

**3. 2D/3D canvas and GPU access**
- Skia (SkiaSharp 3.0) is the renderer; on macOS the native Objective-C++ backend supports Metal, OpenGL and Software modes (`AvaloniaNativeRenderingMode.Metal/OpenGl/Software`) ([macOS guide](https://docs.avaloniaui.net/docs/platform-specific-guides/macos)). Direct Skia access via `ICustomDrawOperation`; GPU texture interop via composition surfaces; the repo's `samples/GpuInterop` has D3D and Vulkan demos, **no Metal demo listed** ([custom rendering docs](https://docs.avaloniaui.net/docs/graphics-animation/custom-rendering), [sample dir](https://github.com/AvaloniaUI/Avalonia/tree/master/samples/GpuInterop)). `OpenGlControlBase` exists but Apple deprecated OpenGL [INFERENCE: relevance for macOS].
- Impeller: Avalonia/Flutter collaboration announced 2025-11-07; "early backend running", Windows/macOS/Linux build infra, still listing blocking API gaps ([post](https://avaloniaui.net/blog/avalonia-partners-with-google-s-flutter-t-eam-to-bring-impeller-rendering-to-net)). Vello: only community bindings (`wieslawsoltes/SparseStrips`, 21 stars). No Vello/Impeller renderer shipped in 12.1.
- 3D: no built-in 3D scene graph; options are custom GL/Vulkan interop or hosting three.js in `NativeWebView`. Maps: [Mapsui](https://github.com/Mapsui/Mapsui) has `Mapsui.Avalonia` (1.6k stars, MIT, 5.2.0-beta.1 2026-10-16); MapLibre GL/deck.gl would need the WebView.

**4. Charting (8,760 x 12 and 87,600 x 12)**

| Library | Licence / version | Avalonia 12? | Point-count evidence | Zoom/decimation/linked cursors/heatmap |
|---|---|---|---|---|
| **ScottPlot 5** ([repo](https://github.com/ScottPlot/ScottPlot), 6.8k stars) | MIT, 5.1.59 (2026-06-22) | Yes: `ScottPlot.Avalonia` 5.1.59 depends on Avalonia 12.0.0 + Avalonia.Skia (NuGet nuspec) | Docs: scatter plots "designed to display hundreds of points... performance rapidly drops"; **Signal plots "millions of points at a high framerate"; SignalConst "hundreds of millions"** ([FAQ](https://scottplot.net/faq/scatter-vs-signal/)). No numeric benchmark (insufficient data). 87,600 x 12 as `Signal` is well within the documented class [INFERENCE] | Pan/zoom built in; `Multiplot` with shared axis limits ([FAQ list](https://scottplot.net/faq/)); Crosshair; Heatmap ([cookbook](https://scottplot.net/cookbook/5/)). Linked cursor across plots = custom code [INFERENCE] |
| **LiveCharts2** ([repo](https://github.com/Live-Charts/LiveCharts2), 5.5k stars) | MIT, 2.0.4 (2026-05-16) on GitHub; NuGet has 2.0.5 | **Not clearly**: `LiveChartsCore.SkiaSharpView.Avalonia` 2.0.5 still depends on Avalonia 11.0.0; issue [#2117 "Avalonia 12.0.0 support"](https://github.com/Live-Charts/LiveCharts2/issues/2117) open since 2026-03, users on `2.1.0-dev-798` previews | No benchmark found. Site says MIT "and offers a paid package to improve performance" [vendor] ([livecharts.dev](https://livecharts.dev/)); issue titles include "Poor WPF performance" (#1237), "High performance series" (#486 open) | Zoom/pan, tooltips, heatmap series exist; not verified here |
| **OxyPlot** ([repo](https://github.com/oxyplot/oxyplot), 3.5k) | MIT; NuGet `OxyPlot.Avalonia` 2.2.0 lists Avalonia 12.0.2 dependency | Yes (per nuspec; GitHub release of 2.2.0 is dated 2024-09, so metadata looks re-published, treat as unverified) | insufficient data | Mature but CPU rendered; heatmap exists |
| **Avalonia Charts** (Pro) | commercial, "70+ chart types", real-time incremental updates, zoom/pan, crosshair, range selector, PNG/JPG export; heatmap, calendar-heatmap, Smith/carpet/wind-rose "engineering" types ([charts page](https://avaloniaui.net/charts), [docs sitemap](https://docs.avaloniaui.net/controls/data-display/charts/)) | Yes | **No point-count benchmark published**: only "optimized performance / smart redraw" [vendor] | Zoom/pan/range selector documented; linked charts insufficient data |
| **SciChart** (commercial) | per-developer; **no native Avalonia control**; "Avalonia XPF" = WPF build on Linux/Windows (DirectX/OpenGL), **not macOS**; native macOS/iOS (Swift, Metal) and SciChart.js (WebGL/WASM) are separate products ([home](https://www.scichart.com/), [XPF page](https://www.scichart.com/avalonia-xpf-chart-features/)); licence guide: Standard (≤15,000 end users, perpetual, per developer) vs Advanced (bundles only) ([guide](https://www.scichart.com/scichart-pricing-licensing-guide/)) | n/a | Marketing: "fastest", 64-bit precision, GPU [vendor]; "1 billion points" FIFO demo image on XPF page [vendor]. **List price: insufficient data (store pages 403/404 to my fetchers)** | Full feature set on WPF; for our stack SciChart.js in a WebView is the only route on macOS [INFERENCE] |
| **LightningChart .NET** v12.6.1 | per developer, from **US$1,375 (Bronze, single platform, XY)**, Silver from $1,935, multi-platform tier exists ([pricing](https://lightningchart.com/net-charts/pricing/)) | **WPF, WinForms, UWP only** ([product page](https://lightningchart.com/net-charts/)) | Vendor: 10+ billion fixed-interval points at 60 FPS, 5000x5000 scrolling heatmaps [vendor] | Windows-only: cannot run natively on macOS |
- [INFERENCE] For our workload (<= 1.05M points total) ScottPlot Signal is sufficient in principle; the risk is not point count but replicating ECharts features (brush, dataZoom slider, legend toggling, markArea, toolbox, PDF export) and the dashboard chart types. Report PDF: `NativeWebView.PrintToPdfStreamAsync` exists ([docs](https://docs.avaloniaui.net/controls/web/nativewebview)); native PDF would need a separate library (insufficient data on choice).

**5. Docking; virtualized data grids**
- **Dock** ([wieslawsoltes/Dock](https://github.com/wieslawsoltes/Dock)): MIT, 1.5k stars, v12.1.5 (2026-11-06); document/tool docks, floating windows, layout serialization (JSON/XML/YAML/Protobuf), MVVM (ReactiveUI/Prism), Fluent theme. Actipro Avalonia Controls offers a "complete docking tool window and MDI solution" (free themes + paid Pro controls; price not retrieved) ([Actipro](https://www.actiprosoftware.com/products/controls/avalonia)).
- **DataGrid** is in maintenance/deprecated: docs say "`DataGrid` is deprecated! For read-only tabular data use TableView; for advanced editing TreeDataGrid" ([DataGrid docs](https://docs.avaloniaui.net/controls/data-display/structured-data/datagrid)). Repo `Avalonia.Controls.DataGrid` still active (49 stars, push 2026-08-03).
- **TreeDataGrid went commercial.** OSS repo archived (last push 2025-10-13, 346 stars): "moving to Avalonia Accelerate as a commercially supported component... no maintainers came forward" ([README](https://github.com/AvaloniaUI/Avalonia.Controls.TreeDataGrid)). It now ships only in **Pro/Enterprise** (source with Enterprise) ([TDG page](https://avaloniaui.net/tree-data-grid)). Old OSS versions remain MIT and forkable.
- **TableView** (new in 12.1): read-only, columns in XAML, cell templates, resizable, recycles rows; "akin to WPF GridView", fills the gap between ListBox and DataGrid ([12.1 blog](https://avaloniaui.net/blog/release-12-1)). No sort/filter/edit/pinned columns/group stated, so for dense editable engineering tables you pay for Pro (€899/seat/yr) or use maintenance-mode DataGrid [INFERENCE].

**6. Rich text / markdown; code editor**
- **Markdown.Avalonia** ([whistyun](https://github.com/whistyun/Markdown.Avalonia)): MIT, 420 stars, v12.0.2 (2026-10-17); port of MdXaml; syntax highlighting via AvaloniaEdit; tables, images, SVG add-on. **Streaming/incremental re-render performance: insufficient data** [INFERENCE: re-parsing full text per token may stutter]. Official **Avalonia Markdown Viewer** is Pro-only (tables, task lists, code fences, AvaloniaEdit highlighting) ([page](https://avaloniaui.net/markdown-viewer)).
- **AvaloniaEdit** ([repo](https://github.com/AvaloniaUI/AvaloniaEdit)): MIT, 1.1k stars, 12.0.0 (2026-10-21); TextMate grammars, folding, completion. Pro also has a Rich Text Editor.
- Chat cards (approval cards, tool-call blocks) are ordinary XAML templates: easy in native XAML [INFERENCE].

**7. IME / Unicode / accessibility**
- Text: Avalonia 12 added `TextOptions`, universal GlyphTypeface, font-feature work ([12.0 notes](https://github.com/AvaloniaUI/Avalonia/releases/tag/12.0.0)). Own text engine (HarfBuzz via Skia), not NSTextView.
- **macOS IME is being actively fixed (a signal of immaturity):** composition lost on focus change ([PR #21601](https://github.com/AvaloniaUI/Avalonia/pull/21601), 2026-06), NSTextInputClient range bugs (#21885, 2026-07), keyDown for input methods (#21906, 2026-07), duplicate special characters (#21569, 2026-06), "IME intermittently never engages when launched in background" (#22381 closed 2026-10-04); still open: KeyUp after TextInput with IME (#18226), candidate window misplaced in Flyout (#19836), and **#22168 (2026-09) "Structured text input: shared contract for IME and accessibility" says on Windows there is no reconversion and no per-clause styling, and macOS passes marked ranges in an index space the view does not share** ([#22168](https://github.com/AvaloniaUI/Avalonia/issues/22168)).
- **Vietnamese:** only issue found is [#12446](https://github.com/AvaloniaUI/Avalonia/issues/12446) (open since 2023): third-party Vietnamese keyboards (EVKey/OpenKey/Unikey) drop input on Windows; Microsoft's Vietnamese keyboard works. **No macOS Telex/VNI report or confirmation either way: insufficient data; must be tested.** [INFERENCE] macOS system Vietnamese IME (Telex) uses marked text, the exact path that had 4 bug fixes in 2026.
- Accessibility: automation-peer model; docs table says UIA = full, **NSAccessibility = full**, **AT-SPI2 = full** (Linux backend new in 12.0, "first .NET UI framework with a native Linux accessibility backend" [vendor]), browser partial ([a11y docs](https://docs.avaloniaui.net/docs/app-development/accessibility)). 12.0 final still merged "AvnAccessibilityElement fixes" and "post NSAccessibility notifications for property changes on macOS" at the last RC ([12.0.0 notes](https://github.com/AvaloniaUI/Avalonia/releases/tag/12.0.0)), so macOS a11y just matured; no VoiceOver audit data. Avalonia uses its own AT bridge, not AccessKit.

**8. Theming vs CSS tokens**
- Styling is CSS-like: selectors, classes (`Classes="..."`), cascading up the logical tree, plus `ControlTheme` (control-level templates), resources via `ResourceDictionary` with `ThemeDictionaries` keyed `Light`/`Dark`/`Default` and `DynamicResource` ([styles](https://docs.avaloniaui.net/docs/styling/styles), [theme variants](https://docs.avaloniaui.net/docs/styling/theme-variants), [control themes](https://docs.avaloniaui.net/docs/styling/control-themes)).
- Token mapping: a build script could turn `globals.css` custom properties into a generated `Tokens.axaml` (SolidColorBrush/CornerRadius/Thickness/double per token, Light/Dark dictionaries) [INFERENCE]. **No existing CSS-to-Avalonia generator found** (only an abandoned `Avalonia.Tailwind` from 2020, 18 stars). No Tailwind-style utility classes; Radix/shadcn components must be rebuilt as ControlThemes.
- Component libraries: [Semi.Avalonia](https://github.com/irihitech/Semi.Avalonia) (1,978 stars, MIT), [SukiUI](https://github.com/kikipoulet/SukiUI) (2.7k), FluentAvalonia (1.6k, MIT; latest GitHub release line v2.3.0 targets Avalonia 11.2.5, but NuGet `FluentAvaloniaUI` 3.1.0 lists Avalonia 12.1.0). Open FluentAvalonia issue "Missing ControlTheme for TableView" (#763).

**9. Hot reload / dev speed**
- Official **Hot Reload GA 2026-09-02** (`AvaloniaUI.DiagnosticsSupport.HotReload`): `.axaml` and `.cs`, built on .NET Hot Reload, Windows/macOS/Linux/iOS/Android; **requires paid Plus/Pro/Enterprise licence key (not in Community)**; some edits still full-reload the element ([blog](https://avaloniaui.net/blog/hot-reload-ga)). Free alternative: community HotAvalonia (named in same post). VS Code extension free; IDE previewers in Rider/VS.
- Build times: insufficient data. [INFERENCE] .NET incremental builds of a few hundred XAML views are seconds-to-tens-of-seconds; compiled bindings default adds compile-time cost.

**10. Embedding a webview**
- `NativeWebView` (OSS, MIT, repo `Avalonia.Controls.WebView`, 134 stars, 12.1.1 on 2026-10-12): Windows = WebView2 (Chromium), **macOS/iOS = WKWebView**, Linux = WPE WebKit or WebKitGTK (4.1), Android. Bidirectional JS (`InvokeScript`, `WebMessageReceived`/`invokeCSharpAction`), `WebResourceRequested`, cookies, print/PDF. Was a paid component until 12.0 ([docs](https://docs.avaloniaui.net/docs/app-development/embedding-web-content), [open-source post](https://avaloniaui.net/blog/the-avalonia-webview-is-going-open-source)). Implementation: `NativeControlHost` for native handles plus composition host for offscreen buffers (README).
- Caveats [INFERENCE]: on macOS this is the same WKWebView Tauri uses (inherits wry-type WKWebView issues cited in prior repo research); Avalonia controls cannot be layered over a native-hosted webview without the offscreen path; Ubuntu lacks WPE so Linux falls back to WebKitGTK.
- So "Avalonia shell + WebView for xyflow/ECharts pages" works but equals Tauri's architecture with a C# host and a heavier runtime.

**11. Rust interop and Python/HTTP**
- Rust to .NET: [csbindgen](https://github.com/Cysharp/csbindgen) (MIT, 962 stars, v1.9.8 2026-05-21; generates C# P/Invoke from `extern "C"`), [uniffi-bindgen-cs](https://github.com/NordSecurity/uniffi-bindgen-cs) (Nord Security, **MPL-2.0**, 191 stars, v0.12.0+uniffi 0.32 2026-11-09; listed as third-party C# binding in [uniffi-rs](https://github.com/mozilla/uniffi-rs)). Both usable; 3rd-party maturity.
- For `emsd`/`ezc-agent`: .NET has `UnixDomainSocketEndPoint` ([API](https://learn.microsoft.com/en-us/dotnet/api/system.net.sockets.unixdomainsocketendpoint)), `ClientWebSocket` and `HttpClient` natively, so the existing `ezc-wire` WebSocket/stdio protocol and the FastAPI backend are reachable without FFI [INFERENCE]; the Rust core would stay a separate process and a C# client of `ezc-wire` must be written (no code sharing with Rust types unless csbindgen/UniFFI is used).
- macOS packaging: Parcel (Plus tier; free essential tier for non-commercial) automates bundle/sign/notarize/DMG ([macOS deployment](https://docs.avaloniaui.net/docs/deployment/macos)).

**12. Notable apps**
- Avalonia showcase: Devolutions Remote Desktop/PAM, **JetBrains dotMemory & dotTrace**, Icons8 Lunacy, LINQPad, Unity (Plastic SCM), Fluent Search, an Industrial HMI platform, **PixiEditor** (node-based 2D graphics editor, 8.1k stars, LGPL-3.0) ([showcase](https://avaloniaui.net/showcase), [PixiEditor](https://github.com/PixiEditor/PixiEditor)). Not verified in this pass: Rider, Wasabi, Ryujinx, AvaloniaILSpy. No power-systems/EMS/CAD example found; PixiEditor and the HMI platform are the nearest data-heavy graph-editing precedents.

**13. Verdict and effort [INFERENCE]**
Avalonia 12 is the only native toolkit that actually runs on macOS, Windows and Linux with Skia/Metal rendering, a funded vendor, MIT core, a ScottPlot 5 Avalonia control that handles our point counts, NodeEditor/Nodify ports, Dock and a WebView fallback. But the gap against the current stack is large: (a) the UI becomes C#/XAML so the React/Tailwind/shadcn investment and the **web target** vanish unless you keep two UIs; (b) the best controls for dense grids, markdown and charts are paid (Pro €899/seat/yr, i.e. TreeDataGrid, Markdown Viewer, Charts) or less proven; (c) macOS IME/a11y are still being patched in 2026; (d) the owner's "Rust core + JS view" principle is abandoned.
Effort (1 senior engineer unless stated, rough): design-system/token port + ~60 core controls 4-6 pw; node editor port of 7k lines onto NodeEditor/Nodify-Avalonia (props panel, tree, palette, undo, shortcuts, typed connections) 8-12 pw; charts/dashboards/heatmaps/linked cursors/export 8-12 pw; 34 pages at ~1-2 pw each 35-60 pw; agent chat (streaming markdown, cards, `ezc-wire` client) 4-6 pw; map/3D via WebView 3-4 pw; IME/a11y/packaging/QA 6-8 pw. **Total about 70-110 person-weeks (roughly 16-26 person-months)**; hybrid "Avalonia shell + WebView for editor and chart pages" is 8-12 pw but is Tauri with extra steps.

**14. Biggest risks / dealbreakers**
- Loss of the web target and the 414-component React asset; two UI codebases if web is required.
- Paid core controls: TreeDataGrid archived to Pro; Markdown Viewer/Charts Pro; Hot Reload Plus+; Community tier now non-commercial ([retiring-accelerate](https://avaloniaui.net/blog/retiring-accelerate)). Pricing can change again; the vendor reversed course twice in 12 months (WebView and Wayland went free, TDG went paid).
- macOS IME/composition bugs (above); Vietnamese Telex on macOS unverified.
- LiveCharts2 (largest OSS chart lib) lags Avalonia 12; FluentAvalonia and AvaloniaEdit needed manual patching at the 12.0 preview stage ([12.0 blog quote](https://avaloniaui.net/blog/avalonia-12)); ecosystem churn at major versions.
- No xyflow-grade editor; bus factor 1 on NodeEditor/Dock (wieslawsoltes) and Nodify ports.
- Own-drawn UI: no native look, own text engine, accessibility via custom bridge; Wayland still experimental.

---

## 2. .NET MAUI 11

### .NET MAUI
**1. Version, licence, maturity, platforms**
- `dotnet/maui` **11.0.0 (2026-11-10)**, 11.0.10 (2026-11-11), 10.0.130 (2026-11-09); MIT; 23.3k stars ([releases](https://github.com/dotnet/maui/releases)). Microsoft-backed, monthly servicing; roadmap page lists continued investment (CoreCLR default runtime in .NET 11, NativeAOT opt-in, diagnostics, Copilot tooling; wiki last edited 2025-11-25) ([roadmap](https://github.com/dotnet/maui/wiki/Roadmap), [.NET 11 what's new](https://learn.microsoft.com/en-us/dotnet/maui/whats-new/dotnet-11)).
- **Desktop = Windows (WinUI 3) and macOS via Mac Catalyst only**; mobile Android/iOS; Tizen by Samsung; **no Linux** ([supported platforms](https://learn.microsoft.com/en-us/dotnet/maui/supported-platforms?view=net-maui-10.0)). Mac Catalyst = iPad UIKit app on macOS, not AppKit [background knowledge, not re-verified here].
- Linux/WASM: Avalonia is building a MAUI backend with Microsoft guidance, announced 2025-11-11 ([post](https://avaloniaui.net/blog/net-maui-is-coming-to-linux-and-the-browser-powered-by-avalonia)); repo `Avalonia.Controls.Maui` 129 stars, active 2026-11-10; 12.1 added `Avalonia.WinUI` for embedding Avalonia in WinUI apps.
- Commitment signal: Microsoft ships MAUI on the .NET cadence, but desktop issues remain open (e.g. Mac Catalyst keyboard navigation accessibility #30623 open since 2025-07; Blazor Hybrid on Linux #11738 open since 2022). I found **no official statement of desktop prioritisation** (insufficient data).

**2. Node editor**: none for MAUI. [INFERENCE] would be custom GraphicsView/SkiaSharp or a WebView.
**3. 2D/3D/GPU**: `Microsoft.Maui.Graphics` + SkiaSharp (`SKCanvasView`); no 3D.
**4. Charting**: Syncfusion/Telerik MAUI charts (paid, below), LiveCharts2 and OxyPlot-class libraries via SkiaSharp; ScottPlot has a MAUI control (quickstart lists MAUI). Point-count benchmarks on Mac Catalyst: insufficient data.
**5. Docking/grids**: no docking; DataGrid via Syncfusion/Telerik (paid) or CommunityToolkit.
**6. Rich text**: Label with FormattedString only; markdown needs a library or WebView. No code-editor widget.
**7. IME/a11y**: native UIKit text input (Catalyst) so IME is system-grade [INFERENCE]; a11y inherits UIKit/WinUI; keyboard navigation gaps on Catalyst (#30623).
**8. Theming**: XAML resource dictionaries, AppThemeBinding, no CSS (MAUI supports a limited CSS subset [background knowledge, unverified here]).
**9. Hot reload**: XAML + C# hot reload in VS/VS Code; Android/iOS hot reload in .NET 11 ([.NET 11 notes](https://learn.microsoft.com/en-us/dotnet/maui/whats-new/dotnet-11)).
**10. Webview**: `HybridWebView` hosts any JS SPA (the docs literally use React as the example), `BlazorWebView`; Windows = WebView2, iOS/Mac Catalyst = WKWebView ([HybridWebView](https://learn.microsoft.com/en-us/dotnet/maui/user-interface/controls/hybridwebview), [Blazor Hybrid](https://learn.microsoft.com/en-us/aspnet/core/blazor/hybrid/)). Reusing the React editor in it is feasible.
**11. Rust interop**: same csbindgen/UniFFI-cs P/Invoke as Avalonia; no Rust-native path.
**12. Notable apps**: none data-heavy/scientific verified in this pass (insufficient data).
**13. Verdict**: not a fit. Mobile-first, no Linux, Catalyst desktop. Rebuild effort comparable to Avalonia (70-110 pw) with fewer desktop controls and no node-editor ecosystem [INFERENCE].
**14. Risks**: Catalyst limits, desktop second-class, no Linux, MAUI-on-Avalonia backend still immature.

---

## 3. WPF (.NET 9/10/11)

### WPF
**1.** `dotnet/wpf` MIT, 7.8k stars, v9.0.23 (2026-11-10 servicing); ships yearly with .NET (WPF .NET 10 docs updated 2026-02) ([WPF .NET 10](https://learn.microsoft.com/en-us/dotnet/desktop/wpf/whats-new/net100)). Fluent style support "still in progress". **Windows only** (no macOS/Linux except via paid XPF).
**2. Node editor: best in class.** [Nodify](https://github.com/miroiu/nodify) 2k stars MIT v7.3.0 (2026-04-23): "highly performant controls for node-based editors designed for MVVM" ([README](https://github.com/miroiu/nodify)). Also Syncfusion Diagram SDK ($959/dev/yr, see pricing) and yFiles for WPF (price insufficient data).
**3. Canvas/GPU**: Direct3D-backed retained mode; `D3DImage` interop. 3D built in (Viewport3D, weak).
**4. Charting: richest.** SciChart WPF (DirectX11, "fastest" [vendor]), LightningChart .NET v12.6.1 (from US$1,375), DevExpress/Telerik/Syncfusion charts, ScottPlot.WPF, LiveCharts2, OxyPlot. Heatmaps/linked cursors all available. Prices: see section 6.
**5. Docking/grids**: AvalonDock (OSS), DevExpress ($1,099.99 WPF), Telerik, Syncfusion; mature virtualized grids (DevExpress/Telerik/Syncfusion paid; built-in DataGrid).
**6. Rich text/markdown**: RichTextBox, FlowDocument; MdXaml/Markdig.Wpf; AvalonEdit (original) code editor.
**7. IME/a11y**: TSF-based IME and UIA, the reference implementation for Windows accessibility [INFERENCE]; macOS irrelevant.
**8. Theming**: ResourceDictionary themes; no CSS.
**9. Hot reload**: XAML and .NET Hot Reload, mature.
**10. Webview**: WebView2 (Chromium, evergreen/fixed) ([docs](https://learn.microsoft.com/en-us/microsoft-edge/webview2/)); `BlazorWebView` for WPF.
**11. Rust**: P/Invoke/csbindgen on Windows.
**12. Notable apps**: PSCAD requires Microsoft .NET Framework + VC++ runtimes (prerequisite page, not an explicit UI statement; [from prior repo evidence](ui-stack.md) citing [PSCAD KB 753](https://www.pscad.com/knowledge-base/article/753)). PowerFactory is C++/Qt (same repo evidence). Other WPF engineering apps (ETAP etc.): insufficient data.
**13. Verdict**: a technically excellent but **Windows-only** option; reject for a macOS-first product. Only via XPF (€29,500/app [vendor]) would it run on macOS, and it needs a WPF codebase we do not have.
**14. Risks**: platform lock; Microsoft's own investment now directed at WinUI/WinAppSDK (WPF gets maintenance + Fluent theming).

---

## 4. WinUI 3 / Windows App SDK 2.x

### WinUI 3
**1.** WindowsAppSDK **v2.6.5 (2026-11-03)** stable, 2.6.6-exp (2026-11-07), 1.8.12 (2026-09-24); `microsoft-ui-xaml` MIT 8.6k stars ([releases](https://github.com/microsoft/WindowsAppSDK/releases)); requires Windows 10 1809+. **Windows only.**
**2. Node editor**: none known (insufficient data). **3. Canvas**: Win2D / Composition / SwapChainPanel. **4. Charts**: ScottPlot.WinUI, Syncfusion, Telerik, LiveCharts2 WinUI. **5. Docking**: none native; DataGrid lives in CommunityToolkit (`CommunityToolkit/Windows`, 1.1k stars; open issue #725 DataGrid not working in XAML Islands). **6. Rich text**: RichEditBox. **7. IME/a11y**: native TSF/UIA. **8. Theming**: XAML ThemeResources, Fluent. **9. Hot reload**: XAML Hot Reload. **10. Webview**: WebView2. **11. Rust**: `windows-rs` is native Rust on Windows, C# P/Invoke otherwise.
**12. Notable apps** (all Microsoft/community, Windows): Files (46.6k stars, MIT), PowerToys (140.9k, MIT), Windows Terminal (105.4k, MIT) (GitHub API; UI-toolkit details per repo not re-verified).
**13. Verdict**: reject (Windows-only); same 70-110 pw rebuild with fewer controls than WPF.
**14. Risks**: Windows lock; historically unstable story (UWP to WinUI 3 to WinAppSDK 2.x); fewer third-party controls than WPF.

---

## 5. JavaFX (OpenJFX)

### JavaFX
**1.** OpenJFX **27 GA Sept 2026 (27.0.1 Oct 2026)**, requires JDK 25+; LTS-line 25.0.5; 26.0.2 and 28-EA also published ([Gluon release table](https://gluonhq.com/products/javafx/), [Maven metadata](https://repo1.maven.org/maven2/org/openjfx/javafx-controls/maven-metadata.xml)). Licence **GPLv2 + Classpath Exception** (`openjdk/jfx`, 3.3k stars, [openjfx.io](https://openjfx.io/)); free signed builds from Gluon, paid LTS contracts from Gluon. Platforms Windows/macOS/Linux, iOS/Android via Gluon.
**2. Node editor**: nothing mature: `sirolf2009/fxgraph` 84 stars last push 2021; Eclipse GEF repo 125 stars last push 2024-11; yFiles has no JavaFX product that I verified. Would be custom on Pane/Canvas.
**3. Canvas/GPU**: Prism pipeline; **Metal is default on macOS in JavaFX 27** (replaces ES2/OpenGL; `-Dprism.order=es2` to revert) ([release notes 27](https://github.com/openjdk/jfx/blob/master/doc-files/release-notes-27.md), [PR #2050 merged for 27](https://github.com/openjdk/jfx/pull/2050)). Built-in 3D scene graph (SubScene, MeshView) plus FXyz library.
**4. Charting**: built-in `LineChart` etc. are node-per-point and slow at 10^5 points [INFERENCE, common knowledge, not re-verified]. **Chart-fx** (GSI/FAIR, [repo](https://github.com/fair-acc/chart-fx), LGPL-3.0, 616 stars): "real-time 25 Hz update rates for data sets with a few 10 thousand up to 5 million data points" [vendor/README]; renderers include heatmaps, zoomer, cross-hair, CSV export; **last release 11.3.1 on 2024-03-08**. Gluon-hosted mapping (Gluon Maps).
**5. Docking/grids**: docking: `SnapFX` (24 stars, 2026-04-29) and abandoned forks (DockFX/DndDockFX 2018-2020). Grids: built-in `TableView` (virtualized; release 27 fixes slow selection performance), ControlsFX (1.7k, BSD-3) ([27 notes](https://github.com/openjdk/jfx/blob/master/doc-files/release-notes-27.md)).
**6. Rich text/code**: `RichTextArea` (new control, still adding attributes in 27); RichTextFX (1.3k, BSD-2) code editor; WebView for markdown.
**7. IME/a11y**: macOS NSAccessibility protocols still being implemented in 27 (NavigableStaticText and hyperlink protocols in the [27 release notes](https://github.com/openjdk/jfx/blob/master/doc-files/release-notes-27.md); Table protocol [#2217](https://github.com/openjdk/jfx/pull/2217) closed 2026-07); open assertion [#2360](https://github.com/openjdk/jfx/pull/2360) (2026-11). Windows UIA exists; Linux a11y depth: insufficient data. Vietnamese IME: insufficient data (an older macOS IME deadlock [#1327](https://github.com/openjdk/jfx/pull/1327) in JFXPanel was closed 2024-01).
**8. Theming**: **real CSS** (JavaFX CSS reference); [AtlantaFX](https://github.com/mkpaz/atlantafx) (1.5k, MIT, SASS, "looked-up color variables") gives light/dark themes. JavaFX 27 adds conditional stylesheet imports and media queries. Closest to the CSS token model among native toolkits, though it is a restricted `-fx-` subset [INFERENCE].
**9. Hot reload**: JVM HotSwap for code (JBR/DCEVM), no XAML-style live UI reload; FXML reload via tools [INFERENCE]; build times fast (Maven/Gradle) [INFERENCE, insufficient data].
**10. Webview**: `javafx.scene.web.WebView` embeds **WebKit** (bumped to WebKit 620.1 in 2026) on all desktops, with crash/regression tracker entries (#2292 JVM crash on copy in WebView, #2245 `startViewTransition` crash, #2111 GIF animation) ([jfx PRs](https://github.com/openjdk/jfx/pulls)); reusing xyflow/ECharts there is feasible but WebKit version lags system Safari.
**11. Rust**: JNI/Panama FFM (JDK 22+) or `jni-rs`; no UniFFI-for-JVM issue (UniFFI has Kotlin bindings, usable) [INFERENCE]. Packaging: `jpackage` (JEP 392, msi/exe, pkg/dmg, deb/rpm) ([JEP 392](https://openjdk.org/jeps/392)); native image via Gluon's GraalVM `gluonfx-maven-plugin` (BSD-3, 244 stars, active 2026-11-09).
**12. Notable apps**: Scene Builder (Gluon, 827 stars), JabRef (4.9k stars, MIT, active 2026-11-11) ([repos](https://github.com/JabRef/jabref)); Gephi is GPL-3 (6.7k stars) but UI toolkit not verified here, and Bitwig not verified (omitted). OpenJFX showcase mentions "Hero 1.0 CAD application".
**13. Verdict**: not recommended; best theming and a real 3D scene graph, but no node editor/docking ecosystem, thin charting, JVM sidecar, no web path. Rebuild 90-140 pw [INFERENCE] because editor, docking and charts are all custom.
**14. Risks**: ecosystem thinness, GPL+CE obligations on JavaFX modules, JDK 25 floor, WebKit lag, a11y gaps on macOS.

---

## 6. Commercial component prices (verified page reads, 2026-11-11)
| Vendor | Product/price (USD unless noted) | Platforms relevant | Source |
|---|---|---|---|
| Syncfusion | Grid, Chart, Scheduler, Gantt, Rich Text, **Diagram** SDKs each **$959/dev/yr** incl. business support; free Community licence for <$1M revenue, <=5 devs, <=10 employees, <$3M outside capital | WPF, WinUI, MAUI (no Avalonia seen) | [products](https://www.syncfusion.com/sales/products), [community](https://www.syncfusion.com/products/communitylicense) |
| Telerik DevCraft | UI **$1,149**, Complete $1,299, Ultimate $1,649 per dev/yr (UI for WPF, WinUI, MAUI, WinForms) | WPF, WinUI, MAUI | [devcraft](https://www.telerik.com/purchase/devcraft) |
| DevExpress | WPF **$1,099.99**, WinForms $1,099.99, DXperience $1,699.99, Universal $2,299.99 | WPF/WinForms | [buy](https://www.devexpress.com/buy/) |
| LightningChart .NET | from **$1,375** (Bronze, 1 platform, XY) | WPF/WinForms/UWP | [pricing](https://lightningchart.com/net-charts/pricing/) |
| SciChart | per developer, perpetual with annual support; price not retrievable (403/404) | WPF, XPF Linux, macOS/iOS native, JS | [guide](https://www.scichart.com/scichart-pricing-licensing-guide/) |
| yFiles for Avalonia | quote | Avalonia 12+ | [yFiles](https://www.yfiles.com/the-yfiles-sdk/dotnet/yfiles-for-avalonia) |
| Avalonia XPF | €29,500 / app (Business) | WPF on macOS/Linux | [XPF](https://avaloniaui.net/xpf) |

## 7. Bottom line for the owner [INFERENCE]
1. Among .NET options only **Avalonia 12** meets macOS-first. MAUI (Catalyst, no Linux), WPF and WinUI 3 (Windows-only) fail the platform requirement; the strongest component ecosystems (SciChart WPF, Nodify, DevExpress) are exactly the Windows-only ones.
2. Avalonia needs about 16-26 person-months to reach parity, drops the web target, and leaves the macOS IME (Vietnamese Telex) unproven. A hybrid with `NativeWebView` for the xyflow editor/ECharts pages reduces effort but replicates the Tauri architecture with a C# host instead of a Rust host.
3. JavaFX offers the CSS-like theming and Metal on macOS but has no editor/docking ecosystem.
4. A 1-day Avalonia spike worth doing if a native option is still wanted: macOS Telex typing in `TextBox` + `AvaloniaEdit`, ScottPlot `Signal` 87,600 x 12 with pan/zoom and shared-axis, NodeEditor with 2k nodes/5k edges, and `NativeWebView` loading the existing xyflow page.

## Sources
- https://avaloniaui.net/blog/avalonia-12
- https://avaloniaui.net/blog/release-12-1
- https://avaloniaui.net/blog/retiring-accelerate
- https://avaloniaui.net/pricing
- https://avaloniaui.net/blog/hot-reload-ga
- https://avaloniaui.net/blog/year-one-devolutions
- https://avaloniaui.net/blog/security-incident-oct26
- https://avaloniaui.net/blog/the-avalonia-webview-is-going-open-source
- https://avaloniaui.net/blog/net-maui-is-coming-to-linux-and-the-browser-powered-by-avalonia
- https://avaloniaui.net/blog/avalonia-partners-with-google-s-flutter-t-eam-to-bring-impeller-rendering-to-net
- https://avaloniaui.net/charts , /tree-data-grid , /markdown-viewer , /xpf , /showcase
- https://github.com/AvaloniaUI/Avalonia/releases/tag/12.0.0
- https://github.com/AvaloniaUI/Avalonia/issues/22168 , /issues/12446 , /pull/21601
- https://github.com/AvaloniaUI/Avalonia.Controls.TreeDataGrid , /Avalonia.Controls.WebView , /AvaloniaEdit , /Avalonia.Controls.Maui
- https://github.com/wieslawsoltes/NodeEditor , /Dock ; https://github.com/BAndysc/nodify-avalonia ; https://github.com/trrahul/nodify-avalonia ; https://github.com/miroiu/nodify ; https://github.com/Oaz/AvaloniaGraphControl
- https://github.com/whistyun/Markdown.Avalonia ; https://github.com/amwx/FluentAvalonia ; https://github.com/irihitech/Semi.Avalonia ; https://github.com/kikipoulet/SukiUI ; https://github.com/Mapsui/Mapsui ; https://github.com/PixiEditor/PixiEditor
- https://docs.avaloniaui.net/docs/app-development/accessibility , /embedding-web-content , /performance ; /docs/platform-specific-guides/macos ; /docs/deployment/macos ; /docs/graphics-animation/custom-rendering ; /docs/styling/{styles,theme-variants,control-themes} ; /docs/avalonia12-breaking-changes ; /controls/web/nativewebview ; /controls/data-display/structured-data/datagrid ; /controls/data-display/charts/
- https://scottplot.net/faq/ , /faq/scatter-vs-signal/ , /cookbook/5/ , /quickstart/avalonia/ ; https://github.com/ScottPlot/ScottPlot
- https://github.com/Live-Charts/LiveCharts2 (+ issues/2117) ; https://livecharts.dev/ ; https://github.com/oxyplot/oxyplot ; NuGet metadata (api.nuget.org flatcontainer) for ScottPlot.Avalonia, LiveChartsCore.SkiaSharpView.Avalonia, OxyPlot.Avalonia, FluentAvaloniaUI
- https://www.scichart.com/ , /avalonia-xpf-chart-features/ , /scichart-pricing-licensing-guide/ , /licensing-scichart-wpf/
- https://lightningchart.com/net-charts/ , /net-charts/pricing/
- https://www.syncfusion.com/sales/products , /products/communitylicense ; https://www.telerik.com/purchase/devcraft ; https://www.devexpress.com/buy/ ; https://www.actiprosoftware.com/products/controls/avalonia ; https://www.yfiles.com/the-yfiles-sdk/dotnet/yfiles-for-avalonia
- https://github.com/Cysharp/csbindgen ; https://github.com/NordSecurity/uniffi-bindgen-cs ; https://github.com/mozilla/uniffi-rs
- https://learn.microsoft.com/en-us/dotnet/maui/supported-platforms?view=net-maui-10.0 ; /dotnet/maui/whats-new/dotnet-11 ; /dotnet/maui/user-interface/controls/hybridwebview ; /aspnet/core/blazor/hybrid/ ; /dotnet/desktop/wpf/whats-new/net100 ; /microsoft-edge/webview2/ ; /dotnet/api/system.net.sockets.unixdomainsocketendpoint
- https://github.com/dotnet/maui (+ wiki/Roadmap) ; https://github.com/dotnet/wpf ; https://github.com/microsoft/WindowsAppSDK ; https://github.com/microsoft/microsoft-ui-xaml ; https://github.com/CommunityToolkit/Windows
- https://openjfx.io/ ; https://gluonhq.com/products/javafx/ ; https://github.com/openjdk/jfx (release-notes-27.md, pull/2050) ; https://repo1.maven.org/maven2/org/openjfx/javafx-controls/maven-metadata.xml ; https://openjdk.org/jeps/392
- https://github.com/fair-acc/chart-fx ; https://github.com/mkpaz/atlantafx ; https://github.com/gluonhq/gluonfx-maven-plugin ; https://github.com/gluonhq/scenebuilder ; https://github.com/JabRef/jabref ; https://github.com/ControlsFX/controlsfx ; https://github.com/FXMisc/RichTextFX ; https://github.com/Beowolve/SnapFX
- Repo: docs/research/platform/ui-stack.md (PSCAD/PowerFactory evidence), citing https://www.pscad.com/knowledge-base/article/753


---

# Appendix C — Flutter desktop and Compose Multiplatform desktop

# D2 part: Flutter desktop + Compose Multiplatform Desktop (research as of 2026-11-11)

Legend: [vendor] = vendor/maintainer claim; [INFERENCE] = my reasoning; "insufficient data" = nothing citable found.
App requirements R1-R5 are those in the assignment (editor, agent chat, Python backend, charts, 34 pages / 414 components / IME).

**Correction to the brief:** `webview_flutter` 4.14.1 (2026-07-07) now lists **macOS** (WKWebView, macOS 10.15+) alongside Android/iOS; it still has **no Windows/Linux** implementation ([pub API platforms: android, ios, macos], [README table]).

---

## Part A - Flutter desktop

### Flutter
1. **Version / licence / maturity / platforms**
   - Stable **3.47.9**, released 2026-10-29, Dart 3.13.7 (from the official `releases_macos.json`; the GitHub "latest release" API is stale: its newest tag is 3.19). Beta 3.50.0-0.4.pre (2026-11-04); 3.50 is scheduled for "November, 2026" ([release archive], [releases json]). Quarterly cadence: 3.41 Feb, 3.44 May, 3.47 Aug 2026.
   - BSD-3, free. 181k stars, 13.5k open issues ([GitHub]). Google-backed; **Canonical is now lead maintainer / "Strategic Steward" of Flutter Desktop** (3.44, May 2026) and owns the Linux/Windows/macOS embedders ([3.44 blog]). Flutter claims 1.5M monthly devs, 1,700+ contributors [vendor].
   - Platforms: Windows, macOS, Linux, web, iOS, Android. Min macOS is **12** from 3.47; Intel-Mac support is being wound down (CLI warns now, "will become errors in a future release"; `--enable-macos-arm64-only`) ([3.47 blog]). Matters if lab machines include Intel Macs.
   - Risk: Material/Cupertino are being decoupled to `material_ui`/`cupertino_ui` 1.0 packages; the in-SDK copies "scheduled for formal deprecation in the upcoming Fall stable release in November" ([3.47 blog]). Even Syncfusion charts 35.1.46 now depends on `material_ui ^1.7.0` ([pub charts]). Expect one ecosystem-wide migration wave right now.
2. **Node/graph editors** (pub.dev + GitHub, 2026-11-11):

   | Package | Ver / date | Stars | Licence | Notes |
   |---|---|---|---|---|
   | `vyuh_node_flow` | 0.32.0 / 2026-08-30 | 206 | MIT | "Inspired by React Flow": ports (shapes/positions), typed generic node data, connection validation demo, bezier/smoothstep/step/straight edges, minimap, annotations, LOD at zoom, keyboard shortcuts, JSON save/load, read-only mode, MobX reactivity. pub: 168 likes, 8k dl/30d ([README]). **Pre-1.0**. |
   | `flutter_flow_chart` | 4.1.1 / 2025-12-17 | 243 | MIT | Draggable flowchart elements + arrows; simpler (no ports/typing) ([pub]). |
   | `diagram_editor` | 1.0.0 / 2026-03-17 | 143 | MIT | Pan/zoom, links, serialization, type-safe components ([pub]). |
   | `fl_nodes` | 0.5.0+1 / 2025-10 | 191 | MIT | **Discontinued on pub, repo archived** - do not use. |
   | `graphview` | 1.5.1 / 2025-10 | ~470 | - | Auto-layout viewer (tree/layered), not an editor. |
   - Versus xyflow 12: closest is vyuh_node_flow, a single-maintainer-org 0.x project with 206 stars. Custom nodes with embedded forms are possible because nodes are ordinary widgets [INFERENCE]; undo history, properties panel, tree view, palette, context menus would be app code (as today in the React app, but re-written). **10k-edge performance: insufficient data** (only the vendor claim "high-performance... LOD").
3. **2D/3D canvas & GPU:** `CustomPainter`/`Canvas` + `FragmentShader` (GLSL) on Impeller. Impeller is the **default on macOS (Metal), Windows and Linux (Vulkan) since 3.47** (opt-out flags documented; "fallback options will be removed in a future release"), plus SDF text rendering and wide-gamut on macOS ([3.47 blog], [Impeller docs]). 3D: `flutter_scene` 0.24.3 (2026-10-09, "built on Flutter GPU", glTF/PBR; pre-1.0), `three_js` 0.3.0 (port of three.js) - both immature vs three.js [pub]. Maps: `flutter_map` 8.3.2 (pure Dart, cross-platform) works on desktop; **`maplibre_gl` 0.28.0 and `maplibre` 0.3.7 list only android/ios/web (no desktop)**; no deck.gl equivalent ([pub]). For a 3D/geo view the realistic path is a webview or flutter_map.
4. **Charting (8,760 x 12; 87,600 pts):**
   - `fl_chart` 1.3.1 (2026-11-09), MIT, 7.6k stars, 7.2k pub likes, 2.27M dl/30d: line/bar/pie/scatter/radar/candlestick, **no heatmap, no decimation** documented. Zoom/pan is not first-class: open issues #1937 "Memory bloat/leak when using zoom multiple times on LineChart and app freeze" (2025-05), #1928 "Expose visible X range after zoom/pan", #2141 "TextPainters never disposed" (2026-11-04); a `ChartRangeSelector` was only closed as completed 2026-11-08 (#1906) ([fl_chart issues]). Linked cursors/zoom across 12 series = custom work. **Documented 87,600-pt performance: insufficient data.**
   - **Syncfusion Flutter Charts** 35.1.46 (2026-11-11): 30+ chart types incl. `FastLineSeries` ("loads faster than LineSeries... large number of points"; no point counts published), zoom/pan, trackball ([FastLine docs], [README]). **Heatmap not in its listed chart types** (README mentions box-and-whisker, histogram, waterfall, candle; no heatmap) - insufficient data. Licence: commercial, **or** Community License only for <$1M revenue, <=5 developers, <=10 employees; "Any government-related organization (i.e., funded by tax dollars) is not eligible"; open-source use requires registering first; Flutter is an "add-on benefit" of the UI suite ([community licence], [LICENSE]). **A TU/e lab is plausibly tax-funded -> likely ineligible [INFERENCE]; assume a paid licence (price: sales quote, not published).**
   - `graphic` 2.7.0 (2026-02-25, MIT, 1.8k stars; grammar-of-graphics), `interactive_chart` 0.3.6 (2025), `community_charts_flutter` 1.0.4 (2024-05, community fork of charts_flutter - stale), `flutter_echarts` 2.5.0 (2023-08; webview-based, stale) ([pub]).
   - Net: no Flutter chart lib matches ECharts for decimation + linked dataZoom + heatmap; expect custom `CustomPainter` with LTTB/min-max decimation done in Rust/Dart [INFERENCE].
5. **Docking / data grids**
   - Docking: `docking` 1.16.2 (2026-03-18, MIT, 65 stars, 75 likes; split + tabs) ([pub], [GitHub]); `multi_split_view` (MIT, 191 stars). Flutter's experimental multi-window API can reach native `HWND/NSWindow/GtkWindow` handles; the 3.47 blog shows a community "Dockable Panes" demo on Windows ([3.47 blog]).
   - Grids: `two_dimensional_scrollables` 0.5.6 (2026-11-02, first-party `TableView`/`TreeView`: lazy, infinite rows/cols, pinned rows/cols, merged cells; no sort/filter/edit) ([README]); `pluto_grid` 8.1.0 (2025-12-12, MIT, 744 stars, 1k likes; sort/filter/frozen cols); **`syncfusion_flutter_datagrid` 35.1.46 is paid/community-gated** (same licence).
6. **Rich text / markdown / code editor:** `flutter_markdown` **is discontinued** (0.7.7+1, 2025-05; replaced by `flutter_markdown_plus` 1.0.12, BSD-3, 74 stars) ([pub]). Best fit for the agent chat: `gpt_markdown` 1.4.1 (2026-11-04, BSD-3, 190 stars, 342 likes, 172k dl/30d): streaming-aware ("settled segments reused while the live tail updates"; 31x faster per update at 12 KB vs 1.2.1 [vendor]), LaTeX, tables, syntax-highlighted code with copy, custom inline components, selection, 530/652 CommonMark examples pass [README]. `flutter_widget_from_html` 0.17.4 (2026-09, MIT, 781 stars) renders HTML natively. Code editors: `re_editor` 0.10.0 (2026-07-01, MIT, 762 stars; from Reqable; own layout/painting, folding, large-text focus) and `flutter_code_editor` 0.3.5 (Akvelon, Apache-2.0, 297 stars, last push 2025-09) ([READMEs]). Approval cards = ordinary widgets.
7. **IME / Unicode / Vietnamese; a11y**
   - Vietnamese on desktop: #82673 "Unicode Telex - Vietnamese keyboard with desktop" (macOS+Windows; third-party GoTiengViet/UniKey) was **fixed** (engine PR #32302, closed 2022-07-14) ([issue]). #95923 "[Windows Web] Telex IME causes crashes" is still open (2021). No open macOS-desktop Vietnamese-specific issue found; **built-in macOS Telex behaviour in 3.47 not verified - insufficient data -> do a 1-day spike.**
   - Open macOS composition bugs that touch an editor with shortcuts: #190525 "[macOS] Enter that commits IME conversion also triggers Shortcuts (does not happen on Windows)" (found in 3.44, opened 2026-08-04); #153895 accent-panel invalid char; #153065/#149379 Japanese IME duplication; #124966 `updateEditingValue` not called for Chinese (2023); #104950 composing backspace; #108256 Khmer backspace ([issue list]).
   - Accessibility: official docs list VoiceOver (macOS), Narrator/NVDA/JAWS (Windows), Orca (Linux) as targets ([a11y docs]); 3.44/3.47 mostly mobile/web a11y polish. Desktop semantics are Flutter's own semantics tree bridged to platform APIs; **no AccessKit equivalent needed**. Quality for dense data tables/diagram canvases = insufficient data (custom painters need manual Semantics).
8. **Theming vs CSS tokens:** `ThemeExtension<T>` with `copyWith`/`lerp` is the sanctioned way to add custom token sets to `ThemeData` ([API]). Style Dictionary ships a `flutter/class.dart` format ([SD formats]), so `globals.css` tokens -> Dart const classes is a build-step job [INFERENCE]. No Tailwind-like utility styling; Tailwind-style classes would become widget constructors/`Theme.of(context).extension<Tokens>()`. Material is mid-decoupling (see 1).
9. **Hot reload / dev speed:** stateful hot reload on desktop in debug ([hot reload docs]); 3.44 added "Agentic Hot Reload" (MCP server connects coding agents to running apps) ([3.44 blog]); Widget Previews stable in 3.47 ([3.47 blog]). Desktop cold build times: insufficient data (no benchmark found). Dartmouth Ocean Technologies calls hot reload "the single biggest productivity win" [vendor case study].
10. **Webview embedding (to reuse xyflow/ECharts pages):**
   - macOS: official `webview_flutter` -> `webview_flutter_wkwebview` 3.27.2 (2026-10-20; endorsed) (WKWebView, macOS 10.15+). Open bug #184557 "[macOS] WebView keep receive Enter keydown" (2026-11-05) [issue].
   - Windows: first-party none. Community `webview_flutter_windows` 1.3.1 (2026-11-02, WebView2, author omar-hanafy, **not** flutter.dev) ; `webview_windows` 0.4.0 (2024-02, stale). Linux: `webview_flutter_linux` 0.1.0-dev.2 (2026-08, WPE WebKit, dev).
   - `flutter_inappwebview` 6.1.5 stable (2024-10-08) covers android/ios/macos/web/windows (WebView2, needs NuGet CLI); **6.2.0-beta.3 (2026-02-04)** adds Linux (WPE WebKit) ([README]; 3.8k stars, Apache-2.0, last push 2026-02-10).
   - `webview_cef` 0.6.2 (2026-08-25, Apache-2.0, 245 stars; macOS/Windows/Linux, bundles CEF); `desktop_webview_window` 0.4.2 (2026-11-06; separate native window, not embedded).
   - Flutter's own plan: none published for first-party Windows/Linux webview (no issue found among open `p: webview` items with Windows/Linux titles) - insufficient data. Net: macOS-first reuse is viable; cross-desktop reuse relies on beta/community plugins.
11. **Rust interop & Python/FastAPI**
   - `flutter_rust_bridge` **2.13.0** on pub (2026-08-23; GitHub tags up to v2.14.0-beta.2, 2026-09-12), MIT, 5.5k stars, Flutter Favorite; async Rust, Rust->Dart callbacks, streams (`StreamSink`), zero-copy big arrays, Win/Linux/macOS/iOS/Android/Web (JS+Wasm) [docs]. 2.13 notes document the **CargoKit -> Native Assets migration** [release].
   - Dart `hooks` 2.2.0 / `code_assets` 2.2.0 / `ffigen` 23.0.0 / `jni` 1.1.2 / `native_toolchain_rust` 1.0.7 (community) - build hooks documented on dart.dev "to compile or download native assets such as C or Rust libraries" ([hooks docs], [pub]).
   - For this architecture (Rust `emsd` + `ezc-agent` as separate processes), no FFI is needed: Dart `dart:io` has `InternetAddressType.unix` (Unix sockets) + `Process.start` stdio + `web_socket_channel` 3.0.3 for `ezc-wire` [INFERENCE from API]. HTTP/WS to FastAPI: `http`/`dio`/`web_socket_channel` (standard).
12. **Notable apps:** Superlist (tasks), Rows (spreadsheets), Supercell ID, **Dartmouth Ocean Technologies** (3 legacy Python/C#/LabVIEW sensor GUIs -> one Flutter desktop app, serial/Ethernet, live plots, 1 engineer + 2 scientists, 6 months, Windows-first, macOS/Linux compatible) ([desktop page], [DOT case study]); Reqable (HTTP debugging proxy; source of `re_editor`); Canonical Ubuntu installer (`ubuntu-desktop-installer` repo archived 2024-03; successor `ubuntu-desktop-provision` 153 stars, active 2026-11-10) [GitHub]. No Flutter node-graph/CAD-grade engineering editor found.
13. **Verdict (this app):** Flutter is the strongest *native-rendering* option here but not a drop-in: first-party desktop is production-grade and Canonical now stewards it, Impeller is default on macOS, hot reload and Dart are fast, and flutter_rust_bridge/native assets are mature. The gaps are exactly your R1/R4/R5: node editor (0.x), no ECharts-class charts without a paid Syncfusion licence you may not qualify for, no heatmaps/decimation, thin docking, no maplibre/deck.gl on desktop, IME bugs on macOS with shortcuts. Rebuild effort [INFERENCE, low confidence]: 34 pages x ~1.5-2 pw = 50-70 pw; node editor (7k lines, on vyuh_node_flow) 8-14 pw; charts/dashboards/export 10-16 pw; design system + tokens 4-6 pw; agent chat + approval cards 4-6 pw; webview/3D/maps shims 4-8 pw; QA/packaging 6-8 pw -> **~90-130 person-weeks (about 20-30 person-months)**, with the React UI frozen during that time.
14. **Risks / dealbreakers**
   - Syncfusion gating: Community licence excludes tax-funded organisations; alternative charts are weak ([community licence]).
   - Multi-window still experimental ("not yet intended for production use", main channel only at 3.44; popups/dialogs added 3.47) -> a dockable workbench with detachable windows is risky ([3.44 blog], [3.47 blog]).
   - Node editor ecosystem: best candidate is pre-1.0, one org; `fl_nodes` already archived.
   - macOS IME + shortcuts bug (#190525) could hit editor keybindings with Vietnamese input.
   - Material/Cupertino decoupling and Impeller opt-out removal = near-term churn; Intel Mac phase-out.
   - maplibre/deck.gl absent on desktop; 3D immature.

---

## Part B - Compose Multiplatform for Desktop (Kotlin/JVM)

### Compose Multiplatform (CMP)
1. **Version / licence / maturity / platforms**
   - Stable **1.12.2** (2026-10-15, based on Jetpack Compose 1.12.1); **1.13.0-beta02** (2026-11-04) pre-release. Apache-2.0, 19.5k stars; Skiko 2.2k stars (latest v0.157.0-alpha01, 2026-11-03); JetBrains-backed ([GitHub], [versions page]).
   - Platforms: Android, iOS, **desktop (macOS 13 arm64, Windows 10 x64/arm64, Ubuntu 20.04 x64/arm64)**, web (WasmGC). JetBrains: "Android, iOS, and desktop are Stable... Web support is in **Beta**" ([compat page], [CMP landing page], [README]).
   - Limits: desktop needs JDK 11+; packaging needs JDK 17+ (`jpackage`); **no cross-compilation of installers** (`.dmg` only on macOS, etc.) ([compat], [native distribution docs]). Release cadence ~1-3 months behind Jetpack Compose.
2. **Node/graph editors:** essentially none production-grade. Found: `Martmists-GH/compose-node-editor` 1.0.2 (29 stars, 7 commits; ports, properties side-panel, `graph.events` Flow), `yasincidem/compose-block-canvas` (4 stars, WIP), `scto/KNodeFlow` (2 stars) ([GitHub search]). No minimap/typed connections/10k-edge evidence. You would build the editor on `Canvas` + pointer input yourself (7k-line xyflow equivalent) [INFERENCE].
3. **2D/3D canvas & GPU:** Skia via **Skiko** (Metal on macOS, Direct3D on Windows, OpenGL/Vulkan on Linux); `Canvas`/`DrawScope`, SkSL RuntimeShader. `ComposePanel` can render Skia or `RenderSettings.SwingGraphics` (off-screen, slower) ([Swing interop docs]). 1.13 betas add frame pacing for Swing panels. 3D: none; would embed via Swing (JOGL/LWJGL) or webview - insufficient data on desktop 3D samples. Maps: `maplibre-compose` 0.20.0 (2026-10-10, BSD-3, 595 stars) targets Android/iOS **Beta**, **Desktop (JVM) Alpha**, Web Alpha, macOS-native Experimental ([README]). Meshtastic uses its MapLibre surfaces on Desktop ([Meshtastic README]).
4. **Charting:**
   - **Koala Plot** 0.12.1 (2026-08-08, MIT, 784 stars): line/area/bar/pie/radar/bullet + **heatmaps**; log/numeric axes; **zoom and pan on one or both axes; mouse tracking**; "API and binary compatibility might not be maintained between 0.x releases" ([README]).
   - **Vico** 3.3.1 (2026-08-28; 3.4.0-next.1 2026-10-28), Apache-2.0, 3.2k stars; "chart library for Compose Multiplatform" (Software Mansion sponsored) ([README]). `ComposeCharts` (917 stars, Apache-2.0; animated). **Lets-Plot Compose Frontend** (JetBrains, MIT, 237 stars, "Experimental"; Desktop/Android/WasmJS; Lets-Plot 4.11.0 grammar-of-graphics; heatmap support not verified) and **Kandy** 0.8.3 (Swing/HTML outputs; Kotlin Notebook) ([READMEs]). Compose-HTML/ECharts not applicable.
   - 8,760 x 12 or 87,600-pt documented performance: **insufficient data** for all of the above; Compose draws on Skia canvas so custom decimated `drawPath` is feasible [INFERENCE]. Linked cursors = shared state in Compose (easy), but zoom UI would be custom.
5. **Docking / data grids:** No mature docking/data-grid library found (`DockLayout` 5 stars; `excel-compose` 0 stars). Available: JetBrains `components-splitpane` (1.13.0-beta02 on Maven Central, experimental), **Jewel** (Int UI theme: `SplitLayout`, `TabStrip`, `LazyTree`, `FilterableLazyColumn`, `Scrollbar`, Markdown module; the GitHub repo is archived 2025-04-02 and read-only - development moved into `intellij-community/platform/jewel`; README: "caution... APIs change often"; outside IDE plugins use is "at your own risk") ([Jewel README], [Jewel tree]). Table = `LazyColumn` + custom sticky headers [INFERENCE]. Third-party Java option: Swing/JTable/JIDE via `SwingPanel` (always layered above Compose; popups can clip) ([Swing interop docs]).
6. **Rich text / markdown / code editor:** `multiplatform-markdown-renderer` 0.46.0 (2026-10-13, Apache-2.0, 1.1k stars): GFM tables/task lists, **`rememberStreamingMarkdownState()` appends chunks and re-parses only the unstable tail**; Android/iOS/Desktop/Web ([README]). `compose-richtext` (992 stars; "very experimental... roadmap unclear"). Code editor widget: none found for Compose; Swing `RSyntaxTextArea` via `SwingPanel` is the usual fallback [INFERENCE]; Jewel has code-block rendering. Agent chat is the strongest Compose-side fit.
7. **IME / Vietnamese; a11y**
   - Desktop text input rides AWT/JBR input methods. YouTrack CMP: **CMP-10496 "Compose Web Vietnamese Telex input is unusable"** (state Submitted, open); **CMP-4621 "Hotkeys when typing Korean in a TextField in macOS on Desktop"** (Open); compatibility page notes OpenJDK 11.0.12 macOS keyboard-layout-switching bug fixed in 11.0.15 ([YouTrack API], [compat]). GitHub issue search for "Vietnamese"/"Telex" on compose-multiplatform = 0 (issues now live in YouTrack). Desktop Vietnamese on macOS: **insufficient data -> spike required**. JetBrains IDEs share the same AWT/JBR stack, which is evidence of broad CJK testing but not Vietnamese-specific [INFERENCE].
   - Accessibility (docs dated 2024-12): macOS "Fully supported", Windows "via Java Access Bridge" (disabled by default; add `jdk.accessibility`), **Linux "Not supported"** ([desktop a11y docs]). Semantics API (`contentDescription`, `role`, `stateDescription`) is shared. Web a11y root bug fixed in 1.12.0.
8. **Theming vs CSS tokens:** Material3 `ColorScheme`/`Typography`/`Shapes` + `CompositionLocal` for custom token objects; no CSS. Style Dictionary has a `compose/object` format ([SD formats]) -> `globals.css` tokens -> Kotlin object feasible [INFERENCE]. No utility-class styling; `Modifier` chains are the closest analogue. CMP 1.12 `isSystemInDarkTheme` now polls the OS once a second on Windows/macOS ([1.12.0 notes]).
9. **Hot reload / dev speed:** **Compose Hot Reload** bundled and on by default since CMP 1.10 for desktop targets; v1.3.0-beta01/02 (Oct 2026); requires JetBrains Runtime (auto-provisioned), Kotlin 2.1.20+, **MCP server for AI agents** (reload, screenshot, semantic tree, click/type/scroll) since 1.12.0 ([hot reload docs], [releases]). Gradle build times: insufficient data.
10. **Webview embedding:** No JetBrains-supported webview component. Options: `compose-webview-multiplatform` 2.0.3 (2025-08-30, Apache-2.0, 1k stars; desktop via KCEF/JCEF; last push 2025-12-23); **KCEF is archived** and its README says "usage of KCEF is not recommended... highly outdated", listing JavaFX WebView (heavy, Linux flaws), JCEF, or native bindings as alternatives ([KCEF README]); JavaFX `WebView` via `SwingPanel`/`JFXPanel` (OpenJFX 3.3k stars, GPL+Classpath); JBR bundles JCEF (compose-webview 1.9.40 can load it) [README.desktop]. `SwingPanel` is always above Compose; popups overlapping a webview clip ([Swing interop docs]). Experimental `compose.layers.type=WINDOW/COMPONENT` mitigates.
11. **Rust / Python interop:** UniFFI (mozilla/uniffi-rs, 5.1k stars, MPL-2.0) generates Kotlin (JNA); **Gobley** 0.3.7 (2025-10-08, MPL-2.0, 447 stars; Android/JVM/Native, no Wasm) is the maintained KMP fork of the UniFFI-KMP bindings (original unmaintained) ([Gobley README], [uniffi README]); plain JNI; or Java FFM API final in JDK 22 (JEP 454). For your separate-process architecture, use JVM Unix-domain-socket channels (JEP 380, JDK 16+) + `java.lang.Process` stdio + Ktor/OkHttp WebSocket to `ezc-wire` and FastAPI [INFERENCE from JEPs]. No Rust required in-process.
12. **Notable apps:** Production claims on desktop are thin. Verified Compose Desktop: **Meshtastic Desktop** (Android+Compose Desktop client; macOS DMG/Windows MSI/Linux deb/rpm/AppImage/Flatpak; 1.9k stars) ([Meshtastic README]); Meituan restaurant-management client across Android/iOS/Windows (Compose tag on JetBrains case-study page) [vendor]; Wrike dashboards/charts (mobile) [vendor]. JetBrains IDEs use Jewel (Compose for Desktop) for some UI only inside plugins - not verified as shipping IDE UI; Toolbox/Air/Fleet usage of Compose: **insufficient data**. No scientific/engineering diagram editor found.
13. **Verdict (this app):** Technically capable (Skia canvas, MCP-aware hot reload, good streaming markdown renderer, Koala Plot with heatmaps/zoom, JVM stability), but **weakest ecosystem fit for R1/R4/R5**: no node editor, no docking, no data grid, no code editor, no mature charts for 87k points, webview story degraded by KCEF archival, and Linux accessibility unsupported. JVM adds jpackage bundling, a JBR dependency and no cross-OS installer builds. Rebuild effort [INFERENCE, low confidence]: ~110-160 person-weeks (about 25-37 person-months) because node editor, grid, docking and code editor are build-from-scratch; Kotlin is a second language beside Rust and TypeScript for the owner.
14. **Risks / dealbreakers**
   - Missing UI building blocks (node editor 29-star library, no data grid/docking) -> highest rebuild risk.
   - Web target still Beta; CMP-10496 Vietnamese Telex "unusable" on web.
   - KCEF archived; webview on desktop = JavaFX or JBR JCEF with Swing layering caveats.
   - Linux accessibility "Not supported"; Windows needs Java Access Bridge.
   - No installer cross-compilation; JDK 17+ bundling and modules list (`ClassNotFoundException` risk) ([native distribution docs]).
   - Material3 for CMP is still alpha (`1.12.0-alpha03`) in 1.12.2 ([1.12.2 notes]).

---

## Side-by-side (this app)

| Criterion | Flutter 3.47 | Compose MP 1.12 desktop |
|---|---|---|
| Desktop stability | First-party, Canonical-stewarded | Stable per JetBrains |
| Node editor | `vyuh_node_flow` 0.32 (206 stars) | 29-star library |
| Charts w/ heatmap+zoom | fl_chart (no heatmap, zoom bugs) / Syncfusion (paid, likely ineligible) | Koala Plot (heatmap, zoom) 0.x |
| Docking | `docking` 1.16 (65 stars), multi-window experimental | splitpane (exp.) / Jewel only |
| Data grid | 2D scrollables + pluto_grid | none |
| Markdown (streaming) | gpt_markdown | multiplatform-markdown-renderer |
| Webview macOS / Win / Linux | official / community / dev | KCEF (archived) / JavaFX / JCEF |
| Web target | CanvasKit, Wasm opt-in (`--wasm`), default planned | Wasm Beta |
| Rust | frb 2.13 + native assets | UniFFI/Gobley/JNI/FFM |
| A11y desktop | VoiceOver/Narrator/Orca documented | macOS yes, Windows via JAB, Linux no |

## Sources
- [release archive] https://docs.flutter.dev/release/archive
- [releases json] https://storage.googleapis.com/flutter_infra_release/releases/releases_macos.json
- [3.47 blog] https://flutter.dev/blog/whats-new-in-flutter-3-47
- [3.44 blog] https://flutter.dev/blog/whats-new-in-flutter-3-44
- [Impeller docs] https://docs.flutter.dev/perf/impeller
- [a11y docs] https://docs.flutter.dev/ui/accessibility/assistive-technologies
- [hot reload docs] https://docs.flutter.dev/tools/hot-reload
- [desktop page] https://flutter.dev/multi-platform/desktop ; https://flutter.dev/showcase/dartmouth-ocean-technologies [DOT case study]
- [GitHub] https://github.com/flutter/flutter ; https://github.com/canonical/ubuntu-desktop-provision ; https://github.com/caduandrade/docking_flutter
- Flutter issues: https://github.com/flutter/flutter/issues/82673 ; https://github.com/flutter/flutter/issues?q=is%3Aissue+Telex ; https://github.com/flutter/flutter/issues?q=is%3Aissue+is%3Aopen+label%3A%22a%3A+text+input%22+label%3Aplatform-macos+IME [issue list] ; https://github.com/flutter/flutter/issues/41725 (webview macOS) ; https://github.com/imaNNeo/fl_chart/issues?q=is%3Aissue+zoom [fl_chart issues]
- pub.dev API (versions/dates/platforms/likes): https://pub.dev/packages/webview_flutter ; https://pub.dev/packages/syncfusion_flutter_charts ; https://pub.dev/packages/vyuh_node_flow ; https://pub.dev/packages/flutter_rust_bridge ; https://pub.dev/packages/fl_chart ; https://pub.dev/packages/gpt_markdown ; https://pub.dev/packages/re_editor ; https://pub.dev/packages/docking ; https://pub.dev/packages/webview_flutter_windows ; https://pub.dev/packages/webview_flutter_linux ; https://pub.dev/packages/flutter_inappwebview ; https://pub.dev/packages/maplibre_gl ; https://pub.dev/packages/flutter_scene ; https://pub.dev/packages/graphic
- READMEs: https://github.com/flutter/packages/blob/main/packages/webview_flutter/webview_flutter/README.md ; https://github.com/vyuh-tech/vyuh_node_flow ; https://github.com/flutter/packages/blob/main/packages/two_dimensional_scrollables/README.md ; https://github.com/useval/gpt_markdown ; https://github.com/reqable/re-editor ; https://github.com/pichillilorenzo/flutter_inappwebview
- Syncfusion: https://www.syncfusion.com/products/communitylicense [community licence] ; https://github.com/syncfusion/flutter-widgets/tree/master/packages/syncfusion_flutter_charts [LICENSE, README] ; https://help.syncfusion.com/flutter/cartesian-charts/chart-types/fast-line-chart
- flutter_rust_bridge: https://cjycode.com/flutter_rust_bridge/ [docs] ; https://github.com/fzyzcjy/flutter_rust_bridge/releases/tag/v2.13.0 [release]
- Dart: https://dart.dev/tools/hooks [hooks docs] ; https://api.dart.dev/stable/dart-io/InternetAddressType-class.html ; https://api.flutter.dev/flutter/material/ThemeExtension-class.html [API]
- Style Dictionary formats: https://styledictionary.com/reference/hooks/formats/predefined/ [SD formats]
- CMP: https://kotlinlang.org/docs/multiplatform/compose-compatibility-and-versioning.html [compat] ; https://kotlinlang.org/compose-multiplatform/ ; https://github.com/JetBrains/compose-multiplatform ; releases v1.12.2 / v1.12.0 / v1.13.0-beta01/02 [releases, 1.12.0 notes, 1.12.2 notes] ; https://kotlinlang.org/docs/multiplatform/compose-desktop-accessibility.html ; https://kotlinlang.org/docs/multiplatform/compose-hot-reload.html ; https://kotlinlang.org/docs/multiplatform/compose-native-distribution.html ; https://kotlinlang.org/docs/multiplatform/compose-desktop-swing-interoperability.html ; https://kotlinlang.org/case-studies/?type=multiplatform&compose=true
- YouTrack CMP queries: https://youtrack.jetbrains.com/api/issues?query=project:CMP%20Vietnamese [YouTrack API] (CMP-10496, CMP-4621)
- Libraries: https://github.com/KoalaPlot/koalaplot-core ; https://github.com/patrykandpatrick/vico ; https://github.com/JetBrains/lets-plot-compose ; https://github.com/Kotlin/kandy ; https://github.com/ehsannarmani/ComposeCharts ; https://github.com/mikepenz/multiplatform-markdown-renderer ; https://github.com/halilozercan/compose-richtext ; https://github.com/Martmists-GH/compose-node-editor [GitHub search: https://github.com/search?q=compose+multiplatform+node+editor&type=repositories] ; https://github.com/JetBrains/jewel ; https://github.com/JetBrains/intellij-community/tree/master/platform/jewel [Jewel tree] ; https://github.com/maplibre/maplibre-compose ; https://github.com/KevinnZou/compose-webview-multiplatform ; https://github.com/DatL4g/KCEF ; https://github.com/gobley/gobley ; https://github.com/mozilla/uniffi-rs ; https://github.com/meshtastic/Meshtastic-Android [Meshtastic README]
- JDK: https://openjdk.org/jeps/454 ; https://openjdk.org/jeps/380


---

# Appendix D — Rust-native UI toolkits (Slint, GPUI Kit, egui, iced, Dioxus Native/Blitz, Xilem, Makepad)

# D2 part — Rust-native UI toolkits (Slint, GPUI Kit, egui, iced, Dioxus-Native/Blitz, Xilem/Vello, Makepad)

Research date: 2026-11-11. Marks: **[vendor]** = vendor/maintainer claim, **[INFERENCE]** = my reasoning, "insufficient data" = could not verify. Star counts / versions for items in Main's verified list are reused; everything else was fetched today (GitHub API, crates.io API, vendor docs).

## 0. Cross-cutting summary (read this first)

| Toolkit | Version / cadence | Charts for 87,600 pts × 12 | Node editor | Dock | Markdown | Webview | A11y (macOS) | Overall for ezcross-ems |
|---|---|---|---|---|---|---|---|---|
| Slint 1.18.1 | ~quarterly minors (1.16 Apr, 1.17 Jun, 1.18 Sep 2026) | none built-in (Path / plotters→image) | `slint-node-editor` v1.0 (21 ★) | none | `StyledText` markdown (runtime) | none official; Servo example experimental | AccessKit via winit | Best "declarative + designer tooling", worst chart/dock gap |
| GPUI Kit 0.9.1 | ~weekly releases, 0.x with breaking changes | static Line/Bar/Area/…; no zoom doc | tiny 3rd-party crates | **built-in, serialisable** | **built-in TextView (MD+HTML)** | `gpui-webview` experimental | AccessKit built in | Most complete component set; youngest API; IME bugs open |
| egui 0.37 | ~2 months, breaking each | **egui_plot 0.38 (best Rust interactive)** | `egui-snarl` 0.12 | egui_dock / egui_tiles | egui_commonmark | none maintained | AccessKit (Win+macOS) | Fastest path for data/time-series; weakest "native look"/theming |
| iced 0.14 | last release 2025-12-07 | plotters-iced2 / iced_aksel (small) | `iced_nodegraph` 0.5 (tiny) | pane_grid only | markdown widget (feature) | `iced_webview_v2` (texture, not wry) | **none upstream** (issue #552 open since 2020) | Not recommended |
| Dioxus Native / Blitz | Blitz 0.3.0-beta.4, Dioxus 0.8-alpha.3 | none (HTML/CSS no JS, SVG styling missing) | none | none | HTML→ via DOM | n/a (is a renderer) | AccessKit | Pre-production |
| Xilem 0.4 / Masonry | last release 2025-10-29 | none | none | none | none | none | AccessKit | Experimental |
| Makepad | crates.io 1.0.0 (2025-05); repo active | none | none | dock widget (Robrix tabs) | partial | none | **none** (issue #196 open) | Not recommended |

Key cross-cutting facts:
- **No Rust-native toolkit consumes CSS tokens / Tailwind.** Closest is Blitz (a CSS engine), but it has no JS and unverified Tailwind-4 support.
- **No Rust-native toolkit can host the existing React/xyflow/ECharts code natively.** Reuse only through an embedded webview (see §9).
- **AccessKit is the shared a11y layer** (egui, Slint, Xilem, Bevy, Freya, Blitz, GPUI): macOS/Windows/Unix/Android/iOS adapters all released 2026-10-25 [accesskit releases](https://github.com/AccessKit/accesskit/releases); the project says adapters are "at rough feature parity… don't yet support all types of UI elements… **don't yet support rich text or hypertext**" ([README](https://github.com/AccessKit/accesskit)) — matters for markdown chat.

---

## 1. Slint 1.18

### Slint
1. **Version/licence/maturity.** v1.18.1 (2026-09-21), 1.18.0 on 2026-09-16 ([releases](https://github.com/slint-ui/slint/releases)); 24.6k ★; SixtyFPS GmbH (Germany) backed; Rust/C++/JS/Python bindings; desktop (macOS/Win/Linux), Android/iOS, wasm, embedded MCUs ([README](https://github.com/slint-ui/slint/blob/master/README.md)).
   **Licence precisely** ([LICENSE.md](https://github.com/slint-ui/slint/blob/master/LICENSE.md), [Royalty-free 2.0 text](https://github.com/slint-ui/slint/blob/master/LICENSES/LicenseRef-Slint-Royalty-free-2.0.md), [FAQ](https://github.com/slint-ui/slint/blob/master/FAQ.md)). Choose **any one** of three:
   - *Royalty-free v2.0* — free for **proprietary desktop, mobile, web apps**; conditions: (a) show the `AboutSlint` widget in an About dialog reachable from the top-level menu (or splash screen if no About), **or** (b) show the "Made with Slint" badge on a public web page (preferably the download page); cannot distribute Slint standalone; **embedded systems excluded**; may not distribute an application that exposes Slint's APIs (in part or total); must keep licence notices.
   - *GPLv3* — free, any platform incl. embedded; your own files may stay MIT/Apache but the **combined work is GPL**.
   - *Commercial* — proprietary incl. embedded; no attribution, no source obligation. Plans on [pricing](https://slint.dev/pricing): Enterprise, Small Enterprise (≤50 employees and ≤€10M turnover/balance), Startup & Individual (≤10 employees, ≤€2M, <5 yrs since incorporation); licence needed for "all individual users … associated with design, development, or testing"; perpetual fallback after 12 consecutive months; embedded royalty "from $1.00 per device". **Plan prices are rendered client-side and not retrievable → insufficient data.**
   - [INFERENCE] A TU/e lab tool used on lab PCs is a "Desktop Application": royalty-free + About-dialog attribution is enough; no embedded/royalty exposure.
2. **Node editor.** [`tilladam/slint-node-editor`](https://github.com/tilladam/slint-node-editor) v1.0.0, Apache-2.0, 21 ★, created 2026-01-17, requires Slint ≥1.18: drag, multi-select, box-select, groups, pan/zoom/grid/**minimap**, custom node shapes, **embedded Slint controls in nodes**, application-defined pin compatibility (typed connections), animated links, optional auto-layout. Far less mature than xyflow (no stated large-graph benchmark; 10k-edge behaviour = insufficient data).
3. **Canvas/GPU.** Renderers: FemtoVG (OpenGL ES 2), Skia, software; experimental **Vello** renderer in 1.18 (`renderer-vello`) ([1.18 blog](https://slint.dev/blog/slint-1.18-released)). wgpu texture import example (`examples/wgpu_texture`), OpenGL underlay/texture, Bevy-embeds-Slint demos, VTK example ([examples](https://github.com/slint-ui/slint/blob/master/examples/README.md)). Read-only 3D feasible via wgpu texture [INFERENCE].
4. **Charting.** No chart widget. Official `plotter` example draws with the `plotters` crate to an image and feeds it to Slint; `Path` element for custom drawing ([examples](https://github.com/slint-ui/slint/blob/master/examples/README.md), [GPUI-Kit comparison text](https://gpui-kit.com/docs/comparison)). No zoom/linked-cursor/heatmap/decimation library. Everything for R4 would be custom.
5. **Docking / tables.** No dock widget in std-widgets (list: `internal/compiler/widgets/fluent/`: button, checkbox, combobox, datepicker, groupbox, lineedit, menu, scrollview, slider, spinbox, switch, tableview, tabwidget, textedit, time-picker…). `StandardTableView`: sort callbacks, selection, columns; row repeater sits in a `ListView` (visible rows only); columns/cells **not** virtualised ([docs](https://docs.slint.dev/latest/docs/slint/reference/std-widgets/views/standardtableview/), [comparison](https://gpui-kit.com/docs/comparison) — third-party-authored by a competitor, treat as [vendor-of-rival]). Cells are plain text items only (struct with `text`) → dense editable data grids need custom components.
6. **Rich text/code.** `StyledText` can parse Markdown at runtime, got `selectable`+copy functions and inline-code capsule rendering ([CHANGELOG](https://github.com/slint-ui/slint/blob/master/CHANGELOG.md)). No code-editor widget (only `TextEdit`; no syntax highlighting). Code blocks/approval cards must be composed by hand.
7. **IME / a11y.** Open: #10861 last character dropped if window loses focus during LineEdit IME composition; #3811 IME in public Platform API; #14032 iOS Chinese IME ([search](https://github.com/slint-ui/slint/issues?q=is%3Aissue%20macOS%20IME%20OR%20Vietnamese%20OR%20Telex)). macOS Chinese IME support issue (#1644) closed 2022. **No Vietnamese/Telex-specific issue found; actual Telex quality on macOS = insufficient data (must be tested).** A11y: AccessKit through the winit backend (`internal/backends/winit/accesskit.rs`); 1.18 "screen readers read text inputs … content and selection"; 1.19-unreleased notes show macOS fixes (`accessible-label` exposed as value, text positions) ([1.18 blog](https://slint.dev/blog/slint-1.18-released), [CHANGELOG](https://github.com/slint-ui/slint/blob/master/CHANGELOG.md)) → macOS a11y exists but is still being fixed.
8. **Theming.** `Palette`/`StyleMetrics`, selectable style (fluent default) ([docs](https://docs.slint.dev/latest/docs/slint/reference/std-widgets/overview/)); `.slint` DSL with `global` singletons. No CSS/Tailwind. [INFERENCE] Tokens from `globals.css` could be *generated* into a `.slint` global via a build script; utility classes do not exist.
9. **Hot reload/dev speed.** Best in class among Rust toolkits for UI: LSP **Live Preview**, `slint-viewer --auto-reload`, [SlintPad](https://slintpad.com/) online, Figma→Slint plugin ([README](https://github.com/slint-ui/slint/blob/master/README.md)); 1.18 "compiler generates leaner code, compiles faster, smaller binaries" [vendor]; `Platform.uses-mock-data` for mock data in preview. Rust logic is not hot-reloaded. Hello-World release binary ~21 MB (1.18.1, Linux, stripped; measured by competitor GPUI Kit, [comparison](https://gpui-kit.com/docs/comparison)).
10. **Webview.** No official component; request [#3930](https://github.com/slint-ui/slint/issues/3930) open. Experimental [Servo example](https://github.com/slint-ui/slint/blob/master/examples/servo/README.md) (wgpu texture; "Servo is still experimental and not ready for production use"). Wry child view not provided [insufficient data on community attempts].
11. **Interop.** Native Rust; C++; Node (beta); **Python (beta, `pip install slint`)** ([README](https://github.com/slint-ui/slint/blob/master/README.md)) — Python UI could talk to FastAPI directly. For `ezc-wire` WebSocket use tokio inside the Slint event loop (`slint::spawn_local`, async-io example) .
12. **Notable apps.** **LibrePCB** (EDA, GPL-3.0, 3k ★): repo has 126 `.slint` files, `AGENTS.md` says "GUI: Declarative UI with Slint, some legacy dialogs still with Qt Widgets" on a C++ core ([repo](https://github.com/LibrePCB/LibrePCB), [AGENTS.md](https://github.com/LibrePCB/LibrePCB/blob/master/AGENTS.md)); OTIV rail remote supervision; SK Signet EV-charger HMI; WesAudio DAW plugins; POVVER (energy-distribution ABM simulator, hobby) ([showcase](https://madewithslint.com)); Cargo UI.
13. **Verdict.** Strong declarative DSL and tooling, credible EDA-class reference (LibrePCB), but **no charts, no dock, no rich table, no code editor** → R4/R5 mean writing the whole data-viz and workbench layer yourself. **Rebuild effort [INFERENCE]: ~14–20 person-months** (34 pages / ~414 comps; ~60% reducible to ~100–150 distinct Slint components; charts + workbench shell ≈ 3–4 pm alone; node editor 4–8 person-weeks starting from `slint-node-editor` + typed ports/properties panel/undo).
14. **Risks.** (a) No chart/dock/data-grid ecosystem; (b) one-vendor licence — attribution obligation, no API-exposing apps ([licence §3](https://github.com/slint-ui/slint/blob/master/LICENSES/LicenseRef-Slint-Royalty-free-2.0.md)); (c) IME polish unproven for Vietnamese; (d) webview only via experimental Servo; (e) 21-star node editor.

---

## 2. GPUI + GPUI Kit (gpui-component)

### GPUI Kit
1. **Version/licence/maturity.** `longbridge/gpui-component` now `longbridge/gpui-kit`, v0.9.1 (2026-11-09); releases v0.7.3 (Oct 12) → 0.8.0 (Oct 19) → 0.8.1 (Oct 26) → 0.9.0 (Nov 2) → 0.9.1 (Nov 9) = **weekly, 0.x, with breaking changes** (e.g. 0.8.0 renamed `gpui-wry`→`gpui-webview`, forced X11 on Linux) ([releases](https://github.com/longbridge/gpui-kit/releases), [release-notes.md](https://github.com/longbridge/gpui-kit/blob/main/release-notes.md)). 20.3k ★, repo created 2024-06-13. Licence **Apache-2.0** (README; GitHub SPDX shows NOASSERTION because of an additional CC-BY-4.0 docs licence) ([README](https://github.com/longbridge/gpui-kit/blob/main/README.md)). Built on Zed's GPUI: crates.io has `gpui` 0.2.2 (2026-10-30) but Kit pins **`gpui-pre`** snapshots (0.3.12 on crates.io 2026-11-09, "snapshot of zed@d2a4fb6") ([crates.io gpui-pre](https://crates.io/crates/gpui-pre)) — i.e. upstream GPUI has **no stable, semver-governed release train**; the Kit maintains snapshots. Optional fork [`gpui-fast`](https://github.com/longbridge/gpui-fast) (574 ★, "remains experimental").
   Platforms: macOS, Windows, Linux (X11 and Wayland — Wayland window launch fixed in 0.8, [notes](https://github.com/longbridge/gpui-kit/blob/main/release-notes.md)); Zed itself ships weekly stable on macOS/Windows/Linux (Zed 1.27.0, 2026-11-04) ([Zed releases](https://zed.dev/releases/stable)); Kit has experimental iOS/Android and wasm showcases. Windows polish gaps still reported downstream: [#3863](https://github.com/longbridge/gpui-kit/issues/3863) (live resize, startup flash, path-texture memory) open.
2. **Node graph.** Nothing first-party. Third-party crates: `ferrum-flow` 0.3.1 (401 downloads), `gpui-node-graph` 0.1.0 (27 dl, native+wasm), `jellyflow-open-gpui`, `open-gpui-canvas` 0.2.0, `gpui-graph` 0.2.1 (force-directed, built on gpui-base) ([crates.io](https://crates.io/crates/ferrum-flow)). All essentially unproven. Kit's retained-state + custom `canvas`/`div` composition would permit writing one; embedded forms in nodes are natural because nodes are ordinary GPUI elements [INFERENCE].
3. **Canvas/GPU.** GPUI renders on the GPU with `canvas()`, paths, shaders (Metal on macOS [INFERENCE: from GPUI's design; not re-verified]); no first-party wgpu texture embedding documented; **read-only 3D = insufficient data** (would need a native wgpu/Metal surface or a webview).
4. **Charting.** `gpui_kit::component::chart`: `LineChart, BarChart, AreaChart, PieChart, RadarChart, CandlestickChart, SankeyChart`, plus a `plot` module ([docs](https://gpui-kit.com/component/chart)). Categorical x with `tick_margin`, y-domain, reference lines; **docs recommend `step_by` sampling for large datasets**; no zoom/pan/brush, linked cursor or heatmap documented; open request "Data Visualization" [#2073](https://github.com/longbridge/gpui-kit/issues/2073). 87,600 pts × 12: no documented performance → insufficient data; expect custom `canvas` + min/max decimation.
5. **Dock/tables.** **Dock**: resizable panels, draggable tabs, nested splits, edge docks, serialisable [vendor README]. **DataTable**: virtual rows+columns, fixed/resizable columns, sort, cell selection, "hundreds of thousands of rows" [vendor]; column auto-fit in 0.8; open header-colour bug [#2379](https://github.com/longbridge/gpui-kit/issues/2379). Also VirtualList, Tree, Sidebar, Resizable, TabBar, Command palette, Settings, native menus (component dir listing).
6. **Rich text/code.** **TextView**: selectable Markdown and HTML (no CSS layout/scripts) [vendor, [comparison](https://gpui-kit.com/docs/comparison)]; MessageScroller (chat transcript with follow-tail), Bubble, Attachment, Questionnaire components (agent-chat shaped); **Editor**: Rope, Tree-sitter or syntect highlighting, LSP diagnostics/completion/hover, "stable at 200K lines" [vendor]. Zed's own agent panel renders Markdown thread messages on GPUI ([Zed 1.27.0 notes](https://zed.dev/releases/stable)).
7. **IME/a11y.** Real Vietnamese evidence from Zed (same GPUI text layer): [zed#64707](https://github.com/zed-industries/zed/issues/64707) "In the chat box of agents, words are often swallowed and Vietnamese cannot be used" (open, Sep 2026); [zed#59464](https://github.com/zed-industries/zed/issues/59464) macOS keyboard input stops until Vietnamese↔English switched (open). Kit: [#3605](https://github.com/longbridge/gpui-kit/issues/3605) macOS Pinyin popup survives focus transfer (open), [#3456](https://github.com/longbridge/gpui-kit/issues/3456) Cmd-Return submits during dead-key composition (open), [#3286](https://github.com/longbridge/gpui-kit/issues/3286)/[#2761](https://github.com/longbridge/gpui-kit/issues/2761) IME candidate bounds/undo (closed). Zed fixed IME underline Oct 2026 ([1.26.2 notes](https://zed.dev/releases/stable)). → **IME is the single most worrying risk for Vietnamese users on this stack.** A11y: AccessKit roles/names/states/actions in the interaction layer, `accessibility_id` → UIA AutomationId / AXIdentifier, Table roles; but the guide states there is no general `aria_disabled`, Linux depends on adapter, and "a passing headless tree assertion cannot prove what a screen reader announces" ([guide](https://gpui-kit.com/docs/accessibility)).
8. **Theming.** 38 JSON theme presets (36 + Light/Dark), semantic theme tokens, `.theme-schema.json`; styling is a **Tailwind-like fluent Rust API** (`div().v_flex().gap_2().size_full()`), design modelled on shadcn/ui and Lucide icons ([README](https://github.com/longbridge/gpui-kit/blob/main/README.md)). [INFERENCE] `globals.css` tokens can be transformed to the JSON theme format by a script; closest design-language match to the current shadcn UI of any native option.
9. **Dev speed.** `gpui-shell` (JS runtime hosted by Rust) has `dev` mode with reloading ([0.8.0 notes](https://github.com/longbridge/gpui-kit/blob/main/release-notes.md)); Rust UI has no documented hot reload; compile times = insufficient data. `gpui-fast` benchmark (vendor): scrolling data table 3.07→0.54 ms/frame, spinner 5.91→0.73 ms ([gpui-fast README](https://github.com/longbridge/gpui-fast)) — shows upstream GPUI is already fast. Hello-World ~12 MB (vendor, [comparison](https://gpui-kit.com/docs/comparison)).
10. **Webview.** `gpui-webview` 0.9.1 (Apache-2.0, based on `lb-wry` fork of wry 0.53): macOS WKWebView, Windows WebView2, Linux WebKitGTK **X11/XWayland only (no Wayland)**. Caveat: without GPUI Fast the native view **covers GPUI popovers/dialogs/tooltips and cannot be clipped by scroll containers**; on Windows overlays-above is "not yet" even with Fast ([crate README](https://github.com/longbridge/gpui-kit/blob/main/crates/webview/README.md)). Open: [#3861](https://github.com/longbridge/gpui-kit/issues/3861) (closed) crash on drop under X11, [#3860](https://github.com/longbridge/gpui-kit/issues/3860) keyboard focus follows pointer. → feasible for a "xyflow editor in one panel" on macOS, with caveats.
11. **Rust interop.** Native — `ezc-wire` client in the same Rust workspace; `tokio`/reqwest for FastAPI. `gpui-shell` allows JS panels with capability grants. No Python binding.
12. **Notable apps.** **Zed** (94.7k ★, editor + agent panel, three OSes); **Longbridge Pro** (commercial trading terminal; the Kit was extracted from it) ([README](https://github.com/longbridge/gpui-kit/blob/main/README.md)); Kit's `system_monitor` example (real-time charts).
13. **Verdict.** Best component coverage for "dense desktop IDE-like app" (Dock + DataTable + Editor + TextView + MessageScroller), closest to shadcn look. Weak where this app is heaviest: charts (no zoom/decimation), node editor (none), 3D, and **Vietnamese IME**. **Effort [INFERENCE]: ~12–18 person-months** (components exist for ~70% of the shadcn surface; charts, node editor 6–10 person-weeks, 3D/map via webview, plus weekly breaking-change tax).
14. **Risks.** (a) Weekly 0.x breaking releases and pinned Zed snapshot dependency; (b) macOS IME bugs above; (c) no zoomable charts; (d) webview overlay/Wayland limits; (e) single-company (Longbridge) maintenance, Windows polish gaps; (f) rustc/Zed-monorepo dependency weight [INFERENCE].

---

## 3. egui 0.37 (+egui_plot, eframe)

### egui
1. **Version/licence/maturity.** egui/eframe 0.37.0 (2026-10-15); 0.36.0 (08-05), 0.36.1, 0.36.2 (09-08) — breaking releases every ~2 months; README: "New releases will have breaking changes… If you want something that doesn't break when you upgrade it, egui isn't for you (yet)"; non-goal: "native looking interface" ([README](https://github.com/emilk/egui/blob/main/README.md)). MIT OR Apache-2.0; 32.2k ★; maintained alongside Rerun (egui_plot/egui_tiles/egui_table are in Rerun-owned or Rerun-used repos). Platforms: web, Linux, macOS, Windows, Android via eframe (`egui-wgpu` default native, `egui_glow`).
2. **Node editor.** `egui-snarl` 0.12.0 (2026-08-26, MIT OR Apache-2.0, 73k downloads, 609 ★ [Main]): typed node data, `SnarlViewer` trait gives pins/header/body/footer **with arbitrary egui widgets** (drag values, text inputs, images), per-node + background context menus, **multi-connections**, validate/decline connections (typed-wire policy in viewer), serde, background patterns; **UI scaling "works with some artefacts"; no minimap listed** ([README](https://github.com/zakarumych/egui-snarl)). Alternatives: `egui_node_graph2` 0.7.0 (stale since 2024-11), `egui_graphs` 0.32.0 (force-directed graph, 1.29M dl). Less feature-complete than xyflow (no minimap, no built-in undo); 10k-edge perf = insufficient data (immediate mode relayouts every frame; README admits very large UIs are CPU-heavy).
3. **Canvas/GPU.** `egui-wgpu` (wgpu 30 in Rerun's lockfile), `Shape::Callback` to render custom wgpu/glow (3D example `custom_3d_glow`) ([README](https://github.com/emilk/egui/blob/main/README.md), [Rerun Cargo.toml](https://github.com/rerun-io/rerun/blob/main/Cargo.toml)). Read-only 3D feasible; Rerun's viewer is proof of 3D+2D+time-series in one egui app.
4. **Charting.** `egui_plot` 0.38.0 (2026-10-19, MIT/Apache, 491 ★): pan/zoom, box zoom, `link_axis`/`link_cursor`, legend, spans, `FilledArea`, **Heatmap** (added by 0.35), custom axes ([changelog](https://github.com/emilk/egui_plot/blob/main/CHANGELOG.md)). **Measured perf:** PR #258 benchmark = 10 lines × 20,000 values (**200k points**); PR #260 "Render dense lines as bands" cut **total frame cost 10 ms → 3.5 ms** (tessellation 9.5→2.5 ms; plot code 0.5→1.0 ms); hardware not stated ([#258](https://github.com/emilk/egui_plot/pull/258), [#260](https://github.com/emilk/egui_plot/pull/260)). 12 series × 87,600 = 1.05M pts is ~5× that benchmark → [INFERENCE] needs your own per-pixel min/max decimation; `egui_plot` API takes data by value ([#18](https://github.com/emilk/egui_plot/issues/18) "Optimize Plot", user with 1M+ points). Rerun's TimeSeriesView adds linked time axes and aggregation policy on top ([docs](https://rerun.io/docs/reference/types/views/time_series_view)) — the "custom, Rerun-style" route. PDF export: none native [INFERENCE]; tick/axis polish below ECharts.
5. **Dock/tables.** `egui_dock` 0.21.1 (MIT, 4.9M dl, 2026-08-06); `egui_tiles` 0.18.0 (Rerun, MIT/Apache, 2.7M dl, 2026-10-19); `egui_extras` 0.37 `TableBuilder` (row-virtualised, resizable cols); **`egui_table`** 0.11 (Rerun, Apache-2.0, 83 ★) for large tables ([Rerun deps](https://github.com/rerun-io/rerun/blob/main/Cargo.toml)). All free; no paid pieces. No built-in cell editing/column filtering.
6. **Rich text/code.** `egui_commonmark` 0.26.0 (MIT/Apache, 2.3M dl, used by Rerun) for markdown; syntax highlighting in `egui_extras`; `egui_code_editor` 0.5.0 (MIT) is a simple editor. Selectable label text exists; selection across a rendered markdown document and approval-card composition are DIY; chat of unbounded length hits the "huge scroll area" CPU warning in the README.
7. **IME/a11y.** IME works but is actively being fixed: [#8087](https://github.com/emilk/egui/issues/8087) grapheme clusters broke IME composition (closed 2026-04-15), [#7908](https://github.com/emilk/egui/issues/7908)/[#7876](https://github.com/emilk/egui/issues/7876) CJK backspace/Enter bugs (closed 2026-03-24), [#7974](https://github.com/emilk/egui/issues/7974) macOS Korean Hanja window (open), [#2359](https://github.com/emilk/egui/issues/2359) macOS emoji/character viewer (open) ([search](https://github.com/emilk/egui/issues?q=is%3Aissue%20IME%20macOS)). **Vietnamese/Telex on macOS: no issue found, quality = insufficient data.** FAQ: non-Latin text needs a custom font loaded ([FAQ](https://github.com/emilk/egui/blob/main/README.md)); whether bundled fonts cover Vietnamese stacked diacritics = insufficient data, ship Noto/Inter. A11y: AccessKit "currently implements the native accessibility APIs on Windows and macOS", on by default in eframe; `egui_kittest` for tests ([accessibility.md](https://github.com/emilk/egui/blob/main/docs/accessibility.md)).
8. **Theming.** `Context::set_style`; README: "not yet as powerful as CSS, but this is going to improve" ([#3284](https://github.com/emilk/egui/issues/3284)). No tokens/utility classes; [INFERENCE] generate a Rust `Visuals` from `globals.css` tokens.
9. **Dev speed.** Immediate mode = very quick iteration on logic; no designer; no built-in hot reload documented; "Responsive: target 60 Hz in debug build" is an egui goal. Minimal binary ~5 MB (vendor-of-rival, [comparison](https://gpui-kit.com/docs/comparison)).
10. **Webview.** No maintained crate (`egui_chromite` 0.0.1, 12 downloads, Oct 2026 — experimental). wry `build_as_child` works on macOS/Windows/Linux-X11 ([wry README](https://github.com/tauri-apps/wry)) but a native child view sits **above** egui's GPU surface, so egui overlays can't render over it [INFERENCE, same limitation GPUI documents].
11. **Interop.** Native Rust (best story with `ezc-agent`/`emsd`: same tokio runtime, channels to UI); Python only via HTTP/WS.
12. **Notable apps.** **Rerun viewer** — egui 0.37 + egui_plot 0.38 + egui_table + egui_tiles + egui_commonmark + wgpu 30; multimodal time-series/3D viewer; 11.8k ★, Apache/MIT ([Cargo.toml](https://github.com/rerun-io/rerun/blob/main/Cargo.toml), [README](https://github.com/rerun-io/rerun)); egui README names it as the reference pro app. Others: `noise_gui`, `codotaku_logic` (snarl users).
13. **Verdict.** For a **data/telemetry-heavy workbench** egui has the strongest proven evidence (Rerun) and the only genuinely interactive Rust plot lib. For a 34-page, polished, IME-sensitive, design-system app it is the wrong style (no native look, no CSS, immediate-mode layout paradox, break-every-release). **Effort [INFERENCE]: ~10–15 person-months**; fastest to produce, but design-system fidelity and dense forms/properties panels need heavy custom styling; node editor 3–6 person-weeks via snarl (+minimap, undo, typed ports).
14. **Risks.** (a) UX/native-look non-goal; (b) 2-month breaking cadence (ecosystem crates lag, e.g. egui_node_graph2 stale); (c) text selection/IME edge cases; (d) screen-reader coverage Windows+macOS only and no rich-text; (e) large scroll areas (chat) CPU.

---

## 4. iced 0.14

### iced
1. **Version/licence/maturity.** 0.14.0 released **2025-12-07**; no release since (master commit 2026-11-11); MIT; 32k ★; sponsored by Kraken ([README](https://github.com/iced-rs/iced/blob/master/README.md)); README: "**currently experimental software**". Renderers: wgpu (Vulkan/Metal/DX12) + tiny-skia; Windows/macOS/Linux/Web.
2. **Node editor.** `iced_nodegraph` 0.5.0 (2026-09-24, 487 downloads, SDF rendering), `zeughaus` visual dataflow editor 0.2.1 (30 dl) ([crates.io](https://crates.io/crates/iced_nodegraph)). Proof-of-concept scale. No xyflow-class option.
3. **Canvas/GPU.** `Canvas` widget (lyon-style), custom `shader` widget on wgpu (iced_wgpu 0.14.0 on crates.io; wgpu version not verified).
4. **Charting.** `plotters-iced` 0.11.0 (2024-09, MIT), `plotters-iced2` 0.14.0 (2025-12), `iced_aksel` 0.3.2 "data-driven charting" (2026-10), `feather-charts` 0.2.0 (TradingView-style, 27 dl) ([crates.io](https://crates.io/crates/iced_aksel)). All small; interactivity limited; no documented 100k-pt benchmark.
5. **Dock/tables.** `pane_grid` (split panes, no tabs); `iced_aw` 0.14.1 (MIT, 604k dl) adds tabs/menus/date pickers; core `table` widget **has no virtualisation or column drag-resize** (per [comparison](https://gpui-kit.com/docs/comparison), rival-authored; consistent with `iced::widget::table` docs).
6. **Rich text/code.** `markdown` widget (feature-gated), `rich_text`, `TextEditor` with feature-gated highlighting ([docs.rs](https://docs.rs/iced/latest/iced/widget/markdown/)); no editor-grade widget.
7. **IME/a11y.** IME has had many bugs: [#3189](https://github.com/iced-rs/iced/issues/3189) Windows Japanese popup (open), [#2843](https://github.com/iced-rs/iced/issues/2843) wasm (open), [#3258](https://github.com/iced-rs/iced/issues/3258) fcitx5 candidate window misplaced (closed *not planned*), many fixed Feb 2025 ([search](https://github.com/iced-rs/iced/issues?q=is%3Aissue%20IME)). Vietnamese: no issue; insufficient data. **A11y: upstream has none** — [#552](https://github.com/iced-rs/iced/issues/552) open since 2020. Only System76's `libcosmic` has an `a11y` feature via an iced fork (`iced_accessibility`) ([libcosmic Cargo.toml](https://github.com/pop-os/libcosmic/blob/master/Cargo.toml)).
8. **Theming.** 22 built-in theme variants + custom `Theme` palettes; Rust-only styling closures; no CSS.
9. **Dev speed.** Debug tooling with time-travel; no hot reload documented; Hello-World ~11 MB (vendor-of-rival).
10. **Webview.** `iced_webview_v2` 0.1.12 (2026-09-05): Blitz/litehtml/Servo/CEF engines rendered into textures for iced 0.14; `next` branch tracks iced master ([README](https://github.com/franzos/iced_webview_v2)); not wry/WKWebView; one-maintainer crate.
11. **Interop.** Native Rust; elm-style `Task`/`Subscription` suit WebSocket streaming well.
12. **Notable apps.** **COSMIC desktop** via `libcosmic` (966 ★, MPL-2.0; COSMIC epoch-1.11.0 2026-10-20) ([libcosmic](https://github.com/pop-os/libcosmic), [cosmic-epoch](https://github.com/pop-os/cosmic-epoch)); Halloy IRC (4.6k ★, GPL-3.0) ([repo](https://github.com/squidowl/halloy)).
13. **Verdict.** Not suited: no a11y, no virtualised table, tiny chart/node ecosystem, 11-month release gap. **Effort [INFERENCE]: ~16–24 person-months.**
14. **Risks.** No accessibility; release stagnation; no dock/table/charts; IME fragility; ecosystem version lag (plotters-iced vs 0.14).

---

## 5. Dioxus Native / Blitz

### Dioxus Native (Blitz renderer)
1. **Version/licence/maturity.** Dioxus 0.7.10 (2026-07-30) stable; **0.8.0-alpha.3 (2026-10-16)** with `dioxus-native` 0.8.0-alpha.3 and `blitz` **0.3.0-beta.4** (MIT OR Apache-2.0; 4.4k ★ Blitz, 39.7k ★ Dioxus [Main]) ([dioxus releases](https://github.com/DioxusLabs/dioxus/releases), [blitz README](https://github.com/DioxusLabs/blitz)). Blitz: "currently in a **beta** state… usable … if you are an early adopter and willing to live on the bleeding edge… many bugs and missing features." Dioxus 0.7 announced Dioxus Native as "first-ever version" with accessibility integration ([0.7.0 notes](https://github.com/DioxusLabs/dioxus/releases/tag/v0.7.0)). Backer: DioxusLabs.
2. **Node editor / dock / charts / tables.** None native. Because Blitz is an HTML/CSS renderer **without JS**, React/xyflow/ECharts cannot run; you'd write the editor in rsx + SVG, but **SVG styling (`fill`, `stroke`, dash, etc.) is "Not supported"** in Blitz ([CSS status](https://blitz.is/status/css)) — a blocker for DOM/SVG node editors and DOM-based charts. `canvas` = wgpu texture integration (example `wgpu_texture`).
3. **CSS support level (primary: [status page](https://blitz.is/status/css)).** Supported: flex, grid (no subgrid), floats, transforms 2D, transitions/animations, box-shadow, clip-path/mask, `@font-face`; Partial: `display:table` (emulated with grid), `border-collapse`, filters/backdrop-filter (Skia only; Vello Hybrid blur+drop-shadow only), `direction`; Not supported: `overflow:auto`, `text-shadow`, `mix-blend-mode`, `line-clamp`, 3D transforms, `content-visibility`; In progress: `position:sticky`, `text-overflow`. **Tailwind 4 specifically** (`@layer`, `@property`, `oklch`, `color-mix`, CSS variables): not listed on the status page → **insufficient data**; Dioxus 0.7 ships "zero-setup tailwind" integration for its normal webview targets ([0.7.0 notes](https://github.com/DioxusLabs/dioxus/releases/tag/v0.7.0)), not verified for Native.
4. **Webview.** Dioxus also has `dioxus-desktop` on **wry 0.57/tao 0.37** (webview mode) in 0.8-alpha ([alpha.3 notes](https://github.com/DioxusLabs/dioxus/releases/tag/v0.8.0-alpha.3)) — an alternative "Rust core + webview" route, evaluated by other parts of D2.
5. **A11y/IME.** AccessKit via `blitz-shell` (winit + AccessKit + muda). Blitz 0.3 milestone lists "Fix rendering CJK fonts on Apple platforms" and text selection (checked) ([ROADMAP #119](https://github.com/DioxusLabs/blitz/issues/119)). Vietnamese IME in `<input>`: insufficient data.
6. **Hot reload.** Dioxus **Subsecond** Rust hot-patching (`dx serve`) works on desktop/web/mobile — best Rust hot-reload story ([0.7.0 notes](https://github.com/DioxusLabs/dioxus/releases/tag/v0.7.0)).
7. **Interop.** Native Rust; React component reuse = none (rsx, not JSX).
8. **Notable apps.** Blitz Browser UI, TodoMVC, markdown viewer (examples); no established data-heavy app found.
9. **Verdict.** Interesting future path for "CSS-driven native" but unusable for this app today (no JS, no SVG styling, beta). **Effort [INFERENCE]: ~14–20 person-months + high risk**. **Risks:** alpha/beta churn (Dioxus 0.8-alpha ↔ Blitz beta lockstep; `dx components` broken in alpha.3), CSS gaps, no charts/node editor.

---

## 6. Xilem 0.4 / Masonry / Vello

### Xilem
1. **Version/maturity.** Xilem/Masonry **0.4.0 (2025-10-29)** — no release since, 12 months; Apache-2.0; 5.6k ★; README calls it "an **experimental** high-level architecture"; built on winit, Vello+wgpu, Parley text, AccessKit ([README](https://github.com/linebender/xilem/blob/main/README.md)). Community-run (Linebender). Vello 0.11.0 (2026-10-02), 4.5k ★, Apache-2.0/MIT — the renderer is actively released and reused by Slint (experimental renderer) and Blitz.
2. **Node editor/charts/dock/tables/markdown/webview:** none first-party; no third-party ecosystem found → insufficient data. Vello is a GPU 2D renderer, so charts must be written from scratch.
3. **IME/a11y.** AccessKit native (`TextInput placeholder invisible to AT` fixed Aug 2026, [#1701](https://github.com/linebender/xilem/issues/1701)). Text input still immature: [#388](https://github.com/linebender/xilem/issues/388) "Implement first-in-class text editing widget" (open), [#1417](https://github.com/linebender/xilem/issues/1417) basic undo/redo missing (open), [#1562](https://github.com/linebender/xilem/issues/1562) high CPU focusing text box on Linux (open) ([search](https://github.com/linebender/xilem/issues?q=is%3Aissue%20IME%20OR%20Vietnamese%20OR%20%22text%20input%22)). Vietnamese IME = insufficient data.
4. **Notable apps.** `xilem-chess` (hobby); no production data-heavy app found.
5. **Verdict.** Research-grade; skip. **Effort [INFERENCE]: >24 person-months.** Risks: no release in a year, no widgets (tables, docking, charts), undo/redo absent in text input.

---

## 7. Makepad

### Makepad
1. **Version/maturity.** Repo active (7.3k ★, MIT, pushed 2026-11-10); crates.io `makepad-widgets` 1.0.0 dated **2025-05-13** (MIT OR Apache-2.0) while main now advertises a new "Script Engine / live-editable UI DSL / Studio" ([README](https://github.com/makepad/makepad/blob/main/README.md)) → crates.io and git diverge; API stability unclear. Targets: macOS (Metal), Windows (DX11), Linux (OpenGL), wasm/WebGL, iOS, Android, tvOS, Quest (repo description + README).
2. **Components.** Widget catalogue app, Dock (Robrix uses "dockable tabs" layout), maps, glTF 3D; no node editor, no chart library, no markdown-grade rich text documented → insufficient data.
3. **Live design.** Live-editable DSL with hot reload in Makepad Studio — strongest "live design" of the Rust toolkits, but custom tooling.
4. **IME/a11y.** IME issues repeatedly fixed late: Linux fcitx [#795](https://github.com/makepad/makepad/issues/795) / [#591](https://github.com/makepad/makepad/issues/591) closed 2026-09-28; Windows [#756](https://github.com/makepad/makepad/issues/756) closed 2026-02-11; CJK/emoji [#179](https://github.com/makepad/makepad/issues/179) closed 2024-10-22. **Accessibility: [#196](https://github.com/makepad/makepad/issues/196) "On Accessibility" open since 2023-08; no AccessKit integration found** ([search](https://github.com/makepad/makepad/issues?q=is%3Aissue%20IME%20OR%20accessibility)).
5. **Notable apps.** **Robrix** (Matrix client; 515 ★, MIT; macOS/iOS/Android/Linux/Windows; dockable tabs; "no web engine") ([repo](https://github.com/project-robius/robrix)); **Moly** (AI/LLM chat client; `moly-ai/moly-ai` 423 ★, Apache-2.0; "early development") ([repo](https://github.com/moly-ai/moly-ai)) — closest to the agent-chat requirement.
6. **Verdict.** Not for this app: no a11y, own DSL, small ecosystem, no charts. **Effort [INFERENCE]: >24 person-months.**

---

## 8. Charting stack for large time series in Rust

| Option | Licence / version | Interactivity | Evidence for 10⁵–10⁶ points | Fit |
|---|---|---|---|---|
| `egui_plot` 0.38 | MIT/Apache, 2026-10 | pan, zoom, box-zoom, linked axes/cursor, legend, heatmap | 200k pts: 3.5 ms/frame after band rendering (PR #260; HW unknown); 1M+ needs own decimation | **Best interactive Rust option**, egui only |
| Rerun-style custom (TimeSeriesView) | Apache/MIT | linked time axis, view ranges, aggregation policy | production on multi-rate sensor data ([docs](https://rerun.io/docs/reference/types/views/time_series_view)) — numbers not published in page I read | Pattern to copy; not a reusable crate for other toolkits |
| `plotters` 0.3.7 | MIT, last crate release 2024-09 | none (static bitmap/SVG/canvas backends) | README claims "trillions of data points" capable [vendor]; egui_plot's ecosystem note says interactivity is JS-only ([ECOSYSTEM.md](https://github.com/emilk/egui_plot/blob/main/ECOSYSTEM.md)) | Good for PDF/PNG export + Slint image bridge; not interactive |
| `charts-rs` 2.3.0 | Apache-2.0, 2026-10 | static render (egui_plot's ECOSYSTEM.md labels it "JS wrapper"; I did not verify) | insufficient data | Report export candidate |
| GPUI Kit `chart` | Apache-2.0 | none documented | docs advise sampling | Dashboard sparklines only |
| iced `plotters-iced2`, `iced_aksel`, `feather-charts` | MIT/Apache | limited | insufficient data | No |
| Polars (+ downsample) | MIT | n/a | [INFERENCE] do min/max-per-pixel bucket downsampling in Rust (Polars/ndarray) → feed ≤ ~4k pts/series to any renderer; this is the only toolkit-agnostic way to hit 10-year × 12 series interactively | Pair with any renderer |
| Vello / GPU custom | Apache/MIT | whatever you build | scene performance is high [vendor] | Heavy DIY |

Conclusion [INFERENCE]: none of the Rust options reproduces ECharts (dataZoom, brush, heatmap, toolbox export, linked tooltips) out of the box; only egui_plot gets within reach. Reusing ECharts via a webview or keeping charts in a web panel is materially cheaper.

## 9. Embedding a webview — toolkit by toolkit

| Toolkit | Official? | Mechanism | Caveats (source) |
|---|---|---|---|
| wry (base) 0.57.2 | Tauri | `build_as_child` | macOS, Windows, Linux **X11 only**; Wayland requires GTK container path ([wry README](https://github.com/tauri-apps/wry)) |
| GPUI Kit | `gpui-webview` 0.9.1 (experimental) | wry child view | covers GPUI popovers unless GPUI Fast; no clipping in scroll regions; Windows overlay not supported; Linux Wayland unsupported ([README](https://github.com/longbridge/gpui-kit/blob/main/crates/webview/README.md)) |
| Slint | No (#3930 open) | Servo example → wgpu texture | "experimental and not ready for production use" ([README](https://github.com/slint-ui/slint/blob/master/examples/servo/README.md)) |
| egui | No | `egui_chromite` 0.0.1 (12 dl) | experimental; native child view would sit above GPU surface [INFERENCE] |
| iced | 3rd-party `iced_webview_v2` | Blitz/litehtml/Servo/CEF → texture | CEF/Servo are heavy; not WKWebView |
| Dioxus | `dioxus-desktop` (wry/tao) | native webview | separate non-Blitz renderer |
| Xilem / Makepad | none found | — | insufficient data |

## 10. AccessKit status snapshot

- Adapters released 2026-10-25: `accesskit_macos` 0.27.2, `accesskit_windows` 0.35.2, `accesskit_unix` 0.24.1, `accesskit_winit` 0.34.2; repo 1.6k ★ BSD-3 ([releases](https://github.com/AccessKit/accesskit/releases), [README](https://github.com/AccessKit/accesskit)).
- Self-described: "rough feature parity… enough functionality to make non-trivial applications accessible, including single-line and multi-line text input… **don't yet support rich text or hypertext**"; web adapter only "planned".
- Integrations: Bevy, egui, Freya, Slint, Xilem ([site](https://accesskit.dev/)), GPUI Kit, Blitz.
- [INFERENCE] macOS VoiceOver on custom-drawn UI is workable for forms/tables/buttons, weak for rendered markdown, node-graph canvases and dock-tab drag; a11y "desired" (not mandated) for this app, so it is a **secondary** differentiator vs. IME.

## 11. Bottom line for ezcross-ems (this part only)

Ranked by fit to R1–R5 [INFERENCE]:
1. **GPUI Kit** — richest widget set (Dock, DataTable, Editor, TextView/Markdown, MessageScroller), shadcn-like look, Rust-native with `ezc-agent`/`emsd`; blocked by chart zoom, no node editor, weekly breaking releases, **Vietnamese IME evidence (Zed #64707/#59464)**.
2. **egui (+egui_plot, snarl, egui_dock/tiles, egui_table, egui_commonmark)** — fastest route to a working data workbench, proven by Rerun; weak design-system fidelity, a11y limited, breaking releases.
3. **Slint** — nicest tooling and licensing is workable (royalty-free + About-dialog attribution), LibrePCB shows EDA viability; but must build charts/dock/grid/editor from scratch.
4. iced, Dioxus Native/Blitz, Xilem, Makepad — not recommended in 2026-11 for the reasons above.

No Rust-native option removes the need to rebuild the 7k-line xyflow editor (3–10 person-weeks) and the ECharts reporting layer (charts + export ≈ 2–4 person-months); a webview island for xyflow/ECharts/three.js/MapLibre inside a native Rust shell is the pragmatic hybrid, and only GPUI Kit (`gpui-webview`) has an in-toolkit component for it today (with the caveats in §9).

Effort summary [INFERENCE — assumes 1 experienced Rust UI engineer per person-month, existing REST/WS API unchanged]:

| Toolkit | 34 pages / ~414 comps | 7k-line node editor | Charts + export | Total (pm) |
|---|---|---|---|---|
| GPUI Kit | 6–9 pm | 1.5–2.5 pm | 2–3 pm | 12–18 |
| egui | 5–7 pm | 1–1.5 pm | 1.5–2.5 pm | 10–15 |
| Slint | 7–10 pm | 1–2 pm | 3–4 pm | 14–20 |
| iced | 8–11 pm | 2–3 pm | 3–4 pm | 16–24 |
| Dioxus Native | 7–10 pm | 3+ pm (SVG gap) | 3–4 pm | 14–20 + risk |
| Xilem / Makepad | >10 pm | >3 pm | >4 pm | >24 |

---

## Sources

- Slint: https://github.com/slint-ui/slint (README, LICENSE.md, FAQ.md, CHANGELOG.md, releases) · https://github.com/slint-ui/slint/blob/master/LICENSES/LicenseRef-Slint-Royalty-free-2.0.md · https://slint.dev/pricing · https://slint.dev/blog/slint-1.18-released · https://madewithslint.com · https://docs.slint.dev/latest/docs/slint/reference/std-widgets/overview/ · https://docs.slint.dev/latest/docs/slint/reference/std-widgets/views/standardtableview/ · https://github.com/slint-ui/slint/tree/master/examples (README.md, servo/README.md, plotter/README.md) · https://github.com/slint-ui/slint/issues/3930 · https://github.com/slint-ui/slint/issues?q=is%3Aissue%20macOS%20IME%20OR%20Vietnamese%20OR%20Telex · https://github.com/tilladam/slint-node-editor · https://github.com/LibrePCB/LibrePCB · https://github.com/LibrePCB/LibrePCB/blob/master/AGENTS.md
- GPUI Kit: https://github.com/longbridge/gpui-kit (README, release-notes.md, releases, crates/webview/README.md, issues) · https://gpui-kit.com/docs/comparison · https://gpui-kit.com/docs/accessibility · https://gpui-kit.com/component/chart · https://github.com/longbridge/gpui-fast · https://crates.io/crates/gpui-pre · https://crates.io/crates/gpui · https://crates.io/crates/gpui-kit · https://zed.dev/releases/stable · https://github.com/zed-industries/zed/issues/64707 · https://github.com/zed-industries/zed/issues/59464 · https://github.com/longbridge/gpui-kit/issues?q=is%3Aissue%20IME%20OR%20Vietnamese%20OR%20Telex%20OR%20composition · https://crates.io/crates/ferrum-flow · https://crates.io/crates/gpui-node-graph
- egui: https://github.com/emilk/egui (README, docs/accessibility.md, releases) · https://github.com/emilk/egui/issues?q=is%3Aissue%20IME%20macOS · https://github.com/emilk/egui_plot (README, CHANGELOG.md, ECOSYSTEM.md, PRs #258 #260, issue #18) · https://github.com/zakarumych/egui-snarl · https://github.com/rerun-io/rerun (README, Cargo.toml) · https://rerun.io/docs/reference/types/views/time_series_view · https://crates.io/crates/{egui_dock,egui-snarl,egui_commonmark,egui_tiles,egui_extras,egui_node_graph2,egui_graphs,egui_code_editor} · https://github.com/rerun-io/egui_crates
- iced: https://github.com/iced-rs/iced (README, issue #552, issues?q=IME) · https://github.com/pop-os/libcosmic · https://github.com/pop-os/cosmic-epoch · https://github.com/squidowl/halloy · https://github.com/franzos/iced_webview_v2 · https://crates.io/crates/{iced_aw,plotters-iced,plotters-iced2,iced_aksel,iced_nodegraph,iced_webview_v2}
- Dioxus/Blitz: https://github.com/DioxusLabs/blitz (README, issue #119) · https://blitz.is/status/css · https://github.com/DioxusLabs/dioxus/releases (v0.7.0, v0.8.0-alpha.3) · https://crates.io/crates/{blitz,dioxus-native}
- Xilem/Vello: https://github.com/linebender/xilem (README, releases, issues search) · https://github.com/linebender/vello · https://crates.io/crates/{xilem,masonry,vello}
- Makepad: https://github.com/makepad/makepad (README, issues?q=IME OR accessibility) · https://github.com/project-robius/robrix · https://github.com/moly-ai/moly-ai · https://crates.io/crates/makepad-widgets
- Plotting: https://github.com/plotters-rs/plotters · https://crates.io/crates/{plotters,charts-rs}
- AccessKit/wry: https://github.com/AccessKit/accesskit · https://accesskit.dev/ · https://github.com/tauri-apps/wry · https://crates.io/crates/{wry,accesskit_macos}
