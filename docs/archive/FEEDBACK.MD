# EneCross Development Plan

## Overview
- **Project**: EneCross -- DigiRES WP4 IoE Simulation Platform (CETP-2023-00493)
- **Identity**: EngD-DEES technical deliverable, multi-energy flexibility simulation tool
- **Stack**: Next.js 14 + FastAPI + PostgreSQL + Redis + Celery (monorepo)
- **Methodology**: Claude Code agents, GitHub feature branches, CI/CD
- **Timeline**: May 2025 -- May 2027 (24-month EngD)
- **Current**: March 2026 (M10)
- **Inspiration**: nPro.energy (district planning, demand profiles, scenario comparison)

---

## What's Built

EneCross v1 is a functional FaaS planning platform with authentication, project/building/asset management, interactive maps, demand profile generation (8,760h via Celery), flexibility calculation, market catalog with eligibility, scenario comparison, revenue projections, cost analysis (CAPEX/OPEX, PDF reports, CSV export), sensitivity analysis, risk matrix, audit logging, and production hardening. The platform includes a dark-mode design system, collapsible sidebar, CRUD modals, and a settings page.

| Block | Phases | What It Delivered |
|-------|--------|-------------------|
| Core Platform | 0--5 | Auth, projects, buildings, map, assets, flexibility, markets, scenarios, revenue, demo sites, landing page |
| UI/UX Modernization | 6 | Dark mode, design system, sidebar redesign, CRUD modals, settings |
| Energy Analytics | 7 | Celery task queue, 8,760-hour demand profiles, advanced charts |
| Planning Tools | 8 | CAPEX/OPEX analysis, equipment sizing, PDF reports, CSV export |
| Advanced Analytics | 9 | Sensitivity analysis, risk matrix, audit log |
| Production Hardening | 10 | Security headers, rate limiting, DB indexes, image optimization |
| Improvement 1--4 | QW/Claude/Test/Prod | Build fixes, Claude config, 116 frontend tests, structured logging, rate limiting, env validation |

**Test suite:** 205 backend (pytest) + 116 frontend (Vitest) + 11 E2E (Playwright). TypeScript strict. 0 build errors.

---

## Stabilization (Weeks 1--4, March--April 2026)

Complete remaining improvement phases before building new features. These run in parallel with Phase A foundation work.

### S.1 Performance (Week 1--2)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| S.1.1 | Redis caching decorator for calculation endpoints (flexibility, demand, revenue) | backend-dev | Cache hit returns < 50ms |
| S.1.2 | Frontend bundle optimization (`optimizePackageImports`, dynamic imports for ECharts/Leaflet) | frontend-dev | Bundle size < 300kB first load |
| S.1.3 | API pagination on all list endpoints (projects, buildings, assets, markets) | backend-dev | `GET /projects?page=1&size=20` works |
| S.1.4 | Database query optimization (EXPLAIN ANALYZE on slow queries, add missing indexes) | backend-dev | p95 API response < 200ms |

**Exit**: Lighthouse performance >= 90. API p95 < 200ms. Bundle first-load < 300kB.

### S.2 DevOps & Deployment (Week 2--3)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| S.2.1 | Multi-stage production Dockerfiles (frontend + backend) | backend-dev | `docker build` succeeds, image < 500MB |
| S.2.2 | `docker-compose.prod.yml` with health checks, restart policies, volume mounts | backend-dev | `docker compose -f docker-compose.prod.yml up` works |
| S.2.3 | CI/CD pipeline: lint + test + coverage threshold (80%) + Docker build | backend-dev | GitHub Actions green on PR |
| S.2.4 | Pre-commit hooks (ruff, black, eslint, prettier, type-check) | backend-dev | Hooks run on `git commit` |

**Exit**: Production Docker stack runs end-to-end. CI pipeline passes. Pre-commit hooks active.

### S.3 Security Hardening (Week 3--4)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| S.3.1 | Content-Security-Policy header (strict, report-only first) | backend-dev | CSP header present in responses |
| S.3.2 | Pydantic max-length and regex constraints on all input models | backend-dev | Oversized inputs rejected with 422 |
| S.3.3 | JWT algorithm pinning (HS256 only) + token rotation review | backend-dev | RS256/none tokens rejected |
| S.3.4 | Dependency scanning: `pip-audit` + `pnpm audit` in CI | backend-dev | 0 high/critical vulnerabilities |

**Exit**: Security headers score A on securityheaders.com. No high/critical dependency vulnerabilities.

### S.4 UI/UX Polish (Week 3--4)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| S.4.1 | Mobile responsive audit (375px, 768px, 1280px) -- fix layout breaks | frontend-dev | All pages usable at 375px |
| S.4.2 | Granular error boundaries per route segment | frontend-dev | Component crash does not kill page |
| S.4.3 | WCAG 2.1 AA accessibility audit (axe-core, keyboard nav, contrast) | frontend-dev | 0 critical a11y violations |
| S.4.4 | Skeleton/loading state verification on all data-fetching pages | frontend-dev | No layout shift on load |

**Exit**: Responsive at all breakpoints. 0 critical a11y violations. Error boundaries catch component failures.

---

## Phase A -- Foundation & UI Redesign (Weeks 3--6, April--May 2026)

**Goal**: Restructure the UI for a multi-algorithm, forecast-driven platform. Establish the design system and energy hub visualization. Produce the D4.1 architecture design document.

**DigiRES alignment**: M12 (May 2026) -- Architecture design (D4.1)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| A.1 | Card-based project grid with status badges (Active, Archived, Draft), site name, energy hub type, last run timestamp, top KPI | frontend-dev | Project list renders as cards |
| A.2 | Sidebar navigation update: Projects, Algorithm Lab, Forecasting, KPIs, Settings | frontend-dev | All nav items route correctly |
| A.3 | Design system documentation (`docs/design-guideline.md`): ECharts for time-series, dark dashboard style, monospace for numbers, color tokens | architect | Design doc exists and is referenced |
| A.4 | Fixed-layout Energy Hub canvas: grid cells for Generation, Storage, Conversion, Load, Grid connection with color-coded status | frontend-dev | EH canvas renders with mock data |
| A.5 | EH cell configuration: users toggle which assets exist, unused cells grayed out | frontend-dev | Asset toggle persists |
| A.6 | One-line diagram component: Grid -> Meter -> Bus -> Assets -> Load with value overlays | frontend-dev | Diagram renders for a demo project |
| A.7 | D4.1 architecture design document: system architecture, API design, data models, interoperability approach, deployment architecture | architect | Document ready for DigiRES submission |
| A.8 | Tests: EH canvas rendering, card grid, one-line diagram | tester | All new components covered |

**Exit**: Card-based project view live. Energy Hub canvas functional. One-line diagram renders. D4.1 document drafted.

---

## Phase B -- Forecasting Layer (Weeks 5--10, May--June 2026)

**Goal**: Replace historical profiles with ML-based forecasts. Integrate Innova internship forecasting pipeline into EneCross. Planning with forecasts is fundamentally more useful than replaying history.

**Innova synergy**: Forecasting algorithm research (done), pipeline workflow (done), Innova data ingestion (in progress) feed directly into this phase.

| # | Task | Agent | Verify |
|---|------|-------|--------|
| B.1 | PV forecasting service: pvlib physics model (tilt, azimuth, location) + Open-Meteo weather API integration | backend-dev | Forecast returns 168h hourly PV generation (kWh) |
| B.2 | PV intraday correction: LightGBM trained on historical residuals with P10/P50/P90 uncertainty bands | backend-dev | Uncertainty bands present in output |
| B.3 | Demand forecasting service: 24h rolling LightGBM with calendar features (hour, day-of-week, holiday, temperature) | backend-dev | 24h demand forecast returns hourly curve |
| B.4 | Degree-day fallback: when no smart meter data available, use TABULA building archetype | backend-dev | Fallback activates when no meter data |
| B.5 | Forecast API endpoints: `GET /projects/{id}/forecast/pv`, `GET /projects/{id}/forecast/demand` | backend-dev | Endpoints return JSON with timestamps + values + uncertainty |
| B.6 | Forecast dashboard page: forecast vs actual chart, MAPE/RMSE per asset per week | frontend-dev | Dashboard renders with mock + real data |
| B.7 | Forecast ribbon chart on Energy Hub display (P10/P50/P90 band) | frontend-dev | Ribbon renders on EH canvas |
| B.8 | MLflow integration for experiment tracking (local instance) | backend-dev | MLflow UI accessible, experiments logged |
| B.9 | Auto-retrain trigger when MAPE > 10% threshold | backend-dev | Celery task triggers retraining |
| B.10 | Tests: PV forecast accuracy on synthetic data, demand forecast shape, fallback activation, API contracts | tester | >= 80% coverage on forecast services |

**Exit**: PV + demand forecasts operational. Forecast dashboard live. MAPE tracking active. MLflow logging experiments.

---

## Phase C -- Multi-Algorithm Optimization Engine (Weeks 8--14, June--August 2026)

**Goal**: Build the algorithm registry and implement three optimization algorithms. Stub the selective control strategy (PhD research hook). This phase is the technical core of the EngD thesis.

**Research angle**: The selective control strategy -- a meta-controller that picks the best algorithm based on system state -- becomes the primary research contribution.

| # | Task | Agent | Verify |
|---|------|-------|--------|
| C.1 | Algorithm registry: standard interface (`name`, `solve(inputs) -> Solution`, `metadata()`) with plugin discovery | backend-dev | Registry loads algorithms dynamically |
| C.2 | Problem definition schema: `ProblemInputs` (demand forecast, PV forecast, asset specs, tariffs, constraints) and `Solution` (dispatch schedule, KPIs, metadata) | architect | Schema documented and typed |
| C.3 | Algorithm 1 -- Rule-based baseline: threshold logic for battery charge/discharge, PV self-consumption priority | backend-dev | Returns valid dispatch for test case |
| C.4 | Algorithm 2 -- MILP day-ahead: Pyomo + HiGHS, hourly energy balance (24h), min total cost objective, battery SoC constraints | backend-dev | Solves test case in < 30s, optimality gap < 1% |
| C.5 | Algorithm 3 -- MPC rolling horizon: 24h look-ahead, 1h resolution, re-solve every 4h with updated forecasts | backend-dev | Rolling solve produces updated dispatch |
| C.6 | Algorithm comparison API: run all algorithms on same inputs, return ranked results | backend-dev | `GET /projects/{id}/optimize?algorithms=all` returns comparison |
| C.7 | Algorithm Lab page: select algorithms, configure parameters, run and compare results side-by-side | frontend-dev | User can run 3 algorithms and see comparison table |
| C.8 | Selective control strategy stub: meta-controller selects algorithm based on forecast uncertainty (high -> rule-based, low -> MILP) and grid signal (price spike -> MPC) | backend-dev | Meta-controller returns algorithm recommendation with reasoning |
| C.9 | Custom function support: formula editor for user-defined constraints (JSON-stored, parsed at solve time) | backend-dev + frontend-dev | User constraint appears in MILP formulation |
| C.10 | Tests: energy balance validation, optimality check (MILP <= rule-based cost), MPC convergence, registry plugin loading | tester | All algorithms pass energy conservation check |

**Exit**: 3 algorithms operational. Algorithm Lab page live. Selective control stub returns recommendations. MILP solves in < 30s.

---

## Phase D -- KPI Framework & Scenario Comparison (Weeks 12--17, August--October 2026)

**Goal**: Standardized KPI suite across energy, economic, environmental, and operational dimensions. Scenario comparison with delta analysis and export.

**DigiRES alignment**: Supports M18 simulation validation -- KPIs are the evidence that the simulation produces meaningful results.

| # | Task | Agent | Verify |
|---|------|-------|--------|
| D.1 | KPI calculation service: energy KPIs (self-sufficiency, self-consumption, grid import/export, peak demand, battery cycles) | backend-dev | All energy KPIs compute correctly for test project |
| D.2 | Economic KPIs: total cost, savings vs baseline, payback period, NPV (10-year), LCOE/LCOH | backend-dev | Economic KPIs match manual calculation |
| D.3 | Environmental KPIs: CO2 emissions (grid emission factor), renewable energy share | backend-dev | CO2 calculation uses correct NL emission factor |
| D.4 | Operational KPIs: algorithm solve time, forecast error (MAPE), end-of-day SoC | backend-dev | Operational KPIs populated after optimization run |
| D.5 | KPI dashboard: 6 headline KPIs in scorecard layout, weekly/monthly sparklines, color-coded vs baseline | frontend-dev | Dashboard renders with real KPI data |
| D.6 | Scenario engine upgrade: run same EH configuration with different assumptions (tariff, weather year, battery size, algorithm) | backend-dev | Multiple scenarios stored per project |
| D.7 | Scenario comparison table: side-by-side columns with delta (A vs B), color-coded improvement/degradation | frontend-dev | Comparison table renders with 3 scenarios |
| D.8 | Excel export of scenario comparison (one click) | frontend-dev + backend-dev | `.xlsx` file downloads with correct data |
| D.9 | Tests: KPI correctness (known inputs -> expected outputs), scenario isolation, export file validation | tester | KPI tests cover all 15+ metrics |

**Exit**: Full KPI suite computed per scenario. Comparison table with deltas live. Excel export functional.

---

## Phase E -- Grid Network & Map Layer (Weeks 16--20, October--November 2026)

**Goal**: Conditional map layer for district projects, one-line diagram for all projects, and demo site integration with real asset configurations.

**DigiRES alignment**: M18 (November 2026) -- Interoperability framework (D4.2) + Simulation validation (Mst 3.2). Demo sites must be modelable.

| # | Task | Agent | Verify |
|---|------|-------|--------|
| E.1 | Conditional map logic: Single Building -> no map, Energy Hub -> optional, District -> required | backend-dev + frontend-dev | Map visibility matches project type |
| E.2 | One-line diagram upgrade: Grid -> Meter -> Bus -> [PV, BESS, HP, EV Charger] -> Load with live power flow values and direction arrows | frontend-dev | Diagram shows values from latest optimization |
| E.3 | Leaflet.js district map: building polygons, pipe polylines, zoom to site | frontend-dev | Map renders buildings for district project |
| E.4 | Choropleth overlay: color buildings by energy demand, self-sufficiency, or CO2 | frontend-dev | Overlay toggle switches between metrics |
| E.5 | Demo site configurations: Innova (61 kWp PV, 10 EV chargers, 60kW/100kWh BESS), Befo (168 kWp PV, 50kW/100kWh BESS), 3 households | backend-dev | Seed data matches real site specs |
| E.6 | NGSI-LD data model alignment: entity types for Building, Asset, Measurement per ETSI standard | architect | Data model documented, API endpoints return NGSI-LD compatible structure |
| E.7 | Interoperability documentation (D4.2 contribution): data exchange format, API contracts, integration points | architect | Document ready for DigiRES submission |
| E.8 | Tests: map rendering, diagram data binding, choropleth accuracy, demo site seed validation | tester | All new visual components tested |

**Exit**: One-line diagram with live values. District map with choropleth. Demo sites seeded with real specs. D4.2 interoperability contribution ready.

---

## Phase F -- IoE Integration & Validation (Weeks 20--26, November 2026--January 2027)

**Goal**: Integrate EneCross into the DigiRES IoE platform. Validate simulation results against demo site data. Finalize D4.2 and prepare D4.3.

**DigiRES alignment**: M20 (January 2027) -- IoE platform integration (Mst 4)

| # | Task | Agent | Verify |
|---|------|-------|--------|
| F.1 | IoE platform API adapter: connect EneCross to consortium IoE endpoints (TBD by WP4 partners) | backend-dev | EneCross sends/receives data from IoE API |
| F.2 | Standardized communication protocol implementation (per WP4.4 requirements) | backend-dev | Protocol documented and tested |
| F.3 | Simulation validation: run Innova site model, compare results against measured data (where available) | backend-dev | MAPE < 15% on PV generation, demand within 20% |
| F.4 | Simulation validation: run Befo site model with real PV data | backend-dev | Results documented |
| F.5 | Validation report: methodology, results, error analysis, recommendations | architect | Report ready for DigiRES Mst 3.2 |
| F.6 | API documentation (OpenAPI/Swagger) for all external-facing endpoints | backend-dev | Swagger UI accessible at `/docs` |
| F.7 | Kubernetes deployment configuration (or Docker Compose production) for consortium infrastructure | backend-dev | Deployment runs on target infrastructure |
| F.8 | Tests: integration tests against IoE mock API, validation result reproducibility | tester | Integration tests pass |

**Exit**: EneCross integrated with IoE platform. Simulation validated at 2 demo sites. D4.2 finalized. Deployment ready for consortium infrastructure.

---

## Phase G -- Service Integration & Demo Validation (Weeks 26--34, January--April 2027)

**Goal**: Full service integration to IoE platform (D4.3). Begin real-world validation at NL demo sites.

**DigiRES alignment**: M24 (May 2027) -- Service integration (D4.3). M19--M30 -- NL demo validation.

| # | Task | Agent | Verify |
|---|------|-------|--------|
| G.1 | Full service integration: EneCross services registered and callable from IoE platform | backend-dev | Services discoverable and callable |
| G.2 | Live data pipeline: Innova smart meter data -> EneCross -> forecast -> optimize -> dispatch recommendation | backend-dev | Pipeline runs end-to-end |
| G.3 | Multi-household support: 3 residential sites modeled with individual asset configurations | backend-dev | 3 household projects created and simulated |
| G.4 | D4.3 service integration deliverable: integration architecture, API catalog, test results | architect | Document ready for DigiRES submission |
| G.5 | User documentation: installation guide, user manual, API reference | architect | Docs site live (MkDocs or similar) |
| G.6 | Demo validation kickoff: run optimization for all 5 NL demo sites, collect initial results | backend-dev | Results for all 5 sites documented |
| G.7 | Open-source preparation: LICENSE, CONTRIBUTING.md, clean README, dependency audit | backend-dev | Repository ready for public access |

**Exit**: D4.3 delivered. All 5 demo sites modeled. Documentation complete. Repository open-source ready.

---

## Phase H -- Agentic AI Integration (Future Work, M24+)

**Goal**: Add AI agent capabilities for automated design support, anomaly detection, and scenario generation. This phase represents a thesis extension and research publication opportunity.

**Research angle**: Agentic AI for energy system design -- the agent as a decision-support system, not just automation.

| # | Task | Agent | Verify |
|---|------|-------|--------|
| H.1 | Planning Agent: given a project description (load profile, assets, tariff), propose optimal configuration | backend-dev | Agent returns configuration with reasoning |
| H.2 | Anomaly Explanation Agent: when KPI degrades, identify root cause and suggest corrective action | backend-dev | Agent identifies injected anomaly correctly |
| H.3 | Scenario Generator Agent: user specifies target (e.g., "90% self-sufficiency"), agent generates and evaluates candidate configurations | backend-dev | Agent returns ranked scenarios meeting target |
| H.4 | Agent orchestration: LLM-based reasoning over EneCross API (tool-use pattern) | backend-dev | Agent calls EneCross APIs autonomously |
| H.5 | Agent UI: chat-like interface for natural language interaction with the platform | frontend-dev | User can request analysis in natural language |

**Exit**: At least one agent functional end-to-end. Research paper drafted on agentic energy system design.

**Note**: This phase is contingent on core platform stability and remaining thesis timeline. Scope to be refined based on M24 progress.

---

## DigiRES Milestone Map

| DigiRES Milestone | Deliverable | Calendar Date | EneCross Phase | Key Task |
|-------------------|-------------|---------------|----------------|----------|
| M12 | D4.1 Architecture design | May 2026 | Phase A | A.7 |
| M18 | D4.2 Interoperability framework | November 2026 | Phase E | E.7 |
| M18 | Mst 3.2 Simulation validation | November 2026 | Phase E + F | E.5, F.3--F.5 |
| M20 | Mst 4 IoE platform integration | January 2027 | Phase F | F.1--F.2 |
| M24 | D4.3 Service integration | May 2027 | Phase G | G.4 |
| M19--M30 | NL demo validation | Dec 2026 -- Nov 2027 | Phase F + G | F.3--F.4, G.6 |

---

## Timeline Summary

| Phase | Weeks | Calendar | DigiRES Month | Focus |
|-------|-------|----------|---------------|-------|
| Stabilization | 1--4 | Mar--Apr 2026 | M10--M11 | Performance, DevOps, security, a11y |
| A -- Foundation & UI | 3--6 | Apr--May 2026 | M11--M12 | Project cards, EH canvas, one-line diagram, D4.1 |
| B -- Forecasting | 5--10 | May--Jun 2026 | M12--M13 | PV + demand forecasting, MLflow, forecast dashboard |
| C -- Multi-Algorithm | 8--14 | Jun--Aug 2026 | M13--M15 | Algorithm registry, MILP, MPC, selective control stub |
| D -- KPI & Scenarios | 12--17 | Aug--Oct 2026 | M15--M17 | KPI suite, scenario comparison, Excel export |
| E -- Grid & Map | 16--20 | Oct--Nov 2026 | M17--M18 | One-line diagram, district map, demo sites, D4.2 |
| F -- IoE Integration | 20--26 | Nov 2026--Jan 2027 | M18--M20 | IoE API adapter, simulation validation, deployment |
| G -- Service & Demos | 26--34 | Jan--Apr 2027 | M20--M23 | D4.3, live data pipeline, open-source prep |
| H -- Agentic AI | 34+ | Apr 2027+ | M23+ | Planning/anomaly/scenario agents (future work) |

Phases overlap intentionally: forecasting (B) feeds the optimizer (C); KPIs (D) validate both.

---

## Success Metrics

### Platform Quality (carry-forward)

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

### Forecasting (Phase B)

| Metric | Target |
|--------|--------|
| PV forecast MAPE (day-ahead) | < 15% |
| Demand forecast MAPE (24h) | < 12% |
| Forecast refresh latency | < 30s |
| Auto-retrain trigger | Fires when MAPE > 10% |

### Optimization (Phase C)

| Metric | Target |
|--------|--------|
| MILP solve time (24h, single building) | < 30s |
| MPC re-solve time (4h horizon) | < 10s |
| Energy balance violation | 0 (hard constraint) |
| MILP cost <= rule-based cost | Always (optimality check) |
| Algorithm registry | >= 3 algorithms registered |

### KPI Framework (Phase D)

| Metric | Target |
|--------|--------|
| KPI metrics computed | >= 15 (energy + economic + environmental + operational) |
| Scenario comparison | >= 3 scenarios side-by-side |
| Excel export | Functional, correct data |

### DigiRES Deliverables

| Metric | Target |
|--------|--------|
| D4.1 Architecture design | Submitted by M12 (May 2026) |
| D4.2 Interoperability framework | Submitted by M18 (November 2026) |
| Simulation validation (Mst 3.2) | Completed by M18 |
| IoE integration (Mst 4) | Completed by M20 (January 2027) |
| D4.3 Service integration | Submitted by M24 (May 2027) |
| Demo sites modeled | 5/5 (Innova + Befo + 3 households) |

### Research Output

| Metric | Target |
|--------|--------|
| Selective control strategy | Documented approach + initial results |
| EngD thesis chapters | Architecture + implementation + validation |
| Open-source repository | Public, documented, CI/CD active |

---

## Risk Register

| Risk | Impact | Probability | Mitigation |
|------|--------|-------------|------------|
| M12 deadline tight (2 months away) | High | Medium | D4.1 is architecture doc, not code -- prioritize documentation alongside Phase A |
| Forecast accuracy without real measured data | High | High | Use synthetic validation first; integrate Innova data as it becomes available |
| MILP solver performance at scale | Medium | Medium | Start with single-building 24h; use representative days for larger problems |
| IoE platform API not ready from partners | High | Medium | Build mock API adapter; switch to real endpoints when available |
| Solo developer scope overload | High | High | Strict phase ordering; skip polish; leverage Claude Code agents |
| Innova data pipeline delays | Medium | Medium | Degree-day fallback ensures forecasting works without real data |
| Open-source compliance (DigiRES policy) | Medium | Low | Clean dependencies early; avoid proprietary solver lock-in (HiGHS is open-source) |

---

## Tech Stack

| Layer | Choice | Notes |
|-------|--------|-------|
| Frontend | Next.js 14 + TypeScript + TailwindCSS | Existing, proven |
| Charts | ECharts | Time-series, heatmaps, Pareto charts |
| Map | Leaflet.js | Open-source, lightweight |
| Backend | Python FastAPI | Async, ML-compatible |
| Task queue | Celery + Redis | 8,760h profile generation |
| Optimizer | Pyomo + HiGHS | Open-source MILP, competitive with Gurobi |
| Forecasting | pvlib + LightGBM | Physics + ML hybrid |
| Database | PostgreSQL (+ TimescaleDB for operational phase) | Time-series optimized |
| ML tracking | MLflow (local) | Lightweight experiment tracking |
| Auth | NextAuth v5 -> FastAPI JWT | Existing; Supabase migration optional |
| Deploy | Docker Compose (now) -> Kubernetes (M20+) | Start simple, scale for IoE |
| CI/CD | GitHub Actions | Lint + test + build + deploy |
