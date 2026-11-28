"""Simulation validation against measured data — Phase F.3/F.4.

Pure functions (no DB access). All functions take dicts/lists as input
and return dicts as output.

Metrics computed:
- MAPE  : Mean Absolute Percentage Error
- RMSE  : Root Mean Square Error
- MAE   : Mean Absolute Error
- bias  : Systematic over/under-prediction (%)
"""

from __future__ import annotations

import math
from typing import Any

# Validation status thresholds (MAPE %)
_PASS_THRESHOLD = 15.0
_WARN_THRESHOLD = 25.0


def _mape(simulated: list[float], measured: list[float]) -> float:
    """Compute Mean Absolute Percentage Error (%).

    Pairs where measured == 0 are excluded to avoid division by zero.
    Returns 0.0 if no valid pairs remain.
    """
    errors: list[float] = []
    for sim, meas in zip(simulated, measured, strict=False):
        if meas != 0.0:
            errors.append(abs((meas - sim) / meas) * 100.0)
    if not errors:
        return 0.0
    return sum(errors) / len(errors)


def _rmse(simulated: list[float], measured: list[float]) -> float:
    """Compute Root Mean Square Error."""
    n = min(len(simulated), len(measured))
    if n == 0:
        return 0.0
    sq_sum = sum(
        (s - m) ** 2 for s, m in zip(simulated[:n], measured[:n], strict=False)
    )
    return math.sqrt(sq_sum / n)


def _mae(simulated: list[float], measured: list[float]) -> float:
    """Compute Mean Absolute Error."""
    n = min(len(simulated), len(measured))
    if n == 0:
        return 0.0
    return (
        sum(abs(s - m) for s, m in zip(simulated[:n], measured[:n], strict=False)) / n
    )


def _bias_pct(simulated: list[float], measured: list[float]) -> float:
    """Compute bias as (mean(simulated) - mean(measured)) / mean(measured) * 100.

    Positive = over-prediction, negative = under-prediction.
    Returns 0.0 if mean(measured) is zero.
    """
    n = min(len(simulated), len(measured))
    if n == 0:
        return 0.0
    mean_sim = sum(simulated[:n]) / n
    mean_meas = sum(measured[:n]) / n
    if mean_meas == 0.0:
        return 0.0
    return (mean_sim - mean_meas) / mean_meas * 100.0


def _validation_status(mape_pct: float) -> str:
    """Map MAPE value to validation status label."""
    if mape_pct < _PASS_THRESHOLD:
        return "PASS"
    if mape_pct < _WARN_THRESHOLD:
        return "WARN"
    return "FAIL"


def compute_validation_metrics(
    simulated: list[float],
    measured: list[float],
    metric_name: str,
) -> dict[str, float | str]:
    """Compute MAPE, RMSE, MAE, bias between simulated and measured values.

    Args:
        simulated: Model-predicted values.
        measured: Ground-truth measured values.
        metric_name: Human-readable name for the metric (e.g. "PV generation").

    Returns:
        Dictionary with keys:
          - metric_name (str)
          - mape_pct (float)
          - rmse (float)
          - mae (float)
          - bias_pct (float)
          - n_samples (float/int)
          - status (str): "PASS" | "WARN" | "FAIL"
    """
    if not simulated or not measured:
        return {
            "metric_name": metric_name,
            "mape_pct": 0.0,
            "rmse": 0.0,
            "mae": 0.0,
            "bias_pct": 0.0,
            "n_samples": 0,
            "status": "PASS",
        }

    n = min(len(simulated), len(measured))
    mape = round(_mape(simulated, measured), 4)
    rmse = round(_rmse(simulated, measured), 4)
    mae = round(_mae(simulated, measured), 4)
    bias = round(_bias_pct(simulated, measured), 4)
    status = _validation_status(mape)

    return {
        "metric_name": metric_name,
        "mape_pct": mape,
        "rmse": rmse,
        "mae": mae,
        "bias_pct": bias,
        "n_samples": n,
        "status": status,
    }


def validate_pv_forecast(
    simulated_kwh: list[float],
    measured_kwh: list[float],
) -> dict[str, Any]:
    """Validate PV forecast against measured generation.

    Args:
        simulated_kwh: pvlib-modelled hourly PV generation.
        measured_kwh: Metered/measured PV generation for the same periods.

    Returns:
        Validation metrics dict plus PV-specific totals.
    """
    base = compute_validation_metrics(
        simulated=simulated_kwh,
        measured=measured_kwh,
        metric_name="PV generation",
    )
    n = min(len(simulated_kwh), len(measured_kwh))
    total_sim = round(sum(simulated_kwh[:n]), 2)
    total_meas = round(sum(measured_kwh[:n]), 2)

    return {
        **base,
        "total_simulated_kwh": total_sim,
        "total_measured_kwh": total_meas,
        "source": "pvlib-physics",
    }


def validate_demand_forecast(
    simulated_kwh: list[float],
    measured_kwh: list[float],
) -> dict[str, Any]:
    """Validate demand forecast against smart meter data.

    Args:
        simulated_kwh: Model-predicted hourly energy demand.
        measured_kwh: Smart-meter readings for the same periods.

    Returns:
        Validation metrics dict plus demand-specific totals.
    """
    base = compute_validation_metrics(
        simulated=simulated_kwh,
        measured=measured_kwh,
        metric_name="Demand",
    )
    n = min(len(simulated_kwh), len(measured_kwh))
    total_sim = round(sum(simulated_kwh[:n]), 2)
    total_meas = round(sum(measured_kwh[:n]), 2)

    return {
        **base,
        "total_simulated_kwh": total_sim,
        "total_measured_kwh": total_meas,
        "source": "tabula-degree-day",
    }


def generate_validation_report(
    project_name: str,
    site_type: str,
    pv_validation: dict[str, Any] | None,
    demand_validation: dict[str, Any] | None,
    optimization_kpis: dict[str, Any] | None,
) -> dict[str, Any]:
    """Assemble full validation report dict for API response.

    Args:
        project_name: Human-readable project name.
        site_type: Site/project type string (e.g. "OFFICE", "RESIDENTIAL").
        pv_validation: Result from validate_pv_forecast(), or None.
        demand_validation: Result from validate_demand_forecast(), or None.
        optimization_kpis: KPI dict from the optimization engine, or None.

    Returns:
        Full validation report with an overall_status derived from the worst
        individual status.
    """
    sections: dict[str, Any] = {}
    statuses: list[str] = []

    if pv_validation is not None:
        sections["pv"] = pv_validation
        statuses.append(str(pv_validation.get("status", "PASS")))

    if demand_validation is not None:
        sections["demand"] = demand_validation
        statuses.append(str(demand_validation.get("status", "PASS")))

    if optimization_kpis is not None:
        sections["optimization_kpis"] = optimization_kpis

    overall = _aggregate_status(statuses)

    return {
        "project_name": project_name,
        "site_type": site_type,
        "overall_status": overall,
        "sections": sections,
    }


def _aggregate_status(statuses: list[str]) -> str:
    """Return the worst status from a list of status strings.

    Priority: FAIL > WARN > PASS.
    """
    if not statuses:
        return "PASS"
    if "FAIL" in statuses:
        return "FAIL"
    if "WARN" in statuses:
        return "WARN"
    return "PASS"
