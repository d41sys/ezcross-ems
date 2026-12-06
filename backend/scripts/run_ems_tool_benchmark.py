"""Run the ezcross-ems multi-tool EMS reference benchmark (Issue #38).

Compares ``ezcross-ems`` dispatch implementations (backend ``solve_milp``,
``solve_mpc``, ``solve_rule_based``, and engine ``MILPDispatch``) against
independent open-source tool reference LP formulations (PyPSA ``StorageUnit``,
``oemof.solph`` ``GenericStorage``, and EMHASS / REopt behind-the-meter
dispatch) across canonical 24 h, 168 h, and 8,760 h reference sites.

Usage (from ``backend/``):
    PYTHONPATH=.:../packages/ezcross-engine:../packages/metalearn \
        python -m scripts.run_ems_tool_benchmark --format markdown
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from ezcross_engine.algorithms.milp import MILPDispatch
from ezcross_engine.building import Building
from ezcross_engine.data import EnergyProfile, ForecastBundle
from ezcross_engine.devices import Battery
from ezcross_engine.district import District
from ezcross_engine.results import Solution as EngineSolution
from ezcross_engine.scenario import Scenario
from ezcross_engine.timeseries import TimeSeries

from app.services.calculations.ems_reference_benchmark import (
    build_annual_rs1_8760h_scenario,
    build_reference_scenarios,
    compare_ems_tool_results,
)
from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.algorithms.mpc import solve_mpc
from app.services.optimization.algorithms.rule_based import solve_rule_based
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    Solution,
    TariffSchedule,
)


def _to_backend_inputs(scenario: dict[str, Any]) -> ProblemInputs:
    bat: dict[str, float] = scenario["battery"]
    assets: list[AssetSpec] = []
    if bat["capacity_kwh"] > 0.0:
        assets.append(
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=bat["max_charge_kw"],
                capacity_kwh=bat["capacity_kwh"],
                soc_min=bat["soc_min"],
                soc_max=bat["soc_max"],
                charge_efficiency=bat["charge_efficiency"],
                discharge_efficiency=bat["discharge_efficiency"],
            )
        )
    return ProblemInputs(
        environment_id=1,
        horizon_hours=int(scenario["horizon_steps"]),
        grid_limit_kw=float(scenario["grid_import_limit_kw"]),
        pv_forecast_p50=list(scenario["pv_kw"]),
        demand_forecast=list(scenario["demand_kw"]),
        tariffs=TariffSchedule(
            import_prices=list(scenario["import_prices_eur_per_kwh"]),
            export_prices=list(scenario["export_prices_eur_per_kwh"]),
        ),
        assets=assets,
    )


def _to_engine_scenario(scenario: dict[str, Any]) -> Scenario:
    horizon = int(scenario["horizon_steps"])
    timestamps = tuple(
        datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=h) for h in range(horizon)
    )

    def _series(kind: str, values: list[float], unit: str) -> TimeSeries:
        return TimeSeries(
            timestamps=timestamps,
            values=tuple(values),
            unit=unit,
            cadence_minutes=60,
            kind=kind,
        )

    bat: dict[str, float] = scenario["battery"]
    battery_obj: Battery | None = None
    if bat["capacity_kwh"] > 0.0:
        battery_obj = Battery(
            capacity_kwh=bat["capacity_kwh"],
            soc_min=bat["soc_min"],
            soc_max=bat["soc_max"],
            soc_initial=bat["soc_initial"],
            max_charge_kw=bat["max_charge_kw"],
            max_discharge_kw=bat["max_discharge_kw"],
            charge_efficiency=bat["charge_efficiency"],
            discharge_efficiency=bat["discharge_efficiency"],
            max_cycles_per_day=10.0,
        )

    building = Building(
        energy_profile=EnergyProfile(values=tuple(scenario["demand_kw"])),
        pv_generation=EnergyProfile(values=tuple(scenario["pv_kw"])),
        battery=battery_obj,
    )
    return Scenario(
        name=str(scenario["name"]),
        horizon_hours=horizon,
        district=District(
            buildings=(building,),
            horizon_hours=horizon,
            grid_limit_kw=float(scenario["grid_import_limit_kw"]),
        ),
        forecasts=ForecastBundle(
            demand=_series("electric_demand", scenario["demand_kw"], "kW"),
            pv=_series("pv_generation", scenario["pv_kw"], "kW"),
            price=_series("price", scenario["import_prices_eur_per_kwh"], "EUR/kWh"),
            pricing_export=_series(
                "export_price", scenario["export_prices_eur_per_kwh"], "EUR/kWh"
            ),
        ),
    )


def _extract_schedule(sol: Solution | EngineSolution) -> dict[str, list[float]]:
    return {
        "grid_import_kw": [float(step.grid_import_kw) for step in sol.dispatch],
        "grid_export_kw": [float(step.grid_export_kw) for step in sol.dispatch],
        "battery_charge_kw": [float(step.battery_charge_kw) for step in sol.dispatch],
        "battery_discharge_kw": [
            float(step.battery_discharge_kw) for step in sol.dispatch
        ],
        "soc_kwh": [float(step.battery_soc) for step in sol.dispatch],
    }


def run_benchmark(*, include_annual: bool = True) -> dict[str, Any]:
    """Execute the complete multi-tool benchmark across reference scenarios."""
    scenarios = build_reference_scenarios()
    if include_annual:
        scenarios["annual_rs1_8760h"] = build_annual_rs1_8760h_scenario()

    reports: dict[str, Any] = {}
    for name, scenario in scenarios.items():
        horizon = int(scenario["horizon_steps"])
        backend_inputs = _to_backend_inputs(scenario)
        external_schedules: dict[str, dict[str, Any]] = {}

        # Always run fast O(H) rule-based baseline
        rb_sol = solve_rule_based(backend_inputs)
        external_schedules["ezcross_backend_rule_based"] = {
            "schedule": _extract_schedule(rb_sol),
            "harmonized_reference": False,
        }

        # Backend solve_milp / solve_mpc allocate a dense 2H x 5H matrix (~6 GB at 8760h),
        # so run live backend MILP/MPC and engine binary MILP on horizons <= 168h.
        if horizon <= 168:
            bat = scenario["battery"]
            init_soc_kwh = bat["capacity_kwh"] * bat["soc_initial"]
            milp_sol = solve_milp(backend_inputs, initial_soc=init_soc_kwh)
            external_schedules["ezcross_backend_solve_milp"] = {
                "schedule": _extract_schedule(milp_sol),
                "harmonized_reference": True,
            }

            mpc_sol = solve_mpc(backend_inputs)
            external_schedules["ezcross_backend_solve_mpc"] = {
                "schedule": _extract_schedule(mpc_sol),
                "harmonized_reference": False,
            }

            eng_scenario = _to_engine_scenario(scenario)
            eng_milp_sol = MILPDispatch().solve(eng_scenario)
            if eng_milp_sol.status in ("optimal", "feasible"):
                external_schedules["ezcross_engine_MILPDispatch"] = {
                    "schedule": _extract_schedule(eng_milp_sol),
                    "harmonized_reference": False,
                    "cyclic_soc": True,
                }

        reports[name] = compare_ems_tool_results(
            {
                "scenario": scenario,
                "external_schedules": external_schedules,
                "harmonized_tolerance_eur": 1e-6,
                "include_schedules": False,
            }
        )

    return reports


def format_markdown(reports: dict[str, Any]) -> str:
    """Format benchmark reports into concise Markdown comparison tables."""
    lines: list[str] = ["# EMS Tool Reference Benchmark Output", ""]
    for name, rep in reports.items():
        summary = rep["scenario_summary"]
        agree = rep["harmonized_agreement"]
        lines.append(
            f"## Scenario: `{name}` ({summary['horizon_steps']} h, "
            f"demand {summary['total_demand_kwh']:.1f} kWh, "
            f"PV {summary['total_pv_kwh']:.1f} kWh)"
        )
        lines.append("")
        lines.append(
            f"- Harmonized LP max spread: `{agree['max_lp_cost_spread_eur']:.3e} EUR` "
            f"(agree: `{agree['all_lp_agree']}`)"
        )
        if agree["max_external_harmonized_diff_eur"] is not None:
            lines.append(
                f"- Live `solve_milp` vs harmonized LP max diff: "
                f"`{agree['max_external_harmonized_diff_eur']:.3e} EUR` "
                f"(agree <= `{agree['tolerance_eur']:.0e}`: "
                f"`{agree['all_external_harmonized_agree']}`)"
            )
        if agree["pypsa_vs_oemof_native_diff_eur"] is not None:
            lines.append(
                f"- PyPSA native vs oemof.solph native diff: "
                f"`{agree['pypsa_vs_oemof_native_diff_eur']:.3e} EUR`"
            )
        lines.append("")
        lines.append(
            "| Tool / Algorithm | Mode | Energy Cost (EUR) | Total Cost (EUR) | "
            "Peak Import (kW) | Self-Cons (%) | Cycles | Term SoC (kWh) | "
            "Max Bal Err (kW) | Max SoC Err (kWh) |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")

        def _row(label: str, mode: str, entry: dict[str, Any]) -> str:
            k = entry["kpis"]
            r = entry["residuals"]
            return (
                f"| `{label}` | {mode} | {k['energy_cost_eur']:.6f} | "
                f"{k['total_cost_eur']:.6f} | {k['peak_import_kw']:.3f} | "
                f"{100.0 * k['self_consumption_ratio']:.2f} | "
                f"{k['battery_cycles']:.3f} | {k['terminal_soc_kwh']:.3f} | "
                f"{r['max_balance_residual_kw']:.2e} | "
                f"{r['max_soc_residual_kwh']:.2e} |"
            )

        for tname, tres in rep["harmonized_tools"].items():
            lines.append(_row(tname, "harmonized", tres))
        for ename, eres in rep["external_schedules"].items():
            emode = (
                "platform-harmonized" if eres["harmonized_reference"] else "platform"
            )
            lines.append(_row(ename, emode, eres))
        for tname, tres in rep["native_tools"].items():
            lines.append(_row(tname, tres["mode"], tres))

        lines.append("")
        lines.append("### Convention Delta Attribution (EUR vs Harmonized Baseline)")
        lines.append("")
        lines.append(
            "| Waterfall Target | Total Delta (EUR) | Breakdown | Residual (EUR) |"
        )
        lines.append("|---|---:|---|---:|")
        for wf_name, wf in rep["convention_deltas"]["waterfalls"].items():
            parts = ", ".join(
                f"{s['factor']}: {s['delta_eur']:+.6f}" for s in wf["steps"]
            )
            lines.append(
                f"| `{wf_name}` | {wf['total_delta_eur']:+.6f} | {parts} | "
                f"{wf['unexplained_residual_eur']:.2e} |"
            )
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run ezcross-ems vs open-source EMS tool reference benchmark."
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json", "both"),
        default="markdown",
        help="Output format (default: markdown).",
    )
    parser.add_argument(
        "--no-annual",
        action="store_true",
        help="Skip the 8,760h RS-1 annual scenario.",
    )
    args = parser.parse_args()
    reports = run_benchmark(include_annual=not args.no_annual)
    if args.format in ("markdown", "both"):
        print(format_markdown(reports))
    if args.format in ("json", "both"):
        print(json.dumps(reports, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
