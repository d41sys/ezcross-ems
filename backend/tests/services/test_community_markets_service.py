"""Service-layer tests for CommunityMarketsService (P2P Auction & Tariff Fairness)."""

from __future__ import annotations

import math

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType, BuildingType, Country, EnvironmentType
from app.models.user import User
from app.repositories.asset import create_asset
from app.repositories.building import create_building
from app.repositories.environment import create_environment
from app.schemas.community_markets import (
    P2PAgentInput,
    P2PAuctionRequest,
    TariffCustomerInput,
    TariffFairnessRequest,
)
from app.services.community_markets_service import CommunityMarketsService


async def _create_test_user(db: AsyncSession, email: str) -> User:
    user = User(
        email=email,
        password_hash="hashed-password-placeholder",
        name=email.split("@")[0],
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


def _sample_p2p_agents() -> list[P2PAgentInput]:
    """6-participant Dutch LEC over 8 periods (kWh per period)."""
    return [
        P2PAgentInput(
            agent_id="house_pv_1",
            load_kwh=[0.6, 0.7, 0.9, 1.0, 1.1, 1.4, 2.2, 1.8],
            generation_kwh=[0.0, 0.4, 2.8, 4.6, 5.2, 3.8, 0.5, 0.0],
        ),
        P2PAgentInput(
            agent_id="house_pv_2",
            load_kwh=[0.8, 0.9, 1.0, 1.1, 1.0, 1.5, 2.4, 1.9],
            generation_kwh=[0.0, 0.5, 3.2, 5.0, 5.6, 4.0, 0.6, 0.0],
        ),
        P2PAgentInput(
            agent_id="office_ev",
            load_kwh=[1.2, 2.6, 4.0, 4.4, 4.2, 3.5, 1.8, 1.1],
            generation_kwh=[0.0, 0.2, 0.6, 0.9, 0.8, 0.5, 0.1, 0.0],
        ),
        P2PAgentInput(
            agent_id="apartment_1",
            load_kwh=[1.1, 1.5, 2.1, 2.3, 2.0, 2.4, 3.0, 2.2],
            generation_kwh=[0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        ),
        P2PAgentInput(
            agent_id="apartment_2",
            load_kwh=[0.9, 1.4, 1.9, 2.2, 2.1, 2.3, 2.7, 1.8],
            generation_kwh=[0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        ),
        P2PAgentInput(
            agent_id="school_pv",
            load_kwh=[0.5, 1.8, 3.1, 3.2, 2.9, 1.8, 0.7, 0.5],
            generation_kwh=[0.0, 0.6, 4.0, 6.2, 6.5, 4.8, 0.8, 0.0],
        ),
    ]


def _sample_tariff_customers() -> list[TariffCustomerInput]:
    """6-customer feeder (3 prosumers + 3 non-prosumers) in kW units."""
    return [
        TariffCustomerInput(
            customer_id="prosumer_1",
            load_kw=[1.0, 1.2, 1.5, 1.6, 1.8, 2.2, 3.6, 2.8],
            pv_generation_kw=[0.0, 0.8, 3.4, 5.2, 5.4, 3.2, 0.4, 0.0],
            is_prosumer=True,
            annual_income_eur=68000.0,
        ),
        TariffCustomerInput(
            customer_id="prosumer_2",
            load_kw=[1.1, 1.4, 1.7, 1.9, 2.0, 2.5, 4.1, 3.0],
            pv_generation_kw=[0.0, 0.6, 2.8, 4.6, 4.9, 2.9, 0.3, 0.0],
            is_prosumer=True,
            annual_income_eur=74000.0,
        ),
        TariffCustomerInput(
            customer_id="prosumer_3",
            load_kw=[0.9, 1.1, 1.4, 1.5, 1.7, 2.1, 3.4, 2.5],
            pv_generation_kw=[0.0, 0.5, 2.6, 4.0, 4.2, 2.5, 0.2, 0.0],
            is_prosumer=True,
            annual_income_eur=62000.0,
        ),
        TariffCustomerInput(
            customer_id="consumer_1",
            load_kw=[1.2, 1.5, 1.8, 1.9, 2.0, 2.6, 3.5, 2.4],
            pv_generation_kw=[0.0] * 8,
            is_prosumer=False,
            annual_income_eur=34000.0,
        ),
        TariffCustomerInput(
            customer_id="consumer_2",
            load_kw=[1.0, 1.3, 1.6, 1.7, 1.8, 2.3, 3.1, 2.1],
            pv_generation_kw=[0.0] * 8,
            is_prosumer=False,
            annual_income_eur=29000.0,
        ),
        TariffCustomerInput(
            customer_id="consumer_3",
            load_kw=[1.3, 1.6, 2.0, 2.1, 2.2, 2.8, 3.8, 2.6],
            pv_generation_kw=[0.0] * 8,
            is_prosumer=False,
            annual_income_eur=41000.0,
        ),
    ]


@pytest.mark.asyncio
async def test_p2p_auction_invariants_and_mechanism_benchmark(
    db: AsyncSession,
) -> None:
    user = await _create_test_user(db, "p2p-svc@example.com")
    service = CommunityMarketsService(db)
    req = P2PAuctionRequest(
        agents=_sample_p2p_agents(),
        retail_price_eur_per_kwh=0.32,
        feed_in_tariff_eur_per_kwh=0.08,
        mechanism="uniform",
        k_factor=0.5,
        dt_hours=1.0,
        include_period_results=True,
        compare_all_mechanisms=True,
    )

    resp = await service.run_p2p_auction(req, user_id=user.id)

    assert resp.mechanism == "uniform"
    assert resp.total_p2p_traded_kwh > 0.0
    assert resp.p2p_community_bill_eur <= resp.baseline_community_bill_eur + 1e-9
    assert resp.community_bill_savings_eur > 0.0
    assert resp.invariants.all_periods_volume_balanced is True
    assert resp.invariants.all_periods_individually_rational is True
    assert resp.invariants.all_periods_weakly_budget_balanced is True
    assert resp.invariants.max_volume_imbalance_kwh <= 1e-9
    assert resp.period_results is not None
    assert len(resp.period_results) == 8

    assert resp.mechanism_comparison is not None
    bench_mechs = [row.mechanism for row in resp.mechanism_comparison]
    assert bench_mechs == ["uniform", "pay_as_bid", "mcafee"]
    mcafee_row = next(
        row for row in resp.mechanism_comparison if row.mechanism == "mcafee"
    )
    assert mcafee_row.mechanism_is_dsic is True


@pytest.mark.asyncio
async def test_p2p_auction_hydrates_owned_environment_and_rejects_foreign(
    db: AsyncSession,
) -> None:
    owner = await _create_test_user(db, "p2p-owner@example.com")
    other = await _create_test_user(db, "p2p-other@example.com")
    env = await create_environment(
        db,
        user_id=owner.id,
        name="Eindhoven Solar LEC",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
    )
    b1 = await create_building(
        db,
        environment_id=env.id,
        name="Villa Rooftop",
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=180.0,
    )
    b2 = await create_building(
        db,
        environment_id=env.id,
        name="Neighborhood Hub",
        building_type=BuildingType.OFFICE,
        floor_area_m2=420.0,
    )
    await create_asset(
        db,
        environment_id=env.id,
        building_id=b1.id,
        name="Roof PV 10kW",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=10.0,
    )
    await create_asset(
        db,
        environment_id=env.id,
        building_id=b2.id,
        name="EV Charger 22kW",
        asset_type=AssetType.EV_CHARGER,
        capacity_kw=22.0,
    )
    await create_asset(
        db,
        environment_id=env.id,
        building_id=b2.id,
        name="Heat Pump 12kW",
        asset_type=AssetType.HEAT_PUMP,
        capacity_kw=12.0,
    )

    service = CommunityMarketsService(db)
    agents = _sample_p2p_agents()[:2]
    req = P2PAuctionRequest(
        environment_id=env.id,
        agents=agents,
        retail_price_eur_per_kwh=0.30,
        feed_in_tariff_eur_per_kwh=0.07,
        mechanism="uniform",
        compare_all_mechanisms=False,
    )

    resp = await service.run_p2p_auction(req, user_id=owner.id)
    assert resp.hydrated_from_environment is not None
    assert resp.hydrated_from_environment.environment_id == env.id
    assert resp.hydrated_from_environment.environment_name == "Eindhoven Solar LEC"
    assert resp.hydrated_from_environment.buildings_found == 2
    assert resp.hydrated_from_environment.assets_found == 3
    assert resp.hydrated_from_environment.prosumer_count == 1
    assert resp.agent_summaries[0].label == "Villa Rooftop"
    assert resp.agent_summaries[0].has_pv is True
    assert resp.agent_summaries[1].label == "Neighborhood Hub"
    assert resp.agent_summaries[1].has_ev is True
    assert resp.agent_summaries[1].has_heat_pump is True

    with pytest.raises(HTTPException) as exc_info:
        await service.run_p2p_auction(req, user_id=other.id)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_tariff_fairness_invariants_shapley_and_db_prosumer_hydration(
    db: AsyncSession,
) -> None:
    owner = await _create_test_user(db, "tariff-owner@example.com")
    env = await create_environment(
        db,
        user_id=owner.id,
        name="Brabant LV Feeder",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
    )
    b_pv = await create_building(
        db,
        environment_id=env.id,
        name="Prosumer Row A",
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=150.0,
    )
    b_load = await create_building(
        db,
        environment_id=env.id,
        name="Tenant Flat B",
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=90.0,
    )
    await create_asset(
        db,
        environment_id=env.id,
        building_id=b_pv.id,
        name="PV Array 8kW",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=8.0,
    )

    service = CommunityMarketsService(db)
    customers = _sample_tariff_customers()
    # Leave is_prosumer=None on first 2 customers so DB hydration resolves them
    customers[0] = customers[0].model_copy(update={"is_prosumer": None})
    customers[1] = customers[1].model_copy(update={"is_prosumer": None})

    req = TariffFairnessRequest(
        environment_id=env.id,
        customers=customers,
        dso_revenue_requirement_eur=1200.0,
        dt_hours=1.0,
        include_cooperative_allocation=True,
    )

    resp = await service.run_tariff_fairness(req, user_id=owner.id)
    assert resp.all_revenue_adequate is True
    assert len(resp.scorecard) == 6
    assert len(resp.pareto_frontier) >= 1

    # Verify DB hydration labels & prosumer inference (b_pv has PV, b_load does not)
    assert resp.hydrated_from_environment is not None
    assert resp.customer_labels["prosumer_1"] == b_pv.name
    assert resp.customer_labels["prosumer_2"] == b_load.name
    bills = resp.tariffs["volumetric_net"]["customer_bills"]
    by_id = {row["customer_id"]: row for row in bills}
    assert by_id["prosumer_1"]["is_prosumer"] is True
    assert by_id["prosumer_2"]["is_prosumer"] is False

    # Verify pv_generation_kw actually lowered prosumer_1 net import vs gross demand
    assert (
        by_id["prosumer_1"]["net_import_kwh"] < by_id["prosumer_1"]["gross_demand_kwh"]
    )

    # Verify exact Shapley efficiency: sum(shapley) == grand_coalition_cost_eur
    coop = resp.cooperative_allocation
    assert coop is not None
    shapley_sum = math.fsum(coop["shapley"]["allocation_vector"])
    assert math.isclose(
        shapley_sum, coop["grand_coalition_cost_eur"], rel_tol=1e-9, abs_tol=1e-7
    )
    assert coop["nucleolus"] is not None


@pytest.mark.asyncio
async def test_tariff_fairness_cooperative_guard_over_12_customers(
    db: AsyncSession,
) -> None:
    user = await _create_test_user(db, "tariff-many@example.com")
    service = CommunityMarketsService(db)
    many_customers = [
        TariffCustomerInput(
            customer_id=f"cust_{i}",
            load_kw=[1.0 + 0.1 * i, 1.5, 2.0, 2.5],
            pv_generation_kw=[0.0, 1.0, 2.0, 0.5] if i % 2 == 0 else [0.0] * 4,
            is_prosumer=(i % 2 == 0),
        )
        for i in range(13)
    ]

    # Explicit True with N=13 must be rejected at schema validation
    with pytest.raises(ValueError, match="at most 12 customers"):
        TariffFairnessRequest(
            customers=many_customers,
            dso_revenue_requirement_eur=500.0,
            include_cooperative_allocation=True,
        )

    # Omitted (None) with N=13 safely defaults to False and succeeds
    req_auto = TariffFairnessRequest(
        customers=many_customers,
        dso_revenue_requirement_eur=500.0,
    )
    resp = await service.run_tariff_fairness(req_auto, user_id=user.id)
    assert resp.all_revenue_adequate is True
    assert resp.cooperative_allocation is None
