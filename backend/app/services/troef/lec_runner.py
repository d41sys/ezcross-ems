"""Native TROEF LEC runner used by EnvironmentRun orchestration."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType, ProfileKind
from app.models.environment_run import EnvironmentRun
from app.repositories import asset as asset_repo
from app.repositories import building as building_repo
from app.repositories import building_timeseries as timeseries_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.services.calculations.demand_electricity import generate_electricity_profile
from app.services.calculations.forecast_pv import forecast_pv
from app.services.calculations.troef_lec_kpis import compute_lec_kpis
from app.services.calculations.troef_lec_profile import (
    LECBuildingProfileInput,
    LECProfile,
    build_lec_profile,
)
from app.services.calculations.troef_lec_solver import (
    LECDispatchResult,
    LECTopologyRow,
    solve_lec_dispatch,
)

TROEF_LEC_ALGORITHM = "TROEF LEC Model"
_DEFAULT_HORIZON = 8760


def _as_record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_float(value: Any, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_int(value: Any, default: int) -> int:
    return int(_as_float(value, float(default)))


def _float_any(row: dict[str, Any], keys: tuple[str, ...], default: float) -> float:
    for key in keys:
        if key in row:
            return _as_float(row[key], default)
    return default


def _str_any(row: dict[str, Any], keys: tuple[str, ...], default: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value:
            return value
    return default


def _series(values: Any, horizon: int) -> list[float]:
    if not isinstance(values, list):
        return [0.0] * horizon
    resolved = [
        float(value) for value in values[:horizon] if isinstance(value, (int, float))
    ]
    if len(resolved) < horizon:
        resolved.extend([0.0] * (horizon - len(resolved)))
    return resolved


def _topology_row(value: dict[str, Any]) -> LECTopologyRow:
    return LECTopologyRow(
        bus=_as_int(value.get("bus"), 1),
        name=str(value.get("name") or "Bus"),
        ps_limit_kw=_as_float(value.get("ps_limit_kw"), 0.0),
        ph_limit_kw=_as_float(value.get("ph_limit_kw"), 0.0),
        soc_ini_pct=_as_float(value.get("soc_ini_pct"), 50.0),
        soc_max_pct=_as_float(value.get("soc_max_pct"), 90.0),
        soc_min_pct=_as_float(value.get("soc_min_pct"), 10.0),
        pess_limit_kw=_as_float(value.get("pess_limit_kw"), 0.0),
        battery_capacity_kwh=_as_float(value.get("battery_capacity_kwh"), 0.0),
        e_cycle=_as_float(value.get("e_cycle"), 1.0),
        pess_ramp_kw=_as_float(value.get("pess_ramp_kw"), 0.0),
        eff_ch_pct=_as_float(value.get("eff_ch_pct"), 95.0),
        eff_dis_pct=_as_float(value.get("eff_dis_pct"), 95.0),
    )


def _topology_from_map(
    topologies: dict[str, Any],
    name: str,
) -> list[LECTopologyRow]:
    raw_rows = topologies.get(name) or topologies.get(name.lower()) or []
    if not isinstance(raw_rows, list):
        return []
    return [_topology_row(row) for row in raw_rows if isinstance(row, dict)]


def _profile_from_metadata(metadata: dict[str, Any]) -> LECProfile | None:
    raw = _as_record(metadata.get("lec_profile"))
    demand_by_bus = raw.get("demand_by_bus")
    pv_by_bus = raw.get("pv_by_bus")
    if not isinstance(demand_by_bus, list) or not isinstance(pv_by_bus, list):
        return None

    horizon = _as_int(raw.get("horizon_hours"), _DEFAULT_HORIZON)
    building_ids = raw.get("building_ids")
    building_names = raw.get("building_names")
    building_profiles: list[LECBuildingProfileInput] = []
    for idx, demand_values in enumerate(demand_by_bus):
        pv_values = pv_by_bus[idx] if idx < len(pv_by_bus) else []
        building_profiles.append(
            LECBuildingProfileInput(
                building_id=int(building_ids[idx])
                if isinstance(building_ids, list) and idx < len(building_ids)
                else idx + 1,
                building_name=str(building_names[idx])
                if isinstance(building_names, list) and idx < len(building_names)
                else f"Building {idx + 1}",
                demand_kw=_series(demand_values, horizon),
                pv_kw=_series(pv_values, horizon),
            )
        )

    return build_lec_profile(
        building_profiles,
        horizon_hours=horizon,
        prices_eur_kwh=_series(raw.get("prices_eur_kwh"), horizon),
        co2_factor_kg_kwh=_series(raw.get("co2_factor_kg_kwh"), horizon),
    )


async def _profile_from_database(
    db: AsyncSession,
    *,
    environment_id: int,
    lec_id: int,
    year: int,
) -> LECProfile:
    environment = await environment_repo.get_environment(db, environment_id)
    if environment is None:
        raise ValueError(f"Environment {environment_id} not found")

    country = (
        environment.country.value
        if hasattr(environment.country, "value")
        else str(environment.country)
    )
    latitude = environment.latitude or 52.1
    building_ids = await lec_repo.get_lec_building_ids(db, lec_id)
    if not building_ids:
        raise ValueError("LEC run requires at least one building")

    profiles: list[LECBuildingProfileInput] = []
    for building_id in building_ids:
        building = await building_repo.get_building(db, building_id)
        if building is None:
            continue
        demand_ts = await timeseries_repo.get_building_timeseries(
            db,
            building_id=building.id,
            kind=ProfileKind.DEMAND,
            year=year,
        )
        pv_ts = await timeseries_repo.get_building_timeseries(
            db,
            building_id=building.id,
            kind=ProfileKind.PV,
            year=year,
        )
        if demand_ts is not None:
            demand = demand_ts.values
        else:
            building_type = (
                building.building_type.value
                if hasattr(building.building_type, "value")
                else str(building.building_type)
            )
            demand = generate_electricity_profile(
                building_type,
                building.floor_area_m2,
            )

        if pv_ts is not None:
            pv = pv_ts.values
        else:
            assets = await asset_repo.get_assets_by_building(
                db, building.id, limit=1000
            )
            pv_capacity = sum(
                asset.capacity_kw
                for asset in assets
                if asset.asset_type == AssetType.SOLAR_PV
            )
            pv = (
                forecast_pv(
                    capacity_kw=pv_capacity,
                    latitude=latitude,
                    country=country,
                )["hourly_kwh_p50"]
                if pv_capacity > 0
                else [0.0] * _DEFAULT_HORIZON
            )

        profiles.append(
            LECBuildingProfileInput(
                building_id=building.id,
                building_name=building.name,
                demand_kw=demand,
                pv_kw=pv,
            )
        )

    return build_lec_profile(profiles, horizon_hours=_DEFAULT_HORIZON)


def _serialise_lec_series(result: LECDispatchResult) -> dict[str, Any]:
    return {
        "ps_imp": result.ps_imp,
        "ps_exp": result.ps_exp,
        "ph_by_bus": result.ph_by_bus,
        "lec_pv_ori": result.lec_pv_ori,
        "lec_pv_actual": result.lec_pv_actual,
        "lec_pd_ori": result.lec_pd_ori,
        "lec_pd_actual": result.lec_pd_actual,
        "lec_pess_ch_sum": result.lec_pess_ch_sum,
        "lec_pess_dis_sum": result.lec_pess_dis_sum,
        "lec_pess_sum": result.lec_pess_sum,
        "p_sc": result.p_sc,
        "house_pv_ori": result.house_pv_ori,
        "house_pv_actual": result.house_pv_actual,
        "house_pd_ori": result.house_pd_ori,
        "house_pd_actual": result.house_pd_actual,
        "pess_ch_by_bus": result.pess_ch_by_bus,
        "pess_dis_by_bus": result.pess_dis_by_bus,
        "soc_by_bus": result.soc_by_bus,
        "pess_by_bus": result.pess_by_bus,
        "alpha": result.alpha,
        "beta": result.beta,
    }


async def execute_lec_run(run: EnvironmentRun, db: AsyncSession) -> dict[str, Any]:
    metadata = _as_record(run.input_metadata_snapshot)
    selected_ids = list(run.selected_simulation_ids or [])
    if not selected_ids:
        raise ValueError("No LEC simulation rows selected")

    lec_id = _as_int(metadata.get("lec_id"), 0)
    if lec_id <= 0:
        raise ValueError("LEC run metadata must include lec_id")

    lec = await lec_repo.get_lec(db, lec_id)
    if lec is None or lec.environment_id != run.environment_id:
        raise ValueError("LEC not found for environment run")

    simulation_rows = [
        row for row in metadata.get("simulation_rows", []) if isinstance(row, dict)
    ]
    row_by_id = {str(row.get("id")): row for row in simulation_rows}
    default_year = _as_int(metadata.get("sim_year"), 2024)
    profile = _profile_from_metadata(metadata) or await _profile_from_database(
        db,
        environment_id=run.environment_id,
        lec_id=lec.id,
        year=default_year,
    )

    topologies = _as_record(metadata.get("topologies")) or (lec.topologies or {})
    result_summary: dict[str, Any] = {}

    for row_id in selected_ids:
        row = row_by_id.get(row_id)
        if row is None:
            continue

        topology_name = _str_any(row, ("network", "topology"), "Group")
        topology = _topology_from_map(topologies, topology_name)
        if not topology:
            raise ValueError(f"Topology '{topology_name}' has no rows")

        dispatch = solve_lec_dispatch(
            profile,
            topology,
            ps_limit_scale=_float_any(
                row, ("psLimitScale", "ps_limit_scale", "psLimScale"), 1.0
            ),
            pv_scale=_float_any(row, ("pvScale", "pv_scale"), 1.0),
            pd_scale=_float_any(row, ("pdScale", "pd_scale"), 1.0),
            ec_scale=_float_any(row, ("ecScale", "ec_scale"), 1.0),
            pess_limit_scale=_float_any(
                row, ("pessLimitScale", "pess_limit_scale"), 1.0
            ),
            pess_ramp_scale=_float_any(row, ("pessRampScale", "pess_ramp_scale"), 1.0),
            ratio_bess_used=_float_any(row, ("ratioBessUsed", "ratio_bess_used"), 1.0),
        )
        kpis = compute_lec_kpis(dispatch)
        result_summary[row_id] = {
            "kpis": kpis,
            "series": {
                "demand": dispatch.lec_pd_actual,
                "pv": dispatch.lec_pv_actual,
                "grid_import": dispatch.ps_imp,
                "grid_export": dispatch.ps_exp,
                "battery_charge": dispatch.lec_pess_ch_sum,
                "battery_discharge": dispatch.lec_pess_dis_sum,
                "soc": [
                    round(
                        sum(bus[hour] for bus in dispatch.soc_by_bus)
                        / max(1, len(dispatch.soc_by_bus)),
                        4,
                    )
                    for hour in range(len(dispatch.ps_imp))
                ],
                "net_load": [
                    round(imp - exp, 4)
                    for imp, exp in zip(dispatch.ps_imp, dispatch.ps_exp, strict=False)
                ],
            },
            "lec_series": _serialise_lec_series(dispatch),
            "hidden_fields": {
                "topology": topology_name,
                "building_ids": profile.building_ids,
                "parameters": row,
            },
        }

    if not result_summary:
        raise ValueError("No selected LEC simulation rows could be resolved")
    return result_summary
