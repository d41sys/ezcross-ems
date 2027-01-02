"""Backend unit tests for Day-Ahead Aggregator integration and serialization."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
import xarray as xr
from ezcross_engine import Building, District
from ezcross_engine.algorithms.day_ahead_aggregator import (
    generate_dataframe_parity_rows,
)
from ezcross_engine.data import EnergyProfile
from ezcross_engine.results import AlgorithmMetadata, OptimisationStatus, Solution

from app.api.v1.endpoints.experiments import _rows_to_csv
from app.services import environment_file_storage
from app.services.experiment_export import result_rows
from app.services.experiment_runner import (
    _resolve_day_ahead_price_profile,
    _serialize_multi_level_data,
    _solution_chart_data,
)


def test_resolve_day_ahead_price_profile_none_when_unconfigured() -> None:
    env = MagicMock()
    env.metadata_ = {}
    assert _resolve_day_ahead_price_profile(env) is None

    env.metadata_ = {"asset_files": {}}
    assert _resolve_day_ahead_price_profile(env) is None


def test_resolve_day_ahead_price_profile_from_stored_csv_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path)
    stored = tmp_path / "7" / "7_day_ahead_price.csv"
    stored.parent.mkdir()
    stored.write_text(
        "timestamp,day_ahead_price\n"
        + "".join(
            f"2026-01-01 {i // 4:02d}:{(i % 4) * 15:02d}:00,{0.10 + i * 0.001}\n"
            for i in range(96)
        )
    )

    # A path in the metadata is not enough: only the environment's own upload counts.
    env = MagicMock(id=7)
    entry = {"fileName": "wholesale.csv", "filePath": str(stored), "path": str(stored)}
    env.metadata_ = {"asset_files": {"day_ahead_price_csv": entry}}
    assert _resolve_day_ahead_price_profile(env) is None

    env.metadata_ = {"uploaded_files": [{**entry, "category": "price"}]}
    result = _resolve_day_ahead_price_profile(env)
    assert result is not None
    prices, cadence = result
    assert len(prices) == 96
    assert cadence == 15  # 96 rows detected as 15-minute resolution
    assert abs(prices[0] - 0.10) < 1e-4


def test_serialize_multi_level_data() -> None:
    timestamps = [f"2026-01-01T{h:02d}:00:00Z" for h in range(24)]
    buildings = ["Building_1", "Building_2"]

    sub_imp = np.array([5.0] * 24)
    sub_exp = np.array([2.0] * 24)
    sub_net = sub_imp - sub_exp
    pi_da = np.array([0.15] * 24)
    ret_imp = np.array([0.22] * 24)
    ret_exp = np.array([0.17] * 24)

    b_dem = np.full((24, 2), 3.0)
    b_pv = np.full((24, 2), 1.5)
    b_imp = np.full((24, 2), 2.5)
    b_exp = np.full((24, 2), 1.0)
    b_ch = np.full((24, 2), 0.5)
    b_dis = np.full((24, 2), 0.5)
    b_soc = np.full((24, 2), 5.0)

    seq = xr.Dataset(
        data_vars={
            "substation_import_kw": ("time", sub_imp),
            "substation_export_kw": ("time", sub_exp),
            "substation_net_kw": ("time", sub_net),
            "retail_tariff_imp": ("time", ret_imp),
            "retail_tariff_exp": ("time", ret_exp),
            "day_ahead_price": ("time", pi_da),
            "demand_kw": ("time", [6.0] * 24),
            "pv_kw": ("time", [3.0] * 24),
            "grid_import_kw": ("time", sub_imp),
            "grid_export_kw": ("time", sub_exp),
            "battery_charge_kw": ("time", [1.0] * 24),
            "battery_discharge_kw": ("time", [1.0] * 24),
            "soc_kwh": ("time", [10.0] * 24),
            "building_demand_kw": (("time", "building"), b_dem),
            "building_pv_kw": (("time", "building"), b_pv),
            "building_grid_import_kw": (("time", "building"), b_imp),
            "building_grid_export_kw": (("time", "building"), b_exp),
            "building_battery_charge_kw": (("time", "building"), b_ch),
            "building_battery_discharge_kw": (("time", "building"), b_dis),
            "building_soc": (("time", "building"), b_soc / 10.0),
            "building_soc_kwh": (("time", "building"), b_soc),
            "building_soe": (("time", "building"), b_soc),
            "building_net_load_kw": (("time", "building"), b_imp - b_exp),
        },
        coords={
            "time": timestamps,
            "building": buildings,
        },
    )

    solution = Solution(
        status=OptimisationStatus.OPTIMAL,
        sequences=seq,
        scalars={
            "aggregator_margin_eur": 12.50,
            "coordination_savings_eur": 8.00,
            "total_cost_eur": 10.80,
        },
        metadata=AlgorithmMetadata(name="day_ahead_aggregator"),
    )

    bld1 = Building(
        name="Building_1", energy_profile=EnergyProfile(values=tuple([3.0] * 24))
    )
    bld2 = Building(
        name="Building_2", energy_profile=EnergyProfile(values=tuple([3.0] * 24))
    )
    district = District(name="test", buildings=(bld1, bld2))

    agg_chart, bld_chart = _serialize_multi_level_data(solution)

    assert len(agg_chart) == 24
    assert agg_chart[0]["substationImport"] == 5.0
    assert agg_chart[0]["substationExport"] == 2.0
    assert agg_chart[0]["netLoad"] == 3.0
    assert agg_chart[0]["wholesalePrice"] == 0.15
    assert agg_chart[0]["retailTariffImp"] == 0.22
    assert agg_chart[0]["retailTariffExp"] == 0.17

    assert "Building_1" in bld_chart
    assert "Building_2" in bld_chart
    assert len(bld_chart["Building_1"]) == 24
    assert bld_chart["Building_1"][0]["demand"] == 3.0
    assert bld_chart["Building_1"][0]["pv"] == 1.5

    csv_text = _rows_to_csv(
        result_rows(
            {
                "metrics": solution.scalars,
                "aggregatorChartData": agg_chart,
                "buildingChartData": bld_chart,
                "perAlgorithm": {
                    "milp": {"status": "error"},
                    "day_ahead_aggregator": {"status": "optimal"},
                },
            }
        )
    )
    # The same file as MetaLearn's own rows, to the last column.
    assert csv_text == _rows_to_csv(
        generate_dataframe_parity_rows(solution, district, MagicMock())
    )
    assert len(csv_text.splitlines()) == 1 + 24 + 24 * 2


def test_solution_chart_data_includes_substation_and_tariffs() -> None:
    timestamps = [f"2026-01-01T{h:02d}:00:00Z" for h in range(4)]
    seq = xr.Dataset(
        data_vars={
            "demand_kw": ("time", [4.0, 5.0, 6.0, 4.0]),
            "pv_kw": ("time", [0.0, 2.0, 3.0, 0.5]),
            "grid_import_kw": ("time", [4.0, 3.0, 3.0, 3.5]),
            "grid_export_kw": ("time", [0.0, 0.0, 0.0, 0.0]),
            "battery_charge_kw": ("time", [0.0, 0.0, 0.0, 0.0]),
            "battery_discharge_kw": ("time", [0.0, 0.0, 0.0, 0.0]),
            "soc_kwh": ("time", [5.0, 5.0, 5.0, 5.0]),
            "substation_import_kw": ("time", [4.0, 3.0, 3.0, 3.5]),
            "substation_export_kw": ("time", [0.0, 0.0, 0.0, 0.0]),
            "retail_tariff_imp": ("time", [0.22, 0.32, 0.32, 0.12]),
            "retail_tariff_exp": ("time", [0.17, 0.27, 0.27, 0.07]),
        },
        coords={"time": timestamps},
    )
    solution = Solution(
        status=OptimisationStatus.OPTIMAL,
        sequences=seq,
        scalars={"total_cost_eur": 5.0},
        metadata=AlgorithmMetadata(name="day_ahead_aggregator"),
    )

    chart_data = _solution_chart_data(solution, max_points=4)
    assert len(chart_data) == 4
    assert chart_data[0]["substationImport"] == 4.0
    assert chart_data[0]["retailTariffImp"] == 0.22
    assert chart_data[0]["retailTariffExp"] == 0.17
