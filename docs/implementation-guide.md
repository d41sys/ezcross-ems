# DigiRES EMS — Workflow Restructuring Implementation Guide

> Generated 2026-03-29. Use this as the reference for implementing the new workflow.

<!-- AUTO-GENERATED -->
## UI/UX Redesign (2026)

> Last Updated: 2026-03-30 — covers all 31 todos across 8 phases of the major TROEF-aligned redesign.

### Architecture Overview

The redesign replaces the flat 20+-page sidebar with a project-scoped, context-aware TROEF flow:

```
User → Dashboard (project grid)
     → Create Project (name, country)
     → Project Workspace
           ├── Buildings (asset config, CSV upload)
           ├── LECs (building assignment, topology)
           └── Scenarios
                 ├── Strategies tab  (Building/LEC scope, MILP/MPC/Rule-Based)
                 ├── Configuration tab  (asset overrides, tariff preview)
                 ├── Simulation tab  (KPI selection, run, status polling)
                 └── Results tab  (charts, comparison, LLM analysis)
```

**Sidebar behaviour**:
- **Global mode** (outside a project): Projects + Settings only
- **Project mode** (path matches `/dashboard/projects/[id]/…`): Overview, Buildings, LECs, Scenarios

---

### New Route Map

| Route | Purpose |
|---|---|
| `/dashboard` | Project overview grid (cards with KPI cells) |
| `/dashboard/projects/new` | Create project form (name, country) |
| `/dashboard/projects/[projectId]` | Project workspace — scenario overview + stats |
| `/dashboard/projects/[projectId]/buildings` | Buildings list, asset cards, inline edit, CSV upload |
| `/dashboard/projects/[projectId]/lecs` | LEC list, building assignment, network topology diagram |
| `/dashboard/projects/[projectId]/scenarios` | Scenario list with status badges and CRUD |
| `/dashboard/projects/[projectId]/scenarios/[scenarioId]` | 4-tab scenario detail (Strategies / Configuration / Simulation / Results) |
| `/dashboard/settings` | User settings — LLM provider config (OpenAI / Ollama) |
| `/dashboard/buildings` | **Deprecated** → redirects to `/dashboard` |
| `/dashboard/lec` | **Deprecated** → redirects to `/dashboard` |
| `/dashboard/simulation` | **Deprecated** → redirects to `/dashboard` |
| `/dashboard/visualization` | **Deprecated** → redirects to `/dashboard` |
| `/dashboard/building-kpis` | **Deprecated** → redirects to `/dashboard` |
| `/dashboard/lec-kpis` | **Deprecated** → redirects to `/dashboard` |

---

### New Backend Services

| File | Purpose |
|---|---|
| `app/services/csv_parser.py` | TROEF-format CSV parsing; auto-detects 15 min resolution and resamples to 1 h |
| `app/services/tariff_service.py` | Synthetic 8 760 h tariff schedules for NL (EPEX), SE (Nord Pool), BE (Belpex) |
| `app/services/llm_analysis.py` | LLM analysis via OpenAI `/v1/chat/completions` or Ollama `/api/generate` |
| `app/models/user_settings.py` | `UserSettings` ORM model — `llm_provider`, `api_key`, `model` columns |
| `app/api/v1/endpoints/csv_upload.py` | `POST /csv/demand-profile`, `POST /csv/pv-generation` |
| `app/api/v1/endpoints/tariffs.py` | `GET /tariffs/{country}`, `GET /tariffs/{country}/preview` |
| `app/api/v1/endpoints/llm_analysis.py` | `GET /settings/llm`, `PUT /settings/llm`, `POST /simulations/{id}/analyze` |
| `alembic/versions/74be083d52d5_…py` | Migration — adds `user_settings` table |

---

### New Frontend Components & Pages

| Path | Purpose |
|---|---|
| `components/layout/sidebar.tsx` | Context-aware sidebar (rewritten, 298 lines) |
| `app/(dashboard)/dashboard/page.tsx` | Project grid dashboard (rewritten) |
| `app/(dashboard)/dashboard/projects/new/page.tsx` | Create project form |
| `app/(dashboard)/dashboard/projects/[projectId]/page.tsx` | Project workspace |
| `app/(dashboard)/dashboard/projects/[projectId]/buildings/page.tsx` | Buildings + asset management + CSV upload |
| `app/(dashboard)/dashboard/projects/[projectId]/lecs/page.tsx` | LEC management with network diagram |
| `app/(dashboard)/dashboard/projects/[projectId]/scenarios/page.tsx` | Scenario list |
| `app/(dashboard)/dashboard/projects/[projectId]/scenarios/[scenarioId]/page.tsx` | 4-tab scenario detail (1 290 lines) |
| `app/(dashboard)/dashboard/settings/settings-client.tsx` | LLM provider settings UI |
| `components/csv-upload.tsx` | Drag-and-drop CSV upload with WCAG-compliant preview |
| `components/tariff-chart.tsx` | 24 h tariff price chart (Recharts AreaChart) |
| `components/strategy-panel.tsx` | Strategy configuration form (scope/algorithm/BESS constraints) |
| `hooks/use-project-context.tsx` | `ProjectProvider` context + `useProjectContext` hook |

---

### Updated Verification Checklist

#### Backend
- [ ] `alembic upgrade head` succeeds (incl. `user_settings` migration)
- [ ] `unset DATABASE_URL && .venv/bin/pytest --tb=short -q` — all passing tests green
- [ ] `POST /csv/demand-profile` — accepts TROEF CSV, returns 8 760-row profile
- [ ] `GET /tariffs/NL` — returns 8 760-element tariff array
- [ ] `GET /settings/llm` + `PUT /settings/llm` — returns and stores provider config
- [ ] `POST /simulations/{id}/analyze` — calls configured LLM provider and returns markdown

#### Frontend
- [ ] `pnpm typecheck` — 0 errors
- [ ] `pnpm build` — succeeds (no import/lint errors)
- [ ] Full TROEF flow navigable: Dashboard → Create Project → Workspace → Buildings → LECs → Scenarios → Scenario Detail
- [ ] Sidebar shows **global** nav outside a project; **project** nav inside
- [ ] CSV upload (drag-drop, preview, submit) works on Buildings page
- [ ] 4-tab scenario detail: Strategies / Configuration / Simulation / Results all render
- [ ] LLM analysis panel visible in Results tab; "Analyze" button calls backend
- [ ] Comparison mode (delta KPI cards) visible when a second scenario is selected

---

### Architecture Decisions

- **Context-aware sidebar**: two-mode navigation (global vs. project-scoped) via pathname regex — reduces cognitive load from 25+ sidebar items.
- **Simulations inside scenarios**: all four sub-features (Strategies, Configuration, Simulation, Results) are tabs in `[scenarioId]/page.tsx`, not separate routes — eliminates navigation lag and shared-state complexity.
- **CSV-first data input**: demand profiles and PV generation uploaded as TROEF-format CSVs; tariffs auto-load by country — no manual data entry.
- **LLM provider agnostic**: user selects OpenAI or Ollama in Settings; service layer abstracts provider differences — supports both cloud and on-premise deployments.
- **Map deprioritized**: projects are workspaces (name + country), not geographic pins — map UI deferred; country field drives tariff auto-load only.
- **Project-as-workspace root**: every entity (building, LEC, scenario, simulation) is owned by a project; authorization is checked once at project level.

<!-- /AUTO-GENERATED -->

---

## Implementation Checklist

### Phase 1: Database Schema & Models
- [ ] Add new enums (SimulationStatus, SimulationScope, AlgorithmType) to `backend/app/models/enums.py`
- [ ] Create LEC model (`backend/app/models/lec.py`)
- [ ] Create LECBuilding join table (`backend/app/models/lec_building.py`)
- [ ] Create Strategy model (`backend/app/models/strategy.py`)
- [ ] Create Simulation model (`backend/app/models/simulation.py`)
- [ ] Add TROEF battery fields to Asset model (`backend/app/models/asset.py`)
- [ ] Update Scenario model — nullable fields + description + timestamps (`backend/app/models/scenario.py`)
- [ ] Update `backend/app/models/__init__.py` exports
- [ ] Generate and run Alembic migration

### Phase 2: Backend Services & API
- [ ] Create Pydantic schemas: `backend/app/schemas/{lec,strategy,simulation}.py`
- [ ] Modify asset schemas: add TROEF battery fields
- [ ] Create repositories: `backend/app/repositories/{lec,strategy,simulation}.py`
- [ ] Create API endpoints: `backend/app/api/v1/endpoints/{lecs,strategies,simulations}.py`
- [ ] Enhance optimization schemas (`schemas.py`) — soc_initial/terminal, ramp_rate, cycles, transformer_limit
- [ ] Enhance MILP (`milp.py`) — terminal SoC, cycle limit, ramp rate, power limit, transformer limit constraints
- [ ] Enhance KPI suite (`kpi_suite.py`) — peak shaving, transformer utilization
- [ ] Create simulation runner service (`backend/app/services/simulation_runner.py`)
- [ ] Create Celery simulation task (`backend/app/tasks/simulation_task.py`)
- [ ] Register new routers in `backend/app/api/v1/router.py`
- [ ] Run backend tests

### Phase 3: Frontend — Building & LEC Pages
- [ ] Create TypeScript types (`frontend/types/simulation.ts`)
- [ ] Create Buildings page (`frontend/app/(dashboard)/dashboard/buildings/`)
- [ ] Create LEC page (`frontend/app/(dashboard)/dashboard/lec/`)
- [ ] Update sidebar navigation (`frontend/components/layout/sidebar.tsx`)

### Phase 4: Frontend — Simulation & Visualization
- [ ] Restructure Scenarios page (real API, remove localStorage mocks)
- [ ] Create Simulation page (`frontend/app/(dashboard)/dashboard/simulation/`)
- [ ] Create Visualization page (`frontend/app/(dashboard)/dashboard/visualization/`)
- [ ] Create hooks (`frontend/hooks/use-simulations.ts`, `use-scenarios.ts`)

### Phase 5: Frontend — KPI Pages
- [ ] Create Building KPIs page (`frontend/app/(dashboard)/dashboard/building-kpis/`)
- [ ] Create LEC KPIs page (`frontend/app/(dashboard)/dashboard/lec-kpis/`)
- [ ] Update Dashboard home with simulation status
- [ ] Run frontend typecheck and build

---

## Problem Summary

The DigiRES platform has frontend (Next.js 14) and backend (FastAPI) but the **logic flow is wrong**. We need to restructure to match the TROEF-inspired architecture:

**Page hierarchy:** Home -> Building (red) | LEC (blue) -> Simulation (unified) -> Visualization (unified) -> B KPIs (red) | LEC KPIs (blue)

**Data pipeline:** User -> Dashboard -> Scenarios -> Strategies (Building + LEC) -> Assets (PV, BESS) -> Algorithms (Forecasting + Optimization) -> KPIs -> Dashboard

---

## Current State (What Exists)

### Backend Models
- `Project` (id, name, project_type, country, lat, lon, user_id)
- `Building` (id, name, building_type, floor_area, project_id)
- `Asset` (id, name, asset_type, capacity_kw, storage_kwh, efficiency, metadata, project_id, building_id)
- `Scenario` (id, name, strategy, parameters:JSON, results:JSON, project_id)
- Plus: User, DemandProfile, FlexibilityEstimate, MarketService, Revenue, DemoSite, AuditLog

### Backend Services (Working, Keep)
- `services/calculations/forecast_pv.py` — pvlib PV forecasting
- `services/calculations/forecast_demand.py` — TABULA degree-day demand
- `services/optimization/algorithms/milp.py` — scipy linprog MILP (5 vars/hour: gi, ge, bc, bd, soc)
- `services/optimization/algorithms/rule_based.py` — greedy heuristic
- `services/optimization/algorithms/mpc.py` — rolling horizon MPC
- `services/optimization/registry.py` — algorithm auto-discovery
- `services/calculations/kpi_suite.py` — 12-KPI computation

### Frontend Pages (20+ pages)
- Sidebar groups: Overview, Planning, Analysis, Intelligence, Reference
- No Building page, no LEC page, no unified Simulation/Visualization page

### Key Problems
1. No LEC model — only ProjectType enum
2. Scenarios disconnected from optimization
3. No Simulation entity with status tracking
4. Dual KPI computation (5 in scenario.py vs 12 in kpi_suite.py)
5. MILP lacks TROEF constraints (ramp rate, cycle limit, terminal SoC, transformer limit)

---

## New Entity Relationship

```
Project (1)
  +-- (N) Building
  |     +-- (N) Asset (PV, BESS with TROEF params)
  +-- (N) LEC
  |     +-- (N) lec_buildings --> Building (M2M)
  +-- (N) Scenario
        +-- (N) Strategy
              +-- scope=BUILDING --> Building
              |   OR
              +-- scope=LEC --> LEC
              +-- (N) Simulation
                    +-- status, dispatch, kpis, forecast_data
```

---

## Phase 1: Database Schema & Models

### TODO 1.1: New enums in `backend/app/models/enums.py`

Add after `ScenarioStrategy`:

```python
class SimulationStatus(str, enum.Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    INFEASIBLE = "INFEASIBLE"


class SimulationScope(str, enum.Enum):
    BUILDING = "BUILDING"
    LEC = "LEC"


class AlgorithmType(str, enum.Enum):
    RULE_BASED = "RULE_BASED"
    MILP = "MILP"
    MPC = "MPC"
    AUTO = "AUTO"
```

### TODO 1.2: Create `backend/app/models/lec.py`

```python
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class LEC(Base):
    __tablename__ = "lecs"
    __table_args__ = (Index("ix_lecs_project", "project_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000))
    transformer_capacity_kw: Mapped[float] = mapped_column(nullable=False)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
```

### TODO 1.3: Create `backend/app/models/lec_building.py`

```python
from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class LECBuilding(Base):
    __tablename__ = "lec_buildings"
    __table_args__ = (
        UniqueConstraint("lec_id", "building_id", name="uq_lec_building"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lec_id: Mapped[int] = mapped_column(
        ForeignKey("lecs.id", ondelete="CASCADE")
    )
    building_id: Mapped[int] = mapped_column(
        ForeignKey("buildings.id", ondelete="CASCADE")
    )
```

### TODO 1.4: Create `backend/app/models/strategy.py`

```python
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import AlgorithmType, SimulationScope


class Strategy(Base):
    __tablename__ = "strategies"
    __table_args__ = (
        Index("ix_strategies_scenario", "scenario_id"),
        CheckConstraint(
            "(scope = 'BUILDING' AND building_id IS NOT NULL AND lec_id IS NULL) OR "
            "(scope = 'LEC' AND lec_id IS NOT NULL AND building_id IS NULL)",
            name="ck_strategy_scope_target",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    scenario_id: Mapped[int] = mapped_column(
        ForeignKey("scenarios.id", ondelete="CASCADE")
    )
    scope: Mapped[SimulationScope] = mapped_column(nullable=False)
    building_id: Mapped[int | None] = mapped_column(
        ForeignKey("buildings.id", ondelete="SET NULL")
    )
    lec_id: Mapped[int | None] = mapped_column(
        ForeignKey("lecs.id", ondelete="SET NULL")
    )
    algorithm: Mapped[AlgorithmType] = mapped_column(nullable=False)
    parameters: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
```

### TODO 1.5: Create `backend/app/models/simulation.py`

```python
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import SimulationStatus


class Simulation(Base):
    __tablename__ = "simulations"
    __table_args__ = (Index("ix_simulations_strategy", "strategy_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    strategy_id: Mapped[int] = mapped_column(
        ForeignKey("strategies.id", ondelete="CASCADE")
    )
    status: Mapped[SimulationStatus] = mapped_column(
        nullable=False, default=SimulationStatus.PENDING
    )
    algorithm_used: Mapped[str | None] = mapped_column(String(50))
    horizon_hours: Mapped[int] = mapped_column(default=24)

    # Simulation parameters (from TROEF tb_building_sim)
    sim_year: Mapped[int | None] = mapped_column()
    pv_factor: Mapped[float] = mapped_column(default=1.0)
    bess_factor: Mapped[float] = mapped_column(default=1.0)
    power_contract_kw: Mapped[float | None] = mapped_column()

    # Results
    dispatch: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    kpis: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    forecast_data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    solve_time_s: Mapped[float | None] = mapped_column()
    error_message: Mapped[str | None] = mapped_column(String(2000))

    # Timestamps
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
```

### TODO 1.6: Modify `backend/app/models/asset.py`

Add these columns after `building_id`:

```python
    # TROEF battery parameters (nullable, only for BATTERY type)
    soc_min: Mapped[float | None] = mapped_column()
    soc_max: Mapped[float | None] = mapped_column()
    soc_initial: Mapped[float | None] = mapped_column()
    soc_terminal: Mapped[float | None] = mapped_column()
    charge_efficiency: Mapped[float | None] = mapped_column()
    discharge_efficiency: Mapped[float | None] = mapped_column()
    ramp_rate_kw: Mapped[float | None] = mapped_column()
    power_limit_kw: Mapped[float | None] = mapped_column()
    max_cycles_per_day: Mapped[float | None] = mapped_column()
```

### TODO 1.7: Modify `backend/app/models/scenario.py`

Make `strategy`, `parameters`, `results` nullable; add `description` and timestamps:

```python
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import ScenarioStrategy


class Scenario(Base):
    __tablename__ = "scenarios"
    __table_args__ = (Index("ix_scenarios_project", "project_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000))
    # Legacy fields (nullable for backward compat)
    strategy: Mapped[ScenarioStrategy | None] = mapped_column(nullable=True)
    parameters: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    results: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
```

### TODO 1.8: Update `backend/app/models/__init__.py`

```python
from app.models.asset import Asset
from app.models.audit_log import AuditLog
from app.models.building import Building
from app.models.demand_profile import DemandProfile
from app.models.demo_site import DemoSite
from app.models.flexibility import FlexibilityEstimate
from app.models.lec import LEC
from app.models.lec_building import LECBuilding
from app.models.market_service import MarketService
from app.models.project import Project
from app.models.revenue import Revenue
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User

__all__ = [
    "Asset",
    "AuditLog",
    "Building",
    "DemandProfile",
    "DemoSite",
    "FlexibilityEstimate",
    "LEC",
    "LECBuilding",
    "MarketService",
    "Project",
    "Revenue",
    "Scenario",
    "Simulation",
    "Strategy",
    "User",
]
```

### TODO 1.9: Generate Alembic migration

```bash
cd backend && alembic revision --autogenerate -m "add_lec_strategy_simulation_models"
alembic upgrade head
```

---

## Phase 2: Backend Services & API Endpoints

### TODO 2.1: Create `backend/app/schemas/lec.py`

```python
from datetime import datetime

from pydantic import BaseModel, Field


class LECCreate(BaseModel):
    name: str = Field(max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    transformer_capacity_kw: float = Field(gt=0.0)


class LECUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = None
    transformer_capacity_kw: float | None = Field(default=None, gt=0.0)


class LECResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    description: str | None
    transformer_capacity_kw: float
    project_id: int
    building_ids: list[int] = []
    created_at: datetime
    updated_at: datetime


class LECBuildingAdd(BaseModel):
    building_id: int
```

### TODO 2.2: Create `backend/app/schemas/strategy.py`

```python
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import AlgorithmType, SimulationScope


class StrategyCreate(BaseModel):
    name: str = Field(max_length=255)
    scope: SimulationScope
    building_id: int | None = None
    lec_id: int | None = None
    algorithm: AlgorithmType
    parameters: dict[str, Any] | None = None


class StrategyResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    scenario_id: int
    scope: SimulationScope
    building_id: int | None
    lec_id: int | None
    algorithm: AlgorithmType
    parameters: dict[str, Any] | None
    created_at: datetime
```

### TODO 2.3: Create `backend/app/schemas/simulation.py`

```python
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import SimulationStatus


class SimulationCreate(BaseModel):
    horizon_hours: int = Field(default=24, ge=1, le=8760)
    sim_year: int | None = None
    pv_factor: float = Field(default=1.0, ge=0.1, le=10.0)
    bess_factor: float = Field(default=1.0, ge=0.1, le=10.0)
    power_contract_kw: float | None = Field(default=None, gt=0.0)


class SimulationResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    strategy_id: int
    status: SimulationStatus
    algorithm_used: str | None
    horizon_hours: int
    sim_year: int | None
    pv_factor: float
    bess_factor: float
    power_contract_kw: float | None
    kpis: dict[str, Any] | None
    solve_time_s: float | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class SimulationDetail(SimulationResponse):
    dispatch: list[dict[str, Any]] | None
    forecast_data: dict[str, Any] | None


class SimulationStatusResponse(BaseModel):
    id: int
    status: SimulationStatus
    solve_time_s: float | None
    error_message: str | None
```

### TODO 2.4: Modify `backend/app/schemas/asset.py`

Add these fields to the asset create/update/response schemas:

```python
    # TROEF battery parameters
    soc_min: float | None = Field(default=None, ge=0.0, le=1.0)
    soc_max: float | None = Field(default=None, ge=0.0, le=1.0)
    soc_initial: float | None = Field(default=None, ge=0.0, le=1.0)
    soc_terminal: float | None = Field(default=None, ge=0.0, le=1.0)
    charge_efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    discharge_efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    ramp_rate_kw: float | None = Field(default=None, ge=0.0)
    power_limit_kw: float | None = Field(default=None, ge=0.0)
    max_cycles_per_day: float | None = Field(default=None, ge=0.0)
```

### TODO 2.5: Create `backend/app/repositories/lec.py`

Standard async CRUD pattern following existing repo files:
- `create_lec(db, project_id, data) -> LEC`
- `get_lec(db, lec_id) -> LEC | None`
- `get_lecs_by_project(db, project_id) -> list[LEC]`
- `update_lec(db, lec_id, data) -> LEC`
- `delete_lec(db, lec_id) -> None`
- `add_building_to_lec(db, lec_id, building_id) -> LECBuilding`
- `remove_building_from_lec(db, lec_id, building_id) -> None`
- `get_lec_building_ids(db, lec_id) -> list[int]`

### TODO 2.6: Create `backend/app/repositories/strategy.py`

- `create_strategy(db, scenario_id, data) -> Strategy`
- `get_strategy(db, strategy_id) -> Strategy | None`
- `get_strategies_by_scenario(db, scenario_id) -> list[Strategy]`
- `delete_strategy(db, strategy_id) -> None`

### TODO 2.7: Create `backend/app/repositories/simulation.py`

- `create_simulation(db, strategy_id, data) -> Simulation`
- `get_simulation(db, simulation_id) -> Simulation | None`
- `get_simulations_by_strategy(db, strategy_id) -> list[Simulation]`
- `update_simulation_status(db, simulation_id, status, error_message=None) -> Simulation`
- `update_simulation_results(db, simulation_id, dispatch, kpis, forecast_data, solve_time_s, algorithm_used) -> Simulation`
- `delete_simulation(db, simulation_id) -> None`

### TODO 2.8: Create `backend/app/api/v1/endpoints/lecs.py`

```
POST   /projects/{project_id}/lecs              -> LECResponse
GET    /projects/{project_id}/lecs              -> list[LECResponse]
GET    /lecs/{lec_id}                           -> LECResponse
PATCH  /lecs/{lec_id}                           -> LECResponse
DELETE /lecs/{lec_id}                           -> 204
POST   /lecs/{lec_id}/buildings                 -> LECResponse (after adding)
DELETE /lecs/{lec_id}/buildings/{building_id}    -> LECResponse (after removing)
```

### TODO 2.9: Create `backend/app/api/v1/endpoints/strategies.py`

```
POST   /scenarios/{scenario_id}/strategies       -> StrategyResponse
GET    /scenarios/{scenario_id}/strategies       -> list[StrategyResponse]
DELETE /strategies/{strategy_id}                 -> 204
```

### TODO 2.10: Create `backend/app/api/v1/endpoints/simulations.py`

```
POST   /strategies/{strategy_id}/simulations     -> SimulationResponse (creates + enqueues Celery task)
GET    /strategies/{strategy_id}/simulations     -> list[SimulationResponse]
GET    /simulations/{simulation_id}              -> SimulationResponse
GET    /simulations/{simulation_id}/status       -> SimulationStatusResponse
GET    /simulations/{simulation_id}/detail       -> SimulationDetail
POST   /simulations/{simulation_id}/rerun        -> SimulationResponse
DELETE /simulations/{simulation_id}              -> 204
```

### TODO 2.11: Enhance `backend/app/services/optimization/schemas.py`

Add to `AssetSpec`:
```python
    soc_initial: float | None = None
    soc_terminal: float | None = None
    ramp_rate_kw: float | None = None
    max_cycles_per_day: float | None = None
    power_limit_kw: float | None = None
```

Add to `ProblemInputs`:
```python
    transformer_limit_kw: float | None = None
```

Add to `KPIs`:
```python
    peak_shaving_pct: float = Field(default=0.0, ge=0.0)
    transformer_utilization_pct: float | None = None
```

### TODO 2.12: Enhance MILP — `backend/app/services/optimization/algorithms/milp.py`

Add these constraint rows after existing equality constraints:

**Terminal SoC (1 inequality row):**
```python
# soc[H-1] >= soc_terminal_kwh => -soc[H-1] <= -soc_terminal_kwh
if soc_terminal is not None:
    row = np.zeros(N)
    row[_idx(H - 1, SC)] = -1.0
    A_ub_rows.append(row)
    b_ub_vals.append(-soc_terminal_kwh)
```

**Cycle limit (1 inequality row):**
```python
# sum((bc[h] + bd[h]) / cap_kwh) <= max_cycles
if max_cycles is not None and cap_kwh > 0:
    row = np.zeros(N)
    for h in range(H):
        row[_idx(h, BC)] = 1.0 / cap_kwh
        row[_idx(h, BD)] = 1.0 / cap_kwh
    A_ub_rows.append(row)
    b_ub_vals.append(max_cycles)
```

**Ramp rate (2 * (H-1) inequality rows):**
```python
# |battery_power[h] - battery_power[h-1]| <= ramp_rate_kw
# Linearized: (bc[h]-bd[h]) - (bc[h-1]-bd[h-1]) <= ramp_rate_kw
#             (bc[h-1]-bd[h-1]) - (bc[h]-bd[h]) <= ramp_rate_kw
if ramp_rate_kw is not None:
    for h in range(1, H):
        # Forward: net[h] - net[h-1] <= ramp
        row_fwd = np.zeros(N)
        row_fwd[_idx(h, BC)] = 1.0
        row_fwd[_idx(h, BD)] = -1.0
        row_fwd[_idx(h - 1, BC)] = -1.0
        row_fwd[_idx(h - 1, BD)] = 1.0
        A_ub_rows.append(row_fwd)
        b_ub_vals.append(ramp_rate_kw)
        # Backward: net[h-1] - net[h] <= ramp
        row_bwd = np.zeros(N)
        row_bwd[_idx(h, BC)] = -1.0
        row_bwd[_idx(h, BD)] = 1.0
        row_bwd[_idx(h - 1, BC)] = 1.0
        row_bwd[_idx(h - 1, BD)] = -1.0
        A_ub_rows.append(row_bwd)
        b_ub_vals.append(ramp_rate_kw)
```

**Power limit (update bounds):**
```python
# If power_limit_kw is set, use it instead of capacity_kw for charge/discharge bounds
bat_charge_limit = power_limit_kw if power_limit_kw is not None else bat_kw
bat_discharge_limit = power_limit_kw if power_limit_kw is not None else bat_kw
```

**Transformer limit (update bounds):**
```python
# If transformer_limit_kw is set, use it instead of grid_limit_kw
effective_grid_limit = min(glim, transformer_limit_kw) if transformer_limit_kw else glim
```

Then pass A_ub and b_ub to linprog:
```python
A_ub = np.array(A_ub_rows) if A_ub_rows else None
b_ub = np.array(b_ub_vals) if b_ub_vals else None
result = _linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
```

### TODO 2.13: Enhance KPI Suite — `backend/app/services/calculations/kpi_suite.py`

Add to `compute_full_kpi_suite()`:

```python
# Peak shaving (from TROEF TROEF_LEC_data.py)
baseline_peak = max(demand_forecast)
optimized_peak = max(d.grid_import_kw for d in dispatch)
peak_shaving_pct = ((baseline_peak - optimized_peak) / baseline_peak * 100) if baseline_peak > 0 else 0.0

# Peak count (hours exceeding limit)
if transformer_capacity_kw:
    peak_count = sum(1 for d in dispatch if d.grid_import_kw > transformer_capacity_kw)
    transformer_utilization_pct = (optimized_peak / transformer_capacity_kw * 100)
```

### TODO 2.14: Create `backend/app/services/simulation_runner.py`

Central orchestration service:

```python
async def run_simulation(simulation_id: int, db: AsyncSession) -> None:
    """Run a simulation end-to-end."""
    # 1. Load simulation + strategy
    sim = await simulation_repo.get_simulation(db, simulation_id)
    strategy = await strategy_repo.get_strategy(db, sim.strategy_id)

    # 2. Update status to RUNNING
    await simulation_repo.update_simulation_status(db, simulation_id, SimulationStatus.RUNNING)

    try:
        # 3. Load entities based on scope
        if strategy.scope == SimulationScope.BUILDING:
            buildings = [await building_repo.get_building(db, strategy.building_id)]
        else:  # LEC
            lec = await lec_repo.get_lec(db, strategy.lec_id)
            building_ids = await lec_repo.get_lec_building_ids(db, lec.id)
            buildings = [await building_repo.get_building(db, bid) for bid in building_ids]
            transformer_limit = lec.transformer_capacity_kw

        # 4. Load assets for buildings
        assets = []
        for building in buildings:
            building_assets = await asset_repo.get_assets_by_building(db, building.id)
            assets.extend(building_assets)

        # 5. Get project for weather data
        scenario = await scenario_repo.get_scenario(db, strategy.scenario_id)
        project = await project_repo.get_project(db, scenario.project_id)

        # 6. Run forecasts (reuse existing services)
        pv_forecast = forecast_pv(assets, project, sim.horizon_hours)  # apply sim.pv_factor
        demand_forecast = forecast_demand(buildings, project, sim.horizon_hours)

        # 7. Build ProblemInputs
        problem = ProblemInputs(
            project_id=project.id,
            horizon_hours=sim.horizon_hours,
            pv_forecast_p50=[v * sim.pv_factor for v in pv_forecast.p50],
            demand_forecast=demand_forecast.total,
            assets=build_asset_specs(assets, sim.bess_factor),
            tariffs=build_tariff_schedule(project.country, sim.horizon_hours),
            grid_limit_kw=sim.power_contract_kw or 100.0,
            transformer_limit_kw=transformer_limit if strategy.scope == SimulationScope.LEC else None,
        )

        # 8. Select algorithm
        algorithm_name = resolve_algorithm(strategy.algorithm)

        # 9. Run optimization
        solution = registry.get(algorithm_name).solve(problem)

        # 10. Compute full KPIs
        kpis = compute_full_kpi_suite(solution.dispatch, problem, ...)

        # 11. Store results
        await simulation_repo.update_simulation_results(
            db, simulation_id,
            dispatch=[d.model_dump() for d in solution.dispatch],
            kpis=kpis,
            forecast_data={"pv": pv_forecast_summary, "demand": demand_forecast_summary},
            solve_time_s=solution.solve_time_s,
            algorithm_used=solution.algorithm,
        )
        await simulation_repo.update_simulation_status(db, simulation_id, SimulationStatus.COMPLETED)

    except Exception as exc:
        await simulation_repo.update_simulation_status(
            db, simulation_id, SimulationStatus.FAILED, error_message=str(exc)
        )
        raise
```

### TODO 2.15: Create `backend/app/tasks/simulation_task.py`

```python
from app.core.celery_app import celery_app
from app.core.database import async_session_factory
from app.services.simulation_runner import run_simulation


@celery_app.task(bind=True, name="simulation.run", max_retries=0)
def run_simulation_task(self, simulation_id: int) -> dict:
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        async def _run():
            async with async_session_factory() as db:
                await run_simulation(simulation_id, db)
        loop.run_until_complete(_run())
        return {"status": "COMPLETED", "simulation_id": simulation_id}
    except Exception as exc:
        return {"status": "FAILED", "simulation_id": simulation_id, "error": str(exc)}
    finally:
        loop.close()
```

### TODO 2.16: Update `backend/app/api/v1/router.py`

Add imports and include new routers:
```python
from app.api.v1.endpoints import lecs, strategies, simulations

api_router.include_router(lecs.router, prefix="/api/v1", tags=["lecs"])
api_router.include_router(strategies.router, prefix="/api/v1", tags=["strategies"])
api_router.include_router(simulations.router, prefix="/api/v1", tags=["simulations"])
```

### TODO 2.17: Run backend tests

```bash
cd backend && unset DATABASE_URL && .venv/bin/pytest --tb=short -q
```

---

## Phase 3: Frontend — Building & LEC Pages

### TODO 3.1: Create `frontend/types/simulation.ts`

```typescript
export interface LEC {
  id: number
  name: string
  description: string | null
  transformer_capacity_kw: number
  project_id: number
  building_ids: number[]
  created_at: string
  updated_at: string
}

export type SimulationScope = 'BUILDING' | 'LEC'
export type AlgorithmType = 'RULE_BASED' | 'MILP' | 'MPC' | 'AUTO'
export type SimulationStatus = 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED' | 'INFEASIBLE'

export interface Strategy {
  id: number
  name: string
  scenario_id: number
  scope: SimulationScope
  building_id: number | null
  lec_id: number | null
  algorithm: AlgorithmType
  parameters: Record<string, unknown> | null
  created_at: string
}

export interface Simulation {
  id: number
  strategy_id: number
  status: SimulationStatus
  algorithm_used: string | null
  horizon_hours: number
  sim_year: number | null
  pv_factor: number
  bess_factor: number
  power_contract_kw: number | null
  kpis: Record<string, number | null> | null
  solve_time_s: number | null
  error_message: string | null
  started_at: string | null
  completed_at: string | null
  created_at: string
}

export interface SimulationDetail extends Simulation {
  dispatch: Array<{
    hour: number
    pv_kw: number
    battery_charge_kw: number
    battery_discharge_kw: number
    grid_import_kw: number
    grid_export_kw: number
    battery_soc: number
  }> | null
  forecast_data: Record<string, unknown> | null
}

export interface Scenario {
  id: number
  name: string
  description: string | null
  project_id: number
  strategies: Strategy[]
  created_at: string
  updated_at: string
}
```

### TODO 3.2: Create Buildings Page

Create `frontend/app/(dashboard)/dashboard/buildings/page.tsx`:
- Server component wrapping `BuildingsClient`
- Use `ProjectSelector` to pick project
- Fetch `GET /projects/{id}/buildings` for building list
- Fetch `GET /projects/{id}/assets` for per-building assets
- Cards: building name, type badge, floor area, asset count
- Create/Edit modals with form: name, building_type, floor_area_m2
- Per-building asset section: list assets, add PV/BESS with TROEF params
- Create `loading.tsx`, `error.tsx`

### TODO 3.3: Create LEC Page

Create `frontend/app/(dashboard)/dashboard/lec/page.tsx`:
- Server component wrapping `LECClient`
- Use `ProjectSelector` to pick project
- Fetch `GET /projects/{id}/lecs` for LEC list
- Cards: LEC name, transformer capacity, building count
- Create/Edit modals: name, description, transformer_capacity_kw
- Building assignment: fetch project buildings, checkbox list to add/remove from LEC
- Summary section: total PV capacity, total BESS capacity
- Create `loading.tsx`, `error.tsx`

### TODO 3.4: Update Sidebar — `frontend/components/layout/sidebar.tsx`

Replace `navGroups` array:

```typescript
const navGroups: NavGroup[] = [
  {
    title: 'Overview',
    items: [
      { href: '/dashboard',          label: 'Dashboard', icon: <LayoutDashboard .../> },
      { href: '/dashboard/projects', label: 'Projects',  icon: <Folder .../> },
    ],
  },
  {
    title: 'Entities',
    items: [
      { href: '/dashboard/buildings', label: 'Buildings',  icon: <Building2 .../> },  // NEW
      { href: '/dashboard/lec',       label: 'LECs',       icon: <Network .../> },    // NEW
      { href: '/dashboard/map',       label: 'Map',        icon: <Map .../> },
      { href: '/dashboard/assets',    label: 'Assets',     icon: <Zap .../> },
    ],
  },
  {
    title: 'Simulation',
    items: [
      { href: '/dashboard/scenarios',     label: 'Scenarios',     icon: <BarChart2 .../> },
      { href: '/dashboard/simulation',    label: 'Simulation',    icon: <Play .../> },      // NEW Phase 4
      { href: '/dashboard/visualization', label: 'Visualization', icon: <LineChart .../> },  // NEW Phase 4
    ],
  },
  {
    title: 'KPIs',
    items: [
      { href: '/dashboard/building-kpis', label: 'Building KPIs', icon: <Target .../> },   // NEW Phase 5
      { href: '/dashboard/lec-kpis',      label: 'LEC KPIs',      icon: <Target .../> },   // NEW Phase 5
    ],
  },
  {
    title: 'Intelligence',
    items: [
      { href: '/dashboard/forecast',      label: 'Forecasting',   icon: <LineChart .../> },
      { href: '/dashboard/algorithm-lab', label: 'Algorithm Lab', icon: <FlaskConical .../> },
    ],
  },
  {
    title: 'Markets & Revenue',
    items: [
      { href: '/dashboard/markets',     label: 'Markets',     icon: <ShoppingCart .../> },
      { href: '/dashboard/revenue',     label: 'Revenue',     icon: <TrendingUp .../> },
      { href: '/dashboard/costs',       label: 'Costs',       icon: <CreditCard .../> },
      { href: '/dashboard/sensitivity', label: 'Sensitivity', icon: <SlidersHorizontal .../> },
    ],
  },
]
```

Import new icons from lucide-react: `Building2`, `Network`, `Play`

---

## Phase 4: Frontend — Simulation & Visualization Pages

### TODO 4.1: Restructure Scenarios Page

Rewrite `frontend/app/(dashboard)/dashboard/scenarios/scenarios-client.tsx`:
- Scenario list with create/delete
- Per scenario: strategy list
- Add Strategy modal: select scope (Building/LEC), select target entity, select algorithm
- Remove old localStorage mock simulation logic
- API calls: `/projects/{id}/scenarios`, `/scenarios/{id}/strategies`

### TODO 4.2: Create Simulation Page

Create `frontend/app/(dashboard)/dashboard/simulation/`:
- Select scenario -> see strategies
- Per strategy: simulation parameter form:
  - Horizon (24h / 168h / 8760h)
  - PV Factor (0.1-10.0)
  - BESS Factor (0.1-10.0)
  - Year (optional)
  - Power Contract kW (optional)
- "Run Simulation" button -> POST `/strategies/{id}/simulations`
- Status polling with 2s interval -> status badge (Pending/Running/Completed/Failed)
- Simulation history table per strategy

### TODO 4.3: Create Visualization Page

Create `frontend/app/(dashboard)/dashboard/visualization/`:
- Select a completed simulation from dropdown
- **Power Flow Chart**: Recharts stacked area (PV, battery charge/discharge, grid import/export)
  - Reuse chart patterns from existing `algorithm-lab` dispatch chart
- **SoC Chart**: line chart of battery SoC over horizon
- **Price Overlay**: secondary Y axis with import prices
- **Comparison Mode**: multi-select simulations, overlay dispatch curves

### TODO 4.4: Create Hooks

`frontend/hooks/use-simulations.ts`:
```typescript
export function useSimulations(strategyId: number, token: string) { ... }
export function useSimulationStatus(simulationId: number, token: string, enabled: boolean) {
  // Poll every 2s until status is COMPLETED/FAILED/INFEASIBLE
}
export function useSimulationDetail(simulationId: number, token: string) { ... }
```

`frontend/hooks/use-scenarios.ts`:
```typescript
export function useScenarios(projectId: number, token: string) { ... }
export function useStrategies(scenarioId: number, token: string) { ... }
```

---

## Phase 5: Frontend — KPI Pages

### TODO 5.1: Building KPIs Page

Create `frontend/app/(dashboard)/dashboard/building-kpis/`:
- Select building -> list all BUILDING-scoped simulations for that building
- KPI cards: self-sufficiency, self-consumption, total cost, CO2 savings, peak shaving, payback
- Comparison table: side-by-side KPIs from different simulations
- Bar chart: KPI comparison across simulations
- Excel export button

### TODO 5.2: LEC KPIs Page

Create `frontend/app/(dashboard)/dashboard/lec-kpis/`:
- Select LEC -> list all LEC-scoped simulations
- Aggregated KPI cards: self-sufficiency, total cost, transformer utilization, peak shaving
- Per-building breakdown table (expandable rows showing individual building contributions)
- Comparison across simulations

### TODO 5.3: Update Dashboard Home

Modify `frontend/app/(dashboard)/dashboard/page.tsx`:
- Add latest simulation status summary
- Quick links to Building KPIs and LEC KPIs pages
- Show recent simulations with status badges

---

## What Stays Unchanged

- Auth (JWT + NextAuth), all auth endpoints & middleware
- Forecasting services (forecast_pv.py, forecast_demand.py, outdoor_temperature.py)
- Optimization registry, selective_control, algorithm auto-discovery
- rule_based.py and mpc.py (minor constraint additions only)
- All market, revenue, cost, sensitivity, agent, demo, NGSI-LD endpoints
- Frontend: lib/api.ts, all shadcn/ui components, chart components, layout shell, project-selector
- Docker Compose, Redis, Celery infrastructure

## What Gets Deprecated (Keep, Stop Using)

- `backend/app/services/scenario.py` — old compute_scenario_kpis()
- `backend/app/services/pipeline.py` — replaced by simulation_runner.py
- `frontend/lib/simulation.ts` — localStorage mock simulation

---

## TROEF Reference: Exact Math Formulations

### Building-Level Objective (from R3_FB_Building_day.py)
```
MINIMIZE: sum_t P_exp[t]  (minimize export)
```

### LEC-Level Objective (from TROEF_LEC_opt_model.py)
```
MINIMIZE:
  sum_t dT[t] * price[t] * (PS_imp[t] - PS_exp[t] * 0.000001)
  + sum_{i,t} 100 * (1 - alpha[i,t])     # PV curtailment penalty
  + sum_{i,t} 1000 * (1 - beta[i,t])     # demand response penalty
```

### Key Constraints
1. **Power Balance per house:** PH[i,t] = -alpha[i,t]*PV[i,t] + beta[i,t]*PD[i,t] + Pess_ch[i,t] - Pess_dis[i,t]
2. **LEC Balance:** PS_imp[t] - PS_exp[t] = sum_i PH[i,t]
3. **SoC Evolution:** SoC[i,t] = SoC[i,t-1] + (dT/EC[i]) * (Pess_ch*eff_ch - Pess_dis/eff_dis)
4. **SoC Bounds:** SoC_min <= SoC[i,t] <= SoC_max
5. **Charge/Discharge Limits:** Pess_ch[i,t] <= mu[i,t]*Pess_limit; Pess_dis[i,t] <= (1-mu[i,t])*Pess_limit
6. **Ramp Rate:** |Pess_net[i,t] - Pess_net[i,t-1]| <= ramp[i] * Pess_limit[i]
7. **Cycle Limit:** sum_t (ch+dis)*dT / EC <= E_cycle * BESS_used
8. **Terminal SoC:** SoC[i,T] = SoC_ini[i]
9. **Transformer Limit:** PS_imp[t] <= PS_limit; PS_exp[t] <= PS_limit

### KPIs (from TROEF_LEC_data.py)
- **Self-Consumption:** SC = sum(min(PD_actual+Pess_ch, PV_actual)) / sum(PV_actual) * 100
- **Self-Sufficiency:** SS = sum(P_SC) / sum(PD_actual) * 100
- **Energy Cost:** sum_t dT[t]*price[t]*(PS_imp[t] - PS_exp[t]*0.000001)
- **CO2 Footprint:** sum_t dT[t]*PS_imp[t]*CO2_factor[t]
- **BESS Utilization:** sum_t |Pess[i,t]|*dT / (EC[i]*E_cycle[i]) * 100
- **Peak Shaving:** count(P_grid > PS_limit) before vs after optimization

---

## Verification Checklist

### Backend
- [ ] `alembic upgrade head` succeeds
- [ ] `pytest --tb=short -q` all pass
- [ ] LEC CRUD works (create, add buildings, remove)
- [ ] Strategy CRUD within scenarios works
- [ ] Simulation lifecycle: create -> PENDING -> run -> COMPLETED with KPIs
- [ ] MILP with terminal SoC, ramp rate, cycle limit constraints produces optimal results
- [ ] LEC-scope simulation aggregates across buildings correctly

### Frontend
- [ ] `pnpm typecheck` passes
- [ ] `pnpm lint` passes
- [ ] `pnpm build` succeeds
- [ ] Building page: CRUD buildings, manage assets with battery params
- [ ] LEC page: CRUD LECs, assign buildings
- [ ] Simulation page: create and run simulations, status updates
- [ ] Visualization page: power flow and SoC charts render correctly
- [ ] Building KPIs page: shows per-building simulation results
- [ ] LEC KPIs page: shows aggregated LEC simulation results
