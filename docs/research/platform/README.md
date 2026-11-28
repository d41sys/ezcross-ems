# ezcross-ems platform direction: best practices (2026-11)

> **Status: recommendations, not agreed.** Nothing on this page or in the linked reports has been accepted by the owner, and the platform has no agreed system architecture yet. The existing `docs/ARCHITECTURE.md` and `docs/D4.1-architecture-design.md` describe the earlier DigiRES web app only.

Research date: 2026-11-11. This page holds the recommended answers and a proposed plan. The detailed reports in this folder hold the evidence, citations and alternatives:

| Report | Question |
|---|---|
| [planning-canvas.md](planning-canvas.md) | 2D/3D planning editor for power systems (xyflow today) |
| [rust-agent-core.md](rust-agent-core.md) | Integrating a Rust AI-agent core with FastAPI/Celery, the JS view and the desktop daemon |
| [ui-stack.md](ui-stack.md) | UI technology and engineering-app UX; what EE tools and MATLAB use |
| [ems-scope-and-comparison-plan.md](ems-scope-and-comparison-plan.md) | Full EMS capability map vs this repo, and the comparison plan against 39 EMS/planning tools |
| [desktop-stack-comparison.md](desktop-stack-comparison.md) | Detailed desktop-stack comparison: 9 web shells, 14 native toolkits, 83 real apps, measured Tauri vs Electron; evidence in `desktop-*.md` |
| [rust-backend-stack.md](rust-backend-stack.md) | Rust backend stack and migration order: 35 Rust backends and 15 Rust agent apps surveyed; evidence in `rust-backend-apps.md`, `rust-agent-data-xai.md`, `shared-site-model-ownership.md` |
| [component-app-survey.md](component-app-survey.md) | Each component choice checked against dependency files of 33 frontends, 25 Python server apps and 9 energy projects |
| [../../architecture/system-architecture.md](../../architecture/system-architecture.md) | Technology-free system architecture (draft), checked against real apps; owner decisions are in ADR 0009 (runs both locally and on a server) and ADR 0010 (local and server data separate) |
| [spikes/205-site-model-wasm.md](spikes/205-site-model-wasm.md) | Spike #205: does one Rust rules library run in the browser under Next.js and Vite? (yes, measured) |
| [reuse-inventory.md](reuse-inventory.md) | Issue #201: what of the current app is kept, adapted or rebuilt, and change in place against rebuild |
| [spikes/206-agent-tool-link.md](spikes/206-agent-tool-link.md) | Spike #206: can a separate agent call an API tool over MCP with the user's token? (yes, measured) |
| [spikes/204-shell-test-macos.md](spikes/204-shell-test-macos.md) | Spike #204, macOS part: the ADR 0008 window against Tauri 2 and Electron on the real pages (no shell ruled out on macOS; Windows and Linux not tested) |
| [algorithm-copies-comparison.md](algorithm-copies-comparison.md) | Issue #236: the two copies of MILP, MPC, QMIX and rule-based run on one 24-hour site; feeds ADR 0013 (proposed) |
| [design-system.md](design-system.md) | Issue #260: a design system for the desktop app, separate from the IoE platform's; three routes and proposed target values; evidence in `design-system-*.md` |

The earlier operational-vendor comparison stays in [../ems-competitive-analysis.md](../ems-competitive-analysis.md); the comparison plan builds on it.

Estimates are for one senior engineer unless stated, and are inferences from repo size, not measurements.

## 1. Answers

### 1.1 Planning canvas (2D/3D)

- **Keep xyflow for the schematic.** Sites are tens to low hundreds of nodes; xyflow's maintainers report 450 nodes as "no issue", and a vendor benchmark sees smoothness loss only at 2-3k nodes. An IEC-grade single-line-diagram engine (JointJS+, GoJS, yFiles) pays off only for substation-grade SLDs with bays and protection.
- **Fix the data model first; it matters more than the library.** Today one fact can live in three places: Postgres rows, the boolean `SystemConfig`, and `metadata.grid_canvas_state` (which mixes layout with `customEdges`/`deletedNodeIds`). Every mature tool (PowerFactory, PSS/E `.sav`+`.sld`, CGMES EQ/DL/GL, Modelica annotations) keeps **one network model and stores only layout per view**. Target: a `SiteModel` with typed carrier terminals and connections, separate `View` records (schematic, plan, geo, 3D), per-run result overlays, immer-patch undo (agent edits undoable too), and one shared `validate()` used by UI, backend and agent.
- **Second view = geographic, not 3D.** MapLibre GL + deck.gl (PyPSA `explore()` uses deck.gl); `Building` rows already carry lat/lon and height, which gives 2.5D extrusion for free.
- **3D only where it decides something: PV roof layout and shading** (PV\*SOL, Aurora, PVsyst). None of the power-system tools checked offers a 3D network view. Keep the existing react-three-fiber building scene as a read-only preview driven by the model.
- **wgpu site-plan prototype:** stop extending the renderer; move its UI-free logic (kinds, occupancy, undo, readiness) into a Rust `site-model` crate that the agent core can use.

### 1.2 Rust AI-agent core

- **Separate process `ezc-agent`**, spawned by `emsd` over stdio (desktop) and reachable over WebSocket with the ADR 0007 ticket (web). Not a library inside `emsd` (a core panic would take down the supervisor of Postgres/Redis/FastAPI), not PyO3/napi-rs/WASM/Tauri commands. Boundary latency is irrelevant next to LLM and Celery time; crash isolation decides.
- **UI protocol: keep `ezc-wire` v2**, define it once in Rust, generate the TypeScript types. ACP (Zed, Goose) is an optional later adapter; it has no home for EMS frames such as `ask_user` with preflight issues or the outcome envelope.
- **Tools: curated MCP server inside FastAPI** (Pydantic in/out schemas), Rust client `rmcp`. The **core owns the approval policy** (`tool-policy.toml`), because MCP says tool annotations are untrusted; session start fails on an unknown tool or changed schema.
- **Safety rules:** approvals bound to an argument hash; two-phase plan/execute tools with a confirmation token on the existing plan-approval table; numbers are quoted from tool output, never computed by the model (claim-check ported); long Celery jobs as start/status/cancel job tools with the core owning polling, progress and honest cancellation.
- **Migration:** strangler. The existing NDJSON fixtures, JSONL sessions and the 20-case `ezc eval` are the acceptance suite; go/no-go is eval parity (20/20, D5 = 0). About 13-16 weeks.

### 1.3 UI technology ("EE tools use other languages")

- Legacy engineering suites (PowerFactory C++/Qt, PSCAD .NET, COMSOL Java, KiCad wxWidgets) chose their toolkits in an era when solver and UI shared one Windows process. **The newest rebuild goes the other way: MATLAB R2025a replaced its Java desktop with JavaScript/HTML/WebGL and split front end from compute.** That is the shape recommended here: web UI, separate compute engine.
- **Rust-native UI is proven for code editors (Zed/GPUI), not for engineering workbenches.** No Rust toolkit has an xyflow or ECharts equivalent.
- **Recommended shape: one SPA in a web shell, with the Rust core as separate processes.** Keep `emsd` + `proto` from ADR 0008; replace the hand-drawn `emswin` window and its WKWebView slots. Make the authenticated app a Vite SPA shared by web and desktop (SSR buys nothing behind a login; Next static export is blocked by redirects, headers, the next-auth handler and dynamic routes). About 7-9 weeks.
- **Shell: pending the gate; lean Tauri 2, Electron as fallback** (updated 2026-11-12, see the [detailed comparison](desktop-stack-comparison.md) §4.1). Tauri's WKWebView runs `requestAnimationFrame` at 60 Hz by default because of a WebKit preference. With it turned off (a private API), a plain WKWebView on this Mac reached 116 fps on xyflow (Electron 120) and 90 fps on the framer-motion + `backdrop-filter` scene (Electron 120); the chart scene needs a same-session re-run before comparing. Tauri 2 uses about half the memory and is 3.8 MB instead of 254 MB; Electron has one engine on every OS, Playwright E2E and what the closest analogues ship. Keep the shell behind a thin adapter so a switch costs 1-2 weeks.
- **Decided 2026-11-13: Electron** for the window ([ADR 0012](../../adr/0012-desktop-window-electron.md)), after the macOS shell test ([spike 204](spikes/204-shell-test-macos.md)) and the researchers' operating systems (macOS, Windows, Linux). The two lines above are kept as the earlier proposal. Keeping `emsd` is open: it is built on macOS-only parts (#229).
- **Workbench UX to adopt:** dockable panels (dockview), schema-driven property inspector with units, one command registry feeding menus, shortcuts, palette and agent tools, multi-document tabs with session restore, linked results workbench (shared cursor/brush, run-vs-run, decimation via LTTB/min-max), a Python console next to the engine, optional marimo notebooks.

### 1.4 EMS scope

66 capabilities mapped against standards and leading tools: **21 Y, 23 P, 22 N** (8 of the N rows are device protocols excluded by ADR 0006).

- **Strong (level with or ahead of the best tools):** optimisation breadth (MILP, MPC, RL), forecasting, explainability and audit, Sankey/heatmap reporting, and the only tool-using AI agent in the compared set.
- **Thin:** planning economics (rule-of-thumb sizing in `sizing.py`; `sensitivity.py` varies only revenue/CAPEX/OPEX; no multi-year or degradation; no demand charges), tariffs/markets (no price feed), operations (no alarm producer; NGSI-LD ingest returns 501), reporting (no load-duration curve, no ISO 50006 baseline/EnPI).
- **P0 compliance check:** `docs/eu-ai-act-compliance.md` says high-risk under Art. 6(2); a secondary source says the 2026 Digital Omnibus (Reg. (EU) 2026/1744) moves Annex III obligations to 2 Dec 2027. Art. 50 chatbot transparency applies to the agent from 2 Aug 2026. Verify against EUR-Lex.

### 1.5 Comparison plan

- **39 products in three tiers.** Tier 1 (hands-on benchmark): REopt, HOMER Pro, SAM, PyPSA, oemof-solph, OpenEMS, EVCC, EMHASS. Tier 2 (desk review + smoke test) includes PowerFactory, ETAP EMS, MATLAB/Simulink, pandapower, OpenDSS, Calliope, FlexMeasures. Tier 3 (feature sheets) includes PLEXOS, PSS/E, PSS SINCAL, NEPLAN.
- **Method:** 12 weighted dimensions with 1/3/5 anchors, evidence grades E0-E4, a reference site RS-1 (200 kWp PV, 250 kWh BESS, 10 EV chargers, 8,760 h, six scenarios) checked against a gold MILP solved with HiGHS.
- **First paper pass:** totals 2.3-3.3, too close to rank and they flip under an operational weighting; report per dimension only. ezcross-ems trails on planning (2 vs 5), tariffs/markets (2 vs 4), integration (2 vs 5).
- **Cost:** about 56 person-days, 6 calendar weeks with two people.

## 2. Target architecture

```mermaid
flowchart LR
  subgraph Desktop["Desktop app"]
    SHELL["Shell: Tauri 2 or Electron, pending gate<br/>window, menus, notifications"]
    SPA["SPA, React<br/>xyflow, geo, r3f, ECharts, agent UI"]
    SHELL --- SPA
  end
  WEB["Browser<br/>same SPA"]
  EMSD["emsd daemon, Rust<br/>supervisor, Unix socket"]
  AGENT["ezc-agent, Rust<br/>loop, policy, job tools"]
  subgraph Backend["Python backend"]
    API["FastAPI REST + /mcp"]
    CEL["Celery: simulation,<br/>optimisation, forecasting"]
    DB[("PostgreSQL + Redis")]
  end
  LLM["LLM providers"]
  SHELL -- "proto, socket" --> EMSD
  EMSD -- "spawns, stdio ezc-wire" --> AGENT
  EMSD -- "supervises" --> API
  EMSD -- "supervises" --> CEL
  SPA -- "REST + JWT" --> API
  SPA -- "WS ezc-wire" --> AGENT
  WEB -- "REST" --> API
  WEB -- "WS + ticket" --> AGENT
  AGENT -- "MCP, JWT per request" --> API
  AGENT --> LLM
  API --> DB
  API -- "enqueue" --> CEL --> DB
```

One canonical `SiteModel` (JSON Schema) is shared by the SPA (TS types), FastAPI (Pydantic) and the Rust crates (`site-model`, agent tools).

## 3. Roadmap

| Phase | Work | Weeks | Gate |
|---|---|---|---|
| 0 | Renderer gate on the real SPA (Tauri 2 with the 60 Hz preference off vs Electron); xyflow with 500 nodes and an r3f scene in the webview; AI Act text check | 1 | p95 frame within the display's budget, no frozen frames in a 30-min soak |
| 1 | `SiteModel` + views separation, shared `validate()`, patch-based undo. Proposal, not agreed: build it as a Rust crate, see [rust-backend-stack.md](rust-backend-stack.md) §4 | 5-6 | Old `grid_canvas_state` v3 migrates losslessly |
| 1 ∥ | Agent contract freeze: fixtures, `ezc-protocol` crate, `/mcp` skeleton | 2-3 | Fixtures round-trip in Rust; generated TS types replace hand-mirrored ones |
| 2 | SPA extraction + shell + packaging (app payload split from the 1.8 GB runtime pack) | 4-6 | Same SPA runs in browser and shell |
| 2 ∥ | xyflow hardening (typed ports, ELK auto layout, own symbol set, result overlay) | 3-4 | Invalid connections blocked by `validate()` |
| 3 | Rust agent core: loop, tools, extensions, host, eval parity | 10-12 | 20/20 eval, D5 = 0 |
| 3 ∥ | Planning economics: co-optimised sizing, sensitivity grid, multi-year/degradation, demand charges | 4-6 | Matches HiGHS gold on RS-1 |
| 4 | Geo view (MapLibre + deck.gl); 3D preview driven by the model; workbench UX (dockview, command registry, linked results) | 5-8 | — |
| ∥ | Comparison benchmark (two people) | 6 | Gold MILP agrees with ezcross-ems and PyPSA/oemof |

Phases marked ∥ run in parallel with the phase above them; with two to three engineers the critical path is about 6-8 months.

## 4. Decisions needed from the owner

1. ~~**Desktop shell**~~: decided 2026-11-13, Electron ([ADR 0012](../../adr/0012-desktop-window-electron.md)). The supervisor (`emsd` port or Electron's main process) is open (#229).
2. **Second agent:** retire the Python orchestrator/LLM gateway in `backend/app/services/agent/` at cutover, keeping its run, plan and audit tables (recommended), or keep two loops.
3. **HOMER Pro licence** for the benchmark (academic Base plan, research use) vs replacing it with FlexMeasures or Calliope in tier 1.
4. **Field data in `emsd`:** whether the daemon ingests device data (MQTT/Modbus first). This needs an ADR superseding the scope limit in ADR 0006.
5. **React Flow attribution:** `proOptions.hideAttribution` is set without a Pro subscription; subscribe or show the attribution.
