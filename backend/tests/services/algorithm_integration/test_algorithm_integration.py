"""Runs the guide's worked examples through the real engine contracts.

DB-free (tests/services/conftest.py disables the DB fixture). Examples are
registered only inside these tests, never in the product catalogs; see
docs/guides/algorithm-integration.md.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from ezcross_engine import (
    Building,
    District,
    ForecastBundle,
    Scenario,
    run_optimization,
)
from ezcross_engine.data import EnergyProfile
from ezcross_engine.forecasting import catalog, run_forecasting_workflow
from ezcross_engine.forecasting.forecasters import (
    BASELINE_REGISTRY,
    ForecastContext,
    Forecaster,
    build_forecaster,
)
from ezcross_engine.registry import list_algorithms
from ezcross_engine.results import OptimisationStatus
from ezcross_engine.timeseries import TimeSeries

from app.services.optimization.registry import AlgorithmRegistry
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    TariffSchedule,
)

from . import import_cap, recent_mean
from .grid_only import GridOnlyAlgorithm

# ── Forecasting model ─────────────────────────────────────────────────────────


@pytest.fixture
def recent_mean_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Add the example to the catalog and factory dispatch for one test."""
    spec = recent_mean.RECENT_MEAN_SPEC
    monkeypatch.setattr(catalog, "MODEL_SPECS", (*catalog.MODEL_SPECS, spec))
    monkeypatch.setitem(catalog._SPECS_BY_ID, spec.id, spec)
    monkeypatch.setitem(BASELINE_REGISTRY, spec.id, recent_mean.RecentMeanForecaster)


def _hourly_csv(path: Path, *, days: int) -> None:
    start = datetime(2026, 1, 1)
    pd.DataFrame(
        {
            "DateTime": [
                (start + timedelta(hours=i)).isoformat() for i in range(days * 24)
            ],
            "load": [100.0 + (i // 24) * 10.0 + i % 24 for i in range(days * 24)],
        }
    ).to_csv(path, index=False)


def test_recent_mean_spec_clamps_params(recent_mean_registered: None) -> None:
    assert catalog.resolve_model_params(
        recent_mean.MODEL_ID, {"window_days": 99, "junk": 1}
    ) == {"window_days": 14}
    assert catalog.resolve_model_params(recent_mean.MODEL_ID, None) == {
        "window_days": 3
    }
    assert catalog.resolve_lookback_days(recent_mean.MODEL_ID, 1) == 2


def test_recent_mean_is_a_forecaster_and_dispatched(
    recent_mean_registered: None,
) -> None:
    forecaster = build_forecaster(recent_mean.MODEL_ID)
    assert isinstance(forecaster, Forecaster)
    assert forecaster.name == recent_mean.MODEL_ID


def test_recent_mean_predict_uses_only_history_before_the_origin(
    recent_mean_registered: None,
) -> None:
    days = 4
    values = tuple(float(100 + (i // 24) * 10 + i % 24) for i in range(days * 24))
    ctx = ForecastContext(
        values=values,
        train_rows=3 * 24,
        rows_per_day=24,
        horizon=24,
        resolution_minutes=60,
        model_horizon_steps=24,
        params={"window_days": 2},
    )
    result = recent_mean.RecentMeanForecaster().predict(ctx)
    # Day 4 slot h = mean(day 3 slot h, day 2 slot h) = 100 + 15 + h
    assert result.point == [pytest.approx(115.0 + h) for h in range(24)]
    assert result.quantiles is None
    assert result.effective_params == {"window_days": 2}
    # Deterministic: same context, same output.
    assert recent_mean.RecentMeanForecaster().predict(ctx).point == result.point


def test_recent_mean_runs_through_the_workflow_and_catalog(
    recent_mean_registered: None, tmp_path: Path
) -> None:
    csv_path = tmp_path / "load.csv"
    _hourly_csv(csv_path, days=6)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="load",
        validation_days=2,
        algorithm_ids=[recent_mean.MODEL_ID],
        model_params={recent_mean.MODEL_ID: {"window_days": 2}},
        kpi_ids=["mae"],
    )

    assert len(result["forecastRows"]) == 48
    # Mean of the two previous days at the same hour, rolled block by block.
    assert result["forecastRows"][0]["forecasted"] == pytest.approx(125.0)
    assert set(result["metrics"]) == {"mae"}

    entry = next(
        model
        for model in catalog.model_catalog("electric_demand")["models"]
        if model["id"] == recent_mean.MODEL_ID
    )
    assert entry["available"] is True
    assert [param["key"] for param in entry["params"]] == ["window_days"]


def test_recent_mean_is_not_in_the_product_catalog() -> None:
    assert recent_mean.MODEL_ID not in catalog.catalog_model_ids()


# ── Engine optimisation algorithm ─────────────────────────────────────────────


def _series(kind: str, values: tuple[float, ...], unit: str = "kW") -> TimeSeries:
    start = datetime(2026, 1, 1)
    return TimeSeries(
        timestamps=tuple(start + timedelta(hours=i) for i in range(len(values))),
        values=values,
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _scenario(**overrides: float) -> Scenario:
    demand = (4.0,) * 12 + (9.0,) * 12
    pv = (0.0,) * 6 + (6.0,) * 12 + (0.0,) * 6
    building = Building(energy_profile=EnergyProfile(values=demand))
    return Scenario(
        name="example",
        district=District(buildings=(building,), horizon_hours=24, grid_limit_kw=20.0),
        forecasts=ForecastBundle(
            demand=_series("electric_demand", demand),
            pv=_series("pv_generation", pv),
            price=_series("price", (0.2,) * 24, "EUR/kWh"),
        ),
        horizon_hours=24,
        overrides=dict(overrides),
    )


def test_import_cap_solves_through_run_optimization() -> None:
    solution = run_optimization(_scenario(), algorithm=import_cap.ImportCapDispatch())

    assert solution.algorithm == import_cap.NAME
    assert solution.is_feasible
    assert solution.horizon_hours == 24
    assert solution.kpis.peak_import_kw == pytest.approx(9.0)
    # 6 h x 4 kW, 6 h x 3 kW (demand 9 - PV 6), 6 h x 9 kW; PV covers the rest.
    assert solution.kpis.grid_import_kwh == pytest.approx(24 + 18 + 54)
    assert len(solution.dispatch) == 24


def test_import_cap_loads_from_a_dotted_class_path() -> None:
    path = f"{import_cap.__name__}.ImportCapDispatch"
    solution = run_optimization(_scenario(), algorithm=path)
    assert solution.algorithm == import_cap.NAME


def test_import_cap_is_deterministic_and_does_not_mutate_inputs() -> None:
    scenario = _scenario()
    before = scenario.model_dump()
    algorithm = import_cap.ImportCapDispatch()
    first = algorithm.solve(scenario)
    second = algorithm.solve(scenario)
    assert scenario.model_dump() == before
    assert first.scalars == second.scalars
    assert first.sequences.equals(second.sequences)


def test_import_cap_reports_unserved_demand_as_infeasible() -> None:
    solution = run_optimization(
        _scenario(import_cap_kw=5.0),
        algorithm=import_cap.ImportCapDispatch(),
    )
    assert solution.status is OptimisationStatus.INFEASIBLE
    assert solution.metadata.extra_info["unserved_energy_kwh"] > 0


def test_import_cap_invalid_config_falls_back_to_rule_based() -> None:
    solution = run_optimization(
        _scenario(import_cap_kw=-1.0),
        algorithm=import_cap.ImportCapDispatch(),
    )
    assert solution.status is OptimisationStatus.FALLBACK
    assert solution.metadata.extra_info["original_algorithm"] == import_cap.NAME
    assert "import_cap_kw" in solution.metadata.extra_info["fallback_reason"]


def test_import_cap_invalid_config_raises_without_fallback() -> None:
    with pytest.raises(ValueError, match="import_cap_kw"):
        run_optimization(
            _scenario(import_cap_kw=-1.0),
            algorithm=import_cap.ImportCapDispatch(),
            fallback_on_error=False,
        )


def test_import_cap_is_not_in_the_product_algorithm_list() -> None:
    ids = {algorithm.id for algorithm in list_algorithms(service="optimisation")}
    assert import_cap.NAME not in ids


# ── Backend simulation registry ───────────────────────────────────────────────


def _problem() -> ProblemInputs:
    return ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        pv_forecast_p50=[0.0] * 6 + [5.0] * 12 + [0.0] * 6,
        demand_forecast=[3.0] * 24,
        assets=[
            AssetSpec(
                asset_id=1, asset_type="BATTERY", capacity_kw=5.0, capacity_kwh=10.0
            )
        ],
        tariffs=TariffSchedule(import_prices=[0.2] * 24, export_prices=[0.05] * 24),
        grid_limit_kw=50.0,
    )


def test_grid_only_registers_and_solves_through_the_registry() -> None:
    registry = AlgorithmRegistry()
    registry.register(GridOnlyAlgorithm())

    algorithm = registry.get("grid_only")
    solution = algorithm.solve(_problem())

    assert solution.algorithm == "grid_only"
    assert solution.status == "optimal"
    assert len(solution.dispatch) == 24
    assert solution.kpis.peak_import_kw == pytest.approx(3.0)
    assert [entry["name"] for entry in registry.list_all()] == ["grid_only"]
    assert solution.dispatch == algorithm.solve(_problem()).dispatch


def test_grid_only_duplicate_registration_is_rejected() -> None:
    registry = AlgorithmRegistry()
    registry.register(GridOnlyAlgorithm())
    with pytest.raises(ValueError, match="already registered"):
        registry.register(GridOnlyAlgorithm())


def test_grid_only_is_not_in_the_product_registry() -> None:
    from app.services.optimization.registry import registry

    registry.auto_discover()
    assert "grid_only" not in {entry["name"] for entry in registry.list_all()}
