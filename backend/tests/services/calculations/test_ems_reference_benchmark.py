"""Unit, integration, and fuzz tests for EMS tool reference benchmark (Issue #38)."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest
from ezcross_engine.algorithms.milp import MILPDispatch
from ezcross_engine.building import Building
from ezcross_engine.data import EnergyProfile, ForecastBundle
from ezcross_engine.devices import Battery
from ezcross_engine.district import District
from ezcross_engine.scenario import Scenario
from ezcross_engine.timeseries import TimeSeries

from app.services.calculations.ems_reference_benchmark import (
    build_annual_rs1_8760h_scenario,
    build_reference_scenarios,
    compare_ems_tool_results,
    decompose_convention_deltas,
    evaluate_dispatch_schedule,
    get_reference_scenario,
    solve_emhass_reopt_reference_lp,
    solve_ezcross_reference_lp,
    solve_oemof_solph_reference_lp,
    solve_pypsa_reference_lp,
    validate_benchmark_scenario,
)
from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.algorithms.mpc import solve_mpc
from app.services.optimization.algorithms.rule_based import solve_rule_based
from app.services.optimization.schemas import AssetSpec, ProblemInputs, TariffSchedule


def _backend_inputs_from_scenario(scenario: dict[str, Any]) -> ProblemInputs:
    bat = scenario["battery"]
    assets = (
        [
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
        ]
        if bat["capacity_kwh"] > 0.0
        else []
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


def _schedule_from_solution(sol: Any) -> dict[str, list[float]]:
    return {
        "grid_import_kw": [float(s.grid_import_kw) for s in sol.dispatch],
        "grid_export_kw": [float(s.grid_export_kw) for s in sol.dispatch],
        "battery_charge_kw": [float(s.battery_charge_kw) for s in sol.dispatch],
        "battery_discharge_kw": [float(s.battery_discharge_kw) for s in sol.dispatch],
        "soc_kwh": [float(s.battery_soc) for s in sol.dispatch],
    }


def _engine_scenario_from_dict(scenario: dict[str, Any]) -> Scenario:
    from datetime import UTC, datetime, timedelta

    horizon = int(scenario["horizon_steps"])
    timestamps = tuple(
        datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=h) for h in range(horizon)
    )

    def _ts(kind: str, vals: list[float], unit: str) -> TimeSeries:
        return TimeSeries(
            timestamps=timestamps,
            values=tuple(vals),
            unit=unit,
            cadence_minutes=60,
            kind=kind,
        )

    bat = scenario["battery"]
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
            demand=_ts("electric_demand", scenario["demand_kw"], "kW"),
            pv=_ts("pv_generation", scenario["pv_kw"], "kW"),
            price=_ts("price", scenario["import_prices_eur_per_kwh"], "EUR/kWh"),
            pricing_export=_ts(
                "export_price", scenario["export_prices_eur_per_kwh"], "EUR/kWh"
            ),
        ),
    )


# ---------------------------------------------------------------------------
# 1. Exact harmonized multi-tool agreement (24h, 168h, 8760h + live solvers)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario_name",
    [
        "reference_office_24h",
        "weekly_tou_high_pv_168h",
        "peak_demand_negative_epex_24h",
    ],
)
def test_harmonized_agreement_with_live_solve_milp_and_three_tools(
    scenario_name: str,
) -> None:
    """All 4 LP formulations + live backend solve_milp agree within < 1e-6 EUR."""
    scenario = get_reference_scenario(scenario_name)
    backend_inputs = _backend_inputs_from_scenario(scenario)
    init_soc_kwh = (
        scenario["battery"]["capacity_kwh"] * scenario["battery"]["soc_initial"]
    )

    milp_sol = solve_milp(backend_inputs, initial_soc=init_soc_kwh)
    mpc_sol = solve_mpc(backend_inputs)
    rb_sol = solve_rule_based(backend_inputs)
    eng_sol = MILPDispatch().solve(_engine_scenario_from_dict(scenario))

    assert milp_sol.status == "optimal"
    assert mpc_sol.status == "optimal"
    assert rb_sol.status == "optimal"
    assert eng_sol.status in ("optimal", "feasible")

    report = compare_ems_tool_results(
        {
            "scenario": scenario,
            "external_schedules": {
                "ezcross_backend_solve_milp": {
                    "schedule": _schedule_from_solution(milp_sol),
                    "harmonized_reference": True,
                    # solve_milp forbids simultaneous charge/discharge (#273), so
                    # it matches the reference with the same binaries, not the LP.
                    "exclusive_flows": True,
                },
                "ezcross_backend_solve_mpc": {
                    "schedule": _schedule_from_solution(mpc_sol),
                    "harmonized_reference": False,
                },
                "ezcross_backend_rule_based": {
                    "schedule": _schedule_from_solution(rb_sol),
                    "harmonized_reference": False,
                },
                "ezcross_engine_MILPDispatch": {
                    "schedule": _schedule_from_solution(eng_sol),
                    "harmonized_reference": False,
                    "cyclic_soc": True,
                },
            },
            "harmonized_tolerance_eur": 1e-6,
            "include_schedules": True,
        }
    )

    agree = report["harmonized_agreement"]
    assert agree["all_lp_feasible"] is True
    assert agree["all_lp_agree"] is True
    assert agree["max_lp_cost_spread_eur"] < 1e-9
    assert agree["all_external_harmonized_agree"] is True
    assert agree["max_external_harmonized_diff_eur"] < 1e-6
    assert agree["pypsa_vs_oemof_native_diff_eur"] < 1e-9
    # The exclusive-flow optimum can only cost more than its LP relaxation.
    assert (
        agree["exclusive_flows_reference_cost_eur"]
        >= agree["reference_cost_eur"] - 1e-9
    )
    milp_res = report["external_schedules"]["ezcross_backend_solve_milp"]["residuals"]
    assert milp_res["max_simultaneous_battery_kw"] < 1e-6
    assert milp_res["max_simultaneous_grid_kw"] < 1e-6

    # Dominance checks: optimal harmonized LP beats MPC, rule-based, and export-min
    ref_cost = agree["reference_cost_eur"]
    ext = report["external_schedules"]
    assert ext["ezcross_backend_solve_mpc"]["kpis"]["total_cost_eur"] >= ref_cost - 1e-6
    assert (
        ext["ezcross_backend_rule_based"]["kpis"]["total_cost_eur"] >= ref_cost - 1e-6
    )
    assert (
        ext["ezcross_engine_MILPDispatch"]["kpis"]["total_cost_eur"] >= ref_cost - 1e-6
    )
    assert ext["ezcross_engine_MILPDispatch"]["feasible"] is True

    # Verify full schedules returned when include_schedules=True
    for tool_res in report["harmonized_tools"].values():
        assert len(tool_res["schedule"]["soc_kwh"]) == scenario["horizon_steps"]
        assert tool_res["residuals"]["max_balance_residual_kw"] < 1e-9
        assert tool_res["residuals"]["max_soc_residual_kwh"] < 1e-9

    # Verify every convention waterfall closes to machine precision
    for wf in report["convention_deltas"]["waterfalls"].values():
        assert wf["unexplained_residual_eur"] < 1e-9


def test_annual_8760h_harmonized_and_native_agreement() -> None:
    """Full-year 8,760 h RS-1 benchmark agrees across all 4 sparse LP tools."""
    report = compare_ems_tool_results({"scenario_name": "annual_rs1_8760h"})
    agree = report["harmonized_agreement"]
    assert report["scenario_summary"]["horizon_steps"] == 8760
    assert agree["all_lp_feasible"] is True
    assert agree["all_lp_agree"] is True
    assert agree["max_lp_cost_spread_eur"] < 1e-8
    assert agree["pypsa_vs_oemof_native_diff_eur"] < 1e-8

    for wf in report["convention_deltas"]["waterfalls"].values():
        assert wf["unexplained_residual_eur"] < 1e-8


# ---------------------------------------------------------------------------
# 2. Convention delta mechanics & tool-specific features
# ---------------------------------------------------------------------------


def test_negative_epex_degradation_eliminates_dissipative_cycling_and_curtailment_saves() -> (
    None
):
    """Negative EPEX stress test: degradation stops simultaneous chg/dis; curtailment saves."""
    scenario = get_reference_scenario("peak_demand_negative_epex_24h")
    deltas = decompose_convention_deltas({"scenario": scenario})
    oat = deltas["one_at_a_time_deltas"]

    # Pure LP under negative export prices without degradation/curtailment dissipates in battery
    assert oat["degradation_cost"]["simultaneous_battery_kw_base"] > 1.0
    assert oat["degradation_cost"]["simultaneous_battery_kw_with_degradation"] < 1e-9
    assert (
        oat["degradation_cost"]["cycles_with_degradation"]
        < oat["degradation_cost"]["cycles_base"]
    )

    # PV curtailment saves money by avoiding negative export fees
    assert oat["pv_curtailment"]["delta_eur"] < -1.0
    assert oat["pv_curtailment"]["curtailed_kwh"] > 0.0

    # Demand charge shaves peak import significantly
    assert oat["demand_charge"]["peak_shaving_kw"] > 10.0
    assert (
        oat["demand_charge"]["peak_import_kw_with_charge"]
        < oat["demand_charge"]["peak_import_kw_base"]
    )

    # Cyclic SoC and export-min objective both raise cost
    assert oat["cyclic_soc"]["delta_eur"] > 0.0
    assert oat["objective_export_min"]["pure_objective_delta_given_cyclic_eur"] > 0.0


def test_pypsa_periodic_wrap_and_oemof_fixed_losses_and_emhass_min_terminal() -> None:
    """Exercise PyPSA periodic wrap, oemof fixed losses, and EMHASS min_initial mode."""
    scenario = get_reference_scenario("reference_office_24h")

    # PyPSA periodic wrap (native cyclic_state_of_charge=True)
    pypsa_wrap = solve_pypsa_reference_lp(
        {
            "scenario": scenario,
            "cyclic_state_of_charge": True,
            "cyclic_mode": "periodic_wrap",
            "standing_loss": 0.002,
            "marginal_cost_dispatch": 0.01,
            "marginal_cost_store": 0.01,
            "include_schedule": True,
        }
    )
    assert pypsa_wrap["feasible"] is True
    assert pypsa_wrap["residuals"]["max_soc_residual_kwh"] < 1e-9
    assert pypsa_wrap["residuals"]["max_balance_residual_kw"] < 1e-9

    # oemof.solph with fixed_losses_relative + fixed_losses_absolute + variable costs
    oemof_fixed = solve_oemof_solph_reference_lp(
        {
            "scenario": scenario,
            "balanced": True,
            "loss_rate": 0.001,
            "fixed_losses_relative": 0.0005,
            "fixed_losses_absolute": 0.01,
            "inflow_variable_cost": 0.01,
            "outflow_variable_cost": 0.01,
            "include_schedule": True,
        }
    )
    assert oemof_fixed["feasible"] is True
    assert oemof_fixed["residuals"]["max_soc_residual_kwh"] < 1e-9
    assert oemof_fixed["kpis"]["terminal_soc_kwh"] == pytest.approx(
        scenario["battery"]["capacity_kwh"] * scenario["battery"]["soc_initial"],
        abs=1e-6,
    )

    # EMHASS/REopt min_initial terminal SoC floor (E[H-1] >= E_init)
    emhass_min = solve_emhass_reopt_reference_lp(
        {
            "scenario": scenario,
            "terminal_soc_mode": "min_initial",
            "demand_charge_eur_per_kw": 1.0,
            "degradation_cost_eur_per_kwh": 0.02,
        }
    )
    assert emhass_min["feasible"] is True
    assert emhass_min["kpis"]["terminal_soc_kwh"] >= (
        scenario["battery"]["capacity_kwh"] * scenario["battery"]["soc_initial"] - 1e-6
    )


def test_subhourly_15min_mtu_and_zero_battery_and_single_step_edges() -> None:
    """Verify 15-min MTU (dt=0.25), zero-storage site, and H=1 single-step edge cases."""
    # 1. 15-min MTU (96 steps = 24h)
    base_24 = get_reference_scenario("reference_office_24h")
    mtu_scenario = {
        **base_24,
        "name": "office_15min_96steps",
        "dt_hours": 0.25,
        "demand_kw": [v for v in base_24["demand_kw"] for _ in range(4)],
        "pv_kw": [v for v in base_24["pv_kw"] for _ in range(4)],
        "import_prices_eur_per_kwh": [
            v for v in base_24["import_prices_eur_per_kwh"] for _ in range(4)
        ],
        "export_prices_eur_per_kwh": [
            v for v in base_24["export_prices_eur_per_kwh"] for _ in range(4)
        ],
    }
    mtu_report = compare_ems_tool_results({"scenario": mtu_scenario})
    assert mtu_report["harmonized_agreement"]["all_lp_agree"] is True
    assert mtu_report["harmonized_agreement"]["max_lp_cost_spread_eur"] < 1e-9
    assert mtu_report["harmonized_agreement"]["pypsa_vs_oemof_native_diff_eur"] < 1e-9

    # 2. Zero-battery site (battery=None and capacity_kwh=0)
    no_bat = {
        "name": "no_battery_site",
        "demand_kw": [5.0, 8.0, 4.0, 6.0],
        "pv_kw": [0.0, 3.0, 9.0, 1.0],
        "import_prices_eur_per_kwh": [0.15, 0.30, 0.10, 0.25],
        "export_prices_eur_per_kwh": [0.05, 0.05, 0.05, 0.05],
        "grid_limit_kw": 20.0,
        "battery": None,
    }
    no_bat_rep = compare_ems_tool_results({"scenario": no_bat})
    assert no_bat_rep["harmonized_agreement"]["all_lp_agree"] is True
    assert (
        no_bat_rep["harmonized_tools"]["ezcross_ems_lp"]["kpis"]["battery_cycles"]
        == 0.0
    )

    zero_cap = {**no_bat, "battery": {"capacity_kwh": 0.0, "max_charge_kw": 5.0}}
    zero_cap_rep = compare_ems_tool_results({"scenario": zero_cap})
    assert zero_cap_rep["harmonized_agreement"]["all_lp_agree"] is True

    # 3. Single-step H=1 including PyPSA periodic_wrap
    one_step = {
        "name": "single_step",
        "demand_kw": [6.0],
        "pv_kw": [2.0],
        "import_prices_eur_per_kwh": [0.20],
        "export_prices_eur_per_kwh": [0.05],
        "grid_import_limit_kw": 10.0,
        "battery": {
            "capacity_kwh": 10.0,
            "max_charge_kw": 4.0,
            "max_discharge_kw": 4.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_initial": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        },
    }
    one_rep = compare_ems_tool_results({"scenario": one_step})
    assert one_rep["harmonized_agreement"]["all_lp_agree"] is True
    assert one_rep["native_tools"]["pypsa_periodic_wrap"]["feasible"] is True


def test_infeasible_grid_limit_and_external_mismatch_detection() -> None:
    """Infeasible scenario returns status='infeasible'; tampered external fails check."""
    infeasible_sc = {
        "name": "tight_grid_infeasible",
        "demand_kw": [50.0, 50.0],
        "pv_kw": [0.0, 0.0],
        "import_prices_eur_per_kwh": [0.20, 0.20],
        "export_prices_eur_per_kwh": [0.05, 0.05],
        "grid_import_limit_kw": 5.0,
        "battery": {
            "capacity_kwh": 10.0,
            "max_charge_kw": 2.0,
            "max_discharge_kw": 2.0,
        },
    }
    inf_rep = compare_ems_tool_results({"scenario": infeasible_sc})
    assert inf_rep["harmonized_agreement"]["all_lp_feasible"] is False
    assert inf_rep["harmonized_agreement"]["all_lp_agree"] is False
    assert inf_rep["convention_deltas"]["status"] == "infeasible"

    # External harmonized schedule mismatch detection
    ref_sc = get_reference_scenario("reference_office_24h")
    bad_schedule = {
        "grid_import_kw": [0.0] * 24,
        "grid_export_kw": [0.0] * 24,
        "battery_charge_kw": [0.0] * 24,
        "battery_discharge_kw": [0.0] * 24,
        "soc_kwh": [9.0] * 24,
    }
    bad_rep = compare_ems_tool_results(
        {
            "scenario": ref_sc,
            "external_schedules": {
                "broken_solver": {
                    "schedule": bad_schedule,
                    "harmonized_reference": True,
                }
            },
        }
    )
    assert bad_rep["harmonized_agreement"]["all_external_harmonized_agree"] is False
    assert bad_rep["external_schedules"]["broken_solver"]["feasible"] is False


def test_asymmetric_storage_variable_costs_match_lp_objective() -> None:
    """Asymmetric charge/discharge costs match LP objective_value within 1e-9 EUR."""
    scenario = get_reference_scenario("reference_office_24h")

    for ch_cost, dis_cost in [(0.0, 0.10), (0.10, 0.0), (0.02, 0.09)]:
        pypsa_res = solve_pypsa_reference_lp(
            {
                "scenario": scenario,
                "cyclic_state_of_charge": False,
                "standing_loss": 0.0,
                "marginal_cost_store": ch_cost,
                "marginal_cost_dispatch": dis_cost,
                "include_schedule": True,
            }
        )
        oemof_res = solve_oemof_solph_reference_lp(
            {
                "scenario": scenario,
                "balanced": False,
                "loss_rate": 0.0,
                "inflow_variable_cost": ch_cost,
                "outflow_variable_cost": dis_cost,
                "include_schedule": True,
            }
        )
        assert pypsa_res["feasible"] is True
        assert oemof_res["feasible"] is True
        assert pypsa_res["objective_value"] is not None
        assert oemof_res["objective_value"] is not None

        # Verify schedule has non-zero asymmetric charge/discharge energy
        sched = pypsa_res["schedule"]
        tot_ch = sum(sched["battery_charge_kw"])
        tot_dis = sum(sched["battery_discharge_kw"])
        assert abs(tot_ch - tot_dis) > 1e-3

        assert (
            abs(pypsa_res["objective_value"] - pypsa_res["kpis"]["total_cost_eur"])
            < 1e-9
        )
        assert (
            abs(oemof_res["objective_value"] - oemof_res["kpis"]["total_cost_eur"])
            < 1e-9
        )
        assert (
            abs(
                pypsa_res["kpis"]["total_cost_eur"]
                - oemof_res["kpis"]["total_cost_eur"]
            )
            < 1e-9
        )

        # Direct evaluate_dispatch_schedule calls (both payload keys and kwargs)
        eval_payload = evaluate_dispatch_schedule(
            {
                "scenario": scenario,
                "schedule": sched,
                "charge_variable_cost_eur_per_kwh": ch_cost,
                "discharge_variable_cost_eur_per_kwh": dis_cost,
            }
        )
        eval_kwargs = evaluate_dispatch_schedule(
            {"scenario": scenario, "schedule": sched},
            charge_variable_cost_eur_per_kwh=ch_cost,
            discharge_variable_cost_eur_per_kwh=dis_cost,
        )
        assert (
            abs(eval_payload["kpis"]["total_cost_eur"] - pypsa_res["objective_value"])
            < 1e-9
        )
        assert (
            abs(eval_kwargs["kpis"]["total_cost_eur"] - pypsa_res["objective_value"])
            < 1e-9
        )

    # Reject negative asymmetric variable costs in evaluate_dispatch_schedule
    dummy_schedule = {
        "grid_import_kw": [0.0] * 24,
        "grid_export_kw": [0.0] * 24,
        "battery_charge_kw": [0.0] * 24,
        "battery_discharge_kw": [0.0] * 24,
        "soc_kwh": [9.0] * 24,
    }
    with pytest.raises(ValueError, match="charge_variable_cost_eur_per_kwh"):
        evaluate_dispatch_schedule(
            {
                "scenario": scenario,
                "schedule": dummy_schedule,
                "charge_variable_cost_eur_per_kwh": -0.01,
            }
        )
    with pytest.raises(ValueError, match="discharge_variable_cost_eur_per_kwh"):
        evaluate_dispatch_schedule(
            {
                "scenario": scenario,
                "schedule": dummy_schedule,
                "discharge_variable_cost_eur_per_kwh": math.nan,
            }
        )


def test_tight_grid_infeasible_conventions_handled_without_value_error() -> None:
    """Tight grid feasible under free SoC but infeasible under cyclic SoC does not crash."""
    tight_grid_sc: dict[str, Any] = {
        "name": "tight_grid_free_feasible_cyclic_infeasible",
        "dt_hours": 1.0,
        "demand_kw": [10.0, 10.0],
        "pv_kw": [0.0, 0.0],
        "import_prices_eur_per_kwh": [0.20, 0.25],
        "export_prices_eur_per_kwh": [0.05, 0.05],
        "grid_import_limit_kw": 9.0,
        "grid_export_limit_kw": 9.0,
        "battery": {
            "capacity_kwh": 10.0,
            "max_charge_kw": 5.0,
            "max_discharge_kw": 5.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_initial": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        },
        "native_conventions": {
            "standing_loss_per_hour": 0.001,
            "degradation_cost_eur_per_kwh": 0.02,
            "demand_charge_eur_per_kw": 1.0,
            "allow_pv_curtailment_native": True,
        },
    }

    report = compare_ems_tool_results({"scenario": tight_grid_sc})
    agree = report["harmonized_agreement"]
    assert agree["all_lp_feasible"] is True
    assert agree["all_lp_agree"] is True
    assert agree["pypsa_vs_oemof_native_diff_eur"] is None

    deltas = report["convention_deltas"]
    assert deltas["status"] == "partial"
    assert isinstance(deltas["baseline_cost_eur"], float)

    oat = deltas["one_at_a_time_deltas"]
    for key in ("cyclic_soc", "pypsa_periodic_wrap"):
        assert oat[key]["feasible"] is False
        assert oat[key]["status"] == "infeasible"
        assert oat[key]["delta_eur"] is None

    assert oat["objective_export_min"]["feasible"] is False
    assert oat["objective_export_min"]["status"] == "infeasible"
    assert oat["objective_export_min"]["delta_eur"] is None
    assert oat["objective_export_min"]["free_feasible"] is True
    assert oat["objective_export_min"]["cyclic_feasible"] is False
    assert isinstance(
        oat["objective_export_min"]["free_terminal_bill_delta_eur"], float
    )
    assert oat["objective_export_min"]["cyclic_bill_delta_eur"] is None
    assert oat["objective_export_min"]["pure_objective_delta_given_cyclic_eur"] is None

    for key in ("standing_loss", "degradation_cost", "demand_charge", "pv_curtailment"):
        assert oat[key]["feasible"] is True
        assert isinstance(oat[key]["delta_eur"], float)

    for wf_name, wf in deltas["waterfalls"].items():
        assert wf["feasible"] is False, wf_name
        assert wf["status"] == "infeasible", wf_name
        assert wf["delta_eur"] is None, wf_name
        assert wf["total_delta_eur"] is None, wf_name
        assert wf["unexplained_residual_eur"] is None, wf_name
        assert all(step["delta_eur"] is None for step in wf["steps"]), wf_name

    # Also verify OAT standing_loss infeasibility does not raise
    loss_infeasible_sc = {
        **tight_grid_sc,
        "name": "tight_grid_standing_loss_infeasible",
        "battery": {
            **tight_grid_sc["battery"],
            "soc_initial": 0.32,  # 3.2 kWh -> barely covers 2 / 0.95 = 2.105 kWh above 1.0 kWh min
        },
        "native_conventions": {
            **tight_grid_sc["native_conventions"],
            "standing_loss_per_hour": 0.25,
        },
    }
    loss_deltas = decompose_convention_deltas({"scenario": loss_infeasible_sc})
    assert loss_deltas["status"] == "partial"
    assert loss_deltas["one_at_a_time_deltas"]["standing_loss"]["feasible"] is False
    assert (
        loss_deltas["one_at_a_time_deltas"]["standing_loss"]["status"] == "infeasible"
    )
    assert loss_deltas["one_at_a_time_deltas"]["standing_loss"]["delta_eur"] is None


# ---------------------------------------------------------------------------
# 3. 120 randomized fuzz trials checking conservation, agreement & dominance
# ---------------------------------------------------------------------------


def test_fuzz_120_randomized_scenarios_agreement_and_dominance() -> None:
    """120 deterministic randomized trials verify multi-tool equivalence and invariants."""
    rng = random.Random(20260038)
    for trial in range(120):
        horizon = rng.choice([4, 8, 12, 24, 36, 48])
        dt = rng.choice([0.25, 0.5, 1.0])
        demand = [round(rng.uniform(2.0, 40.0), 3) for _ in range(horizon)]
        pv = [round(rng.uniform(0.0, 45.0), 3) for _ in range(horizon)]

        # Include negative EPEX prices in ~30% of trials while keeping export <= import
        allow_neg = trial % 3 == 0
        imp_p: list[float] = []
        exp_p: list[float] = []
        for _ in range(horizon):
            ip = round(rng.uniform(-0.05 if allow_neg else 0.04, 0.45), 4)
            ep = round(ip - rng.uniform(0.0, 0.12), 4)
            imp_p.append(ip)
            exp_p.append(ep)

        # Ensure grid limits guarantee feasibility
        max_net_deficit = max(max(0.0, d - p) for d, p in zip(demand, pv))
        max_net_surplus = max(max(0.0, p - d) for d, p in zip(demand, pv))
        g_imp = round(max_net_deficit + rng.uniform(5.0, 40.0), 3)
        g_exp = round(max_net_surplus + rng.uniform(5.0, 40.0), 3)

        cap = round(rng.uniform(10.0, 120.0), 3)
        p_ch = round(rng.uniform(4.0, 40.0), 3)
        p_dis = round(rng.uniform(4.0, 40.0), 3)
        s_min = round(rng.uniform(0.05, 0.25), 3)
        s_max = round(rng.uniform(0.75, 0.98), 3)
        s_init = round(rng.uniform(s_min, s_max), 3)
        eta_c = round(rng.uniform(0.85, 1.0), 4)
        eta_d = round(rng.uniform(0.85, 1.0), 4)
        loss = round(rng.uniform(0.0, 0.003), 5)
        deg = round(rng.uniform(0.0, 0.04), 4)
        dc = round(rng.uniform(0.0, 3.0), 3)

        sc = {
            "name": f"fuzz_{trial}",
            "dt_hours": dt,
            "demand_kw": demand,
            "pv_kw": pv,
            "import_prices_eur_per_kwh": imp_p,
            "export_prices_eur_per_kwh": exp_p,
            "grid_import_limit_kw": g_imp,
            "grid_export_limit_kw": g_exp,
            "battery": {
                "capacity_kwh": cap,
                "max_charge_kw": p_ch,
                "max_discharge_kw": p_dis,
                "soc_min": s_min,
                "soc_max": s_max,
                "soc_initial": s_init,
                "charge_efficiency": eta_c,
                "discharge_efficiency": eta_d,
            },
            "native_conventions": {
                "standing_loss_per_hour": loss,
                "degradation_cost_eur_per_kwh": deg,
                "demand_charge_eur_per_kw": dc,
                "allow_pv_curtailment_native": allow_neg,
            },
        }

        rep = compare_ems_tool_results(
            {"scenario": sc, "harmonized_tolerance_eur": 1e-6}
        )
        agree = rep["harmonized_agreement"]
        assert agree["all_lp_agree"] is True, f"trial {trial}: {agree}"
        assert agree["max_lp_cost_spread_eur"] < 1e-7
        assert agree["pypsa_vs_oemof_native_diff_eur"] < 1e-7

        for tres in rep["harmonized_tools"].values():
            assert tres["residuals"]["max_balance_residual_kw"] < 1e-8
            assert tres["residuals"]["max_soc_residual_kwh"] < 1e-8
            assert tres["residuals"]["max_bound_violation"] < 1e-8

        oat = rep["convention_deltas"]["one_at_a_time_deltas"]
        assert oat["cyclic_soc"]["delta_eur"] >= -1e-7
        assert oat["pv_curtailment"]["delta_eur"] <= 1e-7
        assert oat["demand_charge"]["peak_shaving_kw"] >= -1e-6
        assert (
            oat["objective_export_min"]["pure_objective_delta_given_cyclic_eur"]
            >= -1e-7
        )

        for wf in rep["convention_deltas"]["waterfalls"].values():
            assert wf["unexplained_residual_eur"] < 1e-7


# ---------------------------------------------------------------------------
# 4. Exhaustive input validation (NaN, Inf, bool, shapes, bounds, enums)
# ---------------------------------------------------------------------------


def test_validation_rejects_bad_types_nan_inf_bool_and_bounds() -> None:
    """Strict input validation rejects NaN, +/-Inf, bool, negative limits, bad shapes."""
    base = get_reference_scenario("reference_office_24h")

    with pytest.raises(ValueError, match="dictionary"):
        validate_benchmark_scenario("not_a_dict")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Unknown reference scenario"):
        get_reference_scenario("does_not_exist")

    bad_cases: list[dict[str, Any]] = [
        {**base, "dt_hours": 0.0},
        {**base, "dt_hours": -1.0},
        {**base, "dt_hours": True},
        {**base, "dt_hours": math.nan},
        {**base, "dt_hours": math.inf},
        {**base, "demand_kw": []},
        {**base, "demand_kw": [-1.0] * 24},
        {**base, "demand_kw": [math.nan] + [1.0] * 23},
        {**base, "demand_kw": [True] + [1.0] * 23},
        {**base, "pv_kw": [1.0] * 12},
        {**base, "import_prices_eur_per_kwh": [math.inf] + [0.1] * 23},
        {**base, "export_prices_eur_per_kwh": [-math.inf] + [0.05] * 23},
        {
            k: v
            for k, v in base.items()
            if k not in ("grid_import_limit_kw", "grid_limit_kw")
        },
        {**base, "grid_import_limit_kw": -5.0},
        {**base, "grid_export_limit_kw": -1.0},
        {**base, "battery": "invalid"},
        {**base, "battery": {**base["battery"], "capacity_kwh": -10.0}},
        {**base, "battery": {**base["battery"], "charge_efficiency": 0.0}},
        {**base, "battery": {**base["battery"], "charge_efficiency": 1.05}},
        {**base, "battery": {**base["battery"], "discharge_efficiency": 1.2}},
        {**base, "battery": {**base["battery"], "soc_min": 0.8, "soc_max": 0.5}},
        {**base, "battery": {**base["battery"], "soc_max": 1.1}},
        {**base, "battery": {**base["battery"], "soc_initial": 0.95}},
        {**base, "native_conventions": "bad"},
        {**base, "native_conventions": {"standing_loss_per_hour": 1.0}},
        {**base, "native_conventions": {"degradation_cost_eur_per_kwh": -0.01}},
        {**base, "native_conventions": {"demand_charge_eur_per_kw": -1.0}},
        {**base, "native_conventions": {"allow_pv_curtailment_native": 1}},
    ]
    for idx, bad in enumerate(bad_cases):
        with pytest.raises(ValueError, match="."):
            validate_benchmark_scenario(bad)
        assert idx >= 0  # explicit loop check

    # Solver-specific option validation
    with pytest.raises(ValueError):
        solve_ezcross_reference_lp("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        solve_ezcross_reference_lp({"scenario": base, "objective_mode": "unknown"})
    with pytest.raises(ValueError):
        solve_pypsa_reference_lp("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        solve_pypsa_reference_lp({"scenario": base, "cyclic_mode": "bad"})
    with pytest.raises(ValueError):
        solve_pypsa_reference_lp({"scenario": base, "standing_loss": 1.0})
    with pytest.raises(ValueError):
        solve_oemof_solph_reference_lp("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        solve_oemof_solph_reference_lp({"scenario": base, "loss_rate": 1.0})
    with pytest.raises(ValueError):
        solve_emhass_reopt_reference_lp("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        solve_emhass_reopt_reference_lp(
            {"scenario": base, "standing_loss_per_hour": 1.0}
        )
    with pytest.raises(ValueError):
        solve_emhass_reopt_reference_lp({"scenario": base, "terminal_soc_mode": "bad"})
    with pytest.raises(ValueError):
        evaluate_dispatch_schedule("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_dispatch_schedule({"scenario": base, "schedule": "bad"})
    with pytest.raises(ValueError):
        evaluate_dispatch_schedule(
            {
                "scenario": base,
                "schedule": {
                    "grid_import_kw": [0.0] * 24,
                    "grid_export_kw": [0.0] * 24,
                    "battery_charge_kw": [0.0] * 24,
                    "battery_discharge_kw": [0.0] * 24,
                    "soc_kwh": [9.0] * 24,
                },
                "standing_loss_per_hour": 1.0,
            }
        )
    with pytest.raises(ValueError):
        evaluate_dispatch_schedule(
            {
                "scenario": base,
                "schedule": {
                    "grid_import_kw": [0.0] * 24,
                    "grid_export_kw": [0.0] * 24,
                    "battery_charge_kw": [0.0] * 24,
                    "battery_discharge_kw": [0.0] * 24,
                    "soc_kwh": [9.0] * 24,
                },
                "cyclic_mode": "invalid",
            }
        )
    with pytest.raises(ValueError):
        decompose_convention_deltas("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        compare_ems_tool_results("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        compare_ems_tool_results({})
    with pytest.raises(ValueError):
        compare_ems_tool_results({"scenario": base, "external_schedules": []})
    with pytest.raises(ValueError):
        compare_ems_tool_results({"scenario": base, "external_schedules": {"x": {}}})


def test_benchmark_runner_script_smoke() -> None:
    """Smoke-test the CLI benchmark runner module without the 8,760h case."""
    from scripts.run_ems_tool_benchmark import format_markdown, run_benchmark

    scenarios = build_reference_scenarios()
    assert set(scenarios.keys()) == {
        "reference_office_24h",
        "weekly_tou_high_pv_168h",
        "peak_demand_negative_epex_24h",
    }
    annual = build_annual_rs1_8760h_scenario()
    assert annual["horizon_steps"] == 8760

    reports = run_benchmark(include_annual=False)
    assert set(reports.keys()) == set(scenarios.keys())
    md = format_markdown(reports)
    assert "reference_office_24h" in md
    assert "weekly_tou_high_pv_168h" in md
    assert "peak_demand_negative_epex_24h" in md
