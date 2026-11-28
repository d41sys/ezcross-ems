# EneCross Development Plan

## 1. Overview

- **Project**: EneCross — DigiRES WP4 IoE Simulation Platform (CETP-2023-00493)
- **Identity**: EngD-DEES technical deliverable, multi-energy flexibility simulation tool
- **Stack**: Next.js 14 + FastAPI + PostgreSQL 16 + Redis 7 + Celery (monorepo)
- **Methodology**: Scrum (2-week sprints) with Claude Code agents as development team
- **Timeline**: May 2025 — May 2027 (24-month EngD)
- **Current**: March 2026 (M10), Sprint S01
- **Inspiration**: nPro.energy (district planning, demand profiles, scenario comparison)

### What's Built (v1)

EneCross v1 is a functional FaaS planning platform with authentication, project/building/asset management, interactive maps, demand profile generation (8,760h via Celery), flexibility calculation, market catalog with eligibility, scenario comparison, revenue projections, cost analysis (CAPEX/OPEX, PDF reports, CSV export), sensitivity analysis, risk matrix, audit logging, and production hardening. The platform includes a dark-mode design system, collapsible sidebar, CRUD modals, and a settings page.

| Block | Phases | What It Delivered |
|-------|--------|-------------------|
| Core Platform | 0–5 | Auth, projects, buildings, map, assets, flexibility, markets, scenarios, revenue, demo sites, landing page |
| UI/UX Modernization | 6 | Dark mode, design system, sidebar redesign, CRUD modals, settings |
| Energy Analytics | 7 | Celery task queue, 8,760-hour demand profiles, advanced charts |
| Planning Tools | 8 | CAPEX/OPEX analysis, equipment sizing, PDF reports, CSV export |
| Advanced Analytics | 9 | Sensitivity analysis, risk matrix, audit log |
| Production Hardening | 10 | Security headers, rate limiting, DB indexes, image optimization |
| Improvement 1–4 | QW/Claude/Test/Prod | Build fixes, Claude config, 116 frontend tests, structured logging, rate limiting, env validation |

**Test suite:** 205 backend (pytest) + 116 frontend (Vitest) + 11 E2E (Playwright). TypeScript strict. 0 build errors.

### Tech Stack

| Layer | Choice | Notes |
|-------|--------|-------|
| Frontend | Next.js 14 + TypeScript + TailwindCSS | App Router, Server Components default |
| Charts | ECharts | Time-series, heatmaps, Pareto charts |
| Map | Leaflet.js + OpenStreetMap | Open-source, no API key |
| Backend | Python FastAPI | Async, ML-compatible |
| Task queue | Celery + Redis | 8,760h profile generation |
| Optimizer | Pyomo + HiGHS | Open-source MILP (Phase C) |
| Forecasting | pvlib + LightGBM | Physics + ML hybrid (Phase B) |
| Database | PostgreSQL 16 (+ TimescaleDB optional) | Async via SQLAlchemy 2.0 + asyncpg |
| ML tracking | MLflow (local) | Experiment tracking (Phase B) |
| Auth | NextAuth v5 → FastAPI JWT | Stateless, cross-service |
| Deploy | Docker Compose → Kubernetes (M20+) | Start simple, scale for IoE |
| CI/CD | GitHub Actions | Lint + test + build + deploy |

---

## 2. Stakeholders & Benefits

### 2.1 Primary Stakeholders

| Stakeholder | Role | Key Interest | Engagement | Direct Benefits | How Measured |
|---|---|---|---|---|---|
| **EngD Candidate** | Developer, Scrum Master, Product Owner | Thesis defense, working platform, research contribution | Daily | Defended thesis, publication, career portfolio, full-stack mastery, EU network | Thesis approved, 1+ publication submitted, 5 demo sites validated, all deliverables on time |
| **TU/e Supervisors** | Academic supervisors | Scientific rigor, thesis quality, timely progress | Bi-weekly progress + monthly formal | Thesis in portfolio, publication record, demonstrated industry-academia collaboration model | Thesis defense outcome, publication acceptance, student completion timeline |
| **Innova Energy** | Industry partner / supervisor | Practical flexibility tool, data integration, commercial potential | Weekly operational + monthly steering | Operational PV forecasting, optimization for 61kWp PV + 10 EV chargers + 60kW/100kWh BESS, cost analysis for investment decisions, demo-ready platform | PV forecast MAPE <15%, cost savings vs baseline, tool deployed for operations |
| **DigiRES Consortium (WP4)** | EU project consortium | Support validation | Monthly WP4 meetings + milestone deadlines | D4.1/D4.2/D4.3 on schedule, validated simulation, NGSI-LD data model for interoperability | 5 deliverables on time, simulation MAPE <15% PV / <20% demand, 5 demo sites modeled |

### 2.2 Secondary Stakeholders

| Stakeholder | Role | Key Interest | Direct Benefits | Indirect Benefits |
|---|---|---|---|---|
| **Demo Site Operators** (Innova Eindhoven, Befo Sweden) | End users / data providers | Accurate site models, actionable optimization | Digital twin of energy assets, KPI dashboard, PDF reports, dispatch recommendations | Better understanding of asset potential, investment sizing data |
| **NL Energy Communities** (3 households) | Residential end users | Energy insights, cost savings | Self-sufficiency projections, scenario comparison ("should I add a battery?") | Empowerment through energy data transparency |
| **WP4 Technical Partners** | Co-developers on other WP4 tasks | API interoperability, NGSI-LD compliance | API specs, NGSI-LD data model, integration test results | Cross-WP learning from energy hub visualization approach |
| **TU/e EngD Program Office** | Academic administration | Timely milestone completion, graduation | Progress reports, thesis submission on schedule | — |

### 2.3 Tertiary Stakeholders

| Stakeholder | Benefits |
|---|---|
| **DigiPES Lab** | Open-source multi-energy flexibility tool, published algorithms, reproducible methods |
| **EU Reviewers** | Evidence of WP4 progress, TRL advancement, demo validation results |
| **Future EngD/PhD Students** | Documented codebase to build upon|

### 2.4 Benefit Summary

```
Stakeholder               Value Chain
─────────────────────────────────────────────────────────────────
EngD Candidate       ──→  Thesis + Publication + Career Portfolio
TU/e Supervisors     ──→  Research Output + Collaboration Model
Innova Energy        ──→  Operational Tool + Investment Decisions
DigiRES Consortium   ──→  D4.1/D4.2/D4.3 + Validated Simulation
Demo Site Operators  ──→  Digital Twin + Actionable KPIs
Energy Communities   ──→  Transparency + Cost Savings Insights
Open-Source Users    ──→  Reusable Platform + Reference Architecture
```

---

## 3. Scrum Workflow

### 3.1 Workflow Circle

```
         ┌──────────────────────────┐
         │     PRODUCT BACKLOG      │
         │  (Phase tasks, DigiRES   │
         │   deliverables, bugs)    │
         └────────────┬─────────────┘
                      │
         Backlog Refinement (ongoing)
                      │
         ┌────────────▼─────────────┐
         │     SPRINT PLANNING      │
         │   (Day 1, ~2 hours)      │
         │   Select items, set goal │
         │   Assign agent roles     │
         └────────────┬─────────────┘
                      │
         ┌────────────▼─────────────┐
         │     SPRINT BACKLOG       │
         │   8–12 agent sessions    │
         │   15–20 story points     │
         └────────────┬─────────────┘
                      │
         ┌────────────▼─────────────┐
         │    SPRINT (2 weeks)      │
         │                          │
         │  Daily standup (5 min)   │
         │  ┌────────────────────┐  │
         │  │ Claude Code Agents │  │
         │  │  - architect       │  │
         │  │  - backend-dev     │  │
         │  │  - frontend-dev    │  │
         │  │  - tester          │  │
         │  │  - reviewer        │  │
         │  └────────────────────┘  │
         │                          │
         │  Human: Scrum Master +   │
         │  Product Owner + verify  │
         │  DoD per task            │
         └────────────┬─────────────┘
                      │
         ┌────────────▼─────────────┐
         │     SPRINT REVIEW        │
         │   (Day 10, ~1 hour)      │
         │   Run test suite, demo   │
         │   Update progress.md     │
         └────────────┬─────────────┘
                      │
         ┌────────────▼─────────────┐
         │  SPRINT RETROSPECTIVE    │
         │   (Day 10, ~30 min)      │
         │   Process improvement    │
         │   Update learnings.md    │
         └────────────┬─────────────┘
                      │
              ────────┘
            (cycle back to
         Backlog Refinement)
```

### 3.2 Sprint Structure

- **Duration**: 2 weeks (10 working days)
- **Numbering**: S01 through S30 (March 2026 — May 2027)
- **Day 1–2**: Sprint Planning + start development
- **Day 3–8**: Core development (Claude Code agent sessions)
- **Day 9**: Integration testing + documentation
- **Day 10**: Sprint Review + Retrospective + next sprint prep

### 3.3 Agent Role Mapping

The development team consists of Claude Code specialized agents directed by the human developer:

| Agent Role | Scrum Role | Responsibilities |
|---|---|---|
| `architect` | Tech lead | Design decisions, API design, schema design, deliverable docs (D4.1–D4.3) |
| `backend-dev` | Backend developer | FastAPI endpoints, services, calculations, models, migrations, Celery tasks |
| `frontend-dev` | Frontend developer | Next.js pages, React components, charts, maps, UI interactions |
| `tester` | QA engineer | Unit tests, integration tests, E2E tests, edge case coverage |
| `reviewer` | Code reviewer | Review agent outputs, check patterns, verify DoD compliance |
| **Human** | Scrum Master + PO | Sprint planning, task selection, final verification, stakeholder communication |

### 3.4 Ceremonies (Adapted for Solo Dev)

**Sprint Planning** (Day 1, ~2 hours)
1. Review `memory/progress.md` and phase plan — identify tasks for this sprint
2. Write Sprint Goal (one sentence describing the valuable increment)
3. Break tasks into Claude Code agent sessions (1 session = 1 agent role, 1 feature area, verifiable output)
4. Estimate in story points: 1 (small) / 2 (medium) / 3 (large) / 5 (epic)
5. Record sprint backlog with agent assignments and acceptance criteria

**Daily Standup** (5 min, start of each dev session)
- Review sprint backlog, mark completed tasks
- Identify 1–2 tasks for this session
- Check for blockers (external data, partner APIs, etc.)

**Sprint Review** (Day 10, ~1 hour)
1. Run full test suite: `pytest`, `pnpm typecheck`, `pnpm build`, `pnpm test`
2. Demo new features in the browser (manual smoke test)
3. Update `memory/progress.md` with completed items
4. Record screenshots/demo video for stakeholder meetings
5. Verify DigiRES milestone artifacts if applicable

**Sprint Retrospective** (Day 10, ~30 min)
1. What went well? What could improve?
2. Agent workflow evaluation: which sessions were most productive?
3. Were task breakdowns the right size?
4. Update `memory/learnings.md` and `memory/decisions.md`

### 3.5 Definition of Done

A task is DONE when ALL are satisfied:

- [ ] Type hints (Python) / strict TypeScript — no new `any`
- [ ] New tests written and passing (pytest / Vitest)
- [ ] No regressions — existing tests still pass
- [ ] `pnpm typecheck && pnpm build` pass
- [ ] `ruff check . && ruff format .` clean
- [ ] Feature works E2E in browser (manual smoke test)
- [ ] `memory/progress.md` updated
- [ ] Committed with `type(scope): message` format

### 3.6 Velocity Tracking

- **Story points**: 1 (config/doc) / 2 (single endpoint+tests) / 3 (full feature slice) / 5 (new module)
- **Target velocity**: 15–20 points per sprint (~8–12 agent sessions)
- **Calibrate**: After S01–S02, use rolling average to predict capacity
- **Track**: Planned vs. actual points per sprint

---

## 4. Sprint Map (S01–S30)

### 4.1 Sprint Calendar

| Sprint | Dates | Phase | Sprint Goal | Milestone | Buffer |
|---|---|---|---|---|---|
| S01 | Mar 16–29 | Stab S.1–S.2 | Performance + CI/CD | — | — |
| S02 | Mar 30 – Apr 12 | Stab S.2–S.3 | Deployment + Security | — | — |
| S03 | Apr 13–26 | Stab S.3–S.4 + A | Security + UI start | — | 20% |
| S04 | Apr 27 – May 10 | A | EH canvas + one-line diagram | — | — |
| S05 | May 11–24 | A complete | **D4.1 delivery** | **M12: D4.1** | — |
| S06 | May 25 – Jun 7 | B | PV forecasting service | — | — |
| S07 | Jun 8–21 | B | Demand forecasting + dashboard | — | 20% |
| S08 | Jun 22 – Jul 5 | B + C start | Forecast complete + algo registry | — | — |
| S09 | Jul 6–19 | C | Rule-based + MILP optimizers | — | — |
| S10 | Jul 20 – Aug 2 | C | MPC + Algorithm Lab UI | — | — |
| S11 | Aug 3–16 | C + D start | Selective control + KPI start | — | 20% |
| S12 | Aug 17–30 | D | Full KPI suite | — | — |
| S13 | Sep 1–14 | D | Scenarios + Excel export | — | — |
| S14 | Sep 15–28 | D complete | Integration hardening | — | 30% |
| S15 | Sep 29 – Oct 12 | E | Map logic + diagram upgrade | — | — |
| S16 | Oct 13–26 | E | Choropleth + demo site configs | — | — |
| S17 | Oct 27 – Nov 9 | E + D4.2 | NGSI-LD + D4.2 draft | — | — |
| S18 | Nov 10–23 | E complete | **D4.2 + Mst 3.2** | **M18: D4.2 + Mst 3.2** | 20% |
| S19 | Nov 24 – Dec 7 | F | IoE adapter + Innova validation | — | — |
| S20 | Dec 8–21 | F | Befo validation + API docs | — | — |
| S21 | Dec 22 – Jan 4 | F (holiday) | Deployment config | — | 50% |
| S22 | Jan 5–18 | F + G | **Mst 4 IoE integration** | **M20: Mst 4** | — |
| S23 | Jan 19 – Feb 1 | G | Live pipeline + multi-household | — | — |
| S24 | Feb 2–15 | G | D4.3 draft + user docs | — | 20% |
| S25 | Feb 16 – Mar 1 | G | Open-source prep + validation | — | — |
| S26 | Mar 2–15 | G complete | D4.3 finalize + Phase H eval | — | 30% |
| S27 | Mar 16–29 | H or Thesis | Agent prototype or thesis chapters | — | — |
| S28 | Mar 30 – Apr 12 | H or Thesis | Agent UI or thesis validation | — | — |
| S29 | Apr 13–26 | Final | D4.3 prep + thesis polish | — | 30% |
| S30 | Apr 27 – May 10 | Delivery | **D4.3 + thesis submitted** | **M24: D4.3** | — |

**Buffer strategy**: 7 of 30 sprints have buffer (23% total capacity reserved). S21 at 50% for holidays.

### 4.2 DigiRES Milestone Map

| DigiRES Milestone | Deliverable | Calendar Date | Sprint | Phase |
|---|---|---|---|---|
| M12 | D4.1 Architecture design | May 2026 | S05 | A |
| M18 | D4.2 Interoperability framework | November 2026 | S18 | E |
| M18 | Mst 3.2 Simulation validation | November 2026 | S18 | E + F |
| M20 | Mst 4 IoE platform integration | January 2027 | S22 | F |
| M24 | D4.3 Service integration | May 2027 | S30 | G |
| M19–M30 | NL demo validation | Dec 2026 – Nov 2027 | S19–S30 | F + G |

### 4.3 Critical Path

```
Stabilization (S01–S03)
    └──→ Phase A: Foundation & UI (S03–S05) ──→ [M12: D4.1]
              └──→ Phase B: Forecasting (S06–S08)
                        └──→ Phase C: Optimization (S08–S11)
                                  └──→ Phase D: KPIs (S11–S14)
                                            └──→ Phase E: Grid & Map (S15–S18) ──→ [M18: D4.2]
                                                      └──→ Phase F: IoE Integration (S18–S22) ──→ [M20: Mst 4]
                                                                └──→ Phase G: Service & Demos (S22–S26)
                                                                          └──→ Phase H or Thesis (S27–S30) ──→ [M24: D4.3]
```

---

## 5. Phase Details

### Stabilization (Weeks 1–4, March–April 2026)

Complete remaining improvement phases before building new features.

#### S.1 Performance (S01)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| S.1.1 | Redis caching decorator for calculation endpoints (flexibility, demand, revenue) | backend-dev | Cache hit returns < 50ms |
| S.1.2 | Frontend bundle optimization (`optimizePackageImports`, dynamic imports for ECharts/Leaflet) | frontend-dev | Bundle size < 300kB first load |
| S.1.3 | API pagination on all list endpoints (projects, buildings, assets, markets) | backend-dev | `GET /projects?page=1&size=20` works |
| S.1.4 | Database query optimization (EXPLAIN ANALYZE on slow queries, add missing indexes) | backend-dev | p95 API response < 200ms |

**Exit**: Lighthouse performance >= 90. API p95 < 200ms. Bundle first-load < 300kB.

#### S.2 DevOps & Deployment (S01–S02)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| S.2.1 | Multi-stage production Dockerfiles (frontend + backend) | backend-dev | `docker build` succeeds, image < 500MB |
| S.2.2 | `docker-compose.prod.yml` with health checks, restart policies, volume mounts | backend-dev | `docker compose -f docker-compose.prod.yml up` works |
| S.2.3 | CI/CD pipeline: lint + test + coverage threshold (80%) + Docker build | backend-dev | GitHub Actions green on PR |
| S.2.4 | Pre-commit hooks (ruff, black, eslint, prettier, type-check) | backend-dev | Hooks run on `git commit` |

**Exit**: Production Docker stack runs end-to-end. CI pipeline passes. Pre-commit hooks active.

#### S.3 Security Hardening (S02–S03)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| S.3.1 | Content-Security-Policy header (strict, report-only first) | backend-dev | CSP header present in responses |
| S.3.2 | Pydantic max-length and regex constraints on all input models | backend-dev | Oversized inputs rejected with 422 |
| S.3.3 | JWT algorithm pinning (HS256 only) + token rotation review | backend-dev | RS256/none tokens rejected |
| S.3.4 | Dependency scanning: `pip-audit` + `pnpm audit` in CI | backend-dev | 0 high/critical vulnerabilities |

**Exit**: Security headers score A. No high/critical dependency vulnerabilities.

#### S.4 UI/UX Polish (S03)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| S.4.1 | Mobile responsive audit (375px, 768px, 1280px) — fix layout breaks | frontend-dev | All pages usable at 375px |
| S.4.2 | Granular error boundaries per route segment | frontend-dev | Component crash does not kill page |
| S.4.3 | WCAG 2.1 AA accessibility audit (axe-core, keyboard nav, contrast) | frontend-dev | 0 critical a11y violations |
| S.4.4 | Skeleton/loading state verification on all data-fetching pages | frontend-dev | No layout shift on load |

**Exit**: Responsive at all breakpoints. 0 critical a11y violations. Error boundaries catch component failures.

---

### Phase A — Foundation & UI Redesign (S03–S05, April–May 2026)

**Goal**: Restructure the UI for a multi-algorithm, forecast-driven platform. Establish the energy hub visualization. Produce D4.1.

| # | Task | Agent | Sprint | Verify |
|---|------|-------|--------|--------|
| A.1 | Card-based project grid with status badges, site name, energy hub type, last run, top KPI | frontend-dev | S03–S04 | Project list renders as cards |
| A.2 | Sidebar navigation update: Projects, Algorithm Lab, Forecasting, KPIs, Settings | frontend-dev | S04 | All nav items route correctly |
| A.3 | Design system documentation (`docs/design-guideline.md`) | architect | S03 | Design doc exists |
| A.4 | Fixed-layout Energy Hub canvas: grid cells for Generation, Storage, Conversion, Load, Grid | frontend-dev | S04 | EH canvas renders with mock data |
| A.5 | EH cell configuration: users toggle which assets exist, unused cells grayed out | frontend-dev | S04 | Asset toggle persists |
| A.6 | One-line diagram: Grid → Meter → Bus → Assets → Load with value overlays | frontend-dev | S05 | Diagram renders for demo project |
| A.7 | **D4.1 architecture design document** | architect | S05 | Document ready for DigiRES |
| A.8 | Tests: EH canvas rendering, card grid, one-line diagram | tester | S05 | All new components covered |

**Exit**: Card-based project view live. Energy Hub canvas functional. One-line diagram renders. D4.1 drafted.

---

### Phase B — Forecasting Layer (S06–S08, May–June 2026)

**Goal**: Replace historical profiles with ML-based forecasts. Integrate Innova forecasting pipeline.

| # | Task | Agent | Sprint | Verify |
|---|------|-------|--------|--------|
| B.1 | PV forecasting service: pvlib physics + Open-Meteo weather API | backend-dev | S06 | 168h hourly PV generation (kWh) |
| B.2 | PV intraday correction: LightGBM with P10/P50/P90 uncertainty bands | backend-dev | S06 | Uncertainty bands in output |
| B.3 | Demand forecasting: 24h rolling LightGBM with calendar features | backend-dev | S07 | 24h demand forecast hourly curve |
| B.4 | Degree-day fallback: TABULA building archetype when no smart meter data | backend-dev | S07 | Fallback activates without meter data |
| B.5 | Forecast API: `GET /projects/{id}/forecast/pv`, `/forecast/demand` | backend-dev | S06–S07 | JSON with timestamps + values + uncertainty |
| B.6 | Forecast dashboard: forecast vs actual, MAPE/RMSE per asset per week | frontend-dev | S07 | Dashboard renders with data |
| B.7 | Forecast ribbon chart on Energy Hub (P10/P50/P90 band) | frontend-dev | S08 | Ribbon renders on EH canvas |
| B.8 | MLflow integration for experiment tracking | backend-dev | S08 | MLflow UI accessible |
| B.9 | Auto-retrain trigger when MAPE > 10% | backend-dev | S08 | Celery task triggers retraining |
| B.10 | Tests: PV accuracy, demand shape, fallback, API contracts | tester | S08 | >= 80% coverage on forecast services |

**Exit**: PV + demand forecasts operational. Forecast dashboard live. MAPE tracking active.

---

### Phase C — Multi-Algorithm Optimization (S08–S11, June–August 2026)

**Goal**: Algorithm registry with 3 optimization algorithms. Stub selective control strategy (PhD research hook).

| # | Task | Agent | Sprint | Verify |
|---|------|-------|--------|--------|
| C.1 | Algorithm registry: standard interface, plugin discovery | backend-dev | S08 | Registry loads algorithms dynamically |
| C.2 | Problem definition schema: `ProblemInputs` and `Solution` | architect | S08 | Schema documented and typed |
| C.3 | Algorithm 1 — Rule-based baseline: threshold logic, PV self-consumption priority | backend-dev | S09 | Valid dispatch for test case |
| C.4 | Algorithm 2 — MILP day-ahead: Pyomo + HiGHS, 24h energy balance, min cost | backend-dev | S09 | Solves in < 30s, gap < 1% |
| C.5 | Algorithm 3 — MPC rolling horizon: 24h look-ahead, re-solve every 4h | backend-dev | S10 | Rolling solve produces dispatch |
| C.6 | Algorithm comparison API: run all, return ranked results | backend-dev | S10 | Comparison endpoint works |
| C.7 | Algorithm Lab page: select, configure, run, compare side-by-side | frontend-dev | S10 | 3 algorithms compared in table |
| C.8 | Selective control stub: meta-controller based on forecast uncertainty + grid signal | backend-dev | S11 | Returns recommendation with reasoning |
| C.9 | Custom function support: formula editor, JSON-stored constraints | backend-dev + frontend-dev | S11 | User constraint in MILP formulation |
| C.10 | Tests: energy balance, optimality (MILP <= rule-based), MPC convergence, registry | tester | S09–S11 | Energy conservation check passes |

**Exit**: 3 algorithms operational. Algorithm Lab live. Selective control stub returns recommendations.

---

### Phase D — KPI Framework & Scenario Comparison (S11–S14, August–October 2026)

**Goal**: Standardized KPI suite. Scenario comparison with delta analysis and export.

| # | Task | Agent | Sprint | Verify |
|---|------|-------|--------|--------|
| D.1 | Energy KPIs: self-sufficiency, self-consumption, grid import/export, peak demand, battery cycles | backend-dev | S11–S12 | All energy KPIs correct for test project |
| D.2 | Economic KPIs: total cost, savings, payback, NPV (10-year), LCOE/LCOH | backend-dev | S12 | Match manual calculation |
| D.3 | Environmental KPIs: CO2 emissions (grid emission factor), renewable share | backend-dev | S12 | Correct NL emission factor |
| D.4 | Operational KPIs: solve time, forecast error (MAPE), end-of-day SoC | backend-dev | S12 | Populated after optimization run |
| D.5 | KPI dashboard: 6 headline KPIs, weekly/monthly sparklines, color-coded vs baseline | frontend-dev | S12 | Dashboard with real KPI data |
| D.6 | Scenario engine upgrade: same EH config, different assumptions (tariff, weather, battery, algo) | backend-dev | S13 | Multiple scenarios per project |
| D.7 | Scenario comparison table: side-by-side with delta, color-coded | frontend-dev | S13 | 3 scenarios compared |
| D.8 | Excel export (one click) | frontend-dev + backend-dev | S13 | `.xlsx` downloads with correct data |
| D.9 | Tests: KPI correctness, scenario isolation, export validation | tester | S13–S14 | All 15+ metrics covered |

**Exit**: Full KPI suite per scenario. Comparison table with deltas. Excel export functional.

---

### Phase E — Grid Network & Map Layer (S15–S18, October–November 2026)

**Goal**: Conditional map layer, one-line diagram upgrade, demo site integration. Produce D4.2.

| # | Task | Agent | Sprint | Verify |
|---|------|-------|--------|--------|
| E.1 | Conditional map: Single Building → no map, EH → optional, District → required | backend-dev + frontend-dev | S15 | Visibility matches project type |
| E.2 | One-line diagram upgrade: live power flow values + direction arrows | frontend-dev | S15 | Values from latest optimization |
| E.3 | Leaflet district map: building polygons, pipe polylines, zoom to site | frontend-dev | S15–S16 | Map renders for district project |
| E.4 | Choropleth overlay: color by demand, self-sufficiency, or CO2 | frontend-dev | S16 | Overlay toggle works |
| E.5 | Demo site configs: Innova (61kWp, 10 EV, 60kW/100kWh BESS), Befo (168kWp, 50kW/100kWh), 3 households | backend-dev | S16 | Seed matches real specs |
| E.6 | NGSI-LD data model alignment: Building, Asset, Measurement per ETSI | architect | S17 | API returns NGSI-LD compatible structure |
| E.7 | **D4.2 Interoperability Framework** document | architect | S17–S18 | Ready for DigiRES |
| E.8 | Tests: map rendering, diagram binding, choropleth, demo site seed | tester | S16–S18 | All visual components tested |

**Exit**: One-line diagram with live values. District map with choropleth. D4.2 ready.

---

### Phase F — IoE Integration & Validation (S18–S22, November 2026–January 2027)

**Goal**: Integrate into DigiRES IoE platform. Validate simulation against demo site data.

| # | Task | Agent | Sprint | Verify |
|---|------|-------|--------|--------|
| F.1 | IoE platform API adapter (mock first, switch to real when available) | backend-dev | S19 | Send/receive data from IoE API |
| F.2 | Standardized communication protocol per WP4.4 | backend-dev | S19 | Protocol documented and tested |
| F.3 | Validation: Innova site model vs measured data | backend-dev | S18–S19 | PV MAPE < 15%, demand within 20% |
| F.4 | Validation: Befo site model with real PV data | backend-dev | S19–S20 | Results documented |
| F.5 | Validation report: methodology, results, error analysis | architect | S20 | Ready for Mst 3.2 |
| F.6 | API documentation (OpenAPI/Swagger) for external endpoints | backend-dev | S20 | `/docs` accessible |
| F.7 | Kubernetes/Docker Compose production deployment config | backend-dev | S21 | Runs on target infrastructure |
| F.8 | Integration tests against IoE mock API | tester | S20–S22 | Tests pass |

**Exit**: IoE integrated. Simulation validated at 2 sites. Deployment ready.

---

### Phase G — Service Integration & Demo Validation (S22–S26, January–April 2027)

**Goal**: Full service integration (D4.3). Real-world validation at NL demo sites.

| # | Task | Agent | Sprint | Verify |
|---|------|-------|--------|--------|
| G.1 | Full service integration: EneCross registered in IoE platform | backend-dev | S22 | Services discoverable and callable |
| G.2 | Live data pipeline: smart meter → forecast → optimize → dispatch | backend-dev | S22–S23 | Pipeline end-to-end |
| G.3 | Multi-household: 3 residential sites with individual configs | backend-dev | S23 | 3 household projects simulated |
| G.4 | **D4.3 Service Integration** deliverable | architect | S24–S26 | Ready for DigiRES |
| G.5 | User documentation: install guide, user manual, API reference | architect | S24–S25 | Docs site live |
| G.6 | Demo validation: optimization for all 5 NL sites | backend-dev | S23–S25 | Results for all 5 documented |
| G.7 | Open-source prep: LICENSE, CONTRIBUTING.md, README, dependency audit | backend-dev | S25 | Repository public-ready |

**Exit**: D4.3 delivered. All 5 demo sites modeled. Documentation complete. Open-source ready.

---

### Phase H — Agentic AI Integration (S27+, April 2027+, if time permits)

**Goal**: AI agent capabilities for automated design support. Thesis extension and publication opportunity.

| # | Task | Agent | Sprint | Verify |
|---|------|-------|--------|--------|
| H.1 | Planning Agent: propose optimal configuration given project description | backend-dev | S27 | Returns config with reasoning |
| H.2 | Anomaly Explanation Agent: identify root cause when KPI degrades | backend-dev | S28 | Identifies injected anomaly |
| H.3 | Scenario Generator Agent: user specifies target, agent generates candidates | backend-dev | S28 | Returns ranked scenarios |
| H.4 | Agent orchestration: LLM tool-use over EneCross API | backend-dev | S27 | Agent calls APIs autonomously |
| H.5 | Agent UI: chat-like interface for natural language interaction | frontend-dev | S28 | User can request analysis in NL |

**Exit**: At least one agent functional end-to-end. Research paper drafted.

**Note**: Phase H is contingent on core platform stability and thesis timeline. Scope refined at S26.

---

## 6. Success Metrics & Risk Register

### 6.1 Platform Quality

| Metric | Target | Current |
|--------|--------|---------|
| TypeScript strict | 0 `any` types | Met |
| Python type hints | 100% on public functions | Met |
| Backend test coverage | >= 80% | 205 tests |
| Frontend test coverage | >= 70% | 116 tests |
| E2E tests | >= 15 flows | 11 |
| Build warnings | 0 | Met |
| Lighthouse performance | >= 90 | TBD |
| API response time | < 200ms (p95) | TBD |

### 6.2 Forecasting (Phase B)

| Metric | Target |
|--------|--------|
| PV forecast MAPE (day-ahead) | < 15% |
| Demand forecast MAPE (24h) | < 12% |
| Forecast refresh latency | < 30s |
| Auto-retrain trigger | Fires when MAPE > 10% |

### 6.3 Optimization (Phase C)

| Metric | Target |
|--------|--------|
| MILP solve time (24h, single building) | < 30s |
| MPC re-solve time (4h horizon) | < 10s |
| Energy balance violation | 0 (hard constraint) |
| MILP cost <= rule-based cost | Always |
| Algorithms registered | >= 3 |

### 6.4 KPI Framework (Phase D)

| Metric | Target |
|--------|--------|
| KPI metrics computed | >= 15 |
| Scenarios side-by-side | >= 3 |
| Excel export | Functional, correct data |

### 6.5 Research Output

| Metric | Target |
|--------|--------|
| Selective control strategy | Documented approach + initial results |
| EngD thesis chapters | Architecture + implementation + validation |
| Open-source repository | Public, documented, CI/CD active |

### 6.6 Risk Register

| Risk | Impact | Prob. | Mitigation |
|------|--------|-------|------------|
| M12 deadline tight (2 months) | High | Medium | D4.1 is architecture doc — prioritize documentation alongside Phase A |
| Forecast accuracy without real data | High | High | Synthetic validation first; integrate Innova data as available |
| MILP solver performance at scale | Medium | Medium | Start single-building 24h; use representative days for larger problems |
| IoE platform API not ready from partners | High | Medium | Build mock API adapter; switch to real endpoints when available |
| Solo developer scope overload | High | High | Strict phase ordering; skip polish; leverage Claude Code agents |
| Innova data pipeline delays | Medium | Medium | Degree-day fallback ensures forecasting works without real data |
| Open-source compliance | Medium | Low | Clean dependencies early; avoid proprietary solver lock-in (HiGHS is open-source) |

---

## Timeline Summary

| Phase | Sprints | Calendar | DigiRES Month | Focus |
|-------|---------|----------|---------------|-------|
| Stabilization | S01–S03 | Mar–Apr 2026 | M10–M11 | Performance, DevOps, security, a11y |
| A — Foundation & UI | S03–S05 | Apr–May 2026 | M11–M12 | Project cards, EH canvas, one-line diagram, D4.1 |
| B — Forecasting | S06–S08 | May–Jun 2026 | M12–M13 | PV + demand forecasting, MLflow, forecast dashboard |
| C — Multi-Algorithm | S08–S11 | Jun–Aug 2026 | M13–M15 | Algorithm registry, MILP, MPC, selective control stub |
| D — KPI & Scenarios | S11–S14 | Aug–Oct 2026 | M15–M17 | KPI suite, scenario comparison, Excel export |
| E — Grid & Map | S15–S18 | Oct–Nov 2026 | M17–M18 | One-line diagram, district map, demo sites, D4.2 |
| F — IoE Integration | S18–S22 | Nov 2026–Jan 2027 | M18–M20 | IoE adapter, simulation validation, deployment |
| G — Service & Demos | S22–S26 | Jan–Apr 2027 | M20–M23 | D4.3, live data pipeline, open-source prep |
| H — Agentic AI | S27+ | Apr 2027+ | M23+ | Planning/anomaly/scenario agents (future work) |

Phases overlap intentionally: forecasting (B) feeds the optimizer (C); KPIs (D) validate both.
