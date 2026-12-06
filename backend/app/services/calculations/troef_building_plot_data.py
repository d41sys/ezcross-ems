"""Visualization-ready chart series generation for TROEF building results.

Converts yearly dispatch results into chart-ready JSON-serializable structures
that the frontend visualization page can render directly.

This module is pure — no I/O, no DB.
"""

from __future__ import annotations

import datetime

import numpy as np

from app.services.calculations.troef_building_solver import (
    DailyDispatchResult,
    TroefSolverResult,
)

# Hourly timestamps start at 2025-01-01T00:00 by default.
_EPOCH_ISO = "2025-01-01T00:00:00"


def _hourly_timestamps(year: int = 2025, n_hours: int = 8760) -> list[str]:
    """Return ISO-8601 timestamp strings for ``n_hours`` hourly steps."""
    if n_hours <= 0:
        return []
    start = datetime.datetime(year, 1, 1, 0, 0, 0)
    return [(start + datetime.timedelta(hours=h)).isoformat() for h in range(n_hours)]


def _concat_or_empty(arrays: list[np.ndarray]) -> np.ndarray:
    """Concatenate numpy arrays, returning an empty float array when given none."""
    if not arrays:
        return np.array([], dtype=float)
    return np.concatenate(arrays)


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
    p_imp = _concat_or_empty([r.P_imp for r in results])
    p_exp = _concat_or_empty([r.P_exp for r in results])
    b_ch = _concat_or_empty([r.B_ch_est for r in results])
    b_dis = _concat_or_empty([r.B_dis_est for r in results])
    soc = _concat_or_empty([r.SOC for r in results])

    n_net = min(len(demand), len(pv))
    net_load = demand[:n_net] - pv[:n_net]

    n_hours = max(
        len(demand),
        len(pv),
        len(p_imp),
        len(p_exp),
        len(b_ch),
        len(b_dis),
        len(soc),
        0,
    )
    timestamps = _hourly_timestamps(year, n_hours)

    def _series(arr: np.ndarray) -> list[dict[str, object]]:
        return [
            {"x": t, "y": round(float(v), 4)}
            for t, v in zip(timestamps, arr, strict=False)
        ]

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
        "demand": list(demand),
        "pv": list(pv),
        "grid_import": list(result.p_import),
        "grid_export": list(result.p_export),
        "battery_charge": list(result.b_charge),
        "battery_discharge": list(result.b_discharge),
        "soc": list(result.soc),
        "net_load": [d - p for d, p in zip(demand, pv, strict=False)],
    }
