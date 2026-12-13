"""Application service for rolling-horizon DA -> RT dispatch, intraday re-dispatch, and study manifests.

Orchestrates tenant-isolated DB hydration from ``Environment``, ``Building``,
``Asset``, ``BuildingTimeSeries``, and ``Simulation`` records, enforces strict
SoC unit separation (fractional 0..1 for rolling-horizon vs kWh for intraday DP),
and delegates all physics/economics calculations to pure calculation modules.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from typing import Any

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import AssetType, ProfileKind
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.schemas.dispatch_studies import (
    DataSourceTag,
    IntradayBessConfig,
    IntradayRedispatchRequest,
    IntradayRedispatchResponse,
    OrderBookProbeRequest,
    RollingHorizonSeries,
    RollingHorizonStudyRequest,
    RollingHorizonStudyResponse,
    RollingHorizonSummary,
    StudyManifestRequest,
    StudyManifestResponse,
)
from app.services.calculations.intraday_redispatch import (
    calculate_intraday_redispatch,
    clear_intraday_order_book,
)
from app.services.calculations.rolling_horizon_dispatch import (
    build_study_manifest,
    compute_digires_baseline_delta_scorecard,
    run_rolling_horizon_dispatch,
)

_DEFAULT_MIN_SOC_FRAC: float = 0.1
_DEFAULT_MAX_SOC_FRAC: float = 0.9
_DEFAULT_INIT_SOC_FRAC: float = 0.5
_DEFAULT_EFFICIENCY: float = 0.95


def _canonicalize_json_numbers(value: Any) -> Any:
    """Normalize integral floats (e.g. ``160.0``) to ``int`` for JS/Python JSON parity."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _canonicalize_json_numbers(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonicalize_json_numbers(item) for item in value]
    return value


def _sha256_canonical_json(data: Any) -> str:
    """Compute a deterministic SHA-256 hex digest of a JSON-serializable object."""
    encoded = json.dumps(
        _canonicalize_json_numbers(data),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalize_efficiency(raw: float | None) -> float:
    """Normalize an optional asset efficiency into (0, 1]."""
    if raw is None or not math.isfinite(raw) or raw <= 0.0:
        return _DEFAULT_EFFICIENCY
    if raw <= 1.0:
        return float(raw)
    if raw <= 100.0:
        return float(raw / 100.0)
    return _DEFAULT_EFFICIENCY


def rolling_bess_to_intraday_bess(
    rolling_bess: dict[str, float],
    *,
    enforce_cyclic_soc: bool = False,
    degradation_cost_eur_per_kwh: float = 0.0,
) -> dict[str, Any]:
    """Convert fractional-SoC rolling BESS config (0..1) into kWh-SoC intraday BESS config.

    Guardrail: ``rolling_horizon_dispatch`` expects ``min_soc`` / ``max_soc`` /
    ``initial_soc`` as fractions in ``[0, 1]``, whereas ``intraday_redispatch``
    expects ``soc_min_kwh`` / ``soc_max_kwh`` / ``soc_init_kwh`` in absolute kWh.
    """
    capacity_kwh = float(rolling_bess["capacity_kwh"])
    min_soc = float(rolling_bess.get("min_soc", _DEFAULT_MIN_SOC_FRAC))
    max_soc = float(rolling_bess.get("max_soc", _DEFAULT_MAX_SOC_FRAC))
    initial_soc = float(rolling_bess.get("initial_soc", _DEFAULT_INIT_SOC_FRAC))
    return {
        "capacity_kwh": capacity_kwh,
        "max_charge_kw": float(rolling_bess["max_charge_kw"]),
        "max_discharge_kw": float(rolling_bess["max_discharge_kw"]),
        "charge_efficiency": float(
            rolling_bess.get("charge_efficiency", _DEFAULT_EFFICIENCY)
        ),
        "discharge_efficiency": float(
            rolling_bess.get("discharge_efficiency", _DEFAULT_EFFICIENCY)
        ),
        "soc_min_kwh": min_soc * capacity_kwh,
        "soc_max_kwh": max_soc * capacity_kwh,
        "soc_init_kwh": initial_soc * capacity_kwh,
        "enforce_cyclic_soc": enforce_cyclic_soc,
        "degradation_cost_eur_per_kwh": degradation_cost_eur_per_kwh,
    }


def hydrate_bess_for_rolling(
    assets: Sequence[Asset],
    *,
    bess_factor: float = 1.0,
) -> tuple[dict[str, float] | None, str | None]:
    """Aggregate DB BATTERY assets into a fractional-SoC rolling BESS dict."""
    batteries = [a for a in assets if a.asset_type == AssetType.BATTERY]
    if not batteries:
        return None, None

    scale = max(0.0, float(bess_factor))
    total_capacity_kwh = sum(
        max(0.0, float(a.storage_kwh or 0.0)) * scale for a in batteries
    )
    total_power_kw = sum(max(0.0, float(a.capacity_kw)) * scale for a in batteries)
    if total_capacity_kwh <= 0.0 or total_power_kw <= 0.0:
        return None, None

    weighted_eff_num = sum(
        _normalize_efficiency(a.efficiency) * max(0.0, float(a.storage_kwh or 0.0))
        for a in batteries
    )
    raw_cap_sum = sum(max(0.0, float(a.storage_kwh or 0.0)) for a in batteries)
    efficiency = (
        weighted_eff_num / raw_cap_sum if raw_cap_sum > 0.0 else _DEFAULT_EFFICIENCY
    )
    efficiency = min(1.0, max(0.01, efficiency))

    bess_dict: dict[str, float] = {
        "capacity_kwh": total_capacity_kwh,
        "max_charge_kw": total_power_kw,
        "max_discharge_kw": total_power_kw,
        "min_soc": _DEFAULT_MIN_SOC_FRAC,
        "max_soc": _DEFAULT_MAX_SOC_FRAC,
        "initial_soc": _DEFAULT_INIT_SOC_FRAC,
        "charge_efficiency": efficiency,
        "discharge_efficiency": efficiency,
    }
    note = (
        f"Hydrated BESS from {len(batteries)} BATTERY asset(s) "
        f"(bess_factor={scale:g}): {total_capacity_kwh:.2f} kWh / "
        f"{total_power_kw:.2f} kW (eta={efficiency:.3f})."
    )
    return bess_dict, note


def hydrate_bess_for_intraday(
    assets: Sequence[Asset],
    *,
    bess_factor: float = 1.0,
) -> tuple[dict[str, Any] | None, str | None]:
    """Aggregate DB BATTERY assets into a kWh-SoC intraday BESS dict."""
    rolling_bess, note = hydrate_bess_for_rolling(assets, bess_factor=bess_factor)
    if rolling_bess is None:
        return None, None
    return rolling_bess_to_intraday_bess(rolling_bess), note


def _intraday_bess_schema_to_calc_dict(bess: IntradayBessConfig) -> dict[str, Any]:
    """Serialize ``IntradayBessConfig`` into the exact dict expected by ``intraday_redispatch``."""
    data: dict[str, Any] = {
        "capacity_kwh": bess.capacity_kwh,
        "max_charge_kw": bess.max_charge_kw,
        "max_discharge_kw": bess.max_discharge_kw,
        "charge_efficiency": bess.charge_efficiency,
        "discharge_efficiency": bess.discharge_efficiency,
        "enforce_cyclic_soc": bess.enforce_cyclic_soc,
        "degradation_cost_eur_per_kwh": bess.degradation_cost_eur_per_kwh,
    }
    if bess.soc_min_kwh is not None:
        data["soc_min_kwh"] = bess.soc_min_kwh
    if bess.soc_max_kwh is not None:
        data["soc_max_kwh"] = bess.soc_max_kwh
    if bess.soc_init_kwh is not None:
        data["soc_init_kwh"] = bess.soc_init_kwh
    if bess.terminal_soc_min_kwh is not None:
        data["terminal_soc_min_kwh"] = bess.terminal_soc_min_kwh
    if bess.terminal_soc_max_kwh is not None:
        data["terminal_soc_max_kwh"] = bess.terminal_soc_max_kwh
    return data


def _extract_finite_float_list(
    raw: Any,
    field_name: str,
    *,
    expected_len: int | None = None,
    non_negative: bool = False,
) -> list[float]:
    """Validate a stored JSON numeric sequence as finite floats."""
    if not isinstance(raw, list) or len(raw) == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Stored simulation field '{field_name}' is missing or empty.",
        )
    if expected_len is not None and len(raw) != expected_len:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Stored simulation field '{field_name}' length ({len(raw)}) "
                f"does not match dispatch length ({expected_len})."
            ),
        )
    values: list[float] = []
    for idx, item in enumerate(raw):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Stored simulation field '{field_name}[{idx}]' is non-numeric.",
            )
        fval = float(item)
        if not math.isfinite(fval):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Stored simulation field '{field_name}[{idx}]' is non-finite.",
            )
        if non_negative and fval < 0.0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Stored simulation field '{field_name}[{idx}]' must be >= 0.",
            )
        values.append(fval)
    return values


def _extract_simulation_series(
    sim: Simulation,
) -> tuple[
    list[float],
    list[float] | None,
    list[float] | None,
    list[float] | None,
    list[float] | None,
]:
    """Extract real dispatch & forecast series from a Simulation row; refuse empty dispatch."""
    dispatch = sim.dispatch
    if not isinstance(dispatch, list) or len(dispatch) == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Simulation #{sim.id} has no stored dispatch series. "
                "Complete the simulation before running a dispatch study."
            ),
        )

    committed: list[float] = []
    dispatch_pv: list[float] = []
    has_dispatch_pv = True

    for idx, row in enumerate(dispatch):
        if not isinstance(row, dict):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Simulation #{sim.id} dispatch row {idx} is malformed.",
            )
        imp = row.get("grid_import_kw")
        exp = row.get("grid_export_kw")
        if (
            isinstance(imp, bool)
            or isinstance(exp, bool)
            or not isinstance(imp, (int, float))
            or not isinstance(exp, (int, float))
            or not math.isfinite(float(imp))
            or not math.isfinite(float(exp))
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Simulation #{sim.id} dispatch row {idx} lacks valid "
                    "grid_import_kw / grid_export_kw."
                ),
            )
        committed.append(float(imp) - float(exp))

        pv_val = row.get("pv_kw")
        if (
            has_dispatch_pv
            and not isinstance(pv_val, bool)
            and isinstance(pv_val, (int, float))
            and math.isfinite(float(pv_val))
            and float(pv_val) >= 0.0
        ):
            dispatch_pv.append(float(pv_val))
        else:
            has_dispatch_pv = False

    horizon = len(committed)
    forecast_data = sim.forecast_data if isinstance(sim.forecast_data, dict) else {}

    demand_series: list[float] | None = None
    if forecast_data.get("demand") is not None:
        demand_series = _extract_finite_float_list(
            forecast_data["demand"],
            "forecast_data.demand",
            expected_len=horizon,
            non_negative=True,
        )

    pv_series: list[float] | None = None
    if forecast_data.get("pv") is not None:
        raw_pv = _extract_finite_float_list(
            forecast_data["pv"],
            "forecast_data.pv",
            expected_len=horizon,
            non_negative=True,
        )
        pv_scale = max(0.0, float(sim.pv_factor))
        pv_series = [val * pv_scale for val in raw_pv]
    elif has_dispatch_pv and len(dispatch_pv) == horizon:
        pv_series = dispatch_pv

    raw_tariffs = forecast_data.get("tariffs")
    tariffs: dict[str, Any] = raw_tariffs if isinstance(raw_tariffs, dict) else {}
    import_prices_kwh: list[float] | None = None
    if tariffs.get("import_prices") is not None:
        import_prices_kwh = _extract_finite_float_list(
            tariffs["import_prices"],
            "forecast_data.tariffs.import_prices",
            expected_len=horizon,
        )

    export_prices_kwh: list[float] | None = None
    if tariffs.get("export_prices") is not None:
        export_prices_kwh = _extract_finite_float_list(
            tariffs["export_prices"],
            "forecast_data.tariffs.export_prices",
            expected_len=horizon,
        )

    return committed, demand_series, pv_series, import_prices_kwh, export_prices_kwh


def _build_canonical_environment_site_config(
    environment: Environment,
    buildings: Sequence[Building],
    assets: Sequence[Asset],
) -> dict[str, Any]:
    """Build a deterministic canonical site configuration dict from DB records."""
    return {
        "environment_id": environment.id,
        "name": environment.name,
        "country": str(environment.country),
        "environment_type": str(environment.environment_type),
        "latitude": environment.latitude,
        "longitude": environment.longitude,
        "buildings": [
            {
                "id": b.id,
                "name": b.name,
                "building_type": str(b.building_type),
                "floor_area_m2": float(b.floor_area_m2),
                "is_energy_hub": bool(b.is_energy_hub),
                "connected_to_network": bool(b.connected_to_network),
            }
            for b in sorted(buildings, key=lambda item: item.id)
        ],
        "assets": [
            {
                "id": a.id,
                "name": a.name,
                "asset_type": str(a.asset_type),
                "capacity_kw": float(a.capacity_kw),
                "storage_kwh": None if a.storage_kwh is None else float(a.storage_kwh),
                "efficiency": None if a.efficiency is None else float(a.efficiency),
                "building_id": a.building_id,
            }
            for a in sorted(assets, key=lambda item: item.id)
        ],
    }


def _build_probe_params(probe: OrderBookProbeRequest) -> dict[str, Any]:
    """Translate ``OrderBookProbeRequest`` into ``clear_intraday_order_book`` params."""
    params: dict[str, Any] = {
        "requested_kw": probe.requested_kw,
        "dt_hours": probe.dt_hours,
        "id_fee_eur_per_kwh": probe.id_fee_eur_per_kwh,
        "gate_open": probe.gate_open,
    }
    if probe.ask_tiers is not None:
        params["ask_tiers"] = [tier.model_dump() for tier in probe.ask_tiers]
    if probe.bid_tiers is not None:
        params["bid_tiers"] = [tier.model_dump() for tier in probe.bid_tiers]
    if probe.id_ask_price_eur_per_kwh is not None:
        params["id_ask_price_eur_per_kwh"] = probe.id_ask_price_eur_per_kwh
    if probe.id_bid_price_eur_per_kwh is not None:
        params["id_bid_price_eur_per_kwh"] = probe.id_bid_price_eur_per_kwh
    if probe.id_liquidity_limit_kw is not None:
        params["id_liquidity_limit_kw"] = probe.id_liquidity_limit_kw
    return params


class RollingHorizonStudyService:
    """Service coordinating dispatch studies, DB hydration, and study manifest hashing."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _get_environment_or_404(
        self, environment_id: int, user_id: int
    ) -> Environment:
        result = await self._db.execute(
            select(Environment).where(Environment.id == environment_id)
        )
        environment = result.scalar_one_or_none()
        if environment is None or environment.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )
        return environment

    async def _get_simulation_with_env_or_404(
        self, simulation_id: int, user_id: int
    ) -> tuple[Simulation, Environment]:
        stmt = (
            select(Simulation, Environment)
            .join(Strategy, Simulation.strategy_id == Strategy.id)
            .join(Scenario, Strategy.scenario_id == Scenario.id)
            .join(Environment, Scenario.environment_id == Environment.id)
            .where(Simulation.id == simulation_id)
        )
        row = (await self._db.execute(stmt)).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Simulation not found",
            )
        sim, environment = row[0], row[1]
        if environment.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Simulation not found",
            )
        return sim, environment

    async def _load_environment_buildings_and_assets(
        self, environment_id: int
    ) -> tuple[list[Building], list[Asset]]:
        buildings_res = await self._db.execute(
            select(Building)
            .where(Building.environment_id == environment_id)
            .order_by(Building.id)
        )
        assets_res = await self._db.execute(
            select(Asset)
            .where(Asset.environment_id == environment_id)
            .order_by(Asset.id)
        )
        return list(buildings_res.scalars().all()), list(assets_res.scalars().all())

    async def _load_aggregated_building_timeseries(
        self,
        buildings: Sequence[Building],
        kind: ProfileKind,
        expected_len: int,
    ) -> list[float] | None:
        if not buildings:
            return None
        building_ids = [b.id for b in buildings]
        stmt = (
            select(BuildingTimeSeries)
            .where(
                BuildingTimeSeries.building_id.in_(building_ids),
                BuildingTimeSeries.kind == kind,
            )
            .order_by(BuildingTimeSeries.year.desc(), BuildingTimeSeries.id.desc())
        )
        rows = list((await self._db.execute(stmt)).scalars().all())
        if not rows:
            return None

        # Pick the newest profile per building whose length covers expected_len
        latest_per_building: dict[int, list[float]] = {}
        for row in rows:
            if row.building_id in latest_per_building:
                continue
            if isinstance(row.values, list) and len(row.values) >= expected_len:
                slice_vals = [float(v) for v in row.values[:expected_len]]
                if all(math.isfinite(v) and v >= 0.0 for v in slice_vals):
                    latest_per_building[row.building_id] = slice_vals

        if not latest_per_building:
            return None
        totals = [0.0] * expected_len
        for series in latest_per_building.values():
            for idx in range(expected_len):
                totals[idx] += series[idx]
        return totals

    async def run_rolling_horizon_study(
        self,
        payload: RollingHorizonStudyRequest,
        user_id: int,
    ) -> RollingHorizonStudyResponse:
        """Execute two-stage DA -> RT rolling-horizon dispatch with scorecard & manifest."""
        hydration_notes: list[str] = []
        environment: Environment | None = None
        simulation: Simulation | None = None
        buildings: list[Building] = []
        assets: list[Asset] = []

        committed = payload.committed_schedule_kw
        actual_load = payload.actual_load_kw
        actual_pv = payload.actual_pv_kw
        forecast_load = payload.forecast_load_kw
        forecast_pv = payload.forecast_pv_kw
        retail_tariff: float | list[float] = payload.retail_tariff_eur_per_mwh
        bess_dict: dict[str, float] | None = (
            payload.bess.model_dump() if payload.bess is not None else None
        )

        data_source: DataSourceTag
        if payload.simulation_id is not None:
            simulation, environment = await self._get_simulation_with_env_or_404(
                payload.simulation_id, user_id
            )
            if (
                payload.environment_id is not None
                and payload.environment_id != environment.id
            ):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Simulation #{simulation.id} belongs to environment "
                        f"#{environment.id}, not #{payload.environment_id}."
                    ),
                )
            buildings, assets = await self._load_environment_buildings_and_assets(
                environment.id
            )
            (
                sim_committed,
                sim_demand,
                sim_pv,
                sim_import_prices_kwh,
                _,
            ) = _extract_simulation_series(simulation)

            if committed is None:
                committed = sim_committed
                hydration_notes.append(
                    f"Hydrated committed_schedule_kw ({len(sim_committed)} steps) "
                    f"from simulation #{simulation.id} stored dispatch."
                )

            if forecast_load is None and sim_demand is not None:
                forecast_load = sim_demand
                hydration_notes.append(
                    f"Hydrated forecast_load_kw from simulation #{simulation.id} forecast_data.demand."
                )

            if forecast_pv is None and sim_pv is not None:
                forecast_pv = sim_pv
                hydration_notes.append(
                    f"Hydrated forecast_pv_kw from simulation #{simulation.id} "
                    f"(pv_factor={simulation.pv_factor:g})."
                )

            if actual_load is None:
                if forecast_load is None:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Simulation #{simulation.id} has no stored forecast_data.demand "
                            "and actual_load_kw was not provided."
                        ),
                    )
                load_scale = max(0.0, 1.0 + payload.load_error_pct / 100.0)
                actual_load = [val * load_scale for val in forecast_load]
                if payload.load_error_pct == 0.0:
                    hydration_notes.append(
                        f"Used simulation #{simulation.id} stored demand series as actual_load_kw "
                        "(load_error_pct=0%)."
                    )
                else:
                    hydration_notes.append(
                        f"Derived actual_load_kw by applying explicit load_error_pct="
                        f"{payload.load_error_pct:+.1f}% to simulation #{simulation.id} forecast demand."
                    )

            if actual_pv is None:
                if forecast_pv is None:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Simulation #{simulation.id} has no stored PV series "
                            "and actual_pv_kw was not provided."
                        ),
                    )
                pv_scale = max(0.0, 1.0 + payload.pv_error_pct / 100.0)
                actual_pv = [val * pv_scale for val in forecast_pv]
                if payload.pv_error_pct == 0.0:
                    hydration_notes.append(
                        f"Used simulation #{simulation.id} stored PV series as actual_pv_kw "
                        "(pv_error_pct=0%)."
                    )
                else:
                    hydration_notes.append(
                        f"Derived actual_pv_kw by applying explicit pv_error_pct="
                        f"{payload.pv_error_pct:+.1f}% to simulation #{simulation.id} forecast PV."
                    )

            if (
                "retail_tariff_eur_per_mwh" not in payload.model_fields_set
                and sim_import_prices_kwh is not None
                and len(sim_import_prices_kwh) == len(committed)
            ):
                retail_tariff = [max(0.0, p * 1000.0) for p in sim_import_prices_kwh]
                hydration_notes.append(
                    f"Hydrated retail_tariff_eur_per_mwh from simulation #{simulation.id} "
                    "forecast_data.tariffs.import_prices (EUR/kWh -> EUR/MWh)."
                )

            if bess_dict is None:
                hydrated_bess, bess_note = hydrate_bess_for_rolling(
                    assets, bess_factor=simulation.bess_factor
                )
                if hydrated_bess is not None:
                    bess_dict = hydrated_bess
                    if bess_note is not None:
                        hydration_notes.append(bess_note)

            data_source = "database_simulation"

        elif payload.environment_id is not None:
            environment = await self._get_environment_or_404(
                payload.environment_id, user_id
            )
            buildings, assets = await self._load_environment_buildings_and_assets(
                environment.id
            )
            if bess_dict is None:
                hydrated_bess, bess_note = hydrate_bess_for_rolling(assets)
                if hydrated_bess is not None:
                    bess_dict = hydrated_bess
                    if bess_note is not None:
                        hydration_notes.append(bess_note)

            if committed is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        "Provide committed_schedule_kw (or pass simulation_id) when "
                        "running a rolling-horizon study against an environment."
                    ),
                )

            horizon_hint = len(committed)
            if actual_load is None:
                ts_demand = await self._load_aggregated_building_timeseries(
                    buildings, ProfileKind.DEMAND, horizon_hint
                )
                if ts_demand is not None:
                    actual_load = ts_demand
                    hydration_notes.append(
                        f"Hydrated actual_load_kw ({horizon_hint} steps) from "
                        f"BuildingTimeSeries demand profiles in environment #{environment.id}."
                    )
            if actual_pv is None:
                ts_pv = await self._load_aggregated_building_timeseries(
                    buildings, ProfileKind.PV, horizon_hint
                )
                if ts_pv is not None:
                    actual_pv = ts_pv
                    hydration_notes.append(
                        f"Hydrated actual_pv_kw ({horizon_hint} steps) from "
                        f"BuildingTimeSeries PV profiles in environment #{environment.id}."
                    )

            if actual_load is None or actual_pv is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        "Environment has incomplete building timeseries; provide "
                        "actual_load_kw and actual_pv_kw explicitly or pass simulation_id."
                    ),
                )
            data_source = "database_environment_with_user_series"
        else:
            if committed is None or actual_load is None or actual_pv is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        "Direct mode requires committed_schedule_kw, actual_load_kw, "
                        "and actual_pv_kw (or provide simulation_id)."
                    ),
                )
            data_source = (
                "sample_preset" if payload.is_sample_preset else "user_supplied"
            )

        calc_payload: dict[str, Any] = {
            "committed_schedule_kw": committed,
            "actual_load_kw": actual_load,
            "actual_pv_kw": actual_pv,
            "forecast_load_kw": forecast_load,
            "forecast_pv_kw": forecast_pv,
            "timestep_minutes": payload.timestep_minutes,
            "lookahead_steps": payload.lookahead_steps,
            "bess": bess_dict,
            "grid_import_limit_kw": payload.grid_import_limit_kw,
            "grid_export_limit_kw": payload.grid_export_limit_kw,
            "imbalance_price_eur_per_mwh": payload.imbalance_price_eur_per_mwh,
            "retail_tariff_eur_per_mwh": retail_tariff,
            "co2_kg_per_kwh": payload.co2_kg_per_kwh,
        }

        try:
            dispatch_result = run_rolling_horizon_dispatch(calc_payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        summary = dispatch_result["summary"]
        candidate_kpis: dict[str, float] = {
            "grid_import_kwh": float(summary["total_grid_import_kwh"]),
            "peak_demand_kw": float(summary["peak_import_kw"]),
            "self_consumption_pct": float(summary["self_consumption_pct"]),
            "self_sufficiency_pct": float(summary["self_sufficiency_pct"]),
            "co2_kg": float(summary["co2_kg"]),
            "avoided_cost_eur": float(summary["avoided_cost_eur"]),
            "market_revenue_eur": float(summary["market_revenue_eur"]),
            "curtailment_kwh": float(summary["total_pv_curtailed_kwh"]),
            "imbalance_cost_eur": float(summary["imbalance_cost_eur"]),
        }
        baseline_kpis: dict[str, float] = {
            "grid_import_kwh": float(summary["baseline_grid_import_kwh"]),
            "peak_demand_kw": float(summary["baseline_peak_import_kw"]),
            "self_consumption_pct": float(summary["baseline_self_consumption_pct"]),
            "self_sufficiency_pct": float(summary["baseline_self_sufficiency_pct"]),
            "co2_kg": float(summary["baseline_co2_kg"]),
            "avoided_cost_eur": float(summary["baseline_avoided_cost_eur"]),
            "market_revenue_eur": 0.0,
            "curtailment_kwh": 0.0,
            "imbalance_cost_eur": float(summary["baseline_imbalance_cost_eur"]),
        }

        try:
            scorecard = compute_digires_baseline_delta_scorecard(
                {
                    "candidate": candidate_kpis,
                    "baseline": baseline_kpis,
                    "targets": payload.scorecard_targets,
                }
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        if environment is not None:
            site_config = _build_canonical_environment_site_config(
                environment, buildings, assets
            )
            dataset_version = (
                f"simulation-{simulation.id}"
                if simulation is not None
                else f"environment-{environment.id}"
            )
        else:
            site_config = {
                "data_source": data_source,
                "bess": bess_dict,
                "grid_import_limit_kw": payload.grid_import_limit_kw,
                "grid_export_limit_kw": payload.grid_export_limit_kw,
            }
            dataset_version = (
                "sample-preset-v1" if payload.is_sample_preset else "user-supplied-v1"
            )

        site_config = _canonicalize_json_numbers(site_config)
        dataset_hash = _sha256_canonical_json(
            {
                "committed_schedule_kw": committed,
                "actual_load_kw": actual_load,
                "actual_pv_kw": actual_pv,
                "forecast_load_kw": forecast_load,
                "forecast_pv_kw": forecast_pv,
                "imbalance_price_eur_per_mwh": payload.imbalance_price_eur_per_mwh,
                "retail_tariff_eur_per_mwh": retail_tariff,
            }
        )
        algorithm_params: dict[str, Any] = _canonicalize_json_numbers(
            {
                "lookahead_steps": payload.lookahead_steps,
                "bess": bess_dict,
                "grid_import_limit_kw": payload.grid_import_limit_kw,
                "grid_export_limit_kw": payload.grid_export_limit_kw,
                "co2_kg_per_kwh": payload.co2_kg_per_kwh,
            }
        )
        manifest_dict = build_study_manifest(
            {
                "site_config": site_config,
                "dataset_version": dataset_version,
                "dataset_hash": dataset_hash,
                "algorithm_id": "rolling_horizon_dispatch_v1",
                "algorithm_params": algorithm_params,
                "baseline_id": payload.baseline_label,
                "seed": payload.seed,
                "horizon_steps": dispatch_result["horizon_steps"],
                "timestep_minutes": dispatch_result["timestep_minutes"],
            }
        )

        return RollingHorizonStudyResponse(
            data_source=data_source,
            baseline_label=payload.baseline_label,
            environment_id=environment.id if environment is not None else None,
            simulation_id=simulation.id if simulation is not None else None,
            hydration_notes=hydration_notes,
            horizon_steps=int(dispatch_result["horizon_steps"]),
            timestep_minutes=float(dispatch_result["timestep_minutes"]),
            lookahead_steps=int(dispatch_result["lookahead_steps"]),
            series=RollingHorizonSeries.model_validate(dispatch_result["series"]),
            summary=RollingHorizonSummary.model_validate(summary),
            scorecard=scorecard,
            algorithm_params=algorithm_params,
            manifest=StudyManifestResponse.model_validate(manifest_dict),
        )

    async def run_intraday_redispatch_study(
        self,
        payload: IntradayRedispatchRequest,
        user_id: int,
    ) -> IntradayRedispatchResponse:
        """Execute 3-stage DA -> SIDC Intraday -> RT BESS re-dispatch attribution."""
        hydration_notes: list[str] = []
        environment: Environment | None = None
        simulation: Simulation | None = None
        assets: list[Asset] = []

        da_demand = payload.da_demand_forecast_kw
        da_pv = payload.da_pv_forecast_kw
        id_demand = payload.id_demand_forecast_kw
        id_pv = payload.id_pv_forecast_kw
        actual_demand = payload.actual_demand_kw
        actual_pv = payload.actual_pv_kw
        da_import_price = payload.da_import_price_eur_per_kwh
        da_export_price = payload.da_export_price_eur_per_kwh
        da_position = payload.da_position_kw
        bess_dict: dict[str, Any] | None = (
            _intraday_bess_schema_to_calc_dict(payload.bess)
            if payload.bess is not None
            else None
        )

        data_source: DataSourceTag
        if payload.simulation_id is not None:
            simulation, environment = await self._get_simulation_with_env_or_404(
                payload.simulation_id, user_id
            )
            if (
                payload.environment_id is not None
                and payload.environment_id != environment.id
            ):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Simulation #{simulation.id} belongs to environment "
                        f"#{environment.id}, not #{payload.environment_id}."
                    ),
                )
            _, assets = await self._load_environment_buildings_and_assets(
                environment.id
            )
            (
                sim_committed,
                sim_demand,
                sim_pv,
                sim_import_prices_kwh,
                sim_export_prices_kwh,
            ) = _extract_simulation_series(simulation)

            if da_demand is None and sim_demand is not None:
                da_demand = sim_demand
                hydration_notes.append(
                    f"Hydrated da_demand_forecast_kw from simulation #{simulation.id} forecast_data.demand."
                )
            if da_pv is None and sim_pv is not None:
                da_pv = sim_pv
                hydration_notes.append(
                    f"Hydrated da_pv_forecast_kw from simulation #{simulation.id} "
                    f"(pv_factor={simulation.pv_factor:g})."
                )
            if da_import_price is None and sim_import_prices_kwh is not None:
                da_import_price = sim_import_prices_kwh
                hydration_notes.append(
                    f"Hydrated da_import_price_eur_per_kwh from simulation #{simulation.id} tariffs."
                )
            if (
                da_export_price is None
                and sim_export_prices_kwh is not None
                and da_import_price is not None
                and len(sim_export_prices_kwh) == len(da_import_price)
            ):
                da_export_price = [
                    min(exp_p, imp_p)
                    for exp_p, imp_p in zip(
                        sim_export_prices_kwh, da_import_price, strict=True
                    )
                ]
                hydration_notes.append(
                    f"Hydrated da_export_price_eur_per_kwh from simulation #{simulation.id} tariffs."
                )
            if da_position is None:
                da_position = sim_committed
                hydration_notes.append(
                    f"Hydrated da_position_kw ({len(sim_committed)} steps) from simulation #{simulation.id} dispatch."
                )
            if bess_dict is None:
                hydrated_bess, bess_note = hydrate_bess_for_intraday(
                    assets, bess_factor=simulation.bess_factor
                )
                if hydrated_bess is not None:
                    bess_dict = hydrated_bess
                    if bess_note is not None:
                        hydration_notes.append(
                            f"{bess_note} Converted SoC bounds to kWh for intraday DP."
                        )

            data_source = "database_simulation"

        elif payload.environment_id is not None:
            environment = await self._get_environment_or_404(
                payload.environment_id, user_id
            )
            _, assets = await self._load_environment_buildings_and_assets(
                environment.id
            )
            if bess_dict is None:
                hydrated_bess, bess_note = hydrate_bess_for_intraday(assets)
                if hydrated_bess is not None:
                    bess_dict = hydrated_bess
                    if bess_note is not None:
                        hydration_notes.append(
                            f"{bess_note} Converted SoC bounds to kWh for intraday DP."
                        )
            data_source = "database_environment_with_user_series"
        else:
            data_source = (
                "sample_preset" if payload.is_sample_preset else "user_supplied"
            )

        required_map: dict[str, Any] = {
            "da_demand_forecast_kw": da_demand,
            "da_pv_forecast_kw": da_pv,
            "id_demand_forecast_kw": id_demand,
            "id_pv_forecast_kw": id_pv,
            "actual_demand_kw": actual_demand,
            "actual_pv_kw": actual_pv,
            "da_import_price_eur_per_kwh": da_import_price,
            "imb_deficit_price_eur_per_kwh": payload.imb_deficit_price_eur_per_kwh,
        }
        missing = [name for name, val in required_map.items() if val is None]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "Missing required intraday re-dispatch input series: "
                    f"{', '.join(missing)}."
                ),
            )

        calc_params: dict[str, Any] = {
            **required_map,
            "id_fee_eur_per_kwh": payload.id_fee_eur_per_kwh,
            "dt_hours": payload.dt_hours,
            "allow_pv_curtailment": payload.allow_pv_curtailment,
            "voll_eur_per_kwh": payload.voll_eur_per_kwh,
        }
        if da_export_price is not None:
            calc_params["da_export_price_eur_per_kwh"] = da_export_price
        if payload.imb_surplus_price_eur_per_kwh is not None:
            calc_params["imb_surplus_price_eur_per_kwh"] = (
                payload.imb_surplus_price_eur_per_kwh
            )
        if payload.expected_imb_deficit_price_eur_per_kwh is not None:
            calc_params["expected_imb_deficit_price_eur_per_kwh"] = (
                payload.expected_imb_deficit_price_eur_per_kwh
            )
        if payload.expected_imb_surplus_price_eur_per_kwh is not None:
            calc_params["expected_imb_surplus_price_eur_per_kwh"] = (
                payload.expected_imb_surplus_price_eur_per_kwh
            )
        if payload.id_ask_tiers is not None:
            calc_params["id_ask_tiers"] = [
                [tier.model_dump() for tier in step_ladder]
                for step_ladder in payload.id_ask_tiers
            ]
        elif payload.id_ask_price_eur_per_kwh is not None:
            calc_params["id_ask_price_eur_per_kwh"] = payload.id_ask_price_eur_per_kwh

        if payload.id_bid_tiers is not None:
            calc_params["id_bid_tiers"] = [
                [tier.model_dump() for tier in step_ladder]
                for step_ladder in payload.id_bid_tiers
            ]
        elif payload.id_bid_price_eur_per_kwh is not None:
            calc_params["id_bid_price_eur_per_kwh"] = payload.id_bid_price_eur_per_kwh

        if payload.id_liquidity_limit_kw is not None:
            calc_params["id_liquidity_limit_kw"] = payload.id_liquidity_limit_kw
        if payload.id_gate_open is not None:
            calc_params["id_gate_open"] = payload.id_gate_open
        if da_position is not None:
            calc_params["da_position_kw"] = da_position
        if payload.da_bess_charge_kw is not None:
            calc_params["da_bess_charge_kw"] = payload.da_bess_charge_kw
        if payload.da_bess_discharge_kw is not None:
            calc_params["da_bess_discharge_kw"] = payload.da_bess_discharge_kw
        if bess_dict is not None:
            calc_params["bess"] = bess_dict
        if payload.grid_import_limit_kw is not None:
            calc_params["grid_import_limit_kw"] = payload.grid_import_limit_kw
        if payload.grid_export_limit_kw is not None:
            calc_params["grid_export_limit_kw"] = payload.grid_export_limit_kw

        try:
            result = calculate_intraday_redispatch(calc_params)
            order_book_clearing = (
                clear_intraday_order_book(_build_probe_params(payload.order_book_probe))
                if payload.order_book_probe is not None
                else None
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        return IntradayRedispatchResponse(
            data_source=data_source,
            environment_id=environment.id if environment is not None else None,
            simulation_id=simulation.id if simulation is not None else None,
            hydration_notes=hydration_notes,
            horizon_steps=int(result["horizon_steps"]),
            dt_hours=float(result["dt_hours"]),
            stage1_day_ahead=result["stage1_day_ahead"],
            stage2_intraday=result["stage2_intraday"],
            stage3_realtime=result["stage3_realtime"],
            benchmarks=result["benchmarks"],
            deltas=result["deltas"],
            total_cost_eur=float(result["total_cost_eur"]),
            da_cost_eur=float(result["da_cost_eur"]),
            id_trade_cost_eur=float(result["id_trade_cost_eur"]),
            id_fee_eur=float(result["id_fee_eur"]),
            brp_imbalance_cost_eur=float(result["brp_imbalance_cost_eur"]),
            degradation_cost_eur=float(result["degradation_cost_eur"]),
            voll_cost_eur=float(result["voll_cost_eur"]),
            order_book_clearing=order_book_clearing,
        )

    async def build_canonical_study_manifest(
        self,
        payload: StudyManifestRequest,
        user_id: int,
    ) -> StudyManifestResponse:
        """Build a deterministic SHA-256 study manifest, optionally hydrating site config from DB."""
        site_config = payload.site_config
        if payload.environment_id is not None:
            environment = await self._get_environment_or_404(
                payload.environment_id, user_id
            )
            buildings, assets = await self._load_environment_buildings_and_assets(
                environment.id
            )
            hydrated_site = _build_canonical_environment_site_config(
                environment, buildings, assets
            )
            site_config = (
                hydrated_site
                if site_config is None
                else {**hydrated_site, **site_config}
            )

        canonical_site_config = (
            _canonicalize_json_numbers(site_config) if site_config is not None else None
        )
        canonical_algorithm_params = _canonicalize_json_numbers(
            payload.algorithm_params if payload.algorithm_params is not None else {}
        )
        manifest_input: dict[str, Any] = {
            "site_config": canonical_site_config,
            "site_hash": payload.site_hash,
            "dataset_version": payload.dataset_version,
            "dataset_hash": payload.dataset_hash,
            "algorithm_id": payload.algorithm_id,
            "algorithm_params": canonical_algorithm_params,
            "baseline_id": payload.baseline_id,
            "seed": payload.seed,
            "horizon_steps": payload.horizon_steps,
            "timestep_minutes": payload.timestep_minutes,
        }

        try:
            manifest = build_study_manifest(manifest_input)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        return StudyManifestResponse.model_validate(manifest)


def get_rolling_horizon_study_service(
    db: AsyncSession = Depends(get_db),
) -> RollingHorizonStudyService:
    """FastAPI dependency provider for :class:`RollingHorizonStudyService`."""
    return RollingHorizonStudyService(db)
