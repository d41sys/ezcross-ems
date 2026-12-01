# 0006. Separate IoE Platform from ezcross-ems

DigiRES decouples the consortium-level **Internet of Energy (IoE) Platform** from TU/e's in-house **ezcross-ems**. The two serve different owners for different reasons: the IoE is what **DigiRES** needs (a lean, API-only layer that ingests demo-site data, runs partner algorithms behind a standard contract and demos every use case); ezcross-ems is what the **TU/e lab** needs (a simulation platform, research archive and knowledge base wrapped in an AI agent). They may share data schemas but interact only through API contracts, never a shared database. ezcross-ems is one *algorithm provider* to the IoE, on equal footing with other partners.

## Status

Proposed

## Context

The initial architectural documents for DigiRES Work Package 4 created ambiguity regarding the boundary between the consortium-wide integration bus and the local energy management software:

1. **D4.1 Architecture Design Document (D4.1, Sections 1–3)** conflated the two systems under the single moniker "EneCross / DigiRES WP4 — IoE Simulation Platform." D4.1 defined a monolithic three-tier architecture where the database directly coupled district energy hub planning (`Project` / `Environment`, `Building`, `Asset`, `DemandProfile`) with consortium-level scenario optimization and flexibility market routing.
2. **D4.3 Service Integration Document (D4.3, Section 2)** attempted to distinguish the "DigiRES IoE Platform" from the "EneCross Platform," showing the IoE Data Broker exchanging measurements with EneCross via NGSI-LD REST endpoints. However, in the physical implementation, the boundary remained blurred: EneCross continued to be burdened with hosting both consortium execution workflows and site-level physical modeling.
3. **Current Codebase Mixing**:
   - In the frontend, `Environment` represents the physical spatial and asset topology of a specific site (buildings, PV, BESS, heat pumps, LEC grid canvas at `/environments/[id]`). This is an EMS aggregate root.
   - However, the consortium IoE operational tabs (`/optimization` and `/forecasting`) are tightly coupled to this local EMS concept. For example, `SetupPage.tsx` (`frontend/components/demonstrations/screens/SetupPage.tsx:484–516`) directly mandates selecting an `Environment` from the local database before running an optimization or algorithm benchmark.
   - In the backend, `Environment` (`backend/app/models/environment.py`) is directly tied to the primary database, forcing any consortium algorithm run to depend on the full relational schema of local buildings and assets.

This coupling creates severe friction:
- The IoE platform cannot remain lean: it inherits the entire computational and modeling footprint of local district simulation.
- Consortium partners (CTH, KUL, Centrica) seeking to execute algorithms (e.g. FlexCast, FlexiGrid-derived dispatch methods, MetaLearn) are forced to understand ezcross-ems's internal entity model rather than a clean algorithm I/O contract.
- The two systems have different justifications. DigiRES requires only the IoE (WP4, Task 4.3: integrate partner services). The EMS exists because TU/e needs a lab platform, not because the proposal requires one; see the lab's problem statement (not published).

## Decision

We establish a strict architectural separation between the **IoE Platform** and **ezcross-ems**:

```
┌────────────────────────────────────────────────────────────────────────┐
│                        DigiRES IoE Platform                            │
│  (Lean Consortium Coordination Layer — WP4 Lead: TU/e)                 │
│                                                                        │
│  - Ingests data via APIs only (no physical device connectivity)         │
│  - Executes partner algorithms behind a Standard Algorithm Contract   │
│  - Benchmarks use cases across NL, SE, BE demonstration sites          │
│  - UI: Optimization benchmarking, Forecasting runs, Cross-site KPIs    │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    │ Standard Algorithm Contract &
                                    │ NGSI-LD / REST APIs (No Shared DB)
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                            ezcross-ems                                 │
│  (TU/e In-House Research EMS & Testbed — WP3/WP4 Partner: TU/e)        │
│                                                                        │
│  - Models physical environments, buildings, LEC topology, and assets   │
│  - Implements local thermal/electrical dispatch, MPC, and AI agents    │
│  - Consumes IoE APIs to retrieve demo site profiles and benchmark data │
│  - UI: Interactive canvas, Energy System editor, Building manager      │
└────────────────────────────────────────────────────────────────────────┘
```

1. **Role of the IoE Platform**:
   - **Lean Consortium Bus**: Acts exclusively as an API data aggregator and execution harness for demonstration use cases.
   - **API-Only Ingestion**: Does **not** manage field-level device communication, SCADA links, or hardware protocols (per proposal Task 4.4 and risk TR3, proposal lines 1434–1448, 1649–1653). Data arrives via upstream REST / NGSI-LD APIs.
   - **Standard Algorithm Contract**: Exposes a clean contract (`AlgorithmInput` $\rightarrow$ `AlgorithmOutput`) where partner algorithms (e.g. KUL FlexCast forecasting, FlexiGrid-derived aggregation and dispatch, TU/e MetaLearn dispatch) plug in as stateless computational modules or microservices.
   - **Consortium Cockpit UI**: Provides dedicated views strictly for `/optimization` (algorithm comparison and execution) and `/forecasting` (accuracy and uncertainty tracking).

2. **Role of ezcross-ems (TU/e lab platform)**:
   - **Simulation**: prebuilt environments (sites, assets, cleaned 15-min data), a DA → RT simulation engine, a standard algorithm interface, fixed baselines (BAU, rule-based, Myopic, Expert ex-post) and batch runs.
   - **Research archive**: every study stored as a reproducible run with artifacts and a dashboard.
   - **Knowledge base**: study summaries, assumptions, results and lessons, linked to their runs, so new PhDs learn from worked examples.
   - **AI agent**: builds environments, analyses data, runs and forks studies, and proposes next actions from results.
   - Independent of DigiRES and of TROEF (TROEF is not reused: manual-configuration-heavy, opaque optimisation, PHP, buggy). Owns `Environment`, `Building`, `Asset`, `LEC`.
   - **Study** is the archive unit: one research study groups its `Simulation`/`EnvironmentRun` and `Experiment` records plus artifacts. ADR 0002 still holds below `Study`.
   - **Client and provider of IoE**: pulls demo-site data from the IoE; publishes validated algorithms to the IoE through the standard contract.

3. **Decoupled Integration Model**:
   - **No Shared Database**: The IoE platform and ezcross-ems must maintain isolated data stores. They must not share PostgreSQL instances or foreign key relationships.
   - **Shared Schema & Contracts**: Both platforms share common domain definitions (standardized NGSI-LD entities, common time-series structures per D4.2 / D4.3, and Pydantic schemas in `packages/ezcross-engine`), ensuring semantic interoperability without operational coupling.

## Consequences

### Positive
- **Consortium Velocity**: The IoE platform remains lightweight and deployable, minimizing integration bottlenecks during multi-partner milestones (Mst 3.2, Mst 4).
- **Research Agility**: TU/e researchers can evolve ezcross-ems into an open-source testbed for AI agents and foundation models without jeopardizing the stability of consortium deliverables.
- **Contract-Driven Testing**: Partner algorithms are validated against mockable API contracts rather than complex relational databases.

### Negative & Migration Costs
- **Refactoring Current Repo Mixing**:
  - The frontend navigation must be decoupled: the IoE cockpit (`/optimization`, `/forecasting`) must cease importing local `Environment` stores and instead interface with the algorithm runner API.
  - The `Environment` editor (`/environments/[id]`) must be clearly delineated as the ezcross-ems workspace.
- **Contract Overhead**: Requires formalizing and maintaining the standard algorithm contract (input/output payload schemas) across consortium partners.
- **Two repositories**: the IoE platform moves to its own repository; ezcross-ems keeps this repository and absorbs MetaLearn (consolidated from `Korea:~/thbh-research/MetaLearn`) as an internal package, replacing `backend/MetaLearnCop`. Each deploys independently.
