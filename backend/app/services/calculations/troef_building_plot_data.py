"""Visualization-ready chart series generation for TROEF building results.

Converts yearly dispatch results into chart-ready JSON-serializable structures
that the frontend visualization page can render directly.

This module is pure — no I/O, no DB.
"""

from __future__ import annotations

import numpy as np

from app.services.calculations.troef_building_solver import (
    DailyDispatchResult,
    TroefSolverResult,
)

# Hourly timestamps start at 2025-01-01T00:00 by default.
_EPOCH_ISO = "2025-01-01T00:00:00"


def _hourly_timestamps(year: int = 2025) -> list[str]:
    """Return ISO-8601 timestamp strings for each hour of the year."""
    import datetime

    start = datetime.datetime(year, 1, 1, 0, 0, 0)
    return [(start + datetime.timedelta(hours=h)).isoformat() for h in range(8760)]


def build_chart_series(
    demand: np.ndarray,
    pv: np.ndarray,
    results: list[DailyDispatchResult],
    *,
    year: int = 2025,
) -> dict[str, object]:
    """Build chart series from yearly dispatch results.

    Returns a dict with four chart groups:
    - ``combined``:  demand, pv, net_load (kW hourly)
    - ``exchange``:  P_imp, P_exp (kW hourly)
    - ``battery``:   B_ch_est, B_dis_est (kW hourly)
    - ``soc``:       SOC fraction hourly

    Each series is a list of {x: ISO timestamp, y: float} dicts.
    """
    timestamps = _hourly_timestamps(year)

    p_imp = np.concatenate([r.P_imp for r in results])
    p_exp = np.concatenate([r.P_exp for r in results])
    b_ch = np.concatenate([r.B_ch_est for r in results])
    b_dis = np.concatenate([r.B_dis_est for r in results])
    soc = np.concatenate([r.SOC for r in results])
    net_load = demand - pv

    def _series(arr: np.ndarray) -> list[dict[str, object]]:
        return [{"x": t, "y": round(float(v), 4)} for t, v in zip(timestamps, arr)]

    return {
        "combined": {
            "demand": _series(demand),
            "pv": _series(pv),
            "net_load": _series(net_load),
        },
        "exchange": {
            "P_imp": _series(p_imp),
            "P_exp": _series(p_exp),
        },
        "battery": {
            "B_ch_est": _series(b_ch),
            "B_dis_est": _series(b_dis),
        },
        "soc": {
            "SOC": _series(soc),
        },
    }


def to_chart_series(
    result: TroefSolverResult,
    demand: list[float],
    pv: list[float],
) -> dict[str, list[float]]:
    """Return chart-ready series keyed by series name.

    Args:
        result: ``TroefSolverResult`` from ``solve_building_year``.
        demand: Hourly demand profile (kWh/h).
        pv: Hourly PV generation profile (kWh/h).

    Returns:
        Dict mapping series name → list of float values.
    """
    return {
        "demand": demand,
        "pv": pv,
        "grid_import": result.p_import,
        "grid_export": result.p_export,
        "battery_charge": result.b_charge,
        "battery_discharge": result.b_discharge,
        "soc": result.soc,
        "net_load": [d - p for d, p in zip(demand, pv)],
    }
