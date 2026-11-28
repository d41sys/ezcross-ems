"""Benchmark report generator for algorithm comparison results.

Phase 6: Generate exportable reports from algorithm comparison data.

Exports:
- CSV: tabular comparison of all algorithms with key metrics
- PNG: bar charts for cost, runtime, and violations
- Shareable link: URL-encoded state for sharing comparison results
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BenchmarkResult:
    """A single algorithm's benchmark result."""

    algorithm: str
    status: str
    cost_eur: float | None
    solve_time_s: float | None
    violations: int
    grid_import_kwh: float | None = None
    grid_export_kwh: float | None = None
    self_consumption_pct: float | None = None
    self_sufficiency_pct: float | None = None
    peak_import_kw: float | None = None
    rank: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convert to JSON-serializable dict."""
        return {
            "algorithm": self.algorithm,
            "status": self.status,
            "cost_eur": self.cost_eur,
            "solve_time_s": self.solve_time_s,
            "violations": self.violations,
            "grid_import_kwh": self.grid_import_kwh,
            "grid_export_kwh": self.grid_export_kwh,
            "self_consumption_pct": self.self_consumption_pct,
            "self_sufficiency_pct": self.self_sufficiency_pct,
            "peak_import_kw": self.peak_import_kw,
            "rank": self.rank,
        }


@dataclass(frozen=True)
class BenchmarkReport:
    """Complete benchmark report with CSV, chart, and shareable link."""

    csv_content: str
    chart_png: bytes | None
    shareable_url: str
    summary: dict[str, Any]
    results_count: int
    best_algorithm: str | None

    def to_dict(self) -> dict[str, Any]:
        """Convert to JSON-serializable dict (excludes binary chart)."""
        return {
            "summary": self.summary,
            "results_count": self.results_count,
            "best_algorithm": self.best_algorithm,
            "shareable_url": self.shareable_url,
            "csv_available": bool(self.csv_content),
            "chart_available": self.chart_png is not None,
        }


# ---------------------------------------------------------------------------
# CSV generation
# ---------------------------------------------------------------------------

CSV_COLUMNS = [
    "algorithm",
    "status",
    "cost_eur",
    "solve_time_s",
    "violations",
    "grid_import_kwh",
    "grid_export_kwh",
    "self_consumption_pct",
    "self_sufficiency_pct",
    "peak_import_kw",
    "rank",
]


def generate_csv(results: list[BenchmarkResult]) -> str:
    """Generate a CSV string from benchmark results.

    Args:
        results: List of benchmark results to export

    Returns:
        CSV content as a string
    """
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()

    for result in results:
        row = result.to_dict()
        writer.writerow(row)

    return output.getvalue()


# ---------------------------------------------------------------------------
# Chart generation (PNG)
# ---------------------------------------------------------------------------


def generate_chart_png(results: list[BenchmarkResult]) -> bytes | None:
    """Generate a bar chart PNG comparing algorithms.

    Creates a 3-panel figure:
    - Cost comparison (EUR)
    - Runtime comparison (seconds)
    - Constraint violations

    Args:
        results: List of benchmark results to chart

    Returns:
        PNG image bytes, or None if matplotlib unavailable or no valid data
    """
    try:
        import matplotlib

        matplotlib.use("Agg")  # Non-interactive backend
        import matplotlib.pyplot as plt
        from matplotlib.ticker import MaxNLocator
    except ImportError:
        logger.warning("matplotlib not available; skipping chart generation")
        return None

    # Filter to results with numeric data
    valid_results = [
        r for r in results if r.cost_eur is not None and r.status != "error"
    ]

    if not valid_results:
        return None

    algorithms = [r.algorithm for r in valid_results]
    costs = [r.cost_eur for r in valid_results if r.cost_eur is not None]
    times = [
        r.solve_time_s if r.solve_time_s is not None else 0.0 for r in valid_results
    ]
    violations = [r.violations for r in valid_results]

    # Color scheme: green for best, blue for others, red for errors
    best_cost_idx = costs.index(min(costs)) if costs else 0
    bar_colors = [
        "#22c55e" if i == best_cost_idx else "#3b82f6" for i in range(len(algorithms))
    ]

    fig, axes = plt.subplots(1, 3, figsize=(15, 5))
    fig.suptitle("Algorithm Benchmark Comparison", fontsize=14, fontweight="bold")

    # Panel 1: Cost
    ax1 = axes[0]
    bars1 = ax1.bar(
        algorithms,
        costs,
        color=bar_colors,
        edgecolor="white",
        linewidth=0.5,
    )
    ax1.set_title("Total Cost (EUR)", fontsize=11)
    ax1.set_ylabel("Cost (EUR)")
    ax1.tick_params(axis="x", rotation=30)
    for bar, cost in zip(bars1, costs):
        ax1.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            f"{cost:.1f}",
            ha="center",
            va="bottom",
            fontsize=8,
        )

    # Panel 2: Runtime
    ax2 = axes[1]
    bars2 = ax2.bar(
        algorithms,
        times,
        color=bar_colors,
        edgecolor="white",
        linewidth=0.5,
    )
    ax2.set_title("Runtime (seconds)", fontsize=11)
    ax2.set_ylabel("Time (s)")
    ax2.tick_params(axis="x", rotation=30)
    for bar, t in zip(bars2, times):
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            f"{t:.2f}",
            ha="center",
            va="bottom",
            fontsize=8,
        )

    # Panel 3: Violations
    ax3 = axes[2]
    violation_colors = ["#ef4444" if v > 0 else "#22c55e" for v in violations]
    bars3 = ax3.bar(
        algorithms,
        violations,
        color=violation_colors,
        edgecolor="white",
        linewidth=0.5,
    )
    ax3.set_title("Constraint Violations", fontsize=11)
    ax3.set_ylabel("Violations")
    ax3.tick_params(axis="x", rotation=30)
    ax3.yaxis.set_major_locator(MaxNLocator(integer=True))
    for bar, v in zip(bars3, violations):
        ax3.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            str(v),
            ha="center",
            va="bottom",
            fontsize=8,
        )

    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)

    return buf.getvalue()


# ---------------------------------------------------------------------------
# Shareable link generation
# ---------------------------------------------------------------------------


def generate_shareable_link(
    results: list[BenchmarkResult],
    base_url: str = "/experiments/compare",
) -> str:
    """Generate a shareable URL encoding the comparison state.

    Encodes algorithm names and key metrics as URL query parameters.
    The URL can be decoded by the frontend to reconstruct the comparison view.

    Args:
        results: Benchmark results to encode
        base_url: Base URL path for the comparison page

    Returns:
        Complete shareable URL string
    """
    params: dict[str, str] = {}

    # Encode algorithm names
    algorithms = [r.algorithm for r in results]
    params["algorithms"] = ",".join(algorithms)

    # Encode key metrics as compact JSON
    metrics = []
    for r in results:
        m: dict[str, Any] = {"a": r.algorithm}
        if r.cost_eur is not None:
            m["c"] = round(r.cost_eur, 2)
        if r.solve_time_s is not None:
            m["t"] = round(r.solve_time_s, 4)
        m["v"] = r.violations
        metrics.append(m)

    params["metrics"] = json.dumps(metrics, separators=(",", ":"))

    # Add a hash for integrity verification
    payload = params["algorithms"] + "|" + params["metrics"]
    integrity = hashlib.sha256(payload.encode()).hexdigest()[:8]
    params["sig"] = integrity

    return f"{base_url}?{urllib.parse.urlencode(params)}"


def decode_shareable_link(url: str) -> dict[str, Any] | None:
    """Decode a shareable comparison link.

    Args:
        url: URL string to decode

    Returns:
        Decoded comparison state, or None if invalid
    """
    try:
        parsed = urllib.parse.urlparse(url)
        params = urllib.parse.parse_qs(parsed.query)

        algorithms_str = params.get("algorithms", [None])[0]
        metrics_str = params.get("metrics", [None])[0]
        signature = params.get("sig", [None])[0]

        if not algorithms_str or not metrics_str:
            return None

        # Verify integrity
        payload = algorithms_str + "|" + metrics_str
        expected_sig = hashlib.sha256(payload.encode()).hexdigest()[:8]
        if signature and signature != expected_sig:
            logger.warning("Shareable link signature mismatch — possible tampering")
            return None

        algorithms = algorithms_str.split(",")
        metrics = json.loads(metrics_str)

        return {
            "algorithms": algorithms,
            "metrics": metrics,
            "valid": True,
        }
    except (json.JSONDecodeError, IndexError, ValueError):
        logger.warning("Failed to decode shareable link: %s", url)
        return None


# ---------------------------------------------------------------------------
# Main report generator
# ---------------------------------------------------------------------------


def generate_benchmark_report(
    comparison_results: list[dict[str, Any]],
    base_url: str = "/experiments/compare",
) -> BenchmarkReport:
    """Generate a complete benchmark report from comparison results.

    Args:
        comparison_results: List of algorithm comparison result dicts
            (from AlgorithmComparisonService.compare_algorithms)
        base_url: Base URL for shareable link generation

    Returns:
        BenchmarkReport with CSV, chart, and shareable link

    Raises:
        ValueError: If comparison_results is empty
    """
    if not comparison_results:
        raise ValueError("No comparison results provided")

    # Convert dicts to BenchmarkResult objects
    results: list[BenchmarkResult] = []
    for r in comparison_results:
        results.append(
            BenchmarkResult(
                algorithm=r.get("name", r.get("algorithm", "unknown")),
                status=r.get("status", "unknown"),
                cost_eur=r.get("cost_eur"),
                solve_time_s=r.get("solve_time_s"),
                violations=r.get("violations", 0),
                grid_import_kwh=r.get("grid_import_kwh"),
                grid_export_kwh=r.get("grid_export_kwh"),
                self_consumption_pct=r.get("self_consumption_pct"),
                self_sufficiency_pct=r.get("self_sufficiency_pct"),
                peak_import_kw=r.get("peak_import_kw"),
                rank=r.get("rank"),
                metadata=r.get("metadata", {}),
            )
        )

    # Generate CSV
    csv_content = generate_csv(results)

    # Generate chart
    chart_png = generate_chart_png(results)

    # Generate shareable link
    shareable_url = generate_shareable_link(results, base_url)

    # Build summary
    valid = [r for r in results if r.cost_eur is not None and r.status != "error"]
    if valid:
        best = min(valid, key=lambda r: r.cost_eur or float("inf"))
        best_algorithm = best.algorithm
        avg_cost = (
            sum(r.cost_eur for r in valid if r.cost_eur is not None) / len(valid)
            if valid
            else 0.0
        )
        avg_time = (
            sum(r.solve_time_s or 0.0 for r in valid) / len(valid) if valid else 0.0
        )
        total_violations = sum(r.violations for r in valid)
    else:
        best_algorithm = None
        avg_cost = 0.0
        avg_time = 0.0
        total_violations = 0

    summary = {
        "total_algorithms": len(results),
        "successful_algorithms": len(valid),
        "failed_algorithms": len(results) - len(valid),
        "best_algorithm": best_algorithm,
        "average_cost_eur": round(avg_cost, 2) if avg_cost else None,
        "average_runtime_s": round(avg_time, 4) if avg_time else None,
        "total_violations": total_violations,
    }

    return BenchmarkReport(
        csv_content=csv_content,
        chart_png=chart_png,
        shareable_url=shareable_url,
        summary=summary,
        results_count=len(results),
        best_algorithm=best_algorithm,
    )
