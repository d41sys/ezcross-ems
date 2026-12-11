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
import math
from collections.abc import Sequence
from dataclasses import dataclass
from numbers import Integral, Real
from typing import Any

import numpy as np

from app.services.optimization.schemas import (
    ProblemInputs,
    Solution,
)

logger = logging.getLogger(__name__)

_MAX_SEED = 2**32 - 1


def _normalize_zero(value: float) -> float:
    """Normalize negative zero (-0.0) to positive zero (0.0)."""
    return 0.0 if value == 0.0 else value


def _validate_finite_float(value: Any, name: str) -> float:
    """Validate that a value is a finite non-boolean real number."""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} must be a finite number, not bool")
    if not isinstance(value, (int, float, Real)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return _normalize_zero(numeric)


def _validate_non_bool_int(value: Any, name: str) -> int:
    """Validate that a value is a non-boolean integer."""
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, Integral)):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    return int(value)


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


def _compute_ci(
    values: Sequence[float], confidence: float = 0.95
) -> ConfidenceInterval:
    """Compute mean, std, and confidence interval for a sequence of values.

    Parameters
    ----------
    values : Sequence[float]
        Sample values from multiple runs
    confidence : float
        Confidence level in (0, 1) (default: 0.95 for 95% CI)

    Returns
    -------
    ConfidenceInterval
        Statistical summary with finite mean, std, and CI bounds

    Raises
    ------
    ValueError
        If values is empty, contains non-finite/bool elements, confidence is
        invalid, or computed bounds overflow finite float range.
    """
    conf = _validate_finite_float(confidence, "confidence")
    if not (0.0 < conf < 1.0):
        raise ValueError(
            f"confidence must be strictly between 0 and 1, got {confidence!r}"
        )

    cleaned = [
        _validate_finite_float(v, f"values[{idx}]") for idx, v in enumerate(values)
    ]
    n = len(cleaned)
    if n == 0:
        raise ValueError("values must not be empty")

    # Constant (or single-element) sequences have exact zero variance and zero drift
    first = cleaned[0]
    if n == 1 or all(v == first for v in cleaned):
        exact = _normalize_zero(first)
        return ConfidenceInterval(
            mean=exact,
            std=0.0,
            ci_lower=exact,
            ci_upper=exact,
            n_runs=n,
        )

    try:
        mean = math.fsum(cleaned) / n
    except OverflowError:
        mean = math.fsum(v / n for v in cleaned)
    if not math.isfinite(mean):
        raise ValueError("Mean computation overflowed finite float bounds")

    # Scale deviations by max magnitude to avoid squaring overflow on extreme values
    diffs = [v - mean for v in cleaned]
    if all(math.isfinite(d) for d in diffs):
        scale = max(abs(d) for d in diffs)
        norm_sq = math.fsum((d / scale) ** 2 for d in diffs) if scale > 0.0 else 0.0
    else:
        max_abs = max(abs(v) for v in cleaned)
        scaled = [v / max_abs for v in cleaned]
        scaled_mean = math.fsum(scaled) / n
        scaled_diffs = [x - scaled_mean for x in scaled]
        scale = max_abs
        norm_sq = math.fsum(d**2 for d in scaled_diffs)

    std = scale * math.sqrt(norm_sq / (n - 1)) if scale > 0.0 else 0.0
    if not math.isfinite(std):
        raise ValueError("Standard deviation overflowed finite float bounds")

    # Use t-distribution for sample confidence intervals
    from scipy import stats  # type: ignore[import-untyped]

    t_critical = float(stats.t.ppf((1.0 + conf) / 2.0, df=n - 1))
    if not math.isfinite(t_critical) or t_critical < 0.0:
        raise ValueError(
            f"confidence level {confidence!r} produced non-finite t-critical value"
        )

    margin = t_critical * std / math.sqrt(n)
    ci_lower = mean - margin
    ci_upper = mean + margin
    if not (
        math.isfinite(margin) and math.isfinite(ci_lower) and math.isfinite(ci_upper)
    ):
        raise ValueError("Confidence interval bounds overflowed finite float bounds")

    mean_norm = _normalize_zero(mean)
    std_norm = _normalize_zero(std)
    ci_lower_norm = _normalize_zero(min(ci_lower, mean_norm))
    ci_upper_norm = _normalize_zero(max(ci_upper, mean_norm))

    return ConfidenceInterval(
        mean=mean_norm,
        std=std_norm,
        ci_lower=ci_lower_norm,
        ci_upper=ci_upper_norm,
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
        Number of independent runs (default: 3, must be >= 1)
    seeds : list[int] | None
        Random seeds for each run in [0, 2**32 - 1]. If None, uses [0, 1, 2, ...]

    Returns
    -------
    SolutionWithConfidence
        Aggregated solution with confidence intervals

    Raises
    ------
    ValueError
        If algorithm is not stochastic, n_runs/seeds are invalid, or rollout
        horizons/metrics are invalid or mismatched.
    """
    if algorithm_name not in {"sac", "ppo"}:
        raise ValueError(
            f"Confidence intervals only supported for stochastic "
            f"algorithms (sac, ppo), got: {algorithm_name}"
        )

    validated_n_runs = _validate_non_bool_int(n_runs, "n_runs")
    if validated_n_runs < 1:
        raise ValueError(f"n_runs must be >= 1, got: {n_runs}")

    if seeds is None:
        resolved_seeds = list(range(validated_n_runs))
    else:
        if len(seeds) != validated_n_runs:
            raise ValueError(
                f"seeds list length ({len(seeds)}) must match n_runs ({validated_n_runs})"
            )
        resolved_seeds = []
        for idx, seed in enumerate(seeds):
            seed_int = _validate_non_bool_int(seed, f"seeds[{idx}]")
            if not (0 <= seed_int <= _MAX_SEED):
                raise ValueError(
                    f"seeds[{idx}] must be in [0, {_MAX_SEED}], got {seed_int}"
                )
            resolved_seeds.append(seed_int)

    logger.info(
        f"Computing confidence intervals for {algorithm_name} with {validated_n_runs} runs"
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
    for seed in resolved_seeds:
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

    # Validate uniform, non-empty dispatch horizons across all rollouts
    horizon = len(solutions[0].dispatch)
    if horizon == 0:
        raise ValueError("Rollout dispatch schedule must not be empty")
    for idx, sol in enumerate(solutions[1:], start=1):
        if len(sol.dispatch) != horizon:
            raise ValueError(
                f"Rollout {idx} dispatch length ({len(sol.dispatch)}) "
                f"does not match rollout 0 length ({horizon})"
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
    solve_time_ci = _compute_ci([s.solve_time_s for s in solutions])
    cost_mean = kpis_with_confidence.total_cost_eur.mean
    cost_std = kpis_with_confidence.total_cost_eur.std
    cost_variance = _normalize_zero(cost_std * cost_std)
    if not math.isfinite(cost_variance):
        raise ValueError("cost_variance_eur2 overflowed finite float bounds")

    raw_cv = cost_std / cost_mean if cost_mean > 0.0 else 0.0
    cost_cv = _normalize_zero(raw_cv) if math.isfinite(raw_cv) else 0.0

    metadata = {
        "algorithm": algorithm_name,
        "n_runs": validated_n_runs,
        "seeds": list(resolved_seeds),
        "mean_solve_time_s": solve_time_ci.mean,
        "std_solve_time_s": solve_time_ci.std,
        "cost_variance_eur2": cost_variance,
        "cost_coefficient_of_variation": cost_cv,
    }

    return SolutionWithConfidence(
        base_solution=solutions[0],  # First run as reference
        hourly_bands=hourly_bands,
        kpis_with_confidence=kpis_with_confidence,
        seeds=resolved_seeds,
        metadata=metadata,
    )
