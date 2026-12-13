"""Service layer for European grid congestion screening, GOPACS/ATR85, and cable pooling."""

from __future__ import annotations

import math
from typing import Any

from fastapi import Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.schemas.grid_congestion import (
    CablePoolingBaselineDelta,
    CablePoolingConservation,
    CablePoolingEnergySummary,
    CablePoolingFinancialSummary,
    CablePoolingKpis,
    CablePoolingMetadata,
    CablePoolingStudyRequest,
    CablePoolingStudyResponse,
    CablePoolingTimeseries,
    FeederHostingBaselineDelta,
    FeederHostingStudyRequest,
    FeederHostingStudyResponse,
    FeederStudySummary,
    GopacsAtr85BaselineDelta,
    GopacsAtr85StudyRequest,
    GopacsAtr85StudyResponse,
    GridEnvironmentContext,
    HostingCapacitySummary,
)
from app.services.calculations.cable_pooling_hybrid import simulate_cable_pooling_hybrid
from app.services.calculations.feeder_power_flow import (
    compute_hosting_capacity,
    evaluate_feeder_study,
)
from app.services.calculations.gopacs_congestion import evaluate_dso_congestion_study


class GridCongestionService:
    """Orchestrates DB hydration, ownership checks, and pure congestion calculations."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _load_environment_context(
        self,
        environment_id: int | None,
        user_id: int,
    ) -> GridEnvironmentContext:
        """Load owned environment's LEC/building/asset context or raise 404 on foreign/missing ID."""
        if environment_id is None:
            return GridEnvironmentContext(data_source="user_input")

        env_result = await self._db.execute(
            select(Environment).where(
                Environment.id == environment_id,
                Environment.user_id == user_id,
            )
        )
        environment = env_result.scalar_one_or_none()
        if environment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )

        building_count_result = await self._db.execute(
            select(func.count(Building.id)).where(
                Building.environment_id == environment.id
            )
        )
        building_count = int(building_count_result.scalar_one() or 0)

        lecs_result = await self._db.execute(
            select(LEC.transformer_capacity_kw).where(
                LEC.environment_id == environment.id
            )
        )
        lec_caps = [
            float(val)
            for val in lecs_result.scalars().all()
            if val is not None and float(val) > 0.0
        ]
        lec_tx_kw: float | None = math.fsum(lec_caps) if lec_caps else None

        assets_result = await self._db.execute(
            select(Asset.asset_type, Asset.capacity_kw, Asset.storage_kwh).where(
                Asset.environment_id == environment.id
            )
        )
        pv_caps: list[float] = []
        bess_powers: list[float] = []
        bess_energies: list[float] = []
        for asset_type, capacity_kw, storage_kwh in assets_result.all():
            if asset_type == AssetType.SOLAR_PV and capacity_kw is not None:
                pv_caps.append(float(capacity_kw))
            elif asset_type == AssetType.BATTERY:
                if capacity_kw is not None:
                    bess_powers.append(float(capacity_kw))
                if storage_kwh is not None:
                    bess_energies.append(float(storage_kwh))

        solar_pv_kw: float | None = math.fsum(pv_caps) if pv_caps else None
        bess_power_kw: float | None = math.fsum(bess_powers) if bess_powers else None
        bess_energy_kwh: float | None = (
            math.fsum(bess_energies) if bess_energies else None
        )

        notes: list[str] = [
            f"Loaded environment '{environment.name}' ({environment.country.value}, {building_count} buildings)."
        ]
        if lec_tx_kw is not None:
            notes.append(f"LEC transformer capacity from database: {lec_tx_kw:.1f} kW.")
        if solar_pv_kw is not None:
            notes.append(f"Installed Solar PV from database: {solar_pv_kw:.1f} kW.")
        if bess_energy_kwh is not None or bess_power_kw is not None:
            notes.append(
                "Installed BESS from database: "
                f"{(bess_energy_kwh or 0.0):.1f} kWh / {(bess_power_kw or 0.0):.1f} kW."
            )

        return GridEnvironmentContext(
            environment_id=environment.id,
            environment_name=environment.name,
            country=environment.country.value,
            building_count=building_count,
            lec_transformer_capacity_kw=lec_tx_kw,
            solar_pv_capacity_kw=solar_pv_kw,
            bess_power_kw=bess_power_kw,
            bess_energy_kwh=bess_energy_kwh,
            data_source="environment_hydrated",
            hydration_notes=notes,
        )

    async def run_feeder_hosting_study(
        self,
        request: FeederHostingStudyRequest,
        user_id: int,
    ) -> FeederHostingStudyResponse:
        """Run unity-PF baseline vs Volt-Var radial feeder power flow + nodal hosting capacity."""
        env_ctx = await self._load_environment_context(request.environment_id, user_id)

        feeder_dict: dict[str, Any] = request.feeder.model_dump(exclude_none=True)
        if (
            "s_rated_kva" not in feeder_dict
            and env_ctx.lec_transformer_capacity_kw is not None
            and env_ctx.lec_transformer_capacity_kw > 0.0
        ):
            feeder_dict["s_rated_kva"] = env_ctx.lec_transformer_capacity_kw
            env_ctx.hydration_notes.append(
                "Applied LEC transformer capacity as feeder transformer rating "
                f"({env_ctx.lec_transformer_capacity_kw:.1f} kVA) without modifying line impedances."
            )
        elif env_ctx.environment_id is not None:
            env_ctx.hydration_notes.append(
                "Feeder impedances and transformer rating retained from user topology input."
            )

        profiles_dict: dict[str, Any] = request.profiles.model_dump(exclude_none=True)
        vv_dict: dict[str, Any] | None = (
            request.volt_var_config.model_dump(exclude_none=True)
            if request.volt_var_config is not None
            else None
        )

        try:
            baseline_study = evaluate_feeder_study(
                feeder_dict,
                profiles_dict,
                dt_hours=request.dt_hours,
                volt_var_enabled=False,
                include_timeseries=request.include_timeseries,
            )
            if request.volt_var_enabled:
                active_study = evaluate_feeder_study(
                    feeder_dict,
                    profiles_dict,
                    dt_hours=request.dt_hours,
                    volt_var_enabled=True,
                    volt_var_config=vv_dict,
                    include_timeseries=request.include_timeseries,
                )
            else:
                active_study = baseline_study

            hosting = compute_hosting_capacity(
                feeder_dict,
                target_buses=request.target_buses,
                ev_power_factor=request.ev_power_factor,
                volt_var_enabled=True,
                volt_var_config=vv_dict,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        base_v_max = baseline_study.get("v_max_pu")
        act_v_max = active_study.get("v_max_pu")
        v_max_reduction_pu = (
            float(base_v_max) - float(act_v_max)
            if base_v_max is not None and act_v_max is not None
            else 0.0
        )

        bus_entries = list(hosting.get("buses", {}).values())
        unity_vals = [
            float(entry["pv_hosting_capacity_unity_pf_kw"]) for entry in bus_entries
        ]
        vv_vals = [
            float(entry["pv_hosting_capacity_volt_var_kw"])
            for entry in bus_entries
            if entry.get("pv_hosting_capacity_volt_var_kw") is not None
        ]
        bottleneck_unity_kw = min(unity_vals) if unity_vals else 0.0
        bottleneck_vv_kw = min(vv_vals) if vv_vals else bottleneck_unity_kw
        pv_hosting_uplift_kw = bottleneck_vv_kw - bottleneck_unity_kw
        pv_hosting_uplift_pct = (
            (100.0 * pv_hosting_uplift_kw) / bottleneck_unity_kw
            if bottleneck_unity_kw > 0.0
            else 0.0
        )

        delta = FeederHostingBaselineDelta(
            en50160_compliance_delta_pct=float(active_study["en50160_compliance_pct"])
            - float(baseline_study["en50160_compliance_pct"]),
            v_max_reduction_pu=v_max_reduction_pu,
            pv_hosting_uplift_kw=pv_hosting_uplift_kw,
            pv_hosting_uplift_pct=pv_hosting_uplift_pct,
            bottleneck_pv_unity_pf_kw=bottleneck_unity_kw,
            bottleneck_pv_volt_var_kw=bottleneck_vv_kw,
            energy_reconciled=bool(
                baseline_study["energy_reconciled"]
                and active_study["energy_reconciled"]
            ),
        )

        return FeederHostingStudyResponse(
            environment_context=env_ctx,
            v_min_pu=float(request.feeder.v_min_pu),
            v_max_pu=float(request.feeder.v_max_pu),
            volt_var_enabled=request.volt_var_enabled,
            baseline_study=FeederStudySummary.model_validate(baseline_study),
            active_study=FeederStudySummary.model_validate(active_study),
            hosting_capacity=HostingCapacitySummary.model_validate(hosting),
            baseline_delta=delta,
        )

    async def run_gopacs_atr85_study(
        self,
        request: GopacsAtr85StudyRequest,
        user_id: int,
    ) -> GopacsAtr85StudyResponse:
        """Run unified GOPACS IDCONS + ATR85/TDTR DOE study with Art. 13-only baseline delta."""
        env_ctx = await self._load_environment_context(request.environment_id, user_id)

        payload: dict[str, Any] = {
            "mtu_hours": request.mtu_hours,
            "art13_compensation_eur_per_mwh": request.art13_compensation_eur_per_mwh,
            "timestep_hours": request.timestep_hours,
            "non_firm_hour_budget_fraction": request.non_firm_hour_budget_fraction,
            "include_timeseries": request.include_timeseries,
            "idcons_mtus": [
                mtu.model_dump(exclude_none=True) for mtu in request.idcons_mtus
            ],
            "flexible_connections": [
                site.model_dump(exclude_none=True)
                for site in request.flexible_connections
            ],
        }
        if request.congested_zone_id is not None:
            payload["congested_zone_id"] = request.congested_zone_id
        if request.max_spread_eur_per_mwh is not None:
            payload["max_spread_eur_per_mwh"] = request.max_spread_eur_per_mwh

        try:
            study = evaluate_dso_congestion_study(payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        # Baseline: what the DSO would pay if all congestion relief had been
        # enforced as involuntary EU 2019/943 Art. 13 curtailment.
        baseline_cost_terms: list[float] = []
        for idx, mtu_res in enumerate(study["mtu_results"]):
            mtu_in = request.idcons_mtus[idx]
            rate = (
                mtu_in.art13_compensation_eur_per_mwh
                if mtu_in.art13_compensation_eur_per_mwh is not None
                else request.art13_compensation_eur_per_mwh
            )
            baseline_cost_terms.append(float(mtu_res["required_relief_mwh"]) * rate)

        for idx, site_res in enumerate(study["site_results"]):
            site_in = request.flexible_connections[idx]
            rate = (
                site_in.art13_compensation_eur_per_mwh
                if site_in.art13_compensation_eur_per_mwh is not None
                else request.art13_compensation_eur_per_mwh
            )
            baseline_cost_terms.append(
                (float(site_res["total_curtailed_kwh"]) / 1000.0) * rate
            )

        art13_only_baseline_cost_eur = math.fsum(baseline_cost_terms)
        actual_total_dso_cost_eur = float(study["total_dso_cost_eur"])
        dso_savings_eur = art13_only_baseline_cost_eur - actual_total_dso_cost_eur
        dso_savings_pct = (
            (100.0 * dso_savings_eur) / art13_only_baseline_cost_eur
            if art13_only_baseline_cost_eur > 0.0
            else 0.0
        )

        delta = GopacsAtr85BaselineDelta(
            market_relief_mwh=float(study["market_based_relief_mwh"]),
            contractual_atr85_relief_mwh=float(study["contractual_flex_relief_mwh"]),
            art13_mandatory_relief_mwh=float(study["art13_mandatory_relief_mwh"]),
            art13_only_baseline_cost_eur=art13_only_baseline_cost_eur,
            actual_total_dso_cost_eur=actual_total_dso_cost_eur,
            dso_cost_vs_art13_only_savings_eur=dso_savings_eur,
            dso_cost_savings_pct=dso_savings_pct,
            all_reconciled=bool(study["all_reconciled"]),
        )

        return GopacsAtr85StudyResponse.model_validate(
            {
                "environment_context": env_ctx,
                **study,
                "baseline_delta": delta,
            }
        )

    async def run_cable_pooling_study(
        self,
        request: CablePoolingStudyRequest,
        user_id: int,
    ) -> CablePoolingStudyResponse:
        """Hydrate optional DB PV/BESS/LEC limits and run hybrid cable pooling simulation."""
        env_ctx = await self._load_environment_context(request.environment_id, user_id)

        params: dict[str, Any] = request.model_dump(
            exclude={"environment_id", "include_timeseries"},
            exclude_none=True,
        )

        if (
            "pv_installed_kwp" not in params
            and env_ctx.solar_pv_capacity_kw is not None
            and env_ctx.solar_pv_capacity_kw > 0.0
        ):
            params["pv_installed_kwp"] = env_ctx.solar_pv_capacity_kw
            env_ctx.hydration_notes.append(
                f"Hydrated pv_installed_kwp={env_ctx.solar_pv_capacity_kw:.1f} kWp from environment SOLAR_PV assets."
            )

        if (
            "bess_energy_kwh" not in params
            and env_ctx.bess_energy_kwh is not None
            and env_ctx.bess_energy_kwh > 0.0
        ):
            params["bess_energy_kwh"] = env_ctx.bess_energy_kwh
            env_ctx.hydration_notes.append(
                f"Hydrated bess_energy_kwh={env_ctx.bess_energy_kwh:.1f} kWh from environment BATTERY assets."
            )

        if (
            "bess_power_kw" not in params
            and env_ctx.bess_power_kw is not None
            and env_ctx.bess_power_kw > 0.0
        ):
            params["bess_power_kw"] = env_ctx.bess_power_kw
            env_ctx.hydration_notes.append(
                f"Hydrated bess_power_kw={env_ctx.bess_power_kw:.1f} kW from environment BATTERY assets."
            )

        if (
            "grid_export_limit_kw" not in params
            and env_ctx.lec_transformer_capacity_kw is not None
            and env_ctx.lec_transformer_capacity_kw > 0.0
        ):
            params["grid_export_limit_kw"] = env_ctx.lec_transformer_capacity_kw
            env_ctx.hydration_notes.append(
                f"Hydrated grid_export_limit_kw={env_ctx.lec_transformer_capacity_kw:.1f} kW from environment LEC transformer."
            )

        if "grid_export_limit_kw" not in params:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="grid_export_limit_kw is required when no environment LEC transformer capacity is available",
            )

        params.setdefault("bess_energy_kwh", 0.0)
        params.setdefault("bess_power_kw", 0.0)

        try:
            result = simulate_cable_pooling_hybrid(params)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        energy = result["energy_summary"]
        fin = result["financial_summary"]
        kpis = result["cable_pooling_kpis"]
        cons = result["conservation"]

        delta = CablePoolingBaselineDelta(
            recovered_curtailment_mwh=float(energy["recovered_curtailment_mwh"]),
            recovered_curtailment_pct=float(energy["recovered_curtailment_pct"]),
            curtailment_rate_delta_pct=float(energy["curtailment_rate_pct"])
            - float(energy["baseline_curtailment_rate_pct"]),
            net_revenue_delta_eur=float(fin["bess_value_uplift_eur"]),
            negative_price_loss_avoided_eur=float(
                fin["negative_price_loss_avoided_eur"]
            ),
            deferred_grid_capex_eur=float(kpis["avoided_grid_expansion_capex_eur"]),
            connection_utilization_uplift_cable_pooling_pp=float(
                kpis["connection_utilization_uplift_cable_pooling_pp"]
            ),
            connection_utilization_uplift_bess_pp=float(
                kpis["connection_utilization_uplift_bess_pp"]
            ),
            all_conserved=bool(cons["all_balances_conserved"]),
        )

        return CablePoolingStudyResponse(
            environment_context=env_ctx,
            timeseries=(
                CablePoolingTimeseries.model_validate(result["timeseries"])
                if request.include_timeseries
                else None
            ),
            energy_summary=CablePoolingEnergySummary.model_validate(energy),
            financial_summary=CablePoolingFinancialSummary.model_validate(fin),
            cable_pooling_kpis=CablePoolingKpis.model_validate(kpis),
            conservation=CablePoolingConservation.model_validate(cons),
            metadata=CablePoolingMetadata.model_validate(result["metadata"]),
            baseline_delta=delta,
        )


def get_grid_congestion_service(
    db: AsyncSession = Depends(get_db),
) -> GridCongestionService:
    """FastAPI dependency provider for GridCongestionService."""
    return GridCongestionService(db)
