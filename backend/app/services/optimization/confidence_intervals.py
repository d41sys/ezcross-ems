"""Confidence interval computation for stochastic optimization algorithms.

Phase 5: Statistical analysis of Deep RL algorithms (SAC/PPO) via multi-seed execution.

According to the plan, stochastic algorithms should:
- Run 3 times with different seeds
- Report mean ± std deviation
- Compute 95% confidence intervals for key metrics
- Frontend displays as shaded area around line charts

This module provides:
- Multi-rollout execution with different random seeds
- Statistical aggregation (mean, std, CI) across runs
- Hourly confidence bands for dispatch schedules
- KPI uncertainty quantification
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.services.optimization.schemas import (
    ProblemInputs,
    Solution,
)

logger = logging.getLogger(__name__)


@dataclass
class ConfidenceInterval:
    """Confidence interval for a single metric."""

    mean: float
    std: float
    ci_lower: float
    ci_upper: float
    n_runs: int

    def to_dict(self) -> dict[str, Any]:
        """Convert to JSON-serializable dict."""
        return {
            "mean": self.mean,
            "std": self.std,
            "ci_lower": self.ci_lower,
            "ci_upper": self.ci_upper,
            "n_runs": self.n_runs,
        }


@dataclass
class HourlyConfidenceBands:
    """Confidence bands for hourly dispatch values."""

    hour: int
    battery_charge_kw: ConfidenceInterval
    battery_discharge_kw: ConfidenceInterval
    grid_import_kw: ConfidenceInterval
    grid_export_kw: ConfidenceInterval
    battery_soc: ConfidenceInterval

    def to_dict(self) -> dict[str, Any]:
        """Convert to JSON-serializable dict."""
        return {
            "hour": self.hour,
            "battery_charge_kw": self.battery_charge_kw.to_dict(),
            "battery_discharge_kw": self.battery_discharge_kw.to_dict(),
            "grid_import_kw": self.grid_import_kw.to_dict(),
            "grid_export_kw": self.grid_export_kw.to_dict(),
            "battery_soc": self.battery_soc.to_dict(),
        }


@dataclass
class KPIsWithConfidence:
    """KPIs with confidence intervals."""

    total_cost_eur: ConfidenceInterval
    grid_import_kwh: ConfidenceInterval
    grid_export_kwh: ConfidenceInterval
    self_consumption_pct: ConfidenceInterval
    self_sufficiency_pct: ConfidenceInterval
    peak_import_kw: ConfidenceInterval

    def to_dict(self) -> dict[str, Any]:
        """Convert to JSON-serializable dict."""
        return {
            "total_cost_eur": self.total_cost_eur.to_dict(),
            "grid_import_kwh": self.grid_import_kwh.to_dict(),
            "grid_export_kwh": self.grid_export_kwh.to_dict(),
            "self_consumption_pct": self.self_consumption_pct.to_dict(),
            "self_sufficiency_pct": self.self_sufficiency_pct.to_dict(),
            "peak_import_kw": self.peak_import_kw.to_dict(),
        }


@dataclass
class SolutionWithConfidence:
    """Solution with confidence intervals from multiple runs."""

    base_solution: Solution  # First run (seed 0)
    hourly_bands: list[HourlyConfidenceBands]
    kpis_with_confidence: KPIsWithConfidence
    seeds: list[int]
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Convert to JSON-serializable dict."""
        return {
            "algorithm": self.base_solution.algorithm,
            "status": self.base_solution.status,
            "mean_cost_eur": self.kpis_with_confidence.total_cost_eur.mean,
            "cost_std_eur": self.kpis_with_confidence.total_cost_eur.std,
            "cost_ci_lower_eur": self.kpis_with_confidence.total_cost_eur.ci_lower,
            "cost_ci_upper_eur": self.kpis_with_confidence.total_cost_eur.ci_upper,
            "hourly_bands": [band.to_dict() for band in self.hourly_bands],
            "kpis_with_confidence": self.kpis_with_confidence.to_dict(),
            "seeds": self.seeds,
            "n_runs": len(self.seeds),
            "metadata": self.metadata,
        }


def _compute_ci(values: list[float], confidence: float = 0.95) -> ConfidenceInterval:
    """Compute mean, std, and confidence interval for a list of values.

    Parameters
    ----------
    values : list[float]
        Sample values from multiple runs
    confidence : float
        Confidence level (default: 0.95 for 95% CI)

    Returns
    -------
    ConfidenceInterval
        Statistical summary with mean, std, and CI bounds
    """
    values_arr = np.array(values)
    n = len(values_arr)
    mean = float(np.mean(values_arr))
    std = float(np.std(values_arr, ddof=1)) if n > 1 else 0.0

    # Use t-distribution for small samples (n < 30)
    if n > 1:
        from scipy import stats  # type: ignore[import-untyped]

        t_critical = stats.t.ppf((1 + confidence) / 2, df=n - 1)
        margin = t_critical * std / np.sqrt(n)
    else:
        margin = 0.0

    return ConfidenceInterval(
        mean=mean,
        std=std,
        ci_lower=mean - margin,
        ci_upper=mean + margin,
        n_runs=n,
    )


def compute_confidence_intervals(
    inputs: ProblemInputs,
    algorithm_name: str,
    n_runs: int = 3,
    seeds: list[int] | None = None,
) -> SolutionWithConfidence:
    """Run stochastic algorithm multiple times and compute confidence intervals.

    Parameters
    ----------
    inputs : ProblemInputs
        Problem specification
    algorithm_name : str
        Algorithm to run (must be 'sac' or 'ppo')
    n_runs : int
        Number of independent runs (default: 3)
    seeds : list[int] | None
        Random seeds for each run. If None, uses [0, 1, 2, ...]

    Returns
    -------
    SolutionWithConfidence
        Aggregated solution with confidence intervals

    Raises
    ------
    ValueError
        If algorithm is not stochastic (must be SAC or PPO)
    """
    if algorithm_name not in {"sac", "ppo"}:
        raise ValueError(
            f"Confidence intervals only supported for stochastic "
            f"algorithms (sac, ppo), got: {algorithm_name}"
        )

    if seeds is None:
        seeds = list(range(n_runs))

    if len(seeds) != n_runs:
        raise ValueError(
            f"seeds list length ({len(seeds)}) must match n_runs ({n_runs})"
        )

    logger.info(
        f"Computing confidence intervals for {algorithm_name} with {n_runs} runs"
    )

    # Import algorithm modules
    if algorithm_name == "sac":
        from app.services.optimization.algorithms.sac_dispatch import solve_sac

        solve_fn = solve_sac
    else:  # ppo
        from app.services.optimization.algorithms.ppo_dispatch import solve_ppo

        solve_fn = solve_ppo

    # Run algorithm multiple times with different seeds
    solutions: list[Solution] = []
    for seed in seeds:
        # Set numpy random seed for reproducibility
        np.random.seed(seed)

        # Run algorithm (note: SB3 has internal seeding, but we set
        # numpy seed for consistency)
        solution = solve_fn(inputs)
        solutions.append(solution)
        logger.info(
            f"Run {seed}: cost={solution.kpis.total_cost_eur:.2f} EUR, "
            f"time={solution.solve_time_s:.3f}s"
        )

    if not solutions:
        raise RuntimeError(
            f"No solutions produced for {algorithm_name} with {n_runs} runs. "
            f"All runs may have failed."
        )

    # Aggregate KPIs
    kpis_with_confidence = KPIsWithConfidence(
        total_cost_eur=_compute_ci([s.kpis.total_cost_eur for s in solutions]),
        grid_import_kwh=_compute_ci([s.kpis.grid_import_kwh for s in solutions]),
        grid_export_kwh=_compute_ci([s.kpis.grid_export_kwh for s in solutions]),
        self_consumption_pct=_compute_ci(
            [s.kpis.self_consumption_pct for s in solutions]
        ),
        self_sufficiency_pct=_compute_ci(
            [s.kpis.self_sufficiency_pct for s in solutions]
        ),
        peak_import_kw=_compute_ci([s.kpis.peak_import_kw for s in solutions]),
    )

    # Aggregate hourly dispatch with confidence bands
    horizon = len(solutions[0].dispatch)
    hourly_bands: list[HourlyConfidenceBands] = []

    for h in range(horizon):
        hourly_bands.append(
            HourlyConfidenceBands(
                hour=h,
                battery_charge_kw=_compute_ci(
                    [s.dispatch[h].battery_charge_kw for s in solutions]
                ),
                battery_discharge_kw=_compute_ci(
                    [s.dispatch[h].battery_discharge_kw for s in solutions]
                ),
                grid_import_kw=_compute_ci(
                    [s.dispatch[h].grid_import_kw for s in solutions]
                ),
                grid_export_kw=_compute_ci(
                    [s.dispatch[h].grid_export_kw for s in solutions]
                ),
                battery_soc=_compute_ci([s.dispatch[h].battery_soc for s in solutions]),
            )
        )

    # Compute aggregate metadata
    solve_times = [s.solve_time_s for s in solutions]
    metadata = {
        "algorithm": algorithm_name,
        "n_runs": n_runs,
        "seeds": seeds,
        "mean_solve_time_s": float(np.mean(solve_times)),
        "std_solve_time_s": float(np.std(solve_times, ddof=1)) if n_runs > 1 else 0.0,
        "cost_variance_eur2": kpis_with_confidence.total_cost_eur.std**2,
        "cost_coefficient_of_variation": (
            kpis_with_confidence.total_cost_eur.std
            / kpis_with_confidence.total_cost_eur.mean
            if kpis_with_confidence.total_cost_eur.mean > 0
            else 0.0
        ),
    }

    return SolutionWithConfidence(
        base_solution=solutions[0],  # First run as reference
        hourly_bands=hourly_bands,
        kpis_with_confidence=kpis_with_confidence,
        seeds=seeds,
        metadata=metadata,
    )
