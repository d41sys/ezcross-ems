"""Service layer for LEC P2P double auction & network tariff fairness endpoints.

Handles strict owned-Environment DB hydration (Building names/types and Asset
PV/EV/HP presence) and invokes the pure calculation modules
``p2p_double_auction`` and ``tariff_fairness_simulator``.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType
from app.repositories.asset import get_assets
from app.repositories.building import get_buildings
from app.repositories.environment import get_environment
from app.schemas.community_markets import (
    MAX_COOPERATIVE_CUSTOMERS,
    EnvironmentParticipantHydration,
    HydratedEnvironmentProvenance,
    MechanismBenchmarkSummary,
    P2PAgentSummary,
    P2PAuctionRequest,
    P2PAuctionResponse,
    P2PMechanismLiteral,
    TariffFairnessRequest,
    TariffFairnessResponse,
)
from app.services.calculations.p2p_double_auction import (
    simulate_p2p_community_market,
)
from app.services.calculations.tariff_fairness_simulator import (
    simulate_tariff_fairness_comparison,
)

_BENCHMARK_MECHANISMS: tuple[P2PMechanismLiteral, ...] = (
    "uniform",
    "pay_as_bid",
    "mcafee",
)


def _normalize_key(value: str) -> str:
    return value.strip().lower()


def _enum_str(value: object) -> str:
    return str(value.value if hasattr(value, "value") else value)


def _match_buildings_to_participants(
    participant_ids: list[str],
    buildings: list[Building],
    assets_by_building: dict[int, list[Asset]],
) -> dict[str, EnvironmentParticipantHydration]:
    """Match participant IDs to DB buildings by name/id first, then by order."""
    if not buildings:
        return {}

    by_key: dict[str, Building] = {}
    for b in buildings:
        by_key[_normalize_key(b.name)] = b
        by_key[f"building_{b.id}"] = b
        by_key[str(b.id)] = b

    used_building_ids: set[int] = set()
    matched: dict[str, Building] = {}

    for pid in participant_ids:
        candidate = by_key.get(_normalize_key(pid))
        if candidate is not None and candidate.id not in used_building_ids:
            matched[pid] = candidate
            used_building_ids.add(candidate.id)

    remaining_buildings = [b for b in buildings if b.id not in used_building_ids]
    rem_idx = 0
    for pid in participant_ids:
        if pid in matched:
            continue
        if rem_idx >= len(remaining_buildings):
            break
        matched[pid] = remaining_buildings[rem_idx]
        rem_idx += 1

    hydrated: dict[str, EnvironmentParticipantHydration] = {}
    for pid, building in matched.items():
        b_assets = assets_by_building.get(building.id, [])
        pv_assets = [a for a in b_assets if a.asset_type == AssetType.SOLAR_PV]
        has_pv = len(pv_assets) > 0
        has_ev = any(a.asset_type == AssetType.EV_CHARGER for a in b_assets)
        has_hp = any(a.asset_type == AssetType.HEAT_PUMP for a in b_assets)
        pv_kw = float(sum(float(a.capacity_kw) for a in pv_assets))
        hydrated[pid] = EnvironmentParticipantHydration(
            participant_id=pid,
            building_id=building.id,
            building_name=building.name,
            building_type=_enum_str(building.building_type),
            has_pv=has_pv,
            has_ev=has_ev,
            has_heat_pump=has_hp,
            pv_capacity_kw=pv_kw,
            inferred_prosumer=has_pv,
        )
    return hydrated


class CommunityMarketsService:
    """Orchestrates Community Markets simulations with owned-Environment DB hydration."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _hydrate_from_environment(
        self,
        environment_id: int,
        user_id: int,
        participant_ids: list[str],
    ) -> tuple[
        HydratedEnvironmentProvenance, dict[str, EnvironmentParticipantHydration]
    ]:
        env = await get_environment(self.db, environment_id, user_id=user_id)
        if env is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Environment {environment_id} not found",
            )

        buildings = await get_buildings(
            self.db, environment_id=env.id, skip=0, limit=100
        )
        assets = await get_assets(
            self.db,
            environment_id=env.id,
            skip=0,
            limit=500,
            user_id=user_id,
        )

        assets_by_building: dict[int, list[Asset]] = {}
        for asset in assets:
            if asset.building_id is not None:
                assets_by_building.setdefault(asset.building_id, []).append(asset)

        participant_map = _match_buildings_to_participants(
            participant_ids=participant_ids,
            buildings=buildings,
            assets_by_building=assets_by_building,
        )
        ordered_participants = [
            participant_map[pid] for pid in participant_ids if pid in participant_map
        ]

        provenance = HydratedEnvironmentProvenance(
            environment_id=env.id,
            environment_name=env.name,
            country=_enum_str(env.country),
            buildings_found=len(buildings),
            assets_found=len(assets),
            hydrated_participant_count=len(ordered_participants),
            prosumer_count=sum(
                1 for item in ordered_participants if item.inferred_prosumer
            ),
            participants=ordered_participants,
        )
        return provenance, participant_map

    async def run_p2p_auction(
        self,
        request: P2PAuctionRequest,
        user_id: int,
    ) -> P2PAuctionResponse:
        """Execute a multi-period LEC P2P double auction with optional DB hydration."""
        provenance: HydratedEnvironmentProvenance | None = None
        hydrated_map: dict[str, EnvironmentParticipantHydration] = {}
        if request.environment_id is not None:
            provenance, hydrated_map = await self._hydrate_from_environment(
                environment_id=request.environment_id,
                user_id=user_id,
                participant_ids=[a.agent_id for a in request.agents],
            )

        agent_payloads: list[dict[str, Any]] = []
        explicit_labels: dict[str, str] = {}
        for agent in request.agents:
            hydrated = hydrated_map.get(agent.agent_id)
            if agent.label:
                explicit_labels[agent.agent_id] = agent.label
            elif hydrated is not None:
                explicit_labels[agent.agent_id] = hydrated.building_name
            else:
                explicit_labels[agent.agent_id] = agent.agent_id

            item: dict[str, Any] = {
                "agent_id": agent.agent_id,
                "load_kwh": list(agent.load_kwh),
                "generation_kwh": list(agent.generation_kwh),
                "priority": agent.priority,
            }
            if agent.bus_id is not None:
                item["bus_id"] = agent.bus_id
            if agent.bid_price_eur_per_kwh is not None:
                item["bid_price_eur_per_kwh"] = agent.bid_price_eur_per_kwh
            if agent.ask_price_eur_per_kwh is not None:
                item["ask_price_eur_per_kwh"] = agent.ask_price_eur_per_kwh
            agent_payloads.append(item)

        base_params: dict[str, Any] = {
            "agents": agent_payloads,
            "retail_price_eur_per_kwh": request.retail_price_eur_per_kwh,
            "feed_in_tariff_eur_per_kwh": request.feed_in_tariff_eur_per_kwh,
            "mechanism": request.mechanism,
            "k_factor": request.k_factor,
            "tie_breaking": request.tie_breaking,
            "settlement_rule": request.settlement_rule,
            "dt_hours": request.dt_hours,
            "include_period_results": request.include_period_results,
        }
        if request.network is not None:
            base_params["network"] = request.network

        try:
            primary_result = simulate_p2p_community_market(base_params)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        comparison_rows: list[MechanismBenchmarkSummary] | None = None
        if request.compare_all_mechanisms and request.mechanism != "ptdf_lmp":
            comparison_rows = []
            for mech in _BENCHMARK_MECHANISMS:
                if mech == request.mechanism:
                    mech_res = primary_result
                else:
                    mech_params = {
                        **base_params,
                        "mechanism": mech,
                        "include_period_results": False,
                    }
                    try:
                        mech_res = simulate_p2p_community_market(mech_params)
                    except ValueError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=str(exc),
                        ) from exc
                comparison_rows.append(
                    MechanismBenchmarkSummary(
                        mechanism=mech,
                        total_p2p_traded_kwh=float(mech_res["total_p2p_traded_kwh"]),
                        p2p_community_bill_eur=float(
                            mech_res["p2p_community_bill_eur"]
                        ),
                        community_bill_savings_eur=float(
                            mech_res["community_bill_savings_eur"]
                        ),
                        community_bill_savings_pct=float(
                            mech_res["community_bill_savings_pct"]
                        ),
                        total_social_welfare_eur=float(
                            mech_res["total_social_welfare_eur"]
                        ),
                        total_platform_budget_surplus_eur=float(
                            mech_res["total_platform_budget_surplus_eur"]
                        ),
                        p2p_self_sufficiency_pct=float(
                            mech_res["p2p_self_sufficiency_pct"]
                        ),
                        savings_gini_index=float(mech_res["savings_gini_index"]),
                        savings_jain_fairness_index=float(
                            mech_res["savings_jain_fairness_index"]
                        ),
                        mechanism_is_dsic=bool(
                            mech_res["invariants"]["mechanism_is_dsic"]
                        ),
                        trade_reduced_periods=int(mech_res["trade_reduced_periods"]),
                    )
                )

        enriched_agents: list[P2PAgentSummary] = []
        for raw_summary in primary_result["agent_summaries"]:
            aid = str(raw_summary["agent_id"])
            hydrated = hydrated_map.get(aid)
            enriched_agents.append(
                P2PAgentSummary(
                    **raw_summary,
                    label=explicit_labels.get(aid, aid),
                    building_type=hydrated.building_type if hydrated else None,
                    has_pv=hydrated.has_pv if hydrated else None,
                    has_ev=hydrated.has_ev if hydrated else None,
                    has_heat_pump=hydrated.has_heat_pump if hydrated else None,
                )
            )

        return P2PAuctionResponse(
            **{k: v for k, v in primary_result.items() if k != "agent_summaries"},
            agent_summaries=enriched_agents,
            mechanism_comparison=comparison_rows,
            hydrated_from_environment=provenance,
        )

    async def run_tariff_fairness(
        self,
        request: TariffFairnessRequest,
        user_id: int,
    ) -> TariffFairnessResponse:
        """Compare revenue-adequate network tariffs with distributional & cooperative equity."""
        if (
            request.include_cooperative_allocation is True
            and len(request.customers) > MAX_COOPERATIVE_CUSTOMERS
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"include_cooperative_allocation=True requires at most "
                    f"{MAX_COOPERATIVE_CUSTOMERS} customers (got {len(request.customers)})"
                ),
            )

        provenance: HydratedEnvironmentProvenance | None = None
        hydrated_map: dict[str, EnvironmentParticipantHydration] = {}
        if request.environment_id is not None:
            provenance, hydrated_map = await self._hydrate_from_environment(
                environment_id=request.environment_id,
                user_id=user_id,
                participant_ids=[c.customer_id for c in request.customers],
            )

        customer_payloads: list[dict[str, Any]] = []
        customer_labels: dict[str, str] = {}
        for cust in request.customers:
            hydrated = hydrated_map.get(cust.customer_id)
            if cust.label:
                customer_labels[cust.customer_id] = cust.label
            elif hydrated is not None:
                customer_labels[cust.customer_id] = hydrated.building_name
            else:
                customer_labels[cust.customer_id] = cust.customer_id

            if cust.is_prosumer is not None:
                resolved_prosumer = cust.is_prosumer
            elif hydrated is not None:
                resolved_prosumer = hydrated.inferred_prosumer
            else:
                resolved_prosumer = bool(
                    cust.pv_generation_kw
                    and any(val > 0.0 for val in cust.pv_generation_kw)
                )

            rec: dict[str, Any] = {
                "customer_id": cust.customer_id,
                "load_kw": list(cust.load_kw),
                "is_prosumer": resolved_prosumer,
                "price_elasticity": cust.price_elasticity,
                "marginal_cost_eur_per_kwh": cust.marginal_cost_eur_per_kwh,
            }
            if cust.pv_generation_kw is not None:
                rec["pv_generation_kw"] = list(cust.pv_generation_kw)
            if cust.bess_net_kw is not None:
                rec["bess_net_kw"] = list(cust.bess_net_kw)
            if cust.contracted_capacity_kw is not None:
                rec["contracted_capacity_kw"] = cust.contracted_capacity_kw
            if cust.annual_income_eur is not None:
                rec["annual_income_eur"] = cust.annual_income_eur
            customer_payloads.append(rec)

        effective_include_coop = (
            request.include_cooperative_allocation
            if request.include_cooperative_allocation is not None
            else (len(request.customers) <= MAX_COOPERATIVE_CUSTOMERS)
        )

        payload: dict[str, Any] = {
            "customers": customer_payloads,
            "dso_revenue_requirement_eur": request.dso_revenue_requirement_eur,
            "dt_hours": request.dt_hours,
            "benchmark_tariff": request.benchmark_tariff,
            "coincident_peak_top_k": request.coincident_peak_top_k,
            "use_bidirectional_peak": request.use_bidirectional_peak,
            "two_part_fixed_share": request.two_part_fixed_share,
            "two_part_residual_basis": request.two_part_residual_basis,
            "ramsey_mode": request.ramsey_mode,
            "ramsey_volume_basis": request.ramsey_volume_basis,
            "atkinson_epsilon": request.atkinson_epsilon,
            "include_cooperative_allocation": effective_include_coop,
        }
        if request.tariff_types is not None:
            payload["tariff_types"] = list(request.tariff_types)
        if request.fixed_charge_per_customer_eur is not None:
            payload["fixed_charge_per_customer_eur"] = (
                request.fixed_charge_per_customer_eur
            )
        if request.reference_price_eur_per_kwh is not None:
            payload["reference_price_eur_per_kwh"] = request.reference_price_eur_per_kwh
        if request.cooperative_params is not None:
            coop_cfg = request.cooperative_params.model_dump(exclude_none=True)
            payload["cooperative_params"] = coop_cfg

        try:
            result = simulate_tariff_fairness_comparison(payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return TariffFairnessResponse(
            **result,
            customer_labels=customer_labels,
            hydrated_from_environment=provenance,
        )


def get_community_markets_service(
    db: AsyncSession = Depends(get_db),
) -> CommunityMarketsService:
    """FastAPI dependency factory for CommunityMarketsService."""
    return CommunityMarketsService(db)
