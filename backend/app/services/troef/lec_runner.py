"""Native TROEF LEC runner used by EnvironmentRun orchestration."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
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
_MIN_SIM_YEAR = 1900
_MAX_SIM_YEAR = 2200


def _as_record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_float(value: Any, default: float, *, field_name: str = "value") -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"Field '{field_name}' must be a finite number, not bool")
    if isinstance(value, (int, float)):
        parsed = float(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return default
        try:
            parsed = float(stripped)
        except ValueError as exc:
            raise ValueError(
                f"Field '{field_name}' must be a finite number, got {value!r}"
            ) from exc
    else:
        raise ValueError(
            f"Field '{field_name}' must be a finite number, got {type(value).__name__}"
        )
    if not math.isfinite(parsed):
        raise ValueError(f"Field '{field_name}' must be finite, got {value!r}")
    return parsed


def _as_int(value: Any, default: int, *, field_name: str = "value") -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"Field '{field_name}' must be an integer, not bool")
    if isinstance(value, int):
        return value
    parsed = _as_float(value, float(default), field_name=field_name)
    if not parsed.is_integer():
        raise ValueError(f"Field '{field_name}' must be an integer, got {value!r}")
    return int(parsed)


def _require_non_negative(value: Any, default: float, *, field_name: str) -> float:
    parsed = _as_float(value, default, field_name=field_name)
    if parsed < 0.0:
        raise ValueError(f"Field '{field_name}' must be >= 0, got {parsed}")
    return parsed


def _float_any(
    row: dict[str, Any],
    keys: tuple[str, ...],
    default: float,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    for key in keys:
        if key in row:
            parsed = _as_float(row[key], default, field_name=key)
            if min_value is not None and parsed < min_value:
                raise ValueError(f"Field '{key}' must be >= {min_value}, got {parsed}")
            if max_value is not None and parsed > max_value:
                raise ValueError(f"Field '{key}' must be <= {max_value}, got {parsed}")
            return parsed
    return default


def _str_any(row: dict[str, Any], keys: tuple[str, ...], default: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return default


def _pct_to_fraction(value: float) -> float:
    return value / 100.0 if value > 1.0 else value


def _series(
    values: Any,
    horizon: int,
    *,
    field_name: str = "series",
    non_negative: bool = False,
) -> list[float]:
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon <= 0:
        raise ValueError(f"horizon must be a positive integer, got {horizon!r}")
    if values is None:
        return [0.0] * horizon
    if not isinstance(values, list):
        raise ValueError(f"{field_name} must be a list of finite numbers")

    resolved: list[float] = []
    for idx, value in enumerate(values[:horizon]):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"{field_name}[{idx}] must be a finite number, got {value!r}"
            )
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError(f"{field_name}[{idx}] must be finite, got {value!r}")
        if non_negative and parsed < 0.0:
            raise ValueError(f"{field_name}[{idx}] must be >= 0, got {parsed}")
        resolved.append(parsed)

    if len(resolved) < horizon:
        resolved.extend([0.0] * (horizon - len(resolved)))
    return resolved


def _topology_row(value: dict[str, Any]) -> LECTopologyRow:
    bus = _as_int(value.get("bus"), 1, field_name="bus")
    if bus <= 0:
        raise ValueError(f"Topology bus must be a positive integer, got {bus}")

    ps_limit_kw = _require_non_negative(
        value.get("ps_limit_kw"), 0.0, field_name="ps_limit_kw"
    )
    ph_limit_kw = _require_non_negative(
        value.get("ph_limit_kw"), 0.0, field_name="ph_limit_kw"
    )
    soc_ini_pct = _as_float(value.get("soc_ini_pct"), 50.0, field_name="soc_ini_pct")
    soc_max_pct = _as_float(value.get("soc_max_pct"), 90.0, field_name="soc_max_pct")
    soc_min_pct = _as_float(value.get("soc_min_pct"), 10.0, field_name="soc_min_pct")

    for soc_name, soc_val in (
        ("soc_min_pct", soc_min_pct),
        ("soc_max_pct", soc_max_pct),
        ("soc_ini_pct", soc_ini_pct),
    ):
        if not (0.0 <= soc_val <= 100.0):
            raise ValueError(f"Field '{soc_name}' must be in [0, 100], got {soc_val}")

    soc_min_f = _pct_to_fraction(soc_min_pct)
    soc_max_f = _pct_to_fraction(soc_max_pct)
    soc_ini_f = _pct_to_fraction(soc_ini_pct)
    if soc_min_f > soc_max_f:
        raise ValueError(
            f"soc_min_pct ({soc_min_pct}) must not exceed soc_max_pct ({soc_max_pct})"
        )
    if not (soc_min_f <= soc_ini_f <= soc_max_f):
        raise ValueError(
            f"soc_ini_pct ({soc_ini_pct}) must be within [{soc_min_pct}, {soc_max_pct}]"
        )

    eff_ch_pct = _as_float(value.get("eff_ch_pct"), 95.0, field_name="eff_ch_pct")
    eff_dis_pct = _as_float(value.get("eff_dis_pct"), 95.0, field_name="eff_dis_pct")
    if not (0.0 < eff_ch_pct <= 100.0):
        raise ValueError(f"Field 'eff_ch_pct' must be in (0, 100], got {eff_ch_pct}")
    if not (0.0 < eff_dis_pct <= 100.0):
        raise ValueError(f"Field 'eff_dis_pct' must be in (0, 100], got {eff_dis_pct}")

    return LECTopologyRow(
        bus=bus,
        name=str(value.get("name") or "Bus"),
        ps_limit_kw=ps_limit_kw,
        ph_limit_kw=ph_limit_kw,
        soc_ini_pct=soc_ini_pct,
        soc_max_pct=soc_max_pct,
        soc_min_pct=soc_min_pct,
        pess_limit_kw=_require_non_negative(
            value.get("pess_limit_kw"), 0.0, field_name="pess_limit_kw"
        ),
        battery_capacity_kwh=_require_non_negative(
            value.get("battery_capacity_kwh"), 0.0, field_name="battery_capacity_kwh"
        ),
        e_cycle=_require_non_negative(value.get("e_cycle"), 1.0, field_name="e_cycle"),
        pess_ramp_kw=_require_non_negative(
            value.get("pess_ramp_kw"), 0.0, field_name="pess_ramp_kw"
        ),
        eff_ch_pct=eff_ch_pct,
        eff_dis_pct=eff_dis_pct,
    )


def _topology_from_map(
    topologies: dict[str, Any],
    name: str,
) -> list[LECTopologyRow]:
    raw_rows = topologies.get(name) or topologies.get(name.lower()) or []
    if not isinstance(raw_rows, list):
        return []
    rows: list[LECTopologyRow] = []
    for idx, row in enumerate(raw_rows):
        if not isinstance(row, dict):
            raise ValueError(
                f"Topology '{name}' row {idx} must be a mapping, "
                f"got {type(row).__name__}"
            )
        rows.append(_topology_row(row))
    return rows


def _profile_from_metadata(metadata: dict[str, Any]) -> LECProfile | None:
    raw_profile = metadata.get("lec_profile")
    if raw_profile is None:
        return None
    if not isinstance(raw_profile, dict):
        raise ValueError("lec_profile metadata must be a mapping")

    demand_by_bus = raw_profile.get("demand_by_bus")
    pv_by_bus = raw_profile.get("pv_by_bus")
    if not isinstance(demand_by_bus, list) or not isinstance(pv_by_bus, list):
        return None
    if not demand_by_bus:
        raise ValueError("lec_profile demand_by_bus must not be empty")
    if pv_by_bus and len(pv_by_bus) != len(demand_by_bus):
        raise ValueError(
            f"lec_profile pv_by_bus length ({len(pv_by_bus)}) must match "
            f"demand_by_bus length ({len(demand_by_bus)})"
        )

    horizon = _as_int(
        raw_profile.get("horizon_hours"),
        _DEFAULT_HORIZON,
        field_name="horizon_hours",
    )
    if horizon <= 0:
        raise ValueError(f"horizon_hours must be positive, got {horizon}")

    building_ids = raw_profile.get("building_ids")
    building_names = raw_profile.get("building_names")
    building_profiles: list[LECBuildingProfileInput] = []
    for idx, demand_values in enumerate(demand_by_bus):
        if not isinstance(demand_values, list):
            raise ValueError(f"demand_by_bus[{idx}] must be a list of finite numbers")
        pv_values: Any = pv_by_bus[idx] if idx < len(pv_by_bus) else []
        if not isinstance(pv_values, list):
            raise ValueError(f"pv_by_bus[{idx}] must be a list of finite numbers")
        b_id = (
            _as_int(
                building_ids[idx],
                idx + 1,
                field_name=f"building_ids[{idx}]",
            )
            if isinstance(building_ids, list) and idx < len(building_ids)
            else idx + 1
        )
        b_name = (
            str(building_names[idx])
            if isinstance(building_names, list) and idx < len(building_names)
            else f"Building {idx + 1}"
        )
        building_profiles.append(
            LECBuildingProfileInput(
                building_id=b_id,
                building_name=b_name,
                demand_kw=_series(
                    demand_values,
                    horizon,
                    field_name=f"demand_by_bus[{idx}]",
                    non_negative=True,
                ),
                pv_kw=_series(
                    pv_values,
                    horizon,
                    field_name=f"pv_by_bus[{idx}]",
                    non_negative=True,
                ),
            )
        )

    raw_prices = raw_profile.get("prices_eur_kwh")
    raw_co2 = raw_profile.get("co2_factor_kg_kwh")

    return build_lec_profile(
        building_profiles,
        horizon_hours=horizon,
        prices_eur_kwh=(
            _series(raw_prices, horizon, field_name="prices_eur_kwh")
            if raw_prices is not None
            else None
        ),
        co2_factor_kg_kwh=(
            _series(
                raw_co2,
                horizon,
                field_name="co2_factor_kg_kwh",
                non_negative=True,
            )
            if raw_co2 is not None
            else None
        ),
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
    latitude = _as_float(environment.latitude, 52.1, field_name="latitude")
    if not (-90.0 <= latitude <= 90.0):
        raise ValueError(f"Environment latitude must be in [-90, 90], got {latitude}")

    building_ids = await lec_repo.get_lec_building_ids(db, lec_id)
    if not building_ids:
        raise ValueError("LEC run requires at least one building")

    fetched_buildings = await building_repo.get_buildings_by_ids(db, building_ids)
    buildings_by_id = {b.id: b for b in fetched_buildings}
    ordered_buildings = [
        buildings_by_id[bid] for bid in building_ids if bid in buildings_by_id
    ]
    if not ordered_buildings:
        raise ValueError("No valid buildings found for LEC")

    present_ids = [b.id for b in ordered_buildings]
    ts_map = await timeseries_repo.get_buildings_timeseries_batch(
        db,
        building_ids=present_ids,
        year=year,
        kinds=(ProfileKind.DEMAND, ProfileKind.PV),
    )

    missing_pv_ids = [
        b.id for b in ordered_buildings if (b.id, ProfileKind.PV) not in ts_map
    ]
    assets_by_building: dict[int, list[Asset]] = {}
    if missing_pv_ids:
        all_assets = await asset_repo.get_assets_by_buildings(db, missing_pv_ids)
        for asset in all_assets:
            if asset.building_id is not None:
                assets_by_building.setdefault(asset.building_id, []).append(asset)

    profiles: list[LECBuildingProfileInput] = []
    for building in ordered_buildings:
        demand_ts = ts_map.get((building.id, ProfileKind.DEMAND))
        pv_ts = ts_map.get((building.id, ProfileKind.PV))
        if demand_ts is not None:
            demand = _series(
                list(demand_ts.values),
                _DEFAULT_HORIZON,
                field_name=f"building[{building.id}].demand",
                non_negative=True,
            )
        else:
            floor_area = _as_float(
                building.floor_area_m2, 0.0, field_name="floor_area_m2"
            )
            if floor_area <= 0.0:
                raise ValueError(
                    f"Building {building.id} floor_area_m2 must be positive, "
                    f"got {floor_area}"
                )
            building_type = (
                building.building_type.value
                if hasattr(building.building_type, "value")
                else str(building.building_type)
            )
            demand = generate_electricity_profile(
                building_type,
                floor_area,
            )

        if pv_ts is not None:
            pv = _series(
                list(pv_ts.values),
                _DEFAULT_HORIZON,
                field_name=f"building[{building.id}].pv",
                non_negative=True,
            )
        else:
            assets = assets_by_building.get(building.id, [])
            pv_capacity = sum(
                _require_non_negative(
                    asset.capacity_kw,
                    0.0,
                    field_name=f"asset[{asset.id}].capacity_kw",
                )
                for asset in assets
                if asset.asset_type == AssetType.SOLAR_PV
            )
            pv = (
                forecast_pv(
                    capacity_kw=pv_capacity,
                    latitude=latitude,
                    country=country,
                )["hourly_kwh_p50"]
                if pv_capacity > 0.0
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

    lec_id = _as_int(metadata.get("lec_id"), 0, field_name="lec_id")
    if lec_id <= 0:
        raise ValueError("LEC run metadata must include lec_id")

    lec = await lec_repo.get_lec(db, lec_id)
    if lec is None or lec.environment_id != run.environment_id:
        raise ValueError("LEC not found for environment run")

    raw_simulation_rows = metadata.get("simulation_rows")
    if raw_simulation_rows is None:
        simulation_rows: list[dict[str, Any]] = []
    elif isinstance(raw_simulation_rows, list):
        simulation_rows = [row for row in raw_simulation_rows if isinstance(row, dict)]
    else:
        raise ValueError("LEC run metadata simulation_rows must be a list")

    row_by_id = {
        str(row.get("id")): row for row in simulation_rows if row.get("id") is not None
    }
    default_year = _as_int(metadata.get("sim_year"), 2024, field_name="sim_year")
    if not (_MIN_SIM_YEAR <= default_year <= _MAX_SIM_YEAR):
        raise ValueError(
            f"Field 'sim_year' must be in [{_MIN_SIM_YEAR}, {_MAX_SIM_YEAR}], "
            f"got {default_year}"
        )

    profile = _profile_from_metadata(metadata) or await _profile_from_database(
        db,
        environment_id=run.environment_id,
        lec_id=lec.id,
        year=default_year,
    )

    # Saving and uploading do not have to wait until the rows are solved.
    await db.commit()

    raw_topologies = metadata.get("topologies")
    if raw_topologies is not None and not isinstance(raw_topologies, dict):
        raise ValueError("LEC run metadata topologies must be a mapping")
    topologies = raw_topologies or _as_record(lec.topologies)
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
                row,
                ("psLimitScale", "ps_limit_scale", "psLimScale"),
                1.0,
                min_value=0.0,
            ),
            pv_scale=_float_any(row, ("pvScale", "pv_scale"), 1.0, min_value=0.0),
            pd_scale=_float_any(row, ("pdScale", "pd_scale"), 1.0, min_value=0.0),
            ec_scale=_float_any(row, ("ecScale", "ec_scale"), 1.0, min_value=0.0),
            pess_limit_scale=_float_any(
                row,
                ("pessLimitScale", "pess_limit_scale"),
                1.0,
                min_value=0.0,
            ),
            pess_ramp_scale=_float_any(
                row,
                ("pessRampScale", "pess_ramp_scale"),
                1.0,
                min_value=0.0,
            ),
            ratio_bess_used=_float_any(
                row,
                ("ratioBessUsed", "ratio_bess_used"),
                1.0,
                min_value=0.0,
                max_value=1.0,
            ),
        )
        kpis = compute_lec_kpis(dispatch)
        bus_count = max(1, len(dispatch.soc_by_bus))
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
                        sum(
                            bus[hour] if hour < len(bus) else 0.0
                            for bus in dispatch.soc_by_bus
                        )
                        / bus_count,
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
