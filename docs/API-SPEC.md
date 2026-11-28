# DigiRES API Specification

Base URL: `http://localhost:8000/api/v1`

## Authentication

### POST /auth/register
- Body: `{ email, password, name, role?, country? }`
- Response 201: `{ id, email, name, role, country, access_token }`
- Errors: 409 (email exists), 422 (validation)

### POST /auth/login
- Body: `{ email, password }`
- Response 200: `{ access_token, token_type: "bearer", user: { id, email, name, role } }`
- Errors: 401 (invalid credentials)

### GET /auth/me
- Auth: Bearer token
- Response 200: `{ id, email, name, role, country }`

## Projects

### GET /projects
- Auth: required. Returns only user's projects.
- Query: `?skip=0&limit=50`
- Response 200: `[{ id, name, project_type, country, created_at }]`

### POST /projects
- Body: `{ name, description?, project_type, country, latitude?, longitude? }`
- Response 201: full project object

### GET /projects/{id}
- Auth: ownership check
- Response 200: project with building count, asset count

### PATCH /projects/{id}
- Body: partial update
- Response 200: updated project

### DELETE /projects/{id}
- Response 204

## Buildings (under project)

### GET /projects/{project_id}/buildings
### POST /projects/{project_id}/buildings
- Body: `{ name, building_type, floor_area_m2, num_floors?, construction_year?, latitude, longitude, is_energy_hub? }`
### GET /buildings/{id}
### PATCH /buildings/{id}
### DELETE /buildings/{id}

### POST /buildings/{id}/demand-profiles/generate
- Generates demand profiles based on building parameters
- Response 202: `{ task_id }` (async via Celery)

### GET /buildings/{id}/demand-profiles
- Response 200: `[{ demand_type, resolution, peak_kw, annual_kwh, values }]`

## Assets

### GET /projects/{project_id}/assets
### POST /projects/{project_id}/assets
- Body: `{ name, asset_type, capacity_kw, storage_kwh?, efficiency?, building_id?, metadata? }`
### GET /assets/{id}
### PATCH /assets/{id}
### DELETE /assets/{id}

## Flexibility

### POST /projects/{project_id}/flexibility/calculate
- Recalculates 24h flexibility profile based on current assets
- Response 200: `{ hours: [{ hour, flex_up_kw, flex_down_kw, breakdown }] }`

### GET /projects/{project_id}/flexibility
- Returns latest calculation
- Response 200: same as above

## Markets

### GET /markets
- Query: `?country=NL&type=BALANCING`
- Response 200: `[{ id, name, service_type, country, min_capacity_mw, price_range_eur, risk_level }]`

### GET /markets/{id}/eligibility?project_id={project_id}
- Response 200: `{ eligible: bool, portfolio_capacity_mw, min_required_mw, gap_mw }`

## Scenarios

### GET /projects/{project_id}/scenarios
### POST /projects/{project_id}/scenarios
- Body: `{ name, strategy, parameters? }`
- Triggers calculation, returns results
### GET /scenarios/{id}
### DELETE /scenarios/{id}

### GET /projects/{project_id}/scenarios/compare
- Query: `?ids=1,2,3`
- Response 200: `{ scenarios: [{ id, name, kpis: { revenue, co2, peak_reduction, self_consumption, risk } }] }`

## Revenue

### GET /projects/{project_id}/revenue
- Query: `?scenario_id=1`
- Response 200: `{ monthly: [{ period, amount_eur, energy_kwh, breakdown_by_market }], total_eur, total_kwh }`

## Demo Sites

### GET /demos
- Response 200: `[{ id, name, country, city, lat, lng, site_type, assets, kpis }]`

## Common Patterns

- **Auth**: All endpoints except `/auth/*` and `/demos` require Bearer token
- **Ownership**: Users can only access their own projects/assets/buildings
- **Pagination**: `?skip=0&limit=50` on list endpoints
- **Errors**: `{ "detail": "Error message" }` with appropriate HTTP status
- **Dates**: ISO 8601 (UTC)
- **IDs**: Integer auto-increment
