from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from pandas.testing import assert_frame_equal

from ezcross_engine import (
    Building,
    District,
    ForecastBundle,
    Scenario,
    run_optimization,
)
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.timeseries import TimeSeries
from ezcross_engine.troef_csv import (
    build_troef_result_dataframe,
    write_troef_result_csv,
)


def _series(kind: str, values: tuple[float, ...], *, unit: str = "kW") -> TimeSeries:
    start = datetime(2021, 1, 1)
    return TimeSeries(
        timestamps=tuple(start + timedelta(hours=i) for i in range(len(values))),
        values=values,
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _milp_scenario() -> Scenario:
    demand = (
        4.0, 4.0, 4.0, 4.0, 4.0, 4.0,
        4.0, 4.0, 4.0, 4.0, 4.0, 4.0,
        4.0, 4.0, 4.0, 4.0, 4.0, 4.0,
        4.0, 4.0, 4.0, 4.0, 4.0, 4.0,
    )
    pv = (
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
        0.0, 0.0, 2.0, 6.0, 10.0, 10.0,
        10.0, 6.0, 2.0, 0.0, 0.0, 0.0,
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    )
    building = Building(
        name="troef-building",
        energy_profile=EnergyProfile(values=demand),
        battery=Battery(
            name="battery",
            capacity_kwh=12.0,
            max_charge_kw=4.0,
            max_discharge_kw=4.0,
            charge_efficiency=0.95,
            discharge_efficiency=0.95,
            soc_min=0.1,
            soc_max=0.9,
            soc_initial=0.5,
            max_cycles_per_day=1.0,
        ),
    )
    district = District(
        name="district",
        buildings=(building,),
        grid_limit_kw=100.0,
        horizon_hours=24,
    )
    forecasts = ForecastBundle(
        demand=_series("electric_demand", demand),
        pv=_series("pv_generation", pv),
        price=_series("price", tuple([0.1] * 24), unit="EUR/kWh"),
    )
    return Scenario(
        name="troef-milp",
        district=district,
        forecasts=forecasts,
        horizon_hours=24,
        overrides={"soc_last": 0.5, "power_use_factor": 1.0},
    )


def test_milp_dispatch_respects_troef_style_constraints() -> None:
    solution = run_optimization(
        _milp_scenario(),
        algorithm="milp",
        fallback_on_error=False,
    )

    assert solution.is_feasible
    assert solution.algorithm == "milp"
    assert solution.sequences["battery_charge_kw"].sum().item() > 0.0
    assert solution.sequences["battery_discharge_kw"].sum().item() > 0.0

    soc = solution.sequences["soc_kwh"].values
    assert soc.min() >= 1.2 - 1e-6
    assert soc.max() <= 10.8 + 1e-6
    assert abs(float(soc[-1]) - 6.0) < 1e-6

    imports = solution.sequences["grid_import_kw"].values
    exports = solution.sequences["grid_export_kw"].values
    charges = solution.sequences["battery_charge_kw"].values
    discharges = solution.sequences["battery_discharge_kw"].values

    assert all(
        not (imp > 1e-6 and exp > 1e-6)
        for imp, exp in zip(imports, exports, strict=True)
    )
    assert all(
        not (ch > 1e-6 and dis > 1e-6)
        for ch, dis in zip(charges, discharges, strict=True)
    )


def test_troef_csv_export_matches_live_column_schema(tmp_path: Path) -> None:
    solution = run_optimization(
        _milp_scenario(),
        algorithm="milp",
        fallback_on_error=False,
    )

    frame = build_troef_result_dataframe(solution)

    assert list(frame.columns) == [
        "Timestamp",
        "B_ch_est",
        "B_dis_est",
        "B_status",
        "SOC",
        "P_imp",
        "P_exp",
        "Pex_status",
        "PV_Production",
        "Total_Demand",
        "Thermal_Demand",
    ]
    assert len(frame) == 24
    # HiGHS may land a bound-active SoC a hair outside [soc_min, soc_max].
    assert frame["SOC"].between(0.1 - 1e-6, 0.9 + 1e-6).all()
    assert frame["Thermal_Demand"].eq(0.0).all()

    output_path = tmp_path / "troef_result.csv"
    write_troef_result_csv(solution, output_path)

    reloaded = pd.read_csv(output_path)
    assert_frame_equal(reloaded, frame, check_dtype=False)


def test_milp_scalars_cap_self_sufficiency_when_battery_losses_absorb_pv() -> None:
    # Issue #432: PV kept on site also covers battery conversion losses, so
    # (PV - export) can exceed demand. Here 10 kWh PV meets 5 kWh demand and
    # 5 kWh disappears into a lossy battery charge with no export: the raw
    # ratio is 200 %, which KPIs (PercentFloat, <=100) used to reject.
    import numpy as np

    from ezcross_engine.algorithms.milp import _BatteryInputs, _build_scalars

    vectors = {
        "grid_import_kw": np.array([0.0]),
        "grid_export_kw": np.array([0.0]),
        "battery_charge_kw": np.array([5.0]),
        "battery_discharge_kw": np.array([0.0]),
        "demand_kw": np.array([5.0]),
        "pv_kw": np.array([10.0]),
    }
    battery = _BatteryInputs(
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        soc_min_kwh=0.0,
        soc_max_kwh=10.0,
        initial_soc_kwh=0.0,
        terminal_soc_kwh=0.0,
        charge_efficiency=0.5,
        discharge_efficiency=0.5,
        cycle_budget=None,
        ramp_kw_per_hour=None,
    )

    scalars = _build_scalars(vectors, battery, None, None, 1.0)

    assert scalars["self_sufficiency_pct"] == 100.0
    assert scalars["self_consumption_pct"] == 100.0
