"""Service-layer tests for network_admm_service DB hydration and ownership checks."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import (
    AssetType,
    BuildingType,
    Country,
    EnvironmentType,
    Role,
)
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.schemas.network_flex import (
    NetworkAdmmOpfRequest,
    PqFeasibleOperatingRegionRequest,
)
from app.services.network_admm_service import (
    EnvironmentNotFoundError,
    run_network_aware_admm_opf,
    run_pq_feasible_operating_region,
)


async def _seed_user_env_with_lec(
    db: AsyncSession,
    *,
    email: str,
    transformer_kw: float | None = 85.0,
) -> tuple[User, Environment]:
    user = User(
        email=email,
        password_hash=hash_password("secret1234"),
        name="Test Engineer",
        role=Role.OPERATOR,
    )
    db.add(user)
    await db.flush()

    env = Environment(
        name="Eindhoven LV District",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    bldg = Building(
        name="Block A",
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=650.0,
        environment_id=env.id,
    )
    db.add(bldg)
    await db.flush()

    if transformer_kw is not None:
        lec = LEC(
            name="LEC Feeder 1",
            transformer_capacity_kw=transformer_kw,
            topologies={},
            environment_id=env.id,
        )
        db.add(lec)

    db.add(
        Asset(
            name="Rooftop PV",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=40.0,
            environment_id=env.id,
            building_id=bldg.id,
        )
    )
    db.add(
        Asset(
            name="Community BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=25.0,
            storage_kwh=60.0,
            efficiency=0.95,
            environment_id=env.id,
            building_id=bldg.id,
        )
    )
    await db.commit()
    return user, env


def _base_feeder_dict(*, pcc_s_max_kva: float | None = None) -> dict[str, object]:
    feeder: dict[str, object] = {
        "v_nom_kv": 0.4,
        "v_slack_pu": 1.0,
        "v_min_pu": 0.90,
        "v_max_pu": 1.10,
        "buses": [
            {"bus_id": "B0", "is_slack": True},
            {"bus_id": "B1", "is_slack": False},
            {"bus_id": "B2", "is_slack": False},
        ],
        "branches": [
            {
                "branch_id": "L1",
                "from_bus": "B0",
                "to_bus": "B1",
                "r_ohm": 0.15,
                "x_ohm": 0.07,
                "s_max_kva": 45.0,
            },
            {
                "branch_id": "L2",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_ohm": 0.22,
                "x_ohm": 0.09,
                "s_max_kva": 25.0,
            },
        ],
    }
    if pcc_s_max_kva is not None:
        feeder["pcc_s_max_kva"] = pcc_s_max_kva
    return feeder


async def test_service_hydrates_lec_transformer_capacity_for_admm(
    db: AsyncSession,
) -> None:
    user, env = await _seed_user_env_with_lec(
        db, email="svc-admm@example.com", transformer_kw=85.0
    )
    req = NetworkAdmmOpfRequest.model_validate(
        {
            "environment_id": env.id,
            "feeder": _base_feeder_dict(pcc_s_max_kva=None),
            "buildings": [
                {
                    "building_id": "b1",
                    "bus_id": "B1",
                    "demand_kw": [8.0, 6.0, 12.0, 10.0],
                    "pv_kw": [0.0, 16.0, 14.0, 0.0],
                    "bess": {
                        "capacity_kwh": 20.0,
                        "max_charge_kw": 8.0,
                        "max_discharge_kw": 8.0,
                    },
                    "inverter_s_max_kva": 20.0,
                    "allow_pv_curtailment": True,
                },
                {
                    "building_id": "b2",
                    "bus_id": "B2",
                    "demand_kw": [6.0, 4.0, 10.0, 8.0],
                    "pv_kw": [0.0, 24.0, 20.0, 0.0],
                    "bess": {
                        "capacity_kwh": 25.0,
                        "max_charge_kw": 10.0,
                        "max_discharge_kw": 10.0,
                    },
                    "inverter_s_max_kva": 28.0,
                    "allow_pv_curtailment": True,
                },
            ],
            "import_price_eur_per_kwh": [0.22, 0.18, 0.28, 0.24],
            "export_price_eur_per_kwh": 0.08,
        }
    )
    resp = await run_network_aware_admm_opf(db, user_id=user.id, request=req)
    assert resp.data_source == "database_environment_with_user_feeder"
    assert resp.environment_id == env.id
    assert resp.hydrated_pcc_s_max_kva == pytest.approx(85.0)
    assert resp.converged is True
    assert resp.centralized_reference.admm_vs_centralized_rel_gap < 1e-4
    assert resp.network_aware.voltage_violations == 0
    assert any(
        "Hydrated PCC transformer rating (85.0 kVA)" in n for n in resp.hydration_notes
    )
    assert any("SOLAR_PV 40.0 kW" in n for n in resp.hydration_notes)


async def test_service_hydrates_lec_and_assets_for_pq_for(db: AsyncSession) -> None:
    user, env = await _seed_user_env_with_lec(
        db, email="svc-for@example.com", transformer_kw=72.0
    )
    req = PqFeasibleOperatingRegionRequest.model_validate(
        {
            "environment_id": env.id,
            "feeder": _base_feeder_dict(pcc_s_max_kva=None),
            "ders": [
                {
                    "der_id": "d1",
                    "bus_id": "B1",
                    "p_min_kw": -18.0,
                    "p_max_kw": 12.0,
                    "s_rated_kva": 22.0,
                },
                {
                    "der_id": "d2",
                    "bus_id": "B2",
                    "p_min_kw": -22.0,
                    "p_max_kw": 14.0,
                    "s_rated_kva": 26.0,
                },
            ],
            "n_directions": 24,
        }
    )
    resp = await run_pq_feasible_operating_region(db, user_id=user.id, request=req)
    assert resp.data_source == "database_environment_with_user_feeder"
    assert resp.hydrated_pcc_s_max_kva == pytest.approx(72.0)
    assert resp.network_aware_for.all_vertices_feasible is True
    assert (
        resp.baseline_delta.network_aware_area_kva2
        <= resp.baseline_delta.copper_plate_area_kva2
    )
    assert any("BATTERY 25.0 kW / 60.0 kWh" in n for n in resp.hydration_notes)


async def test_service_rejects_foreign_environment_and_missing_pcc_without_lec(
    db: AsyncSession,
) -> None:
    owner, env = await _seed_user_env_with_lec(
        db, email="owner-nf@example.com", transformer_kw=None
    )
    other = User(
        email="other-nf@example.com",
        password_hash=hash_password("secret1234"),
        name="Other User",
        role=Role.OPERATOR,
    )
    db.add(other)
    await db.commit()

    req = PqFeasibleOperatingRegionRequest.model_validate(
        {
            "environment_id": env.id,
            "feeder": _base_feeder_dict(pcc_s_max_kva=None),
            "ders": [
                {
                    "der_id": "d1",
                    "bus_id": "B1",
                    "p_min_kw": -10.0,
                    "p_max_kw": 10.0,
                    "s_rated_kva": 15.0,
                }
            ],
        }
    )

    # Foreign user gets EnvironmentNotFoundError (404 at API layer)
    with pytest.raises(EnvironmentNotFoundError):
        await run_pq_feasible_operating_region(db, user_id=other.id, request=req)

    # Owner with no LEC and omitted pcc_s_max_kva gets ValueError (never fabricated!)
    with pytest.raises(ValueError, match="no LEC"):
        await run_pq_feasible_operating_region(db, user_id=owner.id, request=req)
