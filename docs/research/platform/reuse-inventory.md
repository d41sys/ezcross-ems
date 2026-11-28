# Reuse inventory: change the current app, or rebuild next to it? (issue #201)

> **Status: input for the owner, not a decision.** The recommendation in §4 is a proposal. No decision record is written here. §6 lists the questions that close #201.

Counted on 2026-11-13 at commit `e2358403` (`origin/dev`). Every count has its command in §7. Effort numbers are copied from the research reports with a link; "not estimated" means no report gives a number. Architecture blocks are the parts of [ezcross-platform.sysml](../../architecture/model/ezcross-platform.sysml) (lines 93-196).

## 1. Conclusion first

**Proposal: change the current app in place, step by step. Build new code in new folders only where the app has nothing today: the site model, the agent core and the desktop shell.** Do not rebuild the API, the calculations, the database or the UI components.

| Question | Answer | Basis |
|---|---|---|
| How much is kept as it is? | ECharts charts, the 194-endpoint API, 21 pure calculation modules, 38 tables, Celery tasks, 1,210 backend and 1,033 frontend unit tests (§2) | counts in §2 |
| What is adapted? | Design system (ADR 0015), planning canvas, asset inspector, run screens, access tokens, SSE progress, API layering (§2, §3) | conflicts C1-C8 |
| What is rebuilt or new? | Rebuilt: the second agent loop in Python goes away when the Rust agent core is in place. New, nothing to reuse: the site model and its rules, and the desktop shell | README §3; §2.2 P15; §2.4 |
| Is a rebuild next to the app supported by evidence? | No. The research gives 70-160 person-weeks for a native UI rewrite against 7-9 for the web path, advises against rewriting the API, and Goose removed a combined rewrite after a few weeks | §4 |

## 2. Inventory

Columns: **Rec** = keep, adapt or rebuild. **Effort** = from research, with source. **Block** = architecture block. LOC = lines of code, tests and stories excluded, `__fixtures__` and `__stories__` folders excluded (§7).

### 2.1 Interface (`frontend/`, Next.js 16, React 19)

Whole frontend: 33 pages, 7 layouts, 303 component files, 87,007 LOC in `app`, `components`, `lib`, `hooks`, `stores`. Tests: 166 unit test files with 1,033 test cases, 7 Playwright files with 19 cases.

| # | Candidate (path) | Count | Rec | Reason (one line) | Effort | Block |
|---|---|---|---|---|---|---|
| I1 | Design system `frontend/components/ui`, `frontend/styles/management-system.css` | 75 components, 74 stories, 13,544 LOC, CSS 610 lines; 30 test files; 5 of the 75 import `next/*` (`fade-in`, `link`, `logo-cloud`, `page-header`, `sonner`) | adapt (was "keep" until [ADR 0015](../../adr/0015-desktop-design-system-on-existing-primitives.md), 2026-11-18) | The desktop app gets its own brand styles on the same primitives; whether the component names stay is not decided ([design-system.md](design-system.md) §4). Almost plain React; the Vite plan leaves `components/` unchanged ([ui-stack.md](ui-stack.md) §3.2, line 145) | not estimated for the restyle; part of 2-3 weeks SPA extraction ([ui-stack.md](ui-stack.md) line 163) | WorkbenchUI (all panels) |
| I2 | Planning canvas `components/energy-system` and page `app/(dashboard)/environments/[id]` | 46 tsx + 7 ts, 7,161 LOC; page tree 2,318 LOC; 28 files import `@xyflow/react`; 7 test files | adapt | Keep xyflow; add typed ports, auto layout, symbols, result overlay; edges still derived plus patched ([planning-canvas.md](planning-canvas.md) §4.1, §5) | 3-4 weeks ([planning-canvas.md](planning-canvas.md) §7 row B) | PlanningCanvas |
| I3 | Asset inspector: `energy-system/properties-panel.tsx`, `components/building-panel`, `assets`, `asset-forms`, `lec-panel` | building-panel 2,809 LOC; assets 154; asset-forms 47; lec-panel 399; 3D scene in building-panel | adapt | Forms read booleans and ad-hoc fields; must read the site model; keep the r3f preview read-only ([README](README.md) §1.1) | not estimated | AssetInspector |
| I4 | Run screens: `components/forecasting`, `experiments`, `optimization`, `simulations`, `explanation-lab`, `schedules` | 7,003 / 4,664 / 3,955 / 800 / 2,602 / 981 LOC; 18 / 17 / 18 / 3 / 15 / 4 tsx | keep | Screens are working product; only the data hooks change (progress events, token in header) | not estimated | RunsPanel |
| I5 | Charts `components/charts`, ECharts theme | 8 tsx + 3 ts, 3,483 LOC; 20 files import echarts; 5 test files | keep | ECharts stays ([README](README.md) §1.3) | 0 | RunsPanel |
| I6 | Dataset and library screens `components/datasets`, `library` | 1,332 / 1,058 LOC | keep | Working; dataset store stays in Python | not estimated | DatasetsPanel |
| I7 | Agent drawer `components/agent`, `lib/agent` | 22 tsx + 7 ts, 4,951 LOC; lib 2,584 LOC; 25 test files | keep | Rust core keeps `ezc-wire` v2; "only the type import changes" ([rust-agent-core.md](rust-agent-core.md) §4.2) | part of agent core, 10-12 weeks ([README](README.md) §3 phase 3) | AgentPanel |
| I8 | Dashboard and project list `components/dashboard`, `app/(dashboard)/dashboard` | 2,385 + 595 LOC; 8 test files | adapt | Becomes the "list" pane of the three-pane layout ([system-architecture.md](../../architecture/system-architecture.md) §5.1) | not estimated | WorkbenchUI (layout) |
| I9 | App shell: `components/layout`, `workspace`, `auth`, `providers`, `command-palette`, `settings`, `notifications`; `app/api/auth/[...nextauth]/route.ts`; `proxy.ts` | 2,082 / 1,286 / 313 / 179 / 202 / 1,072 / 356 LOC; 1 route handler | adapt | Next-only parts (router, next-auth) change for a Vite SPA | 2-3 weeks SPA extraction, 81 files touched ([ui-stack.md](ui-stack.md) lines 145, 163) | WorkbenchUI, AccessControl (client) |
| I10 | API client and state: `lib/api`, `hooks`, `stores` | 23 files, 3,659 LOC; hooks 1,756; stores 67 | adapt | Types are hand-written (no OpenAPI generator in `frontend/package.json`); token must move out of URLs (C1) | not estimated | WorkbenchUI to ApplicationApi |
| I11 | Marketing, demos, docs: `components/marketing`, `demos`, `demonstrations`, `docs`; `app/(marketing)` | 380 / 758 / 4,830 / 820 LOC; 3 pages | keep | Not in the model. Stays in a Next site ([ui-stack.md](ui-stack.md) §3.3 `apps/site`) | 0 | none (outside the model) |

### 2.2 Python (`backend/`, FastAPI, Celery, SQLAlchemy)

Backend: 48,005 LOC in `backend/app`. Tests: 134 files, 1,210 test functions (the architecture draft says 1,195; the difference is not explained).

| # | Candidate (path) | Count | Rec | Reason (one line) | Effort | Block |
|---|---|---|---|---|---|---|
| P1 | API endpoints `backend/app/api/v1/endpoints` | 194 route decorators in 36 files, 8,174 LOC; 178 `Depends(get_current_...)` | keep | "Do not rewrite the 194-endpoint API in another language" ([system-architecture.md](../../architecture/system-architecture.md) §5.5) | MCP `/mcp` skeleton in the 2-3 weeks agent contract freeze ([README](README.md) §3) | ApplicationApi |
| P2 | Endpoint layering: 8 of 36 endpoint files run DB queries themselves | 50 `select(`/`.execute(` hits; largest `rule_extraction.py` 14, `simulations.py` 12 | adapt | Move queries and the rule code into `services/` (C2) | not estimated | ApplicationApi |
| P3 | Services (general) `backend/app/services/*.py` plus folders | 128 files, 26,732 LOC | keep | Working logic; split by block later | not estimated | ApplicationApi, Stores |
| P4 | Calculations `services/calculations` | 21 modules, 3,808 LOC; 0 of 21 import SQLAlchemy, models or repositories; 13 test files, 159 tests | keep | Pure functions, the best reuse candidate | not estimated | Simulation, Forecasting engines |
| P5 | Planning economics `sizing.py`, `sensitivity.py`, `costs.py` | rule-of-thumb sizing; sensitivity varies revenue, CAPEX, OPEX only | adapt | Thin against HOMER and REopt ([README](README.md) §1.4) | 4-6 weeks ([README](README.md) §3 phase 3 parallel) | OptimisationEngine |
| P6 | Optimisation services `services/optimization` | 25 files, 6,156 LOC; algorithms folder 2,322 LOC (milp, mpc, qmix, rule_based, ppo, sac, hybrid); 17 test files, 228 tests | adapt | Same algorithm names also exist in `ezcross-engine`; pick one home (C6) | not estimated | OptimisationEngine |
| P7 | Engine package `packages/ezcross-engine` | 55 files, 14,507 LOC; algorithms folder 4,959 LOC; 29 test files, 230 tests; 11 backend files import it | keep | Already the "engine behind a thin bridge" shape ([engine README](../../../packages/ezcross-engine/README.md)) | not estimated | local engines |
| P8 | Explanations `services/explanation`, `services/explanations`, `shap_explainer.py` | 4 + 13 files, 1,064 + 1,408 LOC; 85 tests | keep | Differentiator ([README](README.md) §1.4 "strong") | 0 | ExplanationEngine |
| P9 | Celery tasks `app/tasks` | 10 task decorators in 10 files, 1,150 LOC; Redis broker; 2 test functions in `tests/tasks` | keep | Matches "10 of 16 apps separate API and worker" ([system-architecture.md](../../architecture/system-architecture.md) §3.1) | not estimated | JobRunner |
| P10 | Run progress (SSE with a database poll every 1.5 s) `endpoints/simulations.py:272-352`, `experiments.py:910-1020` | 2 SSE endpoints | adapt | Token in the URL (C1); no generic progress event | not estimated | JobRunner to WorkbenchUI |
| P11 | Scheduler `schedule_task.py`, `schedule_service.py`, `endpoints/schedules.py`, beat in `celery_app.py:27-32` | 151 + 102 LOC; 5 endpoints; beat tick 300 s | keep | Already the "Scheduler" box | 0 | Scheduler |
| P12 | Sign-in and access `core/security.py`, `core/deps.py`, `endpoints/auth.py`, `workspace_service.py`, `agent/ws_ticket.py` | 53 / 92 / 123 / 210 / 74 LOC; `get_current_workspace` used in 1 of 36 endpoint files (`library.py`); 33 files use `get_current_user` | adapt | JWT works; query-token path and per-user lab-server isolation need work (C1). Isolation on a shared server was not tested | not estimated | AccessControl |
| P13 | Models, repositories, migrations `app/models`, `app/repositories`, `alembic/versions` | 25 model files, 38 tables, 1,960 LOC; 21 repository files, 2,529 LOC; 48 migrations, 3,544 LOC | keep | Add new tables with new migrations; never edit old ones | not estimated | Stores |
| P14 | Seeds and demo data `app/seed*.py`, `backend/fixtures` | 8 files, 4,146 LOC | keep | Demo and test fixtures, not product code | 0 | Stores (dev only) |
| P15 | Site model and rules | none: no connection table, no backend connection or carrier rule; `schemas/asset.py` has no validator (validators only in `schemas/agent.py`, `schemas/auth.py`) | rebuild | Nothing to reuse; new `SiteModel` with views, shared `validate()` (C4, C5) | 5-6 weeks ([README](README.md) §3 phase 1); Rust crate +1-2 ([planning-canvas.md](planning-canvas.md) §7 row E) | SiteModelRules |

### 2.3 Data

The dev database was **not measured**. `digires-postgres` was `Exited (0)` when checked (`docker ps -a`, 2026-11-13), nothing listened on port 5432, and the running `ioe-postgres` on 5433 holds databases `ioe` and `ioe_test` (another project), so no `SELECT count(*)` was run. Row counts for every row below: not measured. Run the query in §7 when `digires-postgres` is up.

| # | Candidate | What is known | Rec | Reason | Block |
|---|---|---|---|---|---|
| D1 | `grid_canvas_state` inside `environments.metadata` (JSON, `models/environment.py:27`) | Layout version 3 (`frontend/lib/environment-metadata.ts:40`); fields: positions, sizes, `customEdges`, `deletedEdgeIds`, `deletedNodeIds`, viewport, annotations ([planning-canvas.md](planning-canvas.md) §4.1). Edge type has no carrier or port type (`frontend/types/environment-metadata.ts:94-100`). Rows: not measured | adapt | Forward-only migrator to views plus connections; roadmap gate "migrates losslessly" ([README](README.md) §3 phase 1); needs fixtures from real environments ([planning-canvas.md](planning-canvas.md) §8) | Stores, SiteModelRules |
| D2 | Site rows: `environments`, `buildings`, `assets`, `lecs`, `scenarios`, `strategies` | Parameters are model facts and stay the system of record ([planning-canvas.md](planning-canvas.md) §4.2). Rows: not measured | keep | No coordinates on assets, no terminals ([planning-canvas.md](planning-canvas.md) §4.1) | Stores |
| D3 | Datasets and time series: `datasets`, `building_timeseries`, `forecast_actuals` | Dataset files are not part of this repo. Upload path: `environment_file_storage.py:71` writes to a local folder (location not checked). Table rows: not measured | keep | Parquet and file store is the proposed target ([system-architecture.md](../../architecture/system-architecture.md) §5.3); move later | Stores (DatasetFileStore) |
| D4 | Experiment records: `experiments`, `forecast_tasks`, `explanation_artifacts`, `shap_explanations`, `algorithm_comparisons`; MLflow client `mlflow_service.py` (281 LOC) | Rows: not measured | keep | Proposed store is MLflow ([system-architecture.md](../../architecture/system-architecture.md) §5.3) | ExperimentRecordStore |
| D5 | Agent tables: `agent_conversations`, `agent_events`, `agent_inputs`, `agent_messages`, `agent_plans`, `agent_runs`, `agent_session_entries`, `specialist_tasks` | 8 tables. Rows: not measured | keep | README §4 decision 2: keep run, plan and audit tables when the Python loop retires | Stores (audit) |
| D6 | Accounts: `users`, `workspaces`, `workspace_members`, `workspace_invites` | Rows: not measured | keep | Needed by any access design | AccessControl |

Local and server data stay separate ([ADR 0010](../../adr/0010-keep-local-and-server-data-separate.md)). So "keep" means: the Alembic chain upgrades each install in place. There is no sync to build.

### 2.4 Agents

| # | Candidate | Count | Rec | Reason | Effort | Block |
|---|---|---|---|---|---|---|
| A1 | Bun harness `harness/` (`ezc-ai`, `ezc-core`, `ezc-harness`, `ezc-wire`, `ezc-cli`, `ezc-server`) | 6 packages, 13,286 LOC (src, no tests); 381 test cases in 28 test files; 8 forecast tools (`ezc-harness/src/ems/forecast-tools.ts`); host adopted in [ADR 0007](../../adr/0007-ezc-server-agent-host.md) | keep now, rebuild in Rust later | It is the agent users get when `NEXT_PUBLIC_EZC_WIRE_SOURCE=1`; the Rust core replaces it by strangler, with this code as the test suite ([rust-agent-core.md](rust-agent-core.md) §4.3) | 10-12 weeks for the core; 13-16 weeks in total ([README](README.md) §3, §1.2; [rust-agent-core.md](rust-agent-core.md) line 330) | AiAgent |
| A2 | Eval `harness/packages/ezc-cli/evals/forecast-v1.jsonl` + `src/eval/` | 20 cases (`wc -l`); runner, scoring, report in `src/eval/` | keep | Go/no-go for any agent change: 20/20 and D5 = 0 ([README](README.md) §1.2). Kept as a dev-only Bun client ([rust-agent-core.md](rust-agent-core.md) §4.2) | 0 | AiAgent (acceptance test) |
| A3 | Python agent loop `backend/app/services/agent` + `endpoints/agent.py`, `agent_sessions.py` | 19 files, 2,020 LOC; 14 endpoints; 3 registered tools (`run_experiment`, `get_explanation_artifact`, `get_evidence_block`); 7 test files, 71 tests | rebuild (retire) | It is the default transport (`restSource`, `frontend/components/agent/agent-provider.tsx:112-126`); a second loop that [ADR 0007](../../adr/0007-ezc-server-agent-host.md) option 1 rejected. Needs an owner decision | not estimated | AiAgent |
| A4 | Agent tool surface in FastAPI | 0 MCP endpoints today (spike 206 tested one) | rebuild (new) | Tools over MCP with the user's token ([spike 206](spikes/206-agent-tool-link.md)) | 2-3 weeks contract freeze ([README](README.md) §3) | ApplicationApi (ToolPort) |

### 2.5 Tests by area

| Area | Files | Cases | Source |
|---|---|---|---|
| Backend services | 74 files | 816 | `backend/tests/services` |
| Backend API and root | 36 files | 214 | `backend/tests/test_*.py` |
| Backend integration | 16 files | 137 | `backend/tests/integration` |
| Backend models, repos, schemas, tasks, validation | 8 files | 43 | `backend/tests/{models,repositories,schemas,tasks,validation}` |
| `ezcross-engine` | 29 files | 230 | `packages/ezcross-engine/tests` |
| Frontend components | 126 files | not split | `frontend/test/components` (1,033 cases over all 166 files) |
| Frontend lib, app, hooks | 38 files | not split | `frontend/test/{lib,app,hooks}` |
| Playwright E2E | 7 files | 19 | `frontend/e2e` |
| Harness | 28 files | 381 | `harness/packages/*` |

Areas with weak cover: Celery tasks (2 cases for 10 tasks), canvas persistence (1 test file for `grid_canvas_state`: `test/lib/environment-metadata-grid-canvas.test.ts`), schedules UI (1 test file). A migrator for D1 needs new fixtures, not these.

## 3. Where today's code conflicts with the proposed architecture

| ID | Conflict | Evidence | Rule it breaks | Fix size |
|---|---|---|---|---|
| C1 | Access token in the web address for live progress | `frontend/components/forecasting/results/use-experiment-run.ts:72-73` (comment: "EventSource cannot send headers"); `frontend/hooks/use-sse-stream.ts:78`; backend `core/deps.py:33` `get_current_user_sse`, used at `experiments.py:969` and `simulations.py:362` | [§5.4](../../architecture/system-architecture.md): tokens never in a web address | Small: fetch-based stream with a header, or a short-lived ticket as the agent already uses (`agent/ws_ticket.py`) |
| C2 | Business logic outside services | `endpoints/rule_extraction.py` (363 lines): `_extract_rules_from_dispatch` at line 106, 14 query hits; `experiments.py` is 1,045 lines with helpers such as `_strip_large_result_fields` (line 319); 8 of 36 endpoint files query the DB | §2: API stores and starts runs; it must not hold rules | Medium: move, do not rewrite |
| C3 | Two agent loops | Bun harness (A1) and Python orchestrator (A3); default drawer path is the Python one (`agent-provider.tsx:112-126`) | §2: agent acts only through the API, one loop | Owner decision ([README](README.md) §4 item 2) |
| C4 | Canvas state has no `ports` or `carrier` | `types/environment-metadata.ts:94-100` has handles only; [spike 205](spikes/205-site-model-wasm.md) line 34: "The `ports` array is new"; no connection table ([planning-canvas.md](planning-canvas.md) §4.1). Two version fields: `version: 1 \| 2` (`types/environment-metadata.ts:131`) and layout version 3 (`lib/environment-metadata.ts:40`) | §5.2: one site model, layout stored apart | 5-6 weeks (P15) |
| C5 | Site rules live in the UI only, and are advice only | `frontend/lib/spatial-suggestions.ts` (122 lines, suggestion type `validation`); `frontend/lib/network-topology.ts` (292 lines); 0 uses of `isValidConnection`; backend has no connection rule (P15); the agent preflight in `harness/.../ems/preflight.ts` checks forecast inputs, not sites | §5.2: rules written once, used by UI, API and engines | Inside P15 |
| C6 | Two copies of the same algorithms | `backend/app/services/optimization/algorithms/{milp,mpc,qmix,rule_based}.py` (2,322 LOC in folder) and `packages/ezcross-engine/ezcross_engine/algorithms/{milp,mpc,qmix,rule_based}.py` (4,959 LOC in folder); `ezcross_engine` imported by 11 backend files, 0 of them in `optimization/algorithms/`. The engine README still lists MILP and MPC as "pending" although the files exist | Engine README: "not by re-implementing solver logic in `backend/app/services/...`" | Not estimated; compare behaviour first |
| C7 | API types are hand-mirrored | 35 schema files, 2,449 LOC in `backend/app/schemas` against 23 files, 3,659 LOC in `frontend/lib/api`; no generator in `frontend/package.json` | [README](README.md) §3 phase 1 parallel: generated TS types | Small per type; many types |
| C8 | UI tied to Next | `app/api/auth/[...nextauth]/route.ts`, `next-auth` 5.0.0-beta.32, `proxy.ts`; 40 files use `next/navigation`, 12 `next/link` ([ui-stack.md](ui-stack.md) line 162); 30 component files import `next/*` (`grep -rln "from 'next/" frontend/components`) | One UI for desktop and web ([system-architecture.md](../../architecture/system-architecture.md) §5.1) | 2-3 weeks |
| C9 | Desktop folder is not in git | `desktop/` (ADR 0008 `emsd`, `emswin`) is untracked in the owner's main checkout and absent from `origin/dev` | ADR 0008 | Not inventoried: no tracked code to count |

## 4. Two paths

Definitions used here:

- **(a) Change in place.** Work happens in `frontend/`, `backend/`, `harness/` through pull requests on `dev`. The product runs after every step. New folders are added only for new parts (site-model crate, agent core, shell).
- **(b) Rebuild next to it.** A new tree in this repository (for example `apps/app`, `packages/ui`, a new API) is built to feature parity while `frontend/` and `backend/` are frozen. One cutover at the end. The folder layout in [ui-stack.md](ui-stack.md) §3.3 is the nearest example, but it is a move of existing code, not a rewrite.

| | (a) Change in place | (b) Rebuild next to it |
|---|---|---|
| Reused | Everything in §2 marked keep (I1, I4-I7, I11, P1, P3-P4, P7-P9, P11, P13-P14, D1-D6, A1-A2) and the adapt rows, one at a time | Only what is copied across: components, calculations, tables. The copy is a second code base until cutover |
| Thrown away | The Python agent loop (A3) at cutover; hand-written UI mirrors of site rules (C5); the Next router and next-auth (C8) | The old app at cutover: 87,007 frontend LOC, 48,005 backend LOC, 1,210 + 1,033 tests, unless ported |
| Main risk | Slow. Old shapes (canvas JSON, two version fields) stay in the way until each step lands; the order of steps matters ([README](README.md) §3) | Two products for months. Each bug fix is made twice. `grid_canvas_state` data must still be migrated. Repeats the state the repo is already in: two agent loops (A1, A3) and two algorithm copies (C6) |
| Effort | Roadmap: 6-8 months critical path with 2-3 engineers ([README](README.md) §3). Parts: SPA 2-3 weeks, site model 5-6, canvas 3-4, agent core 10-12 | Not estimated for API, services or database. Only native UI rewrites are costed: 70-160 person-weeks against 7-9 for the web path ([desktop-native-toolkits.md](desktop-native-toolkits.md) lines 11-12) |
| Evidence for | Goose kept Electron and changed the backend protocol alone, merged 2026-07-02 ([desktop-app-survey.md](desktop-app-survey.md) line 137); LM Studio split the daemon out first (line 138). "Do not rewrite the 194-endpoint API"; "do not combine the agent rewrite with a UI rebuild in one step" ([system-architecture.md](../../architecture/system-architecture.md) §5.5) | MATLAB rebuilt its desktop UI as a web UI over a split-out engine, after 2 years of betas ([desktop-app-survey.md](desktop-app-survey.md) line 136). Codex rewrote its agent core from TypeScript to Rust, secondary source ([rust-agent-core.md](rust-agent-core.md) line 19); a core rewrite, not a whole-app rebuild [INFERENCE] |
| Evidence against | Rust agent core and site-model crate are new code anyway; (a) must still make room for them in `dev` without blocking feature work [INFERENCE]. Old shapes stay until each step lands | Goose's combined UI refresh plus backend change (`ui/goose2`) was removed 2026-05-22: it "made it difficult to ship something of the quality we aim for" ([desktop-app-survey.md](desktop-app-survey.md) line 137). No successful whole-app rebuild beside a live app of this size is in the reports. PostHog keeps Rust beside Django in one repo, but adds subprojects, it does not replace the app ([rust-backend-apps.md](rust-backend-apps.md) line 270) |
| Does not cover | Windows and Linux shell: still open ([#203](https://github.com/d41sys/ezcross-ems/issues/203)); not part of this question | same |

Note on the Goose rows: the architecture draft §5.5 cites Goose in one line. The details are in the survey rows above. [system-architecture.md](../../architecture/system-architecture.md) has no section 6 at this commit.

### Proposal (marked: not agreed)

Take path (a), in the roadmap order of [README](README.md) §3, with three rules:

1. **One variable per step.** Site model first (phase 1), then SPA and shell (phase 2), then the agent core (phase 3). Never the agent core and the UI move in the same step.
2. **New folders only for new parts:** the site-model crate, the agent core, the desktop shell. Everything else is edited where it is.
3. **Each step has a gate that exists today:** `grid_canvas_state` v3 migrates losslessly (phase 1 gate); 20/20 eval and D5 = 0 (phase 3 gate); 1,210 backend and 1,033 frontend cases stay green.

Reasons: (1) every count in §2 shows working code in the blocks the model keeps; (2) the only block with nothing to reuse is the site model (P15); (3) the one rebuild case with real evidence is the agent, and the strangler path for it is already written ([rust-agent-core.md](rust-agent-core.md) §4.3); (4) path (b) has no estimate and no success case in the research.

## 5. Not measured, not checked

| Item | Why |
|---|---|
| Row counts in `digires` (D1-D6) | `digires-postgres` was stopped; no query run. Query in §7 |
| Whether a lab server isolates users | `get_current_workspace` is in 1 of 36 endpoint files; per-user filtering in the other files was not read |
| Engine duplication (C6): same behaviour or not | Names and sizes compared only; no run |
| Frontend: how much business logic sits in `lib/` | Two files read (C5); the rest of `lib/` was not audited |
| Effort for API layering, I3, I4, I6, I8, I10, P2-P4, P6, P9, P12-P13, C2, C6, C7 | No report gives a number |
| Windows and Linux (#203) | One Mac only; not part of #201 |
| `desktop/` | Untracked in the main checkout; not read |

## 6. Questions the owner must answer to close #201

The issue has two done-when boxes. The first (inventory) is this file. The second (a decision record) needs these answers; the record is not written here.

1. **Path.** Which path?
   - (a) Change in place, in roadmap order (proposal).
   - (b) Rebuild next to the app and cut over once.
   - (c) Mixed: change in place, but build the canvas and site model as a new package that the old pages import step by step.
2. **Second agent loop (A3).** What happens to the Python loop in `backend/app/services/agent/`?
   - Retire it when the Rust core reaches 20/20 and D5 = 0, keep its run, plan and audit tables (README §4 item 2, proposal).
   - Keep both loops.
   - Retire it earlier: make the Bun agent the default now (set `NEXT_PUBLIC_EZC_WIRE_SOURCE=1`) and delete A3 after.
3. **Existing canvas data (D1).** How strict is the data promise?
   - Every saved environment migrates with no loss (needs fixtures from real data; effort inside the 5-6 weeks).
   - Migrate sites and positions; drop `customEdges` that cannot be typed (lossy; owner signs off).
   - Start fresh, keep only `buildings`, `assets`, `lecs` rows.
4. **Algorithm home (C6).** Where do MILP, MPC, QMIX and rule-based live?
   - `packages/ezcross-engine` only; backend calls it through the bridge.
   - Backend `services/optimization` stays; engine package is trimmed.
   - Decide after a behaviour comparison on one site (not run yet).
5. **Marketing and demo code (I11).** Keep in a Next site, move to a separate repo, or delete? (Not in the architecture model.)

## 7. How the numbers were made

Run from the worktree root on `e2358403`. LOC = `cat` of the files through `wc -l`.

| Count | Command |
|---|---|
| Pages, layouts | `find frontend/app -name page.tsx \| wc -l` (33); `-name layout.tsx` (7) |
| Frontend LOC | `find <dir> -type f \( -name '*.ts' -o -name '*.tsx' \) -not -name '*.test.*' -not -name '*.stories.*' -not -path '*/__*' \| xargs cat \| wc -l` |
| Component files | `find frontend/components -name '*.tsx' -not -name '*.stories.tsx' -not -path '*/__*' \| wc -l` (303; [ui-stack.md](ui-stack.md) says 414 and 159 `ui` files, counted differently) |
| xyflow / echarts / three imports | `grep -rln "@xyflow/react" frontend --include=*.ts --include=*.tsx` (28, node_modules excluded); echarts 20; `@react-three` 4 |
| Frontend tests | `find frontend -path frontend/node_modules -prune -o \( -name '*.test.ts' -o -name '*.test.tsx' \) -print` (166 files); `grep -hE '^\s*(it\|test)(\.each)?\('` (1,033); `e2e` 19 |
| Endpoints | `grep -rEn "^@router\.(get\|post\|put\|patch\|delete)" backend/app/api` (194) |
| Direct DB use in endpoints | `grep -lE 'select\(\|\.execute\(' backend/app/api/v1/endpoints/*.py` (8 files); `grep -cE` summed (50) |
| Backend LOC | `find backend/app -name '*.py' \| xargs cat \| wc -l` (48,005); per folder the same |
| Pure calculations | `grep -lE 'sqlalchemy\|app\.models\|app\.repositories\|from app\.core' backend/app/services/calculations/*.py` (0) |
| Backend tests | `grep -rE '^\s*(async )?def test_' backend/tests` (1,210); per folder the same |
| Tables | `grep -rhE "__tablename__" backend/app/models` (38) |
| Migrations | `ls backend/alembic/versions \| wc -l` (48) |
| Celery tasks | `grep -rE "@(celery_app\.task\|shared_task)" backend/app/tasks` (10) |
| Engine package | `find packages/ezcross-engine/ezcross_engine -name '*.py'` (55 files, 14,507 LOC); tests 29 files, 230 |
| Harness | `find harness/packages -name '*.ts'` minus tests (13,286 LOC); `grep -rEh '^\s*(it\|test)\('` in `*.test.ts` (381); `wc -l harness/packages/ezc-cli/evals/forecast-v1.jsonl` (20) |
| Database state | `docker ps -a --format '{{.Names}} {{.Status}}'` (`digires-postgres Exited (0)`); `lsof -iTCP:5432 -sTCP:LISTEN` (nothing) |
| Row counts, when the database is up (read-only) | `PGOPTIONS='-c default_transaction_read_only=on' psql -U digires -d digires -c "select count(*) from environments where metadata->'grid_canvas_state' is not null"` and `select count(*)` per table in D2-D6 (the column is `JSON`, `models/environment.py:27`) |
