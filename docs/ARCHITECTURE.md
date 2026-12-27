# ezcross-ems Architecture

`ezcross-ems` is the TU/e lab Energy Management System (EMS) for simulation, forecasting, optimization, explainability, research archiving, and AI-assisted energy-flexibility workflows. It is independent of the DigiRES IoE platform and supports DigiRES only as an algorithm provider ([ADR 0006](adr/0006-separate-ioe-platform-from-ezcross-ems.md), [ADR 0016](adr/0016-ioe-algorithm-direction.md)).

- **System architecture (agreed SysML v2 model):** [docs/architecture/README.md](architecture/README.md) ([ADR 0014](adr/0014-system-architecture-agreed.md))
- **Codebase layering & conformance rules:** [ADR 0019](adr/0019-codebase-layer-architecture.md)
- **Automated conformance checks:** [backend/tests/test_architecture_conformance.py](../backend/tests/test_architecture_conformance.py) and [frontend/.dependency-cruiser.js](../frontend/.dependency-cruiser.js)

## System Overview

```text
┌──────────────────────────────────────────────────────────────────────┐
│                   Browser or Electron Desktop Shell                  │
│                        (`desktop/electron/`)                         │
│     Next.js 16 (App Router) · React 19 · Tailwind CSS 4 · Zustand    │
│     ECharts · MapLibre GL + deck.gl · React Flow · TanStack Query    │
└───────────────────┬───────────────────────────────┬──────────────────┘
                    │ HTTPS / JWT / SSE             │ WebSocket (`ezc-wire`)
                    ▼                               ▼
┌────────────────────────────────────┐   ┌─────────────────────────────┐
│          FastAPI Backend           │◄──│  `ezc-server` (Bun Host)    │
│           (`backend/app/`)         │   │  (`harness/packages/ezc-*`) │
│  Pydantic v2 · SQLAlchemy 2.0 async│   └─────────────────────────────┘
│  Pure calculations · Domain svcs   │
│  Consumes `packages/ezcross-engine`│
└───────────────────┬────────────────┘
                    │ async / Celery
                    ▼
┌────────────────────────────────────┐
│     PostgreSQL 16 + Redis + Celery │
│   (relational store, cache, queue) │
└────────────────────────────────────┘
```

## Repository Structure

Every core directory listed below is verified against the live tree by `backend/tests/test_architecture_conformance.py`:

```text
ezcross-ems/
├── backend/
│   ├── alembic/                    # Auto-generated Alembic migrations (never hand-edited)
│   ├── app/
│   │   ├── api/                    # FastAPI routers & versioned endpoints (api/v1/endpoints/)
│   │   ├── core/                   # Config, DB session, security, logging, rate limiting, deps
│   │   ├── models/                 # SQLAlchemy 2.0 async ORM models & enums
│   │   ├── repositories/           # Data-access layer over SQLAlchemy models
│   │   ├── schemas/                # Pydantic v2 request/response schemas per domain
│   │   ├── services/               # Domain orchestration & business logic
│   │   │   ├── agent/              # Agent conversation, tools, memory, cancellation
│   │   │   ├── calculations/       # Pure calculation functions (no DB / HTTP / framework IO)
│   │   │   ├── compliance/         # Regulatory & compliance report generation
│   │   │   ├── explanations/       # Grounded explanation pipeline & providers
│   │   │   ├── monitoring/         # Forecast drift & monitoring checks
│   │   │   ├── optimization/       # Dispatch algorithms, hybrid control, Pareto, settlement
│   │   │   ├── troef/              # TROEF building & LEC simulation adapters
│   │   │   └── weather/            # Open-Meteo weather adapters
│   │   └── tasks/                  # Celery background task definitions & async bridge
│   └── tests/                      # Pytest suite (incl. AST architecture conformance tests)
├── frontend/
│   ├── app/                        # Next.js App Router pages, layouts, colocated loading.tsx
│   ├── components/
│   │   ├── ui/                     # Shared design-system primitives (shadcn/Radix + Tailwind)
│   │   └── <domain>/               # Domain UI (agent, dashboard, energy-system, experiments,
│   │                               # explanation-lab, forecasting, optimization, schedules, ...)
│   ├── hooks/                      # Reusable React hooks
│   ├── lib/
│   │   └── api/                    # Centralized modular REST/SSE client (index.ts, core.ts, ...)
│   ├── stores/                     # Zustand client state stores
│   └── types/                      # Shared TypeScript domain types
├── harness/
│   └── packages/                   # Bun/TypeScript EMS agent workspace (`ezc-*`)
│       ├── ezc-ai/                 # Model & auth store, Anthropic / OpenAI-compatible streams
│       ├── ezc-cli/                # Terminal client (`ezc`)
│       ├── ezc-core/               # Core agent execution loop
│       ├── ezc-harness/            # Session lifecycle, extensions, EMS forecast tools
│       ├── ezc-server/             # Dedicated Bun WebSocket agent host (ADR 0007)
│       └── ezc-wire/               # Typed JSON WebSocket wire protocol frames
├── packages/
│   ├── ezcross-engine/             # Extracted Python energy-engine core (dispatch, forecasting, KPIs)
│   ├── ems-harness/                # Standalone Python constraint-edit MILP agent harness (no DB)
│   └── metalearn/                  # Author-owned MetaLearn research package (lint-excluded)
├── desktop/
│   └── electron/                   # Electron desktop shell wrapping local web + API + Celery (ADR 0012)
└── docs/
    ├── ARCHITECTURE.md             # This codebase architecture overview
    ├── adr/                        # Architecture Decision Records (0001–0019+)
    └── architecture/               # Agreed SysML v2 system model and diagrams (ADR 0014)
```

## Layer Boundaries

### Backend (`backend/app/`)

Dependency direction flows strictly downward:

```text
api/v1/endpoints/  ──►  services/  ──►  repositories/  ──►  models/
                            │
                            └──►  services/calculations/   (pure functions)
```

- **Endpoints (`backend/app/api/`)** handle HTTP routing, Pydantic input/output serialization, auth dependencies (`core/deps.py`), and response status mapping. Business logic belongs in `backend/app/services/`.
- **Services (`backend/app/services/`)** implement domain workflows and orchestrate repositories, pure calculations, `packages/ezcross-engine/`, and background tasks. Services MUST NOT import `app.api`.
- **Pure calculations (`backend/app/services/calculations/`)** contain deterministic physics, demand profiles, PV forecasting, sizing, KPI, and solver calculations. They MUST NOT import `sqlalchemy`, `app.models`, `app.repositories`, `app.api`, `fastapi`, `celery`, `httpx`, `requests`, or `urllib.request`.
- **Repositories (`backend/app/repositories/`)** encapsulate async SQLAlchemy queries. Repositories MUST NOT import `app.services` or `app.api`.
- **Models (`backend/app/models/`)** define SQLAlchemy 2.0 ORM tables and domain enums. Models MUST NOT import `app.repositories`, `app.services`, or `app.api`.
- **Schemas (`backend/app/schemas/`)** define Pydantic v2 contracts per domain. Schemas MUST NOT import `app.repositories`, `app.services`, or `app.api`.
- **Core (`backend/app/core/`)** holds configuration, database session factory, JWT/password security, rate limiting, logging, and error types. Core MUST NOT import `app.services`, `app.api`, or `app.tasks`.
- **Tasks (`backend/app/tasks/`)** wrap long-running computations (8,760-step demand profiles, experiments, simulations, SHAP/explanations, schedules, agent runs) for Celery workers. Tasks MUST NOT import `app.api`.
- **No star imports from SQLAlchemy:** `from sqlalchemy import *` is banned across `backend/app/`.
- **Cycle freedom:** Runtime imports across `backend/app/` must form a DAG (zero circular imports, verified via Tarjan SCC). See [ADR 0019](adr/0019-codebase-layer-architecture.md) for the exact AST baseline and ratchet policy.

### Frontend (`frontend/`)

- **App Router (`frontend/app/`):** Server Components by default; `"use client"` only where client state, effects, or browser APIs are required. Every dashboard page under `frontend/app/(dashboard)/` includes a colocated `loading.tsx`.
- **Design system primitives (`frontend/components/ui/`):** Single home for shared shadcn/Radix UI primitives. Domain components under `frontend/components/<domain>/` compose these primitives rather than raw HTML inputs/buttons/cards.
- **API access (`frontend/lib/api/`):** Modular domain clients re-exported through `frontend/lib/api/index.ts` (`@/lib/api`), backed by `frontend/lib/api/core.ts` and `frontend/lib/api/sse.ts`. No component should hardcode backend URLs or manually attach JWT headers.
- **State, hooks, and types:** Client state in `frontend/stores/`, reusable hooks in `frontend/hooks/`, and shared domain types in `frontend/types/`.
- **Dependency hygiene:** `frontend/.dependency-cruiser.js` forbids circular dependencies (`no-circular`) and warns when `app/` routes bypass domain components to import `components/ui/` directly.

## Core Feature Domains

- **Environments & Spatial Site Editor:** District/building topology, interactive MapLibre GL + deck.gl + React Flow canvases, asset inventories (PV, BESS, EV chargers, heat pumps, CHP, HVAC), and CSV/GeoJSON import/export.
- **Demand & PV Profiles:** Hourly 8,760-step or 24h profiles (space heating, DHW, cooling, electricity, e-mobility, PV generation) computed via pure calculation modules and Celery tasks.
- **Forecasting:** Multi-horizon forecast tasks, accuracy tracking, drift monitoring, and integration with `packages/ezcross-engine/` and `packages/metalearn/`.
- **Dispatch & System Optimization:** Greedy, tariff-cost LP/MILP, rolling MPC, export-minimization MILP, QMIX RL, hybrid control, Pareto frontier, P2P settlement, and algorithm comparison ([ADR 0017](adr/0017-keep-dispatch-by-objective.md)).
- **Explainability (XAI):** Grounded explanation artifacts, counterfactual analysis, SHAP attribution, and rule extraction (`services/explanations/`).
- **AI Agent Workbench:** Interactive EMS forecasting and research agent hosted by `harness/packages/ezc-server/` over WebSocket frames (`ezc-wire`), plus standalone constraint-edit evaluation in `packages/ems-harness/`.
- **Workspaces, Library, Schedules & Compliance:** Multi-workspace isolation, dataset/reference archive, recurring schedules, notifications, activity audit logs, and compliance reports.

## Request Flows

### Page Load (Server Component → FastAPI)
```text
Browser → Next.js App Router → auth session → @/lib/api (Authorization: Bearer JWT)
  → FastAPI endpoint → Service → Repository → Async SQLAlchemy → PostgreSQL → JSON → React render
```

### Mutation (Client Component → FastAPI)
```text
User action → TanStack Query mutation → @/lib/api (POST/PATCH/DELETE)
  → FastAPI endpoint → Pydantic v2 validation → Service → Repository → PostgreSQL
  → JSON response → Query cache invalidation → UI update
```

### Heavy Async Calculation (Celery + Redis)
```text
FastAPI endpoint → Service dispatches Celery task → Redis broker → Celery worker
  → Pure calculation (`services/calculations/` or `ezcross-engine`) → Persist results in PostgreSQL
  → Frontend polls status or subscribes via SSE (`frontend/lib/api/sse.ts`)
```

### Live Agent Session (`ezc-server` WebSocket Handshake, ADR 0007)
```text
Frontend → POST /api/v1/agent/ws-ticket (JWT) → FastAPI stores 60s single-use ticket in Redis
  → Browser opens WebSocket to `ezc-server` with `hello { proto, ticket }`
  → `ezc-server` redeems ticket via FastAPI (`X-EZC-Server-Secret`) → binds per-user `AgentSession`
  → Bidirectional `ezc-wire` frames (`prompt`, `approve`, `abort`, streaming events)
```

The panel uses this path by default; a frontend built with `NEXT_PUBLIC_EZC_WIRE_SOURCE=0` keeps the Python agent, as the lab server does. The desktop app starts `ezc-server` itself on port 8790.

With `EZC_MODEL=codex/…`, `omp/…` or `claude-code/…`, `ezc-server` gets its model from an agent process on the same machine (Agent Client Protocol), one per conversation. `harness/packages/ezc-ai/src/providers/acp-agents.ts` holds each agent's command and lock-down: none gets its own tools, only the EMS tools, so approvals, Stop and the session log stay in `ezc-server`, and a call to anything else ends the run. The exception is Codex's own lookup of MCP resources, which it cannot switch off and which only reads our server. Codex keeps its login in `~/.ezcross-agent/codex`, never in the user's `~/.codex`. When it has none, the session state carries `signIn` and the `sign_in` frame opens the ChatGPT page; this is offered only while the host listens on loopback.

## Auth & Deployment

1. `POST /api/v1/auth/register` hashes credentials with `bcrypt` and stores the user.
2. `POST /api/v1/auth/login` verifies credentials and returns JWT access/refresh tokens.
3. NextAuth (`frontend/app/api/auth/[...nextauth]/route.ts`) exchanges credentials with FastAPI and manages browser sessions.
4. FastAPI `app/core/deps.py` decodes JWTs and injects the current user and workspace membership into protected endpoints.
5. `ezcross-ems` runs identically on a researcher's machine (local browser or `desktop/electron/` shell) and on a lab server, keeping local and server data stores separate ([ADR 0009](adr/0009-run-locally-and-on-a-lab-server.md), [ADR 0010](adr/0010-keep-local-and-server-data-separate.md), [ADR 0012](adr/0012-desktop-window-electron.md)).

## Key Technology & Architecture Decisions

| Area | Choice | Rationale |
|---|---|---|
| Frontend | Next.js 16 (App Router) + React 19 + TypeScript | Server Components by default, colocated loading/error boundaries, typed API client |
| Visualization & Spatial | ECharts, MapLibre GL + deck.gl, React Flow, Three.js | High-density 8,760-step time-series charts, GPU-accelerated maps, interactive topology editors |
| Backend | FastAPI + Pydantic v2 + SQLAlchemy 2.0 async | Strong Python scientific/optimization ecosystem, typed schemas, explicit async SQL |
| Migrations | Alembic (auto-generated) | Versioned PostgreSQL 16 schema evolution without hand-edited migration drift |
| Async Jobs | Celery + Redis | Offloads 8,760-step profiles, MILP/RL optimization, and SHAP workloads from HTTP workers |
| Energy Engine | `packages/ezcross-engine/` | Single algorithm & contract library shared across backend bridges and research notebooks |
| AI Agent Host | Bun workspace (`harness/packages/ezc-*`) | Dedicated multi-user WebSocket host (`ezc-server`) decoupled from browser and FastAPI ([ADR 0007](adr/0007-ezc-server-agent-host.md)) |
| Desktop Shell | Electron (`desktop/electron/`) | Wraps the same web UI + local FastAPI/Celery stack with isolated desktop auth profile ([ADR 0012](adr/0012-desktop-window-electron.md)) |
| Conformance | AST pytest suite + `dependency-cruiser` | Zero-DB CI enforcement of backend layering, calculation purity, cycle freedom, and tree-to-doc alignment ([ADR 0019](adr/0019-codebase-layer-architecture.md)) |
