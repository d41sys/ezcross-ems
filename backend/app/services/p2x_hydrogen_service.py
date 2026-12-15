"""Service layer for P2X green hydrogen value chain, gas blending, and HRS."""

from __future__ import annotations

import asyncio
import math
from typing import Any, Literal

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.enums import AssetType, Country
from app.models.environment import Environment
from app.repositories.asset import get_assets
from app.repositories.environment import get_environment
from app.schemas.p2x_hydrogen import (
    HydratedEnvironmentInfo,
    HydrogenRefuelingStationRequest,
    HydrogenRefuelingStationResponse,
    HydrogenValueChainBaselineDelta,
    HydrogenValueChainRequest,
    HydrogenValueChainResponse,
    PowerToGasBlendingRequest,
    PowerToGasBlendingResponse,
)
from app.services.calculations.hydrogen_refueling_station import (
    calculate_hydrogen_refueling_station,
)
from app.services.calculations.hydrogen_value_chain import (
    evaluate_hydrogen_value_chain,
)
from app.services.calculations.power_to_gas_blending import (
    calculate_power_to_gas_blending,
)

COUNTRY_GRID_EF_KG_CO2E_PER_KWH: dict[Country, float] = {
    Country.NL: 0.28,
    Country.SE: 0.04,
    Country.BE: 0.16,
}

COUNTRY_DEFAULT_GAS_GRID_SPEC: dict[Country, Literal["H_gas", "L_gas"]] = {
    Country.NL: "L_gas",
    Country.SE: "H_gas",
    Country.BE: "H_gas",
}

DEFAULT_VALUE_CHAIN_GRID_EF = 0.28
DEFAULT_HRS_GRID_EF = 0.25
DEFAULT_GAS_GRID_SPEC: Literal["H_gas", "L_gas"] = "L_gas"
DEFAULT_BASELINE_GRID_PRICE_FLOOR = 0.085
UNCONSTRAINED_GRID_BASELINE_LABEL = "Unconstrained grid-powered electrolysis"


class EnvironmentNotFoundError(Exception):
    """Raised when a requested environment does not exist or is not owned by the user."""


class P2xHydrogenService:
    """Orchestrates DB environment hydration and pure P2X calculation engines."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _load_owned_environment(
        self,
        environment_id: int | None,
        user_id: int,
    ) -> tuple[Environment | None, float]:
        if environment_id is None:
            return None, 0.0

        env = await get_environment(self._db, environment_id)
        if env is None or env.user_id != user_id:
            raise EnvironmentNotFoundError(f"Environment {environment_id} not found")

        assets = await get_assets(self._db, environment_id, skip=0, limit=500)
        solar_pv_kw = math.fsum(
            float(asset.capacity_kw)
            for asset in assets
            if asset.asset_type == AssetType.SOLAR_PV
        )
        return env, solar_pv_kw

    @staticmethod
    def _build_provenance(
        env: Environment | None,
        solar_pv_kw: float,
        applied_defaults: list[str],
    ) -> HydratedEnvironmentInfo | None:
        if env is None:
            return None
        return HydratedEnvironmentInfo(
            environment_id=env.id,
            environment_name=env.name,
            country=str(env.country.value),
            solar_pv_capacity_kw=solar_pv_kw,
            applied_defaults=applied_defaults,
        )

    async def evaluate_value_chain(
        self,
        request: HydrogenValueChainRequest,
        user_id: int,
    ) -> HydrogenValueChainResponse:
        """Evaluate green hydrogen value chain alongside an unconstrained grid baseline."""
        env, solar_pv_kw = await self._load_owned_environment(
            request.environment_id, user_id
        )
        applied_defaults: list[str] = []

        if request.grid_ef_kg_co2e_per_kwh is not None:
            grid_ef = request.grid_ef_kg_co2e_per_kwh
        elif env is not None:
            grid_ef = COUNTRY_GRID_EF_KG_CO2E_PER_KWH.get(
                env.country, DEFAULT_VALUE_CHAIN_GRID_EF
            )
            applied_defaults.append("grid_ef_kg_co2e_per_kwh")
        else:
            grid_ef = DEFAULT_VALUE_CHAIN_GRID_EF

        initial_soc_fraction = request.initial_storage_kg / request.storage_capacity_kg
        min_soc_fraction = min(0.10, initial_soc_fraction)

        storage_cfg: dict[str, Any] = {
            "storage_capacity_kg": request.storage_capacity_kg,
            "initial_soc_fraction": initial_soc_fraction,
            "min_soc_fraction": min_soc_fraction,
            "storage_pressure_bar": request.storage_pressure_bar,
        }
        if request.h2_demand_kg is not None:
            storage_cfg["h2_demand_kg"] = list(request.h2_demand_kg)

        rfnbo_cfg: dict[str, Any] = {
            "temporal_correlation": request.temporal_correlation,
            "additionality_met": request.additionality_met,
            "geographical_correlation_met": request.geographical_correlation_met,
            "grid_emission_factor_kg_co2e_per_kwh": grid_ef,
        }
        if request.renewable_avail_kwh is not None:
            rfnbo_cfg["renewable_avail_kwh"] = list(request.renewable_avail_kwh)

        economics_cfg: dict[str, Any] = {
            "electricity_price_eur_per_kwh": request.electricity_price_eur_per_kwh,
            "project_lifetime_years": request.project_lifetime_years,
            "discount_rate": request.discount_rate,
            "heat_credit_eur_per_kwh": request.heat_credit_eur_per_kwh,
            "o2_credit_eur_per_kg": request.o2_credit_eur_per_kg,
        }

        scenario_params: dict[str, Any] = {
            "electrolyser": {
                "available_power_kw": list(request.available_power_kw),
                "rated_capacity_kw": request.rated_capacity_kw,
                "technology": request.technology,
                "timestep_hours": request.timestep_hours,
                "waste_heat_recovery_fraction": request.waste_heat_recovery_fraction,
            },
            "storage": storage_cfg,
            "rfnbo": rfnbo_cfg,
            "economics": economics_cfg,
            "annualize": request.annualize,
        }

        n_steps = len(request.available_power_kw)
        baseline_grid_price = (
            request.baseline_grid_price_eur_per_kwh
            if request.baseline_grid_price_eur_per_kwh is not None
            else max(
                request.electricity_price_eur_per_kwh,
                DEFAULT_BASELINE_GRID_PRICE_FLOOR,
            )
        )
        baseline_params: dict[str, Any] = {
            "electrolyser": {
                "available_power_kw": [request.rated_capacity_kw] * n_steps,
                "rated_capacity_kw": request.rated_capacity_kw,
                "technology": request.technology,
                "timestep_hours": request.timestep_hours,
                "waste_heat_recovery_fraction": request.waste_heat_recovery_fraction,
            },
            "storage": dict(storage_cfg),
            "rfnbo": {
                "temporal_correlation": request.temporal_correlation,
                "additionality_met": request.additionality_met,
                "geographical_correlation_met": request.geographical_correlation_met,
                "grid_emission_factor_kg_co2e_per_kwh": grid_ef,
                "renewable_avail_kwh": [0.0] * n_steps,
            },
            "economics": {
                **economics_cfg,
                "electricity_price_eur_per_kwh": baseline_grid_price,
            },
            "annualize": request.annualize,
        }

        def _run_both() -> tuple[dict[str, Any], dict[str, Any]]:
            scenario_out = evaluate_hydrogen_value_chain(scenario_params)
            baseline_out = evaluate_hydrogen_value_chain(baseline_params)
            return scenario_out, baseline_out

        scenario_res, baseline_res = await asyncio.to_thread(_run_both)

        s_sum = scenario_res["summary"]
        b_sum = baseline_res["summary"]
        baseline_delta = HydrogenValueChainBaselineDelta(
            baseline_label=UNCONSTRAINED_GRID_BASELINE_LABEL,
            baseline_electricity_price_eur_per_kwh=baseline_grid_price,
            baseline_net_lcoh_eur_per_kg=float(b_sum["net_lcoh_eur_per_kg"]),
            baseline_ghg_intensity_kg_co2e_per_kg_h2=float(
                b_sum["ghg_intensity_kg_co2e_per_kg_h2"]
            ),
            baseline_rfnbo_share=float(b_sum["rfnbo_share"]),
            baseline_rfnbo_compliant=bool(b_sum["rfnbo_compliant"]),
            lcoh_delta_eur_per_kg=float(s_sum["net_lcoh_eur_per_kg"])
            - float(b_sum["net_lcoh_eur_per_kg"]),
            ghg_intensity_delta_kg_co2e_per_kg_h2=float(
                s_sum["ghg_intensity_kg_co2e_per_kg_h2"]
            )
            - float(b_sum["ghg_intensity_kg_co2e_per_kg_h2"]),
            rfnbo_share_delta=float(s_sum["rfnbo_share"]) - float(b_sum["rfnbo_share"]),
        )

        return HydrogenValueChainResponse(
            electrolyser=scenario_res["electrolyser"],
            storage=scenario_res["storage"],
            rfnbo=scenario_res["rfnbo"],
            lcoh=scenario_res["lcoh"],
            annualization_factor=float(scenario_res["annualization_factor"]),
            all_reconciled=bool(scenario_res["all_reconciled"]),
            summary=scenario_res["summary"],
            baseline_delta=baseline_delta,
            hydrated_from_environment=self._build_provenance(
                env, solar_pv_kw, applied_defaults
            ),
        )

    async def evaluate_gas_blending(
        self,
        request: PowerToGasBlendingRequest,
        user_id: int,
    ) -> PowerToGasBlendingResponse:
        """Evaluate ISO 6976 H2 gas blending, Sabatier methanation, and linepack."""
        env, solar_pv_kw = await self._load_owned_environment(
            request.environment_id, user_id
        )
        applied_defaults: list[str] = []

        if request.grid_spec is not None:
            resolved_grid_spec: Literal["H_gas", "L_gas", "custom"] = request.grid_spec
        elif env is not None:
            resolved_grid_spec = COUNTRY_DEFAULT_GAS_GRID_SPEC.get(
                env.country, DEFAULT_GAS_GRID_SPEC
            )
            applied_defaults.append("grid_spec")
        else:
            resolved_grid_spec = DEFAULT_GAS_GRID_SPEC

        params: dict[str, Any] = {
            "elec_price_eur_per_kwh": list(request.elec_price_eur_per_kwh),
            "gas_demand_kw_th": list(request.gas_demand_kw_th),
            "gas_price_eur_per_kwh_th": (
                list(request.gas_price_eur_per_kwh_th)
                if isinstance(request.gas_price_eur_per_kwh_th, list)
                else request.gas_price_eur_per_kwh_th
            ),
            "dt_hours": request.dt_hours,
            "grid_spec": resolved_grid_spec,
            "h2_max_vol_fraction": request.h2_max_vol_fraction,
            "p_elec_max_kw": request.p_elec_max_kw,
            "eta_elec_lhv": request.eta_elec_lhv,
            "p_sabatier_h2_max_kw": request.p_sabatier_h2_max_kw,
            "eta_heat_recovery": request.eta_heat_recovery,
            "co2_price_eur_per_t": request.co2_price_eur_per_t,
            "heat_credit_eur_per_kwh_th": request.heat_credit_eur_per_kwh_th,
            "pipe_geometric_volume_m3": request.pipe_geometric_volume_m3,
            "enforce_terminal_linepack": request.enforce_terminal_linepack,
        }
        if request.curtailed_res_kw is not None:
            params["curtailed_res_kw"] = list(request.curtailed_res_kw)
        if request.base_composition is not None:
            params["base_composition"] = dict(request.base_composition)

        result = await asyncio.to_thread(calculate_power_to_gas_blending, params)

        return PowerToGasBlendingResponse(
            metadata=result["metadata"],
            kpis=result["kpis"],
            timeseries=result["timeseries"],
            hydrated_from_environment=self._build_provenance(
                env, solar_pv_kw, applied_defaults
            ),
        )

    async def evaluate_refueling_station(
        self,
        request: HydrogenRefuelingStationRequest,
        user_id: int,
    ) -> HydrogenRefuelingStationResponse:
        """Evaluate SAE J2601 H35/H70 refueling station dispatch, cascade, and AFIR."""
        env, solar_pv_kw = await self._load_owned_environment(
            request.environment_id, user_id
        )
        applied_defaults: list[str] = []

        if request.grid_emission_factor_kg_co2e_per_kwh is not None:
            grid_ef = request.grid_emission_factor_kg_co2e_per_kwh
        elif env is not None:
            grid_ef = COUNTRY_GRID_EF_KG_CO2E_PER_KWH.get(
                env.country, DEFAULT_HRS_GRID_EF
            )
            applied_defaults.append("grid_emission_factor_kg_co2e_per_kwh")
        else:
            grid_ef = DEFAULT_HRS_GRID_EF

        params: dict[str, Any] = {
            "h35_demand_kg": list(request.h35_demand_kg),
            "h70_demand_kg": list(request.h70_demand_kg),
            "electricity_price_eur_per_kwh": list(
                request.electricity_price_eur_per_kwh
            ),
            "dt_hours": request.dt_hours,
            "ambient_temp_c": request.ambient_temp_c,
            "electrolyser_max_power_kw": request.electrolyser_max_power_kw,
            "grid_emission_factor_kg_co2e_per_kwh": grid_ef,
            "total_capex_eur": request.total_capex_eur,
            "discount_rate": request.discount_rate,
            "lifetime_years": request.lifetime_years,
            "h70_dispenser_capacity_kg_per_h": request.h70_dispenser_capacity_kg_per_h,
            "h35_dispenser_capacity_kg_per_h": request.h35_dispenser_capacity_kg_per_h,
        }
        if request.pv_generation_kw is not None:
            params["pv_generation_kw"] = list(request.pv_generation_kw)
        if request.grid_import_cap_kw is not None:
            params["grid_import_cap_kw"] = request.grid_import_cap_kw
        if request.storage_terminal_min_kg is not None:
            params["storage_terminal_min_kg"] = request.storage_terminal_min_kg

        result = await asyncio.to_thread(calculate_hydrogen_refueling_station, params)

        return HydrogenRefuelingStationResponse(
            thermodynamics=result["thermodynamics"],
            dispatch=result["dispatch"],
            cascade=result["cascade"],
            economics=result["economics"],
            baseline_grid_only=result["baseline_grid_only"],
            baseline_delta=result["baseline_delta"],
            compliance=result["compliance"],
            hydrated_from_environment=self._build_provenance(
                env, solar_pv_kw, applied_defaults
            ),
        )


def get_p2x_hydrogen_service(
    db: AsyncSession = Depends(get_db),
) -> P2xHydrogenService:
    """FastAPI dependency returning a DB-backed P2X hydrogen service instance."""
    return P2xHydrogenService(db)
