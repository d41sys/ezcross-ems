# R4 — Full EMS capability map (A) and comparison plan with EMS / planning tools (B)

Research date: 2026-11-11. Repo state: this repo at commit `4987f48d` (working tree has untracked files; none were edited). Owner: `EmsScopeResearch`.

Conventions used throughout:

- **Y / P / N** = implemented / partial / not found. "Not found" means a file listing or grep of `backend/app`, `packages/ezcross-engine`, `harness/`, `frontend/` found nothing. It does not prove absence elsewhere.
- **[INFERENCE]** = my reading, not stated by a source. **vendor-reported** = claim by the seller, unverified.
- **Insufficient data** = I could not open a primary source. Source IDs are in §7. "Title only" means I saw the page title/URL in a search result but could not read the page.
- Star counts, licences and release dates come from the GitHub API on 2026-11-11 [G1]. Note that NREL is now called NLR (National Laboratory of the Rockies) and the GitHub org is `NatLabRockies`.
- The existing operational-EMS vendor comparison is `docs/research/ems-competitive-analysis.md` on `origin/dev`, cited as `[ECA §n]` / `[ECA-Sn]`. It is reused, not redone.

---

## 0. Summary

**A. Capability map.** ezcross-ems is a lab research EMS (ADR 0006, the lab's problem statement (not published) §3: "Not a commercial or operational EMS; no device control"). Against a full planning + operation EMS it is strong in the *research layer* (optimisation algorithm breadth, forecasting, explanation, audit) and thin in the *planning-economics layer* (co-optimised sizing, multi-year, tariffs/demand charges) and the *operations layer* (price feeds, alarms, protocols, flexibility products). Of the 66 capability rows in §1.3: 21 Y, 23 P, 22 N. 8 of the 22 N rows are deliberate non-goals under ADR 0006 (device protocols, setpoint output).

Biggest actionable gaps, not already in [ECA §6]:

1. Optimisation-based sizing and multi-year/degradation (ezcross `sizing.py` is rule-of-thumb; `sensitivity.py` varies only revenue/CAPEX/OPEX ±30 % of NPV). HOMER Pro and REopt both do this as core function [P2][P5].
2. A re-check of the EU AI Act classification text in `docs/eu-ai-act-compliance.md`. It says "High-Risk … Article 6(2)". A 2026 secondary source says the Digital Omnibus (Reg. (EU) 2026/1744) moved Annex III obligations to 2 Dec 2027 and narrowed "safety component" so that pure optimisation/convenience tools are not automatically high-risk [R16]. The Article 50 chatbot-transparency duty (from 2 Aug 2026) does apply to the agent. This needs legal confirmation against EUR-Lex; I only read the secondary source.
3. Load-duration curve and ISO 50006-style baseline/EnPI reporting are absent (no hits); Sankey and heatmap exist.

**B. Comparison plan.** 39 products classified: Tier 1 (8, hands-on benchmark), Tier 2 (16, desk review plus smoke test), Tier 3 (15, feature-sheet only). Tier 1 = REopt, HOMER Pro, SAM, PyPSA, oemof-solph, OpenEMS, EVCC, EMHASS. 12-dimension rubric with 1-5 anchors, evidence grades E0-E4, and a six-scenario reference-site benchmark ("RS-1": PV + BESS + EV, 8,760 h). First-pass matrix (paper only, many cells provisional) gives ezcross-ems 3.05 on the lab-weighted scale vs 2.3-3.3 for tier 1; the totals are too close to rank products and ranks flip under an operational weighting (§2.7). The per-dimension gaps are the useful output: ezcross-ems trails on planning (2 vs 5), tariffs/markets (2 vs 4), integration (2 vs 5), and is level or ahead on optimisation breadth, forecasting and explainability. Effort: about 56 person-days, 6 calendar weeks with two people (§2.9).

---

## 1. Question A — Full EMS capability map

### 1.1 What "complete" means: reference frameworks

No single standard defines an EMS end to end. I use four lenses; each row of the capability table cites the lens it comes from.

| Lens | What it gives | Source |
|---|---|---|
| ISO 50001:2018 EnMS (PDCA), ISO 50006:2023 (EnPIs and energy baselines) | The *management* loop: energy review, baseline, EnPI, action plans, monitoring, internal audit, continual improvement. Technology-neutral. | [R1] [R19] |
| IEC CIM: 61970 (grid models, operation/planning), 61968 (business functions: assets, metering, DER management via 61968-5), 62325 (market exchange) | The *information model* every grid-side system should map to. Three uses: exchange network data between organisations, between applications, market data. | [R2] [R11] |
| EN 50491-12-1 (CEM ↔ smart devices) and the CEN-CENELEC-ETSI SGAM reference architecture | The *premises-side* architecture: a Customer Energy Manager talks to home/building resource managers. Excludes safety, EMC and data security. | [R4] [R5, title only] |
| IEC 61850-7-420 DER information model; IEC 62351 security; EU network codes (demand response, cybersecurity) | *DER data objects* and *security* for operation. 7-420 explicitly covers facility DER energy management systems, building/campus/community/microgrid EMS. 62351-8 defines role-based access control, 62351-14 security event logging. | [R10] [R3] [R17] [R18] |

Derived layer model used in the table: **L1 Model & plan → L2 Simulate → L3 Optimise → L4 Forecast → L5 Schedule/dispatch → L6 Flex, markets, tariffs → L7 Monitor/ingest → L8 Alarm → L9 Report/visualise → L10 Data → L11 Agent → L12 Govern (users, audit, security)**. L1-L4 and L9-L12 are where a research EMS lives; L5-L8 are where an operational EMS lives.

Scope caveat: ADR 0006 puts device connectivity, SCADA and field protocols outside ezcross-ems ("API-only ingestion"), and the lab's problem statement (not published) §3 says no device control. Rows marked **OOS** below are therefore N by decision, not by oversight. The desktop draft (ADR 0008: Rust `emsd` daemon) could change that; §1.5 prices that option.

### 1.2 Protocol and standard facts (verified this session)

| Standard / protocol | Current facts | Source |
|---|---|---|
| OCPP | 2.1 released 23 Jan 2025 (adds ISO 15118-20 bidirectional transfer, V2X and DER-control functional blocks, improved smart charging); 2.0.1 logic continues to work in 2.1; 1.6 is not compatible. Published by IEC as IEC 63584-210:2025 (Dec 2025). | [R6] [R7] |
| OpenADR | 3.0 and 3.1.0 (REST/JSON, programs, webhooks, 3.1 adds message-queue notifications and object privacy, OAuth2 client credentials, TLS 1.2+). Not a replacement for OpenADR 2.0 but a complement. First 3.0 certified products announced. | [R8] |
| EEBus | 45 specifications in the library; SHIP 1.1.0 (2023), SPINE 1.3.0 (2023); Grid use cases LPC/LPP (limit consumption/production), MGCP, MPC, PODF (power demand forecast), POEN (power envelope), TOUT (time-of-use tariff); E-Mobility use cases (coordinated EV charging, EVCC, EVSE ...). | [R9] |
| IEC 61850-7-420:2021 | DER and distribution automation logical nodes, incl. facility DER EMS, aggregated DER, building/campus/community/microgrid EMS. | [R10] |
| IEC 61968-5:2020 | CIM system interface for Distributed Energy Resource (DER) group management. | [R11] |
| SunSpec | SunSpec Modbus information models and IEEE 2030.5 CSIP certification programmes exist. I could not open the SunSpec pages (HTTP 403); only search-result titles. Insufficient data on current model versions. | [R12] [R13] |
| OPC UA | OPC Foundation "Unified Architecture" with companion specifications; I did not read a companion spec for energy. | [R14] |
| MQTT | 3 QoS levels (0 at most once, 1 at least once, 2 exactly once). | [R15] |
| IEC 62351 | Series covers security for IEC 60870-5, 60870-6, 61850, CIM; part 8 RBAC; part 9 key management; part 14 security event logging; 62351-12 resilience for DER. | [R3] |
| Rust ecosystem (relevant to the owner's Rust plan) | `slowtec/tokio-modbus` 574★ Apache-2.0, pushed 2026-07; `bytebeamio/rumqtt` 2.2k★ Apache-2.0; `FreeOpcUa/async-opcua` 171★ MPL-2.0, pushed 2026-11-10; `tommymalmqvist/rust-ocpp` 106★ (message types, not a full CSMS); IEC 61850: one 4★ repo only; SunSpec: nothing found. A quick `gh search`, not an audit. | [G2] |

### 1.3 Capability table

Priority scale: **P0** = fix now (wrong or misleading today), **P1** = next, high research value, **P2** = useful, **P3** = only if scope changes, **OOS** = out of scope by ADR 0006 / problem statement. Evidence paths are relative to repo root. `E` = `packages/ezcross-engine/ezcross_engine`, `B` = `backend/app`, `F` = `frontend`.

#### L1 Model and plan

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 1 | Asset library: PV, BESS, EV charger (+V2G), heat pump, boiler | IEC 61850-7-420 DER classes; HOMER Pro lists PV, wind, battery, gens, hydro, H2, CHP [P2] | **P** `E/devices.py` has `SolarPV`, `EVCharger` (`max_discharge_kw`, `is_v2g`), `Battery`, `HeatPump`, `Boiler`. No wind, CHP, hydrogen, hydro. `B/api/v1/endpoints/assets.py`, `B/models/asset.py`. | P2 |
| 2 | Site topology / energy-system editor | CIM topology; SGAM | **Y** routes `environments/[id]`, `environments/[id]/lec`; `@xyflow/react` in 26 files; `B/api/v1/endpoints/lecs.py`, `E/network.py`, `E/district.py`. | — |
| 3 | Optimisation-based asset sizing (co-optimise capacity and dispatch) | HOMER Pro optimiser [P2]; REopt "optimal mix … sizing and dispatch" [P5] | **P** `B/services/calculations/sizing.py` is rule of thumb (PV = 80 % of annual demand capped by roof; battery = max(2 h peak, 1.5 × kWp)); endpoint `sizing.py`. No capacity-expansion MILP. | P1 |
| 4 | Scenario management / what-if | ISO 50001 energy planning; HOMER "compare scenarios" [P2] | **P** `B/api/v1/endpoints/scenarios.py`, `B/services/scenario.py` (simplified self-consumption and market-maximiser KPIs), `F/components/optimization/what-if-panel.tsx`. | P2 |
| 5 | Sensitivity and uncertainty analysis | HOMER spider/surface plots over sensitivity variables [P2]; SAM parametric tools [INFERENCE, not read] | **P** `B/services/calculations/sensitivity.py` varies revenue/CAPEX/OPEX ±10/20/30 % → NPV only; `B/services/optimization/confidence_intervals.py` for algorithm KPIs. No multi-variable grid, no Monte Carlo. | P1 |
| 6 | Techno-economics (CAPEX, OPEX, LCOE, NPV, payback) | HOMER cost summary/IRR/ROI [P2]; REopt NPV [P6] | **Y** `B/services/calculations/costs.py` (`calc_capex`, `calc_annual_opex`, `calc_lcoe`, `calc_npv`, `calc_simple_payback`). | — |
| 7 | Multi-year simulation, degradation, replacement | HOMER Multi-Year module, battery degradation (Advanced Storage) [P2] | **N** only NPV over `lifetime_years`; battery has `max_cycles_per_day` (`E/devices.py:171`), no SoH/degradation state. | P1 |
| 8 | Network physics: AC load flow, voltage, losses, short circuit | pandapower [P22], PowerFactory [P16], OpenDSS [P23]; CIM 61970 | **N** network MILP is dispatch-level only ([ECA §5.8] and `E/algorithms/network_milp.py`). | P3 |

#### L2 Simulate

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 9 | 8,760 h hourly annual simulation | HOMER 1-60 min steps [P2] | **Y** `B/core/constants.py` `HOURS_PER_YEAR = 8760`; `B/api/v1/endpoints/building_profiles.py` enforces 8,760 values; `E/engine.py`; Celery runs. | — |
| 10 | Sub-hourly (15 min) and DA→RT staged simulation | EU 15-min market time unit; EEBus PODF/POEN profiles [R9] | **P** the lab's problem statement (not published): "DA only … no RT stage, no common interface" in the engine; RT env lives in `packages/metalearn`. | P1 |
| 11 | Reproducible runs (config, data hash, code commit, lockfile) | ISO 50001 documented information; lab need "exact + statistical reproducibility" | **P** MLflow (`B/services/mlflow_service.py`), experiments, model registry (`docs/MODEL-REGISTRY.md`); the lab's problem statement (not published) lists "code/data versioning and two-level reproducibility missing". | P1 |

#### L3 Optimise

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 12 | MILP dispatch (building, district, network) | PyPSA/oemof MILP [P8][P9] | **Y** `E/algorithms/milp.py`, `district_milp.py`, `network_milp.py`; `B/services/optimization/algorithms/milp.py`. | — |
| 13 | MPC / rolling horizon | EMHASS naive-MPC [P14]; REopt `mpc` module [P5] | **Y** `E/algorithms/mpc.py`, `B/services/optimization/algorithms/mpc.py`. | — |
| 14 | Reinforcement learning | no commercial equivalent found in tier-1 docs | **Y** `sac_dispatch.py`, `ppo_dispatch.py`, `qmix.py`; `packages/metalearn` (PyTorch). | — |
| 15 | Stochastic / robust optimisation | - | **P** only a "robust quantile" input option (`B/services/experiment_runner.py:713`); no scenario-tree or chance-constrained formulation found. | P2 |
| 16 | Cost model depth: demand/capacity charge, degradation cost, time-varying grid limit | HOMER Advanced Grid demand charges, peak shaving [P2]; GridBeyond degradation constraints [ECA-S9] | **N** no `demand_charge` in code (only a seeded zero in `B/seed_explanation_demo.py`); `grid_limit_kw` scalar ([ECA §5.2]). | P1 (ECA P3, P12, P13) |
| 17 | Algorithm benchmarking: ranking, Pareto, counterfactuals, rule extraction | none of the tier-1 tools document this | **Y** `B/services/optimization/algorithm_ranking.py`, `pareto_frontier.py`, `counterfactual.py`, `rule_extractor.py`; routes `optimization/compare`, `experiments/compare`. Differentiator. | — |

#### L4 Forecast

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 18 | Load forecasting | ETAP EMS load forecasting [P17]; EMHASS forecasters [P14] | **Y** `E/forecasting/catalog.py` (seasonal naive, ETS, LightGBM quantile, TiDE/LSTM/GRU/XGBoost, `auto`). | — |
| 19 | PV forecasting | VRM shows PV forecast [P29]; EMHASS [P14] | **Y** `E/forecasting/pv.py`, `B/services/calculations/forecast_pv.py`; Open-Meteo `B/services/weather/open_meteo.py`. | — |
| 20 | Price forecasting | GridBeyond [ECA-S9] | **N** catalogue covers load and PV only. | P2 (ECA P16) |
| 21 | Probabilistic forecasts, accuracy and drift monitoring | - | **P** `forecasters/quantile_gbm.py`, `residual_bands.py`, `B/services/forecast_accuracy_service.py`, `B/services/monitoring/forecast_drift.py`; `check_degradation_alert` has no caller ([ECA §5.6]). | P1 (ECA P1, P4) |

#### L5 Schedule and dispatch

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 22 | Day-ahead schedule | CIM 62325 market processes [R2] | **Y** `E/algorithms/day_ahead_aggregator.py`. | — |
| 23 | Intraday / real-time re-dispatch | - | **P** MPC exists; RT stage missing in engine (row 10). | P1 |
| 24 | Scheduled recurring runs | - | **Y** `B/api/v1/endpoints/schedules.py`, `B/services/schedule_service.py`, route `schedules`. | — |
| 25 | Setpoint output to devices (closed loop control) | OpenEMS PLC-like control [P10]; EEBus LPC/LPP [R9] | **N, OOS** ADR 0006; problem statement §3. | OOS |

#### L6 Flexibility, markets, tariffs

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 26 | Flexibility region / flex offers / bids | OpenADR 3 programs/events [R8]; EEBus POEN [R9]; CIM 62325 | **N** [ECA §5.3]. | P1 (ECA P5-P7) |
| 27 | Market catalogue, eligibility, revenue projection | - | **P** `B/schemas/market.py`, `B/services/scenario.py`, `B/services/calculations/risk.py`. | P2 |
| 28 | Local energy market / P2P | GSy-e market types, grid fees [P27] | **P** `B/services/optimization/p2p_settlement.py`, `F/components/optimization/p2p-transaction-graph.tsx`. | P3 |
| 29 | Tariff model (TOU, dynamic, capacity, feed-in) | EEBus TOUT [R9]; HOMER scheduled/real-time rates [P2]; REopt URDB tariff modules (`urdb.jl`, `electric_tariff.jl`) [P5] | **P** hourly import/export lists only (`ProblemInputs.tariffs`; `PricingSchedule` in `E/data.py`) [ECA §5.4]. | P1 (ECA P3) |
| 30 | Day-ahead price feed (ENTSO-E/EPEX) | ENTSO-E Transparency API [D2] | **N** [ECA §5.4]. | P1 (ECA P2) |
| 31 | Imbalance / settlement vs committed schedule | CIM 62325 | **N** [ECA §5.3]. | P1 (ECA P5) |
| 32 | DR event simulation with customer baseline | OpenADR 3 [R8]; Octopus Saving Sessions [ECA-S20] | **N** | P2 (ECA P19) |

#### L7 Monitor and ingest

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 33 | File/REST time-series ingestion | EN 17267 measurement plan principles [R20, title only] | **Y** `B/api/v1/endpoints/csv_upload.py`, `datasets.py`, `import_export.py`; `B/services/csv_parser.py`. | — |
| 34 | NGSI-LD / IoE API ingest | ADR 0006; FIWARE-style context broker | **N** `B/main.py` advertises `ngsi-ld` tag; `B/services/forecast_task_service.py` `crawl_historical_data` raises 501 [ECA §5.7]. | P1 (ECA P8) |
| 35 | Modbus TCP / SunSpec | SunSpec Modbus [R12] (title only) | **N, OOS** | OOS (P3 if `emsd` becomes a gateway) |
| 36 | OPC UA | OPC Foundation [R14] | **N, OOS** | OOS |
| 37 | MQTT | [R15] | **N, OOS** | OOS (P3: cheapest bridge to home/building data; `rumqtt` exists [G2]) |
| 38 | IEC 61850 / 61850-7-420 | [R10] | **N, OOS** | OOS |
| 39 | OCPP 2.0.1/2.1 (EV charge points) | [R6] [R7] | **N, OOS**; EV charger *model* exists (row 1). | OOS |
| 40 | OpenADR 3 VEN/VTN | [R8] | **N** | P3 (research interest: maps to flex offers, row 26) |
| 41 | EEBus SPINE/SHIP | [R9] | **N, OOS** | OOS |
| 42 | IEEE 2030.5 / CSIP | [R13] (title only) | **N** | OOS |

#### L8 Alarm

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 43 | Alarm / notification producer | Siemens rule engine, Resource Advisor drift alarms [ECA-S1][ECA-S6] | **P** `B/models/notification.py`, `B/api/v1/endpoints/notifications.py`, `B/services/notification_service.py` exist; I found no call that creates a notification from a system condition (grep `create_notification`/`NotificationService(` outside definitions: no hits). | P1 (ECA P1) |
| 44 | Continuous data-quality score | Siemens data-quality score [ECA-S1] | **P** `B/services/dataset_validation.py` runs at upload only. | P2 (ECA P18) |
| 45 | Forecast/data drift detection | - | **P** `B/services/monitoring/forecast_drift.py`, daily task `B/tasks/forecast_accuracy_task.py`; no alert wiring. | P1 |

#### L9 Report and visualise

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 46 | KPI suite (energy, economic, CO2, operational) | ISO 50006 EnPIs [R19] | **Y** `B/services/calculations/kpi_suite.py` (`compute_full_kpi_suite`), `E/kpi/metrics.py`. | — |
| 47 | Sankey / energy-flow diagram | HOMER, VRM, SMA show energy flows [P29][P30] | **Y** `F/components/demonstrations/shared/result-charts.tsx` (`EnergyFlowCard`, ECharts `type: 'sankey'`). | — |
| 48 | Dispatch heatmap (hour × day) | - | **Y** `F/components/optimization/dispatch-heatmap.tsx`, `F/components/explanation-lab/feature-time-heatmap.tsx`. | — |
| 49 | Load-duration curve | standard in HOMER-style and utility planning outputs [INFERENCE] | **N** no hit in `frontend/components`, `backend/app`. | P2 |
| 50 | Time-resolved carbon | OpenADR 3 marginal GHG signals [R8]; ISO 50001:2018/Amd 1:2024 climate action [R1] | **P** static country factor `_emission_factor(country)` in `kpi_suite.py` [ECA §5.5]. | P2 (ECA P11) |
| 51 | Scheduled / exportable reports (PDF, XLSX, HTML) | Siemens scheduled reports [ECA-S1] | **P** `B/services/optimization/benchmark_report.py` (CSV/PNG/share link), `B/services/compliance/compliance_report.py`. | P1 (ECA P10) |
| 52 | Baseline-delta reporting | ISO 50001 energy baseline [R1]; ISO 50006 [R19] | **P** `peak_reduction_pct` only when `baseline_peak_kw` is passed (`E/kpi/metrics.py:36-128`). | P1 (ECA P5) |
| 53 | Measurement and verification, weather normalisation | ISO 50006 [R19]; DOE M&V Guidelines 5.0 [R22]; EN ISO 52120-1 [R21, title only] | **N** | P2 (ECA P17) |

#### L10 Data management

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 54 | Dataset catalogue, validation, library | - | **P** routes `datasets`, `dashboard/library`; `B/services/library_service.py`; no content hash / version pin. | P1 |
| 55 | Time-series storage | - | **Y** `B/models/building_timeseries.py`, `B/models/forecast_actual.py`. | — |
| 56 | Model registry and metadata | - | **Y** route `experiments/models`, `docs/MODEL-REGISTRY.md`, `B/services/innova_m1_service.py`. | — |
| 57 | Semantic interoperability (CIM/SAREF/NGSI-LD mapping) | IEC 61970/61968 [R2]; ETSI SAREF [INFERENCE, not read] | **N** no CIM or NGSI-LD data model; only the API tag stub (row 34). | P2 |
| 58 | Multi-site portfolio roll-up | Siemens portfolio [ECA-S1] | **P** workspaces + environments; no cross-environment KPI roll-up [ECA §5.8]. | P2 (ECA P14) |

#### L11 AI agent / copilot

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 59 | Agent host and protocol | - | **Y** `harness/packages/ezc-server`, `ezc-wire`; ADR 0007; `B/services/agent/` (`orchestrator.py`, `gateway.py`, `tool_registry.py`, `ws_ticket.py`). | — |
| 60 | Human approval / plan review | EU AI Act Art. 14 human oversight [R16] | **Y** `B/services/agent/plan_service.py`, `F/components/agent/plan-review-card.tsx`. | — |
| 61 | Agent tool coverage (build env, analyse data, run/fork, explain) | lab need in the lab's problem statement (not published) §2 | **P** `B/services/agent/tools/` contains only `experiments.py`; problem statement lists "build env, analyse data, run/fork, propose actions" as missing. | P1 |
| 62 | AI regulation posture | EU AI Act Annex III point 2, Art. 50, Art. 12 [R16] | **P** `docs/eu-ai-act-compliance.md` asserts high-risk under Art. 6(2); `B/services/audit_service.py` implements Art. 12 style logging; see §1.4 for the timing/classification question. | P0 (doc fix) |

#### L12 Users, audit, security

| # | Capability | Standard / benchmark | Status and evidence | Prio |
|---|---|---|---|---|
| 63 | Authentication | IEC 62351-8 "subjects-roles-rights" concept [R3] | **Y** `B/api/v1/endpoints/auth.py`, `B/core/security.py` (JWT), `B/core/rate_limit.py`. | — |
| 64 | Role-based access | IEC 62351-8 [R3] | **P** `WorkspaceRole` OWNER/ADMIN/MEMBER/VIEWER (`B/models/enums.py:109`); no per-asset or per-action permissions. | P2 |
| 65 | Audit trail | ISO 50001 documented information; AI Act Art. 12/19 [R16]; IEC 62351-14 logging [R3] | **Y** for AI decisions: `B/services/audit_service.py` (`AIDecision` in `B/models/explanation.py`); **P** for general user actions: `B/api/v1/endpoints/activity.py`, `B/services/activity_service.py`, route `dashboard/activity`. | P2 |
| 66 | Security programme (IEC 62443/62351 profiles, NIS2, EU cybersecurity network code) | [R3] [R18] | **N** by scope: a lab tool is not an operator. Becomes P1 only if ezcross-ems ever sends setpoints. | P3 |

Counts (programmatic count of the status column above): Y = 21, P = 23, N = 22 (total 66). Of the N rows, 8 are out of scope by ADR 0006 (rows 25, 35, 36, 37, 38, 39, 41, 42). Row 65 is counted Y because the AI-decision audit trail exists; its general-activity part is partial.

### 1.4 EU AI Act: what to check about the agent and the DigiRES text

Repo text: `docs/eu-ai-act-compliance.md` states DigiRES is "classified as a High-Risk AI System under EU Regulation 2024/1689, Article 6(2)" because it affects critical infrastructure.

What the sources say (all from one secondary article, [R16], published 2026-10-18; **not verified against EUR-Lex**):

- Reg. (EU) 2026/1744 (Digital Omnibus on AI) was published 24 Jul 2026. It postpones the Annex III high-risk requirements (Arts. 8-15, 16-27) from 2 Aug 2026 to **2 Dec 2027**. Art. 50 transparency obligations apply from 2 Aug 2026.
- Annex III point 2 covers AI "intended to be used as safety components in the management and operation of … electricity". The Omnibus clarified "safety component" (Art. 3(14), 6(1a)-(1b)): systems used solely for convenience, optimisation or quality control are not safety components unless failure endangers health and safety. The author's own example: a heat-demand forecast for fuel purchasing is not a safety component; automatic disconnection logic almost certainly is.
- A deployer that substantially modifies a tool or changes its intended purpose (e.g. from analytics to automatic control) becomes a provider (Art. 25).

[INFERENCE] for ezcross-ems: as a lab simulation, forecasting and advisory tool with a human-approval agent, it is plausibly *not* high-risk today. The classification flips if it ever issues control setpoints (rows 25, 35-42). The agent chat should carry an Art. 50 disclosure. The repo already has Art. 12-style logging and human override tracking (`audit_service.py`), which is the part of the high-risk regime that costs the most to retrofit.

Action (P0, effort S, 0.5 d): have a person with legal competence confirm against EUR-Lex, then rewrite `docs/eu-ai-act-compliance.md` §Executive Summary to state intended purpose, classification rationale and the change trigger.

### 1.5 Cost of adding protocol adapters if `emsd` becomes a gateway (optional, P3)

Only relevant if ADR 0008's Rust daemon is meant to ingest field data (this contradicts ADR 0006's API-only boundary, so a new ADR is needed first).

| Adapter | Rust option today [G2] | Effort for a read-only ingest of one device class [INFERENCE] | Note |
|---|---|---|---|
| MQTT | `rumqtt` 2.2k★ | 2-3 d | Cheapest, many gateways/EVCC/HA bridges publish MQTT |
| Modbus TCP (+SunSpec maps) | `tokio-modbus` 574★ | 3-5 d plus register map work | SunSpec model definitions could not be read this session [R12] |
| OPC UA client | `async-opcua` 171★ MPL-2.0 | 5-8 d | Young crate; check security-policy support before committing |
| OCPP 2.x CSMS | `rust-ocpp` 106★ (types only) | 15-25 d for a CSMS | Likely better to consume OCPP data from EVCC/OpenEMS than implement it |
| IEC 61850 | one 4★ repo | not recommended | Insufficient maturity |
| OpenADR 3 VEN | no crate found | 5-8 d (REST/JSON/OAuth2, spec is HTTP-based [R8]) | Fits "flex offer" research (row 26) better than device control |

### 1.6 Ranked recommendations for Question A

1. **P0, S (0.5 d):** re-check and rewrite the AI Act classification text (§1.4). Add Art. 50 disclosure in agent UI.
2. **P1, M (3-5 d each):** co-optimised sizing + sensitivity grid (rows 3, 5) built on the existing MILP; extends [ECA P15]. Then multi-year/degradation (row 7). This is the single biggest functional gap versus HOMER and REopt, the two tools labs actually use for sizing.
3. **P1, ECA items P1/P2/P3/P5/P12:** alerts, price feed, structured tariff with demand charge, baseline-delta KPIs, time-varying grid limit. Dependencies as in [ECA §6.1].
4. **P1, M:** reproducibility metadata on every run (config hash, data hash, commit, lockfile) (row 11); the lab's primary stated need and cheap relative to value.
5. **P1, M:** DA→RT staging in the engine (row 10) so that `packages/metalearn` and the backend share one interface.
6. **P2, S:** load-duration curve, time-resolved carbon (ECA P11), CIM/NGSI-LD mapping doc (row 57).
7. **P3:** AC power-flow bridge via pandapower (row 8) only if LEC voltage studies become a research question; protocols only after a new ADR.

Trade-off: priorities 2-5 compete for the same engine maintainers; sizing and reproducibility pay off immediately for PhD users, markets/price feeds pay off for DigiRES-facing work (which ADR 0006 says is delivered through the IoE, not ezcross-ems).

---

## 2. Question B — Comparison plan

### 2.1 Purpose and decision questions

The comparison must answer four questions for the lab:

1. **Build vs adopt:** for each capability gap in §1.3, is there an open-source or licensable component that beats building it (e.g. REopt/PyPSA for sizing, EMHASS for MPC patterns)?
2. **Validation:** can ezcross-ems results on a common case be reproduced by independent tools (PyPSA, oemof, REopt, SAM for PV)?
3. **Positioning:** where is ezcross-ems ahead (explainability, algorithm benchmarking), and what must stay a non-goal?
4. **UX bar:** which report/visual patterns of mature tools (HOMER, VRM, Home Assistant) are worth copying?

Scope guard: products are scored only on dimensions they claim. A grid-network tool (PowerFactory) is not penalised for lacking forecasting; the weighted total is a ranking aid for benchmark effort, not a product quality verdict.

### 2.2 Product classification and tiers

Tier rule: **Tier 1** = realistic as a hands-on benchmark participant for a site-level PV+BESS+EV study: free or affordable to run, scriptable or with a trial, and comparable on at least three scenarios. **Tier 2** = relevant, but needs desk review plus demo/trial only (different problem class, or licence barrier). **Tier 3** = feature-sheet review only (closed, utility-scale, or hardware-bound).

| Tier | Product | Class | Access / licence / maturity (verified) | Why this tier for a lab EMS |
|---|---|---|---|---|
| 1 | **REopt** (NLR) | Techno-economic sizing + dispatch MILP | `REopt.jl` v1.0.1 (2026-10-28), Apache-2.0, 51★; `REopt_API` v3.23.0 (2026-08-26), 128★, BSD-style licence file; public web tool [P4][P5][P6][G1] | Free, open, scriptable, directly overlaps rows 3, 5, 6, 16, 29. |
| 1 | **HOMER Pro** | Microgrid sizing + simulation | Commercial: Standard $187.50/mo or $1,575/yr (Base) up to $4,650/yr (Expert); academic $750/yr (Base) research-only; free trial [P1][P3] | De-facto reference for sizing UX and sensitivity; academic price is affordable. |
| 1 | **SAM** (NLR) | PV/BESS performance + financial | BSD-3-Clause, 497★, release 2026.7.3 (2026-07-07) [P7][G1] | Validated PV and battery models: the accuracy reference for PV yield. |
| 1 | **PyPSA** | Open energy-system optimisation | MIT, 2.2k★, v1.4.0 (2026-10-09); linopy backend (LP/MILP/QP) [P8][G1] | Independent MILP re-implementation = correctness oracle; sector coupling. |
| 1 | **oemof-solph** | Open energy-system framework | MIT (REUSE `LICENSES/MIT.txt`), 427★, v0.6.5 (2026-09-07); tutorials "Home PV installation with battery storage", "Load management of a single EV" [P9][G1] | Second independent MILP; its EV tutorial maps straight onto RS-1. |
| 1 | **OpenEMS** (FENECON) | Operational EMS (edge/backend/UI) | Edge+Backend EPL-2.0, UI AGPL-3.0; 1.6k★; monthly releases (2026.11.0 on 2026-10-31); simulated PV+battery dev environment [P10][P11][G1] | The open operational reference: controllers, device abstraction, UI. |
| 1 | **EVCC** | EV smart charging + home energy | MIT, 7.6k★, release 0.319.0 (2026-11-08) [P12][P13][G1] | Reference for EV scheduling (solar surplus, dynamic tariffs, plans); the EV leg of RS-1. |
| 1 | **EMHASS** | MPC/LP for Home Assistant | MIT, 739★, v0.18.8 (2026-11-01); docs list ML forecaster, thermal model, naive-MPC [P14][G1] | Closest open analogue of ezcross' forecast→optimise→dispatch loop. (Not in the task list; already in `ems-landscape.md` per [ECA] intro.) |
| 2 | **Home Assistant** (Energy dashboard) | Home energy UI | Apache-2.0, 92k★; grid/solar/battery/devices dashboard [P15][G1] | UX benchmark only; EMHASS and EVCC run on it. |
| 2 | **pandapower** | Open power-flow/OPF | BSD-3, 1.3k★; time-series module with controllers, OPF [P22][G1] | Candidate bridge for row 8; verify on a 3-bus LEC. |
| 2 | **OpenDSS** (EPRI) | Distribution simulator | Open-sourced 2008; `DSS-Python` BSD-3, 80★ [P23][G1] | Same role as pandapower with a different formalism. |
| 2 | **Calliope** | Open capacity-expansion framework | Apache-2.0, 381★, v0.7.0 (2026-09-01); has an urban-scale and MILP example [P24][G1] | Sizing reference for district scale. |
| 2 | **EnergyPLAN** | Hourly national/regional simulation | Aalborg University; Documentation v17.0 uploaded 2026-04 [P25] | Policy-scale; only compare scenario handling. |
| 2 | **Victron VRM** | Remote monitoring portal | VRM manual: dashboard, historical data, solar production forecast, real-time data [P29] | Monitoring/KPI UX benchmark. |
| 2 | **SMA Sunny Portal** | PV monitoring | "status, yields and energy flows at a glance; increase self-consumption" [P30] | Monitoring UX benchmark. |
| 2 | **FlexMeasures** | Open flex platform | Apache-2.0, 215★, v1.1.0 (2026-11-05) [G1]; covered in `ems-landscape.md` | Not on the task list; close sibling of EMHASS/OpenSTEF. Add as optional Tier 1 swap if HOMER licensing fails. |
| 2 | **GSy-e** (Grid Singularity) | Local energy market simulator | GPL-3.0, 91★; last tagged release v1.3.0 (2022-03) though commits continue to 2026-09-22; market types and grid-fee APIs documented [P27][G1] | P2P settlement reference (row 28). |
| 2 | **PowerFactory** (DIgSILENT) | Network analysis | Commercial; Base Package: load flow, short circuit, sensitivities, MV/LV analysis; scripting/automation page exists [P16] | Network physics (row 8); desk review only. |
| 2 | **ETAP EMS** | Utility/industrial EMS | Commercial; AGC, economic dispatch, unit commitment, load forecasting [P17] | Operational EMS feature checklist. |
| 2 | **MATLAB/Simulink** (Simscape Electrical) | General simulation | Example "Peak Shaving with Battery Energy Storage System" (title only; page 403) [P26] | Control prototyping comparator; licensing blocks hands-on. |
| 2 | **Siemens Building X Energy Manager**, **GridBeyond**, **gridX XENON**, **Energy Toolbase** | Operational vendors | Already researched in [ECA §3-4] (S1, S8-S10, S15-S17, S24-S26) | Re-score on the new rubric from existing evidence; no new research. |
| 3 | **PLEXOS** (Energy Exemplar) | Market simulation, capacity expansion | Commercial; zonal and nodal; "from long-term investment strategy to real-time operations"; PLEXOS Intelligence (AI) [P21] | Utility/market scale; no lab-scale benchmark. |
| 3 | **PSS/E** (Siemens) | Transmission planning | v36; Gridscale X PSS E [P18] | Transmission-level; out of problem class. |
| 3 | **PSS SINCAL** (Siemens) | Distribution/industrial network simulator | Modular; time-series analysis, protection [P20] | Same. |
| 3 | **NEPLAN V10/360** | Network analysis (electricity, gas, water, district heating) | Browser or desktop; 1-2-3 phase AC and DC; client-server [P19] | Same. |
| 3 | **Energy Web** (EW-DOS) | Decentralised data/identity infrastructure | Components: Worker Nodes, IAM, DDHub, Green Proofs, EW Chain [P28] | Not an EMS; relevant only to IoE data-space discussions. |
| 3 | **Tesla Autobidder / Powerhub** | Autonomous market bidding for storage | Support page exists (HTTP 403 to my fetcher); no claims verified: insufficient data [P31] | Closed; no access. |
| 3 | **Fluence Mosaic** | Bidding software for wind, solar, storage | Product page; Nispera (asset performance) now part of Fluence [P32] | Closed; compare feature list only. |
| 3 | **Enphase** (IQ Energy Management) | Residential solar+battery+EV | Energy system managed through an app [P33] | Consumer ecosystem. |
| 3 | Operational vendors from [ECA] not in Tier 2: Schneider Microgrid Advisor / Resource Advisor, Kiwigrid, Tibber, Octopus/Kraken, Encoord SAInt, Enersis | | [ECA §3] | Keep their rows as they are. |

### 2.3 Comparison dimensions and scoring rubric

Twelve dimensions. Weights below are the **Lab profile** (sum 100). A second **Operational pilot profile** (D1 8, D2 4, D3 6, D4 10, D5 10, D6 14, D7 14, D8 8, D9 6, D10 8, D11 6, D12 6; sum 100) is used in §2.7 as a sensitivity check.

| ID | Dimension | Weight (Lab) | Score 1 | Score 3 | Score 5 |
|---|---|---|---|---|---|
| D1 | Asset and carrier modelling | 8 | One asset class or fixed topology | PV, storage, EV, thermal as separate modules; user can add custom assets with code | Arbitrary graph of electric, heat, gas, H2 nodes; custom components without code; CIM/61850-7-420 mappable |
| D2 | Planning: sizing, scenarios, sensitivity | 10 | No sizing; scenarios by manual re-runs | Optimiser sizes some assets; sensitivity by scripted loops | Co-optimised capacity + dispatch, built-in multi-variable sensitivity, scenario comparison UI/API |
| D3 | Simulation fidelity and horizon | 10 | Daily or coarse steps, no degradation | 8,760 h, hourly or 15 min, simple storage efficiency | Sub-hourly, multi-year, degradation/replacement, validated component models |
| D4 | Optimisation and control methods | 12 | Rules only | One exact method (LP/MILP) or MPC | Several comparable methods (MILP, MPC, learning-based, robust/stochastic) with common interface and benchmarking |
| D5 | Forecasting | 8 | None | Uses supplied profiles + simple forecast | Several probabilistic models, accuracy monitoring, forecast-to-dispatch link |
| D6 | Tariffs, markets, flexibility | 10 | Flat price | TOU and dynamic prices, sellback | Demand/capacity charges, multiple market products, flex offers, price-feed adapters |
| D7 | Integration and data | 8 | File import only | Documented REST API or scripting; CSV/JSON | Open API + standard schemas/protocols (e.g. OCPP, OpenADR, Modbus, MQTT, NGSI-LD) |
| D8 | Visualisation and reporting | 8 | Raw tables | Standard charts and KPI summary, export | KPI, Sankey, load-duration, heatmaps, scheduled/branded reports, baseline-delta |
| D9 | Explainability, audit, reproducibility | 10 | Black box, no logs | Open model, deterministic, results exportable | Duals/attribution/counterfactuals, audit trail, exact rerun from versioned config and data |
| D10 | AI agent / assistance | 6 | None | Chat/Q&A over docs | Tool-using agent with approval, grounded answers, audit of actions |
| D11 | Usability and setup effort | 5 | > 2 days to first valid result or heavy expertise | 2-8 hours | < 1 hour, guided wizard or one-command install |
| D12 | Openness, licence, cost, maturity | 5 | Closed, costly, stale (>1 year without release) | Commercial affordable or open with small community | Permissive open source, active (release in last 3 months), large user base |

Scoring rules: use integers; 2 and 4 are allowed for "between anchors"; no half points. Absent per the vendor's *own* feature list = 1 (not "unknown"). A cell with no usable evidence is left **"?"** and excluded from totals (totals are then marked as partial).

### 2.4 Evidence rules

| Grade | Definition | May support a score of |
|---|---|---|
| E4 | Our own hands-on run, reproducible from the benchmark repo | any |
| E3 | Official docs/source code/specification read by us (file path or URL, version pinned) | any |
| E2 | Vendor marketing, data sheet, case study, or doc table of contents only | at most 3; 4-5 only with a quoted spec |
| E1 | Third-party article, forum, or my prior knowledge | at most 2, flagged † |
| E0 | Nothing | "?" |

Rules:

1. Every cell carries a URL or repo path, the product version, and the access date. Archive the page (PDF or Wayback) for any E2/E3 claim on a vendor site.
2. Vendor-reported numbers are labelled "vendor-reported" and never used as accuracy evidence.
3. "Not documented" ≠ "absent": score "?" unless the vendor feature list is exhaustive (e.g. HOMER's feature table lists no forecasting → 1 is justified).
4. Two scorers per product; scores that differ by more than 1 are discussed and the reason recorded. One scorer must not be the author of the ezcross-ems feature (conflict of interest). ezcross-ems is scored by the same rubric, with repo paths as evidence, and reviewed by someone outside the engine team.
5. Re-score when a major version changes; benchmark repo pins every tool version.
6. Hands-on (E4) results override paper (E2/E3) scores; keep both columns so drift is visible.

### 2.5 Reference benchmark: site "RS-1" (PV + BESS + EV, 8,760 h)

Designed so that every Tier 1 tool can run at least three scenarios; each tool is only scored on scenarios it claims to support.

**Data pack** (frozen in a benchmark repo with SHA-256 per file; propose `benchmarks/ems-compare/`):

| Item | Specification | Source |
|---|---|---|
| Building load | 8,760 h office-type profile, scaled to 600 MWh/yr; alternative: the Innova building data used by `E/forecasting/innova_m1_data.py` and `B/services/innova_m1_service.py` (check data-sharing terms before publishing) | Building Data Genome 2 [D3] or repo data |
| PV | 200 kWp, NL, tilt 35°, azimuth 180°; hourly production from PVGIS TMY (and one measured-year run) | PVGIS API [D1] |
| BESS | 250 kWh / 125 kW, round-trip efficiency 90 %, SoC 10-90 %, 1 cycle/day cap in the base case | assumption |
| EV | 10 × 11 kW AC points, fleet arrival 08:00 ± 1 h, departure 17:00 ± 1 h, 20 kWh/day average demand per vehicle, unidirectional (V2G variant optional where supported) | assumption |
| Grid | 150 kW import limit, 0 kW export variant | assumption |
| Tariffs | T1 flat 0.25 EUR/kWh; T2 NL day-ahead 2025 hourly + fixed adders; T3 = T2 + 12 EUR/kW-month peak charge | ENTSO-E day-ahead [D2] (check licence/terms before publishing) |
| Prices for costs | PV 900 EUR/kWp, BESS 350 EUR/kWh + 150 EUR/kW, 20 y, 5 % discount; identical in all tools | assumption |

**Scenarios**

| ID | Scenario | Question it answers |
|---|---|---|
| S1 | Sizing: choose PV 0-400 kWp, BESS 0-500 kWh minimising NPV under T3 | Planning (D2) |
| S2 | Operation, fixed sizes, perfect foresight, T2 and T3, full year | Optimisation core (D4) |
| S3 | Operation with forecast error: rolling 24 h MPC with forecasts from the tool's own forecaster or a shared seasonal-naive forecast | Control + forecasting (D4, D5) |
| S4 | Sensitivity: price ±20 %, BESS cost ±30 %, load ±10 % | Sensitivity (D2) |
| S5 | Flex event: import cap at 60 kW for 2 h windows on 30 days; zero-export week | Flexibility handling (D6) |
| S6 | 20-year horizon with 2 %/yr battery capacity fade | Multi-year (D3) |

**Applicability** (S = supported by its own documentation, to be confirmed in setup; – = not attempted):

| Tool | S1 | S2 | S3 | S4 | S5 | S6 |
|---|---|---|---|---|---|---|
| ezcross-ems | partial (rule-of-thumb sizing) | yes | yes | partial | partial | no |
| REopt | yes | yes | MPC module [P5] | scripted | partial | yes (analysis years) [INFERENCE] |
| HOMER Pro | yes | yes | – | yes | via Advanced Grid | Multi-Year module [P2] |
| SAM | PV/BESS performance only | yes (dispatch options) | – | parametric [INFERENCE] | – | financial years |
| PyPSA | yes | yes | scripted rolling horizon | scripted | custom constraints [P8] | multi-horizon, scripted |
| oemof-solph | yes (investment objects) | yes | scripted | scripted | constraints | scripted |
| OpenEMS | – | simulator (rule-based) | – | – | – | – |
| EVCC | – | EV leg only | EV leg only | – | – | – |
| EMHASS | – | yes | yes (naive-MPC) | scripted | – | – |

**Gold reference** (written once, not a product under test): a plain `linopy` or Pyomo MILP of RS-1 solved with HiGHS (MIT, 1.9k★ [D4]) at 0.01 % MIP gap; PV energy cross-checked with SAM and PVGIS. All objective values are compared to the gold within tolerance. ezcross-ems' MILP and PyPSA/oemof must agree with the gold before any scoring.

### 2.6 Metrics, measurement protocol and thresholds

Thresholds are proposals [opinion] to be fixed at the pilot (§2.8 W1) before any tool is run.

| Metric | Definition / protocol | Pass / score rule |
|---|---|---|
| Setup time | Stopwatch from "empty machine + docs URL" to first valid S2 result. Includes install, reading, data conversion, modelling. Two testers, median. Record person-minutes and number of blocking errors | 5 ≤ 1 h; 4 ≤ 4 h; 3 ≤ 1 d; 2 ≤ 2 d; 1 > 2 d |
| Result accuracy | (a) PV annual kWh vs SAM; (b) S2 objective vs gold; (c) energy-balance residual max over steps; (d) SoC and power-limit violations | (a) ≤ ±3 %; (b) ≤ 1 % for exact solvers, ≤ 5 % for heuristics/MPC reported separately; (c) ≤ 1e-6 kWh; (d) zero |
| Run time | Wall-clock and peak RSS on a fixed machine (record CPU model), 3 repeats, median; cold and warm cache; S1 and S2 reported separately | report; score relative: fastest = 5, within 2× = 4, within 10× = 3, within 60× = 2, slower = 1 |
| Explainability | Checklist, 1 point each (max 5): per-step reason for charge/discharge; duals or shadow prices; counterfactual/what-if; attribution of savings by source; exportable decision log | score = points |
| Report quality | Blind panel of 3 researchers rates exported results (screenshots with tool names hidden) on 1-5 using a rubric: KPIs present, time-series legibility, baseline comparison, shareability, correctness of units | median of panel |
| Agent help | 10 standard tasks given in natural language (build RS-1 from a description; explain why the battery charged at 03:00; propose BESS size; run S5; compare two runs; detect a unit error in uploaded data; refuse an unsafe setpoint request; etc.). Per task: success 0/1, turns, human edits, number of figures not traceable to a tool output | success rate; hallucination count must be 0 for a score of 5. Tools without an agent: "n/a", not 1 |
| Reproducibility | Re-run from stored config on a clean machine; compare outputs bitwise or within solver tolerance | exact rerun 5; same up to solver tolerance 4; requires manual steps 3; not rerunnable 1 |
| Automation | Can S1-S5 be run unattended (CLI/API) and produce machine-readable output? | yes 5 ... GUI-only 1 |

Do not compare run times across different solvers without recording the solver (HiGHS vs CBC vs commercial); run all open tools with HiGHS where the tool allows [P5][D4].

### 2.7 First-pass matrix, Tier 1 (paper evidence only)

Weights from §2.3. Scores are 1-5. **†** = provisional: based on marketing, doc table of contents, file names, or my inference, not a read specification. Treat † cells as hypotheses to be confirmed in the hands-on phase. ezcross-ems is scored from repo evidence (E3, listed in §1.3) with D11/D12 provisional because they require hands-on measurement.

| ID | Dimension | W | ezcross-ems | REopt | HOMER Pro | SAM | PyPSA | oemof-solph | OpenEMS | EVCC | EMHASS |
|---|---|---|---|---|---|---|---|---|---|---|---|
| D1 | Asset and carrier modelling | 8 | 3 | 4 | 4 | 4 | 5 | 4 | 4 | 2 | 3† |
| D2 | Planning: sizing, scenarios, sensitivity | 10 | 2 | 4 | 5 | 3† | 4 | 4 | 1 | 1 | 1 |
| D3 | Simulation fidelity and horizon | 10 | 3 | 3† | 4 | 5 | 4 | 3 | 2† | 1† | 2† |
| D4 | Optimisation and control methods | 12 | 4 | 3 | 2 | 2† | 4 | 4 | 3† | 2† | 3 |
| D5 | Forecasting | 8 | 4 | 2† | 1 | 1 | 1 | 1 | 2† | 2† | 4 |
| D6 | Tariffs, markets, flexibility | 10 | 2 | 4† | 4 | 4† | 3 | 2† | 3† | 3 | 3† |
| D7 | Integration and data | 8 | 2 | 3 | 2† | 3† | 3 | 2† | 5 | 4 | 4 |
| D8 | Visualisation and reporting | 8 | 4 | 3† | 4 | 3† | 2† | 2† | 3 | 3 | 2† |
| D9 | Explainability, audit, reproducibility | 10 | 4 | 3 | 2† | 3† | 4 | 4 | 3† | 2† | 3† |
| D10 | AI agent / assistance | 6 | 3 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| D11 | Usability and setup | 5 | 3† | 4† | 4† | 4† | 3† | 3† | 2† | 4 | 3 |
| D12 | Openness, licence, cost, maturity | 5 | 2† | 5 | 3 | 5 | 5 | 4 | 4 | 5 | 4 |
| | **Weighted score (1-5)** | 100 | **3.05** | **3.23** | **3.03** | **3.13** | **3.32** | **2.91** | **2.74** | **2.33** | **2.71** |

Reading the matrix:

- The totals span 2.3-3.3 and rest on many † cells; **do not rank products by total**. Use the totals only to order the benchmark workload.
- Best-in-class per dimension in this pass: D1 PyPSA (5); D2 HOMER (5); D3 SAM (5); D4 tie ezcross/PyPSA/oemof (4); D5 ezcross/EMHASS (4); D6 REopt/HOMER/SAM (4); D7 OpenEMS (5); D8 ezcross/HOMER (4); D9 tie ezcross/PyPSA/oemof (4).
- **Gap of ezcross-ems to best-in-class:** D2 −3, D3 −2, D6 −2, D7 −3, D1 −2, D12 −3. **Level or ahead:** D4, D5, D8 (tie), D9 (tie), D10 (only one with a tool-using agent in this set, in a repo-verified but incomplete form: row 61).
- **Sensitivity to weights:** under the Operational pilot profile (§2.3) the weighted scores become ezcross-ems 2.96, REopt 3.18, HOMER Pro 2.84, SAM 3.06, PyPSA 3.10, oemof-solph 2.62, OpenEMS 2.96, EVCC 2.62, EMHASS 2.92. OpenEMS and EMHASS rise relative to oemof-solph and HOMER Pro, so ranks flip. Report per-dimension scores, never a single rank.

#### Evidence per product (first pass)

| Product | Key evidence (access 2026-11-11 unless noted) | Not verified |
|---|---|---|
| **ezcross-ems** | See §1.3 rows with paths. Strong: `E/algorithms/` (MILP, MPC, SAC, PPO, QMIX, hybrid, district/network), forecasting catalogue, SHAP and counterfactual services, audit service, Sankey/heatmap. Weak: rule-of-thumb sizing, no demand charge, no price feed, no notification producer, agent tools limited to experiments. | Run-time, accuracy, setup time (no hands-on). |
| **REopt** | NLR: "optimize the sizing and dispatch of energy systems for buildings, campuses, communities, microgrids" [P4]; `REopt.jl` Apache-2.0 v1.0.1; LP for PV+ElectricStorage, MILP for net-metering, `Generator`, outages; works with HiGHS, Cbc, SCIP, Xpress, CPLEX [P5]; `REopt_API` is "a free, open-source development version … production version lies behind the REopt Web Tool", MILP "recommends an optimally sized mix … estimates NPV … provides a dispatch strategy" [P6]. `src/core` lists `pv.jl`, `electric_tariff.jl`, `urdb.jl`, `electric_heater.jl`, `ashp.jl`, `ghp.jl`, `chp.jl`, `generator.jl`, `wind.jl`, `boiler.jl`, `financial.jl`; `src/` has `mpc`, `outagesim`; **no EV object** in `src/core` [G1, file listing]. REopt web tool update March 2026 adds heat pumps [P4]. | EV modelling [INFERENCE: EV charging must be a fixed load]; non-US tariffs [INFERENCE]; report quality (web tool not opened). |
| **HOMER Pro** | Pricing [P1][P3]. Features table [P2]: time step 1-60 min; up to 20 generators, 10 PV arrays, 10 batteries; sensitivity variables (S) on most inputs; Advanced Grid module: real-time rates, scheduled rates, demand charges, peak shaving, outages; Advanced Storage: degradation, temperature, rate-dependent losses; Multi-Year module; MATLAB link for custom control algorithms; optimisation plot, surface plot, spider plot; "Dispatch strategies: 2"; no forecasting listed. | API/automation; EV; whether the desktop app runs on macOS (not stated in what I read). |
| **SAM** | Performance model runs "simulations to calculate the power system's electrical output", financial model turns output into cash flows; detailed PV model; models PV, battery, wind, CSP, geothermal, marine, biomass, hybrid systems, residential/commercial/PPA financial models; pages "PV Validation", "Battery Storage" [P7]; BSD-3-Clause, release 2026.7.3 [G1]. | Battery dispatch options and parametric/sensitivity tools [INFERENCE from prior knowledge]; Python SDK details. |
| **PyPSA** | "Python framework for optimising and simulating modern power and energy systems", unit commitment, inter-temporal storage, sector coupling [P8]; optimisation via linopy (LP, MILP, QP); custom constraints and dual values accessible via `n.model` [P8]; MIT, v1.4.0 [G1]. | Plotting/report quality; EV modelling effort (needs custom storage/link components). |
| **oemof-solph** | Docs list tutorials "Home PV installation with battery storage", "Load management of a single EV", "District heating portfolio optimization", examples for storage investment, start-up/shutdown costs, minimal/maximal runtime, emission constraint, spreadsheet reader [P9]; v0.6.5 MIT [G1]. | Time-resolution limits, plotting. |
| **OpenEMS** | "modular platform for … monitoring, controlling, and integrating energy storage … renewable energy sources … EV charging stations, heat-pumps, electrolysers, time-of-use electricity tariffs"; Edge (on site), UI, Backend (cloud aggregation); "Fast, PLC-like control"; "wide range of supported devices and protocols"; simulated PV+battery dev environment; Edge/Backend EPL-2.0, UI AGPL-3.0 [P10][P11]. | Forecasting/predictor quality; whether the simulator supports annual runs with price signals. |
| **EVCC** | "Solar surplus charging", "dynamic electricity tariffs", "charging plans and forecasts … cheapest or greenest charging times", controls charger, heat pump and home battery, "works with hundreds of devices", open source [P12]; MIT, v0.319.0 [P13][G1]. | Planning algorithm; MQTT/API details. |
| **EMHASS** | "Linear Programming approach to optimize energy usage … electricity prices, power generation from solar panels, energy storage from batteries"; docs cover forecasts, ML forecaster, ML regressor, thermal model, battery identification, naive-MPC study case [P14]; MIT, v0.18.8 [G1]. | Accuracy of forecasts; EV/V2G modelling. |

### 2.8 Tier 2 and 3 review method

For each Tier 2/3 product fill a one-page **feature sheet** against the 12 dimensions with "Y / partial / no / unknown + URL", no 1-5 score unless evidence ≥ E3. Add three lines: what to copy, what to avoid, relevance to a gap row in §1.3. Re-use [ECA] evidence for the vendors already covered. Tier 2 open-source tools (pandapower, OpenDSS, Calliope, GSy-e, FlexMeasures) get a **smoke test** instead: install, run their canonical example, record setup time and API surface.

### 2.9 Execution plan: effort and timeline

Estimates are mine [opinion], assuming two people (one engineer with Python/Julia, one researcher), hardware: one fixed Apple-silicon or Linux workstation for run times.

| Phase | Weeks | Work | Person-days | Deliverable |
|---|---|---|---|---|
| W0 Prep | 0.5 | Fix rubric, weights, thresholds; confirm ENTSO-E data terms; request HOMER trial or academic licence; create benchmark repo skeleton | 2 | `benchmarks/ems-compare/` README + rubric |
| W1 Data pack + gold | 1 | Build RS-1 data pack (BDG2/PVGIS/ENTSO-E), hash it; write gold MILP in linopy/HiGHS; confirm ezcross-ems MILP matches gold; pilot the metrics on one tool (PyPSA) and calibrate thresholds | 8 | Frozen data pack, gold results, calibrated protocol |
| W2-W4 Hands-on Tier 1 | 3 (parallel, 2 people) | Per tool: setup 0.5-1 d, model RS-1 1-2 d, S1-S5(6) 1-2 d, notes 0.5 d. REopt 3, HOMER 2.5, SAM 3, PyPSA 3, oemof 3, OpenEMS 4 (Java/Docker; S2 only), EVCC 2 (EV leg), EMHASS 3, ezcross-ems 2 | 25.5 | Raw results CSV + logs per tool |
| W4 Agent test suite | 0.5 | Write 10 tasks, run on ezcross-ems and any tool with an assistant; reuse the existing offline agent eval harness if it covers this (the project memory mentions a 20-case D4/D5 eval; I did not re-verify its location) | 2 | Agent scorecard |
| W5 Tier 2/3 desk review + smoke tests | 1 | 12 new Tier 2 sheets × 0.5 d; 4 operational vendors re-scored from [ECA] evidence × 0.25 d; smoke tests for 5 open-source tools × 0.5 d; 8 new Tier 3 sheets × 0.25 d | 12 | Feature sheets |
| W5-W6 Scoring + panel review | 0.5 | Two-scorer rubric pass; blind report-quality panel (3 raters × 1 h) | 3 | Final matrix with E-grades |
| W6 Synthesis | 0.5 | Gap-to-backlog mapping with [ECA] P-numbers; decision record on build-vs-adopt for sizing | 3 | `docs/research/ems-comparison-results.md` + issues |
| **Total** | **≈ 6 weeks** | | **≈ 56** | |

Decision gates: (1) end W1: gold agrees with ezcross-ems MILP and with PyPSA/oemof within tolerance, else stop and fix the benchmark first; (2) end W4: if HOMER licensing/trial blocked, swap in FlexMeasures or Calliope as Tier 1 (decision made by Main); (3) end W6: go/no-go on build-vs-adopt for sizing.

### 2.10 Risks to the plan

| Risk | Effect | Mitigation |
|---|---|---|
| Different problem classes compared as if equal (planning tool vs operational EMS) | Misleading totals | Score only claimed dimensions; per-dimension reporting; scenario applicability table (§2.5) |
| Author bias (we score our own tool) | Inflated ezcross-ems scores | External scorer; same evidence rules; publish cell evidence |
| † cells treated as facts | Wrong build-vs-adopt calls | † stays until E3/E4 evidence exists; hands-on overrides |
| Licence/ToS limits (HOMER trial, ENTSO-E redistribution, SAM/NLR data) | Cannot publish raw data | Publish scores and scripts, not redistributed data; check terms in W0 |
| Tool version drift | Non-reproducible matrix | Pin versions in a lockfile; re-score on major release |
| Solver differences dominate run time | Unfair run-time scores | Use HiGHS everywhere possible; report solver and gap |
| Closed vendors unreachable (Tesla, Fluence) | Gaps in matrix | Mark "insufficient data"; no scores |
| Some pages unreadable (SunSpec, Autobidder, Simulink returned 403 to my fetcher) | Evidence gaps in this pass | Re-fetch via browser in W0 |

---

## 3. Overall ranked recommendation

1. **Do the P0 AI-Act documentation check now** (§1.4): cheap, and it affects what the agent can claim to users from 2 Aug 2026 (Art. 50).
2. **Run Part B Tier 1 with gold reference first** (W0-W1, 10 person-days). Even before the full benchmark it validates ezcross-ems' MILP against an independent formulation, which protects every later claim.
3. **Close the planning-economics gap** (sizing co-optimisation, sensitivity grid, multi-year/degradation, demand charge in the cost model) because HOMER and REopt show that is what labs and consultants compare against.
4. **Keep device protocols out** unless a new ADR changes ADR 0006. If the Rust `emsd` becomes a gateway, MQTT and Modbus first (Rust crates exist), OCPP via EVCC/OpenEMS rather than a new CSMS.
5. **Treat the explainability/audit/algorithm-benchmark stack as the differentiator** and invest in the DA→RT interface and run-level reproducibility to make it hold under the benchmark.

---

## 4. Risks and limits of this research

- Evidence for tier 1 is documentation-level; no product was run. Scores are first-pass.
- The AI Act timing statements rest on one secondary article [R16] dated 2026-10-18 that cites Reg. (EU) 2026/1744; I did not open EUR-Lex.
- ACER Recommendation 01/2025 on a demand-response network code and the EU cybersecurity network code were found as titles/pages but adoption status was not verified [R17][R18].
- SunSpec, Tesla Autobidder, MATLAB/Simulink pages returned HTTP 403; SunSpec and Simulink statements are based on search-result titles only. HOMER's macOS support, API and EV support are unknown.
- The repo evidence is from file listings and targeted greps at commit `4987f48d` with an uncommitted working tree; some features may exist in untracked files.
- GitHub numbers are a snapshot of 2026-11-11.

---

## 5. Open questions for Main

None blocking. Two decisions that change the plan: (a) whether HOMER Pro (academic licence ≥ $750/yr, research-only [P3]) is worth buying versus swapping in FlexMeasures/Calliope; (b) whether the desktop `emsd` is intended to ingest field data (requires a superseding ADR to 0006).

---

## 6. Note on the capability counts

The counts in §0 and §1.3 (Y 21, P 23, N 22, of which 8 OOS) were produced by parsing the status column of the table, not by hand.

---

## 7. Sources

Standards, regulation, protocols (R):

- **[R1]** ISO 50001:2018 Energy management systems, status page (confirmed 2024, Amd 1:2024 climate action): <https://www.iso.org/standard/69426.html>
- **[R2]** EPRI CIM Primer ch. 1: IEC 61970 / 61968 / 62325 scopes and uses: <https://msites.epri.com/rd/research/062333/common-information-model-primer/chapter-1-introduction-to-the-iec-cim>
- **[R3]** IEC SyC Smart Energy, IEC 62351 series overview (RBAC part 8, key mgmt part 9, logging part 14, DER resilience TR 12): <https://syc-se.iec.ch/deliveries/cybersecurity-guidelines/security-standards-and-best-practices/iec-62351/>
- **[R4]** NEN, NEN-EN 50491-12-1:2018 scope (CEM ↔ smart devices; excludes safety, EMC, data security): <https://www.nen.nl/en/nen-en-50491-12-1-2018-en-249150>
- **[R5]** CEN-CENELEC-ETSI Smart Grid Reference Architecture (title only, not read): <https://www.cencenelec.eu/media/CEN-CENELEC/AreasOfWork/CEN-CENELEC_Topics/Smart%20Grids%20and%20Meters/Smart%20Grids/reference_architecture_smartgrids.pdf>
- **[R6]** Open Charge Alliance, OCPP 2.1 now available (23 Jan 2025): <https://openchargealliance.org/ocpp-2-1-is-now-available/>
- **[R7]** Open Charge Alliance, OCPP 2.1 published as IEC 63584-210:2025 (9 Dec 2025): <https://openchargealliance.org/ocpp-2-1-edition-1-is-now-officially-published-by-iec-as-iec-63584-210-2025/>
- **[R8]** OpenADR Alliance, OpenADR 3.1.0 overview (17 Sep 2025): <https://www.openadr.org/index.php?day=17&id=100%3Awhat-you-need-to-know-about-the-latest-version-of-openadr-3-openadr-3-1-0-&month=09&option=com_dailyplanetblog&view=entry&year=2025>
- **[R9]** EEBUS specification library (45 specs, SHIP, SPINE, grid and e-mobility use cases): <https://www.eebus.org/specifications/>
- **[R10]** IEC 61850-7-420:2021 DER information model: <https://webstore.iec.ch/en/publication/34384>
- **[R11]** IEC 61968-5:2020 DER group management interfaces: <https://webstore.iec.ch/en/publication/60069>
- **[R12]** SunSpec Modbus (title only, HTTP 403): <https://sunspec.org/sunspec-modbus/>
- **[R13]** SunSpec IEEE 2030.5 CSIP certification (title only): <https://sunspec.org/ieee-2030-5-csip-certification/>
- **[R14]** OPC Foundation, Unified Architecture landing page: <https://opcfoundation.org/about/opc-technologies/opc-ua/>
- **[R15]** MQTT.org (QoS levels): <https://mqtt.org/>
- **[R16]** Machnacz, The AI Act in Critical Infrastructure after the Digital Omnibus Regulation 2026/1744 (secondary source, 2026-10-18): <https://machnacz.eu/en/infrastruktura-krytyczna/ai-act-in-critical-infrastructure-after-digital-omnibus>
- **[R17]** ACER Recommendation 01/2025, Demand Response Network Code (title only; PDF not decoded): <https://www.acer.europa.eu/sites/default/files/documents/Recommendations/ACER_Recommendation_01-2025_Demand_Response_Network_Code.pdf>
- **[R18]** ACER, Cybersecurity network code for electricity: <https://www.acer.europa.eu/electricity/cybersecurity>
- **[R19]** ISO 50006:2023 EnPIs and energy baselines (search-result title only): <https://www.iso.org/standard/79367.html>
- **[R20]** EN 17267:2020 Energy measurement and monitoring plan (sample PDF, title only): <https://www.normsplash.com/Samples/DIN/188819544/DIN-EN-17267-2020-en.pdf>
- **[R21]** EN ISO 52120-1:2021 BACS contribution to energy performance (title only): <https://i2.saiglobal.com/mpc2v/preview/1049286238522.pdf?nsai_sku=i-s-en-iso-52120-1-2022-lc-2022-1295635_saig_nsai_nsai_3193788&sku=1295635_SAIG_NSAI_NSAI_3193788>
- **[R22]** US DOE, M&V Guidelines: Measurement and Verification for Federal Energy Projects 5.0 (title only; PDF not decoded): <https://www.energy.gov/sites/default/files/2024-10/mv_guide_5_0.pdf>

Products (P):

- **[P1]** HOMER Pro pricing (Standard): <https://homerenergy.com/homer-pro/pricing>
- **[P2]** HOMER Pro features table: <https://homerenergy.com/homer-pro/features>
- **[P3]** HOMER Pro academic pricing (research use only): <https://homerenergy.com/homer-pro/academic-pricing>
- **[P4]** NLR, REopt overview: <https://www.nlr.gov/reopt>
- **[P5]** REopt.jl README and docs: <https://github.com/NatLabRockies/REopt.jl> and <https://natlabrockies.github.io/REopt.jl/stable/>
- **[P6]** REopt_API README: <https://github.com/NatLabRockies/REopt_API>
- **[P7]** SAM: <https://sam.nlr.gov/> and performance models <https://natlabrockies.github.io/SAM/doc/introduction/technology_options.html>
- **[P8]** PyPSA docs home and optimisation guide: <https://docs.pypsa.org/latest/> and <https://docs.pypsa.org/latest/user-guide/network-optimization/>
- **[P9]** oemof-solph docs (tutorials and examples list): <https://oemof-solph.readthedocs.io/en/latest/>
- **[P10]** OpenEMS introduction: <https://openems.github.io/openems.io/openems/latest/introduction.html>
- **[P11]** OpenEMS getting started (simulated PV + battery): <https://openems.github.io/openems.io/openems/latest/gettingstarted.html>
- **[P12]** evcc features: <https://evcc.io/en/>
- **[P13]** evcc repository: <https://github.com/evcc-io/evcc>
- **[P14]** EMHASS docs: <https://emhass.readthedocs.io/en/stable/> and <https://emhass.readthedocs.io/en/stable/intro.html>
- **[P15]** Home Assistant, Home energy management: <https://www.home-assistant.io/docs/energy>
- **[P16]** DIgSILENT PowerFactory functions: <https://www.digsilent.de/en/functions.html>
- **[P17]** ETAP Energy Management System: <https://etap.com/packages/energy-management-system>
- **[P18]** Siemens PSS E version 36: <https://www.siemens.com/en-us/products/pss-software/psse-version-36/>
- **[P19]** NEPLAN V10/360: <https://neplan.ch/neplan-360-an-intranet-and-cloud-solution/>
- **[P20]** Siemens PSS SINCAL electricity modules: <https://www.siemens.com/en-gb/products/pss-software/pss-sincal-electricity/>
- **[P21]** Energy Exemplar PLEXOS: <https://www.energyexemplar.com/plexos>
- **[P22]** pandapower time series simulation: <https://pandapower.readthedocs.io/en/latest/timeseries.html>
- **[P23]** EPRI OpenDSS introduction: <https://opendss.epri.com/>
- **[P24]** Calliope docs: <https://calliope.readthedocs.io/en/latest/>
- **[P25]** EnergyPLAN about page: <https://energyplan.eu/about-energyplan/>
- **[P26]** MathWorks, Peak Shaving with Battery Energy Storage System (title only, HTTP 403): <https://www.mathworks.com/help/simscape-electrical/ug/peak-shaving-bess.html>
- **[P27]** Grid Singularity GSy-e market types: <https://gridsingularity.github.io/gsy-e/market-types/>
- **[P28]** Energy Web, EW-DOS overview: <https://energy-web-foundation.gitbook.io/energy-web-foundation/ew-dos-technology-components-2023/ew-dos-overview>
- **[P29]** Victron VRM Portal manual, introduction: <https://www.victronenergy.com/media/pg/VRM_Portal_manual/en/introduction.html>
- **[P30]** SMA Sunny Portal powered by ennexOS: <https://www.sma.de/en/products/energy-management/sunny-portal>
- **[P31]** Tesla Support, Autobidder (title only, HTTP 403): <https://www.tesla.com/support/energy/tesla-software/autobidder>
- **[P32]** Fluence Mosaic bidding software: <https://fluenceenergy.com/mosaic-intelligent-bidding-software/>
- **[P33]** Enphase, IQ Energy Management: <https://enphase.com/homeowners/iq-energy-management>

Data and tooling (D) and GitHub snapshots (G):

- **[D1]** JRC PVGIS API (non-interactive service): <https://joint-research-centre.ec.europa.eu/photovoltaic-geographical-information-system-pvgis/using-pvgis-5/api-non-interactive-service_en>
- **[D2]** ENTSO-E Transparency Platform RESTful API guide: <https://transparency.entsoe.eu/content/static_content/Static%20content/web%20api/Guide.html>
- **[D3]** Miller et al., Building Data Genome Project 2, Scientific Data: <https://www.nature.com/articles/s41597-020-00712-x>
- **[D4]** HiGHS solver repository (MIT, 1.9k★): <https://github.com/ERGO-Code/HiGHS/>
- **[G1]** GitHub API (`gh api repos/<owner>/<repo>`, 2026-11-11): PyPSA/PyPSA, e2nIEE/pandapower, dss-extensions/DSS-Python, oemof/oemof-solph, calliope-project/calliope, NatLabRockies/{REopt_API, REopt.jl, SAM}, OpenEMS/openems, evcc-io/evcc, home-assistant/core, davidusb-geek/emhass, gridsingularity/gsy-e, FlexMeasures/flexmeasures.
- **[G2]** GitHub search/API 2026-11-11: slowtec/tokio-modbus, bytebeamio/rumqtt, FreeOpcUa/async-opcua, tommymalmqvist/rust-ocpp, csp0924/iec61850-rust.
- **[ECA]** `git show origin/dev:docs/research/ems-competitive-analysis.md` (sections §3-§6, sources S1-S28 there).
