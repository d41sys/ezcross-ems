"""Service layer for Heavy Industry Process Flexibility & Offshore Hybrid Export Studio."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType, Country
from app.repositories import asset as asset_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.repositories import workspace_repository as workspace_repo
from app.schemas.heavy_industry_offshore import (
    HydrationProvenance,
    KilnTmpPortfolioRequest,
    KilnTmpPortfolioResponse,
    OffshoreHybridParkRequest,
    OffshoreHybridParkResponse,
    SmelterEafInterruptibleRequest,
    SmelterEafInterruptibleResponse,
)
from app.services.calculations.industrial_kiln_tmp_flex import (
    optimize_industrial_plant_portfolio,
)
from app.services.calculations.industrial_smelter_interruptible import (
    evaluate_industrial_interruptible_portfolio,
)
from app.services.calculations.offshore_hybrid_export import (
    evaluate_offshore_hybrid_park,
)

KW_TO_MW: float = 0.001

# Reference average grid emission intensities (tCO2e/MWh) for supported Country enums.
_COUNTRY_GRID_EF_TCO2_PER_MWH: dict[Country, float] = {
    Country.NL: 0.305,
    Country.SE: 0.041,
    Country.BE: 0.165,
}


class EnvironmentNotFoundError(Exception):
    """Raised when the requested environment does not exist or is unauthorized."""


class HeavyIndustryValidationError(Exception):
    """Raised when a domain physics or optimization constraint is violated."""


@dataclass(frozen=True)
class _HydrationSiteSnapshot:
    environment_id: int
    environment_name: str
    country: Country
    transformer_capacity_kw: float
    transformer_capacity_mw: float
    solar_pv_kw: float
    solar_pv_mw: float
    battery_power_kw: float
    battery_power_mw: float
    battery_storage_kwh: float
    battery_storage_mwh: float
    battery_efficiency: float | None
    grid_ef_tco2_per_mwh: float


async def _load_authorized_site_snapshot(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> _HydrationSiteSnapshot:
    """Load and aggregate an authorized environment's assets & LECs in MW/MWh."""
    env = await environment_repo.get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise EnvironmentNotFoundError("Environment not found")

    if env.workspace_id is not None:
        member = await workspace_repo.get_member(db, env.workspace_id, user_id)
        if member is None:
            raise EnvironmentNotFoundError("Environment not found")

    assets = await asset_repo.get_assets(
        db, environment_id, limit=1000, user_id=user_id
    )
    lecs = await lec_repo.get_lecs_by_environment(db, environment_id)

    transformer_kw = sum(
        float(lec.transformer_capacity_kw)
        for lec in lecs
        if lec.transformer_capacity_kw is not None and lec.transformer_capacity_kw > 0.0
    )
    solar_pv_kw = sum(
        float(a.capacity_kw)
        for a in assets
        if a.asset_type == AssetType.SOLAR_PV and a.capacity_kw > 0.0
    )
    battery_power_kw = sum(
        float(a.capacity_kw)
        for a in assets
        if a.asset_type == AssetType.BATTERY and a.capacity_kw > 0.0
    )
    battery_storage_kwh = sum(
        float(a.storage_kwh)
        for a in assets
        if a.asset_type == AssetType.BATTERY
        and a.storage_kwh is not None
        and a.storage_kwh > 0.0
    )
    battery_effs = [
        float(a.efficiency)
        for a in assets
        if a.asset_type == AssetType.BATTERY
        and a.efficiency is not None
        and 0.0 < a.efficiency <= 1.0
    ]
    avg_battery_eff = sum(battery_effs) / len(battery_effs) if battery_effs else None

    country_ef = _COUNTRY_GRID_EF_TCO2_PER_MWH.get(env.country, 0.25)

    return _HydrationSiteSnapshot(
        environment_id=int(env.id),
        environment_name=env.name,
        country=env.country,
        transformer_capacity_kw=transformer_kw,
        transformer_capacity_mw=transformer_kw * KW_TO_MW,
        solar_pv_kw=solar_pv_kw,
        solar_pv_mw=solar_pv_kw * KW_TO_MW,
        battery_power_kw=battery_power_kw,
        battery_power_mw=battery_power_kw * KW_TO_MW,
        battery_storage_kwh=battery_storage_kwh,
        battery_storage_mwh=battery_storage_kwh * KW_TO_MW,
        battery_efficiency=avg_battery_eff,
        grid_ef_tco2_per_mwh=country_ef,
    )


def _series_max(val: float | list[float] | None, default: float = 0.0) -> float:
    if val is None:
        return default
    if isinstance(val, list):
        return max(val) if val else default
    return float(val)


def _series_min(val: float | list[float] | None, default: float = 0.0) -> float:
    if val is None:
        return default
    if isinstance(val, list):
        return min(val) if val else default
    return float(val)


async def run_kiln_tmp_portfolio(
    db: AsyncSession,
    payload: KilnTmpPortfolioRequest,
    user_id: int,
) -> KilnTmpPortfolioResponse:
    """Run TMP pulp refiner + hybrid drying kiln co-optimization with optional DB hydration."""
    calc_params: dict[str, Any] = payload.model_dump(
        exclude_none=True, exclude={"environment_id"}
    )
    provenance: HydrationProvenance | None = None
    hydrated_feeder_applied = False
    original_feeder = calc_params.get("feeder_cap_mw")

    if payload.environment_id is not None:
        site = await _load_authorized_site_snapshot(db, payload.environment_id, user_id)
        applied: dict[str, Any] = {}
        notes: list[str] = []

        if "grid_emission_factor_tco2_per_mwh" not in calc_params:
            calc_params["grid_emission_factor_tco2_per_mwh"] = site.grid_ef_tco2_per_mwh
            applied["grid_emission_factor_tco2_per_mwh"] = site.grid_ef_tco2_per_mwh

        if site.transformer_capacity_mw > 0.0:
            tmp_cfg = calc_params["tmp"]
            min_tmp_load = _series_max(tmp_cfg.get("min_refiner_load_mw"), 10.0)
            max_tmp_draw = _series_max(tmp_cfg.get("pulp_draw_adt_per_h"), 0.0)
            spec_energy = float(tmp_cfg.get("specific_energy_mwh_per_adt", 2.1))
            standby_mw = float(tmp_cfg.get("standby_power_mw", 3.0))
            required_plant_mw = max(
                min_tmp_load, standby_mw + max_tmp_draw * spec_energy
            )

            if site.transformer_capacity_mw >= required_plant_mw:
                calc_params["feeder_cap_mw"] = site.transformer_capacity_mw
                applied["feeder_cap_mw"] = round(site.transformer_capacity_mw, 6)
                applied["source_transformer_capacity_kw"] = round(
                    site.transformer_capacity_kw, 3
                )
                hydrated_feeder_applied = True
            else:
                notes.append(
                    f"DB site transformer capacity ({site.transformer_capacity_mw:.3f} MW "
                    f"from {site.transformer_capacity_kw:.1f} kW) is below the industrial "
                    f"TMP/kiln minimum demand ({required_plant_mw:.2f} MW); retained "
                    "scenario feeder capacity for feasibility."
                )
        else:
            notes.append(
                "No LEC transformer capacity found in selected environment; retained "
                "scenario feeder capacity."
            )

        provenance = HydrationProvenance(
            environment_id=site.environment_id,
            environment_name=site.environment_name,
            country=site.country.value,
            kw_to_mw_factor=KW_TO_MW,
            applied_fields=applied,
            notes=notes,
        )

    try:
        result = optimize_industrial_plant_portfolio(calc_params)
    except ValueError as exc:
        if hydrated_feeder_applied and provenance is not None:
            # DB transformer met the coarse bound but coupled kiln+TMP constraints were infeasible.
            if original_feeder is None:
                calc_params.pop("feeder_cap_mw", None)
            else:
                calc_params["feeder_cap_mw"] = original_feeder
            provenance.applied_fields.pop("feeder_cap_mw", None)
            provenance.notes.append(
                "Hydrated DB feeder cap rendered the coupled TMP/kiln problem infeasible; "
                "retained scenario feeder capacity."
            )
            try:
                result = optimize_industrial_plant_portfolio(calc_params)
            except ValueError as retry_exc:
                raise HeavyIndustryValidationError(str(retry_exc)) from retry_exc
        else:
            raise HeavyIndustryValidationError(str(exc)) from exc

    return KilnTmpPortfolioResponse(**result, hydrated_from_environment=provenance)


async def run_smelter_eaf_interruptible(
    db: AsyncSession,
    payload: SmelterEafInterruptibleRequest,
    user_id: int,
) -> SmelterEafInterruptibleResponse:
    """Run aluminum potline & steel EAF interruptible DR with optional DB hydration."""
    calc_params: dict[str, Any] = payload.model_dump(
        exclude_none=True, exclude={"environment_id"}
    )
    provenance: HydrationProvenance | None = None
    hydrated_eaf_cap_applied = False
    original_eaf_cap: Any = (
        calc_params["eaf"].get("transformer_cap_mw") if "eaf" in calc_params else None
    )

    if payload.environment_id is not None:
        site = await _load_authorized_site_snapshot(db, payload.environment_id, user_id)
        applied: dict[str, Any] = {}
        notes: list[str] = []
        grid_ci_kg_per_mwh = site.grid_ef_tco2_per_mwh * 1000.0

        if (
            "smelter" in calc_params
            and "grid_carbon_intensity_kg_per_mwh" not in calc_params["smelter"]
        ):
            calc_params["smelter"]["grid_carbon_intensity_kg_per_mwh"] = (
                grid_ci_kg_per_mwh
            )
            applied["smelter.grid_carbon_intensity_kg_per_mwh"] = grid_ci_kg_per_mwh

        if "eaf" in calc_params:
            eaf_cfg = calc_params["eaf"]
            if "grid_carbon_intensity_kg_per_mwh" not in eaf_cfg:
                eaf_cfg["grid_carbon_intensity_kg_per_mwh"] = grid_ci_kg_per_mwh
                applied["eaf.grid_carbon_intensity_kg_per_mwh"] = grid_ci_kg_per_mwh

            if site.transformer_capacity_mw > 0.0:
                base_load_peak = _series_max(eaf_cfg.get("base_site_load_mw"), 0.0)
                idle_mw = float(eaf_cfg.get("idle_power_mw", 2.0))
                if "heat_modes" in eaf_cfg:
                    min_mode_peak = min(
                        max(m["power_profile_mw"]) for m in eaf_cfg["heat_modes"]
                    )
                elif "heat_power_profile_mw" in eaf_cfg:
                    min_mode_peak = max(eaf_cfg["heat_power_profile_mw"])
                else:
                    min_mode_peak = 95.0
                eaf_min_required_mw = base_load_peak + max(idle_mw, min_mode_peak)

                if site.transformer_capacity_mw >= eaf_min_required_mw:
                    eaf_cfg["transformer_cap_mw"] = site.transformer_capacity_mw
                    applied["eaf.transformer_cap_mw"] = round(
                        site.transformer_capacity_mw, 6
                    )
                    applied["source_transformer_capacity_kw"] = round(
                        site.transformer_capacity_kw, 3
                    )
                    hydrated_eaf_cap_applied = True
                else:
                    notes.append(
                        f"DB site transformer capacity ({site.transformer_capacity_mw:.3f} MW "
                        f"from {site.transformer_capacity_kw:.1f} kW) is below EAF minimum "
                        f"heat peak ({eaf_min_required_mw:.2f} MW); retained scenario "
                        "transformer capacity for feasibility."
                    )
            else:
                notes.append(
                    "No LEC transformer capacity found in selected environment; "
                    "retained scenario EAF transformer capacity."
                )

        provenance = HydrationProvenance(
            environment_id=site.environment_id,
            environment_name=site.environment_name,
            country=site.country.value,
            kw_to_mw_factor=KW_TO_MW,
            applied_fields=applied,
            notes=notes,
        )

    try:
        result = evaluate_industrial_interruptible_portfolio(calc_params)
    except ValueError as exc:
        if hydrated_eaf_cap_applied and provenance is not None and "eaf" in calc_params:
            if original_eaf_cap is None:
                calc_params["eaf"].pop("transformer_cap_mw", None)
            else:
                calc_params["eaf"]["transformer_cap_mw"] = original_eaf_cap
            provenance.applied_fields.pop("eaf.transformer_cap_mw", None)
            provenance.notes.append(
                "Hydrated DB transformer cap rendered the EAF schedule infeasible; "
                "retained scenario transformer capacity."
            )
            try:
                result = evaluate_industrial_interruptible_portfolio(calc_params)
            except ValueError as retry_exc:
                raise HeavyIndustryValidationError(str(retry_exc)) from retry_exc
        else:
            raise HeavyIndustryValidationError(str(exc)) from exc

    return SmelterEafInterruptibleResponse(
        **result, hydrated_from_environment=provenance
    )


async def run_offshore_hybrid_park(
    db: AsyncSession,
    payload: OffshoreHybridParkRequest,
    user_id: int,
) -> OffshoreHybridParkResponse:
    """Run offshore wind + floating PV + subsea cable + BESS + H2 hybrid evaluation."""
    calc_params: dict[str, Any] = payload.model_dump(
        exclude_none=True, exclude={"environment_id"}
    )
    provenance: HydrationProvenance | None = None

    if payload.environment_id is not None:
        site = await _load_authorized_site_snapshot(db, payload.environment_id, user_id)
        applied: dict[str, Any] = {}
        notes: list[str] = []

        econ_cfg = calc_params.setdefault("economics", {})
        if "grid_emission_factor_tco2e_per_mwh" not in econ_cfg:
            econ_cfg["grid_emission_factor_tco2e_per_mwh"] = site.grid_ef_tco2_per_mwh
            applied["economics.grid_emission_factor_tco2e_per_mwh"] = (
                site.grid_ef_tco2_per_mwh
            )

        if site.solar_pv_mw > 0.0:
            gen_cfg = calc_params["generation"]
            gen_cfg["fpv_dc_capacity_mw"] = site.solar_pv_mw
            if "fpv_ac_capacity_mw" in gen_cfg:
                gen_cfg["fpv_ac_capacity_mw"] = site.solar_pv_mw
            applied["generation.fpv_dc_capacity_mw"] = round(site.solar_pv_mw, 6)
            applied["source_solar_pv_kw"] = round(site.solar_pv_kw, 3)
        else:
            notes.append(
                "No SOLAR_PV assets found in selected environment; retained scenario "
                "floating PV capacity."
            )

        if site.battery_power_mw > 0.0 and site.battery_storage_mwh > 0.0:
            bess_cfg = calc_params.setdefault("bess", {})
            old_cap = float(bess_cfg.get("capacity_mwh", 0.0))
            new_cap = site.battery_storage_mwh
            scale = (new_cap / old_cap) if old_cap > 0.0 else None

            bess_cfg["capacity_mwh"] = new_cap
            bess_cfg["max_charge_mw"] = site.battery_power_mw
            bess_cfg["max_discharge_mw"] = site.battery_power_mw

            if scale is not None:
                for soc_key in (
                    "min_soc_mwh",
                    "max_soc_mwh",
                    "initial_soc_mwh",
                    "terminal_min_soc_mwh",
                    "terminal_max_soc_mwh",
                ):
                    if soc_key in bess_cfg:
                        bess_cfg[soc_key] = float(bess_cfg[soc_key]) * scale
            else:
                bess_cfg["min_soc_mwh"] = 0.1 * new_cap
                bess_cfg["max_soc_mwh"] = 0.9 * new_cap
                bess_cfg["initial_soc_mwh"] = 0.5 * new_cap
                bess_cfg.pop("terminal_min_soc_mwh", None)
                bess_cfg.pop("terminal_max_soc_mwh", None)

            if site.battery_efficiency is not None:
                bess_cfg["charge_efficiency"] = site.battery_efficiency
                bess_cfg["discharge_efficiency"] = site.battery_efficiency

            applied["bess.capacity_mwh"] = round(new_cap, 6)
            applied["bess.max_charge_mw"] = round(site.battery_power_mw, 6)
            applied["bess.max_discharge_mw"] = round(site.battery_power_mw, 6)
            applied["source_battery_kw"] = round(site.battery_power_kw, 3)
            applied["source_battery_kwh"] = round(site.battery_storage_kwh, 3)
        elif site.battery_power_mw > 0.0:
            notes.append(
                f"DB site battery assets report {site.battery_power_mw:.3f} MW power "
                "without positive storage_kwh; retained scenario offshore BESS sizing."
            )
        else:
            notes.append(
                "No BATTERY assets found in selected environment; retained scenario "
                "offshore BESS sizing."
            )

        if site.transformer_capacity_mw > 0.0:
            notes.append(
                f"Observed DB LEC transformer capacity {site.transformer_capacity_mw:.3f} MW "
                f"({site.transformer_capacity_kw:.1f} kW); subsea export cable rating "
                "remains governed by configured subsea cable physics."
            )

        provenance = HydrationProvenance(
            environment_id=site.environment_id,
            environment_name=site.environment_name,
            country=site.country.value,
            kw_to_mw_factor=KW_TO_MW,
            applied_fields=applied,
            notes=notes,
        )

    try:
        result = evaluate_offshore_hybrid_park(calc_params)
    except ValueError as exc:
        raise HeavyIndustryValidationError(str(exc)) from exc

    return OffshoreHybridParkResponse(**result, hydrated_from_environment=provenance)
