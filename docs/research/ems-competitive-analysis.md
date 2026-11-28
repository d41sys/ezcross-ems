# EMS competitive analysis and feature proposals

Issue: [#22](https://github.com/d41sys/ezcross-ems/issues/22). Date of research: 2026-11-10/11. Scope: ten products named in the issue, compared on eight capabilities, then mapped against what `ezcross-ems` actually implements today.

This document **extends** [`ems-landscape.md`](ems-landscape.md). That file already covers the DigiRES consortium baselines (FlexMS, TROEF, Centrica-DSR, Innova-EMS), open-source platforms (FlexMeasures, OpenEMS, EMHASS, OpenSTEF, CityLearn, ...) and the strategic argument for a research EMS. It is not repeated here. This file adds the *feature-level* view of the commercial products named in #22, the gap analysis against the code, and a ranked list of proposed issues.

## 1. Product frame (what we compare against)

ezcross-ems is TU/e's lab EMS: simulation, forecasting, optimisation and energy-flexibility research, plus an archive, knowledge base and an AI agent. It is not a device-connected commercial EMS ([`ems-landscape.md` §1](ems-landscape.md), [`CONTEXT.md`](../../CONTEXT.md)). Consequences for this analysis:

- Features that need **device connectivity** (gateways, Modbus, OCPP, firmware) are out of scope. The landscape doc already records that the IoE layer is API-only. Competitor strengths in this area (gridX gridBox, Kiwigrid gateways, Siemens Connect gateways) are listed for completeness and **not** proposed.
- Features that make results **reproducible, comparable and explainable** are the differentiator; competitors are weak there (see §5).
- A feature is only proposed when it helps research on forecasting, optimisation, flexibility or market mapping, or when it makes the lab tool credible against the DigiRES objectives (O3, O4 in `CONTEXT.md`).

Note: there is no `docs/problem-statement.md` in the repository at this commit. The product framing above comes from `README.md`, `CONTEXT.md` and `ems-landscape.md`. `README.md` is partly stale (it still describes the Phase 1-5 feature list and 36 backend tests); the code was used as the source of truth in §4.

## 2. Method and evidence rules

- Only vendor-published primary pages, data sheets and vendor-hosted case studies were used. All URLs are in §9 with the access date. Marketing copy shows what a vendor *claims*, not what is verified.
- A cell says **unknown** when the sources I could open do not say. "Not documented" is **not** evidence of absence.
- Where a page could not be fetched (JS-only render, 404, PDF without text) and I relied on a search-result snippet, the source list says so.
- Vendor claims with numbers (e.g. "15% of the bill") are quoted as claims and attributed.
- I did not run or test any competitor product.

## 3. Products at a glance

| Product | Category | What it is, per vendor | Sources |
|---|---|---|---|
| **Siemens EnergyIP DEMS** | VPP / DR aggregation (utilities) | "Demand Response and Virtual Power Plant" system: forecasting, scheduling, real-time optimisation, bid preparation, pool control, settlement data (2018 overview). | [S2] |
| **Siemens Navigator / Building X Energy Manager** | Monitoring and analytics (buildings, portfolios) | Navigator combines asset, maintenance and performance data (2019 press release). Building X Energy Manager is the current cloud offer: dashboards, rules, anomaly detection, market data, commanding, per-site subscription. Only the Energy Manager data sheet could be read in full; Navigator detail is from the press summary. | [S1] [S3] |
| **Schneider EcoStruxure Microgrid Advisor** | On-site DER optimisation (C&I microgrids) | Cloud software that collects, forecasts and automatically optimises DERs using predictive algorithms; flyer says AI-driven forecasting and model predictive control. | [S4] [S5] |
| **Schneider EcoStruxure Resource Advisor** | Energy procurement and sustainability data | Enterprise data platform: 400+ data streams, bill validation, procurement/RFP tracking, alarms for performance drift, carbon reporting with emissions library. | [S6] |
| **GridBeyond Point** | Flexibility optimiser / aggregator (C&I, storage) | TouchPoint (site hardware), CentrePoint (cloud AI/ML and trading), ViewPoint (portal). Route-to-market for batteries, DSR, ancillary services. 24/7 operations centre. | [S8] [S9] [S10] |
| **Enersis (gaia)** | Municipal / DSO planning | Swiss SaaS. Digital twin of grid infrastructure, buildings and climate data for grid planning, grid-connection checks, heat planning, CO2 balance. Planning timescale, not dispatch. Name is ambiguous (a Malaysian Enersis Sdn Bhd sells a cloud building EMS; it was not analysed). | [S11] |
| **Kiwigrid KiwiOS / Transactive Grid** | White-label HEMS / PaaS | Energy IoT platform, gateways, white-label "Independent Home", and the Transactive Grid API for dynamic tariffs and grid-signal control. | [S12] [S13] [S14] |
| **gridX XENON** | White-label HEMS / EV charging / flex platform | Connect, Control, Optimize and Flex layers, gridBox gateway, public API with webhooks. | [S15] [S16] [S17] |
| **Tibber** (B2C) | Retail supplier with smart-charging app | GraphQL API (prices incl. quarter-hourly, consumption, production) and a newer Data API for third-party device data. Smart schedules/orchestration are proprietary. | [S18] |
| **Octopus Energy / Kraken Flex** (B2C and platform) | Retail supplier and flex platform | Agile half-hourly dynamic tariff with API, Saving Sessions in flexibility markets, Kraken Flex ML platform for distributed assets, "Flex as a Service" for utilities. | [S19] [S20] [S21] [S22] |
| **Encoord SAInt** | Integrated network planning | Models coupled electricity, gas and thermal networks and markets; strategic and operational planning; has an API. | [S23] |
| **Energy Toolbase** | Solar+storage design and control | ETB Developer (financial modelling), ETB Controller / Acumen AI (dispatch with built-in load and PV forecasting), ETB Monitor. | [S24] [S25] [S26] |
| **HOMER (Pro / Grid)** | Microgrid design and sizing | Simulation, optimisation over equipment combinations, sensitivity analysis; Grid variant has a tariff builder for demand-charge and arbitrage studies. | [S27] [S28] |

## 4. Feature matrix

Legend: **Y** = vendor documents the feature; **P** = partial or indirect; **unk** = not stated in the sources I could read; **n/a** = outside the product's category (it does not claim to do this). Bracketed numbers are sources in §9.

| Product | Forecasting | Optimisation | DR / flex trading | Tariffs | Reporting / ESG | Alarms | API / integrations | Multi-site |
|---|---|---|---|---|---|---|---|---|
| **Siemens EnergyIP DEMS** | Y load + generation, pool availability per market [S2] | Y real-time optimisation and online control [S2] | Y DR events, bid prep, orders, pools for energy, secondary reserve and balancing markets, settlement data [S2] | P market rules in flexible data model; tariff handling unk [S2] | Y reports and settlement data [S2] | P alert from grid control system in use cases; alarm engine unk [S2] | Y "open interfaces", grid-control integration; protocols unk [S2] | Y multi-tenancy, large asset pools, topology pre-aggregation [S2] |
| **Siemens Building X Energy Manager** (Navigator is a listed data connector) | Y 14-day weather, 48 h PV yield forecast; load forecast unk [S1] | n/a monitoring; cloud "commanding" of points [S1] | P day-ahead / intraday / carbon prices at 15 min; no trading [S1] | P market prices as data; tariff modelling unk [S1] | Y scheduled HTML reports, XLSX/CSV export, weather normalisation, regression M&V [S1] | Y energy rules with delays, AI anomaly detection, event management, data quality score [S1] | P connectors (Desigo, Niagara, utilities), user RBAC; public API unk [S1] | Y portfolio intelligence, benchmarking, templates [S1] |
| **Schneider Microgrid Advisor** | Y AI forecasting [S5] | Y MPC / predictive optimisation of DERs [S4] [S5] | unk (page does not list market products) | unk | P savings, earnings, CO2 shown in UI [S4]; report detail unk | unk | unk | unk |
| **Schneider Resource Advisor** | n/a | n/a | n/a (procurement and risk management only) [S6] | Y bill validation, budget vs actual, RFP tracking [S6] | Y carbon reporting, emissions library, sustainability streams [S6] | Y alarms for issues or performance drift [S6] | P "interoperability" with existing EMS; details unk [S6] | Y portfolio and benchmarking [S6] |
| **GridBeyond Point** | Y ML price and solar forecasts, refreshed every 5 min, champion model auto-promoted from a leaderboard (vendor-reported) [S8] [S10] | Y asset-level optimisation with battery warranty / degradation constraints, digital twin per site [S9] [S10] | Y DSR, balancing, ancillary services, energy trading, 9 markets (vendor-reported) [S8] [S10] | P price optimisation; tariff modelling unk | Y role dashboards (Finance, Operations, Energy), energy and carbon reporting, export for board [S8] | P 24/7 operations centre monitors grid events; alarm rules unk [S8] | P hardware-agnostic site connection; cloud-to-cloud with customers; public API unk [S8] [S10] | Y portfolio and cross-site comparison [S8] |
| **Enersis gaia** | unk | n/a (planning scenarios, "Hochlaufszenarien") [S11] | n/a | n/a | Y CO2/GHG accounting, heat planning outputs [S11] | n/a | unk | Y municipality-wide digital twin [S11] |
| **Kiwigrid KiwiOS / TTG** | unk (heuristic levels documented, forecasting unk) | Y tariff-automated control, 5 documented automation levels [S14] | P TTG.vpp "coming soon" (flex units, real-time management); §14a EnWG grid-signal handling [S13] | Y EPEX day-ahead and supplier tariffs via API [S13] [S14] | unk | unk | Y REST API, developer portal, white-label PaaS [S12] [S13] | P gateways per site; fleet management unk |
| **gridX XENON** | P nowcast of available flexibility [S15]; load forecasting unk | Y self-consumption, fuse protection, dynamic tariff and grid-fee optimisation [S15] [S17] | Y pooled batteries/EVs to intraday, day-ahead, imbalance markets via cloud-to-cloud or gateway [S15] | Y tariff config as weekly windows, dynamic prices, API endpoint per system [S17] | P operator dashboard; ESG reporting unk | P diagnostics in operator dashboard; alarm rules unk | Y public API, webhooks, 50 M calls/day (July 2025), developer forum [S16] | Y operator dashboard across fleets, 250k+ assets (vendor-reported) [S15] |
| **Tibber** | unk (smart schedules are proprietary) [S18] | P smart charging; algorithm unk [S18] | P retail dynamic pricing; no aggregator role documented | Y quarter-hourly prices via GraphQL [S18] | unk | unk | Y GraphQL API and OAuth Data API, rate limits and backoff documented [S18] | n/a (household) |
| **Octopus / Kraken Flex** | P ML in Kraken Flex; forecasting detail unk [S21] | Y ML/AI control of batteries, EV chargers, UPS, heating/cooling [S21] | Y Saving Sessions in NESO Demand Flexibility Service; "Flex as a Service" for utilities [S20] [S22] | Y Agile half-hourly prices, daily publish, price cap [S19] | unk | P price alerts (negative prices) to customers [S19] | Y GraphQL API [S19] | unk (customer-facing at national scale; platform fleet management not documented in pages read) |
| **Encoord SAInt** | unk | Y optimisation and physical simulation of coupled electricity/gas/thermal networks (planning) [S23] | P market modelling for planning [S23] | unk | unk | n/a | Y API for automation [S23] | Y network-wide models [S23] |
| **Energy Toolbase** (Controller / Acumen AI) | Y on-the-fly site load and PV forecasts inside the engine [S26] | Y strategies: demand-charge management, arbitrage, stacking, PV self-consumption [S25] | P demand response listed as control mode [S24] | Y interval price data (NEM3, real-time import/export); tariff DB in ETB Developer (vendor FAQ snippet) [S26] | P ETB Monitor and proposal reports; detail unk [S24] | unk | unk | unk |
| **HOMER Pro / Grid** | n/a | Y optimiser over equipment combinations; Grid targets demand charge and arbitrage [S27] [S28] | n/a | Y tariff builder, CSV price strips, combined tariffs, demand rates [S28] | P simulation outputs; ESG unk | n/a | unk | n/a (single-system model) |
| **ezcross-ems (this repo)** | Y see §5.1 | Y see §5.2 | P static market catalogue and eligibility; P2P settlement; no bids, no Flexibility Region (§5.3) | P hourly import/export lists, flat config (§5.4) | P CSV/PNG benchmark export, KPI suite with CO2, EU AI Act report (§5.5) | P degradation check function not wired to notifications (§5.6) | P REST + JWT, CSV/JSON import, Open-Meteo; NGSI-LD ingest returns 501 (§5.7) | P workspaces, environments, LEC and network MILP; no portfolio roll-up (§5.8) |

Reading the matrix: no single product spans all eight columns *and* publishes its methods. Operational EMS vendors (DEMS, GridBeyond, gridX, Kiwigrid) are strong on markets and integrations; monitoring vendors (Siemens Energy Manager, Resource Advisor) are strong on alarms, reporting and portfolios; planning tools (HOMER, SAInt, gaia) are strong on tariffs/sizing and scenario analysis. Only the research code (ezcross-ems) exposes algorithms, benchmarks and explanations.

## 5. Gap analysis against the code

Paths are relative to the repository root. "Not found" means a grep of `backend/app`, `packages/ezcross-engine/ezcross_engine`, `harness/packages` and `frontend` at commit `4987f48d` found nothing; it does not prove absence elsewhere.

### 5.1 Forecasting: ahead of most competitors on method, behind on operations

What exists:
- Model catalogue in `packages/ezcross-engine/ezcross_engine/forecasting/catalog.py`: seasonal naive, Holt-Winters ETS, LightGBM quantile, pretrained TiDE / LSTM / GRU / XGBoost, an `auto` validation-window tournament, and the Innova M1 TiDE pipeline.
- Probabilistic output: `forecasting/forecasters/quantile_gbm.py`, `residual_bands.py`; PV forecast P10/P50/P90 labelled in `backend/app/main.py`.
- Open-Meteo covariates: `backend/app/services/weather/open_meteo.py`.
- Accuracy and drift: `backend/app/services/forecast_accuracy_service.py`, `backend/app/services/monitoring/forecast_drift.py`, daily Celery task `backend/app/tasks/forecast_accuracy_task.py`.
- Scheduled forecasts: `backend/app/services/schedule_service.py`, `backend/app/api/v1/endpoints/schedules.py`.

Gaps vs competitors:
- **No automated champion/challenger promotion.** GridBeyond describes a model leaderboard that promotes the best model automatically and refreshes every five minutes [S10]. We have the `auto` tournament but it runs per request; no retrain, no promotion, no refresh cadence below the daily accuracy task.
- **No market-price forecasting.** Competitors forecast prices (GridBeyond [S9] [S10], Energy Toolbase forecasts load and PV [S26]). The catalogue forecasts load and PV only.
- **No day-ahead price ingestion** (see §5.4), which price forecasts would need.

### 5.2 Optimisation: broader algorithm set than any competitor documents

What exists: `rule_based`, `milp`, `mpc` (rolling horizon), `sac`, `ppo`, `qmix`, `hybrid_milp` (`backend/app/services/optimization/algorithms/`), district and network tiers (`packages/ezcross-engine/ezcross_engine/algorithms/district_milp.py`, `network_milp.py`, `day_ahead_aggregator.py`), selective controller (`services/optimization/selective_control.py`), Pareto, ranking, counterfactuals and rule extraction (`services/optimization/`).

Gaps:
- **Cost model is thin vs commercial controllers.** Energy Toolbase and HOMER Grid model demand charges and strategies such as peak shaving "insurance" SoC [S25] [S28]; GridBeyond models warranty and cell degradation [S9]. In the engine, battery wear is a cycle cap (`ezcross_engine/devices.py`, `max_cycles_per_day`), and `ProblemInputs.tariffs` has only hourly import/export prices (`backend/app/services/optimization/schemas.py`). No demand/capacity charge term was found.
- **Grid limit is a scalar.** `ProblemInputs.grid_limit_kw` is a single number. gridX and Kiwigrid react to grid-operator signals (§14a EnWG, G100) that change the limit over time [S13] [S15].
- **Backend `AlgorithmNameStr`** (`schemas.py`) lists three names while `AlgorithmType` (`models/enums.py`) lists ten; two parallel registries exist (`services/optimization/registry.py` and `ezcross_engine/registry.py`). Not a competitor gap, but it affects any new proposal that adds an algorithm; see issue #19.

### 5.3 DR and flexibility trading: the largest gap, and the core of DigiRES

What exists: market catalogue and a static eligibility check (`backend/app/schemas/market.py`, `MarketServiceType` in `models/enums.py`), scenario revenue projection (`backend/app/services/scenario.py`), a qualitative risk score per market (`services/calculations/risk.py`), a P2P settlement module (`services/optimization/p2p_settlement.py`), and a day-ahead aggregator model (`ezcross_engine/algorithms/day_ahead_aggregator.py`).

Not found: Flexibility Region (KER4.2), bid or flex-offer objects, market-product mapping with activation, imbalance volume/cost against a committed schedule, DR event simulation with a customer baseline. These are exactly what DEMS [S2], GridBeyond [S8], gridX Flex [S15] and Octopus Saving Sessions [S20] cover, and what `CONTEXT.md` defines as the operational flow ("Flexibility Region per EMS", "Committed Schedule", "Deviation", "Imbalance").

### 5.4 Tariffs: functional but flat

What exists: `TariffSchedule` (hourly import/export lists), flat tariffs in `services/config_service.py`, `DatasetCategory.TARIFF`, and `PricingSchedule` in `packages/ezcross-engine/ezcross_engine/data.py`.

Gaps: no structured tariff entity (time windows, seasonal, capacity charge, feed-in rule). gridX defines tariffs as weekly windows plus dynamic prices through an API [S17]; HOMER imports price strips from CSV and combines tariffs [S28]. No price feed adapter (EPEX / ENTSO-E style): Siemens Energy Manager ingests 15-minute day-ahead and intraday prices per bidding zone [S1], Kiwigrid exposes EPEX day-ahead prices through TTG.utility [S13], Tibber and Octopus publish quarter-hourly or half-hourly prices through APIs [S18] [S19]. Nothing equivalent was found in `backend/app`.

### 5.5 Reporting and ESG: exports exist, narrative reporting does not

What exists: KPI suite with CO2 using static country emission factors (`services/calculations/kpi_suite.py`), benchmark CSV/PNG/share-link export (`services/optimization/benchmark_report.py`), EU AI Act compliance report (`services/compliance/compliance_report.py`), CSV/JSON import and export for buildings and assets (`services/import_export.py`).

Gaps: no scheduled report (Siemens Energy Manager [S1]), no role-specific dashboards (GridBeyond [S8]), no weather-normalised KPIs or measurement and verification regression (Siemens [S1]), no time-resolved carbon intensity (static factors only), no baseline-delta view although `CONTEXT.md` states every optimisation result should be reportable as a delta against a baseline.

### 5.6 Alarms: building blocks without a producer

What exists: `Notification` model and endpoints (`backend/app/models/notification.py`, `api/v1/endpoints/notifications.py`, `services/notification_service.py`), `ForecastAccuracyService.check_degradation_alert`, `services/monitoring/forecast_drift.py`.

Gap: nothing creates notifications from system conditions (`NotificationService` is only called from the read/mark-read endpoints; the service's create method has no caller). `ForecastAccuracyService.check_degradation_alert` has no caller at all, including `tasks/forecast_accuracy_task.py`. Siemens offers a rule engine with delays and AI anomaly detection [S1]; Resource Advisor offers drift alarms [S6]. Data quality exists only at upload time (`services/dataset_validation.py`), while Siemens scores data quality continuously [S1].

### 5.7 API and integrations: good REST surface, no real IoE connector

What exists: FastAPI REST with OpenAPI and JWT (`backend/app/main.py`), rate limiting (`backend/app/core/rate_limit.py`), websocket tickets for the agent (`services/agent/ws_ticket.py`), CSV/JSON import, MLflow tracking (`services/mlflow_service.py`).

Gaps:
- `backend/app/main.py` advertises an `ngsi-ld` OpenAPI tag and says `/ngsi-ld/*` is exempt from JWT in its API description, but no NGSI-LD router was found, and `crawl_historical_data` in `services/forecast_task_service.py` raises HTTP 501 ("no provider adapter is configured"). The IoE/NGSI-LD ingestion that KER7 requires is therefore not implemented.
- No outbound webhooks or personal access tokens for machine clients. gridX offers webhooks [S16]; Tibber documents OAuth clients, scopes and rate-limit etiquette [S18].
- No standard market-protocol output (the landscape doc proposes Shapeshifter/USEF UFTP as a candidate bridge).

### 5.8 Multi-site: tenancy exists, fleet view does not

What exists: workspaces with roles, environments of type BUILDING or LEC, LEC and network topologies, multi-building and multi-district MILP (`models/workspace.py`, `models/environment.py`, `models/lec.py`, `ezcross_engine/algorithms/network_milp.py`), comparison runner (`services/comparison_runner.py`).

Gap: no cross-environment KPI roll-up or benchmark. A grep for "portfolio" in backend endpoints finds only market schemas. Siemens [S1], GridBeyond [S8] and Resource Advisor [S6] all sell portfolio comparison as a headline feature.

### 5.9 Where ezcross-ems is already ahead (do not trade away)

- **Algorithm breadth and pluggability** (MILP, MPC, three RL methods, hybrid, district/network tiers) with comparison, ranking, Pareto, counterfactuals and rule extraction. No competitor page I read documents algorithm choice, comparison or reproducibility.
- **Explainability and audit**: SHAP, counterfactuals, EU AI Act report, audit log (`services/shap_explainer.py`, `services/audit_service.py`, `services/explanations/`). GridBeyond mentions agents explaining trends as a roadmap item [S10]; Siemens mentions GenAI for documentation questions only [S1].
- **Agent with allowlisted tools and plan approval** (`services/agent/tool_registry.py`, `harness/`).
- **Study archive**: reproducible Studies, experiments, model registry (`docs/MODEL-REGISTRY.md`).

## 6. Proposals, prioritised

Scoring: **Impact** 1-5 (value for DigiRES objectives O3/O4 and for research use), **Effort** S = 1, M = 3, L = 5 (rough engineer-weeks: S ≤ 1, M 2-4, L > 4). **Priority** = Impact ÷ Effort, rounded; ties broken by dependency order. Impact and effort are my estimates [opinion], not measured.

| # | Proposal | Closes gap | Competitor evidence | Impact | Effort | Priority | Depends on |
|---|---|---|---|---|---|---|---|
| P1 | Alert rules wired to notifications (forecast degradation, data drift, grid-limit breach, failed runs) | §5.6 | Siemens energy rules and anomaly detection [S1]; Resource Advisor drift alarms [S6] | 3 | S (1) | **3.0** | none |
| P2 | Day-ahead price feed adapter (15-minute, per bidding zone), cached, same pattern as Open-Meteo | §5.4 | Siemens market integration [S1]; Kiwigrid TTG.utility [S13]; Tibber/Octopus APIs [S18] [S19] | 4 | S-M (2) | **2.0** | none |
| P3 | Structured tariff entity: time windows, dynamic price series, capacity/demand charge, feed-in; CSV price-strip import; optimiser support for demand charge | §5.2, §5.4 | gridX tariff model [S17]; HOMER tariff builder [S28]; Energy Toolbase demand-charge strategies [S25] | 4 | M (3) | **1.3** | P2 optional |
| P4 | Forecast champion/challenger with scheduled retrain and automatic promotion, plus per-model leaderboard | §5.1 | GridBeyond leaderboard [S10] | 4 | M (3) | **1.3** | existing `auto` tournament, schedules |
| P5 | Baseline-delta and deviation KPIs: committed schedule, deviation, imbalance volume and cost per interval | §5.3, §5.5 | DEMS settlement data [S2]; `CONTEXT.md` flow | 5 | M (3) | **1.7** | none |
| P6 | Conservative Flexibility Region per environment from forecast quantiles and asset limits (KER4.2 first step) | §5.3 | DEMS pool availability forecasting [S2]; gridX flexibility nowcast [S15] | 5 | L (5) | **1.0** | P5, quantile forecasts |
| P7 | Market-product mapping: turn a Flexibility Region into flex offers per product (DA, ID, aFRR, congestion), with eligibility rules from the catalogue | §5.3 | DEMS bid prep [S2]; GridBeyond route-to-market [S8] [S9]; gridX Flex [S15] | 5 | L (5) | **1.0** | P6 |
| P8 | Real NGSI-LD adapter for IoE ingest (replace the 501) with contract tests against a mock broker | §5.7 | gridX/Kiwigrid API-first integration [S13] [S16] | 5 | M-L (4) | **1.3** | none; needs IoE endpoint spec from WP4 |
| P9 | Outbound webhooks and personal access tokens for machine clients | §5.7 | gridX webhooks [S16]; Tibber OAuth/rate-limit docs [S18] | 3 | M (3) | **1.0** | none |
| P10 | Run and study reports: scheduled/on-demand HTML/PDF/XLSX, role presets (research, business), delta vs baseline | §5.5 | Siemens scheduled reports [S1]; GridBeyond role dashboards [S8] | 3 | M (3) | **1.0** | P5 |
| P11 | Time-resolved grid carbon intensity in the KPI suite (replace static country factors; keep as fallback) | §5.5 | Resource Advisor emissions library [S6]; Microgrid Advisor shows CO2 [S4] | 2 | S-M (2) | **1.0** | P2 pattern |
| P12 | Time-varying grid connection limit input (connection and DSO signal profiles), including zero-export windows | §5.2 | §14a EnWG / G100 handling at gridX and Kiwigrid [S13] [S15] | 3 | S-M (2) | **1.5** | none |
| P13 | Battery degradation cost in dispatch (throughput cost and warranty cycles) | §5.2 | GridBeyond asset-level warranty and degradation constraints [S9] | 3 | M (3) | **1.0** | P3 optional |
| P14 | Portfolio view: cross-environment KPI roll-up and benchmark per workspace | §5.8 | Siemens Portfolio Intelligence [S1]; ViewPoint comparison [S8] | 3 | M (3) | **1.0** | P5 helps |
| P15 | Capacity sweep with sensitivity grid on top of existing sizing and sensitivity modules | §5.2 | HOMER simulate-optimise-sensitivity [S27] | 2 | M (3) | **0.7** | P3 |
| P16 | Day-ahead market price forecasting model family (catalogue entry plus evaluation) | §5.1 | GridBeyond price forecasting [S9] [S10] | 3 | M (3) | **1.0** | P2 |
| P17 | Weather-normalised KPIs and regression-based measurement and verification | §5.5 | Siemens weather normalisation and regression [S1] | 2 | S-M (2) | **1.0** | none |
| P18 | Continuous data-quality score on stored time series (gaps, spikes, stuck sensors) feeding P1 | §5.6 | Siemens data quality management [S1] | 2 | S (1) | **2.0** | P1 |
| P19 | DR event simulator with customer-baseline methods and event payout accounting | §5.3 | DEMS event wizard [S2]; Octopus Saving Sessions [S20] | 3 | M (3) | **1.0** | P5 |

### 6.1 Recommended order

1. **Quick wins (S effort, no dependencies):** P1, P18, P2, P12.
2. **Foundation for the DigiRES operational flow:** P5, then P3, P4.
3. **KER4/KER8 research core:** P6, then P7 (largest effort, highest research value).
4. **Integration:** P8 as soon as the WP4 NGSI-LD contract is fixed; P9 afterwards.
5. **Polish:** P10, P11, P14, P13, P16, P17, P19, P15.

Dependencies to flag: P7 needs P6; P6 needs P5 and quantile forecasts; P8 needs an interface agreement with WP4 (TU/e IoE team).

### 6.2 Proposed issue titles (not created)

Following the repository's Conventional Commit naming (`<type>(<scope>): <summary>`). The issue ids are placeholders.

- P1 `feat(alerts): rule-based alerts wired to notifications (forecast degradation, drift, grid-limit breach, failed runs)`
- P2 `feat(data): day-ahead price feed adapter with 15-minute resolution and cache`
- P3 `feat(tariffs): structured tariff model with time windows, dynamic prices and demand charge`
- P4 `feat(forecasting): champion/challenger retrain with automatic promotion and leaderboard`
- P5 `feat(kpi): baseline-delta, deviation and imbalance KPIs against a committed schedule`
- P6 `feat(flex): conservative Flexibility Region per environment from forecast quantiles`
- P7 `feat(market): map Flexibility Regions to market products and generate flex offers`
- P8 `feat(ioe): NGSI-LD adapter replacing the 501 historical crawl`
- P9 `feat(api): outbound webhooks and personal access tokens`
- P10 `feat(reports): scheduled and on-demand run and study reports (HTML/PDF/XLSX)`
- P11 `feat(kpi): time-resolved grid carbon intensity`
- P12 `feat(optimization): time-varying grid connection limit and zero-export windows`
- P13 `feat(optimization): battery degradation cost and warranty-aware dispatch`
- P14 `feat(dashboard): portfolio roll-up and benchmark across environments`
- P15 `feat(sizing): capacity sweep with sensitivity grid`
- P16 `feat(forecasting): day-ahead price forecasting models`
- P17 `feat(kpi): weather-normalised KPIs and regression M&V`
- P18 `feat(data): continuous data-quality score for stored time series`
- P19 `feat(flex): demand-response event simulator with customer baseline methods`

## 7. Non-goals (explicitly not proposed)

- Device drivers, gateways, Modbus/OCPP stacks, firmware: competitors lead here (gridX gridBox [S15], Kiwigrid gateways [S12], Siemens Connect gateways [S1], GridBeyond TouchPoint [S8]); DigiRES keeps the IoE layer API-only (`ems-landscape.md` §4, Gap 5).
- A 24/7 operations centre or trading desk (GridBeyond [S8] [S9]).
- Utility billing, bill validation and procurement management (Resource Advisor [S6]).
- Consumer apps, installer tools, white-label branding (gridX, Kiwigrid, Tibber, Octopus).
- Long-range network planning and gas/heat network modelling (Encoord SAInt [S23], Enersis gaia [S11]). Network MILP in the engine covers dispatch-level constraints only.

## 8. Unknowns and follow-ups

- **Siemens Navigator** feature detail was not readable on public pages; the 2019 press release only gives positioning. EnergyIP DEMS evidence is a 2018 PDF and may be out of date.
- **Schneider Microgrid Advisor** page lists no market products, alarms or API details; the IEC microgrid manual and handout PDFs did not yield text. Marked unknown.
- **Kiwigrid** forecasting, reporting and alarms: not stated in the pages read.
- **Tibber** and **Octopus** are retailers; only API and tariff facts were collected. Octopus Flex as a Service page returned an empty body, so only its title and search snippet were seen [S22].
- **Energy Toolbase** API, alarms and multi-site: unknown; the Acumen EMS datasheet PDF could not be decoded.
- **HOMER Grid** product documentation URL returned 404; claims about demand charge and arbitrage rest on the search snippet and the knowledge-base article [S28].
- **ENTSO-E / EPEX data licensing** was not researched; P2 needs a licence and rate-limit check before implementation.
- **Vendor-reported numbers** (e.g. 15% of energy bill, 250k assets) are marketing claims and were not verified.

## 9. Sources

All accessed 2026-11-10/11. "Snippet" means only the search-result excerpt was available.

- **[S1]** Siemens, *Building X Energy Manager data sheet* (rev. 2026-11-01): <https://www.siemens.com/buildingx/data-sheet/energy-manager>
- **[S2]** Siemens, *EnergyIP DEMS: Demand Response and Virtual Power Plant overview* (2018): <https://assets.new.siemens.com/siemens/assets/api/uuid:7a766412b71408b4d81c5caf8dd96787a67f5ca6/dems-learn-more.pdf>
- **[S3]** Siemens, *Siemens is raising the bar in facility optimization with Navigator* (press release, 2019; snippet): <https://press.siemens.com/global/en/pressrelease/siemens-raising-bar-facility-optimization-navigator>
- **[S4]** Schneider Electric, *EcoStruxure Microgrid Advisor* product page: <https://www.se.com/us/en/work/products/explore/ecostruxure-microgrid-advisor>
- **[S5]** Schneider Electric, *EcoStruxure Microgrid Advisor Flyer*, v1.2, 30 Mar 2026 (description text only): <https://www.se.com/us/en/download/document/998-20080341/>
- **[S6]** Schneider Electric, *EcoStruxure Resource Advisor*: <https://www.se.com/ww/en/work/services/se-advisory-services/intelligent-software/resource-advisor>
- **[S7]** Schneider Electric, *Microgrid digital application (IEC)* manual (snippet only; PDF not decodable): <https://www.productinfo.schneider-electric.com/esxp_digital_apps_iec/mg/English/ESXP2GE020EN-05_Microgrid.pdf>
- **[S8]** GridBeyond, *Our technology (Point: TouchPoint, CentrePoint, ViewPoint)*: <https://gridbeyond.com/our-technology>
- **[S9]** GridBeyond, *ViewPoint trading optimisation and recommendation engine*: <https://gridbeyond.com/technology/viewpoint>
- **[S10]** Microsoft, *GridBeyond helps turn energy flexibility into revenue and savings using Azure AI* (customer story, 27 Aug 2026; vendor-hosted, claims by GridBeyond staff): <https://www.microsoft.com/en/customers/story/27136-gridbeyond-azure>
- **[S11]** enersis (Switzerland), *Digitale Energiewende-Lösungen (gaia)*: <https://www.enersis.ch/loesungen> and <https://www.enersis.ch/>
- **[S12]** Kiwigrid, *Products*: <https://kiwigrid.com/en/products>
- **[S13]** Kiwigrid, *The Transactive Grid*: <https://kiwigrid.com/en/products/the-transactive-grid>
- **[S14]** Kiwigrid, *5 levels of autonomous optimization of energy management*: <https://kiwigrid.com/en/article/kiwigrids-5-levels-of-autonomous-optimization-of-energy-management>
- **[S15]** gridX, *XENON product*: <https://www.gridx.ai/product>
- **[S16]** gridX, *Energy API*: <https://www.gridx.ai/platform/api>
- **[S17]** gridX Help Center, *Electricity Tariffs for Time-of-Use Optimization*: <https://support.gridx.ai/en/articles/590095-electricity-tariffs-for-time-of-use-optimization>
- **[S18]** Tibber, *Developer docs* and *Data API FAQ*: <https://developer.tibber.com/> and <https://data-api.tibber.com/docs/further-reading/faq>
- **[S19]** Octopus Energy, *Agile Octopus*: <https://octopus.energy/smart/agile/>; GraphQL endpoint listed at <https://api.octopus.energy/v1/graphql/> (search result only)
- **[S20]** Octopus Energy, *Saving Sessions*: <https://octopus.energy/saving-sessions>
- **[S21]** Octopus Energy Group, *Kraken Flex*: <https://octopusenergy.group/kraken-flex>
- **[S22]** Octopus Energy US, *Flex as a Service* (title and snippet only): <https://octopusenergy.com/faas>
- **[S23]** encoord, *SAInt integrated systems modeling platform*: <https://www.encoord.com/solutions/saint>
- **[S24]** Energy Toolbase, *ETB Controller*: <https://www.energytoolbase.com/solutions/acumen-ems>
- **[S25]** Energy Toolbase Help Center, *Acumen AI Strategies*: <https://help.energytoolbase.com/hc/en-us/articles/18504071905172-Acumen-AI-Strategies>
- **[S26]** Energy Toolbase Help Center, *What is ETB Controller with Acumen AI?*: <https://help.energytoolbase.com/hc/en-us/articles/18768451400212-What-is-ETB-Controller-with-Acumen-AI>; tariff database claim from the *ETB Developer FAQ* snippet: <http://energytoolbase.com/faqs/etb-developer>
- **[S27]** HOMER Energy (UL Solutions), *HOMER Pro*: <https://homerenergy.com/homer-pro>
- **[S28]** HOMER Energy, *HOMER Grid utility tariff component* (knowledge base): <https://homerenergy.com/docs/knowledgebase/article/homer-grid-utility-tariff-component>; HOMER Grid scope (demand charge reduction, arbitrage) from the search snippet of <https://homerenergy.com/products/grid/docs/latest> (page 404 at access time)
