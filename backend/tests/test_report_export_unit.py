"""Pure unit tests for P10 HTML/XLSX report rendering and P14 scorecard synthesis.

Zero database required — runnable with ``pytest --noconftest``.
"""

from __future__ import annotations

import io
from typing import Any

import openpyxl

from app.schemas.portfolio_reports import (
    PortfolioEnvironmentRow,
    ReportAssetRow,
    ReportJsonPayload,
    ReportKpiDeltaRow,
)
from app.services.portfolio_service import _synthesize_portfolio_scorecard
from app.services.report_export_service import (
    DIGIRES_ACCENT_HEX,
    build_kpi_delta_rows,
    compute_dispatch_summary,
    render_report_html,
    render_report_xlsx,
)


def _sample_environment_payload(
    *,
    role_preset: str = "business",
    title: str = "TU/e Campus Microgrid — Energy Study Report",
    asset_name: str = "Rooftop PV Array",
) -> ReportJsonPayload:
    kpi_rows = build_kpi_delta_rows(
        baseline_kpis={
            "total_cost_eur": 1250.0,
            "peak_import_kw": 82.5,
            "grid_import_kwh": 4200.0,
            "grid_export_kwh": 350.0,
            "self_sufficiency_pct": 38.0,
            "co2_emissions_kg": 1680.0,
        },
        candidate_kpis={
            "total_cost_eur": 980.5,
            "peak_import_kw": 61.0,
            "grid_import_kwh": 3150.0,
            "grid_export_kwh": 420.0,
            "self_sufficiency_pct": 54.5,
            "co2_emissions_kg": 1260.0,
            "solve_time_s": 0.42,
        },
    )
    dispatch = [
        {
            "hour": h,
            "demand_kw": 20.0 + h,
            "pv_kw": 12.0 if 8 <= h <= 16 else 0.0,
            "grid_import_kw": 10.0,
            "grid_export_kw": 2.0,
            "battery_charge_kw": 3.0,
            "battery_discharge_kw": 1.5,
            "battery_soc": 55.0 + h * 0.5,
        }
        for h in range(24)
    ]
    dispatch_summary, dispatch_sample = compute_dispatch_summary(dispatch)
    return ReportJsonPayload(
        report_id="rep-unit1234",
        generated_at="2026-12-13T00:00:00Z",
        report_scope="environment",
        role_preset="research" if role_preset == "research" else "business",
        title=title,
        subtitle="NL · LEC · 3 building(s), 2 asset(s)",
        executive_summary=[
            "Optimized dispatch saved 269.50 EUR (+21.6%) compared to baseline.",
            "Peak grid import reduced by 21.50 kW.",
        ],
        metadata={
            "Environment": title,
            "Country": "NL",
            "Installed PV (kWp)": 120.0,
            "Installed BESS (kWh)": 250.0,
        },
        kpi_comparison=kpi_rows,
        assets_fleet=[
            ReportAssetRow(
                asset_id=1,
                name=asset_name,
                asset_type="SOLAR_PV",
                capacity_kw=120.0,
                storage_kwh=None,
                efficiency=0.96,
            ),
            ReportAssetRow(
                asset_id=2,
                name="Container BESS",
                asset_type="BATTERY",
                capacity_kw=100.0,
                storage_kwh=250.0,
                efficiency=0.92,
            ),
        ],
        portfolio_environments=[],
        dispatch_summary=dispatch_summary,
        dispatch_sample=dispatch_sample,
        provenance={
            "candidate_simulation_id": 42,
            "candidate_algorithm": "MILP",
            "baseline_simulation_id": 17,
            "baseline_algorithm": "RULE_BASED",
            "candidate_parameters": "{'horizon_hours': 24}",
        },
        scorecard=None,
    )


def test_html_render_escapes_xss_payloads_strictly() -> None:
    malicious_title = '<script>alert("xss")</script> & "><img src=x onerror=alert(1)>'
    malicious_asset = "<svg/onload=alert('boom')>"
    payload = _sample_environment_payload(
        role_preset="research",
        title=malicious_title,
        asset_name=malicious_asset,
    )
    payload.executive_summary.append("<script>document.cookie</script>")
    payload.provenance["user_note"] = "<iframe src='javascript:alert(1)'></iframe>"

    rendered = render_report_html(payload)

    assert "<script>" not in rendered
    assert "<img src=x" not in rendered
    assert "<svg/onload" not in rendered
    assert "<iframe" not in rendered
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in rendered
    assert "&lt;svg/onload=alert(&#x27;boom&#x27;)&gt;" in rendered
    assert "@media print" in rendered
    assert DIGIRES_ACCENT_HEX in rendered


def test_html_render_differentiates_business_and_research_presets() -> None:
    business_html = render_report_html(
        _sample_environment_payload(role_preset="business")
    )
    research_html = render_report_html(
        _sample_environment_payload(role_preset="research")
    )

    assert "Business Executive Summary" in business_html
    assert "Executive Summary" in business_html
    assert "Reproducibility &amp; Provenance Card" not in business_html
    assert "Per-Step Dispatch Summary Statistics" not in business_html

    assert "Research Reproducibility Report" in research_html
    assert "Reproducibility &amp; Provenance Card" in research_html
    assert "Per-Step Dispatch Summary Statistics" in research_html
    assert "candidate_simulation_id" in research_html
    assert "RULE_BASED" in research_html


def test_xlsx_render_environment_study_has_valid_sheets_and_numeric_cells() -> None:
    payload = _sample_environment_payload(
        role_preset="research",
        asset_name="=SUM(A1:A10)",  # formula injection attempt on user string
    )
    xlsx_bytes = render_report_xlsx(payload)

    # Valid XLSX ZIP header
    assert xlsx_bytes[:4] == b"PK\x03\x04"

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == [
        "Summary",
        "KPI_Comparison",
        "Assets_Fleet",
        "Dispatch_Sample",
    ]

    ws_summary = wb["Summary"]
    summary_keys = [row[0] for row in ws_summary.iter_rows(values_only=True)]
    assert "Report ID" in summary_keys
    assert "candidate_simulation_id" in summary_keys

    ws_kpi = wb["KPI_Comparison"]
    kpi_rows = list(ws_kpi.iter_rows(min_row=2, values_only=True))
    cost_row = next(r for r in kpi_rows if r[0] == "total_cost_eur")
    # Baseline, Candidate, Delta, Delta % must be native numeric cells (not formatted strings!)
    assert isinstance(cost_row[3], (int, float))
    assert isinstance(cost_row[4], (int, float))
    assert isinstance(cost_row[5], (int, float))
    assert cost_row[3] == 1250.0
    assert cost_row[4] == 980.5
    assert cost_row[5] == -269.5  # negative number stays numeric, NOT escaped as string

    ws_assets = wb["Assets_Fleet"]
    asset_rows = list(ws_assets.iter_rows(min_row=2, values_only=True))
    assert asset_rows[0][1] == "'=SUM(A1:A10)"  # formula injection neutralized
    assert isinstance(asset_rows[0][3], (int, float))
    assert asset_rows[0][3] == 120.0
    assert asset_rows[1][4] == 250.0

    ws_disp = wb["Dispatch_Sample"]
    disp_rows = list(ws_disp.iter_rows(min_row=2, values_only=True))
    assert len(disp_rows) == 24
    assert isinstance(disp_rows[0][2], (int, float))
    assert disp_rows[0][2] == 20.0


def test_xlsx_render_portfolio_scope_contains_benchmark_sheet() -> None:
    env_rows = [
        PortfolioEnvironmentRow(
            environment_id=10,
            environment_name="Eindhoven Hub",
            country="NL",
            environment_type="LEC",
            building_count=4,
            asset_count=6,
            installed_pv_kwp=200.0,
            installed_bess_kwh=400.0,
            simulation_count=3,
            experiment_count=2,
            latest_simulation_id=101,
            latest_algorithm="MILP",
            total_cost_eur=850.0,
            baseline_cost_eur=1100.0,
            cost_savings_eur=250.0,
            cost_savings_pct=22.73,
            peak_import_kw=45.0,
            self_sufficiency_pct=68.5,
            co2_kg=920.0,
            rank=1,
            scorecard_composite_score=0.9123,
        ),
        PortfolioEnvironmentRow(
            environment_id=11,
            environment_name="Draft Site",
            country="BE",
            environment_type="BUILDING",
            building_count=1,
            asset_count=0,
            installed_pv_kwp=0.0,
            installed_bess_kwh=0.0,
            simulation_count=0,
            experiment_count=0,
        ),
    ]
    payload = ReportJsonPayload(
        report_id="rep-port001",
        generated_at="2026-12-13T00:00:00Z",
        report_scope="portfolio",
        role_preset="business",
        title="TU/e Lab — Portfolio Benchmark Report",
        subtitle="2 environment(s)",
        executive_summary=["Portfolio summary line."],
        metadata={"Workspace": "TU/e Lab", "Environments": 2},
        kpi_comparison=[
            ReportKpiDeltaRow(
                metric="fleet_total_cost_eur",
                label="Fleet Total Energy Cost",
                unit="EUR",
                baseline=1100.0,
                candidate=850.0,
                delta=-250.0,
                delta_pct=-22.73,
                direction="cost",
            )
        ],
        portfolio_environments=env_rows,
    )

    xlsx_bytes = render_report_xlsx(payload)
    assert xlsx_bytes[:4] == b"PK\x03\x04"

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Summary", "KPI_Comparison", "Portfolio_Benchmark"]

    ws_port = wb["Portfolio_Benchmark"]
    port_rows = list(ws_port.iter_rows(min_row=2, values_only=True))
    assert len(port_rows) == 2
    assert port_rows[0][0] == 1
    assert port_rows[0][2] == "Eindhoven Hub"
    assert port_rows[0][12] == 850.0
    assert port_rows[0][19] == 0.9123
    # Draft site with zero simulations has None (not invented 0s)
    assert port_rows[1][0] is None
    assert port_rows[1][12] is None


def test_portfolio_scorecard_synthesis_ranks_environments_and_handles_empty() -> None:
    env_a = PortfolioEnvironmentRow(
        environment_id=1,
        environment_name="Efficient LEC",
        country="NL",
        environment_type="LEC",
        building_count=3,
        asset_count=5,
        installed_pv_kwp=150.0,
        installed_bess_kwh=300.0,
        simulation_count=2,
        experiment_count=1,
        latest_simulation_id=10,
        latest_algorithm="MILP",
        total_cost_eur=700.0,
        baseline_cost_eur=1000.0,
        cost_savings_eur=300.0,
        cost_savings_pct=30.0,
        peak_import_kw=40.0,
        self_sufficiency_pct=72.0,
        co2_kg=800.0,
    )
    env_b = PortfolioEnvironmentRow(
        environment_id=2,
        environment_name="Grid-Heavy Office",
        country="NL",
        environment_type="BUILDING",
        building_count=1,
        asset_count=1,
        installed_pv_kwp=20.0,
        installed_bess_kwh=0.0,
        simulation_count=1,
        experiment_count=0,
        latest_simulation_id=11,
        latest_algorithm="RULE_BASED",
        total_cost_eur=1800.0,
        peak_import_kw=110.0,
        self_sufficiency_pct=18.0,
        co2_kg=2400.0,
    )
    env_c = PortfolioEnvironmentRow(
        environment_id=3,
        environment_name="Unrun Draft",
        country="SE",
        environment_type="BUILDING",
        building_count=1,
        asset_count=0,
        installed_pv_kwp=0.0,
        installed_bess_kwh=0.0,
        simulation_count=0,
        experiment_count=0,
    )

    rank_map, synthesis = _synthesize_portfolio_scorecard([env_a, env_b, env_c])
    assert synthesis is not None
    assert synthesis.benchmarked_count == 2
    assert synthesis.best_environment_id == 1
    assert rank_map[1][0] == 1
    assert rank_map[2][0] == 2
    assert rank_map[1][1] > rank_map[2][1]
    assert 3 not in rank_map

    # Single benchmarked environment works cleanly
    single_map, single_synth = _synthesize_portfolio_scorecard([env_a])
    assert single_synth is not None
    assert single_synth.benchmarked_count == 1
    assert single_map[1][0] == 1

    # Zero benchmarked environments returns None honestly
    empty_map, empty_synth = _synthesize_portfolio_scorecard([env_c])
    assert empty_map == {}
    assert empty_synth is None


def test_build_kpi_delta_rows_and_dispatch_summary_edge_cases() -> None:
    rows = build_kpi_delta_rows(
        baseline_kpis={"total_cost_eur": 0.0, "peak_import_kw": 50.0},
        candidate_kpis={"total_cost_eur": 100.0, "peak_import_kw": 40.0},
    )
    by_key: dict[str, Any] = {r.metric: r for r in rows}
    assert by_key["total_cost_eur"].delta == 100.0
    assert by_key["total_cost_eur"].delta_pct is None  # zero baseline
    assert by_key["peak_import_kw"].delta == -10.0
    assert by_key["peak_import_kw"].delta_pct == -20.0

    stats, sample = compute_dispatch_summary([])
    assert stats is None
    assert sample == []
