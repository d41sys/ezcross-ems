"""The KPIs an experiment asks for, as they are stored with its results."""

import xarray as xr
from ezcross_engine.results import AlgorithmMetadata, OptimisationStatus, Solution

from app.services.experiment_runner import _extract_kpis


def test_a_cost_is_stored_as_a_cost_and_every_offered_kpi_is_known() -> None:
    solution = Solution(
        status=OptimisationStatus.OPTIMAL,
        sequences=xr.Dataset(),
        scalars={
            "total_cost_eur": 300.0,
            "peak_import_kw": 12.0,
            "grid_import_kwh": 900.0,
            "grid_export_kwh": 40.0,
            "pv_generation_kwh": 500.0,
            "self_consumption_pct": 92.0,
            "self_sufficiency_pct": 34.0,
            "peak_reduction_pct": 8.0,
            "aggregator_margin_eur": 15.0,
        },
        metadata=AlgorithmMetadata(name="test"),
    )

    # What the experiment form offers, then a short id, an old one and one that no optimisation has.
    assert _extract_kpis(solution, list(solution.scalars)) == solution.scalars
    assert _extract_kpis(solution, ["self_suff", "cost_saving", "rmse"]) == {
        "self_sufficiency_pct": 34.0,
        "total_cost_eur": 300.0,
        "rmse": None,
    }
