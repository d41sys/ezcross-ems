# ezcross-engine

`ezcross-engine` is the extracted energy-engine package for DigiRES.

It is intended to become the single home for:
- time-series contracts
- district and building runtime models
- single-building thermal control
- dispatch algorithms
- forecasting utilities
- KPI post-processing

The FastAPI backend should consume this package through a thin bridge layer,
not by re-implementing solver logic in `backend/app/services/...`.

## Current scope

Implemented:
- `TimeSeries`
- `Scenario`
- single-building controller config/state/run types
- `run_building_controller(...)`
- xarray-backed `Solution`
- rule-based single-building dispatch with optional controller chaining
- backend bridge support via `backend/app/simulations/engine_bridge.py`

Still pending:
- multi-building LEC dispatch behavior
- MILP and MPC implementations
- full forecasting port
- TROEF parity fixtures and full comparison automation

## Package layout

```text
packages/ezcross-engine/
├── ezcross_engine/
│   ├── algorithms/
│   ├── controllers/
│   ├── forecasting/
│   ├── kpi/
│   ├── building.py
│   ├── data.py
│   ├── district.py
│   ├── engine.py
│   ├── results.py
│   ├── scenario.py
│   └── timeseries.py
├── notebooks/
│   └── main_workflow.ipynb, …
└── tests/
```

## Install

From the backend workspace:

```bash
cd backend
uv sync
```

That installs `ezcross-engine` as an editable workspace package.

## Quick use

```python
from datetime import datetime, timedelta

from ezcross_engine import Building, District, ForecastBundle, Scenario, TimeSeries, run_optimization
from ezcross_engine.data import EnergyProfile

start = datetime(2021, 1, 1)
timestamps = tuple(start + timedelta(hours=i) for i in range(24))

demand = TimeSeries(
    timestamps=timestamps,
    values=tuple([4.0] * 24),
    unit="kW",
    cadence_minutes=60,
    kind="electric_demand",
)
pv = TimeSeries(
    timestamps=timestamps,
    values=tuple([1.5] * 24),
    unit="kW",
    cadence_minutes=60,
    kind="pv_generation",
)

district = District(
    buildings=(Building(energy_profile=EnergyProfile(values=tuple([4.0] * 24))),),
    horizon_hours=24,
)
forecast = ForecastBundle(demand=demand, pv=pv)
scenario = Scenario(name="demo", district=district, forecasts=forecast, horizon_hours=24)

solution = run_optimization(scenario, algorithm="rule_based")
print(solution.kpis)
```

## Verification

Engine verification:

```bash
cd packages/ezcross-engine
../../.venv/bin/python -m pytest tests/test_timeseries.py tests/test_data.py tests/test_scenario.py tests/test_controller.py tests/test_algorithms.py tests/test_engine.py -q
```

Backend bridge verification:

```bash
cd backend
PYTHONPATH=. DATABASE_URL=postgresql+asyncpg://ignored:ignored@localhost/ignored SECRET_KEY=test-secret ../.venv/bin/python -m pytest tests/test_engine_bridge.py --noconftest -q
```

