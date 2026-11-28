# DigiRES Platform Architecture

## System Overview

DigiRES is a split-stack SaaS platform: Next.js 14 frontend communicating with a Python FastAPI backend over REST API.

```
┌─────────────────────────────────┐
│         Client Browser          │
│   Next.js 14 (Server + Client)  │
│   Tailwind · Recharts · Leaflet │
└──────────────┬──────────────────┘
               │ HTTPS / JWT
┌──────────────▼──────────────────┐
│         FastAPI Backend          │
│   Pydantic · SQLAlchemy · Alembic│
│   Pure calculation services      │
└──────────────┬──────────────────┘
               │ async
┌──────────────▼──────────────────┐
│    PostgreSQL 16 + Redis 7      │
│    (data store + task queue)     │
└─────────────────────────────────┘
```

## Feature Modules (inspired by nPro.energy)

### 1. Project Management
- Create projects with type: District, Single Building, Energy Hub
- Select country (NL, SE, BE) — sets weather data and market context
- Import/export project parameters

### 2. Interactive Map (nPro-style)
- OpenStreetMap base layer via Leaflet
- Draw district boundary polygon
- Place buildings with type, floor area, construction year
- Draw pipe routes (district heating network)
- Define energy hub location
- Visualize demand heatmap overlay

### 3. Building Management
- Add buildings with detailed parameters (type, area, floors, construction year)
- Configure energy demands per building: space heating, DHW, cooling, electricity
- Upload building data from CSV/GeoJSON
- Visualize per-building demand profiles

### 4. Demand Profile Generation
- Generate hourly profiles (8,760 timesteps or 24h simplified)
- Space heating: degree-day method with building envelope parameters
- DHW: occupancy-based daily patterns
- Cooling: temperature-correlation with solar gains
- Electricity: occupancy-schedule based
- E-mobility: arrival/departure smart charging profiles
- Visualizations: annual profile, monthly bars, duration curve, heatmap

### 5. Asset Management & Flexibility
- CRUD for energy assets (Solar PV, BESS, EV Charger, Heat Pump, CHP)
- Per-asset flexibility calculation (flex_up, flex_down per hour)
- Aggregated portfolio flexibility with confidence bands
- 24h stacked area visualization

### 6. Energy System Optimization (simplified nPro approach)
- Given demand profiles + available technologies → cost-optimal sizing
- Compare different technology combinations
- CAPEX/OPEX analysis
- Self-consumption and self-sufficiency KPIs

### 7. Market Catalog & Eligibility
- 8+ market services across NL, SE, BE
- Portfolio capacity → eligibility check
- Filter by country, type, minimum capacity

### 8. Scenario Comparison
- 3 strategies: Self-consumption maximizer, Market maximizer, Balanced
- Side-by-side KPI comparison (revenue, CO₂, peak reduction, risk)
- Multi-criteria radar chart

### 9. Revenue Projection
- 12-month stacked bar by market service
- Cumulative revenue line
- Monthly breakdown table
- Sensitivity to price assumptions

### 10. Demo Sites
- 4 EU demo sites from the proposal
- Map with site locations
- Per-site asset inventory, KPIs, description

## Request Flows

### Page Load (Server Component → FastAPI)
```
Browser → Next.js Server → getServerSession() → fetch(BACKEND_URL/api/v1/..., {Authorization: Bearer JWT}) → FastAPI → SQLAlchemy → PostgreSQL → JSON → React render → HTML
```

### Mutation (Client Component → FastAPI)
```
User action → React Query mutation → fetch(BACKEND_URL/api/v1/..., {method: POST}) → FastAPI → Pydantic validation → Service logic → Repository → SQLAlchemy → PostgreSQL → JSON response → Cache invalidation → UI update
```

### Heavy Calculation (Celery)
```
POST /api/v1/projects/:id/demand-profiles/generate → FastAPI → Celery task dispatch → Redis broker → Worker picks up → Pure calculation → Store results in PostgreSQL → Return task ID → Frontend polls for completion
```

## Auth Architecture

```
1. POST /api/v1/auth/register → bcrypt hash → store user → return JWT
2. POST /api/v1/auth/login → verify password → return JWT
3. NextAuth authorize() → calls FastAPI login → stores JWT in session
4. Middleware checks session → redirects unauthenticated to /auth/login
5. API calls include Authorization: Bearer <jwt> header
6. FastAPI deps.get_current_user() → decode JWT → fetch user → inject into endpoint
```

## Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Split frontend/backend | Next.js + FastAPI | Python excels at scientific computation; Next.js excels at SSR/UI |
| SQLAlchemy 2.0 async | Over Django ORM | Better async support, explicit queries, type safety |
| Alembic | Over raw SQL | Auto-generate from models, versioned migrations |
| Pydantic v2 | Over dataclasses | Validation, serialization, OpenAPI schema generation |
| Recharts | Over D3 directly | React-friendly, declarative, good for dashboards |
| Leaflet | Over Mapbox | Open source, no API key needed, nPro uses OpenStreetMap |
| Redis + Celery | Over in-process | Heavy calculations (8,760 timesteps) need async processing |
| JWT | Over session cookies | Stateless, works across frontend/backend split |
