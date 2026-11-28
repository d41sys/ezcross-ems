"""TROEF building KPI computation.

All KPIs are computed from yearly hourly arrays and dispatch results.
Formulas derived from TROEF Yearly_SC_SS_calculation.py and platform conventions.

This module is pure — no I/O, no DB, dict/array in and KpiResult out.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.services.calculations.troef_building_solver import DailyDispatchResult

# Approximate grid energy price [EUR/kWh] used for Cost KPI.
# Matches the TROEF platform default tariff for the Netherlands.
_DEFAULT_ENERGY_PRICE_EUR_PER_KWH = 0.22


@dataclass
class KpiResult:
    """Annual KPI summary for a single TROEF building simulation run."""

    SC: float  # Self-Consumption rate [0..1] — share of PV consumed locally
    SS: float  # Self-Sufficiency rate [0..1] — share of demand met locally
    BESS: float  # Battery utilisation [0..1] — avg daily throughput / capacity
    FP: float  # Flexibility Provision [0..1] — unused battery capacity fraction
    Cap: float  # Effective installed battery capacity [kWh]
    Cost: float  # Annual grid energy cost [EUR]


@dataclass
class TroefKpiResult:
    """KPI summary using lower-case field names for the high-level API."""

    sc: float  # Self-Consumption ratio: (PV − export) / PV
    ss: float  # Self-Sufficiency ratio: (demand − import) / demand
    bess: float  # BESS utilisation: total_charge / (bat_cap × 365)
    fp: float  # Flexibility Potential: peak_import / mean_import
    cap: float  # Capacity factor: mean_pv / max_pv  (0 if no PV)
    cost: float  # Net energy cost [EUR]


def _compute_kpis_legacy(
    demand: np.ndarray,
    pv: np.ndarray,
    results: list[DailyDispatchResult],
    *,
    bat_cap_kwh: float,
    energy_price: float = _DEFAULT_ENERGY_PRICE_EUR_PER_KWH,
) -> KpiResult:
    """Original compute_kpis logic — returns uppercase-field KpiResult."""
    p_exp_year = np.concatenate([r.P_exp for r in results])
    p_imp_year = np.concatenate([r.P_imp for r in results])
    b_ch_year = np.concatenate([r.B_ch_est for r in results])
    b_dis_year = np.concatenate([r.B_dis_est for r in results])

    total_pv = float(pv.sum())
    total_demand = float(demand.sum())
    total_export = float(p_exp_year.sum())
    total_import = float(p_imp_year.sum())
    total_throughput = float(b_ch_year.sum() + b_dis_year.sum())

    # SC = PV consumed locally / total PV generated
    if total_pv > 0.0:
        sc = max(0.0, min(1.0, (total_pv - total_export) / total_pv))
    else:
        sc = 0.0

    # SS = demand met locally / total demand
    if total_demand > 0.0:
        ss = max(0.0, min(1.0, (total_demand - total_import) / total_demand))
    else:
        ss = 0.0

    # BESS utilisation = annual battery throughput / (2 * cap * 365)
    if bat_cap_kwh > 0.0:
        bess = min(1.0, total_throughput / (2.0 * bat_cap_kwh * 365))
    else:
        bess = 0.0

    fp = max(0.0, 1.0 - bess)
    cap = bat_cap_kwh
    cost = total_import * energy_price

    return KpiResult(SC=sc, SS=ss, BESS=bess, FP=fp, Cap=cap, Cost=cost)


def _compute_kpis_new(
    *,
    pv: list[float],
    p_export: list[float],
    demand: list[float],
    p_import: list[float],
    bat_cap: float,
    b_charge: list[float] | None = None,
    prices_import: list[float] | None = None,
    prices_export: list[float] | None = None,
) -> TroefKpiResult:
    """New-API KPI computation — returns lowercase-field TroefKpiResult."""
    total_pv = sum(pv)
    total_export = sum(p_export)
    total_demand = sum(demand)
    total_import = sum(p_import)

    sc = (total_pv - total_export) / total_pv if total_pv > 0 else 0.0
    ss = (total_demand - total_import) / total_demand if total_demand > 0 else 0.0

    if bat_cap > 0 and b_charge is not None:
        bess = sum(b_charge) / (bat_cap * 365) if bat_cap > 0 else 0.0
    else:
        bess = 0.0

    mean_import = total_import / len(p_import) if p_import else 0.0
    peak_import = max(p_import) if p_import else 0.0
    fp = peak_import / mean_import if mean_import > 0 else 0.0

    mean_pv = total_pv / len(pv) if pv else 0.0
    max_pv = max(pv) if pv else 0.0
    cap = mean_pv / max_pv if max_pv > 0 else 0.0

    if prices_import is not None and prices_export is not None:
        cost = sum(i * p for i, p in zip(p_import, prices_import)) - sum(
            e * p for e, p in zip(p_export, prices_export)
        )
    else:
        cost = 0.0

    return TroefKpiResult(
        sc=round(sc, 4),
        ss=round(ss, 4),
        bess=round(bess, 4),
        fp=round(fp, 4),
        cap=round(cap, 4),
        cost=round(cost, 2),
    )


def compute_kpis(
    demand: np.ndarray | None = None,
    pv: list[float] | np.ndarray | None = None,
    results: list[DailyDispatchResult] | None = None,
    *,
    bat_cap_kwh: float | None = None,
    energy_price: float = _DEFAULT_ENERGY_PRICE_EUR_PER_KWH,
    # New-API keyword arguments
    p_export: list[float] | None = None,
    p_import: list[float] | None = None,
    bat_cap: float | None = None,
    b_charge: list[float] | None = None,
    prices_import: list[float] | None = None,
    prices_export: list[float] | None = None,
) -> KpiResult | TroefKpiResult:
    """Compute annual KPIs from hourly profiles and dispatch results.

    Supports two calling conventions:

    **Legacy API** (returns :class:`KpiResult` with upper-case fields)::

        compute_kpis(demand, pv, results, bat_cap_kwh=10.0)

    **New API** (returns :class:`TroefKpiResult` with lower-case fields)::

        compute_kpis(
            pv=pv, p_export=p_export,
            demand=demand, p_import=p_import,
            bat_cap=0.0,
        )

    The dispatch is based on whether ``p_export`` is supplied as a keyword
    argument — if so the new API is used; otherwise the legacy API.
    """
    if p_export is not None:
        # New API call
        if pv is None or demand is None or p_import is None:
            raise ValueError(
                "New API requires pv, demand, p_import, and p_export keyword arguments."
            )
        return _compute_kpis_new(
            pv=list(pv),
            p_export=p_export,
            demand=list(demand),
            p_import=p_import,
            bat_cap=bat_cap if bat_cap is not None else 0.0,
            b_charge=b_charge,
            prices_import=prices_import,
            prices_export=prices_export,
        )

    # Legacy API call
    if demand is None or pv is None or results is None:
        raise ValueError(
            "Legacy API requires demand, pv, and results positional arguments."
        )
    return _compute_kpis_legacy(
        demand,
        pv if isinstance(pv, np.ndarray) else np.asarray(pv),
        results,
        bat_cap_kwh=bat_cap_kwh if bat_cap_kwh is not None else 0.0,
        energy_price=energy_price,
    )
