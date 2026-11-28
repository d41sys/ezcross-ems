# DigiRES

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-App%20Router-000000?logo=nextdotjs&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Conventional Commits](https://img.shields.io/badge/commits-conventional-FE5196?logo=conventionalcommits&logoColor=white)
[![Code of Conduct](https://img.shields.io/badge/code%20of%20conduct-Contributor%20Covenant%202.1-4baaaa.svg)](CODE_OF_CONDUCT.md)

**DigiRES** is an EU-funded Flexibility-as-a-Service (FaaS) platform for planning and optimizing multi-energy flexibility in districts. Inspired by [nPro.energy](https://npro.energy).

---

## Table of Contents

- [Overview](#overview)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
  - [Prerequisites](#prerequisites)
  - [Environment Setup](#environment-setup)
  - [Running the Platform](#running-the-platform)
- [Development](#development)
  - [Frontend](#frontend)
  - [Backend](#backend)
  - [Database Migrations](#database-migrations)
  - [Seed Data](#seed-data)
- [Testing](#testing)
- [Architecture](#architecture)
- [Feature Modules](#feature-modules)
- [API](#api)
- [Git Workflow](#git-workflow)
- [Contributing, Conduct & Security](#contributing-conduct--security)
- [Implementation Progress](#implementation-progress)

---

## Overview

DigiRES enables district energy planners to:

- Model districts with buildings and energy assets on an interactive map
- Generate hourly demand profiles (space heating, DHW, cooling, electricity)
- Calculate per-asset and portfolio flexibility (Solar PV, BESS, EV, Heat Pump, CHP)
- Compare energy market services across NL, SE, and BE
- Run scenario comparisons (self-consumption vs. market-maximizer vs. balanced)
- Project 12-month revenue streams across market services

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | Next.js 14 (App Router), TypeScript, Tailwind CSS, Recharts, Leaflet |
| Auth | NextAuth v5 (credentials provider → FastAPI JWT) |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2.0 async, Pydantic v2, Alembic |
| Database | PostgreSQL 16 |
| Cache / Queue | Redis 7 + Celery |
| Testing | Vitest + Playwright (frontend), pytest + pytest-asyncio (backend) |
| Linting | ESLint / Ruff / mypy |
| Infrastructure | Docker Compose |

---

## Project Structure

```
.
├── docker-compose.yml        # PostgreSQL 16 + Redis 7
├── frontend/                 # Next.js 14 application
│   ├── app/                  # App Router pages (auth + dashboard)
│   ├── components/           # Shared UI primitives and layout
│   ├── lib/                  # API client, auth helpers, constants
│   └── types/                # Shared TypeScript types
└── backend/                  # FastAPI application
    ├── app/
    │   ├── api/v1/endpoints/ # Route handlers (thin layer)
    │   ├── services/         # Business logic + pure calculations
    │   ├── repositories/     # Database access layer
    │   ├── models/           # SQLAlchemy ORM models
    │   ├── schemas/          # Pydantic request/response schemas
    │   └── core/             # Config, DB session, security, deps
    ├── alembic/              # Database migrations
    └── tests/                # pytest test suite
```

---

## Getting Started

### Prerequisites

- **Node.js** 22.13+ (22.x), 24.x, or 26+ and **pnpm** ≥ 9; frontend Docker images use Node 22.
- **Python** ≥ 3.12
- **Docker** and **Docker Compose**

### Environment Setup

```bash
# Backend
cp backend/.env.example backend/.env
# Fill in SECRET_KEY (any random string ≥ 32 chars)

# Frontend
cp frontend/.env.example frontend/.env.local
# Fill in NEXTAUTH_SECRET (any random string ≥ 32 chars)
```

### Running the Platform

**1. Start infrastructure (PostgreSQL + Redis)**

```bash
docker compose up -d
```

**2. Backend**

```bash
cd backend
pip install -e ".[dev]"
alembic upgrade head
python -m app.seed          # seed demo data (idempotent)
uvicorn app.main:app --reload --port 8000 --http h11
```

**3. Frontend**

```bash
cd frontend
pnpm install
pnpm dev
```

The app is now available at [http://localhost:3000](http://localhost:3000).  
API docs (Swagger UI) at [http://localhost:8000/docs](http://localhost:8000/docs).

**Demo credentials:** `demo@digires.eu` / `demo1234`

---

## Development

### Frontend

```bash
cd frontend
pnpm dev          # dev server on :3000
pnpm build        # production build
pnpm lint         # ESLint
pnpm typecheck    # tsc --noEmit
```

### Backend

```bash
cd backend
uvicorn app.main:app --reload --port 8000 --http h11
ruff check . && ruff format .   # lint + format
mypy app/                        # type check
```

> **Note:** Always run backend commands from the `backend/` directory so pydantic-settings can locate `.env`.

### Database Migrations

```bash
cd backend
alembic upgrade head                          # apply all migrations
alembic revision --autogenerate -m "message"  # generate a new migration
```

### Seed Data

The seed script (`app/seed.py`) is idempotent and creates:

- 1 demo user (`demo@digires.eu`)
- 11 market services across NL, SE, and BE
- 4 demo sites

---

## Testing

### Backend

```bash
cd backend
pytest                                                  # all tests
pytest tests/path/test_file.py::test_name              # single test
pytest --cov=app                                        # with coverage
pytest tests/services/calculations/test_flexibility.py -v  # flexibility only
```

### Frontend

```bash
cd frontend
pnpm test         # Vitest unit tests
pnpm test:e2e     # Playwright E2E tests
```

Current backend test count: **36 tests passing** (auth, projects, buildings, assets, flexibility).

---

## Architecture

![Architecture: the Next.js frontend calls the FastAPI backend over HTTPS with a JWT; the backend reads and writes PostgreSQL asynchronously and enqueues heavy jobs on Redis, where a Celery worker picks them up and writes results to PostgreSQL.](docs/diagrams/ezcross-architecture.svg)

**Backend layers:** `api/v1/endpoints/` → `services/` → `repositories/` → `models/`  
**Frontend layers:** `app/` pages → `components/` → `lib/api.ts` (fetch wrapper with auto-JWT)

Auth flow: NextAuth credentials provider → calls FastAPI `/auth/login` → stores JWT in session → every API call includes `Authorization: Bearer <jwt>`.

Heavy calculations (demand profile generation, 8 760 timesteps) are dispatched as Celery tasks; the frontend polls task status by ID.

Full architecture documentation: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (decisions in [docs/adr/](docs/adr/)).

---

## Feature Modules

| # | Module | Status |
|---|--------|--------|
| 1 | Project Management (District / Single Building / Energy Hub) | ✅ Done |
| 2 | Interactive Map — OpenStreetMap + Leaflet, click-to-add buildings | ✅ Done |
| 3 | Building Management — type, area, floors, year, demand config | ✅ Done |
| 4 | Demand Profile Generation — degree-day heating, occupancy electricity | ✅ Done |
| 5 | Asset Management & Flexibility — Solar, BESS, EV, HP, CHP, Boiler | ✅ Done |
| 6 | Market Catalog & Eligibility — NL / SE / BE, capacity check | 🔄 Phase 4 |
| 7 | Scenario Comparison — self-consumption / market-maximizer / balanced | 🔄 Phase 4 |
| 8 | Revenue Projection — 12-month stacked bar + cumulative line | 🔄 Phase 4 |
| 9 | Demo Sites + Landing Page + Polish | ⏳ Phase 5 |

---

## API

Full endpoint reference: [docs/API-SPEC.md](docs/API-SPEC.md)

Key endpoints:

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/auth/register` | Create account |
| `POST` | `/auth/login` | Obtain JWT |
| `GET` | `/auth/me` | Current user |
| `GET/POST` | `/projects` | List / create projects |
| `GET/POST` | `/projects/{id}/buildings` | Buildings in a project |
| `GET/POST` | `/projects/{id}/assets` | Energy assets |
| `POST` | `/projects/{id}/flexibility/calculate` | Run flexibility calculation |
| `GET` | `/projects/{id}/flexibility` | Retrieve flexibility by date |

---

## Git Workflow

Feature branches → PR into `dev` → PR into `main` → the release PR (Release Please) tags a release and publishes GHCR images. Conventional Commits; CI/CD runs on GitHub Actions only (`dev` requires its `ci` check). Feature and fix PRs are squash-merged; `dev` ↔ `main` syncs use merge commits. Details: [CONTRIBUTING.md](CONTRIBUTING.md#cicd).

---

## Contributing, Conduct & Security

- [CONTRIBUTING.md](CONTRIBUTING.md) — setup, branching, commit and PR conventions
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — Contributor Covenant 2.1
- [SECURITY.md](SECURITY.md) — report vulnerabilities privately; never in public issues
- [LICENSE](LICENSE) — MIT

---

## Implementation Progress

Progress and timeline are tracked in the [Ezcross EMS Roadmap](https://github.com/users/d41sys/projects/4) project and [milestones](https://github.com/d41sys/ezcross-ems/milestones). The full phase plan is in [docs/DEVELOPMENT-PLAN.md](docs/DEVELOPMENT-PLAN.md).
