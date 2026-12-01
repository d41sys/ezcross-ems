# EMS apps compared on energy criteria

Date: 2026-11-23. Scope: 24 energy management apps in four segments, plus ezcross-ems. Extends [`ems-competitive-analysis.md`](ems-competitive-analysis.md) (feature view of 13 products, 2026-11-10) and [`ems-landscape.md`](ems-landscape.md) (consortium platforms).

Method: four parallel desk-research passes over vendor pages, data sheets, help centres, GitHub READMEs and docs, all accessed 2026-11-23. Vendor statements are claims, not tests; nothing was run. "—" means "not found in the sources opened", not "absent". The ezcross row comes from this repo's code.

## 1. Bottom line

1. **AI assistants are spreading, but they sit next to the EMS, not inside its decisions.** Stem Sage answers O&M questions, JCI OBI runs approved building workflows, Siemens "Ask Building X" answers technical questions, Schneider's copilot sits on the sustainability data platform, Kraken's agents do customer service, Tibber and gridX run support bots. Only SolarEdge Sera (vendor claim) and the Tesla Home app (residential, secondary source) say they explain energy decisions to the user; evcc has an experimental LLM plan explainer.
2. **No product offers per-decision attribution** (SHAP or similar) for a forecast or a schedule. The best explanations are a "why" tile (gridX), constraint feedback (FlexMeasures), global feature importance at training time (OpenSTEF) and FAQ text (1KOMMA5°, Tibber). ezcross is the only one found with per-decision attribution: SHAP on RL dispatch policies (`shap_explainer.py`), counterfactuals on optimisation runs, and perturbation-based driver ranking on experiment forecasts (`explanations/forecasting_evidence.py`; the TimeSHAP adapter exists but nothing calls it).
3. **Only open-source tools publish their algorithms**: FlexMeasures (MILP), EMHASS (LP/MILP), OpenEMS (genetic algorithm), OpenSTEF (ML forecasting). Every commercial optimiser is unpublished.
4. **Markets are where ezcross is furthest behind.** VPP and trading platforms (Siemens DEMS, GridBeyond, NEMOCS, Kraken, Autobidder, Mosaic, Stem) bid into day-ahead, intraday, balancing and FCR markets; ezcross has a market catalogue and P2P settlement, but no bids.
5. **None is a research platform.** No product combines fixed baselines, reproducible runs, a study archive and an agent over them. HOMER Pro (academic licence) is the closest research tool, but has no forecasting and no agent.

## 2. Comparison matrix

✓ = has it · ◐ = partial or vendor claim only · — = not found. Labels are short; evidence is in §5.

### 2.1 Open source

| App | Data | Algorithms | Forecast | Schedule | Market & tariff | Report (AI agent) | Explainable AI | UI & visuals | Openness |
|---|---|---|---|---|---|---|---|---|---|
| FlexMeasures | ✓ API, ENTSO-E, OpenADR | ✓ MILP, published | ✓ LightGBM (Darts) | ✓ API-triggered, rolling | ◐ prices, peak, OpenADR | ◐ cost reports, agent API | ◐ constraint feedback | ✓ web UI, Swagger | ✓ Apache-2.0 |
| OpenEMS | ✓ Modbus, MQTT, tariffs | ✓ GA + rules, in code | ✓ LSTM, similar-day | ◐ 24 h × 15 min | ◐ ToU, §14a, FFR | — | — | ✓ web/mobile, APIs | ✓ EPL-2.0 / AGPL |
| EMHASS | ✓ HA sensors, weather | ✓ LP/MILP, published | ✓ PV + ML load | ✓ day-ahead + MPC | ◐ dynamic price lists | — | — | ✓ web UI, REST | ✓ MIT |
| evcc | ✓ 100+ devices | ◐ rules + exp. MILP | ◐ external forecasts | ✓ plans, ~48 h | ✓ dynamic, §14a | ◐ MCP server (exp.) | ◐ LLM explains plan (exp.) | ✓ web UI, apps | ◐ MIT + sponsor token |
| Home Assistant Energy | ✓ any HA meter | — monitoring only | ◐ PV overlay | — | ◐ price tracking | ◐ generic LLM | — | ✓ energy dashboard | ✓ Apache-2.0 |
| OpenSTEF | ◐ user dataframes | ✓ ML, published | ✓ P10–P90, 15 min–7 d | — | ◐ price as input | — | ◐ feature importance | ◐ library + MLflow | ✓ MPL-2.0 |

### 2.2 VPP and trading

| App | Data | Algorithms | Forecast | Schedule | Market & tariff | Report (AI agent) | Explainable AI | UI & visuals | Openness |
|---|---|---|---|---|---|---|---|---|---|
| Siemens EnergyIP DEMS | ✓ weather, exchange, IEC 104 | ◐ online opt., unpublished | ✓ load + generation | ✓ DA/ID + ≤1-min control | ✓ DA, ID, reserves, DR | — | — | ◐ web portal | ◐ proprietary SaaS |
| GridBeyond Point | ✓ 70+ data sources | ◐ ML + solvers | ✓ 5-min price + PV | ✓ real-time trading | ✓ DSR, balancing, wholesale | ◐ agents on roadmap | ◐ "transparency" claim | ✓ ViewPoint portal | ◐ proprietary |
| Next Kraftwerke NEMOCS | ✓ OPC, Modbus, IEC 104 | ◐ unpublished | ◐ PV forecast | ✓ DA/ID, 15-min | ✓ EPEX, balancing, DR | — | — | ✓ control centre, API | ◐ SaaS |
| Kraken Flex | ✓ 60+ OEMs | ◐ "AI engine" | ◐ AI forecasts | ✓ per home + trading | ✓ wholesale, BM, DFS | ◐ agents for service, not flex | — | ✓ portfolio view | ◐ licensed |
| Tesla Autobidder | ◐ market APIs, Megapack | ◐ ML + optimisation | ✓ price forecast | ✓ real-time bid + dispatch | ✓ wholesale + FCAS | ◐ Tesla Home only | ◐ Tesla Home only | ◐ Powerhub (unverified) | ◐ closed, hardware-coupled |
| Fluence Mosaic | ◐ market, weather, load | ✓ ML forecast + OR | ✓ probabilistic 5-min | ✓ DA/RT bids, 15-min | ◐ ISO wholesale only | — | ◐ "explainable bids" claim | ✓ simulation, override | ◐ proprietary |

### 2.3 Home and residential platforms

| App | Data | Algorithms | Forecast | Schedule | Market & tariff | Report (AI agent) | Explainable AI | UI & visuals | Openness |
|---|---|---|---|---|---|---|---|---|---|
| gridX XENON | ✓ 55+ OEMs | ◐ rules + optimiser | ◐ PV / load | ◐ 15-min HEMS | ✓ ToU, grid fee, flex | ◐ support agent | ✓ Decision Tile "why" | ✓ operator, installer, app | ◐ API, proprietary |
| Kiwigrid KiwiOS | ✓ 290k devices, EEBUS | ◐ linear optimisation | ◐ ML (pilot) | ◐ DA-based, rolling | ◐ DA, §14a, VPP later | ◐ Matua (pilot) | — | ✓ white-label app | ◐ pay-per-use API |
| 1KOMMA5° Heartbeat AI | ✓ meter, weather, EPEX | ◐ 24-h cost plan | ◐ price, PV, load | ✓ DA + ID, 5-min re-plan | ✓ dynamic, FCR-D, VPP | — | ◐ plan screen, FAQ | ✓ app | — proprietary, €14.99/mo |
| Tibber | ◐ Pulse, cars, chargers | ◐ price-based + ML | ◐ 7-day price outlook | ✓ per-session plan | ✓ dynamic tariff + VPP | ◐ support chatbot | ◐ rationale in help text | ✓ app | ◐ GraphQL API |
| SMA Home Manager / ennexOS | ✓ EEBUS, SEMP, Modbus | ◐ "self-learning" | ◐ 48-h weather + load | ◐ 48-h plan | ◐ DA, §14a, VPP-ready | — | — | ✓ Sunny Portal + app | ◐ APIs, proprietary |
| SolarEdge ONE + Sera | ◐ inverter, tariffs | ◐ "AI" 24-h plan | ◐ demand + PV | ✓ 24-h plan | ◐ ToU, dynamic, VPP | ✓ Sera (vendor) | ✓ "what and why" (vendor) | ✓ mySolarEdge app | ◐ paid API |

### 2.4 Building, C&I and planning

| App | Data | Algorithms | Forecast | Schedule | Market & tariff | Report (AI agent) | Explainable AI | UI & visuals | Openness |
|---|---|---|---|---|---|---|---|---|---|
| Siemens Building X | ✓ BMS, meters, EU prices | ◐ ML anomaly, Comfort AI | ◐ 14-d weather, 48-h PV | ◐ Comfort AI, 15-min | ◐ price data only | ◐ Ask BX, fault agent | ◐ fault causes only | ✓ dashboards, APIs | ◐ SaaS per site |
| Schneider Microgrid Advisor | ✓ DER, tariff, weather | ✓ MPC (vendor, 2020) | ✓ load / PV / price | ✓ DER control orders | ◐ tariff, DR | ◐ copilot on Resource Advisor only | — | ✓ web + SCADA HMI | ◐ SaaS |
| JCI OpenBlue | ✓ BACnet, Modbus, MQTT | ◐ AI setpoint control | ◐ HVAC load | ✓ 15-min real-time | ◐ rates, DR | ✓ OBI agent, human approval | ◐ rationale text | ✓ dashboards + chat | ◐ GraphQL API |
| Energy Toolbase Acumen | ◐ load, PV, tariff | ◐ forecast + optimisation | ✓ 24 h × 15 min, ML | ✓ rolling 24 h | ◐ tariff, DR | — | ◐ strategy level | ✓ ETB Monitor | ◐ no price / API |
| Stem PowerTrack | ✓ 155 OEMs | ◐ value stacking | ◐ unspecified | ✓ RT + DA SoC | ✓ wholesale, FCR, capacity | ✓ Sage LLM (O&M) | ◐ O&M rationale | ✓ dashboards, REST | ◐ open APIs |
| HOMER Pro | ◐ time series | ✓ derivative-free opt. | — | ◐ simulated only | ◐ tariffs | — | — | ◐ desktop GUI | ◐ $1,575+/yr, academic |

### 2.5 ezcross-ems (this repo)

| App | Data | Algorithms | Forecast | Schedule | Market & tariff | Report (AI agent) | Explainable AI | UI & visuals | Openness |
|---|---|---|---|---|---|---|---|---|---|
| ezcross-ems | ✓ Innova, Open-Meteo, CSV | ✓ MILP, MPC, QMIX, PPO | ✓ TiDE, LightGBM, P10–P90 | ◐ DA engine, RT env | ◐ catalogue, P2P, no bids | ◐ forecasting agent | ✓ SHAP (RL dispatch), counterfactuals, forecast perturbation | ✓ run + compare dashboards | ◐ open-source scope undecided |

Code: `packages/ezcross-engine/ezcross_engine/algorithms/`, `packages/metalearn/` (PPO, real-time env), `ezcross_engine/forecasting/catalog.py`, `backend/app/services/shap_explainer.py`, `counterfactual_service.py`, `optimization/p2p_settlement.py`, `harness/packages/ezc-harness/`, `frontend/app/(dashboard)/optimization/compare`. Open-source scope: the lab's problem statement (not published) §4.

## 3. The two AI criteria in detail

| App | What the AI assistant does | Explains energy decisions? |
|---|---|---|
| Stem PowerTrack Sage | LLM Q&A over plant data, O&M summaries | O&M only ("dispatch a technician because…") |
| JCI OpenBlue OBI | Insights, recommendations, runs approved workflows | rationale text, no attribution |
| Siemens Ask Building X | GenAI technical Q&A; Fault Triage Agent | fault causes only |
| Schneider Resource Advisor Copilot / Sera | LLM over sustainability data | not for Microgrid Advisor dispatch |
| SolarEdge Sera | acts on the home system, reports "what and why" | yes (vendor claim, method not described) |
| Tesla Home (not Autobidder) | summarises what the system does and why | yes (secondary source) |
| evcc | MCP server lets an LLM read/control; LLM explains optimiser plan | experimental |
| Kraken | customer-service agents | no flex explanation found |
| Kiwigrid Matua | pilot assistant for consumption questions | not found |
| GridBeyond | agents announced (roadmap) | "transparency" claim |
| **ezcross-ems** | forecasting agent: numbers only from tools, checked in code (`claim-check`) | SHAP on RL dispatch, counterfactuals on optimisation, perturbation drivers on forecasts |

## 4. Where ezcross stands

| | Have | Gap vs apps | Next step |
|---|---|---|---|
| Ahead | In-repo, inspectable, swappable algorithms (MILP, MPC, MARL, RL); probabilistic forecasting; per-decision attribution (SHAP on RL dispatch, counterfactuals, forecast perturbation); agent with code-checked numbers | — | Keep; this is the research niche |
| Level | Dashboards and run comparison; weather and CSV data | No live device integrations (out of scope, ADR 0006) | None |
| Behind | Day-ahead engine; RT environment only in MetaLearn | One DA → RT engine (Siemens DEMS, NEMOCS, Mosaic, Stem do DA + RT) | the lab's problem statement (not published) §2 item 1 |
| Behind | Market catalogue, P2P settlement | No bids, no balancing/FCR, no Flexibility Region (`ems-competitive-analysis.md` §5.3) | DigiRES KER4 work, to be decided |
| Missing | Forecasting agent only | No agent over study archive; no reports from runs | Archive tools (problem statement §2 gap table) |

## 5. Evidence and caveats

- Full per-app tables with quotes and URLs: [`sources/ems-apps-2026-11-23.md`](sources/ems-apps-2026-11-23.md).
- Siemens DEMS sources are 2012–2020 and NEMOCS ~2020; "—" for AI there means "not in old sources".
- tesla.com returned HTTP 403; Tesla cells come from Electrek, IEEE vTools and Modo.
- Schneider MPC and ML claims come from a 2020 vendor interview.
- Not verified whether Sera, Matua or the gridX support agent are LLM-based.
- evcc optimizer and its LLM explainer are experimental and informational only.
- Stem sold the Athena IP to Voltus on 2026-11-16; PowerTrack Optimizer's future is unclear.
