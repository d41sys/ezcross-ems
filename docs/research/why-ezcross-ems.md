# Why build ezcross-ems: the energy case

Date: 2026-11-25. Inputs: [`ems-app-comparison.md`](ems-app-comparison.md) (24 EMS apps), [`ems-landscape.md`](ems-landscape.md) §4 (DigiRES proposal gaps), [`agent-literature-review.md`](agent-literature-review.md), [`../problem-statement.md`](../problem-statement.md).

**Claim.** Energy-flexibility research has no neutral test bed where flexibility methods can be compared fairly across multi-asset, multi-carrier, multi-market settings, under uncertainty, on real demo-site data. Existing EMS are built to operate assets or sell flexibility, not to produce comparable, reproducible evidence. ezcross-ems is that test bed; each feature exists because a specific energy question cannot be answered without it.

Present it as energy research infrastructure that produces energy results, not as software.

## 1. Why existing EMS cannot answer the research questions

| EMS type | Examples | Good at | Why it fails as a research tool |
|---|---|---|---|
| Commercial VPP / trading | Siemens DEMS, GridBeyond, NEMOCS, Kraken, Autobidder, Mosaic | DA/ID/balancing bidding | Unpublished methods; savings claims (e.g. GridBeyond "+95% of perfect foresight") cannot be compared or reproduced |
| Home EMS | gridX, 1KOMMA5°, Tibber, SMA, SolarEdge | dynamic tariffs, residential VPP | Electricity only, one household, black-box optimiser |
| Building / C&I | Siemens Building X, Schneider, JCI, Stem, Energy Toolbase | HVAC and storage control, O&M | One site and asset class; no method comparison |
| Open source | FlexMeasures, OpenEMS, EMHASS, evcc, OpenSTEF | published MILP, LP, GA, ML | Deterministic point forecasts, mostly one carrier, no market products (except FlexMeasures via OpenADR), no shared baselines |
| Planning | HOMER Pro | sizing, tariffs | No forecasting, no real-time operation |

Five energy gaps. The first four are quoted from the DigiRES proposal (lines 174–304, `ems-landscape.md` §4); the fifth is the lab's own evidence.

1. **Asset silos.** EMS "focusing on only a few flexibility assets… hinders its scalability to integrate new types" (lines 176–178). Results from a battery-only EMS do not transfer to heat pumps or EVs.
2. **One carrier at a time.** Forecasting and EMS cover "one energy carrier (electricity, mobility, or heat)" (lines 212–215). A heat-pump shift changes both grid congestion and thermal comfort; no surveyed tool co-optimises both.
3. **No uncertainty.** Open-source schedulers use point forecasts. Deliverable flexibility depends on forecast error; ignoring it causes imbalance and failed activations. DigiRES KER4.2 requires a stochastic Flexibility Region; none of the 24 apps produces one.
4. **One market product per asset.** "Centrica-DSR was designed for clustering BESS units for FCR" (lines 289–294). The open question is how to map pooled flexibility to DA, intraday and aFRR. Commercial platforms do it with closed methods; open-source tools do not do it.
5. **Evidence does not accumulate.** Energy research lags in open code and data, so results cannot be reproduced (Pfenninger et al., 2017, *Energy Policy* 101). The lab shows the same: `.pkl` results, baselines in two versions, studies that cannot be rerun (`problem-statement.md` §2).

## 2. Why each feature, as an energy question

| Feature | Energy question it answers | Why other EMS cannot answer it |
|---|---|---|
| Prebuilt environments from real demo sites (Innova, Befo, Chalmers, OpenThor) | Does a flexibility method generalise across site types, asset mixes and carriers? | Commercial EMS are tied to their own fleets; open-source tools ship no curated real-site datasets |
| DA → RT simulation engine | How much day-ahead flexibility value survives real-time deviations; what is the imbalance volume? | Flexibility value exists only against a committed DA schedule. Lab example: PPO beat baselines on cost but lost on `ImbalanceVolume`; a zero end-of-day SoC penalty let the battery drift (`problem-statement.md` worked example) |
| Fixed baselines + perfect-foresight oracle (BAU, rule-based, Myopic, Expert ex-post) | What share of the theoretical value does a method capture? | Vendor claims use different baselines; "% of oracle captured" is the only measure comparable across sites and tariffs |
| One algorithm interface (MILP, MPC, MARL, PPO, rule-based) | Which method class fits which flexibility problem, at what compute cost? | Commercial methods are closed; each open-source tool implements one method |
| Probabilistic forecasting with a baseline check | Does a forecast beat the operator's DA nomination, and significantly? | Innova: 2025 model beat the nomination by ~490 kWh/h MAE (significant); the 2026 window was not significant (`ems-agent-harness-research.md` §4.3). Without baseline and CI you report a false win |
| Two-level reproducibility (exact re-evaluation; multi-seed statistical) | Is an RL dispatch gain real or seed luck? | Deep RL results vary strongly with seeds (Henderson et al., 2018); interval estimates are needed (Agarwal et al., 2021). No app stores the artefacts to rerun a study |
| Explainable AI | Why did a forecast or schedule commit this flexibility; what would change the decision? | None of the 24 apps gives per-decision attribution. Aggregators and DSOs need reasons before acting; EU AI Act Annex III(2) lists safety components of electricity supply as high-risk |
| AI agent over the platform | "What is the value of battery flexibility at Befo under a dynamic tariff?" answered from solver results, with a rerun or fork of the study | LLMs compute energy costs badly (49% accuracy, He & Jazizadeh 2025), so the agent may only quote tool results, checked in code. Commercial assistants cover O&M, support or building workflows, not flexibility studies |
| Research archive + knowledge base | What has the lab learned about flexibility; which result is the current reference? | No EMS stores studies with assumptions, results and lessons |

## 3. The energy contributions

1. **C1. Multi-asset DA → RT flexibility benchmark on real demo-site data.** KPIs: % of oracle value captured, imbalance volume, constraint violations, battery cycling, compute time. Gap: CityLearn has no market products, Grid2Op covers transmission topology control, ProOPF covers only OPF modelling ([`paper-a-benchmark-plan.md`](paper-a-benchmark-plan.md)).
2. **C2. Evidence on which flexibility methods work under uncertainty.** MILP vs MPC vs RL against fixed baselines, with confidence intervals, across sites and tariffs.
3. **C3. Per-decision explanations of flexibility decisions.** SHAP on RL dispatch policies (`backend/app/services/shap_explainer.py`), counterfactuals on optimisation runs (`counterfactual_service.py`), perturbation-based drivers on forecasts (`backend/app/services/explanations/forecasting_evidence.py`). SHAP for forecasts (TimeSHAP, `explanations/providers/time_shap.py`) is written but not wired: planned.
4. **C4. Solver-grounded agent for energy studies.** The LLM edits constraints, an open MILP solves, every committed schedule is verified, and the agent is scored against oracle savings (`packages/ems-harness`).

Link to DigiRES: O3 and O4 promise forecast accuracy +3%, energy efficiency +12%, flexibility uptake +20% and market revenue +20% over baseline (`CONTEXT.md`). ezcross-ems is where TU/e measures those gains against a fixed baseline before handing validated algorithms to the IoE platform.

## 4. What not to claim

1. **Not a better operational EMS.** No device control (ADR 0006); commercial platforms lead on market bidding.
2. **Missing today:** one DA → RT engine (RT exists only in MetaLearn), cross-carrier co-optimisation (the engine models heat pumps and boilers; joint optimisation not checked), Flexibility Region, market bids, archive tools for the agent.
3. **"Nobody does X" rests on 24 apps and about 30 papers**, a targeted search, not a systematic review. Write "in the surveyed apps and literature".
