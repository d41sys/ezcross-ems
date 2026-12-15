"""Service-layer tests for Wasserstein DRO dispatch and DB environment hydration."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.asset import Asset
from app.models.enums import AssetType, Country, EnvironmentType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.schemas.dro_dispatch import (
    DroDispatchSolveRequest,
    DroRadiusFrontierRequest,
)
from app.services.dro_dispatch_service import (
    DroDispatchServiceError,
    solve_dro_dispatch,
    solve_dro_radius_frontier,
)


def _base_request_kwargs(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "dt_hours": 1.0,
        "da_import_price_eur_per_kwh": [0.10, 0.12, 0.14, 0.16, 0.15, 0.12],
        "da_export_price_eur_per_kwh": [0.09, 0.11, 0.13, 0.15, 0.14, 0.11],
        "imb_deficit_price_eur_per_kwh": [0.34, 0.38, 0.44, 0.48, 0.42, 0.34],
        "imb_surplus_price_eur_per_kwh": [0.03, 0.04, 0.05, 0.05, 0.04, 0.03],
        "wasserstein_radius_kwh": 10.0,
        "support_margin_kw": 12.0,
        "scenarios": [
            {
                "scenario_id": "low",
                "probability": 0.30,
                "demand_kw": [18.0, 22.0, 26.0, 25.0, 22.0, 18.0],
                "pv_kw": [0.0, 6.0, 18.0, 16.0, 8.0, 0.0],
            },
            {
                "scenario_id": "mid",
                "probability": 0.45,
                "demand_kw": [20.0, 26.0, 31.0, 30.0, 26.0, 20.0],
                "pv_kw": [0.0, 4.0, 12.0, 11.0, 5.0, 0.0],
            },
            {
                "scenario_id": "high",
                "probability": 0.25,
                "demand_kw": [24.0, 30.0, 37.0, 36.0, 31.0, 24.0],
                "pv_kw": [0.0, 1.0, 4.0, 4.0, 1.0, 0.0],
            },
        ],
        "out_of_sample_shift": {
            "mean_shift_kw": 3.0,
            "variance_scale": 1.25,
            "tail_spike_kw": 10.0,
            "tail_probability": 0.25,
            "n_test_scenarios": 20,
            "seed": 11,
        },
    }
    data.update(overrides)
    return data


async def _create_user(db: AsyncSession, email: str) -> User:
    user = User(
        email=email,
        name="DRO Service Tester",
        password_hash=hash_password("password123"),
    )
    db.add(user)
    await db.flush()
    return user


async def test_solve_dro_dispatch_user_supplied_and_sample_preset_labels(
    db: AsyncSession,
) -> None:
    user = await _create_user(db, "dro-direct@example.com")

    req_user = DroDispatchSolveRequest(**_base_request_kwargs(is_sample_preset=False))
    res_user = await solve_dro_dispatch(db, user, req_user)
    assert res_user.data_source == "user_supplied"
    assert res_user.environment_id is None
    assert res_user.hydration_notes == []
    assert res_user.baseline_delta.all_physics_bounds_respected is True
    assert res_user.baseline_delta.da_hedge_shift_kwh > 0.0

    req_sample = DroDispatchSolveRequest(**_base_request_kwargs(is_sample_preset=True))
    res_sample = await solve_dro_dispatch(db, user, req_sample)
    assert res_sample.data_source == "sample_preset"


async def test_solve_dro_dispatch_hydrates_battery_and_lec_transformer(
    db: AsyncSession,
) -> None:
    owner = await _create_user(db, "dro-owner@example.com")
    other = await _create_user(db, "dro-other@example.com")

    env = Environment(
        name="TU/e Lab Microgrid",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        user_id=owner.id,
    )
    db.add(env)
    await db.flush()

    db.add(
        Asset(
            name="BESS Unit A",
            asset_type=AssetType.BATTERY,
            capacity_kw=30.0,
            storage_kwh=80.0,
            efficiency=0.94,
            environment_id=env.id,
        )
    )
    db.add(
        LEC(
            name="Feeder 1",
            transformer_capacity_kw=150.0,
            environment_id=env.id,
        )
    )
    await db.flush()

    req = DroDispatchSolveRequest(**_base_request_kwargs(environment_id=env.id))
    res = await solve_dro_dispatch(db, owner, req)

    assert res.data_source == "database_environment_with_user_scenarios"
    assert res.environment_id == env.id
    assert any("BATTERY" in note and "80.0 kWh" in note for note in res.hydration_notes)
    assert any("150.0 kW" in note for note in res.hydration_notes)
    assert res.baseline_delta.all_physics_bounds_respected is True
    assert max(res.wdro_solution.max_soc_kwh) > 0.0

    # Foreign user gets strict 404
    with pytest.raises(DroDispatchServiceError) as exc_info:
        await solve_dro_dispatch(db, other, req)
    assert exc_info.value.status_code == 404


async def test_solve_dro_radius_frontier_and_validation_error_mapping(
    db: AsyncSession,
) -> None:
    user = await _create_user(db, "dro-frontier@example.com")

    frontier_kwargs = _base_request_kwargs()
    frontier_kwargs.pop("wasserstein_radius_kwh")
    frontier_kwargs["radii_kwh"] = [0.0, 4.0, 10.0, 25.0]
    req = DroRadiusFrontierRequest(**frontier_kwargs)
    res = await solve_dro_radius_frontier(db, user, req)

    assert res.monotonicity_verified is True
    assert len(res.points) == 4
    assert res.recommended_radius_kwh in res.radii_kwh

    # Arbitrage pricing triggers domain ValueError -> 422 service error
    bad_req = DroDispatchSolveRequest(
        **_base_request_kwargs(
            imb_surplus_price_eur_per_kwh=[0.90, 0.90, 0.90, 0.90, 0.90, 0.90]
        )
    )
    with pytest.raises(DroDispatchServiceError) as exc_info:
        await solve_dro_dispatch(db, user, bad_req)
    assert exc_info.value.status_code == 422
