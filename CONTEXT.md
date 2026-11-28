# DigiRES Domain Context

DigiRES (*Digital integration of multi-energy flexibility assets in Regional Energy Systems*, CETPartnership Joint Call 2023, proposal CETP-2023-00493, coordinator TU/e — Phuong H. Nguyen) builds a **Flexibility-as-a-Service (FaaS)** platform: it connects multi-energy flexibility assets through an **Internet-of-Energy (IoE)** platform and allocates their flexibility optimally to accessible market services (day-ahead, intraday, balancing, congestion management) at building, neighbourhood and district scale, in day-ahead and near-real-time horizons.

This repository (Ezcross EMS) implements the software side of that platform: the AI-driven multi-EMS (forecasting + optimisation), the FaaS planning UI, and the data/asset model. Source: full project proposal (`CETP_JC2023_FULL PROPOSAL PROJECT-DESCRIPTION`, TU/e).

## Project Frame

### Overarching goal
Enable FaaS: integrate heterogeneous multi-energy flexibility assets (BESS, PV, EV chargers, heat pumps, thermal storage, CHP, P2X) and allocate them to market products, while respecting local user preferences, regional network constraints and asset-owner privacy. FaaS is not one-size-fits-all; it must be tailorable to each regional context (NL, SE, BE).

### Objectives and target KPIs
| # | Objective | Software-relevant KPIs |
|---|---|---|
| O1 | User-centric financial models and business propositions for FaaS | Payback time −10%; FaaS revenue +20% |
| O2 | Step-by-step FaaS guide for public/private sectors and SMEs | Stakeholder engagement and satisfaction ≥ 90% |
| O3 | Context-aware decentralised prediction and management of multi-energy flexibility across spatial (building → district) and temporal (day-ahead → real-time) scales | Forecast accuracy +3% while preserving privacy; energy efficiency +12% via cross-carrier co-optimisation and less curtailment; flexibility uptake +20%; CO₂ −15% |
| O4 | IoE-based multi-EMS pooling assets across carriers to join flexibility markets, optimising home energy use and dynamic grid tariffs | ≥ 5 connected asset types; self-utilisation +30%; flexibility-market revenue +20% over baseline |
| O5 | Validate in real demos in ≥ 3 member states | Replicability/scalability ≥ 75%; self-consumption and RES penetration +10%; peak demand −15%; grid demand −10% |

All "+X%" targets are measured **against a baseline scenario** (conventional VPP/BRP operation or no-flexibility operation). Every optimisation result shown in the app should therefore be reportable as a delta versus a baseline.

### Key Exploitable Results (KERs) touched by this codebase
- **KER4 — AI-driven multi-EMS** (CTH, TU/e, Centrica; TRL 4→7). Evolves **FlexMS** (from FLEXGRID). KER4.1 market analysis and product design; KER4.2 flexibility aggregation with semi/self-learning AI, producing a stochastic **Flexibility Region** across multiple EMSs; KER4.3 multi-EMS platform.
- **KER5 — Forecasting tools** (KUL, Centrica, EAB). Evolves **FlexCast** (federated-learning forecasting from PrivateFlex/SNIPPET); open-source.
- **KER6 — Uncertainty quantification** for flexibility services: merges forecast uncertainty with user-behaviour unpredictability.
- **KER7 — Interoperability and data models** (NGSI-LD, common data models); platform builds on the **TROEF** digital-twin EMS, Innova-EMS and Centrica-DSR.
- **KER8 — Layered market structure**: maps pooled flexibility to market products (e.g. intraday, aFRR) via a reformulated, partially observable OPF solved with semi/self-learning AI, in day-ahead and near-real-time settings.
- KER1–3 (business/financial models, engagement, implementation guidance) are non-software but define the KPIs and revenue views the UI must expose.

### Three-layer research model
1. **Technology layer** — IoE aggregating several EMSs (Innova-EMS, Centrica-DSR) into a liquid flexibility pool, plus data-driven services (forecasting, optimisation, UQ).
2. **Market layer** — allocation algorithms mapping flexibility to market services (balancing, congestion, …), monetised by business propositions.
3. **Stakeholder layer** — end-users, communities, DSOs, regulators, SMEs; includes a citizen-engagement tool integrated into the multi-EMS.

### Work packages relevant to software
- **WP3 Multi-energy FaaS (CTH, M1–M24)**: T3.1 market analysis and flexibility product design; T3.2 advanced (federated) forecasting with upper/lower demand bounds and UQ; **T3.3 AI-based multi-EMS** for day-ahead and close-to-real-time operation with a **rolling horizon**, quantifying device-level flexibility and aggregating it into conservative and stochastic Flexibility Regions to support bidding and dispatch while minimising deviation risk; T3.4 layered market structure, settlement-deviation and gaming-risk evaluation.
- **WP4 IoE platform (TU/e, M1–M24)**: architecture, interoperability/data models, service integration, communication protocol to demo sites.
- **WP5 Demonstrations (CTH, M1–M36)**: test cases and KPIs (T5.1), site preparation, execution M19–M30, evaluation M31–M36.
- Milestones: forecasting tools M12 (Mst 3.1), multi-EMS simulation results M18 (Mst 3.2), IoE platform running M20 (Mst 4), demo sites operational M24.

### Consortium roles
| Partner | Country | Role in the value chain |
|---|---|---|
| TU/e | NL | Coordinator, academic; IoE platform, multi-EMS |
| CTH (Chalmers) | SE | Academic; WP3/WP5 lead; campus demo |
| KUL / EnergyVille | BE | Academic; federated forecasting, living lab |
| CIT | SE | Research institute |
| Innova Energie | NL | Energy supplier; WP2 lead; Innova-EMS; office demo |
| Centrica | BE | Aggregator; Centrica-DSR (BESS clustering for FCR) |
| PLS | SE | Energy supplier; energy storage and EV know-how; owner of the Bengtsfors energy park demo |
| EAB | SE | Large enterprise (referred to as Ericsson in the proposal); communication, big-data analysis, AI forecasting |
| Befo | NL | End-user / asset owner (industrial factory) |
| AH | SE | State-owned property company (~300 000 end-users); owner of the Chalmers campus site |
| BE | SE | Local DSO for the Bengtsfors demo site |

### Demonstration sites
The proposal counts **four official demonstration sites**: (1) the Dutch cluster — Innova Office, Befo factory and three households; (2) Chalmers campus; (3) Bengtsfors Energy Park; (4) OpenThor Living Lab. The table lists the Dutch cluster per building.

| Site | Country | Type | Assets |
|---|---|---|---|
| Innova Office, Den Haag | NL | Commercial building | 61 kWp PV; 10 × 22 kW EV chargers; planned BESS 60 kW / 100 kWh; heating/cooling |
| Befo factory, Almelo | NL | Industrial | 168 kWp PV; planned BESS 50 kW / 100 kWh; heating/cooling. **Net-congested: export to grid not allowed** |
| Three households | NL | Residential | PV, BESS, EV charger, heat pump; each a different Dutch household archetype |
| Chalmers campus, Gothenburg | SE | University / 12 kV microgrid | 831 kWp PV; 300 kWh BESS; EV fast charger; 9 MW CHP; thermal storage; HPs; SCADA |
| Bengtsfors Energy Park | SE | Energy park | 2nd-life BESS ≈ 3.5 MWh; 180 kW DC + 2–4 × 22 kW AC chargers; ancillary services |
| OpenThor Living Lab, Genk | BE | Living lab | EnergyVille 1/2: 369 + 67 kWp PV; 891 kW charging; 5th-gen low-temperature district heating; 27 homes with behind-the-meter data |

The `innova_building` and `befo_building` datasets used by the MetaLearn optimisation research correspond to the first two sites. Befo's zero-export limit is a hard grid constraint, not a preference.

### Operational flow the software must support
```mermaid
flowchart LR
  D[Asset + meter data via IoE] --> F[Forecast load / PV / heat / EV / price<br/>with uncertainty bounds]
  F --> R[Flexibility Region per EMS<br/>→ aggregated pool]
  R --> DA[Day-ahead scheduling & bidding]
  DA --> RT[Near-real-time rolling-horizon dispatch<br/>correct deviations, deliver activations]
  RT --> S[Settlement & KPIs vs baseline]
  S --> B[Business / revenue views per stakeholder]
```

## Language

### Platform & Programme

**Flexibility-as-a-Service (FaaS)**:
The service model in which an aggregator pools flexibility from many third-party assets and sells it to market services on their behalf, sharing the resulting revenue.
_Avoid_: Flex trading, demand response service

**Internet-of-Energy (IoE) Platform**:
The connectivity and data layer that links assets and existing EMSs (on-site gateway or cloud integration) to DigiRES services and markets.
_Avoid_: IoT backend, SCADA, data hub

**Multi-EMS**:
The AI-driven energy management layer that coordinates several underlying EMSs and their assets across energy carriers, rather than one building's EMS.
_Avoid_: Central EMS, VPP controller

**Multi-Energy Flexibility**:
Flexibility that spans or couples several energy carriers (electricity, heating, cooling, mobility, local fuels), e.g. shifting heat-pump load against thermal storage.
_Avoid_: Sector coupling flex, hybrid flex

**Energy Carrier**:
A form of energy delivered or stored by the system: electricity, heat, cooling, mobility (EV charging), gas/P2X.
_Avoid_: Energy vector (acceptable synonym in papers), fuel type

**Aggregator**:
The market actor that pools flexibility from multiple prosumers/EMSs and bids it into markets (e.g. Centrica, Innova).
_Avoid_: VPP operator, flex broker

**Balance Responsible Party (BRP)**:
The market party financially responsible for imbalances between its committed schedule and actual metered energy.
_Avoid_: Balancing party, PRP

**Congestion Service Provider (CSP)**:
A party that offers flexibility to a system operator to relieve grid congestion.
_Avoid_: Flex provider (too broad)

**Prosumer**:
An end-user who both consumes and produces energy and can offer flexibility from owned assets.
_Avoid_: Customer, user (when the producing role matters)

**Baseline Scenario**:
The reference operation (no flexibility, or conventional VPP/BRP operation) against which all DigiRES KPI improvements are measured.
_Avoid_: Reference case, status quo, BAU (acceptable in code for business-as-usual policy)

### Energy Flexibility & Grid Physics

**Flexibility Potential**:
The instantaneous or time-resolved capacity of an energy asset or portfolio to deviate from its baseline power schedule without violating operational or physical constraints.
_Avoid_: Flexibility provision, flexibility headroom, crest factor

**Flexibility Region**:
The feasible set of aggregate power trajectories an EMS or pool can deliver over a horizon. **Conservative** regions are guaranteed under uncertainty; **stochastic** regions carry a joint probability across EMSs.
_Avoid_: Flex envelope, capability chart

**Upward Flexibility (Flex Up)**:
A deliberate power adjustment that increases net power injection into the grid or decreases net power withdrawal from the grid.
_Avoid_: Positive flex, generation boost, discharge-only flex

**Downward Flexibility (Flex Down)**:
A deliberate power adjustment that decreases net power injection into the grid or increases net power withdrawal from the grid.
_Avoid_: Negative flex, curtailment-only flex, load dump

**Baseline Schedule**:
The expected time-series profile of power consumption or generation under unconstrained, default operational behavior.
_Avoid_: Reference load, counterfactual baseline, normal profile

**Committed Schedule**:
The net grid exchange profile an aggregator has committed in the day-ahead stage; real-time operation is judged by deviation from it.
_Avoid_: DA plan, nomination (acceptable in market-facing text)

**Deviation**:
The difference, per settlement interval, between actual net consumption and the committed schedule.
_Avoid_: Error, mismatch

**Imbalance**:
The part of the deviation not corrected by flexible assets; settled by the BRP at imbalance prices. **Imbalance volume** is its absolute energy; **imbalance cost** its monetary settlement.
_Avoid_: Penalty energy

**State of Charge (SoC)**:
The ratio of current usable energy stored in an electrical or thermal storage asset to its maximum rated capacity.
_Avoid_: Battery level, charge percentage

**Thermal Comfort Band**:
The permissible indoor temperature range within which heating or cooling demand can be shifted without violating occupant comfort standards.
_Avoid_: Temperature deadband, thermostat leeway

**Asset Modulation Range**:
The bounded operational envelope between an asset's minimum technical stable load and its rated nominal capacity.
_Avoid_: Turndown ratio, throttle window

**Grid Connection Limit**:
The contractual or physical maximum import and export power at a site's connection point. A zero export limit (e.g. Befo, net-congested area) forbids injection entirely.
_Avoid_: Fuse size, capacity cap

**Curtailment**:
Deliberate reduction of renewable generation below its available output, usually to respect export limits or avoid negative prices.
_Avoid_: Spillage, PV clipping (inverter clipping is a different effect)

### Market Services & Regulation

**Market Eligibility**:
The static qualification status of an asset or portfolio indicating whether it satisfies the technical entry barriers of a specific grid service.
_Avoid_: Market feasibility, pre-qualification, bidding status

**Day-Ahead Market**:
An electricity market where energy contracts are traded and scheduled one day prior to physical delivery in hourly or 15-minute intervals.
_Avoid_: Spot market, EPEX Day-Ahead, Nord Pool Day-Ahead

**Intraday Market**:
A continuous or discrete power market where contracts are traded on the day of delivery to manage forecasting errors and real-time deviations.
_Avoid_: Same-day market, adjustment market

**Balancing Market**:
The TSO-run market procuring and activating reserves (FCR, aFRR, mFRR) and settling imbalances.
_Avoid_: Real-time market (ambiguous)

**Frequency Containment Reserve (FCR)**:
An automatic, fast-acting balancing service that stabilizes grid frequency within seconds of a frequency disturbance.
_Avoid_: Primary reserve, FCR-N, FCR-D

**automatic Frequency Restoration Reserve (aFRR)**:
A centrally dispatched balancing service that restores system frequency to its nominal value within minutes.
_Avoid_: Secondary reserve, TenneT aFRR, Elia aFRR

**manual Frequency Restoration Reserve (mFRR)**:
A tertiary balancing service activated manually by transmission system operators to relieve secondary reserves during prolonged imbalances.
_Avoid_: Tertiary reserve, SvK mFRR, emergency flex

**Congestion Management**:
A localized grid service procured by system operators to resolve physical transmission or distribution bottlenecks.
_Avoid_: GOPACS, local flex market, redispatch

**Layered Market Structure**:
The DigiRES design (KER8) that maps resources in the flexibility pool to the market product layers (local, day-ahead, intraday, balancing, congestion) they qualify for.
_Avoid_: Market stack, multi-market bidding

**Flexibility Product**:
A tradable definition of flexibility characterised by direction, volume, duration, activation time and energy carrier(s).
_Avoid_: Flex offer, flex bid (a bid is one instance of a product)

**P2P Settlement**:
The bilateral matching and clearing of energy trades directly between local energy prosumers within a district.
_Avoid_: Community exchange, local energy trading, internal clearing

### Revenue & Economic Valuation

**Market Revenue**:
The gross monetary income earned from delivering energy or capacity to wholesale electricity or grid balancing markets.
_Avoid_: Gross revenue, market profit, energy sales

**Avoided Cost Savings**:
The financial savings achieved by consuming self-generated energy on-site instead of purchasing grid electricity at retail rates.
_Avoid_: Bill savings, self-consumption revenue, shadow income

**Capacity Payment**:
Remuneration received for reserving upward or downward flexibility capacity for market dispatch, regardless of whether energy is activated.
_Avoid_: Availability fee, reservation revenue, standby payment

**Activation Payment**:
Remuneration received for the actual volume of energy modulated and delivered during a flexibility dispatch event.
_Avoid_: Energy compensation, delivery fee, utilization payment

**Self-Consumption Rate**:
The percentage of on-site renewable energy generation that is consumed directly within the local system rather than exported.
_Avoid_: Own-use ratio, autarky index

**Self-Sufficiency Rate**:
The percentage of total local energy demand that is supplied directly from local generation and storage assets.
_Avoid_: Autonomy rate, independence factor

**Levelized Cost of Energy (LCOE)**:
The net present value of total lifetime capital and operating costs divided by total lifetime energy production.
_Avoid_: Unit cost, lifecycle cost per kWh

**Payback Time**:
Years until cumulative net benefit of a flexibility investment covers its CAPEX; DigiRES targets a 10% reduction versus baseline.
_Avoid_: ROI period

### Forecasting & AI

**Federated Learning (FL)**:
Training forecasting models on edge devices or per-owner data silos and sharing only model updates, so raw meter data never leaves the owner (GDPR, KER5).
_Avoid_: Distributed training (broader term)

**Uncertainty Quantification (UQ)**:
Expressing forecasts as bounds, quantiles or scenarios rather than point values, so optimisation can trade revenue against deviation risk (KER6).
_Avoid_: Confidence (unless a confidence interval is meant)

**Semi/Self-Learning AI Model**:
A model that adapts from little or unlabelled data and to concept drift (e.g. reinforcement learning, meta-learning), used where fully supervised models need too much centralised data.
_Avoid_: Unsupervised AI

### Planning & Execution Hierarchy

**Operational Horizon**:
The time scale of a decision: **day-ahead** (schedule and bid for the next day) or **near-real-time** (intra-day, per settlement interval, typically 15 min).
_Avoid_: Timeframe, planning window

**Rolling Horizon**:
Re-optimising repeatedly as time advances, committing only the first step(s) of each solution and incorporating new measurements and forecasts.
_Avoid_: Receding horizon (acceptable synonym for MPC), sliding window

**Scenario**:
A top-level planning hypothesis that defines a business objective and constraints for energy system optimization.
_Avoid_: Simulation case, planning option, project scenario

**Strategy**:
A concrete optimization configuration that pairs a scenario with an asset scope and a mathematical dispatch algorithm.
_Avoid_: Dispatch policy, solver config, control mode

**Simulation**:
A deterministic time-series execution of an optimization algorithm for a strategy, producing hourly dispatch and KPI results.
_Avoid_: Experiment run, calculation job, solver execution

**Environment Run**:
A persisted execution record capturing the dispatch results of a multi-asset simulation within an environment.
_Avoid_: Simulation log, batch execution, batch run

**Experiment**:
An analytical or machine-learning workflow evaluating forecasting accuracy, feature importance, or synthetic counterfactuals.
_Avoid_: ML run, prediction test, dispatch simulation

**Study**:
An archived research work in ezcross-ems that groups its Simulations, Experiments, artifacts (policies, configs, data hashes, code commit) and a written summary, so it can be re-evaluated exactly or reproduced statistically.
_Avoid_: Project, paper run, notebook

**Demo Site**:
One of the project's real-life demonstration locations (see table above), each with its own test cases and KPIs defined in WP5.
_Avoid_: Pilot, testbed

### District & Multi-Tenancy Architecture

**Workspace**:
The multi-tenant administrative boundary that groups users, permissions, shared datasets, and environments.
_Avoid_: Organization, tenant, project group

**Environment**:
A digital twin of an energy system, modeling either a single building or a Local Energy Community.
_Avoid_: Project, site, energy model

**Local Energy Community (LEC)**:
A geographic cluster of interconnected buildings and assets sharing common electrical infrastructure and optimization goals.
_Avoid_: Energy district, microgrid, energy hub

**Building**:
A physical structure containing thermal and electrical energy demands, connected assets, and occupancy profiles.
_Avoid_: Facility, site node, consumer unit

**Asset**:
A physical equipment entity capable of generating, storing, consuming, or converting electrical or thermal energy.
_Avoid_: Device, hardware node, DER
