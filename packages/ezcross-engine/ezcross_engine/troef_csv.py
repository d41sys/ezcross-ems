"""Helpers for writing TROEF-compatible yearly result CSVs."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ezcross_engine.results import Solution


def build_troef_result_dataframe(solution: Solution) -> pd.DataFrame:
    """Convert an engine solution into TROEF's hourly result schema."""
    sequences = solution.sequences
    timestamps = pd.to_datetime(sequences.coords["time"].values).strftime(
        "%Y-%m-%d %H:%M"
    )
    battery_charge = sequences["battery_charge_kw"].values.astype(float)
    battery_discharge = sequences["battery_discharge_kw"].values.astype(float)
    grid_import = sequences["grid_import_kw"].values.astype(float)
    grid_export = sequences["grid_export_kw"].values.astype(float)
    pv = sequences["pv_kw"].values.astype(float)
    demand = sequences["demand_kw"].values.astype(float)
    thermal = (
        sequences["thermal_demand_kw"].values.astype(float)
        if "thermal_demand_kw" in sequences
        else pd.Series([0.0] * len(timestamps), dtype=float).to_numpy()
    )

    if "soc_fraction" in sequences:
        soc = sequences["soc_fraction"].values.astype(float)
    else:
        capacity = float(solution.metadata.extra_info.get("battery_capacity_kwh", 0.0))
        soc_kwh = sequences["soc_kwh"].values.astype(float)
        soc = (
            soc_kwh / capacity
            if capacity > 0
            else pd.Series([0.5] * len(timestamps)).to_numpy()
        )

    if "battery_status" in sequences:
        battery_status = sequences["battery_status"].values.astype(float)
    else:
        battery_status = (battery_discharge > 1e-9).astype(float)

    if "power_exchange_status" in sequences:
        pex_status = sequences["power_exchange_status"].values.astype(float)
    else:
        pex_status = (grid_import >= grid_export - 1e-9).astype(float)

    return pd.DataFrame(
        {
            "Timestamp": timestamps,
            "B_ch_est": battery_charge,
            "B_dis_est": battery_discharge,
            "B_status": battery_status,
            "SOC": soc,
            "P_imp": grid_import,
            "P_exp": grid_export,
            "Pex_status": pex_status,
            "PV_Production": pv,
            "Total_Demand": demand,
            "Thermal_Demand": thermal,
        }
    )


def write_troef_result_csv(solution: Solution, path: str | Path) -> pd.DataFrame:
    """Write a TROEF-compatible yearly result CSV and return the dataframe."""
    frame = build_troef_result_dataframe(solution)
    frame.to_csv(path, index=False)
    return frame
