"""Unit tests for thermal_systems_service and thermal_systems Pydantic schemas."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from app.models.enums import AssetType, Country
from app.schemas.thermal_systems import (
    AtesSeasonalRequest,
    BivalentHybridHpRequest,
    ChpSystemRequest,
    StratifiedTesRequest,
)
from app.services import thermal_systems_service
from app.services.thermal_systems_service import EnvironmentNotFoundError

# ---------------------------------------------------------------------------
# Realistic domain fixtures matching the 4 consortium flagship presets
# ---------------------------------------------------------------------------


def _chalmers_chp_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "heat_demand_kw": [
            5800.0,
            5900.0,
            6100.0,
            6300.0,
            6800.0,
            7400.0,
            8200.0,
            8800.0,
            9000.0,
            8600.0,
            8100.0,
            7600.0,
            7300.0,
            7200.0,
            7400.0,
            7900.0,
            8500.0,
            8900.0,
            8700.0,
            8200.0,
            7600.0,
            7000.0,
            6500.0,
            6000.0,
        ],
        "elec_demand_kw": [
            2600.0,
            2500.0,
            2450.0,
            2500.0,
            2700.0,
            3100.0,
            3700.0,
            4200.0,
            4500.0,
            4400.0,
            4300.0,
            4200.0,
            4100.0,
            4150.0,
            4250.0,
            4400.0,
            4600.0,
            4700.0,
            4500.0,
            4100.0,
            3700.0,
            3300.0,
            2900.0,
            2700.0,
        ],
        "elec_price_eur_per_kwh": [
            0.05,
            0.045,
            0.04,
            0.045,
            0.06,
            0.08,
            0.12,
            0.16,
            0.18,
            0.15,
            0.13,
            0.12,
            0.11,
            0.11,
            0.12,
            0.14,
            0.19,
            0.22,
            0.20,
            0.16,
            0.12,
            0.09,
            0.07,
            0.055,
        ],
        "fuel_price_eur_per_kwh": 0.045,
        "carbon_price_eur_per_ton": 65.0,
        "dt_hours": 1.0,
        "chp_type": "back_pressure",
        "dispatch_mode": "spark_spread",
        "p_rated_kw": 4500.0,
        "eta_e_rated": 0.36,
        "eta_th_rated": 0.52,
        "min_load_fraction": 0.40,
        "eta_boiler": 0.90,
        "compare_modes": True,
        "include_timeseries": True,
    }
    payload.update(overrides)
    return payload


def _dutch_hybrid_hp_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "outdoor_temp_c": [
            -4.0,
            -4.5,
            -5.0,
            -5.5,
            -5.0,
            -4.0,
            -2.5,
            -1.0,
            0.5,
            1.5,
            2.5,
            3.0,
            3.5,
            3.0,
            2.0,
            1.0,
            -0.5,
            -1.5,
            -2.0,
            -2.5,
            -3.0,
            -3.5,
            -3.8,
            -4.0,
        ],
        "heat_demand_kw": [
            5.5,
            5.6,
            5.8,
            6.0,
            6.4,
            7.2,
            8.5,
            9.2,
            8.0,
            6.8,
            6.0,
            5.5,
            5.2,
            5.4,
            5.8,
            6.6,
            7.8,
            8.8,
            8.4,
            7.6,
            6.8,
            6.2,
            5.8,
            5.6,
        ],
        "hp_rated_thermal_kw": 6.0,
        "boiler_rated_thermal_kw": 24.0,
        "elec_import_price_eur_per_kwh": [
            0.18,
            0.17,
            0.16,
            0.16,
            0.18,
            0.22,
            0.28,
            0.34,
            0.30,
            0.24,
            0.20,
            0.18,
            0.15,
            0.14,
            0.17,
            0.23,
            0.35,
            0.42,
            0.39,
            0.32,
            0.26,
            0.22,
            0.20,
            0.19,
        ],
        "gas_price_eur_per_kwh": 0.11,
        "step_hours": 1.0,
        "pv_kw": [
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.2,
            0.8,
            1.6,
            2.2,
            2.6,
            2.8,
            2.4,
            1.7,
            0.9,
            0.2,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
        ],
        "include_timeseries": True,
    }
    payload.update(overrides)
    return payload


def _stratified_tes_payload(**overrides: object) -> dict[str, object]:
    day_load = [
        0.5,
        0.4,
        0.4,
        0.4,
        0.5,
        1.0,
        2.6,
        3.4,
        2.2,
        1.2,
        0.9,
        1.0,
        1.4,
        1.1,
        0.8,
        0.9,
        1.5,
        2.5,
        3.2,
        2.8,
        2.0,
        1.4,
        0.9,
        0.6,
    ]
    payload: dict[str, object] = {
        "q_discharge_kw": day_load + day_load,
        "num_nodes": 8,
        "volume_l": 500.0,
        "height_to_diameter_ratio": 2.5,
        "u_loss_w_m2_k": 0.45,
        "dt_hours": 1.0,
        "t_source_c": 7.0,
        "eta_lorentz": 0.48,
        "p_hp_elec_max_kw": 4.0,
        "t_charge_target_c": 55.0,
        "t_charge_trigger_c": 48.0,
        "p_aux_max_kw": 6.0,
        "pasteurization_enabled": True,
        "pasteurization_interval_hours": 24.0,
        "pasteurization_temp_c": 62.0,
        "pasteurization_hold_hours": 1.0,
        "pasteurization_scope": "all",
    }
    payload.update(overrides)
    return payload


def _eindhoven_ates_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "heating_demand_kw": [
            420.0,
            380.0,
            290.0,
            170.0,
            65.0,
            15.0,
            5.0,
            5.0,
            45.0,
            165.0,
            295.0,
            400.0,
        ],
        "cooling_demand_kw": [
            10.0,
            10.0,
            25.0,
            55.0,
            120.0,
            210.0,
            260.0,
            245.0,
            130.0,
            45.0,
            15.0,
            10.0,
        ],
        "ambient_temp_c": [
            2.5,
            3.2,
            6.2,
            9.8,
            14.0,
            18.5,
            20.2,
            19.8,
            15.4,
            11.0,
            6.5,
            3.5,
        ],
        "step_hours": 730.0,
        "pv_kw": [
            25.0,
            45.0,
            85.0,
            130.0,
            165.0,
            185.0,
            180.0,
            160.0,
            115.0,
            70.0,
            35.0,
            20.0,
        ],
        "electricity_import_price_eur_per_kwh": 0.22,
        "electricity_export_price_eur_per_kwh": 0.07,
        "t_warm_c": 16.0,
        "t_cold_c": 8.0,
        "hp_max_th_kw": 500.0,
        "t_heating_supply_c": 45.0,
        "free_cooling_max_th_kw": 500.0,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
        "regen_max_th_kw": 350.0,
        "include_timeseries": True,
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# Service physics & reconciliation tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_chp_system_reconciled_with_mode_comparison() -> None:
    req = ChpSystemRequest.model_validate(_chalmers_chp_payload())
    res = await thermal_systems_service.run_chp_system(AsyncMock(), req, user_id=1)

    assert res.energy_reconciled is True
    assert res.cost_reconciled is True
    assert res.high_efficiency_chp is True
    assert res.annual_pes_pct > 10.0
    assert res.cost_savings_eur > 0.0
    assert res.mode_comparison is not None
    assert set(res.mode_comparison.keys()) == {
        "heat_led",
        "power_led",
        "spark_spread",
    }
    assert res.hydrated_from_environment is None


@pytest.mark.asyncio
async def test_run_bivalent_hybrid_hp_exact_keys_and_dominance() -> None:
    req = BivalentHybridHpRequest.model_validate(
        _dutch_hybrid_hp_payload(step_hours=0.5)
    )
    res = await thermal_systems_service.run_bivalent_hybrid_hp(
        AsyncMock(), req, user_id=1
    )

    assert res.metadata["step_hours"] == pytest.approx(0.5)
    assert res.metadata["horizon_hours"] == pytest.approx(12.0)
    assert res.comparison["price_optimal_dominates_all"] is True
    assert res.comparison["all_strategies_identical_thermal_delivery"] is True
    assert set(res.strategies.keys()) == {
        "boiler_only",
        "bivalent_alternative",
        "bivalent_parallel",
        "price_optimal_hybrid",
    }
    for strat in res.strategies.values():
        assert "kpis" in strat
        assert "conservation" in strat
        assert strat["conservation"]["thermal_balance_ok"] is True
        assert strat["conservation"]["electrical_balance_ok"] is True
        assert strat["conservation"]["co2_balance_ok"] is True
    assert res.comparison["price_optimal_vs_boiler_only"]["cost_savings_eur"] > 0.0


@pytest.mark.asyncio
async def test_run_stratified_tes_passes_num_nodes_and_completes_legionella() -> None:
    req = StratifiedTesRequest.model_validate(_stratified_tes_payload(num_nodes=10))
    res = await thermal_systems_service.run_stratified_tes(AsyncMock(), req, user_id=1)

    assert res.num_nodes == 10
    assert len(res.stratified["final_node_temps_c"]) == 10
    assert res.energy_reconciled is True
    assert res.cop_uplift_pct > 0.0
    assert res.electricity_savings_kwh > 0.0
    assert res.pasteurization_cycles_scheduled >= 1
    assert res.pasteurization_cycles_completed == res.pasteurization_cycles_scheduled
    assert res.pasteurization_compliant is True


@pytest.mark.asyncio
async def test_run_ates_seasonal_passes_step_hours_and_restores_brl_compliance() -> (
    None
):
    req = AtesSeasonalRequest.model_validate(_eindhoven_ates_payload())
    res = await thermal_systems_service.run_ates_seasonal(AsyncMock(), req, user_id=1)

    assert res.config["step_hours"] == pytest.approx(730.0)
    assert res.conservation["all_conserved"] is True
    assert res.kpis["compliant_before_regen"] is False
    assert res.kpis["compliant_after_regen"] is True
    assert res.aquifer_balance["regeneration"]["restored_compliance"] is True
    assert res.kpis["electricity_savings_kwh"] > 0.0
    assert res.kpis["cost_savings_eur"] > 0.0
    assert res.kpis["ates_spf_system"] > res.kpis["baseline_spf_system"]


# ---------------------------------------------------------------------------
# Environment hydration & ownership tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_environment_hydration_populates_unset_capacities_and_country_ef() -> (
    None
):
    fake_env = SimpleNamespace(
        id=42,
        name="Chalmers Campus SE",
        country=Country.SE,
        user_id=7,
    )
    fake_assets = [
        SimpleNamespace(asset_type=AssetType.CHP, capacity_kw=3200.0),
        SimpleNamespace(asset_type=AssetType.HEAT_PUMP, capacity_kw=9.0),
        SimpleNamespace(asset_type=AssetType.BOILER, capacity_kw=28.0),
        SimpleNamespace(asset_type=AssetType.SOLAR_PV, capacity_kw=120.0),
    ]

    with (
        patch(
            "app.services.thermal_systems_service.get_environment",
            new=AsyncMock(return_value=fake_env),
        ),
        patch(
            "app.services.thermal_systems_service.get_assets",
            new=AsyncMock(return_value=fake_assets),
        ),
    ):
        chp_req = ChpSystemRequest.model_validate(
            _chalmers_chp_payload(environment_id=42, p_rated_kw=None)
        )
        chp_res = await thermal_systems_service.run_chp_system(
            AsyncMock(), chp_req, user_id=7
        )
        assert chp_res.rated_operating_point["p_rated_kw"] == pytest.approx(3200.0)
        assert chp_res.hydrated_from_environment is not None
        assert chp_res.hydrated_from_environment.country == "SE"
        assert (
            chp_res.hydrated_from_environment.applied_defaults["p_rated_kw"] == 3200.0
        )
        assert (
            chp_res.hydrated_from_environment.applied_defaults["grid_ef_kg_per_kwh"]
            == 0.04
        )

        hp_req = BivalentHybridHpRequest.model_validate(
            _dutch_hybrid_hp_payload(
                environment_id=42,
                hp_rated_thermal_kw=None,
                boiler_rated_thermal_kw=None,
            )
        )
        hp_res = await thermal_systems_service.run_bivalent_hybrid_hp(
            AsyncMock(), hp_req, user_id=7
        )
        assert hp_res.hydrated_from_environment is not None
        assert hp_res.hydrated_from_environment.applied_defaults == {
            "hp_rated_thermal_kw": 9.0,
            "boiler_rated_thermal_kw": 28.0,
            "elec_emission_factor_kg_per_kwh": 0.04,
        }


@pytest.mark.asyncio
async def test_environment_hydration_rejects_foreign_or_missing_env() -> None:
    foreign_env = SimpleNamespace(
        id=99, name="Other User Site", country=Country.NL, user_id=999
    )
    with patch(
        "app.services.thermal_systems_service.get_environment",
        new=AsyncMock(return_value=foreign_env),
    ):
        req = ChpSystemRequest.model_validate(_chalmers_chp_payload(environment_id=99))
        with pytest.raises(EnvironmentNotFoundError):
            await thermal_systems_service.run_chp_system(AsyncMock(), req, user_id=1)

    with patch(
        "app.services.thermal_systems_service.get_environment",
        new=AsyncMock(return_value=None),
    ):
        req = AtesSeasonalRequest.model_validate(
            _eindhoven_ates_payload(environment_id=404)
        )
        with pytest.raises(EnvironmentNotFoundError):
            await thermal_systems_service.run_ates_seasonal(AsyncMock(), req, user_id=1)


# ---------------------------------------------------------------------------
# Strict Pydantic v2 schema boundary tests
# ---------------------------------------------------------------------------


def test_schemas_forbid_extra_fields_and_non_finite_values() -> None:
    with pytest.raises(ValidationError):
        StratifiedTesRequest.model_validate(_stratified_tes_payload(n_nodes=8))

    with pytest.raises(ValidationError):
        AtesSeasonalRequest.model_validate(_eindhoven_ates_payload(dt_hours=1.0))

    with pytest.raises(ValidationError):
        BivalentHybridHpRequest.model_validate(
            _dutch_hybrid_hp_payload(outdoor_temp_c=[float("nan")] * 24)
        )

    with pytest.raises(ValidationError):
        ChpSystemRequest.model_validate(
            _chalmers_chp_payload(
                heat_demand_kw=[100.0] * 721,
                elec_demand_kw=[100.0] * 721,
                elec_price_eur_per_kwh=0.1,
            )
        )

    with pytest.raises(ValidationError):
        AtesSeasonalRequest.model_validate(
            _eindhoven_ates_payload(t_warm_c=10.0, t_cold_c=12.0)
        )
