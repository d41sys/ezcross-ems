"""P10 Run & Study Report Export Service (JSON / Print-Ready HTML / Native XLSX).

Supports two role presets:
- ``business``: executive summary with baseline-delta savings, peak & CO2
  impact, asset fleet overview, and plain-language takeaways.
- ``research``: reproducibility card with run IDs, algorithm & parameters,
  full KPI comparison matrix, per-step dispatch statistics, and provenance.

Supports two scopes:
- ``environment``: single environment study with optional explicit or
  auto-selected baseline and candidate simulations.
- ``portfolio``: workspace or user-wide portfolio roll-up & MCDA benchmark.
"""

from __future__ import annotations

import html
import importlib
import io
import math
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AlgorithmType, AssetType, SimulationStatus
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.repositories import workspace_repository
from app.schemas.portfolio_reports import (
    PortfolioEnvironmentRow,
    ReportAssetRow,
    ReportGenerateRequest,
    ReportJsonPayload,
    ReportKpiDeltaRow,
)
from app.services.calculations.ems_portfolio_scorecard import (
    evaluate_scenario_scorecard,
)
from app.services.portfolio_service import get_portfolio_summary

DIGIRES_ACCENT_HEX = "#0B6E3B"
DIGIRES_ACCENT_DARK_HEX = "#08532C"
DIGIRES_ACCENT_LIGHT_HEX = "#EAF5EF"
_MAX_DISPATCH_SAMPLE_ROWS = 168

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Canonical KPI rows extracted from Simulation.kpis
_KPI_DEFINITIONS: tuple[
    tuple[str, tuple[str, ...], str, str, Literal["cost", "benefit", "neutral"]], ...
] = (
    (
        "total_cost_eur",
        ("total_cost_eur", "energy_cost_eur"),
        "Total Energy Cost",
        "EUR",
        "cost",
    ),
    (
        "peak_import_kw",
        ("peak_import_kw", "peak_demand_kw"),
        "Peak Grid Import",
        "kW",
        "cost",
    ),
    ("grid_import_kwh", ("grid_import_kwh",), "Grid Import Energy", "kWh", "cost"),
    ("grid_export_kwh", ("grid_export_kwh",), "Grid Export Energy", "kWh", "benefit"),
    (
        "self_sufficiency_pct",
        ("self_sufficiency_pct",),
        "Self-Sufficiency",
        "%",
        "benefit",
    ),
    (
        "self_consumption_pct",
        ("self_consumption_pct",),
        "Self-Consumption",
        "%",
        "benefit",
    ),
    (
        "co2_emissions_kg",
        ("co2_emissions_kg", "co2_kg"),
        "CO2 Emissions",
        "kg CO2",
        "cost",
    ),
    (
        "co2_savings_kg",
        ("co2_savings_kg",),
        "CO2 Savings vs Grid-Only",
        "kg CO2",
        "benefit",
    ),
    (
        "renewable_share_pct",
        ("renewable_share_pct",),
        "Renewable Share",
        "%",
        "benefit",
    ),
    ("lcoe_eur_kwh", ("lcoe_eur_kwh",), "Levelized Cost (LCOE)", "EUR/kWh", "cost"),
    ("npv_eur", ("npv_eur",), "Net Present Value (NPV)", "EUR", "benefit"),
    (
        "simple_payback_years",
        ("simple_payback_years",),
        "Simple Payback",
        "years",
        "cost",
    ),
    (
        "battery_cycles",
        ("battery_cycles",),
        "Battery Equivalent Cycles",
        "cycles",
        "neutral",
    ),
    ("solve_time_s", ("solve_time_s",), "Solver Wall-Clock Time", "s", "cost"),
)


@dataclass(frozen=True)
class GeneratedReportResult:
    """Resolved report artifact returned to the thin HTTP adapter."""

    payload: ReportJsonPayload
    content: bytes | str
    media_type: str
    filename: str


@dataclass(frozen=True)
class _EnvSimContext:
    simulation: Simulation
    strategy: Strategy
    scenario: Scenario


class _CellProtocol(Protocol):
    value: Any
    font: Any
    fill: Any


class _ColumnDimensionProtocol(Protocol):
    width: float


class _WorksheetProtocol(Protocol):
    title: str
    column_dimensions: dict[str, _ColumnDimensionProtocol]

    def append(self, iterable: Sequence[object]) -> None: ...

    def iter_rows(
        self,
        min_row: int | None = None,
        max_row: int | None = None,
    ) -> Any: ...


class _WorkbookProtocol(Protocol):
    @property
    def active(self) -> _WorksheetProtocol | None: ...

    def create_sheet(self, title: str) -> _WorksheetProtocol: ...

    def save(self, filename: io.BytesIO) -> None: ...


def _esc(value: Any) -> str:
    """HTML-escape any value safely (XSS defense-in-depth)."""
    if value is None:
        return "—"
    return html.escape(str(value), quote=True)


def _safe_excel_cell(value: Any) -> int | float | str | None:
    """Keep numeric values native for Excel and guard string cells against formula injection."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        return value if math.isfinite(float(value)) else None
    text = str(value)
    if text and text[0] in _FORMULA_PREFIXES:
        return f"'{text}"
    return text


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    fval = float(value)
    return fval if math.isfinite(fval) else None


def _extract_kpi(kpis: Mapping[str, Any] | None, keys: tuple[str, ...]) -> float | None:
    if not isinstance(kpis, Mapping):
        return None
    for key in keys:
        if key in kpis:
            val = _finite_float(kpis[key])
            if val is not None:
                return val
    return None


def _fmt_num(value: float | None, decimals: int = 2, unit: str = "") -> str:
    if value is None:
        return "—"
    formatted = f"{value:,.{decimals}f}"
    return f"{formatted} {unit}".strip() if unit else formatted


def _fmt_signed(value: float | None, decimals: int = 2, suffix: str = "") -> str:
    if value is None:
        return "—"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:,.{decimals}f}{suffix}"


def _slugify_filename(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower()).strip("-")
    return cleaned[:64] or "report"


def build_kpi_delta_rows(
    baseline_kpis: Mapping[str, Any] | None,
    candidate_kpis: Mapping[str, Any] | None,
) -> list[ReportKpiDeltaRow]:
    """Compute baseline vs candidate KPI comparison rows."""
    rows: list[ReportKpiDeltaRow] = []
    for metric, keys, label, unit, direction in _KPI_DEFINITIONS:
        base_val = _extract_kpi(baseline_kpis, keys)
        cand_val = _extract_kpi(candidate_kpis, keys)
        if base_val is None and cand_val is None:
            continue

        delta: float | None = None
        delta_pct: float | None = None
        if base_val is not None and cand_val is not None:
            delta = round(math.fsum([cand_val, -base_val]), 4)
            if base_val != 0.0:
                delta_pct = round((delta / abs(base_val)) * 100.0, 2)

        rows.append(
            ReportKpiDeltaRow(
                metric=metric,
                label=label,
                unit=unit,
                baseline=round(base_val, 4) if base_val is not None else None,
                candidate=round(cand_val, 4) if cand_val is not None else None,
                delta=delta,
                delta_pct=delta_pct,
                direction=direction,
            )
        )
    return rows


def compute_dispatch_summary(
    dispatch: Sequence[Mapping[str, Any]] | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Compute per-step dispatch summary statistics and a bounded numeric sample."""
    if not dispatch:
        return None, []

    field_aliases: dict[str, tuple[str, ...]] = {
        "demand_kw": ("demand_kw", "load_kw", "electricity_demand_kw"),
        "pv_kw": ("pv_kw", "pv_generation_kw", "solar_kw"),
        "grid_import_kw": ("grid_import_kw",),
        "grid_export_kw": ("grid_export_kw",),
        "battery_charge_kw": ("battery_charge_kw",),
        "battery_discharge_kw": ("battery_discharge_kw",),
        "battery_soc": ("battery_soc", "soc_pct", "soc"),
    }

    series: dict[str, list[float]] = {k: [] for k in field_aliases}
    sample_rows: list[dict[str, Any]] = []

    for idx, step in enumerate(dispatch):
        if not isinstance(step, Mapping):
            continue
        parsed_step: dict[str, Any] = {
            "step": idx,
            "hour": step.get("hour", idx),
        }
        for canonical, aliases in field_aliases.items():
            val = _extract_kpi(step, aliases)
            if val is not None:
                series[canonical].append(val)
            parsed_step[canonical] = round(val, 4) if val is not None else None
        if len(sample_rows) < _MAX_DISPATCH_SAMPLE_ROWS:
            sample_rows.append(parsed_step)

    if not sample_rows:
        return None, []

    stats: dict[str, Any] = {
        "steps_count": len(dispatch),
        "sample_rows_included": len(sample_rows),
    }
    for canonical, vals in series.items():
        if not vals:
            continue
        total = math.fsum(vals)
        mean = total / float(len(vals))
        stats[canonical] = {
            "count": len(vals),
            "min": round(min(vals), 4),
            "mean": round(mean, 4),
            "max": round(max(vals), 4),
            "sum": round(total, 4),
        }
    return stats, sample_rows


def _build_environment_takeaways(
    env_name: str,
    kpi_rows: Sequence[ReportKpiDeltaRow],
    assets_count: int,
    pv_kwp: float,
    bess_kwh: float,
    role_preset: Literal["business", "research"],
    candidate_alg: str | None,
    baseline_alg: str | None,
) -> list[str]:
    by_metric = {r.metric: r for r in kpi_rows}
    takeaways: list[str] = []

    cost_row = by_metric.get("total_cost_eur")
    if cost_row is not None and cost_row.candidate is not None:
        if cost_row.baseline is not None and cost_row.delta is not None:
            savings = -cost_row.delta
            pct_text = (
                f" ({_fmt_signed(-cost_row.delta_pct, 1, '%')})"
                if cost_row.delta_pct is not None
                else ""
            )
            if savings >= 0:
                takeaways.append(
                    f"Optimized dispatch saved {_fmt_num(savings, 2, 'EUR')}{pct_text} "
                    f"compared to baseline ({_fmt_num(cost_row.baseline, 2, 'EUR')} -> "
                    f"{_fmt_num(cost_row.candidate, 2, 'EUR')})."
                )
            else:
                takeaways.append(
                    f"Candidate energy cost was {_fmt_num(cost_row.candidate, 2, 'EUR')} "
                    f"vs baseline {_fmt_num(cost_row.baseline, 2, 'EUR')} "
                    f"(delta {_fmt_signed(cost_row.delta, 2, ' EUR')})."
                )
        else:
            takeaways.append(
                f"Latest completed simulation recorded total energy cost of "
                f"{_fmt_num(cost_row.candidate, 2, 'EUR')} (no separate baseline run for delta)."
            )
    else:
        takeaways.append(
            f"{env_name} has no completed simulation KPIs yet; run a simulation to unlock baseline-delta economics."
        )

    peak_row = by_metric.get("peak_import_kw")
    if peak_row is not None and peak_row.candidate is not None:
        if peak_row.baseline is not None and peak_row.delta is not None:
            reduction = -peak_row.delta
            takeaways.append(
                f"Peak grid import changed by {_fmt_signed(peak_row.delta, 2, ' kW')} "
                f"(peak shaving: {_fmt_num(reduction, 2, 'kW')}, candidate peak {_fmt_num(peak_row.candidate, 2, 'kW')})."
            )
        else:
            takeaways.append(
                f"Peak grid import measured at {_fmt_num(peak_row.candidate, 2, 'kW')}."
            )

    co2_row = by_metric.get("co2_emissions_kg")
    if co2_row is not None and co2_row.candidate is not None:
        if co2_row.baseline is not None and co2_row.delta is not None:
            takeaways.append(
                f"Carbon footprint shifted by {_fmt_signed(co2_row.delta, 2, ' kg CO2')} "
                f"(candidate total: {_fmt_num(co2_row.candidate, 2, 'kg CO2')})."
            )
        else:
            takeaways.append(
                f"Carbon emissions measured at {_fmt_num(co2_row.candidate, 2, 'kg CO2')}."
            )

    takeaways.append(
        f"Installed fleet comprises {assets_count} asset(s) totaling "
        f"{_fmt_num(pv_kwp, 1, 'kWp')} solar PV and {_fmt_num(bess_kwh, 1, 'kWh')} BESS storage."
    )

    if role_preset == "research":
        alg_line = (
            f"Candidate controller: {candidate_alg or 'none'}; "
            f"reference baseline controller: {baseline_alg or 'none'}."
        )
        takeaways.append(alg_line)

    return takeaways


def render_report_html(payload: ReportJsonPayload) -> str:
    """Render a self-contained, XSS-safe, print-ready HTML5 report document."""
    is_research = payload.role_preset == "research"
    preset_badge = (
        "Research Reproducibility Report"
        if is_research
        else "Business Executive Summary"
    )
    scope_badge = (
        "Workspace Portfolio Benchmark"
        if payload.report_scope == "portfolio"
        else "Environment Study"
    )

    # Top headline KPI cards (up to 4 most meaningful metrics)
    headline_cards_html: list[str] = []
    for row in payload.kpi_comparison[:4]:
        val_text = _fmt_num(row.candidate, 2, row.unit)
        delta_text = ""
        if row.delta is not None:
            pct_str = (
                f" ({_fmt_signed(row.delta_pct, 1, '%')})"
                if row.delta_pct is not None
                else ""
            )
            delta_text = (
                f'<div class="kpi-delta">vs baseline: '
                f"{_esc(_fmt_signed(row.delta, 2, f' {row.unit}'))}{_esc(pct_str)}</div>"
            )
        headline_cards_html.append(
            '<div class="kpi-card">'
            f'<div class="kpi-label">{_esc(row.label)}</div>'
            f'<div class="kpi-value">{_esc(val_text)}</div>'
            f"{delta_text}"
            "</div>"
        )

    takeaways_html = "".join(
        f"<li>{_esc(item)}</li>" for item in payload.executive_summary
    )

    kpi_rows_html = "".join(
        "<tr>"
        f'<td><strong>{_esc(row.label)}</strong><div class="mono muted">{_esc(row.metric)}</div></td>'
        f'<td class="num">{_esc(row.unit)}</td>'
        f'<td class="num">{_esc(_fmt_num(row.baseline, 2))}</td>'
        f'<td class="num">{_esc(_fmt_num(row.candidate, 2))}</td>'
        f'<td class="num">{_esc(_fmt_signed(row.delta, 2))}</td>'
        f'<td class="num">{_esc(_fmt_signed(row.delta_pct, 2, "%"))}</td>'
        "</tr>"
        for row in payload.kpi_comparison
    )
    if not kpi_rows_html:
        kpi_rows_html = '<tr><td colspan="6" class="muted">No completed simulation KPIs available yet.</td></tr>'

    # Role-specific: Research Reproducibility & Provenance card
    repro_section_html = ""
    if is_research:
        prov_rows = "".join(
            f'<tr><td class="mono">{_esc(key)}</td><td>{_esc(val)}</td></tr>'
            for key, val in payload.provenance.items()
        )
        dispatch_html = ""
        if payload.dispatch_summary:
            stat_rows: list[str] = []
            for key, stat in payload.dispatch_summary.items():
                if isinstance(stat, dict):
                    stat_rows.append(
                        "<tr>"
                        f'<td class="mono">{_esc(key)}</td>'
                        f'<td class="num">{_esc(stat.get("count"))}</td>'
                        f'<td class="num">{_esc(_fmt_num(_finite_float(stat.get("min")), 3))}</td>'
                        f'<td class="num">{_esc(_fmt_num(_finite_float(stat.get("mean")), 3))}</td>'
                        f'<td class="num">{_esc(_fmt_num(_finite_float(stat.get("max")), 3))}</td>'
                        f'<td class="num">{_esc(_fmt_num(_finite_float(stat.get("sum")), 2))}</td>'
                        "</tr>"
                    )
            if stat_rows:
                dispatch_html = (
                    '<section class="section">'
                    "<h2>Per-Step Dispatch Summary Statistics</h2>"
                    f'<p class="muted">Total steps recorded: {_esc(payload.dispatch_summary.get("steps_count", 0))} '
                    f"(sample rows exported in XLSX: {_esc(payload.dispatch_summary.get('sample_rows_included', 0))}).</p>"
                    "<table><thead><tr>"
                    '<th>Channel</th><th class="num">Steps</th><th class="num">Min</th>'
                    '<th class="num">Mean</th><th class="num">Max</th><th class="num">Sum</th>'
                    "</tr></thead><tbody>"
                    f"{''.join(stat_rows)}"
                    "</tbody></table></section>"
                )

        repro_section_html = (
            '<section class="section">'
            "<h2>Reproducibility &amp; Provenance Card</h2>"
            "<table><thead><tr><th>Field</th><th>Value</th></tr></thead><tbody>"
            f"{prov_rows or '<tr><td colspan="2" class="muted">No provenance metadata available.</td></tr>'}"
            "</tbody></table></section>"
            f"{dispatch_html}"
        )

    # Scope-specific: Portfolio Environments Benchmark table
    portfolio_section_html = ""
    if payload.portfolio_environments:
        env_rows_html = "".join(
            "<tr>"
            f'<td class="num">{_esc(env.rank if env.rank is not None else "—")}</td>'
            f'<td><strong>{_esc(env.environment_name)}</strong><div class="muted">{_esc(env.country)} · {_esc(env.environment_type)}</div></td>'
            f'<td class="num">{_esc(env.building_count)} / {_esc(env.asset_count)}</td>'
            f'<td class="num">{_esc(_fmt_num(env.installed_pv_kwp, 1))} / {_esc(_fmt_num(env.installed_bess_kwh, 1))}</td>'
            f"<td>{_esc(env.latest_algorithm or '—')}</td>"
            f'<td class="num">{_esc(_fmt_num(env.total_cost_eur, 2))}</td>'
            f'<td class="num">{_esc(_fmt_num(env.cost_savings_eur, 2))}</td>'
            f'<td class="num">{_esc(_fmt_num(env.self_sufficiency_pct, 1, "%"))}</td>'
            f'<td class="num">{_esc(_fmt_num(env.co2_kg, 1))}</td>'
            f'<td class="num">{_esc(_fmt_num(env.scorecard_composite_score, 4))}</td>'
            "</tr>"
            for env in payload.portfolio_environments
        )
        portfolio_section_html = (
            '<section class="section">'
            "<h2>Cross-Environment Portfolio Benchmark</h2>"
            "<table><thead><tr>"
            '<th class="num">Rank</th><th>Environment</th>'
            '<th class="num">Bldgs / Assets</th>'
            '<th class="num">PV kWp / BESS kWh</th>'
            "<th>Algorithm</th>"
            '<th class="num">Cost (EUR)</th>'
            '<th class="num">Savings (EUR)</th>'
            '<th class="num">Self-Suff.</th>'
            '<th class="num">CO2 (kg)</th>'
            '<th class="num">TOPSIS</th>'
            "</tr></thead><tbody>"
            f"{env_rows_html}"
            "</tbody></table></section>"
        )

    # Environment scope: Asset Fleet table
    assets_section_html = ""
    if payload.assets_fleet:
        asset_rows_html = "".join(
            "<tr>"
            f'<td class="mono">{_esc(a.asset_id)}</td>'
            f"<td>{_esc(a.name)}</td>"
            f"<td>{_esc(a.asset_type)}</td>"
            f'<td class="num">{_esc(_fmt_num(a.capacity_kw, 2))}</td>'
            f'<td class="num">{_esc(_fmt_num(a.storage_kwh, 2))}</td>'
            f'<td class="num">{_esc(_fmt_num(a.efficiency, 2))}</td>'
            "</tr>"
            for a in payload.assets_fleet
        )
        assets_section_html = (
            '<section class="section">'
            "<h2>Asset Fleet Overview</h2>"
            "<table><thead><tr>"
            "<th>ID</th><th>Asset Name</th><th>Type</th>"
            '<th class="num">Capacity (kW)</th>'
            '<th class="num">Storage (kWh)</th>'
            '<th class="num">Efficiency</th>'
            "</tr></thead><tbody>"
            f"{asset_rows_html}"
            "</tbody></table></section>"
        )

    meta_items_html = "".join(
        f'<div><span class="meta-k">{_esc(k)}:</span> <span class="meta-v">{_esc(v)}</span></div>'
        for k, v in payload.metadata.items()
        if v is not None and not isinstance(v, (dict, list))
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{_esc(payload.title)} — DigiRES EMS</title>
  <style>
    :root {{
      --brand: {DIGIRES_ACCENT_HEX};
      --brand-dark: {DIGIRES_ACCENT_DARK_HEX};
      --brand-light: {DIGIRES_ACCENT_LIGHT_HEX};
      --ink: #111827;
      --muted: #4b5563;
      --border: #e5e7eb;
      --surface: #ffffff;
      --subtle: #f9fafb;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 28px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      color: var(--ink);
      background: var(--surface);
      line-height: 1.5;
      font-size: 13px;
    }}
    .page {{ max-width: 980px; margin: 0 auto; }}
    .header {{
      border-bottom: 3px solid var(--brand);
      padding-bottom: 16px;
      margin-bottom: 20px;
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 16px;
    }}
    .eyebrow {{
      display: inline-block;
      background: var(--brand-light);
      color: var(--brand-dark);
      font-weight: 600;
      font-size: 11px;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      padding: 3px 8px;
      border-radius: 4px;
      margin-bottom: 6px;
    }}
    h1 {{ margin: 0 0 4px 0; font-size: 22px; color: var(--ink); }}
    h2 {{
      margin: 0 0 10px 0;
      font-size: 15px;
      color: var(--brand-dark);
      border-left: 3px solid var(--brand);
      padding-left: 8px;
    }}
    .subtitle {{ color: var(--muted); margin: 0; }}
    .meta-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 6px 16px;
      background: var(--subtle);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
      margin-bottom: 20px;
      font-size: 12px;
    }}
    .meta-k {{ color: var(--muted); font-weight: 600; }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 12px;
      margin-bottom: 22px;
    }}
    .kpi-card {{
      border: 1px solid var(--border);
      border-top: 3px solid var(--brand);
      border-radius: 8px;
      padding: 12px 14px;
      background: var(--surface);
    }}
    .kpi-label {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.03em; }}
    .kpi-value {{ font-size: 19px; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }}
    .kpi-delta {{ font-size: 11px; color: var(--brand-dark); margin-top: 4px; }}
    .section {{ margin-bottom: 22px; break-inside: avoid; }}
    ul.takeaways {{ margin: 0; padding-left: 18px; }}
    ul.takeaways li {{ margin-bottom: 6px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
    th, td {{ border-bottom: 1px solid var(--border); padding: 7px 8px; text-align: left; vertical-align: top; }}
    th {{ background: var(--subtle); font-weight: 600; color: var(--ink); }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; }}
    .muted {{ color: var(--muted); }}
    .footer {{
      margin-top: 28px;
      padding-top: 10px;
      border-top: 1px solid var(--border);
      font-size: 11px;
      color: var(--muted);
      display: flex;
      justify-content: space-between;
    }}
    @media print {{
      body {{ padding: 0; font-size: 11px; }}
      .page {{ max-width: none; }}
      .section {{ break-inside: avoid; }}
      .kpi-card {{ break-inside: avoid; }}
      @page {{ margin: 14mm; }}
    }}
  </style>
</head>
<body>
  <div class="page">
    <header class="header">
      <div>
        <div class="eyebrow">{_esc(preset_badge)} · {_esc(scope_badge)}</div>
        <h1>{_esc(payload.title)}</h1>
        <p class="subtitle">{_esc(payload.subtitle)}</p>
      </div>
      <div class="muted" style="text-align:right; font-size:11px;">
        <div><strong>DigiRES EMS</strong></div>
        <div>Report ID: <span class="mono">{_esc(payload.report_id)}</span></div>
        <div>Generated: {_esc(payload.generated_at)}</div>
      </div>
    </header>

    <div class="meta-grid">{meta_items_html}</div>

    {f'<div class="kpi-grid">{"".join(headline_cards_html)}</div>' if headline_cards_html else ""}

    <section class="section">
      <h2>{"Key Research Findings & Takeaways" if is_research else "Executive Summary"}</h2>
      <ul class="takeaways">{takeaways_html}</ul>
    </section>

    <section class="section">
      <h2>{"Full KPI Comparison Matrix (Baseline vs Candidate)" if is_research else "Baseline-Delta Financial & Energy KPIs"}</h2>
      <table>
        <thead>
          <tr>
            <th>KPI</th>
            <th class="num">Unit</th>
            <th class="num">Baseline</th>
            <th class="num">Candidate</th>
            <th class="num">Delta</th>
            <th class="num">Delta %</th>
          </tr>
        </thead>
        <tbody>{kpi_rows_html}</tbody>
      </table>
    </section>

    {portfolio_section_html}
    {assets_section_html}
    {repro_section_html}

    <footer class="footer">
      <span>Generated by ezcross-ems · DigiRES Energy Management System</span>
      <span>Role Preset: {_esc(payload.role_preset)} · Scope: {_esc(payload.report_scope)}</span>
    </footer>
  </div>
</body>
</html>
"""


def _style_header_row(ws: _WorksheetProtocol) -> None:
    styles_mod = importlib.import_module("openpyxl.styles")
    header_fill = styles_mod.PatternFill(
        start_color="0B6E3B", end_color="0B6E3B", fill_type="solid"
    )
    header_font = styles_mod.Font(bold=True, color="FFFFFF")
    for row in ws.iter_rows(min_row=1, max_row=1):
        for cell in row:
            cell.fill = header_fill
            cell.font = header_font


def _set_column_widths(ws: _WorksheetProtocol, widths: Mapping[str, float]) -> None:
    for col_letter, width in widths.items():
        ws.column_dimensions[col_letter].width = width


def render_report_xlsx(payload: ReportJsonPayload) -> bytes:
    """Render a multi-sheet native Excel workbook (.xlsx) via ``openpyxl``."""
    openpyxl_mod = importlib.import_module("openpyxl")
    wb = cast(_WorkbookProtocol, openpyxl_mod.Workbook())

    # Sheet 1: Summary
    ws_summary = wb.active
    if ws_summary is None:
        ws_summary = wb.create_sheet("Summary")
    else:
        ws_summary.title = "Summary"

    ws_summary.append(["Field", "Value"])
    _style_header_row(ws_summary)
    ws_summary.append(["Report ID", _safe_excel_cell(payload.report_id)])
    ws_summary.append(["Title", _safe_excel_cell(payload.title)])
    ws_summary.append(["Subtitle", _safe_excel_cell(payload.subtitle)])
    ws_summary.append(["Report Scope", _safe_excel_cell(payload.report_scope)])
    ws_summary.append(["Role Preset", _safe_excel_cell(payload.role_preset)])
    ws_summary.append(["Generated At (UTC)", _safe_excel_cell(payload.generated_at)])

    for key, val in payload.metadata.items():
        if not isinstance(val, (dict, list)):
            ws_summary.append([_safe_excel_cell(key), _safe_excel_cell(val)])

    ws_summary.append(["", ""])
    ws_summary.append(["Executive Summary / Key Takeaways", ""])
    for idx, line in enumerate(payload.executive_summary, start=1):
        ws_summary.append([f"Takeaway {idx}", _safe_excel_cell(line)])

    if payload.role_preset == "research" and payload.provenance:
        ws_summary.append(["", ""])
        ws_summary.append(["Reproducibility & Provenance", ""])
        for key, val in payload.provenance.items():
            ws_summary.append([_safe_excel_cell(key), _safe_excel_cell(val)])

    _set_column_widths(ws_summary, {"A": 32.0, "B": 68.0})

    # Sheet 2: KPI_Comparison
    ws_kpi = wb.create_sheet("KPI_Comparison")
    ws_kpi.append(
        [
            "Metric",
            "Label",
            "Unit",
            "Baseline",
            "Candidate",
            "Delta",
            "Delta %",
            "Direction",
        ]
    )
    _style_header_row(ws_kpi)
    for row in payload.kpi_comparison:
        ws_kpi.append(
            [
                _safe_excel_cell(row.metric),
                _safe_excel_cell(row.label),
                _safe_excel_cell(row.unit),
                _safe_excel_cell(row.baseline),
                _safe_excel_cell(row.candidate),
                _safe_excel_cell(row.delta),
                _safe_excel_cell(row.delta_pct),
                _safe_excel_cell(row.direction),
            ]
        )
    _set_column_widths(
        ws_kpi,
        {
            "A": 24.0,
            "B": 28.0,
            "C": 12.0,
            "D": 14.0,
            "E": 14.0,
            "F": 14.0,
            "G": 12.0,
            "H": 12.0,
        },
    )

    # Sheet 3a: Assets_Fleet (environment scope or whenever assets are present)
    if payload.report_scope == "environment" or payload.assets_fleet:
        ws_assets = wb.create_sheet("Assets_Fleet")
        ws_assets.append(
            [
                "Asset ID",
                "Name",
                "Asset Type",
                "Capacity (kW)",
                "Storage (kWh)",
                "Efficiency",
            ]
        )
        _style_header_row(ws_assets)
        for asset in payload.assets_fleet:
            ws_assets.append(
                [
                    _safe_excel_cell(asset.asset_id),
                    _safe_excel_cell(asset.name),
                    _safe_excel_cell(asset.asset_type),
                    _safe_excel_cell(asset.capacity_kw),
                    _safe_excel_cell(asset.storage_kwh),
                    _safe_excel_cell(asset.efficiency),
                ]
            )
        _set_column_widths(
            ws_assets,
            {"A": 12.0, "B": 28.0, "C": 18.0, "D": 16.0, "E": 16.0, "F": 14.0},
        )

    # Sheet 3b: Portfolio_Benchmark (portfolio scope)
    if payload.report_scope == "portfolio" or payload.portfolio_environments:
        ws_port = wb.create_sheet("Portfolio_Benchmark")
        ws_port.append(
            [
                "Rank",
                "Environment ID",
                "Environment Name",
                "Country",
                "Type",
                "Buildings",
                "Assets",
                "Installed PV (kWp)",
                "Installed BESS (kWh)",
                "Simulations",
                "Experiments",
                "Latest Algorithm",
                "Total Cost (EUR)",
                "Baseline Cost (EUR)",
                "Cost Savings (EUR)",
                "Cost Savings (%)",
                "Peak Import (kW)",
                "Self-Sufficiency (%)",
                "CO2 (kg)",
                "TOPSIS Composite Score",
            ]
        )
        _style_header_row(ws_port)
        for env in payload.portfolio_environments:
            ws_port.append(
                [
                    _safe_excel_cell(env.rank),
                    _safe_excel_cell(env.environment_id),
                    _safe_excel_cell(env.environment_name),
                    _safe_excel_cell(env.country),
                    _safe_excel_cell(env.environment_type),
                    _safe_excel_cell(env.building_count),
                    _safe_excel_cell(env.asset_count),
                    _safe_excel_cell(env.installed_pv_kwp),
                    _safe_excel_cell(env.installed_bess_kwh),
                    _safe_excel_cell(env.simulation_count),
                    _safe_excel_cell(env.experiment_count),
                    _safe_excel_cell(env.latest_algorithm),
                    _safe_excel_cell(env.total_cost_eur),
                    _safe_excel_cell(env.baseline_cost_eur),
                    _safe_excel_cell(env.cost_savings_eur),
                    _safe_excel_cell(env.cost_savings_pct),
                    _safe_excel_cell(env.peak_import_kw),
                    _safe_excel_cell(env.self_sufficiency_pct),
                    _safe_excel_cell(env.co2_kg),
                    _safe_excel_cell(env.scorecard_composite_score),
                ]
            )
        _set_column_widths(
            ws_port,
            {
                "A": 8.0,
                "B": 15.0,
                "C": 28.0,
                "D": 10.0,
                "E": 12.0,
                "F": 12.0,
                "G": 10.0,
                "H": 18.0,
                "I": 20.0,
                "J": 12.0,
                "K": 12.0,
                "L": 18.0,
                "M": 16.0,
                "N": 18.0,
                "O": 18.0,
                "P": 16.0,
                "Q": 16.0,
                "R": 18.0,
                "S": 14.0,
                "T": 22.0,
            },
        )

    # Sheet 4: Dispatch_Sample (when hourly dispatch rows are present)
    if payload.dispatch_sample:
        ws_disp = wb.create_sheet("Dispatch_Sample")
        ws_disp.append(
            [
                "Step",
                "Hour",
                "Demand (kW)",
                "PV (kW)",
                "Grid Import (kW)",
                "Grid Export (kW)",
                "Battery Charge (kW)",
                "Battery Discharge (kW)",
                "Battery SoC",
            ]
        )
        _style_header_row(ws_disp)
        for step in payload.dispatch_sample:
            ws_disp.append(
                [
                    _safe_excel_cell(step.get("step")),
                    _safe_excel_cell(step.get("hour")),
                    _safe_excel_cell(step.get("demand_kw")),
                    _safe_excel_cell(step.get("pv_kw")),
                    _safe_excel_cell(step.get("grid_import_kw")),
                    _safe_excel_cell(step.get("grid_export_kw")),
                    _safe_excel_cell(step.get("battery_charge_kw")),
                    _safe_excel_cell(step.get("battery_discharge_kw")),
                    _safe_excel_cell(step.get("battery_soc")),
                ]
            )
        _set_column_widths(
            ws_disp,
            {
                "A": 10.0,
                "B": 12.0,
                "C": 14.0,
                "D": 14.0,
                "E": 16.0,
                "F": 16.0,
                "G": 18.0,
                "H": 20.0,
                "I": 14.0,
            },
        )

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


async def _load_authorized_environment(
    db: AsyncSession, environment_id: int, user: User
) -> Environment:
    """Return Environment if owned by *user* or in a workspace *user* belongs to, else 404."""
    result = await db.execute(
        select(Environment).where(Environment.id == environment_id)
    )
    env = result.scalar_one_or_none()
    if env is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Environment not found",
        )
    if env.user_id == user.id:
        return env
    if env.workspace_id is not None:
        member = await workspace_repository.get_member(db, env.workspace_id, user.id)
        if member is not None:
            return env
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Environment not found",
    )


def _sim_sort_key(ctx: _EnvSimContext) -> tuple[float, float, int]:
    sim = ctx.simulation
    c_ts = sim.completed_at.timestamp() if sim.completed_at else -1.0
    cr_ts = sim.created_at.timestamp() if sim.created_at else -1.0
    return (c_ts, cr_ts, sim.id)


def _alg_label(ctx: _EnvSimContext) -> str:
    return str(ctx.simulation.algorithm_used or ctx.strategy.algorithm.value)


def _build_scorecard_snapshot_from_kpis(
    kpis: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(kpis, Mapping):
        return {}
    elec: dict[str, Any] = {}
    cost = _extract_kpi(kpis, ("total_cost_eur", "energy_cost_eur"))
    if cost is not None:
        elec["energy_cost_eur"] = cost
    peak = _extract_kpi(kpis, ("peak_import_kw", "peak_demand_kw"))
    if peak is not None and peak >= 0.0:
        elec["peak_demand_kw"] = peak
    imp = _extract_kpi(kpis, ("grid_import_kwh",))
    if imp is not None and imp >= 0.0:
        elec["grid_import_kwh"] = imp
    exp = _extract_kpi(kpis, ("grid_export_kwh",))
    if exp is not None and exp >= 0.0:
        elec["grid_export_kwh"] = exp
    sc = _extract_kpi(kpis, ("self_consumption_pct",))
    if sc is not None:
        elec["self_consumption_pct"] = max(0.0, min(100.0, sc))
    ss = _extract_kpi(kpis, ("self_sufficiency_pct",))
    if ss is not None:
        elec["self_sufficiency_pct"] = max(0.0, min(100.0, ss))

    snapshot: dict[str, Any] = {}
    if elec:
        snapshot["electricity_markets"] = elec
    co2 = _extract_kpi(kpis, ("co2_emissions_kg", "co2_kg"))
    if co2 is not None and co2 >= 0.0:
        snapshot["carbon_24_7_cfe"] = {"total_tco2e": co2 / 1000.0}
    return snapshot


async def _build_environment_report_payload(
    db: AsyncSession,
    *,
    user: User,
    request: ReportGenerateRequest,
) -> tuple[ReportJsonPayload, str]:
    assert request.environment_id is not None
    env = await _load_authorized_environment(db, request.environment_id, user)

    bldg_count_res = await db.execute(
        select(func.count(Building.id)).where(Building.environment_id == env.id)
    )
    building_count = int(bldg_count_res.scalar_one())

    exp_count_res = await db.execute(
        select(func.count(Experiment.id)).where(Experiment.environment_id == env.id)
    )
    experiment_count = int(exp_count_res.scalar_one())

    asset_res = await db.execute(
        select(Asset).where(Asset.environment_id == env.id).order_by(Asset.id)
    )
    assets = list(asset_res.scalars().all())
    asset_rows = [
        ReportAssetRow(
            asset_id=a.id,
            name=a.name,
            asset_type=a.asset_type.value,
            capacity_kw=round(float(a.capacity_kw), 2),
            storage_kwh=(
                round(float(a.storage_kwh), 2) if a.storage_kwh is not None else None
            ),
            efficiency=(
                round(float(a.efficiency), 4) if a.efficiency is not None else None
            ),
        )
        for a in assets
    ]
    pv_kwp = round(
        math.fsum(
            float(a.capacity_kw)
            for a in assets
            if a.asset_type == AssetType.SOLAR_PV and a.capacity_kw > 0.0
        ),
        2,
    )
    bess_kwh = round(
        math.fsum(
            float(a.storage_kwh)
            for a in assets
            if a.asset_type == AssetType.BATTERY
            and a.storage_kwh is not None
            and a.storage_kwh > 0.0
        ),
        2,
    )

    sim_res = await db.execute(
        select(Simulation, Strategy, Scenario)
        .join(Strategy, Simulation.strategy_id == Strategy.id)
        .join(Scenario, Strategy.scenario_id == Scenario.id)
        .where(Scenario.environment_id == env.id)
        .order_by(Simulation.id)
    )
    all_sims = [
        _EnvSimContext(simulation=s, strategy=st, scenario=sc)
        for s, st, sc in sim_res.all()
    ]
    sim_by_id = {ctx.simulation.id: ctx for ctx in all_sims}
    completed_sims = [
        ctx
        for ctx in all_sims
        if ctx.simulation.status == SimulationStatus.COMPLETED
        and isinstance(ctx.simulation.kpis, dict)
    ]

    candidate_ctx: _EnvSimContext | None = None
    if request.candidate_simulation_id is not None:
        candidate_ctx = sim_by_id.get(request.candidate_simulation_id)
        if candidate_ctx is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Candidate simulation not found in this environment",
            )
    elif completed_sims:
        candidate_ctx = sorted(completed_sims, key=_sim_sort_key, reverse=True)[0]

    baseline_ctx: _EnvSimContext | None = None
    if request.baseline_simulation_id is not None:
        baseline_ctx = sim_by_id.get(request.baseline_simulation_id)
        if baseline_ctx is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Baseline simulation not found in this environment",
            )
    elif candidate_ctx is not None:
        others = [
            ctx
            for ctx in completed_sims
            if ctx.simulation.id != candidate_ctx.simulation.id
        ]
        if others:
            others_oldest = sorted(others, key=_sim_sort_key)
            rb_others = [
                ctx
                for ctx in others_oldest
                if _alg_label(ctx).strip().upper() == AlgorithmType.RULE_BASED.value
            ]
            baseline_ctx = rb_others[0] if rb_others else others_oldest[0]

    baseline_kpis = baseline_ctx.simulation.kpis if baseline_ctx else None
    candidate_kpis = candidate_ctx.simulation.kpis if candidate_ctx else None

    kpi_rows = build_kpi_delta_rows(baseline_kpis, candidate_kpis)

    dispatch_summary, dispatch_sample = compute_dispatch_summary(
        candidate_ctx.simulation.dispatch if candidate_ctx else None
    )

    scorecard_dict: dict[str, Any] | None = None
    if candidate_ctx is not None:
        cand_snap = _build_scorecard_snapshot_from_kpis(candidate_kpis)
        base_snap = _build_scorecard_snapshot_from_kpis(baseline_kpis)
        if cand_snap:
            scorecard_dict = evaluate_scenario_scorecard(
                {
                    "scenario_id": f"sim-{candidate_ctx.simulation.id}",
                    "baseline": base_snap,
                    "scenario": cand_snap,
                }
            )

    candidate_alg = _alg_label(candidate_ctx) if candidate_ctx else None
    baseline_alg = _alg_label(baseline_ctx) if baseline_ctx else None

    takeaways = _build_environment_takeaways(
        env_name=env.name,
        kpi_rows=kpi_rows,
        assets_count=len(asset_rows),
        pv_kwp=pv_kwp,
        bess_kwh=bess_kwh,
        role_preset=request.role_preset,
        candidate_alg=candidate_alg,
        baseline_alg=baseline_alg,
    )

    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report_id = f"rep-{uuid.uuid4().hex[:10]}"

    provenance: dict[str, Any] = {
        "environment_id": env.id,
        "environment_name": env.name,
        "country": env.country.value,
        "environment_type": env.environment_type.value,
        "total_simulations_in_env": len(all_sims),
        "completed_simulations_in_env": len(completed_sims),
        "experiment_count": experiment_count,
        "candidate_simulation_id": (
            candidate_ctx.simulation.id if candidate_ctx else None
        ),
        "candidate_algorithm": candidate_alg,
        "candidate_strategy": candidate_ctx.strategy.name if candidate_ctx else None,
        "candidate_scenario": candidate_ctx.scenario.name if candidate_ctx else None,
        "candidate_horizon_hours": (
            candidate_ctx.simulation.horizon_hours if candidate_ctx else None
        ),
        "candidate_pv_factor": (
            candidate_ctx.simulation.pv_factor if candidate_ctx else None
        ),
        "candidate_bess_factor": (
            candidate_ctx.simulation.bess_factor if candidate_ctx else None
        ),
        "candidate_solve_time_s": (
            candidate_ctx.simulation.solve_time_s if candidate_ctx else None
        ),
        "candidate_parameters": (
            str(candidate_ctx.strategy.parameters)
            if candidate_ctx and candidate_ctx.strategy.parameters
            else "{}"
        ),
        "baseline_simulation_id": baseline_ctx.simulation.id if baseline_ctx else None,
        "baseline_algorithm": baseline_alg,
        "baseline_strategy": baseline_ctx.strategy.name if baseline_ctx else None,
        "generated_by_user_id": user.id,
        "generated_at_utc": now_iso,
    }

    payload = ReportJsonPayload(
        report_id=report_id,
        generated_at=now_iso,
        report_scope="environment",
        role_preset=request.role_preset,
        title=f"{env.name} — Energy Study Report",
        subtitle=(
            f"{env.country.value} · {env.environment_type.value} · "
            f"{building_count} building(s), {len(asset_rows)} asset(s)"
        ),
        executive_summary=takeaways,
        metadata={
            "Environment": env.name,
            "Country": env.country.value,
            "Type": env.environment_type.value,
            "Buildings": building_count,
            "Assets": len(asset_rows),
            "Installed PV (kWp)": pv_kwp,
            "Installed BESS (kWh)": bess_kwh,
            "Candidate Run": (
                f"#{candidate_ctx.simulation.id} ({candidate_alg})"
                if candidate_ctx
                else "None"
            ),
            "Baseline Run": (
                f"#{baseline_ctx.simulation.id} ({baseline_alg})"
                if baseline_ctx
                else "None"
            ),
        },
        kpi_comparison=kpi_rows,
        assets_fleet=asset_rows,
        portfolio_environments=[],
        dispatch_summary=dispatch_summary,
        dispatch_sample=dispatch_sample,
        provenance=provenance,
        scorecard=scorecard_dict,
    )

    stem = (
        f"digires-study-{_slugify_filename(env.name)}-env{env.id}-{request.role_preset}"
    )
    return payload, stem


async def _build_portfolio_report_payload(
    db: AsyncSession,
    *,
    user: User,
    request: ReportGenerateRequest,
) -> tuple[ReportJsonPayload, str]:
    summary = await get_portfolio_summary(
        db, user=user, workspace_id=request.workspace_id
    )

    kpi_rows: list[ReportKpiDeltaRow] = [
        ReportKpiDeltaRow(
            metric="fleet_total_cost_eur",
            label="Fleet Total Energy Cost",
            unit="EUR",
            baseline=(
                round(
                    math.fsum(
                        [
                            summary.fleet_total_cost_eur,
                            summary.fleet_cost_savings_eur,
                        ]
                    ),
                    2,
                )
                if summary.fleet_total_cost_eur is not None
                and summary.fleet_cost_savings_eur is not None
                else None
            ),
            candidate=summary.fleet_total_cost_eur,
            delta=(
                round(-summary.fleet_cost_savings_eur, 2)
                if summary.fleet_cost_savings_eur is not None
                else None
            ),
            delta_pct=None,
            direction="cost",
        ),
        ReportKpiDeltaRow(
            metric="fleet_cost_savings_eur",
            label="Fleet Cost Savings vs Baseline",
            unit="EUR",
            baseline=0.0 if summary.fleet_cost_savings_eur is not None else None,
            candidate=summary.fleet_cost_savings_eur,
            delta=summary.fleet_cost_savings_eur,
            delta_pct=None,
            direction="benefit",
        ),
        ReportKpiDeltaRow(
            metric="avg_self_sufficiency_pct",
            label="Average Self-Sufficiency",
            unit="%",
            baseline=None,
            candidate=summary.avg_self_sufficiency_pct,
            delta=None,
            delta_pct=None,
            direction="benefit",
        ),
        ReportKpiDeltaRow(
            metric="fleet_co2_kg",
            label="Fleet CO2 Emissions",
            unit="kg CO2",
            baseline=None,
            candidate=summary.fleet_co2_kg,
            delta=None,
            delta_pct=None,
            direction="cost",
        ),
        ReportKpiDeltaRow(
            metric="total_pv_kwp",
            label="Total Installed PV Capacity",
            unit="kWp",
            baseline=None,
            candidate=summary.total_pv_kwp,
            delta=None,
            delta_pct=None,
            direction="benefit",
        ),
        ReportKpiDeltaRow(
            metric="total_bess_kwh",
            label="Total Installed BESS Storage",
            unit="kWh",
            baseline=None,
            candidate=summary.total_bess_kwh,
            delta=None,
            delta_pct=None,
            direction="benefit",
        ),
    ]

    takeaways: list[str] = [
        (
            f"Portfolio '{summary.workspace_name}' covers {summary.environment_count} "
            f"environment(s), {summary.total_buildings} building(s), and "
            f"{summary.total_assets} asset(s) ({_fmt_num(summary.total_pv_kwp, 1, 'kWp')} PV, "
            f"{_fmt_num(summary.total_bess_kwh, 1, 'kWh')} BESS)."
        )
    ]
    if summary.fleet_total_cost_eur is not None:
        savings_clause = (
            f", saving {_fmt_num(summary.fleet_cost_savings_eur, 2, 'EUR')} vs baselines"
            if summary.fleet_cost_savings_eur is not None
            else ""
        )
        takeaways.append(
            f"Combined fleet energy cost across benchmarked environments is "
            f"{_fmt_num(summary.fleet_total_cost_eur, 2, 'EUR')}{savings_clause}."
        )
    else:
        takeaways.append(
            "No environments in this portfolio have completed simulations yet."
        )

    if summary.scorecard is not None and summary.scorecard.best_environment_name:
        takeaways.append(
            f"Top-ranked environment by TOPSIS MCDA is '{summary.scorecard.best_environment_name}' "
            f"(Pareto frontier size: {len(summary.scorecard.pareto_frontier_ids)}, "
            f"OAT top-rank stability: {summary.scorecard.top_rank_stability_rate * 100.0:.1f}%)."
        )

    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report_id = f"rep-{uuid.uuid4().hex[:10]}"

    provenance: dict[str, Any] = {
        "workspace_id": summary.workspace_id,
        "workspace_name": summary.workspace_name,
        "environment_count": summary.environment_count,
        "benchmarked_count": (
            summary.scorecard.benchmarked_count if summary.scorecard else 0
        ),
        "mcda_method": summary.scorecard.method if summary.scorecard else "none",
        "criteria_weights": (
            str(summary.scorecard.criteria_weights) if summary.scorecard else "{}"
        ),
        "top_rank_stability_rate": (
            summary.scorecard.top_rank_stability_rate if summary.scorecard else None
        ),
        "rank_reversal_detected": (
            summary.scorecard.rank_reversal_detected if summary.scorecard else None
        ),
        "generated_by_user_id": user.id,
        "generated_at_utc": now_iso,
    }

    portfolio_envs: list[PortfolioEnvironmentRow] = summary.environments

    payload = ReportJsonPayload(
        report_id=report_id,
        generated_at=now_iso,
        report_scope="portfolio",
        role_preset=request.role_preset,
        title=f"{summary.workspace_name} — Portfolio Benchmark Report",
        subtitle=(
            f"{summary.environment_count} environment(s) · "
            f"{_fmt_num(summary.total_pv_kwp, 1, 'kWp')} PV · "
            f"{_fmt_num(summary.total_bess_kwh, 1, 'kWh')} BESS"
        ),
        executive_summary=takeaways,
        metadata={
            "Workspace": summary.workspace_name,
            "Environments": summary.environment_count,
            "Buildings": summary.total_buildings,
            "Assets": summary.total_assets,
            "Total PV (kWp)": summary.total_pv_kwp,
            "Total BESS (kWh)": summary.total_bess_kwh,
            "Benchmarked Environments": (
                summary.scorecard.benchmarked_count if summary.scorecard else 0
            ),
        },
        kpi_comparison=kpi_rows,
        assets_fleet=[],
        portfolio_environments=portfolio_envs,
        dispatch_summary=None,
        dispatch_sample=[],
        provenance=provenance,
        scorecard=summary.scorecard.model_dump() if summary.scorecard else None,
    )

    stem = f"digires-portfolio-{_slugify_filename(summary.workspace_name)}-{request.role_preset}"
    return payload, stem


async def generate_report(
    db: AsyncSession,
    *,
    user: User,
    request: ReportGenerateRequest,
) -> GeneratedReportResult:
    """Orchestrate authorization, data aggregation, and format rendering for P10 reports."""
    if request.report_scope == "environment":
        payload, stem = await _build_environment_report_payload(
            db, user=user, request=request
        )
    else:
        payload, stem = await _build_portfolio_report_payload(
            db, user=user, request=request
        )

    if request.format == "html":
        html_doc = render_report_html(payload)
        return GeneratedReportResult(
            payload=payload,
            content=html_doc,
            media_type="text/html; charset=utf-8",
            filename=f"{stem}.html",
        )

    if request.format == "xlsx":
        xlsx_bytes = render_report_xlsx(payload)
        return GeneratedReportResult(
            payload=payload,
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=f"{stem}.xlsx",
        )

    return GeneratedReportResult(
        payload=payload,
        content=payload.model_dump_json(),
        media_type="application/json",
        filename=f"{stem}.json",
    )
