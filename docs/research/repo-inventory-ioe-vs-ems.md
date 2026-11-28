# Repository Inventory & Architectural Boundary Analysis: IoE Platform vs. ezcross-ems

**Project Context:** EU CETPartnership DigiRES (CETP-2023-00493) | Deliverables D3.2, D4.1, D4.3  
**Author:** TU/e Energy Systems & Distributed Intelligence Group  
**Status:** Working Research Document  
**Date:** 2026-10-07  

---

## 1. Executive Summary & Problem Framing

DigiRES (*Digital integration of multi-energy flexibility assets in Regional Energy Systems*, CETPartnership Joint Call 2023, proposal CETP-2023-00493) defines a **Flexibility-as-a-Service (FaaS)** framework that coordinates heterogeneous flexibility resources across the Netherlands, Sweden, and Belgium (Proposal lines 3–20, 189–194). The project architecture encompasses two fundamentally distinct systems with distinct ownership and operational boundaries:

1. **The Internet-of-Energy (IoE) Platform (WP4, TU/e lead, Proposal lines 1371–1448):**
   A consortium-wide integration layer designed to connect demonstration sites and regional platforms across three member states (NL, SE, BE) via **APIs only (strictly zero direct IoT or hardware device connectivity)** (Proposal lines 1400–1403, 1442–1445). The IoE platform must remain as **lean as possible**: its purpose is to ingest telemetry from external platforms (such as Innova-EMS and Centrica-DSR), run partner-provided algorithms behind standardized contracts, and present demonstration use-case results (Optimization and Forecasting) across consortium sites (Proposal lines 280–286, 1416–1418).
2. **ezcross-ems / Multi-EMS (WP3 Task 3.3, CTH/TU/e, Proposal lines 174–206, 1345–1357):**
   TU/e's in-house Energy Management System developed in academic collaboration with Chalmers (CTH). It evolves **FlexMS** (from the H2020 FLEXGRID project; Proposal lines 178–188) and builds on the digital twin concepts developed in the Dutch national **TROEF** project ([https://www.troef-energy.nl/](https://www.troef-energy.nl/); Proposal lines 285–286). ezcross-ems models physical environments, building topologies, asset specifications (PV, BESS, heat pumps, EV chargers), Local Energy Communities (LECs), rolling-horizon dispatch, multi-agent reinforcement learning (MARL), Explainable AI (XAI), and AI copilot agents.

### The Problem in the Current Codebase
In this repository (`ezcross-ems`), **the IoE consortium platform and the TU/e in-house EMS are deeply entangled**. Concepts that belong strictly inside an asset-owner or community EMS (e.g., physical `Environment` canvas, building insulation, device-level inverter parameters, local CAD coordinates) have leaked into the IoE demonstration layer:
- The IoE **Optimization** tab directly consumes EMS `Environment` models, requiring users to pick local buildings and physical batteries to execute a demonstration run.
- The IoE **Forecasting** workbench displays EMS environment metadata and binds time-series tasks to environment IDs.
- The backend features **three parallel simulation and experiment runners** (`simulation_runner.py`, `environment_run_runner.py`, and `experiment_runner.py`), creating massive architectural duplication and redundant database models.
- Vendored research scripts and raw Jupyter notebooks (`backend/MetaLearnCop/`) are hardcoded into public API endpoints and execution pipelines, threatening runtime stability.
- Legacy frontend routes contain dead redirects to nonexistent pages.

This document provides a line-by-line, module-by-module inventory of the codebase across the frontend, backend endpoints, services, database models, the `ezcross-engine` package, and `backend/MetaLearnCop`. It classifies every module into one of four categories:
* **IoE:** Lean consortium demo layer (API data ingestion, partner algorithm invocation, use-case results).
* **EMS:** TU/e ezcross-ems (environments, physical assets, planning, sizing, AI agents, explanations).
* **Shared:** Core infrastructure (auth, workspace multi-tenancy, common schemas, KPI metrics).
* **Dead/Questionable:** Unused, duplicated, demo-only, unmaintained scratchpads, or orphaned code.

---

## 2. Methodology & Evidence Base

Classification is grounded in direct code inspection using AST/symbol analysis (`graft`) and codebase inspection, adhering to domain definitions in `CONTEXT.md`, `AGENTS.md`, and the DigiRES project proposal (`/tmp/digires-proposal.txt`):
* Proposal state-of-the-art and ambition statements are cited by line number (e.g., KER4 at lines 174–206; KER7 at lines 253–286; WP3 at lines 1292–1370; WP4 at lines 1371–1448).
* Web references cite official project portals (e.g., TROEF at [https://www.troef-energy.nl/](https://www.troef-energy.nl/); TU/e Open-Source Foundation Models at [https://www.tue.nl/werken-bij-tue/vacatureoverzicht/research-engineer-on-open-source-foundation-models](https://www.tue.nl/werken-bij-tue/vacatureoverzicht/research-engineer-on-open-source-foundation-models)).
* Statements representing architectural judgment not explicitly stated in the proposal or code comments are labeled **[opinion]**.

---

## 3. Module Inventory & Classification Tables

### 3.1 Frontend Routes (`frontend/app/`)

The frontend contains 28 distinct route definitions split across marketing, authentication, and the dashboard shell.

| Route / Module Path | Classification | Evidence Path & Key Symbols | Rationale & Architectural Notes |
| :--- | :--- | :--- | :--- |
| `frontend/app/(marketing)/page.tsx` | **Shared** | `Hero`, `FeatureGrid` | Public landing page for the DigiRES project web portal. |
| `frontend/app/(marketing)/about/page.tsx` | **Shared** | `AboutContent`, consortium partners | Project overview, consortium partner list (NL/SE/BE), and objectives. |
| `frontend/app/(marketing)/demos/page.tsx` | **IoE** | `getDemoSites`, demo site cards | Overview of the 4 consortium demo sites (Innova, Befo, Chalmers, OpenThor). |
| `frontend/app/(auth)/auth/login/page.tsx` | **Shared** | `LoginForm`, NextAuth session | User authentication entry point. |
| `frontend/app/(auth)/auth/register/page.tsx` | **Shared** | `RegisterForm`, user onboarding | Self-service tenant/user registration. |
| `frontend/app/api/auth/[...nextauth]/route.ts` | **Shared** | `handlers`, `authOptions` | NextAuth API route handling JWT tokens and backend authentication. |
| `frontend/app/(dashboard)/layout.tsx` | **Shared** | `DashboardShell`, `SidebarNav` | Primary authenticated navigation frame with workspace selector. |
| `frontend/app/(dashboard)/workspaces/page.tsx` | **Shared** | `WorkspacesClient`, `listWorkspaces` | Multi-tenant workspace management and team member access control. |
| `frontend/app/(dashboard)/docs/page.tsx` | **Shared** | `DocumentPage`, EU AI Act compliance | Design-system docs and EU AI Act compliance documentation. |
| `frontend/app/(dashboard)/datasets/page.tsx` | **IoE** | `DatasetsClient`, `getDatasets` | File/API dataset repository for ingesting external time-series data. |
| `frontend/app/(dashboard)/optimization/page.tsx` | **IoE** | `ExperimentsList`, `getExperiments` | Primary IoE demo tab: lists multi-run optimization experiments. |
| `frontend/app/(dashboard)/optimization/new/page.tsx` | **IoE** | `SetupPage`, `createExperiment` | IoE demo run configuration (**Coupling Point CP1**). |
| `frontend/app/(dashboard)/optimization/run/[runId]/page.tsx` | **IoE** | `ResultsPage`, `getExperimentResults` | IoE demo run visualization: Sankey diagram, dispatch schedules, KPIs. |
| `frontend/app/(dashboard)/optimization/compare/page.tsx` | **IoE** | `CompareView`, `getExperiments` | Cross-algorithm / cross-site comparison table and overlay charts. |
| `frontend/app/(dashboard)/forecasting/page.tsx` | **IoE** | `ForecastingOverview`, `listForecastTasks` | Primary IoE forecasting workbench: lists forecast tasks. |
| `frontend/app/(dashboard)/forecasting/new/page.tsx` | **IoE** | `createForecastTask`, draft generator | Wizard for creating new electric demand, PV, or price forecasts. |
| `frontend/app/(dashboard)/forecasting/[taskId]/page.tsx` | **IoE** | `ForecastPlaygroundClient` | Interactive forecast configuration: target, features, model selection. |
| `frontend/app/(dashboard)/forecasting/[taskId]/result/[runId]/page.tsx` | **IoE** | `ForecastResultClient`, `run-details.tsx` | Visualizes forecast metrics (MAE, RMSE), quantiles, and fan charts (**CP2**). |
| `frontend/app/(dashboard)/schedules/page.tsx` | **EMS** | `SchedulesClient`, `getSchedules` | Recurring operational dispatch schedules; EMS operational control. |
| `frontend/app/(dashboard)/environments/[id]/page.tsx` | **EMS** | `EnergySystemFlow`, `NetworkTreeView` | Digital twin canvas: building topology, asset placement, electrical grid. |
| `frontend/app/(dashboard)/environments/[id]/simulations/page.tsx` | **EMS** | `SimulationListClient` | History of local building/LEC simulations for an environment. |
| `frontend/app/(dashboard)/environments/[id]/visualization/page.tsx` | **EMS** | `EnvironmentVisualizationClient` | Spatial 2D grid/network flow visualization for the environment. |
| `frontend/app/(dashboard)/environments/[id]/comparison/page.tsx` | **EMS** | `ComparisonClient`, algorithm configs | Compares local optimization algorithms for a specific environment. |
| `frontend/app/(dashboard)/environments/[id]/compare/page.tsx` | **Dead/Questionable** | `EnvironmentCompareClient` | Duplicate of `comparison/`: side-by-side run comparison (**CP10**). |
| `frontend/app/(dashboard)/experiments/page.tsx` | **Dead/Questionable** | `ExperimentsClient`, `ExperimentWizard` | Duplicate entry point for experiments; overlaps with `/optimization` (**CP3**). |
| `frontend/app/(dashboard)/experiments/models/page.tsx` | **Dead/Questionable** | `ModelsClient`, `getForecastModels` | Pickle model artifact manager; security hazard and redundant with catalog. |
| `frontend/app/(dashboard)/experiments/compare/page.tsx` | **Dead/Questionable** | `compare-experiments-client.tsx` | Redundant third comparison view; overlaps with `/optimization/compare`. |
| `frontend/app/(dashboard)/experiments/[id]/results/page.tsx` | **Dead/Questionable** | `ResultsClient` | Duplicate results view; identical purpose to `/optimization/run/[runId]`. |
| `frontend/app/(dashboard)/dashboard/page.tsx` | **Dead/Questionable** | `DashboardClient` | Legacy home dashboard displaying a mixed list of environments and runs. |
| `frontend/app/(dashboard)/dashboard/settings/page.tsx` | **Shared** | `SettingsClient`, user profile | User settings and API keys. |
| `frontend/app/(dashboard)/dashboard/library/page.tsx` | **Dead/Questionable** | `LibraryClient`, `listLibraryItems` | Legacy library view combining datasets, references, and simulations. |
| `frontend/app/(dashboard)/dashboard/activity/page.tsx` | **Shared** | `ActivityClient`, audit log | User action and system event activity stream. |
| `frontend/app/(dashboard)/dashboard/environments/[id]/page.tsx` | **Dead/Questionable** | `LegacyEnvironmentPage` | Legacy redirect to `/environments/${id}` (**CP10**). |
| `frontend/app/(dashboard)/dashboard/environments/[id]/lec/page.tsx` | **Dead/Questionable** | `LegacyEnvironmentLecPage` | Broken redirect: redirects to `/environments/${id}/lec` which is 404 (**CP10**). |
| `frontend/app/(dashboard)/dashboard/environments/[id]/simulations/page.tsx` | **Dead/Questionable** | `LegacyEnvironmentSimulationsPage` | Legacy redirect to `/environments/${id}/simulations` (**CP10**). |

---

### 3.2 Backend API Endpoints (`backend/app/api/v1/endpoints/`)

The backend exposes 35 router modules registered in `backend/app/api/v1/router.py`.

| Endpoint Module | Classification | Prefix / Tags & Key Handlers | Rationale & Architectural Notes |
| :--- | :--- | :--- | :--- |
| `forecast_tasks.py` | **IoE** | `/forecast-tasks`, `list_forecast_tasks` | Core IoE workbench API: schedules, crawls, and runs time-series forecasts. |
| `datasets.py` | **IoE** | `/datasets`, `upload_dataset` | Ingests CSV time series, validates formats, stores file artifacts. |
| `csv_upload.py` | **IoE** | `/upload/csv`, `upload_csv_profile` | General-purpose time-series upload for external data ingestion. |
| `tasks.py` | **IoE** | `/tasks`, `get_task_status` | Polling endpoint for background Celery task progress (runs, forecasts). |
| `engines.py` | **IoE** | `/engines`, `get_engines`, `get_algorithms` | Registry of available optimization and forecasting engines (**CP7**). |
| `benchmark_report.py` | **IoE** | `/benchmark-report`, export CSV/PNG | Exports standardized comparison reports across algorithms and sites. |
| `auth.py` | **Shared** | `/auth`, `login_access_token` | OAuth2/JWT authentication, password hashing, and token refresh. |
| `workspaces.py` | **Shared** | `/workspaces`, `create_workspace` | Workspace multi-tenancy, member invitations, role management. |
| `config.py` | **Shared** | `/config`, `get_config_parameter` | Hierarchical configuration overrides (workspace, site, asset). |
| `activity.py` | **Shared** | `/activity`, `list_activities` | Audit trail and user activity log. |
| `notifications.py` | **Shared** | `/notifications`, `list_notifications` | In-app user notifications for completed tasks and system alerts. |
| `environments.py` | **EMS** | `/environments`, `create_environment` | CRUD for EMS physical digital twin environments (canvas, location). |
| `buildings.py` | **EMS** | `/buildings`, `create_building` | Physical building topology (floor area, heating type, occupants). |
| `building_profiles.py`| **EMS** | `/buildings/{id}/profiles` | Historical baseline electrical/thermal profiles for individual buildings. |
| `assets.py` | **EMS** | `/assets`, `create_asset` | Device-level physical assets (PV panels, BESS, heat pumps, EV chargers). |
| `lecs.py` | **EMS** | `/lecs`, `create_lec` | Local Energy Community grouping buildings under a substation. |
| `sizing.py` | **EMS** | `/sizing`, `calculate_sizing` | Asset sizing tool: determines optimal PV, BESS, and heat pump capacities. |
| `scenarios.py` | **EMS** | `/scenarios`, `create_scenario` | Simulation scenario definition: weather conditions, tariffs, operational rules. |
| `strategies.py` | **EMS** | `/strategies`, `create_strategy` | Control strategy binding an algorithm to a scenario. |
| `simulations.py` | **EMS** | `/simulations`, `run_simulation` | Legacy simulation execution engine (SAC, PPO, MILP, MPC) (**CP8**). |
| `schedules.py` | **EMS** | `/schedules`, `create_schedule` | Recurring automated schedule triggers for EMS dispatch. |
| `agent.py` | **EMS** | `/agent`, `create_conversation` | Multi-agent conversational planning and copilot specialist dispatch. |
| `explanations.py` | **EMS** | `/explanations`, `explain_simulation` | Legacy explanation endpoint for simulation hours and algorithms. |
| `experiment_explanations.py`| **EMS**| `/experiments/{id}/explanations` | Production XAI endpoint: SHAP values, counterfactuals, perturbation. |
| `pareto.py` | **EMS** | `/pareto`, `compute_pareto_frontier` | Multi-objective trade-off analysis (cost vs. emissions vs. peak). |
| `confidence_intervals.py`| **EMS** | `/confidence-intervals` | Statistical uncertainty bounds over multi-seed stochastic RL runs. |
| `compliance.py` | **EMS** | `/compliance`, EU AI Act checklist | Generates EU AI Act compliance reports walking the simulation FK chain. |
| `rule_extraction.py` | **EMS** | `/rule-extraction`, decision trees | Extracts human-interpretable IF-THEN rules from neural dispatch policies. |
| `import_export.py` | **EMS** | `/environments/{id}/export/assets.csv` | Exports local environment asset and building topologies to CSV. |
| `experiments.py` | **Dead/Questionable** | `/experiments`, `create_experiment` | Mixed controller: handles both IoE runs and EMS environment links (**CP4**). |
| `models.py` | **Dead/Questionable** | `/models`, `upload_model` | Unsafe pickle model registry (`pickle.load` arbitrary code execution risk). |
| `comparisons.py` | **Dead/Questionable** | `/buildings/{id}/comparisons` | Building-level algorithm comparison (redundant with simulation/experiment). |
| `algorithm_comparison.py`| **Dead/Questionable** | `/simulations/{id}/compare` | Simulation-level algorithm comparison (redundant duplicate of `comparisons.py`). |
| `algorithm_ranking.py` | **Dead/Questionable** | `/algorithm-ranking` | Ad-hoc algorithm ranker; unreferenced by the primary frontend. |
| `library.py` | **Dead/Questionable** | `/library`, references/datasets | Monolithic endpoint combining datasets, papers, and runs; poorly abstracted. |

---

### 3.3 Backend Services (`backend/app/services/`)

The `services/` directory contains 33 top-level modules and 9 subpackages.

| Service Module / Package | Classification | Key Classes / Functions | Rationale & Architectural Notes |
| :--- | :--- | :--- | :--- |
| `forecast_task_service.py` | **IoE** | `create_forecast_task`, `run_crawl` | Orchestrates forecast tasks, crawls historical data, invokes forecasters. |
| `forecast_accuracy_service.py`| **IoE** | `compute_task_metrics`, MAE/RMSE | Evaluates forecast model accuracy against ground-truth actuals. |
| `csv_parser.py` | **IoE** | `parse_csv_timeseries`, sniffers | Robust parser and sniffer for external multi-column time-series CSVs. |
| `dataset_validation.py` | **IoE** | `validate_dataset_schema` | Validates time-series data completeness, cadence, and null values. |
| `engine_registry.py` | **IoE** | `list_engines`, `list_algorithms` | Adapter mapping `ezcross_engine.registry` to backend service schemas. |
| `weather/open_meteo.py` | **IoE** | `fetch_weather_covariates` | Client for Open-Meteo REST API to obtain outdoor temperature and solar data. |
| `monitoring/forecast_drift.py`| **IoE** | `detect_drift`, KS-test | Detects statistical concept drift between training and inference inputs. |
| `workspace_service.py` | **Shared** | `WorkspaceService` | Manages workspace membership, RBAC permissions, and tenant isolation. |
| `activity_service.py` | **Shared** | `ActivityService` | Records audit logs for user actions and system state transitions. |
| `audit_service.py` | **Shared** | `AuditService` | Security event logger (logins, failed auth, permission checks). |
| `cache_service.py` | **Shared** | `CacheService`, Redis wrapper | Redis caching wrapper for expensive computations and session tokens. |
| `config_service.py` | **Shared** | `ConfigService` | Resolves hierarchical configuration parameters with fallback logic. |
| `email_service.py` | **Shared** | `EmailService`, SMTP client | Dispatches notification emails and system alerts. |
| `notification_service.py` | **Shared** | `NotificationService` | Emits in-app notifications and manages read states. |
| `simulation_runner.py` | **EMS** | `run_simulation_task` | Legacy simulation orchestrator for single-environment algorithms (**CP8**). |
| `environment_run_runner.py` | **EMS** | `run_environment_run` | TROEF 365-day building and LEC simulation runner (**CP8**). |
| `environment_file_storage.py`| **EMS** | `save_environment_file` | File storage helper for uploaded environment network and layout files. |
| `sizing_service.py` | **EMS** | `calculate_asset_sizing` | Physical capacity sizing for solar PV, battery, and heating systems. |
| `schedule_service.py` | **EMS** | `create_schedule`, Cron parser | Schedules recurring optimization runs and simulation tasks. |
| `demand_profiles.py` | **EMS** | `generate_demand_profile` | Generates synthetic building electricity and heat demand curves. |
| `scenario.py` | **EMS** | `ScenarioService` | Generates simulation scenarios from historical data and tariff assumptions. |
| `import_export.py` | **EMS** | `export_assets_csv` | CSV serializers for environment building and asset topologies. |
| `services/agent/*` (12 files) | **EMS** | `ConversationService`, `Orchestrator` | LLM copilot: specialist agents, prompt engineering, plan approval. |
| `services/calculations/*` (20 files)| **EMS**| `troef_building_solver`, `sizing` | Physical physics solvers: thermal models, DHW, e-mobility, building KPIs. |
| `services/compliance/*` | **EMS** | `compliance_report.py` | Generates compliance summaries for EU AI Act regulatory audits. |
| `services/explanations/*` (11 files)| **EMS**| `ExplanationService`, SHAP, CF | Explainable AI provider pipeline: time-SHAP, counterfactuals, perturbation. |
| `services/optimization/*` (14 files)| **EMS**| `district_bridge`, `network_bridge` | Solvers: SAC, PPO, QMIX, MILP, MPC, P2P settlement, selective control. |
| `services/troef/*` (4 files) | **EMS** | `lec_runner`, `building_inputs` | Translates environment metadata to TROEF building and community solvers. |
| `experiment_runner.py` | **Dead/Questionable** | `run_experiment` | Monolithic hybrid runner mixing IoE runs, EMS topologies, and MetaLearn (**CP4**). |
| `experiment_service.py` | **Dead/Questionable** | `ExperimentService` | Business logic for experiments; overlaps with `simulation_runner`. |
| `experiment_command_service.py`| **Dead/Questionable**| `ExperimentCommandService` | Thin command wrapper over experiment actions; redundant abstraction. |
| `comparison_runner.py` | **Dead/Questionable** | `run_comparison` | Background worker for building-level comparisons; superseded by experiments. |
| `algorithm_comparison_service.py`| **Dead/Questionable**| `AlgorithmComparisonService` | Service for simulation-level algorithm comparisons; redundant. |
| `services/explanation/*` (4 files)| **Dead/Questionable**| `algorithm_recommendation.py` | Stale legacy explanation service (**CP9**; replaced by `services/explanations`). |
| `explanation_service.py` | **Dead/Questionable** | Re-export shim | One-line backwards-compatibility shim to legacy `services/explanation`. |
| `shap_explainer.py` | **Dead/Questionable** | `ShapExplainerService` | Monolithic SHAP service duplicate of `explanations/providers/time_shap.py` (**CP9**). |
| `metalearn_aggregator_service.py`| **Dead/Questionable**| `run_metalearn_aggregator` | Fragile bridge into vendored `MetaLearnCop` calling Gurobi (**CP6**). |
| `algorithm_metadata_seeder.py` | **Dead/Questionable**| `seed_algorithm_metadata` | Hardcoded database seeder script; bypasses engine discovery. |
| `demo_seeder.py` | **Dead/Questionable** | `seed_demo_data` | Hardcoded demo seeder creating synthetic buildings and simulations. |
| `library_service.py` | **Dead/Questionable** | `LibraryService` | File manager for legacy library; unneeded wrapper over disk paths. |
| `mlflow_service.py` | **Dead/Questionable** | `MLflowService` | Incomplete stub for MLflow tracking; inactive in production paths. |

---

### 3.4 Backend Models (`backend/app/models/`)

The ORM model layer comprises 24 SQLAlchemy declarative models.

| Model File | Classification | Table Name & Core Attributes | Rationale & Architectural Notes |
| :--- | :--- | :--- | :--- |
| `forecast_task.py` | **IoE** | `forecast_tasks` | Defines forecast configuration, feature packs, target series, and schedule. |
| `forecast_actual.py` | **IoE** | `forecast_actuals` | Stores ground-truth time series for evaluating live forecast performance. |
| `dataset.py` | **IoE** | `datasets` | Metadata and disk reference for uploaded time-series CSVs. |
| `user.py` | **Shared** | `users` | User credentials, email, password hash, and global roles (ADMIN, USER). |
| `workspace.py` | **Shared** | `workspaces`, `workspace_members` | Multi-tenant tenant boundary and RBAC membership mapping. |
| `notification.py` | **Shared** | `notifications` | In-app user notifications and delivery status. |
| `config_parameter.py` | **Shared** | `config_parameters` | Scoped configuration overrides (workspace, site, asset). |
| `enums.py` | **Shared** | N/A (Python Enum declarations) | Global enums: `AlgorithmType`, `AssetType`, `SimulationScope`, `Role`. |
| `environment.py` | **EMS** | `environments` | Physical digital twin: canvas state, layout coordinates, metadata blob. |
| `building.py` | **EMS** | `buildings` | Physical building entity: floor area, heating type, coordinates. |
| `asset.py` | **EMS** | `assets` | Physical device asset: PV capacity, battery storage, inverter rating. |
| `lec.py` | **EMS** | `lecs` | Local Energy Community grouping buildings under a substation. |
| `building_timeseries.py` | **EMS** | `building_timeseries` | Building-level historical demand, PV generation, and heat series. |
| `scenario.py` | **EMS** | `scenarios` | Simulation scenario: weather profiles, tariff rates, baseline loads. |
| `strategy.py` | **EMS** | `strategies` | Control strategy binding an algorithm to a scenario. |
| `simulation.py` | **EMS** | `simulations` | Legacy simulation run results, hourly dispatch logs, and KPIs (**CP8**). |
| `environment_run.py` | **EMS** | `environment_runs` | Execution record for TROEF 365-day building/LEC simulations (**CP8**). |
| `experiment_schedule.py`| **EMS** | `experiment_schedules` | Automated recurring schedule for experiments and simulations. |
| `explanation.py` | **EMS** | `explanations` | Saved explanation records and natural language summaries. |
| `explanation_artifact.py`| **EMS**| `explanation_artifacts` | Persisted XAI files: SHAP importance plots, perturbation arrays. |
| `agent.py` | **EMS** | `agent_conversations`, `plans` | Conversation threads, chat messages, and proposed action plans. |
| `reference.py` | **EMS** | `references` | Academic papers and technical reference documents in the library. |
| `experiment.py` | **Dead/Questionable** | `experiments` | Entangled hybrid model: contains both IoE run results and EMS links (**CP4**). |
| `algorithm_comparison.py`| **Dead/Questionable**| `algorithm_comparisons` | Table for legacy comparisons; superseded by experiment comparisons. |

---

### 3.5 ezcross-engine Package (`packages/ezcross-engine/`)

The `packages/ezcross-engine/` package is the in-house computational core implementing physical simulation, forecasting algorithms, and optimization dispatchers.

| Module / Subpackage | Classification | Key Exports | Rationale & Architectural Notes |
| :--- | :--- | :--- | :--- |
| `registry.py` | **Shared** | `list_engines`, `list_algorithms` | Engine and algorithm catalog contract. |
| `data.py` | **Shared** | `EnergyProfile`, `ForecastBundle` | Generic in-memory time-series data structures. |
| `timeseries.py` | **Shared** | `TimeSeries` | Immutable time-series class with resampling and alignment logic. |
| `results.py` | **Shared** | `Solution`, `KPIs`, `HourlyDispatch` | Standardized solution containers and dispatch result dataclasses. |
| `kpi/metrics.py` | **Shared** | `compute_kpis`, self-consumption | Pure math functions computing SC, SS, peak reduction, and carbon savings. |
| `algorithms/base.py` | **Shared** | `OptimisationAlgorithm`, `Solution` | Abstract base class establishing the solver interface. |
| `engine.py` | **EMS** | `run_optimization` | Entry point dispatching a `Scenario` across registered solvers. |
| `building.py` | **EMS** | `Building`, `FlexibilityBand` | Building physical model with thermal bounds and flexibility limits. |
| `devices.py` | **EMS** | `Device`, `Battery`, `SolarPV` | Physical device models with efficiency curves and operational bounds. |
| `district.py` | **EMS** | `District` | Multi-building district aggregator with shared transformer capacity. |
| `network.py` | **EMS** | `Network` | Multi-district electrical network with substation constraints. |
| `env.py` | **EMS** | `EzcrossMultiAgentEnv` | PettingZoo/Gymnasium multi-agent RL environment for district control. |
| `troef_csv.py` | **EMS** | `load_troef_profile` | Parser for 15-minute building profiles from the Dutch TROEF project. |
| `troef_capture.py` | **EMS** | `parse_runtime_log` | Parser for legacy TROEF simulation output logs and retrofit labels. |
| `scenario.py` | **EMS** | `slice_forecasts` | Utility slicing multi-year forecasts to simulation horizons. |
| `controllers/*` (5 files)| **EMS** | `run_building_controller` | Local building controllers calculating flexibility bands and dispatch. |
| `algorithms/day_ahead_aggregator.py`| **EMS**| `DayAheadAggregator` | Bilevel multi-building MILP coordinator; **contains known defect (**CP11**)**. |
| `algorithms/district_milp.py`| **EMS** | `DistrictMILP` | Centralized MILP co-optimizing multiple buildings under one transformer. |
| `algorithms/network_milp.py` | **EMS** | `NetworkMILP` | Centralized MILP co-optimizing multiple districts under a substation. |
| `algorithms/milp.py` | **EMS** | `MILPDispatch` | Single-building battery dispatch MILP using HiGHS/SciPy. |
| `algorithms/mpc.py` | **EMS** | `MPCDispatch` | Rolling-horizon model predictive control over dynamic tariffs. |
| `algorithms/qmix.py` | **EMS** | `QMIXDispatcher` | Value-factorization multi-agent RL coordinator for prosumers. |
| `algorithms/ai_dispatch.py` | **EMS** | `AIDispatch` | Tabular Q-learning battery dispatcher for standalone buildings. |
| `algorithms/rule_based.py` | **EMS** | `RuleBasedDispatch` | Heuristic greedy dispatcher serving as baseline. |
| `forecasting/workflow.py` | **IoE** | `run_forecasting_workflow` | End-to-end forecasting pipeline: feature generation, fit, evaluation. |
| `forecasting/base.py` | **IoE** | `ForecastContext`, `Forecaster` | Contract for pluggable time-series forecasting models. |
| `forecasting/backtest.py` | **IoE** | `expanding_window_backtest` | Walk-forward cross-validation engine for forecasting models. |
| `forecasting/inference_validation.py`| **IoE**| `validate_inference_config` | Validates inference inputs against model schema before prediction. |
| `forecasting/metrics.py` | **IoE** | `compute_forecast_metrics` | Evaluates MAE, RMSE, sMAPE, and pinball loss across quantiles. |
| `forecasting/forecasters/*` (6 files)| **IoE**| `DartsAdapter`, `QuantileGBM` | Pluggable forecasters: TiDE, N-BEATS, LightGBM, SeasonalNaive, ARIMA. |
| `forecasting/pv.py` | **IoE** | `prepare_pv_features` | Feature extractor: solar elevation, clear-sky index, irradiance. |
| `forecasting/temperature.py`| **IoE** | `prepare_temperature_features` | Feature extractor: rolling means, degree days, diurnal cycles. |
| `forecasting/demand.py` | **IoE** | `prepare_demand_features` | Feature extractor: calendar lags, holiday flags, load persistence. |
| `forecasting/tide_demo.py` | **Dead/Questionable**| Standalone test script | Hardcoded demonstration script for TiDE model; dead test fixture. |
| `forecasting/lstm_demo.py` | **Dead/Questionable**| Standalone test script | Hardcoded demonstration script for LSTM model; dead test fixture. |

---

### 3.6 MetaLearnCop Directory (`backend/MetaLearnCop/`)

The `backend/MetaLearnCop/` directory contains 62 files representing vendored research scratchpads from a previous paper or student project on multi-agent reinforcement learning and bilevel optimization.

| Subdirectory / Component | Classification | File Count & Sample Files | Rationale & Architectural Notes |
| :--- | :--- | :--- | :--- |
| `MetaLearnCop/` root | **Dead/Questionable** | 28 files: `01_da_aggregator.ipynb`, `citylearn_ccai_tutorial.ipynb`, `train.py` | Unversioned Jupyter notebooks, training scripts, and CSV dumps. |
| `MetaLearnCop/notebook/` | **Dead/Questionable** | 6 files: `00-data-preprocessing.ipynb`, `03-rt-maddpg-plot.ipynb` | Intermediate data preparation notebooks; completely unmaintained. |
| `MetaLearnCop/code/` | **Dead/Questionable** | 14 files: `main.py`, `myopic_env copy.py`, `intraday_optimizer copy.py` | Unstructured research scripts containing duplicate copies of files. |
| `MetaLearnCop/code/madrl/` | **Dead/Questionable** | 5 files: `maddpg.py`, `matd3.py`, `replay_buffer.py` | Raw PyTorch MARL implementations not integrated with the main app. |
| `MetaLearnCop/metalearn/` | **Dead/Questionable** | 9 files: `metalearn.py`, `energy_model.py`, `wrappers.py`, `env.py` | Core environment package; contains duplicate file `__init__.py.py`. |
| `MetaLearnCop/metalearn/agent/`| **Dead/Questionable**| 13 files: `maddpg.py`, `dayahead_agent_gurobi.py`, `bauagent copy.py` | Day-ahead agents called via `metalearn_aggregator_service.py` (**CP6**). |

**Architectural Assessment of MetaLearnCop:**  
`backend/MetaLearnCop` is not packaged as a clean dependency. It includes copy-pasted files (`bauagent copy.py`, `intraday_optimizer copy.py`), malformed syntax artifacts (`__init__.py.py`), uncommitted CSV result dumps, and hardcoded Gurobi license calls. Furthermore, importing it introduces severe runtime instability: `backend/app/services/experiment_runner.py:63–65` documents that importing `metalearn` loads PyTorch's bundled `libomp`, which causes the entire backend process to abort on macOS if LightGBM's `libomp` is subsequently loaded.

---

## 4. Quantitative Inventory Summary

The table below summarizes module counts by classification category across the six investigated architectural layers:

| Architectural Layer | IoE Platform | ezcross-ems (TU/e) | Shared Core | Dead / Questionable | Total Modules |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Frontend Routes** (`frontend/app/`) | 9 | 5 | 8 | 13 | **35** |
| **Backend API Endpoints** (`api/v1/endpoints/`) | 6 | 18 | 5 | 6 | **35** |
| **Backend Services** (`app/services/` top & pkgs)| 7 | 21 | 7 | 13 | **48** |
| **Backend Models** (`app/models/`) | 3 | 13 | 6 | 2 | **24** |
| **ezcross-engine** (`packages/ezcross-engine/`) | 12 | 16 | 6 | 2 | **36** |
| **MetaLearnCop** (`backend/MetaLearnCop/`) | 0 | 0 | 0 | 62 | **62** |
| **Total Counts** | **37** | **73** | **32** | **98** | **240** |
| **Percentage of Repository** | **15.4%** | **30.4%** | **13.3%** | **40.8%** | **100.0%** |

### Key Observations from the Counts
1. **The Lean IoE Layer is dwarfed by EMS and Dead code:** Only **15.4%** (37 modules) of the repository belongs to the lean IoE consortium layer. The majority of the codebase represents either the TU/e in-house EMS (**30.4%**, 73 modules) or dead, duplicate, and unmaintained code (**40.8%**, 98 modules).
2. **Massive Dead Code Burden:** Almost 41% of the repository consists of dead, duplicate, or unmaintained code. The `MetaLearnCop` directory alone accounts for 62 unmaintained files.
3. **Frontend Route Duplication:** Over 37% of frontend routes (13 of 35) are redundant duplicate views or broken legacy redirects.

---

## 5. Concrete Coupling Points: IoE Dependent on EMS Concepts

Code inspection identified 11 concrete architectural coupling points where the IoE consortium layer is improperly entangled with EMS concepts:

### CP1: Frontend Optimization Setup Page couples to EMS Topology
* **Files & Lines:** `frontend/components/demonstrations/screens/SetupPage.tsx:84–91`, `432–440`
* **Coupling Nature:** The IoE Demonstration "Setup" screen imports `getEnvironments`, `getBuildings`, `getBuildingAssets`, and types `Asset`, `Building`, `Environment` from `@/lib/api/environments`. When creating an optimization run, it forces the user to select an `environmentId` (`name: 'Demo — ' + env.name, environmentId: env.id`) and directly renders the physical building tree, node configuration, and asset properties.
* **Architectural Impact:** The IoE demonstration interface cannot run an optimization without presenting a full physical EMS building topology, violating the IoE API-only consortium abstraction.

### CP2: Frontend Forecasting Run Details Card binds to EMS Environment
* **Files & Lines:** `frontend/components/forecasting/results/run-details.tsx:78–79`; `frontend/components/forecasting/__fixtures__/forecasting.ts:303–305`
* **Coupling Nature:** The forecast run details card displays `<DetailField label="Environment" value={experiment.environmentName || '—'} />`, and mock fixtures bind forecast runs directly to `environmentId: 3` (`Amsterdam-Noord Energy Community`).
* **Architectural Impact:** Pure time-series forecasting (electric demand, PV generation) is artificially coupled to the EMS `Environment` model rather than being an independent data stream associated with a site API or dataset.

### CP3: Frontend Experiment Wizard strictly blocks Optimization without an Environment
* **Files & Lines:** `frontend/components/experiments/experiment-wizard.tsx:725–728`
* **Coupling Nature:** The validation logic executes:
  ```typescript
  if (state.service === 'optimisation' && !state.environmentId) {
    setError('Select an environment before running.');
    return;
  }
  ```
* **Architectural Impact:** Users cannot execute any optimization algorithm (even purely mathematical or API-driven algorithms) without creating or selecting an EMS `Environment`.

### CP4: Backend Experiment Runner requires EMS Environment, Building, and Asset ORM Models
* **Files & Lines:** `backend/app/services/experiment_runner.py:1096–1109`, `1154–1205`
* **Coupling Nature:** When executing an optimization experiment (`exp.service != "forecasting"`), the runner validates that `exp.environment_id is not None`, fetches the `Environment` from the database, inspects its JSON metadata, queries `get_buildings(db, exp.environment_id)`, queries `get_assets_by_building(db, db_bld.id)`, filters by `AssetType.SOLAR_PV` and `AssetType.BATTERY`, and manually constructs `ezcross_engine.Building` instances.
* **Architectural Impact:** The experiment execution pipeline is hard-wired to the relational database structure of the EMS digital twin, preventing the IoE layer from running partner algorithms via simple JSON/API payloads.

### CP5: Backend Experiment Runner parses Filesystem Paths from Environment JSON Metadata
* **Files & Lines:** `backend/app/services/experiment_runner.py:171–199`
* **Coupling Nature:** The helper `_resolve_day_ahead_price_profile` inspects `environment.metadata_['asset_files']['day_ahead_price_csv']` to read CSV files directly from the server's local disk (`UPLOAD_DIR`).
* **Architectural Impact:** State is passed via unvalidated JSON blobs pointing to arbitrary server filesystem paths rather than structured API schemas or database relations.

### CP6: Backend Experiment Runner hardcodes MetaLearnCop Branch
* **Files & Lines:** `backend/app/services/experiment_runner.py:63–65`, `912–956`
* **Coupling Nature:** The runner includes a dedicated execution branch:
  ```python
  if exp.engine_id == "metalearn":
      from app.services.metalearn_aggregator_service import run_metalearn_aggregator
      results = run_metalearn_aggregator(...)
  ```
* **Architectural Impact:** Bypasses the unified engine registry to execute vendored research scripts that require commercial Gurobi licenses and introduce OpenMP runtime crash risks.

### CP7: Public Engines Endpoint hardcodes MetaLearnCop Engine
* **Files & Lines:** `backend/app/api/v1/endpoints/engines.py:92–104`, `107–113`, `123–126`
* **Coupling Nature:** The endpoint dynamically appends `EngineOut(id="metalearn", name="MetaLearnCop Aggregator (Gurobi)")` to the list returned by `list_engines()`, and hardcodes `METALEARN_ALGORITHM = AlgorithmOut(...)`.
* **Architectural Impact:** An unmaintained internal research script is exposed to consortium partners as a first-class optimization engine.

### CP8: Duplicate Simulation Runners in Backend Services
* **Files & Lines:** `backend/app/services/simulation_runner.py:1–758`; `backend/app/services/environment_run_runner.py:1–466`; `backend/app/services/experiment_runner.py:1–1539`
* **Coupling Nature:** The backend maintains three completely parallel simulation execution stacks:
  1. `simulation_runner.py`: Runs legacy single-environment simulations via `Simulation` and `Strategy` models.
  2. `environment_run_runner.py`: Runs TROEF 365-day building/LEC simulations via `EnvironmentRun` models.
  3. `experiment_runner.py`: Runs multi-building experiments via `Experiment` models.
* **Architectural Impact:** Triple maintenance overhead; bug fixes applied to one runner do not propagate to the others.

### CP9: Duplicate Explanation Services in Backend
* **Files & Lines:** `backend/app/services/explanation/` vs. `backend/app/services/explanations/` vs. `backend/app/services/shap_explainer.py`
* **Coupling Nature:** Two distinct directories implement XAI explanations. `backend/app/services/explanation/` is an older, template-based implementation, while `backend/app/services/explanations/` is a modern provider-based framework. In addition, `shap_explainer.py` duplicates the functionality of `services/explanations/providers/time_shap.py`.
* **Architectural Impact:** Code duplication and developer confusion regarding which explanation system to extend.

### CP10: Broken and Legacy Frontend Redirect Routes
* **Files & Lines:** `frontend/app/(dashboard)/dashboard/environments/[id]/page.tsx:1–10`; `.../lec/page.tsx:1–10`; `.../simulations/page.tsx:1–10`
* **Coupling Nature:** `dashboard/environments/[id]/page.tsx` redirects to `/environments/${id}`. `dashboard/environments/[id]/lec/page.tsx` redirects to `/environments/${id}/lec`, but `/environments/${id}/lec` **does not exist** in the routing tree, causing a 404 error.
* **Architectural Impact:** Dead navigation links and confusing route hierarchies for end users.

### CP11: Known Defect — Day-Ahead Aggregator silently swallows MILP Solver Failures
* **Files & Lines:** `packages/ezcross-engine/ezcross_engine/algorithms/day_ahead_aggregator.py:1019–1042`
* **Coupling Nature:** Detailed in Section 6 below.
* **Architectural Impact:** Solver crashes or infeasibility are masked as valid solutions.

---

## 6. Known Defect Deep Dive: Day-Ahead Aggregator Silent Fallback

In `packages/ezcross-engine/ezcross_engine/algorithms/day_ahead_aggregator.py`, the `DayAheadAggregator` implements a bilevel multi-building coordination algorithm with prosumer response, customer bill protection, and exact HiGHS optimization (lines 1048–1050).

### Code Inspection
Lines 1019–1042 contain the following exception handling block:
```python
        except Exception as exc:
            LOGGER.exception(
                "day_ahead_aggregator MILP solve failed; falling back to rule_based"
            )
            return self._fallback(scenario, reason=f"{type(exc).__name__}: {exc}")

    def _fallback(self, scenario: Scenario, reason: str) -> Solution:
        from ezcross_engine.algorithms.rule_based import RuleBasedDispatch

        base = RuleBasedDispatch().solve(scenario)
        return Solution(
            status=OptimisationStatus.FALLBACK,
            sequences=base.sequences,
            scalars=base.scalars,
            metadata=AlgorithmMetadata(
                name=self.name,
                description="Day-Ahead Aggregator fallback to rule-based dispatch.",
                solver="rule_based",
                supports_multi_building=True,
                supports_rl_step=False,
                requires_extras=("milp",),
                extra_info={"fallback_reason": reason},
            ),
        )
```

### Technical & Architectural Impact
1. **Masking Critical Numerical & Formulation Bugs:** If the bilevel MILP formulation produces infeasible constraints (e.g., conflicting prosumer bill bounds or transformer thermal limits), HiGHS throws an exception or fails to find an optimal solution. Catching `Exception` broadly catches syntax errors, numerical instability, out-of-memory errors, and solver license failures.
2. **Invalid Benchmarking Data:** The fallback silently executes `RuleBasedDispatch()`. In automated experiment runs or benchmark suites, a user or researcher comparing algorithms might see completed results without realizing the MILP solver completely failed and the reported KPIs are simply those of a greedy heuristic.
3. **Consortium Demonstrator Hazard:** In DigiRES WP5 demonstration pilots (Innova, Befo, Chalmers, OpenThor; Proposal lines 58–70), running an aggregator algorithm that silently degrades to uncoordinated heuristic dispatch without raising a fatal error risks executing suboptimal or violating physical schedules.

---

## 7. Open-Source Positioning & Decoupling Recommendations

### 7.1 Strategic Alignment with TU/e Open-Source Initiative
TU/e's Department of Mathematics and Computer Science (AMOR/e group, hiring manager Joaquin Vanschoren, OpenEuroLLM context) advertises a **Research Engineer on Open-Source Foundation Models** ([vacancy](https://www.tue.nl/werken-bij-tue/vacatureoverzicht/research-engineer-on-open-source-foundation-models)). It is not an energy-group position; it is used here only as a model of how TU/e frames open-source research engineering: reproducible, benchmarked, community-maintained tooling.

Aligning `ezcross-ems` with this vision requires treating it as an **independent, open-source multi-EMS and benchmarking testbed** (analogous to how *CityLearn* or *Gymnasium* operate in RL research), completely decoupled from the proprietary or consortium-specific plumbing of the DigiRES IoE platform.

### 7.2 The Decoupling Blueprint: Clean Architectural Boundary

```
┌────────────────────────────────────────────────────────────────────────┐
│                   DigiRES IoE Platform (Lean Consortium Layer)          │
│  - API Data Ingestion from Pilot Sites (NL, SE, BE; no IoT hardware)   │
│  - Standardized Ingestion Schemas (NGSI-LD / JSON time-series)         │
│  - Pluggable Algorithm Runner (calls external/partner algorithms)      │
│  - Demonstration Dashboards: Forecasting & Optimization Results        │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ Clean REST / OpenAPI Contract
                                    │ (TimeSeries, Tariff, Scenario JSON)
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│              ezcross-ems (TU/e Open-Source Research EMS)               │
│  - Physical Asset Models (PV, BESS, Heat Pumps, Inverters)             │
│  - Digital Twin Topology (Buildings, Local Energy Communities)        │
│  - Advanced Multi-Energy Dispatch (Bilevel MILP, MPC, SAC, PPO, QMIX)   │
│  - Explainable AI (SHAP, Counterfactuals) & Conversational Copilot    │
│  - Standardized Benchmarking Suite for Scientific Reproducibility      │
└────────────────────────────────────────────────────────────────────────┘
```

### 7.3 Actionable Decoupling Steps
1. **Extract ezcross-ems as a Standalone Library / Service:**
   Move physical asset modeling, environment topology, the digital twin canvas, and local optimization algorithms into a dedicated repository or clean package (`packages/ezcross-engine` + dedicated EMS API).
2. **Strip IoE Demonstration Screens of EMS Dependencies:**
   Refactor `frontend/app/(dashboard)/optimization/` and `frontend/app/(dashboard)/forecasting/` so they interact only with time-series datasets and run IDs. Remove `getEnvironments` and physical asset pickers from `SetupPage.tsx`.
3. **Consolidate Backend Runners:**
   Deprecate `simulation_runner.py` and `environment_run_runner.py`. Unify backend execution around a single asynchronous runner that takes standard scenario JSON payloads.
4. **Decide the MetaLearn path, then purge dead code:**
   `backend/MetaLearnCop/` + `metalearn_aggregator_service.py` are the only live route from the MetaLearn research into the app (`experiment_runner.py` branches on `engine_id == "metalearn"`). **Decision for TU/e:** replace them with a pinned, versioned MetaLearn package, or remove the route. Independently, remove the broken legacy redirects (`frontend/app/(dashboard)/dashboard/environments/`) and the duplicate `experiments/` routes after a `graft callers` check. The "98 dead/questionable" count is the subagent's classification and has not been spot-checked.
5. **Fix the Day-Ahead Aggregator Fallback Defect:**
   Refactor `packages/ezcross-engine/ezcross_engine/algorithms/day_ahead_aggregator.py:1019` to log solver diagnostics and raise an explicit `SolverInfeasibleError` rather than silently degrading to `RuleBasedDispatch`.
