"""Equivalence, progress, cancellation, and registry tests for local engines (#31)."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from app.services.calculations.costs import (
    calc_annual_opex,
    calc_capex,
    calc_lcoe,
    calc_npv,
    calc_simple_payback,
)
from app.services.calculations.demand_cooling import generate_cooling_profile
from app.services.calculations.demand_dhw import generate_dhw_profile
from app.services.calculations.demand_electricity import generate_electricity_profile
from app.services.calculations.demand_emobility import generate_emobility_profile
from app.services.calculations.demand_heating import generate_heating_profile
from app.services.calculations.forecast_demand import (
    forecast_demand_24h,
    forecast_demand_degree_day,
)
from app.services.calculations.forecast_eda import calculate_forecast_eda
from app.services.calculations.forecast_pv import forecast_pv, forecast_pv_168h
from app.services.calculations.outdoor_temperature import generate_temperature_profile
from app.services.calculations.sizing import (
    recommend_battery,
    recommend_ev_chargers,
    recommend_heat_pump,
    recommend_solar_pv,
)
from app.services.calculations.troef_building_kpis import TroefKpiResult, compute_kpis
from app.services.calculations.troef_building_solver import (
    TroefSolverInput,
    solve_building_day,
    solve_building_year,
)
from app.services.calculations.troef_lec_kpis import compute_lec_kpis
from app.services.calculations.troef_lec_profile import (
    LECBuildingProfileInput,
    build_lec_profile,
)
from app.services.calculations.troef_lec_solver import (
    LECTopologyRow,
    solve_lec_dispatch,
)
from app.services.local_engines import (
    TERMINAL_STATUSES,
    CancellationToken,
    EngineDescriptor,
    EngineNotFoundError,
    EngineProgressEvent,
    EngineRunRequest,
    EngineRunResult,
    EngineValidationError,
    LocalEngineJobRunner,
    LocalEngineProtocol,
    LocalEngineRegistry,
    LocalForecastingEngine,
    LocalOptimisationEngine,
    LocalSimulationEngine,
    build_default_local_engine_registry,
    get_default_local_engine_registry,
    normalize_capability,
)

# ---------------------------------------------------------------------------
# Sample realistic fixtures
# ---------------------------------------------------------------------------


def _sample_troef_inputs(hours: int = 168) -> dict[str, Any]:
    demand = [round(3.0 + (h % 24) * 0.4, 3) for h in range(hours)]
    pv = [round(max(0.0, 12.0 - abs((h % 24) - 12) * 2.0), 3) for h in range(hours)]
    prices_import = [0.28 if 7 <= (h % 24) <= 21 else 0.16 for h in range(hours)]
    prices_export = [0.09 if 10 <= (h % 24) <= 16 else 0.05 for h in range(hours)]
    return {
        "demand": demand,
        "pv": pv,
        "prices_import": prices_import,
        "prices_export": prices_export,
        "bat_cap": 20.0,
        "bat_lim_rate": 5.0,
        "bat_ch_eff": 0.94,
        "bat_disch_eff": 0.93,
        "soc_max": 0.9,
        "soc_min": 0.1,
        "soc_last": 0.5,
        "bat_cycle": 300,
        "sim_power_contract": 25.0,
    }


def _sample_lec_inputs(hours: int = 48) -> dict[str, Any]:
    buildings = [
        {
            "building_id": 1,
            "building_name": "Office North",
            "demand_kw": [round(4.0 + (h % 24) * 0.35, 3) for h in range(hours)],
            "pv_kw": [
                round(max(0.0, 10.0 - abs((h % 24) - 12) * 1.8), 3)
                for h in range(hours)
            ],
        },
        {
            "building_id": 2,
            "building_name": "Residential Block A",
            "demand_kw": [round(2.5 + ((h + 6) % 24) * 0.25, 3) for h in range(hours)],
            "pv_kw": [
                round(max(0.0, 6.0 - abs((h % 24) - 12) * 1.1), 3) for h in range(hours)
            ],
        },
        {
            "building_id": 3,
            "building_name": "Lab Annex",
            "demand_kw": [round(6.0 + (h % 12) * 0.5, 3) for h in range(hours)],
            "pv_kw": [
                round(max(0.0, 8.0 - abs((h % 24) - 13) * 1.5), 3) for h in range(hours)
            ],
        },
    ]
    topology = [
        {
            "bus": 1,
            "name": "Office North",
            "ps_limit_kw": 18.0,
            "ph_limit_kw": 10.0,
            "soc_ini_pct": 50.0,
            "soc_max_pct": 90.0,
            "soc_min_pct": 10.0,
            "pess_limit_kw": 5.0,
            "battery_capacity_kwh": 20.0,
            "e_cycle": 2.0,
            "pess_ramp_kw": 4.0,
            "eff_ch_pct": 95.0,
            "eff_dis_pct": 95.0,
        },
        {
            "bus": 2,
            "name": "Residential Block A",
            "ps_limit_kw": 18.0,
            "ph_limit_kw": 8.0,
            "soc_ini_pct": 45.0,
            "soc_max_pct": 90.0,
            "soc_min_pct": 15.0,
            "pess_limit_kw": 3.0,
            "battery_capacity_kwh": 12.0,
            "e_cycle": 2.0,
            "pess_ramp_kw": 2.5,
            "eff_ch_pct": 94.0,
            "eff_dis_pct": 94.0,
        },
        {
            "bus": 3,
            "name": "Lab Annex",
            "ps_limit_kw": 18.0,
            "ph_limit_kw": 12.0,
            "soc_ini_pct": 55.0,
            "soc_max_pct": 95.0,
            "soc_min_pct": 10.0,
            "pess_limit_kw": 6.0,
            "battery_capacity_kwh": 25.0,
            "e_cycle": 2.5,
            "pess_ramp_kw": 5.0,
            "eff_ch_pct": 96.0,
            "eff_dis_pct": 95.0,
        },
    ]
    return {
        "buildings": buildings,
        "topology": topology,
        "horizon_hours": hours,
        "prices_eur_kwh": [0.25 if 8 <= (h % 24) <= 20 else 0.14 for h in range(hours)],
        "co2_factor_kg_kwh": [0.35 + 0.05 * ((h % 24) / 24.0) for h in range(hours)],
        "ps_limit_scale": 0.95,
        "pv_scale": 1.05,
        "pd_scale": 1.0,
        "ec_scale": 1.0,
        "pess_limit_scale": 1.0,
        "pess_ramp_scale": 1.0,
        "ratio_bess_used": 0.9,
    }


def _sample_eda_rows(count: int = 72) -> list[dict[str, Any]]:
    start = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
    rows: list[dict[str, Any]] = []
    for i in range(count):
        ts = (start + timedelta(hours=i)).isoformat()
        rows.append(
            {
                "timestamp": ts,
                "load_kw": round(10.0 + 4.0 * ((i % 24) / 24.0), 3),
                "temp_c": round(5.0 + 3.0 * ((i % 24) / 24.0), 2),
            }
        )
    return rows


def _assert_monotonic_progress(
    events: list[EngineProgressEvent],
    *,
    expected_stages: list[str],
) -> None:
    assert [e.stage for e in events] == expected_stages
    assert events[0].percent == 0.0
    assert events[-1].percent == 100.0
    assert events[-1].status == "completed"
    for prev, curr in zip(events, events[1:], strict=False):
        assert 0.0 <= prev.percent <= 100.0
        assert 0.0 <= curr.percent <= 100.0
        assert prev.percent <= curr.percent


# ---------------------------------------------------------------------------
# 1. Numerical & structural equivalence tests (ALL THREE ENGINES)
# ---------------------------------------------------------------------------


async def test_simulation_engine_troef_year_matches_direct_calculation() -> None:
    """LocalSimulationEngine (troef_building_year) matches solve_building_year + compute_kpis."""
    inputs = _sample_troef_inputs(hours=168)
    direct_input = TroefSolverInput(**inputs)
    direct_dispatch = solve_building_year(direct_input)
    direct_kpis = compute_kpis(
        pv=direct_input.pv,
        p_export=direct_dispatch.p_export,
        demand=np.asarray(direct_input.demand, dtype=float),
        p_import=direct_dispatch.p_import,
        bat_cap=direct_input.bat_cap,
        b_charge=direct_dispatch.b_charge,
        prices_import=direct_input.prices_import,
        prices_export=direct_input.prices_export,
    )
    assert isinstance(direct_kpis, TroefKpiResult)

    runner = LocalEngineJobRunner()
    engine = LocalSimulationEngine()
    events: list[EngineProgressEvent] = []

    result = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="simulation",
            algorithm="troef_building_year",
            inputs=inputs,
        ),
        progress_cb=events.append,
    )

    assert result.status == "completed"
    assert result.kpis == asdict(direct_kpis)
    assert result.series == {
        "p_import": direct_dispatch.p_import,
        "p_export": direct_dispatch.p_export,
        "b_charge": direct_dispatch.b_charge,
        "b_discharge": direct_dispatch.b_discharge,
        "soc": direct_dispatch.soc,
    }
    assert result.outputs == {"dispatch": result.series, "kpis": result.kpis}
    _assert_monotonic_progress(
        events,
        expected_stages=[
            "queued",
            "validating",
            "building_profiles",
            "solving_dispatch",
            "computing_kpis",
            "completed",
        ],
    )


async def test_simulation_engine_troef_day_matches_direct_calculation() -> None:
    """LocalSimulationEngine (troef_building_day) matches solve_building_day + compute_kpis."""
    inputs = _sample_troef_inputs(hours=96)
    day_index = 2
    direct_input = TroefSolverInput(**inputs)
    direct_dispatch = solve_building_day(direct_input, day_index)
    start, end = day_index * 24, (day_index + 1) * 24
    direct_kpis = compute_kpis(
        pv=direct_input.pv[start:end],
        p_export=direct_dispatch.p_export,
        demand=np.asarray(direct_input.demand[start:end], dtype=float),
        p_import=direct_dispatch.p_import,
        bat_cap=direct_input.bat_cap,
        b_charge=direct_dispatch.b_charge,
        prices_import=direct_input.prices_import[start:end],
        prices_export=direct_input.prices_export[start:end],
    )
    assert isinstance(direct_kpis, TroefKpiResult)

    runner = LocalEngineJobRunner()
    result = await runner.run_job(
        LocalSimulationEngine(),
        EngineRunRequest(
            capability="simulation",
            algorithm="troef_building_day",
            inputs={**inputs, "day_index": day_index},
        ),
    )

    assert result.status == "completed"
    assert result.kpis == asdict(direct_kpis)
    assert result.series["p_import"] == direct_dispatch.p_import
    assert result.series["p_export"] == direct_dispatch.p_export
    assert result.series["b_charge"] == direct_dispatch.b_charge
    assert result.series["b_discharge"] == direct_dispatch.b_discharge
    assert result.series["soc"] == direct_dispatch.soc


async def test_simulation_engine_demand_profiles_matches_direct_calculations() -> None:
    """LocalSimulationEngine (demand_profiles) matches individual demand generators."""
    building_type = "office"
    floor_area_m2 = 1200.0
    country = "NL"
    num_chargers = 4
    charger_kw = 11.0
    utilization = 0.35

    temps = generate_temperature_profile(country)
    elec = generate_electricity_profile(building_type, floor_area_m2)
    heat = generate_heating_profile(
        temps, building_type, floor_area_m2, country=country
    )
    cool = generate_cooling_profile(temps, building_type, floor_area_m2)
    dhw = generate_dhw_profile(building_type, floor_area_m2)
    emob = generate_emobility_profile(num_chargers, charger_kw, utilization)

    runner = LocalEngineJobRunner()
    result = await runner.run_job(
        LocalSimulationEngine(),
        EngineRunRequest(
            capability="simulation",
            algorithm="demand_profiles",
            inputs={
                "building_type": building_type,
                "floor_area_m2": floor_area_m2,
                "country": country,
                "num_chargers": num_chargers,
                "charger_kw": charger_kw,
                "utilization": utilization,
            },
        ),
    )

    assert result.status == "completed"
    assert result.series["temps_c"] == temps
    assert result.series["electricity_kwh"] == elec
    assert result.series["heating_kwh"] == heat
    assert result.series["cooling_kwh"] == cool
    assert result.series["dhw_kwh"] == dhw
    assert result.series["emobility_kwh"] == emob
    assert result.kpis["annual_electricity_kwh"] == round(sum(elec), 2)
    assert result.kpis["annual_heating_kwh"] == round(sum(heat), 2)
    assert result.kpis["annual_cooling_kwh"] == round(sum(cool), 2)
    assert result.kpis["annual_dhw_kwh"] == round(sum(dhw), 2)
    assert result.kpis["annual_emobility_kwh"] == round(sum(emob), 2)


async def test_optimisation_engine_lec_dispatch_matches_direct_calculation() -> None:
    """LocalOptimisationEngine (troef_lec_dispatch) matches solve_lec_dispatch + compute_lec_kpis."""
    inputs = _sample_lec_inputs(hours=48)
    direct_buildings = [LECBuildingProfileInput(**b) for b in inputs["buildings"]]
    direct_topology = [LECTopologyRow(**t) for t in inputs["topology"]]
    direct_profile = build_lec_profile(
        direct_buildings,
        horizon_hours=inputs["horizon_hours"],
        prices_eur_kwh=inputs["prices_eur_kwh"],
        co2_factor_kg_kwh=inputs["co2_factor_kg_kwh"],
    )
    direct_dispatch = solve_lec_dispatch(
        direct_profile,
        direct_topology,
        ps_limit_scale=inputs["ps_limit_scale"],
        pv_scale=inputs["pv_scale"],
        pd_scale=inputs["pd_scale"],
        ec_scale=inputs["ec_scale"],
        pess_limit_scale=inputs["pess_limit_scale"],
        pess_ramp_scale=inputs["pess_ramp_scale"],
        ratio_bess_used=inputs["ratio_bess_used"],
    )
    direct_kpis = compute_lec_kpis(direct_dispatch)

    runner = LocalEngineJobRunner()
    engine = LocalOptimisationEngine()
    events: list[EngineProgressEvent] = []

    result = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="optimisation",
            algorithm="troef_lec_dispatch",
            inputs=inputs,
        ),
        progress_cb=events.append,
    )

    assert result.status == "completed"
    assert result.kpis == direct_kpis
    assert result.outputs["dispatch"] == asdict(direct_dispatch)
    assert result.series["ps_imp"] == direct_dispatch.ps_imp
    assert result.series["ps_exp"] == direct_dispatch.ps_exp
    assert result.series["lec_pv_actual"] == direct_dispatch.lec_pv_actual
    assert result.series["lec_pd_actual"] == direct_dispatch.lec_pd_actual
    assert result.series["soc_by_bus"] == direct_dispatch.soc_by_bus
    _assert_monotonic_progress(
        events,
        expected_stages=[
            "queued",
            "validating",
            "preparing_lec",
            "optimising_dispatch",
            "computing_kpis",
            "completed",
        ],
    )


async def test_optimisation_engine_asset_sizing_matches_direct_calculation() -> None:
    """LocalOptimisationEngine (asset_sizing) matches sizing.py and costs.py directly."""
    inputs: dict[str, Any] = {
        "annual_electricity_kwh": 65000.0,
        "peak_demand_kw": 28.0,
        "peak_heating_kw": 42.0,
        "floor_area_m2": 1500.0,
        "roof_area_m2": 320.0,
        "building_type": "office",
        "discount_rate": 0.05,
        "lifetime_years": 20,
        "electricity_price_eur_kwh": 0.24,
        "solar_yield_kwh_kwp": 950.0,
    }
    pv_kwp = recommend_solar_pv(
        inputs["annual_electricity_kwh"], roof_area_m2=inputs["roof_area_m2"]
    )
    bat_kwh = recommend_battery(inputs["peak_demand_kw"], pv_kwp)
    hp_kw = recommend_heat_pump(
        inputs["peak_heating_kw"], building_type=inputs["building_type"]
    )
    ev_n = recommend_ev_chargers(inputs["floor_area_m2"], inputs["building_type"])

    pv_energy = pv_kwp * inputs["solar_yield_kwh_kwp"]
    pv_capex = calc_capex("solar_pv", pv_kwp)
    pv_opex = calc_annual_opex("solar_pv", pv_kwp)
    pv_lcoe = calc_lcoe(
        "solar_pv", pv_kwp, pv_energy, discount_rate=inputs["discount_rate"]
    )
    pv_savings = pv_energy * inputs["electricity_price_eur_kwh"]
    pv_npv = calc_npv(
        pv_capex,
        pv_savings,
        pv_opex,
        discount_rate=inputs["discount_rate"],
        lifetime_years=inputs["lifetime_years"],
    )
    pv_payback = calc_simple_payback(pv_capex, pv_savings, pv_opex)

    runner = LocalEngineJobRunner()
    result = await runner.run_job(
        LocalOptimisationEngine(),
        EngineRunRequest(
            capability="optimisation",
            algorithm="asset_sizing",
            inputs=inputs,
        ),
    )

    assert result.status == "completed"
    assert result.kpis["solar_pv_kwp"] == pv_kwp
    assert result.kpis["battery_kwh"] == bat_kwh
    assert result.kpis["heat_pump_kw"] == hp_kw
    assert result.kpis["ev_chargers"] == ev_n
    assert result.kpis["solar_pv_capex_eur"] == pv_capex
    assert result.kpis["solar_pv_annual_opex_eur"] == pv_opex
    assert result.kpis["solar_pv_lcoe_eur_kwh"] == pv_lcoe
    assert result.kpis["solar_pv_npv_eur"] == pv_npv
    assert result.kpis["solar_pv_payback_years"] == pv_payback
    assert result.kpis["total_capex_eur"] == (
        pv_capex
        + calc_capex("battery", bat_kwh)
        + calc_capex("heat_pump", hp_kw)
        + calc_capex("ev_charger", float(ev_n))
    )


async def test_forecasting_engine_demand_degree_day_matches_direct_calculation() -> (
    None
):
    """LocalForecastingEngine (demand_degree_day) matches forecast_demand_degree_day."""
    temps = generate_temperature_profile("NL")
    direct = forecast_demand_degree_day("office", 1800.0, "NL", temps)

    runner = LocalEngineJobRunner()
    engine = LocalForecastingEngine()
    events: list[EngineProgressEvent] = []

    result = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="forecasting",
            algorithm="demand_degree_day",
            inputs={
                "building_type": "office",
                "floor_area_m2": 1800.0,
                "country": "NL",
                "hourly_temps": temps,
            },
        ),
        progress_cb=events.append,
    )

    assert result.status == "completed"
    assert result.outputs == direct
    assert result.kpis["annual_heating_kwh"] == direct["annual_heating_kwh"]
    assert result.kpis["annual_cooling_kwh"] == direct["annual_cooling_kwh"]
    assert result.kpis["annual_electricity_kwh"] == direct["annual_electricity_kwh"]
    assert result.series["hourly_heating_kwh"] == direct["hourly_heating_kwh"]
    assert result.series["hourly_cooling_kwh"] == direct["hourly_cooling_kwh"]
    assert result.series["hourly_electricity_kwh"] == direct["hourly_electricity_kwh"]
    _assert_monotonic_progress(
        events,
        expected_stages=[
            "queued",
            "validating",
            "preparing_features",
            "generating_forecast",
            "summarising_metrics",
            "completed",
        ],
    )


async def test_forecasting_engine_demand_24h_pv_and_eda_match_direct_calculations() -> (
    None
):
    """LocalForecastingEngine matches forecast_demand_24h, forecast_pv, forecast_pv_168h, and EDA."""
    runner = LocalEngineJobRunner()
    engine = LocalForecastingEngine()

    # demand_24h
    temps_24 = [4.0 + (h % 12) * 0.8 for h in range(24)]
    direct_24h = forecast_demand_24h("office", 900.0, "BE", temps_24, day_of_week=6)
    res_24h = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="forecasting",
            algorithm="demand_24h",
            inputs={
                "building_type": "office",
                "floor_area_m2": 900.0,
                "country": "BE",
                "forecast_temps": temps_24,
                "day_of_week": 6,
            },
        ),
    )
    assert res_24h.status == "completed"
    assert res_24h.outputs == direct_24h
    assert res_24h.series["total_kwh"] == direct_24h["total_kwh"]

    # pv_annual
    direct_pv = forecast_pv(15.0, 51.44, "NL", tilt=35.0, azimuth=175.0)
    res_pv = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="forecasting",
            algorithm="pv_annual",
            inputs={
                "capacity_kw": 15.0,
                "latitude": 51.44,
                "country": "NL",
                "tilt": 35.0,
                "azimuth": 175.0,
            },
        ),
    )
    assert res_pv.status == "completed"
    assert res_pv.outputs == direct_pv
    assert res_pv.kpis["annual_kwh"] == direct_pv["annual_kwh"]
    assert res_pv.series["hourly_kwh_p50"] == direct_pv["hourly_kwh_p50"]

    # pv_168h
    direct_pv_168 = forecast_pv_168h(
        15.0, 51.44, "NL", start_hour=240, tilt=35.0, azimuth=175.0
    )
    res_pv_168 = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="forecasting",
            algorithm="pv_168h",
            inputs={
                "capacity_kw": 15.0,
                "latitude": 51.44,
                "country": "NL",
                "start_hour": 240,
                "tilt": 35.0,
                "azimuth": 175.0,
            },
        ),
    )
    assert res_pv_168.status == "completed"
    assert res_pv_168.outputs == direct_pv_168
    assert res_pv_168.series["p50"] == direct_pv_168["p50"]

    # forecast_eda
    eda_rows = _sample_eda_rows(count=72)
    direct_eda = calculate_forecast_eda(eda_rows, "load_kw", "timestamp")
    res_eda = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="forecasting",
            algorithm="forecast_eda",
            inputs={
                "data": eda_rows,
                "target_column": "load_kw",
                "timestamp_column": "timestamp",
            },
        ),
    )
    assert res_eda.status == "completed"
    assert res_eda.outputs == direct_eda
    assert res_eda.kpis["row_count"] == direct_eda["row_count"]


# ---------------------------------------------------------------------------
# 2. Progress, mid-run cancel, pre-cancel, failure, and terminal immutability
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("engine_cls", "request_obj", "cancel_stage", "skipped_stages"),
    [
        (
            LocalSimulationEngine,
            EngineRunRequest(
                capability="simulation",
                algorithm="troef_building_year",
                inputs=_sample_troef_inputs(hours=48),
            ),
            "building_profiles",
            {"solving_dispatch", "computing_kpis", "completed"},
        ),
        (
            LocalOptimisationEngine,
            EngineRunRequest(
                capability="optimisation",
                algorithm="troef_lec_dispatch",
                inputs=_sample_lec_inputs(hours=24),
            ),
            "preparing_lec",
            {"optimising_dispatch", "computing_kpis", "completed"},
        ),
        (
            LocalForecastingEngine,
            EngineRunRequest(
                capability="forecasting",
                algorithm="pv_168h",
                inputs={"capacity_kw": 10.0, "latitude": 52.0, "country": "NL"},
            ),
            "preparing_features",
            {"generating_forecast", "summarising_metrics", "completed"},
        ),
    ],
)
async def test_mid_run_cancellation_stops_downstream_stages_for_all_engines(
    engine_cls: type[LocalSimulationEngine]
    | type[LocalOptimisationEngine]
    | type[LocalForecastingEngine],
    request_obj: EngineRunRequest,
    cancel_stage: str,
    skipped_stages: set[str],
) -> None:
    """Mid-run cancel via progress callback halts before downstream stages execute."""
    runner = LocalEngineJobRunner()
    engine = engine_cls()
    seen_stages: list[str] = []

    def _on_progress(event: EngineProgressEvent) -> None:
        seen_stages.append(event.stage)
        if event.stage == cancel_stage:
            assert (
                runner.cancel(event.job_id, reason=f"Cancelled at {cancel_stage}")
                is True
            )

    result = await runner.run_job(engine, request_obj, progress_cb=_on_progress)

    assert result.status == "cancelled"
    assert result.error == f"Cancelled at {cancel_stage}"
    assert runner.get_status(result.job_id) == "cancelled"
    assert skipped_stages.isdisjoint(set(seen_stages))
    assert seen_stages[-1] == "cancelled"

    # Late cancel on already-cancelled terminal job is idempotent (returns False)
    assert runner.cancel(result.job_id, reason="late cancel") is False
    assert runner.get_status(result.job_id) == "cancelled"


@pytest.mark.parametrize(
    ("engine_cls", "request_obj"),
    [
        (
            LocalSimulationEngine,
            EngineRunRequest(
                capability="simulation",
                algorithm="troef_building_year",
                inputs=_sample_troef_inputs(hours=24),
            ),
        ),
        (
            LocalOptimisationEngine,
            EngineRunRequest(
                capability="optimisation",
                algorithm="troef_lec_dispatch",
                inputs=_sample_lec_inputs(hours=24),
            ),
        ),
        (
            LocalForecastingEngine,
            EngineRunRequest(
                capability="forecasting",
                algorithm="demand_24h",
                inputs={
                    "building_type": "office",
                    "floor_area_m2": 500.0,
                    "country": "NL",
                    "forecast_temps": [8.0] * 24,
                },
            ),
        ),
    ],
)
async def test_pre_cancelled_token_prevents_execution_for_all_engines(
    engine_cls: type[LocalSimulationEngine]
    | type[LocalOptimisationEngine]
    | type[LocalForecastingEngine],
    request_obj: EngineRunRequest,
) -> None:
    """Pre-cancelled token skips all engine stages and transitions straight to cancelled."""
    runner = LocalEngineJobRunner()
    token = CancellationToken()
    token.cancel("Cancelled before start")

    result = await runner.run_job(engine_cls(), request_obj, cancel_token=token)

    assert result.status == "cancelled"
    assert result.error == "Cancelled before start"
    events = runner.get_progress_events(result.job_id)
    assert [e.stage for e in events] == ["queued", "cancelled"]
    assert runner.get_status(result.job_id) == "cancelled"


@pytest.mark.parametrize(
    ("engine_cls", "bad_request", "expected_error_fragment"),
    [
        (
            LocalSimulationEngine,
            EngineRunRequest(
                capability="simulation",
                algorithm="troef_building_year",
                inputs={"demand": [1.0, 2.0], "pv": [1.0]},
            ),
            "equal length",
        ),
        (
            LocalSimulationEngine,
            EngineRunRequest(
                capability="simulation",
                algorithm="unknown_sim_algo",
                inputs={},
            ),
            "Unsupported simulation algorithm",
        ),
        (
            LocalOptimisationEngine,
            EngineRunRequest(
                capability="optimisation",
                algorithm="troef_lec_dispatch",
                inputs={"buildings": [], "topology": []},
            ),
            "non-empty list",
        ),
        (
            LocalOptimisationEngine,
            EngineRunRequest(
                capability="optimisation",
                algorithm="asset_sizing",
                inputs={
                    "annual_electricity_kwh": -10.0,
                    "peak_demand_kw": 5.0,
                    "floor_area_m2": 100.0,
                },
            ),
            "must be > 0",
        ),
        (
            LocalForecastingEngine,
            EngineRunRequest(
                capability="forecasting",
                algorithm="pv_annual",
                inputs={"capacity_kw": 10.0, "latitude": 120.0, "country": "NL"},
            ),
            "<= 90.0",
        ),
        (
            LocalForecastingEngine,
            EngineRunRequest(
                capability="forecasting",
                algorithm="forecast_eda",
                inputs={"data": []},
            ),
            "non-empty list",
        ),
    ],
)
async def test_invalid_inputs_yield_structured_failed_status_for_all_engines(
    engine_cls: type[LocalSimulationEngine]
    | type[LocalOptimisationEngine]
    | type[LocalForecastingEngine],
    bad_request: EngineRunRequest,
    expected_error_fragment: str,
) -> None:
    """Invalid inputs fail cleanly with status='failed', error text, and ignore late cancel."""
    runner = LocalEngineJobRunner()
    result = await runner.run_job(engine_cls(), bad_request)

    assert result.status == "failed"
    assert result.error is not None
    assert expected_error_fragment in result.error
    assert runner.get_status(result.job_id) == "failed"
    assert runner.get_result(result.job_id) == result
    assert runner.get_progress_events(result.job_id)[-1].status == "failed"

    # Terminal failed job must ignore late cancel
    assert runner.cancel(result.job_id, reason="too late") is False
    assert runner.get_status(result.job_id) == "failed"
    stored = runner.get_result(result.job_id)
    assert stored is not None and stored.status == "failed"


async def test_completed_job_ignores_late_cancel() -> None:
    """Calling cancel() on a completed job returns False and preserves completed status."""
    runner = LocalEngineJobRunner()
    result = await runner.run_job(
        LocalSimulationEngine(),
        EngineRunRequest(
            capability="simulation",
            algorithm="troef_building_year",
            inputs=_sample_troef_inputs(hours=24),
        ),
    )

    assert result.status == "completed"
    assert runner.cancel(result.job_id, reason="late cancel attempt") is False
    assert runner.get_status(result.job_id) == "completed"
    stored = runner.get_result(result.job_id)
    assert stored is not None and stored.status == "completed"


# ---------------------------------------------------------------------------
# 3. Registry, concurrency, and contract boundary tests
# ---------------------------------------------------------------------------


async def test_registry_discovery_dispatch_and_error_handling() -> None:
    """Default registry exposes all 3 capabilities and fails cleanly on unknowns."""
    registry = build_default_local_engine_registry()

    assert registry.list_capabilities() == ["forecasting", "optimisation", "simulation"]
    descriptors = registry.list_engines()
    assert len(descriptors) == 3
    assert all(isinstance(d, EngineDescriptor) for d in descriptors)

    for cap in ("simulation", "optimisation", "forecasting"):
        engine = registry.get_by_capability(cap)
        assert isinstance(engine, LocalEngineProtocol)
        assert len(registry.list_engines(capability=cap)) == 1

    # US spelling normalization aligns with PR #106 ProviderServiceKind.OPTIMIZATION
    assert normalize_capability("optimization") == "optimisation"
    opt_engine = registry.get_by_capability("optimization")
    assert opt_engine.describe().capability == "optimisation"
    us_request = EngineRunRequest.model_validate(
        {
            "capability": "optimization",
            "algorithm": "asset_sizing",
            "inputs": {
                "annual_electricity_kwh": 20000.0,
                "peak_demand_kw": 10.0,
                "floor_area_m2": 400.0,
            },
        }
    )
    assert us_request.capability == "optimisation"
    us_result = await registry.run(us_request)
    assert us_result.status == "completed"
    assert registry.get_job_status(us_result.job_id) == "completed"
    assert registry.get_job_result(us_result.job_id) == us_result
    assert registry.get_job_progress(us_result.job_id)[-1].percent == 100.0

    # Unknown engine / capability fails cleanly
    with pytest.raises(EngineNotFoundError):
        registry.get("nonexistent-engine")
    with pytest.raises(EngineNotFoundError):
        registry.get_by_capability("unknown_capability")
    with pytest.raises(EngineNotFoundError):
        registry.resolve(
            EngineRunRequest(
                capability="simulation",
                algorithm="troef_building_year",
                engine_id="missing-engine",
            )
        )
    with pytest.raises(ValidationError):
        EngineRunRequest.model_validate(
            {"capability": "teleportation", "algorithm": "foo"}
        )

    # Duplicate register / replace / unregister lifecycle
    with pytest.raises(EngineValidationError):
        registry.register(LocalSimulationEngine())
    registry.register(LocalSimulationEngine(), replace=True)
    registry.unregister(LocalSimulationEngine.ENGINE_ID)
    with pytest.raises(EngineNotFoundError):
        registry.unregister(LocalSimulationEngine.ENGINE_ID)
    with pytest.raises(EngineNotFoundError):
        registry.get_by_capability("simulation")

    # Singleton accessor returns populated registry
    default_reg = get_default_local_engine_registry()
    assert default_reg.list_capabilities() == [
        "forecasting",
        "optimisation",
        "simulation",
    ]


async def test_concurrent_jobs_have_isolated_progress_and_cancellation() -> None:
    """Cancelling one concurrent job leaves sibling jobs unaffected with isolated events."""
    registry = build_default_local_engine_registry()
    sim_events: list[EngineProgressEvent] = []
    opt_events: list[EngineProgressEvent] = []
    fcst_events: list[EngineProgressEvent] = []

    async def _opt_cb(event: EngineProgressEvent) -> None:
        opt_events.append(event)
        if event.stage == "preparing_lec":
            registry.cancel(event.job_id, reason="User cancelled LEC job")

    sim_job_id = registry.submit(
        EngineRunRequest(
            capability="simulation",
            algorithm="troef_building_year",
            inputs=_sample_troef_inputs(hours=48),
        ),
        progress_cb=sim_events.append,
    )
    opt_job_id = registry.submit(
        EngineRunRequest(
            capability="optimisation",
            algorithm="troef_lec_dispatch",
            inputs=_sample_lec_inputs(hours=24),
        ),
        progress_cb=_opt_cb,
    )
    fcst_job_id = registry.submit(
        EngineRunRequest(
            capability="forecasting",
            algorithm="pv_168h",
            inputs={"capacity_kw": 12.0, "latitude": 52.1, "country": "NL"},
        ),
        progress_cb=fcst_events.append,
    )

    assert len({sim_job_id, opt_job_id, fcst_job_id}) == 3

    sim_res, opt_res, fcst_res = await asyncio.gather(
        registry.wait(sim_job_id),
        registry.wait(opt_job_id),
        registry.wait(fcst_job_id),
    )

    assert sim_res.status == "completed"
    assert opt_res.status == "cancelled"
    assert fcst_res.status == "completed"

    assert all(e.job_id == sim_job_id for e in sim_events)
    assert all(e.job_id == opt_job_id for e in opt_events)
    assert all(e.job_id == fcst_job_id for e in fcst_events)
    assert "optimising_dispatch" not in [e.stage for e in opt_events]
    assert sim_events[-1].percent == 100.0
    assert fcst_events[-1].percent == 100.0
    assert set(registry.runner.list_jobs()) == {sim_job_id, opt_job_id, fcst_job_id}


async def test_contract_validation_and_runner_edge_cases() -> None:
    """Verify Pydantic bounds, duplicate job_id rejection, and unknown job lookup."""
    with pytest.raises(ValidationError):
        EngineProgressEvent(
            job_id="j1",
            engine_id="e1",
            capability="simulation",
            stage="running",
            percent=101.0,
            status="running",
        )
    with pytest.raises(ValidationError):
        EngineProgressEvent(
            job_id="j1",
            engine_id="e1",
            capability="simulation",
            stage="running",
            percent=float("nan"),
            status="running",
        )

    t0 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 10, 0, 3, tzinfo=UTC)
    res = EngineRunResult(
        job_id="j1",
        engine_id="e1",
        capability="simulation",
        algorithm="troef_building_year",
        status="completed",
        started_at=t0,
        finished_at=t1,
    )
    assert res.duration_seconds == 3.0

    runner = LocalEngineJobRunner()
    with pytest.raises(EngineNotFoundError):
        runner.cancel("unknown-job")
    with pytest.raises(EngineNotFoundError):
        runner.get_status("unknown-job")

    req = EngineRunRequest(
        job_id="fixed-job-id",
        capability="simulation",
        algorithm="troef_building_year",
        inputs=_sample_troef_inputs(hours=24),
    )
    first = await runner.run_job(LocalSimulationEngine(), req)
    assert first.job_id == "fixed-job-id"
    assert first.status == "completed"

    with pytest.raises(EngineValidationError, match="already exists"):
        runner.submit(LocalSimulationEngine(), req)

    # Mismatched capability on direct runner call fails cleanly
    mismatch = await runner.run_job(
        LocalSimulationEngine(),
        EngineRunRequest(
            capability="forecasting",
            algorithm="pv_annual",
            inputs={"capacity_kw": 10.0, "latitude": 52.0},
        ),
    )
    assert mismatch.status == "failed"
    assert mismatch.error is not None and "handles 'simulation'" in mismatch.error

    # Non-protocol registration fails cleanly
    reg = LocalEngineRegistry()
    with pytest.raises(EngineValidationError):
        reg.register(object())  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 4. Concurrency race, callback visibility, subscriber isolation & submit()
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("outcome", "engine_cls", "request_obj"),
    [
        (
            "completed",
            LocalSimulationEngine,
            EngineRunRequest(
                capability="simulation",
                algorithm="troef_building_year",
                inputs=_sample_troef_inputs(hours=24),
            ),
        ),
        (
            "completed",
            LocalOptimisationEngine,
            EngineRunRequest(
                capability="optimisation",
                algorithm="troef_lec_dispatch",
                inputs=_sample_lec_inputs(hours=24),
            ),
        ),
        (
            "completed",
            LocalForecastingEngine,
            EngineRunRequest(
                capability="forecasting",
                algorithm="pv_168h",
                inputs={"capacity_kw": 10.0, "latitude": 52.0, "country": "NL"},
            ),
        ),
        (
            "cancelled",
            LocalSimulationEngine,
            EngineRunRequest(
                capability="simulation",
                algorithm="troef_building_year",
                inputs=_sample_troef_inputs(hours=24),
            ),
        ),
        (
            "failed",
            LocalSimulationEngine,
            EngineRunRequest(
                capability="simulation",
                algorithm="troef_building_year",
                inputs={"demand": [1.0, 2.0], "pv": [1.0]},
            ),
        ),
    ],
)
async def test_polling_terminal_status_always_observes_non_none_result(
    outcome: str,
    engine_cls: type[LocalSimulationEngine]
    | type[LocalOptimisationEngine]
    | type[LocalForecastingEngine],
    request_obj: EngineRunRequest,
) -> None:
    """Polling until status in TERMINAL_STATUSES never observes get_result() == None."""
    runner = LocalEngineJobRunner()
    engine = engine_cls()

    async def _progress_cb(event: EngineProgressEvent) -> None:
        if outcome == "cancelled" and event.stage == "validating":
            runner.cancel(event.job_id, reason="Polling race cancel")
        # Yield during callback delivery to widen any status/result race window.
        await asyncio.sleep(0)

    job_id = runner.submit(engine, request_obj, progress_cb=_progress_cb)

    while runner.get_status(job_id) not in TERMINAL_STATUSES:
        await asyncio.sleep(0)

    terminal_status = runner.get_status(job_id)
    observed_result = runner.get_result(job_id)
    assert terminal_status == outcome
    assert observed_result is not None
    assert observed_result.status == outcome

    waited = await runner.wait(job_id)
    assert waited == observed_result


@pytest.mark.parametrize("outcome", ["completed", "cancelled", "failed"])
async def test_progress_callback_observes_committed_result_on_terminal_event(
    outcome: str,
) -> None:
    """Inside progress_cb, a terminal event always sees committed get_result() and status."""
    runner = LocalEngineJobRunner()
    engine = LocalSimulationEngine()
    terminal_observations: list[tuple[str, EngineRunResult | None, str, bool]] = []

    if outcome == "failed":
        request = EngineRunRequest(
            capability="simulation",
            algorithm="troef_building_year",
            inputs={"demand": [1.0, 2.0], "pv": [1.0]},
        )
    else:
        request = EngineRunRequest(
            capability="simulation",
            algorithm="troef_building_year",
            inputs=_sample_troef_inputs(hours=24),
        )

    def _on_progress(event: EngineProgressEvent) -> None:
        if outcome == "cancelled" and event.stage == "building_profiles":
            runner.cancel(event.job_id, reason="Callback visibility cancel")
        if event.status in TERMINAL_STATUSES:
            res = runner.get_result(event.job_id)
            status = runner.get_status(event.job_id)
            late_cancel = runner.cancel(event.job_id, reason="late")
            terminal_observations.append((event.status, res, status, late_cancel))

    result = await runner.run_job(engine, request, progress_cb=_on_progress)

    assert len(terminal_observations) == 1
    seen_event_status, seen_result, seen_runner_status, late_cancel = (
        terminal_observations[0]
    )
    assert seen_event_status == outcome
    assert seen_runner_status == outcome
    assert seen_result is not None
    assert seen_result.status == outcome
    assert seen_result == result
    assert late_cancel is False


@pytest.mark.parametrize("is_async_cb", [False, True])
async def test_progress_callback_exceptions_never_corrupt_completed_job(
    is_async_cb: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Subscriber raising mid-run AND on completed still finishes completed with intact outputs."""
    runner = LocalEngineJobRunner()
    engine = LocalSimulationEngine()
    inputs = _sample_troef_inputs(hours=24)
    seen_stages: list[str] = []

    def _maybe_raise(event: EngineProgressEvent) -> None:
        seen_stages.append(event.stage)
        if event.stage in {"queued", "building_profiles", "completed"}:
            raise RuntimeError(f"Disconnected SSE subscriber at {event.stage}")

    async def _async_cb(event: EngineProgressEvent) -> None:
        await asyncio.sleep(0)
        _maybe_raise(event)

    cb = _async_cb if is_async_cb else _maybe_raise

    baseline = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="simulation",
            algorithm="troef_building_year",
            inputs=inputs,
        ),
    )

    with caplog.at_level("WARNING", logger="app.services.local_engines.contract"):
        result = await runner.run_job(
            engine,
            EngineRunRequest(
                capability="simulation",
                algorithm="troef_building_year",
                inputs=inputs,
            ),
            progress_cb=cb,
        )

    assert result.status == "completed"
    assert result.error is None
    assert result.outputs == baseline.outputs
    assert result.kpis == baseline.kpis
    assert result.kpis and "sc" in result.kpis and "ss" in result.kpis
    assert runner.get_status(result.job_id) == "completed"
    assert runner.get_result(result.job_id) == result

    recorded = runner.get_progress_events(result.job_id)
    terminal_events = [e for e in recorded if e.status in TERMINAL_STATUSES]
    assert len(terminal_events) == 1
    assert terminal_events[0].status == "completed"
    assert terminal_events[0].percent == 100.0
    assert terminal_events[0].metrics_preview == result.kpis
    assert all(e.status != "failed" for e in recorded)
    assert "completed" in seen_stages
    assert any("Progress callback failed" in rec.message for rec in caplog.records)


def test_submit_outside_running_event_loop_leaves_jobs_unchanged() -> None:
    """Calling submit() without a running event loop raises RuntimeError with no orphaned job."""
    runner = LocalEngineJobRunner()
    assert runner.list_jobs() == []

    with pytest.raises(RuntimeError, match="no running event loop"):
        runner.submit(
            LocalSimulationEngine(),
            EngineRunRequest(
                job_id="orphan-check-job",
                capability="simulation",
                algorithm="troef_building_year",
                inputs=_sample_troef_inputs(hours=24),
            ),
        )

    assert runner.list_jobs() == []
    with pytest.raises(EngineNotFoundError):
        runner.get_status("orphan-check-job")


# ---------------------------------------------------------------------------
# 5. Regression tests for LEC optional None handling and strict integer IDs
# ---------------------------------------------------------------------------


async def test_lec_dispatch_explicit_none_optional_params_use_defaults() -> None:
    """Explicit None on all 9 optional LEC numeric parameters falls back to defaults."""
    base = _sample_lec_inputs(hours=24)
    minimal_inputs: dict[str, Any] = {
        "buildings": base["buildings"],
        "topology": base["topology"],
        "horizon_hours": 24,
    }
    none_optional_inputs: dict[str, Any] = {
        **minimal_inputs,
        "ps_limit_scale": None,
        "pv_scale": None,
        "pd_scale": None,
        "ec_scale": None,
        "pess_limit_scale": None,
        "pess_ramp_scale": None,
        "ratio_bess_used": None,
        "default_price_eur_kwh": None,
        "default_co2_factor_kg_kwh": None,
    }

    runner = LocalEngineJobRunner()
    engine = LocalOptimisationEngine()

    baseline = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="optimisation",
            algorithm="troef_lec_dispatch",
            inputs=minimal_inputs,
        ),
    )
    with_nones = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="optimisation",
            algorithm="troef_lec_dispatch",
            inputs=none_optional_inputs,
        ),
    )

    assert baseline.status == "completed"
    assert with_nones.status == "completed"
    assert with_nones.kpis == baseline.kpis
    assert with_nones.outputs == baseline.outputs

    # Negative finite electricity prices are valid in European day-ahead markets.
    negative_price_result = await runner.run_job(
        engine,
        EngineRunRequest(
            capability="optimisation",
            algorithm="troef_lec_dispatch",
            inputs={**minimal_inputs, "default_price_eur_kwh": -0.05},
        ),
    )
    assert negative_price_result.status == "completed"
    assert negative_price_result.outputs["dispatch"]["prices_eur_kwh"] == [-0.05] * 24


@pytest.mark.parametrize(
    ("key", "bad_value", "expected_fragment"),
    [
        ("default_price_eur_kwh", float("nan"), "must be finite"),
        ("default_price_eur_kwh", float("inf"), "must be finite"),
        ("default_price_eur_kwh", float("-inf"), "must be finite"),
        ("default_price_eur_kwh", "0.22", "must be numeric"),
        ("default_price_eur_kwh", True, "must be numeric"),
        ("default_co2_factor_kg_kwh", -0.1, "must be >= 0.0"),
        ("default_co2_factor_kg_kwh", float("nan"), "must be finite"),
        ("default_co2_factor_kg_kwh", float("inf"), "must be finite"),
        ("default_co2_factor_kg_kwh", "0.389", "must be numeric"),
        ("default_co2_factor_kg_kwh", False, "must be numeric"),
    ],
)
def test_lec_dispatch_rejects_invalid_default_price_and_co2_factor(
    key: str,
    bad_value: Any,
    expected_fragment: str,
) -> None:
    """Invalid default_price_eur_kwh / default_co2_factor_kg_kwh raise EngineValidationError."""
    inputs = _sample_lec_inputs(hours=24)
    inputs[key] = bad_value
    req = EngineRunRequest(
        capability="optimisation",
        algorithm="troef_lec_dispatch",
        inputs=inputs,
    )
    with pytest.raises(EngineValidationError, match=expected_fragment):
        LocalOptimisationEngine().validate_inputs(req)


@pytest.mark.parametrize("target", ["building_id", "bus"])
@pytest.mark.parametrize("bad_value", [None, True, False, 1.5, 1.0, "1"])
def test_lec_dispatch_rejects_non_int_building_id_and_bus(
    target: str,
    bad_value: Any,
) -> None:
    """None, bool, float, or str for building_id or bus raise EngineValidationError."""
    inputs = _sample_lec_inputs(hours=24)
    if target == "building_id":
        inputs["buildings"][0]["building_id"] = bad_value
        expected_label = "buildings[0].building_id"
    else:
        inputs["topology"][0]["bus"] = bad_value
        expected_label = "topology[0].bus"

    req = EngineRunRequest(
        capability="optimisation",
        algorithm="troef_lec_dispatch",
        inputs=inputs,
    )
    with pytest.raises(
        EngineValidationError,
        match=f"Input '{expected_label.replace('[', '\\[').replace(']', '\\]')}' must be an int",
    ):
        LocalOptimisationEngine().validate_inputs(req)
