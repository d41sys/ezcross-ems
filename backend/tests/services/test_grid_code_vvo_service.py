"""Unit tests for grid_code_vvo_service physical orchestration and DB hydration."""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.models.enums import AssetType
from app.schemas.grid_code_vvo import (
    GridCodeComplianceRequest,
    OltcVvoRequest,
    ThreePhaseUnbalancedRequest,
)
from app.services import grid_code_vvo_service
from app.services.grid_code_vvo_service import (
    GridCodeVvoNotFoundError,
    GridCodeVvoValidationError,
)


def _sample_three_phase_request(
    *,
    environment_id: int | None = None,
    s_max_phase_kva: float | None = 12.0,
) -> ThreePhaseUnbalancedRequest:
    return ThreePhaseUnbalancedRequest(
        environment_id=environment_id,
        base_kv_ll=0.4,
        slack_bus_id=0,
        slack_voltage_pu=1.0,
        v_min_pu=0.90,
        v_max_pu=1.10,
        vuf_limit_pct=2.0,
        default_phase_ampacity_a=180.0,
        default_neutral_ampacity_a=120.0,
        buses=[
            {"bus_id": 0},
            {
                "bus_id": 1,
                "p_a_kw": 8.5,
                "p_b_kw": 3.0,
                "p_c_kw": 2.5,
                "q_a_kvar": 2.0,
                "q_b_kvar": 0.8,
                "q_c_kvar": 0.6,
            },
            {
                "bus_id": 2,
                "p_a_kw": 16.0,
                "p_b_kw": 2.5,
                "p_c_kw": 2.0,
                "q_a_kvar": 3.5,
                "q_b_kvar": 0.6,
                "q_c_kvar": 0.5,
            },
            {
                "bus_id": 3,
                "p_a_kw": 15.0,
                "p_b_kw": -3.5,
                "p_c_kw": 1.5,
                "q_a_kvar": 3.0,
                "q_b_kvar": 0.2,
                "q_c_kvar": 0.4,
            },
        ],
        branches=[
            {
                "branch_id": "L0-1",
                "from_bus": 0,
                "to_bus": 1,
                "r1_ohm_per_km": 0.206,
                "x1_ohm_per_km": 0.080,
                "r0_ohm_per_km": 0.824,
                "x0_ohm_per_km": 0.320,
                "length_km": 0.18,
            },
            {
                "branch_id": "L1-2",
                "from_bus": 1,
                "to_bus": 2,
                "r1_ohm_per_km": 0.206,
                "x1_ohm_per_km": 0.080,
                "r0_ohm_per_km": 0.824,
                "x0_ohm_per_km": 0.320,
                "length_km": 0.20,
            },
            {
                "branch_id": "L2-3",
                "from_bus": 2,
                "to_bus": 3,
                "r1_ohm_per_km": 0.320,
                "x1_ohm_per_km": 0.082,
                "r0_ohm_per_km": 1.280,
                "x0_ohm_per_km": 0.328,
                "length_km": 0.16,
            },
        ],
        inverters=[
            {
                "inverter_id": "bess-balancer-3",
                "bus_id": 3,
                "s_max_phase_kva": s_max_phase_kva,
                "mode": "phase_shifter",
                "balance_reactive": True,
            }
        ],
    )


def _sample_oltc_request(
    *,
    environment_id: int | None = None,
    base_kva: float | None = 400.0,
    s_rated_kva: float | None = 60.0,
) -> OltcVvoRequest:
    pv_shape = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.05,
        0.18,
        0.38,
        0.62,
        0.82,
        0.95,
        1.0,
        0.98,
        0.90,
        0.74,
        0.52,
        0.28,
        0.10,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
    load_shape = [
        0.42,
        0.38,
        0.35,
        0.35,
        0.38,
        0.48,
        0.62,
        0.78,
        0.74,
        0.66,
        0.60,
        0.58,
        0.56,
        0.58,
        0.62,
        0.70,
        0.88,
        1.05,
        1.18,
        1.15,
        1.02,
        0.86,
        0.68,
        0.52,
    ]
    timesteps = [
        {
            "loads": {
                "B1": {
                    "p0_kw": round(18.0 * load_shape[t], 2),
                    "q0_kvar": round(5.5 * load_shape[t], 2),
                },
                "B2": {
                    "p0_kw": round(24.0 * load_shape[t], 2),
                    "q0_kvar": round(7.2 * load_shape[t], 2),
                },
                "B3": {
                    "p0_kw": round(28.0 * load_shape[t], 2),
                    "q0_kvar": round(8.5 * load_shape[t], 2),
                },
            },
            "inverters": {
                "B3": {"p_avail_kw": round(55.0 * pv_shape[t], 2)},
            },
        }
        for t in range(24)
    ]

    return OltcVvoRequest(
        environment_id=environment_id,
        network={
            "base_kva": base_kva,
            "base_kv": 0.4,
            "default_zip_p": {"z": 0.4, "i": 0.3, "p": 0.3},
            "default_zip_q": {"z": 0.5, "i": 0.3, "p": 0.2},
            "buses": [
                {"id": "B0", "is_slack": True},
                {"id": "B1"},
                {"id": "B2"},
                {"id": "B3"},
            ],
            "branches": [
                {
                    "id": "L01",
                    "from_bus": "B0",
                    "to_bus": "B1",
                    "r_ohm": 0.045,
                    "x_ohm": 0.018,
                    "s_max_kva": 160.0,
                },
                {
                    "id": "L12",
                    "from_bus": "B1",
                    "to_bus": "B2",
                    "r_ohm": 0.055,
                    "x_ohm": 0.020,
                    "s_max_kva": 140.0,
                },
                {
                    "id": "L23",
                    "from_bus": "B2",
                    "to_bus": "B3",
                    "r_ohm": 0.060,
                    "x_ohm": 0.022,
                    "s_max_kva": 120.0,
                },
            ],
        },
        inverters={
            "B3": {
                "s_rated_kva": s_rated_kva,
                "p_avail_kw": 0.0,
                "volt_var_enabled": True,
                "volt_watt_enabled": True,
                "q_max_pu": 0.44,
            }
        },
        timesteps=timesteps,
        oltc={
            "tap_min": -6,
            "tap_max": 6,
            "tap_init": 0,
            "tap_step_pu": 0.0125,
            "wear_cost_eur_per_step": 0.4,
            "max_tap_ops": 16,
        },
        economics={
            "dt_hours": 1.0,
            "energy_price_eur_per_kwh": 0.18,
            "voltage_penalty_eur_per_pu_h": 4000.0,
        },
        limits={
            "v_min_pu": 0.95,
            "v_max_pu": 1.05,
            "en50160_v_min_pu": 0.90,
            "en50160_v_max_pu": 1.10,
        },
    )


def _sample_grid_code_request(
    *,
    environment_id: int | None = None,
    inverter_kva: float | None = 100.0,
    transformer_kva: float | None = 160.0,
    export_limit_kw: float | None = None,
) -> GridCodeComplianceRequest:
    p_der = [
        0.0,
        0.0,
        5.0,
        22.0,
        48.0,
        74.0,
        92.0,
        98.0,
        96.0,
        88.0,
        72.0,
        50.0,
        28.0,
        10.0,
        0.0,
        0.0,
    ]
    p_load = [
        18.0,
        16.0,
        15.0,
        16.0,
        14.0,
        12.0,
        10.0,
        9.0,
        10.0,
        12.0,
        16.0,
        22.0,
        28.0,
        32.0,
        26.0,
        20.0,
    ]
    q_load = [round(0.25 * p, 2) for p in p_load]
    freqs = [50.0] * len(p_der)
    freqs[7] = 50.35
    freqs[8] = 50.45

    return GridCodeComplianceRequest(
        environment_id=environment_id,
        p_der_avail_kw=p_der,
        p_load_kw=p_load,
        q_load_kvar=q_load,
        frequency_hz=freqs,
        dt_hours=0.25,
        inverter={
            "s_rated_kva": inverter_kva,
            "pf_min": 0.90,
            "priority": "var",
            "volt_var_enabled": True,
            "volt_watt_enabled": True,
        },
        droop={
            "f_nom_hz": 50.0,
            "f_over_hz": 50.2,
            "f_under_hz": 49.8,
            "s_pct": 5.0,
        },
        feeder={
            "r_ohm": 0.22,
            "x_ohm": 0.08,
            "u_nominal_v": 400.0,
            "u_source_pu": 1.02,
            "i_max_a": 220.0,
            "export_limit_kw": export_limit_kw,
        },
        transformer={
            "s_rated_kva": transformer_kva,
            "ambient_temp_c": 25.0,
        },
    )


@pytest.mark.asyncio
async def test_three_phase_unbalanced_reduces_vuf_and_neutral_current() -> None:
    db = MagicMock()
    req = _sample_three_phase_request()
    res = await grid_code_vvo_service.run_three_phase_unbalanced(db, 1, req)

    assert res.mode == "snapshot"
    assert res.baseline is not None and res.baseline["converged"] is True
    assert res.balanced is not None and res.balanced["converged"] is True
    assert res.comparison is not None
    assert res.comparison["baseline_max_vuf_pct"] > 2.0
    assert res.comparison["max_vuf_reduction_pct"] > 0.0
    assert res.comparison["max_neutral_current_reduction_a"] > 0.0
    assert res.comparison["feeder_loss_reduction_kw"] > 0.0
    assert res.comparison["en_50160_compliance_rescued"] is True
    assert res.hydrated_from_environment is None


@pytest.mark.asyncio
async def test_three_phase_unbalanced_timeseries_mode() -> None:
    db = MagicMock()
    req_data = _sample_three_phase_request().model_dump()
    req_data["profiles"] = {
        "2": {"p_a_kw": [12.0, 15.0, 16.0, 14.0]},
        "3": {"p_a_kw": [10.0, 13.0, 15.0, 11.0]},
    }
    req_data["dt_hours"] = 1.0
    req = ThreePhaseUnbalancedRequest(**req_data)

    res = await grid_code_vvo_service.run_three_phase_unbalanced(db, 1, req)
    assert res.mode == "timeseries"
    assert res.n_steps == 4
    assert res.all_converged is True
    assert res.baseline_summary is not None
    assert res.balanced_summary is not None
    assert res.comparison is not None
    assert res.comparison["peak_vuf_reduction_pct"] > 0.0


@pytest.mark.asyncio
async def test_oltc_vvo_beats_baselines_and_has_nonzero_load() -> None:
    db = MagicMock()
    req = _sample_oltc_request()
    res = await grid_code_vvo_service.run_oltc_vvo(db, 1, req)

    assert res.horizon_steps == 24
    assert res.optimized["all_converged"] is True
    assert res.optimized["total_load_kwh"] > 0.0
    assert res.optimized["total_cost_eur"] <= res.baseline["total_cost_eur"] + 1e-9
    assert (
        res.optimized["total_cost_eur"] <= res.passive_baseline["total_cost_eur"] + 1e-9
    )
    assert res.total_tap_operations <= 16
    assert len(res.timeseries) == 24


@pytest.mark.asyncio
async def test_grid_code_compliance_capability_circle_and_droop() -> None:
    db = MagicMock()
    req = _sample_grid_code_request()
    res = await grid_code_vvo_service.run_grid_code_compliance(db, 1, req)

    assert res.verdict in ("PASS", "WARN", "FAIL")
    assert res.controlled_peak_voltage_pu <= res.uncontrolled_peak_voltage_pu + 1e-9
    assert res.peak_voltage_reduction_pu > 0.0
    assert "lfsm_o" in res.droop_modes
    assert res.droop_curtailed_energy_kwh > 0.0
    assert res.peak_hot_spot_temp_c > 25.0

    s_rated = req.inverter.s_rated_kva
    assert s_rated is not None
    for p_kw, q_kvar in zip(res.inverter_p_kw, res.inverter_q_kvar, strict=True):
        assert math.hypot(p_kw, q_kvar) <= s_rated + 1e-9


@pytest.mark.asyncio
async def test_grid_code_compliance_zero_export_flags_violations() -> None:
    db = MagicMock()
    req = _sample_grid_code_request(export_limit_kw=0.0)
    res = await grid_code_vvo_service.run_grid_code_compliance(db, 1, req)

    assert res.export_limit_violations > 0
    assert res.verdict == "FAIL"


@pytest.mark.asyncio
async def test_hydration_from_owned_environment_populates_omitted_capacities() -> None:
    db = MagicMock()
    fake_env = SimpleNamespace(id=42, name="Almelo Feeder", country="NL")
    fake_lecs = [SimpleNamespace(transformer_capacity_kw=250.0)]
    fake_assets = [
        SimpleNamespace(
            asset_type=AssetType.SOLAR_PV, capacity_kw=90.0, storage_kwh=None
        ),
        SimpleNamespace(
            asset_type=AssetType.BATTERY, capacity_kw=36.0, storage_kwh=72.0
        ),
    ]

    with (
        patch.object(
            grid_code_vvo_service,
            "get_environment",
            new=AsyncMock(return_value=fake_env),
        ),
        patch.object(
            grid_code_vvo_service,
            "get_lecs_by_environment",
            new=AsyncMock(return_value=fake_lecs),
        ),
        patch.object(
            grid_code_vvo_service,
            "get_assets",
            new=AsyncMock(return_value=fake_assets),
        ),
    ):
        res_pf = await grid_code_vvo_service.run_three_phase_unbalanced(
            db, 7, _sample_three_phase_request(environment_id=42, s_max_phase_kva=None)
        )
        assert res_pf.hydrated_from_environment is not None
        assert "inverters[0].s_max_phase_kva" in (
            res_pf.hydrated_from_environment.applied_fields
        )
        assert res_pf.balanced is not None and res_pf.balanced["converged"] is True

        res_oltc = await grid_code_vvo_service.run_oltc_vvo(
            db,
            7,
            _sample_oltc_request(environment_id=42, base_kva=None, s_rated_kva=None),
        )
        assert res_oltc.hydrated_from_environment is not None
        assert "network.base_kva" in res_oltc.hydrated_from_environment.applied_fields
        assert (
            "inverters.B3.s_rated_kva"
            in res_oltc.hydrated_from_environment.applied_fields
        )

        res_gc = await grid_code_vvo_service.run_grid_code_compliance(
            db,
            7,
            _sample_grid_code_request(
                environment_id=42, inverter_kva=None, transformer_kva=None
            ),
        )
        assert res_gc.hydrated_from_environment is not None
        assert "inverter.s_rated_kva" in res_gc.hydrated_from_environment.applied_fields
        assert (
            "transformer.s_rated_kva" in res_gc.hydrated_from_environment.applied_fields
        )


@pytest.mark.asyncio
async def test_missing_or_foreign_environment_raises_not_found() -> None:
    db = MagicMock()
    with patch.object(
        grid_code_vvo_service, "get_environment", new=AsyncMock(return_value=None)
    ):
        with pytest.raises(GridCodeVvoNotFoundError) as exc_info:
            await grid_code_vvo_service.run_three_phase_unbalanced(
                db, 99, _sample_three_phase_request(environment_id=1234)
            )
        assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_invalid_physics_maps_to_validation_error() -> None:
    db = MagicMock()
    bad_req = _sample_three_phase_request()
    bad_req.inverters[0].bus_id = 0  # Slack bus inverter is illegal

    with pytest.raises(GridCodeVvoValidationError) as exc_info:
        await grid_code_vvo_service.run_three_phase_unbalanced(db, 1, bad_req)
    assert exc_info.value.status_code == 422


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_schemas_reject_non_finite_json_tokens(token: str) -> None:
    with pytest.raises(ValidationError):
        GridCodeComplianceRequest.model_validate_json(
            f'{{"p_der_avail_kw": [10.0, {token}, 20.0, 30.0], '
            '"inverter": {"s_rated_kva": 100.0}, '
            '"feeder": {"r_ohm": 0.2, "x_ohm": 0.1}, '
            '"transformer": {"s_rated_kva": 160.0, "ambient_temp_c": 20.0}}'
        )
    with pytest.raises(ValidationError):
        ThreePhaseUnbalancedRequest.model_validate_json(
            f'{{"base_kv_ll": {token}, "buses": [{{"bus_id": 0}}, {{"bus_id": 1}}], '
            '"branches": [{"from_bus": 0, "to_bus": 1, "r1_ohm_per_km": 0.2, '
            '"x1_ohm_per_km": 0.1, "r0_ohm_per_km": 0.8, "x0_ohm_per_km": 0.3, '
            '"length_km": 0.1}]}'
        )
    with pytest.raises(ValidationError):
        OltcVvoRequest.model_validate_json(
            f'{{"v_primary_pu": {token}, '
            '"network": {"buses": [{"id": "B0", "is_slack": true}, {"id": "B1"}], '
            '"branches": [{"id": "L1", "from_bus": "B0", "to_bus": "B1", '
            '"r_ohm": 0.05, "x_ohm": 0.02}]}, '
            '"timesteps": [{}, {}, {}, {}]}'
        )
