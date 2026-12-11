# System architecture for the ezcross-ems platform

> **Status: the structure was agreed by the owner on 2026-11-18** ([ADR 0014](../adr/0014-system-architecture-agreed.md)). What was agreed is the SysML model and the diagrams in [README.md](README.md). The sketch in section 1 is older background; where it differs from the model, the model wins. Sections 2 and 3 are the reasoning behind it. Section 5.3 (technology per box) is decided ([ADR 0018](../adr/0018-technology-stack-per-block.md)); other items in sections 4 and 5 stay proposals unless marked decided. Decided earlier (2026-11-12, [ADR 0009](../adr/0009-run-locally-and-on-a-lab-server.md)): the platform runs **both** on a researcher's computer and on a lab server. No technology is named on purpose: boxes are responsibilities, and tools are chosen per box afterwards.

## 1. Diagram (version 2)

Version 2 adds four parts that the check in §3 found missing from version 1: sign-in, scheduler, local supervisor, and a progress-event path.

```mermaid
flowchart TB
  subgraph Clients
    DESK["Desktop app"]
    WEB["Web browser"]
  end
  UI["Workbench UI: planning canvas, asset inspector, runs, datasets, agent panel"]
  subgraph Platform["Platform services: one copy per computer or per lab server"]
    AUTH["Sign-in and access control"]
    API["Application API: workspaces, environments, datasets, runs, results"]
    MODEL["Site model: assets, connections, validation rules"]
    AGENT["AI agent: reasoning loop, approvals, tools"]
    SCHED["Scheduler: timed and repeating runs"]
    JOBS["Job runner: queue, progress, cancel"]
    ENG["Model engines: simulate, optimise, forecast, explain"]
    DATA[("Stores: database, dataset files, experiment records")]
  end
  SUP["Local supervisor: starts and stops the services, desktop only"]
  LLM["LLM providers"]
  IOE["IoE platform"]
  DESK --> UI
  WEB --> UI
  DESK --> SUP
  SUP -. "starts" .-> Platform
  UI --> AUTH
  UI --> MODEL
  UI --> API
  UI <--> AGENT
  API -- "progress events" --> UI
  AGENT --> API
  AGENT --> LLM
  API --> MODEL
  API --> JOBS
  SCHED --> JOBS
  JOBS --> ENG
  API --> DATA
  ENG --> DATA
  ENG -. "publish validated algorithms" .-> IOE
```

This sketch predates the SysML model. Where they differ, the model wins; see the diagrams in [README.md](README.md). The dashed IoE link shows algorithm publication, not a job-runner connection ([ADR 0016](../adr/0016-ioe-algorithm-direction.md)).

## 2. Responsibilities

| Part | Must do | Must not do |
|---|---|---|
| Workbench UI | One interface for desktop and web, built from panels | Hold rules or data that the services do not have |
| Site model | Be the single description of an environment; one set of rules for the UI, the API and the engines | Store layout of a particular view |
| Application API | Store everything; start runs; report progress | Run long calculations itself |
| AI agent | Act only through the same API a user would; ask for approval before changing anything | Reach the database or engines directly |
| Job runner and engines | Run long calculations; report progress; cancel | Decide who may run what |
| Local supervisor | Start, stop and update the services on a researcher's computer | Exist on the lab server |

## 3. Check against real apps

Sources: the surveys in this folder, plus the service lists in the Docker Compose files of 16 open-source apps read on 2026-11-12 (Dify, Superset, FlexMeasures, Windmill, Airflow, REopt API, Langflow, Open WebUI, MLflow, Label Studio, Argilla, OpenEMS, OpenSTEF reference, Sentry self-hosted, Langfuse, n8n). A compose file shows how an app is deployed, not how its code is organised.

### 3.1 Parts that match

| Part of the draft | Found in | Evidence |
|---|---|---|
| One UI for desktop and web | MATLAB and MATLAB Online, Hoppscotch, Spacedrive, Codex, JupyterLab Desktop | [desktop-app-survey.md](../research/platform/desktop-app-survey.md) §3.2 pattern 5 |
| Runs locally and on a server | JupyterLab Desktop (bundled local server, or connect to an existing one), Goose (local or external backend), ComfyUI Desktop | [desktop-app-survey.md](../research/platform/desktop-app-survey.md) §3.2 patterns 2 and 6 |
| One model, several views | PowerFactory, ETAP, PSS/E, Modelica, Grid2Op | [planning-canvas.md](../research/platform/planning-canvas.md) §1.1 |
| API separate from job workers | 10 of 16: Dify, Superset, FlexMeasures, Windmill, Airflow, REopt API, Langflow, Argilla, Langfuse, n8n | compose service lists |
| Separate database | 14 of 16 | compose service lists |
| Dataset or artefact file store beside the database | MLflow, Langfuse, Sentry | compose service lists |
| Agent as its own process, talking to the UI over a typed stream | Codex, Goose, Jan; Dify runs an `agent_backend` service | [desktop-app-survey.md](../research/platform/desktop-app-survey.md) §3.2 patterns 1 and 3 |
| Agent uses tools offered by the app | MCP is a dependency of 9 of 25 Python server apps | [component-app-survey.md](../research/platform/component-app-survey.md) §2 |

### 3.2 Parts version 1 was missing

| Missing part | Found in | Why it matters here |
|---|---|---|
| Local supervisor | ComfyUI Desktop and JupyterLab Desktop (the desktop app starts the engine); LM Studio, Ollama | "Both" means a researcher's computer has to start the services itself |
| Scheduler | Dify (`worker_beat`), Superset (`worker-beat`), Airflow (`scheduler`) | The app already has a schedules page |
| Progress-event path | Superset (`superset-websocket`), Dify (`api_websocket`) | Runs take minutes; the UI needs live progress |
| Sign-in and a front gateway | 6 of 16 put a proxy in front (Dify, Superset, Windmill, Label Studio, Langflow, OpenSTEF reference) | A lab server is shared, so access control is its own part |

### 3.3 Parts that differ or are unverified

- **Engines as a separate box:** in most surveyed apps the worker *is* the engine. Only REopt API runs its solver as its own service (`julia`), and Open WebUI keeps the model server (`ollama`) separate. Keeping the box is still useful as a boundary, but it need not be a separate process.
- **Site model shared as the same code by UI and services:** found only in KittyCAD's modeling app and Graphite ([shared-site-model-ownership.md](../research/platform/shared-site-model-ownership.md)). Common in design tools, not seen in energy tools.
- **Two-way link to a partner platform (IoE):** no surveyed app is evidence for it. The EMS publishes algorithms to IoE; the EMS job runner does not call IoE ([ADR 0016](../adr/0016-ioe-algorithm-direction.md)).
- **Energy peers** (OpenEMS, evcc, Home Assistant, FlexMeasures) ship a browser UI against a local or on-site server and no desktop app, so the desktop half rests on agent and notebook apps.

## 4. Open decisions, in order

1. ~~**Local and server data**~~: decided 2026-11-12, separate ([ADR 0010](../adr/0010-keep-local-and-server-data-separate.md)).
2. ~~**IoE direction**~~: decided, provide algorithms to IoE only ([ADR 0016](../adr/0016-ioe-algorithm-direction.md)).
3. ~~**Agreement on this diagram.**~~: decided 2026-11-18 ([ADR 0014](../adr/0014-system-architecture-agreed.md)).
4. ~~**Technology per box**~~: decided 2026-12-06 ([ADR 0018](../adr/0018-technology-stack-per-block.md)).

## 5. Design choices (proposals unless marked decided)

One recommendation or recorded decision per choice. Section 5.3 is decided in [ADR 0018](../adr/0018-technology-stack-per-block.md); other rows stay proposals unless marked decided. Evidence is in the linked reports; "unproven" marks what no test has confirmed yet.

### 5.1 Product shape

| Choice | Recommendation | Reason |
|---|---|---|
| Local and server data | **Decided** ([ADR 0010](../adr/0010-keep-local-and-server-data-separate.md)): separate, the app connects to one or the other | JupyterLab Desktop and Goose work this way; synchronising two databases is a project of its own |
| Same services in both places | Yes: the lab server and a researcher's computer run the same services | One code path to test; the engine is also usable without the UI |
| User interface | One web-technology UI for desktop and browser | Every surveyed tool with a web twin shares its UI; native toolkits cost 69-160 person-weeks against 7-9 |
| Layout | Three fixed panes (list, canvas, inspector), everything built as panels | 7 of 33 apps use resizable panes; none uses free docking |
| IoE platform | **Decided** ([ADR 0016](../adr/0016-ioe-algorithm-direction.md)): publish validated TU/e algorithms for IoE to run | Local runs do not depend on IoE |

### 5.2 Core rules

| Choice | Recommendation | Reason |
|---|---|---|
| Site model | One description of an environment, with layout of each view stored separately | PowerFactory, PSS/E and Modelica all separate model from diagram |
| Validation rules | Written once and used by the UI, the API and the engines | Today the same fact lives in three places |
| Application API | The only way to read or change data, for users and for the agent | One place for access control and audit |
| AI agent | Its own process; acts only through API tools; asks approval before any change | Codex, Goose and Jan are built this way |
| Long calculations | Always a job with progress and cancel, never inside an API request | 10 of 16 surveyed deployments separate the API from workers |

### 5.3 Technology per box

> **Status: Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md), 2026-12-06). Every box below is decided on the current working stack, with measured spike evidence preserved verbatim and future Rust/Vite options retained as explicit revisit triggers.

| Box | Decision | Status |
|---|---|---|
| UI | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)): React + TypeScript on the existing Next.js App Router workbench; xyflow, ECharts, MapLibre + deck.gl (planned geo view), three.js, `@/components/ui` shadcn primitives ([ADR 0015](../adr/0015-desktop-design-system-on-existing-primitives.md)); Vite migration deferred | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)). Mostly installed already; Vite move is 4-6 weeks and deferred until a static-bundle need justifies it |
| Desktop shell and local supervisor | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md); window per [ADR 0012](../adr/0012-desktop-window-electron.md)): Electron window paired with a cross-platform Python/Node local service supervisor (`desktop/electron` path), replacing macOS-only `emsd` (launchd, Unix socket, Keychain) and the `emswin` window of ADR 0008 | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)). Window: macOS measured ([spike 204](../research/platform/spikes/204-shell-test-macos.md)), Windows and Linux packaging and clean-account start/stop (#13, #229) tracked as validation/revisit gates |
| API, jobs, scheduler, engines | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)): Keep Python: FastAPI, SQLAlchemy 2.0 + asyncpg, PostgreSQL 16, Celery + Redis, SciPy/HiGHS, PyTorch and `packages/ezcross-engine` ([ADR 0016](../adr/0016-ioe-algorithm-direction.md), [ADR 0017](../adr/0017-keep-dispatch-by-objective.md)) | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)). Exists, 1,195 tests (1,210 backend test functions counted in [reuse-inventory.md](../research/platform/reuse-inventory.md)) |
| Site model | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)): Versioned canonical JSON Schema + RFC 8785 JCS contract with a shared validation corpus (`spec/site-validation-cases/` across backend, frontend, and harness); Rust/WASM retained as an optional drop-in accelerator, not a critical-path rewrite | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)). **Browser path tested** ([spike 205](../research/platform/spikes/205-site-model-wasm.md)): a 3-rule library loads under Next.js and Vite with no config, 47 KB gzipped, about 1.1 ms per 1,000-asset validation in Chromium. A full rule set, Firefox, Safari and the Python build are not measured |
| Agent | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)): TypeScript `ezc-core` / `ezc-server` / `ezc-wire` in its own Bun process ([ADR 0007](../adr/0007-ezc-server-agent-host.md)) acting strictly through typed API tools with core-owned fail-closed approval gates; Python loop stays until 20/20 eval parity ([ADR 0011](../adr/0011-grow-the-platform-out-of-the-current-app.md)); Rust rewrite deferred | **Decided** ([ADR 0018](../adr/0018-technology-stack-per-block.md)). Rust rewrite would take 10-12 weeks to match the current TypeScript agent. **Tool link tested** ([spike 206](../research/platform/spikes/206-agent-tool-link.md)): one API tool over MCP with the normal token; bad tokens refused with 401; 5-9 ms per call |

Shell evidence, both ways ([desktop-app-survey.md](../research/platform/desktop-app-survey.md) §3.4, [desktop-stack-comparison.md](../research/platform/desktop-stack-comparison.md) §4):

- **For Electron:** every surveyed app with a Python or R engine under a desktop shell ships Electron (ComfyUI Desktop, JupyterLab Desktop, Positron, RStudio); no Tauri app with a Python machine-learning engine was found. The two closest agent matches, Codex and Goose, are Electron. It gives one browser engine on every operating system.
- **For Tauri:** about half the memory in the one measurement made (192 against 412 MB idle, one Mac), 2 named advisories against Electron's 50 in 2026, and the shell is Rust like `emsd`. Jan and GitButler use it.
- **Tauri's size advantage hardly counts here:** 3.8 MB against 254 MB, beside a Python runtime pack of about 1.8 GB.
- **The test must cover the operating systems researchers use: macOS, Windows and Linux** (#203). Tauri uses a different browser engine on Windows (WebView2) and Linux (WebKitGTK), and neither has been measured.
- **macOS result** ([spike 204](../research/platform/spikes/204-shell-test-macos.md), partial): no shell is ruled out. The `emswin` web slot matches Tauri within noise; both hold 60 fps on every real page, and the 60 Hz cap comes off in both with a private WebKit preference. On the 500-node canvas at 120 Hz, WebKit reaches 63-82 fps against Electron's 117. Tauri uses about a third less memory than Electron. The `emswin` 30-minute soak did not complete. On Linux, a child web view in a winit window works on X11 only.
- Keep the shell behind a thin adapter so a later switch costs about 1-2 weeks.

Stores: PostgreSQL for records, Parquet files for datasets, MLflow for experiment records.

### 5.4 Security

| Choice | Recommendation |
|---|---|
| Access tokens | Never in a web address; live-progress streams send the token in a header |
| Agent | Approval policy lives in the agent core; a tool's own "read-only" label is not trusted |
| Desktop shell | The UI gets only the permissions it is given by name |
| Lab server | Sign-in gateway in front; each user sees only their own workspaces |
| Local install | Services listen on the local computer only |

### 5.5 What not to do

- Do not rewrite the 194-endpoint API in another language.
- Do not build a native (non-web) UI.
- Do not synchronise local and server data.
- Do not adopt an agent framework; none of 15 surveyed Rust agent apps uses one.
- Do not combine the agent rewrite with a UI rebuild in one step (Goose tried and reverted).
