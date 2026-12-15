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
import hmac
import io
import json
import logging
import math
import numbers
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})
MAX_SHAREABLE_LINK_LENGTH = 8_192


def _sanitize_finite_float(value: Any) -> float | None:
    """Return value as a finite float, or None for None/bool/non-numeric/NaN/Inf."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, numbers.Real):
        fval = float(value)
        return fval if math.isfinite(fval) else None
    return None


def _sanitize_int(value: Any, default: int | None = 0) -> int | None:
    """Return value as a non-bool int, or default if invalid."""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    return default


def _sanitize_csv_cell(value: Any) -> Any:
    """Neutralize CSV formula injection (OWASP CWE-1236) on string cells."""
    if not isinstance(value, str) or not value:
        return value
    stripped = value.lstrip(" \t\r\n\x00\x0b\x0c")
    if value[0] in _CSV_FORMULA_PREFIXES or (
        stripped and stripped[0] in _CSV_FORMULA_PREFIXES
    ):
        return f"'{value}"
    return value


def _validate_base_url(base_url: str) -> str:
    """Validate that base_url is an http(s) URL or a relative '/' path without control chars."""
    if not isinstance(base_url, str) or not base_url:
        raise ValueError("base_url must be a non-empty string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in base_url):
        raise ValueError("base_url must not contain control characters")
    if base_url != base_url.strip():
        raise ValueError("base_url must not contain leading or trailing whitespace")

    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme:
        if parsed.scheme not in _ALLOWED_URL_SCHEMES or not parsed.netloc:
            raise ValueError(
                f"base_url must use http:// or https:// with a host, got {base_url!r}"
            )
        return base_url

    if not base_url.startswith("/") or base_url.startswith("//") or parsed.netloc:
        raise ValueError(
            f"base_url must be an http/https URL or relative '/' path, got {base_url!r}"
        )
    return base_url


def _safe_mean(values: list[float]) -> float | None:
    """Compute arithmetic mean via math.fsum, returning None on empty or overflow."""
    if not values:
        return None
    try:
        mean = math.fsum(values) / len(values)
    except OverflowError:
        return None
    return mean if math.isfinite(mean) else None


def _reject_non_finite_json(token: str) -> Any:
    """Reject NaN/Infinity tokens when parsing JSON payloads."""
    raise ValueError(f"Non-finite JSON constant not allowed: {token}")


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
        """Convert to strictly JSON-serializable dict (non-finite floats -> None)."""
        violations = _sanitize_int(self.violations, default=0)
        return {
            "algorithm": self.algorithm,
            "status": self.status,
            "cost_eur": _sanitize_finite_float(self.cost_eur),
            "solve_time_s": _sanitize_finite_float(self.solve_time_s),
            "violations": violations if violations is not None else 0,
            "grid_import_kwh": _sanitize_finite_float(self.grid_import_kwh),
            "grid_export_kwh": _sanitize_finite_float(self.grid_export_kwh),
            "self_consumption_pct": _sanitize_finite_float(self.self_consumption_pct),
            "self_sufficiency_pct": _sanitize_finite_float(self.self_sufficiency_pct),
            "peak_import_kw": _sanitize_finite_float(self.peak_import_kw),
            "rank": _sanitize_int(self.rank, default=None),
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
        row = {key: _sanitize_csv_cell(val) for key, val in result.to_dict().items()}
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

    # Filter to results with finite numeric cost data
    valid_entries: list[tuple[BenchmarkResult, float, float]] = []
    for r in results:
        if r.status == "error":
            continue
        cost = _sanitize_finite_float(r.cost_eur)
        if cost is None:
            continue
        solve_time = _sanitize_finite_float(r.solve_time_s)
        valid_entries.append((r, cost, solve_time if solve_time is not None else 0.0))

    if not valid_entries:
        return None

    algorithms = [r.algorithm for r, _, _ in valid_entries]
    costs = [cost for _, cost, _ in valid_entries]
    times = [t for _, _, t in valid_entries]
    violations = [
        v if (v := _sanitize_int(r.violations, default=0)) is not None else 0
        for r, _, _ in valid_entries
    ]

    # Color scheme: green for best, blue for others
    best_cost_idx = costs.index(min(costs))
    bar_colors = [
        "#22c55e" if i == best_cost_idx else "#3b82f6" for i in range(len(algorithms))
    ]

    fig, axes = plt.subplots(1, 3, figsize=(15, 5))
    try:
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
        buf.seek(0)
        return buf.getvalue()
    finally:
        plt.close(fig)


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
    _validate_base_url(base_url)

    params: dict[str, str] = {}

    # Encode algorithm names
    algorithms = [r.algorithm for r in results]
    params["algorithms"] = ",".join(algorithms)

    # Encode key metrics as compact strict JSON (no NaN/Inf)
    metrics: list[dict[str, Any]] = []
    for r in results:
        m: dict[str, Any] = {"a": r.algorithm}
        cost = _sanitize_finite_float(r.cost_eur)
        if cost is not None:
            m["c"] = round(cost, 2)
        solve_time = _sanitize_finite_float(r.solve_time_s)
        if solve_time is not None:
            m["t"] = round(solve_time, 4)
        violations = _sanitize_int(r.violations, default=0)
        m["v"] = violations if violations is not None else 0
        metrics.append(m)

    params["metrics"] = json.dumps(metrics, separators=(",", ":"), allow_nan=False)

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
    if not isinstance(url, str) or len(url) > MAX_SHAREABLE_LINK_LENGTH:
        return None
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
        if not signature or not hmac.compare_digest(signature, expected_sig):
            logger.warning("Shareable link missing or mismatched signature")
            return None

        algorithms = algorithms_str.split(",")
        metrics = json.loads(metrics_str, parse_constant=_reject_non_finite_json)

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

    _validate_base_url(base_url)

    # Convert dicts to BenchmarkResult objects (sanitizing non-finite floats)
    results: list[BenchmarkResult] = []
    for r in comparison_results:
        violations = _sanitize_int(r.get("violations", 0), default=0)
        results.append(
            BenchmarkResult(
                algorithm=str(r.get("name", r.get("algorithm", "unknown"))),
                status=str(r.get("status", "unknown")),
                cost_eur=_sanitize_finite_float(r.get("cost_eur")),
                solve_time_s=_sanitize_finite_float(r.get("solve_time_s")),
                violations=violations if violations is not None else 0,
                grid_import_kwh=_sanitize_finite_float(r.get("grid_import_kwh")),
                grid_export_kwh=_sanitize_finite_float(r.get("grid_export_kwh")),
                self_consumption_pct=_sanitize_finite_float(
                    r.get("self_consumption_pct")
                ),
                self_sufficiency_pct=_sanitize_finite_float(
                    r.get("self_sufficiency_pct")
                ),
                peak_import_kw=_sanitize_finite_float(r.get("peak_import_kw")),
                rank=_sanitize_int(r.get("rank"), default=None),
                metadata=r.get("metadata", {}),
            )
        )

    # Generate CSV
    csv_content = generate_csv(results)

    # Generate chart
    chart_png = generate_chart_png(results)

    # Generate shareable link
    shareable_url = generate_shareable_link(results, base_url)

    # Build summary using finite values only and math.fsum accumulation
    valid_with_cost: list[tuple[BenchmarkResult, float]] = []
    for res in results:
        if res.status == "error":
            continue
        cost = _sanitize_finite_float(res.cost_eur)
        if cost is not None:
            valid_with_cost.append((res, cost))

    if valid_with_cost:
        best_result, _ = min(valid_with_cost, key=lambda pair: pair[1])
        best_algorithm: str | None = best_result.algorithm
        valid_costs = [cost for _, cost in valid_with_cost]
        valid_times = [
            t
            for res, _ in valid_with_cost
            if (t := _sanitize_finite_float(res.solve_time_s)) is not None
        ]
        avg_cost = _safe_mean(valid_costs)
        avg_time = _safe_mean(valid_times)
        total_violations = 0
        for res, _ in valid_with_cost:
            total_violations += res.violations
    else:
        best_algorithm = None
        avg_cost = None
        avg_time = None
        total_violations = 0

    summary: dict[str, Any] = {
        "total_algorithms": len(results),
        "successful_algorithms": len(valid_with_cost),
        "failed_algorithms": len(results) - len(valid_with_cost),
        "best_algorithm": best_algorithm,
        "average_cost_eur": round(avg_cost, 2) if avg_cost is not None else None,
        "average_runtime_s": round(avg_time, 4) if avg_time is not None else None,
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
