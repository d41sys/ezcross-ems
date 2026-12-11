# 0019. Codebase Layering and Monorepo Boundaries

`ezcross-ems` enforces a layered backend (`api` → `services` → `repositories` → `models`), pure calculation modules under `services/calculations/`, explicit monorepo boundaries for standalone packages (`packages/`, `harness/`, `desktop/`), and a domain-grouped Next.js App Router frontend with shared primitives isolated in `frontend/components/ui/`. Automated AST and filesystem conformance tests in [test_architecture_conformance.py](../../backend/tests/test_architecture_conformance.py) ratchet these boundaries in CI so zero new layer violations or circular imports can enter the codebase.

## Context

Issue #7 called for restructuring and standardizing the codebase into clear, industry-standard architectural layers, keeping `services/calculations/` pure, grouping large domains cleanly, keeping frontend routes thin with shared UI isolated in `components/ui/`, preventing circular imports, and ensuring [ARCHITECTURE.md](../ARCHITECTURE.md) matches the real repository tree.

The system-level responsibilities and block boundaries are already recorded in [ADR 0006](0006-separate-ioe-platform-from-ezcross-ems.md), [ADR 0007](0007-ezc-server-agent-host.md), [ADR 0012](0012-desktop-window-electron.md), and the agreed SysML v2 architecture model ([ADR 0014](0014-system-architecture-agreed.md), [architecture/README.md](../architecture/README.md)). What remained undocumented and unguarded in code was the **source-level layering contract** inside the monorepo and an objective baseline of existing exceptions.

## Decision

### 1. Backend Layered Architecture (`backend/app/`)

The FastAPI backend follows a strict downward dependency flow with domain subpackages where functionality grows large:

```text
api/v1/endpoints/  ──►  services/  ──►  repositories/  ──►  models/
        │                   │                 │                ▲
        ▼                   ▼                 ▼                │
    schemas/ ──────────────────────────────────────────────────┘
        │                   │
        │                   ▼
        │          services/calculations/   (pure: zero DB / HTTP / FastAPI / Celery)
        ▼
     core/  (config, database, security, logging, rate_limit, errors, deps)
     tasks/ (Celery workers orchestrating services/ and calculations/)
```

- **Strict directionality rules (enforced by AST tests):**
  - `models/` MUST NOT import `repositories/`, `services/`, or `api/`.
  - `schemas/` MUST NOT import `repositories/`, `services/`, or `api/`.
  - `repositories/` MUST NOT import `services/` or `api/`.
  - `services/` MUST NOT import `api/`.
  - `core/` MUST NOT import `services/`, `api/`, or `tasks/`.
  - `tasks/` MUST NOT import `api/`.
  - `services/calculations/` MUST stay pure: zero imports of `sqlalchemy`, `app.models`, `app.repositories`, `app.api`, `fastapi`, `celery`, `httpx`, `requests`, or `urllib.request`, and zero runtime imports from impure `app.services.*` modules.
  - `backend/app/` MUST NOT use `from sqlalchemy import *` (per `AGENTS.md`).
- **Domain subpackages under `backend/app/services/`:**
  - `services/calculations/` — pure physics, demand, PV, cost, sizing, KPI, and TROEF solver calculations.
  - `services/optimization/` — dispatch algorithms (`algorithms/`), hybrid control (`hybrid/`), benchmarking, counterfactuals, Pareto frontier, P2P settlement.
  - `services/agent/` — agent conversation orchestration, prompt/tool plumbing, cancellation, memory, and workspace context.
  - `services/explanations/` — grounded explanation pipeline and providers (`providers/`).
  - `services/compliance/` — regulatory/compliance report generation.
  - `services/monitoring/` — forecast drift and operational monitoring.
  - `services/troef/` — TROEF building input assembly and LEC simulation orchestration.
  - `services/weather/` — Open-Meteo weather client and caching adapters.
- **Circular imports:**
  - Zero runtime circular imports across the entire `backend/app/` import graph (Tarjan strongly connected component check).
  - Zero cycles (runtime or `TYPE_CHECKING`) in `repositories/`, `schemas/`, `services/calculations/`, `services/`, `api/`, and across the `{api, services, repositories, models}` layer DAG.

### 2. Standalone Packages and Runtime Shells

Each package outside `backend/` and `frontend/` has an explicit boundary:

| Path | Role | Boundary |
|---|---|---|
| `packages/ezcross-engine/` | Extracted energy-engine core (time-series contracts, thermal/district models, dispatch solvers, forecasting, KPIs) | Pure domain library consumed by `backend/` through thin bridges; owns no DB schema or HTTP routes |
| `packages/ems-harness/` | Standalone Python EMS agent harness (constraint-edit MILP via SciPy/HiGHS) | Zero database, zero Gurobi, self-contained CLI and synthetic demo tasks |
| `packages/metalearn/` | Author-owned MetaLearn research package | Excluded from repo lint; do not reformat or alter behavior without its authors; datasets not shipped |
| `harness/packages/ezc-*` | TypeScript/Bun agent workspace (`ezc-ai`, `ezc-core`, `ezc-harness`, `ezc-wire`, `ezc-cli`, `ezc-server`) | Dedicated agent loop and WebSocket host ([ADR 0007](0007-ezc-server-agent-host.md)); decoupled from browser and FastAPI internals |
| `desktop/electron/` | Electron desktop window ([ADR 0012](0012-desktop-window-electron.md)) | Process supervisor + desktop window wrapping local frontend, FastAPI, and Celery |

### 3. Frontend Architecture (`frontend/`)

The Next.js App Router frontend uses thin route files, domain-grouped components, shared design-system primitives, and a centralized modular API layer:

- `frontend/app/` — App Router routes and layouts. Server Components by default; `"use client"` only for interactive state, effects, or browser APIs. Every dashboard route page under `frontend/app/(dashboard)/` MUST have a colocated `loading.tsx`.
- `frontend/components/ui/` — Shared design-system primitives (shadcn/Radix + Tailwind). Raw HTML controls are avoided in favor of `@/components/ui`.
- `frontend/components/<domain>/` — Feature and domain UI modules (`agent/`, `dashboard/`, `energy-system/`, `experiments/`, `explanation-lab/`, `forecasting/`, `optimization/`, `schedules/`, `simulations/`, `workspace/`, etc.).
- `frontend/lib/api/` — Centralized modular REST/SSE client (`index.ts` barrel imported as `@/lib/api`, backed by `core.ts`, `sse.ts`, and domain API modules). No hardcoded backend URLs or manual JWT headers outside this client.
- `frontend/stores/` — Zustand client state stores.
- `frontend/hooks/` — Reusable React hooks.
- `frontend/types/` — Shared TypeScript interfaces and type augmentations.
- `frontend/.dependency-cruiser.js` — Enforces `no-circular` (error) and flags direct `app/` → `components/ui/` imports (warning, nudging routes to compose domain components).

## Baseline Audit (Measured via AST Scan)

The following measurements were captured directly from the live tree at adoption time (283 Python files under `backend/app/`):

| Metric | Measured Baseline | Policy |
|---|---:|---|
| `models/` → `{repositories, services, api}` | 0 | Hard fail (> 0) |
| `schemas/` → `{repositories, services, api}` | 0 | Hard fail (> 0) |
| `repositories/` → `{services, api}` | 0 | Hard fail (> 0) |
| `services/` → `api/` | 0 | Hard fail (> 0) |
| `services/calculations/` → impure/DB/IO/framework | 0 | Hard fail (> 0) |
| `core/` → `{services, api, tasks}` | 0 | Hard fail (> 0) |
| `tasks/` → `api/` | 0 | Hard fail (> 0) |
| `from sqlalchemy import *` in `backend/app/` | 0 | Hard fail (> 0) |
| Runtime import cycles in `backend/app/` (Tarjan SCC) | 0 | Hard fail (> 0) |
| Full AST cycles incl. `TYPE_CHECKING` in `backend/app/` | 1 | Frozen allowlist (`<= 1`, zero new cycles) |
| Dashboard pages missing colocated `loading.tsx` | 0 / 31 | Hard fail (> 0) |
| `frontend/components/ui/` primitive files (`.ts`/`.tsx`) | 154 | Must remain populated |

### Known Legacy Exceptions (Tracked Debt)

These pre-existing patterns are accepted as the measured baseline and tracked under a **strict ratchet policy** (no expansion; shrink incrementally as touched):

1. **Single `TYPE_CHECKING`-only ORM cycle:** `app.models.experiment` ↔ `app.models.forecast_actual` import each other solely inside `if TYPE_CHECKING:` blocks for SQLAlchemy `Mapped[...]` relationship annotations (`from __future__ import annotations`). Zero runtime cycle exists; frozen as the sole allowlisted `TYPE_CHECKING` pair.
2. **Direct `api/` → `models/` and `api/` → `repositories/` imports:** 34 endpoint modules import ORM models directly (often for enums or response typing) and 20 import repositories directly. New business logic MUST live in `services/`; legacy endpoint queries migrate to services as those endpoints are refactored.
3. **Repositories accepting schema DTOs (6 files):** `algorithm_comparison.py`, `dataset_repository.py`, `lec.py`, `reference_repository.py`, `simulation.py`, and `strategy.py` import Pydantic create/update schemas from `app.schemas` (frozen baseline ratchet enforced in `test_architecture_conformance.py`; zero new repositories may import `app.schemas`).
4. **`core/deps.py` ORM imports (1 file):** `app/core/deps.py` imports `User`, `Workspace`, and `WorkspaceMember` from `app.models` to resolve authenticated FastAPI dependencies.
5. **`services/calculations/` type-only config imports (9 files):** 9 calculation modules import `CalculationConfig` from `app.services.config_service` exclusively under `if TYPE_CHECKING:`; runtime execution remains strictly pure.
6. **Dual explanation service packages:** Legacy `backend/app/services/explanation/` (4 files) and compatibility shim `explanation_service.py` coexist with the newer provider-based `backend/app/services/explanations/` (13 files). Consolidate once active explanation branches merge.

## Consequences

- **Automated conformance in CI:** [test_architecture_conformance.py](../../backend/tests/test_architecture_conformance.py) validates directory-to-documentation alignment, all layer directionality rules, calculation purity, `sqlalchemy` star-import bans, Tarjan SCC cycle freedom, frontend structural invariants, and relative ADR/doc links with zero database setup.
- **No disruptive big-bang moves:** Documenting the real structure and enforcing a strict ratchet prevents merge conflicts across parallel feature work while guaranteeing architectural invariants cannot regress.
- **Living documentation:** Any addition or removal of a core monorepo package or backend/frontend layer must update [ARCHITECTURE.md](../ARCHITECTURE.md) and the conformance test in the same PR.
